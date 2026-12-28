"""Fonksiyon kaydı. Her ekran bir Python fonksiyonudur: @fn(...) ile tanıtılır, Ctx alır, blok listesi döndürür.

Bu düzen sayesinde ekranlar tarayıcı olmadan test edilebilir ve bir ekranın hatası ötekini etkilemez.
"""
from __future__ import annotations

import importlib
import pkgutil
import re
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from .. import dil
from ..core import cache, cal, errors, req, tr
from ..core.errors import FetchError, NoData, UserError
from ..core.jobs import durgun
from ..core.log import log
from ..model import borsa, ev, expr, inst, quotes

GROUPS = ["Hisse", "Piyasa", "Dünya", "Makro", "Tahvil", "Vadeli", "Fon", "Analiz", "Kişisel", "Sistem"]


class Fn:
    def __init__(self, code, title, grp, run, kinds=None, opt=None, alias=(), desc="", topics=(), refresh=0, default="", expr_ok=False, ex="", only=(), uni=False, uygun=None):
        self.code, self.title, self.grp, self.run, self.opt = code, title, grp, run, tuple(opt) if opt else None
        self.kinds, self.alias, self.desc, self.topics, self.refresh = kinds, tuple(alias), desc, tuple(topics), refresh
        self.default, self.expr_ok, self.ex, self.only, self.uni, self.uygun = default, expr_ok, ex, only, uni, uygun

    def other(self, s: str) -> Optional[dict]:
        """Sembolü isteğe bağlı ekrana verilen, onun kapsamadığı sembol. Bağlantıdan, sekmeden ya da saklanan düzenden gelen (US:AAPL) her ekranda sayılır;
        elle yazılan ancak yalnız BIST'i kapsayan ekranda ve yabancı hissenin tam koduysa: öteki sözler ekranın kendi metnidir."""
        from ._yol import KAPSAM, METIN, evren
        r = inst.find(s) if s and self.opt and (self.only or ":" in s or self.code in KAPSAM and self.code not in METIN) else None
        if not r or r["kind"] in self.opt or evren(self, r):
            return None
        return r if ":" in s or r["kind"] in inst.FOREIGN and tr.fold(s) == tr.fold(r["code"]) else None


REG: Dict[str, Fn] = {}
ALIAS: Dict[str, str] = {}
ACTIONS: Dict[str, Callable[[dict], Any]] = {}


def fn(code: str, title: str, grp: str, kinds: Optional[Sequence[str]] = None, **kw):
    """kinds: verilirse ekran sembol ister ve yalnız bu türleri kabul eder. default: sembol yazılmazsa kullanılacak sembol.
    opt: sembol isteğe bağlıdır; "THYAO YAB" ve "YAB THYAO" sembolü c.r'ye koyar, "YAB" boş bırakır (kinds ile birlikte verilmez).
    topics: yenilemeyi tetikleyen olaylar (quotes, eod, kap, snap, user). refresh: en çok kaç saniyede bir. ex: HELP'teki örnek.
    only: yalnız BIST'i kapsayan ekranda (yabancı hissede neden çalışmadığı, onun yerine açılabilecek ekranların kodları).
    uni: sembol yerine BIST 30 ve BIST 100 de yazılabilir: "XU100 TAVAN".
    uygun: türü uyan sembolde de çalışmayabilen ekranda uygun(enstrüman) → False. Sekmeler, menü, öneriler ve alt çubuk onu göstermez (bt/fn/_yol.py)."""
    def deco(f):
        if code in REG:
            raise ValueError(f"{code} iki kez tanımlı")
        REG[code] = Fn(code, title, grp, f, tuple(kinds) if kinds else None, **kw)
        for a in kw.get("alias", ()):
            ALIAS[tr.fold(a).upper()] = code
        return f
    return deco


def action(name: str):
    """POST /api/do/<name> ile çağrılan, veri değiştiren işlem. Dönen sözlük ekrana iletilir."""
    def deco(f):
        ACTIONS[name] = f
        return f
    return deco


def _word(t: Any) -> str:
    """Seçenek adı ile yazılan söz böyle karşılaştırılır: "haftalık", "hafta" ve "1 hafta" aynıdır."""
    return re.sub(r"^1 (?=\D)|(?<=..)l[iu]k$", "", tr.fold(str(t)))


class Ctx:
    """Bir ekran çağrısının girdisi ve yan bilgileri."""

    def __init__(self, f: Fn, params: Dict[str, str]):
        self.fn, self.p = f, params
        self.r: Optional[dict] = None          # enstrüman kaydı
        self.sym = self.code = ""
        self.args: List[str] = []
        self.dil = dil.secili() != dil.KAYNAK
        a = params.get("a") or ""
        if a and self.dil:
            from ._komut import ekler
            a = ekler(f, a)
        for x in a.split():                    # komut satırında "cmp=XU100 f=W" gibi denetim değerleri verilebilir
            k, eq, v = x.partition("=")
            if eq and re.match(r"^[a-z][a-z0-9_]{0,11}$", k) and f.code != "EQS":
                self.p.setdefault(k, v)
            else:
                self.args.append(x)
        self.rest: Optional[str] = None        # sembol ek sözcüklerden alındıysa geriye kalanlar
        self.controls: List[dict] = []
        self.sakla: Dict[str, str] = {}        # denetimlerin saklanacak yazımı: kullanıcı kendi dilinde yazar, düzende ve adreste programınki durur
        self.sources: List[dict] = []
        self.warns: List[str] = []
        self.title, self.sub = f.title, ""
        self.topics, self.refresh = list(f.topics), f.refresh
        self._s0 = params.get("s") or ""
        self.odd: Optional[dict] = None        # tanınan ama bu ekranın kapsamadığı sembol

    # -- sembol --
    def _resolve(self) -> None:
        f, s = self.fn, self._s0 or (ev.endeks() if self.fn.default == "XU100" else self.fn.default)          # başka ülkedeki kullanıcıda kendi ana endeksi
        if f.kinds is None:
            took = bool(f.opt and not s and self.args)
            s = s or (self.args[0] if took else "")
            r = inst.find(s) if s else None
            if r and f.opt and r["kind"] not in f.opt:
                if ":" in s:                       # bağlantıdan gelen kesin sembol: aynı kodlu başka bir şey açılmaz
                    self.other(s)
                    s, r = r["code"], None         # endeks: ekran onu evren olarak okur
                else:
                    r = next((x for x in (inst.get(f"{k}:{r['code']}") for k in f.opt) if x), None)
                    if not r and not took:
                        self.other(s)
            if r:
                self.r, self.sym, self.code = r, r["sym"], r["code"]
                if took:
                    self.args.pop(0)
                    self.rest = " ".join(self.args)
            elif s and not took and f.opt:
                self.args.insert(0, s)             # sembol değilmiş, metin olarak kalır
            return
        if not s:
            raise UserError(f"{f.code} bir sembol ister", hint=f"Örnek: {f.ex or 'THYAO ' + f.code}")
        if f.expr_ok and expr.is_expr(s) and not inst.find(s):          # BRK/B bir koddur, THYAO/XU100 oran
            expr.parse(s)
            self.r = {"sym": s, "code": s, "name": "İfade", "kind": "X", "ccy": "", "meta": {"dec": 4}, "sector": None, "grp": "", "id": None}
            self.sym = self.code = s
            return
        try:
            self.r = inst.resolve(s, f.kinds)
        except UserError as e:
            self.r = inst.guess(s, f.kinds) if e.status == 404 and not inst.listesiz(s) else None
            if not self.r:
                self.odd = inst.find(s)
                raise
            self.warn(f"“{s}” bir kod değil; adı en çok benzeyen {self.r['code']} açıldı.")
        self.sym, self.code = self.r["sym"], self.r["code"]

    def other(self, s: str) -> None:
        """Kapsam dışı sembol ekranı durdurur: neden çalışmadığı ve yerine ne açılabileceği yazılır."""
        self.odd = None if self.r else self.fn.other(s)
        if self.odd:
            raise UserError(f"{self.fn.code} {self.odd['code']} ile çalışmaz")

    # -- denetimler --
    def opt(self, id: str, label: str, options: Sequence, default: Any = None, kind: str = "seg", **kw) -> str:
        """Seçenekli denetim. options: ['D', ...] ya da [('D', 'Gün'), ...]. Komut satırındaki ek sözcük de eşleşirse kullanılır."""
        ops = [o if isinstance(o, (list, tuple)) else (o, o) for o in options]
        vals = [str(o[0]) for o in ops]
        v = self.p.get(id)
        adli = [(str(x), str(l)) for x, l in ops]
        if self.dil and (v is None and self.args or v is not None and v not in vals):          # seçenek seçili dildeki adıyla da yazılabilir
            adli += [(x, d) for x, l in adli for d in [dil.t(l)] if d != l]
        if v is None:
            w = [tr.fold(a) for a in self.args]
            for x, l in adli if len(w) > 1 else ():            # adı birden çok sözcük olan seçenek önce aranır: "CACS genel kurullar", "KAP geri alım"
                n = tr.fold(l).split()
                i = next((i for i in range(len(w) - len(n) + 1) if w[i:i + len(n)] == n), -1) if len(n) > 1 else -1
                if i >= 0:
                    v = x
                    del self.args[i:i + len(n)]
                    break
            for a in list(self.args) if v is None else ():
                m = next((x for x, l in adli if tr.upper(x) == tr.upper(a) or _word(l) == _word(a)), None)
                if m is not None:
                    v = m
                    self.args.remove(a)
                    break
        if v is not None and v not in vals:                # elle yazılan değerde büyük küçük harf ve ad da olur: BORS ccy=usd, MKT m=almanya, MOST p=hafta
            v = next((x for x, l in adli if tr.upper(x) == tr.upper(str(v)) or _word(l) == _word(v)), None)
        if v is None:
            v = str(default) if default is not None else vals[0]
        self.controls.append(dict({"id": id, "label": label, "type": kind if len(ops) <= 9 or kind != "seg" else "select", "options": [[str(a), b] for a, b in ops], "value": v}, **kw))
        return v

    def flag(self, id: str, label: str, default: bool = False, **kw) -> bool:
        v = self.p.get(id)
        on = default if v is None else v in ("1", "true", "on")
        self.controls.append(dict({"id": id, "label": label, "type": "check", "value": on}, **kw))
        return on

    def text(self, id: str, label: str, default: str = "", kind: str = "text", **kw) -> str:
        """kind: text | sym | syms | date"""
        v = self.p.get(id)
        if v is None:
            v = default
        self.controls.append(dict({"id": id, "label": label, "type": kind, "value": v}, **kw))
        return v.strip()

    def date(self, id: str, label: str, default: Any = None, ex: str = "01.03.2026", **kw) -> int:
        """Gün denetimi. Dönen: 20260301, boşsa 0."""
        s = self.text(id, label, tr.iso(default) if default else "", "date", **kw)
        try:
            return tr.ymd(s) if s else 0
        except ValueError:
            raise UserError(f"{label}: “{s}” tarih değil", hint=f"Örnek: {ex}")

    def num(self, id: str, label: str, default: Optional[float], lo: Optional[float] = None, hi: Optional[float] = None, **kw) -> Optional[float]:
        s = self.p.get(id)
        if s in (None, "") and default is not None:                  # hesaplanan başlangıç değeri kendi sınırını aşarsa ekran kapanmaz
            default = max(default, lo) if lo is not None else default
            default = min(default, hi) if hi is not None else default
        v = default if s in (None, "") else tr.num_in(s)
        if v is None and s:
            raise UserError(f"{label}: “{s}” sayı değil")
        if v is not None:
            sigar = lambda x: (lo is None or x >= lo) and (hi is None or x <= hi)
            if not sigar(v) and re.match(r"^-?\d{1,3}\.\d{3}$", str(s).strip()) and sigar(float(s)):
                v = float(s)                                         # “7.125” kupon: binlik okununca sınırı aşıyorsa ondalıktır
            if not sigar(v):
                raise UserError(f"{label} {tr.fmt(lo, 0) if lo is not None else '−∞'} ile {tr.fmt(hi, 0) if hi is not None else '∞'} arasında olmalı")
        self.controls.append(dict({"id": id, "label": label, "type": "num", "value": v}, **kw))
        return v

    def syms(self, id: str, label: str, default: str, kinds: Optional[tuple] = None, limit: int = 25, expr_ok: bool = True, **kw) -> List[str]:
        """Sembol listesi denetimi: 'THYAO, PGSUS, XU100'. Dönen: ifade ya da TÜR:KOD."""
        raw = self.text(id, label, default, "syms", **kw)
        out = []
        for s in re.split(r"[,;\s]+", raw):
            if not s:
                continue
            if expr_ok and expr.is_expr(s) and not inst.find(s):
                expr.parse(s)
                out.append(s)
            else:
                out.append(inst.resolve(s, kinds)["sym"])
        out = list(dict.fromkeys(out))
        if len(out) > limit:
            raise UserError(f"En çok {limit} sembol girilebilir")
        return out

    # -- kaynak ve uyarı --
    def src(self, name: str, as_of=None, status: str = "", note: str = "", fetched: Optional[float] = None) -> None:
        a = tr.iso(as_of) if isinstance(as_of, int) and as_of > 19000000 else as_of
        x = {"src": name, "as_of": a, "status": status, "note": note, "fetched": fetched}
        if name and x not in self.sources:
            self.sources.append(x)

    def meta(self, m: cache.Meta) -> None:
        self.src(m.get("source", ""), m.get("as_of") or None, m.get("status", ""), m.get("note", ""), m.get("fetched"))

    def cached(self, key: str, ttl: float, f: Callable, src: str = "", **kw):
        """cache.get kısayolu: değeri döndürür, kaynağını ekrana yazar."""
        v, m = cache.get(key, ttl, f, src=src, **kw)
        self.meta(m)
        return v

    def daily(self, key: str, day: Any, f: Callable, ttl: float = 86400):
        """Günde bir hesaplanan ağır değer. day: ait olduğu gün, fiyattan hesaplanıyorsa surum.rev(). Anahtar sabittir: gün değişince ya da ttl dolunca üstüne yazılır, depoda birikmez."""
        return cache.keep(key, str(day), f, ttl)

    def quote(self, sym: str = "", fresh: bool = True) -> dict:
        s = sym or self.sym
        if fresh and not expr.is_expr(s):
            b = borsa.of(inst.get(s))
            quotes.on_demand(s, 90 if cal.is_open() or b and (borsa.state(b)[0] == borsa.ACIK or borsa.off_hours(b)) else 1800)
        q = quotes.get(s)
        self.src(q["src"], q["d"], q["status"], q["note"])
        return q

    def warn(self, s: str) -> None:
        if s and s not in self.warns:
            self.warns.append(s)


def lookup(code: str) -> Optional[Fn]:
    """Kod ya da takma ad. Harf büyüklüğü ve Türkçe işaretler önemsizdir: grafik, GRAFİK, Grafik."""
    c = tr.fold(code or "").upper()
    return REG.get(c) or REG.get(ALIAS.get(c, ""))


def run(code: str, params: Dict[str, str]) -> dict:
    """Ekranı çalıştırır. Beklenen hatalar okunur iletiye çevrilir; beklenmeyen hata günlüğe yazılır, ekrana kısa bilgi gider."""
    f = lookup(code)
    if f is None:
        return {"fn": code, "title": code, "error": {"kind": "yok", "msg": f"“{code}” diye bir ekran yok", "hint": "HELP ekranlar yazınca bütün liste gelir."}}
    with req.screen() as r, req.collect() as gaps:
        out = _run(f, params, gaps)
    if r.wait:
        out["wait"] = sorted(r.wait)       # arkada inen veriler: gelince bu ekran yenilenir
    return out


_INER = re.compile(r"inmedi|iniyor|\biner\b|inince|indiril|yüklen|yüklemesi|alınmadı|gelince|birazdan|dakika i|arka planda", re.I)          # verinin daha gelmediğini söyleyen ileti


def _run(f: Fn, params: Dict[str, str], gaps: List[str]) -> dict:
    t = time.time()
    code = f.code
    c = Ctx(f, params)
    out: Dict[str, Any] = {"fn": f.code, "title": f.title, "grp": f.grp}
    try:
        c._resolve()
        bs = f.run(c)
        out["blocks"] = [b for b in (bs if isinstance(bs, (list, tuple)) else [bs]) if b]
    except NoData as e:
        out["error"] = {"kind": "bos", "msg": str(e) or "Bu ekran için veri yok", "hint": e.hint}
    except UserError as e:
        out["error"] = {"kind": "kullanici", "msg": str(e), "hint": e.hint}
        if c.odd or f.kinds and not c.r and not expr.is_expr(c._s0):          # sembol tanınmadı ya da türü uymadı: tıklanabilir seçenekler
            from ._komut import offers
            out["error"].update(offers(f, c.odd["sym"] if c.odd else c._s0))
    except FetchError as e:
        out["error"] = {"kind": "kaynak", "msg": e.message(), "src": e.source, "retry": e.kind in (errors.TRANSIENT, errors.RATE, errors.OPEN)}
    except Exception as e:
        log.exception("Ekran hatası %s %s", code, {k: v for k, v in params.items() if k in ("s", "a")})
        msg, hint = errors.db_why(e) if isinstance(e, sqlite3.DatabaseError) else ("", "")
        out["error"] = {"kind": "hata", "msg": msg, "hint": hint} if msg else {"kind": "hata", "msg": "Bu ekranda beklenmeyen bir hata oluştu. Ayrıntı data/log altına yazıldı.", "detail": f"{type(e).__name__}: {e}"[:200]}
    e = out.get("error") or {}
    if code != "TOP" and (c.r and c.r["kind"] in ("US", "INT", "ETF", "W") or e and e.get("kind") in ("bos", "kaynak")):
        from . import _kaynaksec
        y = _kaynaksec.fiyat_yok()
        if y and e:
            e["hint"] = y["text"]
        elif y:
            c.warns.insert(0, y["text"])
    if e.get("kind") in ("bos", "kullanici") and _INER.search(f"{e['msg']} {e['hint']}"):
        e["hint"] = durgun() or e["hint"]
    if "error" in out and c._s0 and not c.r:
        c.topics = c.topics + ["eod", "snap"]          # hisse listesi daha inmemiş olabilir (yeni kurulum, kayıtlı düzen): gelince ekran kendiliğinden açılsın
    if c.rest is not None:
        out["a"] = c.rest
    if c.sakla:
        out["p"] = c.sakla
    if gaps and "error" not in out:
        c.warn(f"Şu an okunamayan veri: {', '.join(gaps[:8])}. Buna dayanan sayılar boş bırakıldı; veri gelince dolar.")
    out.update(title=c.title, sub=c.sub, controls=c.controls, src=c.sources, warn=c.warns, topics=c.topics, refresh=c.refresh, ms=round((time.time() - t) * 1000))
    try:
        from . import _yol
        if e.get("kind") in ("bos", "kullanici") and c.r and not e.get("items"):          # bu sembolde boş kalan ekran çıkmaz sokak olmasın
            e["items"] = [{"cmd": x["cmd"], "code": x["code"], "name": x["label"]} for x in _yol.secenek(code, c.r)]
        y = _yol.yol(c)
        if y:
            out["yol"] = y
    except Exception:                                   # sekme satırı ekranı düşürmesin
        log.exception("Sekmeler hazırlanamadı: %s %s", code, c.sym)
    if c.r:
        out["sym"] = {k: c.r.get(k) for k in ("sym", "code", "name", "kind", "ccy", "sector")}
        out["sym"]["tag"] = inst.tag(c.r)
        if c.r["kind"] not in ("MAC", "EUB", "BOND"):
            try:
                q = quotes.get(c.sym)
                out["quote"] = {k: q[k] for k in ("px", "chg", "pct", "status", "ts", "d", "dec", "ccy", "src", "delay", "note")}
                out["quote"]["dis"] = quotes.off_hours(q)
                if c.r["kind"] in inst.FOREIGN:          # başlıktaki fiyatın parası: mali tablosu başka parayla olan şirkette ikisi karışmasın
                    from ._pazar import SIM
                    out["quote"]["sim"] = SIM.get(q["ccy"], q["ccy"])
            except (UserError, FetchError):
                pass
    return out


BROKEN: Dict[str, str] = {}


def load_all() -> int:
    """bt/fn altındaki bütün ekran dosyalarını yükler. Bozuk bir dosya ötekileri engellemez; SRC ekranında görünür."""
    for m in pkgutil.iter_modules(__path__):
        if m.name not in ("ui",) and not m.name.startswith("_"):
            try:
                importlib.import_module(f"{__name__}.{m.name}")
                BROKEN.pop(m.name, None)
            except Exception as e:
                log.exception("Ekran dosyası yüklenemedi: %s", m.name)
                BROKEN[m.name] = f"{type(e).__name__}: {e}"[:300]
    _ingilizce()
    return len(REG)


# Arayüz Türkçe değilken kodun yerine yazılan ad; hepsi o ekranın takma adıdır, komut olarak da çalışır
INGILIZCE = {"AYAR": "SETTINGS", "DURUM": "STATUS", "NEDEN": "WHY", "NEOLUR": "WHATIF", "NABIZ": "PULSE", "SKOR": "SCORE", "GUN": "BRIEF", "BORC": "DEBT", "GELIR": "SEG", "TUTAN": "HOLDERS", "ORT": "MGMT", "HARZ": "IPO", "TAVAN": "LIMIT",
             "FARK": "DIFF", "YENI": "NEW", "ISL": "TX", "YAB": "FOREIGN", "ACS": "SHORT", "SINY": "SIGNALS", "OLAY": "EVENTS", "SEKT": "SECTOR", "DON": "FREEZE", "SPRD": "SPREAD", "EMT": "COMMODITY", "KRP": "CRYPTO", "REEL": "REAL"}


def _ingilizce() -> None:
    for k, a in INGILIZCE.items():
        f = REG.get(k)
        if f and a not in REG and ALIAS.setdefault(a, k) == k and a not in f.alias:
            f.alias = tuple(f.alias) + (a,)


def catalog() -> List[dict]:
    from .. import dil
    tr_ = dil.secili() == "tr"
    from ._komut import LISTE, LISTELI, METIN
    order = {g: i for i, g in enumerate(GROUPS)}
    return [{"code": f.code, "kod": f.code if tr_ else INGILIZCE.get(f.code, f.code), "title": f.title, "grp": f.grp, "kinds": f.kinds, "opt": f.opt, "alias": f.alias, "desc": f.desc, "ex": f.ex, "default": f.default, "text": f.code in METIN, "liste": f.code in LISTELI or f.code in LISTE or f.code in ("NOT", "EQS")}
            for f in sorted(REG.values(), key=lambda f: (order.get(f.grp, 99), f.code))]

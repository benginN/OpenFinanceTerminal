"""Alarmlar.

Kaçırmama: her denetimde yalnız son fiyata değil, önceki denetimden beri görülen en yüksek ve en düşüğe bakılır. Program kapalıyken
geçen günler günlük bültenden taranır. Yabancı hissede gün, kendi borsasının günüdür: kapalı borsanın son fiyatı yeni olay sayılmaz,
seans sürerken inmiş yarım mum da o günün mumu yerine geçmez.
Tekrar etmeme: alarm çalınca koşul bozulana kadar susar ve aynı gün ikinci kez çalmaz. KAP bildirimi numarasıyla, tarama sonucu hisse
koduyla bir kez bildirilir. Durum her alarmın kendi satırında durur ve bildirimle aynı işlemde yazılır: program arada kapanırsa ya ikisi
de vardır ya hiçbiri.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from .. import dil
from ..core import bus, cal, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..core.log import log
from ..model import bars, borsa, edgar, evren, expr, inst, kapx, market, olaydefteri, quotes, ta, yurtdisi
from ..model.ca import steps
from ..model.pf import day_at, jumped, money, num, oldest, renamed, renames, settled, splits, typed

# alan: (ad, birim, açıklama)
FIELDS = {
    "px": ("Fiyat", "px", "Fiyat seviyeye değince; gün içinde kısa süre değse de sayılır"),
    "pct": ("Günlük değişim", "%", "Önceki kapanışa göre. Düşüş için eksi değer yaz: −5"),
    "rvol": ("Hacim patlaması", "kat", "Günün işlem tutarı (yabancı hissede işlem adedi) ÷ önceki 20 günün ortalaması"),
    "zirve": ("Yeni 52 hafta zirvesi", "", "Önceki 250 günün en yükseği aşılınca. Haftada en çok bir kez çalar"),
    "dip": ("Yeni 52 hafta dibi", "", "Önceki 250 günün en düşüğü kırılınca. Haftada en çok bir kez çalar"),
    "x50": ("Fiyat 50 günlük ortalamayı keserse", "", "Yön: yukarı, aşağı ya da ikisi"),
    "x200": ("Fiyat 200 günlük ortalamayı keserse", "", "Yön: yukarı, aşağı ya da ikisi"),
    "gc": ("50 günlük ortalama 200 günlüğü keserse", "", "Yukarı kesişime altın kesişim, aşağıya ölüm kesişimi denir"),
    "rsi": ("RSI", "puan", "14 günlük; gün içinde son fiyatla hesaplanır"),
    "sma50": ("50 günlük ortalamaya uzaklık", "%", "Fiyat ÷ ortalama − 1"),
    "sma200": ("200 günlük ortalamaya uzaklık", "%", "Fiyat ÷ ortalama − 1"),
    "hi52": ("52 hafta zirvesine uzaklık", "%", "0 yeni zirve, −20 zirvenin yüzde 20 altı demek"),
    "lo52": ("52 hafta dibine uzaklık", "%", "0 yeni dip demek"),
    "fk": ("F/K", "kat", "Son fiyat ve son dört çeyrek kârıyla"), "pddd": ("PD/DD", "kat", "Son fiyat ve son bilançoyla"), "dy": ("Temettü verimi", "%", "Son 12 ayın temettüsü ÷ fiyat"),
    "yab_w": ("Yabancı payı, haftalık değişim", "puan", "Halka açık paylarda"),
    "kap": ("KAP bildirimi", "metin", "Şirketin her yeni bildirimi. Sözcük yazarsan yalnız içinde geçenler; virgülle birden çok sözcük"),
    "bilanco": ("Bilanço açıklanınca", "", "KAP'a finansal rapor düştüğü an"),
    "sec": ("SEC'e önemli bildirim", "", "Şirket ABD'nin sermaye piyasası kurumuna önemli bir bildirim verince: bilanço, yönetici ya da denetçi değişikliği, büyük sözleşme, geciken rapor, iflas"),
    "kosul": ("Serbest koşul", "metin", "Tarama diliyle, bu hisse için: rsi<30 & fk<8"),
    "tarama": ("Tarama alarmı", "metin", "Koşula yeni giren hisseler. Başına borsa ya da endeks yazılabilir: ALMANYA fk<10 & roe>15"),
}
OPS = {">": "üstüne çıkınca", "<": "altına inince", "~": "iki yönde"}
PATH = ("px", "pct")                                            # gün içi en yüksek ve en düşükle izlenir
CROSS = ("x50", "x200", "gc")
EVENT = ("zirve", "dip") + CROSS                                # değer istemeyen, bir güne ait olay
LEVEL = ("rvol", "rsi", "sma50", "sma200", "hi52", "lo52")      # günlük seriden hesaplanan düzey
SNAP = ("fk", "pddd", "dy", "yab_w", "kosul")                   # tarayıcı fotoğrafından
FEED = ("kap", "bilanco")
HOME = FEED + ("yab_w",)                                        # yalnız Borsa İstanbul'da olan veri
NUMBER = PATH + LEVEL + ("fk", "pddd", "dy", "yab_w")           # eşiği sayı olan alanlar
DAILY = ("pct", "rvol")                                         # her gün sıfırdan başlar
RANGE = {"pct": (-100, None), "rsi": (0, 100), "sma50": (-100, None), "sma200": (-100, None), "hi52": (-100, 0), "lo52": (0, None), "fk": (0, None), "pddd": (0, None), "dy": (0, None), "yab_w": (-100, 100)}   # alanın alabileceği değerler
COOL = {"zirve": 7, "dip": 7}                                   # iki bildirim arası en az gün
BIST = ("EQ", "ETF", "IDX")
WAIT = 7                                                        # eksik bülten en çok bu kadar gün beklenir

_busy = threading.Lock()
_sig: Dict[int, tuple] = {}
_next: Dict[str, float] = {}
ERR: Dict[int, str] = {}                                        # denetlenemeyen alarmın nedeni; ekranda gösterilir


# --- girdi ---------------------------------------------------------------------------------------------------
def fits(r: dict, field: str) -> str:
    """Alan bu varlıkta neden izlenemez; izlenebiliyorsa boş."""
    k, nm = r["kind"], FIELDS[field][0]
    if field in HOME and k != "EQ":
        return f"“{nm}” yalnız BIST hisselerinde kullanılabilir"
    if field == "sec" and not olaydefteri.bildirir(r["sym"]):
        return f"“{nm}” yalnız SEC'e bildirim veren şirketlerde kullanılabilir"
    if field in SNAP and k != "EQ" and not (k in inst.FOREIGN and r.get("grp") not in (*inst.FUNDS, inst.NOTES)):
        return f"“{nm}” yalnız hisselerde kullanılabilir"
    return "Bu sembolün hacim verisi yok" if field == "rvol" and k not in ("EQ", "ETF", "CRY") + inst.FOREIGN else ""


def check(sym: str, field: str, op: str = "", value: Any = None) -> dict:
    """Girdiyi denetler ve eksikleri tamamlar: {sym, field, op, value}"""
    if field not in FIELDS:
        raise UserError("Alarm türü seçilmedi")
    nm = FIELDS[field][0]
    if field == "tarama":
        q = dil.oku(str(value or "").strip())
        if not q:
            raise UserError("Tarama koşulu boş", hint="Örnek: endeks=XU100 & rsi<30 ya da ALMANYA fk<10 & roe>15")
        _match(q)
        return {"sym": "", "field": field, "op": "~", "value": q}
    sym = (sym or "").strip()
    if not sym and field == "sec":                               # izleme listeleri ve portföyün tamamı
        return {"sym": "", "field": field, "op": "~", "value": ""}
    if not sym:
        raise UserError("Sembol gerekli", hint="Örnek: THYAO, USDTRY, AAPL ya da THYAO/PGSUS gibi bir oran")
    if expr.is_expr(sym) and inst.find(sym) is None:
        expr.parse(sym)
        quotes.get(sym)
        r = {"sym": sym, "kind": "X", "code": sym}
    else:
        r = typed(sym) or inst.resolve(sym)
    if fits(r, field):
        raise UserError(fits(r, field))
    if r["kind"] in ("EUB", "BOND"):
        raise UserError("Tahvil fiyatı günlük izlenmiyor; alarm kurulamaz")
    if field in FEED + ("sec",):
        return {"sym": r["sym"], "field": field, "op": "~", "value": str(value or "").strip()[:200] if field == "kap" else ""}
    if field == "kosul":
        q = dil.oku(str(value or "").strip())
        if not q:
            raise UserError("Koşul boş", hint="Örnek: rsi<30 & fk<8. Alan adları: FLDS")
        _match(q, _market(r["sym"]) or "TR")
        return {"sym": r["sym"], "field": field, "op": ">", "value": q}
    if field in EVENT:
        op = {"zirve": ">", "dip": "<"}.get(field, op if op in OPS else "~")
        return {"sym": r["sym"], "field": field, "op": op, "value": ""}
    v = num(value)
    if v is None:
        raise UserError(f"“{nm}” için bir sayı gerekli")
    if field == "px":
        if v <= 0:
            raise UserError("Fiyat sıfırdan büyük olmalı")
        px = quotes.get(r["sym"])["px"]
        if px and not 0.05 < v / px < 20:
            raise UserError(f"{tr.fmt(v)} son fiyatın ({tr.fmt(px)}) çok uzağında", hint="Ondalık ayırıcıyı kontrol et: 340,25")
        dec = _dec(r["sym"])
        if op not in (">", "<") and px and round(v, dec) == round(px, dec):          # formda hazır duran son fiyat değiştirilmemiş: yönü belirsiz
            raise UserError(f"{tr.fmt(v, dec)} zaten şimdiki fiyat; haber almak istediğin fiyatı yaz", hint=f"Örnek: {tr.fmt(px * 1.05, dec)} üstüne çıkınca ya da {tr.fmt(px * .95, dec)} altına inince")
    if field == "rvol" and v <= 0:
        raise UserError("Kat sıfırdan büyük olmalı; 3 yazarsan ortalamanın üç katı")
    lo, hi = RANGE.get(field, (None, None))
    if lo is not None and v < lo or hi is not None and v > hi or field in ("rsi", "fk", "pddd") and v in (lo, hi):
        raise UserError(f"“{nm}” {_f(field, v)} olamaz; bu alarm hiç çalmazdı", hint={"hi52": "Zirvenin altı eksi yazılır: −20", "lo52": "Dibin üstü artı yazılır: 20", "rsi": "RSI 0 ile 100 arasındadır; 30 altı aşırı satım, 70 üstü aşırı alım sayılır"}.get(field, ""))
    if field == "pct" and r["kind"] == "EQ" and abs(v) > 20:
        raise UserError(f"BIST'te bir günde {_f(field, v)} değişim olamaz; bu alarm hiç çalmazdı", hint="Günlük sınır çoğu hissede %10'dur.")
    if op not in (">", "<"):                                     # yön seçilmediyse: seviye şimdiki değerin neresindeyse
        x = look({"sym": r["sym"], "field": field, "op": ">", "value": json.dumps(v)})["v"]
        op = ">" if field == "rvol" or x is None or v > x else "<"
    return {"sym": r["sym"], "field": field, "op": op, "value": v}


def create(sym: str, field: str, op: str = "", value: Any = None, note: str = "", repeat: Optional[bool] = None) -> int:
    x = check(sym, field, op, value)
    v = json.dumps(x["value"], ensure_ascii=False)
    if udb.val("SELECT 1 FROM alerts WHERE active=1 AND sym=? AND field=? AND op=? AND value=?", x["sym"], field, x["op"], v):
        raise UserError("Aynı alarm zaten kurulu", 409)
    if repeat is None:
        repeat = field in FEED + ("tarama", "sec")
    a = {"id": None, "sym": x["sym"], "field": field, "op": x["op"], "value": v, "created": time.time(), "repeat": int(bool(repeat)), "note": (note or "").strip()[:200]}
    r = inst.get(x["sym"]) if field in PATH + LEVEL + EVENT and not expr.is_expr(x["sym"]) else None
    if r and not settled(r):
        quotes.on_demand(x["sym"], 120)
    if r and r["kind"] in inst.FOREIGN and field != "px":
        try:
            bars.ensure(x["sym"], 12 * 3600)
        except FetchError as e:                                  # geçmiş gelince kurulur; o zamana dek neden beklediği tabloda yazar
            log.info("Alarmlı hissenin geçmişi alınamadı %s: %s", x["sym"], e)
    st = _arm(a)
    return udb.ex("INSERT INTO alerts(sym,field,op,value,note,repeat,active,created,state) VALUES(?,?,?,?,?,?,1,?,?)", a["sym"], field, a["op"], v, a["note"], a["repeat"], a["created"], json.dumps(st))


def set_active(i: int, on: bool) -> None:
    """Açılan alarm o andan başlar: kapalıyken olanlar sonradan bildirilmez."""
    a = get(i)
    if on:
        if a["why"]:
            raise UserError(f"Alarm kurulamaz. {a['why']}", hint="Kaydı sil, yenisini kur.")
        a["created"] = time.time()
        udb.ex("UPDATE alerts SET active=1, sym=?, created=?, state=? WHERE id=?", a["sym"], a["created"], json.dumps(_arm(a)), i)
    else:
        udb.ex("UPDATE alerts SET active=0 WHERE id=?", i)
    _sig.pop(i, None)
    ERR.pop(i, None)


def _val(a: dict):
    try:
        return json.loads(a["value"]) if isinstance(a["value"], str) else a["value"]
    except ValueError:
        return a["value"]


def fault(a: dict) -> str:
    """Kayıt neden denetlenemez; sağlamsa boş. Yarım yazılmış ya da daha yeni bir sürümün yazdığı satır ne ekranı götürsün ne ters yönde çalsın."""
    f, op, v = a["field"], a["op"], _val(a)
    if f not in FIELDS:
        return f"“{f}” bu sürümün tanıdığı bir alarm türü değil"
    if f not in ("tarama", "sec") and not (isinstance(a["sym"], str) and a["sym"].strip()):
        return "Sembol yok"
    if f in HOME and not a["sym"].startswith("EQ:"):
        return f"“{FIELDS[f][0]}” yalnız BIST hisselerinde denetlenir"
    if f in SNAP and a["sym"].split(":")[0] not in inst.STOCKS:
        return f"“{FIELDS[f][0]}” yalnız hisselerde denetlenir"
    if f in NUMBER and (isinstance(v, bool) or tr.num(v) is None):
        return f"Eşik okunamıyor: “{v}”"
    if f in ("kosul", "tarama") and not (isinstance(v, str) and v.strip()):
        return "Koşul yok"
    ok = (">", "<") if f in NUMBER else OPS if f in CROSS else {"kosul": (">",), "zirve": (">", "~"), "dip": ("<", "~")}.get(f, (op,))
    return "" if op in ok else f"Yön tanınmıyor: “{op}”"


def _read(a: dict, rs: List[dict]) -> dict:
    """Satır, okunamıyorsa nedeniyle (why). Kodu değişen hissenin alarmı yeni kodla sürer."""
    a["why"] = fault(a)
    if a["why"]:
        a["sym"] = str(a["sym"] or "")
    else:
        a["sym"] = renamed(a["sym"], day_at(a["created"]), rs)
        if a["field"] in NUMBER and isinstance(_val(a), str):       # "340" diye metin yazılmış sayı
            a["value"] = json.dumps(tr.num(_val(a)))
    return a


def load(active: bool = False) -> List[dict]:
    rs = renames()
    return [_read(a, rs) for a in udb.rows("SELECT * FROM alerts" + (" WHERE active=1" if active else "") + " ORDER BY id")]


def get(i: int) -> dict:
    a = udb.row("SELECT * FROM alerts WHERE id=?", i)
    if a is None:
        raise UserError("Alarm bulunamadı", 404)
    return _read(a, renames())


# --- metin ---------------------------------------------------------------------------------------------------


def _f(field: str, v: Optional[float], dec: int = 2, own: bool = False) -> str:
    """own: kullanıcının yazdığı eşik; yuvarlanmaz (0,95 “1,0” görünmesin)."""
    u = FIELDS[field][1]
    if v is None:
        return "–"
    n = 2 if field in ("dy", "pddd") else 1
    if own and field != "px":
        n = next((i for i in range(4) if abs(v - round(v, i)) < 1e-9), 4)
    return tr.pct(v, n) if u == "%" else tr.fmt(v, dec if field == "px" else n) + (" kat" if u == "kat" else "")


def _dec(sym: str) -> int:
    r = None if not sym or expr.is_expr(sym) else inst.get(sym)
    return inst.decimals(r) if r else 4 if sym else 2


def _own(sym: str) -> str:
    """Yabancı hissede fiyatın yanına yazılan para: “ EUR”"""
    r = inst.get(sym) if sym.split(":")[0] in inst.FOREIGN else None
    return " " + money(r["ccy"]) if r else ""


def code_of(a: dict) -> str:
    return a["sym"].split(":", 1)[-1] if ":" in a["sym"] and not expr.is_expr(a["sym"]) else a["sym"]


def text(a: dict, v: Optional[float] = None) -> str:
    """Alarmın tek cümlelik tanımı. Okunamayan kayıt ham haliyle yazılır."""
    f, w, c = a["field"], _val(a), code_of(a)
    if a.get("why"):
        return " ".join(str(x) for x in (c, f, a["op"], a["value"]) if x)[:120]
    nm = FIELDS[f][0]
    if f == "tarama":
        return f"Taramaya yeni giren hisse: {w}"
    if f == "kosul":
        return f"{c}: {w}"
    if f == "kap":
        return f"{c}: yeni KAP bildirimi" + (f" (“{w}”)" if w else "")
    if f == "bilanco":
        return f"{c}: bilanço açıklanınca"
    if f == "sec":
        return f"{c}: SEC'e önemli bildirim verince" if c else "İzleme listem ve portföyüm: bir şirket SEC'e önemli bildirim verince"
    if f in ("zirve", "dip"):
        return f"{c}: {tr.lower(nm[0]) + nm[1:]}"
    if f in CROSS:
        return f"{c}: {tr.lower(nm[0]) + nm[1:]}" + {">": ", yukarı", "<": ", aşağı"}.get(a["op"], "")
    s = f"{c} {tr.lower(nm) if f != 'rsi' and f not in ('fk', 'pddd') else nm} {_f(f, w, _dec(a['sym']), True)}{_own(a['sym']) if f == 'px' else ''} {OPS[a['op']]}"
    return s + (f" · şu an {_f(f, v, _dec(a['sym']))}" if v is not None else "")


# --- veri -----------------------------------------------------------------------------------------------------
def _st(a: dict) -> dict:
    try:
        v = json.loads(a["state"]) if a.get("state") else {}
    except (ValueError, TypeError):
        v = {}
    if isinstance(v, int) and a["field"] == "kap" and v > 1:      # eski sürümün kaydı: son görülen bildirim numarası
        return {"base": v, "seen": [], "from": ""}
    return v if isinstance(v, dict) else {}


def _hist(sym: str, adj: str, days: int = 460) -> Dict[str, list]:
    h = bars.hist(sym, tr.ymd(cal.date() - dt.timedelta(days=days)), adj=adj, fresh=False)
    ix = [i for i, c in enumerate(h["c"]) if c is not None]
    return {k: [h[k][i] for i in ix] for k in ("d", "h", "l", "c", "v", "val")}


def _limit(kind: str, bd: int, last: int) -> int:
    """Günlük barların hangi güne kadar değerlendirileceği. Bültenler yeniden eskiye iner: arada inmemiş gün varsa ötesine geçilmez ki o gün atlanmasın."""
    if kind not in ("EQ", "ETF"):
        return last if kind == "IDX" or kind in inst.WORLD else min(last, tr.ymd(cal.date() - dt.timedelta(days=1)))
    if last <= bd:
        return last
    have = set(mdb.col("SELECT d FROM files WHERE src='thb' AND d>? AND status IN ('ok','yok')", bd))
    old = tr.ymd(cal.date() - dt.timedelta(days=WAIT))
    d, out = bd, bd
    while d < last:
        d = cal.next_trading_day(d)
        if d not in have and d > old:
            break
        out = d
    return min(out, last)


def _done(r: dict, b: Optional[borsa.Borsa], d: int) -> bool:
    """Depodaki son mum bitmiş bir günün mü? Kaynak seans sürerken yarım mumu da verir; o, mum inerken gün bitmişse tamdır."""
    if mdb.val("SELECT src FROM bars WHERE inst=? AND d=?", r["id"], d) == bars.SRC["kot"]:      # kotasyondan, seans bittikten sonra yazılmış
        return True
    src = r["meta"].get("src") or ""
    parts = [x["sym"] for x in map(inst.find, expr.symbols(expr.parse(src[1:]))) if x] if src.startswith("=") else [r["sym"]]
    ss = borsa.sessions(b, tr.to_date(d)) if b else []
    end = ss[-1][1] if ss else dt.datetime.combine(tr.to_date(d) + dt.timedelta(days=1), dt.time(3 if r["kind"] == "CRY" else 0), cal.TZ)      # kripto günü 00.00 UTC'de biter
    return (min((bars._state(s) for s in parts), default=0) or time.time()) >= end.timestamp()


class _Data:
    """Bir sembolün alarm için gereken verisi: son kotasyon ve düzeltilmiş günlük seri. b: BIST dışındaysa borsası; ana endekste o ülkeninki."""

    def __init__(self, sym: str, adj: str = "split"):
        self.sym, self.q = sym, quotes.get(sym)
        self.kind = self.q["kind"]
        self.r = inst.get(sym) if self.kind in inst.WORLD else None
        self.b = borsa.of(self.r) if self.kind in inst.FOREIGN else borsa.by_index(sym) if self.kind == "W" else None
        self.h = _hist(sym, adj)
        if self.r and self.h["d"] and not _done(self.r, self.b, self.h["d"][-1]):
            self.h = {k: v[:-1] for k, v in self.h.items()}
        self.fs = self.fd = 1.0
        last = self.h["d"][-1] if self.h["d"] else 0
        qd = self.q["d"] or 0
        if self.kind == "EQ" and qd > last:
            for _, a, b in steps(sym[3:], last, qd):
                self.fs, self.fd = self.fs * a, self.fd * b
            k = self.fs * (self.fd if adj == "all" else 1.0)
            if k != 1:
                for f in ("h", "l", "c"):
                    self.h[f] = [None if x is None else x * k for x in self.h[f]]
        self.last = last
        self.fresh = qd > last and self.q["px"] is not None and not self._bad()

    def _bad(self) -> bool:
        """BIST'te günlük marj en çok %20'dir. Daha büyük sıçrama ya henüz işlenmemiş sermaye işlemi ya da bozuk kotasyondur."""
        if self.kind in inst.FOREIGN and jumped(self.r):
            raise UserError("Fiyat bir bölünme kadar değişmiş görünüyor; geçmiş yeniden inince denetlenecek")
        p = self.prev()
        return self.kind in BIST and bool(p) and abs(self.q["px"] / p - 1) > 0.25

    def prev(self) -> Optional[float]:
        """Düzeltilmiş önceki kapanış."""
        if self.kind == "EQ" and self.last and self.last == cal.prev_trading_day(self.q["d"] or cal.today()):
            c = mdb.val("SELECT c FROM bars WHERE inst=? AND d=?", inst.iid(self.sym), self.last)
            return c * self.fs * self.fd if c else None
        p = self.q["prev"]
        paid = mdb.val("SELECT SUM(v) FROM wca WHERE inst=? AND typ='T' AND d=?", self.r["id"], self.q["d"] or 0) if p and self.kind in inst.FOREIGN else None
        return p - paid if paid and paid < 0.8 * p else p


# --- değerlendirme -----------------------------------------------------------------------------------------------
def _margin(field: str, w: float) -> float:
    """Tekrarlı alarmın yeniden kurulması için eşikten ne kadar uzaklaşması gerektiği: eşikte gidip gelen fiyat her seferinde çalmasın."""
    return abs(w) * 0.005 if field in ("px", "fk", "pddd") else {"rsi": 1.0, "dy": 0.05, "yab_w": 0.05, "kosul": 0.0}.get(field, 0.25)


def _walk(a: dict, st: dict, w: float, pts: List[tuple]) -> List[dict]:
    """pts: [(gün, en düşük, en yüksek, son, canlı mı)] sırayla. Tetiklenen anları döner, durumu ilerletir."""
    up, f, out = a["op"] == ">", a["field"], []
    for d, lo, hi, last, live in pts:
        if f in DAILY and st.get("pd") != d:
            st["pd"], st["hit"] = d, 0
        x = hi if up else lo
        if x is not None and (x >= w if up else x <= w) and not st.get("hit"):
            if d != st.get("fd"):
                out.append({"d": d, "v": x, "last": last, "live": live})
                st["fd"] = d
            st["hit"] = 1
        if st.get("hit") and last is not None and f not in DAILY:
            m = _margin(f, w)
            if last < w - m if up else last > w + m:
                st["hit"] = 0
    return out


def _marks(a: dict, st: dict, pts: List[tuple]) -> List[dict]:
    """Güne ait olaylar. pts: [(gün, yön ya da 0, değer, canlı mı)]"""
    out = []
    for d, k, v, live in pts:
        if not k or (a["op"] == ">" and k < 0) or (a["op"] == "<" and k > 0):
            continue
        fd = st.get("fd")
        if fd and (tr.to_date(d) - tr.to_date(fd)).days < COOL.get(a["field"], 1):
            continue
        out.append({"d": d, "v": v, "last": v, "live": live, "k": k})
        st["fd"] = d
    return out


def _peak(v: List[float], n: int, up: bool) -> List[float]:
    """Son n günün en yükseği (en düşüğü). Geçmişi n günden kısa hissede eldeki kadarıyla."""
    q: deque = deque()
    out = []
    for i, x in enumerate(v):
        while q and (v[q[-1]] <= x if up else v[q[-1]] >= x):
            q.pop()
        q.append(i)
        if q[0] <= i - n:
            q.popleft()
        out.append(v[q[0]])
    return out


def _column(field: str, h: Dict[str, list]) -> List[Any]:
    """Alanın her gün için değeri; olay alanlarında 1, −1 ya da 0."""
    c, n = h["c"], len(h["c"])
    if field == "rsi":
        return ta.rsi(c, 14)
    if field in ("sma50", "sma200"):
        return [None if s is None else (x / s - 1) * 100 for x, s in zip(c, ta.sma(c, int(field[3:])))]
    hi, lo = [x if x is not None else y for x, y in zip(h["h"], c)], [x if x is not None else y for x, y in zip(h["l"], c)]
    if field == "hi52":
        return [(x / s - 1) * 100 if s and i > 20 else None for i, (x, s) in enumerate(zip(c, _peak(hi, 250, True)))]
    if field == "lo52":
        return [(x / s - 1) * 100 if s and i > 20 else None for i, (x, s) in enumerate(zip(c, _peak(lo, 250, False)))]
    if field == "rvol":
        s = h["val"] if any(h["val"][:-1]) else h["v"]                # yabancı hissenin geçmişinde tutar yok, adet var; son kotasyonun tutarı onunla karışmasın
        v = [x or 0 for x in s]
        return [v[i] / (sum(v[i - 20:i]) / 20) if i >= 20 and s[i] is not None and sum(v[i - 20:i]) else None for i in range(n)]
    if field in ("zirve", "dip"):
        if field == "zirve":
            t = _peak(hi, 250, True)
            return [0] * min(n, 60) + [1 if hi[i] > t[i - 1] else 0 for i in range(60, n)]
        t = _peak(lo, 250, False)
        return [0] * min(n, 60) + [-1 if lo[i] < t[i - 1] else 0 for i in range(60, n)]
    a = c if field in ("x50", "x200") else ta.sma(c, 50)
    b = ta.sma(c, 50 if field == "x50" else 200)
    return [0] + [ta.cross(a[i - 1:i + 1], b[i - 1:i + 1]) for i in range(1, n)]


def _live(x: _Data) -> Dict[str, list]:
    """Günlük seriye bugünün kotasyonu eklenmiş hali."""
    h = {k: list(v) for k, v in x.h.items()}
    if x.fresh:
        q = x.q
        for k, v in (("d", q["d"]), ("h", q["h"]), ("l", q["l"]), ("c", q["px"]), ("v", q["vol"]), ("val", q["val"])):
            h[k].append(v)
    return h


def _seen_range(x: _Data, st: dict, born: float) -> Tuple[float, float]:
    """Önceki denetimden beri görülen (en düşük, en yüksek). Günün en yükseği ancak yeniyse sayılır: alarm kurulmadan önceki hareket çaldırmaz."""
    q, o = x.q, st.get("q") or {}
    lo = hi = q["px"]
    if not o:
        return lo, hi
    day = x.kind in BIST or x.b is not None                       # günü borsasının günü olan
    if x.b and q["d"] != o.get("d") and q["d"] == _first(x, born) and not _early(x, q["d"], born):
        return lo, hi                                             # kurulurken yalnız önceki seansın fiyatı vardı: bu seansın o ana kadarki aralığı bilinmiyor
    if day:
        new = q["d"] != o.get("d")
    elif x.kind == "CRY":                                        # en yüksek son 24 saatin kayan penceresidir
        new = time.time() - (o.get("t") or 0) >= 86400
    else:                                                        # dünya: yeni açılış fiyatı yeni seans demektir
        new = q["o"] is not None and q["o"] != o.get("o")
    h, l = q["h"], q["l"]
    if h is not None and ((new and (day or x.kind == "CRY" or h != o.get("h"))) or (o.get("h") is not None and h > o["h"] * (1 + 1e-9))):
        hi = max(hi, h)
    if l is not None and l > 0 and ((new and (day or x.kind == "CRY" or l != o.get("l"))) or (o.get("l") is not None and l < o["l"] * (1 - 1e-9))):
        lo = min(lo, l)
    return lo, hi


def _remember(x: _Data, st: dict, upto: int) -> None:
    q = x.q
    st["q"] = {"d": q["d"], "o": q["o"], "h": q["h"], "l": q["l"], "t": int(time.time())}
    if x.fresh:                                                   # bültenden gelen gün "izlendi" sayılmaz; o gün bar olarak ayrıca değerlendirilir
        s = st.setdefault("days", {})
        a = s.get(str(q["d"])) or [q["h"], q["l"]]
        s[str(q["d"])] = [max((z for z in (a[0], q["h"], q["px"]) if z is not None), default=None), min((z for z in (a[1], q["l"], q["px"]) if z is not None), default=None)]
        for k in sorted(s)[:-6]:
            s.pop(k)
    st["bd"] = max(st.get("bd") or 0, upto)


def _missed(x: _Data, st: dict, first: int, upto: int) -> List[int]:
    """Henüz bakılmamış kapanmış günlerin sırası."""
    return [i for i, d in enumerate(x.h["d"]) if (st.get("bd") or 0) < d <= upto and d >= first]


def _early(x: _Data, d: int, ts: float) -> bool:
    """Alarm d gününün seansı açılmadan mı kuruldu? Öyleyse günün bütün hareketi alarmdan sonradır."""
    t = dt.datetime.fromtimestamp(ts, cal.TZ)
    if x.b:
        ss = borsa.sessions(x.b, tr.to_date(d))
        return t < ss[0][0] if ss else borsa.day_of(x.b, ts) < d
    return t.time() < (cal.session(t.date())[0] if x.kind in BIST + ("FUT",) else dt.time(0))


def _first(x: _Data, ts: float) -> int:
    """Alarmdan sonra kapanan ilk seansın günü. Tokyo kapandıktan sonra kurulan alarm o günün mumuna bakmaz."""
    if not x.b:
        return day_at(ts)
    t = borsa.local(x.b, dt.datetime.fromtimestamp(ts, cal.TZ))
    ss = borsa.sessions(x.b, t.date())
    return tr.ymd(t.date() + dt.timedelta(days=1 if ss and t >= ss[-1][1] else 0))


def _path(a: dict, st: dict, w: float) -> List[dict]:
    """Fiyat ve günlük değişim: gün gün en düşük, en yüksek, kapanış; sonra canlı kotasyon."""
    pct = a["field"] == "pct"
    x = _Data(a["sym"], "all" if pct else "split")
    h, first = x.h, _first(x, a["created"])
    upto = _limit(x.kind, st.get("bd") or 0, x.last)
    pts = []
    for i in _missed(x, st, first, upto):
        d, hi, lo, c = h["d"][i], h["h"][i], h["l"][i], h["c"][i]
        s = (st.get("days") or {}).get(str(d))
        if s:                                                     # gün içinde izlenmişti: yalnız izlenenin dışına taşan sayılır
            hi, lo = (hi if hi and s[0] and hi > s[0] * (1 + 1e-6) else c), (lo if lo and s[1] and lo < s[1] * (1 - 1e-6) else c)
        elif d == first and not _early(x, d, a["created"]):       # kurulduğu günün alarmdan önceki hareketi sayılmaz
            hi = lo = c
        hi, lo = max(hi or c, c), min(lo or c, c)
        if pct:
            p = h["c"][i - 1] if i else None
            if not p:
                continue
            hi, lo, c = (hi / p - 1) * 100, (lo / p - 1) * 100, (c / p - 1) * 100
        pts.append((d, lo, hi, c, False))
    if x.fresh or (x.q["px"] is not None and not x.h["d"]):
        lo, hi = _seen_range(x, st, a["created"])
        c = x.q["px"]
        p = x.prev() if pct else 1
        if p:
            pts.append((x.q["d"] or cal.today(), *((z / p - 1) * 100 if pct else z for z in (lo, hi, c)), True))
    ev = _walk(a, st, w, pts)
    _remember(x, st, upto)
    return ev


def _daily(a: dict, st: dict, w: Optional[float]) -> List[dict]:
    """Günlük seriden hesaplanan düzey ve olaylar."""
    x = _Data(a["sym"])
    h = _live(x)
    upto, first = _limit(x.kind, st.get("bd") or 0, x.last), _first(x, a["created"])
    col = _column(a["field"], h)
    ix = _missed(x, st, first, upto) + ([len(h["d"]) - 1] if x.fresh else [])
    if a["field"] in EVENT:
        ev = _marks(a, st, [(h["d"][i], col[i], (h["h"][i] or h["c"][i]) if a["field"] == "zirve" else (h["l"][i] or h["c"][i]) if a["field"] == "dip" else h["c"][i], i == len(h["d"]) - 1 and x.fresh) for i in ix])
    else:
        ev = _walk(a, st, w, [(h["d"][i], col[i], col[i], col[i], i == len(h["d"]) - 1 and x.fresh) for i in ix if col[i] is not None])
    _remember(x, st, upto)
    return ev


# --- tarama dili ----------------------------------------------------------------------------------------------------
def _market(sym: str) -> str:
    """Yabancı hissenin borsası; BIST'te boş."""
    b = borsa.of(inst.get(sym)) if sym.split(":")[0] in inst.FOREIGN else None
    return b.id if b else ""


def _match(q: str, m: str = "") -> List[str]:
    """Ölçüte uyan hisselerin kodları. m: hissenin kendi borsası; verilmemişse ölçütün başında yazılan evren (“ALMANYA fk<10”)."""
    e = evren.ayir(q) if not m else evren.Evren(m, "", q, "")
    return [c.partition(":")[2] or c for c in evren.of(e.m, e.ix).run(e.q)[0]]


def _snap_value(a: dict) -> Optional[float]:
    code, m = a["sym"].split(":", 1)[1], _market(a["sym"])
    if a["field"] == "kosul":
        return 1.0 if code in _match(_val(a), m or "TR") else 0.0
    return (yurtdisi.snap(m) if m else market.snap(True))[1].get(code, {}).get(a["field"])


# --- kurma ve denetim --------------------------------------------------------------------------------------------------
def _arm(a: dict) -> dict:
    """Başlangıç durumu: kurulduğu andaki veri. Zaten sağlanan koşul "sağlanmış" sayılır; önce bozulmalı ki yeniden çalsın."""
    f = a["field"]
    if f in FEED:
        return {"base": 0, "seen": [], "from": dt.datetime.fromtimestamp(a["created"], cal.TZ).strftime("%Y-%m-%d %H:%M:%S")}
    if f == "sec":
        return {"seen": [], "from": a["created"]}
    if f == "tarama":
        return {"in": sorted(_match(_val(a))), "seen": {}}
    st: dict = {}
    if f in SNAP:
        w = 0.5 if f == "kosul" else float(_val(a))
        v = _snap_value(a)
        st["hit"] = int(v is not None and (v >= w if a["op"] == ">" else v <= w))
        return st
    x = _Data(a["sym"], "all" if f == "pct" else "split")
    q, h = x.q, _live(x)
    if f in EVENT:
        col = _column(f, h)
        if col and col[-1]:
            st["fd"] = h["d"][-1]
    else:
        w = float(_val(a))
        if f == "px":
            v = q["px"]
        elif f == "pct":
            v = q["pct"]
            st["pd"] = q["d"]
        else:
            v = next(iter(_column(f, h)[-1:]), None)
            st["pd"] = h["d"][-1] if h["d"] else None
        st["hit"] = int(v is not None and (v >= w if a["op"] == ">" else v <= w))
    if x.r and f in LEVEL + EVENT and not x.h["d"]:                  # geçmiş gelince yeniden kurulur; o an zaten sağlanan koşul çaldırmaz
        st["bos"] = 1
    st["bd"] = x.last
    st["vd"] = max(q["d"] or 0, x.last)
    _remember(x, st, x.last)
    return st


def _rescale(a: dict, st: dict) -> None:
    """Pay sayısı değişince fiyat eşiği de çevrilir; yoksa "altına inince" alarmı bedelsiz günü boşuna çalar."""
    if a["field"] != "px" or a["sym"].split(":")[0] not in inst.STOCKS or not st.get("vd"):
        return
    code, d0, d1, i = a["sym"].split(":", 1)[1], st["vd"], cal.today(), inst.iid(a["sym"])
    ev = [(d, k) for d, k, _ in steps(code, d0, d1) if k != 1] if a["sym"].startswith("EQ:") else [(d, 1 / k) for d, k in splits(i) if d0 < d <= d1]
    if not ev:
        return
    last = max(quotes.get(a["sym"])["d"] or 0, mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", i, default=0) if i else 0)
    k = 1.0
    for d, x in ev:
        if d <= last:                                             # yeni fiyat henüz görülmediyse eşik de bekler
            k *= x
            st["vd"] = d
    if k == 1:
        return
    old = float(_val(a))
    new = round(old * k, 4)
    a["value"] = json.dumps(new)
    for z in ("h", "l", "o"):                                     # önceki günün izleri de yeni birime çevrilir
        if (st.get("q") or {}).get(z) is not None:
            st["q"][z] *= k
    st["days"] = {d: [None if y is None else y * k for y in v] for d, v in (st.get("days") or {}).items()}
    st["note"] = f"{'Sermaye işlemi' if a['sym'].startswith('EQ:') else 'Bölünme'} nedeniyle eşik {tr.fmt(old)} → {tr.fmt(new)} oldu ({tr.day(st['vd'])})"
    udb.ex("UPDATE alerts SET value=? WHERE id=?", a["value"], a["id"])


def _sentence(a: dict, ev: List[dict]) -> str:
    f, c, dec = a["field"], code_of(a), _dec(a["sym"])
    e = ev[-1] if a["repeat"] else ev[0]
    own = _own(a["sym"])
    when = "" if e["live"] and not (own and e["d"] != cal.today()) else f"{tr.day(e['d'], False)} · "      # yabancı borsanın son seansı dün ya da cuma olabilir
    more = f" (son denetimden beri {len(ev)} kez)" if len(ev) > 1 else ""
    bas = when + c
    if f == "kosul":
        return f"{c}: koşul gerçekleşti · {_val(a)}"
    if f == "zirve" or f == "dip":
        v = tr.fmt(e["v"], dec) + own
        s = f"{bas} yeni 52 hafta zirvesi: {v}" if f == "zirve" else f"{bas} yeni 52 hafta dibi: {v}"
    elif f in CROSS:
        up = e["k"] > 0
        if f == "gc":
            s = f"{bas} · 50 günlük ortalama 200 günlüğü yukarı kesti" if up else f"{bas} · 50 günlük ortalama 200 günlüğü aşağı kesti"
        else:
            s = f"{bas} · fiyat {f[1:]} günlük ortalamayı yukarı kesti" if up else f"{bas} · fiyat {f[1:]} günlük ortalamayı aşağı kesti"
    else:
        w = float(_val(a))
        nm = bas if f == "px" else bas + " · " + (FIELDS[f][0] if f in ("rsi", "fk", "pddd") else tr.lower(FIELDS[f][0]))
        w_, v_ = _f(f, w, dec, True) + (own if f == "px" else ""), _f(f, e["v"], dec)
        touch = abs(e["v"] - e["last"]) > 1e-9 and not (e["last"] >= w if a["op"] == ">" else e["last"] <= w)
        s = f"{nm} {w_} üstüne çıktı: {v_}" if a["op"] == ">" else f"{nm} {w_} altına indi: {v_}"
        if touch:
            s += f", sonra {_f(f, e['last'], dec)}" if e["live"] else f", kapanış {_f(f, e['last'], dec)}"
    if not e["live"] and f in PATH + LEVEL:
        try:
            v = look(a)["v"]
            s += f". Şu an {_f(f, v, dec)}" if v is not None else ""
        except (UserError, FetchError):
            pass
    return s + more


def _feed(a: dict, st: dict) -> List[Tuple[str, dict]]:
    """Yeni KAP bildirimleri. Alarmdan önce yayımlanmış ama depoya sonradan gelen bildirim sayılmaz; sırası karışık gelen atlanmaz."""
    q = "SELECT k.idx,k.ts,k.subject,k.summary,k.fold,k.year,k.period FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND s.idx>? AND k.ts>=?"
    if a["field"] == "bilanco":
        q += " AND k.cls='FR' AND k.subject LIKE 'Finansal Rapor%'"
    seen = set(st.get("seen") or [])
    ws = [tr.fold(x) for x in str(_val(a) or "").split(",") if x.strip()]
    out = []
    for r in mdb.rows(q + " ORDER BY k.idx", a["sym"][3:], st.get("base") or 0, st.get("from") or ""):
        if r["idx"] in seen:
            continue
        seen.add(r["idx"])
        if ws and not any(w in (r["fold"] or "") for w in ws):
            continue
        if a["field"] == "bilanco":
            n = {3: "3 aylık", 6: "6 aylık", 9: "9 aylık", 12: "yıllık"}.get(kapx.donem(r) % 100, "")
            out.append((f"{code_of(a)}: {r['year'] or ''} {n} bilançosu açıklandı".replace("  ", " "), {"kap": r["idx"]}))
        else:
            out.append((f"{code_of(a)}: {r['subject']}" + (f" · {r['summary']}" if r["summary"] else ""), {"kap": r["idx"]}))
    s = sorted(seen)
    if len(s) > 200:
        st["base"], s = s[-101], s[-100:]
    st["seen"] = s
    return out


def _scan(a: dict, st: dict) -> List[str]:
    """Koşula yeni giren hisseler. Sınırda girip çıkan hisse beş günde bir kereden çok bildirilmez."""
    now, was, seen, d = _match(_val(a)), set(st.get("in") or []), st.get("seen") or {}, cal.today()
    new = [c for c in now if c not in was and not (seen.get(c) and (tr.to_date(d) - tr.to_date(seen[c])).days < 5)]
    for c in new:
        seen[c] = d
    st["in"], st["seen"] = sorted(now), {c: x for c, x in seen.items() if (tr.to_date(d) - tr.to_date(x)).days < 30}
    return new


def _one(a: dict) -> int:
    """Tek alarmı denetler; çaldıysa bildirim sayısını döner."""
    f, st = a["field"], _st(a)
    if st.get("bos") and not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", inst.iid(a["sym"]) or 0):
        raise UserError("Fiyat geçmişi henüz inmedi; gelince denetlenecek")
    if not st or st.get("bos"):
        udb.ex("UPDATE alerts SET state=? WHERE id=?", json.dumps(_arm(a)), a["id"])
        return 0
    before = json.dumps(st, sort_keys=True)
    msgs: List[Tuple[str, Optional[float], dict]] = []
    if f in FEED + ("sec",):
        xs = olaydefteri.alarm(a["sym"], st) if f == "sec" else _feed(a, st)
        if not a["repeat"]:
            xs = xs[:1]
        if len(xs) > 3:                                           # program uzun süre kapalıydı: tek bildirimde toplanır
            msgs = [(f"{code_of(a) or 'SEC'}: {len(xs)} yeni bildirim. " + " · ".join((m.split(": ", 1)[-1] if a["sym"] else m)[:70] for m, _ in xs[-3:]), None, xs[-1][1])]
        else:
            msgs = [(m, None, x) for m, x in xs]
    elif f == "tarama":
        cs = _scan(a, st)
        if cs:
            msgs = [(f"Taramaya {len(cs)} yeni hisse girdi: {', '.join(cs[:12])}{' …' if len(cs) > 12 else ''} · {_val(a)}", float(len(cs)), {})]
    else:
        _rescale(a, st)
        if f in SNAP:
            v = _snap_value(a)
            w = 0.5 if f == "kosul" else float(_val(a))
            ev = _walk(a, st, w, [(cal.today(), v, v, v, True)]) if v is not None else []
        elif f in PATH:
            ev = _path(a, st, float(_val(a)))
        else:
            ev = _daily(a, st, None if f in EVENT else float(_val(a)))
        if ev:
            e = ev[-1] if a["repeat"] else ev[0]
            msgs = [(_sentence(a, ev), None if f == "kosul" else e["v"], {"d": e["d"]})]
    if msgs or json.dumps(st, sort_keys=True) != before:
        _save(a, st, msgs)
    return len(msgs)


def _save(a: dict, st: dict, msgs: List[Tuple[str, Optional[float], dict]]) -> None:
    now = time.time()
    with udb.tx() as c:
        c.execute("UPDATE alerts SET state=? WHERE id=?", (json.dumps(st), a["id"]))
        for m, v, x in msgs:
            c.execute("INSERT INTO alert_log(alert,at,sym,msg,value) VALUES(?,?,?,?,?)", (a["id"], now, x.get("sym") or a["sym"], m[:300], v))
        if msgs:
            c.execute("UPDATE alerts SET fired=?" + ("" if a["repeat"] else ", active=0") + " WHERE id=?", (now, a["id"]))
    for m, _, x in msgs:
        bus.publish("alert", dict({"id": a["id"], "sym": a["sym"], "msg": m, "note": a["note"] or "", "at": now}, **x))


# --- tazelik --------------------------------------------------------------------------------------------------------------
def _symbols(rows: List[dict]) -> List[dict]:
    out: Dict[str, dict] = {}
    for a in rows:
        if a["field"] in PATH + LEVEL + EVENT and a["sym"]:
            try:
                xs = expr.symbols(expr.parse(a["sym"])) if expr.is_expr(a["sym"]) else [a["sym"]]
            except UserError:                                     # bozuk ifade: nedeni denetimde yazılır
                continue
            for s in xs:
                r = inst.find(s)
                if r is None and s.split(":")[0] in inst.FOREIGN and _due("tanı:" + s, 3600):
                    r = inst.discover(s.split(":", 1)[1])          # piyasa deposu yeniden kurulmuşsa elle eklenmiş yabancı kod listede yoktur
                if r:
                    out[r["sym"]] = r
    return list(out.values())


def _due(k: str, every: float) -> bool:
    if time.time() < _next.get(k, 0):
        return False
    _next[k] = time.time() + every
    return True


def _aged(r: dict) -> bool:
    """Geçmişi yenilenmeli mi: borsası kapandıktan sonra bir kez, sürekli işlem görende yarım günde bir. Seansta inen yarım mum kapanıştan sonra tamamlanır."""
    at, b = bars._state(r["sym"]), borsa.of(r) if r["kind"] in inst.FOREIGN else borsa.by_index(r["sym"]) if r["kind"] == "W" else None
    if b is None:
        return time.time() - at > 12 * 3600
    return at < borsa.last_close(b).timestamp() + 25 * 60 or r["kind"] in inst.FOREIGN and jumped(r)


def refresh(rows: List[dict]) -> None:
    """Alarmlı sembolleri sık yeniler. Düzenli iş yabancı hisseleri ve listede olmayanları çekmez; çekilmezse alarm hiç çalmaz.
    Kapalı borsanın kapanıştan sonra alınmış fiyatı yeniden sorulmaz; açık olanlarda sıra en eskidedir."""
    rs = _symbols(rows)
    try:
        eq = [r["code"] for r in rs if r["kind"] in ("EQ", "IDX")]
        if eq and cal.is_open() and _due("bist", 120):
            quotes.fetch_bist(eq[:100])
        known = {r["sym"] for r in inst.world(*inst.WORLD)}
        w = oldest([r for r in rs if r["kind"] in inst.WORLD and r["sym"] not in known and not (r["meta"].get("src") or "").startswith("=") and not settled(r)])
        few = [r for r in w if bars.source(r).startswith("yh:")]          # tek tek sorulur ki günün en yükseği ve hacmi de gelsin
        rest = [r for r in w if r not in few]
        if rest and _due("dunya", 180 if any(r["kind"] in inst.FOREIGN for r in rest) or cal.date().weekday() < 5 else 1800):
            quotes.fetch_world(rest[:100])
        if few and _due("dunya-tek", 60):
            quotes.fetch_world(few[:3])
        n = 0
        for r in rs:
            if n < 10 and r["kind"] in inst.WORLD + ("FON",) and (r["kind"] == "FON" or _aged(r)) and _due("gecmis:" + r["sym"], 1800 if r["kind"] in inst.FOREIGN + ("W",) else 6 * 3600):
                bars.ensure(r["sym"], 1800 if r["kind"] in inst.FOREIGN + ("W",) else 12 * 3600)
                n += 1
    except (FetchError, UserError) as e:
        log.info("Alarm kotasyonu yenilenemedi: %s", e)


def _signature(a: dict) -> tuple:
    """Verisi değişmemiş alarm yeniden hesaplanmaz."""
    if a["field"] in FEED:
        return (mdb.val("SELECT MAX(rowid) FROM kap"), mdb.val("SELECT COUNT(*) FROM kap_sym WHERE code=?", a["sym"][3:]))
    if a["field"] == "sec":                                      # yeni liste gelince; tek hissenin alarmı yalnız onun listesine bakar
        return tuple(mdb.row("SELECT COUNT(*) n, MAX(fetched) t FROM kv WHERE k " + ("= ?" if a["sym"] else "LIKE ?"), f"sec:dos:{edgar.cik(a['sym'])}" if a["sym"] else "sec:dos:%").values())
    if a["field"] in SNAP and _market(a["sym"]):
        q = quotes.get(a["sym"])
        return (q["px"], q["d"], int(time.time() / 3600), a["value"])
    if a["field"] in SNAP + ("tarama",):
        return (evren.surum(evren.ayir(str(_val(a))).m if a["field"] == "tarama" else ""), int(time.time() / 3600))
    if expr.is_expr(a["sym"]):
        return (time.time(),)
    q, i = quotes.get(a["sym"]), inst.iid(a["sym"])
    r = inst.get(a["sym"]) or {}
    own = r.get("kind") in ("FUT", "OPT", "FON", "MAC") or (r.get("meta", {}).get("src") or "").startswith("=")
    n = mdb.val("SELECT COUNT(*) FROM files WHERE src='thb'") if r.get("kind") in BIST else 0        # geriye doğru inen bülten son günü değiştirmez
    return (q["px"], q["h"], q["l"], q["d"], q["val"], int(time.time() / 3600) if own else mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", i), n or bars._state(a["sym"]), cal.today(), a["value"])


def run(ctx=None, force: bool = False) -> str:
    """Bütün etkin alarmları denetler. Aynı anda iki denetim çalışmaz: aynı olay iki kez bildirilmesin."""
    if not _busy.acquire(timeout=20 if force else 0.01):
        return "önceki denetim sürüyor"
    try:
        rows = load(True)
        if not rows:
            return "alarm yok"
        refresh([a for a in rows if not a["why"]])
        sec = [a["sym"] for a in rows if a["field"] == "sec" and not a["why"]]
        if sec and _due("sec", 600):
            olaydefteri.yokla(sec)
        n = bad = 0
        for a in rows:
            try:
                if a["why"]:
                    raise UserError(a["why"])
                if not day_at(a["created"]):                      # kuruluş anı okunamıyor: şimdi kurulmuş sayılır
                    a.update(created=time.time(), state=None)
                    udb.ex("UPDATE alerts SET created=?, state=NULL WHERE id=?", a["created"], a["id"])
                s = _signature(a)
                if not force and _sig.get(a["id"]) == s:
                    continue
                n += _one(a)
                _sig[a["id"]] = s
                ERR.pop(a["id"], None)
            except Exception as e:                                # tek alarmın hatası ötekileri susturmasın
                bad, known = bad + 1, isinstance(e, (UserError, FetchError))
                m = str(e) if known else f"Beklenmeyen hata: {type(e).__name__}. Sürerse “Durdur”, sonra “Yeniden kur”"
                if ERR.get(a["id"]) != m:                         # aynı neden her turda günlüğe yazılmasın
                    (log.info if known else log.exception)("Alarm %s denetlenemedi: %s", a["id"], e)
                ERR[a["id"]] = m
        return f"{len(rows)} alarm, {n} bildirim" + (f", {bad} alarm denetlenemedi" if bad else "")
    finally:
        _busy.release()


# --- ekran için ------------------------------------------------------------------------------------------------------------
def lines(sym: str) -> List[dict]:
    """Sembolün kurulu fiyat alarmları, grafikteki yatay çizgiler: {p seviye, ad açıklama, id}"""
    return [{"p": float(_val(a)), "ad": f"Alarm #{a['id']}", "id": a["id"]} for a in load(True) if a["sym"] == sym and a["field"] == "px" and not a["why"]]


def look(a: dict) -> dict:
    """Şu anki durum: {v değer, w eşik, gap uzaklık, hit sağlanıyor mu, q kotasyon, t açıklama}"""
    f = a["field"]
    out = {"v": None, "w": None, "gap": None, "hit": None, "q": None, "t": ""}
    if f in FEED:
        q = "SELECT k.* FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=?" + (" AND k.cls='FR' AND k.subject LIKE 'Finansal Rapor%'" if f == "bilanco" else "") + " ORDER BY k.idx DESC LIMIT 60"
        ws = [tr.fold(x) for x in str(_val(a) or "").split(",") if x.strip()]
        r = next((r for r in mdb.rows(q, a["sym"][3:]) if not ws or any(w in (r["fold"] or "") for w in ws)), None)
        out["t"] = f"Son eşleşen: {tr.day(r['d'])} · {r['subject']}" if r else "Son dönemde eşleşen bildirim yok"
        return out
    if f == "sec":
        ks = [a["sym"]] if a["sym"] else olaydefteri.izlenenler()
        x = olaydefteri.son_onemli(ks)
        out["t"] = (f"{len(ks)} hisse izleniyor. " if not a["sym"] and ks else "") + (f"Son önemli bildirim: {tr.day(x[1].b.gun)} · " + ("" if a["sym"] else x[0].partition(":")[2] + " · ") + " · ".join(x[1].adlar[:2]) if x else "Bildirim listesi daha alınmadı" if ks else "Portföyünde ve izleme listende SEC'e bildirim veren hisse yok")
        return out
    if f == "tarama":
        cs = _match(_val(a))
        out.update(v=float(len(cs)), t=f"Şu an koşulda {len(cs)} hisse: {', '.join(cs[:15])}{' …' if len(cs) > 15 else ''}" if cs else "Şu an koşula uyan hisse yok")
        return out
    if f in SNAP:
        v = _snap_value(a)
        if f == "kosul":
            out.update(hit=bool(v), t="Koşul şu an sağlanıyor" if v else "Koşul şu an sağlanmıyor")
            return out
        out["q"] = quotes.get(a["sym"])
    elif f == "px":
        out["q"] = quotes.get(a["sym"])
        v = out["q"]["px"]
    else:
        x = _Data(a["sym"], "all" if f == "pct" else "split")
        out["q"] = x.q
        if f == "pct":
            p = x.prev()
            v = (x.q["px"] / p - 1) * 100 if x.fresh and p else x.q["pct"]
        else:
            h = _live(x)
            col = _column(f, h)
            if f in EVENT:
                k = next((i for i in range(len(col) - 1, -1, -1) if col[i] and not (a["op"] == ">" and col[i] < 0) and not (a["op"] == "<" and col[i] > 0)), None)
                out["t"] = f"Son kez {tr.day(h['d'][k])}" + ({1: ", yukarı", -1: ", aşağı"}[col[k]] if f in CROSS else "") if k is not None else "Son 15 ayda olmadı"
                if f in ("x50", "x200") and h["c"]:
                    s = ta.sma(h["c"], int(f[1:]))[-1]
                    out.update(v=h["c"][-1], w=s, gap=(s / h["c"][-1] - 1) * 100 if s else None)
                elif f in ("zirve", "dip") and h["c"]:
                    z = (max(y if y is not None else c for y, c in zip(h["h"][-250:], h["c"][-250:])) if f == "zirve" else min(y if y is not None else c for y, c in zip(h["l"][-250:], h["c"][-250:])))
                    out.update(v=h["c"][-1], w=z, gap=(z / h["c"][-1] - 1) * 100)
                return out
            v = col[-1] if col else None
    w = float(_val(a))
    out.update(v=v, w=w)
    if v is not None:
        out["hit"] = v >= w if a["op"] == ">" else v <= w
        out["gap"] = (w / v - 1) * 100 if f in ("px", "fk", "pddd", "rvol") and v else w - v
    return out


def levels(sym: str) -> Dict[str, float]:
    """Günlük seriden hesaplanan düzeylerin şimdiki değeri. İzleme listesi, borsasının fotoğrafında teknik alanı olmayan hissede bunu gösterir."""
    try:
        h = _live(_Data(sym))
    except (UserError, FetchError):
        return {}
    return {f: v for f in LEVEL for v in _column(f, h)[-1:] if v is not None} if h["d"] else {}


def past(sym: str, field: str, op: str, value: Any, days: int = 365) -> Optional[List[int]]:
    """Alarm bir yıl önce tekrarlı kurulmuş olsaydı hangi günler çalardı. Geçmişi olmayan alanda None."""
    if field == "sec":
        return olaydefteri.onemli_gunler(sym, days)
    if field not in PATH + LEVEL + EVENT:
        return None
    pct = field == "pct"
    h = _hist(sym, "all" if pct else "split", days + (420 if field in ("zirve", "dip", "hi52", "lo52", "x200", "gc", "sma200") else 120))
    a, start = {"field": field, "op": op, "repeat": 1}, tr.ymd(cal.date() - dt.timedelta(days=days))
    ix = [i for i, d in enumerate(h["d"]) if d >= start and i]
    if not ix:
        return None
    if field in PATH:
        pts = []
        for i in ix:
            c, hi, lo = h["c"][i], h["h"][i] or h["c"][i], h["l"][i] or h["c"][i]
            p = h["c"][i - 1] if pct else 0
            pts.append((h["d"][i], *(((z / p - 1) * 100 if pct else z) for z in (lo, hi, c)), False))
        return [e["d"] for e in _walk(a, {}, float(value), pts)]
    col = _column(field, h)
    if field in EVENT:
        return [e["d"] for e in _marks(a, {}, [(h["d"][i], col[i], None, False) for i in ix])]
    return [e["d"] for e in _walk(a, {}, float(value), [(h["d"][i], col[i], col[i], col[i], False) for i in ix if col[i] is not None])]

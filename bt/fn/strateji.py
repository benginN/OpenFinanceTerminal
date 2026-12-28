"""Kuralı, faktörü ve olayı geçmişte sınayan ekranlar: BTST FKT OLAY"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import threading
import time
from bisect import bisect_left
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from .. import dil
from ..core import bus, cache, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..model import bars, borsa, ca, inst, kiyas, market, series, sina, stats, surum, uyelik, yurtdisi
from ..model import strat as T
from . import action, fn
from . import ui as U
from ._olaydefteri import sayim
from ._ortak import PRICED, ago, incoming, med
from ._pazar import pick

KINDS = tuple(k for k in PRICED if k not in ("RT", "OPT"))


# --- bültende bir kez hesaplanan ağır sonuçlar -----------------------------------------------------------------
_jobs: Dict[str, dict] = {}
_jl = threading.Lock()
CODE = hashlib.sha1(b"".join(Path(f).read_bytes() for f in (__file__, T.__file__, ca.__file__))).hexdigest()[:10]


def _stamp() -> str:
    """Programın sürümü ve geçmişin başladığı yıl. Program güncellenince ya da ilk kurulumda eski bültenler indikçe sonuç yeniden hesaplanır."""
    return f"strat {CODE} {(mdb.val('SELECT MIN(d) FROM files WHERE src=? AND status=?', 'thb', 'ok') or 0) // 10000}"


def _work(k: str, day: str, f: Callable, j: dict) -> None:
    def tick(i: int, n: int) -> None:
        j["pct"] = int(100 * i / max(1, n))
    try:
        v = f(tick)
        cache.write(k, v, _stamp(), day)
        mdb.ex("DELETE FROM kv WHERE substr(k,1,6)='strat:' AND fetched<?", time.time() - 10 * 86400)
        j["v"] = json.loads(json.dumps(v))                # depodan okunanla aynı biçim
    except (UserError, FetchError) as e:
        j["err"] = e
    except Exception:
        log.exception("Hesap tamamlanamadı: %s", k)
        j["err"] = UserError("Hesap tamamlanamadı", hint="Ayrıntı data/log altında.")
    with _jl:
        told = j["told"]
        if told and j["err"]:
            j["at"] = time.time()                         # haberi alan ekran yeniden sorar: nedeni görsün, aynı hesabı baştan başlatmasın
        else:
            _jobs.pop(k, None)
    j["done"].set()
    if told:
        bus.publish("snap", {"key": k})


def _begin(k: str, day: str, f: Callable, told: bool) -> dict:
    """Aynı hesap iki kez başlatılmaz; ikinci isteyen sürmekte olanı bekler."""
    with _jl:
        j = _jobs.get(k)
        if j is None or j["at"] and time.time() - j["at"] > 150:
            j = _jobs[k] = {"done": threading.Event(), "pct": 0, "told": told, "err": None, "v": None, "at": 0.0}
            threading.Thread(target=_work, args=(k, day, f, j), daemon=True, name="strat").start()
    return j


SABIR = 1.0          # ekranın hesabı bekleme süresinin çarpanı; sınamalar yavaş makinede de sonucu görsün diye büyütür


def daily(c, key: str, f: Callable[[Callable[[int, int], None]], Any], wait: float = 7.0) -> Any:
    """Sonuç bültenle birlikte eskir. Eskisi varsa hemen gösterilir; yenisi arka planda hesaplanıp ekran kendiliğinden yenilenir."""
    k, day = "strat:" + key, surum.rev()
    hit = cache.read(k)
    if hit and hit[3] != _stamp():
        hit = None
    if hit and hit[2] == day:
        return hit[0]
    j = _begin(k, day, f, bool(hit))
    if hit:
        c.warn(f"Sonuçlar {tr.day(int(hit[2][:8]))} bülteniyle; " + (f"yenisi hesaplanamadı: {j['err']}." if j["err"] else "yenisi hazırlanıyor."))
        return hit[0]
    if not j["done"].wait(wait * SABIR):
        with _jl:
            j["told"] = True
        if not j["done"].is_set():
            raise NoData(f"Hesaplanıyor, %{j['pct']}", "Bitince ekran kendiliğinden açılır.")
    if j["err"]:
        raise j["err"]
    return j["v"]


def hazir(k: str, ad: str, oku: Callable[[], Any], kur: Callable[[Callable[[int, int], None]], Any]) -> Any:
    """Bir kez kurulup saklanan büyük tablo: duruyorsa oku() verir, yoksa arka planda kurulur ve bitince ekran kendiliğinden açılır."""
    x = oku()
    if x:
        return x
    j = _begin("strat:" + k, surum.rev(), kur, False)
    if not j["done"].wait(4 * SABIR):
        with _jl:
            j["told"] = True
        if not j["done"].is_set():
            raise NoData(f"{ad}: geçmiş hazırlanıyor, %{j['pct']}", "Bir kez yapılır, bir iki dakika sürer. Bitince ekran kendiliğinden açılır.")
    if j["err"]:
        raise j["err"]
    x = oku()
    if not x:
        raise NoData("Geçmiş hazırlanamadı", "Ekranı birazdan yeniden aç.")
    return x


def dunya(id: str, ad: str) -> tuple:
    """Bir dünya endeksinin bugünkü üyelerinin on yıllık geçmişi: (tablo, seriler, bilgisi)"""
    return hazir("gecmis:" + id, ad, lambda: sina.dunya(id), lambda tick: sina.dunya_kur(id, tick))


def _key(*a) -> str:
    return hashlib.sha1(json.dumps(a, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


# === BTST =======================================================================================================
class Ready(NamedTuple):
    code: str
    name: str
    text: str
    enter: str
    leave: str = ""


READY = [
    Ready("sma", "50/200 ortalama", "50 günlük ortalama 200 günlüğün üstündeyken elde tutar", "sma(50) > sma(200)"),
    Ready("trend", "200 günün üstü", "Fiyat 200 günlük ortalamasının üstündeyken elde tutar", "kapanis > sma(200)"),
    Ready("ema", "Kısa ortalama kesişimi", "12 günlük üstel ortalama 26 günlüğü yukarı kesince alır, aşağı kesince satar", "kesisim(ema(12), ema(26))", "alt_kesisim(ema(12), ema(26))"),
    Ready("macd", "MACD", "MACD kendi ortalamasının üstündeyken elde tutar", "macd(12, 26) > macd_sinyal(12, 26, 9)"),
    Ready("super", "Süpertrend", "Süpertrend yukarı yöndeyken elde tutar", "supertrend(10, 3) = 1"),
    Ready("kanal", "Kanal kırılımı", "Önceki 20 günün zirvesi aşılınca alır, 10 günün dibi kırılınca satar", "kapanis > en_yuksek(20)", "kapanis < en_dusuk(10)"),
    Ready("bbk", "Bollinger kırılımı", "Üst bant aşılınca alır, orta bandın altına inince satar", "kapanis > bb_ust(20, 2)", "kapanis < sma(20)"),
    Ready("bbd", "Bollinger dönüşü", "Alt bandın altına inince alır, orta banda dönünce satar", "kapanis < bb_alt(20, 2)", "kapanis > sma(20)"),
    Ready("rsi", "RSI dönüşü", "RSI 30'un altına inince alır, 60'ı geçince satar", "rsi(14) < 30", "rsi(14) > 60"),
    Ready("rsi2", "Eğilim içinde geri çekilme", "Yükselen eğilimde iki günlük RSI 10'un altına inince alır, 5 günlük ortalamayı geçince satar", "rsi(2) < 10 ve kapanis > sma(200)", "kapanis > sma(5)"),
    Ready("mom", "12 aylık momentum", "Fiyat bir yıl öncesinin üstündeyken elde tutar", "getiri(252) > 0"),
    Ready("gore", "Endeksten güçlü", "Son 120 günde endeksini (XU100; yabancı hissede kendi borsasınınki) geçiyorsa ve 100 günlük ortalamanın üstündeyse elde tutar", "gore(120) > 0 ve kapanis > sma(100)"),
    Ready("hacim", "Hacimli yükseliş", "Ortalamanın iki katı hacimle %3'ten çok yükselince alır, 20 günlük ortalamanın altına inince satar", "degisim > 3 ve hacim > 2 * ort(hacim, 20)", "kapanis < sma(20)"),
    Ready("kis", "Kasım–nisan", "Yalnız kasımdan nisan sonuna kadar elde tutar", "ay >= 11 veya ay <= 4"),
    Ready("al-tut", "Al ve tut", "İlk gün alır, hiç satmaz", "kapanis > 0", "kapanis < 0"),
]
BY = {tr.fold(k): r for r in READY for k in (r.code, r.name)}
RSAY = {"sma": "ortalama kesişimi", "super": "super trend", "mom": "momentum", "kanal": "donchian"}      # adların sık kullanılan öteki söylenişleri
FGROUP = [("Fiyat ve hacim", "kapanis acilis yuksek dusuk hacim tutar degisim getiri gore fiyat"), ("Ortalama ve kanal", "sma ort ema wma en_yuksek en_dusuk bb_ust bb_alt supertrend sar"),
          ("Gösterge", "rsi macd macd_sinyal stok stok_d cci mfi cmf adx arti_di eksi_di atr oynaklik sapma zskor"), ("Kesişim ve sayma", "kesisim alt_kesisim say gecen mutlak enb enk"), ("Takvim", "gun ay ay_gunu")]


def _typed(c) -> str:
    """Komut satırına yazılan kural. "ay=12" orada seçenek sanılır, geri alınır."""
    t = " ".join(c.args + [f"{k} = {c.p[k]}" for k in c.p if k in T.FN]).replace("→", "->")
    return t if "(" in t or any(x in t.replace("->", "") for x in "<>=") else ""


def _named(args: List[str], names: Dict[str, List[str]], most: int = 1) -> Tuple[List[str], List[str]]:
    """Komutta doğal yazılmış adlar: OLAY geri alım, FKT PD/DD, FKT 52 hafta zirvesi. Uzun eşleşme önce gelir; ad kısaltılabilir (en az 4 harf). (anahtarlar, kalan sözcükler)"""
    f = lambda s: re.sub(r"\W", "", tr.fold(s))
    left = re.sub(r"\bbist ?(100|30)\b", lambda m: "XU" + m[1].zfill(3), " ".join(args), flags=re.I).split()      # evren seçenekleri kodla eşleşir
    H, hit = [(k, [f(x) for x in xs if x]) for k, xs in names.items()], {}
    for n in range(len(left), 0, -1):
        for i in range(len(left) - n + 1):
            if len(hit) == most or None in left[i:i + n]:
                continue
            q = f(" ".join(left[i:i + n]))
            if re.fullmatch(r"\d*|bist|xu\d*", q):
                continue
            for t in (q.__eq__, lambda h: len(q) > 3 and h.startswith(q), lambda h: len(q) > 3 and q in h):
                k = next((k for k, hs in H if any(t(h) for h in hs)), None)
                if k:
                    hit[i], left[i:i + n] = k, [None] * n
                    break
    return [hit[i] for i in sorted(hit)], [a for a in left if a is not None]


def _unknown(c, what: str, bist: str = "") -> None:
    """Tanınmayan sözcük sessizce yok sayılmaz. Seçenekler okunduktan sonra çağrılır; onların tanıdıkları c.args'tan çıkmıştır.
    Komutta yazılı seçenek sonradan denetimden değiştirildiyse sözcük c.args'ta kalır ama bilinmeyen değildir.
    bist: ekran yalnız BIST paylarını ölçüyorsa, yabancı hisseyle çağrıldığında nereye bakılacağı ({k} hissenin kodu)."""
    ops = {f(str(v)) for q in c.controls for o in q.get("options") or () for f, v in ((tr.upper, o[0]), (tr.fold, o[1]))}
    left = [a for a in c.args if tr.upper(a) not in ops and tr.fold(a) not in ops]
    r = next((r for r in map(inst.find, left) if r and r["kind"] in inst.FOREIGN), None) if bist and not _typed(c) else None
    if r:
        raise UserError(f"{c.fn.code} yalnız Borsa İstanbul paylarını ölçer; {r['code']} ({r['name']}) yabancı hisse", hint=bist.format(k=r["code"]))
    if left and not _typed(c) and not inst.listesiz():
        c.warn(f"“{' '.join(left)[:40]}” {what}")


def _rule(c) -> Tuple[str, str]:
    """Kural düzenleyiciden, komut satırından (THYAO BTST rsi(14)<30 -> rsi(14)>60) ya da hazır listeden gelir."""
    t, r = _typed(c), None
    if t:
        c.args = []
    else:
        hit, c.args = _named(c.args, {r.code: [r.code, r.name, RSAY.get(r.code, "")] for r in READY})
        r = BY[tr.fold(hit[0])] if hit else None
    if c.p.get("giris") is not None:
        c.args = []
        return c.p["giris"].strip(), (c.p.get("cikis") or "").strip()
    if t:
        a, _, b = t.partition("->")
        return a.strip(), b.strip()
    r = BY.get(tr.fold(c.p.get("h") or "")) or r or READY[0]
    return r.enter, r.leave


def _editor(c, enter: str, leave: str, err: str = "") -> dict:
    yaz = lambda s: dil.Ham(dil.kural(s))                      # adlar ve örnekler seçili dildeki yazımıyla; ikisi de okunur
    fns = [{"g": g, "f": [{"n": yaz(k), "d": T.FN[k].text, "e": yaz(T.FN[k].ex if T.FN[k].cond or not any(x in T.FN[k].ex for x in "<>=") else k + (T.FN[k].ex.split(k, 1)[1].partition(")")[0] + ")" if "(" in T.FN[k].ex else ""))} for k in ks.split()]} for g, ks in FGROUP]
    return U.custom("btst", {"t": "kural", "giris": enter, "cikis": leave, "err": err, "fns": fns, "ready": [{"n": r.name, "d": r.text, "g": yaz(r.enter), "c": yaz(r.leave)} for r in READY],
                             "saved": [dict(q, n=dil.Ham(q.get("n") or ""), g=yaz(q.get("g") or ""), c=yaz(q.get("c") or "")) for q in settings.load("btst.saved", [])]})


class Bench:
    """Bir sembolün test ortamı: fiyatlar, kıyas endeksi, nakit faizi, enflasyon ve kilitli günler.
    BIST'e özgü kurallar (tavan ve taban kilidi, kaydı eksik bölünme) yalnız BIST payında uygulanır."""

    def __init__(self, sym: str, kind: str, ccy: str, cash: bool = True, fresh: bool = True):
        self.kind = kind
        self.r = inst.get(sym) if kind in inst.FOREIGN else None
        self.ix = kiyas.of(self.r, weekly=True, fresh=fresh) if self.r else None
        h = bars.hist(sym, 0, adj="all", fresh=fresh)
        ok = [i for i, x in enumerate(h["c"]) if x]
        self.h = h = h if len(ok) == len(h["c"]) else {k: [v[i] for i in ok] for k, v in h.items()}
        self.d, self.n = h["d"], len(h["d"])
        self.odd: List[Tuple[int, float]] = []
        if kind == "EQ" and self.n > 1:
            for j, r in T.jumps(h["c"], 0, self.n - 1):
                k = h["o"][j] / h["c"][j - 1] if h["o"][j] and abs(math.log(h["c"][j] / h["o"][j])) < 0.25 else r
                for f in "ohlc":
                    h[f][:j] = [None if x is None else x * k for x in h[f][:j]]
                self.odd.append((self.d[j], (r - 1) * 100))
        self.ccy = ccy
        self.e = T.Eval(h, self._bench, T.other_col)
        self.lock = T.locks(h, ca.cumulative(sym[3:], h["d"], "all")) if kind == "EQ" and self.n else None
        self.cash, self.cname, self.cknown = T.cash_index(self.d, ccy)
        self.grow = [1.0] + [b / a for a, b in zip(self.cash, self.cash[1:])] if cash and self.cash else None
        try:
            self.cpi = series.cpi_daily() if ccy == "TRY" else None
        except (UserError, FetchError, ValueError):
            self.cpi = None

    @property
    def rival(self) -> str:
        """Kıyasın kısa adı."""
        return "XU100" if not self.r else self.ix.name if self.ix else ""

    @property
    def rival_long(self) -> str:
        if self.r:
            return f"{self.rival} (temettü {'dahil' if self.ix and inst.gross(self.ix.sym) else 'hariç'})"
        return "XU100 (temettü hariç)" if self.ccy == "TRY" else f"XU100 ({self.ccy}, temettü hariç)"

    def _bench(self, d: List[int]) -> List[Optional[float]]:
        """XU100 sembolün para biriminde; yabancı hissede kendi borsasının endeksi, zaten kendi parasında."""
        if self.r:
            if not self.ix:
                raise UserError(f"{self.r['code']} için kıyaslanacak bir endeks geçmişi yok", hint="Kuraldan gore(...) ölçütünü çıkar.")
            f = bars.asof(self.ix.d, self.ix.c)
            return [f(x) for x in d]
        v = T.bench_col(d)
        if self.ccy == "TRY":
            return v
        return [a / b if a and b else None for a, b in zip(v, T.other_col(f"FX:{self.ccy}TRY", d))]

    def bench(self, s: int = 0) -> Optional[List[float]]:
        """Karşılaştırma eğrisi; bir günü bile bilinmiyorsa çizilmez."""
        try:
            v = self._bench(self.d[s:])
        except (UserError, FetchError):
            return None
        return None if any(x is None for x in v) else v

    def run(self, enter, leave, opt: T.Opt, s: int) -> dict:
        return T.run(self.e, enter, leave, opt, s, self.grow, self.lock)

    def hold(self, opt: T.Opt, s: int) -> List[float]:
        """Aynı maliyetle al ve tut."""
        return T.simulate(self.e.O, self.e.H, self.e.L, self.e.C, [True] * self.n, [False] * self.n, T.Opt(opt.fee, opt.slip), s, self.grow, self.lock)["eq"]

    def m(self, eq: List[float], s: int, a: int = 0, b: int = 0) -> Dict[str, Any]:
        """eq'nun [a, b) günlerindeki ölçüleri; eq s'den başlar."""
        a, b = a or s, b or self.n
        return T.measure(self.d[a:b], eq[a - s:b - s], self.cash[a:b] if self.cash else None, self.cpi)

    def first(self, enter, leave, since: int) -> int:
        """Testin başladığı gün: kuralın hesaplanabildiği ve seçilen dönemin başladığı ilk gün."""
        v = self.e.ev(enter)
        if leave:
            self.e.ev(leave)
        k = T.first_known(v)
        if k is None or k > self.n - 40:
            raise NoData("Kural bu geçmişte hesaplanamıyor", f"Sembolün {self.n} günlük fiyatı var; ölçülerdeki gün sayılarını kısalt.")
        return min(max(k, bisect_left(self.d, since)), self.n - 40)


def _split(s: int, n: int) -> int:
    return s + int(round((n - s) * 0.7))


def _far(x: float) -> str:
    return f"{tr.fmt(abs(x), 1)} puan {'üstünde' if x >= 0 else 'altında'}"


def _pp(x: Optional[float], dec: int = 1) -> str:
    return "–" if x is None else tr.pct(x, dec)


@fn("BTST", "Strateji testi", "Analiz", kinds=KINDS, alias=("BACKTEST", "STRATEJI", "STRAT"), default="XU100", topics=("eod", "user", "snap"),
    desc="Yazdığın al-sat kuralını geçmişte sınar: komisyon, kayma, zarar kes, nakit faizi; al-tut'la karşılaştırma, ayar duyarlılığı ve aşırı uydurma sınamaları", ex="THYAO BTST")
def btst(c):
    """Kural dili: sma(50) > sma(200) · rsi(14) < 30 ve kapanis > sma(200) · kesisim(ema(12), ema(26)) · kapanis > en_yuksek(20) · hacim > 2*ort(hacim, 20).
    Bağlaçlar ve, veya, değil; geçmiş gün kapanis[1]. Komut satırında da yazılır: THYAO BTST rsi(14)<30 -> rsi(14)>60. Çıkış boşsa giriş koşulu bozulunca satılır."""
    a, b = _rule(c)
    g = c.opt("g", "Görünüm", [("oz", "Özet"), ("is", "İşlemler"), ("du", "Duyarlılık"), ("ev", "Öteki hisseler"), ("di", "Kural dili")])
    y = c.opt("y", "Dönem", [("0", "Tümü"), ("10", "10 yıl"), ("5", "5 yıl"), ("3", "3 yıl")])
    fee = c.num("kom", "Komisyon %", settings.get("commission_bps") / 100, 0, 5, w=56, tip="Her alış ve satışta. Varsayılanı AYAR ekranındaki komisyondur.")
    slip = c.num("kay", "Kayma %", 0.10, 0, 5, w=56, tip="Emrin açılış fiyatından ne kadar kötüye gerçekleşeceği. Az işlem gören hissede daha yüksek yaz.")
    stop = c.num("zk", "Zarar kes %", None, 0.1, 95, w=56)
    take = c.num("ka", "Kâr al %", None, 0.1, 1000, w=56)
    trail = c.num("iz", "İz süren %", None, 0.1, 95, w=56, tip="Alıştan sonraki en yüksek fiyatın bu kadar altına inince satılır.")
    hold = c.num("sure", "En çok gün", None, 1, 2000, w=56, tip="Alıştan bu kadar işlem günü sonra satılır.")
    cash = c.flag("faiz", "Nakit faizi", True, tip="Pozisyon yokken para gecelik faizde durur.")
    _unknown(c, f"kural ya da hazır strateji adı değil; {next((r.name for r in READY if (r.enter, r.leave) == (a, b)), 'yazdığın kural')} sınandı. Adlar Kural dili görünümünde.")
    if g == "di":
        return [_editor(c, a, b)] + _language()
    try:
        en, lv = T.parse(a), T.parse(b)
        if en is None:
            raise UserError("Alış koşulu boş", hint=T.Parser.HINT)
    except UserError as e:
        return [_editor(c, a, b, f"{e}. {e.hint}".replace("..", ".").strip()), U.note("Hazır bir stratejiyle başlamak için Stratejiler düğmesini kullan; bütün ölçüler Kural dili görünümünde.")]
    c.sub = T.show(en) + (f" → {T.show(lv)}" if lv else "")
    opt = T.Opt(fee / 100, slip / 100, (stop or 0) / 100, (take or 0) / 100, (trail or 0) / 100, int(hold or 0))
    if g == "ev":
        return [_editor(c, a, b)] + _peers(c, a, b, en, lv, opt, y, cash)
    B = Bench(c.sym, c.r["kind"], c.r["ccy"] or "TRY", cash)
    q = c.quote(fresh=False)
    incoming(c)
    if c.sources:
        c.sources[-1].update(as_of=tr.iso(B.d[-1]) if B.d else None, status="eod")
    if B.n < 60:
        raise NoData(f"{c.code} için {B.n} günlük fiyat var", "Test için en az 60 işlem günü gerekir.")
    if B.odd:
        c.warn("Kayıtlarda açıklayan bir sermaye işlemi olmayan fiyat sıçraması: " + ", ".join(f"{tr.day(d)} ({_pp(r, 0)})" for d, r in B.odd) + ". Bölünme sayılıp önceki fiyatlar buna göre düzeltildi.")
    ed = _editor(c, a, b)
    try:                                                    # sorun kuraldaysa düzenleyici ekranda kalır
        s = B.first(en, lv, ago(years=int(y)) if y != "0" else 0)
        if g == "du":
            return [ed] + _sensitivity(c, B, en, lv, opt, s)
        R = B.run(en, lv, opt, s)
        return [ed] + (_trades(c, B, R, s) if g == "is" else _summary(c, B, R, en, lv, opt, s, q))
    except UserError as e:
        return [ed, U.note(f"{e}. {e.hint}".strip(), "warn")]


def _state(B: Bench, R: dict) -> Tuple[str, str]:
    t = R["trades"][-1] if R["trades"] else None
    b = borsa.of(B.r)
    end = surum.last() if B.kind == "EQ" else borsa.last_day(b) if b else 0
    if end and B.d[-1] < tr.ymd(tr.to_date(end) - dt.timedelta(days=30)):
        return "İşlem görmüyor", f"son işlem günü {tr.day(B.d[-1])}"
    if R["want"] == "al":
        return "Alış sinyali", "koşul son kapanışta sağlandı"
    if R["want"] == "sat":
        return "Satış sinyali", f"{tr.day(B.d[t['i0']])} alışı, {_pp(t['ret'] * 100)}"
    if R["open"]:
        return "Pozisyonda", f"{tr.day(B.d[t['i0']])} alışı, {_pp(t['ret'] * 100)}"
    return "Nakitte", f"{tr.day(B.d[t['i1']])} gününden beri" if t else "hiç sinyal yok"


def _checks(B: Bench, R: dict, H: List[float], M: dict, K: dict, ts: dict, s: int, near: Optional[Tuple[int, int]]) -> List[dict]:
    """Sonucun şansa ya da geçmişe uydurmaya bağlı olup olmadığını yoklayan sınamalar."""
    out: List[dict] = []

    def add(k: str, ok: Optional[bool], v: str, n: str) -> None:
        out.append({"k": k, "v": U.cell(("✓ " if ok else "! ") + v, c="good" if ok else "warn"), "n": n, "ok": bool(ok)})
    eq, k = R["eq"], _split(s, B.n)
    add("Kapanmış işlem", ts["n"] >= 30, str(ts["n"]), "En az 30 işlem olmadan sonuç rastlantıdan ayırt edilemez")
    df = [b / a - d / c for a, b, c, d in zip(eq, eq[1:], H, H[1:])]
    t = T.tstat(df)
    if t is not None:
        add("Al-tut'tan farkı", t > 2, f"yılda {tr.fmt(stats.mean(df) * M['per'] * 100, 1, True)} puan · t {tr.fmt(t, 1)}", "Günlük farkın ortalaması; t 2'nin altındaysa fark şansla açıklanabilir")
    a1, b1, a2, b2 = B.m(eq, s, s, k + 1), B.m(H, s, s, k + 1), B.m(eq, s, k), B.m(H, s, k)
    if a1 and a2:
        x, z = a1["cagr"] - b1["cagr"], a2["cagr"] - b2["cagr"]
        add("Son %30'luk dönem", z > 0, f"{tr.fmt(z, 1, True)} puan (ilk %70'te {tr.fmt(x, 1, True)})", "Al-tut'a göre yıllık fark. Kural geçmişe uydurulduysa ilk dönemde iyi, son dönemde kötü çıkar")
    if near:
        add("Komşu ayarlar", near[0] >= 0.6 * near[1], f"{near[0]} / {near[1]} ayar al-tut'u geçti", "Kuralın sayıları biraz değişince sonuç bozuluyorsa ayar şansa denk gelmiştir")
    if ts.get("less2") is not None:
        add("En iyi iki işlem olmasa", ts["less2"] > 0, _pp(ts["less2"]), f"Kapanmış işlemlerin tamamı {_pp(ts['all'])}; fark büyükse sonuç birkaç şanslı işleme bağlıdır")
    if B.cash:
        z = (B.cash[-1] / B.cash[s] - 1) * 100
        add("Nakitten iyi mi", M["ret"] > z, f"{_pp(M['ret'], 0)}, nakit {_pp(z, 0)}", "Aynı dönemde gecelik faizde duran paranın getirisi")
    if M.get("real") is not None:
        add("Reel getiri", M["real"] > 0, f"yılda {_pp(M['real'])}", "TÜFE'den arındırılmış yıllık getiri")
    return out


COLS = [U.col("n", "", tip=""), U.col("ret", "Toplam", "pct", dec=0), U.col("cagr", "Yıllık", "pct", dec=1), U.col("real", "Reel yıllık", "pct", dec=1, tip="TÜFE'den arındırılmış"), U.col("vol", "Oynaklık", "pc"),
        U.col("sharpe", "Sharpe", "n2", tip="Gecelik faizin üstündeki getiri ÷ oynaklık"), U.col("sortino", "Sortino", "n2", tip="Yalnız aşağı yönlü oynaklığa böler"), U.col("dd", "En sert düşüş", "pct", dec=1), U.col("calmar", "Getiri ÷ düşüş", "n2"),
        U.col("in", "Piyasada", "pc", dec=0)]


def _axis(B: Bench, s: int, lines: List[List[float]], must: List[int]) -> List[int]:
    """Çizilecek günler: her eğrinin uçları ve işlem günleri kalır."""
    ix = {0, B.n - s - 1} | {i - s for i in must}
    for v in lines:
        ix |= set(U.thin(range(len(v)), v, 900)[0])
    return sorted(i for i in ix if 0 <= i < B.n - s)


def _neighbours(B: Bench, en, lv, opt: T.Opt, s: int, H: List[float]) -> Optional[Tuple[int, int]]:
    """Kuralın ilk iki sayısının komşu değerlerinden kaçı al-tut'u geçiyor?"""
    v = _pair(en, lv)
    if not v:
        return None
    win = n = 0
    for x in _near(v[0], B.n):
        for z in _near(v[1], B.n) if len(v) > 1 else [None]:
            m = _swap(v, x, z)
            if m is None:
                continue
            r = B.run(T.subst(en, m), T.subst(lv, m), opt, s)
            n += 1
            win += r["eq"][-1] > H[-1]
    return (win, n) if n > 3 else None


def _pair(en, lv) -> List[Tuple[float, str, str]]:
    """Duyarlılıkta varsayılan iki sayı: önce gün sayıları, yoksa eşikler."""
    q = T.numbers(lv, T.numbers(en))
    q = sorted(((v, r, n) for v, (r, n) in q.items()), key=lambda x: x[1] != "n")
    return q[:2]


def _near(p: Tuple[float, str, str], n: int) -> List[float]:
    return [v for v in T.grid_values(p[0], p[1]) if p[1] != "n" or v <= max(p[0], n * 0.4)]


def _swap(v: List[Tuple[float, str, str]], x: float, z: Optional[float]) -> Optional[Dict[float, float]]:
    """Aynı ölçünün kısa ve uzun günü yer değiştirirse kural anlamını yitirir."""
    if z is not None and v[0][1] == v[1][1] == "n" and v[0][2].split()[0] == v[1][2].split()[0] and (x - z) * (v[0][0] - v[1][0]) <= 0:
        return None
    return {v[0][0]: x} if z is None else {v[0][0]: x, v[1][0]: z}


def _summary(c, B: Bench, R: dict, en, lv, opt: T.Opt, s: int, q: dict) -> List[dict]:
    eq, H, d, k = R["eq"], B.hold(opt, s), B.d, _split(s, B.n)
    M, K, ts = B.m(eq, s), B.m(H, s), T.trade_stats(R["trades"])
    x = None if c.sym == "IDX:XU100" else B.bench(s)
    xn = B.rival_long
    inn = lambda a, b: 100 * sum(R["pos"][a:b]) / max(1, b - a)
    if not M:
        raise NoData("Test için dönem çok kısa", "Daha uzun bir dönem ya da daha kısa ölçüler seç.")
    same = len(R["trades"]) < 2 and all(R["pos"][s + 1:])                  # al-tut'un kendisi: karşılaştıracak bir şey yok
    ch = [] if same or not R["trades"] else _checks(B, R, H, M, K, ts, s, _neighbours(B, en, lv, opt, s, H))
    good = sum(1 for r in ch if r["ok"])
    st = _state(B, R)
    vs = lambda f, dec=1: "al-tut " + (_pp(K.get(f), dec))
    out = [U.tiles([
        ("Strateji", M["ret"], "pct", vs("ret", 0), "str", "Dönemin toplam getirisi. Altındaki al-tut: ilk gün alınıp hiç satılmasaydı"), ("Yıllık", M["cagr"], "pct", vs("cagr")), ("Reel yıllık", M.get("real"), "pct", vs("real"), "str", "TÜFE'den arındırılmış") if M.get("real") is not None else None,
        ("En sert düşüş", M["dd"], "pct", vs("dd"), "str", f"{tr.day(M['peak'])} tepesinden {tr.day(M['low'])} dibine. " + (f"{tr.day(M['rec'])} günü geri alındı." if M["rec"] else "Henüz geri alınmadı.")),
        ("Sharpe", M["sharpe"], "n2", f"al-tut {tr.fmt(K.get('sharpe'))}", "str", "Gecelik faizin üstündeki yıllık getiri ÷ oynaklık"), ("İşlem", len(R["trades"]), "int", (f"isabet %{tr.fmt(ts['hit'], 0)}" if ts["n"] == len(R["trades"]) else f"{ts['n']} kapandı, isabet %{tr.fmt(ts['hit'], 0)}") if ts["n"] else "kapanan yok"),
        ("Piyasada", inn(s + 1, B.n), "pc", "günlerin payı"), ("Kuralın durumu", st[0], "str", st[1])])]
    better = M["cagr"] - K["cagr"]
    say = f"{tr.day(d[s])} – {tr.day(d[-1])}: kural yılda {_pp(M['cagr'])}, al-tut {_pp(K['cagr'])} getirdi" + (f", nakit {_pp(stats.cagr(B.cash[s], B.cash[-1], (tr.to_date(d[-1]) - tr.to_date(d[s])).days))}" if B.cash else "") + ". "
    if ch:
        out.append(U.note(say + f"Aşağıdaki {len(ch)} güvenilirlik sınamasından {good} tanesini geçti" + ("." if good >= len(ch) - 1 else ". Geçemedikleri sonucun rastlantı olabileceğini gösterir."), "good" if better > 0 and good >= len(ch) - 1 else "warn" if good < len(ch) / 2 else "info"))
    else:
        out.append(U.note(say + "Kural bütün dönem elde tuttuğu için al-tut'la aynıdır." if same else "Bu dönemde alış koşulu hiç sağlanmadı; para bütün dönem nakitte kaldı.", "info" if same else "warn"))
    if T.level_bound(B.h, en, lv):
        out.append(U.note("Kural fiyatın düzeyine bakıyor (ör. kapanis > 100). Geçmiş fiyatlar bölünme ve temettüye göre küçültülmüş olduğu için o günlerde ekranda gördüğün fiyatla aynı değildir; oran ve ortalama kullanan kurallar bundan etkilenmez.", "warn"))
    if R["miss"]:
        out.append(U.note(f"{R['miss']} emir, hisse tavanda ya da tabanda kilitli olduğu için o gün gerçekleşmedi: alış iptal edildi, satış ertesi güne kaldı."))
    must = [i for t in R["trades"] for i in (t["i0"], t["i1"]) if i][-600:]
    ix = _axis(B, s, [eq, H], must)
    dd = [d[s + i] for i in ix]
    at = lambda v: [v[i] / v[0] * 100 for i in ix]
    ss = [U.series("Strateji", dd, at(eq), color=1), U.series("Al ve tut", dd, at(H), color=2)]
    if x:
        ss.append(U.series(xn, dd, at(x), color=4))
    if B.cash:
        ss.append(U.series(f"Nakit ({B.cname.split(',')[0]})", dd, at(B.cash[s:]), color="mute", dash=True))
    out.append(U.line({"TRY": "100 liranın değeri", "USD": "100 doların değeri", "EUR": "100 avronun değeri", "GBP": "100 sterlinin değeri", "JPY": "100 yenin değeri"}.get(B.ccy, "100 birimin değeri"), ss, f="n0", h=300, log=True, logon=max(max(at(eq)), max(at(H))) > 400, marks=[(d[k], "Son %30'luk dönemin başı")], note="Dikey çizgi ilk %70 ile son %30 dönemi ayırır."))
    P, pos = B.h["c"], R["pos"]
    on = lambda j, w: (bool(pos[s + ix[j]]) is w) or (j + 1 < len(ix) and bool(pos[s + ix[j + 1]]) is w)
    d1, d2 = stats.drawdown(eq), stats.drawdown(H)
    out.append(U.row(
        U.line("Düşüş: önceki zirveye uzaklık", [U.series("Strateji", dd, [d1[i] for i in ix], color=1, kind="area"), U.series("Al ve tut", dd, [d2[i] for i in ix], color=2)], f="pct", h=200, zero=True),
        U.line("Fiyat: ne zaman elde tutuldu", [U.series("Nakitte", dd, [P[s + i] if on(j, False) else None for j, i in enumerate(ix)], color="mute", w=1.3), U.series("Pozisyonda", dd, [P[s + i] if on(j, True) else None for j, i in enumerate(ix)], color=1)], f="px", h=200, log=True, logon=max(P[s:]) > 4 * min(P[s:]), dec=inst.decimals(c.r))))
    rows = []

    def block(g: str, a: int, b: int, ref: bool) -> None:
        name = f"{g} · {tr.day(d[a])} – {tr.day(d[b - 1])}"
        rows.append(dict(B.m(eq, s, a, b), g=name, n="Strateji", **{"in": inn(a, b), "_s": "b"}))
        rows.append(dict(B.m(H, s, a, b), g=name, n="Al ve tut", **{"in": 100.0}))
        if x and ref:
            rows.append(dict(T.measure(d[a:b], x[a - s:b - s], B.cash[a:b] if B.cash else None, B.cpi), g=name, n=xn))
        if B.cash and ref:
            m = T.measure(d[a:b], B.cash[a:b], None, B.cpi)
            rows.append({"g": name, "n": f"Nakit ({B.cname})", **{f: m.get(f) for f in ("ret", "cagr", "real")}})
    block("Bütün dönem", s, B.n, True)
    block("İlk %70", s, k + 1, False)
    block("Son %30", k, B.n, False)
    for r in rows:
        r.update({f: r.get(f) for f in ("ret", "cagr", "real", "vol", "sharpe", "sortino", "dd", "calmar", "in")})
    cols = [q for q in COLS if q["id"] != "real" or B.cpi]
    out.append(U.table("Karşılaştırma", cols, rows, group="g", nosort=True, search=False))
    if ch:
        out.append(U.row(
            U.table("Sonuca ne kadar güvenilir?", [U.col("k", "Sınama"), U.col("v", "Sonuç"), U.col("n", "Neden önemli", w="wide", nm=True)], ch, nosort=True, search=False),
            U.kv("Kapanmış işlemler", [("İşlem sayısı", ts["n"], "int"), ("İsabet", ts.get("hit"), "pc", "Kârla kapanan işlemlerin payı"), ("Ortalama kazanç", ts.get("win"), "pct"), ("Ortalama kayıp", ts.get("loss"), "pct"), ("Kazanç ÷ kayıp", ts.get("payoff"), "n2", "Ortalama kazancın ortalama kayba oranı"),
                                       ("Kâr çarpanı", ts.get("pf"), "n2", "Toplam kazanç ÷ toplam kayıp; 1'in altı zarar demektir"), ("İşlem başına", ts.get("avg"), "pct"), ("Ortalama süre", ts.get("days"), "days", "İşlem günü"), ("En iyi", ts.get("best"), "pct"), ("En kötü", ts.get("worst"), "pct"), ("Art arda zarar", ts.get("streak"), "int")], cols=2), w=[5, 3]))
    out.append(_months(d[s:], eq, H))
    out.append(_assume(c, B, opt, s))
    return out


def _months(d: List[int], eq: List[float], H: List[float]) -> dict:
    a, b = T.monthly(d, eq), T.monthly(d, H)
    ys = sorted({x // 100 for x in a}, reverse=True)
    yr = lambda m, y: (math.prod(1 + v / 100 for x, v in m.items() if x // 100 == y) - 1) * 100
    v = [[a.get(y * 100 + m) for m in range(1, 13)] + [yr(a, y), yr(b, y)] for y in ys]
    return U.heat("Aylık getiri, %", [str(y) for y in ys], list(tr.AY) + ["Yıl", "Al-tut"], v, "n1", scale="dir", lo=-20, hi=20)


def _assume(c, B: Bench, opt: T.Opt, s: int) -> dict:
    x = [f"Karar gün kapanışında verilir, işlem ertesi günün açılış fiyatından yapılır (açılışı yayımlanmayan sembolde kapanıştan). Her alışta ve satışta %{tr.fmt(opt.fee * 100)} komisyon, %{tr.fmt(opt.slip * 100)} kayma düşülür; sermayenin tamamı kullanılır, açığa satış yoktur."]
    if opt.stop or opt.take or opt.trail:
        x.append("Zarar kes ve kâr al gün içi en düşük ve en yüksek fiyatla denetlenir; aynı gün ikisi de görülürse zarar kes, gün boşlukla açılırsa açılış fiyatı sayılır.")
    if opt.stop or opt.take or opt.trail or opt.hold:
        x.append("Alış koşulu sürerken bu sınırlardan biriyle çıkılırsa yeniden almak için koşulun önce bozulması beklenir.")
    if c.r["kind"] == "EQ":
        x.append("Fiyatlar bölünme, bedelsiz ve temettüye göre düzeltilmiştir: brüt temettü aynı gün yeniden yatırılmış sayılır. Bütün gün tek fiyattan tavanda kalan hisse alınamaz, tabanda kalan satılamaz.")
    if B.r:
        x.append("Fiyatlar bölünme ve temettüye göre düzeltilmiştir: brüt temettü aynı gün yeniden yatırılmış sayılır, kaynakta kesilen vergi düşülmez. Günlük fiyat sınırı olan borsada (Tokyo, Seul, Çin gibi) emrin sınırda gerçekleşmeyebileceği hesaba katılmaz. Kimi borsada alıştan ya da satıştan alınan işlem vergisi (Londra, Paris, Hong Kong gibi) dahil değildir; Komisyon kutusuna ekleyebilirsin.")
    if c.r["kind"] == "FON":
        x.append("Fon emri, kararın ertesi günü hesaplanan pay fiyatından gerçekleşmiş sayılır; valör ve stopaj hesaba katılmaz.")
    x.append(f"Pozisyon yokken para gecelik faizde durur: {B.cname}." if B.grow else "Pozisyon yokken para faizsiz bekler." if B.cash else "Bu para birimi için gecelik faiz serisi yok; Sharpe faizsiz hesaplandı.")
    if B.cash and B.cknown > B.d[s]:
        x.append(f"Faiz serisi {tr.day(B.cknown)} gününde başlıyor; öncesinde faiz sıfır sayıldı.")
    if B.r and B.ix:
        x.append(f"Kıyas {B.rival}: hissenin kendi borsasının {'endeksi, aynı parada' if B.ix.sym else 'en büyük şirketlerinin ortalaması; son bir yılı kapsar, daha uzun testte çizilmez'}."
                 + (f" {tr.day(B.ix.day0)} öncesinde günlük değeri yok, haftalık kapanışları kullanıldı." if B.ix.d[0] < B.ix.day0 and B.d[s] < B.ix.day0 else "") + (" Endeks temettüyü içerir." if inst.gross(B.ix.sym) else ""))
    elif B.r:
        x.append("Bu borsanın endeks geçmişi kaynaklarda olmadığı için kıyas çizilmedi.")
    elif B.ccy != "TRY":
        x.append(f"XU100, günün kuruyla {B.ccy} cinsine çevrilmiştir.")
    x.append("Sharpe ve Sortino bugünün değil, her günün kendi gecelik faizine göredir. Vergi, hacim sınırı ve emrinin fiyata etkisi hesaba katılmaz. Geçmişte işleyen kural gelecekte işlemeyebilir.")
    return U.text("Nasıl hesaplandı?", "\n".join(x))


def _trades(c, B: Bench, R: dict, s: int) -> List[dict]:
    d, x, O = B.d, B.bench() if c.sym != "IDX:XU100" else None, B.e.O
    at = lambda i, opened: x[i - 1] if opened and O[i] and i else x[i]            # açılışta yapılan işlemin karşılığı önceki kapanıştır
    rows = []
    for k, t in enumerate(R["trades"], 1):
        i, j = t["i0"], t["i1"] if t["i1"] is not None else B.n - 1
        r = {"no": k, "d0": d[i], "p0": t["p0"], "d1": d[j] if t["i1"] is not None else None, "p1": t["p1"], "n": j - i, "ret": t["ret"] * 100, "lo": (t["lo"] / t["p0"] - 1) * 100, "hi": (t["hi"] / t["p0"] - 1) * 100, "why": t["why"], "_d": inst.decimals(c.r)}
        if x:
            r["x"] = (at(j, t["why"] in ("kural", "süre")) / at(i, True) - 1) * 100
            r["df"] = ((1 + t["ret"]) / (1 + r["x"] / 100) - 1) * 100
        rows.append(r)
    if not rows:
        return [U.note("Bu dönemde alış koşulu hiç sağlanmadı.", "warn")]
    done = [r for r in rows if r["d1"]]
    v = [r["ret"] for r in done]
    out = []
    ts = T.trade_stats(R["trades"])
    if ts["n"]:
        why = Counter(t["why"] for t in R["trades"] if t["i1"] is not None)
        out.append(U.tiles([("Kapanmış işlem", ts["n"], "int", ", ".join(f"{k} {n}" for k, n in why.most_common(3)) if len(why) > 1 else f"hepsinde çıkış: {next(iter(why))}"), ("İsabet", ts["hit"], "pc", "kârla kapanan"), ("Ortalama kazanç", ts.get("win"), "pct"), ("Ortalama kayıp", ts.get("loss"), "pct"), ("İşlem başına", ts["avg"], "pct"),
                            ("Endeksten iyi", 100 * sum(1 for r in done if (r.get("df") or 0) > 0) / len(done), "pc", f"aynı günlerde {B.rival}") if x else None, ("Ortalama süre", ts["days"], "days"), ("Art arda zarar", ts["streak"], "int")]))
    if ts["n"] >= 3:
        e = [-1e9, -30, -20, -10, -5, 0, 5, 10, 20, 30, 50, 100, 1e9]
        lab = ["−30 altı", "−30…−20", "−20…−10", "−10…−5", "−5…0", "0…5", "5…10", "10…20", "20…30", "30…50", "50…100", "100 üstü"]
        n = [sum(1 for a in v if lo <= a < hi) for lo, hi in zip(e, e[1:])]
        out.append(U.row(U.bars("İşlem getirilerinin dağılımı, %", lab, [{"name": "İşlem sayısı", "v": n, "color": 1}], f="int", h=190),
                         U.scatter("İşlem sırasında görülen en büyük zarar ve sonuç", [{"x": r["lo"], "y": r["ret"], "l": "", "n": f"{tr.day(r['d0'])} alışı", "g": 0 if r["ret"] > 0 else 1} for r in done], ("Alıştan sonra en çok düşüş", "pct"), ("Sonuç", "pct", 0), groups=["Kârla kapanan", "Zararla kapanan"], h=190,
                                   note="Mavi noktalar düşüp toparlayan işlemler: onların gördüğünden dar bir zarar kes, bunları da zararla kapatırdı.")))
    cols = [U.col("no", "No", "int"), U.col("d0", "Alış", "date"), U.col("p0", "Fiyat", "px"), U.col("d1", "Satış", "date"), U.col("p1", "Fiyat", "px"), U.col("n", "Gün", "int", tip="İşlem günü"), U.col("ret", "Getiri", "pct", tip="Komisyon ve kayma düşülmüş")]
    if x:
        cols += [U.col("x", B.rival, "pct", tip="Aynı sürede. Açılışta yapılan işlemde bir önceki kapanış alınır"), U.col("df", "Fark", "pct")]
    cols += [U.col("lo", "En düşük", "pct", tip="Elde tutulurken alış fiyatına göre en kötü nokta"), U.col("hi", "En yüksek", "pct", tip="Elde tutulurken alış fiyatına göre en iyi nokta"), U.col("why", "Çıkış nedeni")]
    out.append(U.table("İşlemler", cols, rows, sort=["no", -1], limit=100, note="Fiyatlar temettü ve bölünmeye göre düzeltilmiştir; eski işlemlerde o gün ekranda görülen fiyattan düşüktür. Satışı boş olan işlem açıktır, değeri son kapanışa göredir."))
    return out


def _sensitivity(c, B: Bench, en, lv, opt: T.Opt, s: int) -> List[dict]:
    q = T.numbers(lv, T.numbers(en))
    if not q:
        return [U.note("Bu kuralda değiştirilebilecek bir sayı yok.")]
    d0 = [f"{v:g}" for v, _, _ in _pair(en, lv)]
    ops = [(f"{v:g}", n) for v, (_, n) in q.items()]
    a = c.opt("a1", "Satır", ops, d0[0], "select")
    b = c.opt("a2", "Sütun", ops, d0[1] if len(d0) > 1 and d0[1] != a else next(k for k, _ in ops if k != a), "select") if len(ops) > 1 else ""
    o = c.opt("o", "Ölçü", [("sharpe", "Sharpe"), ("cagr", "Yıllık getiri"), ("fark", "Al-tut'tan farkı"), ("dd", "En sert düşüş")])
    if a == b:
        raise UserError("Satır ve sütun için iki ayrı sayı seç")
    v = [(k, *q[k]) for x in (a, b) if x for k in q if f"{k:g}" == x]
    X, Z = _near(v[0], B.n), _near(v[1], B.n) if len(v) > 1 else [None]
    combo = {(i, j): m for i, x in enumerate(X) for j, z in enumerate(Z) for m in [_swap(v, x, z)] if m}
    tree = {k: (T.subst(en, m), T.subst(lv, m)) for k, m in combo.items()}
    # hepsi aynı gün başlasın ki karşılaştırılabilsin
    s = max([s] + [f for t in tree.values() for f in [T.first_known(B.e.ev(t[0]))] if f is not None])
    if B.n - s < 120:
        raise NoData("Ayar karşılaştırması için geçmiş kısa", f"En uzun ölçü hesaplandıktan sonra {max(0, B.n - s)} gün kalıyor; en az 120 gün gerekir.")
    k, H = _split(s, B.n), B.hold(opt, s)
    base = [B.m(H, s, s, k + 1), B.m(H, s, k)]
    cell: Dict[tuple, list] = {}
    for p, t in tree.items():
        r = B.run(t[0], t[1], opt, s)
        m = [B.m(r["eq"], s, s, k + 1), B.m(r["eq"], s, k)]
        for w, z in zip(m, base):
            w["fark"] = w["cagr"] - z["cagr"]
        cell[p] = m + [len(r["trades"])]
    val = lambda p, w: cell[p][w].get(o) if p in cell else None
    both = [p for p in cell if val(p, 0) is not None and val(p, 1) is not None]
    rho = T.spearman([val(p, 0) for p in both], [val(p, 1) for p in both]) if len(both) > 5 else None
    r1, r2 = ({p: k for k, p in enumerate(sorted(both, key=lambda p: -val(p, w)), 1)} for w in (0, 1))
    best = min(r1, key=r1.get) if both else None
    mine = (X.index(v[0][0]), Z.index(v[1][0]) if len(v) > 1 else 0)
    win = [sum(1 for p in cell if cell[p][w]["fark"] > 0) for w in (0, 1)]
    lab = lambda x: tr.fmt(x, 0 if x == int(x) else 2)
    fm = "n2" if o == "sharpe" else "n1"
    per = [f"{tr.day(B.d[s])} – {tr.day(B.d[k])}", f"{tr.day(B.d[k])} – {tr.day(B.d[-1])}"]
    pair = lambda p: " × ".join(lab(x) for x in (X[p[0]], Z[p[1]]) if x is not None)
    out = [U.tiles([("Yazdığın ayar", pair(mine), "str", f"{len(both)} ayar içinde ilk dönemde {r1[mine]}., son dönemde {r2[mine]}." if mine in r1 else "karşılaştırılamadı"), ("Al-tut'u geçen, ilk dönem", f"{win[0]} / {len(cell)}", "str", per[0]), ("Al-tut'u geçen, son dönem", f"{win[1]} / {len(cell)}", "str", per[1]),
                    ("İki dönemin uyumu", rho, "n2", "sıra korelasyonu", "str", "Bir dönemde iyi olan ayar ötekinde de iyi mi? 1'e yakınsa evet; 0 ve altı ayar seçmenin işe yaramadığını gösterir."),
                    ("İlk dönemin en iyisi", pair(best) if best else None, "str", f"son dönemde {r2[best]}. sırada" if best else "")])]
    if rho is not None:
        out.append(U.note("Bir dönemde iyi çıkan ayarlar öteki dönemde iyi değil: en iyi ayarı seçmek geleceğe dair bir şey söylemiyor." if rho <= 0.1 else "İki dönem birbirini kısmen destekliyor; tek bir en iyi hücre değil, çevresi de iyi olan bölge anlamlıdır." if rho < 0.6 else "Ayarların sırası iki dönemde benzer: kural bu sayılara aşırı duyarlı görünmüyor.", "warn" if rho <= 0.1 else "info"))
    flat = [val(p, w) for p in cell for w in (0, 1) if val(p, w) is not None]
    top = stats.quantile([abs(x) for x in flat], 0.95) or 1
    sc = {"scale": "seq", "lo": min(flat), "hi": max(flat)} if o == "dd" else {"scale": "dir", "lo": -top, "hi": top}
    name = dict(sharpe="Sharpe", cagr="Yıllık getiri, %", fark="Al-tut'tan fark, puan", dd="En sert düşüş, %")[o]

    def grid(w: int) -> dict:
        return U.custom("btst", dict({"t": "izgara", "title": ("İlk %70: " if w == 0 else "Son %30: ") + name, "sub": per[w], "f": fm, "corner": f"{v[0][2]} ↓" + (f"   {v[1][2]} →" if len(v) > 1 else ""), "cur": list(mine),
                                      "rows": [lab(x) for x in X], "cols": [lab(z) if z is not None else name for z in Z], "v": [[val((i, j), w) for j in range(len(Z))] for i in range(len(X))],
                                      "rules": [[[T.show(t) for t in tree[i, j]] if (i, j) in tree else None for j in range(len(Z))] for i in range(len(X))],
                                      "tips": [[f"{cell[i, j][2]} işlem" if (i, j) in cell else "" for j in range(len(Z))] for i in range(len(X))]}, **sc))
    out.append(U.row(grid(0), grid(1)))
    rows = []
    for p in sorted(r1, key=r1.get):
        m = cell[p]
        rows.append({"r1": r1[p], "a": pair(p), "c1": m[0]["cagr"], "f1": m[0]["fark"], "s1": m[0]["sharpe"], "r2": r2[p], "c2": m[1]["cagr"], "f2": m[1]["fark"], "s2": m[1]["sharpe"], "n": m[2], "_s": "hl" if p == mine else ""})
    rows = rows[:15] + [r for r in rows[15:] if r["_s"]]
    out.append(U.table("İlk dönemde en iyiler, son dönemde ne yaptı?", [U.col("r1", "Sıra, ilk", "int"), U.col("a", "Ayar", tip=" × ".join(n for _, _, n in v) + " yerine")] + [
        U.col("c1", "Yıllık, ilk", "pct", dec=1), U.col("f1", "Al-tut farkı", "pp", dec=1), U.col("s1", "Sharpe", "n2", tip="Gecelik faizin üstündeki getiri ÷ oynaklık"), U.col("r2", "Sıra, son", "int"), U.col("c2", "Yıllık, son", "pct", dec=1), U.col("f2", "Al-tut farkı", "pp", dec=1), U.col("s2", "Sharpe", "n2"), U.col("n", "İşlem", "int")],
        rows, nosort=True, search=False, note="Vurgulu satır ve çerçeveli hücre yazdığın ayardır. Izgarada bir hücreye tıklarsan o ayarın özeti açılır." + (" Boş hücreler kısa ölçünün uzundan uzun olduğu anlamsız ayarlardır." if len(cell) < len(X) * len(Z) else "")))
    return out


def _peer(code: str, en, lv, opt: T.Opt, since: int, cash: bool) -> Optional[dict]:
    """Aynı kuralın başka bir hissedeki sonucu."""
    try:
        B = Bench("EQ:" + code, "EQ", "TRY", cash, fresh=False)
        s = B.first(en, lv, since)
    except (UserError, FetchError):
        return None
    if B.n - s < 120:
        return None
    R = B.run(en, lv, opt, s)
    M, K, ts = B.m(R["eq"], s), B.m(B.hold(opt, s), s), T.trade_stats(R["trades"])
    st = _state(B, R)
    return {"code": code, "d0": B.d[s], "cagr": M["cagr"], "hold": K["cagr"], "df": M["cagr"] - K["cagr"], "real": M.get("real"), "dd": M["dd"], "dd0": K["dd"], "sharpe": M["sharpe"], "sh0": K["sharpe"], "n": len(R["trades"]), "hit": ts.get("hit"), "in": 100 * sum(R["pos"][s:]) / (B.n - s), "st": st[0], "stn": st[1]}


def _peers(c, a: str, b: str, en, lv, opt: T.Opt, y: str, cash: bool) -> List[dict]:
    u = c.opt("ev", "Evren", [("XU030", "BIST 30"), ("XU100", "BIST 100")])
    codes = mdb.col("SELECT code FROM members WHERE idx=? AND d1 IS NULL ORDER BY code", u)
    if not codes:
        raise NoData("Endeks üyeleri henüz yüklenmedi", "İlerleme `SRC` ekranında.")
    since = ago(years=int(y)) if y != "0" else 0

    def f(tick):
        out = []
        for i, k in enumerate(codes):
            tick(i, len(codes))
            r = _peer(k, en, lv, opt, since, cash)
            if r:
                out.append(r)
        return out
    rows = daily(c, "ev:" + _key(T.show(en), T.show(lv), list(opt), y, cash, codes), f)
    c.src("Borsa İstanbul", surum.last(), "eod")
    if not rows:
        return [U.note("Bu kural listedeki hiçbir hissede hesaplanamadı.", "warn")]
    names = dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ'"))
    win = sum(1 for r in rows if r["df"] > 0)
    now = Counter(r["st"] for r in rows)
    for r in rows:
        r.update(name=names.get(r["code"]), st=U.cell(r["st"], r.pop("stn"), "hot" if r["st"].endswith("sinyali") else "" if r["st"] == "Pozisyonda" else "mute"), code=U.cell(r["code"], sym=r["code"], cmd=f"{r['code']} DES"))
    pts = [{"x": r["hold"], "y": r["cagr"], "l": U_v(r["code"]), "sym": U_v(r["code"]), "n": r["name"] or ""} for r in rows]
    lim = [min(min(p["x"], p["y"]) for p in pts), max(max(p["x"], p["y"]) for p in pts)]
    out = [U.note(f"Kural burada BIST hisselerinde sınanır: yabancı hissenin on yıllık geçmişi ancak ekranı açılınca indiği için {borsa.of(c.r).name} hisselerinde toplu sınama yapılamıyor. {c.code} sonucu Özet görünümünde.") if c.r["kind"] in inst.FOREIGN else None,
           U.tiles([("Al-tut'u geçen", f"{win} / {len(rows)}", "str", f"%{tr.fmt(100 * win / len(rows), 0)}"), ("Medyan yıllık", med(r["cagr"] for r in rows), "pct", f"al-tut {_pp(med(r['hold'] for r in rows))}"), ("Medyan en sert düşüş", med(r["dd"] for r in rows), "pct", f"al-tut {_pp(med(r['dd0'] for r in rows))}"),
                    ("Medyan Sharpe", med(r["sharpe"] for r in rows), "n2", f"al-tut {tr.fmt(med(r['sh0'] for r in rows))}"), ("Şu an elde", now["Pozisyonda"] + now["Satış sinyali"], "int", f"{now['Nakitte'] + now['Alış sinyali']} hisse nakitte"), ("Son kapanışta sinyal", now["Alış sinyali"] + now["Satış sinyali"], "int", f"{now['Alış sinyali']} alış, {now['Satış sinyali']} satış")]),
           U.note("Bir kural tek hissede iyi çıkıp ötekilerin çoğunda al-tut'un gerisinde kalıyorsa, o hissenin geçmişine uymuş demektir. Liste endeksin bugünkü üyeleridir: bugün endekste olanlar geçmişte iyi gitmiş hisselerdir, bu yüzden al-tut sütunu gerçekte elde edilebilecekten yüksektir."),
           U.scatter("Kural ve al-tut, yıllık getiri", pts, ("Al ve tut", "pct"), ("Kural", "pct"), line=(0, 1), h=300, note="Çizginin üstündeki hisselerde kural al-tut'u geçti.") if lim[1] > lim[0] else None,
           U.table("Aynı kural, öteki hisseler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("st", "Durum"), U.col("cagr", "Yıllık", "pct", dec=1), U.col("hold", "Al-tut", "pct", dec=1), U.col("df", "Fark", "pp", dec=1, heat=True), U.col("real", "Reel yıllık", "pct", dec=1), U.col("dd", "En sert düşüş", "pct", dec=0),
                                                  U.col("dd0", "Al-tut düşüşü", "pct", dec=0), U.col("sharpe", "Sharpe", "n2"), U.col("n", "İşlem", "int"), U.col("hit", "İsabet", "pc", dec=0), U.col("in", "Piyasada", "pc", dec=0), U.col("d0", "Başlangıç", "date")], rows, sort=["df", -1], limit=100, search=True, cmd="{code} BTST " + a + (" -> " + b if b else "") + "".join(f" {k}={c.p[k]}" for k in ("y", "kom", "kay", "zk", "ka", "iz", "sure", "faiz") if c.p.get(k)))]
    return [x for x in out if x]


def U_v(x):
    return x["v"] if isinstance(x, dict) else x


def _language() -> List[dict]:
    rows = [{"g": g, "n": k, "ex": T.FN[k].ex, "t": T.FN[k].text} for g, ks in FGROUP for k in ks.split()]
    how = ("Kural bir karşılaştırmadır: sma(50) > sma(200). Birden çok koşul ve, veya, değil ile bağlanır; parantez kullanılabilir. 30 < rsi(14) < 70 gibi aralık da yazılır.\n"
           "Geçmiş bir günün değeri köşeli parantezle alınır: kapanis[1] dünkü kapanış, rsi(14)[5] beş gün önceki RSI.\n"
           "Dört işlem yapılabilir: hacim > 1.5 * ort(hacim, 20), (yuksek - dusuk) / kapanis > 0.05. İşlevlerin içinde ondalık sayıyı noktayla yaz, virgül değerleri ayırır.\n"
           "Alış koşulu sağlandığı günün ertesinde alınır; satış koşulu sağlandığında satılır. Satış boşsa alış koşulu bozulunca satılır. İkisi birden sağlanıyorsa alınmaz.\n"
           "Komut satırından: THYAO BTST rsi(14)<30 -> rsi(14)>60 ya da hazır bir stratejinin kısa adıyla THYAO BTST kanal. Kısa adlar: " + ", ".join(r.code for r in READY) + ".\n"
           "Faiz, enflasyon gibi seriler kuralda kullanılamaz: çoğunun o güne ait değeri o gün değil, sonradan yayımlanır.")
    return [U.text("Kural nasıl yazılır?", how), U.table("Ölçüler", [U.col("n", "Ad"), U.col("ex", "Örnek"), U.col("t", "Ne", w="wide")], rows, group="g", nosort=True, search=True),
            U.table("Hazır stratejiler", [U.col("code", "Kısa ad"), U.col("name", "Ad"), U.col("enter", "Alış"), U.col("leave", "Satış"), U.col("text", "Ne yapar", w="wide")], [dict(r._asdict(), leave=r.leave or "koşul bozulunca") for r in READY], nosort=True, search=False)]


@action("btst_save")
def save(b):
    n, a, k = str(b.get("name") or "").strip()[:60], str(b.get("giris") or "").strip(), str(b.get("cikis") or "").strip()
    if not n:
        raise UserError("Stratejiye bir ad ver")
    if T.parse(a) is None:
        raise UserError("Alış koşulu boş")
    T.parse(k)
    xs = [x for x in settings.load("btst.saved", []) if x["n"] != n]
    settings.put("btst.saved", sorted(xs + [{"n": n, "g": a, "c": k}], key=lambda x: tr.fold(x["n"])))
    return {"msg": f"“{n}” kaydedildi"}


@action("btst_del")
def delete(b):
    n = str(b.get("name") or "")
    xs = settings.load("btst.saved", [])
    if not any(x["n"] == n for x in xs):
        raise UserError("Böyle bir strateji yok")
    settings.put("btst.saved", [x for x in xs if x["n"] != n])
    return {"msg": f"“{n}” silindi"}


# === FKT ========================================================================================================
SHORT = {"mom12": "12 ay", "mom6": "6 ay", "donus": "dönüş", "zirve": "zirve", "oyn": "oynaklık", "beta": "beta", "likit": "işlem", "kucuk": "büyüklük", "acs": "açığa", "yab": "yabancı", "dy": "temettü", "ey": "kâr", "bm": "özkaynak", "roe": "kârlılık"}
FSAY = {"mom12": "momentum 12-1/12-1", "mom6": "momentum 6-1/6-1/momentum 6 ay", "donus": "geri dönüş", "zirve": "52 hafta zirvesi/52 haftanın zirvesi", "oyn": "volatilite", "likit": "likidite",
        "kucuk": "piyasa değeri", "acs": "açığa satış", "yab": "yabancı payı", "ey": "F K/değer", "bm": "PD DD/defter değeri", "roe": "kalite"}
# Ters çalışmış ölçütte hissenin lehine olan, ölçütün karşıtıdır
TERS = {"mom12": "son 12 ayda geride kalması", "mom6": "son 6 ayda geride kalması", "donus": "son ayda yükselmesi", "zirve": "zirvesinden uzak olması", "oyn": "yüksek oynaklık", "beta": "yüksek beta", "likit": "çok işlem görmesi", "kucuk": "büyük şirket olması",
        "acs": "çok açığa satılması", "yab": "yabancı payının azalması", "dy": "düşük temettü verimi", "ey": "kâra göre pahalı olması", "bm": "özkaynağa göre pahalı olması", "roe": "düşük özkaynak kârlılığı"}
FIYATLI = ("mom12", "mom6", "donus", "zirve", "oyn", "beta")      # yalnız kapanıştan; dünya endekslerinde bunlar sınanır
UNIV = [("XU100", "BIST 100"), ("XU030", "BIST 30"), ("LIKIT", "En çok işlem gören 200")]
_cubes: Dict[tuple, dict] = {}
_cards: Dict[tuple, dict] = {}


def _cube(c, b: borsa.Borsa, u: str, per: str) -> dict:
    k = (u, per, surum.rev())
    if k not in _cubes:
        if b.id == "TR":
            q = daily(c, f"kup:{u}:{per}", lambda tick: T.cube(T.cross(), u, per, tick))
        else:
            ix = uyelik.get(u)
            ad = ix.name if ix else f"{b.country}, en büyük {sina.BUYUK} şirket"
            g, x, z = dunya(u, ad)
            r = inst.get(ix.w if ix else b.idx) or {}
            q = dict(daily(c, f"kup:{u}:{per}:{_key(g.tag)}", lambda tick: T.cube(x, u, per, tick)), m=b.id, ad=ad, kiyas=(ix.name if ix else r.get("name")) if z["endeksli"] else "", uye=z["uye"])
            _cubes[k] = q
        if q["last"] != k[2]:
            return q                        # eski günün sonucu: bellekte tutma, yenisi yolda
        while len(_cubes) > 3:
            _cubes.pop(next(iter(_cubes)))
        _cubes[k] = q
    return _cubes[k]


def _ng(q: dict) -> int:
    return 3 if q["univ"] == "XU030" or q.get("dis") and len(q["live"]["c"]) < 36 else 5


def _un(q: dict) -> str:
    return q.get("ad") or dict(UNIV)[q["univ"]]


def _git(q: dict, f: str) -> str:
    """Aynı evren ve sıklıkla o faktörün ayrıntısı"""
    return f"FKT f={f} g=fa" + (f" m={q['m']}" if q.get("m") else "") + f" u={q['univ']} per={q['per']}"


def _hisse(q: dict, k: str) -> Any:
    """Kod hücresi; yabancı kod kendi borsasının sembolüne bağlanır."""
    return U.link(k, ("US:" if q["m"] == "US" else "INT:") + k) if q.get("dis") else k


def _foto(q: dict) -> Tuple[Dict[str, dict], Dict[str, str]]:
    """Evrenin bugünkü fotoğrafı ve adlar"""
    if q.get("dis"):
        sn = yurtdisi.snap(q["m"])[1]
        return sn, {k: str(v.get("name") or k) for k, v in sn.items()}
    return market.snap(True)[1], dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ'"))


def _cut(q: dict, y: str) -> dict:
    return q if y == "0" else dict(q, p=[p for p in q["p"] if p["d"] >= ago(years=int(y))])


def _card(q: dict, y: str, cost: float) -> Dict[str, Tuple[dict, Optional[dict]]]:
    """Bütün faktörlerin sonucu; aynı görünüm yeniden istenirse bellekten."""
    k = (q["univ"], q["per"], q["last"], y, round(cost, 6))
    if k not in _cards:
        x, ppy = _cut(q, y), T.PER[q["per"]][1]
        while len(_cards) > 7:
            _cards.pop(next(iter(_cards)))
        r = {}
        for f in T.FACTORS:
            t = T.factor_test(x, f, "", cost, _ng(q))
            r[f] = (t, T.factor_stats(t, ppy))
        _cards[k] = r
    return _cards[k]


@fn("FKT", "Faktör testi", "Analiz", opt=("EQ", "US", "INT"), alias=("FAKTOR", "FTST"), topics=("snap", "eod"),
    desc="Momentum, ucuzluk, kalite, düşük oynaklık gibi ölçütlere göre sıralanan hisselerin sonradan ne getirdiği; Borsa İstanbul'da o günkü üyelerle, dünya endekslerinde fiyat faktörleriyle", ex="FKT")
def fkt(c):
    """Her dönem başında evrendeki hisseler seçilen ölçüte göre sıralanır, eşit sayıda dilime bölünür ve bir sonraki döneme kadar tutulur.
    THYAO FKT hissenin bütün ölçütlerdeki bugünkü yerini gösterir. FKT zirve, FKT PD/DD, FKT düşük oynaklık doğrudan o faktörü, FKT momentum zirve ikisini birlikte açar.
    FKT DAX, FKT SP500: dünya endeksinde yalnız fiyattan hesaplanan faktörler, bugünkü üyelerle; arada batan ve çıkarılan şirketler olmadığı için sonuç olduğundan iyi görünür."""
    b, fs = borsa.of(c.r) if c.r else None, [(k, f.name) for k, f in T.FACTORS.items()]
    hit, c.args = _named(c.args, {k: [k, SHORT[k], n] + FSAY.get(k, "").split("/") for k, n in fs}, 2)
    for k, v in zip(("f", "f2"), hit):
        c.p.setdefault(k, v)
    named = c.p.get("f")
    views = ([("hi", c.code)] if c.r else []) + [("ka", "Karne"), ("fa", "Faktör"), ("li", "Şimdiki liste")]
    b = b or pick(c, "TR", ix=True)
    if b.id != "TR":
        fs = [x for x in fs if x[0] in FIYATLI]
    es = UNIV if b.id == "TR" else sina.havuzlar(b)
    own = next((ix.id for ix in uyelik.of(c.sym) if ix.id in dict(es)), None) if c.r and b.id != "TR" else None
    g = c.opt("g", "Görünüm", views, "hi" if c.r else "fa" if named else "ka")
    u = c.opt("u", "Evren", es, own or es[0][0], "select" if len(es) > 5 else "seg")
    per = c.opt("per", "Yenileme", [("H", "Haftalık"), ("A", "Aylık"), ("C", "Üç aylık")], "A")
    y = c.opt("y", "Dönem", [("0", "Tümü"), ("5", "5 yıl"), ("3", "3 yıl")])
    f = f2 = ""
    if g in ("fa", "li"):
        f = c.opt("f", "Faktör", fs, "mom12", "select")
        f2 = c.opt("f2", "Birlikte", [("", "tek başına")] + fs, "", "select", tip="İki faktörün yüzdelik puanlarının ortalamasıyla sıralar.")
        f2 = "" if f2 == f else f2
    cost = c.num("mal", "Maliyet %", settings.get("commission_bps") / 100 + 0.10, 0, 5, w=56, tip="Alınan ya da satılan tutar başına komisyon ve kayma.")
    _unknown(c, "bir BIST payı ya da faktör adı değil, yok sayıldı.", "Yabancı hisseyi benzerleriyle karşılaştırmak için `{k} RV`, ölçütle hisse aramak için `EQS`.")
    q = _cube(c, b, u, per)
    c.src("Yahoo Finance" if q.get("dis") else "Borsa İstanbul", q["last"], "eod")
    out = _fkt_stock(c, q, y, cost / 100) if g == "hi" else _fkt_card(c, q, y, cost / 100) if g == "ka" else _fkt_list(c, q, f, f2) if g == "li" else _fkt_one(c, q, f, f2, y, cost / 100)
    return [U.note("Bugün ayakta kalanlarla yapıldı, sonuç olduğundan iyi görünür. Arada batan, satılan ya da endeksten çıkarılan şirketler bu listede yok.", "warn")] + out if q.get("dis") else out


def _fname(f: str, f2: str = "") -> str:
    return T.FACTORS[f].name + (" + " + T.FACTORS[f2].name[0].lower() + T.FACTORS[f2].name[1:] if f2 else "")


def _method(q: dict) -> dict:
    ng, un = _ng(q), _un(q)
    if q.get("dis"):
        return U.text("Nasıl hesaplandı?", "\n".join([
            f"Evren: {un}, bugünkü {q['uye']} üye. Geçmişte üye olup çıkarılanlar yoktur; fiyatı o gün bilinmeyen hisse o dönem sıralanmaz. Getiriler temettüsüzdür.",
            f"Sıralama dönemin son kapanışıyla yapılır, alım ertesi işlem gününün kapanışından, satış bir sonraki sıralamanın ertesi günüdür. {ng} dilim, eşit ağırlık; dönem içinde dokunulmaz.",
            "Yalnız fiyattan hesaplanan altı faktör sınanır. Ucuzluk, kârlılık, büyüklük gibi faktörler için yabancı şirketin o gün açıklanmış tablosu gerekir, o da elde yok.",
            "Bilgi katsayısı, puan sırası ile sonraki getiri sırasının korelasyonudur; aylık veride 0,03–0,05 işe yarar, 0,10 çok yüksektir. t, ortalamanın sıfırdan farklı olup olmadığını ölçer."]))
    x = [f"Evren: {un}. " + ("Üyeler her tarihte o günkü resmi bültenden okunur; bugünkü liste geçmişe taşınmaz." if q["univ"] != "LIKIT" else "Her tarihte son 60 günde en çok işlem gören 200 pay; bugün borsada olmayanlar dahil.") + " Dönem içinde borsadan çıkan pay son işlem gününe kadarki getirisiyle sayılır.",
         f"Sıralama dönemin son kapanışıyla yapılır, alım ertesi işlem gününün kapanışından, satış bir sonraki sıralamanın ertesi günüdür. {ng} dilim, eşit ağırlık; dönem içinde dokunulmaz. Getiriler temettü dahildir.",
         "Mali tablo faktörleri raporun yayımlanmış sayıldığı günden sonra kullanılır: ara dönem 45, yıl sonu 75 gün sonra. Tablolar kaynağın bugünkü hâlidir, sonradan düzeltilmiş olabilir. Değeri bilinen pay evrenin %60'ından azsa o dönem atlanır.",
         "Bilgi katsayısı, puan sırası ile sonraki getiri sırasının korelasyonudur; aylık veride 0,03–0,05 işe yarar, 0,10 çok yüksektir. t, ortalamanın sıfırdan farklı olup olmadığını ölçer.",
         "Alt dilimi açığa satmak çoğu payda mümkün değildir; üst eksi alt farkı kazanç değil, faktörün gücünün ölçüsüdür. Elde edilebilecek sonuç üst dilimin evrenden farkıdır. Tavanda alınamayan, tabanda satılamayan paylar ve emrin fiyata etkisi hesaba katılmaz.",
         "XU500 ve tüm pay listesinin tarihli üyeliği yayımlanmadığı için o evrenler sunulmaz."]
    return U.text("Nasıl hesaplandı?", "\n".join(x))


def _fkt_card(c, q: dict, y: str, cost: float) -> List[dict]:
    R = _card(q, y, cost)
    ppy, pn = T.PER[q["per"]][1], T.PER[q["per"]][2]
    rows, skip = [], []
    for f, (t, s) in R.items():
        if not s:
            skip.append((f, len(t["d"])))
            continue
        cum, k = [100.0], 100.0
        for a, b in zip(t["g"][-1], t["u"]):
            k *= (1 + a) / (1 + b)
            cum.append(k)
        rows.append({"f": U.cell(T.FACTORS[f].name, T.FACTORS[f].text), "top": s["top"], "act": s["act"], "t": s["t_act"], "net": s["net"] - s["uni"], "sp": s["spread"], "ts": s["t"], "ic": s["ic"], "tic": s["t_ic"], "hit": s["hit"], "turn": s["turn"], "n": s["n"], "y1": (T.compound(t["g"][-1][-ppy:]) - T.compound(t["u"][-ppy:])) * 100 if len(t["u"]) >= ppy else None,
                     "sp0": U.thin(range(len(cum)), cum, 60)[1], "from": s["from"], "_s": "mute" if s["n"] < 24 else "", "_cmd": _git(q, f) + (f" y={y}" if y != "0" else "")})
    if not rows:
        raise NoData("Bu seçimle sınanacak dönem yok", "Daha uzun bir dönem seç.")
    strong = [r for r in rows if abs(r["tic"] or 0) >= 2.5 and r["n"] >= 36]
    uni = next(s for _, s in R.values() if s)
    out = [U.tiles([("Evren ortalaması", uni["uni"], "pct", f"yıllık, eşit ağırlık, {uni['n']} dönem", "str", "Listedeki bütün hisselerden eşit alınsaydı yıllık getiri; faktörler bununla kıyaslanır."), ("Sınanan faktör", len(rows), "int", f"{len(skip)} faktörün verisi yetmedi" if skip and not q.get("dis") else f"{_ng(q)} dilim, {pn} yenileme"), ("Belirgin olan", len(strong), "int", "bilgi katsayısının t'si 2,5 üstü"),
                    ("Şansla beklenen", len(rows) * 0.0124, "n1", "aynı eşiği tesadüfen geçecek faktör", "str", "Birçok faktör denenince biri şansla da iyi görünür. Eşik bu yüzden 2 değil 2,5 alındı; 3'ün altındaki sonuçlara temkinli yaklaş.")]),
           U.table("Faktör karnesi", [U.col("f", "Faktör"), U.col("act", "Üst dilim − evren", "pp", dec=1, heat=True, tip="Yıllık bileşik getirilerin farkı, maliyetsiz"), U.col("t", "t", "n1", tip="Dönem dönem farkların ortalaması ÷ standart hatası"), U.col("net", "Maliyet sonrası", "pp", dec=1, tip="Aynı fark, alım satım maliyeti düşüldükten sonra"), U.col("top", "Üst dilim yıllık", "pct", dec=1, tip="Ölçüte göre en üstteki dilimin yıllık getirisi"), U.col("sp", "Üst − alt", "pp", dec=1, tip="En üst ile en alt dilimin yıllık bileşik getirilerinin farkı"), U.col("ts", "t", "n1", tip="Üst − alt farkının t değeri"),
                                      U.col("ic", "Bilgi katsayısı", "n3", tip="Puan sırası ile sonraki getiri sırasının korelasyonu, dönemlerin ortalaması"), U.col("tic", "t", "n1", tip="Bilgi katsayısının t değeri; 2,5'in altı rastlantı olabilir"), U.col("hit", "İsabet", "pc", dec=0, tip="Üst dilimin evreni geçtiği dönemlerin payı"), U.col("turn", "Dönüşüm", "pc", dec=0, tip="Her yenilemede üst dilimin değişen payı"),
                                      U.col("y1", "Son 12 ay", "pp", dec=1, tip="Üst dilim − evren, son bir yılın bileşik getirileriyle"), U.col("sp0", "Üst ÷ evren", "spark"), U.col("n", "Dönem", "int"), U.col("from", "Başlangıç", "ym")], rows, sort=["tic", -1], search=False,
                   note=f"Satıra tıklarsan faktörün ayrıntısı açılır. {pn[0].upper() + pn[1:]} yenileme. Soluk satırların geçmişi 24 dönemden kısadır, sonucu ihtiyatla oku.")]
    if skip and not q.get("dis"):
        out.append(U.note("Verisi yetmeyen: " + ", ".join(f"{T.FACTORS[f].name} ({n} dönem)" for f, n in skip) + ". Mali tablo geçmişi derinleştikçe kendiliğinden açılır."))
    ks = [f for f, (t, s) in R.items() if s and s["n"] >= 24]
    sp = {f: {d: a - b for d, a, b in zip(R[f][0]["d"], R[f][0]["g"][-1], R[f][0]["g"][0])} for f in ks}
    cor = []
    for a in ks:
        z = []
        for b in ks:
            ds = [d for d in sp[a] if d in sp[b]]
            z.append(stats.corr([sp[a][d] for d in ds], [sp[b][d] for d in ds]) if len(ds) >= 24 else None)
        cor.append(z)
    if len(ks) > 2:
        out.append(U.heat("Faktörler birbirine ne kadar benziyor?", [T.FACTORS[k].name for k in ks], [U.cell(SHORT[k], T.FACTORS[k].name) for k in ks], cor, "n1", lo=-1, hi=1, note="Üst − alt farklarının korelasyonu. 1'e yakın iki faktör aynı hisseleri seçer; birlikte kullanmak bir şey katmaz. Eksi olanlar birbirini dengeler."))
    out.append(_method(q))
    return out


def _fkt_one(c, q: dict, f: str, f2: str, y: str, cost: float) -> List[dict]:
    ng, ppy, pn = _ng(q), T.PER[q["per"]][1], T.PER[q["per"]][2]
    t = _card(q, y, cost)[f][0] if not f2 else T.factor_test(_cut(q, y), f, f2, cost, ng)
    s = T.factor_stats(t, ppy)
    c.sub = _fname(f, f2)
    if not s:
        raise NoData(f"{_fname(f, f2)} için {len(t['d'])} dönem var", "En az 6 dönem gerekir. " + ("Mali tablo geçmişi derinleştikçe kendiliğinden açılır." if f in ("ey", "bm", "roe") or f2 in ("ey", "bm", "roe") else "Daha uzun bir dönem ya da başka bir evren seç."))
    g, n = t["g"], s["n"]
    names = [f"{k + 1}. dilim" + (" (en üst)" if k == ng - 1 else " (en alt)" if k == 0 else "") for k in range(ng)]
    out = [U.tiles([("Üst dilim", s["top"], "pct", f"yıllık; evren {_pp(s['uni'])}"), ("Evrenden farkı", s["act"], "pp", f"yılda, t {tr.fmt(s['t_act'], 1)}"), ("Üst − alt", s["spread"], "pp", f"yılda, t {tr.fmt(s['t'], 1)}"), ("Bilgi katsayısı", s["ic"], "n3", f"t {tr.fmt(s['t_ic'], 1)}", "str", "Puan sırası ile sonraki getiri sırasının korelasyonu"),
                    ("Evreni geçtiği dönem", s["hit"], "pc", f"{n} {pn} dönem içinde"), ("Dönüşüm", s["turn"], "pc", "her yenilemede değişen pay"), ("Maliyet sonrası", s["net"], "pct", f"evrenin {_far(s['net'] - s['uni'])}")])]
    ta, ti = s["t_act"] or 0, s["t_ic"] or 0
    mono = T.spearman(list(range(ng)), s["groups"]) or 0
    low = T.tstat([b - a for a, b in zip(t["u"], g[0])]) or 0
    x = [T.FACTORS[f].text + "."] + ([T.FACTORS[f2].text + "."] if f2 else [])
    x.append(f"Sıralama gücü belirgin: bilgi katsayısının t'si {tr.fmt(ti, 1)}." if ti >= 2.5 else f"Faktör ters çalışmış: bilgi katsayısının t'si {tr.fmt(ti, 1)}." if ti <= -2.5 else f"Sıralama gücü belirgin değil: bilgi katsayısının t'si {tr.fmt(ti, 1)}.")
    x.append(f"Üst dilim evreni yılda {tr.fmt(s['act'], 1)} puan geçmiş ve bu fark şansla zor açıklanır." if ta >= 2 else f"Üst dilim evrenin yılda {tr.fmt(-s['act'], 1)} puan gerisinde kalmış." if ta <= -2 else ("Ama üst" if ti >= 2.5 else "Üst") + " dilimin evrenden farkı şansla açıklanabilir" + ("; güç, en alt dilimin kötü gitmesinden geliyor." if ti >= 2.5 and low <= -2 else "."))
    x.append("Dilimler alttan üste düzgün artıyor." if mono > 0.99 else "Dilimler alttan üste genel olarak artıyor." if mono > 0.7 else "" if ti < 2.5 else "Dilimler alttan üste düzgün artmıyor.")
    x.append("Dönem sayısı az, sonuç değişebilir." if n < 36 else "")
    out.append(U.note(" ".join(q for q in x if q), "good" if ta >= 2 and ti >= 2.5 and mono > 0.85 else "info"))
    dd = [t["e"][0]] + t["z"]
    cum = lambda v: [100.0] + [100 * k for k in _run(v)]
    col = {1: [1], 3: [2, 4, 1], 5: [2, 5, 4, 3, 1]}[ng]
    ss = [U.series(names[k], dd, cum(g[k]), color=col[k], w=2.6 if k in (0, ng - 1) else 1.2) for k in range(ng - 1, -1, -1)] + [U.series("Evren ortalaması", dd, cum(t["u"]), color="ink", dash=True)] + ([U.series(q["kiyas"] if q.get("dis") else "XU100 (temettü hariç)", dd, cum(t["m"]), color="mute", dash=True)] if q.get("kiyas") or not q.get("dis") else [])
    out.append(U.line("Dilimlerin birikimli getirisi", ss, f="n0", h=320, log=True, logon=True, base=True, note="100 ile başlar, maliyetsizdir."))
    rel = lambda a, b: [100.0] + [100 * k for k in _run([(1 + x) / (1 + z) - 1 for x, z in zip(a, b)])]
    out.append(U.row(U.line("Üst dilimin evrene ve alt dilime göre seyri", [U.series("Üst ÷ evren", dd, rel(g[-1], t["u"]), color=1), U.series("Üst ÷ evren, maliyet sonrası", dd, rel(t["net"], t["u"]), color=4), U.series("Üst ÷ alt", dd, rel(g[-1], g[0]), color=3)], f="n0", h=220, refs=[(100, "")], log=True, logon=True, note="Yükseliyorsa faktör o dönem çalışmıştır."),
                     U.bars("Dilimlerin yıllık getirisi, %", names, [{"name": "Yıllık", "v": s["groups"], "color": 1}], f="n1", h=220, labels=True, refs=[(s["uni"], "Evren")], note="Düzgün bir faktörde sütunlar alttan üste doğru artar.")))
    ic = t["ic"]
    ma = [None if i < ppy - 1 else stats.mean([x for x in ic[i - ppy + 1:i + 1] if x is not None]) for i in range(n)]
    out.append(U.line("Bilgi katsayısı, dönem dönem", [U.series(pn[0].upper() + pn[1:], t["d"], ic, kind="hist", color="sign"), U.series("Son bir yılın ortalaması", t["d"], ma, color="hot")], f="n2", h=170, zero=True, olc="ort"))
    ys: Dict[int, list] = {}
    for i, d in enumerate(t["e"]):
        ys.setdefault(d // 10000, []).append(i)
    rows = []
    for k, ix in sorted(ys.items(), reverse=True):
        z = lambda v: (T.compound([v[i] for i in ix]) - 1) * 100
        a = {"y": str(k), "top": z(g[-1]), "u": z(t["u"]), "bot": z(g[0]), "net": z(t["net"]), "m": z(t["m"]), "ic": stats.mean([ic[i] for i in ix if ic[i] is not None]), "n": len(ix)}
        a.update(d1=a["top"] - a["u"], d2=a["top"] - a["bot"])
        rows.append(a)
    h1, h2 = T.factor_stats(_part(t, range(n // 2)), ppy), T.factor_stats(_part(t, range(n // 2, n)), ppy)
    peak = sorted(range(n), key=lambda i: g[0][i] - g[-1][i])[:3]
    h3 = T.factor_stats(_part(t, [i for i in range(n) if i not in peak]), ppy)
    out.append(U.table("Yıl yıl", [U.col("y", "Yıl"), U.col("top", "Üst dilim", "pct", dec=1), U.col("net", "Maliyet sonrası", "pct", dec=1), U.col("u", "Evren", "pct", dec=1), U.col("d1", "Üst − evren", "pp", dec=1, heat=True), U.col("bot", "Alt dilim", "pct", dec=1), U.col("d2", "Üst − alt", "pp", dec=1, heat=True)] + ([U.col("m", q["kiyas"] if q.get("dis") else "XU100", "pct", dec=1)] if q.get("kiyas") or not q.get("dis") else []) + [U.col("ic", "Bilgi katsayısı", "n3"), U.col("n", "Dönem", "int")],
                       rows, nosort=True, search=False, note="Dönemler alım gününün yılına yazılır; ilk ve son yıl eksik olabilir."))
    if h1 and h2 and h3:
        lab = lambda a, b: f"{tr.month(t['e'][a] // 100, True)} – {tr.month(t['z'][b - 1] // 100, True)}"
        out.append(U.table("Sonuç birkaç döneme mi bağlı?", [U.col("n", "Dönem"), U.col("act", "Üst − evren", "pp", dec=1), U.col("t_act", "t", "n1"), U.col("spread", "Üst − alt", "pp", dec=1), U.col("t", "t", "n1"), U.col("ic", "Bilgi katsayısı", "n3"), U.col("t_ic", "t", "n1"), U.col("turn", "Dönüşüm", "pc", dec=0)],
                           [dict(h1, n=f"İlk yarı · {lab(0, n // 2)}"), dict(h2, n=f"İkinci yarı · {lab(n // 2, n)}"), dict(h3, n="En iyi üç dönem olmasa")], nosort=True, search=False,
                           note="En iyi üç dönem: " + ", ".join(f"{tr.day(t['e'][i])} ({tr.fmt((g[-1][i] - g[0][i]) * 100, 1, True)} puan)" for i in sorted(peak)) + ". Yalnız ilk yarıda ya da yalnız bu dönemlerde çalışmış bir faktör şans eseri olabilir."))
    out += _holding(q, f, f2)
    out.append(_method(q))
    return out


def _run(v: List[float]) -> List[float]:
    out, k = [], 1.0
    for x in v:
        k *= 1 + x
        out.append(k)
    return out


def _part(t: dict, ix) -> dict:
    """Testin yalnız seçilen dönemleri."""
    return {k: ([[z[i] for i in ix] for z in v] if k == "g" else [v[i] for i in ix] if isinstance(v, list) and len(v) == len(t["d"]) else v) for k, v in t.items()}


def _now(q: dict, f: str, f2: str) -> Tuple[List[Optional[float]], List[int], set]:
    """(bugünkü puanlar, üst dilimdeki paylar, son yenilemedeki üst dilim)"""
    ng = _ng(q)
    p, h = q["live"], q["held"]
    sc = T.scores(p, f, f2)
    top = T.groups(sc, p["c"], ng)[-1] if T.usable(sc, ng) else []
    old = set()
    if h:
        so = T.scores(h, f, f2)
        old = {h["c"][i] for i in T.groups(so, h["c"], ng)[-1]} if T.usable(so, ng) else set()
    return sc, sorted(top, key=lambda i: -(sc[i] or 0)), old


def _holding(q: dict, f: str, f2: str) -> List[dict]:
    """Bugün üst dilimde olanlar."""
    sc, top, old = _now(q, f, f2)
    p, h = q["live"], q["held"]
    if not top:
        return []
    sn, names = _foto(q)
    rows = []
    for r, i in enumerate(top, 1):
        k = p["c"][i]
        z = sn.get(k, {})
        rows.append({"r": r, "code": _hisse(q, k), "name": names.get(k), "sector": z.get("sector"), "sc": 100 * sc[i], "x": p["x"][f][i], "x2": p["x"][f2][i] if f2 else None, "st": U.cell("sürüyor", "Son yenilemede de üst dilimdeydi", "mute") if k in old else U.cell("yeni", "Son yenilemede üst dilimde değildi", "hot"), "px": z.get("px"), "m1": z.get("m1"), "y1": z.get("y1"), "mcap": z.get("mcap"), "_d": inst.kurus(z.get("ccy") or borsa.need(q["m"]).ccy, z.get("px")) if q.get("dis") else None})
    F = T.FACTORS
    cols = [U.col("r", "Sıra", "int"), U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("sc", "Puan", "bar", dec=0, tip="Evren içindeki yüzdelik sıra; 100 en iyi"), U.col("x", F[f].name, F[f].f)] + ([U.col("x2", F[f2].name, F[f2].f)] if f2 else []) + [
        U.col("st", "Durum"), U.col("px", "Fiyat", "px"), U.col("m1", "1 ay", "pct"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")]
    now = ""
    if h and old:
        ix = [i for i, k in enumerate(h["c"]) if k in old]
        so = [i for i, a in enumerate(T.scores(h, f, f2)) if a is not None]
        now = f" {tr.day(h['e'])} gününden beri süren dönemde üst dilim {_pp(100 * sum(h['r'][i] for i in ix) / len(ix))}, evren {_pp(100 * sum(h['r'][i] for i in so) / len(so))}."
    gone = sorted(old - {p["c"][i] for i in top})
    sec = Counter(r["sector"] or "Diğer" for r in rows)
    return [U.table(f"Bugün üst dilimde olanlar · {tr.day(p['d'])}", cols, rows, sort=["r", 1], cmd="" if q.get("dis") else "{code} DES", limit=50, search=False,
                    note=f"Bugün yeniden sıralansa seçilecek {len(rows)} pay.{now}" + (f" Çıkacaklar: {', '.join(gone[:20])}." if gone else "") + (f" En çok pay {sec.most_common(1)[0][0]} sektöründe ({sec.most_common(1)[0][1]})." if len(sec) > 1 else "") + " Alım önerisi değildir.")]


def _fkt_list(c, q: dict, f: str, f2: str) -> List[dict]:
    c.sub = _fname(f, f2)
    out = _holding(q, f, f2)
    if not out:
        raise NoData(f"{_fname(f, f2)} bugün hesaplanamıyor", "Evrendeki payların çoğunun bu ölçütü bilinmiyor.")
    sc, top, _ = _now(q, f, f2)
    sec, al = Counter(), Counter()
    sn = _foto(q)[0]
    for i, k in enumerate(q["live"]["c"]):
        n = sn.get(k, {}).get("sector") or "Diğer"
        al[n] += 1
        sec[n] += i in top
    cats = [n for n, _ in (sec + Counter()).most_common(12)]
    out.append(U.bars("Sektör dağılımı, %", cats, [{"name": "Üst dilim", "v": [100 * sec[n] / len(top) for n in cats], "color": 1}, {"name": "Evren", "v": [100 * al[n] / len(q["live"]["c"]) for n in cats], "color": 4}], f="n0", horiz=True, h=40 + 34 * len(cats), note="Faktör bir sektöre yığılıyorsa sonuç faktörün değil sektörün olabilir."))
    F = T.FACTORS
    rows = [{"code": _hisse(q, k), "sector": sn.get(k, {}).get("sector"), "sc": None if sc[i] is None else 100 * sc[i], "x": q["live"]["x"].get(f, [None] * len(sc))[i], **({"x2": q["live"]["x"].get(f2, [None] * len(sc))[i]} if f2 else {})} for i, k in enumerate(q["live"]["c"])]
    out.append(U.table("Bütün evren", [U.col("code", "Kod", "sym"), U.col("sector", "Sektör"), U.col("sc", "Puan", "bar", dec=0), U.col("x", F[f].name, F[f].f)] + ([U.col("x2", F[f2].name, F[f2].f)] if f2 else []), rows, sort=["sc", -1], cmd="" if q.get("dis") else "{code} FKT", limit=60, search=True))
    return out


def _fkt_stock(c, q: dict, y: str, cost: float) -> List[dict]:
    p, ng = q["live"], _ng(q)
    if c.code not in p["c"]:
        if q.get("dis"):
            raise NoData(f"{c.code} {_un(q)} evreninde değil", "Evreni değiştir ya da benzerleriyle `RV` ekranında karşılaştır.")
        raise NoData(f"{c.code} {_un(q)} evreninde değil", "Evreni değiştir; en çok işlem gören 200 listesi daha geniştir. Listede de yoksa hisse yeterince işlem görmüyordur.")
    i, R = p["c"].index(c.code), _card(q, y, cost)
    rows = []
    for f, F in T.FACTORS.items():
        if q.get("dis") and f not in FIYATLI:
            continue
        sc, s = T.scores(p, f), R[f][1]
        k = sc[i]
        gr = None if k is None else next((n for n, z in enumerate(T.groups(sc, p["c"], ng)) if i in z), None)
        rows.append({"k": f, "f": U.cell(F.name, F.text, cmd=_git(q, f)), "x": U.cell(p["x"].get(f, [None] * len(sc))[i], f=F.f), "sc": None if k is None else 100 * k, "g": None if gr is None else f"{gr + 1} / {ng}", "ic": s["ic"] if s else None, "tic": s["t_ic"] if s else None, "act": s["act"] if s else None, "w": None if k is None or not s or s["t_ic"] is None else (k - 0.5) * s["t_ic"]})
    w = [r for r in rows if r["w"] is not None and abs(r["tic"]) >= 2]
    plus, minus = sorted((r for r in w if r["w"] > 0.3), key=lambda r: -r["w"])[:3], sorted((r for r in w if r["w"] < -0.3), key=lambda r: r["w"])[:3]
    nm = lambda v: ", ".join(tr.lower(U_v(r["f"])) if r["w"] < 0 or r["tic"] > 0 else TERS[r["k"]] for r in v)
    t = "Geçmişte işe yaramış ölçütlerden " + (f"lehine olanlar: {nm(plus)}" if plus else "belirgin biçimde lehine olan yok") + (f"; aleyhine olanlar: {nm(minus)}." if minus else "; belirgin biçimde aleyhine olan yok.")
    return [U.note(t), U.table(f"{c.code} faktörlerde nerede? · {_un(q)}", [U.col("f", "Faktör"), U.col("x", "Değer", "n2"), U.col("sc", "Puan", "bar", dec=0, tip="Evren içindeki yüzdelik sıra; 100 faktöre göre en iyi"), U.col("g", "Dilim", tip="1 en alt, en büyük sayı en üst dilim"), U.col("ic", "Faktörün bilgi katsayısı", "n3"), U.col("tic", "t", "n1", tip="2'nin üstü: faktör geçmişte belirgin çalışmış"), U.col("act", "Üst dilim − evren", "pp", dec=1)],
            rows, sort=["sc", -1], search=False, note="Puan bugünkü sıralamadır; faktörün geçmiş başarısı evrenin tamamı içindir, tek hisse için söz vermez."), _method(q)]


# === OLAY =======================================================================================================
OSAY = {"bilanco": "bilanço/mali tablo", "giris": "endekse giriş/XU100 giriş/XU100 e giriş", "cikis": "endeksten çıkış/XU100 çıkış/XU100 den çıkış", "giris30": "XU030 giriş/XU030 a giriş",
        "cikis30": "XU030 çıkış/XU030 dan çıkış", "brutgir": "brüt takas/tedbir", "sertartis": "sert artış"}


@fn("OLAY", "Olay etkisi", "Analiz", opt=inst.STOCKS, alias=("ETKI", "OLAYETKI"), topics=("snap", "eod"),
    desc="Temettü, bedelsiz, bilanço, geri alım, endekse giriş, tavan gibi bir olayın öncesinde ve sonrasında hissenin XU100'e göre ortalama seyri; ABD hissesinde resmî bildirim türlerinden sonra fiyat", ex="OLAY temettu")
def olay(c):
    """Her olayda hissenin XU100'e göre birikimli farkı hesaplanır, bütün olayların ortalaması alınır. THYAO OLAY yalnız o hissenin olaylarını gösterir.
    OLAY temettü, OLAY geri alım, OLAY tavan doğrudan o olayı açar. Kendi olayını da yazabilirsin: OLAY kesisim(sma(50), sma(200)) ya da Olay listesinden Kendi kuralın."""
    if c.r and c.r["kind"] != "EQ":
        return sayim(c)
    typed = _typed(c)
    if c.p.get("t") is None and (typed or c.p.get("kural") is not None):
        c.p, c.args = {"kural": typed, **c.p, "t": "kural"}, []
    if not typed:
        hit, c.args = _named(c.args, {k: [k, e.name] + OSAY.get(k, "").split("/") for k, e in T.EVENTS.items()})
        if hit:
            c.p.setdefault("t", hit[0])
    order = {g: i for i, g in enumerate(dict.fromkeys(e.grp for e in T.EVENTS.values()))}
    ks = [("", "Bütün olaylar")] + [(k, e.name) for k, e in sorted(T.EVENTS.items(), key=lambda q: order[q[1].grp])]
    t = c.opt("t", "Olay", ks, "", "select")
    u = "" if c.r else c.opt("u", "Evren", [("", "Bütün paylar"), ("XU100", "BIST 100"), ("XU030", "BIST 30")], "XU100" if t == "kural" else "", tip="Payın olay günündeki endeks üyeliği")
    h = int(c.opt("p", "Sonrası", [("20", "20 gün"), ("40", "40 gün"), ("60", "60 gün")]))
    _unknown(c, "ne bir BIST payı ne olay adı ne de kural; yok sayıldı.", "Bir kuralın bu hissede geçmişte ne getirdiği için `{k} BTST`; temettü ve bölünme günleri `{k} GP` grafiğinde işaretlidir.")
    if c.r and not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", c.r["id"]):
        raise NoData(f"{c.code} için fiyat geçmişi yok")
    if not t:
        return _olay_card(c, u, h, c.code)
    K = T.EVENTS[t]
    lo = c.num("e", f"En az {K.size.split(',')[0].lower()} %", K.lo, 0, 1000, w=56) if K.size else 0.0
    out, rule = [], ""
    if t == "kural":
        rule = c.p.get("kural")
        rule = "kesisim(sma(50), sma(200))" if rule is None else rule
        try:
            if T.parse(rule) is None:
                raise UserError("Kural boş", hint=T.Parser.HINT)
        except UserError as e:
            return [U.custom("btst", {"t": "kural", "one": 1, "giris": rule, "err": f"{e}. {e.hint}"})]
        out.append(U.custom("btst", {"t": "kural", "one": 1, "giris": rule, "err": ""}))
        rule = T.show(T.parse(rule))
    only = c.code

    def f(tick):
        x = T.cross()
        return T.study(x, T.find_events(x, t, u, lo, rule, only), K.pre, h, K.div)
    r = daily(c, "olay:" + _key(t, u, lo, rule, only, h), f)
    c.src("Borsa İstanbul", surum.last(), "eod")
    if t in ("bilanco", "gerialim", "yeniis"):
        c.src("KAP")
    elif t in ("temettu", "bedelsiz", "bedelli", "halkaarz"):
        c.src("İş Yatırım")
    c.sub = K.name
    if not r["n"] and not r["last"]:
        raise NoData(f"{c.code + ' için ' if only else ''}{K.name.lower().replace('i̇', 'i')} olayı bulunamadı", "Başka bir olay seç ya da eşiği düşür.")
    return out + _olay(c, t, K, r, h, lo, only)


def _kap_from() -> str:
    return tr.day(mdb.val("SELECT MIN(d) FROM kap", default=0) or surum.last())


def _olay_all(u: str, h: int, only: str) -> Tuple[str, Callable]:
    """Bütün olay türlerinin özeti: (önbellek anahtarı, hesap)"""
    def f(tick):
        x, out = T.cross(), {"k": {}, "last": []}
        ks = [k for k in T.EVENTS if k != "kural"]
        for i, k in enumerate(ks):
            tick(i, len(ks))
            K = T.EVENTS[k]
            r = T.study(x, T.find_events(x, k, u, K.lo, "", only), K.pre, h, K.div, 40 if only else 1)
            out["k"][k] = {"n": r["n"], "open": r["open"], "codes": r["codes"], "from": r["from"], "last": r["last"][0]["d"] if r["last"] else None, "by": r["by"],
                           "r": {f"{q['k']}{q['h'] if q['k'] == 'sonra' else ''}": [q["mean"], q["med"], q["hit"], q["t"]] for q in r.get("rows", [])}}
            if only:
                out["last"] += [dict(q, t=k) for q in r["last"]]
        return out
    return "olaylar:" + _key(u, h, only), f


def _olay_card(c, u: str, h: int, only: str) -> List[dict]:
    """Bütün olay türleri tek tabloda; tek hissede ayrıca olayların zaman sırası."""
    D = daily(c, *_olay_all(u, h, only))
    c.src("Borsa İstanbul", surum.last(), "eod")
    c.src("KAP")
    c.src("İş Yatırım")
    arg = f" u={u}" * bool(u) + f" p={h}" * (h != 20)
    rows, none = [], []
    for k, q in D["k"].items():
        K = T.EVENTS[k]
        if not q["n"] and not q["open"]:
            none.append(K.name)
            continue
        g = lambda w, j=0: (q["r"].get(w) or [None] * 4)[j]
        rows.append({"g": K.grp, "k": U.cell(K.name, K.text), "n": q["n"], "codes": q["codes"], "a": g("once"), "b": g("gun"), "s1": g("sonra1"), "s5": g("sonra5"), "s": g(f"sonra{h}"), "m": g(f"sonra{h}", 1), "hit": g(f"sonra{h}", 2), "t": g(f"sonra{h}", 3), "from": q["from"], "last": q["last"],
                     "_s": "mute" if q["n"] < 30 and not only else "", "_cmd": (only + " " if only else "") + f"OLAY t={k}{arg}"})
    if not rows:
        raise NoData(f"{only or 'Bu evren'} için kayıtlı olay yok")
    gs = list(dict.fromkeys(r["g"] for r in rows))
    rows.sort(key=lambda r: gs.index(r["g"]))
    out = []
    if not only:
        sig = [r for r in rows if r["n"] >= 30 and abs(r["t"] or 0) >= 3]
        nm = lambda v: ", ".join(tr.lower(U_v(r["k"])) if not U_v(r["k"]).startswith("BIST") else U_v(r["k"]) for r in v)
        up, dn = [r for r in sig if r["s"] > 0], [r for r in sig if r["s"] < 0]
        # ortalaması belirgin ama medyanı ters yönde: sonucu birkaç uç olay belirliyor
        few = [f"Ortalama yanıltmasın, medyan ters yönde: {nm(v)}. Bu olayların yarısından çoğu endeksin {a}, ortalamayı az sayıda büyük {b} belirledi."
               for v, a, b in (([r for r in up if (r["m"] or 0) < 0], "gerisinde kaldı", "yükseliş"), ([r for r in dn if (r["m"] or 0) > 0], "önünde gitti", "düşüş")) if v]
        out.append(U.note(" ".join([f"Olay gününün kapanışında alınıp {h} gün tutulan hisselerin XU100'e göre ortalama farkı.", f"Belirgin biçimde önde: {nm(up)}." if up else "Belirgin biçimde önde olan yok.",
                                    f"Belirgin biçimde geride: {nm(dn)}." if dn else "Belirgin biçimde geride olan yok.", *few,
                                    f"{len(rows)} olay türü birlikte sınandığı için eşik 2 değil 3 alındı; t'si 2 ile 3 arasında olanlardan biri şansla da çıkabilir."])))
    alt = "2'nin" if only else "3'ün"
    cols = [U.col("k", "Olay"), U.col("n", "Sayı", "int", tip="Penceresi tamamlanmış olaylar")] + ([] if only else [U.col("codes", "Hisse", "int", nm=True)]) + [
        U.col("a", "Önceki 10 gün", "pct", nm=True), U.col("b", "Olay günü", "pct", nm=True), U.col("s1", "+1", "pct", tip="Olay gününün kapanışından bir işlem günü sonra", nm=True), U.col("s5", "+5", "pct", nm=True), U.col("s", f"+{h}", "pct", heat=True), U.col("m", f"+{h} medyan", "pct"), U.col("hit", "Endeksi geçen", "pc", dec=0), U.col("t", "t", "n1", tip=f"+{h} gün ortalamasının t değeri; {alt} altı rastlantı olabilir"), U.col("last", "Son olay", "date", nm=True), U.col("from", "İlk", "ym", nm=True)]
    out.append(U.table("Hangi olaydan sonra ne oluyor?" if not only else f"{only}: hangi olaydan sonra ne olmuş?", cols, rows, group="g", nosort=True, search=False,
                       note="XU100'e göre fark, olayların ortalaması; +1, +5 ve +" + str(h) + " olay gününün kapanışından ölçülür. Satıra tıklarsan yol grafiği, dağılım ve olay listesi açılır." + (" Ortalama en az üç olayla hesaplanır." if only else " Soluk satırlarda 30'dan az olay var.") + (f" Kayıtta olmayan: {', '.join(none)}." if none else "")))
    if only:
        z = sorted(D["last"], key=lambda q: -q["d"])[:60]
        out.append(U.table("Olayların sırası", [U.col("d", "Gün", "date"), U.col("k", "Olay"), U.col("size", "Büyüklük", "pc", dec=1, tip="Temettüde verim, bedelsiz ve bedellide oran, sert harekette günlük değişim", nm=True), U.col("gun", "Olay günü", "pct"), U.col("h1", "+1", "pct", nm=True), U.col("h5", "+5", "pct", nm=True), U.col("h10", "+10", "pct", nm=True), U.col("h20", "+20", "pct"), U.col("now", "Son fark", "pct", tip=f"En çok {h} gün")],
                           [dict(q, k=T.EVENTS[q["t"]].name, _cmd=f"{only} OLAY t={q['t']}{arg}") for q in z], sort=["d", -1], limit=30, search=True))
    out.append(U.text("Nasıl hesaplandı?", "Fark = hissenin getirisi ÷ XU100'ün getirisi − 1. Temettü olayında temettü getiriye eklenir, ötekilerde iki taraf da temettü hariçtir. Ortalamaya yalnız bütün penceresi yaşanmış olaylar girer; olaydan sonra borsadan çıkan pay bu yüzden yer almaz.\n"
                      f"Rapor, geri alım ve iş ilişkisi olayları {_kap_from()} gününden beri tutulan KAP arşivine dayanır; ötekiler 2015 sonundan beri. Tavanda ya da tabanda kilitli kapanan günün kapanışından işlem yapmak çoğu zaman mümkün değildir: halka arzın ilk günlerinde, tavan, taban, sert yükseliş ve düşüşte +1 sütununu elde edilebilir sayma."))
    return out


def _olay(c, t: str, K: T.Kind, r: dict, h: int, lo: float, only: str) -> List[dict]:
    out: List[dict] = []
    few = r["n"] < 3
    R = {(q["k"], q["h"]): q for q in r.get("rows", [])}
    zero = "ilk işlem günü" if t == "halkaarz" else "olay günü"
    if not few:
        a, g, b = R["sonra", h], R.get(("gun", 0)), R.get(("once", -K.pre))
        out.append(U.tiles([("Olay", r["n"], "int", f"{r['codes']} hisse, {tr.day(r['from'])[-4:]}–{tr.day(r['to'])[-4:]}"), (f"Önceki {K.pre} gün", b["mean"], "pct", f"medyan {_pp(b['med'])}") if b else None, ("Olay günü", g["mean"], "pct", f"medyan {_pp(g['med'])}") if g else None, (f"Sonraki {h} gün", a["mean"], "pct", f"medyan {_pp(a['med'])}"),
                            ("Endeksi geçen", a["hit"], "pc", f"olayların, {h} gün sonra"), ("t değeri", a["t"], "n1", "2'nin üstü belirgin", "str", f"Aynı {r['by']} içindeki olaylar bağımsız sayılmadı.") if a["t"] is not None else None]))
        tv = a["t"]
        w = f"Olay gününün kapanışında alanın {h} gün sonraki sonucu XU100'den ayırt edilemiyor" if tv is None or abs(tv) < 2 else f"Olay gününün kapanışında alan, {h} gün sonra XU100'ün ortalama {_pp(abs(a['mean']))} {'önünde' if a['mean'] > 0 else 'gerisinde'}"
        out.append(U.note(f"{K.text}. {w}; endeksi geçen olayların payı %{tr.fmt(a['hit'], 0)}." + (" Ortalama ile medyan ayrı yönde: sonucu birkaç uç olay belirliyor." if a["mean"] * a["med"] < 0 else "") + (f" {r['n']} olay az, sonuç değişebilir." if r["n"] < 30 else ""), "warn" if r["n"] < 30 else "info"))
        rd = lambda v: [None if x is None else round(x, 3) for x in v]
        d = {"t": "yol", "title": "Olayın çevresinde XU100'e göre birikimli fark", "sub": f"{tr.fmt(r['n'], 0)} olay" + (f", {r['open']} olayın süresi dolmadı" if r["open"] else ""), "d": r["t"], "mean": rd(r["mean"]), "med": rd(r["med"]), "zero": zero,
             "note": ("Yol olaydan önceki günün kapanışında sıfırdır, öncesi o güne kadarki farktır" if K.pre else "Yol ilk günün kapanışında sıfırdır") + "; yatay eksen işlem günüdür. " + ("Getiri temettü dahildir. " if K.div else "") + "Endeksin getirisi düşülmüştür, hissenin kendi yükselişi değildir."}
        if r["n"] >= 5:
            d.update(q1=rd(r["q1"]), q3=rd(r["q3"]), **({"band": rd(r["band"])} if any(r["band"]) else {}))
        if r.get("paths"):
            d["paths"] = [{"n": f"{q['c']} {tr.day(q['d'])}", "v": rd(q["v"])} for q in r["paths"]]
        out.append(U.custom("btst", d))
        nm = lambda q: f"Önceki {K.pre} gün" if q["k"] == "once" else "Olay günü" if q["k"] == "gun" else f"Sonraki {q['h']} gün"
        tb = U.table("Pencere pencere", [U.col("n", ""), U.col("mean", "Ortalama", "pct"), U.col("med", "Medyan", "pct"), U.col("hit", "Endeksi geçen", "pc", dec=0), U.col("q1", "Alt çeyrek", "pct", dec=1, tip="Olayların dörtte biri bunun altında"), U.col("q3", "Üst çeyrek", "pct", dec=1, tip="Olayların dörtte biri bunun üstünde"), U.col("t", "t", "n1")], [dict(q, n=nm(q)) for q in r["rows"]], nosort=True, search=False,
                     note="Sonraki günler olay gününün kapanışından ölçülür: olayı görüp o gün alan birinin farkı.")
        lab = ["−30 altı", "−30…−20", "−20…−15", "−15…−10", "−10…−5", "−5…0", "0…5", "5…10", "10…15", "15…20", "20…30", "30 üstü"]
        out.append(U.row(tb, U.bars(f"{h} gün sonraki farkın dağılımı, %", lab, [{"name": "Olay sayısı", "v": r["hist"], "color": 1}], f="int", h=210)))
        sz = [dict(q, r=f"%{tr.fmt(q['lo'], 1)} – %{tr.fmt(q['hi'], 1)}") for q in r.get("sizes") or []]
        yr = [dict(q, y=str(q["y"])) for q in r["years"]]
        two = [U.table(f"Yıl yıl, sonraki {h} gün", [U.col("y", "Yıl"), U.col("n", "Olay", "int"), U.col("mean", "Ortalama", "pct"), U.col("med", "Medyan", "pct"), U.col("hit", "Endeksi geçen", "pc", dec=0)], yr[::-1], nosort=True, search=False) if len(yr) > 1 and not (only and r["n"] <= 12) else None,
               U.table(f"Büyüklüğe göre, sonraki {h} gün", [U.col("r", K.size), U.col("n", "Olay", "int"), U.col("mean", "Ortalama", "pct"), U.col("med", "Medyan", "pct"), U.col("hit", "Endeksi geçen", "pc", dec=0), U.col("t", "t", "n1")], sz, nosort=True, search=False, note="Olaylar büyüklüğe göre üç eşit parçaya bölündü.") if sz else None]
        two = [q for q in two if q]
        if two:
            out.append(U.row(*two))
    else:
        out.append(U.note(f"{K.text}. Penceresi tamamlanmış {r['n']} olay var; ortalama için en az 3 gerekir. Tek tek sonuçlar aşağıda.", "warn"))
    hs = [k for k in (1, 5, 10, 20, 40, 60) if k <= h]
    names = dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ'"))
    rows = [dict(q, code=q["c"], name=names.get(q["c"]), now=U.cell(q["now"], f"{q['k']} işlem günü" if not q["done"] else "süre doldu", ""), st=U.cell("tamam", c="mute") if q["done"] else U.cell(f"{q['k']}. gün" if q["k"] else "olay günü", "Süresi dolmadı; ortalamaya katılmadı", "hot")) for q in r["last"]]
    out.append(U.table(f"Son olaylar{' · ' + only if only else ''}", [U.col("d", "Gün", "date")] + ([] if only else [U.col("code", "Kod", "sym"), U.col("name", "Ad")]) + ([U.col("size", K.size, "n1")] if K.size else []) + ([U.col("gun", "Olay günü", "pct")] if K.pre else []) + [U.col(f"h{k}", f"+{k}", "pct", tip=f"Olay gününün kapanışından {k} işlem günü sonra, XU100'e göre") for k in hs] + [U.col("now", "Son fark", "pct"), U.col("st", "Süre")],
                       rows, sort=["d", -1], limit=60, cmd="{code} GP", search=not only))
    x = ["Fark = hissenin getirisi ÷ XU100'ün getirisi − 1. " + ("Hisse getirisi temettü dahil, endeks temettü hariçtir." if K.div else "Hisse fiyatı bölünmeye göre düzeltilmiştir; iki taraf da temettü hariçtir."), "Ortalamaya yalnız bütün penceresi yaşanmış olaylar girer. Olaydan sonra borsadan çıkan pay da bu yüzden ortalamada yer almaz.",
         f"t değerinde aynı {r['by']} içindeki olaylar tek küme sayılır; aynı günlere yığılan olaylar kanıtı olduğundan güçlü göstermez."]
    if t in ("bilanco", "gerialim", "yeniis"):
        x.append(f"KAP arşivi {_kap_from()} gününde başlıyor; sonuç bu kısa döneme aittir. Seans kapandıktan (18.00) sonra gelen bildirim ertesi işlem gününe yazılır.")
    if t in ("giris", "cikis", "giris30", "cikis30"):
        x.append("Endeks değişikliği uygulamadan yaklaşık iki hafta önce duyurulur; fiyatın büyük kısmı duyuruda oluşabilir. Önceki 10 güne bak.")
    if t == "halkaarz":
        x.append("Yeni paylar ilk günlerde çoğu kez tavanda kilitlidir; ilk günün kapanışından alım çoğu zaman mümkün değildir. Buradaki fark halka arz fiyatından değil, o kapanıştan ölçülür.")
    if t in ("tavan", "taban", "sertartis", "sertdusus"):
        x.append("Tavanda ya da tabanda kilitli kapanan günün kapanışından işlem yapmak çoğu zaman mümkün değildir; ertesi günün farkını elde edilebilir sayma.")
    out.append(U.text("Nasıl hesaplandı?", "\n".join(x)))
    return out


# --- gece hazırlığı -------------------------------------------------------------------------------------------------
def prepare(ctx=None) -> str:
    """Bültenden sonra en çok açılan sonuçları önceden hesaplar; ekran ilk açılışta beklemesin."""
    todo = [(f"kup:{u}:A", lambda tick, u=u: T.cube(T.cross(), u, "A", tick)) for u in ("XU100", "LIKIT", "XU030")] + [_olay_all("", 20, "")]
    day, stamp, n, bad = surum.rev(), _stamp(), 0, 0
    for i, (key, f) in enumerate(todo):
        k = "strat:" + key
        if mdb.val("SELECT 1 FROM kv WHERE k=? AND as_of=? AND src=?", k, day, stamp):
            continue
        j = _begin(k, day, f, True)
        while not j["done"].wait(1):
            if ctx:
                ctx.step(i + j["pct"] / 100, len(todo))
        n, bad = n + (j["err"] is None), bad + (j["err"] is not None)
        if j["err"]:
            log.info("Hazırlık %s: %s", key, j["err"])
    return f"{n} tablo hesaplandı" + (f", {bad} tablo hesaplanamadı" if bad else "") if n or bad else "güncel"

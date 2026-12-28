"""Portföyün kıyası: kullanıcının ülkesinin ana endeksi, faizi ve enflasyonu; isterse kendi seçtiği endeks ya da fon.

Türkiye'de XU100, TLREF ve TÜFE. ABD'de ana kıyas S&P 500'ün kendisi değil onu izleyen fondur (SPY): endeks temettüyü içermez, portföyünki içerdiği için kıyas
kullanıcının lehine çıkardı; fonun temettüsü yeniden yatırılmış serisi kullanılır. Öteki ülkelerde ana endeks; temettüyü içermiyorsa bu ekranda yazar.
"""
from __future__ import annotations

from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from . import dunya, ev, inst, kiyas, makro, risk, series, ulke


class Olcut(NamedTuple):
    id: str          # pf.bench'in tanıdığı ad ya da sembol
    ad: str          # grafikte ve tabloda
    kisa: str        # cümle içinde
    renk: int
    tam: bool        # getirisinde temettü var


FON = {"US:SPY": "S&P 500 (SPY)", "US:VT": "Dünya hisseleri (VT)", "INT:VWCE.DE": "Dünya hisseleri (VWCE)", "US:QQQ": "Nasdaq 100 (QQQ)"}
_AVRUPA = frozenset("DE FR CH NL ES IT SE NO DK FI BE AT IE PT PL GR GB".split())


def _var(sym: str) -> bool:
    i = inst.iid(sym)
    return bool(i) and mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", i) is not None


def olcut(sym: str, renk: int = 2) -> Optional[Olcut]:
    """Sembolden kıyas; tanınmayan sembolde None."""
    if sym in ("XU100", "IDX:XU100"):
        return Olcut("XU100", "XU100", "XU100", renk, False)
    if sym == "ALTIN":
        return Olcut("ALTIN", "Gram altın", "gram altın", renk, True)
    r = inst.get(sym)
    if r is None:
        return None
    n = FON.get(sym) or (kiyas.short(sym) if r["kind"] == "W" else "Altın" if sym == "CMD:XAUUSD" else r["code"])
    return Olcut(sym, n, "altın" if sym == "CMD:XAUUSD" else n, renk, r["kind"] not in ("W", "IDX") or inst.gross(sym))


def ana(e: Optional[ev.Ev] = None) -> Olcut:
    """Ülkenin ana kıyası."""
    e = e or ev.ev()
    if e.bist:
        return olcut("XU100")                                        # type: ignore[return-value]
    if e.id == "US" and _var("US:SPY"):                              # inene dek endeksin kendisi
        return olcut("US:SPY")                                       # type: ignore[return-value]
    return (olcut(e.idx) if e.idx else None) or olcut("US:VT") or olcut("W:SPX")      # type: ignore[return-value]


def gerekli(e: Optional[ev.Ev] = None) -> List[str]:
    """Kıyas için geçmişi elde olması gereken semboller (pf.warm indirir)."""
    e = e or ev.ev()
    return ["US:SPY"] if e.id == "US" else []


def secenekler(e: Optional[ev.Ev] = None) -> List[Olcut]:
    """Ekrandaki seçenekler: önce ülkenin kıyası."""
    e = e or ev.ev()
    q = [ana(e), olcut("US:SPY"), olcut("INT:VWCE.DE" if e.id in _AVRUPA else "US:VT"), olcut("US:QQQ"), olcut("ALTIN" if e.bist else "CMD:XAUUSD")]
    return list({x.id: x for x in q if x}.values())


def takim(sec: str = "", e: Optional[ev.Ev] = None) -> List[Olcut]:
    """Grafikte ve tabloda yan yana duranlar: kıyas, faiz, enflasyon, altın, dolar. sec: ülkenin ana kıyası yerine kullanıcının seçtiği."""
    e = e or ev.ev()
    x = olcut(sec) if sec else None
    out = [x or ana(e)]
    if e.bist:
        out += [Olcut("TLREF", "TL faizi (TLREF)", "TL faizi", 3, True), Olcut("TUFE", "Enflasyon", "enflasyon", 4, True), Olcut("ALTIN", "Gram altın", "gram altın", 5, True), Olcut("USD", "Dolar", "dolar", 6, True)]
    else:
        out += [Olcut("FAIZ", f"{currency(e.ccy)} faizi", "faiz", 3, True), Olcut("ENF", "Enflasyon", "enflasyon", 4, True), Olcut("CMD:XAUUSD", "Altın", "altın", 5, True)]
        if e.id != "US":
            out.append(Olcut("USD", "Dolar", "dolar", 6, True))
    return [y for i, y in enumerate(out) if y.id not in [z.id for z in out[:i]]]


def currency(c: str) -> str:
    return "TL" if c == "TRY" else {"USD": "Dolar", "EUR": "Avro", "GBP": "Sterlin", "JPY": "Yen"}.get(c, c)


# --- faiz ve enflasyon --------------------------------------------------------------------------------------------------------
_GUN360 = ("USD", "EUR", "CHF", "SEK", "NOK", "DKK")


def _faiz(e: ev.Ev) -> Optional[Callable[[int], Optional[float]]]:
    """Gün → ülkenin gecelik faizinde bekleyen 1 birim paranın değeri."""
    d, v = ulke.faiz_seri(e.ulke)
    return dunya.accrual(d, v, 360 if e.ccy in _GUN360 else 365) if d else None


def risksiz(e: Optional[ev.Ev] = None) -> Tuple[float, str]:
    """(yıllık bileşik risksiz faiz %, açıklaması). Türkiye'de Ayarlar'da seçilen faiz."""
    e = e or ev.ev()
    if e.bist:
        from ..fn._ortak import rf
        return rf()
    d, v = ulke.faiz_seri(e.ulke)
    if not d:
        return 0.0, "risksiz faiz okunamadı, sıfır alındı"
    k = 360 if e.ccy in _GUN360 else 365
    return ((1 + v[-1] / 100 / k) ** 365 - 1) * 100, f"{e.ad} politika faizi {tr.pct(v[-1], 2)}, yıllık bileşiği"


def fiyatlar(u: str) -> Dict[int, float]:
    """{202611: tüketici fiyat endeksi}; seri yoksa boş."""
    if u == "TUR":
        return series.cpi_index()
    try:
        from . import reel                                           # gerçek getiri katmanı: bütün ülkeler
        return reel.endeks(u)
    except ImportError:
        d, v = makro.oku("USCPI") if u == "USA" else ([], [])
        return {x // 100: y for x, y in zip(d, v)}


_enf: Dict[tuple, Optional[Callable[[int], Optional[float]]]] = {}


def enflasyon(e: Optional[ev.Ev] = None) -> Optional[Callable[[int], Optional[float]]]:
    """Gün → ülkenin fiyat düzeyi. Seri yoksa ya da altı aydan eskiyse None: eski enflasyonla bugünkü alım gücü söylenmez."""
    e = e or ev.ev()
    if e.bist:
        return series.cpi_daily()
    k = (e.ulke, cal.today())
    if k not in _enf:
        ix = fiyatlar(e.ulke)
        f = series.cpi_daily(lambda ym: makro.endeks_at(ix, ym)) if ix else None
        _enf.clear()
        if f is None or f(cal.today()) is None:
            return None                                              # veri sonradan inebilir; yokluğu saklanmaz
        _enf[k] = f
    return _enf[k]


def yillik_enflasyon(e: Optional[ev.Ev] = None) -> Optional[Tuple[float, int]]:
    """(son yıllık enflasyon %, 202611)"""
    d, v = ulke.enf_seri((e or ev.ev()).ulke)
    return (v[-1], d[-1] // 100) if d else None


# --- seri ----------------------------------------------------------------------------------------------------------------------
def seri(x: str, days: Sequence[int], unit: str, env) -> List[Optional[float]]:
    """Kıyasın o günlerdeki düzeyi, rapor birimiyle. Hisse ve fonda temettü yeniden yatırılmıştır."""
    e = ev.ev()
    if x in ("FAIZ", "ENF"):
        f = _faiz(e) if x == "FAIZ" else enflasyon(e)
        if f is None:
            return [None] * len(days)
        return [_carp(f(d), e.ccy, unit, d, env) for d in days]
    v = [_kat(y, env.unit(unit, d)) for d, y in zip(days, risk.level(x, days, env))]
    if days and v[-1] and x.split(":")[0] not in ("RT", "IDX"):        # bugün: son kotasyon son kapanıştan yeniyse o
        q, (ds, _) = env.quote(x), env.series(x)
        if q["px"] and q["d"] and ds and q["d"] > ds[-1] and days[-1] >= q["d"] and q["prev"]:
            v[-1] *= q["px"] / q["prev"]
    return v


def _kat(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return a * b if a is not None and b else None


def _carp(v: Optional[float], ccy: str, unit: str, d: int, env) -> Optional[float]:
    """Ülkenin parasıyla bir düzeyi rapor birimine çevirir."""
    if v is None or unit == ccy:
        return v
    return _kat(_kat(v, env.rate(ccy, d)), env.unit(unit, d))


# --- risk: getiriler ülkenin parasıyla -------------------------------------------------------------------------------------------
def evde(h: risk.Hist, ccy: str, env) -> risk.Hist:
    """risk.history TL ile hesaplar; bu, aynı getirileri başka parayla verir. O parayla yazılan hissede kur bire bir sadeleşir."""
    if ccy == "TRY":
        return h
    k = [env.rate(ccy, d) for d in h.days]
    f = [b / a if a and b else 1.0 for a, b in zip(k, k[1:])]
    return h._replace(r={s: [(1 + x) / y - 1 for x, y in zip(r, f)] for s, r in h.r.items()})


def pencere(syms: Sequence[str], ccy: str) -> int:
    """Getirinin ölçüldüğü pencere, işlem günü (risk.lag). TL dışında ölçülürken hepsi aynı saatte kapanıyorsa bir gün yeter: kur işe karışmaz."""
    xs = [s for s in syms if not s.startswith("NAKIT:")]
    return 1 if ccy != "TRY" and xs and not kiyas.late(*xs) else risk.lag(xs)


def pazar(sec: str = "", e: Optional[ev.Ev] = None) -> str:
    """Risk ölçülerinde piyasa: kıyasın sembolü (beta, en kötü günler)."""
    x = olcut(sec) if sec else None
    x = x or ana(e)
    return risk.BENCH if x.id == "XU100" else "CMD:GRAMALTIN" if x.id == "ALTIN" else x.id

"""Dünya ekranlarının hesapları: dolar bazında getiri, çapraz kur, faiz paritesi, gram altının ayrıştırılması,
vadeli pozisyon ölçüleri, eğri noktası ve haber kümeleme. Geçmişi yalnız depodan okur, kaynağa gitmez."""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time
from bisect import bisect_left, bisect_right
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, errors, req, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..sources import news, world
from . import bars, expr, inst, market, quotes, stats, uzun, vade

OZ = 31.1034768                                      # 1 ons, gram
Seri = Tuple[List[int], List[float]]
Fx = Callable[[int], Optional[float]]
_mem: Dict[tuple, Tuple[int, Seri]] = {}


def gun(a: int, b: int) -> int:
    """a'dan b'ye takvim günü sayısı."""
    return (tr.to_date(b) - tr.to_date(a)).days


# --- seri okuma ----------------------------------------------------------------------------------------------
def closes(sym: str, start: int = 0, weekly: bool = False) -> Seri:
    """Kapanışlar, son kotasyon eklenmiş. weekly: günlüğün öncesine haftalık kayıtlar da gelir (2011'den).
    Hesaplanan sembollerin bacakları da depodan okunur; bars.hist o bacaklar için kaynağa gidebiliyor."""
    k, now = (sym, start, weekly), int(time.time() // 60)
    x = _mem.get(k)
    if x and x[0] == now:
        return x[1]
    r = inst.find(sym)
    if not r:
        return [], []
    src = r["meta"].get("src") or ""
    if src.startswith("="):
        out = formula(src[1:], start, weekly)
    else:
        d, c = bars.closes(r["sym"], start) if r["kind"] == "MAC" else _plain(r, start, weekly)
        q = quotes.get(r["sym"]) if d and r["kind"] != "MAC" else None
        if q and q["px"] and q["d"] and q["d"] >= d[-1]:
            d, c = (d[:-1], c[:-1]) if q["d"] == d[-1] else (d, c)
            d, c = d + [q["d"]], c + [q["px"]]
        out = (d, c)
    if len(_mem) > 800:
        _mem.clear()
    _mem[k] = (now, out)
    return out


def _plain(r: dict, start: int, weekly: bool) -> Seri:
    h = bars.raw(r["sym"], start)
    d, c = h["d"], h["c"]
    if weekly:
        old = [(uzun.friday(a), b) for a, b in mdb.tuples("SELECT d,c FROM wbars WHERE inst=? AND d<? AND c IS NOT NULL ORDER BY d", r["id"], d[0] if d else 99999999)]
        old = [x for x in old if x[0] >= start and (not d or x[0] < d[0])]
        d, c = [x[0] for x in old] + d, [x[1] for x in old] + c
    return d, c


def formula(text: str, start: int = 0, weekly: bool = False) -> Seri:
    """İfadenin serisi. Takvim, varsa borsadaki sembolün, yoksa ilk sembolündür; diğerleri en çok 12 gün geriden taşınır."""
    t = expr.parse(text)
    names = expr.symbols(t)
    got = {n: closes(n, max(0, start - 200), weekly) for n in names}
    base = next((n for n in names if (inst.find(n) or {}).get("kind") in ("EQ", "ETF", "IDX")), names[0])
    fs = {n: bars.asof(*got[n]) for n in names}
    out = [(d, expr.value(t, lambda n: fs[n](d))) for d in got[base][0] if d >= start]
    return [d for d, v in out if v is not None], [v for _, v in out if v is not None]


# --- dolar bazı ----------------------------------------------------------------------------------------------
def usd_pair(ccy: str) -> Tuple[str, int]:
    """Paranın dolar kuru: (sembol, üs). Üs −1 ise kur "1 dolar kaç birim" biçimindedir. Katalogda yoksa ('', 0)."""
    if inst.get(f"FX:{ccy}USD"):
        return f"FX:{ccy}USD", 1
    if inst.get(f"FX:USD{ccy}"):
        return f"FX:USD{ccy}", -1
    return "", 0


def usd(ccy: str, start: int = 0, weekly: bool = False) -> Optional[Fx]:
    """Gün → 1 birim paranın dolar değeri. Kur yoksa None."""
    if ccy == "USD":
        return lambda d: 1.0
    if ccy == "USc":
        return lambda d: 0.01
    s, k = usd_pair(ccy)
    d, c = closes(s, start, weekly) if s else ([], [])
    if not d:
        return None
    f = bars.asof(d, c)

    def g(x: int) -> Optional[float]:
        v = f(x)
        return v ** k if v else None
    return g


def cross(a: str, b: str, start: int = 0, weekly: bool = False) -> Seri:
    """1 birim a kaç b eder; iki paranın dolar kurundan."""
    if a == b:
        return [], []
    s = [usd_pair(x)[0] for x in (a, b) if x != "USD"]
    fa, fb = usd(a, start, weekly), usd(b, start, weekly)
    if not fa or not fb or not all(s):
        return [], []
    days = closes(s[0], start, weekly)[0]
    out = [(d, fa(d), fb(d)) for d in days]
    out = [(d, x / y) for d, x, y in out if x and y]
    return [d for d, _ in out], [v for _, v in out]


def periods(d: Sequence[int], c: Sequence[float], fx: Optional[Fx] = None, diff: bool = False) -> Dict[str, Optional[float]]:
    """Dönem getirileri (%): d1 w1 m1 m3 m6 ytd y1 y3 y5. fx verilirse iki uç da kendi gününün kuruyla çevrilir.
    diff: faizde puan farkı."""
    out: Dict[str, Optional[float]] = {}
    if len(d) < 2:
        return out

    def at(i):
        k = fx(d[i]) if fx else 1.0
        return None if c[i] is None or k is None else c[i] * k
    end = at(-1)
    ix = {"d1": len(d) - 2}
    for k, s in market.period_starts(d[-1]).items():
        i = bisect_right(d, s) - 1
        if i >= 0 and gun(d[i], s) < 15:
            ix[k] = i
    for k, i in ix.items():
        a = at(i)
        if a and end is not None:
            out[k] = end - a if diff else (end / a - 1) * 100
    return out


def daily(q: dict, fx: Fx, d: Sequence[int], c: Sequence[float]) -> Optional[float]:
    """Kotasyonun günlük değişimi başka parayla, %: son fiyat kendi gününün, önceki kapanış kendi seansının kuruyla çevrilir; kapalı borsaya sonraki günün kur değişimi eklenmez.
    d, c: sembolün kapanışları. Önceki seansın mumu daha gelmemişse o seans bir önceki iş günüdür."""
    if not q["px"] or not q["prev"] or not q["d"]:
        return None
    i, s = bisect_left(d, q["d"]) - 1, vade.step(q["d"], -1)
    s = d[i] if i >= 0 and (d[i] >= s or c[i] and abs(c[i] / q["prev"] - 1) < 1e-4) else s
    a, b = fx(s), fx(q["d"])
    return (q["px"] * b / (q["prev"] * a) - 1) * 100 if a and b else None


def base_day(d: Sequence[int], key: str) -> Optional[int]:
    """Dönem getirisinin ölçüldüğü ilk gün."""
    if key == "d1":
        return d[-2] if len(d) > 1 else None
    s = market.period_starts(d[-1]).get(key) if d else None
    i = bisect_right(d, s) - 1 if s else -1
    return d[i] if i >= 0 else None


def rank(v: Dict[str, Optional[float]], k: str) -> Tuple[Optional[int], int]:
    """k'nin büyükten küçüğe sırası ve kaç değer arasından olduğu."""
    x, pool = v.get(k), [y for y in v.values() if y is not None]
    return (None if x is None else 1 + sum(1 for y in pool if y > x)), len(pool)


def pct_of(d: Sequence[int], v: Sequence[float], years: int) -> Tuple[Optional[float], int]:
    """Son değerin geçmişteki yüzdeliği ve pencerenin başladığı gün. Pencere veriden uzunsa eldeki kadarı kullanılır."""
    if len(d) < 20:
        return None, 0
    i = bisect_right(d, d[-1] - years * 10000) - 1
    i = max(0, i)
    return stats.rank_pct(v[-1], [x for x in v[i:] if x is not None]), d[i]


def weekly_only(d: Sequence[int], v: Sequence[float]) -> Seri:
    """Her haftanın son kaydı. Günlük ve haftalık kayıtlar karışınca yüzdelik ve korelasyon buradan hesaplanır."""
    out: List[Tuple[int, float]] = []
    last = None
    for a, b in zip(d, v):
        w = bars.bucket(a, "W")
        if w == last:
            out[-1] = (a, b)
        else:
            out.append((a, b))
        last = w
    return [a for a, _ in out], [b for _, b in out]


def corr_pair(a: Seri, b: Seri, n: int = 0) -> Tuple[Optional[float], int]:
    """İki serinin ortak günlerdeki getirilerinin korelasyonu. n: son kaç ortak gün."""
    m = dict(zip(*b))
    ks = [(x, m[d]) for d, x in zip(*a) if m.get(d) and x]
    ks = ks[-(n + 1):] if n else ks
    if len(ks) < 20:
        return None, len(ks)
    return stats.corr(stats.rets([x for x, _ in ks], True), stats.rets([y for _, y in ks], True)), len(ks) - 1


def rolling_corr(a: Seri, b: Seri, n: int) -> Seri:
    """Ortak günlerdeki günlük getirilerin n günlük yuvarlanan korelasyonu."""
    m = dict(zip(*b))
    ks = [(d, x, m[d]) for d, x in zip(*a) if m.get(d) and x]
    if len(ks) < n + 2:
        return [], []
    ra = [math.log(q[1] / p[1]) for p, q in zip(ks, ks[1:])]
    rb = [math.log(q[2] / p[2]) for p, q in zip(ks, ks[1:])]
    days = [q[0] for q in ks[1:]]
    sa = sb = saa = sbb = sab = 0.0
    out = []
    for i, (x, y) in enumerate(zip(ra, rb)):
        sa += x; sb += y; saa += x * x; sbb += y * y; sab += x * y
        if i >= n:
            p, q = ra[i - n], rb[i - n]
            sa -= p; sb -= q; saa -= p * p; sbb -= q * q; sab -= p * q
        if i >= n - 1:
            va, vb = saa - sa * sa / n, sbb - sb * sb / n
            if va > 1e-14 and vb > 1e-14:
                out.append((days[i], max(-1.0, min(1.0, (sab - sa * sb / n) / math.sqrt(va * vb)))))
    return [d for d, _ in out], [v for _, v in out]


# --- faiz ve vadeli kur --------------------------------------------------------------------------------------
def accrue(d: Sequence[int], v: Sequence[float], start: int, end: int, basis: int = 365) -> Optional[float]:
    """Gecelik faizin her gün yeniden yatırılmasıyla start–end arasında biriken çarpan.
    Bir günün faizi, sonraki yayım gününe kadar (hafta sonu dahil) basit işler."""
    i = bisect_right(d, start) - 1
    if i < 0 or end < start:
        return None
    k, t = 1.0, start
    while t < end:
        n = d[i + 1] if i + 1 < len(d) and d[i + 1] < end else end
        k *= 1 + v[i] / 100 * gun(t, n) / basis
        t, i = n, min(i + 1, len(d) - 1)
    return k


def accrual(d: Sequence[int], v: Sequence[float], basis: int = 365) -> Fx:
    """Gün → gecelik faizin serinin başından o güne kadar biriken çarpanı; accrue ile aynı kural, çok gün için."""
    k, out = 1.0, [1.0]
    for i in range(1, len(d)):
        k *= 1 + v[i - 1] / 100 * gun(d[i - 1], d[i]) / basis
        out.append(k)

    def f(x: int) -> Optional[float]:
        i = bisect_right(d, x) - 1
        return None if i < 0 else out[i] * (1 + v[i] / 100 * gun(d[i], x) / basis)
    return f


def despike(v: Sequence[Optional[float]], k: float = 6.0) -> List[Optional[float]]:
    """Tek noktalık sıçramaları ayıklar: iki komşusundan da aynı yönde, serinin olağan adımının k katından uzak kalan nokta komşularının ortası olur.
    Kalıcı değişime dokunmaz; ertesi gün geri dönmeyen hareket gerçek sayılır."""
    v = list(v)
    st = stats.median([abs(b - a) for a, b in zip(v, v[1:]) if a is not None and b is not None and a != b])
    if not st:
        return v
    out = list(v)
    for i in range(1, len(v) - 1):
        a, x, b = v[i - 1], v[i], v[i + 1]
        if None in (a, x, b):
            continue
        p, q = x - a, x - b
        if p * q > 0 and min(abs(p), abs(q)) > k * st and abs(a - b) < min(abs(p), abs(q)) / 2:
            out[i] = (a + b) / 2
    return out


def smooth(v: Sequence[float], n: int = 5) -> List[float]:
    """Son n değerin medyanı: tek günlük sıçramayı siler."""
    return [stats.median(v[max(0, i - n + 1):i + 1]) for i in range(len(v))]


def overnight(r: float, basis: int = 365) -> float:
    """Gecelik basit faizin yıllık bileşik karşılığı (%)."""
    return ((1 + r / 100 / basis) ** 365 - 1) * 100


def forward(spot: float, y_tl: float, y_usd: float, days: int) -> float:
    """Faiz paritesine göre teorik vadeli kur; faizler yıllık bileşik %."""
    return spot * ((1 + y_tl / 100) / (1 + y_usd / 100)) ** (days / 365)


def implied_rate(spot: float, fwd: float, y_usd: float, days: int) -> Optional[float]:
    """Vadeli kurun ima ettiği TL faizi, yıllık bileşik %."""
    if days <= 0 or not spot or not fwd:
        return None
    return ((fwd / spot) ** (365 / days) * (1 + y_usd / 100) - 1) * 100


# --- altın -----------------------------------------------------------------------------------------------------
def gold_split(oz0: float, fx0: float, oz1: float, fx1: float) -> Dict[str, Optional[float]]:
    """Gram altının değişimini ons ve kur payına ayırır. İkisi aynı anda değiştiği için küçük bir ortak etki kalır:
    (1+ons)(1+kur) − 1 = ons + kur + ons·kur"""
    g0, g1, a, b = oz0 * fx0 / OZ, oz1 * fx1 / OZ, oz1 / oz0 - 1, fx1 / fx0 - 1
    out = {"g0": g0, "g1": g1, "gram": (g1 / g0 - 1) * 100, "oz": a * 100, "fx": b * 100, "both": a * b * 100, "tl": g1 - g0, "tl_oz": g0 * a, "tl_fx": g0 * b, "tl_both": g0 * a * b, "share": None}
    if a * b > 0:                                    # ikisi aynı yöndeyse kurun payı anlamlıdır
        out["share"] = 100 * math.log(1 + b) / math.log(g1 / g0)
    return out


# --- CFTC pozisyonları -------------------------------------------------------------------------------------------
COT_KEYS = ("d", "oi", "nc_long", "nc_short", "c_long", "c_short", "nr_long", "nr_short")


def cot_all() -> Dict[str, dict]:
    """CFTC raporları, bütün ürünler sütun dizileri olarak. Depoda geçmiş varsa yalnız son iki ay istenir ve üstüne eklenir."""
    old = (cache.read("cot:all") or [{}])[0] or {}
    full = not all(len((old.get(k) or {}).get("d") or ()) > 200 for k in world.COT)
    new = world.cot_all(20181201 if full else tr.ymd(cal.date() - dt.timedelta(days=60)))
    out = {}
    for k in world.COT:
        v = old.get(k)
        x = dict(zip(v["d"], zip(*[v[c] for c in COT_KEYS]))) if v else {}
        x.update({r["d"]: tuple(int(r[c]) for c in COT_KEYS) for r in new.get(k) or ()})
        if x:
            out[k] = {c: [x[d][i] for d in sorted(x)] for i, c in enumerate(COT_KEYS)}
    return out


def cot_stats(rows: Sequence[dict], years: int = 3) -> Optional[dict]:
    """Ticari olmayan (spekülatif) net pozisyonun özeti. rows eskiden yeniye.
    Haftalık değişim en az 6 gün önceki son rapora göredir: CFTC Aralık 2026'da haftada iki rapora (pazartesi ve çarşamba) geçti, çarşambadan pazartesiye yalnız üç iş günü vardır.
    Yüzdelik ve aralık, haftada bir kayıtla hesaplanır; yoksa yeni sık raporlar geçmişe ağır basar."""
    rs = [r for r in rows if r.get("nc_long") is not None and r.get("nc_short") is not None]
    if len(rs) < 10:
        return None
    net = [r["nc_long"] - r["nc_short"] for r in rs]
    d = [r["d"] for r in rs]
    j = next((i for i in range(len(d) - 2, -1, -1) if gun(d[i], d[-1]) >= 6), None)
    wd, wv = weekly_only(d, net)
    pool = [v for a, v in zip(wd, wv) if a >= d[-1] - years * 10000]
    lo, hi = min(pool), max(pool)
    x = rs[-1]
    c = [(r["c_long"] or 0) - (r["c_short"] or 0) for r in rs]
    out = {"d": d[-1], "net": net[-1], "long": x["nc_long"], "short": x["nc_short"], "oi": x["oi"], "oi_pct": 100 * net[-1] / x["oi"] if x["oi"] else None, "chg": net[-1] - net[j] if j is not None else None,
           "chg_oi": 100 * (net[-1] - net[j]) / x["oi"] if j is not None and x["oi"] else None, "prev_d": d[j] if j is not None else None, "pct": stats.rank_pct(net[-1], pool), "rng": 100 * (net[-1] - lo) / (hi - lo) if hi > lo else None, "lo": lo, "hi": hi,
           "lo_d": next(a for a, v in zip(wd, wv) if a >= d[-1] - years * 10000 and v == lo), "hi_d": next(a for a, v in zip(wd, wv) if a >= d[-1] - years * 10000 and v == hi), "com": c[-1],
           "small": (x.get("nr_long") or 0) - (x.get("nr_short") or 0), "n": len(pool), "wd": wd, "wv": wv}
    m4 = next((i for i in range(len(d) - 2, -1, -1) if gun(d[i], d[-1]) >= 27), None)
    out["chg4"] = net[-1] - net[m4] if m4 is not None else None
    return out


def step_corr(wd: Sequence[int], wv: Sequence[float], d: Sequence[int], c: Sequence[float], inv: bool = False) -> Tuple[Optional[float], int]:
    """Net pozisyonun haftalık değişimi ile aynı aralıktaki fiyat değişiminin korelasyonu. Rapor günü salıdır; fiyatın yalnız
    cuma kapanışı bilinen eski haftalar aralıklar örtüşmediği için girmez."""
    f = bars.asof(list(d), list(c), 3)
    a, b = [], []
    for (d0, n0), (d1, n1) in zip(zip(wd, wv), zip(wd[1:], wv[1:])):
        p0, p1 = f(d0), f(d1)
        if p0 and p1 and p0 > 0 and p1 > 0:
            a.append(n1 - n0)
            b.append(math.log(p1 / p0) * (-1 if inv else 1))
    return (stats.corr(a, b), len(a)) if len(a) >= 20 else (None, len(a))


def point(ps: Sequence[Tuple[float, float]], t: float, tol: float = 0.35) -> Optional[float]:
    """Eğride t yıl vadenin getirisi. Vade eğrinin uçlarından göreli olarak tol'dan uzaksa None."""
    if not ps:
        return None
    lo, hi = min(p[0] for p in ps), max(p[0] for p in ps)
    if t < lo * (1 - tol) or t > hi * (1 + tol):
        return None
    return stats.curve(ps)(t)


def after_extreme(wd: Sequence[int], wv: Sequence[float], price, years: int = 3, edge: float = 5, horizons: Sequence[int] = (28, 91), rest: int = 8, diff: bool = False) -> Dict[str, dict]:
    """Net pozisyon o günkü geçmişin en uçlarına geldikten sonra fiyat ne yaptı? Yüzdelik yalnız o tarihe kadar bilinen haftalarla hesaplanır.
    Art arda gelen uç haftalar tek olay sayılır: yeni olay için son uç haftanın üstünden en az rest hafta geçmelidir.
    price(gün) fiyat verir; diff: faizde baz puan farkı. Dönen: {"hi"|"lo": {"n", "ev": [(gün, {ufuk: % değişim})], ufuk: medyan}}"""
    out: Dict[str, dict] = {"hi": {"ev": []}, "lo": {"ev": []}}
    last = {"hi": -99, "lo": -99}
    j = 0
    for i in range(len(wd)):
        if wd[i] < wd[0] + years * 10000:
            continue
        while wd[j] < wd[i] - years * 10000:
            j += 1
        p = stats.rank_pct(wv[i], wv[j:i + 1])
        k = "hi" if p >= 100 - edge else "lo" if p <= edge else ""
        if not k:
            continue
        if i - last[k] >= rest:
            p0 = price(wd[i])
            r = {}
            for h in horizons:
                t = tr.ymd(tr.to_date(wd[i]) + dt.timedelta(days=h))
                p1 = price(t) if t <= wd[-1] else None
                r[h] = ((p1 - p0) * 100 if diff else (p1 / p0 - 1) * 100) if p0 and p1 else None
            out[k]["ev"].append((wd[i], r))
        last[k] = i
    for x in out.values():
        x["n"] = len(x["ev"])
        for h in horizons:
            v = [r[h] for _, r in x["ev"] if r[h] is not None]
            x[h] = stats.median(v) if v else None
    return out


# --- haber kümeleme ----------------------------------------------------------------------------------------------
_STOP = set("""ve ile bir bu da de ki mi icin gore sonra once olarak olan oldu olacak kadar daha cok en son yeni ilk iki uc her hem ya veya ama gibi uzerinde altinda karsi
 neden nasil nedir kac hangi ne kim var yok dedi acikladi aciklandi belli geldi son dakika haberi haberleri haber canli bugun dun yarin guncel iste
 the a an of to in on for and with as at by from is are was were be been has have had will would could should may might its it this that these those after before over under
 into out up down new says say said amid than more most how why what who when where which not no but or if about against between during his her their our your you we they he she
 live update updates news report reports latest today week year years analysis opinion video""".split())
_TOK = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?")
_KISALT = re.compile(r"\b(?:A\.?I|U\.?S|U\.?K|E\.?U|AB|YZ)\b")          # iki harfli ama ayırt edici
_ULUS = {"chines": "china", "britis": "uk", "britai": "uk", "americ": "us", "japane": "japan", "irania": "iran", "dutch": "nether", "cinli": "cin", "abd'li": "abd"}          # ülke ile sıfatı aynı sözcük sayılır


def words(title: str) -> frozenset:
    """Başlığın ayırt edici sözcükleri: aksansız, ekler etkilemesin diye ilk 6 harf."""
    t = tr.fold(title.replace("’", "'").replace("‘", "'"))
    t = re.sub(r"'[a-z]{1,5}\b", " ", t)              # Türkiye'nin → turkiye
    return frozenset([_ULUS.get(x[:6], x[:6]) for x in _TOK.findall(t) if x not in _STOP and (len(x) > 2 or x.isdigit() and len(x) > 1)] + [x.replace(".", "").lower() for x in _KISALT.findall(title)])


_UP = re.compile(r"\b(yuksel|artti|artis|artir|rall|rise|rose|jump|gain|surge|soar|climb)")
_DN = re.compile(r"\b(dusus|dustu|geril|azal|kayip|fall|fell|drop|slump|slide|sink|tumbl|plung)")


def _yon(title: str) -> int:
    t = tr.fold(title)
    return bool(_UP.search(t)) - bool(_DN.search(t))


def cluster(xs: Sequence[dict], hours: float = 48, limit: float = 0.4, near: float = 20, ortak: Optional[Sequence[frozenset]] = None) -> List[List[int]]:
    """Aynı olayı anlatan başlıkları birleştirir: xs sıraları, her küme yeniden eskiye.
    Ölçü, az geçen sözcüklere daha çok ağırlık veren kosinüs benzerliği. Yeni haber, kümenin en az yarısına benzemelidir;
    yoksa ortak bir sözcük üzerinden ilgisiz haberler zincirlenir. Küme hours saatten uzun sürmez ve near saatten uzun ara vermez:
    "Borsa günü yükselişle tamamladı" her gün yeni bir haberdir. Yükseliş haberi düşüş haberiyle birleşmez.
    ortak: başlıkta geçen şirketler. Aynı şirketi anlatan başlıklar daha az sözcük ortaklığıyla birleşir, başka şirketleri anlatanlar birleşmez."""
    ws = [words(x["title"]) for x in xs]
    yon = [_yon(x["title"]) for x in xs]
    n = len(ws)
    df: Dict[str, int] = {}
    for w in ws:
        for t in w:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1 + n / k) for t, k in df.items()}
    norm = [math.sqrt(math.fsum(idf[t] ** 2 for t in w)) for w in ws]
    groups: List[List[int]] = []
    index: Dict[str, set] = {}

    def sim(i: int, j: int) -> float:
        both = ws[i] & ws[j]
        a, b = (ortak[i], ortak[j]) if ortak else (frozenset(), frozenset())
        if len(both) < 2 or yon[i] * yon[j] < 0 or a and b and not a & b:
            return 0.0
        if a & b:
            return math.fsum(idf[t] ** 2 for t in both) / (norm[i] * norm[j]) * 1.5 if len(both) > 2 or a == b else 0.0
        return math.fsum(idf[t] ** 2 for t in both) / (norm[i] * norm[j]) if len(both) >= min(3, len(ws[i]), len(ws[j])) else 0.0
    for i in sorted(range(n), key=lambda k: -(xs[k]["ts"] or 0)):
        if not norm[i]:
            groups.append([i])
            continue
        cand: Dict[int, int] = {}
        for t in ws[i]:
            for g in index.get(t, ()):
                cand[g] = cand.get(g, 0) + 1
        best, bg = 0.0, None
        for g, k in cand.items():
            ts = xs[i]["ts"] or 0
            if k < 2 or (xs[groups[g][0]]["ts"] or 0) - ts > hours * 3600 or (xs[groups[g][-1]]["ts"] or 0) - ts > near * 3600:
                continue
            ss = [sim(i, j) for j in groups[g][:12]]
            top, half = max(ss), stats.median(ss)
            if top >= limit and half >= limit * 0.6 and top > best:
                best, bg = top, g
        if bg is None:
            groups.append([i])
            bg = len(groups) - 1
        else:
            groups[bg].append(i)
        for t in ws[i]:
            index.setdefault(t, set()).add(bg)
    return groups


def headline(titles: Sequence[str]) -> int:
    """Kümeyi en iyi anlatan başlığın sırası: sözcükleri ötekilerle en çok örtüşen."""
    ws = [words(t) for t in titles]

    def score(i: int) -> float:
        return math.fsum(len(ws[i] & w) / max(1, len(ws[i] | w)) for j, w in enumerate(ws) if j != i)
    return max(range(len(titles)), key=lambda i: (round(score(i), 6), -i))


# --- haber havuzu ----------------------------------------------------------------------------------------------
NEWS_DAYS = 10
_pool: dict = {"lock": threading.Lock(), "v": None}


def merge_news(old: Dict[str, dict], new: Sequence[dict], now: float, days: int = NEWS_DAYS) -> bool:
    """Yeni haberleri adrese göre ekler, süresi geçenleri siler. Eklenen ya da silinen olduysa True.
    Saati ileride olan haber şimdiye çekilir; tarihsiz haber alınmaz."""
    lim, ch = now - days * 86400, False
    for x in new:
        if x["ts"] and x["ts"] >= lim and x["url"] not in old:
            old[x["url"]] = {"ts": min(x["ts"], now), "title": x["title"], "url": x["url"], "src": x["src"], "name": x["name"], "lang": x["lang"]}
            ch = True
    for u in [u for u, x in old.items() if x["ts"] < lim]:
        del old[u]
        ch = True
    return ch


def news_pool(wait: float = 5) -> Tuple[List[dict], Dict[str, dict]]:
    """Açık akışların son hali, son günlerde görülenlerle birleşik: (haberler yeniden eskiye, {akış: {"n", "ts", "at", "err"}}).
    Akışlar yalnız son 5–20 saati verir; biriktirilmezse dünkü haber bugün bulunmaz. Her haber bir kez etiketlenir (haber.etiketle) ve iki yıllık arşive de yazılır."""
    from . import haber
    def one(k):
        try:
            v, m = cache.get("news:" + k, 420, lambda: news.feed(k), src="Haber akışları", max_age=3 * 86400, wait=wait)
            return v, m.get("fetched") or 0, m.get("note") or ""
        except errors.Off:                                        # ayarlardan kapalı site: yanıt vermeyen kaynak sayılmaz
            return [], 0, ""
        except FetchError as e:
            return [], 0, e.message()
    now, info = time.time(), {}
    acik = news.acik()
    got = dict(zip(acik, req.each(one, acik, 24)))
    with _pool["lock"]:
        if _pool["v"] is None:
            _pool["v"] = {x["url"]: x for x in (cache.read("news:arsiv") or [[]])[0] if x["src"] in news.FEEDS}
        v = _pool["v"]
        yeni = merge_news(v, [x for r in got.values() for x in r[0]], now)
        if haber.etiketle(v.values()) or yeni:
            cache.write("news:arsiv", list(v.values()))
            haber.sakla(v.values())
        xs = sorted((x for x in v.values() if x["src"] in got), key=lambda x: -x["ts"])
    for k, (r, at, err) in got.items():
        info[k] = {"n": len(r), "ts": max((x["ts"] or 0 for x in r), default=0), "at": at, "err": err}
    return xs, info

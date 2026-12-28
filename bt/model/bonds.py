"""Tahvil hesapları: TL devlet tahvillerinin türü, kuponu ve verim eğrisi; Hazine Eurobond'ları ve ülke primi.

Kaynaklar kupon oranını yazmaz. Fiyat ile getiri birlikte verildiği için kupon ikisinden geri çözülür; yöntemler
bültenin bütün günlerinde sınandı (tests/test_tahvil.py). Çözüm tutmuyorsa kupon boş kalır.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError
from . import inst, stats

# --- TL devlet tahvili ---------------------------------------------------------------------------------------
PER = 182                                   # kupon dönemi, gün
GOV = re.compile(r"^TR([TBD])(\d\d)(\d\d)(\d\d)([TF])")
TYPES = {"SABIT": "Sabit kuponlu", "KUPONSUZ": "Kuponsuz", "TUFE": "TÜFE'ye endeksli", "DEGISKEN": "Değişken faizli", "ALTIN": "Altına dayalı", "DOVIZ": "Döviz cinsi", "": "Ayırt edilemedi"}


def parse(isin: str) -> Optional[dict]:
    """Hazine ISIN'i vadeyi taşır: TRT160431T35 → tahvil, 16 Nisan 2031, TL. B bono, D kira sertifikası; F döviz cinsi. Özel sektörde None."""
    m = GOV.match(isin or "")
    if not m:
        return None
    try:
        mat = tr.ymd(dt.date(2000 + int(m.group(4)), int(m.group(3)), int(m.group(2))))
    except ValueError:
        return None
    return {"isin": isin, "maturity": mat, "bill": m.group(1) == "B", "sukuk": m.group(1) == "D", "fx": m.group(5) == "F"}


def _periods(n: int) -> Tuple[int, float]:
    """(kalan kupon sayısı, içinde bulunulan dönemin geçen kısmı); n valörden itfaya gün."""
    k = (n - 1) // PER + 1
    return k, 1 - (n - (k - 1) * PER) / PER


def tl_price(y: float, c: float, n: int) -> Tuple[float, float]:
    """(temiz fiyat, işlemiş kupon). y basit %, c yıllık kupon %. Bültenin yöntemi: kuponlar itfadan geriye 182 günde bir;
    getiri yarı yıllık bileşik; son kupon döneminde ve kuponsuzda gün/365 basit iskonto."""
    if c <= 0:
        return 100 / (1 + y / 100 * n / 365), 0.0
    k, w = _periods(n)
    h = c / 2
    if k == 1:
        p = (100 + h) / (1 + y / 100 * n / 365)
    else:
        q = 1 + y / 200
        p = math.fsum(h * q ** (w - i) for i in range(1, k + 1)) + 100 * q ** (w - k)
    return p - h * w, h * w


def compound(y: float, n: int = 0, zero: bool = False) -> float:
    """Basit getirinin yıllık bileşiği. Son kupon döneminde ve kuponsuzda gün sayısıyla, ötekinde yarı yıllık."""
    if n and (zero or n <= PER):
        return ((1 + y / 100 * n / 365) ** (365 / n) - 1) * 100
    return ((1 + y / 200) ** 2 - 1) * 100


def simple(c: float, n: int, zero: bool = False) -> float:
    """compound'un tersi: yıllık bileşikten basit getiri."""
    if n and (zero or n <= PER):
        return ((1 + c / 100) ** (n / 365) - 1) * 36500 / n
    return (math.sqrt(1 + c / 100) - 1) * 200


def tl_coupon(px: float, y: float, n: int) -> float:
    """Temiz fiyat ve getiriden yıllık kupon, %. Fiyat kuponda doğrusaldır."""
    if abs(100 / (1 + y / 100 * n / 365) - px) < 0.02:
        return 0.0
    a, b = tl_price(y, 1e-9, n)[0], tl_price(y, 10.0, n)[0]
    return (px - a) / (b - a) * 10


def tl_yield(px: float, c: float, n: int) -> Optional[float]:
    if c <= 0:
        return (100 / px - 1) * 36500 / n if px and px > 0 else None
    return stats._bisect(lambda y: tl_price(y, c, n)[0] - px, -90.0, 1000.0)


def tl_bond(settle: dt.date, maturity: dt.date, coupon: float, y: Optional[float] = None, clean: Optional[float] = None) -> Optional[dict]:
    """stats.bond ile aynı sözlük, TL devlet tahvili yöntemiyle."""
    n = (maturity - settle).days
    if n <= 0:
        return None
    if y is None:
        y = tl_yield(clean, coupon, n) if clean else None
        if y is None:
            return None
    p, acc = tl_price(y, coupon, n)
    k, w = _periods(n)
    ds = [maturity - dt.timedelta(days=PER * i) for i in range(k)][::-1] if coupon > 0 else [maturity]
    cf = [coupon / 2] * len(ds)
    cf[-1] += 100
    full = p + acc
    e = 0.01                                # türevler sayısal: son dönemde basit iskonto kullanıldığı için tek kapalı formül yok
    up, dn = sum(tl_price(y + e, coupon, n)), sum(tl_price(y - e, coupon, n))
    mod = (dn - up) / (2 * e / 100) / full
    short = coupon <= 0 or n <= PER
    df = (lambda t: 1 / (1 + y / 100 * t / 365)) if short else (lambda t: (1 + y / 200) ** (-t / PER))
    ts = [(d - settle).days for d in ds]
    return {"ytm": y, "ytm_eff": compound(y, n, coupon <= 0), "clean": p, "dirty": full, "accrued": acc, "mac": math.fsum(a * df(t) * t / 365 for a, t in zip(cf, ts)) / full, "mod": mod, "dv01": mod * full / 10000,
            "convexity": (up + dn - 2 * full) / (e / 100) ** 2 / full, "flows": list(zip(ds, cf)), "prev": ds[0] - dt.timedelta(days=PER) if coupon > 0 else settle, "df": df}


def _round2(c: float) -> float:
    """İhraçlarda yarı yıllık kupon iki ondalıkla açıklanır."""
    return round(c / 2, 2) * 2


_book: dict = {"k": None, "v": {}}


def stamp() -> tuple:
    """Bülten arşivinin sürümü: yeni gün gelince de, eski bir gün yeniden okununca da değişir."""
    return tuple(mdb.tuples("SELECT COALESCE(MAX(d),0),COUNT(*),(SELECT MAX(fetched) FROM files WHERE src='ttb') FROM ttb")[0])


def book() -> Dict[str, dict]:
    """Bültende kesin alım satımı görünen devlet tahvilleri: {isin: {typ, coupon, cn (kuponun çözüldüğü gün sayısı), maturity, sukuk, fx, rows}}.
    rows: gün başına (d, vadeye gün, fiyat, basit getiri, bileşik getiri, hacim, işlem). Aynı günde birden çok valör varsa fiyat hacmi büyük olandan, hacim toplamdan."""
    k = stamp()
    if _book["k"] == k:
        return _book["v"]
    day: Dict[str, Dict[int, list]] = defaultdict(lambda: defaultdict(list))
    meta: Dict[str, dict] = {}
    linked = set(mdb.col("SELECT DISTINCT isin FROM ttb WHERE ratio IS NOT NULL AND ABS(ratio-1)>0.0005"))      # enflasyon katsayısı taşıyan kâğıt
    for d, isin, ccy, n, px, y, cy, val, tr_ in mdb.tuples("SELECT d,isin,ccy,dtm,px,yld,cyld,val,trades FROM ttb WHERE market='OPSN' AND substr(isin,1,3) IN ('TRT','TRB','TRD')"):
        if isin not in meta:
            meta[isin] = parse(isin)
        if meta[isin]:
            meta[isin]["ccy"] = ccy or "TRY"
            day[isin][d].append((n, px, y, cy, val or 0.0, tr_ or 0))
    level: Dict[int, List[float]] = defaultdict(list)
    out = {}
    for isin, ds in day.items():
        rows = []
        for d in sorted(ds):
            g = ds[d]
            b = max(g, key=lambda x: (x[1] is not None, x[4]))
            rows.append((d, int(b[0] or 0), b[1], b[2], b[3], sum(x[4] for x in g), sum(x[5] for x in g)))
            if b[2] and not meta[isin]["fx"]:
                level[d].append(b[2])
        out[isin] = dict(meta[isin], rows=rows)
    lev = {d: stats.median(v) for d, v in level.items()}
    for x in out.values():
        ys = [(r[3], lev[r[0]]) for r in x["rows"] if r[3] is not None and r[0] in lev]
        cs = [tl_coupon(r[2], r[3], r[1]) for r in x["rows"] if r[2] and r[3] is not None and r[1] > 5]
        c = stats.median(cs)
        ok = c is not None and (len(cs) < 3 or stats.median([abs(q - c) for q in cs]) < 0.03)
        x["coupon"], x["cn"] = (max(0.0, _round2(c)) if ok else None), len(cs)
        pxs = [r[2] for r in x["rows"] if r[2]]
        if x["fx"]:
            t = "DOVIZ"
        elif x["isin"] in linked:
            t = "TUFE"
        elif pxs and stats.median(pxs) > 1000:
            t = "ALTIN"
        elif ys:                            # reel getiri, aynı günün nominal düzeyinin yarısından çok aşağıdadır
            t = "TUFE" if stats.median([a / b for a, b in ys]) < 0.5 else "KUPONSUZ" if x["coupon"] == 0 else "SABIT"
        elif x["bill"]:
            t = "KUPONSUZ"
        elif pxs:                           # fiyatı var, bülten getiri hesaplamıyor: sonraki kuponları belli değil
            t = "DEGISKEN"
        else:
            t = ""
        x["typ"] = t
    _book.update(k=k, v=out)
    return out


def days() -> List[int]:
    return mdb.col("SELECT DISTINCT d FROM ttb ORDER BY d")


def day_before(d: int, n: int) -> Optional[int]:
    """d'den en az n takvim günü önceki en yakın bülten günü."""
    t = tr.ymd(tr.to_date(d) - dt.timedelta(days=n))
    return mdb.val("SELECT MAX(d) FROM ttb WHERE d<=?", t)


# --- verim eğrisi --------------------------------------------------------------------------------------------
class Fit:
    """Sıfır kuponlu sürekli faiz: z(t) = b0 + b1·L1(t) + b2·L2(t) (Nelson–Siegel). t yıl, faizler ondalık."""

    def __init__(self, d: int, b: Sequence[float], tau: float, n: int, err: float, t0: float, t1: float):
        self.d, self.b, self.tau, self.n, self.err, self.t0, self.t1 = d, list(b), tau, n, err, t0, t1

    def z(self, t: float) -> float:
        a, b = _load(t, self.tau)
        return self.b[0] + self.b[1] * a + self.b[2] * b

    def df(self, t: float) -> float:
        return math.exp(-self.z(t) * t)

    def zero(self, t: float) -> float:
        """Sıfır kuponlu yıllık bileşik faiz, %."""
        return (math.exp(self.z(t)) - 1) * 100

    def par(self, t: float) -> float:
        """Bu vadede temiz fiyatı 100 olan, 182 günde bir kuponlu tahvilin yıllık bileşik getirisi, %. Bir dönemden kısa vadede sıfır kuponlu faiz."""
        n = max(1, round(t * 365))
        if n <= PER:
            return self.zero(t)
        k, w = _periods(n)
        s = math.fsum(self.df((n - i * PER) / 365) for i in range(k))
        c = 2 * (1 - self.df(n / 365)) / (s - w) * 100
        y = c                               # dönem ortasında getiri kupona tam eşit değildir: işlemiş kupon basit, iskonto bileşik işler
        for _ in range(4):
            p, q = tl_price(y, c, n)[0], tl_price(y + 0.01, c, n)[0]
            y -= (p - 100) / (q - p) * 0.01
        return compound(y)

    def fwd(self, a: float, b: float) -> float:
        """a. yıldan b. yıla ima edilen yıllık bileşik faiz, %."""
        return ((self.df(a) / self.df(b)) ** (1 / (b - a)) - 1) * 100

    def annuity(self, n: int) -> float:
        """Yılda 1 birim, 182 günde bir ödenen akımın bugünkü değeri; n vadeye gün."""
        k, w = _periods(n)
        return math.fsum(self.df((n - i * PER) / 365) for i in range(k)) / 2 - w / 2


def _load(t: float, tau: float) -> Tuple[float, float]:
    x = max(t, 1e-6) / tau
    a = (1 - math.exp(-x)) / x
    return a, a - math.exp(-x)


def _solve3(a: List[List[float]], y: List[float]) -> Optional[List[float]]:
    m = [r[:] + [v] for r, v in zip(a, y)]
    for i in range(3):
        p = max(range(i, 3), key=lambda r: abs(m[r][i]))
        if abs(m[p][i]) < 1e-18:
            return None
        m[i], m[p] = m[p], m[i]
        for r in range(3):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [u - f * v for u, v in zip(m[r], m[i])]
    return [m[i][3] / m[i][i] for i in range(3)]


def ns_fit(bs: Sequence[Tuple[Sequence[Tuple[float, float]], float, float]], d: int = 0, taus: Sequence[float] = (0.4, 0.8, 1.5, 2.5, 4.0)) -> Optional[Fit]:
    """bs: [(akımlar [(yıl, tutar)], kirli fiyat, ağırlık)]. Fiyat hatası süreye bölünerek getiri hatasına çevrilir; aykırı işlemler ikinci turda hafifletilir."""
    if len(bs) < 5:
        return None
    ts = [f[-1][0] for f, _, _ in bs]
    best = None
    for tau in taus:
        ld = [[(t, a) + _load(t, tau) for t, a in f] for f, _, _ in bs]
        b, w = [0.30, 0.0, 0.0], [q for _, _, q in bs]
        err: List[float] = []
        for it in range(14):
            A, y, err = [[0.0] * 3 for _ in range(3)], [0.0] * 3, []
            for (_, p, _), f, wi in zip(bs, ld, w):
                v = g0 = g1 = g2 = 0.0
                for t, a, l1, l2 in f:
                    q = a * math.exp(-(b[0] + b[1] * l1 + b[2] * l2) * t)
                    v += q
                    g0 -= q * t
                    g1 -= q * t * l1
                    g2 -= q * t * l2
                e = (p - v) / -g0           # getiri cinsinden hata (fiyat yüksekse eğri fazla yüksek)
                err.append(-e)
                j = (1.0, g1 / g0, g2 / g0)
                for r in range(3):
                    y[r] -= wi * j[r] * e
                    for s in range(3):
                        A[r][s] += wi * j[r] * j[s]
            for r in range(3):
                A[r][r] += 1e-6 * sum(w)
            x = _solve3(A, y)
            if x is None:
                break
            b = [u + max(-0.2, min(0.2, v)) for u, v in zip(b, x)]
            if it in (5, 9):
                s = max(0.0005, 1.4826 * (stats.median([abs(q) for q in err]) or 0))
                w = [q * min(1.0, 2 * s / max(abs(r), 1e-9)) ** 2 for (_, _, q), r in zip(bs, err)]
        if not err:
            continue
        sc = math.sqrt(math.fsum(q * r * r for q, r in zip(w, err)) / sum(w))
        if b[0] > 0 and b[0] + b[1] > 0 and (best is None or sc < best[0]):
            best = (sc, b, tau)
    return Fit(d, best[1], best[2], len(bs), best[0] * 1e4, min(ts), max(ts)) if best else None


_fits: Dict[tuple, Optional[Fit]] = {}


def fit(d: int) -> Optional[Fit]:
    """O günün TL verim eğrisi: sabit kuponlu ve kuponsuz Hazine kâğıtları (kira sertifikası hariç), hacimle ağırlıklı."""
    bk = book()
    k = (d, _book["k"])
    if k in _fits:
        return _fits[k]
    prev = [x for x in days() if x <= d][-3:]
    bs = []
    for x in bk.values():
        if x["typ"] not in ("SABIT", "KUPONSUZ") or x["sukuk"] or x["coupon"] is None:
            continue
        r = next((r for r in reversed(x["rows"]) if r[0] in prev and r[2] and r[3] is not None and r[1] >= 14), None)
        if r is None:
            continue
        n, c = r[1], x["coupon"]
        kk = _periods(n)[0] if c > 0 else 1
        fl = [((n - i * PER) / 365, c / 2 + (100 if i == 0 else 0)) for i in range(kk)][::-1]
        bs.append((fl, r[2] + (tl_price(r[3], c, n)[1]), math.sqrt(min(1.0, max(r[5], 1e5) / 5e7)) * (1.0 if r[0] == d else 0.4)))
    f = ns_fit(bs, d)
    if len(_fits) > 400:
        _fits.clear()
    _fits[k] = f
    return f


def rich(x: dict, r: tuple, f: Optional[Fit]) -> Optional[float]:
    """Tahvilin bileşik getirisi ile eğrinin aynı nakit akımına biçtiği getiri arasındaki fark, baz puan. Artı: eğriye göre ucuz."""
    if not f or r[2] is None or r[3] is None or x["coupon"] is None or x["typ"] not in ("SABIT", "KUPONSUZ"):
        return None
    n, c = r[1], x["coupon"]
    k = _periods(n)[0] if c > 0 else 1
    full = math.fsum((c / 2 + (100 if i == 0 else 0)) * f.df((n - i * PER) / 365) for i in range(k))
    y = tl_yield(full - tl_price(r[3], c, n)[1], c, n)
    return None if y is None else (compound(r[3], n, c <= 0) - compound(y, n, c <= 0)) * 100


def register() -> int:
    """Bültendeki devlet tahvillerini sembol listesine ekler; böylece ISIN komut satırında, aramada ve DES'te çalışır."""
    bk = book()
    have = dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='BOND'"))
    new = [x for x in bk.values() if have.get(x["isin"]) != title(x)]            # türü sonradan belli olan kâğıdın adı da yenilenir
    if new:
        inst.upsert([{"kind": "BOND", "code": x["isin"], "name": title(x), "ccy": x["ccy"] or "TRY", "grp": "Devlet tahvili", "last_d": x["maturity"], "meta": {"typ": x["typ"]}} for x in new])
    return len(new)


def title(x: dict) -> str:
    t = TYPES[x["typ"]] if x["typ"] else "tahvil"
    return f"Hazine {'kira sertifikası, ' if x['sukuk'] else ''}{t if t.startswith('TÜFE') else tr.lower(t)} {tr.day(x['maturity'])}"


# --- Eurobond ------------------------------------------------------------------------------------------------
def _live(rows: Sequence[dict], t: dt.date) -> List[dict]:
    out = []
    for b in rows:
        ys = [y for y in (b.get("bid_yld"), b.get("ask_yld")) if y]
        ps = [p for p in (b.get("bid"), b.get("ask")) if p]
        if ys and b.get("maturity") and b["maturity"] > tr.ymd(t):
            out.append(dict(b, yld=sum(ys) / len(ys), px=sum(ps) / len(ps) if ps else None, years=(tr.to_date(b["maturity"]) - t).days / 365.25))
    return out


def eurobonds() -> Tuple[int, List[dict]]:
    """Eldeki en yeni Eurobond listesi: (gün, [{isin, ccy, maturity, bid, ask, bid_yld, ask_yld, yld (orta), px (orta), years}])"""
    k = mdb.val("SELECT k FROM kv WHERE k LIKE 'eurobond:%' ORDER BY k DESC LIMIT 1")
    x = cache.read(k) if k else None
    if not x:
        return 0, []
    return int(k.split(":")[1]), _live(x[0], cal.date())


def country_spread(us10: float, default: float = 2.8) -> Tuple[float, str]:
    """Türkiye ülke primi: 7–13 yıl vadeli dolar Eurobond'ların medyan getirisi − ABD 10 yıl. (puan, açıklama)"""
    d, bs = eurobonds()
    ys = [b["yld"] for b in bs if b["ccy"] == "USD" and b.get("yld") and 7 <= b["years"] <= 13]
    m = stats.median(ys)
    return (max(0.5, m - us10), f"{len(ys)} Eurobond, {tr.day(d)}") if m else (default, "varsayılan")


def eb_days() -> List[int]:
    return sorted(int(k.split(":")[1]) for k in mdb.col("SELECT k FROM kv WHERE k LIKE 'eurobond:%'"))


def near_day(ds: Sequence[int], d: int, n: int) -> Optional[int]:
    """Günler içinde d'den yaklaşık n takvim günü önceki; yeterince yakını yoksa None."""
    g = [(abs((tr.to_date(d) - tr.to_date(q)).days - n), q) for q in ds if q < d]
    k = min(g, default=None)
    return k[1] if k and k[0] <= max(3, n * 0.12) else None


_ebs: Dict[tuple, Dict[str, dict]] = {}


def eb_on(d: int) -> Dict[str, dict]:
    """Depodaki bir günün listesi: {isin: satır}; vadeler o güne göre."""
    k = (d, mdb.val("SELECT fetched FROM kv WHERE k=?", f"eurobond:{d}"))
    if k not in _ebs:
        x = cache.read(f"eurobond:{d}")
        if len(_ebs) > 800:
            _ebs.clear()
        _ebs[k] = {b["isin"]: b for b in _live(x[0], tr.to_date(d))} if x else {}
    return _ebs[k]


def eb_conv(ccy: str) -> Tuple[int, str]:
    """Dolar tahvilleri yılda iki kupon ve 30/360, avro tahvilleri yılda bir kupon ve gerçek gün sayısıyla işler."""
    return (2, "30/360") if ccy == "USD" else (1, "ACT/ACT")


def eb_settle(d: int, side: str) -> dt.date:
    """Banka alışı işlem gününe, satışı iki iş günü sonrasına fiyatlıyor (kupon iki taraftan ayrı çözülünce ancak böyle tutuyor)."""
    return tr.to_date(d) if side == "bid" else tr.to_date(cal.next_trading_day(cal.next_trading_day(d)))


def eb_yield(b: dict, side: str) -> Optional[float]:
    """mid: alış ve satış getirisinin ortası; ekranlarda taraf yazmayan her Eurobond getirisi budur."""
    return b["yld"] if side == "mid" else b.get(side + "_yld")


def eb_ex(b: dict, d: int) -> Optional[int]:
    """Alış ile satış valörünün arasına düşen kupon günü. Alış fiyatı bu kuponu içerir, satış fiyatı içermez; alış satıştan yüksek görünebilir."""
    s0, s1 = eb_settle(d, "bid"), eb_settle(d, "ask")
    return next((tr.ymd(x) for x in stats.schedule(s0, tr.to_date(b["maturity"]), eb_conv(b["ccy"])[0])[1] if s0 < x <= s1), None)


def eb_coupon(px: float, y: float, s: dt.date, m: dt.date, freq: int, basis: str) -> Optional[float]:
    """İşlemiş faizi içeren fiyat ve getiriden yıllık kupon, %."""
    a, b = stats.bond(s, m, 1e-9, freq, y=y, basis=basis), stats.bond(s, m, 10.0, freq, y=y, basis=basis)
    if not a or not b:
        return None
    if len(b["flows"]) == 1:                # son kupon dönemi: basit iskonto
        w = b["accrued"] / (10 / freq)
        return (px * (1 + y / 100 / freq * (1 - w)) - 100) * freq
    return (px - a["dirty"]) / (b["dirty"] - a["dirty"]) * 10


def snap(c: float, tol: float = 0.006) -> float:
    """Kupon ihraçlarda çoğunlukla 1/8 ya da 0,05'in katıdır; yakınsa oraya, değilse iki ondalığa oturtulur."""
    for q in (0.125, 0.05):
        x = round(c / q) * q
        if abs(x - c) <= tol:
            return round(x, 4)
    return round(c, 2)


def eb_coupons() -> Dict[str, dict]:
    """Bütün günlerin alış ve satış fiyatlarından kupon: {isin: {c, raw, n}}. İki taraf tutmuyorsa c boştur."""
    out: Dict[str, dict] = {}
    obs: Dict[str, List[float]] = defaultdict(list)
    for d in eb_days()[::-1][:24]:
        s = {k: eb_settle(d, k) for k in ("bid", "ask")}
        for i, b in eb_on(d).items():
            f, bs = eb_conv(b["ccy"])
            for side in ("bid", "ask"):
                if b.get(side) and b.get(side + "_yld"):
                    try:
                        c = eb_coupon(b[side], b[side + "_yld"], s[side], tr.to_date(b["maturity"]), f, bs)
                    except (ValueError, ZeroDivisionError, OverflowError):
                        c = None
                    if c is not None and -0.5 < c < 20:
                        obs[i].append(c)
    for i, v in obs.items():                # yeniden eskiye; ilk kuponu ödenmemiş yeni ihraçta eski günler başka sonuç verir, son günlere güvenilir
        m = stats.median(v[:4])
        good = [c for c in v if abs(c - m) <= 0.03]
        raw = math.fsum(good) / len(good) if good else m
        ok = len(v) >= 2 and sum(1 for c in v[:4] if abs(c - m) <= 0.03) >= max(2, len(v[:4]) - 1)
        out[i] = {"c": snap(raw, 0.012 if len(good) < 6 else 0.006) if ok else None, "raw": raw, "n": len(good)}
    return out


def eb_calc(b: dict, c: Optional[float], d: int, side: str = "ask") -> Optional[dict]:
    """Süre, DV01, temiz fiyat, nakit akımı. Kaynağın getirisi kullanılır."""
    y = b.get(side + "_yld")
    if c is None or not y:
        return None
    f, bs = eb_conv(b["ccy"])
    return stats.bond(eb_settle(d, side), tr.to_date(b["maturity"]), c, f, y=y, basis=bs)


def smooth(pts: Sequence[Tuple[float, float]], taus: Sequence[float] = (0.8, 1.5, 2.5, 4.0, 7.0)) -> Optional[Callable[[float], float]]:
    """(vade yıl, getiri) noktalarına Nelson–Siegel biçiminde en küçük kareler eğrisi. Yalnız çizim ve ara vade okumak içindir."""
    if len(pts) < 4:
        return None
    best = None
    for tau in taus:
        X = [(1.0,) + _load(t, tau) for t, _ in pts]
        A = [[math.fsum(x[i] * x[j] for x in X) + (1e-6 if i == j else 0) for j in range(3)] for i in range(3)]
        b = _solve3(A, [math.fsum(x[i] * y for x, (_, y) in zip(X, pts)) for i in range(3)])
        if b:
            e = math.fsum((math.fsum(p * q for p, q in zip(b, x)) - y) ** 2 for x, (_, y) in zip(X, pts))
            if best is None or e < best[0]:
                best = (e, b, tau)
    if not best:
        return None
    _, b, tau = best
    return lambda t: b[0] + b[1] * _load(t, tau)[0] + b[2] * _load(t, tau)[1]


def eb_return(isin: str, c: Optional[float], d0: int, d1: int) -> Optional[float]:
    """İki gün arasında alış fiyatından alış fiyatına toplam getiri, %: işlemiş faiz ve aradaki kuponlar dahil, kupon yeniden yatırılmamış."""
    a, b = eb_on(d0).get(isin), eb_on(d1).get(isin)
    if not a or not b or not a.get("bid") or not b.get("bid") or c is None:
        return None
    f, _ = eb_conv(b["ccy"])
    s0, s1 = eb_settle(d0, "bid"), eb_settle(d1, "bid")
    _, ds = stats.schedule(s0, tr.to_date(b["maturity"]), f)
    return ((b["bid"] + sum(c / f for x in ds if s0 < x <= s1)) / a["bid"] - 1) * 100


CURVES = {"USD": [(0.25, "US3M"), (0.5, "US6M"), (1, "US1Y"), (2, "US2Y"), (3, "US3Y"), (5, "US5Y"), (7, "US7Y"), (10, "US10Y"), (20, "US20Y"), (30, "US30Y")], "EUR": [(2, "DE2Y"), (5, "DE5Y"), (10, "DE10Y"), (30, "DE30Y")]}


def eb_backfill(day: Callable[[int], List[dict]], back: Sequence[int] = (7, 14, 30, 60, 91, 182, 273, 365, 547, 730), limit: int = 4) -> List[int]:
    """Geçmiş karşılaştırma günlerini tamamlar: istenen uzaklıkta kayıt yoksa o güne en yakın iş günü istenir. Kaynak eski günleri veriyor."""
    have, got = eb_days(), []
    for n in back:
        t = cal.date() - dt.timedelta(days=n)
        if near_day(have + got, cal.today(), n):
            continue
        d = cal.prev_trading_day(tr.ymd(t + dt.timedelta(days=1)))
        try:
            v = [x for x in day(d) if (x["bid_yld"] or 0) > 0 or (x["ask_yld"] or 0) > 0]
        except FetchError:
            v = []
        if len(v) >= 10:
            cache.write(f"eurobond:{d}", v, "Ziraat Bankası", tr.iso(d))
            got.append(d)
        limit -= 1
        if limit <= 0:
            break
    return got

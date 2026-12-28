"""İstatistik, risk, opsiyon ve tahvil matematiği. Saf fonksiyonlar; ağ ve depo bilmez."""
from __future__ import annotations

import datetime as dt
import math
from typing import Callable, Dict, List, Optional, Sequence, Tuple

DAYS = 252


# --- temel -----------------------------------------------------------------------------------
def mean(v: Sequence[float]) -> Optional[float]:
    return math.fsum(v) / len(v) if v else None


def std(v: Sequence[float]) -> Optional[float]:
    if len(v) < 2:
        return None
    m = mean(v)
    return math.sqrt(math.fsum((x - m) ** 2 for x in v) / (len(v) - 1))


def quantile(v: Sequence[float], q: float) -> Optional[float]:
    s = sorted(v)
    if not s:
        return None
    k = (len(s) - 1) * q
    i = int(k)
    return s[i] + (s[min(i + 1, len(s) - 1)] - s[i]) * (k - i)


def median(v: Sequence[float]) -> Optional[float]:
    return quantile(v, 0.5)


def rank_pct(v: float, pool: Sequence[float]) -> Optional[float]:
    """v'nin havuzdaki yüzdeliği (0-100)."""
    if not pool:
        return None
    lo = sum(1 for x in pool if x < v)
    eq = sum(1 for x in pool if x == v)
    return 100 * (lo + eq / 2) / len(pool)


def cov(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    n = len(a)
    if n < 2 or n != len(b):
        return None
    ma, mb = mean(a), mean(b)
    return math.fsum((x - ma) * (y - mb) for x, y in zip(a, b)) / (n - 1)


def corr(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    c, x, y = cov(a, b), std(a), std(b)
    return None if c is None or not x or not y else max(-1.0, min(1.0, c / x / y))


def ols(y: Sequence[float], x: Sequence[float]) -> Optional[dict]:
    """y = a + b·x"""
    n = len(x)
    if n < 3:
        return None
    mx, my = mean(x), mean(y)
    sxx = math.fsum((q - mx) ** 2 for q in x)
    if not sxx:
        return None
    b = math.fsum((q - mx) * (w - my) for q, w in zip(x, y)) / sxx
    a = my - b * mx
    rss = math.fsum((w - a - b * q) ** 2 for q, w in zip(x, y))
    tss = math.fsum((w - my) ** 2 for w in y)
    se = math.sqrt(rss / (n - 2))
    sb = se / math.sqrt(sxx)
    return {"a": a, "b": b, "r2": 1 - rss / tss if tss else 0.0, "se": se, "sb": sb, "t": b / sb if sb else None, "n": n}


def skew(v: Sequence[float]) -> Optional[float]:
    n, s = len(v), std(v)
    if n < 3 or not s:
        return None
    m = mean(v)
    return n / ((n - 1) * (n - 2)) * math.fsum(((x - m) / s) ** 3 for x in v)


def kurt(v: Sequence[float]) -> Optional[float]:
    """Fazla basıklık (normal dağılımda 0)."""
    n, s = len(v), std(v)
    if n < 4 or not s:
        return None
    m = mean(v)
    return n * (n + 1) / ((n - 1) * (n - 2) * (n - 3)) * math.fsum(((x - m) / s) ** 4 for x in v) - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3))


# --- getiri ve risk --------------------------------------------------------------------------------
def rets(c: Sequence[Optional[float]], log: bool = False) -> List[float]:
    out, p = [], None
    for x in c:
        if x is None:
            continue
        if p and (not log or x > 0 and p > 0):               # sıfırın altındaki faizin logaritması yok
            out.append(math.log(x / p) if log else x / p - 1)
        p = x
    return out


def vol(c: Sequence[Optional[float]], per: int = DAYS) -> Optional[float]:
    """Yıllıklandırılmış oynaklık (%)."""
    s = std(rets(c, True))
    return None if s is None else s * math.sqrt(per) * 100


def drawdown(c: Sequence[float]) -> List[float]:
    out, top = [], None
    for x in c:
        top = x if top is None or x > top else top
        out.append((x / top - 1) * 100)
    return out


def max_dd(d: Sequence[int], c: Sequence[float]) -> Optional[dict]:
    """En büyük düşüş: oran, tepe, dip, toparlanma günü."""
    if len(c) < 2:
        return None
    best, top, ti = (0.0, 0, 0), c[0], 0
    for i, x in enumerate(c):
        if x > top:
            top, ti = x, i
        q = x / top - 1
        if q < best[0]:
            best = (q, ti, i)
    q, a, b = best
    rec = next((d[i] for i in range(b, len(c)) if c[i] >= c[a]), None) if q < 0 else None
    return {"dd": q * 100, "peak": d[a], "low": d[b], "rec": rec}


def cagr(a: float, b: float, days: int) -> Optional[float]:
    return ((b / a) ** (365.25 / days) - 1) * 100 if a and a > 0 and b > 0 and days > 0 else None


def risk(d: Sequence[int], c: Sequence[float], rf: float = 0.0, bench: Optional[Sequence[float]] = None, per: int = DAYS) -> Dict[str, Optional[float]]:
    """rf: yıllık basit faiz (%). bench: aynı günlerin ölçüt kapanışı."""
    r = rets(c)
    out: Dict[str, Optional[float]] = {}
    if len(r) < 10:
        return out
    days = (to_date(d[-1]) - to_date(d[0])).days
    f = (1 + rf / 100) ** (1 / per) - 1
    s = std(r)
    dn = math.sqrt(math.fsum(min(0.0, x - f) ** 2 for x in r) / len(r))
    dd = max_dd(d, c)
    g, q5 = cagr(c[0], c[-1], days), quantile(r, 0.05)
    out.update(ret=(c[-1] / c[0] - 1) * 100, cagr=g, vol=s * math.sqrt(per) * 100, sharpe=(mean(r) - f) / s * math.sqrt(per) if s else None, sortino=(mean(r) - f) / dn * math.sqrt(per) if dn else None,
               maxdd=dd["dd"], calmar=g / -dd["dd"] if g is not None and dd["dd"] < 0 else None, var95=-q5 * 100, var99=-quantile(r, 0.01) * 100,
               es95=-(mean([x for x in r if x <= q5]) or 0) * 100, skew=skew(r), kurt=kurt(r), best=max(r) * 100, worst=min(r) * 100, up=100 * sum(1 for x in r if x > 0) / len(r))
    if bench and len(bench) == len(c):
        b = rets(bench)
        o = ols(r, b)
        if o:
            te = std([x - y for x, y in zip(r, b)])
            upb, dnb = [(x, y) for x, y in zip(r, b) if y > 0], [(x, y) for x, y in zip(r, b) if y < 0]
            out.update(beta=o["b"], alpha=((1 + mean(r) - f - o["b"] * (mean(b) - f)) ** per - 1) * 100, r2=o["r2"], corr=corr(r, b), te=te * math.sqrt(per) * 100,
                       ir=(mean(r) - mean(b)) / te * math.sqrt(per) if te else None, bench=(bench[-1] / bench[0] - 1) * 100,
                       upcap=100 * mean([x for x, _ in upb]) / mean([y for _, y in upb]) if upb else None, dncap=100 * mean([x for x, _ in dnb]) / mean([y for _, y in dnb]) if dnb else None)
    return out


def to_date(n: int) -> dt.date:
    return dt.date(n // 10000, n // 100 % 100, n % 100)


def xirr(flows: Sequence[Tuple[dt.date, float]]) -> Optional[float]:
    """Para ağırlıklı yıllık getiri (%). Akışlar: − yatırılan, + geri alınan."""
    if len(flows) < 2 or not (any(x < 0 for _, x in flows) and any(x > 0 for _, x in flows)):
        return None
    t0 = min(t for t, _ in flows)
    f = lambda r: math.fsum(x / (1 + r) ** ((t - t0).days / 365.0) for t, x in flows)
    if max(t for t, _ in flows) == t0:
        return None
    return _bisect(f, -0.9999, 1000.0, 100)


def _bisect(f: Callable[[float], float], a: float, b: float, k: float = 1.0) -> Optional[float]:
    fa, fb = f(a), f(b)
    if fa == 0:
        return a * k
    if fa * fb > 0:
        return None
    for _ in range(200):
        m = (a + b) / 2
        fm = f(m)
        if fm == 0 or b - a < 1e-12:
            return m * k
        if fa * fm < 0:
            b = m
        else:
            a, fa = m, fm
    return (a + b) / 2 * k


# --- normal dağılım, opsiyon ------------------------------------------------------------------------------
def cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def pdf(x: float) -> float:
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def black(cp: str, s: float, k: float, t: float, vol_: float, r: float = 0.0, q: float = 0.0, fut: bool = False) -> Dict[str, float]:
    """Black-Scholes-Merton (fut=True: Black-76, s vadeli fiyattır). Oranlar yıllık sürekli, t yıl.
    theta takvim günü başına, vega oynaklığın 1 puanı, rho faizin 1 puanı için."""
    w = 1 if cp.upper().startswith("C") else -1
    if t <= 0 or vol_ <= 0:
        f = s if fut else s * math.exp((r - q) * max(t, 0))
        v = max(0.0, w * (f - k)) * math.exp(-r * max(t, 0))
        return {"px": v, "delta": float(w if w * (s - k) > 0 else 0), "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0, "d1": 0.0, "d2": 0.0, "itm": float(w * (s - k) > 0)}
    b = 0.0 if fut else r - q
    sq = vol_ * math.sqrt(t)
    d1 = (math.log(s / k) + (b + vol_ * vol_ / 2) * t) / sq
    d2 = d1 - sq
    e1, e2 = math.exp((b - r) * t), math.exp(-r * t)
    px = w * (s * e1 * cdf(w * d1) - k * e2 * cdf(w * d2))
    th = -s * e1 * pdf(d1) * vol_ / (2 * math.sqrt(t)) - w * (b - r) * s * e1 * cdf(w * d1) - w * r * k * e2 * cdf(w * d2)
    rho = -t * px if fut else w * k * t * e2 * cdf(w * d2)
    return {"px": px, "delta": w * e1 * cdf(w * d1), "gamma": e1 * pdf(d1) / (s * sq), "vega": s * e1 * pdf(d1) * math.sqrt(t) / 100, "theta": th / 365, "rho": rho / 100, "d1": d1, "d2": d2, "itm": cdf(w * d2)}


def implied(cp: str, px: float, s: float, k: float, t: float, r: float = 0.0, q: float = 0.0, fut: bool = False) -> Optional[float]:
    """Fiyatın ima ettiği oynaklık; fiyat arbitraj sınırlarının dışındaysa None."""
    if t <= 0 or px <= 0:
        return None
    f = lambda v: black(cp, s, k, t, v, r, q, fut)["px"] - px
    if f(1e-4) > 1e-9 * max(1.0, px) or f(8.0) < 0:
        return None
    return _bisect(f, 1e-4, 8.0)


# --- tahvil --------------------------------------------------------------------------------------------------
def add_months(d: dt.date, n: int) -> dt.date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    last = [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return dt.date(y, m, min(d.day, last))


def schedule(settle: dt.date, maturity: dt.date, freq: int) -> Tuple[dt.date, List[dt.date]]:
    """(son kupon günü, kalan kupon günleri)"""
    if not freq:
        return settle, [maturity]
    step, out, i = 12 // freq, [], 0
    while True:
        d = add_months(maturity, -step * i)
        if d <= settle:
            return d, out[::-1]
        out.append(d)
        i += 1


def bond(settle: dt.date, maturity: dt.date, coupon: float, freq: int = 2, y: Optional[float] = None, clean: Optional[float] = None, basis: str = "ACT/ACT") -> Optional[dict]:
    """Sabit kuponlu tahvil: getiriden fiyat ya da temiz fiyattan getiri. coupon ve y yıllık %, fiyat 100 nominal.
    y, kupon sıklığında bileşiktir; ytm_eff yıllık bileşik karşılığıdır. Kuponsuzda yıllık bileşik."""
    if settle >= maturity:
        return None
    m = freq or 1
    prev, ds = schedule(settle, maturity, freq)
    c = coupon / m if freq else 0.0
    if freq:
        span = (ds[0] - prev).days
        gone = (settle - prev).days
        if basis == "30/360":
            d30 = lambda a, b: (b.year - a.year) * 360 + (b.month - a.month) * 30 + min(b.day, 30) - min(a.day, 30)
            gone, span = d30(prev, settle), 360 // freq
        w = gone / span
        ts = [(i + 1 - w) for i in range(len(ds))]
        accrued = c * w
    else:
        ts, accrued = [(maturity - settle).days / 365.0], 0.0
    cf = [c] * len(ds)
    cf[-1] += 100.0

    def dirty(yy: float) -> float:
        k = 1 + yy / 100 / m
        return math.fsum(a / k ** t for a, t in zip(cf, ts))

    if y is None:
        if clean is None:
            return None
        y = _bisect(lambda q: dirty(q) - clean - accrued, -90.0 * m if m == 1 else -90.0, 1000.0)
        if y is None:
            return None
    p = dirty(y)
    k = 1 + y / 100 / m
    mac = math.fsum(t / m * a / k ** t for a, t in zip(cf, ts)) / p
    cx = math.fsum(a * t * (t + 1) / k ** (t + 2) for a, t in zip(cf, ts)) / p / m / m
    mod = mac / k
    return {"ytm": y, "ytm_eff": ((1 + y / 100 / m) ** m - 1) * 100, "clean": p - accrued, "dirty": p, "accrued": accrued, "mac": mac, "mod": mod, "dv01": mod * p / 10000, "convexity": cx,
            "flows": [(d, a) for d, a in zip(ds, cf)], "prev": prev}


def curve(points: Sequence[Tuple[float, float]]) -> Callable[[float], Optional[float]]:
    """(vade yıl, getiri) noktaları arasında doğrusal; uçların dışında sabit."""
    p = sorted(points)

    def f(t: float) -> Optional[float]:
        if not p:
            return None
        if t <= p[0][0]:
            return p[0][1]
        for (a, x), (b, y) in zip(p, p[1:]):
            if t <= b:
                return x + (y - x) * (t - a) / (b - a)
        return p[-1][1]
    return f


# --- portföy ----------------------------------------------------------------------------------------------------
def cov_matrix(cols: Sequence[Sequence[float]]) -> List[List[float]]:
    n, t = len(cols), len(cols[0])
    ms = [mean(c) for c in cols]
    x = [[v - m for v in c] for c, m in zip(cols, ms)]
    out = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i, n):
            out[i][j] = out[j][i] = math.fsum(a * b for a, b in zip(x[i], x[j])) / (t - 1)
    return out


def shrink(s: List[List[float]], k: float = 0.2) -> List[List[float]]:
    """Köşegene doğru büzme: az gözlemle kurulan kovaryansın aşırı uçlarını yumuşatır."""
    return [[s[i][j] * (1.0 if i == j else 1 - k) for j in range(len(s))] for i in range(len(s))]


def port_var(w: Sequence[float], s: List[List[float]]) -> float:
    n = len(w)
    return math.fsum(w[i] * w[j] * s[i][j] for i in range(n) for j in range(n))


def _simplex(v: List[float], cap: float) -> List[float]:
    """Toplamı 1, her biri [0, cap] olan en yakın nokta."""
    lo, hi = min(v) - 1, max(v)
    for _ in range(60):
        m = (lo + hi) / 2
        if sum(min(cap, max(0.0, x - m)) for x in v) > 1:
            lo = m
        else:
            hi = m
    w = [min(cap, max(0.0, x - hi)) for x in v]
    q = sum(w) or 1.0
    return [x / q for x in w]


def optimize(mu: Sequence[float], s: List[List[float]], aim: str = "sharpe", rf: float = 0.0, cap: float = 1.0) -> List[float]:
    """Açığa satışsız ağırlıklar. aim: minvar | sharpe | riskpar | esit"""
    n = len(mu)
    cap = max(cap, 1.0 / n)
    if aim == "esit" or n == 1:
        return [1 / n] * n
    if aim == "riskpar":
        w = [1 / math.sqrt(s[i][i]) for i in range(n)]
        for _ in range(500):
            sw = [math.fsum(s[i][j] * w[j] for j in range(n)) for i in range(n)]
            v = math.fsum(a * b for a, b in zip(w, sw))
            w = [a * math.sqrt(max(1e-12, v / n / (a * b))) if a * b > 0 else a for a, b in zip(w, sw)]
        q = sum(w)
        return [x / q for x in w]

    def pg(lam: float, w: List[float]) -> List[float]:
        step = 1.0 / (2 * max(math.fsum(abs(x) for x in r) for r in s) or 1.0)
        for _ in range(1500):
            g = [2 * math.fsum(s[i][j] * w[j] for j in range(n)) - lam * mu[i] for i in range(n)]
            nw = _simplex([a - step * b for a, b in zip(w, g)], cap)
            if max(abs(a - b) for a, b in zip(nw, w)) < 1e-9:
                return nw
            w = nw
        return w

    w = pg(0.0, [1 / n] * n)
    if aim == "minvar":
        return w
    best, bw = -1e18, w
    top = max(s[i][i] for i in range(n)) / max(1e-9, max(abs(m) for m in mu))
    for i in range(40):
        w = pg(top * 0.02 * 1.25 ** i, w)
        v = math.sqrt(max(1e-18, port_var(w, s)))
        q = (math.fsum(a * b for a, b in zip(w, mu)) - rf) / v
        if q > best:
            best, bw = q, w
    return bw


def frontier(mu: Sequence[float], s: List[List[float]], cap: float = 1.0, n: int = 16) -> List[Tuple[float, float, List[float]]]:
    """(risk, getiri, ağırlıklar) dizisi, en düşük riskten en yüksek getiriye."""
    out = []
    w = optimize(mu, s, "minvar", cap=cap)
    k = len(mu)
    top = max(s[i][i] for i in range(k)) / max(1e-9, max(abs(m) for m in mu))
    step = 1.0 / (2 * max(math.fsum(abs(x) for x in r) for r in s))
    for i in range(n):
        lam = 0.0 if i == 0 else top * 0.03 * 1.45 ** i
        for _ in range(400):
            g = [2 * math.fsum(s[a][b] * w[b] for b in range(k)) - lam * mu[a] for a in range(k)]
            nw = _simplex([x - step * y for x, y in zip(w, g)], cap)
            done = max(abs(x - y) for x, y in zip(nw, w)) < 1e-7
            w = nw
            if done:
                break
        out.append((math.sqrt(max(0.0, port_var(w, s))), math.fsum(a * b for a, b in zip(w, mu)), w[:]))
    return out


def pca(s: List[List[float]], k: int = 3) -> List[Tuple[float, List[float]]]:
    """Kuvvet yöntemiyle ilk k temel bileşen: (özdeğer, yön)."""
    n = len(s)
    a = [r[:] for r in s]
    out = []
    for q in range(min(k, n)):
        v = [1.0 / math.sqrt(n) + 0.001 * ((i * 7 + q) % 5) for i in range(n)]
        lam = 0.0
        for _ in range(500):
            u = [math.fsum(a[i][j] * v[j] for j in range(n)) for i in range(n)]
            z = math.sqrt(math.fsum(x * x for x in u))
            if z < 1e-18:
                break
            u = [x / z for x in u]
            done = max(abs(x - y) for x, y in zip(u, v)) < 1e-10
            v, lam = u, z
            if done:
                break
        if sum(v) < 0:
            v = [-x for x in v]
        out.append((lam, v))
        a = [[a[i][j] - lam * v[i] * v[j] for j in range(n)] for i in range(n)]
    return out

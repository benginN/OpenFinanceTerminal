"""Çok değişkenli regresyon, birim kök, yarı ömür, oynaklık tahminleri ve kümeleme. Saf fonksiyonlar; ağ ve depo bilmez.

Kaynaklar: MacKinnon (1994, 2010) birim kök tabloları; Parkinson (1980), Garman–Klass (1980), Yang–Zhang (2000) aralık tahminleri;
Bollerslev (1986) GARCH(1,1); Dimson (1979) gecikmeli beta.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import stats as st

Num = Optional[float]


# --- doğrusal cebir ---------------------------------------------------------------------------
def solve(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> Optional[List[List[float]]]:
    """A·X = B (kısmi pivotlu Gauss). A tekil ise None."""
    n = len(a)
    m = [list(a[i]) + list(b[i]) for i in range(n)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        if abs(m[p][i]) < 1e-12 * max(1e-300, max(abs(x) for x in m[p][:n])):
            return None
        m[i], m[p] = m[p], m[i]
        d = m[i][i]
        for r in range(n):
            if r != i and m[r][i]:
                k = m[r][i] / d
                m[r] = [x - k * y for x, y in zip(m[r], m[i])]
    return [[x / m[i][i] for x in m[i][n:]] for i in range(n)]


def inverse(a: Sequence[Sequence[float]]) -> Optional[List[List[float]]]:
    n = len(a)
    return solve(a, [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)])


def _gram(cols: Sequence[Sequence[float]]) -> List[List[float]]:
    k = len(cols)
    g = [[0.0] * k for _ in range(k)]
    for i in range(k):
        for j in range(i, k):
            g[i][j] = g[j][i] = math.fsum(x * y for x, y in zip(cols[i], cols[j]))
    return g


# --- çok değişkenli regresyon -------------------------------------------------------------------
def mols(y: Sequence[float], xs: Sequence[Sequence[float]], robust: bool = True) -> Optional[dict]:
    """y = a + Σ b·x. xs değişken başına bir liste. robust: değişen varyansa dayanıklı (HC1) standart hata.
    Değişkenler ölçeklenerek çözülür; birimleri çok farklı etkenler (faiz puanı, yüzde getiri) sayısal hata üretmez."""
    n, k = len(y), len(xs)
    if n < k + 3 or not k:
        return None
    ms, ss = [st.mean(x) for x in xs], [st.std(x) for x in xs]
    if not all(ss):
        return None
    z = [[1.0] * n] + [[(v - m) / s for v in x] for x, m, s in zip(xs, ms, ss)]
    q = inverse(_gram(z))
    if q is None:
        return None
    zy = [math.fsum(p * w for p, w in zip(c, y)) for c in z]
    g = [math.fsum(q[i][j] * zy[j] for j in range(k + 1)) for i in range(k + 1)]
    fit = [math.fsum(g[j] * z[j][i] for j in range(k + 1)) for i in range(n)]
    e = [a - b for a, b in zip(y, fit)]
    my = st.mean(y)
    rss, tss = math.fsum(x * x for x in e), math.fsum((v - my) ** 2 for v in y)
    dof = n - k - 1
    s2 = rss / dof
    if robust:
        meat = [[0.0] * (k + 1) for _ in range(k + 1)]
        for i in range(k + 1):
            for j in range(i, k + 1):
                meat[i][j] = meat[j][i] = math.fsum(z[i][t] * z[j][t] * e[t] * e[t] for t in range(n)) * n / dof
        qm = [[math.fsum(q[i][u] * meat[u][j] for u in range(k + 1)) for j in range(k + 1)] for i in range(k + 1)]
        cv = [[math.fsum(qm[i][u] * q[u][j] for u in range(k + 1)) for j in range(k + 1)] for i in range(k + 1)]
    else:
        cv = [[s2 * v for v in r] for r in q]
    b = [g[j + 1] / ss[j] for j in range(k)]
    cov = [[cv[i + 1][j + 1] / (ss[i] * ss[j]) for j in range(k)] for i in range(k)]
    sb = [math.sqrt(max(0.0, cov[j][j])) for j in range(k)]
    c = [1.0] + [-m / s for m, s in zip(ms, ss)]
    a = math.fsum(u * v for u, v in zip(c, g))
    sa = math.sqrt(max(0.0, math.fsum(c[i] * cv[i][j] * c[j] for i in range(k + 1) for j in range(k + 1))))
    r2 = 1 - rss / tss if tss else 0.0
    return {"a": a, "sa": sa, "ta": a / sa if sa else None, "b": b, "sb": sb, "cov": cov, "t": [x / s if s else None for x, s in zip(b, sb)], "vif": [q[j + 1][j + 1] * (n - 1) for j in range(k)],
            "r2": r2, "adj": 1 - (1 - r2) * (n - 1) / dof, "se": math.sqrt(s2), "n": n, "k": k, "res": e}


def dimson(y: Sequence[float], x: Sequence[float], lag: int = 1) -> Optional[Tuple[float, float]]:
    """Ölçütün önceki, aynı ve sonraki dönem getirilerine göre katsayıların toplamı ve standart hatası.
    Az işlem gören ya da farklı saatte kapanan piyasalarda tek dönemlik beta aşağı sapar; bu toplam sapmayı giderir."""
    n = len(y)
    if n != len(x) or n < 30:
        return None
    m = mols(y[lag:n - lag], [x[lag + k:n - lag + k] for k in range(-lag, lag + 1)])
    return (math.fsum(m["b"]), math.sqrt(max(0.0, math.fsum(v for r in m["cov"] for v in r)))) if m else None


def rolling_beta(y: Sequence[float], x: Sequence[float], n: int) -> List[Num]:
    """Kayan pencerede y = a + b·x eğimi."""
    out: List[Num] = [None] * len(y)
    sx = sy = sxx = sxy = 0.0
    for i, (a, b) in enumerate(zip(y, x)):
        sx += b
        sy += a
        sxx += b * b
        sxy += a * b
        if i >= n:
            c, d = y[i - n], x[i - n]
            sx -= d
            sy -= c
            sxx -= d * d
            sxy -= c * d
        if i >= n - 1:
            v = sxx - sx * sx / n
            out[i] = (sxy - sx * sy / n) / v if v > 1e-18 else None
    return out


def rolling_fit(y: Sequence[float], x: Sequence[float], n: int) -> Tuple[List[Num], List[Num], List[Num]]:
    """Kayan pencerede y = a + k·x: (k, son gözlemin artığı, artığın standart sapması). Her gün yalnız o güne kadarki n gözlemi kullanır."""
    m = len(y)
    k, e, s = [None] * m, [None] * m, [None] * m          # type: Tuple[List[Num], List[Num], List[Num]]
    x0, y0 = x[0] if m else 0.0, y[0] if m else 0.0          # büyük düzeylerde yuvarlama hatasını küçültür
    sx = sy = sxx = sxy = syy = 0.0
    for i in range(m):
        u, v = x[i] - x0, y[i] - y0
        sx, sy, sxx, sxy, syy = sx + u, sy + v, sxx + u * u, sxy + u * v, syy + v * v
        if i >= n:
            u, v = x[i - n] - x0, y[i - n] - y0
            sx, sy, sxx, sxy, syy = sx - u, sy - v, sxx - u * u, sxy - u * v, syy - v * v
        if i >= n - 1 and n > 2:
            cxx, cxy, cyy = sxx - sx * sx / n, sxy - sx * sy / n, syy - sy * sy / n
            if cxx > 1e-15:
                b = cxy / cxx
                k[i], e[i], s[i] = b, (y[i] - y0 - sy / n) - b * (x[i] - x0 - sx / n), math.sqrt(max(0.0, cyy - b * cxy) / (n - 2))
    return k, e, s


def rolling_corr(a: Sequence[float], b: Sequence[float], n: int) -> List[Num]:
    out: List[Num] = [None] * len(a)
    sa = sb = saa = sbb = sab = 0.0
    for i, (x, y) in enumerate(zip(a, b)):
        sa += x
        sb += y
        saa += x * x
        sbb += y * y
        sab += x * y
        if i >= n:
            u, v = a[i - n], b[i - n]
            sa -= u
            sb -= v
            saa -= u * u
            sbb -= v * v
            sab -= u * v
        if i >= n - 1:
            va, vb = saa - sa * sa / n, sbb - sb * sb / n
            out[i] = max(-1.0, min(1.0, (sab - sa * sb / n) / math.sqrt(va * vb))) if va > 1e-18 and vb > 1e-18 else None
    return out


def corr_ci(r: float, n: int) -> Tuple[float, float]:
    """Korelasyonun %95 güven aralığı (Fisher dönüşümü)."""
    if n < 5 or abs(r) >= 1:
        return r, r
    z, s = math.atanh(r), 1.96 / math.sqrt(n - 3)
    return math.tanh(z - s), math.tanh(z + s)


def tstat(v: Sequence[float]) -> Optional[float]:
    s = st.std(v)
    return st.mean(v) / (s / math.sqrt(len(v))) if s else None


def nw_t(v: Dict[int, float], lag: int) -> Optional[float]:
    """Ortalamanın t değeri, Newey–West: komşu dönemlerin ölçüm pencereleri iç içe geçtiği için birbirine benzer, düz t değeri olduğundan büyük çıkar.
    v: dönem sırası → değer; arada boş dönem olabilir. lag: kaç dönem sonraya kadar örtüşme var."""
    n = len(v)
    if n < 3:
        return None
    m = st.mean(list(v.values()))
    e = {k: x - m for k, x in v.items()}
    s0 = math.fsum(x * x for x in e.values())
    s = s0 + 2 * math.fsum((1 - j / (lag + 1)) * math.fsum(x * e[k - j] for k, x in e.items() if k - j in e) for j in range(1, lag + 1))
    s = s if s > 0.1 * s0 else s0                       # küçük örnekte eksi çıkabilir
    return m / math.sqrt(s / n / (n - 1)) if s > 0 else None


# --- birim kök ve eşbütünleşme --------------------------------------------------------------------
# MacKinnon (2010), sabitli model: kritik değer = b0 + b1/T + b2/T² + b3/T³. Anahtar: değişken sayısı (1: ADF, 2: iki serili eşbütünleşme)
_CRIT = {1: ((-3.43035, -6.5393, -16.786, -79.433), (-2.86154, -2.8903, -4.234, -40.040), (-2.56677, -1.5384, -2.809, 0.0)),
         2: ((-3.89644, -10.9519, -22.527, 0.0), (-3.33613, -6.1101, -6.823, 0.0), (-3.04445, -4.2412, -2.720, 0.0))}
# MacKinnon (1994), sabitli model: p = Φ(c0 + c1·τ + c2·τ² + c3·τ³); (τ*, τ en düşük, τ en yüksek, küçük p katsayıları, büyük p katsayıları)
_PVAL = {1: (-1.61, -18.83, 2.74, (2.1659, 1.4412, 0.038269), (1.7339, 0.93202, -0.12745, -0.010368)),
         2: (-2.62, -18.86, 0.92, (2.92, 1.5012, 0.039796), (2.1945, 0.64695, -0.29198, -0.042377))}


def adf_crit(n: int, nvar: int = 1) -> Tuple[float, float, float]:
    """%1, %5 ve %10 kritik değerleri."""
    return tuple(math.fsum(b / n ** i for i, b in enumerate(c)) for c in _CRIT[nvar])  # type: ignore


def adf_p(tau: float, nvar: int = 1) -> float:
    s, lo, hi, small, large = _PVAL[nvar]
    if tau > hi:
        return 1.0
    if tau < lo:
        return 0.0
    c = small if tau <= s else large
    return st.cdf(math.fsum(k * tau ** i for i, k in enumerate(c)))


def adf(y: Sequence[float], maxlag: Optional[int] = None, const: bool = True, nvar: int = 1) -> Optional[dict]:
    """Genişletilmiş Dickey–Fuller. Sıfır varsayımı: seri ortalamasına dönmez (birim kök). Gecikme sayısı AIC ile seçilir.
    Eşbütünleşme artığında const=False, nvar=2 (Engle–Granger). Dönen: stat, p, lag, n, crit."""
    n = len(y)
    if maxlag is None:
        maxlag = int(math.ceil(12 * (n / 100) ** 0.25))
    maxlag = max(0, min(maxlag, n // 2 - 3))
    if n < 25 or n - maxlag < 15:
        return None
    dy = [b - a for a, b in zip(y, y[1:])]

    def design(p: int, start: int) -> List[List[float]]:
        cols = [list(y[start:n - 1])] + [dy[start - i:n - 1 - i] for i in range(1, p + 1)]
        return cols + ([[1.0] * (n - 1 - start)] if const else [])

    def fit(g: List[List[float]], ix: List[int], m: int) -> Optional[Tuple[float, float, float]]:
        """g: son satırı hedef olan çapraz çarpım. (γ, γ standart hatası, artık kareler toplamı)"""
        q = inverse([[g[i][j] for j in ix] for i in ix])
        if q is None:
            return None
        b = [math.fsum(q[u][w] * g[ix[w]][-1] for w in range(len(ix))) for u in range(len(ix))]
        rss = g[-1][-1] - math.fsum(v * g[i][-1] for v, i in zip(b, ix))
        d = m - len(ix)
        return None if rss <= 0 or d < 1 or q[0][0] <= 0 else (b[0], math.sqrt(rss / d * q[0][0]), rss)

    # gecikme seçimi ortak örneklemde; tek çapraz çarpım bütün adaylara yeter
    cols = design(maxlag, maxlag)
    m = n - 1 - maxlag
    g = _gram(cols + [dy[maxlag:]])
    tail = [len(cols) - 1] if const else []
    best = None
    for p in range(maxlag + 1):
        f = fit(g, list(range(p + 1)) + tail, m)
        if f:
            aic = m * math.log(f[2] / m) + 2 * (p + 1 + len(tail))
            if best is None or aic < best[0]:
                best = (aic, p)
    if best is None:
        return None
    p = best[1]
    cols = design(p, p)
    f = fit(_gram(cols + [dy[p:]]), list(range(len(cols))), n - 1 - p)
    if f is None or not f[1]:
        return None
    tau = f[0] / f[1]
    return {"stat": tau, "p": adf_p(tau, nvar), "lag": p, "n": n - 1 - p, "crit": adf_crit(n - 1, nvar)}


def coint(y: Sequence[float], x: Sequence[float], maxlag: Optional[int] = None) -> Optional[dict]:
    """Engle–Granger: y = a + k·x, artığa ADF. Dönen: a, k, res, r2 ve adf alanları."""
    o = st.ols(y, x)
    if o is None:
        return None
    res = [v - o["a"] - o["b"] * w for v, w in zip(y, x)]
    t = adf(res, maxlag, const=False, nvar=2)
    return dict(t, a=o["a"], k=o["b"], r2=o["r2"], res=res) if t else None


def half_life(s: Sequence[float]) -> Optional[float]:
    """Sapmanın yarıya inmesi için geçen ortalama gün: Δs = a + b·s₋₁. Ortalamaya dönüş yoksa None."""
    o = st.ols([b - a for a, b in zip(s, s[1:])], s[:-1])
    if o is None or o["b"] >= 0 or o["b"] <= -1:
        return None
    return -math.log(2) / math.log(1 + o["b"])


# --- makas testi --------------------------------------------------------------------------------------
def zscore(s: Sequence[float], n: int) -> List[Num]:
    """Son değerin, kendisi dahil son n gözlemin ortalamasından kaç standart sapma uzakta olduğu."""
    m, v = _roll(s, n)
    return [None if a is None or not b or b < 1e-18 else (x - a) / math.sqrt(b) for x, a, b in zip(s, m, v)]


def pair_run(a: Sequence[float], b: Sequence[float], k: Sequence[Num], z: Sequence[Num], enter: float = 2.0, leave: float = 0.5, cost: float = 0.001) -> dict:
    """Makas işlemi. z ≥ enter: A satılır B alınır; z ≤ −enter: tersi; |z| ortalamaya leave kadar yaklaşınca kapanır.
    Karar i gününün kapanışında verilir, işlem i+1 kapanışında yapılır. Sermaye 1: bacaklar 1/(1+k) ve k/(1+k); adetler işlem boyunca sabit.
    cost: tek yönde işlem maliyeti (tutara oran). Dönen: eq (sermaye eğrisi), trades [(giriş, çıkış, yön, net getiri, açık mı)], held (pozisyonda geçen gün)."""
    n = len(a)
    eq, trades = [1.0] * n, []
    pos, order, cash, start, held, i0 = 0, None, 1.0, 1.0, 0, 0
    wa = wb = pa = pb = 0.0
    for i in range(1, n):
        if pos:
            held += 1
            eq[i] = cash * (1 + pos * (wa * (a[i] / pa - 1) - wb * (b[i] / pb - 1)))
            if eq[i] <= 0:          # satılan bacak sermayeyi bitirdi: işlem orada biter
                eq[i:] = [0.0] * (n - i)
                trades.append((i0, i, pos, -1.0, False))
                return {"eq": eq, "trades": trades, "held": held}
        else:
            eq[i] = cash
        if order is not None:
            if pos and order == 0:
                eq[i] *= 1 - cost
                trades.append((i0, i, pos, eq[i] / start - 1, False))
                cash, pos = eq[i], 0
            elif not pos and order:
                h = abs(k[i - 1] or 1.0)
                start = cash
                cash = eq[i] = cash * (1 - cost)
                pos, i0, wa, wb, pa, pb = order, i, 1 / (1 + h), h / (1 + h), a[i], b[i]
            order = None
        q = z[i]
        if pos:
            if q is None or pos * q >= -leave:
                order = 0
        elif q is not None and abs(q) >= enter and (k[i] or 0) > 0:
            order = -1 if q > 0 else 1
    if pos:
        trades.append((i0, n - 1, pos, eq[-1] / start - 1, True))
    return {"eq": eq, "trades": trades, "held": held}


def switch_run(a: Sequence[float], b: Sequence[float], z: Sequence[Num], x: float = 1.0, cost: float = 0.001) -> dict:
    """Açığa satışsız kural: ikisinden görece ucuz olan tutulur. z ≤ −x: A, z ≥ x: B, arada değişiklik yok; başta yarı yarıya.
    Dönen: eq, hold (yarı yarıya al-tut), n (değişim sayısı)."""
    m = len(a)
    eq, hold = [1.0] * m, [0.5 * u / a[0] + 0.5 * v / b[0] for u, v in zip(a, b)]
    w, order, c = 0.5, None, 0
    for i in range(1, m):
        eq[i] = eq[i - 1] * (1 + w * (a[i] / a[i - 1] - 1) + (1 - w) * (b[i] / b[i - 1] - 1)) if w in (0, 1) else hold[i]
        if order is not None and order != w:
            eq[i] *= 1 - 2 * cost * abs(order - w)
            w, c = order, c + 1
        order = None if z[i] is None else 1 if z[i] <= -x else 0 if z[i] >= x else None
    return {"eq": eq, "hold": hold, "n": c}


# --- oynaklık -------------------------------------------------------------------------------------
def _roll(terms: Sequence[Num], n: int) -> Tuple[List[Num], List[Num]]:
    """Kayan ortalama ve örneklem varyansı; penceredeki eksik değer sonucu boş bırakır."""
    mean: List[Num] = [None] * len(terms)
    var: List[Num] = [None] * len(terms)
    s = q = 0.0
    k = 0
    for i, x in enumerate(terms):
        if x is not None:
            s, q, k = s + x, q + x * x, k + 1
        if i >= n and terms[i - n] is not None:
            y = terms[i - n]
            s, q, k = s - y, q - y * y, k - 1
        if k == n:
            mean[i] = s / n
            var[i] = max(0.0, (q - s * s / n) / (n - 1)) if n > 1 else 0.0
    return mean, var


def _log(a: Num, b: Num) -> Num:
    return math.log(a / b) if a and b and a > 0 and b > 0 else None


def vol_close(c: Sequence[Num], n: int, per: int = st.DAYS) -> List[Num]:
    """Kapanıştan kapanışa kayan oynaklık, yıllık %. n getiri gözlemi."""
    _, v = _roll([None] + [_log(b, a) for a, b in zip(c, c[1:])], n)
    return [None if x is None else math.sqrt(x * per) * 100 for x in v]


def vol_parkinson(h: Sequence[Num], l: Sequence[Num], n: int, per: int = st.DAYS) -> List[Num]:
    """Gün içi en yüksek–en düşük aralığından. Gece boşluğunu görmez."""
    t = [None if x is None else x * x / (4 * math.log(2)) for x in (_log(a, b) for a, b in zip(h, l))]
    return [None if x is None else math.sqrt(max(0.0, x) * per) * 100 for x in _roll(t, n)[0]]


def vol_gk(o: Sequence[Num], h: Sequence[Num], l: Sequence[Num], c: Sequence[Num], n: int, per: int = st.DAYS) -> List[Num]:
    """Garman–Klass: aralık ve açılış–kapanış. Gece boşluğunu görmez."""
    t: List[Num] = []
    for a, b, d, e in zip(o, h, l, c):
        x, y = _log(b, d), _log(e, a)
        t.append(None if x is None or y is None else 0.5 * x * x - (2 * math.log(2) - 1) * y * y)
    return [None if x is None else math.sqrt(max(0.0, x) * per) * 100 for x in _roll(t, n)[0]]


def vol_yz(o: Sequence[Num], h: Sequence[Num], l: Sequence[Num], c: Sequence[Num], n: int, per: int = st.DAYS) -> List[Num]:
    """Yang–Zhang: gece boşluğu + gün içi + aralık. Sürüklenmeden ve boşluktan etkilenmeyen en verimli tahmin."""
    night: List[Num] = [None] + [_log(a, b) for a, b in zip(o[1:], c)]
    day = [_log(b, a) for a, b in zip(o, c)]
    rs: List[Num] = []
    for a, b, d, e in zip(o, h, l, c):
        p = (_log(b, e), _log(b, a), _log(d, e), _log(d, a))
        rs.append(None if None in p else p[0] * p[1] + p[2] * p[3])
    k = 0.34 / (1.34 + (n + 1) / (n - 1))
    v1, v2, m3 = _roll(night, n)[1], _roll(day, n)[1], _roll(rs, n)[0]
    return [None if None in (a, b, d) else math.sqrt(max(0.0, a + k * b + (1 - k) * d) * per) * 100 for a, b, d in zip(v1, v2, m3)]


def ewma(r: Sequence[float], lam: float = 0.94) -> List[float]:
    """RiskMetrics: her günün ertesi gün için varyans öngörüsü. Başlangıç: ilk 20 gözlemin karesi."""
    v = st.mean([x * x for x in r[:20]]) or 1e-12
    out = []
    for x in r:
        v = lam * v + (1 - lam) * x * x
        out.append(v)
    return out


def simplex(f: Callable[[List[float]], float], x0: Sequence[float], step: float = 0.1, tol: float = 1e-7, it: int = 400) -> Tuple[List[float], float]:
    """Nelder–Mead en küçükleme."""
    n = len(x0)
    pts = [list(x0)] + [[v + (step if i == j else 0) for j, v in enumerate(x0)] for i in range(n)]
    fs = [f(p) for p in pts]
    for _ in range(it):
        o = sorted(range(n + 1), key=lambda i: fs[i])
        pts, fs = [pts[i] for i in o], [fs[i] for i in o]
        if abs(fs[-1] - fs[0]) < tol * (1 + abs(fs[0])) and max(abs(a - b) for a, b in zip(pts[0], pts[-1])) < 1e-5:
            break
        m = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        at = lambda k: [a + k * (a - b) for a, b in zip(m, pts[-1])]
        r = at(1.0)
        fr = f(r)
        if fr < fs[0]:
            e = at(2.0)
            fe = f(e)
            pts[-1], fs[-1] = (e, fe) if fe < fr else (r, fr)
        elif fr < fs[-2]:
            pts[-1], fs[-1] = r, fr
        else:
            k = at(0.5 if fr < fs[-1] else -0.5)
            fk = f(k)
            if fk < min(fr, fs[-1]):
                pts[-1], fs[-1] = k, fk
            else:
                pts = [pts[0]] + [[(a + b) / 2 for a, b in zip(p, pts[0])] for p in pts[1:]]
                fs = [fs[0]] + [f(p) for p in pts[1:]]
    i = min(range(n + 1), key=lambda j: fs[j])
    return pts[i], fs[i]


def garch(r: Sequence[float]) -> Optional[dict]:
    """GARCH(1,1): σ² = w + a·r² + b·σ²; normal olabilirlik, uzun dönem varyansı örneklemden alınır (varyans hedeflemesi).
    r ondalık getiri. Dönen: w, a, b, lr (uzun dönem varyansı), next (ertesi günün varyansı), v (günlük varyanslar)."""
    n = len(r)
    if n < 250:
        return None
    m = st.mean(r)
    q = [(x - m) ** 2 for x in r]
    lr = st.mean(q)
    if not lr:
        return None
    lg = math.log

    def split(p: Sequence[float]) -> Tuple[float, float]:
        k = 0.9995 / (1 + math.exp(-p[0]))
        s = 1 / (1 + math.exp(-p[1]))
        return k * s, k * (1 - s)

    def cost(p: Sequence[float]) -> float:
        a, b = split(p)
        w, v, s = lr * (1 - a - b), lr, 0.0
        for x in q:
            s += lg(v) + x / v
            v = w + a * x + b * v
        return s

    lo = min((simplex(cost, p, 0.6) for p in ((3.0, -2.2), (1.5, -1.0), (4.5, -3.0))), key=lambda t: t[1])
    a, b = split(lo[0])
    w, v, vs = lr * (1 - a - b), lr, []
    for x in q:
        vs.append(v)
        v = w + a * x + b * v
    return {"w": w, "a": a, "b": b, "lr": lr, "next": v, "v": vs, "n": n, "mean": m, "ll": -0.5 * (lo[1] + n * lg(2 * math.pi))}


def garch_vol(g: dict, days: int, per: int = st.DAYS) -> float:
    """Önümüzdeki `days` günün ortalama oynaklık öngörüsü, yıllık %."""
    k = g["a"] + g["b"]
    s = math.fsum(g["lr"] + k ** i * (g["next"] - g["lr"]) for i in range(days)) / days
    return math.sqrt(max(0.0, s) * per) * 100


def vol_race(r: Sequence[float], days: int = 20, test: int = 250, per: int = st.DAYS) -> Optional[dict]:
    """Öngörü yöntemlerinin sınavı: son `test` günün her birinde, yalnız o güne kadarki veriyle sonraki `days` günün oynaklığı öngörülür.
    GARCH katsayıları sınavdan önceki veriyle kestirilir. Dönen: yöntem başına ortalama karesel hata (oynaklık puanı) ve sınav günü sayısı."""
    n = len(r)
    s = n - test - days
    if s < 500:
        return None
    g = garch(r[max(0, s - 2000):s])
    if g is None:
        return None
    e = ewma(r)
    ann = lambda v: math.sqrt(max(0.0, v) * per) * 100
    q = [x * x for x in r]
    base = ann(st.mean(q[:s]))
    err = {"past": 0.0, "ewma": 0.0, "garch": 0.0, "mean": 0.0, "both": 0.0}          # both: GARCH ile EWMA'nın ortalaması
    v, m = g["next"], 0
    for i in range(s, n - days):
        v = g["w"] + g["a"] * (r[i] - g["mean"]) ** 2 + g["b"] * v
        real = ann(math.fsum(q[i + 1:i + 1 + days]) / days)
        a, b = garch_vol(dict(g, next=v), days, per), ann(e[i])
        for k, f in (("past", ann(math.fsum(q[i + 1 - days:i + 1]) / days)), ("ewma", b), ("garch", a), ("mean", base), ("both", (a + b) / 2)):
            err[k] += (f - real) ** 2
        m += 1
    return {"n": m, **{k: math.sqrt(x / m) for k, x in err.items()}}


def atm_iv(chain: Dict[float, Dict[str, float]], fut: Num, t: float, r: float) -> Optional[Tuple[float, float]]:
    """Başa baş örtük oynaklık (yıllık %) ve vadeli fiyat. chain: {kullanım fiyatı: {"C": prim, "P": prim}}, t yıl, r yıllık sürekli faiz.
    Vadeli fiyat, iki yönü de olan en yakın kullanım fiyatında alım–satım paritesinden okunur; böylece alım ve satım opsiyonu aynı oynaklığı verir."""
    both = [k for k, q in chain.items() if q.get("C") and q.get("P")]
    if not chain or t <= 0 or fut is None and not both:
        return None
    f = fut
    if both:
        k = min(both, key=lambda x: abs(x - fut) if fut else abs(chain[x]["C"] - chain[x]["P"]))
        p = k + (chain[k]["C"] - chain[k]["P"]) * math.exp(r * t)
        if not fut or abs(p / fut - 1) < 0.03:
            f = p

    def iv(k: float) -> Num:
        q = chain[k]
        for cp in ("C", "P") if k >= f else ("P", "C"):          # önce başa başın dışındaki: primi yalnız zaman değeridir
            v = st.implied(cp, q[cp], f, k, t, r, fut=True) if q.get(cp) else None
            if v and 0.01 < v < 3:
                return v
        return None
    lo, hi = max((k for k in chain if k <= f), default=None), min((k for k in chain if k > f), default=None)
    pts = [(k, v) for k, v in ((k, iv(k)) for k in (lo, hi) if k is not None and abs(k / f - 1) < 0.12) if v]
    if not pts:
        return None
    v = pts[0][1] if len(pts) == 1 else pts[0][1] + (pts[1][1] - pts[0][1]) * (f - pts[0][0]) / (pts[1][0] - pts[0][0])
    return v * 100, f


def iv_at(points: Sequence[Tuple[float, float]], t: float) -> Num:
    """Vadeler arasında toplam varyansla (σ²·t) enterpolasyon. points: (yıl, oynaklık %). Uçların dışında en yakın vadenin oynaklığı."""
    p = sorted(points)
    if not p:
        return None
    if t <= p[0][0] or len(p) == 1:
        return p[0][1]
    for (a, x), (b, y) in zip(p, p[1:]):
        if a <= t <= b:
            u, w = x * x * a, y * y * b
            return math.sqrt(max(0.0, u + (w - u) * (t - a) / (b - a)) / t)
    return p[-1][1]


def tail(r: Sequence[float], q: float = 0.95) -> Tuple[float, float]:
    """Tarihsel riske maruz değer ve onu aşan günlerin ortalama kaybı, artı işaretli."""
    v = st.quantile(r, 1 - q) or 0.0
    bad = [x for x in r if x <= v]
    return -v, -(st.mean(bad) if bad else v)


def histogram(r: Sequence[float], step: float, k: int) -> Tuple[List[int], List[float]]:
    """Merkezleri step'in katları olan 2k+1 aralıkta gözlem sayısı ve aynı ortalama ile sapmaya sahip normal dağılımda beklenen sayı.
    Uç aralıklar taşan bütün gözlemleri toplar."""
    n, m, s = len(r), st.mean(r) or 0.0, st.std(r) or 1e-12
    got = [0] * (2 * k + 1)
    for x in r:
        got[max(0, min(2 * k, math.floor(x / step + 0.5) + k))] += 1
    cut = [0.0] + [st.cdf(((i - k + 0.5) * step - m) / s) for i in range(2 * k)] + [1.0]
    return got, [n * (b - a) for a, b in zip(cut, cut[1:])]


# --- kümeleme -------------------------------------------------------------------------------------
def order(c: Sequence[Sequence[float]]) -> List[int]:
    """Korelasyon matrisinde benzerleri yan yana getiren sıra: ortalama bağlantılı kümeleme; birleşen iki küme, birbirine en yakın uçları değecek yönde eklenir."""
    n = len(c)
    d = [[1 - (c[i][j] if c[i][j] is not None else 0.0) for j in range(n)] for i in range(n)]
    gs = [[i] for i in range(n)]
    while len(gs) > 1:
        best = None
        for i in range(len(gs)):
            for j in range(i + 1, len(gs)):
                v = sum(d[a][b] for a in gs[i] for b in gs[j]) / (len(gs[i]) * len(gs[j]))
                if best is None or v < best[0]:
                    best = (v, i, j)
        _, i, j = best
        a, b = gs[i], gs[j]
        m = min(((d[x[-1]][y[0]], x + y) for x in (a, a[::-1]) for y in (b, b[::-1])), key=lambda t: t[0])[1]
        gs = [g for k, g in enumerate(gs) if k not in (i, j)] + [m]
    return gs[0] if gs else []

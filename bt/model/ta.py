"""Teknik göstergeler. Girdi eşit uzunlukta listeler, çıktı aynı uzunlukta liste; hesaplanamayan yer None.

Wilder türü göstergeler (RSI, ATR, ADX) Wilder'ın kendi yumuşatmasıyla (1/n) hesaplanır, grafik programlarıyla aynı sonucu verir.
"""
from __future__ import annotations

import math
from collections import deque
from typing import List, Optional, Sequence, Tuple

Num = Optional[float]
Col = List[Num]


def _fill(v: Sequence[Num]) -> Tuple[List[float], int]:
    """Baştaki boşluktan sonrasını doldurur: aradaki eksik gün önceki değeri alır."""
    out, last, first = [], None, len(v)
    for i, x in enumerate(v):
        if x is not None:
            if last is None:
                first = i
            last = x
        out.append(last)
    return out, first


def sma(v: Sequence[Num], n: int) -> Col:
    out: Col = [None] * len(v)
    s, k = 0.0, 0
    q: deque = deque()
    for i, x in enumerate(v):
        if x is None:
            q.clear()
            s = 0.0
            continue
        q.append(x)
        s += x
        if len(q) > n:
            s -= q.popleft()
        k += 1
        if k % 500 == 0:                 # kayan toplamın yuvarlama birikimi sıfırlanır
            s = math.fsum(q)
        if len(q) == n:
            out[i] = s / n
    return out


def _smooth(v: Sequence[Num], n: int, a: float) -> Col:
    out: Col = [None] * len(v)
    f, i0 = _fill(v)
    if len(v) - i0 < n:
        return out
    e = sum(f[i0:i0 + n]) / n
    out[i0 + n - 1] = e
    for i in range(i0 + n, len(v)):
        e += a * (f[i] - e)
        out[i] = e
    return out


def ema(v: Sequence[Num], n: int) -> Col:
    return _smooth(v, n, 2 / (n + 1))


def rma(v: Sequence[Num], n: int) -> Col:
    return _smooth(v, n, 1 / n)


def wma(v: Sequence[Num], n: int) -> Col:
    out: Col = [None] * len(v)
    w = n * (n + 1) / 2
    for i in range(n - 1, len(v)):
        q = v[i - n + 1:i + 1]
        if None not in q:
            out[i] = sum(x * (k + 1) for k, x in enumerate(q)) / w
    return out


def stdev(v: Sequence[Num], n: int, sample: bool = False) -> Col:
    out: Col = [None] * len(v)
    for i in range(n - 1, len(v)):
        q = v[i - n + 1:i + 1]
        if None in q:
            continue
        m = sum(q) / n
        out[i] = math.sqrt(sum((x - m) ** 2 for x in q) / (n - 1 if sample else n))
    return out


def highest(v: Sequence[Num], n: int) -> Col:
    return _ext(v, n, True)


def lowest(v: Sequence[Num], n: int) -> Col:
    return _ext(v, n, False)


def _ext(v, n, hi) -> Col:
    out: Col = [None] * len(v)
    q: deque = deque()
    for i, x in enumerate(v):
        while q and q[0] <= i - n:
            q.popleft()
        if x is not None:
            while q and (v[q[-1]] <= x if hi else v[q[-1]] >= x):
                q.pop()
            q.append(i)
        if i >= n - 1 and q:
            out[i] = v[q[0]]
    return out


def rsi(c: Sequence[Num], n: int = 14) -> Col:
    f, i0 = _fill(c)
    up: Col = [None] * len(c)
    dn: Col = [None] * len(c)
    for i in range(i0 + 1, len(c)):
        d = f[i] - f[i - 1]
        up[i], dn[i] = max(d, 0.0), max(-d, 0.0)
    a, b = rma(up, n), rma(dn, n)
    return [None if x is None or y is None else 100.0 if y == 0 and x > 0 else 50.0 if y == 0 else 100 - 100 / (1 + x / y) for x, y in zip(a, b)]


def macd(c: Sequence[Num], fast: int = 12, slow: int = 26, sig: int = 9) -> Tuple[Col, Col, Col]:
    a, b = ema(c, fast), ema(c, slow)
    m = [None if x is None or y is None else x - y for x, y in zip(a, b)]
    s = ema(m, sig)
    return m, s, [None if x is None or y is None else x - y for x, y in zip(m, s)]


def bollinger(c: Sequence[Num], n: int = 20, k: float = 2.0) -> Tuple[Col, Col, Col]:
    m, s = sma(c, n), stdev(c, n)
    return m, [None if a is None else a + k * b for a, b in zip(m, s)], [None if a is None else a - k * b for a, b in zip(m, s)]


def true_range(h, l, c) -> Col:
    out: Col = []
    p = None
    for a, b, x in zip(h, l, c):
        a, b = x if a is None else a, x if b is None else b
        out.append(None if x is None else a - b if p is None else max(a - b, abs(a - p), abs(b - p)))
        p = x if x is not None else p
    return out


def atr(h, l, c, n: int = 14) -> Col:
    return rma(true_range(h, l, c), n)


def keltner(h, l, c, n: int = 20, k: float = 2.0) -> Tuple[Col, Col, Col]:
    m, a = ema(c, n), atr(h, l, c, n)
    ok = [(x, y) if x is not None and y is not None else None for x, y in zip(m, a)]
    return m, [q and q[0] + k * q[1] for q in ok], [q and q[0] - k * q[1] for q in ok]


def donchian(h, l, n: int = 20) -> Tuple[Col, Col, Col]:
    a, b = highest(h, n), lowest(l, n)
    return [None if x is None or y is None else (x + y) / 2 for x, y in zip(a, b)], a, b


def adx(h, l, c, n: int = 14) -> Tuple[Col, Col, Col]:
    """(ADX, +DI, −DI)"""
    pdm: Col = [None] * len(c)
    mdm: Col = [None] * len(c)
    for i in range(1, len(c)):
        if None in (h[i], l[i], h[i - 1], l[i - 1]):
            continue
        u, d = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm[i] = u if u > d and u > 0 else 0.0
        mdm[i] = d if d > u and d > 0 else 0.0
    t = true_range(h, l, c)
    t[0] = None
    a, p, m = rma(t, n), rma(pdm, n), rma(mdm, n)
    pdi = [None if x is None or not y or z is None else 100 * z / y for x, y, z in zip(a, a, p)]
    mdi = [None if not y or z is None else 100 * z / y for y, z in zip(a, m)]
    dx = [None if x is None or y is None or x + y == 0 else 100 * abs(x - y) / (x + y) for x, y in zip(pdi, mdi)]
    return rma(dx, n), pdi, mdi


def stoch(h, l, c, n: int = 14, k: int = 3, d: int = 3) -> Tuple[Col, Col]:
    a, b = highest(h, n), lowest(l, n)
    r = [None if None in (x, y, z) else 50.0 if x == y else 100 * (z - y) / (x - y) for x, y, z in zip(a, b, c)]
    q = sma(r, k)
    return q, sma(q, d)


def willr(h, l, c, n: int = 14) -> Col:
    a, b = highest(h, n), lowest(l, n)
    return [None if None in (x, y, z) or x == y else -100 * (x - z) / (x - y) for x, y, z in zip(a, b, c)]


def cci(h, l, c, n: int = 20) -> Col:
    t = [None if None in (x, y, z) else (x + y + z) / 3 for x, y, z in zip(h, l, c)]
    m = sma(t, n)
    out: Col = [None] * len(c)
    for i in range(n - 1, len(c)):
        if m[i] is None:
            continue
        q = t[i - n + 1:i + 1]
        dv = sum(abs(x - m[i]) for x in q) / n
        out[i] = (t[i] - m[i]) / (0.015 * dv) if dv else 0.0
    return out


def roc(c: Sequence[Num], n: int = 12) -> Col:
    return [None if i < n or not c[i - n] or c[i] is None else (c[i] / c[i - n] - 1) * 100 for i in range(len(c))]


def obv(c, v) -> Col:
    out, s, p = [], 0.0, None
    for x, q in zip(c, v):
        if p is not None and x is not None and q:
            s += q if x > p else -q if x < p else 0
        p = x if x is not None else p
        out.append(s)
    return out


def mfi(h, l, c, v, n: int = 14) -> Col:
    t = [None if None in (x, y, z) else (x + y + z) / 3 for x, y, z in zip(h, l, c)]
    up, dn = [0.0] * len(c), [0.0] * len(c)
    for i in range(1, len(c)):
        if t[i] is None or t[i - 1] is None or not v[i]:
            continue
        if t[i] > t[i - 1]:
            up[i] = t[i] * v[i]
        elif t[i] < t[i - 1]:
            dn[i] = t[i] * v[i]
    out: Col = [None] * len(c)
    for i in range(n, len(c)):
        a, b = sum(up[i - n + 1:i + 1]), sum(dn[i - n + 1:i + 1])
        out[i] = 100 * a / (a + b) if a + b else 50.0
    return out


def cmf(h, l, c, v, n: int = 20) -> Col:
    """Chaikin para akışı"""
    m = [0.0 if None in (a, b, x) or a == b or not q else ((x - b) - (a - x)) / (a - b) * q for a, b, x, q in zip(h, l, c, v)]
    out: Col = [None] * len(c)
    for i in range(n - 1, len(c)):
        s = sum(x or 0 for x in v[i - n + 1:i + 1])
        out[i] = sum(m[i - n + 1:i + 1]) / s if s else None
    return out


def ichimoku(h, l, c, a: int = 9, b: int = 26, s: int = 52) -> dict:
    """Bulut değerleri ileri kaydırılmadan döner; kaydırmayı çizen taraf yapar."""
    mid = lambda n: [None if x is None or y is None else (x + y) / 2 for x, y in zip(highest(h, n), lowest(l, n))]
    t, k = mid(a), mid(b)
    return {"tenkan": t, "kijun": k, "a": [None if x is None or y is None else (x + y) / 2 for x, y in zip(t, k)], "b": mid(s), "shift": b}


def supertrend(h, l, c, n: int = 10, k: float = 3.0) -> Tuple[Col, List[int]]:
    """(çizgi, yön): yön 1 yükseliş, −1 düşüş"""
    a = atr(h, l, c, n)
    out: Col = [None] * len(c)
    dr = [0] * len(c)
    up = dn = None
    d = 1
    for i in range(len(c)):
        if a[i] is None or c[i] is None:
            continue
        hi, lo = h[i] if h[i] is not None else c[i], l[i] if l[i] is not None else c[i]
        m = (hi + lo) / 2
        bu, bl = m + k * a[i], m - k * a[i]
        p = c[i - 1] if i else None
        up = bu if up is None or bu < up or (p is not None and p > up) else up
        dn = bl if dn is None or bl > dn or (p is not None and p < dn) else dn
        if d == 1 and c[i] < dn:
            d, up = -1, bu
        elif d == -1 and c[i] > up:
            d, dn = 1, bl
        out[i], dr[i] = (dn if d == 1 else up), d
    return out, dr


def psar(h, l, step: float = 0.02, top: float = 0.2) -> Col:
    out: Col = [None] * len(h)
    i0 = next((i for i in range(1, len(h)) if None not in (h[i], l[i], h[i - 1], l[i - 1])), None)
    if i0 is None:
        return out
    up = h[i0] + l[i0] >= h[i0 - 1] + l[i0 - 1]
    s, e, a = (l[i0 - 1], h[i0], step) if up else (h[i0 - 1], l[i0], step)
    out[i0] = s
    for i in range(i0 + 1, len(h)):
        if h[i] is None or l[i] is None:
            out[i] = s
            continue
        s += a * (e - s)
        q = [x for x in (l if up else h)[max(0, i - 2):i] if x is not None]
        s = min([s] + q) if up else max([s] + q)
        if (up and l[i] < s) or (not up and h[i] > s):
            up, s, a, e = not up, e, step, (h[i] if not up else l[i])
        elif up and h[i] > e:
            e, a = h[i], min(top, a + step)
        elif not up and l[i] < e:
            e, a = l[i], min(top, a + step)
        out[i] = s
    return out


def vwap(h, l, c, val, v, start: int = 0) -> Col:
    """Sabitlenmiş hacim ağırlıklı ortalama: işlem değeri varsa gerçek, yoksa tipik fiyatla."""
    out: Col = [None] * len(c)
    a = b = 0.0
    for i in range(start, len(c)):
        if c[i] is None or not v[i]:
            out[i] = a / b if b else None
            continue
        a += val[i] if val[i] else (((h[i] or c[i]) + (l[i] or c[i]) + c[i]) / 3) * v[i]
        b += v[i]
        out[i] = a / b
    return out


def linreg(v: Sequence[Num], n: int) -> Tuple[Col, Col]:
    """Son n günün doğrusu: (uç değer, bir günlük eğim)"""
    e: Col = [None] * len(v)
    s: Col = [None] * len(v)
    mx, sx = (n - 1) / 2, n * (n * n - 1) / 12
    for i in range(n - 1, len(v)):
        q = v[i - n + 1:i + 1]
        if None in q:
            continue
        my = sum(q) / n
        b = sum((k - mx) * (y - my) for k, y in enumerate(q)) / sx
        e[i], s[i] = my + b * (n - 1 - mx), b
    return e, s


def pivots(h: float, l: float, c: float) -> dict:
    p = (h + l + c) / 3
    return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + h - l, "S2": p - h + l, "R3": h + 2 * (p - l), "S3": l - 2 * (h - p)}


def swings(h, l, k: int = 5) -> Tuple[List[int], List[int]]:
    """İki yanında k gün boyunca aşılmayan tepe ve dipler."""
    hi, lo = [], []
    for i in range(k, len(h) - k):
        a, b = [x for x in h[i - k:i + k + 1] if x is not None], [x for x in l[i - k:i + k + 1] if x is not None]
        if h[i] is not None and a and h[i] == max(a) and (not hi or i - hi[-1] > k):
            hi.append(i)
        if l[i] is not None and b and l[i] == min(b) and (not lo or i - lo[-1] > k):
            lo.append(i)
    return hi, lo


def cross(a: Sequence[Num], b: Sequence[Num]) -> int:
    """Son çubukta a, b'yi yukarı kestiyse 1, aşağı kestiyse −1."""
    if len(a) < 2 or None in (a[-1], b[-1], a[-2], b[-2]):
        return 0
    return 1 if a[-2] <= b[-2] and a[-1] > b[-1] else -1 if a[-2] >= b[-2] and a[-1] < b[-1] else 0

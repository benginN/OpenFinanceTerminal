"""Hisse ekranlarının hesapları: fiyat sınırı ve seriler, likidite, mevsimsellik, mevduat birikimi, birim çevirisi."""
from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_left, bisect_right
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import UserError
from . import bars, ca, expr, inst, market, quotes, series, stats, surum

# --- fiyat adımı ve günlük sınır --------------------------------------------------------------------------
LIMIT_DAY = 20200313     # günlük sınır bu tarihte %20'den %10'a indi; bültenlerdeki en büyük hareketlerden doğrulandı
STEPS = ((20, 0.01), (50, 0.02), (100, 0.05), (250, 0.1), (500, 0.25), (1000, 0.5), (2500, 1.0))


def tick(p: float) -> float:
    """Pay piyasasında o fiyattaki en küçük adım."""
    return next((t for a, t in STEPS if p < a), 2.5)


def limits(base: float, rate: float = 0.10) -> Tuple[float, float]:
    """(taban, tavan): baz fiyatın ± sınırı, adıma içeri doğru yuvarlanmış."""
    lo, hi = base * (1 - rate), base * (1 + rate)
    a, b = tick(lo), tick(hi)
    return round(math.ceil(lo / a - 1e-6) * a, 4), round(math.floor(hi / b + 1e-6) * b, 4)


def ladder(base: float, n: int = 10) -> List[tuple]:
    """Üst üste tavan ya da taban olursa fiyat: [(gün, tavan, tavan %, taban, taban %)]"""
    up = dn = base
    out = []
    for i in range(1, n + 1):
        up, dn = limits(up)[1], limits(dn)[0]
        out.append((i, up, (up / base - 1) * 100, dn, (dn / base - 1) * 100))
    return out


def state(h: Optional[float], l: Optional[float], c: Optional[float], base: Optional[float], slack: int = 0) -> Tuple[Optional[int], int]:
    """(kapanış, değme). kapanış: 1 tavan, −1 taban, 0 arada, None belirsiz (fiyat sınırın dışında ya da baz yok).
    değme: 1 tavana değip bozdu, −1 tabana değip döndü. slack: baz fiyatın yuvarlandığı günlerde tanınan adım."""
    if not c or not base:
        return None, 0
    if abs(c / base - 1) > 0.106:
        return None, 0
    if base >= 1 and base * 0.92 < (l or c) <= (h or c) < base * 1.08 and base * 0.92 < c < base * 1.08:
        return 0, 0                      # sınıra yaklaşmamış; 1 TL altında adım kaba olduğu için bu kestirme kullanılmaz
    lo, hi = limits(base)
    a, b = tick(lo) * (slack + 0.01), tick(hi) * (slack + 0.01)
    if c >= hi - b:
        return 1, 0
    if c <= lo + a:
        return -1, 0
    return 0, 1 if h and hi - b <= h <= base * 1.106 else -1 if l and base * 0.894 <= l <= lo + a else 0


def runs(s: Sequence[Optional[int]]) -> List[int]:
    """Her günün serideki sırası: 3 = üst üste üçüncü tavan, −2 = üst üste ikinci taban."""
    out, k = [], 0
    for x in s:
        k = 0 if not x else (k + x if k * x > 0 else x)
        out.append(k)
    return out


def board(since: int, codes: Optional[Sequence[str]] = None) -> Dict[str, dict]:
    """Hisse başına günlük kayıtlar ve sınır durumu: {kod: {d,o,h,l,c,val,adj,s,t,run,odd,first}}

    adj temettü ve bölünme düzeltilmiş kapanış katsayısıdır. odd: fiyatın günlük sınırın dışına çıktığı günler;
    serbest marjlı gün de olabilir, kaydı eksik sermaye işlemi de. İki durumda da istatistiğe katılmaz.
    """
    since = max(since, LIMIT_DAY)
    q = "SELECT id,code,first_d FROM inst WHERE kind='EQ'"
    ids = {i: (c, f) for i, c, f in mdb.tuples(q) if codes is None or c in codes}
    where = "" if codes is None else f" AND b.inst IN ({','.join(str(i) for i in ids) or '0'})"
    got: Dict[int, list] = {}
    for r in mdb.tuples(f"SELECT b.inst,b.d,b.o,b.h,b.l,b.c,b.val,t.prev,t.flags FROM bars b LEFT JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.d>=?{where} ORDER BY b.inst,b.d", since):
        if r[0] in ids:
            got.setdefault(r[0], []).append(r[1:])
    off: Dict[int, int] = {}                # önceki kapanışı eldekiyle uyuşmayan hisse sayısı; çoksa eksik olan bizdeki gündür
    for rs in got.values():
        for a, b in zip(rs, rs[1:]):
            if b[6] and "|" not in (b[7] or "") and abs(b[6] / a[4] - 1) > 0.004:
                off[b[0]] = off.get(b[0], 0) + 1
    out = {}
    for i, rs in got.items():
        code, first = ids[i]
        fx = {d: a * b for d, a, b in ca.factors(code)}
        days = [r[0] for r in rs]
        s, t, odd = [], [], []
        pc = None
        for d, o, h, l, c, val, prev, fl in rs:
            base = prev
            if prev is None or (pc and abs(prev / pc - 1) > 0.004 and "|" not in (fl or "") and off.get(d, 0) < 50):
                base = None                     # bültenin önceki kapanışı eldekiyle uyuşmuyor: o satır güvenilmez
            k = fx.get(d, 1.0)
            a, b = state(h, l, c, base * k if base else None, 1 if k != 1 else 0)
            if base and a is None:
                odd.append(d)
            s.append(a)
            t.append(b)
            pc = c
        out[code] = {"d": days, "o": [r[1] for r in rs], "h": [r[2] for r in rs], "l": [r[3] for r in rs], "c": [r[4] for r in rs], "val": [r[5] or 0.0 for r in rs],
                     "adj": ca.cumulative(code, days, "all") or [1.0] * len(rs), "s": s, "t": t, "run": runs(s), "odd": odd, "first": first}
    return out


def after(b: dict, i: int, n: int) -> Optional[float]:
    """i. günün kapanışından n işlem günü sonraki kapanışa getiri, %. Aradaki sınır dışı gün sonucu geçersiz kılar."""
    j = i + n
    if j >= len(b["c"]) or any(b["s"][k] is None for k in range(i + 1, j + 1)):
        return None
    return (b["c"][j] * b["adj"][j] / (b["c"][i] * b["adj"][i]) - 1) * 100


def streaks(b: dict) -> List[dict]:
    """Tavan ve taban serileri: [{a, b: ilk ve son günün sırası, n: gün sayısı (taban eksi), ret: serinin getirisi, %, open: hâlâ sürüyor mu}]"""
    out = []
    for i, r in enumerate(b["run"]):
        last = i + 1 == len(b["run"])
        if r and (last or b["run"][i + 1] == 0 or b["run"][i + 1] * r < 0):
            a = i - abs(r) + 1
            p = b["c"][a - 1] * b["adj"][a - 1] if a else None
            out.append({"a": a, "b": i, "n": r, "ret": (b["c"][i] * b["adj"][i] / p - 1) * 100 if p else None, "open": last})
    return out


_recent: Tuple[tuple, Dict[str, dict]] = ((), {})


def recent() -> Dict[str, dict]:
    """Bütün hisselerin son 200 takvim günü; yeni bülten gelene kadar bellekte tutulur."""
    global _recent
    k = (surum.rev(),)
    if _recent[0] != k:
        _recent = (k, board(tr.ymd(cal.date() - dt.timedelta(days=200))))
    return _recent[1]


def vol_x(b: dict, i: int, n: int = 20) -> Optional[float]:
    """i. günün hacmi, önceki n günün ortalamasının kaç katı?"""
    if i < n:
        return None
    m = sum(b["val"][i - n:i]) / n
    return b["val"][i] / m if m else None


VOLS = ((0.25, "0,25 katın altı"), (0.75, "0,25 – 0,75 katı"), (1.5, "0,75 – 1,5 katı"), (3.0, "1,5 – 3 katı"), (1e18, "3 katın üstü"))


def limit_study(B: Dict[str, dict], since: int = 0) -> dict:
    """Tavan ve taban kapanışlarından sonra ne oldu? Seri sırasına göre örnek sayısı, ortalama, medyan, artı oranı.
    Anahtarlar: T1…T5, A1…A5 (üst üste kaçıncı tavan ya da taban), TV0…TV4, AV0…AV4 (o günün hacmi önceki 20 günün kaç katı), TK, AK (gün boyu tek fiyatta).
    Karşılaştırma için aynı dönemde bütün hisselerin sıradan günleri de ölçülür."""
    g: Dict[str, Dict[str, list]] = {}
    base: Dict[str, List[float]] = {"r1": [0.0, 0, 0], "r5": [0.0, 0, 0], "r20": [0.0, 0, 0]}
    cnt: Dict[int, List[int]] = {}
    for b in B.values():
        n = len(b["d"])
        x = [c * k for c, k in zip(b["c"], b["adj"])]
        ok = [0]                              # ok[j] − ok[i]: aradaki belirsiz gün sayısı
        for v in b["s"]:
            ok.append(ok[-1] + (v is None))
        for i in range(n):
            s = b["s"][i]
            d = b["d"][i]
            if s:
                q = cnt.setdefault(d, [0, 0])
                q[0 if s > 0 else 1] += 1
            if d < since or s is None:
                continue
            for k, m in (("r1", 1), ("r5", 5), ("r20", 20)):
                if i + m < n and ok[i + m + 1] == ok[i + 1]:
                    r = (x[i + m] / x[i] - 1) * 100
                    q = base[k]
                    q[0] += r
                    q[1] += 1
                    q[2] += r > 0
            if not s or i + 1 >= n or b["s"][i + 1] is None:
                continue
            run = b["run"][i]
            z = "T" if run > 0 else "A"
            keys = [z + (str(abs(run)) if abs(run) < 5 else "5")]
            w = vol_x(b, i)
            if w is not None:
                keys.append(z + "V%d" % next(j for j, (lim, _) in enumerate(VOLS) if w < lim))
            if b["h"][i] and b["h"][i] == b["l"][i]:
                keys.append(z + "K")
            r = {"r1": (x[i + 1] / x[i] - 1) * 100, "again": 1.0 if b["s"][i + 1] == s else 0.0}
            o = b["o"][i + 1]
            if o:
                o *= b["adj"][i + 1]
                r["gap"] = (o / x[i] - 1) * 100
                if i + 5 < n and ok[i + 6] == ok[i + 1]:
                    r["o5"] = (x[i + 5] / o - 1) * 100
            for k, m in (("r5", 5), ("r20", 20)):
                if i + m < n and ok[i + m + 1] == ok[i + 1]:
                    r[k] = (x[i + m] / x[i] - 1) * 100
            for key in keys:
                e = g.setdefault(key, {"r1": [], "gap": [], "o5": [], "r5": [], "r20": [], "again": []})
                for k, a in r.items():
                    e[k].append(a)
    out = {"g": {}, "base": {}, "days": sorted([d, a, b] for d, (a, b) in cnt.items())}
    for key, e in g.items():
        z = {"n": len(e["r1"]), "again": 100 * stats.mean(e["again"]) if e["again"] else None}
        for k in ("r1", "gap", "o5", "r5", "r20"):
            v = e[k]
            if v:
                z[k] = stats.mean(v)
                z[k + "m"] = stats.median(v)
                z[k + "u"] = 100 * sum(1 for a in v if a > 0) / len(v)
                z[k + "n"] = len(v)
        out["g"][key] = z
    for k, (a, n, u) in base.items():
        out["base"][k] = {"avg": a / n if n else None, "up": 100 * u / n if n else None, "n": n}
    return out


# --- likidite -------------------------------------------------------------------------------------------------
def illiq(c: Sequence[Optional[float]], val: Sequence[Optional[float]]) -> List[Optional[float]]:
    """Gün gün |getiri| ÷ işlem hacmi: 1 milyon TL başına baz puan."""
    return [None] + [abs(c[i] / c[i - 1] - 1) * 1e4 / (val[i] / 1e6) if c[i] and c[i - 1] and val[i] else None for i in range(1, len(c))]


def amihud(c: Sequence[Optional[float]], val: Sequence[Optional[float]]) -> Optional[float]:
    """Amihud ölçüsü: 1 milyon TL'lik işlem başına ortalama mutlak getiri, baz puan."""
    v = [x for x in illiq(c, val) if x is not None]
    return stats.mean(v) if len(v) >= 10 else None


def rolling_mean(v: Sequence[Optional[float]], n: int, need: float = 0.6) -> List[Optional[float]]:
    """Son n değerin ortalaması; dolu gün oranı need altındaysa boş."""
    return [x / 100 if x is not None else None for x in rolling_ratio(v, [1.0] * len(v), n, need)]


def exit_days(size: float, adv: Optional[float], share: float) -> Optional[float]:
    """Pozisyonun, günlük tutarın share yüzdesi kadar işlem yaparak kapanacağı gün sayısı."""
    return size / (adv * share / 100) if adv and share > 0 else None


def impact(size: float, adv: Optional[float], vol: Optional[float]) -> Optional[float]:
    """Karekök kuralı: fiyat etkisi ≈ günlük oynaklık × √(büyüklük ÷ günlük tutar), %. vol yıllık oynaklık, %."""
    return vol / math.sqrt(stats.DAYS) * math.sqrt(size / adv) if adv and vol and size >= 0 else None


def touch() -> Dict[str, Tuple[float, float, float]]:
    """Son görülen alış ve satış kotasyonu: {kod: (alış, satış, zaman)}. Tek taraflı (tavan, taban) ve 5 günden eski olanlar yok."""
    t = cal.now().timestamp()
    return {s[3:]: (b, a, ts) for s, b, a, ts in mdb.tuples("SELECT sym,bid,ask,ts FROM quotes WHERE sym LIKE 'EQ:%' AND bid>0 AND ask>bid") if ts and t - ts < 6 * 86400}


_liq: Tuple[tuple, Dict[str, dict]] = ((), {})


def liquidity() -> Dict[str, dict]:
    """Bütün hisselerin likidite ölçüleri, son bültene göre. Hisse yeni ise ortalama yalnız kendi günleri yettiğinde verilir.

    v5 v20 v60: ortalama günlük hacim (TL); q25: son 60 günün alt çeyreği; am: Amihud, 60 gün; tr20: günlük işlem sayısı; size: hacim ÷ işlem sayısı;
    op cl bl: açılış seansı, kapanış seansı ve özel işlem bildiriminin 20 günlük hacimdeki payı, %; free: fiili dolaşımın değeri; turn: günlük devir hızı, %.
    """
    global _liq
    P = market.panel(260)
    if _liq[0] == (P.days[-1], len(P.C)):
        return _liq[1]
    q = quotes.market()
    d20 = P.days[-20] if len(P.days) >= 20 else P.days[0]
    X = {r[0]: r[1:] for r in mdb.tuples("SELECT i.code,SUM(t.trades),SUM(CASE WHEN t.trades>0 THEN b.val END),SUM(t.open_val),SUM(t.close_val),SUM(t.block_val),SUM(b.val) FROM bars b JOIN inst i ON i.id=b.inst AND i.kind='EQ' JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.d>=? GROUP BY i.code", d20)}
    out = {}
    for c, C in P.C.items():
        i0 = next((i for i, x in enumerate(C) if x is not None), None)
        if i0 is None or next((i for i in range(len(C) - 1, -1, -1) if C[i] is not None), 0) < len(C) - 20:
            continue                       # son 20 işlem gününde hiç işlem görmemiş
        v = [x or 0.0 for x in P.V[c][i0:]]
        z: dict = {"n": len(v), "last": v[-1]}
        for m in (5, 20, 60):
            z[f"v{m}"] = sum(v[-m:]) / m if len(v) >= m else None
        z["q25"] = stats.quantile(v[-60:], 0.25) if len(v) >= 60 else None
        z["am"] = amihud(P.T[c][-61:], P.V[c][-61:])
        t = X.get(c)
        if t and t[0]:
            k = min(20, len(v))
            z["tr20"], z["size"] = t[0] / k, t[1] / t[0]
            if t[5]:
                z["op"], z["cl"], z["bl"] = ((t[j] or 0) / t[5] * 100 for j in (2, 3, 4))
        px, f = (q.get(c) or {}).get("px") or C[-1], ((q.get(c) or {}).get("extra") or {}).get("free_shares")
        z["px"], z["tick"] = px, tick(px) / px * 100 if px else None
        z["free"] = f * px if f and px else None
        z["turn"] = z["v20"] / z["free"] * 100 if z["free"] and z["v20"] is not None else None
        out[c] = z
    _liq = ((P.days[-1], len(P.C)), out)
    return out


def week_share(days: Sequence[int], v: Sequence[Optional[float]]) -> Tuple[List[float], int]:
    """Beş işlem günü olan haftalarda, haftalık hacmin günlere dağılımı (%): ([pzt … cum], hafta sayısı)"""
    w: Dict[int, Dict[int, float]] = {}
    for d, x in zip(days, v):
        w.setdefault(bars.bucket(d, "W"), {})[tr.to_date(d).weekday()] = x or 0.0
    full = [q for q in w.values() if len(q) == 5 and sum(q.values()) > 0 and all(q.values())]
    if len(full) < 8:
        return [], len(full)
    return [stats.mean([q[k] / sum(q.values()) * 100 for q in full]) for k in range(5)], len(full)


# --- mevsimsellik -----------------------------------------------------------------------------------------------
def month_ends(d: Sequence[int], c: Sequence[Optional[float]]) -> Dict[int, float]:
    out = {}
    for x, v in zip(d, c):
        if v is not None:
            out[x // 100] = v
    return out


def month_returns(d: Sequence[int], c: Sequence[Optional[float]], bad: Sequence[int] = ()) -> Dict[int, Optional[float]]:
    """{YYYYAA: getiri %}: önceki ayın son kapanışından o ayın son kapanışına. Önceki ay yoksa ya da ay içinde güvenilmez gün varsa None."""
    m = month_ends(d, c)
    b = {x // 100 for x in bad}
    out: Dict[int, Optional[float]] = {}
    for ym in sorted(m):
        p = ym - 1 if ym % 100 > 1 else ym - 89
        out[ym] = (m[ym] / m[p] - 1) * 100 if m.get(p) and ym not in b else None
    return out


def year_returns(d: Sequence[int], c: Sequence[Optional[float]], bad: Sequence[int] = ()) -> Dict[int, Optional[float]]:
    """{yıl: getiri %}: önceki yılın son kapanışına göre."""
    m: Dict[int, float] = {}
    for x, v in zip(d, c):
        if v is not None:
            m[x // 10000] = v
    b = {x // 10000 for x in bad}
    return {y: (m[y] / m[y - 1] - 1) * 100 if m.get(y - 1) and y not in b else None for y in sorted(m)}


def welch(a: Sequence[float], b: Sequence[float]) -> Tuple[Optional[float], float]:
    """İki örneğin ortalama farkının t değeri ve serbestlik derecesi; oynaklıkları eşit sayılmaz (Welch)."""
    if len(a) < 3 or len(b) < 3:
        return None, 0.0
    x, y = stats.std(a) ** 2 / len(a), stats.std(b) ** 2 / len(b)
    if not x + y:
        return None, 0.0
    return (stats.mean(a) - stats.mean(b)) / math.sqrt(x + y), (x + y) ** 2 / (x * x / (len(a) - 1) + y * y / (len(b) - 1))


def tcrit(df: float, tests: int = 1) -> float:
    """İki yanlı %5 düzeyinde t eşiği (Cornish–Fisher yaklaşımı); tests: aynı anda bakılan grup sayısı (Bonferroni)."""
    lo, hi, p = 0.0, 10.0, 1 - 0.025 / max(1, tests)
    z = 0.0
    for _ in range(60):
        z = (lo + hi) / 2
        lo, hi = (z, hi) if stats.cdf(z) < p else (lo, z)
    f = max(1.0, df)
    return z + (z ** 3 + z) / (4 * f) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * f * f)


def group_stats(v: Sequence[float], rest: Sequence[float], tests: int = 1) -> dict:
    """Bir grubun özeti ve geri kalandan farkının anlamlılığı. sig: 2 çoklu karşılaştırmaya da dayanır, 1 yalnız tek başına, 0 değil."""
    if not v:
        return {"n": 0}
    t, df = welch(v, rest)
    k = tcrit(df, tests) if t is not None else None
    return {"n": len(v), "avg": stats.mean(v), "med": stats.median(v), "up": 100 * sum(1 for x in v if x > 0) / len(v), "best": max(v), "worst": min(v), "diff": stats.mean(v) - stats.mean(rest) if rest else None, "t": t, "crit": k,
            "sig": 0 if t is None else 2 if abs(t) > k else 1 if abs(t) > tcrit(df) else 0}


def year_path(d: Sequence[int], c: Sequence[Optional[float]], years: Sequence[int], bad: Sequence[int] = ()) -> Tuple[List[int], List[float], List[float]]:
    """Yıl içi ortalama yol: her tam yılın önceki yıl sonuna göre birikimli getirisi, takvim gününe göre ortalanır.
    Dönen: (AAGG listesi, ortalama %, medyan %)"""
    m: Dict[int, List[Tuple[int, float]]] = {}
    for x, v in zip(d, c):
        if v is not None:
            m.setdefault(x // 10000, []).append((x % 10000, v))
    b = {x // 10000 for x in bad}
    use = [y for y in years if y in m and m.get(y - 1) and y not in b]
    keys = [mo * 100 + g for mo in range(1, 13) for g in range(1, (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[mo - 1] + 1)]
    cols = []
    for y in use:
        p0 = m[y - 1][-1][1]
        i, last, q, col = 0, p0, m[y], []
        for k in keys:
            while i < len(q) and q[i][0] <= k:
                last = q[i][1]
                i += 1
            col.append((last / p0 - 1) * 100)
        cols.append(col)
    if not cols:
        return [], [], []
    return keys, [stats.mean([q[i] for q in cols]) for i in range(len(keys))], [stats.median([q[i] for q in cols]) for i in range(len(keys))]


def day_groups(d: Sequence[int], c: Sequence[Optional[float]], bad: Sequence[int] = ()) -> Tuple[List[Tuple[int, float]], Dict[str, List[float]]]:
    """Günlük getiriler ve takvim etkisi grupları: haftanın günü, ay dönümü, uzun tatil öncesi ve sonrası."""
    q = [(x, v) for x, v in zip(d, c) if v is not None]
    b = set(bad)
    r = [(q[i][0], (q[i][1] / q[i - 1][1] - 1) * 100) for i in range(1, len(q)) if q[i][0] not in b]
    days = [x for x, _ in q]
    pos = {x: i for i, x in enumerate(days)}
    g: Dict[str, List[float]] = {}
    for x, v in r:
        i = pos[x]
        dx = tr.to_date(x)
        g.setdefault("g%d" % dx.weekday(), []).append(v)
        first = next((k for k in range(1, 4) if i - k < 0 or days[i - k] // 100 != x // 100), 0)      # ayın ilk 3 işlem günü
        last = i + 1 < len(days) and days[i + 1] // 100 != x // 100
        g.setdefault("donum" if first or last else "orta", []).append(v)
        if i + 1 < len(days) and (tr.to_date(days[i + 1]) - dx).days > 4:         # arada en az 4 kapalı gün: bayram tatili
            g.setdefault("once", []).append(v)
        if (dx - tr.to_date(days[i - 1])).days > 4:
            g.setdefault("sonra", []).append(v)
    return r, g


# --- birikim endeksleri ve birim çevirisi -----------------------------------------------------------------------
def accrue(d: Sequence[int], rate: Sequence[float]) -> List[float]:
    """Gecelik basit faizin (yıllık %, 365 gün) her gün yeniden yatırıldığı endeks; ilk gün 100."""
    out = [100.0]
    for i in range(1, len(d)):
        n = (tr.to_date(d[i]) - tr.to_date(d[i - 1])).days
        out.append(out[-1] * (1 + rate[i - 1] * n / 36500))
    return out


def _cross(own: str, ccy: str, first: int) -> Optional[Callable[[int], Optional[float]]]:
    """1 birim own kaç ccy eder? Dolar üzerinden çapraz; bulunamazsa None."""
    if own == ccy:
        return lambda d: 1.0

    def usd(x: str):                     # 1 birim x kaç dolar
        if x == "USD":
            return lambda d: 1.0
        for code, k in ((x + "USD", 1), ("USD" + x, -1)):
            if inst.get("FX:" + code):
                h = bars.hist("FX:" + code, max(0, first - 200))
                f = bars.asof(h["d"], h["c"])
                return lambda d, f=f, k=k: None if not f(d) else f(d) ** k
        return None
    a, b = usd(own), usd(ccy)
    if not a or not b:
        return None
    return lambda d: None if a(d) is None or not b(d) else a(d) / b(d)


def in_unit(h: Dict[str, list], own: str, ccy: str) -> Dict[str, list]:
    """Seriyi TRY, USD, EUR, ALTIN (gram) ya da REEL (ülkenin parası, bugünkü alım gücüyle) birimine taşır. Altına çevrilen yabancı para önce TL olur."""
    ccy = "TRY" if ccy == "TL" else ccy
    if not h["d"] or not ccy or ccy == own:
        return h
    if ccy == "ALTIN" and own != "TRY":
        h, own = in_unit(h, own, "TRY"), "TRY"
        if not h["d"]:
            return h
    if (own, ccy) in (("TRY", "USD"), ("TRY", "EUR"), ("TRY", "ALTIN"), ("USD", "TRY"), ("EUR", "TRY")) or ccy == "REEL":
        return bars.convert(h, own, ccy)
    f = _cross(own, ccy, h["d"][0])
    if f is None:
        raise UserError(f"{own} serisi {ccy} birimine çevrilemiyor")
    k = [f(d) for d in h["d"]]
    keep = [i for i, x in enumerate(k) if x]
    return {a: [None if v[i] is None else v[i] * k[i] if a in ("o", "h", "l", "c", "val") else v[i] for i in keep] for a, v in h.items()}


MONEY = {"MAC:TLREF": "TLREF birikimi", "MAC:MEVDUAT3A": "Mevduat (3 aya kadar, brüt)", "MAC:TUFE": "Enflasyon (TÜFE)"}
YERLI = ("ENF", "FAIZ")                # ENF:DEU o ülkenin fiyat düzeyi, FAIZ:DEU politika faiziyle birikim; Türkiye'nin kendi serileri MONEY'dedir


def birikim(sym: str) -> bool:
    """Fiyatı değil birikimi olan satır: faiz ya da enflasyon."""
    return sym in MONEY or sym.split(":")[0] in YERLI


def _col(d: Sequence[int], c: Sequence[Optional[float]]) -> Dict[str, list]:
    n = [None] * len(d)
    return {"d": list(d), "o": n, "h": n, "l": n, "c": list(c), "v": n, "val": n}


def money(sym: str, start: int, end: int = 99999999) -> Tuple[Dict[str, list], str]:
    """Faiz ve fiyat düzeyi serilerinin getiri endeksi: TLREF gecelik birikim, 3 aya kadar vadeli mevduat, TÜFE; öteki ülkelerde REEL'in fiyat düzeyi ve politika faizi birikimi."""
    t = cal.today()
    k, _, u = sym.partition(":")
    if k in YERLI:
        from . import reel
        d, v = reel.faiz(u) if k == "FAIZ" else ([], [])
        g, z = tr.to_date(max(start, d[0] if d else 19900101)), tr.to_date(min(end, t))
        grid = [tr.ymd(g + dt.timedelta(days=i)) for i in range((z - g).days + 1) if (g + dt.timedelta(days=i)).weekday() < 5]
        f = reel.ara(d, v) if k == "FAIZ" else reel.olcu(u).f
        return _slice(_col(grid, [f(x) for x in grid]), start, end), ""
    if sym == "MAC:TLREF":
        d, v = series.maybe("TLREF")
        return _slice(_col(d, accrue(d, v)), start, end), "TLREF her gün yeniden yatırılmış sayılır"
    grid = [x for x in cal.trading_days(max(start, 20020201), min(end, t))]
    if sym == "MAC:TUFE":
        f = series.cpi_daily()
        v = [f(x) for x in grid]
        return _slice(_col(grid, v), start, end), "Ay sonları arasında üstel ara değer; açıklanmamış ay son bilinen hızla uzatılır"
    d, v = series.maybe(sym.split(":")[1])
    at = dict(zip(*series.deposit(d, v, t)))
    return _slice(_col(grid, [at.get(x) for x in grid]), start, end), f"Haftalık ortalama faizle {series.TERM} günlük vadeler; vergi düşülmedi"


def _slice(h: Dict[str, list], start: int, end: int) -> Dict[str, list]:
    keep = [i for i, d in enumerate(h["d"]) if start <= d <= end and h["c"][i] is not None]
    return {k: [v[i] for i in keep] for k, v in h.items()}


def long(sym: str, start: int = 0, end: int = 99999999, adj: str = "split") -> Tuple[Dict[str, list], int]:
    """Günlük geçmiş ve önüne eklenen haftalık kapanışlar. Dönen: (seri, günlük verinin başladığı gün; haftalık yoksa 0).

    Kaynak haftalık mumu haftanın pazar günüyle tarihliyor; kapanış o haftanın cumasına aittir, günü buna göre düzeltilir.
    """
    h = bars.hist(sym, start, end, adj=adj)
    r = None if expr.is_expr(sym) else inst.find(sym)
    if not r or r["kind"] not in inst.WORLD or (h["d"] and h["d"][0] <= start):
        return h, 0
    first = h["d"][0] if h["d"] else end + 1
    if r["kind"] in inst.FOREIGN:                                   # haftalık bölüm de günlükle aynı biçimde düzeltilir; yoksa ek yerinde olmayan bir düşüş çıkar
        g = bars.long_hist(r["sym"], start, adj=adj)[0]
        n = bisect_right(g["d"], end)
        return {k: v[:n] for k, v in g.items()}, first if n and g["d"][0] < first else 0
    old = []
    for x in mdb.tuples("SELECT d,o,h,l,c,v,val FROM wbars WHERE inst=? AND d<? ORDER BY d", r["id"], min(first, end + 1)):
        t = tr.to_date(x[0])
        d = tr.ymd(t + dt.timedelta(days=5)) if t.weekday() == 6 else x[0]
        if start <= d < first and d <= end:
            old.append((d, *x[1:]))
    if not old:
        return h, 0
    return {k: list(v) + h[k] for k, v in zip(bars.KEYS, zip(*old))}, first


def worth(sym: str, start: int = 0, end: int = 99999999, ccy: str = "", adj: str = "all") -> Tuple[Dict[str, list], int]:
    """Getiri karşılaştırmasında kullanılan seri: temettü dahil fiyat, istenen birimde. Faiz ve TÜFE serileri birikim endeksine döner.
    İkinci değer: günlük verinin başladığı gün (öncesi haftalık), hepsi günlükse 0."""
    if birikim(sym):
        from . import reel
        return in_unit(money(sym, start, end)[0], "TRY" if sym in MONEY else reel.para(sym.partition(":")[2]), ccy), 0
    h, first = long(sym, start, end, adj)
    r = None if expr.is_expr(sym) else inst.find(sym)
    if r is None or r["kind"] in ("RT", "MAC"):
        return h, first                   # getiri oranı ve ifadenin para birimi yoktur
    return in_unit(h, r["ccy"] or "TRY", ccy), first


def gap_days(d: Sequence[int]) -> List[int]:
    """Bir önceki satırı önceki işlem günü olmayan günler: hisse kapalıydı ya da bülten eksik. O satırın değişimi günlük değildir."""
    return [b for a, b in zip(d, d[1:]) if a < cal.prev_trading_day(b)]


def odd_days(code: str, start: int = 0) -> List[int]:
    """Kapanışın günlük sınırın dışına taştığı günler (13.03.2020 öncesi için %20). Arada depoda bülteni olmayan gün varsa sayılmaz:
    o satırdaki değişim birkaç günlüktür, fiyatın kendisi doğrudur."""
    i = inst.iid("EQ:" + code)
    rs = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=? ORDER BY d", i, max(0, start - 100)) if i else []
    if len(rs) < 2:
        return []
    d = [r[0] for r in rs]
    k = ca.cumulative(code, d, "all") or [1.0] * len(d)
    x = [r[1] * a for r, a in zip(rs, k)]
    out = [j for j in range(1, len(d)) if d[j] >= start and abs(x[j] / x[j - 1] - 1) > (0.106 if d[j] >= LIMIT_DAY else 0.212)]
    return [d[j] for j in out if mdb.val("SELECT 1 FROM files WHERE src='thb' AND status='ok' AND d=?", cal.prev_trading_day(d[j]))]


# --- gün gün piyasa toplamları -----------------------------------------------------------------------------------
def daily(key: str, sql: str) -> List[list]:
    """Bütün geçmişi bir kez hesaplanıp saklanan günlük toplamlar; sonra yalnız yeni günler okunur.
    sql tek ? alır: o günden sonrası. Eski bir gün sonradan tamamlandıysa ya da yeniden okunduysa o günden başlayarak yenilenir."""
    x = cache.read(key)
    rows = x[0]["rows"] if x and isinstance(x[0], dict) else []
    old = len(rows)
    lo = mdb.val("SELECT MIN(d) FROM files WHERE src='thb' AND status='ok' AND d<=? AND fetched>=?", rows[-1][0], x[1] - 60) if rows else None
    if lo:                                            # 60 sn pay: hesap sürerken yazılan gün de yeniden okunsun
        rows = [r for r in rows if r[0] < lo]
    new = [list(r) for r in mdb.tuples(sql, rows[-1][0] if rows else 0)]
    if new or len(rows) != old:
        rows += new
        cache.write(key, {"rows": rows}, "Borsa İstanbul", tr.iso(rows[-1][0]) if rows else "")
    return rows


def gaps(d: Sequence[int], on: Sequence[bool], n: int = 10) -> List[Tuple[int, int, int]]:
    """on'un en az n gün boyunca kapalı kaldığı aralıklar: [(ilk gün, son gün, gün sayısı)]"""
    out, a = [], None
    for i, x in enumerate(list(on) + [True]):
        if not x and a is None:
            a = i
        elif x and a is not None:
            if i - a >= n:
                out.append((d[a], d[i - 1], i - a))
            a = None
    return out


def pct_rank(v: Optional[float], pool: Sequence[Optional[float]]) -> Optional[float]:
    """v'nin havuzdaki yüzdelik yeri: 0 en düşük, 100 en yüksek."""
    q = sorted(x for x in pool if x is not None)
    if v is None or len(q) < 10:
        return None
    return stats.rank_pct(v, q)


SHORT_BACK = 900          # açığa satış yüzdeliğinde en çok bu kadar takvim günü geriye bakılır


def short_pool(d: Sequence[int], share: Sequence[Optional[float]], n: int, m: int = 250) -> List[float]:
    """n. günden önceki son m verili günün payları. Yüzdelik yeri her ekranda bu havuzla hesaplanır; veri boşlukları atlanır."""
    j0 = bisect_left(d, tr.ymd(tr.to_date(d[n]) - dt.timedelta(days=SHORT_BACK)))
    return [share[j] for j in range(j0, n) if share[j] is not None][-m:]


def rolling_ratio(a: Sequence[Optional[float]], b: Sequence[Optional[float]], n: int, need: float = 0.6) -> List[Optional[float]]:
    """Son n günün toplam a ÷ toplam b oranı, %. Günlerin yarıdan çoğunda a yoksa boş."""
    out: List[Optional[float]] = []
    sa = sb = 0.0
    k = 0
    for i in range(len(a)):
        if a[i] is not None and b[i]:
            sa, sb, k = sa + a[i], sb + b[i], k + 1
        if i >= n and a[i - n] is not None and b[i - n]:
            sa, sb, k = sa - a[i - n], sb - b[i - n], k - 1
        out.append(sa / sb * 100 if i >= n - 1 and k >= n * need and sb > 0 else None)
    return out


# --- yabancı payı -------------------------------------------------------------------------------------------------
def distinct_days(raw: Dict[int, dict]) -> Tuple[List[int], List[Tuple[int, int]]]:
    """Kaynak bazen istenen gün yerine eski bir günün verisini döndürüyor. Yakın geçmişteki bir günle yarıdan çoğu birebir aynı olan gözlem atlanır.
    Dönen: (kullanılan günler, [(atlanan gün, aynısı olduğu gün)])"""
    keep: List[int] = []
    out: List[Tuple[int, int]] = []
    for d in sorted(raw):
        same = next((k for k in keep[-6:] if len(raw[d]) > 20 and sum(1 for c, r in raw[d].items() if r and raw[k].get(c) == r) > 0.5 * len(raw[d])), None)
        if same:
            out.append((d, same))
        else:
            keep.append(d)
    return keep, out


class Foreign:
    """Yabancı payı gözlemleri. R oran (%), P bölünme düzeltilmiş kapanış, T temettü dahil kapanış, F bugünkü fiili dolaşım (adet).

    Ağırlık ve tutar hesabı fiili dolaşımın dönem boyunca bugünküyle aynı kaldığını varsayar; geçmiş dolaşım verisi yok.
    """

    JUMP = 15.0          # tek adımda bundan büyük değişim alım satım değil: blok devir ya da sınıflama değişikliği

    def __init__(self):
        raw: Dict[int, dict] = {}
        for c, d, r in mdb.tuples("SELECT code,d,ratio FROM yab WHERE ratio IS NOT NULL"):
            raw.setdefault(d, {})[c] = r
        self.days, self.skipped = distinct_days(raw)
        n = len(self.days)
        self.R: Dict[str, list] = {}
        for i, d in enumerate(self.days):
            for c, r in raw[d].items():
                self.R.setdefault(c, [None] * n)[i] = r
        span = (tr.to_date(self.days[-1]) - tr.to_date(self.days[0])).days if n else 0
        p = market.panel(max(520, int(span * 0.72)))
        ix = [p.idx(d) for d in self.days]
        fill = lambda v: [None if i < 0 else next((v[j] for j in range(i, max(-1, i - 8), -1) if v[j] is not None), None) for i in ix]
        self.P = {c: fill(p.C[c]) for c in self.R if c in p.C}
        self.T = {c: fill(p.T[c]) for c in self.R if c in p.T}
        self.X = fill(market.bench_col(p))
        q = quotes.market()
        self.F = {c: (q[c].get("extra") or {}).get("free_shares") for c in self.R if c in q}

    def back(self, d: int) -> Optional[int]:
        """O gün ya da öncesindeki gözlemin sırası; en çok 12 gün eski."""
        i = bisect_right(self.days, d) - 1
        return i if i >= 0 and (tr.to_date(d) - tr.to_date(self.days[i])).days <= 12 else None

    def cap(self, c: str, i: int) -> Optional[float]:
        f, p = self.F.get(c), (self.P.get(c) or [None] * (i + 1))[i]
        return f * p if f and p else None

    def avg(self, codes: Sequence[str], i: int) -> Optional[float]:
        """Fiili dolaşımdaki değerle ağırlıklı oran, %."""
        a = b = 0.0
        for c in codes:
            r, w = (self.R.get(c) or [None] * (i + 1))[i], self.cap(c, i)
            if r is not None and w:
                a, b = a + r * w, b + w
        return a / b if b else None

    def held(self, codes: Sequence[str], i: int) -> Optional[float]:
        """Yabancıdaki payların değeri, TL (kestirim)."""
        v = [self.R[c][i] / 100 * self.cap(c, i) for c in codes if c in self.R and self.R[c][i] is not None and self.cap(c, i)]
        return sum(v) if v else None

    def flow(self, c: str, i: int, j: int) -> Optional[float]:
        """i ile j arasında yabancının net alımı, TL (kestirim): oran değişimi × fiili dolaşım × dönemin ortalama fiyatı."""
        r, p, f = self.R.get(c), self.P.get(c), self.F.get(c)
        if not r or not p or not f or r[i] is None or r[j] is None:
            return None
        out, k = 0.0, i
        for m in range(i + 1, j + 1):
            if r[m] is None or p[m] is None or p[k] is None:
                continue
            if abs(r[m] - r[k]) <= self.JUMP:
                out += (r[m] - r[k]) / 100 * f * (p[m] + p[k]) / 2
            k = m
        return out

    def jumps(self, c: str) -> List[Tuple[int, float, float]]:
        """Oranın tek adımda sıçradığı günler: [(gün, önce, sonra)]"""
        q = [(d, r) for d, r in zip(self.days, self.R.get(c) or []) if r is not None]
        return [(b, x, y) for (_, x), (b, y) in zip(q, q[1:]) if abs(y - x) > self.JUMP]

    def weeks(self) -> List[int]:
        """Her haftanın son gözlemi."""
        d = self.days
        return [i for i in range(len(d)) if i + 1 == len(d) or bars.bucket(d[i], "W") != bars.bucket(d[i + 1], "W")]


_foreign: Tuple[tuple, Optional[Foreign]] = ((), None)


def foreign() -> Foreign:
    global _foreign
    k = (mdb.val("SELECT COUNT(*) FROM yab", default=0), surum.rev())
    if _foreign[0] != k or _foreign[1] is None:
        _foreign = (k, Foreign())
    return _foreign[1]


# --- açığa satış --------------------------------------------------------------------------------------------------
SHORT_SQL = """SELECT b.d, SUM(t.ss_val), SUM(CASE WHEN t.ss_val>0 THEN b.val END), SUM(b.val), COUNT(t.ss_val)
  FROM bars b JOIN inst i ON i.id=b.inst AND i.kind='EQ' JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.d>? GROUP BY b.d ORDER BY b.d"""


def short_market() -> List[list]:
    """Gün gün piyasa: [gün, açığa satış tutarı, o hisselerin işlem hacmi, bütün hisselerin hacmi, açığa satış olan hisse sayısı]"""
    return daily("hisse.aciga", SHORT_SQL)


def zero_fill(ss: Sequence[Optional[float]], on: Sequence[bool], reach: int = 10, tail: int = 3) -> List[Optional[float]]:
    """Depo sıfırı da boş saklıyor. Piyasada açığa satış verisi olan günlerde hissenin kendi kayıtları arasında kalan kısa boşluk sıfır sayılır;
    uzun boşlukta hisse açığa satışa kapalı olabilir, bu yüzden boş kalır."""
    out, last, i, n = list(ss), None, 0, len(ss)
    while i < n:
        if out[i] is not None:
            last, i = i, i + 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        if last is not None and all(on[i:j]) and j - i <= (reach if j < n else tail):
            out[i:j] = [0.0] * (j - i)
        i = j
    return out


def shorts(ids: Sequence[int], since: int = 0) -> Dict[int, dict]:
    """Hisse başına açığa satış serileri: {inst: {d, c, val, ss, share (%), off (ortalama açığa satış fiyatı ÷ kapanış − 1, %), avgoff (AOF'ye göre)}}"""
    if not ids:
        return {}
    live = {r[0] for r in short_market() if r[4] >= 20}
    got: Dict[int, list] = {}
    for r in mdb.tuples(f"SELECT b.inst,b.d,b.c,b.val,t.ss_val,t.ss_vol,t.vwap FROM bars b JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.inst IN ({','.join(str(int(i)) for i in ids)}) AND b.d>=? ORDER BY b.inst,b.d", since):
        got.setdefault(r[0], []).append(r[1:])
    out = {}
    for i, rs in got.items():
        d = [r[0] for r in rs]
        ss = zero_fill([r[3] for r in rs], [x in live for x in d])
        px = [r[3] / r[4] if r[3] and r[4] else None for r in rs]
        out[i] = {"d": d, "c": [r[1] for r in rs], "val": [r[2] for r in rs], "ss": ss, "px": px, "vwap": [r[5] for r in rs],
                  "share": [a / r[2] * 100 if a is not None and r[2] else None for a, r in zip(ss, rs)],
                  "off": [(a / r[1] - 1) * 100 if a and r[1] else None for a, r in zip(px, rs)],
                  "avgoff": [(a / r[5] - 1) * 100 if a and r[5] else None for a, r in zip(px, rs)]}
    return out


def after_groups(d: Sequence[int], sig: Sequence[Optional[float]], x: Sequence[Optional[float]], b: Sequence[Optional[float]], k: int = 5, skip: Sequence[int] = ()) -> List[dict]:
    """Bir göstergenin değerine göre günler k eşit gruba ayrılır; o gün, ertesi gün ve sonraki 5 günde kıstasa göre getiri, %.
    test: ertesi gün getirisinin öteki gruplardan farkı (Welch, Bonferroni)."""
    n = len(d)
    bad = set(skip)

    def r(i: int, j: int) -> Optional[float]:
        if i < 0 or j >= n or not (x[i] and x[j] and b[i] and b[j]) or any(d[m] in bad for m in range(i + 1, j + 1)):
            return None
        return (x[j] / x[i] / (b[j] / b[i]) - 1) * 100
    q = sorted((sig[i], i) for i in range(n) if sig[i] is not None and r(i, i + 1) is not None)
    if len(q) < 20 * k:
        return []
    out, nxt = [], []
    for g in range(k):
        part = q[g * len(q) // k:(g + 1) * len(q) // k]
        ix = [i for _, i in part]
        v0, v1, v5 = [r(i - 1, i) for i in ix], [r(i, i + 1) for i in ix], [r(i, i + 5) for i in ix]
        v0, v5 = [v for v in v0 if v is not None], [v for v in v5 if v is not None]
        nxt.append(v1)
        out.append({"lo": part[0][0], "hi": part[-1][0], "n": len(ix), "r0": stats.mean(v0) if v0 else None, "r1": stats.mean(v1), "r5": stats.mean(v5) if v5 else None})
    for g, z in enumerate(out):
        z["test"] = group_stats(nxt[g], [v for m, w in enumerate(nxt) if m != g for v in w], k)
    return out

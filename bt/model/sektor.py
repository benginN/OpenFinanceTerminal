"""Sektör hesapları: aynı yöntemle endeks, toplulaştırılmış mali tablo, kâr havuzu, geçmiş çarpanlar, duyarlılık."""
from __future__ import annotations

import datetime as dt
from bisect import bisect_right
from typing import Dict, List, Optional, Sequence

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import UserError
from . import bars, ca, fin, inst, market, metrics, surum


def _fin(code: str) -> Optional[fin.Fin]:
    """Depodaki tablolar; hiç yoksa None. Kaynağa gitmez."""
    try:
        return fin.load(code, fetch=False)
    except UserError:
        return None


def members(sector: str) -> List[str]:
    return mdb.col("SELECT code FROM inst WHERE kind='EQ' AND active=1 AND sector=? ORDER BY code", sector)


# --- fiyat ----------------------------------------------------------------------------------------------------
def index(codes: Sequence[str], P: market.Panel, cap: Dict[str, Optional[float]]) -> List[float]:
    """Bugünkü şirketlerin dolaşımdaki değerle ağırlıklı, temettü dahil endeksi (ilk gün 100).
    Ağırlık her gün bir önceki günün değeridir. Borsadan çıkanlar yoktur, bu yüzden geçmişi biraz iyimserdir."""
    xs = []
    for c in codes:
        t = P.T.get(c)
        last = market._last(t) if t else None
        if last and cap.get(c):
            xs.append((cap[c] / last, t))
    out = [100.0]
    for i in range(1, len(P.days)):
        a = b = 0.0
        for k, t in xs:
            if t[i - 1] and t[i]:
                a += k * t[i - 1]
                b += k * t[i]
        out.append(out[-1] * (b / a if a else 1.0))
    return out


# --- mali tablo -------------------------------------------------------------------------------------------------
FLOWS = {"XI_29": ("rev", "ebitda", "net", "cfo", "capex"), "UFRS": ("nii", "fee", "prov", "opex", "net"), "UFRS_K": ("prem", "tech", "net"), "XI_29K": ("rev", "fin_exp", "net")}
STOCKS = {"XI_29": ("eq", "netdebt", "tot_a"), "UFRS": ("eq", "loans", "deposits", "tot_a"), "UFRS_K": ("eq", "tot_a"), "XI_29K": ("eq", "loans", "npl", "tot_a")}


def aggregate(codes: Sequence[str], cap: Dict[str, Optional[float]], n: int = 12, cover: float = 0.85) -> Optional[dict]:
    """Aynı şirketlerin toplamı, son 12 aylık akım ve dönem sonu stok, sabit alım gücüyle (TL).
    Örneklem her çeyrekte aynıdır: bütün dönemleri olan şirketler. Değerin en az `cover` kadarı kalacak en uzun geçmiş seçilir."""
    firm: Dict[str, List[str]] = {}                   # çok paylı şirket bir kez sayılır
    for c in codes:
        firm.setdefault(inst.main_class(c), []).append(c)
    cap = {m: sum(cap.get(c) or 0 for c in cs) for m, cs in firm.items()}
    fs = {}
    for c in firm:
        f = _fin(c)
        if f and f.periods:
            fs[c] = f
    if not fs:
        return None
    w: Dict[str, float] = {}
    for c, f in fs.items():
        w[f.grp] = w.get(f.grp, 0) + (cap.get(c) or 0)
    grp = max(w, key=lambda g: w[g])                  # karışık sektörde ağırlıklı tablo türü
    fs = {c: f for c, f in fs.items() if f.grp == grp and f.off == 0}
    if not fs:
        return None
    tot = sum(cap.get(c) or 0 for c in fs) or 1.0
    last = sorted(f.last for f in fs.values())
    end = max(set(last), key=lambda p: sum((cap.get(c) or 0) for c, f in fs.items() if f.last == p))
    ps = [end]
    while len(ps) < n + 4:
        ps.append(fin.back(ps[-1]))
    have = {c: [f.get("net", p, "ttm", "", p) is not None for p in ps] for c, f in fs.items()}
    m = 0
    for k in range(4, len(ps) + 1):
        if sum(cap.get(c) or 0 for c, h in have.items() if all(h[:k])) / tot >= cover:
            m = k
    if not m:
        return None
    use = [c for c, h in have.items() if all(h[:m])]
    ps = ps[:m][::-1]
    out: Dict[str, List[Optional[float]]] = {}
    parts: Dict[str, Dict[str, Optional[float]]] = {}
    for k in FLOWS[grp] + STOCKS[grp]:
        rows = {c: [fs[c].get(k, p, "ttm", "reel", end) for p in ps] for c in use}
        good = {c: r for c, r in rows.items() if all(x is not None for x in r)}
        if sum(cap.get(c) or 0 for c in good) / tot < cover * 0.9:
            continue
        out[k] = [sum(r[i] for r in good.values()) for i in range(len(ps))]
        parts[k] = {c: r[-1] for c, r in good.items()}
    return {"grp": grp, "periods": ps, "sum": out, "parts": parts, "codes": use, "share": sum(cap.get(c) or 0 for c in use) / tot, "money": end}


def month_ends(years: int) -> List[int]:
    """Her ayın son işlem günü, son gün dahil."""
    t = cal.date()
    ds = surum.days(tr.ymd(dt.date(t.year - years, t.month, 1)))
    out: List[int] = []
    for d in ds:
        if out and out[-1] // 100 == d // 100:
            out[-1] = d
        else:
            out.append(d)
    return out


def multiples(codes: Sequence[str], free: Dict[str, float], years: int = 6, cover: float = 0.75) -> List[dict]:
    """Ay sonlarında sektörün toplam çarpanı: Σ değer ÷ Σ son 12 ay kârı (zarar edenler dahil) ve ÷ Σ özkaynak.
    Değer, kâr ve özkaynak her şirketin bugünkü dolaşım oranıyla (free) çarpılır; endeks çarpanı da böyle hesaplanır.
    Kâr, o gün yayımlanmış sayılan son tablodandır. Fiyatı olan şirketlerin değerce en az `cover` kadarının tablosu yoksa ay atlanır."""
    ds = month_ends(years)
    if not ds:
        return []
    ids = dict(mdb.tuples("SELECT id,code FROM inst WHERE kind='EQ' AND code IN (%s)" % ",".join("?" * len(codes)), *codes))
    px: Dict[str, Dict[int, float]] = {}
    for i, code in ids.items():                         # ay sonunda işlem görmeyen hissede son 12 gündeki fiyat
        r = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=? ORDER BY d", i, ds[0] - 100)
        at = bars.asof([x[0] for x in r], [x[1] for x in r], 12)
        px[code] = {d: at(d) for d in ds if at(d)}
    acc = {d: [0.0, 0.0, 0.0, 0.0, 0.0, 0] for d in ds}      # fiyatı olan değer, tablosu olan değer, kâr, özkaynak, PD/DD tabanı, şirket
    for c in codes:
        f = _fin(c)
        now, _ = metrics.shares(c, f)
        if not now or c not in px:
            continue
        kin = metrics.siblings(c)
        if len(kin) > 1:                                    # çok paylı şirket bir kez, kendi pay sayısıyla sayılır
            now = metrics.capital(c) or now
        ps = [p for p in (f.periods if f else ()) if f.get("net", p, "ttm", "", p) is not None and f.get("eq", p, "ttm", "", p) is not None]
        av = [metrics.available(p, f.off) for p in ps] if f else []
        whole = sum(metrics.capital(k) or 0 for k in kin) if len(kin) > 1 else now
        ff = free.get(c) or 0.0
        for d, x in px[c].items():
            a = acc[d]
            m = x * (ca.shares_at(c, d, now) or now) * ff
            a[0] += m
            j = bisect_right(av, d) - 1
            if j < 0 or av[j] < tr.ymd(tr.to_date(d) - dt.timedelta(days=300)):
                continue
            k = ff * now / whole if whole else ff
            a[1] += m
            a[2] += (f.get("net", ps[j], "ttm", "", ps[j]) or 0) * k
            a[3] += (f.get("eq", ps[j], "ttm", "", ps[j]) or 0) * k
            a[5] += 1
    out = []
    for d in ds:
        t, m, e, b, _, n = acc[d]
        if t and m / t >= cover and n >= min(3, len(codes)):
            out.append({"d": d, "fk": m / e if e > 0 else None, "pddd": m / b if b > 0 else None, "roe": e / b * 100 if b > 0 else None, "n": n, "mcap": t})
    return out

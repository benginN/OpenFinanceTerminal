"""Neden tartısının terazisi: hangi haber fiyatı gerçekten oynatıyor, böyle günlerden sonra ne oluyor?

Ölçü aynıdır: hissenin değişimi eksi endeksin değişimi, önceki 60 seansın tipik sapmasına bölünür; ikiyi geçen gün "olağandışı"dır. Sıradan bir günün yüzde yedisi böyledir.
Bir haberin gücü, girdiği seansların yüzde kaçında hissenin olağandışı oynadığıdır. Ölçüm Borsa İstanbul'un bildirimleriyle yapılır: orada her bildirimin saati ve konusu elde.
"""
from __future__ import annotations

import math
import statistics
import time
from bisect import bisect_left
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Tuple

from ..core import cache, tr
from ..core.db import mdb
from . import bolusum as B, gun, kapx, market, neden as X, surum

ONCE = 60                      # sapmanın ölçüldüğü önceki seans
UFUK = (1, 5, 20)
SINIF = ((2, 3), (3, 5), (5, 99))
Olay = Tuple[float, float]     # (piyasadan ayrışma %, kaç sapma)


class _Seri:
    """Bir borsanın hisselerinin piyasadan ayrışması."""

    def __init__(self, A: B.Alan):
        self.A, self.days = A, A.days
        self.ix = B._dolu(A.ix)
        self.r: Dict[str, tuple] = {}

    def fark(self, c: str) -> tuple:
        """(gün gün endeksten fark %, dolu günlerin birikimli sayısı, toplamı, kareleri toplamı)"""
        if c not in self.r:
            C, v, p = self.A.C.get(c) or [], [], None                                # type: ignore[var-annotated]
            n, t, k = [0], [0.0], [0.0]
            for i, x in enumerate(C):
                y = None
                if x and p is not None and self.ix[i] and self.ix[p]:
                    y = (x / C[p] - self.ix[i] / self.ix[p]) * 100                    # type: ignore[operator]
                    y = y if -60 < y < 150 else None                                 # ötesi işlenmemiş bölünme
                v.append(y)
                n.append(n[-1] + (y is not None))
                t.append(t[-1] + (y or 0))
                k.append(k[-1] + (y or 0) ** 2)
                p = i if x else p
            self.r[c] = (v, n, t, k)
        return self.r[c]

    def olay(self, c: str, i: int) -> Optional[Olay]:
        v, n, t, k = self.fark(c)
        if not 0 <= i < len(v) or v[i] is None:
            return None
        a = max(0, i - ONCE)
        m = n[i] - n[a]
        s = math.sqrt(max(0.0, (k[i] - k[a]) / m - ((t[i] - t[a]) / m) ** 2)) if m >= 25 else 0
        return (v[i], v[i] / s) if s > 0.3 else None

    def seans(self, d: int, ts: str) -> int:
        """Bildirimin fiyata girdiği seans: 18.00'den sonra gelen ertesi güne."""
        i = bisect_left(self.days, d)
        return i + (i < len(self.days) and self.days[i] == d and ts[11:16] > "18:00")


def _satir(ad: str, tur: str, v: List[Olay]) -> dict:
    x = [a for a, _ in v]
    n = len(v)
    sd = statistics.pstdev(x) if n > 1 else 0
    return {"ad": ad, "tur": tur, "n": n, "pay": 100 * sum(abs(k) >= 2 for _, k in v) / n, "ust": 100 * sum(k >= 2 for _, k in v) / n, "alt": 100 * sum(k <= -2 for _, k in v) / n,
            "ort": sum(x) / n, "orta": statistics.median(x), "t": sum(x) / n / (sd / math.sqrt(n)) if sd else None}


def haberler(gun_: int = 365) -> dict:
    """{"taban": sıradan günün satırı, "rows": [haber türü satırları, en çok oynatandan], "ilk", "son"}. Birkaç saniye sürer."""
    A = B.alan("TR", True)
    codes = list(A.sn)
    if not codes or not A.days or not A.days[-1]:                # Borsa İstanbul verisi hiç inmemiş
        return {"taban": None, "rows": [], "ilk": 0, "son": 0}
    A.yukle(codes)
    S = _Seri(A)
    son = A.days[-1]
    ilk = max(mdb.val("SELECT MIN(d) FROM kap", default=son), tr.ymd(tr.to_date(son).replace(year=tr.to_date(son).year - 1)) if tr.to_date(son).strftime("%m%d") != "0229" else 0)
    i0 = bisect_left(A.days, ilk)
    taban = [q for j, c in enumerate(codes) for i in range(i0 + j % 7, len(A.days), 7) for q in [S.olay(c, i)] if q]
    G: Dict[Tuple[str, str], List[Olay]] = defaultdict(list)
    gorulen = set()

    def ekle(c: str, i: int, tur: str, ad: str) -> None:
        if (c, i, tur, ad) not in gorulen:
            gorulen.add((c, i, tur, ad))
            q = S.olay(c, i)
            if q:
                G[tur, ad].append(q)
    for c, d, ts, konu, ozet, codes_ in mdb.tuples("SELECT s.code,k.d,k.ts,k.subject,k.summary,k.codes FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE k.d>=? AND k.cls<>'DKB'", ilk):
        if c in A.C and c in (codes_ or "").split(","):
            x = X.sinif(konu, ozet or "")
            if x:
                ekle(c, S.seans(d, ts), x[0], x[1])
    for d, ts, konu, rel in mdb.tuples("SELECT d,ts,subject,related FROM kap WHERE cls='DKB' AND d>=? AND (summary LIKE '%Volatilite Bazl%' OR subject LIKE 'Sermaye Piyasası Kurulu Tedbir%')", ilk):
        for c in (rel or "").split(","):
            if c in A.C:
                ekle(c, S.seans(d, ts), "tedbir", "SPK tedbir kararı" if konu.startswith("Sermaye") else "Borsa tedbiri")
    sn = market.snap()[1]
    for c in mdb.col("SELECT DISTINCT s.code FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE k.subject='Payların Geri Alınmasına İlişkin Bildirim' AND k.d>=?", ilk):
        if c in A.C:
            _geri(S, c, ilk, (sn.get(c) or {}).get("mcap"), ekle)
    rows = [_satir(ad, tur, v) for (tur, ad), v in G.items() if len(v) >= 15]
    return {"taban": _satir("Sıradan bir gün", "", taban), "rows": sorted(rows, key=lambda r: -r["pay"]), "ilk": ilk, "son": son}


def _geri(S: _Seri, c: str, ilk: int, mcap: Optional[float], ekle: Callable[[str, int, str, str], None]) -> None:
    b = kapx.buybacks(c)
    for p in b["plans"]:
        ts = mdb.val("SELECT MIN(k.ts) FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE s.code=? AND k.d=? AND k.subject='Payların Geri Alınmasına İlişkin Bildirim'", c, p["d"])
        if p["d"] >= ilk and ts and mcap and p.get("budget"):
            v = p["budget"] / mcap * 100
            ekle(c, S.seans(p["d"], ts), "gerial", X.OLCU_PROGRAM[0] if v >= 3 else X.OLCU_PROGRAM[1] if v >= 1 else "Geri alım programı, şirketin %1'inden küçük")
    by: Dict[int, float] = defaultdict(float)
    for r in b["rows"]:
        if r.get("b"):
            by[r["d"]] += r["b"]
    vol = dict(mdb.tuples("SELECT b.d,b.v FROM bars b JOIN inst i ON i.id=b.inst WHERE i.kind='EQ' AND i.code=? AND b.d>=?", c, ilk))
    n, o = 0, 0
    for d in sorted(by):
        n = n + 1 if o and (tr.to_date(d) - tr.to_date(o)).days <= 30 else 1
        o = d
        i = bisect_left(S.days, d)
        if d >= ilk and vol.get(d) and i < len(S.days) and S.days[i] == d:
            if n > 3:
                ekle(c, i, "gerial", "Haftalardır süren geri alım")
            elif n == 1 and by[d] / vol[d] >= 0.1:
                ekle(c, i, "gerial", "İlk geri alım, günün işleminin %10'undan büyük")


def _hafta(d: int) -> str:
    return "{0}-{1}".format(*tr.to_date(d).isocalendar()[:2]) if d else "yok"


def olcu(wait: float = 6.0) -> Optional[dict]:
    """Haftada bir hesaplanan tablo; daha hazır değilse None ve hesap arkada biter."""
    return cache.keep("neden:olcu", "3:" + _hafta(surum.last()), haberler, 7 * 86400, "KAP", wait)


# --- günün taraması ---------------------------------------------------------------------------------------------------------
def adaylar(m: str, d: int) -> List[str]:
    """Bakılan hisseler: BIST'te o günlerde yeterince işlem görenler (GUN ekranının eşiği), ötekilerde en çok işlem gören 600."""
    A = B.alan(m)
    if m == "TR":
        i = A.P.idx(d) if d in A.P.days else A.P.idx(A.P.days[-1])
        return [c for c in A.P.C for x in [gun.stock(A.P, c, i)] if x and (x["avg"] or 0) >= gun.LIQUID]
    for k in ("val20", "mcap_s"):
        v = sorted((c for c, x in A.sn.items() if x.get(k) and not x.get("dup")), key=lambda c: -A.sn[c][k])[:600]
        if v:
            return v
    return []


def _tara(m: str, d: int) -> dict:
    A, codes = B.alan(m), adaylar(m, d)
    A.yukle(codes)
    Z = [(c, z) for c in codes for z in [B.bolusum(A, c, d)] if z and z["d"] == d and z["kat"] is not None]
    return {"n": len(Z), "taban": sum(z["k"].uc for _, z in Z), "rows": sorted(([c, z["ret"], z["pay"]["kendi"], z["kat"]] for c, z in Z), key=lambda q: -q[3])}


def tara(m: str, d: int, wait: float = 10.0) -> Optional[dict]:
    """O gün hangi hisse kendine özgü oynadı: {"n" bakılan, "taban" sıradan bir günde olağandışı oynaması beklenen hisse sayısı, "rows" [[kod, değişim, kendine özgü, katı]] sertten durguna}.
    Bütün bir borsa birkaç saniye sürer ve saklanır; seans içindeki gün on dakikada bir yenilenir."""
    A = B.alan(m)
    son = d == A.days[-1]
    tag = f"1:{len(A.sn)}:" + (str(int(time.time() // 600)) if son and len(A.days) > A.taban else str(surum.rev()) if m == "TR" else str(A.days[-1] if son else 0))
    return cache.keep(f"neden:tara:{m}:{d}", tag, lambda: _tara(m, d), 30 * 86400, "", wait)


# --- sonrası ----------------------------------------------------------------------------------------------------------------
def _sonra(m: str) -> dict:
    A = B.alan(m)
    codes = sorted((c for c, x in A.sn.items() if (x.get("mcap_s") or x.get("mcap"))), key=lambda c: -(A.sn[c].get("mcap_s") or A.sn[c].get("mcap") or 0))[:300]
    A.yukle(codes)
    S = _Seri(A)
    G: Dict[Tuple[int, int, int], List[float]] = defaultdict(list)
    N: Dict[Tuple[int, int], int] = defaultdict(int)
    for c in codes:
        C = B._dolu(A.C.get(c) or [])
        for i in range(ONCE // 2, len(C)):
            q = S.olay(c, i)
            if not q or abs(q[1]) < 2 or not C[i]:
                continue
            k = next(j for j, (a, b) in enumerate(SINIF) if a <= abs(q[1]) < b or j == len(SINIF) - 1)
            y = 1 if q[1] > 0 else -1
            N[k, y] += 1
            for h in UFUK:
                if i + h < len(C) and C[i + h] and S.ix[i] and S.ix[i + h]:
                    G[k, y, h].append((C[i + h] / C[i] - S.ix[i + h] / S.ix[i]) * 100)          # type: ignore[operator]
    out = {}
    for (k, y), n in N.items():
        hs = {}
        for h in UFUK:
            v = G.get((k, y, h)) or []
            if len(v) >= 20:
                sd = statistics.pstdev(v)
                hs[str(h)] = [len(v), sum(v) / len(v), statistics.median(v), 100 * sum(x > 0 for x in v) / len(v), sum(v) / len(v) / (sd / math.sqrt(len(v))) if sd else None]
        out[f"{k}:{y}"] = {"n": n, "h": hs}
    return {"g": out, "ilk": A.days[0], "son": A.days[-1], "say": len(codes)}


def sonra(m: str, wait: float = 6.0) -> Optional[dict]:
    """O borsanın 300 büyük hissesinde olağandışı günlerden sonra ne oldu; daha hazır değilse None."""
    return cache.keep(f"neden:sonra:{m}", "3:" + _hafta(B.alan(m).days[-1]), lambda: _sonra(m), 7 * 86400, "", wait)


def gunu(r: dict, z: dict) -> Optional[Tuple[int, int]]:
    """neden() sonucunun ait olduğu küme: (SINIF sırası, yön). Olağandışı bir gün değilse None."""
    A = B.alan(X.borsa.need("TR").id if r["kind"] == "EQ" else X.borsa.of(r).id)        # type: ignore[union-attr]
    i = A.pos.get(z["d"])
    q = _Seri(A).olay(r["code"], i) if i is not None else None
    return (sinif_no(abs(q[1])), 1 if q[1] > 0 else -1) if q and abs(q[1]) >= SINIF[0][0] else None


def sinif_no(kat: float) -> int:
    return next((j for j, (a, b) in enumerate(SINIF) if a <= kat < b), -1 if kat < SINIF[0][0] else len(SINIF) - 1)

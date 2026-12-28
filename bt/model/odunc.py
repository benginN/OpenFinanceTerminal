"""Ödünç pay piyasası: bir payı açığa satmanın maliyeti ve geri alınması gereken pay.

Açığa satan, sattığı payı ödünç alır ve geri verene dek yıllık bir oran öder. Oran yükseliyorsa ya açığa satmak isteyen çoktur ya ödünç verilecek pay azdır.
Veri Takasbank Ödünç Pay Piyasası'nındır. Kurumların kendi aralarında yaptığı ödünç görünmez: gerçek açık pozisyon buradakinden büyük olabilir.
"""
from __future__ import annotations

import statistics
import threading
from bisect import bisect_left, bisect_right
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..core.db import mdb
from . import market, quotes

KAT, USTU = 2.0, 1.3            # olağan oranın en az iki katı: pahalı ödünç; 1,3 katından çoğu: olağanın üstünde
TAZE = 10                       # takvim günü: bundan eski sözleşmenin oranı bugünün maliyeti sayılmaz (yılbaşı ve bayram tatilleri içinde kalsın)
HAFTA = 5                       # seans
YUKSEK, GUN = 5.0, 3.0          # açık ödünç dolaşımın %5'i ya da üç günlük hacim: çok
BANT = ((0, 3.5), (3.5, 5.5), (5.5, 10), (10, 30), (30, 1e9))          # oran bantları: olağan, biraz üstü, pahalı, çok pahalı, sıkışma
ODUNC_PANEL = 400               # seans; açığa satış yasağının araya girdiği oran geçmişini de kapsar
_kilit = threading.Lock()
_son: List[tuple] = []


class Satir(NamedTuple):
    oran: Optional[float]        # o günün sözleşmelerinde ortalama yıllık oran, %
    lo: Optional[float]
    hi: Optional[float]
    adet: Optional[float]
    tutar: Optional[float]       # o gün ödünç verilen, TL
    n: Optional[int]
    acik: Optional[float]        # gün sonunda geri verilmemiş, adet
    acik_tl: Optional[float]


class Piyasa:
    """Kayıtların hepsi. gun: oranı alınmış günler, agun: açık ödüncü alınmış günler; listede olmayan hissenin o günkü açık ödüncü sıfırdır, günün kendisi yoksa bilinmiyordur."""

    def __init__(self):
        self.S: Dict[str, Dict[int, Satir]] = {}
        o: Dict[int, List[float]] = {}
        self.top: Dict[int, List[float]] = {}                      # gün → [açık ödünç TL, hisse sayısı, o gün verilen TL]
        for r in mdb.tuples("SELECT code,d,oran,lo,hi,adet,tutar,n,acik,acik_tl FROM odunc ORDER BY d"):
            x = Satir(*r[2:])
            self.S.setdefault(r[0], {})[r[1]] = x
            t = self.top.setdefault(r[1], [0.0, 0, 0.0])
            if x.oran is not None:
                o.setdefault(r[1], []).append(x.oran)
                t[2] += x.tutar or 0
            if x.acik:
                t[0], t[1] = t[0] + (x.acik_tl or 0), t[1] + 1
        self.gun: List[int] = [int(d) for d in mdb.col("SELECT d FROM files WHERE src='odunc' AND status='ok' ORDER BY d")]
        self.agun: List[int] = [int(d) for d in mdb.col("SELECT d FROM files WHERE src='acik' AND status='ok' ORDER BY d")]
        self.olagan: Dict[int, float] = {d: statistics.median(v) for d, v in o.items() if len(v) >= 8}          # o gün ödünç verilen hisselerin ortasındaki oran

    def oran(self, code: str, d: int) -> Tuple[Optional[float], int]:
        """(oran, günü): o gün ya da ondan önceki en yakın sözleşmenin; TAZE'den eskisi sayılmaz."""
        s = self.S.get(code) or {}
        for g in reversed(self.gun[:bisect_right(self.gun, d)]):
            if (tr.to_date(d) - tr.to_date(g)).days > TAZE:
                break
            if g in s and s[g].oran is not None:
                return s[g].oran, g
        return None, 0

    def acik(self, code: str, d: int) -> Tuple[Optional[float], Optional[float]]:
        """Gün sonunda geri verilmemiş (adet, TL); o günün dosyası yoksa bilinmiyor."""
        i = bisect_left(self.agun, d)
        if i == len(self.agun) or self.agun[i] != d:
            return None, None
        x = (self.S.get(code) or {}).get(d)
        return (x.acik or 0.0, x.acik_tl or 0.0) if x else (0.0, 0.0)

    def once(self, gun: Sequence[int], n: int = HAFTA) -> Optional[int]:
        return gun[-1 - n] if len(gun) > n else None


def piyasa() -> Optional[Piyasa]:
    """Bellekteki kopya; işin son yazdığı an değişince yenilenir. Veri hiç alınmamışsa None."""
    iz = (str(mdb.path),) + tuple(mdb.tuples("SELECT COUNT(*),MAX(fetched) FROM files WHERE src IN ('odunc','acik') AND status='ok'")[0])
    if not iz[1]:
        return None
    with _kilit:
        if not _son or _son[0][0] != iz:
            _son[:] = [(iz, Piyasa())]
        return _son[0][1]


def yer(oran: Optional[float], olagan: Optional[float]) -> str:
    """Oranın yeri: pahali | ustu | olagan; bilinmiyorsa boş."""
    return "" if oran is None or not olagan else "pahali" if oran >= KAT * olagan else "ustu" if oran >= USTU * olagan else "olagan"


def ozet(code: str, P: Optional[Piyasa] = None) -> Optional[dict]:
    """Bir hissenin son hali: oranı, olağan orana göre yeri, açık ödüncün dolaşıma ve hacme oranı, bir haftalık değişim."""
    P = P or piyasa()
    if not P or code not in P.S or not (P.gun or P.agun):
        return None
    D = max(P.gun[-1:] + P.agun[-1:])
    oran, od = P.oran(code, D)
    ol = P.olagan.get(od)
    son = max((d for d, s in P.S[code].items() if s.oran is not None), default=0)
    x = {"code": code, "d": P.agun[-1] if P.agun else 0, "son": son, "son_oran": P.S[code][son].oran if son else None, "oran": oran, "od": od, "olagan": ol, "kat": oran / ol if oran is not None and ol else None, "yer": yer(oran, ol), "lo": None, "hi": None, "oran0": None, "acik": None, "acik_tl": None, "acik0": None}
    if od:
        s = P.S[code][od]
        x["lo"], x["hi"] = s.lo, s.hi
        j = P.gun.index(od)
        if j >= HAFTA:
            x["oran0"] = P.oran(code, P.gun[j - HAFTA])[0]
    if P.agun:
        x["acik"], x["acik_tl"] = P.acik(code, P.agun[-1])
        g = P.once(P.agun)
        x["acik0"] = P.acik(code, g)[0] if g else None
    fs = ((quotes.market().get(code) or {}).get("extra") or {}).get("free_shares")
    val = (market.snap()[1].get(code) or {}).get("val20")
    x["dol"] = x["acik"] / fs * 100 if x["acik"] is not None and fs else None
    x["dol0"] = x["acik0"] / fs * 100 if x["acik0"] is not None and fs else None
    x["gun"] = x["acik_tl"] / val if x["acik_tl"] is not None and val else None
    px = x["acik_tl"] / x["acik"] if x["acik"] else (market.snap()[1].get(code) or {}).get("c")
    x["fark"] = (x["acik"] - x["acik0"]) * px if x["acik"] is not None and x["acik0"] is not None and px else None          # bir haftalık değişim, bugünkü fiyatla TL: fiyatın kendi oynaması karışmaz
    x["deg"] = (x["acik"] / x["acik0"] - 1) * 100 if x["acik"] is not None and x["acik0"] else None
    return x


def tablo(P: Optional[Piyasa] = None) -> List[dict]:
    """Son günlerde oranı olan ya da açık ödüncü duran bütün hisseler."""
    P = P or piyasa()
    v = [ozet(c, P) for c in sorted(P.S)] if P else []
    return [x for x in v if x and (x["oran"] is not None or x["acik"])]


def zirve(P: Piyasa, en_az: float = 1e5, kat: float = 3 * KAT) -> List[dict]:
    """Her hissenin bir yıl içinde ödüncünün en pahalı olduğu gün; olağan oranın altı katına varmayan ve o gün 100 bin TL'den az ödünç verilen sayılmaz."""
    p = market.panel(ODUNC_PANEL)
    b, ix, out = market.bench_col(p), {d: i for i, d in enumerate(p.days)}, []
    for c, S in P.S.items():
        v = [(x.oran, d) for d, x in S.items() if x.oran is not None and (x.tutar or 0) >= en_az and x.oran >= kat * P.olagan.get(d, 1e9)]
        if v and c in p.T:
            o, d = max(v)
            i = ix.get(d, -1)
            out.append({"code": c, "d": d, "oran": o, "tutar": S[d].tutar, "once": _goreli(p.T[c], b, i - 5, i), "sonra": _goreli(p.T[c], b, i, i + 20)})
    return sorted(out, key=lambda x: -x["oran"])


def _goreli(T: Sequence[Optional[float]], b: Sequence[Optional[float]], a: int, z: int) -> Optional[float]:
    """BIST 100'e göre getiri, %; aralık verinin dışına taşıyorsa boş."""
    return (T[z] / T[a] / (b[z] / b[a]) - 1) * 100 if a >= 0 and z < len(T) and T[a] and T[z] and b[a] and b[z] else None


def sonra(P: Piyasa, n: int = 5) -> List[dict]:
    """Ödünç oranının bandına göre, hissenin önceki ve sonraki n seansta BIST 100'e göre getirisi, %. Aynı hissenin art arda günleri aynı olayı yineler; bu yüzden önce
    hissenin kendi ortalaması alınır, bant o ortalamaların ortasıyla anlatılır. geri: sonrasında endeksin gerisinde kalan hisse sayısı."""
    p = market.panel(ODUNC_PANEL)
    b, ix = market.bench_col(p), {d: i for i, d in enumerate(p.days)}
    out = []
    for lo, hi in BANT:
        once: Dict[str, List[float]] = {}
        son: Dict[str, List[float]] = {}
        k = 0
        for c, S in P.S.items():
            for d, x in S.items():
                if x.oran is None or not lo <= x.oran < hi or d not in ix or c not in p.T:
                    continue
                e, s = _goreli(p.T[c], b, ix[d] - n, ix[d]), _goreli(p.T[c], b, ix[d], ix[d] + n)
                if e is not None and s is not None:
                    k += 1
                    once.setdefault(c, []).append(e)
                    son.setdefault(c, []).append(s)
        v = [statistics.fmean(q) for q in son.values()]
        out.append({"lo": lo, "hi": hi, "k": k, "hisse": len(v), "once": statistics.median(statistics.fmean(q) for q in once.values()) if v else None, "sonra": statistics.median(v) if v else None, "geri": sum(q < 0 for q in v)})
    return out

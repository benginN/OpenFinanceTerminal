"""Günlük hareketin bölüşümü: ne kadarı piyasadan, ne kadarı sektörden, ne kadarı kurdan, ne kadarı şirkete özgü. Bütün borsalarda aynı hesap.

piyasa = duyarlık × ana endeksin değişimi
sektör = duyarlık × aynı iş kolundaki büyük şirketlerin (hissenin kendisi hariç) piyasadan ayrışması
kur    = kâğıdın parasının asıl hissesinin parasına karşı değişimi; yalnız başka ülkede asıl hissesi olan kâğıtta
kendi  = kalan. Dördünün toplamı hareketin kendisidir.

Duyarlıklar o günden önceki bir yılın günlük verisiyle bulunur. Uç günler kesilir, geçmişi kısa ya da dağınık hissede katsayı olağan değerine (1 ve 0,5) çekilir.
"""
from __future__ import annotations

import datetime as dt
import math
import threading
from array import array
from bisect import bisect_left, bisect_right
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, tr
from ..core.db import mdb
from . import bars, borsa, gun, inst, market, quotes, surum, yurtdisi

N = 250                          # katsayıların hesaplandığı işlem günü
AZ = 60                          # bundan kısa geçmişte katsayı hesaplanmaz: beta 1, kol duyarlığı 0,5
UYE = 40                         # kolun ortalamasına giren en büyük şirket sayısı
ENAZ = 5                         # bundan az şirketi olan kol yerine sektör
KES = 0.30                       # kol ortalamasında bir üyenin günlük değişimi bununla sınırlıdır: tek bir küçük şirket kolu sürüklemesin
TABAN = 0.25                     # olağan dalganın en küçük değeri, %: neredeyse hiç oynamayan kâğıtta her kımıldanış olağan dışı görünmesin
AGIR = {"TW": 0.5, "KR": 0.4}    # tek şirketin ağırlığı sınırlanmayan endeksler; ötekilerde en çok %15
FIYAT = {"JP"}                   # fiyat ağırlıklı endeks: piyasa değerinden ağırlık çıkarılamaz

Seri = List[Optional[float]]


class Kat(NamedTuple):
    """Hissenin katsayıları; o günden önceki bir yılla."""
    b: float                     # piyasaya duyarlık
    g: float                     # kolun ayrışmasına duyarlık
    bs: float                    # kolun piyasaya duyarlığı
    sd: float                    # olağan dalga: kendine özgü günlük oynamanın tipik büyüklüğü, %
    n: int                       # kullanılan gün
    r2: Optional[float]          # hareketlerin piyasa ve kolla açıklanan bölümü
    uc: float = 0.0              # kendine özgü bölümü olağan dalganın iki katını geçen günlerin payı


# --- borsanın serileri ---------------------------------------------------------------------------------------------
def _dolu(v: Sequence[Optional[float]]) -> Seri:
    out: Seri = []
    last = None
    for x in v:
        last = x if x is not None else last
        out.append(last)
    return out


class Alan:
    """Bir borsanın bölüşüme giren verisi: ortak takvim, ana endeks, düzeltilmiş kapanışlar, iş kolları. Son gün seans içindeyse takvimin sonuna canlı gün eklenir."""

    def __init__(self, m: str, eski: bool = False):
        self.m, self.b = m, borsa.need(m)
        self.C: Dict[str, Seri] = {}
        self.kot: Dict[str, dict] = {}                        # BIST kotasyonları, alan kurulurken
        self.G: Dict[Tuple[str, str], tuple] = {}
        self.firma: Dict[str, str] = {}                                          # şirket adının eşleştirme anahtarı
        self.eksik = False                                    # canlı gün eklendi ama endeks daha o güne gelmedi: piyasa payı bilinmiyor
        self.kilit = threading.RLock()
        self.endeks = self.b.idx or ""
        self.kendi = False                                    # endeks yerine kendi ortalamamız mı
        if m == "TR":
            self.P = market.panel(gun.DEPTH if eski else 520)
            self.days = list(self.P.days)
            self.ix = _dolu(market.bench_col(self.P, self.endeks))
        else:
            w = (cache.read("wavg:" + m) or ({},))[0]
            self.days = list(w.get("d") or [])
            self.ix = _dolu(w.get("v") or [])
            self.kendi = bool(w.get("own"))
        self.taban = len(self.days)                           # saklı günlerin sayısı; ötesi canlı
        self.sn = self._foto()
        self._canli()
        self.pos = {d: i for i, d in enumerate(self.days)}
        self.kollar: Dict[Tuple[str, str], Dict[str, float]] = {}
        self._uyeler()

    # -- kaynak
    def _foto(self) -> Dict[str, dict]:
        """Borsanın son hali: sektör, kol, büyüklük, günün değişimi."""
        if self.m != "TR":
            self.gun, sn = yurtdisi.snap(self.m)
            return sn
        _, sn = market.snap()
        self.kot = q = quotes.market()
        self.gun = max((x["d"] or 0 for x in q.values()), default=0)
        dol = market.float_caps(sn)
        return {c: {"sector": x.get("sector"), "ind": x.get("sector"), "mcap_s": dol.get(c), "pay": inst.main_class(c) != c, "pct": (q.get(c) or {}).get("pct"), "d": (q.get(c) or {}).get("d")} for c, x in sn.items()}

    def _canli(self) -> None:
        """Fotoğraf saklı serilerden yeniyse bir gün eklenir: endeks kotasyondan, hisseler günlük değişimlerinden."""
        if not self.days or not self.gun or self.gun <= self.days[-1]:
            return
        q = quotes.get(self.endeks) if self.endeks and not self.kendi else {}
        if self.kendi:
            w = sorted(((x.get("mcap_s") or 0, x["pct"]) for x in self.sn.values() if x.get("mcap_s") and x.get("pct") is not None and x.get("d") == self.gun), reverse=True)[:150]
            p = sum(a * b for a, b in w) / sum(a for a, _ in w) if w else None
        else:
            p = q.get("pct") if q.get("d") == self.gun else None
        son = self.ix[-1]
        self.days.append(self.gun)
        self.ix.append(son * (1 + p / 100) if son and p is not None else son)
        self.eksik = p is None

    def _uyeler(self) -> None:
        """Kol → en büyük şirketleri ve ağırlıkları (değerin karekökü: tek dev şirket kolu belirlemesin). Şirket bir kez sayılır."""
        for t in ("ind", "sector"):
            g: Dict[str, List[Tuple[float, str]]] = {}
            for c, x in self.sn.items():
                if x.get(t) and x.get("mcap_s") and not x.get("dup") and not x.get("pay"):
                    g.setdefault(str(x[t]), []).append((x["mcap_s"], c))
            for k, v in g.items():
                v.sort(reverse=True)
                self.kollar[t, k] = {c: math.sqrt(w) for w, c in v[:UYE]}
        en = sorted((x["mcap_s"] for x in self.sn.values() if x.get("mcap_s") and not x.get("dup")), reverse=True)
        self.toplam = sum(en[:500 if self.m == "US" else 100])

    def _oku(self, codes: Sequence[str]) -> Dict[str, Seri]:
        """Hisselerin ortak takvime dizilmiş kapanışları; kaydı olmayan dönmez."""
        n, ham = self.taban, {}
        if self.m == "TR":
            ham = {c: self.P.T[c] for c in codes if c in self.P.T}
        else:
            yer = {tr.to_date(d).toordinal() - yurtdisi._ORG: i for i, d in enumerate(self.days[:n])}
            for k in range(0, len(codes), 800):
                part = codes[k:k + 800]
                for c, d, v in mdb.tuples(f"SELECT i.code,w.d,w.c FROM inst i JOIN wser w ON w.inst=i.id WHERE i.kind=? AND i.grp=? AND w.d IS NOT NULL AND i.code IN ({','.join('?' * len(part))})", *yurtdisi._grp(self.m), *part):
                    x: Seri = [None] * n
                    for a, y in zip(*yurtdisi._unpack(d, v)):
                        j = yer.get(a)
                        if j is not None:
                            x[j] = y
                    ham[c] = x
        if len(self.days) == n:
            return ham
        for c, v in ham.items():
            q = self.sn.get(c) or {}
            son = next((y for y in reversed(v) if y), None)
            ham[c] = list(v) + [son * (1 + q["pct"] / 100) if son and q.get("pct") is not None and q.get("d") == self.gun else None]
        return ham

    def yukle(self, codes: Iterable[str]) -> None:
        """Bölüşümü istenen hisselerin serileri; topluca okunursa tek sorgudur."""
        with self.kilit:
            eksik = [c for c in dict.fromkeys(codes) if c not in self.C]
            if eksik:
                ham = self._oku(eksik)
                self.C.update({c: ham.get(c) or [] for c in eksik})

    # -- kol
    def kol(self, code: str) -> Optional[Tuple[str, str]]:
        """Hissenin karşılaştırıldığı küme: sanayi kolu, orada yeterli şirket yoksa sektör."""
        x = self.sn.get(code) or {}
        for t in ("ind", "sector"):
            k = (t, str(x.get(t) or ""))
            if len(set(self.kollar.get(k, ())) - self.es(code)) >= ENAZ:
                return k
        return None

    def es(self, code: str) -> set:
        """Aynı şirketin öteki pay grupları; kendisi dahil. Kolun ortalamasından çıkarılırlar."""
        if self.m == "TR":
            return set(inst.classes(code)) | {code}
        x = self.sn.get(code) or {}
        a = x.get("pay") or code
        out, ad = {code, a}, self._firma(code)
        k = (("ind", str(x.get("ind") or "")), ("sector", str(x.get("sector") or "")))
        return out | {c for q in k for c in self.kollar.get(q, ()) if ad and self._firma(c) == ad}

    def _firma(self, c: str) -> str:
        if c not in self.firma:
            self.firma[c] = yurtdisi.firm(str((self.sn.get(c) or {}).get("name") or ""))
        return self.firma[c]

    def ortalama(self, k: Tuple[str, str]) -> tuple:
        """Kolun gün gün ağırlıklı toplamları: (Σ ağırlık × değişim, Σ ağırlık, {hisse: (ağırlık, değişimleri)}). Boş gün NaN'dır; işlemsiz günlerin değişimi ilk işlem gününe yazılır."""
        with self.kilit:
            if k not in self.G:
                n = len(self.days)
                A, B, R = [0.0] * n, [0.0] * n, {}
                w = self.kollar[k]
                for c, seri in self._oku(list(w)).items():
                    a, v, p = w[c], array("f", [math.nan]) * n, None
                    for i, x in enumerate(seri):
                        if x:
                            r = x / p - 1 if p else 9.0
                            if -0.8 < r < 4:                                     # ötesi işlenmemiş bölünmedir
                                v[i] = r = max(-KES, min(KES, r))
                                A[i] += a * r
                                B[i] += a
                            p = x
                    R[c] = (a, v)
                self.G[k] = (A, B, R)
            return self.G[k]

    def kol_duzeyi(self, code: str, k: Tuple[str, str]) -> Tuple[List[float], int]:
        """Kolun, hissenin kendisi çıkarılmış düzeyi ve üye sayısı."""
        A, B, R = self.ortalama(k)
        ben = [R[c] for c in self.es(code) if c in R]
        lv, out = 1.0, []
        for i in range(len(A)):
            a, b = A[i], B[i]
            for w, v in ben:
                if v[i] == v[i]:
                    a, b = a - w * v[i], b - w
            if b > 1e-9:
                lv *= 1 + a / b
            out.append(lv)
        return out, len(R) - len(ben)

    def agirlik(self, code: str) -> float:
        """Hissenin ana endeksteki yaklaşık ağırlığı; endeksin değişiminden çıkarılır ki hisse kendi kendini açıklamasın. Küçük ağırlık sayılmaz."""
        x = self.sn.get(code) or {}
        if self.m in FIYAT or not x.get("mcap_s") or not self.toplam:
            return 0.0
        if self.m == "TR":
            uye = _uye100()
            if code not in uye:
                return 0.0
            w = x["mcap_s"] / (sum((self.sn.get(c) or {}).get("mcap_s") or 0 for c in uye) or 1e99)
        else:
            w = x["mcap_s"] / self.toplam
        return min(w, AGIR.get(self.m, 0.15)) if w >= 0.03 else 0.0


_uy: Tuple[str, frozenset] = ("", frozenset())


def _uye100() -> frozenset:
    global _uy
    v = surum.rev()
    if _uy[0] != v:
        _uy = (v, frozenset(mdb.col("SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL")))
    return _uy[1]


_alan: Dict[Tuple[str, bool], tuple] = {}
_akilit = threading.Lock()


def alan(m: str, eski: bool = False) -> Alan:
    """Bellekteki hali; fiyatlar ya da fotoğraf yenilenince yeniden kurulur."""
    if m == "TR":
        ver: tuple = (surum.rev(), *mdb.tuples("SELECT MAX(fetched),COUNT(*) FROM quotes WHERE sym>='EQ:' AND sym<'EQ;'")[0], market.snap()[0], quotes._bulten())
    else:
        ver = (id(yurtdisi.snap(m)[1]), mdb.val("SELECT fetched FROM kv WHERE k=?", "wavg:" + m, default=0))
    with _akilit:
        x = _alan.pop((m, eski), None)
        if x is None or x[0] != ver:
            x = (ver, Alan(m, eski), {})
        _alan[m, eski] = x
        while len(_alan) > 6:
            _alan.pop(next(iter(_alan)))
        return x[1]


# --- katsayılar -----------------------------------------------------------------------------------------------------
def _orta(v: Sequence[float]) -> Tuple[float, float]:
    """(ortanca, ortancadan tipik uzaklık × 1,4826)"""
    s = sorted(v)
    n = len(s)
    m = (s[n // 2] + s[(n - 1) // 2]) / 2
    q = sorted(abs(x - m) for x in v)
    return m, 1.4826 * (q[n // 2] + q[(n - 1) // 2]) / 2


def _kirp(v: Sequence[float]) -> List[float]:
    """Uç günler dört tipik sapmada kesilir: tek bir bilanço günü duyarlığı belirlemesin."""
    m, s = _orta(v)
    if not s:
        return list(v)
    a, b = m - 4 * s, m + 4 * s
    return [a if x < a else b if x > b else x for x in v]


def _yayil(v: Sequence[float]) -> float:
    m = math.fsum(v) / len(v)
    return math.fsum((q - m) ** 2 for q in v)


def _egim(y: Sequence[float], x: Sequence[float], onsel: float) -> Tuple[float, bool]:
    """En küçük kareler eğimi, verinin söylediği kadar: belirsizliği büyükse önsele çekilir (0,5'lik önsel yayılımla)."""
    n = len(y)
    mx, my = math.fsum(x) / n, math.fsum(y) / n
    sxx = math.fsum((a - mx) ** 2 for a in x)
    if sxx <= 0:
        return onsel, False
    b = math.fsum((a - mx) * (c - my) for a, c in zip(x, y)) / sxx
    se2 = math.fsum((c - my - b * (a - mx)) ** 2 for a, c in zip(x, y)) / max(1, n - 2) / sxx
    w = 0.25 / (0.25 + se2)
    return w * b + (1 - w) * onsel, True


def katsayi(y: Sequence[float], m: Sequence[float], s: Optional[Sequence[float]]) -> Kat:
    """y hissenin, m endeksin, s kolun aynı aralıklardaki değişimi, %."""
    n = len(y)
    if n < 20:
        return Kat(1.0, 0.5 if s else 0.0, 1.0, max(TABAN, _orta(y)[1]) if n >= 5 else 0.0, n, None)
    a, b = _kirp(y), _kirp(m)
    if n < AZ:
        beta, g, bs = 1.0, 0.5 if s else 0.0, 1.0
    else:
        beta = max(0.0, min(3.0, _egim(a, b, 1.0)[0]))
        g = bs = 0.0
    e = [p - beta * q for p, q in zip(a, b)]
    if s:
        c = _kirp(s)
        if n >= AZ:
            bs = max(0.0, min(3.0, _egim(c, b, 1.0)[0]))
        x = [p - bs * q for p, q in zip(c, b)]
        if n >= AZ:
            g = max(0.0, min(1.5, _egim(e, x, 0.5)[0]))
        e = [p - g * q for p, q in zip(e, x)]
    t, sd = _yayil(a), max(TABAN, _orta(e)[1])
    return Kat(beta, g, bs, sd, n, 1 - _yayil(e) / t if t and n >= AZ else None, sum(abs(q) >= 2 * sd for q in e) / n)


# --- bölüşüm ----------------------------------------------------------------------------------------------------------
def _kur_serisi(own: str, ccy: str, days: Sequence[int]) -> Optional[Seri]:
    """own biriminin ccy karşılığı, ortak takvimde; kuru bilinmiyorsa None. Son günü seride yoksa kotasyondan."""
    p = bars.rate(own, ccy)
    if not p:
        return None
    h = bars.maybe(p[0], tr.ymd(tr.to_date(days[0]) - dt.timedelta(days=20)), adj="split", fresh=False)
    if not h["d"]:
        return None
    d, c = list(h["d"]), list(h["c"])
    if d[-1] < days[-1] and p[0].isalnum():
        q = quotes.get("FX:" + p[0])
        if q["px"] and (q["d"] or 0) >= days[-1]:
            d.append(days[-1])
            c.append(q["px"])
    f = bars.asof(d, c, 5)
    return [None if x is None else x ** p[1] for x in map(f, days)]


def asil(r: dict) -> Optional[dict]:
    """Başka ülkede işlem gören asıl hissesi (ABD'deki SAP için Frankfurt'taki)."""
    h = r["meta"].get("home") if r["kind"] in inst.FOREIGN else None
    return inst.get(h) if h else None


def _gun_sirasi(days: Sequence[int], d: Optional[int], son: Optional[int] = None) -> int:
    """İstenen günün, o gün işlem yoksa öncekinin sırası; gün verilmediyse son gün."""
    return (bisect_right(days, d) if d else len(days)) - 1


def bolusum(A: Alan, code: str, d: Optional[int] = None, r: Optional[dict] = None) -> Optional[dict]:
    """Hissenin o günkü hareketinin payları, %. O gün işlem görmediyse ya da kaydı yoksa None. d boşsa hissenin son işlem günü."""
    A.yukle([code])
    C = A.C.get(code)
    if not C:
        return None
    i = _gun_sirasi(A.days, d)
    if d is None:
        while i >= 0 and C[i] is None:
            i -= 1
    if i < 1 or not C[i]:
        return None
    r = r or inst.get(_sym(A.m, code))
    ix = A.ix
    k = A.kol(code)
    L, uye = A.kol_duzeyi(code, k) if k else (None, 0)
    ana = asil(r) if r else None
    own = (ana or {}).get("ccy") or ""
    ccy = (r or {}).get("ccy") or A.b.ccy
    F = _kur_serisi(own, ccy, A.days) if own and own != ccy else None
    gun_ = [j for j, x in enumerate(C) if x and ix[j]]
    if i not in gun_:
        return None
    yer = bisect_left(gun_, i)
    if not yer:
        return None
    w = A.agirlik(code)

    def cift(j: int) -> Optional[tuple]:
        """j. işlem günü ile öncekinin arası: (hisse, endeks, kol, kur), %"""
        a, b = gun_[j - 1], gun_[j]
        y = (C[b] / C[a] - 1) * 100                                              # type: ignore[operator]
        if not -80 < y < 400:                                                    # işlenmemiş bölünme
            return None
        x = (ix[b] / ix[a] - 1) * 100                                            # type: ignore[operator]
        if w:
            x = (x - w * y) / (1 - w)
        f = (F[b] / F[a] - 1) * 100 if F and F[a] and F[b] else 0.0              # type: ignore[operator]
        return y, x, (L[b] / L[a] - 1) * 100 if L else 0.0, f

    z = cift(yer)
    if z is None:
        return None
    onceki = [q for q in map(cift, range(max(1, yer - N), yer)) if q]
    if len(onceki) < 120:                                                        # bir yıllık serinin başındaki gün: sonraki günler de katılır
        onceki += [q for q in map(cift, range(yer + 1, min(len(gun_), yer + 1 + N - len(onceki)))) if q]
    ret = z[0]
    x = A.sn.get(code) or {}
    if gun_[yer] == len(A.days) - 1 and x.get("pct") is not None and x.get("d") == A.days[-1] and abs(x["pct"] - ret) < 0.6:
        ret = x["pct"]                                                           # ekranlardaki değişimle aynı sayı
    K = katsayi([q[0] - q[3] for q in onceki], [q[1] for q in onceki], [q[2] for q in onceki] if L else None)
    pay = {"piyasa": K.b * z[1], "sektor": K.g * (z[2] - K.bs * z[1]) if L else 0.0, "kur": z[3]}
    pay["kendi"] = ret - math.fsum(pay.values())
    j0 = gun_[yer - 1]
    return {"d": A.days[i], "ret": ret, "pay": pay, "k": K, "kat": abs(pay["kendi"]) / K.sd if K.sd else None, "m": (ix[i] / ix[j0] - 1) * 100, "mx": z[1],          # type: ignore[operator]
            "s": z[2] if L else None, "kol": k[1] if k else "", "uye": uye, "w": w, "kur": (own, ccy, z[3]) if F else None, "onceki": A.days[j0], "ara": i - j0, "asil": ana, "i": i, "eksik": A.eksik and i == len(A.days) - 1}


def _sym(m: str, code: str) -> str:
    return ("EQ:" if m == "TR" else "US:" if m == "US" else "INT:") + code

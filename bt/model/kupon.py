"""Elde tutulan tahvilin günlük değeri ve nakit akımı: temiz fiyat + işlemiş faiz, kuponlar, itfa.

Bülten TL kâğıtta işlemiş faizi ve sonraki kupon gününü yazar; dönemin kuponu bu ikisinden tam çıkar. TÜFE'ye endeksli kâğıtta
enflasyon katsayısı, üç ve iki ay öncesinin TÜFE'sinden hesaplanan referans endeksle güne taşınır (bültenle farkı en çok on binde 0,1).
Eurobond'da banka fiyatı işlemiş faizi içerir; kupon oranı bonds.eb_coupons'tan gelir. Bilinmeyen kupon boş döner, tahmin edilmez.
"""
from __future__ import annotations

import calendar
import datetime as dt
from bisect import bisect_right
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from ..core import cal, tr
from ..core.db import mdb
from . import bonds, series, stats

BACK = 15                                    # bu kadar yıl geriye kupon günü üretilir
_mem: Dict[str, tuple] = {}


def _add(d: int, n: int) -> int:
    return tr.ymd(tr.to_date(d) + dt.timedelta(days=n))


def _gap(a: int, b: int) -> int:
    return (tr.to_date(b) - tr.to_date(a)).days


def ref_index(d: int) -> Optional[float]:
    """TÜFE'ye endeksli tahvilin referans endeksi: üç ve iki ay öncesinin TÜFE'si arasında ayın gününe göre doğrusal."""
    ym, g = d // 100, d % 100
    a, b = series.cpi_at(series._next(ym, -3)), series.cpi_at(series._next(ym, -2))
    return a + (g - 1) / calendar.monthrange(ym // 100, ym % 100)[1] * (b - a) if a and b else None


class Paper:
    """Tutarlar 100 nominal için ve kâğıdın parasıyla; altına dayalıda 1 gram için."""

    def __init__(self, isin: str, typ: str, mat: int, ccy: str = "TRY"):
        self.isin, self.typ, self.mat, self.ccy = isin, typ, mat, ccy
        self.mult = 1.0 if typ == "ALTIN" else 0.01
        self.obs: Dict[int, Tuple[float, int]] = {}                  # gün → (temiz fiyat, valör)
        self.per: Dict[int, List[Tuple[int, float]]] = {}            # kupon günü → o dönemin (valör, işlemiş faiz) gözlemleri
        self.pay: Dict[int, Tuple[Optional[float], bool]] = {}       # kupon günü → (kupon, kesin mi)
        self.kups: List[int] = []
        self.c: Optional[float] = None                               # her dönem aynı olan kupon
        self.k: Optional[float] = None                               # enflasyon katsayısı ÷ referans endeks
        self.d30 = 0                                                 # 30/360 sayan kâğıtta dönem uzunluğu, gün
        self._r: Dict[int, float] = {}
        self._days: List[int] = []

    # -- kuruluş --
    def close(self) -> "Paper":
        self._days = sorted(self.obs)
        return self

    def mark(self, d: int, full: float) -> None:
        """Elle girilen fiyat: ödenen ya da görülen tam tutar."""
        self.obs[d] = ((full if self.typ == "KUPONSUZ" else full / self.ratio(d) - self.accrued(d)), d)
        self.close()

    # -- değer --
    def ratio(self, d: int) -> float:
        if self.k is None:
            return 1.0
        if d not in self._r:
            x = ref_index(d)
            self._r[d] = self.k * x if x else 1.0
        return self._r[d]

    def amount(self, e: int) -> Tuple[Optional[float], bool]:
        """e gününün kuponu, enflasyon katsayısı hariç: (tutar, kesin mi)"""
        return self.pay.get(e) or (self.c, self.c is not None)

    def accrued(self, d: int) -> float:
        i = bisect_right(self.kups, d)
        if not 0 < i < len(self.kups):
            return 0.0
        a, e = self.kups[i - 1], self.kups[i]
        c = self.amount(e)[0]
        if c is None:                                                 # oranı görülmemiş dönem: en yakın bilinen kupon
            near = [(abs(_gap(e, q)), v[0]) for q, v in self.pay.items() if v[0] is not None]
            c = min(near)[1] if near else 0.0
        if self.d30:
            x, y = tr.to_date(a), tr.to_date(d)
            return c * min(1.0, ((y.year - x.year) * 360 + (y.month - x.month) * 30 + min(y.day, 30) - min(x.day, 30)) / self.d30)
        p, q = (a, 0.0), (e, c)
        for s, v in self.per.get(e, ()):                             # değişken faizlide oran dönem içinde değişir: gözlemler arası doğrusal
            if s <= d:
                p = (s, v)
            else:
                q = (s, v)
                break
        n = _gap(p[0], q[0])
        return p[1] + (q[1] - p[1]) * _gap(p[0], d) / n if n > 0 else q[1]

    def full(self, d: int) -> Optional[float]:
        """d gününün tam değeri. İşlem görmeyen günde temiz fiyat aynı kalır, faiz işler; kuponsuzda getiri aynı kalır."""
        i = bisect_right(self._days, d) - 1
        if i < 0:
            return None
        x, s = self.obs[self._days[i]]
        if self.typ == "KUPONSUZ":
            n0, n = _gap(s, self.mat), _gap(d, self.mat)
            return 100 / (1 + (100 / x - 1) * n / n0) if n0 > 0 and n > 0 and x > 0 else 100.0
        return (x + self.accrued(d)) * self.ratio(d)

    def daily(self, end: int) -> Tuple[List[int], List[float]]:
        """İlk fiyattan bugüne ya da itfaya her takvim gününün tam değeri."""
        if not self._days:
            return [], []
        a, z = tr.to_date(self._days[0]), tr.to_date(min(end, self.mat or end))
        ds = [tr.ymd(a + dt.timedelta(days=i)) for i in range((z - a).days + 1)]
        return ds, [self.full(d) for d in ds]

    def last(self) -> int:
        """Fiyatın görüldüğü son gün."""
        return self._days[-1] if self._days else 0

    def clean(self, d: int) -> Optional[float]:
        i = bisect_right(self._days, d) - 1
        return self.obs[self._days[i]][0] if i >= 0 else None

    # -- nakit akımı --
    def _then(self, d: int) -> Tuple[float, bool]:
        """Ödeme gününün katsayısı ve kesin olup olmadığı: TÜFE'si açıklanmamış aylarda bugünkü ya da beklenen enflasyonla."""
        if self.k is None:
            return 1.0, True
        ym, ix = d // 100, series.cpi_index()
        if ref_index(d) is None:
            return self.ratio(cal.today()), False
        return self.ratio(d), series._next(ym, -3) in ix and series._next(ym, -2) in ix

    def events(self, a: int, b: int) -> List[dict]:
        """(a, b] arasındaki kuponlar ve itfa: {d, typ KUPON|ITFA, x tutar ya da None, sure}"""
        out = []
        for e in self.kups:
            if a < e <= b:
                c, sure = self.amount(e)
                r, known = self._then(e)
                if c != 0:
                    out.append({"d": e, "typ": "KUPON", "x": None if c is None else c * r, "sure": sure and known})
        if self.mat and a < self.mat <= b and self.typ != "ALTIN":   # altına dayalıda itfa bedeli o günün altın fiyatıdır, burada bilinmez
            r, known = self._then(self.mat)
            out.append({"d": self.mat, "typ": "ITFA", "x": 100.0 * max(1.0, r), "sure": known})
        return out


    def mdur(self, d: int) -> Optional[float]:
        """Değiştirilmiş süre: getirisi 1 puan artınca değerinin yüzde kaç düşeceği. Yalnız bütün ödemeleri bugünden belli olan kâğıtta."""
        if self.typ not in ("KUPONSUZ", "SABIT") or not self.mat or self.mat <= d:
            return None
        fs = [(_gap(d, e["d"]) / 365, e["x"]) for e in self.events(d, self.mat)]
        px = self.full(d)
        if not px or any(x is None for _, x in fs):
            return None
        y = stats._bisect(lambda r: sum(x / (1 + r) ** n for n, x in fs) - px, -0.5, 10.0)
        return None if y is None else sum(n * x / (1 + y) ** n for n, x in fs) / px / (1 + y)


def _dates(p: Paper, seen: List[int], step: int) -> None:
    """Görülen kupon günlerini itfaya ve geriye doğru tamamlar."""
    ks = sorted(seen) or [p.mat]
    out = set(ks)
    for a, b in zip([_add(ks[0], -365 * BACK)] + ks, ks):
        e = _add(b, -step)
        while e > a and _gap(a, e) > step // 3:
            out.add(e)
            e = _add(e, -step)
    e = _add(ks[-1], step)
    while p.mat and _gap(e, p.mat) >= -step // 3:
        out.add(min(e, p.mat))
        e = _add(e, step)
    p.kups = sorted(out)


def _gov(isin: str) -> Optional[Paper]:
    b = bonds.book().get(isin) or bonds.parse(isin)
    rs = mdb.tuples("SELECT d,s,px,acc,kup,ratio FROM ttb WHERE isin=? AND market IN ('OPSN','OPSS') ORDER BY d, market DESC, val", isin) if b else []
    if not rs:
        return None
    p = Paper(isin, b.get("typ") or "", b["maturity"], b.get("ccy") or "TRY")
    seen: Dict[int, Dict[int, float]] = defaultdict(dict)
    rat = []
    for d, s, px, acc, kup, ra in rs:
        if px:
            p.obs[d] = (px, s or d)
        if s and kup and acc is not None:
            seen[kup][s] = acc
        if s and ra and p.typ == "TUFE":
            x = ref_index(s)
            if x:
                rat.append(ra / x)
    p.k = stats.median(rat)
    if p.typ == "KUPONSUZ":
        return p.close()
    fit = {}
    for e, q in seen.items():
        ss = sorted(q)
        s0, s1 = ss[max(0, len(ss) - 6)], ss[-1]
        if q[s1] > q[s0]:
            v = (q[s1] - q[s0]) / _gap(s0, s1)
            fit[e] = (q[s1] + v * _gap(s1, e), v, _gap(s1, e))
    span = stats.median([c / v for c, v, _ in fit.values()]) or bonds.PER
    step = min((91, bonds.PER, 364), key=lambda n: abs(n - span))
    for e, q in seen.items():
        s1 = max(q)
        n = _gap(s1, e)
        if e in fit:                                                  # oranı dönem başında belli olan değişken faizlide de birikim doğrusaldır, kupon kesindir
            c, v, _ = fit[e]
            even = len(q) > 4 and all(abs(a - (c - v * _gap(s, e))) < 0.002 for s, a in q.items())
            p.pay[e] = (round(c, 6), p.typ != "DEGISKEN" or n <= 7 or even)
        elif q[s1] > 0 and 0 <= n < step:                             # tek gözlem: dönem uzunluğu öteki dönemlerden
            p.pay[e] = (round(q[s1] * step / (step - n), 6), p.typ != "DEGISKEN")
        p.per[e] = sorted(q.items())
    cs = [c for c, _ in p.pay.values() if c is not None]
    if p.typ not in ("DEGISKEN", "ALTIN"):
        if cs and max(cs) - min(cs) < 0.02:
            p.c = stats.median(cs)
        elif not cs and b.get("coupon") is not None:                  # işlemiş faizi yazmayan bülten: fiyat ile getiriden çözülen kupon
            p.c = b["coupon"] / 2
    _dates(p, list(seen), step)
    return p.close()


def _euro(isin: str) -> Optional[Paper]:
    p, c = None, (bonds.eb_coupons().get(isin) or {}).get("c")
    for d in bonds.eb_days():
        b = bonds.eb_on(d).get(isin)
        if not b:
            continue
        if p is None:
            p = Paper(isin, "EURO", b["maturity"], b["ccy"])
            f, basis = bonds.eb_conv(b["ccy"])
            if c:
                m, i = tr.to_date(p.mat), 0
                p.c = c / f
                p.d30 = 360 // f if basis == "30/360" else 0
                while i <= BACK * f:
                    p.kups.insert(0, tr.ymd(stats.add_months(m, -12 // f * i)))
                    i += 1
        xs = [b[k] - p.accrued(tr.ymd(bonds.eb_settle(d, k))) for k in ("bid", "ask") if b.get(k)]
        if xs:
            p.obs[d] = (sum(xs) / len(xs), d)
    return p.close() if p else None


def _key(k: str) -> tuple:
    if k == "BOND":
        return bonds.stamp() + (len(series.cpi_index()),)
    return tuple(mdb.tuples("SELECT COUNT(*),MAX(fetched) FROM kv WHERE k LIKE 'eurobond:%'")[0])


def paper(sym: str) -> Optional[Paper]:
    """BOND:… ya da EUB:… → Paper; bültende ya da listede hiç geçmediyse None. Dönen nesne ortaktır: elle fiyat eklenecekse copy() al."""
    k, _, isin = sym.partition(":")
    if k not in ("BOND", "EUB"):
        return None
    v = _key(k)
    if sym not in _mem or _mem[sym][0] != v:
        if len(_mem) > 200:
            _mem.clear()
        _mem[sym] = (v, _gov(isin) if k == "BOND" else _euro(isin))
    return _mem[sym][1]


def marked(sym: str, own: List[Tuple[int, float]]) -> Optional[Paper]:
    """Elle girilen fiyatlar eklenmiş hâli."""
    p = paper(sym)
    if p is None or not own:
        return p
    q = Paper.__new__(Paper)
    q.__dict__.update(p.__dict__, obs=dict(p.obs))
    for d, x in own:
        q.mark(d, x)
    return q


def ahead(sym: str, days: int = 366) -> List[dict]:
    """Yarından başlayarak bu kadar gün içindeki ödemeler. Değişken faizlide oranı belli olmayan kupon, son bilinen kadar sayılır (sure: False)."""
    p, t = paper(sym), cal.today()
    es = p.events(t, _add(t, days)) if p else []
    seen = [(e, v[0]) for e, v in p.pay.items() if v[0] is not None] if p else []
    return [dict(e, x=max(seen)[1], sure=False) if e["x"] is None and seen else e for e in es]

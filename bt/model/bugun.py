"""Günün cümleleri: bir borsanın son seansını anlatan adaylar, her birinin kendi geçmişine göre ne kadar olağan dışı olduğu, aralarından seçilen üçü ve kendi
oynaklığına göre en sert hareketler.

Her adayın bir ölçüsü ve o ölçünün geçmişi vardır. Puan (0–100) bugünün o geçmişteki yeridir: 97, geçmiş günlerin %97'sinde ölçünün daha sönük kaldığını söyler.
Birkaç dönem ya da varlık arasından en uç olanı seçmek yüksek puanı kolaylaştırır; puan seçenek sayısına göre geri çekilir (_cek). Geçmişi EN_AZ günden kısa olan
ölçüden cümle kurulmaz: verisi az borsada cümle azalır, uydurulmaz. Cümledeki her sayı, komutunun açtığı ekrandaki sayıyla aynı yerden hesaplanır.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from bisect import bisect_right
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from . import bars, borsa, dunya as D, ev, gun, haberad, inst, kiyas, market, quotes, reg, stats, surum, ta, uyelik, wfin, yurtdisi
from .borsa import Borsa

SURUM = 1                       # aday ya da puan hesabı değişince artırılır; saklanmış cümleler yeniden kurulur
EN_AZ = 60                      # ölçünün geçmişinde en az bu kadar gözlem
YIL = 250                       # son bir yıl, işlem günü
SERT = 3.0                      # günlük değişimi, kendi son 60 gününün standart sapmasının bu kadar katı olan hareket olağan dışıdır
TABLO = 2.0                     # tabloya giren en küçük hareket, σ
SATIR = 6
ESIK = 50                       # günlerin yarısından daha az olağan dışı olan şey cümle olmaz
YORGUN, BAK = 0.1, 5            # son BAK seansta gösterilen cümlenin puanı, gösterildiği her seans için bu oranda iner
AZ_HISSE = 40                   # daha az hissesi olan borsada "hisselerin yüzde kaçı" cümlesi kurulmaz: 14 hissenin biri %7 eder
KUR_AZ = {"d1": 0.5, "w1": 1.0, "m1": 1.5, "m3": 2.0, "y1": 3.0}          # bundan küçük kur değişimi cümle olmaz (sabit kurda yüzde 0,9 bile kendi geçmişinin ucudur)
DONEM = (("d1", "bir günde", 1), ("w1", "bir haftada", 5), ("m1", "bir ayda", 21), ("m3", "üç ayda", 63), ("y1", "bir yılda", 250))
EMTIA = ("CMD:XAUUSD", "CMD:XAGUSD", "CMD:BRENT", "CMD:NG1", "CMD:HG1")


def yuzdelik(x: float, gecmis: Sequence[Optional[float]]) -> Optional[float]:
    """Geçmişteki değerlerin yüzde kaçı x'ten küçük; gözlem yetmiyorsa None."""
    v = [y for y in gecmis if y is not None]
    return 100 * sum(1 for y in v if y < x) / len(v) if len(v) >= EN_AZ else None


def uclar(p: Optional[float]) -> Optional[float]:
    """İki ucu da olağan dışı sayılan ölçüde puan: ortada 0, iki uçta 100."""
    return None if p is None else abs(2 * p - 100)


def pay(p: float) -> str:
    """Cümledeki yüzde. Yüze yuvarlanan pay 99 yazılır: "günlerin %100'ünde" ancak istisnasızsa doğrudur, onun cümlesi ayrıdır."""
    return tr.fmt(min(p, 99), 0)


def cek(p: float, n: float) -> float:
    """n seçenek arasından en ucu alınmış yüzdeliğin puanı: rastgele n sayının en büyüğü p'nin altında kalma olasılığı."""
    return 100 * (p / 100) ** n


def aday(k: str, konu: str, puan: Optional[float], s: str, cmd: str, tip: str, iz: str = "") -> Optional[dict]:
    """iz: aynı şeyi ertesi gün de söyleyecek cümlenin tanındığı ad; faizde dönemi de taşır."""
    return None if puan is None else {"k": k, "konu": konu, "p": round(min(puan, 99.9), 1), "s": s, "cmd": cmd, "tip": tip, "iz": iz or k}


def sec(xs: Sequence[Optional[dict]], n: int = 3, once: Sequence[Sequence[str]] = ()) -> List[dict]:
    """En olağan dışı n cümle; aynı konudan yalnız biri. Puanı ESIK'in altında kalan ölçü olağandır, cümlesi gösterilmez.
    once: önceki seanslarda gösterilenler. Bir yıllık değişim gibi yavaş ölçüler haftalarca uçta kalır; gösterildiği her gün için puanı YORGUN kadar iner, yerini yeni bir şeye bırakır."""
    son = list(once)[-BAK:]
    xs = sorted((x for x in xs if x and x["p"] >= ESIK), key=lambda x: (-x["p"] * (1 - YORGUN * sum(x["iz"] in g for g in son)), x["k"]))
    out: List[dict] = []
    for x in xs:
        if len(out) < n and all(x["konu"] != y["konu"] for y in out):
            out.append(x)
    return out


# --- günün girdisi --------------------------------------------------------------------------------------------------------
class Gun:
    """Borsanın son seansı: hisseler, genişlik ve ana endeksin kapanışları."""

    def __init__(self, b: Borsa):
        self.b, self.tr = b, b.id == "TR"
        self.d, self.sn = market.snap() if self.tr else yurtdisi.snap(b.id)
        if self.tr:
            self.sn = {c: dict(x, pct=x.get("d1")) for c, x in self.sn.items()}
        x = {"n": 0} if self.tr else (cache.read("wbrd:" + b.id) or ({},))[0]
        self.br: Dict[str, Any] = market.breadth(2 * YIL) if self.tr and self.sn else x
        if self.br.get("d") and self.br["d"][-1] != self.d:
            self.br = {}
        self.sym, self.ad = b.idx, kiyas.short(b.idx) if b.idx else ""
        self.id, self.ic = self._endeks()

    def _endeks(self) -> Tuple[List[int], List[float]]:
        if not self.sym:
            return [], []
        h = bars.maybe(self.sym, adj="split", fresh=False)
        d, c = [x for x, y in zip(h["d"], h["c"]) if y], [y for y in h["c"] if y]
        q = quotes.get(self.sym)
        if d and q["px"] and q["d"] and q["d"] > d[-1] and q["status"] == "eod":
            d, c = d + [q["d"]], c + [q["px"]]
        return d, c

    def buyuk(self) -> List[str]:
        """Hareketine bakılan hisseler: BIST'te 20 günlük ortalama hacmi 20 milyon TL'yi geçen; ötekilerde orta ve büyük şirketin günde en az 2 milyon dolar işlem gören ana payı.
        Kaynağın günün hacmini boş verdiği hisse (Apple, SAP) dışarıda kalmaz; hacmi bilinip de çok az olan kalır."""
        if self.tr:
            return [k for k, v in self.sn.items() if (v.get("val20") or 0) > gun.LIQUID]
        k = _dolar(self.b.ccy)
        ok = {a: v for a, v in self.sn.items() if not v.get("dup") and not v.get("pay") and (v.get("val20") or v.get("val") or 0) * (k or 0) >= 2e6 and (v.get("val") is None or v["val"] * (k or 0) >= 5e5)}
        for z in (4, 3, 2):
            q = [a for a, v in ok.items() if (v.get("sz") or 0) >= z]
            if len(q) >= 60:
                return q
        return list(ok)

    def kisa(self, c: str) -> str:
        """Cümlede geçen kısa ad: SAP.DE → SAP; kodu sayı olan şirketin (7203.T) adı."""
        k = c if self.tr or self.b.id == "US" else c.rpartition(".")[0]
        return k if not k[:1].isdigit() else haberad.kisa((inst.get("INT:" + c) or {}).get("name") or k)

    def izgara(self) -> Tuple[List[int], Dict[str, list]]:
        """(günler, {kod: kapanışlar}); BIST'te temettü geri eklenmiş, ötekilerde yalnız fiyat."""
        if self.tr:
            P = market.panel(2 * YIL + 20)
            return P.days, P.T
        if not hasattr(self, "_iz"):
            G = yurtdisi.grid(self.b.id)
            self._iz = G.days, {c: G.C[i] for i, c in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *yurtdisi._grp(self.b.id)) if i in G.C}
        return self._iz


def _dolar(ccy: str) -> Optional[float]:
    try:
        return wfin.fx(ccy, "USD")
    except (FetchError, UserError, ArithmeticError):
        return None


# --- endeks --------------------------------------------------------------------------------------------------------------
def _hareket(g: Gun) -> Optional[dict]:
    """Endeksin gününün son bir yıldaki yeri. Olağan günde cümle yok: değişim zaten başlıkta."""
    r = [(b / a - 1) * 100 for a, b in zip(g.ic[-YIL - 2:], g.ic[-YIL - 1:])]
    if len(r) < EN_AZ + 1:
        return None
    x, old = r[-1], r[:-1]
    p, k = yuzdelik(abs(x), [abs(y) for y in old]), sum(1 for y in old if (y > x if x > 0 else y < x))
    if p is None or k > 5 or not x:
        return None
    y = tr.pct(x, 2, True)
    s = (f"Son bir yılın en sert yükselişi: {g.ad}, {y}." if x > 0 else f"Son bir yılın en sert düşüşü: {g.ad}, {y}.") if not k else \
        f"Son bir yılda bundan sert yalnız {k} yükseliş var: {g.ad}, {y}." if x > 0 else f"Son bir yılda bundan sert yalnız {k} düşüş var: {g.ad}, {y}."
    return aday("hareket", "endeks", p, s, f"{g.sym} HP", f"Ölçü: günlük değişimin büyüklüğü, son {len(old)} işlem gününe göre")


def _seri(g: Gun) -> Optional[dict]:
    """Aynı yönde art arda kapanan günler."""
    c = g.ic[-2 * YIL - 1:]
    if len(c) < EN_AZ + 2:
        return None
    n, all_ = 0, []
    for a, b in zip(c, c[1:]):
        n = max(n, 0) + 1 if b > a else min(n, 0) - 1 if b < a else 0
        all_.append(n)
    k = abs(n)
    if k < 4:
        return None
    x = tr.pct((c[-1] / c[-1 - k] - 1) * 100, 1, True)
    return aday("seri", "endeks", yuzdelik(k, [abs(y) for y in all_[:-1]]), f"{g.ad}, {k} gündür art arda yükseliyor: toplam {x}." if n > 0 else f"{g.ad}, {k} gündür art arda düşüyor: toplam {x}.", f"{g.sym} HP",
                f"{tr.day(g.id[-1 - k])} kapanışı {tr.fmt(c[-1 - k], 2)}, son kapanış {tr.fmt(c[-1], 2)}. Ölçü: aynı yönde art arda kapanan gün sayısı, son iki yıla göre")


def _ortalama(g: Gun) -> Optional[dict]:
    """Uzun süre bir yanında kaldığı 200 günlük ortalamayı bugün geçti."""
    m = ta.sma(g.ic, 200)
    s = [None if y is None else x > y for x, y in zip(g.ic, m)]
    if len(s) < 200 + EN_AZ or s[-1] == s[-2]:
        return None
    n = 1
    while n + 1 < len(s) and s[-1 - n - 1] == s[-2]:
        n += 1
    if n < 20:                                       # ortalamanın çevresinde gidip gelme haber değildir
        return None
    son = s[-2 * YIL:]
    kez = sum(1 for a, b in zip(son, son[1:]) if a is not None and a != b)
    return aday("ortalama", "endeks", 100 * (1 - kez / len(son)), f"{g.ad}, {n} işlem günü sonra ilk kez 200 günlük ortalamasının üstünde kapattı." if s[-1] else f"{g.ad}, {n} işlem günü sonra ilk kez 200 günlük ortalamasının altında kapattı.", f"{g.sym} GP",
                f"Ölçü: endeksin ortalamanın öteki yanına geçmesi; son iki yılda {kez} kez oldu")


def _zirveden(g: Gun) -> Optional[dict]:
    """Son bir yılın zirvesine uzaklık; zirvenin kendisi ayrı cümledir."""
    c, d = g.ic, g.id
    if len(c) < YIL + EN_AZ:
        return None
    dd = []
    for i in range(max(YIL, len(c) - 3 * YIL), len(c)):
        dd.append((c[i] / max(c[i - YIL:i + 1]) - 1) * 100)
    x, old = dd[-1], dd[:-1]
    if x == 0:
        n = sum(1 for y in old if y == 0)
        return aday("zirveden", "uzaklik", 100 * (1 - n / len(old)), f"{g.ad} son bir yılın en yüksek kapanışını yaptı: {tr.fmt(c[-1], 2)}.", f"{g.sym} GP", f"Ölçü: son bir yılın zirvesinde kapanış; son {len(old)} işlem gününde {n} kez oldu") if len(old) >= EN_AZ else None
    j = max(range(len(c) - YIL - 1, len(c)), key=lambda i: c[i])
    return aday("zirveden", "uzaklik", uclar(yuzdelik(-x, [-y for y in old])), f"{g.ad} son bir yılın en yüksek kapanışından {tr.pct(-x, 1)} aşağıda; o kapanış {tr.day(d[j])} günü {tr.fmt(c[j], 2)} idi.", f"GUN d={g.d}" if g.tr and g.d == d[-1] else f"{g.sym} GP",
                f"Ölçü: bir yıllık en yüksek kapanışa uzaklık, son {len(old)} işlem gününe göre; zirvenin çok yakını da çok uzağı da olağan dışıdır")


def _oynaklik(g: Gun) -> Optional[dict]:
    """HVT ekranındaki 20 günlük oynaklık ve beş yıllık yüzdeliği."""
    if len(g.ic) < 2 * YIL:
        return None
    v = reg.vol_close(g.ic, 20, stats.DAYS)
    a = bisect_right(g.id, g.id[-1] - 50000)
    pool = [x for x in v[a:] if x is not None]
    x, p = v[-1], stats.rank_pct(v[-1], pool) if v[-1] is not None and len(pool) >= EN_AZ else None
    if p is None:
        return None
    yil = "son 5 yılda" if a else f"{tr.month(g.id[0] // 100)} sonrasında"
    s = f"{g.ad} oynak bir dönemde: son 20 günün oynaklığı {tr.pct(x, 1)}, {yil} günlerin %{tr.suf(pay(p), 'nden')} yüksek." if p >= 50 else f"{g.ad} sakin bir dönemde: son 20 günün oynaklığı {tr.pct(x, 1)}, {yil} günlerin %{tr.suf(pay(100 - p), 'nden')} düşük."
    return aday("oynaklik", "oynaklik", uclar(p), s, f"{g.sym} HVT", "Ölçü: günlük getirinin son 20 gündeki standart sapması, yıllığa çevrilmiş; hem çok sakin hem çok oynak dönem olağan dışıdır")


# --- genişlik -------------------------------------------------------------------------------------------------------------
def _dar(g: Gun) -> Optional[dict]:
    """Endeks ile hisselerin çoğunluğu 200 günlük ortalamanın iki ayrı yanında; değilse ortalamasının üstündekilerin oranı uçta mı.
    x bütün hisselerin oranıdır (TOP ve BRD kutusu). Oranın geçmişi BRD çizgisidir ve borsa yeterince büyükse yalnız orta ve büyük şirketleri sayar; geçmişle kıyaslayan cümle bu yüzden onlardan söz eder."""
    p = g.br.get("p200") or [None]
    if not g.sn or p[-1] is None or sum(1 for v in g.sn.values() if v.get("sma200") is not None) < AZ_HISSE:
        return None
    x, m, by, cmd = market.above(g.sn.values(), "sma200"), dict(zip(g.id, ta.sma(g.ic, 200))), dict(zip(g.id, g.ic)), f"BRD m={g.b.id}"
    ust = lambda d: None if not m.get(d) or not by.get(d) else by[d] > m[d]
    son = ust(g.d)
    if x is None:
        return None
    if son is not None and (max(x, p[-1]) < 45 if son else min(x, p[-1]) > 55):
        gap = [None if ust(d) is None or v is None else (50 - v if ust(d) else v - 50) for d, v in zip(g.br["d"], p)]
        q, n = yuzdelik(gap[-1], gap[:-1]) if gap[-1] is not None else None, tr.suf(tr.fmt(x, 0))
        return aday("dar", "genislik", q, f"{g.ad}, 200 günlük ortalamasının üstünde ama hisselerin yalnız %{n} öyle: endeksi büyük şirketler taşıyor." if son else f"{g.ad}, 200 günlük ortalamasının altında ama hisselerin %{n} üstünde: endeksi büyük şirketler aşağı çekiyor.", cmd,
                    f"Ölçü: endeks ile hisselerin çoğunluğunun ayrışması, bu oranın bilindiği son {sum(1 for y in gap[:-1] if y is not None)} işlem gününe göre")
    old, q = [y for y in p[:-1] if y is not None], yuzdelik(p[-1], p[:-1])
    if q is None:
        return None
    buyuk = not g.tr and sum(1 for v in g.sn.values() if (v.get("sz") or 0) >= 3) >= 50          # yurtdisi.breadth ile aynı kural
    kim, n, z = "Orta ve büyük şirketlerin" if buyuk else "Hisselerin", len(old), tr.suf(tr.fmt(p[-1] if buyuk else x, 0))
    ustun = 100 * sum(1 for y in old if y > p[-1]) / n
    if q >= 50:
        s = f"{kim} %{z} 200 günlük ortalamasının üstünde; bu oran son {n} işlem gününün %{tr.suf(pay(q), 'nde')} daha düşüktü." if q < 100 else f"{kim} %{z} 200 günlük ortalamasının üstünde: son {n} işlem gününün en yüksek oranı."
    else:
        s = f"{kim} yalnız %{z} 200 günlük ortalamasının üstünde; bu oran son {n} işlem gününün %{tr.suf(pay(ustun), 'nde')} daha yüksekti." if ustun < 100 else f"{kim} yalnız %{z} 200 günlük ortalamasının üstünde: son {n} işlem gününün en düşük oranı."
    return aday("dar", "genislik", uclar(q), s, cmd, "Ölçü: 200 günlük ortalamasının üstündeki hisselerin oranı")


def _gunluk(g: Gun) -> Optional[dict]:
    """Yükselen ve düşenlerin payı; endeks bir yana, çoğunluk öteki yana gittiyse o ayrışma."""
    up, dn = g.br.get("up") or [], g.br.get("dn") or []
    if len(up) < EN_AZ + 1:
        return None
    v = [x["pct"] for x in g.sn.values() if x.get("pct") is not None]
    a, b = (up[-1], dn[-1]) if g.tr else (sum(1 for y in v if y > 0), sum(1 for y in v if y < 0))
    fark = [100 * u / (u + q) - 50 if u + q else None for u, q in zip(up, dn)][-YIL - 1:]
    if a + b < AZ_HISSE or fark[-1] is None:
        return None
    ir = {d: (y / x - 1) * 100 for x, y, d in zip(g.ic, g.ic[1:], g.id[1:])}
    r, cmd = ir.get(g.d), f"BRD m={g.b.id}"
    if r is not None and abs(r) >= 0.1 and (a - b) * r < 0 and abs(100 * a / (a + b) - 50) >= 5:
        ters = [None if ir.get(d) is None or y is None else (-y if ir[d] > 0 else y) for d, y in zip(g.br["d"][-len(fark):], fark)]
        s = f"Endeks {tr.pct(r, 2, True)} ama çoğunluk düştü: {tr.fmt(b, 0)} hisse düştü, {tr.fmt(a, 0)} hisse yükseldi." if r > 0 else f"Endeks {tr.pct(r, 2, True)} ama çoğunluk yükseldi: {tr.fmt(a, 0)} hisse yükseldi, {tr.fmt(b, 0)} hisse düştü."
        return aday("gunluk", "genislik", yuzdelik(ters[-1], ters[:-1]) if ters[-1] is not None else None, s, cmd, "Ölçü: hisselerin çoğunluğunun endeksin tersine gitmesi, son bir yılın günlerine göre")
    p = yuzdelik(abs(fark[-1]), [None if y is None else abs(y) for y in fark[:-1]])
    n = 100 * max(a, b) / (a + b)
    s = f"Yükseliş yaygın: {tr.fmt(a, 0)} hisse yükseldi, {tr.fmt(b, 0)} hisse düştü." if a > b and n >= 65 else f"Düşüş yaygın: {tr.fmt(b, 0)} hisse düştü, {tr.fmt(a, 0)} hisse yükseldi." if b > a and n >= 65 else ""
    return aday("gunluk", "genislik", p, s, cmd, "Ölçü: yükselen ile düşen hisse sayısının farkı, son bir yılın günlerine göre") if s else None


def _uclarda(g: Gun) -> Optional[dict]:
    """Bir günde yeni zirve ya da yeni dip yapan hisselerin sayısı."""
    hi, lo = (g.br.get("hi") or [])[-YIL - 1:], (g.br.get("lo") or [])[-YIL - 1:]
    if len(hi) < EN_AZ + 1 or len(g.sn) < AZ_HISSE:
        return None
    a, b = yuzdelik(hi[-1], hi[:-1]), yuzdelik(lo[-1], lo[:-1])
    if a is None or b is None or max(hi[-1], lo[-1]) < 5:
        return None
    up, p = a >= b, max(a, b)
    n, sure = (hi if up else lo)[-1], "son bir yılın" if g.tr else "son 60 günün"
    if p < 60:
        return None
    n = tr.fmt(n, 0)
    if p < 100:
        s = f"{n} hisse {sure} en yükseğinde kapattı; bir yıldaki günlerin %{tr.suf(pay(p), 'nde')} bu sayı daha azdı." if up else f"{n} hisse {sure} en düşüğünde kapattı; bir yıldaki günlerin %{tr.suf(pay(p), 'nde')} bu sayı daha azdı."
    else:
        s = f"{n} hisse {sure} en yükseğinde kapattı; bir yılda hiçbir gün bu kadar çok olmamıştı." if up else f"{n} hisse {sure} en düşüğünde kapattı; bir yılda hiçbir gün bu kadar çok olmamıştı."
    return aday("uclarda", "uclar", cek(p, 2), s, f"BRD m={g.b.id}", "Ölçü: o gün yeni zirve ya da yeni dip yapan hisselerin sayısı")


def _hacim(g: Gun) -> Optional[dict]:
    """Pay piyasasının hacmi, önceki 20 günün ortalamasına göre. Gün gün toplam yalnız BIST'te var."""
    if not g.tr or not g.sn:
        return None
    P = market.panel(gun.DEPTH)
    n = min(len(P.days), YIL + 21)
    t = [0.0] * n
    for v in P.V.values():
        for i, x in enumerate(v[-n:]):
            t[i] += x or 0
    r = [t[i] / (sum(t[i - 20:i]) / 20) for i in range(20, n) if sum(t[i - 20:i])]
    if len(r) < EN_AZ + 1:
        return None
    p = yuzdelik(r[-1], r[:-1])
    n = tr.fmt(abs(r[-1] - 1) * 100, 0)
    s = f"İşlem hacmi {tr.big(t[-1])} TL: son 20 günün ortalamasından %{n} çok." if r[-1] >= 1 else f"İşlem hacmi {tr.big(t[-1])} TL: son 20 günün ortalamasından %{n} az."
    return aday("hacim", "hacim", uclar(p), s, f"GUN d={g.d}", "Ölçü: günün işlem değerinin önceki 20 günün ortalamasına oranı, son bir yıla göre")


# --- sektör, sert hareketler, dünya -------------------------------------------------------------------------------------------
def _sektor(g: Gun) -> Optional[dict]:
    """Üç aylık getirisi en uçtaki sektör. Geçmişi: bütün sektörlerin son bir yıldaki 13 haftalık değişimleri."""
    ss = [s for s in (market.sectors() if g.tr else yurtdisi.sectors(g.sn)) if s.get("m3") is not None and s["n"] >= 5 and s["sector"] not in ("Diğer", "Sınıflanmamış") and s["mcap"]]
    if len(ss) < 5:
        return None
    days, C = g.izgara()
    js = list(range(len(days) - 1, -1, -5))[::-1][-(52 + 13):]
    A: Dict[str, List[float]] = {}
    B: Dict[str, List[float]] = {}
    caps = market.float_caps(g.sn) if g.tr else {k: v.get("mcap_s") for k, v in g.sn.items()}
    for c, x in g.sn.items():
        w = caps.get(c)
        if not w or c not in C:
            continue
        f = ta._fill(C[c])[0]
        v, e = [f[j] for j in js], f[-1]
        s = str(x.get("sector") or "")
        a, b = A.setdefault(s, [0.0] * len(js)), B.setdefault(s, [0.0] * len(js))
        for q in range(1, len(js)):
            y, z = v[q - 1], v[q]
            if y and z and 0.2 < z / y < 5:
                a[q] += w * y / e                            # type: ignore[operator]
                b[q] += w * z / e                            # type: ignore[operator]
    gec = []
    for s in {x["sector"] for x in ss} & set(A):
        lv, out = 1.0, []
        for q, (y, z) in enumerate(zip(A[s], B[s])):
            lv *= z / y if y else 1
            out.append(lv)
        gec += [abs(out[i] / out[i - 13] - 1) * 100 for i in range(13, len(out) - 1)]
    en = max(ss, key=lambda s: abs(s["m3"]))
    p = yuzdelik(abs(en["m3"]), gec)
    if p is None:
        return None
    x, ad, iyi = tr.pct(en["m3"], 1, True), en["sector"], en["m3"] == max(s["m3"] for s in ss)
    q = [(w - w / (1 + v["m3"] / 100), c) for c, v in g.sn.items() for w in [caps.get(c)] if w and v.get("sector") == ad and v.get("m3") is not None and v["m3"] > -100]
    t, (w, c) = sum(y for y, _ in q), max(q, key=lambda y: abs(y[0])) if q else (0.0, "")
    if t and w / t > 0.6:                             # bir sektörün ortalamasını tek şirket belirlemişse adı söylenir
        s = f"{ad} hisseleri üç ayda {x}: {len(ss)} sektörün en iyisi, yükselişin çoğu {g.kisa(c)} hissesinden." if iyi else f"{ad} hisseleri üç ayda {x}: {len(ss)} sektörün en kötüsü, düşüşün çoğu {g.kisa(c)} hissesinden."
    else:
        s = f"{ad} hisseleri üç ayda {x}: {len(ss)} sektörün en iyisi." if iyi else f"{ad} hisseleri üç ayda {x}: {len(ss)} sektörün en kötüsü."
    return aday("sektor", "sektor", cek(p, 3), s, f"MKT m={g.b.id} sec={ad}", "Ölçü: sektörün üç aylık getirisi, piyasa değeriyle ağırlıklı; bütün sektörlerin son bir yıldaki üç aylık değişimlerine göre")


def _sapma(C: Dict[str, list], codes: Sequence[str], n: int) -> Tuple[List[int], Dict[str, Tuple[float, float]]]:
    """(son n günün her birinde SERT katını aşan hisse sayısı, {kod: (son günden önceki σ, son gün dahil σ)}, yüzde). σ, gun.stocks'taki gibi hareketten önceki 60 günün
    günlük getirilerinin standart sapmasıdır: hareketin kendisi kendi ölçüsüne girmez, ardışık iki günün fiyatı yoksa o gün sayılmaz, en az 20 gözlem istenir."""
    say, sd = [0] * n, {}
    for c in codes:
        x = C.get(c)
        if not x or not x[-1]:
            continue
        N, a = len(x), max(1, len(x) - n - 82)
        A, B, K = [0.0], [0.0], [0]                      # a'dan başlayan getirilerin birikimli toplamı, kareleri ve sayısı
        for k in range(a, N):
            y = x[k] / x[k - 1] - 1 if x[k] and x[k - 1] else None
            A.append(A[-1] + (y or 0))
            B.append(B[-1] + (y or 0) ** 2)
            K.append(K[-1] + (y is not None))

        def s(j: int) -> Optional[float]:
            z, u = j - a + 1, max(0, j - 60 - a)
            m = K[z] - K[u] if z > 0 else 0
            v = (B[z] - B[u] - (A[z] - A[u]) ** 2 / m) / (m - 1) if m >= 20 else 0.0
            return math.sqrt(v) if v > 1e-12 else None

        j, son = None, None
        for i in range(max(0, N - n - 21), N):
            if not x[i]:
                continue
            if j is not None and i - j <= 20 and i >= N - n:
                son = s(j)
                if son and abs(x[i] / x[j] - 1) >= SERT * son:
                    say[n - N + i] += 1
            j = i
        yeni = s(N - 1)
        if son and yeni:
            sd[c] = round(son * 100, 4), round(yeni * 100, 4)
    return say, sd


def _sert(g: Gun, say: List[int], n: int) -> Optional[dict]:
    """Kendi sıradan gününün SERT katını aşan şirketlerin sayısı: fırtınalı gün de, neredeyse kimsenin oynamadığı gün de haberdir. Aynı iki sayı hareketler tablosunun altında yazar."""
    if n < 60 or len(say) < EN_AZ + 1:
        return None
    k, old = say[-1], say[:-1]
    ort, tip = sum(old) / len(old), f"Ölçü: günlük değişimi, önceki 60 gününün standart sapmasının {SERT:.0f} katını aşan şirketlerin sayısı; {n} şirket içinde"
    if k >= max(3, ort):
        return aday("sert", "sert", yuzdelik(k, old), f"{tr.fmt(k, 0)} şirket sıradan gününün üç katından sert oynadı; bir yılın ortalaması günde {tr.fmt(ort, 1)}.", f"MOST m={g.b.id}", tip)
    if ort < 3:
        return None
    s = f"Sakin gün: {tr.fmt(n, 0)} şirketten hiçbiri sıradan gününün üç katından sert oynamadı; bir yılın ortalaması günde {tr.fmt(ort, 1)}." if not k else \
        f"Sakin gün: sıradan gününün üç katından sert oynayan yalnız {k} şirket var; bir yılın ortalaması günde {tr.fmt(ort, 1)}."
    return aday("sert", "sert", 100 * sum(1 for y in old if y > k) / len(old), s, f"MOST m={g.b.id}", tip)


def _dunya(g: Gun) -> Optional[dict]:
    """Endeksin dünyanın en çok izlenen endeksinden ayrışması, ikisi de dolarla: ABD için kıyas Avrupa'nın Stoxx 600'ü."""
    o = "W:SXXP" if g.b.id == "US" else "W:SPX"
    s = 0 if not g.id else g.id[-1] - 40000
    f, h = D.usd(g.b.ccy, s), D.usd((inst.get(o) or {}).get("ccy") or "USD", s)
    d, c = D.closes(o, s)
    if not g.id or not f or not h or len(d) < YIL:
        return None
    a, k = D.periods(g.id, g.ic, f), D.periods(d, c, h)
    x = [(q, y * f(q)) for q, y in zip(g.id, g.ic) if f(q)]          # type: ignore[operator]
    fo = bars.asof(d, [None if not h(q) else y * h(q) for q, y in zip(d, c)])          # type: ignore[operator]
    best = None
    for key, soz, n in DONEM[1:]:
        if a.get(key) is None or k.get(key) is None or len(x) < n + EN_AZ:
            continue
        v = [(y, fo(q)) for q, y in x]
        old = [abs(v[i][0] / v[i - n][0] - v[i][1] / v[i - n][1]) * 100 for i in range(max(n, len(v) - 3 * YIL), len(v) - 1) if v[i][1] and v[i - n][1]]
        p = yuzdelik(abs(a[key] - k[key]), old)          # type: ignore[operator]
        if p is not None and (best is None or p > best[0]):
            best = (p, key, soz, a[key], k[key])
    if not best:
        return None
    p, key, soz, y, z = best
    r, w = tr.pct(y, 1, True), tr.pct(z, 1, True)
    if g.b.id == "US":
        c = f"{g.ad}, {soz} Avrupa'nın önüne geçti: {r}, Stoxx 600 ise dolarla {w}." if y > z else f"{g.ad}, {soz} Avrupa'nın gerisinde kaldı: {r}, Stoxx 600 ise dolarla {w}."
    else:
        c = f"{g.ad}, {soz} S&P 500'ün önüne geçti: dolarla {r}, S&P 500 ise {w}." if y > z else f"{g.ad}, {soz} S&P 500'ün gerisinde kaldı: dolarla {r}, S&P 500 ise {w}."
    return aday("dunya", "dunya", cek(p, 2), c, f"WEI ccy=usd p={key}", "Ölçü: iki endeksin dolar getirisi arasındaki fark, son üç yıla göre", "dunya:" + key)


# --- faiz, kur, emtia: borsa kapalıyken de değişir, ekran açılırken hesaplanır --------------------------------------------------------
def _uc(sym: str, fark: bool = False) -> Optional[Tuple[float, str, str, float, float]]:
    """Dönem değişimlerinden kendi son üç yılına göre en uçtaki: (yüzdelik, dönem, söz, değişim, son değer)."""
    try:
        q = quotes.get(sym)
        d, c = D.closes(sym, (q["d"] or 0) - 50000)
    except (FetchError, UserError):
        return None
    if len(d) < EN_AZ + 5 or q["px"] is None or q["status"] == "stale":
        return None
    if q["d"] and q["d"] > d[-1]:
        d, c = list(d) + [q["d"]], list(c) + [q["px"]]
    elif q["d"] == d[-1]:
        c = list(c[:-1]) + [q["px"]]
    per, best = D.periods(d, c, diff=fark), None
    for key, soz, n in DONEM:
        x = per.get(key)
        if x is None or len(c) < n + EN_AZ:
            continue
        old = [abs(c[i] - c[i - n]) if fark else abs(c[i] / c[i - n] - 1) * 100 for i in range(max(n, len(c) - 3 * YIL), len(c) - 1) if c[i] and c[i - n]]
        p = yuzdelik(abs(x), old)
        if p is not None and (best is None or p > best[0]):
            best = (p, key, soz, x, q["px"])
    return best


def _faiz(b: Borsa) -> Optional[dict]:
    s = ev.on_yil(ev.of(b.id))
    x = _uc(s, True)
    if not x:
        return None
    ad = (inst.get(s) or {})["name"].replace(" 10 yıl", "")
    y, soz, bp = tr.pct(x[4], 2), x[2], tr.fmt(x[3] * 100, 0, True)
    return aday("faiz", "faizkur", cek(x[0], 2), f"Borçlanmak {soz} pahalılaştı: {ad} 10 yıllık faizi, {bp} baz puan ile {y}." if x[3] > 0 else f"Borçlanmak {soz} ucuzladı: {ad} 10 yıllık faizi, {bp} baz puan ile {y}.", "WB",
                "100 baz puan 1 yüzde puandır. Ölçü: faizin bir gün ile bir yıl arasındaki dönemlerde değişimi, kendi son üç yılına göre; en uçtaki dönem yazılır", "faiz:" + x[1])


def _kur(b: Borsa) -> Optional[dict]:
    s = "FX:DXY" if b.ccy == "USD" else D.usd_pair(b.ccy)[0]
    x = _uc(s) if s else None
    if not x or abs(x[3]) < KUR_AZ[x[1]]:
        return None
    r = inst.get(s) or {}
    ad, y, soz, w = r["name"], tr.fmt(x[4], inst.decimals(r)), x[2], tr.pct(x[3], 1, True)
    return aday("kur", "faizkur", cek(x[0], 2), f"Dolar {soz} güçlendi: {ad}, {w} ile {y}." if (x[3] > 0) == s.startswith(("FX:USD", "FX:DXY")) else f"Dolar {soz} zayıfladı: {ad}, {w} ile {y}.", f"{s} DES",
                "Ölçü: kurun bir gün ile bir yıl arasındaki dönemlerde değişimi, kendi son üç yılına göre; en uçtaki dönem yazılır", "kur:" + x[1])


def _emtia(b: Borsa) -> Optional[dict]:
    q = [(x, s) for s in EMTIA if inst.get(s) for x in [_uc(s)] if x]
    if not q:
        return None
    x, s = max(q, key=lambda t: t[0][0])
    ad, y, soz, w = (inst.get(s) or {})["name"], tr.fmt(x[4], 2), x[2], tr.pct(x[3], 1, True)
    return aday("emtia", "emtia", cek(x[0], 2 * len(q)), f"{ad}, {soz} pahalandı: {w} ile {y} dolar." if x[3] > 0 else f"{ad}, {soz} ucuzladı: {w} ile {y} dolar.", "EMT", "Ölçü: altın, gümüş, bakır, petrol ve doğal gazın bir gün ile bir yıl arasındaki dönemlerde değişimi, kendi son üç yılına göre; en uçtaki yazılır", f"emtia:{s}:{x[1]}")


CANLI: Tuple[Callable[[Borsa], Optional[dict]], ...] = (_faiz, _kur, _emtia)
ENDEKS: Tuple[Callable[[Gun], Optional[dict]], ...] = (_hareket, _seri, _ortalama, _zirveden, _oynaklik, _dunya)
HISSE: Tuple[Callable[[Gun], Optional[dict]], ...] = (_dar, _gunluk, _uclarda, _hacim, _sektor)


# --- endeksi kim taşıdı ----------------------------------------------------------------------------------------------------
def katkilar(b: Borsa) -> Tuple[List[Tuple[str, float]], str]:
    """([(kod, endekse katkısı, yüzde puan)], IMOV komutu); IMOV ekranındaki sayılar. Üye listesi yoksa boş."""
    if b.id == "TR":
        ms, sn = mdb.col("SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL"), market.snap(True)[1]
        fl = market.float_caps(ms)
        q = [(m, fl[m], sn[m]["pct"]) for m in ms if fl.get(m) and (sn.get(m) or {}).get("pct") is not None]
        t = sum(w / (1 + r / 100) for _, w, r in q)          # type: ignore[operator]
        return sorted(((m, (w - w / (1 + r / 100)) / t * 100) for m, w, r in q), key=lambda x: -x[1]) if t else [], "XU100 IMOV"          # type: ignore[operator]
    ix = uyelik.by_sym(b.idx) if b.idx else None
    if not ix or not uyelik.members(ix.id):
        return [], ""
    return [(x["code"], x["pp"]) for x in uyelik.moves(ix.id)["rows"]], f"{b.idx} IMOV"


def tasiyan(xs: Sequence[Tuple[str, float]], pct: Optional[float], ad: str, kisa: Callable[[str], str] = str) -> str:
    """Endeksin gününü hangi hisselerin taşıdığı, tek cümle. xs: (kod, katkı), büyükten küçüğe. Üyelerden hesaplanan toplam gerçek değişime yakın değilse cümle kurulmaz."""
    top = sum(p for _, p in xs)
    if len(xs) < 15 or pct is None or abs(top - pct) > max(0.15, abs(pct) / 3):
        return ""
    a = "" if not xs else kisa(xs[0][0])
    z = "" if not xs else kisa(xs[-1][0])
    if abs(pct) < 0.1 or top * pct <= 0:
        return f"En çok yukarı çeken {a}, en çok aşağı çeken {z}." if xs[0][1] > 0 > xs[-1][1] else ""
    q = [x for x in (xs if pct > 0 else xs[::-1]) if x[1] * pct > 0][:6]
    pay, k = 0.0, 0
    for k, (_, p) in enumerate(q, 1):
        pay += p / top * 100
        if k >= 3 and pay >= 33:
            break
    ks = gun.names([kisa(c) for c, _ in q[:k]])
    if pay >= 100:
        return f"{ks} olmasa {ad} günü ekside bitirirdi." if pct > 0 else f"{ks} olmasa {ad} günü artıda bitirirdi."
    n = tr.suf(tr.fmt(pay, 0))
    return f"Yükselişin %{n} {k} hisseden: {ks}." if pct > 0 else f"Düşüşün %{n} {k} hisseden: {ks}."


def tasi(b: Borsa, d: int, pct: float, kisa: Callable[[str], str], v: Optional[dict] = None) -> Tuple[str, str]:
    """(cümle, komut): d gününde pct değişen endeksi taşıyanlar. Kapanışınki saklanandan (v) okunur; seans sürerken bir dakika bellekte kalır."""
    q = (v or {}).get("tas")
    if q and v["d"] == d and abs(q[0] - pct) < 0.005:          # type: ignore[index]
        return q[1], q[2]
    x = _tasi.get(b.id)
    if not x or x[0] != (d, pct) or time.time() - x[1] > 60:
        xs, cmd = katkilar(b)
        s = tasiyan(xs, pct, kiyas.short(b.idx), kisa)
        x = _tasi[b.id] = (d, pct), time.time(), (s, cmd if s else "")
    return x[2]


_tasi: Dict[str, Tuple[Tuple[int, float], float, Tuple[str, str]]] = {}


# --- hesap ve saklama --------------------------------------------------------------------------------------------------------
def damga(b: Borsa) -> str:
    """Cümlelerin bağlı olduğu veri: son gün, fiyatların sürümü, hesabın sürümü."""
    if b.id == "TR":
        return f"{SURUM}.{surum.rev()}.{mdb.val('SELECT MAX(d) FROM snap', default=0)}"
    x = [mdb.val("SELECT fetched FROM kv WHERE k=?", k + b.id, default=0) for k in ("wbrd:", "wsum:")]
    return f"{SURUM}.{surum.HESAP}.{x[0]:.0f}.{x[1]:.0f}"


def uret(b: Borsa) -> dict:
    """{d: seans günü, aday: puana göre sıralı cümleler, sd: {kod: (σ, son gün dahil σ)}, sert: [SERT katını aşan şirket sayısı, son bir yılın günlük ortalaması],
    tas: [endeksin günü %, taşıyanların cümlesi, komutu], once: [[gün, o gün gösterilenler]], son: bu seansta gösterilenler, sure: hesap süresi}"""
    t0 = time.time()
    g = Gun(b)
    out = [f(g) for f in ENDEKS]
    say: List[int] = []
    sd: Dict[str, Tuple[float, float]] = {}
    ks = g.buyuk() if g.sn else []
    if g.sn:
        out += [f(g) for f in HISSE]
        days, C = g.izgara()
        if days and days[-1] == g.d:
            say, sd = _sapma(C, ks, YIL)
            while say and not say[0]:                    # geçmişin 60 günden kısa olduğu ilk günler
                say.pop(0)
            out.append(_sert(g, say, len(ks)))
    xs, gun_ = sorted((x for x in out if x), key=lambda x: -x["p"]), g.d or (g.id[-1] if g.id else 0)
    r = (g.ic[-1] / g.ic[-2] - 1) * 100 if len(g.ic) > 1 and g.id[-1] == g.d else None
    try:
        tas = [round(r, 4), *tasi(b, g.d, r, g.kisa)] if r is not None else None
    except (FetchError, NoData, UserError):
        tas = None
    once = _once((cache.read("bugun:" + b.id) or ({},))[0], gun_)
    return {"d": gun_, "aday": xs, "tas": tas, "sd": sd, "sert": [say[-1], round(sum(say[:-1]) / len(say[:-1]), 1)] if len(ks) >= 60 and len(say) > EN_AZ else None,
            "once": once, "son": [x["iz"] for x in sec(xs + canli(b), once=[v for _, v in once])], "sure": round(time.time() - t0, 2)}


def _once(eski: dict, d: int) -> List[list]:
    """d seansından önce gösterilenler, [[gün, izler]]; iki haftadan eskisi unutulur."""
    x = [q for q in eski.get("once") or [] if q[0] < d] + ([[eski["d"], eski["son"]]] if eski.get("son") and eski["d"] < d else [])
    return [q for q in x if q[0] >= tr.ymd(tr.to_date(d) - dt.timedelta(days=14))][-BAK:] if d else []


def hareketler(v: dict, d: int, sn: Dict[str, dict], n: int = SATIR) -> List[Tuple[str, float, float]]:
    """[(kod, günün değişimi %, σ katı)]: kendi olağan gününe göre en sert hareketler. v: uret'in sonucu; d, sn: borsanın eldeki son hali, seans sürüyorsa o ana kadarki."""
    j = 0 if d <= v["d"] else 1                     # yeni seansın hareketi, dün dahil son 60 günün oynaklığıyla ölçülür
    q = [(c, sn[c]["pct"], sn[c]["pct"] / s[j]) for c, s in v["sd"].items() if (sn.get(c) or {}).get("pct") is not None and s[j]]
    return sorted((x for x in q if abs(x[2]) >= TABLO), key=lambda x: (-abs(x[2]), x[0]))[:n]


def oku(b: Borsa, wait: float = 0) -> Optional[dict]:
    """Saklanan sonuç; eskiyse arkada yenilenir ve o arada eskisi verilir. Hiç yoksa None."""
    k = "bugun:" + b.id
    v = cache.keep(k, damga(b), lambda: uret(b), src="Hesaplandı", wait=wait)
    if v is None:
        x = cache.read(k)
        v = x[0] if x and x[2].startswith(f"{SURUM}.") else None
    return v


def canli(b: Borsa) -> List[dict]:
    """Borsa kapalıyken de değişen faiz, kur ve emtia adayları; bir dakika bellekte kalır."""
    x = _canli.get(b.id)
    if not x or time.time() - x[0] > 60:
        x = _canli[b.id] = (time.time(), [y for y in (f(b) for f in CANLI) if y])
    return x[1]


_canli: Dict[str, Tuple[float, List[dict]]] = {}


def hazirla(ctx) -> str:
    """Arka plan işi: verisi değişen her borsanın cümleleri yeniden kurulur; açık ekran sonucu bir sonraki yenilenişinde görür."""
    n = 0
    bs = [b for b in borsa.every() if (cache.read("bugun:" + b.id) or (0, 0, ""))[2] != damga(b)]
    for i, b in enumerate(bs):
        if ctx.stopping:
            break
        ctx.step(i, len(bs), b.country)
        if b.id != "TR" and not cache.read("wsum:" + b.id):
            continue                                 # bu borsanın listesi daha inmedi
        cache.write("bugun:" + b.id, uret(b), "Hesaplandı", damga(b))
        n += 1
    return f"{n} borsanın günü yazıldı" if n else "Değişen borsa yok"

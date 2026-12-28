"""Portföyün hüküm cümleleri: ekranın başında, hesaptan kuralla kurulan en önemli dört cümle.

Her kural bir ölçüyü eşiğiyle karşılaştırır, cümleyi ve puanını döndürür; eşiğin altında ya da veri eksikken None. Puan “bunu bilmesen ne kaybederdin”i
sıralar. Her aileden sınırlı sayıda cümle seçilir ki dördü de aynı şeyi söylemesin. Cümledeki her sayı ya aynı ekranda ya da cümlenin açtığı ekranda durur.
Yatırım tavsiyesi verilmez: ne olduğu söylenir, ne yapılacağı söylenmez.
"""
from __future__ import annotations

from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr

Para = Callable[[float], str]
EN_AZ_GUN = 365                                                      # yıllık getiri bundan kısa geçmişle söylenmez


class Hukum(NamedTuple):
    id: str
    aile: str        # yapi | kayip | kiyas | para
    puan: float
    n: str           # cümle
    tip: str         # nasıl hesaplandığı ve eşiği


def yogunluk(n: int, ad: str, w: float, s: float) -> Optional[Hukum]:
    """w: ağırlığı, s: riskteki payı, %"""
    if n < 3 or s < max(25.0, 150.0 / n):
        return None
    k = f"{ad} (paranın {tr.pct(w, 0)}, riskin {tr.pct(s, 0)} kadarı)"
    t = (f"{n} varlığın var ama riskin yarısından çoğu tek varlıktan geliyor: {k}." if s >= 55 else
         f"{n} varlığın var ama riskin yarıya yakını tek varlıktan geliyor: {k}." if s >= 40 else
         f"{n} varlığın var ama riskin üçte biri tek varlıktan geliyor: {k}." if s >= 30 else
         f"{n} varlığın var ama riskin dörtte biri tek varlıktan geliyor: {k}.")
    return Hukum("yogunluk", "yapi", 40 + 0.8 * s, t, "Portföyün iniş çıkışının varlıklara bölünmüş payı: son iki yılın getirileri ve bugünkü ağırlıklarla. Bir varlık riskin en az dörtte birini ve eşit payının bir buçuk katını taşıyorsa yazılır.")


def bagimsiz(n: int, eff: float, ind: float) -> Optional[Hukum]:
    """eff: yalnız ağırlıklara bakan etkin varlık sayısı, ind: birlikte harekete bakan"""
    if n < 4 or ind > 0.7 * n:
        return None
    return Hukum("bagimsiz", "yapi", 45 + 45 * (1 - ind / n), f"{n} varlığın çoğu zaman birlikte hareket ediyor: seni {tr.fmt(ind, 1)} ayrı varlık kadar koruyor, ağırlıklara bakınca {tr.fmt(eff, 1)} görünüyor.",
                 "Ayrı varlık sayısı = n² ÷ korelasyonların kareleri toplamı; korelasyon ekranındaki sayıdır. Varlık sayısının yüzde 70'inin altındaysa yazılır.")


def sektor(n: int, ad: str, w: float) -> Optional[Hukum]:
    if n < 4 or w < 50:
        return None
    return Hukum("sektor", "yapi", 20 + 0.6 * w, f"Hisselerinin {tr.pct(w, 0)} kadarı tek sektörde: {ad}.", "Hisselerin bugünkü değeriyle. Bir sektör yarıyı geçince yazılır.")


def kotu_gun(var95: float, tutar: float, para: Para) -> Optional[Hukum]:
    if not var95 or var95 <= 0 or tutar <= 0:
        return None
    return Hukum("kotu_gun", "kayip", 62 + min(20.0, 4 * var95), f"Kötü bir günde, yani yaklaşık 20 günde bir, {para(tutar)} ve üstü kaybedersin: paranın {tr.pct(var95, 1)} kadarı.",
                 "Son iki yılın günlük getirileri bugünkü ağırlıklarla sıralanır; en kötü yüzde 5'lik günlerin başladığı kayıp (riskteki değer, VaR). Daha kötü günler de olur.")


def cokus(g: float, tutar: float, gunler: str, para: Para) -> Optional[Hukum]:
    """g: 2020 düşüşünün günlerinde bugünkü portföyün getirisi, %"""
    if g > -10:
        return None
    return Hukum("cokus", "kayip", 35 + 0.9 * min(60.0, -g), f"2020 çöküşü bugün yeniden yaşansa {para(tutar)} kaybederdin: portföyün {tr.pct(-g, 0)} kadarı.",
                 f"Bugünkü ağırlıklar, {gunler} günlerinin gerçek fiyat hareketiyle. O gün fiyatı olmayan varlık kendi borsasının endeksiyle kestirilir. Kayıp yüzde 10'u geçince yazılır.")


def dusus(dd: float, tepe: int, dip: int, geri: Optional[int], simdi: float, son_tepe: int) -> Optional[Hukum]:
    """dd: en sert düşüş, geri: dipten eski düzeye dönülen gün sayısı; simdi: bugün son zirveden (son_tepe) uzaklık. Düşüşler eksi %."""
    if simdi <= -10:
        return Hukum("dusus", "kayip", 50 - simdi, f"Portföyün şu an zirvesinden {tr.pct(-simdi, 0)} aşağıda; o zirve {tr.day(son_tepe)} günüydü.", "Para giriş çıkışından arındırılmış getiriyle. Zirveden uzaklık yüzde 10'u geçince yazılır.")
    if dd > -15 or geri is None:
        return None
    return Hukum("dusus", "kayip", 25 - 0.8 * dd, f"En kötü döneminde zirvesinden {tr.pct(-dd, 0)} düştü ({tr.day(tepe)} – {tr.day(dip)}) ve eski düzeyine {geri} günde döndü.", "Para giriş çıkışından arındırılmış getiriyle. Yüzde 15'i geçen düşüş yazılır.")


def kiyas(v: float, ayni: Optional[float], ad: str, xu: bool, para: Para) -> Optional[Hukum]:
    """v: bugünkü değer, ayni: aynı giriş ve çıkışlar kıyasta yapılsaydı bugünkü değer"""
    if not ayni or v <= 0:
        return None
    f = v - ayni
    p, s = abs(f) / v * 100, para(abs(f))
    if p < 2:
        t = f"Aynı para aynı günlerde XU100'e gitseydi bugün aşağı yukarı aynı yerde olurdu: fark {s}." if xu else f"Aynı para aynı günlerde {ad} alsaydı bugün aşağı yukarı aynı yerde olurdu: fark {s}."
    elif f > 0:
        t = f"Aynı para aynı günlerde XU100'e gitseydi bugün {s} daha az olurdu." if xu else f"Aynı para aynı günlerde {ad} alsaydı bugün {s} daha az olurdu."
    else:
        t = f"Aynı para aynı günlerde XU100'e gitseydi bugün {s} daha çok olurdu." if xu else f"Aynı para aynı günlerde {ad} alsaydı bugün {s} daha çok olurdu."
    return Hukum("kiyas", "kiyas", 60 + min(30.0, p), t, "Her giriş ve çıkış, aynı gün aynı tutarla kıyasa yapılmış sayılır. Fark bugünkü değerin yüzde 2'sinden azsa aynı sayılır.")


def gercek(r: Optional[float], gun: int, ay: str = "") -> Optional[Hukum]:
    """r: enflasyondan arındırılmış, para ağırlıklı yıllık getiri, %"""
    if r is None or gun < EN_AZ_GUN:
        return None
    s = tr.pct(abs(r), 1)
    t = f"Enflasyon düşülünce paran yılda {s} kazandı." if r >= 1 else f"Enflasyon düşülünce paran yılda {s} eridi." if r <= -1 else "Enflasyon düşülünce paran yerinde saydı: ne kazandın ne kaybettin."
    return Hukum("gercek", "kiyas", 75 + min(20.0, -2 * r) if r < 0 else 58 + min(10.0, r / 2), t,
                 "Her giriş ve çıkış bugünkü alım gücüne çevrilip para ağırlıklı yıllık getiri yeniden hesaplanır." + (f" Son açıklanan enflasyon {ay} ayının; sonrası son üç ayın hızıyla uzatılır." if ay else ""))


def zamanlama(twr: Optional[float], irr: Optional[float], gun: int) -> Optional[Hukum]:
    """twr: seçimlerin yıllık getirisi, irr: paranın eline geçen yıllık getirisi, %"""
    if twr is None or irr is None or gun < 2 * EN_AZ_GUN or abs(irr - twr) < 3:
        return None
    x, a, b = tr.fmt(abs(irr - twr), 1), tr.pct(twr, 1), tr.pct(irr, 1)
    t = f"Paranı koyduğun günler yılda {x} puan kaybettirdi: seçimlerin yılda {a}, senin eline geçen {b}." if irr < twr else f"Paranı koyduğun günler yılda {x} puan kazandırdı: seçimlerin yılda {a}, senin eline geçen {b}."
    return Hukum("zamanlama", "kiyas", 35 + min(40.0, 5 * abs(irr - twr)), t, "Zaman ağırlıklı getiri yalnız seçimleri, para ağırlıklı getiri paranın ne zaman girdiğini de ölçer. İki yıldan uzun geçmişte fark 3 puanı geçince yazılır.")


def tek_kazanan(n: int, ad: str, pay: float) -> Optional[Hukum]:
    """pay: toplam kârın bu varlıktan gelen kısmı, %"""
    if n < 4 or pay < 50:
        return None
    return Hukum("tek_kazanan", "yapi", 20 + 0.7 * min(100.0, pay), f"Toplam kârının {tr.pct(pay, 0)} kadarı tek varlıktan geldi: {ad}." if pay <= 100 else f"Toplam kârının tamamı tek varlıktan geldi: {ad}. Ötekilerin toplamı zararda.", "Satılmış payların kârı ve temettü dahil. Tek varlık toplam kârın yarısını geçince yazılır.")


def kur(pay: float, tutar: float, ccy: str, para: Para) -> Optional[Hukum]:
    """pay: değeri ev parası dışındaki paralara bağlı kısım, %; tutar: o paraların %10 düşmesinin etkisi"""
    if pay < 40:
        return None
    return Hukum("kur", "para", 20 + 0.45 * pay, f"Paranın {tr.pct(pay, 0)} kadarı {ccy} dışındaki paralara bağlı: hepsi %10 düşse {para(tutar)} kaybederdin.", "Fiyatlar kendi parasıyla hiç oynamasa bile. Bağlı kısım yüzde 40'ı geçince yazılır.")


def nakit(pay: float, tutar: float, para: Para) -> Optional[Hukum]:
    if pay < 20:
        return None
    return Hukum("nakit", "para", 40 + min(40.0, pay), f"Paranın {tr.pct(pay, 0)} kadarı nakitte bekliyor: {para(tutar)}.", "Hesapta duran para. Yüzde 20'yi geçince yazılır.")


def masraf(odenen: float, kar: float, para: Para) -> Optional[Hukum]:
    """odenen: komisyon ve elle yazılmış vergi; kar: masraftan önceki toplam kâr"""
    if kar <= 0 or odenen <= 0 or odenen / kar < 0.05:
        return None
    return Hukum("masraf", "kiyas", 40 + min(40.0, 200 * odenen / kar), f"Komisyon ve vergi {para(odenen)} götürdü: masrafsız kârının {tr.pct(odenen / kar * 100, 0)} kadarı.", "İşlemlere yazdığın komisyon ve vergiler. Kârın yüzde 5'ini geçince yazılır.")


AILE = {"yapi": 1, "kayip": 2, "kiyas": 2, "para": 1}


def sec(xs: Sequence[Optional[Hukum]], n: int = 4) -> List[Hukum]:
    """Puanı en yüksek n cümle, her aileden AILE kadar."""
    out: List[Hukum] = []
    k: Dict[str, int] = {}
    for x in sorted((x for x in xs if x), key=lambda x: -x.puan):
        if len(out) < n and k.get(x.aile, 0) < AILE[x.aile]:
            out.append(x)
            k[x.aile] = k.get(x.aile, 0) + 1
    return out


def etkin(w: Sequence[float]) -> float:
    """Ağırlıklar eşit olsaydı aynı yoğunluğu verecek varlık sayısı."""
    a = [abs(x) for x in w]
    s = sum(a)
    return 1 / sum((x / s) ** 2 for x in a) if s else 0.0


def ayri(cm: Sequence[Sequence[Optional[float]]]) -> Tuple[float, int]:
    """(korelasyon matrisinden bağımsız varlık karşılığı, matristeki varlık sayısı): n² ÷ korelasyonların kareleri toplamı"""
    n = len(cm)
    s = sum(v * v for r in cm for v in r if v is not None)
    return (n * n / s if s else 0.0), n

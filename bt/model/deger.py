"""Değerleme modelleri: on yıllık serbest nakit akımı ve artık kazanç. BIST'te reel, yabancı hissede nominal sayılarla çağrılır; oranların hepsi yüzdedir.

Model bir hissenin hazır varsayımlarını da kurar. DCF ekranının kutuları, DES'teki cümle ve öteki ekranlar aynı kurulumu okur: "fiyat ne bekliyor?" sorusunun yanıtı her yerde aynı sayıdır.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from . import bonds, borsa, ca, etf, fin, inst, market, metrics, quotes, series, stats, wfin, yurtdisi

# rapor parası → 10 yıllık devlet tahvili bulunan ülke (RT:US10Y). Kuru sabitlenmiş paralar bağlı oldukları paranınkiyle hesaplanır.
FAIZ = {"USD": "US", "GBP": "UK", "JPY": "JP", "CHF": "CH", "KRW": "KR", "CNY": "CN", "SEK": "SE", "HUF": "HU", "CAD": "CA", "AUD": "AU", "NZD": "NZ", "INR": "IN", "IDR": "ID", "MXN": "MX", "BRL": "BR", "ZAR": "ZA", "TRY": "TR",
        "HKD": "US", "SAR": "US", "AED": "US", "QAR": "US", "DKK": "DE"}
AVRO = {"Fransa": "FR", "İtalya": "IT", "İspanya": "ES", "Hollanda": "NL", "Portekiz": "PT", "Yunanistan": "GR"}
ARTIK = ("İpotek GYO", "Konut finansmanı", "Tüketici kredisi")          # banka ve sigortadan başka, değeri özkaynağının getirisinden gelen sanayi kolları
DEFTER = ("Aracı kurum", "Menkul kıymet YO", "Mali")                     # BIST'te aynısı
PRIM = 5.0                                                               # hisse primi, %


def cash(rev: float, g1: float, gt: float, w: float, mg: float, da: float, cx: float, kf: float, wc: float, tx: float) -> Tuple[float, List[dict]]:
    """(firma değeri, yıllar). Büyüme ilk 5 yıl g1, sonraki 5 yılda sonsuz büyümeye (gt) iner. Yatırım cx'ten başlar; 10. yılda aşınmayı (da) ve büyümenin gerektirdiği yeni varlığı (gt × kf, kf: sabit varlık ÷ satış) karşılar."""
    s, ev, rows = rev, 0.0, []
    for i in range(1, 11):
        gr = g1 if i <= 5 else g1 + (gt - g1) * (i - 5) / 5
        s0, s = s, s * (1 + gr / 100)
        eb = s * mg / 100
        tax = max(0.0, (eb - s * da / 100) * tx / 100)
        capex = s * max(0.0, cx + (da + gt * kf / 100 - cx) * i / 10) / 100
        dwc = (s - s0) * wc / 100
        fc = eb - tax - capex - dwc
        df = 1 / (1 + w / 100) ** (i - 0.5)
        ev += fc * df
        rows.append({"y": f"{i}. yıl", "g": gr, "s": s, "eb": eb, "tax": -tax, "cx": -capex, "wc": -dwc, "fc": fc, "pv": fc * df})
    tv = rows[-1]["fc"] * (1 + gt / 100) / ((w - gt) / 100)
    pv = tv / (1 + w / 100) ** 10
    return ev + pv, rows + [{"y": "Sonsuz değer", "fc": tv, "pv": pv, "_s": "b"}]


def excess(eq: float, roe: float, rt: float, ke: float, ny: float, po: float) -> Tuple[float, List[dict]]:
    """(özkaynak değeri, yıllar): özkaynak + gelecekteki (ROE − özkaynak maliyeti) × özkaynağın bugünkü değeri. ROE, ny yılda bugünkü düzeyinden (roe) normale (rt) doğrusal gelir; po: kârın dağıtılan kısmı."""
    b, v, rows = eq, eq, []
    for i in range(1, 11):
        x = roe + (rt - roe) * min(1.0, i / ny)
        e, ex = b * x / 100, b * (x - ke) / 100
        df = 1 / (1 + ke / 100) ** i
        v += ex * df
        rows.append({"y": f"{i}. yıl", "b": b, "roe": x, "e": e, "ex": ex, "pv": ex * df})
        b += e * (1 - po / 100)
    return v, rows


# --- hazır kurulum --------------------------------------------------------------------------------------------------------------
class Model:
    """Bir hissenin değerleme modeli. d: başlangıç varsayımları; hepsinde beta erp rf, nakit akımında g1 gt mg cx wc tx w, artık kazançta roe rt ny po.
    artik: finans şirketi, nakit akımı yerine artık kazanç. reel: sayılar enflasyondan arındırılmış (BIST)."""
    rev = ebitda = nd = share = ekle = kf = wd = eq = marj = 0.0            # tutarlar tablonun parasıyla; kf: sabit varlık ÷ satış %, wd: borcun payı, marj: son 12 ayın FAVÖK marjı
    da: Optional[float] = None                                              # amortisman ÷ satış, %
    infl, kur, yr, add, div = 1.0, 1.0, 0.0, 0.0, 0.0                       # bilanço gününden bugüne: TÜFE katsayısı, tablo parası → hissenin parası, geçen yıl, hisse başına bedelliyle gelen para ve ödenen temettü
    son: Optional[float] = None                                             # son 12 ayın satış büyümesi; artık kazançta bugünkü ROE
    uc: Optional[float] = None                                              # son ucn yılın yıllık satış büyümesi
    ucn = 0

    def __init__(self, r: dict, px: float, n: float, artik: bool, reel: bool, d: Dict[str, float], **x: Any) -> None:
        self.r, self.px, self.n, self.artik, self.reel, self.d = r, px, n, artik, reel, d
        self.__dict__.update(x)
        if not artik:
            d["w"] = self.wacc(d)

    def ke(self, v: Dict[str, float]) -> float:
        """Özkaynak maliyeti"""
        return v["rf"] + v["beta"] * v["erp"]

    def wacc(self, v: Dict[str, float]) -> float:
        """Başlangıç WACC'si; borç maliyeti risksiz faizin 1,5 puan üstü"""
        return round((1 - self.wd) * self.ke(v) + self.wd * (v["rf"] + 1.5) * (1 - v["tx"] / 100), 1)

    def hisse(self, oz: float, ke: float) -> float:
        """Bilanço günündeki özkaynak değerinden bugün bir hissenin değerine"""
        return oz / self.n * self.infl * (1 + ke / 100) ** self.yr * self.kur + self.add - self.div

    def akim(self, v: Dict[str, float], **k: float) -> Tuple[float, List[dict]]:
        """(firma ya da özkaynak değeri, yıllar)"""
        v = dict(v, **k)
        if self.artik:
            return excess(self.eq, v["roe"], v["rt"], self.ke(v), v["ny"], v["po"])
        return cash(self.rev, v["g1"], v["gt"], v["w"], v["mg"], v["cx"] if self.da is None else self.da, v["cx"], self.kf, v["wc"], v["tx"])

    def deger(self, v: Dict[str, float], **k: float) -> float:
        """Bir hissenin değeri, kendi parasıyla; sıfırın altında çıkabilir"""
        e = self.akim(v, **k)[0]
        return self.hisse(e if self.artik else e - self.nd - self.share + self.ekle, self.ke(dict(v, **k)))

    def ima(self, v: Dict[str, float]) -> Optional[float]:
        """Öteki varsayımlar sabitken bugünkü fiyatı haklı çıkaran satış büyümesi; finans şirketinde normal ROE"""
        k, ust = ("rt", 80 if self.reel else 120) if self.artik else ("g1", 80)
        return stats._bisect(lambda x: self.deger(v, **{k: x}) - self.px, -40, ust)

    def ima_marj(self, v: Dict[str, float]) -> Optional[float]:
        """Öteki varsayımlar sabitken bugünkü fiyatı haklı çıkaran kalıcı FAVÖK marjı"""
        return None if self.artik else stats._bisect(lambda x: self.deger(v, mg=x) - self.px, -20, 95)


def _beta(b: Optional[float]) -> float:
    """Uç betalar kalıcı değildir: 1'e üçte bir yaklaştırılır."""
    return round(min(2.0, max(0.5, (b if b is not None else 1.0) * 0.67 + 0.33)), 2)


# --- ABD ve dünya
def faiz(r: dict, ccy: str, oku: Callable[[str], dict] = quotes.get) -> Tuple[Optional[float], Optional[dict]]:
    """Nakit akımının parasında 10 yıllık devlet tahvili faizi ve tahvil; kaynakta yoksa boş. Avroda şirketin ülkesininki, o yoksa Almanya'nınki. oku: kotasyonu veren (ekranda c.quote)"""
    b = borsa.of(r)
    for k in dict.fromkeys((AVRO.get(b.country if b else "", "DE"), "DE") if ccy == "EUR" else (FAIZ.get(ccy),)):
        i = inst.get(f"RT:{k}10Y") if k else None
        try:
            v = oku(i["sym"])["px"] if i else None
        except (UserError, FetchError):
            v = None
        if i and v is not None:
            return v, i
    return None, None


def beta(r: dict, me: Dict[str, Any]) -> Tuple[Optional[float], str]:
    """Kaynağın uzun dönemli betası ve hangi kâğıdın olduğu. Aynı şirketin iki kâğıdı aynı iskonto oranıyla değerlenir: beta asıl işlem yerininkidir. Kaynakta yoksa son bir yılınki."""
    h = wfin.home(r)
    for s in ([h["sym"]] if h else []) + [r["sym"]]:
        b = quotes.get(s)["extra"].get("beta")
        if b is not None:
            return b, s
    return me.get("beta"), ""


def paylar(r: dict, f: wfin.Fin, mcap: float, px: float) -> Tuple[float, bool]:
    """(değerin bölüneceği pay sayısı, bilançodan mı). Kaynağın piyasa değeri hazinedeki payları sayabilir ya da ikinci pay sınıfını saymaz; bilançodaki dolaşımdaki pay esastır.
    Sertifikada bir kâğıdın kaç paya denk geldiği iki fiyatın oranından bulunur; o da olmuyorsa piyasa değeri ÷ fiyat."""
    m, h = mcap / px, wfin.home(r)
    n = (f.last("n") or 0) * math.prod(v for v, in mdb.tuples("SELECT v FROM wca WHERE inst=? AND typ='B' AND d>? AND d<=?", (h or r)["id"], f.day(), cal.today()) if 0 < v <= 100)
    if h:
        hp, k = quotes.get(h["sym"])["px"], wfin.fx(h["ccy"], r["ccy"])
        n = n * hp * k / px if hp and k else 0
    return (n, True) if 0.6 < n / m < 1.6 else (m, False)


def yabanci(r: dict, f: wfin.Fin, me: Dict[str, Any], px: Optional[float], v: Dict[str, float]) -> Model:
    """ABD ve dünya hissesi: enflasyonu içeren sayılarla ve şirketin rapor parasıyla. v: beta, erp, rf (kullanıcının seçtiği ya da hazır değerler)"""
    T, L, ind, mcap, k = f.ttm, f.last, r["meta"].get("ind") or "", me.get("mcap"), wfin.fx(f.ccy, r["ccy"])
    if not px or not mcap or not k:
        raise NoData("Fiyat, piyasa değeri ya da kur yok; hisse başı değer hesaplanamıyor")
    base, a, now = v["rf"], f.day(), cal.today()
    n, own = paylar(r, f, mcap, px)
    ortak: Dict[str, Any] = dict(kur=k, yr=max(0, (tr.to_date(now) - tr.to_date(a)).days) / 365.25, div=sum(x for d, x in yurtdisi.dividends(r["id"]) if a < d <= now), own=own, mcap=mcap)
    if f.bank() or f.insurer() or wfin.form(ind) != "XI_29" or ind in ARTIK or T("ebitda") is None:
        eq = L("eq")
        if not eq or eq <= 0:
            raise NoData("Özkaynak sıfırın altında ya da bilinmiyor", "Bu model değeri özkaynağın üstüne kurar; özkaynağı eksi olan şirkette kullanılamaz.")
        x0 = me["roe"] if me.get("roe") is not None else (T("net") or 0) / eq * 100
        po = next((q[2] for _, q in sorted(wfin.payout(f).items(), reverse=True) if q[2] is not None), None)
        d = dict(v, roe=round(max(-15, min(40, x0)), 1), rt=round(base + v["beta"] * v["erp"], 1), ny=3, po=round(min(80, max(0, po if po is not None else 30))))
        return Model(r, px, n, True, False, d, eq=eq, son=x0, po0=po, **ortak)
    rev, ebitda, dep, debt = T("rev"), T("ebitda") or 0.0, T("dep"), L("debt") or 0
    if not rev or rev <= 0:
        raise NoData("Son 12 ayda satış yok; nakit akımı modeli kurulamıyor", "Satışı olmayan şirketin değeri bu yöntemle bulunamaz.")
    A = lambda key: f.A.get(key, {})
    ys = [y for y in f.years if (A("rev").get(y) or 0) > 0][-4:]
    hist = lambda key: stats.median([abs(A(key)[y]) / A("rev")[y] * 100 if key == "capex" else A(key)[y] / A("rev")[y] * 100 for y in ys if A(key).get(y) is not None])
    ara = lambda m: (tr.to_date(ys[-1]) - tr.to_date(ys[-1 - m])).days / 365.25                             # arada eksik ya da altı aylık “yıl” varsa o başlangıç kullanılmaz
    h3, hn = next(((((A("rev")[ys[-1]] / A("rev")[ys[-1 - m]]) ** (1 / m) - 1) * 100, m) for m in (3, 2, 1) if len(ys) > m and abs(ara(m) - m) < 0.1), (None, 0))
    mg0, cx0 = hist("ebitda"), hist("capex")
    vr = [t / p * 100 for t, p in [(T("tax"), T("pbt"))] + [(A("tax").get(y), A("pbt").get(y)) for y in ys] if t is not None and p and p > 0 and 9 <= t / p * 100 <= 85]
    hb = None if h3 is None else max(-10.0, min(25.0, h3))
    d = dict(v, g1=round(max(-3, min(15, base if hb is None else (hb + base) / 2)), 1), gt=round(max(0.5, min(3.0, base / 2)), 1), mg=round(mg0 if mg0 is not None else ebitda / rev * 100, 1), cx=round(min(40, max(1, cx0 if cx0 is not None else 5)), 1),
             wc=round(max(-30, min(40, ((L("inv") or 0) + (L("rec") or 0) - (L("pay") or 0)) / rev * 100)), 1), tx=round(stats.median(vr) or 0) if vr else 25)
    iv = max(0.0, L("invest") or 0)
    disi = (T("ebit") or 0) - (T("op") or 0) if T("ebit") is not None and T("op") is not None else None      # faaliyet dışı gelir: iştirak kârı, yatırım değer artışı
    ekle = iv if disi is not None and disi < 0.02 * iv else 0.0                                            # geliri FAVÖK'ün içindeyse yatırımı ayrıca eklemek iki kez saymak olur
    return Model(r, px, n, False, False, d, rev=rev, ebitda=ebitda, nd=L("netdebt") or 0, share=max(0.0, L("minor") or 0), ekle=ekle, iv=iv, da=dep / rev * 100 if dep and dep > 0 else None,
                 kf=min(300.0, sum(L(x) or 0 for x in ("ppe", "intang")) / rev * 100), wd=max(0.0, min(0.5, debt / (debt + n * px / k))) if debt > 0 else 0.0, marj=ebitda / rev * 100,          # sabit varlığa kiralananlar dahil
                 son=me["g_rev"] if me.get("g_rev") is not None else None, uc=h3, ucn=hn, ny=len(ys), vergi=bool(vr), **ortak)


# --- Borsa İstanbul
def oran(sym: str, d: float) -> float:
    """Kotasyon; alınamadıysa d"""
    try:
        v = quotes.get(sym)["px"]
        return v if v is not None else d
    except (UserError, FetchError):
        return d


def prim() -> Tuple[float, str]:
    """(reel risksiz faiz, ülke priminin nereden geldiği): ABD 10 yıllık reel faizi + Türkiye'nin ülke primi"""
    p, how = bonds.country_spread(oran("RT:US10Y", 4.3))
    return round(oran("RT:US10YTIP", 2.2) + p, 1), how


def tasima(code: str, f: fin.Fin, ke: float) -> dict:
    """Bilanço günündeki özkaynak değerini bugüne taşıyanlar. k: TÜFE ve geçen süredeki reel özkaynak getirisi; hisse başına div: arada ödenen
    temettü, add: bedelli sermaye artırımıyla gelen para."""
    ym, now, at = f.real(f.last), cal.today(), series.cpi_daily()
    y, m = divmod(ym, 100)
    a = tr.ymd(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))
    p, q = f.cpi(ym), at(now)
    yr = max(0.0, (tr.to_date(now) - tr.to_date(a)).days / 365.25)
    infl, add = q / p if p and q else 1.0, 0.0
    for e in ca.events(code):
        if a < e["d"] <= now and (e["paid"] or 0) > 0:
            add += e["paid"] * ca.issue_price(e) / (1 + e["paid"] + (e["bonus"] or 0))
    return {"d": a, "infl": infl, "yr": yr, "k": infl * (1 + ke / 100) ** yr, "div": sum(x["gross"] for x in metrics.dividends(code, a + 1, now)), "add": add}


def yerli(r: dict, f: fin.Fin, me: Dict[str, Any], px: Optional[float], v: Dict[str, float]) -> Model:
    """BIST hissesi: enflasyondan arındırılmış sayılarla. me: bugünkü oranlar (metrics.current); v: beta, erp, rf"""
    mcap = me.get("mcap")
    if not px or not mcap:
        raise NoData("Fiyat ya da piyasa değeri yok")
    ke = v["rf"] + v["beta"] * v["erp"]
    fw = tasima(r["code"], f, ke)
    ortak: Dict[str, Any] = dict(fw=fw, mcap=mcap, **{k: fw[k] for k in ("infl", "yr", "div", "add")})
    if f.grp != "XI_29" or r["sector"] in DEFTER:
        eq = f.get("eq", f.last, "ttm", "", f.last)
        if not eq or eq <= 0:
            raise NoData("Özkaynak sıfırın altında ya da bilinmiyor", "Bu model değeri özkaynağın üstüne kurar; özkaynağı eksi olan şirkette kullanılamaz.")
        ya = series.last("TUFE.Y", optional=True)
        inf, roe_n = ya["v"] if ya else 30.0, me.get("roe") or 0
        roe_r = ((1 + roe_n / 100) / (1 + inf / 100) - 1) * 100 if not f.tms else roe_n
        return Model(r, px, mcap / px, True, True, dict(v, roe=round(max(-15, min(30, roe_r)), 1), rt=round(ke, 1), ny=3, po=round(min(80, max(0, me.get("payout") or 20)), 0)), eq=eq, son=roe_r, nominal=roe_n, **ortak)
    g = lambda k: f.get(k, f.last, "ttm", "", f.last)
    rev, ebitda, dep, debt, nd = g("rev"), g("ebitda"), g("dep"), g("debt") or 0, g("netdebt") or 0
    if not rev or rev <= 0 or ebitda is None:
        raise NoData("Son 12 ay satış ya da FAVÖK hesaplanamıyor")
    yrs = [p for p in f.periods if p % 100 == f.last % 100][-4:]
    hist = lambda k, d: stats.median([x for x in (metrics.ratios(f, p).get(k) for p in yrs) if x is not None]) or d
    h3, hn = next(((x, n) for n in (3, 2, 1) for x in [f.growth("rev", f.last, "ttm", "reel", n)] if x is not None), (None, 0))
    da = dep / rev * 100 if dep and dep > 0 else None
    d = dict(v, g1=round(max(-3, min(12, h3 if h3 is not None else 3)), 1), gt=2.0, mg=round(hist("ebitdam", ebitda / rev * 100), 1), cx=round(min(40, max(1, hist("capexs", 5), da or 0)), 1),
             wc=round(max(-30, min(40, ((g("stock") or 0) + (g("rec") or 0) - (g("pay") or 0)) / rev * 100)), 1), tx=25)
    return Model(r, px, mcap / px, False, True, d, rev=rev, ebitda=ebitda, nd=nd, share=max(0.0, g("min_bs") or 0), da=da, marj=ebitda / rev * 100,
                 kf=min(300.0, sum(g(k) or 0 for k in ("ppe", "rou", "intang")) / rev * 100), wd=max(0.0, min(0.5, debt / (debt + mcap))) if debt > 0 else 0.0,          # maddi, maddi olmayan ve kiralık varlık ÷ satış
                 son=f.growth("rev", f.last, "ttm", "reel"), uc=h3, ucn=hn, **ortak)


# --- fiyat ne bekliyor? ------------------------------------------------------------------------------------------------------------
class Beklenti(NamedTuple):
    """Bugünkü fiyatın istediği ve şirketin geçmişiyle kıyası. DCF'nin ilk cümlesi, DES'teki "Ucuz mu?" satırı ve liste ekranları bunu okur."""
    m: Model
    ister: Optional[float]          # satışların ilk 5 yıldaki yıllık büyümesi; finans şirketinde normal ROE. Büyüme tek başına yetmiyorsa boş
    marj: Optional[float]           # büyüme hazır değerindeyken bugünkü fiyatı haklı çıkaran FAVÖK marjı
    hukum: str
    ton: str
    s: str                          # tam cümle, fiyatla
    kisa: str                       # fiyatı yazmayan hâli


DONUS = 3.0                         # puan: modelin marjı bugünkünün bu kadar üstündeyse cümle marjın dönmesini de söyler
COK, PAY = 10.0, 2.0                 # puan: istenen, şirketin geçmişinin bu kadar üstündeyse çok iyimser; bu kadarlık fark sayılmaz
KIYAS = "Hüküm, istenen büyümeyi şirketin son 12 ayı ve son 3 yılıyla kıyaslar. İkisini de 10 puandan çok aşıyorsa “çok iyimser”, 2 puandan çok aşıyorsa “iyimser”; ikisinin de 2 puandan çok altındaysa “temkinli”, arası “geçmişine uygun”. Büyüme tek başına yetmiyorsa gereken FAVÖK marjına bakılır: bugünkünün 10 puandan çok üstündeyse “çok iyimser”, değilse “iyimser”. Eşikler S&P 500 üyelerinin kabaca üçte birine “çok iyimser” çıkacak biçimde seçildi."
KIYAS_ROE = "Hüküm, istenen özkaynak kârlılığını son 12 ayınkiyle kıyaslar. 10 puandan çok üstündeyse “çok iyimser”, 2 puandan çok üstündeyse “iyimser”, 2 puandan çok altındaysa “temkinli”, arası “geçmişine uygun”."


def oku(m: Model, v: Optional[Dict[str, float]] = None) -> Beklenti:
    """Fiyatın istediği büyüme ve geçmişe göre hükmü. v: varsayımlar; verilmezse hazır olanlar"""
    v = v or m.d
    x, y, p, P = m.ima(v), m.ima_marj(v), inst.tutar(m.r, m.px), lambda q: tr.pct(abs(q), 1)
    if m.artik:
        n = tr.fmt(v["ny"], 0)
        if x is None:
            return Beklenti(m, None, None, "", "yok", f"{p} bu modelle açıklanamıyor: özkaynak kârlılığı ne olursa olsun bulunan değer bu fiyata gelmiyor.", "")
        if m.reel:
            s = f"{p} haklı çıksın diye özkaynak kârlılığının {n}. yıldan 10. yıla kadar enflasyonun {P(x)} üstünde olması gerekir." if x >= 0 else f"{p}, özkaynak kârlılığı {n}. yıldan 10. yıla kadar enflasyonun {P(x)} altında kalsa bile haklı çıkıyor."
            k = f"Fiyat, özkaynak kârlılığının enflasyonun {P(x)} üstüne çıkmasını bekliyor." if x >= 0 else f"Fiyat, özkaynak kârlılığı enflasyonun {P(x)} altında kalsa bile haklı çıkıyor."
        else:
            s = f"{p} haklı çıksın diye özkaynak kârlılığının {n}. yıldan 10. yıla kadar {P(x)} olması gerekir." if x >= 0 else f"{p}, şirket {n}. yıldan 10. yıla kadar zarar etse bile haklı çıkıyor."
            k = f"Fiyat, özkaynak kârlılığının kalıcı olarak {P(x)} olmasını bekliyor." if x >= 0 else "Fiyat, şirket yıllarca zarar etse bile haklı çıkıyor."
        return Beklenti(m, x, None, *_hukum(x, [m.son]), s, k)
    if x is not None and m.deger(v, g1=x + 1) <= m.px:                                                  # bu kârlılıkla büyümek değer eklemiyor: kesişme noktası gereken büyüme değildir
        x = None
    if x is None:
        if m.deger(v, g1=-40) >= m.px:
            return Beklenti(m, None, y, "Temkinli", "good", f"{p}, satışlar 5 yıl boyunca yılda %40 küçülse bile haklı çıkıyor.", "Fiyat, satışlar 5 yıl boyunca yılda %40 küçülse bile haklı çıkıyor.")
        if y is None:
            return Beklenti(m, None, None, "Çok iyimser", "bad", f"{p} ne yalnız büyümeyle ne yalnız kârlılıkla açıklanıyor: fiyat ikisinin birden düzelmesini bekliyor.", "Fiyat, büyümenin ve kârlılığın birlikte düzelmesini bekliyor.")
        s = f"{p} yalnız büyümeyle açıklanmıyor: FAVÖK marjının son 12 aydaki {tr.pct(m.marj, 1)} düzeyinden kalıcı olarak {P(y)} düzeyine çıkması gerekir."
        return Beklenti(m, None, y, *(("Çok iyimser", "bad") if y - m.marj > COK else ("İyimser", "mid")), s, f"Fiyat, FAVÖK marjının {tr.pct(m.marj, 1)} düzeyinden {P(y)} düzeyine çıkmasını bekliyor.")
    if v["mg"] - m.marj > DONUS:                                                                        # model marjı son yılların medyanına döndürüyor: bugünkü bunun çok altındaysa fiyat onu da bekliyor demektir
        a, b = tr.pct(m.marj, 1), P(v["mg"])
        if m.reel:
            s = f"{p} haklı çıksın diye satışların 5 yıl boyunca yılda enflasyonun {P(x)} üstünde artması, FAVÖK marjının da {a} düzeyinden {b} düzeyine dönmesi gerekir." if x >= 0 else f"{p}, satışlar 5 yıl boyunca her yıl enflasyonun {P(x)} altında kalsa bile haklı çıkıyor; ama FAVÖK marjının {a} düzeyinden {b} düzeyine dönmesi gerekir."
            k = f"Fiyat, satışların 5 yıl boyunca yılda enflasyonun {P(x)} üstünde artmasını ve FAVÖK marjının {b} düzeyine dönmesini bekliyor." if x >= 0 else f"Fiyat, FAVÖK marjının {a} düzeyinden {b} düzeyine dönmesini bekliyor."
        else:
            s = f"{p} haklı çıksın diye satışların 5 yıl boyunca yılda {P(x)} artması, FAVÖK marjının da {a} düzeyinden {b} düzeyine dönmesi gerekir." if x >= 0 else f"{p}, satışlar 5 yıl boyunca yılda {P(x)} küçülse bile haklı çıkıyor; ama FAVÖK marjının {a} düzeyinden {b} düzeyine dönmesi gerekir."
            k = f"Fiyat, satışların 5 yıl boyunca yılda {P(x)} artmasını ve FAVÖK marjının {b} düzeyine dönmesini bekliyor." if x >= 0 else f"Fiyat, FAVÖK marjının {a} düzeyinden {b} düzeyine dönmesini bekliyor."
    elif m.reel:
        s = f"{p} haklı çıksın diye satışların 5 yıl boyunca yılda enflasyonun {P(x)} üstünde artması gerekir." if x >= 0 else f"{p}, satışlar 5 yıl boyunca her yıl enflasyonun {P(x)} altında kalsa bile haklı çıkıyor."
        k = f"Fiyat, satışların 5 yıl boyunca yılda enflasyonun {P(x)} üstünde artmasını bekliyor." if x >= 0 else f"Fiyat, satışlar 5 yıl boyunca her yıl enflasyonun {P(x)} altında kalsa bile haklı çıkıyor."
    else:
        s = f"{p} haklı çıksın diye satışların 5 yıl boyunca yılda {P(x)} artması gerekir." if x >= 0 else f"{p}, satışlar 5 yıl boyunca yılda {P(x)} küçülse bile haklı çıkıyor."
        k = f"Fiyat, satışların 5 yıl boyunca yılda {P(x)} artmasını bekliyor." if x >= 0 else f"Fiyat, satışlar 5 yıl boyunca yılda {P(x)} küçülse bile haklı çıkıyor."
    return Beklenti(m, x, y, *_hukum(x, [m.son, m.uc]), s, k)


def _hukum(x: float, ref: List[Optional[float]]) -> Tuple[str, str]:
    q = [v for v in ref if v is not None]
    if not q:
        return "", "yok"
    return ("Çok iyimser", "bad") if x > max(q) + COK else ("İyimser", "mid") if x > max(q) + PAY else ("Geçmişine uygun", "good") if x >= min(q) - PAY else ("Temkinli", "good")


def bekle(r: dict, f: Any = None, me: Optional[Dict[str, Any]] = None, px: Optional[float] = None) -> Optional[Beklenti]:
    """Hazır varsayımlarla fiyatın beklentisi; ağa çıkmaz. Modelin kurulamadığı hissede (fon, tablosu ya da satışı yok, özkaynağı eksi) boş. f ve me elde varsa verilir."""
    try:
        if r["kind"] == "EQ":
            if f is None or me is None:
                x = metrics.current(r["code"], fetch=False, prices=quotes.market())
                f, me = x["f"], x["r"]
            rf, _ = prim()
            b = (market.snap()[1].get(r["code"]) or {}).get("beta")
            return oku(yerli(r, f, me, px or quotes.get(r["sym"])["px"], {"beta": _beta(b), "erp": PRIM, "rf": rf}))
        if etf.is_fund(r):
            return None
        f, me = f or wfin.load(r["id"]), me or wfin.own(r)
        rf_, _ = faiz(r, f.ccy) if f else (None, None)
        if f is None or rf_ is None:
            return None
        return oku(yabanci(r, f, me, px or me.get("px"), {"beta": _beta(beta(r, me)[0]), "erp": PRIM, "rf": round(rf_, 2)}))
    except (UserError, FetchError):
        return None

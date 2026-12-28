"""Para nereden kazanılıyor: satışın ürüne, bölgeye, bölüme ve büyük müşteriye dağılımı.

Kaynak, şirketin SEC'e verdiği son yıllık rapordaki (10-K, 20-F, 40-F) işaretli sayılardır. Her sayı hangi ürüne, ülkeye ya da bölüme ait olduğunu söyler;
hangi satırın ötekilerin ara toplamı olduğunu söylemez. Ara toplamlar burada üç yılın sayılarından bulunur. Parçalar şirketin toplam satışını (%1 içinde)
tutmuyorsa dağılım gösterilmez, eksik kalıyorsa kalan ayrı satır olur. Borsa İstanbul'da yalnız yurt içi ve yurt dışı satış ayrımı vardır (fin.py).
"""
from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import combinations
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, errors, req, tr
from ..core.errors import FetchError, Slow, UserError
from ..dil import Ham
from ..sources import sec
from . import edgar, etf, fin, inst, ulke

SUR = "1"                                          # belgeden saklanan şey değişirse artar; saklı kopyalar yeniden alınır
Dizi = List[Optional[float]]                       # eskiden yeniye en çok üç yıl
YILLIK = ("10-K", "20-F", "40-F", "10-KT", "10-K405")
PAY_TOL = 0.01                                     # parçaların toplamı satıştan bundan çok ayrılamaz

# --- belge -> olgular ----------------------------------------------------------------------------------------------------------
# Toplam satışın kavramları, tercih sırasıyla
SATIS = ("Revenues", "Revenue", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenueFromContractsWithCustomers", "SalesRevenueNet", "RevenuesNetOfInterestExpense",
         "RegulatedAndUnregulatedOperatingRevenue", "RealEstateRevenueNet", "HealthCareOrganizationRevenue", "OilAndGasRevenue", "RevenueFromSaleOfGoods", "RevenueFromRenderingOfServices", "SalesRevenueGoodsNet", "SalesRevenueServicesNet")
# Bölüm kârının kavramları: (ad kalıbı, ekrandaki adı). Sıra tercih sırasıdır
KAR = [(re.compile(p, re.I), n) for p, n in (
    (r"OperatingIncomeLoss|ProfitLossFromOperatingActivities|Segment\w*Operating(Income|Profit)\w*|OperatingProfitLoss\w*", "Faaliyet kârı"),
    (r"(Adjusted)?Earnings?BeforeInterestAnd(Income)?Tax(es)?|\w*EBIT", "Faiz ve vergi öncesi kâr"),
    (r"IncomeLossFromContinuingOperationsBeforeIncomeTaxes(?!.*(Domestic|Foreign))\w*|ProfitLossBeforeTax", "Vergi öncesi kâr"),
    (r"\w*EBITDA|(Adjusted)?EarningsBeforeInterestTaxesDepreciation\w*", "FAVÖK"),
    (r"GrossProfit\b", "Brüt kâr"),
    (r"(NetIncome|Profit)Loss\b", "Net kâr"),
    (r"\w*Segment\w*(Profit|Income|Contribution|Earnings)\w*", "Bölüm kârı"))]
YOGUN = ("ConcentrationRiskPercentage1", "ConcentrationRiskPercentage", "PercentageOfEntitysRevenue")
_X, _XD, _XL = "{http://www.xbrl.org/2003/instance}", "{http://xbrl.org/2006/xbrldi}", "{http://www.xbrl.org/2003/linkbase}"
_XHREF, _XLABEL, _XROLE, _XFROM, _XTO = ("{http://www.w3.org/1999/xlink}" + x for x in ("href", "label", "role", "from", "to"))
_XML = {"bas": f"{_X}period/{_X}startDate", "son": f"{_X}period/{_X}endDate", "uye": _XD + "explicitMember", "tur": _XD + "typedMember", "sema": _XL + "schemaRef", "bag": _XL + "labelArc", "ek": "Member"}
KALAN = "~kalan"
_son = lambda s: (s or "").strip().rpartition(":")[2]
_uye = lambda s: re.sub(r"(Member|_Member)$", "", (s or "").strip())


def _gun(s: str) -> int:
    return tr.to_date(int(s.replace("-", ""))).toordinal()


def oku(ham: bytes) -> dict:
    """Raporun sayı dosyası → {"y": yıl sonları, "ccy", "xsd", "f": [[kavram, {eksen: üye}, yıl sırası, değer, duyarlık]…]}; belgedeki sırayla.
    Yalnız bir yıllık dönemler ve yalnız satış, bölüm kârı ve yoğunlaşma oranları alınır."""
    bag: Dict[str, Tuple[Dict[str, str], int]] = {}
    birim: Dict[str, str] = {}
    olgu: List[tuple] = []
    xsd = ""
    for _, e in ET.iterparse(io.BytesIO(ham)):
        t = e.tag
        if t == _X + "context":
            a, b = e.findtext(_XML["bas"]), e.findtext(_XML["son"])
            if a and b and 340 < _gun(b[:10]) - _gun(a[:10]) < 380:
                d = {re.sub("Axis$", "", _son(m.get("dimension"))): _uye(m.text) for m in e.iter(_XML["uye"])}
                d.update({re.sub("Axis$", "", _son(m.get("dimension"))): "?" for m in e.iter(_XML["tur"])})
                bag[e.get("id") or ""] = d, int(b[:10].replace("-", ""))
            e.clear()
        elif t == _X + "unit":
            m = [x.text or "" for x in e.iter(_X + "measure")]
            birim[e.get("id") or ""] = _son(m[0]) if len(m) == 1 and "4217" in m[0] else "oran" if len(m) == 1 and m[0].endswith("pure") else ""
            e.clear()
        elif t == _XML["sema"]:
            xsd = xsd or (e.get(_XHREF) or "").rpartition("/")[2]
        elif e.get("contextRef"):
            n = t.rpartition("}")[2]
            if n in SATIS or n in YOGUN or any(p.fullmatch(n) for p, _ in KAR):
                olgu.append((n, e.get("contextRef"), e.get("unitRef"), e.get("decimals") or "", (e.text or "").strip()))
            e.clear()
    xs = []
    for n, c, u, dec, s in olgu:
        try:
            v = float(s)
        except ValueError:
            continue
        if c in bag:
            xs.append((n, bag[c][0], bag[c][1], birim.get(u or "", ""), 99 if dec == "INF" else int(dec) if re.fullmatch(r"-?\d+", dec) else 0, v))
    top = Counter(u for n, d, y, u, _, _ in xs if n in SATIS and not d and len(u) == 3)          # çevrilmiş toplamı da yazan raporda (TSMC: yeni dolar ve ABD doları) üç yılı olan para esastır
    if not top:
        return {"y": [], "ccy": "", "xsd": xsd, "f": []}
    ccy = max(top, key=lambda u: (top[u], sum(1 for x in xs if x[3] == u)))
    son = sorted({y for n, d, y, u, _, _ in xs if n in SATIS and not d and u == ccy}, reverse=True)
    yil = son[:1]
    for y in son[1:]:
        if len(yil) < 3 and 345 < _gun(str(yil[-1])) - _gun(str(y)) < 385:
            yil.append(y)
    yil.reverse()
    out: Dict[tuple, list] = {}
    for n, d, y, u, dec, v in xs:
        i = next((i for i, w in enumerate(yil) if abs(_gun(str(w)) - _gun(str(y))) < 11), None)
        if i is None or u != (("oran" if n in YOGUN else ccy)):
            continue
        k = n, tuple(sorted(d.items())), i, *((v,) if n in YOGUN else ())                         # aynı müşteri için iki oran (iki müşteri adsız yazılmış) ayrı kalır
        if k not in out:
            out[k] = [n, d, i, v, dec]
        elif dec > out[k][4]:                                                                       # aynı sayı metinde yuvarlanmış da geçer: ASML'de 32,7 milyar
            out[k][3:] = [v, dec]
    return {"y": yil, "ccy": ccy, "xsd": xsd, "f": list(out.values())}


def etiketler(ham: bytes, uyeler: Iterable[str]) -> Dict[str, str]:
    """Etiket dosyası → {üye: raporda yazılan adı}"""
    ara = {re.sub(":", "_", u, count=1) + _XML["ek"]: u for u in uyeler}
    ara.update({re.sub(":", "_", u, count=1): u for u in uyeler})
    yer: Dict[str, str] = {}
    ad: Dict[str, Dict[str, str]] = {}
    bag: Dict[str, List[str]] = {}
    for _, e in ET.iterparse(io.BytesIO(ham)):
        if e.tag == _XL + "loc":
            u = ara.get((e.get(_XHREF) or "").rpartition("#")[2])
            if u:
                yer[e.get(_XLABEL) or ""] = u
        elif e.tag == _XL + "label":
            ad.setdefault(e.get(_XLABEL) or "", {}).setdefault((e.get(_XROLE) or "").rpartition("/")[2], " ".join((e.text or "").split()))
            e.clear()
        elif e.tag == _XML["bag"]:
            bag.setdefault(e.get(_XFROM) or "", []).append(e.get(_XTO) or "")
    out = {}
    for y, u in yer.items():
        q = {r: s for t in bag.get(y, []) for r, s in ad.get(t, {}).items()}
        s = next((q[r] for r in ("terseLabel", "label", "verboseLabel") if q.get(r)), "")
        if s:
            out[u] = s
    return out


# --- adlar --------------------------------------------------------------------------------------------------------------------
# Standart üyelerin adı. Şirketin kendi ürün ve bölüm adı raporda yazıldığı gibi kalır
AD = dict(x.split("=") for x in (
    "Product=Ürünler|Service=Hizmetler|ProductAndServiceOther=Öteki ürün ve hizmetler|ServiceOther=Öteki hizmetler|License=Lisans|LicenseAndService=Lisans ve hizmet|LicenseAndMaintenance=Lisans ve bakım|Maintenance=Bakım|"
    "Royalty=Telif ve lisans hakkı|Subscription=Abonelik|SubscriptionAndCirculation=Abonelik|Advertising=Reklam|Franchise=Bayilik|FoodAndBeverage=Yiyecek ve içecek|Occupancy=Konaklama|Casino=Oyun salonu|ManagementService=Yönetim hizmeti|"
    "ManagementFee=Yönetim ücreti|ProductAndServiceExcludingFranchisorOwnedOutlet=Şirket mağazaları|RetailProduct=Perakende|Oil=Petrol|OilAndGas=Petrol ve doğal gaz|NaturalGasProduction=Doğal gaz|OilAndCondensate=Petrol ve kondensat|"
    "NaturalGasLiquidsReserves=Doğal gaz sıvıları|Electricity=Elektrik|TransmissionAndDistribution=Elektrik iletimi ve dağıtımı|Shipping=Taşımacılık|ShippingAndHandling=Kargo|Cargo=Kargo|CargoAndFreight=Yük taşımacılığı|Passenger=Yolcu|"
    "AdmissionAndConsumerProducts=Bilet ve ürün satışı|HealthCare=Sağlık hizmeti|RealEstate=Gayrimenkul|Construction=İnşaat|Manufacturing=İmalat|Commodity=Emtia|Contract=Sözleşmeli işler|"
    "InvestmentAdvisoryManagementAndAdministrativeService=Portföy yönetimi ücretleri|DepositAccount=Hesap ücretleri|CreditCardMerchantDiscount=Kart ücretleri|CorporateNonSegment=Merkez|Corporate=Merkez|CorporateAndOther=Merkez ve öteki|"
    "MaterialReconcilingItems=Uzlaştırma kalemleri|SegmentReconcilingItems=Uzlaştırma kalemleri|CorporateReconcilingItemsAndEliminations=Merkez ve düşülenler|IntersegmentElimination=Bölümler arası satış (düşülür)|"
    "IntersubsegmentEliminations=Bölümler arası satış (düşülür)|EliminationOfIntersegmentAmounts=Bölümler arası satış (düşülür)|ConsolidationEliminations=Bölümler arası satış (düşülür)|AllOtherSegments=Öteki bölümler|"
    "OtherOperatingSegments=Öteki bölümler|AutomotiveSegment=Otomotiv|FinancialServicesSegment=Finansal hizmetler").split("|"))
# Bölge adı → (ekrandaki adı, yeri). Yer ülke koduysa cüzdanın ülkesi hesabına girer; "-US" ABD'nin dışında kalan her yer, "+…" kıta, "" belirsiz
BOLGE = {k: (v, y) for k, y, v in (x.split("=") for x in (
    "united states=US=ABD|us=US=ABD|u s=US=ABD|usa=US=ABD|united states of america=US=ABD|domestic=EV=Yurt içi|country of domicile=EV=Yurt içi|non us=-US=ABD dışı|outside the united states=-US=ABD dışı|outside united states=-US=ABD dışı|"
    "international=-EV=Uluslararası|foreign=-EV=Yurt dışı|foreign countries=-EV=Yurt dışı|all foreign countries=-EV=Yurt dışı|all other countries==Öteki ülkeler|other countries==Öteki ülkeler|other international==Öteki ülkeler|"
    "other foreign countries==Öteki ülkeler|other foreign==Öteki ülkeler|rest of world==Dünyanın kalanı|rest of the world==Dünyanın kalanı|other regions==Öteki bölgeler|other geographical areas==Öteki bölgeler|"
    "other geographic areas==Öteki bölgeler|americas=+AM=Amerika kıtası|the americas=+AM=Amerika kıtası|other americas=+LA=Amerika kıtasının kalanı|americas excluding united states=+LA=ABD dışı Amerika|"
    "americas excluding us=+LA=ABD dışı Amerika|north america=+KA=Kuzey Amerika|us and canada=+KA=ABD ve Kanada|united states and canada=+KA=ABD ve Kanada|us canada=+KA=ABD ve Kanada|south america=+LA=Güney Amerika|"
    "latin america=+LA=Latin Amerika|latin america and caribbean=+LA=Latin Amerika ve Karayipler|europe=+AV=Avrupa|western europe=+AV=Batı Avrupa|eastern europe=+AV=Doğu Avrupa|other europe=+AV=Avrupa'nın kalanı|"
    "rest of europe=+AV=Avrupa'nın kalanı|european union=+AV=Avrupa Birliği|emea=+EM=Avrupa, Orta Doğu ve Afrika|europe middle east and africa=+EM=Avrupa, Orta Doğu ve Afrika|asia pacific africa=+AP=Asya Pasifik ve Afrika|"
    "asia pacific and africa=+AP=Asya Pasifik ve Afrika|western hemisphere excluding us=+LA=ABD dışı Amerika|europe the middle east and africa=+EM=Avrupa, Orta Doğu ve Afrika|europe middle east africa=+EM=Avrupa, Orta Doğu ve Afrika|"
    "europe africa and middle east=+EM=Avrupa, Orta Doğu ve Afrika|eame=+EM=Avrupa, Afrika ve Orta Doğu|europe and middle east=+EM=Avrupa ve Orta Doğu|middle east=+OD=Orta Doğu|middle east and africa=+OD=Orta Doğu ve Afrika|"
    "africa=+AF=Afrika|asia=+AS=Asya|asia pacific=+AP=Asya Pasifik|apac=+AP=Asya Pasifik|asia pacific and other=+AP=Asya Pasifik ve öteki|asia pacific including china=+AP=Asya Pasifik|other asia pacific=+AP=Asya Pasifik'in kalanı|"
    "rest of asia pacific=+AP=Asya Pasifik'in kalanı|rest of asia=+AS=Asya'nın kalanı|other asia=+AS=Asya'nın kalanı|asia pacific latin america=+AP=Asya Pasifik ve Latin Amerika|"
    "asia pacific and latin america=+AP=Asya Pasifik ve Latin Amerika|greater china=CN=Çin bölgesi|china=CN=Çin|mainland china=CN=Çin|peoples republic of china=CN=Çin|china including hong kong=CN=Çin (Hong Kong dahil)|"
    "china and hong kong=CN=Çin (Hong Kong dahil)|china hong kong=CN=Çin (Hong Kong dahil)|japan=JP=Japonya|germany=DE=Almanya|united kingdom=GB=İngiltere|uk=GB=İngiltere|canada=CA=Kanada|korea=KR=Güney Kore|south korea=KR=Güney Kore|"
    "taiwan=TW=Tayvan|india=IN=Hindistan|france=FR=Fransa|mexico=MX=Meksika|brazil=BR=Brezilya|australia=AU=Avustralya|australia and new zealand=AU=Avustralya ve Yeni Zelanda|singapore=SG=Singapur|hong kong=HK=Hong Kong|"
    "switzerland=CH=İsviçre|netherlands=NL=Hollanda|ireland=IE=İrlanda|israel=IL=İsrail|turkey=TR=Türkiye|turkiye=TR=Türkiye|asia pacific excluding japan=+AP=Asya Pasifik'in kalanı|rest of apj=+AP=Asya Pasifik'in kalanı|"
    "asia excluding japan=+AS=Asya'nın kalanı|asia pacific excluding china=+AP=Asya Pasifik'in kalanı|asia excluding china=+AS=Asya'nın kalanı|apj=+AP=Asya Pasifik ve Japonya|asia pacific and japan=+AP=Asya Pasifik ve Japonya|"
    "asia pacific japan=+AP=Asya Pasifik ve Japonya|asia pacific middle east and africa=+AP=Asya Pasifik, Orta Doğu ve Afrika|asia pacific and middle east=+AP=Asya Pasifik ve Orta Doğu|"
    "asia middle east and africa=+AP=Asya, Orta Doğu ve Afrika|southeast asia=+AS=Güneydoğu Asya|oceania=+AP=Okyanusya|rest of emea=+EM=Avrupa, Orta Doğu ve Afrika'nın kalanı|other emea=+EM=Avrupa, Orta Doğu ve Afrika'nın kalanı|"
    "rest of europe and middle east=+EM=Avrupa ve Orta Doğu'nun kalanı|europe and africa=+EM=Avrupa ve Afrika|africa and middle east=+OD=Orta Doğu ve Afrika|middle east africa=+OD=Orta Doğu ve Afrika|"
    "europe excluding united kingdom=+AV=Avrupa'nın kalanı|europe excluding uk=+AV=Avrupa'nın kalanı|europe excluding germany=+AV=Avrupa'nın kalanı|continental europe=+AV=Kıta Avrupası|nordic=+AV=İskandinavya|nordics=+AV=İskandinavya|"
    "scandinavia=+AV=İskandinavya|central america=+LA=Orta Amerika|mexico and central america=+LA=Meksika ve Orta Amerika|central and south america=+LA=Orta ve Güney Amerika|rest of latin america=+LA=Latin Amerika'nın kalanı|"
    "other latin america=+LA=Latin Amerika'nın kalanı|latin america excluding brazil=+LA=Latin Amerika'nın kalanı|caribbean=+LA=Karayipler|north america excluding united states=+LA=ABD dışı Kuzey Amerika|"
    "north america excluding us=+LA=ABD dışı Kuzey Amerika|rest of americas=+LA=Amerika kıtasının kalanı|canada and latin america=+LA=Kanada ve Latin Amerika|turkish republic of northern cyprus==Kuzey Kıbrıs|all other==Öteki ülkeler|"
    "other==Öteki ülkeler|others==Öteki ülkeler|other geographies==Öteki bölgeler|all other geographies==Öteki bölgeler|other region==Öteki bölgeler|rest of the world row==Dünyanın kalanı|row==Dünyanın kalanı|"
    "worldwide excluding united states=-US=ABD dışı|all foreign=-EV=Yurt dışı").split("|"))}
_yalin = lambda s: " ".join(re.sub(r"[^a-z0-9]+", " ", tr.fold(re.sub(r"[.'’]", "", s))).split())


def _ayir(u: str) -> str:
    """Etiketi bulunamayan üye: aapl:WearablesHomeandAccessories → "Wearables Homeand Accessories", IPhone → iPhone"""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", _son(u))
    return re.sub(r"^I (?=[A-Z])", "i", s).strip()


def _temiz(s: str) -> str:
    """Raporun etiketi → ekrandaki ad: "Greater China Segment [Member]" → "Greater China" """
    s = re.sub(r"\s*\[(Member|Domain|Axis)\]\s*$", "", s, flags=re.I)
    s = re.sub(r"[®™©]|\s*\(\d+\)\s*$", "", s)
    s = re.sub(r"^Total (?=\w)|(?<=\w)\s+(revenues?|net sales)$", "", s.strip(), flags=re.I)
    return re.sub(r"(?<=\w)\s+(Segments?|Reportable Segment|Operating Segment|Member)$", "", s, flags=re.I).strip(" ,:;")


ulke_adi = lambda k: next((x.ad for x in ulke.hepsi().values() if x.iso2 == k), "")


def yer(u: str, ad: str = "", ev: str = "") -> Optional[Tuple[str, str]]:
    """Bölge üyesi → (ekrandaki adı, yer kodu); bölge değilse None. Üyenin raporda yazılan adına da bakılır: nvda:ChinaIncludingHongKong → Çin (Hong Kong dahil), CN.
    ev: şirketin ülkesi; "yurt içi" satışın hangi ülke olduğunu söyler (SAP: Almanya)."""
    if u.startswith("country:"):
        return ulke_adi(u[8:]) or _temiz(ad) or u[8:], u[8:]
    for s in (ad, _ayir(u)):
        k = re.sub(r"^(the|in the|in|total) | (segments?|region|geographic|geographical|market|markets|operations|area)$", "", _yalin(_temiz(s)))
        if k in BOLGE:
            n, y = BOLGE[k]
            return (ulke_adi(ev) or n, ev) if y == "EV" and ev else ("ABD dışı", "-US") if y == "-EV" and ev == "US" else (n, y)
    return None


def adi(u: str, ad: Dict[str, str], bolge: bool = False, ev: str = "") -> str:
    """Üyenin ekrandaki adı. Standart ad ve bölge adı çevrilir; şirketin kendi adı raporda yazıldığı gibi kalır."""
    s = ad.get(u, "")
    if u.startswith("~"):
        return AD.get(u[1:]) or (Ham(_ayir(u[1:])) if u != KALAN else "Kalan")
    y = yer(u, s, ev) if bolge or u.startswith("country:") else None
    if y:
        return y[0]
    if re.match(r"(us-gaap|srt|ifrs-full):", u) and _son(u) in AD:
        return AD[_son(u)]
    s = _temiz(s) or _temiz(_ayir(u))
    if re.fullmatch(r"(all )?others?( revenues?| net sales| sales| products?( and services?)?)?", s, re.I):
        return "Öteki"
    return Ham(s[:1].upper() + s[1:] if s[:1].islower() and not re.match(r"[a-z][A-Z]", s) else s)


# --- parçalar ve ara toplamlar --------------------------------------------------------------------------------------------------
class Dal:
    """Dağılımın bir satırı; alt: bu satırın parçaları (toplamları satırı tutar)."""
    __slots__ = ("u", "v", "alt", "yan")

    def __init__(self, u: str, v: Dizi, alt: Optional[List["Dal"]] = None):
        self.u, self.v, self.alt = u, v, alt or []
        self.yan: Dict[str, float] = {}               # son yılın öteki eksendeki parçaları (Mounjaro: ABD, ABD dışı)

    def uclar(self) -> List["Dal"]:
        return [x for a in self.alt for x in a.uclar()] if self.alt else [self]

    def __repr__(self) -> str:
        return f"{_son(self.u)}={self.v[-1]}" + (f"[{', '.join(map(repr, self.alt))}]" if self.alt else "")


def topla(ds: Sequence[Dal]) -> Dizi:
    return [None if all(d.v[i] is None for d in ds) else sum(d.v[i] or 0.0 for d in ds) for i in range(len(ds[0].v))] if ds else []


def _tut(a: Dizi, ds: Sequence[Dal], h: float) -> bool:
    """ds'nin toplamı a mı? Yuvarlama payı parça sayısıyla büyür; küçük satırda pay da küçülür ki rastlantı toplam sanılmasın."""
    n = 0
    for i in range(len(a) - 1, -1, -1):
        x = a[i]
        p = [d.v[i] for d in ds if d.v[i] is not None]
        if x is None and not p:
            continue
        if x is None or not p or abs(x - sum(p)) > max(abs(x) * 0.0005, min(h * (len(ds) + 1) / 2, abs(x) * 0.004)):          # type: ignore[arg-type]
            return False
        n += abs(x) > 0
    return n > 0


def _tekler(ds: List[Dal]) -> List[Dal]:
    """Aynı sayılar iki adla yazılmışsa (bölüm toplamı ile tek ürünü) belgede önce geleni"""
    out: List[Dal] = []
    for d in ds:
        if not any(e.v == d.v for e in out) or sum(x is not None for x in d.v) < 2:
            out.append(d)
    return out


def grupla(ds: List[Dal], h: float) -> List[Dal]:
    """Ara toplamları üst satır yapar: üyenin sayıları, belgede hemen ardından ya da hemen önce gelenlerin toplamıysa onların üstüdür."""
    ds = list(ds)
    w = 2
    while w < len(ds):
        for i in range(len(ds) - w + 1):
            p = ds[i:i + w]
            j = next((j for j in (i - 1, i + w) if 0 <= j < len(ds) and not ds[j].alt and _tut(ds[j].v, p, h)), None)
            if j is not None:
                ds[j].alt = p
                del ds[i:i + w]
                w = 1
                break
        w += 1
    return ds


class Bolus(NamedTuple):
    """Bir eksenin dağılımı"""
    dal: List[Dal]
    oran: float                      # parçaların toplamı / satış, son yıl
    cikan: List[Dal]                 # aynı eksende verilmiş ama toplama girmeyenler (ikinci bir bölünüş, "ABD ve Kanada"nın içindeki ABD)

    @property
    def tam(self) -> bool:
        return abs(self.oran - 1) <= PAY_TOL

    @property
    def uc(self) -> int:
        return sum(len(d.uclar()) for d in self.dal)


def bolus(ds: List[Dal], T: Dizi, h: float) -> Optional[Bolus]:
    """Üyeler belgedeki sırayla → ara toplamları ayrılmış dağılım. İki satırın üç yılı da aynıysa önce tekrar sayılır; toplam öyle tutmuyorsa iki ayrı satırdır."""
    dolu = [d for d in ds if any(d.v)]
    tek = _tekler(dolu)
    b = _bolus(tek, T, h)
    if len(tek) < len(dolu) and not (b and b.tam):
        b2 = _bolus(dolu, T, h)
        b = b2 if b2 and b2.tam else b
    return b


def _bolus(ds: List[Dal], T: Dizi, h: float) -> Optional[Bolus]:
    """Toplam satışı aşıyorsa, fazlayı tam karşılayan en az üye çıkarılır."""
    son = T[-1]
    if not son or not ds:
        return None
    ds = grupla([Dal(d.u, d.v) for d in ds], h)
    while len(ds) == 1 and ds[0].alt and _tut(T, ds, h):
        ds = ds[0].alt
    cikan: List[Dal] = []
    v = topla(ds)
    if v and v[-1] is not None and v[-1] > son * (1 + PAY_TOL / 10):
        for d in ds:                                                            # toplamın kendisi de bir üye olarak yazılmış
            if len(ds) > 2 and _tut(T, [d], h) and not d.alt:
                q = [e for e in ds if e is not d]
                if _tut(T, q, h):
                    ds, v = q, topla(q)
                    break
        fazla = [None if x is None or t is None else x - t for x, t in zip(v, T)]
        if v[-1] > son * (1 + PAY_TOL / 10):
            for r in range(1, min(len(ds) - 1, 5 if len(ds) <= 14 else 4 if len(ds) <= 24 else 3)):
                c = next((c for c in combinations(ds, r) if abs(sum(d.v[-1] or 0.0 for d in c) - fazla[-1]) <= h * (len(ds) + 1) / 2 + son * 0.0002 and _tut(fazla, c, max(h, son * 0.0002))), None)          # type: ignore[operator]
                if c:
                    cikan = list(c)
                    ds = [d for d in ds if d not in c]
                    break
            for c in sorted(cikan, key=lambda d: d.v[-1] or 0.0):                # çıkanlardan biri, belgede yan yana durmayan satırların toplamı olabilir (Tesla: enerji satışı + enerji kiralaması)
                q = next((q for r in range(2, min(len(ds), 7)) for q in combinations(ds, r) if len(ds) <= 14 and _tut(c.v, q, h)), None)
                if q:
                    ds[ds.index(q[0])] = Dal(c.u, c.v, list(q))
                    ds = [d for d in ds if d not in q]
                    cikan = [d for d in cikan if d is not c]
    elif v and v[-1] is not None and v[-1] < son * (1 - PAY_TOL / 10):                # dış satışların yanında bir de "bölümler arası satış" düşülmüş (Toyota)
        q = [d for d in ds if (d.v[-1] or 0.0) >= 0]
        if len(q) < len(ds) and _tut(T, q, h):
            cikan, ds = [d for d in ds if d not in q], q
    while len(ds) == 1 and ds[0].alt:
        ds = ds[0].alt
    return Bolus(ds, (topla(ds)[-1] or 0.0) / son, cikan) if ds else None


# --- eksenler -----------------------------------------------------------------------------------------------------------------
EKSEN = {"ProductOrService": "u", "ProductsAndServices": "u", "StatementGeographical": "g", "GeographicalAreas": "g", "StatementBusinessSegments": "s", "Segments": "s", "Subsegments": "b", "MajorCustomers": "m",
         "MarketsOfCustomers": "p", "ContractWithCustomerSalesChannel": "k"}
_KONS = ("ConsolidationItems", "SegmentConsolidationItems")
_NOTR = {("RevenueFlow", "RevenueFromExternalCustomers"), ("IfrsScenario", "ActualCurrency"), ("ContinuingAndDiscontinuedOperations", "ContinuingOperations"), ("ContinuingAndDiscontinuedOperations", "AggregateContinuingOperations")}
_DIS = ("OperatingSegmentsExcludingIntersegmentElimination", "ReportableSegments", "ExternalCustomers")
Yer = Tuple[Tuple[str, str], ...]


def _yer(d: Dict[str, str]) -> Tuple[Yer, int]:
    """Olgunun eksenleri → (kısa eksen adları, öncelik). Öncelik: 0 dış satış, 1 bölümler arası hariç, 2 bölümün brüt satışı."""
    e, p, kons = {}, 0, ""
    for a, u in d.items():
        n = _son(u)
        if a in _KONS:
            if n in _DIS:
                p = 1
            elif n == "OperatingSegments":
                p = 2
            else:
                kons = "~" + n
        elif (a, n) not in _NOTR:
            e[EKSEN.get(a, "?" + a)] = u
    if kons:
        e["b" if "s" in e else "s"] = kons
    return tuple(sorted(e.items())), p


class Kup:
    """Bir satış kavramının bütün kesişimleri: {eksenler: üç yılın değeri}, belgedeki sırayla."""

    def __init__(self, h: float):
        self.h = h
        self.T: Dizi = []
        self.d: Dict[Yer, Dizi] = {}

    def bol(self, a: str, T: Dizi, sabit: Yer = ()) -> Optional[Bolus]:
        """a ekseninin dağılımı. Önce yalnız o eksenle verilenler; tutmuyorsa başka bir eksenle çarpık verilenlerin (Lilly: ürün × bölge) toplamı."""
        duz: Dict[str, Dizi] = {}
        carp: Dict[str, Dict[str, Dict[str, Dizi]]] = {}
        sira: Dict[str, None] = {}
        for e, v in self.d.items():
            if any(x not in e for x in sabit):
                continue
            q = [x for x in e if x not in sabit]
            m = next((x[1] for x in q if x[0] == a), "")
            if m and len(q) == 1:
                duz[m] = v
                sira[m] = None
            elif m and len(q) == 2:
                x = q[0] if q[0][0] != a else q[1]
                carp.setdefault(x[0], {}).setdefault(x[1], {})[m] = v
        en = bolus([Dal(m, v) for m, v in duz.items()], T, self.h)
        n = len(T)
        for x, xs in carp.items():
            ks = list(dict.fromkeys(m for q in xs.values() for m in q))
            kok = grupla([Dal(b, [w for m in ks for w in q.get(m, [None] * n)]) for b, q in xs.items()], self.h)
            top = topla(kok)
            ds, us = [], [m for m in dict.fromkeys(y for e in self.d for y in [dict(e).get(a)] if y) if m in duz or m in ks]
            for m in us:
                i = ks.index(m) * n if m in ks else -1
                ds.append(Dal(m, duz.get(m) or top[i:i + n]))
                if m in ks:
                    ds[-1].yan = {k.u: k.v[i + n - 1] for k in kok if k.v[i + n - 1] is not None}          # type: ignore[misc]
            b = bolus(ds, T, self.h)
            if b and (en is None or (b.tam, b.uc if b.tam else -abs(b.oran - 1)) > (en.tam, en.uc if en.tam else -abs(en.oran - 1))):
                yan = {d.u: d.yan for d in ds}
                for d in _hepsi(b.dal):
                    d.yan = yan.get(d.u, {})
                en = b
        return en


def _kapsam(ds: Iterable[Dal], q: Dict[str, Dizi]) -> float:
    """Son yıl kârı bilinen bölümlerin satışı"""
    return sum(abs(d.v[-1] or 0.0) if q.get(d.u, [None])[-1] is not None else _kapsam(d.alt, q) for d in ds)


def _hepsi(ds: Iterable[Dal]) -> List[Dal]:
    return [x for d in ds for x in (d, *_hepsi(d.alt))]


GENEL = ("Product", "Service", "ProductAndServiceOther", "ServiceOther", "GoodsAndServices", "ProductsAndServices", "ProductAndService", "NonService", "NonProduct")
_ARA = re.compile(r"^~|Reportable\w*Segment|SegmentAggregation|Total\w*Segment|EliminationsAndReconciling|SegmentsTotal")
_genel = lambda d: bool(re.match("(us-gaap|srt|ifrs-full):", d.u)) and _son(d.u) in GENEL or bool(d.alt and _ARA.search(_son(d.u) if d.u[0] != "~" else d.u))


def ac(ds: List[Dal], T: Dizi, en: int = 12) -> List[Dal]:
    """Grafikte ve cümlede kullanılacak satırlar: genel adlar ("Ürünler") ve satışın üçte birinden büyük gruplar parçalarına açılır."""
    ds, son = list(ds), T[-1] or 1.0
    while True:
        k = [d for d in ds if d.alt and (_genel(d) or (d.v[-1] or 0) / son > 1 / 3 or len(ds) < 3) and len(ds) - 1 + len(d.alt) <= en]
        if not k:
            return ds
        d = max(k, key=lambda d: (_genel(d), d.v[-1] or 0))
        i = ds.index(d)
        ds[i:i + 1] = d.alt


def ust(ds: List[Dal]) -> List[Dal]:
    """Genel adlı satırların yerine parçaları; şirketin adını verdiği gruplar kalır."""
    return [x for d in ds for x in (ust(d.alt) if d.alt and _genel(d) else [d])]


# --- bir raporun kırılımı -------------------------------------------------------------------------------------------------------
class Musteri(NamedTuple):
    u: str
    ad: str
    pay: Dizi                        # satıştaki payı, yıllara göre
    en: Optional[float]              # aralıkla verilmişse üst ucu (Lilly: üç toptancının her biri %16 ile %24 arasında)
    kac: int                         # kaç müşteri; 1 tek müşteri


class Bolum(NamedTuple):
    dal: Dal
    kar: Dizi
    ciro: Dizi                       # bölümler arası satış dahil; marj bununla bulunur


class Kirilim(NamedTuple):
    cik: int
    b: Optional[edgar.Bildirim]
    ccy: str
    y: List[int]                     # yıl sonları, eskiden yeniye
    T: Dizi                          # toplam satış
    ad: Dict[str, str]
    urun: Optional[Bolus]            # ürün ve hizmet; yoksa bölümler
    urun_bolum: bool                 # ürün dağılımı bölümlerden kuruldu
    bolge: Optional[Bolus]
    bolge_bolum: bool                # bölge dağılımı bölümlerden kuruldu (Apple, Nike)
    bolum: List[Bolum]
    brut: bool                       # bölüm satışları bölümler arası satışı da içeriyor
    kar: str                         # bölüm kârının adı
    pazar: Optional[Bolus]           # müşterinin işi (TSMC: yüksek başarımlı işlem, telefon)
    kanal: Optional[Bolus]
    tur: Optional[Bolus]             # müşteri türü (Lockheed: ABD hükümeti, yabancı devletler)
    musteri: List[Musteri]
    ulke: Dict[str, Dizi]            # {ülke kodu: satış}
    ev: str                          # şirketin ülkesi

    def isim(self, u: str, bolge: bool = False) -> str:
        return adi(u, self.ad, bolge, self.ev)

    @property
    def url(self) -> str:
        return edgar.adres(self.cik, self.b) if self.b else ""


def _belirsiz(u: str, ad: Dict[str, str]) -> bool:
    """Bölge dağılımında bir şey söylemeyen satır: "ABD dışı", "öteki ülkeler", bölge olmayan bölüm"""
    y = yer(u, ad.get(u, ""))
    return y is None or not y[1] or y[1][0] == "-"


def _acik(b: Bolus, T: Dizi, ad: Dict[str, str]) -> float:
    """Bölge dağılımının satışın ne kadarını gerçekten bir yere bağladığı"""
    return sum(d.v[-1] or 0.0 for x in b.dal for d in x.uclar() if not _belirsiz(d.u, ad)) / (T[-1] or 1.0)


def coz(h: dict, cik: int = 0, bil: Optional[edgar.Bildirim] = None, ev: str = "") -> Optional[Kirilim]:
    """Saklanan olgular → kırılım. Belgeye gitmez; aynı olgulardan hep aynı sonuç çıkar."""
    n, ad = len(h["y"]), h.get("ad") or {}
    if not n:
        return None
    dec = Counter(f[4] for f in h["f"] if f[0] in SATIS and f[4] < 1)
    adim = 10.0 ** -(dec.most_common(1)[0][0] if dec else 0)
    kup: Dict[str, List[Kup]] = {}
    for brut in (0, 1):                                                                         # iki kez: önce dış satışlar, sonra bölümlerin brüt satışları öncelikli
        tut: Dict[Tuple[str, Yer, int], int] = {}
        for k, d, i, v, _ in h["f"]:
            if k not in SATIS:
                continue
            q = kup.setdefault(k, [Kup(adim), Kup(adim)])[brut]
            q.T = q.T or [None] * n
            e, p = _yer(d)
            if not d:
                q.T[i] = v
            elif e:
                p = {0: 0, 1: 1, 2: 2}[p] if not brut else {2: 0, 1: 1, 0: 2}[p]
                if p <= tut.get((k, e, i), 9) and (p < tut.get((k, e, i), 9) or e not in q.d or q.d[e][i] is None):
                    q.d.setdefault(e, [None] * n)[i] = v
                    tut[k, e, i] = p
    top = {k: q[0].T for k, q in kup.items() if q[0].T and q[0].T[-1]}
    if not top:
        return None
    enb = max(t[-1] or 0.0 for t in top.values())
    ana = next(k for k in SATIS if k in top and (top[k][-1] or 0.0) >= 0.98 * enb)
    T = top[ana]
    sirali = [ana] + [k for k in SATIS if k in top and k != ana]

    for q in (q for k in kup for q in kup[k]):                                                 # toplamı yalnız parçalarıyla yazan kavram (Alphabet): karşılaştırılacak toplam şirketin satışıdır
        q.T = q.T if q.T and q.T[-1] else T
    sirali += [k for k in SATIS if k in kup and k not in sirali]

    def en_iyi(a: str) -> List[Bolus]:
        out = []
        for k in sirali:
            for q in kup[k]:
                b = q.bol(a, q.T) if abs((q.T[-1] or 0) / (T[-1] or 1) - 1) <= 0.02 else None
                if b and b.tam:
                    out.append(b)
                    break
        return out

    # bölüm kârları: {kavram: (sıra, {bölüm: üç yıl})}
    karlar: Dict[str, Tuple[int, Dict[str, Dizi]]] = {}
    for k, d, i, v, _ in h["f"]:
        o = next((o for o, (p, _) in enumerate(KAR) if p.fullmatch(k)), None) if k not in SATIS else None
        e, _p = _yer(d)
        if o is not None and e and all(a in "sb" for a, _ in e):
            karlar.setdefault(k, (o, {}))[1].setdefault(dict(e).get("b") or e[0][1], [None] * n)[i] = v
    karli = lambda ds: max((sum(q.get(d.u, [None])[-1] is not None for d in ds if d.u[0] != "~") for _, q in karlar.values()), default=0)

    def parca(d: Dal, sabit: Yer, eks: Sequence[str]) -> None:
        """Satırın içindeki dağılım, hangi kavramla verilmişse. Kavramın kendi toplamı satırınkinden azsa (Walmart: üyelik geliri ürünlere dağıtılmaz) kalan ayrı yazılır."""
        for i, a in enumerate(eks):
            for q in (q for k in sirali for q in kup[k]):
                t = q.d.get(tuple(sorted(sabit))) or d.v
                b = q.bol(a, t, sabit) if t[-1] and d.v[-1] and -0.001 <= 1 - t[-1] / d.v[-1] <= 0.04 else None
                if not b or not b.tam or len(b.dal) < 2 or all(_genel(e) for e in b.dal):          # Lockheed: her bölümün "ürün" ve "hizmet" satırı bir şey söylemez
                    continue
                d.alt = b.dal
                for e in _hepsi(d.alt):
                    if not e.alt:
                        parca(e, sabit + ((a, e.u),), eks[i + 1:])
                kalan = [None if x is None or y is None else x - y for x, y in zip(d.v, topla(d.alt))]
                if (kalan[-1] or 0) > 0.005 * d.v[-1]:
                    d.alt = d.alt + [Dal(KALAN, kalan)]
                return

    # bölümler, içlerinde alt bölüm ve ürünleriyle
    bs = [b for k in sirali for q in kup[k] if abs((q.T[-1] or 0) / (T[-1] or 1) - 1) <= 0.02 for b in [q.bol("s", q.T)] if b and b.tam]
    bol = max(bs, key=lambda b: (karli([x for d in b.dal for x in d.uclar()]), sum(x.u[0] != "~" for d in b.dal for x in d.uclar())), default=None)
    bolumler: List[Dal] = []
    bolge_dal: List[Dal] = []
    if bol:
        uc = [d for x in bol.dal for d in x.uclar()]
        for d in uc:
            parca(d, (("s", d.u),), ("b",))
        bolumler = _hepsi(bol.dal)
        bolge_dal = [Dal(d.u, d.v) for x in bol.dal for d in x.uclar()]
        for d, yer_ in [(d, (("s", d.u),)) for d in uc if not d.alt] + [(e, (("b", e.u), ("s", d.u))) for d in uc for e in _hepsi(d.alt) if not e.alt]:
            parca(d, yer_, ("u",))                                                             # Johnson & Johnson: bölüm > tedavi alanı > ilaç

    # ürün
    us = en_iyi("u")
    for b in us:                                                                               # ince ayrıntı başka kavramla verilmiş olabilir (Toyota: ürün satışının içinde taşıt, parça, öteki)
        for d in [d for x in b.dal for d in x.uclar()]:
            for k in sirali:
                e = kup[k][0].bol("u", top[k]) if k != ana and k in top and _tut(d.v, [Dal("", top[k])], adim) else None
                if e and e.tam and len(e.dal) > 1:
                    d.alt = e.dal
                    break
    ozel = [b for b in us if not all(_genel(d) for x in b.dal for d in x.uclar())]
    urun = max(ozel, key=lambda b: b.uc) if ozel else None
    ub = False
    if bol and (urun is None or urun.uc < 3 and (bol.uc > urun.uc or any(_genel(d) for d in urun.dal))) and bol.uc > 1 and _acik(bol, T, ad) <= 0.5:
        urun, ub = bol, True
    if urun is None and us:
        urun = max(us, key=lambda b: b.uc)

    # bölge
    gs = en_iyi("g")
    bolge = max(gs, key=lambda b: (round(_acik(b, T, ad), 2), b.uc)) if gs else None
    gb = False
    if bol:
        uc = Bolus(bolge_dal, bol.oran, [])
        if _acik(uc, T, ad) > max(0.5, _acik(bolge, T, ad) + 0.02 if bolge else 0.5):
            bolge, gb = uc, True

    if bolge and not gb:                                                                       # ABD dışı satış bir bölümün kendisiyse (Walmart International) onun ülkeleri
        for d in [d for x in bolge.dal for d in x.uclar() if _belirsiz(d.u, ad)]:
            e = next((e for e in bolumler if _tut(d.v, [e], adim)), None)
            if e:
                parca(d, (("s", e.u),), ("g",))

    # ülkeler: yalnız adı belli olanlar, hangi dağılımda geçerse geçsin
    yerler: Dict[str, Dizi] = {}
    for k in sirali:
        for q in kup[k]:
            for a in ("g",):
                for m in dict.fromkeys(dict(e).get(a) for e in q.d if len(e) == 1):
                    y = yer(m, ad.get(m, ""), ev) if m else None
                    if y and len(y[1]) == 2 and y[1] != "EV" and y[1] not in yerler and (q.T[-1] or 0) >= 0.9 * (T[-1] or 1):
                        yerler[y[1]] = q.d[((a, m),)]
    for x in (gs + ([bolge] if bolge else [])):
        for d in _hepsi(x.dal):
            y = yer(d.u, ad.get(d.u, ""), ev)
            if y and len(y[1]) == 2 and y[1] != "EV":
                yerler.setdefault(y[1], d.v)

    # bölüm kârı: satışın en çoğunu kapsayan kavram
    kar_ad, kar, en = "", {}, 0.0                                                            # type: str, Dict[str, Dizi], float
    for o, q in sorted(karlar.values(), key=lambda x: x[0]):
        p = _kapsam(bol.dal, q) / (T[-1] or 1) if bol else 0.0
        if p > en + 0.02:
            en, kar_ad, kar = p, KAR[o][1], q
    brutlar = {dict(e).get("b") or dict(e)["s"]: v for k in reversed(sirali) for e, v in kup[k][1].d.items() if all(a in "sb" for a, _ in e)} if bol else {}
    brut = bool(bol) and any("limination" in d.u for d in bol.dal)                             # type: ignore[union-attr]

    ek = {a: next(iter(en_iyi(a)), None) for a in "pkm"}
    return Kirilim(cik, bil, h["ccy"], h["y"], T, ad, urun, ub, bolge, gb, [Bolum(d, kar.get(d.u, [None] * n), brutlar.get(d.u) or d.v) for d in bolumler], brut, kar_ad, ek["p"], ek["k"], ek["m"], musteriler(h, ad, T), yerler, ev)


_KAC = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_ADSIZ = re.compile(r"\b(no|threshold|individual|each|any|single|less than|noncustomer)\b")


def musteriler(h: dict, ad: Dict[str, str], T: Dizi) -> List[Musteri]:
    """Satışın yüzde onunu geçen müşteriler. Alacak, tedarikçi ve bölge yoğunlaşması karışmaz; "hiçbir müşteri %10'u geçmiyor" cümlesindeki %10 sayılmaz."""
    n = len(h["y"])
    pay: Dict[str, Dizi] = {}
    ust_: Dict[str, float] = {}
    for k, d, i, v, _ in h["f"]:
        x = {a: _son(u) for a, u in d.items()}
        if k in YOGUN:
            olcu, tur = x.get("ConcentrationRiskByBenchmark", ""), x.get("ConcentrationRiskByType", "")
            m = d.get("MajorCustomers", "")
            if k != "PercentageOfEntitysRevenue" and not re.search("Revenue|Sales", olcu) or re.search("Receivable|Cost|Purchase|Supplier|Geographic|Product|Lender", olcu + tur) or not m and "Customer" not in tur:
                continue
            if any(a not in ("ConcentrationRiskByBenchmark", "ConcentrationRiskByType", "MajorCustomers", "Range", "StatementBusinessSegments", "ConsolidationItems") for a in d):
                continue
            s = _yalin(ad.get(m, "") or _ayir(m))
            if not 0.005 < v <= 1 or _ADSIZ.search(s) and not re.search(r"\b(one|a)\b", s) or not m and v <= 0.1:
                continue
            if x.get("Range", "").startswith("Max"):
                ust_[m] = max(v, ust_.get(m, 0.0)) if i == n - 1 else ust_.get(m, 0.0)
                continue
            q = pay.setdefault(m, [None] * n)
            q[i] = max(v, q[i] or 0.0) if x.get("Range") is None else v
        elif k in SATIS and T[i]:
            m = d.get("MajorCustomers", "")
            e, _p = _yer(d)
            if m and len(e) == 1 and re.search(r"customer|government|inc\b|corp|wal ?mart|amazon|apple", _yalin(ad.get(m, "") + " " + _ayir(m))) and m not in pay:
                pay[m] = [None] * n
            if m and len(e) == 1 and m in pay and pay[m][i] is None:
                pay[m][i] = v / T[i]                                                         # type: ignore[operator]
    out = []
    for m, p in pay.items():
        s = _yalin(ad.get(m, "") or _ayir(m)).split()
        kac = next((_KAC[w] for w, x in zip(s, s[1:]) if w in _KAC and s[-1][-1:] == "s"), 1)          # "three largest wholesalers"; "customer two" tek müşteridir
        out.append(Musteri(m, adi(m, ad) if m else "", p, ust_.get(m) or None, kac))
    return sorted((m for m in out if m.pay[-1] is not None), key=lambda m: -(m.pay[-1] or 0))


# --- şirketin son yıllık raporu -------------------------------------------------------------------------------------------------
ESKI = {2115436: 34088}                            # yeni çatı şirket kurulunca numara değişir, yıllık rapor eski numarada kalır (Exxon Mobil)
NY = {"EQ:TCELL": "US:TKC"}                        # Borsa İstanbul'da da New York'ta da işlem gören şirket
_bellek: Dict[int, Tuple[str, Optional[Kirilim]]] = {}


def _ornek(cik: int, no: str) -> str:
    """Sayı dosyasının adı belgeninkinden türemiyorsa (2019 öncesi rapor, eki asıl belge olan bildirim) klasörün listesinden bulunur."""
    ds = [x["name"] for x in json.loads(sec.belge(cik, no, "index.json", "json"))["directory"]["item"]]
    q = [d for d in ds if d.endswith("_htm.xml")] or [d for d in ds if re.search(r"-\d{8}\w*\.xml$", d) and not re.search(r"_(lab|pre|cal|def|ref)\.xml$", d)]
    if not q:
        raise FetchError(errors.NOTFOUND, "Raporda makinece okunan sayı yok")
    return q[0]


def _yok_mu(cik: int, no: str, ad: str) -> Optional[bytes]:
    try:
        return sec.belge(cik, no, ad)
    except FetchError as e:
        if e.kind != errors.NOTFOUND:
            raise
        return None


def _indir(cik: int, b: edgar.Bildirim) -> dict:
    h = oku(_yok_mu(cik, b.no, re.sub(r"\.html?$", "", b.belge, flags=re.I) + "_htm.xml") or sec.belge(cik, b.no, _ornek(cik, b.no)))
    uy = sorted({u for f in h["f"] for u in f[1].values() if ":" in u})
    h["ad"] = {}
    for ad in ([h["xsd"][:-4] + "_lab.xml", h["xsd"]] if uy and h["xsd"].endswith(".xsd") else []):          # bazı raporlarda etiketler ayrı dosyada değil, şemanın içindedir
        ham = _yok_mu(cik, b.no, ad)
        h["ad"] = etiketler(ham, uy) if ham else {}
        if h["ad"]:
            break
    return dict(h, no=b.no)


def al(sym: str, wait: float = 8.0) -> Optional[Kirilim]:
    """Şirketin son yıllık raporundaki kırılım. SEC'e yıllık rapor vermiyorsa None. Elde eskisi varsa o döner, yeni rapor arkada alınır; hiç yoksa beklenir (Slow)."""
    sym = NY.get(sym, sym)
    x = edgar.sirket(sym, wait)
    if x is None:
        return None
    n, hepsi = x.cik, x.hepsi
    if n in ESKI and not any(b.tur in YILLIK for b in hepsi):
        n = ESKI[n]
        hepsi = [edgar.Bildirim(*q) for q in cache.get(f"sec:dos:{n}", 30 * 86400, lambda: edgar._oku(n), src="SEC", wait=wait)[0]["d"]]
    b = next((b for b in hepsi if b.tur in YILLIK and b.xbrl), None)
    if b is None:
        return None
    k = f"sec:kir:{n}"
    eski = cache.read(k)
    h = cache.keep(k, f"{b.no}:{SUR}", lambda: _indir(n, b), src="SEC", wait=0 if eski else wait) or (eski[0] if eski else None)          # type: ignore[arg-type]
    if not h:
        return None
    if _bellek.get(n, ("",))[0] != h["no"]:
        r = inst.get(sym) or {}
        ev = "US" if b.tur.startswith("10-K") else _evi(r)
        _bellek[n] = h["no"], coz(h, n, next((q for q in hepsi if q.no == h["no"]), b), ev)
    return _bellek[n][1]


def _evi(r: dict) -> str:
    """20-F veren şirketin ülkesi (ISO 3166)"""
    k = ulke.bul((r.get("meta") or {}).get("ctry") or "")
    return ulke.hepsi()[k].iso2 if k else ""


# --- Borsa İstanbul -----------------------------------------------------------------------------------------------------------
# Tablo türüne göre gelirin parçaları: (kalem, adı). Sanayi şirketinde yurt içi ve yurt dışı satış dipnottan gelir
PARCA = {"XI_29": (("4BD", "Yurt dışı"), ("4BC", "Yurt içi")),
         "UFRS": (("3C", "Net faiz geliri"), ("3CA", "Net ücret ve komisyon"), ("3CC", "Ticari kâr/zarar"), ("3CB", "Temettü gelirleri"), ("3CD", "Diğer faaliyet gelirleri")),
         "UFRS_K": (("3AA", "Hayat dışı sigorta primleri"), ("3D", "Hayat sigortası"), ("3FA", "Emeklilik"), ("3AB", "Primlerin yatırım geliri"), ("3AC", "Diğer teknik gelir")),
         "XI_29K": (("A3AA", "Faktoring"), ("A3AB", "Finansman kredileri"), ("A3AC", "Finansal kiralama"))}


class Yerli(NamedTuple):
    """BIST şirketinin gelirinin parçaları: yıllar ve son 12 ay, son raporun alım gücüyle TL"""
    tur: str                         # tablo türü: XI_29 sanayi, UFRS banka, UFRS_K sigorta, XI_29K kiralama ve faktoring
    y: List[int]                     # 202112 … 202512
    son: int                         # son 12 ayın bittiği dönem
    p: List[Tuple[str, Dizi]]        # (ad, yıllar ve en sonda son 12 ay)
    T: Dizi                          # toplam gelir
    once: Dizi                       # parçaların bir yıl önceki 12 aylık tutarı, en sonda toplamın
    f: fin.Fin

    def pay(self, i: int, j: int) -> Optional[float]:
        """i. parçanın j. dönemdeki payı, %. Dipnottaki ayrım satışın tamamını kapsamayabilir (Pegasus); pay ayrımın kendi içinde bulunur."""
        t = sum(v[j] or 0.0 for _, v in self.p) if self.tur == "XI_29" else self.T[j]
        return 100 * (self.p[i][1][j] or 0.0) / t if t and t > 0 and self.p[i][1][j] is not None else None

    def kapsam(self, j: int = -1) -> float:
        """Parçaların toplamı / toplam gelir"""
        return sum(v[j] or 0.0 for _, v in self.p) / (self.T[j] or 1.0)


def yerli(f: fin.Fin) -> Optional[Yerli]:
    """Şirketin tablosunda bu ayrım yoksa None"""
    if f.grp not in PARCA or not f.last:
        return None
    ys = f.axis("y", 5)
    oku_ = lambda e: [f.value(y, e, "y", "reel") for y in ys] + [f.value(f.last, e, "ttm", "reel")]
    q = [(e, ad, v) for e, ad in PARCA[f.grp] for v in [oku_(e)] if any(v)]
    T = oku_(f.F["rev"])
    if len(q) < 2 or not T[-1] or not q[0][2][-1] or f.grp == "XI_29" and any((v[-1] or 0) < 0 for _, _, v in q):          # iade ve iskonto satırıyla eksiye düşen dipnot pay vermez
        return None
    return Yerli(f.grp, ys, f.last, [(ad, v) for _, ad, v in q], T, [f.value(f.last - 100, e, "ttm", "reel") for e in [e for e, _, _ in q] + [f.F["rev"]]], f)


# --- cüzdan -------------------------------------------------------------------------------------------------------------------
# Şirketler dünyayı farklı böler ("Asya Pasifik", "Japonya", "ABD dışı"); cüzdanda toplanabilsin diye satış birkaç büyük parçada birleşir
BUYUK = {"US": "ABD", "CN": "Çin ve Hong Kong", "TR": "Türkiye", "+EM": "Avrupa, Orta Doğu ve Afrika", "+AP": "Asya Pasifik'in kalanı", "+LA": "Amerika kıtasının kalanı", "": "Yeri ayrı yazılmayan"}
_KITA = {"US": "US", "+KA": "US", "+AM": "US", "CN": "CN", "HK": "CN", "MO": "CN", "TR": "TR", "+AV": "+EM", "+EM": "+EM", "+OD": "+EM", "+AF": "+EM", "+AS": "+AP", "+AP": "+AP", "+LA": "+LA"}
_BOLGE = {"Amerika": "+LA", "Asya ve Pasifik": "+AP", "Kafkasya ve Orta Asya": "+AP"}


def buyuk(y: str) -> str:
    """Yer kodu → BUYUK anahtarı. Amerika'yı ülkelere ayırmayan şirketin o satırı ABD sayılır: kıtadaki satışın çoğu oradadır."""
    if y in _KITA:
        return _KITA[y]
    b = next((x.bolge for x in ulke.hepsi().values() if x.iso2 == y), "") if len(y) == 2 else ""
    return _BOLGE.get(b, "+EM") if b else ""


def dagilim(k: Kirilim) -> Dict[str, float]:
    """Son yılın satışının yeri: {BUYUK anahtarı: pay}, toplamı 1; bölge vermeyen şirkette boş. Bölgenin içinde tek başına açıklanan ülke ayrılır (Apple: Amerika kıtasındaki ABD)."""
    if not k.bolge or not k.bolge.tam:
        return {}
    uc = [[(yer(d.u, k.ad.get(d.u, ""), k.ev) or ("", ""))[1], max(d.v[-1] or 0.0, 0.0)] for x in k.bolge.dal for d in x.uclar()]          # type: List[list]
    var = {y for y, _ in uc}
    icinde = lambda u, y: (y in ("", "-EV") or y == "-US" and u != "US" or y[:1] == "+" and (buyuk(y) == buyuk(u) or buyuk(u) == "CN" and buyuk(y) == "+AP" or buyuk(u) == "TR" and buyuk(y) == "+EM"))
    out: Dict[str, float] = {}
    for u, v in k.ulke.items():
        q = next((q for q in sorted(uc, key=lambda q: q[0][:1] != "+") if u not in var and v[-1] and icinde(u, q[0]) and q[1] >= v[-1]), None)
        if q:
            q[1] -= v[-1]
            q[0] = "+LA" if u == "US" and q[0][:1] == "+" else q[0]                      # ABD çıkınca kalan, kıtanın kalanıdır
            out[buyuk(u)] = out.get(buyuk(u), 0.0) + v[-1]                                # type: ignore[operator]
    for y, x in uc:
        out[buyuk(y)] = out.get(buyuk(y), 0.0) + x
    t = sum(out.values())
    return {y: x / t for y, x in out.items() if x > 0} if t else {}


class Cuzdan(NamedTuple):
    """Cüzdandaki şirketler malını nerede satıyor; her şirket cüzdandaki tutarıyla tartılır"""
    toplam: float
    bilinen: float                                 # satışının yeri bilinen şirketlerin tutarı
    yer: Dict[str, float]                          # {BUYUK anahtarı: tutar}; toplamı bilinen
    kim: Dict[str, List[Tuple[str, float]]]        # {BUYUK anahtarı: [(sembol, tutar)]}, büyükten küçüğe
    yok: List[str]                                 # satışının yeri bilinmeyenler, büyükten küçüğe
    yolda: List[str]                               # raporu şu an SEC'ten alınanlar; gelince ekran yenilenir

    def pay(self, y: str) -> float:
        """Satışının yeri bilinen paranın yüzde kaçı buraya dayanıyor"""
        return 100 * self.yer.get(y, 0.0) / self.bilinen if self.bilinen else 0.0


def satis_yeri(sym: str, sor: bool = True) -> Dict[str, float]:
    """Bir hissenin satışının yeri, BUYUK anahtarlarıyla; bilinmiyorsa boş. sor=False: elde yoksa SEC'e sorulmaz, Slow fırlar."""
    r = inst.get(sym) or {}
    if r.get("kind") == "EQ" and sym not in NY:
        try:
            y = yerli(fin.load(r["code"], fetch=False))
        except UserError:                                                                  # tablosu daha inmemiş
            return {}
        p = y.pay(0, -1) if y and y.tur == "XI_29" else None
        return {} if p is None else {"TR": 1 - p / 100, "": p / 100}
    if r.get("kind") not in inst.STOCKS and sym not in NY or etf.is_fund(r):
        return {}
    if not sor and not elde(sym):
        raise Slow()
    with req.brief(0.05):
        k = al(sym, 0.05)
    return dagilim(k) if k else {}


def portfoy(pozisyonlar: Iterable[Tuple[str, float]], yeni: int = 4) -> Cuzdan:
    """[(tam sembol, tutar)], tutarlar aynı parayla → satışın yeri. Ekranı bekletmez: eksik rapor arkada alınır, bir seferde en çok `yeni` şirket sorulur."""
    tutar: Dict[str, float] = {}
    for s, v in pozisyonlar:
        if v and v > 0:
            tutar[s] = tutar.get(s, 0.0) + v
    yer_: Dict[str, float] = {}
    kim: Dict[str, List[Tuple[str, float]]] = {}
    yok: List[str] = []
    yolda: List[str] = []
    for s, v in sorted(tutar.items(), key=lambda x: -x[1]):
        try:
            d = satis_yeri(s, len(yolda) < yeni)
        except Slow:
            yolda.append(s)
            continue
        except FetchError:
            d = {}
        for y, p in d.items():
            yer_[y] = yer_.get(y, 0.0) + v * p
            kim.setdefault(y, []).append((s, v * p))
        if not d:
            yok.append(s)
    return Cuzdan(sum(tutar.values()), sum(yer_.values()), dict(sorted(yer_.items(), key=lambda x: -x[1])), {y: sorted(q, key=lambda x: -x[1]) for y, q in kim.items()}, yok, yolda)


def elde(sym: str) -> bool:
    """Raporu daha önce alınmış mı (ağa gitmez); SEC'e bildirim vermeyen şirkette de True: sorulacak bir şey yok"""
    n = edgar.cik(NY.get(sym, sym))
    n = ESKI.get(n, n)
    return not n or cache.read(f"sec:kir:{n}") is not None

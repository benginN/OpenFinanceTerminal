"""Şirketin borcu ne zaman doluyor, ödeyecek parası var mı, faiz artarsa kârı ne olur? Ekranı BORC.

Yıl yıl takvim ABD'ye bildirim veren şirketlerin yıllık raporunda vardır (SEC). Ötekilerde bilanço borcu ikiye ayırır: bir yıl içinde dolan ve sonra dolan.
Borç, faiz ödenen borçtur: krediler, tahviller, finansman bonoları. Tedarikçiye borç ve vergi içinde değildir. Tutarlar şirketin rapor parasıyladır.
"""
from __future__ import annotations

import datetime as dt
import time
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, cal, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..sources import sec
from . import borsa, edgar, fin, inst, metrics, wfin

# SEC'in kalem adları. Bir yıl içinde dolan borcu şirketler ayrı adlarla bildirir: kimi tek toplam yazar, kimi uzun vadeli borcun bu yıl dolan kısmını ve kısa vadeli borçlanmayı ayrı
NAKIT, YATIRIM, UZUN_YATIRIM, UZUNDAN, SENET, KISA, UZUN, UZUN_SENET, _AKIM, _FAAL, _FINANS, _TEK, _D = (tuple(x.split("|")) for x in (
    "CashAndCashEquivalentsAtCarryingValue|CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents|Cash/"
    "ShortTermInvestments|MarketableSecuritiesCurrent|AvailableForSaleSecuritiesDebtSecuritiesCurrent|AvailableForSaleSecuritiesCurrent|DebtSecuritiesHeldToMaturityAmortizedCostAfterAllowanceForCreditLossCurrent/"
    "MarketableSecuritiesNoncurrent|AvailableForSaleSecuritiesDebtSecuritiesNoncurrent/"
    "LongTermDebtCurrent|LongTermDebtAndCapitalLeaseObligationsCurrent/"
    "NotesPayableCurrent|ConvertibleNotesPayableCurrent|SeniorNotesCurrent|SecuredDebtCurrent|LoansPayableCurrent/"
    "ShortTermBorrowings|CommercialPaper|OtherShortTermBorrowings|LinesOfCreditCurrent/"
    "LongTermDebtNoncurrent|LongTermDebtAndCapitalLeaseObligations/"
    "SeniorLongTermNotes|LongTermNotesPayable|ConvertibleLongTermNotesPayable|LongTermLineOfCredit|LongTermLoansPayable|OtherLongTermDebtNoncurrent/"
    "NetCashProvidedByUsedInOperatingActivities|PaymentsToAcquirePropertyPlantAndEquipment/"
    "OperatingLeaseLiability|OperatingLeaseLiabilityCurrent|OperatingLeaseLiabilityNoncurrent/"
    "FinanceLeaseLiability|FinanceLeaseLiabilityCurrent|FinanceLeaseLiabilityNoncurrent/"
    "DebtCurrent|LongTermDebt|DebtInstrumentCarryingAmount|Assets|FinanceLeaseInterestExpense/"
    "LongTermDebtMaturitiesRepaymentsOfPrincipal|InNextTwelveMonths|InYearTwo|InYearThree|InYearFour|InYearFive|AfterYearFive|RemainderOfFiscalYear").split("/"))
TOPLAM, BORCU, DEFTER, VARLIK, KIRA_FAIZ = _TEK
KIRA = (_FAAL, _FINANS)
_P = _D[0]
DILIM, KALAN = tuple(_P + x for x in _D[1:7]), _P + _D[7]      # KALAN ara raporda geçer: içinde bulunulan mali yılın sonuna kadar
YILLIK = ("10-K", "10-KT", "20-F", "40-F")
ESIK = {"Kamu hizmetleri": 1.5, "Gayrimenkul": 1.5}           # geliri sözleşmeli ya da tarifeli olan kolda daha düşük karşılama olağandır
KARSILAMA = 3.0
AYRI = ("Gayrimenkul", "Sanayi dağıtımı ve kiralama")          # işi borçla mal alıp kiraya vermek olanlar
VERGI = 0.21                                                   # ABD'nin kurumlar vergisi; şirketin kendi oranı bilinmiyorsa
BAYAT = 460                                                    # gün: yıllık raporu bundan eski takvim bugünü anlatmaz


class Takvim(NamedTuple):
    d: int                                   # bilanço günü
    v: List[Tuple[int, float]]               # (dilimin bittiği gün, tutar), yakından uzağa; son dilimin günü 0: daha sonrası
    no: str
    tur: str
    gun: int                                 # belgenin verildiği gün

    @property
    def toplam(self) -> float:
        return sum(x for _, x in self.v)


class Durum(NamedTuple):
    kay: str                                 # SEC, Yahoo, BIST
    ccy: str
    d: int                                   # bilanço günü
    kisa: Optional[float]                    # bir yıl içinde dolan borç
    uzun: Optional[float]                    # daha sonra dolan
    kasa: Optional[float]                    # nakit ve kısa vadeli yatırım
    nakit: Optional[float]
    uzy: Optional[float]                     # kasaya sayılmayan uzun vadeli menkul kıymet
    kira: bool                               # borcun içinde kiralama yükümlülüğü olabilir
    cfo: Optional[float]                     # son 12 ay işletme nakdi
    capex: Optional[float]                   # yatırım harcaması, eksi işaretli
    net: Optional[float]
    vergi: float                             # 0–1
    fk: Optional[float]                      # faaliyet kârı ÷ faiz gideri
    ort: Optional[float]                     # borcun ortalama faizi, %
    ortd: int                                # bu faizin ait olduğu dönemin sonu
    gec: List[Tuple[int, Optional[float], Optional[float], Optional[float]]]        # (gün, kasa, kısa, uzun), eskiden yeniye
    tak: List[Takvim]                        # yeniden eskiye
    no: str = ""                             # bilançonun belgesi

    @property
    def borc(self) -> Optional[float]:
        return None if self.kisa is None and self.uzun is None else (self.kisa or 0) + (self.uzun or 0)

    @property
    def fcf(self) -> Optional[float]:
        return None if self.cfo is None else self.cfo + (self.capex or 0)


def derece(kasa: Optional[float], kisa: Optional[float], borc: Optional[float], fcf: Optional[float]) -> str:
    """Dolan borcu neyle ödeyecek: yok (borcu yok denecek kadar az) | tum (kasa bütün borca yeter) | kasa (bir yıllığa yeter) | nakit (kasa ve bir yılın serbest nakdi yeter) | yeni (yeni borç gerekir) | "" (bilinmiyor)"""
    if kisa is None or kasa is None or borc is None:
        return ""
    if borc <= 0.02 * max(kasa, 0) or borc <= 0:
        return "yok"
    if kasa >= borc:
        return "tum"
    if kasa >= kisa:
        return "kasa"
    return "nakit" if fcf is not None and kasa + fcf >= kisa else "yeni"


# --- SEC: tek şirketin bütün kalemleri -------------------------------------------------------------------------------
def ilk(g: Callable[[str], Optional[float]], ks: Sequence[str]) -> Optional[float]:
    return next((x for x in map(g, ks) if x is not None), None)


def kisa_borc(g: Callable[[str], Optional[float]], ust: Optional[float] = None) -> Optional[float]:
    """Bir yıl içinde dolan borç, kiralama yükümlülükleri dışında. g: kalem adı → değer. ust: öteki kaynağın kiralamalı toplamı;
    iki satırın toplamı onu aşıyorsa biri ötekinin içindedir (IBM, Yum), büyüğü alınır."""
    x = g(TOPLAM)
    if x is not None:
        return x
    a, b = ilk(g, UZUNDAN), ilk(g, KISA)
    if a is None:
        xs = [v for v in map(g, SENET) if v is not None]
        a = sum(xs) if xs else None
    if a is None and b is None:
        return None
    a, b = a or 0.0, b or 0.0
    return max(a, b) if ust and a + b > 1.02 * ust >= max(a, b) * 0.98 and a and b else a + b


def uzun_borc(g: Callable[[str], Optional[float]], kisa: Optional[float]) -> Optional[float]:
    x = ilk(g, UZUN)
    if x is None:
        xs = [v for v in map(g, UZUN_SENET) if v is not None]
        x = sum(xs) if xs else None
    if x is None and g(BORCU) is not None:
        x = max(0.0, g(BORCU) - (ilk(g, UZUNDAN) or 0))              # type: ignore[operator]
    return x


def kiralama(g: Callable[[str], Optional[float]]) -> Optional[float]:
    """Kiralama yükümlülüklerinin toplamı; borç takvimine girmez, ama öteki kaynağın borç toplamının içindedir."""
    xs = [g(a) if g(a) is not None else None if g(b) is None and g(c) is None else (g(b) or 0) + (g(c) or 0) for a, b, c in KIRA]         # type: ignore[operator]
    return None if xs == [None, None] else sum(x or 0 for x in xs)


def _gun(s: str) -> int:
    return int(s.replace("-", ""))


def _ara(a: int, b: int) -> int:
    return (tr.to_date(b) - tr.to_date(a)).days


def yil_toplami(xs: Sequence[dict]) -> Optional[float]:
    """Dönem kaleminin son 12 ayı: son mali yıl + bu yılın geçen dönemi − geçen yılın aynı dönemi. Ara dönem bildirilmiyorsa son yıl."""
    q = {(_gun(x["start"]), _gun(x["end"])): x["val"] for x in xs if "start" in x}
    ys = [k for k in q if 350 <= _ara(*k) <= 380]
    if not ys:
        return None
    a, b = max(ys, key=lambda k: k[1])
    bu = max((k for k in q if 0 < _ara(b, k[0]) <= 4 and _ara(*k) < 300), key=lambda k: k[1], default=None)
    once = next((k for k in q if bu and abs(_ara(a, k[0])) <= 4 and abs(_ara(*k) - _ara(*bu)) <= 8), None)
    return q[(a, b)] + (q[bu] - q[once] if bu and once else 0)


def ekle(d: int, y: int) -> int:
    return d + y * 10000 - (1 if d % 10000 == 229 and y % 4 else 0)


def ozet(v: dict) -> dict:
    """sec.kalemler yanıtından borçla ilgili kalemler: {ccy, b: [[gün, nakit, yatırım, kısa, uzun, uzun yatırım, kiralama, belge no]], t: [[gün, [[dilim sonu, tutar]], belge no, tür, veriliş]]}"""
    f = (v.get("facts") or {}).get("us-gaap") or {}
    sayim: Dict[str, int] = {}
    for u, xs in (f.get(VARLIK) or {}).get("units", {}).items():
        sayim[u] = len(xs)
    ccy = max(sayim, key=lambda u: sayim[u]) if sayim else "USD"

    def satir(k: str) -> Iterator[dict]:
        return (x for x in (f.get(k) or {}).get("units", {}).get(ccy, ()) if "start" not in x and x["form"].split("/")[0] in YILLIK + ("10-Q", "10-QT"))

    anlik: Dict[str, Dict[int, dict]] = {}
    for k in (*NAKIT, *YATIRIM, *UZUN_YATIRIM, TOPLAM, *UZUNDAN, *SENET, *KISA, *UZUN, *UZUN_SENET, BORCU, DEFTER, *KIRA[0], *KIRA[1], VARLIK):
        q = anlik[k] = {}
        for x in satir(k):
            d = _gun(x["end"])
            if d not in q or x["filed"] >= q[d]["filed"]:                      # aynı günün sonradan düzeltilen değeri geçerlidir
                q[d] = x
    al = lambda d: lambda k: anlik[k][d]["val"] if d in anlik[k] else None
    b = []
    for d in sorted(set(anlik[VARLIK]) | set(anlik[NAKIT[0]])):
        g = al(d)
        n = ilk(g, NAKIT)
        if n is None:
            continue
        k = kisa_borc(g)
        b.append([d, n, ilk(g, YATIRIM), k, uzun_borc(g, k), ilk(g, UZUN_YATIRIM), kiralama(g), (anlik[VARLIK].get(d) or anlik[NAKIT[0]].get(d) or {}).get("accn", "")])

    bel: Dict[str, dict] = {}
    for i, k in enumerate((*DILIM, KALAN)):
        for x in satir(k):
            q = bel.setdefault(x["accn"], {"form": x["form"], "filed": x["filed"], "v": {}})
            e = q["v"].get(i)
            if e is None or x["end"] > e[0]:
                q["v"][i] = (x["end"], x["val"])
    ye = max((d for d, x in anlik[VARLIK].items() if x["form"].split("/")[0] in YILLIK), default=0) % 10000
    tak: Dict[int, list] = {}
    for no, q in bel.items():
        son = max(e for e, _ in q["v"].values())
        v2 = {i: x for i, (e, x) in q["v"].items() if e == son}
        d, yillik = _gun(son), q["form"].split("/")[0] in YILLIK
        if sum(1 for i in v2 if i < 6) < 3 or sum(v2.values()) <= 0:
            continue
        if 6 in v2 and not yillik:                                             # ara rapor: önce mali yılın kalanı, sonra bütün yıllar
            bit = d // 10000 * 10000 + ye
            bit = bit if bit > d else ekle(bit, 1)
            v = [[bit, v2[6]]] + [[ekle(bit, i + 1), v2.get(i, 0.0)] for i in range(5) if i in v2] + ([[0, v2[5]]] if 5 in v2 else [])
        else:
            v = [[ekle(d, i + 1), v2.get(i, 0.0)] for i in range(5)] + [[0, v2.get(5, 0.0)]]
        t = sum(x for _, x in v)
        g = al(d)
        tum = g(DEFTER) or g(BORCU) or ((ilk(g, UZUNDAN) or 0) + (ilk(g, UZUN) or 0)) or 0
        if not yillik and (6 not in v2 or t < 0.9 * tum):                      # ara raporların çoğu takvimin yalnız bir bölümünü verir
            continue
        e = tak.get(d)
        if e is None or q["filed"] >= e[4]:
            tak[d] = [d, v, no, q["form"], q["filed"], tum]
    kf = yil_toplami((f.get(KIRA_FAIZ) or {}).get("units", {}).get(ccy, ()))
    return {"ccy": ccy, "kf": kf, "b": b[-44:], "t": [[x[0], x[1], x[2], x[3], _gun(x[4]), x[5]] for x in sorted(tak.values(), reverse=True)[:16]]}


def anahtar(n: int) -> str:
    return f"sec:borc:{n}"


def getir(n: int, son: str = "") -> dict:
    """son: şirketin son mali raporunun belge numarası. Değişmediyse 0,3–3 MB'lık dosya yeniden istenmez."""
    x = cache.read(anahtar(n))
    if x and son and x[0].get("son") == son:
        return x[0]
    return dict(ozet(sec.kalemler(n)), son=son)


def sec_ozet(sym: str, wait: float = 8.0) -> Tuple[Optional[dict], Optional[edgar.Sirket], Optional[cache.Meta]]:
    """(şirketin borç kalemleri, SEC kaydı, künye); SEC'e bildirim vermiyorsa (None, None, None)"""
    s = edgar.sirket(sym, wait)
    if s is None:
        return None, None, None
    son = next((b.no for b in s.hepsi if b.tur.split("/")[0] in YILLIK + ("10-Q",)), "")
    v, m = cache.get(anahtar(s.cik), 12 * 3600.0, lambda: getir(s.cik, son), src="SEC", as_of=lambda v: str(v["b"][-1][0]) if v["b"] else "", wait=wait)
    return v, s, m


# --- kaynakları birleştirme --------------------------------------------------------------------------------------------
def _yakin(a: int, b: int, gun: int = 45) -> bool:
    return bool(a and b) and abs((tr.to_date(a) - tr.to_date(b)).days) <= gun


def _faiz(f: Any) -> Tuple[Optional[float], int]:
    """(yıllık faiz gideri, dönem sonu). Kaynak kalemi yıllar önce açıklanmaz olmuşsa (Apple, 2023) o yılınki döner; günü bunu söyler."""
    v = f.trail("intexp")
    if v:
        return abs(v), f.day()
    a = f.A.get("intexp") or {}
    ds = [d for d, x in a.items() if x]
    return (abs(a[max(ds)]), max(ds)) if ds else (None, 0)


def _vergi(vergi: Optional[float], once: Optional[float], yoksa: float) -> float:
    x = metrics.div(vergi, once) if once and once > 0 else None
    return yoksa if x is None or not 0 <= x <= 0.5 else x


def _tamam(x: Sequence, y: Optional[float]) -> bool:
    """SEC satırındaki borç bütün borcu kapsıyor mu? y: öteki kaynağın kiralama dahil toplamı. Notlarını ayrı adlarla bildiren şirkette (Realty Income) yalnız bir parça bulunur."""
    t = (x[3] or 0) + (x[4] or 0)
    if y is None:
        return x[3] is not None
    return t >= 0.9 * (y - x[6]) - 0.02 * y if x[6] is not None else x[3] is not None and t >= 0.5 * y


def yabanci(r: dict, f: Optional[wfin.Fin], s: Optional[dict] = None) -> Optional[Durum]:
    """Yabancı şirket: borç ve takvim SEC'ten, nakit akışı ve kâr mali tablodan. SEC'in toplu dosyası bilançonun gerisinde kaldıysa (Duke) ya da şirket orada değilse borç da mali tablodan."""
    if not f and not (s and s["b"]):
        return None
    L = f.last if f else lambda k, back=0: None
    T = f.ttm if f else lambda k: None
    d = f.day() if f else 0
    tak = [Takvim(x[0], [(a, b) for a, b in x[1]], x[2], x[3], x[4]) for x in (s or {}).get("t", ())]
    b = s["b"] if s and (not f or s["ccy"] == f.ccy) else []
    son = b[-1] if b and (not d or _yakin(b[-1][0], d) or b[-1][0] > d) else None
    yk = L("cashst") if L("cashst") is not None else L("cash")
    y = L("debt") if L("debt") is not None and son and _yakin(son[0], d) else None
    if son and not _tamam(son, y):
        son = None
    if son:
        kay, gun, nakit, uzy, no = "SEC", son[0], son[1], son[5], son[7]
        kasa = yk if yk is not None and _yakin(gun, d) else son[1] + (son[2] or 0)
        kisa, uzun, kira = son[3] or 0.0, son[4], False
        if uzun is None and L("debtlt") is not None and _ara(d, gun) < 200 and (y is None or kisa < 0.9 * y):          # uzun vadeli borcunu tek kalemde bildirmeyen (Deere)
            uzun = L("debtlt")
        elif uzun is None:
            uzun = tak[0].toplam - tak[0].v[0][1] if tak and _ara(tak[0].d, gun) < BAYAT else 0.0
        if y is not None and L("debtst") and kisa > 1.02 * L("debtst"):         # toplanan iki satırdan biri ötekinin içinde (IBM, Yum)
            kisa = L("debtst")
        gec = [(x[0], x[1] + (x[2] or 0), x[3], x[4]) for x in b if x[3] is not None]
        if gec and _yakin(gec[-1][0], d) and yk is not None:
            gec[-1] = (gec[-1][0], kasa, kisa, uzun)
    else:
        if not f:
            return None
        kay, gun, nakit, uzy, no, kasa, kisa, uzun, kira = "Yahoo", d, L("cash"), None, "", yk, L("debtst"), L("debtlt"), True
        if kisa is None and uzun is None and L("debt") is not None:
            uzun = L("debt")
        both = lambda k: {**(f.A.get(k) or {}), **(f.Q.get(k) or {})}          # type: ignore[union-attr]
        n0, n1, k0, u0 = both("cashst"), both("cash"), both("debtst"), both("debtlt")
        gec = [(x, n0.get(x, n1.get(x)), k0.get(x), u0.get(x)) for x in sorted(set(k0) | set(u0))]
        if kisa is None and uzun is not None and len(k0) == 0 and L("cashst") is not None and L("debt") == uzun:
            kisa = 0.0                                                          # kaynak bir yıl içinde dolan borcu hiç yazmıyorsa ve toplam uzun vadeliye eşitse yoktur
    fg, fd = _faiz(f) if f else (None, 0)
    if fg and kay == "SEC" and s and s.get("kf") and _yakin(fd, d, 100):        # faiz giderinin içinde kiralama faizi de var, borcun içinde kiralama yok (Microsoft)
        fg = fg - s["kf"] if s["kf"] < 0.4 * fg else None                       # çoğu kiralamanınsa kalanı borcun faizi diye okunmaz
    borc = (kisa or 0) + (uzun or 0)
    ort = None
    if fg and borc and f:
        # payda: o yılın başı ve sonundaki borcun ortalaması, faizle aynı dönemden
        if _yakin(fd, d, 100):
            once = next((x for x in reversed(gec) if 330 < (tr.to_date(gun) - tr.to_date(x[0])).days < 400), None)
            p = [borc] + ([(once[2] or 0) + (once[3] or 0)] if once else [])
        else:
            ds = f.A.get("debt") or {}
            p = [ds[x] for x in (fd, ekle(fd, -1)) if ds.get(x)]
        ort = fg / (sum(p) / len(p)) * 100 if p and sum(p) > 0 else None
        if ort is not None and not 0.1 <= ort <= 60:                          # yılın içinde alınıp kapanan borç ya da finansman kolu: oran anlamsız
            ort = None
    e = T("ebit") if T("ebit") is not None else T("op")
    return Durum(kay, f.ccy if f else (s or {})["ccy"], gun, kisa, uzun, kasa, nakit, uzy, kira, T("cfo"), T("capex"), T("net"), _vergi(T("tax"), T("pbt"), VERGI if r["kind"] == "US" else metrics.TAX),
                 metrics.div(e, fg), ort, fd, gec, tak if tak and _ara(tak[0].d, max(d, gun)) <= BAYAT else [], no)


def bist(code: str, quarters: int = 24, fetch: bool = True) -> Tuple[Optional[Durum], Any]:
    """Borsa İstanbul: (durum, tablolar); banka, sigorta ve finansman şirketinde durum None. Tutarlar son dönemin parasıyla."""
    f = fin.load(code, quarters, fetch)
    if f.grp != "XI_29":
        return None, f
    p, at = f.last, f.real(f.last)
    g = lambda k, q=p, view="ttm": f.get(k, q, view, "", p)
    top = lambda q: None if g("cash", q) is None else (g("cash", q) or 0) + (g("st_inv", q) or 0)
    gec = [(_ay_sonu(f.real(q)), top(q), g("st_debt", q), g("lt_debt", q)) for q in f.axis("q", quarters)]
    return Durum("BIST", "TRY", _ay_sonu(at), g("st_debt"), g("lt_debt"), top(p), g("cash"), None, True, g("cfo"), None if g("capex") is None else -abs(g("capex")), g("net"),
                 _vergi(None if g("tax") is None else -g("tax"), g("pretax"), metrics.TAX), None, None, 0, [x for x in gec if x[2] is not None], []), f


def _ay_sonu(ym: int) -> int:
    y, m = divmod(ym, 100)
    return tr.ymd(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))


# --- takvimin okunuşu ----------------------------------------------------------------------------------------------------
class Fark(NamedTuple):
    satir: List[Tuple[int, float, float]]    # (dilimin bittiği gün; 0: sonrası, geçen yılki rapor, bu yılki rapor)
    dolan: float                             # geçen yılki rapora göre bu yıl ödenecek olan
    onceki: float                            # geçen yılki toplam
    simdi: float
    yeni: float                              # vadesi gelmeyenlerin üstüne eklenen (eksi: erken ödenen)


def yillik(tak: Sequence[Takvim]) -> List[Takvim]:
    return [t for t in tak if t.tur.split("/")[0] in YILLIK]


def fark(tak: Sequence[Takvim]) -> Optional[Fark]:
    """Son iki yıllık raporun takvimi yan yana. Geçen yılın ikinci dilimi bu yılın ilk dilimiyle aynı günleri anlatır; en uzak dilimler ortak güne kadar toplanır."""
    ys = yillik(tak)
    b = ys[0] if ys else None
    a = next((x for x in ys[1:] if b and 330 < (tr.to_date(b.d) - tr.to_date(x.d)).days < 400), None)
    if not a or not b:
        return None
    ea, eb = [x for _, x in a.v], [x for _, x in b.v]
    if len(ea) != 6 or len(eb) != 6:
        return None
    rows = [(b.v[i][0], ea[i + 1], eb[i]) for i in range(4)] + [(0, ea[5], eb[4] + eb[5])]
    return Fark(rows, ea[0], a.toplam, b.toplam, b.toplam - (a.toplam - ea[0]))


def egri(D: Durum) -> List[Tuple[int, float, float]]:
    """Çizilecek dilimler: [(bittiği gün; 0 sonrası, takvimdeki tutar, kısa vadeli borçlanma)]. Bilanço takvimle aynı günün ise ilk dilime kısa vadeli borçlanma (finansman bonosu, banka kredisi) eklenir: takvim yalnız uzun vadeli borcundur."""
    t = D.tak[0] if D.tak else None
    if not t:
        return []
    ek = 0.0
    if D.kay == "SEC" and _yakin(t.d, D.d, 10) and D.kisa is not None:
        ek = max(0.0, D.kisa - t.v[0][1])
        ek = ek if ek > 0.03 * max(D.kisa, 1) else 0.0                         # iskonto ve değerleme farkı borç değildir
    return [(d, x, ek if not i else 0.0) for i, (d, x) in enumerate(t.v)]


# --- faiz artarsa ----------------------------------------------------------------------------------------------------------
def etki(D: Durum, tutar: float, puan: float) -> Tuple[float, Optional[float]]:
    """tutar'ın faizi puan kadar artınca: (yıllık ek faiz, yıllık kârdaki değişim %). Faiz gider yazıldığı için kâra vergiden sonrası yansır; zararda yüzde yoktur."""
    ek = tutar * puan / 100
    return ek, -ek * (1 - D.vergi) / D.net * 100 if D.net and D.net > 0 else None


def birikimli(D: Durum) -> List[Tuple[int, float]]:
    """Vadesi geldikçe yenilenecek borç: [(güne kadar, birikimli tutar)]; son satır tamamı (gün 0)."""
    borc, bas = D.borc or 0, ekle(D.d, 1)
    t = D.kisa or 0.0
    out = [(bas, t)]
    for d, x, _ in egri(D):
        if d and d > bas and not _yakin(d, bas, 10):
            t += x * min(1.0, _ara(max(bas, ekle(d, -1)), d) / 365)             # dilimin 12 aydan sonraya düşen bölümü
            out.append((d, t))
    return [(d, x) for d, x in out if 0 < x < 0.995 * borc] + ([(0, borc)] if borc > 0 else [])


def makas(D: Durum, sektor: Optional[str]) -> Optional[bool]:
    """Kredi notu yüksek şirketlerin faiziyle mi borçlanır? Not elimizde yok; faaliyet kârı faiz giderinin kaç katı, ona bakılır. Bilinmiyorsa None."""
    return None if D.fk is None else D.fk >= ESIK.get(sektor or "", KARSILAMA)


# --- bütün piyasa ----------------------------------------------------------------------------------------------------------
DUVAR = "sec:duvar"
EN_AZ = 500                                                    # bundan az şirket gelirse yanıt eksiktir, eldeki liste korunur
_BAK = (*NAKIT[:1], *YATIRIM[:3], TOPLAM, *UZUNDAN, *SENET[:2], *KISA[:2], *UZUN, KIRA[0][0])


def ceyrekler(bugun: Optional[dt.date] = None, n: int = 5) -> List[str]:
    """Bilançoları gelmeye başlamış son n çeyrek, yeniden eskiye: CY2026Q3I"""
    t = (bugun or cal.date()) - dt.timedelta(days=30)
    y, q = t.year, (t.month - 1) // 3
    out = []
    while len(out) < n:
        if q == 0:
            y, q = y - 1, 4
        out.append(f"CY{y}Q{q}I")
        q -= 1
    return out


def _cerceve(k: str, q: str) -> List[dict]:
    try:
        return sec.cerceve(k, q).get("data") or []
    except FetchError as e:
        if e.kind == errors.NOTFOUND:                                          # o çeyrekte bu kalemi kimse bildirmemiş
            return []
        raise


def topla(ctx: Any = None) -> str:
    """Haftalık iş: ABD'de bildirim veren bütün şirketlerin borç takvimi, kasası ve işletme nakdi. Kurum bir kalemi bütün şirketlerle tek dosyada verir; altmış kadar küçük istek."""
    qs = ceyrekler()
    ist = [(k, q) for q in qs for k in (*DILIM, KALAN)] + [(k, q) for q in qs[:2] for k in _BAK] + [(k, f"CY{int(qs[0][2:6]) - i}") for k in _AKIM for i in (0, 1)]
    tak: Dict[int, Dict[int, dict]] = {}
    bak: Dict[int, Dict[int, dict]] = {}
    akim: Dict[int, Dict[str, tuple]] = {}
    for i, (k, q) in enumerate(ist):
        if ctx:
            ctx.step(i, len(ist), q)
        for x in _cerceve(k, q):
            c, d = x["cik"], _gun(x["end"])
            if q[-1] != "I":
                e = akim.setdefault(c, {}).get(k)
                if e is None or d > e[0]:
                    akim[c][k] = (d, x["val"])
            else:
                (tak if k.startswith(_P) else bak).setdefault(c, {}).setdefault(d, {})[k] = x["val"]
    out = {}
    for c, q in bak.items():
        g = q[max(q)].get
        n, k = ilk(g, NAKIT), kisa_borc(g)
        if n is None or k is None:
            continue
        t = next(([d, [v.get(x, 0.0) for x in DILIM]] for d, v in sorted(tak.get(c, {}).items(), reverse=True) if KALAN not in v and sum(1 for x in DILIM if x in v) >= 3 and sum(v.values()) > 0), None)
        a = akim.get(c, {})
        out[str(c)] = [max(q), n, ilk(g, YATIRIM), k, uzun_borc(g, k), kiralama(g), *(a[x][1] if x in a else None for x in _AKIM), t]
    if len(out) < EN_AZ:
        raise FetchError(errors.CONTRACT, f"yalnız {len(out)} şirket")
    cache.write(DUVAR, {"q": qs[0], "s": out}, "SEC", str(max(x[0] for x in out.values())))
    return f"{len(out)} şirket, {sum(1 for x in out.values() if x[8])} takvim"


class Satir(NamedTuple):
    code: str
    d: int
    kisa: float
    uzun: Optional[float]
    kasa: float
    cfo: Optional[float]
    fcf: Optional[float]
    der: str                                 # derece()
    tak: Optional[list]                      # [bilanço günü, altı dilim]
    k: float                                 # rapor parasından listenin parasına


def turler(m: str, sn: Dict[str, dict]) -> Dict[str, str]:
    """finans: borç ham maddesidir, kasa kıyası bir şey anlatmaz | ayri: gayrimenkul ve kiralama | ana"""
    from . import yurtdisi
    g = (cache.read("gics") or ({},))[0] if m == "TR" else {}
    out = {}
    for k, x in sn.items():
        s, i = (g.get(k) or [yurtdisi.BIST_SEKTOR.get(x.get("sector") or "", ""), ""])[:2] if m == "TR" else (x.get("sector"), x.get("ind"))
        out[k] = "finans" if s == "Finans" else "ayri" if s in AYRI or i in AYRI else "ana"
    return out


def liste(m: str, sn: Dict[str, dict], ccy: str) -> List[Satir]:
    """Borsadaki şirketlerin bir yıllık borcu ve kasası; tek şirketin ekranıyla aynı hesap. sn: borsanın fotoğrafı (kod → alanlar)"""
    if m == "TR":
        return _liste_tr(sn)
    s = {}
    if m == "US":
        x = cache.read(DUVAR)
        s = x[0]["s"] if x else {}
    nums = edgar.numaralar() if s else {}
    out, var = [], set()
    xs = mdb.rows("SELECT i.id,i.code,i.ccy,i.kind,w.data IS NOT NULL AS dolu FROM inst i LEFT JOIN wfin w ON w.inst=i.id WHERE i.kind=?", "US" if m == "US" else "INT")
    for r in sorted((r for r in xs if r["code"] in sn), key=lambda r: -(sn[r["code"]].get("mcap_s") or 0)):
        x = sn[r["code"]]
        if x.get("dup"):
            continue
        n = str(nums.get(r["code"].replace(".", "-").replace("/", "-"), 0)) if s else "0"
        z = s.get(n)
        f = wfin.load(r["id"]) if r["dolu"] else None
        if n != "0":                                                           # aynı şirketin öteki pay grubu ya da imtiyazlı payı
            if n in var:
                continue
            var.add(n)
        if z:
            tak = z[8]
            b = {"ccy": "USD", "b": [[z[0], z[1], z[2], z[3], z[4], None, z[5], ""]], "t": [[tak[0], [[ekle(tak[0], i + 1) if i < 5 else 0, x] for i, x in enumerate(tak[1])], "", "10-K", 0]] if tak else []}
            D = yabanci(r, f if f and f.ccy == "USD" else None, b)
            cfo, fcf = (D.cfo, D.fcf) if D and D.cfo is not None else (z[6], None if z[6] is None else z[6] - abs(z[7] or 0))
        else:
            if not f:
                continue
            D, tak = yabanci(r, f), None
            cfo, fcf = (D.cfo, D.fcf) if D else (None, None)
        if not D or D.kisa is None or D.kasa is None or D.borc is None:
            continue
        out.append(Satir(r["code"], D.d, D.kisa, D.uzun, D.kasa, cfo, fcf, derece(D.kasa, D.kisa, D.borc, fcf), tak, wfin.fx(D.ccy, ccy) or 0.0))
    return out


def _liste_tr(sn: Dict[str, dict]) -> List[Satir]:
    out, var = [], set()
    for code in sn:
        ana = inst.main_class(code)
        if ana in var:
            continue
        var.add(ana)
        try:
            D, f = bist(ana, 5, False)
        except (FetchError, UserError, NoData):                                # tablosu hiç yayımlanmamış ya da daha inmemiş
            continue
        if D and D.kisa is not None and D.kasa is not None and D.borc is not None:
            out.append(Satir(ana, D.d, D.kisa, D.uzun, D.kasa, D.cfo, D.fcf, derece(D.kasa, D.kisa, D.borc, D.fcf), None, 1.0))
    return out


LISTE = "borc:liste:"


def _dolu(m: str) -> int:
    """Bilançosu inmiş şirket sayısı"""
    from . import yurtdisi
    if m == "TR":
        return mdb.val("SELECT COUNT(*) FROM fin_state WHERE last_ok>0", default=0)
    return mdb.val("SELECT COUNT(*) FROM inst i JOIN wfin w ON w.inst=i.id WHERE i.kind=? AND i.grp=? AND w.data IS NOT NULL", *yurtdisi._grp(m), default=0)


def hesapla(m: str) -> dict:
    from . import market, yurtdisi
    b, n = borsa.need(m), _dolu(m)
    xs = [list(x) for x in liste(m, market.snap(True)[1] if m == "TR" else yurtdisi.snap(m)[1], b.ccy)] if n else []
    if not xs:
        raise NoData(f"{b.country}: şirketlerin bilançosu daha inmedi", "Tablolar arka planda büyük şirketten küçüğe iniyor; tek şirketi hemen görmek için kodunu yaz: `AAPL BORC`")
    return {"n": n, "x": xs}


def tablo(m: str, wait: float = 8.0) -> List[Satir]:
    """liste(), saklanmış. Bilançolar seyrek değişir: eldeki hemen döner, yarım günden eskiyse arkada yenilenir. Kurulumda tablolar yavaş yavaş iner; o sırada liste de beş dakikada bir büyür."""
    x = cache.read(LISTE + m)
    tamam = bool(x) and _dolu(m) <= 1.05 * x[0]["n"]                           # type: ignore[index]
    v, _ = cache.get(LISTE + m, 12 * 3600.0 if tamam else 300.0, lambda: hesapla(m), wait=wait)
    return [Satir(*s) for s in v["x"]]


def job(ctx: Any) -> str:
    """Haftada bir bütün ABD'nin takvimi; her çalışmada açılışta en çok bakılan borsaların listesi."""
    from . import ev
    say, hata = "", None
    if time.time() - (mdb.val("SELECT fetched FROM kv WHERE k=?", DUVAR, default=0) or 0) > 6.5 * 86400:
        try:
            say = topla(ctx)
        except FetchError as e:                                                # listeler eldekiyle yenilenir, iş sonunda yine de başarısız sayılır
            hata = e
    for m in dict.fromkeys(("US", "TR", ev.ev().id)):
        try:
            cache.write(LISTE + m, hesapla(m))
        except (FetchError, NoData, UserError) as e:                           # borsanın fiyatı daha inmemiş
            say = f"{say}; {m}: {e}" if say else f"{m}: {e}"
    if hata:
        raise hata
    return say


def hazir() -> bool:
    """Bütün ABD'nin takvimi elde mi?"""
    return bool(mdb.val("SELECT 1 FROM kv WHERE k=?", DUVAR))

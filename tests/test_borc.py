"""Borç takvimi (BORC): SEC kalemlerinden takvim, bilançonun iki dilimi, dolan borcu neyle ödeyeceği, faiz artışının kâra etkisi, bütün piyasanın listesi.
Şirketler uydurmadır; yalnız ilk sınamadaki takvim Apple'ın iki yıllık raporundandır. Beklenen sayılar elle bulunmuştur."""
import datetime as dt
import unittest
from unittest import mock

from bt import fn
from bt.core import cache, errors
from bt.core.db import mdb
from bt.core.errors import FetchError, Slow
from bt.model import bars, borc as B, edgar, inst, wfin, yurtdisi
from tests.sahte import Dunya, gunler, hisse, kot, seri
from tests.test_yabanci import SANAYI, BANKA, ham

fn.load_all()
from bt.fn import borc as E        # noqa: E402

M = 1e6
P = "LongTermDebtMaturitiesRepaymentsOfPrincipal"
DILIM = ("InNextTwelveMonths", "InYearTwo", "InYearThree", "InYearFour", "InYearFive", "AfterYearFive")


def kalem(*xs):
    """[(gün, değer, belge no, tür, veriliş[, başlangıç])] → kurumun biçimi"""
    g = lambda d: f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d}"
    return {"units": {"USD": [dict({"end": g(x[0]), "val": x[1], "accn": x[2], "form": x[3], "filed": g(x[4])}, **({"start": g(x[5])} if len(x) > 5 else {})) for x in xs]}}


def takvim(d, v, no="A1", tur="10-K", gun=0):
    return B.Takvim(d, [(B.ekle(d, i + 1) if i < 5 else 0, x) for i, x in enumerate(v)], no, tur, gun)


def durum(**kw):
    x = dict(kay="SEC", ccy="USD", d=20260930, kisa=100.0, uzun=900.0, kasa=300.0, nakit=300.0, uzy=None, kira=False, cfo=500.0, capex=-200.0, net=400.0, vergi=0.25, fk=8.0, ort=4.0, ortd=20260930, gec=[], tak=[])
    return B.Durum(**dict(x, **kw))


class Hesap(unittest.TestCase):
    def test_derece(self):
        """Kasa, 12 aylık borç, toplam borç, bir yılda kalan nakit → dolan borcu neyle öder"""
        for x, k in (((100, 0, 0, 5), "yok"), ((100, 1, 2, 5), "yok"), ((100, 1, 2.1, 5), "tum"), ((100, 50, 100, 5), "tum"), ((100, 50, 101, 5), "kasa"), ((100, 100, 200, -5), "kasa"), ((100, 0, 200, -5), "kasa"),
                     ((100, 101, 200, 1), "nakit"), ((100, 102, 200, 1), "yeni"), ((100, 101, 200, None), "yeni"), ((0, 5, 5, -1), "yeni"), ((None, 5, 5, 1), ""), ((5, None, 5, 1), "")):
            self.assertEqual(B.derece(*x), k, x)
        self.assertEqual(set(E.DERECE), {"yok", "tum", "kasa", "nakit", "yeni"})

    def test_bir_yillik_borc(self):
        """Tek toplam varsa o; yoksa uzun vadeli borcun bu yıl dolan kısmı + kısa vadeli borçlanma. Toplam öteki kaynağı aşıyorsa biri ötekinin içindedir."""
        k = lambda **kw: (lambda a: kw.get(a))
        self.assertEqual(B.kisa_borc(k(DebtCurrent=12, LongTermDebtCurrent=10, CommercialPaper=2)), 12)
        self.assertEqual(B.kisa_borc(k(LongTermDebtCurrent=10, CommercialPaper=2)), 12)
        self.assertEqual(B.kisa_borc(k(NotesPayableCurrent=3, ConvertibleNotesPayableCurrent=4)), 7)
        self.assertEqual(B.kisa_borc(k(ShortTermBorrowings=5)), 5)
        self.assertIsNone(B.kisa_borc(k(LongTermDebtNoncurrent=5)))
        self.assertEqual(B.kisa_borc(k(LongTermDebtCurrent=10, ShortTermBorrowings=9), 10), 10)      # 19 > 10: aynı borç iki satırda
        self.assertEqual(B.kisa_borc(k(LongTermDebtCurrent=10, ShortTermBorrowings=9), 25), 19)
        self.assertEqual(B.uzun_borc(k(LongTermDebt=50, LongTermDebtCurrent=8), 8), 42)
        self.assertEqual(B.uzun_borc(k(LongTermNotesPayable=5, LongTermLineOfCredit=6), 0), 11)
        self.assertIsNone(B.uzun_borc(k(DebtCurrent=5), 5))
        self.assertEqual(B.kiralama(k(OperatingLeaseLiability=7, FinanceLeaseLiabilityCurrent=1, FinanceLeaseLiabilityNoncurrent=2)), 10)
        self.assertIsNone(B.kiralama(k()))

    def test_son_on_iki_ay(self):
        """Yıllık 100 + bu yılın dokuz ayı 90 − geçen yılın aynı dokuz ayı 70 = 120; ara dönem yoksa son yıl."""
        xs = lambda *q: kalem(*[(b, v, "A", "10-K", b, a) for a, b, v in q])["units"]["USD"]
        y, once, bu = (20250101, 20251231, 100), (20250101, 20250930, 70), (20260101, 20260930, 90)
        self.assertEqual(B.yil_toplami(xs(y, once, bu)), 120)
        self.assertEqual(B.yil_toplami(xs(y, bu)), 100)
        self.assertEqual(B.yil_toplami(xs((20240101, 20241231, 80), y)), 100)
        self.assertIsNone(B.yil_toplami(xs(bu)))

    def test_apple(self):
        """Apple'ın 2025 ve 2026 yıllık raporlarındaki takvim, milyon $. 91.344 − 12.392 = 78.952 kalırdı; 78.682 var: yeni uzun vadeli borç yok."""
        a, b = takvim(20250927, (12392, 10077, 9300, 5238, 4972, 49365), "A25"), takvim(20260926, (9990, 9300, 5178, 4956, 3750, 45508), "A26")
        F = B.fark([b, a])
        self.assertEqual((F.dolan, F.onceki, F.simdi, F.yeni), (12392, 91344, 78682, -270))
        self.assertEqual(F.satir[0], (20270926, 10077, 9990))
        self.assertEqual(F.satir[-1], (0, 49365, 3750 + 45508))                     # en uzak iki dilim ortak güne kadar toplanır
        self.assertIsNone(B.fark([b]))
        self.assertIsNone(B.fark([b, a._replace(d=20230930)]))                      # arada bir yıl eksik
        D = durum(d=20260926, kisa=11902.0, uzun=68200.0, kasa=56700.0, tak=[b])
        self.assertEqual(B.egri(D)[0], (20270926, 9990, 1912.0))                    # finansman bonosu takvimde yoktur, ilk çubuğa eklenir
        self.assertEqual(B.egri(D._replace(d=20261226))[0][2], 0.0)                 # bilanço takvimden yeniyse eklenmez

    def test_kalemlerden_ozet(self):
        """Yıllık raporun takvimi ve üçüncü çeyreğin “yılın kalanı” ile başlayan takvimi; yalnız ilk dilimleri veren ara rapor alınmaz; düzeltilen değer geçerlidir."""
        f = {"Assets": kalem((20251231, 1000, "Y", "10-K", 20260220), (20260630, 1010, "C", "10-Q", 20260801), (20260930, 1020, "C", "10-Q", 20261101)),
             "CashAndCashEquivalentsAtCarryingValue": kalem((20251231, 60, "Y", "10-K", 20260220), (20251231, 61, "C", "10-Q", 20261101), (20260930, 70, "C", "10-Q", 20261101)),
             "ShortTermInvestments": kalem((20260930, 5, "C", "10-Q", 20261101)), "LongTermDebtCurrent": kalem((20251231, 10, "Y", "10-K", 20260220), (20260930, 30, "C", "10-Q", 20261101)),
             "LongTermDebtNoncurrent": kalem((20251231, 90, "Y", "10-K", 20260220), (20260930, 100, "C", "10-Q", 20261101)),
             "OperatingLeaseLiability": kalem((20260930, 8, "C", "10-Q", 20261101))}
        for i, x in enumerate((10, 20, 30, 5, 5, 30)):
            f[P + DILIM[i]] = kalem((20251231, x, "Y", "10-K", 20260220), (20260930, (20, 30, 5, 5, 20, 48)[i], "C", "10-Q", 20261101), *([(20260630, 9, "K", "10-Q", 20260801)] if i < 3 else []))
        f[P + "RemainderOfFiscalYear"] = kalem((20260930, 2, "C", "10-Q", 20261101))
        v = B.ozet({"facts": {"us-gaap": f}})
        self.assertEqual(v["ccy"], "USD")
        self.assertEqual(v["b"], [[20251231, 61, None, 10, 90, None, None, "Y"], [20260930, 70, 5, 30, 100, None, 8, "C"]])
        self.assertEqual([x[0] for x in v["t"]], [20260930, 20251231])
        self.assertEqual(v["t"][0][1], [[20261231, 2], [20271231, 20], [20281231, 30], [20291231, 5], [20301231, 5], [20311231, 20], [0, 48]])
        self.assertEqual(v["t"][1][1], [[20261231, 10], [20271231, 20], [20281231, 30], [20291231, 5], [20301231, 5], [0, 30]])
        self.assertEqual(B.ozet({}), {"ccy": "USD", "kf": None, "b": [], "t": []})

    def test_faiz_etkisi(self):
        """1.000 borcun faizi 2 puan artarsa yılda 20 ek faiz; vergiden sonra 15, 400'lük kârın %3,75'i. Zararda yüzde yoktur."""
        self.assertEqual(B.etki(durum(), 1000, 2), (20.0, -3.75))
        self.assertEqual(B.etki(durum(net=-50.0), 1000, 2), (20.0, None))
        # bilanço 30 Eylül 2026, takvim yıl sonunda: ilk 12 ay bilançodan (100); 2027'nin son üç ayı dilimin 92/365'i
        D = durum(kisa=100.0, uzun=900.0, tak=[takvim(20251231, (80, 365, 200, 100, 55, 200))])
        x = B.birikimli(D)
        self.assertEqual([d for d, _ in x], [20270930, 20271231, 20281231, 20291231, 20301231, 0])
        self.assertAlmostEqual(x[1][1], 100 + 92)
        self.assertEqual((x[2][1], x[-1]), (392.0, (0, 1000.0)))
        self.assertEqual(B.birikimli(durum(tak=[])), [(20270930, 100.0), (0, 1000.0)])
        self.assertEqual(B.birikimli(durum(kisa=0.0, uzun=0.0)), [])

    def test_makas(self):
        self.assertEqual([B.makas(durum(fk=x), s) for x, s in ((8, "Sanayi"), (2, "Sanayi"), (2, "Kamu hizmetleri"), (1, "Gayrimenkul"), (None, None))], [True, False, True, False, None])

    def test_ceyrekler(self):
        """Bilançolar çeyrek bitince gelmeye başlar: 27 Aralık'ta son çeyrek Eylül, 15 Ocak'ta yine Eylül."""
        self.assertEqual(B.ceyrekler(dt.date(2026, 12, 27)), ["CY2026Q3I", "CY2026Q2I", "CY2026Q1I", "CY2025Q4I", "CY2025Q3I"])
        self.assertEqual(B.ceyrekler(dt.date(2027, 1, 15), 1), ["CY2026Q3I"])
        self.assertEqual(B.ceyrekler(dt.date(2027, 2, 15), 2), ["CY2026Q4I", "CY2026Q3I"])


class Cumle(unittest.TestCase):
    """Ekranın başındaki cevap: her eşiğin iki yanı ve veri yetmeyince susması."""

    def bak(self, *a, **kw):
        return E.cumle(durum(**kw), "$", *a)

    def test_kasa_yeter(self):
        self.assertEqual(self.bak(6.0), ["30 Eyl 2026 bilançosuna göre 12 ay içinde 100 $ borcu doluyor; kasasında 300 $ var.", "Borcunun tamamını bugünkü faizle (%6,0) yenilerse yıllık kârı %3,8 azalır."])
        self.assertEqual(self.bak(2.0)[1], "Borcunun tamamını bugünkü faizle (%2,0) yenilerse yıllık kârı %3,8 artar: bugün daha yüksek faiz ödüyor.")
        self.assertEqual(self.bak(4.0)[1], "Borcunun tamamını bugünkü faizle (%4,0) yenilemesi yıllık kârını değiştirmez.")
        self.assertEqual(self.bak(6.0, "", False, True)[1], "Borcunun tamamını %6,0 faizle yenilerse yıllık kârı %3,8 azalır.")
        self.assertEqual(self.bak(None)[1], "Borcunun faizi 1 puan artarsa yıllık kârı %1,9 azalır.")
        self.assertEqual(self.bak(kasa=1500.0, ort=None)[0], "Kasasındaki 1,50 bin $, 1,00 bin $ tutan bütün borcunu ödemeye yetiyor. Borcun 100 $ kadarı 12 ay içinde doluyor.")
        self.assertEqual(self.bak(kisa=0.0, uzun=0.0), ["Şirketin faiz ödediği borcu yok; 30 Eyl 2026 bilançosunda kasasında 300 $ var."])

    def test_kasa_yetmez(self):
        x = self.bak(kasa=40.0, ort=None)                          # açık 60, kalan nakit 300
        self.assertEqual(x[:2], ["30 Eyl 2026 bilançosuna göre 12 ay içinde 100 $ borcu doluyor; kasasında yalnız 40 $ var.", "Aradaki 60 $, şirketin yatırımlarından sonra bir yılda elinde kalan nakitle (300 $) kapanıyor."])
        self.assertEqual(self.bak(kasa=40.0, cfo=230.0)[1], "Yatırımlarından sonra bir yılda elinde kalan nakit (30 $) aradaki farka yetmiyor; 30 $ için borcunu yenilemesi gerekiyor.")
        self.assertEqual(self.bak(kasa=40.0, cfo=150.0)[1], "Yatırımları bir yılda ürettiği nakdi aştığı için elinde para da kalmıyor; dolan borcu ancak yenileyerek ödeyebilir.")
        self.assertEqual(self.bak(kasa=40.0, cfo=None)[1], "Aradaki 60 $ için ya işletmesinden nakit üretmesi ya da yeni borç bulması gerekiyor.")
        self.assertEqual(self.bak(None, "Bu kolda olağan.", kasa=40.0)[2], "Bu kolda olağan.")

    def test_susar(self):
        self.assertEqual(self.bak(kisa=None), [])
        self.assertEqual(self.bak(kasa=None), [])
        self.assertEqual(self.bak(6.0, net=-10.0)[1], "Şirket son 12 ayda zarar etti; borcunun faizi 1 puan artarsa zararı yılda 10 $ büyür.")
        self.assertEqual(len(self.bak(6.0, "", True)), 1)          # borcu müşteri kredilerinin kaynağıysa kâr cümlesi yazılmaz


class Piyasa(unittest.TestCase):
    """Bütün ABD: kurumun bir kalemi bütün şirketlerle verdiği dosyalardan liste."""

    def setUp(self):
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k=? OR substr(k,1,11)='borc:liste:'", B.DUVAR)

    def cerceve(self, v):
        def f(k, q):
            if (k, q) not in v:
                raise FetchError(errors.NOTFOUND, status=404)
            return {"data": [{"cik": c, "end": f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d}", "val": x} for c, d, x in v[k, q]]}
        return f

    def test_topla(self):
        q3, q4 = "CY2026Q3I", "CY2025Q4I"
        v = {("CashAndCashEquivalentsAtCarryingValue", q3): [(1, 20260930, 50), (2, 20260930, 60), (3, 20260930, 5)], ("CashAndCashEquivalentsAtCarryingValue", "CY2026Q2I"): [(1, 20260630, 999)],
             ("LongTermDebtCurrent", q3): [(1, 20260930, 20)], ("CommercialPaper", q3): [(1, 20260930, 4)], ("LongTermDebtNoncurrent", q3): [(1, 20260930, 200)], ("DebtCurrent", q3): [(2, 20260930, 90)],
             ("NetCashProvidedByUsedInOperatingActivities", "CY2026"): [(1, 20260630, 33)], ("NetCashProvidedByUsedInOperatingActivities", "CY2025"): [(1, 20250630, 11), (2, 20251231, 7)],
             (P + "RemainderOfFiscalYear", q3): [(1, 20260930, 3)], (P + "InNextTwelveMonths", q3): [(1, 20260930, 77)], (P + "InYearTwo", q3): [(1, 20260930, 77)], (P + "InYearThree", q3): [(1, 20260930, 77)]}
        for i, x in enumerate((10, 20, 30, 40, 50, 60)):
            v[P + DILIM[i], q4] = [(1, 20251231, x)] + ([(2, 20251231, x)] if i < 2 else [])
        with mock.patch.object(B.sec, "cerceve", side_effect=self.cerceve(v)) as f, mock.patch.object(B, "EN_AZ", 2), mock.patch.object(B.cal, "date", lambda: dt.date(2026, 12, 27)):
            self.assertEqual(B.topla(), "2 şirket, 1 takvim")
            self.assertLess(f.call_count, 80)
        s = cache.read(B.DUVAR)[0]["s"]
        self.assertEqual(s["1"], [20260930, 50, None, 24, 200, None, 33, None, [20251231, [10, 20, 30, 40, 50, 60]]])           # ara raporun "yılın kalanı" ile başlayan takvimi alınmaz
        self.assertEqual(s["2"][-1], None)                                                                                 # iki dilimden takvim olmaz
        self.assertNotIn("3", s)                                                                                           # borç satırı yoksa bilinmiyor demektir, sıfır değil
        with mock.patch.object(B.sec, "cerceve", side_effect=self.cerceve({})), self.assertRaises(FetchError):
            B.topla()
        self.assertEqual(cache.read(B.DUVAR)[0]["s"]["1"][1], 50)                                                          # boş yanıt eldekini silmez

    def test_kurum_geri_cevirince(self):
        """Liste eldekiyle yine hesaplanır; iş başarısız sayılır ki yeniden denensin."""
        with mock.patch.object(B.sec, "cerceve", side_effect=FetchError(errors.BLOCKED, status=403)), mock.patch.object(B, "hesapla", return_value=[]) as h, self.assertRaises(FetchError):
            B.job(None)
        self.assertGreaterEqual({c[0][0] for c in h.call_args_list}, {"US", "TR"})


class Ekran(Dunya):
    """BORC uçtan uca: uydurma üç şirket, bir banka, bir fon."""

    def setUp(self):
        super().setUp()
        self.g = gunler(20261224, 300)
        for s, p in (("RT:US10Y", 5.0), ("FX:USDTRY", 50.0), ("FX:EURUSD", 1.25)):
            r = inst.get(s)
            if r:
                kot(r, p, p)
                bars.put(s, [(d, None, None, None, p, None, None) for d in self.g], "cnbc")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE substr(k,1,4) IN ('sec:','borc')")
        self.addCleanup(edgar._cik.clear)

    def koy(self, m, kod, tablo, **kw):
        r = hisse(m, kod, **kw)
        kot(r, 50.0, 49.0, mcap=5e9)
        seri(r, {20261223: 49.0, 20261224: 50.0})                    # fiyat kaynağı tanıyor: taramada listeden düşmez
        self.yh.m[kod] = ham(**tablo)
        wfin.fetch(r)
        return r

    def ac(self, s="", hata=False, **p):
        x = fn.run("BORC", dict({"s": s}, **p))
        if not hata:
            self.assertIsNone(x.get("error"), x.get("error"))
        return x

    def blok(self, x, *t):
        out = []

        def gez(b):
            for y in b if isinstance(b, list) else [b]:
                if y["t"] in t:
                    out.append(y)
                gez(y.get("blocks", []))
        gez(x["blocks"])
        return out

    TABLO = dict(SANAYI, Q_CurrentDebtAndCapitalLeaseObligation=(40, 40, 40, 40, 40), Q_LongTermDebtAndCapitalLeaseObligation=(190, 190, 185, 182, 180))

    def test_iki_dilim(self):
        """SEC'e bildirim vermeyen şirket: takvim yerine bilançonun iki dilimi, neden öyle olduğu yazılı."""
        self.koy("DE", "ZBRC.DE", self.TABLO)
        x = self.ac("INT:ZBRC.DE")
        self.assertIn("12 ay içinde 40,0 mn", self.blok(x, "note")[0]["text"])
        b = self.blok(x, "bars")
        self.assertEqual([y["title"] for y in b][:2], ["Borç ne zaman doluyor?", "Neyle ödeyecek?"])
        self.assertIn("yıl yıl takvim yok", b[0]["note"])
        self.assertEqual([y["v"] for y in b[0]["series"]], [[40 * M, 180 * M]])

    def test_sec_gelmeyince(self):
        """Kurum beklerken ve geri çevirirken ekran eldeki tabloyla açılır; nedeni üstte yazar."""
        self.koy("US", "ZBRC", self.TABLO)
        with mock.patch.object(B, "sec_ozet", side_effect=Slow("SEC")):
            self.assertIn("alınıyor", " ".join(str(y["text"]) for y in self.blok(self.ac("US:ZBRC"), "note")))
        with mock.patch.object(B, "sec_ozet", side_effect=FetchError(errors.BLOCKED, status=403)):
            x = self.ac("US:ZBRC")
            self.assertTrue(self.blok(x, "form"))
            self.assertEqual(self.blok(x, "bars")[0]["title"], "Borç ne zaman doluyor?")

    def test_banka_ve_fon(self):
        self.koy("US", "ZBNK", BANKA, sektor="Finans")
        with mock.patch.object(B, "sec_ozet", return_value=(None, None, None)):
            x = self.ac("US:ZBNK")
        self.assertFalse(self.blok(x, "tiles"))
        self.assertIn("özkaynağı varlıklarının %10,4 kadarı", self.blok(x, "note")[0]["text"])                      # 128 ÷ 1.230
        r = hisse("US", "ZFON", grp="ETF ABD")
        kot(r, 50.0, 49.0)
        with mock.patch.object(E.etf, "is_fund", return_value=True):
            self.assertIn("şirketler içindir", self.ac("US:ZFON", hata=True)["error"]["msg"])

    def test_liste(self):
        """Kasası yetmeyenler listelenir; banka listede yoktur, gayrimenkul ayrıdır; veri yokken ne yapılacağı yazar."""
        with mock.patch.object(yurtdisi, "snap", return_value=(20261223, {})):
            self.assertIn("daha inmedi", self.ac(m="FR", hata=True)["error"]["msg"])
        self.assertIsNone(cache.read(B.LISTE + "FR"))                                                      # boş liste saklanmaz: tablolar inince hemen dolsun
        az = dict(self.TABLO, Q_CashCashEquivalentsAndShortTermInvestments=(10,) * 5, Q_OperatingCashFlow=(5,) * 5, Q_CapitalExpenditure=(-14,) * 5, T_OperatingCashFlow=20, T_CapitalExpenditure=-56)
        for kod, t in (("ZAZ.DE", az), ("ZCOK.DE", self.TABLO), ("ZBNK.DE", BANKA), ("ZGYO.DE", az)):
            self.koy("DE", kod, t)
        sn = {k: {"sector": s, "mcap": 5e9, "mcap_s": 5e9, "px": 50.0, "ccy": "EUR", "name": k, "ld": 20261223} for k, s in (("ZAZ.DE", "Sanayi"), ("ZCOK.DE", "Sanayi"), ("ZBNK.DE", "Finans"), ("ZGYO.DE", "Gayrimenkul"))}
        self.assertEqual({x.code: x.der for x in B.liste("DE", sn, "EUR")}, {"ZAZ.DE": "yeni", "ZCOK.DE": "kasa", "ZGYO.DE": "yeni"})
        self.assertEqual(B.turler("DE", sn), {"ZAZ.DE": "ana", "ZCOK.DE": "ana", "ZBNK.DE": "finans", "ZGYO.DE": "ayri"})
        with mock.patch.object(yurtdisi, "snap", return_value=(20261223, sn)):
            kod = lambda **p: [y["code"]["v"] for y in self.blok(self.ac(m="DE", **p), "table")[0]["rows"]]
            self.assertEqual((kod(), kod(v="tum"), kod(g="ayri")), (["ZAZ.DE"], ["ZAZ.DE", "ZCOK.DE"], ["ZGYO.DE"]))

    def test_bist(self):
        """BIST: iki dilim, tutarlar son dönemin parasıyla; bankada ve aracı kurumda kasa kıyası yapılmaz."""
        class Fin:
            grp, last, tms = "XI_29", 202609, False
            v = {"cash": 200e9, "st_inv": 115e9, "st_debt": 198e9, "lt_debt": 814e9, "cfo": 186e9, "capex": -107e9, "net": 98e9, "tax": -25e9, "pretax": 123e9, "eq": 90.0, "tot_a": 900.0}

            def get(self, k, q=0, *a):
                return self.v.get(k)

            def real(self, q):
                return q

            def axis(self, v, n):
                return [202512, 202603, 202606, 202609]
        with mock.patch.object(B.fin, "load", return_value=Fin()):
            D, _ = B.bist("ZZZ")
            self.assertEqual((D.kasa, D.borc, D.fcf, D.d, round(D.vergi, 3)), (315e9, 1012e9, 79e9, 20260930, 0.203))
            self.assertEqual([x[0] for x in D.gec], [20251231, 20260331, 20260630, 20260930])
            self.assertEqual(B.derece(D.kasa, D.kisa, D.borc, D.fcf), "kasa")
            Fin.grp = "UFRS"
            self.assertIsNone(B.bist("ZZZ")[0])


if __name__ == "__main__":
    unittest.main()

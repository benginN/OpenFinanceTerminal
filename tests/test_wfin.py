"""Yabancı şirketlerin mali tabloları: kaynağın yanıtından oranlara. Bütün beklenen sayılar elle hesaplanmış."""
import json
import unittest
import zlib
from unittest import mock

from bt.core import errors, req
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import inst, wfin, yurtdisi
from tests.sahte import Dunya, hisse, kot

Y = (20231231, 20241231, 20251231)
C = (20250930, 20251231, 20260331, 20260630, 20260930)              # beş çeyrek


def ham(para="EUR", **kw):
    """yahoo.statements biçimi. kw: A_, Q_ ya da T_ öneki ve kaynağın kalem adı: A_NetIncome=(yıl başına değerler)"""
    on = {"A": ("annual", Y), "Q": ("quarterly", C), "T": ("trailing", (20260930,))}
    out = {}
    for k, v in kw.items():
        p, ad = k.split("_")
        pre, ds = on[p]
        v = v if isinstance(v, tuple) else (v,)
        out[pre + ad] = [(d, x, para) for d, x in zip(ds[-len(v):], v) if x is not None]
    return out


def fin(para="EUR", **kw):
    return wfin.Fin(wfin.parse(ham(para, **kw)))


class Ayristir(unittest.TestCase):
    def test_kalem_adlari(self):
        """Bir kalem kaynakta iki adla gelebilir; ilk dolu olan alınır. Tanınmayan kalem atılır, boş yanıt boş tablodur."""
        v = wfin.parse(ham(A_NetIncomeCommonStockholders=(1.0, 2.0, 3.0), A_NetIncome=(9.0, 9.0, 9.0), Q_StockholdersEquity=50.0, A_BasicAverageShares=5.0))
        self.assertEqual((v["ccy"], v["A"], v["Q"], v["T"]), ("EUR", {"net": dict(zip(Y, (1, 2, 3)))}, {"eq": {20260930: 50}}, {}))
        self.assertEqual(wfin.parse({}), {"ccy": "", "A": {}, "Q": {}, "T": {}})

    def test_kara_ortak_imtiyazli_pay(self):
        """Brezilya'da imtiyazlı pay kâra ortaktır: "adi pay sahiplerine düşen" kâr Bradesco'nun yarısıdır, piyasa değeri iki grubu da kapsar. Amerikan imtiyazlısı ise borç gibidir."""
        q = dict(A_NetIncomeCommonStockholders=(8.2, 11.3), A_NetIncome=(17.3, 23.7))
        self.assertEqual([wfin.parse(ham(p, **q))["A"]["net"][20251231] for p in ("BRL", "USD")], [23.7, 11.3])
        self.assertEqual(wfin.parse(ham("BRL", A_NetIncomeCommonStockholders=5.0))["A"]["net"], {20251231: 5.0})

    def test_kurus_ve_peni(self):
        """Peniyle yazılmış tablo sterline çevrilir; pay sayısı çevrilmez."""
        v = wfin.parse(ham("GBp", A_NetIncome=(0.0, 0.0, 250.0), A_OrdinarySharesNumber=(100.0, 100.0, 100.0)))
        self.assertEqual((v["ccy"], v["A"]["net"][20251231], v["A"]["n"][20251231], v["A"]["eps"][20251231]), ("GBP", 2.5, 100, 0.025))

    def test_turetilen_kalemler(self):
        """Kaynağın boş bıraktığı kalem eldekilerden tamamlanır, dolu olanın üstüne yazılmaz."""
        v = wfin.parse(ham(A_CostOfRevenue=60.0, A_GrossProfit=40.0, A_EBIT=25.0, A_ReconciledDepreciation=5.0, A_OperatingCashFlow=30.0, A_CapitalExpenditure=-12.0, A_CurrentDebt=7.0, A_LongTermDebt=13.0, A_CashAndCashEquivalents=4.0, A_NetIncome=18.0, A_ShareIssued=9.0))["A"]
        self.assertEqual({k: v[k][20251231] for k in ("rev", "op", "ebitda", "fcf", "debt", "netdebt", "eps")}, {"rev": 100, "op": 25, "ebitda": 30, "fcf": 18, "debt": 20, "netdebt": 16, "eps": 2})
        v = wfin.parse(ham(A_CostOfRevenue=60.0, A_GrossProfit=40.0, A_OperatingRevenue=101.0, A_OperatingIncome=24.0, A_EBIT=25.0, A_ReconciledDepreciation=5.0, A_NormalizedEBITDA=33.0, A_FreeCashFlow=1.0, A_OperatingCashFlow=30.0, A_CapitalExpenditure=-12.0, A_TotalDebt=50.0, A_CurrentDebt=7.0,
                           A_CashAndCashEquivalents=4.0, A_CashCashEquivalentsAndShortTermInvestments=60.0))["A"]
        self.assertEqual({k: v[k][20251231] for k in ("rev", "op", "ebitda", "fcf", "debt", "netdebt")}, {"rev": 101, "op": 24, "ebitda": 33, "fcf": 1, "debt": 50, "netdebt": -10})

    def test_eksik_kalemden_tamamlanmaz(self):
        """Yarısı bilinmeyen toplam yazılmaz: maliyeti bilinip brüt kârı bilinmeyenin satışı, amortismanı bilinmeyenin FAVÖK'ü boştur. Borç yalnız kısa vadeliyse odur."""
        v = wfin.parse(ham(A_CostOfRevenue=60.0, A_EBIT=25.0, A_OperatingCashFlow=30.0, A_CurrentDebt=7.0, A_NetIncome=18.0, A_OrdinarySharesNumber=0.0))["A"]
        self.assertEqual({k: v.get(k, {}).get(20251231) for k in ("rev", "ebitda", "fcf", "netdebt", "eps", "debt")}, {"rev": None, "ebitda": None, "fcf": None, "netdebt": None, "eps": None, "debt": 7})
        v = wfin.parse(ham(A_OperatingIncome=24.0, A_ReconciledDepreciation=5.0, A_LongTermDebt=9.0))["A"]
        self.assertEqual((v["ebitda"][20251231], v["debt"][20251231]), (29, 9))                    # FVÖK yoksa faaliyet kârından

    def test_bankanin_geliri(self):
        """Bankada satış yoktur: net faiz ve faiz dışı gelirin toplamı gelir sayılır."""
        v = wfin.parse(ham(A_NetInterestIncome=70.0, A_NonInterestIncome=30.0, A_TotalDeposits=900.0))
        self.assertEqual(v["A"]["rev"], {20251231: 100})
        self.assertEqual((wfin.Fin(v).bank(), wfin.Fin(v).insurer(), fin(A_TotalPremiumsEarned=5.0).insurer(), fin(A_NetInterestIncome=5.0).bank()), (True, False, True, False))

    def test_iki_para_birimi(self):
        """Şirket tablo parasını değiştirmiş (Compass: 2022 sterlin, sonrası dolar). Son dönemin parası geçerlidir, öteki paradaki dönemler alınmaz: iki paranın farkı büyüme gibi görünmesin."""
        v = ham("USD", A_NetIncome=(11.0, 20.0, 30.0), A_TotalAssets=(110.0, 200.0, 300.0), A_OrdinarySharesNumber=(5.0, 5.0, 5.0))
        for ds, ccy, net in ((Y[:1], "USD", {20241231: 20, 20251231: 30}), (Y[:2], "USD", {20251231: 30})):          # ikincisinde eski para çoğunlukta
            q = {k: [(d, x, "GBP" if d in ds else c) for d, x, c in xs] for k, xs in v.items()}
            x = wfin.parse(q)
            self.assertEqual((x["ccy"], x["A"]["net"], set(x["A"]["assets"]), len(x["A"]["n"])), (ccy, net, set(net), 3))
        q = {"annualNetIncome": [(20241231, 2.0, "GBP"), (20251231, 300.0, "GBp")]}                                  # aynı paranın iki birimi
        self.assertEqual(wfin.parse(q)["A"]["net"], {20241231: 2, 20251231: 3})

    def test_pay_sayisinin_parasi_yok(self):
        """Pay sayısında para kodu bulunmaz ya da farklıdır; atılmaz."""
        v = ham(A_NetIncome=(10.0, 20.0, 30.0))
        v["annualOrdinarySharesNumber"] = [(d, 5.0, "") for d in Y]
        self.assertEqual(wfin.parse(v)["A"]["n"], dict.fromkeys(Y, 5))


class Donem(unittest.TestCase):
    """ttm, last: son 12 ay ve bilanço tarihi"""

    def test_kaynagin_toplami(self):
        self.assertEqual(fin(A_NetIncome=(1.0, 2.0, 3.0), Q_NetIncome=(5.0, 5.0, 5.0, 5.0, 5.0), T_NetIncome=21.0).ttm("net"), 21)

    def test_bayat_toplam(self):
        """Kaynağın son 12 ay toplamı bilinen son çeyrekten geride kalmışsa kullanılmaz; çeyrekler toplanır."""
        for d, bekle in ((20260930, 21), (20260630, 22)):
            q = ham(Q_NetIncome=(100.0, 4.0, 5.0, 6.0, 7.0))
            q["trailingNetIncome"] = [(d, 21.0, "EUR")]
            self.assertEqual(wfin.Fin(wfin.parse(q)).ttm("net"), bekle, d)

    def test_dort_ceyrek(self):
        """Kaynak toplam vermiyorsa son dört çeyrek; beşincisi (bir yıl öncesi) katılmaz."""
        self.assertEqual(fin(A_NetIncome=(1.0, 2.0, 3.0), Q_NetIncome=(100.0, 4.0, 5.0, 6.0, 7.0)).ttm("net"), 22)

    def test_eksik_ceyrekte_yil(self):
        """Dört çeyreğin biri eksikse çeyrekler toplanmaz: üç çeyrek dört sanılmaz, son yıla düşülür."""
        self.assertEqual(fin(A_NetIncome=(1.0, 2.0, 3.0), Q_NetIncome=(4.0, 5.0, None, 7.0)).ttm("net"), 3)
        self.assertEqual(fin(A_NetIncome=(1.0, 2.0, 3.0), Q_NetIncome=(4.0, 5.0, None, 6.0, 7.0)).ttm("net"), 3)                    # dört değer var ama on beş aya yayılmış
        self.assertIsNone(fin(Q_NetIncome=(4.0, 5.0, 6.0)).ttm("net"))
        self.assertIsNone(fin(A_NetIncome=(1.0, 2.0, 3.0)).ttm("rev"))

    def test_yildan_eski_ceyrek(self):
        """Çeyreklik yayını bırakan şirkette eski dört çeyrek son yılın önüne geçmez; kaynağın bayat toplamı da."""
        q = {"quarterlyNetIncome": [(d, 1.0, "EUR") for d in (20240331, 20240630, 20240930, 20241231)], "annualNetIncome": [(20251231, 9.0, "EUR")]}
        self.assertEqual(wfin.Fin(wfin.parse(q)).ttm("net"), 9)
        q["trailingNetIncome"] = [(20241231, 4.0, "EUR")]
        self.assertEqual(wfin.Fin(wfin.parse(q)).ttm("net"), 9)
        q["trailingNetIncome"] = [(20260331, 10.0, "EUR")]
        self.assertEqual(wfin.Fin(wfin.parse(q)).ttm("net"), 10)

    def test_bilanco_tarihi(self):
        """Son değer çeyrekten ya da yıldan, hangisi yeniyse. Bir yıl öncesi 50 günden çok kayıyorsa boş."""
        f = fin(A_StockholdersEquity=(10.0, 20.0, 30.0), Q_StockholdersEquity=(28.0, 31.0, 32.0, 33.0, 34.0), Q_TotalAssets=(1.0,) * 5)
        self.assertEqual((f.last("eq"), f.last("eq", 1), f.last("eq", 2), f.last("n"), f.day()), (34, 28, None, None, 20260930))
        f = fin(A_StockholdersEquity=(10.0, 20.0, 30.0))
        self.assertEqual((f.last("eq"), f.last("eq", 1), f.last("eq", 2)), (30, 20, 10))

    def test_kisa_yil(self):
        """Hesap dönemini hazirandan aralığa çeviren şirkette altı aylık dönem bir yıl öncesi sayılmaz."""
        f = wfin.Fin(wfin.parse({"annualTotalAssets": [(20250630, 50.0, "EUR"), (20251231, 60.0, "EUR")]}))
        self.assertEqual((f.last("assets"), f.last("assets", 1)), (60, None))


class Piotroski(unittest.TestCase):
    IYI = dict(A_NetIncome=(5.0, 8.0, 12.0), A_TotalAssets=(100.0, 100.0, 100.0), A_OperatingCashFlow=(6.0, 9.0, 15.0), A_LongTermDebt=(30.0, 30.0, 20.0), A_CurrentAssets=(40.0, 40.0, 50.0), A_CurrentLiabilities=(20.0, 20.0, 20.0), A_OrdinarySharesNumber=(10.0, 10.0, 10.0),
               A_GrossProfit=(30.0, 30.0, 36.0), A_CostOfRevenue=(70.0, 70.0, 74.0))

    def test_dokuzda_dokuz(self):
        n, T = wfin.fscore(fin(**self.IYI))
        self.assertEqual((n, len(T), {x for _, x in T}), (9, 9, {True}))

    def test_her_olcut(self):
        """Ölçütler tek tek bozulunca puan sekize düşer ve yalnız o ölçüt kırmızıdır."""
        for ad, kw in (("Net kâr artıda", None), ("İşletme nakdi artıda", None), ("Aktif kârlılığı arttı", dict(A_NetIncome=(5.0, 13.0, 12.0), A_OperatingCashFlow=(6.0, 14.0, 15.0))), ("İşletme nakdi net kârdan büyük", dict(A_OperatingCashFlow=(6.0, 9.0, 11.0))),
                       ("Uzun vadeli borcun aktife oranı azaldı", dict(A_LongTermDebt=(30.0, 30.0, 30.0))), ("Cari oran arttı", dict(A_CurrentAssets=(40.0, 40.0, 40.0))), ("Yeni pay çıkarılmadı", dict(A_OrdinarySharesNumber=(10.0, 10.0, 10.1))), ("Brüt marj arttı", dict(A_GrossProfit=(30.0, 33.0, 36.0), A_CostOfRevenue=(70.0, 67.0, 74.0))),
                       ("Aktif devir hızı arttı", dict(A_GrossProfit=(30.0, 30.0, 36.0), A_CostOfRevenue=(70.0, 70.0, 63.0)))):
            if kw:
                n, T = wfin.fscore(fin(**dict(self.IYI, **kw)))
                self.assertEqual((n, [a for a, x in T if not x]), (8, [ad]), ad)

    def test_eksik_kalem(self):
        """Bilinmeyen ölçüt “hayır” değildir: dokuz ölçütün yedisi bilinmiyorsa puan verilmez."""
        q = {k: v for k, v in self.IYI.items() if k not in ("A_CurrentAssets", "A_GrossProfit", "A_CostOfRevenue")}                # cari oran, brüt marj, devir hızı bilinmiyor
        n, T = wfin.fscore(fin(**q))
        self.assertEqual((n, sum(x is None for _, x in T)), (None, 3))
        n, T = wfin.fscore(fin(**{k: v for k, v in self.IYI.items() if k not in ("A_CurrentAssets", "A_OrdinarySharesNumber")}))
        self.assertEqual((n, sum(x is None for _, x in T)), (7, 2))
        self.assertEqual(wfin.fscore(fin(A_NetIncome=5.0, A_TotalAssets=100.0)), (None, []))

    def test_iki_yil(self):
        """Üç yıl yoksa ortalama aktif yerine yılın kendi aktifi kullanılır; puan yine çıkar."""
        n, T = wfin.fscore(fin(**{k: v[1:] for k, v in self.IYI.items()}))
        self.assertEqual(n, 9)


class Oran(Dunya):
    """ratios: fiyatla birlikte. Şirket: satış 1000, net kâr 100, özkaynak 400, net borç 200, 50 pay; fiyat 40 → değer 2000"""
    T = dict(T_OperatingRevenue=1000.0, T_NetIncome=100.0, T_CostOfRevenue=600.0, T_GrossProfit=400.0, T_OperatingIncome=160.0, T_NormalizedEBITDA=220.0, T_FreeCashFlow=80.0, T_OperatingCashFlow=140.0, T_CapitalExpenditure=-60.0, T_InterestExpense=-16.0,
             A_OperatingRevenue=(800.0, 900.0, 990.0), A_NetIncome=(70.0, 80.0, 100.0), A_NormalizedEBITDA=(150.0, 200.0, 190.0), A_StockholdersEquity=(300.0, 330.0, 380.0), A_TotalAssets=(900.0, 950.0, 990.0),
             Q_StockholdersEquity=(320.0, 380.0, 385.0, 390.0, 400.0), Q_TotalAssets=(960.0, 990.0, 995.0, 998.0, 1040.0), Q_TotalDebt=(300.0, 300.0, 300.0, 300.0, 300.0), Q_CashAndCashEquivalents=(100.0, 100.0, 100.0, 100.0, 100.0), Q_OrdinarySharesNumber=(50.0,) * 5,
             Q_CurrentAssets=(300.0,) * 5, Q_CurrentLiabilities=(150.0,) * 5, Q_Inventory=(60.0, 60.0, 60.0, 60.0, 90.0), Q_AccountsReceivable=(90.0, 90.0, 90.0, 90.0, 110.0), Q_AccountsPayable=(50.0, 50.0, 50.0, 50.0, 70.0), Q_TotalLiabilitiesNetMinorityInterest=(600.0,) * 5, Q_RetainedEarnings=(200.0,) * 5,
             Q_OperatingRevenue=(200.0, 240.0, 245.0, 250.0, 265.0), Q_NetIncome=(20.0, 24.0, 25.0, 25.0, 26.0))
    BEKLE = {"fk": 20, "pddd": 5, "ey": 5, "roe": 100 / 360 * 100, "roa": 10, "nm": 10, "fs": 2, "ev": 2200, "fd_favok": 10, "fd_satis": 2.2, "pfcf": 25, "fcfy": 4, "gm": 40, "ebitm": 16, "ebitdam": 22, "fcfm": 8, "cr": 2, "qr": 1.4, "lev": 600 / 1040 * 100, "de": 75, "nde": 200 / 220, "nd": 200, "icr": 10, "at": 1,
             "dio": 75 / 600 * 365, "dso": 36.5, "dpo": 60 / 600 * 365, "ccc": 75 / 600 * 365 + 36.5 - 36.5, "capexs": 6, "cfon": 1.4, "eps": 2, "bvps": 8, "sps": 20, "g_rev": 10, "g_net": 25, "g_ebitda": -5, "g_eq": 25, "gq_rev": 32.5, "gq_net": 30, "roic": 160 * 0.75 / 560 * 100, "mcap": 2000, "shares": 50,
             "z": 3.25 + 6.56 * 150 / 1040 + 3.26 * 200 / 1040 + 6.72 * 160 / 1040 + 1.05 * 400 / 600, "r_px": 40, "r_d": 20261224, "per": 20260930, "q_rev": 265, "q_net": 26, "q_net0": 20}

    def oran(self, m="KR", kod="005930.KS", px=40.0, para=None, f=None, extra=None, **kw):
        r = hisse(m, kod)
        kot(r, px, px, **(extra or {}))
        return wfin.ratios(r, f or fin(para or r["ccy"], **dict(self.T, **kw)))

    def test_elle(self):
        x = self.oran()
        for k, v in self.BEKLE.items():
            self.assertAlmostEqual(x.get(k) or 0, v, 9, k)
        self.assertEqual(set(x) - set(self.BEKLE), set())

    def test_kaynagin_piyasa_degeri(self):
        """ABD'deki bir pay birden çok hisseyi temsil edebilir: kaynağın piyasa değeri varsa o kullanılır, pay başına değerler de ona göre çıkar, bilançodaki pay sayısı yazılmaz."""
        x = self.oran(extra={"mcap": 4000.0})
        self.assertEqual({k: round(x[k], 9) for k in ("fk", "pddd", "eps", "bvps", "mcap", "ev")}, {"fk": 40, "pddd": 10, "eps": 1, "bvps": 4, "mcap": 4000, "ev": 4200})
        self.assertNotIn("shares", x)

    def test_tablo_baska_parayla(self):
        """Tablosu dolar, hissesi yen (1 dolar 150 yen): 6.000 yenlik fiyat 40 dolardır. Oranlar aynı kalır, tutarlar ve pay başına değerler yen olur."""
        kot(inst.need("FX:USDJPY"), 150.0, 150.0)
        x = self.oran("JP", "7203.T", px=6000.0, para="USD")
        for k in ("fk", "pddd", "roe", "fd_favok", "fs", "pfcf", "ey", "z"):
            self.assertAlmostEqual(x[k], self.BEKLE[k], 9, k)
        for k, v in {"mcap": 300000, "ev": 330000, "nd": 30000, "eps": 300, "bvps": 1200, "sps": 3000, "q_rev": 39750, "q_net": 3900, "q_net0": 3000}.items():
            self.assertAlmostEqual(x[k], v, 6, k)

    def test_kuru_bilinmeyen_tablo(self):
        """Tablonun parası çevrilemiyorsa fiyatla karşılaştıran oranlar boş kalır; yalnız tabloya bakanlar durur."""
        x = self.oran("JP", "7203.T", px=6000.0, para="XYZ")
        for k in ("fk", "pddd", "fs", "ev", "fd_favok", "pfcf", "mcap", "ey", "fcfy", "nd"):
            self.assertNotIn(k, x)
        self.assertAlmostEqual(x["roe"], self.BEKLE["roe"])
        self.assertAlmostEqual(x["cr"], 2)

    def test_zarar_ve_eksi_ozkaynak(self):
        """Zararda F/K, eksi özkaynakta PD/DD ve özkaynak kârlılığı anlamsızdır: boş. Kazanç verimi eksi çıkar."""
        x = self.oran(T_NetIncome=-50.0, Q_StockholdersEquity=(-10.0, -10.0, -10.0, -10.0, -20.0), T_NormalizedEBITDA=-5.0, T_FreeCashFlow=-8.0)
        for k in ("fk", "pddd", "roe", "fd_favok", "pfcf", "de", "nde", "cfon", "g_eq"):
            self.assertNotIn(k, x, k)
        self.assertAlmostEqual(x["ey"], -2.5)
        self.assertAlmostEqual(x["fcfy"], -0.4)
        self.assertAlmostEqual(x["nm"], -5)

    def test_fiyat_yok(self):
        r = hisse("KR", "005930.KS")
        x = wfin.ratios(r, fin("KRW", **self.T))
        self.assertNotIn("fk", x)
        self.assertNotIn("r_px", x)
        self.assertAlmostEqual(x["eps"], 2)

    def test_bos_tablo(self):
        self.assertEqual(self.oran(f=wfin.Fin({})), {"r_px": 40, "r_d": 20261224})
        self.assertEqual(self.oran(f=fin("KRW", Q_OrdinarySharesNumber=50.0, Q_CurrentLiabilities=5.0)), {"r_px": 40, "r_d": 20261224, "mcap": 2000, "shares": 50, "ev": 2000})

    def test_para_degisince_buyume_bos(self):
        """2024 sterlin, 2025 dolar: iki yılın farkı büyüme değildir."""
        q = ham("KRW", A_NetIncome=(1.0, 20.0, 30.0), A_OperatingRevenue=(1.0, 200.0, 300.0))
        self.assertAlmostEqual(self.oran(f=wfin.Fin(wfin.parse(q)))["g_net"], 50)
        q["annualNetIncome"][1] = (20241231, 20.0, "GBP")
        q["annualTotalAssets"] = [(d, 9.0, "KRW") for d in Y]
        x = self.oran(f=wfin.Fin(wfin.parse(q)))
        self.assertNotIn("g_net", x)
        self.assertAlmostEqual(x["g_rev"], 50)

    def test_yil_atlanmissa(self):
        """Kaynakta aradaki yıl eksik ya da şirket hesap dönemini değiştirmiş (altı aylık “yıl”): büyüme ve F puanı hesaplanmaz. 52 ve 53 haftalık yıllar yıldır."""
        for ds, var in (((20231231, 20251231), False), ((20250630, 20251231), False), ((20241231, 20251231), True), ((20250103, 20260102), True), ((20241229, 20260104), True)):
            v = {"annual" + k: [(d, x, "KRW") for d, x in zip(ds, xs)] for k, xs in (("OperatingRevenue", (200.0, 300.0)), ("NetIncome", (20.0, 30.0)), ("TotalAssets", (100.0, 100.0)), ("OperatingCashFlow", (30.0, 40.0)), ("CurrentAssets", (10.0, 20.0)), ("CurrentLiabilities", (5.0, 5.0)),
                                                                                    ("GrossProfit", (20.0, 60.0)))}
            f = wfin.Fin(wfin.parse(v))
            x = self.oran(f=f)
            self.assertEqual(("g_rev" in x, "f" in x, wfin.fscore(f)[1] != []), (var, var, var), ds)

    def test_sifira_bolme(self):
        """Satışı, varlığı, borcu sıfır olan kabuk şirket hata vermez, oran da uydurmaz."""
        x = self.oran(f=fin("KRW", T_OperatingRevenue=0.0, T_NetIncome=0.0, T_InterestExpense=0.0, Q_TotalAssets=0.0, Q_StockholdersEquity=0.0, Q_TotalLiabilitiesNetMinorityInterest=0.0, Q_CurrentLiabilities=0.0, Q_OrdinarySharesNumber=0.0, A_OperatingRevenue=(0.0, 0.0, 0.0)))
        self.assertEqual({k for k in x if k not in ("r_px", "r_d", "per")} - {"nd"}, set())

    def test_banka(self):
        """Bankada satışa, FAVÖK'e ve net borca dayalı oran yoktur; yerine faiz marjı, kredi mevduat oranı ve kredi maliyeti."""
        x = self.oran(f=fin("KRW", A_NetInterestIncome=(50.0, 55.0, 60.0), A_NonInterestIncome=(20.0, 20.0, 20.0), A_TotalDeposits=(700.0, 750.0, 800.0), A_NetLoan=(500.0, 560.0, 640.0), A_TotalAssets=(1000.0, 1100.0, 1300.0), A_StockholdersEquity=(100.0, 110.0, 130.0), A_NetIncome=(10.0, 11.0, 12.0),
                                    A_CreditLossesProvision=(-5.0, -5.0, -6.0), A_OrdinarySharesNumber=(10.0, 10.0, 10.0), A_TotalDebt=(50.0, 50.0, 50.0), A_CashAndCashEquivalents=(5.0, 5.0, 5.0)), px=24.0)
        for k, v in {"nim": 5, "ldr": 80, "eqa": 10, "cor": 1, "roe": 10, "roa": 1, "fk": 20, "nm": 15, "g_net": 100 / 11}.items():
            self.assertAlmostEqual(x[k], v, 9, k)
        for k in ("fd_favok", "nde", "z", "cr", "gm", "f", "ev", "g_ebitda"):
            self.assertNotIn(k, x)

    def test_sigorta(self):
        """Hasar prim oranı: 100 primin 62'si hasara."""
        x = self.oran(f=fin("KRW", A_TotalPremiumsEarned=(80.0, 90.0, 100.0), A_NetPolicyholderBenefitsAndClaims=(-50.0, -55.0, -62.0), A_StockholdersEquity=(10.0, 11.0, 20.0), A_TotalAssets=(100.0, 100.0, 160.0), A_OrdinarySharesNumber=(5.0, 5.0, 5.0)), px=8.0)
        self.assertEqual({k: x.get(k) for k in ("loss", "eqa", "pddd", "ev", "nim")}, {"loss": 62, "eqa": 12.5, "pddd": 2, "ev": None, "nim": None})
        self.assertNotIn("loss", self.oran(f=fin("KRW", A_TotalPremiumsEarned=(80.0, 90.0, 100.0))))

    def test_azinlik_payi(self):
        """Bağlı ortaklıklardaki yabancı ortakların payı firma değerine ve yatırılan sermayeye katılır."""
        x = self.oran(Q_MinorityInterest=(40.0,) * 5)
        self.assertAlmostEqual(x["ev"], 2240)
        self.assertAlmostEqual(x["roic"], 160 * 0.75 / 600 * 100)              # (400 + 40 + 200 + 320 + 40 + 200) ÷ 2

    def test_sekiz_ceyrekle_buyume(self):
        """Sekiz çeyrek varsa büyüme son 12 ay ile ondan önceki 12 ayın kıyasıdır, takvim yılının değil."""
        q = {"quarterlyOperatingRevenue": [(d, x, "KRW") for d, x in zip((20241231, 20250331, 20250630, 20250930, 20251231, 20260331, 20260630, 20260930), (10.0, 10.0, 10.0, 10.0, 12.0, 12.0, 12.0, 14.0))], "annualOperatingRevenue": [(20241231, 1.0, "KRW"), (20251231, 5.0, "KRW")]}
        self.assertAlmostEqual(self.oran(f=wfin.Fin(wfin.parse(q)))["g_rev"], 25)


class Saklama(Dunya):
    def test_indir_sakla_oku(self):
        r = hisse("KR", "005930.KS")
        kot(r, 40.0, 40.0)
        self.yh.m["005930.KS"] = ham("KRW", **Oran.T)
        f = wfin.fetch(r)
        self.assertEqual((f.ttm("net"), wfin.load(r["id"]).ttm("net"), f.ccy), (100, 100, "KRW"))
        s = mdb.row("SELECT ratios,at,err FROM wfin WHERE inst=?", r["id"])
        self.assertEqual((json.loads(s["ratios"])["fk"], s["at"], s["err"]), (20, self.saat.t, ""))
        self.assertAlmostEqual(yurtdisi.snap("KR")[1]["005930.KS"]["fk"], 20)

    def test_kaynakta_yok(self):
        """Tablosu olmayan şirket hata değildir ve iki hafta yeniden sorulmaz; sonradan kaybolan tablo eldekini silmez."""
        a, b, c = hisse("KR", "000001.KS"), hisse("KR", "000002.KS"), hisse("EG", "COMI.CA")
        self.yh.m["000002.KS"] = ham("KRW", A_NetIncome=(1.0, 2.0, 3.0))
        self.assertIsNone(wfin.fetch(a))
        wfin.fetch(b)
        del self.yh.m["000002.KS"]
        self.assertIsNone(wfin.fetch(b))
        self.assertEqual((wfin.load(b["id"]).ttm("net"), wfin.load(a["id"])), (3, None))
        self.assertIsNone(wfin.fetch(c))                               # Yahoo'nun kapsamadığı borsa: hiç sorulmaz
        self.yh.soru.clear()
        self.assertIsNone(wfin.ensure(a))
        self.assertEqual(self.yh.soru, [])
        self.saat.t += 15 * 86400
        req.forget()
        wfin.ensure(a)
        self.assertEqual(self.yh.kodlar(), ["000001.KS"])

    def test_bos_tablolu_yanit(self):
        """Yanıt geldi ama içinde tanınan kalem yok: “yok” sayılır, eldeki tablo durur."""
        r = hisse("KR", "000001.KS")
        self.yh.m["000001.KS"] = ham("KRW", A_NetIncome=(1.0, 2.0, 3.0))
        wfin.fetch(r)
        self.yh.m["000001.KS"] = {}
        self.assertIsNone(wfin.fetch(r))
        self.assertEqual((wfin.load(r["id"]).ttm("net"), mdb.val("SELECT err FROM wfin WHERE inst=?", r["id"])), (3, "yok"))

    def test_kaynak_hatasi(self):
        """429 “tablo yok” diye saklanmaz; eldeki tablo varsa ekran onunla açılır, yoksa hata söylenir."""
        a, b = hisse("KR", "000001.KS"), hisse("KR", "000002.KS")
        self.yh.m["000001.KS"] = ham("KRW", A_NetIncome=(1.0, 2.0, 3.0))
        wfin.fetch(a)
        self.saat.t += 8 * 86400
        self.yh.hata = {k: FetchError(errors.RATE) for k in ("000001.KS", "000002.KS")}
        self.assertEqual(wfin.ensure(a).ttm("net"), 3)
        with self.assertRaises(FetchError):
            wfin.ensure(b)
        self.assertEqual((mdb.val("SELECT err FROM wfin WHERE inst=?", a["id"]), mdb.val("SELECT COUNT(*) FROM wfin WHERE inst=?", b["id"])), ("", 0))

    def test_saklanan_bicim(self):
        """Dönem anahtarları JSON'da yazıdır; geri okununca yine tarih sayısı olur. Oranlar altı basamağa yuvarlanır; hesabın günü ve dönem sonu yuvarlanmaz."""
        r = hisse("KR", "000001.KS")
        kot(r, 12.3456789, 12.0)
        self.yh.m["000001.KS"] = ham("KRW", A_NetIncome=(1.0, 2.0, 3.0))
        wfin.fetch(r)
        v = json.loads(zlib.decompress(mdb.val("SELECT data FROM wfin WHERE inst=?", r["id"])))
        self.assertEqual((set(v["A"]["net"]), wfin.load(r["id"]).years), ({str(d) for d in Y}, list(Y)))
        z = json.loads(mdb.val("SELECT ratios FROM wfin WHERE inst=?", r["id"]))
        self.assertEqual((z["r_px"], z["r_d"], z["per"]), (12.3457, 20261224, Y[-1]))


class Birlestirme(unittest.TestCase):
    """Kaynağın artık vermediği eski yıllar yenilere eklenir."""
    ESKI = {"ccy": "USD", "A": {"n": {"20211231": 10.0, "20221231": 10.0}, "eps": {"20211231": 5.0, "20221231": 6.0}, "rev": {"20211231": 100.0, "20221231": 120.0}}, "Q": {}, "T": {}}

    def yeni(self, n):
        return {"ccy": "USD", "A": {"n": {20221231: n, 20231231: n}, "eps": {20221231: 60.0 / n, 20231231: 70.0 / n}, "rev": {20221231: 121.0, 20231231: 150.0}}, "Q": {}, "T": {}}

    def test_bolunme_tablodan_anlasilir(self):
        """Bölünme listesi yalnız ekranı açılmış hissede bilinir; kaynak 2022'nin pay sayısını onla çarpmışsa 2021'inki de çarpılır."""
        v = wfin.merge(self.ESKI, self.yeni(100.0))["A"]
        self.assertEqual((v["n"], v["eps"][20211231], v["rev"]), ({20211231: 100, 20221231: 100, 20231231: 100}, 0.5, {20211231: 100, 20221231: 121, 20231231: 150}))
        self.assertEqual(wfin.merge(self.ESKI, self.yeni(10.4))["A"]["n"][20211231], 10)                # geri alım ya da küçük düzeltme bölünme değildir

    def test_ortak_donem_yoksa(self):
        y = {"ccy": "USD", "A": {"n": {20241231: 100.0}}, "Q": {}, "T": {}}
        self.assertEqual(wfin.merge(self.ESKI, y, 10.0)["A"]["n"][20211231], 100)                       # bilinen bölünme kullanılır
        self.assertEqual(wfin.merge(self.ESKI, {"ccy": "EUR", "A": {}, "Q": {}, "T": {}})["A"], {})     # rapor parası değişmiş


class Kur(Dunya):
    def test_yonler(self):
        for k, v in (("USDTRY", 40.0), ("EURUSD", 1.25), ("USDJPY", 160.0), ("GBPUSD", 1.5)):
            kot(inst.need("FX:" + k), v, v)
        for a, b, v in (("USD", "USD", 1), ("USD", "TRY", 40), ("TRY", "USD", 1 / 40), ("EUR", "USD", 1.25), ("USD", "EUR", 0.8), ("JPY", "USD", 1 / 160), ("EUR", "GBP", 1.25 / 1.5), ("EUR", "JPY", 200), ("JPY", "GBP", 1 / 240)):
            self.assertAlmostEqual(wfin.fx(a, b), v, 9, (a, b))
        for a, b in (("XYZ", "USD"), ("USD", "XYZ"), ("", "USD"), ("USD", "")):
            self.assertIsNone(wfin.fx(a, b), (a, b))

    def test_dizinde_olmayan_parite(self):
        """Kur enstrümanı daha eklenmemişse değer bilinmez; komut satırının dizini bu yüzden kurulamaz hale gelmemeli."""
        with mock.patch.object(wfin.bars, "rate", lambda a, b: ("YOKUSD", 1)):
            self.assertIsNone(wfin.fx("YOK", "USD"))

    def test_kotasyonsuz_kur(self):
        self.assertIsNone(wfin.fx("GBP", "USD"))


if __name__ == "__main__":
    unittest.main()

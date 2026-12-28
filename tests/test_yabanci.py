"""ABD ve dünya hisselerinin şirket ekranları: DES FA RV DVD ERN SKOR HP COMP DCF ve dayandıkları hesaplar. Küçük elle yazılmış tablolar; bütün beklenen sayılar elle bulunmuştur."""
import math
import unittest
from unittest import mock

from bt import fn
from bt.core import cache
from bt.core.db import mdb
from bt.model import bars, borsa, deger, etf, inst, wfin, yurtdisi
from bt.sources import cnbc
from tests.sahte import Dunya, gerek, gunler, hisse, kot, seri

fn.load_all()
from bt.fn import _yabanci as yb        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)

M = 1e6
YIL = (20221231, 20231231, 20241231, 20251231)
CEY = (20250930, 20251231, 20260331, 20260630, 20260930)
KOD = ("DES", "FA", "RV", "DVD", "ERN", "SKOR", "HP", "COMP", "DCF")


def ham(para="USD", yil=YIL, cey=CEY, **kw):
    """yahoo.statements biçimi. A_ yıllık, Q_ çeyreklik, T_ son 12 ay; değerler son dönemlere hizalanır, None yazılmaz."""
    on = {"A": ("annual", yil), "Q": ("quarterly", cey), "T": ("trailing", cey[-1:])}
    out = {}
    for k, v in kw.items():
        p, ad = k.split("_")
        pre, ds = on[p]
        v = v if isinstance(v, tuple) else (v,)
        out[pre + ad] = [(d, x if ad == "NetIncomeRatio" else x * M, para) for d, x in zip(ds[-len(v):], v) if x is not None]
    return out


def fin(*a, **kw):
    return wfin.Fin(wfin.parse(ham(*a, **kw)))


# Satışı 800'den 1100'e çıkan sanayi şirketi (milyon): marjlar sabit, FAVÖK marjı %15, net marj %7
SANAYI = dict(A_CostOfRevenue=(480, 540, 600, 660), A_GrossProfit=(320, 360, 400, 440), A_OperatingIncome=(80, 90, 100, 110), A_EBIT=(80, 90, 100, 110), A_ReconciledDepreciation=(40, 45, 50, 55), A_NormalizedEBITDA=(120, 135, 150, 165),
              A_PretaxIncome=(75, 84, 93, 102), A_TaxProvision=(18.75, 21, 23.25, 25.5), A_NetIncomeCommonStockholders=(56, 63, 70, 77), A_OperatingCashFlow=(100, 110, 120, 130), A_CapitalExpenditure=(-40, -45, -50, -55), A_CashDividendsPaid=(-20, -22, -24, -26),
              A_TotalAssets=(1000, 1050, 1100, 1200), A_CurrentAssets=(400, 420, 440, 480), A_CurrentLiabilities=(250, 250, 250, 250), A_TotalLiabilitiesNetMinorityInterest=(500, 510, 520, 580), A_RetainedEarnings=(200, 240, 280, 330), A_LongTermDebt=(220, 215, 210, 200),
              A_StockholdersEquity=(500, 540, 580, 620), A_OrdinarySharesNumber=(100, 100, 100, 100), A_TotalDebt=(230, 230, 230, 230), A_CashCashEquivalentsAndShortTermInvestments=(100, 105, 110, 120),
              Q_CostOfRevenue=(162, 174, 168, 171, 177), Q_GrossProfit=(108, 116, 112, 114, 118), Q_OperatingIncome=(27, 29, 28, 28.5, 29.5), Q_EBIT=(27, 29, 28, 28.5, 29.5), Q_ReconciledDepreciation=(13.5, 14.5, 14, 14.25, 14.75), Q_NormalizedEBITDA=(40.5, 43.5, 42, 42.75, 44.25),
              Q_PretaxIncome=(25, 27, 26, 26.5, 27.5), Q_TaxProvision=(6.25, 6.75, 6.5, 6.6, 6.9), Q_NetIncomeCommonStockholders=(18.9, 20.3, 19.6, 19.95, 20.65), Q_OperatingCashFlow=(30, 35, 30, 32, 33), Q_CapitalExpenditure=(-13, -14, -14, -14, -15),
              Q_TotalAssets=(1180, 1200, 1210, 1220, 1230), Q_StockholdersEquity=(605, 620, 630, 640, 650), Q_OrdinarySharesNumber=(100, 100, 100, 100, 100), Q_TotalDebt=(230, 230, 225, 222, 220), Q_CashCashEquivalentsAndShortTermInvestments=(110, 120, 118, 119, 120),
              Q_AccountsReceivable=(100, 105, 108, 109, 110), Q_Inventory=(85, 86, 88, 89, 90), Q_AccountsPayable=(80, 84, 86, 88, 90), Q_NetPPE=(390, 400, 405, 408, 410), Q_CurrentAssets=(470, 480, 485, 488, 490), Q_CurrentLiabilities=(250, 250, 250, 250, 250))
BANKA = dict(A_NetInterestIncome=(60, 65, 70, 75), A_NonInterestIncome=(40, 40, 45, 50), A_NetIncomeCommonStockholders=(30, 32, 35, 40), A_TotalDeposits=(800, 850, 900, 950), A_NetLoan=(600, 640, 680, 700), A_TotalAssets=(1000, 1060, 1120, 1200), A_StockholdersEquity=(100, 105, 112, 120),
             A_CreditLossesProvision=(5, 5, 6, 6), A_CashDividendsPaid=(-9, -10, -11, -12), A_OrdinarySharesNumber=(10, 10, 10, 10), Q_NetInterestIncome=(19, 19, 19, 20, 20), Q_NonInterestIncome=(12, 13, 13, 13, 13), Q_NetIncomeCommonStockholders=(10, 10, 10, 11, 11),
             Q_StockholdersEquity=(117, 120, 122, 125, 128), Q_TotalAssets=(1180, 1200, 1210, 1220, 1230), Q_TotalDeposits=(930, 950, 955, 960, 970), Q_NetLoan=(690, 700, 705, 710, 720))


class Tablo(unittest.TestCase):
    """Kaynağın tutarsız ya da eksik verdiği ara dönemler"""

    def test_ay_geri(self):
        self.assertEqual([wfin.back(20260930, m) for m in (3, 6, 12)], [20260630, 20260331, 20250930])
        self.assertEqual((wfin.back(20240531, 3), wfin.back(20250531, 3), wfin.back(20260131, 1)), (20240229, 20250228, 20251231))

    def test_satis_maliyet_arti_brut_kar(self):
        """Kaynağın “faaliyet geliri” kimi şirkette satışın yalnız bir bölümüdür (Delta'da bilet, 50); satış, maliyet + brüt kârdır."""
        self.assertEqual(fin(A_OperatingRevenue=50, A_CostOfRevenue=60, A_GrossProfit=40).A["rev"], {20251231: 100 * M})
        self.assertEqual(fin(A_OperatingRevenue=50, A_CostOfRevenue=60).A["rev"], {20251231: 50 * M})

    def test_ara_donem_amortismani(self):
        """Amortismanını yılda bir açıklayan şirkette çeyreğin FAVÖK'ü faaliyet kârına eşit gelir: yıllık amortismanın dörtte biri eklenir ve bu bildirilir."""
        f = fin(A_ReconciledDepreciation=40, A_NormalizedEBITDA=140, A_OperatingIncome=100, Q_OperatingIncome=25, Q_NormalizedEBITDA=25, T_OperatingIncome=100, T_NormalizedEBITDA=100)
        self.assertEqual((f.Q["ebitda"][20260930], f.T["ebitda"][20260930], f.est), (35 * M, 140 * M, True))
        f = fin(A_ReconciledDepreciation=40, Q_NormalizedEBITDA=25)                    # faaliyet kârı da yok: tahmin edilemez
        self.assertEqual((f.Q["ebitda"], f.est), ({}, False))

    def test_tutmayan_ceyrek(self):
        """SAP 2025/12: kaynağın FAVÖK'ü kendi faaliyet kârı + amortismanıyla (30 + 5) tutmuyor; toplam yazılır, kaynağın sayısı saklanır."""
        f = fin(Q_OperatingRevenue=100, Q_EBIT=30, Q_ReconciledDepreciation=5, Q_NormalizedEBITDA=60)
        self.assertEqual((f.Q["ebitda"][20260930], f.odd), (35 * M, {20260930: 60 * M}))
        f = fin(Q_OperatingRevenue=100, Q_EBIT=30, Q_ReconciledDepreciation=5, Q_NormalizedEBITDA=38)      # fark satışın %4'ünden az: bir defalık kalem, dokunulmaz
        self.assertEqual((f.Q["ebitda"][20260930], f.odd), (38 * M, {}))

    def test_alti_aylik_toplam(self):
        """Eylülü atlayan kaynağın aralık “çeyreği” altı aylıktır: 210, komşuları 100 ve 105. 117 ise gerçek bir çeyrektir."""
        c = (20250630, 20251231, 20260331)
        f = fin(cey=c, Q_OperatingRevenue=(100, 210, 105), Q_NetIncomeCommonStockholders=(10, 22, 11), Q_TotalAssets=(900, 910, 920))
        self.assertEqual((f.Q["rev"], f.H["rev"], f.H["net"]), ({20250630: 100 * M, 20260331: 105 * M}, {20251231: 210 * M}, {20251231: 22 * M}))
        self.assertEqual(f.Q["assets"][20251231], 910 * M)                              # bilanço kalemi yerinde kalır
        self.assertEqual(fin(cey=c, Q_OperatingRevenue=(100, 117, 105)).H, {})

    def test_donem_farklari(self):
        """Yıl 400; çeyrekler 95 (eylül), 110 (aralık): ilk dokuz ay 290, ilk yarı 195. Son 12 ay 440 ile 2026'nın iki çeyreğinden üçüncüsü bulunur."""
        f = fin(A_OperatingRevenue=(300, 350, 380, 400), Q_OperatingRevenue=(95, 110, 105, 112, None), T_OperatingRevenue=440)
        self.assertAlmostEqual(f.flow("rev", 20241231, 20250930) / M, 290)
        self.assertAlmostEqual(f.span("rev", 20250630, 6) / M, 195)
        self.assertAlmostEqual(f.quarter("rev", 20260930) / M, 440 - 110 - 105 - 112)
        self.assertAlmostEqual(f.quarter("rev", 20250930) / M, 95)                        # kaynağın kendi sayısı
        self.assertIsNone(f.quarter("rev", 20250630))                                    # ilk iki çeyrek birbirinden ayrılamaz
        self.assertIsNone(f.span("net", 20250630, 6))
        self.assertIsNone(fin(A_OperatingRevenue=100, Q_OperatingRevenue=(95, 110)).span("rev", 20250930, 9))          # yıl, tek çeyreğinden küçük: birbirini tutmuyor

    def test_eskiler_atilmaz(self):
        """Kaynak penceresi kayar; depodaki eski dönem kalır, aynı dönemde yeni sayı geçerlidir. Arada ikiye bölünen payın sayısı ve hisse başı kârı uyarlanır."""
        eski = {"ccy": "USD", "A": {"rev": {"20211231": 5, "20221231": 7}, "n": {"20211231": 10}, "eps": {"20211231": 4}}, "Q": {}, "T": {}}
        yeni = lambda c="USD": {"ccy": c, "A": {"rev": {20221231: 8, 20231231: 9}}, "Q": {}, "T": {}}
        v = wfin.merge(eski, yeni(), 2)["A"]
        self.assertEqual((v["rev"], v["n"], v["eps"]), ({20211231: 5, 20221231: 8, 20231231: 9}, {20211231: 20}, {20211231: 2}))
        self.assertEqual(wfin.merge(eski, yeni("EUR"))["A"]["rev"], {20221231: 8, 20231231: 9})            # rapor parası değişmiş

    def test_sutunlar(self):
        """Dört yıl + son 12 ay; yıl sonu ile son çeyrek aynı günse son 12 ay yazılmaz ve çeyreğin sütunu yılınkiyle karışmaz."""
        self.assertEqual([x[1] for x in yb.donemler(fin(**SANAYI))], ["2022", "2023", "2024", "2025", "Son 12 ay"])
        f = fin(yil=(20240930, 20250930, 20260930), **{k: v[-3:] if k[0] == "A" else v for k, v in SANAYI.items()})
        y, q = yb.donemler(f), yb.donemler(f, "q")
        self.assertEqual(([x[1] for x in y], q[-1][1]), (["2024/09", "2025/09", "2026/09"], "2026/09"))
        self.assertFalse({x[0] for x in y} & {x[0] for x in q})

    def test_dagitim_orani(self):
        self.assertEqual(wfin.payout(fin(A_NetIncomeCommonStockholders=(-10, 100), A_CashDividendsPaid=(-5, -30), A_TotalAssets=(1, 1)))[20251231], (30 * M, 100 * M, 30))
        self.assertIsNone(wfin.payout(fin(A_NetIncomeCommonStockholders=(-10, 100), A_CashDividendsPaid=(-5, -30), A_TotalAssets=(1, 1)))[20241231][2])          # zararda oran yok


class Temettu(unittest.TestCase):
    P = [(20250810, 0.25), (20251110, 0.25), (20260209, 0.25), (20260511, 0.25), (20260814, 0.25)]

    def test_kayan_odeme_gunu(self):
        """Bu yılki ağustos ödemesi dört gün geç: arada verim dörtte bir düşmez. Yirmi günden çok gecikirse ödeme yapılmamış sayılır."""
        self.assertEqual(wfin.dps(self.P, 20260812), (1.0, 4))
        self.assertEqual(wfin.dps(self.P, 20260814), (1.0, 4))
        self.assertEqual(wfin.dps(self.P[:4], 20260905), (0.75, 3))

    def test_haftalik_odeyen(self):
        g = [d for i, d in enumerate(gunler(20261224, 400)) if i % 5 == 4]
        self.assertIn(wfin.dps([(d, 0.1) for d in g], 20261224)[1], (52, 53))

    def test_verim(self):
        self.assertEqual(wfin.yields([20260814, 20260815], [50.0, None], self.P), [2.0, None])


class Kiyas(unittest.TestCase):
    def test_yeter_sayi(self):
        self.assertEqual([wfin.quorum(n) for n in (3, 50, 51, 504)], [5, 5, 6, 51])

    def test_yakinlik(self):
        """Değeri aynı ama marjı 50 puan farklı şirket (5 birim), değeri on katı ama marjı aynı olandan (1 birim) uzaktır."""
        p = {"a": {"mcap": 100, "ebitdam": 10}, "b": {"mcap": 100, "ebitdam": 60}, "c": {"mcap": 1000, "ebitdam": 10}, "d": {"mcap": None, "ebitdam": 10}}
        self.assertEqual((wfin.near(p, "a", 1), wfin.near(p, "a", 1, "ebitdam"), wfin.near(p, "a", 9)), (["b"], ["c"], ["c", "b"]))

    def test_supheli_piyasa_degeri(self):
        """F/S 10 ve net marj %10 ise F/K 100 çıkar; kaynağın F/K'sı 20 ise piyasa değeri beş kat şişkindir."""
        self.assertTrue(wfin.doubt({"fs": 10, "nm": 10, "fk": 20}))
        self.assertFalse(wfin.doubt({"fs": 10, "nm": 10, "fk": 90}))
        self.assertFalse(wfin.doubt({"fs": 10, "nm": None, "fk": 20}))

    def test_piotroski_sayilari(self):
        """Her sınama dayandığı iki sayıyla gelir."""
        n, T = wfin.fsteps(fin(**SANAYI))
        w = {a: (ok, t) for a, ok, t in T}
        self.assertEqual(w["Net kâr artıda"], (True, "70,0 mn → 77,0 mn"))
        self.assertEqual(w["Cari oran arttı"], (True, "1,76 → 1,92"))
        self.assertEqual((n, [(a, ok) for a, ok, _ in T]), wfin.fscore(fin(**SANAYI)))


class Deger(unittest.TestCase):
    def test_sabit_nakit(self):
        """Büyüme, vergi ve işletme sermayesi sıfır, yatırım aşınmaya eşit: yılda 10 nakit. %10 ile on yıl (yıl ortası) + sonsuz değer (100 ÷ 1,1^10)."""
        v, r = deger.cash(100, 0, 0, 10, 20, 10, 10, 50, 30, 0)
        self.assertAlmostEqual(v, 10 * math.sqrt(1.1) * (1 - 1.1 ** -10) / 0.1 + 100 / 1.1 ** 10, 9)
        self.assertEqual(([round(x["fc"], 9) for x in r[:10]], r[10]["fc"]), ([10] * 10, 100))

    def test_yollar(self):
        """Büyüme %10'dan 6. yılda inmeye başlayıp %5'e gelir; 10. yılın yatırımı aşınma + büyümenin gerektirdiği varlıktır: 10 + %5 × 60 = 13."""
        r = deger.cash(100, 10, 5, 12, 30, 10, 20, 60, 10, 25)[1]
        self.assertEqual([round(x["g"], 9) for x in r[:10]], [10] * 5 + [9, 8, 7, 6, 5])
        self.assertAlmostEqual(-r[9]["cx"] / r[9]["s"] * 100, 13)
        self.assertEqual([round(r[0][k], 9) for k in ("s", "eb", "tax", "cx", "wc", "fc")], [110, 33, -5.5, -21.23, -1, 5.27])          # vergi (33 − 11)·%25; yatırım %20'den ilk yıl %19,3'e; satış artışının %10'u

    def test_artik_kazanc(self):
        """ROE maliyete eşitse değer defterdir. İki yılda %20'den %10'a inen ROE'nin tek artısı ilk yılın %5'i: 5 ÷ 1,1."""
        self.assertAlmostEqual(deger.excess(100, 10, 10, 10, 3, 30)[0], 100)
        self.assertAlmostEqual(deger.excess(100, 20, 10, 10, 2, 30)[0], 100 + 5 / 1.1)
        self.assertAlmostEqual(deger.excess(100, 10, 10, 10, 3, 40)[1][1]["b"], 106)                # kârın %60'ı özkaynağa eklenir


@gerek("cnbc")
class Gunler(unittest.TestCase):
    """cnbc.quotes: kotasyonla birlikte gelen günler, sıradaki bilanço ve temettünün hak düşümü"""

    def oku(self, e, ccy="USD", sym="AAPL", yillik=None):
        x = {"symbol": sym, "last": "100.00", "code": 0, "currencyCode": ccy, "dividend": yillik, "EventData": e}
        with mock.patch.object(cnbc, "fetch", return_value=mock.Mock(json=lambda: {"FormattedQuoteResult": {"FormattedQuote": [x]}})) as f:
            q = cnbc.quotes([sym])[0]
        self.assertEqual(f.call_args[1]["params"]["events"], 1)
        return tuple(q[k] for k in yurtdisi.OLAY)

    def test_bilanco(self):
        bos = (None, None, None, None, None)
        self.assertEqual(self.oku({"next_earnings_date": "01/27/2027(est)", "announce_time": "A"}), (20270127, True, "A", None, None))
        self.assertEqual(self.oku({"next_earnings_date": "01/27/2027"}), (20270127, False, "", None, None))
        for e in ({"next_earnings_date": "yakında", "announce_time": "A"}, {}, None):
            self.assertEqual(self.oku(e), bos)

    def test_temettu(self):
        """Tutar yıllık temettüyle tutarlı olmalı: Shell'in yıllığı 116,04 peni, son ödemesi 0,3007 sterlin (yılda 3,9 ödeme). Hong Kong'daki HSBC'nin 0,0769'u sterlindir: 5,78 ÷ 0,0769 = 75, yazılmaz ama günü durur."""
        e = lambda a: {"div_ex_date": "11/12/2026", "div_amount": a}
        for sym, ccy, yil, a, sonuc in (("AAPL", "USD", "1.08", "0.27", 0.27), ("SHEL-GB", "GBp", "116.04", "0.3007", 0.3007), ("SHEL-GB", "GBp", "116.04", "30.07", 0.3007), ("LUMI-IL", "ILS", "310.06", "0.8142", 0.8142), ("5-HK", "HKD", "5.78", "0.0769", None),
                                        ("AGNC", "USD", "1.44", "0.12", 0.12), ("X", "USD", None, "0.5", None), ("X", "USD", "2.00", None, None)):
            d, v = self.oku(e(a), ccy, sym, yil)[3:]
            self.assertEqual(d, 20261112)
            self.assertEqual(v if v is None else round(v, 6), sonuc, sym)


class BilancoGunu(Dunya):
    def test_ekranda(self):
        """Toplu kotasyonla gelen gün hissenin kendi sayfasında da odur ve ayrıca istek yapılmaz; geçmiş gün gösterilmez. ABD dışında kaynağın verdiği tek tük gün de kullanılır ama sorulmaz."""
        r, ca, de = hisse("US", "AAA"), hisse("CA", "BBB.TO"), hisse("DE", "CCC.DE")
        for x in (r, ca):
            kot(x, 100.0, 99.0, er_d=20270127, er_est=True, er_when="B")
        kot(de, 100.0, 99.0)
        gun = lambda x: yb.siradaki(mock.Mock(r=x, sym=x["sym"], code=x["code"]))
        self.assertEqual([(q or {}).get("er_d") for q in map(gun, (r, ca, de))], [20270127, 20270127, None])
        self.assertEqual(self.cn.soru, [])
        kot(r, 100.0, 99.0, er_d=20261029)
        self.cn.koy("AAA", 100.0, ccy="USD")
        self.assertIsNone(gun(r))
        self.assertEqual(self.cn.soru, [["AAA"]])


class Birim(Dunya):
    """Yahoo Londra, Tel Aviv ve Johannesburg'da kimi günü peniyle, kimini sterlinle veriyor. Seri tek birime getirilir; gerçek fiyat hareketine dokunulmaz."""

    def test_carpanlar(self):
        k = lambda cs, px=None: [round(cs[j] * f, 6) for j, f in enumerate(yurtdisi.level(cs, 100, px))]
        self.assertEqual(k([1.2, 1.25, 0.0125, 125.0, 1.3], 1.3), [1.2, 1.25, 1.25, 1.25, 1.3])             # tek tek günler, iki yönde
        self.assertEqual(k([2.8, 2.85, 292.5, 290.0], 290.0), [280.0, 285.0, 292.5, 290.0])                 # birim bir gün değişmiş, öyle kalmış
        self.assertEqual(k([120.0, 125.0, 130.0], 1.3), [1.2, 1.25, 1.3])                                   # hepsi peniyle; birimi son fiyat söyler
        self.assertEqual(k([98.0, 0.71], 0.71), [0.98, 0.71])                                               # birim değişirken fiyat da düşmüş
        self.assertEqual(k([5.0, 0.4, 0.41], 0.41), [5.0, 0.4, 0.41])                                       # bir günde −%92 birim hatası değildir
        self.assertEqual(k([0.0125, 1.25]), [1.25, 1.25])
        self.assertEqual(k([], 1.0), [])

    def test_yillik_seri(self):
        """Hisse bütün yıl 1,00 £, son gün 1,10 £: bir yılda +%10. Araya karışan peni günleri getiriyi, oynaklığı ve 52 hafta aralığını bozmaz.
        Dolarla işlem gören Londra kâğıdında ve Paris'te birim onarılmaz: yüz katı ya da yüzde biri yazılmış günler atılır."""
        g = gunler(20261224, 270)
        by = {d: 1.1 if d == 20261224 else 100.0 if d in (20251224, 20260601) else 0.01 if d == 20261124 else 1.0 for d in g}
        for i in range(12):
            r = hisse("GB", f"DUZ{i}.L")
            kot(r, 2.0, 2.0)
            seri(r, {d: 2.0 for d in g})
        r, usd, fr = hisse("GB", "KAR.L"), hisse("GB", "USD.L", ccy="USD"), hisse("FR", "KAR.PA")
        for x in (r, usd, fr):
            kot(x, 1.1, 1.0)
            seri(x, by)
        self.assertEqual((yurtdisi.mend("GB"), yurtdisi.mend("GB"), yurtdisi.mend("FR")), (2, 0, 1))
        self.assertEqual([(len(d), set(c)) for d, c in (yurtdisi.closes(x["sym"]) for x in (r, usd, fr))], [(len(g), {1.0, 1.1}), (len(g) - 3, {1.0, 1.1}), (len(g) - 3, {1.0, 1.1})])
        seri(r, by)
        yurtdisi.compute("GB")                                                              # gecelik hesap önce seriyi düzeltir
        x = yurtdisi.snap("GB")[1]["KAR.L"]
        for a in ("y1", "m1", "w1"):
            self.assertAlmostEqual(x[a], 10, 3, a)

    def test_kapanis_yerine_varlik_degeri(self):
        """21 Aralık 2026: kaynak, Londra'daki yatırım ortaklıklarının kapanışı yerine net varlık değerini yazdı (3,67 · 5,38 · 3,62). O gün bu kâğıtlarda bilinmiyor sayılır:
        52 hafta zirvesi ve o günden ölçülen haftalık değişim bozulmaz. Gerçekten düşen, ertesi gün geri dönmeyen ve başka bir gün tek başına sıçrayan hisseye dokunulmaz."""
        g = gunler(20261224, 270)
        k = g.index(20261221)
        for i in range(12):
            r = hisse("GB", f"ORT{i}.L")
            kot(r, 1.01, 1.0)
            seri(r, {d: 1.4 + i / 10 if d == 20261221 else 1.0 if d < 20261221 else 1.01 for d in g})
        az, dusen, tek = hisse("GB", "AZ.L"), hisse("GB", "DUSEN.L"), hisse("GB", "TEK.L")
        for r in (az, dusen, tek):
            kot(r, 1.0, 1.0)
        seri(az, {d: 1.05 if d == 20261221 else 1.0 for d in g})                                   # varlık değeri fiyata yakın olan ortaklık: %5'lik sapma da aynı günün hatasıdır
        seri(dusen, {d: 2.0 if d < 20261221 else 1.0 for d in g})
        seri(tek, {d: 1.6 if d == g[100] else 1.0 for d in g})
        self.assertEqual((yurtdisi.mend("GB"), yurtdisi.mend("GB")), (13, 0))
        for r, n in ((az, 1), (dusen, 0), (tek, 0)):
            d, c = yurtdisi.closes(r["sym"])
            self.assertEqual((len(d), 20261221 in d), (len(g) - n, not n), r["sym"])
        self.assertIn(1.6, [round(x, 3) for x in yurtdisi.closes(tek["sym"])[1]])
        yurtdisi.compute("GB")
        x = yurtdisi.snap("GB")[1]["ORT5.L"]
        self.assertAlmostEqual(x["hi52"], 0, 3)
        self.assertAlmostEqual(x["w1"], 1.0, 3)
        self.assertEqual(g[k], 20261221)

    def test_gunluk_gecmis(self):
        """Kapanışı 23 £ olan hissede 0,26'lık düşük kaynağın hatasıdır: açılışla kapanışın küçüğü yazılır. Tamamı peniyle gelen gün 100'e bölünür. Gün içinde 60'tan 3'e inen sert ama 100 kat olmayan hareket durur."""
        r, fr = hisse("GB", "AAA.L"), hisse("FR", "AAA.PA")
        for x in (r, fr):
            kot(x, 23.4, 23.2)
        q = [(20261216, 22.0, 22.5, 21.9, 22.2), (20261217, 2230.0, 2280.0, 2220.0, 2270.0), (20261218, 22.49, 22.895, 0.2609, 22.815), (20261221, 23.0, 2310.0, 22.9, 23.1),
             (20261222, 23.1, 23.3, 23.0, 2320.0), (20261223, 60.0, 61.0, 3.0, 23.2), (20261224, 23.3, 23.5, 23.2, 23.4)]
        for x in (r, fr):
            bars.put(x["sym"], [(*y, 1000.0, None) for y in q], "yahoo")
            bars._mend(x)
        t = {d: tuple(round(v, 3) for v in y) for d, *y in mdb.tuples("SELECT d,o,h,l,c FROM bars WHERE inst=?", r["id"])}
        self.assertEqual(t, {20261216: (22.0, 22.5, 21.9, 22.2), 20261217: (22.3, 22.8, 22.2, 22.7), 20261218: (22.49, 22.895, 22.49, 22.815), 20261221: (23.0, 23.1, 22.9, 23.1),
                             20261222: (23.1, 23.3, 23.0, 23.2), 20261223: (60.0, 61.0, 3.0, 23.2), 20261224: (23.3, 23.5, 23.2, 23.4)})
        self.assertEqual(mdb.val("SELECT c FROM bars WHERE inst=? AND d=20261217", fr["id"]), 2270.0)

    def test_inen_gecmis_duzeltilir(self):
        """Ekran açılınca inen günlük ve haftalık geçmiş de aynı kapıdan geçer."""
        r = hisse("GB", "AAA.L")
        kot(r, 1.3, 1.25)
        g = gunler(20261224, 80)
        mum = lambda d, c: {"t": int(self.saat.t) - (len(g) - 1 - g.index(d)) * 86400, "o": c, "h": c, "l": c, "c": c, "v": 1.0}
        v = {"meta": {"off": 0}, "bars": [mum(d, 130.0 if d < g[40] else 1.3) for d in g], "div": [], "split": []}
        self.yh.g["AAA.L"] = v
        bars._load(r, "")
        self.assertEqual({round(c, 4) for c, in mdb.tuples("SELECT c FROM bars WHERE inst=? UNION ALL SELECT c FROM wbars WHERE inst=?", r["id"], r["id"])}, {1.3})


class Bolunme(Dunya):
    """Kaynağın geçmişe işlemediği bölünmeler. Her seri 200 gün; sıçrama 150. günde. Aralık (en yüksek, en düşük, gün) kaynağın bölünmeye göre düzelttiği 52 hafta aralığıdır."""
    D = list(range(1000, 1200))

    def seam(self, eski, yeni, aralik=(), **kw):
        """eski: 150 günlük, yeni: 50 günlük fiyat. Dönen: (gün sayısı, ilk kapanış, son kapanış, karar)"""
        yay = lambda x, n: [x] * n if isinstance(x, (int, float)) else x
        d, c, out = yurtdisi.seam(self.D, yay(eski, 150) + yay(yeni, 50), (*aralik, 1199) if aralik else (), **kw)
        return len(d), round(c[0], 4), round(c[-1], 4), {g - 1000: round(1 / k if 0 < k < 1 else k, 4) for g, k in out.items()}

    def test_gercek_cokus_ve_firlayis(self):
        """Eski fiyat 52 hafta aralığının içindeyse hareket gerçektir, oranı tam 10 bile olsa. Birkaç gün sürüp geri dönen fırlayış da öyle."""
        self.assertEqual(self.seam(50.0, 5.0, (52.0, 4.8)), (200, 50.0, 5.0, {}))
        self.assertEqual(self.seam(1.0, 9.0, (9.5, 0.9)), (200, 1.0, 9.0, {}))
        self.assertEqual(self.seam(1.0, [6.0, 5.0] + [1.2] * 48, (7.0, 0.9)), (200, 1.0, 1.2, {}))
        self.assertEqual(self.seam(50.0, 20.0), (200, 50.0, 20.0, {}))                                    # aralık bilinmiyor, 2,5 kat: gerçek sayılır
        self.assertEqual(self.seam([108.0] * 80 + [84.0] * 70, [32.0] * 10 + [36.0] * 40, (83.7, 31.0)), (200, 108.0, 36.0, {}))          # düşüşten önceki fiyat aralığın tepesi; daha eskisinin taşması bu düşüşle açıklanmıyor

    def test_yavas_inen_firlayis(self):
        """VGAS, 2 Aralık 2026: üç katına çıkıp günlerce inen hisse. Kaynağın aralığı o tepeyi içermese de günler silinmez; bir günde dönen fiyatın günleri silinir."""
        self.assertEqual(self.seam(1.0, [3.1, 2.85, 2.65, 1.9, 1.5, 1.45] + [1.4] * 44, (2.4, 0.6)), (200, 1.0, 1.4, {}))
        self.assertEqual(self.seam(1.0, [3.1, 2.85, 2.65, 1.9] + [1.0] * 46, (2.4, 0.6)), (196, 1.0, 1.0, {}))

    def test_bolunme_ve_birlestirme(self):
        self.assertEqual(self.seam(1490.0, 74.5, (81.9, 70.0)), (200, 74.5, 74.5, {150: 20}))              # 6949.TW, 1'e 20
        self.assertEqual(self.seam(0.5, 10.05, (11.5, 9.0)), (200, 10.0, 10.05, {150: 20}))                # 20'si bir pay: %0,5 oynamış
        self.assertEqual(self.seam([100.0] * 60 + [160.0] * 90, 53.0, (55.0, 31.0)), (200, 33.3333, 53.0, {150: 3}))
        self.assertEqual(self.seam([2.4, 1.5, 0.9] + [0.54] * 147, [11.3] + [8.0] * 49, (66.75, 7.8)), (200, 60.0, 8.0, {150: 25}))        # AOMC: gün %16 oynamış, oranı aralığın üst ucu söyler (2,4 × 25 = 60)
        self.assertEqual(self.seam(5000.0, 500.0), (200, 500.0, 500.0, {150: 10}))                         # aralık yok ama tam onda bir
        once = yurtdisi.seam(self.D, [1490.0] * 150 + [74.5] * 50, (81.9, 70.0, 1199))
        self.assertEqual(yurtdisi.seam(once[0], once[1], (81.9, 70.0, 1199)), (once[0], once[1], {}))      # ikinci kez çalışınca değişmez

    def test_kayitli_oran(self):
        """Bölünme kaydı varsa oran odur: Cosmos 13 Kasım 2026'da 20 payını birleştirdi, o gün fiyat 20 değil 12 katına çıktı. Uzak tarihli ya da ters yöndeki kayıt çöküşü bölünmeye çevirmez."""
        self.assertEqual(self.seam(0.208, 2.49, (4.6, 2.3), ev=[(1147, 0.05)])[3], {150: 20})
        self.assertEqual(self.seam(50.0, 9.0, (52.0, 8.5), ev=[(1190, 5.0)])[3], {})
        self.assertEqual(self.seam(50.0, 9.0, (52.0, 8.5), ev=[(1148, 0.2)])[3], {})
        self.assertEqual(self.seam(50.0, 10.2, ev=[(1148, 5.0)]), (200, 10.0, 10.2, {150: 5}))
        self.assertEqual(self.seam(50.0, 11.4, (12.0, 9.0), was={1150: 0.2})[3], {150: 5})                  # seri yeniden inince önceki karar

    def test_bilinmeyen_oran(self):
        """Raízen 3 Kasım 2026: 0,30 → 10,83. Oran bilinmiyor, öncesi atılır. Aralığa sığmayan ama bilinen orana da uymayan fiyat (bölünme değil büyük bir ödeme) da böyle."""
        self.assertEqual(self.seam(0.3, 10.83), (50, 10.83, 10.83, {150: 0}))
        self.assertEqual(self.seam(131.8, 4.2, (47.0, 2.2)), (50, 4.2, 4.2, {150: 0}))
        self.assertEqual(self.seam(10.0, 2.7, (3.0, 2.4)), (50, 2.7, 2.7, {150: 0}))
        self.assertEqual(self.seam(1.2, 24.9, (25.6, 0.84), bad={1150}), (50, 24.9, 24.9, {150: 0}))       # aynı gün birçok hissede: eski fiyat aralığa rastlantıyla sığıyor

    def test_uzun_inisten_sonra(self):
        """Electrolux, 19 Mayıs 2026: son fiyatlar aralığa sığıyor ama önceki 86 gün üstünde. Oran tam 2 olsa da emin olunmaz, öncesi atılır; kaydı varsa düzeltilir."""
        eski = [87.0] * 60 + [70.0] * 80 + [50.0] * 10
        self.assertEqual(self.seam(eski, 27.0, (48.6, 21.8)), (50, 27.0, 27.0, {150: 0}))
        self.assertEqual(self.seam(eski, 25.0, (48.6, 21.8)), (50, 25.0, 25.0, {150: 0}))
        self.assertEqual(self.seam(eski, 25.0, (48.6, 21.8), ev=[(1150, 2.0)]), (200, 43.5, 25.0, {150: 2}))

    def test_gidip_donen_gun(self):
        """Fiyat birkaç günlüğüne başka bir düzeye yazılmış: aralığa sığmıyorsa o günler yoktur."""
        self.assertEqual(self.seam(5.0, [0.5] * 3 + [5.1] * 47, (5.4, 4.7)), (197, 5.0, 5.1, {}))
        self.assertEqual(self.seam(5.0, [500.0] + [5.1] * 49), (199, 5.0, 5.1, {}))

    def test_getiri_ve_piyasa_degeri(self):
        """Üç hisse: 1'e 20 bölünen (6949.TW), oranı bilinmeyen birleştirme (RAIZ4.SA) ve gerçek çöküş. Bilançoların dönem sonu sıçramadan önce, pay sayısı 100 milyon."""
        g = gunler(20261224, 270)
        k = g.index(20261110)
        for i in range(12):
            r = hisse("TW", f"{1000 + i}.TW")
            kot(r, 10.0, 10.0)
            seri(r, {d: 10.0 + (n + i) % 3 / 10 for n, d in enumerate(g)})
        bol, bos, cok = (hisse("TW", c, sektor="Sağlık") for c in ("6949.TW", "7001.TW", "7002.TW"))
        tablo = '{"per":20260930,"r_px":%s,"r_d":%d,"shares":100000000,"mcap":%s,"fk":10,"pddd":2,"eps":1}'
        for r, eski, yeni, ex in ((bol, 1000.0, 50.0, {"mcap": 5e9, "y_high": 52.0, "y_low": 49.0}), (bos, 0.3, 10.8, {"dy": 540.0}), (cok, 50.0, 5.0, {"mcap": 5e8, "y_high": 51.0, "y_low": 4.9})):
            kot(r, yeni, yeni, **ex)
            seri(r, {d: eski if n < k else yeni for n, d in enumerate(g)})
            mdb.ex("INSERT OR REPLACE INTO wfin(inst,at,ratios) VALUES(?,1,?)", r["id"], tablo % (yeni, 20261224, yeni * 1e8))
        yurtdisi.compute("TW")
        sn = yurtdisi.snap("TW")[1]
        a, b, c = (sn[r["code"]] for r in (bol, bos, cok))
        self.assertEqual([round(x["y1"], 3) if x.get("y1") is not None else None for x in (a, b, c)], [0, None, -90])
        self.assertEqual([x.get("mcap") for x in (a, b, c)], [5e9, None, 5e8])
        self.assertEqual([b.get(f) for f in ("m3", "ytd", "beta", "fk", "pddd", "eps", "dy")], [None] * 7)          # kaynağın verimi de eski payın temettüsüyle
        self.assertEqual([b.get(f) for f in ("hi52", "lo52", "hi_c", "lo_c")], [None] * 4)                         # yalnız sıçramadan sonraki günlerin tepesi "52 hafta" diye yazılmaz
        self.assertAlmostEqual(a["hi52"], (50 / 52 - 1) * 100, 6)
        self.assertAlmostEqual(b["w1"], 0, 6)
        self.assertEqual({i: [(d, round(1 / v) if v else 0) for d, v in q] for i, q in yurtdisi.breaks("TW").items()}, {bol["id"]: [(20261110, 20)], bos["id"]: [(20261110, 0)]})
        self.assertIsNone(wfin.own(bos).get("y1"))
        mdb.ex("UPDATE wfin SET ratios=? WHERE inst=?", (tablo % (10.8, 20261224, 1.08e9)).replace("20260930", "20261130"), bos["id"])          # sıçramadan sonraki bilanço geldi: pay sayısı yeni
        yurtdisi.touch("TW")
        self.assertEqual(yurtdisi.snap("TW")[1]["7001.TW"]["mcap"], 1.08e9)

    def test_kendi_gecmisi(self):
        """Hissenin kendi günlük ve haftalık mumları da listedeki kararla düzelir; kaynak bölünmeyi sonradan işlemişse dokunulmaz."""
        r = hisse("TW", "6949.TW")
        kot(r, 50.0, 50.0)
        cache.write("wbol:TW", {str(r["id"]): [[20261110, 0.05]]})
        mdb.many("INSERT INTO wbars(inst,d,o,h,l,c,v,src) VALUES(?,?,?,?,?,?,?,1)", [(r["id"], 20261102, 990.0, 1010.0, 980.0, 1000.0, 10.0), (r["id"], 20261109, 1000.0, 1020.0, 49.0, 50.0, 100.0)])
        bars.put(r["sym"], [(20261106, 990.0, 1010.0, 980.0, 1000.0, 10.0, None), (20261109, 1000.0, 1020.0, 1000.0, 1000.0, 10.0, None), (20261110, 50.0, 52.0, 49.0, 50.0, 200.0, None)], "yahoo")
        for _ in range(2):
            bars._mend(r)
            self.assertEqual(mdb.tuples("SELECT d,round(o,3),round(h,3),round(l,3),round(c,3),round(v) FROM bars WHERE inst=? ORDER BY d", r["id"]),
                             [(20261106, 49.5, 50.5, 49.0, 50.0, 200), (20261109, 50.0, 51.0, 50.0, 50.0, 200), (20261110, 50.0, 52.0, 49.0, 50.0, 200)])
            self.assertEqual(mdb.tuples("SELECT d,round(o,3),round(h,3),round(l,3),round(c,3) FROM wbars WHERE inst=? ORDER BY d", r["id"]), [(20261102, 49.5, 50.5, 49.0, 50.0), (20261109, 50.0, 50.0, 49.0, 50.0)])


class Ekran(Dunya):
    """Ekranlar uçtan uca: boş depoda birkaç uydurma şirket. Saat 24 Aralık 2026, New York kapanmış."""

    def setUp(self):
        super().setUp()
        self.g = gunler(20261224, 300)
        for s, p in (("FX:EURUSD", 1.25), ("FX:GBPUSD", 1.6), ("FX:USDTRY", 50.0), ("FX:EURTRY", 62.5), ("FX:GBPTRY", 80.0), ("FX:USDNOK", 10.0), ("RT:US10Y", 5.0), ("RT:DE10Y", 3.0), ("W:SPX", 6000.0), ("W:AEX", 900.0), ("W:UKX", 9000.0), ("IDX:XU100", 11000.0), ("CMD:GRAMALTIN", 7000.0)):
            r = inst.get(s)
            if r:
                kot(r, p, p)
                bars.put(s, [(d, None, None, None, p, None, None) for d in self.g], "cnbc")
        mdb.ex("DELETE FROM wca")

    def tearDown(self):
        mdb.ex("DELETE FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind IN ('IDX','CMD'))")
        mdb.ex("DELETE FROM quotes")

    def sirket(self, m, code, px, tablo=None, para="USD", ind="Hava yolu", cap=None, sz=5, extra=None, fiyat=None, **kw):
        """Dizin satırı, kotasyon, 300 günlük fiyat ve verilmişse mali tablo."""
        r = hisse(m, code, ind=ind, sz=sz, **kw)
        kot(r, px, px, **dict({"mcap": cap} if cap else {}, **(extra or {})))
        c = fiyat or [px] * len(self.g)
        bars.put(r["sym"], [(d, x, x, x, x, 1000.0, None) for d, x in zip(self.g, c)], "yahoo")
        if tablo:
            self.yh.m[yurtdisi.symbols(borsa.of(r), code)[1]] = ham(para, **tablo)
            wfin.fetch(r)
        yurtdisi.touch(borsa.of(r).id)
        return r

    def ac(self, kod, s, hata=False, **p):
        x = fn.run(kod, dict({"s": s}, **p))
        if not hata:
            self.assertIsNone(x.get("error"), f"{kod} {s} {p}: {x.get('error')}")
        return x

    def blok(self, x, *t):
        """İç içe satırlardan verilen türdeki bloklar, sırayla."""
        out = []
        def gez(b):
            if isinstance(b, list):
                for y in b:
                    gez(y)
            elif b:
                if b["t"] in t:
                    out.append(b)
                gez(b.get("blocks") or [])
        gez(x["blocks"])
        return out

    def kutu(self, x, ad):
        return next(q for b in self.blok(x, "tiles") for q in b["items"] if q["k"] == ad or q["k"].startswith(ad + ", "))          # "Fiyat, $": birim adın yanında

    def tablo(self, x, bas):
        return next(b for b in self.blok(x, "table") if b["title"].startswith(bas))

    def test_dokuz_ekran(self):
        """Tablolu şirket, mali yılı son çeyrekle aynı gün biten şirket, banka, tablosuz şirket ve fon: hiçbir ekran beklenmeyen hata vermez, hiçbir denetim panelin kendi parametrelerini (s, a) ezmez."""
        ss = [self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M), self.sirket("US", "BNK", 60.0, BANKA, ind="Banka", cap=600 * M), self.sirket("US", "YOK", 3.0), self.sirket("US", "FNN", 500.0, grp="ETF", ind=None), self.sirket("NL", "TST.AS", 8.0, SANAYI, "EUR")]
        ss.append(self.sirket("US", "EYL", 10.0, dict({k: v[-3:] if k[0] == "A" else v for k, v in SANAYI.items()}, yil=(20240930, 20250930, 20260930)), cap=1000 * M))
        for r in ss:
            for k in KOD:
                x = self.ac(k, r["sym"], hata=True)
                self.assertIn((x.get("error") or {}).get("kind"), (None, "bos", "kaynak"), (r["sym"], k, x.get("error")))
                self.assertFalse({q["id"] for q in x["controls"]} & {"s", "a"}, k)
        t = self.tablo(self.ac("DES", "US:EYL"), "Mali özet")
        self.assertEqual([q["label"] for q in t["cols"]][1:5], ["2024/09", "2025/09", "2026/09", "2026/09 çeyreği"])

    def test_tablosuz_neden_yazar(self):
        self.sirket("US", "YOK", 3.0)
        for k in ("FA", "ERN", "DCF"):
            e = self.ac(k, "US:YOK", hata=True)["error"]
            self.assertEqual((e["kind"], e["msg"]), ("bos", "YOK için kaynakta mali tablo yok"), k)
        self.assertTrue(any("mali tablo yok" in w for w in self.ac("DES", "US:YOK")["warn"]))

    def test_kendi_gecmisinden_getiri(self):
        """Borsanın toplu fiyat geçmişi inmemişken dönem getirisi hissenin kendi geçmişinden bulunur: bir yılda 10'dan 11'e, son hafta 11'de. Eskiyen geçmiş kullanılmaz."""
        r = self.sirket("GB", "BBB.L", 11.0, fiyat=[10.0] * 290 + [11.0] * 10)
        x = wfin.own(r)
        self.assertAlmostEqual(x["y1"], 10)
        self.assertAlmostEqual(x["w1"], 0)
        self.assertAlmostEqual(x["sma50"], (11 / 10.2 - 1) * 100)
        self.assertAlmostEqual(wfin.recent(r, 12.0)["y1"], 20)                             # seans içinde güncel fiyatla
        mdb.ex("DELETE FROM bars WHERE inst=? AND d>20261125", r["id"])
        self.assertEqual(wfin.recent(r, 11.0), {})

    def test_sira(self):
        """Ülkesinde piyasa değeri bilinen şirket azsa ülke sırası yazılmaz: beş şirketten biri. Hepsi bilinince ikinci."""
        self.sirket("US", "TST", 10.0, cap=9000 * M)
        for i in range(4):
            self.sirket("US", f"HV{i}", 10.0)
        t = lambda: next(b for b in self.blok(self.ac("DES", "US:TST"), "kv") if b["title"] == "Piyasa değerine göre yeri")
        self.assertIn("ABD sırası yazılmadı", t()["note"])
        self.assertNotIn("Bütün şirketler, ABD", str(t()["items"]))
        for i in range(4):
            self.sirket("US", f"HV{i}", 10.0, cap=(10000 if i == 0 else 3000) * M)
        self.assertEqual({q["k"]: q["v"] for q in t()["items"]}["Bütün şirketler, ABD"], "2. / 5")

    def test_fonda_sirket_alani_yok(self):
        """New York'taki ve Avrupa'daki fonda şirket ekranları nedenini söyler; DES fonun kendi sayfasıdır, F/K ya da bilanço göstermez."""
        self.sirket("US", "FNN", 500.0, grp="ETF", ind=None, extra={"mcap": 9e11, "dy": 1.1})
        self.sirket("DE", "FNN.DE", 100.0, grp=etf.GRP, ind=None)
        for s in ("US:FNN", "INT:FNN.DE"):
            x = self.ac("DES", s)
            self.assertFalse({q["k"] for b in self.blok(x, "tiles", "kv") for q in b["items"]} & {"F/K", "PD/DD", "ROE", "Net marj", "Borç/özkaynak"}, s)
            for k in ("FA", "RV", "ERN", "SKOR", "DCF"):
                self.assertIn("borsa yatırım fonudur", self.ac(k, s, hata=True)["error"]["msg"], (s, k))
            for k in ("HP", "COMP", "DVD"):
                self.ac(k, s)

    def test_gelir_tablosu(self):
        """2025 satışı 1000'den 1100'e: +%10. FAVÖK marjı 165 ÷ 1100."""
        self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M)
        x = self.ac("FA", "US:TST", t="gelir")
        r = {q["n"] if isinstance(q["n"], str) else q["n"]["v"]: q for q in self.tablo(x, "Gelir")["rows"]}
        self.assertAlmostEqual(r["Satış gelirleri"]["20251231"], 1100 * M)
        self.assertAlmostEqual(r["Bir yıl öncesine göre"]["20251231"], 10)
        self.assertAlmostEqual(r["Brüt marj"]["ttm"], 40)
        self.assertAlmostEqual(r["Satış gelirleri"]["ttm"], (290 + 280 + 285 + 295) * M)
        self.assertIn("ABD doları", x["sub"])

    def test_bankada_favok_yok(self):
        """Boş kalem nedeniyle birlikte gösterilir."""
        self.sirket("US", "BNK", 60.0, BANKA, ind="Banka", cap=600 * M)
        rs = self.tablo(self.ac("FA", "US:BNK", t="gelir"), "Gelir")["rows"]
        q = next(r for r in rs if isinstance(r["n"], dict) and "FAVÖK" in str(r["n"]["v"]))
        self.assertIsNone(q["20251231"]["v"])
        self.assertIn("banka", (q["20251231"]["n"] + q["n"]["n"]).lower())

    def test_rapor_parasi(self):
        """Dolarla raporlayan, sterlinle işlem gören şirket: söylenir ve oranlar kurla hesaplanır. 5 £ × 100 mn = 500 mn £ = 800 mn $; son 12 ay kârı 80,5 mn $: F/K 9,94."""
        self.sirket("GB", "SHL.L", 5.0, SANAYI)
        x = self.ac("FA", "INT:SHL.L")
        self.assertIn("ABD doları ile raporluyor", str(x["blocks"]))
        self.assertIn(", $. Altta nominal değişim", str(x["blocks"]))                      # telefonda başlık gizlenir; tutarların parası kutuların altında da yazar
        self.assertAlmostEqual(wfin.own(inst.get("INT:SHL.L"))["fk"], 800 / 80.5, 4)

    def test_asil_hisse(self):
        """New York'taki kopya yurdundaki hisseye, o da kopyaya bağlanır."""
        self.sirket("NL", "TST.AS", 8.0, SANAYI, "EUR")
        self.sirket("US", "TSTY", 10.0, cap=1000 * M, dup=1, home="INT:TST.AS", ctry="Netherlands")
        self.assertEqual(wfin.home(inst.get("US:TSTY"))["sym"], "INT:TST.AS")
        self.assertIn("INT:TST.AS", str(self.ac("DES", "US:TSTY")["blocks"]))
        self.assertIn("US:TSTY", str(self.ac("DES", "INT:TST.AS")["blocks"]))
        self.assertIsNone(wfin.home(inst.get("INT:TST.AS")))

    def test_ceyrek_sonuclari(self):
        """2026/09 satışı 295, bir yıl önce 270, bir önceki çeyrek 285. Kaynağın vermediği 2025/06 uydurulmaz: ona dayanan hücre boştur ve nedeni yazar. İlk dokuz ay 860; geçen yılınki 1100 − 290 = 810."""
        self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M)
        x = self.ac("ERN", "US:TST")
        q = {y["d"]: y for y in self.tablo(x, "Çeyrekler")["rows"]}
        self.assertEqual(list(q), ["2026/09", "2026/06", "2026/03", "2025/12", "2025/09"])
        self.assertAlmostEqual(q["2026/09"]["g_rev"], (295 / 270 - 1) * 100)
        self.assertAlmostEqual(q["2026/09"]["q"], (295 / 285 - 1) * 100)
        self.assertEqual((q["2026/06"]["g_rev"]["v"], q["2026/06"]["g_rev"]["n"]), (None, "Geçen yılın aynı dönemi kaynaktaki sayılardan bulunamıyor"))
        self.assertEqual((q["2025/09"]["q"]["v"], q["2025/09"]["q"]["n"]), (None, "Önceki çeyrek kaynaktaki sayılardan bulunamıyor"))
        y = {z["n"]: z for z in self.tablo(x, "Geçen yılın aynı dönemine göre")["rows"]}
        self.assertAlmostEqual(y["Mali yılın ilk 9 ayı"]["g_rev"], (860 / 810 - 1) * 100)
        self.assertAlmostEqual(y["Mali yıl"]["g_net"], 10)
        self.assertNotIn("Sıradaki bilanço", [z["k"] for z in self.blok(x, "tiles")[0]["items"]])                     # sahte kaynak tarih vermiyor: kutu yok
        mdb.ex("UPDATE quotes SET extra=json_set(extra,'$.er_d',20270127,'$.er_est',json('true'),'$.er_when','A') WHERE sym='US:TST'")
        z = self.kutu(self.ac("ERN", "US:TST"), "Sıradaki bilanço")
        self.assertEqual((z["v"], z["s"]), (20270127, "tahmini gün, kapanıştan sonra"))

    def test_temettu_ekrani(self):
        """Üç ayda bir 0,25 $, fiyat 50 $: yılda 1,00 $, verim %2. 2025'te ödenen 26 mn $, kâr 77 mn $."""
        r = self.sirket("US", "TST", 50.0, SANAYI, cap=5000 * M)
        for y, v in ((2023, 0.2), (2024, 0.22), (2025, 0.25), (2026, 0.25)):
            for m in (2, 5, 8, 11):
                mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,'T',?)", r["id"], y * 10000 + m * 100 + 10, v)
        x = self.ac("DVD", "US:TST")
        self.assertAlmostEqual(self.kutu(x, "Verim")["v"], 2)
        self.assertAlmostEqual(self.kutu(x, "Dağıtım oranı")["v"], 26 / 77 * 100)
        self.assertEqual(self.kutu(x, "Üst üste ödediği yıl")["v"], 4)
        q = {y["y"]: y for y in self.tablo(x, "Yıl yıl")["rows"]}
        self.assertAlmostEqual(q["2025"]["g"], (1 / 0.88 - 1) * 100)
        self.assertIsNone(q["2023"]["g"])                                                # ilk yıl
        self.assertAlmostEqual(wfin.own(inst.get("US:TST"))["dy"], 2)                     # DES ve SKOR aynı verimi gösterir

    def test_yarim_kalan_temettu(self):
        """Kaynağın listesi 2025 martında kalmış: sonraki yıllar “ödemedi” diye gösterilmez, yarım yıl öncekiyle kıyaslanmaz."""
        r = self.sirket("US", "TST", 50.0, SANAYI, cap=5000 * M, extra={"dy": 2.5})
        for d in (20230310, 20230910, 20240310, 20240910, 20250310):
            mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,'T',0.5)", r["id"], d)
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,20200310,'B',1.1)", r["id"])
        x = self.ac("DVD", "US:TST")
        q = self.kutu(x, "Üst üste ödediği yıl")
        self.assertEqual((q["v"], q["s"], self.kutu(x, "Verim")["v"]), (3, "2023-2025 arasında 3 yıl ödedi", None))
        self.assertEqual(self.blok(x, "bars")[0]["cats"], ["2023", "2024", "2025"])
        self.assertEqual({y["y"]: y["g"] for y in self.tablo(x, "Yıl yıl")["rows"]}, {"2025": None, "2024": 0, "2023": None})
        self.assertEqual(self.tablo(x, "Bölünmeler")["rows"][0]["t"], "1 pay 1,1 pay oldu")
        self.assertEqual([yb._bol(v) for v in (10, 0.2, 1.05, 2 / 3)], ["1 pay 10 pay oldu", "5 pay 1 pay oldu", "1 pay 1,05 pay oldu", "1,5 pay 1 pay oldu"])

    def test_karne(self):
        """Son 12 ay kârı dışında aynı altı şirket. Birincinin yüzdeliği (5 + ½) ÷ 6 = 91,7, eşit ölçüde 50, kâr kalitesinde (işletme nakdi ÷ kâr) sonuncu: 8,3.
        Değer = (91,7 + 3 × 50) ÷ 4; Kalite = (ROE 91,7 + ROIC 50 + marj 50 + 8,3 + ROA 91,7) ÷ 5."""
        for i in range(6):
            t = dict(SANAYI, Q_NetIncomeCommonStockholders=tuple(x * (1 + i / 10) for x in SANAYI["Q_NetIncomeCommonStockholders"]))
            self.sirket("US", f"HV{i}", 10.0, t, cap=1000 * M)
        x = self.ac("SKOR", "US:HV5")
        b, i = 550 / 6, 50 / 6
        for ad, v in (("Değer", (b + 150) / 4), ("Kalite", (b + 50 + 50 + i + b) / 5), ("Büyüme", 50), ("Sağlamlık", 50), ("Toplam puan", ((b + 150) / 4 + (2 * b + 100 + i) / 5 + 100) / 4)):
            self.assertAlmostEqual(self.kutu(x, ad)["v"], v, 9, ad)
        self.assertEqual((self.kutu(x, "Momentum")["v"], self.kutu(x, "Toplam puan")["s"]), (None, "6 şirkette 1."))
        self.assertNotIn("parasal", str(x["blocks"]))                                      # BIST'e özgü açıklama
        self.sirket("US", "TEK", 10.0, SANAYI, ind="Madencilik", cap=1000 * M)
        self.assertIn("yalnız 1 şirket var", self.ac("SKOR", "US:TEK", hata=True)["error"]["msg"])

    def test_oranlar_yenilenir(self):
        """Hesap değişince (VER) depodaki oranlar eldeki tablodan, ağa çıkmadan yeniden bulunur."""
        r = self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M)
        mdb.ex("UPDATE wfin SET ratios='{}' WHERE inst=?", r["id"])
        with mock.patch.object(wfin, "VER", wfin.VER + 1000):
            self.assertEqual((wfin.renew(), wfin.renew()), (1, 0))
        self.assertAlmostEqual(wfin.own(inst.get("US:TST"))["nm"], 7)

    def test_yarim_kar_yeniden_iner(self):
        """Eski sürüm Brezilya şirketinin kârını yarım saklamıştı: oranı yeniden hesaplamak yetmez, tablosu sıraya girer; bir kez."""
        a, b = self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M), self.sirket("BR", "BBDC4.SA", 10.0, SANAYI, cap=1000 * M, para="BRL")
        at = lambda: [mdb.val("SELECT at FROM wfin WHERE inst=?", x["id"]) for x in (a, b)]
        for eski, son in ((4, 0), (5, self.saat.t)):
            mdb.ex("UPDATE wfin SET at=?", self.saat.t)
            cache.write("wfin:ver", eski)
            with mock.patch.object(wfin, "VER", wfin.VER + 1000):
                wfin.renew()
            self.assertEqual(at(), [self.saat.t, son])
        self.assertTrue(wfin.stale({"per": 20260930, "q_net": 1.0}, None, 0, self.saat.t))

    def test_pay_sayisi(self):
        """Piyasa değeri hazine paylarını da sayıyorsa (110) bilançodaki 100 esastır; ikisi iki kat ayrıysa kaynağın piyasa değerine dönülür."""
        r = self.sirket("US", "TST", 10.0, SANAYI, cap=1100 * M)
        f = wfin.load(r["id"])
        self.assertEqual((yb.paylar(r, f, 1100 * M, 10.0), yb.paylar(r, f, 2000 * M, 10.0)), ((100 * M, True), (200 * M, False)))
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,20261110,'B',2.0)", r["id"])            # bilançodan sonra ikiye bölündü
        self.assertEqual(yb.paylar(r, f, 1000 * M, 5.0), (200 * M, True))

    def test_kiyas_endeksi(self):
        """Hissenin borsasının endeksi; geçmişi yoksa S&P 500."""
        self.sirket("NL", "TST.AS", 8.0)
        self.assertEqual(yb.ana(inst.get("INT:TST.AS"))[0], "W:AEX")
        mdb.ex("DELETE FROM bars WHERE inst=?", inst.get("W:AEX")["id"])
        self.assertEqual(yb.ana(inst.get("INT:TST.AS"))[0], "W:SPX")

    def test_fiyat_tablosu(self):
        """Hisse 100'den 110'a, endeks 900'de sabit; arada 2 temettü. Fiyat getirisi +%10, temettü dahil 110 ÷ (100 − 2) − 1 = +%12,24: hangi fiyat seçilirse seçilsin dönem getirisi aynıdır."""
        c = [100.0] * 295 + [98.0, 98.0, 98.0, 98.0, 110.0]
        r = self.sirket("NL", "TST.AS", 110.0, fiyat=c, extra={"dy": 1.8})
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,'T',2.0)", r["id"], self.g[295])
        for adj in ("split", "all", "none"):
            x = self.ac("HP", "INT:TST.AS", adj=adj, p="6A")
            q = self.kutu(x, "Dönem getirisi")
            self.assertAlmostEqual(q["v"], (110 / 98 * 100 / 100 - 1) * 100, 4, adj)
            self.assertIn("endekse göre", str(q["s"]))
        self.assertIn("Temettü 2 €", str(self.tablo(x, "Günlük")["rows"]))
        self.assertIn("Avro", x["sub"])
        self.assertEqual([o[0] for q in x["controls"] if q["id"] == "ccy" for o in q["options"]], ["", "USD", "TRY", "ALTIN", "REEL"])

    def test_yarim_temettu_listesi(self):
        """CNBC verim bildiriyor ama kayıtlı ödeme yok: temettü dahil seçeneği kapanır ve söylenir."""
        self.sirket("NL", "TST.AS", 110.0, extra={"dy": 1.8})
        x = self.ac("HP", "INT:TST.AS")
        self.assertEqual([o[0] for q in x["controls"] if q["id"] == "adj" for o in q["options"]], ["split", "none"])
        self.assertTrue(any("temettü listesi eksik" in w for w in x["warn"]))
        self.sirket("US", "TST", 10.0)
        self.assertEqual([w for w in self.ac("COMP", "INT:TST.AS", q="INT:TST.AS, US:TST")["warn"] if "temettü" in w], ["Kaynaktaki temettü listesi eksik: TST.AS. Getirisi olduğundan düşük görünür."])

    def test_inmemis_temettu_kaydi(self):
        """Geçmişi daha inmemiş hissede suç kaynağa atılmaz."""
        r = self.sirket("US", "TST", 10.0, extra={"dy": 1.8})
        self.assertEqual(yb.eksik(r, wfin.own(r)), "Kaynaktaki temettü listesi eksik")
        mdb.ex("DELETE FROM bars WHERE inst=?", r["id"])
        self.assertEqual(yb.eksik(r, wfin.own(r)), "Temettü kaydı daha inmedi")
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,20261110,'T',0.2)", r["id"])
        self.assertEqual(yb.eksik(r, wfin.own(r)), "")
        self.assertEqual(yb.eksik(r, {"dy": None}), "")                                    # temettü ödemeyen şirket

    def test_kiyas_tek_para(self):
        """Avro hissesi sabit 10, sterlin hissesi 10'dan 11'e; kurlar sabit. Birim ne olursa olsun getiriler %0 ve %10, kıyas endeksi hissenin borsasınınki."""
        self.sirket("NL", "AAA.AS", 10.0)
        self.sirket("GB", "BBB.L", 11.0, fiyat=[10.0] * 290 + [11.0] * 10)
        x = self.ac("COMP", "INT:AAA.AS", q="INT:AAA.AS, INT:BBB.L")
        self.assertEqual(next(q["value"] for q in x["controls"] if q["id"] == "ccy"), "EUR")
        for birim in ("EUR", "USD", "TRY"):
            rs = {(q["code"]["v"] if isinstance(q["code"], dict) else q["code"]): q for q in self.tablo(self.ac("COMP", "INT:AAA.AS", q="INT:AAA.AS, INT:BBB.L", ccy=birim), "Karşılaştırma")["rows"]}
            self.assertAlmostEqual(rs["AAA.AS"]["ret"], 0, 6)
            self.assertAlmostEqual(rs["BBB.L"]["ret"], 10, 4)
            self.assertAlmostEqual(rs["BBB.L"]["x"], 10, 4)

    def test_dcf_elle(self):
        """Satış 1150, FAVÖK marjı %20, aşınma ve yatırım %5, vergi, büyüme ve işletme sermayesi 0, WACC %10: yılda 172,5 nakit. Net borç 100, 100 mn pay; risksiz faiz ve prim 0 olduğu için bugüne taşıma yok."""
        self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M)
        p = dict(rf="0", erp="0", g1="0", gt="0", mg="20", cx="5", wc="0", tx="0", w="10")
        ev = 172.5 * (math.sqrt(1.1) * (1 - 1.1 ** -10) / 0.1 + 10 / 1.1 ** 10)
        self.assertAlmostEqual(self.kutu(self.ac("DCF", "US:TST", t="model", **p), "Hesaplanan değer")["v"], (ev - 100) / 100, 6)

    def test_dcf_baslangic_degerleri(self):
        """Risksiz %5, beta 1,3 → 0,67·1,3 + 0,33 = 1,20; satış hızı (1100/800)^(1/3) − 1 = %11,2 ile %5'in ortası 8,1; sonsuz büyüme 2,5; işletme sermayesi (90 + 110 − 90) ÷ 1150; vergi %25.
        WACC: borç payı 220 ÷ 1220, özkaynak %11, borç %6,5 × 0,75."""
        self.sirket("US", "TST", 10.0, SANAYI, cap=1000 * M, extra={"beta": 1.3})
        v = {q["id"]: q["value"] for q in self.ac("DCF", "US:TST", t="model")["controls"]}
        self.assertEqual(v.pop("t"), "model")
        self.assertEqual(v, {"beta": 1.2, "erp": 5.0, "rf": 5.0, "g1": 8.1, "gt": 2.5, "mg": 15.0, "cx": 5.0, "wc": 9.6, "tx": 25, "w": round(1000 / 1220 * 11 + 220 / 1220 * 6.5 * 0.75, 1)})

    def test_dcf_baska_para(self):
        """Dolarla raporlayan Londra hissesi: dolar faizi kullanılır, değer kurla sterline çevrilir (1 £ = 1,6 $)."""
        self.sirket("GB", "SHL.L", 5.0, SANAYI)
        p = dict(rf="0", erp="0", g1="0", gt="0", mg="20", cx="5", wc="0", tx="0", w="10")
        ev = 172.5 * (math.sqrt(1.1) * (1 - 1.1 ** -10) / 0.1 + 10 / 1.1 ** 10)
        self.assertAlmostEqual(self.kutu(self.ac("DCF", "INT:SHL.L", t="model", **p), "Hesaplanan değer")["v"], (ev - 100) / 100 / 1.6, 5)
        self.assertEqual(next(q["value"] for q in self.ac("DCF", "INT:SHL.L", t="model")["controls"] if q["id"] == "rf"), 5.0)

    def test_dcf_faizi_bilinmeyen_para(self):
        """Norveç kronunun 10 yıllık faizi kaynakta yok: uydurulmaz, kutu kullanıcıya bırakılır."""
        self.sirket("NO", "KRN.OL", 100.0, SANAYI, "NOK")
        x = self.ac("DCF", "INT:KRN.OL", hata=True)
        self.assertEqual((x["error"]["kind"], next(q["value"] for q in x["controls"] if q["id"] == "rf")), ("bos", None))
        self.assertIn("Norveç kronu", x["error"]["msg"])
        self.ac("DCF", "INT:KRN.OL", rf="4")

    def test_dcf_banka(self):
        """Banka artık kazanç modeliyle: normal ve bugünkü ROE maliyete eşitse değer defterdeki özkaynaktır, 128 mn ÷ 10 mn pay."""
        self.sirket("US", "BNK", 60.0, BANKA, ind="Banka", cap=600 * M)
        x = self.ac("DCF", "US:BNK", t="model", rf="0", erp="0", roe="0", rt="0")
        self.assertAlmostEqual(self.kutu(x, "Hesaplanan değer")["v"], 12.8, 6)

    def test_dcf_sertifika(self):
        """Bir sertifika iki paya denk (20 $ ve 8 €·1,25 = 10 $): iki kâğıdın fiyata göre farkı aynıdır."""
        self.sirket("NL", "TST.AS", 8.0, SANAYI, "EUR", extra={"beta": 1.0})
        self.sirket("US", "TSTY", 20.0, SANAYI, "EUR", cap=1000 * M, dup=1, home="INT:TST.AS", extra={"beta": 0.2})
        a, b = (self.kutu(self.ac("DCF", s, t="model"), "Hesaplanan değer")["v"] for s in ("INT:TST.AS", "US:TSTY"))
        self.assertAlmostEqual(b / 20.0, a / 8.0, 6)

    def test_donem_son_fiyatin_gununden(self):
        """Pazar günü bakılıyor, son fiyat 24 Aralık perşembenin: bir yıl 24 Aralık 2025'ten sayılır. Hisse o gün 100, şimdi 110, arada 2 temettü: +%10 ve 110 ÷ 98 = +%12,24.
        Bugünden geri sayılsa 26 Aralık 2025'in 80'ine ve o günün başka kuruna düşerdi. Kaynağın on yıllık geçmişi 27 Aralık 2016'da 50 ile başlar: on yılda +%120."""
        self.saat.kur("2026-12-27 10:00")
        for i in range(4):
            self.sirket("US", f"HV{i}", 10.0 + i, SANAYI, cap=(500 + 100 * i) * M)
        r = self.sirket("NL", "TST.AS", 110.0, SANAYI, "EUR", extra={"dy": 1.8})
        g = [d for d in gunler(20261224, 2620) if d >= 20161227]
        c = [110.0 if d == 20261224 else 50.0 if d < 20170101 else 80.0 if d in (20251225, 20251226) else 100.0 for d in g]
        bars.put(r["sym"], [(d, x, x, x, x, 1000.0, None) for d, x in zip(g, c)], "yahoo")
        bars.put("FX:EURUSD", [(d, None, None, None, 1.0 if d in (20251225, 20251226) else 1.25, None, None) for d in self.g], "cnbc")
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,20260610,'T',2.0)", r["id"])
        f, t = 10.0, (110 / 98 - 1) * 100
        G = self.tablo(self.ac("DES", r["sym"]), "Getiri")["rows"]
        self.assertAlmostEqual(G[0]["y1"], f, 4)
        self.assertAlmostEqual(G[1]["y1"], t, 4)
        D = {q["n"]: q for q in self.tablo(self.ac("DVD", r["sym"]), "Temettünün getiriye")["rows"]}
        self.assertEqual(list(D), ["1 yıl", "3 yıl", "5 yıl", "10 yıl"])
        for n, a, b in (("1 yıl", f, t), ("3 yıl", f, t), ("5 yıl", f, t), ("10 yıl", 120.0, (110 / 49 - 1) * 100)):
            self.assertAlmostEqual(D[n]["p"], a, 4, n)
            self.assertAlmostEqual(D[n]["t"], b, 4, n)
        self.assertAlmostEqual(self.kutu(self.ac("HP", r["sym"], p="1Y"), "Dönem getirisi")["v"], t, 4)
        kendi = lambda x, bas: next(q for q in self.tablo(x, bas)["rows"] if "TST.AS" in str(q["code"]))
        self.assertAlmostEqual(kendi(self.ac("COMP", r["sym"], q="INT:TST.AS, US:HV0", p="1Y"), "Karşılaştırma")["ret"], t, 4)
        self.assertAlmostEqual(kendi(self.ac("RV", r["sym"]), "Benzer şirketler")["y1"], f, 4)      # dolar; iki uçta kur 1,25

    def test_dunya_benzerleri(self):
        """Aynı kolun şirketleri dünyadan gelir, tutarlar dolardır: 100 mn pay × 8 € = 1 milyar $."""
        for i in range(6):
            self.sirket("US", f"HV{i}", 10.0 + i, SANAYI, cap=(500 + 100 * i) * M)
        self.sirket("NL", "TST.AS", 8.0, SANAYI, "EUR")
        self.sirket("US", "BNK", 60.0, BANKA, ind="Banka", cap=600 * M)
        d, kol, W = wfin.kin(inst.get("INT:TST.AS"))
        self.assertEqual((kol, len(W), "US:BNK" in W), ("Hava yolu", 7, False))
        self.assertAlmostEqual(W["INT:TST.AS"]["mcap"], 1000 * M, delta=10)
        t = str(self.ac("RV", "INT:TST.AS")["blocks"])
        self.assertIn("US:HV3", t)
        self.assertNotIn("US:BNK", t)


if __name__ == "__main__":
    unittest.main()

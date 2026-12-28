import datetime as dt
import math
import random
import unittest

from bt.model import stats as st, ta


class Gosterge(unittest.TestCase):
    # StockCharts ChartSchool'un RSI çalışma tablosundaki kapanışlar
    C = [44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433, 46.0826, 45.8931, 46.0328, 45.6140, 46.2820, 46.2820, 46.0028, 46.0328, 46.4116, 46.2222, 45.6439, 46.2122, 46.2521,
         45.7137, 46.4515, 45.7835, 45.3548, 44.0288, 44.1783, 44.2181, 44.5672, 43.4205, 42.6628, 43.1314]

    def test_rsi(self):
        r = ta.rsi(self.C, 14)
        self.assertIsNone(r[13])
        for i, w in ((14, 70.53), (15, 66.32), (16, 66.55), (20, 62.93), (32, 37.77)):
            self.assertAlmostEqual(r[i], w, delta=0.03)

    def test_ortalamalar(self):
        v = [float(i) for i in range(1, 11)]
        self.assertEqual(ta.sma(v, 3)[2:5], [2.0, 3.0, 4.0])
        self.assertEqual(ta.ema(v, 3)[2:5], [2.0, 3.0, 4.0])
        self.assertAlmostEqual(ta.wma(v, 3)[2], (1 + 4 + 9) / 6)
        self.assertEqual(ta.highest([3, 1, 2, 5, 4], 3), [None, None, 3, 5, 5])
        self.assertEqual(ta.lowest([3, 1, 2, 5, 4], 3), [None, None, 1, 1, 2])

    def test_bos_gunler(self):
        v = [None, None, 1.0, 2.0, None, 4.0, 5.0, 6.0]
        self.assertEqual(ta.sma(v, 2), [None, None, None, 1.5, None, None, 4.5, 5.5])
        for f in (lambda: ta.rsi(v, 3), lambda: ta.ema(v, 3), lambda: ta.atr(v, v, v, 3), lambda: ta.supertrend(v, v, v, 3)[0], lambda: ta.psar(v, v)):
            self.assertEqual(len(f()), len(v))

    def test_bantlar(self):
        m, a, b = ta.bollinger([1.0, 2, 3, 4, 5], 5, 2)
        self.assertAlmostEqual(a[-1], 3 + 2 * math.sqrt(2))
        self.assertAlmostEqual(b[-1], 3 - 2 * math.sqrt(2))

    def test_adx_yonu(self):
        h = [float(i) + 1 for i in range(80)]
        l_ = [float(i) for i in range(80)]
        a, p, m = ta.adx(h, l_, [x + 0.5 for x in l_])
        self.assertGreater(p[-1], 60)
        self.assertEqual(m[-1], 0)
        self.assertGreater(a[-1], 99)

    def test_supertrend_yon_degistirir(self):
        c = [100.0 + i for i in range(40)] + [140.0 - 3 * i for i in range(30)]
        s, d = ta.supertrend([x + 1 for x in c], [x - 1 for x in c], c)
        self.assertEqual((d[35], d[-1]), (1, -1))
        self.assertLess(s[35], c[35])
        self.assertGreater(s[-1], c[-1])


class Opsiyon(unittest.TestCase):
    def test_hull(self):
        # Hull, Options, Futures and Other Derivatives: S=42 K=40 r=%10 v=%20 T=0.5
        self.assertAlmostEqual(st.black("C", 42, 40, 0.5, 0.2, 0.1)["px"], 4.76, delta=0.005)
        self.assertAlmostEqual(st.black("P", 42, 40, 0.5, 0.2, 0.1)["px"], 0.81, delta=0.005)

    def test_put_call(self):
        a, b = (st.black(x, 100, 95, 0.4, 0.55, 0.38, 0.02)["px"] for x in "CP")
        self.assertAlmostEqual(a - b, 100 * math.exp(-0.02 * 0.4) - 95 * math.exp(-0.38 * 0.4), places=9)

    def test_yunanlar(self):
        a = dict(cp="C", s=100.0, k=105.0, t=0.3, vol_=0.4, r=0.35, q=0.05)
        g = st.black(**a)
        n = lambda k, h: (st.black(**dict(a, **{k: a[k] + h}))["px"] - st.black(**dict(a, **{k: a[k] - h}))["px"]) / (2 * h)
        self.assertAlmostEqual(g["delta"], n("s", 1e-3), places=6)
        self.assertAlmostEqual(g["vega"], n("vol_", 1e-4) / 100, places=6)
        self.assertAlmostEqual(g["rho"], n("r", 1e-4) / 100, places=6)
        self.assertAlmostEqual(g["theta"], -n("t", 1e-4) / 365, places=6)

    def test_ima_edilen(self):
        for fut in (False, True):
            p = st.black("P", 100, 110, 0.25, 0.47, 0.37, 0.0, fut)["px"]
            self.assertAlmostEqual(st.implied("P", p, 100, 110, 0.25, 0.37, 0.0, fut), 0.47, places=6)
        self.assertIsNone(st.implied("C", 200, 100, 100, 0.5, 0.1))


class Tahvil(unittest.TestCase):
    def test_fiyat(self):
        b = st.bond(dt.date(2026, 1, 1), dt.date(2036, 1, 1), 5, 2, y=6)
        self.assertAlmostEqual(b["clean"], 92.5613, places=3)
        self.assertAlmostEqual(b["accrued"], 0)

    def test_gidis_donus(self):
        a = st.bond(dt.date(2026, 12, 25), dt.date(2035, 11, 14), 27.7, 2, y=31.5)
        b = st.bond(dt.date(2026, 12, 25), dt.date(2035, 11, 14), 27.7, 2, clean=a["clean"])
        self.assertAlmostEqual(b["ytm"], 31.5, places=7)
        up, dn = (st.bond(dt.date(2026, 12, 25), dt.date(2035, 11, 14), 27.7, 2, y=31.5 + x)["dirty"] for x in (0.01, -0.01))
        self.assertAlmostEqual(a["dv01"], (dn - up) / 2, places=6)
        self.assertAlmostEqual(a["convexity"], (up + dn - 2 * a["dirty"]) / (0.0001 ** 2) / a["dirty"], delta=0.05)

    def test_kuponsuz(self):
        b = st.bond(dt.date(2026, 1, 1), dt.date(2027, 1, 1), 0, 0, y=40)
        self.assertAlmostEqual(b["clean"], 100 / 1.4, places=9)

    def test_ay_sonu(self):
        self.assertEqual(st.add_months(dt.date(2026, 8, 31), 6), dt.date(2027, 2, 28))
        self.assertEqual(st.add_months(dt.date(2027, 8, 31), 6), dt.date(2028, 2, 29))


class Risk(unittest.TestCase):
    def test_xirr(self):
        # Excel XIRR yardım sayfasındaki örnek
        f = [(dt.date(2008, 1, 1), -10000), (dt.date(2008, 3, 1), 2750), (dt.date(2008, 10, 30), 4250), (dt.date(2009, 2, 15), 3250), (dt.date(2009, 4, 1), 2750)]
        self.assertAlmostEqual(st.xirr(f), 37.33625335, places=5)
        self.assertIsNone(st.xirr([(dt.date(2008, 1, 1), -1), (dt.date(2009, 1, 1), -1)]))

    def test_dusus(self):
        x = st.max_dd([20260101, 20260102, 20260103, 20260104, 20260105], [100, 120, 60, 90, 130])
        self.assertEqual(x, {"dd": -50.0, "peak": 20260102, "low": 20260103, "rec": 20260105})

    def test_regresyon(self):
        x = [1.0, 2, 3, 4, 5]
        o = st.ols([2.1 + 3 * v for v in x], x)
        self.assertAlmostEqual(o["b"], 3)
        self.assertAlmostEqual(o["a"], 2.1)
        self.assertAlmostEqual(o["r2"], 1)

    def test_dagilim(self):
        v = [2.0, 4, 4, 4, 5, 5, 7, 9]
        self.assertAlmostEqual(st.std(v), 2.13809, places=5)
        self.assertAlmostEqual(st.skew(v), 0.81849, places=5)
        self.assertAlmostEqual(st.kurt(v), 0.94062, places=5)
        self.assertEqual(st.quantile([1, 2, 3, 4], 0.5), 2.5)

    def test_risk_ozeti(self):
        random.seed(5)
        b, c = [100.0], [50.0]
        for _ in range(500):
            r = random.gauss(0.0005, 0.01)
            b.append(b[-1] * (1 + r))
            c.append(c[-1] * (1 + 1.5 * r))
        d = [int((dt.date(2024, 1, 1) + dt.timedelta(days=i)).strftime("%Y%m%d")) for i in range(501)]
        x = st.risk(d, c, 0, b)
        self.assertAlmostEqual(x["beta"], 1.5, places=9)
        self.assertAlmostEqual(x["corr"], 1, places=9)
        self.assertAlmostEqual(x["upcap"], 150, places=6)


class Portfoy(unittest.TestCase):
    S = [[0.04, 0.006], [0.006, 0.09]]

    def test_en_az_oynaklik(self):
        w = (0.09 - 0.006) / (0.04 + 0.09 - 0.012)
        self.assertAlmostEqual(st.optimize([0.1, 0.2], self.S, "minvar")[0], w, places=4)

    def test_sharpe(self):
        # Kapalı çözüm: S⁻¹(mu−rf), toplamı 1'e ölçeklenmiş
        mu, rf = [0.15, 0.22], 0.05
        a, b = 0.09 * 0.10 - 0.006 * 0.17, 0.04 * 0.17 - 0.006 * 0.10
        self.assertAlmostEqual(st.optimize(mu, self.S, "sharpe", rf)[0], a / (a + b), delta=0.02)

    def test_risk_esit(self):
        w = st.optimize([0, 0], self.S, "riskpar")
        rc = [w[i] * sum(self.S[i][j] * w[j] for j in range(2)) for i in range(2)]
        self.assertAlmostEqual(rc[0], rc[1], places=8)

    def test_ust_sinir(self):
        w = st.optimize([0.1, 0.5, 0.1], [[0.04, 0, 0], [0, 0.04, 0], [0, 0, 0.04]], "sharpe", 0, cap=0.4)
        self.assertLessEqual(max(w), 0.4 + 1e-6)
        self.assertAlmostEqual(sum(w), 1)

    def test_temel_bilesen(self):
        (a, v), (b, _) = st.pca([[2.0, 1.0], [1.0, 2.0]], 2)
        self.assertAlmostEqual(a, 3)
        self.assertAlmostEqual(b, 1)
        self.assertAlmostEqual(v[0], v[1], places=5)


if __name__ == "__main__":
    unittest.main()

"""Regresyon, birim kök, oynaklık, makas ve teknik sinyal hesapları: bilinen değerler ve parametresi bilinen benzetimler."""
import datetime as dt
import math
import random
import unittest

from bt import fn
from bt.core import cal, db, tr
from bt.core.errors import NoData
from bt.fn import analiz as an
from bt.model import inst, reg, stats as st, ta

db.init()


def ar1(rnd, n, phi, s=1.0):
    x = [0.0]
    for _ in range(n - 1):
        x.append(phi * x[-1] + rnd.gauss(0, s))
    return x


def yuruyus(rnd, n, s=1.0):
    return ar1(rnd, n, 1.0, s)


def gunler(n, y=2023):
    d, out = dt.date(y, 1, 2), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.year * 10000 + d.month * 100 + d.day)
        d += dt.timedelta(1)
    return out


def mumlar(rnd, n, vol=0.02):
    """Rastgele yürüyen, gün içi aralığı ve hacmi olan fiyat serisi."""
    o, h, l, c, v = [], [], [], [], []
    p = 100.0
    for _ in range(n):
        a = p * math.exp(rnd.gauss(0, vol / 3))
        b = a * math.exp(rnd.gauss(0.0003, vol))
        o.append(a)
        c.append(b)
        h.append(max(a, b) * math.exp(abs(rnd.gauss(0, vol / 3))))
        l.append(min(a, b) * math.exp(-abs(rnd.gauss(0, vol / 3))))
        v.append(1000 * math.exp(rnd.gauss(0, 0.6)) * (5 if rnd.random() < 0.02 else 1))
        p = b
    return {"d": gunler(n), "o": o, "h": h, "l": l, "c": c, "v": v, "val": [x * y for x, y in zip(v, c)]}


class Regresyon(unittest.TestCase):
    BOY = [1.47, 1.50, 1.52, 1.55, 1.57, 1.60, 1.63, 1.65, 1.68, 1.70, 1.73, 1.75, 1.78, 1.80, 1.83]
    KILO = [52.21, 53.12, 54.48, 55.84, 57.20, 58.57, 59.93, 61.29, 63.11, 64.47, 66.28, 68.10, 69.92, 72.19, 74.46]

    def test_bilinen_ornek(self):
        """Ders kitaplarındaki boy–kilo örneği: eğim 61,272 (standart hata 1,776), sabit −39,062 (2,938)."""
        m = reg.mols(self.KILO, [self.BOY], robust=False)
        for v, w, k in ((m["b"][0], 61.272, 3), (m["a"], -39.062, 3), (m["sb"][0], 1.776, 3), (m["sa"], 2.938, 3), (m["r2"], 0.98920, 4)):
            self.assertAlmostEqual(v, w, k)

    def test_tam_bag_ve_olcek(self):
        r = random.Random(1)
        a, b = [r.gauss(0, 1) for _ in range(80)], [r.gauss(0, 1e-4) for _ in range(80)]
        m = reg.mols([1 + 2 * x - 3000 * y for x, y in zip(a, b)], [a, b])
        self.assertAlmostEqual(m["a"], 1, 8)
        self.assertAlmostEqual(m["b"][0], 2, 8)
        self.assertAlmostEqual(m["b"][1], -3000, 4)
        self.assertAlmostEqual(m["r2"], 1, 10)

    def test_varyans_sismesi_ve_tekillik(self):
        r = random.Random(2)
        a = [r.gauss(0, 1) for _ in range(400)]
        b = [0.9 * x + r.gauss(0, 0.4) for x in a]
        y = [x + r.gauss(0, 1) for x in a]
        m = reg.mols(y, [a, b])
        self.assertAlmostEqual(m["vif"][0], 1 / (1 - st.corr(a, b) ** 2), 6)
        self.assertIsNone(reg.mols(y, [a, [2 * x for x in a]]))
        self.assertIsNone(reg.mols(y[:4], [a[:4], b[:4]]))

    def test_dayanikli_standart_hata(self):
        """Hata varyansı değişkenle büyüyorsa dayanıklı standart hata olağandan büyük çıkar."""
        r = random.Random(3)
        x = [r.gauss(0, 1) for _ in range(1500)]
        y = [v + r.gauss(0, 1) * abs(v) for v in x]
        self.assertGreater(reg.mols(y, [x])["sb"][0], 1.4 * reg.mols(y, [x], robust=False)["sb"][0])

    def test_gecikmeli_beta(self):
        """Piyasayı bir gün geriden izleyen hissede aynı günün betası sıfıra yakın, gecikmeli toplam 1'e yakındır."""
        r = random.Random(4)
        x = [r.gauss(0, 1) for _ in range(1200)]
        y = [0.0] + [v + r.gauss(0, 0.3) for v in x[:-1]]
        self.assertLess(abs(st.ols(y, x)["b"]), 0.1)
        b, s = reg.dimson(y, x)
        self.assertAlmostEqual(b, 1, delta=4 * s)
        self.assertLess(s, 0.05)

    def test_newey_west(self):
        """Örtüşme yoksa düz t değeriyle aynı; üst üste binen ölçümlerde düz t değeri rastlantıyı sık sık "belirgin" gösterir, bu göstermez."""
        rnd = random.Random(11)
        v = {i: rnd.gauss(0.3, 1) for i in range(60)}
        self.assertAlmostEqual(reg.nw_t(v, 0), reg.tstat(list(v.values())), 9)
        self.assertIsNone(reg.nw_t({1: 1.0, 2: 2.0}, 1))
        self.assertIsNone(reg.nw_t({i: 0.0 for i in range(9)}, 1))
        plain = nw = 0
        for _ in range(400):
            e = [rnd.gauss(0, 1) for _ in range(122)]
            q = {i: e[i] + e[i + 1] + e[i + 2] for i in range(120)}                    # üç aylık getiri her ay yeniden ölçülüyor
            plain += abs(reg.tstat(list(q.values()))) > 2
            nw += abs(reg.nw_t(q, 3)) > 2
        self.assertGreater(plain / 400, 0.18)
        self.assertLess(nw / 400, 0.13)
        a = {0: 1.0, 1: 2.0, 2: -1.0, 3: 0.5, 4: 1.5}
        self.assertNotAlmostEqual(reg.nw_t(a, 1), reg.nw_t({k * 5: x for k, x in a.items()}, 1))      # aralarında boş ay olan dönemler komşu sayılmaz
        self.assertAlmostEqual(reg.nw_t({k * 5: x for k, x in a.items()}, 1), reg.tstat(list(a.values())), 9)

    def test_kayan_pencereler(self):
        r = random.Random(5)
        x = yuruyus(r, 300, 0.02)
        y = [0.7 * v + r.gauss(0, 0.05) + 9 for v in x]
        k, e, s = reg.rolling_fit(y, x, 60)
        b, c = reg.rolling_beta(y, x, 60), reg.rolling_corr(y, x, 60)
        self.assertIsNone(k[58])
        for i in (59, 150, 299):
            u, v = y[i - 59:i + 1], x[i - 59:i + 1]
            o = st.ols(u, v)
            z = [p - o["a"] - o["b"] * q for p, q in zip(u, v)]
            self.assertAlmostEqual(k[i], o["b"], 7)
            self.assertAlmostEqual(b[i], o["b"], 7)
            self.assertAlmostEqual(e[i], z[-1], 8)
            self.assertAlmostEqual(s[i], math.sqrt(sum(w * w for w in z) / 58), 8)
            self.assertAlmostEqual(c[i], st.corr(u, v), 7)

    def test_korelasyon_araligi(self):
        lo, hi = reg.corr_ci(0.5, 100)
        self.assertAlmostEqual(lo, 0.337, 3)
        self.assertAlmostEqual(hi, 0.634, 3)


class BirimKok(unittest.TestCase):
    def test_mackinnon_kritik_degerleri(self):
        """MacKinnon (2010), sabitli model. 100 gözlemde −3,498 / −2,891 / −2,583; iki serili eşbütünleşmede büyük örneklem %5 sınırı −3,336."""
        for v, w in zip(reg.adf_crit(100), (-3.4975, -2.8909, -2.5823)):
            self.assertAlmostEqual(v, w, 3)
        for v, w in zip(reg.adf_crit(10 ** 9), (-3.4304, -2.8615, -2.5668)):
            self.assertAlmostEqual(v, w, 3)
        self.assertAlmostEqual(reg.adf_crit(10 ** 9, 2)[1], -3.3361, 3)

    def test_p_degerleri_kritik_degerlerle_tutarli(self):
        for nv in (1, 2):
            for c, p in zip(reg.adf_crit(10 ** 9, nv), (0.01, 0.05, 0.10)):
                self.assertAlmostEqual(reg.adf_p(c, nv), p, delta=0.0025)
        self.assertEqual(reg.adf_p(5), 1.0)
        self.assertEqual(reg.adf_p(-30), 0.0)

    def test_rastgele_yuruyuste_yanlis_alarm(self):
        """Birim köklü seride %5 düzeyinde ret oranı %5 dolayında kalmalı."""
        r = random.Random(6)
        n = sum(1 for _ in range(200) if reg.adf(yuruyus(r, 250), 4)["p"] < 0.05)
        self.assertTrue(3 <= n <= 20, n)

    def test_ortalamaya_donen_seri(self):
        r = random.Random(7)
        x = ar1(r, 1500, 0.9)
        self.assertLess(reg.adf(x)["p"], 0.001)
        self.assertAlmostEqual(reg.half_life(x), math.log(2) / -math.log(0.9), delta=1.8)          # kuramsal 6,58 gün
        self.assertIsNone(reg.half_life([1.01 ** i for i in range(300)]))
        self.assertIsNone(reg.adf([1.0, 2.0, 3.0]))
        self.assertIsNone(reg.adf([1.0 + i % 2 for i in range(300)], 10))          # gecikmeler birbirinin aynı: sonuç yok, çökme de yok

    def test_esbutunlesme(self):
        r = random.Random(8)
        x = yuruyus(r, 500, 0.02)
        y = [0.3 + 0.8 * v + e for v, e in zip(x, ar1(r, 500, 0.9, 0.01))]
        c = reg.coint(y, x, 5)
        self.assertLess(c["p"], 0.01)
        self.assertAlmostEqual(c["k"], 0.8, delta=0.08)
        self.assertAlmostEqual(reg.half_life(c["res"]), 6.6, delta=3)
        n = sum(1 for _ in range(100) if reg.coint(yuruyus(r, 250), yuruyus(r, 250), 3)["p"] < 0.05)
        self.assertLessEqual(n, 12)


class Oynaklik(unittest.TestCase):
    def test_kapanis_ve_aralik(self):
        c = [100.0]
        for i in range(40):
            c.append(c[-1] * math.exp(0.01 if i % 2 else -0.01))
        self.assertAlmostEqual(reg.vol_close(c, 20)[-1], 0.01 * math.sqrt(20 / 19) * math.sqrt(252) * 100, 8)
        self.assertIsNone(reg.vol_close(c, 20)[19])
        h, l = [math.exp(0.02)] * 30, [1.0] * 30
        self.assertAlmostEqual(reg.vol_parkinson(h, l, 20)[-1], 0.02 / math.sqrt(4 * math.log(2)) * math.sqrt(252) * 100, 8)

    def test_tahminler_gercek_oynakligi_bulur(self):
        """Yıllık %32 oynaklığın üçte biri (varyansça) gece boşluğu. Yang–Zhang toplamı, Parkinson ve Garman–Klass yalnız gün içini görür."""
        r = random.Random(9)
        n, m, s = 500, 400, 0.02          # sık adım: aralık tahminleri seyrek gözlemde aşağı sapar
        gece, gun = s * math.sqrt(1 / 3), s * math.sqrt(2 / 3)
        o, h, l, c, p = [], [], [], [], 0.0
        for _ in range(n):
            x = p + r.gauss(0, gece)
            a = hi = lo = x
            for _ in range(m):
                x += r.gauss(0, gun / math.sqrt(m))
                hi, lo = max(hi, x), min(lo, x)
            o.append(math.exp(a)); h.append(math.exp(hi)); l.append(math.exp(lo)); c.append(math.exp(x))
            p = x
        y = math.sqrt(252) * 100
        self.assertAlmostEqual(reg.vol_close(c, n - 1)[-1], s * y, delta=2.5)
        self.assertAlmostEqual(reg.vol_yz(o, h, l, c, n - 1)[-1], s * y, delta=2.5)
        for v in (reg.vol_parkinson(h, l, n - 1)[-1], reg.vol_gk(o, h, l, c, n - 1)[-1]):
            self.assertAlmostEqual(v, gun * y, delta=2.5)

    def test_eksik_gun_sonucu_bos_birakir(self):
        c = [100.0 + i for i in range(30)]
        c[25] = None
        self.assertIsNone(reg.vol_close(c, 10)[-1])
        self.assertIsNotNone(reg.vol_close(c, 10)[24])

    def test_garch_parametreleri_geri_bulunur(self):
        r = random.Random(10)
        w, a, b = 4e-6, 0.09, 0.89          # uzun dönem günlük oynaklık %1,41
        v, x = w / (1 - a - b), []
        for _ in range(4000):
            x.append(r.gauss(0, math.sqrt(v)))
            v = w + a * x[-1] ** 2 + b * v
        g = reg.garch(x)
        self.assertAlmostEqual(g["a"], a, delta=0.03)
        self.assertAlmostEqual(g["b"], b, delta=0.04)
        self.assertAlmostEqual(g["next"] / v, 1, delta=0.12)
        self.assertAlmostEqual(math.sqrt(g["lr"]), 0.01414, delta=0.002)
        # öngörü bugünkü düzeyden uzun dönem ortalamasına gider
        self.assertAlmostEqual(reg.garch_vol(g, 1), math.sqrt(g["next"] * 252) * 100, 8)
        self.assertAlmostEqual(reg.garch_vol(g, 20000), math.sqrt(g["lr"] * 252) * 100, delta=0.1)
        self.assertIsNone(reg.garch(x[:200]))

    def test_ewma(self):
        self.assertAlmostEqual(reg.ewma([0.02, -0.02] * 40)[-1], 0.0004, 12)
        a = reg.ewma([0.01] * 50 + [0.05])
        self.assertAlmostEqual(a[-1], 0.94 * 0.0001 + 0.06 * 0.0025, 12)

    def test_ongoru_sinavi(self):
        r = random.Random(11)
        x = [r.gauss(0, 0.01) for _ in range(900)]
        q = reg.vol_race(x)
        self.assertEqual(q["n"], 250)
        self.assertLess(q["mean"], q["past"])          # oynaklık sabitken uzun ortalama, son 20 günden iyi öngörür
        self.assertLessEqual(q["both"], (q["garch"] + q["ewma"]) / 2 + 1e-9)          # ortalama öngörünün hatası, hataların ortalamasını aşamaz
        self.assertIsNone(reg.vol_race(x[:700]))

    def test_kuyruk_ve_histogram(self):
        x = [i / 10 for i in range(-100, 101)]
        v, e = reg.tail(x, 0.95)
        self.assertAlmostEqual(v, 9.0, 8)
        self.assertAlmostEqual(e, 9.5, 8)
        got, nrm = reg.histogram(x, 1.0, 5)
        self.assertEqual(sum(got), len(x))
        self.assertAlmostEqual(sum(nrm), len(x), 6)
        self.assertEqual(got[5], 10)          # −0,5 … 0,4
        self.assertEqual(got[0], 55)          # −4,5'in altı (−10,0 … −4,6) uçta toplanır


class Opsiyon(unittest.TestCase):
    def zincir(self, f, vol, t, r):
        return {k: {q: st.black(q, f, k, t, vol, r, fut=True)["px"] for q in "CP"} for k in (90.0, 95.0, 100.0, 105.0, 110.0)}

    def test_basa_bas_oynaklik(self):
        t, r = 45 / 365, 0.38
        v, f = reg.atm_iv(self.zincir(102.0, 0.33, t, r), 102.0, t, r)
        self.assertAlmostEqual(v, 33, 3)
        self.assertAlmostEqual(f, 102, 6)

    def test_vadeli_fiyat_pariteden_okunur(self):
        """Vadeli uzlaşması eski kalmışsa alım–satım paritesi doğru vadeli fiyatı verir."""
        t, r = 45 / 365, 0.38
        v, f = reg.atm_iv(self.zincir(102.0, 0.33, t, r), 101.0, t, r)
        self.assertAlmostEqual(f, 102, 6)
        self.assertAlmostEqual(v, 33, 3)
        self.assertIsNone(reg.atm_iv({}, 100, t, r))

    def test_vadeler_arasi(self):
        self.assertAlmostEqual(reg.iv_at([(0.1, 30), (0.3, 30)], 0.2), 30, 8)
        self.assertAlmostEqual(reg.iv_at([(0.1, 20), (0.3, 40)], 0.2), math.sqrt((400 * 0.1 + 1600 * 0.3) / 2 / 0.2), 8)
        self.assertEqual(reg.iv_at([(0.1, 20), (0.3, 40)], 0.01), 20)
        self.assertEqual(reg.iv_at([(0.1, 20), (0.3, 40)], 1), 40)


class Makas(unittest.TestCase):
    def test_z(self):
        s = [1.0, 2.0, 3.0, 4.0, 10.0]
        self.assertAlmostEqual(reg.zscore(s, 5)[-1], (10 - 4) / st.std(s), 10)
        self.assertIsNone(reg.zscore(s, 5)[3])
        self.assertIsNone(reg.zscore([5.0] * 6, 5)[-1])

    def test_islem_ertesi_kapanista_ve_komisyonlu(self):
        a, b = [100, 100, 110, 99, 99.0], [50, 50, 50, 50, 50.0]
        z = [0, 2.5, 1.0, 0.3, 0.0]          # 1. gün karar, 2. gün 110'dan satış, 3. gün kapat kararı, 4. gün çıkış
        q = reg.pair_run(a, b, [1.0] * 5, z, 2, 0.5, 0.0)
        self.assertEqual([(t[0], t[1], t[2]) for t in q["trades"]], [(2, 4, -1)])
        self.assertAlmostEqual(q["eq"][-1], 1 + 0.5 * (110 - 99) / 110, 10)
        self.assertEqual(q["eq"][2], 1.0)          # 110'a çıkış günü kazanç yazılmaz
        n = reg.pair_run(a, b, [1.0] * 5, z, 2, 0.5, 0.001)
        self.assertAlmostEqual(n["eq"][-1], 0.999 * 1.05 * 0.999, 10)

    def test_korunma_orani_agirligi(self):
        q = reg.pair_run([100, 100, 100, 90.0], [10, 10, 10, 8.0], [3.0] * 4, [0, -2.5, -2, -2], 2, 0.5, 0.0)
        self.assertAlmostEqual(q["eq"][-1], 1 + 0.25 * -0.10 - 0.75 * -0.20, 10)          # A al 1/4, B sat 3/4
        self.assertTrue(q["trades"][0][4])

    def test_gelecege_bakmaz(self):
        r = random.Random(12)
        a = [math.exp(x) for x in yuruyus(r, 500, 0.02)]
        b = [x * math.exp(e) for x, e in zip(a, ar1(r, 500, 0.92, 0.02))]

        def kos(u, v):
            k, e, s = reg.rolling_fit([math.log(x) for x in u], [math.log(x) for x in v], 60)
            return reg.pair_run(u, v, k, [None if p is None else p / q for p, q in zip(e, s)], 1.5, 0.5, 0.001)
        x = kos(a, b)
        y = kos(a[:350] + [v * r.uniform(0.6, 1.6) for v in a[350:]], b)
        self.assertGreater(len(x["trades"]), 5)
        self.assertEqual(x["eq"][:350], y["eq"][:350])

    def test_sermaye_biterse_durur(self):
        q = reg.pair_run([1, 1, 1, 2, 5, 1.0], [1.0] * 6, [1.0] * 6, [0, 3, 3, 3, 3, 0], 2, 0.5, 0.001)
        self.assertEqual(q["eq"][-2:], [0.0, 0.0])
        self.assertEqual(q["trades"][-1][3], -1.0)

    def test_acigasatissiz_kural(self):
        q = reg.switch_run([100, 100, 100, 110.0], [100, 100, 100, 100.0], [0, -1.5, 0, 0], 1.0, 0.001)
        self.assertEqual(q["n"], 1)
        self.assertAlmostEqual(q["eq"][-1], 0.999 * 1.10, 10)          # yarısı değişti: komisyon 2 × 0,5 × binde 1
        self.assertAlmostEqual(q["hold"][-1], 1.05, 10)

    def test_cift_eleme(self):
        """Kurulmuş çift bulunur; ayrı sektör ve bağımsız yürüyüş elenir; denenen çift sayısı doğrudur."""
        r = random.Random(13)
        x = yuruyus(r, 520, 0.02)
        T = {"AAA": [math.exp(3 + v) for v in x], "BBB": [math.exp(2 + 0.9 * v + e) for v, e in zip(x, ar1(r, 520, 0.88, 0.012))], "CCC": [math.exp(v) for v in yuruyus(r, 520, 0.02)],
             "DDD": [math.exp(3 + v + e) for v, e in zip(x, ar1(r, 520, 0.88, 0.012))]}
        got, tried = an._pairs_at(T, 519, list(T), {"AAA": "S1", "BBB": "S1", "CCC": "S1", "DDD": "S2"})
        self.assertEqual(tried, 3)
        self.assertIn(("AAA", "BBB"), [(q["a"], q["b"]) for q in got])
        self.assertNotIn("DDD", [q["b"] for q in got])

    def test_eksik_gunlu_seri(self):
        v = [10.0] * 30
        v[7] = None
        self.assertEqual(len(an._whole(v, 0, 30)), 30)
        self.assertIsNone(an._whole([None] + v[1:], 0, 30))
        self.assertIsNone(an._whole([10.0] + [None] * 8 + [10.0] * 21, 0, 30))


class TeknikGorunum(unittest.TestCase):
    def test_hacim_profili(self):
        h = {"d": gunler(60), "o": [10.0] * 60, "h": [11.0] * 50 + [20.0] * 10, "l": [10.0] * 60, "c": [10.5] * 60, "v": [100.0] * 60, "val": [1000.0] * 60}
        p = an.profile(h, 60, 10)
        self.assertAlmostEqual(sum(p["q"]), 100, 8)
        self.assertAlmostEqual(p["poc"], 10.5, 8)
        self.assertAlmostEqual(p["q"][0], (50 * 100 + 10 * 10) / 6000 * 100, 6)          # geniş günün hacmi on aralığa eşit bölünür
        self.assertEqual((p["lo"], p["hi"]), (10.0, 11.0))
        self.assertIsNone(an.profile({k: v[:10] for k, v in h.items()}))

    def test_yakin_seviyeler_birlesir(self):
        g = an._merge([(100.0, "a", 1), (100.4, "b", 2), (103.0, "c", 1)], 0.5)
        self.assertEqual([x["n"] for x in g], [3, 1])
        self.assertAlmostEqual(g[0]["p"], 100.2)
        h = mumlar(random.Random(14), 400)
        lv = an.levels(h, h["c"][-1], 2.0, an.profile(h))
        self.assertEqual([x["p"] for x in lv], sorted(x["p"] for x in lv))
        self.assertTrue(any("52 hafta zirvesi" in w for x in lv for w in x["why"]))

    def test_kisa_gecmiste_donem_zirvesi_ve_uzak_uc(self):
        h = mumlar(random.Random(16), 60)
        lv = an.levels(h, h["c"][-1], 2.0)
        self.assertTrue(any("dönem zirvesi" in w for x in lv for w in x["why"]))
        self.assertFalse(any("52 hafta" in w for x in lv for w in x["why"]))
        x = [{"p": 100 + i, "why": ["dönüş"], "n": 1} for i in range(9)] + [{"p": 150, "why": ["52 hafta zirvesi"], "n": 2}]
        self.assertEqual([v["p"] for v in an.nearest(x)], [100, 101, 102, 103, 104, 150])
        self.assertEqual([v["p"] for v in an.nearest(x[:9])], [100, 101, 102, 103, 104, 105])

    def test_sinyaller_gelecege_bakmaz(self):
        h = mumlar(random.Random(15), 900)
        tam = an.events(h)
        self.assertGreater(sum(len(v) for v in tam.values()), 40)
        for n in (500, 700, 850):
            kisa = an.events({k: v[:n] for k, v in h.items()})
            for k in an.SIG:
                self.assertEqual(kisa[k], [i for i in tam[k] if i < n], (k, n))

    def test_kesisim_ve_zirve(self):
        c = [100 - 0.2 * i for i in range(260)] + [48 + 0.8 * i for i in range(200)]
        h = {"d": gunler(460), "o": c, "h": c, "l": c, "c": c, "v": [1.0] * 460, "val": [1.0] * 460}
        e = an.events(h)
        s50, s200 = ta.sma(c, 50), ta.sma(c, 200)
        self.assertEqual(len(e["gc"]), 1)
        i = e["gc"][0]
        self.assertTrue(s50[i - 1] <= s200[i - 1] and s50[i] > s200[i])
        self.assertEqual(e["dc"], [])
        self.assertEqual(len(e["p200u"]), 1)
        self.assertEqual(len(e["hi52"]), 1)          # kesintisiz yükselişte bir kez sayılır

    def test_sinyal_sonrasi_getiri(self):
        """Sinyal günü kapanışta, alım ertesi kapanışta."""
        c = [10, 10, 20, 22, 30.0]
        self.assertAlmostEqual(an.forward(c, None, 1)[1], 10)
        self.assertAlmostEqual(an.forward(c, [100, 100, 100, 105, 105], 1)[1], 5)
        self.assertEqual(an.forward(c, None, 1)[3:], [None, None])

    def test_gosterge_dengesi(self):
        h = mumlar(random.Random(16), 600)
        rows = an.indicators(h)
        k = [r["k"] for r in rows]
        self.assertEqual(len(k), len(set(k)))
        for x in ("sma200", "rsi", "macd", "obv", "atr", "ichi", "vwap"):
            self.assertIn(x, k)
        self.assertEqual(sum(an.balance(rows)), sum(1 for r in rows if not r["dirless"] and r["s"][-1] is not None))
        for r in rows:
            self.assertEqual(len(r["s"]), len(h["c"]) if r["g"] != "Hacim" else len(r["s"]))
            self.assertTrue(r["p"] is None or 0 <= r["p"] <= 100)

    def test_haftalik_ve_aylik_mumda_yilliga_cevirme(self):
        """Oynaklık mumun kendi sıklığıyla yıllığa çevrilir: haftalıkta √52, aylıkta √12. Adlarda da o birim yazar."""
        h = mumlar(random.Random(16), 600)
        q = {f: {r["k"]: r for r in an.indicators(h, per=an.STEP[f])} for f in "DWM"}
        self.assertAlmostEqual(q["W"]["hv"]["v"] / q["D"]["hv"]["v"], math.sqrt(52 / 252))
        self.assertAlmostEqual(q["M"]["hv"]["v"] / q["D"]["hv"]["v"], math.sqrt(12 / 252))
        self.assertEqual([q[f]["hv"]["n"] for f in "DWM"], ["Oynaklık, 20 gün", "Oynaklık, 20 hafta", "Oynaklık, 20 ay"])
        self.assertFalse([r["n"] for f in "WM" for r in q[f].values() if "günlük" in r["n"] or "çubuk" in r["n"]])
        r = next(x for x in an._align_rows({f: list(q[f].values()) for f in "DWM"}) if isinstance(x["n"], dict) and x["n"]["v"] == "200 dönemlik ortalama")
        self.assertIn(tr.pct((h["c"][-1] / (sum(h["c"][-200:]) / 200) - 1) * 100, 1, True), r["D"]["v"])          # fiyatın ortalamaya uzaklığı


class Getiriler(unittest.TestCase):
    def test_ortak_gunler(self):
        d = gunler(40)
        x = [100 * 1.01 ** i for i in range(40)]
        a, b = (d, x), (d[:10] + d[11:], [50 * 1.02 ** i for i in range(40) if i != 10])
        g, m = an.moves({"EQ:A": a, "EQ:B": b, "RT:F": (d, [40 + 0.5 * i for i in range(40)])}, d[0], d[-1], "D")
        self.assertEqual(len(g), 38)
        i = g.index(d[11])          # eksik günden sonraki getiri iki günlük
        self.assertAlmostEqual(m["EQ:A"][i], 200 * math.log(1.01), 8)
        self.assertAlmostEqual(m["EQ:B"][i], 200 * math.log(1.02), 8)
        self.assertAlmostEqual(m["RT:F"][i], 1.0, 8)          # faizde puan farkı

    def test_haftalik_ve_kisa_gecmis(self):
        d = gunler(100)
        x = [100.0 + i for i in range(100)]
        g, m = an.moves({"EQ:A": (d, x), "EQ:K": (d[60:], x[60:])}, d[0], d[-1], "W")
        self.assertEqual(list(m), ["EQ:A"])          # geçmişi aralığa yetmeyen seri dışarıda
        self.assertEqual(len(g), 19)
        self.assertTrue(all(dt.date(q // 10000, q // 100 % 100, q % 100).weekday() == 4 for q in g))

    def test_korelasyon_matrisi_ve_sira(self):
        r = random.Random(17)
        u, v = [r.gauss(0, 1) for _ in range(300)], [r.gauss(0, 1) for _ in range(300)]
        k = lambda z: [x + r.gauss(0, 0.5) for x in z]
        xs = [k(u), k(v), k(u), k(v), k(u)]
        c = an.corr_matrix(xs)
        self.assertAlmostEqual(c[0][3], st.corr(xs[0], xs[3]), 10)
        s = [i % 2 for i in reg.order(c)]
        self.assertIn(s, ([0, 0, 0, 1, 1], [1, 1, 0, 0, 0]))
        self.assertIsNone(an.corr_matrix([u, [1.0] * 300])[0][1])


class Pencere(unittest.TestCase):
    """Yeni halka arz ve artık işlem görmeyen sembol: pencere sessizce değişmez, bildirilir."""

    class Ekran:
        code = "AAA"

        def __init__(self):
            self.uyari = []

        def warn(self, t):
            self.uyari.append(t)

    def setUp(self):
        self.t = cal.date()
        self.gun = lambda n: tr.ymd(self.t - dt.timedelta(days=n))
        self.dizi = lambda a, b=0: ([self.gun(i) for i in range(a, b - 1, -1)], [1.0] * (a - b + 1))

    def test_kisa_gecmis_pencereyi_kisaltir(self):
        c = self.Ekran()
        p1, p2 = self.gun(365), self.gun(0)
        self.assertEqual(an._fit_span(c, {"EQ:A": self.dizi(900), "EQ:B": self.dizi(370)}, ("EQ:A", "EQ:B"), p1, p2), p1)
        self.assertEqual(c.uyari, [])
        self.assertEqual(an._fit_span(c, {"EQ:A": self.dizi(900), "EQ:B": self.dizi(90)}, ("EQ:A", "EQ:B"), p1, p2), self.gun(90))
        self.assertEqual(len(c.uyari), 1)

    def test_islem_gormeyen(self):
        c = self.Ekran()
        with self.assertRaises(NoData):
            an._fit_span(c, {"EQ:A": self.dizi(900, 400)}, ("EQ:A",), self.gun(365), self.gun(0))
        self.assertFalse(an._ended(c, self.gun(3)))
        self.assertEqual(c.uyari, [])
        self.assertTrue(an._ended(c, self.gun(400)))
        self.assertIn("AAA", c.uyari[0])


class BosDepo(unittest.TestCase):
    def test_veri_yokken_ekranlar_okunur_ileti_verir(self):
        """İlk kurulumda ya da bağlantı yokken hiçbir ekran beklenmeyen hataya düşmez."""
        fn.load_all()
        inst.upsert([{"kind": "EQ", "code": "ZZZA", "name": "Deneme A", "ccy": "TRY"}, {"kind": "EQ", "code": "ZZZB", "name": "Deneme B", "ccy": "TRY"}])
        inst.clear()
        for f, q in (("TA", {"s": "ZZZA"}), ("BETA", {"s": "ZZZA"}), ("HVT", {"s": "ZZZA"}), ("SINY", {}), ("CORR", {}), ("CORR", {"a": "ZZZA"}), ("CORR", {"a": "ZZZA ZZZB"}), ("SPRD", {}), ("SPRD", {"a": "ZZZA"}), ("SPRD", {"a": "ZZZA/ZZZB"})):
            r = fn.run(f, q)
            self.assertNotEqual((r.get("error") or {}).get("kind"), "hata", (f, q, r.get("error")))
            self.assertTrue(r.get("blocks") or r["error"]["msg"])
            self.assertNotRegex((r.get("error") or {}).get("msg", ""), r"[A-Z]+:[A-Z0-9]", (f, q))          # ham sembol sızmasın


if __name__ == "__main__":
    unittest.main()

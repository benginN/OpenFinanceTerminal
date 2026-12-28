"""Makro ekranların hesapları: birimler, dönüşümler, gecikmeli ilişki, sepet katkıları, beklenti isabeti, reel getiri, takvim metinleri.
Beklenen sayılar elle bulunmuştur. Son bölüm bütün ekranları boş depoyla çalıştırır: veri yokken de okunur bir ileti çıkmalı."""
import datetime as dt
import math
import re
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import cal, db, tr
from bt.core.db import mdb
from bt.core.errors import UserError
from bt.model import bars, bonds, dunya as D, ev, hisse as H, inst, makro as M, reel as R, series, strat

db.init()
fn.load_all()
from bt.fn import _ortak as O, makro as F, reel as FR, seri as S, tahvil as T        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)


def aylar(a, n):
    return [M.ay_ekle(a, i) for i in range(n)]


def gunler(a, n):
    return [x * 100 + 1 for x in aylar(a, n)]


def sil():
    for t in ("inst", "bars", "obs", "series"):
        mdb.ex(f"DELETE FROM {t}")
    for x in (inst, M._bellek, M._varlik, D._mem, R._sec):
        x.clear()


def seri_koy(**ks):
    """Depoya seri yazar: kısa ad (nokta yerine _) → [(gün, değer)]."""
    for k, xs in ks.items():
        sid = M.kod(k.replace("_", "."))
        mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", [(sid, d, v) for d, v in xs])
        mdb.ex("INSERT OR REPLACE INTO series(id,name,src,last_d,updated) VALUES(?,?,?,?,?)", sid, sid, series.info(sid)["src"], xs[-1][0], time.time())
    M._bellek.clear()


def kutular(r):
    """Ekranın kutuları: {ad: (değer, alt yazı)}"""
    return {x["k"]: (x["v"], x["s"]) for b in r["blocks"] if b["t"] == "tiles" for x in b["items"]}


class Birim(unittest.TestCase):
    def test_yazim(self):
        for a, b in (((31.07, "%"), "%31,07"), ((-0.3, "%", False, 1), "−%0,3"), ((143300, "mn USD"), "143,3 mr $"), ((-44390, "mn USD"), "−44,4 mr $"), ((5.5, "%", True), "+%5,50"),
                     ((51.6, "TL"), "51,60 TL"), ((3636.5, "USD"), "3.636,5 $"), ((102.41, "endeks"), "102,41"), ((None, "%"), "–")):
            self.assertEqual(M.yaz(*a), b)

    def test_olcek(self):
        self.assertEqual(M.birim("mn USD"), (1e6, "USD", "big"))
        self.assertEqual(M.birim("%"), (1.0, "%", "pc"))
        self.assertEqual(M.birim("TL", False)[2], "n2")

    def test_sifira_yuvarlanan_isaretsiz(self):
        self.assertEqual([M.yaz(x, u, True) for x, u in ((0.001, "puan"), (-0.001, "puan"), (0.004, "%"), (0.006, "%"), (8.7e6, "bin TL"))], ["0,00 puan", "0,00 puan", "%0,00", "+%0,01", "+8,7 mr TL"])

    def test_ay_hesabi(self):
        self.assertEqual([M.ay_ekle(202611, 3), M.ay_ekle(202601, -1), M.ay_ekle(202612, -12), M.ay_ekle(202612, 1)], [202702, 202512, 202512, 202701])
        self.assertEqual([M.ay_sonu(202402), M.ay_sonu(202502), M.ay_sonu(190002), M.ay_sonu(202612)], [20240229, 20250228, 19000228, 20261231])
        self.assertEqual([M._geri(20240229), M._geri(20240229, 4), M._geri(20261225, 10)], [20230228, 20200229, 20161225])


class Donusum(unittest.TestCase):
    def setUp(self):
        self.d = gunler(202401, 24)
        self.v = [100 * 1.01 ** i for i in range(24)]         # her ay %1

    def test_yillik_ve_aylik(self):
        d, v, u, _ = M.donustur(self.d, self.v, "y", "A")
        self.assertEqual((d[0], len(d), u), (20250101, 12, "%"))
        self.assertAlmostEqual(v[0], (1.01 ** 12 - 1) * 100)
        self.assertAlmostEqual(M.donustur(self.d, self.v, "a", "A")[1][5], 1.0)
        self.assertAlmostEqual(M.donustur(self.d, self.v, "k", "A")[1][0], (1.01 ** 12 - 1) * 100)      # üç ayın hızı yıla taşınır

    def test_oranda_fark_alinir(self):
        d, v, u, ad = M.donustur(self.d, [30 + i for i in range(24)], "y", "A", "%")
        self.assertEqual((v[0], u, ad), (12, "puan", "yıllık fark"))
        self.assertEqual(M.donustur(self.d, [-5 + i for i in range(24)], "a", "A", "mn USD")[1:3], ([1] * 23, "mn USD"))      # sıfırın altına inen seride yüzde yok

    def test_eksik_ay_atlanir(self):
        d, v = self.d[:3] + self.d[4:], self.v[:3] + self.v[4:]      # Nisan 2024 yok
        self.assertNotIn(20250401, M.donustur(d, v, "y", "A")[0])
        self.assertIn(20250501, M.donustur(d, v, "y", "A")[0])
        # Mayısın "aylık" değişimi iki aylık olurdu; üç aylık hız dizide üç gözlem geriye değil, şubata bakar
        a, k = (dict(zip(*M.donustur(d, v, t, "A")[:2])) for t in "ak")
        self.assertEqual((20240501 in a, 20240701 in k, M.donustur(d, v, "t", "A")[0][0]), (False, False, 20250401))
        self.assertAlmostEqual(a[20240601], 1.0)
        self.assertAlmostEqual(k[20240501], (1.01 ** 12 - 1) * 100)
        self.assertEqual([M.donem_once(d, 3, "A"), M.donem_once(d, 4, "A"), M.donem_once([20260101, 20260401], 1, "C"), M.donem_once([20261221, 20261224], 1, "I")], [None, 3, 0, 0])

    def test_toplam_ve_ortalama(self):
        v = list(range(1, 25))
        self.assertEqual(M.donustur(self.d, v, "t", "A")[1][:2], [78, 90])
        self.assertEqual(M.donustur(self.d, v, "o", "A")[1][-1], 18.5)

    def test_reel(self):
        t = {20240101: 100.0, 20240201: 200.0}.get
        self.assertEqual(M.donustur([20240101, 20240201], [10, 10], "r", "A", "TL", t)[1], [20, 10])      # son ayın parasıyla
        t2 = {20250101: 150.0, 20240101: 100.0}.get
        self.assertAlmostEqual(M.donustur([20250101], [80], "r", "A", "%", t2)[1][0], 20.0)               # 1,8 / 1,5
        with self.assertRaises(UserError):
            M.donustur(self.d, self.v, "r", "A", "TL")

    def test_standart_puan(self):
        v = M.donustur(self.d, self.v, "z", "A")[1]
        self.assertAlmostEqual(sum(v), 0)
        self.assertEqual(M.donustur(self.d, [5] * 24, "z", "A")[0], [])

    def test_yil_once_gunluk(self):
        d = [20250630, 20250701, 20250703, 20260702]
        self.assertEqual(M.yil_once(d, 3, 250), 1)                   # 2 Temmuz tatil: en yakın gün
        self.assertIsNone(M.yil_once([20250601, 20260702], 1, 250))  # 6 günden uzak
        self.assertEqual(M.yil_once([20230228, 20240229], 1, 250), 0)

    def test_frekans(self):
        self.assertEqual([M.frekans(gunler(202401, 12)), M.frekans([20200101, 20210101, 20220101]), M.frekans([20260105, 20260106, 20260107, 20260108])], ["A", "Y", "I"])

    def test_seyrelt(self):
        d, v = gunler(202601, 11), list(range(1, 12))
        self.assertEqual(M.seyrelt(d, v, "C", "t"), ([20260101, 20260401, 20260701], [6, 15, 24]))       # iki aylık son çeyrek toplama girmez
        self.assertEqual(M.seyrelt(d, v, "C", "s"), ([20260101, 20260401, 20260701, 20261001], [3, 6, 9, 11]))
        self.assertEqual(M.seyrelt(d, v, "Y", "o"), ([20260101], [6]))


class Ozet(unittest.TestCase):
    def test_sira_ve_seri(self):
        d = gunler(202001, 72)
        o = M.ozet(d, [50 - i * 0.5 for i in range(72)], "A", "%")
        self.assertEqual((o["prev"], o["y"], o["seri"], o["taban"]), (15.0, 20.5, -71, "d"))
        self.assertLess(o["yuzde"], 2)
        self.assertIn("son 5 yılın en düşüğü", [t for _, t in M.dikkat(o, "A", "%")])
        self.assertIn("71 aydır düşüyor", [t for _, t in M.dikkat(o, "A", "%")])

    def test_buyuyen_seride_yillik_degisim(self):
        d = gunler(202001, 72)
        o = M.ozet(d, [100 * 1.02 ** i for i in range(72)], "A", "endeks")
        self.assertEqual(o["taban"], "y")
        self.assertAlmostEqual(o["son"], (1.02 ** 12 - 1) * 100)
        self.assertNotIn("71 aydır yükseliyor", [t for _, t in M.dikkat(o, "A", "endeks")])      # hep büyüyen seride haber değil

    def test_kisa_gecmiste_sira_yok(self):
        self.assertIsNone(M.ozet(gunler(202501, 20), list(range(20)), "A", "%")["yuzde"])
        self.assertIsNone(M.ozet([], [], "A", "%"))


class Iliski(unittest.TestCase):
    def setUp(self):
        self.b = {t: math.sin(t * 1.7) + math.cos(t * 0.6) for t in range(80)}
        self.a = {t: 3 * self.b[t - 2] + 1 for t in range(2, 80)}      # b iki dönem önden gider

    def test_gecikme_yonu(self):
        g = M.gecikme(self.a, self.b, 6)
        k, r, n = max(g, key=lambda x: abs(x[1]))
        self.assertEqual((k, n), (2, 78))
        self.assertAlmostEqual(r, 1.0)
        self.assertEqual(max(M.gecikme(self.b, self.a, 6), key=lambda x: abs(x[1]))[0], -2)

    def test_bosluk_atlanmaz(self):
        a = {t: v for t, v in self.a.items() if t % 5}
        self.assertEqual(max(M.gecikme(a, self.b, 6), key=lambda x: abs(x[1]))[0], 2)
        self.assertIsNone(M.gecikme({1: 1.0, 2: 2.0}, self.b, 0)[0][1])

    def test_esik(self):
        self.assertAlmostEqual(M.esik(100), 0.196, 3)
        self.assertAlmostEqual(M.esik(100, 25), 0.309, 3)      # 25 gecikme denenince çıta yükselir
        self.assertIsNone(M.esik(3))

    def test_kayan(self):
        q = M.kayan(self.a, {t: v if t < 40 else -v for t, v in self.a.items()}, 10)
        self.assertEqual(len(q), 78 - 9)
        self.assertAlmostEqual(q[0][1], 1.0)
        self.assertAlmostEqual(q[-1][1], -1.0)

    def test_donem_sirasi(self):
        self.assertEqual(M.sira(20270101, "A") - M.sira(20261201, "A"), 1)
        self.assertEqual(M.sira(20270101, "C") - M.sira(20261001, "C"), 1)
        self.assertEqual(M.sira(20270104, "H") - M.sira(20270103, "H"), 1)      # pazar ile pazartesi
        self.assertEqual(M.ortak_frekans(["I", "A", "H"]), "A")
        self.assertEqual(M.ortak_frekans(["I", "I"]), "H")
        self.assertEqual({k: round(v, 9) for k, v in M.degisim({1: 10.0, 2: 12.0, 4: 15.0}, False).items()}, {2: 20.0})      # 3. dönem yok: 4 hesaplanmaz
        self.assertEqual(M.degisim({1: 10.0, 2: 12.0}, True), {2: 2.0})


class Sepet(unittest.TestCase):
    def test_katkilar_mansete_esit(self):
        w = {"A": {2024: 60.0, 2025: 55.0}, "B": {2024: 40.0, 2025: 45.0}}
        ix = {"A": {}, "B": {}, "GENEL": {}}
        for i, ym in enumerate(aylar(202312, 25)):
            ix["A"][ym], ix["B"][ym] = 100 * 1.03 ** i, 100 * 1.01 ** i * (1.02 if i % 3 else 1)
        g = ix["GENEL"]
        g[202312] = 100.0
        for ym in aylar(202401, 24):      # ağırlık her yıl aralık ayına zincirlenir
            y = ym // 100
            ara = (y - 1) * 100 + 12
            g[ym] = g[ara] * sum(w[k][y] / 100 * ix[k][ym] / ix[k][ara] for k in "AB")
        for ym in (202501, 202506, 202512):
            k = M.tufe_katki(ix, w, ym)
            self.assertAlmostEqual(sum(q["ka"] for q in k.values()), (g[ym] / g[M.ay_ekle(ym, -1)] - 1) * 100)
            self.assertAlmostEqual(sum(q["ky"] for q in k.values()), (g[ym] / g[ym - 100] - 1) * 100)
        self.assertIsNone(M.tufe_katki(ix, w, 202401))      # iki önceki aralık yok

    def test_yayilim(self):
        ix = {str(i): {202511: 100.0, 202610: 110.0, 202611: 110.0 + (i - 20)} for i in range(60)}
        q = M.yayilim(ix, 202611)
        self.assertEqual((q["n"], round(q["artan"], 1)), (60, 65.0))      # 60 maddenin 39'u arttı
        self.assertAlmostEqual(q["yil"], 19.5)
        self.assertIsNone(M.yayilim({"1": ix["1"]}, 202611))


class Beklenti(unittest.TestCase):
    def test_isabet(self):
        ger = dict(zip(aylar(202401, 24), range(10, 34)))
        xs = M.isabet({202402: 15.0, 202403: 30.0, 202512: 1.0}, ger, 12)
        self.assertEqual([(x["s"], x["t"], x["g"], x["h"], x["n"]) for x in xs], [(202402, 202502, 23, 8.0, 13), (202403, 202503, 24, -6.0, 13)])      # gelecekteki hedef sayılmaz
        q = M.isabet({202401: 20.0}, {202401: 10.0, 202501: 25.0}, 12, gec=0, oransal=True)[0]
        self.assertAlmostEqual(q["h"], 25.0)
        self.assertAlmostEqual(q["n"], 150.0)

    def test_hata_ozeti(self):
        xs = [{"h": h, "n": 5.0} for h in (1, -1, 3, 3, 3, 3)] + [{"h": 100, "n": None}]
        o = M.hata_ozeti(xs)
        self.assertEqual((o["n"], o["yan"], round(o["mae"], 3), o["saf"]), (6, 2.0, 2.333, 5.0))      # kıyası olmayan ay iki taraftan da çıkar
        self.assertIsNone(M.hata_ozeti(xs[:3]))

    def test_aralik(self):
        xs = [{"h": float(i)} for i in range(-10, 41)]
        self.assertEqual(M.hata_araligi(20, xs), (15.0, 55.0))
        self.assertAlmostEqual(M.hata_araligi(50, xs, True)[1], 67.5)
        self.assertIsNone(M.hata_araligi(20, xs[:10]))

    def test_baz_etkisi(self):
        ix = dict(zip(aylar(202501, 12), [100 + i for i in range(12)]))
        ix[202601] = 130.0
        self.assertEqual([(a, round(b, 4)) for a, b in M.baz_yolu(ix, [1.0, 2.0])], [(202602, round((131.3 / 101 - 1) * 100, 4)), (202603, round((133.926 / 102 - 1) * 100, 4))])
        self.assertEqual(M.baz_yolu({}, [1.0]), [])

    def test_haftalik_faiz(self):
        y = ((1 + 0.36 * 7 / 365) ** (365 / 7) - 1) * 100
        self.assertAlmostEqual(M.haftalik(y), 36.0)


class Getiri(unittest.TestCase):
    def test_faiz_endeksi(self):
        self.assertEqual(M.faiz_endeksi([20260101], [36.5], 20260104), ([20260101, 20260104], [100.0, 100.0 * 1.003]))       # hafta sonu basit işler
        self.assertAlmostEqual(M.faiz_endeksi([20260101, 20260102], [36.5, 73.0], 20260103)[1][-1], 100 * 1.001 * 1.002)
        self.assertEqual(M.faiz_endeksi([], [], 20260101), ([], []))

    def test_reel_getiri(self):
        t = {20240131: 100.0, 20250131: 160.0, 20241231: 150.0}.get
        q = M.getiri(([20240131, 20250131], [10, 20]), 20240131, 20250131, t)
        self.assertEqual((q["nom"], round(q["reel"], 6), round(q["enf"], 6)), (100.0, 25.0, 60.0))
        # Son gözlem ay sonunda kalmışsa enflasyon da orada kesilir
        q = M.getiri(([20240131, 20241231], [10, 15]), 20240131, 20250131, t, 45)
        self.assertAlmostEqual(q["reel"], 0.0)
        self.assertIsNone(M.getiri(([20240131, 20241231], [10, 15]), 20240131, 20250131, t, 12))      # 31 gün eski fiyat kabul edilmez
        self.assertIsNone(M.getiri(([20240131], [10]), 20240131, 20240205, t))                         # iki uç aynı gözlem

    def test_uc(self):
        s = ([20260101, 20260110], [1, 2])
        self.assertEqual([M.uc(s, 20260110), M.uc(s, 20260109), M.uc(s, 20260125), M.uc(s, 20251231)], [(20260110, 2), (20260101, 1), None, None])

    def test_reel_ay(self):
        t = lambda d: {202601: 100.0, 202602: 110.0, 202603: 121.0}.get(d // 100)
        s = ([20260105, 20260130, 20260227, 20260331], [1.0, 2.0, 2.2, 2.42])
        self.assertEqual([(d, round(x, 6)) for d, x in zip(*M.reel_ay(s, t))], [(20260130, 100), (20260227, 100), (20260331, 100)])
        d, x = M.reel_ay(s, t, 20260110)
        self.assertEqual((d[0], round(x[1], 6)), (20260105, 200))
        self.assertEqual(M.reel_ay(s, t, 20251101), ([], []))

    def test_pencereler(self):
        d = [M.ay_sonu(x) for x in aylar(202001, 61)]
        t = lambda g: 1.01 ** M.sira(g, "A")
        q = M.pencereler((d, [1.02 ** M.sira(x, "A") for x in d]), t, 1)
        self.assertEqual((q["n"], q["pay"]), (49, 100.0))
        self.assertAlmostEqual(q["med"], ((1.02 / 1.01) ** 12 - 1) * 100)
        self.assertEqual(M.pencereler((d, [1.0] * 61), t, 3)["pay"], 0.0)
        self.assertIsNone(M.pencereler((d[:20], [1.0] * 20), t, 1))


class MevduatFaizi(unittest.TestCase):
    """TCMB'nin haftalık mevduat ve kredi faizi yıllık bileşiktir; bütün ekranlar aynı tanımı kullanır."""
    KAYNAK = {"MEVDUAT3A": "evds:TP.TRY.MT02", "MEVDUAT": "evds:TP.TRY.MT06", "TLREF": "bist:tlref"}

    def yaz(self, sid, xs):
        self.addCleanup(lambda: (mdb.ex("DELETE FROM obs WHERE id=?", sid), mdb.ex("DELETE FROM series WHERE id=?", sid), M._bellek.clear(), M._varlik.clear()))
        M._bellek.clear()
        M._varlik.clear()
        mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", [(sid, d, v) for d, v in xs])
        mdb.ex("INSERT OR REPLACE INTO series(id,name,src,last_d,updated) VALUES(?,?,?,?,?)", sid, sid, self.KAYNAK[sid], xs[-1][0], time.time())

    def test_tcmb_ornekleri(self):
        """Metaveri belgesindeki dört örnek: basit faiz ve gün → yayımlanan oran."""
        for basit, gun, yillik in ((7.25, 3, 7.52), (8.0, 33, 8.30), (8.5, 60, 8.81), (9.0, 150, 9.24)):
            c = bonds.compound(basit, gun)
            self.assertAlmostEqual(c, yillik, delta=0.005)
            self.assertAlmostEqual(series.simple("MEVDUAT3A", c, gun), basit)

    def test_tur(self):
        self.assertEqual([k for k in ("MEVDUAT", "MEVDUAT1A", "MEVDUAT12A", "MEVDUATUSD", "KRTICARI", "KRKONUT", "TP.KTF10", "TLREF", "POLITIKA", "AOFM") if series.compounded(k)],
                         ["MEVDUAT", "MEVDUAT1A", "MEVDUAT12A", "MEVDUATUSD", "KRTICARI", "KRKONUT", "TP.KTF10"])
        self.assertEqual((series.simple("TLREF", 40.0, 32), series.effective("KRTICARI", 50.0)), (40.0, 50.0))
        self.assertAlmostEqual(series.effective("POLITIKA", 36.0), ((1 + 0.36 * 7 / 365) ** (365 / 7) - 1) * 100)
        self.assertAlmostEqual(series.effective("TLREF", 36.5), (1.001 ** 365 - 1) * 100)

    def test_birikim(self):
        """%46 yazan mevduat bir yılda %46 kazandırır; stopaj her vadenin faizinden kesilir."""
        d, v = series.deposit([20250103], [46.0], 20260103)
        self.assertEqual((len(d), d[1], d[-1], v[0]), (366, 20250104, 20260103, 100.0))
        self.assertAlmostEqual(v[-1], 146.0)
        s = (1.46 ** (32 / 365) - 1)
        self.assertAlmostEqual(series.deposit([20250103], [46.0], 20260103, 10)[1][-1], 100 * (1 + s * 0.9) ** (365 / 32))
        self.assertAlmostEqual(series.deposit([20250103, 20250110], [46.0, 30.0], 20250117)[1][-1], 100 * 1.46 ** (7 / 365) * 1.30 ** (7 / 365))
        self.assertEqual((series.deposit([], [], 20260103), series.deposit([20250103], [46.0], 20250103)), (([], []), ([20250103], [100.0])))

    def test_reel_ve_comp_ayni(self):
        """REEL'in mevduatı ile COMP'unki aynı günler arasında aynı sayıdır."""
        t = dt.date(2025, 1, 3)
        self.yaz("MEVDUAT3A", [(tr.ymd(t + dt.timedelta(days=7 * i)), 40.0 + i % 9) for i in range(100)])
        m = dict(zip(*M.varliklar()["MEV"]))
        h = H.money("MAC:MEVDUAT3A", 20250203, 20260203)[0]
        self.assertEqual((h["d"][0], h["d"][-1]), (20250203, 20260203))
        self.assertAlmostEqual(h["c"][-1] / h["c"][0], m[20260203] / m[20250203])
        self.assertTrue(1.40 < m[20260203] / m[20250203] < 1.48)
        self.assertLess(M.varliklar(15)["MEV"][1][-1], M.varliklar()["MEV"][1][-1])

    def test_nakit_2019_oncesi(self):
        """Strateji sınavında TLREF başlamadan önceki nakit de aynı oranı kazanır."""
        self.yaz("TLREF", [(20181228, 24.0), (20181231, 24.0)])
        self.yaz("MEVDUAT", [(tr.ymd(dt.date(2016, 1, 1) + dt.timedelta(days=7 * i)), 20.0) for i in range(120)])
        v, ad, bas = strat.cash_index([20160104, 20160603, 20170103])
        self.assertAlmostEqual(v[-1], 1.20)
        self.assertEqual((ad, bas), ("TLREF, 2019 öncesi TL mevduat faizi", 20160104))

    def test_para_piyasasi_satiri(self):
        """BOND tablosunda yayımlanan oran "Bileşik" sütununda durur, "Basit" ondan küçüktür."""
        b = dt.date.today()
        self.yaz("MEVDUAT3A", [(tr.ymd(b - dt.timedelta(days=7 * i)), 45.0) for i in range(8, 0, -1)])
        self.yaz("TLREF", [(tr.ymd(b - dt.timedelta(days=1)), 36.5)])
        r = {x["n"]["v"]: x for x in T._money(None, tr.ymd(b))["rows"]}
        m, g = r["Mevduat, 3 aya kadar"], r["TLREF"]
        self.assertAlmostEqual(m["e"], 45.0)
        self.assertAlmostEqual(m["v"], (1.45 ** (32 / 365) - 1) * 36500 / 32)
        self.assertEqual((round(g["v"], 6), round(g["e"], 6)), (36.5, round((1.001 ** 365 - 1) * 100, 6)))


class DonemKurali(unittest.TestCase):
    """Dönem, varlığın son veri gününden geriye sayılır, bugünden değil; BIST 100'ün getirisi WEI, EMT, COMP ve REEL'de aynı sayıdır."""

    def test_uclar(self):
        V = {"XU100": ([20211224, 20231225, 20251225, 20261224, 20261225], [1.0] * 5), "SPX": ([20251224, 20261224], [1.0] * 2), "MEV": ([20211225, 20261227], [1.0] * 2)}
        self.assertEqual([M.donem(V, k, 1) for k in ("XU100", "SPX", "MEV", "")], [(20251225, 20261225), (20251224, 20261224), (20251225, 20261225), (20251225, 20261225)])
        self.assertEqual((M.donem(V, "XU100", 5), M.donem(V, "MEV", 5), M.donem(V, "", 5)), ((20211225, 20261225), (20211224, 20261225), (20211224, 20261225)))      # 25.12.2021 cumartesi
        self.assertEqual(M.son_gun({}, "XU100"), cal.today())

    def test_ekranlar_ayni(self):
        """Pazar günü: borsa cumadan, faiz birikimi ve TÜFE de borsanın günlerinden sayılır."""
        self.addCleanup(sil)
        sil()
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 20, 12, 0, tzinfo=cal.TZ)):
            inst.load_world()
            inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY", "meta": {}}])
            g = [d for d in cal.trading_days(20251103, 20261218)]
            for k, (s, p) in enumerate((("IDX:XU100", 11000.0), ("FX:USDTRY", 42.0), ("CMD:XAUUSD", 4100.0))):
                bars.put(s, [(d, None, None, None, p * (1 + 0.0004 * i + 0.01 * ((i * (7 + k)) % 11 - 5) / 5), None, None) for i, d in enumerate(g)], "cnbc")
            seri_koy(TLREF=[(d, 38.0 + i % 3) for i, d in enumerate(g)], TUFE=[(m * 100 + 1, 3500 * 1.022 ** i) for i, m in enumerate(aylar(202509, 15))])
            x = dict(zip(g, bars.raw("IDX:XU100")["c"]))
            elle = (x[20261218] / x[20251218] - 1) * 100
            w = D.periods(*D.closes("IDX:XU100"))["y1"]                                   # WEI
            c = SimpleNamespace(opt=lambda k, *a, **kw: a[-1], r=None)
            tr_ = ev.of("TR")
            L, Ol = R.secenekler(tr_)[0], R.olcu("TUR")
            f, (V, uc) = Ol.f, FR._uclar(None, L)
            t = FR._dortlu(c, FR.Hal(tr_, "TRY", Ol, 10000, 0, 1, 0), L, V, uc, M.son_gun(V))[0]
            satir = {(r["ad"]["v"] if isinstance(r["ad"], dict) else r["ad"]): r for r in t["rows"]}
            e = {r["n"]: r for r in fn.dunya._secenekler(*D.closes("CMD:XAUUSD"))["rows"]}
            v = lambda q: q["v"] if isinstance(q, dict) else q
            for a in (w, satir["BIST 100 (temettü hariç)"]["n1"], v(e["BIST 100 (temettü hariç)"]["y1"])):
                self.assertAlmostEqual(a, elle)
            self.assertAlmostEqual(satir["Gecelik repo (TLREF)"]["n1"], v(e["TL gecelik faiz"]["y1"]))
            self.assertAlmostEqual(t["foot"]["n1"], v(e["TÜFE"]["y1"]))
            self.assertAlmostEqual(t["foot"]["n1"], (f(20261218) / f(20251218) - 1) * 100)
            h = H.worth("IDX:XU100")[0]
            self.assertAlmostEqual((h["c"][-1] / h["c"][h["d"].index(20251218)] - 1) * 100, elle)      # COMP


class Rezerv(unittest.TestCase):
    def test_her_kutu_kendi_gunuyle(self):
        """Brüt rezerv haftalık, net rezerv ve fonlama günlük gelir. Net − swap = swap hariç net; fonlamanın iki kaynağı aynı işarette."""
        self.addCleanup(sil)
        sil()
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ)):
            inst.load_world()
            bars.put("FX:USDTRY", [(d, None, None, None, 50.0, None, None) for d in (20261223, 20261224, 20261225)], "cnbc")
            seri_koy(REZBRUT=[(20261211, 144000), (20261218, 143000)], KVBORC=[(20260901, 160000), (20261001, 171600)], AB_DV=[(20261223, 7.5e9), (20261224, 7.5e9)], AB_DY=[(20261223, 6.0e9), (20261224, 6.0e9)],
                     SWAPAL=[(20261223, 15000), (20261224, 15000), (20261225, 9000)], SWAPSAT=[(20261223, 3000), (20261224, 3000), (20261225, 2000)], FONNET=[(20261224, -506400), (20261225, -546300)], APIFON=[(20261223, 493e6), (20261224, 506.7e6)])
            r = fn.run("MAC", {"b": "rezerv"})
            k = kutular(r)
            self.assertEqual([k[x] for x in ("Net rezerv", "Net swap stoku", "Swap hariç net")], [("30,0 mr $", "24 Ara · %0,0"), ("12,0 mr $", "24 Ara · alım eksi satım"), ("18,0 mr $", "24 Ara · %0,0")])
            self.assertEqual(k["Brüt rezerv"], ("143,0 mr $", "18 Ara · −%0,7"))
            self.assertEqual(k["TCMB net fonlama"], ("−546,3 mr TL", "25 Ara · piyasadan TL çekiyor"))
            self.assertAlmostEqual(k["Kısa vadeli dış borca oranı"][0], 143000 / 171600 * 100)
            self.assertEqual(k["Kısa vadeli dış borca oranı"][1], "rezerv 18 Ara · borç Eki 2026")
            t = {x["ad"]["v"]: x["v"]["v"] for b in r["blocks"] if b.get("title") == "Göstergeler" for x in b["rows"]}
            self.assertAlmostEqual(t["TCMB net fonlama"], -546.3e9)
            self.assertAlmostEqual(t["TCMB açık piyasa işlemleri"], -506.7e9)


class Uretim(unittest.TestCase):
    def test_yillik_oran_takvim_arindirilmis_endeksten(self):
        """TÜİK yıllık değişimi takvim, aylık değişimi mevsim ve takvim etkisinden arındırılmış endeksle açıklar. Ekim 2026 gerçek sayılarıyla."""
        self.addCleanup(sil)
        sil()
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ)):
            seri_koy(SANAYI=[(20251001, 107.13), (20260901, 110.756), (20261001, 110.219)], SANAYITA=[(20251001, 110.298), (20260901, 112.815), (20261001, 113.132)],
                     PERAKENDE=[(20251001, 190.52), (20260901, 205.363), (20261001, 204.633)], PERAKENDETA=[(20251001, 191.103), (20260901, 200.1), (20261001, 201.711)])
            r = fn.run("MAC", {"b": "buyume"})
            k = kutular(r)
            self.assertEqual((k["Sanayi üretimi, yıllık"][0], k["Perakende satış, yıllık"][0]), ("%2,57", "%5,55"))      # mevsim de arındırılırsa %2,88 ve %7,41
            t = {x["ad"]["v"]: x["v"]["v"] for b in r["blocks"] if b.get("title") == "Göstergeler" for x in b["rows"]}
            self.assertAlmostEqual(t["Sanayi üretimi, aylık"], (110.219 / 110.756 - 1) * 100)
            self.assertAlmostEqual(t["Perakende satış hacmi, aylık"], (204.633 / 205.363 - 1) * 100)
            self.assertEqual({b["note"] for b in r["blocks"] if b.get("title") == "Sanayi üretimi ve perakende satış, yıllık"}, {F.ARINDIRMA})
        self.assertEqual([x["seri"] for x in M.sozluk()["yayin"]["Ticaret Satış Hacim Endeksi"]], ["PERAKENDE.M", "PERAKENDE.Y"])


class DonemYazimi(unittest.TestCase):
    """Her sayının yanında hangi döneme ait olduğu ve birimi yazar."""
    def setUp(self):
        self.addCleanup(sil)
        sil()
        p = mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ))
        p.start()
        self.addCleanup(p.stop)

    def test_kisa_donem(self):
        for d, f, b in ((20261101, "A", "Kas"), (20251101, "A", "Kas 2025"), (20260701, "C", "III. çeyrek"), (20251001, "C", "IV. çeyrek 2025"), (20261218, "H", "18 Ara"), (20251218, "I", "18 Ara 2025"), (20250101, "Y", "2025")):
            self.assertEqual(F.kisa_donem(d, f), b)

    def test_aylik_seride_gun_yazilmaz(self):
        seri_koy(BUTCE=[(x, -1e8) for x in gunler(202401, 35)])
        r = fn.run("MAC", {"b": "butce"})
        self.assertEqual(kutular(r)["12 aylık denge"][1][:3], "Kas")
        self.assertEqual([(x["as_of"], x["note"]) for x in r["src"] if x["src"] == "TCMB EVDS"], [(None, "Kas 2026")])

    def test_birim_sutunu(self):
        seri_koy(MEVYP=[(20261211, 260000), (20261218, 260070)], MEVTL=[(20261211, 21.3e9), (20261218, 21.35e9)], USCPI_Y=[(20260901, 3.7), (20261101, 3.7)])
        self.assertEqual([F.satir(k)["br"] for k in ("MEVYP", "MEVTL")], ["dolar", "TL"])

    def test_arada_olmayan_ay(self):
        x = gunler(202501, 23)
        x.remove(20260901)
        seri_koy(USSENT=[(g, 50.0 + i) for i, g in enumerate(x)])
        self.assertNotIn("n", F.satir("USSENT")["p"])
        mdb.ex("DELETE FROM obs WHERE d=20261001")
        M._bellek.clear()
        self.assertEqual(F.satir("USSENT")["p"]["n"], "Ağu 2026 değeri; arada değer yok")

    def test_ham_abd_endeksi_soylenir(self):
        for k, f in (("USCPI", "CPIAUCNS"), ("USCORE", "CPILFENS")):
            s = series.info(k)
            self.assertEqual(s["src"], "fred:" + f)
            self.assertIn("arındırılmamış", s["note"])


class PolitikaFaizi(unittest.TestCase):
    def test_cizgi_kaynagin_son_ayinin_sonunda_biter(self):
        """Kaynak aylık ve ay sonu düzeyi. Kasım 2026'daki %36, 30 Kasım'a kadar çizilir; aralık kararı bilinmediği için sonrası boş kalır."""
        self.addCleanup(sil)
        sil()
        gun = lambda y, m, d: mock.patch.object(cal, "now", lambda: dt.datetime(y, m, d, 12, 0, tzinfo=cal.TZ))
        self.assertEqual(O.politika(), ([], [], ""))
        seri_koy(POLITIKA=[(20260901, 37.0), (20261001, 36.0), (20261101, 36.0)])
        with gun(2026, 12, 27):
            d, v, n = O.politika(20261001)
            self.assertEqual((d, v), ([20261001, 20261101, 20261130], [36.0, 36.0, 36.0]))
            self.assertIn("kaynaktaki son ay Kasım 2026", n)
        with gun(2026, 11, 20):
            self.assertEqual(O.politika(20261101)[:2], ([20261101, 20261120], [36.0, 36.0]))         # içinde olunan ayda bugünü geçmez
        with gun(2026, 11, 1):
            self.assertEqual(O.politika(20261101)[:2], ([20261101], [36.0]))


class Takvim(unittest.TestCase):
    def test_olay_adi(self):
        s = M.sozluk()["olay"]
        for a, b in (("CPI m/m", "TÜFE, aylık"), ("German Prelim CPI m/m", "Almanya: TÜFE, aylık (öncü)"), ("Fed Chair Powell Speaks", "Fed Başkanı Powell: konuşma"), ("MPC Member Pill Speaks", "İngiltere Para Politikası Kurulu üyesi Pill: konuşma")):
            self.assertEqual(M.olay_adi(a, s), (b, True))
        self.assertEqual(M.olay_adi("Unknown Thing q/q", s), ("Unknown Thing q/q", False))      # çevrilemeyen özgün kalır

    def test_olay_sayi(self):
        for a, b in (("213K", (213000, "213 bin", "K")), ("-0.3%", (-0.3, "−%0,3", "%")), ("<0.50%", (0.5, "<%0,50", "%")), ("0-2-7", (None, "0-2-7", "")), ("4.22|2.6", (4.22, "%4,22 · 2,6 kat talep", "%")), ("-48.5B", (-48.5e9, "−48,5 mr", "B")), ("50.1", (50.1, "50,1", "")), ("", (None, "", ""))):
            self.assertEqual(M.olay_sayi(a), b)

    def test_surpriz(self):
        self.assertEqual(M.surpriz("213K", "220K"), (-7000.0, "▼ 7 bin"))
        self.assertEqual(M.surpriz("0.3%", "0.2%")[1], "▲ 0,1 puan")
        self.assertEqual(M.surpriz("50.1", "50.1"), (0.0, "= beklenti"))
        self.assertEqual(M.surpriz("0.3%", "50"), (None, ""))      # birimler farklı
        self.assertEqual(M.surpriz("", "1"), (None, ""))

    def test_olay_yaz(self):
        self.assertEqual([M.olay_yaz(181000, "190K"), M.olay_yaz(-0.04, "0.1%"), M.olay_yaz(-0.35, "0.1%")], ["181K", "0.0%", "-0.4%"])

    def test_donem(self):
        self.assertEqual([M.donem_gunu("Kasım 2026"), M.donem_gunu("III. Çeyrek 2026", "C"), M.donem_gunu("2025", "Y"), M.donem_gunu("Ara.26"), M.donem_gunu("saçma")], [20261101, 20260701, 20250101, 20261201, None])
        for a, b, f, g in (("48- Hafta 2025", "48. hafta 2025", "H", 20251128), ("III. Çeyrek: Temmuz-Eylül, 2025", "III. çeyrek 2025", "C", 20250701), ("2- Çeyrek 2025", "II. çeyrek 2025", "C", 20250401),
                           ("Aralık 2015  \n(IV. Dönem 2015)", "IV. çeyrek 2015", "C", 20151001), ("Kasım 2026", "Kasım 2026", "A", 20261101)):      # yıldan yıla değişen yazımlar
            self.assertEqual((M.donem_adi(a), M.donem_gunu(a, f)), (b, g))
        self.assertEqual([M.tarih_tr("21 Ocak 2027"), M.tarih_tr("Ocak 2027"), M.pazartesi(20261227), M.pazartesi(20261228)], [20270121, None, 20261221, 20261228])

    def test_abd_donemi(self):
        self.assertEqual([M.abd_donem(20261210, "A", 1), M.abd_donem(20270115, "A", 1), M.abd_donem(20261223, "C", -1), M.abd_donem(20270128, "C", -1)], [20261101, 20261201, 20260701, 20261001])
        self.assertEqual([M.abd_donem(20261224, "H", -2), M.abd_donem(20261223, "H", -2), M.abd_donem(20261209, "G", -3)], [20261219, 20261219, 20261210])

    def test_abd_degeri(self):
        x = {"title": "CPI m/m", "ts": 1796900400, "forecast": "0.2%"}      # 10 Aralık 2026
        self.assertEqual(M.abd_deger(x, [20261001, 20261101], [100.0, 100.3]), "0.3%")
        self.assertIsNone(M.abd_deger(x, [20260901, 20261001], [100.0, 100.3]))      # açıklanan ay seride henüz yok
        self.assertIsNone(M.abd_deger(x, [20260901, 20261101], [100.0, 100.3]))      # bir önceki ay yayımlanmamış
        y = dict(x, title="CPI y/y", forecast="3.0%")
        d = [g for g in gunler(202509, 15) if g != 20251001]                         # Ekim 2025 hiç yayımlanmadı
        self.assertEqual(M.abd_deger(y, d, [100.0] * 13 + [103.0]), "3.0%")
        self.assertIsNone(M.abd_deger(dict(y, ts=1794387600), d, [100.0] * 13 + [103.0]))      # 11 Kasım 2026: geçen yılın ekimi yok

    def test_birlestir(self):
        x = {"ts": 1000, "ccy": "USD", "title": "CPI m/m", "actual": "0.3%", "forecast": "0.2%"}
        y = {"ts": 5000, "ccy": "EUR", "title": "PMI", "actual": ""}
        q = M.birlestir([x, y], [{"ts": 1600, "ccy": "USD", "title": "CPI m/m", "actual": "", "forecast": "0.4%"}])
        self.assertEqual(len(q), 2)      # listeden düşen olay silinmez
        z = next(e for e in q if e["ccy"] == "USD")
        self.assertEqual((z["ts"], z["actual"], z["forecast"]), (1600, "0.3%", "0.4%"))      # saat değişti, gerçekleşen boşla ezilmedi

    def test_sozluk_dosyasi(self):
        s = M.sozluk()
        self.assertEqual(len(s["gun"]), len({(d, ad) for d, ad, *_ in s["gun"]}))
        for d, ad, onem, _ in s["gun"]:
            self.assertEqual(tr.ymd(tr.to_date(d)), d)
            self.assertTrue(ad and onem in (1, 2, 3))
        for ad, (kod, t, gec, carpan) in s["abd"].items():
            self.assertRegex(kod, r"^[A-Z0-9]+$")
            self.assertTrue(t in ("a", "y", "f", "d") and -3 <= gec <= 3 and carpan > 0, ad)
        self.assertGreater(len(s["olay"]), 250)
        self.assertTrue(all(a and b for a, b in s["olay"].items()))
        self.assertTrue(all(q["ad"] and q["onem"] in (1, 2, 3) for xs in s["yayin"].values() for q in xs))


class Ulkeler(unittest.TestCase):
    def test_bul(self):
        self.assertEqual([M.ulke_bul(x) for x in ("Brezilya", "bra", "türkiye", "ABD", "Atlantis")], ["BRA", "BRA", "TUR", "USA", None])

    def test_listeler(self):
        for _, ks in M.GRUP.values():
            self.assertFalse([k for k in ks if k not in M.ULKE])
            self.assertEqual(len(ks), len(set(ks)))
        self.assertTrue({"TUR"} <= set(M.EMSAL) & set(M.G20) & set(M.AVRUPA))


    def test_imf_ongorusu(self):
        q = {y: float(y - 2000) for y in range(2020, 2030)}
        with mock.patch.object(cal, "today", lambda: 20260315):
            s = F._yil_cizgi("Türkiye", q, 2021, 2029, 1)
        self.assertEqual((s["d"][0], s["d"][-1], s["fc"]), (20210101, 20290101, 20250101))      # içinde bulunulan yıl da öngörüdür
        self.assertIsNone(F._yil_cizgi("Türkiye", {}, 2021, 2029, 1))

    def test_imf_birimi(self):
        self.assertEqual([F._imf_yaz(i, x) for i, x in (("NGDP_RPCH", 2.74), ("NGDPDPC", 21079.4), ("NGDPD", 1818.2), ("LP", 86.21))], ["%2,7", "21.079 $", "1.818 mr $", "86,2 mn"])
        self.assertEqual([F.yalin(i) for i in ("NGDPDPC", "PPPPC", "NGDPD", "LP", "PCPIPCH")], ["Kişi başı gelir", "Kişi başı, SAGP", "GSYH", "Nüfus", "Enflasyon, ort."])


class Seriler(unittest.TestCase):
    def test_kod_ayirma(self):
        self.assertEqual(S._kodlar("TUFE:y, POLITIKA; FX:USDTRY  TUFE:y"), [("TUFE", "y"), ("POLITIKA", ""), ("FX:USDTRY", "")])

    def test_baslik(self):
        self.assertEqual(S._cumle("BANKA KREDİLERİ EĞİLİM ANKETİ (TCMB)"), "Banka kredileri eğilim anketi (TCMB)")
        self.assertEqual(S._cumle("Kredi Faiz Oranları (Akım)"), "Kredi Faiz Oranları (Akım)")
        self.assertEqual(S._kes("Bankalar, TCMB, Takasbank, MKK, HMB", 20), "Bankalar, TCMB…")

    def test_evds_adi_ve_sirasi(self):
        self.assertEqual([S._ad("GENEL  (Tüketici) (Arşiv) (Arşiv)"), S._ad("Konut (TL) "), S._ad(None)], ["GENEL (Tüketici)", "Konut (TL)", ""])
        x = lambda k, ad, g, a=0: {"code": k, "name": ad, "grup": g, "arsiv": a}
        ss = [x("T.10", "Toplam", "a"), x("T.2", "Araba", "a"), x("E.1", "Kredi Kartları", "e", 1), x("K.3", "Taşıt", "b"), x("K.12", "Bireysel Kredi Kartları", "b")]
        self.assertEqual([s["code"] for s, _ in S._sirala(ss, lambda k: {"name": k}, ["kredi", "karti"])], ["K.12", "K.3", "T.2", "T.10", "E.1"])      # eşleşen grup üstte, arşiv en altta

    def test_yillik(self):
        d = gunler(202511, 13)
        self.assertAlmostEqual(S._yillik([(a, 100.0 + i) for i, a in enumerate(d)], "A"), 12.0)
        self.assertIsNone(S._yillik([(a, -1.0) for a in d], "A"))

    def test_dis_kod(self):
        for k, ok in (("TP.KTF10", True), ("FRED.DGS10", True), ("USDTRY", False), ("TP.X'; DROP TABLE obs", False), ("", False)):
            self.assertEqual(bool(S.DIS_KOD.match(k)), ok)
        with self.assertRaises(UserError):
            S.seri_ekle({"kod": "USDTRY"})
        with self.assertRaises(UserError):
            S.seri_sil({"kod": "TUFE"})

    def test_ekle_kaldir(self):
        r = S.seri_ekle({"kod": "tp.deneme.1", "ad": "Deneme (TL, %)", "f": "A"})
        self.assertIn("Deneme", r["msg"])
        self.assertEqual([x["id"] for x in S._kayitli()], ["TP.DENEME.1"])
        series.register("TP.ESKI.1", "Programın bir ara kullandığı seri", "C", "endeks", "Büyüme")      # kullanıcı eklemedi: listede yeri yok
        self.assertEqual([x["id"] for x in S._kayitli()], ["TP.DENEME.1"])
        S.seri_sil({"kod": "TP.DENEME.1"})
        self.assertEqual(S._kayitli(), [])


class Komut(unittest.TestCase):
    def ayir(self, t):
        c = SimpleNamespace(args=t.split())
        return FR._tutar_gun(c) + (c.args,)

    def test_tutar_ve_tarih(self):
        self.assertEqual(self.ayir("10000 01.01.2020"), (10000, 20200101, []))
        self.assertEqual(self.ayir("10.000 2015"), (10000, 20150101, []))
        self.assertEqual(self.ayir("06.2018 yıllar"), (None, 20180601, ["yıllar"]))
        self.assertEqual(self.ayir("5"), (None, None, ["5"]))      # tek başına 1, 3, 5, 10 grafik süresidir
        with self.assertRaises(UserError):
            self.ayir("32.13.2020")


class BosDepo(unittest.TestCase):
    """Veri inmemişken hiçbir ekran beklenmeyen hata vermemeli."""

    def test_ekranlar(self):
        for x in ("MAC", "MAC b=enf", "MAC b=faiz", "MAC b=rezerv", "MAC b=dis", "MAC b=buyume", "MAC b=kredi", "MAC b=butce", "MAC b=dunya", "MAC TUFE.Y", "MAC REZSH", "MAC beklenti", "MAC dış", "MAC kredi", "MAC abd", "ECO", "ECO TRY", "ECO 15.01.2024", "ECO 45.13.2024", "ECO 1999-01-01", "ECST", "ECST kıyas", "ECST Atlantis",
                  "ECFC", "ECFC v=a", "ECFC v=i", "ECFC v=p", "ECFC v=m", "REEL", "REEL u=DE", "REEL e=USD m=100", "REEL v=y", "SERI", "SERI TUFE USDTRY", "SERI TP.YOK", "EVDS", "EVDS kredi"):
            k, _, a = x.partition(" ")
            r = fn.run(k, {"a": a})
            if "error" in r:
                self.assertIn(r["error"]["kind"], ("bos", "kullanici", "kaynak"), f"{x}: {r['error']}")
                self.assertTrue(re.search(r"\w", r["error"]["msg"]), x)

    def test_takma_adlar(self):
        for a, k in (("MAKRO", "MAC"), ("EKOTAKVIM", "ECO"), ("BEKLENTI", "ECFC"), ("FRED", "SERI"), ("ALIMGUCU", "REEL")):
            self.assertEqual(fn.lookup(a).code, k)


if __name__ == "__main__":
    unittest.main()

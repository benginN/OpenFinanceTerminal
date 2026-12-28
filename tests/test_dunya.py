"""Dünya ekranlarının hesapları: getiri ve dolar çevrimi, vadeli kur, gram altın, CFTC pozisyonları, haber birleştirme. Beklenen sayılar elle bulunmuştur."""
import datetime as dt
import json
import math
import unittest
from unittest import mock

from bt import fn
from bt.core import cal, db
from bt.core.db import mdb
from bt.model import bars, dunya as D, haber as M, haberad, inst, quotes

db.init()
fn.load_all()
from bt.fn import dunya as F, haber as H        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)


def hafta(n, bas=dt.date(2021, 1, 5)):
    """Ardışık n salı."""
    return [int((bas + dt.timedelta(days=7 * i)).strftime("%Y%m%d")) for i in range(n)]


def an(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=cal.TZ).timestamp()


def haber(s, title, name="A", url=None):
    return {"ts": an(s), "title": title, "name": name, "url": url or f"https://x.test/{name}/{abs(hash((s, title)))}", "src": "aa", "lang": "tr"}


class Getiri(unittest.TestCase):
    d = [20251231, 20260227, 20260330, 20260331]
    c = [100.0, 120.0, 140.0, 150.0]

    def test_donem(self):
        r = D.periods(self.d, self.c)
        self.assertAlmostEqual(r["ytd"], 50)
        self.assertAlmostEqual(r["m1"], 25)                       # bir ay öncesi 28 Şubat; kapanış 27 Şubat'ın
        self.assertAlmostEqual(r["d1"], 100 * (150 / 140 - 1))
        self.assertNotIn("y1", r)                                # o tarihte kayıt yok: boş, sıfır değil
        self.assertNotIn("w1", r)                                # en yakın kayıt 25 gün geride
        self.assertEqual(D.base_day(self.d, "ytd"), 20251231)

    def test_dolar(self):
        kur = {20251231: 0.025, 20260227: 0.024, 20260330: 0.0205, 20260331: 0.02}
        self.assertAlmostEqual(D.periods(self.d, self.c, kur.get)["ytd"], 20)      # 150·0,02 / 100·0,025
        self.assertNotIn("ytd", D.periods(self.d, self.c, lambda g: None if g == 20251231 else 0.02))

    def test_faiz_farki(self):
        self.assertAlmostEqual(D.periods(self.d, [4.0, 4.1, 4.2, 4.5], diff=True)["ytd"], 0.5)

    def test_sira(self):
        v = {"a": 3.0, "b": 1.0, "c": None, "d": 2.0}
        self.assertEqual(D.rank(v, "d"), (2, 3))
        self.assertEqual(D.rank(v, "c"), (None, 3))

    def test_tek_gunluk_sicrama(self):
        self.assertEqual(D.despike([10, 10.1, 10.2, 14, 10.3, 10.4, 10.5])[3], (10.2 + 10.3) / 2)
        kalici = [10, 10.1, 10.2, 14, 14.1, 14.2, 14.3]
        self.assertEqual(D.despike(kalici), kalici)
        self.assertEqual(D.despike([1.0, None, 1.0, 1.0]), [1.0, None, 1.0, 1.0])
        self.assertEqual(D.smooth([1, 1, 9, 1, 1], 3), [1, 1, 1, 1, 1])


class GunlukCevrim(unittest.TestCase):
    """Borsa cuma (18 Aralık) kapanmış, kur pazartesiye geçmiş: pazartesinin kuru cumanın getirisine karışmamalı."""
    kur = {20261216: 0.04, 20261217: 0.05, 20261218: 0.04, 20261221: 0.02}.get
    q = {"px": 110.0, "prev": 100.0, "d": 20261218}

    def test_iki_kapanis_kendi_gununun_kuruyla(self):
        g = lambda d, c, **kw: D.daily(dict(self.q, **kw), self.kur, d, c)
        self.assertAlmostEqual(g([20261217, 20261218], [100.0, 110.0]), -12)            # 110·0,04 ÷ 100·0,05
        self.assertAlmostEqual(g([20261217], [100.0]), -12)                               # günün mumu daha gelmemiş
        self.assertAlmostEqual(g([20261216], [95.0]), -12)                                # önceki seansın mumu da gelmemiş: bir önceki iş günü
        self.assertAlmostEqual(g([20261216], [100.0]), 10)                                # arada tatil var: önceki kapanış çarşambanın, 110·0,04 ÷ 100·0,04
        self.assertAlmostEqual(g([], []), -12)
        self.assertIsNone(g([20261217], [100.0], prev=None))
        self.assertIsNone(D.daily(self.q, lambda d: None, [20261217], [100.0]))           # kur yoksa boş, yerel getiri değil

    def test_hesaplanan_sembol_ayni_sayiyi_verir(self):
        """BIST 100 (dolar) kotasyonunun günlük değişimi WEI'deki dolar getirisiyle aynı olmalı."""
        for t in ("inst", "bars", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        inst.clear()
        inst.upsert([{"kind": k, "code": c, "name": c, "ccy": y, "meta": {"src": s} if s else {}} for k, c, y, s in (("IDX", "XU100", "TRY", ""), ("FX", "USDTRY", "TRY", "TRY="), ("W", "XU100USD", "USD", "=XU100/USDTRY"))])
        mum = lambda s, *xs: bars.put(s, [(d, None, None, None, c, None, None) for d, c in xs], "cnbc")
        mum("IDX:XU100", (20261217, 10000.0), (20261218, 11000.0))
        mum("FX:USDTRY", (20261216, 48.0), (20261217, 50.0), (20261218, 55.0))
        for ld, px, prev in ((20261221, 60.0, 55.0), (20261218, 55.0, 50.0), (20261222, 61.0, 60.0)):      # kur pazartesiye geçmiş, aynı gün, iki gün ileride
            mdb.ex("DELETE FROM quotes")
            mdb.ex("INSERT INTO quotes(sym,px,prev,ts,fetched,src,delay,extra) VALUES('FX:USDTRY',?,?,?,?,'CNBC',0,?)", px, prev, an("2026-12-21 09:00"), an("2026-12-21 09:00"), json.dumps({"ld": ld}))
            q = quotes.get("W:XU100USD")
            self.assertEqual((q["px"], q["prev"], q["d"]), (200.0, 200.0, 20261218), ld)                      # 11.000 ÷ 55 ve 10.000 ÷ 50
        D._mem.clear()
        self.assertAlmostEqual(F._donem(quotes.get("IDX:XU100"), "USD")["d1"], 0)
        for t in ("inst", "bars", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        inst.clear()
        D._mem.clear()


class CftcDeposu(unittest.TestCase):
    def test_yeni_raporlar_eskilere_eklenir(self):
        r = lambda d, n: {"d": d, "oi": 100.0, "nc_long": n, "nc_short": 1.0, "c_long": 2.0, "c_short": 3.0, "nr_long": 4.0, "nr_short": 5.0}
        istek = []

        def al(since):
            istek.append(since)
            return {"GOLD": [r(20261215, 60.0), r(20261221, 70.0)]} if len(istek) > 1 else {"GOLD": [r(x, 50.0) for x in hafta(300)] + [r(20261215, 55.0)]}
        mdb.ex("DELETE FROM kv WHERE k='cot:all'")
        with mock.patch.object(D.world, "COT", {"GOLD": ("088691", "Altın")}), mock.patch.object(D.world, "cot_all", al):
            D.cache.write("cot:all", D.cot_all())
            v = D.cot_all()["GOLD"]
        self.assertEqual(istek[0], 20181201)
        self.assertGreater(istek[1], 20200101)                       # ikinci kez yalnız son raporlar
        self.assertEqual((len(v["d"]), v["d"][-2:], v["nc_long"][-2:]), (302, [20261215, 20261221], [60, 70]))      # düzeltilen rapor eskisinin yerine geçer
        mdb.ex("DELETE FROM kv WHERE k='cot:all'")


class Kur(unittest.TestCase):
    def test_vadeli(self):
        self.assertAlmostEqual(D.forward(50, 40, 4, 365), 50 * 1.4 / 1.04)
        self.assertAlmostEqual(D.implied_rate(50, D.forward(50, 40, 4, 90), 4, 90), 40)
        self.assertIsNone(D.implied_rate(50, 51, 4, 0))
        self.assertAlmostEqual(D.overnight(36.5), (1.001 ** 365 - 1) * 100)

    def test_birikim(self):
        d, v = [20260102, 20260105, 20260106], [36.5, 36.5, 73.0]              # cuma, pazartesi, salı
        elle = 1.003 * 1.001 * 1.002                                          # hafta sonu üç gün tek faizle
        self.assertAlmostEqual(D.accrue(d, v, 20260102, 20260107), elle)
        f = D.accrual(d, v)
        self.assertAlmostEqual(f(20260107) / f(20260102), elle)
        self.assertIsNone(f(20260101))
        self.assertIsNone(D.accrue(d, v, 20251201, 20260105))

    def test_gram_altin(self):
        x = D.gold_split(2000, 40, 3000, 50)
        self.assertAlmostEqual(x["g0"], 80000 / 31.1034768)
        for k, b in (("gram", 87.5), ("oz", 50), ("fx", 25), ("both", 12.5)):
            self.assertAlmostEqual(x[k], b)
        self.assertAlmostEqual(x["tl_oz"] + x["tl_fx"] + x["tl_both"], x["tl"])
        self.assertAlmostEqual(x["share"], 100 * math.log(1.25) / math.log(1.875))
        self.assertIsNone(D.gold_split(2000, 40, 1800, 50)["share"])            # ters yönde: pay anlamsız


class Hesaplayici(unittest.TestCase):
    def test_noktali_ve_virgullu_tutar(self):
        def sil():
            for t in ("inst", "bars", "quotes"):
                mdb.ex(f"DELETE FROM {t}")
            inst.clear()
            D._mem.clear()
        self.addCleanup(sil)
        sil()
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 24, 20, 0, tzinfo=cal.TZ)):
            inst.load_world()
            bars.put("FX:USDTRY", [(20261223, None, None, None, 51.0, None, None), (20261224, None, None, None, 51.5, None, None)], "cnbc")
            for p, n in (({"n": "1.5"}, 1.5), ({"n": "1,5"}, 1.5), ({"n": "250.75"}, 250.75), ({"n": "250,75"}, 250.75), ({"n": "1.500"}, 1500), ({"n": "1.234,56"}, 1234.56), ({"a": "250.75 USD TRY"}, 250.75), ({"a": "1.5 USD TRY"}, 1.5)):
                with self.subTest(p):
                    r = fn.run("FX", dict({"t": "hesap"}, **p))
                    self.assertAlmostEqual(next(b for b in r["blocks"] if b["t"] == "tiles")["items"][0]["v"], n * 51.5)


class Egri(unittest.TestCase):
    def test_ara_deger(self):
        self.assertAlmostEqual(D.point([(2, 4.0), (10, 5.0)], 6), 4.5)
        self.assertIsNone(D.point([(2, 4.0), (10, 5.0)], 20))                  # eğrinin çok ötesi uydurulmaz
        self.assertIsNone(D.point([], 5))

    def test_bicim(self):
        self.assertEqual(F._bicim(2, 1), "Eğri belirgin biçimde değişmedi")
        self.assertEqual(F._bicim(20, 22), "Eğri paralel kaydı")
        self.assertEqual(F._bicim(-10, 15), "Eğri dikleşti: kısa vadede faiz düştü, uzun vadede yükseldi")
        self.assertEqual(F._bicim(40, 10), "Eğri yataylaştı: kısa vadede faiz daha çok yükseldi")
        self.assertEqual(F._bicim(-10, -40), "Eğri yataylaştı: uzun vadede faiz daha çok düştü")


    def test_egim_tablodaki_iki_sayinin_farkidir(self):
        """İtalya'da 2 yıllığın son günü 10 yıllığınkinden bir gün yeniydi: 4,33 ile 3,40 yan yana dururken eğim 92,4 yazıyordu."""
        H = {"L": ([20261223, 20261224], [4.31, 4.3291]), "S": ([20261223, 20261224, 20261225], [3.40, 3.4051, 3.3981])}
        self.assertEqual(F._fark(H["L"], H["S"])[0], [20261223, 20261224, 20261225])
        with mock.patch.object(F, "_faizler", lambda: {"IT": {"ad": "İtalya", "grp": "Avrupa", "v": {2: "S", 10: "L"}}}), mock.patch.object(D, "closes", lambda s, *a, **k: H[s]):
            r = F._ulke_egim({})["rows"][0]
        self.assertAlmostEqual(r["e"], (r["l"] - r["s"]) * 100)
        self.assertAlmostEqual(r["e"], 93.1)
        x = F._fark(([20261223, 20261225], [4.31, 4.33]), ([20261223, 20261224], [3.40, 3.41]))      # tersi: uzun vade yeni
        self.assertEqual((x[0], [round(v, 6) for v in x[1]]), ([20261223, 20261225], [91.0, 92.0]))
        self.assertEqual(F._fark(([], []), H["S"]), ([], []))


class Sayilar(unittest.TestCase):
    def test_kume_sayisi_yalniz_verisi_olanlar(self):
        ks, tam = ["a", "b", "c"], {(s, k) for s in "abc" for k, _ in F.DON}
        self.assertEqual(F._adet("Amerika", ks, lambda s, k: (s, k) in tam), "Amerika (3)")
        self.assertEqual(F._adet("Amerika", ks, lambda s, k: s != "c"), "Amerika (2)")
        self.assertEqual(F._adet("Değerli metal", ks, lambda s, k: s != "c" or k == "d1"), "Değerli metal (2–3)")      # yalnız günlük değeri olan

    def test_oran_degisimi_takvim_ayiyla(self):
        d = [20251224, 20260625, 20261124, 20261125, 20261126, 20261225]
        v = [50.0, 60.0, 79.0, 80.0, 81.0, 100.0]
        self.assertAlmostEqual(F._oncesi(d, v, "y1"), 100)                               # 25 Aralık 2025'in kaydı yok, bir önceki gün esas
        self.assertAlmostEqual(F._oncesi(d, v, "m1"), 25)                                # bir ay öncesi 25 Kasım
        self.assertIsNone(F._oncesi(d, [-1.0, 2.0, 3.0, -3.0, 3.0, 4.0], "m1"))          # Brent − WTI eksiye düşebilir


class Ekranlar(unittest.TestCase):
    """Dünya kataloğu, birkaç kapanış ve kotasyonla WEI ve WB."""
    TS = "2026-12-24 23:30"

    def setUp(self):
        self.sil()
        self.addCleanup(self.sil)
        inst.load_world()
        inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}, {"kind": "IDX", "code": "XU030", "name": "BIST 30", "ccy": "TRY"}])
        for s, a, b in (("IDX:XU100", 10000.0, 11000.0), ("FX:USDTRY", 50.0, 55.0), ("W:SPX", 7000.0, 7070.0), ("W:DAX", 26000.0, 25740.0), ("FX:EURUSD", 1.10, 1.10)):
            bars.put(s, [(d, None, None, None, c, None, None) for d, c in ((20261223, a), (20261224, b))], "cnbc")
        for s, px, prev in (("US10Y", 5.028, 5.031), ("US2Y", 4.855, 4.855), ("DE10Y", 3.262, 3.250), ("DE2Y", 3.099, 3.099), ("IT10Y", 4.329, 4.309)):
            self.kot("RT:" + s, px, prev)

    def sil(self):
        for t in ("inst", "bars", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        for x in (inst, D._mem):
            x.clear()

    def kot(self, s, px, prev):
        mdb.ex("INSERT INTO quotes(sym,px,prev,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,'CNBC',0,?)", s, px, prev, an(self.TS), an(self.TS), json.dumps({"ld": 20261224}))

    def test_dolar_gorunumunde_bist_iki_ayri_kutu(self):
        """BIST 100 lirayla %10, dolarla %0; dolar görünümünde ilk kutu dolar getirisini yineliyordu."""
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 24, 23, 45, tzinfo=cal.TZ)):
            for p, ad in (({}, "BIST 100"), ({"ccy": "usd"}, "BIST 100, TL")):
                r = fn.run("WEI", p)
                self.assertNotIn("error", r)
                k = {x["k"]: x for x in r["blocks"][0]["items"]}
                self.assertAlmostEqual(k[ad]["v"], 10)
                self.assertAlmostEqual(k["BIST 100, dolar"]["v"], 0)
                self.assertEqual((k[ad]["s"], k["BIST 100, dolar"]["s"]), (("yerel parayla " if p else "") + "3 borsada 1. sıra", "3 borsada 2. sıra"))

    def test_ulke_tablosunda_birim_baslikta(self):
        """Hücrede birim yazmaz ama sütunun birimi baz puan kalır (CSV başlığı); yarım baz puanın altı renksiz sıfırdır, ötekiler yuvarlanmadan gider."""
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 24, 23, 45, tzinfo=cal.TZ)):
            r = fn.run("WB", {})
        self.assertNotIn("error", r)
        t = next(b for b in r["blocks"] if b["t"] == "table")
        self.assertIn("baz puan", t["title"])
        self.assertEqual({c["f"] for c in t["cols"] if c["id"] in ("d1", "w1", "y1", "sl", "us", "de")}, {"bp"})
        s = {x["u"]["v"]: x for x in t["rows"]}
        self.assertEqual({k: s["ABD"][k] for k in ("d1", "w1", "us")}, {"d1": {"v": 0, "f": "chg"}, "w1": None, "us": None})
        self.assertAlmostEqual(s["Almanya"]["d1"]["v"], 1.2)
        self.assertAlmostEqual(s["İtalya"]["de"]["v"], 106.7)
        self.assertAlmostEqual(s["ABD"]["sl"]["v"], 17.3)


class Cot(unittest.TestCase):
    @staticmethod
    def satir(d, net, oi=200000):
        return {"d": d, "nc_long": 100000 + net, "nc_short": 100000, "c_long": 50000, "c_short": 50000 + net, "nr_long": 10, "nr_short": 5, "oi": oi}

    def test_haftada_iki_rapor(self):
        rs = [self.satir(d, 1000 * i) for i, d in enumerate(hafta(60, dt.date(2025, 1, 7)))]
        self.assertEqual(rs[-1]["d"], 20260224)
        rs.append(self.satir(20260227, 70000))                               # aynı haftanın ikinci raporu
        x = D.cot_stats(rs)
        self.assertEqual((x["net"], x["prev_d"], x["chg"]), (70000, 20260217, 12000))    # üç gün önceki değil, on gün önceki rapora göre
        self.assertEqual(x["n"], 60)                                         # haftada tek kayıt
        self.assertAlmostEqual(x["oi_pct"], 35)
        self.assertAlmostEqual(x["pct"], 100 * 59.5 / 60)
        self.assertEqual((x["hi_d"], x["lo_d"]), (20260227, 20250107))
        self.assertEqual((x["com"], x["small"]), (-70000, 5))
        self.assertIsNone(D.cot_stats(rs[:5]))

    def test_carsambadan_pazartesiye_hafta_sayilmaz(self):
        rs = [self.satir(d, 1000 * i) for i, d in enumerate(hafta(20, dt.date(2026, 7, 27)) + [20261214, 20261216, 20261221])]      # pazartesi, çarşamba, pazartesi
        x = D.cot_stats(rs)
        self.assertEqual((x["d"], x["prev_d"], x["chg"]), (20261221, 20261214, 2000))      # 16 Aralık'a beş gün, ama üç iş günü var
        x = D.cot_stats(rs[:-1])
        self.assertEqual((x["d"], x["prev_d"]), (20261216, 20261207))

    def test_uc_sonrasi(self):
        wd = hafta(250)
        wv = [50 + i % 2 for i in range(250)]
        wv[200] = wv[202] = 100                                              # iki hafta arayla iki uç: tek olay
        wv[230] = 0
        wv[249] = 0                                                         # sonrasındaki süre dolmadı
        r = D.after_extreme(wd, wv, lambda t: 100.0 if t <= wd[200] else 110.0)
        self.assertEqual((r["hi"]["n"], r["hi"]["ev"][0][0]), (1, wd[200]))
        self.assertAlmostEqual(r["hi"][28], 10)
        self.assertEqual((r["lo"]["n"], r["lo"][28]), (2, 0))
        self.assertIsNone(r["lo"]["ev"][1][1][28])
        self.assertAlmostEqual(D.after_extreme(wd, wv, lambda t: 4.0 if t <= wd[200] else 4.25, diff=True)["hi"][28], 25)      # baz puan


class HaberKumesi(unittest.TestCase):
    diger = ["Avrupa borsaları günü karışık tamamladı", "Otomobil ihracatı kasımda rekor kırdı", "Konut satışlarında yüzde 12 artış", "Fed tutanakları yayımlandı", "Brent petrolün varili 60 doların altında",
             "Turizm geliri beklentiyi aştı", "Hazine iki tahvil ihalesi düzenledi", "Altın üretiminde yeni dönem", "Buğday rekoltesi düştü", "Enerji faturalarına destek geldi"]

    def kume(self, *xs):
        v = list(xs) + [haber("2026-12-24 10:00", t, "Z") for t in self.diger]
        g = D.cluster(v)
        self.assertEqual(sorted(i for k in g for i in k), list(range(len(v))))       # hiçbir haber kaybolmaz, iki kez çıkmaz
        return [sorted(i for i in k if i < len(xs)) for k in g if any(i < len(xs) for i in k)]

    def test_ayni_olay(self):
        g = self.kume(haber("2026-12-24 21:40", "BDDK'dan kredi kartı limitlerine yeni düzenleme", "A"), haber("2026-12-24 21:50", "BDDK kredi kartı limitlerinde düzenleme yaptı", "B"), haber("2026-12-24 22:10", "BDDK'dan kredi kartı limitleri için düzenleme", "C"), haber("2026-12-24 20:00", "BDDK bankacılık sektörü bülteni yayımlandı", "D"))
        self.assertEqual(sorted(g), [[0, 1, 2], [3]])

    def test_yon_ve_gun(self):
        self.assertEqual(len(self.kume(haber("2026-12-24 10:05", "Borsa güne yükselişle başladı"), haber("2026-12-24 10:06", "Borsa güne düşüşle başladı", "B"))), 2)
        self.assertEqual(len(self.kume(haber("2026-12-24 18:20", "Borsa günü yükselişle tamamladı"), haber("2026-12-23 18:20", "Borsa günü yükselişle tamamladı", "B"))), 2)
        self.assertEqual(len(self.kume(haber("2026-12-24 18:20", "Borsa günü yükselişle tamamladı"), haber("2026-12-24 18:25", "Borsa günü yükselişle tamamladı", "B"))), 1)

    def test_baslik(self):
        self.assertEqual(D.headline(["Kartlarda sürpriz karar!", "BDDK'dan kredi kartı limitlerine yeni düzenleme", "BDDK kredi kartı limitlerine düzenleme getirdi"]), 1)

    def test_birikim(self):
        now = an("2026-12-25 05:00")
        eski = {}
        a, b = haber("2026-12-24 10:00", "bir"), haber("2026-12-10 10:00", "çok eski")
        c = dict(haber("2026-12-25 04:00", "ileri saatli"), ts=now + 7200)
        self.assertTrue(D.merge_news(eski, [a, b, c, dict(a, url="u2", ts=None)], now))
        self.assertEqual(sorted(x["title"] for x in eski.values()), ["bir", "ileri saatli"])
        self.assertEqual(max(x["ts"] for x in eski.values()), now)
        self.assertFalse(D.merge_news(eski, [a], now))                        # yeni bir şey yok: diske yazılmaz
        self.assertTrue(D.merge_news(eski, [], now + 11 * 86400))
        self.assertEqual(eski, {})


class HaberEkrani(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mdb.many("INSERT OR IGNORE INTO inst(sym,kind,code,name,ccy,active) VALUES(?,?,?,?,?,?)",
                 [(f"EQ:{k}", "EQ", k, a, "TRY", 1) for k, a in (("THYAO", "Türk Hava Yolları"), ("YKBNK", "Yapı ve Kredi Bankası"), ("AKSEN", "Aksa Enerji Üretim"), ("ASTOR", "Astor Enerji"), ("NETGL", "Net Global"), ("BIMAS", "BİM Birleşik Mağazalar A.Ş."))])
        haberad._soz["v"] = -1                                               # adlar sözlüğü yeniden kurulur

    def test_ad(self):
        self.assertEqual(haberad.kisa("BİM Birleşik Mağazalar A.Ş."), "BİM Birleşik Mağazalar")
        self.assertEqual(haberad.kisa("Net Global (NETGL)"), "Net Global")

    def test_sembol_bulma(self):
        for baslik, beklenen in (("THY’nin yeni uçağı geldi", ["EQ:THYAO"]), ("Türk Hava Yolları'ndan açıklama", ["EQ:THYAO"]), ("Yapı Kredi yeşil tahvil ihraç etti", ["EQ:YKBNK"]), ("ASTOR hissesinde tavan", ["EQ:ASTOR"]),
                                 ("Borsa İstanbul'dan NETGL hissesine tedbir", ["EQ:NETGL"]), ("Borsa İstanbul günü ekside kapattı", ["IDX:XU100"]), ("Bim bam bom", []), ("BİM'den yeni mağaza", ["EQ:BIMAS"]), ("Yapı ruhsatlarında artış", [])):
            self.assertEqual(haberad.semboller(baslik), beklenen, baslik)

    def test_kaynak_adi(self):
        self.assertEqual([M.yayin(x) for x in ("Bloomberght", "Anadolu Ajansı", "https://www.ornek.com/", "Foreks.com")], ["Bloomberg HT", "AA", "ornek.com", "Foreks.com"])

    def test_tepki_gunu(self):
        d = [20261223, 20261224, 20261228]
        self.assertEqual(M.tepki_gunu(an("2026-12-23 17:59"), d), 0)
        self.assertEqual(M.tepki_gunu(an("2026-12-23 18:00"), d), 1)          # kapanıştan sonra: ertesi gün
        self.assertEqual(M.tepki_gunu(an("2026-12-23 22:00"), d, 24), 0)      # ABD borsası o saatte açık
        self.assertEqual(M.tepki_gunu(an("2026-12-26 12:00"), d), 2)          # hafta sonu: pazartesi
        self.assertIsNone(M.tepki_gunu(an("2026-12-29 12:00"), d))            # fiyatı henüz yok

    def test_tekrar_eden_bildirim(self):
        x = [{"ts": an(f"2026-12-23 1{i}:00"), "title": "Devre kesici", "tag": "Duyuru", "sym": "NETGL"} for i in range(4)] + [{"ts": an("2026-12-22 10:00"), "title": "Devre kesici", "tag": "", "sym": "NETGL"}]
        self.assertEqual([y["tag"] for y in H._sikistir(x)], ["Duyuru · o gün 4 kez", ""])


class BosDepo(unittest.TestCase):
    """Klasör yeni kopyalandığında, hiç veri ve internet yokken ekranlar çökmez; neyin eksik olduğunu söyler."""
    def test_ekranlar(self):
        dene = [(a, {}) for a in ("WEI", "FX", "EMT", "KRP", "WB", "GC", "COT", "N")]
        dene += [("WEI", {"ccy": "usd"}), ("N", {"a": "kredi"}), ("N", {"a": "THYAO"}), ("GC", {"a": "TL"}), ("GC", {"a": "eurobond"}), ("GC", {"a": "almanya"})]
        dene += [("FX", {"t": t}) for t in ("ozet", "matris", "gelisen", "resmi", "reel", "vadeli", "hesap")] + [("EMT", {"t": t}) for t in ("ozet", "altin", "oran")]
        for a, q in dene:
            with self.subTest(ekran=a, **q):
                r = fn.run(a, q)
                self.assertNotEqual((r.get("error") or {}).get("kind"), "hata", (r.get("error") or {}).get("detail"))
                self.assertTrue(r.get("error") or r.get("blocks"))


if __name__ == "__main__":
    unittest.main()

"""Gerçekte ne kazandım: ülkelerin fiyat düzeyi, fiyat → temettü → kur → enflasyon zinciri, kayan dönemler, aylık birikim, REEL'in cümleleri ve COMP'un ülkeye bağlı satırları.
Beklenen sayılar elle bulunmuştur; kaynak ve ağ kullanılmaz."""
import unittest
from unittest import mock

from bt import dil, fn
from bt.core import cache, cal, settings
from bt.core.db import mdb
from bt.core.errors import UserError
from bt.model import bars, dunya, inst, makro as M, reel as R, ulke as K
from tests.sahte import Dunya, gunler, hisse

fn.load_all()
from bt.fn import _ortak as O, reel as F        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)

AY = [y * 100 + m for y in range(2010, 2027) for m in range(1, 13) if y * 100 + m <= 202611]


def bloklar(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from bloklar(v)
    elif isinstance(x, list):
        for v in x:
            yield from bloklar(v)


def gecmis(sym, by, src="yahoo"):
    bars.put(sym, [(d, None, None, None, c, None, None) for d, c in sorted(by.items())], src)
    bars._mark(sym)


def sozler(r):
    return [b["text"] for b in bloklar(r["blocks"]) if b.get("t") == "note"]


class Duzey(unittest.TestCase):
    """Aylık endeks ile IMF'nin yıl sonu enflasyonunun birleşmesi"""

    def test_oncesi_yil_sonu_enflasyonundan(self):
        ay = {202000 + m: 100.0 + m for m in range(1, 13)}
        ix, var = R._uzat(ay, {2020: 12.0, 2019: 10.0, 2018: 5.0, 2016: 3.0}, 202102)
        self.assertTrue(var)
        self.assertAlmostEqual(ix[201912], 112 / 1.12)
        self.assertAlmostEqual(ix[201812], 112 / 1.12 / 1.10)
        self.assertAlmostEqual(ix[201712], 112 / 1.12 / 1.10 / 1.05)
        self.assertNotIn(201612, ix)                                       # 2017'nin enflasyonu yok: zincir orada durur
        self.assertEqual({k: ix[k] for k in ay}, ay)                       # ülkenin kendi ayları değişmez

    def test_yayimlanan_aralik_korunur(self):
        """Aylık seri 2019 aralığını kapsıyorsa IMF'nin yuvarlak oranı onun yerine geçmez."""
        ix, _ = R._uzat({201912: 50.0, 202012: 55.0, 202101: 56.0}, {2020: 99.0, 2019: 25.0}, 202102)
        self.assertEqual((ix[201912], ix[202012]), (50.0, 55.0))
        self.assertAlmostEqual(ix[201812], 40.0)

    def test_aylik_serisi_olmayan_ulke(self):
        """Arjantin, Avustralya: düzey yalnız yıl sonu oranlarından, bu yılın ve gelecek yılın tahminiyle; ara aylar geometrik."""
        ix, var = R._uzat({}, {2027: 10.0, 2026: 20.0, 2025: 50.0, 2024: 100.0}, 202612)
        self.assertFalse(var)
        self.assertEqual(sorted(ix), [202312, 202412, 202512, 202612, 202712])
        self.assertAlmostEqual(ix[202612] / ix[202312], 2 * 1.5 * 1.2)
        self.assertAlmostEqual(M.endeks_at(ix, 202606) / ix[202512], 1.2 ** 0.5)
        self.assertEqual(R._uzat({}, {2024: 5.0}, 202612), ({}, False))    # bu yıla ulaşmıyorsa düzey kurulmaz

    def test_kesilmis_seri_tahminle_surer(self):
        """Katar 2025 Ağustos'ta kalmış: sonrası yıl sonu tahmininden, yaklaşık sayılır."""
        ay = {202412: 100.0, 202508: 101.0}
        ix, var = R._uzat(ay, {2025: 2.0, 2026: 3.0, 2027: 2.0}, 202612)
        self.assertFalse(var)
        self.assertAlmostEqual(ix[202512], 102.0)
        self.assertAlmostEqual(ix[202612], 102.0 * 1.03)
        self.assertEqual(ix[202508], 101.0)

    def test_duzelt(self):
        """İki ayda fiyatlar %10 artmış: baştaki 100 lira bugünkü parayla 110, sondaki aynı kalır; endeksi olmayan gün düşer."""
        f = {20260131: 100.0, 20260228: 105.0, 20260331: 110.0}.get
        with mock.patch.object(R, "olcu", lambda u: R.Olcu(u, {202601: 100.0}, f, 202601, 202603)):
            d, v = R.duzelt(([20251231, 20260131, 20260228, 20260331], [1.0, 100.0, 210.0, 330.0]), "DEU")
            self.assertEqual(R.duzelt(([], []), "DEU"), ([], []))
        self.assertEqual(d, [20260131, 20260228, 20260331])
        for a, b in zip(v, (110.0, 220.0, 330.0)):
            self.assertAlmostEqual(a, b)


class Hesap(unittest.TestCase):
    def test_zincir(self):
        """Fiyat ×1,5; temettüyle ×1,8; kur ×2; fiyatlar ×1,25: elde ×3,6, gerçekte ×2,88."""
        P, T = ([20240102, 20250102, 20260102], [10.0, 12.0, 15.0]), ([20240102, 20250102, 20260102], [9.0, 12.0, 16.2])
        kur, f = {20240102: 1.0, 20250102: 1.5, 20260102: 2.0}.get, {20240102: 80.0, 20250102: 90.0, 20260102: 100.0}.get
        z = R.zincir(P, T, kur, f, 20240102)
        for a, b in ((z.fiyat, 1.5), (z.top, 1.8), (z.ev, 3.6), (z.enf, 1.25), (z.reel, 2.88)):
            self.assertAlmostEqual(a, b)
        self.assertEqual(z.gun, 731)
        self.assertAlmostEqual(z.yil, (2.88 ** (365.25 / 731) - 1) * 100)
        self.assertAlmostEqual(z.R[1][1], 12 / 9 * 1.5 * 80 / 90)
        self.assertAlmostEqual(z.P[1][-1], 1.5)
        self.assertEqual(R.zincir(P, P, kur, f, 20240102).P, ([], []))      # temettüsüz seride yalnız fiyat çizgisi ayrıca üretilmez

    def test_ilk_gozlem_birkac_gun_sonra(self):
        """On yıllık günlük geçmiş tam on yıl öncenin birkaç gün sonrasında başlar: dönem boş kalmaz, ama iki haftadan geç başlayan seri o dönemi doldurmaz."""
        s = ([20161227, 20261224], [100.0, 300.0])
        self.assertEqual(R.bas(s, 20161224), (20161227, 100.0))
        self.assertIsNone(R.bas(s, 20161201))
        self.assertAlmostEqual(R.getiri(s, 20161224, 20261224, lambda d: 1.0)["nom"], 200.0)

    def test_donemler(self):
        """makro.pencereler ile aynı tanım: her ay sonunda başlayan dönemlerin yıllık bileşik gerçek getirisi."""
        ay = [M.ay_ekle(202001, i) for i in range(60)]
        s = ([M.ay_sonu(m) for m in ay], [100 * 1.01 ** i * (1 + (i % 7) / 100) for i in range(60)])
        f = lambda d: 100 * 1.004 ** (ay.index(d // 100))
        q = R.donemler(s, f, 1)
        self.assertEqual((len(q), q[0][0], q[-1][0]), (48, 202001, 202312))
        self.assertAlmostEqual(q[0][1], ((1.01 ** 12 * 1.05 / 1.0) / 1.004 ** 12 - 1) * 100)
        x = R.dagilim(q)
        self.assertEqual((x["n"], x["son"], x["kotu"][1] <= x["med"] <= x["iyi"][1]), (48, q[-1], True))
        self.assertIsNone(R.dagilim(q[:11]))

    def test_plan(self):
        """100 ile başla, bir ay sonra 50 ekle: 10 + 5 pay, son fiyat 20. Tek ödemede fiyat yerinde saymışsa getiri sıfır, enflasyondan sonra eksidir."""
        g = [20250115, 20250215, 20250315, 20260115]
        p = R.plan((g, [10.0, 10.0, 20.0, 20.0]), lambda d: 1.0, 100.0, 50.0, 20250115, 20250315)
        self.assertEqual((p.n, p.yat, p.son, p.v, p.y), (2, 150.0, 300.0, [100.0, 150.0, 300.0], [100.0, 150.0, 150.0]))
        self.assertIsNone(p.yn)                                           # iki aylık dönem yıllığa çevrilmez
        f = {20250115: 100.0, 20250215: 110.0, 20250315: 121.0, 20260115: 121.0}.get
        q = R.plan((g, [10.0] * 4), f, 100.0, 0, 20250115, 20260115)
        self.assertEqual((q.n, q.yat, q.son), (1, 100.0, 100.0))
        self.assertAlmostEqual(q.yatr, 121.0)
        self.assertAlmostEqual(q.yn, 0.0, places=6)
        self.assertAlmostEqual(q.yr, (1 / 1.21 - 1) * 100, places=3)

    def test_politika_faizi_birikimi(self):
        """Yılda %3,65 basit faiz günde on binde birdir; eksi faiz mevduata yansımaz, sıfır sayılır."""
        with mock.patch.object(K, "faiz_seri", lambda u: ([20260131, 20260228], [3.65, -0.5])), mock.patch.object(cal, "today", lambda: 20260331):
            d, v = R.faiz("DEU")
        f = R.ara(d, v)
        self.assertAlmostEqual(f(20260228) / f(20260131), 1.0001 ** 28, delta=1e-5)
        self.assertAlmostEqual(f(20260331) / f(20260228), 1.0)
        self.assertAlmostEqual(f(20260210) / f(20260131), 1.0001 ** 10, delta=1e-6)          # iki kaydın arası
        self.assertIsNone(f(20260101))

    def test_acilis_tutari(self):
        """Aşağı yukarı on bin dolar eden yuvarlak sayı"""
        for x, n in ((1.17, 10000), (0.0064, 1000000), (0.19, 100000), (3.27, 1000), (0.0008, 10000000)):
            with mock.patch.object(dunya, "usd", lambda c, x=x: lambda d: x):
                self.assertEqual(R.tutar("XXX"), n, x)
        self.assertEqual((R.tutar("USD"), R.tutar("TRY")), (10000, 10000))


class Ekran(Dunya):
    """AAPL'ın on yılı üç ülkeden; fiyat, temettü, kur ve enflasyon elle seçilmiş."""

    def setUp(self):
        super().setUp()
        for x in (R._sec, dunya._mem, R._olcu, K._bellek):
            x.clear()
            self.addCleanup(x.clear)
        self.addCleanup(lambda: mdb.ex("DELETE FROM kv WHERE k LIKE 'ulke:%' OR k LIKE 'imf:%'"))
        self.ulke("US")
        # fiyat düzeyi: Almanya on yılda ×1,25, ABD ×1,40
        kur = lambda k: [(m, 100.0 * k ** ((i - AY.index(201612)) / 120)) for i, m in enumerate(AY)]
        cache.write("ulke:endeks", {"n": 2, "v": {"DEU": kur(1.25), "USA": kur(1.40), "GBR": kur(1.3), "JPN": kur(1.1), "IND": kur(1.6), "BRA": kur(1.7)}}, "TCMB EVDS")
        cache.write("ulke:tufe", {"n": 0, "v": {}}, "TCMB EVDS")
        cache.write("ulke:faiz", {"n": 1, "v": {"EURO": [(m, 2.0) for m in AY], "USA": [(m, 2.0) for m in AY]}}, "TCMB EVDS")
        self.G = [d for d in gunler(20261224, 2620) if d >= 20161223]
        n = len(self.G) - 1
        self.yol = lambda a, b: {d: a * (b / a) ** (i / n) for i, d in enumerate(self.G)}
        hisse("US", "AAPL", "Apple Inc.", 6)
        gecmis("US:AAPL", self.yol(100.0, 300.0))
        gecmis("FX:EURUSD", self.yol(1.0, 1.2))

    def ulke(self, k):
        eski = settings.get
        p = mock.patch.object(settings, "get", lambda x: k if x == "ulke" else eski(x))
        p.start()
        self.addCleanup(p.stop)

    def ac(self, s="US:AAPL", **p):
        r = fn.run("REEL", dict({"s": s} if s else {}, **p))
        self.assertIsNone(r.get("error"), r.get("error"))
        return r

    def tablo(self, r, ad):
        return next(b for b in bloklar(r["blocks"]) if b.get("t") == "table" and ad in b["title"])

    def test_dolar_ve_avro(self):
        """10.000 dolar ×3 olur; ABD enflasyonu ×1,40 → 21.429. Almanya'dan bakana dolar avroya karşı 1/1,2 olmuş: ×2,5, enflasyon ×1,25 → tam ×2."""
        a = sozler(self.ac(u="US", y="10"))[0]
        self.assertIn("10 yıl önce yatırılan", a)
        self.assertIn("30.000", a)
        rs = {(x["ad"]["v"] if isinstance(x["ad"], dict) else x["ad"]): x for x in self.tablo(self.ac(u="DE", y="10"), "Adım adım")["rows"]}
        self.assertAlmostEqual(rs["Fiyat"]["p"], 200.0, delta=0.5)
        self.assertAlmostEqual(rs["Kur, USD → EUR"]["p"], (1 / 1.2 - 1) * 100, delta=0.1)
        self.assertAlmostEqual(rs["Enflasyon"]["p"], (1 / 1.25 - 1) * 100, delta=0.3)
        self.assertAlmostEqual(rs["Gerçekte elinde kalan"]["x"], 20000, delta=100)
        self.assertAlmostEqual(sum(x["f"] for k, x in rs.items() if x.get("f") is not None and k != "Gerçekte elinde kalan"), rs["Gerçekte elinde kalan"]["f"], delta=0.01)          # adımların toplamı sonuç

    def test_on_yil_bos_kalmaz(self):
        """Hata: seri tam on yıl öncenin üç gün sonrasında başlayınca on yıllık satır "–" yazıyordu, alttaki dönemler ise doluydu."""
        mdb.ex("DELETE FROM bars WHERE inst=(SELECT id FROM inst WHERE kind='US' AND code='AAPL') AND d<20161228")
        r = self.ac(u="US", y="10")
        self.assertIn("10 yıl önce yatırılan", sozler(r)[0])
        q = next(x for x in self.tablo(r, "Başka ülkedeki")["rows"] if x["c"] == "USD")
        self.assertIsNotNone(q["r10"])

    def test_kisa_gecmis_uyarisi(self):
        mdb.ex("DELETE FROM bars WHERE inst=(SELECT id FROM inst WHERE kind='US' AND code='AAPL') AND d<20200101")
        r = self.ac(u="US", y="10")
        self.assertNotIn("10 yıl önce", sozler(r)[0])
        self.assertIn("eldeki fiyat", " ".join(r["warn"]))

    def test_aylik_ekleme(self):
        r = self.ac(u="US", y="10", n="1000", m="100")
        self.assertIn("her ay", sozler(r)[0])
        self.assertTrue([b for b in bloklar(r["blocks"]) if b.get("t") == "line" and "Her ay ekleyerek" in b["title"]])

    def test_iki_kez_sayilmaz(self):
        """DAX dağıtılan temettüyü kendisi sayar: ayrı temettü adımı ve "yalnız fiyat" çizgisi yoktur; S&P 500'de fiyat endeksi olduğu yazar."""
        gecmis("W:DAX", self.yol(10000.0, 20000.0), "cnbc")
        r = self.ac("W:DAX", u="DE", y="10")
        ad = [x["ad"]["v"] if isinstance(x["ad"], dict) else x["ad"] for x in self.tablo(r, "Adım adım")["rows"]]
        self.assertIn("Fiyat ve temettüler", ad)
        self.assertNotIn("Temettüler", ad)
        self.assertNotIn("Yalnız fiyat, €", [s["name"] for b in bloklar(r["blocks"]) if b.get("t") == "line" for s in b["series"]])
        gecmis("W:SPX", self.yol(2000.0, 6000.0), "cnbc")
        r = self.ac("W:SPX", u="US", y="10")
        self.assertIn("Bu bir fiyat endeksidir", " ".join(b.get("body", "") for b in bloklar(r["blocks"]) if b.get("t") == "text"))
        self.assertIn("(temettü hariç): 10 yıl önce", sozler(r)[0])

    def test_kayip_cumlesi(self):
        """Nominal kazanç, gerçek kayıp: cümle "ama" der; ikisi de kayıpsa demez."""
        gecmis("US:AAPL", self.yol(100.0, 120.0))
        self.assertIn("Ama fiyatlar daha hızlı arttı", sozler(self.ac(u="US", y="10"))[0])
        gecmis("US:AAPL", self.yol(100.0, 60.0))
        dunya._mem.clear(), R._sec.clear()
        self.assertIn("Enflasyonla birlikte", sozler(self.ac(u="US", y="10"))[0])

    def test_kac_baslangic_gecti(self):
        """Düz yükselen fiyatta her başlangıç kazanır, düşende hiçbiri: yüzde yerine "hepsi" ve "hiçbiri" yazar."""
        self.assertIn("başlangıç ayının hepsi enflasyonu geçti", sozler(self.ac(u="US", y="10"))[1])
        gecmis("US:AAPL", self.yol(300.0, 100.0))
        dunya._mem.clear(), R._sec.clear()
        self.assertIn("başlangıç ayının hiçbiri enflasyonu geçemedi", sozler(self.ac(u="US", y="10"))[1])

    def test_ulke_komutla(self):
        """REEL AAPL almanya · REEL AAPL dolar"""
        self.assertIn("Almanya · EUR", self.ac(a="almanya")["sub"])
        self.ulke("DE")
        self.assertIn("EUR", self.ac()["sub"])
        self.assertIn("USD", self.ac(a="dolar")["sub"])

    def test_tarih_sinirlari(self):
        for d, s in (("20270101", "bugünden önce"), ("19300101", "başlıyor")):
            r = fn.run("REEL", {"s": "US:AAPL", "u": "DE", "y": "t", "d": d})
            self.assertIn(s, r["error"]["msg"])

    def test_enflasyon_verisi_yokken(self):
        mdb.ex("DELETE FROM kv WHERE k LIKE 'ulke:%'")
        K._bellek.clear(), R._olcu.clear()
        r = fn.run("REEL", {"u": "FR"})
        self.assertIn("enflasyon verisi henüz alınmadı", r["error"]["msg"])
        self.ulke("FR")
        with self.assertRaises(UserError):
            bars.hist("US:AAPL", ccy="REEL")

    # -- "Reel" birim ve COMP --
    def test_reel_birim_ulkeye_gore(self):
        """GP, HP ve SEAG'ın "Reel"i: kullanıcının parasıyla, kendi enflasyonundan sonra. Son gün değişmez."""
        h = bars.hist("US:AAPL", ccy="REEL")
        f = R.olcu("USA").f
        self.assertAlmostEqual(h["c"][-1], 300.0)
        self.assertAlmostEqual(h["c"][0], 100.0 * f(h["d"][-1]) / f(h["d"][0]))
        self.assertEqual((O.UNIT.get("REEL"), O.units(inst.get("US:AAPL"))[-1]), ("bugünkü $", ("REEL", "Reel")))
        self.ulke("DE")
        h, g = bars.hist("US:AAPL", ccy="REEL"), R.olcu("DEU").f
        self.assertAlmostEqual(h["c"][-1], 250.0)
        self.assertAlmostEqual(h["c"][0], 100.0 * g(h["d"][-1]) / g(h["d"][0]))
        self.assertEqual((O.UNIT.get("REEL"), O.units(inst.get("US:AAPL"))[-1]), ("bugünkü €", ("REEL", "Reel €")))
        self.assertIn("EUR", [x for x, _ in O.units(inst.get("US:AAPL"))])

    def test_comp_satirlari(self):
        """COMP'ta enflasyon ve kısa faiz birimin ülkesinden: dolarda ABD'nin, avroda Almanya'nın. Kendi listesini yazana satır eklenmez, "Enflasyona göre" sütunu yine dolar."""
        gecmis("W:SPX", self.yol(2000.0, 4000.0), "cnbc")
        gecmis("W:DAX", self.yol(10000.0, 20000.0), "cnbc")
        self.ulke("DE")
        for ccy, ad, enf in (("EUR", "Almanya", 1.25), ("USD", "ABD", 1.40)):
            r = fn.run("COMP", {"k": "varlik", "p": "5Y", "ccy": ccy})
            self.assertIsNone(r.get("error"), r.get("error"))
            q = {x["s"]: x for x in self.tablo(r, "Karşılaştırma")["rows"]}
            k = {"EUR": "ENF:DEU", "USD": "ENF:USA"}[ccy]
            self.assertIn(ad, q[k]["name"])
            self.assertAlmostEqual(q[k]["ret"], (enf ** 0.5 - 1) * 100, delta=0.4)
            self.assertAlmostEqual(q[k.replace("ENF", "FAIZ")]["ret"], (1.0202 ** 5 - 1) * 100, delta=0.2)
            x = q["W:DAX"]
            self.assertAlmostEqual(x["real"], ((1 + x["ret"] / 100) / (1 + q[k]["ret"] / 100) - 1) * 100)
        self.assertNotIn("Borsa İstanbul", str(r["src"]))                  # listede Borsa İstanbul'dan bir şey yok
        q = {x["s"]: x for x in self.tablo(dil.out(r, "en"), "Comparison")["rows"]}
        self.assertEqual([(q[f"{k}:USA"]["code"]["v"], q[f"{k}:USA"]["name"]) for k in ("ENF", "FAIZ")], [("Inflation", "US"), ("Short rate", "US")])          # kod sütunundaki sözcük de çevrilir
        self.assertEqual(q["W:DAX"]["code"]["v"], "DAX")
        r = fn.run("COMP", {"q": "AAPL, W:DAX", "p": "1Y", "ccy": "EUR"})
        rs = self.tablo(r, "Karşılaştırma")["rows"]
        self.assertEqual([x["s"] for x in rs], ["US:AAPL", "W:DAX"])
        self.assertTrue(all(x["real"] is not None and x["tl"] is not None for x in rs))

    def test_para_ulkesi(self):
        self.assertEqual([R.para_ulke(x) for x in ("USD", "EUR", "TRY", "JPY", "ALTIN", "REEL")], ["USA", "EURO", "TUR", "JPN", "", "USA"])
        self.ulke("FR")
        self.assertEqual((R.para_ulke("EUR"), R.para_ulke("REEL"), R.ulke_adi("EURO"), R.para("EURO"), R.para("GBR")), ("FRA", "FRA", "Avro Bölgesi", "EUR", "GBP"))


class Para(unittest.TestCase):
    def test_isaret(self):
        """Tutar ile işareti satır sonunda ayrılmaz; İngilizcede işaret öne gelir."""
        with mock.patch.object(dil, "secili", lambda: "tr"):
            self.assertEqual([F.para(12834.4, x) for x in ("EUR", "TRY", "INR")], ["12.834\u00a0€", "12.834 TL", "12.834\u00a0INR"])
            self.assertEqual(F.para(3.456, "USD"), "3,46\u00a0$")
        with mock.patch.object(dil, "secili", lambda: "en"):
            self.assertEqual([F.para(12834.4, x) for x in ("EUR", "TRY", "INR")], ["€12.834", "12.834 TL", "12.834\u00a0INR"])          # sayının biçimini çeviri motoru değiştirir


if __name__ == "__main__":
    unittest.main()

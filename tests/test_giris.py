"""İlk açılış: ülke, dil ve saat dilimi seçilmemişken nereden gelir; ülke sorusu; metne yazılan saatler."""
import datetime as dt
import os
import unittest

from bt import fn
from bt.core import cal, db, kaynak, saat, settings
from bt.core.db import udb
from bt.core.errors import UserError
from bt.fn import _karsila, yardim
from bt.model import ev

db.init()
fn.load_all()
UTC = dt.timezone.utc
an = lambda *a: dt.datetime(*a, tzinfo=UTC)
BERLIN = [[0, 3600], [1774746000, 7200], [1792890000, 3600]]          # 29 Mart ve 25 Ekim 2026, 01.00 UTC


class Temel(unittest.TestCase):
    """Her sınama boş bir kullanıcı kaydıyla başlar."""
    eski = 0
    dil = ""

    def setUp(self):
        self.sil()
        self.addCleanup(self.sil)
        onceki = os.environ.pop("BT_LANG", None)
        self.addCleanup(lambda: os.environ.__setitem__("BT_LANG", onceki) if onceki else os.environ.pop("BT_LANG", None))
        settings.put("ilk.eski", self.eski)
        if self.dil:
            settings.put("ilk.dil", self.dil)

    @staticmethod
    def sil():
        udb.ex("DELETE FROM kv WHERE k LIKE 'set.%' OR k LIKE 'ilk.%' OR k IN ('ui.ws','gp.ind','saat.dilim','ui.davet')")

    def berlin(self):
        return fn.ACTIONS["saat"]({"ad": "Europe/Berlin", "g": BERLIN, "dil": "en-US,en"})


class Ulke(Temel):
    def test_yeni_kurulum_abd_ile_acilir(self):
        """Hiçbir şey seçilmeden ABD ve İngilizce, tarayıcı nerede olursa olsun. Ülke seçilince para, borsa, şerit ve kutular ondan gelir."""
        self.berlin()
        self.assertEqual((ev.ev().id, ev.secildi(), settings.get("lang")), ("US", False, "en"))
        settings.set("ulke", "DE")
        self.assertEqual([settings.get(k) for k in ("pazar", "currency", "borsalar", "risk_free")], ["DE", "EUR", "DE,US", "ULKE"])
        settings.set("ulke", "US")
        self.assertEqual([settings.get(k) for k in ("pazar", "currency", "borsalar")], ["US", "USD", "US"])
        settings.set("pazar", "JP")                                                         # ayrıca seçilen ayar ülkeyi dinlemez
        self.assertEqual([settings.get(k) for k in ("pazar", "currency")], ["JP", "USD"])
        settings.set("ulke", "TR")
        self.assertEqual({k: settings.default(k) for k in settings.ULKEDEN}, {k: settings.DEFAULTS[k] for k in settings.ULKEDEN})
        self.assertEqual((ev.serit(), ev.kutular()), (ev.SERIT, ev.KUTU))

    def test_her_ulkenin_varsayilani_gecerli(self):
        """Listedeki her ülke için borsa, para ve faiz ayarın kendi denetiminden geçer; şeritte aynı sembol iki kez durmaz."""
        self.assertGreater(len(ev.hepsi()), 40)
        for e in ev.hepsi():
            for k, v in ev.varsayilan(e).items():
                self.assertEqual(settings.shape(k, v), v, (e.id, k))
            for xs in (ev.serit(e), ev.kutular(e)):
                self.assertEqual(len(xs), len(set(xs)), e.id)
            self.assertIn(ev.hisse(e)["kind"], ("EQ", "US", "INT"), e.id)
            self.assertIn(e.id, saat.BORSA)

    def test_bozuk_dilim(self):
        for b in ({}, {"ad": "Europe/Berlin"}, {"ad": "Europe/Berlin", "g": []}, {"ad": "Europe/Berlin", "g": [["a", 1]]}, {"ad": "../etc", "g": BERLIN}, {"ad": "Europe/Berlin", "g": [[5, 0], [1, 0]]}, {"ad": "Europe/Berlin", "g": [[0, 999999]]}, {"ad": "borsa", "g": BERLIN}):
            with self.assertRaises(UserError, msg=b):
                fn.ACTIONS["saat"](b)
        self.assertEqual(ev.ev().id, "US")                                                   # dilim bilinmiyorsa ve dil İngilizceyse


class Kart(Temel):
    def test_ilk_ekran_secimle_acilir(self):
        """Hiç veri yokken ABD ana ekranı “liste inmedi” demez, kaynak seçimini gösterir; seçilince neyin beklendiğini yazar."""
        settings.set("kaynak_onay", kaynak.BEKLIYOR)
        self.assertEqual([b.get("mod") for b in fn.run("TOP", {})["blocks"]], ["kaynaksec"])
        fn.ACTIONS["kaynaksec"]({"kapat": [], "sec_ad": "biri@ornek.com"})
        self.addCleanup(settings.set, "sec_ad", "")
        self.assertEqual(settings.get("sec_ad"), "biri@ornek.com")
        out = fn.run("TOP", {})
        self.assertNotIn("error", out)
        self.assertIn("inmedi", out["blocks"][0]["text"])

    def test_kaynak_secimi_bir_kez(self):
        """Yeni kurulumda ana ekranın başında yalnız kaynak seçimi durur; seçilince başka bir davet gelmez."""
        settings.set("kaynak_onay", kaynak.BEKLIYOR)
        self.assertEqual(yardim.invite()["mod"], "kaynaksec")
        fn.ACTIONS["kaynaksec"]({"kapat": ["yahoo"]})
        self.assertIsNone(yardim.invite())

    def test_ulke_denetimi(self):
        for k in ("XX", "TUR", "almanya"):
            with self.assertRaises((UserError, ValueError), msg=k):
                fn.ACTIONS["settings"]({"ulke": k})
        self.assertFalse(ev.secildi())

    def test_tur_ulkenin_hissesiyle(self):
        for u in ("TR", "US", "DE"):
            settings.set("ulke", u)
            t = _karsila.tur()
            self.assertEqual(len(t), 6)
            self.assertTrue(t[0][2].startswith(ev.hisse()["code"]), t[0])
            for _, _, c in t:
                self.assertTrue(any(w in fn.ALIAS or w in fn.REG for w in c.split()) or c == ev.hisse()["code"], c)


class EskiKullanici(Temel):
    eski = 1

    def test_turkiyede_kalir(self):
        self.berlin()
        self.assertEqual((ev.ev().id, settings.get("lang"), settings.get("pazar"), settings.get("currency")), ("TR", "tr", "TR", "TRY"))
        self.assertIsNone(yardim.invite())

    def test_kayittan_anlasilir(self):
        for k in ("set.theme", "ui.ws", "gp.ind"):
            self.sil()
            udb.ex("INSERT INTO kv(k,v,at) VALUES(?,?,0)", k, '"x"')
            self.assertTrue(settings.eski(), k)
        self.sil()
        self.assertFalse(settings.eski())
        settings.set("theme", "acik")                                                       # yeni kullanıcı ayar değiştirince eski sayılmaz
        self.assertFalse(settings.eski())


class Dil(Temel):
    def test_ingilizce_gelir_secim_kalir(self):
        self.assertEqual(settings.get("lang"), "en")
        settings.set("lang", "tr")
        self.assertEqual((settings.get("lang"), ev.ev().id), ("tr", "TR"))


class Saat(Temel):
    dil = "tr"

    def test_berlin(self):
        self.assertTrue(saat.istanbul())                                                    # tarayıcı daha bağlanmadı
        self.assertEqual(saat.hm(an(2026, 12, 28, 14, 30)), "17:30")
        self.berlin()
        self.assertEqual([saat.hm(an(2026, 12, 28, 14, 30)), saat.hm(an(2026, 7, 28, 14, 30)), saat.hm(an(2026, 7, 28, 14, 30).timestamp())], ["15:30", "16:30", "16:30"])
        self.assertEqual((saat.yer(), saat.istanbul()), ("Berlin", False))
        self.assertEqual(saat.hm(dt.datetime(2026, 12, 28, 17, 30, tzinfo=cal.TZ)), "15:30")
        self.assertEqual(saat.yerel(an(2026, 12, 28, 23, 30)).date(), dt.date(2026, 12, 29))

    def test_borsanin_saati(self):
        """Çizelge tarayıcıdan değil borsanın yaz saati kuralından."""
        settings.set("ulke", "US")
        settings.set("saat", "borsa")
        self.assertEqual([saat.hm(an(2026, 12, 28, 14, 30)), saat.hm(an(2026, 7, 28, 13, 30)), saat.yer()], ["09:30", "09:30", "New York"])
        self.assertEqual([saat.hm(an(2026, 3, 8, 6, 59)), saat.hm(an(2026, 3, 8, 7, 0)), saat.hm(an(2026, 11, 1, 5, 59)), saat.hm(an(2026, 11, 1, 6, 0))], ["01:59", "03:00", "01:59", "01:00"])          # geçiş dakikası
        settings.set("ulke", "AU")
        self.assertEqual([saat.hm(an(2026, 12, 28, 0, 0)), saat.hm(an(2026, 7, 28, 0, 0))], ["11:00", "10:00"])

    def test_sehir(self):
        self.assertEqual([saat.sehir(x) for x in ("Europe/London", "America/New_York", "America/Argentina/Buenos_Aires", "Etc/GMT-3", "UTC", "Asia/Calcutta")], ["Londra", "New York", "Buenos Aires", "UTC+3", "UTC", "Kalküta"])
        settings.set("lang", "en")
        self.assertEqual([saat.sehir(x) for x in ("Europe/London", "Asia/Calcutta", "Europe/Istanbul")], ["London", "Kolkata", "Istanbul"])

    def test_ust_cubuk_seansi(self):
        self.berlin()
        settings.set("ulke", "DE")
        s = ev.seans()
        self.assertEqual((s["open"], s["close"], s["borsa"]), ("09:00", "17:30", "Xetra, Frankfurt"))          # Berlin'de Berlin saatiyle; İstanbul saatiyle 11.00
        settings.set("saat", "Asia/Tokyo")                                                  # elle seçilen dilim: çizelgesi gelmemişse borsanın kuralından
        self.assertIn(ev.seans()["open"], ("16:00", "17:00"))


if __name__ == "__main__":
    unittest.main()

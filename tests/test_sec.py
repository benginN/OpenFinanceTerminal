"""SEC bağlantısının ortak katmanı: şirket numarası, bildirim listesi, kimlik kuralı, reddedilince ekranda ne yazdığı. Yanıtlar uydurmadır."""
import json
import unittest
from unittest import mock

from bt import fn
from bt.core import db, errors, settings
from bt.core.db import mdb
from bt.core.errors import FetchError, UserError
from bt.fn import _sec
from bt.model import edgar, inst
from bt.core.http import NEUTRAL as GENEL
from bt.sources import sec

db.init()
fn.load_all()

LISTE = {"name": "Deneme Inc.", "sic": "3571", "fiscalYearEnd": "0925", "category": "Large accelerated filer", "filings": {"recent": {
    "accessionNumber": ["0000099999-26-000009", "0000099999-26-000008", "0000099999-26-000007"], "form": ["8-K", "10-K", "4"], "filingDate": ["2026-11-02", "2026-10-30", "2026-07-06"],
    "reportDate": ["2026-11-02", "2026-09-26", ""], "acceptanceDateTime": ["2026-11-02T21:30:23.000Z", "2026-10-30T10:01:36.000Z", "2026-07-06T19:59:59.000Z"], "items": ["2.02,9.01", "", ""],
    "primaryDocument": ["d8k.htm", "d-20260926.htm", "xslF345X06/form4.xml"], "primaryDocDescription": ["8-K", "10-K", "FORM 4"], "isXBRL": [1, 1, 0], "size": [100, 9000, 5]},
    "files": [{"name": "CIK0000099999-submissions-001.json"}]}}


class Sec(unittest.TestCase):
    def setUp(self):
        self.addCleanup(settings.set, "sec_ad", "")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE substr(k,1,4)='sec:'")
        self.addCleanup(mdb.ex, "DELETE FROM inst WHERE grp='ZSEC'")
        self.addCleanup(inst.clear)
        for sym, kind, code, meta in (("US:ZSEC.A", "US", "ZSEC.A", {}), ("US:ZADR", "US", "ZADR", {"dup": 1, "home": "INT:ZEV.DE"}), ("INT:ZEV.DE", "INT", "ZEV.DE", {}), ("US:ZYOK", "US", "ZYOK", {})):
            mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy,grp,active,meta,fold) VALUES(?,?,?,?,'USD','ZSEC',1,?,?)", sym, kind, code, code, json.dumps(meta), code.lower())
        inst.clear()
        self.addCleanup(edgar._cik.clear)
        edgar.numaralar().update({"ZSEC-A": 99999, "ZADR": 88888})

    def test_hazir_liste(self):
        edgar._cik.clear()
        n = edgar.numaralar()
        self.assertGreater(len(n), 5000)
        self.assertEqual((n["AAPL"], n["BRK-B"], n["GOOG"]), (320193, 1067983, n["GOOGL"]))

    def test_numara(self):
        """Pay sınıfı noktayla yazılır, kurumda çizgiyle; yurt dışındaki asıl hisse New York'taki kopyasından bulunur."""
        self.assertEqual([edgar.cik(s) for s in ("US:ZSEC.A", "INT:ZEV.DE", "US:ZADR", "US:ZYOK", "US:HICYOK", "EQ:THYAO")], [99999, 88888, 88888, 0, 0, 0])

    def test_bildirim_listesi(self):
        with mock.patch.object(sec, "dosyalar", return_value=LISTE) as f:
            s = edgar.sirket("US:ZSEC.A")
            self.assertEqual((s.cik, s.ad, s.ye, len(s.hepsi), s.eski), (99999, "Deneme Inc.", "0925", 3, ["CIK0000099999-submissions-001.json"]))
            self.assertEqual(edgar.sirket("US:ZSEC.A").hepsi, s.hepsi)
        self.assertEqual(f.call_count, 1)                                                       # ikincisi eldekinden
        b, y, d = s.hepsi
        self.assertEqual((b.var("2.02"), b.var("02"), b.gun, b.donem, d.donem), (True, False, 20261102, 20261102, 0))
        self.assertEqual([edgar.yerel(x.ts).strftime("%d.%m %H:%M") for x in s.hepsi], ["02.11 16:30", "30.10 06:01", "06.07 15:59"])      # kışın 5, yazın 4 saat geride
        self.assertEqual([edgar.aksam(x.ts) for x in s.hepsi], [True, False, False])
        self.assertEqual(edgar.adres(99999, y), "https://www.sec.gov/Archives/edgar/data/99999/000009999926000008/d-20260926.htm")
        self.assertTrue(edgar.kayitli("US:ZSEC.A"))
        self.assertIsNone(edgar.sirket("US:ZYOK"))

    def test_kimlik(self):
        """Adres yazılmadıysa genel ad; yazıldıysa ad ve adres. Yalnız sec.gov'a gider, dışa aktarılmaz."""
        self.assertEqual(sec.kimlik(), GENEL)
        self.assertEqual(fn.ACTIONS["sec_ad"]({"ad": " biri@ornek.com "})["msg"], "Adresin saklandı; SEC'e yeniden soruluyor")
        self.assertEqual(sec.kimlik(), GENEL + " biri@ornek.com")
        for x in ("biri", "biri@ornek", "a b@ornek.com", "biri@ornek.com\r\nX: 1", "@ornek.com"):
            with self.assertRaises(UserError):
                fn.ACTIONS["sec_ad"]({"ad": x})
        self.assertEqual(settings.get("sec_ad"), "biri@ornek.com")
        self.assertNotIn("sec_ad", fn.ACTIONS["ayar_aktar"]({})["file"]["set"])
        with mock.patch.object(sec, "fetch") as f:
            sec.dosyalar(320193)
        self.assertEqual((f.call_args[0], f.call_args[1]["headers"]), (("sec", "https://data.sec.gov/submissions/CIK0000320193.json"), {"User-Agent": GENEL + " biri@ornek.com"}))

    def test_reddedilince(self):
        """Adres kutusu yalnız kurum tanımadığı programı geri çevirince çıkar; çevrimdışıyken, kaynak kapalıyken ve adres varken çıkmaz."""
        ne, tur = "Satışın ürünlere dağılımı", lambda e: [b["t"] for b in _sec.kapi(e, ne)]
        self.assertEqual(tur(FetchError(errors.BLOCKED, status=403)), ["note", "form"])
        self.assertEqual(tur(FetchError(errors.OPEN)), ["note", "form"])
        for e in (FetchError(errors.TRANSIENT), errors.Offline(), errors.Off("SEC"), ValueError("x")):
            self.assertEqual(tur(e), ["note"])
        settings.set("sec_ad", "biri@ornek.com")
        self.assertEqual(tur(FetchError(errors.BLOCKED, status=403)), ["note"])

    def test_adres_denetimi(self):
        """Yanıttan gelen ad adrese girer; başka yere götüremez."""
        for f in (lambda: sec.belge(1, "0000320193-26-000026", "../../x"), lambda: sec.belge(1, "x", "a.htm"), lambda: sec.dosyalar(1, "https://baska.yer/a.json"), lambda: sec.cerceve("Revenues/../x", "CY2025"), lambda: sec.cerceve("Revenues", "2025")):
            with self.assertRaises(ValueError):
                f()


if __name__ == "__main__":
    unittest.main()

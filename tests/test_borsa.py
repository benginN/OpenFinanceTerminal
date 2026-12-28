"""Borsalar: config/borsalar.csv tutarlı mı; yaz saati, öğle arası, hafta sonu ve gün değişimi doğru mu; adından, ekinden ve kodundan doğru borsa bulunuyor mu.

Beklenen anlar elle yazıldı (UTC); programın kendi kuralıyla hesaplanmaz."""
import csv
import datetime as dt
import re
import unittest
from unittest import mock

from bt.core import cal, db, paths, tr
from bt.core.errors import UserError
from bt.model import bars, borsa, inst

db.init()
UTC = dt.timezone.utc


def an(s: str) -> dt.datetime:
    """"2026-03-29 01:00" → UTC an"""
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def utc(b, gun: str):
    """O günün seansları, UTC saatleriyle: "14:30-21:00" """
    return ",".join("-".join(x.astimezone(UTC).strftime("%H:%M") for x in s) for s in borsa.sessions(borsa.need(b), dt.date.fromisoformat(gun)))


def durum(b, s: str):
    """(durum, sıradaki değişiklik anı UTC)"""
    st, t = borsa.state(borsa.need(b), an(s))
    return st, t.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


class Tablo(unittest.TestCase):
    """Elle düzenlenen dosya: bir satırdaki yazım hatası bütün borsayı sessizce kapsam dışı bırakabilir."""

    @classmethod
    def setUpClass(cls):
        inst.load_world()
        with open(paths.CONFIG / "borsalar.csv", encoding="utf-8") as f:
            cls.ham = list(csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";"))
        cls.hepsi = borsa.every()

    def tek(self, ad, degerler):
        """Bir değer iki borsada olamaz: ikincisi sessizce birincinin sayılırdı."""
        d = list(degerler)
        self.assertEqual(sorted({x for x in d if d.count(x) > 1}), [], ad)

    def test_satirlar(self):
        self.assertEqual((len(self.ham), {len(r) for r in self.ham}), (51, {16}))
        self.assertEqual([b.id for b in self.hepsi], [r[0] for r in self.ham])
        self.assertEqual([b.ord for b in self.hepsi], list(range(51)))
        for b in self.hepsi:
            self.assertRegex(b.id, r"^[A-Z]{2}$")
            self.assertTrue(b.country and b.name, b.id)
            self.assertIn(b.region, ("Türkiye", "Amerika", "Avrupa", "Asya ve Pasifik", "Orta Doğu ve Afrika"), b.id)

    def test_alanlar(self):
        """Sütunlar yerini şaşırmamış: iki satır bütünüyle."""
        s = lambda *x: tuple(tuple(dt.time.fromisoformat(q) for q in p.split("-")) for p in x)
        self.assertEqual(borsa.get("SA"), borsa.Borsa("SA", "Suudi Arabistan", "Tadawul, Riyad", "Orta Doğu ve Afrika", "SAR", 1, 3.0, "", (s("10:00-15:00"),) * 2, (6, 0, 1, 2, 3), "W:TASI", "", ("SR",), True, ("SAU",), ("Saudi Arabia",), ("AB",), ("riyad", "tadawul", "suudi"), borsa.get("SA").ord))
        self.assertEqual(borsa.get("GB"), borsa.Borsa("GB", "İngiltere", "Londra", "Avrupa", "GBP", 100, 0.0, "EU", (s("08:00-16:30"),) * 2, (0, 1, 2, 3, 4), "W:UKX", "GB", ("L",), True, ("LSE",), ("United Kingdom", "Jersey", "Guernsey", "Isle of Man", "Gibraltar"), ("LN",), ("londra", "birlesikkrallik", "uk"), borsa.get("GB").ord))
        self.assertEqual((borsa.get("PH").yahoo, borsa.get("JP").sess[0]), (("PS",), s("09:00-11:30", "12:30-15:30")))

    def test_ilk_soru_tabloyu_okur(self):
        for soru, yanit in ((lambda: borsa.get("DE").id, "DE"), (lambda: borsa.by_suffix("T"), "JP"), (lambda: borsa.by_bloomberg("LN"), "GB"), (lambda: borsa.named("tokyo").id, "JP"), (lambda: len(borsa.every()), 51)):
            for d in (borsa._all, borsa._suf, borsa._bb):
                d.clear()
            self.assertEqual(soru(), yanit)

    def test_kodlar_tek_borsanin(self):
        self.tek("kimlik", [r[0] for r in self.ham])
        self.tek("ülke", [b.country for b in self.hepsi])
        self.tek("CNBC eki", [b.cnbc for b in self.hepsi if b.cnbc])
        self.tek("Yahoo eki", [x for b in self.hepsi for x in b.yahoo])
        self.tek("Bloomberg kodu", [x for b in self.hepsi for x in b.bb])
        self.tek("dizin kodu", [x.lstrip("+") for b in self.hepsi for x in b.dirs if x != "ek"])
        self.tek("takma ad", [x for b in self.hepsi for x in b.alias])
        self.tek("endeks", [b.idx for b in self.hepsi if b.idx])
        self.tek("yurt", [x for b in self.hepsi for x in b.home if x not in ("Faroe Islands", "China")])          # Faroe şirketleri Oslo ve Kopenhag'da, Çin şirketleri Hong Kong'da da yurdunda sayılır
        for b in self.hepsi:
            if b.id != "US":                                     # ABD kodları eksizdir
                self.assertTrue(b.yahoo, b.id)
            self.assertTrue(b.dirs and b.home or b.id == "TR", b.id)

    def test_saatler(self):
        for b in self.hepsi:
            self.assertTrue(-12 <= b.off <= 14 and b.off * 2 == int(b.off * 2), b.id)
            self.assertIn(b.dst, ("", "US", "EU", "AU", "NZ", "CL", "EG", "IL"), b.id)
            self.assertEqual((len(b.days), len(set(b.days)), set(b.days) <= set(range(7))), (5, 5, True), b.id)
            for s in b.sess:
                self.assertIn(len(s), (1, 2), b.id)
                saat = [x for p in s for x in p]
                self.assertEqual(saat, sorted(set(saat)), b.id)                    # açılış < öğle arası < yeniden açılış < kapanış
                self.assertTrue(dt.time(7) <= saat[0] and saat[-1] <= dt.time(18, 30), b.id)
        self.assertEqual({b.id for b in self.hepsi if b.days == (6, 0, 1, 2, 3)}, {"SA", "QA", "KW", "EG"})             # pazardan perşembeye
        self.assertEqual({b.id for b in self.hepsi if len(b.sess[0]) == 2}, {"JP", "CN", "HK", "SG", "MY", "TH", "ID", "PH"})
        self.assertEqual({b.id for b in self.hepsi if b.sess[0] != b.sess[1]}, {"BR", "MX"})

    def test_para(self):
        for b in self.hepsi:
            self.assertRegex(b.ccy, r"^[A-Z]{3}$")
            for ccy in ("USD", "TRY"):                             # çevrilemeyen para borsayı dünya listesinden düşürür
                if b.ccy == ccy:
                    continue
                k = bars.rate(b.ccy, ccy)
                self.assertIsNotNone(k, (b.id, b.ccy, ccy))
                for s in re.findall(r"[A-Z]{6}", k[0]):
                    self.assertIsNotNone(inst.get("FX:" + s), (b.id, s))
        self.assertEqual({b.id: b.unit for b in self.hepsi if b.unit != 1}, {"GB": 100, "IL": 100, "ZA": 100, "KW": 1000})

    def test_endeks(self):
        self.assertEqual({b.id for b in self.hepsi if not b.idx}, {"CL", "AR", "KW"})
        for b in self.hepsi:
            if b.idx and b.id != "TR":
                r = inst.get(b.idx)
                self.assertIsNotNone(r, (b.id, b.idx))
                self.assertEqual((r["kind"], r["ccy"]), ("W", b.ccy), b.id)
                self.assertIs(borsa.by_index(b.idx), b)
        self.assertIsNone(borsa.by_index("W:VIX"))

    def test_kapsam(self):
        """Kotasyonu hiçbir kaynakta olmayan borsa tabloda yer almaz."""
        self.assertEqual({b.id for b in self.hepsi if not b.served}, {"PH", "EG"})
        for b in self.hepsi:
            self.assertTrue(b.served or b.cnbc, b.id)

    def test_bozuk_satir(self):
        """Alan sayısı tutmayan satır yanlış okunmaz, hangi satır olduğu söylenir."""
        d = paths.DATA / "borsa-bozuk"
        d.mkdir(exist_ok=True)
        (d / "borsalar.csv").write_text("# not\nXX;Ülke;Ad;Avrupa;EUR;1;+1/EU;09:00-17:30\n", encoding="utf-8")
        with mock.patch.object(paths, "CONFIG", d), self.assertRaisesRegex(ValueError, "XX"):
            borsa._load()
        self.assertEqual(len(borsa.every()), 51)                   # eldeki tablo durur


class Ad(unittest.TestCase):
    def test_her_borsa_kendi_adiyla(self):
        for b in borsa.every():
            for t in (b.id, b.id.lower(), b.country, tr.upper(b.country), tr.lower(b.country), f" {b.country} ") + b.alias:
                self.assertIs(borsa.named(t), b, (b.id, t))

    def test_turkce_harf(self):
        for t, m in (("İNGİLTERE", "GB"), ("ingiltere", "GB"), ("INGILTERE", "GB"), ("Mısır", "EG"), ("MISIR", "EG"), ("misir", "EG"), ("ÇİN", "CN"), ("cin", "CN"), ("GÜNEY KORE", "KR"), ("guney kore", "KR"), ("İSVİÇRE", "CH"), ("isvicre", "CH"),
                     ("Şanghay", "CN"), ("Zürih", "CH"), ("ZÜRİH", "CH"), ("Varşova", "PL"), ("new york", "US"), ("Wall Street", "US"), ("Tokyo", "JP"), ("B.A.E.", "AE"), ("Birleşik Krallık", "GB"), ("Hong-Kong", "HK"), ("São Paulo", "BR"),
                     ("SÃO PAULO", "BR"), ("Bombay", "IN"), ("Birleşik Arap Emirlikleri", "AE"), ("arap emirlikleri", "AE"), ("nyse", "US")):
            self.assertEqual(getattr(borsa.named(t), "id", None), m, t)

    def test_benzer_adlar_karismaz(self):
        self.assertEqual([borsa.named(x).id for x in ("avusturya", "avustralya", "isveç", "isviçre", "italya", "israil")], ["AT", "AU", "SE", "CH", "IT", "IL"])
        for t in ("", "  ", "?", "alman", "xyz", "dünya", "THYAO", "₺"):
            self.assertIsNone(borsa.named(t), t)

    def test_ek(self):
        """Yahoo ekleri ülke kodu değildir: CA Kahire, SA São Paulo, IS İstanbul, SE yok."""
        for s, m in (("DE", "DE"), ("F", "DE"), ("T", "JP"), ("t", "JP"), ("L", "GB"), ("KS", "KR"), ("KQ", "KR"), ("TW", "TW"), ("TWO", "TW"), ("V", "CA"), ("TO", "CA"), ("CA", "EG"), ("SA", "BR"), ("SR", "SA"), ("IS", "TR"), ("IC", "IS"), ("AT", "GR"), ("VI", "AT"), ("BR", "BE"), ("ST", "SE"),
                     ("CO", "DK"), ("SW", "CH"), ("SE", None), ("US", None), ("", None), ("XX", None)):
            self.assertEqual(borsa.by_suffix(s), m, s)

    def test_bloomberg(self):
        for s, m in (("GY", "DE"), ("GR", "DE"), ("ln", "GB"), ("UW", "US"), ("US", "US"), ("JT", "JP"), ("SW", "CH"), ("SS", "SE"), ("IT", "IL"), ("IM", "IT"), ("ID", "IE"), ("IJ", "ID"), ("SP", "SG"), ("SM", "ES"), ("TI", "TR"), ("AU", "AU"), ("AV", "AT"), ("NA", "NL"), ("ZZ", None)):
            self.assertEqual(borsa.by_bloomberg(s), m, s)

    def test_enstrumanin_borsasi(self):
        self.assertEqual([getattr(borsa.of(r), "id", None) for r in ({"kind": "EQ"}, {"kind": "US", "grp": "ABD fonu"}, {"kind": "INT", "grp": "JP"}, {"kind": "INT", "grp": ""}, {"kind": "INT"}, {"kind": "W", "grp": "DE"}, {}, None)],
                         ["TR", "US", "JP", None, None, None, None, None])

    def test_olmayan_borsa(self):
        self.assertIsNone(borsa.get("XX"))
        with self.assertRaises(UserError) as c:
            borsa.need("XX")
        self.assertEqual(c.exception.status, 404)

    def test_cnbc_kodu(self):
        for m, g, ek, kod in (("JP", "7203", "T", "7203.T-JP"), ("HK", "0700", "HK", "700-HK"), ("HK", "0005", "HK", "5-HK"), ("HK", "80700", "HK", "80700-HK"), ("GB", "BP", "L", "BP.-GB"), ("GB", "III", "L", "III-GB"), ("GB", "BT-A", "L", "BT.A-GB"), ("GB", "88", "L", "88-GB"),
                              ("SE", "VOLV-B", "ST", "VOLV.B-SE"), ("CA", "BRK", "TO", "BRK-CA"), ("CA", "RCI-B", "TO", "RCI.B-CA"), ("CA", "AP-UN", "TO", "AP.UN-CA"), ("CA", "BBD-PC", "TO", "BBD'C-CA"), ("CA", "XX-P", "TO", "XX.P-CA"), ("CA", "ABI", "V", "ABI.V"), ("CA", "ABC-B", "V", "ABC-B.V"), ("SE", "ABC-PA", "ST", "ABC.PA-SE"),
                              ("DE", "SAP", "DE", "SAP-DE"), ("CN", "600519", "SS", "600519.SS"), ("CN", "000001", "SZ", "000001.SZ"), ("IN", "RELIANCE", "NS", "RELIANCE-IN"), ("TW", "2330", "TW", "2330-TW"), ("NO", "BP", "OL", "BP-NO"),
                              ("TW", "6488", "TWO", ""), ("IN", "500325", "BO", ""), ("KR", "005930", "KS", ""), ("SA", "2222", "SR", ""), ("US", "AAPL", "", ""), ("TR", "THYAO", "IS", "")):
            self.assertEqual(borsa.cnbc_code(borsa.need(m), g, ek), kod, (m, g))


class YazSaati(unittest.TestCase):
    """Geçiş anları (UTC): başlangıç ve bitiş. Kaynak, IANA saat dilimi tablosu; bir saniye öncesi ile o an arasında saat farkı değişmeli."""
    GECIS = {
        "US": ("US", -5, ("2026-03-08 07:00", "2026-11-01 06:00"), ("2027-03-14 07:00", "2027-11-07 06:00")),
        "EU": ("DE", 1, ("2026-03-29 01:00", "2026-10-25 01:00"), ("2027-03-28 01:00", "2027-10-31 01:00")),
        "AU": ("AU", 10, ("2026-10-03 16:00", "2026-04-04 16:00"), ("2027-10-02 16:00", "2027-04-03 16:00")),
        "NZ": ("NZ", 12, ("2026-09-26 14:00", "2026-04-04 14:00"), ("2027-09-25 14:00", "2027-04-03 14:00")),
        "CL": ("CL", -4, ("2026-09-06 04:00", "2026-04-05 03:00"), ("2028-09-03 04:00", "2028-04-02 03:00"), ("2029-09-02 04:00", "2029-04-08 03:00")),        # 2'si pazara denk gelen yıllar
        "EG": ("EG", 2, ("2026-04-23 22:00", "2026-10-29 21:00"), ("2027-04-29 22:00", "2027-10-28 21:00")),
        "IL": ("IL", 2, ("2026-03-27 00:00", "2026-10-24 23:00"), ("2027-03-26 00:00", "2027-10-30 23:00")),
    }

    def fark(self, b, t):
        return borsa.zone(borsa.need(b), t).utcoffset(None).total_seconds() / 3600

    def test_gecis_anlari(self):
        sn = dt.timedelta(seconds=1)
        for kural, (b, off, *yillar) in self.GECIS.items():
            self.assertEqual((borsa.need(b).dst, borsa.need(b).off), (kural, off))
            for bas, son in yillar:
                self.assertEqual([self.fark(b, x) for x in (an(bas) - sn, an(bas), an(son) - sn, an(son))], [off, off + 1, off + 1, off], (kural, bas))

    def test_butun_avrupa_ayni_anda(self):
        for b in borsa.every():
            if b.dst == "EU":
                self.assertEqual([self.fark(b.id, an(x)) - b.off for x in ("2026-03-29 00:59", "2026-03-29 01:00", "2026-10-25 00:59", "2026-10-25 01:00")], [0, 1, 1, 0], b.id)

    def test_yarimkureler(self):
        """Temmuzda kuzey, ocakta güney ileri saattedir; yılbaşı güneyde yazın ortasıdır."""
        for t, ileri in (("2026-07-15 12:00", {"US", "EU", "EG", "IL"}), ("2026-01-15 12:00", {"AU", "NZ", "CL"}), ("2026-12-31 23:59", {"AU", "NZ", "CL"}), ("2027-01-01 00:00", {"AU", "NZ", "CL"})):
            self.assertEqual({k for k, (b, off, *_) in self.GECIS.items() if self.fark(b, an(t)) == off + 1}, ileri, t)

    def test_yaz_saati_olmayan(self):
        for b, off in (("TR", 3), ("JP", 9), ("IN", 5.5), ("BR", -3), ("MX", -6), ("IS", 0), ("ZA", 2)):
            self.assertEqual([self.fark(b, an(t)) for t in ("2026-01-15 12:00", "2026-07-15 12:00")], [off, off], b)

    def test_simdi(self):
        with mock.patch.object(cal, "now", lambda: an("2026-07-15 12:00")):
            self.assertEqual((borsa.zone(borsa.need("US")).utcoffset(None), borsa.local(borsa.need("US")).strftime("%H:%M")), (dt.timedelta(hours=-4), "08:00"))


class Seans(unittest.TestCase):
    def test_new_york(self):
        self.assertEqual([utc("US", g) for g in ("2026-12-24", "2026-03-06", "2026-03-09", "2026-10-30", "2026-11-02")], ["14:30-21:00", "14:30-21:00", "13:30-20:00", "13:30-20:00", "14:30-21:00"])

    def test_ogle_arasi(self):
        self.assertEqual((utc("JP", "2026-12-24"), utc("HK", "2026-07-15"), utc("CN", "2026-07-15")), ("00:00-02:30,03:30-06:30", "01:30-04:00,05:00-08:00", "01:30-03:30,05:00-07:00"))

    def test_new_yorka_uyan_borsalar(self):
        """São Paulo ve Meksika'nın kendi yaz saati yoktur; seansları New York'unkiyle kayar."""
        self.assertEqual([utc("BR", g) for g in ("2026-12-23", "2026-03-06", "2026-03-09", "2026-07-15")], ["13:00-21:00", "13:00-21:00", "13:00-20:00", "13:00-20:00"])
        self.assertEqual([utc("MX", g) for g in ("2026-12-23", "2026-07-15")], ["14:30-21:00", "13:30-20:00"])
        self.assertEqual(utc("AR", "2026-07-15"), "14:00-20:00")

    def test_yarim_saatli_dilim_ve_guney(self):
        self.assertEqual([utc("IN", "2026-12-24"), utc("AU", "2026-12-24"), utc("AU", "2026-07-15"), utc("NZ", "2026-12-24")], ["03:45-10:00", "23:00-05:00", "00:00-06:00", "21:00-03:45"])

    def test_hafta_sonu(self):
        """25–28 Aralık 2026: cuma, cumartesi, pazar, pazartesi"""
        g = ("2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28")
        acik = lambda b: [bool(utc(b, x)) for x in g]
        for b in ("SA", "EG", "QA", "KW"):
            self.assertEqual(acik(b), [False, False, True, True], b)
        for b in ("US", "DE", "JP", "AE", "IL"):
            self.assertEqual(acik(b), [True, False, False, True], b)

    def test_istanbul_kendi_takviminden(self):
        """Tatil ve yarım gün yalnız Borsa İstanbul'da bilinir."""
        self.assertEqual([utc("TR", g) for g in ("2026-10-27", "2026-10-28", "2026-10-29", "2027-01-01")], ["06:40-15:10", "06:40-09:40", "", ""])

    def test_yerel_gun(self):
        for b, t, g in (("NZ", "2026-12-27 21:30", 20261228), ("NZ", "2026-12-27 10:59", 20261227), ("NZ", "2026-12-27 11:00", 20261228), ("JP", "2026-12-24 14:59", 20261224), ("JP", "2026-12-24 15:00", 20261225), ("US", "2026-12-25 04:59", 20261224), ("US", "2026-12-25 05:00", 20261225),
                        ("US", "2026-07-15 04:00", 20260715), ("TR", "2026-12-24 21:00", 20261225), ("GB", "2026-12-31 23:59", 20261231)):
            self.assertEqual(borsa.day_of(borsa.need(b), an(t).timestamp()), g, (b, t))


class Durum(unittest.TestCase):
    """Durum ve sıradaki değişiklik anı; sınır anında yeni durum geçerlidir."""

    def test_bir_gun(self):
        for t, st, sonra in (("2026-12-23 14:29", borsa.ONCE, "2026-12-23 14:30"), ("2026-12-23 14:30", borsa.ACIK, "2026-12-23 21:00"), ("2026-12-23 20:59", borsa.ACIK, "2026-12-23 21:00"), ("2026-12-23 21:00", borsa.SONRA, "2026-12-24 14:30")):
            self.assertEqual(durum("US", t), (st, sonra), t)

    def test_ogle_arasi(self):
        for t, st, sonra in (("2026-12-24 02:29", borsa.ACIK, "2026-12-24 02:30"), ("2026-12-24 02:30", borsa.ARA, "2026-12-24 03:30"), ("2026-12-24 03:29", borsa.ARA, "2026-12-24 03:30"), ("2026-12-24 03:30", borsa.ACIK, "2026-12-24 06:30"), ("2026-12-24 06:30", borsa.SONRA, "2026-12-25 00:00")):
            self.assertEqual(durum("JP", t), (st, sonra), t)

    def test_hafta_sonu(self):
        self.assertEqual(durum("DE", "2026-12-25 16:30"), (borsa.SONRA, "2026-12-28 08:00"))           # cuma kapanışı → pazartesi
        self.assertEqual(durum("DE", "2026-12-26 12:00"), (borsa.KAPALI, "2026-12-28 08:00"))
        self.assertEqual(durum("SA", "2026-12-24 12:00"), (borsa.SONRA, "2026-12-27 07:00"))           # perşembe kapanışı → pazar
        self.assertEqual(durum("SA", "2026-12-25 09:00"), (borsa.KAPALI, "2026-12-27 07:00"))          # cuma
        self.assertEqual(durum("SA", "2026-12-27 09:00"), (borsa.ACIK, "2026-12-27 12:00"))            # pazar açık
        self.assertEqual(durum("EG", "2026-12-27 09:00"), (borsa.ACIK, "2026-12-27 12:30"))

    def test_gun_degisimi(self):
        """Wellington'da pazartesi, Greenwich'te hâlâ pazar; New York'ta cuma, İstanbul'da cumartesi."""
        self.assertEqual(durum("NZ", "2026-12-27 20:59"), (borsa.ONCE, "2026-12-27 21:00"))
        self.assertEqual(durum("NZ", "2026-12-27 21:00"), (borsa.ACIK, "2026-12-28 03:45"))
        self.assertEqual(durum("NZ", "2026-12-27 10:00"), (borsa.KAPALI, "2026-12-27 21:00"))
        self.assertEqual(durum("JP", "2026-12-27 23:00"), (borsa.ONCE, "2026-12-28 00:00"))
        self.assertEqual(durum("US", "2026-12-25 21:30"), (borsa.SONRA, "2026-12-28 14:30"))

    def test_saat_degisen_hafta_sonu(self):
        """Sıradaki açılış yeni saatle verilir."""
        self.assertEqual(durum("US", "2026-03-06 21:30"), (borsa.SONRA, "2026-03-09 13:30"))
        self.assertEqual(durum("DE", "2026-10-23 16:00"), (borsa.SONRA, "2026-10-26 08:00"))
        self.assertEqual(durum("BR", "2026-10-30 20:30"), (borsa.SONRA, "2026-11-02 13:00"))
        self.assertEqual(durum("BR", "2026-11-02 20:30"), (borsa.ACIK, "2026-11-02 21:00"))            # bir önceki işlem günü bu saatte kapalıydı

    def test_istanbul_tatili(self):
        self.assertEqual(durum("TR", "2026-12-31 15:30"), (borsa.SONRA, "2027-01-04 06:40"))
        self.assertEqual(durum("TR", "2026-10-28 10:00"), (borsa.SONRA, "2026-10-30 06:40"))           # yarım gün, ertesi gün tatil

    def test_her_borsa_ilerler(self):
        """Hiçbir borsada sıradaki değişiklik şimdiden önce olamaz; iki haftalık tarama açık ve kapalı durumları birbirini izletir."""
        for b in borsa.every():
            t, n = an("2026-10-19 00:00"), 0
            while t < an("2026-11-06 00:00"):
                st, s = borsa.state(b, t)
                self.assertGreater(s, t, (b.id, t))
                self.assertNotEqual(borsa.state(b, s)[0], st, (b.id, t))
                t, n = s, n + 1
            self.assertGreater(n, 20, b.id)

    def test_son_kapanis(self):
        """Kapanışın verisi 25 dakika sonra beklenir; öğle arası kapanış değildir."""
        for b, t, g in (("DE", "2026-12-24 16:54", 20261223), ("DE", "2026-12-24 16:55", 20261224), ("DE", "2026-12-28 07:00", 20261225), ("JP", "2026-12-24 03:00", 20261223), ("JP", "2026-12-24 06:54", 20261223), ("JP", "2026-12-24 06:55", 20261224), ("US", "2026-12-24 21:30", 20261224), ("US", "2026-12-25 02:00", 20261224),
                        ("NZ", "2026-12-28 04:09", 20261225), ("NZ", "2026-12-28 04:10", 20261228), ("SA", "2026-12-26 09:00", 20261224), ("SA", "2026-12-27 12:25", 20261227), ("TR", "2027-01-03 12:00", 20261231)):
            self.assertEqual(borsa.last_day(borsa.need(b), an(t)), g, (b, t))
        self.assertEqual([borsa.last_close(borsa.need("DE"), an(t)) for t in ("2026-12-24 16:54", "2026-12-24 16:55")], [an("2026-12-23 16:30"), an("2026-12-24 16:30")])
        self.assertEqual(borsa.last_close(borsa.need("DE"), an("2026-12-24 16:30"), late=0), an("2026-12-24 16:30"))
        self.assertEqual(borsa.last_close(borsa.need("DE"), an("2026-12-24 16:29"), late=0), an("2026-12-23 16:30"))


if __name__ == "__main__":
    unittest.main()

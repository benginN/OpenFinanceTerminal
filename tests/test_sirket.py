"""Şirket ekranları: KAP bildirimini çözme, işlem tabloları, geri alım zinciri, bilanço tepkisi, puanın bileşenleri, temettü yılları.
Bütün veriler elle kurulmuştur; beklenen sayılar elle bulunmuştur."""
import datetime as dt
import json
import time
import unittest
import zlib
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, errors, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.fn import bildirim as B, sirket as F
from bt.model import ca, fin, inst, kapx as X, market, metrics, sirket as K
from bt.sources import isy

db.init()
fn.load_all()
_bugun = mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 25, 12, 0, tzinfo=cal.TZ))      # veriler 2026 tarihli; testler hangi gün çalışırsa çalışsın


def setUpModule():
    _bugun.start()


def tearDownModule():
    _bugun.stop()


def temizle():
    for t in ("inst", "bars", "bist", "ca", "fin", "kap", "kap_sym", "snap", "kv"):
        mdb.ex(f"DELETE FROM {t}")
    ca.clear()
    inst.clear()
    fin._mem.clear()
    X.forget()
    B._day.clear()
    market._snap.clear()


def gunler(n, bas=dt.date(2026, 1, 5)):
    out, d = [], bas
    while len(out) < n:
        if cal.is_trading_day(tr.ymd(d)):
            out.append(tr.ymd(d))
        d += dt.timedelta(days=1)
    return out


def hisse(kod, gun=(), kap=(), **meta):
    inst.upsert([{"kind": "EQ", "code": kod, "name": kod, "ccy": "TRY", "sector": "Deneme", "meta": meta or None}])
    i = inst.iid("EQ:" + kod)
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(i, d, c, c, c, c, 1000, 1000 * c) for d, c in zip(gun, kap)])
    return i


def olay(**k):
    x = dict(code="AAA", paid=0, bonus=0, cash=0, cash_net=None, price=None, cap0=None, cap1=None, factor=None, descr="")
    x.update(k)
    mdb.ex(f"INSERT INTO ca({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())
    ca.clear()


GERI = "Payların Geri Alınmasına İlişkin Bildirim"
SATIS = "Geri Alınan Payların Elden Çıkarılması"
ISLEM = "Pay Alım Satım Bildirimi"


def bildirim(idx, ts, konu, kod="AAA", ilgili="", cls="ODA", title="AAA SANAYİ A.Ş.", **k):
    """KAP listesindeki tek satır."""
    d = X.day_of(ts)
    x = dict(idx=idx, ts=ts, d=d, cls=cls, typ=cls, subject=konu, title=title, codes=kod, related=ilgili, **k)
    mdb.ex(f"INSERT INTO kap({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())
    for c in {c for c in (kod + "," + ilgili).split(",") if c}:
        mdb.ex("INSERT INTO kap_sym(code,idx) VALUES(?,?)", c, idx)


def kayit(idx, ts, k, rows, code="AAA", **x):
    """Çözülmüş işlem bildirimi."""
    r = dict({"v": X.VER, "k": k, "idx": idx, "d": X.day_of(ts), "ts": ts, "code": code, "who": "", "role": "ortak", "rows": rows, "note": "", "err": ""}, **x)
    cache.write(f"kapx:{idx}", r, "KAP", ts[:10])


def ham(konu, govde, baslik="AAA SANAYİ A.Ş.", kod="AAA", ilgili="", ts="2026.12.09 09:45:56", **k):
    """KAP'ın bildirim yanıtı."""
    return {"disclosure": {"disclosureBasic": dict({"disclosureIndex": 7, "publishDate": ts, "companyTitle": baslik, "title": konu, "summary": "", "disclosureClass": "ODA", "disclosureType": "ODA", "stockCode": kod, "relatedStocks": ilgili, "isLate": False}, **k),
                           "disclosureDetail": {}}, "disclosureBody": [govde], "attachments": []}


def satir(*hucre, sinif=""):
    return f'<tr class="{sinif}">' + "".join(f"<td>{h}</td>" for h in hucre) + "</tr>"


class Sayilar(unittest.TestCase):
    def test_sayi(self):
        for s, v in (("1.234.567,89", 1234567.89), ("% 57,22", 57.22), ("%2,999", 2.999), ("-950.000", -950000), ("(1.250)", -1250), ("77,421,198.78", 77421198.78), ("1.234", 1234), ("12.5", 12.5),
                     ("1,234", 1.234), ("5.788.800", 5788800), ("3,38 TL", 3.38), ("1.500.000 adet", 1500000), ("–12", -12), (0, 0), ("0,00", 0)):
            self.assertEqual(X.num(s), v, s)
        for s in ("", None, "-", "yok", "3,38 - 3,45", "12a"):
            self.assertIsNone(X.num(s), s)                         # okunamayan değer sıfır değildir

    def test_oran(self):
        self.assertEqual(X.rate("38.443"), 38.443)                  # ondalık noktayla yazılmış yüzde
        self.assertEqual(X.rate("% 0,186874"), 0.186874)
        self.assertEqual(X.rate("100"), 100)
        self.assertIsNone(X.rate("104,6"))
        self.assertIsNone(X.rate("5.788.800,00"))

    def test_gun(self):
        self.assertEqual(X.day("08/12/2026"), 20261208)
        self.assertEqual(X.day("22/12/2026 - 23/12/2026"), 20261223)
        self.assertEqual(X.day("3.1.2026 tarihli"), 20260103)
        self.assertIsNone(X.day("31.02.2026"))
        self.assertIsNone(X.day(None))
        self.assertEqual((X.day8("20210326000000"), X.day8("")), (20210326, None))


class Adlar(unittest.TestCase):
    def test_baslik_bicimi(self):
        for a, b in (("TÜRKİYE İŞ BANKASI A.Ş.", "Türkiye İş Bankası A.Ş."), ("MUSTAFA SÜRMEGÖZ", "Mustafa Sürmegöz"), ("Bank Of America Corporation", "Bank of America Corporation"), ("Of Çay A.Ş.", "Of Çay A.Ş."), ("ZERAY GYO A.Ş.", "Zeray GYO A.Ş."), ("AAA", "AAA")):
            self.assertEqual(X.pretty(a), b)

    def test_ayni_kisi(self):
        self.assertEqual(X.key_of("KOÇ HOLDİNG A.Ş."), X.key_of("Koç Holding Anonim Şirketi"))
        self.assertEqual(X.key_of("T. İŞ BANKASI A.Ş."), X.key_of("Türkiye İş Bankası A.Ş."))
        self.assertNotEqual(X.key_of("Koç Holding A.Ş."), X.key_of("Koç Finansal Hizmetler A.Ş."))

    def test_bozuk_isaret(self):
        self.assertEqual(X.marks("Şirketimiz A.Ş.?nin payı"), "Şirketimiz A.Ş.'nin payı")
        self.assertEqual(X.marks("https://a.b/?x=1"), "https://a.b/?x=1")
        self.assertEqual(X.marks("satır bir\nsatır iki"), "satır bir\nsatır iki")


class Govde(unittest.TestCase):
    def test_blok(self):
        h = ('<table><tr><td class="bgGreen">Başlık</td></tr></table><table>' + satir("Ad", "Değer") + satir("Özet Bilgi", "Kısa özet") + '<tr style="display: none"><td>gizli</td><td>x</td></tr>'
             + '<tr><td class="content-en">English</td><td>Tutar</td><td class="taxonomy-footnote">not</td></tr></table>')
        bs, cut = X.blocks(h)
        self.assertFalse(cut)
        self.assertEqual(bs[0], {"t": "h", "x": "Başlık"})
        self.assertEqual(bs[1], {"t": "kv", "x": [["Ad", "Değer"], ["Özet Bilgi", "Kısa özet"]]})
        self.assertNotIn("gizli", json.dumps(bs, ensure_ascii=False))
        self.assertNotIn("English", json.dumps(bs, ensure_ascii=False))

    def test_iki_katli_baslik(self):
        h = "<table>" + satir("", "Alım", "Satım", sinif="txtCenter th") + satir("08/12/2026", "10", "20", sinif="txtCenter") + satir("09/12/2026", "11", "21", sinif="txtCenter") + "</table>"
        self.assertEqual(X.blocks(h)[0], [{"t": "tb", "h": ["", "Alım", "Satım"], "x": [["08/12/2026", "10", "20"], ["09/12/2026", "11", "21"]]}])

    def test_satir_siniri(self):
        bs, cut = X.blocks("<table>" + satir("a", "b") * 30 + "</table>", limit=10)
        self.assertTrue(cut)
        self.assertEqual(len(bs[0]["x"]), 10)

    def test_kunye_ayiklanir(self):
        bs = [{"t": "h", "x": "Bildirim İçeriği"}, {"t": "kv", "x": [["Özet Bilgi", "Yeni iş"], ["Yapılan Açıklama Güncelleme mi?", "Evet"], ["Yapılan Açıklama Düzeltme mi?", "Hayır"], ["İlgili Şirketler", "[AAA, BBB]"], ["Tutar", "5"]]},
              {"t": "h", "x": "Açıklamalar"}, {"t": "p", "x": "Gövde. Yukarıdaki açıklamalarımızın, Sermaye Piyasası Kurulu'nun ilgili tebliğine uygun olduğunu beyan ederiz."}, {"t": "h", "x": "Boş başlık"}]
        out, info = X.tidy(bs, "Konu")
        self.assertEqual(out, [{"t": "kv", "x": [["Tutar", "5"]]}, {"t": "h", "x": "Açıklamalar"}, {"t": "p", "x": "Gövde."}])
        self.assertEqual((info["flags"], info["related"], info["summary"]), (["Güncelleme"], ["AAA", "BBB"], "Yeni iş"))

    def test_kayit(self):
        x = ham("Özel Durum Açıklaması (Genel)", "<table>" + satir("Özet Bilgi", "Yeni sözleşme") + "</table>", isLate=True)
        x["attachments"] = [{"fileName": "ek.PDF", "objId": "o1", "fileExtension": "PDF"}] * 2
        r = X.decode(x)
        self.assertEqual((r["idx"], r["ts"], r["codes"], r["late"], r["summary"]), (7, "2026-12-09 09:45:56", ["AAA"], True, "Yeni sözleşme"))
        self.assertEqual(r["files"], [{"id": "o1", "name": "ek.PDF", "ext": "pdf"}])                        # yinelenen ek bir kez


class Metin(unittest.TestCase):
    def test_fiyat(self):
        self.assertEqual(X.price_in("payların pay başına ortalama 3,38 TL fiyatla satılmıştır"), (None, None, 3.38))
        self.assertEqual(X.price_in("10,20 - 10,50 TL fiyat aralığından (ortalama 10,35 TL)"), (10.2, 10.5, 10.35))
        self.assertEqual(X.price_in("10,20 TL ile 10,50 TL arasında"), (10.2, 10.5, None))
        self.assertEqual(X.price_in("1.500 adet pay 12,40 TL fiyattan"), (None, None, 12.4))
        self.assertEqual(X.price_in("5,00 - 90,00 fiyat aralığı"), (None, None, None))                        # aralık olamayacak kadar geniş
        self.assertEqual(X.price_in(""), (None, None, None))

    def test_kim(self):
        self.assertEqual(X.who_in("Şirketimiz ortağı Mustafa Mertcan tarafından 50.000 adet pay alınmıştır."), "Mustafa Mertcan")
        self.assertEqual(X.who_in("AAA Sanayi A.Ş. tarafından yapılan işlem", "AAA SANAYİ A.Ş."), "")          # bildirimi yapan şirket ortak sayılmaz

    def test_cumleden_islem(self):
        t = ("08.12.2026 tarihinde Yönetim Kurulu Üyesi Ali Veli Kaya tarafından 12,40 TL fiyattan 1.500 adet pay satın alınmıştır.\n"
             "09.12.2026 tarihinde Genel Müdür Ayşe Nur Demir tarafından 12,60 TL fiyattan 2.000 adet pay satılmıştır.")
        a, b = X.from_text(t, 20261210)
        self.assertEqual((a["d"], a["b"], a["s"], a["px"], a["role"]), (20261208, 1500, 0, 12.4, "yonetici"))
        self.assertEqual((b["d"], b["b"], b["s"], b["px"]), (20261209, 0, 2000, 12.6))
        self.assertIn("Ali Veli Kaya", a["who"])
        self.assertEqual(X.from_text("Payların alımı ve satımı yapılmıştır.", 20261210), [])                    # yönü ve miktarı belli değil

    def test_rol(self):
        for ad, kw, r in (("Azimut Portföy Yönetimi A.Ş.", {}, "kurum"), ("Bank of America Corporation", {}, "yabanci"), ("Ali Kaya", {"post": "Yönetim Kurulu Başkanı"}, "yonetici"), ("Ali Kaya", {"post": "Ortak"}, "ortak"), ("BG Holding A.Ş.", {}, "ortak"),
                          ("Örnek Yapı Sanayi ve Ticaret Limited Şirketi", {}, "ortak"), ("AG Girişim Holding A.Ş.", {}, "ortak"), ("Örnek Investments Limited", {}, "yabanci"), ("Örnek Ekicileri Kooperatifi", {"post": "Muhasebe Müdürü"}, "ortak")):          # formdaki görev imzalayanındır
            self.assertEqual(X.role_of(ad, **kw), r, ad)


def pdf(sayfa):
    """Tek sayfalık, sıkıştırılmış akışlı küçük belge."""
    c = zlib.compress(sayfa.encode("cp1254"))
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1/Resources<</Font<</F1 5 0 R>>>>>>", b"<</Type/Page/Parent 2 0 R/Contents 4 0 R>>",
            b"<</Length %d/Filter/FlateDecode>>stream\n" % len(c) + c + b"\nendstream", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    return b"%PDF-1.4\n" + b"".join(b"%d 0 obj\n%s\nendobj\n" % (i + 1, o) for i, o in enumerate(objs)) + b"trailer<</Root 1 0 R>>"


class Belge(unittest.TestCase):
    def test_satir_ve_hucre(self):
        s = "BT /F1 10 Tf 50 700 Td (08.12.2026) Tj 100 0 Td (1.000) Tj 100 0 Td (Şirket \\(A\\)) Tj -200 -20 Td [(Top) -20 (lam)] TJ ET"
        self.assertEqual(X.pdf_lines(pdf(s)), [["08.12.2026", "1.000", "Şirket (A)"], ["Toplam"]])

    def test_bozuk_belge(self):
        self.assertEqual(X.pdf_lines(b"<html>"), [])
        self.assertEqual(X.pdf_lines(b"%PDF-1.4\n1 0 obj\n<</Type/Page/Contents 2 0 R>>\nendobj\n2 0 obj\n<</Filter/FlateDecode>>stream\nbozuk\nendstream\nendobj"), [])
        self.assertEqual(X.pdf_lines(pdf("BT /F9 10 Tf (x) Tj ( kapanmamis")), [])


class Form(unittest.TestCase):
    def test_denge(self):
        self.assertTrue(X._balanced({"a": 100, "b": 50, "s": 20, "z": 130}))
        self.assertFalse(X._balanced({"a": 100, "b": 50, "s": 20, "z": 150}))
        self.assertTrue(X._balanced({"a": None, "b": 50, "s": 0, "z": 150}))

    def test_satir(self):
        rows, lab, _ = X._form([["Ad Soyad / Ticaret Unvanı", ": Ali Kaya"], ["22.12.2026", "1.000", "0", "1.000", "5.000", "6.000", "0,5", "0,5", "0,6", "0,6"]])
        self.assertEqual(lab["ad soyad / ticaret unvani"], "Ali Kaya")
        self.assertEqual([(r["d"], r["b"], r["s"], r["a"], r["z"]) for r in rows], [(20261222, 1000, 0, 5000, 6000)])

    def test_bolunmus_sayi(self):
        """Dar sütunda uzun sayı alt satıra taşar; parçalar ancak denge tuttuğunda birleştirilir."""
        rows, _, _ = X._form([["256.500.479,", "256.501.479,"], ["22.12.2026", "1.000", "0", "1.000", "38,44", "38,44", "38,45", "38,45"], ["17", "17"]])
        self.assertEqual([(r["b"], r["a"], r["z"], r["ap"], r["zp"]) for r in rows], [(1000, 256500479.17, 256501479.17, 38.44, 38.45)])

    def test_tutmayan_satir_alinmaz(self):
        self.assertEqual(X._form([["22.12.2026", "1.000", "0", "1.000", "5.000", "9.000"]])[0], [])

    def test_yabanci_bicim(self):
        rows, _, _ = X._form([["22/12/2026", "4,440,000", "4,100,000", "340,000", "41,000,000", "41,340,000"]])
        self.assertEqual((rows[0]["b"], rows[0]["s"], rows[0]["z"]), (4440000, 4100000, 41340000))


class GeriAlim(unittest.TestCase):
    BAS = ("İşleme Konu Pay", "İşlem Tarihi", "İşleme Konu Payların Nominal Tutarı (TL)", "İşleme Konu Payların Sermayeye Oranı (%)", "İşlem Fiyatı (TL/Adet)")

    def setUp(self):
        temizle()
        self.G = gunler(60)
        hisse("AAA", self.G, [10.0] * 60)

    def cikar(self, konu, satirlar, metin=""):
        h = "<table>" + satir("İşlemi Gerçekleştiren Ortaklık", "AAA SANAYİ A.Ş.") + satir("Yönetim Kurulu Karar Tarihi", "05.01.2026") + satir("Geri Alım İçin Ayrılan Fonun Toplam Tutarı (TL)", "1.000.000") + "</table><p>" + "</p>"
        h += "<table>" + satir(f"<p>{metin}</p>") + "</table>" if metin else ""
        h += "<table>" + satir(*self.BAS, sinif="txtCenter th") + "".join(satir(*r, sinif="txtCenter") for r in satirlar) + "</table>"
        return X.record(X.decode(ham(konu, h)))

    def test_tablo(self):
        r = self.cikar(GERI, [("AAA, TRAAAA", "10/02/2026", "2.000", "0,02", "10,10"), ("AAA, TRAAAA", "09/02/2026", "1.000", "0,01", "10,00")])
        self.assertEqual((r["k"], r["code"], r["role"], r["err"]), ("geri", "AAA", "sirket", ""))
        self.assertEqual([(x["d"], x["b"], x["px"]) for x in r["rows"]], [(20260209, 1000, 10.0), (20260210, 2000, 10.1)])
        self.assertEqual((r["plan"]["d"], r["plan"]["budget"]), (20260105, 1000000))

    def test_fiyat_hucresi_yanlis(self):
        """Fiyat hücresine tutar yazılmış: metindeki fiyat, o da yoksa günün ortalaması."""
        t = "10.02.2026 tarihinde 2.000 adet pay, pay başına ortalama 10,38 TL fiyatla satılmıştır. Kamuoyuna saygıyla duyurulur."
        r = self.cikar(SATIS, [("AAA", "10/02/2026", "2.000", "0,02", "5.788.800")], t)
        self.assertEqual((r["k"], r["rows"][0]["s"], r["rows"][0]["pt"]), ("satis", 2000, 10.38))
        self.assertEqual(B.price_of("AAA", r["rows"][0])[0], 10.38)
        self.assertEqual(B.price_of("AAA", dict(r["rows"][0], pt=None))[0], 10.0)
        self.assertEqual(B.price_of("AAA", {"d": 20260210, "px": 10.2, "pt": 10.38})[0], 10.2)
        self.assertIsNone(B.price_of("BBB", {"d": 20260210, "px": None})[0])

    def test_metindeki_toplam(self):
        rows = [{"d": 20260209, "b": 1000, "pc": 0.01}, {"d": 20260210, "b": 2000, "pc": 0.02}]
        t = "Bugüne kadar geri alınan toplam 45.000 adet payın sermayeye oranı %0,45 olmuştur. Ayrılan fon 1.000.000 TL'dir."
        self.assertEqual(X.held(t, rows), [45000, 0.45])
        self.assertIsNone(X.held("Toplam 45.000 adet, oran %3,10", rows))                       # oran sermayeyle bağdaşmıyor

    def test_zincir(self):
        """Her bildirim programın bütün işlemlerini yineler; eskisi yalnız yeninin kapsamadığı günler için okunur."""
        satirlar = [{"idx": i, "d": d} for i, d in ((5, 20260220), (4, 20260212), (3, 20260211), (2, 20251015), (1, 20251010))]
        self.assertEqual(X.chain(satirlar, {}), ([], 5))
        rec = {5: {"rows": [{"d": 20260210}, {"d": 20260219}]}}
        self.assertEqual(X.chain(satirlar, rec)[1], 2)                                         # 4 ve 3 aynı programın içinde kalıyor
        rec[2] = {"rows": [{"d": 20251009}]}
        self.assertEqual(X.chain(satirlar, rec), ([rec[5], rec[2]], None))
        self.assertEqual(X.chain(satirlar, {5: {"rows": []}})[1], 4)                            # tablosu okunamayan bildirim zinciri kesmez

    def test_birlestirme(self):
        bildirim(1, "2026-02-09 18:30:00", GERI)
        bildirim(2, "2026-02-10 18:30:00", GERI)
        bildirim(3, "2026-02-16 09:10:00", SATIS)
        self.assertEqual((X.pending("AAA"), X.coverage("AAA")), ([2, 3], (0, 2)))
        p = {"d": 20260105, "type": "", "why": "", "span": "", "max": 5000, "budget": 1e6}
        kayit(2, "2026-02-10 18:30:00", "geri", [{"d": 20260209, "b": 1000, "px": 10.0, "pc": 0.01}, {"d": 20260210, "b": 2000, "px": 10.2, "pc": 0.02}], role="sirket", plan=p, held=[3000, 0.03])
        self.assertEqual(X.pending("AAA"), [3])                                                # ilk bildirimin işlemleri ikincide de var
        kayit(3, "2026-02-16 09:10:00", "satis", [{"d": 20260213, "s": 500, "px": 10.5}], role="sirket", plan=p, held=None)
        b = X.buybacks("AAA")
        self.assertEqual([(r["d"], r["b"], r["idx"]) for r in b["rows"]], [(20260209, 1000, 2), (20260210, 2000, 2)])
        self.assertEqual([(r["d"], r["s"]) for r in b["sales"]], [(20260213, 500)])
        self.assertEqual((b["held"]["n"], b["plans"][0]["budget"], b["next"], X.coverage("AAA")), (3000, 1e6, None, (2, 2)))
        self.assertEqual(X.all_buybacks()["AAA"], b)

    def test_pay_gruplari_karismaz(self):
        bildirim(1, "2026-02-10 18:30:00", GERI, kod="AAA,BBB")
        hisse("BBB", self.G, [20.0] * 60)
        kayit(1, "2026-02-10 18:30:00", "geri", [{"d": 20260209, "b": 1000, "px": 10.0}, {"d": 20260210, "b": 70, "px": 20.0, "code": "BBB"}], role="sirket", plan={})
        self.assertEqual([r["b"] for r in X.buybacks("AAA")["rows"]], [1000])
        self.assertEqual([r["b"] for r in X.buybacks("BBB")["rows"]], [70])

    def test_gun_sonu_deger(self):
        """Bölünmeden önceki alım bugünkü paya çevrilir; tutar ödendiği gibi kalır."""
        hisse("AAA", self.G, [10.0 if d < 20260302 else 5.0 for d in self.G])
        olay(d=20260302, typ="BEDELSIZ", bonus=1.0, cap0=100, cap1=200)
        v = B._enrich("AAA", [{"d": 20260210, "b": 1000, "s": 0, "px": 10.0}, {"d": 20260303, "b": 0, "s": 100, "px": 5.5}], 6.0)
        self.assertEqual([(r["q"], r["tl"], r["qa"], r["adj"]) for r in v], [(1000, 10000, 2000, 5.0), (-100, -550, -100, 5.5)])
        self.assertAlmostEqual(v[0]["now"], 20.0)
        self.assertAlmostEqual(v[0]["vs"], 100.0)
        self.assertAlmostEqual(B._avg(v), (2000 * 5 + 100 * 5.5) / 2100)


class Is(unittest.TestCase):
    """Toplu çözme işi: KAP yerine elle kurulmuş bildirimler."""

    class Baglam:
        later = None

        def step(self, *a):
            pass

        def sleep(self, s):
            pass

        def again(self, s):
            self.later = s

    def setUp(self):
        temizle()
        hisse("AAA", gunler(60), [10.0] * 60)
        for i in (1, 2, 3):
            bildirim(i, f"2026-02-1{i} 18:30:00", ISLEM)
        self.istek = []

    def kap(self, idx):
        self.istek.append(idx)
        x = X.decode(ham(ISLEM, "<table>" + satir("<p>Metin</p>") + "</table>", disclosureIndex=idx))
        return x

    def tur(self, **k):
        c = self.Baglam()
        with mock.patch.object(X, "notice", self.kap):
            return X.job_kapx(c, **k), c.later

    def test_kaldigi_yerden(self):
        self.assertEqual(self.tur(limit=2), ("2 bildirim çözüldü, 2 tanesinin işlem tablosu okunamadı, 1 bildirim kaldı", 1800))
        self.assertEqual(self.tur(limit=2)[1], None)
        self.assertEqual(self.tur(), ("yeni bildirim yok", None))
        self.assertEqual(self.istek, [3, 2, 1])                                                # yeniden eskiye, hiçbiri iki kez istenmez

    def test_kap_sinir_koyarsa(self):
        def kap(idx):
            if idx == 2:
                raise FetchError(errors.RATE, "", source="kap")
            return Is.kap(self, idx)
        c = self.Baglam()
        with mock.patch.object(X, "notice", kap):
            r = X.job_kapx(c)
            self.assertTrue(r.startswith("1 bildirim çözüldü") and "2 bildirim kaldı" in r and "Durdu" in r, r)
            self.assertEqual(c.later, 3600)
            with self.assertRaises(FetchError):                                                # hiç ilerleyemezse iş başarısız sayılır
                X.job_kapx(self.Baglam())

    def test_olmayan_bildirim_yeniden_istenmez(self):
        with mock.patch.object(X, "notice", mock.Mock(side_effect=FetchError(errors.NOTFOUND, "", source="kap"))) as m:
            X.job_kapx(self.Baglam())
            self.assertEqual((m.call_count, X.pending()), (3, []))
            self.assertTrue(all(x["err"] for x in X.records().values()))


class OrtakIslemi(unittest.TestCase):
    def setUp(self):
        temizle()
        hisse("AAA", gunler(60), [10.0] * 60)

    def test_iki_taraf_bildirirse(self):
        r = {"d": 20260209, "b": 1000, "s": 0, "a": 5000, "z": 6000, "px": 10.0}
        kayit(1, "2026-02-09 18:30:00", "islem", [r], who="ALİ KAYA")
        kayit(2, "2026-02-09 18:40:00", "islem", [r], who="")                                  # şirketin bildirimi, ad geçmiyor
        kayit(3, "2026-02-09 18:50:00", "islem", [r], who="Ali Kaya Holding A.Ş.")            # ortağın kendi bildirimi: gün sonu payı aynı
        kayit(4, "2026-02-09 18:55:00", "islem", [dict(r, a=100, z=1100)], who="Ayşe Demir")  # miktar aynı, kişi başka
        self.assertEqual(sorted(x["who"] for x in X.deals("AAA")), ["Ali Kaya Holding A.Ş.", "Ayşe Demir"])
        self.assertEqual(X.deals("AAA", 20260210), [])
        self.assertEqual(X.deals("BBB"), [])

    def test_okunamayan_bicim_yok_sayilir(self):
        kayit(1, "2026-02-09 18:30:00", "islem", [{"d": 20260209, "b": 1, "s": 0}], v=X.VER + 1)
        self.assertEqual(X.records(), {})

    def test_tablodan(self):
        bas = ("İşlem Tarihi", "Alım İşlemine Konu Payların Nominal Tutarı (TL)", "Satım İşlemine Konu Payların Nominal Tutarı (TL)", "İşlemlerin Net Nominal Tutarı (TL)", "Sahip Olunan Payların Gün Başı Nominal Tutarı (TL)", "Sahip Olunan Payların Gün Sonu Nominal Tutarı (TL)",
               "Sahip Olunan Payların Gün Başı Sermayeye Oranı (%)", "Sahip Olunan Payların Gün Sonu Sermayeye Oranı (%)")
        h = "<table>" + satir("<p>Ortağımız Mustafa Mertcan tarafından 48,00 - 48,40 TL fiyat aralığından pay alınmıştır. Bilgilerinize sunulur.</p>") + "</table>"
        h += "<table>" + satir(*bas, sinif="txtCenter th") + satir("09/02/2026", "50.000", "0", "50.000", "100.000", "150.000", "0,10", "0,15", sinif="txtCenter") + "</table>"
        r = X.record(X.decode(ham(ISLEM, h)))
        self.assertEqual((r["code"], r["who"], r["role"], r["err"]), ("AAA", "Mustafa Mertcan", "ortak", ""))
        z = r["rows"][0]
        self.assertEqual((z["d"], z["b"], z["s"], z["ap"], z["zp"], z["p0"], z["p1"]), (20260209, 50000, 0, 0.10, 0.15, 48.0, 48.4))
        self.assertNotIn("odd", z)

    def test_haftalik_toplam(self):
        rs = [{"d": 20260209, "role": "ortak", "tl": 5.0}, {"d": 20260213, "role": "ortak", "tl": -2.0}, {"d": 20260216, "role": "sirket", "tl": 7.0}, {"d": 20260217, "role": "ortak", "tl": None}]
        b = B._weekly(rs, "x")
        self.assertEqual({s["name"]: s["v"] for s in b["series"]}, {"Şirketin kendisi": [0.0, 7.0], "Ortaklar": [3.0, 0.0]})
        self.assertIsNone(B._weekly(rs[:2], "x"))                                              # tek hafta grafik olmaz


class PayGrubu(unittest.TestCase):
    """MKK formu şirketin bütün pay gruplarını birlikte anar; işlemin hangisinde yapıldığı fiyatından çıkar."""

    def setUp(self):
        temizle()
        self.g = gunler(5)
        for kod, c, sermaye in (("AAAA", 5000.0, 1.0), ("AAAB", 60.0, 100.0), ("AAAD", 36.0, 900.0)):
            hisse(kod, self.g, [c] * 5, oid="ortak-kimlik")
            mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,extra) VALUES(?,?,?)", "EQ:" + kod, c, json.dumps({"capital": sermaye}))
        self.addCleanup(mdb.ex, "DELETE FROM quotes")

    def yaz(self, idx, role="ortak", **fiyat):
        kayit(idx, f"{tr.iso(self.g[4])} 18:00:00", "mkk", [dict({"d": self.g[4], "b": 1000.0, "s": 0.0, "a": 0.0, "z": 1000.0, "p0": None, "p1": None, "px": None}, **fiyat)], code="AAAA", who=f"Kişi {idx}", role=role)

    def test_fiyati_tutan_grup(self):
        self.yaz(1, px=35.5)
        self.yaz(2, p0=59.0, p1=62.0)
        self.yaz(3)                                          # fiyat yok: ana pay
        self.yaz(4, p0=35.0, p1=62.0)                        # bir günün sınırlarına sığmayan aralık: birkaç grup birlikte
        self.yaz(5, px=900.0)                                # hiçbirine benzemiyor
        self.assertEqual({i: x["code"] for i, x in X.records().items()}, {1: "AAAD", 2: "AAAB", 3: "AAAD", 4: "AAAD", 5: "AAAD"})
        self.assertEqual((X.records()[4]["rows"][0]["p0"], B.price_of("AAAD", X.records()[4]["rows"][0])[0]), (None, 36.0))
        self.assertEqual([r["idx"] for r in X.deals("AAAB")], [2])

    def test_tek_grup_oldugu_gibi(self):
        hisse("BBBB", self.g, [10.0] * 5, oid="baska")
        kayit(6, f"{tr.iso(self.g[4])} 18:00:00", "mkk", [{"d": self.g[4], "b": 1.0, "s": 0.0, "px": 50.0}], code="BBBB")
        self.assertEqual(X.records()[6]["code"], "BBBB")

    def test_sakli_rol(self):
        """Eski kayıtta yabancı kurum ya da yönetici sayılmış yerli kuruluş okunurken düzelir."""
        for i, (ad, rol) in enumerate((("Örnek Ticaret Limited Şirketi", "yabanci"), ("Örnek Kooperatifi", "yonetici"), ("Örnek Bank plc", "yabanci"))):
            kayit(10 + i, f"{tr.iso(self.g[4])} 18:00:00", "islem", [{"d": self.g[4], "b": 1.0, "s": 0.0, "px": 36.0}], code="AAAD", who=ad, role=rol)
        self.assertEqual([X.records()[i]["role"] for i in (10, 11, 12)], ["ortak", "ortak", "yabanci"])


class Konu(unittest.TestCase):
    def test_obek_ve_agirlik(self):
        for s, k, w in (("Finansal Rapor", "rapor", 2), ("Pay Bazında Devre Kesici Bildirimi", "kesici", 0), (GERI, "geri", 1), (ISLEM, "islem", 2), ("Yeni İş İlişkisi", "is", 2), ("Kar Payı Dağıtım İşlemlerine İlişkin Bildirim", "temettu", 2),
                        ("Kar Dağıtım Politikası", "yonetim", 1), ("Pay Dışında Sermaye Piyasası Aracı İşlemlerine İlişkin Bildirim (Faiz İçeren)", "borc", 0), ("Finansal Takvim", "takvim", 2), ("Bilinmeyen Konu", "diger", 1)):
            self.assertEqual((X.topic(s), X.weight(s)), (k, w), s)
        self.assertEqual(X.weight(ISLEM, "DKB"), 1)                                            # her gün yinelenen büyük ortak bildirimi
        self.assertEqual(X.weight("Finansal Rapor", "FON"), 0)
        self.assertTrue(all(X.topic(n) for n in X.SUBJECTS))

    def test_finansal_takvim(self):
        x = {"body": [{"t": "tb", "h": ["Periyot", "Başlangıç", "Bitiş", "Finansal Rapor İlan Tarihi"], "x": [["Yıllık", "01.01.2026", "31.12.2026", "18.02.2027"], ["1. Çeyrek", "01.01.2027", "31.03.2027", "05.05.2027"], ["2. Çeyrek", "", "", ""]]}]}
        self.assertEqual(X.calendar(x), {(2026, 4): 20270218, (2027, 1): 20270505})

    def test_rapor_donemi(self):
        """Kaynağın dönem alanı serbesttir: raporda çeyrek (1–4), haftalık bildirimde hafta numarası, kimi kayıtta metin. Yalnız çeyrek dönem sayılır, ötekiler ekranı düşürmez."""
        ay = lambda y, p: X.donem({"year": y, "period": p})
        self.assertEqual([ay(2026, "3"), ay("2025", 4), ay(2026, " 1 ")], [202609, 202512, 202603])
        self.assertEqual([ay(2026, x) for x in ("9 Aylık", "", None, "0", "52", 5)] + [ay(None, "3"), ay("", "3"), ay("yok", "3")], [0] * 9)


class EnflasyonRaporu(unittest.TestCase):
    """KAP'taki finansal rapordan enflasyon muhasebesi."""
    GOVDE = lambda self, para, varlik, npp: {"body": [{"t": "kv", "x": [["Sunum Para Birimi", para]]}, {"t": "table", "x": [["TOPLAM VARLIKLAR", "1.500", varlik], ["Net Parasal Pozisyon Kazançları (Kayıpları)", *npp]]}]}

    def oku(self, *a):
        with mock.patch.object(X, "notice", return_value=self.GOVDE(*a)):
            return X.statement(1)

    def test_satirlar(self):
        self.assertEqual(self.oku("1.000 TL", "1.234", ("-5", "7")), {"nmp": True, "assets": 1234e3})
        self.assertEqual(self.oku("TL", "1.234.567", ("-5", "")), {"nmp": False, "assets": 1234567.0})
        self.assertEqual(self.oku("1.000 USD", "1.234", ("", "")), {"nmp": False, "assets": None})            # başka para birimi kıyaslanmaz

    def test_yalniz_belirsiz_sirkete_bakilir(self):
        temizle()
        mdb.ex("DELETE FROM fin_state")
        for k in ("KESIN", "BELIRSIZ", "RAPORSUZ"):
            mdb.ex("INSERT INTO fin_state(code,grp,last_ok) VALUES(?,'XI_29',1)", k)
        for i, k in ((11, "KESIN"), (12, "BELIRSIZ")):
            mdb.ex("INSERT INTO kap(idx,ts,d,subject,cls,year,period) VALUES(?,'2026-11-09 18:00:00',20261109,'Finansal Rapor','FR',2026,'3')", i)
            mdb.ex("INSERT INTO kap_sym(code,idx) VALUES(?,?)", k, i)
        ctx = mock.Mock()
        with mock.patch.object(X.fin, "load", side_effect=lambda c, fetch=False: mock.Mock(proof=c == "KESIN")), mock.patch.object(X, "statement", return_value={"nmp": True, "assets": 5.0}) as st:
            self.assertEqual(X.job_tms(ctx), "1 şirketin raporu okundu")
            st.assert_called_once_with(12)
            self.assertEqual(fin.verified(), {"BELIRSIZ": [12, 20263, True, 5.0]})
            self.assertEqual(X.job_tms(ctx), "belirsiz şirket yok")                      # aynı rapor bir daha istenmez


class GetiriTablosu(unittest.TestCase):
    """Dönem getirisi satırları."""

    def satir(self, sym, kind, own, seri):
        from bt.fn import _ortak
        with mock.patch.object(_ortak, "live_closes", side_effect=lambda s, start, adj="all", ccy="": seri[(s, ccy)]):
            return {r["n"]["v"] if isinstance(r["n"], dict) else r["n"]: r for r in _ortak.returns_table(None, sym, kind, own)["rows"]}

    def test_kendi_cinsinden_satir_yazilmaz(self):
        g = gunler(60)
        r = self.satir("CMD:GRAMALTIN", "CMD", "TRY", {("CMD:GRAMALTIN", x): (g, [100.0 + i for i in range(60)] if x != "ALTIN" else [1.0] * 60) for x in ("", "USD", "ALTIN", "REEL")})
        self.assertEqual(sorted(r), ["Dolar", "Reel (TÜFE)", "TL"])

    def test_durmus_hissede_endeks_ayni_gunde_kesilir(self):
        g = gunler(60)
        bir = [100.0] * 40
        r = self.satir("EQ:TERA", "EQ", "TRY", {**{("EQ:TERA", x): (g[:40], bir[:-1] + [110.0]) for x in ("", "USD", "ALTIN", "REEL")}, ("IDX:XU100", ""): (g, [100.0] * 40 + [200.0] * 20)})
        self.assertAlmostEqual(r["XU100"]["w1"], 0.0)                                    # endeksin sonradan ikiye katlanması sayılmaz
        self.assertAlmostEqual(r["XU100'e göre"]["w1"], 10.0)


class Tepki(unittest.TestCase):
    D = [20260202, 20260203, 20260204, 20260205, 20260206, 20260209]

    def test_hangi_gun_fiyatlar(self):
        self.assertEqual(X.first_index(self.D, "2026-02-03 11:00:00"), 1)                       # seans içinde: aynı gün
        self.assertEqual(X.first_index(self.D, "2026-02-03 19:30:00"), 2)                       # kapanıştan sonra: ertesi gün
        self.assertEqual(X.first_index(self.D, "2026-02-07 12:00:00"), 5)                       # hafta sonu: ilk işlem günü

    def test_getiri(self):
        c, b = [100, 110, 121, 121, 121, 133.1], [100, 100, 110, 110, 110, 110]
        r, x = X.move(self.D, c, b, "2026-02-03 19:30:00")
        self.assertAlmostEqual(r, 10.0)
        self.assertAlmostEqual(x, 0.0)
        self.assertAlmostEqual(X.move(self.D, c, b, "2026-02-03 19:30:00", 4)[0], 21.0)
        self.assertEqual(X.move(self.D, c, b, "2026-02-03 19:30:00", 5), (None, None))           # kapanış henüz yok
        self.assertEqual(X.move(self.D, c, b, "2026-02-02 11:00:00"), (None, None))             # öncesinde fiyat yok
        self.assertIsNone(X.move(self.D, c, [None] * 6, "2026-02-03 19:30:00")[1])

    def test_ozet(self):
        s = K.summary([10, None, -5, 1])
        self.assertEqual((s["n"], s["avg"], s["med"], s["hi"], s["lo"]), (3, 2, 1, 10, -5))
        self.assertAlmostEqual(s["win"], 200 / 3)
        self.assertAlmostEqual(s["abs"], 16 / 3)
        self.assertIsNone(K.summary([None]))

    def test_ilk_bildirim_esas(self):
        temizle()
        for i, ts, y, p in ((1, "2026-05-10 18:30:00", 2026, "1"), (2, "2026-05-20 10:00:00", 2026, "1"), (3, "2026-08-10 18:30:00", 2026, "2")):
            bildirim(i, ts, "Finansal Rapor", cls="FR", year=y, period=p)                       # 2 numara: düzeltilmiş rapor
        self.assertEqual({p: r["idx"] for p, r in K.reports("AAA").items()}, {202603: 1, 202606: 3})
        self.assertEqual({c: r["idx"] for c, r in K.season(202603).items()}, {"AAA": 1})
        self.assertEqual(K.reports("BBB"), {})


class Puan(unittest.TestCase):
    def setUp(self):
        temizle()
        ks = sorted({k for _, v in market.SCORE.values() for k in v})
        self.sn = {}
        for i in range(8):
            x = {k: float((i * (j + 3) * 7 + j) % 11 + 1) for j, k in enumerate(ks)}
            self.sn[f"H{i}"] = dict(x, grp="XI_29", sector="A" if i < 6 else "B", ey=5.0)
        self.sn["H7"].update(ey=-3.0)
        self.sn["H7"].pop("fk")                                                                 # zarar eden: F/K yok
        self.sn["H6"].pop("nde")
        market._scores(self.sn)

    def test_bilesenlerin_ortalamasi_puana_esit(self):
        for c in self.sn:
            for p in K.pillars(self.sn, c):
                v = [r["p"] for r in p["rows"] if r["p"] is not None]
                self.assertAlmostEqual(sum(v) / len(v), p["score"], msg=f"{c} {p['id']}")

    def test_eksik_deger(self):
        r = next(r for r in K.pillars(self.sn, "H7")[0]["rows"] if r["k"] == "fk")
        self.assertEqual((r["v"], r["p"]), (None, 0.0))
        self.assertIn("zarar", r["why"])
        r = next(r for p in K.pillars(self.sn, "H6") for r in p["rows"] if r["k"] == "nde")
        self.assertEqual((r["v"], r["p"]), (None, None))
        self.assertTrue(r["why"])

    def test_sira_ve_yon(self):
        n, m = K.rank(self.sn, self.sn, max(self.sn, key=lambda c: self.sn[c]["score"]), "score")
        self.assertEqual((n, m), (1, 8))
        ucuz = min((c for c in self.sn if "fk" in self.sn[c]), key=lambda c: self.sn[c]["fk"])
        self.assertGreater(K.standing(self.sn, list(self.sn), ucuz, "fk"), 80)                  # düşük F/K iyi
        self.assertIsNone(K.standing(self.sn, ["H0", "H1"], "H0", "fk"))                        # beşten az şirkette yüzdelik yok
        self.assertEqual(K.pct([1, 2, 2, 3], 2), 50)

    def test_guclu_zayif(self):
        for c in self.sn:
            up, dn = K.edges(self.sn, c)
            self.assertTrue(all(r["p"] >= 75 for r in up) and all(r["p"] <= 25 for r in dn))
            self.assertFalse({r["k"] for r in up} & {r["k"] for r in dn})

    def test_cok_payli_sirket_bir_kez(self):
        with mock.patch.object(inst, "main_class", lambda c: "H0" if c in ("H0", "H1") else c):
            self.assertEqual(K.peers(self.sn, "H2"), ["H0", "H2", "H3", "H4", "H5"])
            self.assertEqual(K.peers(self.sn, "H1"), ["H1", "H2", "H3", "H4", "H5"])           # kendi payı, ana payın yerine
            self.assertEqual(len(K.kin(self.sn, "H2")), 8)

    def test_altman(self):
        P = [202409, 202412, 202503, 202506, 202509]
        v = {p: {"1A": 400.0, "1BL": 1000.0, "2A": 200.0, "2B": 300.0, "2O": 500.0, "2OA": 100.0, "2OCD": 50.0, "2OCE": 100.0, "3C": 100.0 * (p % 100) // 3, "3DF": 20.0 * (p % 100) // 3} for p in P}
        hisse("AAA")
        mdb.many("INSERT OR REPLACE INTO fin(code,period,grp,n,data,fetched) VALUES('AAA',?,'XI_29',9,?,?)", [(p, json.dumps(x), time.time()) for p, x in v.items()])
        with mock.patch.object(K.series, "cpi_at", lambda ym: 100.0):
            f = fin.load("AAA", fetch=False)
            z, rows = K.altman(f)
            self.assertIsNotNone(z)
            self.assertAlmostEqual(z, sum(r["c"] for r in rows))
            self.assertAlmostEqual(z, metrics.ratios(f, f.last, 1000.0, 100.0, 0.0, 10.0)["z"])


class Temettu(unittest.TestCase):
    def setUp(self):
        temizle()

    def test_ayni_odeme_iki_kez_sayilmaz(self):
        g = lambda s: tr.to_date(s).toordinal()
        ev = [(g(20250402), 5.0), (g(20260330), 8.0)]
        self.assertEqual(K.year_sum(ev, g(20260401)), 8.0)                                      # geçen yılın ödemesi pencerede ama yenisi gelmiş
        self.assertEqual(K.year_sum(ev, g(20260329)), 5.0)
        self.assertEqual(K.year_sum([(g(20250601), 1.0), (g(20251201), 1.0), (g(20260525), 2.0)], g(20260526)), 3.0)      # yılda iki ödeme
        self.assertEqual(K.year_sum([], g(20260526)), 0)

    def test_verim_gecmisi(self):
        d = [20250401, 20250402, 20260329, 20260330, 20260401, 20270401]
        v = K.yield_history(d, [100.0, 100.0, 50.0, 100.0, None, 100.0], [{"d": 20250402, "gross": 5.0}, {"d": 20260330, "gross": 8.0}])
        self.assertEqual(v, [0.0, 5.0, 10.0, 8.0, None, 0.0])
        v = K.yield_history([20260410, 20260601, 20270701, 20270901], [100.0] * 4, [{"d": 20250402, "gross": 5.0}, {"d": 20260520, "gross": 8.0}])
        self.assertEqual(v, [5.0, 8.0, 0.0, 0.0])                                               # yıllık ödeme yedi hafta gecikti: arada verim sıfıra inmiş sayılmaz; hiç gelmeyen ödemede iner

    def test_kapanma_suresi(self):
        d = gunler(6)
        self.assertEqual(K.recovery(d, [100, 95, 97, 100, 90, 90], d[1]), (100, 3, 5))
        self.assertEqual(K.recovery(d, [100, 95, 97, 99, 90, 90], d[1]), (100, None, 5))
        self.assertEqual(K.recovery(d, [100] * 6, d[0]), (None, None, None))                    # öncesinde fiyat yok

    def test_ust_uste(self):
        self.assertEqual(K.streak([2021, 2023, 2024, 2025, 2026], 2026), 4)
        self.assertEqual(K.streak([2023, 2024, 2025], 2026), 3)                                 # bu yılın ödemesi henüz yapılmamış
        self.assertEqual(K.streak([2023, 2024], 2026), 0)
        self.assertEqual(K.streak([], 2026), 0)

    def test_yillar_ve_toplam(self):
        """Bedelsizden önceki ödeme bugünkü pay sayısına bölünür; şirketin ödediği toplam değişmez."""
        hisse("AAA", [20240409, 20240410, 20250630, 20250701, 20260409, 20260410], [40.0, 36.0, 40.0, 20.0, 30.0, 27.0])
        olay(d=20240410, typ="TEMETTU", cash=4.0, cash_net=3.4)
        olay(d=20250701, typ="BEDELSIZ", bonus=1.0, cap0=100, cap1=200)
        olay(d=20260410, typ="TEMETTU", cash=3.0, cash_net=2.55)
        with mock.patch.object(K, "cpi", lambda: lambda ym: 100.0), mock.patch.object(metrics, "capital", lambda c: 200.0):
            y = K.dividend_years("AAA", lambda d: 40.0)
            self.assertEqual([(r["y"], r["tl"], r["reel"], r["usd"]) for r in y], [(2024, 2.0, 2.0, 0.05), (2026, 3.0, 3.0, 0.075)])
            self.assertEqual(K.paid_total("AAA"), {2024: 400.0, 2026: 600.0})
            p = K.payers()["AAA"]
            self.assertEqual((p["years"], p["streak"], p["first"], p["last"], p["dps"]), (2, 1, 2024, 2026, 3.0))


class Tahmin(unittest.TestCase):
    def kart(self, **k):
        return dict({"v": isy.CARD_V, "est": [{"year": 2027, "actual": False, "sales": 120.0, "ebitda": 12.0, "net": 5.0, "pe": 8.0}, {"year": 2026, "actual": False, "sales": 110.0, "ebitda": 11.0, "net": -4.0, "pe": -9.0},
                                              {"year": 2025, "actual": True, "sales": 100.0, "ebitda": 10.0, "net": 3.0, "pe": 11.0}]}, **k)

    def test_tablo(self):
        t = F._estimates("YOK", self.kart())
        self.assertEqual([r["y"] for r in t["rows"]], ["2025", "2026 T", "2027 T"])
        self.assertEqual((t["rows"][0]["sales"], t["rows"][0]["pe"]), (100e6, 11.0))
        self.assertNotIn("pe", t["rows"][1])                                                    # zararda F/K anlamsız
        x = self.kart()
        x["est"] = [dict(e, year=e["year"] + 1) for e in x["est"]]                              # kaynak yıl başlığını kaydırmış
        self.assertEqual([r["y"] for r in F._estimates("YOK", x)["rows"]], ["2025", "2026 T", "2027 T"])
        self.assertIsNone(F._estimates("YOK", self.kart(v=1)))                                         # eski biçimde FAVÖK sütunu özkaynaktı
        self.assertIsNone(F._estimates("YOK", {}))

    def test_gerceklesen_yil_tablodan(self):
        """Gerçekleşen yıl kurumun değil şirketin tablosundan alınır; EE ve ANR aynı sayıyı yazar. Hep sıfır tahmin edilen kalem gösterilmez."""
        from bt.fn import mali
        f = mock.Mock(tms=False, real=lambda p: p, get=lambda k, p, v, m, to: {"rev": 90e6, "net": 2e6}.get(k))
        x = self.kart()
        x["est"] = [dict(e, prem=0.0) for e in x["est"]]
        t = mali.yillar(x, f)
        self.assertEqual((t["val"]["sales", 2025], t["val"]["net", 2025], t["val"]["ebitda", 2025], t["val"]["sales", 2026]), (90e6, 2e6, 10e6, 110e6))
        self.assertNotIn("prem", [k for k, _, _ in t["items"]])
        self.assertIsNone(mali.yillar({"est": [{"year": 2025, "actual": True, "sales": 1.0}]}, f))                  # tahmin yok, yalnız geçen yıl


class Ekranlar(unittest.TestCase):
    KOD = ("SKOR", "ERN", "DVD", "KAP", "ANR", "ORT", "ICR")

    def dene(self, params):
        for k in self.KOD:
            for p in params:
                r = fn.run(k, dict(p))
                e = r.get("error")
                self.assertIn((e or {}).get("kind"), (None, "bos", "kullanici"), f"{k} {p}: {e}")
                if not e:
                    self.assertNotIn("NaN", json.dumps(r))

    def test_bos_veri(self):
        temizle()
        self.dene([{}, {"a": "hede"}, {"s": "EQ:AAA"}])

    def test_kucuk_veri(self):
        temizle()
        inst.load_world()
        g = gunler(120, dt.date(2026, 6, 1))
        i = inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(inst.iid("IDX:XU100"), d, 100, 100, 100, 100 + n, 1, 1) for n, d in enumerate(g)])
        hisse("AAA", g, [10 + n / 50 for n in range(120)], title="AAA SANAYİ A.Ş.")
        olay(d=20260810, typ="TEMETTU", cash=0.5, cash_net=0.425)
        olay(d=20260901, typ="BEDELSIZ", bonus=0.5, cap0=100, cap1=150)
        bildirim(1, "2026-08-10 18:40:00", "Finansal Rapor", cls="FR", year=2026, period="2")
        bildirim(2, "2026-08-20 18:40:00", GERI)
        bildirim(3, "2026-08-21 18:40:00", ISLEM)
        kayit(2, "2026-08-20 18:40:00", "geri", [{"d": 20260819, "b": 1000, "px": 11.0, "pc": 0.01}, {"d": 20260820, "b": 500, "px": 11.0, "pc": 0.005}], role="sirket", plan={"d": 20260801, "budget": 1e6, "max": 5000}, held=None)
        kayit(3, "2026-08-21 18:40:00", "islem", [{"d": 20260821, "b": 100, "s": 0, "a": 1000, "z": 1100, "ap": 1.0, "zp": 1.1, "px": 11.0}], who="ALİ KAYA")
        self.dene([{}, {"s": "EQ:AAA"}, {"s": "IDX:XU100"}, {"a": "AAA"}])
        r = fn.run("ICR", {"s": "EQ:AAA"})
        self.assertNotIn("error", r)
        self.assertIn("Ali Kaya", json.dumps(r, ensure_ascii=False))
        r = fn.run("KAP", {"s": "EQ:AAA", "p": "400"})
        self.assertIn("Finansal Rapor", json.dumps(r, ensure_ascii=False))
        r = fn.run("DVD", {"s": "EQ:AAA"})
        self.assertIn("Bedelsiz %50", json.dumps(r, ensure_ascii=False))

    def test_baslangic_degeri_sinirini_asmaz(self):
        """Hesaplanan varsayılan değer kendi sınırının dışına düşerse ekran kapanmaz, sınır kullanılır; elle yazılan aşırı değer reddedilir."""
        c = fn.Ctx(fn.lookup("DCF"), {"b": "99"})
        self.assertEqual((c.num("a", "A", 72.0, 0, 50), c.num("d", "D", -9.0, 0, 50), c.num("e", "E", None, 0, 50)), (50, 0, None))
        self.assertRaises(errors.UserError, c.num, "b", "B", 1.0, 0, 50)

    def test_taninmayan_sozcuk_soylenir(self):
        temizle()
        hisse("AAA", gunler(5), [10.0] * 5)
        self.assertIn("hede", " ".join(fn.run("ICR", {"s": "EQ:AAA", "a": "hede"}).get("warn") or []))


if __name__ == "__main__":
    unittest.main()

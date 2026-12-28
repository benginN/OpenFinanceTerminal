"""Satışın ürüne, bölgeye, bölüme ve müşteriye dağılımı (bt/model/kirilim.py) ile GELIR ekranının cümleleri. Raporlar uydurmadır; biçimleri gerçek raporlardaki tuzakları taşır."""
import datetime as dt
import json
import time
import unittest
from unittest import mock

from bt import dil, fn
from bt.core import db, errors
from bt.core.db import mdb
from bt.core.errors import FetchError, Slow
from bt.fn import gelir as G
from bt.model import edgar, fin, inst, kirilim as K
from bt.sources import sec

db.init()
fn.load_all()

YIL = ("2024-09-28", "2025-09-27", "2026-09-26")
SATIS = "RevenueFromContractWithCustomerExcludingAssessedTax"
U, B, S, M = "srt:ProductOrServiceAxis", "srt:StatementGeographicalAxis", "us-gaap:StatementBusinessSegmentsAxis", "srt:MajorCustomersAxis"
KONS, OLCU, TUR, ARALIK = "srt:ConsolidationItemsAxis", "us-gaap:ConcentrationRiskByBenchmarkAxis", "us-gaap:ConcentrationRiskByTypeAxis", "srt:RangeAxis"


def rapor(olgu, para="USD", yil=YIL, ek=""):
    """[(kavram, {eksen: üye}, (yılların değeri)[, duyarlık])] → sayı dosyası. Oranlar "pure" birimiyle yazılır."""
    bag, sayi = {}, []
    for k, d, vs, *dec in olgu:
        for y, v in zip(yil[-len(vs):], vs):
            if v is None:
                continue
            i = bag.setdefault((tuple(d.items()), y), f"c{len(bag)}")
            oran = "Percentage" in k
            sayi.append(f'<us-gaap:{k} contextRef="{i}" unitRef="{"oran" if oran else "para"}" decimals="{dec[0] if dec else (2 if oran else -6)}">{v}</us-gaap:{k}>')
    ctx = "".join(f'<xbrli:context id="{i}"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>' + "".join(f'<xbrldi:explicitMember dimension="{a}">{u}Member</xbrldi:explicitMember>' for a, u in d)
                  + f"</xbrli:segment></xbrli:entity><xbrli:period><xbrli:startDate>{dt.date.fromisoformat(y) - dt.timedelta(363)}</xbrli:startDate><xbrli:endDate>{y}</xbrli:endDate></xbrli:period></xbrli:context>" for (d, y), i in bag.items())
    return (f'<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xmlns:us-gaap="http://fasb.org/us-gaap/2025"><link:schemaRef xlink:type="simple" xlink:href="d-20260926.xsd"/>{ctx}<xbrli:unit id="para"><xbrli:measure>iso4217:{para}</xbrli:measure></xbrli:unit>'
            f'<xbrli:unit id="oran"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>{"".join(sayi)}{ek}</xbrli:xbrl>').encode()


def etiket(ad):
    """{üye: raporda yazılan adı} → etiket dosyası"""
    s = "".join(f'<link:loc xlink:label="l{i}" xlink:href="d-20260926.xsd#{u.replace(":", "_")}Member"/><link:labelArc xlink:from="l{i}" xlink:to="e{i}"/>'
                f'<link:label xlink:label="e{i}" xlink:role="http://www.xbrl.org/2003/role/label">{t} [Member]</link:label>' + (f'<link:label xlink:label="e{i}" xlink:role="http://www.xbrl.org/2003/role/terseLabel">{t}</link:label>' if i % 2 else "")
                for i, (u, t) in enumerate(ad.items()))
    return f'<?xml version="1.0"?><link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">{s}</link:linkbase>'.encode()


def coz(olgu, ad=None, ev="US", **kw):
    h = K.oku(rapor(olgu, **kw))
    h["ad"] = ad or {}
    return K.coz(h, ev=ev)


m = lambda *v: tuple(None if x is None else int(x * 1e6) for x in v)
agac = lambda k, b, bolge=False: [(s.ic, str(s.ad), round(s.v[-1] / 1e6)) for s in G.satirlar(k, b, bolge)]

# Elma: iki ürün, dört bölge; bölgeler aynı zamanda bölümdür ve kârları yazılıdır
ELMA = [(SATIS, {}, m(400, 410, 480)), (SATIS, {U: "elma:IPhone"}, m(200, 210, 255)), (SATIS, {U: "us-gaap:Service"}, m(100, 110, 125)), (SATIS, {U: "elma:Wearables"}, m(100, 90, 100)),
        (SATIS, {S: "elma:AmericasSegment"}, m(170, 180, 200)), (SATIS, {S: "elma:EuropeSegment"}, m(100, 110, 128)), (SATIS, {S: "elma:GreaterChinaSegment"}, m(80, 70, 82)), (SATIS, {S: "elma:JapanSegment"}, m(50, 50, 70)),
        (SATIS, {B: "country:US"}, m(140, 150, 168)), (SATIS, {B: "country:CN"}, m(80, 70, 82)),
        ("OperatingIncomeLoss", {}, m(110, 115, 140)), *[("OperatingIncomeLoss", {S: f"elma:{s}Segment", KONS: "us-gaap:OperatingSegments"}, m(*v)) for s, v in (("Americas", (65, 70, 86)), ("Europe", (40, 45, 58)), ("GreaterChina", (30, 28, 35)), ("Japan", (24, 24, 33)))]]
ELMA_AD = {"elma:IPhone": "iPhone", "elma:Wearables": "Wearables, Home and Accessories", "elma:AmericasSegment": "Americas Segment", "elma:EuropeSegment": "Europe Segment", "elma:GreaterChinaSegment": "Greater China Segment", "elma:JapanSegment": "Japan Segment"}


class Oku(unittest.TestCase):
    def test_yalniz_yillik_ve_kendi_parasi(self):
        """Çeyrek ve bilanço günü alınmaz; aynı sayının daha duyarlı yazılmışı kalır; çevrilmiş ikinci para (TSMC: ABD doları) karışmaz."""
        ek = ('<xbrli:context id="q"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-06-28</xbrli:startDate><xbrli:endDate>2026-09-26</xbrli:endDate></xbrli:period></xbrli:context>'
              f'<us-gaap:{SATIS} contextRef="q" unitRef="para" decimals="-6">99000000</us-gaap:{SATIS}><xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
              '<us-gaap:Revenues contextRef="c2" unitRef="usd" decimals="-6">15000000</us-gaap:Revenues>')
        h = K.oku(rapor([(SATIS, {}, m(400, 410, 480)), (SATIS, {}, (None, None, 480_000_000 - 40), 0)], para="TWD", ek=ek))
        self.assertEqual((h["y"], h["ccy"], h["xsd"]), ([20240928, 20250927, 20260926], "TWD", "d-20260926.xsd"))
        self.assertEqual([(f[2], f[3]) for f in h["f"]], [(0, 400e6), (1, 410e6), (2, 480e6 - 40)])
        self.assertEqual(K.oku(rapor([("Assets", {}, m(1, 2, 3))])), {"y": [], "ccy": "", "xsd": "d-20260926.xsd", "f": []})
        self.assertIsNone(K.coz(K.oku(rapor([("OperatingIncomeLoss", {}, m(1, 2, 3))]))))

    def test_etiketler(self):
        self.assertEqual(K.etiketler(etiket(ELMA_AD), [*ELMA_AD, "elma:Yok"]), {u: t + (" [Member]" if i % 2 == 0 else "") for i, (u, t) in enumerate(ELMA_AD.items())})

    def test_adlar(self):
        """Standart ad ve bölge Türkçe, şirketin kendi adı olduğu gibi; etiketi olmayan üyenin kod adı sözcüklere ayrılır."""
        ad = {"x:A": "Greater China Segment [Member]", "x:B": "Automotive Revenues", "x:C": "Rest of Asia Pacific [Member]", "x:D": "Mounjaro®"}
        q = lambda u, bolge=False: K.adi(u, ad, bolge, "US")
        self.assertEqual([q("us-gaap:Service"), q("x:A", True), q("x:C", True), q("country:JP", True), q("us-gaap:NonUs", True)], ["Hizmetler", "Çin bölgesi", "Asya Pasifik'in kalanı", "Japonya", "ABD dışı"])
        self.assertEqual([q("x:A"), q("x:B"), q("x:D"), q("elma:IPhone"), q("elma:WearablesAndHome")], ["Greater China", "Automotive", "Mounjaro", "iPhone", "Wearables And Home"])
        self.assertTrue(all(isinstance(q(u), dil.Ham) for u in ("x:B", "x:D", "elma:IPhone")))                  # çeviriciye girmez
        self.assertNotIsInstance(q("us-gaap:Service"), dil.Ham)
        self.assertEqual([K.yer("us-gaap:Domestic", "", e) for e in ("US", "DE", "")], [("ABD", "US"), ("Almanya", "DE"), ("Yurt içi", "EV")])
        self.assertEqual((K.yer("elma:IPhone", "iPhone"), K.yer("x:Y", "International", "US"), K.yer("x:Y", "International", "DE")), (None, ("ABD dışı", "-US"), ("Uluslararası", "-EV")))


class Dagilim(unittest.TestCase):
    def test_ara_toplam(self):
        """Ara toplam üst satır olur, iki kez sayılmaz (Nvidia: veri merkezi = hesaplama + ağ)."""
        k = coz([(SATIS, {}, m(60, 130, 216)), *[(SATIS, {U: "nv:" + u}, m(*v)) for u, v in (("DataCenter", (47, 115, 194)), ("Compute", (38, 102, 162)), ("Networking", (9, 13, 32)), ("Gaming", (10, 12, 16)), ("Automotive", (3, 3, 6)))]])
        self.assertEqual(agac(k, k.urun), [(0, "Data Center", 194), (1, "Compute", 162), (1, "Networking", 32), (0, "Gaming", 16), (0, "Automotive", 6)])
        self.assertTrue(k.urun.tam)
        self.assertEqual([(str(s.ad), round(s.puan, 1)) for s in G.acik(k, k.urun)], [("Compute", 46.2), ("Networking", 14.6), ("Gaming", 3.1), ("Automotive", 2.3)])
        self.assertAlmostEqual(sum(s.puan for s in G.acik(k, k.urun)), 100 * (216 / 130 - 1))                    # puanların toplamı şirketin büyümesidir

    def test_urun_bolge_capraz(self):
        """Yalnız ürün × bölge yazan rapor (Lilly): ürünün toplamı bölgelerden bulunur, satır bölgelerini de taşır."""
        ic = {"li:Mounjaro": ((4, 8, 14), (1, 4, 9)), "li:Zepbound": ((0, 5, 13), None), "li:Trulicity": ((5, 4, 3), (2, 1, 1))}
        olgu = [(SATIS, {}, m(12, 22, 40)), (SATIS, {B: "country:US"}, m(9, 17, 30)), (SATIS, {B: "us-gaap:NonUs"}, m(3, 5, 10))]
        for u, (a, d) in ic.items():
            olgu += [(SATIS, {U: u, B: "country:US"}, m(*a))] + ([(SATIS, {U: u, B: "us-gaap:NonUs"}, m(*d))] if d else [])
        k = coz(olgu)
        self.assertEqual(agac(k, k.urun), [(0, "Mounjaro", 23), (0, "Zepbound", 13), (0, "Trulicity", 4)])
        self.assertEqual({K.adi(u, {}, True, "US"): v / 1e6 for u, v in k.urun.dal[0].yan.items()}, {"ABD": 14, "ABD dışı": 9})
        t = G._tablo(k, k.urun, "x", "Ürün")
        self.assertEqual([c["label"] for c in t["cols"]][-2:], ["ABD", "ABD dışı"])

    def test_eleme(self):
        """Bölümler arası satış düşülür; pay dış satışla, marj bölümün brüt satışıyla bulunur."""
        olgu = [(SATIS, {}, m(100, 110, 120))]
        for s, dis, brut, kar in (("Araba", (80, 90, 95), (90, 99, 110), (9, 10, 22)), ("Kredi", (20, 20, 25), (20, 20, 25), (4, 4, 5))):
            olgu += [(SATIS, {S: f"to:{s}Segment"}, m(*dis)), (SATIS, {S: f"to:{s}Segment", KONS: "us-gaap:OperatingSegments"}, m(*brut)), ("OperatingIncomeLoss", {S: f"to:{s}Segment", KONS: "us-gaap:OperatingSegments"}, m(*kar))]
        olgu += [(SATIS, {KONS: "us-gaap:IntersegmentElimination"}, m(-10, -9, -15)), ("OperatingIncomeLoss", {}, m(12, 13, 26))]
        k = coz(olgu)
        self.assertEqual([(str(s.ad), round(s.pay[-1], 1), b.ciro[-1] / 1e6, round(100 * b.kar[-1] / b.ciro[-1])) for b, s in G.bolumler(k)], [("Araba", 79.2, 110, 20), ("Kredi", 20.8, 25, 20)])
        self.assertEqual((k.kar, k.urun_bolum), ("Faaliyet kârı", True))

    def test_iki_bolunus(self):
        """Aynı eksende ikinci bir bölünüş ("ABD ve Kanada" ile içindeki ABD): toplamı aşan üye çıkarılır."""
        g = lambda u, v: (SATIS, {B: u}, m(*v))
        k = coz([(SATIS, {}, m(100, 120, 150)), g("country:US", (40, 45, 60)), g("me:UnitedStatesAndCanada", (45, 52, 68)), g("srt:Europe", (25, 30, 37)), g("srt:AsiaPacific", (30, 38, 45))])
        self.assertEqual(agac(k, k.bolge, True), [(0, "ABD ve Kanada", 68), (0, "Asya Pasifik", 45), (0, "Avrupa", 37)])
        self.assertEqual({u: v[-1] / 1e6 for u, v in k.ulke.items()}, {"US": 60})                                 # çıkarılan ülke yine bilinir
        self.assertEqual(G._ulkeler(k), "Tek başına açıklanan ülkeler: ABD %40.")

    def test_ayni_sayili_satirlar(self):
        """Üç yılı da aynı iki satır: tekrar yazılmışsa biri sayılır, ayrı satırlarsa ikisi de."""
        o = lambda t, *c: [(SATIS, {}, m(t, t, t)), (SATIS, {U: "x:A"}, m(60, 60, 60)), *[(SATIS, {U: f"x:{ad}"}, m(20, 20, 20)) for ad in c]]
        self.assertEqual([x[1] for x in agac(coz(o(80, "B", "C")), coz(o(80, "B", "C")).urun)], ["A", "B"])
        self.assertEqual([x[1] for x in agac(coz(o(100, "B", "C")), coz(o(100, "B", "C")).urun)], ["A", "B", "C"])

    def test_tutmayan_gosterilmez(self):
        """Parçalar satışı %1 içinde tutmuyorsa o dağılım gösterilmez."""
        o = lambda c: [(SATIS, {}, m(100, 100, 100)), (SATIS, {U: "x:A"}, m(60, 60, 60)), (SATIS, {U: "x:B"}, m(c, c, c))]
        self.assertIsNone(coz(o(30)).urun)
        self.assertEqual(G.cumleler(coz(o(30))), [])
        self.assertTrue(coz(o(39.5)).urun.tam)

    def test_genel_adlar(self):
        """"Ürünler" ve "Hizmetler" bir şey söylemez: altındakiler gösterilir."""
        k = coz([(SATIS, {}, m(100, 110, 130)), (SATIS, {U: "us-gaap:Product"}, m(70, 75, 85)), (SATIS, {U: "x:Telefon"}, m(50, 50, 55)), (SATIS, {U: "x:Tablet"}, m(20, 25, 30)), (SATIS, {U: "us-gaap:Service"}, m(30, 35, 45))])
        self.assertEqual([x[1] for x in agac(k, k.urun)], ["Telefon", "Hizmetler", "Tablet"])

    def test_musteriler(self):
        """Satışın payı alınır; alacak, tedarikçi ve "hiçbir müşteri %10'u geçmiyor" cümlesindeki eşik karışmaz."""
        q = lambda musteri, v, olcu="us-gaap:SalesRevenueNet", tur="us-gaap:CustomerConcentrationRisk", **ek: ("ConcentrationRiskPercentage1", dict({M: musteri, OLCU: olcu, TUR: tur}, **ek), v)
        satis = [(SATIS, {}, m(100, 110, 120))]
        k = coz(satis + [q("x:CustomerA", (None, .12, .22)), q("x:CustomerTwo", (.13, .11, .14)), q("x:CustomerB", (.5, .5, .5), "us-gaap:AccountsReceivable"), q("x:SupplierA", (.4, .4, .4), tur="us-gaap:SupplierConcentrationRisk"), q("x:NoCustomer", (.1, .1, .1))])
        self.assertEqual([(str(x.ad), x.pay, x.kac) for x in k.musteri], [("Customer A", [None, .12, .22], 1), ("Customer Two", [.13, .11, .14], 1)])
        self.assertEqual(G.musteri(k), "Satışın %22'si tek müşteriden geliyor (Customer A); payı %10'u geçen 2 müşterinin toplamı %36.")
        k = coz(satis + [q("x:ThreeLargestWholesalers", (.16,), **{ARALIK: "srt:Minimum"}), q("x:ThreeLargestWholesalers", (.24,), **{ARALIK: "srt:Maximum"})])
        self.assertEqual((k.musteri[0].kac, k.musteri[0].pay[-1], k.musteri[0].en), (3, .16, .24))
        self.assertEqual(G.musteri(k), "En büyük 3 müşterinin her biri satışın %16 ile %24 arasında bir bölümünü alıyor.")
        self.assertEqual(G._musteri(k)["rows"][0]["p2"]["t"], "%16 ile %24 arası")
        for v, ne in ((.099, ""), (.1, "Satışın %10'u tek müşteriden geliyor: Customer A.")):
            self.assertEqual(G.musteri(coz(satis + [q("x:CustomerA", (v,))])), ne)
        self.assertEqual(G.musteri(coz(satis + [q("x:TenLargestCustomers", (.61,))])), "Satışın %61'i yalnız 10 müşteriden geliyor.")
        self.assertEqual(G.musteri(coz(satis + [q("x:TenLargestCustomers", (.49,))])), "")


class Cumle(unittest.TestCase):
    def test_elma(self):
        k = coz(ELMA, ELMA_AD)
        self.assertEqual(G.cumleler(k), ["Satışın %53'ü iPhone.", "Satış bir yılda %17,1 arttı; en çok büyüten parça iPhone (+11,0 puan).", "En büyük pazar Amerika kıtası: %42.", "Çin'in payı %17, iki yıl önce %20 idi."])
        self.assertEqual(G.kisa(k), ["Satışın %53'ü iPhone.", "En büyük pazar Amerika kıtası: %42.", "Çin'in payı %17."])
        self.assertEqual((k.bolge_bolum, [str(s.ad) for _, s in G.bolumler(k)]), (True, ["Amerika kıtası", "Avrupa", "Çin bölgesi", "Japonya"]))
        self.assertEqual({y: round(100 * p) for y, p in K.dagilim(k).items()}, {"US": 35, "+LA": 7, "+EM": 27, "CN": 17, "+AP": 15})                  # Amerika kıtasının içindeki ABD ayrılır

    def test_buyume(self):
        """En hızlı büyüyen, satışın en az %5'iyse ve büyümeyi en çok taşıyan parça değilse söylenir; %1'den küçük değişimde büyüme cümlesi yok."""
        o = lambda t, a, b, c: [(SATIS, {}, m(100, *t)), (SATIS, {U: "x:Alfa"}, m(80, *a)), (SATIS, {U: "x:Beta"}, m(16, *b)), (SATIS, {U: "x:Gama"}, m(4, *c))]
        self.assertEqual(G.cumleler(coz(o((100, 120), (80, 92), (16, 23), (4, 5))))[1:], ["Satış bir yılda %20,0 arttı; en çok büyüten parça Alfa (+12,0 puan).", "En hızlı büyüyen parça Beta: +%44."])
        self.assertEqual(G.cumleler(coz(o((100, 120), (80, 97.5), (16, 17), (4, 5.5))))[1:], ["Satış bir yılda %20,0 arttı; en çok büyüten parça Alfa (+17,5 puan)."])                  # Gama %38 büyüdü ama satışın %4,6'sı
        self.assertEqual(G.cumleler(coz(o((100, 90), (80, 68), (16, 18), (4, 4))))[1:], ["Satış bir yılda %10,0 azaldı; en çok düşüren parça Alfa (−12,0 puan).", "En hızlı büyüyen parça Beta: +%13."])
        self.assertEqual(G.cumleler(coz(o((100, 100.5), (80, 80.5), (16, 16), (4, 4)))), ["Satışın %80'i Alfa."])
        self.assertIn("Satış bir yılda, enflasyon ayıklanınca, %20,0 arttı", G.cumleler(coz(o((100, 120), (80, 92), (16, 23), (4, 5)), para="TRY"))[1])                  # enflasyon muhasebesi

    def test_pay_oynadiysa(self):
        g = lambda us, cn: coz([(SATIS, {}, m(100, 100, 100)), (SATIS, {B: "country:US"}, m(*us)), (SATIS, {B: "country:CN"}, m(*cn)), (SATIS, {B: "us-gaap:NonUs"}, m(*[100 - a - b for a, b in zip(us, cn)]))])
        self.assertEqual(G.pazar(g((60, 60, 60.9), (6, 6, 5.1))), ["En büyük pazar ABD: %61.", "Çin'in payı %5; iki yıldır aşağı yukarı aynı."])
        self.assertEqual(G.pazar(g((60, 60, 61), (6, 6, 5))), ["En büyük pazar ABD: %61, iki yıl önce %60 idi.", "Çin'in payı %5, iki yıl önce %6 idi."])
        self.assertEqual(G.pazar(g((60, 60, 61), (4.9, 4, 4))), ["En büyük pazar ABD: %61, iki yıl önce %60 idi."])                                     # Çin üç yılda da %5'in altında
        self.assertEqual(G.pazar(g((20, 20, 20), (60, 60, 65))), ["Çin'in payı %65, iki yıl önce %60 idi."])                                             # en büyük pazar Çin'in kendisi

    def test_kar_satistan_ayrilinca(self):
        """AWS satışın %18'i, kârın %57'si"""
        o = lambda a, b: [(SATIS, {}, m(100, 100, 100)), (SATIS, {S: "am:AWS"}, m(18, 18, 18)), (SATIS, {S: "am:Perakende"}, m(82, 82, 82)), ("OperatingIncomeLoss", {S: "am:AWS"}, m(a, a, a)), ("OperatingIncomeLoss", {S: "am:Perakende"}, m(b, b, b))]
        self.assertEqual(G.karli(coz(o(57, 43))), "AWS satışın %18'i ama bölümlerin toplam kârının %57'si.")
        self.assertEqual(G.karli(coz(o(32, 68))), "")                                                                                                  # fark 14 puan
        self.assertEqual(G.karli(coz(o(33, 67))), "AWS satışın %18'i ama bölümlerin toplam kârının %33'ü.")
        self.assertEqual(G.karli(coz(o(20, -5))), "AWS satışın %18'i; öteki bölümler zararda olduğu için kârın tamamı ondan geliyor.")
        self.assertEqual(G.karli(coz(o(-5, -6))), "")


class Ekran(unittest.TestCase):
    """Uydurma SEC yanıtlarıyla ekranın kendisi, DES'teki bölüm ve cüzdan"""

    def setUp(self):
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE substr(k,1,4)='sec:'")
        self.addCleanup(mdb.ex, "DELETE FROM inst WHERE grp='ZKIR' OR code='ZFON'")
        self.addCleanup(mdb.ex, "DELETE FROM fin WHERE code LIKE 'ZK%'")
        self.addCleanup(mdb.ex, "DELETE FROM fin_state WHERE code LIKE 'ZK%'")
        for f in (inst.clear, edgar._cik.clear, K._bellek.clear, fin._mem.clear):
            self.addCleanup(f)
        for sym, kind, code, grp in (("US:ZELM", "US", "ZELM", "ZKIR"), ("US:ZYOK", "US", "ZYOK", "ZKIR"), ("US:ZFON", "US", "ZFON", "ETF"), ("EQ:ZKIHR", "EQ", "ZKIHR", "ZKIR"), ("EQ:ZKBNK", "EQ", "ZKBNK", "ZKIR")):
            mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy,grp,active,meta,fold) VALUES(?,?,?,?,?,?,1,'{}',?)", sym, kind, code, code + " AŞ", "TRY" if kind == "EQ" else "USD", grp, code.lower())
        inst.clear()
        edgar.numaralar().update({"ZELM": 99999})
        K._bellek.clear()
        q = [202512 - 100 * y + d for y in range(6) for d in (0, -3, -6, -9)]
        for kod, grp, tablo in (("ZKIHR", "XI_29", {"3C": 100.0, "4BC": 40.0, "4BD": 60.0, "3Z": 5.0}), ("ZKBNK", "UFRS", {"3CE": 100.0, "3C": 70.0, "3CA": 40.0, "3CC": -10.0, "3ZA": 9.0})):
            for p in q:
                oran = (p % 100) / 12 * (1.0 if p // 100 == 2025 else 0.8)
                v = {a: b * 1e6 * oran for a, b in tablo.items()}
                if kod == "ZKIHR" and p // 100 < 2025:
                    v["4BC"], v["4BD"] = v["3C"] / 2, v["3C"] / 2
                mdb.ex("INSERT OR REPLACE INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,?,9,?,1)", kod, p, grp, json.dumps(v))
            mdb.ex("INSERT OR REPLACE INTO fin_state(code,grp,last_try,last_ok,last_period,first_period) VALUES(?,?,?,?,202512,?)", kod, grp, time.time(), time.time(), q[-1])
        fin._mem.clear()

    LISTE = {"name": "Elma", "sic": "3571", "fiscalYearEnd": "0926", "category": "", "filings": {"files": [], "recent": {
        "accessionNumber": ["0000099999-26-000009", "0000099999-26-000008"], "form": ["10-Q", "10-K"], "filingDate": ["2026-11-02", "2026-10-30"], "reportDate": ["2026-06-27", "2026-09-26"], "acceptanceDateTime": ["2026-11-02T21:30:23.000Z", "2026-10-30T10:01:36.000Z"],
        "items": ["", ""], "primaryDocument": ["q.htm", "elma-20260926.htm"], "primaryDocDescription": ["", ""], "isXBRL": [1, 1], "size": [1, 1]}}}

    def sahte(self, **degis):
        """SEC'in yanıtları: bildirim listesi, sayı dosyası, etiket dosyası"""
        dosya = dict({"elma-20260926_htm.xml": rapor(ELMA), "d-20260926_lab.xml": etiket(ELMA_AD)}, **degis)

        def belge(cik, no, ad, expect="bytes", **kw):
            if ad not in dosya:
                raise FetchError(errors.NOTFOUND)
            if isinstance(dosya[ad], Exception):
                raise dosya[ad]
            return dosya[ad]
        a, b = mock.patch.object(sec, "dosyalar", return_value=self.LISTE), mock.patch.object(sec, "belge", side_effect=belge)
        self.addCleanup(b.stop)
        self.addCleanup(a.stop)
        return a.start(), b.start()

    def ac(self, sym, kod="GELIR"):
        r = fn.run(kod, {"s": sym})
        self.assertFalse(r.get("error"), r.get("error"))
        return r["blocks"]

    def hepsi(self, bs):
        """İç içe bloklar düz liste olarak"""
        return [x for b in bs if b for x in ([b] if b["t"] not in ("row", "stack") else self.hepsi(b["blocks"]))]

    def test_ekran(self):
        _, belge = self.sahte()
        bs = self.hepsi(self.ac("US:ZELM"))
        self.assertEqual([b.get("title") or b["t"] for b in bs], ["note", "Ürünlere göre satış", "Satışın +%17,1 değişimi hangi parçadan geldi, puan", "Yıllara göre, ürünler", "Bölgelere göre satış", "Satışın +%17,1 değişimi hangi bölgeden geldi, puan",
                                                                 "Yıllara göre, bölgeler", "Bölümler ne kazandırıyor", "Kaynak"])
        t = bs[1]["rows"]
        self.assertEqual([(str(r["ad"]), round(r["pay"], 1), round(r["puan"], 1)) for r in t], [("iPhone", 53.1, 11.0), ("Hizmetler", 26.0, 3.7), ("Wearables, Home and Accessories", 20.8, 2.4)])
        self.assertEqual(t[0]["v"]["url"], "https://www.sec.gov/Archives/edgar/data/99999/000009999926000008/elma-20260926.htm")                    # sayı belgeye götürür
        self.assertEqual([s["name"] for s in bs[3]["series"]], ["iPhone", "Hizmetler", "Wearables, Home and Accessories"])
        n = belge.call_count
        self.ac("US:ZELM", "SEG")                                                                                                                       # İngilizce adı; ikinci açılış elden
        self.assertEqual(belge.call_count, n)

    def test_eski_raporun_dosya_adi(self):
        """2019 öncesinde sayı dosyasının adı belgeninkinden türemez: klasör listesinden bulunur."""
        self.sahte(**{"elma-20260926_htm.xml": FetchError(errors.NOTFOUND), "index.json": json.dumps({"directory": {"item": [{"name": n} for n in ("elma-20260926_lab.xml", "elma-20260926.xml", "R1.htm")]}}).encode(), "elma-20260926.xml": rapor(ELMA)})
        self.assertEqual(K.al("US:ZELM").T[-1], 480e6)

    def test_kayit_yoksa(self):
        """SEC'e rapor vermeyen şirkette ve fonda duvar yok: neden olmadığı ve gidilecek yer yazar."""
        self.assertIn("yıllık raporunu SEC'e vermiyor", self.ac("US:ZYOK")[0]["text"])
        self.assertIn("bir fondur", str(self.ac("US:ZFON")[0]["text"]))

    def test_des_bolumu(self):
        """DES beklemez: veri yolda ise söyler, gelince iki çubuk; SEC geri çevirirse adres kutusu."""
        c = mock.Mock(r=inst.get("US:ZELM"), sym="US:ZELM", code="ZELM")
        with mock.patch.object(K, "al", side_effect=Slow()):
            self.assertIn("SEC'ten alınıyor", G.kucuk(c)[0]["text"])
        with mock.patch.object(K, "al", side_effect=FetchError(errors.BLOCKED, status=403)):
            self.assertEqual([b["t"] for b in G.kucuk(c)], ["note", "form"])
        with mock.patch.object(K, "al", side_effect=FetchError(errors.TRANSIENT)):
            self.assertEqual(G.kucuk(c), [])
        with mock.patch.object(K, "al", return_value=None):
            self.assertEqual(G.kucuk(c), [])
        self.sahte()
        bs = self.hepsi(G.kucuk(c))
        self.assertEqual([b.get("title") for b in bs], ["", "Para nereden geliyor: ürünler", "Para nereden geliyor: bölgeler"])
        self.assertEqual(bs[0]["text"], "Satışın %53'ü iPhone. En büyük pazar Amerika kıtası: %42. Çin'in payı %17. `US:ZELM GELIR|Ayrıntısı`")
        self.assertEqual([round(v) for v in bs[2]["series"][0]["v"]], [42, 27, 17, 15])

    def test_borsa_istanbul(self):
        """Yurt içi ve yurt dışı satış; bankada gelir kalemleri. Son rapor yıl sonuysa ayrıca "son 12 ay" çubuğu yok."""
        y = K.yerli(fin.load("ZKIHR", fetch=False))
        self.assertEqual((y.tur, [ad for ad, _ in y.p], [round(y.pay(0, j)) for j in range(len(y.y))], round(y.kapsam(), 3)), ("XI_29", ["Yurt dışı", "Yurt içi"], [50, 50, 50, 50, 60], 1.0))
        bs = self.hepsi(self.ac("EQ:ZKIHR"))
        self.assertRegex(str(bs[0]["text"]), r"^Satışın %60'ı yurt dışından; 2021 yılında %50 idi\.")
        self.assertEqual((bs[2]["cats"], [s["name"] for s in bs[2]["series"]]), (["2021", "2022", "2023", "2024", "2025"], ["Yurt dışı", "Yurt içi"]))
        c = mock.Mock(r=inst.get("EQ:ZKBNK"), sym="EQ:ZKBNK", code="ZKBNK")
        s = G.yerli_cumle(c, K.yerli(fin.load("ZKBNK", fetch=False)))
        self.assertEqual(s[:3], ["Gelirin en büyük parçası Net faiz geliri: %70.", "İkincisi Net ücret ve komisyon: %40.", "Ticari kâr/zarar ise eksi: gelirin %10 kadarını götürüyor."])

    def test_cuzdan(self):
        """Hisseler merkezlerine göre değil, sattıkları yere göre dağılır; satışının yeri bilinmeyenin payı ayrıca yazar."""
        self.sahte()
        z = K.portfoy([("US:ZELM", 500.0), ("US:ZELM", 100.0), ("EQ:ZKIHR", 200.0), ("EQ:ZKBNK", 100.0), ("US:ZFON", 100.0), ("US:ZYOK", -50.0)])
        self.assertEqual((z.toplam, round(z.bilinen), z.yok, z.yolda), (1000.0, 800, ["EQ:ZKBNK", "US:ZFON"], []))
        self.assertAlmostEqual(z.pay("US"), 100 * 600 * 168 / 480 / 800)
        self.assertAlmostEqual(z.pay("CN"), 100 * 600 * 82 / 480 / 800)
        self.assertAlmostEqual(z.pay("TR"), 100 * 200 * 0.4 / 800)
        self.assertAlmostEqual(sum(z.pay(y) for y in z.yer), 100)
        self.assertEqual(z.kim["TR"], [("EQ:ZKIHR", 80.0)])
        self.assertEqual(G.cuzdan_cumle(z), ["Hisselerindeki paranın %26'sı ABD'deki satışa dayanıyor.", "%13'ü Çin'deki satışa dayanıyor, en çok ZELM üzerinden.", "Paranın %20'si bu hesapta yok: o şirketlerin satışını nerede yaptığı bilinmiyor."])
        self.assertEqual([b["t"] for b in G.cuzdan([("US:ZELM", 1.0)])], ["note", "table"])
        self.assertEqual(G.cuzdan_cumle(K.portfoy([("US:ZELM", 40.0), ("EQ:ZKBNK", 60.0)])), [])                                                 # yarısından azı biliniyor
        self.assertEqual(K.portfoy([]).pay("US"), 0.0)

    def test_cuzdan_bekletmez(self):
        """Raporu elde olmayanlar arkada istenir; bir seferde en çok dördü sorulur."""
        with mock.patch.object(K, "al", side_effect=Slow()) as al, mock.patch.object(K, "elde", return_value=False):
            mdb.many("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy,grp,active,meta,fold) VALUES(?,'US',?,?,'USD','ZKIR',1,'{}',?)", [(f"US:ZB{i}", f"ZB{i}", f"ZB{i}", f"zb{i}") for i in range(7)])
            inst.clear()
            z = K.portfoy([(f"US:ZB{i}", 10.0 - i) for i in range(7)])
            self.assertEqual((al.call_count, len(z.yolda), z.yok, z.bilinen), (4, 7, [], 0))
            self.assertEqual([b and b["text"] for b in G.cuzdan([(f"US:ZB{i}", 1.0) for i in range(7)])], [None, "7 şirketin raporu SEC'ten alınıyor; gelince hesaba girer."])


if __name__ == "__main__":
    unittest.main()

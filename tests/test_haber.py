"""Haber: ayıklama, şirkete bağlama, aynı olay, arşiv, fiyata bağlama, günün konuları ve N ekranı. Başlıklar uydurma, beklenen sayılar elle hesaplanmış."""
import json
import statistics
import types
import unittest
import zlib
from unittest import mock

from bt import dil, fn
from bt.core import cache, settings, tr
from bt.core.db import mdb
from bt.model import bars, borsa, dunya as D, gun, haber as M, haberad, inst, kiyas
from bt.sources import news
from tests.sahte import Dunya, an, gunler, hisse

fn.load_all()

ADRES = {"dunya": "https://www.dunya.com/{}/yazi-1", "milliyet": "https://www.milliyet.com.tr/{}/yazi-1", "aa": "https://www.aa.com.tr/tr/{}/yazi-1/1", "guardian": "https://www.theguardian.com/{}/2026/dec/24/yazi", "nyt": "https://www.nytimes.com/2026/12/24/{}/yazi.html",
         "ft": "https://www.ft.com/{}/1", "inv": "https://tr.investing.com/{}/yazi", "bbc": "https://www.bbc.com/{}/articles/1", "fed": "https://www.federalreserve.gov/{}/1.htm"}


def yazi(t, bolum="ekonomi", src="dunya"):
    return {"title": t, "url": ADRES[src].format(bolum), "src": src, "name": news.FEEDS[src][0], "lang": news.FEEDS[src][2]}


_no = [0]


def h(s, t, src="guardian", **k):
    """Havuzdaki gibi bir haber: saat Türkiye saatiyle değil UTC ile verilir."""
    _no[0] += 1
    return dict({"ts": an(s), "title": t, "url": f"https://ornek.test/{src}/{_no[0]}", "src": src, "name": news.FEEDS[src][0], "lang": news.FEEDS[src][2]}, **k)


def bloklar(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from bloklar(v)
    elif isinstance(x, list):
        for v in x:
            yield from bloklar(v)


def sifirla(t):
    """Boş arşiv; şirket adları sözlüğü testin kendi kütüğünden kurulur."""
    for x in ("haber", "haber_sym"):
        mdb.ex(f"DELETE FROM {x}")
    M._say.clear()
    haberad._soz["v"] = -1
    t.addCleanup(haberad._soz.update, v=-1)


class Suzgec(unittest.TestCase):
    """Hangi yazı piyasa haberi, hangisi değil ve neden"""

    def test_haber(self):
        for t, bolum, src in (
                ("Sıradan bir başlık", "sirketler", "dunya"), ("Asgari ücret için ilk toplantı yapıldı", "gundem", "dunya"), ("ENFLASYON DÜŞÜYOR", "gundem", "dunya"), ("Konya'da 2 milyar liralık yatırım", "sehirler", "dunya"), ("Fed üyesinden açıklama", "dunya", "dunya"),
                ("Altın fiyatları neden düştü", "gundem", "dunya"), ("Emekli maaşına zam oranı belli oldu", "ekonomi", "milliyet"),
                ("Shops cut prices as shoppers stay away", "business", "guardian"), ("Bank of England holds interest rates", "money", "guardian"), ("Chipmaker’s profits double on A.I. demand", "business", "nyt"), ("Oil price jumps after tanker is seized", "world", "guardian"),
                ("Announces approval of application", "newsevents", "fed")):
            self.assertEqual(M.neden(yazi(t, bolum, src)), "", t)

    def test_elenen(self):
        for t, bolum, src, tur in (
                ("Balıkçıya gidip pilaki yemek!", "yazarlar", "dunya", "gorus"), ("Meteoroloji uyardı: Sıcaklıklar 6 derece düşecek", "gundem", "dunya", "gundem"), ("Köprünün altından geçen dere", "sehirler", "dunya", "gundem"), ("Hissedilen sıcaklık 40 derece", "gundem", "dunya", "gundem"),
                ("Dolar ve altın rekor kırdı", "spor", "dunya", "yasam"), ("A101 aktüel kataloğu: Bu hafta neler gelecek?", "ekonomi", "milliyet", "reklam"), ("Dolar kaç TL oldu, euro ne kadar?", "ekonomi", "milliyet", "fiyat"), ("Belediye 40 işçi alacak: Başvurular başladı", "ekonomi", "milliyet", "ilan"),
                ("Günlük burç yorumları: Koç burcunu para bekliyor", "ekonomi", "milliyet", "yasam"),
                ("My daughter, 39, earns $115,000. Should I still pay her rent?", "business", "nyt", "ogut"), ("How to save money on your weekly shop", "money", "guardian", "ogut"), ("The budget is a gamble the chancellor cannot win | Jane Doe", "commentisfree", "guardian", "gorus"),
                ("A village choir sings for its library", "uk-news", "guardian", "gundem"), ("The best films of the year", "film", "guardian", "yasam")):
            self.assertEqual(M.neden(yazi(t, bolum, src)), tur, t)
            self.assertIn(tur, M.TUR)

    def test_sirket_adi_tartida(self):
        """Ekonomi sözcüğü geçmeyen cümle, borsada işlem gören bir şirketi anlatıyorsa haberdir."""
        x = yazi("Vodafone customers face a second outage", "business", "guardian")
        self.assertEqual((M.neden(x), M.neden(x, True)), ("yasam", ""))

    def test_sirket_disi(self):
        """Şirketin sayfasında: olay kalır; hisse alınır mı yazısı, fiyat sayfası, kampanya, adını verdiği turnuva gider."""
        for t in ("Apple cuts iPhone prices in China", "Here's Why Tesla Stock Crashed Today", "Barclays raises Toyota price target to $300", "THY 11 ayda 88,7 milyon yolcu taşıdı", "Is Ford raising prices?", "SAP agrees to buy Pigment for $3 billion"):
            self.assertEqual(M.sirket_disi(t), "", t)
        for t, tur in (("Is Tesla Stock a Buy Now?", "yorum"), ("3 Reasons to Own Apple Stock", "yorum"), ("Prediction: Apple Will Be Worth This Much by 2030", "yorum"), ("$10,000 in Apple Stock vs. $10,000 in Alphabet: Which Could Be Worth More by 2030?", "yorum"),
                       ("SAP Dec 2026 195.000 call (SAP261224C00195000) interactive stock chart", "fiyat"), ("Tesla", "fiyat"), ("Turkish Airlines Open: Interactive Day One Recap", "yasam"), ("Turkish Airlines Miles&Smiles 30% off award tickets", "reklam"), ("+1-800-555-0100 Turkish Airlines terminal", "reklam")):
            self.assertEqual(M.sirket_disi(t), tur, t)

    def test_her_turun_adi_ceviride(self):
        for a in M.TUR.values():
            self.assertNotEqual(dil.t(a, "en"), a)


class Baglama(Dunya):
    """Başlıktaki ad doğru sembole gider."""

    def setUp(self):
        super().setUp()
        for m, code, ad, sz in (("US", "AAPL", "Apple Inc.", 6), ("US", "APLE", "Apple Hospitality REIT, Inc.", 4), ("US", "F", "Ford Motor Company", 5), ("US", "TGT", "Target Corporation", 5), ("US", "NVDA", "NVIDIA Corporation", 6), ("US", "GE", "General Electric Company", 6),
                                ("GB", "BARC.L", "Barclays PLC", 5), ("GB", "LLOY.L", "Lloyds Banking Group plc", 5), ("DE", "SIE.DE", "Siemens AG", 6), ("DE", "ENR.DE", "Siemens Energy AG", 5)):
            hisse(m, code, ad, sz, sektor="Finans" if code in ("BARC.L", "LLOY.L") else None)
        mdb.many("INSERT OR IGNORE INTO inst(sym,kind,code,name,ccy,active) VALUES(?,?,?,?,?,?)", [(f"EQ:{k}", "EQ", k, a, "TRY", 1) for k, a in (("FROTO", "Ford Otomotiv Sanayi"), ("THYAO", "Türk Hava Yolları"), ("ISCTR", "Türkiye İş Bankası (C)"))])
        haberad._soz["v"] = -1
        mdb.ex("DELETE FROM kv WHERE k='haber:adlar'")
        self.addCleanup(haberad._soz.update, v=-1)

    def test_ingilizce(self):
        for t, y in (("Apple unveils cheaper headset", ["US:AAPL"]), ("Apple Hospitality buys two hotels", ["US:APLE"]), ("Ford to close plant in Germany", ["US:F"]), ("Nvidia and Apple shares hit records", ["US:NVDA", "US:AAPL"]), ("Siemens Energy raises outlook", ["INT:ENR.DE"]), ("Siemens to cut jobs", ["INT:SIE.DE"]),
                     ("Shoppers target cheaper brands", []), ("Target shares fall after weak quarter", ["US:TGT"]), ("Barclays raises Nvidia price target", ["US:NVDA"]), ("Barclays profit beats forecasts", ["INT:BARC.L"]), ("An apple a day", [])):
            self.assertEqual([k for k in haberad.semboller(t, "en") if ":" in k and not k.startswith(("IDX", "CMD", "FX", "W:"))], y, t)

    def test_turkce(self):
        for t, y in (("Ford Otosan üretime ara veriyor", ["EQ:FROTO"]), ("THY'nin yeni uçağı geldi", ["EQ:THYAO"]), ("İş Bankası sendikasyon kredisi aldı", ["EQ:ISCTR"]), ("İŞKUR bin kişi alacak", []), ("AR-GE harcamaları arttı", [])):
            self.assertEqual(haberad.bul(t, "tr"), y, t)

    def test_ozne(self):
        """Haber şirketin kendisini mi anlatıyor, yoksa adı başkasının haberinde mi geçiyor?"""
        for t, sym, var in (("Stocks decline, Apple shares slide after talks end", "US:AAPL", True), ("Investor's brother cashed out his last $375,000 in Apple stock", "US:AAPL", False), ("Why is Apple stock falling today?", "US:AAPL", True), ("Nvidia and Apple shares hit records", "US:AAPL", True),
                            ("Chip supplier soars after Apple deal", "US:AAPL", False), ("iPhone maker Apple warns on margins", "US:AAPL", True), ("Shares of Ford fall after recall", "US:F", True), ("Germany's Siemens lifts outlook", "INT:SIE.DE", True),
                            ("France fines Apple 500 million euros", "US:AAPL", True), ("Bank raises Apple target to $300", "US:AAPL", True), ("Fund cuts Apple stake again", "US:AAPL", False), ("Court bans sale of Apple headset", "US:AAPL", True), ("Apple supplier warns on margins", "US:AAPL", False), ("Apple-backed startup collapses", "US:AAPL", False)):
            self.assertEqual(haberad.ozne(t, sym), var, t)
        for t, var in (("THY'nin kasım yolcu sayısı açıklandı", True), ("Yabancı bankadan Türk Hava Yolları'nda 463 milyon TL'lik satış", False), ("Not kuruluşu, THY'nin notunu yükseltti", True), ("Rekabet Kurulu'ndan THY'ye ceza", True), ("Almanya'da THY uçuşları durdu", True), ("Pegasus, THY'yi geride bıraktı", False), ("Hedef fiyatlar açıklandı: Ford Otosan, İş Bankası, Nvidia, THY", False)):
            self.assertEqual(haberad.ozne(t, "EQ:THYAO", "tr"), var, t)

    def test_sert_gunu_anlatan(self):
        """Yanlış neden göstermek boş bırakmaktan kötüdür: adı geçen değil, kendisini anlatan ve yönü fiyata uyan haber alınır."""
        r, k = inst.need("US:AAPL"), lambda t, n=1: {"t": t, "l": "en", "s": [[f"Y{i}", "u"] for i in range(n)], "ts": 1.0, "u": t, "y": ["US:AAPL"]}
        duser = k("Apple shares slide after results miss forecasts")
        for K, p, bekle in (([k("Investor's brother cashed out his last $375,000 in Apple stock"), duser], -3.0, [duser]), ([duser], 3.0, []), ([k("Apple sued over battery defect")], 5.4, []), ([k("Apple introduces interesting colours")], 5.4, []), ([k("What analysts said of Apple stock deal")], 4.0, [])):
            self.assertEqual(M.anlatan(r, K, p), bekle)
        genis = k("Regulators approve merger of Ford and Apple car units", 4)
        self.assertEqual(M.anlatan(r, [genis], 4.0), [genis])                                  # özne değil ama dört kaynak yazdı
        self.assertEqual([M.yonu(t) for t in ("Apple shares jump", "Apple sued", "Apple wins case but shares fall", "Apple holds event", "THY yeni uçak için sözleşme imzaladı", "Şirkete dava açıldı")], [1, -1, 0, 0, 1, -1])

    def test_eski_sozluk_is_gorur(self):
        """Kütük değişince ekran sözlüğün yeniden kurulmasını beklemez."""
        haberad.sozluk()
        hisse("US", "NEWCO", "Newcomer Robotics Inc.", 5)
        with mock.patch.object(cache, "keep", lambda k, tag, fn, wait=12.0, **_: None if not wait else self.fail("beklendi")):
            self.assertEqual(haberad.bul("Apple unveils cheaper headset", "en"), ["US:AAPL"])
        self.assertLess(haberad._soz["son"], self.saat.t + 60)          # birazdan yeniden bakılır


class Olay(unittest.TestCase):
    diger = ["Avrupa borsaları günü karışık tamamladı", "Otomobil ihracatı kasımda rekor kırdı", "Konut satışlarında yüzde 12 artış", "Fed tutanakları yayımlandı", "Buğday rekoltesi düştü"]

    def kume(self, *xs):
        return [x for x in M.kume(list(xs) + [h("2026-12-24 05:00", t, "bht", y=[]) for t in self.diger]) if any(y in xs for y in x["x"])]

    def test_en_erken_saat(self):
        """Üç yayın aynı olayı yazdı: tek satır, ilk yazıldığı saatle; aynı yayının iki akışı tek kaynaktır."""
        a = h("2026-12-24 10:40", "US and China agree to extend trade truce by six months", "guardian", y=[])
        b = h("2026-12-24 09:10", "China and US extend trade truce for six months", "bbc", y=[])
        c = h("2026-12-24 11:30", "US and China extend trade truce by six months", "nyt", y=[])
        e = h("2026-12-24 10:50", "US and China agree to extend trade truce by six months", "gus", y=[])
        x, = self.kume(a, b, c, e)
        self.assertEqual((x["ts"], x["son"], x["st"]), (b["ts"], c["ts"], False))
        self.assertEqual(sorted(s for s, _ in x["s"]), ["BBC", "Guardian", "New York Times"])

    def test_baska_sirket_birlesmez(self):
        a = h("2026-12-24 10:00", "Alfa Enerji 12 milyon dolarlık yeni sözleşme imzaladı", "dunya", y=["EQ:ALFA"])
        b = h("2026-12-24 10:30", "Beta Enerji 12 milyon dolarlık yeni sözleşme imzaladı", "ekonomim", y=["EQ:BETA"])
        self.assertEqual(len(self.kume(a, b)), 2)
        self.assertEqual(len(self.kume(a, dict(b, y=["EQ:ALFA"]))), 1)

    def test_saati_bilinmeyen(self):
        """Google Haberler eski yazının yalnız gününü bilir; o saat (08.00 GMT) gösterilmez ve fiyat günü seçiminde kullanılmaz."""
        g = lambda s: {"ts": an(s), "src": "Reuters", "title": "x", "name": "Reuters", "url": "u"}
        self.assertEqual([M.saatsiz(g("2026-12-10 08:00")), M.saatsiz(g("2026-12-10 08:01")), M.saatsiz(h("2026-12-10 08:00", "x", "bbc"))], [True, False, False])
        s = M.Seyir([20261208, 20261209, 20261210, 20261211], [1.0, 1.0, 1.0, 1.0], 18, borsa.need("JP"), False)
        self.assertEqual((s.gun(an("2026-12-10 08:00")), s.gun(an("2026-12-10 08:00"), True)), (3, 2))          # Tokyo 09.30'da (İstanbul) kapanmıştı


class Arsiv(Dunya):
    def setUp(self):
        super().setUp()
        sifirla(self)
        self.r = hisse("US", "AAPL", "Apple Inc.", 6)

    def test_saklama(self):
        a, b = h("2026-12-23 15:00", "Apple cuts iPhone prices in China"), h("2026-12-24 12:00", "Oil price jumps after tanker is seized", "bbc")
        c = [h("2026-12-24 12:00", "Dow Jones endeksi yükseldi", "inv"), h("2026-12-24 12:00", "Hedge funds post gains", "ft"), dict(h("2026-12-24 12:00", "Apple stock"), src="Reuters")]
        self.assertEqual(M.sakla([a, b] + c), 2)                               # Investing, FT ve Google araması saklanmaz
        self.assertEqual(M.arsiv(), (20261223, 2, 2))
        self.assertEqual([(x["title"], x["name"], x["lang"], x["y"], x["r"]) for x in M.gunluk(20261223)], [("Apple cuts iPhone prices in China", "Guardian Business", "en", ["US:AAPL"], "")])
        self.assertEqual(sorted(json.loads(zlib.decompress(mdb.val("SELECT data FROM haber WHERE d=20261223")))[0], key=str), sorted([a["ts"], "guardian", a["title"], a["url"], "", ["US:AAPL"]], key=str))          # yazının kendisi yok
        self.assertEqual(M.sakla([a, b]), 0)
        self.assertEqual(M.sakla([a, h("2026-12-23 16:00", "Apple supplier shares fall")]), 1)          # güne eklenir, eskisi durur
        self.assertEqual([x["title"] for x in M.sirketin("US:AAPL", 20261220)], ["Apple supplier shares fall", "Apple cuts iPhone prices in China"])
        self.assertEqual(M.sirketin("US:AAPL", 20261224), [])

    def test_iki_yildan_eskisi_silinir(self):
        mdb.ex("INSERT INTO haber(d,n,data) VALUES(20240101,1,?)", zlib.compress(b"[]"))
        mdb.ex("INSERT INTO haber_sym(sym,d,n) VALUES('US:AAPL',20240101,1)")
        self.assertGreater(M.GUN, 730)
        M.sakla([h("2026-12-24 12:00", "Apple cuts iPhone prices in China")])
        self.assertEqual((M.arsiv()[0], mdb.tuples("SELECT d FROM haber_sym")), (20261224, [(20261224,)]))

    def test_gunun(self):
        """24 Aralık'ın düşüşünü anlatabilecek başlıklar: 23'ü New York kapanışından (21.00 UTC) 24'ü kapanışına kadar çıkanlardan Apple'ın kendisini anlatan, yönü ters olmayan."""
        G = gunler(20261224, 5)
        bars.put("US:AAPL", [(d, None, None, None, c, None, None) for d, c in zip(G, (100.0, 101.0, 102.0, 103.0, 101.0))], "cnbc")
        bars._mark("US:AAPL")
        M.sakla([h("2026-12-23 20:30", "Apple shares rise after sales beat forecasts"), h("2026-12-23 21:30", "Apple supplier shares fall in Asia"), h("2026-12-24 09:00", "Apple fined 500 million euros by France", "bbc"), h("2026-12-24 09:30", "France fines Apple 500 million euros", "guardian"),
                 h("2026-12-24 10:00", "Is Apple Stock a Buy?", "nyt"), h("2026-12-24 11:00", "Apple wins big order from bank"), h("2026-12-24 21:30", "Apple chief to step down")])
        v = M.gunun(self.r, 20261224)
        self.assertEqual([a for a, _, _, _ in v], ["12:00"])                                  # tedarikçi, “alınır mı”, iyi haber ve kapanıştan sonra çıkan yok
        self.assertIn("500 million euros", v[0][1])
        self.assertIsInstance(v[0][1], dil.Ham)                                   # başlık kaynağın sözüdür, çevrilmez
        self.assertEqual([t for _, t, _, _ in M.gunun(self.r, 20261223)], ["Apple shares rise after sales beat forecasts"])
        self.assertEqual((M.gunun(self.r, 20261225), M.gunun(self.r, G[0])), ([], []))          # işlem günü değil; ilk günün öncesi bilinmiyor


class FiyataBaglama(Dunya):
    def test_olagan_gun_ekraniyla_ayni(self):
        """Olağan oynama N'de de GUN'de de aynı kuralla bulunur: aynı gün, aynı kat."""
        r, G = hisse("US", "AAPL", "Apple Inc.", 6), gunler(20261224, 70)
        c = [100.0]
        for i in range(1, 69):
            c.append(c[-1] * (1.01 if i % 2 else 0.992) * (1 + i / 9000))
        c.append(c[-1] * 1.05)
        bars.put("US:AAPL", list(zip(G, *[[None] * 70] * 3, c, *[[None] * 70] * 2)), "cnbc")
        bars._mark("US:AAPL")
        s = M.seyir(r, 20261201)
        i = len(s.d) - 1
        rets = [(b / a - 1) * 100 for a, b in zip(c, c[1:])]
        self.assertAlmostEqual(s.p(i), 5)
        self.assertAlmostEqual(s.olagan(i), statistics.stdev(rets[-62:-1]))
        self.assertAlmostEqual(s.bu(i - 2), (c[-1] / c[-4] - 1) * 100)
        P = types.SimpleNamespace(idx=lambda d: 69, T={"X": c}, C={"X": c}, V={"X": [1.0] * 70}, H={"X": c}, L={"X": c})
        with mock.patch.object(gun.market, "panel", lambda n: P):
            self.assertAlmostEqual(gun.stocks(20261224)["X"]["z"], s.z(i))
        self.assertIsNone(M.Seyir(G[:15], c[:15], 18, None, False).olagan(14))          # 20 günden az geçmiş: olağan bilinmez

    def test_piyasa_payi(self):
        """Endeks −%2,9, hisse −%3,1: piyasayla birlikte. Endeksten iki kat sert oynayan hissede endeksin %4'ü hareketin %8'ini açıklar."""
        G = gunler(20261224, 70)
        ix = [0.5 if i % 2 else -0.5 for i in range(69)]
        def hisse_(b, son):
            c = [100.0]
            for x in ix[:-1] + [None]:
                c.append(c[-1] * (1 + (son if x is None else b * x + 0.6 * (1 if len(c) % 3 else -1)) / 100))
            return M.Seyir(G, c, 18, None, False)
        def pay(b, son, e):
            s = hisse_(b, son)
            return M.piyasa_payi(s, 69, dict(zip(G[1:], ix[:-1] + [e])))
        self.assertAlmostEqual(M.beta(hisse_(2, 1.0), 69, dict(zip(G[1:], ix))), 2, delta=0.15)
        self.assertEqual([pay(1, -3.1, -2.9), pay(2, 8.0, 4.0), pay(1, 5.0, 3.0), pay(1, 8.0, 0.5), pay(1, 3.0, -2.0)], [2, 2, 1, 0, 0])

    def test_kapanistan_sonra_yazilan(self):
        """“Why X stock plunged today” kapanıştan sonra çıkar; biten gün aynı yönde sertse onun haberidir. Şirketin kapanıştan sonra açıkladığı ise ertesi günün."""
        G = gunler(20261224, 40)
        def gun_(son, s, t, b=borsa.get("US")):
            c = [100.0 * (1.01 if i % 2 else 1.0) for i in range(38)]
            i = M.Seyir(G, c + [c[-1] * (1 + son / 100), c[-1] * (1 + son / 100)], 24 if b else 18, b, False).gun(an(s), False, t)
            return i and G[i]
        dustu = "Why Apple stock plunged today"
        self.assertEqual([gun_(-9, "2026-12-23 20:00", dustu), gun_(-9, "2026-12-23 22:00", dustu), gun_(-9, "2026-12-24 13:00", dustu)], [20261223] * 3)          # seansta, kapanıştan sonra, ertesi sabah açılmadan
        self.assertEqual(gun_(-9, "2026-12-24 16:00", dustu), 20261224)                        # yeni seans açıldı
        self.assertEqual([gun_(-1, "2026-12-23 22:00", dustu), gun_(9, "2026-12-23 22:00", dustu)], [20261224] * 2)          # biten gün sert değil ya da ters yönde
        self.assertEqual([gun_(-9, "2026-12-23 22:00", t) for t in ("Apple cuts outlook", "Apple shares slide in after-hours trading")], [20261224] * 2)
        self.assertEqual([gun_(-9, x, "Borsada hisseleri sert düştü", None) for x in ("2026-12-23 14:00", "2026-12-23 16:00", "2026-12-24 06:00", "2026-12-24 08:00")], [20261223] * 3 + [20261224])          # Borsa İstanbul: 18.00'de kapanır, 10.00'da açılır
        self.assertIsNone(gun_(-9, "2026-12-24 22:00", dustu))                                 # son gün oynamadı, sonrakinin fiyatı yok

    def test_faiz(self):
        s = M.Seyir([20261222, 20261223, 20261224], [4.0, 4.1, 4.35], 24, None, True)
        self.assertAlmostEqual(s.p(2), 25)                        # baz puan
        self.assertAlmostEqual(s.bu(1), 35)


class Konular(Dunya):
    def test_olagana_gore(self):
        """Çip haberi önceki günlerde 100'de 10, bugün 30'da 12: payı 4 katına çıkmış. Fed haberi her günkü kadar."""
        now = self.saat.t
        dolgu = "Harbour opens terminal {}", "Retail chain names chief {}"
        eski = [h("2026-12-20 10:00", "New chip plant planned" if i < 10 else "Fed official speaks" if i < 40 else dolgu[i % 2].format(i), "bbc", y=[], r="") for i in range(100)]
        yeni = [dict(h("2026-12-24 12:00", "Chip shortage eases" if i < 12 else "Fed minutes released" if i < 21 else dolgu[i % 2].format(i), ("bbc", "guardian", "nyt")[i % 3], y=[], r=""), ts=now - 3600 * (1 + i % 20)) for i in range(30)]
        g = M.konular(5, xs=yeni + eski, now=now)
        self.assertEqual((g[0].k, g[0].n, g[0].ks, g[0].saat, g[0].cmd), ("cip", 12, 3, 24, "N k=cip"))
        self.assertAlmostEqual(g[0].kat, (12 / 30) / (10 / 100))
        f = next(x for x in g if x.k == "faiz")
        self.assertAlmostEqual(f.kat, (9 / 30) / (30 / 100))
        self.assertEqual(M.konular(5, xs=yeni[:9], now=now), [])          # on başlıktan azsa konu sayılmaz

    def test_az_haberde_uc_gun(self):
        now = self.saat.t
        xs = [dict(h("2026-12-24 12:00", f"Oil price moves again {i}", "bbc", y=[], r=""), ts=now - 3600 * 3 * i) for i in range(20)]
        g = M.konular(5, xs=xs, now=now)
        self.assertEqual((g[0].k, g[0].saat, g[0].kat), ("petrol", 72, None))          # önceki günlerin payı bilinmiyorsa kat yazılmaz

    def test_duyuru_ve_elenen_sayilmaz(self):
        now = self.saat.t
        xs = [dict(h("2026-12-24 12:00", "Fed announces rule", "fed", y=[], r=""), ts=now - 60 * i) for i in range(15)] + [dict(h("2026-12-24 12:00", "Fed chair's favourite recipes", "bbc", y=[], r="yasam"), ts=now - 60 * i) for i in range(15)]
        self.assertEqual(M.konular(5, xs=xs, now=now), [])


class Ekran(Dunya):
    def setUp(self):
        super().setUp()
        sifirla(self)
        self.r = hisse("US", "AAPL", "Apple Inc.", 6)
        G = gunler(20261224, 80)
        self.G, self.c = G, [100.0]
        for i in range(1, 80):
            self.c.append(self.c[-1] * (1.06 if i == 78 else 1.01 if i % 2 else 0.992))
        bars.put("US:AAPL", list(zip(G, *[[None] * 80] * 3, self.c, *[[None] * 80] * 2)), "cnbc")
        bars._mark("US:AAPL")
        self.xs = [h("2026-12-24 12:00", "US and China agree to extend trade truce by six months", "guardian"), h("2026-12-24 11:00", "US and China extend trade truce by six months", "bbc"), h("2026-12-24 11:30", "China and US extend trade truce for six months", "nyt"),
                   h("2026-12-24 10:00", "Is my daughter's rent my problem? How to save money", "guardian"), h("2026-12-23 15:00", "Apple cuts iPhone prices in China", "guardian"), h("2026-12-23 16:00", "Apple cuts prices of iPhone in China", "bbc"),
                   h("2026-12-24 09:00", "Merkez Bankası faiz kararını açıkladı", "dunya"), h("2026-12-24 09:30", "Enflasyon beklentileri geriledi", "aa"), h("2026-12-24 08:00", "FOMC statement released", "fed")]
        self.kapali = ""
        self.arama = []

    def ac(self, kapali="", kod="tr", **p):
        """Ekranı açar; kapali: ayarlardan kapatılmış kaynaklar"""
        settings.set("kapali", kapali)
        self.addCleanup(settings.set, "kapali", "")
        D._pool["v"] = None
        mdb.ex("DELETE FROM kv WHERE k LIKE 'news:%'")
        for k in news.FEEDS:
            cache.write("news:" + k, [x for x in self.xs if x["src"] == k], "Haber akışları")
        self.sorulan = []

        def ara(q, lang):
            self.sorulan.append(q)
            return list(self.arama)
        with mock.patch.object(news, "search", ara), mock.patch.object(dil, "secili", lambda: kod):
            r = fn.run("N", p)
        self.assertIsNone(r.get("error"), r.get("error"))
        return r

    def metin(self, r):
        return " ".join(x["text"] if isinstance(x["text"], str) else "".join(y if isinstance(y, str) else y["l"] for y in x["text"]) for x in bloklar(r["blocks"]) if x.get("t") == "note")

    def listeler(self, r):
        return {b["title"]: b for b in bloklar(r["blocks"]) if b.get("kind") == "haber"}

    def basliklar(self, r):
        return [x["t"] for b in self.listeler(r).values() for x in b["items"]]

    def test_arayuz_dili(self):
        """Arayüz Türkçe değilse ilk açılan akış İngilizce kaynaklardır; dil seçimi iki yöne de çalışır."""
        en = self.listeler(self.ac(kod="en"))
        self.assertEqual(sum("truce" in x["t"] for x in en["Öne çıkanlar"]["items"]), 1)
        self.assertNotIn("Merkez Bankası faiz kararını açıkladı", [x["t"] for b in ("Öne çıkanlar", "Akış") for x in en[b]["items"]])
        tr_ = self.listeler(self.ac(kod="tr"))
        self.assertIn("Merkez Bankası faiz kararını açıkladı", [x["t"] for x in tr_["Akış"]["items"]])
        self.assertIn("Merkez Bankası faiz kararını açıkladı", [x["t"] for x in self.listeler(self.ac(kod="en", l="tr"))["Akış"]["items"]])

    def test_ayni_olay_ve_elenen(self):
        b = self.listeler(self.ac(kod="en"))
        x = b["Öne çıkanlar"]["items"][0]
        self.assertEqual((x["ts"], sorted(s for s, _ in x["s"])), (round(an("2026-12-24 11:00")), ["BBC", "Guardian", "New York Times"]))
        self.assertEqual((b["Akış"]["gizlin"], b["Akış"]["gizli"][0]["r"]), (1, "kişisel para öğüdü"))          # silinmez, nedeni yazar
        self.assertNotIn(self.xs[3]["title"], self.basliklar(self.ac(kod="en")))

    def sert(self, r):
        t = next(x for x in bloklar(r["blocks"]) if x.get("title") == "Sert günler ve o gün yazılanlar")
        return {x["d"]: x["t"]["v"] if isinstance(x["t"], dict) else x["t"] for x in t["rows"]}

    def test_sirket_cumlesi(self):
        """Son sert gün 23 Aralık: fiyat %6 arttı, olağanın kaç katı olduğu ve o gün yazılan cümlede; sayılar ekranın tablosunda ve gün başlığında aynı."""
        self.xs = [x for x in self.xs if "Apple" not in x["title"]] + [h("2026-12-23 15:00", "Apple raises outlook as iPhone sales jump", "guardian"), h("2026-12-23 16:00", "Apple raises outlook, iPhone sales jump", "bbc"), h("2026-12-23 12:00", "Investor sells his last Apple stock for charity", "nyt")]
        r = self.ac(s="US:AAPL")
        s = M.seyir(self.r, 20261215)
        i = s.d.index(20261223)
        m = self.metin(r)
        self.assertIn(f"Son sert gün 23 Ara: fiyat {tr.pct(6.0, 1, sign=True)} değişti, olağan günlük oynamasının {tr.fmt(s.z(i), 1)} katı. O gün yazılan: Apple raises outlook", m)
        b = self.listeler(r)["Haberler"]
        self.assertAlmostEqual(b["gun"][20261223]["p"], 6)
        self.assertAlmostEqual(b["gun"][20261223]["z"], s.z(i))
        self.assertAlmostEqual(b["gun"][20261223]["bu"], (self.c[-1] / self.c[-3] - 1) * 100)          # o günden önceki kapanıştan bugüne
        self.assertEqual({x["g"] for x in b["items"]}, {20261223})
        self.assertIn("raises outlook", self.sert(r)[20261223])

    def test_yanlis_neden_yazilmaz(self):
        """O günün tek haberi şirketi anlatmıyorsa “açık bir haber yok”, hiç başlık yoksa öyle; endeks de aynı kadar oynadıysa haber aranmaz."""
        kalan = [x for x in self.xs if "Apple" not in x["title"]]
        self.xs = kalan + [h("2026-12-23 12:00", "Investor sells his last Apple stock for charity", "nyt")]
        r = self.ac(s="US:AAPL")
        self.assertEqual(self.sert(r)[20261223], "Açık bir haber yok")
        self.assertIn("O güne ait açık bir haber yok.", self.metin(r))
        self.xs = kalan
        sifirla(self)
        r = self.ac(s="US:AAPL")
        self.assertEqual(self.sert(r)[20261223], "Kayıtlı başlık yok")
        self.assertNotIn("En çok haber", self.metin(r))
        self.xs = kalan + [h("2026-12-23 15:00", "Apple raises outlook as iPhone sales jump", "guardian")]
        x = types.SimpleNamespace(d=self.G, c=[100.0] * 78 + [105.5, 105.5], name="S&P 500")
        with mock.patch.object(kiyas, "of", lambda *a, **k: x):
            r = self.ac(s="US:AAPL")
        self.assertEqual(self.sert(r)[20261223], "Piyasayla birlikte")
        self.assertIn(f"S&P 500 de o gün {tr.pct(5.5, 1, sign=True)} değişti: hisse piyasayla birlikte gitti.", self.metin(r))

    def test_kapali_kaynak(self):
        """Google, Investing.com ve Financial Times kapalıyken ekranlar yine açılır ve neyin eksik olduğu tek cümleyle yazar."""
        for p in ({}, {"s": "US:AAPL"}, {"a": "ALMANYA"}, {"a": "truce", "l": "en"}):
            r = self.ac("hgoogle hinvesting hft", **p)
            self.assertEqual(self.sorulan, [], p)
            m = self.metin(r)
            self.assertIn("Kapalı kaynak: Google Haberler, Investing.com, Financial Times.", m)
            self.assertEqual(m.count("Kapalı kaynak"), 1)
        self.assertIn("iPhone", " ".join(self.basliklar(self.ac("hgoogle hinvesting hft", s="US:AAPL"))))          # açık akışlarda adı aranır
        self.assertNotIn("Kapalı kaynak", self.metin(self.ac()))
        self.assertEqual(len(self.sorulan), 0)
        self.ac(s="US:AAPL")
        self.assertTrue(self.sorulan)

    def test_kapatilan_akisin_basligi_gorunmez(self):
        self.xs.append(h("2026-12-24 12:30", "Hedge funds post record gains", "ft"))
        self.assertIn("Hedge funds post record gains", self.basliklar(self.ac(kod="en")))
        self.assertNotIn("Hedge funds post record gains", self.basliklar(self.ac("hft", kod="en")))

    def test_ana_ekran(self):
        """TOP'taki haber kutusu N'in süzgecinden geçer: aynı olay tek satır, öğüt yazısı yok."""
        from bt.fn import piyasa
        self.ac(kod="en")
        c = mock.Mock()
        with mock.patch.object(dil, "secili", lambda: "en"):
            b = piyasa._news(c)
        self.assertEqual(sum("truce" in x["title"] for x in b["items"]), 1)
        self.assertFalse([x for x in b["items"] if "daughter" in x["title"] or "FOMC" in x["title"]])


if __name__ == "__main__":
    unittest.main()

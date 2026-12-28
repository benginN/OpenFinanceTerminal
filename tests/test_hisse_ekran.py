"""Hisse grubundaki ekranların anlattığı: kapsam dışı sembolde neden ve seçenek, hesaplanamayan oranın nedeni, kuruşu olmayan paralar, yarım gelen mum. Kaynaklar sahte, depo boş."""
import datetime as dt
import unittest
from unittest import mock

from bt import fn
from bt.core import cache, cal, tr
from bt.core.db import mdb
from bt.fn import _ortak, grafik, ui
from bt.model import bars, borsa, inst, quotes, wfin, yurtdisi
from tests.sahte import Dunya, an, gunler, hisse, kot, seri

fn.load_all()
YALNIZ = ("YAB", "LIKI", "TAVAN", "EE", "ANR")          # yalnız BIST'i kapsayan ekranlar


def bloklar(bs, *t):
    """İç içe satırlardan verilen türdeki bloklar, sırayla."""
    for b in bs or []:
        if isinstance(b, list):
            yield from bloklar(b, *t)
        elif b:
            if b["t"] in t:
                yield b
            yield from bloklar(b.get("blocks"), *t)


class Kapsam(Dunya):
    def test_neden_ve_secenek(self):
        """Bağlantıyla (US:TST) ya da elle (TST) gelen yabancı hisse sessizce piyasa geneline düşmez: nedeni ve yerine açılabilecek ekranlar yazar."""
        for r in (hisse("US", "TST"), hisse("DE", "TST.DE"), hisse("US", "FNN", grp="ETF")):
            kot(r, 10.0, 10.0)
            for k in YALNIZ:
                with self.subTest(k, s=r["sym"]):
                    e = fn.run(k, {"s": r["sym"]})["error"]
                    self.assertEqual(e["kind"], "kullanici")
                    self.assertTrue(e["hint"].startswith(fn.REG[k].only[0]), e["hint"])
                    ek = [x["cmd"].split()[-1] for x in e["items"]]
                    self.assertIn(ek[0], fn.REG[k].only[1].split())
                    if r["grp"] == "ETF":
                        self.assertFalse({"FA", "RV", "ERN", "DCF", "SKOR"} & set(ek), ek)          # fonun mali tablosu yok

    def test_onerilen_ekran_gercek(self):
        """Yerine önerilen her ekran vardır ve yabancı hisseyi kabul eder."""
        for k in YALNIZ:
            for x in fn.REG[k].only[1].split():
                self.assertIn("US", fn.REG[x].kinds or fn.REG[x].opt, (k, x))

    def test_yazi_aranir(self):
        """KAP'ın arama kutusuna yazılan yabancı kod metin araması sayılır; sonuç boşsa nedeni ve haber ekranı yazar."""
        hisse("US", "TST")
        mdb.ex("INSERT INTO kap(idx,ts,d,title,subject,cls,codes,fold) VALUES(1,'2026-12-24 18:00:00',20261224,'Örnek','Finansal Rapor','FR','','finansal rapor')")
        self.addCleanup(mdb.ex, "DELETE FROM kap")
        x = fn.run("KAP", {"q": "TST"})
        t = [b.get("empty") or "" for b in bloklar(x["blocks"], "table")]
        self.assertTrue(any("KAP'a bildirim göndermez" in s and "`US:TST KAP`" in s and "`TST N`" in s for s in t), t)


class Bicim(Dunya):
    def test_carpanin_nedeni(self):
        """Payda eksiyse kutu boş kalmaz, nedeni yazar; değer yoksa ve payda bilinmiyorsa boş kalır."""
        self.assertEqual(_ortak.carpan({"fk": 8.0, "ey": 12.5}, "fk", "x", "Tanım"), (8.0, "x", "Tanım"))
        v, f, n = _ortak.carpan({"fk": None, "ey": -3.0}, "fk", "x", "Tanım")
        self.assertEqual((v, f, n.endswith("Tanım")), ("Zarar", "str", True))
        self.assertEqual(_ortak.carpan({"ebitdam": -1.0}, "fd_favok", "x", "Tanım")[0], "FAVÖK eksi")
        self.assertEqual(_ortak.carpan({}, "fk", "x", "Tanım"), (None, "x", "Tanım"))
        self.assertEqual(_ortak.carpan({"ey": -3.0}, "pddd", "x", "Tanım")[0], None)

    def test_kurussuz_paralar(self):
        for m, code, n in (("KR", "005930.KS", 0), ("JP", "7203.T", 1), ("DE", "SAP.DE", 2), ("US", "AAPL", 2)):
            self.assertEqual(inst.decimals(hisse(m, code)), n, code)

    def test_basliktaki_para(self):
        """Yabancı hissenin başlığında fiyatın parası yazar: tablosu başka parayla olan şirkette ikisi karışmaz."""
        kot(hisse("GB", "SHEL.L"), 24.0, 23.0)
        self.assertEqual(fn.run("HP", {"s": "INT:SHEL.L"})["quote"]["sim"], "£")

    def test_degeri_bilinmeyenin_benzerleri(self):
        P = {s: {"mcap": v} for s, v in (("A", 5.0), ("B", 50.0), ("C", 20.0))}
        self.assertEqual(wfin.near(dict(P, X={"mcap": None}), "X", 2), ["B", "C"])
        self.assertEqual(wfin.near(dict(P, X={"mcap": 6.0}), "X", 2), ["C", "A"])

    def test_son_iki_yil_seyrelmez(self):
        """Beş yıllık çizgi seyreltilir ama açılışta görünen son iki yılın her günü durur."""
        r = hisse("US", "TST")
        g = gunler(20261224, 1300)
        bars.put(r["sym"], [(d, None, None, None, 10.0 + i % 7, None, None) for i, d in enumerate(g)], "yahoo")
        bars._mark(r["sym"])
        kot(r, 12.0, 12.0)
        d = _ortak.price_chart(r["sym"])["series"][0]["d"]
        son = [x for x in g if x > tr.ymd(dt.date(2026, 12, 24) - dt.timedelta(days=700))]
        self.assertEqual([x for x in d if x >= son[0]], son)


class Benzer(Dunya):
    def test_ayni_sirketin_oteki_kagidi(self):
        """Kaynağın değeri tutmasa da aynı adlı, aynı ülkeli ve aynı boydaki kâğıt aynı şirkettir (Toronto'daki Exxon sertifikası); ülkesi başka olan ayrı şirkettir (Siemens, Hindistan'daki Siemens)."""
        ulke = {"US:XAA": "United States", "INT:XAA.TO": "United States", "INT:SAA.DE": "Germany", "INT:SAA.NS": "India"}
        x = lambda ad, m, cap, val: {"name": ad, "m": m, "mcap": cap, "sz": 6, "val": val}
        havuz = {"US:XAA": x("Örnek Petrol Corporation", "US", 650e9, 9.0), "INT:XAA.TO": x("Örnek Petrol Corp.", "CA", 80e9, 1.0), "INT:SAA.DE": x("Sanayi AG", "DE", 220e9, 8.0), "INT:SAA.NS": x("Sanayi Ltd.", "IN", 14e9, 2.0)}
        with mock.patch.object(inst, "get", lambda s: {"meta": {"ctry": ulke[s]}}):
            self.assertEqual(wfin._twice(havuz, ""), ["INT:XAA.TO"])
            self.assertEqual(wfin._twice(havuz, "INT:XAA.TO"), ["US:XAA"])                 # ekrandaki kâğıt kalır


class Degisim(unittest.TestCase):
    """İşaret değiştiren kalemde büyüme oranı anlamsızdır: yerine dönüşün adı yazılır, sıralama sayıyla sürer."""

    def test_buyume(self):
        self.assertEqual((_ortak.buyume(-60.0), _ortak.buyume(None), _ortak.buyume(-100.0)), (-60.0, None, -100.0))
        x = _ortak.buyume(-250.0)
        self.assertEqual((x["v"], x["t"]), (-250.0, "eksiye geçti"))

    def test_degisim(self):
        self.assertAlmostEqual(_ortak.degisim(110.0, 100.0), 10.0)
        self.assertEqual(_ortak.degisim(-5.0, 100.0)["t"], "eksiye geçti")
        x = _ortak.degisim(5.0, -100.0)
        self.assertEqual((x["v"], x["t"], x["c"]), (None, "artıya geçti", "up"))
        for b, neden in ((-100.0, "de ekside"), (0.0, "sıfır"), (None, "bulunamıyor")):
            y = _ortak.degisim(-5.0, b)
            self.assertIsNone(y["v"])
            self.assertNotIn("t", y)
            self.assertIn(neden, y["n"])
        self.assertIsNone(_ortak.degisim(None, 100.0))

    def test_kutu_alti(self):
        """Kıyaslanan dönem de zararsa kutunun altı boş kalmaz, o dönemin tutarı yazar; kaydı yoksa boştur."""
        x = _ortak.kutu_alti(None, -787e6)
        self.assertEqual((x["v"], x["t"]), (None, "geçen yıl: −787 mn"))
        self.assertEqual(_ortak.kutu_alti(None, -267e6, "2025")["t"], "2025: −267 mn")
        self.assertEqual((_ortak.kutu_alti(12.5, 100.0), _ortak.kutu_alti(None, None)), (12.5, None))
        self.assertEqual(_ortak.kutu_alti(-250.0, 100.0)["t"], "eksiye geçti")


class Kopukluk(unittest.TestCase):
    def test_bos_donem_birlesmez(self):
        """Zarar yılında hesaplanamayan çarpanın iki yanı düz çizgiyle birleşmez; tatil arası kopukluk sayılmaz."""
        d, v = ui.kopuk([20260105, 20260106, 20260116, 20260601, 20260602], [1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertEqual((d, v), ([20260105, 20260106, 20260116, 20260117, 20260601, 20260602], [1.0, 2.0, 3.0, None, 4.0, 5.0]))
        self.assertEqual(ui.kopuk([], []), ([], []))
        self.assertEqual(ui.kopuk([20260105, 20260106], [1.0, 2.0], son=20260601), ([20260105, 20260106, 20260107, 20260601], [1.0, 2.0, None, None]))          # bugün hesaplanamayan çarpan
        self.assertEqual(ui.kopuk([20260105, 20260106], [1.0, 2.0], son=20260106), ([20260105, 20260106], [1.0, 2.0]))

    def test_carpan_notu(self):
        """Seri zarara geçince biter: son değer bugünün çarpanı gibi yazılmaz, neden hesaplanamadığı söylenir."""
        with mock.patch.object(_ortak.metrics, "yokluk", lambda *a: "son 12 ay zarar"):
            self.assertEqual(_ortak.carpan_notu("TST", "fk", [20250811, 20250813], [20.0, 22.8], 20261225, 10), "Bugün hesaplanamıyor: son 12 ay zarar. Son değer 22,8x, 13 Ağu 2025. 10 yıllık medyanı 21,4x.")
            self.assertTrue(_ortak.carpan_notu("TST", "fk", [20261224, 20261225], [20.0, 22.8], 20261225).startswith("Şu an 22,8x; "))


    def test_cizgi_notu_gorunen_aralikta(self):
        """Dikey çizginin açıklaması yalnız açılıştaki aralıkta çizgi varsa yazılır."""
        ev = [(20200831, "Bölünme", "mute")]
        self.assertEqual(_ortak.cizgiler(ev, "bölünme"), "Dikey çizgi: bölünme günü, üstüne gelince yazar.")
        self.assertEqual(_ortak.cizgiler(ev, "bölünme", 20251226), "")
        self.assertEqual(_ortak.cizgiler([]), "")


class Temettu(Dunya):
    def test_gecmis_inmeden_odemiyor_denmez(self):
        """Ödeme listesi on yıllık geçmişle gelir: geçmiş inmeden "kaydı yok" denmez. İndikten sonra da liste boşsa bu yazılır; mali tablonun yokluğu o boş ekranı ilgilendirmez."""
        r, ds = hisse("US", "TMT"), gunler(20261224, 200)
        kot(r, 100.0, 99.0)
        seri(r, {d: 100.0 for d in ds})
        with mock.patch.object(bars, "ensure", lambda *a, **k: None), mock.patch.object(wfin, "ensure", lambda *a, **k: None):
            s = str(fn.run("DVD", {"s": r["sym"]}))
            self.assertIn("temettü kaydı daha inmedi", s)
            self.assertNotIn("kaynakta temettü ödemesi kaydı yok", s)
            bars.put(r["sym"], [(d, 100.0, 101.0, 99.0, 100.0, 10.0, None) for d in ds], "yahoo")
            s = str(fn.run("DVD", {"s": r["sym"], "yenile": "1"}))
            self.assertIn("kaynakta temettü ödemesi kaydı yok", s)
            self.assertNotIn("mali tablo yok", s)

    def test_odemedigi_bilinen(self):
        """CNBC'nin susması tek başına ödemediğini göstermez: ödeme listesi inmiş hissede verim 0, inmemişte boş. CNBC'nin kapsamadığı borsada boş liste eksik olabilir, orada
        0 ancak eskiden ödemiş hissede yazılır. Kaynağın verimi varsa o kalır."""
        ds = gunler(20261224, 300)
        def kur(m, code, gecmis=True, son=0, **ex):
            r = hisse(m, code)
            kot(r, 50.0, 50.0, mcap=1e9, src="CNBC" if borsa.need(m).cnbc else "Yahoo", **ex)
            if gecmis:
                bars.put(r["sym"], [(d, 50.0, 50.0, 50.0, 50.0, 1.0, None) for d in ds], "yahoo")
            if son:
                mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,'T',0.5)", r["id"], son)
            return code
        self.assertFalse(borsa.need("KR").cnbc)
        for m, kod, bek in (("US", kur("US", "HIC"), 0.0), ("US", kur("US", "ESKI", son=20240807), 0.0), ("US", kur("US", "INMEDI", gecmis=False), None), ("US", kur("US", "ODER", son=20261110), 1.0),
                            ("US", kur("US", "CNBC", dy=2.5), 2.5), ("KR", kur("KR", "000001.KS"), None), ("KR", kur("KR", "000002.KS", son=20240807), 0.0)):
            with self.subTest(kod):
                self.assertEqual(yurtdisi._read(m)[1][kod].get("dy"), bek)

    def test_odemeyen_ortalamayi_dusurmez(self):
        """Sıfır yalnız geçmişi inmiş hissede bilinir: kolun medyanı, puan ve sektörün verimi o hisse açıldı diye değişmez."""
        P = {f"US:{k}": {"name": k, "ind": "Banka", "sector": "Finans", "mcap": 1e9, "mcap_s": 1e9, "dy": v, "fk": 5.0 + i} for i, (k, v) in enumerate((("A", 2.0), ("B", 3.0), ("C", 4.0), ("D", None)))}
        Q = dict(P, **{"US:D": dict(P["US:D"], dy=0.0)})
        self.assertEqual((wfin.med(P, "dy", 1), wfin.med(Q, "dy", 1)), (3.0, 3.0))
        self.assertNotIn("dy", wfin._ready(Q, "UFRS")["US:D"])
        self.assertEqual(wfin._ready(Q, "UFRS")["US:A"]["dy"], 2.0)
        self.assertEqual([yurtdisi.sectors({k: dict(v) for k, v in q.items()})[0]["dy"] for q in (P, Q)], [3.0, 3.0])


class Mum(Dunya):
    def test_yarim_mum(self):
        """Yahoo son günü tek fiyat ve hacimsiz verirse o günün kotasyonu yazılır; sonra yine yarım gelen mum dolu olanı ezmez."""
        r = hisse("HK", "0700.HK")
        kot(r, 359.0, 360.0, vol=1000.0)
        mdb.ex("UPDATE quotes SET o=356.8,h=361.6,l=355.8 WHERE sym=?", r["sym"])
        tam, bos = (20261223, 350.0, 355.0, 349.0, 352.0, 900.0, None), (20261224, 358.8, 358.8, 358.8, 358.8, None, None)
        x = bars._dolu(r, [tam, bos])
        self.assertEqual(x, [tam, (20261224, 356.8, 361.6, 355.8, 359.0, 1000.0, None)])
        bars.put(r["sym"], x, "yahoo")
        mdb.ex("DELETE FROM quotes")
        self.assertEqual([round(v, 1) for v in bars._dolu(r, [bos])[0][1:6]], [356.8, 361.6, 355.8, 359.0, 1000.0])

    def test_kotasyon_baska_gununse(self):
        r = hisse("HK", "0700.HK")
        bos = (20261224, 358.8, 358.8, 358.8, 358.8, None, None)
        kot(r, 359.0, 360.0, ld=20261223, vol=1000.0)
        mdb.ex("UPDATE quotes SET o=356.8,h=361.6,l=355.8 WHERE sym=?", r["sym"])
        self.assertEqual(bars._dolu(r, [bos]), [bos])

    def test_yalniz_kapanisi_olan_seri(self):
        """BIST endeksinin açılışı yalnız son günlerde bilinir: mum seçiliyken de alan çizilir, yoksa grafik kopuk çizgilere döner."""
        r = hisse("US", "TST")
        kot(r, 10.0, 10.0)
        ds = gunler(20260901, 60)
        for n, tip, mum in ((60, "mum", True), (2, "alan", False)):
            mdb.ex("DELETE FROM bars WHERE inst=?", r["id"])
            mdb.many("INSERT INTO bars(inst,d,o,h,l,c,src) VALUES(?,?,?,?,?,10.0,0)", [(r["id"], d, *((10.0, 10.1, 9.9) if i >= len(ds) - n else (None,) * 3)) for i, d in enumerate(ds)])
            with mock.patch.object(bars, "ensure", lambda *a, **k: None):
                x = next(bloklar(fn.run("GP", {"s": r["sym"], "ty": "mum"})["blocks"], "custom"))["data"]
            self.assertEqual((x["type"], x["ohlc"]), (tip, mum))

    def test_gun_ici_eski_bicim(self):
        """Önceki sürümün önbelleğe yazdığı biçim yabancı hissenin gün içi grafiğini düşürmez."""
        r = hisse("US", "TST")
        kot(r, 10.0, 10.0)
        t = an("2026-12-24 15:00")
        mum = [{"t": t + 60 * i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 5.0} for i in range(30)]
        cache.write("gip:US:TST:1:1", mum, "CNBC")
        with mock.patch.object(grafik, "intraday", lambda *a: (mum, "CNBC")):
            self.assertIsNone(fn.run("GIP", {"s": "US:TST"}).get("error"))


class SeansDisi(Dunya):
    """ABD kâğıtlarında seans öncesi ve kapanış sonrası. New York 28 Aralık 2026 Pazartesi; 24 Aralık yarım gündür (13.00)."""
    def ny(self, s):
        return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone(dt.timedelta(hours=-5)))

    def mum(self, bas, son, adim=5, v=100.0):
        a, z = self.ny(bas).timestamp(), self.ny(son).timestamp()
        return [{"t": int(a + i * adim * 60), "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.1, "v": v} for i in range(int((z - a) / 60 / adim))]

    def cek(self, mumlar, simdi, gun=1, ext=True):
        r, istek = hisse("US", "TST"), []
        def chart(*a):
            istek.append(a)
            return {"bars": mumlar}
        with mock.patch.object(grafik.yahoo, "chart", chart), mock.patch.object(cal, "now", lambda: self.ny(simdi)):
            return grafik.intraday(r, gun, 5, *((True,) if ext else ()))[0], istek[0]

    def test_seans_oncesinde_son_seans_da_durur(self):
        v = self.mum("2026-12-23 04:00", "2026-12-23 09:30", v=None) + self.mum("2026-12-23 09:30", "2026-12-23 16:00") + self.mum("2026-12-23 16:00", "2026-12-23 20:00", v=None)
        x, istek = self.cek(v + self.mum("2026-12-28 04:00", "2026-12-28 07:00", v=None), "2026-12-28 07:00")
        self.assertEqual(istek[1:], ("2d", "5m", True))
        self.assertEqual([sum(q.get("s", 0) == k for q in x) for k in (0, 1, 2)], [78, 66 + 36, 48])

    def test_kapanis_muzayedesi_seanstandir(self):
        x, _ = self.cek(self.mum("2026-12-23 15:55", "2026-12-23 16:05") + self.mum("2026-12-23 16:05", "2026-12-23 16:30", v=None), "2026-12-23 17:00")
        self.assertEqual([q.get("s", 0) for q in x], [0, 0, 2, 2, 2, 2, 2])

    def test_yarim_gun(self):
        x, _ = self.cek(self.mum("2026-12-24 09:30", "2026-12-24 13:05") + self.mum("2026-12-24 13:05", "2026-12-24 15:00", v=None), "2026-12-24 18:00")
        self.assertEqual([q.get("s", 0) for q in x], [0] * 43 + [2] * 23)

    def test_istenmeyince_gelmez(self):
        x, istek = self.cek(self.mum("2026-12-23 04:00", "2026-12-23 20:00"), "2026-12-23 21:00", ext=False)
        self.assertEqual(istek[1:], ("1d", "5m"))
        self.assertFalse(any(q.get("s") for q in x) or x[0]["t"] < self.ny("2026-12-23 09:25").timestamp())

    def test_saatlik_acilis_seans_oncesine_karismaz(self):
        a = [dict(self.mum(f"2026-12-23 {s}", "2026-12-23 23:00", 60)[0], **k) for s, k in (("09:00", {"s": 1}), ("09:30", {}), ("10:30", {}))]
        self.assertEqual([x["t"] for x in grafik._adim(a, 3600)], [x["t"] for x in a])

    def test_fiyat(self):
        r = hisse("US", "TST")
        def q(px, ts, tip, kind="US", kapanis="2026-12-24 13:00"):
            return {"sym": r["sym"], "kind": kind, "px": 100.0, "ts": self.ny(kapanis).timestamp(), "extra": {"ext": {"px": px, "ts": self.ny(ts).timestamp(), "type": tip}}}
        al = lambda x, simdi: quotes.off_hours(x, self.ny(simdi))
        x = al(q(98.0, "2026-12-28 06:48", "PRE_MKT"), "2026-12-28 06:50")
        self.assertEqual((x["k"], round(x["pct"], 6), round(x["chg"], 6)), ("pre", -2.0, -2.0))
        self.assertEqual(al(q(101.0, "2026-12-24 14:00", "POST_MKT"), "2026-12-24 14:01")["k"], "post")          # yarım gün: takvim seansı açık sanır
        self.assertIsNone(al(q(98.0, "2026-12-28 09:20", "PRE_MKT"), "2026-12-28 09:40"))                        # seans açıldı
        self.assertIsNone(al(q(98.0, "2026-12-24 12:00", "PRE_MKT"), "2026-12-24 20:30"))                        # kapanıştan eski
        self.assertIsNone(al(q(98.0, "2026-12-28 06:48", "PRE_MKT"), "2027-01-04 06:00"))                        # bir hafta yenilenmemiş
        self.assertIsNone(al(q(98.0, "2026-12-28 06:48", "PRE_MKT", kind="EQ"), "2026-12-28 06:50"))


if __name__ == "__main__":
    unittest.main()

"""Yabancı hissenin programın geri kalanına bağlanması: uzun geçmiş ve düzeltme türleri, kıyas endeksi, gün içi, teknik analiz, strateji sınaması,
haber, enflasyon ve arama. Kaynaklar sahte, beklenen sayılar elle hesaplanmış."""
import datetime as dt
import random
import unittest
from unittest import mock

from bt import fn
from bt.core import errors, req, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.fn import _komut, _ortak, analiz, grafik, haber, strateji
from bt.model import bars, borsa, dunya, etf, ev, haber as hab, haberad, hisse as H, inst, kiyas, makro as M, reel as R, stats, yurtdisi
from bt.sources import news, yahoo
from tests.sahte import Dunya, an, gunler, hisse, kot, seri

fn.load_all()
GUN = gunler(20261224, 300)


def mumlar(by, off=0, saat="12:00", temettu=(), bolunme=()):
    """yahoo.chart yanıtı. by: {gün: kapanış}; temettu, bolunme: [(gün, değer)]"""
    t = lambda d: int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} {saat}"))
    return {"meta": {"off": off, "ccy": "USD", "name": "", "typ": "EQUITY"}, "bars": [{"t": t(d), "o": c, "h": c, "l": c, "c": c, "v": 1000.0} for d, c in sorted(by.items())],
            "div": [(t(d), v) for d, v in temettu], "split": [(t(d), v) for d, v in bolunme]}


def gecmis(sym, by, src="cnbc"):
    """Günlük kapanışları yazar ve yeni inmiş sayar; test sırasında arkada indirme başlamaz."""
    bars.put(sym, [(d, None, None, None, c, None, None) for d, c in sorted(by.items())], src)
    bars._mark(sym)


def bloklar(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from bloklar(v)
    elif isinstance(x, list):
        for v in x:
            yield from bloklar(v)


def kutular(r):
    return {x["k"]: x["v"] for b in bloklar(r["blocks"]) if b.get("t") == "tiles" for x in b["items"]}


class Gecmis(Dunya):
    """İlk açılışta inen on yıllık günlük ve baştan beri haftalık geçmiş"""
    G = gunler(20261224, 6)                       # 17, 18, 21, 22, 23, 24 Aralık

    def setUp(self):
        super().setUp()
        self.r, self.y, self.soru = hisse("US", "AAPL", "Apple Inc.", 6), {}, []

        def chart(sym, rng="5y", iv="1d"):
            self.soru.append((rng, iv))
            if iv not in self.y:
                raise FetchError(errors.NOTFOUND, sym)
            return self.y[iv]
        p = mock.patch.object(yahoo, "chart", chart)
        p.start()
        self.addCleanup(p.stop)

    def indir(self):
        ev = {"temettu": [(20161205, 0.5), (20261221, 1.0), (20261223, 2.0)], "bolunme": [(20261222, 4.0)]}
        self.y = {"1d": mumlar(dict(zip(self.G, (100.0, 101.0, 102.0, 103.0, 104.0, 105.0))), **ev), "1wk": mumlar({20161128: 50.0, 20161205: 51.0}, -18000, "05:00", **ev)}
        bars._load(self.r, "yh:AAPL")

    def test_uc_duzeltme(self):
        """22 Aralık'ta bire dört bölünme; 21'inde bugünkü payla 1, 23'ünde 2 dolar temettü."""
        self.indir()
        h = {a: bars.hist("US:AAPL", adj=a) for a in ("split", "none", "all")}
        self.assertEqual((h["split"]["d"], h["split"]["c"]), (self.G, [100, 101, 102, 103, 104, 105]))
        self.assertEqual((h["none"]["c"], h["none"]["v"]), ([400, 404, 408, 103, 104, 105], [250, 250, 250, 1000, 1000, 1000]))
        k2 = 1 - 2 / 103
        k1 = k2 * (1 - 1 / 101)
        for a, b in zip(h["all"]["c"], (100 * k1, 101 * k1, 102 * k2, 103 * k2, 104, 105)):
            self.assertAlmostEqual(a, b)
        self.assertGreater(h["all"]["c"][-1] / h["all"]["c"][0], 1.05)                          # temettülü getiri fiyat getirisinden büyük

    def test_haftalik_eki(self):
        """On yıldan eskisi haftalık; o dönemin temettüsü de "temettü dahil" seriye girer."""
        self.indir()
        h, note = bars.long_hist("US:AAPL")
        self.assertEqual((h["d"], h["c"][:2], note), ([20161202, 20161209] + self.G, [50, 51], "17 Ara 2026 öncesi haftalık."))
        a = bars.long_hist("US:AAPL", adj="all")[0]["c"]
        self.assertAlmostEqual(a[0] / a[1], 50 * (1 - 0.5 / 50) / 51)

    def test_hp_ve_comp_ayni_seriyi_kullanir(self):
        """Haftalık bölüm üç düzeltmede de günlükle aynı biçimde düzeltilir: 9 Aralık 2016 ile 17 Aralık 2026 arasında yalnız fiyatın kendi değişimi vardır."""
        self.indir()
        for a in ("split", "none", "all"):
            h, ilk = H.long("US:AAPL", adj=a)
            self.assertEqual((h, ilk), (bars.long_hist("US:AAPL", adj=a)[0], 20261217), a)
        self.assertEqual(H.long("US:AAPL", adj="none")[0]["c"][:3], [200, 204, 400])                  # o günün tahtasındaki fiyat: dörde bölünmeden önce
        self.assertEqual(H.long("US:AAPL", 0, 20261218)[0]["d"], [20161202, 20161209, 20261217, 20261218])
        self.assertEqual(H.long("US:AAPL", 20261217)[1], 0)                                          # haftalık bölüme girilmedi

    def test_olaylar(self):
        self.indir()
        self.assertEqual([(e["d"], e["k"], e["t"]) for e in grafik.world_events(self.r, self.G)],
                         [(20261221, "T", "Temettü 4 USD (bugünkü payla 1)"), (20261222, "S", "Bölünme: 1 pay 4 pay oldu"), (20261223, "T", "Temettü 2 USD")])

    def test_yeni_bolunme_butun_gecmisi_yeniler(self):
        self.indir()
        self.assertEqual(self.soru, [("10y", "1d"), ("max", "1wk")])
        self.saat.t += 86400
        bars._load(self.r, "yh:AAPL")
        self.assertEqual(self.soru[2:], [("3mo", "1d")])                                        # yalnız son aylar
        self.saat.t += 86400
        self.y["1d"] = mumlar(dict(zip(self.G, (50.0, 50.5, 51.0, 51.5, 52.0, 52.5))), bolunme=[(20261224, 2.0)])
        bars._load(self.r, "yh:AAPL")
        self.assertEqual(self.soru[3:], [("3mo", "1d"), ("10y", "1d"), ("max", "1wk")])
        self.assertEqual(bars.hist("US:AAPL", fresh=False)["c"], [50.0, 50.5, 51.0, 51.5, 52.0, 52.5])

    def test_haftalik_mumun_gunu(self):
        """Haftalık mum pazartesiyle tarihlenir, kapanışı haftanın son işlem gününündür; yaz saatinde gece yarısı kışınkinden bir saat öncedir. Süren haftanın yanına eklenen günlük mum atlanır."""
        g = lambda by, off, saat, week: [x[0] for x in bars._candles(mumlar(by, off, saat), off, week)]
        self.assertEqual(g({20261207: 1.0}, -18000, "05:00", range(5)), [20261211])
        self.assertEqual(g({20260706: 1.0}, -18000, "04:00", range(5)), [20260710])             # New York yazın UTC−4
        self.assertEqual(g({20261214: 1.0, 20261221: 1.0, 20261224: 1.0}, 0, "00:00", range(5)), [20261218, 20261225])
        self.assertEqual(g({20261206: 1.0}, 10800, "21:00", (6, 0, 1, 2, 3)), [20261213])       # Riyad: pazartesi başlayan hafta ertesi pazarı da içerir

    def test_kaba_gecmis(self):
        """Kaynağın üç aylık adımla verdiği eski geçmiş haftalık sayılmaz, yeniden iner."""
        yaz = lambda adim: bars.put("US:AAPL", [(tr.ymd(dt.date(2010, 1, 1) + dt.timedelta(days=adim * i)), None, None, None, 1.0, None, None) for i in range(12)], "yahoo", weekly=True)
        yaz(91)
        self.assertTrue(bars._coarse(self.r["id"]))
        mdb.ex("DELETE FROM wbars")
        yaz(7)
        self.assertFalse(bars._coarse(self.r["id"]))

    def test_bir_yillik_kapanisla_acilir(self):
        self.assertFalse(bars.coming(self.r))
        seri(self.r, {d: 100.0 + i for i, d in enumerate(GUN[-250:])})
        self.assertTrue(bars.coming(self.r))
        h = bars.hist("US:AAPL", fresh=False)
        self.assertEqual((h["d"][-1], h["c"][-1], h["v"][-1]), (20261224, 349.0, None))
        c = mock.Mock(r=self.r, sources=[])
        _ortak.incoming(c)
        self.assertIn("temettü hariç", c.warn.call_args[0][0])
        self.indir()
        self.assertFalse(bars.coming(self.r))


class Kiyas(Dunya):
    def test_kendi_borsasi(self):
        for m, kod, bekle in (("DE", "SAP.DE", "W:DAX"), ("US", "AAPL", "W:SPX"), ("JP", "7203.T", "W:NKY"), ("KW", "NBK.KW", "")):
            self.assertEqual(kiyas.index(hisse(m, kod)), bekle)
        self.assertEqual(kiyas.index({"kind": "EQ", "code": "THYAO"}), "IDX:XU100")

    def test_endeks_ve_ortalama(self):
        a, k = hisse("DE", "SAP.DE"), hisse("KW", "NBK.KW")
        gecmis("W:DAX", {d: 1000.0 + i for i, d in enumerate(GUN)})
        q = kiyas.of(a, GUN[-200], fresh=False)
        self.assertEqual((q.sym, q.name, q.d[0], q.day0, q.own, q.to), ("W:DAX", "DAX", GUN[-200], GUN[0], False, "DAX endeksine göre"))
        with mock.patch.object(kiyas, "average", lambda b: (GUN[-250:], [100.0] * 250)):
            q = kiyas.of(k, fresh=False)
            self.assertEqual((q.sym, q.name, q.own, len(q.d)), ("", "Kuveyt borsasının ortalaması", True, 250))
            self.assertIn("ana endeksinin geçmişi kaynaklarda yok", q.note)
            mdb.ex("DELETE FROM bars WHERE inst=? AND d<?", inst.iid("W:DAX"), GUN[-30])         # endeksin elde bir ayı kaldı: ortalama kullanılır
            self.assertEqual(kiyas.of(a, fresh=False).sym, "")

    def test_kapanis_saatleri(self):
        for m, kod in (("DE", "SAP.DE"), ("US", "AAPL"), ("US", "MSFT"), ("JP", "7203.T")):
            hisse(m, kod)
        self.assertEqual([kiyas.closing(s) for s in ("US:AAPL", "INT:SAP.DE", "INT:7203.T", "EQ:THYAO")], [("ABD", 24.0), ("Almanya", 19.5), ("Japonya", 9.5), ("Borsa İstanbul", 18.0)])
        self.assertEqual((kiyas.late("US:AAPL", "US:MSFT"), kiyas.late("US:AAPL", "INT:7203.T"), kiyas.late("EQ:THYAO", "INT:SAP.DE"), kiyas.late("EQ:THYAO", "EQ:GARAN")), (False, True, True, False))
        self.assertIn("Japonya 09.30, Borsa İstanbul 18.00, ABD 00.00", kiyas.late_text("US:AAPL", "EQ:THYAO", "INT:7203.T"))

    def test_getiri_tablosu(self):
        """Hisse 100'den 110'a, avro/TL 40'tan 60'a, avro/dolar 1'den 1,1'e, DAX 1000'den 1200'e; yıl içinde 5 avro temettü. DAX temettüyü sayar: temettülü getiriyle kıyaslanır."""
        a = hisse("DE", "SAP.DE")
        adim = lambda x, y: {d: x if d < 20261201 else y for d in GUN}
        gecmis("INT:SAP.DE", adim(100.0, 110.0), "yahoo")
        mdb.ex("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", a["id"], 20260615, "T", 5.0)
        for s, x, y in (("FX:EURTRY", 40.0, 60.0), ("FX:EURUSD", 1.0, 1.1), ("FX:USDTRY", 40.0, 60 / 1.1), ("W:DAX", 1000.0, 1200.0)):
            gecmis(s, adim(x, y))
        with mock.patch.object(inst, "gross", lambda s: s == "W:DAX"):
            t = _ortak.returns_table(None, "INT:SAP.DE", "INT", "EUR")
        q = {(r["n"]["v"] if isinstance(r["n"], dict) else r["n"]): r["y1"] for r in t["rows"] if "y1" in r}
        for ad, v in (("Avro", 10.0), ("Avro, temettü dahil", 110 / 95 * 100 - 100), ("Dolar", 21.0), ("TL", 65.0), ("DAX, temettü dahil", 20.0), ("DAX endeksine göre", (110 / 95 / 1.2 - 1) * 100)):
            self.assertAlmostEqual(q[ad], v, msg=ad)
        self.assertIn("yalnız “temettü dahil” satırında", t["note"])


class Ekranlar(Dunya):
    def test_beta_fotograftaki_gibi(self):
        """BETA ekranı ile borsa listesindeki beta aynı sayıdır: endeksin iki katı oynayan hissede 2."""
        gecmis("W:DAX", {d: 100.0 + n % 2 for n, d in enumerate(GUN)})
        cift = [100.0]
        for n in range(1, len(GUN)):
            cift.append(cift[-1] * (1 + 2 * ((100 + n % 2) / (100 + (n - 1) % 2) - 1)))
        r = hisse("DE", "AAA.DE")
        seri(r, dict(zip(GUN, cift)))
        bars._mark(r["sym"])
        yurtdisi.compute("DE")
        kot(r, cift[-1])
        yurtdisi.touch("DE")
        q = fn.run("BETA", {"s": "INT:AAA.DE"})
        self.assertIsNone(q.get("error"))
        self.assertAlmostEqual(kutular(q)["Beta"], 2, 3)
        self.assertAlmostEqual(yurtdisi.snap("DE")[1]["AAA.DE"]["beta"], 2, 3)
        self.assertEqual([x["src"] for x in q["src"]].count("CNBC"), 1)                         # hisse ile endeks aynı kaynaktan: bir kez yazar

    def test_betada_olcutun_kaynagi(self):
        """Ölçüt başka kaynaktansa o da yazar: Bitcoin Binance'ten, S&P 500 CNBC'den."""
        r = random.Random(3)
        for s in ("CRY:BTCUSD", "W:SPX"):
            gecmis(s, {d: 100 + r.uniform(-1, 1) for d in GUN})
        q = fn.run("BETA", {"s": "CRY:BTCUSD"})
        self.assertIsNone(q.get("error"))
        self.assertIn("CNBC", ", ".join(x["src"] for x in q["src"]))

    def test_tarama_ilerlemesi(self):
        """İlk tarama sürerken yüzdesi yazılır; her adımda onu bekleyen ekran yenilenir."""
        for kod in ("AAA.DE", "BBB.DE", "CCC.DE", "DDD.DE"):
            seri(hisse("DE", kod), {d: 100.0 + i % 3 for i, d in enumerate(GUN)})
        gor = []
        with mock.patch.object(analiz, "ADIM", 0), mock.patch.object(req, "step", lambda: gor.append(analiz._yuzde["DE"])):
            analiz._scan_abroad("DE", ["AAA.DE", "BBB.DE", "CCC.DE", "DDD.DE", "YOK.DE"])
        self.assertEqual(gor, [0, 25, 50, 75])
        self.assertEqual(analiz._yuzde, {})

    def test_makasta_para_biter(self):
        """Açığa satılan hisse üçe katlanınca sermaye sıfırlanır: günü yazılır, düz çizginin oynaklığı yazılmaz."""
        kalem = lambda r: {x["k"]: x["v"] for b in bloklar(r["blocks"]) if b.get("t") == "kv" for x in b["items"]}
        r = random.Random(7)
        for kod, px, pay, kat in (("AAA.DE", 100, 0.1, 1), ("BBB.DE", 50, 1, 4), ("CCC.DE", 50, 1, 1)):          # BBB: 200. günde %10, 205. günde dört katına
            hisse("DE", kod)
            gecmis("INT:" + kod, {d: (px + r.uniform(-pay, pay)) * (1 if i < 200 or kat == 1 else 1.1 if i < 205 else kat) for i, d in enumerate(GUN)}, "yahoo")
        r = fn.run("SPRD", {"s": "INT:AAA.DE", "a": "BBB.DE"})
        self.assertIsNone(r.get("error"))
        self.assertEqual((kutular(r)["Geçmiş testi, yıllık"], kalem(r)["Paranın bittiği gün"]), (-100, GUN[205]))
        self.assertNotIn("Yıllık oynaklık", kalem(r))
        self.assertTrue(any((b.get("note") or "").startswith(tr.day(GUN[205]) + " gününde para bitti") for b in bloklar(r["blocks"])))
        r = fn.run("SPRD", {"s": "INT:AAA.DE", "a": "CCC.DE"})
        self.assertIn("Yıllık oynaklık", kalem(r))
        self.assertNotIn("Paranın bittiği gün", kalem(r))

    def test_sinyaller(self):
        """Yalnız kapanışla bulunabilen sinyaller aranır; son gün zirve yapan hisse listede, düz giden değil."""
        for kod, f in (("AAA.DE", lambda i: 100.0 + i % 3), ("BBB.DE", lambda i: 100.0 + i % 3 + (20 if i == len(GUN) - 1 else 0)), ("CCC.DE", lambda i: 50.0)):
            seri(hisse("DE", kod), {d: f(i) for i, d in enumerate(GUN)})
        q = analiz._scan_abroad("DE", ["AAA.DE", "BBB.DE", "CCC.DE"])
        self.assertEqual(q["n"], 3)
        self.assertEqual({k for c, k, d in q["xs"] if c == "BBB.DE" and d == 20261224} & {"dcu", "hi52"}, {"dcu", "hi52"})
        self.assertFalse({k for _, k, _ in q["xs"]} & {"stu", "std", "ichu", "ichd", "volu", "vold"})
        self.assertNotIn("CCC.DE", {c for c, _, _ in q["xs"]})

    def test_strateji_bist_kurali_uygulanmaz(self):
        """%40'lık düşüş yabancı hissede gerçek bir gündür; BIST'teki gibi eksik bölünme sayılmaz, fiyat sınırı kilidi de yoktur."""
        gecmis("W:DAX", {d: 1000.0 for d in GUN})
        hisse("DE", "AAA.DE")
        gecmis("INT:AAA.DE", {d: 100.0 if d < 20261001 else 60.0 for d in GUN}, "yahoo")
        with mock.patch.object(inst, "gross", lambda s: s == "W:DAX"):
            b = strateji.Bench("INT:AAA.DE", "INT", "EUR", fresh=False)
            self.assertEqual((b.odd, b.lock, b.rival, b.rival_long), ([], None, "DAX", "DAX (temettü dahil)"))
        self.assertEqual((b.h["c"][0], b.h["c"][-1]), (100, 60))

    def test_bist_ekrani_yabanci_sembolle(self):
        """Eskiden yalnız Borsa İstanbul'u kapsayan ekranlar yabancı hisseyi geri çevirmez"""
        hisse("US", "AAPL", "Apple Inc.", 6)
        for f in ("FKT", "OLAY"):
            e = fn.run(f, {"a": "AAPL"}).get("error") or {}
            self.assertNotIn("yalnız Borsa İstanbul", e.get("msg", ""))

    def test_ogle_arasi(self):
        """Tokyo 11.30–12.30 arası kapalıdır: beş dakikalık grafikte on iki boş adım. New York ara vermez."""
        t = lambda s: int(an("2026-12-25 " + s))
        jp = [*range(t("00:00"), t("02:30"), 300), *range(t("03:30"), t("06:30"), 300)]
        self.assertEqual(grafik.breaks(borsa.need("JP"), jp, 5), list(range(t("02:30"), t("03:30"), 300)))
        us = list(range(int(an("2026-12-23 14:30")), int(an("2026-12-23 21:00")), 300))
        self.assertEqual(grafik.breaks(borsa.need("US"), us, 5), [])

    def test_seans_disi_mum_atilir(self):
        r = hisse("US", "AAPL")
        v = mumlar({20261223: 1.0})
        v["bars"] = [dict(v["bars"][0], t=int(an("2026-12-23 " + s)), c=float(i)) for i, s in enumerate(("12:00", "14:30", "20:55", "21:05", "23:00"))]
        with mock.patch.object(yahoo, "chart", lambda *a: v):
            self.assertEqual([x["c"] for x in grafik._seans(r, 1, 5)[0]], [1.0, 2.0, 3.0])          # seans 14.30–21.00 UTC; kapanış müzayedesi içinde


class Haber(Dunya):
    def setUp(self):
        super().setUp()
        for m, kod, ad, sz in (("US", "TGT", "Target Corporation", 5), ("US", "GOOGL", "Alphabet Inc. (A)", 6), ("US", "MRK", "Merck & Company, Inc.", 6), ("US", "C", "Citigroup Inc.", 6), ("INT", "MRK.DE", "MERCK KGaA", 6),
                               ("INT", "SHEL.L", "Shell plc", 6), ("INT", "NESN.SW", "Nestlé SA", 6), ("INT", "NESTLEIND.NS", "Nestle India Limited", 5), ("INT", "7203.T", "Toyota Motor Corp.", 6), ("INT", "3116.T", "Toyota Boshoku Corp.", 4),
                               ("INT", "SAP.DE", "SAP SE", 6), ("INT", "SAP.TO", "Saputo Inc.", 4), ("US", "PRU", "Prudential Financial, Inc.", 5), ("INT", "PRU.L", "Prudential plc", 5)):
            hisse(m if m == "US" else borsa.by_suffix(kod.rpartition(".")[2]), kod, ad, sz, **({"sektor": "Finans"} if kod == "C" else {}))

    def test_eslesme(self):
        for s, title, bekle in (
                ("US:TGT", "Target Stock Is Up 64% This Year", True), ("US:TGT", "Why Is Target Stock Falling Monday?", True), ("US:TGT", "Goldman raises price target on Nvidia", False), ("US:TGT", "Apple Price Target Lifted to $300", False), ("US:TGT", "Is this retailer (TGT) a buy?", True),
                ("US:GOOGL", "Google fined by EU regulators", True), ("US:MRK", "Merck KGaA raises outlook", False), ("INT:MRK.DE", "Merck KGaA raises outlook", True), ("US:MRK", "Merck's Keytruda sales rise", True),
                ("INT:SHEL.L", "Shell cuts jobs in oil trading unit", True), ("INT:SHEL.L", "Empty shell found on the beach", False),
                ("INT:NESN.SW", "Nestlé sells water brands", True), ("INT:NESN.SW", "Nestle India shares jump after results", False), ("INT:NESTLEIND.NS", "Nestlé India shares jump after results", True),
                ("INT:7203.T", "Toyota raises full-year forecast", True), ("INT:7203.T", "Toyota Boshoku posts record profit", False), ("INT:3116.T", "Toyota Boshoku posts record profit", True), ("INT:3116.T", "Toyota raises full-year forecast", False),
                ("INT:SAP.DE", "SAP shares drop after earnings", True), ("INT:SAP.DE", "Saputo earnings beat estimates", False), ("INT:SAP.TO", "Saputo earnings beat estimates", True), ("INT:SAP.TO", "SAP shares drop after earnings", False),                      # kod büyük olanındır
                ("INT:SAP.DE", "Is this software maker (SAP) a buy?", True), ("INT:PRU.L", "Is this insurer (PRU) a buy?", False), ("US:PRU", "Is this insurer (PRU) a buy?", True)):
            with self.subTest(s, title=title):
                self.assertEqual(haberad.taniyan(inst.get(s)).uyar(title), bekle)

    def test_sorgu(self):
        self.assertIn('"Target stock"', haberad.sorgu(haberad.taniyan(inst.get("US:TGT")), "en"))
        self.assertNotIn('"Target" ', haberad.sorgu(haberad.taniyan(inst.get("US:TGT")), "en"))
        self.assertTrue(haberad.sorgu(haberad.taniyan(inst.get("INT:7203.T")), "tr").startswith('"Toyota" (hisse OR'))

    def test_sablon(self):
        c, t = inst.get("US:C"), inst.get("INT:7203.T")
        for r, title, bekle in ((t, "Toyota Motor (TM) Stock Price, News, Quote & History", True), (t, "Toyota raises price of RAV4", False), (c, "Citi raises Nvidia price target to $300", True), (c, "Citigroup stock price target raised by Evercore", False), (c, "Citi confirms sale of frozen Russian shares", False)):
            with self.subTest(title):
                self.assertEqual(haberad.sablon(r, title), bekle)

    def test_fon_ve_tahvil(self):
        self.assertEqual(set(inst.FUNDS), {*etf.ABD, etf.GRP})
        f, b, u = hisse("US", "EWG", "iShares MSCI Germany ETF", grp="ABD fonu"), hisse("US", "TBB", "AT&T Inc. 5.35% Global Notes due 2066", grp=inst.NOTES), hisse("DE", "EUNL.DE", "iShares Core MSCI World UCITS ETF", grp=etf.GRP)
        self.assertEqual([haberad.taniyan(x).adlar for x in (f, b, u)], [["EWG ETF"], ["AT&T"], ["EUNL ETF"]])
        self.assertEqual([inst.tag(x) for x in (f, b, u, inst.get("INT:SAP.DE"))], ["ABD fonu", "ABD borsa tahvili", "Almanya · fon", "Almanya · Xetra"])

    def test_tepki_gunu(self):
        """Haber, borsanın kendi saatiyle kapanıştan sonra çıktıysa ertesi işlem gününe yazılır: Tokyo 06.30'da, New York 21.00'de (UTC) kapanır."""
        ds, jp, us = [20261222, 20261223, 20261224, 20261225], borsa.need("JP"), borsa.need("US")
        self.assertEqual([hab.tepki_gunu(an("2026-12-" + s), ds, b=b) for s, b in (("24 04:00", jp), ("24 07:00", jp), ("23 20:30", us), ("23 21:30", us))], [2, 3, 1, 2])
        self.assertIsNone(hab.tepki_gunu(an("2026-12-24 21:30"), ds[:3], b=us))
        self.assertEqual([hab.tepki_gunu(an("2026-12-23 " + s), ds) for s in ("14:59", "15:00")], [1, 2])          # BIST: 18.00

    def ekran(self, bulunan, **p):
        now = self.saat.t - 3600
        with mock.patch.object(news, "search", lambda q, lang: [{"title": t, "url": "https://ornek.com/" + str(i), "name": k, "src": k, "ts": now - i * 60, "lang": lang, "text": "", "cat": ""} for i, (t, k) in enumerate(bulunan)]), \
                mock.patch.object(haber.D, "news_pool", lambda wait=5: ([], {})):
            r = fn.run("N", p)
        self.assertIsNone(r.get("error"))
        return r, {b["title"]: b for b in bloklar(r["blocks"]) if b.get("kind") == "haber"}

    def test_ekran(self):
        """Başlığında şirketin geçmediği sonuç gösterilmez ve sayısı yazılır."""
        _, b = self.ekran([("Toyota Boshoku posts record profit", "Reuters"), ("Toyota raises full-year forecast", "Reuters"), ("Toyota Boshoku (TSE:3116) Stock Price, News, Quote", "X")], s="INT:3116.T")
        self.assertEqual([x["t"] for x in b["Haberler"]["items"]], ["Toyota Boshoku posts record profit"])
        self.assertEqual([(x["t"], x["r"]) for x in b["Haberler"]["gizli"]], [("Toyota raises full-year forecast", "adı başlıkta geçmiyor"), ("Toyota Boshoku (TSE:3116) Stock Price, News, Quote", "fiyat sayfası")])
        self.assertEqual(b["Ülke haberleri: Japonya"]["cmd"], "N JAPONYA")

    def test_ulke(self):
        """N ALMANYA: başlıkta ülkenin adı ve ekonomiyi anlatan bir söz aranır."""
        r, b = self.ekran([("Almanya'da enflasyon yüzde 2'ye geriledi", "AA"), ("Almanya'da kaybolan köpek bulundu", "AA"), ("Avrupa'da enflasyon geriledi", "AA"), ("Almanya ihracatı kasımda arttı", "Dünya")], a="ALMANYA")
        self.assertEqual((r["title"], r["sub"]), ("Haberler: Almanya", "Xetra, Frankfurt"))
        self.assertEqual(sorted(x["t"] for x in b["Haberler"]["items"]), ["Almanya ihracatı kasımda arttı", "Almanya'da enflasyon yüzde 2'ye geriledi"])


class Enflasyon(Dunya):
    def setUp(self):
        super().setUp()
        for x in (R._sec, dunya._mem):                                   # bir dakikalık bellekler önceki testin fiyatını taşımasın
            x.clear()
            self.addCleanup(x.clear)

    def test_aciklanmayan_ay(self):
        """ABD Ekim 2025'i açıklamadı: komşu ayların ortasından geçer. Son aydan sonrası son üç ayın hızıyla, en çok altı ay uzar."""
        ix = {202508: 97.0, 202509: 100.0, 202511: 104.04, 202512: 105.0}
        self.assertAlmostEqual(M.endeks_at(ix, 202510), 102.0)
        self.assertAlmostEqual(M.endeks_at(ix, 202601), 105 * 1.05 ** (1 / 3))
        self.assertIsNone(M.endeks_at(ix, 202607))
        self.assertIsNone(M.endeks_at(ix, 202507))
        self.assertIsNone(M.endeks_at({}, 202510))

    def test_dolara(self):
        """Her gün o günün kuruyla: TL'de %50 kazandıran borsa kur ikiye katlanınca dolarda %25 kaybettirir. Dolar faizi 360 gün üzerinden: yılda %3,6, günde on binde bir."""
        ds = [20260105, 20260106]
        with mock.patch.object(M, "oku", lambda s, start=0: ([20260101, 20260102, 20260103], [3.6] * 3) if s == "FEDFUNDS" else ([], [])):
            V = M.dolara({"XU100": (ds, [1000.0, 1500.0]), "USD": (ds, [10.0, 20.0])})
        self.assertEqual((V["XU100"], V["TL"]), ((ds, [100.0, 75.0]), (ds, [0.1, 0.05])))
        self.assertNotIn("USD", V)
        self.assertAlmostEqual(V["FED"][1][2] / V["FED"][1][0], 1.0001 ** 2)
        self.assertEqual(M.dolara({"XU100": (ds, [1.0, 2.0])}), {})

    def test_altin_ayin_ortalama_kuruyla(self):
        """Şubat 2001: kur ayın sonunda sıçradı. Aylık TL ortalaması günün kuruna bölünürse altın olmayan bir çöküş gösterir."""
        kur = ([20010201, 20010215, 20010228], [0.6, 0.6, 0.9])
        with mock.patch.object(M, "oku", lambda s, start=0: ([20010201], [5.6])), mock.patch.object(M, "_kapanis", lambda s, c="": ([20110103], [1400.0])):
            d, v = M._altin(kur)
        self.assertEqual(d[0], 20010215)
        self.assertAlmostEqual(v[0], 5.6 / 0.7)

    def test_baska_ulke(self):
        """Aynı hisse iki ülkede: (1 + TL gerçek) / (1 + dolar gerçek) = kur artışı × ABD enflasyonu / Türkiye enflasyonu. Oranlar yıllık."""
        hisse("DE", "SAP.DE")
        gecmis("INT:SAP.DE", {d: 100.0 if d < 20261201 else 120.0 for d in GUN}, "yahoo")
        for s, x, y in (("FX:EURTRY", 40.0, 60.0), ("FX:EURUSD", 1.0, 1.1)):
            gecmis(s, {d: x if d < 20261201 else y for d in GUN})
        tl, usd = lambda d: 1.0 if d < 20260601 else 1.3, lambda d: 1.0 if d < 20260601 else 1.04
        s = R.dizi(inst.get("INT:SAP.DE"), "split")
        with mock.patch.object(R, "olcu", lambda u: R.Olcu(u, {202611: 1.0}, usd if u == "USA" else tl, 202001, 202611)):
            t = fn.reel._baska_ulke(mock.Mock(sym="INT:SAP.DE"), mock.Mock(e=ev.of("DE")), mock.Mock(own="EUR", T=s))
        q = {r["c"]: r for r in t["rows"]}
        for c, n, r in (("EUR", 1.2, 1.2 / 1.3), ("TRY", 1.8, 1.8 / 1.3), ("USD", 1.32, 1.32 / 1.04)):
            self.assertAlmostEqual(q[c]["n1"], stats.cagr(1, n, 365), msg=c)
            self.assertAlmostEqual(q[c]["r1"], stats.cagr(1, r, 365), msg=c)

    def test_dolar_kuru_yokken(self):
        """Dolar kurunun geçmişi yoksa yalnız öteki ülkelerin tablosu düşer: TL ile yazılan varlığın ekranı açılır, eksik olan uyarıda yazar."""
        inst.upsert([{"kind": "IDX", "code": x, "name": x, "ccy": "TRY"} for x in ("XU100", "XU030")])
        self.addCleanup(lambda: (mdb.ex("DELETE FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind='IDX')"), mdb.ex("DELETE FROM inst WHERE kind='IDX'"), inst.clear()))
        for s in ("IDX:XU100", "IDX:XU030"):
            gecmis(s, {d: 100.0 for d in GUN})
        ix = {y * 100 + m: 100.0 for y in range(2020, 2027) for m in range(1, 13)}
        var = lambda r: any("Başka ülkedeki" in str(b.get("title")) for b in bloklar(r["blocks"]))
        with mock.patch.object(R, "olcu", lambda u: R.Olcu(u, ix, lambda d: 100.0, 202001, 202612)), mock.patch.object(M, "hazirla", lambda *a: None):
            r = fn.run("REEL", {"s": "IDX:XU030", "u": "TR", "y": "1"})
            self.assertIsNone(r.get("error"))
            self.assertIn("Dolar", " ".join(r["warn"]))
            self.assertFalse(var(r))
            gecmis("FX:USDTRY", {d: 40.0 for d in GUN})
            R._sec.clear(), dunya._mem.clear()
            self.assertTrue(var(fn.run("REEL", {"s": "IDX:XU030", "u": "TR", "y": "1"})))


class Arama(Dunya):
    def test_sira(self):
        """Tam kod, sonra büyük şirket; aynı şirketin tahvili ve fonu hisseden sonra. Yeni eklenen hisse hemen bulunur."""
        for m, kod, ad, sz, kw in (("DE", "SIE.DE", "Siemens AG", 6, {}), ("IN", "SIEMENS.NS", "Siemens Limited", 5, {}), ("US", "SMNEY", "Siemens Energy AG ADR", 5, {"dup": 1}), ("US", "SGN", "Siemens Global Notes due 2040", 0, {"grp": inst.NOTES})):
            hisse(m, kod, ad, sz, **kw)
        self.assertEqual([r["sym"] for r in inst.search("siemens", 9) if r["kind"] in inst.FOREIGN], ["INT:SIE.DE", "INT:SIEMENS.NS", "US:SMNEY", "US:SGN"])
        self.assertEqual(inst.find("SIE GY")["sym"], "INT:SIE.DE")
        self.assertEqual(inst.search("zorfkalender", 5), [])
        hisse("DE", "ZFK.DE", "Zorfkalender AG", 3)
        self.assertEqual([r["sym"] for r in inst.search("zorfkalender", 5)], ["INT:ZFK.DE"])

    def test_basta_sifir(self):
        hisse("HK", "0700.HK", "Tencent Holdings Ltd.", 6)
        self.assertEqual([(inst.find(x) or {}).get("sym") for x in ("700.HK", "0700.HK", "700 HK", "0701.HK")], ["INT:0700.HK"] * 3 + [None])

    def test_pay_sinifi_orana_benzer(self):
        """BRK/B bir kod, AAPL/MSFT orandır: komut satırında, grafikte, kıyas kutusunda ve sembol listesinde aynı kural."""
        for k, n in (("AAPL", 7), ("MSFT", 5), ("BRK.B", 3)):
            hisse("US", k)
            gecmis("US:" + k, {d: 100.0 + i % n for i, d in enumerate(GUN)})
        ac = lambda kod, **p: fn.run(kod, p)
        self.assertEqual([_komut.solve(x, net=False)["s"] for x in ("BRK/B", "BRK/B GP", "GP BRK/B", "AAPL/MSFT GP")], ["US:BRK.B"] * 3 + ["AAPL/MSFT"])
        self.assertEqual([ac("GP", s=x)["sym"]["sym"] for x in ("BRK/B", "AAPL/MSFT")], ["US:BRK.B", "AAPL/MSFT"])
        self.assertEqual([[y["sym"] for b in bloklar(ac("GP", s="US:AAPL", cmp=x)["blocks"]) for y in b.get("cmp") or []] for x in ("BRK/B", "AAPL/MSFT")], [["US:BRK.B"], ["AAPL/MSFT"]])
        self.assertEqual([ac("CORR", l=x).get("error") for x in ("AAPL, BRK/B", "AAPL/MSFT, BRK/B")], [None, None])
        self.assertIsNone(ac("BETA", s="US:AAPL", b="BRK/B").get("error"))


if __name__ == "__main__":
    unittest.main()

"""Dünya serileri: kotasyondan tamamlama, önceki kapanış, vade geçişi, uzun geçmiş ve TL kurlarının düzeltilmesi."""
import datetime as dt
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from bt.core import cache, db, paths, schema
from bt.core.db import DB, mdb
from bt.core.errors import FetchError
from bt.model import bars, inst, quotes, uzun, vade
from bt.sources import cnbc
from tests.sahte import gerek

db.init()


class Tamamlama(unittest.TestCase):
    def setUp(self):
        for t in ("inst", "bars", "roll", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        inst.clear()
        inst.upsert([{"kind": "CMD", "code": "BRENT", "name": "Brent", "ccy": "USD", "meta": {"src": "@LCO.1"}}, {"kind": "W", "code": "SPX", "name": "S&P 500", "ccy": "USD", "meta": {"src": ".SPX"}}])
        bars.put("CMD:BRENT", [(20261221, 90, 91, 89, 90.61, 1, None), (20261222, 91, 94, 90, 93.9, 1, None)], "cnbc")
        bars.put("W:SPX", [(20261222, 7300, 7320, 7290, 7318.07, 1, None), (20261223, 7330, 7380, 7320, 7378.44, 1, None)], "cnbc")

    def son(self, s, n=3):
        return [(d, c) for d, c in zip(*(bars.raw(s)[k][-n:] for k in ("d", "c")))]

    def test_vadeli_uzlasma_fiyatiyla(self):
        x = dict(sym="CMD:BRENT", fut=True, ld=20261225, px=90.59, prev=90.65, settle=90.8, settle_d=20261224, ts=0)
        self.assertEqual(vade.fill([x]), 2)
        self.assertEqual(self.son("CMD:BRENT"), [(20261222, 93.9), (20261223, 90.65), (20261224, 90.8)])
        self.assertEqual(vade.fill([x]), 0)
        # yeni seans başladı: önceki kapanış artık son uzlaşma, eksik gün sanılmaz
        self.assertEqual(vade.fill([dict(x, ld=20261228, prev=90.8, px=91.0)]), 0)

    def test_endeks_seans_bitince(self):
        t = dt.datetime(2026, 12, 24, 18, 41, tzinfo=dt.timezone.utc).timestamp()
        x = dict(sym="W:SPX", fut=False, ld=20261224, px=7430.93, prev=7378.44, o=7390, h=7440, l=7385, vol=5, ts=t)
        self.assertEqual(vade.fill([x], t + 600), 0)                              # seans yeni bitti ya da sürüyor
        self.assertEqual(vade.fill([x], t + 4 * 3600), 1)
        self.assertEqual(self.son("W:SPX", 1), [(20261224, 7430.93)])
        # tatilden sonra: önceki kapanış son mumla aynıysa araya uydurma gün yazılmaz
        self.assertEqual(vade.fill([dict(x, ld=20261228, px=7450, prev=7430.93, ts=t + 4 * 86400)], t + 5 * 86400), 1)
        self.assertEqual([d for d, _ in self.son("W:SPX", 2)], [20261224, 20261228])

    def test_yenilenmis_onceki_kapanis_dune_yazilmaz(self):
        t = dt.datetime(2026, 12, 24, 18, 41, tzinfo=dt.timezone.utc).timestamp()
        mdb.ex("DELETE FROM bars WHERE d=20261223")
        x = dict(sym="W:SPX", fut=False, ld=20261224, px=7430.93, prev=7430.93, ts=t)      # kaynak önceki kapanışı biten seansınkiyle değiştirmiş
        self.assertEqual(vade.fill([x], t + 4 * 3600), 1)
        self.assertEqual(self.son("W:SPX", 2), [(20261222, 7318.07), (20261224, 7430.93)])      # 23 Aralık uydurulmadı

    def test_ileri_tarihli_mum_silinir(self):
        """Pazar günü pazartesi tarihiyle yazılmış mum, "son veri günü"nü geleceğe taşır."""
        t = dt.datetime(2026, 12, 27, 9, 0, tzinfo=dt.timezone.utc).timestamp()
        bars.put("W:SPX", [(20261224, None, None, None, 7430.93, None, None), (20261228, None, None, None, 7430.93, None, None)], "kot")
        self.assertEqual(vade.fill([], t), 0)
        self.assertEqual([d for d, _ in self.son("W:SPX", 2)], [20261223, 20261224])

    def test_uzun_bosluk_ve_bilinmeyen_atlanir(self):
        x = dict(sym="CMD:BRENT", fut=True, ld=20270125, px=90, prev=91, settle=92, settle_d=20270122, ts=0)
        self.assertEqual(vade.fill([x, dict(x, sym="CMD:YOK"), dict(x, settle_d=None)]), 0)

    def test_bitis_kurallari(self):
        # borsanın ilan ettiği bitişler
        self.assertEqual([vade.expiry("BRENT", *t) for t in ((2026, 12), (2027, 1), (2027, 2), (2026, 10))], [20261230, 20270129, 20270226, 20261030])
        self.assertEqual([vade.expiry("WTI", *t) for t in ((2027, 1), (2027, 2), (2026, 10), (2025, 12))], [20270120, 20270222, 20261020, 20251219])
        self.assertIsNone(vade.expiry("GC1", 2026, 10))

    def test_gecis_gunu(self):
        self.assertEqual(vade.roll("CMD:BRENT", 20261102, 20261030), (True, None))      # geçmişte fark bilinmiyor
        self.assertEqual(vade.roll("CMD:BRENT", 20261103, 20261102), (False, None))
        self.assertEqual(vade.roll("CMD:BRENT", 20261231, 20261230), (True, None))
        # canlıyken yakalanan geçiş
        self.assertFalse(vade.learn("CMD:BRENT", "2026-12-30", "2026-12-30", 20261230, 90.0))
        self.assertTrue(vade.learn("CMD:BRENT", "2026-12-30", "2027-01-29", 20261231, 88.0))
        self.assertEqual(vade.roll("CMD:BRENT", 20261231, 20261230), (True, 88.0))
        self.assertFalse(vade.learn("CMD:BRENT", "2027-01-29", "2026-12-30", 20270101, 1.0))      # geriye geçiş olmaz
        # geç fark edilirse gün bilinir, fark bilinmez
        self.assertTrue(vade.learn("CMD:BRENT", "2027-01-29", "2027-02-26", 20270205, 80.0))
        self.assertEqual(vade.roll("CMD:BRENT", 20270201, 20270129), (True, None))

    @gerek("cnbc")
    def test_kaynagin_tarihleri(self):
        self.assertEqual(cnbc._date("2026-12-24T19:06:34.000-0500"), 20261224)
        self.assertEqual(cnbc._date("2026-12-23"), 20261223)
        self.assertIsNone(cnbc._date(""))
        self.assertEqual(dt.datetime.fromtimestamp(cnbc._ts("2026-12-23"), dt.timezone.utc).hour, 16)
        self.assertIsNone(cnbc._ts("12/23/26"))


class DovizGunu(unittest.TestCase):
    def test_new_york_17(self):
        t = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(cnbc.fx_day(t(2026, 12, 24, 21, 59)), 20261224)      # New York 16.59
        self.assertEqual(cnbc.fx_day(t(2026, 12, 25, 2, 38)), 20261225)       # New York perşembe 21.38: cumanın seansı
        self.assertEqual(cnbc.fx_day(t(2026, 12, 27, 22, 30)), 20261228)      # pazar akşamı pazartesidir
        self.assertEqual(cnbc.fx_day(t(2026, 7, 2, 20, 59)), 20260702)        # yaz saatinde sınır 21.00 UTC
        self.assertEqual(cnbc.fx_day(t(2026, 7, 2, 21, 1)), 20260703)
        self.assertEqual([cnbc.fx_day(t(2026, 3, 8, 21, 30)), cnbc.fx_day(t(2026, 11, 1, 22, 30))], [20260309, 20261102])      # saat değişen pazarlar

    def test_kapali_piyasa(self):
        """Cuma 17.00'den pazar 17.00'ye gelen saat, kaynağın yenilemesidir; fiyat cumanındır."""
        t = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()
        cuma = t(2026, 12, 25, 22, 0)
        for a in ((2026, 12, 25, 22, 0), (2026, 12, 26, 12, 0), (2026, 12, 27, 9, 49), (2026, 12, 27, 21, 59)):
            self.assertEqual((cnbc.fx_day(t(*a)), cnbc.fx_last(t(*a))), (20261225, cuma), a)
        self.assertEqual(cnbc.fx_day(t(2026, 11, 1, 21, 30)), 20261030)       # kış saatine geçilen pazar, New York 16.30: daha açılmadı
        self.assertEqual([cnbc.fx_last(x) for x in (t(2026, 12, 25, 21, 59), t(2026, 12, 27, 22, 1))], [t(2026, 12, 25, 21, 59), t(2026, 12, 27, 22, 1)])


@gerek("cnbc")
class KaynakAlanlari(unittest.TestCase):
    """Alan adları ve değerler kaynağın 27 Aralık 2026 pazar günkü yanıtından."""
    def oku(self, *xs):
        v = {"FormattedQuoteResult": {"FormattedQuote": [dict({"code": 0}, **x) for x in xs]}}
        with mock.patch.object(cnbc, "fetch", return_value=SimpleNamespace(json=lambda: v)):
            return {q["cs"]: q for q in cnbc.quotes([x["symbol"] for x in xs])}

    def test_onceki_kapanis_degisim_alanindan(self):
        q = self.oku(dict(symbol=".RUT", last="2,701.397", last_time="2026-12-24", previous_day_closing="2,701.397", change="+12.617", change_pct="+0.47%"),
                     dict(symbol="IN10Y", type="BOND", last="7.272%", last_time="2026-12-24T06:30:08.000-0500", previous_day_closing="7.272%", change="+0.028"),
                     dict(symbol=".SPX", last="7,430.93", last_time="2026-12-24", previous_day_closing="7,378.44", change="+52.49"),
                     dict(symbol="US10Y", type="BOND", last="5.028%", last_time="2026-12-24T14:30:00.000-0500", previous_day_closing="5.028%", change="UNCH"),
                     dict(symbol=".YOK", last="100.00", last_time="2026-12-24", change="-2.50"))
        self.assertEqual([q[k]["prev"] for k in (".RUT", "IN10Y", ".SPX", "US10Y", ".YOK")], [2688.78, 7.244, 7378.44, 5.028, 102.5])

    def test_hafta_sonu_saati_cumaya(self):
        q = self.oku(dict(symbol="XAU=", type="INDEX", last="3,639.45", last_time="2026-12-27T04:49:50.752-0500", previous_day_closing="3,639.45", change="UNCH"),
                     dict(symbol="GB10Y-GB", type="BOND", last="5.0325%", last_time="2026-12-26T21:01:27.000+0000", previous_day_closing="5.036%", change="-0.0035"),
                     dict(symbol=".TASI", type="INDEX", last="11,000.00", last_time="2026-12-27", previous_day_closing="10,900.00", change="+100.00"))
        self.assertEqual([q[k]["ld"] for k in ("XAU=", "GB10Y-GB", ".TASI")], [20261225, 20261225, 20261227])       # Suudi borsası pazar günü açıktır
        self.assertEqual(q["XAU="]["ts"], dt.datetime(2026, 12, 25, 22, 0, tzinfo=dt.timezone.utc).timestamp())


class OncekiKapanis(unittest.TestCase):
    """Kaynak, seans bitince önceki kapanışı biten seansınkiyle değiştirir; ekranda değişim 0 görünmemeli."""
    K = bars.SRC["kot"]

    def test_is_gunu(self):
        self.assertEqual([vade.step(d, -1) for d in (20261224, 20261228, 20260102)], [20261223, 20261224, 20251231])      # hafta sonu, 25 Aralık, 1 Ocak
        self.assertEqual(vade.step(20261224, 1), 20261228)

    def test_mumdan(self):
        self.assertEqual(vade.before(34.63, 20261224, [(20261224, 34.63, 3), (20261223, 34.76, 3)]), 34.76)
        self.assertEqual(vade.before(3.2567, 20261224, [(20261223, 3.2574, 3), (20261222, 3.2268, 3)]), 3.2574)      # biten seansın mumu daha gelmemiş
        self.assertEqual(vade.before(8.129, 20261223, [(20261223, 8.129, 3), (20261222, 8.129, 3), (20261217, 8.135, 3)]), 8.129)      # gerçekten değişmemiş
        self.assertIsNone(vade.before(5.028, 20261224, [(20261224, 5.028, self.K), (20261223, 5.028, self.K), (20261222, 5.011, 3)]))  # 23 Aralık bilinmiyor
        self.assertIsNone(vade.before(7.272, 20261224, []))

    def test_kotasyonda(self):
        for t in ("inst", "bars", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        inst.clear()
        inst.upsert([{"kind": k, "code": c, "name": c, "ccy": y, "meta": {"src": s}} for k, c, y, s in (("RT", "TR10Y", "%", "TR10Y"), ("FX", "EURGBP", "GBP", "EURGBP="), ("W", "SPX", "USD", ".SPX"), ("FX", "USDTRY", "TRY", "TRY="), ("CMD", "BRENT", "USD", "@LCO.1"))])
        now = time.time()

        def kot(sym, px, prev, yas):
            mdb.ex("INSERT INTO quotes(sym,px,prev,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,'CNBC',0,'{\"ld\":20261224}')", sym, px, prev, now - yas, now)
        for s, a, b in (("RT:TR10Y", 34.76, 34.63), ("W:SPX", 7378.44, 7430.93), ("FX:EURGBP", 0.8350, 0.8366), ("FX:USDTRY", 51.4455, 51.60), ("CMD:BRENT", 90.65, 90.80)):
            bars.put(s, [(20261223, None, None, None, a, None, None), (20261224, None, None, None, b, None, None)], "cnbc")
        kot("RT:TR10Y", 34.63, 34.63, 10 * 3600)
        kot("W:SPX", 7430.93, 7378.44, 10 * 3600)
        kot("FX:EURGBP", 0.8366, 0.8366, 60)             # yeni gün sürüyor: 0 doğru
        kot("FX:USDTRY", 51.61, 51.189, 60)              # önceki kapanış gece yarısının ince piyasasından
        kot("CMD:BRENT", 90.80, 90.80, 10 * 3600)        # vadelide önceki kapanış uzlaşma fiyatıdır, dokunulmaz
        q = {s: quotes.get(s) for s in ("RT:TR10Y", "W:SPX", "FX:EURGBP", "FX:USDTRY", "CMD:BRENT")}
        self.assertAlmostEqual(q["RT:TR10Y"]["chg"], -0.13)
        self.assertIsNone(q["RT:TR10Y"]["pct"])           # faizde yüzde değil baz puan
        self.assertAlmostEqual(q["W:SPX"]["pct"], (7430.93 / 7378.44 - 1) * 100)
        self.assertEqual([q[s]["chg"] for s in ("FX:EURGBP", "CMD:BRENT")], [0, 0])
        self.assertAlmostEqual(q["FX:USDTRY"]["prev"], 51.4455)
        # faizde kaynağın önceki kapanışı bozuk olabilir: 36,78 → 38,33 bir günde +155 bp görünüyordu
        bars.put("RT:TR10Y", [(20261223, None, None, None, 38.30, None, None), (20261224, None, None, None, 38.33, None, None)], "cnbc")
        for prev, beklenen in ((36.78, 38.30), (37.95, 37.95), (None, 38.30), (38.33, 38.30)):
            mdb.ex("DELETE FROM quotes WHERE sym='RT:TR10Y'")
            kot("RT:TR10Y", 38.33, prev, 10 * 3600)
            self.assertEqual(quotes.get("RT:TR10Y")["prev"], beklenen, prev)
        mdb.ex("UPDATE bars SET d=20261221 WHERE d=20261223")                       # önceki iş günü depoda yok
        for prev, beklenen in ((36.78, None), (38.10, 38.10)):
            mdb.ex("DELETE FROM quotes WHERE sym='RT:TR10Y'")
            kot("RT:TR10Y", 38.33, prev, 10 * 3600)
            self.assertEqual((quotes.get("RT:TR10Y")["prev"], quotes.many(["RT:TR10Y"])[0]["prev"]), (beklenen, beklenen), prev)


class UzunGecmis(unittest.TestCase):
    def setUp(self):
        for t in ("inst", "bars", "wbars", "quotes", "kv"):
            mdb.ex(f"DELETE FROM {t}")
        inst.clear()

    def test_haftaliga_baglama(self):
        gun = {20230106: 100.0, 20230109: 102.0, 20230110: 104.0, 20230113: 110.0, 20230116: 111.0}
        x = uzun.anchor(gun, {20230106: 200.0, 20230113: 231.0})      # oran 2 → 2,1
        self.assertEqual((x[20230106], x[20230113]), (200.0, 231.0))
        self.assertTrue(204 < x[20230109] < x[20230110] < 2.1 * 104)
        self.assertNotIn(20230116, x)                                  # sonrasında haftalık kapanış yok
        self.assertEqual(uzun.friday(20230101), 20230106)
        self.assertEqual(uzun.friday(20230106), 20230106)

    def test_hafta_sonu_satiri_yazilmaz(self):
        inst.upsert([{"kind": "FX", "code": "USDTRY", "name": "Dolar", "ccy": "TRY", "meta": {"src": "TRY="}}, {"kind": "W", "code": "TA125", "name": "Tel Aviv", "ccy": "ILS", "meta": {"src": ".TA125"}}])
        for s in ("FX:USDTRY", "W:TA125"):
            bars.put(s, [(20261220, 1, 1, 1, 50.0, None, None), (20261221, 1, 1, 1, 51.0, None, None)], "cnbc")
        self.assertEqual(bars.raw("FX:USDTRY")["d"], [20261221])
        self.assertEqual(bars.raw("W:TA125")["d"], [20261220, 20261221])      # pazar günü açık borsa

    def test_olmayan_faiz_kaydi_bos_sayilir(self):
        """Kaynak, kaydı olmayan haftalara sıfır yazıyor: Portekiz'in Almanya farkı bir yıl boyunca eksi görünüyordu."""
        inst.upsert([{"kind": "RT", "code": k, "name": k, "ccy": "%", "meta": {"src": k}} for k in ("PT10Y", "US1M", "DE7Y")])
        mum = lambda *xs: [(d, None, None, None, c, None, None) for d, c in xs]
        bars.put("RT:PT10Y", mum((20121118, 0.0), (20121125, 0.0), (20121202, 7.59), (20121209, 7.167)), "cnbc", weekly=True)
        bars.put("RT:DE7Y", mum((20140907, 0.536), (20140914, -31.8791), (20141228, 0.152), (20190811, -0.7), (20190818, 0.0)), "cnbc", weekly=True)
        bars.put("RT:US1M", mum((20200415, 0.14), (20200416, 0.0), (20200417, 0.0), (20200420, 0.09)), "fred")
        oku = lambda s, t: mdb.tuples(f"SELECT d,c FROM {t} WHERE inst=? ORDER BY d", inst.iid(s))
        self.assertEqual(oku("RT:PT10Y", "wbars"), [(20121202, 7.59), (20121209, 7.167)])
        self.assertEqual([d for d, _ in oku("RT:DE7Y", "wbars")], [20140907, 20141228, 20190811, 20190818])      # sıfıra komşusundan inen faiz kalır
        self.assertEqual(len(oku("RT:US1M", "bars")), 4)                                                              # 2020'de ABD'nin bir aylık faizi gerçekten sıfırdı

    def test_eski_depodaki_olmayan_kayitlar_silinir(self):
        n = next(i for i, m in enumerate(schema.MARKET) if isinstance(m, str) and "RT:PT10Y" in m)
        d = DB(paths.DATA / "deneme-gecis.db", schema.MARKET[:n], precious=False)
        d.init()
        d.many("INSERT INTO inst(id,sym,kind,code) VALUES(?,?,?,?)", [(1, "RT:PT10Y", "RT", "PT10Y"), (2, "RT:JP2Y", "RT", "JP2Y"), (3, "RT:JP5Y", "RT", "JP5Y"), (4, "RT:AU2Y", "RT", "AU2Y"), (5, "FX:X", "FX", "X")])
        d.many("INSERT INTO wbars(inst,d,c,src) VALUES(?,?,?,3)", [(1, 20120101, 0.0), (1, 20121202, 7.59), (2, 20221016, 0.0), (3, 20140907, 0.176), (3, 20140914, -31.7825), (5, 20120101, -9.0)])
        d.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,3)", [(4, 20250418, 3.299), (4, 20250421, 0.02), (4, 20250422, 3.233), (5, 20250421, 0.02)])
        d.close()
        d = DB(paths.DATA / "deneme-gecis.db", schema.MARKET, precious=False)
        d.init()
        self.assertEqual(d.tuples("SELECT inst,d FROM wbars ORDER BY inst,d"), [(1, 20121202), (2, 20221016), (3, 20140907), (5, 20120101)])
        self.assertEqual(d.tuples("SELECT inst,d FROM bars ORDER BY inst,d"), [(4, 20250418), (4, 20250422), (5, 20250421)])
        d.close()

    def test_tl_kurlari(self):
        inst.upsert([{"kind": "FX", "code": c, "name": c, "ccy": "TRY", "meta": {"src": s}} for c, s in (("USDTRY", "TRY="), ("EURTRY", "EURTRY="))])
        bars.put("FX:USDTRY", [(20241223, 35.1, 35.2, 35.0, 35.17, None, None), (20241224, 35.17, 35.3, 34.78, 34.784, None, None), (20241225, 35.1, 35.3, 35.0, 35.24, None, None)], "cnbc")
        bars.put("FX:EURTRY", [(20241224, 36.58, 36.7, 36.15, 36.1649, None, None)], "cnbc")
        with mock.patch.object(uzun, "_official", lambda: {20241223: 35.18, 20241224: 35.213}), mock.patch.object(bars, "ensure"):
            self.assertEqual(uzun.mend(inst.get("FX:USDTRY")), 1)
            self.assertEqual(uzun.mend(inst.get("FX:EURTRY")), 1)
            self.assertEqual(uzun.mend(inst.get("FX:USDTRY")), 0)      # düzeltilen gün ikinci kez düzeltilmez
        self.assertEqual([round(x, 3) for x in bars.raw("FX:USDTRY")["c"]], [35.17, 35.213, 35.24])
        self.assertAlmostEqual(bars.raw("FX:EURTRY")["c"][0], 36.1649 * 35.213 / 34.784)

    def test_eksik_kalan_gecmis_yeniden_denenir(self):
        inst.upsert([{"kind": "FX", "code": "USDSEK", "name": "Kron", "ccy": "SEK", "meta": {"src": "SEK=", "fb": "ecb:USD/SEK"}}])
        r = inst.get("FX:USDSEK")
        self.assertTrue(uzun.due(r))
        hafta = [{"d": 20230106, "o": 1, "h": 1, "l": 1, "c": 10.4, "v": None}]

        def yok():
            raise FetchError("TRANSIENT", "ulaşılamadı")
        with mock.patch.object(cnbc, "chart", lambda *a: hafta):
            with mock.patch.object(uzun, "_ecb", yok):
                self.assertFalse(uzun.extend(r))
            self.assertFalse(uzun.due(r))                              # hemen değil
            mdb.ex("UPDATE kv SET fetched=fetched-? WHERE k='uzun:FX:USDSEK'", uzun.RETRY + 1)
            self.assertTrue(uzun.due(r))
            with mock.patch.object(uzun, "_ecb", lambda: [(20230105, {"USD": 1.05, "SEK": 11.0})]):
                self.assertTrue(uzun.extend(r))
        self.assertFalse(uzun.due(r))
        self.assertAlmostEqual(bars.raw("FX:USDSEK")["c"][0], 11 / 1.05)
        self.assertTrue(cache.read("uzun:FX:USDSEK")[0])


if __name__ == "__main__":
    unittest.main()

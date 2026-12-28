"""Dünya borsalarının kaynakları: yanıtın çözümlenmesi, bozuk ve yarım yanıtlar. Yanıtlar gerçeğinin biçiminde, sayıları uydurma; ağa çıkılmaz."""
from __future__ import annotations

import bz2
import csv
import io
import json
import os
import unittest
from unittest import mock

from bt.core import errors, http, kaynak, settings
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.sources import cnbc, findb, nasdaq, news, twelve, yahoo
from tests.sahte import gerek

HTML = b"<!DOCTYPE html><html><body>Service is down</body></html>"


class Ag(unittest.TestCase):
    """İstek gerçek kapıdan geçer (durum kodu, içerik denetimi, devre kesici); yalnız soket taklit edilir."""

    def setUp(self):
        self.soru, self.kod, self.govde, self.baslik = [], 200, b"", {}

        def soket(url, data, headers, timeout, total):
            self.soru.append(url)
            g = self.govde(url) if callable(self.govde) else self.govde
            return http.Resp(self.kod, self.baslik, g if isinstance(g, bytes) else json.dumps(g).encode(), url, 1, "py")
        os.environ.pop("BT_OFFLINE", None)
        http.breaker.reset()
        for p in (mock.patch.object(http, "_urllib", soket), mock.patch.object(http.Host, "slot", lambda s: None), mock.patch.object(http.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        os.environ["BT_OFFLINE"] = "1"
        http.breaker.reset()
        mdb.ex("DELETE FROM health WHERE src IN ('cnbc.quote','cnbc.chart','yahoo','findb','twelve','nasdaq.sym')")

    def tur(self, f, *a):
        with self.assertRaises(FetchError) as e:
            f(*a)
        return e.exception.kind

    def ortak(self, f, *a):
        """Her kaynağın aynı biçimde karşılaması gereken kötü yanıtlar."""
        for kod, govde, tur, istek in ((200, b'{"a": [1, 2', errors.CONTRACT, 1), (200, HTML, errors.CONTRACT, 1), (200, b"", errors.EMPTY, 1), (404, HTML, errors.NOTFOUND, 1), (500, HTML, errors.TRANSIENT, 3), (503, b"", errors.TRANSIENT, 3),
                                       (400, b"{}", errors.CONTRACT, 1), (401, b"{}", errors.AUTH, 1), (200, b"<html><title>Just a moment...</title></html>", errors.BLOCKED, 1), (403, b"", errors.BLOCKED, 1), (429, b"Too Many Requests", errors.RATE, 1)):
            with self.subTest(f=f.__name__, kod=kod, govde=govde[:20]):
                http.breaker.reset()
                self.kod, self.govde, self.soru = kod, govde, []
                self.assertEqual(self.tur(f, *a), tur)
                self.assertEqual(len(self.soru), istek)                     # yalnız geçici hatada yeniden denenir
                if tur in (errors.RATE, errors.BLOCKED):                    # sınır koyan ya da engelleyen kaynağa bir istek daha gitmez
                    self.kod, self.govde = 200, b"{}"
                    self.assertEqual(self.tur(f, *a), errors.OPEN)
                    self.assertEqual(len(self.soru), istek)


def kot(cs, last, **kw):
    return dict({"symbol": cs, "code": 0, "last": last, "last_time": "2026-12-24T12:00:00.000-0500", "curmktstatus": "REG_MKT", "realTime": "true", "type": "STOCK", "currencyCode": "USD", "name": cs}, **kw)


@gerek("cnbc")
class Cnbc(Ag):
    def q(self, *xs):
        self.govde = {"FormattedQuoteResult": {"FormattedQuote": list(xs)}}
        return cnbc.quotes([x["symbol"] for x in xs])

    def test_dolar(self):
        x, = self.q(kot("AAPL", "1,234.50", previous_day_closing="1,200.00", change="+34.50", change_pct="+2.875%", open="1,210.00", high="1,240.00", low="1,205.00", volume="12,345,678", mktcapView="3.02T", pe="31.5", eps="6.10",
                        dividend="1.04", dividendyield="0.35%", tendayavgvol="45.2M", sharesout="14.7B", enterpriseValue="3,050,000", psales="7.7"))
        self.assertEqual((x["px"], x["prev"], x["chg"], x["o"], x["h"], x["l"], x["vol"], x["ld"], x["delay"], x["ccy"]), (1234.5, 1200, 34.5, 1210, 1240, 1205, 12345678, 20261224, 0, "USD"))
        self.assertEqual((x["mcap"], x["pe"], x["eps"], x["div"], x["dy"], x["avg_vol"], x["shares"], x["psr"]), (3.02e12, 31.5, 6.1, 1.04, 0.35, 45.2e6, 14.7e9, 7.7))
        self.assertAlmostEqual(x["ev"], 3.05e12)                            # firma değeri milyon dolarla yazılır
        self.assertEqual(x["ts"], 1798131600)                               # 24.12.2026 17.00 UTC

    def test_peni(self):
        """Londra fiyatı peniyle gelir, piyasa değeri sterlinle."""
        x, = self.q(kot("VOD-GB", "95.50", currencyCode="GBp", previous_day_closing="94.00", change="1.50", open="94.2", high="96.0", low="94.1", eps="8.00", dividend="3.90", mktcapView="22.5B", yrhiprice="99.0", yrloprice="62.4"))
        self.assertEqual(tuple(round(x[k], 9) for k in ("px", "prev", "chg", "o", "h", "l", "eps", "div", "y_high", "y_low")), (0.955, 0.94, 0.015, 0.942, 0.96, 0.941, 0.08, 0.039, 0.99, 0.624))
        self.assertEqual((x["mcap"], x["ccy"]), (22.5e9, "GBP"))
        x, = self.q(kot("CPG-GB", "35.50", currencyCode="USD", previous_day_closing="35.00", change="0.50"))
        self.assertEqual((x["px"], x["ccy"]), (35.5, "USD"))                # Londra'da dolarla yazılan hisse bölünmez

    def test_agora(self):
        """Tel Aviv'de fiyat da piyasa değeri de agorayla gelir, para kodu yine de ILS'dir; kodun iki yazımında da böyledir."""
        for cs in ("TEVA-IL", "TEVA.TA"):
            x, = self.q(kot(cs, "13,300.00", currencyCode="ILS", previous_day_closing="13,000.00", change="300.00", mktcapView="15.519T", psales="305.0", eps="410.0"))
            self.assertEqual((x["px"], x["prev"], x["mcap"], x["psr"], x["eps"], x["ccy"]), (133, 130, 155.19e9, 3.05, 4.1, "ILS"), cs)
        self.assertEqual(self.q(kot("USDILS=", "3.65", currencyCode="ILS"))[0]["px"], 3.65)

    def test_sekelle_gelen_kazanc(self):
        """Tel Aviv'de hisse başına kazanç kimi şirkette agora, çoğunda şekel: ikincide kaynağın F/K'sı yüz kat büyüktür. Piyasa değeri ÷ kâr hangisi olduğunu söyler."""
        for ek, bekle in ((dict(pe="932.0", eps="3.28", revenuettm="100M", NETPROFTTM="10", mktcapView="9.3B"), (9.32, 3.28)),          # 93 milyon değer, 10 milyon kâr
                          (dict(pe="62.4", eps="4,348.95", revenuettm="29.2B", NETPROFTTM="7.26", mktcapView="12.72T"), (62.4, 43.4895)),
                          (dict(pe="250.0", eps="1,085.20", revenuettm="100M", NETPROFTTM="10", mktcapView="250B"), (250, 10.852)),              # gerçekten pahalı
                          (dict(pe="-321.0", eps="-2.96", mktcapView="950M"), (-3.21, -2.96)), (dict(pe="18.5", eps="17.49"), (18.5, 0.1749)), ({}, (None, None))):
            x, = self.q(kot("ELAL-IL", "3,054.00", currencyCode="ILS", **ek))
            self.assertEqual(tuple(None if x[k] is None else round(x[k], 9) for k in ("pe", "eps")), bekle, ek)

    def test_eksik_alan(self):
        """Yalnız fiyatı gelen hissede öteki alanlar boş kalır; sıfır yazılmaz."""
        x, = self.q({"symbol": "XYZ-DE", "code": "0", "last": "12.00"})
        self.assertEqual(x["px"], 12)
        self.assertEqual({k for k, v in x.items() if v not in (None, "")}, {"cs", "px", "delay"})
        x, = self.q(kot("XYZ-DE", "12.00", open="0.00", high="0.00", low="0", volume="", mktcapView="", previous_day_closing="N/A", change="UNCH", ExtendedMktQuote={}))
        self.assertEqual((x["o"], x["h"], x["l"], x["vol"], x["mcap"], x["prev"], x["chg"], x["ext"]), (None,) * 8)

    def test_taninmayan_kod(self):
        """Bilinmeyen kod yanıtta hata koduyla ya da fiyatsız gelir; ötekiler etkilenmez."""
        xs = self.q({"symbol": "YOK-DE", "code": 1}, kot("BOS-DE", ""), kot("UNCH-DE", "N/A"), kot("SAP-DE", "210.0"), {"symbol": "YOK2-DE", "code": "1", "last": "5"})
        self.assertEqual([x["cs"] for x in xs], ["SAP-DE"])

    def test_seans_bitince_onceki_kapanis(self):
        """Kapanışta kaynak önceki kapanışın yerine biten seansın kapanışını yazar; değişim alanından düzeltilir."""
        x, = self.q(kot("SAP-DE", "210.00", previous_day_closing="210.00", change="5.00"))
        self.assertEqual(x["prev"], 205)
        x, = self.q(kot("SAP-DE", "210.00", previous_day_closing="210.00", change="0.00"))
        self.assertEqual(x["prev"], 210)                                    # fiyat gerçekten değişmemiş
        x, = self.q(kot("SAP-DE", "210.00", change="-2.00"))
        self.assertEqual(x["prev"], 212)

    def test_yerel_gun(self):
        """Tokyo'da 25 Aralık sabahı New York'ta hâlâ 24'üdür; gün borsanın kendi günüdür."""
        x, = self.q(kot("7203.T-JP", "3540", last_time="2026-12-25T09:10:00.000+0900"))
        self.assertEqual((x["ld"], x["ts"]), (20261225, 1798157400))
        x, = self.q(kot("SAP-DE", "210", last_time="2026-12-23"))           # kapanmış piyasada yalnız gün gelir
        self.assertEqual(x["ld"], 20261223)
        x, = self.q(kot("SAP-DE", "210", last_time="dün"))
        self.assertEqual((x["ld"], x["ts"]), (None, None))

    def test_kotu_yanit(self):
        self.ortak(cnbc.quotes, ["AAPL"])
        self.kod = 200
        for g in ({}, {"FormattedQuoteResult": None}, {"FormattedQuoteResult": {"FormattedQuote": None}}, {"hata": "x"}):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(cnbc.quotes, ["AAPL"]), errors.CONTRACT, g)
        self.govde = {"FormattedQuoteResult": {"FormattedQuote": []}}
        self.assertEqual(cnbc.quotes(["AAPL"]), [])

    def test_mumlar(self):
        b = lambda t, c, **kw: dict({"tradeTime": t, "tradeTimeinMills": 1000, "open": c, "high": c, "low": c, "close": c, "volume": "5"}, **kw)
        self.govde = {"barData": {"priceBars": [b("20261222000000", "10"), b("20261223000000", None), b("20261223000000", "11", open="0", high=None), b("20261223000000", "99"), b("2026", "9"), b("20261224000000", "12", high="11.5", low="12.5", volume="0"), b("20261225000000", "13", open="0", high="14", low="12", tradeTimeinMills=1798131600999)]}}
        x = cnbc.chart("SAP-DE", "1M")
        self.assertEqual([(q["d"], q["o"], q["h"], q["l"], q["c"], q["v"]) for q in x], [(20261222, 10, 10, 10, 10, 5), (20261223, 11, 11, 11, 11, 5), (20261224, 12, 12, 12, 12, None), (20261225, 13, 14, 12, 13, 5)])
        self.assertEqual([q["t"] for q in x], [1, 1, 1, 1798131600])
        self.govde = {"barData": {"priceBars": []}}
        self.assertEqual(cnbc.chart("SAP-DE", "1M"), [])
        self.govde = {"barData": None}
        self.assertEqual(self.tur(cnbc.chart, "YOK-DE", "1M"), errors.NOTFOUND)
        self.ortak(cnbc.chart, "SAP-DE", "1M")


G = 86400
T0 = 1766448000                                                             # 23.12.2025


@gerek("yahoo")
class Yahoo(Ag):
    def test_toplu(self):
        self.govde = {"SAP.DE": {"timestamp": [T0, T0 + G, T0 + 2 * G], "close": [200.0, None, 205.5], "chartPreviousClose": 198.0}, "YENI.DE": {"timestamp": [T0 + 2 * G], "close": [7], "chartPreviousClose": None},
                      "BOS.DE": {"timestamp": None, "close": None}, "NULL.DE": None, "HEPBOS.DE": {"timestamp": [T0], "close": [None]}}
        v = yahoo.spark(["SAP.DE", "YENI.DE", "BOS.DE", "NULL.DE", "HEPBOS.DE", "YOK.DE"])
        self.assertEqual(v, {"SAP.DE": {"t": [T0, T0 + 2 * G], "c": [200.0, 205.5], "prev": 198.0}, "YENI.DE": {"t": [T0 + 2 * G], "c": [7.0], "prev": None}})
        self.assertIn("symbols=SAP.DE,YENI.DE", self.soru[0])

    def test_atilan_gunler(self):
        """Toplu servis, iki yanıyla aynı doğru üzerindeki günü yanıttan atar; aynı borsadaki ötekilerin günlerinden geri konur."""
        cuma, pzt, sali, car = T0 - 4 * G, T0 - G, T0, T0 + G
        x = lambda *q: {"t": [a for a, _ in q], "c": [b for _, b in q], "prev": None}
        v = dict({f"T{i}.DE": x((cuma, 10.0), (pzt, 11.0), (sali, 12.5), (car, 13.0)) for i in range(3)}, **{
            "HAFTA.DE": x((cuma, 10.0), (sali, 14.0), (car, 20.0)),                          # pazartesi cumadan üç, salıdan bir gün uzakta
            "DUZ.DE": x((cuma, 5.0), (car, 5.0)),                                            # hiç işlem görmemiş: kapanış değişmedi
            "DURAN.DE": x((cuma, 5.0), (car, 6.0)),                                          # art arda iki gün yok, uçlar farklı: işlemi durmuş olabilir
            "SEANS.DE": x((pzt, 10.0), (car + 30000, 11.0)),                                 # seans sürerken son nokta son işlemin saatidir; çarşamba ikinci kez yazılmaz
            "BIRIM.DE": x((pzt, 2.0), (car, 200.0))})                                        # kaynağın peniyle sterlini karıştırdığı gün
        eski = {k: json.loads(json.dumps(y)) for k, y in v.items()}
        self.assertIs(yahoo.restore(v), v)
        self.assertEqual((v["HAFTA.DE"]["t"], v["HAFTA.DE"]["c"]), ([cuma, pzt, sali, car], [10, 13, 14, 20]))
        self.assertEqual((v["DUZ.DE"]["t"], v["DUZ.DE"]["c"]), ([cuma, pzt, sali, car], [5] * 4))
        self.assertEqual((v["SEANS.DE"]["t"], v["SEANS.DE"]["c"]), ([pzt, sali, car + 30000], [10, 10.5, 11]))
        for k in ("T0.DE", "DURAN.DE", "BIRIM.DE"):
            self.assertEqual(v[k], eski[k], k)
        iki = {"A.DE": x((pzt, 1.0), (sali, 1.1), (car, 1.2)), "B.DE": x((pzt, 1.0), (car, 1.2))}
        self.assertEqual(len(yahoo.restore(iki)["B.DE"]["t"]), 2)                                               # iki koddan açık gün çıkarılmaz
        self.assertEqual(yahoo.restore({}), {})

    def test_toplu_kotu_yanit(self):
        self.ortak(yahoo.spark, ["SAP.DE"])
        self.kod = 200
        for g in ({"spark": {"result": None, "error": {"code": "Bad Request"}}}, [], [1]):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(yahoo.spark, ["SAP.DE"]), errors.CONTRACT, g)
        self.govde = {}
        self.assertEqual(yahoo.spark(["YOK.DE"]), {})

    def grafik(self, ccy="EUR", q=None, t=(T0, T0 + G, T0 + 2 * G), ev=None, **meta):
        self.govde = {"chart": {"error": None, "result": [{"meta": dict({"currency": ccy, "longName": "Deneme AG", "regularMarketPrice": 1200, "chartPreviousClose": 1000, "gmtoffset": 3600}, **meta), "timestamp": None if t is None else list(t),
                                                           "indicators": {"quote": [{"open": [1000, 1100, None], "high": [1150, 1200, 0], "low": [990, 1050, 1150], "close": [1100, None, 1200], "volume": [10, 20, 0]} if q is None else q]}, **({"events": ev} if ev else {})}]}}
        return yahoo.chart("DNM.DE")

    def test_grafik(self):
        x = self.grafik()
        self.assertEqual([(b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]) for b in x["bars"]], [(T0, 1000, 1150, 990, 1100, 10), (T0 + 2 * G, 1200, 1200, 1150, 1200, None)])
        self.assertEqual((x["meta"]["ccy"], x["meta"]["px"], x["meta"]["prev"], x["meta"]["name"], x["meta"]["off"], x["div"], x["split"]), ("EUR", 1200, 1000, "Deneme AG", 3600, [], []))

    def test_alt_birim(self):
        """Peni, agora, sent ve fils ana paraya çevrilir; temettü de çevrilir, bölünme oranı çevrilmez."""
        ev = {"dividends": {"1": {"date": T0 + G, "amount": 30}, "2": {"date": T0, "amount": 20}, "3": {"date": T0}}, "splits": {"9": {"date": T0, "numerator": 1, "denominator": 10}, "8": {"date": T0 + G, "numerator": 1, "denominator": 0}}}
        for ccy, ana, k in (("GBp", "GBP", 100), ("GBX", "GBP", 100), ("ILA", "ILS", 100), ("ZAc", "ZAR", 100), ("KWF", "KWD", 1000), ("EUR", "EUR", 1)):
            x = self.grafik(ccy, ev=ev)
            self.assertEqual((x["meta"]["ccy"], x["bars"][0]["c"], x["bars"][0]["h"], x["meta"]["px"], x["meta"]["prev"]), (ana, 1100 / k, 1150 / k, 1200 / k, 1000 / k), ccy)
            self.assertEqual((x["div"], x["split"]), ([(T0, 20 / k), (T0 + G, 30 / k)], [(T0, 0.1)]), ccy)

    def test_yarim_grafik(self):
        """Bir sütun hiç gelmese de kapanışlar yitmez."""
        for q in ({"close": [1100, None, 1200]}, {"close": [1100, None, 1200], "volume": None, "open": [], "high": None, "low": None}):
            self.assertEqual([(b["o"], b["c"], b["v"]) for b in self.grafik(q=q)["bars"]], [(1100, 1100, None), (1200, 1200, None)])
        for q, t in (({}, (T0,)), (None, None), ({"close": []}, ())):
            x = self.grafik(q=q, t=t)
            self.assertEqual((x["bars"], x["meta"]["px"]), ([], 1200))

    def test_aralik_disi_kapanis(self):
        """HGT.L, 21 Aralık 2026: gün 3,60–3,70 arasında geçti, kaynak kapanışa 5,378 (net varlık değeri) yazdı, ertesi sabah 3,61. O gün atılır.
        Ertesi sabah da orada açılan gerçek sıçrama, kapanış açık artırmasındaki küçük taşma, son gün ve yüz katlık birim hatası (onu bars düzeltir) yerinde kalır."""
        g = lambda o, h, l, c, t=(T0, T0 + G, T0 + 2 * G): [round(b["c"], 3) for b in self.grafik("GBP", q={"open": o, "high": h, "low": l, "close": c}, t=t)["bars"]]
        self.assertEqual(g([3.655, 3.66, 3.61], [3.69, 3.70, 3.675], [3.575, 3.60, 3.61], [3.665, 5.378, 3.62]), [3.665, 3.62])
        self.assertEqual(g([3.655, 3.66, 3.61], [3.69, 3.70, 3.675], [3.575, 3.60, 3.61], [3.665, 2.1, 3.62]), [3.665, 3.62])
        self.assertEqual(g([3.655, 3.66, 5.4], [3.69, 3.70, 5.5], [3.575, 3.60, 5.3], [3.665, 5.378, 5.41]), [3.665, 5.378, 5.41])
        self.assertEqual(g([3.655, 3.66, 3.61], [3.69, 3.70, 3.675], [3.575, 3.60, 3.61], [3.665, 3.75, 3.62]), [3.665, 3.75, 3.62])
        self.assertEqual(g([3.655, 3.66], [3.69, 3.70], [3.575, 3.60], [3.665, 5.378], (T0, T0 + G)), [3.665, 5.378])
        self.assertEqual(g([3.655, 3.66, 3.61], [3.69, 3.70, 3.675], [3.575, 3.60, 3.61], [3.665, 366.0, 3.62]), [3.665, 366.0, 3.62])

    def test_yil_ortasinda_kod_degisimi(self):
        """Kodu değişen şirketin yeni kodunda grafik değişim gününden başlar, eski kodu artık tanınmaz."""
        x = self.grafik(q={"open": [50], "high": [51], "low": [49], "close": [50.5], "volume": [9]}, t=(T0 + 180 * G,), chartPreviousClose=None)
        self.assertEqual((len(x["bars"]), x["bars"][0]["c"], x["meta"]["prev"]), (1, 50.5, None))
        self.govde = {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found, symbol may be delisted"}}}
        self.assertEqual(self.tur(yahoo.chart, "ESKI.DE"), errors.NOTFOUND)

    def test_grafik_kotu_yanit(self):
        self.ortak(yahoo.chart, "SAP.DE")
        self.kod = 200
        for g in ({}, {"chart": None}, {"chart": {"result": []}}):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(yahoo.chart, "SAP.DE"), errors.NOTFOUND, g)

    def test_mali_tablo(self):
        k = lambda d, v, c="EUR": {"asOfDate": d, "reportedValue": {"raw": v, "fmt": "x"}, "currencyCode": c}
        self.govde = {"timeseries": {"error": None, "result": [{"meta": {"type": ["annualNetIncome"]}, "timestamp": [1, 2], "annualNetIncome": [k("2025-12-31", 20.0), None, k("2024-12-31", 10.0), k("2023-12-31", 0)]},
                                                               {"meta": {"type": ["annualTotalAssets"]}}, {"meta": {}}, {"meta": {"type": ["quarterlyNetIncome"]}, "quarterlyNetIncome": [{"asOfDate": "2025-12-31"}, {"reportedValue": {"raw": 5}}, k("2025-09-30", None)]},
                                                               {"meta": {"type": ["annualOrdinarySharesNumber"]}, "annualOrdinarySharesNumber": [k("2025-12-31", 5.0, None)]}]}}
        self.assertEqual(yahoo.statements("SAP.DE", ["annualNetIncome"]), {"annualNetIncome": [(20231231, 0, "EUR"), (20241231, 10.0, "EUR"), (20251231, 20.0, "EUR")], "annualOrdinarySharesNumber": [(20251231, 5.0, "")]})
        self.govde = {"timeseries": {"result": []}}
        self.assertEqual(yahoo.statements("YOK.DE", ["annualNetIncome"]), {})
        self.ortak(yahoo.statements, "SAP.DE", ["annualNetIncome"])
        self.kod, self.govde = 200, {"finance": {"error": "x"}}
        http.breaker.reset()
        self.assertEqual(self.tur(yahoo.statements, "SAP.DE", ["annualNetIncome"]), errors.CONTRACT)


def dizin(*satirlar, sutun=("",) + findb.NEED):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(sutun)
    for s in satirlar:
        w.writerow([s.get(c, "") for c in sutun])
    return f.getvalue()


class Dizinler(Ag):
    SAP = {"symbol": "SAP.DE", "name": "SAP SE", "summary": 'SAP, "kurumsal" yazılım\nüretir; ikinci satır', "currency": "EUR", "sector": "Information Technology", "country": "Germany", "market_cap": "Mega Cap", "delisted": "False"}

    def test_sirket_dizini(self):
        t = dizin(self.SAP, dict(self.SAP, symbol="ESKI.DE", delisted="True"), dict(self.SAP, symbol="BOS.DE", delisted=""), {"symbol": "TEK"})
        x = list(findb.rows(bz2.compress(t.encode())))
        self.assertEqual([r["symbol"] for r in x], ["SAP.DE", "BOS.DE", "TEK"])
        self.assertEqual((x[0]["summary"], x[0]["currency"], set(x[0])), (self.SAP["summary"], "EUR", set(findb.NEED)))

    def test_yarim_satir_atlanir(self):
        """Yarıda kesilmiş CSV: eksik sütunlu son satır yanlış sütuna kaymadan düşer."""
        t = dizin(self.SAP, dict(self.SAP, symbol="YARIM.DE", summary="kısa"))
        self.assertEqual([r["symbol"] for r in findb.rows(bz2.compress(t[:-30].encode()))], ["SAP.DE"])

    def test_sutun_degisirse(self):
        t = dizin(self.SAP, sutun=tuple(c for c in findb.NEED if c != "country"))
        with self.assertRaises(FetchError) as e:
            list(findb.rows(bz2.compress(t.encode())))
        self.assertEqual(e.exception.kind, errors.CONTRACT)
        self.assertIn("country", e.exception.message())

    def test_dizin_indirme(self):
        for g in (b"BZh91AY" + b"x" * 1000, HTML, b"", b"PK\x03\x04" + b"0" * 5_000_001):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(findb.download), errors.CONTRACT, g[:10])
        self.govde = b"BZh" + b"0" * 5_000_001
        self.assertEqual(len(findb.download()), 5_000_004)

    def test_kucuk_borsalar(self):
        self.govde = {"data": [{"symbol": "ABC", "name": "Abc", "currency": "KWD", "type": "Common Stock"}, {"symbol": "XYZ", "name": None}, {"name": "kodsuz"}], "status": "ok"}
        self.assertEqual(twelve.stocks("XKUW"), [{"code": "ABC", "name": "Abc", "ccy": "KWD", "typ": "Common Stock"}, {"code": "XYZ", "name": "XYZ", "ccy": "", "typ": ""}])
        for g in ({"data": []}, {"code": 429, "message": "You have run out of API credits", "status": "error"}, {}):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(twelve.stocks, "XKUW"), errors.EMPTY)
        self.ortak(twelve.stocks, "XKUW")

    BAS = "Nasdaq Traded|Symbol|Security Name|Listing Exchange|Market Category|ETF|Round Lot Size|Test Issue|Financial Status|CQS Symbol|NASDAQ Symbol|NextShares"

    def abd(self, *satirlar, n=5000):
        ad = lambda i: "Z" + "".join(chr(65 + i // 26 ** k % 26) for k in range(3))
        self.govde = "\n".join([self.BAS, *satirlar, *(f"Y|{ad(i)}|Dolgu {i} Inc. - Common Stock|Q|Q|N|100|N|N|{ad(i)}|{ad(i)}|N" for i in range(n)), "File Creation Time: 1224202621:31|||||||||||"]).encode()
        return {x["code"]: x for x in nasdaq.symbols()}

    def test_abd_dizini(self):
        x = self.abd("Y|AAPL|Apple Inc. - Common Stock|Q|Q|N|100|N|N|AAPL|AAPL|N", "Y|BRK.B|Berkshire Hathaway Inc. New Class B Common Stock|N| |N|100|N||BRK.B|BRK.B|N", "Y|SPY|SPDR S&P 500 ETF Trust|P| |Y|100|N||SPY|SPY|N", "Y|TSM|Taiwan Semiconductor Manufacturing Company Ltd. American Depositary Shares|N| |N|100|N||TSM|TSM|N",
                     "Y|ZTST|Test Stock|Q|Q|N|100|Y|N|ZTST|ZTST|N", "Y|ABCW|Abc Corp - Warrants|Q|Q|N|100|N|N|ABCW|ABCW|N", "Y|BAC$K|Bank of America Preferred|N| |N|100|N||BACpK|BAC-K|N", "Y|YARIM|Yarım satır")
        self.assertEqual((x["AAPL"]["name"], x["AAPL"]["exch"], x["AAPL"]["etf"]), ("Apple Inc.", "NASDAQ", False))
        self.assertEqual((x["SPY"]["name"], x["SPY"]["exch"], x["SPY"]["etf"]), ("SPDR S&P 500 ETF Trust", "NYSE Arca", True))
        self.assertTrue(x["TSM"]["name"].endswith(" ADR") and "Depositary" not in x["TSM"]["name"])
        self.assertIn("Berkshire Hathaway", x["BRK.B"]["name"])
        self.assertFalse({"ZTST", "ABCW", "BAC$K", "YARIM"} & set(x))

    def test_abd_fon_adi_kesilmez(self):
        """Fonun adındaki Preferred ya da ADR pay türü değil, fonun izlediği şeydir; eksi kat da adın parçasıdır."""
        ad = {"JHPI": "John Hancock Preferred Income ETF", "AADR": "AdvisorShares Dorsey Wright ADR ETF", "SVIX": "-1x Short VIX Futures ETF", "FPE": "First Trust Preferred Securities and Income ETF", "AIQU": "MicroSectors 3x Long Artificial Intelligence (AI) ETNs"}
        ham = dict(ad, FPE=ad["FPE"] + " ETF", AIQU=ad["AIQU"].replace("3x", "3?"))
        x = self.abd(*(f"Y|{k}|{v}|P| |Y|100|N||{k}|{k}|N" for k, v in ham.items()))
        self.assertEqual({k: (x[k]["name"], x[k]["etf"]) for k in ad}, {k: (v, True) for k, v in ad.items()})

    def test_abd_hisse_olmayanlar(self):
        """Borsada yazılan şirket tahvilleri işaretlenir, endekse bağlı kâğıtlar (ETN) fonlarla sayılır; varant, hak ve birimler alınmaz, küçük harfle yazılsalar da."""
        x = self.abd("Y|ADAMG|Adamas Trust, Inc. - 9.125% Senior Notes Due 2030|Q|Q|N|100|N|N|ADAMG|ADAMG|N", "Y|EMP|Entergy Mississippi, LLC First Mortgage Bonds, 4.90% Series Due October 1, 2066|N| |N|100|N||EMP|EMP|N",
                     "Y|VXX|iPath Series B S&P 500 VIX Short-Term Futures ETN|Z| |N|100|N||VXX|VXX|N", "Y|PFBC|Preferred Bank - Common Stock|Q|Q|N|100|N|N|PFBC|PFBC|N", "Y|DFSCW|DEFSEC Technologies Inc. - warrant|Q|Q|N|100|N|N|DFSCW|DFSCW|N",
                     "Y|FIGXW|FIGX Capital Acquisition Corp. - one-half of one redeemable warrant.|Q|Q|N|100|N|N|FIGXW|FIGXW|N", "Y|METAM|Meta Platforms, Inc. - Depositary Shares, 6.25% Series A Mandatory Convertible Preferred Stock|Q|Q|N|100|N|N|METAM|METAM|N")
        self.assertEqual({k: (v["etf"], bool(v.get("debt"))) for k, v in x.items() if k in ("ADAMG", "EMP", "VXX", "PFBC", "METAM")},
                         {"ADAMG": (False, True), "EMP": (False, True), "VXX": (True, False), "PFBC": (False, False), "METAM": (False, False)})
        self.assertEqual((x["PFBC"]["name"], x["METAM"]["name"]), ("Preferred Bank", "Meta Platforms, Inc. imtiyazlı pay"))
        self.assertFalse({"DFSCW", "FIGXW"} & set(x))

    def test_abd_dizini_bozuksa(self):
        for n in (0, 4000):                                                 # yarım inen dosya: kalan binlerce hisse borsadan çıkmış sanılmasın
            with self.assertRaises(FetchError) as e:
                self.abd(n=n)
            self.assertEqual(e.exception.kind, errors.CONTRACT)
        for g in (HTML, b"", b"Symbol|Name\nA|B", b"{}"):
            http.breaker.reset()
            self.govde = g
            self.assertEqual(self.tur(nasdaq.symbols), errors.CONTRACT)


class HaberAkislari(Ag):
    """Haber akışlarının her biri kendi adıyla kapanır; koşulu programla okumayı yasaklayan yayın yoktur."""
    RSS = b'<?xml version="1.0"?><rss><channel><item><title>Deneme</title><link>https://ornek.test/1</link><pubDate>Thu, 24 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>'

    def test_yasaklayan_yayin_yok(self):
        """CNBC ve Dow Jones (WSJ, MarketWatch) koşullarında programla okumayı yasaklıyor."""
        self.assertFalse([k for k, (_, u, _) in news.FEEDS.items() if any(x in u for x in ("cnbc.com", "dowjones", "wsj.com", "marketwatch"))])
        self.assertFalse([h for h in http.HOSTS if h in ("www.cnbc.com", "feeds.content.dowjones.io")])

    def test_ayri_ayri_kapanir(self):
        self.govde = self.RSS
        dene = {"haber.bbc": lambda: news.feed("bbc"), "hinvesting": lambda: news.feed("inv"), "hft": lambda: news.feed("ft"), "hgoogle": lambda: news.search("Apple", "en")}
        for kapat in dene:
            with mock.patch.object(settings, "get", lambda k, v=kapat: v if k == "kapali" else None):
                for s, f in dene.items():
                    if s == kapat:
                        with self.assertRaises(errors.Off):
                            f()
                    else:
                        self.assertEqual([x["title"] for x in f()], ["Deneme"], (kapat, s))
                self.assertEqual(news.kapali(), [kaynak.hepsi()[kapat].ad])
                self.assertEqual({news.kaynak(k) for k in news.FEEDS} - {news.kaynak(k) for k in news.acik()}, {kapat} - {"hgoogle"})

    def test_tcmb_tarihi(self):
        """Merkez Bankası'nın akışı tarihi Türkçe ay adıyla yazar."""
        self.govde = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title type="text"><![CDATA[Faiz Oranlarına İlişkin Basın Duyurusu]]></title><link rel="alternate" href="https://ornek.test/2"></link>'
                      '<published>10 Ara 2026 14:00:00</published><updated>10 Ara 2026 14:00:01</updated></entry></feed>').encode()
        x, = news.feed("tcmb")
        self.assertEqual((x["title"], x["ts"], x["lang"]), ("Faiz Oranlarına İlişkin Basın Duyurusu", 1796900400.0, "tr"))
        self.assertEqual([news._when(f"1 {a} 2026 00:00:00") is not None for a in ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Aralık")], [True] * 12)


if __name__ == "__main__":
    unittest.main()

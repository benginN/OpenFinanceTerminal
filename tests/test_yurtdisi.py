"""Dünya hisseleri katmanı: toplu kotasyon, bir yıllık kapanışlar, hesaplar ve borsa fotoğrafı. Kaynaklar sahte, beklenen sayılar elle hesaplanmış.

Bozuk kaynak hep aynı biçimde kötülük yapar: yarım yanıt, boş yanıt, 429, peni ile sterlinin karışması, bölünme, atlanmış gün. Testler bunlarla kurulu.
"""
import bz2
import csv
import io
import itertools
import json
import math
import random
import unittest
from unittest import mock

from bt.core import cache, errors
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import borsa, inst, market, wfin, yurtdisi
from bt.sources import cnbc, findb
from tests.sahte import Dunya, an, gerek, gunler, hisse, kot, oku, seri, temiz

RATE = FetchError(errors.RATE)


def durum(r):
    """(CNBC tanıyor mu, Yahoo tanıyor mu)"""
    return mdb.tuples("SELECT cn,yh FROM wser WHERE inst=?", r["id"])[0]


def etkin(r):
    return mdb.val("SELECT active FROM inst WHERE id=?", r["id"])


def isaret(m):
    """Borsanın tam güncellendiği an; hiç tamamlanmadıysa None"""
    return mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + m)


class Kod(Dunya):
    def test_kaynak_kodlari(self):
        for m, kod, iki in (("US", "BRK.B", ("BRK.B", "BRK-B")), ("DE", "SAP.DE", ("SAP-DE", "SAP.DE")), ("JP", "7203.T", ("7203.T-JP", "7203.T")), ("HK", "0700.HK", ("700-HK", "0700.HK")), ("KR", "005930.KS", ("", "005930.KS")), ("EG", "COMI.CA", ("COMI-EG", "")), ("SE", "VOLV-B.ST", ("VOLV.B-SE", "VOLV-B.ST"))):
            self.assertEqual(yurtdisi.symbols(borsa.need(m), kod), iki, kod)

    def test_ikinci_yazim_kodu(self):
        """Zürih'te gövde .S ekiyle, ötekilerde Yahoo yazımı. CNBC'nin kapsamadığı ya da zaten o yazımla sorulan kodda ikinci yazım yoktur."""
        for m, kod, bekle in (("CH", "LOGN.SW", "LOGN.S"), ("CH", "UHR-B.SW", "UHR.B.S"), ("BR", "ABEV3.SA", "ABEV3.SA"), ("SE", "VOLV-B.ST", "VOLV-B.ST"), ("KR", "005930.KS", ""), ("CN", "600519.SS", ""), ("CA", "ABI.V", ""), ("US", "BRK.B", ""), ("IN", "500325.BO", "")):
            self.assertEqual(yurtdisi.alt(borsa.need(m), kod), bekle, kod)

    def test_tek_hissenin_kaynagi(self):
        a, b, c, d, e = hisse("DE", "SAP.DE"), hisse("DE", "AAA.DE"), hisse("KR", "005930.KS"), hisse("EG", "COMI.CA"), hisse("DE", "BBB.DE")
        seri(b, {}, cn=0, yh=1)
        seri(e, {}, cn=0, yh=0)
        self.assertEqual([yurtdisi.source(r) for r in (a, b, c, d, e)], ["SAP-DE", "yh:AAA.DE", "yh:005930.KS", "COMI-EG", "BBB-DE"])
        self.assertEqual(yurtdisi.source({"kind": "INT", "grp": "", "id": 0, "code": "X"}), "")

    def test_izlenenler_once(self):
        for ayar, bekle in (("JP, de;US", ["JP", "DE", "US"]), ("", []), ("XX TR gb", ["GB"])):
            with mock.patch.object(yurtdisi.settings, "get", lambda k: ayar):
                self.assertEqual(yurtdisi.followed(), bekle)
                ids = [b.id for b in yurtdisi.markets()]
                self.assertEqual((ids[:len(bekle)], len(ids), "TR" in ids), (bekle, 50, False))

    def test_satirlar(self):
        hisse("US", "AAPL"), hisse("US", "SPY", grp="ABD fonu"), hisse("DE", "SAP.DE"), hisse("DE", "OLD.DE")
        mdb.ex("UPDATE inst SET active=0 WHERE code='OLD.DE'")
        self.assertEqual([[r["code"] for r in yurtdisi.rows(m)] for m in ("US", "DE", "JP")], [["AAPL"], ["SAP.DE"], []])


class Toplu(Dunya):
    """refresh: bütün borsanın kotasyonu"""

    def test_once_cnbc_sonra_yahoo(self):
        a, b, c = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE"), hisse("DE", "CCC.DE")
        self.cn.koy("AAA-DE", 110, 100, vol=2000, mcap=5e9, pe=20.0, y_high=120, avg_vol=1500, o=101, h=111, l=99)
        self.yh.koy("BBB.DE", {20261222: 9.0, 20261223: 10.0}, prev=8.0)
        self.assertEqual(yurtdisi.refresh("DE"), 2)
        x, y = oku(a), oku(b)
        self.assertEqual((x["px"], x["prev"], x["o"], x["h"], x["l"], x["vol"], x["val"], x["src"], x["delay"], x["fetched"]), (110, 100, 101, 111, 99, 2000, 220000, "CNBC", 15, self.saat.t))
        self.assertEqual(x["extra"], {"ld": 20261224, "mcap": 5e9, "pe": 20.0, "y_high": 120, "avg_vol": 1500})
        self.assertEqual((y["px"], y["prev"], y["vol"], y["src"], y["delay"], y["extra"], y["ts"]), (10, 9, None, "Yahoo", 15, {"ld": 20261223}, an("2026-12-23 12:00")))
        self.assertIsNone(oku(c))
        self.assertEqual([durum(r) for r in (a, b, c)], [(1, None), (0, 1), (0, 0)])
        self.assertEqual(isaret("DE"), self.saat.t)
        self.assertEqual([r["code"] for r in yurtdisi.rows("DE")], ["AAA.DE", "BBB.DE"])           # iki kaynağın da tanımadığı borsadan çıkmıştır

    def test_cnbcnin_atladigi_seans(self):
        """CNBC 24 Aralık'ı tatil sanıp 23'ünde kalmış, Yahoo'da 24'ü var: fiyat Yahoo'dan gelir; piyasa değeri, F/K ve ortalama hacim fiyatla taşınır. Yahoo'da da o gün
        yoksa borsa kapalıydı: tek partiden fazlası sorulmaz. Küçük şirketlerin eskimiş günü borsanın geride kaldığı anlamına gelmez, Yahoo'ya hiç gidilmez."""
        for ad, cn, yh, bekle, soru in (("atlanmış", 20261223, {20261223: 9.0, 20261224: 11.0}, (11.0, 9.0, 20261224, "Yahoo"), 3), ("tatil", 20261223, {20261222: 9.5, 20261223: 10.0}, (10.0, 9.5, 20261223, "CNBC"), 1),
                                        ("küçükler", 20261224, {20261224: 10.0}, (10.0, 9.5, 20261224, "CNBC"), 0)):
            temiz()
            for x in (self.cn.q, self.cn.soru, self.yh.s, self.yh.soru):
                x.clear()
            rs = [hisse("DE", f"A{i:02d}.DE", sz=1 if ad == "küçükler" and i > 24 else 5) for i in range(30)]
            for i, r in enumerate(rs):
                self.cn.koy(f"A{i:02d}-DE", 10.0, 9.5, mcap=1e9, pe=20.0, avg_vol=700, ld=20261218 if ad == "küçükler" and i > 24 else cn)
                self.yh.koy(r["code"], yh)
            yurtdisi.refresh("DE")
            q = oku(rs[0])
            self.assertEqual((q["px"], q["prev"], q["extra"]["ld"], q["src"]), bekle, ad)
            self.assertEqual(({oku(r)["src"] for r in rs}, len(self.yh.soru)), ({bekle[3]}, soru), ad)
            k = q["px"] / 10
            self.assertEqual([round(q["extra"][f], 6) for f in ("mcap", "pe", "avg_vol")], [1e9 * k, 20 * k, 700], ad)

    def test_atlanan_seans_sorulamazsa(self):
        """CNBC geride, Yahoo da o an yanıt vermiyor: CNBC'nin fiyatları yazılmış kalır, tur hata vermez."""
        rs = [hisse("DE", f"A{i:02d}.DE", sz=5) for i in range(30)]
        for i, r in enumerate(rs):
            self.cn.koy(f"A{i:02d}-DE", 10.0, 9.5, ld=20261223)
        self.yh.hata["A00.DE"] = FetchError(errors.TRANSIENT)
        self.assertEqual(yurtdisi.refresh("DE"), 30)
        self.assertEqual({(oku(r)["px"], oku(r)["src"]) for r in rs}, {(10, "CNBC")})

    def test_bosluk_sayaci(self):
        """İlk boşluğun anı saklanır: 17 saat sonraki seans içi sorgu onu ileri atmaz, 24 saat sonraki kesinleştirir. Araya altı gün girdiyse saymaya baştan başlanır."""
        for gunler_, bekle in ((("2026-12-28 22:00", "2026-12-29 15:00", "2026-12-29 22:00"), (1, 1, 0)), (("2026-12-28 22:00", "2027-01-03 22:00", "2027-01-04 17:00"), (1, 1, 1))):
            a, b = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE")
            for r in (a, b):
                kot(r, 10.0)
                seri(r, {})
            self.cn.koy("AAA-DE", 80)
            for gun, k in zip(gunler_, bekle):
                self.saat.kur(gun)
                self.cn.q["AAA-DE"]["ld"] = 20261224
                yurtdisi.refresh("DE", full=False)
                self.assertEqual(durum(b)[0], k, gun)

    def test_kapanistan_hemen_sonraki_fiyat(self):
        """Kapanıştan 24 dakika sonra alınan fiyat kesin değildir (15 dakika gecikme, kapanış seansı), yeniden sorulur; 25 dakikadan sonraki sorulmaz."""
        r, b = hisse("DE", "AAA.DE"), borsa.need("DE")
        self.cn.koy("AAA-DE", 80)
        son = borsa.last_close(b).timestamp()
        for dakika, soru in ((24, 1), (30, 1), (60, 0)):
            self.saat.t = son + dakika * 60
            self.cn.soru.clear()
            yurtdisi.refresh("DE")
            self.assertEqual((len(self.cn.soru), oku(r)["px"]), (soru, 80), dakika)

    def test_ilerleme(self):
        """İlerleme çubuğu geri gitmez, sonu aşmaz; tahmin edilmeyen ek sorgular (ikinci yazım, Yahoo) da."""
        for i in range(120):
            hisse("DE", f"A{i:03d}.DE")
            if i % 2:
                self.cn.koy(f"A{i:03d}-DE", 110)
            else:
                self.yh.koy(f"A{i:03d}.DE", {20261223: 1.0, 20261224: 1.0})
        ctx = mock.Mock()
        yurtdisi.refresh("DE", ctx)
        a = [(x.args[0], x.args[1]) for x in ctx.step.call_args_list]
        self.assertEqual((a[:2], a[-1][0] / a[-1][1], a), ([(1, 2.4), (2, 2.4)], 1, sorted(a)))

    def test_ikinci_yazim(self):
        """CNBC bir kısmını başka yazımla tanır (Zürih LOGN.S, São Paulo ABEV3.SA): tanıdığı saklanır, ertesi gün doğrudan o sorulur, geçmişi de onunla iner."""
        a, b, c, e = hisse("CH", "NESN.SW"), hisse("CH", "LOGN.SW"), hisse("CH", "UHR-B.SW"), hisse("CH", "XXX.SW")
        p = hisse("BR", "ABEV3.SA")
        self.cn.koy("NESN-CH", 80, ccy="CHF"), self.cn.koy("LOGN.S", 70, ccy="CHF"), self.cn.koy("UHR.B.S", 60, ccy="CHF"), self.cn.koy("ABEV3.SA", 12, ccy="BRL")
        self.cn.koy("XXX.S", 9, ccy="USD")                                                          # aynı yazımla başka bir kâğıt
        self.yh.koy("XXX.SW", {20261223: 5.0, 20261224: 6.0})
        for gun in ("2026-12-24 22:00", "2026-12-28 22:00"):
            self.saat.kur(gun)
            self.assertEqual((yurtdisi.refresh("CH"), yurtdisi.refresh("BR")), (4, 1), gun)
            self.assertEqual([durum(r) for r in (a, b, c, e, p)], [(1, None), (2, None), (2, None), (0, 1), (2, None)], gun)
            self.assertEqual([(oku(r)["px"], oku(r)["src"]) for r in (a, b, c, e, p)], [(80, "CNBC"), (70, "CNBC"), (60, "CNBC"), (6, "Yahoo"), (12, "CNBC")])
            ilk, self.cn.soru = self.cn.kodlar(), []
        self.assertEqual(ilk, ["ABEV3.SA", "LOGN.S", "NESN-CH", "UHR.B.S"])
        self.assertEqual([yurtdisi.source(r) for r in (a, b, c, e, p)], ["NESN-CH", "LOGN.S", "UHR.B.S", "yh:XXX.SW", "ABEV3.SA"])
        self.assertEqual(yurtdisi.codes(e), ("", "XXX.SW"))

    def test_ikinci_yazim_da_tanimazsa(self):
        """İkinci yazımla yanlış kâğıt gelmez: parası tutmayan ya da aylardır işlem görmeyen yanıt kabul edilmez."""
        a, b = hisse("CH", "AAA.SW"), hisse("CH", "BBB.SW")
        self.cn.koy("AAA.S", 70, ccy="EUR"), self.cn.koy("BBB.S", 60, ccy="CHF", ld=20261108)
        yurtdisi.refresh("CH")
        self.assertEqual((self.cn.kodlar(), self.yh.kodlar()), (["AAA-CH", "AAA.S", "BBB-CH", "BBB.S"], ["AAA.SW", "BBB.SW"]))
        self.assertEqual([(durum(r), oku(r), etkin(r)) for r in (a, b)], [((0, 0), None, 0)] * 2)

    def test_ikinci_yazim_kalkarsa(self):
        """İkinci yazımla tanıdığı kodu da bir gün boyunca vermezse Yahoo'ya kalır."""
        r = hisse("CH", "LOGN.SW")
        hisse("CH", "NESN.SW")
        self.cn.koy("NESN-CH", 80, ccy="CHF"), self.cn.koy("LOGN.S", 70, ccy="CHF")
        self.yh.koy("LOGN.SW", {20261223: 5.0, 20261224: 6.0})
        yurtdisi.refresh("CH")
        del self.cn.q["LOGN.S"]
        for gun, bekle in (("2026-12-28 22:00", (2, 1)), ("2026-12-29 22:00", (0, 1))):
            self.saat.kur(gun)
            yurtdisi.refresh("CH")
            self.assertEqual((durum(r), oku(r)["src"]), (bekle, "Yahoo"), gun)

    def test_taniyan_kaynaga_sorulur(self):
        """Kodu tanımayan kaynağa her gün sorulmaz; bir ay sonra yeniden sorulur."""
        for k in "ABC":
            hisse("DE", k * 3 + ".DE")
        self.cn.koy("AAA-DE", 110)
        self.yh.koy("BBB.DE", {20261223: 10.0})
        yurtdisi.refresh("DE")
        for gun, cn, yh in (("2026-12-25 22:00", ["AAA-DE"], ["BBB.DE"]), ("2027-01-24 22:00", ["AAA-DE", "BBB-DE", "BBB.DE", "CCC-DE", "CCC.DE"], ["BBB.DE", "CCC.DE"])):
            mdb.ex("UPDATE inst SET active=1 WHERE code='CCC.DE'")                       # iki kaynakta da olmayanı dizin yine getirdi
            self.saat.kur(gun)
            for q in self.cn.q.values():
                q["ld"] = 20270122 if "2027" in gun else 20261225
            self.yh.koy("BBB.DE", {20270121: 10.0, 20270122: 10.0} if "2027" in gun else {20261223: 10.0, 20261224: 11.0})
            self.cn.soru.clear(), self.yh.soru.clear()
            yurtdisi.refresh("DE")
            self.assertEqual((self.cn.kodlar(), self.yh.kodlar()), (cn, yh), gun)

    def test_kucuk_abd_sirketi_haftada_bir_cnbc(self):
        """CNBC ABD kodlarını yavaş toplar: küçük şirketin fiyatı Yahoo'dan, oranları haftada bir CNBC'den; aradaki günlerde fiyatla ölçeklenir."""
        rs = [hisse("US", f"S{i}", sz=3 if i else None) for i in range(7)] + [hisse("US", "BIG", sz=4), hisse("US", "NEW", sz=2)]
        for r in rs:
            self.cn.koy(r["code"], 11, 10, ccy="USD", mcap=110.0)
            self.yh.koy(r["code"], {20261223: 10.0, 20261224: 12.0}, saat="21:00")
            if r["code"] != "NEW":
                kot(r, 10, ld=20261223, mcap=100.0, pe=5.0)
        yurtdisi.refresh("US")
        cn = self.cn.kodlar()
        self.assertEqual(len(cn), 3)                             # büyük olan, hiç kotasyonu olmayan ve yedi küçükten sırası gelen
        self.assertTrue({"BIG", "NEW"} < set(cn))
        s = next(r for r in rs[:7] if r["code"] not in cn)
        self.assertEqual((oku(s)["px"], oku(s)["src"], oku(s)["extra"]["mcap"], oku(s)["extra"]["pe"]), (12, "Yahoo", 120, 6))

    def test_kucuk_abd_sirketini_yahoo_tanimiyorsa(self):
        """Yahoo'nun bilmediği küçük şirket haftanın gününü beklemez, her gün CNBC'ye sorulur."""
        rs = [hisse("US", f"S{i}", sz=2) for i in range(7)]
        for r in rs:
            kot(r, 10, ld=20261223, mcap=100.0)
            seri(r, {}, cn=1, yh=0)
            self.cn.koy(r["code"], 11, 10, ccy="USD", mcap=110.0)
        self.assertEqual((yurtdisi.refresh("US"), len(self.cn.kodlar()), self.yh.soru), (7, 7, []))

    def test_baska_para_birimi(self):
        """Aynı kodla başka paradan gelen kotasyon başka bir kâğıttır."""
        a = hisse("DE", "AAA.DE")
        self.cn.koy("AAA-DE", 110, ccy="USD")
        self.yh.koy("AAA.DE", {20261223: 95.0, 20261224: 96.0})
        yurtdisi.refresh("DE")
        self.assertEqual((oku(a)["px"], oku(a)["src"], durum(a)), (96, "Yahoo", (0, 1)))
        b, c = hisse("GB", "CPG.L", ccy="USD"), hisse("GB", "BBB.L", ccy="USD")              # Londra'da dolarla yazılan hisse
        self.cn.koy("CPG-GB", 33.0, ccy="USD"), self.cn.koy("BBB-GB", 25.0, ccy="GBP")
        yurtdisi.refresh("GB")
        self.assertEqual((oku(b)["px"], oku(c)), (33, None))

    def test_kurusluk_kagit(self):
        """Bir kuruşun altındaki fiyat geçerlidir; sıfır değildir."""
        a, b, c = hisse("HK", "0001.HK"), hisse("KR", "000001.KS"), hisse("KR", "000002.KS")
        self.cn.koy("1-HK", 0.012, 0.011, ccy="HKD")
        self.yh.koy("000001.KS", {20261223: 0.5, 20261224: 0.4})
        self.yh.koy("000002.KS", {20261223: 0.5, 20261224: 0.0})
        yurtdisi.refresh("HK"), yurtdisi.refresh("KR")
        self.assertEqual((oku(a)["px"], oku(b)["px"], oku(c)), (0.012, 0.4, None))

    def test_aylardir_islem_gormeyen(self):
        """45 günden eski fiyat bugünün listesine girmez; günü hiç bilinmeyen de."""
        a, b, c = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE"), hisse("DE", "CCC.DE")
        self.cn.koy("AAA-DE", 110, ld=20261109)
        self.cn.koy("BBB-DE", 110, ld=20261108)
        self.cn.koy("CCC-DE", 110)
        self.cn.q["CCC-DE"]["ld"] = None
        self.yh.koy("BBB.DE", {20261106: 1.0, 20261108: 1.0})
        self.yh.koy("CCC.DE", {20261108: 1.0, 20261109: 1.0})
        self.assertEqual(yurtdisi.refresh("DE"), 2)
        self.assertEqual([oku(r) and oku(r)["src"] for r in (a, b, c)], ["CNBC", None, "Yahoo"])

    def test_akil_disi_fiyat(self):
        """Sıfır ya da eksi fiyat eldeki sağlam kotasyonu silmez."""
        a, b, c = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE"), hisse("DE", "CCC.DE")
        for r in (a, b, c):
            kot(r, 50, 49, ld=20261223)
        self.cn.koy("AAA-DE", 0.0, 49)
        self.cn.koy("BBB-DE", -3.0, 49)
        self.cn.koy("CCC-DE", 51.0, 50)
        yurtdisi.refresh("DE")
        self.assertEqual([oku(r)["px"] for r in (a, b, c)], [50, 50, 51])

    def test_saati_ilerideki_kaynak(self):
        a = hisse("DE", "AAA.DE")
        self.cn.koy("AAA-DE", 110, ts=self.saat.t + 7200)
        yurtdisi.refresh("DE")
        self.assertEqual(oku(a)["ts"], self.saat.t)

    def test_peni_ve_agora(self):
        a, b, c = hisse("GB", "AAA.L"), hisse("ZA", "NPN.JO"), hisse("KW", "NBK.KW")
        self.yh.koy("AAA.L", {20261223: 1200.0, 20261224: 1250.0})
        self.yh.koy("NPN.JO", {20261223: 90000.0, 20261224: 91000.0})
        self.yh.koy("NBK.KW", {20261223: 985.0, 20261224: 990.0})
        for m in ("GB", "ZA", "KW"):
            yurtdisi.refresh(m)
        self.assertEqual([(oku(r)["px"], oku(r)["prev"]) for r in (a, b, c)], [(12.5, 12), (910, 900), (0.99, 0.985)])

    def test_kaynagin_bir_partisi_hatali(self):
        """Bir partinin hatası öteki partilerin fiyatını götürmez; borsa tamamlandı sayılmaz, kimse “tanınmıyor” olmaz."""
        rs = [hisse("DE", f"A{i:03d}.DE") for i in range(420)]
        ek = [hisse("DE", f"Y{i:03d}.DE") for i in range(50)]                       # yalnız Yahoo'da
        for r in rs:
            self.cn.koy(r["code"].replace(".", "-"), 110)
        for r in ek:
            self.yh.koy(r["code"], {20261223: 50.0, 20261224: 51.0})
        self.cn.hata["A000-DE"], self.yh.hata["Y005.DE"] = FetchError(errors.TRANSIENT), FetchError(errors.CONTRACT)
        with self.assertRaises(FetchError):
            yurtdisi.refresh("DE")
        self.assertEqual((sum(1 for r in rs if oku(r)), sum(1 for r in ek if oku(r))), (370, 30))
        self.assertIsNone(isaret("DE"))
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM wser w JOIN inst i ON i.id=w.inst WHERE i.code LIKE 'A%' AND w.cn=0 OR w.yh=0"), 0)
        self.cn.soru.clear()
        self.yh.soru.clear()
        self.cn.hata, self.yh.hata = {}, {}
        yurtdisi.refresh("DE")
        self.assertEqual((sum(1 for r in rs if oku(r)), sum(1 for r in ek if oku(r))), (420, 50))
        self.assertEqual((sum(k.startswith("A") for k in self.cn.kodlar()), len(self.yh.kodlar())), (50, 20))        # yalnız eksikler

    def test_kaynak_coktuyse_israr_edilmez(self):
        """Art arda bozuk yanıt ya da istek sınırı: kalan partiler sorulmaz."""
        for i in range(1000):
            hisse("DE", f"A{i:03d}.DE")
        for k, en_cok in ((errors.CONTRACT, 7), (errors.RATE, 3), (errors.OPEN, 3)):                # üç parti aynı anda sorulur
            with mock.patch.object(cnbc, "quotes", side_effect=FetchError(k)) as q, self.assertRaises(FetchError) as e:
                yurtdisi.refresh("DE")
            self.assertEqual(e.exception.kind, k)
            self.assertLessEqual(q.call_count, en_cok, k)
        self.assertEqual(self.yh.soru, [])

    def test_bos_yanit_taninmiyor_degildir(self):
        """Kaynak bir an için boş liste dönerse, bildiği kodlar bir ay sorulmaz hâle gelmez."""
        a, b = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE")
        self.cn.koy("AAA-DE", 80), self.cn.koy("BBB-DE", 60)
        yurtdisi.refresh("DE")
        self.saat.kur("2026-12-28 22:00")
        self.cn.bos = {"AAA-DE"}
        yurtdisi.refresh("DE")
        self.assertEqual([durum(r)[0] for r in (a, b)], [1, 1])
        self.cn.bos = set()
        self.saat.kur("2026-12-29 22:00")
        self.cn.soru.clear()
        yurtdisi.refresh("DE")
        self.assertEqual(self.cn.kodlar(), ["AAA-DE", "BBB-DE"])

    def test_listeden_dusen_hisse(self):
        """Bildiği kodu bir gün boyunca vermeyen kaynak artık tanımıyordur; ertesi gün verirse her şey eskisi gibidir."""
        a, b, y = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE"), hisse("KR", "000001.KS")
        self.cn.koy("AAA-DE", 80), self.cn.koy("BBB-DE", 60)
        self.yh.koy("000001.KS", {20261223: 10.0, 20261224: 11.0})
        yurtdisi.refresh("DE"), yurtdisi.refresh("KR")
        eski, bos = self.cn.q.pop("BBB-DE"), self.yh.s.pop("000001.KS")
        adim = lambda gun: (self.saat.kur(gun), yurtdisi.refresh("DE"), yurtdisi.refresh("KR"), [durum(r) for r in (a, b, y)])[-1]
        self.assertEqual(adim("2026-12-28 22:00"), [(1, None), (1, 0), (None, 1)])
        self.cn.koy("BBB-DE", 61, ld=20261229)
        self.yh.s["000001.KS"] = bos
        self.assertEqual(adim("2026-12-29 22:00"), [(1, None), (1, 0), (None, 1)])
        del self.cn.q["BBB-DE"], self.yh.s["000001.KS"]
        self.assertEqual(adim("2026-12-30 22:00"), [(1, None), (1, 0), (None, 1)])                 # araya sağlam yanıt girdi: sayaç baştan
        self.assertEqual(adim("2026-12-31 22:00"), [(1, None), (0, 0), (None, 0)])
        self.assertEqual([etkin(r) for r in (a, b, y)], [1, 0, 0])
        self.cn.q["BBB-DE"] = eski
        self.cn.soru.clear()
        adim("2027-01-04 22:00")
        self.assertEqual(self.cn.kodlar(), ["AAA-DE"])                                              # bir ay sorulmaz

    def test_tek_kaynakli_borsa(self):
        """Kahire ve Manila'nın Yahoo'da karşılığı yok. CNBC'nin hiç tanımadığı kod düşer, dizin yine getirirse beklemeden sorulur;
        bir kez verdiği kod günlerce gelmese de düşmez, yoksa iki günlük kesinti borsayı boşaltırdı."""
        a, b = hisse("EG", "COMI.CA"), hisse("EG", "SWDY.CA")
        self.cn.koy("COMI-EG", 80, ccy="EGP")
        yurtdisi.refresh("EG")
        self.assertEqual([(durum(r), etkin(r)) for r in (a, b)], [((1, None), 1), ((0, None), 0)])
        mdb.ex("UPDATE inst SET active=1")
        self.cn.koy("SWDY-EG", 60, ccy="EGP", ld=20261227)
        del self.cn.q["COMI-EG"]
        for gun in ("2026-12-27 22:00", "2026-12-28 22:00", "2026-12-29 22:00", "2027-01-20 22:00"):
            self.saat.kur(gun)
            yurtdisi.refresh("EG")
            self.assertEqual([(durum(r), etkin(r)) for r in (a, b)], [((1, None), 1)] * 2, gun)
        self.assertEqual((oku(a)["px"], oku(b)["px"]), (80, 60))

    def test_sorulmamis_kaynak_tanimiyor_sayilmaz(self):
        """Tur Yahoo'da kesildi: CNBC'nin tanımadığı ama Yahoo'ya daha sorulmamış hisseyi seans içi yenileme düşürmez."""
        a, b = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE", sz=1)
        self.cn.koy("AAA-DE", 80)
        self.yh.koy("BBB.DE", {20261223: 5.0, 20261224: 6.0})
        self.yh.hata["BBB.DE"] = RATE
        with self.assertRaises(FetchError):
            yurtdisi.refresh("DE")
        self.assertEqual(durum(b), (0, None))
        yurtdisi.refresh("DE", None, [a], full=False)
        self.assertEqual(etkin(b), 1)
        self.yh.hata.clear()
        yurtdisi.refresh("DE")
        self.assertEqual((durum(b), oku(b)["px"]), ((0, 1), 6))

    def test_iki_kaynagin_boslugu_karismaz(self):
        """CNBC'nin dün tanımadığı hisseyi Yahoo bugün ilk kez vermedi: hisse düşmez."""
        r = hisse("DE", "AAA.DE")
        self.yh.koy("AAA.DE", {20261223: 5.0, 20261224: 6.0})
        yurtdisi.refresh("DE")
        self.yh.s.clear()
        for gun, bekle in (("2026-12-25 22:00", ((0, 1), 1)), ("2026-12-26 22:00", ((0, 0), 0))):
            self.saat.kur(gun)
            yurtdisi.refresh("DE", full=False)
            self.assertEqual((durum(r), etkin(r)), bekle, gun)

    def test_kaynak_borsanin_tamamini_vermiyor(self):
        """Bildiği yirmi kodun hiçbirini vermeyen kaynak aksıyordur: iş hata verir, yüzlerce hisse Yahoo'ya yüklenmez. Ertesi gün de öyleyse borsayı bırakmıştır."""
        c = hisse("CN", "600519.SS")
        yurtdisi.refresh("CN")
        self.assertEqual((self.cn.kodlar(), durum(c)), (["600519.SS"], (0, 0)))                    # bir kod bilmemek borsayı bilmemek değildir; ikinci yazımı olmayana boş kod sorulmaz
        self.yh.soru.clear()
        rs = [hisse("DE", f"A{i:02d}.DE") for i in range(20)]
        for r in rs:
            self.cn.koy(r["code"].replace(".", "-"), 110)
            self.yh.koy(r["code"], {20261228: 111.0, 20261229: 112.0})
        yurtdisi.refresh("DE")
        ilk = isaret("DE")
        self.cn.q.clear()
        for gun in ("2026-12-28 22:00", "2026-12-28 23:00"):
            self.saat.kur(gun)
            with self.assertRaises(FetchError) as c:
                yurtdisi.refresh("DE")
            self.assertEqual((c.exception.kind, self.yh.soru, isaret("DE")), (errors.EMPTY, [], ilk))
        self.saat.kur("2026-12-29 22:00")
        self.assertEqual((yurtdisi.refresh("DE"), {durum(r) for r in rs}), (20, {(0, 1)}))

    def test_ileri_gitmis_saat(self):
        """Bilgisayarın saati ilerideyken alınmış fiyat, saat düzelince “güncel” sayılıp o güne kadar beklenmez."""
        r = hisse("DE", "AAA.DE")
        self.cn.koy("AAA-DE", 80)
        self.saat.kur("2026-12-27 22:00")
        yurtdisi.refresh("DE")
        self.saat.kur("2026-12-24 22:00")
        self.cn.koy("AAA-DE", 81)
        yurtdisi.refresh("DE")
        self.assertEqual(oku(r)["px"], 81)

    @gerek("yahoo")
    def test_atilan_onceki_kapanis(self):
        """Yahoo'nun toplu servisi, üç kapanışı aynı doğru üzerinde olan hissenin ortadaki gününü atar: önceki kapanış iki gün öncesininki sanılmaz."""
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(5)]
        for r in rs:
            self.yh.koy(r["code"], {20261222: 100.0, 20261223: 104.0, 20261224: 102.0}, saat="00:00")
        self.yh.koy("000004.KS", {20261222: 100.0, 20261224: 102.0}, saat="00:00")
        yurtdisi.refresh("KR")
        self.assertEqual([(oku(r)["px"], oku(r)["prev"]) for r in rs[3:]], [(102, 104), (102, 101)])

    def test_yarida_kalan_kaldigi_yerden_surer(self):
        """Yahoo yarıda 429 verirse o ana kadar inenler ve hangi kaynağın kimi tanıdığı durur; sonraki tur yalnız kalanları sorar."""
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(50)]
        for r in rs:
            self.yh.koy(r["code"], {20261223: 10.0, 20261224: 11.0}, saat="06:30")
        self.yh.hata["000025.KS"] = RATE
        with self.assertRaises(FetchError):
            yurtdisi.refresh("KR")
        self.assertEqual((sum(1 for r in rs if oku(r)), isaret("KR")), (20, None))
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM wser WHERE yh=1"), 20)
        self.yh.hata.clear(), self.yh.soru.clear()
        self.saat.kur("2026-12-24 22:40")
        yurtdisi.refresh("KR")
        self.assertEqual((len(self.yh.kodlar()), sum(1 for r in rs if oku(r)), isaret("KR")), (30, 50, self.saat.t))
        self.saat.kur("2026-12-28 22:00")                       # yeni kapanış: hepsi yeniden
        self.yh.soru.clear()
        yurtdisi.refresh("KR")
        self.assertEqual(len(self.yh.kodlar()), 50)

    def test_seans_icinde(self):
        """Ara yenileme kapanış sayılmaz ve az çağrıyla sınırlıdır."""
        rs = [hisse("KR", f"{i:06d}.KS", sz=1 + i % 6) for i in range(1200)]
        for r in rs:
            self.yh.koy(r["code"], {20261223: 10.0, 20261224: 11.0}, saat="03:00")
        self.saat.kur("2026-12-24 03:05")
        yurtdisi.live("KR")
        self.assertLessEqual(len(self.yh.soru), 45)
        self.assertEqual({r["meta"]["sz"] for r in rs if oku(r)}, {3, 4, 5, 6})
        self.assertIsNone(isaret("KR"))

    def test_seans_icinde_kac_cagri(self):
        """CNBC'ye 50'şer (ABD'de 25'er), Yahoo'ya 20'şer kod sorulur; 45 çağrıyı aşan borsada önce en küçükler bırakılır."""
        def ekle(m, n, bilmez=0):
            inst.upsert([{"kind": "US" if m == "US" else "INT", "code": f"A{i:04d}" + ("" if m == "US" else ".DE"), "name": f"A{i}", "ccy": borsa.need(m).ccy, "grp": yurtdisi.US if m == "US" else m, "meta": {"sz": 1 + i % 6} if i % 6 else {}} for i in range(n)])
            for i, r in enumerate(yurtdisi.rows(m)):
                self.cn.koy(yurtdisi.symbols(borsa.need(m), r["code"])[0], 5.0, ccy=r["ccy"])
                if i < bilmez:
                    seri(r, {}, cn=0, yh=1)
                    self.yh.koy(r["code"], {20261224: 5.0})
            mdb.ex("UPDATE wser SET tried=?", self.saat.t)
            self.cn.soru.clear(), self.yh.soru.clear()
            yurtdisi.live(m)
            return len(self.cn.kodlar()), len(self.yh.kodlar())
        self.assertEqual(ekle("US", 1200)[0], 1000)                         # 48 çağrı olurdu; büyüklüğü bilinmeyenler çıkınca 40
        self.assertEqual(ekle("DE", 1200)[0], 1200)                         # 24 çağrı
        temiz()
        self.assertEqual(ekle("DE", 1200, bilmez=900), (250, 750))          # 6 + 45 = 51 çağrı olurdu; 5 + 37,5

    def test_bolunmus_is_ilerlemesi(self):
        """Program kapanırken iş hemen bırakılır; o ana kadar yazılanlar durur."""
        class Dur(Exception):
            pass
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(60)]
        for r in rs:
            self.yh.koy(r["code"], {20261224: 11.0})
        ctx = mock.Mock()
        ctx.step.side_effect = [None, Dur()]
        with self.assertRaises(Dur):
            yurtdisi.refresh("KR", ctx)
        self.assertEqual((len(self.yh.soru), sum(1 for r in rs if oku(r))), (2, 40))


class Tasima(unittest.TestCase):
    """carry, unit, tidy: yalnız fiyat gelen günde eldeki temel veriler"""
    E = json.dumps({"ld": 20261223, "mcap": 1000.0, "pe": 10.0, "fpe": 8.0, "psr": 2.0, "pb": 4.0, "ev": 1500.0, "dy": 5.0, "y_high": 105.0, "y_low": 60.0, "rev": 500.0, "avg_vol": 7.0, "eps": 10.0})

    def test_fiyatla_olceklenir(self):
        x = yurtdisi.carry((100.0, self.E), 110.0, 20261224)
        bekle = {"ld": 20261224, "mcap": 1100, "pe": 11, "fpe": 8.8, "psr": 2.2, "pb": 4.4, "ev": 1600, "dy": 5 / 1.1, "y_high": 110, "y_low": 60, "rev": 500, "eps": 10}
        self.assertEqual(set(x), set(bekle))                     # ortalama hacim eskir, taşınmaz
        for k, v in bekle.items():
            self.assertAlmostEqual(x[k], v, msg=k)
        self.assertEqual(yurtdisi.carry((100.0, self.E), 55.0, 20261224)["y_low"], 55)

    def test_ortalama_hacim_otuz_gun(self):
        """volumes()'ın yazdığı on günlük ortalama, günü belli olduğu için otuz gün taşınır; piyasa değeri bilinmese de. Bölünmede taşınmaz."""
        tam, yalin = json.dumps(dict(json.loads(self.E), av_d=20261124)), json.dumps({"ld": 20261223, "avg_vol": 7.0, "av_d": 20261124})
        for e in (tam, yalin):
            x, y = (yurtdisi.carry((100.0, e), 110.0, d) for d in (20261224, 20261225))
            self.assertEqual((x["avg_vol"], x["av_d"], x["ld"], "avg_vol" in y), (7, 20261124, 20261224, False))
            self.assertEqual(yurtdisi.carry((100.0, e), 40.0, 20261224), {"ld": 20261224})
        self.assertEqual(yurtdisi.carry((100.0, yalin), 110.0, 20261224), {"ld": 20261224, "avg_vol": 7, "av_d": 20261124})

    def test_tasinamayan(self):
        for was, px in ((None, 5.0), ((None, "{}"), 5.0), ((0.0, self.E), 5.0), ((100.0, None), 100.0), ((100.0, '{"pe":3}'), 100.0), ((100.0, self.E), 40.0), ((100.0, self.E), 250.0)):          # 1/2,5 ve 2,5 kat: bölünme olabilir
            self.assertEqual(yurtdisi.carry(was, px, 20261224), {"ld": 20261224}, (was and was[0], px))
        self.assertIn("mcap", yurtdisi.carry((100.0, self.E), 41.0, 20261224))

    def test_kuyruk(self):
        self.assertEqual([yurtdisi.tidy(x) for x in (345.6700134, 0.123456789, 1234567.89)], [345.67, 0.1234568, 1234568])


class Hacim(Dunya):
    """volumes: yalnız Yahoo'da bulunan şirketin hacmi, kapanıştan sonra hisse başına bir çağrıyla"""

    def mum(self, kod, gunler_, ccy="KRW"):
        """{gün: (kapanış, hacim)}"""
        t = lambda d: int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} 00:00"))                    # Seul açılışı
        self.yh.g[kod] = {"meta": {"ccy": ccy}, "bars": [{"t": t(d), "o": c - 1, "h": c + 2, "l": c - 3, "c": c, "v": v} for d, (c, v) in sorted(gunler_.items())]}

    def test_kime_sorulur(self):
        """CNBC'nin tanımadığı etkin orta ve büyük şirketler. Aynı gün ikinci çağrı hiçbir şey indirmez, ertesi kapanışta yeniden sorulur."""
        rs = {k: hisse("KR", k + ".KS", sz=sz) for k, sz in (("000001", 5), ("000002", 4), ("000003", 3), ("000004", 5), ("000005", 5), ("000006", 5))}
        for k, r in rs.items():
            kot(r, 100.0, 99.0, src="Yahoo", extra=None)
            seri(r, {}, cn=1 if k == "000004" else 0 if k == "000001" else None, yh=0 if k == "000006" else 1)
            self.mum(r["code"], {20261223: (99.0, 10.0), 20261224: (100.0, 30.0)})
        mdb.ex("UPDATE inst SET active=0 WHERE code='000005.KS'")
        self.assertEqual((yurtdisi.volumes("KR"), self.yh.kodlar(), set(self.yh.aralik)), (2, ["000001.KS", "000002.KS"], {"1mo"}))
        self.yh.soru.clear()
        self.assertEqual((yurtdisi.volumes("KR"), self.yh.soru), (0, []))
        r = rs["000001"]
        kot(r, 101.0, 100.0, ld=20261228, src="Yahoo", avg_vol=20.0, av_d=20261224)
        self.assertEqual((yurtdisi.volumes("KR", limit=1), self.yh.kodlar()), (1, ["000001.KS"]))

    def test_yazilan(self):
        """Ortalama, hacmi olan son on günün ortalamasıdır. Kaynak o günü daha vermediyse günün alanları boş kalır, eski günün hacmi bugünkü sayılmaz."""
        a, b = hisse("KR", "000001.KS"), hisse("KR", "000002.KS")
        for r in (a, b):
            kot(r, 100.0, 99.0, src="Yahoo")
            seri(r, {}, cn=None, yh=1)
        gun = gunler(20261224, 13)
        self.mum(a["code"], {d: (100.0, None if i == 5 else 1000.0 if i < 3 else float(i)) for i, d in enumerate(gun)})          # son on hacimli gün: 1000, 3, 4, 6, 7, … 12
        self.mum(b["code"], {d: (50.0, 8.0) for d in gun[:-1]})
        self.assertEqual(yurtdisi.volumes("KR"), 2)
        x, y = oku(a), oku(b)
        self.assertEqual((x["o"], x["h"], x["l"], x["vol"], x["val"], x["px"], x["prev"]), (99, 102, 97, 12, 1200, 100, 99))
        self.assertEqual((x["extra"]["avg_vol"], x["extra"]["av_d"], x["extra"]["ld"]), ((1000 + 3 + 4 + 6 + 7 + 8 + 9 + 10 + 11 + 12) / 10, 20261224, 20261224))
        self.assertEqual((y["o"], y["h"], y["l"], y["vol"], y["val"], y["extra"]["avg_vol"]), (None, None, None, None, None, 8))
        s = yurtdisi.snap("KR")[1]
        self.assertAlmostEqual(s["000001.KS"]["rvol"], 12 / 107)
        self.assertAlmostEqual(s["000001.KS"]["val20"], 10700)
        self.assertEqual((s["000001.KS"]["val"], s["000002.KS"].get("val"), s["000002.KS"].get("rvol")), (1200, None, None))

    def test_ertesi_gune_tasinir(self):
        """Ertesi gün seans içinde ortalama eldedir (o günün hacmi daha yokken); piyasa değeri hiç bilinmese de."""
        r = hisse("KR", "000001.KS")
        self.yh.koy("000001.KS", {20261223: 99.0, 20261224: 100.0}, saat="06:30")
        yurtdisi.refresh("KR")
        self.mum(r["code"], {20261224: (100.0, 30.0)})
        yurtdisi.volumes("KR")
        self.saat.kur("2026-12-28 03:00")
        self.yh.koy("000001.KS", {20261224: 100.0, 20261228: 104.0}, saat="02:40")
        yurtdisi.live("KR")
        x = oku(r)
        self.assertEqual((x["px"], x["vol"], x["extra"]), (104, None, {"ld": 20261228, "avg_vol": 30, "av_d": 20261224}))

    def test_bozuk_yanitlar(self):
        """Tanınmayan kod, başka para, hacimsiz yanıt atlanır; kaynak sınır koyunca o ana kadarki durur ve hata yukarı gider."""
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(5)]
        for r in rs:
            kot(r, 100.0, 99.0, src="Yahoo")
            seri(r, {}, cn=None, yh=1)
        self.mum(rs[1]["code"], {20261224: (100.0, 30.0)}, ccy="USD")
        self.mum(rs[2]["code"], {20261224: (100.0, None)})
        self.mum(rs[3]["code"], {20261224: (100.0, 30.0)})
        self.yh.hata[rs[4]["code"]] = RATE
        with self.assertRaises(FetchError):
            yurtdisi.volumes("KR")
        self.assertEqual([oku(r)["vol"] for r in rs], [None, None, None, 30, None])


class PaySayisi(Dunya):
    """sane, learn: kaynağın yanlış pay sayısı"""

    def q(self, cap, px=10.0, psr=2.0):
        return {"mcap": cap, "px": px, "psr": psr}

    def test_buyukluk_sinifi(self):
        """Dizindeki sınıf 4 (2–10 milyar dolar): 50 milyar bir üst sınıftır, kalır; 250 milyar iki üst sınıftır, yazılmaz. Sınıfı küçük şirkette 4 milyar doların altı kalır."""
        kot(inst.need("FX:USDJPY"), 100.0, 100.0)
        for m, sz, cap, bekle in (("US", 4, 50e9, 50e9), ("US", 4, 250e9, None), ("US", 5, 9e12, 9e12), ("US", 1, 3.9e9, 3.9e9), ("US", 1, 4.1e9, None), ("US", 3, 9.9e9, 9.9e9), ("US", 3, 10e9, None), ("US", None, 250e9, 250e9),
                                  ("JP", 4, 50e11, 50e11), ("JP", 4, 250e11, None), ("KR", 4, 250e15, 250e15)):          # won kuru yok: karar verilemez, değer kalır
            r = hisse(m, "X" if m == "US" else "X.T" if m == "JP" else "X.KS", sz=sz)
            q = yurtdisi.sane(r, self.q(cap))
            self.assertEqual((q["mcap"], q["psr"]), (bekle, 2.0 if bekle else None), (m, sz, cap))
        self.assertEqual(yurtdisi.sane(r, self.q(None)), self.q(None))

    def test_eski_kayit_okunurken(self):
        """Kuraldan önce yazılmış kayıt da listede imkânsız değerle görünmez; bir sonraki kotasyon beklenmez."""
        a, b = hisse("US", "AAA", sz=4), hisse("US", "BBB", sz=4)
        kot(a, 10.0, 9.0, mcap=296e9, psr=40.0, pe=11.0)
        kot(b, 10.0, 9.0, mcap=6e9, psr=2.0, pe=12.0)
        x = yurtdisi._read("US")[1]
        self.assertEqual([(x[k].get("mcap"), x[k].get("fs"), x[k]["fk"]) for k in ("AAA", "BBB")], [(None, None, 11.0), (6e9, 2.0, 12.0)])
        self.assertEqual(oku(a)["extra"]["mcap"], 296e9)                # kayda dokunulmaz

    def ogren(self, m="AU", kod="JHX.AX", n=430.0, shares=2150.0, ev=1.2e4, px=20.0, nd=None, pe=None, kar=0.0, **meta):
        r = hisse(m, kod, sz=5, **meta)
        kot(r, px, px, mcap=shares * px, shares=shares, ev=ev, psr=10.0, pe=pe, rev=1000.0, margin=kar / 10)
        yurtdisi.learn(r, n, nd)
        return r

    def test_bilancodan_ogrenir(self):
        """Kaynak 2150, bilanço 430 pay; firma değeri 12.000 bilançonun 8.600'ünü doğruluyor. Bundan sonra gelen kotasyon da düzeltilir."""
        r = self.ogren()
        self.assertEqual((oku(r)["extra"]["mcap"], oku(r)["extra"]["psr"]), (8600, 2))
        q = yurtdisi.sane(r, self.q(2150 * 21.0, 21.0, 10.5))
        self.assertAlmostEqual(q["mcap"], 430 * 21.0)
        self.assertAlmostEqual(q["psr"], 2.1)
        yurtdisi._true = None                                          # program yeniden açıldı
        self.assertAlmostEqual(yurtdisi.sane(r, self.q(2150 * 21.0, 21.0))["mcap"], 430 * 21.0)
        self.saat.kur("2026-12-25 22:00")
        kot(r, 20.0, 20.0, mcap=8600.0, shares=431.0, ev=1.2e4)      # kaynak düzelmiş
        yurtdisi.learn(r, 430.0)
        self.assertEqual(yurtdisi.sane(r, self.q(9999.0))["mcap"], 9999)

    def test_butun_pay_gruplari_ogrenir(self):
        """KLBN4'ün tablosu okununca KLBN3 de düzelir; sepete (KLBN11) dokunulmaz, kodu benzeyen başka şirkete de."""
        rs = [hisse("BR", k + ".SA", sz=4, ad=ad) for k, ad in (("KLBN3", "Klabin SA"), ("KLBN4", "Klabin S.A."), ("KLBN11", "Klabin SA"), ("KLBN5", "Baska SA"))]
        for r, px in zip(rs, (2.8, 2.8, 14.0, 2.8)):
            kot(r, px, px, mcap=1250 * px, shares=1250.0, ev=20000.0)
        yurtdisi.learn(rs[1], 6150.0)
        self.assertEqual([round(oku(r)["extra"]["mcap"]) for r in rs], [17220, 17220, 17500, 3500])
        self.assertEqual(sorted(yurtdisi._shares()), ["INT:KLBN3.SA", "INT:KLBN4.SA"])
        yurtdisi.learn(rs[2], 6150.0)                                  # sepetin kendi tablosu okununca da
        self.assertEqual(round(oku(rs[2])["extra"]["mcap"]), 17500)

    def test_ogrenme_esikleri(self):
        """İki kattan az fark (300 ve 430 pay; 700 ve 430) düzeltilmez, 900 düzeltilir. Firma değeri iki sayının ortasındaysa kaynağa dokunulmaz."""
        for i, (kw, cap) in enumerate(((dict(shares=300.0, ev=8600.0), 6000), (dict(shares=700.0, ev=8600.0), 14000), (dict(shares=900.0, ev=8600.0), 8600), (dict(shares=200.0, ev=8600.0), 8600), (dict(ev=1.75e4), 43000), (dict(ev=-5.0), 43000), (dict(m="US", kod="ABC"), 8600))):
            r = self.ogren(**dict({"kod": f"A{i}.AX"}, **kw))
            self.assertEqual(oku(r)["extra"]["mcap"], cap, kw)

    def test_net_borc_ve_kar_ayirir(self):
        """Bilanço 430, kaynak 2150 pay (fiyat 20: 8.600 ve 43.000). Firma değerinden net borç düşülünce hangisine yakınsa o; ikisine de uzaksa F/K × kâr bakılır."""
        for i, (kw, dogru) in enumerate(((dict(ev=3.0e4, nd=2.2e4), 1), (dict(ev=3.0e4), 0), (dict(ev=6.4e4, nd=2.2e4), 0), (dict(ev=6.4e4, nd=2.2e4, pe=10.0, kar=860.0), 0),            # kaynağı doğrulayan firma değeri kârdan önce gelir
                                         (dict(ev=9e5, nd=1e5, pe=10.0, kar=860.0), 1), (dict(ev=9e5, nd=1e5, pe=10.0, kar=4300.0), 0), (dict(ev=9e5, nd=1e5, pe=-10.0, kar=860.0), 0), (dict(ev=None, pe=10.0, kar=860.0), 1),
                                         (dict(ev=1.2e4, nd=2.0e4), 1))):                                                                                                      # net borç firma değerini aşıyor: firma değerinin kendisi
            r = self.ogren(kod=f"N{i}.AX", **kw)
            self.assertEqual(oku(r)["extra"]["mcap"], 8600 if dogru else 43000, kw)

    def test_kodu_benzemeyen_pay_grubu(self):
        """Lindt'in iki kâğıdının kodu farklıdır ama kaynak ikisine de aynı pay sayısını yazar: LISP'in tablosu LISN'i düzeltir; adı aynı, pay sayısı başka şirkete dokunulmaz."""
        rs = [hisse("CH", k + ".SW", sz=5, ad="Lindt & Spruengli AG") for k in ("LISP", "LISN", "LAX")]
        for r, px, n in zip(rs, (8.0, 80.0, 80.0), (1100.0, 1100.0, 1200.0)):
            kot(r, px, px, mcap=n * px, shares=n, ev=20000.0)
        yurtdisi.learn(rs[0], 230.0, 1000.0)
        self.assertEqual([oku(r)["extra"]["mcap"] for r in rs], [8800, 18400, 96000])

    def test_ogrenmez(self):
        """Yakın sayı, firma değerinin doğrulamadığı fark, firma değeri ya da pay sayısı bilinmeyen şirket, ABD'deki kopya: kaynağınki kalır."""
        for i, kw in enumerate((dict(shares=700.0), dict(ev=4.0e4), dict(ev=None), dict(n=None), dict(shares=None), dict(px=0.0), dict(m="US", kod="TSM", dup=1))):
            kw = dict(kw, kod=kw.get("kod", f"A{i}.AX"))
            if kw.get("shares", 1) is None:
                r = hisse("AU", kw["kod"], sz=5)
                kot(r, 20.0, 20.0, mcap=43000.0, ev=1.2e4)
                yurtdisi.learn(r, 430.0)
            else:
                r = self.ogren(**kw)
            self.assertEqual(yurtdisi.sane(r, self.q(43000.0))["mcap"], 43000, kw)
        yurtdisi.learn(hisse("AU", "YOK.AX"), 430.0)                   # kotasyonu hiç yok


class Birim(Dunya):
    def test_sterlinle_yazilan(self):
        """Londra'da birkaç kâğıt peniyle değil sterlinle yazılır; bilinen fiyattan anlaşılır."""
        b, r = borsa.need("GB"), hisse("GB", "AAA.L")
        self.assertEqual((yurtdisi.unit(r, b, 1250.0), yurtdisi.unit(r, borsa.need("DE"), 1250.0)), (100, 1))
        kot(r, 12.4)
        self.assertEqual([yurtdisi.unit(r, b, x) for x in (1250.0, 12.5, 61.0, 125.0)], [100, 1, 1, 100])          # sonuncusu 10'a 1 bölünmüş
        self.assertEqual(yurtdisi.unit(hisse("GB", "CPG.L", ccy="USD"), b, 30.0), 1)                              # dolarla yazılan kâğıt peniyle gelmez

    def test_ikinci_gun(self):
        """CNBC'nin bıraktığı kâğıdı Yahoo sürdürürken birim ikinci gün değişmez."""
        r = hisse("GB", "AAA.L")
        self.cn.koy("AAA-GB", 12.4, 12.3, ccy="GBP")
        yurtdisi.refresh("GB")
        del self.cn.q["AAA-GB"]
        self.cn.koy("ZZZ-GB", 1.0, ccy="GBP")
        hisse("GB", "ZZZ.L")
        for gun, d, px in (("2026-12-28 22:00", 20261228, 12.5), ("2026-12-29 22:00", 20261229, 12.6), ("2026-12-30 22:00", 20261230, 12.7)):
            self.saat.kur(gun)
            self.yh.koy("AAA.L", {20261224: 12.4, d: px})
            yurtdisi.refresh("GB")
            self.assertEqual((oku(r)["px"], oku(r)["src"]), (px, "Yahoo"), gun)


class Gecmis(Dunya):
    """backfill ve append: bir yıllık kapanışlar"""

    def test_yalniz_yahoonun_tanidigi(self):
        """CNBC'nin kapsadığı borsada CNBC'nin tanımadığı hisse de geçmişini alır (Şanghay'da binden çok hisse böyledir)."""
        rs = [hisse("DE", k + ".DE") for k in ("AAA", "BBB", "CCC", "DDD")]
        for r, cn, yh in zip(rs, (1, 0, 0, None), (None, 1, 0, None)):
            seri(r, {}, at=None, cn=cn, yh=yh)
            self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
        yurtdisi.backfill(only="DE")
        self.assertEqual([yurtdisi.closes(r["sym"]) for r in rs], [([20261222, 20261223], [9, 10])] * 2 + [([], [])] * 2)

    @gerek("yahoo")
    def test_atilan_gun_seride(self):
        rs = [hisse("DE", k + ".DE") for k in ("AAA", "BBB", "CCC", "DDD")]
        for r in rs:
            seri(r, {}, at=None, cn=0, yh=1)
            self.yh.koy(r["code"], {20261221: 10.0, 20261222: 9.0, 20261223: 10.0})
        self.yh.koy("DDD.DE", {20261221: 10.0, 20261223: 11.0})
        yurtdisi.backfill(only="DE")
        self.assertEqual([yurtdisi.closes(r["sym"]) for r in rs[2:]], [([20261221, 20261222, 20261223], [10, 9, 10]), ([20261221, 20261222, 20261223], [10, 10.5, 11])])

    def test_iki_yildan_bir_yil(self):
        """Kaynaktan iki yıl istenir, 400 takvim günü saklanır; aynı güne düşen ikinci değer (kapanış sonrası) geçerlidir."""
        r = hisse("GB", "AAA.L")
        seri(r, {}, at=None)
        self.yh.koy("AAA.L", {20241223: 500.0, 20251118: 700.0, 20251119: 800.0, 20261223: 1234.5678})
        self.yh.s["AAA.L"]["t"].append(int(an("2026-12-23 16:35")))
        self.yh.s["AAA.L"]["c"].append(1240.0)
        yurtdisi.backfill(only="GB")
        self.assertEqual((yurtdisi.closes("INT:AAA.L"), self.yh.aralik), (([20251119, 20261223], [8, 12.4]), ["2y"]))

    def test_yahoonun_olmadigi_borsa(self):
        r, y, z = hisse("EG", "COMI.CA"), hisse("EG", "YOK.CA"), hisse("EG", "SWDY.CA")
        seri(r, {}, at=None), seri(y, {}, at=None), seri(z, {}, at=None, cn=2)
        self.cn.mum["COMI-EG"] = [(20241223, 50), (20251119, 60), (20251120, 61), (20261222, 79), (20261223, 80)]          # Kahire'de gece yarısı geçti, gün 25'i
        self.cn.mum["SWDY.CA"] = [(20261222, 5), (20261223, 6)]
        yurtdisi.backfill(only="EG")
        self.assertEqual([yurtdisi.closes(x["sym"]) for x in (r, y, z)], [([20251120, 20261222, 20261223], [61, 79, 80]), ([], []), ([20261222, 20261223], [5, 6])])
        self.assertEqual((sorted(self.cn.soru), self.yh.soru), ([["COMI-EG", "3M"], ["SWDY.CA", "3M"], ["YOK-EG", "3M"]], []))
        self.cn.soru.clear()
        yurtdisi.backfill(only="EG")                              # kaynakta olmayan her gün yeniden sorulmaz
        self.assertEqual(self.cn.soru, [])
        t = hisse("EG", "ETEL.CA", sz=6)
        for tur in (errors.TRANSIENT, errors.BLOCKED):            # yanıt vermemek tanımamak değildir: işaretlenmez, sonraki turda yeniden sorulur
            seri(r, {}, at=None), seri(t, {}, at=None)
            self.cn.hata["ETEL-EG"] = FetchError(tur)
            if tur == errors.BLOCKED:
                with self.assertRaises(FetchError):
                    yurtdisi.backfill(only="EG")
            else:
                yurtdisi.backfill(only="EG")
            self.assertEqual([mdb.val("SELECT at IS NULL FROM wser WHERE inst=?", x["id"]) for x in (t, r)], [1, int(tur == errors.BLOCKED)], tur)

    def test_sira_ve_sinir(self):
        """Hiç inmemiş ve büyük olan önce; sınır aşılınca kalan söylenir ve iş kendini yeniden çağırır."""
        rs = [hisse("KR", f"{i:06d}.KS", sz=1 + i // 10) for i in range(60)]
        for i, r in enumerate(rs):
            seri(r, {}, at=None if i < 50 else self.saat.t - 80 * 86400, cn=None, yh=1)
            self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
        ctx = mock.Mock()
        self.assertEqual(yurtdisi.backfill(ctx, 1, "KR"), "20 hisse, 40 kaldı")
        self.assertEqual(self.yh.kodlar(), [f"{i:06d}.KS" for i in range(30, 50)])
        ctx.again.assert_called_once()
        self.assertEqual(yurtdisi.backfill(ctx, 9, "KR"), "40 hisse")
        ctx.again.assert_called_once()
        self.yh.soru.clear()
        self.assertEqual((yurtdisi.backfill(ctx, 9, "KR"), self.yh.soru), ("0 hisse", []))

    def test_borsalar_arasi_sinir(self):
        """Çağrı sınırı bütün borsaların toplamıdır. Yapacak işi olmayan borsa yeniden hesaplanmaz; 75 günden yeni seri yeniden inmez."""
        for m, ek, n in (("KR", ".KS", 41), ("SA", ".SR", 7), ("QA", ".QA", 3)):
            for i in range(n):
                r = hisse(m, f"{i:06d}{ek}")
                seri(r, {}, at=self.saat.t - 74 * 86400 if m == "QA" else self.saat.t - 76 * 86400 if m == "SA" else None, cn=None, yh=1)
                self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
        with mock.patch.object(yurtdisi, "compute") as c:
            self.assertEqual((yurtdisi.backfill(limit=3), len(self.yh.soru), [x.args[0] for x in c.call_args_list]), ("41 hisse, 7 kaldı", 3, ["KR"]))
            self.assertEqual((yurtdisi.backfill(limit=3), [x.args[0] for x in c.call_args_list]), ("7 hisse", ["KR", "SA"]))
            self.assertEqual((yurtdisi.backfill(limit=3), len(c.call_args_list)), ("0 hisse", 2))

    def test_eski_seri_silinmez(self):
        """Kaynak artık vermiyorsa eldeki geçmiş durur."""
        r = hisse("KR", "000001.KS")
        seri(r, {20261222: 9.0, 20261223: 10.0}, at=None, cn=None, yh=1)
        yurtdisi.backfill(only="KR")
        self.assertEqual(yurtdisi.closes(r["sym"])[0], [20261222, 20261223])

    def test_bozuk_parti_otekileri_durdurmaz(self):
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(60)]
        for r in rs:
            seri(r, {}, at=None, cn=None, yh=1)
            self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
        self.yh.hata["000005.KS"] = FetchError(errors.CONTRACT)
        self.assertEqual(yurtdisi.backfill(only="KR"), "40 hisse")
        self.assertEqual(sum(1 for r in rs if yurtdisi.closes(r["sym"])[0]), 40)
        self.yh.hata.clear()
        self.assertEqual(yurtdisi.backfill(only="KR"), "20 hisse")                # kalanlar sonraki turda

    def test_kaynak_hic_veremiyor(self):
        """Üst üste beş parti bozuksa iş hata verir: SRC ekranında görünür, yüzlerce boş çağrı yapılmaz. O ana kadar inen hesaplanır."""
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(200)]
        for i, r in enumerate(rs):
            seri(r, {}, at=None, cn=None, yh=1)
            self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
            if i >= 40:
                self.yh.hata[r["code"]] = FetchError(errors.TRANSIENT)
        with mock.patch.object(yurtdisi, "compute") as c, self.assertRaises(FetchError):
            yurtdisi.backfill(only="KR")
        self.assertEqual((len(self.yh.soru), [x.args for x in c.call_args_list]), (7, [("KR",)]))

    def test_kaynak_sinir_koyunca_durur(self):
        rs = [hisse("KR", f"{i:06d}.KS") for i in range(60)]
        for r in rs:
            seri(r, {}, at=None, cn=None, yh=1)
            self.yh.koy(r["code"], {20261222: 9.0, 20261223: 10.0})
        self.yh.hata["000025.KS"] = RATE
        with self.assertRaises(FetchError):
            yurtdisi.backfill(only="KR")
        self.assertEqual((len(self.yh.soru), sum(1 for r in rs if yurtdisi.closes(r["sym"])[0])), (2, 20))

    def ekle(self, by, px, prev, ld, at_gun=10):
        """Eldeki seriye son kotasyonu ekler → (yazılan, yeniden inecek), kapanışlar"""
        r = hisse("DE", "AAA.DE")
        seri(r, by, at=self.saat.t - at_gun * 86400)
        kot(r, px, prev, ld=ld)
        n = yurtdisi.append("DE")
        return n, dict(zip(*yurtdisi.closes(r["sym"])))

    def test_yeni_gun(self):
        self.assertEqual(self.ekle({20261222: 99.0, 20261223: 100.0}, 101.5, 100.0, 20261224), ((1, 0), {20261222: 99, 20261223: 100, 20261224: 101.5}))

    def test_eksik_kotasyon(self):
        s = {20261222: 99.0, 20261223: 100.0}
        self.assertEqual([self.ekle(s, px, 100.0, 20261224) for px in (None, 0.0)], [((0, 0), s)] * 2)
        mdb.ex("UPDATE quotes SET px=101, extra='{}'")
        self.assertEqual(yurtdisi.append("DE"), (0, 0))                 # günü bilinmeyen fiyat hiçbir güne yazılmaz

    def test_ayni_gun(self):
        """Seans içinde alınmış son fiyatın yerine kapanış geçer; gün iki kez yazılmaz. Eski günün kotasyonu seriye dokunmaz."""
        s = {20261222: 99.0, 20261223: 100.0}
        self.assertEqual(self.ekle(s, 101.5, 99.0, 20261223), ((1, 0), {20261222: 99, 20261223: 101.5}))
        self.assertEqual(self.ekle(s, 100.0, 99.0, 20261223), ((0, 0), s))
        self.assertEqual(self.ekle(s, 55.0, 54.0, 20261222), ((0, 0), s))

    def test_bolunme(self):
        """Önceki kapanış eldekiyle uyuşmuyor: seri yeniden inmek üzere işaretlenir, bölünmüş fiyat eski fiyatların arkasına eklenmez."""
        s = {20261222: 99.0, 20261223: 100.0}
        self.assertEqual(self.ekle(s, 50.5, 50.0, 20261224), ((0, 1), s))
        self.assertIsNone(mdb.val("SELECT at FROM wser"))

    def test_yeni_inmis_seride_bolunme(self):
        """Seri iki gün önce inmiş olsa da yarı fiyata düşen önceki kapanış kaynak farkı değildir."""
        s = {20261222: 99.0, 20261223: 100.0}
        self.assertEqual(self.ekle(s, 50.5, 50.0, 20261224, at_gun=2), ((0, 1), s))
        self.assertEqual(self.ekle(s, 1010.0, 1000.0, 20261224, at_gun=2), ((0, 1), s))                  # ters bölünme
        self.assertEqual(self.ekle(s, 151.0, 150.0, 20261224, at_gun=2), ((0, 1), s))                    # üç paya iki

    def test_kaynaklar_arasi_kucuk_fark(self):
        """Daha yeni inmiş seride yüzde birkaçlık fark kaynaklar arasındadır; yeniden inmesi bir şey değiştirmez."""
        for gun, bekle in ((2, (1, 0)), (3.9, (1, 0)), (4.1, (0, 1))):
            self.assertEqual(self.ekle({20261222: 99.0, 20261223: 100.0}, 103.0, 102.0, 20261224, at_gun=gun)[0], bekle, gun)
        self.assertEqual(self.ekle({20261222: 99.0, 20261223: 100.0}, 103.0, 100.9, 20261224), ((1, 0), {20261222: 99, 20261223: 100, 20261224: 103}))

    def test_atlanan_gun(self):
        """Bilgisayar iki gün kapalı kalmış: araya fiyatı bilinmeyen günler girdiyse seri yeniden iner, girmediyse eklenir."""
        s = {20261217: 99.0, 20261218: 100.0}
        self.assertEqual(self.ekle(s, 111.0, 110.0, 20261224)[0], (0, 1))
        self.assertEqual(self.ekle(s, 111.0, 100.5, 20261224)[0], (1, 0))

    def test_onceki_kapanis_bilinmiyor(self):
        """Kaynak kapanıştan sonra o alana günün kapanışını yazabiliyor; o zaman gün sayısına bakılır."""
        for prev in (None, 150.0):
            self.assertEqual(self.ekle({20261222: 99.0, 20261223: 100.0}, 150.0, prev, 20261224)[0], (1, 0), prev)
            self.assertEqual(self.ekle({20261215: 99.0, 20261216: 100.0}, 150.0, prev, 20261224)[0], (0, 1), prev)
            self.assertEqual([self.ekle({20261211: 99.0, d: 100.0}, 150.0, prev, 20261224)[0] for d in (20261219, 20261218)], [(1, 0), (0, 1)], prev)          # beş gün, altı gün

    def test_eski_gunler_duser(self):
        s = {20251118: 1.0, 20251119: 2.0, 20251120: 3.0, 20261223: 100.0}
        self.assertEqual(self.ekle(s, 101.0, 100.0, 20261224)[1], {20251119: 2, 20251120: 3, 20261223: 100, 20261224: 101})

    def test_bolunmeden_sonra_yeniden_iner(self):
        """İşaretlenen seri sonraki turda bölünmeye göre düzeltilmiş hâliyle bütünüyle değişir."""
        self.ekle({20261222: 99.0, 20261223: 100.0}, 50.5, 50.0, 20261224)
        self.yh.koy("AAA.DE", {20261222: 49.5, 20261223: 50.0, 20261224: 50.5})
        yurtdisi.backfill(only="DE")
        self.assertEqual(yurtdisi.closes("INT:AAA.DE"), ([20261222, 20261223, 20261224], [49.5, 50, 50.5]))

    def test_onceki_kapanis_seriden(self):
        r = hisse("DE", "AAA.DE")
        seri(r, {20261218: 98.0, 20261222: 99.0, 20261223: 100.0})
        self.assertEqual([yurtdisi.before(r["id"], d) for d in (20261224, 20261223, 20261228, 20261229, 20261221, 20261218, None)], [100, 99, 100, None, 98, None, None])          # beş günden uzun boşlukta önceki kapanış bilinmez
        self.assertIsNone(yurtdisi.before(0, 20261224))


# Dönem başlarındaki kapanışlar bilinsin diye basamaklı fiyat: (o güne kadar, fiyat)
BASAMAK = ((20251224, 50.0), (20251231, 80.0), (20260624, 100.0), (20260924, 125.0), (20261124, 160.0), (20261217, 200.0), (20261223, 240.0), (20261224, 250.0))
GETIRI = {"d1": 100 / 24, "w1": 25.0, "m1": 56.25, "m3": 100.0, "m6": 150.0, "ytd": 212.5, "y1": 400.0}


def basamak(d):
    return next(p for son, p in BASAMAK if d <= son)


class Hesap(Dunya):
    GUN = gunler(20261224, 280)

    def yaz(self, m, kodlar):
        """{kod: günün sırasını ve günü alıp fiyat veren işlev}"""
        out = {}
        for k, f in kodlar.items():
            out[k] = hisse(m, k)
            seri(out[k], {d: f(i, d) for i, d in enumerate(self.GUN) if f(i, d) is not None})
        return out

    def foto(self, r):
        d, x = mdb.tuples("SELECT d,data FROM wsnap WHERE inst=?", r["id"])[0]
        return d, json.loads(x)

    def test_getiriler(self):
        r = self.yaz("DE", {"AAA.DE": lambda i, d: basamak(d), "BBB.DE": lambda i, d: 10.0})
        self.assertEqual(yurtdisi.compute("DE"), 2)
        d, x = self.foto(r["AAA.DE"])
        self.assertEqual((d, x["c"]), (20261224, 250))
        for k, v in GETIRI.items():
            self.yakin(x[k], v, k)
        self.assertNotIn("val", x)                                 # hacim bilinmiyor; sıfır yazılmaz
        self.assertNotIn("rvol", x)
        self.assertNotIn("y3", x)
        self.yakin(x["hi52_px"], 250)
        self.yakin(x["hi52"], 0)
        self.yakin(x["sma20"], (250 / ((250 + 4 * 240 + 15 * 200) / 20) - 1) * 100)                 # 20 günün biri 250, dördü 240 (18–23 Aralık), on beşi 200

    def test_oynaklik(self):
        """Bir gün 100, bir gün 101: günlük log getiri ±ln 1,01, ortalaması sıfır. 60 getirinin örneklem sapması ln 1,01 × √(60/59), yıla √252 ile."""
        r = self.yaz("DE", {"AAA.DE": lambda i, d: 100.0 + i % 2, "BBB.DE": lambda i, d: 10.0})
        yurtdisi.compute("DE")
        x = self.foto(r["AAA.DE"])[1]
        self.assertAlmostEqual(x["vol60"], math.log(1.01) * math.sqrt(60 / 59) * math.sqrt(252) * 100, 3)
        self.assertAlmostEqual(x["vol250"], math.log(1.01) * math.sqrt(250 / 249) * math.sqrt(252) * 100, 3)
        self.assertEqual(self.foto(r["BBB.DE"])[1]["vol60"], 0)

    def test_beta_ana_endeksten(self):
        """Endeksin iki katı oynayan hissenin betası 2, endeksin kendisi gibi oynayanınki 1."""
        i = inst.iid("W:DAX")
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,3)", [(i, d, 100.0 + n % 2) for n, d in enumerate(self.GUN)])
        cift = [100.0]
        for n in range(1, len(self.GUN)):
            cift.append(cift[-1] * (1 + 2 * ((100 + n % 2) / (100 + (n - 1) % 2) - 1)))
        r = self.yaz("DE", {"AAA.DE": lambda n, d: cift[n], "BBB.DE": lambda n, d: 7.0 + 0.07 * (n % 2)})
        yurtdisi.compute("DE")
        self.assertAlmostEqual(self.foto(r["AAA.DE"])[1]["beta"], 2, 3)
        self.assertAlmostEqual(self.foto(r["BBB.DE"])[1]["beta"], 1, 3)
        self.assertAlmostEqual(self.foto(r["AAA.DE"])[1]["corr"], 1, 4)
        w = cache.read("wavg:DE")[0]
        self.assertEqual((w["own"], w["d"][-1], w["v"][-2:]), (False, 20261224, [100, 101]))

    def test_gecmisi_olmayan_endeks_yerine_ortalama(self):
        """Ortalama piyasa değeriyle ağırlıklıdır: değeri 900 olan %10 artıp toplamı 100 olan ötekiler yerinde sayınca toplam 1000/(900/1,1+100) büyür."""
        kod = {"AAA.DE": lambda i, d: 110.0 if d == 20261224 else 100.0}
        kod.update({f"B{k}.DE": lambda i, d: 5.0 for k in range(10)})
        r = self.yaz("DE", kod)
        for k, x in r.items():
            kot(x, 1, mcap=900.0 if k == "AAA.DE" else 10.0)
        yurtdisi.compute("DE")
        w = cache.read("wavg:DE")[0]
        self.assertTrue(w["own"])
        self.assertEqual(w["v"][0], 100)
        self.yakin(w["v"][-1], round(100 * 1000 / (900 / 1.1 + 100), 4))

    def test_ortalamada_bolunme(self):
        """Düzeltilmemiş bölünme (beşte birden az) ortalamayı düşürmez."""
        r = self.yaz("DE", dict({"AAA.DE": lambda i, d: 100.0 if d < 20261201 else 10.0}, **{f"B{k}.DE": lambda i, d: 5.0 for k in range(9)}))
        for x in r.values():
            kot(x, 1, mcap=100.0)
        ds, v = yurtdisi.average("DE")
        self.assertEqual((ds, set(round(x, 6) for x in v)), (self.GUN, {100}))
        mdb.ex("DELETE FROM wser WHERE inst=?", r["AAA.DE"]["id"])
        self.assertEqual(yurtdisi.average("DE"), ([], []))               # dokuz hisselik ortalama tek kâğıdın sürüklediği bir çizgidir

    def test_kisa_gecmis(self):
        r = self.yaz("DE", {"AAA.DE": lambda i, d: 5.0 if i >= 251 else None})
        self.assertEqual(yurtdisi.compute("DE"), 0)
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM wsnap"), 0)
        self.assertEqual(yurtdisi.compute("FR"), 0)                # hiç verisi olmayan borsa
        self.assertEqual(r["AAA.DE"]["grp"], "DE")

    def test_yeni_hisse_ve_duran_hisse(self):
        """Yeni hissenin olmayan dönemleri boştur. İşlem görmeyen hissenin son günü kendi son günüdür."""
        r = self.yaz("DE", {"AAA.DE": lambda i, d: 10.0, "NEW.DE": lambda i, d: 5.0 if d >= 20261130 else None, "DUR.DE": lambda i, d: 8.0 if d <= 20261218 else None})
        yurtdisi.compute("DE")
        x = self.foto(r["NEW.DE"])[1]
        self.assertEqual({k for k in GETIRI if k in x}, {"d1", "w1"})
        self.assertNotIn("sma20", x)                                # 19 gün
        self.assertNotIn("vol60", x)
        self.assertEqual(self.foto(r["DUR.DE"])[0], 20261218)

    def test_ortak_takvim(self):
        """Hisselerin beşte birinden azının fiyatı olan gün (kaynağın tatil günü yazdığı satır) takvime girmez; tatilde olmayan hissenin eksik günü boş kalır."""
        k = {f"A{i}.DE": lambda n, d: float(d % 100) for i in range(6)}
        k["AAA.DE"] = lambda n, d: None if d == 20261223 else 1.0
        r = self.yaz("DE", k)
        by = dict(zip(*yurtdisi.closes("INT:A0.DE")))
        seri(r["A0.DE"], {**by, 20261219: 99.0})
        G = yurtdisi.grid("DE")
        self.assertEqual(G.days, self.GUN)
        self.assertEqual(G.C[r["AAA.DE"]["id"]][-3:], [1, None, 1])
        self.assertEqual(G.C[r["A0.DE"]["id"]][-1], 24)
        self.assertEqual((G.idx(20261219), G.idx(20261224), G.idx(20200101)), (self.GUN.index(20261218), 279, -1))
        self.assertEqual((yurtdisi.grid("FR").days, yurtdisi.grid("FR").C), ([], {}))

    def test_nabiz(self):
        """Beş hisse, son iki gün: yükselen, düşen, yerinde sayan; 60 günün zirvesi ve dibi; ortalamaların üstü."""
        son = self.GUN[-1]
        self.yaz("DE", {"UP.DE": lambda i, d: 11.0 if d == son else 10.0, "UQ.DE": lambda i, d: 100.0 + i, "DN.DE": lambda i, d: 9.0 if d == son else 10.0, "EQ.DE": lambda i, d: 10.0, "YOK.DE": lambda i, d: 10.0 if d != son else None})
        b = yurtdisi.breadth("DE")
        self.assertEqual((b["n"], b["d"][-1]), (5, son))
        self.assertEqual([b[k][-1] for k in ("up", "dn", "eq", "hi", "lo")], [2, 1, 1, 2, 1])
        self.assertEqual([b[k][-2] for k in ("up", "dn", "eq", "hi", "lo")], [1, 0, 4, 1, 0])
        self.assertEqual((b["p50"][-1], b["p200"][-1], b["p200"][100]), (50.0, 50.0, None))                       # işlem gören dördün ikisi
        self.assertEqual((b["ad"][0], b["ad"][-2], b["ad"][-1], b["up"][0]), (0, 278, 279, 0))
        for k, v in b.items():
            if k != "n":
                self.assertEqual(len(v), 280, k)

    def test_nabiz_kaba_kuvvetle(self):
        """Rastgele yürüyen yedi hisse (biri sonradan gelen, biri ara veren): her günün sayımı tanımdan yeniden hesaplananla aynı."""
        rng = random.Random(7)
        seriler = {}
        for i in range(7):
            x, v = 100.0, []
            for n in range(len(self.GUN)):
                x = round(x * (1 + rng.choice((-0.02, -0.01, 0, 0.01, 0.021))), 2)
                v.append(None if i == 1 and n < 120 or i == 2 and n % 9 == 4 else x)
            seriler[f"A{i}.DE"] = v
        self.yaz("DE", {k: lambda n, d, v=v: v[n] for k, v in seriler.items()})
        b = yurtdisi.breadth("DE")
        dolu = {k: [next((float(x) for x in v[n::-1] if x is not None), None) for n in range(len(v))] for k, v in seriler.items()}
        ilk = {k: next(n for n, x in enumerate(v) if x is not None) for k, v in seriler.items()}
        ad, line = [0], [0]
        for n in range(1, len(self.GUN)):
            say = dict.fromkeys(("up", "dn", "eq", "hi", "lo", 50, 200, "n50", "n200"), 0)
            for k, v in seriler.items():
                f = dolu[k]
                if v[n] is None:
                    continue
                for w in (50, 200):
                    if n - ilk[k] >= w - 1:
                        say[f"n{w}"] += 1
                        say[w] += f[n] > sum(f[n - w + 1:n + 1]) / w + 1e-6
                if n == ilk[k]:
                    continue
                say["up" if f[n] > f[n - 1] else "dn" if f[n] < f[n - 1] else "eq"] += 1
                if n - ilk[k] >= 60:
                    say["hi"] += f[n] > f[n - 1] and f[n] == max(f[n - 59:n + 1])
                    say["lo"] += f[n] < f[n - 1] and f[n] == min(f[n - 59:n + 1])
            self.assertEqual([b[k][n] for k in ("up", "dn", "eq", "hi", "lo")], [say[k] for k in ("up", "dn", "eq", "hi", "lo")], self.GUN[n])
            for w in (50, 200):
                self.assertEqual(b[f"p{w}"][n], round(100 * say[w] / say[f"n{w}"], 1) if say[f"n{w}"] else None, (w, self.GUN[n]))
            ad.append(say["up"] - say["dn"])
            line.append(line[-1] + ad[-1])
        self.assertEqual(b["ad"], line)
        yavas = lambda w: [None] * (w - 1) + list(itertools.accumulate([sum(ad[1:w + 1]) / w] + ad[w + 1:], lambda e, x: e + 2 / (w + 1) * (x - e)))          # McClellan: 19 ve 39 günlük üstel ortalamanın farkı
        for n, (h, a) in enumerate(zip(yavas(19), yavas(39)), 1):
            self.assertEqual(b["mc"][n] is None, a is None)
            if a is not None:
                self.assertAlmostEqual(b["mc"][n], h - a, delta=0.0051)

    def test_nabizda_az_hisse(self):
        """Elliden çok hisseli borsada ortalaması hesaplanabilen yirmi hisse yoksa oran yazılmaz: üç hissenin %66'sı borsayı anlatmaz."""
        self.yaz("DE", {f"B{i:02d}.DE": lambda n, d, i=i: 1.0 + n if i < 19 or n >= 235 else None for i in range(50)})          # 31'i 45 günlük
        b = yurtdisi.breadth("DE")
        self.assertEqual((b["n"], b["p50"][-1], b["p200"][-1]), (50, None, None))
        self.yaz("DE", {"B19.DE": lambda n, d: 1.0 + n})
        self.assertEqual(yurtdisi.breadth("DE")["p50"][-1], 100)

    def test_ortalamada_buyukluk_sinifi(self):
        """Piyasa değeri bilinmeyen borsada ağırlık dizindeki büyüklük sınıfından: sınıf 5'in ağırlığı 100.000, sınıfı bilinmeyenin 10."""
        r = self.yaz("LV", {f"A{i}.RG": lambda n, d, i=i: 110.0 if i == 0 and d == 20261224 else 100.0 for i in range(10)})
        for i, x in enumerate(r.values()):
            kot(x, 100.0, **({"mcap": 1e12} if i == 5 else {}))                     # tek şirketin değeri bilinse de sınıfa dönülür
            mdb.ex("UPDATE inst SET meta=? WHERE id=?", json.dumps({"sz": 5} if i == 0 else {"sz": 4} if i < 9 else {}), x["id"])
        v = yurtdisi.average("LV")[1]
        self.yakin(v[-1], 100 * (100000 + 80000 + 10) / (100000 / 1.1 + 80000 + 10))
        self.assertEqual((v[0], round(v[-2], 9)), (100, 100))

    def test_endeksin_gecmisi_eksikse(self):
        """Endeksin günlerinin onda yedisinden azı eldeyse kıyas kendi ortalamamızla yapılır."""
        i = inst.iid("W:DAX")
        self.yaz("DE", {f"A{k}.DE": lambda n, d: 100.0 for k in range(10)})
        G, b = yurtdisi.grid("DE"), borsa.need("DE")
        for n, own in ((196, True), (197, False)):                   # 280 × 0,7 = 196
            mdb.ex("DELETE FROM bars WHERE inst=?", i)
            mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,3)", [(i, d, 50.0) for d in self.GUN[-n:]])
            v, o = yurtdisi.bench(b, G)
            self.assertEqual((o, len(v), v[-1], v[0]), (own, 280, 100 if own else 50, 100 if own else None), n)

    def test_nabizda_kucukler_sayilmaz(self):
        kod = {f"B{i:02d}.DE": lambda n, d: 1.0 + n for i in range(50)}
        self.yaz("DE", kod)
        for i in range(9):
            seri(hisse("DE", f"K{i}.DE", sz=2), {d: 1000.0 - n for n, d in enumerate(self.GUN)})
        b = yurtdisi.breadth("DE")
        self.assertEqual((b["n"], b["up"][-1], b["dn"][-1]), (50, 50, 0))


class Fotograf(Dunya):
    """_read ve snap: borsanın listelerinde görünen sayılar"""

    def yaz(self, kod, px, prev, ld=20261224, foto=None, gun=20261224, m="DE", rat=None, **kw):
        k = {a: kw.pop(a) for a in ("sz", "dup", "ad", "sektor", "ind", "ccy") if a in kw}
        r = hisse(m, kod, **k)
        kot(r, px, prev, ld=ld, **kw)
        if foto:
            mdb.ex("INSERT OR REPLACE INTO wsnap(inst,m,d,data) VALUES(?,?,?,?)", r["id"], m, gun, json.dumps(foto))
        if rat:
            mdb.ex("INSERT OR REPLACE INTO wfin(inst,ratios,at,err) VALUES(?,?,1,'')", r["id"], json.dumps(rat))
        return r

    def oku(self, kod, m="DE"):
        yurtdisi.touch(m)
        return yurtdisi.snap(m)[1][kod]

    def test_gunluk_degisim(self):
        self.yaz("AAA.DE", 110.0, 100.0, vol=10.0, mcap=5e9, pe=12.0, dy=3.0, avg_vol=4.0)
        x = self.oku("AAA.DE")
        self.assertAlmostEqual(x["pct"], 10)
        self.assertEqual((x["px"], x["val"], x["mcap"], x["mcap_s"], x["fk"], x["dy"], x["d"], x["rvol"], x["val20"], x["sz"]), (110, 1100, 5e9, 5e9, 12, 3, 20261224, 2.5, 440, 4))
        self.assertAlmostEqual(x["ey"], 100 / 12)

    def test_onceki_kapanis_seriden(self):
        """Kaynak kapanıştan sonra önceki kapanış alanına günün kapanışını yazar; değişim sıfır değildir."""
        for prev in (110.0, None):
            self.yaz("AAA.DE", 110.0, prev, foto={"c": 110.0, "d1": 10.0})                              # seri bugünü içeriyor
            self.yaz("BBB.DE", 110.0, prev, foto={"c": 100.0, "d1": 7.0}, gun=20261223)              # seri dünde kalmış
            self.assertAlmostEqual(self.oku("AAA.DE")["pct"], 10, msg=prev)
            self.assertAlmostEqual(self.oku("BBB.DE")["pct"], 10, msg=prev)
        self.yaz("CCC.DE", 110.0, None)
        self.assertIsNone(self.oku("CCC.DE")["pct"])                                                 # hiç bilinmiyor: boş, sıfır değil

    def test_donemler_gunun_tarihinden(self):
        """Gece hesabından sonraki seansta dönem başları da ilerler: listedeki getiri, hissenin kendi sayfasındaki ve o gece hesaplanacak getirinin aynısıdır."""
        g, z = gunler(20261228, 285), random.Random(5)
        yol = list(itertools.accumulate(range(len(g) - 1), lambda a, _: a * math.exp(z.gauss(0, 0.03)), initial=100.0))
        for son in (len(g) - 1, len(g) - 2):                                                          # araya tatil girmiş de olabilir
            aaa, yeni = hisse("DE", "AAA.DE"), hisse("DE", "YENI.DE")
            for r, bas in ((aaa, 0), (yeni, len(g) - 15)):
                seri(r, dict(list(zip(g, yol))[bas:son]))
                kot(r, yol[-1], None, ld=g[-1])
            yurtdisi.compute("DE")
            once = [self.oku(k) for k in ("AAA.DE", "YENI.DE")]
            for r, bas in ((aaa, 0), (yeni, len(g) - 15)):
                seri(r, dict(list(zip(g, yol))[bas:son] + [(g[-1], yol[-1])]))
            yurtdisi.compute("DE")
            for a, b in zip(once, [self.oku(k) for k in ("AAA.DE", "YENI.DE")]):
                for f in ("w1", "m1", "m3", "m6", "ytd", "y1"):
                    self.yakin(a.get(f), b.get(f), (f, son))
            self.assertEqual([[f for f in ("w1", "m1", "m3", "m6", "ytd", "y1") if x.get(f) is not None] for x in once], [["w1", "m1", "m3", "m6", "ytd", "y1"], ["w1"]])

    def test_islem_gormeyen(self):
        """Borsa yeni güne geçmişken eski günde kalan hissenin değişimi ve hacmi bugününmüş gibi gösterilmez."""
        for i in range(8):
            self.yaz(f"A{i}.DE", 11.0, 10.0, vol=5.0)
        self.yaz("ESK.DE", 11.0, 10.0, ld=20261223, vol=5.0)
        d, sn = yurtdisi.snap("DE")
        self.assertEqual((d, sn["ESK.DE"]["pct"], sn["ESK.DE"]["val"], sn["ESK.DE"]["px"], sn["ESK.DE"]["d"]), (20261224, None, None, 11, 20261223))
        self.assertAlmostEqual(sn["A0.DE"]["pct"], 10)

    def test_seans_icinde_gun_buyuklerden(self):
        """Seans içinde yalnız büyükler yenilenir: günü onlar belirler, küçüklerin dünkü değişimi listeye girmez."""
        for i in range(25):
            self.yaz(f"B{i}.DE", 11.0, 10.0, sz=5)
        for i in range(200):
            self.yaz(f"K{i}.DE", 11.0, 10.0, sz=2, ld=20261223)
        d, sn = yurtdisi.snap("DE")
        self.assertEqual((d, sum(1 for x in sn.values() if x["pct"] is not None)), (20261224, 25))
        mdb.ex("UPDATE inst SET active=0 WHERE code IN ('B0.DE','B1.DE','B2.DE','B3.DE','B4.DE','B5.DE')")            # on dokuz büyük borsayı temsil etmez: beşte biri yenilenene kadar gün dündür
        yurtdisi.touch("DE")
        self.assertEqual(yurtdisi.snap("DE")[0], 20261223)
        mdb.ex("UPDATE quotes SET extra='{\"ld\":20261224}' WHERE sym IN (SELECT sym FROM inst WHERE code LIKE 'K1%')")
        yurtdisi.touch("DE")
        self.assertEqual(yurtdisi.snap("DE")[0], 20261224)

    def test_getiriler_son_fiyatla(self):
        """Hesap dünkü kapanışla yapılmış, fiyat bugün %10 artmış: %20'lik aylık getiri %32 olur."""
        self.yaz("AAA.DE", 110.0, 100.0, foto={"c": 100.0, "m1": 20.0, "sma50": -10.0, "vol60": 30.0, "hi52_px": 105.0, "lo52_px": 80.0}, gun=20261223)
        x = self.oku("AAA.DE")
        self.assertAlmostEqual(x["m1"], 32)
        self.assertAlmostEqual(x["sma50"], -1)
        self.assertEqual((x["vol60"], x["hi52"]), (30, 0))                                            # yeni zirve
        self.assertAlmostEqual(x["lo52"], 37.5)
        self.assertEqual(x["rng52"], 100)

    def test_bolunme_gunu(self):
        """Bölünmüş fiyat düzeltilmemiş serinin üstüne binmez: %−90'lık “getiri” yerine boşluk. Fiyatın kendisi ve günlük değişim durur."""
        self.yaz("AAA.DE", 10.1, 10.0, foto={"c": 100.0, "d1": 1.0, "m1": 20.0, "y1": 50.0, "sma50": 3.0, "hi52_px": 105.0, "lo52_px": 80.0, "vol60": 25.0}, gun=20261223, y_high=10.5, y_low=8.0)
        x = self.oku("AAA.DE")
        self.assertEqual([x.get(k) for k in ("m1", "y1", "sma50")], [None] * 3)
        self.assertAlmostEqual(x["pct"], 1)
        self.assertAlmostEqual(x["hi52"], (10.1 / 10.5 - 1) * 100)
        self.assertEqual(x["vol60"], 25)
        self.yaz("BBB.DE", 10.1, 10.0, src="Yahoo", foto={"c": 100.0, "m1": 20.0, "hi52": -4.0, "hi52_px": 105.0, "lo52_px": 80.0, "hi_c": 104.0}, gun=20261223)          # aralığı bilen kaynak yok
        self.yaz("CCC.DE", 10.1, 10.1, src="Yahoo", foto={"c": 100.0, "m1": 20.0}, gun=20261223)                                                                           # önceki kapanış da bilinmiyor
        self.yaz("DDD.DE", 72.0, 71.0, foto={"c": 100.0, "m1": 0.0}, gun=20261223)                                                                                         # %29 düşüş bölünme değildir
        a, b, c = self.oku("BBB.DE"), self.oku("CCC.DE"), self.oku("DDD.DE")
        self.assertEqual([a.get(k) for k in ("c", "m1", "hi52", "lo52", "rng52", "hi_c")], [None] * 6)
        self.assertAlmostEqual(a["pct"], 1)
        self.assertIsNone(b.get("m1"))
        self.assertAlmostEqual(c["m1"], -28)

    def test_yarim_kotasyon(self):
        """Kaynağın bir alanı boş ya da eksi: ondan türeyen oran boş kalır, ötekiler durur, ekran düşmez."""
        self.yaz("AAA.DE", 100.0, 99.0, mcap=1000.0, ev=1200.0)                                                        # FAVÖK ve satış yok
        self.yaz("BBB.DE", 100.0, 99.0, mcap=1000.0, ev=1200.0, ebitda=-10.0, rev=0.0, y_high=120.0)                 # zarar, satışı sıfır, dibi bilinmiyor
        self.yaz("CCC.DE", 100.0, 99.0, mcap=1000.0, ev=-50.0, ebitda=10.0, rev=100.0)                               # nakdi borcundan ve değerinden çok
        self.yaz("DDD.DE", 100.0, 99.0, ebitda=10.0, y_high=100.0, y_low=100.0)
        a, b, c, e = (self.oku(k) for k in ("AAA.DE", "BBB.DE", "CCC.DE", "DDD.DE"))
        for x in (a, b, c, e):
            self.assertEqual((x.get("fd_favok"), x.get("fd_satis")), (None, None))
        self.assertEqual((a["ev"], c["ev"], c["ebitdam"], b.get("ebitdam"), e.get("ebitdam"), b.get("hi52"), e["hi52"], e["rng52"]), (1200, -50, 10, None, None, None, 0, None))
        mdb.ex("UPDATE quotes SET extra=NULL WHERE sym='INT:DDD.DE'")
        self.assertEqual(self.oku("DDD.DE")["px"], 100)

    def test_kaynagin_ve_tablonun_verisi(self):
        """Beta geçmişten hesaplanır, geçmişi yoksa kaynağınki; piyasa değeri kaynağın, yoksa pay sayısı × fiyat. Hesap fiyatı yazılmamış oranlar olduğu gibi kalır."""
        self.yaz("AAA.DE", 100.0, 99.0, beta=1.5, mcap=1000.0, foto={"c": 100.0, "beta": 0.7}, rat={"r_px": 50.0, "shares": 5.0, "mcap": 250.0, "pddd": 2.0})
        self.yaz("BBB.DE", 100.0, 99.0, beta=1.5, rat={"r_px": 50.0, "shares": 5.0, "mcap": 250.0, "pddd": 2.0})
        self.yaz("CCC.DE", 100.0, 99.0, foto={"c": 100.0}, rat={"pddd": 2.0, "fcfy": 4.0, "mcap": 250.0, "ev": -10.0, "fd_favok": 3.0})
        a, b, c = (self.oku(k) for k in ("AAA.DE", "BBB.DE", "CCC.DE"))
        self.assertEqual([(x.get("beta"), x["mcap"], x["pddd"]) for x in (a, b, c)], [(0.7, 1000, 4), (1.5, 500, 4), (None, 250, 2)])
        self.assertEqual((c["fcfy"], c["ev"], c["fd_favok"]), (4, -10, None))

    def test_baska_parayla_yazilan(self):
        """Londra'da dolarla yazılan hisse: fiyat ve oranlar kendi parasında, tutarlar sterline çevrilir; kuru yoksa tutar boş kalır, dolar sterlin diye toplanmaz."""
        kot(inst.need("FX:GBPUSD"), 1.25, 1.25)
        kw = dict(m="GB", vol=10.0, avg_vol=20.0, mcap=1000.0, ev=1500.0, pe=10.0)
        self.yaz("CPG.L", 50.0, 40.0, ccy="USD", ad="Compass Group", **kw)
        self.yaz("BBB.L", 50.0, 40.0, ad="Barclays", **kw)
        self.yaz("NOK.L", 50.0, 40.0, ccy="NOK", ad="Norveçli", **kw)
        a, b, c = (self.oku(k, "GB") for k in ("CPG.L", "BBB.L", "NOK.L"))
        self.assertEqual((a["px"], a["ccy"], a["name"], a["fk"], b.get("ccy"), b["name"], c["ccy"]), (50, "USD", "Compass Group (USD)", 10, None, "Barclays", "NOK"))
        self.assertAlmostEqual(a["pct"], 25)
        for k, v in {"mcap": 800, "mcap_s": 800, "ev": 1200, "val": 400, "val20": 800}.items():
            self.assertAlmostEqual(a[k], v, msg=k)
        self.assertEqual([(b[k], c.get(k)) for k in ("mcap", "ev", "val", "val20")], [(1000, None), (1500, None), (500, None), (1000, None)])

    def test_bozuk_hacim(self):
        """Büyük şirketin yarısı bir günde el değiştirmez; küçükte olabilir."""
        self.yaz("AAA.DE", 10.0, 9.0, vol=60.0, mcap=1000.0, sz=4)
        self.yaz("BBB.DE", 10.0, 9.0, vol=40.0, mcap=1000.0, sz=5)
        self.yaz("CCC.DE", 10.0, 9.0, vol=60.0, mcap=1000.0, sz=2)
        self.assertEqual([self.oku(k)["val"] for k in ("AAA.DE", "BBB.DE", "CCC.DE")], [None, 400, 600])

    def test_mali_oranlar_fiyatla_yurur(self):
        """Oranlar 100'den hesaplanmış, fiyat 110: fiyatla doğru ve ters orantılı bütün oranlar yürür, bilançodan gelenler durur.
        Firma değeri 1500 = piyasa değeri 1000 + net borç 500; yeni fiyatla 1600."""
        rat = {"r_px": 100.0, "r_d": 20260930, "shares": 10.0, "mcap": 1000.0, "nd": 500.0, "ev": 1500.0, "fk": 10.0, "pddd": 2.0, "fs": 1.0, "pfcf": 20.0, "fcfy": 5.0, "ey": 10.0, "fd_favok": 7.5, "fd_satis": 1.5, "roe": 15.0}
        self.yaz("005930.KS", 110.0, 100.0, m="KR", rat=rat)
        x = self.oku("005930.KS", "KR")
        for k, v in {"mcap": 1100, "fk": 11, "pddd": 2.2, "fs": 1.1, "pfcf": 22, "fcfy": 5 / 1.1, "ey": 10 / 1.1, "ev": 1600, "fd_favok": 8, "fd_satis": 1.6, "roe": 15}.items():
            self.assertAlmostEqual(x[k], v, 6, k)
        self.assertNotIn("r_px", x)

    ESKI = {"r_px": 100.0, "r_d": 20261201, "shares": 10.0, "mcap": 1000.0, "nd": 500.0, "ev": 1500.0, "fk": 10.0, "pddd": 2.0, "pfcf": 20.0, "fcfy": 5.0, "eps": 10.0, "bvps": 50.0, "fd_favok": 7.5, "roe": 15.0}

    def bol(self, kod, m, px, prev, seri, **kw):
        """Oranları 1 Aralık'ta 100'den hesaplanmış hisse; seri: o günden sonraki kapanışlar, sonuncusunun günüyle"""
        r = self.yaz(kod, px, prev, m=m, rat=self.ESKI, foto={"c": seri[-1][1], "m1": 1.0}, gun=seri[-1][0], **kw)
        d, c = yurtdisi._pack([x for x, _ in seri], [x for _, x in seri])
        mdb.ex("INSERT OR REPLACE INTO wser(inst,m,d,c,at) VALUES(?,?,?,?,1)", r["id"], m, d, c)
        x = self.oku(kod, m)
        y = wfin.own(r)
        self.assertEqual({k: y.get(k) for k in (*self.ESKI, "px") if k in x}, {k: v for k, v in x.items() if k in self.ESKI or k == "px"})         # hissenin kendi sayfası listeyle aynı
        return x

    def test_hesaptan_sonra_bolunen(self):
        """Oranlar bölünmeden önce hesaplanmış: 10'a bölünen hissenin PD/DD'si onda bire inmez, pay başına kârı onda bire iner. Seri o günü artık 10 diye veriyor."""
        x = self.bol("005930.KS", "KR", 11.0, 10.5, [(20261130, 9.9), (20261201, 10.0), (20261223, 10.5), (20261224, 11.0)])
        for k, v in {"pddd": 2.2, "fk": 11, "pfcf": 22, "fcfy": 5 / 1.1, "mcap": 1100, "ev": 1600, "fd_favok": 8, "eps": 1, "bvps": 5, "roe": 15}.items():
            self.assertAlmostEqual(x[k], v, 4, k)
        x = self.bol("000660.KS", "KR", 1050.0, 1000.0, [(20261201, 1000.0), (20261224, 1050.0)])            # on pay bir pay oldu
        for k, v in {"pddd": 2.1, "mcap": 1050, "eps": 100}.items():
            self.assertAlmostEqual(x[k], v, 4, k)
        x = self.bol("035720.KS", "KR", 68.0, 67.0, [(20261201, 200 / 3), (20261224, 68.0)])                 # iki pay üç oldu
        for k, v in {"pddd": 2.04, "mcap": 1020, "eps": 20 / 3}.items():
            self.assertAlmostEqual(x[k], v, 4, k)

    def test_gercekten_dusen_fiyat_bolunme_degil(self):
        """Fiyat üç haftada yarıya inmiş, seri o günü yine 100 diye veriyor: oranlar fiyatla iner. Seride hesabın günü yoksa bölünme aranmaz."""
        for kod, ilk in (("005930.KS", (20261201, 98.0)), ("000660.KS", (20261130, 20.0)), ("035720.KS", (20261202, 20.0))):
            x = self.bol(kod, "KR", 50.0, 51.0, [ilk, (20261223, 51.0), (20261224, 50.0)])
            for k, v in {"pddd": 1, "fk": 5, "fcfy": 10, "mcap": 500, "ev": 1000, "eps": 10}.items():
                self.assertAlmostEqual(x[k], v, 4, k)

    def test_seri_yenilenmeden_oran_yok(self):
        """Bölünmenin ertesi: fiyat 10, seri hâlâ 100'lerde. Oranın kaça bölündüğü bilinmiyor; fiyata bağlı oranlar boş kalır, ötekiler ve kaynağın kendi değerleri durur."""
        x = self.bol("005930.KS", "KR", 10.0, 10.1, [(20261201, 100.0), (20261223, 101.0)])
        self.assertEqual({k: x.get(k) for k in ("pddd", "fk", "pfcf", "fcfy", "mcap", "ev", "eps", "fd_favok", "roe", "nd")}, dict(dict.fromkeys(("pddd", "fk", "pfcf", "fcfy", "mcap", "ev", "eps", "fd_favok")), roe=15, nd=500))
        x = self.bol("AAA.DE", "DE", 50.0, 50.5, [(20261201, 100.0), (20261223, 101.0)], mcap=1010.0, pe=9.0)
        self.assertEqual({k: x.get(k) for k in ("pddd", "fk", "mcap", "pfcf")}, {"pddd": None, "fk": 9, "mcap": 1010, "pfcf": None})

    def test_sayfasi_listeyle_ayni(self):
        """Listede bilerek boş bırakılan oran hissenin kendi sayfasında tablodan doldurulmaz: zarardaki şirketin eski F/K'sı, sepetin kaynaktaki çarpanları."""
        r = self.yaz("AAA.DE", 100.0, 99.0, mcap=1000.0, pe=-5.0, rat={"r_px": 100.0, "fk": 9.0, "pddd": 2.0})
        self.assertIsNone(self.oku("AAA.DE").get("fk"))
        self.assertEqual({k: wfin.own(r).get(k) for k in ("fk", "ey", "pddd")}, {"fk": None, "ey": -20, "pddd": 2})
        u = self.yaz("KLBN11.SA", 14.0, 13.9, m="BR", ad="Klabin", mcap=84000.0, vol=900.0, pe=248.0, psr=7.0, dy=2.4)
        self.yaz("KLBN4.SA", 2.8, 2.8, m="BR", ad="Klabin", mcap=16800.0, vol=50.0, pe=49.0, psr=3.0, dy=12.0)
        x, y = self.oku("KLBN11.SA", "BR"), wfin.own(u)
        self.assertEqual([y.get(k) for k in ("fk", "fs", "dy", "mcap")], [x.get(k) for k in ("fk", "fs", "dy", "mcap")])

    def test_yeni_inen_tablo_sayfada(self):
        """Liste iki dakikaya kadar bellektedir; hissenin sayfasında tablo indiği anda görünür. Fiyatı listeye girmemiş hissede de."""
        r = self.yaz("005930.KS", 110.0, 109.0, m="KR")
        self.assertNotIn("pddd", self.oku("005930.KS", "KR"))
        mdb.ex("INSERT OR REPLACE INTO wfin(inst,ratios,at,err) VALUES(?,?,1,'')", r["id"], json.dumps(self.ESKI))
        x = wfin.own(r)
        self.assertEqual([round(x[k], 6) for k in ("pddd", "mcap", "ev", "roe")], [2.2, 1100, 1600, 15])
        mdb.ex("DELETE FROM quotes WHERE sym=?", r["sym"])
        self.assertEqual((wfin.own(r).get("roe"), wfin.own(r).get("px")), (15, 110.0))
        for pe, fk in ((12.0, 12), (-5.0, None), (0.0, None)):                                              # borsadan çıkmış: listede yok, kotasyonu duruyor
            s = self.yaz("000660.KS", 50.0, 49.0, m="KR", pe=pe, mcap=700.0)
            mdb.ex("UPDATE inst SET active=0 WHERE id=?", s["id"])
            yurtdisi.touch("KR")
            self.assertEqual([wfin.own(s).get(k) for k in ("fk", "mcap", "px")], [fk, 700, 50])

    def test_kaynagin_orani_tablodakini_ezer(self):
        """CNBC'nin güncel değeri varsa o gösterilir; zarar eden şirkette F/K boştur, sıfır değil."""
        self.yaz("AAA.DE", 100.0, 99.0, mcap=1000.0, pe=-5.0, ev=1200.0, ebitda=100.0, rev=400.0, rat={"r_px": 100.0, "fk": 9.0, "ev": 1.0, "roe": 15.0})
        x = self.oku("AAA.DE")
        self.assertEqual((x["ev"], x["fd_favok"], x["fd_satis"], x["ebitdam"], x["roe"], x["ey"]), (1200, 12, 3, 25, 15, -20))
        self.assertIsNone(x.get("fk"))

    def degerler(self, m, *kodlar):
        return [self.oku(k, m).get("mcap_s") for k in kodlar]

    def test_iki_pay_grubu(self):
        """Kaynak şirketin toplam değerini iki paya da yazar; toplamda çok işlem gören sayılır, öteki satırda asıl pay yazar. ABD'deki yabancı kopya hiç sayılmaz."""
        self.yaz("GOOGL", 100.0, 99.0, m="US", ad="Alphabet Inc. (A)", mcap=2000.0, avg_vol=50.0)
        self.yaz("GOOG", 101.0, 99.0, m="US", ad="Alphabet Inc. (C)", mcap=2010.0, avg_vol=20.0)
        self.yaz("TSM", 100.0, 99.0, m="US", ad="Taiwan Semiconductor ADR", mcap=900.0, dup=1)
        self.yaz("KOT", 5.0, 5.0, m="US", ad="Alphabet Inc.", mcap=3.0)                           # adı aynı, değeri çok farklı: başka şirket
        self.yaz("LEN", 100.0, 99.0, m="US", ad="Lennar Corp. (A)", mcap=1000.0, vol=0.9)          # ortalama hacmi bilinmeyende o günün hacmi
        self.yaz("LEN.B", 100.0, 99.0, m="US", ad="Lennar Corp. (B)", mcap=1349.0, vol=0.2)
        self.yaz("ABC", 100.0, 99.0, m="US", ad="Abc Corp.", mcap=1000.0, vol=0.9)
        self.yaz("ABCD", 100.0, 99.0, m="US", ad="ABC Corporation", mcap=1351.0, vol=0.2)          # %35'ten çok ayrı: başka şirket
        self.yaz("XYZ", 100.0, 99.0, m="US", ad="Xyz Corp.", mcap=1000.0, vol=0.9)
        self.yaz("XY", 100.0, 99.0, m="US", ad="XYZ Corporation", mcap=1349.0, vol=0.2)
        self.assertEqual(self.degerler("US", "GOOGL", "GOOG", "TSM", "KOT", "LEN", "LEN.B", "ABC", "ABCD", "XYZ", "XY"), [2000, None, None, 3, 1000, None, 1000, 1351, 1000, None])
        self.assertEqual([self.oku(k, "US").get("pay") for k in ("GOOGL", "GOOG", "LEN.B", "ABCD", "XY")], [None, "GOOGL", "LEN", None, "XYZ"])
        self.assertEqual(self.oku("LEN.B", "US")["mcap"], 1349)                                    # yakın değer kendi fiyatıyla kalır
        self.assertFalse([k for k in self.oku("GOOGL", "US") if k.startswith("_")])

    def test_ayni_addaki_sirketler(self):
        """Kaynak ikisine de değer yazdıysa pay sayısı ve firma değeri ayırır: SoftBank'in iki şirketi, Heineken ile holdingi; değerleri yakın olsa da ayrı sayılırlar."""
        self.yaz("9984.T", 100.0, 99.0, m="JP", ad="SoftBank Group Corp.", mcap=1000.0, shares=10.0, ev=1500.0)
        self.yaz("9434.T", 50.0, 49.0, m="JP", ad="SoftBank Corp.", mcap=900.0, shares=18.0, ev=1300.0)
        self.assertEqual(self.degerler("JP", "9984.T", "9434.T"), [1000, 900])
        self.yaz("AAA.DE", 100.0, 99.0, ad="Örnek AG", mcap=1000.0, shares=10.0, ev=1500.0, avg_vol=5.0)
        self.yaz("BBB.DE", 250.0, 99.0, ad="Örnek AG", mcap=2500.0, shares=10.0, ev=1500.0, avg_vol=1.0)            # kodları ayrı, pay sayısı aynı
        self.yaz("CCC.DE", 30.0, 99.0, ad="Örnek AG", mcap=990.0, shares=33.0, ev=1503.0, avg_vol=1.0)              # firma değeri aynı
        self.yaz("DDD.DE", 25.0, 99.0, ad="Örnek AG", rat={"r_px": 25.0, "shares": 10.0, "fk": 3.0, "ev": 1500.0})   # kaynakta yok, değeri bilançodan: aynı şirketin başka kâğıdı
        self.assertEqual(self.degerler("DE", "AAA.DE", "BBB.DE", "CCC.DE", "DDD.DE"), [1000, None, None, None])
        self.assertEqual([self.oku(k)["mcap"] for k in ("BBB.DE", "CCC.DE", "DDD.DE")], [1000, 990, 1000])

    def test_imtiyazli_pay_asil_sayilmaz(self):
        """Kaynağın değer yazmadığı imtiyazlı pay (METAM), çok işlem görse de şirketin değerini vermez; çarpanları şirketinki, temettü verimi kendisininki."""
        self.yaz("META", 700.0, 690.0, m="US", ad="Meta Platforms", mcap=1900.0, shares=2.6, ev=1910.0, pe=29.0, dy=0.3, avg_vol=1.0)
        self.yaz("METAM", 57.0, 56.0, m="US", ad="Meta Platforms", avg_vol=900.0, dy=6.5, rat={"r_px": 57.0, "shares": 2.6, "fk": 2.4, "ev": 158.0})
        x = self.oku("METAM", "US")
        self.assertEqual((x["mcap"], x["mcap_s"], x["pay"], x["fk"], x["dy"], x["eps"]), (1900, None, "META", 29, 6.5, 57 / 29))
        self.assertEqual(self.oku("META", "US")["mcap_s"], 1900)

    def test_brezilya_sepeti(self):
        """KLBN11 bir adi, dört imtiyazlı pay taşır. Kaynak ortalama hacmi üçüne de aynı, pay başına alanları karışık yazar: şirketin değeri o gün en çok işlem gören paydan,
        çarpanlar bilançodan bulunur; sepete şirketinkiler yazılır."""
        ortak = dict(m="BR", ad="Klabin SA", shares=6000.0, ev=50000.0, avg_vol=11.0, rev=20000.0)
        self.yaz("KLBN11.SA", 14.0, 13.9, mcap=84000.0, vol=900.0, pe=248.0, dy=2.4, rat={"r_px": 14.0, "fk": 60.0, "shares": 6000.0}, **ortak)
        self.yaz("KLBN3.SA", 2.9, 2.8, mcap=17400.0, vol=5.0, pe=50.0, dy=12.0, **ortak)
        self.yaz("KLBN4.SA", 2.8, 2.8, mcap=16800.0, vol=50.0, pe=49.0, dy=12.0, rat={"r_px": 2.8, "fk": 12.0, "ey": 8.3, "shares": 6000.0}, **ortak)
        self.yaz("SULA11.SA", 30.0, 29.0, m="BR", ad="Sul America SA", mcap=900.0, shares=30.0, pe=9.0, dy=4.0)                      # payları listede olmayan sepet
        self.assertEqual(self.degerler("BR", "KLBN11.SA", "KLBN3.SA", "KLBN4.SA", "SULA11.SA"), [None, None, 16800, 900])
        a, b, c, d = (self.oku(k, "BR") for k in ("KLBN11.SA", "KLBN3.SA", "KLBN4.SA", "SULA11.SA"))
        self.assertEqual((a["mcap"], b["mcap"], a["pay"]), (16800, 17400, "KLBN4.SA"))
        self.assertEqual((a["fk"], b.get("fk"), c["fk"], d["fk"]), (12, None, 12, 9))
        self.assertAlmostEqual(a["eps"], 14 / 12)
        self.assertEqual((a.get("dy"), c.get("dy"), d["dy"]), (None, None, 4))

    def test_isvicre_katilma_belgesi(self):
        """Lindt'in katılma belgesi adi payın onda biridir ve daha çok işlem görebilir; pay sayısı adi payla ölçülür, firma değeri bunu gösterir."""
        self.yaz("LISP.SW", 8000.0, 7900.0, m="CH", ad="Chocoladefabriken Lindt & Spruengli AG", mcap=1840.0, shares=0.23, ev=20000.0, avg_vol=900.0)
        self.yaz("LISN.SW", 80000.0, 79000.0, m="CH", ad="Chocoladefabriken Lindt & Spruengli AG", mcap=18400.0, shares=0.23, ev=20000.0, avg_vol=1.0, pe=27.0)
        self.assertEqual(self.degerler("CH", "LISN.SW", "LISP.SW"), [18400, None])
        self.assertEqual((self.oku("LISP.SW", "CH")["mcap"], self.oku("LISP.SW", "CH")["fk"]), (18400, 27))

    def test_swire(self):
        """İki grubun pay sayısı da değeri de ayrı: şirketin değeri ikisinin toplamıdır."""
        self.yaz("0019.HK", 100.0, 99.0, m="HK", ad="Swire Pacific Ltd.", mcap=362800.0, shares=3628.0, avg_vol=2.0)
        self.yaz("0087.HK", 15.0, 14.9, m="HK", ad="Swire Pacific Ltd.", mcap=54420.0, shares=3628.0, avg_vol=1.0)
        a, b = self.oku("0019.HK", "HK"), self.oku("0087.HK", "HK")
        self.assertAlmostEqual(a["mcap_s"], 3628 * (0.215 * 100 + 0.785 * 15))
        self.assertEqual((b["mcap"], b["mcap_s"]), (a["mcap"], None))

    def test_kore_imtiyazli(self):
        """Kore'de imtiyazlı pay aynı kârdan pay alır: ucuzsa F/K'sı da düşüktür, kendi F/K'sı kalır."""
        self.yaz("005930.KS", 200.0, 199.0, m="KR", ad="Samsung Electronics Co., Ltd.", vol=9.0, rat={"r_px": 200.0, "shares": 6.0, "fk": 10.0})
        self.yaz("005935.KS", 100.0, 99.0, m="KR", ad="Samsung Electronics Co., Ltd.", vol=3.0, rat={"r_px": 100.0, "shares": 6.0, "fk": 5.0})
        x = self.oku("005935.KS", "KR")
        self.assertEqual((x["mcap"], x["mcap_s"], x["fk"]), (1200, None, 5))

    def test_fiyatsiz_ve_pasif(self):
        self.yaz("AAA.DE", 0.0, 99.0)
        self.yaz("BBB.DE", None, 99.0)
        self.yaz("CCC.DE", 10.0, 9.0)
        mdb.ex("UPDATE inst SET active=0 WHERE code='CCC.DE'")
        self.assertEqual(yurtdisi.snap("DE"), (20261224, {}))
        self.assertEqual(yurtdisi.snap("FR"), (0, {}))

    def test_bellek(self):
        """Fotoğraf iki dakika bellekte kalır; yeni kotasyon ya da hesap gelince hemen yenilenir."""
        r = self.yaz("AAA.DE", 110.0, 100.0)
        a = yurtdisi.snap("DE")[1]
        kot(r, 120.0, 100.0)
        self.assertIs(yurtdisi.snap("DE")[1], a)
        yurtdisi.touch("DE")
        self.assertEqual(yurtdisi.snap("DE")[1]["AAA.DE"]["px"], 120)
        kot(r, 130.0, 100.0)
        self.saat.kur("2026-12-24 22:03")
        self.assertEqual(yurtdisi.snap("DE")[1]["AAA.DE"]["px"], 130)
        for m in [b.id for b in borsa.every()][:12]:
            yurtdisi.snap(m)
        self.assertLessEqual(len(yurtdisi._snap), 8)

    def test_ozet(self):
        self.yaz("AAA.DE", 110.0, 100.0, mcap=1100.0, pe=10.0, dy=2.0, vol=1.0, foto={"c": 110.0, "sma200": 5.0, "hi_c": 110.0, "lo_c": 50.0})
        self.yaz("BBB.DE", 90.0, 100.0, mcap=900.0, pe=20.0, dy=4.0, vol=2.0, foto={"c": 90.0, "sma200": -5.0, "hi_c": 120.0, "lo_c": 90.0})
        self.yaz("CCC.DE", 100.0, 100.0, sz=3, foto={"c": 100.0, "d1": 0.0, "hi_c": 120.0, "lo_c": 90.0})
        self.yaz("KKK.DE", 100.0, None, sz=1, pe=900.0)
        x = yurtdisi.summary("DE")
        self.assertEqual({k: x[k] for k in ("d", "n", "up", "dn", "eq", "mcap", "val", "med", "p200", "fk", "dy", "pddd", "hi", "lo")},
                         {"d": 20261224, "n": 4, "up": 1, "dn": 1, "eq": 1, "mcap": 2000, "val": 290, "med": 0, "p200": 50, "fk": 15, "dy": 2.9, "pddd": None, "hi": 1, "lo": 1})          # temettü: (1100×2 + 900×4) ÷ 2000
        self.assertAlmostEqual(x["w"]["pct"], 0)                      # 1000 + 1000 → 2000
        self.assertEqual([yurtdisi.summary("FR")[k] for k in ("n", "mcap", "val", "fk", "dy")], [0, None, None, None, None])

    def test_eksik_kapsamda_toplam_yok(self):
        """Büyük şirketlerin beşte birinden çoğunun değeri ya da hacmi bilinmiyorsa toplam yazılmaz: eksik toplam küçük bir borsa gibi görünür."""
        for i in range(5):
            self.yaz(f"A{i}.DE", 10.0, 10.0, **({"mcap": 100.0, "vol": 2.0} if i < 4 else {}))
        self.yaz("KKK.DE", 10.0, 10.0, sz=3)                           # küçüğün eksiği sayılmaz
        toplam = lambda: (yurtdisi.touch("DE"), [yurtdisi.summary("DE")[k] for k in ("mcap", "val")])[1]
        self.assertEqual(toplam(), [400, 80])
        self.yaz("A3.DE", 10.0, 10.0, mcap=100.0)
        self.assertEqual(toplam(), [400, None])
        self.yaz("A3.DE", 10.0, 10.0, vol=2.0)
        self.assertEqual(toplam(), [None, 80])

    def test_medyan_kapsami(self):
        """Çarpanı bilinenler borsa değerinin beşte ikisini tutmuyorsa medyan yazılmaz; çok küçükler hiç katılmaz."""
        for kod, cap, pe, sz in (("AAA.DE", 600.0, None, 5), ("BBB.DE", 200.0, 10.0, 5), ("CCC.DE", 200.0, 30.0, 5), ("KKK.DE", 1.0, 900.0, 1)):
            self.yaz(kod, 10.0, 10.0, sz=sz, mcap=cap, **({"pe": pe} if pe else {}))
        self.assertEqual(yurtdisi.summary("DE")["fk"], 20)             # tam 400 / 1000
        self.yaz("DDD.DE", 10.0, 10.0, sz=2, mcap=1.0, pe=50.0)      # sınıf 2 (50–300 milyon dolar) katılır
        yurtdisi.touch("DE")
        self.assertEqual(yurtdisi.summary("DE")["fk"], 30)
        mdb.ex("UPDATE inst SET active=0 WHERE code='DDD.DE'")
        self.yaz("AAA.DE", 10.0, 10.0, sz=5, mcap=601.0)
        yurtdisi.touch("DE")
        self.assertIsNone(yurtdisi.summary("DE")["fk"])

    def test_temettu_verimi_kapsami(self):
        """CNBC'nin kapsadığı borsada verimi yazılmayan şirket temettü vermiyordur; Seul'de bilinmiyordur, bilinenler değerin yarısını geçmiyorsa boş."""
        xs = [{"mcap_s": 100.0, "dy": 4.0}, {"mcap_s": 300.0}, {"mcap_s": 100.0, "dy": 90.0}, {"mcap_s": None, "dy": 5.0}]          # %90 verim kaynağın yanlışıdır
        self.assertEqual((yurtdisi.div_yield(xs, True), yurtdisi.div_yield(xs, False)), (1, None))
        self.assertEqual((yurtdisi.div_yield([dict(xs[0], mcap_s=301.0), xs[1]], False), yurtdisi.div_yield([], True), yurtdisi.div_yield([xs[1]], True)), (4, None, None))


class Buyukluk(Dunya):
    def test_piyasa_degerinden(self):
        """Dizinde sınıfı olmayan şirkete sınıf piyasa değerinden yazılır, değeri değişince yenilenir; dizindeki sınıfa dokunulmaz, değeri bilinmeyen boş kalır."""
        rs = [hisse("DE", k + ".DE", sz=sz) for k, sz in (("YENI", None), ("ESKI", 2), ("BOS", None))]
        kot(inst.need("FX:EURUSD"), 1.2, 1.2)
        kot(rs[0], 10.0, 10.0, mcap=3e9)
        kot(rs[1], 10.0, 10.0, mcap=3e9)
        kot(rs[2], 10.0, 10.0)
        g = lambda: [(m.get("sz"), m.get("sh")) for m in (json.loads(mdb.val("SELECT meta FROM inst WHERE sym=?", r["sym"]) or "{}") for r in rs)]
        self.assertEqual(yurtdisi.sizes("DE"), 1)
        self.assertEqual(g(), [(4, 1), (2, None), (None, None)])                   # 3,6 milyar dolar: orta
        self.assertEqual(yurtdisi.sizes("DE"), 0)
        kot(rs[0], 90.0, 10.0, mcap=27e9)
        yurtdisi.touch("DE")
        self.assertEqual((yurtdisi.sizes("DE"), g()[0]), (1, (5, 1)))


class Agirlik(unittest.TestCase):
    def test_agirlikli_degisim(self):
        """Ağırlık dönem başındaki değer: 100 iki katına, 300 yarıya → 400'den 350'ye."""
        xs = [{"mcap_s": 200.0, "y1": 100.0}, {"mcap_s": 150.0, "y1": -50.0}, {"mcap_s": None, "y1": 900.0}, {"mcap_s": 5.0, "y1": None}, {"mcap_s": 7.0}]
        self.assertAlmostEqual(yurtdisi.grow(xs, "y1"), -12.5)
        self.assertIsNone(yurtdisi.grow([], "y1"))
        self.assertIsNone(yurtdisi.grow([{"mcap_s": 5.0, "y1": -100.0}], "y1"))          # sıfıra inen fiyat kaynağın yanlışıdır, sıfıra bölünmez

    def test_sektorler(self):
        sn = {"A": {"sector": "Finans", "ind": "Banka", "mcap_s": 100.0, "dy": 2.0, "pct": 0.0, "fk": 5.0, "val": 3.0}, "B": {"sector": "Finans", "ind": "Sigorta", "mcap_s": 300.0, "dy": 6.0, "pct": 50.0, "fk": 9.0}, "C": {"sector": "Finans", "mcap": 300.0, "dy": 90.0, "pct": -4.0, "fk": 7.0},
              "D": {"sector": None, "pct": None}}
        f, bos = yurtdisi.sectors(sn)
        self.assertEqual((f["sector"], f["n"], f["mcap"], f["up"], f["dn"], f["val"], f["dy"], f["fk"], f["roe"]), ("Finans", 3, 400, 1, 1, 3, 5, 7, None))
        self.assertAlmostEqual(f["pct"], 400 / 300 * 100 - 100)
        self.assertEqual((bos["sector"], bos["n"], bos["mcap"], bos["pct"], bos["dy"], bos["fk"]), ("Sınıflanmamış", 1, None, None, None, None))
        self.assertEqual([x["sector"] for x in yurtdisi.sectors(sn, "ind")], ["Sigorta", "Banka", "Sınıflanmamış"])


class BirDunya(Dunya):
    """world: bütün borsalar tek evrende, dolarla"""

    def setUp(self):
        super().setUp()
        kur = {"USDTRY": 40.0, "EURUSD": 1.2, "USDJPY": 150.0, "USDHKD": 7.8, "USDCNY": 7.0}
        for k, v in kur.items():
            kot(inst.need("FX:" + k), v, v)
        self.bist = {}
        p = mock.patch.object(market, "snap", lambda live=False: (20261224, self.bist))
        p.start()
        self.addCleanup(p.stop)

    def koy(self, m, kod, px, ad, sz=5, **kw):
        k = {a: kw.pop(a) for a in ("dup", "sektor") if a in kw}
        r = hisse(m, kod, ad, sz, **k)
        kot(r, px, px / 1.1, **kw)
        yurtdisi.touch(m)
        return r

    def test_kuru_hesaplanamayan_borsa(self):
        """Tek para biriminin kuru hesaplanamıyor: o borsa dünya listesine girmez, ötekiler durur. Kendi listesinde hisseler yine görünür."""
        self.koy("US", "AAPL", 100.0, "Apple Inc", mcap=3e12)
        self.koy("DE", "SAP.DE", 100.0, "SAP SE", mcap=2e11)
        asil = wfin.fx
        with mock.patch.object(wfin, "fx", lambda a, b: 1 / 0 if a == "EUR" else asil(a, b)):
            self.assertEqual(list(yurtdisi.world()[1]), ["US:AAPL"])
            self.assertIsNone(yurtdisi._fx("EUR", "USD"))
            self.assertEqual(yurtdisi.snap("DE")[1]["SAP.DE"]["mcap"], 2e11)

    def test_dolara_cevrilir(self):
        self.koy("DE", "SAP.DE", 200.0, "SAP SE", mcap=100e9, vol=10.0, avg_vol=5.0, ev=110e9)
        self.koy("JP", "7203.T", 3000.0, "Toyota", mcap=45e12)
        self.koy("US", "AAPL", 250.0, "Apple Inc.", mcap=4e12)
        self.koy("DE", "KUC.DE", 1.0, "Küçük AG", sz=3, mcap=1e9)
        for _ in range(2):                                        # bellekten okununca ikinci kez çevrilmez
            d, w = yurtdisi.world()
            self.assertEqual((d, set(w)), (20261224, {"INT:SAP.DE", "INT:7203.T", "US:AAPL"}))
            x = w["INT:SAP.DE"]
            self.assertAlmostEqual(x["mcap"] / 120e9, 1)
            self.assertAlmostEqual(x["mcap_s"] / 120e9, 1)
            self.assertAlmostEqual(x["val"], 2400)
            self.assertAlmostEqual(x["val20"], 1200)
            self.assertAlmostEqual(x["ev"] / 132e9, 1)
            self.assertEqual((x["px"], x["ccy"], x["ctry"], x["m"]), (200, "EUR", "Almanya", "DE"))         # fiyat kendi parasıyla
            self.assertAlmostEqual(w["INT:7203.T"]["mcap"] / 3e11, 1)
        self.assertAlmostEqual(yurtdisi.snap("DE")[1]["SAP.DE"]["mcap"] / 100e9, 1)          # borsanın kendi fotoğrafı avro kalır

    def test_kopyalar(self):
        """ABD'deki kopya, ikinci pay grubu ve iki borsada birden işlem gören şirket bir kez sayılır; aynı adlı başka şirket kalır."""
        self.koy("US", "SAP", 240.0, "SAP SE ADR", mcap=120e9, dup=1)
        self.koy("US", "GOOGL", 100.0, "Alphabet Inc. (A)", mcap=2e12, avg_vol=50.0)
        self.koy("US", "GOOG", 100.0, "Alphabet Inc. (C)", mcap=2e12, avg_vol=5.0)
        self.koy("CN", "600036.SS", 40.0, "China Merchants Bank Co., Ltd.", mcap=7e12, avg_vol=100.0)
        self.koy("HK", "3968.HK", 44.0, "China Merchants Bank Co Ltd", mcap=7.8e12, avg_vol=1e5)
        self.koy("JP", "9999.T", 10.0, "Alphabet Co., Ltd.", mcap=3e11)
        self.assertEqual(set(yurtdisi.world()[1]), {"US:GOOGL", "INT:3968.HK", "INT:9999.T"})

    def test_kuru_olmayan_borsa(self):
        self.koy("DE", "SAP.DE", 200.0, "SAP SE", mcap=100e9)
        self.koy("KR", "005930.KS", 70000.0, "Samsung", mcap=4e14)                           # USDKRW kotasyonu yok
        self.assertEqual(set(yurtdisi.world()[1]), {"INT:SAP.DE"})

    def test_borsa_istanbul(self):
        """İki milyar doları geçen BIST hissesi dünya sınıflamasıyla listede; BIST'in kendi fotoğrafı değişmez."""
        inst.upsert([{"kind": "EQ", "code": "ZZBNK", "name": "Örnek Banka", "ccy": "TRY"}, {"kind": "EQ", "code": "ZZKUC", "name": "Küçük", "ccy": "TRY"}])
        self.addCleanup(lambda: (mdb.ex("DELETE FROM inst WHERE code IN ('ZZBNK','ZZKUC')"), inst.clear()))
        self.bist = {"ZZBNK": {"mcap": 80e9, "mcap_s": 80e9, "val": 4e9, "sector": "Bankacılık", "px": 100.0, "d": 20261224}, "ZZKUC": {"mcap": 79e9, "mcap_s": 79e9, "sector": "Spor", "px": 1.0}}
        w = yurtdisi.world()[1]
        self.assertEqual(set(w), {"EQ:ZZBNK"})
        x = w["EQ:ZZBNK"]
        self.assertAlmostEqual(x["mcap"] / 2e9, 1)
        self.assertEqual((x["val"], x["sector"], x["name"], x["ctry"], x["ccy"], x["px"]), (1e8, "Finans", "Örnek Banka", "Türkiye", "TRY", 100))
        self.assertEqual((self.bist["ZZBNK"]["mcap"], self.bist["ZZBNK"]["sector"]), (80e9, "Bankacılık"))

    def test_bos_dunya(self):
        self.assertEqual(yurtdisi.world(), (0, {}))

    def test_buyukluk_siniri(self):
        self.koy("DE", "SAP.DE", 200.0, "SAP SE", mcap=100e9)
        self.koy("DE", "KUC.DE", 1.0, "Küçük AG", sz=3, mcap=1e9)
        self.assertEqual([len(yurtdisi.world(*a)[1]) for a in ((), (3,), ())], [1, 2, 1])


class Olay(Dunya):
    """Bölünme ve temettü"""

    def setUp(self):
        super().setUp()
        self.r = hisse("JP", "7203.T")
        self.i = self.r["id"]

    def yaz(self, *ev):
        mdb.many("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", [(self.i, *e) for e in ev])

    def test_yerel_gun(self):
        """Olayın günü borsanın saatiyledir: Tokyo'da 09.00, Greenwich'te gece yarısıdır. Yinelenen yazma kayıt çoğaltmaz; full eskisini siler."""
        v = {"meta": {"off": 9 * 3600}, "div": [(an("2026-03-29 23:00"), 40.0), (an("2026-09-29 00:00"), 45.0), (an("2026-09-30 00:00"), 0.0)], "split": [(an("2026-06-01 00:00"), 5.0)]}
        for _ in range(2):
            yurtdisi.put_events(self.i, v)
        self.assertEqual(yurtdisi.dividends(self.i), [(20260330, 40), (20260929, 45)])
        self.assertEqual(mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B'", self.i), [(20260601, 5)])
        yurtdisi.put_events(self.i, {"meta": {"off": 0}, "div": [], "split": []})
        self.assertEqual(len(yurtdisi.dividends(self.i)), 2)
        yurtdisi.put_events(self.i, {"meta": {"off": 0}, "div": [(an("2026-10-01 00:00"), 1.0)], "split": []}, full=True)
        self.assertEqual(mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=?", self.i), [(20261001, "T", 1)])

    G = [20260601, 20260602, 20260603, 20260604, 20260605]
    C = [100.0, 100.0, 50.0, 60.0, 60.0]

    def test_ham_fiyat(self):
        """4'e bölünme 3 Haziran'da, sonra 2'ye bölünme 5 Haziran'da: ham fiyat önce 8, arada 2 kat."""
        self.yaz((20260603, "B", 4.0), (20260605, "B", 2.0))
        self.assertEqual(yurtdisi.factors(self.i, self.G, self.C, "none"), [8, 8, 2, 2, 1])

    def test_temettu_dahil(self):
        """Hak düşümünden önceki kapanış 100, temettü 10: önceki günler ×0,9. İkincisi 50'den 5: ×0,9 daha."""
        self.yaz((20260603, "T", 10.0), (20260604, "T", 5.0), (20260603, "B", 2.0))
        for a, b in zip(yurtdisi.factors(self.i, self.G, self.C, "all"), [0.81, 0.81, 0.9, 1, 1]):
            self.assertAlmostEqual(a, b)

    def test_sinirlar(self):
        f = lambda adj="all": yurtdisi.factors(self.i, self.G, self.C, adj)
        self.assertIsNone(f())                                       # olay yok
        self.yaz((20260701, "T", 5.0), (20260701, "B", 3.0))      # eldeki son günden sonra
        self.assertEqual((f(), f("none")), ([1] * 5, [1] * 5))
        self.yaz((20250101, "T", 5.0), (20260601, "T", 5.0))      # serinin başından önce ve ilk gününde
        self.assertEqual(f(), [1] * 5)
        self.yaz((20260604, "T", 45.0), (20260604, "B", 5000.0))  # fiyatın onda dokuzu temettü olamaz; 5000'e bölünme kaynağın yanlışı
        self.assertEqual((f(), f("none")), ([1] * 5, [1] * 5))
        self.assertIsNone(yurtdisi.factors(self.i, [], [], "all"))

    def test_bolunme_ve_temettu_birlikte(self):
        """Toplam getiri elle: 100 → 50 temettü 10 → 60. Pay başına kazanç (60 + 10) değil, temettü ertesi gün yeniden yatırılmış sayılır: 60/50 × 50/(100−10)."""
        self.yaz((20260603, "T", 10.0))
        k = yurtdisi.factors(self.i, self.G, self.C, "all")
        self.assertAlmostEqual(self.C[-1] * k[-1] / (self.C[0] * k[0]), 60 / 50 * 50 / 90)


class Kesif(Dunya):
    """Dizinde olmayan kodun ilk açılışı"""

    def test_cnbc_tanir(self):
        self.cn.koy("NEW-DE", 10.0, name="NEUE AKTIENGESELLSCHAFT", ccy="EUR")
        r = yurtdisi.discover("NEW.DE", borsa.need("DE"))
        self.assertEqual((r["sym"], r["name"], r["ccy"], r["grp"], self.yh.soru), ("INT:NEW.DE", "Neue AG", "EUR", "DE", []))
        self.assertTrue(mdb.val("SELECT 1 FROM kv WHERE k='elle:INT:NEW.DE'"))

    def test_yahoo_tanir(self):
        self.yh.g["NEW.KS"] = {"meta": {"typ": "EQUITY", "name": "New Co., Ltd.", "ccy": "KRW"}}
        self.yh.g["OPT.KS"] = {"meta": {"typ": "OPTION", "name": "Opsiyon", "ccy": "KRW"}}
        r = yurtdisi.discover("NEW.KS", borsa.need("KR"))
        self.assertEqual((r["name"], r["ccy"], r["grp"]), ("New Co.", "KRW", "KR"))
        self.assertIsNone(yurtdisi.discover("OPT.KS", borsa.need("KR")))

    def test_kimse_tanimaz(self):
        self.assertIsNone(yurtdisi.discover("YOK.DE", borsa.need("DE")))
        self.cn.hata["YOK-DE"] = RATE
        self.assertIsNone(yurtdisi.discover("YOK.DE", borsa.need("DE")))
        self.assertIsNone(yurtdisi.discover("YOK.CA", borsa.need("EG")))
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM inst WHERE kind='INT'"), 0)


def aday(symbol, exchange, currency, country, isin="", cap="Large Cap", name="Örnek AG", sector="Industrials", industry="Machinery"):
    """Şirket dizininin bir satırı"""
    return dict(symbol=symbol, exchange=exchange, currency=currency, country=country, isin=isin, market_cap=cap, name=name, sector=sector, industry=industry)


class Secim(unittest.TestCase):
    """choose: dizindeki yüz bin satırdan her şirketin asıl hissesi. Aynı şirket bir dizinde ondan çok satırdır: yurdu, ABD'deki kopyası, Frankfurt ve Viyana'daki kotasyonları."""

    def sec(self, *satirlar):
        """{kod: borsa}, kopyalarda (borsa, asıl hisse), başka parayla yazılanlarda (borsa, para)"""
        return {k: (m, r["home"]) if r.get("dup") else (m, r["ccy"]) if r.get("ccy") and r["ccy"] != borsa.need(m).ccy else m for k, (m, r) in yurtdisi.choose(satirlar).items()}

    def test_yurdu_asil_abd_kopya(self):
        k = dict(name="SAP SE", country="Germany", sector="Information Technology", cap="Mega Cap")
        x = (aday("SAP.DE", "GER", "EUR", isin="DE0007164600", **k), aday("SAP.F", "FRA", "EUR", isin="DE0007164600", **k), aday("SAP", "NYQ", "USD", isin="US8030542042", **dict(k, name="SAP SE ADR")), aday("SAP.VI", "VIE", "EUR", isin="DE0007164600", **k),
             aday("SAP.MI", "MIL", "EUR", isin="DE0007164600", **k), aday("0NW4.L", "LSE", "EUR", isin="DE0007164600", **k), aday("SAP34.SA", "SAO", "BRL", **k), aday("SAP.XX", "XXX", "EUR", **k))
        for sira in itertools.islice(itertools.permutations(x), 0, None, 4001):                               # sonuç dizindeki sıraya bağlı değildir
            self.assertEqual(self.sec(*sira), {"SAP.DE": "DE", "SAP": ("US", "INT:SAP.DE")})

    def test_borsa_istanbul_sirketi(self):
        """Turkcell'in New York'taki kâğıdı TCELL'in kopyasıdır; BIST hissesi bu listeye yazılmaz, Frankfurt'taki kotasyonu alınmaz."""
        k = dict(name="Turkcell Iletisim Hizmetleri A.S.", country="Turkey", sector="Communication Services")
        self.assertEqual(self.sec(aday("TCELL.IS", "IST", "TRY", isin="TRATCELL91M1", **k), aday("TKC", "NYQ", "USD", isin="US9001112047", **dict(k, name="Turkcell Iletisim Hizmetleri AS")), aday("TUL.F", "FRA", "EUR", **k)), {"TKC": ("US", "EQ:TCELL")})
        self.assertEqual(self.sec(aday("HEPS", "NMS", "USD", "Turkey", name="D-Market Electronic Services & Trading ADR")), {"HEPS": "US"})

    def test_yurdu_listede_olmayan(self):
        k = dict(name="Kaşif Denizcilik Ltd.", country="Marshall Islands")
        de, pa = aday("KAS.DE", "GER", "EUR", isin="MHY1", **k), aday("KAS.PA", "PAR", "EUR", isin="MHY1", **k)
        self.assertEqual(self.sec(de, pa), {"KAS.PA": "FR"})                                                 # sıradaki ilk borsa
        self.assertEqual(self.sec(de, pa, aday("KAS", "NYQ", "USD", isin="MHY1", **k)), {"KAS": "US"})
        self.assertEqual(self.sec(dict(de, isin="DE1"), dict(pa, isin="DE1")), {"KAS.DE": "DE"})             # kaydı o ülkede olan borsa önce gelir
        self.assertEqual(self.sec(dict(de, sector=""), dict(pa, sector="")), {})                              # sektörü bilinmeyen yabancı kotasyon şirket sayılmaz
        self.assertEqual([self.sec(dict(pa, market_cap=c)) for c in ("Nano Cap", "", "Micro Cap")], [{}, {}, {"KAS.PA": "FR"}])

    def test_ayni_adli_sirketler(self):
        """CSG: Çek, Güney Afrika ve ABD'de üç ayrı şirket. Sertifika kendi ülkesindekine bağlanır; sektörü tutmayana bağlanmaz."""
        self.assertEqual(self.sec(aday("CSG.PR", "PRA", "CZK", "Czech Republic", name="CSG a.s."), aday("CSG.JO", "JNB", "ZAc", "South Africa", name="CSG Holdings Ltd"), aday("CSGC", "NMS", "USD", "Czech Republic", name="CSG ADR"),
                                  aday("CSGS", "NMS", "USD", "United States", name="CSG Inc")), {"CSG.PR": "CZ", "CSG.JO": "ZA", "CSGC": ("US", "INT:CSG.PR"), "CSGS": "US"})
        self.assertEqual(self.sec(aday("9716.T", "JPX", "JPY", "Japan", name="Nomura Co Ltd"), aday("NMR", "NYQ", "USD", "Japan", name="Nomura Holdings Inc", sector="Financials")), {"9716.T": "JP", "NMR": "US"})
        # adı başka yazılsa da aynı ISIN aynı şirkettir
        self.assertEqual(self.sec(aday("AAA.PA", "PAR", "EUR", "France", "FR01", name="Bir Societe"), aday("AAAF", "NMS", "USD", "France", "FR01", name="Başka Ad")), {"AAA.PA": "FR", "AAAF": ("US", "INT:AAA.PA")})

    def test_pay_gruplari_kopya_degildir(self):
        """Tercihli pay ile A ve B grubu yurdunda kalır, kopya işareti almaz; ABD'deki kâğıt adi paya, o yoksa B grubuna bağlanır."""
        vw = (aday("VOW3.DE", "GER", "EUR", "Germany", name="Volkswagen AG VZ"), aday("VOW.DE", "GER", "EUR", "Germany", name="Volkswagen AG"), aday("VWAPY", "NYQ", "USD", "Germany", name="Volkswagen AG ADR"))
        at = tuple(aday(a, e, c, "Sweden", name="Atlas Copco AB") for a, e, c in (("ATCO-A.ST", "STO", "SEK"), ("ATCO-B.ST", "STO", "SEK"), ("ATLKY", "NYQ", "USD")))
        for x in (vw, vw[::-1]):
            self.assertEqual(self.sec(*x), {"VOW3.DE": "DE", "VOW.DE": "DE", "VWAPY": ("US", "INT:VOW.DE")})
        for x in (at, at[::-1]):
            self.assertEqual(self.sec(*x), {"ATCO-A.ST": "SE", "ATCO-B.ST": "SE", "ATLKY": ("US", "INT:ATCO-B.ST")})
        de = lambda kod, cap, e="GER", c="EUR": aday(kod, e, c, "Germany", cap=cap)
        self.assertEqual(self.sec(de("OR.DE", "Small Cap"), de("ORNK.DE", "Large Cap"), de("ORNKY", "Mega Cap", "NYQ", "USD"))["ORNKY"], ("US", "INT:ORNK.DE"))          # boyu yakın olan, kodu kısa olandan önce

    def test_oslo_ikizi(self):
        """Küsurat pazarındaki ikiz (EQNRO.OL) aynı adla asıl kod varsa düşer. Kodu O ile biten başka şirket ve ikizi olmayan kalır."""
        n = lambda kod, ad: aday(kod, "OSL", "NOK", "Norway", name=ad)
        for x in ((n("EQNR.OL", "Equinor ASA"), n("EQNRO.OL", "Equinor ASA")), (n("EQNRO.OL", "EQUINOR"), n("EQNR.OL", "Equinor ASA"))):
            self.assertEqual(self.sec(*x), {"EQNR.OL": "NO"})
        self.assertEqual(self.sec(n("NOR.OL", "Nor ASA"), n("NORO.OL", "Noro ASA"), n("TEKO.OL", "Teko ASA")), {"NOR.OL": "NO", "NORO.OL": "NO", "TEKO.OL": "NO"})

    def test_ikincil_pazar(self):
        """Frankfurt, Venture, CSE: yalnız ana pazarda bulunmayan ve yeterince büyük şirket."""
        de = lambda kod, e, **k: aday(kod, e, "EUR", "Germany", **k)
        for x, bekle in (((de("ORN.DE", "GER"), de("ORN.F", "FRA")), {"ORN.DE": "DE"}), ((de("ORN.F", "FRA", name="Başka Yazılış SE"), de("ORN.DE", "GER")), {"ORN.DE": "DE"}), ((de("ORN.F", "FRA", cap="Small Cap"),), {"ORN.F": "DE"}), ((de("ORN.F", "FRA", cap="Micro Cap"),), {}),
                         ((aday("AB.V", "VAN", "CAD", "Canada", cap="Micro Cap"), aday("CD.CN", "CNQ", "CAD", "Canada", cap="Micro Cap", name="Öteki Ltd")), {"AB.V": "CA"})):
            self.assertEqual(self.sec(*x), bekle)

    def test_baska_parayla_yazilan(self):
        """Compass Londra'da dolarla yazılır ve ana kotadır. Aynı şirketin sterlinli hissesi varsa dolarlı satır yan kâğıttır; küçük şirketinki, 0'lı kodlar ve Toronto'nun -U kâğıtları alınmaz."""
        gb = lambda kod, c, **k: aday(kod, "LSE", c, "United Kingdom", **k)
        for x, bekle in (((gb("CPG.L", "USD", cap="Mid Cap"),), {"CPG.L": ("GB", "USD")}), ((gb("ABC.L", "GBp"), gb("ABCD.L", "USD")), {"ABC.L": "GB"}), ((gb("ABCD.L", "USD"), gb("ABC.L", "GBp")), {"ABC.L": "GB"}), ((gb("AB1.L", "USD"), gb("AB2.L", "EUR")), {"AB1.L": ("GB", "USD")}),
                         ((gb("ABC.L", "USD", cap="Small Cap"),), {}), ((gb("0ABC.L", "USD"),), {}), ((aday("ABC-U.TO", "TOR", "USD", "Canada"),), {})):
            self.assertEqual(self.sec(*x), bekle)

    def test_iki_ana_borsali_sirket(self):
        """config/borsa_cift.csv: asıl kod dizinde varsa ötekiler ona bağlı kopyadır; yoksa dosya hiçbir şeyi değiştirmez."""
        k = dict(name="HSBC Holdings plc", country="United Kingdom", sector="Financials", cap="Mega Cap")
        hk, gb, us = aday("0005.HK", "HKG", "HKD", isin="GB0005405286", **k), aday("HSBA.L", "LSE", "GBp", isin="GB0005405286", **k), aday("HSBC", "NYQ", "USD", isin="US4042804066", **k)
        self.assertEqual(self.sec(hk, gb, us), {"HSBA.L": "GB", "0005.HK": ("HK", "INT:HSBA.L"), "HSBC": ("US", "INT:HSBA.L")})
        self.assertEqual(self.sec(hk), {"0005.HK": "HK"})
        k = dict(name="Stellantis N.V.", country="Netherlands", isin="NL00150001Q9")
        x = aday("STLA", "NYQ", "USD", **k), aday("STLAM.MI", "MIL", "EUR", **k), aday("STLAP.PA", "PAR", "EUR", **k)
        self.assertEqual(self.sec(*x), {"STLAM.MI": "IT", "STLAP.PA": ("FR", "INT:STLAM.MI"), "STLA": ("US", "INT:STLAM.MI")})
        self.assertEqual(self.sec(x[0]), {"STLA": "US"})
        self.assertFalse({c for c in yurtdisi._twins() if c in set(yurtdisi._twins().values())}, "asıl hisse başka satırda kopya yazılmış")

    def test_iki_borsada_pay_cikaran_cinli(self):
        """Şanghay (A) ve Hong Kong (H) payları ayrı paylardır, ikisi de listededir; ABD'deki sertifika Hong Kong'a bağlanır."""
        self.assertEqual(self.sec(aday("601318.SS", "SHH", "CNY", "China", name="Ping An Insurance"), aday("2318.HK", "HKG", "HKD", "China", name="Ping An Insurance"), aday("9988.HK", "HKG", "HKD", "China", name="Alibaba Group Holding Ltd"),
                                  aday("BABA", "NYQ", "USD", "China", name="Alibaba Group Holding Ltd ADR")), {"601318.SS": "CN", "2318.HK": "HK", "9988.HK": "HK", "BABA": ("US", "INT:9988.HK")})

    def test_sertifika_ve_benzerleri(self):
        """Bangkok'un yabancı ve oy hakkı olmayan payları, São Paulo ile Milano'daki yabancı hisse sertifikaları, Tokyo'nun beş haneli tahvil benzeri payları, Toronto'nun CDR'leri."""
        th, jp = (lambda kod: aday(kod, "SET", "THB", "Thailand")), (lambda kod: aday(kod, "JPX", "JPY", "Japan"))
        self.assertEqual(self.sec(th("KBANK.BK"), th("KBANK-F.BK"), th("KBANK-R.BK"), aday("AAPL34.SA", "SAO", "BRL", "Brazil", name="Apple"), aday("ABCB4.SA", "SAO", "BRL", "Brazil"), aday("1AAPL.MI", "MIL", "EUR", "Italy"), jp("94346.T"), jp("9434.T"),
                                  aday("AAPL.TO", "TOR", "CAD", "Canada", name="Apple CDR (CAD Hedged)"), aday("RY.TO", "TOR", "CAD", "Canada", name="Royal Bank")), {"KBANK.BK": "TH", "ABCB4.SA": "BR", "9434.T": "JP", "RY.TO": "CA"})

    def test_ulkesi_yazilmamis(self):
        """Ülke boşsa ISIN'in ilk iki harfi; o da yoksa satır alınmaz."""
        self.assertEqual(self.sec(aday("A.DE", "GER", "EUR", "", "DE1"), aday("B.L", "LSE", "GBp", "", "GB1", name="B plc"), aday("C.PA", "PAR", "EUR", "", "DE2", name="C"), aday("D.JO", "JNB", "ZAc", "", name="D")), {"A.DE": "DE", "B.L": "GB"})
        self.assertEqual(self.sec(aday("X.DE", "GER", "EUR", "United States", "US1")), {})                                    # ABD şirketinin Frankfurt kotasyonu
        self.assertEqual(self.sec(), {})


class Dizin(Dunya):
    """directory: 16 bin satırlık uydurma dizin; ikinci indirmede düşen, elle eklenen, sınıfı sonradan bulunan şirketler."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dolgu = [dict(aday(f"{100000 + k}.KS", "KSC", "KRW", "South Korea", cap="Micro Cap", name=f"Dolgu {k}"), summary="", city="", website="") for k in range(15100)]

    def dizin(self, *satirlar, dolgu=None):
        f = io.StringIO()
        w = csv.DictWriter(f, ("",) + findb.NEED, extrasaction="ignore")
        w.writeheader()
        w.writerows(list(satirlar) + (self.dolgu if dolgu is None else dolgu))
        return bz2.compress(f.getvalue().encode("utf-8"), 1)

    def setUp(self):
        super().setUp()
        self.kucuk = {"XKUW": [{"code": "NBK", "name": "NATIONAL BANK OF KUWAIT", "ccy": "KWD", "typ": "Common Stock"}, {"code": "FON", "name": "Fon", "ccy": "KWD", "typ": "ETF"}, {"code": "USDK", "name": "Dolarlı", "ccy": "USD", "typ": "Common Stock"}],
                      "XBSE": FetchError(errors.RATE), "XPHS": [{"code": "ALI", "name": "Ayala Land", "ccy": "PHP", "typ": "Common Stock"}], "XDFM": [], "DSMD": []}

        def stocks(mic):
            v = self.kucuk[mic]
            if isinstance(v, Exception):
                raise v
            return v
        p = mock.patch.object(yurtdisi.twelve, "stocks", stocks)
        p.start()
        self.addCleanup(p.stop)
        self.sap = dict(aday("SAP.DE", "GER", "EUR", "Germany", "DE0007164600", "Mega Cap", "SAP Aktiengesellschaft", "Information Technology", "Software"), summary="Yazılım üretir.", city="Walldorf", website="https://sap.example")
        self.adr = dict(self.sap, symbol="SAP", exchange="NYQ", currency="USD", isin="US8030542042", name="SAP SE ADR")

    def satir(self, sym):
        inst.clear()
        return inst.get(sym)

    def test_ilk_kurulum(self):
        us, brk = hisse("US", "SAP", ad="SAP SE ADR"), hisse("US", "BRK.B", ad="Berkshire Hathaway Inc.")
        mdb.ex("UPDATE inst SET meta='{\"exch\": \"NYSE\", \"sh\": 1, \"sz\": 2}' WHERE id=?", us["id"])
        x = yurtdisi.directory(raw=self.dizin(self.sap, self.adr, dict(aday("BRK-B", "NYQ", "USD", "United States", name="Berkshire Hathaway Inc.", cap="Mega Cap", sector="Financials", industry="Insurance"), summary="Holding."),
                                              dict(aday("CPG.L", "LSE", "USD", "United Kingdom", name="Compass Group PLC"), summary=""), dict(aday("GARAN.IS", "IST", "TRY", "Turkey", sector="Financials", industry="Banks"), summary="Banka")))
        self.assertIn("2 ABD şirketi, 3 tanıtım; alınamayan liste: RO", x)
        r = self.satir("INT:SAP.DE")
        self.assertEqual({k: r[k] for k in ("name", "ccy", "grp", "sector", "isin", "active", "meta")}, {"name": "SAP AG", "ccy": "EUR", "grp": "DE", "sector": "Teknoloji", "isin": "DE0007164600", "active": 1, "meta": {"ind": "Yazılım", "sz": 6, "ctry": "Germany"}})
        self.assertEqual(yurtdisi.profile(r), {"s": "Yazılım üretir.", "w": "https://sap.example", "c": "Walldorf", "u": "Germany"})
        u = self.satir("US:SAP")
        self.assertEqual((u["sector"], u["isin"], u["meta"]), ("Teknoloji", "US8030542042", {"exch": "NYSE", "ind": "Yazılım", "sz": 6, "ctry": "Germany", "dup": 1, "home": "INT:SAP.DE"}))          # listelendiği borsa korunur, hesaplanmış sınıf dizininkine bırakılır
        self.assertEqual((self.satir("US:BRK.B")["sector"], yurtdisi.profile(brk)["s"]), ("Finans", "Holding."))
        self.assertEqual((self.satir("INT:CPG.L")["ccy"], self.satir("INT:CPG.L")["grp"]), ("USD", "GB"))
        self.assertEqual((self.satir("INT:GARAN.IS"), yurtdisi.gics("GARAN")), (None, ("Finans", "Banka")))
        nbk = self.satir("INT:NBK.KW")
        self.assertEqual((nbk["name"], nbk["ccy"], nbk["grp"]), ("National Bank Of Kuwait", "KWD", "KW"))
        self.assertEqual([self.satir("INT:" + k) for k in ("FON.KW", "USDK.KW")], [None, None])                 # fon ve başka parayla yazılan kâğıt hisse listesine girmez
        self.assertTrue(self.satir("INT:COMI.CA"))                                                             # Kahire config/borsa_ek.csv'den

    def test_ikinci_indirme(self):
        """Dizinden düşen pasif olur, silinmez; elle eklenen ve listesi o gün alınamayan borsanınki kalır; piyasa değerinden bulunan sınıf yaşar."""
        dus = dict(aday("DUS.DE", "GER", "EUR", "Germany", name="Düşen AG"), summary="Eski tanıtım")
        kucuk = dict(aday("KUC.DE", "GER", "EUR", "Germany", name="Küçük AG", cap=""), summary="")
        yurtdisi.directory(raw=self.dizin(self.sap, dus, kucuk))
        elle, ro = hisse("DE", "ELLE.DE"), hisse("RO", "TLV.RO")
        cache.write("elle:INT:ELLE.DE", 1)
        mdb.ex("UPDATE inst SET meta=json_set(meta,'$.sz',4,'$.sh',1) WHERE sym='INT:KUC.DE'")
        self.assertEqual(self.satir("INT:DUS.DE")["active"], 1)
        yurtdisi.directory(raw=self.dizin(self.sap, kucuk))
        self.assertEqual([self.satir(s)["active"] for s in ("INT:SAP.DE", "INT:DUS.DE", "INT:ELLE.DE", "INT:TLV.RO")], [1, 0, 1, 1])
        self.assertEqual(yurtdisi.profile(self.satir("INT:DUS.DE"))["s"], "Eski tanıtım")
        self.assertEqual({k: self.satir("INT:KUC.DE")["meta"].get(k) for k in ("sz", "sh")}, {"sz": 4, "sh": 1})
        yurtdisi.directory(raw=self.dizin(self.sap, dus, dict(kucuk, market_cap="Small Cap")))
        self.assertEqual(self.satir("INT:DUS.DE")["active"], 1)                                                # geri gelen yeniden etkin
        self.assertEqual({k: self.satir("INT:KUC.DE")["meta"].get(k) for k in ("sz", "sh")}, {"sz": 3, "sh": None})          # dizin sınıfı söyleyince hesaplanan bırakılır

    def test_kopya_isareti_kalkar(self):
        """Yurdundaki hisse dizinden düşerse ABD'deki kâğıt artık kopya değildir: toplamlara girer."""
        hisse("US", "SAP", ad="SAP SE ADR")
        yurtdisi.directory(raw=self.dizin(self.sap, self.adr))
        self.assertEqual(self.satir("US:SAP")["meta"].get("home"), "INT:SAP.DE")
        yurtdisi.directory(raw=self.dizin(self.adr))
        self.assertEqual([self.satir("US:SAP")["meta"].get(k) for k in ("dup", "home")], [None, None])

    def test_yarim_dizin_hicbir_seyi_kapatmaz(self):
        yurtdisi.directory(raw=self.dizin(self.sap))
        for dolgu in (self.dolgu[:3000], []):
            with self.assertRaises(FetchError) as e:
                yurtdisi.directory(raw=self.dizin(self.sap, dolgu=dolgu))
            self.assertIn("beklenenden az şirket", str(e.exception))
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM inst WHERE kind='INT' AND active=0"), 0)


class Adlar(unittest.TestCase):
    def test_sirket_anahtari(self):
        """Aynı şirketin farklı borsalardaki adları tek anahtarda buluşur."""
        for a, b in (("Alphabet Inc. (A)", "Alphabet Inc. (C)"), ("SAP SE", "SAP SE ADR"), ("China Merchants Bank Co., Ltd.", "CHINA MERCHANTS BANK CO LTD"), ("Nestlé S.A.", "Nestle SA"), ("Volkswagen AG", "Volkswagen AG Vz"), ("The Coca-Cola Company", "Coca-Cola Co"), ("Unilever PLC", "Unilever PLC Sponsored ADR"),
                     ("Türk Hava Yolları A.O.", "TÜRK HAVA YOLLARI A.O.")):
            self.assertEqual(yurtdisi.firm(a), yurtdisi.firm(b), (a, b))
        for a, b in (("SAP Aktiengesellschaft", "SAP SE ADR"), ("ABIVAX Société Anonyme", "Abivax SA"), ("Merck Kommanditgesellschaft auf Aktien", "Merck KGaA"), ("Aktiebolaget Volvo", "Volvo AB"), ("Enel Società per Azioni", "Enel SpA")):
            self.assertEqual(yurtdisi.firm(a), yurtdisi.firm(b), (a, b))                                          # şirket türü açık yazılmış
        self.assertNotEqual(yurtdisi.firm("Deutsche Bank AG"), yurtdisi.firm("Deutsche Börse AG"))
        for a, b in (("Ayala Corp.", "Ayala Corp. Non-Voting Perpetual Preferred A Shares 6.3587%"), ("Enbridge Inc", "Enbridge Inc. Preferred Shares (ENB.PF.A)"), ("Meta Platforms, Inc.", "Meta Platforms, Inc. imtiyazlı pay"),
                     ("Value8 NV", "Value8 NV Cumulative Preference Shares"), ("Charter Communications, Inc. (A)", "Charter Communications, Inc. - Series A Cumulative imtiyazlı pay")):
            self.assertEqual(yurtdisi.firm(a), yurtdisi.firm(b), (a, b))                                          # imtiyazlı payın türü addan düşer
        self.assertNotEqual(yurtdisi.firm("Advent Convertible and Income Fund"), yurtdisi.firm("Advent Inc."))
        self.assertEqual([bool(yurtdisi.firm(x)) for x in ("Group", "SE", "Inc.")], [True] * 3)                    # yalnız unvandan oluşan ad boş anahtar vermez

    def test_temiz_ad(self):
        for a, b in (("ABC LTD ORDINARY SHARES", "ABC LTD"), ("EXAMPLE TRADING LTD ORDINARY SHARES", "Example Trading LTD"), ("Siemens Aktiengesellschaft", "Siemens AG"), ("DEUTSCHE BANK AKTIENGESELLSCHAFT", "Deutsche Bank AG"), ("Merck Kommanditgesellschaft auf Aktien", "Merck KGaA"), ("Toyota Motor Corporation", "Toyota Motor Corp."), ("Samsung Electronics Co., Ltd.", "Samsung Electronics Co."),
                     ("AstraZeneca PLC", "AstraZeneca PLC"), ("Volvo AB (publ)", "Volvo AB"), ("Enel S.p.A.", "Enel SpA"), ("Wal-Mart de México, S.A.B. de C.V.", "Wal-Mart de México, SAB"), ("SAP SE", "SAP SE"), ("  Apple   Inc.  ", "Apple Inc."), ("", "")):
            self.assertEqual(yurtdisi.clean(a), b, a)


if __name__ == "__main__":
    unittest.main()

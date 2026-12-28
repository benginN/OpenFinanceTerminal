"""Çekirdek: metin ve sayı, takvim, önbellek, ağ kapısı, veritabanı, zamanlayıcı, taşınabilir kopya."""
import datetime as dt
import gzip
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from bt.core import bus, cache, cal, db, errors, health, http, jobs, pack, paths, req, schema, settings, tr
from bt.core.db import DB, mdb, udb
from bt.core.errors import FetchError, UserError
from tests.sahte import bagli

db.init()


class Metin(unittest.TestCase):
    def test_sayi_eki(self):
        """Yüzdeye gelen ek sayının okunuşuna uyar."""
        xs = "1'i 2'si 3'ü 4'ü 5'i 6'sı 7'si 8'i 9'u 0'ı 10'u 20'si 30'u 40'ı 50'si 60'ı 70'i 80'i 90'ı 100'ü 1.200'ü 1.000'i 5.000.000'u 12,5'i 0,6'sı".split()
        self.assertEqual([tr.suf(x.split("'")[0]) for x in xs], xs)
        self.assertEqual([tr.suf("29", "nden"), tr.suf("3", "nde"), tr.suf("10", "yle"), tr.suf("6", "nden"), tr.suf("8", "yle")], ["29'undan", "3'ünde", "10'uyla", "6'sından", "8'iyle"])

    def test_bozuk_i(self):
        self.assertEqual(tr.harmony("Atak Değışken Fon Sepetı"), "Atak Değişken Fon Sepeti")
        self.assertEqual(tr.harmony("Işık Altın Yapı Kredi Dışı"), "Işık Altın Yapı Kredi Dışı")

    def test_turkce_harf(self):
        self.assertEqual(tr.lower("IĞDIR İSTANBUL"), "ığdır istanbul")
        self.assertEqual(tr.upper("ığdır istanbul"), "IĞDIR İSTANBUL")
        self.assertEqual(tr.fold("  İş   BANKASI Şube "), "is bankasi sube")
        self.assertEqual(tr.title("TÜRK HAVA YOLLARI A.O."), "Türk Hava Yolları A.O.")

    def test_elle_yazilan_sayi(self):
        for x, v in (("1.234,56", 1234.56), ("1,234.56", 1234.56), ("1234.56", 1234.56), ("340.25", 340.25), ("340,25", 340.25), ("1.234", 1234), ("1.234.567", 1234567), ("0.125", 0.125), ("0,125", 0.125), ("-1.500", -1500), ("%12,5", 12.5),
                     ("−3,2", -3.2), ("1.500 TL", 1500), ("$ 12.5", 12.5), (7, 7), (2.5, 2.5), ("", None), ("abc", None), (None, None), (True, None)):
            self.assertEqual(tr.num_in(x), v, x)

    def test_sayi_okuma(self):
        self.assertEqual(tr.num_tr("1.234,56"), 1234.56)
        self.assertEqual(tr.num_tr("%12,3"), 12.3)
        self.assertEqual(tr.num_us("+1,234.5%"), 1234.5)
        self.assertEqual(tr.num_abbr("5.02T"), 5.02e12)
        for bos in ("", "-", "–", None, "N/A", "nan", "inf"):
            self.assertIsNone(tr.num(bos), bos)          # boş değer sıfır olmaz

    def test_tarih(self):
        for s in ("2026-12-24", "24.12.2026", "24/12/2026", "20261224", dt.date(2026, 12, 24)):
            self.assertEqual(tr.ymd(s), 20261224)
        for s in ("2026-13-01", "31.02.2026", "abc"):
            self.assertRaises(ValueError, tr.ymd, s)

    def test_yazim(self):
        self.assertEqual(tr.fmt(1234567.891), "1.234.567,89")
        self.assertEqual(tr.fmt(-0.001), "0,00")         # eksi sıfır yazılmaz
        self.assertEqual(tr.fmt(-2.5, 1), "−2,5")
        self.assertEqual(tr.fmt(None), "–")
        self.assertEqual(tr.big(12_340_000_000), "12,3 mr")


class Takvim(unittest.TestCase):
    def test_gunler(self):
        self.assertTrue(cal.is_trading_day(20261224))
        for d in (20261226, 20261227, 20270101, 20261029, 20260320, 20260527):
            self.assertFalse(cal.is_trading_day(d), d)
        self.assertTrue(cal.is_half_day(20261028))
        self.assertEqual(cal.session(20261028)[1], dt.time(12, 40))
        self.assertEqual(cal.next_trading_day(20261231), 20270104)      # 1 Ocak 2027 cuma
        self.assertEqual(cal.prev_trading_day(20261228), 20261225)

    def test_durum(self):
        t = lambda h, m: dt.datetime(2026, 12, 24, h, m, tzinfo=cal.TZ)
        self.assertEqual([cal.state(t(9, 0)), cal.state(t(10, 0)), cal.state(t(18, 11))], ["acilmadi", "acik", "kapandi"])
        self.assertEqual(cal.state(dt.datetime(2026, 12, 26, 12, 0, tzinfo=cal.TZ)), "tatil")

    def test_beklenen_bulten(self):
        t = lambda h, m: dt.datetime(2026, 12, 24, h, m, tzinfo=cal.TZ)
        self.assertEqual(cal.last_expected_eod(t(18, 20)), 20261223)
        self.assertEqual(cal.last_expected_eod(t(18, 40)), 20261224)
        self.assertEqual(cal.last_expected_eod(dt.datetime(2026, 12, 27, 23, 0, tzinfo=cal.TZ)), 20261225)

    def test_gercek_gun_tabloyu_ezer(self):
        self.assertFalse(cal.is_trading_day(20280226))
        cal.learn([20280226])
        try:
            self.assertTrue(cal.is_trading_day(20280226))
        finally:
            cal._known.clear()

    def test_olaganustu_kapanis(self):
        self.assertFalse(cal.is_trading_day(20230208))                 # deprem: borsa 8–14 Şubat 2023'te kapalıydı
        self.assertEqual(cal.prev_trading_day(20230215), 20230207)
        self.assertTrue(cal.is_trading_day(20220208))
        cal.learn(shut=[20220208])                     # bülten arşivinde kapalı görünen gün
        try:
            self.assertFalse(cal.is_trading_day(20220208))
            self.assertEqual(cal.prev_trading_day(20220209), 20220207)
            cal.learn([20220208])                      # bülten sonradan gelirse o esastır
            self.assertTrue(cal.is_trading_day(20220208))
        finally:
            cal._known.clear(), cal._shut.clear()

    def test_eski_bayramlar(self):
        """Uzun endeks geçmişinde bayram, eksik gün sanılmasın."""
        self.assertEqual([cal.prev_trading_day(d) for d in (19970212, 20000320, 20060116, 20070104, 20140731)], [19970207, 20000310, 20060106, 20061229, 20140725])      # 2000 ve 2006'da arife de kapalıydı
        self.assertEqual([cal.is_trading_day(d) for d in (20080501, 20090501)], [True, False])
        self.assertTrue(cal.is_half_day(20121024))

    def test_15_temmuz_2017den_beri_tatil(self):
        self.assertEqual([cal.is_trading_day(d) for d in (20160715, 20190715)], [True, False])


class Onbellek(unittest.TestCase):
    def setUp(self):
        cache.drop("t:")

    def test_hata_eskiyi_ezmez(self):
        cache.write("t:a", {"x": 1}, "kaynak", "2026-12-24")
        mdb.ex("UPDATE kv SET fetched=fetched-9999 WHERE k='t:a'")

        def patla():
            raise FetchError(errors.TRANSIENT, "bağlantı yok")
        v, m = cache.get("t:a", 60, patla, swr=False)
        self.assertEqual(v, {"x": 1})
        self.assertEqual(m["status"], "stale")
        self.assertTrue(m["note"])
        self.assertEqual(cache.read("t:a")[0], {"x": 1})

    def test_hic_yoksa_hata_gorunur(self):
        def patla():
            raise FetchError(errors.BLOCKED)
        self.assertRaises(FetchError, cache.get, "t:yok", 60, patla)

    def test_gelecekte_yazilmis_deger_taze_sayilmaz(self):
        self.addCleanup(cache.drop, "t:saat")
        cache.write("t:saat", "eski")
        mdb.ex("UPDATE kv SET fetched=? WHERE k='t:saat'", time.time() + 30 * 86400)          # saat bir ay ileriyken yazılmış
        self.assertEqual(cache.get("t:saat", 60, lambda: "yeni", swr=False)[0], "yeni")

    def test_tek_ucus(self):
        n = []

        def yavas():
            n.append(1)
            time.sleep(0.15)
            return 7
        out = []
        ts = [threading.Thread(target=lambda: out.append(cache.get("t:tek", 60, yavas)[0])) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((out, len(n)), ([7] * 8, 1))

    def test_eski_gecici_degerler_silinir(self):
        self.addCleanup(cache.drop, "eurobond:t:")
        for k in ("gip:t:eski", "gip:t:yeni", "eurobond:t:eski"):
            cache.write(k, 1)
        mdb.ex("UPDATE kv SET fetched=fetched-40*86400 WHERE k LIKE '%:t:eski'")
        self.assertEqual(cache.prune(), 1)
        self.assertEqual([bool(cache.read(k)) for k in ("gip:t:eski", "gip:t:yeni", "eurobond:t:eski")], [False, True, True])

    def test_eskiyi_ver_arkada_yenile(self):
        cache.write("t:swr", 1)
        mdb.ex("UPDATE kv SET fetched=fetched-500 WHERE k='t:swr'")
        v, m = cache.get("t:swr", 60, lambda: 2)
        self.assertEqual((v, m["refreshing"]), (1, True))
        for _ in range(40):
            if cache.read("t:swr")[0] == 2:
                break
            time.sleep(0.05)
        self.assertEqual(cache.get("t:swr", 60, lambda: 3)[0], 2)


class Istek(unittest.TestCase):
    """Ekran isteği kaynağı sınırlı süre bekler; iş arkada biter ve haberi yayılır."""

    def setUp(self):
        req.forget()
        cache.drop("t:")
        self.q = bus.subscribe()

    def tearDown(self):
        bus.unsubscribe(self.q)

    def _haber(self, key, sn=3):
        son = time.time() + sn
        while time.time() < son:
            try:
                ev, d = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if ev == "fresh" and d["key"] == key:
                return d["new"]
        return None

    def test_ekran_beklemez_haber_gelir(self):
        kapi, n = threading.Event(), []

        def is_():
            n.append(1)
            kapi.wait(5)
        with req.screen() as r:
            t = time.monotonic()
            self.assertFalse(req.run("t:1", is_))
            self.assertFalse(req.run("t:1", is_), "aynı iş ikinci kez başlatılmamalı")
            self.assertLess(time.monotonic() - t, 0.3)
            self.assertEqual(r.wait, {"t:1"})
        kapi.set()
        self.assertTrue(self._haber("t:1"))
        self.assertEqual(len(n), 1)
        with req.screen() as r:                      # yeni bitmiş iş hemen yinelenmez
            self.assertTrue(req.run("t:1", is_))
            self.assertEqual((len(n), r.wait), (1, set()))

    def test_uzun_is_ilerledikce_haber_verir(self):
        """Süren iş her adımda onu bekleyen ekranı yeniler; ekranın başlatmadığı hesap ses çıkarmaz."""
        kapi = threading.Event()

        def is_():
            req.step()
            kapi.wait(5)
        with req.screen():
            self.assertFalse(req.run("t:adim", is_))
        self.assertTrue(self._haber("t:adim"))
        self.assertTrue(req.busy("t:adim"))
        kapi.set()
        self.assertTrue(self._haber("t:adim"))
        req.step()
        self.assertTrue(self.q.empty())

    def test_sinirli_bekleme(self):
        kapi = threading.Event()
        with req.screen():
            t = time.monotonic()
            self.assertRaises(errors.Slow, req.run, "t:2", lambda: kapi.wait(5), 0.2)
            self.assertLess(time.monotonic() - t, 1)
        kapi.set()
        self.assertTrue(self._haber("t:2"))

    def test_toplam_sure(self):
        """Birbiri ardına bekleyen işler isteğin toplam süresini aşamaz."""
        kapi = threading.Event()
        t = time.monotonic()
        with req.screen(0.4):
            for i in range(5):
                self.assertRaises(errors.Slow, req.run, f"t:s{i}", lambda: kapi.wait(5), 0.3)
        self.assertLess(time.monotonic() - t, 1.2)
        kapi.set()

    def test_ayni_is_bir_istekte_iki_kez_beklenmez(self):
        """Getiri tablosunun dolar ve altın satırları aynı kur geçmişini ister: ilk açılışta her biri ayrı ayrı beklerdi."""
        kapi, t = threading.Event(), time.monotonic()
        with req.screen():
            for _ in range(4):
                self.assertRaises(errors.Slow, req.run, "t:iki", lambda: kapi.wait(5), 0.3)
        self.assertLess(time.monotonic() - t, 0.9)
        kapi.set()
        with req.screen():                                   # beklemeden başlatılan iş, sonra gerçekten gerekince beklenir
            self.assertFalse(req.run("t:on", lambda: time.sleep(0.2)))
            self.assertTrue(req.run("t:on", lambda: None, 3))

    def test_yardimci_veri_kisa_beklenir(self):
        kapi = threading.Event()
        with req.screen() as r:
            t = time.monotonic()
            with req.brief(0.2):
                self.assertRaises(errors.Slow, req.run, "t:kisa", lambda: kapi.wait(5), 9)
            self.assertLess(time.monotonic() - t, 1)
            self.assertGreater(req.left(), 20)
            self.assertEqual(r.wait, {"t:kisa"})             # gelince ekran yenilenecek
        kapi.set()
        with req.brief(0.2):
            self.assertIsNone(req.left())                    # ekran dışında sınır yok

    def test_olmayan_is_hemen_yinelenmez(self):
        n = []

        def patla():
            n.append(1)
            raise FetchError(errors.TRANSIENT, "yok")
        for _ in range(3):
            self.assertRaises(FetchError, req.run, "t:3", patla, 1.0)
            self.assertFalse(req.run("t:3", patla))
        self.assertEqual(len(n), 1)
        self.assertRaises(FetchError, req.run, "t:3", patla, 1.0, 0)           # again=0: zorla
        self.assertEqual(len(n), 2)

    def test_bosuna_bekleyene_hata_da_haber_verilir(self):
        kapi = threading.Event()

        def patla():
            kapi.wait(5)
            raise FetchError(errors.TRANSIENT, "yok")
        with req.screen():
            self.assertRaises(errors.Slow, req.run, "t:4", patla, 0.1)
        kapi.set()
        self.assertTrue(self._haber("t:4"))

    def test_yeni_bir_sey_yoksa_ekran_yenilenmez(self):
        kapi = threading.Event()

        def is_():
            kapi.wait(5)
            return False
        with req.screen():
            req.run("t:5", is_)
        kapi.set()
        self.assertIs(self._haber("t:5"), False)

    def test_arkada_olmayan_is(self):
        """Elinde veri olan ekran, yenisi inemedi diye yenilenmez; bekleme işareti kalkar."""
        kapi = threading.Event()

        def patla():
            kapi.wait(5)
            raise FetchError(errors.TRANSIENT, "yok")
        with req.screen() as r:
            self.assertFalse(req.run("t:7", patla))
            self.assertEqual(r.wait, {"t:7"})
        kapi.set()
        self.assertIs(self._haber("t:7"), False)

    def test_ekran_disinda_yerinde_calisir(self):
        kim = []
        self.assertTrue(req.run("t:6", lambda: kim.append(threading.current_thread())))
        self.assertIs(kim[0], threading.current_thread())

    def test_eksik_veriyle_hesap_saklanmaz(self):
        var = []

        def hesap():
            if not var:
                req.gap("TLREF")
            return {"x": len(var)}
        for _ in range(2):
            with req.collect() as g:
                self.assertEqual(cache.get("t:h", 3600, hesap)[0], {"x": 0})
            self.assertEqual(g, ["TLREF"])
        self.assertIsNone(cache.read("t:h"))
        var.append(1)
        cache.drop("t:h")
        with req.collect() as g:
            self.assertEqual(cache.get("t:h", 3600, hesap)[0], {"x": 1})
        self.assertEqual(g, [])
        self.assertEqual(cache.read("t:h")[0], {"x": 1})

    def test_etiketli_hesap(self):
        n = []

        def hesap():
            n.append(1)
            return len(n)
        self.assertEqual([cache.keep("t:k", "24:a", hesap) for _ in range(3)], [1, 1, 1])
        self.assertEqual(cache.keep("t:k", "25:a", hesap), 2)

    def test_etiketli_hesap_silinince_yeniden_yapilir(self):
        """Veri güncellenince önbellek silinir; hemen ardından açılan ekran hesabı yeniden başlatır."""
        n = []

        def hesap():
            n.append(1)
            return len(n)
        for i in (1, 2):
            with req.screen() as r:
                for _ in range(100):
                    v = cache.keep("t:s", "24", hesap, wait=0)
                    if v is not None:
                        break
                    time.sleep(0.02)
            self.assertEqual((v, len(n)), (i, i))
            cache.drop("t:s")

    def test_arkadaki_hesap_kaynagi_beklemez(self):
        """Ekranın arkada başlattığı hesap, bayat yardımcı verisini tazelenmesini beklemeden kullanır."""
        kapi, sure = threading.Event(), []

        def hesap():
            t = time.monotonic()
            req.run("t:yardimci", lambda: kapi.wait(5))
            sure.append(time.monotonic() - t)
            return 1
        with req.screen():
            req.run("t:hesap", hesap, wait=3)
        kapi.set()
        self.assertLess(sure[0], 0.5)

    def test_birlikte_sure_ve_eksik_tasinir(self):
        def f(x):
            req.gap(f"g{x}")
            return req.left()
        with req.screen(5), req.collect() as g:
            v = req.each(f, range(4))
        self.assertTrue(all(0 < x <= 5 for x in v))
        self.assertEqual(sorted(g), ["g0", "g1", "g2", "g3"])


class _Sunucu(BaseHTTPRequestHandler):
    n = {}

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.split("?")[0]
        _Sunucu.n[p] = _Sunucu.n.get(p, 0) + 1
        code, body, h = 200, b'{"a": 1}', {"Content-Type": "application/json"}
        if p == "/html":
            body = b"<!DOCTYPE html><html><body>Bakim calismasi</body></html>"
        elif p == "/duvar":
            body = b"<html><title>Just a moment...</title></html>"
        elif p == "/hiz":
            code, body, h = 429, b"", {"Retry-After": "120"}
        elif p == "/yok":
            code, body = 404, b""
        elif p == "/bos":
            body = b""
        elif p == "/bes":
            code, body = 500, b"x"
        elif p == "/bir-kez" and _Sunucu.n[p] == 1:
            code, body = 503, b"x"
        elif p == "/yarim":                                   # söylediğinden kısa gönderip kapatır
            self.send_response(200)
            self.send_header("Content-Length", "5000")
            self.end_headers()
            self.wfile.write(b'[1, 2]')
            self.close_connection = True
            return
        elif p == "/damla":                                   # hiç durmadan ama çok yavaş gönderir
            self.send_response(200)
            self.send_header("Content-Length", "100000")
            self.end_headers()
            try:
                for _ in range(400):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.02)
            except OSError:
                pass
            return
        elif p == "/gz":
            body, h = gzip.compress(b'{"g": "\xc4\xb0"}'), {"Content-Encoding": "gzip"}
        self.send_response(code)
        for k, v in h.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Ag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Sunucu)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        http.HOSTS["127.0.0.1"] = http.Host(gap=0, conc=4, timeout=5)
        os.environ.pop("BT_OFFLINE", None)

    @classmethod
    def tearDownClass(cls):
        os.environ["BT_OFFLINE"] = "1"
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        http.breaker.reset()
        _Sunucu.n.clear()

    def al(self, p, **kw):
        kw.setdefault("expect", "json")
        kw.setdefault("retries", 0)
        return http.fetch("test", self.base + p, **kw)

    def tur(self, p, **kw):
        with self.assertRaises(FetchError) as c:
            self.al(p, **kw)
        return c.exception.kind

    def test_iyi_yanit(self):
        self.assertEqual(self.al("/ok").json(), {"a": 1})
        self.assertEqual(self.al("/gz").json(), {"g": "İ"})

    def test_200_yetmez(self):
        self.assertEqual(self.tur("/html"), errors.CONTRACT)      # JSON yerine sayfa
        self.assertEqual(self.tur("/bos"), errors.EMPTY)
        self.assertEqual(self.tur("/duvar"), errors.BLOCKED)      # bot duvarı
        self.assertEqual(self.tur("/ok"), errors.OPEN)            # engelleyen sunucuya ısrar edilmez

    def test_kayit_yok_sunucuyu_suclamaz(self):
        for _ in range(8):
            self.assertEqual(self.tur("/yok"), errors.NOTFOUND)
        self.assertEqual(self.al("/ok").status, 200)

    def test_hiz_siniri_sunucuyu_dinlendirir(self):
        self.assertEqual(self.tur("/hiz"), errors.RATE)
        self.assertEqual(self.tur("/ok"), errors.OPEN)
        self.assertNotIn("/ok", _Sunucu.n)                        # istek hiç gitmedi

    def test_devre_acilir_ve_kaliciligi(self):
        for _ in range(http.Breaker.LIMIT):
            self.assertEqual(self.tur("/bes"), errors.TRANSIENT)
        self.assertEqual(self.tur("/bes"), errors.OPEN)
        self.assertEqual(_Sunucu.n["/bes"], http.Breaker.LIMIT)
        yeni = http.Breaker()                                     # program yeniden açılsa da hatırlar
        self.assertRaises(FetchError, yeni.check, "127.0.0.1")

    def test_yarim_yanit_tam_sayilmaz(self):
        with self.assertRaises(FetchError) as c:
            self.al("/yarim")
        self.assertEqual(c.exception.kind, errors.TRANSIENT)
        self.assertIn("yarım kaldı", c.exception.message())

    def test_damla_damla_yanit_sonsuza_dek_beklenmez(self):
        t = time.time()
        with self.assertRaises(FetchError) as c:
            self.al("/damla", timeout=0.2)
        self.assertLess(time.time() - t, 3)
        self.assertIn("çok yavaş", c.exception.message())

    def test_saat_geri_alininca_sunucu_dinlenmede_kalmaz(self):
        self.tur("/hiz")
        self.assertEqual(self.tur("/ok"), errors.OPEN)
        http.breaker.s["127.0.0.1"]["open_until"] = time.time() + 90 * 86400        # saat üç ay ileriyken yazılmış gibi
        self.assertEqual(self.al("/ok").json(), {"a": 1})

    def test_gecici_hatada_yeniden_dener(self):
        self.assertEqual(self.al("/bir-kez", retries=1).status, 200)
        self.assertEqual(_Sunucu.n["/bir-kez"], 2)

    def test_cevrimdisi(self):
        os.environ["BT_OFFLINE"] = "1"
        try:
            self.assertEqual(self.tur("/ok"), errors.OPEN)
            self.assertNotIn("/ok", _Sunucu.n)
            with self.assertRaises(errors.Offline) as e:
                self.al("/ok")
            self.assertIn("Çevrimdışı kip", e.exception.message())        # "kaynak dinlendiriliyor" demesin
        finally:
            os.environ.pop("BT_OFFLINE")


class Veritabani(unittest.TestCase):
    def test_islem_butun(self):
        mdb.ex("DELETE FROM obs WHERE id='t'")
        with self.assertRaises(ZeroDivisionError):
            with mdb.tx() as c:
                c.execute("INSERT INTO obs VALUES('t',1,1)")
                1 / 0
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM obs WHERE id='t'"), 0)

    def test_bozuk_kisisel_dosya_yedekten_doner(self):
        f = paths.DATA / "deneme-user.db"
        d = DB(f, schema.USER, precious=True)
        d.init()
        d.ex("INSERT INTO notes(body) VALUES('önemli not')")
        d.snapshot(paths.BACKUP / "user-20261224.db")
        d.close()
        b = bytearray(f.read_bytes())
        b[0:200] = b"x" * 200
        f.write_bytes(bytes(b))
        d = DB(f, schema.USER, precious=True)
        d.init()
        self.assertEqual(d.val("SELECT body FROM notes"), "önemli not")
        self.assertIn("yedeğinden", d.recovered)
        self.assertTrue(list(paths.DATA.glob("deneme-user.db.bozuk-*")))      # bozuk dosya silinmedi
        d.close()
        (paths.BACKUP / "user-20261224.db").unlink()

    def test_bozuk_piyasa_dosyasi_acilisi_engellemez(self):
        f = paths.DATA / "deneme-market.db"
        f.write_bytes(b"bozuk" * 5000)
        d = DB(f, schema.MARKET, precious=False)
        d.init()
        self.assertEqual(d.val("SELECT COUNT(*) FROM bars"), 0)
        d.close()

    def test_yeni_surum_dosyasi_acilmaz(self):
        f = paths.DATA / "deneme-yeni.db"
        f.unlink(missing_ok=True)
        d = DB(f, schema.USER, precious=True)
        d.init()
        d.conn.execute("PRAGMA user_version=99")
        d.close()
        self.assertRaises(RuntimeError, DB(f, schema.USER, precious=True).init)

    def test_geri_yukleme(self):
        udb.ex("DELETE FROM notes")
        udb.ex("INSERT INTO notes(body) VALUES('eski')")
        y = paths.BACKUP / "user-20261201.db"
        udb.snapshot(y)
        udb.ex("UPDATE notes SET body='yeni'")
        once = udb.restore(y)
        self.assertEqual(udb.val("SELECT body FROM notes"), "eski")
        udb.restore(once)                                  # vazgeçildi: geri yükleme öncesine dönüş de çalışmalı
        self.assertEqual(udb.val("SELECT body FROM notes"), "yeni")
        self.assertEqual(db.daily_backups(), [y])          # geri yükleme öncesi kopyalar günlük yedek sayılmaz
        udb.ex("DELETE FROM notes")
        for f in paths.BACKUP.glob("user-*.db"):
            f.unlink()

    def test_bozuk_yedek_geri_yuklenmez(self):
        udb.ex("DELETE FROM notes")
        udb.ex("INSERT INTO notes(body) VALUES('dursun')")
        y = paths.BACKUP / "user-20261202.db"
        y.write_bytes(b"bozuk" * 3000)
        self.assertRaises(UserError, udb.restore, y)
        self.assertEqual(udb.val("SELECT body FROM notes"), "dursun")
        udb.ex("DELETE FROM notes")
        y.unlink()

    def test_bozuk_dosyada_saglam_yedek_secilir(self):
        f = paths.DATA / "deneme-iki.db"
        d = DB(f, schema.USER, precious=True)
        d.init()
        d.ex("INSERT INTO notes(body) VALUES('sağlam')")
        d.snapshot(paths.BACKUP / "user-20261220.db")
        d.close()
        (paths.BACKUP / "user-20261223.db").write_bytes(b"bozuk" * 3000)
        f.write_bytes(b"bozuk" * 3000)
        d = DB(f, schema.USER, precious=True)
        d.init()
        self.assertEqual(d.val("SELECT body FROM notes"), "sağlam")
        d.close()
        for x in paths.BACKUP.glob("user-*.db"):
            x.unlink()

    def test_ayar(self):
        settings.set("evds_key", "gizli")
        self.assertEqual(settings.public()["evds_key"], "•••")
        settings.set("evds_key", "")
        self.assertRaises(KeyError, settings.set, "olmayan", 1)


class Zamanlayici(unittest.TestCase):
    def bekle(self, f, s=6):
        t = time.time() + s
        while time.time() < t:
            if f():
                return True
            time.sleep(0.03)
        return False

    def test_calisir_hata_yazar_kacani_tamamlar(self):
        mdb.ex("DELETE FROM jobs")
        s = jobs.Scheduler()
        n = {"iyi": 0, "kotu": 0}

        def iyi(c):
            n["iyi"] += 1
            c.step(1, 2, "yarı")
            return "oldu"

        def kotu(c):
            n["kotu"] += 1
            raise ValueError("bozuk satır")
        s.add(jobs.Job("iyi", "İyi", iyi, every=3600), jobs.Job("kotu", "Kötü", kotu, every=3600, retry=900))
        mdb.ex("INSERT INTO jobs(name,status,next_run) VALUES('iyi','çalışıyor',9e12)")       # yarıda kalmış
        s.start()
        self.assertTrue(self.bekle(lambda: all(x["last_end"] for x in s.status())))
        st = {x["name"]: x for x in s.status()}
        self.assertEqual((st["iyi"]["status"], st["iyi"]["msg"], n["iyi"]), ("tamam", "oldu", 1))
        self.assertEqual((st["kotu"]["status"], st["kotu"]["fails"], st["kotu"]["last_ok"]), ("hata", 1, None))
        self.assertAlmostEqual(st["kotu"]["next_run"] - time.time(), 900, delta=10)
        s.shutdown()

    def test_kayit_okunurken_biten_is_yeniden_baslamaz(self):
        mdb.ex("DELETE FROM jobs")
        s = jobs.Scheduler()
        n = []
        basladi, bitsin = threading.Event(), threading.Event()

        def kisa(c):
            n.append(1)
            basladi.set()
            bitsin.wait(3)
        s.add(jobs.Job("kisa", "Kısa", kisa, every=3600))
        oku = mdb.tuples

        def yavas(q, *a):
            r = oku(q, *a)
            if "next_run FROM jobs" in q and n:       # iş sürerken okundu; kayıt dönmeden iş biter
                bitsin.set()
                self.bekle(lambda: not s.jobs["kisa"].running)
            return r
        with mock.patch.object(mdb, "tuples", yavas):
            s.start()
            self.assertTrue(basladi.wait(3))
            s.wake.set()
            self.assertTrue(self.bekle(lambda: s.status()[0]["last_end"]))
            time.sleep(0.2)
        s.shutdown()
        self.assertEqual(len(n), 1)

    def test_ayni_is_ust_uste_binmez_ve_kapanis_durdurur(self):
        s = jobs.Scheduler()
        acik = threading.Event()

        def uzun(c):
            acik.set()
            for i in range(1000):
                c.step(i, 1000)
                c.sleep(0.02)
        s.add(jobs.Job("uzun", "Uzun", uzun, every=60))
        self.assertTrue(s.trigger("uzun"))
        acik.wait(3)
        self.assertFalse(s.trigger("uzun"))
        t = time.time()
        s.shutdown()
        self.assertLess(time.time() - t, 3)
        self.assertEqual(mdb.val("SELECT status FROM jobs WHERE name='uzun'"), "yarıda kaldı")
        self.assertEqual(mdb.val("SELECT next_run FROM jobs WHERE name='uzun'"), 0)       # açılışta sürer

    def test_uzun_indirmeler_fiyatlari_bekletmez(self):
        """İlk yüklemede VİOP, tahvil ve endeks geçmişi dakikalarca iner; kotasyon, KAP ve alarm işleri o sırada da koşar."""
        mdb.ex("DELETE FROM jobs")
        s, kapi, n = jobs.Scheduler(), threading.Event(), []
        s.add(*(jobs.Job(f"uzun{i}", "Uzun", lambda c: str(kapi.wait(10)), every=60, prio=6) for i in range(9)), jobs.Job("fiyat", "Fiyat", lambda c: n.append(1), every=60, prio=2))
        for ad in s.jobs:
            s.trigger(ad)
        self.assertTrue(self.bekle(lambda: n))
        kapi.set()
        s.shutdown()

    def test_bitmeyen_is_kendi_araligiyla_surer(self):
        mdb.ex("DELETE FROM jobs")
        s = jobs.Scheduler()

        def parca(c):
            c.again(1500)
            return "60 gün, 40 gün kaldı"
        s.add(jobs.Job("parca", "Parça", parca, every=86400))
        s.start()
        self.assertTrue(self.bekle(lambda: s.status()[0]["last_end"]))
        self.assertAlmostEqual(s.status()[0]["next_run"] - time.time(), 1500, delta=10)
        s.shutdown()

    def test_depo_yazilamazken_isler_durmadan_donmez(self):
        mdb.ex("DELETE FROM jobs")
        s, n, yaz, oku = jobs.Scheduler(), [], mdb.ex, mdb.tuples
        s.add(jobs.Job("a", "A", lambda c: n.append(1), every=3600))

        def bozuk(q, *a):
            if q.lstrip().startswith("UPDATE jobs SET last_end"):
                raise sqlite3.OperationalError("disk I/O error")
            return yaz(q, *a)
        with mock.patch.object(mdb, "ex", bozuk), self.assertLogs(level="ERROR"):
            s.start()
            time.sleep(0.6)
            s.shutdown()
        self.assertEqual(len(n), 1)

        s, n = jobs.Scheduler(), []

        def okunmaz(q, *a):
            if "next_run FROM jobs" in q or "next_run END FROM jobs" in q:
                n.append(1)
                s.wake.set()                                  # aynı anda biten başka işler
                raise sqlite3.OperationalError("no such table: jobs")
            return oku(q, *a)
        with mock.patch.object(mdb, "tuples", okunmaz), self.assertLogs(level="ERROR"):
            s.start()
            time.sleep(0.6)
            s.shutdown()
        self.assertEqual(len(n), 1)

    def test_kapatilan_kaynaga_gidilmez(self):
        bagli(self)
        self.addCleanup(settings.set, "kapali", "")
        self.assertIn("yahoo", [g for g, _, _ in health.groups()])
        self.assertEqual(dict((g, n) for g, n, _ in health.groups())["isy"], "İş Yatırım")
        settings.set("kapali", "yahoo isy")
        once = mdb.tuples("SELECT * FROM health ORDER BY src")
        with mock.patch.object(http, "_urllib", side_effect=AssertionError("istek atıldı")):
            for k in ("yahoo", "isy.fin", "isy.quote"):
                with self.assertRaises(errors.Off) as e:
                    http.fetch(k, "https://ornek.invalid/x")
                self.assertIn("ayarlardan kapalı", e.exception.message())
        self.assertEqual(mdb.tuples("SELECT * FROM health ORDER BY src"), once)          # kapalı kaynak bozuk sayılmaz
        self.assertFalse(health.closed("cnbc.quote"))

        mdb.ex("DELETE FROM jobs")
        s = jobs.Scheduler()
        s.add(jobs.Job("y", "Y", lambda c: http.fetch("yahoo", "https://ornek.invalid/x"), every=3600))
        s.start()
        self.assertTrue(self.bekle(lambda: s.status()[0]["last_end"]))
        s.shutdown()
        self.assertEqual((s.status()[0]["status"], s.status()[0]["fails"]), ("kapalı", 0))

    def test_gunluk_saat(self):
        j = jobs.Job("g", "G", None, at="18:45", trading_only=True)
        cuma = dt.datetime(2026, 12, 25, 19, 0, tzinfo=cal.TZ).timestamp()
        self.assertEqual(dt.datetime.fromtimestamp(j.next_after(cuma, True), cal.TZ).strftime("%Y%m%d %H:%M"), "20261228 18:45")


class GercekVeri(unittest.TestCase):
    """Test, hangi yoldan çalıştırılırsa çalıştırılsın gerçek veri klasörünü açamaz."""

    def test_korunur(self):
        temiz = {k: v for k, v in os.environ.items() if not k.startswith("BT_")}
        yol = lambda bas, **e: subprocess.run([sys.executable, "-c", bas + "from bt.core import paths; print(paths.DATA)"], cwd=str(paths.ROOT), env=dict(temiz, **e), capture_output=True, text=True).stdout.strip()
        self.assertEqual(Path(yol("")), paths.REAL)
        self.assertIn("bt-test-", yol("import unittest; "))
        self.assertIn("bt-test-", yol("import unittest; ", BT_DATA_DIR=str(paths.REAL)))


class VeriKilidi(unittest.TestCase):
    """Aynı klasörü kullanan iki programdan yalnız biri veri toplar."""

    def test_tek_toplayici_ve_olunce_birakir(self):
        kod = "import sys; from bt.core import paths; paths.ensure(); print(int(paths.claim()), paths.ident(), flush=True); sys.stdin.read()"
        ac = lambda d: subprocess.Popen([sys.executable, "-c", kod], cwd=str(paths.ROOT), env=dict(os.environ, BT_DATA_DIR=d), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            ilk = ac(a)
            r1 = ilk.stdout.readline().split()
            ikinci, baska = ac(a), ac(b)
            r2, r3 = ikinci.stdout.readline().split(), baska.stdout.readline().split()
            ilk.communicate("")
            sonra = ac(a)
            r4 = sonra.stdout.readline().split()
            for p in (ikinci, baska, sonra):
                p.communicate("")
        self.assertEqual([r[0] for r in (r1, r2, r3, r4)], ["1", "0", "1", "1"])
        self.assertEqual(r1[1], r2[1])                       # aynı klasör aynı kimlik, başka klasör başka
        self.assertNotEqual(r1[1], r3[1])


class Kopya(unittest.TestCase):
    def test_kopya_tutarli(self):
        udb.ex("DELETE FROM notes")
        udb.ex("INSERT INTO notes(body) VALUES('taşınacak')")
        out = paths.DATA / "cikti"
        out.mkdir(exist_ok=True)
        p = pack.build(True, True, out)
        with zipfile.ZipFile(p) as z:
            ad = z.namelist()
            self.assertIsNone(z.testzip())
            for f in ("start.command", "start.bat", "bt/__main__.py", "web/index.html", "config/dunya.csv", "data/market.db", "data/user.db"):
                self.assertIn("openfinanceterminal/" + f, ad)
            self.assertFalse([x for x in ad if "__pycache__" in x or "/.git/" in x])
            self.assertTrue(z.getinfo("openfinanceterminal/start.sh").external_attr >> 16 & 0o100)      # çalıştırma izni korunur
            z.extract("openfinanceterminal/data/user.db", out)
        d = DB(out / "openfinanceterminal/data/user.db", schema.USER, precious=True)
        d.init()
        self.assertEqual(d.val("SELECT body FROM notes"), "taşınacak")
        d.close()
        p2 = pack.build(False, False, out)
        with zipfile.ZipFile(p2) as z:
            self.assertFalse([x for x in z.namelist() if "/data/" in x])
        udb.ex("DELETE FROM notes")


if __name__ == "__main__":
    unittest.main()

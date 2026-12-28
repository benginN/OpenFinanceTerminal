"""Dayanıklılık: bozulan, silinen, erişilemeyen dosyalar; eksik gelen kaynak; ağdan erişim anahtarı."""
import http.client
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import bus, cache, cal, db, errors, http as chttp, net, pack, paths, req, schema, settings
from bt.core.db import DB, mdb
from bt.core.errors import DbBlocked, FetchError, NewerData
from bt.fn import sirket, strateji
from bt.jobs import ingest
from bt.model import bars, durum, fin, inst, pf, uzun
from bt.server import api, http as shttp  # noqa: F401
from bt.sources import kap

db.init()
fn.load_all()


class Dosya(unittest.TestCase):
    """Kişisel kayıt hiçbir durumda sessizce sıfırdan başlamaz; geçici erişim hatası sağlam dosyayı kenara aldırmaz."""

    def setUp(self):
        self.addCleanup(self.sil)                    # en son çalışır: Windows açık dosyayı silmez
        self.f = paths.DATA / "dosya-user.db"
        self.d = DB(self.f, schema.USER, precious=True)
        self.addCleanup(self.d.close)
        self.d.init()
        self.d.ex("INSERT INTO notes(body) VALUES('önemli')")

    def sil(self):
        for x in list(paths.BACKUP.glob("user-*.db")) + list(paths.DATA.glob("dosya-*")):
            x.unlink()

    def ac(self, tur=schema.USER, precious=True, f=None):
        d = DB(f or self.f, tur, precious=precious)
        d.init()
        self.addCleanup(d.close)
        return d

    def yedekle(self, gun=20261224):
        self.d.snapshot(paths.BACKUP / f"user-{gun}.db")
        self.d.close()

    def test_bos_dosya_yedekten_doner(self):
        self.yedekle()
        self.f.write_bytes(b"")
        d = self.ac()
        self.assertEqual(d.val("SELECT body FROM notes"), "önemli")
        self.assertIn("yedeğinden dönüldü", d.recovered)

    def test_silinmis_dosya_yedekten_doner(self):
        self.yedekle()
        self.f.unlink()
        self.assertEqual(self.ac().val("SELECT body FROM notes"), "önemli")

    def test_ilk_acilista_uyari_yok(self):
        d = self.ac(f=paths.DATA / "dosya-ilk.db")
        self.assertEqual((d.recovered, d.val("SELECT COUNT(*) FROM notes")), ("", 0))

    @unittest.skipIf(os.name == "nt" or hasattr(os, "geteuid") and os.geteuid() == 0, "izin denetimi yapılamıyor")
    def test_izin_hatasi_bozulma_sayilmaz(self):
        self.yedekle()
        os.chmod(self.f, 0)
        try:
            with self.assertRaises(DbBlocked) as c:
                self.ac()
            self.assertIn("izinler", str(c.exception))
        finally:
            os.chmod(self.f, stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(list(paths.DATA.glob("dosya-*bozuk*")), [])                    # sağlam dosyaya dokunulmadı
        self.assertEqual(self.ac().val("SELECT body FROM notes"), "önemli")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "izin denetimi yapılamıyor")
    def test_salt_okunur_dosya_acilista_soylenir(self):
        self.d.close()
        os.chmod(self.f, stat.S_IRUSR)                                                    # salt okunur diskten kopyalanan dosya
        try:
            with self.assertRaises(DbBlocked) as c:
                self.ac()
            self.assertIn("salt okunur", str(c.exception))
        finally:
            os.chmod(self.f, stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(self.ac().val("SELECT body FROM notes"), "önemli")

    def test_gelecekteki_yedek_en_yeni_sayilmaz(self):
        self.d.snapshot(paths.BACKUP / "user-20991231.db")                               # saat ileriyken alınmış, eski içerik
        self.d.ex("UPDATE notes SET body='son hâli'")
        self.yedekle()
        self.f.unlink()
        self.assertEqual(self.ac().val("SELECT body FROM notes"), "son hâli")

    def test_yedekler_aylik_ve_en_dolu_saklanir(self):
        bos = paths.DATA / "dosya-bos.db"
        self.ac(f=bos).close()
        for g in list(range(20261001, 20261032)) + list(range(20261101, 20261131)) + list(range(20261201, 20261225)):
            (paths.BACKUP / f"user-{g}.db").write_bytes(bos.read_bytes())
        self.d.snapshot(paths.BACKUP / "user-20261010.db")                               # kayıtlar 11 Ekim'de yanlışlıkla silinmiş gibi
        db.prune_backups()
        ad = sorted(p.name[5:13] for p in db.daily_backups())
        self.assertEqual(ad, ["20261001", "20261010", "20261101", "20261201"] + [str(g) for g in range(20261211, 20261225)])

    def test_gecisten_once_kopya_alinir(self):
        self.d.close()
        d = DB(self.f, schema.USER + ["DELETE FROM notes"], precious=True)
        d.init()
        self.addCleanup(d.close)
        self.assertEqual(d.val("SELECT COUNT(*) FROM notes"), 0)
        y = list(paths.BACKUP.glob(f"user-sema{len(schema.USER)}-*.db"))
        self.assertEqual(len(y), 1)
        c = sqlite3.connect(str(y[0]))
        self.assertEqual(c.execute("SELECT body FROM notes").fetchone()[0], "önemli")
        c.close()

    def test_yeni_surum_dosyasi_okunur_iletiyle_durur(self):
        self.d.ex("PRAGMA user_version=99")
        self.d.close()
        with self.assertRaises(NewerData) as c:
            self.ac()
        self.assertIn("daha yeni", str(c.exception))

    def test_dolu_disk_asil_hatayi_gosterir(self):
        self.d.conn.execute("PRAGMA max_page_count=1")
        with self.assertRaises(sqlite3.OperationalError) as c:
            self.d.many("INSERT INTO notes(body) VALUES(?)", [("x" * 5000,) for _ in range(500)])
        self.assertIn("full", str(c.exception))                                           # "cannot rollback" değil
        self.d.conn.execute("PRAGMA max_page_count=1000000")
        self.assertEqual(self.d.val("SELECT COUNT(*) FROM notes"), 1)


class PiyasaDeposu(unittest.TestCase):
    """Ortasından bozulan depo: okunabilen satırlar yeni dosyaya taşınır."""

    def setUp(self):
        self.addCleanup(self.sil)

    def sil(self):
        for x in paths.DATA.glob("depo-*"):
            x.unlink()

    def depo(self):
        d = DB(paths.DATA / "depo-market.db", schema.MARKET, precious=False)
        self.addCleanup(d.close)
        d.init()
        return d

    def test_ortadan_bozulma_yakalanir_ve_onarilir(self):
        d = self.depo()
        self.addCleanup(lambda: d.close())
        d.many("INSERT INTO bars(inst,d,c,v,val,src) VALUES(?,?,?,?,?,1)", [(i, g, 10.0 + i, 1000, 1e6) for i in range(1, 60) for g in range(20260101, 20260131)])
        d.many("INSERT INTO obs(id,d,v) VALUES('TUFE',?,?)", [(20200100 + i, float(i)) for i in range(50)])
        n = d.val("SELECT COUNT(*) FROM bars")
        d.ex("DROP INDEX bars_d")                                                         # geriye yalnız tablonun kendi sayfaları kalsın
        boy = d.val("PRAGMA page_size")
        d.close()
        b = bytearray(d.path.read_bytes())
        yaprak = [k for k in range(1, len(b) // boy) if b[k * boy] == 0x0A and int.from_bytes(b[k * boy + 3:k * boy + 5], "big") > 40 and b"TUFE" not in b[k * boy:(k + 1) * boy]]
        self.assertGreater(len(yaprak), 5)
        k = yaprak[len(yaprak) // 2]
        satir = int.from_bytes(b[k * boy + 3:k * boy + 5], "big")
        b[k * boy:(k + 1) * boy] = b"\xff" * boy                                          # tek sayfa çöp
        d.path.write_bytes(bytes(b))

        d2 = self.depo()                                                                  # açılışta fark edilmez: şema sağlam
        self.assertEqual(d2.recovered, "")
        with self.assertRaises(sqlite3.DatabaseError):
            d2.rows("SELECT * FROM bars")
        self.assertIn("kapatıp yeniden aç", d2.recovered)                                 # kullanıcıya söylenir
        self.assertFalse(d2.check())
        d2.close()

        with mock.patch("builtins.print"):
            d3 = self.depo()
        self.addCleanup(d3.close)
        self.assertEqual(d3.lost, ["bars"])
        self.assertIn("taşındı", d3.recovered)
        self.assertIn(n - d3.val("SELECT COUNT(*) FROM bars") - satir, (0, 1, 2))         # yalnız bozuk sayfadaki satırlar gitti (Python hatadan hemen önceki satırı da vermiyor)
        self.assertEqual(d3.val("SELECT COUNT(*) FROM obs WHERE id='TUFE'"), 50)
        self.assertTrue(d3.check())
        self.assertEqual(self.depo_temiz(d3), "")

    def test_calisirken_kopyalanan_depo_acilista_denetlenir(self):
        """Program açıkken kopyalanan klasörde sayfalar birbirini tutmaz; WAL'ın dolu olması bunu haber verir. Kullanıcı bozuk ekranla karşılaşmadan, ilk açılışta onarılır."""
        d = self.depo()
        d.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,1,1)", [(i, g) for i in range(1, 60) for g in range(20260101, 20260131)])
        d.ex("DROP INDEX bars_d")
        d.conn.execute("VACUUM")                                                                      # boşalan sayfa kalmasın: bozulan, satır taşıyan bir sayfa olsun
        boy = d.val("PRAGMA page_size")
        d.close()
        b = bytearray(d.path.read_bytes())
        k = [k for k in range(1, len(b) // boy) if b[k * boy] == 0x0A and int.from_bytes(b[k * boy + 3:k * boy + 5], "big") > 40][5]
        b[k * boy:(k + 1) * boy] = b"\xff" * boy
        d.path.write_bytes(bytes(b))
        d2 = self.depo()
        self.assertEqual(d2.recovered, "")                                        # düzgün kapanmış dosya denetlenmez, açılış beklemez
        d2.close()                                                                         # Windows açık dosyayı sildirmez
        self.sil()
        d.path.write_bytes(bytes(b))
        paths.Path(str(d.path) + "-wal").write_bytes(b"\0" * 4096)
        with mock.patch("builtins.print"):
            d2 = self.depo()
        self.assertEqual(d2.lost, ["bars"])
        self.assertGreater(d2.val("SELECT COUNT(*) FROM bars"), 1500)
        self.assertIn("taşındı", d2.recovered)

    def test_yer_kalmazsa_bozuk_dosya_yerinde_durur(self):
        d = self.depo()
        d.many("INSERT INTO obs(id,d,v) VALUES('TUFE',?,?)", [(20200100 + i, float(i)) for i in range(50)])
        d.suspect("deneme")
        d.close()
        with mock.patch.object(DB, "many", side_effect=sqlite3.OperationalError("database or disk is full")), mock.patch("builtins.print"):
            with self.assertRaises(DbBlocked) as c:
                self.depo()
        self.assertIn("Diskte yer kalmamış", str(c.exception))
        with mock.patch("builtins.print"):
            d = self.depo()                                                               # yer açılınca kaldığı yerden
        self.addCleanup(d.close)
        self.assertEqual(d.val("SELECT COUNT(*) FROM obs WHERE id='TUFE'"), 50)

    def depo_temiz(self, d):
        d.close()
        x = self.depo()
        self.addCleanup(x.close)
        return x.recovered


class EksikKaynak(unittest.TestCase):
    """Kaynağın adresi değişip her gün 404 dönerse günler "kapalı" diye öğrenilmez."""

    def setUp(self):
        mdb.ex("DELETE FROM files")
        self.n = []

    tearDown = setUp

    def ctx(self):
        return mock.Mock(step=lambda *a: None)

    def cek(self, yok, gunler, src="deneme"):
        def store(d):
            self.n.append(d)
            if d in yok:
                raise FetchError(errors.NOTFOUND)
            return 5
        with mock.patch.object(ingest, "missing_days", lambda *a: list(gunler)):
            return ingest._daily(self.ctx(), src, 100, store, "satır")

    def test_kisa_bosluk_kapali_sayilir(self):
        g = cal.trading_days(20260601, 20260731)
        yok = set(g[10:14])
        self.cek(yok, g)
        self.assertEqual({d for d in mdb.col("SELECT d FROM files WHERE src='deneme' AND status='yok'")}, yok)

    def test_adres_degisince_hicbir_gun_yazilmaz(self):
        g = cal.trading_days(20260601, 20260731)
        with self.assertRaises(FetchError) as c:
            self.cek(set(g), g)
        self.assertIn("adresi değişmiş", c.exception.message())
        self.assertEqual(len(self.n), ingest.CLOSED + 1)                                  # bütün geçmişi boşuna istemez
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM files"), 0)

    def test_onarimda_eksilen_gunler_yeniden_istenir(self):
        self.addCleanup(mdb.ex, "DELETE FROM bars WHERE inst>900000")
        g = cal.trading_days(20260601, 20260605)
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,1,1)", [(900000 + i, d) for d in g for i in range(1, 11) if not (d == g[2] and i > 7)])
        mdb.many("INSERT INTO files(src,d,status,rows) VALUES('thb',?,'ok',10)", [(d,) for d in g])
        mdb.many("INSERT INTO inst(id,sym,kind,code,name) VALUES(?,?,'EQ',?,'x')", [(900000 + i, f"EQ:T{i}", f"T{i}") for i in range(1, 11)])
        self.addCleanup(mdb.ex, "DELETE FROM inst WHERE id>900000")
        self.assertEqual(ingest.refill(["bars"]), 1)
        self.assertEqual(mdb.col("SELECT d FROM files WHERE src='thb' ORDER BY d"), g[:2] + g[3:])
        mdb.ex("DELETE FROM inst WHERE id=900001")                                        # künyesi kaybolan hissenin bütün günleri yeniden iner
        self.assertEqual(ingest.refill(["inst"]), 4)
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM bars WHERE inst=900001"), 0)

    def test_onarimda_eksilen_gecmis_yeniden_istenir(self):
        """Endeks, dünya ve seri geçmişi “indi” işaretiyle durur; onarımdan sonra işaret kalırsa boşluk hiç dolmaz. Eldeki satırlar silinmez: kaynak yanıt verene dek ekran onlarla açılır."""
        for q in ("DELETE FROM inst WHERE id=900001", "DELETE FROM bars WHERE inst=900001", "DELETE FROM kv WHERE k IN ('hist:W:ZZA','idxhist:ZZB','uzun:W:ZZA')", "DELETE FROM series WHERE id='ZZ'"):
            self.addCleanup(mdb.ex, q)
        r = {"id": 900001, "sym": "W:ZZA", "meta": {}}
        for tablo, isaret, seri in (("quotes", True, True), ("obs", True, False), ("bars", False, True), ("wbars", False, True), ("inst", False, True)):
            with self.subTest(tablo=tablo):
                mdb.ex("INSERT OR REPLACE INTO inst(id,sym,kind,code,name) VALUES(900001,'W:ZZA','W','ZZA','x')")
                mdb.ex("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(900001,20260601,1,3)")
                for k in ("hist:W:ZZA", "idxhist:ZZB", "uzun:W:ZZA"):
                    cache.write(k, True)
                mdb.ex("INSERT OR REPLACE INTO series(id,last_d,updated) VALUES('ZZ',20260601,1)")
                ingest.refill([tablo])
                self.assertEqual([bool(mdb.val("SELECT 1 FROM kv WHERE k=?", k)) for k in ("hist:W:ZZA", "idxhist:ZZB")], [isaret] * 2)
                self.assertEqual(uzun.due(r), not isaret)
                self.assertEqual(mdb.tuples("SELECT last_d,updated IS NOT NULL FROM series WHERE id='ZZ'"), [(20260601, int(seri))])
                self.assertEqual(mdb.val("SELECT COUNT(*) FROM bars WHERE inst=900001"), 1)

    def test_uctaki_bosluk_kesinlesmez(self):
        g = cal.trading_days(20260601, 20260731)
        self.cek(set(g[:3]), g)                                                            # öncesinde okunmuş gün yok
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM files WHERE status='yok'"), 0)

    def test_kopya_yabanci_gunu_yazilmaz_ve_durmadan_sorulmaz(self):
        """Kaynak bir gün için önceki günün oranlarını veriyor (28 Ekim 2026). Yeni kurulumda geçmiş yeniden eskiye iner."""
        self.addCleanup(mdb.ex, "DELETE FROM yab WHERE code LIKE 'Y%'")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k='yab_yok'")
        self.addCleanup(mdb.ex, "DELETE FROM health WHERE src='isy.yab'")
        g, sor = cal.trading_days(20250626, 20260731), []                                   # 400 gün
        for asil, bozuk in (g[:-15][::5][-3:-1], g[-5:-3]):                                # haftalık örneklerden ve son üç haftadan birer gün
            yakin = bozuk in g[-15:]
            mdb.ex("DELETE FROM yab WHERE code LIKE 'Y%'")
            mdb.ex("DELETE FROM kv WHERE k='yab_yok'")
            sor.clear()

            def oran(i, d):
                return round(10 + i / 10 + (asil if d == bozuk else d) % 9973 / 700, 4)

            def ver(a, b):
                sor.extend((a, b))
                return [{"code": f"Y{i:03}", "name": "", "a": oran(i, a), "b": oran(i, b)} for i in range(320)]
            with mock.patch.object(ingest.isy, "foreign", ver), mock.patch.object(cal, "last_expected_eod", return_value=g[-1]):
                ingest.foreign(self.ctx())
                self.assertIn(bozuk, sor)
                gun = set(mdb.col("SELECT DISTINCT d FROM yab"))
                self.assertNotIn(bozuk, gun)
                self.assertIn(asil, gun)
                sor.clear()
                ingest.foreign(self.ctx())
                self.assertEqual(bozuk in sor, yakin)                              # yakın gün düzelebilir, eskisi bir daha sorulmaz

    def test_bos_kap_gunu_yazilmaz(self):
        mdb.ex("DELETE FROM kap_days")
        with mock.patch.object(kap, "disclosures", return_value=[]), mock.patch.object(settings, "get", return_value=5):
            with self.assertRaises(FetchError) as c:
                ingest.kap_backfill(mock.Mock(step=lambda *a: None, sleep=lambda s: None))
        self.assertEqual(c.exception.kind, errors.EMPTY)
        self.assertEqual([d for d in mdb.col("SELECT d FROM kap_days") if cal.is_trading_day(d)], [])
        mdb.ex("DELETE FROM kap_days")

    def test_tarihsiz_kap_kaydi_akisi_durdurmaz(self):
        iyi = {"disclosureIndex": 1, "publishDate": "24.12.2026 18:05:11", "kapTitle": "ÖRNEK A.Ş."}
        with mock.patch.object(kap, "log"):
            self.assertEqual([x["idx"] for x in kap._recs([iyi, {"disclosureIndex": 2, "publishDate": None}, dict(iyi, disclosureIndex=3)])], [1, 3])
            self.assertRaises(FetchError, kap._recs, [{"disclosureIndex": 2, "publishDate": ""}, {"disclosureIndex": 3}])

    def test_is_parcacigi_acilamazsa_anahtar_kilitli_kalmaz(self):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            with req.screen(2):
                self.assertRaises(errors.Slow, req.run, "t:dolu", lambda: 1, 1)
        self.assertFalse(req.busy("t:dolu"))


class YanlisSaat(unittest.TestCase):
    def setUp(self):
        s = dict(chttp._saat)
        self.addCleanup(lambda: (chttp._saat.clear(), chttp._saat.update(s)))
        chttp._saat.clear()

    def test_geri_saat_bultenden_anlasilir(self):
        self.addCleanup(mdb.ex, "DELETE FROM files WHERE src='thb' AND d>=20260601")
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows) VALUES('thb',20260605,'ok',1)")
        for gun, var in ((20260604, True), (20260605, False), (20260608, False)):
            with self.subTest(gun=gun), mock.patch.object(cal, "today", return_value=gun):
                self.assertEqual("5 Haz 2026 gününün bülteni" in durum.saat_yanlis(), var)

    def test_kaynaklarin_ani(self):
        from email.utils import formatdate
        t = time.time()
        for farklar, beklenen in (((-7200, -7200), 0), ((-7200, -7201, -86400), -7200), ((-7200, -7200, 2), 0), ((86400, 86390, -5000), 86390), ((3, -4, 1, 86400), 0)):
            with self.subTest(farklar=farklar):
                chttp._saat.clear()
                for i, f in enumerate(farklar):
                    chttp._clock(f"s{i}", {"date": formatdate(t + f - 60, usegmt=True), "age": "60"})
                self.assertAlmostEqual(chttp.saat_farki(), beklenen, delta=5)
        chttp._clock("bozuk", {"date": "dün"})
        self.assertNotIn("bozuk", chttp._saat)


class BosDepo(unittest.TestCase):
    def test_taninmayan_sembol(self):
        """Yeni kurulumda kayıtlı düzenden açılan ekran hisseyi tanımaz; hisse listesi inince yeniden sorulmalı, "sembol yok" yazısı kalmamalı."""
        mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy) VALUES('FX:ZZVAR','FX','ZZVAR','Deneme','TRY')")
        inst.clear()
        self.addCleanup(lambda: mdb.ex("DELETE FROM inst WHERE code='ZZVAR'") and inst.clear())
        d = fn.run("FA", {"s": "ZZYOK"})
        self.assertIn("ZZYOK", d["error"]["msg"])
        self.assertLessEqual({"eod", "snap"}, set(d["topics"]))
        self.assertEqual(fn.lookup("FA").topics, ("fin",))


class ArkadakiTablo(unittest.TestCase):
    """Açık mali tablo ekranı "fin" haberiyle yenilenir. Haber gelince yeniden sormak, olmayan indirmeyi durmadan yeniden başlatmamalı."""

    def setUp(self):
        mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy) VALUES('EQ:ZZTBL','EQ','ZZTBL','Deneme','TRY')")
        mdb.many("INSERT OR REPLACE INTO fin(code,period,grp,n,data,fetched) VALUES('ZZTBL',?,'XI_29',1,'{}',1)", [(p,) for p in (202512, 202603, 202606, 202609)])
        mdb.ex("INSERT OR REPLACE INTO fin_state(code,grp,last_try,last_ok,last_period,first_period) VALUES('ZZTBL','XI_29',1,1,202609,202512)")          # on yıl isteniyor, dört çeyrek var
        inst.clear()
        self.haber, self.istek, self.suren = threading.Semaphore(0), [], []
        for p in (mock.patch.object(fin.bus, "publish", self.yay), mock.patch.object(fin, "refresh", self.indir)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [mdb.ex(f"DELETE FROM {t} WHERE code='ZZTBL'") for t in ("fin", "fin_state", "inst")] and inst.clear())
        self.addCleanup(fin._failed.clear)

    def yay(self, konu, _):
        self.suren.append(fin.pending("ZZTBL"))
        self.haber.release()

    def indir(self, code, n):
        self.istek.append(n)
        if self.hata:
            raise self.hata
        mdb.ex("UPDATE fin_state SET last_ok=?, first_period=201512 WHERE code=?", time.time(), code)

    def ekran(self, tur: int = 5) -> int:
        """Ekranı açar, her haberde yeniler; kaç haber geldiğini döndürür."""
        for i in range(tur):
            fin.ensure("ZZTBL", 40)
            if not self.haber.acquire(timeout=0.4 if i else 20):
                return i
        return tur

    def test_olmayan_indirme(self):
        for self.hata in (FetchError(errors.TRANSIENT, "yanıt yok"), errors.Offline(), errors.Off("İş Yatırım")):
            with self.subTest(type(self.hata).__name__):
                fin._failed.clear()
                self.istek.clear()
                self.assertEqual((self.ekran(), len(self.istek)), (1, 1))          # bir deneme, bir haber: ekran bir kez yenilenir ve notu kaldırır
                self.assertFalse(any(self.suren))
                with mock.patch("time.time", lambda t=time.time(): t + 151):
                    self.assertEqual((self.ekran(1), len(self.istek)), (1, 2))      # 150 saniye sonra yeniden denenir

    def test_olan_indirme(self):
        self.hata = None
        self.assertEqual((self.ekran(), len(self.istek)), (1, 1))
        self.assertEqual(fin._failed["ZZTBL"], 0)


class ArkadakiHesap(unittest.TestCase):
    """SKOR ve strateji ekranları da arkadaki hesabın "snap" haberiyle yenilenir; sonuç vermeyen hesap bu yüzden durmadan yinelenmemeli."""

    def setUp(self):
        self.haber, self.hesap, self.soz = threading.Semaphore(0), [], []
        self.c = SimpleNamespace(warn=self.soz.append)
        self.addCleanup(lambda: (strateji._jobs.clear(), sirket._tried.__setitem__(0, 0.0)))
        p = mock.patch.object(bus, "publish", lambda konu, _: self.haber.release())
        p.start()
        self.addCleanup(p.stop)

    def panel(self, ekran, tur: int = 5, ilk: float = 20) -> int:
        """Açık panel: ekranı açar, her haberde yeniden sorar. Kaç haber geldiğini döndürür."""
        for i in range(tur):
            ekran()
            if not self.haber.acquire(timeout=0.4 if i else ilk):
                return i
        return tur

    def test_puan_gecmisi(self):
        with mock.patch.object(sirket.K, "job_skor", lambda: self.hesap.append(1)), mock.patch.object(sirket.cache, "read", lambda k: None):
            self.assertEqual((self.panel(lambda: sirket._history(self.c)), len(self.hesap), len(self.soz)), (1, 1, 1))

    def test_uzun_suren_strateji_hesabi(self):
        def f(tick):
            self.hesap.append(1)
            time.sleep(0.1)
            raise errors.UserError("örnek az")

        def ekran():
            try:
                strateji.daily(self.c, "olmayan", f, wait=0.01)
            except errors.UserError as e:
                self.soz.append(str(e))
        self.assertEqual((self.panel(ekran), len(self.hesap)), (1, 1))
        self.assertEqual(self.soz, ["Hesaplanıyor, %0", "örnek az"])          # ekran sonunda nedeni gösterir
        with mock.patch("time.time", lambda t=time.time(): t + 151):
            self.assertEqual((self.panel(ekran, 1), len(self.hesap)), (1, 2))          # sonra yeniden denenir

    def test_portfoy_fiyati(self):
        """Fonun kaynağı yanıt vermezken portföy "fiyat geldi" demez; gelince bir kez der."""
        mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy) VALUES('FON:ZZF','FON','ZZF','Deneme','TRY')")
        inst.clear()
        self.addCleanup(lambda: [mdb.ex(q) for q in ("DELETE FROM bars WHERE inst=(SELECT id FROM inst WHERE sym='FON:ZZF')", "DELETE FROM kv WHERE k='hist:FON:ZZF'", "DELETE FROM inst WHERE sym='FON:ZZF'")] and inst.clear())
        bars.put("FON:ZZF", [(20261201, None, None, None, 1.0, None, None)], "tefas")

        def prices(code, n):
            self.hesap.append(1)
            if self.hata:
                raise self.hata
            return [(20261224, 2.0)]
        with mock.patch.object(bars.tefas, "prices", prices), mock.patch.object(bars, "_fund_days", lambda r: None):
            for self.hata in (FetchError(errors.RATE, "istek sınırı"), errors.Offline()):
                req._bad.clear()
                self.hesap.clear()
                self.assertEqual((self.panel(lambda: pf.warm(["FON:ZZF"]), ilk=1), len(self.hesap)), (0, 1))
            self.hata = None
            req._bad.clear()
            self.hesap.clear()
            self.assertEqual((self.panel(lambda: pf.warm(["FON:ZZF"])), len(self.hesap)), (1, 1))


class AgdanErisim(unittest.TestCase):
    """Ağdaki başka cihaz, anahtarı girmeden ne okuyabilir ne yazabilir."""

    @classmethod
    def setUpClass(cls):
        cls.srv = shttp.Server("127.0.0.1", 0, True)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.closing = True
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        net._wrong.clear()

    def iste(self, m, yol, body=None, cerez="", uzak=True, xbt=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None:
            h.update({"Content-Type": "application/json"}, **({"X-BT": "1"} if xbt else {}))
        if cerez:
            h["Cookie"] = cerez
        with mock.patch.object(shttp.Handler, "LOCAL", () if uzak else ("127.0.0.1",)):
            c.request(m, yol, json.dumps(body) if body is not None else None, h)
            r = c.getresponse()
            b = r.read()
        c.close()
        return r.status, dict(r.getheaders()), b

    def test_anahtarsiz_cihaz(self):
        for m, yol, b in (("GET", "/api/boot", None), ("GET", "/api/fn/PORT", None), ("GET", "/api/events", None), ("POST", "/api/do/settings", {"theme": "acik"})):
            self.assertEqual(self.iste(m, yol, b)[0], 401, yol)
        k, h, b = self.iste("GET", "/")
        self.assertEqual(k, 200)
        self.assertIn("Bağlantı anahtarı", b.decode())
        self.assertEqual(settings.get("theme"), "klasik")

    def test_anahtarla_baglanir(self):
        k, h, _ = self.iste("POST", "/api/giris", {"k": net.key()[:4].lower() + "-" + net.key()[4:].lower()})      # küçük harf ve tire olabilir
        self.assertEqual(k, 200)
        self.assertIn("HttpOnly", h["Set-Cookie"])
        c = h["Set-Cookie"].split(";")[0]
        self.assertEqual(self.iste("GET", "/api/ping", cerez="a=1; " + c)[0], 200)
        self.assertIn("cmd-i", self.iste("GET", "/", cerez=c)[2].decode())
        net.key(new=True)                                                                 # yenilenince eski cihazlar düşer
        self.assertEqual(self.iste("GET", "/api/ping", cerez=c)[0], 401)

    def test_adresteki_anahtar(self):
        k, h, _ = self.iste("GET", "/?anahtar=" + net.key())
        self.assertEqual((k, h["Location"]), (303, "/"))
        self.assertEqual(self.iste("GET", "/api/ping", cerez=h["Set-Cookie"].split(";")[0])[0], 200)
        k, h, _ = self.iste("GET", "/?anahtar=YANLIS22")
        self.assertEqual((k, h["Location"], "Set-Cookie" in h), (303, "/?hata=1", False))

    def test_deneme_siniri(self):
        for _ in range(net.WRONG):
            self.assertEqual(self.iste("POST", "/api/giris", {"k": "AAAAAAAA"})[0], 401)
        k, _, b = self.iste("POST", "/api/giris", {"k": net.key()})                       # doğru anahtar da bir süre kabul edilmez
        self.assertEqual(k, 429)
        self.assertIn("10 dakika", b.decode())
        self.assertEqual(self.iste("GET", "/api/ping", uzak=False)[0], 200)               # bu bilgisayar etkilenmez

    def test_baska_siteden_giris_denenemez(self):
        self.assertEqual(self.iste("POST", "/api/giris", {"k": net.key()}, xbt=False)[0], 403)

    def test_bu_bilgisayar_anahtar_istemez(self):
        self.assertEqual(self.iste("GET", "/api/boot", uzak=False)[0], 200)


class SunucuKipi(unittest.TestCase):
    """BT_SERVER=1 (Docker): ters vekil her isteği bu bilgisayardan gelmiş gösterir; anahtar yine de istenir."""

    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, BT_SERVER="1", BT_HOST="finans.example.com, NAS"):
            cls.srv = shttp.Server("127.0.0.1", 0, True)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.closing = True
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        net._wrong.clear()

    def iste(self, m, yol, host="", body=None, **h):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(m, yol, json.dumps(body) if body is not None else None, dict({"Host": host or f"127.0.0.1:{self.port}"}, **{k.replace("_", "-"): v for k, v in h.items()}))
        r = c.getresponse()
        b = r.read()
        c.close()
        return r.status, dict(r.getheaders()), b

    def test_bu_bilgisayardan_da_anahtar_istenir(self):
        for m, yol, b in (("GET", "/api/ping", None), ("GET", "/api/boot", None), ("GET", "/api/fn/PORT", None), ("GET", "/api/events", None), ("POST", "/api/do/settings", {"theme": "acik"})):
            self.assertEqual(self.iste(m, yol, body=b, X_BT="1")[0], 401, yol)
        self.assertIn("Bağlantı anahtarı", self.iste("GET", "/")[2].decode())                          # sağlık denetimi bu sayfaya bakar
        self.assertEqual(settings.get("theme"), "klasik")

    def test_adlar(self):
        for h, k in (("finans.example.com", 200), ("FINANS.example.com:443", 200), ("nas:8787", 200), ("203.0.113.9:8787", 200), ("192.168.1.5", 200), ("example.com", 403), ("x.finans.example.com", 403), ("kotu.example", 403)):
            self.assertEqual(self.iste("GET", "/", h)[0], k, h)

    def test_https_arkasinda_giris(self):
        d = "finans.example.com"
        k, h, _ = self.iste("POST", "/api/giris", d, {"k": net.key()}, X_BT="1", Origin="https://" + d, X_Forwarded_Proto="https")
        self.assertEqual((k, h["Set-Cookie"].endswith(";secure")), (200, True))
        self.assertEqual(self.iste("GET", "/api/boot", d, Cookie=h["Set-Cookie"].split(";")[0])[0], 200)
        self.assertEqual(self.iste("POST", "/api/giris", d, {"k": net.key()}, X_BT="1", Origin="https://kotu.example")[0], 403)
        self.assertNotIn("secure", self.iste("POST", "/api/giris", body={"k": net.key()}, X_BT="1")[1]["Set-Cookie"])

    def test_yapay_zeka_baglantisi(self):
        """Aynı kaptaki MCP süreci anahtarı veri klasöründen bilir."""
        from bt import mcp
        kapi = paths.DATA / "kapi"
        kapi.write_text(str(self.port))
        self.addCleanup(kapi.unlink)
        self.assertEqual(mcp.Uzak().bul(), 0)
        with mock.patch.dict(os.environ, BT_SERVER="1"):
            self.assertEqual(mcp.Uzak().bul(), self.port)


class Docker(unittest.TestCase):
    """Kap Docker olmadan da denetlenen yanlarıyla: ne kopyalanır, hangi ayarla başlar. Gerçek deneme .github/workflows/docker.yml"""

    def test_yalniz_program_girer(self):
        oku = lambda ad: (paths.ROOT / ad).read_text(encoding="utf-8").splitlines()
        izin = [s for s in oku(".dockerignore") if s and not s.startswith("#")]
        self.assertEqual(izin[0], "*")                                                                 # önce her şey dışarıda
        giren = {s[1:] for s in izin if s.startswith("!")}
        self.assertEqual(giren, {"LICENSE", "NOTICE", "README.md", "README.tr.md", "config", "istemci", "web", "bt"})
        self.assertEqual({x for s in oku("Dockerfile") if s.startswith("COPY ") for x in s.split()[1:-1]}, giren)
        d = "\n".join(oku("Dockerfile"))
        for x in ("BT_SERVER=1", "BT_DATA_DIR=/data", "USER 1000:1000"):
            self.assertIn(x, d)


class Kopya(unittest.TestCase):
    def test_kisiselsiz_kopyaya_kokteki_yabanci_dosya_girmez(self):
        x = paths.ROOT / f"deneme-ekstre-{os.getpid()}.csv"          # iki Python sürümü aynı anda sınanabilir
        x.write_text("hesap;tutar\n", encoding="utf-8")
        try:
            ad = lambda kisisel: {n.split("/", 1)[1] for n in zipfile.ZipFile(pack.build(kisisel, False, paths.DATA)).namelist()}
            a, b = ad(False), ad(True)
        finally:
            x.unlink()
        self.assertNotIn(x.name, a)
        self.assertIn(x.name, b)
        self.assertLessEqual({"README.md", "README.tr.md", "LICENSE", "NOTICE", "start.sh", "start.command", "start.bat"}, a)

    def test_artik_dosyalar_kopyaya_girmez(self):
        """Düzenleyicinin yedeği ve Mac'in USB bellekte bıraktığı ._ dosyaları."""
        z = f"zz{os.getpid()}"
        for ad in (f"{z}.tmp", f"{z}.py~", f"._{z}.py"):
            (paths.ROOT / "docs" / ad).write_text("x")
            self.addCleanup((paths.ROOT / "docs" / ad).unlink)
        with zipfile.ZipFile(pack.build(False, False, paths.DATA)) as f:
            self.assertEqual([n for n in f.namelist() if z in n], [])

    def test_calisma_notlari_disari_verilmez(self):
        """.gitattributes'ta export-ignore yazan hiçbir şey kişiselsiz kopyada yok; kendi kopyanda hepsi var."""
        yok = [s.split()[0].lstrip("/") for s in (paths.ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines() if s.endswith(" export-ignore")]
        self.assertTrue(yok)
        for kisisel in (False, True):
            ad = [n.split("/", 1)[1] for n in zipfile.ZipFile(pack.build(kisisel, False, paths.DATA)).namelist()]
            for y in yok:
                if (paths.ROOT / y).exists():
                    self.assertEqual(any(n == y or n.startswith(y + "/") for n in ad), kisisel, y)

    def test_windows_baslaticisi(self):
        """Satır sonları CRLF, metin ASCII, her goto ve call etiketinin karşılığı var."""
        import re
        z = zipfile.ZipFile(pack.build(False, False, paths.DATA))
        self.assertIn("openfinanceterminal/start.bat", z.namelist())
        for ad in z.namelist():
            if not ad.endswith(".bat"):
                continue
            with self.subTest(ad):
                b = z.read(ad)
                self.assertEqual(b.count(b"\n"), b.count(b"\r\n"))
                s = b.decode("ascii")
                self.assertLessEqual({x.lower() for x in re.findall(r"(?:goto|call) :?(\w+)", s)} - {"py", "python"}, {x.lower() for x in re.findall(r"(?m)^:(\w+)", s)})
                for x in re.findall(r"(?m)^ *(?:if [^\n]*)?call :yaz (.*?)\r$", s):          # her ileti iki dilde; metinde tırnak ve yüzde yok
                    self.assertRegex(x, r'^"[^"%]+" "[^"%]+"$')


class Baslangic(unittest.TestCase):
    """Program penceresi kapatıldığında ve dosya açılamadığında."""
    # testi yürüten süreç nasıl biterse bitsin (Ctrl+C, kill -9) sunucu geride kalmaz: girişindeki boru onunla birlikte kapanır
    BEKCI = "import os, runpy, sys, threading; threading.Thread(target=lambda: (sys.stdin.read(), os._exit(9)), daemon=True).start(); runpy.run_module('bt', run_name='__main__', alter_sys=True)"

    def bas(self, *a, kok=paths.ROOT, veri=""):
        e = dict(os.environ, BT_DATA_DIR=str(self.dir), BT_OFFLINE="1", PYTHONIOENCODING="utf-8")
        if veri is None:
            e.pop("BT_DATA_DIR")                         # kopya kendi klasöründeki data/ ile
        p = subprocess.Popen([sys.executable, "-W", "ignore", "-c", self.BEKCI, "--no-browser", *a], cwd=str(kok), env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        son = threading.Timer(100, p.kill)               # asılı kalan sunucu testi de asılı bırakmasın
        son.start()
        self.addCleanup(self.kapat, p)
        self.addCleanup(son.cancel)
        return p

    def kapat(self, p):
        if p.poll() is None:
            p.kill()
        p.wait(15)
        for f in (p.stdin, p.stdout, p.stderr):
            f.close()

    def setUp(self):
        import tempfile
        t = tempfile.TemporaryDirectory(prefix="bt-test-")
        self.addCleanup(t.cleanup)
        self.dir = paths.Path(t.name)

    def hazir(self, p):
        for ln in p.stdout:
            if "Terminal hazır" in ln:
                return int(ln.rsplit(":", 1)[1].strip().strip("/"))
        self.fail(p.stderr.read())

    @unittest.skipIf(os.name == "nt", "sinyal yok")
    def test_pencere_kapaninca_duzgun_kapanir(self):
        import signal
        p = self.bas("--port", "0")
        port = self.hazir(p)
        self.assertGreater(port, 0)
        p.stdout.close()                                                                  # yazacak yer kalmadı
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.wait(15), 0)
        self.assertFalse((self.dir / "user.db-wal").exists() and (self.dir / "user.db-wal").stat().st_size)      # WAL ana dosyaya işlendi

    @unittest.skipIf(os.name == "nt", "sinyal yok")
    def test_kapatma_isareti_kilide_denk_gelirse(self):
        """İşaret tam sunucu bir Event'i beklerken, kilit elindeyken gelir; program yine kapanır (yüklü bilgisayarda altmış açılışta bir asılı kalıyordu)."""
        import signal
        on = ("import os, signal, sys, threading; C = threading.Condition; asil = C._is_owned; "
              "C._is_owned = lambda s: (sys._getframe(3).f_code.co_filename.endswith('main.py') and os.kill(os.getpid(), signal.SIGHUP), asil(s))[1]; ")
        with mock.patch.object(Baslangic, "BEKCI", on + self.BEKCI):
            p = self.bas("--port", "0", "--no-jobs")
        self.hazir(p)
        time.sleep(1)                                    # bekleme döngüsüne girsin
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.wait(15), 0)

    def test_kapanan_pencerenin_isini_ustlenir(self):
        """Kapanan pencere süren indirme bitene dek kilidi bırakmaz. O arada yeniden açılan program önce yalnız gösterir, kilit boşalınca veriyi kendisi toplar."""
        with mock.patch.object(paths, "DATA", self.dir), mock.patch.object(paths, "_held", []) as tutulan:
            self.assertTrue(paths.claim())
            p = self.bas("--port", "0")
            port = self.hazir(p)
            self.assertFalse((self.dir / "kapi").exists())
            tutulan.pop().close()
        self.assertTrue(any("artık bu pencere topluyor" in ln for ln in p.stdout), "işler üstlenilmedi")
        self.assertEqual((self.dir / "kapi").read_text(), str(port))

    def test_bos_klasorde_acilir(self):
        """Kurulumdan sonraki ilk açılış: sayfa, betik ve ana ekran gelir. Windows'ta da çalışır."""
        import json
        from urllib.request import Request, urlopen
        kok = f"http://127.0.0.1:{self.hazir(self.bas('--port', '0', '--offline'))}/"
        al = lambda y: urlopen(Request(kok + y, headers={"X-BT": "1"}), timeout=30).read().decode("utf-8")
        self.assertIn("js/app.js", al(""))
        self.assertIn("import", al("js/app.js"))
        self.assertGreater(len(json.loads(al("api/boot"))["fns"]), 70)
        r = json.loads(al("api/fn/TOP"))
        self.assertIsNone(r.get("error"))
        self.assertIn("çevrimdışı", json.dumps(r, ensure_ascii=False))
        self.assertTrue((self.dir / "user.db").exists())

    def test_verisiz_kopya(self):
        """--paketle --verisiz: zipte veri klasörü yok; açılan kopya boş veriyle başlar. Veri taşıyan kopya internete konmayacağını söyler."""
        for ad, s in (("market.db", schema.MARKET), ("user.db", schema.USER)):
            d = DB(self.dir / ad, s, precious=ad == "user.db")
            d.init()
            d.close()
        out = {}
        for k in ((), ("--kisisel-yok",), ("--verisiz",)):
            p = self.bas("--paketle", str(self.dir), *k)
            self.assertEqual(p.wait(60), 0, p.stderr.read())
            s = p.stdout.read()
            f = next(x for x in self.dir.glob("openfinanceterminal-*.zip"))
            with zipfile.ZipFile(f) as z:
                out[k] = s, sorted(n.split("/", 1)[1] for n in z.namelist() if n.startswith("openfinanceterminal/data/")), f.name
            f.replace(self.dir / "son.zip")
        self.assertEqual([v[1] for v in out.values()], [["data/market.db", "data/user.db"], ["data/market.db"], []])
        self.assertTrue(all("İnternete koyma" in out[k][0] for k in ((), ("--kisisel-yok",))))
        self.assertIn("yalnız program var", out[("--verisiz",)][0])
        self.assertTrue(out[("--verisiz",)][2].endswith("-verisiz.zip"))
        with zipfile.ZipFile(self.dir / "son.zip") as z:
            z.extractall(self.dir / "acilan")
        self.assertGreater(self.hazir(self.bas("--port", "0", "--offline", kok=self.dir / "acilan" / "openfinanceterminal", veri=None)), 0)
        self.assertTrue((self.dir / "acilan" / "openfinanceterminal" / "data" / "market.db").exists())
        self.assertEqual(self.bas("--verisiz").wait(30), 2)                               # tek başına anlamı yok; sunucu açılmaz

    def test_dolu_diskte_iz_dokumu_yerine_ileti(self):
        """Dosyalar açıldıktan sonra disk dolarsa program İngilizce iz dökümüyle değil, ne yapılacağını söyleyerek kapanır."""
        on = "import sqlite3; from bt.model import ca; ca.load_extra = lambda: (_ for _ in ()).throw(sqlite3.OperationalError('database or disk is full')); "
        with mock.patch.object(Baslangic, "BEKCI", on + self.BEKCI):
            p = self.bas("--port", "0", "--offline")
        self.assertEqual(p.wait(30), 1)
        err = p.stderr.read()
        self.assertIn("Diskte yer kalmamış", err)
        self.assertNotIn("Traceback", err)

    def test_test_kesilirse_sunucu_kalmaz(self):
        p = self.bas("--port", "0")
        self.assertGreater(self.hazir(p), 0)
        p.stdin.close()                                                                   # testi yürüten süreç ölünce olan
        self.assertEqual(p.wait(15), 9)

    def test_acilamayan_dosya_okunur_iletiyle_biter(self):
        d = DB(self.dir / "user.db", schema.USER, precious=True)
        d.init()
        d.ex("PRAGMA user_version=99")
        d.close()
        p = self.bas("--port", "0")
        self.assertEqual(p.wait(30), 1)
        err = p.stderr.read()
        self.assertIn("daha yeni bir sürümle yazılmış", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()

"""Durum ışıkları: her kaynak, her borsa ve programın kendisi için yeşil, sarı, kırmızı, gri. Ağsız ve sahte saatle; veri uydurmadır."""
import datetime as dt
import json
import re
import sqlite3
import sys
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from bt import fn
from bt.core import bus, cal, db, errors, health, http, jobs, kaynak, settings, tr
from bt.core.db import mdb, udb
from bt.core.errors import FetchError, UserError
from bt.core.jobs import scheduler
from bt.jobs import denetim, registry
from bt.model import borsa, durum, inst, series, ulke, yurtdisi
from tests.sahte import bagli

db.init()
KOK = Path(__file__).resolve().parent.parent
Y, S, K, G = durum.YESIL, durum.SARI, durum.KIRMIZI, durum.GRI
DK, SA, GUN = 60.0, 3600.0, 86400.0
YOK = {k for k in kaynak.hepsi() if not kaynak.var(k)}              # bağlantı dosyası bu pakette olmayanlar


def ts(an: str) -> float:
    return dt.datetime.strptime(an, "%Y-%m-%dT%H:%M").replace(tzinfo=cal.TZ).timestamp()


@contextmanager
def saat(t: float):
    """Program zamanı t görür; saat akmaz."""
    with mock.patch("time.time", lambda: t), mock.patch.object(cal, "now", lambda: dt.datetime.fromtimestamp(t, cal.TZ)):
        yield


def is_yaz(ad: str, t: float, **k) -> None:
    j = scheduler.jobs[ad]
    v = dict({"last_start": t - 2, "last_end": t, "last_ok": t, "status": "tamam", "msg": "", "runs": 1, "fails": 0, "next_run": t + (j.every or j.open_every or GUN)}, **k)
    mdb.ex("INSERT OR REPLACE INTO jobs(name,last_start,last_end,last_ok,status,msg,runs,fails,next_run) VALUES(?,?,?,?,?,?,?,?,?)", ad, *(v[x] for x in ("last_start", "last_end", "last_ok", "status", "msg", "runs", "fails", "next_run")))


def kaynak_yaz(ad: str, t: float, **k) -> None:
    v = dict({"last_try": t, "last_ok": t, "last_err": None, "kind": None, "msg": None, "fails": 0, "oks": 5, "errs": 0, "as_of": None}, **k)
    mdb.ex("INSERT OR REPLACE INTO health(src,last_try,last_ok,last_err,kind,msg,fails,oks,errs,as_of) VALUES(?,?,?,?,?,?,?,?,?,?)", ad, *(v[x] for x in ("last_try", "last_ok", "last_err", "kind", "msg", "fails", "oks", "errs", "as_of")))


def kv(k: str, t: float, v: str = "") -> None:
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,?,?,'','')", k, v, t)


def fiyat(sym: str, t: float, gun: int, src: str = "CNBC", at: float = 0) -> None:
    mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,ts,fetched,src,extra) VALUES(?,?,?,?,?,?)", sym, 10.0, t, at or t, src, json.dumps({"ld": gun}))


def doldur(t: float, gun: int, once: float = 90.0) -> None:
    """Her şeyin olağan gittiği depo: bütün işler az önce bitmiş, bütün kaynaklar az önce yanıt vermiş, son işlem günü `gun`."""
    a = t - once
    for x in ("health", "jobs", "breaker", "files", "ttb", "yab", "snap", "quarantine", "health_h", "series", "bars", "kap", "funds"):
        mdb.ex(f"DELETE FROM {x}")
    mdb.ex("DELETE FROM kv")
    mdb.ex("DELETE FROM quotes")
    http.breaker.reset()
    fiyat_ani = f"{dt.datetime.fromtimestamp(t - 960, cal.TZ):%Y-%m-%d %H:%M}" if cal.is_open(dt.datetime.fromtimestamp(t, cal.TZ)) else f"{tr.iso(gun)} 18:05"
    for k in health.SOURCES:
        kaynak_yaz(k, a, as_of=fiyat_ani if k == "isy.quote" else None)
    for j in scheduler.jobs.values():
        is_yaz(j.name, a, msg=f"24 ürün, son rapor {tr.day(gun)}" if j.name == "cot" else "")
    for s in ("thb", "viop", "acik", "fon_gun"):
        mdb.ex("INSERT INTO files(src,d,status,fetched) VALUES(?,?,'ok',?)", s, gun, a)
    mdb.ex("INSERT INTO ttb(d,isin,code,market) VALUES(?,'TRT1','TRT1','x')", gun)
    mdb.ex("INSERT INTO yab(code,d,ratio) VALUES('THYAO',?,30)", gun)
    mdb.ex("INSERT INTO snap(code,d,data) VALUES('THYAO',?,'{}')", gun)
    mdb.ex("INSERT INTO kap(idx,ts,d) VALUES(1,?,?)", f"{tr.iso(gun)} 17:00:00", gun)
    mdb.ex("INSERT INTO funds(code,name) VALUES('AFT','Fon')")
    mdb.ex("INSERT INTO bars(inst,d,c,src) VALUES(?,?,100,8)", inst.iid("IDX:XU100"), gun)
    for k, x in series.CAT.items():
        mdb.ex("INSERT INTO series(id,freq,src,updated,last_d) VALUES(?,?,?,?,?)", k, x["freq"], x["src"], a, gun)
    from bt.sources.news import FEEDS
    for k in [f"news:{x}" for x in FEEDS] + ["takvim", f"rip:{cal.today() // 10000}", "tcmb:takvim", "cot:all", f"eurobond:{gun}", "crypto:global"] + [q[0] for q in ulke.parcalar()]:
        kv(k, a)
    for r in inst.world("W", "FX", "CMD", "RT", "CRY"):
        fiyat(r["sym"], a, gun, "Binance" if r["kind"] == "CRY" else "CNBC")
        kv("hist:" + r["sym"], a)
    kv(durum.EKRAN, a, json.dumps({"n": 80, "bos": 0, "bad": [], "yarim": ""}))
    for b in borsa.every():
        if b.id != "TR":
            d = borsa.last_day(b, dt.datetime.fromtimestamp(t, cal.TZ), 180)
            for i in range(3):
                fiyat(f"{'US' if b.id == 'US' else 'INT'}:{b.id}{i}", a, d)
            if b.idx:
                fiyat(b.idx, a, d)
    scheduler.mode, scheduler.up, scheduler.woke, scheduler.tick, scheduler.thread, scheduler.unwritable, health.back = "acik", t - GUN, t - GUN, t, None, "", 0.0
    durum.unut()


class Kurulu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fn.load_all()
        registry.register()
        inst.load_world()
        series.load()
        for b in borsa.every():
            for i in range(3):
                if b.id != "TR":
                    k, g = yurtdisi._grp(b.id)
                    mdb.ex("INSERT OR IGNORE INTO inst(sym,kind,code,name,ccy,grp,active,meta) VALUES(?,?,?,?,?,?,1,'{}')", f"{k}:{b.id}{i}", k, f"{b.id}{i}", f"Deneme {b.id} {i}", b.ccy, g)
        mdb.ex("INSERT OR IGNORE INTO inst(sym,kind,code,name,ccy,grp,active) VALUES('EQ:THYAO','EQ','THYAO','Türk Hava Yolları','TRY','',1),('IDX:XU100','IDX','XU100','BIST 100','TRY','',1)")
        inst.clear()

    def setUp(self):
        bagli(self)
        self.yedek = mock.patch.object(db, "daily_backups", lambda: [self.dosya])
        self.dosya = mock.Mock()
        self.yedek.start()
        self.addCleanup(self.yedek.stop)
        self.addCleanup(durum.unut)

    def tearDown(self):
        scheduler.mode, scheduler.thread, health.back = "kapali", None, 0.0

    def bak(self, an: str, gun: int, degis=None, once: float = 90.0):
        """`an` anında, son işlem günü `gun` olan olağan depoda `degis(t)` yapılınca çıkan ışıklar."""
        t = ts(an)
        with saat(t):
            doldur(t, gun, once)
            self.dosya.stat.return_value.st_mtime = t - SA
            if degis:
                degis(t)
            durum.unut()
            v = durum.bak(0)
        self.v, self.r, self.b = v, {x["id"]: x for x in v["satir"]}, {x["id"]: x for x in v["borsa"]}
        return v

    def renkler(self) -> dict:
        return {k: x["renk"] for k, x in list(self.r.items()) + list(self.b.items()) if x["renk"] != Y}


class Olagan(Kurulu):
    def test_her_sey_yolundaysa_her_isik_yesil(self):
        """Pazar, seans içi, seans öncesi, seans sonrası, gece yarısı, uzun bayram: olağan giden depoda tek sarı bile çıkmaz."""
        for an, gun in (("2026-12-27T14:00", 20261225), ("2026-12-24T11:00", 20261223), ("2026-12-24T09:45", 20261223), ("2026-12-24T08:00", 20261223), ("2026-12-24T18:30", 20261223), ("2026-12-25T00:10", 20261224), ("2026-05-30T15:00", None), ("2026-01-02T12:00", 20251231)):
            t = ts(an)
            gun = gun or cal.last_expected_eod(dt.datetime.fromtimestamp(t, cal.TZ))
            v = self.bak(an, gun)
            self.assertEqual({k: (x["neden"], x["renk"]) for k, x in list(self.r.items()) + list(self.b.items()) if x["renk"] != Y}, {}, an)
            self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (Y, "Her şey yolunda"))
            self.assertRegex(self.r["depo"]["veri"], r"^[1-9]\d* MB")
            self.assertEqual(v["hukum"]["n"], len(durum.KATALOG) + len(durum.oteki()) + len(borsa.every()))

    def test_isler_en_gec_calistiginda_da_yesil(self):
        """Sarı sınırı, işin kendi sıklığından ve bir başarısızlık sonrası beklemeden dar olamaz; yoksa ışık boşuna yanıp söner."""
        def gec(t):
            for j in scheduler.jobs.values():
                is_yaz(j.name, t - (j.every or j.open_every or GUN) - j.retry - 30, msg="son rapor 21 Ara 2026" if j.name == "cot" else "", next_run=t + 5)
        self.bak("2026-12-27T14:00", 20261225, gec)
        self.assertEqual(self.renkler(), {})

    def test_cftc_raporu_gecikince(self):
        """Dosya her gün iner ama içindeki son rapor eski kalabilir. Raporun günü, işin kendi sonuç metninden okunur."""
        from bt.jobs import derived
        from bt.model import dunya
        for gun, renk in ((20261221, Y), (20261201, S), (20261117, K)):
            with mock.patch.object(dunya, "cot_all", lambda: {"GOLD": {"d": [20261110, gun]}}):
                msg = derived.cot(None)
            self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("cot", t - 60, msg=msg))
            ad = next(k for k, x in self.r.items() if "son rapor" in (x["veri"] or ""))
            self.assertEqual((self.r[ad]["renk"], self.r[ad]["veri"]), (renk, f"son rapor {tr.day(gun, False)}"), gun)

    def test_kapali_piyasa_sozu(self):
        self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual(self.r["kotasyon"]["veri"], "piyasa kapalı, son kapanış 25 Ara")
        self.assertEqual((self.r["bulten"]["veri"], self.r["bulten"]["neden"], self.r["bulten"]["yap"]), ("25 Ara", "", ""))


class Gecikme(Kurulu):
    def test_seansta_kotasyon_dakikayla_olculur(self):
        def once(dk):
            def f(t):
                is_yaz("kotasyon", t - dk * DK, status="hata", fails=3, last_end=t - 30, msg="İş Yatırım yanıt vermiyor")
                kaynak_yaz("isy.quote", t - dk * DK, last_try=t - 30, last_err=t - 30, kind=errors.TRANSIENT, fails=3, as_of=f"{dt.datetime.fromtimestamp(t - (dk + 15) * DK, cal.TZ):%Y-%m-%d %H:%M}")
            return f
        self.bak("2026-12-24T14:00", 20261223, once(4))                      # kaynak yanıt vermiyor ama veri daha taze: ışık değişmez, ayrıntıya not düşer
        self.assertEqual((self.r["kotasyon"]["renk"], self.r["kotasyon"]["neden"]), (Y, "Son 3 denemede İş Yatırım kotasyon yanıt vermiyor; veri yine de güncel, yeniden denenecek"))
        self.bak("2026-12-24T14:00", 20261223, once(30))
        self.assertEqual(self.r["kotasyon"]["renk"], S)
        v = self.bak("2026-12-24T14:00", 20261223, once(150))
        r = self.r["kotasyon"]
        self.assertEqual(r["renk"], K)
        self.assertIn("İş Yatırım kotasyon yanıt vermiyor; son 3 deneme başarısız, son başarılı alım 11:30", r["neden"])
        self.assertIn("portföy", r["etki"])
        self.assertIn("yeniden denenecek", r["yap"])
        self.assertEqual(v["hukum"]["baslik"], "1 şey çalışmıyor: Gün içi fiyatlar")
        self.assertIn("TOP", r["ekran"])

    def test_seans_acilirken_dunku_fiyat_gecikme_sayilmaz(self):
        self.bak("2026-12-24T09:47", 20261223, lambda t: is_yaz("kotasyon", t - 50 * DK))
        self.assertEqual(self.r["kotasyon"]["renk"], Y)
        self.bak("2026-12-24T10:20", 20261223, lambda t: is_yaz("kotasyon", t - 90 * DK))
        self.assertEqual(self.r["kotasyon"]["renk"], S)

        def acilis(t):                                                       # fiyat 15 dakika gecikmeli gelir; ilk çeyrekte eldeki fiyat cumanındır, günü yazılır
            is_yaz("kotasyon", t - 60)
            kaynak_yaz("isy.quote", t - 60, as_of="2026-12-25 18:05")
        self.bak("2026-12-28T09:45", 20261225, acilis)
        self.assertEqual((self.r["kotasyon"]["renk"], self.r["kotasyon"]["veri"]), (Y, "25 Ara 18:05 fiyatları"))
        self.bak("2026-12-24T11:00", 20261223)
        self.assertEqual(self.r["kotasyon"]["veri"], "saat 10:44 fiyatları")

    def test_kaynak_yanit_verip_eski_fiyat_dondururse(self):
        def f(t):
            is_yaz("kotasyon", t - 60)
            kaynak_yaz("isy.quote", t - 60, as_of="2026-12-24 11:00")
        self.bak("2026-12-24T14:00", 20261223, f)
        self.assertEqual(self.r["kotasyon"]["renk"], K)
        self.assertIn("fiyatlar 11:00 sonrasında değişmedi", self.r["kotasyon"]["neden"])

    def test_bir_gun_geciken_bulten(self):
        """Akşam dosyası gece yarısından sonra da çıkabilir (25 Aralık'ınki 00:13'te indi): ertesi sabaha dek yeşil ve notlu, sonra sarı ve yedeğin adıyla; üç işlem günü sonra kırmızı."""
        eski = lambda t: kaynak_yaz("isy.quote", t - 90, as_of="2026-12-24 18:05")
        for an in ("2026-12-25T20:30", "2026-12-25T23:30", "2026-12-26T00:05", "2026-12-26T09:00"):
            v = self.bak(an, 20261224, lambda t: kaynak_yaz("isy.quote", t - 90, as_of="2026-12-25 18:05"))
            self.assertEqual(({k: self.r[k]["renk"] for k in ("bulten", "endeks", "viop", "tahvil")}, self.b["TR"]["renk"], v["hukum"]["renk"]), (dict.fromkeys(("bulten", "endeks", "viop", "tahvil"), Y), Y, Y), an)
            self.assertEqual(self.r["bulten"]["neden"], "25 Ara tarihli bülten bekleniyor; akşam ile ertesi sabah arasında yayımlanır")
        self.bak("2026-12-26T10:00", 20261224, eski)
        self.assertEqual(self.r["bulten"]["renk"], S)
        self.assertEqual(self.r["bulten"]["neden"], "25 Ara tarihli bülten henüz gelmedi")
        self.assertEqual(self.b["TR"]["renk"], S)
        self.bak("2026-12-26T10:00", 20261224, lambda t: kaynak_yaz("isy.quote", t - 90, as_of="2026-12-25 18:05"))
        self.assertEqual(self.r["bulten"]["renk"], S)
        self.assertIn("Yerine İş Yatırım kapanış fiyatı kullanılıyor", self.r["bulten"]["neden"])
        self.bak("2026-12-30T10:00", 20261224, eski)
        self.assertEqual(self.r["bulten"]["renk"], K)
        self.assertEqual(self.r["bulten"]["neden"], "Son 3 işlem gününün verisi eksik")

    def test_bulten_gecikince_viop_ve_tahvil_ertesi_gune_dek_beklenir(self):
        def f(t):
            mdb.ex("UPDATE files SET d=20261224 WHERE src='viop'")
            mdb.ex("UPDATE ttb SET d=20261224")
        self.bak("2026-12-25T22:30", 20261225, f)
        self.assertEqual((self.r["viop"]["renk"], self.r["tahvil"]["renk"]), (Y, Y))
        self.bak("2026-12-26T12:00", 20261225, f)
        self.assertEqual((self.r["viop"]["renk"], self.r["tahvil"]["renk"]), (S, S))

    def test_endeks_yedek_kaynaktan(self):
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE bars SET src=10"))
        self.assertEqual(self.r["endeks"]["renk"], Y)                        # yedek devrede ama veri güncel ve asıl kaynak sağlam: eksik yok

        def f(t):
            mdb.ex("UPDATE bars SET src=10")
            kaynak_yaz("bist.endeks", t - 2 * GUN, last_try=t - 60, last_err=t - 60, kind=errors.BLOCKED, fails=9)
        self.bak("2026-12-27T14:00", 20261225, f)
        self.assertEqual(self.r["endeks"]["renk"], S)
        self.assertIn("Borsa İstanbul endeksleri erişimi reddetti", self.r["endeks"]["neden"])
        self.assertIn("Yerine İş Yatırım grafiği kullanılıyor", self.r["endeks"]["neden"])

    def test_kur_akisi_durunca_uc_satir_birden(self):
        """Döviz, emtia ve endeksler aynı işten beslenir; hafta sonu fiyatın değişmemesi gecikme değildir."""
        def f(t):
            is_yaz("dunya", t - 3 * SA, status="hata", fails=8, last_end=t - 60, msg="CNBC yanıt vermiyor")
            kaynak_yaz("cnbc.quote", t - 3 * SA, last_try=t - 60, last_err=t - 60, kind=errors.TRANSIENT, fails=8)
        self.bak("2026-12-24T14:00", 20261223, f)
        self.assertEqual({k: self.r[k]["renk"] for k in ("dunya", "doviz", "emtia")}, {"dunya": K, "doviz": K, "emtia": K})
        cuma = ts("2026-12-25T23:55")
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE quotes SET ts=? WHERE sym LIKE 'FX:%' OR sym LIKE 'CMD:%'", cuma))
        self.assertEqual((self.r["doviz"]["renk"], self.r["emtia"]["renk"]), (Y, Y))
        self.bak("2026-12-30T14:00", 20261229, lambda t: mdb.ex("UPDATE quotes SET ts=? WHERE sym LIKE 'FX:%'", cuma))
        self.assertEqual(self.r["doviz"]["renk"], S)
        self.assertIn("sonrasında değişmedi", self.r["doviz"]["neden"])

    def test_makro_serilerin_cogu_eskirse(self):
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE series SET updated=? WHERE src LIKE 'evds:%'", t - 40 * SA))
        self.assertEqual((self.r["evds"]["renk"], self.r["fred"]["renk"]), (S, Y))
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE series SET updated=? WHERE src LIKE 'evds:%'", t - 9 * GUN))
        self.assertEqual(self.r["evds"]["renk"], K)

    def test_resmi_kur_yedek_kaynaktan_surer(self):
        """EVDS yanıt vermeyince resmî kurlar TCMB'nin günlük bülteninden okunur: sarı, yedeğin adıyla. Seriler günlerce eskirse yedek kur bunu örtmez."""
        def f(yas, yedek):
            def g(t):
                kaynak_yaz("evds", t - yas, last_try=t - 60, last_err=t - 60, kind=errors.TRANSIENT, fails=4)
                kaynak_yaz("tcmb.kur", t - (300 if yedek else 20 * GUN))
                mdb.ex("UPDATE series SET updated=? WHERE src LIKE 'evds:%'", t - yas)
            return g
        self.bak("2026-12-24T14:00", 20261223, f(5 * SA, True))
        r = self.r["evds"]
        self.assertEqual(r["renk"], S)
        self.assertIn("TCMB EVDS yanıt vermiyor; son 4 deneme başarısız, son başarılı alım 09:00. Yerine resmî kurlarda TCMB'nin günlük kur bülteni kullanılıyor", r["neden"])
        self.assertIn("yeniden denenecek", r["yap"])
        self.bak("2026-12-24T14:00", 20261223, f(5 * SA, False))
        self.assertEqual((self.r["evds"]["renk"], self.r["evds"]["neden"]), (Y, "Son 4 denemede TCMB EVDS yanıt vermiyor; veri yine de güncel, yeniden denenecek"))
        self.bak("2026-12-24T14:00", 20261223, f(9 * GUN, True))
        self.assertEqual(self.r["evds"]["renk"], K)

    def test_haber_yayinlarinin_cogu_susarsa(self):
        from bt.sources.news import FEEDS
        ks = list(FEEDS)
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.many("UPDATE kv SET fetched=? WHERE k=?", [(t - 5 * SA, "news:" + k) for k in ks[:3]]))
        self.assertEqual(self.r["haber"]["renk"], Y)
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.many("UPDATE kv SET fetched=? WHERE k=?", [(t - 5 * SA, "news:" + k) for k in ks[:-4]]))
        self.assertEqual(self.r["haber"]["renk"], S)

    def test_hesaplar_bulteni_beklemez(self):
        """Yeni bülten geldikten sonra göstergelerin hesaplanmasına süre tanınır."""
        def f(once):
            def g(t):
                mdb.ex("UPDATE snap SET d=20261224")
                mdb.ex("UPDATE files SET fetched=? WHERE src='thb'", t - once)
            return g
        self.bak("2026-12-25T20:00", 20261225, f(SA))
        self.assertEqual(self.r["hesap"]["renk"], Y)
        self.bak("2026-12-26T02:00", 20261225, f(6 * SA))
        self.assertEqual(self.r["hesap"]["renk"], S)
        self.assertIn("25 Ara bülteni geldi ama göstergeler hâlâ 24 Ara gününden", self.r["hesap"]["neden"])


class Kaynak(Kurulu):
    def kap(self, once, fails, kind=errors.RATE):
        def f(t):
            is_yaz("kap", t - once, status="hata", fails=fails, last_end=t - 20, next_run=t + 14 * DK, msg="KAP: istek sınırı")
            kaynak_yaz("kap", t - once, last_try=t - 20, last_err=t - 20, kind=kind, fails=fails)
        return f

    def test_429_alan_kap(self):
        """KAP günde bir iki kez iki dakikalığına istek sınırı koyuyor: ışık yanıp sönmez, ayrıntıda not düşer. Yirmi dakika bildirim alınamazsa sarı, iki saatte kırmızı."""
        v = self.bak("2026-12-24T14:00", 20261223, self.kap(3 * DK, 1))
        self.assertEqual((self.r["kap"]["renk"], self.r["kap"]["neden"], v["hukum"]["renk"]), (Y, "Son denemede KAP istek sınırı koydu; veri yine de güncel, yeniden denenecek", Y))
        v = self.bak("2026-12-24T14:00", 20261223, self.kap(21 * DK, 2))
        r = self.r["kap"]
        self.assertEqual(r["renk"], S)
        self.assertIn("KAP istek sınırı koydu", r["neden"])
        self.assertEqual(r["yap"], "Bir şey yapman gerekmiyor; 14 dk sonra yeniden denenecek.")
        self.assertEqual(self.r["kap_arsiv"]["renk"], Y)                     # aynı kaynağın yavaş işleri etkilenmez
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (S, "Çalışıyor, 1 konuda gecikme var: KAP bildirimleri"))
        self.assertEqual(v["hukum"]["alt"], "Ayrıntısı ve ne yapılacağı aşağıda.")          # neden ve yapılacak iş kartta yazar, başlık yinelemez
        v = self.bak("2026-12-24T14:00", 20261223, self.kap(4 * SA, 7))
        self.assertEqual(self.r["kap"]["renk"], K)
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (K, "1 şey çalışmıyor: KAP bildirimleri"))

        def surerken(t):                                                     # yeniden deneme sürerken kırmızı sarıya dönmez
            self.kap(4 * SA, 7)(t)
            is_yaz("kap", t - 4 * SA, last_start=t - 5, last_end=t - 300, status="çalışıyor", fails=7, msg="KAP: istek sınırı")
            kaynak_yaz("kap", t - 600, last_try=t - 300, last_err=t - 300, kind=errors.TRANSIENT, fails=1)
            scheduler.jobs["kap"].running = True
        self.addCleanup(setattr, scheduler.jobs["kap"], "running", False)
        self.bak("2026-12-24T14:00", 20261223, surerken)
        self.assertEqual((self.r["kap"]["renk"], self.r["kap"]["yap"]), (K, "Bir şey yapman gerekmiyor; şu an yeniden deneniyor."))

    def test_yanitsizlik_taze_veriyi_eskitmez(self):
        for n in (1, 2, 3):
            self.bak("2026-12-24T14:00", 20261223, self.kap(9 * DK, n, errors.TRANSIENT))
            self.assertEqual(self.r["kap"]["renk"], Y)
            self.assertIn("veri yine de güncel", self.r["kap"]["neden"])
        self.bak("2026-12-24T14:00", 20261223, self.kap(25 * DK, 3, errors.TRANSIENT))
        self.assertEqual(self.r["kap"]["renk"], S)

    def test_yavas_kaynagin_art_arda_reddi(self):
        """Haftalık takvim günde dört kez sorulur, reddedilince saatte bir yeniden denenir: sabahki liste elde dururken öğleden sonraki retler alarm değildir. Bir gün sürerse söylenir."""
        def f(once, n):
            def g(t):
                kaynak_yaz("takvim", t - once, last_try=t - 20, last_err=t - 20, kind=errors.RATE, fails=n)
                is_yaz("takvim", t - once, status="hata", fails=n, last_start=t - 25, last_end=t - 20, msg="ForexFactory: Kaynak istek sınırı koydu (HTTP 429)")
                kv("takvim", t - min(once, 29 * SA))
                scheduler.up = scheduler.woke = t - 5 * GUN
            return g
        for once, n in ((SA, 1), (8 * SA, 2), (12 * SA, 6)):
            self.bak("2026-12-27T14:00", 20261225, f(once, n))
            self.assertEqual(self.r["takvim"]["renk"], Y, n)
        self.assertIn("Son 6 denemede ForexFactory istek sınırı koydu", self.r["takvim"]["neden"])
        self.bak("2026-12-27T14:00", 20261225, f(31 * SA, 25))
        self.assertEqual((self.r["takvim"]["renk"], self.r["takvim"]["etki"]), (S, "Eldeki veri şimdilik güncel."))

    def test_ekran_acilinca_alinan_kaynak(self):
        """Kendiliğinden denenmeyen kaynakta yaş ölçülmez: son denemesi başarılıysa haftalar geçse de yeşildir, başarısızlığı üç saat sonra alarm olmaktan çıkar."""
        self.bak("2026-12-27T14:00", 20261225, lambda t: kaynak_yaz("coingecko", t - 40 * GUN))
        self.assertEqual(self.r["kripto_deger"]["renk"], Y)
        self.bak("2026-12-27T14:00", 20261225, lambda t: kaynak_yaz("coingecko", t - 40 * GUN, last_try=t - 60, last_err=t - 60, kind=errors.TRANSIENT, fails=1))
        self.assertEqual(self.r["kripto_deger"]["renk"], S)
        self.assertIn("şimdi dene", self.r["kripto_deger"]["yap"])
        self.bak("2026-12-27T14:00", 20261225, lambda t: kaynak_yaz("coingecko", t - 40 * GUN, last_try=t - GUN, last_err=t - GUN, kind=errors.TRANSIENT, fails=1))
        self.assertEqual(self.r["kripto_deger"]["renk"], G)
        self.bak("2026-12-27T14:00", 20261225, lambda t: kaynak_yaz("coingecko", t - 2 * SA, last_try=t - 60, last_err=t - 60, kind=errors.RATE, fails=1))
        self.assertEqual((self.r["kripto_deger"]["renk"], self.r["kripto_deger"]["neden"]), (Y, "Son denemede CoinGecko istek sınırı koydu; veri yine de güncel, ekran açılınca yeniden denenir"))

        def yok(t):
            mdb.ex("DELETE FROM kv WHERE k LIKE 'crypto:%'")
            kaynak_yaz("coingecko", 0, last_ok=None, last_try=t - 60, last_err=t - 60, kind=errors.CONTRACT, fails=3)
        self.bak("2026-12-27T14:00", 20261225, yok)
        self.assertEqual(self.r["kripto_deger"]["renk"], K)

    def test_hic_denenmemis_kaynak_gridir(self):
        def f(t):
            mdb.ex("DELETE FROM health WHERE src IN ('coingecko','bist.viop')")
            mdb.ex("DELETE FROM jobs WHERE name='viop'")
            mdb.ex("DELETE FROM files WHERE src='viop'")
            mdb.ex("DELETE FROM kv WHERE k LIKE 'crypto:%'")
        v = self.bak("2026-12-27T14:00", 20261225, f)
        self.assertEqual((self.r["viop"]["renk"], self.r["kripto_deger"]["renk"]), (G, G))
        self.assertIn("Henüz denenmedi", self.r["viop"]["neden"])
        self.assertIn("Henüz gerekmedi", self.r["kripto_deger"]["neden"])
        self.assertEqual(v["hukum"]["renk"], Y)
        self.assertIn("2 tanesi sırasını bekliyor", v["hukum"]["alt"])

    def test_fon_fiyatlari_sayilir(self):
        """Dünya borsa fonları: iş sırada beklerken de “tamam” yazar; ışığa fiyatı kendi borsasının son kapanışından sonra alınmış fonların payı karar verir."""
        syms = [f"{yurtdisi._grp(m)[0]}:{m}{i}" for m in ("US", "DE", "GB", "FR") for i in range(3)]
        mdb.ex(f"INSERT OR REPLACE INTO wser(inst,m) SELECT id,'ETF' FROM inst WHERE sym IN ({','.join('?' * len(syms))})", *syms)
        self.addCleanup(mdb.ex, "DELETE FROM wser WHERE m='ETF'")

        def f(eski: int, yok: bool = False):
            def g(t):
                for i, s in enumerate(syms):
                    mdb.ex("DELETE FROM quotes WHERE sym=?", s)
                    if not yok:
                        fiyat(s, t - 3 * GUN, 20261223, at=t - (5 * GUN if i < eski else SA))
                is_yaz("etf", t - 60, msg="başka bir dünya borsası işi sürüyor, sırada")
            return g
        for eski, yok, bek in ((0, False, (Y, "12 fondan 12 tanesi güncel", "")), (2, False, (Y, "12 fondan 10 tanesi güncel", "")),
                               (4, False, (S, "12 fondan 8 tanesi güncel", "4 fonun fiyatı son kapanıştan sonra alınamadı")), (0, True, (G, "", "Henüz veri gelmedi"))):
            self.bak("2026-12-26T14:00", 20261225, f(eski, yok))
            self.assertEqual(tuple(self.r["etf"][k] for k in ("renk", "veri", "neden")), bek)

    def test_ulke_verisi(self):
        """Haftada bir bakılan, ayda bir yenilenen listeler: süresinin bir buçuk katını geçen sarı; iş bittiği halde hiç gelmemiş liste de söylenir."""
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE kv SET fetched=? WHERE k LIKE 'imf:%'", t - 36 * GUN))
        self.assertEqual((self.r["imf"]["renk"], self.r["imf"]["son"]), (Y, ts("2026-12-27T14:00") - 90))          # listelerden biri imf: önekiyle saklanmaz, az önce geldi
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE kv SET fetched=? WHERE k='imf:NGDP_RPCH'", t - 60 * GUN))
        self.assertEqual((self.r["imf"]["renk"], self.r["wb"]["renk"], self.r["ulke_faiz"]["renk"]), (S, Y, Y))
        self.assertRegex(self.r["imf"]["neden"], r"^\d+ listeden 1 tanesi yenilenemedi")
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("DELETE FROM kv WHERE k LIKE 'ulke:db:%POP%'"))
        self.assertEqual(self.r["wb"]["renk"], Y)                                             # iş daha bu listeye gelmemiş olabilir
        self.assertRegex(self.r["wb"]["veri"], r"^(\d+) listeden (?!\1 )\d+ tanesi güncel$")

        def yok(t):
            mdb.ex("DELETE FROM kv WHERE k=?", next(q[0] for q in ulke.parcalar() if q[2] == "worldbank"))
            is_yaz("ulke", t - 30, msg="4 parça yenilendi, alınamadı: Dünya Bankası nüfus")
        self.bak("2026-12-27T14:00", 20261225, yok)
        self.assertEqual(self.r["wb"]["renk"], S)
        self.assertIn("1 tanesi alınamadı", self.r["wb"]["neden"])
        self.bak("2026-12-27T14:00", 20261225, lambda t: [mdb.ex("DELETE FROM kv WHERE k LIKE 'ulke:%' OR k LIKE 'imf:%'"), mdb.ex("DELETE FROM jobs WHERE name='ulke'"), mdb.ex("DELETE FROM health WHERE src IN ('imf','worldbank')")])
        self.assertEqual([self.r[k]["renk"] for k in ("imf", "wb", "ulke_faiz")], [G] * 3)

    def test_ilk_alim_ust_uste_basarisizsa_kirmizi(self):
        def f(n):
            def g(t):
                mdb.ex("DELETE FROM kv WHERE k LIKE 'eurobond:%'")
                is_yaz("eurobond", t - 60, last_ok=None, status="hata", fails=n, msg="yanıt boş")
                kaynak_yaz("ziraat", 0, last_ok=None, last_try=t - 60, last_err=t - 60, kind=errors.EMPTY, fails=n)
            return g
        self.bak("2026-12-27T14:00", 20261225, f(1))
        self.assertEqual(self.r["eurobond"]["renk"], S)
        self.bak("2026-12-27T14:00", 20261225, f(3))
        self.assertEqual(self.r["eurobond"]["renk"], K)


class Kosullar(Kurulu):
    def test_denetlenemeyen_alarm_soylenir(self):
        """Alarm işi çalışıyor diye satır yeşil kalmaz: bozuk kayıtlı alarm hiç çalmaz, kullanıcı bunu bilmeli. İleti alarm işinin kendi metninden okunur."""
        from bt.jobs import alerts
        self.addCleanup(udb.ex, "DELETE FROM alerts")
        self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("alarm", t - 20, msg=alerts.run(force=True)))
        self.assertEqual((self.r["alarm"]["renk"], self.r["alarm"]["veri"]), (Y, "kurulu alarm yok"))
        udb.ex("INSERT INTO alerts(sym,field,op,value,note,active,created) VALUES('EQ:THYAO','bilinmeyen','>','1','',1,?)", time.time())
        v = self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("alarm", t - 20, msg=alerts.run(force=True)))
        self.assertEqual((self.r["alarm"]["renk"], self.r["alarm"]["veri"], self.r["alarm"]["neden"]), (S, "1 alarm kurulu", "1 alarm denetlenemiyor"))
        self.assertIn("ALRT", self.r["alarm"]["yap"])
        self.assertEqual((v["hukum"]["baslik"], v["hukum"]["say"][S], v["hukum"]["say"]["uyari"]), ("Çalışıyor, 1 uyarı var: Alarm denetimi", 0, 1))
        self.assertTrue(self.r["alarm"]["uyari"])

    def test_internet_yoksa_tek_kirmizi(self):
        def f(t):
            for i, k in enumerate(("kap", "binance", "cnbc.quote")):
                kaynak_yaz(k, t - 10 * DK, last_try=t - 60 + i, last_err=t - 60 + i, kind=errors.NET, fails=0)
            for k in health.SOURCES:
                if k not in ("kap", "binance", "cnbc.quote"):
                    kaynak_yaz(k, t - 10 * DK, as_of="2026-12-25 18:05" if k == "isy.quote" else None)
        v = self.bak("2026-12-27T14:00", 20261225, f)
        kir = [k for k, x in list(self.r.items()) + list(self.b.items()) if x["renk"] == K]
        self.assertEqual(kir, ["internet"])
        self.assertEqual({x["renk"] for x in v["satir"] if x["grup"] != "Program"}, {G})
        self.assertEqual({x["neden"] for x in v["borsa"]}, {"İnternet bağlantısı bekleniyor"})
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (K, "İnternet bağlantısı yok"))
        self.assertIn("Son yanıt 13:50", v["hukum"]["alt"])
        self.assertEqual((self.r["depo"]["renk"], self.r["yedek"]["renk"]), (Y, Y))          # programın kendi denetimleri sürer

    def test_tek_adresin_bulunamamasi_kesinti_degildir(self):
        t = 1e9
        r = lambda ok, err, kind: {"last_ok": ok, "last_err": err, "kind": kind}
        self.assertEqual(durum.kesik([r(t - 60, 0, None), r(t - 900, t - 5, errors.NET)], t), 0)
        self.assertEqual(durum.kesik([r(t - 60, 0, None)] + [r(t - 900, t - 5, errors.TRANSIENT)] * 3, t), 0)
        self.assertEqual(durum.kesik([r(t - 60, 0, None)] + [r(t - 900, t - 5, errors.TRANSIENT)] * 4, t), t - 60)
        self.assertEqual(durum.kesik([r(None, t - 5, errors.NET)] * 2, t), 1)                # hiç yanıt alınmamış
        self.assertEqual(durum.kesik([r(t - 60, 0, None)] + [r(t - 900, t - 80, errors.NET)] * 3, t), 0)      # ondan sonra biri yanıt verdi
        self.assertEqual(durum.kesik([r(t - 900, t - 80, errors.NET)] * 3, t, bas=t - 30), 0)                  # uyanmadan önceki kesinti
        self.assertEqual(durum.kesik([r(t - 60, t + 9000, errors.NET)] * 3, t), 0)                              # saat ileriyken yazılmış

    def yeni(self, once):
        """Üç gün kapalı kalmış program `once` saniye önce açıldı."""
        def f(t):
            for j in scheduler.jobs.values():
                is_yaz(j.name, t - 3 * GUN, next_run=0)
            for k in health.SOURCES:
                kaynak_yaz(k, t - 3 * GUN, as_of="2026-12-24 11:00" if k == "isy.quote" else None)
            mdb.ex("UPDATE kv SET fetched=?", t - 3 * GUN)
            mdb.ex("UPDATE quotes SET ts=?, fetched=?", t - 3 * GUN, t - 3 * GUN)
            mdb.ex("UPDATE files SET d=20261223")
            scheduler.up = scheduler.woke = t - once
        return f

    def test_yeni_acilista_yanlis_alarm_yok(self):
        v = self.bak("2026-12-27T14:00", 20261223, self.yeni(20))
        self.assertEqual({x["renk"] for x in list(self.r.values()) + list(self.b.values())}, {Y, G})
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (G, "Program yeni açıldı, veriler tazeleniyor"))
        self.assertEqual(self.r["kap"]["neden"], "Tazeleniyor, sırasını bekliyor")
        v = self.bak("2026-12-27T14:00", 20261223, self.yeni(20 * DK))                       # yirmi dakikada hâlâ gelmediyse artık bekleme değildir
        self.assertEqual(self.r["kap"]["renk"], K)
        self.assertEqual(v["hukum"]["renk"], K)

    def test_uyku_donusu(self):
        def f(t):
            self.yeni(5 * GUN)(t)
            scheduler.up, scheduler.woke = t - 5 * GUN, t - 15
        v = self.bak("2026-12-27T14:00", 20261223, f)
        self.assertEqual({x["renk"] for x in list(self.r.values()) + list(self.b.values())}, {Y, G})
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (G, "Bilgisayar yeni uyandı, veriler tazeleniyor"))

        def g(t):                                                                            # ekran, zamanlayıcının ilk turundan önce sordu
            self.yeni(5 * GUN)(t)
            scheduler.up = scheduler.woke = t - 5 * GUN
            scheduler.tick, scheduler.thread = t - 3 * GUN, threading.current_thread()
            durum._duraklama[0] = 0.0
        v = self.bak("2026-12-27T14:00", 20261223, g)
        self.assertNotIn(K, {x["renk"] for x in v["satir"]})
        self.assertEqual(v["hukum"]["baslik"], "Bilgisayar yeni uyandı, veriler tazeleniyor")

    def test_uyaninca_ag_gec_gelirse(self):
        """Uyanıştan sonra kablosuz ağ bir iki dakikada bağlanır (26 Aralık'ta 100 saniye sürdü): o süre kırmızı değil bekleme; gelmezse tek kırmızı."""
        def f(once, *kaynak):
            def g(t):
                self.yeni(5 * GUN)(t)
                scheduler.up, scheduler.woke = t - 5 * GUN, t - once
                for i, (k, j) in enumerate(kaynak):
                    is_yaz(j, t - 3 * GUN, last_start=t - once + 2, last_end=t - once + 30 + i, status="hata", fails=1, msg="Bilgisayarın internet bağlantısı yok gibi görünüyor.")
                    kaynak_yaz(k, t - 3 * GUN, last_try=t - once + 30 + i, last_err=t - once + 30 + i, kind=errors.NET, fails=0)
            return g
        dusen = (("kap", "kap"), ("binance", "kripto"), ("cnbc.quote", "dunya"))
        renkler = lambda: {x["renk"] for x in list(self.r.values()) + list(self.b.values())}
        v = self.bak("2026-12-28T10:30", 20261223, f(32, *dusen[:1]))                          # ilk iş düştü, ikincisi daha denemede
        self.assertEqual((renkler(), self.r["kap"]["renk"], self.r["kap"]["neden"]), ({Y, G}, G, "İnternet bağlantısı bekleniyor"))
        v = self.bak("2026-12-28T10:30", 20261223, f(100, *dusen))
        self.assertEqual(renkler(), {Y, G})
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (G, "İnternet bağlantısı bekleniyor"))
        self.assertIn("Bilgisayar yeni uyandı", v["hukum"]["alt"])
        self.assertEqual((self.r["internet"]["renk"], self.r["internet"]["neden"]), (G, "Bilgisayar yeni uyandı; bağlantı bekleniyor"))
        v = self.bak("2026-12-28T10:30", 20261223, f(200, *dusen))
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"], [k for k, x in self.r.items() if x["renk"] == K]), (K, "İnternet bağlantısı yok", ["internet"]))
        im = mdb._mark()
        self.addCleanup(lambda: im.exists() and im.unlink())
        im.write_text("malformed")                                                            # beklerken başka bir arıza varsa saklanmaz
        v = self.bak("2026-12-28T10:30", 20261223, f(100, *dusen))
        self.assertEqual(v["hukum"]["baslik"], "1 şey çalışmıyor: Veritabanı")

    def test_uykuda_kopan_is_gecikme_sayilmaz(self):
        """Kapak kapanırken süren istek uyanınca düşer; iş saatler önce başlamış görünür. İkisi de arıza değildir."""
        def f(t):
            self.yeni(5 * GUN)(t)
            scheduler.up, scheduler.woke = t - 5 * GUN, t - 60
            is_yaz("kap", t - 9 * SA, last_start=t - 9 * SA, last_end=t - 25, status="hata", fails=1, msg="KAP: 30 sn içinde yanıt gelmedi")
            kaynak_yaz("kap", t - 9 * SA, last_try=t - 25, last_err=t - 25, kind=errors.TRANSIENT, fails=1)
            is_yaz("kap_islem", t - 11 * SA, last_start=t - 9 * SA, status="çalışıyor")
            scheduler.jobs["kap_islem"].running = True
        self.addCleanup(setattr, scheduler.jobs["kap_islem"], "running", False)
        self.bak("2026-12-28T10:30", 20261223, f)
        self.assertEqual({k: self.r[k]["renk"] for k in ("kap", "kap_arsiv", "isler")}, {"kap": G, "kap_arsiv": G, "isler": Y})

        def yeniden(t):                                                                       # kopan iş hemen yeniden başladı ve sürüyor
            f(t)
            is_yaz("kap_islem", t - 11 * SA, last_start=t - 20, last_end=t - 25, status="çalışıyor", fails=1)
        self.bak("2026-12-28T10:30", 20261223, yeniden)
        self.assertEqual((self.r["kap_arsiv"]["renk"], self.r["kap_arsiv"]["neden"]), (G, "Şu an alınıyor"))

    def test_saat_ileri_gidip_duzelince(self):
        """Saat bir gün ileriyken yazılmış kayıtlar: ne gecikme ne kesinti sayılır."""
        def f(t):
            mdb.ex("UPDATE health SET last_ok=?, last_try=?", t + GUN, t + GUN)
            mdb.ex("UPDATE jobs SET last_ok=?, last_end=?, next_run=?", t + GUN, t + GUN, t + 2 * GUN)
            mdb.ex("UPDATE kv SET fetched=? WHERE k NOT LIKE 'durum:%'", t + GUN)
            mdb.ex("UPDATE health SET last_err=?, kind=? WHERE src IN ('ecb','tefas','fred')", t + 2 * GUN, errors.NET)
        self.bak("2026-12-27T14:00", 20261225, f)
        self.assertEqual(self.renkler(), {})

    def test_veri_toplamayan_pencere(self):
        """--no-jobs: işler durmuş görünmez; ışıklar toplamanın sürdüğü son ana göre hesaplanır."""
        def f(once):
            def g(t):
                scheduler.mode = "kapali"
                kv(jobs.PULSE, t - once, json.dumps({"up": t - GUN, "woke": 0, "back": 0}))
                for j in scheduler.jobs.values():
                    is_yaz(j.name, t - once - 60)
                mdb.ex("UPDATE health SET last_ok=?, last_try=?", t - once - 60, t - once - 60)
            return g
        v = self.bak("2026-12-27T14:00", 20261225, f(5 * SA))
        self.assertEqual(v["mod"], "kapali")
        self.assertEqual(self.renkler(), {"internet": G, "isler": G, "alarm": G})
        self.assertIn("--no-jobs", self.r["isler"]["neden"])
        self.assertEqual(v["hukum"]["renk"], Y)
        self.assertIn("ışıklar son toplama anına (09:00) göre", v["hukum"]["alt"])
        v = self.bak("2026-12-27T14:00", 20261225, f(3 * GUN))
        self.assertEqual((v["hukum"]["renk"], v["hukum"]["baslik"]), (G, "Veri toplama kapalı"))
        v = self.bak("2026-12-27T14:00", 20261225, f(30))                                     # nabız taze: başka bir pencere topluyor
        self.assertEqual((v["mod"], v["hukum"]["renk"], self.r["isler"]["renk"], self.r["alarm"]["renk"]), ("baska", Y, Y, Y))

    def test_bozuk_veritabani(self):
        im = mdb._mark()
        self.addCleanup(lambda: im.exists() and im.unlink())
        v = self.bak("2026-12-27T14:00", 20261225, lambda t: im.write_text("malformed"))
        self.assertEqual(self.r["depo"]["renk"], K)
        self.assertIn("kendiliğinden onarılır", self.r["depo"]["yap"])
        self.assertEqual(v["hukum"]["baslik"], "1 şey çalışmıyor: Veritabanı")
        im.unlink()
        with mock.patch.object(udb, "recovered", "user.db bozuktu, kenara alındı."):
            self.bak("2026-12-27T14:00", 20261225)
            self.assertEqual(self.r["depo"]["renk"], S)

        def yazilamaz(t):
            scheduler.unwritable = "disk dolu"
        self.bak("2026-12-27T14:00", 20261225, yazilamaz)
        self.assertEqual(self.r["depo"]["renk"], K)

    def test_disk(self):
        for gb, renk in ((50, Y), (1.2, S), (0.2, K)):
            with mock.patch("shutil.disk_usage", lambda p: mock.Mock(free=gb * 1073741824)):
                self.bak("2026-12-27T14:00", 20261225)
            self.assertEqual(self.r["disk"]["renk"], renk, gb)

    def test_zamanlayici(self):
        def f(t):
            scheduler.thread = threading.Thread(target=lambda: None)                         # hiç başlamamış: yaşamıyor
        v = self.bak("2026-12-27T14:00", 20261225, f)
        self.assertEqual(self.r["isler"]["renk"], K)
        self.assertIn("Arka plan işleri", v["hukum"]["baslik"])
        self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("kalite", t - 60, last_ok=t - SA, status="hata", fails=3, msg="KeyError: 'x'"))
        self.assertEqual(self.r["isler"]["renk"], S)
        self.assertIn("“Veri denetimi” işi programın kendi hatası yüzünden tamamlanamıyor", self.r["isler"]["neden"])
        self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("haber", t - 60, status="hata", fails=3, msg="Kaynak yanıt vermiyor"))
        self.assertEqual(self.r["isler"]["renk"], Y)                                         # kaynağın sorunu programın sorunu değildir

    def test_duran_dongu_iki_bakista_anlasilir(self):
        o = lambda t: durum.Ortam(t, t)
        t = 1e9
        with mock.patch.object(scheduler, "thread", threading.current_thread()), mock.patch.object(scheduler, "tick", t - 600):
            durum._duraklama[0] = 0.0
            self.assertFalse(durum._durdu(o(t)))                                              # uykudan yeni uyanmış olabilir
            self.assertFalse(durum._durdu(o(t + 5)))
            self.assertTrue(durum._durdu(o(t + 30)))
        durum._duraklama[0] = 0.0

    def test_yedek_ve_kalite_ve_ekran(self):
        def eski(t):
            self.dosya.stat.return_value.st_mtime = t - 3 * GUN
        self.bak("2026-12-27T14:00", 20261225, eski)
        self.assertEqual(self.r["yedek"]["renk"], S)

        def k(t):
            from bt.jobs.ingest import quarantine
            for i in (0, 1, 2, 0, 1, 2):                                                      # aynı bülten hafta sonu boyunca her akşam yeniden denetlenir
                quarantine("fiyat", f"ABC{i}@20261225", "marj dışı", {})
            self.assertEqual(mdb.val("SELECT COUNT(*) FROM quarantine"), 3)
        self.bak("2026-12-27T14:00", 20261225, k)
        self.assertEqual(self.r["kalite"]["renk"], S)
        self.assertEqual(self.r["kalite"]["neden"], "3 kayıt kurala uymuyor: ABC2, ABC1, ABC0")
        self.assertIn("bu hisselerde", self.r["kalite"]["etki"])
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("INSERT INTO quarantine(at,src,key,reason) VALUES(?,'bist.endeks','XU030','Üye sayısı 30 iken 4 geldi')", t - SA))
        self.assertEqual((self.r["kalite"]["renk"], self.r["kalite"]["neden"]), (S, "Borsa İstanbul endeksleri eksik liste gönderdi, eldeki korundu (Üye sayısı 30 iken 4 geldi)"))
        self.assertIn("Bir şey yapman gerekmiyor", self.r["kalite"]["yap"])
        def gece(t):                                                                          # bülten akşamki denetimden sonra geldi: denetlenen gün önceki gündür
            is_yaz("kalite", ts("2026-12-28T19:40"))
            mdb.ex("INSERT INTO files(src,d,status,fetched) VALUES('thb',20261228,'ok',?)", ts("2026-12-29T00:13"))
        self.bak("2026-12-29T00:20", 20261225, gece, once=8 * SA)
        self.assertEqual(self.r["kalite"]["veri"], "25 Ara verisi dün 19:40 denetlendi")
        bozuk = lambda cok: lambda t: kv(durum.EKRAN, t - SA, json.dumps({"n": 80, "bos": 1, "yarim": "", "bad": [{"code": "RV", "why": "KeyError: 'fk'", "cok": cok}]}))
        self.bak("2026-12-27T14:00", 20261225, bozuk(True))
        self.assertEqual((self.r["ekran"]["renk"], self.r["ekran"]["neden"]), (K, "Açılmayan ekran: RV (KeyError: 'fk')"))
        self.bak("2026-12-27T14:00", 20261225, bozuk(False))
        self.assertEqual(self.r["ekran"]["renk"], S)
        with mock.patch.dict(fn.BROKEN, {"dunya": "SyntaxError"}):
            self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual(self.r["ekran"]["renk"], K)

    def test_sonradan_gelen_kayit_uyariyi_kaldirir(self):
        """Temettü ya da bölünme kaydı bültenden sonra gelebilir: gelince o gün yeniden sınanır, uyan kayıt karantinadan çıkar ve ışık üç gün beklemeden yeşile döner."""
        from bt.jobs import derived, ingest
        from bt.model import ca
        kod = {"QTEM": (96.5, "K|06"), "QBOL": (50.0, ""), "QYOK": (97.0, "K|06"), "QTAM": (101.0, "")}          # temettü, bölünme, kaydı hiç gelmeyen, olağan
        def temizle():
            for k in kod:
                i = inst.iid("EQ:" + k)
                for x in ("bars", "bist"):
                    mdb.ex(f"DELETE FROM {x} WHERE inst=?", i)
                mdb.ex("DELETE FROM ca WHERE code=?", k)
            mdb.ex("DELETE FROM inst WHERE sym LIKE 'EQ:Q%'")
            mdb.ex("DELETE FROM files WHERE src='ca'")
            inst.clear()
            ca.clear()
        self.addCleanup(temizle)
        kayit = lambda code, typ, **x: dict({k: None for k in ("paid", "bonus", "cash", "cash_net", "price", "cap0", "cap1", "factor", "descr", "note", "target", "target_d")}, code=code, d=20261225, typ=typ, **x)
        gelen = [kayit("QTEM", "TEMETTU", cash=3.5), kayit("QBOL", "BEDELSIZ", bonus=1.0)]

        def isik():
            durum.unut()
            return next((x["renk"], x["neden"]) for x in durum.bak(0)["satir"] if x["id"] == "kalite")
        self.dosya.stat.return_value.st_mtime = ts("2026-12-25T13:00")
        t = ts("2026-12-25T19:40")
        with saat(t):
            doldur(t, 20261225)
            for k, (c, isaret) in kod.items():
                mdb.ex("INSERT INTO inst(sym,kind,code,name,ccy,grp,active,first_d) VALUES(?,'EQ',?,?,'TRY','',1,20260105)", "EQ:" + k, k, k)
                inst.clear()
                i = inst.iid("EQ:" + k)
                mdb.many("INSERT INTO bars(inst,d,o,c,src) VALUES(?,?,?,?,1)", [(i, 20261224, 100.0, 100.0), (i, 20261225, c, c)])
                mdb.ex("INSERT INTO bist(inst,d,prev,flags) VALUES(?,20261225,100,?)", i, isaret)
            mdb.many("INSERT OR REPLACE INTO files(src,d,status,fetched) VALUES('ca',?,'ok',?)", [(y, t) for y in range(2001, 2026)])
            ca.clear()
            self.assertEqual(derived.quality(None), "3 şüpheli kayıt")
            self.assertEqual(derived.quality(None), "3 şüpheli kayıt")                        # yinelenen denetim çoğaltmaz
            self.assertEqual({(s, k) for s, k in mdb.tuples("SELECT src,key FROM quarantine")}, {("sermaye", "QTEM@20261225"), ("fiyat", "QBOL@20261225"), ("sermaye", "QYOK@20261225")})
            self.assertEqual(isik()[0], S)
        t = ts("2026-12-28T04:52")
        with saat(t):
            mdb.ex("INSERT INTO files(src,d,status,fetched) VALUES('thb',20261228,'ok',?)", t - 60)          # araya yeni bülten girmiş olsa da eski gün yeniden sınanır
            is_yaz("kalite", t - 9 * SA)
            with mock.patch.object(ingest.isy, "corporate_actions", lambda y: gelen if y == 2026 else []):
                ingest.corporate(jobs.Context(scheduler.jobs["sermaye"], threading.Event()))
            self.assertEqual(mdb.val("SELECT next_run FROM jobs WHERE name='kalite'"), 0)                    # denetim akşamı beklemez
            self.assertEqual(derived.quality(None), "temiz, düzelen 2 kayıt karantinadan çıktı")
            self.assertEqual(mdb.tuples("SELECT src,key,at FROM quarantine"), [("sermaye", "QYOK@20261225", ts("2026-12-25T19:40"))])          # düzelmeyen, ilk görüldüğü anla kalır
            self.assertEqual(isik(), (S, "1 kayıt kurala uymuyor: QYOK"))
            with mock.patch.object(ingest.isy, "corporate_actions", lambda y: gelen + [kayit("QYOK", "TEMETTU", cash=3.0)] if y == 2026 else []):
                ingest.corporate(jobs.Context(scheduler.jobs["sermaye"], threading.Event()))
            self.assertEqual(derived.quality(None), "temiz, düzelen 1 kayıt karantinadan çıktı")
            self.assertEqual(isik(), (Y, ""))
            self.assertEqual(derived.quality(None), "temiz")

    def test_bozulan_tek_olcu_sayfayi_dusurmez(self):
        x = [s._replace(olc=lambda b, o: 1 / 0) if s.id == "viop" else s for s in durum.KATALOG]
        with mock.patch.object(durum, "KATALOG", tuple(x)), self.assertLogs("bt", "ERROR"):
            self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual((self.r["viop"]["renk"], self.r["tahvil"]["renk"]), (S, Y))


class KapaliKaynak(Kurulu):
    """Kullanıcının ayarlardan kapattığı kaynak arıza değildir: gri kalır, ayrı sayılır, denenmez, hükmü bozmaz."""

    def kapat(self, *k: str) -> None:
        settings.set("kapali", " ".join(k))
        self.addCleanup(settings.set, "kapali", "")

    def test_sorun_sayilmaz(self):
        self.kapat("isy", "tefas")

        def boz(t):
            for k in ("isy.quote", "isy.fin", "tefas"):                                       # kapatılmadan önce başarısızdı
                kaynak_yaz(k, t, last_ok=t - 9 * GUN, last_err=t, fails=9, kind=errors.BLOCKED)
            is_yaz("mali", t, last_ok=t - 9 * GUN, status="hata", msg="İş Yatırım erişimi reddetti", fails=4)
        h = self.bak("2026-12-27T14:00", 20261225, boz)["hukum"]
        kap = {k for k, x in self.r.items() if x.get("kapali")}
        self.assertEqual(kap, {"kotasyon", "grafik", "mali", "sermaye", "yabanci", "tahmin", "fon", "fon_buyukluk"})
        self.assertEqual({k: v for k, v in self.renkler().items() if k not in kap}, {})
        self.assertEqual((h["renk"], h["baslik"], h["say"]["kapali"], h["say"][G]), (Y, "Her şey yolunda", 8, 0))
        self.assertIn("8 tanesi kapalı duran kaynaklardan", h["alt"])
        q = self.r["mali"]
        self.assertEqual((q["renk"], q["neden"], q["dene"], q["sira"]), (G, "İş Yatırım ayarlardan kapalı; veri en son alındığı hâliyle durur", False, None))
        self.assertIn("AYAR", q["yap"])

    def test_kapatilan_hicbir_kaynak_sari_ya_da_kirmizi_olmaz(self):
        """Her kaynak tek tek, dokuz gündür reddedilirken kapatılır: DURUM'da ve SRC tablosunda gri “kapalı” görünür, kalan satırların rengi değişmez."""
        fn.load_all()
        from bt.fn import durum as ekran
        t = ts("2026-12-27T14:00")
        self.bak("2026-12-27T14:00", 20261225)
        temel = self.renkler()
        for g in dict.fromkeys(k.split(".")[0] for k in health.SOURCES):
            with self.subTest(g):
                ks = [k for k in health.SOURCES if k.split(".")[0] == g]
                self.kapat(g)
                h = self.bak("2026-12-27T14:00", 20261225, lambda t: [kaynak_yaz(k, t, last_ok=t - 9 * GUN, last_err=t, fails=9, kind=errors.BLOCKED) for k in ks])["hukum"]
                self.assertEqual({s.id for s in durum.KATALOG if s.kaynak in ks and (self.r[s.id]["renk"], self.r[s.id].get("kapali")) != (G, True)}, set())
                self.assertEqual({k: v for k, v in self.renkler().items() if v in (S, K) and temel.get(k) != v}, {})
                self.assertIn(h["renk"], (Y, G))
                with saat(t):
                    tablo = next(x for x in ekran._ayrinti() if x.get("title") == "Kaynaklar")
                st = {r["src"]["v"]: r["st"] for r in tablo["rows"]}
                self.assertEqual({(st[health.SOURCES[k][0]]["v"], st[health.SOURCES[k][0]]["c"]) for k in ks}, {("○ ayarlardan kapalı", "d-gri")})

    def test_yedegi_varsa_yazilir(self):
        self.kapat("bist")
        self.bak("2026-12-29T11:00", 20261225, lambda t: kaynak_yaz("isy.quote", t - 60, as_of="2026-12-29 10:44"))
        self.assertIn("yerine İş Yatırım kapanış fiyatı kullanılıyor", self.r["bulten"]["neden"])
        self.assertTrue(self.b["TR"]["kapali"])

    def test_borsa_ancak_butun_kaynaklari_kapaliysa_kapali(self):
        self.kapat("cnbc")
        self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual({k for k, x in self.b.items() if x.get("kapali")}, {b.id for b in borsa.every() if b.cnbc and not b.served})
        self.kapat("cnbc", "yahoo")
        h = self.bak("2026-12-27T14:00", 20261225)["hukum"]
        self.assertEqual({k for k, x in self.b.items() if not x.get("kapali")}, {"TR"})
        self.assertEqual(self.b["DE"]["neden"], "CNBC ve Yahoo Finance ayarlardan kapalı; veri en son alındığı hâliyle durur")
        self.assertEqual(h["renk"], Y)

    def test_baglanti_acik_kaynakla_sinanir(self):
        self.kapat("binance")
        self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual((self.r["internet"]["renk"], self.r["internet"]["isler"]), (Y, ["dunya"]))
        self.kapat("binance", "cnbc", "kap")
        self.bak("2026-12-27T14:00", 20261225, lambda t: mdb.ex("UPDATE health SET last_ok=?", t - 2 * SA))
        self.assertEqual((self.r["internet"]["renk"], self.r["internet"]["dene"]), (G, False))

    def test_eski_basarisizligi_internet_yok_saydirmaz(self):
        def boz(t):
            mdb.ex("UPDATE health SET last_ok=?", t - SA)
            for k in ("kap", "binance"):
                kaynak_yaz(k, t - 60, last_ok=t - SA, last_err=t - 60, kind=errors.NET)
        self.bak("2026-12-27T14:00", 20261225, boz)
        self.assertEqual(self.r["internet"]["renk"], K)
        self.kapat("kap", "binance")
        self.bak("2026-12-27T14:00", 20261225, boz)
        self.assertNotEqual(self.r["internet"]["renk"], K)

    def test_elle_denenmez(self):
        self.kapat("kap")
        self.bak("2026-12-27T14:00", 20261225)
        with saat(ts("2026-12-27T14:00")), self.assertRaises(UserError) as e:
            fn.ACTIONS["durum"]({"k": "kap"})
        self.assertIn("KAP ayarlardan kapalı", str(e.exception))


class Borsalar(Kurulu):
    def gunler(self, m: str, gun: int, idx: int = 0, at: float = 0):
        def f(t):
            for i in range(3):
                fiyat(f"{'US' if m == 'US' else 'INT'}:{m}{i}", at or t - 90, gun, at=at or t - 90)
            b = borsa.need(m)
            if b.idx:
                fiyat(b.idx, at or t - 90, idx or gun, at=at or t - 90)
        return f

    def test_25_aralikta_almanya_kapali_istanbul_acik(self):
        """Almanya 24 ve 25 Aralık'ta kapalı: hisseler de endeks de 23'ünde kalır, alım kapanıştan sonra yapılmıştır. Istanbul o gün açıktır."""
        self.bak("2026-12-27T14:00", 20261225, self.gunler("DE", 20261223))
        self.assertEqual((self.b["DE"]["renk"], self.b["DE"]["gun"]), (Y, 20261223))
        self.assertIn("tatil", self.b["DE"]["neden"])
        self.assertEqual((self.b["TR"]["renk"], self.b["TR"]["gun"], self.b["TR"]["neden"]), (Y, 20261225, ""))

    def test_endeks_ilerde_hisseler_geride(self):
        self.bak("2026-12-27T14:00", 20261225, self.gunler("TH", 20261224, 20261225))
        self.assertEqual(self.b["TH"]["renk"], S)
        self.assertIn("Ana endeks 25 Ara gününde ama hisselerin çoğunun fiyatı 24 Ara gününde", self.b["TH"]["neden"])
        self.assertIn("bir sonraki kapanışından sonra", self.b["TH"]["yap"])                  # kapanıştan sonra bir kez alındı; o gün yeniden sorulmaz
        self.assertFalse(self.b["TH"]["dene"])

    def test_tatil_ertesi_seans_acilinca(self):
        """Pazartesi Frankfurt açılınca endeks 28 Aralık'a geçer, hisseler kapanışa dek son işlem gününde kalır. 25 Aralık'ta seans olup olmadığını endeksin kendi geçmişi söyler."""
        def f(m, gun, *cubuk):
            def g(t):
                self.gunler(m, gun, 20261228, at=ts("2026-12-26T02:00"))(t)
                for d in cubuk:
                    mdb.ex("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,100,1)", inst.iid(borsa.need(m).idx), d)
            return g
        self.addCleanup(mdb.ex, "DELETE FROM bars WHERE src=1")
        for m, an in (("DE", "2026-12-28T12:00"), ("HK", "2026-12-28T06:00"), ("US", "2026-12-28T18:00")):
            self.bak(an, 20261225, f(m, 20261223, 20261222, 20261223, 20261228))
            self.assertEqual(self.b[m]["renk"], Y, m)
            self.assertIn("23 Ara sonrasında işlem görünmüyor; büyük olasılıkla tatil", self.b[m]["neden"])
            self.bak(an, 20261225, f(m, 20261223, 20261223, 20261225, 20261228))                # endeks o gün işlem görmüş: hisseler gerçekten geride
            self.assertEqual(self.b[m]["renk"], S, m)
            self.assertIn("Ana endeks 25 Ara gününde", self.b[m]["neden"])

    def test_ortak_sirada_bekleyen_borsa(self):
        """Uyanıştan sonra uzun süren başka bir borsa işi sırayı tutuyorsa kapanışlar gecikmiş değil sıradadır. İleti, işin kendi metninden tanınır."""
        from bt.jobs import borsalar
        with borsalar._lane:
            msg = borsalar.close(mock.Mock())

        def f(once, **k):
            def g(t):
                self.gunler("DE", 20261222, at=ts("2026-12-22T23:30"))(t)
                is_yaz("borsalar", t - 40, msg=msg, **k)
                scheduler.up, scheduler.woke = t - 5 * GUN, t - once
            return g
        self.bak("2026-12-27T14:00", 20261225, f(30 * DK))
        self.assertEqual((self.b["DE"]["renk"], self.b["DE"]["neden"]), (G, "Sırada; borsalar tek tek alınıyor"))
        self.bak("2026-12-27T14:00", 20261225, f(4 * SA))
        self.assertNotEqual(self.b["DE"]["renk"], G)

    def test_kapanis_alinmamissa(self):
        eski = ts("2026-12-22T23:30")
        for m, renk in (("US", K), ("DE", S)):                                                # üç iş günü geride: ABD ya da izlenen borsa kırmızı, ötekiler en çok sarı
            with mock.patch.object(yurtdisi, "followed", lambda: []):
                v = self.bak("2026-12-27T14:00", 20261225, self.gunler(m, 20261222, at=eski))
            self.assertEqual(self.b[m]["renk"], renk, m)
            self.assertTrue(self.b[m]["dene"])
        self.assertEqual(v["hukum"]["baslik"], "Çalışıyor, 1 konuda gecikme var: dünya borsaları (Almanya)")
        with mock.patch.object(yurtdisi, "followed", lambda: ["DE"]):
            self.bak("2026-12-27T14:00", 20261225, self.gunler("DE", 20261222, at=eski))
        self.assertEqual(self.b["DE"]["renk"], K)

        def acilis(t):
            self.gunler("DE", 20261222, at=eski)(t)
            is_yaz("borsalar", t - 3 * GUN)
            scheduler.up = scheduler.woke = t - 30
        self.bak("2026-12-27T14:00", 20261225, acilis)
        self.assertEqual(self.b["DE"]["renk"], G)

    def test_kapanistan_sonra_uc_saat_beklenir(self):
        """Frankfurt İstanbul saatiyle 19:30'da kapanır; 20:30'da önceki günün verisi yeşildir."""
        self.bak("2026-12-22T20:30", 20261221, self.gunler("DE", 20261221))
        self.assertEqual(self.b["DE"]["renk"], Y)

    def test_yarida_kalan_alim_yesil_gorunmez(self):
        """Gün, hisselerin beşte biriyle ilerler. Kalanı önceki kapanıştaysa kutu yeşil olmaz; kaynağın artık vermediği birkaç kod ise sorun sayılmaz."""
        for i in range(3, 13):
            mdb.ex("INSERT INTO inst(sym,kind,code,name,ccy,grp,active,meta) VALUES(?,'INT',?,'Yarım','EUR','DE',1,'{}')", f"INT:DE{i}", f"DE{i}")
        self.addCleanup(mdb.ex, "DELETE FROM inst WHERE name='Yarım'")

        def alim(n: int, eski: str = "2026-12-21T20:00", gun: int = 20261221):
            def f(t):
                for i in range(13):
                    fiyat(f"INT:DE{i}", t - 90 if i < n else ts(eski), 20261222 if i < n else gun)
            return f
        self.bak("2026-12-22T23:30", 20261222, alim(4))
        self.assertEqual((self.b["DE"]["renk"], self.b["DE"]["gun"], self.b["DE"]["dene"]), (S, 20261222, True))
        self.assertIn("9 hissenin 22 Ara kapanışı henüz alınmadı", self.b["DE"]["neden"])
        self.assertIn("yeniden denenecek", self.b["DE"]["yap"])

        def bitti(t):                                                                         # alım tamamlandı, kaynak çoğunu göndermedi: o kapanış yeniden sorulmaz
            alim(4)(t)
            kv("wq:DE", t - 90)
        self.bak("2026-12-22T23:30", 20261222, bitti)
        self.assertEqual((self.b["DE"]["renk"], self.b["DE"]["neden"], self.b["DE"]["dene"]), (S, "Kaynaklar 9 hissenin 22 Ara kapanışını vermedi", False))
        self.assertIn("bir sonraki kapanışından sonra", self.b["DE"]["yap"])
        self.bak("2026-12-22T23:30", 20261222, alim(10))
        self.assertEqual((self.b["DE"]["renk"], self.b["DE"]["yok"]), (Y, 0))
        self.bak("2026-12-22T23:30", 20261222, alim(0, "2026-12-22T18:00", 20261222))           # yalnız seans içi fiyat var
        self.assertEqual(self.b["DE"]["renk"], S)
        self.assertIn("eldeki fiyatlar seans içinden", self.b["DE"]["neden"])

        def acilis(t):
            alim(4)(t)
            is_yaz("borsalar", t - 3 * GUN)
            scheduler.up = scheduler.woke = t - 30
        self.bak("2026-12-22T23:30", 20261222, acilis)
        self.assertEqual(self.b["DE"]["renk"], G)
        settings.set("kapali", "yahoo")                                                       # kullanıcı bir kaynağı kapattıysa kalanın verdiğiyle yetinilir
        self.addCleanup(settings.set, "kapali", "")
        self.bak("2026-12-22T23:30", 20261222, alim(4))
        self.assertEqual(self.b["DE"]["renk"], Y)

    def test_haftalarca_fiyat_gelmezse(self):
        self.bak("2026-12-27T14:00", 20261225, self.gunler("LV", 20261201))
        self.assertEqual(self.b["LV"]["renk"], S)
        self.assertIn("iş günüdür yeni fiyat vermiyor", self.b["LV"]["neden"])

    def test_pazar_acik_ulke(self):
        b = borsa.need("SA")
        self.assertEqual(durum._is_gunu(b, 20261224, 20261227), 1)                            # Riyad cuma ve cumartesi kapalı, pazar açık
        self.assertEqual(durum._is_gunu(borsa.need("DE"), 20261224, 20261227), 1)

    def test_liste_inmemisse_gri(self):
        mdb.ex("UPDATE inst SET active=0 WHERE kind='INT' AND grp='NZ'")
        self.addCleanup(mdb.ex, "UPDATE inst SET active=1 WHERE kind='INT' AND grp='NZ'")
        self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual(self.b["NZ"]["renk"], G)


class Kapsam(Kurulu):
    def test_kodda_istek_atilan_her_kaynagin_adi_var(self):
        """fetch("ad", …) ile istek atılan her ad SOURCES listesinde, listedeki her ad da kodda kullanılıyor olmalı."""
        kod = {m for p in (KOK / "bt").rglob("*.py") for m in re.findall(r"""\bfetch\(\s*["']([a-z_.]+)["']""", p.read_text(encoding="utf-8"))}
        self.assertEqual(kod - set(health.SOURCES), set(), "health.SOURCES listesinde adı yok")
        self.assertEqual({k for k in health.SOURCES if k.split(".")[0] not in YOK} - kod, set(), "artık istek atılmıyor")

    def test_her_kaynak_ve_her_is_sayfada(self):
        gor = {k for s in durum.KATALOG for k in (s.kaynak,) + s.yan if k}
        self.assertEqual(set(health.SOURCES) ^ gor, set(), "her kaynak durum.KATALOG'da bir satırın kaynağı ya da yardımcısı olmalı")
        self.assertEqual(set(health.SOURCES) ^ set(durum.ALAN), set(), "her kaynağı hangi işin aldığı durum.ALAN'da yazmalı")
        self.assertEqual({j for v in durum.ALAN.values() for j in v} - set(scheduler.jobs), set())
        self.assertEqual({j for s in durum.KATALOG for j in s.isler} - set(scheduler.jobs), set())
        for s in durum.KATALOG:
            self.assertIn(s.grup, durum.GRUPLAR)
            for e in s.ekranlar:
                self.assertIn(e.split()[0], fn.REG, s.id)
        self.assertEqual(durum.BY["yedek"].ekranlar, ["AYAR yedek"])
        self.assertEqual({x for x in durum.DENE} - set(durum.BY), set())

    def test_yeni_is_sessizce_denetimsiz_kalmaz(self):
        with mock.patch.dict(scheduler.jobs, {"yeni": jobs.Job("yeni", "Yeni iş", lambda c: "", every=SA)}):
            self.bak("2026-12-27T14:00", 20261225)
            self.assertEqual((self.r["is:yeni"]["grup"], self.r["is:yeni"]["renk"]), ("Öteki", Y))
            self.bak("2026-12-27T14:00", 20261225, lambda t: is_yaz("yeni", t - 9 * SA, status="hata", fails=4, last_end=t - 60, msg="olmadı"))
            self.assertEqual(self.r["is:yeni"]["renk"], S)

    def test_is_sonucu_ekranin_yazimiyla(self):
        from bt.fn.durum import _binlik
        for a, b in (("12029 sembol", "12.029 sembol"), ("631 hisse, 25 Ara 2026", "631 hisse, 25 Ara 2026"), ("user-20261226.db", "user-20261226.db"), ("1.250 satır, 2026-12-25", "1.250 satır, 2026-12-25"), ("5306 kurul, 3588 iştirak", "5.306 kurul, 3.588 iştirak")):
            self.assertEqual(_binlik(a), b)

    def test_ekranlar(self):
        self.bak("2026-12-27T14:00", 20261225)
        self.assertEqual({fn.lookup(x).code for x in ("DURUM", "SAGLIK", "sağlık", "STATUS")}, {"DURUM"})
        self.assertEqual({fn.lookup(x).code for x in ("SRC", "JOBS")}, {"SRC"})
        a, b, c = fn.run("DURUM", {}), fn.run("SRC", {}), fn.run("DURUM", {"g": "ayrinti"})
        self.assertEqual([x["t"] for x in a["blocks"]], ["custom"])
        d = a["blocks"][0]["data"]
        self.assertTrue({"hukum", "satir", "borsa", "serit", "dene", "adlar"} <= set(d))
        json.dumps(d, allow_nan=False)
        for x in (b, c):
            self.assertEqual([y["title"] for y in x["blocks"] if y["t"] == "table"], ["Kaynaklar", "Arka plan işleri", "Karantina: kurala uymayan kayıtlar"])
        t = next(y for y in b["blocks"] if y.get("title") == "Kaynaklar")
        self.assertEqual(len(t["rows"]), len(health.SOURCES))
        y = next(r for r in t["rows"] if r["src"]["v"] == "Yahoo Finance")
        self.assertIn("Dünya borsaları, kapanış", y["job"])
        self.assertIn("RV", y["fn"].split())

    def test_soz_ile_acilir(self):
        from bt.fn import _komut
        for x in ("sorun var mı", "Sorun var mı?", "çalışıyor mu", "her şey çalışıyor mu", "her şey yolunda mı", "durum", "status", "sağlık", "SAGLIK"):
            self.assertEqual(_komut.solve(x).get("fn"), "DURUM", x)
        for x in ("src", "jobs", "veri kaynakları"):
            self.assertEqual(_komut.solve(x).get("fn"), "SRC", x)


class Hukum(unittest.TestCase):
    def sat(self, **k):
        return [dict({"ad": ad, "renk": r, "neden": "", "etki": "", "yap": ""}) for ad, r in k.items()]

    def test_sozler(self):
        o = durum.Ortam(1e9, 1e9)
        bs = [{"ad": f"B{i}", "renk": Y} for i in range(5)]
        h = durum.hukum(self.sat(a=Y, b=Y), bs, o)
        self.assertEqual((h["renk"], h["n"], h["say"][Y]), (Y, 7, 7))
        h = durum.hukum(self.sat(a=S, b=Y), [{"ad": f"B{i}", "renk": S, "neden": "", "etki": "", "yap": ""} for i in range(5)], o)
        self.assertEqual(h["baslik"], "Çalışıyor, 2 konuda gecikme var: a, dünya borsaları (5 ülke)")
        self.assertEqual(h["say"][S], 6)
        u = [dict(x, uyari=x["ad"] in "bc") for x in self.sat(a=S, b=S, c=S)]                 # diskte yer azalması gecikme değildir, kendiliğinden geçmez
        self.assertEqual([durum.hukum(q, bs, o)["baslik"] for q in (u, u[1:])], ["Çalışıyor, 3 konuda gecikme ya da uyarı var: a, b, c", "Çalışıyor, 2 uyarı var: b, c"])
        h = durum.hukum(u + self.sat(d=K), bs, o)
        self.assertEqual((h["say"][S], h["say"]["uyari"], sum(h["say"].values()), h["n"]), (1, 2, 9, 9))
        self.assertIn("Ayrıca 3 konuda gecikme ya da uyarı var.", h["alt"])
        h = durum.hukum(self.sat(a=S, b=K, c=K), bs, o)
        self.assertEqual((h["renk"], h["baslik"]), (K, "2 şey çalışmıyor: b, c"))
        h = durum.hukum(self.sat(a=G, b=G, c=G, d=Y), bs, o._replace(bas=1e9 - 60))
        self.assertEqual((h["renk"], h["baslik"]), (G, "Program yeni açıldı, veriler tazeleniyor"))
        h = durum.hukum(self.sat(a=G, b=G, c=G, d=Y), bs, o._replace(bas=1e9 - 7000, olay="uyanis"))      # uzun uykudan sonra elli borsa sırayla alınır
        self.assertEqual((h["renk"], h["baslik"]), (G, "Bilgisayar yeni uyandı, veriler tazeleniyor"))
        h = durum.hukum(self.sat(a=G, b=G, c=G, d=Y), bs, o)                                  # ilk kurulumun toplu indirmesi saatler sürer
        self.assertEqual((h["renk"], h["baslik"]), (G, "İlk veriler toplanıyor"))
        h = durum.hukum(self.sat(a=G, b=G, c=G, d=Y), bs, o._replace(mod="cevrimdisi"))
        self.assertEqual((h["renk"], h["baslik"]), (G, "Veri toplama kapalı"))
        h = durum.hukum(self.sat(a=G, b=Y, c=Y, d=Y), bs, o)
        self.assertEqual(h["renk"], Y)
        o = durum.Ortam(ts("2026-12-27T14:05"), ts("2026-12-27T15:00"), "kapali")                 # toplamanın durduğu an, cümle iki kez kurulmadan
        self.assertIn("Yapman gereken bir şey yok. Bu pencere veri toplamıyor; ışıklar son toplama anına (14:05) göre.", durum.hukum(self.sat(a=Y), bs, o)["alt"])
        x = [{"ad": "a", "renk": S, "neden": "Gecikti", "etki": "", "yap": durum._sonra([{}], o)}]
        self.assertEqual(durum.hukum(x, bs, o)["alt"], "Ayrıntısı ve ne yapılacağı aşağıda. Işıklar son toplama anına (14:05) göre.")

    def test_sure_ve_saat(self):
        self.assertEqual([durum.sure(x) for x in (20, 150, 3600, 5000, 7300, 86400, 40 * 3600, 5 * 86400)], ["1 dk", "2 dk", "1 saat", "83 dk", "2 saat", "1 gün", "40 saat", "5 gün"])
        t = ts("2026-12-27T14:05")
        self.assertEqual([durum.saat(x, t) for x in (t, t - GUN, t - 3 * GUN, ts("2025-12-31T10:00"), t + 900, None)], ["14:05", "dün 14:05", "24 Ara 14:05", "31 Ara 2025 10:00", "14:05", "hiç"])

    def test_piyasa_arasi_hafta_sonunu_saymaz(self):
        a, b = ts("2026-12-25T23:00"), ts("2026-12-28T03:00")                                 # cuma 20:00 – pazartesi 00:00 UTC
        self.assertAlmostEqual(durum._piyasa_arasi(a, b) / SA, 4, delta=0.01)


class UstIsik(Kurulu):
    def test_ozet(self):
        """Üst ışık isteği bekletmez: ilk hesap arkada yapılır, sonra ekranla aynı hüküm döner; yeniden hesaplanırken son hali kalır."""
        durum._son.clear()
        self.bak("2026-12-27T14:00", 20261225)
        durum.unut()
        with saat(ts("2026-12-27T14:00")):
            with mock.patch.object(durum.threading, "Thread") as th:
                self.assertIsNone(durum.ozet())
                th.return_value.start.assert_called_once()
            durum._ilk()
            v = durum.ozet()
            self.assertEqual(v, {"renk": Y, "baslik": "Her şey yolunda", "n": len(durum.KATALOG) + len(durum.oteki()) + len(borsa.every()), "sorun": 0})
            durum.unut()
            with mock.patch.object(durum.threading, "Thread"):
                self.assertEqual(durum.ozet(), v)

    def test_kaynak_bozulunca_beklemeden_degisir(self):
        """Hesap dört saniye saklanır ama kaynağın durumu değiştiyse yeniden yapılır."""
        t = ts("2026-12-24T14:00")
        self.bak("2026-12-24T14:00", 20261223)
        health.changed = 0.0
        with saat(t + 1):
            durum.bak()
            self.assertEqual(durum.ozet()["renk"], Y)
        with saat(t + 2):
            is_yaz("kap", t - 30 * DK, status="hata", fails=4, last_end=t + 2, msg="KAP: istek sınırı")
            self.assertEqual(durum.ozet()["renk"], Y)
            health.fail("kap", FetchError(errors.RATE))
            self.assertEqual((durum.ozet()["renk"], durum.ozet()["sorun"]), (S, 1))
        with saat(t + 3):
            is_yaz("kap", t + 3)
            health.ok("kap", 5)
            self.assertEqual(durum.ozet()["renk"], Y)


class Serit(unittest.TestCase):
    def setUp(self):
        mdb.ex("DELETE FROM health_h")
        mdb.ex("DELETE FROM health")
        health._down.clear()
        health.back = 0.0

    def test_saatin_durumu(self):
        s = durum.saatlik
        self.assertEqual([s(9, 0, True), s(9, 1, True), s(3, 2, True), s(0, 1, True), s(0, 2, True), s(1, 9, True), s(0, 0, True), s(0, 0, False), s(0, 0, True, 3)], list("yysssrbkn".replace("sssr", "ssrr")))

    def test_kapali_saat_gri_denenmeyen_ayri(self):
        t = ts("2026-12-27T14:30")
        h = int(t // 3600)
        mdb.many("INSERT INTO health_h(src,h,ok,err) VALUES(?,?,?,?)", [("", h, 30, 0), ("", h - 1, 60, 0), ("", h - 2, 12, 4), ("kap", h, 10, 0), ("kap", h - 1, 0, 5), ("tefas", h - 5, 1, 0), ("kap", h - 60, 5, 0)])
        v = durum.seritler(48, t)
        self.assertEqual((v["bas"], len(v["kaynak"]["kap"]["d"]), v["kaynak"]["kap"]["d"][-6:]), (h - 47, 48, "bkknry"))
        self.assertEqual((v["bos"][-6:], v["acik"][-6:], v["ilk"]), ("bkknbb", "ykknyy", h - 60))
        self.assertEqual(v["kaynak"]["kap"]["n"][46], (0, 5))

    def test_kayit_ve_eskinin_silinmesi(self):
        t = ts("2026-12-27T14:30")
        with saat(t):
            for _ in range(3):
                health.ok("kap", 10)
            health.fail("kap", FetchError(errors.TRANSIENT))
            health.fail("kap", FetchError(errors.TRANSIENT))
        with saat(t + SA):
            health.ok("kap", 10)
        h = int(t // 3600)
        self.assertEqual(mdb.tuples("SELECT h,ok,err FROM health_h WHERE src='kap' ORDER BY h"), [(h, 3, 2), (h + 1, 1, 0)])
        with mdb.tx() as c:
            health.alive(c, ts("2027-01-26T15:00"))
        self.assertEqual(mdb.tuples("SELECT h,ok,err FROM health_h WHERE src='kap'"), [(h + 1, 1, 0)])

    def test_yazma_maliyeti_onemsiz(self):
        t = time.perf_counter()
        for i in range(200):
            health.ok("kap", 5) if i % 2 else health.fail("kap", FetchError(errors.TRANSIENT))
        self.assertLess((time.perf_counter() - t) / 200, 0.02)


class Ag(unittest.TestCase):
    def setUp(self):
        for x in ("health", "health_h", "jobs"):
            mdb.ex(f"DELETE FROM {x}")
        health._down.clear()
        health.back = 0.0

    def yok(self, src):
        e = FetchError(errors.TRANSIENT, "Bilgisayarın internet bağlantısı yok gibi görünüyor.")
        e.net = True
        health.fail(src, e)
        return e

    def test_baglanti_yokken_kaynak_suclanmaz(self):
        t = ts("2026-12-27T14:00")
        with saat(t - 600):
            health.ok("kap", 5)
        with saat(t):
            self.yok("kap")
            self.yok("binance")
        r = {x["src"]: x for x in mdb.rows("SELECT * FROM health")}
        self.assertEqual((r["kap"]["kind"], r["kap"]["fails"], r["binance"]["fails"]), (errors.NET, 0, 0))
        self.assertEqual(mdb.val("SELECT err FROM health_h WHERE src='' AND h=?", int(t // 3600)), 2)
        self.assertTrue(durum.kesik(r.values(), t))
        mdb.ex("INSERT INTO jobs(name,last_end,status,next_run) VALUES('a',?,'hata',?),('b',?,'hata',?),('c',?,'tamam',?)", t + 1, t + 9999, t - 5000, t + 9999, t + 1, t + 9999)
        q = bus.subscribe()
        self.addCleanup(bus.unsubscribe, q)
        with saat(t + 60):
            health.ok("kap", 5)
        self.assertEqual(dict(mdb.tuples("SELECT name,next_run FROM jobs")), {"a": 0, "b": t + 9999, "c": t + 9999})       # yalnız kesintide başarısız olan iş hemen yeniden denenir
        self.assertEqual(health.back, t + 60)
        ev = []
        while not q.empty():
            ev.append(q.get_nowait())
        self.assertTrue(any("net" in str(x) for x in ev))

    def test_yalniz_bir_adres_bulunamiyorsa_kaynagin_sorunudur(self):
        t = ts("2026-12-27T14:00")
        with saat(t):
            health.ok("binance", 5)
            e = self.yok("kap")
        self.assertEqual(mdb.tuples("SELECT kind,fails FROM health WHERE src='kap'"), [(errors.TRANSIENT, 1)])
        self.assertEqual(e.detail, "Sunucunun adresi bulunamadı")


class Nabiz(unittest.TestCase):
    def test_uyanis_ve_saat_duzeltmesi(self):
        mdb.ex("DELETE FROM health_h")
        s, t = jobs.Scheduler(), ts("2026-12-27T14:00")
        s.tick = s.up = s.woke = t
        s._pulse(t + 5)
        self.assertEqual(s.woke, t)
        s._pulse(t + 4000)                                                                   # uyudu
        self.assertEqual(s.woke, t + 4000)
        s._pulse(t + 4005)
        s._pulse(t + 1000)                                                                   # saat geri alındı
        self.assertEqual(s.woke, t + 1000)
        r = mdb.row("SELECT v,fetched FROM kv WHERE k=?", jobs.PULSE)
        self.assertEqual((json.loads(r["v"])["woke"], r["fetched"]), (t + 1000, t + 1000))

    def test_hatadan_sonra_ne_zaman_denenir(self):
        """Uykuda kopan iş hemen, bağlantı yokken düşen sık iş 15 saniyede bir (en çok on kez), kaynağın geri çevirdiği iş kendi bekleyişiyle yeniden denenir."""
        s, t = jobs.Scheduler(), ts("2026-12-27T14:00")
        s.woke = t - 60
        kap, fon = jobs.Job("kap", "", None, every=240, retry=300), jobs.Job("fon", "", None, every=8 * SA, retry=SA)
        yok, dolu = FetchError(errors.TRANSIENT, "yok"), FetchError(errors.RATE)
        yok.net = True
        self.assertEqual([s.after(j, t, False, None, e, b) - t for j, e, b in ((kap, dolu, t - 5), (fon, dolu, t - 5), (kap, dolu, t - 9 * SA), (fon, yok, t - 9 * SA), (kap, yok, t - 20), (fon, yok, t - 20))], [300, SA, 5, 5, 15, SA])
        self.assertEqual([s.after(kap, t, False, None, yok, t - 20) - t for _ in range(11)][-3:], [15, 300, 300])
        self.assertEqual((s.after(kap, t, True, None, None, t - 5) - t, s.after(kap, t, True, 120, None, t - 5) - t), (240, 120))
        self.assertEqual(s.after(kap, t, False, None, yok, t - 20) - t, 15)
        with mock.patch.object(health, "back", t - 10):                                       # bağlantı iş sürerken döndü
            self.assertEqual((s.after(fon, t, False, None, dolu, t - 20) - t, s.after(fon, t, False, None, dolu, t - 5) - t), (5, SA))

    def test_yazilamayan_depo_soylenir(self):
        s, t = jobs.Scheduler(), ts("2026-12-27T14:00")
        s.tick = t

        @contextmanager
        def bozuk():
            raise sqlite3.OperationalError("database or disk is full")
            yield
        with mock.patch.object(mdb, "tx", bozuk), self.assertLogs("bt", "ERROR"):
            s._pulse(t)
        self.assertTrue(s.unwritable)
        s._pulse(t + 61)
        self.assertEqual(s.unwritable, "")


class SimdiDene(Kurulu):
    def setUp(self):
        super().setUp()
        self.d = sys.modules["bt.fn.durum"]
        self.d._tek.clear()
        self.d._tur.update(surer=False, son=0.0)
        self.cag = []
        for ad, f in (("trigger", lambda a: self.cag.append(a) or True), ("soon", lambda a: self.cag.append("~" + a))):
            p = mock.patch.object(scheduler, ad, f)
            p.start()
            self.addCleanup(p.stop)

    def dene(self, k, t):
        with saat(t):
            durum.unut()
            return self.d.dene({"k": k})

    def test_satir_geciken_isi_baslatir(self):
        t = ts("2026-12-27T14:00")

        def f(t):
            is_yaz("gecmis", t - 60)
            is_yaz("kap_tms", t - 9 * GUN, status="hata", fails=3, last_end=t - 60, msg="olmadı")
        self.bak("2026-12-27T14:00", 20261225, f)
        self.dene("bulten", t)
        self.dene("kap_arsiv", t)
        self.assertEqual(self.cag, ["bulten", "kap_tms"])
        with self.assertRaises(UserError):                                                   # aynı satır dakikada bir
            self.dene("bulten", t + 10)
        self.dene("bulten", t + 90)
        self.dene("internet", t + 90)
        self.assertEqual(self.cag[2:], ["bulten", "kripto"])
        with self.assertRaises(UserError):
            self.dene("disk", t)

    def test_bekle_diyen_kaynaga_yuklenilmez(self):
        t = ts("2026-12-27T14:00")
        self.bak("2026-12-27T14:00", 20261225, lambda t: kaynak_yaz("kap", t - 300, last_try=t - 20, last_err=t - 20, kind=errors.RATE, fails=1))
        with mock.patch.dict(health.HOSTS, {"kap": {"kap.org.tr"}}), saat(t):
            http.breaker.bad("kap.org.tr", FetchError(errors.RATE, retry_after=900))
            with self.assertRaises(UserError) as e:
                self.dene("kap", t)
            self.assertIn("istek sınırı koydu; 15 dk sonra", str(e.exception))
            self.assertEqual(self.cag, [])
            kaynak_yaz("kap", t - 300, last_try=t - 20, last_err=t - 20, kind=errors.TRANSIENT, fails=5)          # yanıtsızlıkta kullanıcı beklemeden deneyebilir
            self.dene("kap", t + 1)
            self.assertEqual((self.cag, http.breaker.open_hosts()), (["kap"], []))

    def test_cevrimdisi_kipte_yalniz_programin_kendisi(self):
        t = ts("2026-12-27T14:00")

        def f(t):
            scheduler.mode = "cevrimdisi"
        self.bak("2026-12-27T14:00", 20261225, f)
        for k in ("kap", "hepsi", "internet"):
            with self.assertRaises(UserError):
                self.dene(k, t)
        self.dene("kalite", t)
        self.assertEqual(self.cag, ["kalite"])

    def test_oteki_pencere_topluyorsa_sirasi_one_alinir(self):
        t = ts("2026-12-27T14:00")

        def f(t):
            scheduler.mode = "baska"
            kv(jobs.PULSE, t - 10, "{}")
        self.bak("2026-12-27T14:00", 20261225, f)
        self.dene("kap", t)
        self.assertEqual(self.cag, ["~kap"])

    def test_hepsi_yalniz_gerekli_olanlar(self):
        def f(t):
            is_yaz("mali", t - 2 * GUN, status="hata", fails=2, last_end=t - 60, msg="olmadı")
            mdb.ex("DELETE FROM jobs WHERE name='borsa_gecmis'")
        v = self.bak("2026-12-27T14:00", 20261225, f, once=60)
        with saat(v["t"]):
            ids = [r["id"] for r in self.d._gerekli(v)]
        self.assertEqual(ids, ["mali"])                                                      # az önce alınan yeşiller ve sırası gelmemiş toplu indirme dışarıda
        v = self.bak("2026-12-27T14:00", 20261225, once=1200)
        with saat(v["t"]):
            ids = [r["id"] for r in self.d._gerekli(v)]
        self.assertTrue({"kap", "dunya", "kripto", "imf"} <= set(ids))
        self.assertFalse({"mali", "yabanci_gecmis", "doviz", "borsalar", "dizin"} & set(ids))

    def test_hepsi_bes_dakikada_bir(self):
        t = ts("2026-12-27T14:00")
        self.bak("2026-12-27T14:00", 20261225, once=1200)
        with mock.patch.object(self.d.threading, "Thread") as th:
            self.assertIn("sırayla deneniyor", self.dene("hepsi", t)["msg"])
            self.assertEqual(th.call_count, 1)
            self.assertIn("zaten sürüyor", self.dene("hepsi", t)["msg"])
            self.d._tur.update(surer=False, son=t)
            with self.assertRaises(UserError) as e:
                self.dene("hepsi", t + 60)
            self.assertIn("4 dk sonra", str(e.exception))
            self.dene("hepsi", t + 301)
            self.assertEqual(th.call_count, 2)

    def test_sirayla_ilerler_ve_biter(self):
        self.bak("2026-12-27T14:00", 20261225)
        q = bus.subscribe()
        self.addCleanup(bus.unsubscribe, q)
        rs = [dict(self.r["kap"]), dict(self.r["imf"])]
        with mock.patch.dict(durum.DENE, {"imf": (lambda: self.cag.append("imf"), False)}), mock.patch.object(self.d, "_bitti", lambda a, t, s: True):
            self.d._tur.update(surer=True, n=2)
            self.d._sirayla(rs)
            self.assertEqual((self.cag, self.d._tur["surer"], self.d._tur["not"]), (["kap", "imf"], False, "2 denemenin hepsi yanıt verdi"))
            self.cag.clear()
            self.d._sirayla([dict(self.r["imf"], eski=True)])                                  # veri gecikmişse tek göstergelik istek yetmez, işin kendisi çalışır
        self.assertEqual(self.cag, ["ulke"])


class EkranDenetimi(unittest.TestCase):
    """Ayrı süreç yerine satırlarını bildiğimiz küçük bir betik çalışır."""

    def calistir(self, betik: str, **sinir):
        import subprocess
        ctx = mock.Mock(stopping=False)
        denetim.elle.set()
        ac = lambda ilk: subprocess.Popen([sys.executable, "-c", betik, str(ilk)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
        self.ctx = ctx
        with mock.patch.object(denetim, "_komut", ac), mock.patch.multiple(denetim, **dict({"HESAP": 90.0}, **sinir)):
            m = denetim.run(ctx)
        return m, json.loads(mdb.val("SELECT v FROM kv WHERE k=?", durum.EKRAN, default="{}"))

    BAS = "import sys,json,os,time\ni0=int(sys.argv[1])\nQ=['A','B','C','D']\ndef y(**x): print(json.dumps(x),flush=True)\n"

    def test_sonuc_yazilir(self):
        with self.assertLogs("bt", "WARNING"):
            m, v = self.calistir(self.BAS + "for i in range(i0,4):\n y(i=i,n=4,code=Q[i])\n y(i=i,n=4,code=Q[i],ms=5,bos=i==1,cok=i==2,bad=['KeyError'] if i==2 else [])\ny(bitti=True)")
        self.assertEqual((m, v["n"], v["bos"], v["bad"], v["yarim"]), ("4 ekran, 1 sorun", 4, 1, [{"code": "C", "why": "KeyError", "cok": True}], ""))

    def test_dusen_ekrandan_sonra_surer(self):
        m, v = self.calistir(self.BAS + "for i in range(i0,4):\n y(i=i,n=4,code=Q[i])\n if i==1: os._exit(9)\n y(i=i,n=4,code=Q[i],ms=5,bos=False,cok=False,bad=[])\ny(bitti=True)")
        self.assertEqual(([x["code"] for x in v["bad"]], v["bad"][0]["why"], v["yarim"]), (["B"], "açılırken süreç kapandı", ""))

    def test_takilan_ekran_beklenmez(self):
        m, v = self.calistir(self.BAS + "for i in range(i0,4):\n y(i=i,n=4,code=Q[i])\n if i==2: time.sleep(60)\n y(i=i,n=4,code=Q[i],ms=5,bos=False,cok=False,bad=[])\ny(bitti=True)", SURE=2.0, BOS=1.0)
        self.assertEqual(([x["code"] for x in v["bad"]], v["bad"][0]["why"]), (["C"], "açılması bitmedi, durduruldu"))

    def test_hesabi_bitmeyen_ekran(self):
        m, v = self.calistir(self.BAS + "for i in range(i0,4):\n y(i=i,n=4,code=Q[i])\n if i==0:\n  for k in range(60): y(cpu=k*10); time.sleep(0.2)\n y(i=i,n=4,code=Q[i],ms=5,bos=False,cok=False,bad=[])\ny(bitti=True)")
        self.assertEqual([x["code"] for x in v["bad"]], ["A"])

    def test_yuklu_bilgisayar_ekrani_suclamaz(self):
        """Bilgisayar doluyken ekran yavaş açılır ama ilerler: açılmıyor sayılmaz; çok uzarsa denetim başka saate kalır, eski sonuç durur."""
        yavas = self.BAS + "for i in range(i0,4):\n y(i=i,n=4,code=Q[i])\n if i==1:\n  for k in range(12): y(cpu=k*0.1); time.sleep(0.4)\n y(i=i,n=4,code=Q[i],ms=5,bos=False,cok=False,bad=[])\ny(bitti=True)"
        m, v = self.calistir(yavas, SURE=1.0, BOS=3.0)
        self.assertEqual((m, v["bad"]), ("4 ekran, 0 sorun", []))
        m, w = self.calistir(yavas, SURE=1.0, BOS=3.0, UZUN=2.0)
        self.assertIn("bilgisayar yoğun", m)
        self.assertEqual(v, w)
        self.ctx.again.assert_called_once()

    def test_yogun_bilgisayarda_kendiliginden_baslamaz(self):
        denetim.elle.clear()
        with mock.patch.object(denetim, "_yogun", lambda: True), mock.patch.object(denetim, "_komut") as ac, mock.patch.object(scheduler, "up", 0.0):
            ctx = mock.Mock(stopping=False)
            self.assertIn("yoğun", denetim.run(ctx))
            with mock.patch.object(denetim, "_yogun", lambda: False), mock.patch.object(scheduler, "jobs", {"strateji": mock.Mock(running=True)}):
                self.assertIn("ağır hesaplar bitince", denetim.run(ctx))
        ac.assert_not_called()
        self.assertEqual(ctx.again.call_count, 2)

    def test_acilmayan_surec(self):
        m, v = self.calistir("import sys; sys.exit(3)")
        self.assertEqual(v["yarim"], "denetim süreci açılmadı")

    def test_onarim_bekleyen_depoya_ikinci_surec_dokunmaz(self):
        im = mdb._mark()
        im.write_text("x")
        self.addCleanup(lambda: im.exists() and im.unlink())
        out = []
        with mock.patch.object(sys, "stdout", mock.Mock(write=out.append)), mock.patch("os.nice", create=True), mock.patch("bt.fn._gez._start") as ac:
            try:
                denetim._cocuk(0)
            finally:
                sys.stdout = sys.__stdout__
        self.assertIn("onarım bekliyor", "".join(out))
        ac.assert_not_called()

    def test_her_ekranin_bir_ornegi_var(self):
        fn.load_all()
        q = denetim.ornekler()
        self.assertEqual(sorted(c for c, _ in q), sorted(fn.REG))


if __name__ == "__main__":
    unittest.main()

"""Dünya borsalarının zamanlanmış işleri, fiyat etiketi ve depo geçişi: yarıda kesilme, tek borsanın hatası, dinlenen ya da kapatılmış kaynak. Ağa çıkılmaz."""
from __future__ import annotations

import sqlite3
import threading
import unittest
from unittest import mock

from bt.core import cache, errors, jobs, paths, schema, settings
from bt.core.db import DB, mdb, udb
from bt.core.errors import FetchError
from bt.jobs import borsalar as B
from bt.model import bars, borsa, inst, quotes, surum, wfin, yurtdisi as Y
from tests.sahte import Dunya, an, gunler, hisse, kot, oku, seri


class Etiket(Dunya):
    """quotes.get'in “canlı, gecikmeli, gün sonu, eski” ayrımı. Frankfurt 08.00–16.30 UTC, Tokyo 00.00–02.30 ve 03.30–06.30 UTC."""

    def sor(self, simdi, alindi, ld, m="DE", px=100.0, prev=98.0, delay=15, ts=None):
        r = inst.find("INT:AAA." + m) or hisse(m, "AAA." + m)
        kot(r, px, prev, ld=ld, fetched=an(alindi), ts=an(ts or alindi), delay=delay)
        self.saat.kur(simdi)
        q = quotes.get(r["sym"])
        self.assertEqual([x["status"] for x in quotes.many([r["sym"]])], [q["status"]])
        return q

    def test_seans_icinde(self):
        q = self.sor("2026-12-22 10:10", "2026-12-22 10:00", 20261222)
        self.assertEqual((q["status"], q["d"], q["delay"], q["note"]), ("delayed", 20261222, 15, ""))
        self.assertEqual(self.sor("2026-12-22 10:10", "2026-12-22 10:00", 20261222, delay=0)["status"], "live")
        for simdi in ("2026-12-22 11:30", "2026-12-22 16:20"):              # bir saatten eski, seans sürüyor: gün sonu değildir
            q = self.sor(simdi, "2026-12-22 10:00", 20261222)
            self.assertEqual((q["status"], q["note"]), ("stale", "Kaynak yenilenmedi"), simdi)

    def test_kapanistan_sonra(self):
        for simdi in ("2026-12-22 16:50", "2026-12-22 23:59", "2026-12-23 07:59", "2026-12-23 12:00"):         # yeni seans başlasa da etiket o günün gün sonudur
            q = self.sor(simdi, "2026-12-22 16:46", 20261222)
            self.assertEqual((q["status"], q["d"], q["delay"], q["prev"]), ("eod", 20261222, 0, 98), simdi)
        self.assertEqual(self.sor("2026-12-22 16:50", "2026-12-22 16:44", 20261222)["status"], "delayed")        # gecikmeli kaynak kapanışı henüz vermemiş olabilir
        self.assertEqual(self.sor("2026-12-22 18:00", "2026-12-22 16:44", 20261222)["status"], "stale")
        self.assertEqual(self.sor("2026-12-22 18:00", "2026-12-22 12:00", 20261222)["status"], "stale")

    def test_hafta_sonu(self):
        self.assertEqual(self.sor("2026-12-20 12:00", "2026-12-18 17:00", 20261218)["status"], "eod")
        self.assertEqual(self.sor("2026-12-20 12:00", "2026-12-18 12:00", 20261218)["status"], "stale")
        self.assertEqual(self.sor("2026-12-20 12:00", "2026-12-20 11:59", 20261218)["status"], "eod")
        self.assertEqual(self.sor("2026-12-21 07:00", "2026-12-18 17:00", 20261218)["status"], "eod")            # pazartesi, açılıştan önce

    def test_ogle_arasi(self):
        q = self.sor("2026-12-22 03:00", "2026-12-22 02:50", 20261222, "JP")
        self.assertEqual((q["status"], q["d"]), ("delayed", 20261222))
        self.assertEqual(self.sor("2026-12-22 03:00", "2026-12-21 07:00", 20261221, "JP")["status"], "eod")      # dünden beri sorulmamış: dünün gün sonu
        self.assertEqual(self.sor("2026-12-22 06:50", "2026-12-22 06:46", 20261222, "JP")["status"], "eod")

    def test_tatil(self):
        """Tatili program bilmez: saate göre seans sürerken kaynak hâlâ önceki günün kapanışını veriyorsa o fiyat gün sonudur."""
        q = self.sor("2026-12-25 12:00", "2026-12-25 09:00", 20261223, ts="2026-12-23 16:35")
        self.assertEqual((q["status"], q["d"]), ("eod", 20261223))
        for simdi, alindi, etiket in (("2026-12-25 12:00", "2026-12-25 11:59", "eod"), ("2026-12-25 08:35", "2026-12-25 08:31", "eod"), ("2026-12-25 08:20", "2026-12-25 08:15", "delayed")):         # az önce sorulmuş; açılıştan sonraki yarım saatte daha belli olmaz
            self.assertEqual(self.sor(simdi, alindi, 20261223, ts="2026-12-23 16:35")["status"], etiket, simdi)

    def test_islem_gormeyen(self):
        q = self.sor("2026-12-22 20:00", "2026-12-22 17:00", 20261208, ts="2026-12-08 16:30")
        self.assertEqual((q["status"], q["prev"], q["pct"], q["px"], q["note"]), ("stale", None, None, 100, "O günden sonra işlem görmedi"))
        q = self.sor("2026-12-22 20:00", "2026-12-22 17:00", 20261211, ts="2026-12-11 16:30")
        self.assertEqual((q["status"], q["prev"]), ("eod", 98))

    def test_ana_endeks(self):
        """Borsanın ana endeksi de aynı kurala bağlıdır; borsası olmayan sembolde yalnız tazelik."""
        dax, altin = inst.need("W:DAX"), inst.need("CMD:XAUUSD")
        for r in (dax, altin):
            kot(r, 100.0, 99.0, ld=20261222, fetched=an("2026-12-22 16:50"), ts=an("2026-12-22 16:30"))
        self.saat.kur("2026-12-22 20:00")
        self.assertEqual([quotes.get(r["sym"])["status"] for r in (dax, altin)], ["eod", "stale"])

    def test_tatil_ekranda(self):
        """Noel'de Frankfurt: saate göre açık, ama endeksin fiyatı 23 Aralık'ta kalmış. BORS “işlem yok” yazar, o borsayı açık saymaz."""
        from bt.fn import borsalar
        de = borsa.need("DE")
        for simdi, alindi, ld, yok, etiket in (("2026-12-25 12:00", "2026-12-25 11:59", 20261223, True, "işlem yok"), ("2026-12-25 12:00", "2026-12-25 11:59", 20261225, False, "açık"),
                                               ("2026-12-25 08:20", "2026-12-25 08:19", 20261223, False, "açık"), ("2026-12-25 12:00", "2026-12-25 07:00", 20261223, False, "açık"), ("2026-12-25 20:00", "2026-12-25 19:59", 20261223, False, "kapalı")):
            kot(inst.need("W:DAX"), 100.0, 99.0, ld=ld, fetched=an(alindi), ts=an(alindi))
            self.saat.kur(simdi)
            self.assertEqual((quotes.idle(de), borsalar._durum(de)["v"]), (yok, etiket), (simdi, ld))
        self.assertFalse(quotes.idle(borsa.need("CL")))                       # ana endeksi olmayan borsada bilinmez

    def test_oteki_endeksler(self):
        """Ana endeks olmayan endeks aynı paranın borsasıyla kapanır: Nasdaq 100 pazar günü “canlı” değildir. Vadeli endeks borsaya bağlı değildir."""
        ks = ("W:NDX", "W:VIX", "W:MDAX", "W:SX5E", "W:TPX", "W:TSX60")
        for k in ks:
            kot(inst.need(k), 100.0, 99.0, ld=20261224, fetched=an("2026-12-27 13:50"), ts=an("2026-12-24 16:30"), delay=0)
        self.saat.kur("2026-12-27 13:55")
        self.assertEqual({k: quotes.get(k)["status"] for k in ks}, dict.fromkeys(ks, "eod"))
        for k in ("W:NDX", "W:ES1"):
            kot(inst.need(k), 100.0, 99.0, ld=20261222, fetched=an("2026-12-22 22:50"), ts=an("2026-12-22 22:49"))
        self.saat.kur("2026-12-22 22:55")
        self.assertEqual([quotes.get(k)["status"] for k in ("W:NDX", "W:ES1")], ["eod", "delayed"])
        self.assertEqual([borsa.of_index(inst.need(k)) for k in ("W:ES1", "W:COLCAP", "FX:DXY")], [None] * 3)

    def test_doviz_hafta_sonu(self):
        """Döviz, spot maden ve vadeli cuma 22.00 UTC'den pazar 22.00 UTC'ye kapalıdır; kripto hiç kapanmaz."""
        ks = ("FX:USDTRY", "CMD:XAUUSD", "CMD:BRENT", "W:ES1")
        def sor(simdi, alindi, islem):
            for k in ks:
                kot(inst.need(k), 100.0, 99.0, ld=int(islem[:10].replace("-", "")), fetched=an(alindi), ts=an(islem), delay=0)
            self.saat.kur(simdi)
            return [quotes.get(k)["status"] for k in ks]
        self.assertEqual(sor("2026-12-27 13:55", "2026-12-27 13:54", "2026-12-25 21:59"), ["eod"] * 4)
        self.assertEqual(sor("2026-12-25 22:30", "2026-12-25 22:29", "2026-12-25 21:59"), ["eod"] * 4)                       # kapanalı yarım saat olmuş
        self.assertEqual(sor("2026-12-27 13:55", "2026-12-25 22:01", "2026-12-25 21:59"), ["eod"] * 4)           # program cumadan beri kapalı: kapanış yine geçerli
        self.assertEqual(sor("2026-12-27 13:55", "2026-12-25 20:00", "2026-12-25 19:59"), ["stale"] * 4)                      # kapanış görülmemiş
        self.assertEqual(sor("2026-12-27 22:10", "2026-12-27 22:09", "2026-12-27 22:08"), ["live"] * 4)
        self.assertEqual(sor("2026-12-24 02:00", "2026-12-24 01:59", "2026-12-24 01:58"), ["live"] * 4)                      # hafta içi gece
        ks = ("CRY:BTCUSD",)
        self.assertEqual(sor("2026-12-27 13:55", "2026-12-27 13:54", "2026-12-27 13:53"), ["live"])

    def test_kotasyonu_olmayan(self):
        r = hisse("DE", "AAA.DE")
        q = quotes.get(r["sym"])
        self.assertEqual((q["px"], q["pct"], q["status"], q["note"]), (None, None, "stale", "Fiyat yok"))
        bars.put(r["sym"], [(20261221, 9.0, 11.0, 8.0, 10.0, 500.0, 5000.0)], "cnbc")
        q = quotes.get(r["sym"])
        self.assertEqual((q["px"], q["prev"], q["pct"]), (10, None, None))
        bars.put(r["sym"], [(20261222, 12.0, 14.0, 11.0, 13.0, 600.0, 7800.0)], "cnbc")
        q = quotes.get(r["sym"])
        self.assertEqual([q[k] for k in ("px", "prev", "o", "h", "l", "vol", "val", "d", "status", "delay")], [13, 10, 12, 14, 11, 600, 7800, 20261222, "stale", 0])

    def test_uzun_suredir_yenilenmeyen(self):
        """Fiyat az önce alınmış ama son işlem beş gün önce: canlı görünmez. Günü yazılmamış kotasyonun günü işlem anından bulunur."""
        q = self.sor("2026-12-22 12:00", "2026-12-22 11:50", 20261217, ts="2026-12-17 16:30")                 # uzun bayramda da böyle: o günün kapanışıdır, “eski” değildir
        self.assertEqual((q["status"], q["d"]), ("eod", 20261217))
        self.assertEqual(self.sor("2026-12-22 12:00", "2026-12-22 11:50", 20261221, ts="2026-12-21 16:30")["status"], "eod")       # bugün daha işlem görmemiş: dünkü kapanış
        r = inst.need("CMD:XAUUSD")
        for ts, etiket in (("2026-12-17 16:30", "stale"), ("2026-12-19 16:30", "eod"), ("2026-12-22 05:00", "eod"), ("2026-12-22 06:30", "delayed")):       # altının borsası yok: saatlerdir kıpırdamayan fiyat kapanıştır
            kot(r, 100.0, 99.0, fetched=an("2026-12-22 11:50"), ts=an(ts))
            mdb.ex("UPDATE quotes SET extra='{}' WHERE sym=?", r["sym"])
            q = quotes.get(r["sym"])
            self.assertEqual((q["status"], q["d"]), (etiket, int(ts[:10].replace("-", ""))))


class Is(Dunya):
    """Saat: 24 Aralık 2026 perşembe 22.00 UTC. O gün Frankfurt, Londra ve New York kapanmış; Tokyo ertesi güne açılmamış."""

    def setUp(self):
        super().setUp()
        self.dur = threading.Event()
        self.ctx = jobs.Context(jobs.Job("deneme", "Deneme", lambda c: ""), self.dur)

    def tearDown(self):
        udb.ex("DELETE FROM kv WHERE k IN ('set.kapali','set.borsalar')")

    def borsa_kur(self, m, n=3, cn=True, px=100.0):
        """n hisse, 40 günlük geçmiş (son gün 23 Aralık) ve kaynakta 24 Aralık kapanışı."""
        b, rs = borsa.need(m), []
        for j in range(n):
            r = hisse(m, f"{chr(65 + j) * 3}.{b.yahoo[0]}", sz=6 - j)
            g = gunler(20261223, 40)
            seri(r, {d: px + k % 3 for k, d in enumerate(g)}, at=an("2026-12-20 12:00"), cn=1 if cn else 0, yh=1)
            kot(r, px, px, ld=20261223, fetched=an("2026-12-23 21:00"))
            c, y = Y.symbols(b, r["code"])
            if cn:
                self.cn.koy(c, px * 1.02, px, ccy=b.ccy)
            else:
                self.yh.koy(y, {20261223: px * b.unit, 20261224: px * 1.02 * b.unit}, "12:00")
            rs.append(r)
        cache.write("wsum:" + m, {"hesap": surum.HESAP})
        mdb.ex("UPDATE kv SET fetched=? WHERE k=?", an("2026-12-23 22:00"), "wsum:" + m)
        mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "wq:" + m, an("2026-12-23 21:30"))
        return rs

    def son(self, rs):
        """Serilerin son günü ve kapanışı"""
        out = []
        for r in rs:
            d, c = Y.closes(r["sym"])
            out.append((d[-1], round(c[-1], 2)))
        return out

    def wq(self, m):
        return mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + m, default=0)


class Kapanis(Is):
    YENI, ESKI = [(20261224, 102.0)] * 3, [(20261223, 100.0)] * 3

    def test_olagan_gun(self):
        de, gb = self.borsa_kur("DE"), self.borsa_kur("GB")
        self.assertEqual(sorted(B.close(self.ctx).split(", ")), ["Almanya", "İngiltere"])
        self.assertEqual((self.son(de), self.son(gb)), (self.YENI, self.YENI))
        self.assertEqual(self.wq("DE"), self.saat.t)
        n = len(self.cn.soru)
        self.saat.t += 600
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok")
        self.assertEqual(len(self.cn.soru), n)                              # aynı kapanış ikinci kez sorulmaz
        self.saat.kur("2026-12-25 16:54")                                   # Frankfurt'un kapanışından 24 dakika sonra: kaynağın 15 dakikalık gecikmesi beklenir
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok")

    def test_bir_borsanin_hatasi_otekileri_durdurmaz(self):
        de, gb, fr = self.borsa_kur("DE"), self.borsa_kur("GB"), self.borsa_kur("FR")
        for hata in (FetchError(errors.CONTRACT), FetchError(errors.RATE), FetchError(errors.OPEN), KeyError("beklenmeyen biçim"), ZeroDivisionError()):
            with self.subTest(hata=hata):
                mdb.ex("UPDATE kv SET fetched=? WHERE k LIKE 'wq:%'", an("2026-12-23 21:30"))
                mdb.ex("UPDATE quotes SET fetched=?", an("2026-12-23 21:30"))
                self.cn.hata = {"AAA-DE": hata}
                with self.assertLogs("bt", "INFO"):
                    x = B.close(self.ctx)
                self.assertIn("alınamayan: Almanya", x)
                self.assertTrue("İngiltere" in x and "Fransa" in x, x)
                self.assertEqual((self.son(de), self.son(gb), self.son(fr)), (self.ESKI, self.YENI, self.YENI))
                self.assertLess(self.wq("DE"), self.saat.t)
        self.cn.hata = {}
        self.assertEqual(B.close(self.ctx), "Almanya")                      # sonraki turda yalnız kalan borsa
        self.assertEqual(self.son(de), self.YENI)

    def test_hacim(self):
        """Kapanan borsanın yalnız Yahoo'da bulunan hisselerine hacim de iner; hacim alınamazsa kapanış yine tamamdır."""
        self.borsa_kur("DE"), self.borsa_kur("GB")
        self.cn.hata = {"AAA-GB": FetchError(errors.TRANSIENT)}
        with mock.patch.object(Y, "volumes", side_effect=FetchError(errors.RATE)) as v, self.assertLogs("bt", "INFO"):
            self.assertEqual(B.close(self.ctx), "Almanya; alınamayan: İngiltere")
        self.assertEqual([x.args[0] for x in v.call_args_list], ["DE"])

    def test_hesap_hatasi(self):
        """Bir borsanın hesabı çökerse ötekiler tamamlanır; çöken borsa sonraki turda kaynak yorulmadan yeniden hesaplanır."""
        self.borsa_kur("DE"), self.borsa_kur("GB")
        asil = Y.compute
        with mock.patch.object(Y, "compute", lambda m, ctx=None: 1 / 0 if m == "DE" else asil(m, ctx)), self.assertLogs("bt", "ERROR"):
            self.assertEqual(B.close(self.ctx), "İngiltere; alınamayan: Almanya")
        n = len(self.cn.soru)
        self.saat.t += 600
        self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual(len(self.cn.soru), n)
        self.assertGreater(mdb.val("SELECT COUNT(*) FROM wsnap WHERE m='DE' AND d=20261224"), 0)

    def test_formul_degisince_siraya_yayilir(self):
        """Yeni sürümde bütün borsalar yeniden hesaplanır: önce yeni kapanan, sonra ötekiler; bir tur PAY saniyeyi aşınca kalanı az sonraki tura kalır. Kaynağa gidilmez."""
        eski = ["GB", "FR", "CH", "SE"]
        for m in ["DE"] + eski:
            self.borsa_kur(m)
        self.assertEqual(len(B.close(self.ctx).split(", ")), 5)
        self.cn.soru.clear()
        for m in eski:
            cache.write("wsum:" + m, dict(cache.read("wsum:" + m)[0], hesap=surum.HESAP - 1))
        mdb.ex("UPDATE kv SET fetched=? WHERE k='wq:DE'", an("2026-12-23 21:30"))
        mdb.ex("UPDATE quotes SET fetched=? WHERE sym LIKE '%.DE'", an("2026-12-23 21:30"))
        asil, sira = Y.compute, []

        def agir(m, ctx=None):
            sira.append(m)
            self.saat.t += B.PAY * 0.6
            return asil(m, ctx)
        with mock.patch.object(Y, "compute", agir):
            for beklenen, x in ((3, "; 2 borsa daha yeniden hesaplanacak"), (2, "")):
                self.ctx.later = None
                msg = B.close(self.ctx)
                self.assertEqual((len(msg.partition(";")[0].split(", ")), msg.endswith(x or msg)), (beklenen, True), msg)
                self.assertEqual(self.ctx.later, B.ARA if x else None)
                self.assertTrue(B._lane.acquire(blocking=False))                # arada öteki borsa işlerine sıra kalır
                B._lane.release()
        self.assertEqual((sira[0], sorted(sira[1:])), ("DE", sorted(eski)))
        self.assertEqual({x[0][-3:] for x in self.cn.soru}, {"-DE"})
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok")

    def test_hesabi_coken_borsa_sirayi_tutmaz(self):
        for m in ("DE", "GB", "FR"):
            self.borsa_kur(m)
        B.close(self.ctx)
        for m in ("DE", "GB", "FR"):
            cache.write("wsum:" + m, dict(cache.read("wsum:" + m)[0], hesap=0))
        settings.set("borsalar", "DE")                                      # her turda ilk sırada
        asil = Y.compute

        def coken(m, ctx=None):
            self.saat.t += B.PAY * 2
            return 1 / 0 if m == "DE" else asil(m, ctx)
        with mock.patch.object(Y, "compute", coken), self.assertLogs("bt", "ERROR"):
            self.assertRegex(B.close(self.ctx), r"^\w+; alınamayan: Almanya; 1 borsa daha yeniden hesaplanacak$")
            self.assertRegex(B.close(self.ctx), r"^\w+; alınamayan: Almanya$")

    def test_oran_yenilenince_formul_surumu_eski_kalir(self):
        """Açık ekranın kotasyonu ya da mali oran özeti yeniler; göstergeler hâlâ eski formülle ise borsa yeniden hesap sırasından düşmez."""
        self.borsa_kur("DE")
        B.close(self.ctx)
        self.assertFalse(B.half(borsa.need("DE")))
        cache.write("wsum:DE", dict(cache.read("wsum:DE")[0], hesap=surum.HESAP - 1))
        Y.brief("DE")
        self.assertTrue(B.half(borsa.need("DE")))
        Y.compute("DE")
        self.assertFalse(B.half(borsa.need("DE")))

    def test_hepsi_alinamazsa(self):
        self.borsa_kur("DE")
        self.cn.hata = {"AAA-DE": FetchError(errors.TRANSIENT)}
        with self.assertLogs("bt", "INFO"), self.assertRaises(FetchError) as e:
            B.close(self.ctx)
        self.assertIn("Almanya", e.exception.message())
        self.assertTrue(B._lane.acquire(blocking=False))                    # hata veren iş kapıyı kilitli bırakmaz
        B._lane.release()

    def test_depoya_yazilamiyorsa_durur(self):
        """Disk doluyken her borsanın yüzlerce isteği boşuna atılmaz."""
        self.borsa_kur("DE"), self.borsa_kur("GB")
        for hata in (sqlite3.OperationalError("database or disk is full"), errors.DbBlocked("yazılamıyor")):
            self.cn.soru.clear()
            with mock.patch.object(quotes, "_put", side_effect=hata), self.assertRaises(type(hata)):
                B.close(self.ctx)
            self.assertEqual(len(self.cn.soru), 1)

    def test_yahoo_dinlenirken_cnbc_borsalari_islenir(self):
        de, sa = self.borsa_kur("DE"), self.borsa_kur("CH")
        ek = hisse("DE", "ZZZ.DE", sz=5)                                    # yalnız Yahoo'da bulunan hisse
        seri(ek, {d: 50.0 for d in gunler(20261223, 40)}, at=an("2026-12-20 12:00"), cn=0, yh=1)
        kot(ek, 50.0, 50.0, ld=20261223, fetched=an("2026-12-23 21:00"), src="Yahoo")
        self.yh.hata = {"ZZZ.DE": FetchError(errors.RATE)}
        with self.assertLogs("bt", "INFO"):
            self.assertEqual(B.close(self.ctx), "İsviçre; alınamayan: Almanya")
        self.assertEqual((self.son(de), self.son(sa), self.son([ek])), (self.YENI, self.YENI, [(20261223, 50.0)]))
        self.assertGreater(mdb.val("SELECT COUNT(*) FROM wsnap WHERE m='DE' AND d=20261224"), 0)
        self.cn.soru.clear()
        self.yh.hata = {}
        self.yh.koy("ZZZ.DE", {20261223: 50.0, 20261224: 51.0})
        self.saat.t += 1800
        self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual((self.cn.soru, self.son([ek])), ([], [(20261224, 51.0)]))        # yalnız eksik kalan sorulur

    def test_yarida_kesilme(self):
        """Program kapanırken iş durur; açılışta kalan borsadan sürer."""
        self.borsa_kur("DE"), self.borsa_kur("GB")
        settings.set("borsalar", "DE,GB")                                   # izlenen borsalar önce
        asil = Y.compute

        def kapat(m, ctx=None):
            x = asil(m, ctx)
            self.dur.set()
            return x
        with mock.patch.object(Y, "compute", kapat):
            self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual({x[0] for x in self.cn.soru}, {"AAA-DE"})
        self.dur.clear()
        self.assertEqual(B.close(self.ctx), "İngiltere")

    def test_kotasyon_yarisinda_kesilme(self):
        de = self.borsa_kur("DE", 3)
        self.dur.set()
        with self.assertRaises(jobs.Stop):
            B.lane(lambda c: B._close(borsa.need("DE"), c))(self.ctx)
        self.assertLess(self.wq("DE"), self.saat.t)
        self.dur.clear()
        self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual(self.son(de), self.YENI)

    def test_kotasyon_ile_seri_arasinda_kesilme(self):
        """Program tam kotasyonlar yazılmışken kapanırsa o gün seriden düşmez; kaynağa yeniden gidilmeden tamamlanır."""
        de = self.borsa_kur("DE")
        with mock.patch.object(Y, "append", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            B.close(self.ctx)
        self.assertEqual((self.wq("DE"), self.son(de)), (self.saat.t, self.ESKI))
        self.cn.soru.clear()
        self.saat.t += 3600
        self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual((self.cn.soru, self.son(de)), ([], self.YENI))
        self.saat.t += 600
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok")

    def test_seans_ici_fiyat_kapanis_sayilmaz(self):
        """Gün içinde açılan hissenin öğlen fiyatı, akşam kaynak o hisseyi veremezse serinin kapanışı olmaz."""
        de = self.borsa_kur("DE")
        kot(de[0], 90.0, 100.0, ld=20261224, fetched=an("2026-12-24 12:00"))
        self.cn.hata = {"AAA-DE": FetchError(errors.TRANSIENT)}
        with self.assertLogs("bt", "INFO"), self.assertRaises(FetchError):
            B.close(self.ctx)
        self.assertEqual(self.son(de[:1]), self.ESKI[:1])

    def test_kapatilan_kaynak(self):
        """Ayarlardan kapatılan kaynak: kalan kaynağın borsaları olağan kapanır, yalnız ondan beslenen borsa hata sayılmaz ve beklenir."""
        de, dk = self.borsa_kur("DE"), self.borsa_kur("DK", cn=False)
        self.assertEqual(Y.symbols(borsa.need("DK"), dk[0]["code"])[0], "")
        settings.set("kapali", "yahoo")
        self.assertEqual(B.close(self.ctx), "Almanya; 1 borsanın kaynağı kapalı")
        self.assertEqual((self.son(de), self.son(dk), self.yh.soru), (self.YENI, self.ESKI, []))
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok; 1 borsanın kaynağı kapalı")
        settings.set("kapali", "")
        self.assertEqual(B.close(self.ctx), "Danimarka")
        self.assertEqual(self.son(dk), self.YENI)

    def test_cnbc_kapaliysa_yahoodan(self):
        de = self.borsa_kur("DE")
        for r in de:
            self.yh.koy(r["code"], {20261223: 100.0, 20261224: 102.0})
        settings.set("kapali", "cnbc")
        self.assertEqual(B.close(self.ctx), "Almanya")
        self.assertEqual((self.cn.soru, self.son(de), {oku(r)["src"] for r in de}), ([], self.YENI, {"Yahoo"}))
        self.assertEqual(mdb.col("SELECT DISTINCT cn FROM wser WHERE m='DE'"), [1])            # CNBC'nin bildiği unutulmaz

    def test_tek_is(self):
        """Üç iş aynı kaynakları kullanır; ikincisi beklemez, iki dakika sonraya yazılır."""
        with B._lane:
            for f in (B.close, B.history, B.ratios):
                self.ctx.later = None
                self.assertIn("sırada", f(self.ctx))
                self.assertEqual(self.ctx.later, 120)
        with mock.patch.object(Y, "backfill", side_effect=ValueError), self.assertRaises(ValueError):
            B.history(self.ctx)
        self.assertEqual(B.close(self.ctx), "yeni kapanış yok")


class Oranlar(Is):
    """Yabancı şirketlerin mali tablolarının sırası ve hataya dayanması"""
    TABLO = {"annualNetIncome": [(20241231, 10.0, "EUR"), (20251231, 20.0, "EUR")], "annualTotalAssets": [(20241231, 100.0, "EUR"), (20251231, 100.0, "EUR")]}

    def kur(self, *xs, m="DE", cn=1):
        rs = []
        for k, sz in xs:
            r = hisse(m, k, sz=sz)
            kot(r, 10.0)
            seri(r, {}, cn=cn, yh=1)
            self.yh.m[k] = self.TABLO
            rs.append(r)
        return rs

    def sira(self):
        return [x[0] for x in self.yh.soru]

    def test_sira(self):
        self.kur(("DE4.DE", 4), ("DE6.DE", 6), ("DE5.DE", 5), ("DE3.DE", 3), ("DE2.DE", 2))
        self.kur(("DEY4.DE", 4), ("DEY3.DE", 3), cn=0)
        self.kur(("GB6.L", 6), ("GB5.L", 5), ("GB3.L", 3), m="GB")
        self.kur(("GBY5.L", 5), ("GBY3.L", 3), m="GB", cn=0)
        settings.set("borsalar", "GB")
        self.assertEqual(B.ratios(self.ctx), "11 şirket")
        #                izlenenin büyükleri | CNBC'nin tanımadığı orta ve büyük | öteki büyükler | izlenenin kalanı | CNBC'nin tanımadığı küçük | kalanlar
        self.assertEqual(self.sira(), ["GB6.L", "GB5.L", "GBY5.L", "DEY4.DE", "DE6.DE", "DE5.DE", "GB3.L", "GBY3.L", "DEY3.DE", "DE4.DE", "DE3.DE"])      # çok küçükler (2) hiç sorulmaz
        self.yh.soru.clear()
        self.assertEqual((B.ratios(self.ctx), self.yh.soru), ("0 şirket", []))
        self.saat.t += 84 * 86400
        self.assertEqual(B.ratios(self.ctx), "0 şirket")
        self.saat.t += 2 * 86400
        self.assertEqual(B.ratios(self.ctx), "11 şirket")

    def test_yeni_ceyrek_aciklaninca(self):
        """Tablosu eylül çeyreğinde kalan şirket: sıradaki bilançosu ocaktaysa tablo günceldir, nisana geçmişse aralık çeyreği açıklanmıştır ve üç ay beklenmeden alınır."""
        a, b, c = self.kur(("AAA.DE", 5), ("BBB.DE", 5), ("CCC.DE", 5))
        for r, er in ((a, 20270128), (b, 20270420), (c, None)):
            mdb.ex("INSERT INTO wfin(inst,at,err,ratios) VALUES(?,?,'',?)", r["id"], self.saat.t - 8 * 86400, wfin._dump({"per": 20260930, "q_net": 5}))
            kot(r, 10.0, er_d=er)
        self.assertEqual((B.ratios(self.ctx), self.sira()), ("1 şirket", ["BBB.DE"]))
        self.saat.kur("2027-02-20 12:00")                                       # günü bilinmeyende çeyrek bitiminden 50 gün sonra
        self.assertEqual((B.ratios(self.ctx), sorted(self.sira()[1:])), ("1 şirket", ["CCC.DE"]))

    def test_yeni_sirket_eskiyen_tablodan_once_gelmez(self):
        """Sırayı sınıf ve büyüklük belirler; tablosu hiç inmemiş şirket ile üç ayı dolan aynı kuyruktadır."""
        a, b = self.kur(("AAA.DE", 6), ("BBB.DE", 6))
        mdb.ex("INSERT INTO wfin(inst,at,err) VALUES(?,?,'')", a["id"], self.saat.t - 86 * 86400)
        B.ratios(self.ctx, limit=1)
        self.assertEqual(self.sira(), ["AAA.DE"])

    def test_parca_parca(self):
        self.kur(*((f"D{j}.DE", 5) for j in range(5)))
        self.assertEqual(B.ratios(self.ctx, limit=2), "2 şirket, 3 kaldı")
        self.assertEqual(self.ctx.later, 1800)
        self.ctx.later = None
        B.ratios(self.ctx, limit=2)
        self.assertEqual(self.ctx.later, 1800)
        self.ctx.later = None
        self.assertEqual((B.ratios(self.ctx, limit=1), self.ctx.later, len(set(self.sira()))), ("1 şirket", None, 5))

    def test_tablosu_olmayan(self):
        self.kur(("AAA.DE", 5), ("BBB.DE", 5))
        del self.yh.m["AAA.DE"]
        self.assertEqual(B.ratios(self.ctx), "2 şirket, 1 tanesinin tablosu kaynakta yok")
        self.assertEqual(mdb.tuples("SELECT err FROM wfin ORDER BY inst"), [("yok",), ("",)])

    def test_tek_sirketin_hatasi_sirayi_tikamaz(self):
        rs = self.kur(("AAA.DE", 6), ("BBB.DE", 5), ("CCC.DE", 5), ("DDD.DE", 4))
        self.yh.hata = {"AAA.DE": FetchError(errors.CONTRACT)}
        self.yh.m["CCC.DE"] = {"annualNetIncome": [("bozuk tarih", None, "EUR")]}
        ver = Y._ver.get("DE", 0)
        with self.assertLogs("bt", "WARNING"):
            self.assertEqual(B.ratios(self.ctx), "4 şirket, 2 tanesi alınamadı")
        self.assertTrue(wfin.load(rs[1]["id"]) and wfin.load(rs[3]["id"]))
        self.assertGreater(Y._ver["DE"], ver)                               # ekranlar yeni oranları görsün
        self.yh.soru.clear()
        self.saat.t += 7200
        self.assertEqual((B.ratios(self.ctx), self.yh.soru), ("0 şirket", []))            # aynı gün yeniden sorulmaz
        self.yh.hata = {}
        self.saat.t += 86400
        with self.assertLogs("bt", "WARNING"):
            B.ratios(self.ctx)
        self.assertEqual(sorted(self.sira()), ["AAA.DE", "CCC.DE"])
        self.assertTrue(wfin.load(rs[0]["id"]))

    def test_kaynak_dinleniyorsa_hemen_durur(self):
        rs = self.kur(("AAA.DE", 6), ("BBB.DE", 5), ("CCC.DE", 5))
        for k in (errors.OPEN, errors.RATE, errors.BLOCKED):
            self.yh.soru.clear()
            self.yh.hata = {"BBB.DE": FetchError(k)}
            mdb.ex("DELETE FROM wfin")
            ver = Y._ver.get("DE", 0)
            with self.assertRaises(FetchError):
                B.ratios(self.ctx)
            self.assertEqual(self.sira(), ["AAA.DE", "BBB.DE"], k)
            self.assertEqual(mdb.col("SELECT inst FROM wfin"), [rs[0]["id"]])               # sorulamayan şirket ertelenmez, ilk fırsatta sorulur
            self.assertGreater(Y._ver["DE"], ver)

    def test_ust_uste_hatada_durur(self):
        self.kur(*((f"D{j}.DE", 5) for j in range(9)))
        self.yh.hata = {f"D{j}.DE": FetchError(errors.CONTRACT) for j in range(9)}
        with self.assertLogs("bt", "WARNING"), self.assertRaises(FetchError):
            B.ratios(self.ctx)
        self.assertEqual(len(self.yh.soru), 5)

    def test_kapsam_disi(self):
        """Yahoo'nun kapsamadığı borsanın şirketi ile kotasyonu olmayan şirket hiç sorulmaz."""
        m = next(b for b in borsa.every() if not b.served and b.id != "TR")
        kot(hisse(m.id, "AAA." + m.yahoo[0], sz=6), 5.0)
        hisse("DE", "YOK.DE", sz=6)
        self.assertEqual((B.ratios(self.ctx), self.yh.soru), ("0 şirket", []))


class DepoGecisi(unittest.TestCase):
    """Dolu bir depo hangi sürümden gelirse gelsin son sürüme veri yitirmeden geçer. Bilerek silinen bozuk kayıtların testi test_vade'de."""
    DOSYA = "deneme-dunya-gecis.db"

    def tearDown(self):
        for x in ("", "-wal", "-shm"):
            f = paths.DATA / (self.DOSYA + x)
            if f.exists():
                f.unlink()

    def ac(self, m):
        d = DB(paths.DATA / self.DOSYA, m, precious=False)
        d.init()
        return d

    def tablolar(self, d):
        return [t for t in d.col("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]

    def doldur(self, d, n=60):
        for t in self.tablolar(d):
            ks = d.tuples(f"PRAGMA table_info({t})")
            deger = lambda j, ad, tur, k: (j + 1 if k else 7) if tur == "INTEGER" else 1.5 + j if tur == "REAL" else bytes([j % 256] * 9) if tur == "BLOB" else f"{ad}{j}"
            d.many(f"INSERT INTO {t}({','.join(x[1] for x in ks)}) VALUES({','.join('?' * len(ks))})", [tuple(deger(j, x[1], x[2], x[5]) for x in ks) for j in range(n)])

    def dok(self, d, ts):
        return {t: d.rows(f"SELECT * FROM {t} ORDER BY 1,2") for t in ts}

    def test_her_surumden(self):
        N = len(schema.MARKET)
        for v in range(8, N):
            with self.subTest(surum=v):
                self.tearDown()
                d = self.ac(schema.MARKET[:v])
                self.doldur(d)
                ts = self.tablolar(d)
                once = self.dok(d, ts)
                self.assertEqual({len(x) for x in once.values()}, {60})
                d.close()
                d = self.ac(schema.MARKET)
                self.assertEqual(d.val("PRAGMA user_version"), N)
                sonra = self.dok(d, ts)
                for t in ts:                                                # yeni sütun eklenebilir, eskiler olduğu gibi kalır
                    self.assertEqual([{k: y[k] for k in x} for x, y in zip(once[t], sonra[t])], once[t], t)
                    self.assertEqual(len(sonra[t]), 60, t)
                self.assertTrue({"wser", "wsnap", "wprof", "wfin", "wca"} <= set(self.tablolar(d)))
                self.assertEqual(d.val("PRAGMA integrity_check"), "ok")
                d.close()

    def test_yarida_kalan_gecis(self):
        """Geçiş sırasında hata çıkarsa o adım bütünüyle geri alınır; sonraki açılışta kaldığı yerden sürer."""
        d = self.ac(schema.MARKET[:8])
        self.doldur(d)
        ts = self.tablolar(d)
        once = self.dok(d, ts)
        d.close()
        with self.assertRaises(sqlite3.OperationalError):
            self.ac(schema.MARKET[:8] + [schema.MARKET[8] + "; UPDATE olmayan_tablo SET x=1"] + schema.MARKET[9:])
        c = sqlite3.connect(str(paths.DATA / self.DOSYA))
        self.assertEqual((c.execute("PRAGMA user_version").fetchone()[0], c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'wser%'").fetchone()[0]), (8, 0))
        c.close()
        d = self.ac(schema.MARKET)
        self.assertEqual((d.val("PRAGMA user_version"), self.dok(d, ts)), (len(schema.MARKET), once))
        d.close()

    def test_yeni_depo_ile_gecen_depo_ayni(self):
        """Eski depodan geçenle boştan kurulanın tablo ve dizinleri birebir aynıdır."""
        sema = lambda d: d.tuples("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY 1,2")
        d = self.ac(schema.MARKET[:8])
        d.close()
        d = self.ac(schema.MARKET)
        a = sema(d)
        d.close()
        self.tearDown()
        d = self.ac(schema.MARKET)
        self.assertEqual(sema(d), a)
        d.close()


if __name__ == "__main__":
    unittest.main()

"""Ülke karşılaştırma (WECO): kaynak yanıtlarının okunması, ülke kodları, gerçekleşme ve tahmin ayrımı, hesaplar, ekranın görünümleri.
Ağa çıkmaz; yanıtlar kaynağınkinin küçük örnekleridir, beklenen sayılar elle bulunmuştur."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, errors, health, paths
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import borsa, makro as M, series, ulke as K
from bt.sources import ulke as S

db.init()
fn.load_all()
from bt.fn import ulke as F        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)

BUGUN = 20261224


def temizle():
    for k in ("ulke:", "imf:", "wsum:"):
        cache.drop(k)
    for t in ("obs", "series"):
        mdb.ex(f"DELETE FROM {t}")
    for x in (K._bellek, M._imf, M._bellek):
        x.clear()


def seri_koy(sid, xs):
    mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", [(sid, d, v) for d, v in xs])
    mdb.ex("INSERT OR REPLACE INTO series(id,name,src,last_d,updated) VALUES(?,?,?,?,?)", sid, sid, series.info(sid)["src"], xs[-1][0], time.time())
    M._bellek.clear()


def imf_koy(**ks):
    """imf_koy(LUR={"TUR": {2025: 8.3}}); verilmeyen göstergeler boş kalmasın diye tek ülkelik kayıtla yazılır."""
    for g in M.IMF:
        cache.write("imf:" + g, {u: {str(y): x for y, x in w.items()} for u, w in (ks.get(g) or {"SMR": {2000: 1.0}}).items()}, "IMF WEO")
    M._imf.clear()


def panel():
    return K.Panel(0)


# --- kaynak yanıtları ---------------------------------------------------------------------------------------------------------------
def weo_xml(n=120, inds=("NGDP_RPCH", "LUR", "GGXWDG_NGDP"), gun='PUBLICATION_DATE="2026-10-13T02:00:00Z"', ek=""):
    g = "".join(f'<ns1:Group COUNTRY="X{k:02d}" INDICATOR="{i}" LATEST_ACTUAL_ANNUAL_DATA="2025"/>' for i in inds for k in range(n))
    return f'<?xml version="1.0"?><m:Veri xmlns:m="urn:m" xmlns:ns1="urn:n"><m:DataSet {gun}>{g}{ek}</m:DataSet></m:Veri>'.encode()


def wb_json(satirlar, n=70, pages=1):
    dolgu = [{"countryiso3code": f"X{k:02d}", "date": "2024", "value": 1.0} for k in range(n)]
    return [{"page": 1, "pages": pages, "per_page": 20000, "total": len(dolgu), "lastupdated": "2026-12-16"}, [{"countryiso3code": u, "date": d, "value": v} for u, d, v in satirlar] + dolgu]


class Kaynak(unittest.TestCase):
    def cek(self, yanit, f, *a):
        r = SimpleNamespace(body=yanit, json=lambda: yanit)
        with mock.patch.object(S, "fetch", return_value=r):
            return f(*a)

    def bozuk(self, yanit, f, *a):
        with self.assertRaises(FetchError) as e:
            self.cek(yanit, f, *a)
        self.assertEqual(e.exception.kind, errors.CONTRACT)

    def test_mali_yil(self):
        for s, ay, y in (("2025", 1, 2025), ("FY2025/26", 4, 2025), ("FY2024/25", 7, 2025), ("FY2024/25", 10, 2025), ("2024/2025", 1, 2024), ("", 1, 0), (None, 1, 0), ("n/a", 7, 0), ("2025Q4", 1, 0)):
            self.assertEqual(S.mali_yil(s, ay), y, (s, ay))

    def test_tahmin_siniri(self):
        ek = ('<ns1:Group COUNTRY="IND" INDICATOR="LUR" LATEST_ACTUAL_ANNUAL_DATA="FY2025/26" START_END_MONTHS_OF_REPORTING_YEAR="April/March"/>'
              '<ns1:Group COUNTRY="EGY" INDICATOR="NGDP_RPCH" LATEST_ACTUAL_ANNUAL_DATA="FY2024/25" START_END_MONTHS_OF_REPORTING_YEAR="July/June"/>'
              '<ns1:Group COUNTRY="EGY" INDICATOR="LUR" LATEST_ACTUAL_ANNUAL_DATA="FY2024/25"/>'                   # ay yazılmamış: ülkenin öteki göstergesindeki geçerli
              '<ns1:Group COUNTRY="JPN" INDICATOR="GGXWDG_NGDP" LATEST_ACTUAL_ANNUAL_DATA="2024"/>'
              '<ns1:Group COUNTRY="AFG" INDICATOR="LUR"/><ns1:Group COUNTRY="SOM" INDICATOR="LUR" LATEST_ACTUAL_ANNUAL_DATA="1899"/>')
        d, q = self.cek(weo_xml(ek=ek), S.weo_sinir, ["NGDP_RPCH", "LUR", "GGXWDG_NGDP"])
        self.assertEqual(d, 20261013)
        self.assertEqual((q["LUR"]["IND"], q["NGDP_RPCH"]["EGY"], q["LUR"]["EGY"], q["GGXWDG_NGDP"]["JPN"]), (2025, 2025, 2025, 2024))
        self.assertFalse({"AFG", "SOM"} & set(q["LUR"]))

    def test_sinir_yaniti_bozuk(self):
        for x in (b"<html><body>Service unavailable", weo_xml(gun=""), weo_xml(n=20), weo_xml(inds=("LUR",))):
            self.bozuk(x, S.weo_sinir, ["NGDP_RPCH", "LUR", "GGXWDG_NGDP"])

    def test_dunya_bankasi_eksik_yil(self):
        d, q = self.cek(wb_json([("TUR", "2025", None), ("TUR", "2024", 27.8), ("TUR", "2023", 0), ("WLD", "2024", 111.0), ("", "2024", 5.0), ("BRA", "2024Q1", 3.0)]), S.dunya_bankasi, "CM.MKT.LCAP.GD.ZS", 2000, 2026)
        self.assertEqual((d, q["TUR"], q["WLD"]), (20261216, {2024: 27.8, 2023: 0.0}, {2024: 111.0}))              # boş yıl yok, sıfır olan yıl sıfır
        self.assertFalse({"", "BRA"} & set(q))

    def test_dunya_bankasi_bozuk(self):
        for x in ([{"message": [{"id": "120", "value": "Invalid indicator"}]}], {"hata": 1}, None, wb_json([], pages=2), wb_json([], n=30), [{"pages": 1}, None]):
            self.bozuk(x, S.dunya_bankasi, "NE.EXP.GNFS.ZS", 2000, 2026)

    def evds(self, f, veri, n=40):
        ks = [f"TP.X.{u}" for u in veri] + [f"TP.X.Y{k:02d}" for k in range(n)]
        ser = {k: veri.get(k[5:], [(20261101, 2.0)]) for k in ks}
        with mock.patch.object(S.evds, "group", return_value=[{"code": k} for k in ks]), mock.patch.object(S.evds, "series", return_value=ser):
            return f(20040101, 20261224)

    def test_evds(self):
        q = self.evds(S.politika_faizleri, {"TUR": [(20261001, 37.0), (20261101, 36.0)], "DEU": [], "ZWE": [(20261001, 9999.0), (20261101, 35.0)]})
        self.assertEqual((q["TUR"], q["ZWE"]), ([(202610, 37.0), (202611, 36.0)], [(202611, 35.0)]))
        self.assertNotIn("DEU", q)                                 # avro üyesinin serisi boştur
        self.assertEqual(self.evds(S.tufe, {"BRA": [(20261001, 0.0), (20261101, 210.5)]}, 80)["BRA"], [(202611, 210.5)])

    def test_evds_eksik(self):
        for f, n in ((S.politika_faizleri, 10), (S.tufe, 40)):
            with self.assertRaises(FetchError):
                self.evds(f, {}, n)
        with self.assertRaises(FetchError):                        # seriler var, çoğu boş
            self.evds(S.politika_faizleri, {f"B{k:02d}": [] for k in range(40)}, 5)


# --- ülke tablosu ---------------------------------------------------------------------------------------------------------------------
class Ulkeler(unittest.TestCase):
    def test_kodlar(self):
        h = K.hepsi()
        self.assertEqual({w: u.ad for w, u in h.items()}, {k: v for k, v in M.ULKE.items()})        # adlar ECST ile aynı
        for a in ("iso2", "iso3", "ad"):
            self.assertEqual(len({getattr(u, a) for u in h.values()}), len(h), a)
        self.assertFalse([u.ad for u in h.values() if len(u.iso2) != 2 or len(u.iso3) != 3 or len(u.ccy) != 3 or not u.bolge])
        self.assertEqual({w: u.iso3 for w, u in h.items() if w != u.iso3}, {"UVK": "XKX", "WBG": "PSE"})
        self.assertFalse(set(h) & set(M.BOLGE))                    # bölge toplamı ülke gibi sıralanmasın

    def test_borsalar(self):
        kod = [u.borsa for u in K.hepsi().values() if u.borsa]
        self.assertEqual(len(kod), len(set(kod)))
        self.assertFalse([k for k in kod if not borsa.get(k)])
        self.assertFalse([(u.ad, borsa.get(u.borsa).ccy, u.ccy) for u in K.hepsi().values() if u.borsa and borsa.get(u.borsa).ccy != u.ccy])

    def test_turk_alfabesi(self):
        ad = [u.ad for u in K.hepsi().values()]
        for a, b in (("Cezayir", "Çad"), ("Çin", "Danimarka"), ("Irak", "İran"), ("Suriye", "Şili"), ("Norveç", "Özbekistan"), ("Uruguay", "Ürdün"), ("Tunus", "Türkiye")):
            self.assertLess(ad.index(a), ad.index(b), (a, b))

    def test_gruplar(self):
        n = {g: sum(1 for u in K.hepsi().values() if f(u)) for g, _, f in K.GRUP}
        self.assertEqual((n["g20"], n["ab"], n["avro"], n["hepsi"]), (19, 27, 21, 197))
        self.assertEqual(n["gelismis"] + n["gelisen"], n["hepsi"])
        self.assertEqual(sum(n[g] for g in ("avrupa", "ortadogu", "ortaasya", "asya", "afrika", "kita")), n["hepsi"])
        self.assertTrue(all("AB" in u.grup for u in K.hepsi().values() if "AVRO" in u.grup))
        self.assertFalse([k for k in K.AVRO_YIL if "AVRO" not in K.hepsi()[k].grup])

    def test_bul(self):
        for t, w in (("BR", "BRA"), ("bra", "BRA"), ("Brezilya", "BRA"), ("brezi", "BRA"), ("TURKIYE", "TUR"), ("abd", "USA"), ("güney kore", "KOR"), ("kosova", "UVK"), ("PSE", "WBG"),
                     ("kuzey", None), ("güney", None), ("bre", None), ("Atlantis", None), ("", None)):
            self.assertEqual(K.bul(t), w, t)

    def test_ayikla(self):
        for t, us, kalan in (("brezilya", ["BRA"], ""), ("TR BR ZA", ["TUR", "BRA", "ZAF"], ""), ("brezilya ve türkiye", ["BRA", "TUR"], ""), ("Brezilya ile Güney Afrika", ["BRA", "ZAF"], ""), ("gelir ve nüfus", [], "gelir ve nüfus"),
                             ("güney kore cari denge", ["KOR"], "cari denge"), ("kuzey kore", [], "kuzey kore"), ("tr tr", ["TUR"], ""), ("ve", ["VEN"], ""), ("Amerika kıtası", [], "Amerika kıtası")):
            ws = t.split()
            self.assertEqual((K.ayikla(ws, [a for _, a, _ in K.GRUP]), " ".join(ws)), (us, kalan), t)

    def test_bolge_kodlari(self):
        q = K._cevir({"TUR": 1, "EMU": 2, "EUU": 3, "WLD": 4, "XKX": 5, "PSE": 6, "AFE": 7, "ARB": 8, "": 9})
        self.assertEqual(q, {"TUR": 1, "EURO": 2, "EU": 3, "WEOWORLD": 4, "UVK": 5, "WBG": 6})            # tanınmayan toplamlar düşer


# --- depo ---------------------------------------------------------------------------------------------------------------------------------
class Depo(unittest.TestCase):
    def setUp(self):
        temizle()

    def test_yillik_enflasyon_endeksten(self):
        with mock.patch.object(K.kay, "tufe", return_value={"BRA": [(202501, 100.0), (202502, 0.5), (202601, 104.5), (202603, 105.0)], "XM": [(202501, 100.0), (202601, 102.0)]}):
            K._al_tufe()
        self.assertEqual(K.enf_seri("BRA"), ([20260131], [4.5]))                       # bir yıl öncesi olmayan ay yazılmaz
        self.assertEqual(K.enf_seri("EURO"), ([20260131], [2.0]))
        self.assertEqual((K.tufe_seri("BRA"), K.tufe_seri("USA")), ({202501: 100.0, 202502: 0.5, 202601: 104.5, 202603: 105.0}, {}))          # endeksin kendisi de saklanır

    def test_yarim_yanit_eskisini_ezmez(self):
        K._yaz("ulke:db:X", {"v": {"eski": {}}}, 100, "Dünya Bankası")
        with self.assertRaises(FetchError):
            K._yaz("ulke:db:X", {"v": {}}, 79, "Dünya Bankası")
        self.assertIn("eski", cache.read("ulke:db:X")[0]["v"])
        K._yaz("ulke:db:X", {"v": {"yeni": {}}}, 85, "Dünya Bankası", 20261216)
        self.assertEqual((cache.read("ulke:db:X")[0]["n"], cache.read("ulke:db:X")[2]), (85, "2026-12-16"))

    def test_kapali_kaynak_otekileri_durdurmaz(self):
        yaz, ctx = [], SimpleNamespace(step=lambda *a: None, again=mock.Mock())

        def patla():
            yaz.append("a1")
            raise FetchError(errors.BLOCKED, "403")
        ps = [("ulke:a1", 7, "a", "bir", patla), ("ulke:a2", 7, "a", "iki", lambda: yaz.append("a2")), ("ulke:b1", 7, "b", "üç", lambda: yaz.append("b1"))]
        with mock.patch.object(K, "parcalar", return_value=ps):
            self.assertIn("alınamadı: bir", K.job(ctx))
            self.assertEqual(yaz, ["a1", "b1"])                    # 403 veren kaynağa ikinci kez gidilmez
            ctx.again.assert_called_once()
        with mock.patch.object(K, "parcalar", return_value=ps[:1]), self.assertRaises(FetchError):       # hiçbiri gelmediyse iş başarısızdır
            K.job(ctx)

    def test_kapatilan_kaynak_hata_sayilmaz(self):
        ctx, sor = SimpleNamespace(step=lambda *a: None, again=mock.Mock()), []

        def kapa():
            sor.append(1)
            raise errors.Off("Dünya Bankası")
        ps = [("ulke:db:A", 30, "worldbank", "bir", kapa), ("ulke:db:B", 30, "worldbank", "iki", kapa), ("ulke:faiz", 7, "evds", "üç", lambda: cache.write("ulke:faiz", {"v": {}}, "x"))]
        with mock.patch.object(K, "parcalar", return_value=ps), mock.patch.object(health, "closed", side_effect=lambda s: s == "worldbank"):
            self.assertEqual(K.job(ctx), "1 parça yenilendi")
            self.assertEqual((len(sor), K.kapali(), K.hazirla()), (1, ["Dünya Bankası"], []))
        ctx.again.assert_not_called()

    def test_taze_parca_yeniden_istenmez(self):
        cache.write("ulke:t", {}, "x")
        f = mock.Mock()
        with mock.patch.object(K, "parcalar", return_value=[("ulke:t", 7, "a", "taze", f)]):
            self.assertEqual(K.job(None), "güncel")
            self.assertEqual(K.eskiyen(), [])
        f.assert_not_called()


# --- hesaplar -----------------------------------------------------------------------------------------------------------------------------
class Hesap(unittest.TestCase):
    def setUp(self):
        temizle()
        p = mock.patch.object(cal, "today", return_value=BUGUN)
        p.start()
        self.addCleanup(p.stop)
        imf_koy(NGDP_RPCH={"TUR": {2021: 11.0, 2022: 5.0, 2023: 5.0, 2024: 3.0, 2025: 4.0, 2026: 3.0, 2027: 3.5}, "BRA": {2024: 3.4, 2026: 2.2}},
                GGXWDG_NGDP={"TUR": {2021: 41.8, 2025: 23.7, 2026: 22.5}, "JPN": {2024: 213.6, 2025: 204.8}},
                PCPIEPCH={"ARG": {2025: 31.5, 2026: 29.5}, "PRT": {2024: 3.1, 2025: 0.0, 2026: 6.4, 2027: 3.0}, "POL": {2014: 0.0, 2015: -0.5}},
                PPPPC={"TUR": {2025: 43000.0, 2026: 46679.0}}, LP={"TUR": {2026: 86.2}})
        cache.write("ulke:weo", {"d": 20261013, "son": {"NGDP_RPCH": {"TUR": 2025}, "GGXWDG_NGDP": {"TUR": 2025, "JPN": 2024}, "NGDPDPC": {"TUR": 2024}}, "n": 2}, "IMF WEO")
        cache.write("ulke:tufe", {"n": 4, "v": {"BRA": [(202609, 4.58)], "PRT": [(202512, 2.19), (202607, 3.04)], "AUS": [(202601, 3.8)], "POL": [(201412, -0.9)]}}, "TCMB EVDS")
        cache.write("ulke:faiz", {"n": 4, "v": {"BRA": [(202510, 15.0), (202511, 15.0), (202610, 14.0), (202611, 13.75)], "HRV": [(202211, 3.5), (202212, 3.5)], "EURO": [(202212, 2.0), (202301, 2.0)]}}, "TCMB EVDS")

    def test_gerceklesme_ve_tahmin(self):
        P = panel()
        est = lambda g, u, y: P.deger(g, u, y).est
        self.assertEqual([est("NGDP_RPCH", "TUR", 2025), est("NGDP_RPCH", "TUR", 2026), est("GGXWDG_NGDP", "JPN", 2024), est("GGXWDG_NGDP", "JPN", 2025)], [False, True, False, True])
        self.assertTrue(est("PPPPC", "TUR", 2025))                 # künyesi yok, kişi başı gelirin sınırı geçerli
        self.assertFalse(est("NGDP_RPCH", "BRA", 2024))            # sınırı bilinmeyende yayın yılından önceki yıl
        self.assertTrue(est("NGDP_RPCH", "BRA", 2026))
        self.assertIn("gerçekleşen son yıl 2024", P.deger("GGXWDG_NGDP", "JPN", 2025).n)

    def test_eksik_yil_sifir_degil(self):
        P = panel()
        self.assertIsNone(P.deger("NGDP_RPCH", "BRA", 2025))
        self.assertIsNone(P.v("B5", "BRA", 2026))                  # beş yıldan biri eksikse ortalama yok
        self.assertIsNone(P.v("LUR", "TUR"))
        self.assertEqual(K.yaz("LUR", None), "–")
        self.assertIsNone(P.sira("LP", "TUR", list(K.hepsi())))    # bir ülkeyle sıra olmaz

    def test_bes_yillik(self):
        P = panel()
        self.assertAlmostEqual(P.v("B5", "TUR", 2026), 3.996154)   # (1,05² · 1,03 · 1,04 · 1,03)^(1/5) − 1
        self.assertAlmostEqual(P.v("BORC5", "TUR", 2026), -19.3)
        self.assertEqual(K.yaz("BORC5", P.v("BORC5", "TUR", 2026)), "−19,3 puan")

    def test_enflasyon_kaynagi(self):
        P = panel()
        x = P.deger("ENF", "BRA")
        self.assertEqual((x.v, x.d, x.est), (4.58, "Eyl 2026", False))
        x = P.deger("ENF", "ARG")                                  # aylığı yok: IMF yıl sonu, soluk
        self.assertEqual((x.v, x.d, x.est), (29.5, "2026 sonu", True))
        self.assertIsNone(P.deger("ENF", "AUS"))                   # on bir ay önceki ay güncel sayılmaz, IMF'de de yok
        self.assertEqual(P.v("ENF", "PRT", 2025), 2.19)            # geçmiş yılda o yılın aralığı
        self.assertIsNone(P.deger("ENF", "BRA", 2027))
        with mock.patch.object(cal, "today", return_value=20260315):
            self.assertEqual(panel().deger("ENF", "ARG").d, "2025 sonu")         # yılın başında geçen yılın sonu daha yakın

    def test_reel_faiz(self):
        P = panel()
        self.assertEqual((P.v("POL", "BRA"), P.v("REEL", "BRA"), P.v("POLD", "BRA")), (13.75, 9.17, -125.0))
        self.assertEqual(K.yaz("POLD", -125.0), "−125 bp")
        self.assertIsNone(P.deger("REEL", "ARG"))                  # faizi bilinmeyenin reel faizi de yok

    def test_avroya_gecis(self):
        self.assertEqual(K.faiz_seri("HRV"), ([20221130, 20221231, 20230131], [3.5, 3.5, 2.0]))
        self.assertEqual(K.faiz_seri("DEU"), ([20221231, 20230131], [2.0, 2.0]))
        seri_koy("ECBRATE", [(20221215, 1.75), (20230202, 2.5)])                       # MAC serisi varsa o kullanılır
        self.assertEqual(K.faiz_seri("DEU"), ([20221215, 20230202], [1.75, 2.5]))

    def test_mac_ile_ayni_sayi(self):
        seri_koy("POLITIKA", [(20261001, 37.0), (20261101, 36.0)])
        seri_koy("TUFE", [(20251001, 100.0), (20251101, 100.0), (20261001, 129.77), (20261101, 130.08)])
        P = panel()
        self.assertEqual((P.v("POL", "TUR"), round(P.v("ENF", "TUR"), 6), P.v("REEL", "TUR")), (36.0, 30.08, 5.92))
        self.assertEqual(P.deger("ENF", "TUR").d, "Kas 2026")

    def test_dunya_bankasi_yasi(self):
        cache.write("ulke:db:NE.EXP.GNFS.ZS", {"d": 20261216, "n": 2, "v": {"TUR": {"2024": 28.1, "2025": 24.7}, "BRA": {"2022": 20.0}, "ARG": {"2021": 18.0}}}, "Dünya Bankası")
        P = panel()
        self.assertEqual((P.deger("NE.EXP.GNFS.ZS", "TUR")[:2], P.deger("NE.EXP.GNFS.ZS", "BRA")[:2], P.deger("NE.EXP.GNFS.ZS", "ARG")), ((24.7, "2025"), (20.0, "2022"), None))
        self.assertEqual(P.v("NE.EXP.GNFS.ZS", "TUR", 2024), 28.1)

    def test_yil_sonu_celiskisi(self):
        P = panel()
        self.assertEqual([P.v("PCPIEPCH", "PRT", y) for y in (2024, 2025, 2026, 2027)], [3.1, None, None, 3.0])
        self.assertEqual(P.v("PCPIEPCH", "POL", 2014), 0.0)        # aylık seri de sıfıra yakın: gerçek sıfır
        self.assertEqual(M.imf_hepsi(["PCPIEPCH"], 0)[0]["PCPIEPCH"]["PRT"][2025], 0.0)          # ECST'nin okuduğu ortak kayıt değişmez

    def test_benzerlik(self):
        ks = [w for w in K.hepsi() if w not in ("SMR", "ALB", "TUR")][:39]
        ks.insert(20, "TUR")
        dz = lambda f: {u: {y: f(i, y) for y in range(2021, 2027)} for i, u in enumerate(ks)}
        duz = dz(lambda i, y: 10.0 + i)
        imf_koy(LP=dict(duz, SMR={2026: 0.03}, ALB={2026: 5.0}), GGXWDG_NGDP=dz(lambda i, y: i * (y - 2020.0)), GGXCNL_NGDP=duz, BCA_NGDPD=duz)
        for g in ("DT.DOD.DECT.GN.ZS", "FI.RES.TOTL.MO", "NY.GNS.ICTR.ZS"):
            cache.write("ulke:db:" + g, {"d": 20261216, "n": 40, "v": {u: {"2025": 10.0 + i} for i, u in enumerate(ks)}}, "Dünya Bankası")
        P = panel()
        q = P.benzer("TUR", "denge")
        i = ks.index("TUR")
        self.assertEqual({x["u"] for x in q[:2]}, {ks[i - 1], ks[i + 1]})
        self.assertAlmostEqual(q[0]["uzak"], 100 / (len(ks) - 1))                      # her göstergede bir basamak ötede
        self.assertEqual(len(q), 10)
        self.assertFalse({"SMR", "ALB", "TUR"} & {x["u"] for x in P.benzer("TUR", "denge", 60)})        # çok küçük ve verisi eksik ülke yok
        self.assertEqual(P.benzer("ALB", "denge"), [])


# --- ekran --------------------------------------------------------------------------------------------------------------------------------
def bloklar(r, t):
    out = []

    def gez(x):
        if isinstance(x, dict):
            if x.get("t") == t:
                out.append(x)
            for v in x.values():
                gez(v)
        elif isinstance(x, list):
            for v in x:
                gez(v)
    gez(r["blocks"])
    return out


class Ekran(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temizle()
        ks = [u for u in K.hepsi()][:150] + ["TUR", "USA", "ZAF", "RUS", "EURO", "WEOWORLD"]
        olcek = {"NGDPD": 500.0, "NGDPDPC": 9000.0, "PPPPC": 20000.0, "LP": 20.0}
        for j, g in enumerate(M.IMF):
            cache.write("imf:" + g, {u: {str(y): round(olcek.get(g, 1.0) * (1 + (i * (7 + j) % 31) / 10) + (y - 2015) / 10, 1) for y in range(2005, 2032)} for i, u in enumerate(ks)}, "IMF WEO")
        cache.write("ulke:weo", {"d": 20261013, "n": 150, "son": {g: {u: 2025 for u in ks} for g in M.IMF}}, "IMF WEO")
        ay = [y * 100 + m for y in range(2020, 2027) for m in range(1, 12)]
        for k, a in (("ulke:faiz", 6.0), ("ulke:tufe", 4.0)):
            cache.write(k, {"n": 60, "v": {u: [(m, a + i % 9) for m in ay] for i, u in enumerate(ks) if i % 3 or u in ("TUR", "BRA")}}, "TCMB EVDS")
        cache.write("ulke:endeks", {"n": 60, "v": {}}, "TCMB EVDS")
        for j, g in enumerate(K.DB):
            cache.write("ulke:db:" + g, {"d": 20261216, "n": 150, "v": {u: {str(y): 5.0 + (i * (j + 3)) % 40 for y in range(2004, 2026)} for i, u in enumerate(ks)}}, "Dünya Bankası")
        M._imf.clear()

    @classmethod
    def tearDownClass(cls):
        temizle()

    def setUp(self):
        p = mock.patch.object(cal, "today", return_value=BUGUN)
        p.start()
        self.addCleanup(p.stop)

    def ac(self, a="", **p):
        r = fn.run("WECO", dict({"a": a} if a else {}, **p))
        self.assertIsNone(r.get("error"), (a, p, r.get("error")))
        return r

    def secim(self, a, *ks):
        c = {x["id"]: x["value"] for x in self.ac(a)["controls"]}
        return tuple(c.get(k) for k in ks)

    def test_yazilan_dogru_gorunumu_acar(self):
        for a, v in (("", "tablo"), ("cari denge", "sirala"), ("reel faiz", "sirala"), ("borç cari açık", "sacilim"), ("borsa", "borsa"), ("benzeyenler", "benzer"), ("gelir ve nüfus", "tablo"), ("Brezilya", "ulke")):
            self.assertEqual(self.secim(a, "v"), (v,), a)
        self.assertEqual(self.secim("cari denge", "g"), ("BCA_NGDPD",))
        self.assertEqual(self.secim("borç", "g"), ("GGXWDG_NGDP",))
        self.assertEqual(self.secim("Brezilya", "u", "u2", "u3"), ("BRA", "TUR", ""))              # tek ülke Türkiye ile kıyaslanır
        self.assertEqual(self.secim("Brezilya ve Türkiye", "u", "u2", "u3"), ("BRA", "TUR", ""))
        self.assertEqual(self.secim("TR BR ZA", "u", "u2", "u3"), ("TUR", "BRA", "ZAF"))

    def test_taninmayan_ad(self):
        for a in ("Atlantis", "kuzey kore", "monako"):
            e = fn.run("WECO", {"a": a})["error"]
            self.assertIn(a, e["msg"].lower() if a.islower() else e["msg"])
        r = self.ac("Brezilya zzz")
        self.assertIn("“zzz” anlaşılmadı", " ".join(r["warn"]))

    def test_turkiye_her_grupta_isaretli(self):
        for g, _, _ in K.GRUP:
            t = bloklar(self.ac(grup=g), "table")[0]
            tur = [x for x in t["rows"] if x["ad"]["v"] == "Türkiye"]
            self.assertEqual([(x.get("_pin"), x.get("_s")) for x in tur], [(1, "hl")], g)

    def test_yil_ve_konu(self):
        for y in ("2015", "2025", "2030"):
            for tema in K.TEMA:
                self.assertTrue(bloklar(self.ac(y=y, tema=tema), "table"), (y, tema))
        t = bloklar(self.ac(y="2027"), "table")[0]
        self.assertFalse([1 for x in t["rows"] if x.get("POL") not in (None, {}) and (x["POL"] or {}).get("v") is not None])       # gelecek yılın merkez bankası faizi yok

    def test_bolgeler_ayri_tabloda(self):
        t = bloklar(self.ac(grup="hepsi"), "table")
        self.assertFalse([x for x in t[0]["rows"] if x["ad"]["v"] in M.BOLGE.values()])
        self.assertTrue([x for b in t[1:] for x in b["rows"] if x["ad"] == "Dünya" or (isinstance(x["ad"], dict) and x["ad"]["v"] in M.BOLGE.values())])

    def test_her_gorunum(self):
        for a, t in (("reel faiz", "bars"), ("enflasyon büyüme", "scatter"), ("borç gelir", "scatter"), ("benzeyenler", "table"), ("Brezilya", "line"), ("TR BR ZA", "line")):
            self.assertTrue(bloklar(self.ac(a), t), a)

    def test_tahmin_kesikli(self):
        g = [x for x in bloklar(self.ac("Brezilya"), "line") if x.get("title") == "Reel büyüme"][0]
        self.assertEqual({s.get("fc") for s in g["series"]}, {20250101})
        self.assertEqual(g["xf"], "y")

    def test_borsa_ekonomi(self):
        """15,4 trilyon TL ve 0,02 dolarlık kurda 308 milyar dolar; IMF'nin GSYH'si milyar dolar."""
        q = {"TR": {"mcap": 15.4e12, "fk": 9.7, "dy": 2.0, "n": 600}, "CH": {"mcap": 2.2e12, "fk": 21.0, "dy": 2.7, "n": 200}}
        with mock.patch.object(F, "_ozet", side_effect=lambda b: q.get(b.id, {})), mock.patch.object(F, "usd", side_effect=lambda c: {"TRY": 0.02, "CHF": 1.25}.get(c)):
            P = panel()
            x = F._piyasa(P, "TUR")
            self.assertAlmostEqual(x["mcap"], 308e9)
            self.assertAlmostEqual(x["oran"], 100 * 308 / P.v("NGDPD", "TUR"))
            t = bloklar(self.ac("borsa"), "table")[0]
            sat = {r["ad"]["v"]: r for r in t["rows"]}
            self.assertAlmostEqual(sat["Türkiye"]["o"], x["oran"])
            self.assertAlmostEqual(sat["Türkiye"]["g"], P.v("NGDPD", "TUR") * 1e9)     # tabloda ikisi de dolar, milyar değil
            self.assertAlmostEqual(sat["Türkiye"]["mcap"]["v"] / sat["Türkiye"]["g"] * 100, sat["Türkiye"]["o"])
            self.assertIsNone(sat["Brezilya"]["o"])                # toplamı bizde yok: Dünya Bankası'nın oranı kendi sütununda
            self.assertIsNotNone(sat["Brezilya"]["db"])
        with mock.patch.object(F, "_ozet", return_value={}):
            self.assertIsNone(F._piyasa(panel(), "TUR")["oran"])   # toplamı olmayan borsada oran sıfır değil, boş

    def test_bos_depo(self):
        with mock.patch.object(M, "imf_hepsi", return_value=({}, list(M.IMF))):
            for a in ("", "Brezilya", "borsa"):
                self.assertEqual(fn.run("WECO", {"a": a})["error"]["kind"], "bos", a)

    def test_kapali_kaynak_yaziliyor(self):
        with mock.patch.object(K, "kapali", return_value=["Dünya Bankası"]):
            w = " ".join(self.ac()["warn"])
        self.assertIn("Dünya Bankası ayarlardan kapalı", w)
        self.assertNotIn("alınıyor", w)
        with mock.patch.object(M, "imf_hepsi", return_value=({}, list(M.IMF))), mock.patch.object(K, "kapali", return_value=["IMF"]):
            self.assertIn("IMF ayarlardan kapalı", fn.run("WECO", {})["error"]["msg"])

    def test_eksik_parca_soylenir(self):
        with mock.patch.object(K, "_oku", return_value={}), mock.patch.object(K, "hazirla", return_value=["politika faizleri"]):
            r = self.ac("Brezilya")
        self.assertIn("politika faizleri", " ".join(r["warn"]))

    def test_yil_bicimi(self):
        """Yıl ekseninin biçimi (y) tarayıcıda."""
        with tempfile.TemporaryDirectory() as d:
            yol = os.path.join(d, "t.mjs")
            with open(yol, "w", encoding="utf-8") as f:
                f.write(f"const F = await import('{paths.WEB.joinpath('js', 'core', 'fmt.js').as_uri()}'); process.stdout.write(JSON.stringify([F.f(20260101, 'y'), F.f(null, 'y'), F.NUMERIC.has('y')]));")
            try:
                r = subprocess.run(["node", "--no-warnings", yol], capture_output=True, encoding="utf-8", timeout=60)
            except FileNotFoundError:
                self.skipTest("node yok")
        if r.returncode and "Unexpected token 'export'" in r.stderr:
            self.skipTest("node sürümü eski")
        self.assertEqual(json.loads(r.stdout), ["2026", "–", True], r.stderr[-500:])


if __name__ == "__main__":
    unittest.main()

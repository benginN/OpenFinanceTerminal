"""Sektör ve sanayi kolu hesapları: medyan, ağırlıklı ortalama, sektör endeksi, toplu tablo ve toplu çarpan. Beklenen sayılar elle bulunabilecek kadar küçük."""
from __future__ import annotations

import unittest
from types import SimpleNamespace as Ad
from unittest import mock

from bt.core import db
from bt.core.db import mdb
from bt.model import ca, inst, market, metrics, sektor, wfin, yurtdisi

db.init()


class Tablo:
    """Mali tablonun hesaplarda kullanılan yüzü. v: {kalem: [değerler]}, dönemler eskiden yeniye."""

    def __init__(self, ps, grp="XI_29", off=0, **v):
        self.periods, self.grp, self.off, self.last = ps, grp, off, ps[-1]
        self.v = {k: dict(zip(ps, x)) for k, x in v.items()}

    def get(self, k, p, *_):
        return self.v.get(k, {}).get(p)


class BistOzeti(unittest.TestCase):
    """KKA ile KKD aynı şirketin iki pay grubudur; KKD ana paydır."""
    SN = {"AAA": {"fk": 4.0, "pddd": 1.0, "roe": 10.0, "dy": 0.0, "mcap": 1000.0, "mcap_s": 1000.0, "pct": 1.0}, "BBB": {"fk": 10.0, "pddd": 3.0, "roe": None, "dy": 6.0, "mcap": 4000.0, "mcap_s": 4000.0, "pct": -1.0},
          "KKD": {"fk": 12.0, "pddd": 2.0, "roe": 30.0, "dy": None, "mcap": 3000.0, "mcap_s": 2000.0, "pct": None}, "KKA": {"fk": 12.0, "pddd": 2.0, "roe": 30.0, "dy": 3.0, "mcap": 3000.0, "mcap_s": 1000.0, "pct": 0.0}}

    def setUp(self):
        mdb.ex("DELETE FROM inst WHERE kind='EQ'")
        inst.clear()
        inst.upsert([{"kind": "EQ", "code": k, "name": k, "ccy": "TRY", "sector": "Sınai", "meta": {"oid": k[:2]}} for k in self.SN])
        mdb.ex("INSERT INTO quotes(sym,px,extra) VALUES('EQ:KKD',10,'{\"capital\":200}')")
        self.addCleanup(mdb.ex, "DELETE FROM quotes")
        self.sn = {k: dict(v, sector="Sınai") for k, v in self.SN.items()}
        for p in (mock.patch.object(market, "snap", lambda live=False: (20260107, self.sn)), mock.patch.object(market, "float_caps", lambda c=None: {"AAA": 100.0, "BBB": 200.0, "KKD": 50.0, "KKA": 100.0}),
                  mock.patch.object(inst, "main_class", lambda c: "KKD" if c == "KKA" else c)):
            p.start()
            self.addCleanup(p.stop)

    def test_medyanda_sirket_bir_kez(self):
        s, = market.sectors()
        self.assertEqual((s["fk"], s["pddd"], s["roe"]), (10.0, 2.0, 20.0))                  # iki pay ayrı sayılsaydı F/K 11 çıkardı
        self.assertEqual((market.typical(self.sn, "fk"), market.typical(self.sn, "roe")), (10.0, 20.0))

    def test_sirketin_ekranindaki_medyan_sektorunkudur(self):
        s, = market.sectors()
        for c in self.sn:
            for k in ("fk", "pddd", "roe"):
                self.assertEqual(market.peer_med(self.sn, c, k), s[k], (c, k))

    def test_toplam_ve_agirlikli_verim(self):
        s, = market.sectors()
        self.assertEqual((s["mcap"], s["n"], s["up"], s["dn"]), (8000.0, 4, 1, 1))              # değerde her pay grubu kendi payıyla
        self.assertAlmostEqual(s["dy"], (0 * 100 + 6 * 200 + 3 * 100) / 400)                      # verimi bilinmeyen ağırlığa da girmez

    def test_yalniz_istenen_uyeler(self):
        s, = market.sectors({"AAA", "KKD"})
        self.assertEqual((s["n"], s["fk"], s["mcap"]), (2, 8.0, 3000.0))


class YabanciOzeti(unittest.TestCase):
    def test_medyanda_sirket_bir_kez(self):
        """İki pay sınıfı (dup) ve tercihli pay (pay) değerde ayrı, medyanda bir kez sayılır."""
        sn = {"GOOGL": {"fk": 20.0, "mcap_s": 60.0}, "GOOG": {"fk": 20.0, "mcap_s": 50.0, "dup": 1}, "META": {"fk": 30.0, "mcap_s": 40.0}, "PREF": {"fk": 90.0, "mcap_s": 5.0, "pay": 1}, "BOS": {"fk": None, "mcap_s": None}}
        sn = {k: dict(x, ind="Etkileşimli medya", sector="İletişim") for k, x in sn.items()}
        for key in ("sector", "ind"):
            s, = yurtdisi.sectors(sn, key)
            self.assertEqual((s["fk"], s["mcap"], s["n"]), (25.0, 155.0, 5))

    def test_kol_medyani(self):
        """FA, DES ve SKOR aynı kümeden: şirketin kendisi dahil, değeri bilinen şirket azsa boş."""
        pool = {str(i): {"fk": float(i)} for i in range(1, 6)}
        self.assertEqual(wfin.med(pool, "fk"), 3.0)
        self.assertIsNone(wfin.med({k: pool[k] for k in "1234"}, "fk"))
        self.assertEqual(wfin.med({k: pool[k] for k in "1234"}, "fk", 3), 2.5)
        genis = dict(pool, **{f"x{i}": {} for i in range(55)})                                      # 60 şirketin altısı gerekir
        self.assertIsNone(wfin.med(genis, "fk"))
        self.assertEqual(wfin.med(dict(genis, y={"fk": 6.0}), "fk", 6), 3.5)


class SektorEndeksi(unittest.TestCase):
    P = Ad(days=[1, 2, 3, 4], T={"AAA": [10, 10, 20, 20], "BBB": [10, 10, 5, 5], "YENI": [None, None, 8, 16], "TOPSUZ": [1, 9, 1, 9]})

    def test_baslangic_agirligi(self):
        """Bugünkü 2.000 ve 1.500, dönemin başında 1.000 ve 3.000'di: 4.000 → 3.500."""
        x = sektor.index(["AAA", "BBB", "YOK"], self.P, {"AAA": 2000.0, "BBB": 1500.0})
        self.assertEqual([round(v, 9) for v in x], [100, 100, 87.5, 87.5])
        self.assertAlmostEqual(x[-1] - 100, market.grow([(2000.0, 100.0), (1500.0, -50.0)]))        # SEKT'in endeksi ile sektör tablosunun getirisi aynı yöntem

    def test_yeni_hisse_arzdan_sonra_girer(self):
        x = sektor.index(["AAA", "YENI", "TOPSUZ"], self.P, {"AAA": 2000.0, "YENI": 1000.0, "TOPSUZ": None})
        self.assertEqual([round(v, 9) for v in x], [100, 100, 200, 240])                          # son gün 2.000 + 500 → 3.000


class TopluTablo(unittest.TestCase):
    PS = [202503, 202506, 202509, 202512, 202603, 202606]

    def topla(self, fs, cap, **kw):
        with mock.patch.object(sektor, "_fin", fs.get), mock.patch.object(inst, "main_class", lambda c: "KKD" if c == "KKA" else c):
            return sektor.aggregate(list(cap), cap, n=2, **kw)

    def test_ayni_sirketler_her_donemde(self):
        """Dönemi eksik küçük şirket hiçbir döneme girmez; yoksa toplam, şirket sayısı arttığı için büyürdü."""
        T = lambda net, rev: Tablo(self.PS, net=net, rev=rev, eq=[1] * 6)
        fs = {"A": T([1, 2, 3, 4, 5, 6], [10] * 6), "B": T([-1] * 6, [20, 20, 20, 20, 20, 30]), "C": T([None] * 4 + [9, 9], [99] * 6), "D": Tablo(self.PS, "UFRS", net=[7] * 6)}
        r = self.topla(fs, {"A": 500.0, "B": 450.0, "C": 50.0, "D": 100.0})
        self.assertEqual((r["grp"], sorted(r["codes"]), r["periods"]), ("XI_29", ["A", "B"], self.PS))
        self.assertEqual((r["sum"]["net"], r["sum"]["rev"][-2:]), ([0, 1, 2, 3, 4, 5], [30, 40]))
        self.assertEqual(r["parts"]["net"], {"A": 6, "B": -1})
        self.assertAlmostEqual(r["share"], 0.95)

    def test_buyuk_sirketin_gecmisi_kisaysa_donem_kisalir(self):
        fs = {"A": Tablo(self.PS, net=[1] * 6), "B": Tablo(self.PS, net=[None, 2, 2, 2, 2, 2])}
        r = self.topla(fs, {"A": 100.0, "B": 100.0})
        self.assertEqual((r["periods"], r["sum"]["net"]), (self.PS[1:], [3] * 5))
        self.assertIsNone(self.topla({"A": Tablo(self.PS, net=[None] * 6)}, {"A": 1.0}))

    def test_bilinmeyen_kalem_toplanmaz(self):
        """Kalemi bilen şirketler değerin dörtte birini bile tutmuyorsa toplam yazılmaz; eksik toplam küçülme sanılır."""
        fs = {"A": Tablo(self.PS, net=[1] * 6, rev=[5] * 6), "B": Tablo(self.PS, net=[1] * 6)}
        r = self.topla(fs, {"A": 100.0, "B": 300.0})
        self.assertEqual((r["sum"]["net"][-1], "rev" in r["sum"]), (2, False))


class TopluCarpan(unittest.TestCase):
    """Σ değer ÷ Σ kâr. A: 10 TL × 100 pay, yarısı dolaşımda. B zarar ediyor. C'nin tablosu yok."""

    def carpan(self, codes, px, tablo, ay=(20260130, 20260227), **kw):
        mdb.ex("DELETE FROM bars")
        mdb.ex("DELETE FROM inst WHERE kind='EQ'")
        inst.clear()
        inst.upsert([{"kind": "EQ", "code": k, "name": k, "ccy": "TRY"} for k in codes])
        for k in codes:
            mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(inst.iid("EQ:" + k), d, c) for d, c in px[k].items()])
        self.addCleanup(mdb.ex, "DELETE FROM bars")
        n = {"A": 100, "B": 300, "C": 1000, "D": 100}
        with mock.patch.object(sektor, "month_ends", return_value=list(ay)), mock.patch.object(sektor, "_fin", tablo.get), mock.patch.object(metrics, "shares", lambda c, f: (n[c], "")), mock.patch.object(metrics, "siblings", lambda c: [c]), \
                mock.patch.object(metrics, "available", lambda p, off: {202509: 20251110, 202512: 20260215}[p]), mock.patch.object(ca, "shares_at", lambda c, d, now: now), mock.patch.object(ca, "factors", lambda c: []):
            return sektor.multiples(codes, {"A": 0.5, "B": 1.0, "C": 1.0, "D": 1.0}, **kw)

    def test_zarar_edenler_dahil(self):
        T = {"A": Tablo([202509, 202512], net=[80, 40], eq=[400, 500]), "B": Tablo([202509, 202512], net=[-10, -10], eq=[1000, 1000])}
        a, b = self.carpan(["A", "B"], {"A": {20260130: 10, 20260226: 20}, "B": {20260130: 5, 20260227: 5}}, T)
        self.assertEqual((a["d"], a["n"], a["mcap"]), (20260130, 2, 2000))
        self.assertAlmostEqual(a["fk"], 2000 / (80 * 0.5 - 10))                                     # ocak sonunda yıllık tablo daha yok
        self.assertAlmostEqual(b["fk"], 2500 / (40 * 0.5 - 10))                                     # A şubatın son günü işlem görmedi, bir gün önceki fiyatı geçerli
        self.assertAlmostEqual(b["pddd"], 2500 / 1250)
        self.assertAlmostEqual(b["roe"], 10 / 1250 * 100)

    def test_toplam_zararda_carpan_yok(self):
        T = {"A": Tablo([202512], net=[4], eq=[500]), "B": Tablo([202512], net=[-10], eq=[1000])}
        r, = self.carpan(["A", "B"], {"A": {20260227: 10}, "B": {20260227: 5}}, T, ay=(20260227,))
        self.assertIsNone(r["fk"])
        self.assertAlmostEqual(r["pddd"], 2000 / 1250)

    def test_tablosu_eksik_ay_atlanir(self):
        T = {k: Tablo([202512], net=[v], eq=[500]) for k, v in (("A", 40), ("B", 10), ("D", 10))}
        px = {"A": {20260227: 10}, "B": {20260227: 5}, "C": {20260227: 1}, "D": {20260227: 1}}         # C'nin 1.000 lirası toplamın üçte biri
        self.assertEqual(self.carpan(list("ABCD"), px, T, ay=(20260227,)), [])
        px["C"][20260227] = 0.1
        r, = self.carpan(list("ABCD"), px, T, ay=(20260227,))
        self.assertAlmostEqual(r["fk"], (500 + 1500 + 100) / (20 + 10 + 10))                         # tablosu olmayanın değeri paya da girmez
        self.assertEqual(self.carpan(list("ABC"), px, T, ay=(20260227,)), [])                        # üç şirketten azı sektörü temsil etmez


if __name__ == "__main__":
    unittest.main()

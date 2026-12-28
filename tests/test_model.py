"""Model katmanı, elle kurulmuş küçük verilerle: sermaye işlemleri, enflasyon muhasebesi, tarama dili, ifadeler, fiyat serileri."""
import json
import math
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bt.core import db, errors
from bt.core.db import mdb
from bt.core.errors import UserError
from bt.jobs import derived, ingest
from bt.model import bars, ca, expr, fin, fin_tpl, inst, market, metrics, quotes, screen, series, surum
from tests.sahte import gunler

db.init()


def temizle(*tablolar):
    for t in tablolar:
        mdb.ex(f"DELETE FROM {t}")
    ca.clear()
    inst.clear()
    fin._mem.clear()


def hisse(kod, gunler, kapanis, **kw):
    inst.upsert([{"kind": "EQ", "code": kod, "name": kw.get("name", kod), "ccy": "TRY", "sector": kw.get("sector"), "meta": kw.get("meta")}])
    i = inst.iid("EQ:" + kod)
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(i, d, c, c, c, c, 1000, 1000 * c) for d, c in zip(gunler, kapanis)])
    return i


class FiyatSurumu(unittest.TestCase):
    """Geçmişteki bir onarım, son gün değişmese de fiyattan saklanan sonuçları eskitir."""

    def test_onarim_surumu_degistirir(self):
        temizle("inst", "bars", "ca", "files")
        gun = lambda d, at: mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,?)", d, at)
        gun(20260105, 1000.0), gun(20260107, 1000.0)
        surum.refresh()
        a = surum.rev()
        self.assertTrue(a.startswith("20260107."))
        self.assertFalse(surum.refresh())                      # bir şey değişmedi
        self.assertEqual(surum.rev(), a)
        gun(20260106, 2000.0)                                  # eksik gün tamamlandı
        self.assertTrue(surum.refresh())
        b = surum.rev()
        self.assertNotEqual(a, b)
        mdb.ex("INSERT INTO ca(code,d,typ,bonus) VALUES('AAA',20260106,'BEDELSIZ',1.0)")
        self.assertTrue(surum.refresh())
        self.assertNotIn(surum.rev(), (a, b))

    def test_panel_yenilenir(self):
        temizle("inst", "bars", "ca", "files")
        hisse("AAA", [20260105, 20260107], [10, 12])
        for d in (20260105, 20260107):
            mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,1000)", d)
        surum.refresh()
        market.clear()
        self.assertEqual(market.panel(5).C["AAA"], [10, 12])
        hisse("AAA", [20260106], [11])
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',20260106,'ok',1,2000)")
        surum.refresh()
        self.assertEqual(market.panel(5).C["AAA"], [10, 11, 12])
        self.assertEqual((market.panel(2).C["AAA"], market.panel(2).days), ([11, 12], [20260106, 20260107]))       # uzun panel bellekteyken de tam istenen kadar
        self.assertEqual(market.panel(5).C["AAA"], [10, 11, 12])
        hisse("AAA", [20260105], [9])                           # aynı günler, düzeltilmiş fiyat
        mdb.ex("UPDATE files SET fetched=3000 WHERE d=20260105")
        surum.refresh()
        self.assertEqual(market.panel(5).C["AAA"], [9, 11, 12])


class OrtalamaUstu(unittest.TestCase):
    """Ortalamasının üstündeki hisselerin oranı: BRD'nin çizgisi ile fotoğraftan hesaplanan oran (TOP, MKT, BORS) aynı hisseleri sayar."""

    def test_son_gun_islem_gormeyen(self):
        temizle("inst", "bars", "ca", "files", "snap")
        g = gunler(20261224, 260)
        artan, azalan = [10 + i / 10 for i in range(260)], [100 - i / 10 for i in range(260)]
        for kod, v, n in (("ART", artan, 260), ("AZA", azalan, 260), ("AZB", azalan, 260), ("DUR", artan, 259), ("ESK", artan, 205)):          # DUR son gün, ESK aylardır işlem görmedi
            hisse(kod, g[:n], v[:n])
        mdb.many("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,1000)", [(d,) for d in g])
        surum.refresh()
        market.clear()
        market.snapshot()
        b, sn = market.breadth(), market.snap()[1].values()
        for p, s in (("p50", "sma50"), ("p200", "sma200")):
            self.assertEqual((b[p][-1], market.above(sn, s)), (50, 50), p)                    # ART ve DUR; AZA ile AZB altında
        self.assertEqual((b["d"][-1], b["up"][-1], b["dn"][-1]), (20261224, 1, 2))            # yükselen ve düşende yalnız o gün işlem görenler


class SermayeIslemi(unittest.TestCase):
    G = [20260105, 20260106, 20260107, 20260108, 20260109]

    def setUp(self):
        temizle("inst", "bars", "bist", "ca")

    def olay(self, **k):
        x = dict(code="AAA", paid=0, bonus=0, cash=0, cash_net=None, price=None, cap0=None, cap1=None, factor=None)
        x.update(k)
        mdb.ex(f"INSERT INTO ca({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())
        ca.clear()

    def test_formul(self):
        self.assertEqual(ca.theoretical(100, 0, 1, 0), (0.5, 1.0))                  # %100 bedelsiz
        self.assertAlmostEqual(ca.theoretical(10, 1, 0, 0)[0], 11 / 20)             # %100 bedelli, 1 TL'den
        self.assertAlmostEqual(ca.theoretical(10, 1, 1, 0)[0], 11 / 30)
        self.assertAlmostEqual(ca.theoretical(100, 0, 0, 5)[1], 0.95)
        self.assertEqual(ca.theoretical(0.8, 1, 0, 0)[0], 1.0)                      # rüçhan değersizse fiyat düzeltilmez
        self.assertIsNone(ca.theoretical(4, 0, 0, 5)[1])                            # fiyattan büyük temettü: kayıt hatası

    def test_bedelsiz_ve_temettu(self):
        hisse("AAA", self.G, [100, 104, 52, 50, 48])
        self.olay(d=20260107, typ="BEDELSIZ", bonus=1.0, cap0=100, cap1=200)
        self.olay(d=20260109, typ="TEMETTU", cash=2.5, cash_net=2.125)
        h = bars.hist("EQ:AAA", adj="split", fresh=False)
        self.assertEqual(h["c"], [50, 52, 52, 50, 48])
        self.assertEqual(h["v"][:3], [2000, 2000, 1000])                            # adet de bölünmeye uyar
        h = bars.hist("EQ:AAA", adj="all", fresh=False)
        for a, b in zip(h["c"], [47.5, 49.4, 49.4, 47.5, 48]):
            self.assertAlmostEqual(a, b)
        self.assertEqual(bars.hist("EQ:AAA", adj="none", fresh=False)["c"], [100, 104, 52, 50, 48])
        self.assertAlmostEqual(ca.day_factor("AAA", 20260109), 0.95)
        self.assertEqual([ca.shares_at("AAA", d, 200) for d in (20260106, 20260107)], [100, 200])

    def test_bedelsiz_ve_temettu_ayni_kayitta(self):
        hisse("AAA", self.G, [100, 100, 47.5, 48, 48])
        self.olay(d=20260107, typ="BEDELSIZ+TEMETTU", bonus=1.0, cash=5.0)
        f = ca.factors("AAA")
        self.assertEqual(len(f), 1)
        self.assertAlmostEqual(f[0][1] * f[0][2], 0.475)                            # (100 − 5) ÷ 2 ÷ 100

    def test_azaltim_ve_es_zamanli_bedelli(self):
        hisse("AAA", self.G, [2, 2, 5.5, 5.6, 5.6])                                 # %90 azaltım 2 → 20 yapar, ardından %300 bedelli: (20 + 3) ÷ 4
        self.olay(d=20260107, typ="AZALTIM", paid=-0.9)
        self.olay(d=20260107, typ="BEDELLI", paid=3.0)
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 23 / 4 / 2)

    def test_fiyati_degistirmeyen_azaltim(self):
        hisse("AAA", self.G, [10, 10, 10.1, 10, 10])                                # bölünmeyle birlikte azaltım; katsayı uygulansa 20 beklenirdi
        self.olay(d=20260107, typ="AZALTIM", paid=-0.5)
        self.assertEqual(ca.day_factor("AAA", 20260107), 1.0)

    def test_primli_bedelli_kap_fiyatiyla(self):
        hisse("AAA", self.G, [100, 100, 53, 53, 53])
        self.olay(d=20260107, typ="BEDELLI", paid=1.0, price=5.0, src="KAP 1")
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 0.525)
        mdb.ex("UPDATE ca SET price=1000000, src='İş Yatırım'")                     # kaynağın tutarı fiyat sanılmaz
        ca.clear()
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 0.505)

    def test_ruchan_referansi_formulun_onune_gecer(self):
        i = hisse("AAA", self.G, [18.8, 18.8, 9.2, 9, 9])                           # nominal 1 TL varsayımı 6,93 derdi
        self.olay(d=20260107, typ="BEDELLI", paid=3.0)
        mdb.ex("INSERT INTO bist(inst,d,prev,ref) VALUES(?,?,?,?)", i, 20260107, 18.8, 8.95)
        ca.clear()
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 8.95 / 18.8)

    def test_uymayan_kayit_fiyati_bozmaz(self):
        hisse("AAA", self.G, [10, 10, 5.1, 5, 5])                                   # kaynağın kendi katsayısı fiyata uyuyor, oranı uymuyor
        self.olay(d=20260107, typ="BEDELSIZ", bonus=0.1, factor=0.5)
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 0.5)

    def test_kisa_yazim(self):
        e = dict(typ="BEDELLI+BEDELSIZ", paid=0.19, bonus=1.0, cash=None, price=1.5e6, src="İş Yatırım")
        self.assertEqual(ca.text(e), "Bedelli %19 + Bedelsiz %100")
        self.assertEqual(ca.text(dict(e, typ="BEDELLI", bonus=None, price=6.0, src="KAP 1")), "Bedelli %19 (pay başına 6 TL)")
        self.assertEqual(ca.text(dict(e, typ="TEMETTU", paid=None, bonus=None, cash=3.44)), "Temettü 3,44 TL")
        self.assertEqual(ca.text(dict(e, typ="AZALTIM", paid=-0.0413793, bonus=None)), "Sermaye azaltımı %4,14")
        self.assertEqual(ca.text(dict(e, typ="TAHSISLI", paid=None, bonus=None)), "Tahsisli artırım")

    def test_elle_duzeltme_dosyasi(self):
        hisse("AAA", self.G, [100, 100, 33, 33, 33])
        self.olay(d=20260107, typ="BEDELSIZ", bonus=0.2)
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "ek.csv"
            f.write_text("# açıklama\nkod;gun;tur;bedelli;bedelsiz;fiyat;once;sonra;katsayi;aciklama;kap\nAAA;20260107;BEDELSIZ;;2;;100;300;;Deneme;1\n", encoding="utf-8")
            self.assertEqual(ca.load_extra(f), 1)
        self.assertEqual([(e["typ"], e["bonus"], e["src"]) for e in ca.events("AAA")], [("BEDELSIZ", 2.0, "KAP 1")])      # kaynağın yanlış satırı gitti
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 1 / 3)

    def test_eski_temettu_bugunku_paya_cevrilir(self):
        hisse("AAA", self.G, [100, 100, 100, 50, 50])
        self.olay(d=20260106, typ="TEMETTU", cash=4, cash_net=3.4)
        self.olay(d=20260108, typ="BEDELSIZ", bonus=1.0)
        self.assertEqual(metrics.dividends("AAA", 0)[0]["gross"], 2.0)

    def test_geri_alinan_paylarin_iptali(self):
        hisse("AAA", self.G, [100, 100, 98, 98, 98])
        self.olay(d=20260107, typ="AZALTIM", paid=-0.1, factor=1.1111)
        self.assertEqual(ca.factors("AAA"), [])                                     # ortağın pay sayısı değişmedi: getiri −%2, −%12 değil

    def test_kaynakta_kaydi_olmayan_islem(self):
        i = hisse("AAA", self.G, [30, 30, 10.4, 10, 10])
        ca.clear()
        self.assertEqual(ca.factors("AAA"), [])                                     # bültende işaret de yok: gerçek düşüş olabilir
        mdb.ex("INSERT INTO bist(inst,d,prev,flags) VALUES(?,?,?,?)", i, 20260107, 30, "H|03")
        ca.clear()
        self.assertAlmostEqual(ca.day_factor("AAA", 20260107), 10.4 / 30)           # bülten sermaye işlemi diyor: açılıştan okunur

    def test_duzeltilmis_onceki_kapanis(self):
        g = [20160104, 20160105, 20160106]
        i = hisse("AAA", g, [10, 10, 8.9])
        mdb.ex("INSERT INTO bist(inst,d,prev) VALUES(?,?,?)", i, 20160106, 9.0)      # eski bültende bu sütun baz fiyattır
        self.olay(d=20160106, typ="TEMETTU", cash=1.0)
        self.assertAlmostEqual(ca.day_factor("AAA", 20160106), 0.9)

    def test_gun_degisimi_baz_fiyata_gore(self):
        i = hisse("AAA", self.G[:3], [100, 104, 55])
        self.olay(d=20260107, typ="BEDELSIZ", bonus=1.0)
        mdb.ex("INSERT INTO bist(inst,d,prev) VALUES(?,?,?)", i, 20260107, 104)
        with mock.patch.object(quotes.cal, "last_expected_eod", return_value=20260107):
            self.assertAlmostEqual(quotes.get("EQ:AAA")["pct"], (55 / 52 - 1) * 100)  # %47 düşüş değil, %5,8 artış

    def test_islem_gormeyen_hissede_eski_degisim_gorunmez(self):
        i = hisse("AAA", self.G[:3], [100, 104, 55])
        mdb.ex("INSERT INTO bist(inst,d,prev) VALUES(?,?,?)", i, 20260107, 104)
        with mock.patch.object(quotes.cal, "last_expected_eod", return_value=20260109):
            q = quotes.get("EQ:AAA")
        self.assertEqual((q["px"], q["pct"], q["status"]), (55, None, "stale"))

    def test_piyasa_listesinde_dunku_degisim_bugune_karismaz(self):
        g = [20260107, 20260108, 20260109]
        for n, k in enumerate(("AAA", "BBB", "CCC", "DDD", "EEE")):
            hisse(k, g if n < 4 else g[:2], [10, 11, 12][:3 if n < 4 else 2])
        with mock.patch.object(quotes.cal, "last_expected_eod", return_value=20260108):      # 9 Ocak bülteni erken indi, EEE o gün işlem görmedi
            m = quotes.market()
        self.assertAlmostEqual(m["AAA"]["pct"], (12 / 11 - 1) * 100)
        self.assertEqual((m["EEE"]["px"], m["EEE"]["pct"], m["EEE"]["val"]), (11, None, None))

    def test_gelecekteki_olay_gecmisi_bozmaz(self):
        hisse("AAA", self.G, [100] * 5)
        self.olay(d=20270105, typ="BEDELSIZ", bonus=9.0)
        self.assertEqual(bars.hist("EQ:AAA", adj="split", fresh=False)["c"], [100] * 5)


def tufe(ym, taban=202301, aylik=1.02):
    return 100 * aylik ** ((ym // 100 - taban // 100) * 12 + ym % 100 - taban % 100)


class EnflasyonMuhasebesi(unittest.TestCase):
    """Reel satışı hiç değişmeyen bir şirket. Kaynağın para tarihi kuralları uygulanır; hesabın sonucu düz çizgi olmalı."""
    DONEM = [y * 100 + m for y in (2023, 2024, 2025) for m in (3, 6, 9, 12)] + [202603, 202606, 202609]

    @classmethod
    def setUpClass(cls):
        temizle("inst", "fin", "obs", "series", "bars")
        series.load()
        ay = [y * 100 + m for y in range(2022, 2027) for m in range(1, 13)]
        mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES('TUFE',?,?)", [(m * 100 + 1, tufe(m)) for m in ay if m <= 202611])
        mdb.ex("INSERT OR REPLACE INTO series(id,updated,last_d) VALUES('TUFE',?,?)", time.time(), 20261101)
        inst.upsert([{"kind": "FX", "code": "USDTRY", "name": "Dolar/TL", "ccy": "TRY"}])

    def yaz(self, kod, veri):
        inst.upsert([{"kind": "EQ", "code": kod, "name": kod, "ccy": "TRY"}])
        mdb.many("INSERT OR REPLACE INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,'XI_29',9,?,?)", [(kod, p, json.dumps(v), time.time()) for p, v in veri.items()])
        fin._mem.clear()
        return fin.load(kod, fetch=False)

    def para(self, p):
        """Kaynağın kuralı: bir yıl sonraki rapor varsa onun parası; yıl sonu, izleyen yılın son raporunun parası."""
        if p + 100 in self.DONEM:
            return p + 100
        return 202609 if p == 202512 else p

    def test_tms29_sirketi(self):
        veri = {}
        for p in self.DONEM:
            y, m = divmod(p, 100)
            w = tufe(self.para(p)) / 100
            veri[p] = {"3C": 100 * m / 3 * w, "3D": 20 * m / 3 * w, "3Z": 10 * m / 3 * w, "1BL": 1000 * tufe(self.para(p) if m == 12 else p) / 100, "2OA": 50, "4CBK": 77 * w}
        f = self.yaz("TMSLI", veri)
        self.assertTrue(f.tms and f.tms_sure)
        for p in (202412, 202503, 202506, 202509, 202512, 202603, 202609):
            self.assertAlmostEqual(f.get("rev", p, "q", "reel") / (100 * tufe(202609) / 100), 1, places=9, msg=p)
            self.assertAlmostEqual(f.growth("rev", p, "q"), 0, places=6)
        self.assertAlmostEqual(f.get("rev", view="ttm"), 400 * tufe(202609) / 100, places=6)
        self.assertAlmostEqual(f.get("tot_a", 202412, mode="reel"), 1000 * tufe(202609) / 100, places=6)

    def test_nominal_sirkette_yil_sonu_geri_cevrilir(self):
        veri = {}
        for p in self.DONEM:
            y, m = divmod(p, 100)
            v = {"3C": 100.0 * m / 3 * (y - 2020), "3D": 30.0 * m / 3 * (y - 2020), "3Z": 5.0 * m, "1BL": 2000.0, "4CBK": 60.0 * (y - 2020), "2OA": 50.0}
            if p in (202412, 202512):                      # kaynak bunları sonraki yılın parasına taşımış
                k = tufe(self.para(p)) / tufe(p)
                v = {a: b if a == "2OA" else b * k for a, b in v.items()}
            veri[p] = v
        f = self.yaz("NOMINAL", veri)
        self.assertFalse(f.tms)
        self.assertEqual(sorted(f.undone), [202412, 202512])
        self.assertAlmostEqual(f.data[202412]["3C"], 1600.0)
        self.assertAlmostEqual(f.data[202512]["1BL"], 2000.0)
        self.assertEqual(f.data[202512]["2OA"], 50.0)
        self.assertAlmostEqual(f.get("rev", 202512, "q", "tl"), 500.0)          # yıl − 9 ay
        self.assertAlmostEqual(f.get("rev", 202609, "ttm", "tl"), 1800 + 2000 - 1500)

    def tasinan(self, atla=()):
        """Enflasyon muhasebesi uygulayan şirketin kaynaktaki tablosu: akım ve nakit para() ayının, ara bilanço kendi ayının parasıyla."""
        veri = {}
        for p in self.DONEM:
            m, w = p % 100, tufe(self.para(p)) / 100
            s = tufe(self.para(p) if m == 12 else p) / 100
            veri[p] = {"3C": 1e6 * m / 3 * w, "3Z": 1e5 * m / 3 * w, "1BL": 1e7 * s, "2O": 4e6 * s, "2OA": 50.0, "2OCF": 1e5 * m / 3 * s, "4CBK": 7e5 * w}
        return {p: v for p, v in veri.items() if p not in atla}

    def test_nakit_sabit_yazilsa_da_kar_orani_ele_verir(self):
        """EFOR dönem başı nakdi yıl boyunca aynı yazıyor; yalnız nakde bakılsaydı uygulamıyor sayılırdı."""
        veri = self.tasinan()
        for p, v in veri.items():
            v["4CBK"] = 7e5
        f = self.yaz("SABITNAKIT", veri)
        self.assertTrue(f.tms and f.tms_sure and f.proof)
        self.assertAlmostEqual(f.growth("rev"), 0, places=6)

    def test_ilk_raporun_parasinda_kalan_yil(self):
        """Yeni halka açılan şirketin 2025 gelir ve nakit tablosu ilk raporun (2026/03) parasında kalıyor (SSAAT)."""
        veri = self.tasinan()
        k = tufe(202603) / tufe(202609)
        veri[202512] = {a: x if a[0] in "12" else x * k for a, x in veri[202512].items()}
        f = self.yaz("YENIARZ", veri)
        self.assertEqual(f.moved, {202512: 202603})
        self.assertAlmostEqual(f.get("rev", 202512, "q", "reel"), 1e6 * tufe(202609) / 100, places=3)
        self.assertAlmostEqual(f.growth("rev"), 0, places=6)

    def test_yalniz_gelir_tablosu_baska_ayda(self):
        """ARCLK 2026/03: gelir tablosu 2026/06 raporunun parasında, nakit tablosu yerinde; nakit satırlarına dokunulmaz."""
        veri = self.tasinan()
        k = tufe(202606) / tufe(202603)
        for p, v in veri.items():
            v["3L"], v["4CA"] = v["3Z"], v["3Z"]
        veri[202603].update({a: veri[202603][a] * k for a in ("3C", "3Z", "3L")})
        f = self.yaz("YARIM", veri)
        self.assertEqual(f.moved, {202603: 202606})
        self.assertAlmostEqual(f.get("rev", 202603, "q", "tl"), 1e6 * tufe(202603) / 100, places=3)
        self.assertAlmostEqual(f.data[202603]["4CBK"], veri[202603]["4CBK"], places=3)

    def test_kaynagin_tasimadigi_yil_sonu(self):
        """KARCL: uygulamıyor ve kaynak yıl sonunu taşımamış; bilançodaki nakit sonraki raporun açılış nakdine eşitse geri çevrilmez."""
        veri = {}
        for p in self.DONEM:
            y, m = divmod(p, 100)
            v = {"3C": 100.0 * m, "3Z": 5.0 * m * 1e4, "2OCF": 5.0 * m * 1e4, "1BL": 2000.0, "1AA": 60.0 * (y - 2019), "4CBK": 60.0 * (y - 2020)}
            if p == 202512:
                k = tufe(self.para(p)) / tufe(p)
                v = {a: b * k for a, b in v.items()}
            veri[p] = v
        f = self.yaz("TASINMAMIS", {p: v for p, v in veri.items() if p not in (202409, 202509)})
        self.assertFalse(f.tms)
        self.assertEqual(list(f.undone), [202512])
        self.assertAlmostEqual(f.data[202412]["1BL"], 2000.0)
        self.assertAlmostEqual(f.data[202512]["1BL"], 2000.0)

    def test_bin_tl_kalan_bilanco(self):
        veri = self.tasinan()
        veri[202512] = {a: x / 1000 if a[0] in "12" else x for a, x in veri[202512].items()}
        f = self.yaz("BINTL", veri)
        self.assertAlmostEqual(f.get("eq", 202512, mode="reel"), 4e6 * tufe(202609) / 100, places=3)

    def test_eski_donemden_kalan_kar(self):
        """AGESA 2026/09: gelir tablosunda geçen yılın kârı duruyordu; bilançodaki kâr kullanılır ve ekranda yazılır."""
        veri = self.tasinan()
        dogru, veri[202609]["3Z"] = veri[202609]["3Z"], 12345.0 * 10
        f = self.yaz("ESKIKAR", veri)
        self.assertAlmostEqual(f.get("net", 202609, "ytd", "tl"), dogru, places=3)
        self.assertEqual(len(f.odd), 1)
        self.assertIn("2026/09 net kârı", f.odd[0])

    def test_odenmis_sermaye_tasinmaz(self):
        f = self.yaz("SERMAYE", self.tasinan())
        self.assertEqual([f.get("cap", p, mode="reel") for p in (202503, 202512, 202609)], [50.0] * 3)

    def test_belirsizse_kap_raporu_soyler(self):
        """Tek raporu olan şirkette tablolar yetmez. Parasal pozisyon satırı dolu olsa da yıl sonu tam TÜFE katsayısı kadar büyütülmüşse uygulamıyordur."""
        k = tufe(202609) / tufe(202512)
        veri = {202512: {"3C": 9e6, "3Z": 1e5, "1BL": 1e9 * k}, 202609: {"3C": 9e6, "3Z": 1e5, "1BL": 2e9}}
        for rapor, sonuc in ((None, None), ([1, 20263, True, 1e9 * k], True), ([1, 20263, True, 1e9], False), ([1, 20263, True, 1e9 * 1.002], False), ([1, 20263, False, 1e9 * k], False), ([1, 20263, True, None], True)):
            with mock.patch.object(fin, "verified", return_value={"BELIRSIZ": rapor} if rapor else {}):
                f = self.yaz("BELIRSIZ", veri)
                self.assertFalse(f.proof)
                self.assertEqual((f.tms, f.tms_sure), (sonuc, True) if rapor else (True, False), rapor)

    def test_dcf_bugune_tasinir(self):
        """Bilanço günündeki değer TÜFE ve özkaynak maliyetiyle bugüne gelir; arada ödenen temettü düşer, bedelliyle gelen para eklenir."""
        from bt.fn import mali
        f = self.yaz("TASI", self.tasinan())
        mdb.ex("DELETE FROM ca")
        mdb.ex("INSERT INTO ca(code,d,typ,cash) VALUES('TASI',20260915,'TEMETTU',9.0)")          # bilanço gününden önce
        mdb.ex("INSERT INTO ca(code,d,typ,cash) VALUES('TASI',20261015,'TEMETTU',2.0)")
        mdb.ex("INSERT INTO ca(code,d,typ,paid,cap0,cap1) VALUES('TASI',20261120,'BEDELLI',1.0,100,200)")
        ca.clear()
        with mock.patch.object(mali.cal, "today", return_value=20261224):
            x = mali._carry("TASI", f, 10.0)
        self.assertEqual(x["d"], 20260930)
        self.assertAlmostEqual(x["infl"], 1.02 ** 2.8, places=6)                                  # 24 Aralık, ayın %80'i
        self.assertAlmostEqual(x["k"] / x["infl"], 1.1 ** (85 / 365.25), places=9)
        self.assertEqual((x["div"], x["add"]), (2.0, 0.5))                                         # bir eski pay 1 TL getirip iki pay oluyor

    def test_eksik_donem_uydurulmaz(self):
        f = self.yaz("EKSIK", {202412: {"3C": 10, "3Z": 1, "1BL": 5}, 202609: {"3C": 9, "3Z": 1, "1BL": 5}})
        self.assertIsNone(f.get("rev", 202609, "ttm"))
        self.assertIsNone(f.get("rev", 202609, "q"))
        self.assertIsNone(f.growth("rev"))

    def test_zarardan_kara_buyume_yazilmaz(self):
        f = self.yaz("ZARAR", {202412: {"3C": 10, "3Z": -4, "1BL": 5}, 202512: {"3C": 10, "3Z": 4, "1BL": 5}})
        self.assertIsNone(f.growth("net", 202512, "y"))


class PayGruplari(unittest.TestCase):
    """Kaynak, birden çok grubu işlem gören şirketin tablosunu grupların sermaye payına bölerek verir."""

    def setUp(self):
        temizle("inst", "bars", "bist", "ca", "quotes", "fin", "fin_state")
        for kod, sermaye, fiyat in (("KKA", 200, 30.0), ("KKD", 800, 20.0)):
            hisse(kod, [20260106, 20260107], [fiyat / 2, fiyat], meta={"oid": "ortak"})
            mdb.ex("INSERT INTO quotes(sym,px,extra) VALUES(?,?,?)", "EQ:" + kod, fiyat, json.dumps({"capital": sermaye}))
            for p, k in ((202412, 1), (202512, 2)):
                mdb.ex("INSERT INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,'XI_29',9,?,1)", kod, p,
                       json.dumps({"3C": 100.0 * k * sermaye, "3Z": 2.0 * k * sermaye, "1BL": 50.0 * sermaye, "2OA": sermaye, "3ZD": 2.0 * k}))
        hisse("TEK", [20260106, 20260107], [5, 6], meta={"oid": "baska"})
        inst.clear()

    def test_ana_grup(self):
        self.assertEqual(inst.classes("KKA"), ["KKD", "KKA"])
        self.assertEqual((inst.main_class("KKA"), inst.main_class("KKD"), inst.main_class("TEK")), ("KKD", "KKD", "TEK"))

    def test_tablo_sirketin_butunu(self):
        a, d = fin.load("KKA", fetch=False), fin.load("KKD", fetch=False)
        self.assertIs(a, d)
        k = a.undone.get(202512, 1.0)
        self.assertAlmostEqual(a.get("rev", 202512, "y", "tl") * k, 200.0 * 1000)
        self.assertAlmostEqual(a.data[202512]["2OA"], 1000)                       # sermaye de bütünün
        self.assertAlmostEqual(a.data[202412]["3ZD"], 2.0)                          # hisse başına kâr çarpılmaz

    def test_deger_iki_grubun_toplami(self):
        q = {k: {"px": p} for k, p in (("KKA", 30.0), ("KKD", 20.0))}
        self.assertEqual(metrics.value("KKA", q["KKA"], 1000, q), (30 * 200 + 20 * 800, 30 * 200))
        d, m = metrics.mcap_history("KKA")
        self.assertEqual((d, m), ([20260106, 20260107], [15 * 200 + 10 * 800, 30 * 200 + 20 * 800]))

    def test_donem_sonu_oranlari(self):
        """Geçmiş dönemin çarpanı o dönemin tablosu ve dönem sonundaki piyasa değeriyle; hisse başı değerler dönemin parasıyla, bugünkü pay sayısıyla."""
        for kod, x in (("KKA", 15.0), ("KKD", 10.0)):
            mdb.ex("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,20251230,?,?,?,?,1,1,1)", inst.iid("EQ:" + kod), x, x, x, x)
        f = fin.load("KKA", fetch=False)
        r = metrics.period_ratios(f, [202412, 202512])
        kar = lambda p: f.get("net", p, "ttm", "", p)
        self.assertAlmostEqual(r[202512]["fk"], (15 * 200 + 10 * 800) / kar(202512))
        self.assertAlmostEqual(r[202512]["eps"], kar(202512) / 1000)
        self.assertNotIn("fk", {k for k, v in r[202412].items() if v is not None})             # o günün fiyatı kayıtta yok: çarpan uydurulmaz
        self.assertAlmostEqual(r[202412]["eps"], kar(202412) / 1000)

    def test_toplamda_bir_kez_sayilir(self):
        from bt.model import sektor
        with mock.patch.object(sektor, "_fin", side_effect=lambda c: fin.load(c, fetch=False)) as f:
            sektor.aggregate(["KKA", "KKD"], {"KKA": 6000, "KKD": 16000})
        self.assertEqual([x.args[0] for x in f.call_args_list], ["KKD"])


class Tablo(unittest.TestCase):
    """Kaynağın aynı istek adıyla verdiği farklı tablo türleri kalem adlarından tanınır."""

    def test_konsolide_olmayan_sigorta(self):
        g, duzelt = fin_tpl.shape("UFRS", [("3A", "HAYAT DIŞI TEKNİK GELİR"), ("3ZA", "Vergi Öncesi Kâr"), ("2MEA", "Ödenmiş Sermaye")])
        self.assertEqual(g, "UFRS_K")
        self.assertEqual(duzelt({"3Z": 5.0, "3ZA": 7.0, "3ZB": 2.0, "2O": 9.0}), {"3Z": 5.0, "2O": 9.0})       # vergi öncesi kâr azınlık payı sanılmaz

    def test_konsolide_sigorta(self):
        g, duzelt = fin_tpl.shape("UFRS", [("3A", "HAYAT DIŞI TEKNİK GELİR"), ("3ZA", "Azınlık Payları")])
        self.assertEqual((g, duzelt({"3Z": 5.0, "3ZA": 7.0})), ("UFRS_K", {"3Z": 5.0, "3ZA": 7.0}))

    def test_katilim_bankasi(self):
        g, duzelt = fin_tpl.shape("UFRS", [("3A", "KÂR PAYI GELİRLERİ")])
        self.assertEqual(g, "UFRS")
        self.assertEqual(duzelt({"3AAS": 4.0, "3ABB": 1.0, "3Z": 2.0}), {"3CA": 4.0, "3CB": 1.0, "3Z": 2.0})

    def test_sanayi_oldugu_gibi(self):
        g, duzelt = fin_tpl.shape("XI_29", [("3C", "Satış Gelirleri")])
        self.assertEqual((g, duzelt({"3C": 1.0})), ("XI_29", {"3C": 1.0}))

    def oran(self, grp, veri):
        temizle("inst", "fin", "fin_state", "quotes")
        inst.upsert([{"kind": "EQ", "code": "XX", "name": "XX", "ccy": "TRY"}])
        for p, v in veri.items():
            mdb.ex("INSERT INTO fin(code,period,grp,n,data,fetched) VALUES('XX',?,?,9,?,1)", p, grp, json.dumps(v))
        return metrics.ratios(fin.load("XX", fetch=False))

    def test_eksi_ozkaynakta_karlilik_yazilmaz(self):
        r = self.oran("XI_29", {202512: {"3C": 10.0, "3Z": -4.0, "1BL": 5.0, "2O": -3.0}, 202412: {"3C": 10.0, "3Z": -4.0, "1BL": 5.0, "2O": 1.0}})
        self.assertIsNone(r.get("roe"))

    def test_hayat_sirketinde_hasar_orani_yok(self):
        taban = {"3Z": 5.0, "1Z": 100.0, "2O": 20.0, "3AA": 100.0, "3BA": -60.0, "3BD": -20.0}
        r = self.oran("UFRS_K", {202512: taban})
        self.assertAlmostEqual(r["comb"], 80.0)
        self.assertIsNone(self.oran("UFRS_K", {202512: dict(taban, **{"3DAA": 5000.0})}).get("comb"))            # hayat dışı prim toplamın %2'si


class PayVeSektor(unittest.TestCase):
    """Pay sayısı, sektör getirisi, benzer şirketler ve endekse katkı tek tanımdan hesaplanır."""
    GUN = [20260105, 20260106, 20260107]

    def setUp(self):
        temizle("inst", "bars", "bist", "ca", "quotes", "fin", "fin_state", "files", "members", "snap")
        for d in self.GUN:
            mdb.ex("INSERT INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,1000)", d)
        for kod, sermaye, fiyat in (("AAA", 100, [10, 10, 20]), ("BBB", 300, [10, 10, 5]), ("KKD", 100, [10, 10, 10]), ("KKA", 50, [10, 10, 10])):
            hisse(kod, self.GUN, fiyat, sector="Sınai", meta={"oid": kod[:2]})
            mdb.ex("INSERT INTO quotes(sym,px,prev,ts,extra) VALUES(?,?,?,?,?)", "EQ:" + kod, fiyat[-1], fiyat[-2], time.time(), json.dumps({"capital": sermaye}))
        surum.refresh()
        market.clear()

    @classmethod
    def tearDownClass(cls):
        temizle("inst", "bars", "bist", "quotes", "fin", "files", "members")
        surum.refresh()
        market.clear()

    def test_borsadaki_pay_sayisi(self):
        """Mali tablodaki sermaye, payları henüz dağıtılmamış artırımı da içerebilir (MTRKS); fiyatla borsadaki sayı çarpılır."""
        mdb.ex("INSERT INTO fin(code,period,grp,n,data,fetched) VALUES('AAA',202512,'XI_29',9,?,1)", json.dumps({"3C": 1.0, "3Z": 1.0, "1BL": 5.0, "2OA": 300.0}))
        self.assertEqual(metrics.shares("AAA", fin.load("AAA", fetch=False)), (100, ""))

    def test_sektor_getirisi_baslangic_agirligiyla(self):
        sn = {c: {"sector": "Sınai", "pct": p, "mcap_s": 1, "mcap": 1} for c, p in (("AAA", 100.0), ("BBB", -50.0))}
        fl = {"AAA": 2000.0, "BBB": 1500.0}                         # dünkü değerler 1.000 ve 3.000
        with mock.patch.object(market, "snap", return_value=(20260107, sn)), mock.patch.object(market, "float_caps", return_value=fl):
            r = market.sectors()[0]
        self.assertAlmostEqual(r["pct"], (3500 / 4000 - 1) * 100)
        self.assertEqual((r["up"], r["dn"]), (1, 1))

    def test_benzerler_her_sirket_bir_kez(self):
        sn = {c: {"sector": "Sınai", "fk": v} for c, v in (("AAA", 4.0), ("BBB", 10.0), ("KKA", 99.0), ("KKD", 6.0))}
        self.assertEqual(sorted(market.peers(sn, "AAA")), ["AAA", "BBB", "KKD"])
        self.assertEqual(sorted(market.peers(sn, "KKA")), ["AAA", "BBB", "KKA"])         # sorulan pay kendi yerine geçer
        self.assertEqual(market.peer_med(sn, "AAA", "fk"), 6.0)

    def test_bulten_kaydi_eksik_gun_atlanmaz(self):
        mdb.ex("DELETE FROM files WHERE d=20260106")
        self.assertEqual(surum.days(), [20260105, 20260107])                              # fiyatı da az: gerçekten eksik
        for i in range(120):
            hisse(f"Z{i:03}", [20260106], [1.0])
        self.assertEqual(surum.days(), self.GUN)

    def test_endekse_katki(self):
        """Katkıların toplamı endeksin puan değişimine eşittir; endeksten çıkan hisse yalnız üye olduğu gün sayılır."""
        i = inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}]) and inst.iid("IDX:XU100")
        h = lambda k: inst.iid("EQ:" + k)
        px = {"AAA": [10, 11, 12.1], "BBB": [10, 9, 9.9]}
        uye = {20260106: ("AAA", "BBB"), 20260107: ("AAA",)}
        for k, v in px.items():
            for d, c in zip(self.GUN, v):
                mdb.ex("UPDATE bars SET c=? WHERE inst=? AND d=?", c, h(k), d)
                mdb.ex("INSERT OR REPLACE INTO bist(inst,d,flags) VALUES(?,?,?)", h(k), d, "H" if k in uye.get(d, ()) else "")
            mdb.ex("UPDATE quotes SET px=? WHERE sym=?", v[-1], "EQ:" + k)
        lv = [1000.0]
        lv.append(lv[0] * (100 * 11 + 300 * 9) / (100 * 10 + 300 * 10))
        lv.append(lv[1] * 12.1 / 11)
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(i, d, x) for d, x in zip(self.GUN, lv)])
        mdb.ex("INSERT INTO members(idx,code,d0) VALUES('XU100','AAA',20200101)")
        market.clear()
        a = market.attribution("XU100", 20260105)
        self.assertAlmostEqual(sum(x["pt"] for x in a["by"].values()), lv[-1] - lv[0], places=6)
        self.assertEqual((a["by"]["AAA"]["n"], a["by"]["BBB"]["n"], a["n"], a["dated"]), (2, 1, 2, True))
        b = market.attribution("XU100", 20260105, {"AAA": 10.0})                              # seans sürüyor
        self.assertAlmostEqual(sum(x["pt"] for x in b["by"].values()), lv[-1] * 1.1 - lv[0], places=6)


class TabloSirasi(unittest.TestCase):
    """Hangi şirketin mali tablosu yeniden istenir."""

    def setUp(self):
        temizle("inst", "fin", "fin_state", "members")
        inst.upsert([{"kind": "EQ", "code": k, "name": k, "ccy": "TRY"} for k in ("TAZE", "SILINDI", "BOS", "YENI", "ESKI")])
        now = time.time()
        mdb.many("INSERT INTO fin_state(code,grp,last_try,last_ok,last_period,first_period,err,stale) VALUES(?,?,?,?,?,?,?,?)", [
            ("TAZE", "XI_29", now, now, fin.newest_quarter(), 202001, None, 0),
            ("SILINDI", None, now - 86400, None, None, None, None, 1),            # şema geçişi yanlış tabloyu sildi; son deneme hatasızdı
            ("BOS", None, now - 86400, None, None, None, "Kaynak boş yanıt verdi", 1),
            ("ESKI", "XI_29", now - 60 * 86400, now - 60 * 86400, fin.newest_quarter(), 202001, None, 0)])

    def test_silinen_tablo_hemen_istenir_bos_donen_uc_gun_bekler(self):
        self.assertEqual(sorted(derived.fund_order()), ["ESKI", "SILINDI", "YENI"])

    def test_cevrimdisi_deneme_sayilmaz(self):
        with self.assertRaises(errors.Offline):
            fin.refresh("YENI")
        self.assertIsNone(mdb.row("SELECT * FROM fin_state WHERE code='YENI'"))


class TaramaDili(unittest.TestCase):
    R = {"A": {"fk": 5.0, "roe": 30.0, "mcap": 5e9, "sector": "Bankacılık", "rsi": 25.0}, "B": {"fk": 15.0, "roe": 10.0, "mcap": 50e9, "sector": "Bankacılık", "rsi": 55.0},
         "C": {"fk": None, "roe": 40.0, "mcap": 20e9, "sector": "Ulaştırma", "rsi": 75.0}, "D": {"fk": 8.0, "roe": None, "mcap": 1e9, "sector": "Ulaştırma", "rsi": 40.0}}

    def bul(self, q):
        u = screen.Universe(self.R, {k: k + " şirketi" for k in self.R}, {"XU100": {"A", "B", "C"}})
        return "".join(sorted(u.run(q)[0]))

    def test_sorgular(self):
        for q, w in (("fk<10", "AD"), ("fk<10 & roe>20", "A"), ("fk<10 ; roe>20", "A"), ("fk<10 ve roe>20", "A"), ("rsi<30 | rsi>70", "AC"), ("!(rsi<30 | rsi>70)", "BD"), ("5 <= fk < 10", "AD"), ("mcap>10mr", "BC"),
                     ("sektor=Bankacılık", "AB"), ('sektor="ulaştırma" & mcap<2mr', "D"), ("endeks=XU100 & roe>=30", "AC"), ("roe > 2*fk", "A"), ("fk < sek(fk)", "A"), ("kod=B", "B")):
            self.assertEqual(self.bul(q), w, q)

    def test_binlik_nokta(self):
        """1.000 bindir; 1.5 ve 1,5 bir buçuk."""
        for q, w in (("mcap>10.000mn", ("cmp", ">", ("f", "mcap"), ("num", 1e10))), ("px>1.000", ("cmp", ">", ("f", "px"), ("num", 1000.0))), ("px>1.234,5", ("cmp", ">", ("f", "px"), ("num", 1234.5))),
                     ("fk<1.5", ("cmp", "<", ("f", "fk"), ("num", 1.5))), ("fk<0.125", ("cmp", "<", ("f", "fk"), ("num", 0.125)))):
            self.assertEqual(screen.parse(q)[0], w, q)

    def test_bos_deger_gecmez(self):
        self.assertEqual(self.bul("!(fk<10)"), "B")                    # fk'si bilinmeyen C, tersine çevrilince de gelmez
        self.assertEqual(self.bul("!(fk<10 & roe>20)"), "B")
        self.assertEqual(self.bul("fk<10 | roe>35"), "ACD")            # öteki ölçüt sağlanıyorsa boş değer engel olmaz
        self.assertNotIn("C", self.bul("fk<999"))
        self.assertNotIn("C", self.bul("fk>-999"))
        self.assertNotIn("C", self.bul("fk!=3"))

    def test_hatalar_acik(self):
        for q in ("fk<", "olmayan>3", "fk<10 &", "(fk<10", "fk 10"):
            self.assertRaises(UserError, self.bul, q)


class Ifade(unittest.TestCase):
    def test_hesap(self):
        g = {"A": 10.0, "B": 4.0, "X:Y": 2.0, "SIFIR": 0.0, "BOS": None}.get
        v = lambda s: expr.value(expr.parse(s), g)
        self.assertEqual(v("A/B"), 2.5)
        self.assertEqual(v("A-B-1"), 5.0)
        self.assertEqual(v("(A+B)*2/X:Y"), 14.0)
        self.assertEqual(v("-A+B"), -6.0)
        self.assertIsNone(v("A/SIFIR"))
        self.assertIsNone(v("A+BOS"))
        self.assertEqual(expr.symbols(expr.parse("A/B*A")), ["A", "B"])

    def test_taninma(self):
        for s, w in (("THYAO/USDTRY", True), ("XAUUSD*USDTRY/31.1035", True), ("THYAO", False), ("XU100", False), ("BRK.B", False), ("", False)):
            self.assertEqual(expr.is_expr(s), w, s)
        for s in ("A/", "(A", "A//B", "A B"):
            self.assertRaises(UserError, expr.parse, s)


class Sembol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temizle("inst", "bars", "bist", "ca")
        inst.load_world()
        inst.upsert([{"kind": "EQ", "code": "THYAO", "name": "Türk Hava Yolları", "ccy": "TRY"}, {"kind": "EQ", "code": "ALTNY", "name": "Altınay Savunma", "ccy": "TRY"}, {"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])

    def test_bul(self):
        for t, w in (("thyao", "EQ:THYAO"), ("THYAO TI Equity", "EQ:THYAO"), ("dolar", "FX:USDTRY"), ("altın", "CMD:GRAMALTIN"), ("bist", "IDX:XU100"), ("EQ:THYAO", "EQ:THYAO"), ("spx", "W:SPX")):
            self.assertEqual((inst.find(t) or {}).get("sym"), w, t)
        self.assertIsNone(inst.find("YOKBÖYLE"))
        self.assertEqual(inst.search("altın")[0]["sym"], "CMD:GRAMALTIN")
        self.assertEqual(inst.search("hava yol")[0]["sym"], "EQ:THYAO")

    def test_araci_kurum_yazimi(self):
        for t in ("THYAO.E", "thyao.is", "THYAO E", "thy"):
            self.assertEqual((inst.find(t) or {}).get("sym"), "EQ:THYAO", t)
        self.assertIsNone(inst.find("THYAO.R"))                    # rüçhan hakkı hissenin kendisi değildir

    def test_ad_ya_da_yanlis_kod(self):
        self.assertEqual(inst.guess("türk hava")["sym"], "EQ:THYAO")
        self.assertEqual(inst.guess("savunma")["sym"], "EQ:ALTNY")
        self.assertIsNone(inst.guess("xq"))
        with self.assertRaises(UserError) as c:
            inst.resolve("THYOA", ("EQ",))
        self.assertIn("THYAO", c.exception.hint)

    def test_tur_denetimi(self):
        with self.assertRaises(UserError) as c:
            inst.resolve("USDTRY", ("EQ",))
        self.assertIn("USDTRY bu ekranda açılamıyor: döviz", str(c.exception))


class Seri(unittest.TestCase):
    def test_toplama(self):
        h = {"d": [20260130, 20260202, 20260227, 20260302], "o": [1, 2, 3, 4], "h": [5, 9, 4, 6], "l": [1, 2, 0.5, 4], "c": [2, 3, 3.5, 5], "v": [10, None, 30, 40], "val": [1, 2, 3, 4]}
        m = bars.resample(h, "M")
        self.assertEqual((m["d"], m["o"], m["h"], m["l"], m["c"], m["v"]), ([20260130, 20260227, 20260302], [1, 2, 4], [5, 9, 6], [1, 0.5, 4], [2, 3.5, 5], [10, 30, 40]))
        self.assertEqual(len(bars.resample(h, "Q")["d"]), 1)

    def test_asof(self):
        f = bars.asof([20260105, 20260109], [1.0, 2.0], 12)
        self.assertEqual([f(20260104), f(20260105), f(20260108), f(20260112), f(20260301)], [None, 1.0, 1.0, 2.0, None])

    def test_bosluk(self):
        self.assertEqual(ingest._gaps([20160104, 20160105, 20160110]), 0)
        self.assertEqual(ingest._gaps([20160104, 20180105, 20180106]), 1)

    def test_endeks_kaynak_hatasi(self):
        """100'e bölünmüş aylar geri çarpılır, tek günlük imkânsız değer atılır; gerçek sert günler kalır."""
        v = {20100630: 1250.0, 20100701: 1267.0, 20100702: 13.09, 20100705: 13.2, 20101231: 14.37, 20110103: 1471.3, 20110104: 1480.0}
        self.assertEqual([round(x) for x in ingest.idx_clean(v).values()], [1250, 1267, 1309, 1320, 1437, 1471, 1480])
        self.assertEqual(ingest.idx_clean({19991228: 142.0, 20000103: 33.2, 20000104: 163.0}), {19991228: 142.0, 20000104: 163.0})
        self.assertEqual(ingest.idx_clean({20010220: 75.1, 20010221: 65.0, 20010222: 78.1}), {20010220: 75.1, 20010221: 65.0, 20010222: 78.1})

    def test_tufe_uzatma(self):
        mdb.ex("DELETE FROM obs WHERE id='TUFE'")
        series.load()
        mdb.many("INSERT INTO obs(id,d,v) VALUES('TUFE',?,?)", [(m * 100 + 1, tufe(m)) for m in range(202601, 202612)])
        mdb.ex("INSERT OR REPLACE INTO series(id,updated,last_d) VALUES('TUFE',?,?)", time.time(), 20261101)
        self.assertTrue(math.isclose(series.cpi_at(202612), tufe(202612), rel_tol=1e-9))      # yayımlanmamış ay son üç ayın hızıyla
        self.assertIsNone(series.cpi_at(202512))
        self.assertIsNone(series.cpi_at(202709))
        with mock.patch.object(series.cal, "today", return_value=20261224):
            self.assertEqual(series.cpi_note(), "Son açıklanan TÜFE Kasım 2026 ayının. Aralık 2026 son üç ayın hızıyla uzatıldı.")
            mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", [("BEKAY", 20261201, 0.79), ("BEKAY1", 20261101, 5.0), ("BEKAY1", 20261201, 1.5)])
            try:
                self.assertAlmostEqual(series.cpi_at(202612), tufe(202611) * 1.0079)             # anketin beklentisi; eski anketin aynı ay için dediği değil
                self.assertAlmostEqual(series.cpi_at(202702), tufe(202611) * 1.0079 * 1.015 * 1.02)
                self.assertEqual(series.cpi_note(), "Son açıklanan TÜFE Kasım 2026 ayının. Aralık 2026 (%0,79) için TCMB anketinin beklentisi kullanıldı.")
            finally:
                mdb.ex("DELETE FROM obs WHERE id LIKE 'BEKAY%'")


class HisseAdi(unittest.TestCase):
    def test_borsa_fonu(self):
        for ham, x in (("Zıraat Portfoy Bıst Lıkıt Banka HY Byf", "Ziraat Portföy BIST Likit Banka Hisse"), ("Albaraka PY Kıra SER. KAT. Gsyf", "Albaraka Portföy Kira Sertifikası Katılım GSYF"), ("Osmanlı P Bıst Tlref(tl) End Byf", "Osmanlı Portföy BIST TLREF Endeks"),
                       ("Zıraat Portfoy BIST30 EA Endeksı Hsy Byf", "Ziraat Portföy BIST 30 Eşit Ağırlıklı Endeksi Hisse"),
                       ("Albaraka PY Sekızıncı Karma GMYF", "Albaraka Portföy Sekizinci Karma GMYF"), ("IYFGMSSPTXTRCINFM00029NAI", "İnfo Yatırım Gümüş Sertifikası")):
            self.assertEqual(inst.tidy_fund(ham), x)
            self.assertEqual(inst.tidy_fund(x), x)

    def test_duzelt(self):
        for ham, unvan, x in (("Bastas Baskent Cımento", "BAŞTAŞ BAŞKENT ÇİMENTO SANAYİ VE TİCARET A.Ş.", "Baştaş Başkent Çimento"), ("Anadolu Hayat Emeklilik A.Ş.", "", "Anadolu Hayat Emeklilik"),
                              ("Bim Birleşik Mağazalar A.Ş", "BİM BİRLEŞİK MAĞAZALAR A.Ş.", "Bim Birleşik Mağazalar"), ("Cvk Maden", "CVK MADEN İŞLETMELERİ A.Ş.", "CVK Maden"), ("Innosa Teknolojı", "İNNOSA TEKNOLOJİ A.Ş.", "İnnosa Teknoloji"),
                              ("Alarko Carrier", "ALARKO CARRIER SANAYİ VE TİCARET A.Ş.", "Alarko Carrier"), ("Maçkolik", "MACKOLİK İNTERNET HİZMETLERİ TİCARET A.Ş.", "Maçkolik"), ("GrainTurk Tarım", "GRAINTURK TARIM A.Ş.", "GrainTurk Tarım"), ("TSKB", "", "TSKB")):
            self.assertEqual(inst.tidy(ham, unvan), x)
            self.assertEqual(inst.tidy(x, unvan), x, "ikinci kez uygulanınca değişmemeli")

    def test_unvanla_aranir(self):
        inst.upsert([{"kind": "EQ", "code": "ADTST", "name": "eski"}])
        mdb.ex("UPDATE inst SET meta=? WHERE sym='EQ:ADTST'", json.dumps({"title": "ÖRNEK ÇELİK SANAYİ A.Ş."}, ensure_ascii=False))
        inst.clear()
        self.assertGreater(inst.name_stocks({"ADTST": "Ornek Celık A.Ş"}), 0)
        self.assertEqual(inst.get("EQ:ADTST")["name"], "Örnek Çelik")
        self.assertIn("ADTST", [x["code"] for x in inst.search("ornek celik sanayi")])
        self.assertEqual(inst.name_stocks(), 0)


if __name__ == "__main__":
    unittest.main()

"""Tahvil, vadeli ve fon hesapları: bilinen örnekler, gidiş dönüş denemeleri, ağsız ve geçici depoyla ekranlar."""
import datetime as dt
import math
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, errors, paths, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import bars, bonds, etken, fund, inst, kupon, makro, opt, pf, risk, stats, surum

db.init()
fn.load_all()
from bt.fn import fon, tahvil, vadeli        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)

G = dt.date


def temizle(*ts):
    assert paths.DATA.name.startswith("bt-test-"), "Testler geçici klasörde çalışmalı: python3 -m unittest tests.test_tahvil"
    for t in ts:
        mdb.ex(f"DELETE FROM {t}")
    inst.clear()
    opt.reset()
    fund.reset()
    bonds._book.update(k=None, v={})
    bonds._fits.clear()


class Excel(unittest.TestCase):
    """Microsoft'un PRICE, YIELD, DURATION ve MDURATION belgelerindeki örnekler."""

    def test_fiyat(self):
        b = tahvil.calc("30/360", G(2008, 2, 15), G(2017, 11, 15), 5.75, 2, y=6.5)
        self.assertAlmostEqual(b["clean"], 94.63436162, places=6)
        self.assertAlmostEqual(b["accrued"], 5.75 / 4, places=9)

    def test_getiri(self):
        b = tahvil.calc("30/360", G(2008, 2, 15), G(2016, 11, 15), 5.75, 2, clean=95.04287)
        self.assertAlmostEqual(b["ytm"], 6.5, places=5)

    def test_sure(self):
        b = tahvil.calc("ACT/ACT", G(2008, 1, 1), G(2016, 1, 1), 8, 2, y=9)
        self.assertAlmostEqual(b["mac"], 5.993774956, places=6)
        self.assertAlmostEqual(b["mod"], 5.735669814, places=6)


class TLTahvil(unittest.TestCase):
    def test_isin(self):
        p = bonds.parse("TRT160431T35")
        self.assertEqual((p["maturity"], p["bill"], p["sukuk"], p["fx"]), (20310416, False, False, False))
        self.assertTrue(bonds.parse("TRB061027T19")["bill"])
        self.assertTrue(bonds.parse("TRD100227T18")["sukuk"])
        self.assertTrue(bonds.parse("TRT240327F12")["fx"])
        for k in ("TRT320431T35", "TRFAKBK12345", "", None):
            self.assertIsNone(bonds.parse(k))

    def test_bulten_ornegi(self):
        """24.12.2026 bülteni: vadeye 1573 gün, temiz fiyat 93,45, basit getiri %36,22 → yıllık kupon %33,26."""
        c = bonds.tl_coupon(93.45, 36.22, 1573)
        self.assertAlmostEqual(c, 33.26, delta=0.02)
        self.assertAlmostEqual(bonds.tl_price(36.22, 33.26, 1573)[0], 93.45, delta=0.01)

    def test_gidis_donus(self):
        for c in (0.0, 12.0, 37.5):
            for n in (40, 181, 182, 183, 500, 3000):
                with self.subTest(kupon=c, gun=n):
                    p, acc = bonds.tl_price(41.0, c, n)
                    self.assertAlmostEqual(bonds.tl_yield(p, c, n), 41.0, places=6)
                    self.assertAlmostEqual(bonds.tl_coupon(p, 41.0, n), c, places=6)
                    self.assertTrue(0 <= acc < c / 2 + 1e-9)

    def test_son_donem_basit(self):
        self.assertAlmostEqual(bonds.tl_price(40, 0, 91)[0], 100 / (1 + 0.40 * 91 / 365), places=9)
        p, a = bonds.tl_price(40, 30, 100)
        self.assertAlmostEqual(p + a, 115 / (1 + 0.40 * 100 / 365), places=9)
        self.assertAlmostEqual(a, 15 * 82 / 182, places=9)

    def test_kupon_gununde_kupon_getiriye_esitse_fiyat_yuzdur(self):
        self.assertAlmostEqual(bonds.tl_price(36, 36, 182 * 6)[0], 100, places=9)

    def test_bilesik(self):
        self.assertAlmostEqual(bonds.compound(40), 44.0, places=9)
        for y, n, z in ((40, 90, True), (40, 90, False), (40, 900, False)):
            self.assertAlmostEqual(bonds.simple(bonds.compound(y, n, z), n, z), y, places=9)

    def test_sozluk_sayisal_turevle_tutar(self):
        s, m = G(2026, 12, 24), G(2031, 4, 15)
        b = bonds.tl_bond(s, m, 33.26, y=36.22)
        up, dn = (bonds.tl_bond(s, m, 33.26, y=36.22 + x)["dirty"] for x in (0.5, -0.5))
        self.assertAlmostEqual((dn - up) / b["dirty"] / 0.01, b["mod"], delta=0.002)
        self.assertAlmostEqual(b["dirty"], sum(a * b["df"]((d - s).days) for d, a in b["flows"]), places=6)
        self.assertAlmostEqual(b["mac"], b["mod"] * (1 + 0.3622 / 2) * 364 / 365, places=3)
        self.assertAlmostEqual(bonds.tl_bond(s, m, 33.26, clean=b["clean"])["ytm"], 36.22, places=6)

    def test_kitap(self):
        """Bültenden tür ve kupon: sabit, kuponsuz, enflasyona endeksli, getirisi hesaplanmayan."""
        temizle("ttb", "inst")
        rows, ds = [], [20261221, 20261222, 20261223, 20261224]
        for i, d in enumerate(ds):
            t = tr.to_date(d)
            for isin, c, y in (("TRT160431T35", 33.26, 36.0 + i / 10), ("TRB061027T19", 0.0, 38.0), ("TRT131130T14", 2.9, 5.0 + i / 10), ("TRT050630T11", None, None)):
                n = (tr.to_date(bonds.parse(isin)["maturity"]) - t).days
                px = 97.0 if c is None else round(bonds.tl_price(y, c, n)[0], 3)
                rows.append((d, isin, "OPSN", "TRY", n, px, y, bonds.compound(y, n) if y else None, 1e7, 5))
        mdb.many("INSERT INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades) VALUES(?,?,?,?,?,?,?,?,?,?,?)", [r[:2] + (r[1] + "_KESN_T1",) + r[2:] for r in rows])
        b = bonds.book()
        self.assertEqual({k: v["typ"] for k, v in b.items()}, {"TRT160431T35": "SABIT", "TRB061027T19": "KUPONSUZ", "TRT131130T14": "TUFE", "TRT050630T11": "DEGISKEN"})
        self.assertAlmostEqual(b["TRT160431T35"]["coupon"], 33.26, places=6)
        self.assertEqual(b["TRB061027T19"]["coupon"], 0.0)
        self.assertEqual(bonds.register(), 4)
        self.assertEqual(bonds.register(), 0)
        self.assertEqual(inst.get("BOND:TRT160431T35")["ccy"], "TRY")
        self.assertEqual(bonds.day_before(20261224, 2), 20261222)


class Kupon(unittest.TestCase):
    """Elde tutulan kâğıdın günlük değeri ve nakit akımı. Bülten satırları elle yazılmış formülle üretilir."""
    BUGUN = 20261224

    def setUp(self):
        temizle("ttb", "inst", "obs")
        mdb.ex("DELETE FROM kv WHERE k LIKE 'eurobond:%'")
        mdb.many("INSERT INTO obs(id,d,v) VALUES('TUFE',?,?)", [(q, 3000.0 + 100 * i) for i, q in enumerate((20260131, 20260228, 20260331, 20260430, 20260531, 20260630, 20260731, 20260831, 20260930, 20261031, 20261130))])
        mdb.ex("INSERT OR REPLACE INTO series(id,name,last_d,updated) VALUES('TUFE','TÜFE',20261130,?)", time.time())
        kupon._mem.clear()
        self.p = [mock.patch.object(cal, "today", return_value=self.BUGUN)]
        for x in self.p:
            x.start()
            self.addCleanup(x.stop)
        self.addCleanup(self._sil)

    def _sil(self):
        temizle("ttb", "inst", "obs")
        mdb.ex("DELETE FROM kv WHERE k LIKE 'eurobond:%'")
        mdb.ex("DELETE FROM series WHERE id='TUFE'")
        kupon._mem.clear()

    def yaz(self, isin, rows, ccy="TRY"):
        """rows: (gün, temiz fiyat, getiri, işlemiş faiz, kupon günü, katsayı)"""
        m = tr.to_date(bonds.parse(isin)["maturity"])
        mdb.many("INSERT INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades,s,acc,kup,ratio) VALUES(?,?,?,'OPSN',?,?,?,?,NULL,1e7,5,?,?,?,?)",
                 [(d, isin, isin + "_KESN_T1", ccy, (m - tr.to_date(d)).days, px, y, d, acc, kup, ra) for d, px, y, acc, kup, ra in rows])

    @staticmethod
    def gunler(a, b):
        return [d for d in (tr.ymd(tr.to_date(a) + dt.timedelta(days=i)) for i in range((tr.to_date(b) - tr.to_date(a)).days + 1)) if cal.is_trading_day(d)]

    def test_sabit(self):
        """Vade 12.06.2028; 182 günlük dönemler 14.12.2026'da kupon verir. Yıllık %36 → 18 TL."""
        k0, k1 = 20261214, 20270614
        rows = []
        for d in self.gunler(20261101, 20261223):
            e = k0 if d < k0 else k1
            rows.append((d, 97.0, 38.0, round(18 * (182 - (tr.to_date(e) - tr.to_date(d)).days) / 182, 6), e, 1.0))
        self.yaz("TRT120628T11", rows)
        p = kupon.paper("BOND:TRT120628T11")
        self.assertEqual([p.kups[-1], p.mult, p.k], [20280612, 0.01, None])
        self.assertIn(k0, p.kups)
        self.assertAlmostEqual(p.amount(k0)[0], 18, places=4)
        self.assertAlmostEqual(p.full(20261211), 97 + 18 * 179 / 182, places=4)
        self.assertAlmostEqual(p.full(20261214), 97.0, places=4)          # kupon günü tam değer kupon kadar düşer
        self.assertAlmostEqual(p.full(20261224), 97 + 18 * 10 / 182, places=4)   # bültenden sonraki gün: faiz işlemeyi sürdürür
        ev = p.events(20261101, 20280612)
        self.assertEqual([(e["d"], e["typ"]) for e in ev], [(20261214, "KUPON"), (20270614, "KUPON"), (20271213, "KUPON"), (20280612, "KUPON"), (20280612, "ITFA")])
        self.assertTrue(all(e["sure"] for e in ev))
        self.assertAlmostEqual(sum(e["x"] for e in ev), 4 * 18 + 100, places=4)
        self.assertEqual([e["d"] for e in kupon.ahead("BOND:TRT120628T11")], [20270614, 20271213])

    def test_risk_icin_getiri_ve_sure(self):
        """Kupon günü değer düşer ama getiri düşmez; süre, bütün ödemelerden çözülen getiriyle hesaplanır."""
        k0, k1 = 20261214, 20270614
        rows = [(d, 97.0, 38.0, round(18 * (182 - (tr.to_date(e) - tr.to_date(d)).days) / 182, 6), e, 1.0) for d in self.gunler(20261101, 20261223) for e in [k0 if d < k0 else k1]]
        self.yaz("TRT120628T11", rows)
        inst.upsert([{"kind": "BOND", "code": "TRT120628T11", "name": "x", "ccy": "TRY", "last_d": 20280612}])
        env, ds = pf.Env(), self.gunler(20261201, 20261223)
        v = risk.level("BOND:TRT120628T11", ds, env)
        p = kupon.paper("BOND:TRT120628T11")
        i = ds.index(k0)
        self.assertAlmostEqual(v[i] / v[i - 1], (p.full(k0) + 18) / p.full(ds[i - 1]), places=6)
        self.assertTrue(all(b > a for a, b in zip(v, v[1:])))
        m, d0 = p.mdur(self.BUGUN), p.full(self.BUGUN)
        fs = [((tr.to_date(e["d"]) - tr.to_date(self.BUGUN)).days / 365, e["x"]) for e in p.events(self.BUGUN, 20280612)]
        y = stats._bisect(lambda q: sum(x / (1 + q) ** n for n, x in fs) - d0, 0.0, 5.0)
        up = sum(x / (1 + y + 0.0001) ** n for n, x in fs)
        self.assertAlmostEqual((up / d0 - 1) * 100 / 0.01, -m, places=2)                         # %1 puan yerine yüz binde bir oynatılarak
        T = mock.Mock(u="TR", no={"faiz": 0}, x={202651: [3.0]})
        self.assertAlmostEqual(etken._kendi(T, "BOND:TRT120628T11", "TRY", env)[0][202651], -3 * m)

    def test_enflasyona_endeksli(self):
        """Referans endeks 15.12.2026: eylül 3.800, ekim 3.900 → 3.800 + 14/31 × 100. İhraçta 1.900 idi."""
        self.assertAlmostEqual(kupon.ref_index(20261215), 3800 + 14 / 31 * 100, places=9)
        ref = lambda d: kupon.ref_index(d) / 1900
        rows = []
        for d in self.gunler(20261101, 20261223):
            e = 20270111 if d < 20270111 else 20270712
            rows.append((d, 99.0, 5.0, round(1.5 * (182 - (tr.to_date(e) - tr.to_date(d)).days) / 182, 6), e, ref(d)))
        self.yaz("TRT090130T19", rows)
        p = kupon.paper("BOND:TRT090130T19")
        self.assertEqual(p.typ, "TUFE")
        self.assertAlmostEqual(p.k, 1 / 1900, places=9)
        d = 20261215
        self.assertAlmostEqual(p.full(d), (99 + 1.5 * (182 - 27) / 182) * ref(d), places=4)
        a, b = kupon.ahead("BOND:TRT090130T19", 300)
        self.assertAlmostEqual(a["x"], 1.5 * (3900 + 10 / 31 * 100) / 1900, places=4)      # ekim ve kasım açıklandı: kesin
        self.assertEqual((a["d"], a["sure"], b["sure"]), (20270111, True, False))           # nisan ve mayıs açıklanmadı: yaklaşık

    def test_degisken_faizli(self):
        """Oran dönem içinde değişir; birikim gözlemlerden okunur, görülmemiş dönemin kuponu bilinmez."""
        e = 20270104
        acc = lambda d: (lambda n: 0.10 * n if n <= 140 else 14 + 0.12 * (n - 140))(182 - (tr.to_date(e) - tr.to_date(d)).days)
        self.yaz("TRT030128T17", [(d, 101.0, None, round(acc(d), 6), e, 1.0) for d in self.gunler(20261101, 20261223)])
        p = kupon.paper("BOND:TRT030128T17")
        self.assertEqual(p.typ, "DEGISKEN")
        for d in (20261104, 20261118, 20261121, 20261220):                  # iki gözlem arasındaki hafta sonu da doğrusal
            self.assertAlmostEqual(p.accrued(d), acc(d), places=4)
        x, sure = p.amount(e)
        self.assertAlmostEqual(x, 14 + 0.12 * 42, places=3)                   # son orandan uzatılır, ama daha 12 gün var
        self.assertFalse(sure)
        self.assertEqual(p.amount(20270705), (None, False))
        ev = kupon.ahead("BOND:TRT030128T17")
        self.assertEqual([(q["d"], q["sure"]) for q in ev], [(20270104, False), (20270705, False)])
        self.assertAlmostEqual(ev[1]["x"], x, places=6)                       # tahmin olarak son kupon; portföye kendiliğinden yazılmaz
        self.assertIsNone(p.events(20261224, 20271231)[1]["x"])

    def test_kuponsuz(self):
        """91 gün kala 91,00: basit getiri aynı kalarak vadede 100 olur."""
        self.yaz("TRB240327T14", [(20261223, 91.0, 39.67, None, None, 1.0)])
        p = kupon.paper("BOND:TRB240327T14")
        self.assertEqual(p.typ, "KUPONSUZ")
        self.assertAlmostEqual(p.full(20261223), 91)
        self.assertAlmostEqual(p.full(20270324), 100)
        self.assertAlmostEqual(p.full(20270207), 100 / (1 + (100 / 91 - 1) * 45 / 91), places=9)
        self.assertEqual([(e["typ"], e["x"]) for e in p.events(20261223, 20271231)], [("ITFA", 100.0)])

    def test_altina_dayali(self):
        """Fiyatı 1 gram içindir; itfa bedeli o günün altın fiyatı olduğu için kendiliğinden yazılmaz."""
        self.yaz("TRD010827T61", [(d, 6200.0, None, None, 20270201, 1.0) for d in self.gunler(20261201, 20261223)])
        p = kupon.paper("BOND:TRD010827T61")
        self.assertEqual((p.typ, p.mult), ("ALTIN", 1.0))
        self.assertAlmostEqual(p.full(20261223), 6200)
        self.assertEqual({e["typ"] for e in p.events(20261224, 20280101)}, {"KUPON"})
        self.assertTrue(all(e["x"] is None for e in p.events(20261224, 20280101)))

    def test_elle_fiyat_tam_tutardir(self):
        self.yaz("TRT120628T11", [(d, 97.0, 38.0, round(18 * (182 - (tr.to_date(20270614) - tr.to_date(d)).days) / 182, 6), 20270614, 1.0) for d in self.gunler(20261214, 20261223)])
        p = kupon.marked("BOND:TRT120628T11", [(20261224, 105.0)])
        self.assertAlmostEqual(p.full(20261224), 105)
        self.assertAlmostEqual(p.full(20261231), 105 + 18 * 7 / 182, places=6)
        self.assertNotAlmostEqual(kupon.paper("BOND:TRT120628T11").full(20261224), 105)      # ortak nesne değişmez

    def test_eurobond(self):
        """%6 dolar tahvili: altı ayda bir 3 dolar, 30/360. Banka fiyatı işlemiş faizi içerir."""
        m = 20310715
        for d in (20261218, 20261221, 20261222, 20261223):
            px = {q: round(stats.bond(bonds.eb_settle(d, q), tr.to_date(m), 6.0, 2, y=y, basis="30/360")["dirty"], 6) for q, y in (("bid", 7.2), ("ask", 7.0))}
            cache.write(f"eurobond:{d}", [{"isin": "US900123ZZ11", "ccy": "USD", "maturity": m, "bid": px["bid"], "ask": px["ask"], "bid_yld": 7.2, "ask_yld": 7.0}], "Deneme", tr.iso(d))
        p = kupon.paper("EUB:US900123ZZ11")
        self.assertAlmostEqual(p.c, 3.0, places=6)
        self.assertEqual([k for k in p.kups if k > 20260101][:3], [20260115, 20260715, 20270115])
        temiz = p.clean(20261223)
        self.assertAlmostEqual(p.full(20261223), temiz + 3 * 158 / 180, places=6)          # 15 Temmuz → 23 Aralık: 5 ay 8 gün
        self.assertAlmostEqual(p.full(20270115), temiz, places=6)
        self.assertEqual([(e["d"], round(e["x"], 6)) for e in kupon.ahead("EUB:US900123ZZ11")], [(20270115, 3.0), (20270715, 3.0)])

    def test_eurobond_tarafi_ve_kupon_gecisi(self):
        """Getirinin tarafı başlıkta yazar, liste ile tahvilin sayfası aynı orta getiriyi verir. Kupon günü alış ile satış valörünün arasına
        düşünce alış fiyatı kuponu içerir, satış içermez: alış satıştan yüksek görünür ve işaretlenir."""
        for d in (20261222, 20261223, 20261224, 20261225):
            bs = []
            for i, m in (("US900123ZZ26", 20310626), ("US900123ZZ15", 20310715)):
                px = {q: round(stats.bond(bonds.eb_settle(d, q), tr.to_date(m), 6.0, 2, y=y, basis="30/360")["dirty"], 6) for q, y in (("bid", 7.2), ("ask", 7.0))}
                bs.append({"isin": i, "ccy": "USD", "maturity": m, "bid": px["bid"], "ask": px["ask"], "bid_yld": 7.2, "ask_yld": 7.0})
            cache.write(f"eurobond:{d}", bs, "Deneme", tr.iso(d))
        b = bonds.eb_on(20261225)["US900123ZZ26"]
        self.assertGreater(b["bid"], b["ask"])
        self.assertEqual([bonds.eb_ex(bonds.eb_on(d)["US900123ZZ26"], d) for d in (20261223, 20261224, 20261225)], [None, 20261226, 20261226])
        v = lambda x: x["v"] if isinstance(x, dict) else x
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ)):
            for taraf, ad, y in ((None, "Getiri, orta", 7.1), ("ask", "Getiri, alırken", 7.0), ("bid", "Getiri, satarken", 7.2)):
                t = next(x for x in fn.run("EURO", {"taraf": taraf} if taraf else {})["blocks"] if x.get("title") == "Dolar tahvilleri")
                q = {v(r["i"]): r for r in t["rows"]}
                self.assertEqual(next(c["label"] for c in t["cols"] if c["id"] == "y"), ad)
                self.assertAlmostEqual(v(q["US900123ZZ26"]["y"]), y)
                self.assertEqual([q[i][k]["c"] if isinstance(q[i][k], dict) else "" for i in ("US900123ZZ26", "US900123ZZ15") for k in "ba"], ["warn", "warn", "", ""])
                self.assertIn("Sarı fiyatlarda", t["note"])
            inst.upsert([{"kind": "EUB", "code": "US900123ZZ26", "name": "Hazine dolar tahvili", "ccy": "USD"}])
            k = {x["k"]: x for x in fn.run("EURO", {"s": "US900123ZZ26"})["blocks"][0]["items"]}
        self.assertEqual((k["Getiri, orta"]["v"], k["Getiri, orta"]["s"]), ("%7,10", "alırken %7,00 · satarken %7,20"))
        self.assertIn("26 Ara kuponuyla", k["Satış fiyatı"]["s"])

    def test_egri_tahvilin_olmadigi_vadeye_uzatilmaz(self):
        """Avroda bir yıldan uzun en kısa kâğıt üç yılı aşınca eğri 1 yılda eksi getiri veriyordu; başabaş kur tablosu da o sayıdan hesaplanıyordu."""
        xs = [{"ccy": "EUR", "years": t, "yld": y, "ask_yld": y} for t, y in ((0.5, 1.61), (3.4, 5.20), (4.6, 5.95), (7.2, 6.17), (7.9, 6.34))] + [{"ccy": "USD", "years": 1.0, "yld": 6.5, "ask_yld": 6.5}]
        s = tahvil._eb_egri(xs, "EUR", "ask")
        self.assertEqual([s(t) for t in (0.75, 1, 2, 3, 8.1)], [None] * 5)
        for t in (3.4, 5, 7, 7.9):
            self.assertTrue(5 < s(t) < 6.6, (t, s(t)))
        self.assertIsNone(tahvil._eb_egri(xs[:4], "EUR", "ask"))                                     # üç noktadan eğri çizilmez

    def test_bos_sutun_cizilmez(self):
        cols = [{"id": "d"}, {"id": "y"}, {"id": "e"}]
        self.assertEqual([c["id"] for c in tahvil.dolu(cols, [{"d": 1, "y": None}, {"d": 2, "y": None, "e": 0.0}])], ["d", "e"])


class Egri(unittest.TestCase):
    def setUp(self):
        self.f = bonds.Fit(0, [0.28, 0.12, -0.06], 1.5, 0, 0, 0.1, 9)

    def test_egri_geri_bulunur(self):
        bs = []
        for i, n in enumerate((60, 150, 300, 480, 700, 900, 1200, 1600, 2100, 2700, 3100)):
            c = 0 if n < 200 else 20 + 2 * i
            k = bonds._periods(n)[0] if c else 1
            fl = [((n - j * bonds.PER) / 365, c / 2 + (100 if j == 0 else 0)) for j in range(k)][::-1]
            bs.append((fl, sum(a * self.f.df(t) for t, a in fl), 1.0))
        g = bonds.ns_fit(bs)
        for t in (0.3, 1, 2, 5, 8):
            self.assertAlmostEqual(g.zero(t), self.f.zero(t), delta=0.05)
        self.assertLess(g.err, 2)
        # tek aykırı işlem eğriyi kaydırmaz
        bs[4] = (bs[4][0], bs[4][1] * 0.9, 1.0)
        self.assertAlmostEqual(bonds.ns_fit(bs).zero(5), self.f.zero(5), delta=0.3)
        self.assertIsNone(bonds.ns_fit(bs[:4]))

    def test_basabas_kupon(self):
        """par(t): kuponu bu getiriyi veren tahvilin fiyatı eğriyle 100 çıkar."""
        for n in (182 * 2, 182 * 7, 1300):
            k, w = bonds._periods(n)
            y = bonds.simple(self.f.par(n / 365), n)
            s = sum(self.f.df((n - i * 182) / 365) for i in range(k))
            c = 200 * (1 - self.f.df(n / 365)) / (s - w)
            self.assertAlmostEqual(bonds.tl_price(y, c, n)[0], 100, places=5)
            self.assertAlmostEqual(self.f.annuity(n), s / 2 - w / 2, places=9)

    def test_ima_edilen_ileri_faiz(self):
        a = (1 + self.f.zero(2) / 100) ** 2 * (1 + self.f.fwd(2, 5) / 100) ** 3
        self.assertAlmostEqual(a, (1 + self.f.zero(5) / 100) ** 5, places=9)

    def test_takas_faizi(self):
        """Faiz paritesi: %40 TL ve %4 dolar faiziyle kurulan takas puanından %40 geri bulunur."""
        s, n = 51.0, 91
        p = (s * (1 + 0.40 * n / 365) / (1 + 0.04 * n / 360) - s) * 10000
        self.assertAlmostEqual(tahvil.swap_rate(p, s, n, 4.0), 40.0, places=9)


class Eurobond(unittest.TestCase):
    def test_kupon(self):
        m = G(2034, 5, 15)
        for ccy, c, y in (("USD", 7.625, 6.4), ("EUR", 5.2, 4.9), ("USD", 0.0, 6.0)):
            f, bs = bonds.eb_conv(ccy)
            for s in (G(2026, 12, 24), G(2034, 2, 3)):                    # olağan dönem ve son kupon dönemi
                with self.subTest(ccy=ccy, kupon=c, gun=s):
                    b = stats.bond(s, m, c or 1e-9, f, y=y, basis=bs)
                    px = b["dirty"]
                    if s.year == 2034:                                    # kaynak son dönemde basit iskonto kullanır
                        w = b["accrued"] / ((c or 1e-9) / f)
                        px = (100 + c / f) / (1 + y / 100 / f * (1 - w))
                    self.assertAlmostEqual(bonds.eb_coupon(px, y, s, m, f, bs), c, places=5)

    def test_yuvarlama(self):
        self.assertEqual(bonds.snap(7.6231), 7.625)
        self.assertEqual(bonds.snap(5.1987), 5.2)
        self.assertEqual(bonds.snap(6.1124), 6.11)

    def test_yakin_gun(self):
        ds = [20261123, 20261217, 20261223]
        self.assertEqual(bonds.near_day(ds, 20261224, 7), 20261217)
        self.assertEqual(bonds.near_day(ds, 20261224, 30), 20261123)
        self.assertIsNone(bonds.near_day(ds, 20261224, 91))


class EldeTutma(unittest.TestCase):
    def test_getiri_degismezse_kendi_getirisi(self):
        s, m = G(2026, 1, 1), G(2036, 1, 1)
        p = stats.bond(s, m, 5, 2, y=6)["dirty"]
        self.assertAlmostEqual(tahvil.horizon("ACT/ACT", s, m, 5, 2, 6, 0, G(2028, 1, 1), p), ((1.03 ** 4) - 1) * 100, delta=0.01)
        for q in (7, 5):                                                  # iki yıl sonra getiri bir puan yukarıda ya da aşağıda: kapalı formülle
            k = 1 + q / 200
            son = 2.5 * (1 - k ** -16) / (k - 1) + 100 * k ** -16 + 2.5 * sum(1.03 ** i for i in range(4))
            self.assertAlmostEqual(tahvil.horizon("ACT/ACT", s, m, 5, 2, 6, q - 6, G(2028, 1, 1), p), (son / p - 1) * 100, delta=0.01)

    def test_vadeye_dek_kayma_etkilemez(self):
        s, m = G(2026, 12, 24), G(2027, 5, 1)
        p = bonds.tl_bond(s, m, 30, y=40)["dirty"]
        a, b = (tahvil.horizon("TL", s, m, 30, 2, 40, q, m, p) for q in (0, 10))
        self.assertEqual(a, b)
        self.assertAlmostEqual(a, 40 * (m - s).days / 365, places=6)


class Opsiyon(unittest.TestCase):
    def test_ortuk_oynaklik(self):
        for cp in "CP":
            for k in (60, 95, 100, 140):
                for v in (0.12, 0.45, 1.3):
                    px = stats.black(cp, 100, k, 0.2, v, 0.38, fut=True)["px"]
                    if px - max(0, 100 - k if cp == "C" else k - 100) * math.exp(-0.38 * 0.2) > 0.005:      # zaman değeri kalmamışsa oynaklık okunamaz
                        with self.subTest(cp=cp, k=k, v=v):
                            self.assertAlmostEqual(opt.ivol(cp, px, 100, k, 0.2, 0.38), v, places=5)
        self.assertIsNone(opt.ivol("C", 19.0 * math.exp(-0.2), 120, 100, 0.5, 0.4))   # içsel değerin altında
        self.assertIsNone(opt.ivol("C", 1.0, 100, 100, 0, 0.4))

    def test_parite(self):
        df, F = 0.93, 337.4
        ps = [(k, stats.black("C", F, k, 0.25, 0.5, -math.log(df) / 0.25, fut=True)["px"], stats.black("P", F, k, 0.25, 0.5, -math.log(df) / 0.25, fut=True)["px"]) for k in range(280, 400, 10)]
        self.assertAlmostEqual(opt.parity(ps, df), F, places=6)
        self.assertIsNone(opt.parity([(100, None, 2.0)], df))

    def test_azami_sizi(self):
        r = [{"strike": k, "cp": c, "oi": q} for k, c, q in ((90, "P", 10), (100, "C", 50), (100, "P", 50), (110, "C", 10))]
        self.assertEqual(opt.max_pain(r), 100)
        self.assertEqual(opt.max_pain(r + [{"strike": 120, "cp": "P", "oi": 900}]), 120)
        self.assertIsNone(opt.max_pain(r[:2]))

    def test_paraya_yakin_ve_sabit_vade(self):
        self.assertAlmostEqual(opt.at_money([(90, 0.5), (110, 0.3), (130, None)], 100), 0.4)
        self.assertIsNone(opt.at_money([(130, 0.3)], 100))
        self.assertAlmostEqual(opt.const_mat([(10, 0.4), (50, 0.4)]), 0.4)
        self.assertAlmostEqual(opt.const_mat([(20, 0.3), (40, 0.5)]) ** 2 * 30, (0.09 * 20 + 0.25 * 40) / 2)
        self.assertEqual(opt.const_mat([(60, 0.35)]), 0.35)
        self.assertIsNone(opt.const_mat([]))

    def test_vadeli(self):
        self.assertAlmostEqual(opt.ann(110, 100, 73), (1.1 ** 5 - 1) * 100)
        self.assertIsNone(opt.ann(110, 100, 0))
        self.assertAlmostEqual(opt.between([(0, 100), (30, 103), (60, 106.09)], 45), 103 * 1.03 ** 0.5, places=6)
        self.assertAlmostEqual(opt.between([(0, 100), (30, 103)], 60), 106.09, places=6)
        self.assertEqual([opt.reading(a, b) for a, b in ((1, 1), (1, -1), (-1, 1), (-1, -1), (0, 1), (None, 1))], ["yeni alım", "satış kapanıyor", "yeni satış", "alış kapanıyor", "", ""])
        self.assertEqual([opt.tick(x) for x in (99.9, 100, 600, 1000, 3000)], [0.01, 0.05, 0.1, 0.25, 0.5])

    def test_tasima(self):
        """Payda spotla, kurda iki vade arasında; o gün işlem görmeyen sözleşme kullanılmaz."""
        f = lambda n, vol=1: {"n": n, "settle": 100 * 1.3 ** (n / 365), "vol": vol, "expiry": n}
        a = opt.carry("THYAO", [f(10), f(40), f(70)], 100.0)
        self.assertEqual((a["n"], round(a["a"], 6)), (40, 30.0))
        self.assertEqual(opt.carry("THYAO", [f(10), f(40, 0), f(70)], 100.0)["n"], 70)
        d = opt.carry("THYAO", [f(40)], 100.0, lambda e: 5.0)
        self.assertGreater(d["a"], 30)
        p = opt.carry("D_USDTRY", [f(10), f(40), f(70)], 55.0)           # spot başka saatten: sonucu etkilemez
        self.assertAlmostEqual(p["a"], 30.0, places=6)
        self.assertIsNone(opt.carry("D_USDTRY", [f(40)], 100.0))

    def test_kodlar(self):
        self.assertTrue(opt.flex("TM_O_USDTRYKE250327C56000"))
        self.assertTrue(opt.adjusted("F_THYAO0127N1"))
        self.assertFalse(opt.adjusted("F_THYAO0127"))
        self.assertEqual(opt.und_of("IDX:XU030"), "D_XU030D")
        self.assertEqual(opt.und_of("EQ:GARAN"), "GARAN")
        self.assertIsNone(opt.und_of("W:SPX"))
        self.assertEqual((opt.size("THYAO"), opt.size("D_XU030D"), opt.size("D_USDTRY")), (100, 10, 1000))
        self.assertEqual([opt.und("D_ELCBAS" + k)["name"] for k in ("12", "Q4", "Y")], ["Elektrik baz yükü, aralık", "Elektrik baz yükü, 4. çeyrek", "Elektrik baz yükü, yıllık"])

    def test_tasimanin_kaynagi(self):
        """İki paranın faiz farkı yalnız kurda vardır; payda ve endekste taşımayı TL faizi, ons altında ABD faizi belirler."""
        self.assertEqual([vadeli._gereken(u).split()[0] for u in ("D_USDTRY", "THYAO", "D_XU030D", "D_XAUUSD", "D_XAUTRY")], ["iki", "TL", "TL", "ABD", "TL"])


class Bulten(unittest.TestCase):
    """Bilinen oynaklıkla yazılmış bültenden zincir, geçmiş ve ekranlar."""
    D = [20261221, 20261222, 20261223, 20261224]
    V = 0.40

    @classmethod
    def setUpClass(cls):
        temizle("viop", "ttb", "inst", "bars", "kv", "funds", "files")
        rows = []

        def put(d, code, typ, u, e, cp, k, px, vol=10):
            rows.append((d, code, typ, u, e, cp, k, px, px, vol, 100.0, 5.0, px * vol * 100))
        for i, d in enumerate(cls.D):
            t0 = tr.to_date(d)
            for e, tag in ((20270129, "0127"), (20270226, "0227")):
                n = (tr.to_date(e) - t0).days
                F = (100 + i) * 1.3 ** (n / 365)
                put(d, f"F_AAA{tag}", "F", "AAA", e, None, None, F)
                put(d, f"F_USDTRY{tag}", "F", "D_USDTRY", e, None, None, (50 + i / 10) * 1.3 ** (n / 365))
                for k in range(80, 131, 5):
                    for cp in "CP":
                        put(d, f"O_AAAE{tag}{cp}{k}.00", "O", "AAA", e, cp, float(k), stats.black(cp, F, k, n / 365, cls.V, 0.0, fut=True)["px"])
        mdb.many("INSERT INTO viop(d,code,typ,und,expiry,cp,strike,settle,vwap,vol,oi,oi_chg,val) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}, {"kind": "FX", "code": "USDTRY", "name": "Dolar/TL", "ccy": "TRY"}])
        inst.upsert([{"kind": "FUT" if r[2] == "F" else "OPT", "code": r[1], "name": r[1], "ccy": "TRY", "last_d": r[4]} for r in rows if r[0] == cls.D[-1]])

    def test_zincir(self):
        cs = opt.chains("AAA", self.D[-1])
        self.assertEqual([c["e"] for c in cs], [20270129, 20270226])
        for c in cs:
            self.assertEqual(c["how"], "parite")
            self.assertAlmostEqual(c["F"], c["fut"], places=6)
            self.assertAlmostEqual(c["atm"], self.V, places=5)
            for k, v in c["ks"].items():
                for x in v.values():
                    if x["settle"] > 0.05:
                        self.assertAlmostEqual(x["iv"], self.V, places=4)
                if v["C"]["iv"] and v["P"]["iv"]:
                    self.assertAlmostEqual(v["C"]["delta"] - v["P"]["delta"], c["df"], places=3)

    def test_oynaklik_gecmisi(self):
        d, v = opt.iv_hist("AAA")
        self.assertEqual(d, self.D)
        for x in v:
            self.assertAlmostEqual(x, 40.0, delta=0.05)

    def test_gec_gelen_bulten(self):
        """İlk kurulumda bültenler yeniden eskiye iner; sonradan gelen eski gün de geçmişe girer."""
        q = mdb.tuples("SELECT * FROM viop WHERE d=?", self.D[0])
        mdb.ex("DELETE FROM viop WHERE d=?", self.D[0])
        mdb.ex("DELETE FROM kv WHERE k='viop:iv'")
        opt.reset()
        self.assertEqual(opt.iv_hist("AAA")[0], self.D[1:])
        mdb.many("INSERT INTO viop VALUES(" + ",".join("?" * len(q[0])) + ")", q)
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('viop',?,'ok',1,0)", self.D[0])
        self.assertEqual(opt.iv_hist("AAA")[0], self.D)
        self.assertEqual(sorted(opt.spot_hist("D_USDTRY")), self.D)

    def test_yeniden_okunan_bulten(self):
        """Eski bir gün yeniden okununca, satır sayısı aynı kalsa da, bellekteki ve depodaki sonuçlar yenilenir; öteki günler yeniden hesaplanmaz."""
        d, iv, spot = self.D[1], opt.iv_hist("AAA")[1], opt.spot_hist("D_USDTRY")[self.D[1]]
        px = lambda: next(x["settle"] for x in opt.day(d) if x["code"] == "O_AAAE0127C100.00")
        ilk = px()

        def yaz(k, at):
            mdb.ex("UPDATE viop SET settle=settle*? WHERE d=? AND (typ='O' OR und='D_USDTRY')", k, d)
            mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('viop',?,'ok',1,?)", d, at)
        yaz(1.1, 98)
        with mock.patch.object(opt, "atm30", wraps=opt.atm30) as f:
            y = opt.iv_hist("AAA")[1]
        self.assertEqual({x.args[1] for x in f.call_args_list}, {d})
        self.assertGreater(y[1], iv[1] + 2)
        self.assertEqual([y[0]] + y[2:], [iv[0]] + iv[2:])
        self.assertAlmostEqual(opt.spot_hist("D_USDTRY")[d], spot * 1.1, places=6)
        self.assertAlmostEqual(px(), ilk * 1.1, places=6)
        yaz(1 / 1.1, 99)
        self.assertAlmostEqual(opt.iv_hist("AAA")[1][1], iv[1], places=3)

    def test_spot_vadeliden(self):
        h = opt.spot_hist("D_USDTRY")
        self.assertEqual(sorted(h), self.D)
        self.assertAlmostEqual(h[self.D[-1]], 50.3, places=6)

    def test_dolardan_tl_faizi_iki_ekranda_ayni(self):
        """FX ile VIOP aynı faizi yazar: vadeli kapanışındaki spot, aynı ABD eğrisi, yalnız işlem gören vadeler. Gece kapanışı (50,9) hesaba girmez."""
        d = self.D[-1]
        inst.upsert([{"kind": "RT", "code": k, "name": k, "ccy": "USD"} for k in ("US1M", "US3M")])
        for s, v in (("FX:USDTRY", 50.9), ("RT:US1M", 4.0), ("RT:US3M", 4.0)):
            bars.put(s, [(d, None, None, None, v, None, None)], "cnbc")
        mdb.ex("INSERT INTO viop(d,code,typ,und,expiry,settle,vol,oi) VALUES(?,'F_USDTRY0427','F','D_USDTRY',20270430,60.0,0,5)", d)      # işlem görmemiş vade
        opt.reset()
        try:
            self.assertEqual([(round(t, 4), round(y, 4)) for t, y in opt.usd_yields(d)], [(0.0833, 4.04), (0.25, 4.04)])
            self.assertEqual([(n, round(y, 6)) for n, y in opt.implied_tl("D_USDTRY", d, 50.3, lambda t: 4.04)], [(36, 35.252), (64, 35.252)])
            self.assertAlmostEqual(opt.spot_at("D_USDTRY", 20261201)(d), 50.3)
            self.assertAlmostEqual(makro.kur_vadeli()[1], 50.3)
            kutu = lambda r, ad: next(x for b in r["blocks"] if b["t"] == "tiles" for x in b["items"] if x["k"] == ad)["v"]
            fx, vi = fn.run("FX", {"t": "vadeli"}), fn.run("VIOP", {})
            self.assertAlmostEqual(kutu(fx, "Dolar/TL"), 50.3)
            self.assertAlmostEqual(kutu(fx, "İma edilen TL faizi, 3 ay"), 35.252)
            self.assertEqual(kutu(vi, "Dolardan TL faizi"), "%35,25")
        finally:
            mdb.ex("DELETE FROM viop WHERE code='F_USDTRY0427'")
            mdb.ex("DELETE FROM bars WHERE d=?", d)
            opt.reset()

    def test_sozlesme_gecmisi(self):
        r = opt.contract("O_AAAE0127C100.00")
        t = opt.track(r, lambda d: None)
        self.assertEqual(len(t), 4)
        self.assertAlmostEqual(t[-1]["iv"], self.V, places=4)
        self.assertAlmostEqual(t[-1]["F"], 103 * 1.3 ** (36 / 365), places=6)

    def test_ekranlar(self):
        """Yarım depoda hiçbir ekran beklenmeyen hata vermez."""
        for k, p in (("VIOP", {}), ("VIOP", {"s": "EQ:AAA"}), ("VIOP", {"s": "FX:USDTRY"}), ("OMON", {}), ("OMON", {"s": "EQ:AAA"}), ("OMON", {"s": "EQ:AAA", "bacak": "+1C100@20270129-1C110@20270129"}), ("VIOP", {"s": "FUT:F_AAA0127"}), ("DES", {"s": "OPT:O_AAAE0127C100.00"}), ("DES", {"s": "FUT:F_USDTRY0227"}), ("OMON", {"s": "FX:USDTRY"})):
            with self.subTest(ekran=k, p=p):
                e = fn.run(k, p).get("error")
                self.assertNotEqual((e or {}).get("kind"), "hata", e)
        self.assertNotIn("error", fn.run("OMON", {"s": "EQ:AAA"}))
        self.assertNotIn("error", fn.run("VIOP", {"s": "EQ:AAA"}))


class Arsiv(unittest.TestCase):
    """Tahvil bülteni: aynı günün yeniden okunması ve hesap ekranının tarih alanları."""

    def setUp(self):
        temizle("ttb", "files", "kv", "inst")

    def yaz(self, y, at):
        n = 181
        mdb.ex("INSERT OR REPLACE INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades) VALUES(20261224,'TRT230627T14','TRT230627T14_KESN_T0','OPSN','TRY',?,?,?,NULL,1e8,5)", n, bonds.tl_price(y, 30.0, n)[0], y)
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('ttb',20261224,'ok',1,?)", at)

    def test_yeniden_okunan_gun(self):
        self.yaz(38.0, 1)
        self.assertEqual(bonds.book()["TRT230627T14"]["rows"][-1][3], 38.0)
        self.yaz(41.0, 2)
        self.assertEqual(bonds.book()["TRT230627T14"]["rows"][-1][3], 41.0)

    def test_hesap_tarihleri(self):
        for p, m in (({"vade": "2031-04-16"}, None), ({"vade": "20310416", "valor": "28.12.2026"}, None), ({"vade": "abc"}, "“abc” tarih değil"), ({"vade": "2031-02-30"}, "tarih değil"), ({"vade": ""}, "Vade boş"),
                     ({"vade": "2031-04-16", "valor": ""}, "Valör boş"), ({"vade": "2020-01-01"}, "Vade valörden sonra olmalı")):
            with self.subTest(p=p):
                e = fn.run("YAS", p).get("error")
                self.assertEqual((e or {}).get("kind"), "kullanici" if m else None, e)
                if m:
                    self.assertIn(m, e["msg"])

    def test_noktali_ve_virgullu_sayi(self):
        """Fiyat ve kupon noktayla da virgülle de yazılır. 94.734 fiyatı 94 bin, 7.125 kuponu 7 bin değildir; nominalde 1.500 bin beş yüzdür."""
        def yas(**p):
            r = fn.run("YAS", dict(p, yon="f", esas="30/360", vade="2036-05-19", valor="2026-12-28"))
            self.assertNotIn("error", r)
            return {c["id"]: c["value"] for c in r["controls"] if c["type"] == "num"}, next(b for b in r["blocks"] if b["t"] == "tiles")["items"][1]["v"]
        for nokta, virgul, v in ((("1.5", "250.75"), ("1,5", "250,75"), (1.5, 250.75)), (("7.125", "94.734"), ("7,125", "94,734"), (7.125, 94.734)), (("7", "100.125"), ("7", "100,125"), (7.0, 100.125))):
            a, b = yas(kupon=nokta[0], fiyat=nokta[1]), yas(kupon=virgul[0], fiyat=virgul[1])
            self.assertEqual((a[0]["kupon"], a[0]["fiyat"]), v)
            self.assertEqual(a, b)
        self.assertEqual(yas(kupon="7", fiyat="98", nominal="1.500")[0]["nominal"], 1500)
        self.assertIn("arasında olmalı", fn.run("YAS", {"vade": "2036-05-19", "kupon": "1.234.567"})["error"]["msg"])

    def test_getirinin_ve_islemis_gunun_adi(self):
        """Kuponsuzda kupondan söz edilmez, işlemiş faiz kutusu çıkmaz; 30/360'ta yazan gün, tutarı veren gün sayısıdır."""
        def yas(**p):
            r = fn.run("YAS", dict(p, valor="2026-12-29"))
            self.assertNotIn("error", r)
            return {x["k"]: x for x in next(b for b in r["blocks"] if b["t"] == "tiles")["items"]}
        for esas, ad, px in (("TL", "basit", 100 / (1 + 0.35 * 731 / 365)), ("30/360", "yıllık bileşik", 100 / 1.35 ** (731 / 365))):
            k = yas(esas=esas, vade="2028-12-29", kupon="0", getiri="35")
            self.assertEqual((k["Getiri"]["s"], k["Ödenecek fiyat"]["s"]), (ad, "kuponsuz: işlemiş faiz yok"))
            self.assertIn("Kuponsuz", k["Getiri"]["n"])
            self.assertNotIn("Kuponla", k["Getiri"]["n"])
            self.assertNotIn("İşlemiş faiz", k)
            self.assertAlmostEqual(k["Temiz fiyat"]["v"], px, places=6)
        k = yas(esas="TL", vade="2027-05-14", kupon="30", getiri="38")
        self.assertEqual((k["Getiri"]["s"], k["Getiri"]["n"][:17]), ("son kupon döneminde basit", "Tek ödeme kaldı: "))
        k = yas(esas="TL", vade="2031-04-16", kupon="30", getiri="38")
        self.assertEqual((k["Getiri"]["s"], k["Getiri"]["n"]), ("yarı yıllık bileşik", "Kuponla aynı sıklıkta bileşik"))
        k = yas(esas="30/360", vade="2034-02-14", kupon="8", getiri="7,41")["İşlemiş faiz"]          # US900123AT75: 14 Ağustos → 29 Aralık
        self.assertAlmostEqual(k["v"], 8 * 135 / 360)
        self.assertEqual(k["s"], "135 gün, 30/360")
        self.assertIn("takvimde 137 gün", k["n"])
        k = yas(esas="ACT/ACT", vade="2034-02-14", kupon="8", getiri="7,41", sik="1")["İşlemiş faiz"]
        self.assertEqual(k["s"], "318 gün")                                                          # 14 Şubat → 29 Aralık


class Genel(unittest.TestCase):
    """İki günlük, eğri çizmeye yetecek kadar tahvil içeren bülten."""

    def setUp(self):
        self.addCleanup(temizle, "ttb", "files", "kv", "inst", "viop")
        temizle("ttb", "files", "kv", "inst", "viop")
        for d in (20261216, 20261225):
            for i, (m, c) in enumerate((("170327", 0), ("061027", 0), ("120128", 34), ("120728", 36), ("140329", 33), ("160430", 31), ("160431", 30), ("140732", 29), ("120833", 28), ("050734", 27))):
                n = (tr.to_date(20000000 + int(m[4:] + m[2:4] + m[:2])) - tr.to_date(d)).days
                mdb.ex("INSERT INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades) VALUES(?,?,'k','OPSN','TRY',?,?,?,NULL,1e8,5)", d, f"TRT{m}T1{i}", n, bonds.tl_price(38 - i / 3, c, n)[0], 38 - i / 3)
            mdb.ex("INSERT INTO files(src,d,status,rows,fetched) VALUES('ttb',?,'ok',1,1)", d)

    def test_vadeli_kur_uzlasma_gununden(self):
        """Başabaş kur tablosundaki bir yıllık vadeli kur FX ve ECFC'dekiyle aynıdır: uzlaşma gününden bir yıl sonrası, ekrana pazar günü bakılsa da."""
        mdb.many("INSERT INTO viop(d,code,typ,und,expiry,settle,vol,oi) VALUES(20261225,?,'F','D_USDTRY',?,?,10,10)",
                 [("F_USDTRY0127", 20270129, 52.98), ("F_USDTRY0227", 20270226, 54.151), ("F_USDTRY1127", 20271130, 67.22), ("F_USDTRY1227", 20271231, 68.788)])
        opt.reset()
        src = []
        with mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ)):
            t = tahvil._parity(SimpleNamespace(src=lambda *a: src.append(a[:2])), "USD", lambda t: 7.0 if t <= 10 else None, 51.6, "orta")
        self.assertEqual([r["t"] for r in t["rows"] if r["v"] is not None], ["1 yıl"])
        self.assertAlmostEqual(t["rows"][0]["v"], 67.22 + (68.788 - 67.22) * 25 / 31)
        self.assertAlmostEqual(t["rows"][0]["v"], makro.kur_vade(365))
        self.assertIn(("Borsa İstanbul VİOP", 20261225), src)

    def test_reel_getiri_gununu_yazar(self):
        """TÜFE'ye endeksli tahvil her gün işlem görmez: kutu, sayının hangi güne ait olduğunu söyler."""
        n = (G(2031, 1, 15) - G(2026, 12, 16)).days
        mdb.ex("INSERT INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades,ratio) VALUES(20261216,'TRT150131T20','k','OPSN','TRY',?,?,6.0,6.09,1e8,5,3.2)", n, bonds.tl_price(6.0, 3.0, n)[0])
        r = fn.run("BOND", {})
        self.assertNotIn("error", r)
        k = {x["k"]: x for x in r["blocks"][0]["items"]}["Reel getiri"]
        self.assertEqual((k["v"], k["s"]), ("%6,09", "Oca 31 TÜFE'li, 16 Ara"))
        self.assertIn("son işlemi 16 Ara 2026", k["n"])


class BosDepo(unittest.TestCase):
    def test_ekranlar(self):
        temizle("viop", "ttb", "inst", "bars", "kv", "funds", "files")
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}, {"kind": "FON", "code": "AFX", "name": "Örnek Portföy Hisse Senedi Fonu", "ccy": "TRY"}])
        for k in ("BOND", "EUB", "YAS", "VIOP", "OMON", "FON"):
            for p in ({}, {"a": "zzz"}) + (({"s": "EQ:AAA"},) if k in ("VIOP", "OMON") else ({"s": "FON:AFX"},) if k == "FON" else ()):
                with self.subTest(ekran=k, p=p):
                    r = fn.run(k, p)
                    self.assertNotEqual((r.get("error") or {}).get("kind"), "hata", r.get("error"))


class Fon(unittest.TestCase):
    def test_adim(self):
        f, r = fund.step(10, 1000, 11, 1100)
        self.assertAlmostEqual(f, 1100)
        self.assertAlmostEqual(r, 0.1)
        f, r = fund.step(100, 1000, 1.01, 100000)                         # 1'e 100 bölünme: para girişi değil
        self.assertAlmostEqual(f, 1000)
        self.assertIsNone(r)
        f, r = fund.step(10, 1000, 0.5, 1000)                             # fiyat çöktü, pay sayısı aynı: para çıkışı değil, kayıp
        self.assertEqual(f, 0)
        self.assertAlmostEqual(r, -0.95)

    def test_kume(self):
        for c, n, g in (("Serbest", "X Portföy Birinci Serbest (Döviz) Fon", "Serbest, döviz"), ("Serbest", "X Portföy Mavi Serbest (Döviz) Özel Fon", "Serbest, kişiye özel"), ("Serbest", "X Portföy Hisse Senedi Serbest Fon (Hisse Senedi Yoğun Fon)", "Serbest, hisse"),
                        ("Serbest", "X Portföy Para Piyasası Serbest (TL) Fon", "Serbest, TL"), ("Borçlanma Araçları", "X Portföy Eurobond (Döviz) Borçlanma Araçları Fonu", "Borçlanma Araçları, döviz"), ("Borçlanma Araçları", "X Portföy Kısa Vadeli Borçlanma Araçları (TL) Fonu", "Borçlanma Araçları, TL"),
                        ("Katılım", "X Portföy Altın Katılım Fonu", "Katılım, maden"), ("Para Piyasası", "X", "Para Piyasası"), ("", "X", "Türü bildirilmemiş")):
            self.assertEqual(fund.group(c, n), g)

    def test_tur_addan(self):
        for n, g in (("X Portföy Kısa Vadeli Katılım Serbest (TL) Fon", "Serbest"), ("X Portföy Para Piyasası Katılım Fonu", "Katılım"), ("X Portföy Para Piyasası (TL) Fonu", "Para Piyasası"), ("X Portföy Altın Fonu", "Kıymetli Madenler"), ("X Portföy Teknoloji Fonu", "")):
            self.assertEqual(fund.umbrella(n), g, n)

    def test_kurucu(self):
        for n, k in (("Ak Portföy Birinci Para Piyasası Fonu", "Ak Portföy"), ("Anadolu Hayat Emeklilik A.Ş. Hisse Senedi Emeklilik Yatırım Fonu", "Anadolu Hayat Emeklilik"), ("Örnek PYŞ Birinci Serbest Fon", "Örnek Portföy")):
            self.assertEqual(fund.manager(n), k)

    def test_ad(self):
        for a, b in (("QNB PORTFÖY KISA VADELİ BORÇLANMA ARAÇLARI (TL)FONU", "QNB Portföy Kısa Vadeli Borçlanma Araçları (TL) Fonu"), ("Ak Portföy Altın Ve Gümüş Fonu", "Ak Portföy Altın ve Gümüş Fonu"), ("İŞ PORTFÖY BIST 30 ENDEKSİ FONU", "İş Portföy BIST 30 Endeksi Fonu")):
            self.assertEqual(fund.nice(a), b)

    def test_telefonda_ad(self):
        """Telefonda kurucunun kalıp sözü yazılmaz; kurucunun kendisi ve fonun kısaltılmamış adı kalır."""
        for n, t in (("Ak Portföy Altın Fonu", "Ak Altın Fonu"), ("V Portföy Altın Fonu", "V Altın Fonu"), ("Örnek Fon", "Örnek Fon"), ("AXA Hayat ve Emeklilik A.Ş. Altın Emeklilik Yatırım Fonu", "AXA Altın"), ("Anadolu Hayat Emeklilik A.Ş. Altın Emeklilik Yatırım Fonu", "Anadolu Altın"),
                     ("Allianz Yaşam ve Emeklilik A.Ş. Altın Emeklilik Yatırım Fonu", "Allianz Yaşam Altın"), ("Garanti Emeklilik ve Hayat A.Ş. Para Piyasası Emeklilik Yatırım Fonu", "Garanti Para Piyasası")):
            self.assertEqual(fon._name({"name": n}, 36)["tel"], t)

    def test_donem_basi(self):
        """Yılbaşı, yılın ilk fiyatıdır: o fiyat önceki yılın son kapanışını taşır. Fon yıl içinde kurulduysa olağan yılbaşı kalır."""
        ds = [20251230, 20251231, 20260102, 20260105, 20260320]
        self.assertEqual(fund.starts(20260320, ds)["ytd"], 20260102)
        self.assertEqual(fund.starts(20260320, [20260310, 20260320])["ytd"], 20251231)

    def test_takvim_yillari(self):
        D = [20240102, 20240628, 20250102, 20250630, 20260102, 20260320]
        with mock.patch.object(fon, "inflation", lambda a, b: 25.0):
            t = fon._years(D, [1.0, 1.2, 1.5, 1.4, 3.0, 3.3], [])
        self.assertEqual([round(x["f"], 6) for x in t["rows"]], [10.0, 100.0, 50.0])
        self.assertEqual([round(x["r"], 6) for x in t["rows"]], [-12.0, 60.0, 20.0])
        self.assertIsNone(fon._years([20260310, 20260320], [1.0, 1.1], []))

    def test_deger_gunu(self):
        """T tarihli fiyat, T'den önceki işlem gününün kapanışını taşır."""
        d, v = [20261221, 20261222, 20261224], [1, 2, 3]
        self.assertEqual([fund.value_day(d, v, x) for x in (20261222, 20261223, 20261224, 20261225, 20261221, 20270201)], [1, 2, 2, 3, None, None])
        self.assertEqual(fund.value_dates([20261221, 20261222, 20260102]), [20261218, 20261221, 20251231])

    def test_endeksin_riski_fonun_bosluguna_bagli_degil(self):
        """Haftalarca fiyat bildirmeyen fonun sayfasında endeks o aranın toplamını bir günde düşmüş görünüyordu."""
        ds = [tr.ymd(x) for x in (dt.date(2026, 1, 5) + dt.timedelta(days=i) for i in range(300)) if x.weekday() < 5]
        D = ds[5:100] + ds[140:]
        t = fon._risk(D, [1 + i / 1000 for i in range(len(D))], [("BIST 100", ds, [100 * 0.998 ** i for i in range(len(ds))])])
        x = next(r["x"]["v"] for r in t["rows"] if r["n"] == "En kötü gün")
        self.assertAlmostEqual(x, -0.2, places=6)

    def test_ondalik(self):
        """Borsada işlem gören fonun fiyatı iki, TEFAS fiyatı altı basamaklıdır."""
        self.assertEqual([inst.decimals({"kind": "FON", "name": n}) for n in ("Örnek Portföy Altın Borsa Yatırım Fonu", "Örnek Portföy Altın Fonu")], [2, 6])

    def test_ozet(self):
        ds = [20261201 + i for i in range(20)]
        rows = []
        for k in "ABCDEF":                                                # altı sürekli fon: pay sayısı sabit, her gün %0,1 kazanç
            rows += [(k, d, 1.001 ** i, 1000.0, 10) for i, d in enumerate(ds)]
        rows += [("K", d, 1.0, 5000.0, 7) for d in ds[:6]]                # altıncı günden sonra yok: kapandı
        rows += [("Y", d, 2.0, 100.0 * (1 + i), 1) for i, d in enumerate(ds[12:])]   # sonradan kuruldu, her gün 200 TL girdi
        b = fund.summarize(sorted(rows), lambda k: "g")
        g = b["g"]["g"]
        self.assertEqual(b["days"], ds)
        self.assertAlmostEqual(g["size"][0], 6 * 1000 + 5000)
        self.assertAlmostEqual(g["flow"][6], 0)                           # kapanan fonun parası çıkış sayılmaz
        self.assertAlmostEqual(g["gone"][6], 5000)
        self.assertEqual(b["closed"], [("K", ds[5], 5000.0, 7)])
        self.assertAlmostEqual(g["flow"][12], 200)
        self.assertAlmostEqual(sum(g["flow"]), 8 * 200)
        self.assertEqual((g["n"][0], g["n"][8], g["n"][-1]), (7, 6, 7))
        self.assertAlmostEqual(g["idx"][5], 100 * 1.001 ** 5, places=9)
        self.assertNotIn("K", b["f"])
        self.assertTrue(b["f"]["Y"]["born"])
        self.assertAlmostEqual(b["f"]["Y"]["f5"], 5 * 200)
        # toplam büyüklük değişimi = giriş − kapananlar + kazanç
        gain = sum((1.001 ** 19 - 1) * 1000 for _ in range(6))
        self.assertAlmostEqual(g["size"][-1] - g["size"][0], sum(g["flow"]) - sum(g["gone"]) + gain, places=6)

    def test_duran_ve_coken(self):
        ds = [tr.ymd(dt.date(2026, 10, 1) + dt.timedelta(days=i)) for i in range(40)]
        rows = []
        for j, k in enumerate("ABCDE"):
            rows += [(k, d, 1.001 ** i, 1000.0 + i, 500) for i, d in enumerate(ds)]
        rows += [("H", d, 1.0, 1000.0 + min(i, 10), 500) for i, d in enumerate(ds)]           # on birinci günden sonra alım satım yok
        rows += [("Z", d, 1.0, 1000.0 + min(i, 10), 5) for i, d in enumerate(ds)]             # beş yatırımcılı: durmuş sayılmaz
        rows += [("X", d, 1.0 if i < 30 else 0.02, 1000.0, 500) for i, d in enumerate(ds)]    # bir günde %98 düştü
        b = fund.summarize(sorted(rows), lambda k: "g")
        f = b["f"]
        self.assertEqual([k for k in sorted(f) if f[k].get("halt")], ["H", "X"])
        self.assertEqual((f["H"]["halt"], f["X"]["halt"]), (ds[10], ds[0]))
        self.assertAlmostEqual(f["X"]["crash"], -98)
        self.assertEqual(f["X"]["cd"], ds[30])
        self.assertNotIn("crash", f["A"])
        self.assertAlmostEqual(b["g"]["g"]["idx"][-1], 100 * 1.001 ** 39, places=6)           # çöken fon küme çizgisini sürüklemez
        self.assertAlmostEqual(b["g"]["g"]["flow"][30], 5 * 1.001 ** 30, places=6)            # düşüş para çıkışı değildir
        self.assertNotIn("halt", fund.summarize(sorted(rows), lambda k: "g", listed=lambda k: k != "H")["f"]["H"])

    def test_stopaj(self):
        m = lambda n, typ="YAT", cat="Hisse Senedi", o=True: {"name": n, "typ": typ, "cat": cat, "open": o}
        self.assertEqual(fon.stopaj(m("X Hisse Senedi Fonu (Hisse Senedi Yoğun Fon)")), 0)
        self.assertEqual(fon.stopaj(m("X Serbest Fon (Hisse Senedi Yoğun Fon)", cat="Serbest", o=False)), fon.STOPAJ)
        self.assertEqual(fon.stopaj(m("X Para Piyasası Fonu", cat="Para Piyasası")), fon.STOPAJ)
        self.assertIsNone(fon.stopaj(m("X Emeklilik Yatırım Fonu", typ="EMK")))


def walk(bs):
    """Yan yana ve alt alta duranlar dahil bütün bloklar."""
    for b in bs:
        yield b
        yield from walk(b.get("blocks") or [])


class FonIndirme(unittest.TestCase):
    """İndirme işi: önce son günler, sonra geçmiş; kaynak sınır koyunca kaldığı yerden sürer."""

    def setUp(self):
        temizle("funds", "files", "kv", "inst", "bars")
        fund._tables()
        mdb.ex("DELETE FROM fund_d")
        mdb.ex("DELETE FROM fund_a")
        self.ask, self.stop, self.alloc, self.astop, self.drop = [], None, [], None, 0

    def daily(self, typ, a, b, code=None, names=None):
        if self.stop is not None and len(self.ask) >= self.stop:
            raise FetchError(errors.RATE, "", status=429)
        if self.drop:
            self.drop -= 1
            raise FetchError(errors.TRANSIENT, "bağlantı kapandı")
        self.ask.append((typ, a, b))
        if names is not None and typ == "YAT":
            names["Y500"] = "ÖRNEK PORTFÖY PARA PİYASASI (TL) FONU"        # ücret listesinde olmayan fon
        t, z, out = tr.to_date(a), tr.to_date(b), []
        while t <= z:
            if t.weekday() < 5:
                n = t.toordinal() - 739000
                out += [(f"{typ[0]}{i:03d}", tr.ymd(t), 1.001 ** n, 1000.0, 5 if typ != "BYF" else 0, round(1.001 ** n * 1.02 + i, 2) if typ == "BYF" else None) for i in range(3 if typ == "BYF" else 120)]
            t += dt.timedelta(days=1)
        return out

    def job(self):
        def al(typ, a, b, code=None):
            if self.astop is not None and len(self.alloc) >= self.astop:
                raise FetchError(errors.RATE, "", status=429)
            self.alloc.append((typ, a))
            return [(f"{typ[0]}{i:03d}", a, {"hs": 80.0, "tr": 20.0}) for i in range(3 if typ == "BYF" else 160)]
        fee = lambda typ: {f"{typ[0]}{i:03d}": [f"Örnek Portföy {i}. Hisse Senedi Fonu", typ, "Hisse Senedi", "X", 2.0, True] for i in range(400)}
        c = SimpleNamespace(sleep=lambda s: None, step=lambda i, n, t="": self.assertLess(i, n))
        with mock.patch.object(fund, "fetch_daily", self.daily), mock.patch.object(fund, "fetch_alloc", al), mock.patch.object(fund, "fetch_fees", fee), mock.patch.object(fund, "MONTHS", 3):
            return fund.daily_job(c)

    def test_kaldigi_yerden(self):
        self.stop = 5                                                     # üç son gün isteği ve iki geçmiş ay
        self.assertIn("sonraki çalışmaya kaldı", self.job())
        self.assertIsNotNone(fund.board())                                # son günler varken ekran hazır
        ilk, self.stop, self.ask = self.ask, None, []
        self.assertNotIn("kaldı", self.job())
        gecmis = lambda q: {x for x in q[3:]}
        self.assertFalse({x for x in gecmis(self.ask) & gecmis(ilk) if (cal.date() - tr.to_date(x[2])).days > 6})
        self.ask = []
        self.job()
        self.assertLessEqual(len(self.ask), 6)                            # yalnız son günler (ve yeni bitmiş ay)
        b = fund.board()
        x = b["f"]["Y000"]
        self.assertAlmostEqual(x["f21"], 0)
        self.assertGreater(x["m1"], 2)
        self.assertEqual(b["a"]["YAT"]["w"][0][-1], 80.0)
        self.assertEqual(len(b["g"]["YAT|Hisse Senedi"]["size"]), len(b["days"]))
        self.assertEqual(len({d // 100 for d in fund.alloc_days()}), len(fund.alloc_days()))
        self.assertEqual((fund.meta()["Y500"]["name"], fund.meta()["Y500"]["g"]), ("Örnek Portföy Para Piyasası (TL) Fonu", "Para Piyasası"))

    def test_kopan_baglanti(self):
        """Bir kez kopan istek yinelenir; ikinci kez de koparsa iş hata verir ki zamanlayıcı yeniden denesin."""
        self.drop = 1
        self.assertNotIn("kaldı", self.job())
        self.assertIsNotNone(fund.board())
        self.drop = 2
        self.assertRaises(FetchError, self.job)

    def test_eksik_dagilim_sonradan_tamamlanir(self):
        """Fiyatı inmiş ama dağılımı eksik kalmış ay, fiyat yeniden istenmeden tamamlanır."""
        self.astop = 3                                                    # yalnız son günün üç isteği geçer
        self.assertIn("kaldı", self.job())
        self.assertEqual(len(fund.alloc_days()), 1)
        n, self.astop = len(self.ask), None
        self.assertNotIn("kaldı", self.job())
        self.assertGreaterEqual({d // 100 for d in fund.alloc_days()}, set(fund._closed_months(cal.date())[:3]))
        self.assertLessEqual(len(self.ask) - n, 3 + 3 + 6)                # son günler, yeni bitmiş ay ve yarım kalan aylar

    def test_ucret_getiri(self):
        cheap = [(i / 10, 50.0 - i) for i in range(20)]                       # ücret arttıkça getiri düşüyor
        self.assertEqual(fund.fee_effect(cheap), (-1.0, True))
        self.assertIsNone(fund.fee_effect(cheap[:14]))                        # az fon
        self.assertIsNone(fund.fee_effect([(1.0, float(i)) for i in range(30)]))  # hepsi aynı ücret
        c, sure = fund.fee_effect([(i % 5, (i * 7) % 11) for i in range(30)])
        self.assertLess(abs(c), 0.36)
        self.assertFalse(sure)

    def test_borsa_kodu(self):
        """TEFAS'ın bildirdiği borsa fiyatı bir önceki iş gününün kapanışıdır; kapanışları aynı olan sembol bulunur."""
        self.job()
        inst.upsert([{"kind": "ETF", "code": "ORNEK", "name": "Örnek Byf", "ccy": "TRY"}, {"kind": "ETF", "code": "BASKA", "name": "Başka Byf", "ccy": "TRY"}])
        v = fund.exchange_track("B001")
        self.assertAlmostEqual(v[-1][2], (v[-1][1] / fund.track("B001")[-1][1] - 1) * 100)
        self.assertEqual(fund.board()["f"]["B001"]["etf"], "")                 # hisse bülteni daha inmedi
        bars.put("ETF:ORNEK", [(cal.prev_trading_day(d), None, None, None, c, 1, 1) for d, c, _ in v], "thb")
        bars.put("ETF:BASKA", [(d, None, None, None, c * 1.5, 1, 1) for d, c, _ in v], "thb")
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',2,1)", v[-1][0])
        surum.refresh()
        f = fund.board()["f"]                                                 # bülten gelince fon özeti baştan hesaplanmadan tamamlanır
        self.assertEqual(f["B001"]["etf"], "ORNEK")
        self.assertEqual(f["B000"]["etf"], "")
        self.assertAlmostEqual(f["B001"]["prem"], v[-1][2], places=2)
        self.assertNotIn("prem", f["Y001"])
        self.assertIsNone(fund.board()["g"]["BYF|Hisse Senedi"]["inv"][-1])
        r = fn.run("FON", {"a": "B001"})
        self.assertNotIn("error", r)
        self.assertEqual([x["k"] for x in r["blocks"][0]["items"]][:2], ["Borsa kapanışı", "Net değer"])

    def test_borsa_fonunun_getirisi(self):
        """Borsa yatırım fonunun getirisi her yerde borsa fiyatıyladır: TEFAS'ın uzun geçmişi de odur, karışırsa sayfa yenilenince getiri değişirdi."""
        self.job()
        b, t = fund.board(True), fund.exchange_track("B001")
        st = fund.starts(t[-1][0], [x[0] for x in t])
        p = {x[0]: x[1] for x in t}
        self.assertAlmostEqual(b["f"]["B001"]["m1"], (t[-1][1] / p[max(d for d in p if d <= st["m1"])] - 1) * 100, places=2)
        self.assertAlmostEqual(b["f"]["B001"]["px"], fund.track("B001")[-1][1], places=6)       # büyüklük net değerle ölçülür
        inst.upsert([{"kind": "FON", "code": "B001", "name": "Örnek Portföy 1. Hisse Senedi Fonu", "ccy": "TRY"}])

        def page():
            v = fn.run("FON", {"s": "FON:B001"})
            self.assertNotIn("error", v)
            t = next(x for x in walk(v["blocks"]) if x.get("title") == "Getiri")
            return [(q["n"]["v"] if isinstance(q["n"], dict) else q["n"], q.get("m1")) for q in t["rows"]][:3]
        a = page()
        self.assertEqual([x[0] for x in a], ["B001, borsa fiyatıyla", "Reel", "Net değerle"])
        self.assertNotAlmostEqual(a[0][1], a[2][1], places=3)
        bars.put("FON:B001", [(d, None, None, None, c, None, None) for d, c, _ in t[:-2]], "tefas")   # uzun geçmiş gelince sayılar değişmez
        self.assertEqual(page(), a)

    def test_listeden_dusen_fon(self):
        """Listeden düşen fonun sayfası depodaki günlerle, kaynağa gitmeden açılır."""
        self.job()
        q = mdb.tuples("SELECT d,px FROM fund_d WHERE code='Y001' ORDER BY d")[:-30]
        mdb.many("INSERT INTO fund_d(code,d,px,shares,inv) VALUES('Z001',?,?,1e9,7)", q)
        inst.upsert([{"kind": "FON", "code": "Z001", "name": "Örnek Portföy Kapanan Fon", "ccy": "TRY"}])
        b = fund.board(True)
        self.assertEqual([x[0] for x in b["closed"]], ["Z001"])
        r = fn.run("FON", {"s": "FON:Z001"})
        self.assertNotIn("error", r)
        t = {x["k"]: x["v"] for x in r["blocks"][0]["items"]}
        self.assertAlmostEqual(t["Büyüklük"], q[-1][1] * 1e9)
        self.assertEqual(t["Yatırımcı"], 7)
        self.assertNotIn("Net giriş, 1 ay", t)
        self.assertIn("yenilenmiyor", " ".join(r["warn"]))

    def test_borsadaki_koduyla_acilir(self):
        """“GLDTR FON”: fonun TEFAS'taki kodu başkadır. Listede olmayan için fiyatının durduğu ekran söylenir."""
        inst.upsert([{"kind": "ETF", "code": x, "name": x, "ccy": "TRY"} for x in ("GLDTR", "ALTINS1")])
        with mock.patch.object(fund, "board", lambda: {"f": {"FGA": {"etf": "GLDTR"}, "AFX": {}}}), mock.patch.object(fon, "one", lambda c, k: [fon.U.note(k)]):
            self.assertEqual(fn.run("FON", {"s": "GLDTR"})["blocks"][0]["text"], "FGA")
            self.assertIn("`ALTINS1 DES`", fn.run("FON", {"s": "ALTINS1"})["error"]["hint"])

    def test_ekran(self):
        self.job()
        inst.upsert([{"kind": "FON", "code": "Y001", "name": "Örnek Portföy 1. Hisse Senedi Fonu", "ccy": "TRY"}])
        for p in ({}, {"tur": "EMK"}, {"tur": "BYF"}, {"tur": "BYF", "sutun": "para"}, {"sutun": "para"}, {"kume": "hisse-senedi"}, {"enaz": "10000"}, {"risk": "5-7"}, {"a": "örnek"}, {"a": "Y002"}, {"s": "FON:Y001"}):
            with self.subTest(p=p):
                r = fn.run("FON", p)
                self.assertNotIn("error", r, r.get("error"))
                if p.get("a") == "örnek" or p.get("kume"):                # aranan liste genel görünümün altında kalmaz
                    self.assertEqual(r["blocks"][0].get("title"), "Fonlar")


if __name__ == "__main__":
    unittest.main()

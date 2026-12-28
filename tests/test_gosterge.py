"""Ekranların ortak hesap katmanı: dönem getirisi, 52 hafta aralığı, göstergeler ve bunların seans içindeki hali. Aynı büyüklüğü iki ekranda ayrı gösteren hatalardan kalanlar."""
from __future__ import annotations

import datetime as dt
import random
import unittest
from types import SimpleNamespace as Ad
from unittest import mock

from bt.core import cal, tr
from bt.core.db import mdb
from bt.fn.hisse import _riskler
from bt.model import ca, inst, market, quotes, stats, yurtdisi
from tests.sahte import Dunya, gunler, hisse, seri


def yuru(n, tohum=1, s=0.02, x=100.0):
    r, out = random.Random(tohum), [x]
    while len(out) < n:
        out.append(out[-1] * (1 + r.gauss(0.0005, s)))
    return out


def panel(days, **seriler):
    """seriler: kod=(bölünme düzeltilmiş, temettü dahil)"""
    C, T = {k: v[0] for k, v in seriler.items()}, {k: v[1] for k, v in seriler.items()}
    return Ad(days=days, C=C, T=T, H=C, L=C, V={k: [1e6 if x else None for x in v] for k, v in C.items()})


class Donem(unittest.TestCase):
    def test_kendi_son_gununden_geriye(self):
        """İki gündür işlem görmeyen hissenin haftası bugünden değil son fiyatının gününden sayılır; ekranların hepsi böyle."""
        d = [20261210, 20261215, 20261217, 20261222]
        self.assertAlmostEqual(market.returns(d, [100, 110, 120, 132])["w1"], 20.0)                      # 22 Aralık − 7 gün = 15 Aralık
        self.assertAlmostEqual(market.returns(d, [100, 110, 120, 132], end=20261224)["w1"], 10.0)          # kıyas serisi, asıl serinin son gününe göre
        self.assertNotIn("y1", market.returns(d, [100, 110, 120, 132]))
        self.assertAlmostEqual(market.returns(d, [40.0, 41.5, 42.0, 42.5], diff=True)["w1"], 1.0)

    def test_seyrek_islem_gorende_yil(self):
        """Haftada bir işlem görende son 250 satır beş yıl eder; en çok 400 takvim günü."""
        sik = gunler(20261224, 300)
        self.assertEqual(market.year(sik), 50)
        hafta = [tr.ymd(tr.to_date(20261224) - dt.timedelta(days=7 * k)) for k in range(200)][::-1]
        self.assertEqual(len(hafta) - market.year(hafta), 58)

    def test_52_hafta_gun_ici_uclardan(self):
        d = gunler(20261224, 260)
        c = [100.0] * 260
        h, l = [101.0] * 260, [99.0] * 260
        h[5], l[255], h[250], l[251], c[251] = 500.0, 80.0, None, None, 70.0                              # ilk gün bir yıldan eski; ucu bilinmeyen günde kapanış
        self.assertEqual(market.band(d, c, h, l), (101.0, 70.0))
        self.assertEqual(market.band(d, c), (100.0, 70.0))
        self.assertIsNone(market.band([], []))


class SeansIci(unittest.TestCase):
    """Listelerin seans içi sayıları (advance), aynı fiyat kapanış olsaydı çıkacak sayılardır; tek hissenin ekranı da geçmişe son fiyatı ekleyip böyle hesaplar."""

    def test_kapanis_olsaydi(self):
        g = gunler(20261224, 1400)
        for tohum in range(4):
            c = yuru(1400, tohum)
            t = [x * (0.9 if i < 1000 else 0.96 if i < 1399 else 1.0) for i, x in enumerate(c)]           # iki temettü; ikincisinin hak kullanımı bugün
            dun, bugun = panel(g[:-1], A=(c[:-1], t[:-1])), panel(g, A=(c, t))
            x, y = market.technicals("A", dun, nxt=g[-1]), market.technicals("A", bugun)
            market.advance(x, x.pop("nx"), c[-1] / c[-2], t[-1] / t[-2])
            for k in market.RETS:
                self.assertAlmostEqual(x[k], y[k], places=3, msg=k)
            for n in market.SMAS:
                self.assertAlmostEqual(x[f"sma{n}"], y[f"sma{n}"], places=3)
            self.assertAlmostEqual(x["rsi"], y["rsi"], places=2)

    def test_hazirlik_yoksa(self):
        """Kapanışı eksik hissede dönemlerin başı bilinmez: değişim, eldeki getirinin üstüne eklenir."""
        x = {"w1": 10.0, "sma20": 5.0, "rsi": 60.0}
        market.advance(x, None, 1.1, 1.1)
        self.assertAlmostEqual(x["w1"], 21.0)
        self.assertAlmostEqual(x["sma20"], 15.5)
        self.assertEqual((x["rsi"], x.get("y1")), (60.0, None))


class KendiGunleri(unittest.TestCase):
    G = gunler(20261224, 300)

    def test_islem_gormedigi_gun_yok_sayilir(self):
        c, b = yuru(300), yuru(300, 7, 0.01)
        bos = {40, 41, 150, 151, 152, 280}
        delik = [None if i in bos else x for i, x in enumerate(c)]
        kalan = [i for i in range(300) if i not in bos]
        x = market.technicals("A", panel(self.G, A=(delik, delik)), b)
        y = market.technicals("A", panel([self.G[i] for i in kalan], A=([c[i] for i in kalan],) * 2), [b[i] for i in kalan])
        for k in ("w1", "m1", "m3", "m6", "y1", "sma20", "sma200", "rsi", "vol60", "vol250", "hi52", "lo52", "beta", "corr", "streak"):
            self.assertAlmostEqual(x[k], y[k], msg=k)
        dolu = [c[i] for i in kalan]
        self.assertAlmostEqual(x["vol250"], stats.vol(dolu[-251:]))
        self.assertAlmostEqual(x["vol60"], stats.vol(dolu[-61:]))

    def test_gunlerdir_islem_gormeyende_yalniz_fiyat(self):
        c = yuru(300)
        for son, dolu in ((294, True), (285, False)):                                                       # 24 Aralık'tan 8 ve 21 gün önce
            v = [x if i < son else None for i, x in enumerate(c)]
            x = market.technicals("A", panel(self.G, A=(v, v)))
            self.assertEqual((x["c"], "w1" in x, "rsi" in x), (c[son - 1], dolu, dolu))

    def test_comp_riski_listedeki_gibi(self):
        """COMP'ta yan yana duran başka borsanın tatilleri hissenin oynaklığını, betasını ve düşüşünü değiştirmez: sayılar tarayıcıdakiler."""
        c, b = yuru(300), yuru(300, 7, 0.01)
        seri_ = {"d": self.G, "c": c}
        r = _riskler(seri_, seri_, {"d": self.G, "c": b}, self.G[-200], self.G[-1], False, True, 0.0)
        x = market.technicals("A", panel(self.G, A=(c, c)), b)
        for a, k in (("vol", "vol250"), ("beta", "beta"), ("corr", "corr")):
            self.assertAlmostEqual(r[a], x[k], msg=a)
        self.assertAlmostEqual(r["dd"], stats.max_dd(range(251), c[-251:])["dd"])

    def test_comp_riski_secilen_birimden_etkilenmez(self):
        """Getiri dolarla istenince de oynaklık ve beta hissenin kendi parasıyladır."""
        c, b = yuru(300), yuru(300, 7, 0.01)
        kendi, dolar = {"d": self.G, "c": c}, {"d": self.G, "c": [x / y for x, y in zip(c, yuru(300, 9, 0.01))]}
        k = {"d": self.G, "c": b}
        x, y = (_riskler(q, kendi, k, self.G[-200], self.G[-1], False, False, 0.0) for q in (kendi, dolar))
        self.assertEqual([x[a] for a in ("vol", "beta", "corr", "dd")], [y[a] for a in ("vol", "beta", "corr", "dd")])
        self.assertNotAlmostEqual(x["sharpe"], y["sharpe"])


class Hedef(unittest.TestCase):
    def test_tek_hedef(self):
        """Hedef listelerde ve şirket ekranlarında aynıdır; kart yalnız daha yeniyse ya da hisse listede yoksa kullanılır."""
        kart = lambda d, t: {"target": t, "rec": {"d": d, "w1": {"rec": "Tut"}}}
        with mock.patch.object(market, "_targets", return_value={"AAA": {"tp": 50.0, "tp_d": 20261110, "rec": "Al"}}):
            self.assertEqual(market.target("AAA", kart(20261101, 45.0)), (50.0, 20261110, "Al"))
            self.assertEqual(market.target("AAA", kart(20261110, 50.4)), (50.0, 20261110, "Al"))
            self.assertEqual(market.target("AAA", kart(20261201, 60.0)), (60.0, 20261201, "Tut"))
            self.assertEqual(market.target("AAA", {}), (50.0, 20261110, "Al"))
            self.assertEqual(market.target("BBB", kart(None, 12.0)), (12.0, None, "Tut"))
            self.assertEqual(market.target("BBB", {}), (None, None, None))

    def test_bolunmeden_onceki_hedef(self):
        """Hedeften sonra pay ikiye bölündüyse hedef eski paya göredir: uzaklık yazılmaz. Temettü bölünme değildir."""
        for t in ("bars", "ca"):
            mdb.ex(f"DELETE FROM {t}")
        inst.upsert([{"kind": "EQ", "code": "BOL", "name": "Bölünen", "ccy": "TRY"}])
        i, g = inst.iid("EQ:BOL"), gunler(20261224, 6)
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(i, d, c) for d, c in zip(g, (20, 20, 20, 10, 10, 9.5))])
        mdb.ex("INSERT INTO ca(code,d,typ,bonus) VALUES('BOL',?,'BEDELSIZ',1.0)", g[3])
        mdb.ex("INSERT INTO ca(code,d,typ,cash) VALUES('BOL',?,'TEMETTU',0.5)", g[5])
        ca.clear()
        self.addCleanup(ca.clear)
        self.addCleanup(mdb.ex, "DELETE FROM ca")
        self.addCleanup(mdb.ex, "DELETE FROM bars")
        with mock.patch.object(cal, "today", return_value=20261224):
            self.assertEqual((ca.split("BOL", g[1]), ca.split("BOL", g[3]), ca.split("BOL", g[4])), (g[3], 0, 0))
        sn = {k: {"c": 10.0, "tp": 15.0, "tp_d": 20261215} for k in ("BOL", "DUZ")}
        q = {k: {"px": 10.0, "d": 20261224, "pct": 0.0} for k in sn}
        with mock.patch.object(mdb, "val", return_value=20261224), mock.patch.dict(market._snap, {20261224: sn}, clear=True), mock.patch.object(quotes, "market", return_value=q), \
                mock.patch.object(ca, "split", lambda c, d: g[3] if c == "BOL" else 0), mock.patch.object(market, "_reprice"):
            v = market.snap(True)[1]
        self.assertEqual((v["BOL"].get("tp_up"), round(v["DUZ"]["tp_up"], 6)), (None, 50.0))


class SonNokta(unittest.TestCase):
    def test_eski_kotasyon_da_son_noktadir(self):
        """Başlıktaki fiyat serinin son gününden yeniyse her ekranda serinin sonudur; kaynağın bir süredir yenilenmemiş olması sayıyı değiştirmez, yalnız etiketi."""
        q = {"px": 10.0, "d": 20261224, "status": "stale"}
        self.assertTrue(quotes.newer(q, 20261223))
        self.assertFalse(quotes.newer(q, 20261224))
        self.assertFalse(quotes.newer(dict(q, px=None), 20261223))
        self.assertFalse(quotes.newer(dict(q, d=None), 20261223))


class EksikGun(Dunya):
    """Toplu kaynağın atladığı günler hissenin kendi geçmişinden tamamlanır; oynaklık tarayıcıda ve DES'te aynı çıkar."""

    def kur(self, kat=1.0):
        r, g = hisse("TH", "AAA.BK"), gunler(20261224, 120)
        c = {d: round(x, 2) for d, x in zip(g, yuru(120))}
        seri(r, {d: x for i, (d, x) in enumerate(c.items()) if i % 10 or i > 100})
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,2)", [(r["id"], d, x * kat) for d, x in c.items()])
        return r, c

    def oku_(self, r):
        d, c = yurtdisi._unpack(*mdb.tuples("SELECT d,c FROM wser WHERE inst=?", r["id"])[0])
        return {yurtdisi._day(k): x for k, x in zip(d, c)}

    def test_tamamlanir(self):
        r, c = self.kur()
        self.assertEqual(yurtdisi._gaps("TH"), [r["id"]])
        by = self.oku_(r)
        self.assertEqual(list(by), list(c)[1:])                              # serinin ilk gününden öncesi eklenmez
        for d, x in by.items():
            self.yakin(x, c[d])
        self.assertEqual(yurtdisi._gaps("TH"), [])                                                           # ikinci kez dokunulmaz

    def test_tutmayan_gecmis_karismaz(self):
        """Bölünmeden sonra birinin serisi yeni, ötekininki eski paya göredir: karıştırılmaz."""
        r, c = self.kur(0.5)
        n = len(self.oku_(r))
        self.assertEqual((yurtdisi._gaps("TH"), len(self.oku_(r))), ([], n))

    def test_odenen_temettuden_verim(self):
        """Kore'de kaynak verimi vermez; son bir yılda ödenenlerin toplamı kullanılır, daha eskisi değil."""
        r = hisse("KR", "005930.KS")
        mdb.many("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,'T',?)", [(r["id"], d, v) for d, v in ((20251015, 900.0), (20260326, 400.0), (20260626, 400.0), (20260928, 450.0))])
        self.assertAlmostEqual(yurtdisi._paid("KR")["005930.KS"], 1250.0)


if __name__ == "__main__":
    unittest.main()

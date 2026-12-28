"""Hisse ekranlarının hesapları: fiyat sınırı ve seriler, likidite, mevsimsellik, açığa satış, yabancı payı, faiz birikimi. Beklenen sayılar elle bulunmuştur."""
import datetime as dt
import math
import random
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import db, paths
from bt.core.db import mdb
from bt.model import ca, hisse as H, inst

db.init()
fn.load_all()


def gunler(n, bas=dt.date(2026, 1, 5)):
    """Ardışık n iş günü."""
    out, d = [], bas
    while len(out) < n:
        if d.weekday() < 5:
            out.append(int(d.strftime("%Y%m%d")))
        d += dt.timedelta(days=1)
    return out


def tahta(c, o=None, h=None, l=None, val=None, base=None):
    """Tek hissenin günlük kaydı; sınır durumu önceki kapanıştan hesaplanır."""
    n = len(c)
    o, h, l = o or [c[0]] + list(c[:-1]), h or list(c), l or list(c)
    s, t = [None], [0]
    for i in range(1, n):
        a, b = H.state(h[i], l[i], c[i], (base or {}).get(i, c[i - 1]))
        s.append(a)
        t.append(b)
    return {"d": gunler(n), "o": o, "h": h, "l": l, "c": list(c), "val": val or [100.0] * n, "adj": [1.0] * n, "s": s, "t": t, "run": H.runs(s), "odd": [], "first": 0}


class FiyatSiniri(unittest.TestCase):
    def test_adim_ve_sinir(self):
        self.assertEqual([H.tick(p) for p in (0.77, 19.99, 20, 49.98, 50, 100, 250, 500, 1000, 2500)], [0.01, 0.01, 0.02, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5])
        for baz, taban, tavan in ((340.25, 306.25, 374.25), (0.77, 0.70, 0.84), (21.22, 19.10, 23.34), (2.45, 2.21, 2.69), (690.0, 621.0, 759.0), (212.9, 191.7, 234.1), (54.25, 48.84, 59.65), (0.30, 0.27, 0.33)):
            self.assertEqual(H.limits(baz), (taban, tavan), baz)            # kaynağın yayımladığı sınırlarla aynı

    def test_ust_uste(self):
        q = H.ladder(10, 3)
        self.assertEqual([(i, u, d) for i, u, _, d, _ in q], [(1, 11.0, 9.0), (2, 12.1, 8.1), (3, 13.31, 7.29)])
        self.assertAlmostEqual(q[2][2], 33.1)

    def test_durum(self):
        self.assertEqual(H.state(11, 10, 11, 10), (1, 0))
        self.assertEqual(H.state(11, 10, 10.8, 10), (0, 1))                  # tavana değdi, tutamadı
        self.assertEqual(H.state(10, 9, 9, 10), (-1, 0))
        self.assertEqual(H.state(10, 9, 9.4, 10), (0, -1))
        self.assertEqual(H.state(10.3, 9.8, 10.1, 10), (0, 0))
        self.assertEqual(H.state(12, 10, 12, 10), (None, 0))                 # sınırın dışında: belirsiz
        self.assertEqual(H.state(11, 10, 11, None), (None, 0))               # baz fiyat yok
        self.assertEqual(H.state(0.16, 0.15, 0.16, 0.15), (1, 0))            # bir adım %6,7; yine de tavan
        self.assertEqual(H.state(10.99, 10, 10.99, 10), (0, 0))
        self.assertEqual(H.state(10.99, 10, 10.99, 10, 1), (1, 0))           # baz yuvarlanmışsa bir adım tanınır

    def test_seri(self):
        self.assertEqual(H.runs([1, 1, 0, -1, -1, 1, None, 1]), [1, 2, 0, -1, -2, 1, 0, 1])
        b = tahta([10, 11, 12.1, 12, 10.8, 9.72, 10])
        q = H.streaks(b)
        self.assertEqual([(x["a"], x["b"], x["n"]) for x in q], [(1, 2, 2), (4, 5, -2)])
        self.assertAlmostEqual(q[0]["ret"], 21.0)
        self.assertAlmostEqual(q[1]["ret"], (9.72 / 12 - 1) * 100)
        self.assertFalse(q[1]["open"])
        self.assertTrue(H.streaks(tahta([10, 11]))[0]["open"])

    def test_sonrasi(self):
        b = tahta([10, 11, 12.1, 12, 12, 12.6, 12.6])
        self.assertAlmostEqual(H.after(b, 1, 1), 10)
        self.assertAlmostEqual(H.after(b, 2, 3), (12.6 / 12.1 - 1) * 100)
        self.assertIsNone(H.after(b, 5, 5))
        b["s"][4] = None                                                      # arada güvenilmez gün
        self.assertIsNone(H.after(b, 2, 3))

    def test_istatistik(self):
        a = tahta([10, 11, 12.1, 12, 12, 12.6, 12.6], o=[10, 10, 11.5, 12, 12, 12, 12.6])
        z = tahta([10, 9, 9.45, 9.45])
        S = H.limit_study({"A": a, "Z": z})
        self.assertEqual({k: v["n"] for k, v in S["g"].items() if k[1] in "12345"}, {"T1": 1, "T2": 1, "A1": 1})
        self.assertEqual((S["g"]["T1"]["again"], S["g"]["T2"]["again"]), (100.0, 0.0))
        self.assertAlmostEqual(S["g"]["T1"]["r1"], 10)
        self.assertAlmostEqual(S["g"]["T1"]["gap"], (11.5 / 11 - 1) * 100)
        self.assertAlmostEqual(S["g"]["T1"]["o5"], (12.6 / 11.5 - 1) * 100)      # ertesi açılıştan beşinci güne
        self.assertAlmostEqual(S["g"]["A1"]["r1"], 5)
        self.assertEqual(S["g"]["TK"]["n"], 2)                                 # tek fiyattan işlem gören tavanlar
        self.assertEqual(S["days"], [[a["d"][1], 1, 1], [a["d"][2], 1, 0]])
        self.assertEqual(S["base"]["r1"]["n"], 5 + 2)                          # ilk gün (baz yok) sayılmaz
        q = H.limit_study({"A": tahta([10.0] * 21 + [11, 11.5], val=[100.0] * 21 + [20, 100])})
        self.assertEqual({k for k in q["g"] if "V" in k}, {"TV0"})             # hacim önceki 20 günün 0,2 katı


class Depodan(unittest.TestCase):
    """Bültenden tahta kurma: ilk gün, uyuşmayan satır, sınır dışı gün."""

    def setUp(self):
        self.assertTrue(paths.DATA.name.startswith("bt-test-"), "Testler geçici klasörde çalışmalı: python3 -m unittest tests.test_hisse")   # aşağıda tablo siliniyor
        for t in ("inst", "bars", "bist", "ca", "files"):
            mdb.ex(f"DELETE FROM {t}")
        ca.clear()
        inst.clear()

    def test_tahta(self):
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}])
        i, g = inst.iid("EQ:AAA"), gunler(6)
        c, prev = [10, 11, 12.1, 12, 15, 15], [None, 10, 11, 11.5, 12, 15]       # 4. gün bültenin önceki kapanışı eldekiyle uyuşmuyor, 5. gün +%25
        mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,1,100,1)", [(i, d, x, x, x, x) for d, x in zip(g, c)])
        mdb.many("INSERT INTO bist(inst,d,prev) VALUES(?,?,?)", [(i, d, p) for d, p in zip(g, prev)])
        b = H.board(0)["AAA"]
        self.assertEqual(b["s"], [None, 1, 1, None, None, 0])
        self.assertEqual(b["run"], [0, 1, 2, 0, 0, 0])
        self.assertEqual(b["odd"], [g[4]])

    def test_bir_yillik_oynaklik_her_ekranda_ayni(self):
        """DES ve HVT aynı tanımı kullanır; geçmişi bir yıldan kısa hissede "1 yıl" yazmaz."""
        from bt.fn import _ortak
        from bt.model import reg
        r, g = random.Random(5), gunler(300, dt.date(2025, 11, 3))
        inst.upsert([{"kind": "EQ", "code": k, "name": k, "ccy": "TRY"} for k in ("AAA", "BBB")])
        px = [100.0]
        for _ in range(299):
            px.append(px[-1] * math.exp(r.gauss(0, 0.02)))
        for k, n in (("AAA", 300), ("BBB", 80)):
            mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,1,100,1)", [(inst.iid("EQ:" + k), d, x, x * 1.01, x * 0.99, x) for d, x in list(zip(g, px))[-n:]])
        with mock.patch.object(_ortak.cal, "date", return_value=dt.date(2026, 12, 26)):
            a, b = (dict((x[0], x[1]) for x in _ortak.stats_kv("EQ:" + k) if x) for k in ("AAA", "BBB"))
        self.assertAlmostEqual(a["Oynaklık, 1 yıl"], reg.vol_close(px, 250)[-1], 6)
        self.assertAlmostEqual(a["Oynaklık, 60 gün"], reg.vol_close(px, 60)[-1], 6)
        self.assertEqual([k for k in b if "1 yıl" in k or "52" in k], [])
        self.assertAlmostEqual(b["Oynaklık, 79 gün"], reg.vol_close(px[-80:], 79)[-1], 6)
        self.assertIn("80 günün en yükseği", b)

    def test_donem_son_fiyatin_gununden_sayilir(self):
        """Hafta sonu bakınca "6 ay", cumadan geriye sayılır; ay başı kayması iki ekranın aynı dönem için farklı getiri yazmasına yol açıyordu."""
        from bt.fn import hisse as E
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}])
        i = inst.iid("EQ:AAA")
        mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,9,9,9,9,1,100,1)", [(i, 20261224), (i, 20261225)])
        inst.clear()
        c = SimpleNamespace(p={}, sym="EQ:AAA", r=inst.get("EQ:AAA"), code="AAA", opt=lambda k, l, o, d: "6A", warn=self.fail)
        with mock.patch.object(E.cal, "date", return_value=dt.date(2026, 12, 27)):
            self.assertEqual(E._window(c)[1], 20260626)                       # getiri 25 Haziran kapanışından
        uyari = []
        c.warn = uyari.append
        with mock.patch.object(E.cal, "date", return_value=dt.date(2027, 3, 1)):
            self.assertEqual(E._window(c)[1], 20260626)
        self.assertIn("beri işlem görmüyor", uyari[0])

    def test_tavan_kiyasi_butun_borsada(self):
        """Geçmişteki tavan sayıları bütün borsanındır: bir endeks seçiliyken sayı onlarla kıyaslanmaz."""
        from bt.fn import hisse as E
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}])
        c = [10.0]
        for i in range(60):
            c.append(H.limits(c[-1])[1] if i % 3 == 2 else c[-1])
        B = {"AAA": tahta(c)}
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE '%hisse.tavan%'")
        with mock.patch.object(H, "recent", lambda: B), mock.patch.object(H, "board", lambda *a: B), mock.patch.object(E.market, "snap", lambda *a: (B["AAA"]["d"][-1], {"AAA": {}})), \
                mock.patch.object(E.quotes, "market", dict), mock.patch.object(E.bars, "hist", lambda *a, **k: None):
            for u, n in (("", 1), ("XU100", 0)):
                x = fn.run("TAVAN", {"u": u})
                self.assertIsNone(x.get("error"), x.get("error"))
                q = {y["k"]: y for y in x["blocks"][0]["items"]}
                self.assertEqual(q["Tavan"]["v"], n)
                self.assertEqual([bool(q[k]["s"]) for k in ("Tavan", "Dünkü tavanlardan süren")], [not u, not u], u)

    def test_bos_depo(self):
        """Veri yokken ekranlar beklenmeyen hata vermez, anlaşılır iletiyle durur."""
        inst.upsert([{"kind": "EQ", "code": "AAA", "name": "A", "ccy": "TRY"}])
        for k in ("HP", "COMP", "SEAG", "YAB", "ACS", "LIKI", "TAVAN"):
            for p in ({}, {"s": "EQ:AAA"}):
                with self.subTest(ekran=k, sembol=p.get("s")):
                    self.assertIn((fn.run(k, p).get("error") or {}).get("kind"), ("bos", "kullanici"))


class Likidite(unittest.TestCase):
    def test_olculer(self):
        c = [100, 101] * 8
        v = [2e6] * 16
        m = (1 / 100 * 1e4 / 2 * 8 + abs(100 / 101 - 1) * 1e4 / 2 * 7) / 15
        self.assertAlmostEqual(H.amihud(c, v), m)
        self.assertIsNone(H.amihud(c[:8], v[:8]))                               # 10 günden az
        self.assertIsNone(H.illiq([100, None, 101], [1e6] * 3)[2])
        self.assertAlmostEqual(H.exit_days(10e6, 5e6, 20), 10)
        self.assertIsNone(H.exit_days(10e6, 0, 20))
        self.assertAlmostEqual(H.impact(25, 100, 2 * math.sqrt(H.stats.DAYS)), 1.0)   # günlük %2 oynaklık, hacmin dörtte biri
        self.assertEqual([None if x is None else round(x, 6) for x in H.rolling_mean([1, 2, 3, 4], 2)], [None, 1.5, 2.5, 3.5])

    def test_hafta(self):
        d = gunler(50)
        pay, n = H.week_share(d, [10.0, 20, 30, 20, 20] * 10)
        self.assertEqual((n, [round(x, 6) for x in pay]), (10, [10, 20, 30, 20, 20]))
        self.assertEqual(H.week_share(d[:20], [1.0] * 20), ([], 4))              # az hafta: sonuç yok


class Mevsim(unittest.TestCase):
    D = [20241231, 20250115, 20250131, 20250228, 20250430, 20251231, 20260105]
    C = [100, 105, 110, 99, 120, 150, 153]

    def test_ay_ve_yil(self):
        m = H.month_returns(self.D, self.C)
        self.assertIsNone(m[202412])
        self.assertAlmostEqual(m[202501], 10)
        self.assertAlmostEqual(m[202502], -10)
        self.assertIsNone(m[202504])                                            # mart yok: iki aylık değişim ay getirisi sayılmaz
        self.assertIsNone(H.month_returns(self.D, self.C, [20250210])[202502])
        y = H.year_returns(self.D, self.C)
        self.assertAlmostEqual(y[2025], 50)
        self.assertAlmostEqual(y[2026], 2)

    def test_yol(self):
        k, ort, orta = H.year_path(self.D, self.C, [2025, 2026])
        self.assertEqual((len(k), k[0], k[-1]), (365, 101, 1231))
        self.assertAlmostEqual(ort[k.index(131)], (10 + 2) / 2)
        self.assertAlmostEqual(orta[-1], (50 + 2) / 2)
        self.assertEqual(H.year_path(self.D, self.C, [2024]), ([], [], []))      # önceki yıl sonu yok

    def test_t(self):
        t, df = H.welch([1, 2, 3, 4, 5], [2, 4, 6, 8, 10])
        self.assertAlmostEqual(t, -3 / math.sqrt(2.5 / 5 + 10 / 5))
        self.assertAlmostEqual(df, 2.5 ** 2 / (0.5 ** 2 / 4 + 2 ** 2 / 4))
        self.assertEqual(H.welch([1, 2], [1, 2, 3])[0], None)
        for df, tests, z in ((1e9, 1, 1.960), (10, 1, 2.228), (30, 1, 2.042), (1e9, 12, 2.865), (29, 12, 3.121)):
            self.assertAlmostEqual(H.tcrit(df, tests), z, delta=0.012, msg=(df, tests))

    def test_anlam(self):
        r = random.Random(7)
        a, b = [r.gauss(0, 1) for _ in range(400)], [r.gauss(0, 1) for _ in range(4000)]
        self.assertEqual(H.group_stats(a, b, 12)["sig"], 0)
        g = H.group_stats([x + 0.5 for x in a], b, 12)
        self.assertEqual((g["sig"], g["n"]), (2, 400))
        self.assertEqual(H.group_stats([], b), {"n": 0})

    def test_gunler(self):
        d = gunler(30, dt.date(2026, 1, 1))
        r, g = H.day_groups(d, [100 * 1.01 ** i for i in range(30)])
        self.assertEqual(len(r), 29)
        self.assertEqual(sum(len(g[k]) for k in ("g0", "g1", "g2", "g3", "g4")), 29)
        self.assertEqual(len(g["donum"]) + len(g["orta"]), 29)
        self.assertEqual(len(g["donum"]), 2 + 1 + 3)                            # 2 ve 5 ocak, 30 ocak, 2–4 şubat
        self.assertTrue(all(abs(x - 1) < 1e-9 for _, x in r))


class Birikim(unittest.TestCase):
    def test_gecelik(self):
        v = H.accrue([20260105, 20260106, 20260109, 20260112], [36.5, 36.5, 73.0, 0])
        self.assertEqual(v[0], 100)
        self.assertAlmostEqual(v[1], 100.1)
        self.assertAlmostEqual(v[2], 100.1 * 1.003)
        self.assertAlmostEqual(v[3], 100.1 * 1.003 * 1.006)


class AcigaSatis(unittest.TestCase):
    def test_havuz(self):
        """Yüzdelik havuzu: bugün katılmaz, boş günler atlanır, çok eski günler sayılmaz."""
        d = [20200102, 20260105, 20260106, 20260107, 20260108]
        self.assertEqual(H.short_pool(d, [50.0, 1.0, None, 3.0, 9.0], 4), [1.0, 3.0])
        self.assertEqual(H.short_pool(d, [50.0, 1.0, 2.0, 3.0, 9.0], 4, 2), [2.0, 3.0])

    def test_sifir(self):
        on = [True] * 20
        x = [5.0, None, None, 6.0] + [None] * 12 + [7.0, 8.0, None, None]
        y = H.zero_fill(x, on)
        self.assertEqual(y[:4], [5.0, 0.0, 0.0, 6.0])
        self.assertEqual(y[4:16], [None] * 12)                                  # uzun boşluk: hisse o dönemde kapalıydı
        self.assertEqual(y[16:], [7.0, 8.0, 0.0, 0.0])
        self.assertEqual(H.zero_fill([5.0, None, 6.0], [True, False, True])[1], None)   # piyasada da veri yok
        self.assertEqual(H.zero_fill([None, 5.0], [True, True]), [None, 5.0])

    def test_oran_ve_bosluk(self):
        r = H.rolling_ratio([1, 2, None, 4], [10, 10, 10, 10], 2, 0.6)
        self.assertEqual([None if x is None else round(x, 6) for x in r], [None, 15, None, None])
        self.assertAlmostEqual(H.rolling_ratio([1, 3], [10, 30], 2)[1], 10)       # oranların değil toplamların oranı
        d = gunler(30)
        self.assertEqual(H.gaps(d, [True] * 5 + [False] * 12 + [True] * 10 + [False] * 3, 10), [(d[5], d[16], 12)])
        self.assertIsNone(H.pct_rank(5, [1, 2, 3]))
        self.assertGreater(H.pct_rank(100, list(range(50))), 99)

    def test_gruplar(self):
        n, r = 400, random.Random(3)
        sig = [r.random() for _ in range(n)]
        x = [100.0]
        for i in range(1, n):
            x.append(x[-1] * (1 + (0.02 if sig[i - 1] > 0.8 else 0.0)))          # yüksek göstergeden sonra %2
        g = H.after_groups(gunler(n), sig, x, [50.0] * n, 5)
        self.assertEqual(len(g), 5)
        self.assertEqual(sum(q["n"] for q in g), n - 1)
        self.assertGreater(g[4]["r1"], 1.8)
        self.assertLess(g[0]["r1"], 0.01)
        self.assertEqual(H.after_groups(gunler(50), sig[:50], x[:50], [50.0] * 50, 5), [])


class YabanciPayi(unittest.TestCase):
    def f(self):
        f = H.Foreign.__new__(H.Foreign)
        f.days, f.skipped = [20260105, 20260106, 20260107], []
        f.R = {"A": [10.0, 12.0, 11.0], "B": [50.0, 50.0, 80.0]}
        f.P = f.T = {"A": [100.0, 100.0, 200.0], "B": [10.0, 10.0, 10.0]}
        f.F = {"A": 1e6, "B": 1e6}
        f.X = [1.0, 1.0, 1.0]
        return f

    def test_agirlik_ve_tutar(self):
        f = self.f()
        self.assertAlmostEqual(f.avg(["A", "B"], 0), (10 * 100 + 50 * 10) / 110)
        self.assertAlmostEqual(f.held(["A"], 2), 0.11 * 2e8)
        self.assertAlmostEqual(f.flow("A", 0, 1), 0.02 * 1e6 * 100)
        self.assertAlmostEqual(f.flow("A", 0, 2), 0.02 * 1e6 * 100 - 0.01 * 1e6 * 150)
        self.assertEqual(f.flow("B", 0, 2), 0)                                  # 30 puanlık sıçrama alım sayılmaz
        self.assertEqual(f.jumps("B"), [(20260107, 50.0, 80.0)])
        self.assertEqual(f.jumps("A"), [])
        self.assertIsNone(f.flow("YOK", 0, 1))

    def test_yinelenen_gun(self):
        r = random.Random(1)
        g = lambda: {f"H{i}": r.random() * 50 for i in range(40)}
        a, b, c = g(), g(), g()
        gun, atla = H.distinct_days({1: a, 2: b, 3: dict(a, H0=1.0), 4: c})
        self.assertEqual((gun, atla), ([1, 2, 4], [(3, 1)]))


class Ekran(unittest.TestCase):
    """Ekran dosyasındaki küçük parçalar."""

    def setUp(self):
        from bt.fn import hisse
        self.E = hisse

    def test_metin(self):
        E = self.E
        self.assertEqual((E._sp(3.14), E._sp(-3.14), E._sp(None)), ("+%3,1", "−%3,1", "–"))
        self.assertEqual((E._small(0.0735), E._small(0.0041), E._small(12.34), E._small(0)), ("%0,074", "%0,0041", "%12,3", "%0,00"))
        self.assertEqual((E._mn(1e7), E._mn(2.5e9), E._mn(2.5e5)), ("10 mn", "2,5 mr", "0,25 mn"))
        self.assertEqual((E._dayn(None), E._dayn(0.3), E._dayn(8.15), E._dayn(120.4)), ("–", "1 günden az", "8,2 gün", "120 gün"))
        self.assertEqual(E._off(103, 100), "son fiyat %3,0 üstünde")
        self.assertAlmostEqual(E._rel(21, 10), 10)

    def test_toplama(self):
        g = gunler(6)
        D = [{"d": d, "o": 10 + i, "h": 12 + i, "l": 9 + i, "c": 11 + i, "v": 100, "val": 1000 + 100 * i, "t": 11 + i, "w": 10 + i, "n": 5, "ss": 50 if i else None, "sv": 1000 if i else None, "odd": 0} for i, d in enumerate(g)]
        a, b = self.E._group(D, "W")
        self.assertEqual((a["o"], a["h"], a["l"], a["c"], a["v"], a["val"], a["n"], a["k"]), (10, 16, 9, 15, 500, 6000, 25, 5))
        self.assertEqual((a["ss"], a["sv"]), (200, 4000))                        # verisiz gün paya katılmaz
        self.assertAlmostEqual(a["w"] / a["wv"], 12)
        self.assertEqual((b["a"], b["c"]), (g[5], 16))


if __name__ == "__main__":
    unittest.main()

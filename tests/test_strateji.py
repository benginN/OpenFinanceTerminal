"""Kural dili, strateji motoru, faktör dilimleri ve olay ölçümü. Beklenen sayılar elle hesaplanmıştır."""
import datetime as dt
import math
import random
import unittest
from types import SimpleNamespace
from unittest import mock

from bt.core import cache, db, paths
from bt.core.db import mdb
from bt.core.errors import UserError
from bt.fn import strateji as E
from bt.model import ca, fin, inst, strat as S

if not paths.DATA.name.startswith("bt-test-"):          # aşağıda tablolar boşaltılıyor; gerçek veride asla çalışmasın
    raise unittest.SkipTest("Testler yalnız geçici klasörde çalışır: python3 -m unittest tests.test_strateji")
db.init()


def seri(o, h, l, c, v=None, d=None):
    n = len(c)
    gun = d or [int((dt.date(2026, 1, 5) + dt.timedelta(days=i)).strftime("%Y%m%d")) for i in range(n)]
    v = v or [1000.0] * n
    return {"d": gun, "o": list(o), "h": list(h), "l": list(l), "c": list(c), "v": v, "val": [a * b for a, b in zip(v, c)]}


def duz(c):
    """Açılışı önceki kapanış olan seri."""
    o = [c[0]] + list(c[:-1])
    return seri(o, [max(a, b) for a, b in zip(o, c)], [min(a, b) for a, b in zip(o, c)], c)


def rastgele(n, tohum):
    r = random.Random(tohum)
    c, o, h, l, v = [], [], [], [], []
    p = 50.0
    for _ in range(n):
        a = p * math.exp(r.gauss(0, 0.008))
        p = a * math.exp(r.gauss(0.0005, 0.02))
        o.append(a)
        c.append(p)
        h.append(max(a, p) * (1 + r.random() * 0.01))
        l.append(min(a, p) * (1 - r.random() * 0.01))
        v.append(1000 * math.exp(r.gauss(0, 0.6)))
    return seri(o, h, l, c, v)


def hesap(h, kural):
    return S.Eval(h, lambda d: [100 + 0.1 * i for i in range(len(d))], lambda s, d: [10 + 0.01 * (i % 7) for i in range(len(d))]).ev(S.parse(kural))


class Dil(unittest.TestCase):
    def test_oncelik(self):
        self.assertEqual(S.parse("kapanis > 1 | kapanis < 2 & kapanis = 3"), S.parse("kapanis > 1 veya (kapanis < 2 ve kapanis = 3)"))
        self.assertEqual(S.parse("kapanis + 2*3 > 4"), S.parse("(kapanis + (2*3)) > 4"))
        self.assertEqual(S.parse("30 < rsi(14) < 70"), S.parse("30 < rsi(14) ve rsi(14) < 70"))
        self.assertEqual(S.parse("not close > sma(close, 50)"), S.parse("değil kapanış > sma(50)"))

    def test_sayilar(self):
        self.assertEqual(S.parse("tutar > 2,5mn")[2], ("num", 2.5e6))                 # işlev dışında ondalık virgül olur
        self.assertEqual(S.parse("kapanis > bb_ust(20,2)"), S.parse("kapanis > bb_ust(20; 2)"))
        self.assertEqual(S.parse("kapanis > bb_ust(20, 2.5)")[2][2][1], ("num", 2.5))
        self.assertEqual(S.parse("degisim < -5")[2], ("num", -5.0))

    def test_metne_cevirme(self):
        for q in ("sma(50) > sma(200)", "değil (rsi(14) > 70 veya degisim < -3)", "kapanis - (2 - 3) > 1.5 * ort(hacim, 20)", "kapanis > en_yuksek(20)[1]", "say(degisim > 0, 5) >= 4",
                  "fiyat(XU100) > sma(fiyat(XU100), 200)", "(kapanis - dusuk) / (yuksek - dusuk) > 0.8", "20 <= rsi(14) <= 30"):
            self.assertEqual(S.show(S.parse(q)), q)
            self.assertEqual(S.parse(S.show(S.parse(q))), S.parse(q))

    def test_hatalar(self):
        for q in ("sma(50)", "sma(50) >", "sma(50) > sma(200", "yok(3) > 1", "sma(1.5) > 3", "kesisim(sma(5))", "kapanis[-1] > 3", "(kapanis > 3) > 2", "kapanis > 3 ve 5", "50x > 3", "kapanis ? 3",
                  "rsi(14) < 30 rsi", "sma(kapanis, kapanis) > 1", "sma(5000) > 1", "say(kapanis, 3) > 1"):
            with self.assertRaises(UserError, msg=q):
                S.parse(q)
        self.assertIsNone(S.parse("  "))

    def test_ayar_degistirme(self):
        t = S.parse("sma(50) > sma(200) ve rsi(14) < 70")
        self.assertEqual({v: r for v, (r, _) in S.numbers(t).items()}, {50.0: "n", 200.0: "n", 14.0: "n", 70.0: "k"})
        self.assertEqual(S.subst(t, {50.0: 20.0, 70.0: 60.0}), S.parse("sma(20) > sma(200) ve rsi(14) < 60"))
        self.assertIn(50.0, S.grid_values(50, "n"))
        self.assertEqual(S.grid_values(30, "k"), [15, 20, 25, 30, 35, 40, 45])
        self.assertEqual(S.grid_values(2, "n"), [2, 3, 4])

    def test_degerler(self):
        h = duz([10, 11, 12, 11, 13, 9])
        self.assertEqual(hesap(h, "kapanis > en_yuksek(3)"), [None, None, None, False, True, False])          # bugün sayılmaz: önceki 3 günün en yükseği 12
        self.assertEqual(hesap(h, "kapanis[2] = 11"), [None, None, False, True, False, True])
        self.assertEqual(hesap(h, "kesisim(kapanis, sma(2))"), [None, None, False, False, True, False])
        self.assertEqual(hesap(h, "say(degisim > 0, 2) = 2"), [None, None, True, False, False, False])
        self.assertEqual(hesap(h, "gecen(degisim > 0) <= 1"), [None, True, True, True, True, True])
        self.assertEqual(hesap(h, "gun = 1"), [True, False, False, False, False, False])                       # 5 Ocak 2026 pazartesi

    def test_bilinmeyen_deger(self):
        h = duz([10, 11, 12, 13])
        self.assertEqual(hesap(h, "değil kapanis > sma(3)"), [None, None, False, False])                        # bilinmeyenin değili de bilinmez
        self.assertEqual(hesap(h, "kapanis > 0 veya kapanis > sma(3)"), [True] * 4)
        self.assertEqual(hesap(h, "kapanis < 0 ve kapanis > sma(3)"), [False] * 4)
        h["v"] = [None] * 4
        with self.assertRaises(UserError):
            hesap(h, "hacim > 5")

    def test_fiyat_duzeyi(self):
        h = rastgele(120, 3)
        self.assertTrue(S.level_bound(h, S.parse("kapanis > 50")))
        self.assertFalse(S.level_bound(h, S.parse("sma(5) > sma(20)"), S.parse("rsi(14) < 30")))


class Nedensellik(unittest.TestCase):
    """Bir günün değeri yalnız o güne kadarki veriye bağlı olmalı."""
    KURAL = [("sma(10) > sma(30)", ""), ("kesisim(ema(5), ema(12))", "alt_kesisim(ema(5), ema(12))"), ("rsi(14) < 40", "rsi(14) > 55"), ("kapanis > en_yuksek(20)", "kapanis < en_dusuk(10)"), ("supertrend(10, 3) = 1", ""),
             ("macd(12, 26) > macd_sinyal(12, 26, 9)", ""), ("kapanis < bb_alt(20, 1.5)", "kapanis > sma(20)"), ("hacim > 1.5*ort(hacim, 20)", "degisim < 0")]

    def test_islevler(self):
        a, b = rastgele(400, 1), rastgele(400, 1)
        for k in a:
            b[k] = b[k][:300]
        bench, other = (lambda d: [100 + 0.1 * i for i in range(len(d))]), (lambda s, d: [10 + 0.01 * (i % 7) for i in range(len(d))])
        A, B = S.Eval(a, bench, other), S.Eval(b, bench, other)
        for f in S.FN.values():
            if not f.text:
                continue
            t = S.Parser(f.ex).either()
            self.assertEqual(A.ev(t)[:300], B.ev(t), f.name)
            self.assertTrue(any(x is not None for x in B.ev(t)), f.name)

    def test_gecmis_islemler_degismez(self):
        opt = S.Opt(0.001, 0.0005, 0.06, 0.15)
        for tohum in range(4):
            h = rastgele(300, tohum)
            for g, c in self.KURAL:
                g, c = S.parse(g), S.parse(c)
                tam = S.run(S.Eval(h), g, c, opt)
                for k in (1, 7, 60):                                                # son k gün hiç yaşanmamış olsa
                    kisa = S.run(S.Eval({x: y[:-k] for x, y in h.items()}), g, c, opt)
                    self.assertEqual(kisa["eq"], tam["eq"][:-k])
                    self.assertEqual([t for t in kisa["trades"] if t["i1"] is not None], [t for t in tam["trades"] if t["i1"] is not None and t["i1"] < 300 - k])
                son = {x: list(y) for x, y in h.items()}                            # son gün bambaşka geçse
                for x, m in (("o", 1.1), ("h", 1.4), ("l", 0.7), ("c", 1.3)):
                    son[x][-1] *= m
                q = S.run(S.Eval(son), g, c, opt)
                self.assertEqual(q["eq"][:-1], tam["eq"][:-1])
                self.assertEqual([t for t in q["trades"] if t["i1"] is not None and t["i1"] < 299], [t for t in tam["trades"] if t["i1"] is not None and t["i1"] < 299])


class Motor(unittest.TestCase):
    #    gün  0   1   2   3   4   5   6   7   8   9   10  11
    O = [10, 10, 11, 12.5, 12, 13, 12, 10.5, 10, 10, 11.5, 12]
    H = [10, 11, 12, 12.5, 13, 13, 12, 10.5, 10, 11, 12, 13]
    L = [10, 10, 11, 12, 12, 12, 11, 10, 10, 10, 11, 12]
    C = [10, 11, 12, 12, 13, 12, 11, 10, 10, 11, 12, 13]

    def yakin(self, a, b, yer=9):
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x, y, yer)

    def test_elle(self):
        """sma(2) > sma(3): 2. günün kapanışında doğru → 3. gün 12,5'ten alınır; 6. gün yanlış → 7. gün 10,5'ten satılır; 9. gün doğru → 10. gün 11,5'ten alınır."""
        e = S.Eval(seri(self.O, self.H, self.L, self.C))
        g = S.parse("sma(2) > sma(3)")
        self.assertEqual(e.ev(g), [None, None, True, True, True, True, False, False, False, True, True, True])
        r = S.run(e, g, None, S.Opt(), s=2)
        self.assertEqual([(t["i0"], t["p0"], t["i1"], t["p1"], t["why"]) for t in r["trades"]], [(3, 12.5, 7, 10.5, "kural"), (10, 11.5, None, 13, "açık")])
        self.assertAlmostEqual(r["trades"][0]["ret"], -0.16)
        self.assertAlmostEqual(r["trades"][1]["ret"], 13 / 11.5 - 1)
        self.yakin(r["eq"], [1, .96, 1.04, .96, .88, .84, .84, .84, .84 * 12 / 11.5, .84 * 13 / 11.5])
        self.assertEqual(list(r["pos"]), [0, 0, 0, 1, 1, 1, 1, 0, 0, 0, 1, 1])
        self.assertEqual((r["want"], r["open"]), ("", True))

    def test_komisyon_ve_kayma(self):
        e, g = S.Eval(seri(self.O, self.H, self.L, self.C)), S.parse("sma(2) > sma(3)")
        r = S.run(e, g, None, S.Opt(fee=0.01), s=2)
        # alış 12,5 × 1,01 = 12,625; satış 10,5 × 0,99 = 10,395; ikinci alış 11,5 × 1,01 = 11,615
        self.assertAlmostEqual(r["trades"][0]["ret"], 10.395 / 12.625 - 1)
        self.assertAlmostEqual(r["trades"][1]["ret"], 13 / 11.615 - 1)
        k = 10.395 / 12.625
        self.yakin(r["eq"], [1, 12 / 12.625, 13 / 12.625, 12 / 12.625, 11 / 12.625, k, k, k, k * 12 / 11.615, k * 13 / 11.615])
        r = S.run(e, g, None, S.Opt(fee=0.001, slip=0.005), s=2)
        # alış 12,5 × 1,005 × 1,001; satış 10,5 × 0,995 × 0,999
        self.assertAlmostEqual(r["trades"][0]["ret"], 10.4370525 / 12.5750625 - 1)

    def test_cikis_kurali_ve_son_emir(self):
        t, f = True, False
        o = [100.0] * 6
        r = S.simulate(o, o, o, o, [t, t, t, f, f, t], [f, f, t, t, f, f])
        self.assertEqual([(x["i0"], x["i1"]) for x in r["trades"]], [(1, 3)])
        self.assertEqual(r["want"], "al")                                                 # son kapanışta doğan sinyal yarına kalır
        self.assertEqual(S.simulate(o, o, o, o, [t] * 6, [t] * 6)["trades"], [])          # çıkış koşulu da sağlanıyorsa girilmez

    def dur(self, gun2, opt, enter=None):
        """0. gün sinyal, 1. gün 100'den alış; gun2: 2. günün (açılış, yüksek, düşük, kapanış) değeri."""
        q = [(100, 100, 100, 100), (100, 103, 99, 102), gun2, (100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 99, 100)]
        return S.simulate(*[list(map(float, x)) for x in zip(*q)], enter or [True] * 7, [False] * 7, opt)

    def test_zarar_kes(self):
        x = self.dur((97, 98, 94, 96), S.Opt(stop=0.05))["trades"]
        self.assertEqual([(t["i0"], t["i1"], t["p1"], t["why"]) for t in x], [(1, 2, 95.0, "zarar kes")])          # koşul hiç bozulmadığı için yeniden girilmez
        x = self.dur((97, 98, 94, 96), S.Opt(stop=0.05), [True, True, True, True, False, True, True])["trades"]
        self.assertEqual([(t["i0"], t["i1"]) for t in x], [(1, 2), (6, None)])                                       # bozulup yeniden doğunca girilir
        self.assertEqual(self.dur((90, 92, 89, 91), S.Opt(stop=0.05))["trades"][0]["p1"], 90)                         # boşlukla açılırsa açılıştan
        self.assertIsNone(self.dur((97, 98, 95.5, 96), S.Opt(stop=0.05))["trades"][0]["i1"])

    def test_kar_al(self):
        a = self.dur((105, 112, 104, 108), S.Opt(take=0.10))["trades"][0]
        self.assertEqual((round(a["p1"], 9), a["why"]), (110.0, "kâr al"))
        self.assertEqual(self.dur((115, 118, 114, 116), S.Opt(take=0.10))["trades"][0]["p1"], 115)
        a = self.dur((100, 112, 94, 100), S.Opt(stop=0.05, take=0.10))["trades"][0]
        self.assertEqual((a["p1"], a["why"]), (95.0, "zarar kes"))                                                    # aynı gün ikisi de görülürse kötüsü

    def test_iz_suren_ve_sure(self):
        a = self.dur((93, 94, 92, 93), S.Opt(trail=0.10))["trades"][0]                                                # önceki en yüksek 103 → 92,7
        self.assertEqual((round(a["p1"], 9), a["why"]), (92.7, "iz süren"))
        x = self.dur((102, 103, 101, 102), S.Opt(hold=2))["trades"]
        self.assertEqual([(t["i0"], t["i1"], t["why"]) for t in x], [(1, 3, "süre")])

    def test_acilis_yoksa_kapanis(self):
        c = [100.0, 110.0, 90.0, 120.0]
        r = S.simulate([None] * 4, c, c, c, [True, True, True, False], [False, False, False, True], S.Opt(stop=0.05))
        # 1. gün kapanıştan (110) alınır, aynı gün zarar kes aranmaz; 2. gün kapanış 90 < 104,5 → kapanıştan çıkılır
        self.assertEqual([(t["i0"], t["p0"], t["i1"], t["p1"]) for t in r["trades"]], [(1, 110.0, 2, 90.0)])

    def test_kilitli_gun(self):
        """Tavanda kilitli gün alınamaz, tabanda kilitli gün satılamaz."""
        tek = lambda c, d=20260105, k=None: S.locks({"d": [d + i for i in range(len(c))], "c": c, "h": c, "l": c}, k)
        self.assertEqual(S.locks({"d": [20260105 + i for i in range(5)], "c": [100, 110, 99, 99, 109], "h": [100, 110, 100, 99, 109], "l": [100, 110, 99, 99, 105]}), [0, 1, 0, 0, 0])
        self.assertEqual(tek([0.40, 0.43]), [0, 1])                     # 0,44'e yuvarlanmayan ucuz pay: tavanı %7,5
        self.assertEqual(tek([4.0, 4.3], k=[10, 10]), [0, 1])           # aynı pay, sonradan bölünmüş fiyatla
        self.assertEqual(tek([4.0, 4.3]), [0, 0])
        self.assertEqual((tek([100, 110], 20190105), tek([100, 120], 20190105), tek([100, 80], 20190105)), ([0, 0], [0, 1], [0, -1]))      # Mart 2020'ye dek sınır %20'ydi
        t, f = True, False
        c = [100.0, 110.0, 110.0, 99.0, 89.1, 90.0]
        r = S.simulate(c, c, c, c, [t, t, t, f, f, f], [f, f, f, t, t, t], S.Opt(), 0, None, [0, 1, 0, -1, -1, 0])
        self.assertEqual([(x["i0"], x["p0"], x["i1"], x["p1"], x["why"]) for x in r["trades"]], [(2, 110.0, 5, 90.0, "kural")])     # 1. gün alınamadı, 4. gün satılamadı
        self.assertEqual(r["miss"], 2)
        c = [100.0, 100.0, 90.0, 81.0, 80.0]
        r = S.simulate(c, c, c, c, [t] * 5, [f] * 5, S.Opt(stop=0.05), 0, None, [0, 0, -1, -1, 0])
        self.assertEqual([(x["i0"], x["i1"], x["p1"], x["why"]) for x in r["trades"]], [(1, 4, 80.0, "zarar kes")])                    # seviye görüldü ama alıcı yoktu

    def test_nakit_faizi(self):
        c = [100.0] * 5
        r = S.simulate(c, c, c, c, [False] * 5, [False] * 5, S.Opt(), 0, [1.0, 1.01, 1.01, 1.01, 1.01])
        self.yakin(r["eq"], [1, 1.01, 1.01 ** 2, 1.01 ** 3, 1.01 ** 4])
        r = S.simulate(c, c, c, c, [False, True, True, False, False], [False, False, False, True, False], S.Opt(), 0, [1.0, 1.01, 1.01, 1.01, 1.01])
        # 2. gün sabahı alınır (iki gecelik faiz), 4. gün sabahı satılır; pozisyondayken faiz işlemez
        self.yakin(r["eq"], [1, 1.01, 1.01 ** 2, 1.01 ** 2, 1.01 ** 2])

    def test_al_tut(self):
        r = S.simulate(self.O, self.H, self.L, self.C, [True] * 12, [False] * 12, S.Opt(0.01))
        self.assertEqual(len(r["trades"]), 1)
        self.assertAlmostEqual(r["eq"][-1], 13 / 10.1)                                                                # 0. gün sinyal, 1. gün 10'dan alış


class Olcu(unittest.TestCase):
    def test_sabit_buyume(self):
        d = [int((dt.date(2025, 1, 1) + dt.timedelta(days=i)).strftime("%Y%m%d")) for i in range(366)]
        eq = [1.001 ** i for i in range(366)]
        m = S.measure(d, eq, [1.0005 ** i for i in range(366)], lambda x: 100.0 if x < 20250601 else 125.0)
        self.assertAlmostEqual(m["ret"], (1.001 ** 365 - 1) * 100)
        self.assertAlmostEqual(m["cagr"], (1.001 ** 365.25 - 1) * 100)
        self.assertAlmostEqual(m["real"], ((1.001 ** 365 / 1.25) ** (365.25 / 365) - 1) * 100)
        self.assertEqual((m["dd"], m["calmar"], m["sharpe"]), (0, None, None))                                       # oynaklık sıfırsa oran tanımsız

    def test_islem_ozeti(self):
        t = [{"i0": 0, "i1": 5, "ret": r} for r in (0.10, -0.05, -0.05, 0.20, 0.02, -0.10)] + [{"i0": 9, "i1": None, "ret": 0.5}]
        q = S.trade_stats(t)
        self.assertEqual((q["n"], q["hit"], q["streak"], q["days"]), (6, 50.0, 2, 5))                                 # açık işlem sayılmaz
        self.assertAlmostEqual(q["pf"], 0.32 / 0.20)
        self.assertAlmostEqual(q["payoff"], (0.32 / 3) / (0.20 / 3))
        self.assertAlmostEqual(q["less2"], (0.95 * 0.95 * 1.02 * 0.9 - 1) * 100)

    def test_aylik(self):
        self.assertEqual({k: round(v, 9) for k, v in S.monthly([20260129, 20260130, 20260202, 20260227, 20260302], [1, 1.1, 1.1, 1.21, 1.331]).items()}, {202601: 10.0, 202602: 10.0, 202603: 10.0})


class Kesit(unittest.TestCase):
    def test_sira(self):
        self.assertEqual(S.ranks([3, 1, 2, 2]), [0.875, 0.125, 0.5, 0.5])
        self.assertAlmostEqual(S.spearman(range(10), [0, .02, 0, 0, 0, 0, 0, 0, .10, .20]), 30.5 / math.sqrt(82.5 * 54.5))        # elle: eşitler ortalama sıra
        self.assertEqual(S.groups([.1, .9, None, .5, .7, .3], list("abcdef"), 5), [[0], [5], [3], [4], [1]])

    def test_dilimler(self):
        c = [f"H{i}" for i in range(10)]
        p = lambda d, x, r: {"d": d, "e": d + 1, "z": d + 30, "c": c, "x": {"mom12": x}, "r": r, "m": 0.0}
        q = {"p": [p(20260101, list(range(10)), [0, .02, 0, 0, 0, 0, 0, 0, .10, .20]), p(20260201, [9, 1, 2, 3, 4, 5, 6, 7, 8, 0], [.1, 0, 0, 0, 0, 0, 0, 0, .3, -.1])]}
        t = S.factor_test(q, "mom12", cost=0.01)
        f = lambda v: [round(x, 9) for x in v]
        self.assertEqual((f(t["g"][4]), f(t["g"][0]), f(t["u"])), ([.15, .2], [.01, -.05], [.032, .03]))
        # ilk dilim H8, H9; dönem sonunda ağırlıklar 1,10/2,30 ve 1,20/2,30. Yeni dilim H0, H8.
        el = abs(.5 - 1.10 / 2.30) + .5 + 1.20 / 2.30
        self.assertIsNone(t["turn"][0])
        self.assertAlmostEqual(t["turn"][1], el / 2)
        self.assertAlmostEqual(t["net"][0], .99 * 1.15 - 1)
        self.assertAlmostEqual(t["net"][1], (1 - .01 * el) * 1.2 - 1)
        ters = S.factor_test({"p": [dict(x, x={"donus": x["x"]["mom12"]}) for x in q["p"]]}, "donus")
        self.assertEqual(f(ters["g"][0]), [.15, .2])                                                                   # düşük değer iyiyse sıra ters döner

    def test_eksik_kapsam_atlanir(self):
        q = {"p": [{"d": 1, "e": 2, "z": 3, "c": [str(i) for i in range(20)], "x": {"ey": [1.0] * 3 + [None] * 17}, "r": [0.0] * 20, "m": 0.0}]}
        t = S.factor_test(q, "ey")
        self.assertEqual((t["d"], t["skipped"]), ([], 1))

    def test_kalici_degisim(self):
        b = bytearray([0] * 20 + [1] * 15 + [0] + [1] * 20 + [0] * 4)
        self.assertEqual(S.switches(b, 0, len(b) - 1, 10), [(20, 1), (56, 0)])                                        # bir günlük kopukluk olay değil
        self.assertEqual(S.jumps([10, 10, 2, 2.1], 0, 3), [(2, 0.2)])
        self.assertEqual(S.jumps([10, 12, 11, 10], 0, 3), [])

    def test_kume_hatasi(self):
        self.assertAlmostEqual(S.cluster_se([1, 2, 3, 4, 5, 6], [1, 1, 2, 2, 3, 4]), math.sqrt(24.5 * 4 / 3) / 6)
        self.assertIsNone(S.cluster_se([1, 2, 3, 4, 5, 6], [1, 1, 1, 1, 1, 1]))


class Olay(unittest.TestCase):
    def setUp(self):
        n = 30
        x = type("X", (), {})()
        x.days = [int((dt.date(2026, 1, 1) + dt.timedelta(days=i)).strftime("%Y%m%d")) for i in range(n)]
        x.n, x.M = n, [100 * 1.01 ** i for i in range(n)]
        x.T, x.C, x.a, x.z = {}, {}, {}, {}
        for k, (sicrama, surekli) in {"A": (1.10, 1.0), "B": (1.20, 1.0), "C": (1.0, 1.01)}.items():
            p = [50 * 1.01 ** i * (sicrama if i >= 12 else 1) * surekli ** max(0, i - 12) for i in range(n)]
            x.T[k] = x.C[k] = p
            x.a[k], x.z[k] = 0, n - 1
        self.x = x

    def test_yol(self):
        """12. gün A endekse göre %10, B %20 sıçrar; C sıçramaz ama sonra her gün %1 öne geçer."""
        o = S.study(self.x, [("A", 12, None), ("B", 12, None), ("C", 12, None)], 3, 5)
        self.assertEqual((o["n"], o["t"]), (3, list(range(-4, 6))))
        for a, b in zip(o["mean"], [0, 0, 0, 0, 10, 10 + 1 / 3, 10 + 2.01 / 3, 10 + 3.0301 / 3, 10 + 4.060401 / 3, 10 + 5.10100501 / 3]):
            self.assertAlmostEqual(a, b)
        r = {(q["k"], q["h"]): q for q in o["rows"]}
        self.assertAlmostEqual(r["gun", 0]["mean"], 10)
        self.assertAlmostEqual(r["sonra", 5]["mean"], 5.10100501 / 3)                                                  # olay gününün kapanışından sonrası
        self.assertAlmostEqual(r["once", -3]["mean"], 0)
        self.assertEqual(o["last"][0]["k"], 5)

    def test_oncesi(self):
        """Olaydan önceki üç günde endeksi her gün %2 geçen pay: önceki 3 gün %6,1208; yolun sol ucu aynı sayının eksilisi."""
        self.x.C["D"] = self.x.T["D"] = [50 * 1.01 ** i * 1.02 ** (min(max(i, 8), 11) - 8) for i in range(30)]
        self.x.a["D"], self.x.z["D"] = 0, 29
        o = S.study(self.x, [("D", 12, None), ("D", 12, None), ("D", 12, None)], 3, 5)
        self.assertAlmostEqual(o["rows"][0]["mean"], 6.1208)
        for a, b in zip(o["mean"], [-6.1208, -4.04, -2, 0, 0, 0]):
            self.assertAlmostEqual(a, b)

    def test_eksik_pencere(self):
        o = S.study(self.x, [("A", 12, None), ("B", 27, None), ("C", 1, None)], 3, 5)
        self.assertEqual((o["n"], o["open"]), (1, 1))                                                                  # 27: sonrası yok; 1: öncesi yok
        b = next(r for r in o["last"] if r["c"] == "B")
        self.assertEqual((b["done"], b["k"], "h5" in b), (False, 2, False))


class Kup(unittest.TestCase):
    """Uçtan uca: küçük bir borsa kurulur, faktör tablosu geleceği görmeden ve çıkan payı sayarak oluşur."""

    @classmethod
    def setUpClass(cls):
        for t in ("inst", "bars", "bist", "ca", "files", "yab", "fin"):
            mdb.ex(f"DELETE FROM {t}")
        ca.clear()
        inst.clear()
        fin._mem.clear()
        r, d, g = random.Random(5), dt.date(2024, 1, 1), []
        while len(g) < 420:
            if d.weekday() < 5:
                g.append(int(d.strftime("%Y%m%d")))
            d += dt.timedelta(days=1)
        cls.g = g
        inst.upsert([{"kind": "EQ", "code": f"P{i:02d}", "name": f"P{i}", "ccy": "TRY"} for i in range(14)] + [{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        cls.son = 330                                                                                                  # P13 bu günden sonra borsada yok
        cls.p = {}
        for i in range(14):
            k, x, rs, fl = inst.iid(f"EQ:P{i:02d}"), 20.0 + i, [], []
            for j, q in enumerate(g):
                if i == 13 and j > cls.son:
                    break
                x *= math.exp(r.gauss(0.0004 * (i - 5), 0.02))
                rs.append((k, q, x, x, x, x, 1000.0 * (i + 1), 1000.0 * (i + 1) * x, 1))
                fl.append((k, q, x, "H" if i or j < 300 else None))                                                    # P00 300. günde endeksten çıkar
            cls.p[f"P{i:02d}"] = [z[5] for z in rs]
            mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", rs)
            mdb.many("INSERT INTO bist(inst,d,prev,flags) VALUES(?,?,?,?)", fl)
        k = inst.iid("IDX:XU100")
        mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,NULL,NULL,NULL,?,NULL,NULL,1)", [(k, q, 1000 * 1.0005 ** j) for j, q in enumerate(g)])

    def kur(self, n):
        mdb.ex("DELETE FROM files")
        mdb.many("INSERT INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,0)", [(q,) for q in self.g[:n] + [20240106, 20250104]])    # iki cumartesi: bülten var, işlem yok
        return S.Cross()

    def test_kup(self):
        x = self.kur(420)
        self.assertEqual((x.n, len(x.T), x.z["P13"]), (420, 14, self.son))
        q = S.cube(x, "XU100", "A")
        self.assertGreaterEqual(len(q["p"]), 6)
        for p in q["p"]:
            i = self.g.index(p["d"])
            self.assertEqual((p["e"], "P00" in p["c"]), (self.g[i + 1], i < 300))                                      # üyelik o günkü listeden
            self.assertNotEqual(self.g[i] // 100, self.g[i + 1] // 100)                                               # sıralama ayın son günü
            for c, r, m in zip(p["c"], p["r"], p["x"]["mom12"]):
                a, z, v = i + 1, self.g.index(p["z"]), self.p[c]
                self.assertAlmostEqual(r, v[min(z, len(v) - 1)] / v[a] - 1, 4)                                         # çıkan pay son işlem gününe kadar
                self.assertAlmostEqual(m, (v[i - 21] / v[i - 252] - 1) * 100, 2)
        self.assertTrue(any("P13" in p["out"] for p in q["p"]))

    def test_gelecek_gorulmez(self):
        tam, kisa = S.cube(self.kur(420), "XU100", "A"), S.cube(self.kur(385), "XU100", "A")
        ayni = {p["d"]: p for p in tam["p"]}
        self.assertGreaterEqual(len(kisa["p"]), 4)
        for p in kisa["p"]:
            self.assertEqual(p, ayni[p["d"]])

    def test_endeks_degisimi(self):
        x = self.kur(420)
        self.assertEqual(S.find_events(x, "cikis"), [("P00", 300, None)])
        self.assertEqual(S.find_events(x, "giris"), [])

    def test_tavan(self):
        for d, baz, c, s, var in ((20240105, 10.05, 11.05, 1, True), (20240105, 10.05, 11.04, 1, False), (20240105, 10.05, 9.05, -1, True), (20240105, 10.05, 9.06, -1, False),
                                  (20190105, 10.0, 11.0, 1, False), (20190105, 10.0, 12.0, 1, True), (20240105, 47.0, 51.7, 1, True), (20240105, 47.0, 51.65, 1, False),
                                  (20220620, 16.15, 29.0, 1, False)):
            self.assertEqual(S.at_limit(d, baz, c, s), var, (d, baz, c, s))
        x, no = self.kur(420), mdb.val("SELECT id FROM inst WHERE code='P04' AND kind='EQ'")
        eski = mdb.tuples("SELECT p.c,b.prev,p.inst,p.d FROM bars p JOIN bist b ON b.inst=p.inst AND b.d=p.d WHERE p.inst=?", no)
        try:
            # art arda tavan tek olaydır; %9 tavan değildir; 380: bizde bir gün eksik, bültendeki önceki kapanışa göre artış %3
            for i, k, k2 in ((300, 1.1, 1.1), (301, 1.1, 1.1), (340, 1.1, 1.1), (360, 1.09, 1.09), (380, 1.1, 1.03)):
                baz = round(x.C["P04"][i - 1], 2)
                c = math.floor(baz * k * 100 + 1e-6) / 100
                mdb.ex("UPDATE bars SET c=? WHERE inst=? AND d=?", c, no, self.g[i])
                mdb.ex("UPDATE bist SET prev=? WHERE inst=? AND d=?", baz if k2 == k else round(c / k2, 2), no, self.g[i])
                for j in range(i, x.n):
                    x.T["P04"][j] = x.C["P04"][j] = c
                x.T["P04"][i - 1] = x.C["P04"][i - 1] = baz
            self.assertEqual([e[1] for e in S.find_events(x, "tavan", only="P04")], [300, 340])
        finally:
            mdb.many("UPDATE bars SET c=? WHERE inst=? AND d=?", [(c, a, d) for c, _, a, d in eski])
            mdb.many("UPDATE bist SET prev=? WHERE inst=? AND d=?", [(q, a, d) for _, q, a, d in eski])

    def test_ayni_gun_birden_cok_islem(self):
        x = self.kur(420)
        rs = [("P01", 200, "BEDELSIZ+TEMETTU", None, 1.0, 0.5), ("P02", 210, "BEDELLI+BEDELSIZ", 0.5, 1.0, None), ("P03", 220, "BEDELLI+BEDELSIZ+TEMETTU", 2.0, 1.0, 0.1)]
        mdb.many("INSERT INTO ca(code,d,typ,paid,bonus,cash) VALUES(?,?,?,?,?,?)", [(k, self.g[i], *r) for k, i, *r in rs])
        try:
            ca.clear()
            bul = lambda kind: [e[:2] for e in S.find_events(x, kind)]
            self.assertEqual((bul("bedelsiz"), bul("bedelli")), ([("P01", 200)], [("P02", 210), ("P03", 220)]))         # bedelliyle gelen bedelsiz, bedelli sayılır
            self.assertEqual([k for k, _ in bul("temettu")], ["P01", "P03"])
        finally:
            mdb.ex("DELETE FROM ca")
            ca.clear()


class Ekran(unittest.TestCase):
    def test_islev_listesi(self):
        ad = [k for _, ks in E.FGROUP for k in ks.split()]
        self.assertEqual(sorted(ad), sorted(k for k in S.FN if not k.startswith("_")))                                  # her işlev yardımda bir kez
        for k in ad:
            with self.subTest(k):
                self.assertTrue(S.FN[k].text and S.FN[k].ex)

    def test_ters_faktor_sozleri(self):
        """Ters çalışan faktörde "küçük şirket" değil "büyük şirket olması" yazılır: her faktörün karşıtı olmalı."""
        self.assertEqual(set(E.TERS), set(S.FACTORS))

    def test_yuzde_yazimi(self):
        self.assertEqual([E._pp(None), E._pp(-0.04), E._pp(-0.06), E._pp(12.34)], ["–", "%0,0", "−%0,1", "%12,3"])

    def test_tavsiye_dili_yok(self):
        """Kural bir şey "yapar", kullanıcıya "al" ya da "sat" denmez."""
        for r in E.READY:
            self.assertNotRegex(" " + r.text.lower() + " ", r"[ ,.;](al|sat|elde tut|bekle)[ ,.;]", r.code)
        B = SimpleNamespace(d=[20261225], kind="US", r={"sym": "US:X"})
        with mock.patch.object(E.borsa, "of", return_value=None):
            q = [E._state(B, {"trades": [{"i0": 0, "i1": 0, "ret": 0.1}], "want": w, "open": o})[0] for w, o in (("al", False), ("sat", True), ("", True), ("", False))]
        self.assertEqual(q, ["Alış sinyali", "Satış sinyali", "Pozisyonda", "Nakitte"])

    def test_hazir_kurallar(self):
        h = rastgele(420, 11)
        for r in E.READY:
            with self.subTest(r.code):
                self.assertTrue(any(hesap(h, r.enter)))                                                                # en az bir kez alıyor
                self.assertEqual(S.show(S.parse(r.enter)), r.enter)
                self.assertEqual(S.show(S.parse(r.leave)) if r.leave else "", r.leave)

    def test_dogal_adlar(self):
        ol = {k: [k, e.name] + E.OSAY.get(k, "").split("/") for k, e in S.EVENTS.items()}
        fk = {k: [k, E.SHORT[k], f.name] + E.FSAY.get(k, "").split("/") for k, f in S.FACTORS.items()}
        for d, var in (("geri alım", "gerialim"), ("bilanço", "bilanco"), ("finansal rapor", "bilanco"), ("52 hafta zirvesi", "zirve"), ("endekse giriş", "giris"), ("BIST 30 giriş", "giris30"),
                       ("sert düşüş", "sertdusus"), ("Halka arz", "halkaarz"), ("brüt takas", "brutgir"), ("Tavan", "tavan"), ("yeni iş", "yeniis")):
            self.assertEqual(E._named(d.split(), ol), ([var], []), d)
        for d, var in (("F/K", ["ey"]), ("PD/DD", ["bm"]), ("düşük oynaklık", ["oyn"]), ("52 hafta zirvesi", ["zirve"]), ("açığa satış", ["acs"]), ("yabancı payı", ["yab"]), ("likidite", ["likit"]),
                       ("momentum zirve", ["mom12", "zirve"]), ("momentum 6-1", ["mom6"]), ("kısa vadeli dönüş", ["donus"]), ("büyüklük", ["kucuk"]), ("ROE", ["roe"])):
            self.assertEqual(E._named(d.split(), fk, 2), (var, []), d)
        self.assertEqual(E._named(["60", "BIST", "100", "deneme"], ol), ([], ["60", "XU100", "deneme"]))              # sayı ve evren adı olay sanılmaz
        self.assertEqual(E._named(["BIST", "30'dan", "çıkış"], ol), (["cikis30"], []))
        self.assertEqual(E._named(["bist30", "tavan"], ol), (["tavan"], ["XU030"]))
        self.assertEqual(E._named(["tavan", "60"], ol), (["tavan"], ["60"]))
        for k, w in list(E.OSAY.items()) + list(E.FSAY.items()) + list(E.RSAY.items()):
            self.assertIn(k, set(S.EVENTS) | set(S.FACTORS) | {r.code for r in E.READY}, w)

    def test_komut_satiri(self):
        k = lambda *a, **p: E._rule(SimpleNamespace(args=list(a), p=p))
        self.assertEqual(k("rsi(14)<30", "->", "rsi(14)>60"), ("rsi(14)<30", "rsi(14)>60"))
        self.assertEqual(k(ay="12"), ("ay = 12", ""))                                                                  # "ay=12" seçenek değil kural
        for ad in (("KANAL",), ("Kanal", "kırılımı")):
            self.assertEqual(k(*ad), ("kapanis > en_yuksek(20)", "kapanis < en_dusuk(10)"))
        self.assertEqual(k("al-tut"), ("kapanis > 0", "kapanis < 0"))
        self.assertEqual(k(giris="kapanis > 5", cikis=""), ("kapanis > 5", ""))
        self.assertEqual(k(), (E.READY[0].enter, E.READY[0].leave))

    def test_taninmayan_sozcuk(self):
        u = []
        den = [{"id": "u", "options": [["", "Bütün paylar"], ["XU100", "BIST 100"]]}, {"id": "s", "options": [["H", "Haftalık"]]}, {"id": "e", "type": "num"}]
        c = lambda *a: SimpleNamespace(args=list(a), p={}, warn=u.append, controls=den)
        E._unknown(c("sma(5)", ">", "3"), "tanınmadı")
        E._unknown(c(), "tanınmadı")
        self.assertEqual(u, [])
        E._unknown(c("xu100", "haftalık"), "tanınmadı")                                                               # komutta yazılıp sonra denetimden değiştirilen seçenek
        self.assertEqual(u, [])
        with mock.patch.object(E.inst, "listesiz", lambda: ("sembol listesi inmedi", "")):
            E._unknown(c("AAPL", "XU100"), "tanınmadı")                                                               # aranacak liste daha yokken “tanınmadı” denmez
        self.assertEqual(u, [])
        with mock.patch.object(E.inst, "listesiz", lambda: ()):
            E._unknown(c("AAPL", "XU100"), "tanınmadı")
        self.assertEqual(u, ["“AAPL” tanınmadı"])

    def test_gunluk_sonuc(self):
        """Sonuç bülten değişince eskir ama yenisi hazır olana dek gösterilir; program değişince eskisi hiç gösterilmez."""
        mdb.ex("DELETE FROM files")
        mdb.ex("DELETE FROM kv WHERE substr(k,1,6)='strat:'")
        gun = lambda d: mdb.ex("INSERT INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,0)", d)
        uyari, sayi = [], []
        c = SimpleNamespace(warn=uyari.append)

        def f(tick):
            sayi.append(1)
            return {"n": len(sayi)}
        gun(20260105)
        self.assertEqual([E.daily(c, "deneme", f)["n"], E.daily(c, "deneme", f)["n"]], [1, 1])
        gun(20260106)
        self.assertEqual((E.daily(c, "deneme", f)["n"], len(uyari)), (1, 1))
        for _ in range(200):
            if cache.read("strat:deneme")[2] == "20260106":
                break
            E.time.sleep(0.01)
        self.assertEqual((E.daily(c, "deneme", f)["n"], len(uyari)), (2, 1))
        with mock.patch.object(E, "CODE", "yeni"):
            self.assertEqual(E.daily(c, "deneme", f)["n"], 3)


if __name__ == "__main__":
    unittest.main()

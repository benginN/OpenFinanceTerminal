"""Duyarlık ölçümü (bt/model/etken.py) ve tarayıcıdaki eşi (web/js/panels/neolur.js). Beklenen sayılar ya elle bulunur ya da burada ayrıca yazılmış düz bir regresyonla."""
import datetime as dt
import json
import math
import os
import random
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from bt.core import cal, db, paths, tr
from bt.model import etken, risk

db.init()

BUGUN = dt.datetime(2026, 12, 27, 15, 0, tzinfo=cal.TZ)
ES = [etken.Etken("faiz", "Faiz", "RT:F", True), etken.Etken("kur", "Kur", "FX:K", False), etken.Etken("borsa", "Borsa", "W:B", False)]


def haftalar(ilk=2012, son=2026):
    d, out = dt.date(ilk, 1, 6), []
    while d.year <= son and d <= dt.date(2026, 12, 25):
        y, w, _ = d.isocalendar()
        out.append(y * 100 + w)
        d += dt.timedelta(days=7)
    return out


WS = haftalar()


def duzey(g, puan=False, a=100.0):
    """Haftalık değişimlerden düzey."""
    out, v = {}, 4.0 if puan else math.log(a)
    for w in WS:
        v += g[w] if puan else g[w] / 100
        out[w] = v if puan else math.exp(v)
    return out


def regres(y, xs):
    """Düz en küçük kareler, ham haftalık veriden: etken.py'nin toplamlarını ve ters matrisini kullanmaz."""
    n, k = len(y), len(xs) + 1
    Z = [[1.0] + [x[i] for x in xs] for i in range(n)]
    M = [[sum(Z[i][a] * Z[i][b] for i in range(n)) for b in range(k)] + [sum(Z[i][a] * y[i] for i in range(n))] for a in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(k):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    return [M[i][k] / M[i][i] for i in range(k)][1:]


class _Dunya(unittest.TestCase):
    """Faiz artınca borsa düşer, kur yükselir; varlık borsanın 1,2 katı oynar ve faizden ayrıca 4 kazanır."""

    @classmethod
    def setUpClass(cls):
        r = random.Random(7)
        cls.g = {"RT:F": {w: r.gauss(0, 0.1) for w in WS}}
        cls.g["FX:K"] = {w: 2 * cls.g["RT:F"][w] + r.gauss(0, 0.8) for w in WS}
        cls.g["W:B"] = {w: -3 * cls.g["RT:F"][w] + r.gauss(0, 2) for w in WS}
        cls.g["V"] = {w: 1.2 * cls.g["W:B"][w] + 4 * cls.g["RT:F"][w] + r.gauss(0, 1) for w in WS}
        cls.g["DONEN"] = {w: (12 if w // 100 % 2 else -12) * cls.g["RT:F"][w] + r.gauss(0, 1) for w in WS}      # ilişkisi her yıl yön değiştiren
        cls.L = {s: duzey(g, s == "RT:F") for s, g in cls.g.items()}

    def setUp(self):
        etken._mem.clear()
        self.addCleanup(etken._mem.clear)
        for ad, f in (("hafta", lambda s: self.L[s]), ("kume", lambda u: list(ES))):
            p = mock.patch.object(etken, ad, f)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(cal, "now", lambda: BUGUN)
        p.start()
        self.addCleanup(p.stop)
        self.T = etken.Taban("X")

    def olc(self, s):
        return etken.olc(self.T, etken.adim(self.L[s]))


class Olcum(_Dunya):
    def test_paket_beklemeden(self):
        """Dünkü paket hemen gösterilir, yenisi arkada hesaplanır; formül ya da etkenler değiştiyse yenisi beklenir."""
        say, bitti = [], threading.Event()

        def hesap(u):
            say.append(u)
            return {"n": len(say)} if len(say) != 2 or bitti.wait(10) else None
        self.addCleanup(db.mdb.ex, "DELETE FROM kv WHERE k='etken:DE'")
        with mock.patch.object(etken, "hesapla", hesap):
            self.assertEqual((etken.paket("DE"), etken.paket("DE")), ({"n": 1}, {"n": 1}))
            with mock.patch.object(cal, "now", lambda: BUGUN + dt.timedelta(days=1)):
                self.assertEqual(etken.paket("DE"), {"n": 1})
                bitti.set()
                for _ in range(200):
                    if etken.paket("DE") == {"n": 2}:
                        break
                    time.sleep(0.02)
                self.assertEqual((etken.paket("DE"), len(say)), ({"n": 2}, 2))
                with mock.patch.object(etken, "SURUM", etken.SURUM + 1):
                    self.assertEqual(etken.paket("DE"), {"n": 3})

    def test_haftalar_atlanmaz(self):
        q = etken.adim({202551: 100, 202552: 110, 202601: 121, 202603: 200})
        self.assertEqual({k: round(v, 6) for k, v in q.items()}, {202552: round(100 * math.log(1.1), 6), 202601: round(100 * math.log(1.1), 6)})
        self.assertEqual(etken.adim({202051: -0.5, 202052: -0.2, 202053: 0.1}, True), {202052: 0.3, 202053: 0.30000000000000004})      # eksi faiz de ölçülür

    def test_iki_soru(self):
        """“Birlikte” yalnız oynatılan etkene, “yalnız” bütün etkenlere regresyondur."""
        ws = [w for q in self.T.yil.values() for w in q]
        X = [[self.g[e.sym][w] for w in ws] for e in ES]
        y, A = [self.g["V"][w] for w in ws], self.olc("V")
        a, b = etken.etki(self.T, A, {"faiz": 1.0}), etken.etki(self.T, A, {"faiz": 1.0, "kur": 0.0, "borsa": 0.0})
        self.assertAlmostEqual(a.v, regres(y, X[:1])[0], 8)
        self.assertAlmostEqual(b.v, regres(y, X)[0], 8)
        self.assertAlmostEqual(b.v, 4, delta=1.0)
        self.assertAlmostEqual(a.v, 4 + 1.2 * -3, delta=1.6)
        s = {"faiz": 0.5, "borsa": -10.0}                                          # iki kaydırıcı: kur kendiliğinden
        q = regres(y, [X[0], X[2]])
        self.assertAlmostEqual(etken.etki(self.T, A, s).v, 0.5 * q[0] - 10 * q[1], 8)
        m = etken.hareket(self.T, {"faiz": 1.0})
        self.assertAlmostEqual(m["kur"].v, regres(X[1], X[:1])[0], 8)
        self.assertEqual((m["faiz"].v, m["faiz"].h), (1.0, 0.0))
        self.assertAlmostEqual(etken.aciklanan(self.T, A, ["borsa"]), 100 * _r2(y, X[2]), 6)

    def test_aralik_yillari_gorur(self):
        """Yönü her yıl dönen ilişki, standart hatası küçük olsa da belirsizdir."""
        q = etken.etki(self.T, self.olc("DONEN"), {"faiz": 1.0})
        self.assertGreater(q.h, 10)
        self.assertTrue(q.belirsiz)
        b = etken.etki(self.T, self.olc("V"), {"borsa": 1.0})
        self.assertEqual((b.yil, b.ayni, b.belirsiz), (15, 15, False))
        self.assertLess(b.h, 0.15)

    def test_belirsizlik_esigi(self):
        """Yönün doğru çıkma olasılığı %80: aralığın yarısının 0,657 katı."""
        self.assertFalse(etken.Etki(0.66, 1.0, 15, 3).belirsiz)
        self.assertTrue(etken.Etki(0.65, 1.0, 15, 15).belirsiz)
        self.assertFalse(etken.Etki(-0.66, 1.0, 0, 0).belirsiz)

    def test_yuzde(self):
        self.assertAlmostEqual(etken.Etki(etken.log100(-20), 0, 0, 0).yuzde()[0], -20)
        self.assertEqual(etken.Etki(1.5, 0.5, 0, 0, True).yuzde(), (1.5, 1.0, 2.0))

    def test_yetersiz_gecmis(self):
        kisa = {w: v for w, v in etken.adim(self.L["V"]).items() if w >= 202610}
        self.assertIsNone(etken.olc(self.T, kisa))
        orta = etken.olc(self.T, {w: v for w, v in etken.adim(self.L["V"]).items() if w >= 202401 and w != 202420})      # eksik haftalı yılın toplamı ayrı tutulur
        self.assertEqual((sorted(orta.y), sorted(orta.x)), ([2024, 2025, 2026], [2024]))


def _r2(y, x):
    n, mx, my = len(y), sum(x) / len(x), sum(y) / len(y)
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) ** 2 / (sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))


class Vekil(_Dunya):
    def test_kisa_gecmis_benzerlerine_yaklasir(self):
        """Bir yıllık betanın gürültüsü arttıkça sonuç önsele çekilir; düzensiz ölçüm olduğu gibi kalır."""
        r = random.Random(3)
        ds, d = [], dt.date(2025, 12, 1)
        while d <= dt.date(2026, 12, 25):
            if d.weekday() < 5:
                ds.append(tr.ymd(d))
            d += dt.timedelta(days=1)
        gx = [r.gauss(0, 1) for _ in ds]
        yol = lambda g: [100 * math.exp(sum(g[:i + 1]) / 100) for i in range(len(g))]
        G = {"W:B": (ds, yol(gx)), "RT:F": (ds, [4.0 + 0.01 * (i % 7) for i in range(len(ds))]), "FX:K": (ds, yol([r.gauss(0, 0.3) for _ in ds]))}
        with mock.patch.object(etken, "gunluk", lambda s: G[s]):
            Y = etken.Yil(self.T, "W:B")
            for gurultu, lo, hi in ((0.2, 1.4, 1.65), (3.0, 1.0, 1.5)):
                cs = yol([1.8 * x + r.gauss(0, gurultu) for x in gx])
                ham, on = Y.olc(ds, cs), Y.olc(ds, cs, {"orta": 1.0, "beta": 0.05})
                self.assertAlmostEqual(ham[0][0], 1.8, delta=0.2 if gurultu < 1 else 1.0)
                self.assertTrue(lo < on[0][0] < hi, (gurultu, on[0][0]))
                self.assertGreaterEqual(on[1][0], (1 - etken.KALAN ** 2) * 0.05)      # ertesi yıla kalmayan kısım belirsizliğe eklenir

    def test_etki(self):
        A = etken.Vekil("W:B", 1.5, {"faiz": 2.0}, {"": 0.04, "faiz": 1.0})
        a, m = etken.Etki(-10, 2, 15, 15), {"faiz": etken.Etki(1, 0, 0, 0, True)}
        q = etken.vekil_etki(A, a, m)
        self.assertAlmostEqual(q.v, 1.5 * -10 + 2)
        self.assertAlmostEqual(q.h, math.sqrt(3 ** 2 + 1.2816 ** 2 * (1.0 + 0.04 * 100)))


class Hesap(unittest.TestCase):
    def test_tahvil(self):
        """%4 kuponlu on yıllık tahvil %5 faizle: 2 × 15,58916 + 61,02709 = 92,20542; değişken süre (1 − 1,02^−20) ÷ 0,04 = 8,1757."""
        v, s = etken.tahvil(4.0, 1.0)
        self.assertAlmostEqual(v, -7.79458, 4)
        self.assertAlmostEqual(s, 8.17572, 3)
        self.assertGreater(etken.tahvil(4.0, -1.0)[0], 7.79458)                      # düşen faiz aynı büyüklükteki artıştan fazla kazandırır

    def test_benzer_donemler(self):
        """Üst üste binen pencereler aynı olayı birkaç kez saymaz; büyükten küçüğe gelir."""
        v, L = 1.0, {}
        for i, w in enumerate(WS):
            v += 0.1 if 100 <= i < 126 else 0.05 if 300 <= i < 326 else -0.08 if 500 <= i < 526 else 0.0
            L[w] = v
        a, b = etken.donemler(L, True, 1), etken.donemler(L, True, -1)
        self.assertEqual([(x[0], x[1], round(x[2], 2)) for x in a], [(WS[99], WS[125], 2.6), (WS[299], WS[325], 1.3)])
        self.assertEqual([round(x[2], 2) for x in b], [-2.08])

    def test_donemler_ulkeye_gore(self):
        kisi = lambda u, s=(): [w.id for w in risk.periods(list(s), u)]
        self.assertEqual(kisi("TR", ["EQ:THYAO"]), [w.id for w in risk.WINDOWS])
        with mock.patch.object(etken, "gunluk", lambda s: ([19870101 if s == "W:SPX" else 20110801], [1.0])):
            q = risk.periods([], "DE")
            self.assertEqual([w.id for w in q][:4] + [w.id for w in q][-1:], ["balon00", "kriz08", "avro11", "cin15", "tarife25"])
            self.assertEqual([w.drv for w in q][:4], ["W:SPX", "W:SPX", "W:SPX", "W:DAX"])      # endeksin geçmişi yetmeyen dönemde S&P 500
            self.assertEqual({w.drv for w in risk.periods([], "US")}, {"W:SPX"})

    def test_eski_kapanis_eklenir(self):
        with mock.patch.object(etken, "gunluk", lambda s: ([20080101, 20090101, 20160104, 20160105], [50.0, 25.0, 100.0, 110.0])):
            self.assertEqual(risk._oncesi("W:DAX", [20160104], [100.0])[0], [20080101, 20090101, 20160104, 20160105])
            self.assertEqual(risk._oncesi("W:DAX", [1, 2, 3, 4, 5], [1.0] * 5), ([1, 2, 3, 4, 5], [1.0] * 5))


@unittest.skipUnless(shutil.which("node"), "node yok: tarayıcı kodu sunucuyla karşılaştırılamadı")
class Tarayici(_Dunya):
    """Kaydırınca tarayıcı hesaplar: sunucunun STRS, SEKT ve BETA'da yazdığı sayının aynısını bulmalı."""

    def test_ayni_sayi(self):
        r, T = random.Random(11), self.T
        V, D = self.olc("V"), etken.olc(T, {w: v for w, v in etken.adim(self.L["DONEN"]).items() if w % 100 != 20})
        X = etken.Vekil("W:B", 1.3, {"faiz": -2.0, "kur": 0.4}, {"": 0.02, "faiz": 1.5, "kur": 0.01})
        Z = {str(y): v for y, v in T.zz.items()}
        ham = lambda A: {"y": {str(k): v for k, v in A.y.items()}, "x": {str(k): v for k, v in A.x.items()}}
        S = [{"faiz": 1.0}, {"faiz": 1.0, "kur": 0.0, "borsa": 0.0}, {"borsa": etken.log100(-20)}, {"kur": 5.0, "faiz": -2.0}] + [{k: r.uniform(-5, 5) for k in r.sample(["faiz", "kur", "borsa"], r.randint(1, 3))} for _ in range(30)]
        veri = {"data": {"es": [{"id": e.k, "p": int(e.puan), "sym": e.sym, "ad": e.ad} for e in T.es], "z": Z, "sek": [], "ana": {}, "olay": {}, "sd": T.sd}, "A": [ham(V), ham(D), X._asdict()], "S": S, "B": [[3.0, 1.0], [40.0, -5.0], [-0.4, 1.0]], "E": [[0.66, 1], [0.65, 1], [-0.7, 1], [0, 0]]}
        kod = f"""const N = await import('{paths.WEB.joinpath("js", "panels", "neolur.js").as_uri()}');
            const D = N.kur(V.data), f = e => e && [e.v, e.h, e.yil, e.ayni, N.belirsiz(e), ...N.yuzde(e)];
            process.stdout.write(JSON.stringify({{ s: V.S.map(s => {{ const m = N.hareket(D, s); return [V.A.map(a => f(N.sonuc(D, a, s, m))), Object.values(m).map(f)]; }}), b: V.B.map(b => N.tahvil(...b)), e: V.E.map(([v, h]) => N.belirsiz({{ v, h }})) }}));"""
        q = _node(self, kod, veri)
        py = lambda e: [e.v, e.h, e.yil, e.ayni, e.belirsiz, *e.yuzde()]
        for s, (a, m) in zip(S, q["s"]):
            M = etken.hareket(T, s)
            for x, y in list(zip(a, [py(etken.sonuc(T, A, s, M)) for A in (V, D, X)])) + list(zip(m, [py(M[e.k]) for e in T.es])):
                self.assertEqual(x[2:5], y[2:5], s)
                for i in (0, 1, 5, 6, 7):
                    self.assertAlmostEqual(x[i], y[i], delta=1e-7 * max(1.0, abs(y[i])), msg=(s, i))
        for (y, dy), x in zip(veri["B"], q["b"]):
            self.assertAlmostEqual(x, etken.tahvil(y, dy)[0], 9)
        self.assertEqual(q["e"], [etken.Etki(v, h, 0, 0).belirsiz for v, h in veri["E"]])

    def test_benzer(self):
        """Eşiği geçen üç dönem yoksa aynı yöndeki en sertler gelir ve bunu söyler; iki kaydırıcıda ikisinin de yönü tutmalı."""
        o = {"faiz": {"bas": 20120101, "ol": [0, 0, 2], "+": [[20130101, 20130701, 2.0, [2.0, 5, -4]], [20180101, 20180701, 1.5, [1.5, -1, 3]], [20220101, 20220701, 1.1, [1.1, 2, -8]], [20230101, 20230701, 0.6, [0.6, 1, 1]]], "-": []}, "borsa": {"bas": 20120101, "ol": [0, 0, 2], "+": [], "-": []}}
        data = {"es": [{"id": e.k, "p": int(e.puan), "sym": e.sym, "ad": e.ad} for e in ES], "z": {}, "sek": [], "ana": {}, "olay": o, "sd": {"faiz": 0.1, "kur": 1, "borsa": 2}}
        q = _node(self, f"""const N = await import('{paths.WEB.joinpath("js", "panels", "neolur.js").as_uri()}'); const D = N.kur(V.data);
            process.stdout.write(JSON.stringify(V.U.map(u => {{ const b = N.benzer(D, u); return b && [b.k, b.az, b.bulunan, b.d.map(d => d.v)]; }})));""", {"data": data, "U": [{"faiz": 1}, {"faiz": 1.2}, {"faiz": 1, "borsa": -10}, {"faiz": 0}]})
        self.assertEqual(q, [["faiz", 0, 3, [1.1, 1.5, 2.0]], ["faiz", 1, 2, [0.6, 1.1, 1.5, 2.0]], ["faiz", 1, 2, [1.1, 2.0]], None])


def _node(t, kod, veri):
    with tempfile.TemporaryDirectory() as d:
        yol = os.path.join(d, "t.mjs")
        with open(yol, "w", encoding="utf-8") as f:
            f.write("globalThis.document={querySelector(){return null},createElement(){return {}},addEventListener(){}};globalThis.addEventListener=()=>{};globalThis.localStorage={getItem(){return null},setItem(){}};globalThis.ResizeObserver=class{observe(){}};\n"
                    "import { readFileSync } from 'node:fs';const V=JSON.parse(readFileSync(0,'utf8'));\n" + kod)
        r = subprocess.run(["node", "--no-warnings", yol], input=json.dumps(veri), capture_output=True, encoding="utf-8", timeout=60)
    if r.returncode and ("Unexpected token 'export'" in r.stderr or "Cannot use import statement" in r.stderr):
        t.skipTest("node sürümü eski")
    t.assertEqual(r.returncode, 0, r.stderr[-2000:])
    return json.loads(r.stdout)


if __name__ == "__main__":
    unittest.main()

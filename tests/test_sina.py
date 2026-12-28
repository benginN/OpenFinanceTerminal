"""Taramanın geçmişte sınanması (EQBT), dondurulmuş listeler (DON), taramanın cümleleri ve uyarıları. Beklenen sayılar programın işlevlerinden değil ham tablolardan, elle hesaplanır."""
import datetime as dt
import json
import random
import unittest
from types import SimpleNamespace
from unittest import mock

from bt.core import cal, db, paths, tr
from bt.core.db import mdb, udb
from bt.core.errors import FetchError, NoData, UserError
from bt.fn import _olcut as O
from bt.fn import sinama as E
from bt.model import bars, borsa, ca, donuk, fin, inst, metrics, screen, sina, strat, surum
from tests import ornek

if not paths.DATA.name.startswith("bt-test-"):          # aşağıda tablolar boşaltılıyor; gerçek veride asla çalışmasın
    raise unittest.SkipTest("Testler yalnız geçici klasörde çalışır: python3 -m unittest tests.test_sina")
db.init()

AY = {3: 40, 6: 50, 9: 40, 12: 75}                       # dönem sonundan kaç gün sonra açıklanır


def hafta_ici(a, n):
    d, out = a, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(int(d.strftime("%Y%m%d")))
        d += dt.timedelta(days=1)
    return out


class Piyasa(unittest.TestCase):
    """Küçük borsa: 22 pay, 2018 Ocak - 2020 Haziran, 14 çeyrek tablo. Enflasyon muhasebesinden önceki yıllar: oranlar ham tablodan elle hesaplanabilir."""
    N, G = 22, hafta_ici(dt.date(2018, 1, 1), 640)

    @classmethod
    def setUpClass(cls):
        cls.temizle()
        r = random.Random(11)
        cls.kod = [f"P{i:02d}" for i in range(cls.N)]
        inst.upsert([{"kind": "EQ", "code": c, "name": "Pay " + c, "ccy": "TRY", "sector": "Ticaret" if i % 2 else "Teknoloji", "meta": {}} for i, c in enumerate(cls.kod)] + [{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        cls.pay = {c: (5 + i) * 1e6 for i, c in enumerate(cls.kod)}
        cls.fiyat, cls.bar = {}, {}
        for i, c in enumerate(cls.kod):
            x, xs = 10.0 + i, []
            for g in cls.G[:520 if i == 21 else None]:                                                                 # P21 520. günden sonra borsada yok
                x *= 1 + r.gauss(0.0003 * (i % 7 - 2), 0.018)
                xs.append((g, round(x * 1.004, 4), round(x * 0.996, 4), round(x, 4)))
            cls.bar[c], cls.fiyat[c] = xs, {q[0]: q[3] for q in xs}
        ps, p = [], 202003
        while len(ps) < 14:
            ps.append(p)
            p = p - 3 if p % 100 > 3 else (p // 100 - 1) * 100 + 12
        cls.tablo = {(c, p): dict(ornek._tablo(r, "XI_29", 6e4 * (i + 3), p % 100, 1.2 ** (-k / 4)), **{"2OA": cls.pay[c]}) for i, c in enumerate(cls.kod) for k, p in enumerate(ps)}
        son = lambda p: (dt.date(p // 100 + (p % 100 == 12), p % 100 % 12 + 1, 1) - dt.timedelta(days=1))
        cls.gun = {(c, p): int((son(p) + dt.timedelta(days=AY[p % 100] + i % 5 - 2)).strftime("%Y%m%d")) for i, c in enumerate(cls.kod) for p in ps}
        cls.ayin_sonu = [g for g, z in zip(cls.G, cls.G[1:]) if g // 100 != z // 100]

    @classmethod
    def tearDownClass(cls):
        cls.temizle()

    @staticmethod
    def temizle():
        for t in ("inst", "bars", "bist", "ca", "files", "yab", "fin", "fin_state", "kap", "kap_sym", "quotes"):
            mdb.ex(f"DELETE FROM {t}")
        mdb.ex("DELETE FROM kv")
        udb.ex("DELETE FROM donuk")
        for q in (ca, inst):
            q.clear()
        fin._mem.clear()
        strat._free()
        sina._bos()

    def kur(self, son=99999999, gun=None, ek=()):
        """Borsayı `son` gününe kadar bilinenlerle kurar: sonraki fiyat, tablo ve sermaye işlemi depoda hiç yoktur. ek: [(kod, gün, bedelsiz oranı)]"""
        for t in ("bars", "bist", "ca", "files", "fin", "kap", "kap_sym", "quotes", "kv"):
            mdb.ex(f"DELETE FROM {t}")
        gun, ek = gun or self.gun, [e for e in ek if e[1] <= son]
        G = [g for g in self.G if g <= son]
        mdb.many("INSERT INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,0)", [(g,) for g in G])
        for c in self.kod:
            i, bol = inst.iid("EQ:" + c), [(d, 1 + b) for k, d, b in ek if k == c]
            bk = lambda g: 1 / _carp(k for d, k in bol if d <= g)                                                     # bölünmeden sonra ham fiyat düşer
            mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(i, g, x * bk(g), h * bk(g), a * bk(g), x * bk(g), 1e5, 1e5 * x, ) for g, h, a, x in self.bar[c] if g <= son])
            mdb.many("INSERT INTO bist(inst,d,prev,flags) VALUES(?,?,NULL,'HOB')", [(i, g) for g, *_ in self.bar[c] if g <= son])
            n = self.pay[c]
            for d, k in bol:
                mdb.ex("INSERT INTO ca(code,d,typ,bonus,cap0,cap1,src) VALUES(?,?,'BEDELSIZ',?,?,?,'test')", c, d, k - 1, n, n * k)
                n *= k
            mdb.ex("INSERT INTO quotes(sym,px,ts,fetched,src,extra) VALUES(?,?,0,0,'test',?)", "EQ:" + c, self.bar[c][-1][3], json.dumps({"capital": n}))
        i = inst.iid("IDX:XU100")
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(i, g, 1000 * 1.0004 ** k) for k, g in enumerate(G)])
        no = 0
        for (c, p), v in self.tablo.items():
            if gun[c, p] <= son:
                no += 1
                mdb.ex("INSERT INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,'XI_29',?,?,1)", c, p, len(v), json.dumps(v))
                mdb.ex("INSERT INTO kap(idx,ts,d,title,subject,cls,codes,year,period) VALUES(?,?,?,?,'Finansal Rapor','FR',?,?,?)", no, tr.iso(gun[c, p]) + " 19:00:00", gun[c, p], c, c, p // 100, str(p % 100 // 3))
                mdb.ex("INSERT INTO kap_sym(code,idx) VALUES(?,?)", c, no)
        ca.clear()
        fin._mem.clear()
        strat._free()
        sina._bos()
        surum.refresh()
        with mock.patch.object(sina.series, "cpi_daily", side_effect=UserError("yok")):
            sina.kur()
            g = sina.yukle()
        self.assertIsNotNone(g)
        return g, strat.cross()

    def fk(self, c, d, gun=None):
        """F/K, ham tablodan: o gün açıklanmış son tablonun on iki aylık kârı"""
        gun, z = gun or self.gun, lambda p: self.tablo.get((c, p), {}).get("3Z")
        p = max((p for (k, p), g in gun.items() if k == c and g <= d), default=0)
        if not p:
            return None
        y = p if p % 100 == 12 else p - 100
        net = z(p) if p % 100 == 12 else None if None in (z(p), z(y // 100 * 100 + 12), z(y)) else z(p) + z(y // 100 * 100 + 12) - z(y)
        return self.fiyat[c][d] * self.pay[c] / net if net and net > 0 else None

    def test_tablo_elle(self):
        """F/K ham tablodan elle hesaplananla aynı; seçim günü açıklanan rapor bilinir (alım ertesi gündür), ertesi gün açıklanan bilinmez."""
        g, _ = self.kur()
        self.assertEqual(g.d, [d for d in self.ayin_sonu if self.G.index(d) >= sina.ILK])
        n = 0
        for k, d in enumerate(g.d):
            self.assertEqual("P21" in g.yer[k], self.G.index(d) < 520)                                                # borsadan çıkan pay, çıkana kadar listede
            for c, j in g.yer[k].items():
                x = self.fk(c, d)
                if x is not None and x < 1000:
                    n += 1
                    self.assertAlmostEqual(g.deger("fk")[k][j] / x, 1, 3, (c, d))
        self.assertGreater(n, 300)

    def test_gelecek_gorulmez(self):
        """Bir günden sonraki her şey (fiyat, tablo, bölünme) depodan silinince o güne kadarki tablo aynı kalır."""
        ek = [("P03", self.G[600], 1.0), ("P07", self.G[300], 0.5)]
        sinir = next(g for g in self.G if g // 100 == 201911)                                                          # son seçimin ertesi günü; üçüncü çeyrek bitti, tablosu daha açıklanmadı
        tam, _ = self.kur(ek=ek)
        A = {f: tam.deger(f) for f in ("fk", "pddd", "roe", "g_net", "mcap", "px", "y1", "rs3", "hi52", "vol60", "beta", "val20", "rsi", "s_deger", "s_kalite", "score")}
        kisa, _ = self.kur(son=sinir, ek=ek)
        self.assertGreater(len(kisa.d), 10)
        self.assertEqual(kisa.d, tam.d[:len(kisa.d)])
        dolu = 0
        for f, v in A.items():
            for k in range(len(kisa.d)):
                self.assertEqual(kisa.kodlar[k], tam.kodlar[k])
                for c, a, b in zip(kisa.kodlar[k], kisa.deger(f)[k], v[k]):
                    self.assertEqual(a is None, b is None, (f, c, kisa.d[k]))
                    if a is not None:
                        dolu += 1
                        self.assertAlmostEqual(a, b, delta=2e-4 * max(1, abs(b)), msg=(f, c, kisa.d[k]))
        self.assertGreater(dolu, 2000)

    def test_rapor_bir_gun_gecikirse(self):
        """Seçim günü açıklanan rapor ertesi güne kayınca yalnız o ayın değeri değişir; geriye sızmaz, sonraki aylar aynı kalır."""
        d = next(x for x in self.ayin_sonu if x // 100 == 201910)
        gun = {**self.gun, ("P05", 201909): d}
        a, xa = self.kur(gun=gun)
        ger = lambda g, x: sina.sina(g, x, sina.olcutler("fk>0"), "A", 3, "fk", 0.0)
        A, eski = a.deger("fk"), ger(a, xa)
        gec = {**gun, ("P05", 201909): self.G[self.G.index(d) + 1]}
        b, xb = self.kur(gun=gec)
        fark = [(b.d[k], c) for k in range(len(b.d)) for c, p, q in zip(b.kodlar[k], A[k], b.deger("fk")[k]) if p != q]
        self.assertEqual(fark, [(d, "P05")])
        k = b.d.index(d)
        self.assertAlmostEqual(A[k][a.yer[k]["P05"]] / self.fk("P05", d, gun), 1, 3)
        self.assertAlmostEqual(b.deger("fk")[k][b.yer[k]["P05"]] / self.fk("P05", d, gec), 1, 3)                       # eski dönemin tablosu
        yeni = ger(b, xb)
        self.assertEqual([p.k for p in eski.ds], [p.k for p in yeni.ds])
        for n, p in enumerate(eski.ds):
            if p.k != k:
                self.assertEqual((eski.sec[n], eski.net[n]), (yeni.sec[n], yeni.net[n]))

    def test_motor_elle(self):
        """“F/K en düşük 5, her ay”: seçim, getiri, maliyet ve toplam, motordan bağımsız kısa bir hesapla aynı."""
        g, x = self.kur()
        s = sina.sina(g, x, sina.olcutler("fk>0"), "A", 5, "fk", 0.002)
        G, ds = self.G, [d for d in self.ayin_sonu if self.G.index(d) >= sina.ILK]
        eq, old, n = 1.0, {}, 0
        for q, d in enumerate(ds):
            a = G[G.index(d) + 1]
            z = G[G.index(ds[q + 1]) + 1] if q + 1 < len(ds) else G[-1]
            if z <= a:
                continue
            ucuz = sorted((self.fk(c, d), c) for c in self.kod if d in self.fiyat[c] and a in self.fiyat[c] and self.fk(c, d))[:5]
            js = [c for _, c in ucuz]
            r = {c: self.fiyat[c][max(k for k in self.fiyat[c] if k <= z)] / self.fiyat[c][a] - 1 for c in js}
            w = {c: 1 / len(js) for c in js}
            tur = sum(abs(w.get(c, 0) - old.get(c, 0)) for c in {**w, **old})
            net = (1 - 0.002 * tur) * (1 + sum(r.values()) / len(js)) - 1
            self.assertEqual(sorted(g.kodlar[s.ds[n].k][j] for j in s.sec[n]), sorted(js), d)
            self.assertAlmostEqual(s.net[n], net, 6)
            tot = sum((1 + v) / len(js) for v in r.values())
            old, eq, n = {c: (1 + v) / len(js) / tot for c, v in r.items()}, eq * (1 + net), n + 1
        self.assertEqual(n, len(s.ds))
        self.assertAlmostEqual(s.eq[-1], eq, 5)
        self.assertEqual((s.d[0], s.d[-1]), (G[G.index(ds[0]) + 1], G[-1]))
        self.assertAlmostEqual(s.ix[-1], 1.0004 ** (G.index(s.d[-1]) - G.index(s.d[0])), 6)                             # temettü yoksa endeksin kendisi
        self.assertLessEqual({q["k"] for q in s.sinav}, {"deneme", "fark", "son", "komsu", "iki", "rast"})
        # yılların çarpımı toplamı verir
        k = 1.0
        for y in sina.yillar(s):
            k *= 1 + y["r"] / 100
        self.assertAlmostEqual(k, s.eq[-1], 6)

    def test_kisa_gecmis(self):
        g, x = self.kur()
        with self.assertRaises(NoData):
            sina.sina(g, x, sina.olcutler("fk>0"), "C", since=self.G[-90])                                             # iki dönemle hüküm verilmez
        with self.assertRaises(NoData):
            sina.sina(g, x, sina.olcutler("fk>99999"), "A")

    def test_ekran(self):
        """Bütün yol: saklanan özet, hüküm, tablolar, tek günün listesi, bulunamayan gün."""
        self.kur()
        y = E._yer(borsa.need("TR"), "")
        z = E._hesap(y, "fk>0 & roe>5", "A", 0, "", "0", 0.002)
        json.dumps(z)
        with mock.patch.object(E, "_simdi", lambda *a: None):
            out = [b for b in E._tam(None, y, "fk>0 & roe>5", "fk>0 & roe>5", sina.olcutler("fk>0 & roe>5"), z, "A", 0.002, {"t": "x"}, {"per": "A"}) if b]
        self.assertIn("Bu taramayı her ay yenileseydin yılda", str(out[0]))
        self.assertIn("güvenilirlik sınamasından", str(out[0]))
        d = z["don"][3]["d"]
        gun = E._gun(None, y, "fk>0 & roe>5", sina.olcutler("fk>0 & roe>5"), z, sina.yukle(), d, {"per": "A"})
        self.assertEqual(len(gun[1]["rows"]), len(z["don"][3]["h"]))
        with self.assertRaises(UserError):
            E._gun(None, y, "fk>0", sina.olcutler("fk>0"), z, sina.yukle(), 20200101, {})

    def test_ayni_sirket_iki_kez(self):
        """Şirketin ikinci pay grubu tabloda durur ama seçilmez, havuza da girmez."""
        with mock.patch.object(inst, "main_class", lambda c: "P01" if c == "P02" else c):
            g, x = self.kur()
            ds = sina.donemler(g, x, "A")
            self.assertTrue(all(p.r[g.yer[p.k]["P02"]] is None and g.yer[p.k]["P02"] not in p.havuz for p in ds))
            s = sina.sina(g, x, sina.olcutler("px>0"), "A")
            self.assertTrue(all("P02" not in [g.kodlar[p.k][j] for j in js] for p, js in zip(s.ds, s.sec)))

    def test_eksi_sermaye(self):
        """Kaynakta eksi yazan eski sermaye boş sayılır: “en ucuz hisse” diye seçilmez."""
        self.kur()
        mdb.ex("INSERT INTO ca(code,d,typ,cap0,cap1,factor,src) VALUES('P04',?,'BEDELLI',-5e6,9e6,1,'test')", self.G[500])
        ca.clear()
        fin._mem.clear()
        with mock.patch.object(sina.series, "cpi_daily", side_effect=UserError("yok")):
            sina.kur()
            g = sina.yukle()
        for k, d in enumerate(g.d):
            j = g.yer[k]["P04"]
            self.assertEqual(g.deger("mcap")[k][j] is None, self.G.index(d) < 500)
            self.assertEqual(g.deger("fk")[k][j] is None, self.G.index(d) < 500)


def _carp(xs):
    k = 1.0
    for x in xs:
        k *= x
    return k


class Kesit(unittest.TestCase):
    """Sütun sütun çalışan süzgeç, EQS'nin hisse hisse çalışanıyla aynı sonucu verir."""

    def test_evrenle_ayni(self):
        r = random.Random(3)
        kod = [f"K{i:03d}" for i in range(120)]
        sek = ["Ticaret", "Teknoloji", "Bankacılık"]
        alan = ("fk", "pddd", "roe", "mcap", "rs3", "sma200", "vol250", "dy", "nd")
        rows = {c: dict({f: None if r.random() < 0.2 else round(r.gauss(5, 12), 3) for f in alan}, sector=r.choice(sek), ind="Yazılım" if r.random() < 0.4 else "Perakende", sz=1) for c in kod}
        uye = {"XU100": {c for c in kod if r.random() < 0.4}, "XU030": set(kod[:20])}
        W = screen.Universe(rows, {c: c for c in kod}, uye)
        K = screen.Kesit(kod, lambda f: [rows[c].get(f) for c in kod], {"sektor": [rows[c]["sector"] for c in kod], "kol": [rows[c]["ind"] for c in kod]}, {x: [c in s for c in kod] for x, s in uye.items()}, [True] * len(kod))
        for q in ("fk<8", "fk>0 & fk<8", "5<fk<10", "fk<0.7*sek(fk)", "roe>sek(roe)", "sira(vol250)<25", "sira(roe)>=80 | dy>5", "!(fk<8)", "!(fk<8 & roe>3)", "sektor=Bankacılık", "sektor!=Ticaret & roe>5", "kol=yazılım",
                  "endeks=XU100 & fk<8", "endeks!=XU030", "mcap/nd>2", "fk*pddd<30 | rs3>9", "nd=0", "fk!=3", "roe-roe>=0", "(fk<4 | pddd<2) & sma200>0", "sira(fk)<50 & sira(roe)>50"):
            t = screen.parse(q)[0]
            self.assertEqual([W.ok(t, c) for c in kod], list(K.ok(t)), q)

    def test_metin_sayi_degil(self):
        K = screen.Kesit(["A"], lambda f: [1.0], {"sektor": ["X"], "kol": ["Y"]}, {}, [True])
        with self.assertRaises(UserError):
            K.num(("text", "sektor"))


class Parcalar(unittest.TestCase):
    def test_engel(self):
        neden = lambda q, dunya=False: [a for a, _ in sina.engel(sina.olcutler(q), dunya)]
        self.assertEqual(neden("fk<8 & roe>15 & endeks=XU100 & s_deger>70 & sektor=Bankacılık"), [])
        self.assertEqual(neden("fk<8 & tp_up>20 & yab_m>1"), ["tp_up>20", "yab_m>1"])
        self.assertEqual(neden("kod=THYAO & fk<8"), ["kod=THYAO"])
        self.assertEqual(neden("endeks=XBANK & fk<8"), ["endeks=XBANK"])
        # dünyada yalnız fiyata bakan ölçüt sınanır; bugünkü tablo geçmişe taşınmaz
        self.assertEqual(neden("rs3>5 & hi52>-10 & sektor=Teknoloji & beta<1", True), [])
        self.assertEqual(neden("fk<12 & rs3>5 & mcap>1mr & val20>5mn", True), ["fk<12", "mcap>1mr", "val20>5mn"])
        self.assertTrue(all(w for _, w in sina.engel(sina.olcutler("fk<8 & kod=X & tp>0"), True)))

    def test_net(self):
        """İki dönem, elle: %50-50 alınır; ilk dönem A ikiye katlanır, sonra yalnız B tutulur."""
        P = lambda r: sina.Donem(0, 0, 1, 2, [0, 1], r, True)
        ds = [P([1.0, 0.0]), P([0.0, 0.10])]
        out, turn = sina.net(ds, lambda p, j: "AB"[j], [[0, 1], [1]], [0, 0], 0.01)
        self.assertAlmostEqual(out[0], (1 - 0.01 * 1) * 1.5 - 1)                                                       # alımın maliyeti: tutarın tamamı
        self.assertAlmostEqual(out[1], (1 - 0.01 * (2 / 3 + 2 / 3)) * 1.10 - 1)                                        # A üçte iki ağırlıktan sıfıra, B üçte birden bire
        self.assertAlmostEqual(turn[1], 2 / 3)
        out, _ = sina.net(ds, lambda p, j: "AB"[j], [[], []], [0.02, 0.03], 0.01)                                      # liste boşsa para faizde
        self.assertEqual([round(v, 6) for v in out], [0.02, 0.03])

    def test_komsular(self):
        """Eşikler %20 oynar, sıfır eşik oynamaz, yüzdelik sırada 7 puan."""
        q = sina.komsular(sina.olcutler("fk<10 & roe>0 & sira(vol250)<25"))
        self.assertEqual([(m, t[3][1]) for m, t in q], [(0, 8.0), (0, 12.0), (2, 18.0), (2, 32.0)])

    def test_rastgele_ayni(self):
        ds = [sina.Donem(0, 0, 1, 2, list(range(30)), [i / 100 for i in range(30)], True)] * 4
        a = sina.rastgele([p.havuz for p in ds], ds, [[1, 2, 3]] * 4, [0] * 4)
        self.assertEqual(a, sina.rastgele([p.havuz for p in ds], ds, [[1, 2, 3]] * 4, [0] * 4))
        self.assertEqual((len(a), a), (sina.RASTGELE, sorted(a)))
        self.assertTrue(1.01 ** 4 < a[0] and a[-1] < 1.29 ** 4)

    def test_kilitli_gun(self):
        """Tavanda kilitli kalan alınamaz, elde olan satılabilir; tabanda kilitli tam tersi; işlem görmeyen ikisi de değil."""
        q = lambda c, h=None, a=None: SimpleNamespace(raw=[10.0, c], C=[10.0, c], H=[10.0, h or c], L=[10.0, a or c])
        x = SimpleNamespace(n=2, days=[20240104, 20240105])
        self.assertEqual([sina._islem(x, z, 0) for z in (q(11.0), q(9.0), q(11.0, 11.0, 10.5), q(10.2), q(None))], [2, 1, 3, 3, 0])

    def test_satilamayan_kalir(self):
        """Ölçütü artık geçmeyen ama ertesi gün tabanda kilitli hisse elde kalır; alınamayan yeni hisse listeye girmez; değeri bilinmeyen dönemde liste değişmez."""
        kod = ["A", "B", "C"]
        g = SimpleNamespace(yer=[{c: j for j, c in enumerate(kod)}] * 4, kodlar=[kod] * 4, al=[[3, 3, 3], [1, 3, 2], [3, 3, 3], [3, 3, 3]])
        ds = [sina.Donem(k, k, k + 1, k + 2, [0, 1, 2], [0.0, 0.0, 0.0], True) for k in range(4)]
        T = object.__new__(sina.Tarama)
        T.g, T.ds, T.en, T.sira, T.dolu = g, ds, 0, "", [True, True, True, False]
        self.assertEqual(T.sec([[[True, True, False], [False, True, True], [False, True, True], [True, True, True]]]), [[0, 1], [1, 0], [1, 2], [1, 2]])

    def test_yasal_gun(self):
        """Yayım günü bilinmeyen rapor yasal son günden önce kullanılmaz; 2023 yıl sonu ve 2024'ün ilk iki ara dönemi SPK'nın ek süresiyle."""
        for p, g in ((202312, 20240310), (202403, 20240510), (202406, 20240814)):
            self.assertGreater(metrics.known(p), g)
            self.assertLess(metrics.known(p, 0, "UFRS"), metrics.known(p))                                             # bankaya ek süre yoktu
            self.assertGreaterEqual(metrics.known(p), metrics.available(p))
        self.assertEqual(metrics.known(202303), metrics.available(202303))


class Dunya(unittest.TestCase):
    """Dünya endekslerinde uydurma sınama yapılmaz: yalnız fiyat, bugünkü üyeler, görünür uyarı; endeksin geçmişi yoksa adı da yazılmaz."""

    def test_endeks_yoksa_adi_yok(self):
        d = hafta_ici(dt.date(2026, 1, 1), 40)
        z = {"d": d, "c": {"AAA": [10 + i for i in range(40)], "BBB": [None] * 5 + [20.0] * 35}}
        x = sina.Dis(z, {})
        self.assertFalse(x.endeksli)
        self.assertAlmostEqual(x.M[1], 1.1)                                                                            # o gün yalnız AAA var
        self.assertAlmostEqual(x.M[6] / x.M[5], 1 + (16 / 15 - 1) / 2)                                                 # üyelerin ortalaması
        self.assertEqual((x.a["BBB"], x.member("X", "BBB", 4), x.member("X", "BBB", 5)), (5, False, True))
        y = sina.Dis(z, {g: 100.0 + i for i, g in enumerate(d)})
        self.assertEqual((y.endeksli, y.M[39]), (True, 139.0))
        self.assertFalse(sina.Dis(z, {g: 100.0 for g in d[30:]}).endeksli)                                             # geçmişi kısa endeks bütün döneme yayılmaz

    def test_uzun_endeks_duzeyi(self):
        """İki kaynağın düzeyi ayrıysa eskisi yeniye uydurulur; kaynak yanıt vermezse eldeki kısa geçmiş uzunmuş gibi verilmez."""
        ds = hafta_ici(dt.date(2016, 1, 1), 2600)
        t = [int(dt.datetime(g // 10000, g // 100 % 100, g % 100, 12, tzinfo=dt.timezone.utc).timestamp()) for g in ds]
        kisa = {"d": ds[-100:], "c": [2000.0 + i for i in range(100)]}
        b = borsa.need("DE")
        with mock.patch.object(inst, "get", lambda s: {"sym": s, "code": "DAX", "kind": "W", "meta": {"src": "CNBC:.GDAXI"}}), mock.patch.object(bars, "hist", lambda *a, **k: kisa), mock.patch.object(bars, "source", lambda r: "cnbc"):
            with mock.patch.object(sina.yahoo, "spark", lambda ys, r: {ys[0]: {"t": t, "c": [100.0] * 2500 + [200.0 + i / 10 for i in range(100)]}}):
                E_ = sina._endeks("W:DAX", b, ds[0], {})
            self.assertEqual((E_[ds[-1]], round(E_[ds[0]], 6)), (2099.0, 1000.0))
            with mock.patch.object(sina.yahoo, "spark", side_effect=FetchError("block", "yok")):
                self.assertEqual(sina._endeks("W:DAX", b, ds[0], {}), {})

    def test_bolunme_eski_gecmisi_duzeltir(self):
        old = {20260105: 100.0, 20260106: 102.0}
        with mock.patch.object(sina.yurtdisi, "closes", lambda s: ([20260105, 20260106, 20260107], [50.0, 51.0, 52.0])):
            sina._ekle(old, "US:X")
        self.assertEqual({d: round(c, 6) for d, c in old.items()}, {20260105: 50.0, 20260106: 51.0, 20260107: 52.0})

    def test_sinama_ve_ekran(self):
        """Uçtan uca, ağ yerine uydurma fiyatlarla: kıyas üyelerin hepsidir, uyarı ekrandadır, endeks çizilmez."""
        r, ds, b = random.Random(9), hafta_ici(dt.date(2023, 1, 2), 900), borsa.need("DE")
        fiy = {}
        for i in range(16):
            x, q = 50.0 + i, {}
            for g in ds:
                x *= 1 + r.gauss(0.0004 * (i % 5 - 1), 0.015)
                q[g] = round(x, 4)
            fiy[f"D{i:02d}.DE"] = q
        rs = {c: {"sym": "INT:" + c, "code": c, "kind": "INT", "grp": "DE", "name": c, "ccy": "EUR", "meta": {}} for c in fiy}
        h = sina.Havuz("DENEME", "Deneme 16", "", b, rs)
        with mock.patch.object(sina, "havuz", lambda id: h), mock.patch.object(sina, "_indir", lambda q, tick: {c: dict(fiy[c]) for c in q}), mock.patch.object(sina.yurtdisi, "closes", lambda s: ([], [])), mock.patch.object(sina.yurtdisi, "snap", lambda m: (0, {})):
            sina.dunya_kur("DENEME")
            y = E.Yer(b, "DENEME", "Deneme 16", "Deneme 16", "Deneme 16")
            z = E._hesap(y, "rs3>0", "A", 0, "", "0", 0.002)
            self.assertFalse(z["endeksli"])
            self.assertAlmostEqual(z["fark"], z["M"]["liste"]["cagr"] - z["M"]["hep"]["cagr"], 9)
            with mock.patch.object(E, "_simdi", lambda *a: None):
                out = [q for q in E._tam(None, y, "rs3>0", "rs3>0", sina.olcutler("rs3>0"), z, "A", 0.002, {"t": "x"}, {}) if q]
        self.assertIn("aynı üyelerin hepsi yılda", str(out[0]))
        self.assertIn("Bugün ayakta kalanlarla yapıldı, sonuç olduğundan iyi görünür", str(out[1]))
        cizgi = next(q for q in out if q.get("t") == "line")
        self.assertNotIn("Deneme 16", [s["name"] for s in cizgi["series"]])
        g, x, _ = sina.dunya("DENEME")
        k = 5
        i = x.pos[g.d[k]]
        for c, j in g.yer[k].items():                                                                                  # son 250 günün en yükseğine uzaklık, elle
            t = [fiy[c][d] for d in ds[i - 249:i + 1]]
            self.assertAlmostEqual(g.deger("hi52")[k][j], (t[-1] / max(t) - 1) * 100, 2)
        mdb.ex("DELETE FROM kv WHERE k LIKE 'sina:%'")
        sina._d.clear()


class Hukum(unittest.TestCase):
    """EQBT'nin hüküm cümlesi: ne getirdi, fark ölçütlerden mi, rastlantı olabilir mi."""
    TR = E._yer(borsa.need("TR"), "")

    def z(self, a, i, h, k, n=6):
        return {"M": {"liste": {"cagr": a}, "endeks": {"cagr": i}, "hep": {"cagr": h}}, "sinav": [{"ok": q < k} for q in range(n)]}

    def test_borsa_istanbul(self):
        for a, i, h, k, var, yok, ton in ((43.3, 33.5, 44.6, 3, "fark ölçütlerden gelmiyor", "gelecek için", "info"), (43.3, 33.5, 35.0, 3, "sonuç rastlantı olabilir", "ölçütlerden gelmiyor", "info"),
                                          (43.3, 33.5, 35.0, 5, "gelecek için söz de değil", "rastlantı olabilir", "good"), (20.0, 33.5, 30.0, 1, "Ölçütler geçmişte işe yaramamış", "rastlantı", "warn"),
                                          (34.0, 33.5, 30.0, 4, "Arada fark yok denebilir", "rastlantı", "info"), (43.3, 33.5, 44.6, 6, "fark ölçütlerden gelmiyor", "sonuç rastlantı olabilir", "good")):
            s, t = E._hukum_eqbt(self.z(a, i, h, k), self.TR, "C")
            self.assertIn(var, s)
            self.assertNotIn(yok, s)
            self.assertIn(f"6 güvenilirlik sınamasından {k} tanesini geçti", s)
            if (a, k) != (43.3, 6):
                self.assertEqual(t, ton, s)
        self.assertIn("her ay yenileseydin", E._hukum_eqbt(self.z(40, 30, 20, 3), self.TR, "A")[0])

    def test_dunya_uyelerle_kiyaslanir(self):
        y = E.Yer(borsa.need("DE"), "DAX", "DAX", "DAX", "DAX")
        s, _ = E._hukum_eqbt(self.z(12.0, 5.0, 14.0, 4), y, "C")
        self.assertIn("aynı üyelerin hepsi yılda %14,0 getirdi", s)
        self.assertIn("Seçmek geçmişte işe yaramamış", s)                                                              # endeksi geçse de
        self.assertNotIn("DAX", s)

    def test_tavsiye_dili_yok(self):
        import inspect
        s = tr.fold(inspect.getsource(E) + inspect.getsource(O))
        for x in ("tavsiye", "almalisin", "satmalisin", "firsat", "kazandirir", "garanti", "yapay zeka"):
            self.assertNotIn(x, s)


class Cumle(unittest.TestCase):
    """Ölçüt formül değil cümle olarak görünür."""

    def test_cumleler(self):
        for q, a, s in (("fk<12", "Düşük çarpan", "F/K 12'nin altında"), ("roe>15", "Kârlı", "ROE %15'in üstünde"), ("fk>0", "Kâr ediyor", "Son bir yılı kârda"), ("5<fk<10", "Düşük çarpan", "F/K: 5 ile 10 arasında"),
                        ("fk<0.7*sek(fk)", "Düşük çarpan", "F/K sektör medyanından en az %30 düşük"), ("sira(vol250)<25", "Sakin", None), ("sma200>0", "Yükselen eğilimde", "200 günlük ortalamasının üstünde"),
                        ("hi52>-10", "Zirvesine yakın", "52 hafta zirvesine en çok %10 uzak"), ("sektor=Bankacılık", "", "Sektör: Bankacılık"), ("rs3>5", "Endeksten güçlü", "3 ayda endeksinden en az %5 iyi")):
            x = O.cumle(q)
            self.assertEqual(x[0], a, q)
            if s:
                self.assertEqual(x[1], s, q)
        self.assertEqual(O.cumle("fk*pddd<20")[0], "")                                                                 # kalıba uymayan formülüyle yazılır
        self.assertIn("22", O.cumle("fk*pddd<22")[1])

    def test_dikkat(self):
        """Ucuz ve kârlı görünen hissenin aldatıcı yanı yazılır: K+S'in 2,49'luk F/K'si, %98 düşmüş hisse."""
        kisa = lambda x, **k: [a for a, _ in O.dikkat(x, **k)]
        self.assertEqual(kisa({"y1": -98, "g_net": 10, "g_ebitda": 5}), ["Bir yılda çakıldı"])
        self.assertEqual(kisa({"y1": -69}), [])
        self.assertEqual(kisa({"g_net": 250, "g_ebitda": -3}), ["Kâr tek seferlik olabilir"])
        self.assertEqual(kisa({"g_net": 250, "g_ebitda": 40}), [])                                                     # faaliyet kârı da artmış
        self.assertEqual(kisa({"nm": 60, "gm": 20}), ["Kâr tek seferlik olabilir"])
        self.assertEqual(kisa({"nm": 8, "ebitdam": -4}), ["Kâr asıl işten değil"])
        self.assertEqual(kisa({"period": 202606}, son=202609), ["Tablosu eski"])
        self.assertEqual(kisa({"val20": 1e6}), ["Az işlem görüyor"])
        self.assertEqual(kisa({"y1": None, "g_net": None, "val20": None, "period": None}, son=202609), [])

    def test_sebep(self):
        """Yalnız kötüyü eleyen ölçüt “neden burada”ya girmez."""
        self.assertEqual(O.sebep("fk>0 & fk<12 & roe>15 & y1>-50"), ["fk", "roe"])
        self.assertEqual(O.sebep("fk>0 & y1>-50"), [])


class Dondur(unittest.TestCase):
    """Donmuş liste: seçildiği günün fiyatı saklanır, sonrası temettü ve bölünmeyle düzeltilerek izlenir."""
    G = hafta_ici(dt.date(2026, 9, 1), 80)

    def setUp(self):
        Piyasa.temizle()
        inst.upsert([{"kind": "EQ", "code": c, "name": c, "ccy": "TRY"} for c in ("AAA", "BBB", "CCC", "DDD")] + [{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        self.k = 40
        self.bas(0, self.k)

    def tearDown(self):
        Piyasa.temizle()

    def bas(self, a, z, bol=1.0):
        """a..z günleri: AAA günde %1 artar, BBB sabit, CCC günde %1 düşer, endeks %0,2 artar. bol: AAA'nın o günlerdeki ham fiyatı bölünmüştür."""
        for c, f in (("AAA", lambda i: 10 * 1.01 ** i / bol), ("BBB", lambda i: 20.0), ("CCC", lambda i: 30 * 0.99 ** i)):
            mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,1000,1000,1)", [(inst.iid("EQ:" + c), g, f(i), f(i), f(i), f(i)) for i, g in enumerate(self.G[a:z], a)])
            mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,ts,fetched,src,extra) VALUES(?,?,?,?,'test',?)", "EQ:" + c, f(z - 1), self.an(z - 1), self.an(z - 1), json.dumps({"capital": 1e6}))
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(inst.iid("IDX:XU100"), g, 1000 * 1.002 ** i) for i, g in enumerate(self.G[a:z], a)])
        mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,ts,fetched,src,extra) VALUES('IDX:XU100',?,?,?,'test','{}')", 1000 * 1.002 ** (z - 1), self.an(z - 1), self.an(z - 1))
        ca.clear()

    def an(self, i):
        return dt.datetime.combine(tr.to_date(self.G[i]), dt.time(18, 15), cal.TZ).timestamp()

    def saat(self, i):
        return mock.patch.object(cal, "now", lambda: dt.datetime.fromtimestamp(self.an(i) + 3600, cal.TZ))

    def test_dondur_ve_izle(self):
        with self.saat(self.k - 1):
            no, yok = donuk.yeni("Deneme", ["AAA", "BBB", "CCC", "AAA", "DDD", "ZZZZ"], {"q": "fk<8", "m": "TR", "u": ""})
            self.assertEqual(sorted(yok), ["DDD", "ZZZZ"])                                                             # fiyatı olmayan ve tanınmayan söylenir, alınmaz
            z = donuk.izle(donuk.al(no))
            self.assertEqual((z.seans, [s.r for s in z.satir]), (0, [0.0, 0.0, 0.0]))                                  # daha seans geçmedi: getiri yok
            with self.assertRaises(UserError):
                donuk.yeni("Deneme", ["AAA"])                                                                          # aynı ad
            self.assertEqual(donuk.ad("Deneme"), "Deneme 2")
        # 20 seans sonra; arada AAA %100 bedelsiz vermiş, BBB 2 TL temettü dağıtmış
        self.bas(self.k, self.k + 10)
        mdb.ex("INSERT INTO ca(code,d,typ,bonus,cap0,cap1,src) VALUES('AAA',?,'BEDELSIZ',1,1e6,2e6,'test')", self.G[self.k + 10])
        mdb.ex("INSERT INTO ca(code,d,typ,cash,src) VALUES('BBB',?,'TEMETTU',2,'test')", self.G[self.k + 5])
        self.bas(self.k + 10, self.k + 20, 2.0)
        with self.saat(self.k + 19):
            z = donuk.izle(donuk.al(no))
            r = {s.sym: s.r for s in z.satir}
            self.assertAlmostEqual(r["EQ:AAA"], (1.01 ** 20 - 1) * 100, 4)                                             # bölünme getiriyi bozmaz
            self.assertAlmostEqual(r["EQ:BBB"], (20 / 18 - 1) * 100, 4)                                                # temettü getiriye girer
            self.assertAlmostEqual(r["EQ:CCC"], (0.99 ** 20 - 1) * 100, 4)
            self.assertAlmostEqual(z.r, sum(r.values()) / 3, 6)
            self.assertAlmostEqual(z.e, (1.002 ** 20 - 1) * 100, 4)
            self.assertEqual((z.seans, z.gecen, z.idx, len(z.v)), (20, 2, "BIST 100", 21))
            self.assertAlmostEqual(z.v[-1], 100 + z.r, 6)
            s = E._hukum(donuk.al(no), z)
            self.assertIn("3 hissenin 2 tanesi endeksi geçti", s)
            self.assertIn("rastlantı olabilir", s)

    def test_listeden_cikan_kalir(self):
        """Borsadan çıkan hisse listede son fiyatıyla kalır; liste geriye dönük güzelleşmez."""
        with self.saat(self.k - 1):
            no, _ = donuk.yeni("Kalan", ["AAA", "CCC"])
        self.bas(self.k, self.k + 10)
        i = inst.iid("EQ:CCC")
        mdb.ex("DELETE FROM bars WHERE inst=? AND d>?", i, self.G[self.k + 3])
        mdb.ex("DELETE FROM quotes WHERE sym='EQ:CCC'")
        with self.saat(self.k + 9):
            z = donuk.izle(donuk.al(no))
        c = next(s for s in z.satir if s.sym == "EQ:CCC")
        self.assertAlmostEqual(c.r, (0.99 ** 4 - 1) * 100, 4)
        self.assertEqual((len(z.satir), c.son), (2, self.G[self.k + 3]))

    def test_hukum(self):
        x = {"d": tr.ymd(cal.now().date() - dt.timedelta(days=42))}
        S = [donuk.Satir(f"EQ:A{i}", 1, "TRY", x["d"], 6.0, 3.0, 0, False) for i in range(20)]
        iz = lambda seans, t, r=6.0, e=3.0: donuk.Iz(S, [1, 2], [100, 106], [100, 103], r, e, "BIST 100", 13, seans, t)
        s = E._hukum(x, iz(30, 1.0))
        self.assertEqual(s, "42 gün önce dondurdun: liste +%6,0, BIST 100 +%3,0. 20 hissenin 13 tanesi endeksi geçti. Hisseler birbirinden çok ayrıştığı için bu fark rastlantı olabilir.")
        self.assertIn("fark belirgin", E._hukum(x, iz(30, 2.1)))
        self.assertIn("çoğunlukla gürültüdür", E._hukum(x, iz(19, 9.0)))                                               # bir ay dolmadan belirgin denmez
        self.assertIn("borsa açılmadı", E._hukum(x, iz(0, None)))
        self.assertIn("elde yok", E._hukum(x, iz(30, None, 6.0, None)))

    def test_tasima(self):
        """Dışa aktarılan listeler başka kurulumda aynen durur; ikinci kez alınınca yinelenmez, bozuk kayıt atlanır."""
        with self.saat(self.k - 1):
            donuk.yeni("Bir", ["AAA", "BBB"], {"q": "fk<8", "m": "TR"})
            donuk.yeni("İki", ["CCC"])
        x = json.loads(json.dumps(donuk.disari()))
        self.assertEqual(donuk.iceri(x), 0)
        udb.ex("DELETE FROM donuk")
        self.assertEqual(donuk.iceri(x + [{"name": "Bozuk"}, {"name": "", "d": 20260901, "at": 1, "items": [["EQ:AAA", 1, "TRY", 20260901, 20260901, 1]]}, 7]), 2)
        self.assertEqual([{k: v for k, v in q.items() if k != "id"} for q in donuk.hepsi()], x)
        self.assertEqual((donuk.iceri(None), donuk.iceri("abc")), (0, 0))

    def test_ayar_dosyasi(self):
        from bt.fn import ayar
        with self.saat(self.k - 1):
            donuk.yeni("Taşınan", ["AAA"])
        f = json.loads(json.dumps(ayar.export({})["file"]))
        self.assertEqual([q["name"] for q in f["donuk"]], ["Taşınan"])
        udb.ex("DELETE FROM donuk")
        self.assertIn("1 dondurulmuş liste eklendi", str(ayar.import_({"file": f}).get("msg")))
        self.assertEqual([q["name"] for q in donuk.hepsi()], ["Taşınan"])


if __name__ == "__main__":
    unittest.main()

"""Portföy muhasebesi. Beklenen sayılar elle hesaplandı; motor sahte fiyat, kur ve kurumsal olayla çalışır."""
import datetime as dt
import math
import random
import sqlite3
import threading
import unittest
from bisect import bisect_right
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, paths, settings, tr
from bt.core.db import mdb, udb
from bt.core.errors import NoData, UserError
from bt.model import bonds, ca, ekstre, etken, inst, opt, pf, risk, series, stats

db.init()


class Sahte:
    """Motorun gördüğü dünya: fiyat {sembol: {gün: ham kapanış}}, kur {para: {gün: TL}}, olay {sembol: [...]}"""
    KINDS = {"USD1": ("US", "USD", 1.0), "FUT1": ("FUT", "TRY", 100.0), "OPT1": ("OPT", "TRY", 100.0), "BOND1": ("BOND", "TRY", 0.01), "BOND:X": ("BOND", "TRY", 0.01)}

    def __init__(self, px, fx=None, ev=None, units=None, today=None):
        self.px, self.fx, self.ev, self.units = px, fx or {}, ev or {}, units or {}
        self.today = today or max(d for s in px.values() for d in s)

    def asset(self, s):
        k, c, m = self.KINDS.get(s, ("EQ", "TRY", 1.0))
        return {"sym": s, "code": s, "name": s, "kind": k, "ccy": c, "mult": m, "sector": None, "dec": 2, "grp": ""}

    def actions(self, s):
        return [dict({"k": 1.0, "paid": 0.0, "cash": 0.0, "net": 0.0, "guess": False, "typ": "", "descr": ""}, **e) for e in self.ev.get(s, [])]

    def pays(self, s):
        return self.ev.get(s, [])

    def exdays(self, s):
        out, ds = [], sorted(self.px.get(s, {}))
        for e in self.actions(s):
            p = self._at(self.px[s], e["d"] - 1)                      # olaydan önceki kapanış
            if p and ds[0] < e["d"] <= self.today:
                out.append((e["d"], (p - e["cash"]) / p / e["k"]))
        return out

    def series(self, s):
        ds = sorted(self.px.get(s, {}))
        return ds, [self.px[s][d] for d in ds]

    def _at(self, m, d):
        ds = sorted(m)
        i = bisect_right(ds, d) - 1
        return m[ds[i]] if i >= 0 else None

    def close(self, s, d):
        return self._at(self.px.get(s, {}), d)

    def quote(self, s):
        ds, cs = self.series(s)
        return {"px": cs[-1] if cs else None, "prev": cs[-2] if len(cs) > 1 else None, "d": ds[-1] if ds else None, "pct": None, "status": "eod", "note": "", "src": ""}

    def rate(self, c, d):
        return 1.0 if c == "TRY" else self._at(self.fx.get(c, {}), d)

    def unit(self, u, d):
        if u == "TRY":
            return 1.0
        v = self._at(self.units[u], d) if u in self.units else self.rate(u, d)
        return 1 / v if v else None

    def days(self, a, b):
        return sorted({d for s in self.px.values() for d in s if a <= d <= b})


_n = [0]


def T(d, typ, sym=None, qty=None, px=None, fee=0.0, tax=0.0, amt=None, ccy="TRY", fx=None):
    _n[0] += 1
    return {"id": _n[0], "d": d, "typ": typ, "sym": sym, "qty": qty, "px": px, "fee": fee, "tax": tax, "amt": amt, "ccy": ccy, "fx": fx, "note": ""}


D1, D2, D3, D4, D5 = 20260105, 20260106, 20260107, 20260108, 20260109


class Tahvil(unittest.TestCase):
    """Kupon ve itfa: BOND:X 100 nominal başına fiyatlanır; 1.000 nominal, 105 ile 1.050 TL eder."""
    PX = {"BOND:X": {D1: 105, D2: 106, D3: 97, D4: 98, D5: 99}}
    AL = T(D1, "AL", "BOND:X", 1000, 105)
    KUPON = {"d": D3, "typ": "KUPON", "x": 10.0, "sure": True}
    ITFA = {"d": D5, "typ": "ITFA", "x": 100.0, "sure": True}

    def kur(self, tx=(), ev=(KUPON, ITFA), **k):
        return pf.build([self.AL] + list(tx), Sahte(self.PX, ev={"BOND:X": list(ev)}), **dict({"cash": "acik"}, **k))

    def stopaj(self, x):
        settings.set("bond_tax", x)
        self.addCleanup(settings.set, "bond_tax", 0.0)

    def test_kupon_nakde_gider_adet_degismez(self):
        b = self.kur(ev=[self.KUPON])
        p = b.pos["BOND:X"]
        self.assertAlmostEqual(p.qty, 1000)
        self.assertAlmostEqual(p.cost(), 1050)                          # kupon maliyeti düşürmez, gelir yazılır
        self.assertAlmostEqual(p.div, 100)
        self.assertAlmostEqual(b.cash["TRY"], 100)
        self.assertEqual([a["k"] for a in b.acts if a["sym"]], ["kupon"])

    def test_stopaj(self):
        self.stopaj(10.0)
        b = self.kur(ev=[self.KUPON])
        self.assertAlmostEqual(b.cash["TRY"], 90)
        self.assertAlmostEqual(b.divs[0]["net"], 90)

    def test_itfa_pozisyonu_kapatir(self):
        b = self.kur()
        self.assertFalse([p for p in b.pos.values() if abs(p.qty) > 1e-9])
        self.assertAlmostEqual(b.pos["BOND:X"].real, -50)                # 1.000 − 1.050
        self.assertAlmostEqual(b.cash["TRY"], 1100)
        self.assertEqual(b.sales[-1]["what"], "İtfa")
        t = pf.timeline(b, Sahte(self.PX, ev={"BOND:X": [self.KUPON, self.ITFA]}))
        self.assertAlmostEqual(t["v"][-1], 1100)
        self.assertAlmostEqual(t["v"][-1] - t["net"][-1], 50)

    def test_kullanicinin_faizi_kuponun_yerine_gecer(self):
        b = self.kur([T(D4, "FAIZ", "BOND:X", amt=93)], ev=[self.KUPON])
        self.assertAlmostEqual(b.cash["TRY"], 93)
        self.assertAlmostEqual(b.pos["BOND:X"].div, 93)
        self.assertEqual(len(b.divs), 1)

    def test_vadesinde_satis_yazildiysa_itfa_eklenmez(self):
        b = self.kur([T(D5, "SAT", "BOND:X", 1000, 100)])
        self.assertAlmostEqual(b.cash["TRY"], 1100)
        self.assertEqual(len(b.sales), 1)
        self.assertFalse(b.issues, b.issues)

    def test_kendiliginden_ekleme_kapaliyken(self):
        b = self.kur(auto=False)
        self.assertAlmostEqual(b.pos["BOND:X"].qty, 1000)
        self.assertEqual([a["k"] for a in b.acts if a["sym"]], ["atlandi", "atlandi"])

    def test_tutari_bilinmeyen_kupon_uydurulmaz(self):
        b = self.kur(ev=[dict(self.KUPON, x=None, sure=False)])
        self.assertEqual([a["k"] for a in b.acts if a["sym"]], ["kupon?"])
        self.assertAlmostEqual(b.pos["BOND:X"].div, 0)

    def test_kupondan_sonra_alinan_kupon_almaz(self):
        b = pf.build([T(D4, "AL", "BOND:X", 1000, 98)], Sahte(self.PX, ev={"BOND:X": [self.KUPON]}))
        self.assertAlmostEqual(b.pos["BOND:X"].div, 0)


class Maliyet(unittest.TestCase):
    TX = [T(D1, "AL", "A", 100, 10, 1), T(D2, "AL", "A", 100, 20, 2), T(D3, "SAT", "A", 150, 30, 4.5)]
    ENV = Sahte({"A": {D1: 10, D2: 20, D3: 30}})

    def test_ortalama(self):
        p = pf.build(self.TX, self.ENV, "ort").pos["A"]
        self.assertAlmostEqual(p.qty, 50)
        self.assertAlmostEqual(p.cost(), 750.75)                # (1001 + 2002) / 200 × 50
        self.assertAlmostEqual(p.real, 4495.5 - 2252.25)
        self.assertAlmostEqual(p.fee, 7.5)

    def test_fifo(self):
        b = pf.build(self.TX, self.ENV, "fifo")
        p = b.pos["A"]
        self.assertAlmostEqual(p.cost(), 1001)                  # ikinci partinin yarısı
        self.assertAlmostEqual(p.real, 4495.5 - 2002)
        self.assertEqual(p.lots[0][0], D2)
        self.assertAlmostEqual(b.sales[0]["cost"], 2002)

    def test_toplam_kar_yonteme_bagli_degil(self):
        for m in ("ort", "fifo"):
            p = pf.build(self.TX, self.ENV, m).pos["A"]
            self.assertAlmostEqual(p.real + 50 * 30 - p.cost(), 4495.5 + 1500 - 3003)

    def test_hepsi_satilinca_maliyet_kalmaz(self):
        for m in ("ort", "fifo"):
            p = pf.build(self.TX[:2] + [T(D3, "SAT", "A", 200, 30)], self.ENV, m).pos["A"]
            self.assertEqual((p.lots, p.qty, p.cost()), ([], 0, 0))
            self.assertAlmostEqual(p.real, 6000 - 3003)


class Olaylar(unittest.TestCase):
    def test_bedelsiz(self):
        env = Sahte({"A": {D1: 100, D2: 52, D3: 55}}, ev={"A": [{"d": D2, "k": 2.0}]})
        b = pf.build([T(D1, "AL", "A", 10, 100)], env)
        self.assertAlmostEqual(b.pos["A"].qty, 20)
        self.assertAlmostEqual(b.pos["A"].cost(), 1000)
        t = pf.timeline(b, env)
        self.assertEqual([round(x, 6) for x in t["v"]], [1000, 1040, 1100])
        self.assertAlmostEqual(t["r"][1], 0.04)                  # fiyat yarılanınca düşüş görünmez
        self.assertEqual([a["k"] for a in b.acts], ["adet"])

    def test_bedelsiz_gunu_yapilan_islem_yeni_adetledir(self):
        env = Sahte({"A": {D1: 100, D2: 50}}, ev={"A": [{"d": D2, "k": 2.0}]})
        b = pf.build([T(D1, "AL", "A", 10, 100), T(D2, "AL", "A", 10, 50), T(D2, "SAT", "A", 30, 50)], env)
        self.assertEqual(b.issues, [])
        self.assertAlmostEqual(b.pos["A"].qty, 0)

    def test_sonradan_alinan_eski_olaydan_etkilenmez(self):
        env = Sahte({"A": {D1: 100, D2: 50, D3: 50}}, ev={"A": [{"d": D2, "k": 2.0}]})
        self.assertAlmostEqual(pf.build([T(D3, "AL", "A", 10, 50)], env).pos["A"].qty, 10)

    def test_temettu_kendiliginden_ve_bir_kez(self):
        env = Sahte({"A": {D1: 100, D2: 95, D3: 96, D4: 96}}, ev={"A": [{"d": D2, "cash": 5.0, "net": 4.25}]})
        buy = T(D1, "AL", "A", 10, 100)
        b = pf.build([buy], env)
        self.assertAlmostEqual(b.pos["A"].div, 42.5)
        self.assertAlmostEqual(b.divs[0]["gross"], 50)
        self.assertTrue(b.divs[0]["auto"])
        self.assertAlmostEqual(pf.timeline(b, env)["r"][1], (950 + 42.5) / 1000 - 1)
        b = pf.build([buy, T(D4, "TEMETTU", "A", amt=43)], env)   # kullanıcı kaydı varsa yalnız o sayılır
        self.assertAlmostEqual(b.pos["A"].div, 43)
        self.assertEqual([x["auto"] for x in b.divs], [False])
        b = pf.build([buy], env, auto=False)
        self.assertEqual((b.pos["A"].div, b.divs), (0, []))
        self.assertEqual(b.acts[0]["k"], "atlandi")               # kapalıysa da ekranda haber verilir

    def test_taksitli_temettude_her_kayit_bir_taksidi_karsilar(self):
        env = Sahte({"A": {D1: 100, D2: 95, D3: 96, D5: 90}}, ev={"A": [{"d": D2, "cash": 5, "net": 5}, {"d": D5, "cash": 3, "net": 3}]})
        b = pf.build([T(D1, "AL", "A", 10, 100), T(D3, "TEMETTU", "A", amt=50)], env)
        self.assertEqual([(x["d"], x["auto"], round(x["net"], 6)) for x in b.divs], [(D3, False, 50), (D5, True, 30)])

    def test_ayni_gun_temettu_eski_adede_odenir(self):
        env = Sahte({"A": {D1: 100, D2: 45}}, ev={"A": [{"d": D2, "k": 2.0, "cash": 10, "net": 10}]})
        b = pf.build([T(D1, "AL", "A", 10, 100)], env)
        self.assertAlmostEqual(b.pos["A"].div, 100)
        self.assertAlmostEqual(pf.timeline(b, env)["r"][-1], 0)   # 1000 = 20 × 45 + 100

    def test_bedelli(self):
        env = Sahte({"A": {D1: 10, D2: 5.5, D3: 5.5}}, ev={"A": [{"d": D2, "paid": 1.0}]})
        b = pf.build([T(D1, "AL", "A", 100, 10)], env)
        self.assertEqual([a["k"] for a in b.acts], ["bedelli"])   # kullanılıp kullanılmadığı bilinmez: yalnız uyarı
        self.assertAlmostEqual(b.pos["A"].qty, 100)
        b = pf.build([T(D1, "AL", "A", 100, 10), T(D3, "BEDELLI", "A", 100, 1)], env)
        self.assertEqual([a["k"] for a in b.acts], ["bedelli_ok"])
        self.assertAlmostEqual(b.pos["A"].qty, 200)
        self.assertAlmostEqual(b.pos["A"].cost(), 1100)
        t = pf.timeline(b, env)
        self.assertEqual([round(x, 6) for x in t["v"]], [1000, 1000, 1100])            # ara günde bekleyen hak: 100 × (5,5 − 1)
        self.assertEqual([round(x, 9) for x in t["r"]], [0, 0, 0])
        b = pf.build([T(D1, "AL", "A", 100, 10), T(D3, "RUCHAN", "A", amt=450)], env)
        self.assertAlmostEqual(b.pos["A"].real, 450)
        self.assertEqual([round(x, 9) for x in pf.timeline(b, env)["r"]], [0, 0, 0])

    def test_bedellinin_bir_kismi(self):
        """Hakkın yalnız bir bölümü kayıtlıysa kalanı söylenir; bir bölümü kullanılıp gerisi satıldıysa iş tamamdır."""
        env = Sahte({"A": {D1: 10, D2: 5.5, D3: 5.5}}, ev={"A": [{"d": D2, "paid": 1.0}]})
        al = T(D1, "AL", "A", 100, 10)
        (a,) = pf.build([al, T(D3, "BEDELLI", "A", 30, 1)], env).acts
        self.assertEqual((a["k"], a["q"]), ("bedelli", 70))
        self.assertIn("Kaydında 30 hak var; kalan 70 hakkı kullandıysan", a["t"])
        b = pf.build([al, T(D3, "BEDELLI", "A", 30, 1), T(D3, "RUCHAN", "A", amt=70 * 4.5)], env)
        self.assertEqual(b.acts[0]["k"], "bedelli_ok")
        self.assertEqual([round(x, 9) for x in pf.timeline(b, env)["r"]], [0, 0, 0])               # ara günde iki hakkın değeri de sayılır
        b = pf.build([al, T(D3, "BEDELLI", "A", 30, 1), T(D3, "BEDELLI", "A", 70, 1)], env)
        self.assertEqual((b.acts[0]["k"], b.pos["A"].qty), ("bedelli_ok", 200))

    def test_son_seansta_eski_fiyat(self):
        """Önceki seansta fiyatı olmayan varlığın değişimi daha eski günden başlar; hangisi olduğu söylenir."""
        d = [20260105, 20260106, 20260107, 20260108, 20260109, 20260112]
        px = {"A": {x: 10 + i for i, x in enumerate(d)}, "B": {d[0]: 100, d[5]: 110}, "C": {d[0]: 5, d[3]: 5, d[5]: 6}}
        env = Sahte(px)
        b = pf.build([T(d[0], "AL", s, 10, px[s][d[0]]) for s in "ABC"], env)
        g = pf.today_gain(b, pf.timeline(b, env), mock.Mock(wraps=env, quote=lambda s: {"d": d[5]}, seen=lambda s, x: max(q for q in px[s] if q <= x)))
        self.assertEqual({s: round(v, 6) for s, v in g["sym"].items()}, {"A": 10, "B": 100, "C": 10})
        self.assertEqual(g["late"], {"B": d[0]})                                                    # C'de yalnız bir gün eksik: yurt dışı tatili gibi olağan

    def test_sermaye_azaltimi(self):
        env = Sahte({"A": {D1: 1, D2: 4}}, ev={"A": [{"d": D2, "k": 0.25}]})
        b = pf.build([T(D1, "AL", "A", 1000, 1)], env)
        self.assertAlmostEqual(b.pos["A"].qty, 250)
        self.assertAlmostEqual(pf.timeline(b, env)["r"][-1], 0)

    def test_elle_bolunme_duzeltilmis_gecmisle(self):
        # Kaynak ABD hissesinin geçmişini bölünmeye göre düzeltir: 1 pay 10 pay oldu, eski gün 100 yerine 10 görünür
        env = Sahte({"USD1": {D1: 10, D2: 10.5, D3: 11}}, fx={"USD": {D1: 1}})
        b = pf.build([T(D1, "AL", "USD1", 1, 100, ccy="USD"), T(D3, "BOLUNME", "USD1", 10)], env)
        self.assertAlmostEqual(b.pos["USD1"].qty, 10)
        t = pf.timeline(b, env)
        self.assertEqual([round(x, 6) for x in t["v"]], [100, 105, 110])


class Kur(unittest.TestCase):
    ENV = Sahte({"USD1": {D1: 100, D2: 110, D3: 120}, "A": {D1: 10, D2: 10, D3: 10}}, fx={"USD": {D1: 40, D2: 42, D3: 44}, "EUR": {D1: 50, D2: 50, D3: 50}}, units={"ALTIN": {D1: 5000, D2: 5500, D3: 6000}, "REEL": {D1: 0.9, D3: 1.0}})
    TX = [T(D1, "AL", "USD1", 10, 100, 1, ccy="USD"), T(D3, "SAT", "USD1", 4, 120, 2, ccy="USD")]

    def test_tl(self):
        p = pf.build(self.TX, self.ENV).pos["USD1"]
        self.assertAlmostEqual(p.cost(), 1001 * 40 * .6)
        self.assertAlmostEqual(p.real, 478 * 44 - 1001 * 40 * .4)
        self.assertAlmostEqual(p.real_own, 478 - 400.4)

    def test_dolar_raporu_islem_gununun_kuruyla(self):
        p = pf.build(self.TX, self.ENV, unit="USD").pos["USD1"]
        self.assertAlmostEqual(p.cost(), 1001 * .6)
        self.assertAlmostEqual(p.real, 478 - 400.4)
        b = pf.build([T(D1, "AL", "A", 100, 10)], self.ENV, unit="USD")   # TL varlığın dolar maliyeti alış gününün kurundan
        self.assertAlmostEqual(b.pos["A"].cost(), 1000 / 40)
        self.assertAlmostEqual(pf.timeline(b, self.ENV)["i"][-1], 100 * 40 / 44)

    def test_altin_ve_reel(self):
        self.assertAlmostEqual(pf.build(self.TX[:1], self.ENV, unit="ALTIN").pos["USD1"].cost(), 1001 * 40 / 5000)
        self.assertAlmostEqual(pf.build([T(D1, "AL", "A", 100, 10)], self.ENV, unit="REEL").pos["A"].cost(), 1000 / 0.9)

    def test_elle_kur(self):
        self.assertAlmostEqual(pf.build([T(D1, "AL", "USD1", 1, 100, ccy="USD", fx=41)], self.ENV).pos["USD1"].cost(), 4100)

    def test_kur_yoksa_hata(self):
        self.assertRaises(UserError, pf.build, [T(20250101, "AL", "USD1", 1, 100, ccy="USD")], self.ENV)

    def test_tahvil_yuz_nominal(self):
        env = Sahte({"BOND1": {D1: 98.5, D2: 99}})
        b = pf.build([T(D1, "AL", "BOND1", 10000, 98.5)], env)
        self.assertAlmostEqual(b.pos["BOND1"].cost(), 9850)
        self.assertAlmostEqual(pf.timeline(b, env)["v"][-1], 9900)


class Nakit(unittest.TestCase):
    ENV = Sahte({"A": {D1: 10, D2: 11, D3: 12, D4: 12, D5: 13}, "USD1": {D1: 100, D5: 110}}, fx={"USD": {D1: 40, D5: 40}})

    def test_para_girisi_getiriyi_bozmaz(self):
        tx = [T(D1, "PARA_GIR", amt=1000), T(D1, "AL", "A", 100, 10), T(D3, "PARA_GIR", amt=1_000_000)]
        t = pf.timeline(pf.build(tx, self.ENV), self.ENV)
        self.assertEqual([round(x, 6) for x in t["i"][:3]], [100, 110, 120])      # D3'te gelen 1 milyon ne seyreltir ne şişirir
        self.assertEqual([round(x) for x in t["net"]], [1000, 1000, 1001000, 1001000, 1001000])

    def test_defter(self):
        tx = [T(D1, "PARA_GIR", amt=5000), T(D1, "AL", "A", 100, 10, 5), T(D3, "SAT", "A", 50, 12, 3), T(D4, "FAIZ", amt=20, tax=2), T(D4, "MASRAF", amt=8), T(D5, "PARA_CIK", amt=1000)]
        b = pf.build(tx, self.ENV)
        self.assertAlmostEqual(b.cash["TRY"], 5000 - 1005 + 597 + 18 - 8 - 1000)
        self.assertAlmostEqual(b.other, 10)
        v = pf.timeline(b, self.ENV)["v"][-1]
        self.assertAlmostEqual(v, 3602 + 50 * 13)
        p = b.pos["A"]
        self.assertAlmostEqual(v - 4000, p.real + (50 * 13 - p.cost()) + b.other)   # değer − net yatırılan = bütün kârlar

    def test_listede_yazan_etki_defterle_ayni(self):
        env = Sahte({"A": {D1: 10, D2: 10, D3: 10, D4: 10, D5: 10}, "BOND1": {D1: 95, D5: 95}})
        base = [T(D1, "PARA_GIR", amt=1e6), T(D1, "AL", "A", 100, 10)]
        for t in (T(D3, "AL", "A", 7, 11, 1.5, 0.5), T(D3, "SAT", "A", 40, 12, 2, 3), T(D3, "TEMETTU", "A", amt=43, tax=7), T(D3, "TEMETTU", "A", 100, 0.5, tax=7.5), T(D3, "PARA_GIR", amt=500), T(D3, "PARA_CIK", amt=500), T(D3, "FAIZ", amt=1200, tax=180),
                  T(D3, "FAIZ", "BOND1", amt=90, tax=9), T(D3, "MASRAF", amt=30), T(D3, "MASRAF", "A", amt=30), T(D3, "BEDELLI", "A", 50, 1), T(D3, "RUCHAN", "A", amt=80, fee=1, tax=2), T(D3, "AL", "BOND1", 10000, 95, 4)):
            pre = [T(D2, "AL", "BOND1", 100, 95)] if t["sym"] == "BOND1" else []
            x, y = (pf.build(base + pre + z, env, auto=False).cash["TRY"] for z in ([], [t]))
            self.assertAlmostEqual(y - x, pf.effect(t, env.asset(t["sym"])), msg=t["typ"])
        self.assertIsNone(pf.effect(T(D3, "AL", "FUT1", 1, 100), env.asset("FUT1")))
        self.assertIsNone(pf.effect(T(D3, "VIRMAN_GIR", "A", 1, 100), env.asset("A")))

    def test_yetmeyen_para_disaridan_sayilir(self):
        b = pf.build([T(D1, "PARA_GIR", amt=400), T(D1, "AL", "A", 100, 10)], self.ENV)
        self.assertAlmostEqual(b.cash["TRY"], 0)
        self.assertAlmostEqual(b.inn[D1], 1000)
        self.assertIn("para", [a["k"] for a in b.acts])

    def test_doviz_alisi_tlden_cevrilir(self):
        b = pf.build([T(D1, "PARA_GIR", amt=10000), T(D1, "AL", "USD1", 2, 100, ccy="USD")], self.ENV)
        self.assertAlmostEqual(b.cash["TRY"], 2000)
        self.assertAlmostEqual(b.cash["USD"], 0)
        b = pf.build([T(D1, "PARA_GIR", amt=10000), T(D1, "PARA_GIR", amt=500, ccy="USD"), T(D1, "AL", "USD1", 2, 100, ccy="USD")], self.ENV)
        self.assertAlmostEqual(b.cash["TRY"], 10000)
        self.assertAlmostEqual(b.cash["USD"], 300)

    def test_ayni_gun_once_alis_yazilmis(self):
        """Gün içi sıra bilinmez: satışın parası aynı günün alışını karşılar, para girişi varsayılmaz."""
        tx = [T(D1, "PARA_GIR", amt=1000), T(D1, "AL", "A", 100, 10), T(D3, "AL", "USD1", 0.25, 100, ccy="USD", fx=40), T(D3, "SAT", "A", 100, 12)]
        for z in (tx, tx[:2] + tx[:1:-1]):
            b = pf.build(z, self.ENV)
            self.assertNotIn("para", [a["k"] for a in b.acts])
            self.assertEqual(b.inn, {D1: 1000})
            self.assertAlmostEqual(b.cash["TRY"], 200)

    def test_elde_olandan_cok_doviz_cekilirse_tlden_cevrilir(self):
        b = pf.build([T(D1, "PARA_GIR", amt=10000), T(D1, "PARA_GIR", amt=100, ccy="USD"), T(D3, "PARA_CIK", amt=150, ccy="USD")], self.ENV)
        self.assertAlmostEqual(b.cash["USD"], 0)
        self.assertAlmostEqual(b.cash["TRY"], 10000 - 50 * 40)
        self.assertIn("kur", [a["k"] for a in b.acts])

    def test_nakit_izlenmiyorsa_her_islem_akis(self):
        b = pf.build([T(D1, "AL", "A", 100, 10), T(D3, "SAT", "A", 100, 12)], self.ENV)
        self.assertFalse(b.cash_on)
        self.assertEqual((b.inn, b.out), ({D1: 1000}, {D3: 1200}))
        t = pf.timeline(b, self.ENV)
        self.assertAlmostEqual(t["i"][-1], 120)
        self.assertEqual(t["v"][-1], 0)


class Getiri(unittest.TestCase):
    def test_zaman_agirlikli(self):
        # 100 → 110 (+%10); 110'a 90 eklenir → 200; 200 → 180 (−%10). Zincir: 1,1 × 0,9 = 0,99
        env = Sahte({"A": {D1: 100, D2: 110, D3: 99}})
        b = pf.build([T(D1, "AL", "A", 1, 100), T(D2, "AL", "A", 1, 110)], env)
        t = pf.timeline(b, env)
        self.assertEqual([round(x, 9) for x in t["r"]], [0, 0.1, -0.1])
        self.assertAlmostEqual(t["i"][-1], 99)

    def test_gun_ici_alim_satim(self):
        env = Sahte({"A": {D1: 100, D2: 120, D3: 120}, "B": {D1: 50, D2: 50, D3: 55}})
        t = pf.timeline(pf.build([T(D1, "AL", "A", 10, 100), T(D2, "SAT", "A", 10, 110)], env), env)
        self.assertAlmostEqual(t["r"][1], 0.10)                    # 110'dan satıldı; sonraki yükseliş sayılmaz
        t = pf.timeline(pf.build([T(D2, "AL", "A", 10, 100), T(D2, "SAT", "A", 10, 101)], env), env)
        self.assertAlmostEqual(t["r"][0], 0.01)
        t = pf.timeline(pf.build([T(D1, "AL", "A", 10, 100), T(D2, "SAT", "A", 10, 120), T(D2, "AL", "B", 24, 50)], env), env)
        self.assertEqual([round(x, 9) for x in t["r"]], [0, 0.2, 0.1])   # hisse değiştirmek yeni para değildir

    def test_para_agirlikli(self):
        a, z = 20250106, 20260106
        env = Sahte({"A": {a: 100, 20250707: 100, z: 130}})
        b = pf.build([T(a, "AL", "A", 10, 100)], env)
        self.assertAlmostEqual(pf.irr(b, 1300, z), 30, places=6)
        b = pf.build([T(a, "AL", "A", 10, 100), T(20250707, "AL", "A", 10, 100)], env)
        r = pf.irr(b, 2600, z) / 100
        self.assertAlmostEqual(1000 * (1 + r) + 1000 * (1 + r) ** (183 / 365), 2600, places=4)
        self.assertGreater(r, 0.3)                               # ikinci para daha kısa sürede kazandı

    def test_alis_gunu_farki_getiriye_girer(self):
        env = Sahte({"A": {D1: 105, D2: 105}})                     # 100'den alındı, gün 105 kapandı
        t = pf.timeline(pf.build([T(D1, "AL", "A", 10, 100)], env), env)
        self.assertAlmostEqual(t["r"][0], 0.05)

    def test_katki_toplami(self):
        env = Sahte({"A": {D1: 10, D2: 12, D3: 15}, "B": {D1: 20, D2: 18, D3: 17}})
        b = pf.build([T(D1, "AL", "A", 100, 10), T(D1, "AL", "B", 50, 20), T(D2, "SAT", "A", 30, 12)], env)
        t = pf.timeline(b, env)
        for start in (20260101, D1, D2):
            p = pf.period(b, t, start)
            self.assertAlmostEqual(sum(g for g, _ in p["contrib"].values()), p["pnl"], msg=start)
        self.assertAlmostEqual(pf.period(b, t, 20260101)["pnl"], 30 * 2 + 70 * 5 - 50 * 3)
        self.assertAlmostEqual(pf.period(b, t, D2)["pnl"], 70 * 3 - 50 * 1)

    def test_ay_tablosu(self):
        env = Sahte({"A": {20251230: 100, 20251231: 110, 20260130: 121, 20260202: 60.5}})
        ys, rows = pf.monthly(pf.timeline(pf.build([T(20251230, "AL", "A", 1, 100)], env), env))
        self.assertEqual(ys, [2026, 2025])
        self.assertAlmostEqual(rows[1][11], 10)
        self.assertAlmostEqual(rows[0][0], 10)
        self.assertAlmostEqual(rows[0][1], -50)
        self.assertAlmostEqual(rows[0][12], -45)
        self.assertIsNone(rows[0][2])

    def test_ayni_para_olcutte(self):
        env = Sahte({"A": {D1: 10, D2: 10, D3: 10}})
        t = pf.timeline(pf.build([T(D1, "AL", "A", 10, 10), T(D2, "AL", "A", 10, 10)], env), env)
        self.assertAlmostEqual(pf.same_money(None, t, [100, 200, 400]), 100 * 4 + 100 * 2)
        self.assertIsNone(pf.same_money(None, t, [None, 200, 400]))


class Hatalar(unittest.TestCase):
    def test_elde_olmayan_satilamaz(self):
        env = Sahte({"A": {D1: 10, D2: 10, D3: 10}})
        b = pf.build([T(D1, "AL", "A", 10, 10), T(D2, "SAT", "A", 15, 10, 3)], env)
        self.assertEqual([i["lvl"] for i in b.issues], ["err"])
        self.assertAlmostEqual(b.pos["A"].qty, 0)
        self.assertAlmostEqual(b.out[D2], 100 - 2)                # yalnız eldeki 10 adet ve komisyonun o kadarı
        b = pf.build([T(D2, "SAT", "A", 5, 10), T(D3, "AL", "A", 10, 10)], env)
        self.assertEqual(len(b.issues), 1)
        self.assertAlmostEqual(b.pos["A"].qty, 10)

    def test_ayni_gun_once_satis_yazilmis(self):
        env = Sahte({"A": {D1: 10}})
        b = pf.build([T(D1, "SAT", "A", 10, 11), T(D1, "AL", "A", 10, 10)], env)
        self.assertEqual(b.issues, [])
        self.assertAlmostEqual(b.pos["A"].real, 10)


class Turev(unittest.TestCase):
    ENV = Sahte({"FUT1": {D1: 100, D2: 105, D3: 98}, "OPT1": {D1: 5, D2: 3, D3: 1}})

    def test_vadeli_uzun(self):
        b = pf.build([T(D1, "PARA_GIR", amt=5000), T(D1, "AL", "FUT1", 2, 100, 10)], self.ENV)
        t = pf.timeline(b, self.ENV)
        self.assertEqual([round(x, 6) for x in t["v"]], [4990, 5990, 4590])          # 2 sözleşme × 100 × fark
        b = pf.build([T(D1, "PARA_GIR", amt=5000), T(D1, "AL", "FUT1", 2, 100, 10), T(D2, "SAT", "FUT1", 1, 105, 5)], self.ENV)
        self.assertAlmostEqual(b.pos["FUT1"].real, 500 - 15)
        self.assertAlmostEqual(b.cash["TRY"], 5000 - 10 + 500 - 5)
        self.assertAlmostEqual(pf.timeline(b, self.ENV)["v"][-1], 5485 - 200)

    def test_vadeli_kisa_ve_ters_donus(self):
        b = pf.build([T(D1, "PARA_GIR", amt=5000), T(D1, "SAT", "FUT1", 1, 100), T(D2, "AL", "FUT1", 3, 105)], self.ENV)
        p = b.pos["FUT1"]
        self.assertAlmostEqual(p.real, -500)
        self.assertAlmostEqual(p.qty, 2)
        self.assertAlmostEqual(pf.timeline(b, self.ENV)["v"][-1], 4500 - 2 * 700)

    def test_teminatsiz_vadeli_getirisi_sozlesme_buyuklugune_gore(self):
        t = pf.timeline(pf.build([T(D1, "AL", "FUT1", 1, 100)], self.ENV), self.ENV)
        self.assertAlmostEqual(t["r"][1], 0.05)                   # 500 TL kâr ÷ 10.000 TL sözleşme

    def test_paranin_hepsi_bittikten_sonra(self):
        """Endeks sıfıra yapışmaz: sonradan yatırılan paranın getirisi ölçülür."""
        env = Sahte({"FUT1": {D1: 100, D2: 40, D3: 40}, "A": {D1: 10, D2: 10, D3: 10, D4: 10, D5: 11}})
        t = pf.timeline(pf.build([T(D1, "PARA_GIR", amt=5000), T(D1, "AL", "FUT1", 1, 100), T(D2, "SAT", "FUT1", 1, 40), T(D4, "PARA_GIR", amt=2000), T(D4, "AL", "A", 100, 10)], env), env)
        self.assertTrue(all(x > 0 and math.isfinite(x) for x in t["i"]))
        self.assertAlmostEqual(t["r"][-1], 100 / t["v"][-2], 6)

    def test_kaldirac_olculemeyecek_kadar_buyukse(self):
        x = lambda e: [risk.Item("FUT1", "FUT1", "", "FUT", "TRY", None, 1.0, 0.0, e)]
        risk.geared(x(20000.0), 1000.0)
        risk.geared(x(-20000.0), 1000.0)
        for e in (30000.0, -30000.0):
            with self.assertRaises(NoData):
                risk.geared(x(e), 1000.0)

    def test_opsiyon_yazma(self):
        b = pf.build([T(D1, "PARA_GIR", amt=1000), T(D1, "SAT", "OPT1", 1, 5, 2), T(D3, "AL", "OPT1", 1, 1, 2)], self.ENV)
        self.assertAlmostEqual(b.pos["OPT1"].real, 498 - 102)
        self.assertAlmostEqual(b.cash["TRY"], 1396)
        self.assertEqual(b.issues, [])


class Virman(unittest.TestCase):
    ENV = Sahte({"A": {D1: 10, D2: 20, D3: 22}, "B": {D1: 5, D2: 5, D3: 5}})

    def test_giris_getiri_sayilmaz(self):
        b = pf.build([T(D1, "AL", "B", 100, 5), T(D2, "VIRMAN_GIR", "A", 10, 10)], self.ENV)
        t = pf.timeline(b, self.ENV)
        self.assertAlmostEqual(t["r"][1], 0)                        # 200 TL'lik hisse geldi, kazanç değil
        self.assertAlmostEqual(t["r"][2], 20 / 700)
        self.assertAlmostEqual(b.pos["A"].cost(), 100)              # maliyeti eski hesaptaki
        self.assertAlmostEqual(b.pos["A"].pre, 100)

    def test_cikis(self):
        b = pf.build([T(D1, "AL", "A", 10, 10), T(D2, "VIRMAN_CIK", "A", 4)], self.ENV)
        self.assertAlmostEqual(b.pos["A"].real, 0)
        self.assertAlmostEqual(b.pos["A"].cost(), 60)
        t = pf.timeline(b, self.ENV)
        self.assertAlmostEqual(t["i"][1], 200)
        self.assertAlmostEqual(t["v"][-1], 132)


class Birlesik(unittest.TestCase):
    def test_iki_portfoy_toplami(self):
        env = Sahte({"A": {D1: 10, D2: 11, D3: 12}, "B": {D1: 5, D2: 6, D3: 4}})
        x = [T(D1, "AL", "A", 10, 10, 1), T(D3, "SAT", "A", 5, 12)]
        y = [T(D2, "AL", "A", 10, 11), T(D1, "AL", "B", 10, 5)]
        m = pf.merge([pf.build(x, env, "fifo"), pf.build(y, env, "fifo")])
        w = pf.build(x + y, env, "fifo")
        a, b = pf.timeline(m, env), pf.timeline(w, env)
        for k in ("v", "net", "r"):
            for p, q in zip(a[k], b[k]):
                self.assertAlmostEqual(p, q)
        self.assertAlmostEqual(m.pos["A"].qty, w.pos["A"].qty)
        self.assertAlmostEqual(m.pos["A"].cost(), w.pos["A"].cost())
        self.assertEqual(m.first, D1)


class Rastgele(unittest.TestCase):
    """Hangi işlem dizisi gelirse gelsin tutması gereken eşitlik: değer = net yatırılan + bütün kârlar."""

    def test_ozdeslik(self):
        rnd = random.Random(7)
        days = [tr.ymd(dt.date(2026, 1, 1) + dt.timedelta(days=i)) for i in range(60)]
        for run in range(40):
            px = {s: {} for s in "ABC"}
            ev = {}
            for s in px:
                p, raw = 100.0, 1.0
                for i, d in enumerate(days):
                    p *= math.exp(rnd.gauss(0, 0.03))
                    if i == 30 and s != "C":
                        ev[s] = [{"d": d, "k": 1.5, "cash": 2.0, "net": 1.7}]
                        raw = 1.5
                    px[s][d] = p / raw
            env = Sahte(px, ev=ev, fx={"USD": {d: 40 + i * .1 for i, d in enumerate(days)}})
            have, tx = {s: 0.0 for s in "ABC"}, []
            if run % 2:
                tx.append(T(days[0], "PARA_GIR", amt=50000))
            for i, d in enumerate(days):
                if i == 30:
                    have = {s: q * (1.5 if s != "C" else 1) for s, q in have.items()}
                for _ in range(rnd.randint(0, 2)):
                    s = rnd.choice("ABC")
                    if have[s] > 1 and rnd.random() < .45:
                        q = have[s] if rnd.random() < .2 else have[s] * rnd.random()
                        tx.append(T(d, "SAT", s, q, px[s][d], rnd.random() * 5))
                        have[s] -= q
                    else:
                        q = rnd.randint(1, 50)
                        tx.append(T(d, "AL", s, q, px[s][d], rnd.random() * 5))
                        have[s] += q
            for m in ("ort", "fifo"):
                for u in ("TRY", "USD"):
                    b = pf.build(tx, env, m, unit=u)
                    t = pf.timeline(b, env)
                    self.assertEqual(b.issues, [])
                    if u == "USD" and b.cash_on:
                        continue                                  # nakdin kur farkı ayrı kalemdir
                    end = 1 / env.rate("USD", days[-1]) if u == "USD" else 1
                    kar = sum(p.real + p.div + p.qty * px[s][days[-1]] * end - p.cost() for s, p in b.pos.items()) + b.other
                    self.assertAlmostEqual(t["v"][-1] - t["net"][-1], kar, places=5)
                    for s, p in b.pos.items():
                        self.assertAlmostEqual(p.qty, have[s], places=6)
                    c = pf.period(b, t, 0)
                    self.assertAlmostEqual(sum(g for g, _ in c["contrib"].values()) + b.other, c["pnl"], places=5)


# --- depo üstünden ------------------------------------------------------------------------------------------------------
BUGUN = cal.today()


def _gun(n):
    """n işlem günü öncesi"""
    d = BUGUN if cal.is_trading_day(BUGUN) else cal.prev_trading_day(BUGUN)
    for _ in range(n):
        d = cal.prev_trading_day(d)
    return d


class _Depo(unittest.TestCase):
    N = 40                                                            # kaç günlük fiyat

    @classmethod
    def setUpClass(cls):
        inst.upsert([{"kind": "EQ", "code": "TSTA", "name": "Deneme A", "ccy": "TRY", "sector": "Sanayi"}, {"kind": "EQ", "code": "TSTB", "name": "Deneme B", "ccy": "TRY"},
                     {"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}, {"kind": "FX", "code": "USDTRY", "name": "Dolar/TL", "ccy": "TRY"}, {"kind": "US", "code": "TSTU", "name": "Deneme ABD", "ccy": "USD"}])
        cls.days = [_gun(1)]
        while len(cls.days) < cls.N:
            cls.days.append(cal.prev_trading_day(cls.days[-1]))
        cls.days.reverse()
        cls.split = cls.days[20]
        rows = []
        for i, d in enumerate(cls.days):
            for s, p in (("EQ:TSTA", 200 + i if d < cls.split else (200 + i) / 2), ("EQ:TSTB", 10), ("IDX:XU100", 10000 + 10 * i), ("FX:USDTRY", 40 + i * .1)):
                rows.append((inst.iid(s), d, p, p * 1.02, p * .98, p, 1000, 1000 * p, 1))
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", rows)
        mdb.ex("INSERT OR REPLACE INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('TSTA',?,'BEDELSIZ',0,1.0,0,0)", cls.split)
        mdb.ex("INSERT OR REPLACE INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('TSTB',?,'TAHSISLI',0.5,0,0,0)", cls.split)
        ca.clear()
        inst.clear()
        udb.ex("INSERT INTO pf(name,ccy,created) VALUES('Test','TRY',0)")
        cls.pid = udb.val("SELECT id FROM pf WHERE name='Test'")

    @classmethod
    def tearDownClass(cls):
        udb.ex("DELETE FROM pf WHERE id=?", cls.pid)
        for t in ("bars",):
            for s in ("EQ:TSTA", "EQ:TSTB", "IDX:XU100", "FX:USDTRY"):
                mdb.ex(f"DELETE FROM {t} WHERE inst=?", inst.iid(s))
        mdb.ex("DELETE FROM ca WHERE code LIKE 'TST%'")
        mdb.ex("DELETE FROM inst WHERE code LIKE 'TST%' OR code IN ('XU100','USDTRY')")
        ca.clear()
        inst.clear()
        cache.drop("bist.renames")
        pf.clear()

    def setUp(self):
        udb.ex("DELETE FROM tx")
        pf.clear()

    def d(self, **k):
        return pf.draft(dict({"d": self.days[5], "typ": "AL", "sym": "TSTA", "qty": "10", "px": "205"}, **k))


class Depo(_Depo):
    def test_gecerli_islem(self):
        t, e, w, i = self.d()
        self.assertEqual((e, w, i), ([], [], []))
        self.assertEqual((t["sym"], t["qty"], t["px"], t["ccy"]), ("EQ:TSTA", 10, 205, "TRY"))
        self.assertAlmostEqual(t["fee"], 2.05)                       # ayardaki on binde 10
        self.assertEqual(self.d(fee="0")[0]["fee"], 0)               # sıfır yazılan sıfır kalır

    def test_hatali_alanlar(self):
        ileri = tr.ymd(tr.to_date(BUGUN) + dt.timedelta(days=5))
        for k, w in (({"d": ileri}, "gelecekte"), ({"d": "31.02.2026"}, "okunamadı"), ({"sym": "YOKBU"}, "bulunamadı"), ({"qty": ""}, "Adet"), ({"qty": "abc"}, "Adet okunamadı"), ({"px": ""}, "Fiyat"), ({"typ": "uçur"}, "anlaşılmadı"), ({"sym": "XU100"}, "eklenemez")):
            t, e, _, _ = self.d(**k)
            self.assertIsNone(t, k)
            self.assertIn(w, " ".join(e))

    def test_fiyat_araligi(self):
        self.assertIn("aralığı dışında", self.d(px="260")[2][0])
        self.assertEqual(self.d(px="208")[2], [])

    def test_bolunme_sonrasina_gore_duzeltilmis_fiyat(self):
        w = self.d(px="102,5")[2]
        self.assertIn("düzeltilmiş görünüyor", w[0])
        self.assertIn("bedelsizi program kendisi uygular", w[0])

    def test_kapali_gun(self):
        d = tr.to_date(self.days[5])
        while d.weekday() != 5:
            d += dt.timedelta(days=1)
        self.assertIn("borsa kapalıydı", self.d(d=d)[2][0])

    def test_gercek_env(self):
        env = pf.Env()
        self.assertEqual(env.actions("EQ:TSTB"), [])                 # tahsisli artırım ortağın adedini değiştirmez
        a = env.actions("EQ:TSTA")
        self.assertEqual((a[0]["d"], a[0]["k"]), (self.split, 2.0))
        pf.add(self.pid, [self.d()[0]])
        b, t, _ = pf.view(self.pid)
        self.assertAlmostEqual(b.pos["EQ:TSTA"].qty, 20)
        self.assertAlmostEqual(t["v"][-1], 20 * 239 / 2)
        self.assertLess(max(abs(x) for x in t["r"][1:]), 0.02)       # bölünme günü sıçrama yok
        self.assertAlmostEqual(pf.bench("XU100", t["d"], "TRY", env)[-1], 10390)

    def test_sonraki_satisi_bozan_kayit(self):
        a = self.d()[0]
        s = pf.draft({"d": self.days[30], "typ": "SAT", "sym": "TSTA", "qty": 20, "px": 115})[0]
        self.assertEqual(pf.shortage(self.pid, [a, s]), [])
        self.assertTrue(pf.shortage(self.pid, [s]))
        pf.add(self.pid, [a, s])
        i = udb.val("SELECT id FROM tx WHERE typ='AL'")
        self.assertTrue(pf.shortage(self.pid, [], [i]))              # alışı silmek satışı boşa düşürür

    def test_bellek_islem_degisince_yenilenir(self):
        pf.add(self.pid, [self.d()[0]])
        a = pf.view(self.pid)[1]["v"][-1]
        udb.ex("UPDATE tx SET qty=20")
        self.assertAlmostEqual(pf.view(self.pid)[1]["v"][-1], a * 2)

    def test_eski_kod(self):
        cache.write("bist.renames", [{"old": "TSTX", "new": "TSTA", "d": self.days[10]}], "test")
        t, e, w, i = self.d(sym="TSTX")
        self.assertEqual((t["sym"], e, w), ("EQ:TSTA", [], []))
        self.assertIn("artık TSTA", i[0])

    def test_altin_eski_hisse_koduna_gitmez(self):
        """ALTIN 2014'e dek bir hissenin koduydu; bugün gram altının takma adı ve borsadaki sertifikanın kodudur."""
        inst.upsert([{"kind": "CMD", "code": "GRAMALTIN", "name": "Gram altın", "ccy": "TRY"}, {"kind": "ETF", "code": "ALTIN", "name": "Darphane Altın Sertifikası", "ccy": "TRY"}])
        cache.write("bist.renames", [{"old": "ALTIN", "new": "TSTB", "d": 20140502}], "test")
        i, d = inst.iid("ETF:ALTIN"), self.days[5]
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(inst.iid("CMD:GRAMALTIN"), d, 6500.0), (i, d, 70.0)])
        try:
            for px, w in ((None, "CMD:GRAMALTIN"), (6400, "CMD:GRAMALTIN"), (71.5, "ETF:ALTIN")):
                self.assertEqual(pf.resolve("altın", d, px)["sym"], w)
            self.assertEqual(pf.resolve("ALTIN.S1", d)["sym"], "ETF:ALTIN")
        finally:
            mdb.ex("DELETE FROM bars WHERE inst IN (?,?)", inst.iid("CMD:GRAMALTIN"), i)
            mdb.ex("DELETE FROM inst WHERE sym IN ('CMD:GRAMALTIN','ETF:ALTIN')")
            inst.clear()

    def test_ozel_varlik(self):
        t, e, _, _ = self.d(sym="ÖZEL:Çeyrek altın", px="1000", qty="3")
        self.assertEqual((t["sym"], e), ("OZEL:CEYREK_ALTIN", []))
        self.assertEqual(pf.asset(t["sym"])["name"], "Çeyrek altın")
        pf.set_manual(t["sym"], self.days[-1], 1500)
        pf.add(self.pid, [t])
        self.assertAlmostEqual(pf.view(self.pid)[1]["v"][-1], 4500)

    def test_gunun_kari(self):
        pf.add(self.pid, [self.d()[0]])
        g = pf.today_gain(*pf.view(self.pid))
        self.assertAlmostEqual(g["sym"]["EQ:TSTA"], 20 * (239 - 238) / 2)
        self.assertAlmostEqual(g["pnl"], g["sym"]["EQ:TSTA"])
        self.assertEqual((g["base"], g["day"]), (self.days[-2], self.days[-1]))
        pf.add(self.pid, [dict(self.d()[0], d=self.days[-1], qty=10, px=119, fee=0)])      # bugün alınan yalnız alış fiyatından sayılır
        g = pf.today_gain(*pf.view(self.pid))
        self.assertAlmostEqual(g["sym"]["EQ:TSTA"], 20 * 0.5 + 10 * 0.5)
        self.assertAlmostEqual(g["pnl"], g["sym"]["EQ:TSTA"])

    def test_disa_aktarilan_sembol(self):
        self.assertEqual(pf.label("EQ:TSTA"), "TSTA")
        pf.resolve("ÖZEL:Çeyrek altın")
        x = pf.label("OZEL:CEYREK_ALTIN")
        self.assertEqual((x, pf.resolve(x)["sym"]), ("ÖZEL:Çeyrek altın", "OZEL:CEYREK_ALTIN"))


class Toplu(_Depo):
    def test_basliksiz_ve_basligi_farkli(self):
        d = tr.day(self.days[5])
        r = ekstre.read(f"{d};AL;TSTA;10;205;1,5;not\n{d};Satış;TSTA;5;206,50;")["rows"]
        self.assertEqual([(x["t"]["typ"], x["t"]["qty"], x["t"]["px"], x["err"]) for x in r], [("AL", 10, 205, []), ("SAT", 5, 206.5, [])])
        r = ekstre.read(f"Hisse\tİşlem Tarihi\tA/S\tFiyat\tMiktar\tKomisyon\nTSTA\t{d}\tAlış\t205,00\t1.000\t0")["rows"]
        self.assertEqual((r[0]["n"], r[0]["t"]["qty"], r[0]["t"]["px"], r[0]["t"]["fee"]), (2, 1000, 205, 0))

    def test_hata_satirlari(self):
        d = tr.day(self.days[5])
        r = ekstre.read(f"Tarih;İşlem;Sembol;Adet;Fiyat\n{d};AL;TSTA;10;205\n99.99.2026;AL;TSTA;10;205\n{d};AL;HAYALI;10;205\n\n{d};AL;TSTB;;10")["rows"]
        self.assertEqual([bool(x["err"]) for x in r], [False, True, True, True])
        self.assertEqual([x["n"] for x in r], [2, 3, 4, 6])           # numara, yapıştırılan metindeki satırın sırasıdır
        self.assertRaises(UserError, ekstre.read, "")
        self.assertRaises(UserError, ekstre.read, "a;b\nc;d")

    def test_tutardan_fiyat(self):
        d = tr.day(self.days[5])
        r = ekstre.read(f"Tarih;İşlem;Sembol;Adet;Tutar;Komisyon\n{d};AL;TSTA;10;2052;2")["rows"]
        self.assertAlmostEqual(r[0]["t"]["px"], 205)

    def test_geri_alma(self):
        d = tr.day(self.days[5])
        r = ekstre.read(f"{d};AL;TSTA;10;205\n{d};AL;TSTB;10;10")["rows"]
        pf.add(self.pid, [x["t"] for x in r], "b1")
        self.assertEqual(udb.val("SELECT COUNT(*) FROM tx WHERE batch='b1'"), 2)


class Ekstre(_Depo):
    """Yanlış okunan sayı portföyü sessizce bozar: iki türlü okunabilen her şey önizlemede söylenmeli."""
    def setUp(self):
        super().setUp()
        self.g = f"{self.days[5] % 100:02d}.{self.days[5] // 100 % 100:02d}.{self.days[5] // 10000}"

    def r(self, text):
        x = ekstre.read(text.replace("@", self.g))
        return x["rows"], x

    def test_araci_kurum_basliklari(self):
        """“Hesap No” satırları, emir ile gerçekleşen birlikte, saatli tarih, birimli adet, “Hisse Alış”."""
        a, x = self.r("Hesap No;12345678\nMüşteri;—\n\nEmir Tarihi;Gerçekleşme Tarihi;Enstrüman;İşlem Tipi;Emir Adedi;Gerçekleşen Adet;Emir Fiyatı;Ortalama İşlem Fiyatı;İşlem Tutarı (TL);Emir No\n"
                      "01.01.2020;@ 10:32:11;TSTA;Hisse Alış;5000;1.000 Adet;210,00;205,00 TL;205.000,00;778\n01.01.2020;@ 11:02;TSTA;HİSSE SATIŞ;50;40;1;206,50;8.260,00;779")
        self.assertEqual([(q["t"]["typ"], q["t"]["d"], q["t"]["qty"], q["t"]["px"], q["err"], q["warn"]) for q in a], [("AL", self.days[5], 1000, 205, [], []), ("SAT", self.days[5], 40, 206.5, [], [])])
        self.assertIn("Emir No", x["unused"])
        self.assertIn("Emir Adedi", x["unused"])
        self.assertTrue(any("ilk" in n or "önceki 2 satır" in n for n in x["notes"]), x["notes"])

    def test_yon_sutunu_icerigine_gore_secilir(self):
        """Bir kurumda “İşlem Türü” yöndür, ötekinde emrin türü; “İşlem Tanımı” gibi bilinmeyen ad da içeriğinden bulunur."""
        a, x = self.r("Tarih;İşlem Türü;Sembol;İşlem Tipi;İşlem Durumu;Para Birimi;Emir Adedi;Gerçekleşen Adet;Ortalama İşlem Fiyatı;İşlem Ücreti;İşlem Tutarı\n@ 10:20:33;Piyasa Emri;TSTA;Alış;Gerçekleşti;TRY;50;10;205,00;1,50;2.050,00\n@ 11:20:33;Limit Emri;TSTA;Satış;Gerçekleşti;TRY;5;5;206,00;0;1.030,00")
        self.assertEqual([(q["t"]["typ"], q["t"]["qty"], q["t"]["px"], q["t"]["fee"], q["warn"]) for q in a], [("AL", 10, 205, 1.5, []), ("SAT", 5, 206, 0, [])])
        self.assertIn("İşlem Türü", x["unused"])
        a, x = self.r("Tarih;Ne Oldu;Hangi Kâğıt;Adet;Fiyat\n@;Hisse Alış;TSTA;10;205,00\n@;Hisse Satış;TSTA;5;206,00")
        self.assertEqual([q["t"]["typ"] for q in a], ["AL", "SAT"])
        self.assertTrue(any("“Ne Oldu” sütunundan" in n for n in x["notes"]) and any("“Hangi Kâğıt” sütunundan" in n for n in x["notes"]), x["notes"])

    def test_yon_yalniz_isaretteyse(self):
        a, x = self.r('Symbol,Date/Time,Quantity,T. Price,Comm/Fee\nTSTA,"@, 10:20:33",10,205.50,-1.25\nTSTA,"@, 11:20:33",-4,206.25,-1.25')
        self.assertEqual([(q["t"]["typ"], q["t"]["qty"], q["t"]["px"], q["t"]["fee"]) for q in a], [("AL", 10, 205.5, 1.25), ("SAT", 4, 206.25, 1.25)])
        self.assertTrue(any("adedi eksi" in n for n in x["notes"]))
        with self.assertRaises(UserError) as e:                       # yön hiçbir yerde yoksa alış varsayılmaz
            self.r("Tarih;Sembol;Adet;Fiyat\n@;TSTA;10;205,00")
        self.assertIn("alış mı satış mı", str(e.exception))

    def test_pdf_satirlari(self):
        """Sütunu kalmamış metin: adet × fiyat = tutar eşitliği hangi sayının ne olduğunu söyler."""
        a, x = self.r("Örnek Menkul Değerler Hesap Ekstresi\nDönem @ - @\nTarih İşlem Türü Sembol İşlem Tipi Adet Fiyat Ücret Tutar\n@ 10:20:33 Piyasa Emri TSTA Alış Gerçekleşti TRY 10 - 10 205,00 ₺ 0 2.050,00 ₺\n"
                      "@ 11:20:33 Limit Emri TSTA Satış İptal Edildi TRY 5 - 0 - 0 -\n@ 12:00 Limit Emri TSTA Satış Gerçekleşti TRY 50 - 4 206,50 1,50 824,50\n@ TSTA 100 ADET x 205,00 HİSSE ALIŞ 12,05 KOMİSYON\n@ 12:00 TSTA TSTB Alış 4 206,50 826,00\nToplam 2.050,00")
        ok = [q for q in a if q["t"]]
        self.assertEqual([(q["t"]["typ"], q["t"]["sym"], q["t"]["qty"], q["t"]["px"], q["t"]["fee"]) for q in ok], [("AL", "EQ:TSTA", 10, 205, 0), ("SAT", "EQ:TSTA", 4, 206.5, 1.5), ("AL", "EQ:TSTA", 100, 205, 12.05)])
        self.assertEqual([bool(q["warn"]) for q in ok], [False, False, True])           # tutarı yazmayan satır doğrulanamaz
        self.assertIn("birden çok sembol", next(q for q in a if q["err"])["err"][0])
        self.assertEqual(sum(1 for q in a if q["skip"]), 5)

    def test_sembolun_oteki_yazimlari(self):
        for s, w in (("TSTA.E", "EQ:TSTA"), ("TSTA.IS", "EQ:TSTA"), ("TSTA - Deneme A", "EQ:TSTA"), ("TSTA (DENEME A)", "EQ:TSTA"), ("Deneme A A.Ş.", "EQ:TSTA"), ("USD", "FX:USDTRY")):
            self.assertEqual(pf.resolve(s)["sym"], w, s)
        for s in ("TSTA - Bambaşka Şirket", "Deneme"):                  # kod ile ad çelişiyorsa ya da ad iki şirkete uyuyorsa tahmin edilmez
            self.assertRaises(UserError, pf.resolve, s)
        with self.assertRaises(UserError) as e:
            pf.resolve("TSTAR")
        self.assertIn("Rüçhan", e.exception.hint)

    def test_iptal_edilen_emir_eklenmez(self):
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat;Durum\n@;AL;TSTA;10;205;Gerçekleşti\n@;AL;TSTA;10;205;İptal Edildi\n@;AL;TSTA;10;205;Reddedildi\n@;AL;TSTA;10;205;BEKLEMEDE\n@;AL;TSTA;10;205;Kısmen Gerçekleşti")
        self.assertEqual([bool(q["skip"]) for q in a], [False, True, True, True, False])
        self.assertIn("kısmen", tr.lower(a[4]["warn"][0]))

    def test_fazla_hucre_hata(self):
        """Virgülle ayrılmış tabloda 143,50 iki hücreye bölünür; fiyat 143 diye kaydedilmemeli."""
        a, _ = self.r("Tarih,İşlem,Sembol,Adet,Fiyat\n@,AL,TSTA,10,205,50")
        self.assertIsNone(a[0]["t"])
        self.assertIn("fazla hücre", a[0]["err"][0])
        a, _ = self.r("Tarih,İşlem,Sembol,Adet,Fiyat\n@,AL,TSTA,10,205")
        self.assertIn("kuruşu yok", a[0]["warn"][0])
        a, _ = self.r('Tarih,İşlem,Sembol,Adet,Fiyat\n@,AL,TSTA,"1.000","205,50"')
        self.assertEqual((a[0]["t"]["qty"], a[0]["t"]["px"], a[0]["warn"]), (1000, 205.5, []))

    def test_sayi_yazimi_tablodan_bulunur(self):
        a, x = self.r("Date;Side;Symbol;Quantity;Price\n@;Buy;TSTA;1,000;205.50\n@;Buy;TSTA;2,500;206.25")
        self.assertEqual([(q["t"]["qty"], q["t"]["px"]) for q in a], [(1000, 205.5), (2500, 206.25)])
        self.assertTrue(any("İngilizce" in n for n in x["notes"]))
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat\n@;AL;TSTA;1.000;205,50")
        self.assertEqual((a[0]["t"]["qty"], a[0]["t"]["px"], a[0]["warn"]), (1000, 205.5, []))
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat\n@;AL;TSTA;1,000;205")                # kuruşu olmayan tabloda 1,000 bin de olabilir
        self.assertIn("iki türlü okunabilir", " ".join(a[0]["warn"]))
        a, _ = self.r("Date;Side;Symbol;Quantity;Price\n@;Buy;TSTA;1.000;205.50")          # İngilizce tabloda 1.000 birdir
        self.assertEqual(a[0]["t"]["qty"], 1)

    def test_tutar_tutmuyorsa_hata(self):
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat;Tutar;Komisyon\n@;AL;TSTA;1;205;205.000;0\n@;AL;TSTA;1.000;205;205.205;205\n@;AL;TSTA;1.000;205;205.000;205\n@;AL;TSTA;1.000;205;150.000;0")
        self.assertIn("1.000 kat", a[0]["err"][0])
        self.assertEqual([q["err"] for q in a[1:3]], [[], []])            # komisyon dahil ya da hariç yazılabilir
        self.assertIn("tutmuyor", a[3]["err"][0])

    def test_valor_islem_tarihini_ezmez(self):
        a, x = self.r("Valör;Tarih;İşlem;Sembol;Adet;Fiyat\n01.01.2020;@;AL;TSTA;10;205")
        self.assertEqual(a[0]["t"]["d"], self.days[5])
        self.assertIn("Valör", x["unused"])
        a, x = self.r("Valör;İşlem;Sembol;Adet;Fiyat\n@;AL;TSTA;10;205")
        self.assertEqual(a[0]["t"]["d"], self.days[5])
        self.assertTrue(any("valör günü kullanıldı" in n for n in x["notes"]))

    def test_amerikan_tarihi(self):
        d = self.days[5]
        us = f"{d // 100 % 100}/{d % 100}/{d // 10000}"
        a, x = self.r(f"Date;Side;Symbol;Quantity;Price\n{us};Buy;TSTA;10;205.50\n1/31/2020;Buy;TSTB;10;10.00")
        self.assertEqual(a[0]["t"]["d"], d)
        self.assertTrue(any("ay/gün/yıl" in n for n in x["notes"]))
        _, x = self.r("Date;Side;Symbol;Quantity;Price\n03/12/2020;Buy;TSTA;10;205.50")
        self.assertTrue(any("gün/ay/yıl olarak okundu" in n for n in x["notes"]))

    def test_gereksiz_satirlar(self):
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat;Tutar\n@;AL;TSTA;10;205;2050\n@;Bedelsiz Pay Girişi;TSTA;10;0;0\nToplam;;;;;2050\nTarih;İşlem;Sembol;Adet;Fiyat;Tutar\n;;;;;2050")
        self.assertEqual([bool(q["skip"]) for q in a], [False, True, True, True, True])
        self.assertEqual(len(a), 5)

    def test_eksi_ve_sifir(self):
        a, _ = self.r("Tarih;İşlem;Sembol;Adet;Fiyat;Tutar\n@;SAT;TSTA;-10;205;2050\n@;AL;TSTA;(10);205;-2050\n@;AL;TSTA;10;0;\n@;AL;TSTA;10;-205;")
        self.assertEqual((a[0]["t"]["qty"], a[0]["warn"]), (10, []))       # ekstre satışı eksiyle yazar
        self.assertIn("eksi yazılmış", a[1]["warn"][0])
        self.assertIn("sıfır", a[2]["err"][0])
        self.assertIn("eksi olamaz", a[3]["err"][0])

    def test_tur_adlari(self):
        for s, w in (("Hisse Alış", "AL"), ("Alış - Normal Emir", "AL"), ("Pay Senedi Satım İşlemi", "SAT"), ("Satın Alma", "AL"), ("Nakit Temettü Ödemesi", "TEMETTU"), ("Gelen EFT", "PARA_GIR"), ("Giden Havale", "PARA_CIK"),
                     ("Alış Komisyonu", "MASRAF"), ("Alış/Satış", None), ("Açığa Satış", None), ("Bedelli", "BEDELLI"), ("Virman", None)):
            self.assertEqual(pf.typ_of(s), w, s)


class Kayit(_Depo):
    """Kayıt kaybettiren ya da portföyü bozan yollar: eski form, eşzamanlı istek, geri alma."""
    def setUp(self):
        super().setUp()
        fn.load_all()
        udb.ex("DELETE FROM kv WHERE k='pf.draft'")
        self.g = tr.iso(self.days[5])

    def form(self, **k):
        return dict({"pf": self.pid, "typ": "AL", "d": self.days[5], "sym": "TSTA", "qty": "10", "px": "205", "fee": "0"}, **k)

    def yapistir(self, satirlar, **k):
        fn.ACTIONS["tx_paste"]({"pf": self.pid, "text": "Tarih;İşlem;Sembol;Adet;Fiyat;Komisyon\n" + satirlar})
        return fn.ACTIONS["tx_commit"](dict({"pf": self.pid}, **k))

    def n(self):
        return udb.val("SELECT COUNT(*) FROM tx")

    def test_ozdes_iki_dolum_iki_kayittir(self):
        self.yapistir(f"{self.g};AL;TSTA;10;205;1\n{self.g};AL;TSTA;10;205;1")
        self.assertEqual(self.n(), 2)
        with self.assertRaises(UserError):                            # aynı tablo yeniden yapıştırılınca eklenecek satır kalmaz
            self.yapistir(f"{self.g};AL;TSTA;10;205;1\n{self.g};AL;TSTA;10;205;1")
        self.yapistir(f"{self.g};AL;TSTA;10;205;1\n{self.g};AL;TSTA;10;205;1\n{self.g};AL;TSTA;10;205;1")
        self.assertEqual(self.n(), 3)

    def test_uyarili_satir_istenmeden_eklenmez(self):
        r = self.yapistir(f"{self.g};AL;TSTA;10;205;1\n{self.g};AL;TSTA;10;900;1")
        self.assertEqual(self.n(), 1)
        self.assertIn("1 satır eklenmedi", r["msg"])
        self.yapistir(f"{self.g};AL;TSTA;10;900;1", warn=True)
        self.assertEqual(self.n(), 2)

    def test_eski_form_yeni_kaydi_ezmez(self):
        fn.ACTIONS["tx_save"](self.form())
        i = udb.val("SELECT id FROM tx")
        q = next(b for b in fn.run("ISL", {"id": str(i)})["blocks"] if b["t"] == "form")
        rev = next(f["value"] for f in q["fields"] if f["id"] == "rev")
        fn.ACTIONS["tx_save"](self.form(id=i, qty="20", rev=rev))           # öteki sekme
        with self.assertRaises(UserError) as e:
            fn.ACTIONS["tx_save"](self.form(id=i, qty="30", rev=rev))
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(udb.val("SELECT qty FROM tx WHERE id=?", i), 20)

    def test_eski_not_formu(self):
        fn.ACTIONS["note_save"]({"title": "a", "body": "ilk"})
        i = udb.val("SELECT MAX(id) FROM notes")
        try:
            rev = next(f["value"] for b in fn.run("NOT", {"id": str(i)})["blocks"] if b["t"] == "form" for f in b["fields"] if f["id"] == "rev")
            fn.ACTIONS["note_save"]({"id": i, "title": "a", "body": "telefondan", "rev": rev})
            self.assertRaises(UserError, fn.ACTIONS["note_save"], {"id": i, "title": "a", "body": "bilgisayardan", "rev": rev})
            self.assertEqual(udb.val("SELECT body FROM notes WHERE id=?", i), "telefondan")
        finally:
            udb.ex("DELETE FROM notes WHERE id=?", i)

    def test_eszamanli_satislar_eldekini_asamaz(self):
        fn.ACTIONS["tx_save"](self.form())
        out = []

        def sat():
            try:
                fn.ACTIONS["tx_save"](self.form(typ="SAT", d=self.days[6], px="206"))
                out.append(1)
            except UserError:
                out.append(0)
        ts = [threading.Thread(target=sat) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual((sum(out), len(out)), (1, 6))
        self.assertAlmostEqual(udb.val("SELECT SUM(CASE typ WHEN 'AL' THEN qty ELSE -qty END) FROM tx"), 0)

    def test_toplu_geri_alma_satisi_acikta_birakmaz(self):
        self.yapistir(f"{self.g};AL;TSTA;10;205;1")
        k = udb.val("SELECT batch FROM tx")
        fn.ACTIONS["tx_save"](self.form(typ="SAT", d=self.days[6], px="206"))
        with self.assertRaises(UserError) as e:
            fn.ACTIONS["tx_undo"]({"batch": k})
        self.assertIn("Geri alınamaz", str(e.exception))
        self.assertEqual(self.n(), 2)
        udb.ex("DELETE FROM tx WHERE typ='SAT'")
        r = fn.ACTIONS["tx_undo"]({"batch": k})
        f = max(paths.BACKUP.glob("user-*-silme-oncesi.db"))
        self.assertIn(f.name, r["msg"])
        c = sqlite3.connect(str(f))
        self.assertEqual((self.n(), c.execute("SELECT COUNT(*) FROM tx").fetchone()[0]), (0, 1))
        c.close()

    def test_silmeden_once_yedek_en_cok_on(self):
        for i in range(12):
            db.before_delete()
        self.assertEqual(len(list(paths.BACKUP.glob("user-*-silme-oncesi.db"))), 10)
        self.assertFalse([p for p in db.daily_backups() if "silme" in p.name])      # günlük yedek sayılmaz, bozulunca dönülecek yedek olmaz

    def test_formda_eksi_ve_sifir(self):
        for k in ({"qty": "-10"}, {"px": "-205"}, {"px": "0"}, {"fee": "-5"}):
            self.assertRaises(UserError, fn.ACTIONS["tx_save"], self.form(ok=True, **k))
        self.assertEqual(self.n(), 0)
        with self.assertRaises(UserError) as e:
            fn.ACTIONS["tx_save"](self.form(fee="900"))
        self.assertIn("Komisyon", str(e.exception))
        with self.assertRaises(UserError) as e:
            fn.ACTIONS["tx_save"]({"pf": self.pid, "typ": "PARA_GIR", "d": self.days[5], "amt": "100", "ccy": "USD", "fx": "4,05"})
        self.assertIn("Kur o günün kurundan uzak", str(e.exception))


class Sayi(unittest.TestCase):
    def test_tarih(self):
        for s in ("24.12.2026", "24.12.26", "2026-12-24", "24 Ara 2026", "24 Aralık 2026", "24/12/2026 14:35"):
            self.assertEqual(pf.day_of(s), 20261224, s)
        self.assertRaises(ValueError, pf.day_of, "dün")

    def test_num(self):
        for s, w in (("1.234,56", 1234.56), ("1234.56", 1234.56), ("1,234.56", 1234.56), ("340.25", 340.25), ("1.000", 1000), ("12,5 TL", 12.5), ("₺3.400,10", 3400.1), ("", None), ("abc", None), ("0,5", 0.5), ("1.234.567", 1234567), (5, 5)):
            self.assertEqual(pf.num(s), w, s)

    def test_tur_sozcukleri(self):
        for s, w in (("Alış", "AL"), ("SATIŞ", "SAT"), ("Buy", "AL"), ("kâr payı", "TEMETTU"), ("Para Yatırma", "PARA_GIR"), ("VIRMAN_GIR", "VIRMAN_GIR"), ("Bedelli", "BEDELLI"), ("hiç", None)):
            self.assertEqual(pf.typ_of(s), w, s)


# --- risk ------------------------------------------------------------------------------------------------------------------
class Agirlik(unittest.TestCase):
    """Öneriler, elle çözülebilen örneklerle."""
    S = [[0.04, 0.006, 0.0], [0.006, 0.09, 0.0], [0.0, 0.0, 0.16]]

    def test_faiz_olculeri_birbirinin_tersi(self):
        for g in (0.05, 0.4765, 1.2):
            self.assertAlmostEqual(risk.compound(risk.simple(g)), g)
        self.assertAlmostEqual(risk.simple(0.4765), 0.39, 3)
        self.assertLess(risk.compound(0.4, 0.3), risk.compound(0.4))   # oynaklık bileşik büyümeyi aşındırır

    def test_en_dusuk_risk_iki_varlik(self):
        s = [r[:2] for r in self.S[:2]]
        w = risk.suggest("minvar", [0.1, 0.2], s, 0.05, 1.0)
        self.assertAlmostEqual(w[0], (0.09 - 0.006) / (0.04 + 0.09 - 0.012), 6)
        self.assertAlmostEqual(sum(w), 1)

    def test_en_yuksek_sharpe_kosegen(self):
        s = [[0.04, 0, 0], [0, 0.09, 0], [0, 0, 0.16]]
        mu, rf = [0.15, 0.20, 0.25], 0.05                             # ağırlık (getiri − faiz) ÷ varyans ile orantılı
        z = [0.10 / 0.04, 0.15 / 0.09, 0.20 / 0.16]
        for a, b in zip(risk.suggest("sharpe", mu, s, rf, 1.0), z):
            self.assertAlmostEqual(a, b / sum(z), 4)

    def test_sinir_asilmaz(self):
        for aim in risk.AIMS:
            w = risk.suggest(aim, [0.5, 0.1, 0.1], self.S, 0.05, 0.4)
            self.assertLessEqual(max(w), 0.4 + 1e-9, aim)
            self.assertAlmostEqual(sum(w), 1, 9, aim)
            self.assertGreaterEqual(min(w), 0, aim)

    def test_faizi_gecen_karisim_yoksa_sharpe_onerilmez(self):
        self.assertIsNone(risk.suggest("sharpe", [0.1, 0.2, 0.3], self.S, 0.4, 1.0))
        self.assertIsNone(risk.suggest("sharpe", [0.1, 0.1, 0.5], self.S, 0.4, 0.4))      # tek başına geçiyor, sınırla geçemiyor

    def test_etkin_sinir(self):
        mu = [0.1, 0.2, 0.3]
        f = risk.frontier(mu, self.S, 1.0)
        for a, b in zip(f, f[1:]):
            self.assertGreater(b[1], a[1])
            self.assertGreaterEqual(b[0], a[0] - 1e-9)
        self.assertAlmostEqual(f[0][0], math.sqrt(stats.port_var(risk.suggest("minvar", mu, self.S, 0, 1.0), self.S)), 6)
        self.assertAlmostEqual(f[-1][1], 0.3, 6)
        rnd = random.Random(1)
        for _ in range(300):                                        # hiçbir rastgele karışım sınırın üstünde olamaz
            z = [rnd.random() for _ in mu]
            w = [x / sum(z) for x in z]
            v, g = math.sqrt(stats.port_var(w, self.S)), sum(a * b for a, b in zip(w, mu))
            self.assertLessEqual(g, max((y for x, y in f if x <= v), default=0) + 0.03)

    def test_sinirlama_oranla_dagitir(self):
        self.assertEqual([round(x, 6) for x in risk.capped([0.7, 0.2, 0.1], 0.5)], [0.5, 0.333333, 0.166667])

    def test_ima_edilen_getiri(self):
        b = [0.01, -0.02, 0.015, 0.0, 0.005] * 20
        r = [[2 * x for x in b], [0.0001] * 100]
        mu = risk.expected("ima", r, b, 0.3, 0.05)
        self.assertAlmostEqual(mu[0], 0.4)
        self.assertAlmostEqual(mu[1], 0.3)

    def test_kucultulmus_getiri_ortalamaya_yaklasir(self):
        rnd = random.Random(2)
        r = [[rnd.gauss(m, 0.02) for _ in range(250)] for m in (0.001, 0.002, 0.0)]
        a, b = risk.expected("tarih", r, r[0], 0, 0), risk.expected("kucuk", r, r[0], 0, 0)
        self.assertLess(max(b) - min(b), max(a) - min(a))
        self.assertEqual(sorted(range(3), key=lambda i: a[i]), sorted(range(3), key=lambda i: b[i]))


def _hist(n=400, seed=5):
    rnd = random.Random(seed)
    days = [tr.ymd(dt.date(2024, 1, 1) + dt.timedelta(days=i)) for i in range(n + 1)]
    m = [rnd.gauss(0.001, 0.015) for _ in range(n)]
    return risk.Hist(days, {risk.BENCH: m, "A": [x + rnd.gauss(0, 0.01) for x in m], "B": [rnd.gauss(0.001, 0.02) for _ in m], "C": [0.5 * x + rnd.gauss(0, 0.02) for x in m]}, {})


class Sinama(unittest.TestCase):
    def test_gelecege_bakmaz(self):
        h = _hist()
        n = len(h.days) - 1
        k = 252 + (n - 252) % 63 + 63                                  # ikinci dönemin başı
        h2 = risk.Hist(h.days, {s: r[:k] + [-x for x in r[k:]] for s, r in h.r.items()}, {})
        z = lambda q: risk.walk(q, ["A", "B", "C"], {"A": 0.5, "B": 0.5}, "tarih", [0.0] * n, 0.05, 0.6)
        a, b = z(h), z(h2)
        for key in a.r:
            self.assertEqual(a.r[key][:63], b.r[key][:63], key)
            self.assertNotEqual(a.r[key][63:], b.r[key][63:], key)
        self.assertEqual((a.n, a.days[-1]), (2, h.days[-1]))

    def test_sabit_agirlik_elle(self):
        h = _hist(315)
        w = risk.walk(h, ["A", "B"], {"A": 1.0}, "ima", [0.0] * 315, 0.05, 1.0, cost=0.0)
        self.assertEqual([round(x, 12) for x in w.r["bugun"]], [round(x, 12) for x in h.r["A"][252:]])
        w = risk.walk(h, ["A", "B"], {"A": 1.0}, "ima", [0.0] * 315, 0.05, 1.0, cost=0.001)
        self.assertAlmostEqual(w.r["bugun"][0], h.r["A"][252] - 0.001)  # ilk alış da maliyetlidir

    def test_kisa_gecmis(self):
        self.assertIsNone(risk.walk(_hist(300), ["A", "B"], {}, "ima", [0.0] * 300, 0.05, 1.0))

    def test_risk_paylari_yuz(self):
        h = _hist()
        self.assertAlmostEqual(sum(risk.shares({"A": 0.5, "B": 0.3, "C": 0.1}, h).values()), 100)

    def test_en_kotu_donemler_ust_uste_binmez(self):
        r = [0.0, -0.1, -0.1, 0.05, 0.0, -0.08, 0.0, 0.0]
        x = risk.worst(list(range(9)), r, 2, 2)
        self.assertEqual([(a, b) for a, b, _ in x], [(1, 3), (4, 6)])
        self.assertAlmostEqual(x[0][2], -19)


class Benzetim(unittest.TestCase):
    R = [random.Random(3).gauss(0.001, 0.012) for _ in range(750)]

    def test_oynaklik_yoksa_faiz_hesabi(self):
        p = risk.paths([0.0] * 300, 24, 1000, 0, 0.21, n=50)
        self.assertAlmostEqual(p["q"][50][-1], 1464.1, 6)                # iki yıl
        k = 1.21 ** (1 / 12)
        p = risk.paths([0.0] * 300, 12, 1000, 100, 0.21, n=50)
        self.assertAlmostEqual(p["q"][5][-1], 1000 * k ** 12 + 100 * (k ** 12 - 1) / (k - 1), 6)
        self.assertEqual((p["loss"][-1], p["zero"], p["hit"]), (0, 0, None))

    def test_tohum_sabit(self):
        a, b = (risk.paths(self.R, 24, 1000, 0, 0.1, n=300) for _ in range(2))
        self.assertEqual(a["end"], b["end"])
        self.assertNotEqual(a["end"], risk.paths(self.R, 24, 1000, 0, 0.1, n=300, seed=8)["end"])

    def test_ortanca_varsayimi_izler(self):
        for mode in ("blok", "normal"):
            p = risk.paths(self.R, 60, 1000, 0, 0.10, mode, n=4000)
            self.assertAlmostEqual((p["q"][50][-1] / 1000) ** (1 / 5) - 1, 0.10, delta=0.012, msg=mode)
            self.assertEqual([p["q"][k][-1] for k in (5, 25, 50, 75, 95)], sorted(p["q"][k][-1] for k in (5, 25, 50, 75, 95)))

    def test_hedef(self):
        p = risk.paths(self.R, 36, 1000, 0, 0.1, n=500, target=1300)
        self.assertAlmostEqual(p["hit"], sum(1 for x in p["end"] if x >= 1300) / 5)
        self.assertGreaterEqual(p["ever"], p["hit"])

    def test_baska_varsayim_yeniden_benzetimle_ayni(self):
        r = [0.01 if i % 3 else -0.014 for i in range(400)]
        P, Q = risk.paths(r, 36, 100, 0, 0.08, n=600, target=130), risk.paths(r, 36, 100, 0, 0.12, n=600, target=130)
        z = risk.regrow(P, (1.12 / 1.08) ** 3, 100, 130)
        for p in (5, 50, 95):
            self.assertAlmostEqual(z["q"][p][-1], Q["q"][p][-1], 6)
        self.assertAlmostEqual(z["loss"][-1], Q["loss"][-1])
        self.assertAlmostEqual(z["hit"], Q["hit"])

    def test_cekis_parayi_bitirir(self):
        p = risk.paths(self.R, 36, 1000, -50, 0.0, n=300)
        self.assertEqual((p["zero"], p["gone"][-1], p["end"][-1]), (100, 100, 0))
        self.assertEqual(p["gone"][0], 0)
        self.assertEqual(p["gone"], sorted(p["gone"]))


class Donemler(unittest.TestCase):
    def test_donem_tepe_ve_dip_gunu(self):
        px = {20260301 + i: p for i, p in enumerate((100, 104, 110, 100, 92, 95, 90, 97, 99))}
        env = Sahte({"IDX:X": px})
        self.assertEqual(risk.span(risk.Window("x", "", 20260301, 20260309, "IDX:X", -1), env), (20260303, 20260307))
        self.assertIsNone(risk.span(risk.Window("x", "", 20200101, 20200120, "IDX:X", -1), env))

    def test_vadelide_maruz_tutar(self):
        env = Sahte({"FUT1": {D1: 10, D2: 12}, "A": {D1: 10, D2: 10}})
        b = pf.build([T(D1, "AL", "FUT1", 3, 10), T(D1, "AL", "A", 100, 10)], env)
        x, base = risk.exposure(b, pf.timeline(b, env), env)
        self.assertEqual([(i.sym, i.e) for i in x], [("FUT1", 3600), ("A", 1000)])
        self.assertAlmostEqual(base, sum(i.v for i in x) + 3600)      # nakit izlenmiyorsa payda sözleşme büyüklüğünü de içerir


class Faiz(unittest.TestCase):
    """Benzetimin risksiz faizi ve enflasyonu: veri yoksa yedeği, o da yoksa boş."""

    def free(self, real, spare=(40.0, "TLREF"), **son):
        with mock.patch.object(bonds, "days", lambda: []), mock.patch.object(series, "last", lambda k, **_: {"v": son[k.replace(".", "_")]} if k.replace(".", "_") in son else None):
            return risk.free(5, real, spare)

    def test_tahvil_egrisi_yoksa_yedek_faiz(self):
        y, why = self.free(False)
        self.assertAlmostEqual(y, 0.40)
        self.assertIn("TLREF", why)

    def test_faiz_hic_yoksa_bos(self):
        self.assertEqual(self.free(False, (0.0, "yok")), (None, ""))
        self.assertEqual(self.free(True, (0.0, "yok"), BEK12=25.0), (None, ""))

    def test_reelde_once_beklenti_sonra_gerceklesen_dusulur(self):
        y, why = self.free(True, BEK12=25.0, TUFE_Y=30.0)
        self.assertAlmostEqual(y, 1.40 / 1.25 - 1)
        self.assertIn("beklentisi", why)
        y, why = self.free(True, TUFE_Y=30.0)
        self.assertAlmostEqual(y, 1.40 / 1.30 - 1)
        self.assertIn("son 12 ayın", why)
        self.assertEqual(self.free(True), (None, ""))                                    # enflasyonu bilinmeyen faize reel denmez

    def test_enflasyon_gunlerin_hepsini_kapsamiyorsa_bos(self):
        for f, want in ((lambda d: 100.0 + d, [1.01 * 101 / 102 - 1, 0.98 * 102 / 103 - 1]), (lambda d: None, None), (lambda d: 100.0 if d > 1 else None, None)):
            with mock.patch.object(series, "cpi_daily", lambda f=f: f):
                r = risk.real([1, 2, 3], [0.01, -0.02])
            self.assertEqual(r if r is None else [round(x, 12) for x in r], want if want is None else [round(x, 12) for x in want])


class Fark(unittest.TestCase):
    """XU100 ile farkın kaynakları: endeks iki sektörden kurulur, sonuç elle bellidir."""
    PX = {"A": {D1: 10, D2: 11, D3: 11}, "B": {D1: 10, D2: 9, D3: 9.9}, "G": {D1: 10, D2: 10, D3: 10.5}}

    class Env(Sahte):
        def asset(self, s):
            return dict(super().asset(s), sector={"A": "Banka", "B": "Sanayi"}.get(s), kind="CMD" if s == "G" else "EQ")

    def calc(self, tx, ev=None):
        env = self.Env(self.PX, ev=ev)
        ix, sec, v = [100.0], {}, {"A": 60.0, "B": 40.0}               # endeks: başta %60 A, %40 B, sonra kendi haline bırakılmış
        for a, b in ((D1, D2), (D2, D3)):
            tot = sum(v.values())
            r = {s: self.PX[s][b] / self.PX[s][a] - 1 for s in v}
            sec[b] = {{"A": "Banka", "B": "Sanayi"}[s]: (v[s] / tot, r[s]) for s in v}
            v = {s: v[s] * (1 + r[s]) for s in v}
            ix.append(sum(v.values()))
        b = pf.build(tx, env)
        with mock.patch.object(risk, "index_sectors", lambda *_: sec), mock.patch.object(pf, "bench", lambda *_: ix):
            return risk.attribution(b, pf.timeline(b, env), env, D1)

    def test_endeksin_aynisi(self):
        q = self.calc([T(D1, "AL", "A", 60, 10), T(D1, "AL", "B", 40, 10)])
        for x in [q["tot"], q["rest"], q["off"], q["div"]] + [z for s in q["src"] for z in (s.alloc, s.pick)]:
            self.assertAlmostEqual(x, 0)

    def test_tek_sektor_yalniz_dagilim(self):
        q = self.calc([T(D1, "AL", "A", 10, 10)])
        self.assertAlmostEqual(q["rp"], 10)
        self.assertAlmostEqual(q["rb"], (60 * 1.1 + 40 * 0.99) - 100)
        self.assertAlmostEqual(sum(s.alloc for s in q["src"]), q["tot"])
        self.assertAlmostEqual(sum(s.pick for s in q["src"]), 0)
        self.assertAlmostEqual(q["rest"], 0)

    def test_endeks_disi_ve_temettu(self):
        q = self.calc([T(D1, "AL", "G", 10, 10)])
        self.assertAlmostEqual(q["off"], q["tot"] - sum(s.alloc + s.pick for s in q["src"]))
        self.assertAlmostEqual(q["woff"], 100)
        q = self.calc([T(D1, "AL", "A", 10, 10)], {"A": [{"d": D2, "cash": 1, "net": 1}]})
        self.assertAlmostEqual(q["div"], 10 * 105.6 / 102)              # hisse başı 1 TL, ertesi günün endeks getirisiyle büyümüş
        self.assertAlmostEqual(q["rest"], 0)


class FonGecikmesi(unittest.TestCase):
    def test_fiyat_dayandigi_gune_yazilir(self):
        """Fonun D günü ilan edilen fiyatı bir önceki işlem gününün kapanışına dayanır."""
        ds = [_gun(1)]
        while len(ds) < 6:
            ds.insert(0, cal.prev_trading_day(ds[0]))
        x = risk.level("FON:X", ds, Sahte({"FON:X": {d: 10.0 + i for i, d in enumerate(ds)}}))
        self.assertEqual(x, [11.0, 12.0, 13.0, 14.0, 15.0, 15.0])


class EskiAltin(unittest.TestCase):
    def test_fonla_uzatilir(self):
        env = pf.Env()
        env._s["CMD:GRAMALTIN"], env._s["ETF:GLDTR"] = ([20180702, 20180703], [200.0, 204.0]), ([20160701, 20180629, 20180702], [10.0, 16.0, 20.0])
        self.assertAlmostEqual(1 / env.unit("ALTIN", 20160705), 100)
        self.assertAlmostEqual(1 / env.unit("ALTIN", 20180702), 200)
        self.assertIsNone(env.unit("ALTIN", 20160101))
        self.assertIsNone(env.unit("ALTIN", 20170601))                # bayat fiyat kullanılmaz


class KayitliOlaylar(_Depo):
    """Kayıttaki sermaye işlemlerinin ortağın pay sayısına etkisi. TSTB'nin fiyatı 10 TL, olay günü 30. gün."""

    def olay(self, sonra=10.0, **k):
        d = self.days[30]
        r = dict({"code": "TSTB", "d": d, "typ": "AZALTIM", "paid": 0, "bonus": 0, "cash": 0, "cash_net": 0, "price": None, "cap0": None, "cap1": None, "src": "isy", "factor": None}, **k)
        mdb.ex(f"INSERT INTO ca({','.join(r)}) VALUES({','.join('?' * len(r))})", *r.values())
        mdb.ex("UPDATE bars SET o=?,h=?,l=?,c=? WHERE inst=? AND d>=?", sonra, sonra, sonra, sonra, inst.iid("EQ:TSTB"), d)
        ca.clear()
        return {e["typ"]: e for e in pf.Env().actions("EQ:TSTB")}

    def tearDown(self):
        mdb.ex("DELETE FROM ca WHERE code='TSTB' AND typ<>'TAHSISLI'")
        mdb.ex("UPDATE bars SET o=10,h=10.2,l=9.8,c=10 WHERE inst=?", inst.iid("EQ:TSTB"))
        ca.clear()

    def test_geri_alinan_paylarin_iptali_adedi_degistirmez(self):
        self.assertEqual(self.olay(paid=-0.05), {})

    def test_azaltim_payi_azaltir(self):
        self.assertAlmostEqual(self.olay(25.0, paid=-0.6)["AZALTIM"]["k"], 0.4)

    def test_fiyat_sicramadiysa_adet_degismez(self):
        self.assertEqual(self.olay(paid=-0.6), {})

    def test_azaltimla_ayni_gun_bedelli(self):
        self.olay(10.5, typ="BEDELLI", paid=1.0)                       # %50 azaltım 10 → 20, ardından 1 TL'den bire bir bedelli → 10,5: fiyat neredeyse aynı kalır
        q = self.olay(10.5, paid=-0.5)
        self.assertAlmostEqual(q["AZALTIM"]["k"], 0.5)
        self.assertEqual([e["typ"] for e in pf.Env().actions("EQ:TSTB")], ["AZALTIM", "BEDELLI"])
        b = pf.build([dict(self.d(sym="TSTB", qty="100", px="10")[0], id=1)])
        self.assertAlmostEqual(b.pos["EQ:TSTB"].qty, 50)
        self.assertAlmostEqual(next(a["q"] for a in b.acts if a["k"] == "bedelli"), 50)      # hak, azalan paya göredir

    def test_kismi_bolunme(self):
        q = self.olay(40.0, typ="KISMI BOLUNME", cap0=1000, cap1=200, factor=4.0)
        self.assertAlmostEqual(q["KISMI BOLUNME"]["k"], 0.2)
        b = pf.build([dict(self.d(sym="TSTB", qty="100", px="10")[0], id=1)])
        self.assertAlmostEqual(b.pos["EQ:TSTB"].qty, 20)
        self.assertIn("Virman girişi", " ".join(a["t"] for a in b.acts))

    def test_uclu_islem(self):
        q = self.olay(5.0, typ="BEDELLI+BEDELSIZ+TEMETTU", paid=0.5, bonus=0.5, cash=0.4, cash_net=0.34)
        self.assertEqual([(e["k"], e["paid"], e["cash"], e["net"]) for e in q.values()], [(1.5, 0.5, 0.4, 0.34)])

    def test_ortagi_ilgilendirmeyenler(self):
        for t in ("TAHSISLI", "BIRLESME", "HALKA ARZ", "IKINCIL ARZ", "IPTAL"):
            self.assertNotIn(t, self.olay(typ=t, paid=0.5) if t != "TAHSISLI" else {})

    def test_bedellinin_fiyati_kapdan(self):
        self.olay(8.0, typ="BEDELLI", paid=1.0, price=6.0, src="KAP 1")
        t, err, _, info = pf.draft({"d": self.days[33], "typ": "BEDELLI", "sym": "TSTB", "qty": "10"})
        self.assertEqual((err, t["px"]), ([], 6.0))
        self.assertIn("6,00", " ".join(info))
        mdb.ex("UPDATE ca SET src='isy' WHERE code='TSTB' AND typ='BEDELLI'")                    # bu kaynakta alan toplam tutardır
        self.assertEqual(pf.draft({"d": self.days[33], "typ": "BEDELLI", "sym": "TSTB", "qty": "10"})[0]["px"], 1.0)


class HakGunu(_Depo):
    """Hak kullanım günü, yeni fiyat oluşmadan: adet değişmiştir ama eldeki son fiyat eskidir. Portföy ne ikiye katlanmalı ne de temettü kadar şişmeli."""

    def setUp(self):
        super().setUp()
        self.today = cal.next_trading_day(self.days[-1])
        p = mock.patch.object(cal, "today", lambda: self.today)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(ca.clear)
        self.addCleanup(lambda: mdb.ex("DELETE FROM ca WHERE src='sınama'"))

    def olay(self, code, d, typ, bonus=0.0, cash=0.0, net=0.0):
        mdb.ex("INSERT INTO ca(code,d,typ,paid,bonus,cash,cash_net,src) VALUES(?,?,?,0,?,?,?,'sınama')", code, d, typ, bonus, cash, net)
        ca.clear()

    def al(self, sym, px, d=None):
        t, err, warn, _ = self.d(d=d or self.days[-4], sym=sym, qty="10", px=str(px), fee="0")
        self.assertEqual((err, warn), ([], []))
        pf.add(self.pid, [t])

    def test_bedelsiz_sabahi(self):
        self.al("TSTA", 118)
        self.olay("TSTA", self.today, "BEDELSIZ", bonus=1.0)
        b, t, env = pf.view(self.pid)
        self.assertEqual((b.pos["EQ:TSTA"].qty, t["end"]), (20, self.today))
        self.assertAlmostEqual(t["v"][-1], 1195)                                       # 10 × 119,5 = 20 × 59,75
        self.assertAlmostEqual(env.quote("EQ:TSTA")["px"], 59.75)
        self.assertAlmostEqual(t["r"][-1], 0)

    def test_temettu_sabahi(self):
        self.al("TSTB", 10)
        self.olay("TSTB", self.today, "TEMETTU", cash=1.0, net=0.85)
        b, t, _ = pf.view(self.pid)
        self.assertAlmostEqual(t["v"][-1], 90)
        self.assertAlmostEqual(t["v"][-1] - t["net"][-1], -1.5)                        # yalnız stopaj
        self.assertAlmostEqual(pf.today_gain(b, t, pf.Env())["pnl"], -1.5)

    def test_durdurulmus_hissede_bedelsiz(self):
        i, gap = inst.iid("EQ:TSTB"), self.days[30:34]
        old = mdb.tuples("SELECT inst,d,o,h,l,c,v,val,src FROM bars WHERE inst=? AND d>=?", i, gap[0])
        mdb.ex("DELETE FROM bars WHERE inst=? AND d BETWEEN ? AND ?", i, gap[0], gap[-1])
        mdb.ex("UPDATE bars SET o=5,h=5,l=5,c=5 WHERE inst=? AND d>?", i, gap[-1])
        try:
            self.al("TSTB", 10, self.days[25])
            self.olay("TSTB", gap[1], "BEDELSIZ", bonus=1.0)
            b, t, _ = pf.view(self.pid)
            self.assertEqual(b.pos["EQ:TSTB"].qty, 20)
            for v in t["v"]:
                self.assertAlmostEqual(v, 100)
        finally:
            mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", old)

    def test_bugun_girilen_fiyat(self):
        w = lambda px: self.d(d=self.today, px=px)[2]
        self.assertEqual(w("121"), [])
        self.assertIn("119,50", " ".join(w("1195")))
        self.olay("TSTA", self.today, "BEDELSIZ", bonus=1.0)
        self.assertEqual(w("61"), [])
        self.assertIn("59,75", " ".join(w("119,5")))

    def test_satistan_sonrasi(self):
        self.al("TSTA", 118)
        pf.add(self.pid, [self.d(d=self.days[-2], typ="SAT", qty="4", px="118.5")[0]])
        self.olay("TSTA", self.today, "BEDELSIZ", bonus=1.0)
        fn.load_all()
        r = fn.run("PORT", {"pf": str(self.pid), "v": "s"})
        rows = [x for b in r["blocks"] for x in b.get("rows", []) if "after" in x]
        self.assertAlmostEqual(rows[0]["after"], (119.5 / 118.5 - 1) * 100)


class Gecmis(_Depo):
    def test_kendi_fiyati(self):
        env = pf.Env()
        h = risk.history(["EQ:TSTA", "EQ:TSTB"], self.days[10], env)
        self.assertEqual(h.days[0], self.days[10])
        self.assertAlmostEqual(risk.index(h.r["EQ:TSTA"][:29], 1.0)[-1], 239 / 210)       # bölünme getiriyi bozmaz
        self.assertEqual(h.fill, {})

    def test_vekil(self):
        inst.upsert([{"kind": "EQ", "code": "TSTC", "name": "Yeni", "ccy": "TRY"}])
        inst.clear()
        i = inst.iid("EQ:TSTC")
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,5,5,5,5,1,5,1)", [(i, d) for d in self.days[-6:]])
        try:
            env = pf.Env()
            g, by = risk.replay(["EQ:TSTC", "EQ:TSTB", "US:TSTU", "NAKIT:TRY"], self.days[5], self.days[25], env)
            self.assertAlmostEqual(g["EQ:TSTC"], (10250 / 10050 - 1) * 100)                 # sektörü bilinmeyen hisse XU100 gibi
            self.assertAlmostEqual(g["US:TSTU"], (42.5 / 40.5 - 1) * 100)                  # vekili de yoksa en azından kurla
            self.assertEqual((g["EQ:TSTB"], g["NAKIT:TRY"]), (0, 0))
            self.assertEqual(by, {"EQ:TSTC": "XU100", "US:TSTU": "S&P 500"})
        finally:
            mdb.ex("DELETE FROM bars WHERE inst=?", i)


class Ekranlar(_Depo):
    """Ekranların hepsi, dolu ve boş portföyle, beklenmeyen hata vermeden açılır."""
    N = 330
    CMDS = [("PORT", {"v": v}) for v in "ograst"] + [("PORT", {"u": u}) for u in ("USD", "REEL")] + [("ISL", {"v": v}) for v in "lco"] + [("ISL", {"t": t}) for t in pf.TYPES] + \
           [("ISL", {"s": "TSTA"}), ("MON", {}), ("ALRT", {}), ("ALRT", {"s": "TSTA"}), ("NOT", {}), ("NOT", {"a": "arama"}), ("NOT", {"s": "TSTA"}),
            ("STRS", {}), ("STRS", {"v": "s"}), ("STRS", {"v": "s", "m": "-10", "fx": "20"}), ("STRS", {"s": "TSTA"}), ("MC", {}), ("MC", {"y": "1", "b": "n", "m": "normal"}), ("MC", {"g": "elle", "gr": "5", "x": "-1000"}),
            ("MC", {"g": "tarih", "x": "1000", "h": "100000"}), ("MC", {"s": "TSTA"}), ("OPT", {}), ("OPT", {"o": "sharpe", "g": "tarih"}), ("OPT", {"syms": "TSTA,TSTB,XU100"}), ("OPT", {"syms": "TSTA,USDTRY", "y": "1"})]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()

    def run_all(self):
        for code, p in self.CMDS:
            r = fn.run(code, dict(p))
            self.assertNotEqual((r.get("error") or {}).get("kind"), "hata", (code, p, r.get("error")))
            self.assertTrue(r.get("blocks") or r.get("error"), (code, p))

    def test_bos(self):
        self.run_all()

    def test_dolu(self):
        mk = lambda i, typ, sym, q, px: pf.draft({"d": self.days[i], "typ": typ, "sym": sym, "qty": q, "px": px, "ok": True})[0]
        pf.add(self.pid, [mk(5, "AL", "TSTA", 10, 205), mk(6, "AL", "TSTB", 100, 10), mk(7, "AL", "USDTRY", 50, 40.7), mk(30, "SAT", "TSTA", 5, 115)])
        self.run_all()
        r = fn.run("OPT", {})
        self.assertIsNone(r.get("error"))
        self.assertIsNone(fn.run("MC", {"g": "elle", "gr": "5", "b": "n"}).get("error"))      # faiz ve enflasyon verisi olmasa da çalışır
        for v in "ogr":
            self.assertIsNone(fn.run("PORT", {"v": v}).get("error"), v)

    def test_ortalama_kazanc_kayip(self):
        from bt.fn.kisisel import _kat
        self.assertEqual(_kat([30, 10], [-10], "TL"), (2.0, "x", "20 / −10 TL"))
        self.assertEqual(_kat([5], [], "TL")[::2], (None, "zararla kapanan yok"))
        self.assertEqual(_kat([], [-5], "TL")[::2], (None, "kârla kapanan yok"))
        self.assertEqual(_kat([23273.0], [-3.6], "TL")[::2], (None, "kayıp çok küçük: 23.273 / −4 TL"))

    def test_elle_yazilan_temettu(self):
        """Kayıtta yalnız tutar vardır; Ödemeler tablosu birim başına düşeni tutar ÷ adet olarak yazar."""
        mk = lambda i, typ, **k: pf.draft(dict({"d": self.days[i], "typ": typ, "sym": "TSTB", "ok": True}, **k))[0]
        pf.add(self.pid, [mk(6, "AL", qty=100, px=10), mk(9, "TEMETTU", amt=250)])
        t = next(b for b in fn.run("PORT", {"v": "t"})["blocks"] if b.get("title") == "Ödemeler")
        self.assertEqual([(x["qty"], x["per"], x["src"]["v"]) for x in t["rows"]], [(100, 2.5, "senin kaydın")])

    def test_taninmayan_sozcuk_soylenir(self):
        self.assertIn("“hede” tanınmadı", " ".join(fn.run("PORT", {"a": "hede"})["warn"]))


class VadesiDolan(_Depo):
    """Sembol listesinde yalnız canlı vadeliler durur; süresi dolan sözleşme bülten arşivinden okunur."""
    F = "F_TSTA0126"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()
        cls.last = cls.days[30]
        mdb.many("INSERT OR REPLACE INTO viop(d,code,typ,cls,und,expiry,settle,c,vwap,val,vol) VALUES(?,?,'F','SSF','TSTA',?,?,?,?,?,1)", [(d, cls.F, cls.last, *[100.0 + i] * 3, 100 * (100.0 + i)) for i, d in enumerate(cls.days[:31])])

    @classmethod
    def tearDownClass(cls):
        mdb.ex("DELETE FROM viop WHERE code=?", cls.F)
        super().tearDownClass()

    def test_taninir(self):
        self.assertEqual((pf.deriv(self.F), pf.deriv("F_YOK0126")), ("FUT:" + self.F, None))
        self.assertEqual((pf.expiry("FUT:" + self.F), pf.expiry("EQ:TSTA")), (self.last, 0))
        for k in (self.F, "FUT:" + self.F, self.F.lower()):
            self.assertEqual(pf.resolve(k, self.days[5])["sym"], "FUT:" + self.F, k)
        self.assertEqual(pf.asset("FUT:" + self.F)["mult"], 100)
        self.assertEqual(len(pf.Env().series("FUT:" + self.F)[0]), 31)

    def test_kapanisi_girilmemis(self):
        """Kârı son uzlaşmada durur, riske girmez, kapanışı dolu formla istenir."""
        t = pf.draft({"d": self.days[5], "typ": "AL", "sym": self.F, "qty": "2", "px": "105", "fee": "0", "ok": True})
        self.assertEqual(t[1], [])
        pf.add(self.pid, [pf.draft({"d": self.days[4], "typ": "PARA_GIR", "amt": "5000"})[0], t[0]])
        b, q, env = pf.view(self.pid)
        self.assertAlmostEqual(q["v"][-1], 5000 + 2 * 100 * (130 - 105))
        x, base = risk.exposure(b, q, env)
        self.assertEqual([i.kind for i in x], ["NAKIT"])
        self.assertAlmostEqual(base, q["v"][-1])
        s = str(fn.run("PORT", {})["blocks"])
        self.assertIn("pozisyon hâlâ açık", s)
        self.assertIn(f"FUT:{self.F} ISL t=SAT d={self.last} q=2 x=130", s)
        r = fn.run("ISL", {"s": "FUT:" + self.F, "t": "SAT", "d": str(self.last), "q": "2", "x": "130"})
        self.assertIsNone(r.get("error"))
        pf.add(self.pid, [pf.draft({"d": self.last, "typ": "SAT", "sym": self.F, "qty": "2", "px": "130", "fee": "0"})[0]])
        self.assertNotIn("pozisyon hâlâ açık", str(fn.run("PORT", {})["blocks"]))
        self.assertAlmostEqual(pf.view(self.pid)[1]["v"][-1], 10000)


class DayanagaBagli(_Depo):
    """Vadeli ve opsiyon uzlaşma fiyatıyla değerlenir; riski dayanağınınkidir, opsiyonda bugünkü deltasıyla."""
    F, C, P, G, K = "F_TSTA0327", "O_TSTAE0327C100.00", "O_TSTAE0327P100.00", "F_XAUUSD0327", "F_USDTRY0327"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()
        inst.upsert([{"kind": "CMD", "code": "XAUUSD", "name": "Altın ons", "ccy": "USD"}])
        cls.last = tr.ymd(tr.to_date(BUGUN) + dt.timedelta(days=60))
        cls.px = {cp: stats.black(cp, 110, 100, (tr.to_date(cls.last) - tr.to_date(cls.days[-1])).days / 365, 0.4, fut=True)["px"] for cp in "CP"}
        rows = []
        for i, d in enumerate(cls.days):
            for code, typ, sc, und, cp, k, settle, c in ((cls.F, "F", "SSF", "TSTA", None, None, 110.0, 100.0), (cls.C, "O", "SSO", "TSTA", "C", 100.0, cls.px["C"], 0.0), (cls.P, "O", "SSO", "TSTA", "P", 100.0, cls.px["P"], 0.0),
                                                         (cls.G, "F", "COM", "D_XAUUSD", None, None, 4000.0 + i, 4000.0), (cls.K, "F", "FX", "D_USDTRY", None, None, 50.0, 50.0)):
                rows.append((d, code, typ, sc, und, cls.last, cp, k, settle, c, settle, 100 * settle, 1))
        mdb.many("INSERT OR REPLACE INTO viop(d,code,typ,cls,und,expiry,cp,strike,settle,c,vwap,val,vol) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,src) VALUES(?,?,?,?,?,?,1)", [(inst.iid("CMD:XAUUSD"), d, *[4000.0 + 10 * i] * 4) for i, d in enumerate(cls.days)])
        opt.reset()

    @classmethod
    def tearDownClass(cls):
        mdb.ex("DELETE FROM viop")
        mdb.ex("DELETE FROM bars WHERE inst=?", inst.iid("CMD:XAUUSD"))
        mdb.ex("DELETE FROM inst WHERE code='XAUUSD'")
        opt.reset()
        super().tearDownClass()

    def ac(self, sym, q, px, typ="AL", ccy="TRY"):
        pf.add(self.pid, [{"d": self.days[-3], "typ": typ, "sym": sym, "qty": q, "px": px, "ccy": ccy, "fx": None, "fee": 0.0, "tax": 0.0, "amt": None, "note": ""}])
        b, t, env = pf.view(self.pid)
        return risk.exposure(b, t, env) + (env,)

    def test_uzlasma_fiyati(self):
        self.ac("FUT:" + self.F, 1, 105.0)
        self.assertAlmostEqual(pf.view(self.pid)[1]["v"][-1], 100 * (110 - 105))                 # son işlem 100'dü

    def test_buyukluk(self):
        mdb.many("INSERT INTO viop(d,code,typ,cls,und,expiry,settle,vwap,val,vol) VALUES(?,?,'F','X',?,?,?,?,?,?)", [
            (self.days[0], "F_P_USDTRY0327", "USDTRYP", self.last, 50, None, None, 0), (self.days[0], "F_RUBTRY0327", "D_RUBTRY", self.last, 0.6, 0.6, 60000, 1), (self.days[0], "F_XCUUSD0327", "D_XCUUSD", self.last, 12000, 12000, 48000, 1),
            (self.days[0], "F_SASX100327", "D_SASX10", self.last, 1500, None, None, 0), (self.days[0], "F_TSTA0327N1", "TSTA", self.last, 50, 50, 30000, 3), (self.days[0], "F_YOKBU0327", "YOKBU", self.last, 50, 50, 5000, 1)])
        self.assertEqual([pf.contract(k) for k in ("F_P_USDTRY0327", "F_RUBTRY0327", "F_XCUUSD0327", self.G, self.F, "F_TSTA0327N1")], [(1000, "TRY"), (100000, "TRY"), (0.1, "USD"), (1, "USD"), (100, "TRY"), (200, "TRY")])
        self.assertEqual([pf.contract(k) for k in ("F_SASX100327", "F_YOKBU0327", "F_HICYOK0327")], [None] * 3)      # büyüklüğü sınanamayan ya da dayanağı tanınmayan

    def test_opsiyon_deltayla(self):
        (x,), base, _ = self.ac("OPT:" + self.C, 2, 15.0)
        t = (tr.to_date(self.last) - tr.to_date(BUGUN)).days / 365
        g = stats.black("C", 110, 100, t, 0.4, fut=True)
        self.assertAlmostEqual(x.e, 200 * g["delta"] * 110, 0)
        self.assertAlmostEqual(base, 200 * self.px["C"], 4)
        self.assertAlmostEqual(risk.gain(x, -50), -200 * g["px"], 0)                             # kayıp primle sınırlı
        self.assertAlmostEqual(risk.gain(x, 10), 200 * (stats.black("C", 121, 100, t, 0.4, fut=True)["px"] - g["px"]), 0)
        self.assertGreater(risk.gain(x, 10), x.e * 0.1)                                          # yükselişte delta büyür
        self.assertEqual(risk.under(x.sym), ("EQ:TSTA", False))

    def test_satilan_opsiyon(self):
        (x,), base, _ = self.ac("OPT:" + self.P, 1, 6.0, "SAT")
        self.assertGreater(x.e, 0)                                                               # satım opsiyonu satan dayanağın yükselişinden yanadır
        self.assertGreater(base, 0)                                                              # alınan prim borçtur; payda yine de sözleşmenin büyüklüğüdür
        self.assertLess(risk.gain(x, -30), 0.3 * -x.e)

    def test_doviz_ve_altin(self):
        T, g = mock.Mock(x={202651: [1.0], 202652: [2.0]}, no={"borsa": 0}), {"FX:USDTRY": {202651: 3.0, 202652: 4.0}, "CMD:XAUUSD": {202651: 5.0, 202652: 6.0}}
        with mock.patch.object(etken, "adim", lambda w, puan=False: w), mock.patch.object(etken, "hafta", lambda s: g[s]), mock.patch.object(etken, "_dolu", lambda s, n=0: True):
            self.assertEqual(etken._kendi(T, "FUT:" + self.K, "TRY", None), (g["FX:USDTRY"], "TRY"))
            self.assertEqual(etken._kendi(T, "FUT:" + self.G, "USD", None), (g["CMD:XAUUSD"], ""))      # dolarlı sözleşmede yalnız kâr çevrilir: kur etkiye eklenmez
            self.assertEqual(etken._kendi(T, "NAKIT:USD", "USD", None), ({202651: 0.0, 202652: 0.0}, "USD"))
        env, ds = pf.Env(), self.days[-5:]
        v = risk.level("FUT:" + self.G, ds, env)
        self.assertAlmostEqual(v[-1] / v[0], 4390 / 4350)
        (x,), _, _ = self.ac("FUT:" + self.G, 1, 4000.0, ccy="USD")
        self.assertAlmostEqual(x.e, 4039 * 43.9)                                                 # büyüklüğü TL'ye bugünkü kurla çevrilir

    def test_neye_bagli(self):
        from bt.fn.kisisel import _tied
        self.ac("FUT:" + self.G, 1, 4000.0, ccy="USD")
        self.ac("FUT:" + self.K, 1, 50.0)
        self.ac("OPT:" + self.C, 1, 15.0)
        b = pf.view(self.pid)[0]
        self.assertEqual([_tied(s, b) for s in ("FUT:" + self.G, "FUT:" + self.K, "OPT:" + self.C)], ["Altın ve emtia", "Dolar", "TL"])
        r = fn.run("PORT", {})
        self.assertIsNone(r.get("error"))
        row = {x["code"]["v"]: x for q in r["blocks"] if q.get("id") == "poz" for x in q["rows"]}
        self.assertIsNone(row[self.K]["irr"])                                                    # vadelide yatırılan para yok: yıllık getirisi anlamsız


class EksikVeri(_Depo):
    """Yan veri (enflasyon, faiz, kur) yokken ekran kapanmaz; ona dayanan sayı boş kalır, uyarı çıkar."""
    N = 330

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()

    def setUp(self):
        super().setUp()
        mk = lambda i, typ, sym, q, px: pf.draft({"d": self.days[i], "typ": typ, "sym": sym, "qty": q, "px": px, "fee": "0", "ok": True})[0]
        pf.add(self.pid, [mk(5, "AL", "TSTA", 10, 205), mk(6, "AL", "TSTB", 100, 10)])
        for p in (mock.patch.object(series, "cpi_daily", lambda: lambda d: None), mock.patch.object(series, "cpi_at", lambda d: None)):
            p.start()
            self.addCleanup(p.stop)

    def ac(self, code, **p):
        r = fn.run(code, dict(p))
        self.assertIsNone(r.get("error"), (code, p))
        self.assertTrue(r["blocks"], (code, p))
        return " ".join(r["warn"])

    def test_benzetim(self):
        self.assertIn("cari TL ile yapıldı", self.ac("MC", b="r"))
        self.assertIn("sıfır alındı", self.ac("MC", b="n", g="ima"))
        self.assertNotIn("sıfır alındı", self.ac("MC", b="n", g="elle", gr="5"))                   # faize gerek kalmayan hesapta uyarı yok

    def test_reel_rapor_tlye_doner(self):
        w = self.ac("PORT", u="REEL")
        self.assertIn("Reel TL", w)
        self.assertIn("TL ile gösteriliyor", w)
        self.assertIn("u", [c["id"] for c in fn.run("PORT", {"u": "REEL"})["controls"]])

    def test_gun_sutunu_kendi_parasiyla(self):
        """“Gün” yüzdesi yandaki tutarla aynı süreyi ölçer, kur farkını içermez; rapor birimi değişince değişmez."""
        i = inst.iid("US:TSTU")
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(i, d, *[100.0 + n] * 4, 1000, 1e5) for n, d in enumerate(self.days)])
        self.addCleanup(mdb.ex, "DELETE FROM bars WHERE inst=?", i)
        pf.add(self.pid, [pf.draft({"d": self.days[9], "typ": "AL", "sym": "TSTU", "qty": 3, "px": 109, "ok": True})[0]])
        n = len(self.days)
        for u in ("TRY", "USD"):
            t = next(b for b in fn.run("PORT", {"u": u})["blocks"] if b.get("rows") and any((r.get("code") or {}).get("v") == "TSTU" for r in b["rows"] if isinstance(r.get("code"), dict)))
            r = {x["code"]["v"]: x for x in t["rows"] if isinstance(x.get("code"), dict)}
            self.assertAlmostEqual(r["TSTU"]["pct"], ((99 + n) / (98 + n) - 1) * 100, 9, u)
            self.assertAlmostEqual(r["TSTA"]["pct"], ((199 + n) / (198 + n) - 1) * 100, 9, u)

    def test_kuru_olmayan_birim(self):
        u = pf.Env.unit
        with mock.patch.object(pf.Env, "unit", lambda s, k, d: None if k == "EUR" else u(s, k, d)):
            self.assertIn("TL ile gösteriliyor", self.ac("PORT", u="EUR"))


class BozukSatir(_Depo):
    """Yarım yazılmış ya da daha yeni bir sürümün eklediği satır: hesaba girmez, nedeniyle görünür, silinebilir."""
    N = 330

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()

    def setUp(self):
        super().setUp()
        mk = lambda i, typ, sym, q, px: pf.draft({"d": self.days[i], "typ": typ, "sym": sym, "qty": q, "px": px, "fee": "0", "ok": True})[0]
        pf.add(self.pid, [mk(5, "AL", "TSTA", 10, 205), mk(6, "AL", "TSTB", 100, 10), mk(7, "AL", "USDTRY", 50, 40.7), mk(30, "SAT", "TSTA", 5, 115)])

    def ham(self, **k):
        """Denetimden geçmeden doğrudan depoya yazılan satır."""
        t = dict({"pf": self.pid, "d": self.days[8], "typ": "AL", "sym": "EQ:TSTA", "qty": 1.0, "px": 100.0, "ccy": "TRY", "fx": None, "fee": 0, "tax": 0, "amt": None, "note": "ham", "created": 0}, **k)
        return udb.ex(f"INSERT INTO tx({','.join(t)}) VALUES({','.join('?' * len(t))})", *t.values())

    def ozet(self):
        pf.clear()
        b, t, env = pf.view(self.pid)
        return t["v"], t["i"], b.inn, len(b.sales), b.tx_n, risk.exposure(b, t, env)[1]

    KOTU = [(dict(typ="NAKIT", sym=None, qty=None, px=None, amt=1000), "işlem türü değil"), (dict(typ="al"), "işlem türü değil"), (dict(typ=""), "işlem türü değil"), (dict(d="2024-01-05"), "Tarih geçersiz"), (dict(d=20241340), "Tarih geçersiz"),
            (dict(d=0), "Tarih geçersiz"), (dict(d=20991231), "Tarih gelecekte"), (dict(sym=None), "Sembol yok"), (dict(sym="EQ:YOKBOYLE"), "bulunamadı"), (dict(sym="IDX:XU100"), "eklenemez"), (dict(qty="on"), "Adet okunamıyor"), (dict(px="yüz"), "Fiyat okunamıyor"),
            (dict(fee="x"), "Komisyon okunamıyor"), (dict(qty=None), "Adet yok"), (dict(qty=-5), "Adet yok"), (dict(px=None), "Fiyat yok"), (dict(px=float("inf")), "Fiyat okunamıyor"), (dict(typ="TEMETTU", qty=None, px=None), "Tutar yok"),
            (dict(typ="PARA_GIR", sym=None, qty=None, px=None), "Tutar yok"), (dict(typ="PARA_GIR", sym=None, qty=None, px=None, amt=500, ccy="XYZ"), "tanınmıyor"), (dict(typ="BOLUNME", qty=None), "oranı yok")]

    def test_sayilar_degismez_neden_yazar(self):
        x = self.ozet()
        ids = [self.ham(**k) for k, _ in self.KOTU]
        self.assertEqual(self.ozet(), x)
        bad = {t["id"]: t for t in pf.broken(self.pid)}
        self.assertEqual(sorted(bad), sorted(ids))
        for i, (k, why) in zip(ids, self.KOTU):
            self.assertIn(why, bad[i]["why"], k)
            self.assertFalse(bad[i]["wait"], k)
        self.assertEqual(len(pf.txs(self.pid)), 4)

    def test_ekranlar_acilir_ve_soyler(self):
        for k, _ in self.KOTU:
            self.ham(**k)
        pf.clear()
        for code, p in Ekranlar.CMDS:
            r = fn.run(code, dict(p))
            self.assertNotEqual((r.get("error") or {}).get("kind"), "hata", (code, p, r.get("error")))
        for code in ("PORT", "STRS", "MC", "OPT"):
            self.assertIn(f"{len(self.KOTU)} işlem satırı okunamadı ve hesaba katılmadı", " ".join(fn.run(code, {})["warn"]), code)
        t = next(b for b in fn.run("ISL", {})["blocks"] if b.get("id") == "okunmayan")
        self.assertEqual(len(t["rows"]), len(self.KOTU))

    def test_silinir(self):
        i = self.ham(typ="NAKIT", sym=None, qty=None, px=None, amt=1000)
        self.assertEqual(fn.ACTIONS["tx_del"]({"id": i}), {"msg": "Satır silindi"})
        self.assertEqual(pf.broken(self.pid), [])
        self.assertEqual(len(pf.txs(self.pid)), 4)

    def test_duzeltilir(self):
        i = self.ham(typ="ALIM", px="yüz")
        r = fn.run("ISL", {"id": str(i)})
        self.assertIsNone(r.get("error"))
        self.assertIn("işlem türü değil", str(r["blocks"]))
        fn.ACTIONS["tx_save"]({"id": i, "pf": self.pid, "d": self.days[8], "typ": "AL", "sym": "TSTA", "qty": "1", "px": "208", "fee": "0", "ok": True})
        self.assertEqual(pf.broken(self.pid), [])
        self.assertEqual(len(pf.txs(self.pid)), 5)

    def test_bozuk_satir_satisi_denetletmez(self):
        """Hesaba girmeyen alış, elde olmayanı satmaya izin vermez."""
        self.ham(typ="ALIM", qty=1000)
        with self.assertRaises(UserError):
            fn.ACTIONS["tx_save"]({"pf": self.pid, "d": self.days[31], "typ": "SAT", "sym": "TSTA", "qty": "500", "px": "115", "fee": "0", "ok": True})

    def test_verisi_eksik_kayit_silinmesi_istenmeden_bekler(self):
        """Kur geçmişi ya da vadeli bülteni henüz inmemişse kayıt sağlamdır."""
        a, b = self.ham(sym="US:TSTU", ccy="USD"), self.ham(sym="FUT:F_YOK1226")
        mdb.ex("DELETE FROM bars WHERE inst=?", inst.iid("FX:USDTRY"))
        try:
            pf.clear()
            bad = {t["id"]: t for t in pf.broken(self.pid)}
            self.assertTrue(bad[a]["wait"] and bad[b]["wait"], bad)
            w = " ".join(fn.run("PORT", {})["warn"])
            self.assertIn("işlemin verisi eksik", w)
            self.assertNotIn("sil.", w)
            self.assertNotIn("Hesaba katılmayan satır", str(fn.run("PORT", {})["blocks"]))
        finally:
            mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", [(inst.iid("FX:USDTRY"), d, *[40 + i * .1] * 4, 1000, 40000) for i, d in enumerate(self.days)])
            pf.clear()
        self.assertNotIn(a, {t["id"] for t in pf.broken(self.pid)})

    def test_para_biriminin_yazimi(self):
        for ccy in ("TL", "tl", "", None, "TRY "):
            udb.ex("DELETE FROM tx WHERE note='ham'")
            self.ham(typ="PARA_GIR", sym=None, qty=None, px=None, amt=500, ccy=ccy)
            self.assertEqual(pf.broken(self.pid), [], ccy)
        udb.ex("DELETE FROM tx WHERE note='ham'")
        self.ham(typ="PARA_GIR", sym=None, qty=None, px=None, amt=500, ccy="usd")
        self.assertEqual([t["ccy"] for t in pf.txs(self.pid)][-1], "TRY")                             # sıralama güne göre: son satır satış
        self.assertIn("USD", [t["ccy"] for t in pf.txs(self.pid)])

    def test_kodu_degisen_hissenin_kaydi(self):
        x = self.ozet()
        udb.ex("UPDATE tx SET sym='EQ:TSTX' WHERE sym='EQ:TSTA'")
        cache.write("bist.renames", [{"old": "TSTX", "new": "TSTA", "d": _gun(1)}], "test")
        self.assertEqual(self.ozet(), x)
        self.assertEqual(pf.broken(self.pid), [])

    def test_bozuk_portfoy_ayari(self):
        x = self.ozet()
        self.addCleanup(udb.ex, "DELETE FROM kv WHERE k=?", f"pf.{self.pid}")
        for v in ("5", "[]", '"x"', '{"m":"yeni","cash":7}', "{"):
            udb.ex("INSERT OR REPLACE INTO kv(k,v,at) VALUES(?,?,0)", f"pf.{self.pid}", v)
            self.assertEqual(pf.conf(self.pid), pf.CONF, v)
            self.assertEqual(self.ozet(), x, v)


if __name__ == "__main__":
    unittest.main()

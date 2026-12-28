"""Portföy, izleme, alarm ve risk ekranlarında yabancı hisse: kendi parası, kendi borsası, kendi takvimi.

Beklenen tutarlar burada programdan bağımsız, elle yazılmış aritmetikle hesaplanır. Depo bu dosyanındır; ağ yoktur.
"""
import datetime as dt
import math
import random
import time
import re
import unittest
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, tr
from bt.core.db import mdb, udb
from bt.core.errors import UserError
from bt.fn import grafik, kisisel
from bt.jobs import alerts as al
from bt.model import bars, borsa, ca, ekstre, etken, inst, pf, quotes, risk, stats, yurtdisi

db.init()

PAZAR = dt.datetime(2026, 12, 27, 15, 0, tzinfo=cal.TZ)
G1, G2, G3, G4, G5, SON = 20260302, 20260601, 20260901, 20261001, 20261102, 20261225
KUR = {"USDTRY": {G1: 44.0, G2: 46.0, G3: 48.5, 20260930: 48.95, G4: 49.0, G5: 50.2, SON: 51.5}, "EURTRY": {G1: 51.5, G2: 53.1, G3: 54.0, G4: 54.4, G5: 54.6, SON: 55.0},
       "GBPTRY": {G1: 59.0, G2: 61.0, G3: 63.0, G4: 64.0, G5: 65.0, SON: 65.9}, "USDJPY": {G1: 150.0, G2: 152.0, G3: 155.0, 20260930: 158.0, G4: 158.0, G5: 160.0, SON: 161.0},
       "USDHKD": {G1: 7.8, SON: 7.84}, "USDKRW": {G1: 1400.0, SON: 1330.0}, "USDQAR": {}}
SIMDI = {"USDTRY": 51.6, "EURTRY": 55.2, "GBPTRY": 66.0, "USDJPY": 162.0, "USDHKD": 7.85, "USDKRW": 1332.0}
HISSE = [("EQ", "THYAO", "Türk Hava Yolları", "TRY", "", {}), ("EQ", "LINK", "Link Bilgisayar", "TRY", "", {}), ("US", "AAPL", "Apple Inc", "USD", "ABD hissesi", {"sz": 6}), ("US", "SAP", "SAP SE ADR", "USD", "ABD hissesi", {"sz": 6, "dup": 1}),
         ("US", "LINK", "Interlink Electronics", "USD", "ABD hissesi", {"sz": 2}), ("US", "VTI", "Vanguard Total Stock Market", "USD", "ABD fonu", {}), ("INT", "SAP.DE", "SAP SE", "EUR", "DE", {"sz": 6}), ("INT", "SAP.TO", "SAP CDR", "CAD", "CA", {"sz": 5}),
         ("INT", "7203.T", "Toyota Motor Corp.", "JPY", "JP", {"sz": 6}), ("INT", "SHEL.L", "Shell plc", "GBP", "GB", {"sz": 6}), ("INT", "VOD.L", "Vodafone Group plc", "GBP", "GB", {"sz": 5}), ("INT", "0700.HK", "Tencent Holdings Ltd.", "HKD", "HK", {"sz": 6}),
         ("INT", "005930.KS", "Samsung Electronics", "KRW", "KR", {"sz": 6}), ("INT", "SAN.PA", "Sanofi", "EUR", "FR", {"sz": 5}), ("INT", "SAN.MC", "Banco Santander, SA", "EUR", "ES", {"sz": 6}), ("INT", "QNBK.QA", "Qatar National Bank", "QAR", "QA", {"sz": 5}),
         ("INT", "VWCE.DE", "Vanguard FTSE All-World UCITS ETF", "EUR", "Dünya fonu", {}), ("INT", "CSPX.L", "iShares Core S&P 500 UCITS ETF", "USD", "Dünya fonu", {}), ("US", "GLD", "SPDR Gold Shares", "USD", "ETF", {}), ("US", "SAZ", "Southern Notes", "USD", "ABD borsa tahvili", {})]
ISIN = {"INT:VWCE.DE": "IE00BK5BQT80", "US:SAP": "DE0007164600", "INT:SAP.DE": "DE0007164600", "US:AAPL": "US0378331005"}
_n = [0]


def T(d, typ, sym=None, qty=None, px=None, ccy="TRY", fee=0.0, tax=0.0, amt=None, fx=None):
    _n[0] += 1
    return {"id": _n[0], "d": d, "typ": typ, "sym": sym, "qty": qty, "px": px, "fee": fee, "tax": tax, "amt": amt, "ccy": ccy, "fx": fx, "note": "", "created": 0, "pf": 1}


def yaz(sym, px, tablo="bars"):
    """{gün: kapanış ya da (açılış, yüksek, düşük, kapanış)}, kaynağın yazdığı gibi: bugünkü pay sayısına göre düzeltilmiş"""
    i = inst.iid(sym)
    rows = [(i, d, *(v if isinstance(v, tuple) else (v, v, v, v)), 1000.0, None, 3) for d, v in px.items()]
    mdb.many(f"INSERT OR REPLACE INTO {tablo}(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", rows)


def kotasyon(sym, px, prev, ld, h=None, l=None, saat=18, alindi=None, vol=1e6):
    ts = dt.datetime.combine(tr.to_date(ld), dt.time(saat), cal.TZ).timestamp()
    mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,prev,o,h,l,vol,val,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,NULL,?,?,'CNBC',15,?)", sym, px, prev, prev, h or px, l or px, vol, ts, (alindi or PAZAR).timestamp() - 60, '{"ld": %d}' % ld)


def olay(sym, *ev):
    mdb.many("INSERT OR REPLACE INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", [(inst.iid(sym), *e) for e in ev])


SAAT = re.compile(r" · (kapalı|açık|ara), .*$")          # grup başlığındaki seans, testin çalıştığı saate göre değişir


class _Dunya(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inst.upsert([{"kind": k, "code": c, "name": n, "ccy": p, "grp": g, "sector": "Teknoloji" if k != "EQ" else "Ulaştırma", "meta": m, "isin": ISIN.get(f"{k}:{c}")} for k, c, n, p, g, m in HISSE]
                    + [{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}, {"kind": "FX", "code": "JPYTRY", "name": "100 yen/TL", "ccy": "TRY", "meta": {"src": "=100*USDTRY/USDJPY"}}]
                    + [{"kind": "FX", "code": k, "name": k, "ccy": k[3:]} for k in (*KUR, "EURUSD", "GBPUSD")])
        for k, v in KUR.items():
            yaz("FX:" + k, v)
        for k, v in SIMDI.items():
            kotasyon("FX:" + k, v, v, SON)
        yaz("IDX:XU100", {d: 10000.0 for d in (G1, G2, G3, 20260930, G4, G5, 20261222, 20261223, 20261224, SON)})
        yaz("EQ:THYAO", {G1: 300.0, G2: 310.0, G3: 330.0, G4: 325.0, G5: 320.0, 20261222: 339.0, 20261223: 338.0, 20261224: 340.0, SON: 337.0})
        yaz("EQ:LINK", {G4: 14.0, SON: 14.2})
        yaz("US:LINK", {G3: 8.0, G4: 8.1, 20261224: 8.2})
        yaz("US:AAPL", {G1: 100.0, G2: 105.0, 20260831: 107.0, G3: 108.0, G4: 110.0, G5: 112.0, 20261222: 113.0, 20261223: 114.0, 20261224: 115.0})
        yaz("INT:SAP.DE", {G1: 170.0, 20260505: 178.0, G2: (180.0, 182.0, 178.0, 181.0), G3: 195.0, G4: (200.0, 202.0, 198.0, 201.0), G5: 190.0, 20261222: 187.48, 20261223: 189.72})
        yaz("US:SAP", {G4: 236.0, 20261224: 223.0})
        yaz("INT:7203.T", {G1: 2800.0, G2: 2900.0, G3: 3000.0, 20260929: 3100.0, 20260930: 3080.0, G4: 3100.0, 20261224: 3551.0, SON: 3540.0})
        yaz("INT:SHEL.L", {G1: 27.0, G3: (28.4, 28.9, 28.1, 28.5), G4: 30.0, 20261223: 38.215, 20261224: 38.36})
        yaz("INT:VOD.L", {G3: 0.90, G4: (0.91, 0.92, 0.89, 0.90), 20261224: 0.95})
        yaz("INT:0700.HK", {G1: 400.0, 20261223: 360.6, 20261224: 359.0})
        yaz("INT:005930.KS", {G1: 100000.0, 20261223: 180800.0, 20261224: 183700.0})
        yaz("INT:SAN.PA", {G4: 82.0, 20261224: 84.0})
        yaz("INT:SAN.MC", {G4: 8.9, 20261224: 9.1})
        yaz("INT:VWCE.DE", {G1: 140.0, G2: 145.0, G4: 150.0, 20261222: 154.0, 20261223: 155.0})
        kotasyon("US:AAPL", 115.0, 114.0, 20261224)
        kotasyon("INT:SAP.DE", 189.72, 187.48, 20261223)
        kotasyon("INT:7203.T", 3540.0, 3551.0, SON, saat=9)
        kotasyon("INT:SHEL.L", 38.36, 38.215, 20261224)
        olay("US:AAPL", (G2, "T", 0.25), (G3, "B", 4.0), (G5, "T", 0.27))
        olay("INT:SAP.DE", (20260506, "T", 2.5))
        olay("INT:7203.T", (20260930, "T", 45.0))
        mdb.ex("INSERT OR REPLACE INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('THYAO',?,'TEMETTU',0,0,4.0,3.4)", G2)
        for d in (G1, G2, G3, G4, G5, SON):
            mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,0)", d)
        ca.clear()
        inst.clear()
        udb.ex("INSERT INTO pf(name,ccy,created) VALUES('Dünya','TRY',0)")
        cls.pid = udb.val("SELECT id FROM pf WHERE name='Dünya'")

    @classmethod
    def tearDownClass(cls):
        for t in ("bars", "wbars", "quotes", "wca", "wser", "ca", "files", "inst"):
            mdb.ex(f"DELETE FROM {t}")
        for t in ("tx", "pf", "watch", "alerts", "alert_log"):
            udb.ex(f"DELETE FROM {t}")
        udb.ex("DELETE FROM kv WHERE k LIKE 'pf.%' OR k LIKE 'fiyat.%'")
        ca.clear()
        inst.clear()
        cache.drop("bist.renames")
        pf.clear()

    def setUp(self):
        for p in (mock.patch.object(cal, "now", lambda: PAZAR), mock.patch.object(pf, "warm", lambda s: []), mock.patch.object(pf, "live", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        udb.ex("DELETE FROM tx")
        udb.ex("DELETE FROM kv WHERE k LIKE 'pf.%'")
        pf.clear()

    def olaylar(self, sym, *ev):
        """Bu test boyunca hissenin kaynaktaki olayları."""
        i = inst.iid(sym)
        was = mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=?", i)

        def back():
            mdb.ex("DELETE FROM wca WHERE inst=?", i)
            olay(sym, *was)
        self.addCleanup(back)
        mdb.ex("DELETE FROM wca WHERE inst=?", i)
        olay(sym, *ev)

    def hesap(self, txs, **k):
        env = pf.Env()
        b = pf.build(txs, env, **k)
        return b, pf.timeline(b, env), env


class Ornek(_Dunya):
    """Beş hisse, beş para: farklı günlerde alım, kısmi satış, bir bölünme, temettüler."""
    TX = [dict(d=G1, typ="AL", sym="EQ:THYAO", qty=200, px=300.0, fee=60.0), dict(d=G1, typ="AL", sym="US:AAPL", qty=10, px=400.0, ccy="USD", fee=1.5), dict(d=G1, typ="AL", sym="INT:7203.T", qty=300, px=2800.0, ccy="JPY"),
          dict(d=G2, typ="AL", sym="INT:SAP.DE", qty=20, px=180.0, ccy="EUR", fee=5.0), dict(d=G3, typ="AL", sym="INT:SHEL.L", qty=100, px=28.5, ccy="GBP", fx=62.0), dict(d=G3, typ="SAT", sym="EQ:THYAO", qty=50, px=330.0, fee=16.5),
          dict(d=G4, typ="SAT", sym="US:AAPL", qty=15, px=110.0, ccy="USD", fee=1.5), dict(d=G4, typ="SAT", sym="INT:SAP.DE", qty=8, px=200.0, ccy="EUR", fee=5.0)]
    # sembol: (elde kalan, maliyet kendi parasıyla, maliyet TL, bugünkü değer TL, gerçekleşen TL, onun fiyattan geleni, temettü TL)
    YEN1, YEN2, YENX = 44.0 / 150, 48.95 / 158, 51.6 / 162
    BEKLENEN = {
        "EQ:THYAO": (150, 60060 * 3 / 4, 60060 * 3 / 4, 150 * 337.0, 50 * 330 - 16.5 - 60060 / 4, 50 * 330 - 16.5 - 60060 / 4, 200 * 3.40),
        "US:AAPL": (25, 4001.5 * 25 / 40, 4001.5 * 25 / 40 * 44.0, 25 * 115.0 * 51.6, (15 * 110 - 1.5) * 49.0 - 4001.5 * 15 / 40 * 44.0, (15 * 110 - 1.5 - 4001.5 * 15 / 40) * 49.0, 10 * 0.25 * 4 * 46.0 + 25 * 0.27 * 50.2),
        "INT:SAP.DE": (12, 3605 * 12 / 20, 3605 * 12 / 20 * 53.1, 12 * 189.72 * 55.2, (8 * 200 - 5) * 54.4 - 3605 * 8 / 20 * 53.1, (8 * 200 - 5 - 3605 * 8 / 20) * 54.4, 0.0),
        "INT:7203.T": (300, 840000.0, 840000 * YEN1, 300 * 3540 * YENX, 0.0, 0.0, 300 * 45 * YEN2),
        "INT:SHEL.L": (100, 2850.0, 2850 * 62.0, 100 * 38.36 * 66.0, 0.0, 0.0, 0.0)}
    KURLA = {"EQ:THYAO": 1.0, "US:AAPL": 51.6, "INT:SAP.DE": 55.2, "INT:7203.T": YENX, "INT:SHEL.L": 66.0}

    def kur(self, **k):
        return self.hesap([T(**x) for x in self.TX], **k)

    def test_kurusuna(self):
        b, t, env = self.kur()
        self.assertEqual(b.issues, [])
        for s, (q, own, tl, v, real, real_px, div) in self.BEKLENEN.items():
            p = b.pos[s]
            x = t["sym"][s][-1]
            for ad, a, z in (("adet", p.qty, q), ("maliyet, kendi parası", p.cost(2), own), ("maliyet, TL", p.cost(4), tl), ("değer", x, v), ("gerçekleşen", p.real, real), ("gerçekleşenin fiyat payı", p.real_px, real_px), ("temettü", p.div, div)):
                self.assertAlmostEqual(a, z, 6, (s, ad))
            px, fx = p.gain(x, self.KURLA[s])
            self.assertAlmostEqual(px, v - own * self.KURLA[s], 6, s)           # kendi parasıyla kâr, bugünkü kurla
            self.assertAlmostEqual(px + fx, v - tl, 6, s)                        # ikisinin toplamı açık kârın tamamı
        self.assertAlmostEqual(b.pos["EQ:THYAO"].gain(t["sym"]["EQ:THYAO"][-1], 1.0)[1], 0, 9)      # TL varlıkta kur etkisi yok
        self.assertAlmostEqual(t["v"][-1], sum(x[3] for x in self.BEKLENEN.values()), 6)

    def test_toplam_kar_giren_cikan_parayla_ayni(self):
        b, t, _ = self.kur()
        kar = sum(v - tl + real + div for _, _, tl, v, real, _, div in self.BEKLENEN.values())
        self.assertAlmostEqual(t["v"][-1] - t["net"][-1], kar, 6)

    def test_irr(self):
        """Program dışı sağlama: bulunan oranla bütün akışlar bugüne taşınınca bugünkü değeri vermeli."""
        b, t, _ = self.kur()
        r = pf.irr(b, t["v"][-1], t["end"])
        akis = [(G1, -60060.0), (G1, -4001.5 * 44), (G1, -840000 * self.YEN1), (G2, -3605 * 53.1), (G3, -2850 * 62.0), (G3, 50 * 330 - 16.5), (G4, (15 * 110 - 1.5) * 49), (G4, (8 * 200 - 5) * 54.4),
                (G2, 200 * 3.4), (G2, 10 * 46.0), (G5, 25 * 0.27 * 50.2), (20260930, 300 * 45 * self.YEN2)]
        son = tr.to_date(t["end"])
        self.assertAlmostEqual(sum(-x * (1 + r / 100) ** ((son - tr.to_date(d)).days / 365) for d, x in akis), t["v"][-1], delta=0.5)

    def test_rapor_dolarla(self):
        b, t, _ = self.kur(unit="USD")
        self.assertAlmostEqual(b.pos["US:AAPL"].cost(4), 4001.5 * 25 / 40, 6)
        self.assertAlmostEqual(t["sym"]["US:AAPL"][-1], 25 * 115.0, 6)
        self.assertAlmostEqual(b.pos["US:AAPL"].gain(25 * 115.0, 1.0)[1], 0, 6)                     # dolarlık hissenin dolar raporunda kur etkisi yok
        self.assertAlmostEqual(b.pos["INT:SAP.DE"].cost(4), 3605 * 12 / 20 * 53.1 / 46.0, 6)
        self.assertAlmostEqual(t["sym"]["INT:SAP.DE"][-1], 12 * 189.72 * 55.2 / 51.6, 6)

    def test_ilk_giren_ilk_cikar(self):
        """İki alış, bölünme ve satış: satılan 50 payın 40'ı ilk alıştan, 10'u ikinciden."""
        b, t, _ = self.hesap([T(G1, "AL", "US:AAPL", 10, 400.0, "USD"), T(G2, "AL", "US:AAPL", 5, 420.0, "USD"), T(G4, "SAT", "US:AAPL", 50, 110.0, "USD")], method="fifo")
        self.assertAlmostEqual(b.sales[0]["cost"], 4000 * 44.0 + 2100 * 10 / 20 * 46.0, 6)
        self.assertAlmostEqual(b.pos["US:AAPL"].qty, 10)
        self.assertAlmostEqual(b.sales[0]["pnl"], b.sales[0]["fx"] + (5500 - 4000 - 1050) * 49.0, 6)

    def test_nakit_izlenirken_yabanci_para_tlden_cevrilir(self):
        b, t, _ = self.hesap([T(G1, "PARA_GIR", amt=300000), T(G1, "AL", "INT:SHEL.L", 100, 27.0, "GBP")])
        self.assertAlmostEqual(b.cash["TRY"], 300000 - 2700 * 59.0, 6)
        self.assertAlmostEqual(b.cash["GBP"], 0, 6)
        self.assertAlmostEqual(t["v"][-1], 300000 - 2700 * 59.0 + 3836 * 66.0, 6)


class Bolunme(_Dunya):
    AL = dict(d=G1, typ="AL", sym="US:AAPL", qty=10, px=400.0, ccy="USD")

    def test_ham_fiyat_ve_deger_surekli(self):
        b, t, env = self.hesap([T(**self.AL)])
        self.assertEqual([env.close("US:AAPL", d) for d in (G1, 20260831, G3)], [400.0, 428.0, 108.0])
        self.assertEqual(b.qsteps["US:AAPL"], [(G1, 10), (G3, 40)])
        v = dict(zip(t["d"], t["v"]))
        self.assertAlmostEqual(v[20260831], 10 * 428.0 * 46.0)
        self.assertAlmostEqual(v[G3], 40 * 108.0 * 48.5)
        self.assertIn("1 pay 4 pay oldu: 10 → 40 adet", next(a["t"] for a in b.acts if a["k"] == "adet"))

    def test_elle_yazilan_ayni_bolunme_iki_kez_uygulanmaz(self):
        """Program bölünmeleri tanımadan önce kullanıcı elle yazmıştı; günü üç gün kaymış da olabilir."""
        for d in (G3, 20260903, 20260828):
            b, t, _ = self.hesap([T(**self.AL), T(d, "BOLUNME", "US:AAPL", 4)])
            self.assertEqual(b.pos["US:AAPL"].qty, 40, d)
            self.assertEqual(b.splits, {}, d)
            v = dict(zip(t["d"], t["v"]))
            self.assertAlmostEqual(v[20260831], 10 * 428.0 * 46.0, 6, d)
            self.assertAlmostEqual(v[G3], 40 * 108.0 * 48.5, 6, d)

    def test_kaynagin_bilmedigi_bolunme_elle(self):
        self.olaylar("US:AAPL")
        b, t, _ = self.hesap([T(**self.AL), T(G3, "BOLUNME", "US:AAPL", 4)])
        v = dict(zip(t["d"], t["v"]))
        self.assertAlmostEqual(v[G1], 4000 * 44.0)                              # kaynağın düzelttiği 100, o günkü 400'e geri çevrilir
        self.assertAlmostEqual(v[G3], 40 * 108.0 * 48.5)

    def test_pay_birlestirme(self):
        self.olaylar("INT:VOD.L", (G4, "B", 0.54545))
        b, _, env = self.hesap([T(G3, "AL", "INT:VOD.L", 1100, 0.90 * 0.54545, "GBP")])
        self.assertAlmostEqual(b.pos["INT:VOD.L"].qty, 1100 * 0.54545)
        self.assertAlmostEqual(env.close("INT:VOD.L", G3), 0.90 * 0.54545)
        self.assertIn("1,8333 pay 1 pay oldu", b.acts[0]["t"])

    def test_ayrilan_sirket_bolunme_sayilmaz(self):
        """GE'nin 2023'teki 1,281'i: fiyat düşer, pay sayısı değişmez."""
        self.olaylar("INT:SAP.DE", (G3, "B", 1.281))
        b, t, env = self.hesap([T(G2, "AL", "INT:SAP.DE", 10, 181 * 1.281, "EUR")])
        self.assertEqual(b.pos["INT:SAP.DE"].qty, 10)
        self.assertAlmostEqual(env.close("INT:SAP.DE", G2), 181 * 1.281)
        self.assertEqual([a["k"] for a in b.acts], ["ayrilma"])
        b, _, _ = self.hesap([T(G2, "AL", "INT:SAP.DE", 10, 181 * 1.281, "EUR"), T(G3, "BOLUNME", "INT:SAP.DE", 1.281)])      # kullanıcı bedelsiz pay aldığını söylüyorsa
        self.assertAlmostEqual(b.pos["INT:SAP.DE"].qty, 12.81)

    def test_oran_ayrimi(self):
        for v in (4, 1.5, 50, 0.1, 1 / 30, 1.1, 1.02, 0.54545, 0.875, 7, 1.05):
            self.assertTrue(pf._whole(v), v)
        for v in (1.281, 1.054, 1.196, 1.3345):
            self.assertFalse(pf._whole(v), v)

    def test_yuzden_buyuk_oran_kaynagin_yanlisidir(self):
        self.olaylar("INT:SAP.DE", (G3, "B", 5000.0))
        b, _, env = self.hesap([T(G2, "AL", "INT:SAP.DE", 10, 181, "EUR")])
        self.assertEqual((b.pos["INT:SAP.DE"].qty, b.acts, env.close("INT:SAP.DE", G2)), (10, [], 181.0))

    def test_yeni_fiyat_olusmadan_eski_fiyat_tasinir(self):
        """Bölünme pazartesi yürürlüğe girdi, borsa daha açılmadı: 4 kat adet eski fiyatla çarpılmaz."""
        self.olaylar("US:AAPL", (G3, "B", 4.0), (20261227, "B", 2.0))
        b, t, env = self.hesap([T(**self.AL)])
        self.assertEqual(b.pos["US:AAPL"].qty, 80)
        self.assertAlmostEqual(env.quote("US:AAPL")["px"], 57.5)
        self.assertAlmostEqual(t["v"][-1], 80 * 57.5 * 51.6)


class Temettu(_Dunya):
    AL = dict(d=G1, typ="AL", sym="US:AAPL", qty=10, px=400.0, ccy="USD")

    def test_stopaj_kullanicinin_yazdigi_oran(self):
        b, _, _ = self.hesap([T(**self.AL)], wht={"US": 20.0, "DE": 26.375})
        self.assertAlmostEqual(b.pos["US:AAPL"].div, (10 * 1.0 * 46.0 + 40 * 0.27 * 50.2) * 0.8)
        self.assertAlmostEqual(sum(x["gross"] for x in b.divs), 10 * 1.0 * 46.0 + 40 * 0.27 * 50.2)
        self.assertIn("%20 stopajla net 8,00 USD", b.acts[0]["t"])

    def test_fonda_kuruldugu_ulkenin_orani(self):
        """Frankfurt'ta işlem gören İrlanda fonundan Almanya kesmez; ISIN'i bilinmeyen Avrupa fonu da İrlanda sayılır."""
        self.olaylar("INT:VWCE.DE", (G4, "T", 0.5))
        self.olaylar("INT:CSPX.L", (G4, "T", 0.5))
        al_ = [T(G2, "AL", "INT:VWCE.DE", 10, 145.0, "EUR"), T(G2, "AL", "INT:CSPX.L", 10, 600.0, "USD")]
        b, _, _ = self.hesap(al_, wht={"DE": 26.375, "GB": 10.0})
        self.assertAlmostEqual(b.pos["INT:VWCE.DE"].div, 10 * 0.5 * 54.4)
        self.assertAlmostEqual(b.pos["INT:CSPX.L"].div, 10 * 0.5 * 49.0)
        b, _, _ = self.hesap(al_, wht={"IE": 20.0})
        self.assertAlmostEqual(sum(x["net"] for x in b.divs), 0.8 * (10 * 0.5 * 54.4 + 10 * 0.5 * 49.0))

    def test_yaziyla_oran(self):
        self.assertEqual(pf.cuts("ABD 20, Almanya 26,375; Japonya %15,315"), {"US": 20.0, "DE": 26.375, "JP": 15.315})
        self.assertEqual(pf.cuts(pf.cuts_text({"US": 20.0, "HK": 0.0})), {"US": 20.0, "HK": 0.0})
        for x in ("Mars 10", "yirmi"):
            with self.assertRaises(UserError):
                pf.cuts(x)

    def test_kullanicinin_kaydi_varsa_eklenmez(self):
        """Üç ayda bir ödenen temettü: haziran sonunda yatan, haziran başındaki hak düşümünündür; kasımdaki kendiliğinden gelir."""
        b, _, _ = self.hesap([T(**self.AL), T(20260625, "TEMETTU", "US:AAPL", amt=8.0, tax=2.0, ccy="USD")])
        self.assertEqual([(x["d"], x["auto"]) for x in b.divs], [(20260625, False), (G5, True)])
        self.assertTrue(any("senin kaydın kullanıldı" in a["t"] for a in b.acts))

    def test_kore_ve_japonyada_odeme_aylar_sonra(self):
        b, _, _ = self.hesap([T(G1, "AL", "INT:7203.T", 100, 2800.0, "JPY"), T(20261210, "TEMETTU", "INT:7203.T", amt=3800, ccy="JPY")])
        self.assertEqual([(x["d"], x["auto"]) for x in b.divs], [(20261210, False)])      # 30 Eylül hak düşümü, 71 gün sonra yattı
        self.olaylar("INT:005930.KS", (20260327, "T", 360.0), (20260629, "T", 360.0))
        # 27 Mart'ın parası 20 Mayıs'ta, 29 Haziran'ınki 19 Ağustos'ta yatar
        b, _, _ = self.hesap([T(G1, "AL", "INT:005930.KS", 10, 100000.0, "KRW"), T(20260520, "TEMETTU", "INT:005930.KS", amt=3000, ccy="KRW"), T(20260819, "TEMETTU", "INT:005930.KS", amt=3000, ccy="KRW")])
        self.assertEqual([x["auto"] for x in b.divs], [False, False])

    def test_bolunmeyle_ayni_gun(self):
        """Toyota, 29 Eylül 2021: kaynak 24 yen yazar, bölünmeden önceki pay başına 120 yen ödendi. Eski adede 120 ile yeni adede 24 aynı tutardır."""
        self.olaylar("INT:7203.T", (20260930, "T", 24.0), (20260930, "B", 5.0), (G2, "T", 27.0))
        b, t, env = self.hesap([T(G1, "AL", "INT:7203.T", 100, 14000.0, "JPY")])
        self.assertAlmostEqual(b.pos["INT:7203.T"].div, 100 * 135 * 46.0 / 152 + 100 * 120 * 48.95 / 158, 6)
        self.assertEqual(b.pos["INT:7203.T"].qty, 500)
        self.assertAlmostEqual(dict(env.exdays("INT:7203.T"))[20260930], (1 - 120 / (3100 * 5)) / 5)
        self.assertIn("100 adet × brüt 120,0000 JPY = 12.000,00 JPY", " ".join(a["t"] for a in b.acts))
        self.assertEqual([x["t"] for x in grafik.world_events(inst.need("INT:7203.T"), [G1, G2, 20260929, 20260930, G4])],
                         ["Temettü 135 JPY (bugünkü payla 27)", "Temettü 120 JPY (bugünkü payla 24)", "Bölünme: 1 pay 5 pay oldu"])

    def test_kapaliyken_eklenmez_ama_soylenir(self):
        b, _, _ = self.hesap([T(**self.AL)], auto=False)
        self.assertEqual(b.divs, [])
        self.assertEqual([a["k"] for a in b.acts], ["atlandi", "adet", "atlandi"])

    def test_akla_uymayan_tutar_eklenmez(self):
        self.olaylar("INT:SAP.DE", (G3, "T", 180.0))
        b, _, _ = self.hesap([T(G2, "AL", "INT:SAP.DE", 10, 181, "EUR")])
        self.assertEqual((b.divs, [a["k"] for a in b.acts]), ([], ["atlandi"]))


class KurVeTakvim(_Dunya):
    def test_dolar_uzerinden_zincir(self):
        env = pf.Env()
        self.assertAlmostEqual(env.rate("HKD", G1), 44.0 / 7.8)
        self.assertAlmostEqual(env.rate("KRW", 20261227), 51.6 / 1332.0)
        self.assertAlmostEqual(env.rate("JPY", G1), 44.0 / 150)
        self.assertEqual((env.rate("GBP", G1), env.rate("TRY", G1), env.rate("XYZ", G1)), (59.0, 1.0, None))
        self.assertEqual(pf.legs("HKD"), ["FX:USDTRY", "FX:USDHKD"])
        self.assertEqual(sorted(pf.legs("JPY")), ["FX:USDJPY", "FX:USDTRY"])
        self.assertEqual(pf.legs("EUR"), ["FX:EURTRY"])

    def test_kuru_olmayan_para_yazilan_kurla(self):
        """Katar riyalinin kaynağı yok: kullanıcının işleme yazdığı kur hesaba girmeye yeter, ekranda söylenir."""
        yaz("INT:QNBK.QA", {G3: 17.0, G4: 18.0})
        pf.put(self.pid, [T(G3, "AL", "INT:QNBK.QA", 100, 17.0, "QAR", fx=13.3)])
        b, t, _ = pf.view(self.pid)
        self.assertEqual(b.bad, [])
        self.assertAlmostEqual(t["v"][-1], 100 * 18.0 * 13.3)
        self.assertTrue(any("QAR kuru kaynaklarda yok" in w for w in t["w"]))
        udb.ex("DELETE FROM tx")
        pf.put(self.pid, [T(G3, "AL", "INT:QNBK.QA", 100, 17.0, "QAR")])                    # kursuz satır hesaba girmez ama kaybolmaz
        b = pf.view(self.pid)[0]
        self.assertEqual(len(b.bad), 1)
        self.assertIn("kuru elle yazabilirsin", b.bad[0]["why"])
        self.assertTrue(b.bad[0]["wait"])

    def test_bist_tatilken_acik_borsanin_gunu(self):
        yaz("INT:SAP.DE", {20261029: 191.0})                                                   # Cumhuriyet Bayramı: BIST kapalı, Frankfurt açık
        b, t, _ = self.hesap([T(G4, "AL", "INT:SAP.DE", 1, 200.0, "EUR")])
        self.assertIn(20261029, t["d"])
        self.assertAlmostEqual(dict(zip(t["d"], t["v"]))[20261029], 191.0 * 54.4)
        b, t, _ = self.hesap([T(G4, "AL", "EQ:THYAO", 1, 325.0)])
        self.assertNotIn(20261029, t["d"])

    def test_on_yildan_eski_alis_haftalikla(self):
        yaz("US:AAPL", {20110107: 12.0, 20110114: 12.5}, "wbars")
        self.addCleanup(mdb.ex, "DELETE FROM wbars")
        env = pf.Env()
        self.assertEqual(env.close("US:AAPL", 20110110), 48.0)                                 # haftalık kapanış da ham fiyata çevrilir
        self.assertEqual(env.close("US:AAPL", G2), 420.0)

    def test_gecmisi_inmemis_hisse_saklanan_kapanisla(self):
        i = inst.iid("INT:SAP.TO")
        with mock.patch.object(yurtdisi, "closes", lambda s: ([G4, 20261224], [30.0, 31.0]) if s == "INT:SAP.TO" else ([], [])):
            env = pf.Env()
            self.assertEqual((env.close("INT:SAP.TO", G5), env.quote("INT:SAP.TO")["px"]), (30.0, 31.0))
            self.assertEqual(pf.span("INT:SAP.TO", G4), (27.0, 33.0))
        self.assertIsNotNone(i)


class SonSeans(_Dunya):
    def test_her_hisse_kendi_son_seansindan(self):
        b, t, env = self.hesap([T(**x) for x in Ornek.TX])
        g = pf.today_gain(b, t, env)
        self.assertEqual(g["own"], {"US:AAPL": (20261224, 20261223), "INT:SAP.DE": (20261223, 20261222), "INT:7203.T": (SON, 20261224), "INT:SHEL.L": (20261224, 20261223)})
        kur = lambda d, c: env.rate(c, d)
        bek = {"EQ:THYAO": 150 * (337.0 - 340.0), "US:AAPL": 25 * (115 * 51.6 - 114 * kur(20261223, "USD")), "INT:SAP.DE": 12 * (189.72 * 55.2 - 187.48 * kur(20261222, "EUR")),
               "INT:7203.T": 300 * (3540 * 51.6 / 162 - 3551 * kur(20261224, "JPY")), "INT:SHEL.L": 100 * (38.36 * 66 - 38.215 * kur(20261223, "GBP"))}
        for s, x in bek.items():
            self.assertAlmostEqual(g["sym"][s], x, 6, s)
        self.assertAlmostEqual(g["pnl"], sum(bek.values()), 6)
        self.assertAlmostEqual(g["pct"], g["pnl"] / (t["v"][-1] - g["pnl"]) * 100)

    def test_yalniz_bist_ayni_kalir(self):
        b, t, env = self.hesap([T(**x) for x in Ornek.TX if x["sym"] == "EQ:THYAO"])
        g = pf.today_gain(b, t, env)
        self.assertEqual((g["day"], g["base"], g["own"]), (SON, 20261224, {}))
        self.assertAlmostEqual(g["pct"], (337.0 / 340.0 - 1) * 100)
        self.assertAlmostEqual(g["pnl"], -450.0)

    def test_bes_gunden_eski_seans_sayilmaz(self):
        was = mdb.row("SELECT * FROM quotes WHERE sym='INT:SAP.DE'")
        self.addCleanup(kotasyon, "INT:SAP.DE", was["px"], was["prev"], 20261223)
        kotasyon("INT:SAP.DE", 189.72, 187.48, 20261215)
        b, t, env = self.hesap([T(G2, "AL", "INT:SAP.DE", 10, 181, "EUR"), T(G1, "AL", "EQ:THYAO", 1, 300)])
        self.assertEqual(pf.today_gain(b, t, env)["own"], {})


class Giris(_Dunya):
    """İşlem formu ve ekstre: hangi borsa, hangi para, hangi birim."""

    def d(self, **k):
        return pf.draft(dict({"d": G4, "typ": "AL", "qty": "10"}, **k))

    def test_acik_kodlar(self):
        for metin, sym, px in (("SAP.DE", "INT:SAP.DE", "200"), ("SAP GY", "INT:SAP.DE", "200"), ("VOD LN", "INT:VOD.L", "0,90"), ("AAPL", "US:AAPL", "110"), ("AAPL US", "US:AAPL", "110"), ("7203 JP", "INT:7203.T", "3100"), ("700 HK", "INT:0700.HK", "400")):
            t, e, w, _ = self.d(sym=metin, px=px)
            self.assertEqual((t and t["sym"], e), (sym, []), metin)
            self.assertEqual(t["ccy"], inst.get(sym)["ccy"], metin)
            self.assertFalse([x for x in w if "sayıldı" in x], (metin, w))

    def test_para_birimi_borsayi_soyler(self):
        t, e, w, i = self.d(sym="SAP", px="200", ccy="EUR")
        self.assertEqual((t["sym"], e, w), ("INT:SAP.DE", [], []))
        self.assertIn("SAP.DE (Almanya, EUR)", i[0])
        self.assertEqual(self.d(sym="SAP", px="236", ccy="USD")[0]["sym"], "US:SAP")
        self.assertEqual(self.d(sym="7203", px="3100", ccy="JPY")[0]["sym"], "INT:7203.T")
        self.assertEqual(self.d(sym="700", px="400", ccy="HKD", d=G1)[0]["sym"], "INT:0700.HK")
        self.assertEqual(self.d(sym="LINK", px="8,1", ccy="USD")[0]["sym"], "US:LINK")
        self.assertEqual(self.d(sym="SAN", px="82", ccy="EUR")[0]["sym"], "INT:SAN.PA")          # iki borsada var; fiyatı uyan

    def test_belirsizse_onay_ister(self):
        t, e, w, _ = self.d(sym="SAP", px="200")                                               # New York'taki 236 dolar
        self.assertEqual((t["sym"], e), ("INT:SAP.DE", []))
        self.assertIn("SAP.DE (Almanya, EUR) sayıldı", w[0])
        t, _, w, _ = self.d(sym="SAN", px="40", ccy="EUR")                                      # hiçbirine uymuyor
        self.assertTrue(any("birkaç borsada var" in x for x in w), w)
        t, _, w, _ = self.d(sym="SAP", px="236")
        self.assertEqual((t["sym"], w), ("US:SAP", []))
        self.assertEqual(self.d(sym="LINK", px="14")[0]["sym"], "EQ:LINK")

    def test_peni(self):
        for k in ({"ccy": "GBX"}, {"ccy": "GBp"}, {}):
            t, e, w, i = self.d(sym="VOD.L", px="90,5", **k)
            self.assertEqual((t["px"], t["ccy"], e, w), (0.905, "GBP", [], []), k)
            self.assertTrue(any("küçük birimle" in x for x in i), i)
        self.assertEqual(self.d(sym="VOD.L", px="0,905")[0]["px"], 0.905)

    def test_tl_yazilmis_yabanci_islem(self):
        t, e, w, _ = pf.draft({"d": G4, "typ": "AL", "sym": "AAPL", "qty": "10", "px": str(110 * 49.0), "amt": str(1100 * 49.0), "ccy": "TRY"}, table=True)
        self.assertEqual((e, t["ccy"], t["fx"]), ([], "USD", 49.0))
        self.assertAlmostEqual(t["px"], 110.0)
        self.assertTrue(any("TL görünüyor" in x for x in w))

    def test_ham_fiyat_denetimi(self):
        self.assertEqual(self.d(sym="AAPL", px="400", d=G1)[2], [])                              # bölünmeden önceki ham fiyat
        self.assertIn("düzeltilmiş görünüyor", self.d(sym="AAPL", px="100", d=G1)[2][0])
        self.assertIn("aralığı dışında: 178,00–182,00 EUR", self.d(sym="SAP.DE", px="150", d=G2)[2][0])
        self.assertIn("Almanya borsası o gün kapalı olabilir", self.d(sym="SAP.DE", px="190", d=20261003)[2][0])

    def test_kur_bilinmiyorsa_soylenir(self):
        yaz("INT:QNBK.QA", {G3: 17.0, G4: 18.0})
        self.assertTrue(any("QAR kuru bilinmiyor" in x for x in self.d(sym="QNBK.QA", px="18")[2]))
        self.assertEqual(self.d(sym="QNBK.QA", px="18", fx="13,4")[2], [])

    def test_ekstre(self):
        x = ekstre.read("""Tarih;İşlem;Sembol;Adet;Fiyat;Para birimi
01.10.2026;Alış;SAP.DE;10;200;EUR
01.10.2026;Alış;AAPL;5;110;USD
01.10.2026;Alış;VOD LN;1000;90,5;GBX
01.10.2026;Satış;DE0007164600;3;201;EUR
01.10.2026;Alış;Toyota Motor Corp;100;3.100;JPY
01.10.2026;Alış;SAP;2;200;
""")
        self.assertEqual([r["t"] and r["t"]["sym"] for r in x["rows"]], ["INT:SAP.DE", "US:AAPL", "INT:VOD.L", "INT:SAP.DE", "INT:7203.T", "INT:SAP.DE"], [r["err"] for r in x["rows"]])
        self.assertEqual([bool(r["warn"]) for r in x["rows"]], [False, False, False, False, False, True])
        self.assertEqual(x["rows"][2]["t"]["px"], 0.905)

    def test_sutunsuz_ekstre(self):
        x = ekstre.read("01.10.2026 VOD LN ALIŞ 1.000 0,905 905,00\n01.10.2026 SAP GY SATIŞ 10 200,00 2.000,00 KOMİSYON 5,00\n01.10.2026 AAPL ALIŞ 5 110,00 550,00\n01.10.2026 7203.T ALIŞ 100 3.100,00 310.000,00")
        self.assertEqual([(r["t"] or {}).get("sym") for r in x["rows"]], ["INT:VOD.L", "INT:SAP.DE", "US:AAPL", "INT:7203.T"], [(r["err"], r["skip"]) for r in x["rows"]])
        self.assertEqual([(r["t"]["qty"], r["t"]["px"]) for r in x["rows"]], [(1000, 0.905), (10, 200), (5, 110), (100, 3100)])


if __name__ == "__main__":
    unittest.main()


class Alarm(_Dunya):
    """Yabancı hissenin alarmı kendi borsasının gününe ve saatine göre çalışır. Saat elle ilerletilir."""

    def setUp(self):
        super().setUp()
        self.t = PAZAR
        for p in (mock.patch.object(cal, "now", lambda: self.t), mock.patch.object(time, "time", lambda: self.t.timestamp()), mock.patch.object(al, "refresh", lambda rows: None), mock.patch.object(bars, "ensure", lambda s, m=0: None)):
            p.start()
            self.addCleanup(p.stop)
        self.sil()
        was = {t: mdb.tuples(f"SELECT * FROM {t}") for t in ("bars", "quotes", "wca")}

        def back():
            for t, rs in was.items():
                mdb.ex(f"DELETE FROM {t}")
                mdb.many(f"INSERT INTO {t} VALUES({','.join('?' * len(rs[0]))})", rs)
            self.sil()
        self.addCleanup(back)

    def sil(self):
        udb.ex("DELETE FROM alerts")
        udb.ex("DELETE FROM alert_log")
        mdb.ex("DELETE FROM kv WHERE k LIKE 'hist:%'")
        for x in (al._sig, al.ERR, al._next):
            x.clear()

    def at(self, d, h=12, m=0):
        """İstanbul saati"""
        self.t = dt.datetime.combine(tr.to_date(d), dt.time(h, m), cal.TZ)

    def kot(self, sym, px, prev, ld, h=None, l=None, **k):
        kotasyon(sym, px, prev, ld, h, l, saat=0, alindi=self.t, **k)

    def go(self):
        self.t += dt.timedelta(minutes=1)
        al.run()
        return udb.col("SELECT msg FROM alert_log ORDER BY id")

    def gecmis(self, sym, px, son, gun=300, vol=1000.0):
        """Son güne kadar her iş günü aynı kapanış."""
        d, out = tr.to_date(son), []
        while len(out) < gun:
            if d.weekday() < 5:
                out.append((inst.iid(sym), tr.ymd(d), px, px, px, px, vol, None, 3))
            d -= dt.timedelta(days=1)
        mdb.ex("DELETE FROM bars WHERE inst=?", inst.iid(sym))
        mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", out)

    def indi(self, sym):
        """Geçmiş şu an indi."""
        mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "hist:" + sym, self.t.timestamp())

    def test_seans_oncesi_kurulan_o_gunu_kacirmaz(self):
        """New York yazın 16.30'da, kışın 17.30'da açılır. Açılıştan önce kurulan alarm o günün bütün hareketine, sonra kurulan yalnız kapanışına bakar."""
        for sym, d, h, m, ring in (("US:AAPL", 20261228, 17, 0, True), ("US:AAPL", 20261228, 17, 40, False), ("US:AAPL", 20260706, 16, 20, True), ("US:AAPL", 20260706, 17, 0, False),
                                   ("INT:SAP.DE", 20261228, 10, 50, True), ("INT:SAP.DE", 20261228, 11, 10, False), ("INT:7203.T", 20261228, 2, 50, True), ("INT:7203.T", 20261228, 4, 0, False)):
            self.sil()
            self.at(d, h, m)
            old = tr.ymd(tr.to_date(d) - dt.timedelta(days=3))
            self.gecmis(sym, 100.0, old)
            self.kot(sym, 100.0, 100.0, old)
            al.create(sym, "px", ">", 105)
            self.at(tr.ymd(tr.to_date(d) + dt.timedelta(days=1)), 9, 50)                                      # program o gün kapalıydı; ertesi sabah o günün mumu iner
            yaz(sym, {d: (100.0, 106.0, 99.0, 101.0)})
            self.assertEqual(len(self.go()), int(ring), (sym, d, h, m))

    def test_kapandiktan_sonra_kurulan(self):
        """Tokyo İstanbul saatiyle 09.30'da kapanır: 10.30'da kurulan alarm o gün olanlara bakmaz, ertesi güne bakar."""
        sym = "INT:7203.T"
        self.at(20261228, 10, 30)
        self.gecmis(sym, 3500.0, 20261225)
        self.kot(sym, 3500.0, 3500.0, 20261225)                                                                # kaynak daha cumayı veriyor
        al.create(sym, "px", ">", 3650)
        yaz(sym, {20261228: (3500.0, 3720.0, 3490.0, 3700.0)})
        self.indi(sym)
        self.kot(sym, 3700.0, 3500.0, 20261228, 3720.0, 3490.0)
        al._sig.clear()
        first = self.go()
        self.at(20261230, 10, 0)
        yaz(sym, {20261229: (3600.0, 3660.0, 3590.0, 3600.0)})
        self.indi(sym)
        self.kot(sym, 3600.0, 3700.0, 20261229, 3660.0, 3590.0)
        self.assertEqual((first, self.go()), ([], ["29 Ara · 7203.T 3.650,0 JPY üstüne çıktı: 3.660,0, kapanış 3.600,0. Şu an 3.600,0"]))

    def test_kapali_borsada_calmaz(self):
        """Cuma ve pazar aynı kotasyon: günlük değişim alarmı yeni seans gelene dek çalmaz, yeni seansta sıfırdan başlar."""
        sym = "INT:SAP.DE"
        self.gecmis(sym, 187.48, 20261222)
        self.kot(sym, 189.72, 187.48, 20261223)                                                                # +%1,19
        al.create(sym, "pct", ">", 1, repeat=True)
        for d, h in ((20261227, 16), (20261227, 23), (20261228, 8), (20261228, 10)):
            self.at(d, h)
            self.kot(sym, 189.72, 187.48, 20261223)
            self.assertEqual(self.go(), [])
        self.at(20261228, 12)
        self.kot(sym, 192.0, 189.72, 20261228, 192.5, 189.0)
        self.assertEqual(self.go(), ["SAP.DE · günlük değişim %1 üstüne çıktı: %1,5"])
        self.at(20261228, 23)
        self.assertEqual(len(self.go()), 1)

    def test_seans_surerken_inen_yarim_mum(self):
        """Geçmiş seans ortasında inerse son mum yarımdır: fiyat izlenmeye devam eder, kapanıştan sonra gelen tam mum da ayrıca okunur."""
        sym = "INT:SAP.DE"
        self.at(20261228, 11, 30)
        self.gecmis(sym, 190.0, 20261223)
        self.kot(sym, 190.0, 190.0, 20261228)
        al.create(sym, "px", ">", 200)
        al.create(sym, "px", "<", 180)
        self.at(20261228, 12)
        yaz(sym, {20261228: (190.0, 191.0, 189.0, 190.5)})
        self.indi(sym)
        self.assertEqual(self.go(), [])
        self.at(20261228, 15)
        self.kot(sym, 201.0, 190.0, 20261228, 201.0, 189.0)
        self.assertEqual(self.go(), ["SAP.DE 200,00 EUR üstüne çıktı: 201,00"])
        self.at(20261228, 23)                                                                                  # program 15.01'de kapandı; akşam kaynak yarım mumu hâlâ tamamlamadı
        self.assertEqual(len(self.go()), 1)
        yaz(sym, {20261228: (190.0, 201.0, 179.0, 188.0)})                                                     # tam mum
        self.indi(sym)
        self.assertEqual(self.go()[1:], ["28 Ara · SAP.DE 180,00 EUR altına indi: 179,00, kapanış 188,00. Şu an 201,00"])

    def test_bolunme(self):
        """4'e 1 bölünmede eşik de dörde bölünür; bölünme kaynağa işlenene dek alarm çalmaz, nedenini söyler."""
        sym = "US:AAPL"
        self.at(20261228, 12)
        self.gecmis(sym, 116.0, 20261224)
        self.kot(sym, 116.0, 116.0, 20261224)
        i = al.create(sym, "px", "<", 100)
        self.at(20261228, 19)
        self.kot(sym, 29.2, 29.0, 20261228, 29.3, 28.9)
        self.assertEqual(self.go(), [])
        self.assertIn("bölünme", al.ERR[i])
        olay(sym, (20261228, "B", 4.0))
        self.gecmis(sym, 29.0, 20261224)
        self.indi(sym)
        self.assertEqual(self.go(), [])
        self.assertEqual((al.ERR, udb.val("SELECT value FROM alerts WHERE id=?", i)), ({}, "25.0"))
        self.kot(sym, 24.9, 29.0, 20261228, 29.3, 24.8)
        self.assertEqual(self.go(), ["AAPL 25,00 USD altına indi: 24,80"])

    def test_bir_gunde_yuzde_kirk_bolunme_sayilmaz(self):
        """Son mumla aynı güne ait kotasyonun önceki kapanışı o mumla değil, bir önceki günle karşılaştırılır."""
        self.gecmis("US:AAPL", 100.0, 20261223)
        yaz("US:AAPL", {20261224: 140.0})
        self.kot("US:AAPL", 140.0, 100.0, 20261224)
        self.assertFalse(pf.jumped(inst.get("US:AAPL")))
        self.kot("US:AAPL", 35.0, 25.0, 20261224)
        self.assertTrue(pf.jumped(inst.get("US:AAPL")))

    def test_hacim_adetten(self):
        """Yabancı hissenin geçmişinde tutar yok, adet var. Kotasyonda tutar da gelse kat adetten hesaplanır."""
        sym = "INT:SAP.DE"
        self.at(20261228, 18)
        self.gecmis(sym, 190.0, 20261223, vol=1000.0)
        self.kot(sym, 190.0, 190.0, 20261228, vol=2000.0)
        al.create(sym, "rvol", ">", 3)
        self.assertEqual(self.go(), [])
        self.kot(sym, 190.0, 190.0, 20261228, vol=3300.0)
        mdb.ex("UPDATE quotes SET val=627000 WHERE sym=?", sym)
        self.assertEqual(self.go(), ["SAP.DE · hacim patlaması 3 kat üstüne çıktı: 3,3 kat"])

    def test_temettu_gunu_dusus_sayilmaz(self):
        """Hak düşüm günü fiyat temettü kadar düşer; günlük değişim alarmı bunu düşüş saymaz."""
        sym = "INT:SAP.DE"
        self.at(20261228, 12)
        self.gecmis(sym, 100.0, 20261223)
        self.kot(sym, 100.0, 100.0, 20261223)
        al.create(sym, "pct", "<", -5)
        olay(sym, (20261228, "T", 6.0))
        self.kot(sym, 94.0, 100.0, 20261228)
        self.assertEqual(self.go(), [])
        self.kot(sym, 89.0, 100.0, 20261228)
        self.assertEqual(self.go(), ["SAP.DE · günlük değişim −%5 altına indi: −%5,3"])

    def test_gecmis_inmeden_kurulan(self):
        """RSI alarmı geçmiş inmeden kurulursa bekler; geçmiş gelince o anki durumla kurulur, zaten sağlanan koşul çaldırmaz."""
        sym = "INT:SHEL.L"
        self.at(20261228, 12)
        mdb.ex("DELETE FROM bars WHERE inst=?", inst.iid(sym))
        i = al.create(sym, "rsi", "<", 30)
        self.assertEqual(self.go(), [])
        self.assertIn("henüz inmedi", al.ERR[i])
        self.gecmis(sym, 40.0, 20261224)
        yaz(sym, {d: 40.0 - n for n, d in enumerate((20261217, 20261218, 20261221, 20261222, 20261223, 20261224), 1)})      # RSI 0'a yakın
        self.indi(sym)
        self.assertEqual((self.go(), al.ERR), ([], {}))
        self.assertLess(al.look(al.get(i))["v"], 30)
        self.assertEqual(self.go(), [])

    def test_zirve_kendi_parasiyla(self):
        sym = "INT:SHEL.L"
        self.at(20261228, 12)
        self.gecmis(sym, 38.0, 20261224)
        self.kot(sym, 38.0, 38.0, 20261224)
        al.create(sym, "zirve")
        self.kot(sym, 38.5, 38.0, 20261228, 38.6, 38.0)
        self.assertEqual(self.go(), ["SHEL.L yeni 52 hafta zirvesi: 38,60 GBP"])

    def test_carpan_ve_kosul_borsanin_fotografindan(self):
        sn = {"SAP.DE": {"name": "SAP SE", "fk": 27.3, "rsi": 49.0}, "X.DE": {"name": "X", "fk": 5.0, "rsi": 20.0}}
        self.at(20261228, 12)
        self.kot("INT:SAP.DE", 189.72, 187.48, 20261223)
        with mock.patch.object(yurtdisi, "snap", lambda m: (20261223, sn if m == "DE" else {})):
            al.create("INT:SAP.DE", "fk", "<", 25)
            al.create("INT:SAP.DE", "kosul", value="rsi<30 & fk<26")
            self.assertEqual(self.go(), [])
            sn["SAP.DE"].update(fk=24.8, rsi=29.0)
            self.kot("INT:SAP.DE", 172.0, 189.72, 20261228)
            self.assertEqual(self.go(), ["SAP.DE · F/K 25 kat altına indi: 24,8 kat", "SAP.DE: koşul gerçekleşti · rsi<30 & fk<26"])
        for f in ("yab_w", "kap", "bilanco"):
            self.assertRaisesRegex(UserError, "yalnız BIST", al.create, "INT:SAP.DE", f, ">", 1)
        self.assertRaisesRegex(UserError, "yalnız hisselerde", al.create, "US:VTI", "fk", "<", 10)

    def test_tazelik(self):
        """Alarmlı yabancı hisse, borsası açıkken düzenli sorulur; kapanıştan sonra alınmış fiyat yeniden sorulmaz. Sıra en eskidedir."""
        mock.patch.stopall()
        ist, inen = [], []
        ps = [mock.patch.object(cal, "now", lambda: self.t), mock.patch.object(time, "time", lambda: self.t.timestamp()), mock.patch.object(quotes, "fetch_world", lambda rs: ist.append([r["sym"] for r in rs])),
              mock.patch.object(bars, "ensure", lambda s, m=0: inen.append(s))]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        rows = [{"sym": s, "field": "px"} for s in ("INT:7203.T", "INT:SAP.DE", "US:AAPL")]
        self.at(20261226, 12)
        for s, d in (("INT:7203.T", SON), ("INT:SAP.DE", 20261223), ("US:AAPL", 20261224)):
            self.gecmis(s, 100.0, d)
            self.kot(s, 100.0, 100.0, d)
            self.indi(s)
        self.at(20261227, 22)                                                                                  # pazar: üç borsa da kapalı
        al.refresh(rows)
        self.assertEqual((ist, inen), ([], []))
        self.at(20261228, 12)                                                                                  # Frankfurt açık, Tokyo bugün kapandı ama fiyatı cumadan, New York daha açılmadı
        al.refresh(rows)
        self.assertEqual(sorted(ist.pop()), ["INT:7203.T", "INT:SAP.DE"])
        self.assertEqual(inen, ["INT:7203.T"])                                                                 # yalnız kapanışı geçmiş olanın mumu iner
        al.refresh(rows)
        self.assertEqual(ist, [])                                                                              # üç dakika dolmadan sorulmaz
        self.at(20261228, 18)
        al.refresh(rows)
        self.assertIn("US:AAPL", ist.pop())

    def test_rastgele_yol(self):
        """New York, Frankfurt ve Tokyo'da rastgele fiyat yolu; program rastgele kapanıp açılıyor, geçmiş seans ortasında yarım mumla da iniyor. Alarm yalnız ve ancak
        kurulduktan sonra seviyeye değilmişse, bir kez çalar. Günler ABD'nin yaz saatinden çıktığı hafta sonunu içerir."""
        rnd, days, n = random.Random(11), [20261029, 20261030, 20261102, 20261103], 0
        for run in range(150):
            self.sil()
            sym = rnd.choice(("US:AAPL", "INT:SAP.DE", "INT:7203.T"))
            r = inst.get(sym)
            b, i = borsa.of(r), r["id"]
            self.gecmis(sym, 100.0, 20261028, 60)
            self.t = borsa.sessions(b, tr.to_date(20261028))[-1][1] + dt.timedelta(hours=1)
            self.kot(sym, 100.0, 100.0, 20261028)
            self.indi(sym)
            steps = [(d, t) for d in days for x, y in borsa.sessions(b, tr.to_date(d)) for t in (x + dt.timedelta(minutes=10 * k) for k in range(1, int((y - x).total_seconds() / 600) + 1))]
            made_at = steps[0][1] - dt.timedelta(hours=2) if rnd.random() < 0.3 else rnd.choice(steps[:len(steps) // 2])[1] + dt.timedelta(minutes=rnd.choice((1, 3, 700)))
            px, full, prev, hit, i_d, on = 100.0, {}, 100.0, None, None, True

            def ensure():
                yaz(sym, full)
                self.indi(sym)

            def make():
                q = quotes.get(sym)
                k = rnd.choice((1, -1))
                w = max(q["h"], q["px"]) * (1 + rnd.uniform(0.002, 0.05)) if k > 0 else min(q["l"], q["px"]) * (1 - rnd.uniform(0.002, 0.05))
                return al.create(sym, "px", ">" if k > 0 else "<", round(w, 2)), k, round(w, 2)
            for j, (d, t) in enumerate(steps):
                if i_d is None and t > made_at:
                    self.t, on = made_at, True
                    if d in full:
                        self.kot(sym, px, prev, d, full[d][1], full[d][2])
                    i_d, k, w = make()
                if d not in full:
                    prev = px
                px = round(px * (1 + rnd.gauss(0, 0.004)), 2)
                o, h, l, _ = full.get(d, (px, px, px, px))
                full[d] = (o, max(h, px), min(l, px), px)
                self.t = t
                if i_d is not None and hit is None and (px >= w if k > 0 else px <= w):
                    hit = d
                if rnd.random() < 0.03:
                    on = not on
                if on:
                    self.kot(sym, px, prev, d, full[d][1], full[d][2])
                    if rnd.random() < 0.02 or al._aged(r):
                        ensure()
                    al.run()
            self.t = steps[-1][1] + dt.timedelta(hours=rnd.choice((0.1, 1, 20)))
            self.kot(sym, px, prev, d, full[d][1], full[d][2])
            ensure()
            for _ in range(3):
                self.t += dt.timedelta(minutes=40)
                al.run()
            log_ = udb.col("SELECT msg FROM alert_log")
            self.assertEqual((len(log_), al.ERR), (int(hit is not None), {}), (run, sym, made_at, k, w, hit, log_))
            n += len(log_)
        self.assertTrue(40 < n < 130, n)


class Risk(_Dunya):
    """Kıyas kendi borsasının endeksi, kur kendi parası. Hisseler burada endekslerinin sabit katı kadar oynar; beklenen sayılar o kattan elle bulunur."""
    KAT = {"EQ:THYAO": ("IDX:XU100", 1.2), "US:AAPL": ("W:SPX", 1.1), "INT:SAP.DE": ("W:DAX", 1.3), "INT:7203.T": ("W:NKY", 0.8), "INT:SHEL.L": ("W:SPX", 0.9), "INT:VWCE.DE": ("W:SPX", 1.0), "US:GLD": ("CMD:XAUUSD", 1.0)}
    TATIL = 20261221                                                   # Frankfurt kapalı

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()
        inst.upsert([{"kind": "W", "code": c, "name": n, "ccy": p} for c, n, p in (("SPX", "S&P 500", "USD"), ("DAX", "Almanya DAX", "EUR"), ("NKY", "Japonya Nikkei 225", "JPY"), ("UKX", "İngiltere FTSE 100", "GBP"))]
                    + [{"kind": "CMD", "code": "XAUUSD", "name": "Ons altın", "ccy": "USD"}])
        inst.clear()
        for t in ("bars", "wca"):
            mdb.ex(f"DELETE FROM {t}")
        rnd, d, cls.days = random.Random(5), dt.date(2023, 12, 1), []
        while tr.ymd(d) <= SON:
            if d.weekday() < 5:
                cls.days.append(tr.ymd(d))
            d += dt.timedelta(days=1)
        # günlük değişimler; kurlar ve endeksler birbirinden bağımsız
        cls.g = {s: [0.0] + [rnd.gauss(0, k) for _ in cls.days[1:]] for s, k in (("IDX:XU100", 0.015), ("W:SPX", 0.01), ("W:DAX", 0.01), ("W:NKY", 0.012), ("FX:USDTRY", 0.003), ("FX:EURTRY", 0.005), ("FX:GBPTRY", 0.005), ("FX:USDJPY", 0.005), ("CMD:XAUUSD", 0.01))}
        cls.g["W:DAX"][cls.days.index(cls.TATIL)] = 0.0
        for s, (x, k) in cls.KAT.items():
            cls.g[s] = [k * v for v in cls.g[x]]
        for s, g in cls.g.items():
            v, out = 100.0, {}
            for d, x in zip(cls.days, g):
                v *= 1 + x
                if d != cls.TATIL or s not in ("W:DAX", "INT:SAP.DE"):
                    out[d] = v
            yaz(s, out)

    def kes(self, sym, d):
        """Bu testte serinin d gününden öncesi yok."""
        i = inst.iid(sym)
        old = mdb.tuples("SELECT * FROM bars WHERE inst=? AND d<?", i, d)
        self.addCleanup(lambda: mdb.many(f"INSERT INTO bars VALUES({','.join('?' * len(old[0]))})", old))
        mdb.ex("DELETE FROM bars WHERE inst=? AND d<?", i, d)
        for m in (risk._betas, etken._mem):
            m.clear()
            self.addCleanup(m.clear)

    def beklenen(self, sym, kur, i):
        """i. günün TL getirisi: kendi parasıyla getiri × kurun değişimi."""
        k = {"EUR": lambda j: self.g["FX:EURTRY"][j], "USD": lambda j: self.g["FX:USDTRY"][j], "GBP": lambda j: self.g["FX:GBPTRY"][j], "JPY": lambda j: (1 + self.g["FX:USDTRY"][j]) / (1 + self.g["FX:USDJPY"][j]) - 1}.get(kur, lambda j: 0.0)(i)
        return (1 + self.g[sym][i]) * (1 + k) - 1

    def test_ortak_takvim_tek_para(self):
        h = risk.history(["INT:SAP.DE", "INT:7203.T", "US:AAPL", "EQ:THYAO"], self.days[300], pf.Env(), mkt=True)
        self.assertEqual((h.days, h.fill), (self.days[300:], {}))
        for sym, kur in (("INT:SAP.DE", "EUR"), ("INT:7203.T", "JPY"), ("US:AAPL", "USD"), ("EQ:THYAO", "")):
            for i in (301, 450, 600, self.days.index(self.TATIL), len(self.days) - 1):
                self.assertAlmostEqual(h.r[sym][i - 301], self.beklenen(sym, kur, i), 10, (sym, i))
        self.assertAlmostEqual(h.r["INT:SAP.DE"][self.days.index(self.TATIL) - 301], self.g["FX:EURTRY"][self.days.index(self.TATIL)], 10)      # borsası tatilken yalnız kur oynar
        self.assertEqual({s: round(risk.home_beta(h, s), 6) for s in h.mkt}, {"INT:SAP.DE": 1.3, "INT:7203.T": 0.8, "US:AAPL": 1.1})
        self.assertIsNone(risk.home_beta(h, "EQ:THYAO"))

    def test_temettu_getiriye_eklenir(self):
        i = self.days.index(20260505)
        self.olaylar("INT:SAP.DE", (self.days[i + 1], "T", 2.5))
        env = pf.Env()
        a, b = risk.level("INT:SAP.DE", self.days[i:i + 2], env, True)
        px = mdb.val("SELECT c FROM bars WHERE inst=? AND d=?", inst.iid("INT:SAP.DE"), self.days[i])
        self.assertAlmostEqual(b / a, (1 + self.g["INT:SAP.DE"][i + 1]) / (1 - 2.5 / px), 10)

    def test_kiyas_endeksi(self):
        self.assertEqual([risk.home(s) for s in ("INT:SAP.DE", "INT:7203.T", "US:AAPL", "INT:SHEL.L", "INT:QNBK.QA")],
                         [("W:DAX", "DAX"), ("W:NKY", "Nikkei 225"), ("W:SPX", "S&P 500"), ("W:SPX", "S&P 500"), ("W:SPX", "S&P 500")])      # FTSE'nin geçmişi inmemiş

    def test_gecmisi_olmayan_gunler(self):
        """Eksik günler kendi endeksinin beta katı ve kendi parasının kuruyla; endeksin de geçmişi yoksa S&P 500 ile."""
        self.kes("INT:SAP.DE", self.days[500])
        h = risk.history(["INT:SAP.DE"], self.days[300], pf.Env())
        self.assertEqual(h.fill["INT:SAP.DE"], (200, "DAX × 1,30"))
        self.assertAlmostEqual(h.r["INT:SAP.DE"][50], self.beklenen("INT:SAP.DE", "EUR", 351), 4)
        self.kes("W:DAX", self.days[400])
        h = risk.history(["INT:SAP.DE"], self.days[300], pf.Env())
        k = risk._beta("INT:SAP.DE", "W:SPX", pf.Env())
        self.assertAlmostEqual(h.r["INT:SAP.DE"][50], (1 + k * self.g["W:SPX"][351]) * (1 + self.g["FX:EURTRY"][351]) - 1, 8)
        self.assertAlmostEqual(h.r["INT:SAP.DE"][150], self.beklenen("INT:SAP.DE", "EUR", 451), 4)

    def test_on_yildan_eskisi(self):
        """Dönemlerin ucu: haftalık kayıt kullanılır; eski depolarda kalan çeyrek adımlı kayıt kullanılmaz (kapanışı çeyreğin ilk gününe yazılıydı, Apple'ın 2008 düşüşü yarı görünüyordu); günlük kapanışlar inince onlar geçer."""
        s, ilk = "US:AAPL", self.days[0]
        px = mdb.val("SELECT c FROM bars WHERE inst=? AND d=?", inst.iid(s), ilk)
        self.addCleanup(mdb.ex, "DELETE FROM wbars")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k='etken:hisse:US:AAPL'")
        self.addCleanup(etken._mem.clear)

        def seri():
            etken._mem.clear()
            ds, cs = risk.total(s, None)
            i = ds.index(ilk)
            return ds[:i], [round(c / cs[i], 6) for c in cs[:i]], etken.haftalik(s)
        self.assertEqual(seri(), ([], [], 0))
        yaz(s, {20220106: 50.0, 20220406: 60.0, 20220706: 70.0, 20221006: 80.0, 20230106: 90.0}, "wbars")
        self.assertEqual(seri(), ([], [], ilk))
        mdb.ex("DELETE FROM wbars")
        yaz(s, {20231110: px * 0.8, 20231117: px * 0.9, 20231124: px * 0.95}, "wbars")
        self.olaylar(s, (20231116, "T", px * 0.08))                                              # temettü eski yıllarda da yeniden yatırılır
        self.assertEqual(seri(), ([20231110, 20231117, 20231124], [0.72, 0.9, 0.95], ilk))
        with mock.patch.object(etken, "ulkeler", lambda: ["US"]):
            t = next(b for b in fn.run("STRS", {"syms": "AAPL"})["blocks"] if b and "en kötü" in str(b.get("title")))
        self.assertTrue(t["note"].startswith(tr.day(ilk)), t["note"])                            # haftanın değişimi tek güne yazılmasın diye günlük kayıttan başlar
        gun = {20231109: 0.78, 20231110: 0.8, 20231116: 0.85, 20231117: 0.9, ilk: 1.0}             # kaynakta sonradan 2'ye bölünmüş: ortak günden ölçeklenir
        an = lambda d: dt.datetime.combine(tr.to_date(d), dt.time(14, 30), dt.timezone.utc).timestamp()
        with mock.patch.object(etken.yahoo, "chart", lambda kod, r: {"bars": [{"t": an(d), "c": px * k / 2} for d, k in gun.items()], "meta": {"off": 0}} if (kod, r) == ("AAPL", "max") else None):
            self.assertTrue(etken._indir([s]))
        self.assertEqual(seri(), ([20231109, 20231110, 20231116, 20231117], [0.702, 0.72, 0.85, 0.9], 0))
        self.assertFalse(etken.uzat([s, "EQ:THYAO", "CMD:YOK"]))                                 # bir kez iner; BIST'in kendi geçmişi var

    def test_sok_dogru_hisseye(self):
        """Şok yalnız o endeksi izleyen hisseye gider; portföy avroysa dolarlı hisse kurla da oynar."""
        env, T = pf.Env(), etken.taban("DE")
        self.assertEqual([e.k for e in T.es], ["altin", "borsa", "sp"])
        q = [("INT:SAP.DE", "EUR"), ("INT:7203.T", "JPY"), ("US:AAPL", "USD"), ("EQ:THYAO", "TRY"), ("NAKIT:EUR", "EUR"), ("INT:SHEL.L", "GBP")]
        A, t, L = etken.portfoy(T, [(s, c, 1 / len(q)) for s, c in q], "EUR", env)
        g = lambda **k: [etken.sonuc(T, a, dict({"altin": 0.0, "borsa": 0.0, "sp": 0.0}, **{x: etken.log100(v) for x, v in k.items()})).yuzde()[0] for a in A]
        for k, bek in (("borsa", [-13, 0, 0, 0, 0, 0]), ("sp", [0, 0, -11, 0, 0, -9])):
            for (s, _), x, y in zip(q, g(**{k: -10}), bek):
                self.assertAlmostEqual(x, y, delta=1.5 if y else 2.5, msg=(k, s))
        self.assertAlmostEqual(etken.etki(T, t, {"borsa": etken.log100(-10), "altin": 0.0, "sp": 0.0}).v, sum(etken.log100(x) for x in g(borsa=-10)) / 6, delta=0.4)      # bütün, kalemlerinin ortalaması
        ws = sorted(set(T.x) & set(L))
        i, j = (max(n for n, d in enumerate(self.days) if bars.bucket(d, "W") == w) for w in (ws[-3], ws[-1]))
        eur = lambda s, c: math.log((1 + self.beklenen_(s, c, i, j)) / (1 + self.beklenen_("", "EUR", i, j)))
        self.assertAlmostEqual(math.log(L[ws[-1]] / L[ws[-3]]), sum(eur(s if s[:5] != "NAKIT" else "", c) for s, c in q) / 6, delta=0.004)

    def beklenen_(self, sym, kur, i, j):
        """i. günden j. güne TL getirisi, günlük değişimlerden."""
        v = 1.0
        for n in range(i + 1, j + 1):
            v *= 1 + (self.beklenen(sym, kur, n) if sym else (1 + self.beklenen("EQ:THYAO", kur, n)) / (1 + self.g["EQ:THYAO"][n]) - 1)
        return v - 1

    def test_fon(self):
        """Frankfurt'taki dünya fonu DAX'ı izlemez; altın fonu altına bağlıdır. Fonun grubu borsa kimliği olmadığı için ekranlar da denenir."""
        self.assertEqual([risk.home(s)[0] for s in ("INT:SAP.DE", "INT:VWCE.DE", "US:GLD")], ["W:DAX", "W:SPX", "W:SPX"])
        T = etken.taban("US")
        self.assertEqual([e.k for e in T.es], ["altin", "borsa"])
        for k, bek in (("borsa", [-10, 0]), ("altin", [0, -10])):
            for (s, c), y in zip((("INT:VWCE.DE", "EUR"), ("US:GLD", "USD")), bek):
                A = etken.portfoy(T, [(s, c, 1.0)], c, pf.Env())[0][0]
                self.assertAlmostEqual(etken.sonuc(T, A, dict({"altin": 0.0, "borsa": 0.0}, **{k: etken.log100(-10)})).yuzde()[0], y, delta=0.3, msg=(k, s))
        pf.add(self.pid, [pf.draft({"d": self.days[400], "typ": "AL", "sym": s, "qty": 10, "ok": True, "px": str(round(mdb.val("SELECT c FROM bars WHERE inst=? AND d=?", inst.iid(k), self.days[400]), 2))})[0] for s, k in (("VWCE.DE", "INT:VWCE.DE"), ("GLD", "US:GLD"), ("SAP.DE", "INT:SAP.DE"))])
        for p in ({}, {"v": "r"}, {"v": "t"}, {"gr": "ulke"}):
            r = fn.run("PORT", dict(p, pf=str(self.pid)))
            self.assertIsNone(r.get("error"), (p, r.get("error")))
        poz = next(b for b in r["blocks"] if b and b.get("title") == "Pozisyonlar")["rows"]
        self.assertEqual({x["code"]["v"]: x["g"] for x in poz}, {"VWCE.DE": "Dünya", "GLD": "ABD borsa fonu", "SAP.DE": "Almanya"})

    def test_yalniz_bist_eski_yontemle(self):
        env = pf.Env()
        self.assertEqual((risk.lag(["EQ:THYAO", "CMD:GRAMALTIN"]), risk.lag(["EQ:THYAO", "INT:SAP.DE"]), risk.lag(["US:AAPL"])), (1, 5, 5))
        h = risk.history(["EQ:THYAO", risk.BENCH], self.days[300], env)
        self.assertIs(risk.steady(h, 1), h)
        self.assertEqual(risk.periods(["EQ:THYAO"]), list(risk.WINDOWS))
        r = h.r["EQ:THYAO"]
        self.assertEqual(risk.measure(h.days, r, h.r[risk.BENCH], 40.0, 1), stats.risk(h.days, risk.index(r), 40.0, risk.index(h.r[risk.BENCH])))

    def test_saat_farki(self):
        """Haber Tokyo kapandıktan sonra gelir: New York aynı gün, Tokyo ertesi gün oynar. Gerçekte birlikte düşen iki borsa günlük getiride ilişkisiz görünür."""
        rnd = random.Random(3)
        n = [rnd.gauss(0.0005, 0.01) for _ in range(6001)]
        ny, tk = n[1:], n[:-1]
        self.assertLess(abs(stats.corr(ny, tk)), 0.04)
        a, b = risk.pooled(ny, 5), risk.pooled(tk, 5)
        self.assertAlmostEqual(stats.corr(a, b), 0.8, 1)                  # beş günün dördü ortak
        self.assertAlmostEqual(stats.mean(a), stats.mean(ny), 5)
        self.assertAlmostEqual(stats.std(a) / stats.std(ny), 1, 1)         # tek borsada pencerenin etkisi yok
        mix = [(x + y) / 2 for x, y in zip(ny, tk)]
        days = [tr.ymd(dt.date(2000, 1, 1) + dt.timedelta(days=i)) for i in range(6001)]
        one, five = risk.measure(days, mix, ny, 0.0, 1), risk.measure(days, mix, ny, 0.0, 5)
        self.assertAlmostEqual(one["var95"], (1.645 * 0.01 / 2 ** 0.5 - 0.0005) * 100, 1)
        self.assertAlmostEqual(five["var95"], (1.645 * 0.01 * 0.9 ** 0.5 - 0.0005) * 100, 1)      # iki borsa birlikte düşer: payda √((1+0,8)/2)
        self.assertEqual((one["maxdd"], one["cagr"]), (five["maxdd"], five["cagr"]))

    def test_ekranlar(self):
        txt = lambda r: " ".join(str(b.get("text") or "") for b in r["blocks"] if b)

        def run(code, **p):
            r = fn.run(code, p)
            self.assertIsNone(r.get("error"), (code, p, r.get("error")))
            r["blocks"] = [b for b in r["blocks"] if b]
            return r
        with mock.patch.object(etken, "ulkeler", lambda: ["DE", "US"]):      # bu depo üç yıllık; ekran beş yıl ister
            r = run("STRS", syms="SAP.DE, SHEL.L", v="s", borsa="-10")
        t = next(x["blocks"][0] for x in r["blocks"] if x["t"] == "row" and x["blocks"][0].get("title") == "Senin senaryonun kalemleri")
        self.assertAlmostEqual({x["code"]["v"]: x["g"] for x in t["rows"]}["SAP.DE"], -13, delta=0.7)
        self.assertAlmostEqual(r["blocks"][1]["items"][0]["v"], sum(x["g"] for x in t["rows"]) / 2, 6)      # toplam, kalemlerin katkılarının toplamı
        sens = next(b for b in r["blocks"] if str(b.get("title")).startswith("Duyarlıklar"))
        self.assertEqual([(x["code"]["v"], round(x["borsa"]["v"], 1)) for x in sens["rows"][:1]], [("SAP.DE", 1.3)])
        d = run("STRS", syms="SAP.DE")["blocks"][0]["blocks"][0]
        self.assertEqual([x["label"] for x in d["cols"]][:4], ["Dönem", "Günler", "SAP.DE", "DAX"])
        self.assertNotIn("Dolar", [x["label"] for x in d["cols"]])
        for x in d["rows"]:                                              # kendi parasıyla: kurun payı yok, DAX'ın 1,3 katı
            self.assertAlmostEqual(math.log1p(x["p"] / 100), 1.3 * math.log1p(x["m"] / 100), delta=0.01)
        self.assertIn("beş günlük", txt(run("MC", syms="SAP.DE, 7203.T, THYAO", y="1", b="n", g="elle", gr="30")))
        r = run("OPT", syms="SAP.DE, 7203.T, THYAO, AAPL", y="2")
        self.assertIn("Japonya 09:30, Türkiye 18:10, Almanya 19:30, ABD 00:00", txt(r))
        mu = next(b for x in r["blocks"] if x["t"] == "row" for b in x["blocks"] if b.get("title") == "Ağırlıklar, %")["rows"]
        b = {"SAP.DE": 1.3, "7203.T": 0.8, "THYAO": 1.2, "AAPL": 1.1}
        for x in mu:                                                     # beklenen getiri: kendi endeksine beta × %5 prim, faiz bilinmiyor (sıfır)
            self.assertAlmostEqual(x["mu"], risk.compound(b[x["code"]["v"]] * 0.05) * 100, delta=0.1)
        pf.add(self.pid, [pf.draft({"d": self.days[400], "typ": "AL", "sym": s, "qty": q, "ok": True, "px": str(round(mdb.val("SELECT c FROM bars WHERE inst=? AND d=?", inst.iid(k), self.days[400]), 2))})[0]
                          for s, k, q in (("SAP.DE", "INT:SAP.DE", 10), ("7203.T", "INT:7203.T", 1000), ("THYAO", "EQ:THYAO", 500))])
        r = run("PORT", v="r", pf=str(self.pid))
        self.assertIn("Günlük getiriyle ölçülseydi kötü gün", txt(r))
        t = next(b for b in r["blocks"] if b.get("title") == "Risk nereden geliyor")
        for gr, g in (("borsa", ["Almanya · Xetra, Frankfurt", "Japonya · Tokyo", "Türkiye · Borsa İstanbul"]), ("ulke", ["Almanya", "Japonya", "Türkiye"]), ("para", ["Avro", "TL", "Yen"])):
            poz = next(b for b in run("PORT", pf=str(self.pid), gr=gr)["blocks"] if b.get("title") == "Pozisyonlar")
            self.assertEqual(sorted({x["gr"].rsplit(" · ", 2)[0] for x in poz["rows"]}), g)
        self.assertEqual({x["code"]["v"]: round(x["beta"]["v"] if isinstance(x["beta"], dict) else x["beta"], 1) for x in t["rows"]}, {"SAP.DE": 1.3, "7203.T": 0.8, "THYAO": 1.2})


class Ekran(_Dunya):
    """İzleme listesi, alarm formu ve işlem kaydı."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()

    def tablo(self, code, title="", **p):
        r = fn.run(code, p)
        self.assertIsNone(r.get("error"), (code, p, r.get("error")))
        return next(b for b in r["blocks"] if b and b["t"] == "table" and b["title"] == title), r

    def liste(self, xs):
        udb.ex("DELETE FROM watch")
        fn.ACTIONS["watch_new"]({"name": "L", "from": "bos", "syms": xs})
        return str(udb.val("SELECT id FROM watch"))

    def test_izleme_listesi(self):
        i = self.liste("SAP.DE, THYAO, 7203.T, AAPL, SHEL.L, 0700.HK, USDTRY, SAN.PA")
        t, r = self.tablo("MON", l=i)
        self.assertEqual([(x["code"]["v"], x["ccy"], (x["st"] or {}).get("v")) for x in t["rows"]],
                         [("SAP.DE", "EUR", "23 Ara"), ("THYAO", "TL", "25 Ara"), ("7203.T", "JPY", "25 Ara"), ("AAPL", "USD", "24 Ara"), ("SHEL.L", "GBP", "24 Ara"), ("0700.HK", "HKD", None), ("USDTRY", "TL", None), ("SAN.PA", "EUR", None)])
        t, r = self.tablo("MON", l=i, gr="borsa")
        g = [x["g"] for x in t["rows"]]
        self.assertEqual([x["code"]["v"] for x in t["rows"]], ["SAP.DE", "THYAO", "7203.T", "AAPL", "SHEL.L", "0700.HK", "USDTRY", "SAN.PA"])
        self.assertEqual((SAAT.sub("", g[0]), g[2].split(" · ")[0], g[6]), ("Almanya · Xetra, Frankfurt", "Japonya", "Döviz"))
        t, r = self.tablo("MON", l=self.liste("SAP.DE, THYAO, SAN.PA, AAPL, SAN.MC, LINK"), gr="para")      # aynı paralar bitişik, grup ve satır sırası kullanıcının
        self.assertEqual([x["code"]["v"] for x in t["rows"]], ["SAP.DE", "SAN.PA", "SAN.MC", "THYAO", "LINK", "AAPL"])
        t, r = self.tablo("MON", l=self.liste("SAP.DE/THYAO, SAP.DE"))                                      # yabancı hisseyle başlayan oran hisse sanılmaz
        self.assertEqual([x["code"]["v"] for x in t["rows"]], ["SAP.DE/THYAO", "SAP.DE"])

    def test_yabanci_fon(self):
        """Fonun grubu “Dünya fonu”dur, borsası kodunun ekinden bulunur."""
        i = self.liste("VWCE.DE, SAP.DE, THYAO")
        for v in ("f", "t"):
            t, _ = self.tablo("MON", l=i, v=v)
            self.assertEqual([x["code"]["v"] for x in t["rows"]], ["VWCE.DE", "SAP.DE", "THYAO"])
        for gr, bek in (("borsa", "Almanya · Xetra, Frankfurt"), ("tur", "Dünya borsa fonu"), ("ulke", "Dünya"), ("sektor", "Dünya borsa fonu")):
            t, _ = self.tablo("MON", l=i, gr=gr)
            self.assertEqual(SAAT.sub("", next(x["g"] for x in t["rows"] if x["code"]["v"] == "VWCE.DE")), bek)
        a = {s: pf.asset(s) for s in ("INT:VWCE.DE", "INT:CSPX.L", "US:GLD", "US:SAZ", "US:AAPL", "EQ:THYAO", "INT:SAP.DE")}
        self.assertEqual(sorted(pf.asset("OZEL:EV")), sorted(pf.asset("EQ:THYAO")))      # elle fiyatlanan varlığın kimliği de aynı alanlarla
        self.assertEqual([pf.kind_of(x) for x in a.values()], ["Dünya borsa fonu", "Dünya borsa fonu", "ABD borsa fonu", "ABD borsa tahvili", "ABD hissesi", "Hisse", "Dünya hissesi"])
        self.assertEqual([pf.is_firm(x) for x in a.values()], [False, False, False, False, True, True, True])
        self.assertEqual([kisisel.country(x) for x in a.values()], ["Dünya", "ABD", None, "ABD", "ABD", "Türkiye", "Almanya"])
        r = inst.need("INT:VWCE.DE")
        self.assertEqual((al.fits(r, "px"), al.fits(r, "rvol")), ("", ""))
        self.assertIn("yalnız hisselerde", al.fits(r, "fk"))
        self.assertIsNone(fn.run("ALRT", {"s": "VWCE.DE"}).get("error"))

    def test_ilk_liste(self):
        """İlk listenin formu boş liste açmaz, ne yazılacağını söyler; sonraki listeler boş açılabilir."""
        udb.ex("DELETE FROM watch")
        f = next(b for b in fn.run("MON", {})["blocks"] if b and b["t"] == "form")
        self.assertEqual([x["value"] for x in f["fields"] if x["id"] == "from"], [""])
        with self.assertRaises(UserError) as q:
            fn.ACTIONS["watch_new"]({"name": "Takip", "syms": "", "from": ""})
        self.assertIn("altın", q.exception.hint)
        self.assertEqual(udb.val("SELECT COUNT(*) FROM watch"), 0)
        fn.ACTIONS["watch_new"]({"name": "Takip", "syms": "THYAO, SAP.DE", "from": ""})
        self.assertEqual(udb.val("SELECT syms FROM watch"), "EQ:THYAO,INT:SAP.DE")
        fn.ACTIONS["watch_new"]({"name": "Boş", "syms": ""})
        self.assertEqual(udb.val("SELECT syms FROM watch WHERE name='Boş'"), "")

    def test_kod_yerine_ad(self):
        """Elle doldurulan kutuda adın başı da yeter, komut satırındaki gibi; yapıştırılan tabloda tahmin yapılmaz."""
        self.liste("vodafone, THYAO, toyota")
        self.assertEqual(udb.val("SELECT syms FROM watch"), "INT:VOD.L,EQ:THYAO,INT:7203.T")
        self.assertEqual(al.check("vodafone", "px", ">", "1")["sym"], "INT:VOD.L")
        x = {"d": G4, "typ": "AL", "sym": "vodafone", "qty": "10", "px": "0,90"}
        t, e, w, i = pf.draft(x)
        self.assertEqual((t["sym"], t["ccy"], e, w), ("INT:VOD.L", "GBP", [], []))
        self.assertIn("“vodafone”", " ".join(i))
        self.assertEqual(fn.ACTIONS["tx_info"]({"sym": "vodafone", "d": G4})["label"], "VOD.L")
        t, e, *_ = pf.draft(x, table=True)
        self.assertIsNone(t)
        self.assertIn("“vodafone” bulunamadı", e[0])
        fn.ACTIONS["note_save"]({"title": "n", "body": "b", "sym": "vodafone"})
        self.addCleanup(udb.ex, "DELETE FROM notes")
        self.assertEqual(udb.val("SELECT sym FROM notes"), "INT:VOD.L")

    def test_birkac_borsadaki_kod(self):
        """O günün fiyatı depoda yok; bugün Madrid'de 9,10, Paris'te 84 avro olan SAN: 88,50 Paris'i gösterir, yine de onay istenir."""
        self.addCleanup(mdb.ex, "DELETE FROM quotes WHERE sym LIKE 'INT:SAN.%'")
        kotasyon("INT:SAN.PA", 84.0, 83.0, 20261224)
        kotasyon("INT:SAN.MC", 9.1, 9.0, 20261224)
        for px, kod in (("88,50", "INT:SAN.PA"), ("9,10", "INT:SAN.MC")):
            t, err, warn, _ = pf.draft({"d": "2024-03-07", "typ": "AL", "sym": "SAN", "qty": "50", "px": px, "ccy": "EUR"})
            self.assertEqual((t["sym"], err), (kod, []))
            self.assertIn("birkaç borsada var", " ".join(warn))

    def test_bist_listesi_degismez(self):
        t, r = self.tablo("MON", l=self.liste("THYAO, LINK"))
        ids = [c["id"] for c in t["cols"]]
        self.assertTrue({"tp", "ev"} <= set(ids) and not {"ccy", "st"} & set(ids), ids)
        self.assertEqual([o[0] for c in r["controls"] if c["id"] == "gr" for o in c["options"]], ["", "tur", "sektor"])
        t, r = self.tablo("MON", l=self.liste("SAP.DE, AAPL"))                                              # yalnız BIST'te dolan sütunlar yok
        self.assertFalse({"tp", "ev"} & {c["id"] for c in t["cols"]})

    def test_alarm_formu(self):
        r = fn.run("ALRT", {"s": "SAP.DE"})
        f = next(b for b in r["blocks"] if b and b["t"] == "form" and b["action"] == "alert_new")
        self.assertEqual([(x["id"], x["label"]) for x in f["fields"] if x["id"] == "value"], [("value", "Fiyat, EUR")])
        self.assertRegex(f["note"], r"Almanya borsası (kapalı, açılış|açık, kapanış) \d\d:\d\d")          # testin çalıştığı saate göre değişir
        ids = {o[0] for c in r["controls"] if c["id"] == "f" for o in c["options"]}
        self.assertFalse({"kap", "bilanco", "tarama"} & ids)
        self.assertTrue({"px", "pct", "rvol", "rsi", "zirve", "hi52"} <= ids, ids)

    def test_islem_formu(self):
        A = fn.ACTIONS
        x = A["tx_info"]({"sym": "SAP.DE", "d": "2026-06-01", "px": "", "ccy": ""})
        self.assertEqual((x["label"], x["ccy"], x["fx"], x["own"]), ("SAP.DE", "EUR", "53,1000", "EUR"))
        self.assertEqual(([z["sym"] for z in x["same"]], [z["sym"] for z in A["tx_info"]({"sym": "SAP", "d": "", "px": ""})["same"]]), ([], ["INT:SAP.DE", "INT:SAP.TO"]))      # yalın kod birkaç borsada varsa öteki borsalar önerilir
        kur = lambda: udb.val("SELECT fx FROM tx ORDER BY id DESC LIMIT 1")
        with self.assertRaisesRegex(UserError, "aralığı dışında: 2.900,0 JPY"):
            A["tx_save"]({"pf": self.pid, "typ": "AL", "sym": "7203.T", "d": "2026-06-01", "qty": "10", "px": "2000"})
        A["tx_save"]({"pf": self.pid, "typ": "AL", "sym": "7203.T", "d": "2026-06-01", "qty": "10", "px": "2900"})
        k = next(x for x in fn.run("ISL", {"s": "7203.T"})["blocks"] if x and x["t"] == "tiles")["items"]
        self.assertEqual([(x["k"], x["f"]) for x in k[1:3]], [("Ortalama maliyet", "n1"), ("Son fiyat", "n1")])      # yenin basamağı panel başlığındaki gibi
        b = {"pf": self.pid, "typ": "AL", "sym": "SAP.DE", "d": "2026-06-01", "qty": "10", "px": "181"}
        A["tx_save"](dict(b, fx=x["fx"]))
        self.assertIsNone(kur())                                          # kendiliğinden dolan kur yazılmaz: kaynak düzelirse işlem de düzelir
        A["tx_save"](dict(b, fx="55,5"))
        self.assertEqual(kur(), 55.5)
        v = pf.view(self.pid)[0].pos["INT:SAP.DE"]
        self.assertAlmostEqual(v.cost(4), 1810 * 53.1 + 1810 * 55.5)

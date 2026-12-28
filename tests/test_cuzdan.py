"""Örnek portföy, hüküm cümleleri, ülkeye göre kıyas, kurum dosyaları, takvim dosyası ve listeye bağlı alarm.

tests/kurum/ altındaki dosyaların bütün hesapları uydurmadır; beklenen satırlar dosyaya bakılarak elle yazılmıştır, programdan alınmaz. Ağ yoktur.
"""
import base64
import datetime as dt
import io
import pathlib
import unittest
import zipfile
from unittest import mock

from bt import fn
from bt.core import cal, db, settings, tr
from bt.core.db import mdb, udb
from bt.core.errors import UserError
from bt.fn import kisisel
from bt.model import ekstre, inst, kurum, pf

db.init()
fn.load_all()

PAZAR = dt.datetime(2026, 12, 27, 15, 0, tzinfo=cal.TZ)
ORNEK = pathlib.Path(__file__).with_name("kurum")
HISSE = [("EQ", "THYAO", "Türk Hava Yolları", "TRY", None), ("US", "AAPL", "Apple Inc.", "USD", "US0378331005"), ("US", "MSFT", "Microsoft Corporation", "USD", "US5949181045"), ("US", "KO", "Coca-Cola Company", "USD", "US1912161007"), ("US", "NVDA", "NVIDIA Corporation", "USD", "US67066G1040"),
         ("US", "VTI", "Vanguard Total Stock Market ETF", "USD", None), ("US", "SAP", "SAP SE ADR", "USD", "DE0007164600"), ("INT", "SAP.DE", "SAP SE", "EUR", "DE0007164600"), ("INT", "SHEL.L", "Shell plc", "GBP", "GB00BP6MXD84"),
         ("INT", "ASML.AS", "ASML Holding NV", "EUR", "NL0010273215"), ("INT", "RELIANCE.NS", "Reliance Industries Ltd.", "INR", "INE002A01018"), ("INT", "VWCE.DE", "Vanguard FTSE All-World UCITS ETF", "EUR", "IE00BK5BQT80"), ("CRY", "BTCUSD", "Bitcoin", "USD", None)]
KUR = {"USDTRY": 40.0, "EURTRY": 44.0, "GBPTRY": 50.0, "INRTRY": 0.5}      # bütün günlerde aynı: 1 EUR = 1,10 USD, 1 GBP = 1,25 USD
A, S = "US:AAPL", "INT:SAP.DE"

# dosya → eklenecek satırlar: gün, tür, sembol, adet, fiyat, para, komisyon, vergi, tutar
BEKLENEN = {
    "ibkr.csv": [(20260227, "PARA_GIR", None, None, None, "EUR", 0, 0, 6000), (20260302, "AL", A, 10, 250.5, "USD", 1, 0, None), (20260302, "KUR_CIK", None, None, None, "EUR", 0, 0, 3000), (20260302, "KUR_GIR", None, None, None, "USD", 0, 0, 3300),
                 (20260302, "MASRAF", None, None, None, "EUR", 0, 0, 2), (20260403, "FAIZ", None, None, None, "EUR", 0, 0, 3.21), (20260403, "MASRAF", None, None, None, "EUR", 0, 0, 1.5), (20260601, "AL", S, 12, 180.1, "EUR", 3, 0, None),
                 (20260831, "BOLUNME", A, 4, None, "USD", 0, 0, None), (20261001, "SAT", A, 15, 70, "USD", 1.25, 0, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.98, 5.52)],
    # tutarlar avro, fiyat dolar: 1000 avroluk alış 1100 dolar, komisyon 0,9090909 × 1,1 = 1 dolar; temettü (2,4 − 0,36) × 1,1
    "ibkr-gecmis.csv": [(20260529, "PARA_GIR", None, None, None, "EUR", 0, 0, 2000), (20260601, "AL", S, 2, 180, "EUR", 3, 0, None), (20260703, "FAIZ", None, None, None, "EUR", 0, 0, 1.3), (20261001, "AL", A, 10, 110, "USD", 1, 0, None),
                        (20261112, "TEMETTU", A, None, None, "USD", 0, 0.396, 2.244)],
    # dolar komisyon avro hissede 1,1 / 1,1 = 1 avro
    "ibkr-flex.csv": [(20260529, "PARA_GIR", None, None, None, "EUR", 0, 0, 2500), (20260601, "AL", S, 5, 180, "EUR", 1, 0, None), (20260601, "KUR_CIK", None, None, None, "EUR", 0, 0, 1000), (20260601, "KUR_GIR", None, None, None, "USD", 0, 0, 1100),
                      (20260601, "MASRAF", None, None, None, "USD", 0, 0, 2), (20260703, "MASRAF", None, None, None, "USD", 0, 0, 0.75), (20261001, "AL", A, 10, 110, "USD", 1, 0, None), (20261102, "SAT", A, 4, 112, "USD", 1, 0.02, None),
                      (20261112, "TEMETTU", A, None, None, "USD", 0, 0.23, 1.33)],
    "schwab.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 5000), (20260302, "AL", A, 10, 250.5, "USD", 0, 0, None), (20260302, "AL", "US:KO", 20, 65.1, "USD", 0, 0, None), (20260401, "VIRMAN_GIR", "US:MSFT", 3, 400, "USD", 0, 0, None),
                   (20260615, "MASRAF", None, None, None, "USD", 0, 0, 15), (20260831, "BOLUNME", A, 4, None, "USD", 0, 0, None), (20260929, "FAIZ", None, None, None, "USD", 0, 0, 0.42), (20260930, "SAT", A, 10, 110, "USD", 0.03, 0, None),
                   (20261015, "FAIZ", None, None, None, "USD", 0, 0, 12.34), (20261112, "TEMETTU", A, None, None, "USD", 0, 1.17, 6.63), (20261113, "AL", "US:KO", 0.1, 70, "USD", 0, 0, None), (20261113, "TEMETTU", "US:KO", None, None, "USD", 0, 0, 7)],
    "fidelity.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 5000), (20260302, "AL", A, 25, 100.2, "USD", 4.95, 0, None), (20260302, "AL", "US:KO", 20, 65.1, "USD", 0, 0, None), (20261001, "SAT", A, 10, 110, "USD", 0.03, 0, None),
                     (20261030, "FAIZ", None, None, None, "USD", 0, 0, 3.11), (20261112, "AL", "US:KO", 0.085, 70, "USD", 0, 0, None), (20261112, "TEMETTU", "US:KO", None, None, "USD", 0, 1.05, 5.95)],
    "robinhood.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 3000), (20260302, "AL", A, 10, 250.5, "USD", 0, 0, None), (20260401, "VIRMAN_GIR", "US:KO", 1, 65, "USD", 0, 0, None), (20260831, "BOLUNME", A, 4, None, "USD", 0, 0, None),
                      (20261001, "SAT", A, 10, 110, "USD", 0, 0, None), (20261102, "MASRAF", None, None, None, "USD", 0, 0, 5), (20261112, "TEMETTU", A, None, None, "USD", 0, 0, 7.8)],
    "vanguard.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 6000), (20260302, "AL", "US:VTI", 20, 290, "USD", 0, 0, None), (20260901, "SAT", "US:VTI", 8, 310, "USD", 1.25, 0, None), (20261001, "AL", "US:VTI", 0.5, 300, "USD", 0, 0, None),
                     (20261001, "TEMETTU", "US:VTI", None, None, "USD", 0, 0, 150)],
    # komisyon dosyanın kuruyla dolara döner: 1,50 £ × 1,25 ve 0,65 £ × 1,28; Shell pens ile yazılır, vergisi 15 £; temettü 1,04 £ × 1,25
    "trading212.csv": [(20260227, "PARA_GIR", None, None, None, "GBP", 0, 0, 3000), (20260302, "AL", A, 10, 125, "USD", 1.875, 0, None), (20260505, "AL", "US:NVDA", 2, 1100, "USD", 0, 0, None), (20260601, "AL", "INT:SHEL.L", 100, 30, "GBP", 15, 0, None),
                       (20260701, "FAIZ", None, None, None, "GBP", 0, 0, 0.37), (20260803, "BOLUNME", "US:NVDA", 10, None, "USD", 0, 0, None), (20261001, "SAT", A, 4, 140, "USD", 0.832, 0, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.23, 1.3),
                       (20261201, "PARA_CIK", None, None, None, "GBP", 0, 0, 100), (20261202, "PARA_CIK", None, None, None, "GBP", 0, 0, 12.4)],
    # avro komisyon dosyanın kuruyla: 2 × 1,10, 2 × 1,12 ve 4,90 × 0,840336
    "degiro-islemler.csv": [(20260601, "AL", "INT:SHEL.L", 20, 30, "GBP", 4.1176464, 0, None), (20260601, "AL", S, 5, 180, "EUR", 4.9, 0, None), (20261001, "AL", A, 10, 110, "USD", 2.2, 0, None), (20261102, "SAT", A, 4, 112, "USD", 2.24, 0, None)],
    "degiro-hesap.csv": [(20260929, "PARA_GIR", None, None, None, "EUR", 0, 0, 1014.5), (20261001, "AL", A, 10, 110, "USD", 0, 0, None), (20261001, "KUR_CIK", None, None, None, "EUR", 0, 0, 1000), (20261001, "KUR_GIR", None, None, None, "USD", 0, 0, 1100),
                         (20261001, "MASRAF", A, None, None, "EUR", 0, 0, 2), (20261102, "MASRAF", None, None, None, "EUR", 0, 0, 2.5), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.23, 1.33)],
    # avroyla alınan ABD hissesi günün kuruyla dolara döner; temettü dosyadaki 0,78 $ ÷ 0,70 € ile
    "traderepublic.csv": [(20260227, "PARA_GIR", None, None, None, "EUR", 0, 0, 1498.5), (20260601, "AL", S, 4, 181, "EUR", 1, 0, None), (20261001, "AL", A, 5, 110, "USD", 1.1, 0, None), (20261002, "AL", "CRY:BTCUSD", 0.01, 99000, "USD", 1.1, 0, None),
                          (20261031, "FAIZ", None, None, None, "EUR", 0, 0, 0.82), (20261102, "SAT", A, 2, 113.3, "USD", 1.1, 1.21, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.200571, 0.579429), (20261120, "PARA_CIK", None, None, None, "EUR", 0, 0, 25)],
    "revolut.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 3000), (20260302, "AL", A, 10, 250.5, "USD", 0, 0, None), (20260831, "BOLUNME", A, 4, None, "USD", 0, 0, None), (20261001, "SAT", A, 10, 110, "USD", 0.5, 0, None),
                    (20261005, "MASRAF", None, None, None, "USD", 0, 0, 1.12), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.99, 5.64), (20261201, "PARA_CIK", None, None, None, "USD", 0, 0, 200)],
    # 880 $ ÷ 1,10 = 800 €
    "etoro.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 2000), (20260302, "AL", "US:KO", 10, 65.1, "USD", 0, 0, None), (20260601, "AL", "INT:ASML.AS", 1, 800, "EUR", 0, 0, None), (20261001, "SAT", "US:KO", 5, 70, "USD", 0, 0, None),
                  (20261112, "TEMETTU", "US:KO", None, None, "USD", 0, 0, 2.17), (20261201, "MASRAF", None, None, None, "USD", 0, 0, 5)],
    "zerodha.csv": [(20260302, "AL", "INT:RELIANCE.NS", 10, 1400.5, "INR", 0, 0, None), (20261001, "SAT", "INT:RELIANCE.NS", 4, 1510, "INR", 0, 0, None)],
    # brüt 1100 $ ve 1000 € → 1 € = 1,10 $: komisyon 5,50 $. Temettü: brüt 1,56 $, net 1,14 € + vergi 0,26 €
    "portfolio-performance.csv": [(20260227, "PARA_GIR", None, None, None, "EUR", 0, 0, 5000), (20260601, "AL", S, 5, 180, "EUR", 5, 0, None), (20261001, "AL", A, 10, 110, "USD", 5.5, 0, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0.289714, 1.270286),
                                  (20261120, "SAT", S, 3, 183.333333, "EUR", 5, 0, None), (20261201, "MASRAF", None, None, None, "EUR", 0, 0, 2), (20261202, "VIRMAN_GIR", "INT:VWCE.DE", 1, 95, "EUR", 0, 0, None), (20261203, "PARA_CIK", None, None, None, "EUR", 0, 0, 100)],
    "ghostfolio.csv": [(20260302, "AL", A, 4, 250.5, "USD", 1, 0, None), (20260601, "AL", S, 5, 180, "EUR", 4.9, 0, None), (20261001, "AL", "CRY:BTCUSD", 0.02, 100000, "USD", 0, 0, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0, 4.16),
                       (20261201, "MASRAF", None, None, None, "USD", 0, 0, 9.5)],
    "ghostfolio.json": [(20260302, "AL", A, 4, 250.5, "USD", 1, 0, None), (20261112, "TEMETTU", A, None, None, "USD", 0, 0, 4.16)],
    "yahoo.csv": [(20260302, "AL", A, 4, 250.5, "USD", 1, 0, None), (20260601, "AL", S, 5, 180, "EUR", 0, 0, None)],
    "google-finance.csv": [(20260227, "PARA_GIR", None, None, None, "USD", 0, 0, 5000), (20260302, "AL", A, 4, 250.5, "USD", 1, 0, None), (20260601, "AL", S, 5, 180, "EUR", 4.9, 0, None), (20261001, "SAT", A, 6, 110, "USD", 1, 0, None)],
}
AD = {"ibkr": "Interactive Brokers", "ibkr-gecmis": "Interactive Brokers", "ibkr-flex": "Interactive Brokers", "schwab": "Charles Schwab", "fidelity": "Fidelity", "robinhood": "Robinhood", "vanguard": "Vanguard", "trading212": "Trading 212", "degiro-islemler": "DEGIRO",
      "degiro-hesap": "DEGIRO", "traderepublic": "Trade Republic", "revolut": "Revolut", "etoro": "eToro", "zerodha": "Zerodha", "portfolio-performance": "Portfolio Performance", "ghostfolio": "Ghostfolio", "yahoo": "Yahoo Finance", "google-finance": "Google Finance"}
# dosya → (eklenmeyen satırın yeri, nedeninin içinde geçen söz); hiçbiri sessizce atlanmaz
KALAN = {"ibkr.csv": {22: "opsiyon", 25: "elle gir", 33: "temettü satırına"}, "ibkr-gecmis.csv": {9: "temettü satırına", 11: "Döviz çevirme", 12: "Kur farkı"}, "ibkr-flex.csv": {6: "opsiyon", 9: "temettü satırına"},
         "schwab.csv": {4: "temettü satırına", 9: "opsiyon", 16: "Açığa satış"}, "fidelity.csv": {4: "temettü satırına", 8: "para piyasası fonu", 13: "elle gir"}, "robinhood.csv": {6: "opsiyon", 13: "elle gir"}, "vanguard.csv": {12: "para piyasası fonu"},
         "trading212.csv": {8: "Bölünmeden önceki"}, "degiro-islemler.csv": {}, "degiro-hesap.csv": {2: "temettü satırına", 9: "Hesap içi"}, "traderepublic.csv": {10: "opsiyon"}, "revolut.csv": {7: "temettü satırına", 10: "Hesap içi"}, "etoro.csv": {7: "CFD"},
         "zerodha.csv": {4: "opsiyon"}, "portfolio-performance.csv": {}, "ghostfolio.csv": {7: "Alım satım değil"}, "ghostfolio.json": {}, "yahoo.csv": {4: "Yalnız izlenen", 5: "Alış günü yok"}, "google-finance.csv": {6: "Yalnız izlenen"}}


def gunler(sym, px):
    """{gün: kapanış}; aynı kapanış günün en düşüğü ve en yükseğidir."""
    i = inst.iid(sym)
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,1000,NULL,3)", [(i, d, v, v, v, v) for d, v in px.items()])


def yolla(b, ad="dokum.csv", **k):
    return kisisel.tx_file(dict({"ad": ad, "b64": base64.b64encode(b).decode(), "pf": ""}, **k))


def bloklar(r):
    """Ekranın bütün blokları, iç içe olanlar açılmış."""
    out = []
    for b in r.get("blocks", []):
        out += bloklar(b) if b["t"] in ("row", "stack") else [b]
    return out


class _Temel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inst.upsert([{"kind": k, "code": c, "name": n, "ccy": p, "grp": "ABD" if k == "US" else "", "isin": i, "meta": {"sz": 6}} for k, c, n, p, i in HISSE] + [{"kind": "FX", "code": k, "name": k, "ccy": "TRY"} for k in KUR])
        for k, v in KUR.items():
            gunler("FX:" + k, {tr.ymd(dt.date(2026, 1, 1) + dt.timedelta(days=i)): v for i in range(0, 360, 2)})
        gunler("US:MSFT", {20260401: 400.0})
        gunler("US:KO", {20260302: 65.1, 20260401: 65.0, 20261001: 70.0, 20261112: 70.0, 20261113: 70.0})
        cls._now = mock.patch.object(cal, "now", lambda: PAZAR)
        cls._now.start()

    @classmethod
    def tearDownClass(cls):
        cls._now.stop()

    def setUp(self):
        udb.ex("DELETE FROM tx")
        udb.ex("DELETE FROM pf")
        for k in ("pf.draft", "pf.esle"):
            settings.put(k, {})
        pf.clear()
        kisisel._parsed.clear()


class Kurum(_Temel):
    def oku(self, ad):
        return ekstre.read(ekstre.metin((ORNEK / ad).read_bytes()))

    def test_her_kurumun_dosyasi(self):
        self.assertEqual({p.name for p in ORNEK.iterdir() if p.suffix in (".csv", ".json")}, set(BEKLENEN))
        for ad, want in BEKLENEN.items():
            with self.subTest(ad):
                x = self.oku(ad)
                self.assertEqual(x["kurum"], AD[ad.rsplit(".", 1)[0]])
                got = sorted((r["t"] for r in x["rows"] if r["t"]), key=lambda t: (t["d"], t["typ"], t["sym"] or ""))
                want = sorted(want, key=lambda w: (w[0], w[1], w[2] or ""))
                self.assertEqual([(t["d"], t["typ"], t["sym"]) for t in got], [w[:3] for w in want])
                for t, w in zip(got, want):
                    self.assertEqual(t["ccy"], w[5], t)
                    for k, v in zip(("qty", "px", "fee", "tax", "amt"), (w[3], w[4], w[6], w[7], w[8])):
                        if v is None:
                            self.assertIsNone(t[k], (k, t))
                        else:
                            self.assertAlmostEqual(t[k], v, 5, (k, t))
                rest = {r["n"]: r["skip"] or " ".join(r["err"]) for r in x["rows"] if not r["t"]}
                self.assertEqual(set(rest), set(KALAN[ad]))
                for n, soz in KALAN[ad].items():
                    self.assertIn(soz, rest[n])

    def test_her_bicimin_ornegi_ve_kaynagi_var(self):
        ids = {kurum.tani(ekstre.metin((ORNEK / ad).read_bytes()))[0].id for ad in BEKLENEN}
        self.assertEqual(ids, {b.id for b in kurum.BICIM} - {"ibkr-flex-nakit"} | {"ibkr", "degiro", "degiro-hesap", "pp"})
        self.assertTrue(all(b.kaynak and b.ad in kurum.ADLAR for b in (*kurum.BICIM, kurum.DG, kurum.DGH, kurum.PPB, kurum.IBH)))

    def test_turkce_tablo_kurum_sayilmaz(self):
        for t in ("Tarih;İşlem;Sembol;Adet;Fiyat;Komisyon\n02.03.2026;Alış;THYAO;100;285,50;28,55", "Date,Type,Symbol,Quantity,Price\n2026-03-02,Buy,AAPL,10,250.5", ""):
            self.assertIsNone(kurum.tani(t))

    def test_dosyanin_kendi_adedi_karsilastirilir(self):
        self.assertEqual(self.oku("ibkr.csv")["elde"], {S: 12.0, A: 25.0})
        self.assertEqual(self.oku("vanguard.csv")["elde"], {"US:VTI": 12.5})      # para piyasası fonu varlık sayılmaz

    def test_geri_alinan_temettu_ve_yalniz_kalan_kesinti(self):
        t = "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n2026-06-10T04:00:00Z,KO,DIVIDEND,,,$5.10,USD,1.1\n2026-06-12T04:00:00Z,KO,DIVIDEND,,,-$5.10,USD,1.1\n2026-09-10T04:00:00Z,KO,DIVIDEND TAX (CORRECTION),,,-$0.70,USD,1.1\n2026-09-11T04:00:00Z,KO,DIVIDEND TAX (CORRECTION),,,$0.30,USD,1.1"
        x = ekstre.read(t)["rows"]
        self.assertEqual([bool(r["skip"]) for r in x], [True, True, False, False])
        self.assertEqual([(r["t"]["typ"], r["t"]["amt"]) for r in x[2:]], [("MASRAF", 0.7), ("FAIZ", 0.3)])

    def test_iki_hesap_arasindaki_aktarim_para_girisi_degildir(self):
        h = "Run Date,Account,Account Number,Action,Symbol,Description,Type,Quantity,Price,Commission,Fees,Accrued Interest,Amount,Settlement Date\n"
        x = ekstre.read(h + "03/02/2026,A,111,TRANSFERRED FROM 222,,No Description,Cash,,,,,,1500,\n03/02/2026,B,222,TRANSFERRED TO 111,,No Description,Cash,,,,,,-1500,\n03/02/2026,A,111,Electronic Funds Transfer Received,,No Description,Cash,,,,,,900,")
        self.assertEqual([(r["skip"] and "aktarım", r["t"] and r["t"]["amt"]) for r in x["rows"]], [("aktarım", None), ("aktarım", None), ("", 900.0)])
        self.assertIn("2 hesap", x["notes"][0])

    def test_bolunme_kaynaktan_biliniyorsa_satir_gerekmez(self):
        with mock.patch.object(pf, "splits", lambda i: [(20260831, 4.0)] if i == inst.iid(A) else []):
            x = self.oku("schwab.csv")["rows"]
        self.assertEqual([r["skip"] for r in x if r["n"] == 10], [kurum.BOLUNDU])

    def test_bolunme_orani_bulunamazsa_hata(self):
        t = "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n2026-08-31T04:00:00Z,AAPL,STOCK SPLIT,30,,$0,USD,1.1"
        self.assertIn("oranı dosyadan bulunamadı", ekstre.read(t)["rows"][0]["err"][0])

    def test_sayi_ve_tarih(self):
        for s, v, b in (("$1,234.56", 0, 1234.56), ("(1,234.56)", 0, -1234.56), ("-€30.93", 0, -30.93), ("USD 222.54", 0, 222.54), ("26,45", 0, 26.45), ("1.234,56", 0, 1234.56), ("1,500", 0, 1500), ("1,500", 1, 1.5), ("1.500", 1, 1500), ("1.500", 0, 1.5),
                        ("0.001", 0, 0.001), ("-1\u202f046,3825", 0, -1046.3825), ("4.4E-4", 0, 4.4e-4), ("", 0, None), ("-", 0, None), ("$0", 0, 0), ("1,234,567", 0, 1234567), ("0,125", 0, 0.125)):
            self.assertEqual(kurum.say(s, bool(v)), b, s)
        for s, ay, b in (("2026-03-02, 10:15:20", 0, 20260302), ("06/10/2024 as of 06/07/2024", 1, 20240607), ("11/2/2026", 1, 20261102), ("02-11-2026", 0, 20261102), ("Mar 2, 2026", 1, 20260302), ("20260302;101520", 0, 20260302), ("02 Mar 2026", 0, 20260302),
                         ("31/31/2026", 0, 0), ("", 0, 0)):
            self.assertEqual(kurum.gun(s, bool(ay)), b, s)


def excel(rows):
    """Tek sayfalık xlsx: metin satır içinde, sayı sayı olarak."""
    from xml.sax.saxutils import escape
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    cell = lambda v: f"<c><v>{v}</v></c>" if isinstance(v, (int, float)) else f'<c t="inlineStr"><is><t>{escape(v)}</t></is></c>'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Özet" sheetId="1"/><sheet name="Account Activity" sheetId="2"/></sheets></workbook>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{ns}"><sheetData><row>{cell("Account Statement")}</row></sheetData></worksheet>')
        z.writestr("xl/worksheets/sheet2.xml", f'<worksheet xmlns="{ns}"><sheetData>' + "".join(f"<row>{''.join(map(cell, r))}</row>" for r in rows) + "</sheetData></worksheet>")
    return b.getvalue()


class Dosya(_Temel):
    """Dosya bırakma: çözme, önizleme, sembol tanıtma, sağlama, kaydetme ve geri alma."""

    def test_excel(self):
        import csv
        xs = [r for r in csv.reader((ORNEK / "etoro.csv").read_text(encoding="utf8").splitlines())]
        t = ekstre.metin(excel(xs))
        self.assertEqual([r["t"] for r in ekstre.read(t)["rows"]], [r["t"] for r in ekstre.read((ORNEK / "etoro.csv").read_text(encoding="utf8"))["rows"]])
        # 46083 Excel'de 2 Mart 2026'dır; adet sütunundaki aynı sayı tarih sayılmaz
        t = ekstre.metin(excel([["Symbol", "ISIN", "Trade Date", "Trade Type", "Quantity", "Price"], ["RELIANCE", "INE002A01018", 46083.0, "buy", 46083.0, 1400.5]]))
        r = ekstre.read(t)["rows"][0]["t"]
        self.assertEqual((r["d"], r["qty"], r["px"]), (20260302, 46083.0, 1400.5))

    def test_karakter_kumeleri_ve_html(self):
        t = "Tarih;İşlem;Sembol;Adet;Fiyat\n02.03.2026;Alış;AAPL;10;250,50"
        for b in (t.encode(), t.encode("utf-8-sig"), t.encode("utf-16"), t.encode("cp1254")):
            self.assertEqual(ekstre.metin(b).lstrip("\ufeff"), t)
        h = "<html><table><tr><th>Tarih</th><th>İşlem</th><th>Sembol</th><th>Adet</th><th>Fiyat</th></tr><tr><td>02.03.2026</td><td>Alış</td><td>AAPL</td><td>10</td><td>250,50</td></tr></table></html>"
        self.assertEqual(ekstre.read(ekstre.metin(h.encode()))["rows"][0]["t"]["px"], 250.5)

    def test_okunamayan_dosyalar(self):
        for b, soz in ((b"%PDF-1.7 x", "PDF"), (b"PK\x03\x04bozuk", "açılamadı"), (b"\x89PNG\r\n\x1a\n\x00\x00", "tablo değil"), (b"", "boş"), (b"yalniz bir satir", "")):
            with self.assertRaises(UserError) as e:
                yolla(b)
            self.assertIn(soz, str(e.exception))
        with self.assertRaises(UserError):
            kisisel.tx_file({"ad": "x.csv", "b64": "%%%"})
        self.assertFalse(pf._saved("pf.draft"))

    def test_onizle_kaydet_geri_al(self):
        r = yolla((ORNEK / "ibkr.csv").read_bytes(), "U0000000.csv")
        self.assertIn("Interactive Brokers", r["msg"])
        self.assertEqual(udb.val("SELECT COUNT(*) FROM tx"), 0)          # dosya bırakmak kaydetmek değildir
        bs = bloklar(fn.run("ISL", {"a": r["open"][4:]}))
        eld = next(b for b in bs if b.get("id") == "elde")
        self.assertEqual([(x["sym"]["v"], x["q"], x["x"], x["m"]) for x in eld["rows"]], [("AAPL", 25.0, 25.0, "aynı"), ("SAP.DE", 12.0, 12.0, "aynı")])
        self.assertIn("Şu an 25 AAPL", eld["note"])
        self.assertEqual(next(b for b in bs if b.get("action") == "tx_paste")["fields"][1]["value"], "")      # dosyanın metni kutuya dökülmez
        self.assertIn("11 işlem eklendi", kisisel.tx_commit({"pf": "", "warn": True, "ok": True})["msg"])
        b = pf.build(pf.txs(1) or pf.txs(udb.val("SELECT id FROM pf")), pf.Env(), auto=False)
        # avro: 6000 − 3000 − 2 − 12 × 180,1 − 3 + 3,21 − 1,5; dolar: 3300 − 2505 − 1 + 1050 − 1,25 + 5,52
        self.assertAlmostEqual(b.cash["EUR"], 835.51, 6)
        self.assertAlmostEqual(b.cash["USD"], 1848.27, 6)
        self.assertEqual({s: p.qty for s, p in b.pos.items() if p.qty}, {A: 25.0, S: 12.0})
        # döviz çevirme para girişi sayılmaz: yatırılan yalnız 6000 avrodur
        self.assertAlmostEqual(sum(b.inn.values()) - sum(b.out.values()), 6000 * 44.0, 4)
        yolla((ORNEK / "ibkr.csv").read_bytes())
        bs = bloklar(fn.run("ISL", {"a": "v=c"}))
        self.assertEqual(next(x["v"] for b in bs if b["t"] == "tiles" for x in b["items"] if x["k"] == "Zaten kayıtlı"), 11)      # aynı dosya ikinci kez eklenmez
        kisisel.tx_undo({"batch": udb.val("SELECT batch FROM tx LIMIT 1")})
        self.assertEqual(udb.val("SELECT COUNT(*) FROM tx"), 0)

    def test_bilinmeyen_kod_sorulur_ve_hatirlanir(self):
        t = "Date,Ticker,Type,Quantity,Price per share,Total Amount,Currency,FX Rate\n2026-03-02T15:30:00Z,ZZTOP,BUY - MARKET,10,$20,$200,USD,1.1\n2026-03-03T15:30:00Z,YYZ,BUY - MARKET,1,$5,$5,USD,1.1"
        r = yolla(t.encode())
        f = next(b for b in bloklar(fn.run("ISL", {"a": r["open"][4:]})) if b.get("action") == "tx_esle")
        self.assertEqual([(x["id"], x["value"]) for x in f["fields"] if x["id"][0] in "ks"], [("k0", "ZZTOP"), ("s0", "ZZTOP"), ("k1", "YYZ"), ("s1", "YYZ")])
        with mock.patch.object(inst, "discover", lambda t: None):
            with self.assertRaises(UserError):
                kisisel.tx_esle({"k0": "ZZTOP", "s0": "", "k1": "YYZ", "s1": ""})
            kisisel.tx_esle({"k0": "ZZTOP", "a0": "ZZ Top Corp", "c0": "USD", "s0": "KO", "k1": "YYZ", "a1": "Yerel Fon", "c1": "USD", "s1": "", "ozel": True})
        ts = [r["t"] for r in kisisel._parse(pf._saved("pf.draft")["text"])["rows"]]
        self.assertEqual([(t["sym"], t["ccy"], t["px"]) for t in ts], [("US:KO", "USD", 20.0), ("OZEL:YEREL_FON", "USD", 5.0)])

    def test_dosya_bilgisayardan_cikmaz(self):
        from bt.core import http
        with mock.patch.object(http, "fetch", side_effect=AssertionError("ağa çıkıldı")):
            for ad in BEKLENEN:
                r = yolla((ORNEK / ad).read_bytes(), ad)
                self.assertIsNone(fn.run("ISL", {"a": r["open"][4:]}).get("error"), ad)


class Cevirme(_Temel):
    def test_doviz_cevirme_yatirilan_parayi_degistirmez(self):
        T = lambda d, typ, ccy, amt: {"id": d, "d": d, "typ": typ, "sym": None, "qty": None, "px": None, "ccy": ccy, "fx": None, "fee": 0.0, "tax": 0.0, "amt": amt, "note": "", "pf": 1}
        b = pf.build([T(20260302, "PARA_GIR", "EUR", 1000.0), T(20260303, "KUR_CIK", "EUR", 1000.0), T(20260304, "KUR_GIR", "USD", 1090.0)], pf.Env(), auto=False)
        self.assertEqual({k: round(v, 6) for k, v in b.cash.items() if v}, {"USD": 1090.0})
        self.assertAlmostEqual(sum(b.inn.values()) - sum(b.out.values()), 44000.0, 6)      # 1000 € × 44

    def test_formu_acilir_ve_para_sorar(self):
        for k in ("KUR_GIR", "KUR_CIK"):
            f = next(b for b in bloklar(fn.run("ISL", {"a": f"t={k}"})) if b["t"] == "form")
            self.assertIn("ccy", [x["id"] for x in f["fields"]])


if __name__ == "__main__":
    unittest.main()

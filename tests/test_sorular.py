"""Komut kutusu gündelik soruları anlar: Türkçe ve İngilizce, üç ülkede. Uydurma piyasada (tests/ornek.py) ayrı süreçte çalışır.

Beklenen: "EKRAN" ya da "EKRAN|YEDEĞİ" (ilki bu sürümde yoksa ikincisi), sembol, ek. Ekran o tür sembolü daha kabul etmiyorsa neden açılmadığını söylemesi yeter:
"who owns apple" ORT yabancı hisseyi kabul edene kadar "ORT yalnız BIST hissesi ile çalışır" der, Apple'ın fiyatını yanıtmış gibi göstermez."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from bt.core import paths

KOD = """import json, sys
from tests import ornek
ornek.main(['kur', '2026-12-24T19:30'])
from bt import fn
from bt.core import settings
from bt.fn import _komut as K
from bt.model import inst
fn.load_all()
inst.upsert([{"kind": k, "code": c, "name": n, "ccy": "USD", "grp": g, "meta": {"sz": sz}} for k, c, n, g, sz in (
    ("US", "AAPL", "Apple Inc.", "ABD hissesi", 6), ("US", "MSFT", "Microsoft Corp.", "ABD hissesi", 6), ("US", "NVDA", "NVIDIA Corp.", "ABD hissesi", 6), ("US", "TSLA", "Tesla, Inc.", "ABD hissesi", 6), ("US", "GME", "GameStop Corp.", "ABD hissesi", 4),
    ("US", "A", "Agilent Technologies, Inc.", "ABD hissesi", 5), ("US", "ET", "Energy Transfer LP", "ABD hissesi", 5), ("US", "ON", "ON Semiconductor Corp.", "ABD hissesi", 5), ("US", "ALL", "The Allstate Corp.", "ABD hissesi", 5), ("US", "IT", "Gartner, Inc.", "ABD hissesi", 5),
    ("US", "F", "Ford Motor Company", "ABD hissesi", 6), ("US", "KO", "The Coca-Cola Company", "ABD hissesi", 6), ("US", "GRMN", "Garmin Ltd.", "ABD hissesi", 5), ("US", "BND", "Vanguard Total Bond Market ETF", "ABD fonu", 5), ("US", "SAP", "SAP SE ADR", "ABD hissesi", 6),
    ("FON", "BND", "Bir Portföy Değişken Fon", "Değişken Fon", 0), ("EQ", "CCOLA", "Coca-Cola İçecek", "Hisse", 0), ("EQ", "GARFA", "Garanti Faktoring", "Hisse", 0),
    ("US", "SO", "The Southern Company", "ABD hissesi", 5), ("US", "NOW", "ServiceNow, Inc.", "ABD hissesi", 5), ("US", "CAN", "Canaan Inc.", "ABD hissesi", 2), ("US", "GABC", "German American Bancorp, Inc.", "ABD hissesi", 3), ("US", "BAC", "Bank of America Corp.", "ABD hissesi", 6),
    ("INT", "SAP.DE", "SAP SE", "DE", 6), ("INT", "7203.T", "Toyota Motor Corp.", "JP", 6)) if not inst.get(f"{k}:{c}")])
V, out = json.loads(sys.stdin.read()), []
for dil, ulke, ts in V:
    settings.set('lang', dil); settings.set('ulke', ulke)
    out.append([K.solve(t) for t in ts])
print(json.dumps({'coz': out, 'reg': {k: list(f.kinds or f.opt or ()) for k, f in fn.REG.items()}}))
"""
AAPL, NVDA, TSLA = "US:AAPL", "US:NVDA", "US:TSLA"
SENARYO = "secenek"          # NEOLUR yoksa ne açılacağı sorulur
TR = {   # Türkiye'de, Türkçe
    # eleştirideki tablo
    "bugün ne oldu": ("GUN",), "almanyada ucuz hisseler": ("EQS", "", "ALMANYA"), "strateji test et": ("BTST",), "apple ucuz mu": ("*ucuz", AAPL), "faiz artarsa ne olur": ("NEOLUR", "", "", SENARYO),
    # şirket
    "bir strateji test et": ("BTST",), "strateji nasıl test edilir": ("BTST",), "thyao pahalı mı": ("*ucuz", "EQ:THYAO"), "apple hissesi şu an ucuz mu?": ("*ucuz", AAPL), "apple neden düştü": ("NEDEN|N", AAPL), "nvidia'ya ne oldu": ("NEDEN|N", NVDA),
    "iş bankası bugün neden yükseldi": ("NEDEN|N", "EQ:ISCTR"), "apple'ın sahibi kim": ("ORT", AAPL), "thyao'nun ortakları kim": ("ORT", "EQ:THYAO"), "thyao'yu hangi fonlar tutuyor": ("TUTAN|ORT", "EQ:THYAO"), "apple bilançosu ne zaman": ("ERN", AAPL), "thyao bilançoyu ne zaman açıklıyor": ("ERN", "EQ:THYAO"),
    "apple rakipleri": ("RV", AAPL), "apple ne iş yapar": ("DES", AAPL), "apple parayı nereden kazanıyor": ("GELIR|FA", AAPL), "apple büyüyor mu": ("FA", AAPL), "garanti batar mı": ("*saglam", "EQ:GARAN"), "apple borçlu mu": ("BORC|FA", AAPL), "tesla ne kadar riskli": ("HVT", TSLA),
    "apple yöneticileri satıyor mu": ("ICR", AAPL), "thyao açığa satılıyor mu": ("ACS", "EQ:THYAO"), "apple temettü veriyor mu": ("DVD", AAPL), "apple almak mantıklı mı": ("DES", AAPL), "garanti almalı mıyım": ("ANR", "EQ:GARAN"),
    # yatırımın gerçek getirisi
    "s&p 500 enflasyondan sonra": ("REEL", "W:SPX"), "altın enflasyonu yendi mi": ("REEL", "CMD:GRAMALTIN"), "2015'te apple alsaydım": ("REEL", AAPL), "apple alsaydım ne olurdu": ("REEL", AAPL),
    # portföy
    "portföyüm ne kadar riskli": ("PORT", "", "Risk"), "portföyümün riski": ("PORT", "", "Risk"), "ne kadar kazandım": ("PORT", "", "Getiri"), "endeksi geçtim mi": ("PORT", "", "Getiri"), "krizde ne kaybederim": ("STRS",), "portföyümü içe aktar": ("ISL",), "portföyümü nasıl dengelerim": ("OPT",),
    # piyasa
    "borsa çökerse ne olur": ("NEOLUR|STRS", "", "s=borsa|"), "dolar 60 olursa ne olur": ("NEOLUR", "", "s=kur", SENARYO), "petrol 120 dolar olursa": ("NEOLUR", "", "s=petrol", SENARYO), "2008 tekrar olursa ne kaybederim": ("STRS",), "borsa pahalı mı": ("WECO", "", "borsa"), "resesyon olacak mı": ("GC",),
    "fed ne zaman faiz indirecek": ("WIRP|ECO",), "düşüşte almak işe yarıyor mu": ("BTST", "IDX:XU100", "rsi2"), "ucuz hisse almak kazandırıyor mu": ("EQBT|FKT",), "büyüyen şirketler": ("EQS", "", "g_rev>20 & g_net>20"), "enflasyon": ("MAC", "", "enflasyon"), "dolar": ("DES", "FX:USDTRY"),
    # Türkçe arayüzde İngilizce
    "is apple cheap": ("*ucuz", AAPL), "backtest a strategy": ("BTST",), "why did nvidia fall": ("NEDEN|N", NVDA), "cheap german stocks": ("EQS", "", "ALMANYA"), "portfolio risk": ("PORT", "", "Risk"), "what happened today": ("GUN",)}
EN = {   # ABD'de, İngilizce
    "what happened today": ("GUN",), "backtest a strategy": ("BTST",), "is apple cheap": ("*ucuz", AAPL), "cheap german stocks": ("EQS", "", "ALMANYA"), "portfolio risk": ("PORT", "", "Risk"), "why did nvidia fall": ("NEDEN|N", NVDA), "what if rates rise": ("NEOLUR", "", "", SENARYO),
    "who owns apple": ("ORT", AAPL), "apple earnings date": ("ERN", AAPL), "compare apple and microsoft": ("COMP", "", "AAPL MSFT"), "S&P 500 after inflation": ("REEL", "W:SPX"),
    "how do I backtest a strategy?": ("BTST",), "test a trading idea": ("BTST",), "is nvidia overvalued?": ("*ucuz", NVDA), "how expensive is tesla": ("*ucuz", TSLA), "why is tesla down today": ("NEDEN|N", TSLA), "what happened to nvidia yesterday": ("NEDEN|N", NVDA), "what's going on with apple": ("NEDEN|N", AAPL),
    "which funds own apple": ("TUTAN|ORT", AAPL), "when does apple report earnings": ("ERN", AAPL), "next earnings for microsoft": ("ERN", "US:MSFT"), "how does apple stock react to earnings": ("ERN", AAPL), "apple vs microsoft": ("COMP", "", "AAPL MSFT"), "apple competitors": ("RV", AAPL),
    "what does apple do": ("DES", AAPL), "how does apple make money": ("GELIR|FA", AAPL), "is apple growing": ("FA", AAPL), "is apple in debt": ("BORC|FA", AAPL), "will tesla go bankrupt": ("*saglam", TSLA), "how risky is tesla": ("HVT", TSLA), "are insiders selling apple": ("ICR", AAPL),
    "short interest gamestop": ("ACS", "US:GME"), "does apple pay a dividend": ("DVD", AAPL), "should i buy apple": ("DES", AAPL), "is it a good time to buy gold": ("DES", "CMD:XAUUSD"), "did gold beat inflation": ("REEL", "CMD:XAUUSD"), "real return of the s&p 500": ("REEL", "W:SPX"),
    "what if I had bought apple in 2015": ("REEL", AAPL), "how risky is my portfolio": ("PORT", "", "Risk"), "how is my portfolio doing": ("PORT",), "did i beat the market": ("PORT", "", "Getiri"), "how much could i lose in a crash": ("STRS",), "import my trades": ("ISL",), "rebalance my portfolio": ("OPT",),
    "what if the fed cuts rates": ("NEOLUR", "", "", SENARYO), "what if the dollar falls": ("NEOLUR", "", "s=kur", SENARYO), "what if oil hits 120": ("NEOLUR", "", "s=petrol", SENARYO), "what if the market crashes": ("NEOLUR|STRS", "", "s=borsa|"), "what if 2008 happens again": ("STRS",), "is the market overvalued": ("WECO", "", "borsa"),
    "is a recession coming": ("GC",), "when will the fed cut rates": ("WIRP|ECO",), "does buying the dip work": ("BTST", "W:SPX", "rsi2"), "does value investing work": ("EQBT|FKT",), "growth stocks": ("EQS", "", "g_rev>20 & g_net>20"), "why is the market down": ("GUN",), "stocks near 52 week lows": ("MOST",),
    "bank of america": ("DES", "US:BAC"), "is bank of america cheap": ("*ucuz", "US:BAC"), "what is a good p/e": ("HELP", "", "F/K"),
    # kullanıcının ülkesi: enflasyon ve kur Türkiye'nin değil
    "inflation": ("WECO", "", "ABD"), "interest rates": ("WECO", "", "ABD"), "dollar": ("DES", "FX:DXY"), "euro": ("DES", "FX:EURUSD"), "banks": ("SEKT", "", "ABD Banka"), "sectors": ("MKT", "", "m=US")}
DE = {"inflation": ("WECO", "", "Almanya"), "dollar": ("DES", "FX:EURUSD"), "does buying the dip work": ("BTST", "W:DAX", "rsi2"), "what happened today": ("GUN",), "apple ucuz mu": ("*ucuz", AAPL), "SAP": ("DES", "INT:SAP.DE"), "sap gp": ("GP", "INT:SAP.DE"), "SAP US": ("DES", "US:SAP"), "10 year yield": ("DES", "RT:DE10Y"), "usd": ("DES", "FX:EURUSD"), "gold in euros": ("GP", "XAUUSD/EURUSD")}
# Küçük harfli gündelik sözcük cümlede sembol değildir; tek başına ya da büyük harfle semboldür
# aynı söz ABD'de BIST'teki adaşını ya da bir Türk fonunu açmaz
HARF = {"ford": ("DES", "US:F"), "coca cola": ("DES", "US:KO"), "BND": ("DES", "US:BND"), "eur": ("DES", "FX:EURUSD"), "dow": ("DES", "W:DJI"), "earnings": ("ERN",), "index": ("WEI",), "calendar": ("ECO",), "a": ("DES", "US:A"), "on": ("DES", "US:ON"), "ET": ("DES", "US:ET"), "et gp": ("GP", "US:ET"), "ET BTST": ("BTST", "US:ET"), "is ALL cheap": ("*ucuz", "US:ALL"), "is IT cheap": ("*ucuz", "US:IT"), "compare ON and IT": ("COMP", "", "ON IT")}
BELIRSIZ = ["what do you think", "so now what", "is it on", "can it be", "tell me something good"]          # hiçbir şirkete benzemeyen cümle bir hisse açmaz


class Sorular(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.mkdtemp(prefix="bt-test-")
        cls.addClassCleanup(shutil.rmtree, d, True)
        v = [("tr", "TR", [*TR]), ("en", "US", [*EN]), ("en", "DE", [*DE]), ("en", "US", [*HARF, *BELIRSIZ])]
        env = {k: x for k, x in os.environ.items() if k != "BT_LANG"}
        r = subprocess.run([sys.executable, "-W", "ignore", "-c", KOD], cwd=str(paths.ROOT), env=dict(env, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8"), input=json.dumps(v), capture_output=True, encoding="utf-8", timeout=180)
        if r.returncode:
            raise RuntimeError(r.stderr[-3000:])
        x = json.loads(r.stdout.splitlines()[-1])
        cls.reg, cls.coz = x["reg"], x["coz"]

    def bak(self, t, x, q):
        fn, s, a, yoksa = (*x, "", "", "")[:4] if len(x) < 4 else x
        alti = (paths.ROOT / "bt" / "model" / "hukum.py").exists()
        fs = {"*ucuz": "DES" if alti else "RV", "*saglam": "DES" if alti else "SKOR"}.get(fn, fn).split("|")
        var = [k for k in fs if k in self.reg]
        tur = s.split(":")[0]
        k = next((k for k in var if not s or tur in self.reg[k]), "")
        if not var:
            self.assertEqual(yoksa, SENARYO, t)
            self.assertIn("tek bir ekranın konusu değil" if "language" not in q else "", q.get("msg", str(q)) if not q.get("msg", "").isascii() else "tek bir ekranın konusu değil")
            self.assertGreater(len(q["items"]), 2)
            return
        if not k:                                  # ekran var ama bu tür sembolü daha kabul etmiyor
            self.assertIn(var[0], q.get("msg", str(q)))
            return
        ek = a.split("|")[fs.index(k)] if "|" in a else a
        self.assertEqual(tuple(q.get(z) for z in ("fn", "s", "a")), (k, s, ek), (t, q))

    def test_sorular(self):
        self.assertGreater(len(TR) + len(EN), 110)
        for xs, rs in zip((TR, EN, DE, HARF), self.coz):
            for (t, x), q in zip(xs.items(), rs):
                with self.subTest(t):
                    self.bak(t, x, q)

    def test_belirsiz_yazi_hisse_acmaz(self):
        for t, q in zip(BELIRSIZ, self.coz[3][len(HARF):]):
            with self.subTest(t):
                self.assertNotIn("fn", q)
                self.assertNotIn("DES", [x["cmd"].split()[-1] for x in q["items"] if x["cmd"].startswith("US:")])


if __name__ == "__main__":
    unittest.main()

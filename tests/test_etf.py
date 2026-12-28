"""Dünya borsa fonları: addan sınıflama, seçilmiş liste, dizin, kotasyon ve geçmiş, temettü dahil getiri, ETFS ekranı. Kaynaklar sahte, beklenen sayılar elle hesaplanmış.

Fonların hisse listelerine, borsa toplamlarına ve genişliğe karışmadığı da burada denetlenir (HisseListeleri).
"""
import bz2
import csv
import io
import json
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from bt import fn
from bt.core import cache, errors, paths, req, settings
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.jobs import etf as gorev
from bt.model import bars, borsa, dunya, etf, inst, market, yurtdisi
from bt.sources import findb_etf
from tests.sahte import Dunya, an, gunler, hisse, kot, oku, seri, temiz

fn.load_all()
from bt.fn import _komut, etf as F        # noqa: E402  (ekranlar veritabanı açıldıktan sonra yüklenir)

LISTE = """# deneme listesi
SPY;SPDR S&P 500 ETF Trust;faktor;Büyük şirket;S&P 500;S&P 500;USD;US;SPDR (State Street);D;;ABD'nin en büyük şirketleri
IVV;iShares Core S&P 500 ETF;faktor;Büyük şirket;;S&P 500;USD;US;iShares (BlackRock);D;;Aynı endeks, başka ihraççı
GLD;SPDR Gold Shares;emtia;Altın;Altın;LBMA altın fiyatı;USD;US;SPDR (State Street);;;Kasada altın tutar
SHY;iShares 1-3 Year Treasury Bond ETF;tahvil;Devlet;1–3 yıl;ICE 1-3 Year;USD;US;iShares (BlackRock);D;;Kısa vadeli hazine tahvilleri
IEF;iShares 7-10 Year Treasury Bond ETF;tahvil;Devlet;7–10 yıl;ICE 7-10 Year;USD;US;iShares (BlackRock);D;;Orta vadeli hazine tahvilleri
TLT;iShares 20+ Year Treasury Bond ETF;tahvil;Devlet;20+ yıl;ICE 20+ Year;USD;US;iShares (BlackRock);D;;Uzun vadeli hazine tahvilleri
TUR;iShares MSCI Turkey ETF;ulke;Türkiye;Türkiye;MSCI Turkey;USD;US;iShares (BlackRock);D;;Borsa İstanbul'un şirketleri
EWG;iShares MSCI Germany ETF;ulke;Almanya;Almanya;MSCI Germany;USD;US;iShares (BlackRock);D;;Almanya'nın büyük şirketleri
TQQQ;ProShares UltraPro QQQ;kaldirac;Endeks;;Nasdaq-100;USD;US;ProShares;D;;Nasdaq 100'ün günlük getirisinin üç katı
CSPX.L;iShares Core S&P 500 UCITS ETF USD (Acc);faktor;Büyük şirket;S&P 500;S&P 500;USD;GB;iShares (BlackRock);B;IE00B5BMR087;Temettüyü fonda biriktirir
ISF.L;iShares Core FTSE 100 UCITS ETF GBP (Dist);ulke;İngiltere;İngiltere;FTSE 100;GBP;GB;iShares (BlackRock);D;IE0005042456;Londra'nın en büyük 100 şirketi
VWCE.DE;Vanguard FTSE All-World UCITS ETF USD (Acc);ulke;Dünya;Dünya;FTSE All-World;EUR;DE;Vanguard;B;IE00BK5BQT80;Bütün dünya tek fonda
"""
ABD = ("SPY", "IVV", "GLD", "SHY", "IEF", "TLT", "TUR", "EWG", "TQQQ")


class Fonlar(Dunya):
    """Seçilmiş liste on iki fonluk; ABD'dekiler sembol dizininden gelmiş gibi depoda durur."""

    def setUp(self):
        super().setUp()
        mdb.ex("DELETE FROM kv WHERE k LIKE 'etf:%'")
        mdb.ex("DELETE FROM health")
        for s in ("FX:USDTRY", "FX:EURUSD", "FX:GBPUSD"):
            mdb.ex("DELETE FROM bars WHERE inst=?", inst.iid(s))
        self.kok = Path(tempfile.mkdtemp(prefix="bt-test-"))
        self.addCleanup(lambda: [p.unlink() for p in self.kok.iterdir()] and self.kok.rmdir())
        self.liste(LISTE)
        p = mock.patch.object(etf, "paths", types.SimpleNamespace(CONFIG=self.kok))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.unut)
        self.unut()
        for x in LISTE.splitlines()[1:]:
            k = x.split(";")
            if k[7] == "US":
                self.abd(k[0], k[1])

    @staticmethod
    def unut():
        etf._done, etf._all, etf._picks = (), {}, (0.0, {})
        inst.ALIAS = {k: s for k, s in inst.ALIAS.items() if k not in etf._kok}
        etf._kok = {}
        etf._snap.clear()
        dunya._mem.clear()                                    # dakikalık bellek; testte saat durduğu için kendiliğinden eskimez

    def liste(self, s):
        (self.kok / "etf.csv").write_text(s, encoding="utf-8")
        etf._picks = (0.0, {})

    def abd(self, kod, ad, grp="ABD fonu", **meta):
        inst.upsert([{"kind": "US", "code": kod, "name": ad, "ccy": "USD", "grp": grp, "meta": meta}])
        return inst.need("US:" + kod)

    def ekran(self, **p):
        """Ekranı arkada iş başlatmadan çalıştırır."""
        with mock.patch.object(req, "run", lambda *a, **k: True):
            out = fn.run("ETFS", {k: str(v) for k, v in p.items()})
        self.assertNotIn("error", out, out.get("error"))
        return out


def bloklar(xs):
    """İç içe satır ve yığınlardaki bütün bloklar"""
    for b in xs:
        if b:
            yield b
            yield from bloklar(b.get("blocks") or b.get("items") or [] if b["t"] in ("row", "stack") else [])


def blok(out, t, ad=""):
    return next((b for b in bloklar(out["blocks"]) if b["t"] == t and ad in str(b.get("title") or "")), None)


def metin(out):
    return json.dumps(out, ensure_ascii=False)


def ic(h):
    """Tablo hücresinin değeri"""
    return h.get("v") if isinstance(h, dict) else h


def basamak(gunler_, *adim):
    """{gün: kapanış}: her günün değeri, o güne kadarki son basamağınki"""
    out, v = {}, adim[0][1]
    for g in gunler_:
        v = next((y for d, y in reversed(adim) if d <= g), v)
        out[g] = float(v)
    return out


G = gunler(20261224, 285)                          # 2025 kasımının sonundan bugüne hafta içi günler
# Dönem başları (24 Aralık 2026 için): 1 yıl 24.12.2025, yılbaşı 31.12.2025, 3 ay 24.09.2026, 1 ay 24.11.2026, 1 hafta 17.12.2026
SERI = basamak(G, (0, 80), (20251225, 100), (20260924, 125), (20261124, 160), (20261217, 190), (20261218, 195), (20261223, 199), (20261224, 200))
FIYAT = {"d1": 100 * (200 / 199 - 1), "w1": 100 * (200 / 190 - 1), "m1": 25.0, "m3": 60.0, "ytd": 100.0, "y1": 150.0}
# 16 Mart'ta (önceki kapanış 100) 5 dolar ve 18 Aralık'ta (önceki kapanış 190) 1,9 dolar: katsayılar 0,95 ve 0,99
DAGITIM = ((20260316, "T", 5.0), (20261218, "T", 1.9))
TOPLAM = {"d1": FIYAT["d1"], "w1": 100 * (200 / (190 * .99) - 1), "m1": 100 * (200 / (160 * .99) - 1), "m3": 100 * (200 / (125 * .99) - 1), "ytd": 100 * (200 / (100 * .99 * .95) - 1), "y1": 100 * (200 / (80 * .99 * .95) - 1)}


class Siniflama(unittest.TestCase):
    def test_sinif(self):
        for ad, s, a, *b in (
                ("iShares MSCI Germany ETF", "ulke", "Almanya"), ("iShares MSCI Turkey ETF", "ulke", "Türkiye"), ("iShares MSCI Emerging Markets ex China ETF", "ulke", "Çin dışı gelişen ülkeler"),
                ("iShares MSCI All Country Asia ex Japan ETF", "ulke", "Japonya hariç Asya"), ("iShares MSCI EAFE ETF", "ulke", "ABD dışı dünya"), ("Vanguard Total World Stock ETF", "ulke", "Dünya"),
                ("WisdomTree Japan Hedged Equity Fund", "ulke", "Japonya"), ("Xtrackers Harvest CSI 300 China A-Shares ETF", "ulke", "Çin"), ("Franklin FTSE South Korea ETF", "ulke", "Güney Kore"),
                ("Financial Select Sector SPDR Fund", "sektor", "Finans"), ("Utilities Select Sector SPDR Fund", "sektor", "Kamu hizmetleri"), ("Vanguard Real Estate ETF", "sektor", "Gayrimenkul"),
                ("KraneShares MSCI All China Health Care Index ETF", "sektor", "Sağlık", "Çin"), ("iShares Global Energy ETF", "sektor", "Enerji", "Dünya"),
                ("VanEck Semiconductor ETF", "tema", "Yarı iletken"), ("VanEck Gold Miners ETF", "tema", "Altın madencileri"), ("Global X Robotics & Artificial Intelligence ETF", "tema", "Robotik"),
                ("iShares U.S. Aerospace & Defense ETF", "tema", "Savunma ve havacılık"), ("Global X Uranium ETF", "tema", "Nükleer ve uranyum"), ("SPDR S&P Biotech ETF", "tema", "Biyoteknoloji"),
                ("iShares U.S. Home Construction ETF", "tema", "Konut yapımı"), ("Amplify Transformational Data Sharing Blockchain ETF", "tema", "Kripto şirketleri"), ("ARK Innovation ETF", "tema", "Yenilikçi şirketler"),
                ("SPDR S&P 500 ETF Trust", "faktor", "Büyük şirket"), ("iShares Russell 2000 ETF", "faktor", "Küçük şirket"), ("iShares MSCI USA Momentum Factor ETF", "faktor", "Momentum"), ("Schwab U.S. Dividend Equity ETF", "faktor", "Temettü"),
                ("Invesco S&P 500 Equal Weight ETF", "faktor", "Eşit ağırlık"), ("Vanguard Total Stock Market ETF", "faktor", "Toplam piyasa"), ("Invesco QQQ Trust", "faktor", "Büyüme"), ("iShares MSCI USA ESG Select ETF", "faktor", "Değer temelli (ESG, inanç)"),
                ("SPDR Gold Shares", "emtia", "Altın"), ("iShares Silver Trust", "emtia", "Gümüş"), ("United States Oil Fund LP", "emtia", "Petrol"), ("Teucrium Wheat Fund", "emtia", "Tarım ürünleri"), ("Invesco DB Commodity Index Tracking Fund", "emtia", "Geniş emtia sepeti"),
                ("Invesco DB US Dollar Index Bullish Fund", "doviz", "Dolar"), ("Invesco CurrencyShares Japanese Yen Trust", "doviz", "Yen"),
                ("iShares Bitcoin Trust ETF", "kripto", "Bitcoin"), ("Grayscale Ethereum Trust ETF", "kripto", "Ether"), ("Bitwise Solana Staking ETF", "kripto", "Solana"),
                ("JPMorgan Equity Premium Income ETF", "opsiyon", "Prim geliri"), ("Global X NASDAQ 100 Covered Call ETF", "opsiyon", "Prim geliri"), ("Nicholas Nuclear Income ETF", "opsiyon", "Prim geliri"), ("Capital Group Core Plus Income ETF", "tahvil", "Karma tahvil"), ("Infrastructure Capital Small Cap Income ETF", "faktor", "Temettü"),
                ("PKB Invesco Building & Construction ETF", "tema", "Konut yapımı"), ("iShares MSCI Kokusai ETF", "ulke", "Dünya"), ("Canary Staked TRX ETF", "kripto", "Öteki kripto"), ("Innovator U.S. Equity Power Buffer ETF - January", "opsiyon", "Tamponlu ve korumalı"),
                ("iShares Core Growth Allocation ETF", "karma", "Varlık dağılımı"), ("iMGP DBi Managed Futures Strategy ETF", "karma", "Yönetilen vadeli işlemler")):
            x = etf.classify(ad)
            self.assertEqual((x["s"], x["a"], x.get("k"), *([x.get("b")] if b else [])), (s, a, None, *b), ad)

    def test_tahvil(self):
        for ad, a, v in (("iShares 0-3 Month Treasury Bond ETF", "Devlet", 0), ("iShares 1-3 Year Treasury Bond ETF", "Devlet", 1), ("iShares 7-10 Year Treasury Bond ETF", "Devlet", 3), ("iShares 20+ Year Treasury Bond ETF", "Devlet", 5),
                         ("iShares iBoxx $ High Yield Corporate Bond ETF", "Yüksek getirili şirket", None), ("iShares iBoxx $ Investment Grade Corporate Bond ETF", "Şirket", None), ("Vanguard Short-Term Corporate Bond ETF", "Şirket", 1),
                         ("iShares TIPS Bond ETF", "Enflasyona endeksli", None), ("iShares J.P. Morgan USD Emerging Markets Bond ETF", "Gelişen ülke", None), ("Vanguard Tax-Exempt Bond ETF", "Belediye", None), ("iShares MBS ETF", "İpotek ve varlık teminatlı", None),
                         ("iShares Preferred and Income Securities ETF", "İmtiyazlı hisse", None), ("Vanguard Total Bond Market ETF", "Karma tahvil", None), ("Vanguard Total International Bond ETF", "ABD dışı", None), ("Invesco Senior Loan ETF", "Kredi ve değişken faiz", None)):
            x = etf.classify(ad, "Fixed Income" if "Preferred" in ad else "")
            self.assertEqual((x["s"], x["a"], x.get("v")), ("tahvil", a, v), ad)

    def test_kaldirac(self):
        """Katı adında yazmayan ProShares fonları, ters fonlar; “Short” geçen ama ters olmayanlar."""
        for ad, k in (("ProShares UltraPro QQQ", 3), ("ProShares UltraPro Short QQQ", -3), ("ProShares Ultra S&P500", 2), ("ProShares UltraShort 20+ Year Treasury", -2), ("ProShares Short S&P500", -1), ("Direxion Daily Semiconductor Bear 3X ETF", -3),
                      ("Direxion Daily Small Cap Bull 3X ETF", 3), ("GraniteShares 2x Long NVDA Daily ETF", 2), ("AXS 1.25X NVDA Bear Daily ETF", -1.25), ("ProShares Ultra VIX Short-Term Futures ETF", 1.5), ("ProShares Short VIX Short-Term Futures ETF", -.5),
                      ("Roundhill NVDA WeeklyPay ETF", 1.2), ("T-REX 2X Inverse Tesla Daily Target ETF", -2), ("Tradr 2X Short Innovation Daily ETF", -2), ("MicroSectors FANG+ Index -3X Inverse Leveraged ETN", -3), ("Direxion Daily S&P 500 Bear 1X ETF", -1),
                      ("SPDR S&P 500 ETF Trust", None), ("JPMorgan Ultra-Short Income ETF", None), ("Vanguard Short-Term Bond ETF", None), ("First Trust Long/Short Equity ETF", None), ("iShares Short Treasury Bond ETF", None), ("ProShares S&P 500 Dividend Aristocrats ETF", None),
                      ("ProShares VIX Mid-Term Futures ETF", None), ("iShares Ultra Short Duration Bond Active ETF", None), ("WisdomTree Efficient Gold Plus Equity Strategy Fund", None)):
            self.assertEqual(etf.leverage(ad), k, ad)
            if k:
                self.assertEqual((etf.classify(ad)["s"], etf.classify(ad)["k"]), ("kaldirac", k), ad)
        self.assertEqual([etf.classify(a)["a"] for a in ("ProShares UltraPro QQQ", "GraniteShares 2x Long NVDA Daily ETF", "Direxion Daily Semiconductor Bear 3X ETF", "ProShares UltraShort 20+ Year Treasury", "ProShares Ultra Gold", "ProShares Ultra VIX Short-Term Futures ETF")],
                         ["Endeks", "Tek hisse", "Sektör ve tema", "Tahvil", "Emtia", "Oynaklık"])
        x = etf.classify("YieldMax Short TSLA Option Income Strategy ETF", "Derivatives")                       # ters, ama asıl işi prim toplamak: kat işaretli, sınıfı opsiyon
        self.assertEqual(x["s"], "opsiyon")

    def test_vade(self):
        for ad, v in (("0-3 Month", 0), ("3-12 Month", 0), ("1-3 Year", 1), ("0-5 Year", 1), ("3-7 Year", 2), ("5-10 Year", 3), ("7-10 Year", 3), ("10-20 Year", 4), ("10+ Year", 5), ("20+ Year", 5), ("Two-Year Note", 1), ("10 Year Note", 3), ("30 Year Bond", 5),
                      ("Intermediate-Term", 2), ("Extended Duration", 5), ("Ultra Short", 0), ("Core Aggregate", None)):
            self.assertEqual(etf.maturity(ad), v, ad)
        for yil, v in ((2026, None), (2028, 0), (2029, 1), (2031, 2), (2034, 2), (2036, 3), (2045, 4), (2055, 5)):          # 2028'in başında bakılınca kalan süre
            self.assertEqual(etf.maturity(f"iShares iBonds Dec {yil} Term Treasury ETF", 2028.1), v, yil)

    def test_kaynagin_kategorisi_son_care(self):
        self.assertEqual(etf.classify("The Example Fund")["a"], "Aktif ve genel hisse")
        self.assertEqual(etf.classify("The Example Fund", "Equities", "Small Cap")["a"], "Küçük şirket")
        self.assertEqual(etf.classify("The Example Fund", "Energy")["s"], "sektor")
        self.assertEqual(etf.classify("The Example Fund", "Fixed Income")["s"], "tahvil")
        x = etf.classify("iPath Series B S&P 500 VIX Short-Term Futures ETN", "Equities", "Large Cap")                       # kaynak hisse der, oynaklıktır
        self.assertEqual((x["s"], x["a"]), ("karma", "Oynaklık (VIX)"))

    def test_ad_ve_ihracci(self):
        self.assertEqual([etf.issuer(*x) for x in (("BlackRock Asset Management",), ("Global X Funds",), ("First Trust Advisors",), ("", "SPDR Portfolio S&P 500 ETF"), ("", "Bilinmeyen Fon"))], ["iShares (BlackRock)", "Global X", "First Trust", "SPDR (State Street)", ""])
        self.assertEqual(etf.better("Global X", "Global X Uranium ETF", "Global X"), "Global X Uranium ETF")
        self.assertEqual(etf.better("Roundhill Memory ETF", "Roundhill Something Else ETF"), "Roundhill Memory ETF")
        self.assertTrue(etf.same("VanEck Gold Miners ETF", "Gold Miners ETF"))
        self.assertFalse(etf.same("Amplify Silver Income ETF", "Global Tactical Rotation Fund"))                              # kapanan fonun kodu başkasına verilmiş


class Liste(unittest.TestCase):
    """config/etf.csv: elle hazırlanan dosyanın bütünlüğü"""

    @classmethod
    def setUpClass(cls):
        etf._picks = (0.0, {})
        cls.P = etf.picks()
        cls.satir = [x for x in (paths.CONFIG / "etf.csv").read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]

    def test_her_satir_okunur(self):
        self.assertEqual(len(self.P), len(self.satir))
        us = [k for k in self.P.values() if k.m == "US"]
        self.assertGreaterEqual((len(us), len(self.P) - len(us)), (150, 80))
        for k in self.P.values():
            with self.subTest(k.code):
                self.assertTrue(k.name and k.issuer and k.text and k.a)
                self.assertRegex(k.ccy, r"^(USD|EUR|GBP|CHF)$")
                self.assertIn(k.dist, ("", "D", "B"))
                self.assertNotRegex(k.text, r"\.$|\bal(?:ın)?\b|\bsat(?:ın)?\b")                                      # tek satır, tavsiye yok
                self.assertEqual(k.m == "US", "." not in k.code)
                if k.isin:
                    self.assertTrue(self.isin(k.isin), k.isin)

    @staticmethod
    def isin(s):
        """ISIN'in denetim basamağı (Luhn)"""
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", s):
            return False
        n = "".join(str(int(ch, 36)) for ch in s)
        return sum(sum(divmod(int(x) * (2 if i % 2 else 1), 10)) for i, x in enumerate(reversed(n))) % 10 == 0

    def test_istenenler_var(self):
        for s in ("XLB XLC XLE XLF XLI XLK XLP XLRE XLU XLV XLY  SPY QQQ IWM DIA TUR EWG EWJ EEM EFA VT  SHY IEI IEF TLH TLT SGOV LQD HYG TIP AGG EMB  GLD SLV USO UNG DBC UUP IBIT  SMH BOTZ ICLN ITA").split():
            self.assertIn("US:" + s, self.P)
        for s in "VWCE.DE CSPX.L".split():
            self.assertIn("INT:" + s, self.P)

    def test_haritada_tek_kutu(self):
        """Aynı pazarda aynı sınıfta iki kutu aynı etiketi taşımaz."""
        say = {}
        for k in self.P.values():
            if k.short:
                say.setdefault((k.m == "US", k.s, k.short), []).append(k.code)
        self.assertEqual({k: v for k, v in say.items() if len(v) > 1}, {})

    def test_kaldiraclilar_isaretli(self):
        for k in self.P.values():
            self.assertEqual(k.s == "kaldirac", bool(etf.leverage(k.name)), k.code)
            if k.s == "kaldirac":
                self.assertEqual(k.short, "", k.code)                 # ısı haritasına girmez

    def test_elle_verilen_sinif_adla_celismez(self):
        """Dosyadaki sınıf ile addan çıkan ayrı yolla bulunur; ayrıldıkları yerler bilinen birkaç fondur (dosyadaki geçerlidir)."""
        fark = {k.code for k in self.P.values() if etf.classify(k.name)["s"] != k.s}
        self.assertLessEqual(len(fark), 0.05 * len(self.P), sorted(fark))

    def test_capa_fonlar_listede(self):
        for m, xs in F.CAPA.items():
            for _, s in xs:
                self.assertTrue(self.P[s].short and (self.P[s].m == "US") == (m == "US"), s)
        for s in [x for v in F.DISARIDA.values() for x in v]:
            self.assertIn(s, self.P)


class Kayit(Fonlar):
    def test_bozuk_satir_otekileri_durdurmaz(self):
        self.liste("SPY;ad;faktor;x;;;USD;US;y;D;;z\nEKSIK;ad;faktor\nAAA;ad;yoksinif;x;;;USD;US;y;D;;z\nBBB.DE;ad;ulke;x;;;EUR;GB;y;D;;z\n\nVWCE.DE;ad;ulke;x;;;EUR;DE;y;B;;noktalı virgül; içeren açıklama\n")
        self.assertEqual({k: v.text for k, v in etf.picks().items()}, {"US:SPY": "z", "INT:VWCE.DE": "noktalı virgül; içeren açıklama"})
        (self.kok / "etf.csv").unlink()
        self.assertEqual(etf.picks(), {})
        self.assertEqual(etf.members(), [])
        (self.kok / "etf.csv").write_text("", encoding="utf-8")

    def test_kayit(self):
        """Avrupa fonları INT türünde ayrı grupta açılır; ABD'de olmayan kod için satır açılmaz."""
        self.liste(LISTE + "YOK;Depoda Olmayan ETF;tema;Uzay;Uzay;;USD;US;y;D;;z\n")
        self.assertEqual(etf.register(), 3)
        self.assertEqual(sorted(mdb.tuples("SELECT code,grp,ccy,active FROM inst WHERE kind='INT'")), [("CSPX.L", "Dünya fonu", "USD", 1), ("ISF.L", "Dünya fonu", "GBP", 1), ("VWCE.DE", "Dünya fonu", "EUR", 1)])
        self.assertIsNone(inst.get("US:YOK"))
        self.assertEqual({r["code"] for r in etf.members()}, set(ABD) | {"CSPX.L", "ISF.L", "VWCE.DE"})
        self.assertEqual(etf.register(), 0)
        r = inst.get("INT:VWCE.DE")
        self.assertEqual((borsa.of(r).id, etf.is_fund(r), "sz" in r["meta"], inst.tag(r)), ("DE", True, False, "Almanya · fon"))

    def test_listeden_cikan(self):
        etf.register()
        self.liste("\n".join(x for x in LISTE.splitlines() if not x.startswith(("TUR;", "ISF.L"))))
        self.assertNotIn("TUR", {r["code"] for r in etf.members()})
        self.assertNotIn("ISF.L", {r["code"] for r in etf.members()})
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM wser WHERE m='ETF'"), 10)

    def test_ayni_kodlu_sirket_ezilmez(self):
        hisse("DE", "VWCE.DE", "Başka Şirket AG")
        with self.assertLogs("bt", "WARNING"):
            etf.register()
        r = inst.get("INT:VWCE.DE")
        self.assertEqual((r["name"], r["grp"], etf.is_fund(r)), ("Başka Şirket AG", "DE", False))

    def test_sirket_dizini_yenilenince_kapanmaz(self):
        """Şirket dizininde olmayan INT satırları kapatılır; elle seçilmiş fonlar o sorgunun dışındadır."""
        etf.register()
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM kv WHERE k IN ('elle:INT:VWCE.DE','elle:INT:ISF.L','elle:INT:CSPX.L')"), 3)

    def test_eksiz_yazim(self):
        """VWCE ve CSPX eksiz de bulunur; o kod başka bir enstrümanın olunca yazılan odur."""
        self.assertIsNone(inst.find("VWCE"))
        etf.register()
        self.assertEqual([(inst.find(k) or {}).get("sym") for k in ("VWCE", "vwce", "CSPX", "VWCE.DE", "SPY")], ["INT:VWCE.DE", "INT:VWCE.DE", "INT:CSPX.L", "INT:VWCE.DE", "US:SPY"])
        self.abd("VWCE", "Yeni Çıkan ABD Fonu")
        etf.register()
        self.assertEqual((inst.find("VWCE")["sym"], inst.find("CSPX")["sym"], inst.find("DOLAR")["sym"]), ("US:VWCE", "INT:CSPX.L", "FX:USDTRY"))

    def test_sembol_listesi_sonradan_gelir(self):
        """Yeni kurulumda önce config/dunya.csv'dekiler vardır; Nasdaq listesi gelince ötekiler de üye olur."""
        mdb.ex("DELETE FROM inst WHERE kind='US' AND code IN ('IVV','TQQQ')")
        inst.clear()
        self.unut()
        self.assertNotIn("IVV", {r["code"] for r in etf.members()})
        self.abd("IVV", "iShares Core S&P 500 ETF")
        self.assertIn("IVV", {r["code"] for r in etf.members()})


class HisseListeleri(Fonlar):
    """Fonlar hisse evrenlerine karışmaz: listeler, borsa toplamı, genişlik, dünya toplamı, mali tablo sırası."""

    def setUp(self):
        super().setUp()
        etf.register()
        for k, v in {"USDTRY": 40.0, "EURUSD": 1.2, "GBPUSD": 1.3}.items():
            kot(inst.need("FX:" + k), v, v)
        p = mock.patch.object(market, "snap", lambda live=False: (20261224, {}))
        p.start()
        self.addCleanup(p.stop)
        for r in etf.members():                                      # fonların hepsine dev piyasa değeri: karışsa toplam bozulur
            kot(r, 200.0, 100.0, mcap=9e15, vol=1e9, avg_vol=1e9, pe=1.0)
            seri(r, SERI)
            mdb.ex("UPDATE wser SET m='ETF' WHERE inst=?", r["id"])
        for m, kod, px in (("US", "AAPL", 250.0), ("US", "MSFT", 500.0), ("DE", "SAP.DE", 200.0), ("GB", "SHEL.L", 30.0)):
            r = hisse(m, kod, kod.split(".")[0] + " Şirketi", 5)
            kot(r, px, px / 1.01, mcap=1e12, vol=1e6, avg_vol=1e6)
            seri(r, SERI)
        for m in ("US", "DE", "GB"):
            yurtdisi.touch(m)
            yurtdisi.compute(m)

    def test_borsa_listeleri(self):
        for m, bekle in (("US", {"AAPL", "MSFT"}), ("DE", {"SAP.DE"}), ("GB", {"SHEL.L"})):
            self.assertEqual({r["code"] for r in yurtdisi.rows(m)}, bekle)
            self.assertEqual(set(yurtdisi.snap(m)[1]), bekle)
            self.assertEqual(set(yurtdisi.grid(m).C), {inst.iid(("US:" if m == "US" else "INT:") + k) for k in bekle})

    def test_toplamlar(self):
        self.assertAlmostEqual(yurtdisi.summary("US")["mcap"] / 2e12, 1)
        self.assertEqual(yurtdisi.summary("US")["n"], 2)
        self.assertAlmostEqual(yurtdisi.summary("DE")["mcap"] / 1e12, 1)

    def test_dunya(self):
        self.assertEqual(set(yurtdisi.world(0)[1]), {"US:AAPL", "US:MSFT", "INT:SAP.DE", "INT:SHEL.L"})

    def test_genislik(self):
        for m in ("US", "DE", "GB"):
            b = yurtdisi.breadth(m)
            self.assertEqual((b["n"], max(b["up"])), ((2, 2) if m == "US" else (1, 1)), m)

    def test_mali_tablo_sirasi(self):
        """Oran işi büyüklüğü (sz) olan hisselere bakar; fonların büyüklüğü yazılmaz."""
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM inst WHERE kind IN ('US','INT') AND json_extract(meta,'$.sz') IS NOT NULL AND (grp='Dünya fonu' OR grp='ABD fonu')"), 0)

    def test_ekranlar(self):
        """Hareketliler, tarayıcı ve borsa özeti: tablolarda yalnız hisseler. Fonlar %100 artıda, girselerdi ilk sırada görünürlerdi."""
        for m, bekle in (("US", {"US:AAPL", "US:MSFT"}), ("DE", {"INT:SAP.DE"}), ("W", {"US:AAPL", "US:MSFT", "INT:SAP.DE", "INT:SHEL.L"})):
            for kod, ek in (("MOST", {}), ("EQS", {"q": "px>0"}), ("MKT", {})):
                if kod == "MKT" and m == "W":
                    continue
                with mock.patch.object(req, "run", lambda *a, **k: True):
                    out = fn.run(kod, dict(ek, m=m))
                got = {r["sym"] for b in bloklar(out["blocks"]) if b["t"] == "table" for r in b["rows"] if r.get("sym")}
                self.assertEqual(got, bekle, (kod, m))

    def test_borsa_yenilemesi_fonlara_dokunmaz(self):
        """Borsanın toplu yenilemesi fonların kaydını ne sorar ne kapatır; büyüklük sınıfı yazan adım da fona dokunmaz (sınıfı olan satır hisse toplamlarına girer)."""
        self.saat.kur("2026-12-28 23:00")
        self.cn.koy("SAP-DE", 210.0, 200.0, ld=20261228)
        yurtdisi.refresh("DE")
        self.assertFalse([k for k in self.cn.kodlar() if "VWCE" in k])
        self.assertEqual(mdb.val("SELECT active FROM inst WHERE sym='INT:VWCE.DE'"), 1)
        yurtdisi.sizes("DE"), yurtdisi.sizes("US")
        self.assertFalse(mdb.val("SELECT GROUP_CONCAT(i.code) FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m='ETF' AND json_extract(i.meta,'$.sz') IS NOT NULL"))


class Olcum(Fonlar):
    """Dönem getirileri: yalnız fiyat, temettü dahil, başka parayla"""

    def yaz(self, kod="US:SPY", s=SERI, px=200.0, prev=199.0, ld=20261224, olay=(), **kw):
        etf.register()
        r = inst.need(kod)
        kot(r, px, prev, ld=ld, **kw)
        seri(r, s)
        mdb.ex("UPDATE wser SET m='ETF' WHERE inst=?", r["id"])
        mdb.many("INSERT INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", [(r["id"], *e) for e in olay])
        return r

    def bak(self, x, bekle, msg=""):
        for k, v in bekle.items():
            self.yakin(x.get(k), v, (msg, k))

    def test_fiyat_ve_temettu(self):
        self.yaz(olay=DAGITIM)
        d, X = etf.snap("USD")
        x = X["US:SPY"]
        self.assertEqual((d, x["px"], x["pd"], x["d"]), (20261224, 200, 20261224, 20261224))
        self.bak(x, FIYAT, "fiyat")
        self.bak(x["t"], TOPLAM, "toplam")
        self.assertAlmostEqual(x["dy"], (5 + 1.9) / 200 * 100)
        self.yakin(x["pos"], 100)
        self.yakin(x["dd"], 0)

    def test_dagitim_bilinmiyorsa(self):
        """Dağıttığı bilinen ama listesi inmemiş fonda temettü dahil getiri yoktur; fiyat getirisi onun yerine sessizce konmaz."""
        self.yaz()
        x = etf.snap("USD")[1]["US:SPY"]
        self.assertNotIn("t", x)
        self.assertIsNone(x.get("dy"))
        self.assertEqual(F._v(x, "ytd", ""), (x["ytd"], True))
        self.assertEqual(F._v(x, "ytd", "fiyat"), (x["ytd"], False))
        cache.write("etf:dagitim", {"US:SPY": 20261224}, "Yahoo")          # soruldu, dağıtımı çıkmadı: artık biliniyor
        x = etf.snap("USD")[1]["US:SPY"]
        self.assertEqual((x["t"]["ytd"], F._v(x, "ytd", "")[1]), (x["ytd"], False))

    def test_biriktiren_fon(self):
        self.yaz("INT:VWCE.DE", {k: v for k, v in SERI.items() if k < 20261224}, 199.0, 195.0, ld=20261223)
        x = etf.snap("")[1]["INT:VWCE.DE"]
        self.assertEqual(x["t"]["ytd"], x["ytd"])
        self.yakin(x["ytd"], 99)                                              # Frankfurt 24 Aralık'ta kapalı: son gün 23'ü

    def test_hak_dusum_gunu(self):
        """Dağıtım günü fiyat 200'den 190'a iner, 10 dolar dağıtılır: fiyat −%5, toplam sıfır."""
        self.yaz(s=basamak(G, (0, 200), (20261224, 190)), px=190.0, prev=200.0, olay=((20261224, "T", 10.0),))
        x = etf.snap("USD")[1]["US:SPY"]
        self.yakin(x["d1"], -5)
        self.assertAlmostEqual(x["t"]["d1"], 0, places=4)
        self.assertAlmostEqual(x["t"]["y1"], 0, places=4)

    def test_kisa_gecmis(self):
        """Üç aydır işlem gören fonun yılbaşından beri getirisi boştur, sıfır değil."""
        self.yaz(s={k: v for k, v in SERI.items() if k >= 20260924})
        x = etf.snap("USD")[1]["US:SPY"]
        self.yakin(x["m3"], 60)
        self.assertNotIn("ytd", x)
        self.assertNotIn("y1", x)

    def kur(self):
        """Dolar yılbaşında 40, eylülde 45, kasımda 48, 17 Aralık'tan beri 50 lira; avro kasımın 24'ünde 1 dolardan 1,25'e çıkmış."""
        bars.put("FX:USDTRY", [(g, None, None, None, c, None, None) for g, c in basamak(G, (0, 35), (20251231, 40), (20260924, 45), (20261124, 48), (20261217, 50)).items()], "cnbc")
        bars.put("FX:EURUSD", [(g, None, None, None, c, None, None) for g, c in basamak(G, (0, 1.0), (20261124, 1.25)).items()], "cnbc")

    def test_fon_basina_sorgu_yok(self):
        """Fonların kaydı, dağıtımları ve kur topluca okunur. Her sorgu arkada çalışan işin bitmesini bekleyebiliyor; fon başına üç sorgu ilk açılışı saniyelerce uzatıyordu."""
        self.kur()
        for kod in ("SPY", "TLT", "GLD", "SHY"):
            self.yaz("US:" + kod, olay=DAGITIM)
        inst.clear()
        sor: list = []
        mdb.conn.set_trace_callback(sor.append)
        try:
            X = etf.snap("TRY")[1]
        finally:
            mdb.conn.set_trace_callback(None)
        self.assertIsNotNone(X["US:TLT"]["t"]["ytd"])
        self.assertTrue(any("FROM wser" in s for s in sor))                                                      # sorgular gerçekten izlendi
        self.assertEqual([s for s in sor if "FROM inst WHERE sym='US:" in s or "FROM wca WHERE inst=" in s], [])
        self.assertLessEqual(sum("FX:TRYUSD" in s for s in sor), 2)

    def test_baska_parayla(self):
        """İki uç kendi gününün kuruyla çevrilir."""
        self.kur()
        self.yaz(olay=DAGITIM)
        self.yaz("INT:VWCE.DE")
        X = etf.snap("TRY")[1]
        kat = {"d1": 1, "w1": 1, "m1": 50 / 48, "m3": 50 / 45, "ytd": 50 / 40, "y1": 50 / 35}
        self.bak(X["US:SPY"], {k: ((1 + v / 100) * kat[k] - 1) * 100 for k, v in FIYAT.items()}, "TL")
        self.bak(X["US:SPY"]["t"], {k: ((1 + v / 100) * kat[k] - 1) * 100 for k, v in TOPLAM.items()}, "TL toplam")
        self.assertEqual((X["US:SPY"]["px"], X["US:SPY"]["ccy"]), (200, "USD"))                        # fiyat kendi parasıyla kalır
        self.bak(etf.snap("USD")[1]["INT:VWCE.DE"], {"ytd": 150, "m1": 25, "m3": 100}, "avrodan dolara")
        self.bak(etf.snap("")[1]["INT:VWCE.DE"], FIYAT, "kendi parası")

    def test_kur_yoksa(self):
        """Kuru bilinmeyen parada getiri boş kalır; fiyatı yine görünür."""
        with mock.patch.object(dunya, "usd", lambda *a, **k: None):
            self.yaz("INT:VWCE.DE")
            x = etf.snap("USD")[1]["INT:VWCE.DE"]
            self.assertEqual((x["px"], x.get("ytd"), x.get("t")), (200, None, None))
        self.assertIsNone(etf.snap("USD")[1]["INT:VWCE.DE"].get("ytd"))
        bars.put("FX:EURUSD", [(g, None, None, None, 1.2, None, None) for g in G if g < 20261224], "cnbc")
        dunya._mem.clear()
        self.saat.t += 61                                     # boş fotoğraf bir dakikadan uzun saklanmaz: kur inince getiri de gelir
        self.yakin(etf.snap("USD")[1]["INT:VWCE.DE"]["ytd"], 100)

    def test_kotasyon_seriden_eski(self):
        """Kaynağın kotasyonu serinin gerisinde kalmışsa günlük değişim, fiyat ve tarih seriden gelir."""
        self.yaz(px=150.0, prev=149.0, ld=20261210)
        x = etf.snap("USD")[1]["US:SPY"]
        self.assertEqual((x["px"], x["pd"]), (200, 20261224))
        self.bak(x, FIYAT)

    def test_kotasyon_yeni_gun(self):
        """Seri dünde kalmış, kotasyon bugünkü: getiriler son fiyatla."""
        self.yaz(s={k: v for k, v in SERI.items() if k < 20261224})
        self.bak(etf.snap("USD")[1]["US:SPY"], FIYAT)

    def test_52_hafta(self):
        self.yaz(s=basamak(G, (0, 100), (20260601, 300), (20260701, 200)), prev=200.0)
        x = etf.snap("USD")[1]["US:SPY"]
        self.yakin(x["pos"], 50)
        self.yakin(x["dd"], -100 / 3)

    def test_oynaklik_temettusuz_sicramaz(self):
        """Dağıtım günkü düşüş gerçek bir dalgalanma değildir: fiyat o gün %5 iner, temettü dahil seri düzdür."""
        s = basamak(G, (0, 200), (20261215, 190))
        self.yaz(s=s, px=190.0, prev=190.0, olay=((20261215, "T", 10.0),))
        self.assertAlmostEqual(etf.snap("USD")[1]["US:SPY"]["vol"], 0, places=3)

    def test_fiyatsiz_fon_yerini_korur(self):
        etf.register()
        d, X = etf.snap("USD")
        self.assertEqual((d, len(X), X["US:TLT"]["px"], X["US:TLT"].get("m1")), (0, 12, None, None))


class Indirme(Fonlar):
    def rs(self, *kod):
        etf.register()
        return [inst.need(k) for k in kod]

    def grafik(self, kod, px, prev, gun=(20261223, 20261224), saat="18:00"):
        """Yahoo'nun tek kod için verdiği beş günlük grafik"""
        t = [int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} {saat}")) for d in gun]
        self.yh.g[kod] = {"meta": {"px": px, "ts": t[-1], "off": 0, "vol": None, "y_high": None, "y_low": None, "prev": prev}, "bars": [{"t": a, "o": c, "h": c, "l": c, "c": c, "v": 5.0} for a, c in zip(t, (prev, px))]}

    def test_once_cnbc_sonra_yahoo(self):
        self.cn.koy("SPY", 200.0, 199.0, ccy="USD")
        self.cn.koy("GLD", 400.0, 398.0, ccy="USD")
        self.grafik("TLT", 91.0, 90.0)
        self.assertEqual(etf.refresh(self.rs("US:SPY", "US:GLD", "US:TLT")), 3)
        self.assertEqual([(q["px"], q["src"]) for q in map(oku, self.rs("US:SPY", "US:TLT"))], [(200, "CNBC"), (91, "Yahoo")])
        self.assertEqual(self.yh.kodlar(), ["TLT"])

    def test_baska_parayla_gelen_alinmaz(self):
        """Aynı kod başka bir enstrümana ait olabilir; parası kayıttakini tutmayan satır yazılmaz."""
        self.cn.koy("SPY", 200.0, 199.0, ccy="CAD")
        self.assertEqual(etf.refresh(self.rs("US:SPY")), 0)
        self.assertIsNone(oku(inst.need("US:SPY")))

    def test_kaynagin_gecici_eksigi(self):
        """CNBC çoğunu vermediyse sorun kodlarda değildir: hepsi Yahoo'ya yığılmaz ve “tanımıyor” diye işaretlenmez."""
        self.cn.koy("SPY", 200.0, 199.0, ccy="USD")
        self.assertEqual(etf.refresh(self.rs(*("US:" + k for k in ABD))), 1)
        self.assertEqual((self.yh.soru, mdb.val("SELECT COUNT(*) FROM wser WHERE cn=0")), ([], 0))

    def test_kaynak_kapaliysa_oteki(self):
        """Kullanıcının ayarlardan kapattığı kaynağın yerine öteki; ikisi de kapalıysa iş hata vermeden boş döner."""
        self.grafik("SPY", 200.0, 199.0)
        self.cn.hata = {"SPY": errors.Off("CNBC")}
        self.assertEqual((etf.refresh(self.rs("US:SPY")), oku(inst.need("US:SPY"))["src"]), (1, "Yahoo"))
        self.yh.hata = {"SPY": errors.Off("Yahoo")}
        self.assertEqual(etf.refresh(self.rs("US:SPY")), 0)

    def test_londra_peni(self):
        """Toplu sorguda Londra peniyle gelir; sterline çevrilir."""
        for k in ("ISF.L", "CSPX.L", "VWCE.DE"):
            self.yh.koy(k, {20261222: 800.0, 20261223: 805.0})
        self.grafik("SPY", 200.0, 199.0)
        self.cn.hata = {k: errors.Off("CNBC") for k in ("ISF-GB", "CSPX-GB", "VWCE-DE", "SPY")}
        for k in ("IVV", "SPY"):
            self.yh.koy(k, {20261223: 199.0, 20261224: 200.0}, saat="18:00")
        self.assertEqual(etf.refresh(self.rs("INT:ISF.L", "INT:CSPX.L", "INT:VWCE.DE", "US:SPY", "US:IVV")), 5)
        self.yakin(oku(inst.need("INT:ISF.L"))["px"], 8.05)

    def test_kaynaklarin_tanimadigi_fon(self):
        """Kapanmış ya da kodu değişmiş bir fon ötekilerin fiyatını engellemez, iş hata vermez; günde bir yeniden sorulur."""
        for x in (2, 6):                                                      # Yahoo'nun tek tek ve toplu sorulan iki yolu
            with self.subTest(x):
                temiz(), self.unut()
                for k in ABD:
                    self.abd(k, "Fon " + k)
                    self.cn.koy(k, 200.0, 199.0, ccy="USD")
                self.koy()
                for k in ABD[-1:] if x == 2 else ABD[-2:]:
                    self.cn.q.pop(k)
                    self.yh.s.pop(k)
                mdb.ex("DELETE FROM kv WHERE k LIKE 'etf:%'")
                self.assertRegex(etf.close(), f"ABD {9 - (1 if x == 2 else 2)}")
                n = len(self.cn.soru), len(self.yh.soru)
                self.assertEqual((etf.close(), (len(self.cn.soru), len(self.yh.soru))), ("", n))
                self.assertGreater(etf.history()[0], 8)                    # sonraki adımlar da yürür
                self.saat.t += 86500
                etf.close()
                self.assertGreater(len(self.cn.soru), n[0])
                self.saat.t += 86500                                          # cumartesi: yeni kapanış yok, yalnız tanınmayan sorulur
                n = len(self.cn.soru)
                self.assertEqual(etf.close(), "ABD 0")
                self.assertEqual(len(self.cn.soru), n + 1)
                self.assertEqual((etf.close(), len(self.cn.soru)), ("", n + 1))
                self.saat.kur(self.SAAT)

    def test_eksik_kalan_yeniden_sorulur(self):
        """Kaynak bir an boş dönerse fonlar ertesi kapanışa kadar eski fiyatla kalmaz: sonraki turda yalnız eksikler yeniden sorulur."""
        self.koy()
        q, self.cn.q = self.cn.q, {}
        self.assertIn("ABD 0", etf.close())
        self.cn.q = {k: v for k, v in q.items() if k in ("SPY", "GLD", "TLT")}
        self.assertEqual(etf.close(), "ABD 3")
        self.cn.q, n = q, len(self.cn.soru)
        self.assertEqual(etf.close(), "ABD 6")
        self.assertEqual({k for ks in self.cn.soru[n:] for k in ks}, set(ABD) - {"SPY", "GLD", "TLT"})
        self.assertEqual(etf.close(), "")

    def koy(self):
        """Kaynaklarda bütün fonların kotasyonu ve geçmişi"""
        for r in etf.members():
            cs, y = yurtdisi.symbols(borsa.of(r), r["code"])
            son = 20261223 if r["code"].endswith(".DE") else 20261224
            k = 100 if r["ccy"] == "GBP" else 1
            self.cn.koy(cs, SERI[son], SERI[gunler(son, 2)[0]], ccy=r["ccy"], ld=son)
            self.yh.koy(y, {g: v * k for g, v in SERI.items() if g <= 20261223})

    def test_kapanis_bir_kez(self):
        """Kapanıştan sonra her fon bir kez sorulur; ikinci çağrı kaynağa gitmez, ertesi kapanışta yeniden gider."""
        self.koy()
        self.assertRegex(etf.close(), "ABD 9")
        n = len(self.cn.soru)
        self.assertEqual((sorted(self.cn.kodlar()), self.yh.soru), (sorted(yurtdisi.symbols(borsa.of(r), r["code"])[0] for r in etf.members()), []))
        self.assertEqual((etf.close(), len(self.cn.soru)), ("", n))
        self.saat.kur("2026-12-28 23:00")
        self.assertRegex(etf.close(), "ABD 9")
        self.assertGreater(len(self.cn.soru), n)

    def test_gecmis(self):
        """Bir yıllık kapanışlar iner, kotasyondaki son gün eklenir; ikinci çağrıda inecek bir şey yoktur."""
        self.koy()
        etf.close()
        n, kalan = etf.history()
        self.assertEqual((n, kalan), (12, 0))
        for kod, son in (("US:SPY", 20261224), ("INT:ISF.L", 20261224), ("INT:VWCE.DE", 20261223)):
            d, c = yurtdisi.closes(kod)
            self.assertEqual((d[0] >= 20251119, d[-1]), (True, son), kod)
            self.yakin(c[-1], SERI[son], kod)
        k = len(self.yh.soru)
        self.assertEqual((etf.history(), len(self.yh.soru)), ((0, 0), k))
        x = etf.snap("USD")[1]["US:SPY"]
        for p, v in FIYAT.items():
            self.yakin(x[p], v, p)

    def test_avrupa_gecmisi_fiyatla_ayni_kaynaktan(self):
        """Yahoo Avrupa fonunda iki günü vermiyor, birini yanlış yazıyor: CNBC'nin tanıdığı fonda ona hiç sorulmaz. Önceden Yahoo'dan inmiş seri bir kez yenilenir."""
        self.koy()
        etf.close()
        eksik = {g: v for g, v in SERI.items() if g not in (20261218, 20261221)}
        self.yh.koy("VWCE.DE", {**eksik, 20261217: 999.0})
        self.yh.koy("ISF.L", {g: 100 * v for g, v in eksik.items()})
        etf.history()                                                         # CNBC'nin grafiği yok: Yahoo'dan
        self.assertEqual({20261218, 20261221} & set(yurtdisi.closes("INT:VWCE.DE")[0]), set())
        self.cn.mum = {"VWCE-DE": sorted(SERI.items()), "ISF-GB": [(g, 100 * v) for g, v in sorted(SERI.items())], "CSPX-GB": sorted(SERI.items())}
        mdb.ex("DELETE FROM kv WHERE k='etf:seri'")
        self.yh.soru.clear()
        self.assertEqual(etf.history(), (3, 0))
        self.assertEqual(self.yh.soru, [])
        for s in ("INT:VWCE.DE", "INT:ISF.L"):                                                              # Londra'nın penisi sterline çevrilir
            m = dict(zip(*yurtdisi.closes(s)))
            for g in (20261217, 20261218, 20261221):
                self.yakin(m[g], SERI[g], (s, g))
        self.assertEqual(etf.history(), (0, 0))

    def uzun(self, by):
        """VWCE.DE'nin Yahoo'daki uzun geçmişi iner; (gün → kapanış, kaynağa sorulan aralıklar)"""
        r = inst.need("INT:VWCE.DE")
        self.yh.g["VWCE.DE"] = {"meta": {"off": 0}, "div": [], "split": [], "bars": [{"t": int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} 12:00")), "o": c, "h": c, "l": c, "c": c, "v": 5.0} for d, c in sorted(by.items())]}
        self.yh.aralik.clear()
        bars._load(r, bars.source(r))
        return dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=?", r["id"])), list(self.yh.aralik)

    def test_uzun_gecmisin_eksik_gunleri(self):
        """Grafiklerin okuduğu on yıllık geçmiş Yahoo'dandır: atladığı günler ve yanlış kapanış saklanan seriden tamamlanır, yenilenince de öyle kalır."""
        self.koy()
        self.cn.mum["VWCE-DE"] = sorted(SERI.items())
        etf.close()
        etf.history()
        bozuk = {**{g: v for g, v in SERI.items() if g not in (20261218, 20261221)}, 20260310: 1.08 * SERI[20260310]}
        x, sorulan = self.uzun(bozuk)
        self.assertIn("10y", sorulan)
        for g in (20260310, 20261217, 20261218, 20261221, 20261222):
            self.yakin(x[g], SERI[g], g)
        self.assertEqual(self.uzun(bozuk), (x, ["3mo"]))                       # yanlış gün bölünme sanılıp on yıl yeniden inmez

    def test_uzun_gecmis_once_inerse(self):
        self.koy()
        etf.close()
        x, _ = self.uzun({g: v for g, v in SERI.items() if g != 20261218})
        self.assertNotIn(20261218, x)
        self.cn.mum["VWCE-DE"] = sorted(SERI.items())
        etf.history()
        self.yakin(mdb.val("SELECT c FROM bars WHERE inst=? AND d=20261218", inst.iid("INT:VWCE.DE")), SERI[20261218])

    def test_yeni_bolunmede_uzun_gecmise_dokunulmaz(self):
        """Yahoo yeni bölünmeye göre düzeltmiş, saklanan seri daha eski ölçekte: doğru geçmişin üstüne yazılmaz."""
        self.koy()
        self.cn.mum["VWCE-DE"] = sorted(SERI.items())
        etf.close()
        etf.history()
        yeni = {g: v / 2 for g, v in SERI.items() if g != 20261218}
        self.assertEqual(self.uzun(yeni)[0], yeni)

    def test_cnbc_grafigi_yanit_vermezse(self):
        """Üst üste üç hatadan sonra o turda bir daha sorulmaz, seri Yahoo'dan gelir; beş gün sonra CNBC yeniden denenir."""
        self.koy()
        self.liste(LISTE + "\n".join(f"AV{k}.DE;Avrupa fonu {k};ulke;Avrupa;Avrupa;;EUR;DE;Amundi;B;;Deneme" for k in "ABC") + "\n")
        self.unut()
        etf.register()
        for r in etf.members():
            if r["code"].startswith("AV"):
                self.yh.koy(r["code"], SERI)
        soru = []

        def bozuk(cs, rng):
            soru.append(cs)
            raise FetchError(errors.TRANSIENT, source="CNBC")
        with mock.patch.object(etf.cnbc, "chart", bozuk):
            self.assertEqual(etf.history(), (15, 0))
            self.assertEqual(len(soru), 3)
            self.assertEqual(etf.history(), (0, 0))
            self.saat.t += 5 * 86400 + 60
            etf.history()
        self.assertEqual(len(soru), 6)

    def test_yahoo_kapaliyken_gecmis(self):
        """Yahoo ayarlardan kapalıysa ABD fonlarının geçmişi de tek tek CNBC'den iner; hiçbir kaynak vermezse iş hata vermez, beş gün boyunca yeniden de sormaz."""
        self.koy()
        self.yh.hata = {k: errors.Off("Yahoo") for k in ABD + ("ISF.L", "CSPX.L", "VWCE.DE")}
        self.assertEqual(etf.history(), (0, 0))
        k = len(self.cn.soru)
        self.assertEqual((etf.history(), len(self.cn.soru)), ((0, 0), k))
        self.saat.t += 5 * 86400 + 60
        self.cn.mum = {k: sorted(SERI.items()) for k in ("SPY", "TLT")}
        self.assertEqual(etf.history(), (2, 0))
        self.yakin(dict(zip(*yurtdisi.closes("US:TLT")))[20261224], 200)

    def test_yahooda_gecmisi_olmayan(self):
        """Londra'daki bazı ürünlerin geçmişi Yahoo'da yoktur: CNBC'nin serisi yazılır."""
        etf.register()
        self.koy()
        del self.yh.s["CSPX.L"]
        self.cn.mum["CSPX-GB"] = sorted((g, v) for g, v in SERI.items())
        etf.history()
        d, c = yurtdisi.closes("INT:CSPX.L")
        self.assertEqual((len(d) > 250, d[-1]), (True, 20261224))
        self.yakin(c[-1], 200)

    def test_dagitimlar(self):
        """Yalnız dağıtan fonlar sorulur, verimi yüksek olan önce; sınır aşılınca kalan söylenir."""
        etf.register()
        self.cn.koy("TLT", 90.0, 90.0, ccy="USD", dy=4.5)
        self.cn.koy("SPY", 200.0, 199.0, ccy="USD", dy=1.2)
        etf.refresh(self.rs("US:TLT", "US:SPY"))
        self.yh.g = {k: {"meta": {"off": -5 * 3600}, "div": [(an("2026-12-18 14:30"), 1.9)], "split": []} for k in ABD}
        self.assertEqual(etf.payouts(limit=2), (2, 7))                                         # GLD dağıtmaz, biriktirenler de sorulmaz: 8 ABD fonu ve ISF.L
        self.assertEqual([s[0] for s in self.yh.soru], ["TLT", "SPY"])
        self.assertEqual(yurtdisi.dividends(inst.iid("US:SPY")), [(20261218, 1.9)])
        self.assertEqual(etf.payouts(), (7, 0))
        self.assertNotIn("GLD", self.yh.kodlar())
        self.assertEqual(etf.payouts(), (0, 0))

    def test_dagitim_sirasinda_hata(self):
        """Kaynak sınır koyarsa alınanlar kaybolmaz, iş durur ve sonra kaldığı yerden sürer."""
        etf.register()
        self.yh.g = {k: {"meta": {"off": 0}, "div": [], "split": []} for k in ABD}
        self.yh.hata = {"IEF": FetchError(errors.RATE)}
        with self.assertRaises(FetchError):
            etf.payouts()
        at = cache.read("etf:dagitim")[0]
        self.assertEqual(set(at), {"US:SPY", "US:IVV", "US:SHY"})

    def test_ne_zaman_yeniden_sorulur(self):
        ay = [20260901, 20261001, 20261102, 20261201]                          # aylık dağıtan: sıradaki 1 Ocak dolayı
        self.assertTrue(etf._ask(None, [], 20261224))
        self.assertFalse(etf._ask(20261205, ay, 20261224))
        self.assertTrue(etf._ask(20261205, ay, 20270105))
        yil = [20231215, 20241215, 20251215]                                      # yılda bir: gelecek aralığa kadar sorulmaz, ama yüz günde bir yine bakılır
        self.assertFalse(etf._ask(20260301, yil, 20260501))
        self.assertTrue(etf._ask(20260301, yil, 20260701))
        self.assertFalse(etf._ask(20261224, ay[:-1], 20261227))                # beklenen gün geçti, dün soruldu: haftada bir
        self.assertTrue(etf._ask(20261220, ay[:-1], 20261227))


def dizin(*satir):
    """FinanceDatabase'in fon dosyası biçiminde bz2"""
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(("symbol", "name", "currency", "summary", "category_group", "category", "family", "exchange", "market", "isin", "figi"))
    for x in satir:
        k = dict({"symbol": "", "name": "", "currency": "USD", "summary": "", "category_group": "", "category": "", "family": "", "exchange": "PCX", "market": "", "isin": "", "figi": ""}, **x)
        w.writerow([k[c] for c in ("symbol", "name", "currency", "summary", "category_group", "category", "family", "exchange", "market", "isin", "figi")])
    return bz2.compress(f.getvalue().encode("utf-8"))


class Dizin(Fonlar):
    HAM = [{"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust", "summary": "Tracks the S&P 500.", "category_group": "Equities", "category": "Large Cap", "family": "State Street Global Advisors"},
           {"symbol": "EIS", "name": "iShares MSCI Israel ETF", "category_group": "Equities", "category": "Developed Markets", "family": "BlackRock Asset Management"},
           {"symbol": "URA", "name": "Global X Uranium ETF", "category_group": "Energy", "category": "Energy", "family": "Global X Funds"},
           {"symbol": "ESK", "name": "Global Tactical Rotation Fund", "category_group": "Fixed Income", "category": "Bonds", "family": "Eski İhraççı"},
           {"symbol": "VWCE.DE", "name": "Vanguard FTSE All-World UCITS ETF", "currency": "EUR", "summary": "All world.", "isin": "IE00BK5BQT80", "exchange": "GER"},
           {"symbol": "VWRA.L", "name": "Vanguard FTSE All-World UCITS ETF", "currency": "USD", "isin": "IE00BK5BQT80", "exchange": "LSE"},
           {"symbol": "VWCE.F", "name": "Vanguard FTSE All-World UCITS ETF", "currency": "EUR", "isin": "IE00BK5BQT80", "exchange": "FRA"},
           {"symbol": "YOKK", "name": "Depoda Olmayan ETF", "category_group": "Equities"}]

    def setUp(self):
        super().setUp()
        self.abd("EIS", "iShares MSCI Israel ETF")
        self.abd("URA", "Global X")                                                 # Nasdaq'ın adı kesik
        self.abd("ESK", "Amplify Silver Income ETF")                              # kodu eskiden başka bir fonundu
        self.abd("YENI", "Roundhill Memory ETF")                                  # dizinde yok
        self.r = hisse("US", "AAPL", "Apple Inc.", 6)

    def test_siniflar(self):
        n = mdb.val("SELECT COUNT(*) FROM inst")
        etf.register()
        m = mdb.val("SELECT COUNT(*) FROM inst")
        self.assertEqual(m, n + 3)
        self.assertIn("ABD fonu sınıflandı", etf.directory(raw=dizin(*self.HAM)))
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM inst"), m)                                                       # yeni satır açılmaz
        f = lambda s: inst.need(s)["meta"].get("fon")
        self.assertEqual(f("US:EIS"), {"s": "ulke", "a": "İsrail", "i": "iShares (BlackRock)"})
        self.assertEqual(f("US:URA"), {"s": "tema", "a": "Nükleer ve uranyum", "i": "Global X", "n": "Global X Uranium ETF"})
        self.assertEqual((f("US:YENI")["s"], f("US:YENI")["a"]), ("tema", "Yarı iletken"))
        self.assertNotIn("Eski", str(f("US:ESK")))
        self.assertNotEqual(f("US:ESK")["s"], "tahvil")
        self.assertIsNone(f("US:AAPL"))
        self.assertEqual(inst.need("US:AAPL")["meta"]["sz"], 6)
        self.assertEqual(f("INT:VWCE.DE")["o"], ["VWRA.L"])                                                               # öteki kotası; Frankfurt'un bölge borsası sayılmaz
        self.assertEqual(yurtdisi.profile(inst.need("US:SPY"))["s"], "Tracks the S&P 500.")
        self.assertTrue(cache.read("etf:dizin"))

    def test_seçilmiste_dosyadaki_sinif(self):
        etf.directory(raw=dizin(*self.HAM))
        x = etf.info(inst.need("INT:VWCE.DE"))
        self.assertEqual((x["s"], x["a"], x["i"]), ("ulke", "Dünya", "Vanguard"))
        self.assertEqual(etf.info(inst.need("US:TLT"))["v"], 5)
        self.assertEqual(etf.info(inst.need("US:TQQQ"))["k"], 3)

    def test_iki_kez(self):
        """Değişmeyen dizin hiçbir satırı yeniden yazmaz."""
        etf.directory(raw=dizin(*self.HAM))
        once = mdb.tuples("SELECT id,meta FROM inst WHERE kind IN ('US','INT') ORDER BY id")
        etf.directory(raw=dizin(*self.HAM))
        self.assertEqual(mdb.tuples("SELECT id,meta FROM inst WHERE kind IN ('US','INT') ORDER BY id"), once)

    def test_eksik_dosya(self):
        """Kaynak yarım dosya verirse var olan sınıflar silinmez."""
        etf.directory(raw=dizin(*self.HAM))
        with mock.patch.object(findb_etf, "download", lambda: dizin(self.HAM[-1])), self.assertRaises(FetchError):
            etf.directory()
        self.assertEqual(inst.need("US:EIS")["meta"]["fon"]["a"], "İsrail")
        with self.assertRaises(FetchError):
            list(findb_etf.rows(bz2.compress(b"symbol,name\nSPY,x\n")))

    def test_kapsam(self):
        etf.directory(raw=dizin(*self.HAM))
        X = {x["code"]: x for x in etf.everything()}
        self.assertNotIn("AAPL", X)
        self.assertEqual((X["URA"]["name"], X["URA"]["pick"], X["SPY"]["pick"], X["VWCE.DE"]["m"]), ("Global X Uranium ETF", False, True, "EU"))
        ps, n = etf.peers(inst.need("US:SPY"))
        self.assertEqual([p["code"] for p in ps][:2], ["IVV", "CSPX.L"])                                                # aynı pazardaki önce
        self.assertNotIn("SPY", [p["code"] for p in ps])
        self.assertEqual([p["code"] for p in etf.peers(inst.need("US:TLT"))[0] if p["pick"]], [])                     # öteki vadeler aynı sınıf sayılmaz


class Gorev(Fonlar):
    class Ctx:
        stopping = False

        def __init__(self):
            self.sonra = []

        def step(self, *a):
            pass

        def again(self, s):
            self.sonra.append(s)

    def test_sembol_listesi_yokken(self):
        mdb.ex("DELETE FROM inst WHERE kind='US' AND grp='ABD fonu'")
        inst.clear()
        c = self.Ctx()
        self.assertIn("bekleniyor", gorev.run(c))
        self.assertEqual((c.sonra, self.cn.soru, self.yh.soru), ([600], [], []))

    def test_tur(self):
        """İlk tur: dizin, kotasyon, geçmiş, dağıtım. İkinci turda kaynağa gidilmez."""
        Indirme.koy(self)
        self.yh.g = {k: {"meta": {"off": 0}, "div": [], "split": []} for k in ABD + ("ISF.L",)}
        ham = dizin(*[{"symbol": k, "name": ad} for k, ad in mdb.tuples("SELECT code,name FROM inst WHERE kind='US'")], *Dizin.HAM[4:])
        with mock.patch.object(findb_etf, "download", lambda: ham):
            c = self.Ctx()
            s = gorev.run(c)
            for x in ("fonu sınıflandı", "kotasyon", "12 fonun geçmişi", "9 fonun dağıtımları"):
                self.assertIn(x, s)
            self.assertEqual(c.sonra, [])
            n = len(self.cn.soru), len(self.yh.soru)
            self.assertEqual(gorev.run(self.Ctx()), "yeni kapanış yok")
            self.assertEqual((len(self.cn.soru), len(self.yh.soru)), n)

    def test_kaynak_bos_donerse_is_hata_verir(self):
        """Durum ışığı işin sonucuna bakar: fiyatlar gelmediyse iş “tamam” demez. İki kaynağı da kullanıcı kapattıysa bu bir arıza değildir."""
        cache.write("etf:dizin", {"at": 20261224}, "FinanceDatabase")
        with self.assertRaisesRegex(FetchError, "9 fonun son kapanışı gelmedi"):
            gorev.run(self.Ctx())
        self.addCleanup(settings.set, "kapali", "")
        settings.set("kapali", "cnbc yahoo")
        self.cn.hata = {k: errors.Off("CNBC") for k in ABD}
        self.yh.hata = {k: errors.Off("Yahoo") for k in ABD}
        self.assertNotIn("ABD 9", gorev.run(self.Ctx()))
        self.cn.hata, self.yh.hata = {}, {}
        settings.set("kapali", "")
        Indirme.koy(self)
        self.assertIn("ABD 9", gorev.run(self.Ctx()))


class Ekran(Olcum):
    """ETFS: genel bakış, liste, tek fon, Türkiye"""

    def setUp(self):
        super().setUp()
        etf.register()
        cache.write("etf:dagitim", {"US:" + k: 20261224 for k in ABD if k != "EWG"}, "Yahoo")
        self.yaz(olay=DAGITIM, vol=1e6)
        for i, kod in enumerate(("IVV", "GLD", "SHY", "IEF", "TLT", "TUR", "EWG")):
            s = {g: v * (1 + (i + 1) / 10 * (g >= 20261124)) for g, v in SERI.items()}              # her fon bir ay öncesinden beri başka bir düzeyde
            self.yaz("US:" + kod, s, s[20261224], s[20261223], vol=1e5 * (i + 1))
        self.yaz("US:TQQQ")
        self.yaz("INT:CSPX.L")

    # test_* yöntemleri Olcum'dan gelmesin diye yalnız buradakiler koşar
    def test_genel(self):
        out = self.ekran(p="ytd")
        kutu = {x["c"]: x for g in blok(out, "custom")["data"]["groups"] for x in g["x"]}
        self.assertEqual(set(kutu), {"SPY", "GLD", "SHY", "IEF", "TLT", "TUR", "EWG"})                      # aynı endeksin ikinci fonu ve kaldıraçlı fon haritada yok
        self.yakin(kutu["SPY"]["v"], round(TOPLAM["ytd"], 3))
        self.yakin(kutu["SPY"]["f"], 100)
        self.assertEqual((kutu["SPY"]["q"], kutu["EWG"]["q"]), (False, True))                                 # dağıtımı inmemiş fon işaretli
        self.yakin(kutu["EWG"]["v"], 240)                                                                       # 200·1,7 / 100
        self.assertIn("~ işaretli 1 fonun", metin(out))
        self.assertNotIn("Fonların fiyatları ve bir yıllık", metin(out))

    def test_yalniz_fiyat(self):
        kutu = {x["c"]: x for g in blok(self.ekran(p="ytd", t="fiyat"), "custom")["data"]["groups"] for x in g["x"]}
        self.yakin(kutu["SPY"]["v"], 100)
        self.assertFalse(any(x["q"] for x in kutu.values()))

    def test_ust_kutuda_dagitimi_bilinmeyen(self):
        """Üst kutular da haritadaki gibi: dağıtımı inmemiş fonun getirisi ~ ile yazılır, sayısı değişmez."""
        cache.write("etf:dagitim", {"US:SPY": 20261224}, "Yahoo")
        kutu = lambda **p: {x["k"]: x["v"] for x in blok(self.ekran(p="ytd", **p), "tiles")["items"]}
        a, b = kutu(), kutu(t="fiyat")
        self.assertTrue(a["Türkiye"]["yak"])
        self.yakin(a["Türkiye"]["v"], b["Türkiye"])
        self.assertFalse(any(isinstance(x, dict) for x in (a["ABD hissesi"], *b.values())))

    def test_vade_egrisi(self):
        b = blok(self.ekran(p="ytd"), "bars", "hazine")
        self.assertEqual(b["cats"], ["1–3 yıl", "7–10 yıl", "20+ yıl"])
        self.assertEqual([s["name"] for s in b["series"]], ["Yalnız fiyat", "Faiz dahil"])
        for v, k in zip(b["series"][0]["v"], (1.3, 1.4, 1.5)):                                                   # 200·k / 100
            self.yakin(v, 200 * k - 100)

    def test_avrupa(self):
        kutu = {x["c"] for g in blok(self.ekran(m="EU"), "custom")["data"]["groups"] for x in g["x"]}
        self.assertEqual(kutu, {"CSPX.L", "ISF.L", "VWCE.DE"})

    def kodlar(self, **p):
        b = blok(self.ekran(g="liste", **p), "table")
        return {ic(r["code"]): r for r in b["rows"]} if b else {}

    def test_liste(self):
        x = self.kodlar(p="")
        self.assertEqual(set(x), (set(ABD) - {"TQQQ"}) | {"CSPX.L", "ISF.L", "VWCE.DE"})
        self.yakin(ic(x["SPY"]["ytd"]), round(TOPLAM["ytd"], 3))
        self.assertTrue(isinstance(x["EWG"]["ytd"], dict))                                                       # soluk: temettüsü bilinmiyor
        self.assertIsNone(ic(x["VWCE.DE"].get("ytd")))                                                            # geçmişi yok: boş
        self.assertIn("TQQQ", self.kodlar(kal=1))
        self.assertEqual(set(self.kodlar(snf="tahvil")), {"SHY", "IEF", "TLT"})
        self.assertEqual(set(self.kodlar(snf="kaldirac")), {"TQQQ"})
        self.assertEqual(set(self.kodlar(m="EU")), {"CSPX.L", "ISF.L", "VWCE.DE"})
        self.assertEqual(set(self.kodlar(ih="spdr-state-street")), {"SPY", "GLD"})

    def test_sozcukle(self):
        """Komuttaki sözcük dönemse genel bakışı, değilse aramayı açar; Türkçe harf ve büyüklük fark etmez."""
        for a, bekle in (("zürafa", set()), ("TREASURY", {"SHY", "IEF", "TLT"}), ("türkiye", None), ("altin", {"GLD"}), ("s&p 500 ishares", {"IVV", "CSPX.L"}),
                         ("hazine", {"SHY", "IEF", "TLT"}), ("devlet tahvilleri", {"SHY", "IEF", "TLT"}), ("altın fonu", {"GLD"}), ("7–10 yıl", {"IEF"}), ("orld", set()),               # “orld” sözcük başı değil
                         ("Almanya hisseleri", {"EWG"}), ("uzun vadeli tahvil", {"TLT"}), ("kasada", {"GLD"})):                                           # sonuncusu yalnız açıklamada geçer
            out = self.ekran(a=a)
            b = blok(out, "table", "Fonlar")
            if bekle:
                self.assertEqual({ic(r["code"]) for r in b["rows"]}, bekle, a)
            elif bekle is not None:
                self.assertIn("Bu süzgeçlere uyan fon yok", metin(out), a)
        self.assertEqual(blok(self.ekran(a="yılbaşı"), "custom")["data"]["p"], "yılbaşından beri")
        self.assertIsNotNone(blok(self.ekran(a="SPY"), "table", "Getiri"))                                       # kod yazılınca fonun sayfası
        self.assertEqual(len(blok(self.ekran(a="listesi"), "table", "Fonlar")["rows"]), 11)
        hisse("US", "GOLD", "Gold.com Inc.")                                                                     # sözcük aynı zamanda bir hissenin kodu: arama sayılır
        self.assertEqual({ic(r["code"]) for r in blok(self.ekran(a="gold"), "table", "Fonlar")["rows"]}, {"GLD"})

    def test_arama_dizini_beklemez(self):
        """Seçilmiş fonlarda arama dizindeki binlerce fonu okumaz, okuyunca da aynı fonları verir; dizine sonradan giren fon bütün dizinde hemen bulunur."""
        self.abd("URA", "Global X Uranium ETF")
        etf._all.clear()
        kod = lambda **p: {ic(r["code"]) for r in blok(self.ekran(**p), "table", "Fonlar")["rows"]}
        self.assertEqual(kod(a="altın"), {"GLD"})
        self.assertEqual(list(etf._all), [True])
        self.assertEqual(kod(a="uranium", kap="hepsi"), {"URA"})
        sira = lambda xs: sorted(xs, key=lambda x: x["sym"])
        self.assertEqual(sira(etf.everything(True)), sira(x for x in etf.everything() if x["pick"]))
        self.abd("URNM", "Sprott Uranium Miners ETF")
        self.assertEqual(kod(a="uranium", kap="hepsi"), {"URA", "URNM"})

    def test_komut_satirindan(self):
        """Komut satırına yazılan söz ETFS'in aramasına gider; başka bir ekranın adına ya da bir şirkete çevrilmez."""
        hisse("US", "WAT", "Waters Corporation")
        for t, bekle in (("almanya etf", {"EWG"}), ("altın etf", {"GLD"}), ("ETF altın", {"GLD"}), ("BYF altın", {"GLD"}), ("ETFS devlet tahvili", {"SHY", "IEF", "TLT"}), ("uzun vadeli hazine ETFS", {"TLT"}), ("ETFS water", None)):
            q = _komut.solve(t, net=False)
            self.assertEqual(q.get("fn"), "ETFS", (t, q))
            b = blok(self.ekran(s=q["s"], a=q["a"]), "table", "Fonlar")
            self.assertEqual({ic(r["code"]) for r in b["rows"]} if b else None, bekle, t)
        for t in ("SPY ETFS", "ETFS SPY", "spy etf"):
            q = _komut.solve(t, net=False)
            self.assertIsNotNone(blok(self.ekran(s=q["s"], a=q["a"]), "table", "Getiri"), t)
        self.assertEqual(_komut.solve("borsa fonları", net=False), {"fn": "ETFS", "s": "", "a": ""})

    def test_tek_fon(self):
        for p in ({"s": "US:SPY"}, {"s": "US:SPY", "t": "fiyat"}):
            out = self.ekran(**p)
            self.assertIsNone(blok(out, "custom"))
            t = {ic(r["n"]): r for r in blok(out, "table", "Getiri")["rows"]}
            self.yakin(ic(t["Dolar, yalnız fiyat"]["ytd"]), 100)
            self.assertAlmostEqual(ic(t["Dolar, temettü dahil"]["ytd"]), TOPLAM["ytd"], places=2)
            self.assertIn("IVV", {ic(r["code"]) for r in blok(out, "table", "Aynı sınıf")["rows"]})
            self.assertIn("içindekiler şu an alınamadı", metin(out))                                                     # içindekiler uydurulmaz
            self.assertIn("SPDR (State Street)", metin(out))
        self.assertIn("3 katını hedefler", metin(self.ekran(s="US:TQQQ")))

    def test_getiri_tablosu_kutularla_ayni(self):
        """Bir yıla kadarki getiriler sayfanın üstündeki kutularla ve listeyle aynı hesaptan, 3 ve 5 yıl uzun geçmişten."""
        uzun = [20231222, 20251223, 20251231, 20261123, 20261217, 20261224], [50.0, 900.0, 900.0, 900.0, 900.0, 200.0]
        with mock.patch.object(F, "live_closes", lambda *a: uzun):
            t = {ic(r["n"]): r for r in blok(self.ekran(s="US:SPY"), "table", "Getiri")["rows"]}
        x = t["Dolar, yalnız fiyat"]
        for k in ("w1", "m1", "ytd", "y1"):
            self.yakin(ic(x[k]), FIYAT[k], k)
        self.yakin(ic(x["y3"]), 300)

    def test_sp500_satiri(self):
        """Kıyas satırı fonun parasıyla ve onun hesabıyla: temettüyü biriktiren ya da hiç dağıtmayan fonun karşısında temettü dahil."""
        def satir(s):
            return next(r for r in blok(self.ekran(s=s), "table", "Getiri")["rows"] if ic(r["n"]).startswith("S&P 500"))
        self.kur()
        self.yaz("INT:VWCE.DE", {g: v for g, v in SERI.items() if g < 20261224}, 199.0, 195.0, ld=20261223)             # Frankfurt 24'ünde kapalı: S&P da 23'ünde (199) kesilir
        for s, ad, k in (("INT:VWCE.DE", "S&P 500 (SPY), avro ile", 199 / 200 / 1.25), ("US:GLD", "S&P 500 (SPY)", 1)):
            r = satir(s)
            self.assertEqual((r["n"]["v"], r["n"]["n"]), (ad, "Temettü dahil"), s)
            self.assertAlmostEqual(ic(r["ytd"]), 100 * ((1 + TOPLAM["ytd"] / 100) * k - 1), places=2, msg=s)
        self.yaz(s={g: v for g, v in SERI.items() if g < 20261224}, px=199.0, prev=195.0, ld=20261223)                 # bu kez New York kapalı, fon 24'ünde: bir ay 23'ünden değil 24'ünden geriye
        self.assertAlmostEqual(ic(satir("US:GLD")["m1"]), 100 * (199 / (160 * .99) - 1), places=2)
        self.yaz()
        r = satir("US:TUR")                                                   # dağıtan ama dağıtım listesi daha inmemiş fon: ikisi de yalnız fiyat
        self.assertEqual(r["n"]["n"], "Yalnız fiyat")
        self.yakin(ic(r["ytd"]), FIYAT["ytd"])

    def test_vadeli_sozlesme_tutan_fon(self):
        """Petrol fonunun getirisi petrolün fiyatından ayrılır, bu sayfasında yazar; kasada altın tutan fonda yazmaz."""
        self.abd("BNO", "United States Brent Oil Fund LP")
        self.assertIn("vadeli sözleşmesini tutar", metin(self.ekran(s="US:BNO")))
        self.assertNotIn("vadeli sözleşmesini tutar", metin(self.ekran(s="US:GLD")))

    def test_des_ayni_sayfa(self):
        with mock.patch.object(req, "run", lambda *a, **k: True):
            a, b = fn.run("DES", {"s": "US:SPY"}), fn.run("ETFS", {"s": "US:SPY"})
        self.assertEqual([x["t"] for x in bloklar(a["blocks"]) if x.get("mod") != "hukum"], [x["t"] for x in bloklar(b["blocks"])])          # fiyat başlığı yalnız özette
        self.assertIsNotNone(blok(a, "table", "Aynı sınıf"))

    def test_fiyati_inmemis_fon(self):
        """Aynı sınıftaki fonlardan fiyatı inmemiş olanın satırı tireyle dolu durmaz; kaç fonun yazılmadığı söylenir."""
        tablo = lambda: blok(self.ekran(s="US:SPY"), "table", "Aynı sınıf")
        self.assertEqual([x["sym"] for x in tablo()["rows"]], ["US:SPY", "US:IVV", "INT:CSPX.L"])
        mdb.ex("DELETE FROM wser WHERE inst=?", inst.need("INT:CSPX.L")["id"])
        mdb.ex("DELETE FROM quotes WHERE sym='INT:CSPX.L'")
        self.unut()
        t = tablo()
        self.assertEqual([x["sym"] for x in t["rows"]], ["US:SPY", "US:IVV"])
        self.assertIn("Fiyatı daha inmemiş 1 fon yazılmadı", t["note"])

    def test_hisse_fon_degildir(self):
        hisse("US", "AAPL", "Apple Inc.")
        with mock.patch.object(req, "run", lambda *a, **k: True):
            out = fn.run("ETFS", {"s": "US:AAPL"})
        self.assertEqual(out["title"], "Hangi fonların içinde")          # hissede ters soru sorulur

    def test_kaynak_kapali(self):
        mdb.ex("DELETE FROM wser")
        self.unut()
        with mock.patch.object(F.health, "closed", lambda s: s == "yahoo"):
            self.assertIn("ayarlardan kapalı", metin(self.ekran()))
        with mock.patch.object(F, "durgun", lambda: ""):
            self.assertIn("ilk kez iniyor", metin(self.ekran()))
        self.assertIn("Program çevrimdışı açılmış", metin(self.ekran()))          # testler ağsız koşar: inmeyecek veri için “birazdan gelir” denmez


for _ad in [a for a in dir(Olcum) if a.startswith("test_")]:          # Olcum'un testleri Ekran'da ikinci kez koşmasın
    if _ad not in Ekran.__dict__:
        setattr(Ekran, _ad, None)


class BosDepo(Fonlar):
    """Yeni kurulum: liste var, fiyat yok"""

    def test_ekranlar(self):
        for p in ({}, {"m": "EU"}, {"g": "liste"}, {"g": "liste", "kap": "hepsi"}, {"g": "tr"}, {"s": "US:SPY"}, {"s": "INT:VWCE.DE"}, {"ccy": "TRY"}):
            with self.subTest(p):
                out = self.ekran(**p)
                self.assertTrue(out["blocks"])
                self.assertNotRegex(metin(out), r"NaN|Infinity|None %|%None")
        t = blok(self.ekran(s="US:SPY"), "table", "Aynı sınıf")                                               # hiçbirinin fiyatı yok: adlar durur, sayı sütunları yok
        self.assertEqual([x["id"] for x in t["cols"]], ["code", "name", "i", "e", "dg", "cc"])
        self.assertGreater(len(t["rows"]), 2)
        self.assertIn("daha inmedi", t["note"])


class Turkiye(Fonlar):
    def test_kume(self):
        for ad, k in (("QNB PORTFÖY ALTIN KATILIM BORSA YATIRIM FONU", "Altın"), ("GARANTİ PORTFÖY GÜMÜŞ BYF", "Gümüş"), ("ZİRAAT PORTFÖY BIST 30 ENDEKSİ HİSSE SENEDİ YOĞUN BYF", "Endeks hissesi"), ("AK PORTFÖY BIST BANKA ENDEKSİ BYF", "Banka hissesi"),
                      ("ZİRAAT PORTFÖY BIST BANKA DIŞI LİKİT 10 BYF", "Banka dışı hisse"), ("KATILIM 30 ENDEKSİ BYF", "Katılım hissesi"), ("BIST TEMETTÜ 25 ENDEKSİ BYF", "Temettü hissesi"), ("BIST-TLREF ENDEKSİ BYF", "TL gecelik faiz"), ("ABD DOLARI YABANCI BYF", "Döviz"), ("BAŞKA BİR FON", "Öteki")):
            self.assertEqual(etf.kume(ad), k, ad)

    def test_getiri(self):
        inst.upsert([{"kind": "ETF", "code": "ZZALT", "name": "Örnek Altın Borsa Yatırım Fonu", "ccy": "TRY", "grp": "Borsa yatırım fonu"}, {"kind": "ETF", "code": "ZZGYF", "name": "Örnek Gayrimenkul Fonu", "ccy": "TRY", "grp": "Gayrimenkul yatırım fonu"}])
        ids = [inst.iid("ETF:ZZALT"), inst.iid("ETF:ZZGYF")]
        self.addCleanup(lambda: (mdb.ex("DELETE FROM bars WHERE inst IN (?,?)", *ids), mdb.ex("DELETE FROM inst WHERE id IN (?,?)", *ids), inst.clear()))
        for i in ids:
            mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(i, g, v) for g, v in SERI.items()])
        for k in ("ETF:ZZALT", "ETF:ZZGYF"):
            kot(inst.need(k), 200.0, 199.0, ts=an("2026-12-24 15:10"))
        d, xs = etf.yerli("TRY")
        x = next(x for x in xs if x["code"] == "ZZALT")
        self.assertEqual((x["kume"], x["px"]), ("Altın", 200))
        for p, v in FIYAT.items():
            self.yakin(x[p], v, p)
        out = self.ekran(g="tr")
        self.assertIn("ZZALT", {ic(r["code"]) for r in blok(out, "table", "Borsa yatırım fonları")["rows"]})
        self.assertIn("ZZGYF", {ic(r["code"]) for r in blok(out, "table", "Gayrimenkul")["rows"]})                    # günlerce işlem görmeyenler ayrı tabloda
        self.assertEqual({ic(r["code"]) for r in blok(self.ekran(s="ETF:ZZALT"), "table", "Borsa yatırım fonları")["rows"]}, {"ZZALT"})


if __name__ == "__main__":
    unittest.main()

"""Ekranlar arasındaki yol (bt/fn/_yol.py): sekme satırı, sıradaki adımlar, o sembolde çalışmayan ekranın hiçbir yerde önerilmemesi, zorlanınca gelen açıklama."""
import re
import unittest
from unittest import mock

from bt import dil, fn
from bt.core.db import mdb
from bt.fn import _komut, _yol
from bt.model import borsa, inst
from tests.sahte import Dunya, hisse, kot

fn.load_all()
KODLAR = lambda xs: [x["code"] for x in xs]
GELECEK = set("NEDEN NEOLUR EQBT TUTAN NABIZ WIRP GELIR BORC KALITE ZINCIR FARK RAPOR SABAH DON".split())          # başka işlerin açtığı ekranlar: kayıtlı olunca satıra kendiliğinden girer


def bist(kod="AAA"):
    mdb.ex("INSERT OR IGNORE INTO inst(sym,kind,code,name,ccy,active) VALUES(?,?,?,?,?,1)", "EQ:" + kod, "EQ", kod, kod + " Sanayi", "TRY")
    return inst.need("EQ:" + kod)


class Tablo(unittest.TestCase):
    def test_her_ekranin_yolu_var(self):
        self.assertEqual([c for c in fn.REG if c not in _yol.SIRA], [], "SIRA'da satırı olmayan ekran")
        self.assertEqual([c for c, f in fn.REG.items() if not f.kinds and not _yol.konu(c)], [], "hiçbir sekme satırında olmayan ekran")
        self.assertEqual([k for k in inst.KINDS if k not in _yol.AILE], [], "sekmesi olmayan sembol türü")

    def test_kodlar_ve_adlar(self):
        """Yazım yanlışı satırı sessizce düşürür: tablodaki her kod ya kayıtlıdır ya da beklenen bir ekrandır."""
        kod = {c for xs in _yol.SEKME.values() for c, _ in xs} | {k.partition("/")[0] for k in _yol.SIRA} | set(_yol.ONDE + _yol.ONDE0) | _yol.YEREL | _yol.TURKIYE | set(_yol.UYGUN) | set(_yol.KAPSAM)
        self.assertEqual(kod - set(fn.REG) - GELECEK, set())
        self.assertEqual({k.partition("/")[2] for k in _yol.SIRA} - {""} - set(_yol.SEKME), set())
        for k, xs in _yol.SIRA.items():
            for ad, kalip in xs:
                w = kalip.replace("{m}", "").split()
                self.assertTrue(any(x in fn.REG or x in GELECEK for x in w), (k, kalip))
                self.assertEqual(set(re.findall(r"\{.*?\}", kalip)) - {"{s}", "{c}", "{m}", "{x}"}, set(), (k, kalip))
                self.assertLessEqual(len(ad), 28, "alt çubukta dört adım yan yana sığmalı: " + ad)
        for k, xs in _yol.SEKME.items():
            self.assertEqual(len({c for c, _ in xs}), len(xs), k)
            self.assertLessEqual(max(len(a) for _, a in xs), 20, k)

    def test_sembolsuz_ekranlar(self):
        """Her ekranın satırında kendisi seçili durur; en çok dört ayrı adım önerilir, kendisi önerilmez."""
        for c, f in fn.REG.items():
            if f.kinds:
                continue
            ss, ad = _yol.sekmeler(c, None), _yol.adimlar(c, None)
            self.assertEqual([x["code"] for x in ss if x.get("on")], [c])
            self.assertLessEqual(len(ad), _yol.EN_COK, (c, KODLAR(ad)))
            self.assertNotIn(c, KODLAR(ad))
            self.assertEqual(len(set(KODLAR(ad))), len(ad), c)

    def test_kaydolan_ekran_kendiliginden_gelir(self):
        r = {"sym": "US:QQQQ", "code": "QQQQ", "kind": "US", "grp": "", "ccy": "USD", "id": -1, "meta": None}
        with mock.patch.dict(fn.REG):
            fn.REG.pop("NEDEN", None)
            _yol._yok.clear()
            self.assertNotIn("NEDEN", KODLAR(_yol.sekmeler("DES", r)))
            fn.REG["NEDEN"] = fn.Fn("NEDEN", "Neden oynadı", "Hisse", None, opt=("US",))
            _yol._yok.clear()
            self.assertIn("NEDEN", KODLAR(_yol.sekmeler("DES", r)))
            self.assertEqual(KODLAR(_yol.adimlar("GP", r))[0], "NEDEN")
            self.assertIn("NEDEN", KODLAR(_yol.sekmeler("TOP", None)))
            fn.REG["NEDEN"] = fn.Fn("NEDEN", "Neden oynadı", "Hisse", None, opt=("US",), uygun=lambda r: r["code"] != "QQQQ")          # kaydındaki uygun() her yerde geçer
            _yol._yok.clear()
            self.assertNotIn("NEDEN", KODLAR(_yol.sekmeler("DES", r)) + KODLAR(_yol.adimlar("GP", r)))
        _yol._yok.clear()

    def test_ingilizce_adlar(self):
        """Sekmede tablodakinden başka karşılığı olan sözler: Bilanço sekmede “Earnings”, tabloda “Balance sheet”."""
        with mock.patch.object(dil, "secili", lambda: "en"):
            ad = {x["code"]: x["label"] for x in _yol.sekmeler("DES", dict(sym="US:QQQQ", code="QQQQ", kind="US", grp="", ccy="USD", id=-1, meta=None))}
        self.assertEqual([ad[c] for c in ("DES", "FA", "RV", "DCF", "ERN", "BTST")], ["Summary", "Financial statements", "Valuation", "DCF", "Earnings", "Strategy backtest"])
        self.assertEqual(dil.yukle("en").metin("Bilanço"), "Balance sheet")


class Sembol(Dunya):
    def setUp(self):
        super().setUp()
        _yol._yok.clear()

    def yol(self, kod, s="", **p):
        r = fn.run(kod, dict(p, s=s))
        return r.get("yol") or {}, r

    def test_yabanci_hisse(self):
        """ABD hissesinde şirketin sekmeleri, spec'teki sırayla; yalnız Borsa İstanbul'u gösteren hiçbir ekran yok."""
        r = hisse("US", "TST")
        kot(r, 10.0, 10.0)
        y, _ = self.yol("DES", r["sym"])
        self.assertEqual([x for x in KODLAR(y["sekme"]) if x not in GELECEK], "DES GP FA RV ERN DVD N HVT DCF BTST".split())
        self.assertEqual([x["cmd"] for x in y["sekme"]][:2], ["US:TST DES", "US:TST GP"])
        self.assertEqual([x["code"] for x in y["sekme"] if x.get("on")], ["DES"])
        self.assertEqual(len(y["ilk"]), 12)
        self.assertFalse({"OMON", "VIOP", "ICR", "KAP", "YAB", "ACS", "LIKI", "FKT"} & set(y["ilk"] + KODLAR(y["sekme"])))
        for f in fn.REG.values():          # hangi ekranda olursa olsun yabancı hisseden yerli ekrana yol çıkmaz
            if _yol.calisir(f, r):
                self.assertFalse({"OMON", "VIOP", "BOND", "GUN", "TAVAN"} & {x["code"] for x in _yol.adimlar(f.code, r, "US") if not _yol._bist(f.code, "US")}, f.code)

    def test_fon_sirket_ekrani_onermez(self):
        r = hisse("US", "FNN", grp="ETF")
        kot(r, 10.0, 10.0)
        y, _ = self.yol("DES", r["sym"])
        self.assertFalse({"FA", "RV", "DCF", "SKOR", "ERN"} & set(KODLAR(y["sekme"]) + y["ilk"]))
        self.assertTrue({"FA", "RV", "DCF", "SKOR", "ERN"} <= set(y["yok"]), y["yok"])
        self.assertIn("COMP", KODLAR(y["sekme"]))
        ks = {x["cmd"].split()[-1] for x in _komut.suggest("FNN ")["items"]}          # komut satırı da önermez
        self.assertTrue({"GP", "COMP"} <= ks, ks)
        self.assertFalse({"FA", "RV", "DCF", "SKOR", "ERN", "OMON", "KAP"} & ks, ks)

    def test_zorlanan_ekran_baskasini_acmaz(self):
        """Bağlantıdan ya da saklanan düzenden gelen sembol ekranın kapsamında değilse başka bir şeyin verisi değil, nedeni ve iki öneri gelir."""
        r = hisse("US", "TST")
        kot(r, 10.0, 10.0)
        for kod, ilk in (("OMON", ["HVT", "STRS"]), ("VIOP", ["HVT", "STRS"]), ("COT", None), ("GC", None), ("KRP", None), ("FON", ["COMP", "REEL"])):
            with self.subTest(kod):
                y, x = self.yol(kod, r["sym"])
                e = x["error"]
                self.assertEqual((e["kind"], x.get("blocks")), ("kullanici", None))
                self.assertIn("TST", e["msg"])
                ks = [z["cmd"].split()[-1] for z in e["items"] if z["cmd"].startswith("US:TST")]
                self.assertEqual(len(ks), 2, e["items"])
                self.assertTrue(all(_yol.calisir(fn.REG[k], r) for k in ks), ks)
                if ilk:
                    self.assertEqual(ks, ilk)
                if kod in _yol.KAPSAM:
                    self.assertTrue(e["hint"].startswith(_yol.KAPSAM[kod][0]), e["hint"])
                self.assertIn("DES", KODLAR(y["sekme"]))          # sekmeler sembolünkiler: çıkış yolu açık
                self.assertNotIn(kod, KODLAR(y["sekme"]))

    def test_elle_yazilan_kod(self):
        """Dışarıdan `s=TST` diye gelen yabancı hisse de Borsa İstanbul'un opsiyonlarını açmaz; aranan söz sembol sanılmaz."""
        hisse("US", "TST")
        for kod in ("OMON", "VIOP"):
            self.assertEqual((self.yol(kod, "TST")[1].get("error") or {}).get("kind"), "kullanici", kod)
        self.assertIsNone(fn.REG["ETFS"].other("TST"))
        self.assertIsNone(fn.REG["FON"].other("TST"))
        self.assertIsNone(fn.REG["OMON"].other("tst hisseleri"))

    def test_endeks_evren_olarak_okunur(self):
        """XU030 YAB ve SPX SKOR endeksin üyelerini açar; hata sayılmaz."""
        self.assertIsNone(fn.REG["YAB"].other("IDX:XU030"))
        self.assertIsNone(fn.REG["SKOR"].other("W:SPX"))
        self.assertEqual(fn.REG["YAB"].other("W:SPX")["code"], "SPX")
        self.assertEqual(fn.REG["OMON"].other("W:SPX")["code"], "SPX")
        self.assertIsNone(fn.REG["KAP"].other("bilanço"))          # yazı ekranın kendi metnidir
        self.assertIsNone(fn.REG["EMT"].other("altın"))

    def test_opsiyonu_olmayan_hisse(self):
        """Opsiyonu ya da vadelisi olmayan yerli hissede o ekranlar önerilmez; hacim verisi inmediyse karar verilmez."""
        r = bist()
        with mock.patch.object(_yol, "_son", lambda: 20261224), mock.patch.object(_yol.opt, "option_unds", lambda d: {"BBB"}), mock.patch.object(_yol.opt, "futs", lambda u, d, x: {"BBB": [1]}.get(u, [])):
            _yol._yok.clear()
            self.assertTrue({"OMON", "VIOP"} <= set(_yol.yok(r)))
            _yol._yok.clear()
            self.assertFalse({"OMON", "VIOP"} & set(_yol.yok(bist("BBB"))))
        with mock.patch.object(_yol, "_son", lambda: 0):
            _yol._yok.clear()
            self.assertFalse({"OMON", "VIOP"} & set(_yol.yok(r)))

    def test_denetim_cokerse_ekran_gizlenmez(self):
        r = hisse("US", "TST")
        with mock.patch.dict(_yol.UYGUN, {"FA": lambda r: 1 / 0}):
            self.assertTrue(_yol.calisir(fn.REG["FA"], r))

    def test_bos_kalan_ekran_cikis_gosterir(self):
        """Türü uyan ama verisi olmayan sembolde ekranın kendi iletisinin yanında iki öneri durur."""
        r = hisse("US", "TST")
        with mock.patch.object(fn.REG["DVD"], "run", side_effect=fn.NoData("Kayıt yok")):
            _, x = self.yol("DVD", r["sym"])
        self.assertEqual((x["error"]["kind"], len(x["error"]["items"])), ("bos", 2))
        self.assertNotIn("DVD", [z["code"] for z in x["error"]["items"]])

    def test_taninmayan_sembol(self):
        y, x = self.yol("GP", "YOKBOYLE")
        self.assertEqual((y, x["error"]["kind"]), ({}, "kullanici"))


class Borsa(unittest.TestCase):
    """Seçili borsa sekmeden sekmeye taşınır."""

    def cmds(self, xs):
        return {x["code"]: x["cmd"] for x in xs}

    def test_tasinir(self):
        with mock.patch.object(_yol, "_borsa", lambda: "TR"):
            s, a = self.cmds(_yol.sekmeler("MOST", None, "US")), self.cmds(_yol.adimlar("MOST", None, "US"))
            self.assertEqual([s[k] for k in ("IMAP", "SEKT", "EQS", "TOP")], ["IMAP m=US", "SEKT m=US", "EQS ABD", "TOP m=US"])
            self.assertEqual((a["IMAP"], a["EQS"]), ("IMAP m=US", "EQS ABD"))
            self.assertNotIn("BIST", s)          # yalnız Borsa İstanbul'u gösteren ekran başka borsada sekme olmaz
            self.assertEqual(self.cmds(_yol.sekmeler("MOST", None, "TR"))["IMAP"], "IMAP")
            self.assertEqual(self.cmds(_yol.sekmeler("MOST", None, "W"))["EQS"], "EQS DÜNYA")
            self.assertEqual(self.cmds(_yol.sekmeler("MOST", None, "W"))["TOP"], "TOP")          # bütün dünya seçeneği olmayan ekran
        with mock.patch.object(_yol, "_borsa", lambda: "US"):          # varsayılan borsası ABD olan: aynı borsa yazılmaz, Türkiye yazılır
            self.assertEqual(self.cmds(_yol.sekmeler("MOST", None, "US"))["IMAP"], "IMAP")
            self.assertEqual(self.cmds(_yol.sekmeler("MOST", None, "TR"))["IMAP"], "IMAP m=TR")

    def test_her_borsanin_adi_taninir(self):
        for b in borsa.every():
            c = _yol._yer("EQS", b.id).strip()
            if c:
                self.assertEqual(borsa.named(c).id, b.id, c)

    def test_yabanci_kullanici(self):
        """Ülkesi Türkiye olmayanın haberleri dünya satırındadır; Türkiye'nin ekranları sona geçer."""
        with mock.patch.object(_yol, "_borsa", lambda: "US"):
            self.assertIn("WEI", KODLAR(_yol.sekmeler("N", None)))
            self.assertNotIn("GUN" if _yol._yerel("GUN") else "KAP", KODLAR(_yol.adimlar("N", None)))
            self.assertEqual(KODLAR(_yol.sekmeler("ECO", None))[-1] in _yol.TURKIYE, True)
            self.assertIn("ICR", KODLAR(_yol.sekmeler("KAP", None)))          # KAP'a bakan kendi isteğiyle Borsa İstanbul'dadır
        with mock.patch.object(_yol, "_borsa", lambda: "TR"):
            self.assertIn("KAP", KODLAR(_yol.sekmeler("N", None)))

    def test_ekranin_secimi_okunur(self):
        """Borsa denetimi olan ekranın yanıtında sekmeler o borsayı taşır; ETFS'teki “Pazar” borsa sayılmaz."""
        c = mock.Mock(r=None, odd=None, fn=fn.REG["MOST"], controls=[{"id": "m", "value": "DE"}], _s0="")
        with mock.patch.object(_yol, "_borsa", lambda: "TR"):
            self.assertIn("IMAP m=DE", [x["cmd"] for x in _yol.yol(c)["sekme"]])
            c.fn = fn.REG["ETFS"]
            self.assertFalse(any("m=" in x["cmd"] for x in _yol.yol(c)["sekme"]))


if __name__ == "__main__":
    unittest.main()

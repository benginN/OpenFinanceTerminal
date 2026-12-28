"""Yıllık raporda ne değişti: bölümlerin bulunması, cümlelerin eşlenmesi, konular, uyarı sözleri ve FARK ekranı. Belgeler uydurmadır."""
import json
import unittest
from unittest import mock

from bt import fn
from bt.core import db, errors, settings
from bt.core.db import mdb
from bt.core.errors import FetchError, Slow
from bt.fn import raporfark as F
from bt.model import edgar, inst
from bt.model import raporfark as R
from bt.sources import sec

db.init()
fn.load_all()

DOLGU = ["Our widget number %s is sold in several towns and its buyers may choose another maker of household goods." % x for x in ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen")]
ESKI = ["We buy steel from one supplier and a delay there could stop our factory.", "Our factory burned down in 2019 and could burn again.", "A pandemic could close our shops for months."] + DOLGU
YENI = ["We buy steel from two suppliers in Ohio and a delay there could stop our factory.", "Our factory burned down in 2024 and could burn again.", "Regulators may restrict how Zorbatron robots use artificial intelligence.",
        "Tariffs on steel imports have raised what we pay for Zorbatron parts.", "Customers may distrust artificial intelligence in the Zorbatron line."] + DOLGU
MDA = ["Net sales rose because we sold more widgets of type %s than a year ago, mostly in the southern region." % x for x in "abcdefghijklmnopq"]


def p(s, bold=False):
    return "<p>%s</p>" % ("<b>%s</b>" % s if bold else s)


def belge(risk, mda=MDA, toc=True, risk_bas="Item 1A. Risk Factors", son="Item 1B. Unresolved Staff Comments", ek="", baslik="Steel supply is a risk we carry every year."):
    ic = "".join('<tr><td><a href="#%s">%s</a></td><td>%d</td></tr>' % x for x in (("i1", "Item 1. Business", 3), ("i1a", "Item 1A. Risk Factors", 7), ("i1b", "Item 1B. Unresolved Staff Comments", 15), ("i7", "Item 7. Management&rsquo;s Discussion and Analysis", 20), ("i8", "Item 8. Financial Statements", 30)))
    say = lambda n: "<p>%d</p><p><a href='#ic'>Table of Contents</a></p>" % n
    return ("<html><head><title>10-K</title></head><body><div style='display:none'>gizli <p>saklı yazı</p></div>" + ("<div id='ic'></div><table>%s</table>" % ic if toc else "")
            + "<div id='i1'></div>" + p("Item 1. Business", True) + p("We make widgets. " * 400) + say(1) + "<div id='i1a'></div>" + p(risk_bas, True) + p(baslik, True) + "".join(p(x) for x in risk) + say(2)
            + "<div id='i1b'></div>" + p(son, True) + p("None.") + say(3) + "<div id='i7'></div>" + p("Item 7. Management&rsquo;s Discussion and Analysis of Financial Condition", True) + "".join(p(x) for x in mda)
            + "<table><tr><td>Net sales</td><td>12</td><td>13</td></tr></table><div id='i8'></div>" + p("Item 8. Financial Statements and Supplementary Data", True) + p(ek) + p("Notes to the accounts. " * 500) + "</body></html>").encode()


def liste(*rapor):
    s = lambda f: [f(x) for x in rapor]
    return {"name": "Deneme Inc.", "sic": "3571", "fiscalYearEnd": "1231", "category": "", "filings": {"files": [], "recent": {
        "accessionNumber": s(lambda x: "0000099999-%s-000001" % x[1][2:4]), "form": s(lambda x: x[0]), "filingDate": s(lambda x: x[1]), "reportDate": s(lambda x: "%d-12-31" % (int(x[1][:4]) - 1)), "acceptanceDateTime": s(lambda x: x[1] + "T10:00:00.000Z"),
        "items": s(lambda x: ""), "primaryDocument": s(lambda x: "d%s.htm" % x[1][:4]), "primaryDocDescription": s(lambda x: x[0]), "isXBRL": s(lambda x: 1), "size": s(lambda x: 9)}}}


def cumle(ps):
    return R.ayir([(False, R.cumleler(x)) for x in ps])


class Metin(unittest.TestCase):
    def oku(self, ham, ne=R.RISK, tur="10-K"):
        x = R.ayikla(ham)
        q = R.bolum(x, ne, tur)
        return R.paragraflar(x, q, ne) if q else None

    def test_bolum(self):
        """İçindekiler bağlantısıyla da, yalnız madde başlığıyla da aynı bölüm bulunur; sayfa numarası, sayfa başlığı ve sayı tablosu girmez."""
        for toc in (True, False):
            ps = self.oku(belge(ESKI, toc=toc))
            self.assertEqual([s for s, b in ps if not b], ESKI)
            self.assertEqual([s for s, b in ps if b], ["Steel supply is a risk we carry every year."])
            self.assertEqual([s for s, _ in self.oku(belge(ESKI, toc=toc), R.MDA)], MDA)

    def test_bolum_yok(self):
        self.assertIsNone(self.oku(b"<html><body><p>Nothing here.</p></body></html>"))
        v = R.coz(belge(["Not required for smaller reporting companies."]), "10-K")
        self.assertEqual((v[R.RISK], len(v[R.MDA]), "smaller reporting" in v["kisa"][R.RISK]), ([], len(MDA), True))

    def test_bozuk_html(self):
        """Kapanmayan etiket, iç içe tablo, sayfa düzeni için kurulmuş tablo: metin kaybolmaz."""
        x = R.ayikla(b"<div><p>Bir iki<p>uc <b>dort</b></div><table><tr><td><table><tr><td>a</td><td>b</td></tr></table></td><td>c</table>son")
        self.assertEqual([b.s for b in x.b], ["Bir iki", "uc dort", "a\tb", "c", "son"])
        uzun = " ".join("word%d" % i for i in range(40)) + "."
        ps = self.oku(belge(DOLGU).replace(b"</body>", b"").replace(("<p>%s</p>" % DOLGU[3]).encode(), ("<table><tr><td>&bull;</td><td>%s</td></tr></table><p>The rest of this line continues and</p><p>5</p><p>ends on the next page.</p>" % uzun).encode()))
        self.assertIn(("• " + uzun, False), ps)
        self.assertIn(("The rest of this line continues and ends on the next page.", False), ps)

    def test_cumleler(self):
        self.assertEqual(R.cumleler("The U.S. Department of Commerce and Acme Inc. agreed on No. 5. It ended (we think). “Done.” Yes"), ["The U.S. Department of Commerce and Acme Inc. agreed on No. 5.", "It ended (we think).", "“Done.”", "Yes"])

    def test_karsilastir(self):
        """Elle sayılan örnek: iki yılda 19 ve 21 cümle; 3'ü yeni, 1'i kalkmış, birinin yalnız yılı, birinin sözcükleri değişmiş."""
        q = lambda xs: [[0, [x]] for x in xs]
        d = R.karsilastir(q(YENI), q(ESKI))
        self.assertEqual((d["cumle"], d["yeni"], d["kalkan"], d["degisen"], d["sayi"]), ([19, 21], 3, 1, 1, 1))
        self.assertEqual((d["dy"][:6], d["de"][:4]), ([R.DEGISTI, R.SAYI, R.YENI, R.YENI, R.YENI, R.AYNI], [R.DEGISTI, R.SAYI, R.YENI, R.AYNI]))
        self.assertEqual(d["soz"], [sum(len(x.split()) for x in ESKI), sum(len(x.split()) for x in YENI)])
        self.assertEqual({k: (a, b) for k, a, b in d["konu"]}, {"yz": (0, 2), "gumruk": (0, 1), "salgin": (1, 0)})
        self.assertEqual(d["girdi"][0], ["Zorbatron", 3])                                       # hiçbir raporda geçmeyen ad en önde
        w = R.degisenler(q(YENI), q(ESKI), d)
        self.assertEqual([x for x in w[0]["p"] if x[0]], [[-1, "one supplier "], [1, "two suppliers in Ohio "]])
        self.assertEqual(R.parcalar("Floods and fires may hit us.", "Floods, storms and fires hit us often."), [[0, "Floods"], [1, ", storms "], [0, "and fires "], [-1, "may "], [0, "hit us "], [1, "often"], [0, "."]])
        self.assertEqual(R.parcalar("We may sell old cars here.", "We can sell new cars here."), [[0, "We "], [-1, "may sell old "], [1, "can sell new "], [0, "cars here."]])
        self.assertEqual(R.parcalar("Cash rose to $63.5 million, and a 20.1 charge too.", "Cash rose to $72.6 million."), [[0, "Cash rose to $"], [-1, "63.5 million, and a 20.1 charge too"], [1, "72.6 million"], [0, "."]])
        self.assertEqual(R.parcalar("The scope of the controls, if any.", "The scope, if any."), [[0, "The scope"], [-1, " of the controls"], [0, ", if any."]])
        ayni = R.karsilastir(q(ESKI), q(ESKI))
        self.assertEqual((ayni["yeni"], ayni["kalkan"], ayni["degisen"], ayni["girdi"], ayni["cikti"]), (0, 0, 0, [], []))

    def test_yer_degistiren_cumle(self):
        """Paragrafların sırası değişince hiçbir cümle yeni sayılmaz; eşleme sıraya bakmaz."""
        a, b = cumle(ESKI), cumle(ESKI[::-1])
        self.assertEqual(set(R.esle(a, b, R.agirlik(a, b)).d), {R.AYNI})

    def test_yazim_farki(self):
        """omni-channel ile omnichannel, U.S. ile US, çoğul ile tekil yeni söz değildir."""
        self.assertEqual([R.kok(x) for x in ("omni-channel", "u.s", "company's", "tariffs")], [R.kok(x) for x in ("omnichannel", "us", "company", "tariff")])
        a, b = cumle(["Omnichannel retail in the US grows quickly now.", "Omnichannel stores lead the US market today."]), cumle(["Nothing about omni-channel sales in the U.S. market."])
        self.assertNotIn("Omnichannel", [w for w, _ in R.sozler(a, [R.YENI] * 2, b)])

    def test_kartlar(self):
        ps = [[1, ["Steel supply is a risk."]], [0, ["Same text stays here.", "Robots may fail at night."]], [0, ["Nothing new in this one."]], [1, ["Robots are a new risk."]], [0, ["They may learn bad habits."]]]
        ks = R.kartlar(ps, [0, 0, 3, 0, 3, 3])
        self.assertEqual([(k["h"], k["hy"], k["c"], len(k["p"])) for k in ks], [("Steel supply is a risk.", 0, 1, 1), ("Robots are a new risk.", 2, 2, 1)])
        self.assertEqual(ks[0]["p"][0], [[0, "Same text stays here."], [3, "Robots may fail at night."]])
        ks = R.kartlar(ps, [0, 0, 3, 0, 3, 3], (), R.re.compile("nothing", R.re.I))
        self.assertEqual([x[2] for k in ks for q in k["p"] for x in q], [[[0, 7]]])              # süzgeç değişmemiş cümleyi de bulur
        self.assertEqual(R.kartlar(ps, [0, 0, 3, 0, 3, 3], (3,))[1]["hy"], 1)

    def test_uyari(self):
        """Kalıplar raporun tamamında aranır; denetçinin görev tanımı ve kapaktaki kutucuk sayılmaz."""
        v = R.coz(belge(ESKI, ek="There is substantial doubt about our ability to continue as a going concern. We assess the risk that a material weakness exists. Check mark for restatements that required a recovery analysis. See the 2025 restatement of the 2021 framework agreement and the amendment and restatement of our credit line."), "10-K")["uyari"]
        self.assertEqual({k: x[:2] for k, x in v.items() if x[0] + x[1]}, {"going concern": [0, 1], "substantial doubt": [0, 1]})
        self.assertTrue(v["going concern"][2].startswith("There is substantial doubt"))

    def test_uyari_cumlesi(self):
        """Uzun cümlenin yalnız sözün geçtiği yeri yazılır; formlardaki işaret kutusu atılır."""
        r = dict(R.UYARI)["restatement"]
        self.assertEqual(R._cevre("Bir şey. Any restatement is marked here. \u2610", r), "Any restatement is marked here.")
        self.assertEqual(R._cevre("The restatement \u2612 ends \u2610", r), "The restatement ends")
        c = R._cevre("Word " * 90 + "restatement " + "tail " * 90, r)
        self.assertTrue(c.startswith("… Word") and c.endswith("tail …") and 300 < len(c) < 350, c)

    def test_uyari_tablosu(self):
        """Önce ilk kez geçen; iki raporda aynı sayıda geçen kalıp soluk ve en altta."""
        t = F._uyari([["material weakness", 0, 1, 0, 1, "a"], ["investigation", 2, 3, 4, 4, "b"], ["restatement", 5, 5, 5, 6, "d"], ["going concern", 0, 0, 0, 2, "c"], ["subpoena", 1, 0, 0, 0, ""], ["delisting", 0, 0, 0, 0, ""]], "2024 raporu", "2025 raporu")
        duz = lambda x, k="v": x.get(k, "") if isinstance(x, dict) else x if k == "v" else ""
        ad = [(str(duz(r["w"])), duz(r["h"]), duz(r["w"], "c")) for r in t["rows"]]
        self.assertEqual(ad, [("going concern", "ilk kez", ""), ("investigation", "artmış", ""), ("subpoena", "artık yok", ""), ("restatement", "önceki raporda da var", "mute"), ("material weakness", "önceki raporda da var", "mute")])

    def test_olcu(self):
        self.assertEqual([R.cok(R.RISK, x) for x in (0.5, 6, 22)], ["az", "olagan", "cok"])
        for q in R.OLCU.values():
            self.assertEqual(list(q), sorted(q))


class Ekran(unittest.TestCase):
    def setUp(self):
        self.addCleanup(settings.set, "sec_ad", "")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE substr(k,1,4)='sec:'")
        self.addCleanup(mdb.ex, "DELETE FROM inst WHERE grp='ZSEC'")
        self.addCleanup(inst.clear)
        for sym, kind, code in (("US:ZSEC", "US", "ZSEC"), ("US:ZYOK", "US", "ZYOK")):
            mdb.ex("INSERT OR REPLACE INTO inst(sym,kind,code,name,ccy,grp,active,meta,fold) VALUES(?,?,?,?,'USD','ZSEC',1,'{}',?)", sym, kind, code, code + " Inc.", code.lower())
        inst.clear()
        self.addCleanup(edgar._cik.clear)
        edgar.numaralar().update({"ZSEC": 99999})
        self.belge = {"d2026.htm": belge(YENI, ek="There is substantial doubt about our future."), "d2025.htm": belge(ESKI)}
        self.liste = liste(("10-K", "2026-02-02"), ("10-K/A", "2025-05-02"), ("10-K", "2025-02-02"))
        for ad, f in (("dosyalar", lambda cik, ek="": self.liste), ("belge", lambda cik, no, ad, expect=None: self.belge[ad])):
            m = mock.patch.object(sec, ad, side_effect=f)
            setattr(self, "m_" + ad, m.start())
            self.addCleanup(m.stop)

    def ac(self, **p):
        r = fn.run("FARK", dict({"s": "US:ZSEC"}, **p))
        self.assertIsNone(r.get("error"), r.get("error"))
        return r

    def test_ekran(self):
        r = self.ac()
        s = json.dumps(r, ensure_ascii=False, default=str)
        self.assertIn("3 yeni cümle, 1 kalkan cümle", r["blocks"][0]["text"])
        for x in ("Zorbatron", "substantial doubt", "ilk kez", "al ya da sat işareti değildir", "000009999926000001/d2026.htm", "000009999925000001/d2025.htm"):
            self.assertIn(x, s)
        self.assertEqual(self.m_belge.call_count, 2)                    # her rapor bir kez iner; düzeltme (10-K/A) hiç inmez
        self.ac(b="mda")
        self.ac(ara="steel")
        self.assertEqual(self.m_belge.call_count, 2)

    def test_suzgec(self):
        r = self.ac(ara="Zorbatron")
        self.assertIn("“Zorbatron” 2024 raporunun bu bölümünde 0, 2025 raporunda 3 cümlede geçiyor", json.dumps(r, ensure_ascii=False, default=str))
        r = self.ac(konu="salgin")
        kart = [b["data"] for x in r["blocks"] if x["t"] == "row" for b in x["blocks"] if b["t"] == "custom"]
        self.assertEqual([len(k["kart"]) for k in kart], [0, 1])       # salgın bu yıl hiç geçmiyor, geçen yılki cümle çıkarılmış

    def test_bekleme_ve_ret(self):
        with mock.patch.object(R, "fark", side_effect=Slow()):
            self.assertIn("SEC'ten alınıyor", self.ac()["blocks"][0]["text"])
        with mock.patch.object(R, "fark", side_effect=FetchError(errors.BLOCKED, "403")):
            self.assertIn("form", [b["t"] for b in self.ac()["blocks"]])              # adres kutusu

    def test_veri_yoksa(self):
        self.assertIn("SEC", fn.run("FARK", {"s": "US:ZYOK"})["error"]["msg"])
        self.liste = liste(("10-K", "2026-02-02"))
        self.assertIn("iki yıllık rapor yok", fn.run("FARK", {"s": "US:ZSEC"})["error"]["msg"])

    def test_bolum_baska_belgede(self):
        self.belge["d2026.htm"] = belge(YENI, mda=["The information is in Exhibit 13 and is incorporated by reference."])
        s = json.dumps(self.ac(b="mda"), ensure_ascii=False, default=str)
        self.assertIn("başka bir belgeye göndermiş", s)
        self.assertIn("Exhibit 13", s)

    def test_banka(self):
        """Günde yüz bildirim veren bankada önceki raporun numarası mali kalemlerden, belgenin adı klasörden bulunur."""
        self.liste = liste(("10-K", "2026-02-02"))
        self.liste["filings"]["files"] = [{"name": "CIK0000099999-submissions-%03d.json" % i} for i in range(1, 6)]
        kalem = {"facts": {"us-gaap": {"Assets": {"units": {"USD": [{"accn": "0000099999-25-000001", "form": "10-K", "filed": "2025-02-02", "end": x} for x in ("2023-12-31", "2024-12-31")] + [{"accn": "0000099999-25-000007", "form": "10-Q", "filed": "2025-05-02", "end": "2025-03-31"}]}}}}}
        dizin = {"directory": {"item": [{"name": x, "size": y} for x, y in (("d2025ex13.htm", "999"), ("dnm-20241231.htm", "50"), ("R2.htm", "7"))]}}
        self.belge["dnm-20241231.htm"] = self.belge["d2025.htm"]
        with mock.patch.object(sec, "kalemler", return_value=kalem), mock.patch.object(sec, "al", return_value=mock.Mock(json=lambda: dizin)):
            r = self.ac()
        self.assertIn("3 yeni cümle, 1 kalkan cümle", r["blocks"][0]["text"])
        self.assertEqual([(x.no, x.donem) for x in R.raporlar(edgar.sirket("US:ZSEC"))], [("0000099999-26-000001", 20251231), ("0000099999-25-000001", 20241231)])

    def test_sayfa_siniri(self):
        ks = [{"h": "b%d" % i, "hy": 0, "p": [], "n": i, "c": 1} for i in range(F.SAYFA + 5)]
        d = F._liste("a", "b", ks, 1, "")["data"]
        self.assertEqual((len(d["kart"]), d["kart"][0]["h"], str(F.SAYFA + 5) in d["not"]), (F.SAYFA, "b64", True))


if __name__ == "__main__":
    unittest.main()

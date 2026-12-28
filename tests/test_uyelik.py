"""Dünya endekslerinin üyeleri: Vikipedi tablosunun okunması, dizine eşleme, ağırlık, katkı, aylık iş ve ekranlar. Örnekler elle yazılmış, sayılar uydurma; ağa çıkılmaz."""
from __future__ import annotations

import json
import random
import re
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import cache, errors, http
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.fn import _komut, endeks, piyasa
from bt.jobs import uyelik as isi
from bt.model import borsa, inst, market, uyelik, yurtdisi
from bt.model.uyelik import DEGER, FIYAT, SAYFA, Endeks
from bt.sources import vikipedi
from tests.sahte import Dunya, an, gunler, hisse, kot, seri

fn.load_all()

SIRKET = [("SAP.DE", "SAP SE"), ("SIE.DE", "Siemens AG"), ("ALV.DE", "Allianz SE"), ("VOW3.DE", "Volkswagen AG (Pref)"), ("DTE.DE", "Deutsche Telekom AG"), ("MUV2.DE", "Munchener Ruckversicherungs-Gesellschaft AG")]
BIR = """Giriş yazısı. Endeks 1 Temmuz 1988'de başladı.
== Üyeler ==
Stand: 7. November 2026
{| class="wikitable sortable" id="constituents"
! Name !! Symbol !! Branche !! Gewichtung
|-
| [[SAP|SAP SE]]<ref name="a">Dipnot | [[SIE]] {{x|y}}</ref> || SAP || rowspan="2" | Yazılım || 30,5 %
|-
| [[Siemens]]{{efn|başka | not}} || {{Xetra|SIE}} || 25,5 %
|-
| '''[[Allianz SE|Allianz]]''' || ALV || Sigorta || 20 %
|-
| style="white-space:nowrap" | [[Volkswagen AG|Volkswagen]] (Vz.) || VOW3 || colspan="1" | Otomotiv || 14 %
|-
| Deutsche Telekom || DTE
| Telekom || 10 %
|}
"""
# aynı üyeler: sütunlar başka sırada ve başka dilde, ağırlık yok, iki satırlık başlık, ara başlık
IKI = """== Composition ==
As of 1 October 2026:
{| class="wikitable"
! rowspan=2 | Industry !! colspan=2 | Listing !! rowspan=2 | Company
|-
! Prime symbol !! ISIN
|-
! colspan=4 | Teknoloji
|-
| Software || SAP.DE || DE0007164600 || [[SAP]]
|-
| Industrials || SIE.DE || DE0007236101 || [[Siemens AG]]
|-
! colspan=4 | Ötekiler
|-
| Insurance || ALV.DE || DE0008404005 || [[Allianz]]
|-
| Automobiles || VOW3.DE || DE0007664039 || [[Volkswagen]]
|-
| Telecom || DTE.DE || DE0005557508 || [[Deutsche Telekom]]
|}
"""


def tanim(**kw) -> Endeks:
    d = dict(id="DNM", name="Deneme 5", ms=("DE",), w="W:DAX", price=False, cap=0.0, lo=4, hi=6, lang="de", page="Deneme", alias=("deneme",))
    return Endeks(**dict(d, **kw))


def sayfa(metin: str, at: str = "2026-12-20T10:00:00Z") -> dict:
    return {"title": "Deneme", "rev": 7, "at": at, "text": metin}


class Taban(Dunya):
    def setUp(self):
        super().setUp()
        self.sil()
        self.addCleanup(self.sil)

    @staticmethod
    def sil():
        mdb.ex("DELETE FROM kv WHERE k LIKE 'uye:%' OR k IN ('uyelik.tur','dizin')")
        mdb.ex("DELETE FROM health WHERE src='wiki'")
        mdb.ex("DELETE FROM quarantine WHERE src='wiki'")
        for x in (uyelik._agir, uyelik._gen, uyelik._ikiz):
            x.clear()
        uyelik._mem = ((), {}, {})

    def dizin(self, sirket=SIRKET):
        for k, ad in sirket:
            hisse("DE", k, ad)

    def tur(self, ix, metin, **kw):
        with self.assertRaises(FetchError) as e:
            uyelik.read(ix, sayfa(metin, **kw))
        return e.exception.kind, e.exception.detail

    def liste(self, id: str, syms, **kw) -> Endeks:
        """Kayıtlı bir üye listesi varmış gibi"""
        cache.write("uye:" + id, dict({"s": list(syms), "w": {}, "won": 0, "on": 20261201, "miss": [], "n": len(syms), "lang": "en", "title": "Deneme", "rev": 1, "at": 20261201}, **kw))
        return uyelik.get(id)


def bist():
    inst.upsert([{"kind": "IDX", "code": c, "name": n, "ccy": "TRY", "grp": "BIST"} for c, n in (("X100C", "BIST 100 Sınırlı 25"), ("XU030", "BIST 30"), ("XU050", "BIST 50"), ("XU100", "BIST 100"))])


class Tablo(unittest.TestCase):
    """Wikitext'ten tabloya"""

    def test_birlesik_hucre_dipnot_sablon(self):
        t, = vikipedi.tables(BIR)
        self.assertEqual((t.id, t.sec, t.on, t.head), ("constituents", "Üyeler", 20261107, ["Name", "Symbol", "Branche", "Gewichtung"]))
        self.assertEqual([[vikipedi.words(x.raw)[:1] for x in r] for r in t.rows[:2]], [[["SAP SE"], ["SAP"], ["Yazılım"], ["30,5 %"]], [["Siemens"], ["SIE"], ["Yazılım"], ["25,5 %"]]])
        self.assertEqual([vikipedi.text(r[0].raw) for r in t.rows], ["SAP SE", "Siemens", "Allianz", "Volkswagen (Vz.)", "Deutsche Telekom"])
        self.assertEqual({len(r) for r in t.rows}, {4})

    def test_iki_satirlik_baslik_ve_ara_baslik(self):
        t, = vikipedi.tables(IKI)
        self.assertEqual((t.head, len(t.rows), t.on), (["Industry", "Listing Prime symbol", "Listing ISIN", "Company"], 5, 20261001))
        self.assertIn("Teknoloji", t.lead)

    def test_uzun_birlesik_hucre(self):
        t, = vikipedi.tables("{|\n! Sektör !! Kod\n|-\n| rowspan=3 | Enerji || A\n|-\n| B\n|-\n| C\n|-\n| Finans || D\n|}\n")
        self.assertEqual([[vikipedi.text(x.raw) for x in r] for r in t.rows], [["Enerji", "A"], ["Enerji", "B"], ["Enerji", "C"], ["Finans", "D"]])

    def test_yarim_yanit(self):
        """Yarıda kesilen sayfada kapanmamış tablo hiç okunmaz: eksik üyeli liste oluşmaz."""
        for k in range(BIR.index("{|") + 2, len(BIR) - 3, 7):
            self.assertEqual(vikipedi.tables(BIR[:k]), [], k)

    def test_madde_listesi(self):
        t, = vikipedi.tables("== Members ==\n* [[HSBC]] (5)\n* [[Tencent]] (700)\n")
        self.assertEqual([vikipedi.text(r[0].raw) for r in t.rows], ["HSBC (5)", "Tencent (700)"])

    def test_yan_yana_iki_liste(self):
        t, = vikipedi.tables("{|\n! Kod !! Ad !! Kod !! Ad\n|-\n| A || Bir || C || Üç\n|-\n| B || İki || ||\n|}\n")
        self.assertEqual((t.head, [[vikipedi.text(x.raw) for x in r] for r in t.rows]), (["Kod", "Ad"], [["A", "Bir"], ["B", "İki"], ["C", "Üç"]]))

    def test_tarihler(self):
        for s, bekle in (("Stand: 7. November 2026", [20261107]), ("as of September 21, 2026", [20260921]), ("au 3 juillet 2026", [20260703]), ("2026年9月11日時点", [20260911]), ("Mayıs yok, 2026-08", [20260800]), ("1 de septiembre de 2026", [20260901]),
                         ("31.12.2025", [20251231]), ("endeks 1000 puanla 1987 yılında", []), ("(2024)", []), ("2024", [20240000])):
            self.assertEqual(vikipedi.dates(s), bekle, s)

    def test_sayfa_istegi(self):
        """Birçok sayfa tek istekte; yarım gelen yanıt `continue` ile tamamlanır, yönlendirilen başlık istenen adıyla döner, olmayan sayfa None'dır."""
        soru = []
        rev = lambda t, x: {"title": t, "revisions": [{"revid": 5, "timestamp": "2026-12-01T00:00:00Z", "slots": {"main": {"content": x}}}]}
        yanit = [{"continue": {"rvcontinue": "z"}, "query": {"normalized": [{"from": "dax", "to": "Dax"}], "redirects": [{"from": "Dax", "to": "DAX"}], "pages": [rev("DAX", "bir"), {"title": "CAC 40"}]}},
                 {"query": {"pages": [rev("CAC 40", "iki"), {"title": "DAX"}, {"title": "Yok", "missing": True}]}}]

        def fetch(src, url, **kw):
            soru.append((src, url, kw["params"]))
            return http.Resp(200, {}, json.dumps(yanit[len(soru) - 1]).encode(), url, 1, "py")
        with mock.patch.object(vikipedi, "fetch", fetch):
            v = vikipedi.pages(["dax", "CAC 40", "Yok"], "de")
        self.assertEqual({k: x and x["text"] for k, x in v.items()}, {"dax": "bir", "CAC 40": "iki", "Yok": None})
        self.assertEqual([(s, u, p["titles"], p["maxlag"], p.get("rvcontinue")) for s, u, p in soru], [("wiki", "https://de.wikipedia.org/w/api.php", "dax|CAC 40|Yok", "5", None), ("wiki", "https://de.wikipedia.org/w/api.php", "dax|CAC 40|Yok", "5", "z")])
        h = http.HOSTS["de.wikipedia.org"]
        self.assertEqual((h.gap, h.ua, h is http.HOSTS.get("en.wikipedia.org", h)), (15, http.NEUTRAL, True))           # diller aynı sırada, istemci adı genel

    def test_mesgul_sunucu(self):
        for kod, tur in (("maxlag", errors.RATE), ("ratelimited", errors.RATE), ("badtitle", errors.CONTRACT)):
            y = http.Resp(200, {"retry-after": "7"}, b'{"error": {"code": "%s", "info": "bekle"}}' % kod.encode(), "", 1, "py")
            with mock.patch.object(vikipedi, "fetch", lambda *a, **k: y), self.assertRaises(FetchError) as e:
                vikipedi.pages(["DAX"])
            self.assertEqual((e.exception.kind, e.exception.retry_after), (tur, 7), kod)


class Esleme(Taban):
    """Tablodan hisse dizinine"""

    def test_sutun_sirasi_onemsiz(self):
        self.dizin()
        a, b = uyelik.read(tanim(), sayfa(BIR)), uyelik.read(tanim(), sayfa(IKI))
        self.assertEqual((a["s"], a["miss"], a["n"], a["on"]), (["INT:SAP.DE", "INT:SIE.DE", "INT:ALV.DE", "INT:VOW3.DE", "INT:DTE.DE"], [], 5, 20261107))
        self.assertEqual((sorted(b["s"]), b["on"], b["w"]), (sorted(a["s"]), 20261001, {}))
        self.assertEqual((a["w"], a["won"]), ({"INT:SAP.DE": 30.5, "INT:SIE.DE": 25.5, "INT:ALV.DE": 20, "INT:VOW3.DE": 14, "INT:DTE.DE": 10}, 20261107))

    def test_kod_yoksa_ad(self):
        """Kod sütunu hiç olmayan sayfada üyeler adla bulunur."""
        self.dizin()
        m = "{|\n! Company !! City\n" + "".join(f"|-\n| [[{ad}]] || Şehir\n" for ad in ("SAP", "Siemens", "Allianz", "Deutsche Telekom")) + "|}\n"
        self.assertEqual(uyelik.read(tanim(), sayfa(m))["s"], ["INT:SAP.DE", "INT:SIE.DE", "INT:ALV.DE", "INT:DTE.DE"])

    def test_kodla_ad_celisirse(self):
        """Kodu el değiştirmiş satır: yazan kod başka şirketindir, adı doğru şirketi gösterir."""
        self.dizin(SIRKET + [("XYZ.DE", "Bambaska Maden AG"), ("SHL.DE", "Siemens Healthineers AG")])
        m = BIR.replace("|| ALV ||", "|| XYZ ||")
        self.assertEqual(uyelik.read(tanim(), sayfa(m))["s"][2], "INT:ALV.DE")

    def test_dizinde_olmayan_uye(self):
        """Bulunamayan üye sayılır ve adı saklanır; oran %85'in altına inerse liste hiç yazılmaz."""
        self.dizin()
        ek = lambda n: BIR.replace("|}", "".join(f"|-\n| Bilinmeyen Firma {i} || QQ{i} || x || 0,1 %\n" for i in range(n)) + "|}")
        r = uyelik.read(tanim(hi=9), sayfa(ek(0).replace("|}", "|-\n| [[Münchener Rück|Munchener Ruckversicherungs]] || MUV2 || x || 0 %\n|-\n| Bilinmeyen || QQ1 || x || 0 %\n|}")))
        self.assertEqual((len(r["s"]), r["miss"], r["n"]), (6, ["QQ1 Bilinmeyen"], 7))
        tur, ileti = self.tur(tanim(hi=9), ek(2))
        self.assertEqual((tur, "7 üyenin yalnız 5 tanesi" in ileti), (errors.EMPTY, True))

    def test_bozuk_sayfa(self):
        self.dizin()
        for ad, m in (("boş", ""), ("tablosuz", "Bakımda"), ("yarım", BIR[:-6]), ("başka tablo", "{|\n! Yıl !! Puan\n" + "".join(f"|-\n| {y} || {y * 3}\n" for y in range(2000, 2005)) + "|}")):
            tur, ileti = self.tur(tanim(), m)
            self.assertEqual((tur, "4–6 üye aranıyor" in ileti), (errors.CONTRACT, True), ad)

    def test_uye_sayisi_beklenenin_disinda(self):
        self.dizin()
        self.assertEqual(self.tur(tanim(lo=6, hi=8), BIR)[0], errors.CONTRACT)
        self.assertEqual(self.tur(tanim(lo=2, hi=4), BIR)[0], errors.CONTRACT)

    def test_eski_liste(self):
        self.dizin()
        tur, ileti = self.tur(tanim(), BIR.replace("November 2026", "November 2023"))
        self.assertEqual((tur, "7 Kas 2023 tarihli" in ileti), (errors.EMPTY, True))
        self.assertEqual(uyelik.months(20261107), 1)
        self.assertEqual((uyelik.months(20260900), uyelik.months(20250000)), (3, 23))

    def test_kod_yazimlari(self):
        """Aynı hisse sayfadan sayfaya değişik yazılır."""
        hisse("US", "BRK.B", "Berkshire Hathaway Inc."), hisse("US", "AAPL", "Apple Inc."), hisse("GB", "BT-A.L", "BT Group"), hisse("GB", "BA.L", "BAE Systems"), hisse("SE", "VOLV-B.ST", "Volvo AB"), hisse("HK", "0005.HK", "HSBC Holdings")
        hisse("NL", "MT.AS", "ArcelorMittal"), hisse("FR", "AIR.PA", "Airbus SE")
        for m, yazilan, bekle in (("US", "BRK-B", "US:BRK.B"), ("US", "BRK/B", "US:BRK.B"), ("US", "NASDAQ: AAPL", "US:AAPL"), ("US", "AAPLX", None), ("GB", "BT.A", "INT:BT-A.L"), ("GB", "BA.", "INT:BA.L"), ("SE", "VOLV B", "INT:VOLV-B.ST"), ("HK", "5", "INT:0005.HK"),
                                  ("HK", "SEHK: 5", "INT:0005.HK"), ("FR", "AIR", "INT:AIR.PA"), ("FR", "MT.AS", "INT:MT.AS"), ("FR", "Software", None)):
            self.assertEqual(uyelik.Dizin((m,)).by_code(yazilan), bekle, (m, yazilan))

    def test_en_buyuk_on_tablosu(self):
        """Üye tablosunda ağırlık yok, sayfadaki küçük tabloda en büyüklerinki var (Nikkei): onlar alınır, tarihi kendi başlığındakidir."""
        ad = [(f"{6000 + i}.T", f"Sirket{chr(65 + i // 5)}{chr(65 + i % 5)} Corp") for i in range(20)]
        for k, a in ad:
            hisse("JP", k, a)
        uyeler = "== Üyeler ==\n2026年10月1日\n{|\n! Kod !! Ad\n" + "".join(f"|-\n| {k[:4]} || [[{a}]]\n" for k, a in ad) + "|}\n"
        ilk = "== Ağırlık ==\n{|\n! colspan=2 | 2026年9月11日\n|-\n! 銘柄 !! 構成比率\n" + "".join(f"|-\n| {a} || {12 - i}.5%\n" for i, (k, a) in enumerate(ad[:6])) + "|}\n"
        ix = tanim(ms=("JP",), lo=18, hi=22, price=True)
        r = uyelik.read(ix, sayfa(uyeler + ilk))
        self.assertEqual((len(r["s"]), r["on"], r["won"], list(r["w"].values())), (20, 20261001, 20260911, [12.5, 11.5, 10.5, 9.5, 8.5, 7.5]))
        self.assertEqual(uyelik.read(ix, sayfa(uyeler + ilk.replace("SirketAA", "Baska")))["w"], {})                 # listede olmayan şirket: tablo başka bir şeyin

    def test_kayit(self):
        """Giren ve çıkan görüldüğü günle saklanır; eldekine benzemeyen liste yazılmaz."""
        self.dizin()
        ix = uyelik.get("DAX")
        a = uyelik.read(tanim(), sayfa(BIR))
        self.assertEqual(uyelik.put(ix, a), "5 üye")
        self.saat.t += 60
        b = dict(a, s=a["s"][:4] + ["INT:MUV2.DE"], rev=8)
        self.assertEqual(uyelik.put(ix, b), "5 üye, 1 giren, 1 çıkan")
        self.assertEqual((uyelik.members("DAX"), uyelik.info("DAX")["chg"]), (b["s"], [[20261225, "INT:MUV2.DE", 1], [20261225, "INT:DTE.DE", 0]]))
        with self.assertRaises(FetchError) as e:
            uyelik.put(ix, dict(a, s=["INT:SAP.DE", "INT:X.DE", "INT:Y.DE", "INT:Z.DE"]))
        self.assertEqual((e.exception.kind, uyelik.members("DAX")), (errors.CONTRACT, b["s"]))
        self.assertEqual([x.id for x in uyelik.of("INT:MUV2.DE")], ["DAX"])
        self.assertEqual((uyelik.of("INT:DTE.DE"), uyelik.of("US:YOK")), ([], []))


class Tanim(Taban):
    """config/dunya_endeks.csv"""

    def test_satirlar(self):
        gor = {}
        for ix in uyelik.every():
            self.assertTrue(ix.ms and all(borsa.get(m) for m in ix.ms), ix.id)
            self.assertTrue(0 < ix.lo <= ix.hi and ix.page and ix.lang, ix.id)
            self.assertTrue(not ix.w or inst.get(ix.w), f"{ix.id}: {ix.w} dunya.csv'de yok")
            self.assertTrue(not ix.cap or ix.cap * ix.lo >= 105, f"{ix.id}: tavan üye sayısına göre küçük")
            self.assertTrue(re.fullmatch(r"[A-Z0-9]+", ix.id), ix.id)
            for a in {ix.id.lower(), *ix.alias}:
                self.assertEqual(gor.setdefault(a, ix.id), ix.id, a)                          # bir ad iki endeksi göstermez
        self.assertGreaterEqual(len(gor), 42)

    def test_adlar(self):
        for t, bekle in (("SP500", "SP500"), ("S&P 500", "SP500"), ("nasdaq-100", "NASDAQ100"), ("Nikkei", "NIKKEI225"), ("HANG SENG", "HANGSENG"), ("hang seng tech", "HSTECH"), ("W:DAX", "DAX"), ("Euro Stoxx 50", "EUROSTOXX50"), ("spx", "SP500"), ("THYAO", None), ("", None), ("&", None)):
            ix = uyelik.named(t)
            self.assertEqual(ix and ix.id, bekle, t)

    def test_komutlar(self):
        for t, bekle in (("IMOV SP500", ("IMOV", "W:SPX", "")), ("IMOV EURO STOXX 50", ("IMOV", "W:SX5E", "")), ("HANG SENG IMOV", ("IMOV", "W:HSI", "")), ("IMOV S&P 500", ("IMOV", "W:SPX", "")), ("SPX IMOV", ("IMOV", "W:SPX", "")),
                         ("EURO STOXX 50", ("DES", "W:SX5E", "")), ("MOST SP500", ("MOST", "", "SP500")), ("DAX IMAP", ("IMAP", "", "DAX")), ("EQS NASDAQ100 fk<20", ("EQS", "", "NASDAQ100 fk<20")),
                         ("MOST DAX hafta", ("MOST", "", "DAX hafta")), ("IMOV DAX hafta", ("IMOV", "W:DAX", "hafta")), ("DAX GP", ("GP", "W:DAX", "")), ("DAX/SPX", ("DES", "DAX/SPX", ""))):
            q = _komut.solve(t, "", False)
            self.assertEqual((q.get("fn"), q.get("s"), q.get("a")), bekle, t)

    def test_duz_soru(self):
        for t, bekle in (("S&P 500'de bugün en çok yükselenler", ("MOST", "", "SP500")), ("DAX'ı bugün ne oynattı?", ("IMOV", "W:DAX", "")), ("Nasdaq-100 içinde F/K'sı 20'nin altındakiler", ("EQS", "", "NASDAQ100 fk<20")),
                         ("sp500 temettü verimi 4'ün üstünde", ("EQS", "", "SP500 dy>4")), ("sp500 pddd<3", ("EQS", "", "SP500 pddd<3")), ("nikkei haritası", ("IMAP", "", "NIKKEI225")), ("euro stoxx 50 en çok düşenler", ("MOST", "", "EUROSTOXX50")),
                         ("nikkei hisse tarama", ("EQS", "", "NIKKEI225")), ("dax piyasa genişliği", ("BRD", "", "DAX")), ("dax hisseleri", ("DES", "W:DAX", "")), ("sensex'i ne oynattı", ("IMAP", "", "SENSEX")), ("sensex üyeleri", ("IMAP", "", "SENSEX")),
                         ("nikkei neden düştü", ("IMOV", "W:NKY", "")), ("s&p 500 en değerli şirketler", ("DES", "W:SPX", "")), ("dax'ın en büyük 10 hissesi", ("DES", "W:DAX", "")), ("dax en büyük düşüşler", (None, None, None)),
                         ("s&p 500 teknoloji hisseleri", ("EQS", "", 'SP500 sektor="Teknoloji"')), ("nasdaq'ta çip şirketleri", ("EQS", "", 'NASDAQ100 kol="Yarı iletken"')), ("nikkei f/k", ("EQS", "", "NIKKEI225")), ("dax temettü verimi", ("EQS", "", "DAX")),
                         ("nasdaq açık mı", ("MKT", "", "m=US")), ("dax rsi", ("TA", "W:DAX", "")), ("dax sektörleri", ("DES", "W:DAX", "")), ("dax sektör haritası", ("IMAP", "", "DAX")),
                         ("yükselenler almanya", ("MOST", "", "ALMANYA")), ("endeksi ne oynattı", ("IMOV", "", ""))):
            q = _komut.solve(t, "", False)
            self.assertEqual((q.get("fn"), q.get("s"), q.get("a")), bekle, t)

    def test_bist(self):
        """Aynı sözler BIST endeksleriyle. İki sözcüklü ad koda çevrilir (yoksa “IMAP BIST 30” sessizce BIST 100'ü açar); serbest metin alan ekrana yazılan söz olduğu gibi kalır."""
        bist()
        for t, bekle in (("bist 30", ("DES", "IDX:XU030", "")), ("BİST 100", ("DES", "IDX:XU100", "")), ("bist 100 grafik", ("GP", "IDX:XU100", "")), ("bist 100/usdtry", ("DES", "XU100/usdtry", "")), ("IMOV BIST 30", ("IMOV", "IDX:XU030", "")),
                         ("IMAP BIST 30", ("IMAP", "", "XU030")), ("MOST bist 50 hafta", ("MOST", "", "XU050 hafta")), ("bist 30 yükselenler", ("MOST", "", "XU030")), ("bist 30 genişlik", ("BRD", "", "XU030")), ("COMP bist 100 altın", ("COMP", "", "XU100 altın")),
                         ("bist 100'ü bugün ne oynattı?", ("IMOV", "IDX:XU100", "")), ("bist 100 neden düştü", ("IMOV", "IDX:XU100", "")), ("bist 30 hisseleri", ("DES", "IDX:XU030", "")), ("bist 100 sektörleri", ("BIST", "", "")),
                         ("bist 100 f/k 5 altındakiler", ("EQS", "", "endeks=XU100 & fk<5")), ("bist 30 fk<8", ("EQS", "", "endeks=XU030 & fk<8")), ("EQS XU030", ("EQS", "", "endeks=XU030")),
                         ("bist 100 f/k", ("EQS", "", "endeks=XU100")), ("bist 100 temettü", ("DVD", "", "XU100")), ("bist 100 açık mı", ("TOP", "", "")),
                         ("BIST", ("BIST", "", "")), ("BIST 1 ay", ("BIST", "", "1 ay")), ("bist 1000", ("BIST", "", "1000")), ("FON bist 30", ("FON", "", "bist 30")), ("HELP bist 100", ("HELP", "", "bist 100")), ("bist 100 yardım", ("HELP", "", "bist 100"))):
            q = _komut.solve(t, "", False)
            self.assertEqual((q.get("fn"), q.get("s"), q.get("a")), bekle, t)
        self.assertEqual({x["tag"] for x in _komut.suggest("bist 100 g")["items"][1:]}, {"XU100"})                         # yazarken önerilen ekranlar da o endeksin


class Agirlik(Taban):
    GUN = 20261223                                          # Frankfurt'ta son seans

    def uyeler(self, px, onceki=None, mcap=None, **kw):
        """AAA.DE, BBB.DE … fiyatları ve önceki kapanışlarıyla"""
        rs = []
        for i, p in enumerate(px):
            r = hisse("DE", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i] * 3 + ".DE", **kw)
            kot(r, p, (onceki or px)[i], ld=self.GUN, **({"mcap": mcap[i]} if mcap else {}))
            rs.append(r)
        return rs

    def test_tavan(self):
        """Tavan aşılmaz, toplam 100 kalır, tavana değmeyenlerin birbirine oranı korunur."""
        rnd = random.Random(5)
        for _ in range(300):
            n = rnd.randint(12, 60)
            w = {f"k{i}": rnd.paretovariate(1.0) for i in range(n)}
            top = rnd.choice((8.0, 10.0, 15.0, 24.0))
            if top * n < 105:
                continue
            v = uyelik._capped(w, top)
            self.assertAlmostEqual(sum(v.values()), 100, places=6)
            self.assertLessEqual(max(v.values()), top + 1e-6)
            bos = [k for k in w if v[k] < top - 1e-6]
            for a, b in zip(bos, bos[1:]):
                self.assertAlmostEqual(v[a] / v[b], w[a] / w[b], places=6)
        self.assertEqual(uyelik._capped({"a": 3, "b": 1}, 0), {"a": 75, "b": 25})
        self.assertEqual(uyelik._capped({"a": 3, "b": 1}, 15), {"a": 75, "b": 25})                  # iki hisselik listeye %15 tavan uygulanamaz

    def test_fiyat_agirlikli(self):
        """Dow: pay fiyattır, şirketin büyüklüğü değil."""
        for i, (p, o, m) in enumerate(((300, 294, 1e9), (100, 100, 5e12), (100, 104, 2e12))):
            kot(hisse("US", "ABC"[i] * 3), p, o, mcap=m)
        self.liste("DOW30", ["US:AAA", "US:BBB", "US:CCC"])
        a, m = uyelik.weights("DOW30"), uyelik.moves("DOW30")
        self.assertEqual((a.how, a.d, {k: round(v, 6) for k, v in a.w.items()}), (FIYAT, 20261224, {"AAA": 60, "BBB": 20, "CCC": 20}))
        self.yakin(m["calc"], (500 / 498 - 1) * 100)                                                  # fiyatların toplamı 498'den 500'e
        self.assertEqual([r["code"] for r in m["rows"]], ["AAA", "BBB", "CCC"])
        self.yakin(m["rows"][0]["pp"], 6 / 498 * 100)
        self.yakin(m["rows"][2]["pp"], -4 / 498 * 100)

    def test_deger_agirlikli_katki(self):
        """Katkıların toplamı, üyelerin toplam değerinin değişimidir; ağırlık dönem başındaki değerdir."""
        self.uyeler([110, 95, 50], [100, 100, 50], [600, 300, 100])
        self.liste("MDAX", ["INT:AAA.DE", "INT:BBB.DE", "INT:CCC.DE"])
        a, m = uyelik.weights("MDAX"), uyelik.moves("MDAX")
        self.assertEqual((a.how, a.miss, {k: round(v, 6) for k, v in a.w.items()}), (DEGER, 0, {"AAA.DE": 60, "BBB.DE": 30, "CCC.DE": 10}))
        once = 600 / 1.1 + 300 / 0.95 + 100
        self.yakin(m["calc"], (1000 / once - 1) * 100)
        self.yakin(m["rows"][0]["pp"], (600 - 600 / 1.1) / once * 100)
        self.assertEqual((m["rows"][-1]["code"], m["n"], m["miss"]), ("BBB.DE", 3, 0))

    def test_degeri_bilinmeyen_uye(self):
        """Piyasa değeri olmayan üye sıfır sayılmaz, sayısı söylenir. Hiçbirininki yoksa ağırlık yoktur."""
        rs = self.uyeler([10, 20, 30], mcap=[500, 300, 200])
        mdb.ex("UPDATE quotes SET extra=json_remove(extra,'$.mcap') WHERE sym=?", rs[2]["sym"])
        self.liste("MDAX", [r["sym"] for r in rs] + ["INT:YOK.DE"])
        a = uyelik.weights("MDAX")
        self.assertEqual(({k: round(v, 4) for k, v in a.w.items()}, a.miss), ({"AAA.DE": 62.5, "BBB.DE": 37.5}, 2))
        mdb.ex("UPDATE quotes SET extra=json_remove(extra,'$.mcap')")
        yurtdisi._snap.clear()
        uyelik._agir.clear()
        self.assertEqual((uyelik.weights("MDAX").w, uyelik.moves("MDAX")["calc"]), ({}, None))

    def test_iki_pay_grubu(self):
        """Kaynak şirketin toplam değerini iki pay grubuna da yazar; ağırlık ikiye bölünür."""
        for k, ad, m in (("GOOGL", "Alphabet Inc. (A)", 4e12), ("GOOG", "Alphabet Inc. (C)", 4e12), ("AAA", "Baska Inc.", 4e12)):
            kot(hisse("US", k, ad, sz=6), 100, 100, mcap=m)
        self.liste("SP400", ["US:GOOGL", "US:GOOG", "US:AAA"])
        self.assertEqual({k: round(v, 4) for k, v in uyelik.weights("SP400").w.items()}, {"GOOGL": 25, "GOOG": 25, "AAA": 50})

    def test_sayfadaki_agirlik_tasinir(self):
        """Sayfanın 7 Kasım'da yazdığı ağırlık, o günden bugüne hissenin endekse göre değişimiyle taşınır."""
        ds = gunler(self.GUN, 60)
        rs = self.uyeler([120, 50], mcap=[1, 1])
        for r, son in zip(rs, (120, 50)):
            seri(r, {d: 100.0 if d <= 20261110 else son for d in ds})
        i = inst.iid("W:DAX")
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,'x')", [(i, d, 1000.0 if d <= 20261110 else 1000 * (0.6 * 1.2 + 0.4 * 0.5)) for d in ds])
        self.liste("DAX", [r["sym"] for r in rs], w={rs[0]["sym"]: 60, rs[1]["sym"]: 40}, won=20261107)
        with mock.patch.object(uyelik, "track", lambda *a, **k: None):
            a = uyelik.weights("DAX")
        self.assertEqual(a.how, SAYFA)
        self.yakin(a.w["AAA.DE"], 60 * 1.2 / 0.92)
        self.yakin(a.w["BBB.DE"], 40 * 0.5 / 0.92)

    def test_gecmisi_inmemis_uyelerde_agirlik_yazildigi_gibi(self):
        """Ağırlığın çoğunu taşıyan üyenin geçmişi yoksa ötekilerin değişimiyle taşımak yanıltır."""
        ds = gunler(self.GUN, 60)
        rs = self.uyeler([120, 50, 200], mcap=[1, 1, 1])
        for r, son in zip(rs[1:], (50, 200)):
            seri(r, {d: 100.0 if d <= 20261110 else son for d in ds})
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,'x')", [(inst.iid("W:DAX"), d, 1000.0) for d in ds])
        self.liste("DAX", [r["sym"] for r in rs], w={r["sym"]: w for r, w in zip(rs, (60, 25, 15))}, won=20261107)
        with mock.patch.object(uyelik, "track", lambda *a, **k: None):
            self.assertEqual({k: round(v, 6) for k, v in uyelik.weights("DAX").w.items()}, {"AAA.DE": 60, "BBB.DE": 25, "CCC.DE": 15})

    def test_yalniz_en_buyuklerin_agirligi_yaziyorsa(self):
        """Nikkei: sayfada ilk onun ağırlığı var. Onlar fiyatlarının endekse göre değişimiyle taşınır, kalan pay ötekilere fiyatlarıyla dağılır."""
        ds, son = gunler(20261225, 60), {"1001.T": 120.0, "1002.T": 90.0, "1003.T": 300.0, "1004.T": 100.0}
        for k, px in son.items():
            r = hisse("JP", k)
            kot(r, px, px, ld=20261225)
            seri(r, {d: 100.0 if d <= 20261110 else px for d in ds})
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,'x')", [(inst.iid("W:NKY"), d, 1000.0 if d <= 20261110 else 1050.0) for d in ds])
        self.saat.kur("2026-12-25 22:00")
        ms = ["INT:" + k for k in son]
        self.liste("NIKKEI225", ms, w={ms[0]: 40, ms[1]: 30}, won=20261109)
        a = uyelik.weights("NIKKEI225")
        x, y = 40 * 1.2 / 1.05, 30 * 0.9 / 1.05
        self.assertEqual((a.how, a.d), (FIYAT, 20261225))
        for k, v in zip(son, (x, y, (100 - x - y) * 0.75, (100 - x - y) * 0.25)):
            self.yakin(a.w[k], v, k)

    def test_listeye_giremeyen_uye_sonuncuyu_gecemez(self):
        """Fiyatı en yüksek hisse ilk on listesinde yoksa payı listenin sonuncusundan küçüktür (endeks onu katsayıyla küçültüyor)."""
        px = [500, 400, 1000] + [100] * 11
        for i, p in enumerate(px):
            kot(hisse("JP", f"{1001 + i}.T"), p, p, ld=20261225)
        self.saat.kur("2026-12-25 22:00")
        ms = [f"INT:{1001 + i}.T" for i in range(14)]
        self.liste("NIKKEI225", ms, w={ms[0]: 30, ms[1]: 10})
        w = list(uyelik.weights("NIKKEI225").w.values())
        self.assertEqual([round(x, 6) for x in w], [30, 10, 10] + [round(50 / 11, 6)] * 11)

    def test_kapali_borsa(self):
        """Üyeleri iki borsada olan endekste o gün kapalı olan borsanın hisseleri değişmemiştir: dünkü değişimleri bugünün hesabına girmez."""
        self.saat.kur("2026-12-24 22:00")
        a, b = hisse("FR", "AAA.PA"), hisse("DE", "BBB.DE")
        kot(a, 102, 100, ld=20261224, mcap=500), kot(b, 210, 200, ld=20261223, mcap=500, fetched=an("2026-12-24 21:00"))
        self.liste("EUROSTOXX50", [a["sym"], b["sym"]])
        d, xs, eksik = uyelik.rows("EUROSTOXX50")
        self.assertEqual((d, round(xs["AAA.PA"]["pct"], 6), xs["BBB.DE"]["pct"], eksik), (20261224, 2, 0, 0))
        self.yakin(uyelik.moves("EUROSTOXX50")["calc"], (1000 / (500 / 1.02 + 500) - 1) * 100)
        kot(b, 210, 200, ld=20261223, mcap=500, fetched=an("2026-12-23 21:00"))                        # 24'ünde daha sorulmamış: kapalı mıydı bilinmez
        yurtdisi._snap.clear()
        self.assertIsNone(uyelik.rows("EUROSTOXX50")[1]["BBB.DE"]["pct"])

    def test_bir_gunluk_bozuk_kapanis(self):
        self.assertEqual(uyelik._calm([100, 101, 1, 102, 103]), [100, 101, None, 102, 103])
        self.assertEqual(uyelik._calm([100, 101, 200, 101, 100]), [100, 101, None, 101, 100])
        self.assertEqual(uyelik._calm([100, 101, 70, 71, 72]), [100, 101, 70, 71, 72])                # kalıcı düşüş gerçektir
        self.assertEqual(uyelik._calm([100, None, 70, 100]), [100, None, 70, 100])

    def test_sinav(self):
        """Üyelerin değeriyle birebir yürüyen endekste açıklanan pay %100, sapma sıfırdır; ilgisiz seride payı düşer."""
        rnd = random.Random(3)
        ds, P = gunler(self.GUN, 70), {}
        for k in range(4):
            x = [100.0]
            for _ in ds[1:]:
                x.append(x[-1] * (1 + rnd.gauss(0, 0.012)))
            P[k] = x
        rs = self.uyeler([P[k][-1] for k in range(4)], [P[k][-2] for k in range(4)], [P[k][-1] * (k + 1) for k in range(4)])
        for k, r in enumerate(rs):
            seri(r, dict(zip(ds, P[k])))
        i, top = inst.iid("W:MDAX"), [sum((k + 1) * P[k][j] for k in range(4)) for j in range(len(ds))]
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,'x')", list(zip([i] * len(ds), ds, top)))
        self.liste("MDAX", [r["sym"] for r in rs])
        t = uyelik.track("MDAX")
        self.assertEqual((len(t["d"]), t["d"][-1], round(t["ex"], 2), round(t["mae"], 3)), (60, self.GUN, 100, 0))
        for w, how in (([70, 10, 10, 10], DEGER), ([(k + 1) * P[k][-1] / top[-1] * 100 for k in range(4)], SAYFA)):                        # sayfada ağırlık da yazıyorsa hangisi endeksi daha iyi izliyorsa
            self.saat.t += 60
            self.liste("MDAX", [r["sym"] for r in rs], w={r["sym"]: x for r, x in zip(rs, w)}, rev=w[0])
            self.assertEqual(uyelik.weights("MDAX").how, how)
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,'x')", [(i, d, 100 + rnd.random() * 5) for d in ds])
        self.assertLess(uyelik.track("MDAX")["ex"], 30)


class Is(Taban):
    """Aylık iş: toplu istek, bekleme, kaldığı yerden sürme, bozuk sayfa"""

    def setUp(self):
        super().setUp()
        hisse("US", "AAPL")
        cache.write("dizin", 1)
        self.soru, self.hata, self.kotu, self.ctx = [], [], {}, mock.Mock()

        def pages(titles, lang="en"):
            self.soru.append((lang, list(titles)))
            if self.hata:
                e = self.hata.pop(0)
                if e:
                    raise e
            return {t: None if self.kotu.get(t) == "yok" else sayfa(t) for t in titles}

        def read(ix, p, D):
            if ix.page in self.kotu:
                raise FetchError(self.kotu[ix.page], f"{ix.name}: neden", source="Vikipedi")
            return {"s": ["US:" + ix.id], "w": {}, "won": 0, "on": 20261201, "miss": [], "n": 1, "lang": ix.lang, "title": "", "rev": 1, "at": 20261220}
        for p in (mock.patch.object(vikipedi, "pages", pages), mock.patch.object(uyelik, "read", read)):
            p.start()
            self.addCleanup(p.stop)
        self.hepsi = {ix.id for ix in uyelik.every()}

    def test_ilk_kurulum(self):
        out = isi.lists(self.ctx)
        self.assertEqual(out, f"{len(self.hepsi)} liste")
        self.assertEqual({ix.id for ix in uyelik.indexes()}, self.hepsi)
        self.assertLessEqual(len(self.soru), 15)                                                    # görevin sınırı 60 istek
        self.assertTrue(all(1 <= len(t) <= vikipedi.BATCH for _, t in self.soru))
        self.assertEqual(sorted((g, t) for g, ts in self.soru for t in ts), sorted((ix.lang, ix.page) for ix in uyelik.every()))
        self.assertEqual((mdb.val("SELECT fails FROM health WHERE src='wiki'"), self.ctx.sleep.called, self.ctx.again.called), (0, False, False))
        self.soru.clear()
        self.saat.kur("2026-12-25 22:00")
        self.assertEqual((isi.lists(self.ctx), self.soru), ("güncel", []))
        self.saat.kur("2027-01-24 22:00")                                                           # ayı doldu
        isi.lists(self.ctx)
        self.assertEqual(sum(len(t) for _, t in self.soru), len(self.hepsi))

    def test_dizin_bekler(self):
        mdb.ex("DELETE FROM kv WHERE k='dizin'")
        isi.lists(self.ctx)
        self.assertEqual((self.soru, self.ctx.again.call_args[0]), ([], (1800,)))

    def test_bir_kez_bekle_derse(self):
        """Söylediği süre + 5 saniye beklenir, aralık iki katına çıkar, aynı parti yeniden sorulur; iş bitince aralık eski haline döner."""
        ara = []
        self.ctx.sleep.side_effect = lambda s: ara.append((s, vikipedi._sira.gap))
        self.hata = [None, FetchError(errors.RATE, retry_after=53)]
        self.assertEqual(isi.lists(self.ctx), f"{len(self.hepsi)} liste")
        self.assertEqual((ara, vikipedi._sira.gap, self.soru[1], self.ctx.again.called), ([(58, 30)], 15, self.soru[2], False))

    def test_ikinci_kez_bekle_derse(self):
        """Kalanlar sonraya kalır, okunanlar durur, sonraki tur yalnız kalanları sorar."""
        self.hata = [None, FetchError(errors.RATE, retry_after=53), None, FetchError(errors.RATE, retry_after=53)]
        out = isi.lists(self.ctx)
        once = {ix.id for ix in uyelik.indexes()}
        self.assertEqual((len(once), self.ctx.again.call_args[0], vikipedi._sira.gap), (sum(len(t) for _, t in (self.soru[0], self.soru[1])), (21600,), 15))
        self.assertIn(f"{len(self.hepsi) - len(once)} liste sonraya kaldı", out)
        self.assertEqual(tuple(mdb.row("SELECT kind,fails FROM health WHERE src='wiki'").values()), (errors.RATE, 1))
        self.soru.clear()
        self.saat.kur("2026-12-25 04:00")
        self.assertEqual(isi.lists(self.ctx), f"{len(self.hepsi) - len(once)} liste")
        self.assertEqual(sum(len(t) for _, t in self.soru), len(self.hepsi) - len(once))

    def test_suresiz_ya_da_uzun_bekleme(self):
        """Ne kadar bekleneceğini söylemeyen ya da çok uzun söyleyen sunucuya bir istek daha gitmez."""
        for e, sonra in ((FetchError(errors.RATE), 21600), (FetchError(errors.RATE, retry_after=30000), 30005), (FetchError(errors.OPEN, retry_after=500), 21600)):
            self.sil()
            cache.write("dizin", 1)
            self.soru.clear()
            self.hata = [e]
            self.assertIn("0 liste", isi.lists(self.ctx))
            self.assertEqual((len(self.soru), self.ctx.again.call_args[0], self.ctx.sleep.called), (1, (sonra,), False))

    def test_kapali_kaynak_bozuk_sayilmaz(self):
        self.hata = [errors.Off("Vikipedi")]
        with self.assertRaises(errors.Off):
            isi.lists(self.ctx)
        self.assertIsNone(mdb.val("SELECT fails FROM health WHERE src='wiki'"))

    def test_bozuk_sayfa_eldekini_silmez(self):
        isi.lists(self.ctx)
        dax, cac, uk = uyelik.get("DAX"), uyelik.get("CAC40"), uyelik.get("FTSE100")
        self.kotu = {dax.page: errors.CONTRACT, cac.page: errors.EMPTY, uk.page: "yok"}
        self.saat.kur("2027-01-24 22:00")
        self.assertEqual(isi.lists(self.ctx), f"{len(self.hepsi) - 3} liste, 2 sayfa okunamadı, 1 endeksin sayfası eski ya da eksik")
        self.assertEqual([uyelik.members(x) for x in ("DAX", "CAC40", "FTSE100")], [["US:DAX"], ["US:CAC40"], ["US:FTSE100"]])
        k, msg = mdb.tuples("SELECT kind,msg FROM health WHERE src='wiki'")[0]
        self.assertEqual((k, "DAX: neden" in msg, "FTSE 100: en.wikipedia.org'da" in msg, "korunuyor" in msg, "CAC" in msg), (errors.CONTRACT, True, True, True, False))
        self.assertEqual({x for x, in mdb.tuples("SELECT key FROM quarantine WHERE src='wiki'")}, {"DAX", "FTSE100"})
        self.assertEqual((uyelik.why_not(dax), uyelik.why_not(cac)), ("neden", "neden"))
        self.kotu, self.soru = {}, []
        self.saat.kur("2027-02-01 22:00")                                                          # bozuk gelen bir hafta sonra yeniden denenir
        isi.lists(self.ctx)
        self.assertEqual({t for _, ts in self.soru for t in ts}, {dax.page, uk.page})
        self.assertEqual(mdb.val("SELECT fails FROM health WHERE src='wiki'"), 0)

    def test_eksik_uyeler_dizin_yenilenince(self):
        """Üyesi eksik kalan liste, şirket dizini yenilenince ay beklemeden yeniden okunur."""
        isi.lists(self.ctx)
        st = cache.read(uyelik.TUR)[0]
        st["STI"]["miss"] = 3
        cache.write(uyelik.TUR, st)
        self.soru.clear()
        self.saat.kur("2026-12-28 22:00")
        self.assertEqual(isi.lists(self.ctx), "güncel")
        cache.write("dizin", 1)
        self.saat.kur("2026-12-29 22:00")
        isi.lists(self.ctx)
        self.assertEqual(self.soru, [(uyelik.get("STI").lang, [uyelik.get("STI").page])])


class Ekran(Taban):
    """Üyeli bir endeksle ekranlar. 30 hisselik fiyat ağırlıklı endeks: sayılar elle bulunabilir."""

    def setUp(self):
        super().setUp()
        self.kod = [chr(65 + i // 26) + chr(65 + i % 26) + "X" for i in range(30)]
        self.px = {k: 100.0 + 10 * i for i, k in enumerate(self.kod)}
        self.pct = {k: (i % 7 - 3) * 0.8 for i, k in enumerate(self.kod)}
        for i, k in enumerate(self.kod):
            kot(hisse("US", k, f"Sirket {k} Inc.", sektor="Teknoloji" if i % 2 else "Finans"), self.px[k], self.px[k] / (1 + self.pct[k] / 100), mcap=1e9 * (i + 1), pe=5.0 + i, avg_vol=1e6, vol=2e6)
        for i in range(12):
            kot(hisse("US", f"D{chr(65 + i)}Z", sektor="Enerji"), 10, 9, mcap=5e8, pe=3.0)            # endekste olmayan hisseler
        kot(inst.need("W:DJI"), 45000.0, 44900.0, ccy="USD")
        ds = gunler(20261224, 300)
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,src) VALUES(?,?,?,?,?,?,'x')", [(inst.iid("W:DJI"), d, *[45000.0 - 100 * (d != ds[-1])] * 4) for d in ds])
        self.acilmis("US", "US:" + self.kod[0], 20261224)
        self.liste("DOW30", ["US:" + k for k in self.kod], miss=["QQQ Kayıp"], n=31)
        self.once = sum(self.px[k] / (1 + self.pct[k] / 100) for k in self.kod)
        self.deg = (sum(self.px.values()) / self.once - 1) * 100

    def acilmis(self, m, sym, d):
        """Borsanın ekranı daha önce açılmış: ilk indirme başlamaz."""
        mdb.ex("INSERT INTO wsnap(inst,m,d,data) VALUES(?,?,?,'{}')", inst.need(sym)["id"], m, d)

    def ac(self, f, **p):
        r = fn.run(f, {k: str(v) for k, v in p.items()})
        self.assertNotIn("error", r, (f, p, r.get("error")))
        duz = []

        def gez(bs):
            for b in bs:
                duz.append(b)
                gez(b.get("blocks") or [])
        gez(r["blocks"])
        return r, duz

    def kutu(self, bs):
        return {i["k"]: i["v"] for b in bs if b["t"] == "tiles" for i in b["items"]}

    def test_imov(self):
        r, bs = self.ac("IMOV", s="W:DJI")
        q, t = self.kutu(bs), next(b for b in bs if b["t"] == "table")
        self.yakin(q["Üyelerden hesaplanan"], self.deg)
        self.yakin(q["Endeks değişimi"], (45000 / 44900 - 1) * 100)
        self.assertEqual((q["Yükselen"], q["Düşen"], len(t["rows"])), (sum(v > 0 for v in self.pct.values()), sum(v < 0 for v in self.pct.values()), 30))
        self.yakin(sum(x["pt"] for x in t["rows"]), self.deg / 100 * 44900)                         # puan katkılarının toplamı endeksin hareketi
        k = max(self.kod, key=lambda k: self.px[k] - self.px[k] / (1 + self.pct[k] / 100))
        self.assertEqual((t["rows"][0]["code"]["v"], round(t["rows"][0]["pp"], 9)), (k, round((self.px[k] - self.px[k] / (1 + self.pct[k] / 100)) / self.once * 100, 9)))
        hs, sk = [b for b in bs if b["t"] == "bars"]
        self.assertEqual((len(hs["cats"]), hs["cmds"][0]), (24, f"US:{k} DES"))
        self.yakin(sum(sk["series"][0]["v"]), self.deg)                                              # sektörlerin katkısı da
        self.assertIn(("Vikipedi, CC BY-SA 4.0", "2026-12-01"), [(x["src"], x["as_of"]) for x in r["src"]])
        self.assertIn("QQQ Kayıp", t["note"])

    def test_endeksin_gercek_degisimi(self):
        """Üyelerin günü endeksin son fiyatının gününden eskiyse karşılaştırma o günün kapanışıyladır."""
        for d, (pct, once) in ((20261224, ((45000 / 44900 - 1) * 100, 44900)), (20261223, (0, 44900)), (20261225, (None, None))):
            a = uyelik.actual("DOW30", d)
            self.yakin(a[0], pct, d)
            self.yakin(a[1], once, d)

    def test_liste_yoksa_nedeni(self):
        self.sil()
        r = fn.run("IMOV", {"s": "W:DJI"})
        self.assertEqual((r["error"]["kind"], "üye listesi yok" in r["error"]["msg"], bool(r["error"]["hint"])), ("bos", True, True))
        cache.write(uyelik.TUR, {"DOW30": {"at": 1, "miss": 1, "msg": "Dow Jones 30: kaynaktaki liste 2021 tarihli"}})
        for f, p in (("IMOV", {"s": "W:DJI"}), ("MOST", {"a": "DOW30"}), ("IMAP", {"a": "DOW 30"}), ("BRD", {"a": "DOW30"}), ("EQS", {"a": "DOW30 fk<10"})):
            self.assertIn("2021 tarihli", fn.run(f, p)["error"]["hint"], f)
        _, bs = self.ac("DES", s="W:DJI")
        self.assertTrue(any(b["t"] == "note" and "2021 tarihli" in b["text"] for b in bs))
        r = fn.run("IMOV", {"s": "W:VIX"})                                                            # üyesi olmayan endeks
        self.assertIn("üye listesi yok", r["error"]["msg"])

    def test_des(self):
        _, bs = self.ac("DES", s="W:DJI")
        t = next(b for b in bs if b["t"] == "table" and "üyeleri" in b["title"])
        self.assertEqual(len(t["rows"]), 30)
        self.yakin(sum(x["w"] for x in t["rows"]), 100)
        self.yakin(sum(x["pt"] for x in t["rows"]), self.deg / 100 * 44900)
        self.assertEqual(self.kutu(bs)["Üye"], 30)

    def test_most_imap_eqs(self):
        """Evren endeksin üyeleridir: dışarıdaki, daha çok yükselmiş hisseler listeye girmez."""
        r, bs = self.ac("MOST", a="DOW30")
        c = {x["id"]: x["value"] for x in r["controls"]}
        self.assertEqual((c["m"], c["u"], r["sub"]), ("US", "DOW30", "Dow Jones 30"))
        yuk, dus = ([x["code"]["v"] for x in next(b for b in bs if b["t"] == "table" and b["title"] == t)["rows"]] for t in ("Yükselenler", "Düşenler"))
        self.assertEqual((set(yuk), set(dus)), ({k for k, x in self.pct.items() if x > 0}, {k for k, x in self.pct.items() if x < 0}))          # düşen yükselenlere, yükselen düşenlere karışmaz
        self.assertEqual((self.pct[yuk[0]], self.pct[dus[0]]), (max(self.pct.values()), min(self.pct.values())))
        r, bs = self.ac("IMAP", a="DOW30")
        self.assertEqual(({x["id"]: x["value"] for x in r["controls"]}["w"], len(bs[0]["items"])), ("iw", 30))
        self.yakin(sum(x["w"] for x in bs[0]["items"]), 100)
        for p in ({"a": "DOW30 fk<10"}, {"a": "fk<10 ve endeks=DOW30"}, {"m": "US", "q": "fk<10 & endeks=DOW30"}, {"m": "US", "u": "DOW30", "q": "fk<10"}):
            r, bs = self.ac("EQS", **p)
            t = next(b for b in bs if b["t"] == "table")
            self.assertEqual(({x["code"]["v"] for x in t["rows"]}, {x["id"]: x["value"] for x in r["controls"]}["m"]), (set(self.kod[:5]), "US"), p)          # F/K 5, 6, 7, 8, 9
        alt = next(x for x in next(b for b in bs if b["t"] == "tiles")["items"] if x["k"] == "Medyan F/K")
        self.assertEqual((alt["v"], alt["s"]), (7, "Dow Jones 30 19,5x"))                                             # F/K 5…34
        self.assertEqual([(c["label"], c.get("nm")) for c in t["cols"] if c["id"] in ("pct", "sector")], [("Sektör", True), ("Gün", None)])      # telefonda fiyat ve değişim ekrana sığsın

    def test_brd_bist(self):
        """BIST'te genişlik yalnız seçilen endeksin üyeleriyle; üye listesi yoksa boş ekran değil, nedeni."""
        ds = gunler(20261225, 300)
        P = SimpleNamespace(days=ds, C={k: [100 + g * i for i in range(299)] + [100 + g * 298 + s] for k, g, s in (("AAA", 1, 5), ("BBB", 1, 5), ("CCC", -0.2, -5), ("DDD", 0.1, 0))}, V={k: [1.0] * 300 for k in ("AAA", "BBB", "CCC", "DDD")})
        P.T = P.C
        bist()
        with mock.patch.object(market, "panel", lambda n: P), mock.patch.object(piyasa, "members", lambda u: {"AAA", "CCC", "YOK"} if u == "XU030" else set() if u else None):
            x = {}
            for a in ("", "BIST 30", "XU030"):
                r, bs = self.ac("BRD", a=a)
                q = self.kutu(bs)
                x[a] = ({c["id"]: c["value"] for c in r["controls"]}["u"], q["Yükselen / düşen"], round(q["200 gün ort. üstünde"]), next(b["title"] for b in bs if b["t"] == "line"))
            self.assertEqual(x, {"": ("", "2 / 1", 75, "BIST 100"), "BIST 30": ("XU030", "1 / 1", 50, "BIST 30"), "XU030": ("XU030", "1 / 1", 50, "BIST 30")})
            self.assertIn("BIST 100 üye listesi", fn.run("BRD", {"a": "XU100"})["error"]["msg"])

    def test_brd(self):
        """Genişlik üyelerle; son günün sayısı endeks sayfasındakiyle aynıdır. Temettü günü kapanış düşse de kotasyonun değişimi artı olabilir."""
        ds, rnd = gunler(20261224, 90), random.Random(4)
        for i, k in enumerate(self.kod):
            r, son = inst.need("US:" + k), self.px[k]
            v = [son * (1 + rnd.gauss(0, 0.02)) for _ in ds[:-2]] + [son / (1 + self.pct[k] / 100), son]
            if i == 4:                                                                                # 0,8 artı görünen hissenin kapanışı düşmüş
                v[-2] = son * 1.01
            seri(r, dict(zip(ds, v)))
        art, az = sum(x > 0 for x in self.pct.values()), sum(x < 0 for x in self.pct.values())
        P = uyelik.breadth("DOW30")
        self.assertEqual((P["n"], P["d"][-1], P["son"], (P["up"][-1], P["dn"][-1])), (30, 20261224, (art, az), (art - 1, az + 1)))
        _, bs = self.ac("BRD", a="DOW30")
        q = self.kutu(bs)
        self.yakin(q["Yükselenlerin payı"], 100 * art / (art + az))
        _, bs = self.ac("DES", s="W:DJI")
        self.assertEqual((q["Yükselen / düşen"], self.kutu(bs)["Yükselen / düşen"]), (f"{art} / {az}",) * 2)
        mdb.ex("DELETE FROM wser")
        uyelik._gen.clear()
        self.assertIn("daha inmedi", fn.run("BRD", {"a": "DOW30"})["error"]["msg"])

    def test_kodu_sayi_olan_borsa(self):
        """Kodu yalnız sayı olan hisse telefonda da adıyla görünür; çubukta kısa adı yazar."""
        for i in range(12):
            kot(hisse("JP", f"{7201 + i}.T", f"Tokyo Electron Makine {i} Co., Ltd."), 100 + i, 100, ld=20261225, mcap=1e9)
        self.saat.kur("2026-12-25 22:00")
        self.acilmis("JP", "INT:7201.T", 20261225)
        self.liste("NIKKEI225", [f"INT:{7201 + i}.T" for i in range(12)])
        ad = lambda bs: [next(c.get("nm") for c in b["cols"] if c["id"] == "name") for b in bs if b["t"] == "table"]
        _, bs = self.ac("MOST", a="NIKKEI")
        self.assertEqual(set(ad(bs)), {False})
        _, bs = self.ac("MOST", a="DOW30")
        self.assertEqual(set(ad(bs)), {None})
        _, bs = self.ac("IMOV", s="W:NKY")
        cats = [x for b in bs if b["t"] == "bars" for x in b["cats"] if x not in ("Diğer", "Sınıflanmamış")]
        self.assertIn("Tokyo Electron", cats)
        self.assertEqual((len(set(cats)), {x[:14] for x in cats}, set(ad(bs))), (len(cats), {"Tokyo Electron"}, {False}))          # adları benzeyen şirketler ayrı yazılır

    def test_mkt(self):
        with mock.patch.object(uyelik, "by_sym", lambda s: uyelik.get("DOW30") if s == "W:SPX" else None):
            _, bs = self.ac("MKT", m="US")
        b = next(b for b in bs if b["t"] == "bars" and "çekenler" in b["title"])
        self.assertEqual(len(b["cats"]), 12)

    def test_taninmayan_soz(self):
        r, _ = self.ac("MOST", a="DOW30 falanca")
        self.assertTrue(any("falanca" in x for x in r["warn"]))
        r, _ = self.ac("MOST", a="DOW30 hafta")
        self.assertFalse(any("yok sayıldı" in x for x in r["warn"]))

    def test_uclar(self):
        mk = lambda *v: [{"pp": x} for x in sorted(v, reverse=True)]
        self.assertEqual([x["pp"] for x in endeks._uclar(mk(5, 4, 3, 2, 1, -1, -2, -3), 2)], [5, 4, -2, -3])
        self.assertEqual([x["pp"] for x in endeks._uclar(mk(5, 4, 3, 2, 1, -1), 2)], [5, 4, 3, -1])          # tek düşen: yerini yükselenler doldurur
        self.assertEqual([x["pp"] for x in endeks._uclar(mk(-1, -2, -3, 0), 2)], [-1, -2, -3])
        self.assertEqual(endeks._uclar([], 3), [])


if __name__ == "__main__":
    unittest.main()

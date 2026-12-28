"""Borsa seçimi ve borsa seçilebilen ekranlar: MOST ALMANYA, IMAP TOKYO, EQS ALMANYA fk<10, BORS, MKT, BRD, TOP. Fiyatlar uydurma, beklenen sayılar elle hesaplanmış."""
from __future__ import annotations

import json
import threading
import unittest
from unittest import mock

from bt import fn
from bt.core import cache, settings, tr
from bt.core.db import mdb, udb
from bt.core.errors import FetchError, NoData, UserError
from bt.fn import _gez, _pazar as P
from bt.jobs import alerts as al
from bt.model import bars, borsa, dunya as D, evren, inst, metrics, screen, yurtdisi as Y
from tests.sahte import Dunya, an, gunler, hisse, kot, seri

fn.load_all()

# kod, ad, sınıf, fiyat, önceki, piyasa değeri (milyar, kendi parası), F/K, ROE, sektör, sanayi kolu
ALMANYA = [("SAP.DE", "SAP SE", 6, 210.0, 200.0, 250, 30.0, 15.0, "Teknoloji", "Yazılım"), ("IFX.DE", "Infineon Technologies AG", 5, 38.0, 40.0, 50, 20.0, 10.0, "Teknoloji", "Yarı iletken"),
           ("DTE.DE", "Deutsche Telekom AG", 6, 30.0, 30.0, 150, 8.0, 25.0, "İletişim", "Telekom"), ("DBK.DE", "Deutsche Bank AG", 5, 22.0, 20.0, 45, 6.0, 9.0, "Finans", "Banka"),
           ("VOW3.DE", "Volkswagen AG", 5, 94.0, 100.0, 48, 4.0, 7.0, "Döngüsel tüketim", "Otomobil"), ("KUC.DE", "Küçük Şirket AG", 2, 1.2, 1.0, 0.05, None, None, None, None)]
JAPONYA = [("7203.T", "Toyota Motor Corporation", 6, 3540.0, 3500.0, 51600, 9.0, 12.0, "Döngüsel tüketim", "Otomobil"), ("6758.T", "Sony Group Corporation", 6, 3300.0, 3400.0, 20000, 18.0, 14.0, "Döngüsel tüketim", "Dayanıklı ev eşyası"),
           ("9984.T", "SoftBank Group Corp.", 6, 9000.0, 8800.0, 13000, 25.0, 6.0, "İletişim", "Mobil telekom")]
ABD = [("AAPL", "Apple Inc.", 6, 250.0, 245.0, 3700, 35.0, 150.0, "Teknoloji", "Bilgisayar ve donanım"), ("JPM", "JPMorgan Chase & Co.", 6, 240.0, 250.0, 680, 13.0, 16.0, "Finans", "Banka")]
KUR = {"EURUSD": 1.2, "USDJPY": 150.0, "USDTRY": 40.0, "GBPUSD": 1.5}


def bul(x, tur):
    """Ekrandaki bütün bloklar, iç içe olanlar dahil, sırasıyla."""
    if isinstance(x, dict):
        if x.get("t") == tur:
            yield x
        for v in x.values():
            yield from bul(v, tur)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from bul(v, tur)


def v(x):
    return x["v"] if isinstance(x, dict) and "v" in x else x


class Ekran(Dunya):
    def setUp(self):
        super().setUp()
        D._mem.clear()
        inst.upsert([{"kind": "EQ", "code": "DNM", "name": "Deneme Sanayi", "ccy": "TRY", "sector": "Metal"}])
        self.addCleanup(self.sil)
        for k, x in KUR.items():
            kot(inst.need("FX:" + k), x, x)

    def sil(self):
        udb.ex("DELETE FROM kv WHERE k IN ('set.pazar','set.borsalar')")
        mdb.ex("DELETE FROM inst WHERE kind='EQ'")
        inst.clear()
        D._mem.clear()

    def kur_borsa(self, m, satirlar, wq=True):
        for kod, ad, sz, px, prev, md, fk, roe, sk, ind in satirlar:
            r = hisse(m, kod, ad, sz=sz, sektor=sk, **({"ind": ind} if ind else {}))
            kot(r, px, prev, vol=1e6 * sz, **{k: x for k, x in (("mcap", md * 1e9), ("pe", fk), ("roe", roe), ("avg_vol", 5e5 * sz)) if x})
            mdb.ex("INSERT INTO wsnap(inst,m,d,data) VALUES(?,?,20261224,?)", r["id"], m, json.dumps({"c": px, "w1": sz * 1.0, "ytd": -sz * 2.0, "sma200": px - prev, "hi_c": px if px > prev else px * 2, "lo_c": px if px < prev else px / 2, "rsi": 50.0}))
        if wq:
            mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "wq:" + m, self.saat.t - 600)
        Y.touch(m)

    def ac(self, kod, a="", hata=False, **p):
        """Ekranı komut satırından açılmış gibi çalıştırır."""
        r = fn.run(kod, dict(p, **({"a": a} if a else {})))
        self.assertEqual("error" in r, hata, r.get("error"))
        self.assertEqual(_gez.problems(r), [])
        return r

    def tablo(self, r, ad):
        t = [b for b in bul(r["blocks"], "table") if b["title"].startswith(ad)]
        self.assertEqual(len(t), 1, (ad, [b["title"] for b in bul(r["blocks"], "table")]))
        return t[0]["rows"]

    def kodlar(self, r, ad):
        return [v(x["code"]) for x in self.tablo(r, ad)]

    def denetim(self, r, k):
        return next(x["value"] for x in r["controls"] if x["id"] == k)

    def kutu(self, r, ad):
        return next(x for b in bul(r["blocks"], "tiles") for x in b["items"] if x["k"] == ad)


class Secim(Ekran):
    """pick: komutta borsanın nasıl yazıldığı"""

    def sec(self, a="", world=False, default="", **p):
        c = fn.Ctx(fn.lookup("MOST"), dict(p, **({"a": a} if a else {})))
        return P.pick(c, default, world).id, c.args

    def test_adlar(self):
        for a, m, kalan in (("ALMANYA", "DE", []), ("almanya", "DE", []), ("TOKYO", "JP", []), ("GÜNEY KORE", "KR", []), ("güney kore ytd", "KR", ["ytd"]), ("ytd GÜNEY KORE hacim", "KR", ["ytd", "hacim"]), ("DE", "DE", []), ("m=JP", "JP", []), ("m=jp", "JP", []),
                            ("m=japonya", "JP", []), ("", "TR", []), ("ytd", "TR", ["ytd"]), ("m=YOK", "TR", []), ("ALMANYA TOKYO", "DE", ["TOKYO"]), ("fk<10", "TR", ["fk<10"])):
            self.assertEqual(self.sec(a), (m, kalan), a)
        self.assertEqual(self.sec("TOKYO ytd", m="DE"), ("DE", ["ytd"]))                 # denetimden seçilen, komutta yazılanı ezer; yazılan da tanınmayan söz sayılmaz
        self.assertEqual([self.sec(a, world=True, m="US") for a in ("DÜNYA ytd", "GÜNEY KORE", "DAX")], [("US", ["ytd"]), ("US", []), ("US", [])])

    def test_butun_dunya(self):
        for a in ("DÜNYA", "dünya", "WORLD", "m=W", "m=w"):
            self.assertEqual(self.sec(a, world=True)[0], "W", a)
            self.assertEqual(self.sec(a)[0], "TR", a)                                     # bütün dünya her ekranda yoktur

    def test_varsayilan(self):
        settings.set("pazar", "JP")
        self.assertEqual((self.sec()[0], self.sec(default="US")[0], self.sec("ALMANYA")[0]), ("JP", "US", "DE"))
        inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100"}])
        self.assertEqual((self.sec("XU100"), self.sec("XU100 ABD")[0]), (("TR", ["XU100"]), "US"))          # BIST endeksi yazılınca açılış borsası beklenmez
        for eski in ('"YOK"', '"JP,DE"', "7", "null", "{"):                              # bozuk ya da listeden çıkmış borsa her ekranı kapatmamalı
            udb.ex("INSERT OR REPLACE INTO kv(k,v,at) VALUES('set.pazar',?,0)", eski)
            self.assertEqual(self.sec()[0], "TR", eski)

    def test_liste(self):
        settings.set("borsalar", "JP, de, yok, TR")
        x = P.options()
        self.assertEqual(([a for a, _ in x[:4]], len(x), len({a for a, _ in x})), (["TR", "JP", "DE", "US"] if x[3][0] == "US" else ["TR", "JP", "DE", x[3][0]], len(borsa.every()), len(borsa.every())))
        adlar = [b for _, b in x[3:]]
        self.assertEqual(adlar, sorted(adlar, key=tr.fold))

    def test_secenekler_borsa_adiyla_karismaz(self):
        """Bir denetimin seçeneği aynı zamanda borsa adıysa komutta yazılınca ekran başka borsaya geçerdi."""
        self.kur_borsa("DE", ALMANYA)
        self.kur_borsa("US", ABD)
        for kod in ("MOST", "IMAP", "BRD", "TOP", "MKT", "EQS"):
            r = fn.run(kod, {"m": "DE"})
            for k in r["controls"]:
                for deger, ad in k.get("options") or [] if k["id"] != "m" else []:
                    self.assertIsNone(borsa.named(deger) if deger else None, (kod, k["id"], deger))
                    self.assertIsNone(borsa.named(ad), (kod, k["id"], ad))


class Pazar(Ekran):
    def al(self, m, saat=None):
        if saat:
            self.saat.kur(saat)
        c = fn.Ctx(fn.lookup("MOST"), {"m": m})
        return P.pazar(c, world=True), c.sources[-1]

    def test_kaynak_ve_tazelik(self):
        self.kur_borsa("DE", ALMANYA)
        self.kur_borsa("JP", JAPONYA)
        p, s = self.al("DE")
        self.assertEqual((s["src"], s["as_of"], s["status"], s["note"], p.day, len(p.sn), p.pre, p.ccy, p.tr, p.world), ("CNBC, Yahoo", "2026-12-24", "eod", "", 20261224, 6, "INT:", "€", False, False))
        with mock.patch.object(Y, "live", return_value=5) as canli:                       # seans açık: bir kez yenilenir, on beş dakika içinde yinelenmez
            p, s = self.al("DE", "2026-12-28 10:00")
            self.al("DE")
        self.assertEqual((s["as_of"], s["status"], s["note"]), ("2026-12-24", "eod", ""))       # yenisi gelene kadar (tatilde bütün gün) eldeki, son kapanıştır
        self.assertEqual(canli.call_count, 1)
        for x in ALMANYA:
            kot(inst.need("INT:" + x[0]), x[3], x[4], ld=20261228, ts=an("2026-12-28 09:55"), fetched=an("2026-12-28 09:58"))
        Y.touch("DE")
        s = self.al("DE")[1]
        self.assertEqual((s["as_of"], s["status"], s["note"]), ("2026-12-28", "delayed", "Fiyatlar en az 15 dakika gecikmeli"))
        self.assertEqual(self.al("DE", "2026-12-29 07:00")[1]["status"], "eod")
        self.assertEqual(self.al("DE", "2026-12-29 22:00")[1]["status"], "stale")          # beş gündür kapanış alınmamış
        self.kur_borsa("DK", [("NOVO-B.CO", "Novo Nordisk A/S", 6, 400.0, 410.0, 1300, 14.0, 70.0, "Sağlık", "İlaç")])
        self.kur_borsa("PH", [("SM.PS", "SM Investments Corporation", 5, 800.0, 790.0, 960, 11.0, 13.0, "Sanayi", "Holding")])
        self.assertEqual([self.al(m)[1]["src"] for m in ("DK", "PH")], ["Yahoo", "CNBC"])

    def test_adlar(self):
        self.kur_borsa("DE", ALMANYA)
        self.kur_borsa("JP", JAPONYA)
        self.kur_borsa("US", ABD)
        p = self.al("JP")[0]
        self.assertEqual((p.label("7203.T"), p.sym("7203.T"), p.name("7203.T"), p.name("YOK.T"), p.code("7203.T"), p.ccy), ("Toyota Motor", "INT:7203.T", "Toyota Motor Corporation", "YOK.T", "7203.T", "¥"))      # sayı olan kodun yerine ad
        self.assertEqual(self.al("DE")[0].label("VOW3.DE"), "VOW3")
        self.assertEqual((self.al("US")[0].label("AAPL"), self.al("US")[0].sym("AAPL")), ("AAPL", "US:AAPL"))
        p = self.al("W")[0]
        self.assertEqual((p.label("INT:7203.T"), p.label("INT:SAP.DE"), p.label("US:JPM"), p.sym("INT:SAP.DE"), p.code("INT:SAP.DE"), p.px_ccy("INT:SAP.DE"), p.px_ccy("INT:7203.T"), p.ccy), ("Toyota Motor", "SAP", "JPM", "INT:SAP.DE", "SAP.DE", "€", "¥", "$"))

    def test_kisa_ad(self):
        for a, b in (("Taiwan Semiconductor Manufacturing Co.", "TSMC"), ("The Coca-Cola Company", "Coca-Cola"), ("Sony Group Corporation", "Sony"), ("X", "X"), ("Foxconn Industrial Internet Co., Ltd.", "Foxconn Indu."), ("Tokyo Electron Ltd.", "Tokyo Electron"),
                     ("Saudi Arabian Oil Company", "Aramco"), ("Saudi Arabian Mining Company (Ma'aden)", "Ma'aden"), ("Bank of Communications Co.", "Bank of Comm."), ("Midea Group Co Ltd-h", "Midea"), ("Samsung Electro-Mechanics Co.", "Samsung Electro"), ("Seven & i Holdings Co.,Ltd.", "Seven & i"),
                     ("Agricultural Bank of China Ltd.", "Agricultural Bank"), ("SK hynix Inc.", "SK hynix")):
            self.assertEqual(P.short(a)[0], b, a)

    def test_haritada_iki_sirket_ayni_adi_tasimaz(self):
        ad = {"8306.T": "Mitsubishi UFJ Financial Group, Inc.", "8058.T": "Mitsubishi Corp.", "7011.T": "Mitsubishi Heavy Industries Ltd.", "6503.T": "Mitsubishi Electric Corp.", "9984.T": "SoftBank Group Corp.", "9434.T": "SoftBank Corp.", "285A.T": "Kioxia Holdings Corp."}
        p = P.Pazar(borsa.need("JP"), 0, {k: {"name": v} for k, v in ad.items()}, "INT:")
        self.assertEqual(list(p.labels(ad).values()), ["Mitsubishi UFJ", "Mitsubishi", "Mitsubishi Heavy", "Mitsubishi Electric", "SoftBank", "SoftBank Corp.", "Kioxia"])
        iki = {"INT:002594.SZ": "BYD Co.", "INT:1211.HK": "BYD Co.", "US:BP": "BP plc", "INT:BP.L": "BP p.l.c.", "INT:1U1.DE": "1&1 AG"}
        self.assertEqual(list(P.Pazar(P.DUNYA, 0, {k: {"name": v} for k, v in iki.items()}, "").labels(iki).values()), ["BYD", "BYD HK", "BP", "BP.L", "1U1"])

    def test_yuvarlak_tutar(self):
        for x, y in ((151234567890, "150mr"), (2e9 / 1.2, "1,5mr"), (10e9 / 1.2, "8,5mr"), (3e11, "300mr"), (1.5e12, "1,5tn"), (999, "999"), (66e9, "65mr"), (2.6e6, "2,5mn")):
            self.assertEqual(P.yuvarla(x), y, x)
        self.assertEqual(screen.Universe({"A": {"mcap": 2e11}, "B": {"mcap": 1e11}}, {}, {}).run("mcap>" + P.yuvarla(151234567890))[0], ["A"])          # yazılan tutar tarama dilinde okunur

    def test_yeterince_buyukler(self):
        sn = lambda *n: {f"{s}-{i}": {"sz": s} for s, k in zip((6, 5, 4, 3, 2, 1), n) for i in range(k)}
        say = lambda *n: len(P.big_enough(P.Pazar(borsa.need("DE"), 0, sn(*n), "INT:")))
        self.assertEqual([say(20, 20, 20, 50, 50, 9), say(20, 20, 19, 1, 50, 9), say(0, 0, 5, 50, 5, 9), say(1, 1, 1, 1, 1, 1), say(0, 0, 0, 0, 0, 0)], [60, 60, 60, 6, 0])
        bist = {"A": {"val20": 3e7}, "B": {"val20": 1e7}, "C": {}}
        self.assertEqual(list(P.big_enough(P.Pazar(borsa.need("TR"), 0, bist, "EQ:"))), ["A"])

    def test_alanlar(self):
        self.kur_borsa("DE", ALMANYA)
        f = P.fields(self.al("DE")[0])
        self.assertTrue({"px", "pct", "mcap", "fk", "roe", "w1", "ytd"} <= f, f)
        self.assertFalse({"pddd", "beta", "score", "f"} & f, f)                            # kaynakta olmayan ölçüt taramada önerilmez
        self.assertTrue(set(metrics.CAT) - f)

    def test_verisi_olmayan_borsa(self):
        self.assertIn("şirket listesi daha inmedi", self.ac("MKT", "ESTONYA", hata=True)["error"]["msg"])
        hisse("EE", "TAL1T.TL", "Tallink")
        with mock.patch.object(P, "_first", return_value=False):
            r = self.ac("MKT", "ESTONYA", hata=True)
        self.assertEqual((r["error"]["kind"], "ilk kez iniyor" in r["error"]["msg"]), ("bos", True))
        with self.assertRaises(NoData):
            self.al("W")

    def test_ilk_acilis(self):
        """Hiç açılmamış borsa ekrandan açılınca fiyatları iner, sonra büyüklerin bir yılı."""
        r = hisse("DE", "SAP.DE", "SAP SE", sz=6)
        self.cn.koy("SAP-DE", 210.0, 200.0)
        self.yh.koy("SAP.DE", {d: 100.0 for d in gunler(20261224, 60)})
        x = self.ac("MOST", "ALMANYA")
        self.assertEqual(self.kodlar(x, "Yükselenler"), ["SAP.DE"])
        self.assertEqual(len(Y.closes(r["sym"])[0]), 60)

    def test_kaynak_yokken_eldeki(self):
        """Kapanış alınamıyorsa ekran eldekiyle açılır."""
        self.kur_borsa("DE", ALMANYA)
        mdb.ex("DELETE FROM wsnap")
        Y.touch("DE")
        with mock.patch.object(P, "_first", side_effect=FetchError("RATE")), self.assertLogs("bt", "INFO"):
            x = self.ac("MOST", "ALMANYA")
            for t in threading.enumerate():
                t.join(5) if t.name.startswith("arka ") else None
        self.assertEqual(self.kodlar(x, "Yükselenler")[:2], ["KUC.DE", "DBK.DE"])


class Hareketliler(Ekran):
    def test_almanya(self):
        self.kur_borsa("DE", ALMANYA)
        x = self.ac("MOST", "ALMANYA")
        self.assertEqual(self.denetim(x, "m"), "DE")
        self.assertEqual(self.kodlar(x, "Yükselenler"), ["KUC.DE", "DBK.DE", "SAP.DE"])          # düşen ve değişmeyen hisse yükselenlere girmez
        self.assertEqual(self.kodlar(x, "Düşenler"), ["VOW3.DE", "IFX.DE"])
        t = self.tablo(x, "Yükselenler")
        self.assertEqual([round(r["chg"], 6) for r in t + self.tablo(x, "Düşenler")], [20, 10, 5, -6, -5])
        self.assertEqual((t[1]["name"], t[1]["px"], t[1]["sym"], t[1]["val"]), ("Deutsche Bank AG", 22, "INT:DBK.DE", 22 * 5e6))
        self.assertEqual(self.kodlar(x, "En çok işlem gören")[:3], ["SAP.DE", "VOW3.DE", "IFX.DE"])          # 210·6, 94·5, 38·5 mn
        self.assertEqual(sorted(self.kodlar(x, "52 hafta zirvesinde (3)")), ["DBK.DE", "KUC.DE", "SAP.DE"])
        self.assertEqual(sorted(self.kodlar(x, "52 hafta dibinde (2)")), ["IFX.DE", "VOW3.DE"])
        cs = {c["id"]: c["label"] for b in bul(x["blocks"], "table") for c in b["cols"]}
        self.assertEqual((cs["px"], cs["val"]), ("Fiyat, €", "Hacim, €"))
        mdb.ex("UPDATE quotes SET val=NULL,vol=NULL WHERE sym LIKE 'INT:%'")
        Y.touch("DE")
        self.assertNotIn("val", {c["id"] for b in bul(self.ac("MOST", "ALMANYA")["blocks"], "table") for c in b["cols"]})          # kaynak hacim vermiyorsa boş sütun durmaz

    def test_donem_ve_buyukluk(self):
        self.kur_borsa("DE", ALMANYA)
        for x in (self.ac("MOST", "ALMANYA w1"), self.ac("MOST", "w1 ALMANYA"), self.ac("MOST", "ALMANYA p=w1"), self.ac("MOST", m="DE", p="w1"),
                  *(self.ac("MOST", "ALMANYA " + a) for a in ("hafta", "1 hafta", "haftalık", "p=hafta", "p=haftalık"))):
            self.assertEqual((self.denetim(x, "m"), self.denetim(x, "p")), ("DE", "w1"))
            self.assertEqual([r["chg"] for r in self.tablo(x, "Yükselenler")], [6, 6, 5, 5, 5, 2])
        self.assertEqual(sorted(self.kodlar(self.ac("MOST", m="DE", u="5"), "En çok işlem gören")), sorted(k for k, _, sz, *_ in ALMANYA if sz >= 5))
        self.assertEqual(self.kodlar(self.ac("MOST", m="DE", min="100"), "En çok işlem gören"), ["SAP.DE", "VOW3.DE"])          # ortalama hacim: 210·3 mn, 94·2,5 mn; ötekiler 100 mn altında

    def test_butun_dunya(self):
        self.kur_borsa("DE", ALMANYA), self.kur_borsa("JP", JAPONYA), self.kur_borsa("US", ABD)
        x = self.ac("MOST", "DÜNYA")
        t = self.tablo(x, "Yükselenler")
        self.assertEqual(next(c["label"] for c in next(bul(x["blocks"], "table"))["cols"] if c["id"] == "px"), "Fiyat, yerel")
        self.assertEqual([(v(r["code"]), r["ctry"]) for r in t[:3]], [("DBK.DE", "Almanya"), ("SAP.DE", "Almanya"), ("9984.T", "Japonya")])
        self.assertNotIn("KUC.DE", [v(r["code"]) for r in t])                                # bütün dünyada yalnız orta ve büyükler
        h = {v(r["code"]): r["val"] for r in t}
        self.assertAlmostEqual(h["7203.T"], 3540 * 6e6 / 150)                                # hacim dolara çevrilir
        self.assertAlmostEqual(h["SAP.DE"], 210 * 6e6 * 1.2)
        self.assertEqual(self.kodlar(x, "En çok işlem gören")[:4], ["SAP.DE", "AAPL", "JPM", "VOW3.DE"])          # 1,512 · 1,5 · 1,44 · 0,56 mr $

    def test_kopya_listede_ama_toplamda_degil(self):
        self.kur_borsa("DE", ALMANYA)
        r = hisse("DE", "TOM.DE", "Toyota Motor Corporation", sz=6, dup=1, home="INT:7203.T")
        kot(r, 130.0, 100.0, mcap=300e9)
        Y.touch("DE")
        self.assertIn("TOM.DE", self.kodlar(self.ac("MOST", "ALMANYA"), "Yükselenler"))
        self.assertAlmostEqual(self.kutu(self.ac("MKT", "ALMANYA"), "Piyasa değeri")["v"] / 1e9, sum(x[5] for x in ALMANYA))


class Harita(Ekran):
    def harita(self, *a, **p):
        x = self.ac("IMAP", *a, **p)
        t, = bul(x["blocks"], "tree")
        return {q["sym"]: q for q in t["items"]}, t, x

    def test_tokyo(self):
        self.kur_borsa("JP", JAPONYA)
        q, t, x = self.harita("TOKYO")
        self.assertEqual(self.denetim(x, "m"), "JP")
        self.assertEqual({s: (z["l"], z["g"], z["w"]) for s, z in q.items()}, {"INT:7203.T": ("Toyota Motor", "Döngüsel tüketim", 51600e9), "INT:6758.T": ("Sony", "Döngüsel tüketim", 20000e9), "INT:9984.T": ("SoftBank", "İletişim", 13000e9)})
        self.assertAlmostEqual(q["INT:7203.T"]["c"], (3540 / 3500 - 1) * 100)
        self.assertIn("¥", t["wl"])
        self.assertEqual({z["g"] for z in self.harita(m="JP", g="ind")[0].values()}, {"Otomobil", "Dayanıklı ev eşyası", "Mobil telekom"})
        self.assertEqual(self.harita(m="JP", k="fk")[0]["INT:7203.T"]["c"], 9)
        self.assertEqual({z["w"] for z in self.harita(m="JP", w="eq")[0].values()}, {1})
        self.assertEqual(len(self.harita(m="JP", u="50")[0]), 3)

    def test_degeri_bilinmeyenler(self):
        """Kaynak şirketlerin çoğunun piyasa değerini vermiyorsa ekran bunu söyler; eşit alanlı haritada hepsi görünür."""
        self.kur_borsa("DE", ALMANYA)
        self.assertEqual(list(bul(self.ac("IMAP", "ALMANYA")["blocks"], "note")), [])
        mdb.ex("UPDATE quotes SET extra=json_remove(extra,'$.mcap') WHERE sym IN ('INT:SAP.DE','INT:IFX.DE','INT:DTE.DE','INT:DBK.DE')")
        Y.touch("DE")
        q, _, x = self.harita("ALMANYA")
        self.assertEqual((set(q), next(bul(x["blocks"], "note"))["text"].count("6 hisseden yalnız 2")), ({"INT:VOW3.DE", "INT:KUC.DE"}, 1))
        self.assertEqual(len(self.harita("ALMANYA", w="eq")[0]), 6)
        self.assertEqual(list(bul(self.ac("IMAP", "ALMANYA", w="eq")["blocks"], "note")), [])

    def test_dunya_ulkeye_gore(self):
        self.kur_borsa("DE", ALMANYA), self.kur_borsa("JP", JAPONYA), self.kur_borsa("US", ABD)
        q, t, _ = self.harita("DÜNYA", g="ctry")
        self.assertEqual({z["g"] for z in q.values()}, {"Almanya", "Japonya", "ABD"})
        self.assertAlmostEqual(q["INT:7203.T"]["w"], 51600e9 / 150)
        self.assertAlmostEqual(q["INT:SAP.DE"]["w"], 300e9)
        self.assertEqual(max(q, key=lambda s: q[s]["w"]), "US:AAPL")


class Tarama(Ekran):
    def tara(self, kod="EQS", s="", **p):
        x = self.ac(kod, **({"s": s} if s else {}), **p)
        d = next(b["data"] for b in bul(x["blocks"], "custom") if b["mod"] == "eqs")
        return sorted(self.kodlar(x, "Sonuç")) if not d["err"] else d["err"], d, x

    def test_almanya(self):
        self.kur_borsa("DE", ALMANYA)
        for s in ("ALMANYA fk<10", "DE fk<10", "frankfurt fk<10", "almanya fk < 10"):
            k, d, x = self.tara(s=s)
            self.assertEqual((k, self.denetim(x, "m"), d["all"]), (["DBK.DE", "DTE.DE", "VOW3.DE"], "DE", 6), s)
        for q, bekle in (("fk<10 & roe>20", ["DTE.DE"]), ("fk<10 | roe>14", ["DBK.DE", "DTE.DE", "SAP.DE", "VOW3.DE"]), ("sektor=Teknoloji", ["IFX.DE", "SAP.DE"]), ("sektor=teknoloji & fk<sek(fk)", ["IFX.DE"]), ("mcap>100mr", ["DTE.DE", "SAP.DE"]),
                         ("!(fk<10)", ["IFX.DE", "SAP.DE"]), ("kod=SAP.DE", ["SAP.DE"]), ("kod=vow3.de | kod=DTE.DE & roe>1.5", ["DTE.DE", "VOW3.DE"]), ("ad=telekom", ["DTE.DE"]), ("fk<0", [])):               # F/K'sı bilinmeyen KUC.DE hiçbir ölçütü geçmez
            self.assertEqual(self.tara(m="DE", q=q)[0], bekle, q)
        self.assertEqual(self.tara(m="DE", q="puan>50")[0], [])                              # BIST'e özgü ölçüt yurt dışında boştur, ekran çökmez
        k, d, _ = self.tara(m="DE", q="fk<<10")
        self.assertTrue(d["err"])

    def test_piyasanin_carpani(self):
        """Altta yazan piyasa F/K'sı MKT'dekidir: değeri 50 milyon doların altındaki şirketler sayılmaz, ekran bunu yazar. Endeksin üyelerinde ve dünyada öyle bir not yoktur."""
        self.kur_borsa("DE", [(f"B{i}.DE", f"Büyük {i}", 4, 50.0, 49.0, 5.0, 10.0 + i, 12.0, "Sanayi", "Makine") for i in range(5)] + [(f"K{i}.DE", f"Küçük {i}", 1, 1.0, 1.0, 0.01, 90.0, 1.0, "Sanayi", "Makine") for i in range(6)])
        Y.brief("DE", 1.0)
        x = self.tara(m="DE", q="fk>0")[2]
        t = next(b for b in bul(x["blocks"], "tiles"))
        self.assertEqual((self.kutu(x, "Medyan F/K")["v"], self.kutu(x, "Medyan F/K")["s"], self.kutu(x, "Medyan ROE")["s"]), (90, "piyasa 12,0x", "piyasa %12,0"))
        self.assertEqual(self.kutu(self.ac("MKT", "ALMANYA"), "Medyan F/K")["v"], 12)
        self.assertIn("50 milyon doların altındaki", t["note"])
        self.assertFalse(next(b for b in bul(self.tara(m="W", q="fk>0")[2]["blocks"], "tiles")).get("note"))

    def test_ulke_adi_iki_sozcuk(self):
        self.kur_borsa("KR", [("005930.KS", "Samsung Electronics Co., Ltd.", 6, 60000.0, 59000.0, 400000, 9.5, 9.0, "Teknoloji", "Yarı iletken")])
        k, _, x = self.tara(s="GÜNEY KORE fk<10")
        self.assertEqual((k, self.denetim(x, "m")), (["005930.KS"], "KR"))

    def test_butun_dunya(self):
        self.kur_borsa("DE", ALMANYA), self.kur_borsa("JP", JAPONYA), self.kur_borsa("US", ABD)
        self.assertEqual(self.tara(s="DÜNYA fk<10")[0], ["7203.T", "DBK.DE", "DTE.DE", "VOW3.DE"])
        self.assertEqual(self.tara(m="W", q="ulke=Japonya & fk<20")[0], ["6758.T", "7203.T"])
        self.assertEqual(self.tara(m="JP", q="kod=7203.T")[0], ["7203.T"])
        self.assertEqual(self.tara(m="W", q="mcap>400mr")[0], ["AAPL", "JPM"])              # tutarlar dolar: Toyota 344 mr $, SAP 300 mr $
        with mock.patch("bt.fn.tarayici.fields", lambda p: P.fields(p) | {"score"}):         # puanı yalnız BIST hisselerinde olan sütun listeyi onlarla başlatmaz; ölçütte yazılırsa görünür
            t = lambda q: next(b for b in bul(self.tara(m="W", q=q)[2]["blocks"], "table") if b["title"] == "Sonuç")
            self.assertEqual((t("fk<20")["sort"], "score" in [c["id"] for c in t("fk<20")["cols"]]), (["mcap", -1], False))
            self.assertEqual((t("score>0")["sort"], "score" in [c["id"] for c in t("score>0")["cols"]]), (["score", -1], True))

    def test_hazir_taramalar(self):
        """Hazır taramaların para eşikleri borsanın parasına çevrilir ve hepsi hatasız çalışır."""
        self.kur_borsa("JP", JAPONYA)
        _, d, _ = self.tara(m="JP", q="fk<10")
        self.assertTrue(any("tn" in r["q"] or "mr" in r["q"] for r in d["ready"]))
        for r in d["ready"]:
            self.assertNotIn("{", r["q"])
            self.assertIsInstance(self.tara(m="JP", q=r["q"])[0], list, r["q"])


class Borsalar(Ekran):
    """BORS: endeks getirisinin para birimi ve özet sayılar"""

    def setUp(self):
        super().setUp()
        self.g = gunler(20261224, 90)
        for s, son in (("W:DAX", 110.0), ("FX:EURUSD", 1.1), ("FX:USDTRY", 44.0), ("W:SPX", 99.0)):
            bas = {"W:DAX": 100.0, "FX:EURUSD": 1.0, "FX:USDTRY": 40.0, "W:SPX": 100.0}[s]
            bars.put(s, [(d, None, None, None, bas if d != 20261224 else son, None, None) for d in self.g], "cnbc")
            kot(inst.need(s), son, bas)

    def satir(self, *a, **p):
        x = self.ac("BORS", *a, **p)
        t, = (b for b in bul(x["blocks"], "table") if b["title"] == "Borsalar")
        return {r["id"]: r for r in t["rows"]}, x

    def test_para_birimi(self):
        for a, de, us in (("", 10, -1), ("ccy=usd", 21, -1), ("ccy=USD", 21, -1), ("dolar", 21, -1), ("ccy=TRY", 33.1, 8.9), ("TL", 33.1, 8.9)):            # 1,1 endeks · 1,1 avro · 1,1 dolar
            q, _ = self.satir(a)
            self.assertAlmostEqual(v(q["DE"]["pct"]), de, 6, a)
            self.assertAlmostEqual(v(q["DE"]["m1"]), de, 6, a)
            self.assertAlmostEqual(v(q["US"]["pct"]), us, 6, a)
        self.assertEqual((q["DE"]["px"], v(q["DE"]["u"]), q["DE"]["u"]["cmd"]), (110, "Almanya", "MKT m=DE"))

    def test_gunun_mumu_gelmemisse(self):
        """Endeksin günlük kaydı bir gün geride: son nokta kotasyondan eklenir, dünkü kayıt ezilmez. Aynı gündeyse kotasyon kaydın yerine geçer."""
        i = inst.iid("W:DAX")
        mdb.ex("DELETE FROM bars WHERE inst=? AND d=20261224", i)
        for ccy, x in (("", 10), ("USD", 21)):
            q = self.satir(ccy=ccy)[0]["DE"]
            self.assertAlmostEqual(v(q["pct"]), x)
            self.assertAlmostEqual(v(q["w1"]), x)
        mdb.ex("UPDATE bars SET c=50 WHERE inst=? AND d=20261223", i)                         # dünün kaydı bozuksa günlük değişim yine kotasyonun
        self.assertAlmostEqual(v(self.satir()[0]["DE"]["pct"]), 10)
        bars.put("W:DAX", [(20261224, None, None, None, 105.0, None, None)], "cnbc")
        D._mem.clear()
        self.assertAlmostEqual(v(self.satir()[0]["DE"]["m1"]), 10)

    def test_butun_borsalar_ve_bolge(self):
        q, x = self.satir()
        self.assertEqual(set(q), {b.id for b in borsa.every()})
        self.assertTrue(all(v(r["pct"]) is None for m, r in q.items() if m not in ("DE", "US")))          # verisi olmayan borsa boş kalır, sıfır yazılmaz
        s, = bul(x["blocks"], "custom")
        self.assertEqual((s["mod"], len(s["data"]["rows"])), ("seans", len(q)))
        q, _ = self.satir(r="Avrupa")
        self.assertEqual(set(q), {b.id for b in borsa.every() if b.region in ("Avrupa", "Türkiye")})
        settings.set("borsalar", "DE")
        self.assertEqual(v(self.satir()[0]["DE"]["u"]), "★ Almanya")

    def test_endeksi_olmayan_borsa(self):
        """Endeksinin geçmişi kaynakta yoksa borsanın kendi ortalaması kullanılır ve işaretlenir."""
        cache.write("wavg:KW", {"d": self.g, "v": [100.0] * 89 + [103.0], "own": True})
        cache.write("wsum:KW", {"n": 120, "up": 60, "dn": 20, "mcap": 5e10, "val": 1e8, "fk": 14.0, "dy": 3.0, "p200": 55.0, "med": 0.4, "d": 20261224})
        kot(inst.need("FX:USDKWD"), 0.31, 0.31) if inst.get("FX:USDKWD") else None
        r = self.satir()[0]["KW"]
        self.assertAlmostEqual(v(r["pct"]), 3)
        self.assertTrue(isinstance(r["pct"], dict) and "ortalama" in v(r["ix"]))
        self.assertEqual((v(r["yk"]), r["n"], r["fk"]), (75, 120, 14))

    def test_gecmisi_olmayan_endeks(self):
        """Endeksin fiyatı var geçmişi yok (Riyad): günlük değişim endeksin kendisinden, WEI ve MKT'deki sayı; uzun dönemler ortalamadan ve işaretli."""
        cache.write("wavg:SA", {"d": self.g, "v": [100.0] * 89 + [103.0], "own": True})
        kot(inst.need("W:TASI"), 101.0, 100.0)
        r = self.satir()[0]["SA"]
        self.assertEqual((r["pct"], v(r["ix"])[-2:]), (r["pct"], " ~"))
        self.assertAlmostEqual(r["pct"], 1)
        self.assertAlmostEqual(v(r["w1"]), 3)
        self.assertIn("ortalaması", r["w1"]["n"])

    def test_seans_cizelgesi(self):
        """İstanbul saatiyle seanslar; gece yarısını aşan seans iki parçada görünür."""
        self.saat.kur("2026-12-28 10:00")                                                     # pazartesi 13.00 İstanbul
        s, = bul(self.ac("BORS")["blocks"], "custom")
        q, t0 = {r["id"]: r for r in s["data"]["rows"]}, s["data"]["t0"]
        self.assertEqual(t0, an("2026-12-27 21:00"))
        saat = lambda m: [[(x - t0) / 3600 for x in p] for p in q[m]["s"]]
        self.assertEqual((saat("DE"), q["DE"]["st"], q["DE"]["off"]), ([[11, 19.5]], "açık", 0))
        self.assertEqual((saat("JP"), q["JP"]["st"]), ([[3, 5.5], [6.5, 9.5]], "kapandı"))
        self.assertEqual((saat("US"), q["US"]["st"]), ([[17.5, 24]], "açılmadı"))
        self.assertTrue(all(r["s"] and all(a < b for a, b in r["s"]) for r in q.values()))
        self.assertEqual([q[m]["l"] / 3600 for m in ("DE", "JP", "US", "IN", "TR")], [-2, 6, -8, 2.5, 0])
        self.assertEqual({m for m in q if q[m]["f"]}, set(Y.followed()))
        self.saat.kur("2026-12-27 10:00")                                                     # pazar: Avrupa için pazartesinin saatleri, Riyad açık
        s = next(bul(self.ac("BORS")["blocks"], "custom"))["data"]
        q, t0 = {r["id"]: r for r in s["rows"]}, s["t0"]
        self.assertEqual((q["DE"]["off"], q["DE"]["st"], q["SA"]["off"], q["SA"]["st"]), (1, "kapalı", 0, "açık"))
        self.assertEqual((saat("DE"), saat("SA"), saat("US")), ([[11, 19.5]], [[10, 15]], [[17.5, 24]]))


class BorsaOzeti(Ekran):
    """MKT, TOP ve BRD"""

    def test_genel(self):
        self.kur_borsa("DE", ALMANYA)
        x = self.ac("MKT", "ALMANYA")
        self.assertEqual(x["title"], "Almanya: borsa özeti")
        self.assertEqual(self.kutu(x, "Yükselen / düşen")["v"], "3 / 2")
        self.assertAlmostEqual(self.kutu(x, "Piyasa değeri")["v"], 543.05e9)
        self.assertIn("652 mr $", self.kutu(x, "Piyasa değeri")["s"])                       # 543,05 · 1,2
        self.assertAlmostEqual(self.kutu(x, "Medyan değişim")["v"], 2.5)                      # −6 −5 0 5 10 20
        self.assertEqual(self.kutu(x, "Medyan F/K")["v"], 8)
        s = {r["sector"]: r for r in self.tablo(x, "Sektörler")}
        self.assertAlmostEqual(s["Teknoloji"]["mcap"], 300e9)
        a, b = 250 / 1.05, 50 / 0.95                                                          # önceki kapanıştaki değerler
        self.assertAlmostEqual(s["Teknoloji"]["pct"], (300 / (a + b) - 1) * 100)
        self.assertEqual((s["Teknoloji"]["n"], s["Teknoloji"]["fk"], s["Teknoloji"]["roe"]), (2, 25, 12.5))
        self.assertEqual(self.kodlar(x, "En değerli şirketler"), ["SAP.DE", "DTE.DE", "IFX.DE", "VOW3.DE", "DBK.DE", "KUC.DE"])
        self.assertEqual(self.kodlar(self.ac("TOP", "ALMANYA"), "En değerli şirketler")[0], "SAP.DE")

    def test_sektor(self):
        self.kur_borsa("DE", ALMANYA)
        for x in (self.ac("MKT", "ALMANYA Teknoloji"), self.ac("MKT", "teknoloji almanya"), self.ac("MKT", m="DE", sec="Teknoloji")):
            self.assertEqual((self.denetim(x, "m"), self.denetim(x, "sec")), ("DE", "Teknoloji"))
            self.assertEqual(self.kodlar(x, "Şirketler"), ["SAP.DE", "IFX.DE"])
            self.assertEqual({r["sector"] for r in self.tablo(x, "Sanayi kolları")}, {"Yazılım", "Yarı iletken"})
            self.assertEqual((self.kutu(x, "Hisse")["v"], self.kutu(x, "Medyan F/K")["v"]), (2, 25))
        self.assertEqual(self.kodlar(self.ac("MKT", "ALMANYA Döngüsel tüketim"), "Şirketler"), ["VOW3.DE"])
        self.assertEqual(self.kodlar(self.ac("MKT", m="DE", sec="Sınıflanmamış"), "Şirketler"), ["KUC.DE"])
        self.assertEqual(self.denetim(self.ac("MKT", m="DE", sec="Olmayan"), "sec"), "")        # başka borsadan kalan süzgeç bütün borsayı gösterir

    def test_kore(self):
        """Kodu 0 ile bitmeyen hisse imtiyazlı paydır, adı kaynakta adi payınkiyle aynıdır; wonun kuruşu yoktur."""
        self.kur_borsa("KR", [("005930.KS", "Samsung Electronics Co.", 6, 183700.0, 180000.0, 1196000, 5.6, 42.0, "Teknoloji", "Elektronik bileşen"), ("005935.KS", "Samsung Electronics Co.", 6, 157000.0, 155000.0, 100000, 4.8, 42.0, "Teknoloji", "Elektronik bileşen"),
                              ("000660.KS", "SK hynix Inc.", 6, 1178000.0, 1177000.0, 831000, 4.4, 92.0, "Teknoloji", "Yarı iletken")])
        x = self.ac("MKT", "GÜNEY KORE")
        self.assertEqual(sorted(self.kodlar(x, "En çok işlem gören")), ["SK hynix", "Samsung", "Samsung imt."])
        self.assertEqual({(v(r["code"]), r["name"], r["_d"]) for r in self.tablo(x, "Yükselenler") if "Samsung" in r["name"]}, {("005930.KS", "Samsung Electronics Co.", 0), ("005935.KS", "Samsung Electronics Co. (imtiyazlı)", 0)})
        self.assertIn("183.700 KRW", {q["s"] for b in bul(x["blocks"], "tree") for q in b["items"]})
        t, = (b for b in bul(x["blocks"], "table") if b["title"] == "Sektörler")
        self.assertEqual([c["id"] for c in t["cols"] if c["id"] in ("fk", "roe", "beta", "dy")], ["fk", "roe"])                # kaynakta hiç olmayan ölçünün sütunu açılmaz

    def test_endeksi_olmayan_borsa(self):
        self.kur_borsa("KW", [("KFH.KW", "Kuwait Finance House", 6, 0.8, 0.78, 13, 20.0, 10.0, "Finans", "Banka")])
        cache.write("wavg:KW", {"d": gunler(20261224, 90), "v": [100.0 + i for i in range(90)], "own": True})
        x = self.ac("MKT", "KUVEYT")
        self.assertAlmostEqual(self.kutu(x, "Ağırlıklı ortalama")["v"], (0.8 / 0.78 - 1) * 100)
        g, = (b for b in bul(x["blocks"], "line"))
        self.assertIn("ortalaması", g["title"])
        self.assertEqual((len(g["series"][0]["d"]), g["series"][0]["v"][-1]), (90, 189))

    def test_forint(self):
        """Forintin kuruşu yazılmaz, ama 100 forintin altındaki hissenin ondalığı gerçektir: 28,4 forint 28 olmaz."""
        self.kur_borsa("HU", [("OTP.BD", "OTP Bank Nyrt.", 6, 39200.0, 39000.0, 9900, 8.8, 19.0, "Finans", "Banka"), ("DMKER.BD", "DM-KER Nyrt.", 6, 28.4, 26.2, 4, 9.0, 5.0, "Sanayi", "Makine")])
        self.assertEqual({v(r["code"]): r["_d"] for r in self.tablo(self.ac("MKT", "MACARİSTAN"), "Yükselenler")}, {"OTP": 0, "DMKER": None})

    def test_uc_hisselik_borsa(self):
        """Endeksi de ortalama çıkaracak kadar hissesi de olmayan borsa: grafik boş kalır, ekranlar açılır."""
        g = gunler(20261224, 270)
        for k, kod in enumerate(("KFH.KW", "NBK.KW", "ZAIN.KW")):
            r = hisse("KW", kod, sz=5)
            kot(r, 1.0 + k, 0.99 + k, mcap=1e9)
            seri(r, {d: 1.0 + k + j / 1000 for j, d in enumerate(g)})
        Y.compute("KW")
        self.assertEqual(cache.read("wavg:KW")[0], {"d": [], "v": [], "own": True})
        for kod, ad in (("MKT", "ortalaması"), ("BRD", "ortalaması")):
            x = self.ac(kod, "KUVEYT")
            self.assertEqual([b["series"] for b in bul(x["blocks"], "line") if ad in b["title"]], [[]] if kod == "MKT" else [], kod)
        self.assertIsNone(v(next(r for r in next(b for b in bul(self.ac("BORS")["blocks"], "table") if b["title"] == "Borsalar")["rows"] if r["id"] == "KW")["pct"]))

    def test_seans_acikken_gun_buyuklerden(self):
        """Yarısı yenilenmiş borsada dünkü değişim bugünün sıralamasına girmez."""
        self.kur_borsa("DE", ALMANYA[:4])
        r = inst.need("INT:DBK.DE")
        kot(r, 22.0, 20.0, ld=20261223, mcap=45e9)
        Y.touch("DE")
        x = self.ac("MKT", "ALMANYA")
        self.assertEqual((self.kodlar(x, "Yükselenler"), self.kodlar(x, "Düşenler")), (["SAP"], ["IFX"]))

    def test_genislik(self):
        self.kur_borsa("DE", ALMANYA)
        self.assertIn("daha inmedi", self.ac("BRD", "ALMANYA", hata=True)["error"]["msg"])
        for i in range(12):
            r = hisse("DE", f"G{i:02d}.DE", sz=4)
            seri(r, {d: 100.0 * (1.01 if i < 9 else 0.99) ** k for k, d in enumerate(gunler(20261224, 120))})
        Y.compute("DE")
        x = self.ac("BRD", "ALMANYA")
        self.assertEqual((self.kutu(x, "Yükselen / düşen")["v"], self.kutu(x, "Yükselenlerin payı")["v"]), (self.kutu(self.ac("MKT", "ALMANYA"), "Yükselen / düşen")["v"], 60))      # son günün sayıları MKT'deki gibi bütün hisselerden
        self.assertEqual(next(b for b in bul(x["blocks"], "line") if b["title"].startswith("Ortalamasının"))["series"][0]["v"][-1], 75)                                                    # çizgiler geçmişi olanlardan


class Donus(Ekran):
    """RRG ve BRD: başka borsanın sektörleri, bütün dünyada ülkeler"""

    def borsa_kur(self, m, ek, gruplar, gun=260):
        """gruplar: (sektör, sanayi kolu, kaç hisse, son 60 günün günlük çarpanı, piyasa değeri milyar). Önceki günler düzdür."""
        ds, n = gunler(20261224, gun), 0
        for sk, ind, k, g, md in gruplar:
            for _ in range(k):
                by = {d: 100.0 * g ** max(0, j - gun + 61) for j, d in enumerate(ds)}
                r = hisse(m, f"X{n:02d}{ek}", sz=5, sektor=sk, ind=ind)
                kot(r, by[ds[-1]], by[ds[-2]], mcap=md * 1e9)
                seri(r, by)
                n += 1
        mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "wq:" + m, self.saat.t - 600)
        Y.compute(m)
        return ds

    def test_sektorler(self):
        ds = self.borsa_kur("DE", ".DE", [("Teknoloji", "Yazılım", 6, 1.004, 100), ("Finans", "Banka", 5, 1.0, 200), ("Enerji", "Petrol, gaz ve yakıt", 1, 0.99, 50)])
        R = cache.read("wrot:DE")[0]
        self.assertEqual((R["d"][-1], R["n"]["s"]), (20261224, {"Teknoloji": 6, "Finans": 5, "Enerji": 1}))
        self.yakin(R["s"]["Teknoloji"][-1], 100 * 1.004 ** 60)
        self.assertEqual(set(R["s"]["Finans"]), {100.0})
        # borsanın tamamı: bugünkü değeriyle ağırlıklı; dönemin başındaki değer = bugünkü ÷ büyüme
        bas = 600 / 1.004 ** 60 + 1000 + 50 / 0.99 ** 60
        self.yakin(R[""][-1], 100 * 1650 / bas)
        x = self.ac("RRG", "ALMANYA")
        t = sorted(self.tablo(x, "Konum"), key=lambda r: -r["x"])
        self.assertEqual([(r["name"], v(r["g"])) for r in t], [("Teknoloji", "Lider"), ("Finans", "Geride")])          # tek şirketlik sektör gösterilmez
        self.assertGreater(t[0]["x"], 100)
        self.assertLess(t[1]["x"], 100)
        i = [R["d"].index(R["d"][-1]) - k for k in (4, 13)]
        self.yakin(t[0]["m1"], (R["s"]["Teknoloji"][-1] / R["s"]["Teknoloji"][i[0]] - 1) * 100)
        self.assertEqual((t[1]["m1"], t[1]["ek"], t[0]["cmd"]), (0, 5, "MKT m=DE sec=Teknoloji"))
        self.assertEqual({r["name"] for r in self.tablo(self.ac("RRG", "ALMANYA sanayi kolları"), "Konum")}, {"Yazılım", "Banka"})
        self.assertEqual(len(ds), 260)

    def test_sonradan_halka_acilan(self):
        """Yıl içinde gelen dev şirket sektörün düzeyini sıçratmaz."""
        self.borsa_kur("DE", ".DE", [("Teknoloji", "Yazılım", 12, 1.0, 10)])
        r = hisse("DE", "YENI.DE", sz=6, sektor="Teknoloji", ind="Yazılım")
        kot(r, 50.0, 50.0, mcap=5e12)
        seri(r, {d: 50.0 for d in gunler(20261224, 40)})
        Y.compute("DE")
        self.assertEqual(set(cache.read("wrot:DE")[0]["s"]["Teknoloji"]), {100.0})

    def test_kendi_secimi(self):
        for k, g in (("AAA", 1.002), ("BBB", 0.998)):
            r = hisse("US", k, sz=5, sektor="Teknoloji")
            kot(r, 100.0, 100.0)
            bars.put(r["sym"], [(d, None, None, None, 100.0 * g ** j, None, None) for j, d in enumerate(gunler(20261224, 400))], "yahoo")
        bars.put("W:SPX", [(d, None, None, None, 5000.0, None, None) for d in gunler(20261224, 400)], "yahoo")
        x = self.ac("RRG", "AAA BBB")
        self.assertEqual((self.denetim(x, "t"), self.denetim(x, "syms"), [c["id"] for c in x["controls"]]), ("sel", "AAA, BBB", ["t", "syms", "w", "k"]))
        t = self.tablo(x, "Konum")
        self.assertEqual([r["cmd"] for r in t if r["x"] > 100] + [r["cmd"] for r in t if r["x"] < 100], ["US:AAA DES", "US:BBB DES"])

    def test_ayri_paralar(self):
        """Biri dolar biri avro olan seçim dolara çevrilir: fiyatları da ölçüt de kıpırdamazken avronun yükselişi göreli güçtür."""
        ds = gunler(20261224, 400)
        for m, k in (("US", "AAA"), ("DE", "CCC.DE"), ("US", "BBB")):
            r = hisse(m, k, sz=5, sektor="Teknoloji")
            kot(r, 100.0, 100.0)
            bars.put(r["sym"], [(d, None, None, None, 100.0, None, None) for d in ds], "yahoo")
        bars.put("W:SPX", [(d, None, None, None, 5000.0, None, None) for d in ds], "yahoo")
        bars.put("FX:EURUSD", [(d, None, None, None, 1.001 ** j, None, None) for j, d in enumerate(ds)], "cnbc")
        x = self.ac("RRG", "AAA CCC.DE")
        t = {r["cmd"].split()[0]: r for r in self.tablo(x, "Konum")}
        self.yakin(t["US:AAA"]["x"], 100)
        self.assertGreater(t["INT:CCC.DE"]["x"], 100.5)
        self.assertGreater(t["INT:CCC.DE"]["m1"], 1.5)
        yazi = lambda x: next(bul(x["blocks"], "scatter"))["note"]
        self.assertIn("dolara çevrildi", yazi(x))
        self.assertNotIn("dolara", yazi(self.ac("RRG", "AAA BBB")))

    def test_dunya(self):
        for m, ek, g in (("DE", ".DE", 1.003), ("GB", ".L", 0.998), ("US", "", 1.0)):
            self.borsa_kur(m, ek, [("Finans", "Banka", 10, g, 100)])
        for k in KUR:                                                          # kurlar yıl boyunca aynı: dolar getirisi yerel getiridir
            bars.put("FX:" + k, [(d, None, None, None, KUR[k], None, None) for d in gunler(20261224, 300)], "cnbc")
        D._mem.clear()
        t = self.tablo(self.ac("RRG", "DÜNYA"), "Konum")
        self.assertEqual([r["name"] for r in t if r["x"] > 100], ["Almanya"])
        self.assertIn("İngiltere", [r["name"] for r in t if r["x"] < 100])
        b = self.ac("BRD", "DÜNYA")
        q = {v(r["u"]): r for r in self.tablo(b, "Borsalar")}
        self.assertEqual({k: r["p200"] for k, r in q.items() if k in ("Almanya", "İngiltere", "ABD")}, {"Almanya": 100, "İngiltere": 0, "ABD": 0})
        self.assertEqual(self.kutu(b, "Yükselen / düşen")["v"], "10 / 10")
        self.yakin(self.kutu(b, "200 gün ort. üstünde")["v"], 100 / 3)          # üç borsada onar hisse
        # son günün oranları BORS'taki gibi bütün hisselerden, çizgiler geçmişi olanlardan
        cache.write("wsum:DE", dict(cache.read("wsum:DE")[0], n=40, up=10, dn=30, p200=25.0, p50=30.0))
        b = self.ac("BRD", "DÜNYA")
        sat = lambda x: {w["id"]: (w["n"], w["p200"], v(w["yk"])) for w in self.tablo(x, "Borsalar") if w["id"] in ("DE", "GB", "US")}
        self.assertEqual(sat(b), sat(self.ac("BORS")))
        self.assertEqual((sat(b)["DE"], self.kutu(b, "Yükselen / düşen")["v"]), ((40, 25.0, 25.0), "10 / 40"))
        self.yakin(self.kutu(b, "200 gün ort. üstünde")["v"], 100 * 10 / 60)

    def test_tek_borsalik_ekranda_dunya(self):
        self.kur_borsa("DE", ALMANYA)
        settings.set("pazar", "DE")
        self.assertIn("`BORS`", " ".join(self.ac("MKT", "DÜNYA")["warn"]))


class TaramaEvreni(Ekran):
    """Ölçütün başında ya da sonunda yazılan evren; tarama alarmı ve kayıtlı tarama da onu kullanır."""

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: (udb.ex("DELETE FROM alerts"), udb.ex("DELETE FROM alert_log"), udb.ex("DELETE FROM screens"), al._sig.clear(), al.ERR.clear()))

    def test_ayirma(self):
        for t, bekle in (("ALMANYA fk<10", ("DE", "", "fk<10")), ("güney kore fk<10 & roe>5", ("KR", "", "fk<10 & roe>5")), ("fk<10 & roe>5 GÜNEY KORE", ("KR", "", "fk<10 & roe>5")), ("fk<10 & sektor=\"Enerji\" ABD", ("US", "", 'fk<10 & sektor="Enerji"')),
                         ("DÜNYA dy>5", ("W", "", "dy>5")), ("S&P 500 fk<20", ("US", "SP500", "fk<20")), ("NASDAQ-100 fk<20", ("US", "NASDAQ100", "fk<20")), ("de < 80 & fk<10", ("", "", "de < 80 & fk<10")), ("fk<10 & de<80", ("", "", "fk<10 & de<80")),
                         ("ALMANYA de < 80", ("DE", "", "de < 80")), ("fk < 10 & ulke = Almanya", ("", "", "fk < 10 & ulke = Almanya")), ("fk<10", ("", "", "fk<10")), ("", ("", "", "")), ("ALMANYA", ("DE", "", ""))):
            self.assertEqual(evren.ayir(t)[:3], bekle, t)
        for b in borsa.every():                                     # ekrandaki düğme ülke adını yazar: alarm aynı borsayı bulmalı
            self.assertEqual(evren.ayir(tr.upper(b.country) + " fk<10")[:3], (b.id, "", "fk<10"), b.country)

    def test_bist_endeksi(self):
        inst.upsert([{"kind": "IDX", "code": "XU030", "name": "BIST 30", "ccy": "TRY"}])
        mdb.ex("INSERT INTO members(idx,code,d0,d1) VALUES('XU030','DNM',20260101,NULL)")
        self.addCleanup(lambda: (mdb.ex("DELETE FROM members WHERE idx='XU030' AND code='DNM'"), mdb.ex("DELETE FROM inst WHERE kind='IDX' AND code='XU030' AND name='BIST 30'"), inst.clear()))
        for t in ("XU030 fk<10", "bist 30 fk<10"):
            self.assertEqual(evren.ayir(t)[:3], ("TR", "", "endeks=XU030 & fk<10"), t)
        self.assertEqual(evren.ayir("BIST 30 fk<10 | fk>50").q, "endeks=XU030 & (fk<10 | fk>50)")

    def test_ekran(self):
        self.kur_borsa("DE", ALMANYA)
        ozel = lambda r: next(b for b in r["blocks"] if b.get("mod") == "eqs")["data"]
        for a in ("ALMANYA fk<10", "fk<10 ALMANYA"):
            d = ozel(self.ac("EQS", a))
            self.assertEqual((d["m"], d["ev"], d["q"], d["n"], d["err"]), ("DE", "ALMANYA", "fk<10", 3, ""), a)

    def test_yabanci_borsada_alarm(self):
        self.kur_borsa("DE", ALMANYA)
        with self.assertRaises(UserError) as h:                      # verisi inmemiş borsada kurulan alarm, ilk veriyle bütün hisseleri “yeni” sanırdı
            al.create("", "tarama", value="JAPONYA fk<10")
        self.assertIn("inmedi", str(h.exception))
        r = fn.ACTIONS["alert_new"]({"field": "tarama", "value": "ALMANYA fk<10 & roe>8", "repeat": "1"})
        self.assertIn("ALMANYA fk<10", r["msg"])
        al.run()
        self.assertEqual((udb.col("SELECT msg FROM alert_log"), al.ERR), ([], {}))
        self.assertIn("2 hisse: DTE.DE, DBK.DE", al.look(al.load(True)[0])["t"])
        kot(inst.need("INT:SAP.DE"), 210.0, 200.0, mcap=250e9, pe=9.0, roe=15.0)
        self.saat.t += 600
        mdb.ex("UPDATE kv SET fetched=? WHERE k='wq:DE'", self.saat.t)
        Y.touch("DE")
        al.run()
        self.assertEqual(udb.col("SELECT msg FROM alert_log"), ["Taramaya 1 yeni hisse girdi: SAP.DE · ALMANYA fk<10 & roe>8"])
        self.assertEqual(_gez.problems(fn.run("ALRT", {})), [])

    def test_kayitli_tarama_borsasini_da_tutar(self):
        self.kur_borsa("DE", ALMANYA)
        fn.ACTIONS["screen_save"]({"name": "Ucuz Alman", "q": "fk<10", "cols": "", "m": "DE", "u": ""})
        d = next(b for b in self.ac("EQS", "ALMANYA")["blocks"] if b.get("mod") == "eqs")["data"]
        self.assertEqual([(x["n"], x["q"], x["m"]) for x in d["saved"]], [("Ucuz Alman", "fk<10", "DE")])


if __name__ == "__main__":
    unittest.main()

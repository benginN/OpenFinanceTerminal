"""ABD'de bilanço tepkisi, olay defteri, olay sayımı ve bildirim alarmı. Bildirimler ve fiyatlar uydurmadır; beklenen sayılar elle bulunabilir. Ağa çıkılmaz."""
from __future__ import annotations

import datetime as dt
import time
import unittest
from unittest import mock

from bt import fn
from bt.core import cache, errors, req, settings, tr
from bt.core.db import mdb, udb
from bt.core.errors import FetchError, UserError
from bt.jobs import alerts as al
from bt.model import borsa, edgar, inst, olaydefteri as O, pf, yurtdisi
from bt.model.edgar import Bildirim, Sirket
from bt.sources import sec
from tests.sahte import Dunya, hisse, kot

fn.load_all()
B = borsa.need("US")
META = cache.Meta()


def an(gun: int, saat: str) -> int:
    """New York saatiyle verilen an → epoch saniye"""
    h, m = map(int, saat.split(":"))
    g = tr.to_date(gun)
    for k in (4, 5):
        t = dt.datetime(g.year, g.month, g.day, h, m, tzinfo=dt.timezone.utc).timestamp() + k * 3600
        if edgar.yerel(t).hour == h:
            return int(t)
    raise ValueError(gun)


def bil(gun: int, saat: str = "16:30", tur: str = "8-K", madde: str = "", donem: int = 0, no: str = "", belge: str = "d.htm") -> Bildirim:
    return Bildirim(no or f"0000099999-{gun % 1000000 // 10000:02d}-{gun % 10000:04d}{len(madde) % 10}{int(saat[:2]) % 10}", tur, gun, donem, an(gun, saat), madde, belge, tur, True, 1)


def liste(*xs: Bildirim, eski=()) -> Sirket:
    return Sirket(99999, "Deneme Inc.", "3571", "1231", "", sorted(xs, key=lambda b: -b.ts), list(eski), META)


def gunler(a: int, z: int):
    d, out = tr.to_date(a), []
    while tr.ymd(d) <= z:
        if borsa.sessions(B, d):
            out.append(tr.ymd(d))
        d += dt.timedelta(days=1)
    return out


GUN = [d for d in gunler(20210601, 20261224) if d not in (20260703, 20261126)]          # New York'ta tatil
# Son on çeyreğin bilançosu kapanıştan sonra; ertesi işlem günü yedisinde %8 artı, üçünde %8 eksi
BILANCO = [(20240725, 20240630, 8), (20241024, 20240930, 8), (20250130, 20241231, -8), (20250424, 20250331, 8), (20250724, 20250630, 8), (20251023, 20250930, 8), (20260129, 20251231, -8), (20260423, 20260331, 8), (20260723, 20260630, 8), (20261022, 20260930, -8)]


def fiyat(tepki=None):
    """Olağan günde bir artı bir eksi %1; tepki günlerinde verilen değişim. Endeks hep aynı yerde: fark getiriye eşittir."""
    t = {next(d for d in GUN if d > g): r for g, _, r in BILANCO} if tepki is None else tepki
    c = [100.0]
    for i, d in enumerate(GUN[1:]):
        c.append(c[-1] * (1 + (t.get(d) or (1 if i % 2 else -1)) / 100))
    return GUN, c, [1000.0] * len(GUN)


def defter():
    """On bilanço, raporları, bir yönetici değişikliği, bir gecikme ve gelen raporu"""
    xs = [bil(g, madde="2.02,9.01", donem=g) for g, _, _ in BILANCO]
    xs += [bil(tr.ymd(tr.to_date(g) + dt.timedelta(days=1)), "08:00", "10-K" if d % 10000 == 1231 else "10-Q", donem=d) for g, d, _ in BILANCO]
    return xs + [bil(20260602, "08:30", madde="5.02"), bil(20200103, "09:00", "10-K", donem=20191231), bil(20260805, "17:00", "4")]


class Saat(unittest.TestCase):
    def test_tepki_gunu(self):
        """Kapanıştan (New York 16.00) önce gelen aynı günün, sonra gelen ertesi işlem gününün kapanışında fiyatlanır; hafta sonu ve tatil sonraki seansa kalır."""
        f = fiyat({})
        for g, s, beklenen in ((20261022, "15:59", 20261022), (20261022, "16:00", 20261023), (20261022, "06:30", 20261022), (20261023, "16:30", 20261026), (20261024, "10:00", 20261026), (20261126, "09:00", 20261127), (20260703, "09:00", 20260706)):
            self.assertEqual(O.olc(B, an(g, s), f)["d"], beklenen, (g, s))
        self.assertEqual([O.saat(B, an(20261022, s)) for s in ("09:29", "09:30", "15:59", "16:00")], ["B", "S", "S", "A"])
        self.assertEqual(O.saat(B, an(20261024, "10:00")), "T")

    def test_getiri_ve_fark(self):
        """Kapanışlar 100, 110, 99, …; endeks 1000, 1050, …: ilk gün %10, endekse göre 1,10/1,05 − 1 = %4,76."""
        ds = GUN[-30:]
        c = [100.0] * 9 + [110.0, 99.0] + [120.0] * 19
        e = [1000.0] * 9 + [1050.0] * 21
        q = O.olc(B, an(ds[8], "16:30"), (ds, c, e))
        self.assertEqual(q["d"], ds[9])
        self.assertAlmostEqual(q["r1"], 10)
        self.assertAlmostEqual(q["x1"], (1.10 / 1.05 - 1) * 100)
        self.assertAlmostEqual(q["r5"], 20)
        self.assertAlmostEqual(q["r20"], 20)
        self.assertAlmostEqual(q["o"], 0)
        son = O.olc(B, an(ds[-2], "16:30"), (ds, c, e))
        self.assertEqual((son["d"], son["r5"], son["x20"]), (ds[-1], None, None))              # beşinci gün daha gelmedi
        self.assertEqual(O.olc(B, an(ds[-1], "16:30"), (ds, c, e))["r1"], None)                # tepki günü daha gelmedi

    def test_fiyat_yokken(self):
        """Hisse o tarihte borsada değilse (iflastan yeni kâğıtla çıkan şirket) tepki uydurulmaz."""
        ds = GUN[-30:]
        self.assertIsNone(O.olc(B, an(GUN[-60], "16:30"), (ds, [1.0] * 30, [1.0] * 30))["r1"])


class Bilancolar(unittest.TestCase):
    def test_on_duyuru(self):
        """Asıl bilançodan bir hafta önceki açıklama ön duyurudur; asıl, şirketin alışkanlığına en yakın gündür."""
        xs = defter() + [bil(20260716, madde="2.02")]
        q = {x.b.gun: (x.tur, x.donem) for x in O.duyurular(xs)}
        self.assertEqual((q[20260716], q[20260723]), (("on", 20260630), ("asil", 20260630)))
        self.assertEqual(sum(t == "asil" for t, _ in q.values()), 10)

    def test_toplanti_metni_ve_ara_duyuru(self):
        """Bilançonun birkaç gün sonra yinelenmesi sayılmaz; rapordan sonra, çeyrek bitmeden gelen açıklama ayrı tutulur ve tepkiye girmez."""
        xs = defter() + [bil(20260727, madde="2.02", donem=20260723), bil(20260910, madde="2.02")]
        q = {x.b.gun: x.tur for x in O.duyurular(xs)}
        self.assertNotIn(20260727, q)
        self.assertEqual(q[20260910], "ara")

    def test_ozet(self):
        self.assertEqual({k: v for k, v in O.ozet([10, -20, None, 3]).items() if k in ("n", "art", "dus", "hi", "lo", "med", "buy", "ort")}, {"n": 3, "ort": 11, "med": 3, "buy": 10, "art": 2, "dus": 1, "hi": 10, "lo": -20})
        self.assertIsNone(O.ozet([None]))

    def test_cumle(self):
        """Yön üçte iki ağır basıyorsa yalnız o yön yazılır; sekizden az açıklamayla cümle kurulmaz."""
        t = lambda art, dus, ort, kat: {"ozet": {"n": art + dus, "art": art, "dus": dus, "ort": ort}, "kat": kat}
        self.assertEqual(O.cumle(t(6, 15, 7.79, 6.83)), "Son 21 açıklamanın 15'inde düştü; ortalama hareketi %7,8, olağan gününün 7 katı.")
        self.assertEqual(O.cumle(t(14, 7, 3, 2.04)), "Son 21 açıklamanın 14'ünde yükseldi; ortalama hareketi %3,0, olağan gününün 2,0 katı.")
        self.assertEqual(O.cumle(t(9, 11, 3.14, 3.55)), "Son 20 açıklamanın 9'unda yükseldi, 11'inde düştü; ortalama hareketi %3,1, olağan gününün 3,6 katı.")
        self.assertEqual([O.cumle(x) for x in (t(5, 2, 3, 2), t(9, 9, 3, None), None, {"ozet": None})], [""] * 4)

    def test_yazi_tura(self):
        """20'de 15 ve fazlası, iki yönlü: 2 × 21700 / 2^20 = %4,14. On olayın dokuzunda olağandan çok oynamak rastlantı sayılmaz, sekizinde sayılır."""
        self.assertAlmostEqual(O.yazi_tura(15, 20), 2 * 21700 / 2 ** 20 * 100)
        self.assertEqual((O.yazi_tura(10, 20), O.yazi_tura(5, 20) == O.yazi_tura(15, 20)), (100, True))
        self.assertEqual([O.etkili(k, 10) for k in (1, 5, 8, 9)], [False, False, False, True])
        self.assertEqual(O.oynak([1.5, -3, None, 0.2, 1], 1), 2)


class Eskiler(unittest.TestCase):
    """Son bin bildirim yetmediğinde eskiler: iki dosyaya kadar hemen, daha çoğu arkada tek işte"""

    def setUp(self):
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE 'sec:%'")
        self.addCleanup(req.forget)
        self.soru = []

    def dosya(self, cik, ek=""):
        """Her dosyada bir yılın tek bildirimi; komşu dosyalar bir bildirimi paylaşır"""
        self.soru.append(ek)
        y = 2026 - int(ek[-8:-5])
        r = {k: [] for k in ("accessionNumber", "form", "filingDate", "reportDate", "acceptanceDateTime", "items", "primaryDocument", "primaryDocDescription", "isXBRL", "size")}
        for yil in (y + 1, y):
            for k, v in zip(r, (f"0000099999-{yil % 100:02d}-000001", "8-K", f"{yil}-03-02", "", f"{yil}-03-02T21:30:00.000Z", "8.01", "d.htm", "", 0, 1)):
                r[k].append(v)
        return r

    def test_iki_dosya(self):
        s = liste(bil(20260302, madde="8.01", no="0000099999-26-000001"), eski=[f"CIK0000099999-submissions-{i:03d}.json" for i in (1, 2)])
        with mock.patch.object(sec, "dosyalar", self.dosya):
            self.assertEqual(O.bildirimler(s, lambda xs: True), (s.hepsi, True))
            self.assertEqual(self.soru, [])                                                    # yetiyorsa hiç sorulmaz
            xs, tam = O.bildirimler(s, lambda xs: len(xs) > 1)
            self.assertEqual(([b.gun for b in xs], tam, len(self.soru)), ([20260302, 20250302], True, 1))
            xs, tam = O.bildirimler(s, lambda xs: False)
            self.assertEqual(([b.gun for b in xs], tam), ([20260302, 20250302, 20240302], True))          # bütün geçmiş elde: kısa ama eksik değil

    def test_cok_dosya(self):
        """Yılda binlerce belge veren bankada beş yıl için çok dosya gerekir: ilk açılışta eldekiyle açılır, gerisi arkada iner ve yettiği yerde durur."""
        s = liste(bil(20260302, madde="8.01", no="0000099999-26-000001"), eski=[f"CIK0000099999-submissions-{i:03d}.json" for i in range(1, 60)])
        with mock.patch.object(sec, "dosyalar", self.dosya), mock.patch.object(O.cal, "today", return_value=20261227):
            _, ilk = O.gecmis(s)
            self.assertEqual(ilk, 20240302)
            xs, ilk = O.gecmis(s)
            self.assertEqual((ilk, xs[-1].gun, len(xs), len({b.no for b in xs})), (0, 20210302, 6, 6))
            self.assertEqual(len(self.soru), 5)


class Olaylar(unittest.TestCase):
    def ad(self, *xs, okunan=None, i=0):
        return O.olaylar(sorted(xs, key=lambda b: -b.ts), okunan)[i]

    def test_adlar(self):
        o = self.ad(bil(20260601, madde="5.02,2.02,9.01"))
        self.assertEqual((o.adlar, o.onem, o.konu, o.bayrak), (("Bilanço açıkladı", "Yönetici değişikliği ya da ücret kararı"), 2, ("bilanco", "yonetim"), ""))
        o = self.ad(bil(20260601, madde="4.02"))
        self.assertEqual((o.onem, o.bayrak), (3, "guven"))
        self.assertEqual(self.ad(bil(20260601, tur="NT 10-Q")).bayrak, "gecikme")
        self.assertEqual(self.ad(bil(20260601, tur="BİLİNMEYEN")).adlar, (O.BASKA,))
        self.assertEqual(O.olaylar([bil(20260601, tur=t) for t in ("3", "4", "5", "144", "4/A")]), [])          # yöneticilerin kendi işlemleri

    def test_duzeltme(self):
        """Aynı bildirimin eki yeni olay değildir: bir derece aşağıda durur, bayrak kaldırmaz."""
        o = self.ad(bil(20260601, tur="8-K/A", madde="4.01"))
        self.assertEqual((o.adlar, o.onem, o.bayrak), (("Denetçisi değişti", O.EK), 2, ""))
        self.assertEqual(self.ad(bil(20260601, tur="10-K/A")).adlar, ("Yıllık raporunu düzeltti",))

    def test_borsa_maddesi(self):
        """3.01 hem uyarı hem borsa değişikliğidir: satın alınan ya da taşınan şirkete kırmızı bayrak takılmaz."""
        eski = bil(20261220, tur="10-Q", donem=20260930)
        self.assertEqual(self.ad(eski, bil(20260601, madde="3.01"), i=1).bayrak, "borsa")
        self.assertEqual(self.ad(eski, bil(20260601, madde="2.01,3.01,5.01"), i=1).bayrak, "")
        self.assertEqual(self.ad(bil(20260610, tur="25"), bil(20260609, tur="8-A12B"), bil(20260601, madde="3.01"), i=2).adlar, (O.TASINDI,))
        self.assertEqual(self.ad(bil(20261220, madde="3.01")).adlar, (O.BELIRSIZ,))                             # yeni geldi, belge daha okunmadı
        b = bil(20261220, madde="3.01")
        for sonuc, ad, bayrak in (("uyari", O.MADDE["3.01"][0], "borsa"), ("kalkti", O.KALKTI, ""), ("tasindi", O.TASINDI, ""), ("cikiyor", O.CIKIYOR, ""), ("", O.BELIRSIZ, "borsa")):
            o = self.ad(b, okunan={b.no: sonuc})
            self.assertEqual((o.adlar[0], o.bayrak), (ad, bayrak), sonuc)

    def test_borsa_sozu(self):
        """Belgenin kalıp sözleri. "Uyarsa kapandığı yazılacak" diyen uyarı, kapanmış sayılmaz."""
        bas = "<p>Item 3.01&#160;Notice of Delisting or Failure to Satisfy a Continued Listing Rule or Standard; Transfer of Listing.</p>"
        son = "<p>Item 9.01 Financial Statements and Exhibits. The matter is now closed.</p>"
        for beklenen, t in (
                ("uyari", "On June 1, 2026, the Company received a letter indicating that it is not in compliance with Rule 5250(c)(1). The Company has 60 days to regain compliance."),
                ("uyari", "The bid price closed below the minimum $1.00 per share. If the Company has regained compliance by then, the Staff will provide written confirmation and the matter will be closed."),
                ("kalkti", "On May 1 the Company was notified that it was not in compliance with Rule 5550. On June 1, 2026, Nasdaq confirmed that the Company has regained compliance and the matter is now closed."),
                ("kalkti", "The Company received a letter indicating that the Company now complies with Rule 5250(c)(1)."),
                ("tasindi", "The Company notified the New York Stock Exchange that it will voluntarily transfer the listing of its common stock to Nasdaq."),
                ("cikiyor", "The Company notified the exchange of its decision to voluntarily delist its 5% notes due 2030."),
                ("", "The information set forth in Item 1.01 is incorporated by reference.")):
            self.assertEqual(O.borsa_sozu(f"<html><style>x{{}}</style>{bas}<p>{t}</p>{son}</html>"), beklenen, t)
        self.assertEqual(O.borsa_sozu("<p>Item 8.01 Other Events. The matter is now closed.</p>"), "")

    def test_okuma(self):
        """Her belge bir kez okunur; okunana kadar bildirim sözlükte yoktur."""
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE 'sec:%'")
        self.addCleanup(req.forget)
        s = liste(bil(20260601, madde="3.01"), bil(20180601, madde="3.01"), bil(20260701, madde="8.01"))
        with mock.patch.object(sec, "belge", return_value=b"Item 3.01 The Company is not in compliance with the rule.") as f, mock.patch.object(O.cal, "today", return_value=20261227):
            O.borsa_okuma(s, s.hepsi)
            self.assertEqual(O.borsa_okuma(s, s.hepsi), {s.hepsi[1].no: "uyari"})
        self.assertEqual(f.call_count, 1)                                                                         # beş yıldan eskisi okunmaz

    def test_geciken_rapor(self):
        """Üst üste geciken şirkette arada başka dönemin raporu gelir; eşleşme dönemledir. Dönem yerine bildirimin günü yazılmışsa önceki çeyrek anlaşılır."""
        xs = [bil(20250513, tur="NT 10-Q", donem=20250331), bil(20250812, tur="NT 10-Q", donem=20250630), bil(20251118, tur="10-Q", donem=20250331), bil(20251215, tur="10-Q", donem=20250630), bil(20261204, tur="NT 10-Q", donem=20261204), bil(20261209, tur="10-Q", donem=20261025)]
        g = {o.b.gun: getattr(O.yetisen(o, xs), "gun", None) for o in O.bayraklar(O.olaylar(xs))["gecikme"]}
        self.assertEqual(g, {20250513: 20251118, 20250812: 20251215, 20261204: 20261209})
        self.assertIsNone(O.yetisen(O.olaylar(xs[-2:-1])[0], xs[:-1]))

    def test_yabanci_sirket(self):
        self.assertTrue(O.disli(liste(bil(20260301, tur="20-F", donem=20251231), bil(20260401, tur="6-K"))))
        self.assertFalse(O.disli(liste(bil(20260301, tur="10-K", donem=20251231), bil(20200401, tur="6-K"))))

    def test_sayim(self):
        """Bilançoyla aynı bildirimde ya da bilançonun fiyatlandığı güne düşen öteki maddeler sayılmaz; aynı güne düşen iki bildirim bir kez sayılır."""
        xs = [bil(20261022, madde="2.02,5.02"), bil(20261023, "08:00", madde="5.02"), bil(20260602, "08:30", madde="5.02,7.01"), bil(20260602, "09:00", madde="5.02", no="x"), bil(20190602, madde="5.02")]
        with mock.patch.object(O.cal, "today", return_value=20261227):
            q = O.say(inst.get("US:AAPL") or {"kind": "US", "grp": "ABD", "sym": "US:AAPL", "code": "AAPL", "meta": {}}, xs, fiyat())
        self.assertEqual({k: len(v) for k, v in q.items()}, {"2.02": 1, "5.02": 1, "7.01": 1})
        self.assertAlmostEqual(q["2.02"][0]["r1"], -8)


class Ekran(Dunya):
    SAAT = "2026-12-27 15:00"

    def setUp(self):
        super().setUp()
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE 'sec:%'")
        self.addCleanup(mdb.ex, "DELETE FROM kap")
        self.addCleanup(edgar._cik.clear)
        self.r = hisse("US", "ZTEP", "Tepki Inc.")
        kot(self.r, 50.0, 49.0)
        edgar.numaralar().update({"ZTEP": 99999})
        self.liste = liste(*defter())
        self.f = fiyat()
        for p in (mock.patch.object(edgar, "sirket", lambda sym, wait=8.0: self.liste if edgar.cik(sym) else None), mock.patch.object(O, "fiyatlar", lambda r, start=0: self.f)):
            p.start()
            self.addCleanup(p.stop)

    def ac(self, k, **p):
        x = fn.run(k, dict({"s": "US:ZTEP"}, **p))
        self.assertIsNone(x.get("error"), x.get("error"))
        self.x = x
        return x

    def blok(self, t, bs=None):
        out = []
        for b in self.x["blocks"] if bs is None else bs:
            out += [b] if b["t"] == t else self.blok(t, b.get("blocks") or [])
        return out

    def tablo(self, ad):
        return next(b for b in self.blok("table") if (b["title"] or "").startswith(ad))

    def tepki(self, sonraki=None):
        c = fn.Ctx(fn.REG["ERN"], {"s": "US:ZTEP"})
        c.r, c.sym, c.code = self.r, "US:ZTEP", "ZTEP"
        from bt.fn import _olaydefteri
        bas, bs, var = _olaydefteri.tepki_bolumu(c, sonraki)
        self.x = {"blocks": bas + bs}
        return var

    # --- ERN
    def test_bilanco_tepkisi(self):
        """On bilançonun yedisinde +%8, üçünde −%8; olağan günü %1: ortalama 8, oran 8."""
        with mock.patch.dict(settings.DEFAULTS, {"yorum": True}):                     # cümle yalnız “Yorum cümleleri” açıkken
            self.assertTrue(self.tepki({"er_d": 20270128}))
        self.assertEqual(self.blok("note")[0]["text"], "Son 10 açıklamanın 7'sinde yükseldi; ortalama hareketi %8,0, olağan gününün 8 katı. Sıradaki bilanço 28 Oca 2027 günü bekleniyor; geçmişine göre o gün %8,0 dolayında bir oynama olağan sayılır.")
        g = self.blok("bars")[0]
        self.assertEqual((g["cats"][0], g["cats"][-1], [round(v) for v in g["series"][0]["v"]]), ("2024/06", "2026/09", [r for _, _, r in BILANCO]))
        T = self.tablo("Bilanço günleri")["rows"]
        self.assertEqual((len(T), T[0]["d"], T[0]["p"], T[0]["t"]["v"] if isinstance(T[0]["t"], dict) else T[0]["t"]), (10, 20261022, "2026/09", "16:30 · kapanıştan sonra"))
        self.assertIn("https://www.sec.gov/Archives/edgar/data/99999/", T[0]["b"]["url"])
        z = self.tablo("Tepkinin özeti")
        self.assertEqual((z["rows"][0]["k"], round(z["rows"][0]["ort"], 6)), ("7 / 10", 8))
        self.assertIn("yazı turada da 7 ya da daha çoğunun aynı gelme olasılığı %34", z["note"])

    def test_on_duyuru_isaretli(self):
        self.liste = liste(*defter(), bil(20260716, madde="2.02"))
        self.tepki()
        T = {x["d"]: x["p"] for x in self.tablo("Bilanço günleri")["rows"]}
        self.assertEqual((T[20260716]["v"], T[20260723]), ("2026/06 · ön duyuru", "2026/06"))

    def test_donem_adi(self):
        """1 Ağustos'ta biten çeyrek mali tablolarda temmuz çeyreğidir."""
        from bt.fn import _olaydefteri as E
        self.assertEqual([E._donem(d) for d in (20230401, 20260801, 20261031, 20260103, 0)], ["2023/03", "2026/07", "2026/10", "2025/12", ""])

    def test_az_bilanco(self):
        """Üç açıklamayla cümle kurulmaz; tablo yine gelir ve azlığı söyler."""
        self.liste = liste(*[b for b in defter() if b.gun >= 20260401])
        self.assertTrue(self.tepki())
        self.assertEqual(self.blok("note"), [])
        self.assertIn("Az sayıda açıklama", self.tablo("Tepkinin özeti")["note"])

    def test_yabanci_sirkette_yazilmaz(self):
        """6-K'da konu yazmaz: hangisinin bilanço olduğu bilinmiyorsa tepki hesaplanmaz, nedeni yazar."""
        self.liste = liste(bil(20260301, tur="20-F", donem=20251231), bil(20260401, tur="6-K"))
        self.assertFalse(self.tepki())
        self.assertIn("6-K", self.blok("note")[0]["text"])
        self.assertEqual(self.blok("table"), [])

    def test_gelmeyince(self):
        """Liste beklenirken "alınıyor", kurum geri çevirince adres kutusu; öteki hatada nedeni."""
        for e, t, form in ((errors.Slow(), "SEC'ten alınıyor", 0), (FetchError(errors.BLOCKED, "HTTP 403"), "e-posta adresi", 1), (FetchError(errors.TRANSIENT, "Bağlantı koptu"), "şu an alınamadı", 0)):
            with mock.patch.object(edgar, "sirket", side_effect=e):
                self.assertFalse(self.tepki())
            self.assertIn(t, self.blok("note")[0]["text"])
            self.assertEqual(len(self.blok("form")), form, t)

    def test_yakinda_aciklayacaklar(self):
        """Hesabı olan üstte ve en oynak önce; ötekilerde sayı yerine açılacak ekran yazar."""
        for i in range(12):
            kot(hisse("US", f"U{i}", sz=5), 10.0, 10.0, mcap=1e9 * (i + 1), er_d=20261228 + i % 3, er_when="B")
        mdb.ex("INSERT OR IGNORE INTO wsnap(inst,m,d,data) SELECT id,'US',20261224,'{\"c\": 10}' FROM inst WHERE kind='US' AND code LIKE 'U%'")
        yurtdisi.touch("US")
        t = lambda ort: {"ozet": {"n": 10, "ort": ort, "art": 4, "dus": 6}, "kat": 3.0}
        with mock.patch.object(O, "hazirlar", return_value={"US:U3": t(4.0), "US:U5": t(9.0)}):
            self.ac("ERN", s="", a="ABD")
        self.assertIn("Önümüzdeki 7 günde 12 şirket bilanço açıklayacak; en büyükleri U11, U10 ve U9. Geçmişine göre en çok oynayabilecek olan U5: bilanço günlerinde ortalama %9,0 hareket etti. Hesap 2 şirkette var.", self.x["blocks"][0]["text"])
        r = self.tablo("Önümüzdeki 7 günde")["rows"]
        self.assertEqual([x["sym"] for x in r[:3]], ["US:U5", "US:U3", "US:U11"])
        self.assertEqual((r[0]["v"], r[2]["v"]["t"], r[2]["v"]["cmd"]), (9.0, "aç, hesaplansın", "US:U11 ERN"))

    def test_hazir_olan_hesap(self):
        """Listelerdeki hesap ağa gitmez: bildirim listesi depoda yoksa boş, varsa ekrandaki sayının aynısı."""
        self.assertEqual((O.hazir("US:ZTEP"), O.hazirlar(["US:ZTEP"]), O.tepki_cumlesi("US:ZTEP")), (None, {}, ""))
        O.tepki("US:ZTEP")
        self.assertEqual(O.hazirlar(["US:ZTEP", "US:YOK"])["US:ZTEP"]["ozet"]["art"], 7)
        self.assertEqual(O.tepki_cumlesi("US:ZTEP"), "Son 10 açıklamanın 7'sinde yükseldi; ortalama hareketi %8,0, olağan gününün 8 katı.")

    def test_grafik_isaretleri(self):
        mdb.ex("INSERT INTO bars(inst,d,c,src) VALUES(?,20261224,50,'YH')", self.r["id"])
        q = O.bilanco_gunleri("US:ZTEP")
        self.assertEqual((len(q), q[-1]["d"], q[-1]["k"], q[-1]["t"], q[-1]["cmd"]), (10, 20261023, "F", "Bilanço açıklandı · −%8,0", "US:ZTEP ERN"))
        self.assertEqual(q, sorted(q, key=lambda x: x["d"]))
        self.assertEqual(O.bilanco_gunleri("US:YOK"), [])

    # --- KAP
    def test_olay_defteri(self):
        self.ac("KAP")
        self.assertEqual(self.blok("note")[0]["text"], "Şirket son bir yılda 6 önemli bildirim verdi. Son 5 yılda kırmızı bayrak yok: raporunu geciktirmedi, denetçisini değiştirmedi, eski tablolarını geri çekmedi, borsadan çıkarma uyarısı almadı.")
        T = self.tablo("")["rows"]
        b = next(x for x in T if x["d"] == 20261022)
        self.assertEqual((T[0]["d"], b["ad"]["v"], round(b["r"]["v"]), b["_s"]), (20261023, "Bilanço açıkladı", -8, "b"))
        self.assertNotIn("4", {x["f"] for x in T})
        self.ac("KAP", w="yonetim")
        self.assertEqual([(x["d"], x["ad"]["v"]) for x in self.tablo("")["rows"]], [(20260602, "Yönetici değişikliği ya da ücret kararı")])

    def test_ek_soz(self):
        """ "ZTEP KAP bilanço" süzgeci açar, "ZTEP KAP ücret" adında geçenleri arar; bulunmayan söz boş tabloyla söylenir."""
        self.ac("KAP", a="bilanço")
        self.assertEqual({c["id"]: c["value"] for c in self.x["controls"]}["w"], "bilanco")
        self.ac("KAP", a="ücret")
        self.assertEqual(len(self.tablo("“ücret”")["rows"]), 1)
        self.ac("KAP", a="zürafa")
        self.assertIn("Bu sözün geçtiği bildirim yok", self.tablo("“zürafa”")["empty"])

    def test_kirmizi_bayrak(self):
        """Son bir yılın bayrağı ilk cümlede; kapandıysa nasıl kapandığı da."""
        self.liste = liste(*defter(), bil(20261105, "17:00", "NT 10-Q", donem=20260930), bil(20230105, madde="4.01"), bil(20260210, madde="3.01", no="u"), bil(20260601, madde="3.01", no="k"))
        for no, v in (("u", "uyari"), ("k", "kalkti")):
            cache.write("sec:301:" + no, v)
        self.ac("KAP")
        n = self.blok("note")[0]
        self.assertEqual(n["tone"], "warn")
        self.assertIn("5 Kas 2026 günü raporunu süresinde yetiştiremeyeceğini bildirdi; rapor daha gelmedi. 10 Şub 2026 günü borsadan çıkarma uyarısı aldığını bildirdi; uyarı 1 Haz 2026 günü kalktı.", n["text"])
        k = {x["k"]: (x["v"], x["s"]["v"] if isinstance(x["s"], dict) else x["s"]) for x in self.blok("tiles")[0]["items"]}
        self.assertEqual(k["Geciken rapor"], (20261105, "rapor daha gelmedi"))
        self.assertEqual(k["Denetçi değişikliği"], (20230105, "son 5 yılda 1 kez"))
        self.assertEqual(k["İflas başvurusu"], ("yok", "son 5 yılda"))

    def test_yabanci_sirketin_bayragi(self):
        """6-K'da konu yazmaz: denetçi ya da borsa uyarısı için "yok" denmez, bilinmediği yazar."""
        self.liste = liste(bil(20260301, tur="20-F", donem=20251231), bil(20260401, tur="6-K"), bil(20200101, tur="6-K"))
        self.ac("KAP")
        self.assertEqual([x["k"] for x in self.blok("tiles")[0]["items"]], ["Geciken rapor"])
        self.assertIn("buradan görülemez", self.blok("note")[0]["text"])
        self.assertEqual(len(self.tablo("")["rows"]), 2)                                         # konu bilinmediği için hepsi listelenir

    def test_kap_aramasi_kod_sanilmaz(self):
        """ "KAP dava": KAP'ta geçen söz New York'taki aynı kodlu şirkete gitmez; büyük harfle yazılan kod gider."""
        mdb.ex("INSERT INTO kap(idx,ts,d,title,subject,cls,codes,fold) VALUES(1,'2026-12-24 18:00:00',20261224,'Örnek','Dava','ODA','','ztep davasi')")
        self.ac("KAP", s="", a="ztep")
        self.assertIsNone(self.x.get("sym"))
        self.ac("KAP", s="", a="ZTEP")
        self.assertEqual(self.x["title"], "Olay defteri")

    def test_kayitli_olmayan(self):
        """SEC'e bildirim vermeyen şirket: neden ve açılabilecek ekranlar."""
        kot(hisse("DE", "YOKT.DE"), 10.0, 10.0)
        for k in ("KAP", "OLAY"):
            e = fn.run(k, {"s": "INT:YOKT.DE"})["error"]
            self.assertIn("SEC'e bildirim vermiyor", e["msg"])
            self.assertIn("INT:YOKT.DE N", str(e))
        kot(hisse("US", "ZYOK"), 10.0, 10.0)
        self.assertIn("SEC'in şirket listesinde bulunamadı", fn.run("KAP", {"s": "US:ZYOK"})["error"]["msg"])

    def test_fon(self):
        """Fonun da kurum numarası olabilir ama olay bildirmez: duvar yerine fon ekranı; alarm da kurulmaz."""
        kot(hisse("US", "ZFON", grp="ETF"), 10.0, 10.0)
        edgar.numaralar()["ZFON"] = 88888
        for k in ("KAP", "OLAY"):
            e = fn.run(k, {"s": "US:ZFON"})["error"]
            self.assertIn("borsa yatırım fonudur", e["msg"])
            self.assertIn("US:ZFON DES", str(e))
        self.assertEqual((O.bildirir("US:ZFON"), O.bildirir("US:ZTEP")), (False, True))

    # --- OLAY
    def test_olay_sayimi(self):
        """Bilançoda on olayın onunda olağandan çok oynadı; tek yönetici bildiriminden kural çıkmaz."""
        self.ac("OLAY")
        self.assertEqual(self.blok("note")[0]["text"], "“Bilanço açıkladı” bildirimi son 5 yılda 10 kez geldi. Fiyat ilk gün 10 kez olağan gününden (%1,0) çok oynadı; ortanca hareketi %8,0.")
        T = {x["n"]["v"]: x for x in self.tablo("Hangi bildirim")["rows"]}
        self.assertEqual((T["Bilanço açıkladı"]["o"], round(T["Bilanço açıkladı"]["kat"])), ("10 / 10", 8))
        self.ac("OLAY", a="yönetici")
        self.assertIn("tek örnekten kural çıkmaz", self.blok("note")[0]["text"])
        self.ac("OLAY", a="tavan")
        self.assertIn("“tavan”", self.x["warn"][0])

    def test_oynatmayan_bildirim(self):
        """On iki yönetici bildiriminin hiçbirinde olağandan çok oynamadıysa bunu söyler."""
        ds = [20260105 + 100 * i for i in range(12)]
        self.liste = liste(*[bil(d, "08:00", madde="5.02", no=str(d)) for d in ds])
        self.ac("OLAY")
        self.assertIn("bu bildirimin fiyatı oynattığı söylenemez", self.blok("note")[0]["text"])


class Alarm(Dunya):
    """Şirket SEC'e önemli bildirim verince. Liste depodan okunur; yoklama ayrı iştir."""
    SAAT = "2026-12-23 20:00"                                                                    # çarşamba, New York 15.00

    def setUp(self):
        super().setUp()
        for t in ("alerts", "alert_log"):
            udb.ex(f"DELETE FROM {t}")
            self.addCleanup(udb.ex, f"DELETE FROM {t}")
        eski = udb.rows("SELECT id,syms FROM watch")
        self.addCleanup(lambda: [udb.ex("UPDATE watch SET syms=? WHERE id=?", w["syms"], w["id"]) for w in eski])
        udb.ex("UPDATE watch SET syms=''")
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE 'sec:%'")
        self.addCleanup(edgar._cik.clear)
        for s in (al._sig, al.ERR, al._next):
            s.clear()
        for i, k in enumerate(("ZTEP", "ZIKI")):
            kot(hisse("US", k), 50.0, 49.0)
            edgar.numaralar()[k] = 99999 - i
        for p in (mock.patch.object(al, "refresh", lambda rows: None), mock.patch.object(O, "yokla", lambda ks: False), mock.patch.object(pf, "holdings", lambda *a: [])):
            p.start()
            self.addCleanup(p.stop)
        self.yaz(99999, bil(20261201, madde="5.02"))
        self.yaz(99998)

    def yaz(self, cik, *xs):
        cache.write(f"sec:dos:{cik}", {"ad": "", "sic": "", "ye": "", "sinif": "", "d": [list(b) for b in sorted(xs, key=lambda b: -b.ts)], "eski": []}, "SEC")

    def denetle(self, s):
        self.saat.kur(s)
        al._sig.clear()
        al.run()
        return [r["msg"] for r in udb.rows("SELECT msg FROM alert_log ORDER BY id")]

    def test_yalniz_yenisi_ve_onemlisi(self):
        """Alarmdan önceki bildirim ve olağan belgeler çaldırmaz; önemli olan bir kez çaldırır."""
        i = al.create("US:ZTEP", "sec")
        self.assertEqual((al.get(i)["repeat"], al.text(al.get(i))), (1, "ZTEP: SEC'e önemli bildirim verince"))
        self.assertEqual(self.denetle("2026-12-23 20:30"), [])
        x = [bil(20261201, madde="5.02"), bil(20261223, "16:10", madde="7.01"), bil(20261223, "16:20", "4")]
        self.yaz(99999, *x)
        self.assertEqual(self.denetle("2026-12-23 21:30"), [])
        x += [bil(20261223, "16:40", madde="4.02,9.01")]
        self.yaz(99999, *x)
        for _ in range(2):
            self.assertEqual(self.denetle("2026-12-23 22:00"), ["ZTEP: Eski tablolarına güvenilmemesini istedi"])
        self.assertEqual(udb.val("SELECT sym FROM alert_log"), "US:ZTEP")

    def test_izleme_listesi(self):
        """Sembolsüz alarm izleme listesi ve portföydeki ABD hisselerinin hepsine bakar; bildirim hangi hisseninse onun adıyla gelir."""
        udb.ex("INSERT INTO watch(name,ord,syms) VALUES('Tepki',99,'EQ:THYAO,US:ZIKI')")
        self.addCleanup(udb.ex, "DELETE FROM watch WHERE name='Tepki'")
        with mock.patch.object(pf, "holdings", lambda *a: [{"sym": "US:ZTEP"}, {"sym": "NAKIT:TRY"}]):
            self.assertEqual(O.izlenenler(), ["US:ZTEP", "US:ZIKI"])
            i = al.create("", "sec")
            self.assertIn("2 hisse izleniyor", al.look(al.get(i))["t"])
            self.yaz(99998, bil(20261223, "16:40", madde="1.03"))
            self.assertEqual(self.denetle("2026-12-23 22:00"), ["ZIKI: İflas başvurusu yaptı"])
        self.assertEqual(udb.val("SELECT sym FROM alert_log"), "US:ZIKI")
        self.assertEqual(al.fault(al.get(i)), "")
        self.assertIsNone(fn.run("ALRT", {"f": "sec"}).get("error"))

    def test_yalniz_secli_sirkette(self):
        kot(hisse("DE", "YOKT.DE"), 10.0, 10.0)
        for s in ("INT:YOKT.DE", "EQ:THYAO"):
            if inst.get(s):
                with self.assertRaises(UserError):
                    al.create(s, "sec")
        self.assertEqual(len(al.past("US:ZTEP", "sec", "~", "")), 1)


class Yoklama(Dunya):
    def test_kurumun_saatleri(self):
        """İş günü 6.00–22.00 arası belge alınır; gece ve hafta sonu son kapanıştan bu yana bir kez sorulur."""
        for s, beklenen in (("2026-12-23 20:00", "23.12 15:00"), ("2026-12-24 04:00", "23.12 22:00"), ("2026-12-24 09:00", "23.12 22:00"), ("2026-12-26 20:00", "25.12 22:00"), ("2026-12-28 08:00", "25.12 22:00")):
            self.saat.kur(s)
            self.assertEqual(O._kabul(edgar.yerel(time.time())).strftime("%d.%m %H:%M"), beklenen, s)

    def test_en_cok_otuz_sirket(self):
        self.addCleanup(mdb.ex, "DELETE FROM kv WHERE k LIKE 'sec:%'")
        self.addCleanup(edgar._cik.clear)
        self.addCleanup(req.forget)
        ks = [f"ZT{i}" for i in range(40)]
        for i, k in enumerate(ks):
            hisse("US", k)
            edgar.numaralar()[k] = 900000 + i
        self.saat.kur("2026-12-23 20:00")
        mdb.ex("INSERT INTO kv(k,v,fetched,as_of,src) VALUES('sec:dos:900000',?,?,'','SEC')", cache.pack({}), time.time() - 60)
        soru = []
        with mock.patch.object(edgar, "sirket", lambda sym, wait=8.0: soru.append(sym)):
            self.assertTrue(O.yokla(["US:" + k for k in ks]))
            req.settle(["sec:izle"], 10)
        self.assertEqual((len(soru), "US:ZT0" in soru, soru[0]), (29, False, "US:ZT1"))             # ilki bir dakika önce alınmış


if __name__ == "__main__":
    unittest.main()

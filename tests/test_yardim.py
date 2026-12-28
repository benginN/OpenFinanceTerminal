"""Rehber ve ekran yardımları: her ekranın kaydı var, bölümler ve arama doğru yeri açıyor.

Kayıtlardaki komutların gerçekten çalıştığını ve anlatılan seçeneklerin ekranda bulunduğunu ekran gezgini denetler (test_ekranlar, bt/fn/_gez.py).
"""
import re
import unittest
from unittest import mock

from bt import fn
from bt.core import db, settings
from bt.fn import _komut as K
from bt.fn import yardim as Y
from bt.model import inst

db.init()
fn.load_all()
inst.load_world()


def bloklar(bs):
    for b in bs or []:
        if b["t"] in ("row", "stack"):
            yield from bloklar(b["blocks"])
        else:
            yield b


def yaz(*soz, **p):
    return fn.run("HELP", dict(p, a=" ".join(soz)))


class Kayit(unittest.TestCase):
    def test_her_ekranin_kaydi_var(self):
        self.assertEqual(sorted(set(fn.REG) - set(Y.SCREENS)), [], "bt/fn/yardim.py SCREENS içine bu ekranlar için kayıt yaz (biçimi: docs/arayuz.md, Yardım kaydı)")
        self.assertEqual(sorted(set(Y.SCREENS) - set(fn.REG)), [], "böyle bir ekran yok")

    def test_kayitlar_dolu(self):
        for k, x in Y.SCREENS.items():
            with self.subTest(k=k):
                self.assertEqual(set(x) - {"what", "read", "opts", "yab", "care", "see", "demo"}, set())
                self.assertGreater(len(x["what"]), 30)
                self.assertGreaterEqual(len(x["read"]), 1)
                self.assertTrue(all(len(q) == 2 and all(q) for q in [*x["read"], *x.get("opts", ()), *x.get("demo", ())]))
                self.assertEqual([z for z in x.get("see", "").split() if z not in fn.REG], [])
                self.assertNotIn(k, x.get("see", "").split())

    def test_komutlar_var_olan_ekrana_gider(self):
        """Sembolden bağımsız denetim: yazılan ekran kodları kayıtlı mı? Sembollerle birlikte çalıştırmayı gezgin yapar."""
        kom = [x[2] for part in (Y.START, Y.KEYS, Y.DATA, Y.TROUBLE, Y.TERMS) for _, xs in part for x in xs if x[2]] + [c for _, xs in Y.TASKS for _, c, _ in xs] + [c for x in Y.SCREENS.values() for c, _ in x.get("demo", ())]
        metin = [t for x in Y.SCREENS.values() for t in [x["what"], x.get("yab", ""), x.get("care", ""), *(v for _, v in [*x["read"], *x.get("opts", ())])]] + [x[1] for part in (Y.START, Y.KEYS, Y.DATA, Y.TROUBLE, Y.TERMS) for _, xs in part for x in xs]
        kom += [c for t in metin for c in re.findall(r"`([^`]+)`", t)]
        self.assertGreater(len(kom), 300)
        kod = re.compile(r"[A-Z0-9]{2,8}")
        for c in kom:
            if K.parse(c)[0] is None:                                    # yalnız sembol ya da günlük söz
                self.assertTrue(kod.fullmatch(c) or "/" in c or K.phrase(c) or c.islower(), c)
        for t in metin:
            self.assertEqual(t.count("`") % 2, 0, t)

    def test_olcu(self):
        self.assertGreaterEqual(sum(len(xs) for _, xs in Y.TASKS), 25)
        adlar = [x[0] for _, xs in Y.TERMS for x in xs]
        self.assertGreaterEqual(len(adlar), 60)
        self.assertEqual(len(adlar), len(set(adlar)))


class Alanlar(unittest.TestCase):
    def test_birim_olcegi_soyler(self):
        """FLDS: puanın ölçeği yazar, yüzde farkı “yüzde puan”dır, oran olan beta ve korelasyon birimsizdir."""
        u = {r["id"]: r["u"] for r in fn.run("FLDS", {})["blocks"][0]["rows"]}
        for k, x in {"rsi": "0–100 puan", "score": "0–100 puan", "s_deger": "0–100 puan", "s_momentum": "0–100 puan", "f": "0–9 puan", "yab_w": "yüzde puan", "yab_m": "yüzde puan", "beta": "", "corr": "", "gc": "", "y1": "%", "fk": "kat"}.items():
            self.assertEqual(u[k], x, k)


class Rehber(unittest.TestCase):
    def test_sembolsuz_ne_gelir(self):
        """Sembol yazılmayınca ne geldiği ekrana göredir: ALRT bütün piyasayı değil, kullanıcının kayıtlarını açar."""
        for k, x in (("ALRT", "kendi kayıtların gelir"), ("KAP", "bütün piyasa gelir"), ("EMT", "ekranın geneli açılır"), ("PORT", "Gerekmez.")):
            self.assertIn(x, str(yaz(k)["blocks"]), k)

    def test_bolumler(self):
        for k, ad in Y.SECTIONS.items():
            r = yaz(k)
            self.assertIsNone(r.get("error"), k)
            self.assertEqual((r["controls"][0]["value"], r["sub"]), (k, ad))
        self.assertEqual(yaz()["controls"][0]["value"], "başlangıç")
        for soz, k in (("sözlük", "terimler"), ("kısayol", "kısayollar"), ("KISAYOLLAR", "kısayollar"), ("sorular", "görevler"), ("sorun", "sorunlar"), ("bütün ekranlar", "ekranlar"), ("renkler", "veriler")):
            self.assertEqual(yaz(soz)["controls"][0]["value"], k, soz)

    def test_ekran_yardimi(self):
        for k, f in fn.REG.items():
            r = yaz(k)
            self.assertEqual((r.get("error"), r["title"]), (None, f.title if k == "DURUM" else f"{k}: {f.title}"), k)          # “DURUM: Durum: …” yazmaz
        for soz in ("grafik", "gp"):
            self.assertIn("GP: ", yaz(soz)["title"], soz)
        for yazi, a in (("HELP GP", "GP"), ("GP HELP", "GP"), ("yardım grafik", "grafik"), ("YARDIM", ""), ("GP ?", "GP")):
            self.assertEqual(K.parse(yazi), ("HELP", "", a), yazi)

    def test_kayitsiz_ekran_da_acilir(self):
        """Kaydı henüz yazılmamış ekranın yardımı tanıtım cümlesi ve örneğiyle açılır."""
        x = Y.SCREENS.pop("GP")
        try:
            r = yaz("GP")
            self.assertIsNone(r.get("error"))
            self.assertIn(fn.REG["GP"].desc, str(r["blocks"]))
        finally:
            Y.SCREENS["GP"] = x

    def test_arama(self):
        ilk = lambda q: next(bloklar(yaz(q=q)["blocks"]))["items"][0]
        for q, ad in (("f/k", "F/K"), ("fk nedir", "F/K"), ("F/K", "F/K"), ("rsi", "RSI"), ("bileşik faiz", "Basit ve bileşik faiz"), ("zımni oynaklık", "Örtük (zımni) oynaklık"), ("vwap", "AOF")):
            self.assertEqual(ilk(q)["k"], ad, q)
        r = yaz(q="ucuz")
        self.assertIn("Bir hisse ucuz mu, pahalı mı?", str(r["blocks"]))
        self.assertEqual(r["controls"][0]["value"], "ara")
        r = yaz(q="qwxyz")
        self.assertIsNone(r.get("error"))
        self.assertIn("geçmiyor", str(r["blocks"]))
        self.assertEqual(yaz("qwxyz")["controls"][1]["value"], "qwxyz")          # "HELP qwxyz" da arama olarak açılır
        for q in ("'", "%", "/", "?", "ğ" * 300, "<b>"):
            self.assertIsNone(yaz(q=q).get("error"), q)

    def test_davet(self):
        """Fiyat kaynağı kapalıyken ana ekranın tepesinde nasıl açılacağı yazar; açılınca not kalkar."""
        from bt.fn import _kaynaksec
        with mock.patch.object(_kaynaksec, "kart", lambda: None):
            with mock.patch.object(_kaynaksec, "fiyat_yok", lambda: {"t": "note", "text": "kapalı"}):
                self.assertEqual(Y.invite()["text"], "kapalı")
            with mock.patch.object(_kaynaksec, "fiyat_yok", lambda: None):
                self.assertIsNone(Y.invite())


if __name__ == "__main__":
    unittest.main()

"""Çeviri: sözlük eksiksiz mi, yer tutucular tutuyor mu, doldurulmuş cümle kalıbını buluyor mu, sayı ve tarih, ölçüt yazımı, yanıtın dolaşılması."""
import json
import re
import unittest
from unittest import mock

from bt import dil, fn
from bt.dil import topla

fn.load_all()
YER = re.compile(r"\{(\d+)(?:\|[^{}]*)?\}")
KOD = re.compile(r"`([^`]+)`")
OTEKI = [k for k in dil.diller() if k != dil.KAYNAK]              # çevirisi olan diller
KALIP = {topla.kimlik(m): m for m in topla.hepsi()}


def sozluk(kod):
    """{kimlik[@EKRAN]: çeviri}, daha birleştirilmemiş dosyalarla"""
    return dict(dil._json(kod), **dil._ek_sozluk(kod)[1])


class Sozluk(unittest.TestCase):
    def test_ingilizce_eksiksiz(self):
        """Yeni yazı eklenince İngilizcesi de yazılır: bt/dil/yeni/<iş>.en.json, {"Türkçe kalıp": "English"}"""
        en = sozluk("en")
        yok = [f"{json.dumps(m, ensure_ascii=False)}  ← {topla.hepsi()[m][0]}" for i, m in KALIP.items() if i not in en and not re.fullmatch(r"[\W\d]*[A-Z]*%?\d*d?[\w.]*\.json", m)]
        self.assertEqual(yok[:12], [], f"{len(yok)} yazının İngilizcesi yok")

    def test_yer_tutucular(self):
        for kod in OTEKI:
            kotu = []
            for i, v in sozluk(kod).items():
                m = KALIP.get(i.split("@")[0])
                if m is None:
                    continue
                a, b = set(YER.findall(m)), set(YER.findall(v))
                if not b <= a:
                    kotu.append((m[:80], v[:80], sorted(b - a)))
                artik = YER.sub("", v).replace("{{", "").replace("}}", "")
                if "{" in artik and "{" not in YER.sub("", m).replace("{{", "").replace("}}", ""):
                    kotu.append((m[:80], v[:80], "kapanmamış ayraç"))
            self.assertEqual(kotu[:8], [], f"{kod}: {len(kotu)} çeviride yer tutucu bozuk")

    def test_bos_ceviri_yok(self):
        for kod in OTEKI:
            self.assertEqual([KALIP.get(i.split("@")[0], i) for i, v in sozluk(kod).items() if not v.strip()][:5], [], kod)

    def test_komutlar_calisir(self):
        """Yardım metnindeki `GP`, `EQS` gibi komutlar çeviride de var olan bir ekranı gösterir."""
        for kod in OTEKI:
            kotu = []
            for i, v in sozluk(kod).items():
                m = KALIP.get(i.split("@")[0])
                if m is None or "`" not in m:
                    continue
                a, b = KOD.findall(m), KOD.findall(v)
                if len(a) != len(b):
                    kotu.append((m[:90], a, b))
                    continue
                ek = lambda xs: sorted(w for x in xs for w in x.split() if w in fn.REG)
                if ek(a) != ek(b):
                    kotu.append((m[:90], a, b))
            self.assertEqual(kotu[:6], [], f"{kod}: {len(kotu)} çeviride komut değişmiş")


class Motor(unittest.TestCase):
    def setUp(self):
        self.d = dil.yukle("en")

    def test_doldurulmus_cumle_bulunur(self):
        """Boşlukları sayıyla dolmuş her cümle kendi kalıbını bulup çevrilir."""
        dolu, kayip = 0, []
        for i, m in sorted(KALIP.items())[::9]:
            ks = sorted(set(YER.findall(m)), key=int)
            if not ks or len(re.sub(r"\{\d+\}|[\W\d_]+", "", m)) < 12:                     # birkaç harflik kalıpta ayırt edecek söz yok
                continue
            s = YER.sub(lambda x: f"{int(x[1]) + 2}", m)
            dolu += 1
            if self.d.metin(s) == s and self.d.ceviri.get(i) != m:
                kayip.append(s[:110])
        self.assertGreater(dolu, 200)
        self.assertLessEqual(len(kayip), dolu // 50, kayip[:8])

    def test_sayi_ve_tarih(self):
        for a, b in (("24 Aralık 2026", "24 December 2026"), ("24 Ara 2026", "24 Dec 2026"), ("%12,5", "12.5%"), ("1.234,56", "1,234.56"), ("−%3,2", "−3.2%")):
            self.assertEqual(self.d.metin(a), b)

    def test_cogul(self):
        """Tekil ve çoğul boşluktaki sayıya göre seçilir."""
        ks = [(i, m) for i, m in KALIP.items() if re.search(r"\{(\d+)\|", self.d.ceviri.get(i, "")) and len(set(YER.findall(m))) == 1 and re.search(r"\{0\} ", m)]
        self.assertTrue(ks)
        ayri = sum(1 for _, m in ks if self.d.metin(m.replace("{0}", "1")).replace("1", "#") != self.d.metin(m.replace("{0}", "7")).replace("7", "#"))
        self.assertGreater(ayri, len(ks) * 0.8)

    def test_bilinmeyen_metin_kalir(self):
        for s in ("Zzz qqq www", "THYAO", "https://example.com/a?b=1", ""):
            self.assertEqual(self.d.metin(s), s)

    def test_baskasinin_sozu_yarim_cevrilmez(self):
        for s in ("Ham petrol ve petrol ürünleri taşımacılığı", "Ditaş Deniz İşletmeciliği ve Tankerciliği A.Ş."):
            self.assertEqual(self.d.metin(s), s)
        self.assertEqual(self.d.metin("THYAO ve GARAN"), "THYAO and GARAN")

    def test_abd_kod_sayilmaz(self):
        o = dil.out({"t": "kv", "title": "Şirket", "items": [["Ülke", "ABD"], ["Kod", "THYAO"]]}, "en")
        self.assertEqual(o["items"], [["Country", "US"], ["Code", "THYAO"]])

    def test_sayiyla_baslayan_cumle(self):
        """Boşlukla başlayan kalıp bir önceki cümleyi yutmaz: "… çok. 2025 kârının %67'si temettüye gitti." """
        v = self.d.metin("Karşılığı yok: ödenen, hem kârdan hem serbest nakitten çok. 2025 kârının %67'si temettüye gitti.")
        self.assertEqual(v, "It is not covered: more was paid out than either profit or free cash flow. 67% of 2025 profit went to the dividend.")


class Yanit(unittest.TestCase):
    def test_kaynak_dilde_dokunulmaz(self):
        v = {"fn": "X", "blocks": [{"t": "note", "text": "Son"}]}
        self.assertIs(dil.out(v, "tr"), v)

    def test_kullanicinin_sozu_cevrilmez(self):
        v = dil.out({"blocks": [{"t": "table", "title": "Son", "cols": [{"id": "a", "label": "Ad", "f": "str"}], "rows": [{"a": dil.Ham("Fiyat")}, {"a": "Fiyat"}]}]}, "en")
        t = v["blocks"][0]
        self.assertEqual([t["cols"][0]["label"], t["rows"][0]["a"], t["rows"][1]["a"]], ["Name", "Fiyat", "Price"])

    def test_sembol_sozcuk_sayilmaz(self):
        """Isı haritasında ADI "Name", NET "Net" olmaz."""
        for k in ("ADI", "NET", "MAR", "SPOT"):
            x = dil.out({"t": "treemap", "items": [{"l": k, "sym": "US:" + k, "g": "Teknoloji"}]}, "en")["items"][0]
            self.assertEqual((x["l"], x["g"]), (k, "Technology"))

    def test_grafigin_olaylari(self):
        """Olayın yazısı çevrilir; tür harfi, komut ve kapalı türler olduğu gibi kalır."""
        x = {"d": 20260730, "k": "B", "cmd": "US:AAPL ERN", "t": "Sonuçlarını açıkladı, kapanıştan sonra; ilk seans −%7,35"}
        v = dil.out({"blocks": [{"t": "line", "olay": {"v": [x], "kapali": ["T"]}}, {"t": "custom", "data": {"ev": {"v": [dict(x, k="X", t="−%7,35, kendi olağan günlük hareketinin 4,1 katı")], "kapali": []}}}]}, "en")["blocks"]
        self.assertEqual(v[0]["olay"], {"v": [dict(x, t="Results released after the close; first session −7.35%")], "kapali": ["T"]})
        self.assertEqual(v[1]["data"]["ev"]["v"][0], dict(x, k="X", t="−7.35%, 4.1 times its normal daily move"))

    def test_kod_ve_baglanti_kalir(self):
        v = dil.out({"blocks": [{"t": "tiles", "items": [{"k": "Son", "v": 3, "cmd": "THYAO GP"}]}], "controls": [{"id": "p", "label": "Dönem", "options": [["ay", "Ay"], ["yil", "Yıl"]], "value": "ay"}]}, "en")
        self.assertEqual(v["blocks"][0]["items"][0]["cmd"], "THYAO GP")
        self.assertEqual([x[0] for x in v["controls"][0]["options"]], ["ay", "yil"])
        self.assertEqual([x[1] for x in v["controls"][0]["options"]], ["Month", "Year"])

    def test_ekranlarda_turkce_kalmaz(self):
        """Veri istemeyen ekranlar baştan sona İngilizce."""
        TR = re.compile(r"\b(ve|için|ile|değil|yok|göre|sonra|önce|bütün|yalnız|ekran|sütun|ayar)\b")
        for k in ("HELP", "AYAR", "FLDS"):
            kalan = []

            def gez(x, y=""):
                if isinstance(x, dict):
                    for a, b in x.items():
                        if a not in dil.ATLA:
                            gez(b, y + "." + a)
                elif isinstance(x, (list, tuple)):
                    for b in x:
                        gez(b, y)
                elif isinstance(x, str) and " " in x and TR.search(x):           # boşluksuz olan seçeneğin kodudur
                    kalan.append((y, x[:120]))
            gez(json.loads(json.dumps(dil.out(fn.run(k, {}), "en"), ensure_ascii=False)))
            self.assertEqual(kalan[:5], [], k)


class Yazim(unittest.TestCase):
    """Ölçüt ve kural kendi dilinde yazılır; program hep aynı yazımla saklar."""

    def setUp(self):
        self.eski = mock.patch.object(dil, "secili", lambda: "en")
        self.eski.start()
        self.addCleanup(self.eski.stop)

    def test_olcut_gidis_donus(self):
        for ic in ("fk<0.7*sek(fk) & sektor=Bankacılık", "fk<10 & roe>20"):
            dis = dil.olcut(ic)
            self.assertNotEqual(dis, ic)
            self.assertEqual(dil.oku(dis).replace(" ", ""), ic.replace(" ", ""), dis)
        self.assertEqual(dil.oku("mcap>5,000,000,000 & pe<7.125").replace(" ", ""), "mcap>5000000000&fk<7.1250")

    def test_kural(self):
        self.assertEqual(dil.kural("kapanis > sma(200)"), "close > sma(200)")


if __name__ == "__main__":
    unittest.main()

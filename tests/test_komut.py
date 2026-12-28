"""Komut satırı: günlük sözler, ekli yazımlar, yazım yanlışı. Uydurma piyasada (tests/ornek.py) ayrı süreçte çalışır."""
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
from bt.fn import _komut as K
from bt.model import inst
fn.load_all()
inst.upsert([{"kind": k, "code": c, "name": n, "ccy": "USD", "grp": g, "meta": {"sz": sz}} for k, c, n, g, sz in (
    ("EQ", "DUNYH", "Dünya Holding A.Ş.", "Yıldız", 3), ("INT", "SAP.DE", "SAP SE", "DE", 6), ("INT", "VOW3.DE", "Volkswagen AG", "DE", 5), ("INT", "7203.T", "Toyota Motor Corp.", "JP", 6), ("INT", "8015.T", "Toyota Tsusho Corp.", "JP", 5), ("INT", "0700.HK", "Tencent Holdings Ltd.", "HK", 6),
    ("INT", "005930.KS", "Samsung Electronics Co.", "KR", 6), ("INT", "NOVO-B.CO", "Novo Nordisk A/S", "DK", 6), ("INT", "VOD.L", "Vodafone Group plc", "GB", 5), ("INT", "NESN.SW", "Nestlé SA", "CH", 6), ("INT", "SAP.TO", "Saputo Inc.", "CA", 4),
    ("US", "BRK.B", "Berkshire Hathaway Inc.", "ABD hissesi", 6), ("US", "SISE", "Sisecam Resources LP", "ABD hissesi", 2), ("US", "TOYO", "TOYO Co., Ltd", "ABD hissesi", 1), ("US", "APLE", "Apple Hospitality REIT, Inc.", "ABD hissesi", 4), ("EQ", "YDKPR", "Yedek Parça Sanayi", "Yıldız", 2), ("US", "USA", "Liberty All-Star", "ABD fonu", 1))])
V = json.loads(sys.stdin.read())
K.phrase('x')
print(json.dumps({'coz': [K.solve(t, s) for t, s in V['coz']], 'oner': [K.suggest(t, s) for t, s in V['oner']], 'soz': [[x, c, K.solve(x, 'EQ:THYAO'), K.parse(c)] for x, c in K._soz.items()]}))
"""
COZ = {   # yazılan → (ekran, sembol, ek)
    "THYAO GP": ("GP", "EQ:THYAO", ""), "gp thyao 5y": ("GP", "EQ:THYAO", "5y"), "THYAO": ("DES", "EQ:THYAO", ""), "THYAO/XU100": ("DES", "THYAO/XU100", ""), "fk<10": ("EQS", "", "fk<10"),
    "faiz": ("MAC", "", "faiz"), "faiz oranları": ("MAC", "", "faiz"), "piyasa": ("TOP", "", ""), "borsa bugün nasıl": ("TOP", "", ""), "yükselenler": ("MOST", "", ""), "en çok düşen hisseler": ("MOST", "", ""), "tarayıcı": ("EQS", "", ""),
    "hisse": ("EQS", "", ""), "ayarlar": ("AYAR", "", ""), "kişiselleştir": ("AYAR", "", ""), "koyu tema": ("AYAR", "", ""), "favoriler": ("AYAR", "", "favoriler"), "favorilerim": ("AYAR", "", "favoriler"), "düzen": ("AYAR", "", "düzenler"), "kısayollarım": ("AYAR", "", "kısayollar"), "kısayollar": ("HELP", "", "kısayollar"), "ayarları sıfırla": ("AYAR", "", "taşıma ve erişim"), "dolar": ("DES", "FX:USDTRY", ""), "DOLAR KURU": ("DES", "FX:USDTRY", ""), "dolar kaç lira": ("DES", "FX:USDTRY", ""), "euro": ("DES", "FX:EURTRY", ""), "eurobond": ("EUB", "", ""),
    "altın VIOP": ("VIOP", "CMD:GRAMALTIN", ""), "altın OMON": ("OMON", "CMD:GRAMALTIN", ""), "altın vadeli": ("VIOP", "CMD:GRAMALTIN", ""), "euro VIOP": ("VIOP", "FX:EURTRY", ""), "altın haber": ("N", "", "altın"),          # ekranın takma adı aynı zamanda sembol
    "altın": ("EMT", "", "altın"), "altın fiyatı": ("EMT", "", "altın"), "altın ne kadar oldu?": ("EMT", "", "altın"), "altın GP": ("GP", "CMD:GRAMALTIN", ""), "altın grafiği": ("GP", "CMD:GRAMALTIN", ""),
    "garanti": ("DES", "EQ:GARAN", ""), "garanti grafiği": ("GP", "EQ:GARAN", ""), "türk hava yolları grafik": ("GP", "EQ:THYAO", ""), "GP türk hava yolları": ("GP", "EQ:THYAO", ""), "thyao'nun bilançosu": ("FA", "EQ:THYAO", ""),
    "garanti hedef fiyat": ("ANR", "EQ:GARAN", ""), "garanti temettü": ("DVD", "EQ:GARAN", ""), "temettü verenler": ("DVD", "", ""), "temettü takvimi": ("CACS", "", ""), "KAP temettü": ("KAP", "", "temettü"), "temettü KAP": ("KAP", "", "temettü"), "KAP bilanço": ("KAP", "", "bilanço"), "bilanço KAP": ("KAP", "", "bilanço"), "haber bilanço": ("N", "", "bilanço"), "döviz grafiği": ("GP", "FX:USDTRY", ""), "OLAY bilanço": ("OLAY", "", "bilanço"),
    "portföyüm": ("PORT", "", ""), "alarmlarım": ("ALRT", "", ""), "GRAFİK thyao": ("GP", "EQ:THYAO", ""), "yardım": ("HELP", "", ""), "HELP GP": ("HELP", "", "GP"), "GP HELP": ("HELP", "", "GP"), "yardım grafik": ("HELP", "", "grafik"), "GP?": ("HELP", "", "GP"),
    "yedek al": ("AYAR", "", "taşıma ve erişim"), "yedekle": ("AYAR", "", "taşıma ve erişim"), "yedeği geri yükle": ("AYAR", "", "taşıma ve erişim"), "yedek parça": ("DES", "EQ:YDKPR", ""),
    "MC THYAO GARAN altın": ("MC", "", "THYAO GARAN altın"), "THYAO GARAN MC": ("MC", "THYAO GARAN", ""), "THYAO HP haftalık": ("HP", "EQ:THYAO", "haftalık"),
    "100 dolar kaç tl": ("FX", "", "100 USD TRY"), "SEKT Gıda ve içecek": ("SEKT", "", "Gıda ve içecek"), "bankacılık": ("SEKT", "", "Bankacılık"), "THYAO GARAN altın COMP": ("COMP", "THYAO GARAN altın", ""), "para piyasası": ("FON", "", "para piyasası"),
    "XU100 YAB": ("YAB", "", "XU100"), "TAVAN XU100": ("TAVAN", "", "XU100"), "XU030 LIKI": ("LIKI", "", "XU030"), "XU100 SKOR": ("SKOR", "", "XU100")}
YABANCI = {   # kod, Bloomberg yazımı, ad
    "SAP.DE": ("DES", "INT:SAP.DE", ""), "NOVO-B.CO": ("DES", "INT:NOVO-B.CO", ""), "0700.HK": ("DES", "INT:0700.HK", ""), "700.HK": ("DES", "INT:0700.HK", ""), "7203.T": ("DES", "INT:7203.T", ""), "5930.KS": ("DES", "INT:005930.KS", ""),
    "BRK.B": ("DES", "US:BRK.B", ""), "BRK/B": ("DES", "US:BRK.B", ""), "SAP GY": ("DES", "INT:SAP.DE", ""), "7203 JT": ("DES", "INT:7203.T", ""), "AAPL US": ("DES", "US:AAPL", ""), "VOD LN": ("DES", "INT:VOD.L", ""), "7203": ("DES", "INT:7203.T", ""),
    "apple": ("DES", "US:AAPL", ""), "toyota": ("DES", "INT:7203.T", ""), "samsung": ("DES", "INT:005930.KS", ""), "nestle": ("DES", "INT:NESN.SW", ""), "volkswagen": ("DES", "INT:VOW3.DE", ""), "tencent": ("DES", "INT:0700.HK", ""),
    "toyota grafiği": ("GP", "INT:7203.T", ""), "GP volkswagen": ("GP", "INT:VOW3.DE", ""), "SAP GY GP 5y": ("GP", "INT:SAP.DE", "5y"), "SISE": ("DES", "EQ:SISE", ""), "SISE US": ("DES", "US:SISE", ""),
    "AAPL KAP": ("KAP", "AAPL", ""), "apple olay": ("OLAY", "US:AAPL", ""), "toyota kap": ("KAP", "INT:7203.T", "")}
YER = {   # ülke, şehir, borsa; yanında ekran
    "almanya": ("MKT", "", "m=DE"), "japonya borsası": ("MKT", "", "m=JP"), "amerika": ("MKT", "", "m=US"), "abd": ("MKT", "", "m=US"), "usa": ("MKT", "", "m=US"), "londra": ("MKT", "", "m=GB"), "hong kong": ("MKT", "", "m=HK"), "alman hisseleri": ("MKT", "", "m=DE"),
    "mısır borsası": ("MKT", "", "m=EG"), "türkiye": ("TOP", "", ""), "borsa istanbul": ("TOP", "", ""), "yükselenler almanya": ("MOST", "", "ALMANYA"), "DVD ABD": ("DVD", "", "ABD"), "ERN JAPONYA": ("ERN", "", "JAPONYA"), "SKOR ABD": ("SKOR", "", "ABD"), "SEKT ABD teknoloji": ("SEKT", "", "ABD teknoloji"),
    "abd bilançolar": ("ERN", "", "ABD"), "almanya karne": ("SKOR", "", "ALMANYA"), "DVD dünya": ("DVD", "", "dünya"), "SEKT dünya enerji": ("SEKT", "", "dünya enerji"), "DUNYH DVD": ("DVD", "EQ:DUNYH", ""), "almanya'da en çok düşenler": ("MOST", "", "ALMANYA"), "harita japonya": ("IMAP", "", "JAPONYA"),
    "tarayıcı abd": ("EQS", "", "ABD"), "almanya fk<10": ("EQS", "", "ALMANYA fk<10"), "güney kore hareketliler": ("MOST", "", "GÜNEY KORE"),
    "almanya haberleri": ("N", "", "ALMANYA"), "haberler japonya": ("N", "", "JAPONYA"), "türkiye haberleri": ("N", "", ""), "abd enflasyon haberleri": ("N", "", "abd enflasyon"), "fed haberleri": ("N", "", "fed"),
    "toyota haberleri": ("N", "INT:7203.T", ""), "garanti haberleri": ("N", "EQ:GARAN", "")}
SORU = {   # gündelik soru ve karşılaştırmalar
    "beta nedir": ("HELP", "", "beta"), "f/k nedir": ("HELP", "", "f/k"), "temettü nedir": ("HELP", "", "temettü"), "thyao nedir": ("DES", "EQ:THYAO", ""), "apple nedir": ("DES", "US:AAPL", ""), "sharpe": ("HELP", "", "sharpe"), "kaldıraç": ("HELP", "", "kaldıraç"),
    "apple kaç dolar": ("DES", "US:AAPL", ""), "gram altın kaç tl": ("EMT", "", "altın"), "bist 100 kaç puan": ("DES", "IDX:XU100", ""), "apple f/k": ("DES", "US:AAPL", ""), "apple piyasa değeri": ("DES", "US:AAPL", ""), "thyao pd/dd": ("DES", "EQ:THYAO", ""), "thyao rsi": ("TA", "EQ:THYAO", ""),
    "garanti temettü verimi": ("DVD", "EQ:GARAN", ""), "thyao kâr": ("FA", "EQ:THYAO", ""), "thyao borç": ("BORC", "EQ:THYAO", ""), "thyao teknik analiz": ("TA", "EQ:THYAO", ""), "thyao temettü ne zaman": ("DVD", "EQ:THYAO", ""), "thyao al mı sat mı": ("ANR", "EQ:THYAO", ""),
    "apple vs toyota": ("COMP", "", "AAPL 7203.T"), "thyao mu garan mı": ("COMP", "", "THYAO GARAN"), "garanti apple karşılaştır": ("COMP", "", "GARAN AAPL"), "thyao garan": ("COMP", "", "THYAO GARAN"), "borsa mı mevduat mı": ("COMP", "", "XU100 MEVDUAT"),
    "thyao neden düşüyor": ("NEDEN", "EQ:THYAO", ""), "borsa neden düştü": ("GUN", "", ""), "dolar yükselir mi": ("ECFC", "", ""), "altın düşer mi": ("EMT", "", "altın"), "altın yorumları": ("EMT", "", "altın"), "hangi hisse alınır": ("SKOR", "", ""),
    "bugün borsa açık mı": ("BORS", "", ""), "borsa ne zaman açılıyor": ("BORS", "", ""), "londra açık mı": ("MKT", "", "m=GB"), "abd borsası ne zaman açılıyor": ("MKT", "", "m=US"), "avrupa borsaları": ("BORS", "", "Avrupa"), "asya borsaları": ("BORS", "", "Asya ve Pasifik"),
    "almanya enflasyonu": ("WECO", "", "Almanya"), "ukrayna büyüme": ("WECO", "", "Ukrayna"), "almanya fransa enflasyon": ("WECO", "", "Almanya Fransa"), "türkiye enflasyonu": ("MAC", "", "enflasyon"), "hangi ülkede reel faiz yüksek": ("WECO", "", "reel faiz"), "borsa gsyh oranı": ("WECO", "", "borsa"),
    "türkiye'ye benzeyen ülkeler": ("WECO", "", "benzeyenler"), "fed faizi": ("MAC", "", "avrupa"), "abd faiz": ("WECO", "", "ABD"), "tcmb faiz kararı": ("MAC", "", "faiz"), "abd teknoloji hisseleri": ("EQS", "", 'ABD sektor="Teknoloji"'), "japon otomobil şirketleri": ("EQS", "", 'JAPONYA kol="Otomobil"'), "almanya'da en ucuz hisseler": ("EQS", "", "ALMANYA"),
    "dünyanın en değerli şirketleri": ("EQS", "", "DÜNYA mcap>100mr"), "abd'nin en büyük şirketleri": ("MKT", "", "m=US"), "en büyük 10 şirket": ("MKT", "", ""), "abd'de en çok temettü verenler": ("EQS", "", "ABD dy>4 & fk>0"), "dünya haritası": ("IMAP", "", "DÜNYA"),
    "euro dolar": ("DES", "FX:EURUSD", ""), "eur/usd": ("DES", "FX:EURUSD", ""), "sterlin kaç dolar": ("DES", "FX:GBPUSD", ""), "dolar 2020": ("GP", "FX:USDTRY", ""), "halka arz 2027": ("HARZ", "", ""), "kredi notu": ("KAP", "", "derecelendirme"), "abd fonları": ("ETFS", "", ""), "altın fonu": ("FON", "", "altın"),
    "yazı boyutu": ("AYAR", "", ""), "favori ekle": ("AYAR", "", "favoriler"), "almanya makro": ("WECO", "", "Almanya"), "türkiye makro": ("MAC", "", ""), "makro": ("MAC", "", ""), "mac kredi": ("MAC", "", "kredi"), "fk<10 & roe>10 güney kore": ("EQS", "", "GÜNEY KORE fk<10 & roe>10"), "fk < 10 & ulke = Almanya": ("EQS", "", "fk < 10 & ulke = Almanya"), "de < 80 & fk<10": ("EQS", "", "de < 80 & fk<10"), "abd sektör rotasyonu": ("RRG", "", "ABD"), "dünya sektör rotasyonu": ("RRG", "", "DÜNYA"), "hangi ülke güçlü": ("RRG", "", "DÜNYA"), "hangi sektör güçlü": ("RRG", "", ""), "dünya piyasa genişliği": ("BRD", "", "DÜNYA"), "MKT DÜNYA": ("BORS", "", ""),
    "bu hafta en çok yükselenler": ("MOST", "", "hafta"), "abd bu hafta yükselenler": ("MOST", "", "ABD hafta"), "bu yıl en çok kazandıran hisseler": ("MOST", "", "yılbaşı"), "son 3 ayda en çok yükselen hisseler": ("MOST", "", "3 ay"), "bu yıl en çok kazandıran fon": ("FON", "", ""),
    "thyao bu yıl": ("GP", "EQ:THYAO", ""), "dolar son 5 yıl": ("GP", "FX:USDTRY", ""), "apple haftalık": ("GP", "US:AAPL", "hafta"), "bist 100 kaç dolar": ("GP", "W:XU100USD", ""), "türkiye borsası neden düştü": ("GUN", "", ""), "güncelle": ("DURUM", "", ""), "geri": ("HELP", "", "kısayollar"), "excel indir": ("HELP", "", "csv"), "portföy ekle": ("ISL", "", ""), "not al": ("NOT", "", ""), "korku endeksi": ("DES", "W:VIX", ""), "yabancı hisse": ("BORS", "", "")}
RED = {   # yazılan → (iletide geçen, seçeneklerde olması gereken)
    "TYHAO": ("anlaşılamadı", "THYAO"), "garnti": ("anlaşılamadı", "GARAN"), "TYHAO GP": ("diye bir sembol yok", "THYAO GP"), "TYHAO YAB": ("diye bir sembol yok", "THYAO YAB"), "THYAO GPP": ("“GPP” diye bir ekran yok", "THYAO GP"), "temetü": ("anlaşılamadı", "DVD"),
    "yükselelner": ("anlaşılamadı", "MOST"), "USDTRY FA": ("yalnız hisse ile çalışır", "USDTRY GP"), "USDTRY YAB": ("yalnız BIST hissesi ile çalışır", "USDTRY"), "GP": ("bir sembol ister", "THYAO GP"), "bilanço": ("bir hisse ister", "ERN"), "olmayanbirsembol": ("anlaşılamadı", "HELP"),
    "toyta": ("anlaşılamadı", "7203.T"), "abd genel kurul": ("anlaşılamadı", "MKT"), "abd açığa satış": ("anlaşılamadı", "MKT"),
    "AAPL YAB": ("yalnız BIST hissesi ile çalışır", "AAPL RV"), "7203.T LIKI": ("yalnız BIST hissesi ile çalışır", "7203.T HP"), "0700.HK TAVAN": ("yalnız BIST hissesi ile çalışır", "0700.HK HP"),
    "AAPL EE": ("yalnız BIST hissesi ile çalışır", "AAPL ERN"), "AAPL ANR": ("yalnız BIST hissesi ile çalışır", "AAPL DCF")}
ONER = [("thyao g", "", "GP"), ("thyao fiy", "", "GP"), ("yük", "", "MOST"), ("gp gar", "", "GP"), ("help g", "", "GP"), ("tyhao", "", "THYAO"), ("garanti", "", "GARAN"), ("fa", "EQ:THYAO", "FA"), ("alman", "", "MKT"), ("most al", "", "MOST"), ("sap", "", "SAP.DE"), ("sise", "", "SISE"), ("aple", "", "AAPL"), ("toyta", "", "7203.T")]


class Komut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.mkdtemp(prefix="bt-test-")
        cls.addClassCleanup(shutil.rmtree, d, True)
        v = {"coz": [(t, "") for t in [*COZ, *YABANCI, *YER, *SORU, *RED]] + [("GP", "EQ:THYAO"), ("FA", "FX:USDTRY"), ("BTST", "MAC:TUFE"), ("GP hafta", "EQ:GARAN"), ("GP hafta", "")], "oner": [(t, s) for t, s, _ in ONER]}
        r = subprocess.run([sys.executable, "-W", "ignore", "-c", KOD], cwd=str(paths.ROOT), env=dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8"), input=json.dumps(v), capture_output=True, encoding="utf-8", timeout=600)
        if r.returncode:
            raise RuntimeError(r.stderr[-3000:])
        cls.r = json.loads(r.stdout.splitlines()[-1])
        cls.coz = dict(zip([*COZ, *YABANCI, *YER, *SORU, *RED, "GP+", "FA+", "BTST+", "GP hafta+", "GP hafta"], cls.r["coz"]))

    def test_anlasilir(self):
        for t, x in [*COZ.items(), *YABANCI.items(), *YER.items(), *SORU.items()]:
            with self.subTest(t):
                self.assertEqual(tuple(self.coz[t].get(k) for k in ("fn", "s", "a")), x, self.coz[t])

    def test_anlasilmayan_secenek_verir(self):
        for t, (msg, code) in RED.items():
            with self.subTest(t):
                q = self.coz[t]
                self.assertIn(msg, q.get("msg", str(q)))
                self.assertIn(code, [x["code"] for x in q["items"]])
                self.assertEqual(q["items"][-1]["cmd"], "HELP " + t)

    def test_acik_sembol(self):
        """Sembol yazılmayınca paneldeki geçer; türü uymuyorsa söylenir, ekranın kendi başlangıcı varsa o açılır."""
        self.assertEqual(self.coz["GP+"], {"fn": "GP", "s": "EQ:THYAO", "a": ""})
        self.assertIn("Bu panelde USDTRY açık", self.coz["FA+"]["hint"])
        self.assertEqual(self.coz["BTST+"], {"fn": "BTST", "s": "", "a": ""})
        self.assertEqual(self.coz["GP hafta+"], {"fn": "GP", "s": "EQ:GARAN", "a": "hafta"})          # seçenek adı, sembol değil
        self.assertIn("bir sembol ister", self.coz["GP hafta"]["msg"])

    def test_sozluk(self):
        """Sözlükteki her söz kendi komutunu açar ve o komut gerçek bir ekrandır."""
        self.assertGreater(len(self.r["soz"]), 250)
        for x, c, q, p in self.r["soz"]:
            with self.subTest(x):
                if p[0] == "FARK":                              # panelde Türk hissesi açıkken yabancı örnek önerir
                    self.assertEqual(q["items"][0]["cmd"], "AAPL FARK")
                    continue
                self.assertNotIn("msg", q)
                self.assertEqual((q["fn"], q["a"]), (p[0], p[2]))
                self.assertIn(p[0], c.split()[:2])              # "CACS g" yazılırsa G ekranı (grafik) açılırdı

    def test_oneri(self):
        for (t, s, code), r in zip(ONER, self.r["oner"]):
            with self.subTest(t):
                self.assertIn(code, [x["code"] for x in r["items"]][:6])

    def test_oneride_yabanci(self):
        """Yabancı hissede ülke ve borsa yazar; aynı kodlu hisselerin ikisi de görünür, BIST önce."""
        o = {t: r["items"] for (t, _, _), r in zip(ONER, self.r["oner"])}
        self.assertEqual([(x["code"], x["tag"]) for x in o["sap"]][:2], [("SAP", "Enter"), ("SAP.DE", "Almanya · Xetra")])          # kodu tam SAP olan, New York'taki ikinci kotasyon
        self.assertEqual([(x["cmd"], x["tag"]) for x in o["sise"] if x["code"] == "SISE"], [("sise", "Enter"), ("US:SISE DES", "ABD")])
        self.assertEqual([x["code"] for x in o["aple"]][:2], ["APLE", "AAPL"])          # gerçek kod önce, bir harfi eksik yazılmış büyük şirket hemen altında
        self.assertEqual(o["alman"][0]["name"], "Almanya borsası")
        self.assertIn("MOST ALMANYA", [x["cmd"] for x in o["most al"]])


if __name__ == "__main__":
    unittest.main()

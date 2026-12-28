"""TUTAN: fon portföy raporunun okunması, sınanması, hisse ve fon yönünden toplamlar, cümleler ve aylık iş.
Rapor örnekleri burada üretilir: KAP'taki dört yazım düzeninin sütun yerleri, uydurma sayılarla. Beklenen sayılar elle bulunmuştur."""
import base64
import datetime as dt
import json
import unittest
import zlib
from unittest import mock

from bt import fn
from bt.core import cache, cal, db, errors, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.jobs import fonrapor as J
from bt.model import ca, fund, inst, kapx, quotes, tutan as T
from bt.sources import kapfon as K

db.init()
fn.load_all()
_bugun = mock.patch.object(cal, "now", lambda: dt.datetime(2026, 12, 27, 12, 0, tzinfo=cal.TZ))


def setUpModule():
    _bugun.start()


def tearDownModule():
    _bugun.stop()


# --- rapor örnekleri -------------------------------------------------------------------------------------------
def sayfa(*satirlar):
    """Satır: [(sol, sağ, yazı), …]; üstten alta. Dönen: sayfanın konumlu parçaları."""
    return [(800 - 12 * i, x, x2, 6.0, s) for i, r in enumerate(satirlar) for x, x2, s in r]


def oku(*sayfalar):
    return K.read([sayfa(*s) for s in sayfalar])


KAPAK = lambda ad, donem, toplam: [[(20, 90, ad)], [(20, 90, donem)], [(20, 90, "I-FONU TANITICI BİLGİLER")], [(20, 90, "B-)Kurucunun Ünvanı"), (314, 317, ":"), (334, 390, "ÖRNEK PORTFÖY")], [(20, 90, "C-)Türü"), (314, 317, ":"), (334, 380, "Hisse")],
                                   [(20, 90, "II-MALİ BİLGİLER")], [(20, 90, "A-)Toplam Değer/Net Varlık Değeri (TL)"), (314, 317, ":"), (334, 380, toplam)], [(20, 90, "B-)Pay Sayısı"), (314, 317, ":"), (334, 380, "1.000")], [(20, 90, "C-)Pay Fiyatı"), (314, 317, ":"), (334, 380, "10")]]


def takasbank(rows, ara, toplam="1.000.000,00", ek=()):
    """İş, Ak, Azimut…: ayrı ayrı sütunlar; sözleşme numarası sayı gibi durur; uzun hücre alt satıra taşar."""
    r = KAPAK("AAA-ÖRNEK PORTFÖY HİSSE FONU", "Kasım-2026", toplam) + [[(20, 90, "III-FON PORTFÖY DEĞERİ TABLOSU")], [(20, 85, "MENKUL KIYMET"), (350, 409, "NOMİNAL DEĞER"), (427, 449, "FİYATI")], [(20, 66, "Hisse Türk")]]
    for k, isin, n, cost, px, val, w in rows:
        r.append([(20, 43, k), (100, 109, "TL"), (122, 151, k), (368, 413, n), (430, 494, f"{cost} 01/10/26"), (609, 640, "80100511"), (719, 752, px), (768, 817, val), (832, 850, w), (866, 880, w), (896, 910, w)])
        r += [[(224, 278, isin)], [(127, 146, "T.A.S.")]]                      # ISIN ve ünvanın kalanı alt satırlarda
    return r + [[(20, 60, "ARA GRUP TOPLAMI"), (368, 413, "1"), (768, 817, ara), (832, 850, "100,00")]] + list(ek) + [[(20, 90, "GRUP TOPLAMI"), (768, 817, ara)], [(20, 90, "IV-FON TOPLAM DEĞERİ TABLOSU")], [(20, 43, "YANLS"), (368, 413, "1,00"), (719, 752, "1,00"), (768, 817, "1,00")],
                                                                                                                    [(20, 90, "A-)FON PORTFÖY DEĞERİ"), (334, 390, "1.250.000,50"), (500, 530, "125,00 %")], [(20, 90, "E-)BORÇLAR"), (334, 390, "-250.000,50")]]


ISIN = lambda i: f"TRAORNEK{i:02d}A1"


class Okuyucu(unittest.TestCase):
    def test_ayri_sutunlar(self):
        R = oku(takasbank([("AAAAA", ISIN(1), "10.000,00", "50,000000", "60,000000", "600.000,00", "60,00"), ("BBBBB", ISIN(2), "2.500,50", "90,500000", "80,000000", "200.040,00", "20,00")], "800.040,00"))
        self.assertEqual((R["code"], R["d"], R["total"], R["port"], R["whole"], len(R["rows"])), ("AAA", 20261130, 1000000.0, 1250000.5, True, 2))
        a, b = R["rows"]
        self.assertEqual((a["code"], a["isin"], a["n"], a["cost"], a["px"], a["val"], a["w"]), ("AAAAA", ISIN(1), 10000.0, 50.0, 60.0, 600000.0, 60.0))
        self.assertEqual((b["n"], b["cost"]), (2500.5, 90.5))
        i, j, basili, benim = R["sums"][0]
        self.assertEqual((i, j, basili, round(benim, 2)), (0, 2, 800040.0, 800040.0))

    def test_alis_alis_yazan(self):
        """Garanti, Marmara: her alış ayrı satır, kodun sonunda .E, yüzde işareti sayıya bitişik."""
        s = KAPAK("A. FONUN ADI: BBB-ÖRNEK", "Rapor Dönemi 01/11/2026 ve 30/11/2026", "2.000.000,00") + [[(20, 90, "III-FON PORTFÖY DEĞERİ TABLOSU")], [(20, 40, "A.PAY")]]
        for n, c, v in (("1.000,00", "40", "50.000,00"), ("3.000,00", "60", "150.000,00")):
            s.append([(20, 40, "AAAAA.E"), (120, 160, "ÖRNEK A.Ş."), (270, 290, ISIN(1)), (309, 317, "0,00%"), (340, 342, "0"), (350, 366, n), (380, 389, c), (392, 407, "21.05.2026"), (417, 425, "0,00%"), (444, 446, "0"), (480, 488, "50"), (495, 512, v), (517, 525, "0,09%"), (532, 540, "2,50%")])
        R = oku(s + [[(20, 60, "GRUP TOPLAMI"), (350, 366, "4.000,00"), (495, 512, "200.000,00")], [(20, 90, "IV- FON TOPLAM DEĞERİ TABLOSU")]])
        self.assertEqual([(q["code"], q["sfx"], q["n"], q["cost"], q["val"]) for q in R["rows"]], [("AAAAA", "E", 1000.0, 40.0, 50000.0), ("AAAAA", "E", 3000.0, 60.0, 150000.0)])
        H = T.digest(R["rows"], lambda k, x: k)
        self.assertEqual((H["AAAAA"][0], H["AAAAA"][1], H["AAAAA"][3]), (4000.0, 55.0, 200000.0))                # (1000×40 + 3000×60) ÷ 4000

    def test_tasan_hucreler(self):
        """Ziraat: her hücre dar; sayının son basamakları alt satıra, sığmayan ilk basamakları soldaki hücreye taşar."""
        s = KAPAK("CCC-ÖRNEK", "Kasım-2026 AYLIK RAPORU", "9.000.000,00") + [[(18, 162, "3 - FON PORTFÖY DEĞERİ TABLOSU")], [(37, 60, "A.PAY"), (375, 406, "Nominal"), (424, 446, "Birim")]]
        s += [[(105, 136, "AAAAA.E"), (172, 226, "ÖRNEK"), (377, 418, "26.680,00"), (427, 467, "15,430000"), (476, 512, "30.11.20"), (634, 670, "14,97000"), (679, 715, "399.399,"), (742, 760, "0,00"), (787, 805, "0,00")], [(413, 418, "0"), (503, 512, "26"), (665, 670, "0"), (706, 715, "60")],
              [(105, 136, "BBBBB.E"), (172, 217, "ÖRNEK"), (362, 368, "86"), (377, 418, "6.788,000"), (427, 467, "50,000000"), (476, 512, "30.11.20"), (634, 670, "10,00000"), (679, 715, "8.667.88"), (742, 760, "0,01"), (787, 805, "0,01")], [(503, 512, "26"), (697, 715, "0,00")]]
        R = oku(s + [[(18, 60, "GRUP TOPLAMI"), (679, 715, "9.067.279,60")], [(18, 90, "4 - FON TOPLAM DEĞERİ TABLOSU")]])
        self.assertEqual([(q["code"], q["n"], q["cost"], q["px"], q["val"]) for q in R["rows"]], [("AAAAA", 26680.0, 15.43, 14.97, 399399.6), ("BBBBB", 866788.0, 50.0, 10.0, 8667880.0)])

    def test_fiyatsiz(self):
        """Yapı Kredi: fiyat ve maliyet sütunu yok; ondalık ayırıcı nokta. Kodu olmayan bono, üstündeki toplam satırına karışmaz."""
        s = KAPAK("(DDD) ORNEK PORTFOY", "01.11.2026 - 30.11.2026PORTFÖY DAĞILIM RAPORUDUR.", "1,000,000.00") + [[(72, 137, "III- FON PORTFÖY DEĞERİ")], [(72, 96, "TABLOSU")], [(72, 123, "A) HİSSE SENETLERİ"), (157, 158, ":")]]
        s += [[(72, 90, "AAAAA"), (203, 243, ISIN(1)), (380, 396, "Örnek"), (429, 457, "5,000.00"), (488, 521, "300,000.00"), (576, 585, "30.00")], [(72, 90, "BBBBB"), (203, 243, ISIN(2)), (380, 396, "Örnek"), (429, 457, "1,000.50"), (488, 521, "20,010.00"), (576, 585, "2.00")],
              [(72, 94, "TOPLAM"), (426, 457, "6,000.50"), (485, 521, "320,010.00"), (573, 585, "32.00")], [(72, 138, "E) FİNANSMAN BONOLARI"), (157, 158, ":")], [(72, 109, "TRFORNK32718"), (207, 243, "TRFORNK32718"), (294, 318, "16.03.2027"), (426, 457, "60,000,000.00"), (491, 521, "64,713,000.00"), (576, 585, "1.32")],
              [(72, 94, "TOPLAM"), (424, 457, "60,000,000.00"), (489, 521, "64,713,000.00")], [(72, 135, "IV- FON TOPLAM DEĞERİ")]]
        R = oku(s)
        self.assertEqual([(q["code"], q["n"], q["cost"], q["px"], q["val"], q["w"]) for q in R["rows"]], [("AAAAA", 5000.0, None, 60.0, 300000.0, 30.0), ("BBBBB", 1000.5, None, 20.0, 20010.0, 2.0)])
        self.assertEqual([(i, j, b) for i, j, b, _ in R["sums"]], [(0, 2, 320010.0)])

    def test_para_birimiyle_baslayan(self):
        """Rota: ilk sütun para birimi, kod ortada; ondalık ayırıcı nokta."""
        s = KAPAK("EEE FON KASIM 2026 PORTFÖY DAĞILIM RAPORU", "", "1,000,000.00") + [[(52, 105, "3- FON PORTFÖY DEĞERİ TABLOSU")], [(54, 81, "A) HİSSE SENETLERİ")]]
        s += [[(81, 85, "TRY"), (89, 102, "ÖRNEK T.A.S."), (248, 250, "0"), (255, 261, "AAAAA"), (301, 305, "0.00"), (310, 311, "0"), (326, 337, "4,000.00"), (347, 352, "71.55"), (354, 364, "16.11.2026"), (375, 379, "0.00"), (393, 397, "0.00"), (453, 458, "59.50"), (467, 478, "238,000.00"), (485, 490, "7.09%"), (497, 502, "23.80%")]]
        q = oku(s + [[(52, 90, "4- FON TOPLAM DEĞERİ")]])["rows"][0]
        self.assertEqual((q["code"], q["n"], q["cost"], q["px"], q["val"]), ("AAAAA", 4000.0, 71.55, 59.5, 238000.0))

    def test_haftalik_rapor_gunu(self):
        """Haftalık raporun kapağında gün yoktur; hafta numarası KAP kaydından gelir."""
        self.assertEqual(K.week_end(2026, 47), dt.date(2026, 11, 27))
        self.assertEqual(K.week_end(2026, 48), dt.date(2026, 12, 4))

    def test_ayirici(self):
        self.assertTrue(K.dotted(["1,234.50", "12,000.00", "5"]))
        self.assertFalse(K.dotted(["1.234,50"]))
        self.assertEqual([K.value(s, False) for s in ("1.234,5", "(12,5)", "-3", "%4,2", "abc")], [1234.5, -12.5, -3.0, 4.2, None])


class PdfEk(unittest.TestCase):
    """Fon raporlarının kullandığı iki PDF yazımı: ASCII85 akış ve adlı harfler."""
    @staticmethod
    def pdf(govde, filtre, font):
        o = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[6 0 R 3 0 R]/Count 2/Resources<</Font<</F1 5 0 R>>>>>>", b"<</Type/Page/Parent 2 0 R/Contents 4 0 R>>", b"<</Length %d/Filter[%s]>>stream\n" % (len(govde), filtre) + govde + b"\nendstream", font,
             b"<</Type/Page/Parent 2 0 R/Contents 7 0 R>>", b"<</Length 40>>stream\nBT /F1 10 Tf 50 700 Td (once) Tj ET\nendstream"]
        return b"%PDF-1.4\n" + b"".join(b"%d 0 obj\n%s\nendobj\n" % (i + 1, x) for i, x in enumerate(o)) + b"trailer<</Root 1 0 R>>"

    def test_ascii85_ve_sayfa_sirasi(self):
        c = base64.a85encode(zlib.compress(b"BT /F1 10 Tf 50 700 Td (sonra) Tj ET")) + b"~>"
        yazi = [[p[4] for p in s] for s in kapx.pdf_pages(self.pdf(c, b"/ASCII85Decode/FlateDecode", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"))]
        self.assertEqual(yazi, [["once"], ["sonra"]])                          # dosyada sonra yazılmış sayfa, ağaçta önce

    def test_adli_harfler(self):
        c = zlib.compress(b"BT /F1 10 Tf 50 700 Td (\x01\x02\x03) Tj ET")
        yazi = [[p[4] for p in s] for s in kapx.pdf_pages(self.pdf(c, b"/FlateDecode", b"<</Type/Font/Subtype/Type1/BaseFont/X/Encoding<</Type/Encoding/Differences[1/Scedilla/one/comma]>>>>"))]
        self.assertEqual(yazi[1], ["Ş1,"])


# --- sınama ------------------------------------------------------------------------------------------------------
KAPANIS = {20261130: {"AAAAA": 60.0, "BBBBB": 80.0}, 20261127: {"AAAAA": 58.0, "BBBBB": 81.0}}


def satir(k, n, px, cost=None, val=None, grp="Hisse Türk", sfx=""):
    return {"code": k, "sfx": sfx, "isin": "", "grp": grp, "n": n, "cost": cost, "px": px, "val": n * px if val is None else val, "w": 0.0}


def rapor(rows, total=1e6, sums=(), port=None):
    return {"rows": rows, "sums": list(sums), "total": total, "port": port or total, "d": 20261130, "whole": True, "code": "AAA"}


def yargi(R, size=1e6, hs=(80.0, True), gunler=(20261130, 20261127)):
    return T.judge(R, gunler, lambda d: KAPANIS.get(d, {}), lambda d: size, lambda d: hs, lambda k, x: k if x in ("", "E") and k in KAPANIS[20261130] else None)


class Sinama(unittest.TestCase):
    ROWS = [satir("AAAAA", 10000, 60.0, 50.0), satir("BBBBB", 2500, 80.0, 90.0)]          # 600.000 + 200.000: fonun %80'i

    def test_tutan(self):
        J_ = yargi(rapor(self.ROWS, sums=[(0, 2, 800000.0, 800000.0)]))
        self.assertEqual((J_["state"], J_["d"], round(J_["w"], 4), J_["hs"]), ("ok", 20261130, 80.0, 80.0))
        self.assertEqual(J_["H"]["AAAAA"], [10000, 50.0, 60.0, 600000.0, 60.0])

    def test_kurallar(self):
        """Her kural tek başına raporu düşürür; nedeni sayılarıyla yazılır."""
        for ne, J_ in {"ara toplam": yargi(rapor(self.ROWS, sums=[(0, 2, 810000.0, 800000.0)])), "kapanışlarıyla": yargi(rapor([satir("AAAAA", 10000, 55.0), satir("BBBBB", 2500, 80.0)])),
                       "Fonun büyüklüğü": yargi(rapor(self.ROWS), size=1.05e6), "Hisse ağırlığı": yargi(rapor(self.ROWS), hs=(78.9, True)), "okunamadı": yargi(rapor([]))}.items():
            self.assertEqual(J_["state"], "red", ne)
            self.assertIn(ne, J_["why"])
        self.assertEqual(yargi(rapor(self.ROWS), hs=(76.0, False))["state"], "ok")          # TEFAS'ın bir gün eski dağılımıyla kıyasta pay daha geniş
        self.assertEqual(yargi(rapor(self.ROWS), hs=(67.0, False))["state"], "red")
        self.assertEqual(yargi(rapor(self.ROWS), size=None, hs=(None, False))["state"], "ok")

    def test_portfoy_degeri(self):
        """TEFAS yüzdeleri borçlar düşülmeden önceki portföye böler: 250 bin borcu olan fonda 800 bin TL hisse, toplam değerin %80'i, portföyün %64'üdür."""
        J_ = yargi(rapor(self.ROWS, port=1.25e6), hs=(64.0, True))
        self.assertEqual((J_["state"], round(J_["w"], 4), round(T.in_port(J_), 4)), ("ok", 80.0, 64.0))
        self.assertEqual(yargi(rapor(self.ROWS, port=1.25e6), hs=(80.0, True))["state"], "red")
        R = dict(rapor(self.ROWS), port=None)                                              # portföy değeri okunamadıysa kıyas kaba kalır
        self.assertEqual((yargi(R, hs=(69.0, True))["state"], yargi(R, hs=(67.0, True))["state"]), ("ok", "red"))

    def test_hissesi_olmayan(self):
        """Raporda hisse bulunamadıysa ama TEFAS hisse gösteriyorsa okuma eksiktir; fark, hisse sayılan bir borsa fonuysa değildir."""
        self.assertEqual(yargi(rapor([satir("ORNKB", 5, 1000.0)]), hs=(0.6, True))["state"], "ok")
        J_ = yargi(rapor([satir("ORNKB", 5, 1000.0)]), hs=(31.0, True))
        self.assertEqual((J_["state"], J_["w"]), ("red", 0.0))
        self.assertEqual(yargi(rapor([satir("GUMUS", 31000, 10.0, sfx="F")]), hs=(31.0, True))["state"], "ok")

    def test_degerleme_gunu(self):
        """Raporun hangi günün kapanışını taşıdığı fiyatlardan bulunur."""
        self.assertEqual(yargi(rapor([satir("AAAAA", 1000, 58.0), satir("BBBBB", 1000, 81.0)], total=173750.0), size=173750.0)["d"], 20261127)

    def test_sayilmayan_satirlar(self):
        """Ödünç verilenler ana satırda zaten vardır; borsa fonu hisse değildir; eksi satır, takası bitmemiş satıştır; fonun yüz binde birinden küçük artık sayılmaz."""
        H = yargi(rapor([satir("AAAAA", 10000, 60.0), satir("AAAAA", 400, 60.0, grp="Ödünç Verilen"), satir("ORNKF", 100, 10.0, sfx="F"), satir("BBBBB", 3000, 80.0), satir("BBBBB", -500, 80.0)]))["H"]
        self.assertEqual({k: v[0] for k, v in H.items()}, {"AAAAA": 10000, "BBBBB": 2500})
        self.assertEqual(list(yargi(rapor([satir("AAAAA", 13333, 60.0), satir("BBBBB", 0.1, 80.0)]))["H"]), ["AAAAA"])


# --- depo, toplamlar ---------------------------------------------------------------------------------------------
def temizle():
    T.tables(), fund._tables()
    for t in ("inst", "bars", "ca", "kv", "pdr", "pdr_h", "fund_d", "fund_a", "funds", "quarantine", "snap", "quotes"):
        mdb.ex(f"DELETE FROM {t}")
    ca.clear(), inst.clear(), T.reset()


ADLAR = {"YON": "Örnek Portföy Hisse Senedi Fonu", "IKI": "Örnek Portföy İkinci Hisse Senedi Fonu", "END": "Örnek Portföy BIST 30 Endeksi Hisse Senedi Fonu", "TEK": "Örnek Portföy Yeni Fon", "DEV": "Örnek Portföy Devir Fonu"}


def yaz(ym, f, H, d=None, state="ok"):
    T.store(f, ym, {"idx": ym * 10, "ts": ""}, {"state": state, "why": "" if state == "ok" else "Neden", "d": d or {202611: 20261130, 202610: 20261030}[ym], "total": 1e8, "w": 80.0, "hs": 80.0, "H": {k: [n, c, p, n * p, 100 * n * p / 1e8] for k, (n, c, p) in H.items()}})


class Toplam(unittest.TestCase):
    """Beş fon, iki hisse. TEK'in önceki ayı yok; DEV'in pay sayısı ay içinde üçe katlanmış."""
    @classmethod
    def setUpClass(cls):
        temizle()
        inst.upsert([{"kind": "EQ", "code": k, "name": f"{k} Örnek"} for k in ("AAAAA", "BBBBB", "CCCCC")] + [{"kind": "FON", "code": k, "name": a, "ccy": "TRY"} for k, a in ADLAR.items()])
        yaz(202610, "YON", {"AAAAA": (1000, 50.0, 55.0), "BBBBB": (400, 10.0, 12.0)})
        yaz(202610, "IKI", {"AAAAA": (500, 70.0, 55.0)})
        yaz(202610, "END", {"AAAAA": (8000, 40.0, 55.0)})
        yaz(202610, "DEV", {"AAAAA": (100, 60.0, 55.0)})
        yaz(202611, "YON", {"AAAAA": (1600, 52.0, 60.0)})                       # AAAAA'yı artırmış, BBBBB'yi bütünüyle satmış
        yaz(202611, "IKI", {"AAAAA": (200, 70.0, 60.0), "BBBBB": (300, 11.0, 13.0)})
        yaz(202611, "END", {"AAAAA": (7800, None, 60.0)})                       # maliyet yazmamış
        yaz(202611, "TEK", {"AAAAA": (400, 58.0, 60.0)})
        yaz(202611, "DEV", {"AAAAA": (900, 60.0, 60.0)})
        mdb.many("INSERT INTO fund_d(code,d,px,shares) VALUES(?,?,?,?)", [(k, d, 1.0, n) for k in ADLAR for d, n in ((20261102, 1e6), (20261201, 3e6 if k == "DEV" else 1.1e6))])
        cls.yama = [mock.patch.object(fund, "meta", lambda: {k: {"name": a, "typ": "YAT"} for k, a in ADLAR.items()}), mock.patch.object(quotes, "market", lambda: {"AAAAA": {"px": 57.2}, "BBBBB": {"px": 6.0}, "CCCCC": {"px": 1.0}}),
                    mock.patch.object(T, "frees", lambda: {"AAAAA": 100000})]
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,20261225,?,1)", [(inst.iid("EQ:" + k), p) for k, p in (("AAAAA", 57.2), ("BBBBB", 6.0), ("CCCCC", 1.0))])
        for y in cls.yama:
            y.start()

    @classmethod
    def tearDownClass(cls):
        for y in cls.yama:
            y.stop()
        temizle()

    def test_hisse(self):
        x = T.holders("AAAAA")
        self.assertEqual((x["ym"], x["prev"], x["read"], x["n"], x["lots"]), (202611, 202610, 5, 5, 10900))
        self.assertEqual((x["net"], x["was"], x["nb"], x["ns"], x["new"], x["gone"]), (100, 9500, 1, 2, 0, 0))   # +600 − 300 − 200; TEK ve DEV değişime girmez
        self.assertEqual(x["moved"], ["DEV"])
        self.assertAlmostEqual(x["cost"], (1600 * 52 + 200 * 70 + 400 * 58 + 900 * 60) / 3100)                       # END'in maliyeti yok, ağırlığa da girmez
        self.assertAlmostEqual(x["share"], 10.9)
        self.assertAlmostEqual(x["pl"], 100 * (57.2 / x["cost"] - 1))
        self.assertEqual((x["y"]["net"], x["e"]["net"]), (300, -200))
        self.assertEqual((x["kn"], x["seen"]), (3, (1600 + 200 + 7800) / 10900))                                       # TEK ve DEV'in önceki ayı kıyaslanamaz
        y = T.holders("AAAAA", "y")
        self.assertEqual((y["n"], y["lots"], y["read"]), (4, 3100, 4))

    def test_giren_cikan(self):
        x = T.holders("BBBBB")
        self.assertEqual((x["n"], x["net"], x["new"], x["gone"]), (1, -100, 1, 1))
        self.assertEqual({r["f"]: r["tag"] for r in x["rows"]}, {"YON": "cikti", "IKI": "yeni"})
        self.assertEqual(T.holders("CCCCC")["n"], 0)

    def test_siralama(self):
        R = {x["sym"]: x for x in T.ranking("y")}
        self.assertEqual((R["AAAAA"]["net"], R["AAAAA"]["flow"]), (300, 18000.0))                                     # ay sonu fiyatı 60
        self.assertEqual(R["BBBBB"]["flow"], -1300.0)
        self.assertEqual({x["sym"]: x["net"] for x in T.ranking("e")}, {"AAAAA": -200})

    def test_bedelsiz(self):
        """%100 bedelsizden sonra eldeki adet ikiye katlanır, maliyet yarıya iner; bu alım değildir."""
        i = inst.iid("EQ:AAAAA")
        mdb.ex("INSERT INTO ca(code,d,typ,paid,bonus) VALUES('AAAAA',20261116,'BEDELSIZ',0,1.0)")
        ca.clear(), T._mem.clear()
        try:
            r = {q["f"]: q for q in T.holders("AAAAA")["rows"]}
            self.assertEqual((r["YON"]["was"], r["YON"]["lots"], r["YON"]["chg"]), (2000, 1600, -400))
            mdb.ex("UPDATE ca SET d=20261210")                                     # rapordan sonraki bedelsiz iki ayı da çevirir
            ca.clear(), T._mem.clear()
            r = {q["f"]: q for q in T.holders("AAAAA")["rows"]}
            self.assertEqual((r["YON"]["was"], r["YON"]["lots"], r["YON"]["chg"], r["YON"]["cost"]), (2000, 3200, 1200, 26.0))
        finally:
            mdb.ex("DELETE FROM ca")
            ca.clear(), T._mem.clear()
        self.assertIsNotNone(i)

    def test_fonun_ici(self):
        x = T.inside("YON")
        self.assertEqual([(r["sym"], r["chg"], r["tag"]) for r in x["rows"]], [("AAAAA", 600, ""), ("BBBBB", -400, "cikti")])
        self.assertTrue(T.inside("DEV")["moved"] and T.inside("DEV")["prev"] == 0)
        self.assertIsNone(T.inside("YOKKI"))

    def test_ekranlar(self):
        """Dört görünüm açılır; cümle ilk bloktur ve sayıları modelle aynıdır."""
        for p, ne in (({"s": "EQ:AAAAA"}, "AAAAA hissesini 5 fon tutuyor (raporu okunan 5 fon içinde)"), ({}, "Kasım ayında yönetilen fonların en çok aldığı hisse AAAAA (net 18,0 bin TL), en çok sattığı BBBBB (net 1,30 bin TL)"), ({"k": "e"}, "En çok fonun elindeki hisse AAAAA: 1 fondan 1 tanesi tutuyor."),
                      ({"s": "FON:YON"}, "YON fonunun %80 kadarı hissede"), ({"s": "FON:YON", "a": "IKI"}, "YON ile IKI fonlarının hisseleri %75 örtüşüyor")):
            r = fn.run("TUTAN", p)
            self.assertNotIn("error", r, p)
            self.assertEqual(r["blocks"][0]["t"], "note")
            self.assertIn(ne, r["blocks"][0]["text"], p)
        self.assertIn("hiçbiri tutmuyor", fn.run("TUTAN", {"s": "EQ:CCCCC"})["blocks"][0]["text"])
        self.assertIn("bir fon kodu değil", fn.run("TUTAN", {"s": "FON:YON", "a": "ABC"})["error"]["msg"])


class Kapsam(unittest.TestCase):
    def setUp(self):
        temizle()
        self.addCleanup(temizle)

    def test_gosterilen_ay(self):
        """Yeni ayın ilk raporları gelince ekran hemen o aya geçmez: bir önceki ayın değerinin %60'ı okununca geçer."""
        self.assertEqual(T.shown(), (0, 0))
        self.assertIsNone(T.view())
        for f in ("YON", "IKI", "END"):
            yaz(202610, f, {"AAAAA": (1, 1.0, 1.0)})
        yaz(202611, "YON", {"AAAAA": (1, 1.0, 1.0)})
        self.assertEqual(T.shown(), (202610, 0))
        yaz(202611, "IKI", {"AAAAA": (1, 1.0, 1.0)})
        self.assertEqual(T.shown(), (202611, 202610))
        self.assertEqual((T.before(202701), T.before(202612)), (202612, 202611))

    def test_eski_tablo(self):
        """Portföy değeri sütunu olmayan ilk tablo, kayıtları korunarak genişletilir."""
        mdb.ex("DROP TABLE pdr")
        mdb.ex("CREATE TABLE pdr(code TEXT NOT NULL, ym INTEGER NOT NULL, idx INTEGER, ts TEXT, wk INTEGER, d INTEGER, total REAL, w REAL, hs REAL, n INTEGER, state TEXT, why TEXT, at REAL, PRIMARY KEY(code, ym)) WITHOUT ROWID")
        mdb.ex("INSERT INTO pdr(code,ym,d,total,w,n,state,at) VALUES('ESK',202611,20261130,100,80,1,'ok',1)")
        T.reset()
        yaz(202611, "YON", {"AAAAA": (10, 1.0, 1.0)})
        self.assertEqual(sorted(T.month(202611).F), ["ESK", "YON"])
        self.assertEqual(T.in_port(T.month(202611).F["ESK"]), 80.0)

    def test_yarim_kayit(self):
        """Künyesi olmayan döküm (yazılırken kapanmış program, o anda okuyan ekran) yok sayılır, ekranı düşürmez."""
        inst.upsert([{"kind": "EQ", "code": "AAAAA", "name": "AAAAA"}])
        yaz(202611, "YON", {"AAAAA": (10, 1.0, 1.0)})
        mdb.ex("INSERT INTO pdr_h(ym,sym,code,lots,cost,px,val,w) VALUES(202611,'AAAAA','SAH',5,1,1,5,1)")
        T._mem.clear()
        self.assertEqual((T.holders("AAAAA")["n"], T.holders("AAAAA")["lots"]), (1, 10))

    def test_tutmayan_rapor(self):
        yaz(202611, "YON", {"AAAAA": (1, 1.0, 1.0)})
        yaz(202611, "YON", {"AAAAA": (1, 1.0, 1.0)}, state="red")
        self.assertEqual(mdb.val("SELECT COUNT(*) FROM pdr_h"), 0)                # düzeltilmiş rapor tutmazsa eskisi de kalkar
        self.assertEqual(T.missing("YON")["why"], "Neden")


# --- cümleler ------------------------------------------------------------------------------------------------------
def durum(net=0.0, was=1000.0, ynet=None, ywas=None, enet=0.0, ewas=0.0, cost=50.0, px=60.0, cl=1000.0, n=5, share=2.345):
    lots = was + net
    al = lambda net, was, n: dict(net=net, was=was, n=n, seen=1.0)
    return {"sym": "AAAAA", "read": 20, "n": n, "lots": lots, "seen": 1.0, "share": share, "ym": 202611, "prev": 202610, "net": net, "was": was, "y": al(net if ynet is None else ynet, was if ywas is None else ywas, n), "e": al(enet, ewas, 1 if ewas else 0),
            "cost": cost, "px": px, "pl": 100 * (px / cost - 1) if cost else None, "cl": cl}


class Cumle(unittest.TestCase):
    def soz(self, **k):
        return " ".join(s for s, _ in T.say(durum(**k)))

    def test_tamami(self):
        self.assertEqual(self.soz(net=100.0), "AAAAA hissesini 5 fon tutuyor (raporu okunan 20 fon içinde); ellerindeki 1,10 bin lot, borsada dolaşan payların %2,3 kadarı. Kasım ayında fonlar net 100 lot aldı; ellerindeki pay %10,0 arttı. "
                                              "Ortalama maliyetleri 50,00 TL, fiyat 60,00 TL: ortalamada %20,0 kârdalar.")

    def test_degisim_esigi(self):
        """Ellerindekinin binde beşinden az değişim, değişim sayılmaz."""
        self.assertIn("neredeyse değişmedi", self.soz(net=4.9))
        self.assertIn("fonlar net 5 lot aldı;", self.soz(net=5.0))
        self.assertIn("fonlar net 5 lot sattı;", self.soz(net=-5.0))

    def test_basa_bas(self):
        self.assertIn("başa başa yakınlar", self.soz(px=50.99))
        self.assertIn("%2,0 kârdalar", self.soz(px=51.0))
        self.assertIn("%2,2 zarardalar", self.soz(px=48.9))

    def test_maliyet_yetersizse_yazilmaz(self):
        self.assertIn("maliyet", self.soz(cl=300.0))
        self.assertNotIn("maliyet", self.soz(cl=299.0))
        self.assertNotIn("maliyet", self.soz(cost=None))

    def test_endeks_fonlari_golgelerse(self):
        """Toplam durağan görünürken yönetilen fonlar satmışsa cümle onu söyler."""
        self.assertIn("yönetilen fonlar net 50 lot sattı, endeksi izleyen fonlar 48 lot aldı", self.soz(net=-2.0, ynet=-50.0, ywas=200.0, enet=48.0, ewas=800.0))
        self.assertIn("yönetilen fonlar net 50 lot aldı, ellerindeki pay %5,0 arttı; endeksi izleyen fonlarınki neredeyse değişmedi", self.soz(net=50.0, was=11000.0, ynet=50.0, ywas=1000.0, enet=0.0, ewas=10000.0))

    def test_tek_fon(self):
        """Tek fon tutuyorsa adı söylenir, fiiller tekildir; oran anlamsızsa (fonun payı dolaşımda sayılmıyor) yazılmaz."""
        x = dict(durum(net=100.0, n=1), rows=[{"f": "YON", "lots": 1100.0}, {"f": "IKI", "lots": 0}])
        self.assertEqual(" ".join(s for s, _ in T.say(x)), "AAAAA hissesini, raporu okunan 20 fondan yalnız YON tutuyor: 1,10 bin lot, borsada dolaşan payların %2,3 kadarı. Kasım ayında fonlar net 100 lot aldı; ellerindeki pay %10,0 arttı. "
                                                           "Ortalama maliyeti 50,00 TL, fiyat 60,00 TL: %20,0 kârda.")
        self.assertEqual(T.say(dict(x, share=None))[0][0], "AAAAA hissesini, raporu okunan 20 fondan yalnız YON tutuyor: 1,10 bin lot.")
        self.assertEqual((T.part(5, 10), T.part(11, 10), T.part(5, None)), (50.0, None, None))

    def test_degisimi_az_bilinen(self):
        """Dört fon tutarken önceki ayı bilinen tek fon satmışsa “paylar %100 azaldı” denmez: payın yarısından azının geçmişi biliniyorsa değişim cümlesi yoktur."""
        self.assertIn("fonlar net 100 lot aldı", " ".join(s for s, _ in T.say(dict(durum(net=100.0), seen=T.SEEN))))
        self.assertEqual(len(T.say(dict(durum(net=-900.0), seen=0.49))), 2)

    def test_onceki_ay_yoksa(self):
        x = durum(net=0.0, was=0.0)
        x["prev"], x["lots"] = 0, 500.0
        self.assertEqual(len(T.say(x)), 2)
        self.assertEqual(T.say(None), [])

    def test_sozlesme(self):
        """sahip.ozet için: BIST dışında boş."""
        self.assertEqual(T.ozet({"kind": "US", "code": "AAPL"}), [])
        with mock.patch.object(T, "holders", lambda s: durum(net=100.0)):
            o = T.ozet({"kind": "EQ", "code": "AAAAA"})
        self.assertEqual(([x["ton"] for x in o], {x["cmd"] for x in o}), (["mid", "good", "good"], {"AAAAA TUTAN"}))


class Ortusme(unittest.TestCase):
    def test_ortusme(self):
        h = lambda **k: {s: (0, 0, 0, 0, w) for s, w in k.items()}
        self.assertEqual(T.overlap(h(A=40, B=40), h(A=20, B=20)), (100.0, ["A", "B"]))              # nakit oranı farklı, hisseleri aynı
        o, s = T.overlap(h(A=60, B=40), h(A=30, C=70))
        self.assertAlmostEqual(o, 30.0)
        self.assertEqual((s, T.overlap(h(A=1), h(B=1))[0], T.overlap({}, h(A=1))[0]), (["A"], 0.0, 0.0))


# --- iş ----------------------------------------------------------------------------------------------------------
class Baglam:
    later = None

    def step(self, *a):
        pass

    def sleep(self, s):
        pass

    def again(self, s):
        self.later = s


def kayit(idx, code, month=11, week=0, year=2026):
    return {"idx": idx, "code": code, "name": code, "ts": "2026-12-04 10:00", "year": year, "month": month, "week": week}


class Is(unittest.TestCase):
    def setUp(self):
        temizle()
        self.addCleanup(temizle)
        inst.upsert([{"kind": "EQ", "code": f"H{i:04d}", "name": f"H{i:04d}"} for i in range(120)])
        mdb.many("INSERT INTO bars(inst,d,c,src) VALUES(?,?,?,1)", [(inst.iid(f"EQ:H{i:04d}"), d, 10.0 + i) for i in range(120) for d in (20261130, 20261030)])
        fon = ("BUY", "ORT", "KUC", "YOK")
        mdb.many("INSERT INTO fund_d(code,d,px,shares) VALUES(?,?,?,?)", [(k, d, 1.0, n * 1e6) for k, n in zip(fon, (900, 500, 100, 1)) for d in (20261030, 20261102, 20261130, 20261201)])
        mdb.many("INSERT INTO fund_a(code,d,data) VALUES(?,?,?)", [(k, d, json.dumps({"hs": 0.0 if k == "YOK" else 80.0})) for k in fon for d in (20261030, 20261130)])
        self.liste = [kayit(1, "BUY"), kayit(2, "ORT"), kayit(3, "KUC"), kayit(4, "YOK")]
        self.istek = []
        J._px.clear()
        yama = [mock.patch.object(J, "GAP", 0), mock.patch.object(J, "months", lambda d: [202611]), mock.patch.object(J, "shares", lambda *a: None), mock.patch.object(fund, "board", lambda *a: {"f": {}}),
                mock.patch.object(J.kapfon, "reports", lambda a, b: self.istek.append(("liste", a, b)) or self.liste), mock.patch.object(J.kapfon, "attachments", self.ek), mock.patch.object(J.kapfon, "document", self.belge), mock.patch.object(J.kapfon, "read", lambda p: p), mock.patch.object(J.kapx, "pdf_pages", lambda b: b)]
        for y in yama:
            y.start()
            self.addCleanup(y.stop)

    def ek(self, idx):
        self.istek.append(("ek", idx))
        return [{"id": f"{idx}", "name": f"{idx}.pdf", "ext": "pdf"}]

    def belge(self, oid):
        """Fonun %80'i tek hissede; tutar TEFAS'takiyle aynı."""
        n = {"1": 900, "2": 500, "3": 100}[oid] * 1e6
        return rapor([satir("H0000", n * 0.8 / 10, 10.0, 9.0)], total=n)

    def test_sira_ve_kaldigi_yerden(self):
        """Hissesi en çok olan fondan başlar, turun sınırında durur, sonraki turda yalnız kalanı ister; hissesi olmayan fon hiç istenmez."""
        c = Baglam()
        self.assertEqual(J.run(c, limit=2), "Kasım 2026: 2 rapor; bu tur 2 okundu; 1 rapor sonraki tura kaldı")
        self.assertEqual(([x[1] for x in self.istek if x[0] == "ek"], c.later), ([1, 2], 600))
        c = Baglam()
        self.assertIn("bu tur 1 okundu", J.run(c))
        self.assertEqual(([x[1] for x in self.istek if x[0] == "ek"], c.later), ([1, 2, 3], None))
        self.istek.clear()
        J.run(Baglam())
        self.assertEqual(self.istek, [])                                            # ay tamam: liste de rapor da yeniden istenmez
        self.assertEqual(T.holders("H0000")["n"], 3)

    def test_duzeltilmis_rapor(self):
        """Aynı ay için sonradan verilen rapor öncekinin yerine geçer ve yeniden okunur."""
        J.run(Baglam())
        x = cache.read("pdr:liste:202611")[0]
        cache.write("pdr:liste:202611", dict(x, rs=x["rs"] + [kayit(9, "BUY")]), "KAP")
        self.istek.clear()
        with mock.patch.object(J.kapfon, "document", lambda oid: self.belge("1")):
            J.run(Baglam())
        self.assertEqual([q[1] for q in self.istek if q[0] == "ek"], [9])

    def test_sinir_koyarsa(self):
        """KAP yavaşla derse o ana dek okunanlar durur, iş bir saat sonra kaldığı yerden sürer; hiç okunamamışsa hata sayılır."""
        def ek(idx):
            if idx != 1:
                raise FetchError(errors.RATE, "", source="kap")
            return self.ek(idx)
        c = Baglam()
        with mock.patch.object(J.kapfon, "attachments", ek):
            r = J.run(c)
            self.assertIn("durdu", r)
            self.assertEqual((c.later, mdb.val("SELECT COUNT(*) FROM pdr")), (3600, 1))
            with self.assertRaises(FetchError):
                J.run(Baglam())

    def test_kapali_kaynak(self):
        """Kullanıcı KAP'ı ayarlardan kapattıysa iş hata vermeden bekler."""
        with mock.patch.object(J.kapfon, "reports", mock.Mock(side_effect=FetchError(errors.OPEN, "KAP ayarlardan kapalı", source="kap"))):
            c = Baglam()
            self.assertIn("durdu", J.run(c))
            self.assertEqual(c.later, 3600)

    def test_tutmayan_karantinaya(self):
        with mock.patch.object(J.kapfon, "document", lambda oid: rapor([satir("H0000", 1e6, 11.0)], total=9e8)):
            self.assertIn("3 tanesi tutmadı", J.run(Baglam()))
        q = mdb.rows("SELECT src,key,reason FROM quarantine ORDER BY key")
        self.assertEqual((len(q), q[0]["src"], q[0]["key"]), (3, "kap.fon", "BUY 2026/11"))
        self.assertIn("kapanışlarıyla", q[0]["reason"])
        self.assertIsNone(T.view())

    def test_cok_ekli_bildirim(self):
        """Alım satımları ayrı dosyaya koyan şirkette hisse tablosu olan ek aranır."""
        self.liste = [kayit(1, "BUY")]
        with mock.patch.object(J.kapfon, "attachments", lambda i: [{"id": "bos", "name": "a.pdf", "ext": "pdf"}, {"id": "1", "name": "rapor.pdf", "ext": "pdf"}, {"id": "x", "name": "b.xlsx", "ext": "xlsx"}]), \
                mock.patch.object(J.kapfon, "document", lambda oid: rapor([]) if oid == "bos" else self.belge(oid)):
            J.run(Baglam())
        self.assertEqual(T.month(202611).F["BUY"]["n"], 1)

    def test_ilk_kurulum(self):
        """Rapor, o günün kapanışları ve fonun büyüklüğüyle sınanır; onlar inmeden KAP'a gidilmez."""
        mdb.ex("DELETE FROM bars")
        c = Baglam()
        self.assertIn("bekleniyor", J.run(c))
        self.assertEqual((self.istek, c.later), ([], 1800))

    def test_neden_yok(self):
        """Dökümü olmayan fonun nedeni ayrılır: hissesi yok, KAP'ta raporu yok, ilk 225'te değil, sırada bekliyor."""
        J.run(Baglam(), limit=1)
        mdb.many("INSERT OR REPLACE INTO fund_a(code,d,data) VALUES(?,20261130,?)", [("GIZ", '{"hs": 90}'), ("ALT", '{"hs": 0.4}')])
        self.assertEqual([T.unread(k) for k in ("YOK", "ALT", "GIZ", "KUC")], [("yok", 0.0), ("yok", 0.4), ("kap", None), ("sira", None)])
        with mock.patch.object(T, "MOST", 2):
            self.assertEqual(T.unread("KUC"), ("uzak", 3))
        inst.upsert([{"kind": "FON", "code": "GIZ", "name": "Örnek Portföy Özel Fon", "ccy": "TRY"}])
        self.assertIn("KAP'ta yok", fn.run("TUTAN", {"s": "FON:GIZ"})["error"]["msg"])

    def test_rapor_secimi(self):
        """Aylık rapor haftalıktan, ay sonuna yakın hafta uzağından önce gelir; borsa fonu TEFAS koduna çevrilir; başka ayın raporu alınmaz."""
        r = J.choose([kayit(1, "HAF", 0, 48), kayit(2, "HAF", 0, 47), kayit(3, "HAF", 0, 44), kayit(4, "AYL", 0, 47), kayit(5, "AYL", 11), kayit(6, "ESK", 10), kayit(7, "BRSF", 11), kayit(8, "BRSF", 11)], 202611, {"BRSF": "BYF"})
        self.assertEqual({k: v["idx"] for k, v in r.items()}, {"HAF": 2, "AYL": 5, "BYF": 8})


class Adlar(unittest.TestCase):
    def test_takma_adlar_tek(self):
        """Bir ekranın kodu ya da takma adı başka ekranda da yazılıysa sonra yüklenen öncekini sessizce ele geçirir: HDS, ORT'un adıdır."""
        ad = {}
        for f in fn.REG.values():
            for a in {tr.fold(x).upper() for x in (f.code, *f.alias)}:
                ad.setdefault(a, []).append(f.code)
        self.assertEqual({a: v for a, v in ad.items() if len(v) > 1}, {})
        self.assertEqual([fn.lookup(k).code for k in ("HDS", "HOLDERS", "tutan")], ["ORT", "TUTAN", "TUTAN"])


class Kunye(unittest.TestCase):
    def test_degisince_yenilenir(self):
        """Fon künyesi bellekte durur; liste, ücret tablosu ya da adlar değişince yeniden kurulur."""
        temizle()
        fund.reset()
        self.addCleanup(fund.reset)
        self.addCleanup(temizle)
        self.assertEqual(fund.meta(), {})
        cache.write("fon:kunye", {"YON": ["Örnek Portföy Hisse Senedi Fonu", "YAT", "Hisse Senedi", "ORN", 2.0, True]}, "TEFAS")
        m = fund.meta()
        self.assertEqual((m["YON"]["fee"], m["YON"]["g"]), (2.0, "Hisse Senedi"))
        self.assertIs(fund.meta(), m)
        mdb.ex("INSERT INTO funds(code,name,typ,cat,r1y,updated) VALUES('YON','x','YAT','Hisse Senedi',12.5,1)")
        self.assertEqual(fund.meta()["YON"]["r1y"], 12.5)
        cache.write("fon:adlar", {"ESK": ["Örnek Portföy Kapanan Fon", "YAT"]}, "TEFAS")
        self.assertIn("ESK", fund.meta())


if __name__ == "__main__":
    unittest.main()

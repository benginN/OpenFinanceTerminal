"""Kaynak sayfalarının çözümlenmesi. Sayfalar gerçeğinin biçiminde, sayıları uydurma; ağa çıkılmaz."""
import unittest
from unittest import mock

from bt.core.errors import FetchError
from bt.sources import isy, kap
from tests.sahte import gerek


def tablo(*satirlar, cls="excelexport"):
    return f'<table class="{cls}">' + "".join("<tr>" + "".join(f"<td>{h}</td>" for h in s) + "</tr>" for s in satirlar) + "</table>"


def kart(kod, oran_basligi, kalemler, oranlar, rev, gecmis, temettu=True):
    """Şirket kartı. kalemler ve oranlar: (başlıklar, [yıl satırları]); yıllar yeniden eskiye 2028, 2027, 2026, 2025."""
    son = ["Tahmin", "Tahmin", "Tahmin", "Açıklanan"]
    p = tablo(["Unvan", kod + " A.Ş."], cls="companyTag")
    p += "<h2>Tahmin Güncellemeleri</h2>" + tablo(["Kalem", "", "", "", "Önceki Değere Göre Değişim", "", ""],
                                                  ["Kod", "Kapanış Fiyat (TL)", "Cari Tahmin (mn TL)", "Tahmin Güncelleme Tarihi", "1 Hafta (mn TL)", "1 Ay (mn TL)", "3 Ay (mn TL)"], [kod, "10,00"] + rev)
    p += "<h2>Hedef/Fiyat Revizyonları</h2>" + tablo(["", "", "1 Hafta Önceki", "", "", "1 Ay Önceki", "", "", "3 Ay Önceki", "", ""], ["Kod", "Öneri Tarihi", "Öneri", "Hedef", "Değişim (TL)"] + ["Öneri", "Hedef", "Değişim (TL)"] * 2,
                                                     [kod, "17.12.2026", "AL", "15,50", "", "AL", "14,00", "", "TUT", "11,00", ""])
    if temettu:
        p += "<h2>Temettü Tahmin Yıl 2028 2027 2026 2025</h2>" + tablo(["Kod", "Kapanış Fiyat", "Temettü Verim (%)", "Hisse Başı TL", "Dağıtma Oranı (%)", "Toplam Temettü (mn TL)", "Tahmin/ Gerçekleşen"],
                                                                       [kod, "10,00", "4,00 3,00 2,00 1,00", "0,4000 0,3000 0,2000 0,1000", "40 30 20 10", "400,0 300,0 200,0 100,0", "Tahmin Tahmin Gerçekleşen Gerçekleşen"])
    p += "<h2>Mutlak Rakamlar Tahmin Yıl 2028 2027 2026 2025</h2>" + tablo(["Kod"] + kalemler[0] + ["Tahmin/Açıklanan"], *[[kod] + s + [t] for s, t in zip(kalemler[1], son)])
    p += "<h2>Finansal Oranlar Tahmin Yıl 2028 2027 2026 2025</h2>" + tablo(["Kod"] + oranlar[0] + ["Tahmin/Açıklanan"], *[[kod] + s + [t] for s, t in zip(oranlar[1], son)])
    p += "<h2>Tarihsel Ortalamalar</h2>" + tablo([""] + sum(([h, ""] for h in oran_basligi), []), ["Kod"] + sum(([h + " Tahmin", "Prim/İsk. (%)"] for h in oran_basligi), []), [kod] + gecmis)
    return f"<html><body>{p}</body></html>"


@gerek("isy")
class SirketKarti(unittest.TestCase):
    """Sütunlar şirket türüne göre değişir; ad sıradan değil başlıktan bulunmalı."""

    def test_banka(self):
        k = isy.parse_card("BNK", kart("BNK", ["F/K", "PD/DD"],
                                       (["Özsermaye (mn TL)", "Net Kar (mn TL)", "Mevduat (mn TL)"], [["900,0", "250,0", "6.000,0"], ["700,0", "200,0", "5.000,0"], ["500,0", "150,0", "4.000,0"], ["400,5", "100,0", "3.000,0"]]),
                                       (["F/K", "F/Mevduat", "ROE (%)", "PD/DD"], [["2,0", "0,1", "31,0", "0,6"]] * 4),
                                       ["150,0 500,0 9.000,0", "07.12.2026 07.12.2026 07.12.2026", "0,0 0,0", "-15,0 20,0", "-30,0 40,0"], ["4,3", "-8,7", "1,1", "-15,0"]))
        self.assertEqual([(e["year"], e["actual"]) for e in k["est"]], [(2028, False), (2027, False), (2026, False), (2025, True)])
        e = k["est"][2]
        self.assertEqual((e["equity"], e["net"], e["deposits"], e["pb"], e["roe"]), (500.0, 150.0, 4000.0, 0.6, 31.0))
        self.assertNotIn("ebitda", e)
        self.assertEqual((e["dps"], e["payout"], e["div"]), (0.2, 20.0, 200.0))
        self.assertEqual([r["k"] for r in k["rev"]], ["net", "equity"])
        self.assertEqual((k["rev"][0]["m1"], k["rev"][0]["m3"]), (-15.0, -30.0))
        self.assertIsNone(k["rev"][1]["m1"])                          # üç değere iki fark: hangisinin olduğu bilinemez
        self.assertEqual(k["avg"], {"pe": 4.3, "pe_prem": -8.7, "pb": 1.1, "pb_prem": -15.0})
        self.assertEqual((k["rec"]["d"], k["rec"]["w1"]["px"], k["rec"]["m3"]), (20261217, 15.5, {"rec": "TUT", "px": 11.0}))

    def test_gyo_ozkaynagi_favok_sayilmaz(self):
        k = isy.parse_card("GYO", kart("GYO", ["F/K", "FD/FAVÖK", "PD/DD"],
                                       (["Satışlar (mn TL)", "Net Kar (mn TL)", "Özsermaye (mn TL)"], [["40,0", "9,0", "300,0"], ["30,0", "8,0", "250,0"], ["20,0", "7,0", "200,0"], ["10,0", "6,0", "150,0"]]),
                                       (["F/K", "ROE (%)", "ROA (%)", "PD/DD"], [["6,3", "7,0", "5,8", "0,4"]] * 4),
                                       ["7,0 200,0 20,0", "16.12.2026 16.12.2026 16.12.2026", "0,0 0,0 0,0", "1,0 -2,0 18,0", "1,0 -2,0 18,0"], ["5,4", "3,0", "5,2", "-40,1", "0,5", ""], temettu=False))
        e = k["est"][2]
        self.assertEqual((e["sales"], e["net"], e["equity"]), (20.0, 7.0, 200.0))
        self.assertNotIn("ebitda", e)
        self.assertNotIn("dps", e)
        r = {x["k"]: x for x in k["rev"]}
        self.assertEqual((r["net"]["m1"], r["equity"]["m1"]), (1.0, -2.0))
        self.assertIsNone(r["sales"]["m1"])                           # değerin %90'ı kadar fark: kaynak para birimini değiştirmiş
        self.assertEqual((k["avg"]["ev_ebitda"], k["avg"]["ev_ebitda_prem"], k["avg"]["pb"]), (5.2, -40.1, 0.5))
        self.assertIsNone(k["avg"]["pb_prem"])

    def test_taninmayan_sayfa_hatadir(self):
        with self.assertRaises(FetchError):
            isy.parse_card("XXX", "<html><body>" + tablo(["Bakım", "Çalışması"]) + "</body></html>")


class KapSirketleri(unittest.TestCase):
    def test_kimlik_buyuk_harfli_de_olabilir(self):
        """Eski üyelerin kimliği büyük harfle yazılı; tanınmazsa o şirketin unvanı, ortakları ve bilanço günü sessizce boş kalır."""
        k = lambda oid, ad, kod, il: '{\\"mkkMemberOid\\":\\"%s\\",\\"kapMemberTitle\\":\\"%s\\",\\"relatedMemberTitle\\":null,\\"stockCode\\":\\"%s\\",\\"cityName\\":%s}' % (oid, ad, kod, il)
        page = "[" + ",".join([k("4028e4a1%04x" % i, f"ŞİRKET {i} A.Ş.", f"S{i:03d}", '\\"ANKARA\\"') for i in range(400)] + [k("1DE05DAA82C3", "BÜYÜK \\u0026 HARF A.Ş.", "BHARF, BHF", "null"), k("1DE05DAA82C4", "KODSUZ A.Ş.", "", "null")]) + "]"
        with mock.patch.object(kap, "fetch", lambda *a, **q: mock.Mock(text=lambda: page)):
            v = kap.companies()
        self.assertEqual(len(v), 401)
        self.assertEqual((v[-1]["oid"], v[-1]["codes"], v[-1]["title"], v[-1]["city"]), ("1DE05DAA82C3", ["BHARF", "BHF"], "BÜYÜK & HARF A.Ş.", ""))


if __name__ == "__main__":
    unittest.main()

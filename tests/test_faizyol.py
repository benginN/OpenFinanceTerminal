"""Faiz yolu (WIRP): ay ortalamalarının toplantılara ayrılması, olasılık, resmî yayınların okunması, cümleler, kaynak yokken ekran. Ağa çıkmaz."""
from __future__ import annotations

import datetime as dt
import json
import re
import unittest
from unittest import mock

from bt import dil, fn
from bt.core import errors, paths
from bt.model import faizyol as F
from bt.sources import merkez as K

fn.load_all()
# 24 Aralık 2026, Fed fonları vadelileri: 100 − fiyat
ORT = {202612: 4.07, 202701: 4.17, 202702: 4.355, 202703: 4.44, 202704: 4.545, 202705: 4.63, 202706: 4.70, 202707: 4.735, 202708: 4.76, 202709: 4.76, 202710: 4.76, 202711: 4.735, 202712: 4.705, 202801: 4.695, 202802: 4.64}


class Ayristirma(unittest.TestCase):
    def setUp(self):
        self.gun = [t.d for t in F.toplantilar("FED", 20261224)]
        self.a = F.ayristir(4.14, [F.ay_dilimi(k, v) for k, v in ORT.items()], self.gun)

    def test_toplanti_toplanti(self):
        self.assertEqual([(x["d"], round(x["bp"], 1)) for x in self.a[:7]], [(20270127, 21.5), (20270317, 18.8), (20270428, 8.7), (20270609, 10.0), (20270728, 3.0), (20270915, 0.0), (20271117, -5.5)])
        self.assertEqual([round(F.olasilik(x["bp"])[1]) for x in self.a[:7]], [86, 75, 35, 40, 12, 0, 22])

    def test_hangi_ay_kullanildi(self):
        self.assertEqual([(x["nasil"], x["a"] // 100, x["g"]) for x in self.a[:3]], [("sonraki", 202702, 0), ("bol", 202703, 17), ("sonraki", 202705, 0)])          # 17 Mart: Nisan'da da toplantı var

    def test_karar_olmayan_toplanti_sayilmaz(self):
        self.assertNotIn(20271027, self.gun)
        self.assertIn(20271027, [t.d for t in F.toplantilar("FED", 20271001, 20271031, ara=True)])
        self.assertEqual(self.a[5]["a"] // 100, 202710)          # 15 Eylül'den sonraki faiz Ekim'in ortalamasıdır

    def test_ay_ortalamasi_geri_kurulur(self):
        """Bulunan basamaklardan ay ortalamaları yeniden hesaplanınca vadeli fiyatlar çıkmalı."""
        for ym in (202702, 202703, 202705, 202706, 202708):
            a, z, v = F.ay_dilimi(ym, ORT[ym])
            g, d = [], a
            while d <= z:
                g.append(F.duzey(4.14, self.a, d))
                d = F.ileri(d, 1)
            self.assertAlmostEqual(sum(g) / len(g), v, places=6)

    def test_olasilik(self):
        yuvar = lambda bp: (F.olasilik(bp)[0], round(F.olasilik(bp)[1], 1))
        self.assertEqual([yuvar(x) for x in (0, 12.5, -5.5, 25, 31, -50)], [(0, 0.0), (0, 50.0), (0, 22.0), (1, 0.0), (1, 24.0), (2, 0.0)])

    def test_dagilimin_ortalamasi_beklenen_yoldur(self):
        for x, p in zip(self.a, F.dagilim(self.a)):
            self.assertAlmostEqual(sum(p.values()), 100, places=6)
            self.assertAlmostEqual(sum(k * v for k, v in p.items()) / 100 * 25, (x["sonra"] - 4.14) * 100, places=6)

    def test_eksik_ay_uydurulmaz(self):
        a = F.ayristir(4.14, [F.ay_dilimi(k, ORT[k]) for k in (202701, 202702)], self.gun)
        self.assertEqual([x["d"] for x in a], [20270127])


class Okuyucular(unittest.TestCase):
    def test_effr(self):
        v = K._nyfed({"refRates": [{"effectiveDate": "2026-12-23", "type": "EFFR", "percentRate": 4.14, "targetRateFrom": 4.0, "targetRateTo": 4.25}, {"effectiveDate": "2026-12-09", "type": "EFFR", "percentRate": 3.89, "targetRateFrom": 3.75, "targetRateTo": 4.0}]})
        self.assertEqual([(x["d"], x["v"], x["ust"]) for x in v], [(20261209, 3.89, 4.0), (20261223, 4.14, 4.25)])

    def test_hazine(self):
        v = K._hazine('Date,"1 Mo","1.5 Month","3 Mo","1 Yr","10 Yr"\n12/24/2026,4.35,4.44,4.46,4.77,5.04\n12/23/2026,4.35,,4.46,4.75,5.03\n')
        self.assertEqual(v, [{"d": 20261223, "v": {1: 4.35, 3: 4.46, 12: 4.75}}, {"d": 20261224, "v": {1: 4.35, 1.5: 4.44, 3: 4.46, 12: 4.77}}])

    def test_ecb_anketi(self):
        b = "survey_prov,vintage,vintage_date,measure,question_no,series_key,item,area,frequency,horizon,units,time_stamp,date_str,date_descr,category,bin_descr,value\n"
        s = lambda olcu, sik, gun, v: f"SMA,Dec-26,01/12/2026 00:00,{olcu},1.1,SMA.DEC26.{olcu}.{sik}.I.U2._Z.DFR,DFR,U2,{sik},1,I,{gun} 00:00,NULL,NULL,_Z,NULL,{v}\n"
        o = lambda bp, v: f"SMA,Dec-26,01/12/2026 00:00,MEAN,1.2,SMA.DEC26.MEAN._Z.PR.U2.{bp}.DFR_SIZE_DIST_SEC,DFR_SIZE_DIST_SEC,U2,_Z,NULL,PR,,NULL,28-Feb-27,{bp},{bp} bps,{v}\n"
        v = K._ecb_anket(b + "".join(s(k, "GC", "31/03/2027", x) for k, x in (("P25", 2.75), ("MEDIAN", 3), ("P75", 3))) + "".join(s(k, "Q", "31/12/2027", x) for k, x in (("P25", 2.5), ("MEDIAN", 2.75), ("P75", 3))) + o(0, 78.6) + o(25, 20.3))
        self.assertEqual((v["ay"], v["yol"], v["dag"]), (202612, [[20270331, 2.75, 3.0, 3.0], [20271231, 2.5, 2.75, 3.0]], {"20270228": [[0, 78.6], [25, 20.3]]}))

    def test_anket_listeleri(self):
        self.assertEqual(K._nyfed_liste('<a href="/medialibrary/media/markets/survey/2026/oct-2026-data.xlsx">Data</a><a href="/medialibrary/media/markets/survey/2024/apr-may-2024-data.xlsx">'), [(202610, "https://www.newyorkfed.org/medialibrary/media/markets/survey/2026/oct-2026-data.xlsx"), (202404, "https://www.newyorkfed.org/medialibrary/media/markets/survey/2024/apr-may-2024-data.xlsx")])
        y = "/stats/ecb_surveys/sma/shared/pdf/ecb."
        self.assertEqual([d for d, _ in K._ecb_liste(f"href='{y}smar261218_december.en.csv' href='{y}sma261130_questionnaire.en.pdf' {y}smar210618_june_2021_results.en.csv")], [20261202, 20210602])          # ikincinin soru formu listede yok

    def test_ingiltere_politika_faizi(self):
        self.assertEqual(K._boe_faiz("<style>Current Bank Rate 9%</style><p>Current Bank Rate</p> <span>4%</span><p>Next due: 4 February 2027</p>"), {"v": 4.0})
        self.assertEqual(K._boe_faiz("<b>Current Bank Rate</b><b>3.75%</b>"), {"v": 3.75})
        with self.assertRaises(errors.FetchError):
            K._boe_faiz("<p>Bank Rate is reviewed eight times a year</p>")

    def test_ingiltere_anketi(self):
        hucre = lambda xs: "<tr>" + "".join(f"<td><p>{x}</p></td>" for x in xs) + "</tr>"
        yol = [("4 February 2027 MPC", 4.25, 4.25, 4.25, 87), ("18 March 2027 MPC", 4.25, 4.25, 4.5, 87), ("End-2027 Q4", 4, 4.25, 4.5, 85), ("One year ahead (December 2027 MPC)", 4, 4.25, 4.5, 85)]
        olas = [("&lt;3.75%", 1), ("4.00%", 20.5), ("4.25%", 78.5), ("&gt;4.50%", 0)]
        t = ("<p>The survey was open from 2–4 December 2026 with responses being received from 88 market participants.</p><p>1a) Bank Rate after the following MPC meetings?</p>"
             "<table><tr><td></td><th>25th percentile</th><th>50th</th><th>75th</th><th>Number of responses</th></tr>" + "".join(hucre(x) for x in yol) + "</table>"
             "<p>probability of the following levels after the 4 February 2027 meeting?</p><table>" + "".join(hucre(x) for x in olas) + "</table>")
        v = K._boe_anket(t)
        self.assertEqual((v["d"], v["yol"]), (20261204, [[20270204, 4.25, 4.25, 4.25], [20270318, 4.25, 4.25, 4.5], [20271231, 4.0, 4.25, 4.5], [20271231, 4.0, 4.25, 4.5]]))
        self.assertEqual(v["dag"], {"20270204": [[3.5, 1.0], [4.0, 20.5], [4.25, 78.5], [4.75, 0.0]]})
        with self.assertRaises(errors.FetchError):
            K._boe_anket("<p>No survey</p>")
        self.assertTrue(K.boe_anket_adresi(20261217).endswith("/2026/market-participants-survey-results-december-2026"))


class ToplantiListesi(unittest.TestCase):
    """config/toplanti.csv elle güncellenir; yanlış satır bütün hesabı kaydırır."""

    def test_satirlar(self):
        for kod in ("FED", "ECB", "BOE", "TCMB"):
            xs = F.toplantilar(kod, ara=True)
            self.assertTrue(xs, kod)
            ds = [x.d for x in xs]
            self.assertEqual(ds, sorted(set(ds)), kod)
            for x in xs:
                g = dt.date(x.d // 10000, x.d // 100 % 100, x.d % 100)
                self.assertLess(g.weekday(), 5, x)
                self.assertIn(x.tur, ("karar", "ara", "taslak"))
                self.assertTrue(x.url.startswith("https://"), x)

    def test_aralik(self):
        """Art arda iki karar arasında üç haftadan az, on üç haftadan çok olmaz: atlanmış ya da iki kez yazılmış toplantı burada görünür."""
        for kod in ("FED", "ECB", "BOE", "TCMB"):
            ds = [F._g(x.d) for x in F.toplantilar(kod)]
            for a, b in zip(ds, ds[1:]):
                self.assertTrue(21 <= (b - a).days <= 91, (kod, a, b))

    def test_anket_arsivi(self):
        for s in (paths.CONFIG / "faizanket.csv").read_text(encoding="utf-8").splitlines():
            if s and not s.startswith("#"):
                kod, ay, d, q = s.split(";")
                yol = [(int(h), [float(x) for x in v.split("/")]) for h, v in (x.split(":") for x in q.split(" "))]
                self.assertEqual([h for h, _ in yol], sorted(h for h, _ in yol), (kod, ay))
                self.assertTrue(all(a <= m <= b for _, (a, m, b) in yol), (kod, ay))
                self.assertGreater(yol[0][0], int(d))


FED, BOE = F.BANKA["USA"], F.BANKA["GBR"]


class Cumleler(unittest.TestCase):
    """Eşikler: ihtimal %50 ve üstüyse artış ya da indirim beklenir, %5'in altı yazılmaz; kesinleşen adımdan sonra %10'un altı yazılmaz."""

    def soz(self, bp, eski=None, zaman="bir ay önce", b=FED):
        return F.toplanti_cumlesi(b, {"d": 20270127, "bp": bp}, None if eski is None else {"bp": eski}, zaman)

    def test_artis_ve_indirim(self):
        self.assertEqual(self.soz(21.5, 16.8), "Piyasa 27 Ocak toplantısında Fed'in faizi 0,25 puan artırmasına %86 ihtimal veriyor; bir ay önce bu ihtimal %67 idi.")
        self.assertEqual(self.soz(-15, -30, b=BOE), "Piyasa 27 Ocak toplantısında İngiltere Merkez Bankası'nın faizi 0,25 puan indirmesine %60 ihtimal veriyor; bir ay önce bu ihtimal %100 idi.")
        self.assertEqual(self.soz(15), "Piyasa 27 Ocak toplantısında Fed'in faizi 0,25 puan artırmasına %60 ihtimal veriyor.")
        self.assertEqual(self.soz(15, -4), "Piyasa 27 Ocak toplantısında Fed'in faizi 0,25 puan artırmasına %60 ihtimal veriyor; bir ay önce artış beklemiyordu.")

    def test_esikler(self):
        self.assertIn("artırmasına %50 ihtimal", self.soz(12.5))
        self.assertIn("artırmasına %50 ihtimal", self.soz(12.4))                           # ekranda %50 yazan sayı "beklemiyor" diye anlatılmaz
        self.assertEqual(self.soz(12, 6), "Piyasa 27 Ocak toplantısında Fed'in faizi değiştirmesini beklemiyor; 0,25 puan artış ihtimali %48; bir ay önce bu ihtimal %24 idi.")
        self.assertEqual(self.soz(-2, 6), "Piyasa 27 Ocak toplantısında Fed'in faizi değiştirmesini beklemiyor; 0,25 puan indirim ihtimali %8.")
        self.assertEqual(self.soz(1, 6), "Piyasa 27 Ocak toplantısında Fed'in faizi değiştirmesini beklemiyor.")
        self.assertEqual(self.soz(26, 20), "Piyasa 27 Ocak toplantısında Fed'in faizi 0,25 puan artırmasına kesin gözüyle bakıyor.")
        self.assertEqual(self.soz(-35), "Piyasa 27 Ocak toplantısında Fed'in faizi en az 0,25 puan indirmesini bekliyor; 0,50 puan ihtimali %40.")

    def test_anket(self):
        adim = lambda *bp, dag=(): {"d": 20261019, "adim": [{"d": g, "bp": x, "dag": list(dag) if not i else []} for i, (g, x) in enumerate(zip((20270127, 20270317, 20270428), bp))]}
        self.assertEqual(F.anket_cumlesi(FED, adim(-1.5, 25, 0)), "New York Fed'in 19 Ekim anketinde orta yanıt, faizin 27 Ocak toplantısında değişmeyeceği, 17 Mart toplantısında 0,25 puan artacağı yönünde.")
        self.assertEqual(F.anket_cumlesi(FED, adim(-25, 0, 0)), "New York Fed'in 19 Ekim anketinde orta yanıt, faizin 27 Ocak toplantısında 0,25 puan ineceği yönünde.")
        self.assertEqual(F.anket_cumlesi(FED, adim(0, 0, 0)), "New York Fed'in 19 Ekim anketinde orta yanıt, faizin 28 Nisan toplantısına kadar değişmeyeceği yönünde.")
        ecb = F.BANKA["EURO"]
        self.assertEqual(F.anket_cumlesi(ecb, adim(0, 25, dag=[[0, 78.6], [25, 20.3], [50, 0.8]])), "Avrupa Merkez Bankası'nın 19 Ekim anketinde analistler 27 Ocak toplantısında faizin değişmemesine %79, artmasına %21 ihtimal verdi.")
        self.assertEqual(F.anket_cumlesi(ecb, adim(0, dag=[[0, 97], [25, 3]])), "Avrupa Merkez Bankası'nın 19 Ekim anketinde analistler 27 Ocak toplantısında faizin değişmesini beklemiyordu.")
        self.assertEqual(F.anket_cumlesi(ecb, adim(-25, dag=[[0, 30], [-25, 70]])), "Avrupa Merkez Bankası'nın 19 Ekim anketinde analistler 27 Ocak toplantısında faizin inmesine %70 ihtimal verdi.")

    def test_turkiye(self):
        a = lambda *v: {"ay": 202612, "bas": 36.0, "son": 29.23, "adim": [{"d": g, "sonra": x, "bp": (x - o) * 100} for g, x, o in zip((20270121, 20270318), v, (36.0, *v))]}
        self.assertEqual(F.turkiye_cumlesi(a(36.0, 34.82)), "TCMB'nin Aralık 2026 anketine katılanlar, politika faizinin 21 Ocak toplantısında %36,00 düzeyinde kalmasını, 18 Mart toplantısında %34,82 düzeyine inmesini bekliyor.")
        self.assertEqual(F.turkiye_cumlesi(a(36.1, 36.0)), "TCMB'nin Aralık 2026 anketine katılanlar, politika faizinin 21 Ocak toplantısında %36,00 düzeyinde kalmasını bekliyor.")
        self.assertEqual(F.turkiye_cumlesi(a(35.0)), "TCMB'nin Aralık 2026 anketine katılanlar, politika faizinin 21 Ocak toplantısında %35,00 düzeyine inmesini bekliyor; bugün %36,00.")
        self.assertEqual(F.turkiye_cumlesi(a()), "TCMB'nin Aralık 2026 anketine katılanlar 12 ay sonrası için politika faizini %29,23 bekliyor; bugün %36,00.")

    def test_uzak_ve_zirve(self):
        yol = lambda k, son, *adim: {"ana": {"k": k, "d": 20261224, "bas": 4.0, "son": son, "adim": [{"d": g, "sonra": v} for g, v in zip((20270127, 20270317, 20270915, 20271117), adim)]}}
        self.assertEqual(F.ufuk_cumlesi(yol("vadeli", 4.09)), "On iki ay sonrası için beklenen faiz %4,09, bugünkünden farksız.")
        self.assertEqual(F.ufuk_cumlesi(yol("vadeli", 3.5)), "On iki ay sonrası için beklenen faiz %3,50: bugünkünden 0,50 puan düşük.")
        self.assertEqual(F.ufuk_cumlesi({"egri": yol("egri", 4.5)["ana"]}), "Devlet tahvili eğrisi on iki ay sonrası için yaklaşık %4,50 gösteriyor; bugünkünden 0,50 puan yüksek.")
        self.assertEqual(F.zirve_cumlesi(yol("vadeli", 4.6, 4.2, 4.5, 4.7, 4.6)), "Yolun en yüksek noktası Eylül 2027: %4,70; sonrasında hafif iniş bekleniyor.")
        self.assertEqual(F.zirve_cumlesi(yol("vadeli", 4.6, 4.2, 4.5, 4.7, 4.66)), "")                           # dönüş 0,05 puandan küçük
        self.assertEqual(F.zirve_cumlesi(yol("vadeli", 4.6, 4.2, 4.5, 4.6, 4.7)), "")                            # en yüksek noktası sonunda: dönüş yok

    def test_tuttu(self):
        k = lambda b, g: {"b": b, "g": g}
        self.assertEqual([F.tuttu("USA", k(4.0, x)) for x in (4.0, 4.1, 4.125, 4.25)], [True, True, False, False])
        self.assertEqual([F.tuttu("TUR", k(37.75, x)) for x in (38.0, 37.0)], [True, False])
        self.assertEqual(F.karar_cumlesi("USA", [k(4, 4)] * 4), "")                         # dört kararla başarı söylenmez
        self.assertEqual(F.karar_cumlesi("USA", [k(4, 4)] * 5), "Toplantıdan önceki beklenti son 5 kararın hepsinde tuttu.")
        self.assertEqual(F.karar_cumlesi("USA", [k(4, 4)] * 5 + [k(4, 4.25)]), "Toplantıdan önceki beklenti son 6 kararın 5 tanesinde tuttu.")


def _gunler(a, b):
    g, son = F._g(a), F._g(b)
    while g <= son:
        if g.weekday() < 5:
            yield g.year * 10000 + g.month * 100 + g.day
        g += dt.timedelta(days=1)


class Kaynaklar(unittest.TestCase):
    """Bugün 27 Aralık 2026; depo ve ağ yerine elde kurulmuş veriler. Vadelinin yayımlanan sürümde olmaması da burada sınanır."""

    def setUp(self):
        basamak = ((20260916, 3.63, 3.5), (20261209, 3.88, 3.75), (99999999, 4.14, 4.0))
        effr = [[d, *next((v, alt, alt + 0.25) for s, v, alt in basamak if d <= s)] for d in _gunler(20260601, 20261223)]
        ff = {str(k): [[20261124, v - (0.05 if k > 202701 else 0)], [20261208, v], [20261217, v]] for k, v in {202611: 3.88, **ORT}.items()}
        egri = [[20261224, {"1": 4.35, "1.5": 4.44, "2": 4.45, "3": 4.46, "4": 4.5, "6": 4.58, "12": 4.77, "24": 4.8}]]
        self.v = {"effr": effr, "ffson": {"d": 20261224, "v": {str(k): v for k, v in ORT.items()}}, "ff": ff, "hazine": egri,
                  "anket:ECB": {202612: {"d": 20261202, "yol": [[20270228, 2.75, 2.75, 2.75], [20270331, 2.75, 3.0, 3.0], [20270430, 2.75, 3.0, 3.0]], "dag": {"20270228": [[0, 78.6], [25, 20.6]]}}}}
        self.seri = {"ECBRATE": ([20250611, 20260617, 20260916, 20261223], [2.0, 2.25, 2.5, 2.75]), "POLITIKA": ([20260901, 20261001, 20261101], [37.0, 36.0, 36.0]), "TLREF": (list(_gunler(20261201, 20261225)), [36.4] * 19)}
        self.ay = {"POLITIKA": {202609: 37.0, 202610: 36.0, 202611: 36.0}, "BEKFAIZ1": {202609: 37.0, 202610: 36.0, 202612: 36.0}, "BEKFAIZ2": {202612: 36.0}, "BEKFAIZ3": {202612: 34.82}, "BEKFAIZ12": {202611: 28.9, 202612: 29.23}}
        for yer, ad, yeni in ((F, "_al", lambda k, ttl, f, src, wait: self.v.get(k)), (F.cal, "today", lambda: 20261227), (F.M, "veri", lambda k, *a, **kw: self.seri.get(k, ([], []))), (F.M, "aylik", lambda k, *a: self.ay.get(k, {})),
                              (F.M, "tr_takvim", lambda a, b, *q, **kw: ([x for x in ({"d": 20260911, "seri": "BEK12"}, {"d": 20261016, "seri": "BEK12"}, {"d": 20261211, "seri": "BEK12"}, {"d": 20270121, "seri": "POLITIKA"}, {"d": 20270318, "seri": "POLITIKA"}) if a <= x["d"] <= b], [])),
                              (F.M, "egri_faiz", lambda t: (0, [])), (F.UL, "faiz_seri", lambda u: ([20251231, 20260130, 20261031, 20261130], [3.75, 3.75, 3.75, 4.0]))):
            p = mock.patch.object(yer, ad, yeni)
            p.start()
            self.addCleanup(p.stop)

    def test_vadeliyle(self):
        y = F.yol("USA")
        self.assertEqual((y["ana"]["k"], y["simdi"]["degisti"], y["simdi"]["ust"]), ("vadeli", 20261209, 4.25))
        self.assertEqual(F.ilk_cumle("USA", y), "Piyasa 27 Ocak toplantısında Fed'in faizi 0,25 puan artırmasına %86 ihtimal veriyor; bir ay önce bu ihtimal %63 idi.")          # o gün: Aralık'tan sonra (4,07×31 − 3,88×9) ÷ 22 = 4,148; Şubat 4,305
        self.assertEqual(F.ufuk_cumlesi(y), "On iki ay sonrası için beklenen faiz %4,71: bugünkünden 0,57 puan yüksek.")
        self.assertEqual(F.cumle("USA"), F.ilk_cumle("USA", y))
        self.assertAlmostEqual(y["egri"]["son"], y["ana"]["son"], delta=0.12)              # iki yol birbirini tutar

    def test_vadeli_yoksa(self):
        for eski in (False, True):                          # hiç yok; ya da kaynağı kapatılmış, elde iki haftalık fiyat kalmış
            if eski:
                self.v["ffson"] = {"d": 20261211, "v": {str(k): v for k, v in ORT.items()}}
            else:
                del self.v["ff"], self.v["ffson"]
            y = F.yol("USA")
            self.assertEqual((y["ana"], y["hafta"], y["ay"], F.uzak_yol(y)["k"]), (None, None, None, "egri"))
            self.assertEqual(F.cumle("USA"), "New York Fed'in 19 Ekim anketinde orta yanıt, faizin 27 Ocak toplantısında değişmeyeceği, 17 Mart toplantısında 0,25 puan artacağı yönünde.")
            self.assertRegex(F.ufuk_cumlesi(y), r"^Devlet tahvili eğrisi on iki ay sonrası için yaklaşık %4,[67]\d gösteriyor; bugünkünden 0,5\d puan yüksek\.$")

    def test_veri_yoksa_soz_yok(self):
        self.v.clear()
        self.seri.clear()
        self.ay.clear()
        with mock.patch.object(F.UL, "faiz_seri", lambda u: ([], [])):
            for u in F.BANKA:
                self.assertEqual(F.cumle(u), "", u)
                self.assertEqual(F.son_kararlar(u), [], u)
                self.assertIsNone(F.uzak_yol(F.yol(u)), u)
                r = fn.run("WIRP", {"u": u})
                self.assertEqual((r["error"]["kind"], r["error"]["msg"]), ("bos", "Faiz beklentisi henüz alınmadı"))

    def test_kararlar(self):
        xs = {x["d"]: x for x in F.son_kararlar("USA")}
        self.assertEqual([(d, x["b"], x["g"], F.tuttu("USA", x)) for d, x in xs.items() if d in (20260916, 20261028)], [(20260916, 3.625, 3.875, False), (20261028, 3.875, 3.875, True)])
        self.assertEqual((xs[20261209]["a"], round(xs[20261209]["b"], 2), xs[20261209]["g"]), (20261208, 4.14, 4.125))          # anketi daha yayımlanmadı: vadelinin bir gün önceki fiyatı
        self.assertEqual([(x["d"], x["o"], x["b"], x["g"]) for x in F.son_kararlar("TUR")], [(20260910, None, 37.0, 37.0)][1:] + [(20261022, 37.0, 36.0, 36.0), (20261210, 36.0, 36.0, 36.0)])          # Aralık seriye işlenmedi, gecelik faiz oynamadı
        self.seri["TLREF"] = (self.seri["TLREF"][0], [36.4 if d < 20261211 else 35.4 for d in self.seri["TLREF"][0]])
        self.assertEqual([x["d"] for x in F.son_kararlar("TUR")], [20261022])                 # gecelik faiz indi: kararı seri söyleyene kadar yazılmaz
        self.assertEqual(F.simdi("TUR")["bekleyen"], 20261210)

    def test_ingiltere_egrisi_geri_kurulur(self):
        """Bilinen bir yoldan (5 Kasım'da +0,25, sonra 4 Şubat'ta bir adım daha) kurulan ortalama eğrisi aynı yolu verir; gecelik faiz politika faizinin 3 bp altında."""
        def egri(d, adim):                                  # m ay = yılın m/12'si; yarım gün yarım sayılır
            g = [3.72 + (0.25 if F.ileri(d, n) > 20261105 else 0) + (adim if F.ileri(d, n) > 20270204 else 0) for n in range(1, 740)]
            return [(sum(g[:int(m * 365 / 12)]) + g[int(m * 365 / 12)] * (m * 365 / 12 % 1)) / (m * 365 / 12) for m in range(1, 25)]
        self.v["sterlin"] = [[20261218, egri(20261218, 0.25)]]
        self.v["sterlinarsiv"] = [[20260930, egri(20260930, 0.1)], [20261030, egri(20261030, 0.15)]]
        y = F.yol("GBR")
        a = y["ana"]
        self.assertEqual((a["k"], a["bas"], a["temiz"], round(a["fark"], 4)), ("takas", 4.0, 20261218, 0.03))
        self.assertEqual([x["d"] for x in a["adim"][:2]], [20270204, 20270318])
        self.assertAlmostEqual(a["adim"][0]["bp"], 25, delta=0.5)
        self.assertTrue(all(abs(x["bp"]) < 0.5 for x in a["adim"][1:]), [round(x["bp"], 2) for x in a["adim"]])
        self.assertEqual((y["ay"]["d"], y["ay"]["temiz"]), (20261030, 20260930))               # 30 Ekim'in önündeki ayda karar var: fark bir önceki ay sonundan
        self.assertEqual([round(x["bp"]) for x in y["ay"]["adim"][:3]], [25, 0, 15])
        self.v["sterlin"] = [[20261218, egri(20261218, 0.2)]]
        self.assertEqual(F.cumle("GBR"), "Piyasa 4 Şubat toplantısında İngiltere Merkez Bankası'nın faizi 0,25 puan artırmasına %80 ihtimal veriyor; 30 Ekim günü bu ihtimal %60 idi.")

    def test_ekran(self):
        """Dört ülke de hatasız açılır, ilk söz cevaptır, İngilizcesinde Türkçe kalmaz."""
        TR = re.compile(r"[ğışĞİŞ]|\b(ve|için|ile|değil|yok|göre|sonra|önce|puan|toplantı|faiz|beklenen)\b")
        self.v["sterlin"] = [[20261218, [4.0 + m / 100 for m in range(24)]]]
        for u in F.BANKA:
            r = fn.run("WIRP", {"u": u})
            self.assertIsNone(r.get("error"), (u, r.get("error")))
            self.assertEqual(r["blocks"][0]["t"], "note")
            self.assertTrue(r["blocks"][0]["text"].startswith(F.cumle(u)))
            kalan = []

            def gez(x, y=""):
                if isinstance(x, dict):
                    for a, b in x.items():
                        if a not in dil.ATLA and a not in ("cmd", "warn", "ref"):
                            gez(b, y + "." + a)
                elif isinstance(x, (list, tuple)):
                    for b in x:
                        gez(b, y)
                elif isinstance(x, str) and TR.search(x.replace("İstanbul", "").replace("Türkiye", "")):
                    kalan.append((y, x[:140]))
            gez(json.loads(json.dumps(dil.out(r, "en"), ensure_ascii=False)))
            self.assertEqual(kalan[:6], [], u)


if __name__ == "__main__":
    unittest.main()

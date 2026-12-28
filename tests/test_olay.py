"""Grafiğin olay işaretleri ve fiyat grafiğinin ölçmeye verdiği bilgi: sert günün tanımı, bilançoyu fiyatlayan seans, ABD'de SEC bildirimi, kapatılan türler."""
import math
import unittest
from unittest import mock

from bt import fn
from bt.core import errors, settings
from bt.core.db import mdb
from bt.fn import _olay, _ortak
from bt.model import bars, edgar, inst, kiyas
from tests.sahte import Dunya, an, gunler, hisse, kot

fn.load_all()
G = gunler(20261224, 90)


def yaz(sym, c, src="cnbc", d=G):
    bars.put(sym, [(a, b, b, b, b, None, None) for a, b in zip(d, c)], src)
    bars._mark(sym)


def dalga(n, son=(), p=100.0, r=0.01):
    """n günlük kapanış: her gün sırayla +%1, −%1; sona istenen günlük getiriler"""
    out = [p]
    for i in range(1, n - len(son)):
        out.append(out[-1] * (1 + (r if i % 2 else -r)))
    for x in son:
        out.append(out[-1] * (1 + x))
    return out


class Sert(unittest.TestCase):
    def test_tanim(self):
        """Önceki 60 getirinin sapması ölçülür; günün kendi hareketi paydaya girmez, yoksa her sıçrama kendini küçültürdü."""
        c = dalga(80, (-0.0735,))
        (d, r, k), = _olay.sert(G[:80], c)
        m = [0.01 if i % 2 else -0.01 for i in range(19, 79)]
        sd = math.sqrt(sum((x - sum(m) / 60) ** 2 for x in m) / 59)
        self.assertEqual(d, G[79])
        self.assertAlmostEqual(r, -7.35)
        self.assertAlmostEqual(k, -0.0735 / sd)

    def test_siniri_gecmeyen_ve_kisa_gecmis(self):
        self.assertEqual(_olay.sert(G[:80], dalga(80, (0.04,))), [])                         # dört katın altında
        self.assertEqual(_olay.sert(G[:20], dalga(20, (0.30,))), [])                         # 18 gözlem: olağan hareket bilinmiyor
        self.assertEqual(len(_olay.sert(G[:23], dalga(23, (0.30,)))), 1)

    def test_uzun_aradan_sonra(self):
        """Aylarca işlem görmeyen hissenin ilk günü bir günlük hareket değildir."""
        c = dalga(81, (0.30,))
        self.assertEqual(_olay.sert(gunler(20260701, 80) + [20261224], c), [])


class Gunluk(unittest.TestCase):
    def test_haftaliktan_sonraki_ilk_gun(self):
        w = [20260904, 20260911, 20260918, 20260925, 20260928, 20260929]
        self.assertEqual(_ortak.gunluk(w), 20260925)

    def test_tek_uzun_aralik_bayramdir(self):
        self.assertEqual(_ortak.gunluk([20260501, 20260504, 20260515, 20260518]), 20260501)
        self.assertEqual(_ortak.gunluk([]), 0)


class Bist(Dunya):
    def setUp(self):
        super().setUp()
        self.bosalt()
        self.addCleanup(self.bosalt)
        inst.upsert([{"kind": "EQ", "code": "DNM", "name": "Deneme Sanayi", "ccy": "TRY", "grp": "Z", "sector": "Sanayi", "first_d": G[0], "last_d": G[-1], "active": 1, "meta": {}}, {"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        self.r = inst.need("EQ:DNM")
        c = dalga(90)
        i = G.index(20261211)                                            # cuma akşamı açıklanan bilanço pazartesi fiyatlanır
        c = c[:i + 1] + [c[i] * 1.09] + [c[i] * 1.09 * (x / c[i + 1]) for x in c[i + 2:]]
        yaz("EQ:DNM", c, "thb")
        yaz("IDX:XU100", dalga(90, p=10000.0), "bistidx")
        mdb.ex("INSERT INTO kap(idx,ts,d,subject,cls,year,period,late) VALUES(1,'2026-12-11 18:30',20261211,'Finansal Rapor','FR',2026,'3',0)")
        mdb.ex("INSERT INTO kap(idx,ts,d,subject,cls,summary) VALUES(2,'2026-12-01 17:00',20261201,'BIST Pay Endeksleri','DG','2027/1. çeyrek'),(3,'2026-12-02 17:00',20261202,'Endeks Şirketlerinde Değişiklik','DG','BIST Geri Alım Endeksi')")
        mdb.many("INSERT INTO kap_sym(code,idx) VALUES(?,?)", [("DNM", 1), ("DNM", 2), ("DNM", 3)])
        mdb.ex("INSERT INTO ca(code,d,typ,cash) VALUES('DNM',20261216,'TEMETTU',1.25)")
        mdb.ex("INSERT INTO ca(code,d,typ,bonus,factor) VALUES('DNM',20261118,'BEDELSIZ',1.0,1.0)")
        mdb.many("INSERT INTO members(idx,code,d0,d1) VALUES(?,?,?,?)", [("XU030", "ESK", 20261001, None), ("XU030", "DNM", 20261220, None), ("XU100", "DNM", 20261001, None)])

    @staticmethod
    def bosalt():
        for t in ("kap", "kap_sym", "ca", "members"):
            mdb.ex(f"DELETE FROM {t}")

    def test_liste(self):
        v = _olay.hep(self.r, G[0], G[-1])
        self.assertEqual([(e["d"], e["k"]) for e in v], [(20261118, "S"), (20261201, "E"), (20261211, "B"), (20261214, "X"), (20261216, "T"), (20261220, "E")])
        b, x = v[2], v[3]
        self.assertEqual(b["t"], "2026/09 sonuçları açıklandı, saat 18:30; ilk seans +%9,00")
        self.assertEqual((x["y"], x["t"].split(",")[0] + "," + x["t"].split(",")[1]), (1, "+%9,00"))
        self.assertEqual([e.get("cmd") for e in v if e["k"] != "X"], ["EQ:DNM DVD", "KAP 2", "EQ:DNM ERN", "EQ:DNM DVD", "XU030 DES"])          # XU100'de ilk kayıttan beri var: giriş sayılmaz

    def test_araligin_disi(self):
        self.assertEqual([e["k"] for e in _olay.hep(self.r, 20261212, 20261215)], ["X"])

    def test_kapali_tur_saklanir(self):
        self.assertEqual(fn.ACTIONS["olaytur"]({"kapali": ["T", "E", "T"]}), {"ok": True})
        self.addCleanup(settings.put, "gr.olay", [])
        self.assertEqual(_olay.blok(self.r, G[0], G[-1])["kapali"], ["E", "T"])
        for kotu in ("T", ["Q"], None):
            with self.assertRaises(errors.UserError):
                fn.ACTIONS["olaytur"]({"kapali": kotu})

    def test_grafik_blogu(self):
        """Başlıktaki ve ölçüdeki kıyas getiri tablosunun serisidir; seans sayısı seyreltilmemiş günlerden sayılır."""
        b = _ortak.price_chart("EQ:DNM")
        self.assertEqual((b["tam"], b["kiyas"]["n"], b["kaynak"], b["birim"]), (G[0], kiyas.short(kiyas.XU), "Borsa İstanbul", "TL"))
        self.assertEqual(b["kiyas"]["d"][0], G[0])
        self.assertEqual(len(b["olay"]["v"]), 6)


class Abd(Dunya):
    def setUp(self):
        super().setUp()
        self.r = hisse("US", "DNMU")
        c = dalga(90)
        i = G.index(20261210)
        yaz("US:DNMU", c[:i + 1] + [c[i] * 0.93] + [c[i] * 0.93 * (x / c[i + 1]) for x in c[i + 2:]])
        kot(self.r, None)

    def bildirim(self, ts, madde="2.02,9.01", tur="8-K"):
        return edgar.Bildirim("1", tur, 20261210, 0, int(an(ts)), madde, "", "", False, 0)

    def liste(self, *b):
        with mock.patch.object(edgar, "cik", return_value=1), mock.patch.object(edgar, "sirket", return_value=mock.Mock(hepsi=list(b))):
            return [e for e in _olay.hep(self.r, G[0], G[-1]) if e["k"] == "B"]

    def test_kapanistan_sonra_aciklanan(self):
        """New York'ta 16.05 (UTC 21.05): tepki ertesi seansın"""
        e, = self.liste(self.bildirim("2026-12-10 21:05"), self.bildirim("2026-11-19 21:05", "5.02"), self.bildirim("2026-11-19 21:05", "", "10-Q"))
        self.assertEqual((e["d"], e["t"], e["cmd"]), (20261210, "Sonuçlarını açıkladı, kapanıştan sonra; ilk seans −%7,00", "US:DNMU ERN"))

    def test_acilistan_once(self):
        e, = self.liste(self.bildirim("2026-12-11 11:30"))                   # New York 06.30
        self.assertEqual((e["d"], e["t"]), (20261211, "Sonuçlarını açıkladı, açılıştan önce; ilk seans −%7,00"))

    def test_sec_gecikirse_grafik_beklemez(self):
        with mock.patch.object(edgar, "cik", return_value=1), mock.patch.object(edgar, "sirket", side_effect=errors.Slow("SEC")) as s:
            v = _olay.hep(self.r, G[0], G[-1])
        self.assertEqual([e["k"] for e in v], ["X"])
        self.assertLess(s.call_args.kwargs["wait"], 1)


if __name__ == "__main__":
    unittest.main()

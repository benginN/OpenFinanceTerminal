"""Yabancı hissenin kendi sayfası: açılınca gelen kotasyon (quotes.fetch_world, fetch_yahoo) ve on yıllık geçmiş (bars). Ağa çıkılmaz.

Kotasyon, borsanın toplu turuyla (yurtdisi.refresh, volumes) aynı satıra yazılır; biri ötekinin bildiğini silmemelidir.
"""
from __future__ import annotations

import unittest

from bt.core import errors, req
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import bars, borsa, quotes, yurtdisi as Y
from tests.sahte import Dunya, an, hisse, kot, oku


class Canli(Dunya):
    def satir(self, m, kod):
        Y.touch(m)
        return Y.snap(m)[1][kod]

    def test_tek_hisse_toplu_turla_ayni(self):
        """Kaynağın yanıtı aynıyken hissenin sayfası açılınca borsa listesindeki hiçbir alanı değişmez: işlem tutarı silinirse hisse “en çok işlem görenler”den düşer."""
        for m, kod, cs, ccy in (("US", "AAPL", "AAPL", "USD"), ("DE", "AAA.DE", "AAA-DE", "EUR"), ("GB", "BP.L", "BP.-GB", "GBP"), ("CH", "LOGN.SW", "LOGN.S", "CHF")):
            r = hisse(m, kod, sz=5)
            self.cn.koy(cs, 101.0, 100.0, ccy=ccy, o=99.0, h=103.0, l=98.0, vol=12.0, mcap=5e11, avg_vol=8.0, pe=30.0, dy=1.5, y_high=120.0, y_low=80.0, ev=6e11, rev=1e11)
            Y.refresh(m)
            x = self.satir(m, kod)
            self.assertEqual(quotes.fetch_world([r]), 1, kod)
            y = self.satir(m, kod)
            self.assertEqual(x, y, kod)
            self.assertEqual((y["val"], y["rvol"], y["val20"], y["mcap"]), (1212, 1.5, 808, 5e11), kod)

    def test_kaynagin_saati(self):
        """Kaynağın saat dilimi bazen kayıyor: gelecekten gelen işlem anı şimdi sayılır, ötekilere dokunulmaz; saatsiz yanıtta alınma anı yazılır."""
        r = hisse("DE", "AAA.DE")
        for ts, bekle in ((self.saat.t + 7200, self.saat.t), (self.saat.t + 60, self.saat.t + 60), (self.saat.t - 7200, self.saat.t - 7200), (None, self.saat.t)):
            self.cn.koy("AAA-DE", 10.0, 9.0, ts=ts)
            quotes.fetch_world([r])
            self.assertEqual(oku(r)["ts"], bekle)

    def kore(self, n):
        """Yalnız Yahoo'nun bildiği n Kore hissesi, kapanış turundan ve hacimleri yazıldıktan sonra"""
        rs = [hisse("KR", f"{n}{i:05d}.KS") for i in range(n)]
        for r in rs:
            self.yh.koy(r["code"], {20261222: 90.0, 20261223: 95.0, 20261224: 100.0}, saat="00:00")
            self.yh.g[r["code"]] = self.yh.mum({20261222: 90.0, 20261223: (91.0, 96.0, 90.0, 95.0, 5.0), 20261224: (96.0, 101.0, 94.0, 100.0, 7.0)}, off=32400, saat="00:00", ccy="KRW", ts="2026-12-24 06:30")
        Y.refresh("KR")
        self.assertEqual(Y.volumes("KR"), n)
        return rs

    def test_yahoo_hacmi_silinmez(self):
        """Kapanıştan sonra yazılan hacim ve aralık, portföy dört Kore hissesini birden yenileyince de durur; kaynağın toplu yanıtında hacim yoktur."""
        for n in (1, 3, 4):
            rs = self.kore(n)
            x = [self.satir("KR", r["code"]) for r in rs]
            self.assertEqual([(a["val"], a["rvol"]) for a in x], [(700, 7 / 6)] * n)
            self.saat.t += 300
            self.assertEqual(quotes.fetch_world(rs), n)
            self.assertEqual([self.satir("KR", r["code"]) for r in rs], x, n)
            self.assertEqual([[oku(r)[k] for k in ("o", "h", "l", "vol", "fetched")] for r in rs], [[96, 101, 94, 7, self.saat.t]] * n)

    def test_yeni_seansta_dunku_hacim_kalmaz(self):
        """Ertesi seans fiyat değişti: dünün hacmi bugününmüş gibi durmaz, bilinmiyordur."""
        rs = self.kore(4)
        self.saat.kur("2026-12-28 02:00")
        for r in rs:
            self.yh.koy(r["code"], {20261223: 95.0, 20261224: 100.0, 20261228: 104.0}, saat="00:00")
        self.assertEqual(quotes.fetch_world(rs), 4)
        q = oku(rs[0])
        self.assertEqual([q[k] for k in ("px", "prev", "o", "h", "l", "vol", "val")] + [q["extra"]["ld"]], [104, 100, None, None, None, None, None, 20261228])
        for r in rs:                                                                   # fiyat dünküyle aynı kalsa da gün başkadır
            self.yh.koy(r["code"], {20261224: 104.0, 20261228: 104.0, 20261229: 104.0}, saat="00:00")
            mdb.ex("UPDATE quotes SET vol=9,val=936 WHERE sym=?", r["sym"])
        quotes.fetch_world(rs)
        self.assertEqual([oku(rs[0])[k] for k in ("px", "vol", "val")], [104, None, None])

    def test_baska_kagidin_yaniti_yazilmaz(self):
        """CNBC'de aynı kod başka borsadaki başka kâğıdın olabilir; parası ele verir. Sıfır fiyat da fiyat değildir. İkisinde de Yahoo'ya geçilir."""
        r = hisse("DE", "AAA.DE")
        self.yh.g["AAA.DE"] = self.yh.mum({20261222: 9.0, 20261223: 10.0}, ts="2026-12-23 16:35")
        for kw in (dict(px=55.0, ccy="USD"), dict(px=0.0, ccy="EUR"), dict(px=55.0, ccy="EUR", ld=None, ts=an("2026-12-23 16:30"))):
            mdb.ex("DELETE FROM quotes WHERE sym=?", r["sym"])
            self.cn.q.clear()
            self.cn.koy("AAA-DE", kw.pop("px"), 54.0, ld=20261223, **{k: v for k, v in kw.items() if k != "ld"})
            self.cn.q["AAA-DE"].update({k: v for k, v in kw.items() if k == "ld"})
            self.assertEqual(quotes.fetch_world([r]), 1, kw)
            q = oku(r)
            self.assertEqual((q["px"], q["prev"], q["src"], q["extra"]["ld"]), (10, 9, "Yahoo", 20261223), kw)
        c = hisse("GB", "CPG.L", ccy="USD")                                                                      # Londra'da dolarla yazılan hissenin yanıtı dolardır
        self.cn.koy("CPG-GB", 30.0, 29.0, ccy="USD")
        quotes.fetch_world([c])
        self.assertEqual(oku(c)["px"], 30)

    def test_tek_hisse_yahoodan(self):
        """Önceki kapanış son işlem gününden önceki mumdur; tek günlük geçmişte kaynağın “dünkü kapanış”ı ayrıca sorulur. Fiyatsız yanıt eldekini silmez."""
        r = hisse("KR", "005930.KS")
        v = {20261222: 90.0, 20261223: 95.0, 20261224: (96.0, 101.0, 94.0, 100.0, 7.0)}
        self.yh.g["005930.KS"] = self.yh.mum(v, off=32400, saat="00:00", ccy="KRW", ts="2026-12-24 06:30", y_high=120.0, y_low=60.0)
        self.assertEqual(quotes.fetch_world([r]), 1)
        q = oku(r)
        self.assertEqual([q[k] for k in ("px", "prev", "o", "h", "l", "vol", "val", "src")] + [q["extra"][k] for k in ("ld", "y_high", "y_low")], [100, 95, 96, 101, 94, 7, 700, "Yahoo", 20261224, 120, 60])
        self.yh.g["005930.KS"] = self.yh.mum(dict(list(v.items())[:2]), off=32400, saat="00:00", ccy="KRW", px=100.5, ts="2026-12-24 06:30", vol=9.0)          # günün mumu daha yok
        quotes.fetch_world([r])
        q = oku(r)
        self.assertEqual([q[k] for k in ("px", "prev", "o", "vol", "val")], [100.5, 95, None, 9, 904.5])
        self.yh.g["005930.KS"] = self.yh.mum(v, ccy="KRW")
        self.yh.g["005930.KS"]["meta"]["px"] = None
        self.assertEqual(quotes.fetch_world([r]), 0)
        self.assertEqual(oku(r)["px"], 100.5)
        n = hisse("KR", "000001.KS")
        self.yh.g["000001.KS", "5d"] = self.yh.mum({20261224: 50.0}, ccy="KRW", prev=0.0)
        self.yh.g["000001.KS", "1d"] = self.yh.mum({20261224: 50.0}, ccy="KRW", prev=48.0)
        quotes.fetch_world([n])
        self.assertEqual((oku(n)["px"], oku(n)["prev"]), (50, 48))

    def test_toplu_yahoo(self):
        """Peni sterline çevrilir; sterlinle yazılan kâğıt bilinen fiyatından tanınır. Tek günlük geçmişte dünkü kapanış ayrıca sorulur. Bulunmayan kod ötekileri bozmaz."""
        rs = [hisse("GB", k + ".L") for k in ("AAA", "BBB", "CCC", "DDD")]
        for r in rs:
            mdb.ex("INSERT INTO wser(inst,m,cn,yh) VALUES(?,?,0,1)", r["id"], "GB")
        kot(rs[1], 12.4, 12.3, ld=20261223)
        self.yh.koy("AAA.L", {20261223: 1240.0, 20261224: 1250.0})
        self.yh.koy("BBB.L", {20261223: 12.4, 20261224: 12.5})
        self.yh.koy("CCC.L", {20261224: 345.67001}, prev=300.0)
        self.assertEqual(quotes.fetch_world(rs), 3)
        self.assertEqual([(oku(r) or {}).get(k) for r in rs for k in ("px", "prev")], [12.5, 12.4, 12.5, 12.4, 3.4567, 3, None, None])
        self.assertEqual(self.yh.aralik, ["5d", "1d"])

    def test_taninmayan_kod_otekileri_durdurmaz(self):
        """Portföyde borsadan çıkmış bir hisse var: ondan sonrakilerin fiyatı yine gelir. Kaynak dinleniyorsa hepsi durur."""
        for n in (2, 22):                                                                                         # tek tek ve yirmilik partilerle; ilk parti bütünüyle tanınmıyor
            rs = [hisse("KR", f"{n}{i:04d}.KS") for i in range(n)]
            self.yh.g[rs[-1]["code"]] = self.yh.mum({20261223: 9.0, 20261224: 10.0}, ccy="KRW")
            self.yh.koy(rs[-1]["code"], {20261223: 9.0, 20261224: 10.0}, saat="06:00")
            self.assertEqual(quotes.fetch_world(rs), 1, n)
            self.assertEqual((oku(rs[-1])["px"], oku(rs[0])), (10, None))
            self.yh.hata[rs[0]["code"]] = FetchError(errors.RATE)
            with self.assertRaises(FetchError):
                quotes.fetch_world(rs)

    def test_ikisi_de_tanimiyor(self):
        r = hisse("DE", "AAA.DE")
        with self.assertRaises(FetchError):
            quotes.fetch_world([r])
        self.assertIsNone(oku(r))
        k = hisse("EG", "COMI.CA")                                                                                # Kahire'yi Yahoo'dan almıyoruz
        self.assertEqual((quotes.fetch_world([k]), len(self.yh.soru)), (0, 1))

    def test_istek_uzerine(self):
        """Bir dakikadan taze fiyat yeniden sorulmaz; kaynak hata verirse ekran eldekiyle açılır."""
        r = hisse("DE", "AAA.DE")
        self.cn.koy("AAA-DE", 10.0, 9.0)
        for sure, px, hata, bekle in ((0, 10.0, None, 10), (30, 11.0, None, 10), (40, 11.0, None, 11), (100, 12.0, FetchError(errors.RATE), 11), (100, 12.0, None, 12)):
            self.saat.t += sure
            self.cn.koy("AAA-DE", px, 9.0)
            self.cn.hata = {"AAA-DE": hata} if hata else {}
            req.forget()
            quotes.on_demand(r["sym"])
            self.assertEqual(oku(r)["px"], bekle, sure)
        quotes.on_demand("INT:YOK.DE")

    def test_kapanis_gecmise_eklenir(self):
        """Seans biteli üç saati geçtiyse günün kapanışı hissenin inmiş geçmişine eklenir; geçmişi inmemiş hisseye tek mum yazılmaz."""
        a, b = hisse("DE", "AAA.DE"), hisse("DE", "BBB.DE")
        bars.put(a["sym"], [(20261222, None, None, None, 9.0, None, None), (20261223, None, None, None, 9.5, None, None)], "yahoo")
        for x in ("AAA-DE", "BBB-DE"):
            self.cn.koy(x, 10.0, 9.5, vol=3.0, ts=an("2026-12-24 16:30"))
        self.saat.kur("2026-12-24 17:00")
        quotes.fetch_world([a, b])
        self.assertEqual(bars.raw(a["sym"])["d"], [20261222, 20261223])
        self.saat.kur("2026-12-24 20:00")
        quotes.fetch_world([a, b])
        self.assertEqual(([(d, c) for d, c in zip(*[bars.raw(a["sym"])[k] for k in "dc"])][-1], bars.raw(b["sym"])["d"]), ((20261224, 10), []))


class Gecmis(Dunya):
    """bars.ensure: on yıllık günlük, bütün haftalık, temettü ve bölünme"""

    def setUp(self):
        super().setUp()
        self.r = hisse("DE", "AAA.DE")

    def gun(self, by, rng=None, **kw):
        self.yh.g["AAA.DE", rng] = self.yh.mum(by, saat="08:00", **kw)

    def ilk(self):
        """İlk iniş: üç günlük, iki haftalık mum. Haftalık mum yerel pazartesi gece yarısıyla (pazar 23.00 UTC) gelir."""
        self.gun({20261221: 100.0, 20261222: 102.0, 20261223: 104.0}, "10y", div=[(20261222, 2.0)])
        self.yh.g["AAA.DE", "max"] = self.yh.mum({20100103: 40.0, 20161218: 50.0}, saat="23:00", div=[(20100105, 1.0), (20261222, 2.0)])
        bars.ensure(self.r["sym"])

    def seri(self, **kw):
        h = bars.hist(self.r["sym"], fresh=False, **kw)
        return dict(zip(h["d"], h["c"]))

    def test_ilk_inis(self):
        self.ilk()
        self.assertEqual(self.seri(), {20261221: 100, 20261222: 102, 20261223: 104})
        self.assertEqual(mdb.tuples("SELECT d,c FROM wbars WHERE inst=? ORDER BY d", self.r["id"]), [(20100108, 40), (20161223, 50)])                   # haftanın son işlem günü
        self.assertEqual(mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=? ORDER BY d", self.r["id"]), [(20100105, "T", 1), (20261222, "T", 2)])
        self.assertEqual(self.yh.aralik, ["10y", "max"])
        self.saat.t += 5 * 3600
        bars.ensure(self.r["sym"])
        self.assertEqual(self.yh.aralik, ["10y", "max"])                                              # altı saat dolmadan yeniden sorulmaz

    def test_yenileme(self):
        """Yenilemede yalnız son üç ay iner, eskiler durur; seksen günü geçmiş geçmiş baştan iner."""
        self.ilk()
        self.saat.t += 4 * 86400
        self.gun({20261222: 102.0, 20261223: 104.0, 20261228: 103.0}, "3mo")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri(), {20261221: 100, 20261222: 102, 20261223: 104, 20261228: 103})
        self.assertEqual(self.yh.aralik[2:], ["3mo"])
        self.saat.t += 81 * 86400
        bars.put(self.r["sym"], [(20261229, None, None, None, 105.0, None, None)], "kot")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.yh.aralik[3:], ["10y", "max"])
        self.assertEqual(self.seri(), {20261221: 100, 20261222: 102, 20261223: 104, 20261228: 103, 20261229: 105})          # inen geçmişten sonraki günler durur

    def test_bolunme(self):
        """Kaynak bölünmeden sonra bütün geçmişi düzeltir: ortak günler tutmuyorsa hepsi yeniden iner, eski fiyatla yenisi yan yana kalmaz. Ham fiyat ve ham temettü geri hesaplanır."""
        self.ilk()
        self.saat.t += 5 * 86400
        self.gun({20261222: 25.5, 20261223: 26.0, 20261228: 27.0}, "3mo", split=[(20261228, 4.0)])
        self.gun({20261221: 25.0, 20261222: 25.5, 20261223: 26.0, 20261228: 27.0}, "10y", div=[(20261222, 0.5)], split=[(20261228, 4.0)])
        self.yh.g["AAA.DE", "max"] = self.yh.mum({20100103: 10.0}, saat="23:00", div=[(20100105, 0.25), (20261222, 0.5)], split=[(20261228, 4.0)])
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri(), {20261221: 25, 20261222: 25.5, 20261223: 26, 20261228: 27})
        self.assertEqual(self.seri(adj="none"), {20261221: 100, 20261222: 102, 20261223: 104, 20261228: 27})
        self.assertEqual(self.yh.aralik[2:], ["3mo", "10y", "max"])
        self.assertEqual(mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=? ORDER BY d", self.r["id"]), [(20100105, "T", 0.25), (20261222, "T", 0.5), (20261228, "B", 4)])
        self.assertAlmostEqual(self.seri(adj="all")[20261221], 25 * (1 - 0.5 / 25))
        h, note = bars.long_hist(self.r["sym"])
        self.assertEqual((h["d"][:2], h["c"][:2], note), ([20100108, 20261221], [10, 25], "21 Ara 2026 öncesi haftalık."))
        self.assertEqual(bars.long_hist(self.r["sym"], adj="none")[0]["c"][:2], [40, 100])
        self.assertEqual(bars.long_hist(self.r["sym"], start=20200101)[1], "")

    def test_mumun_gunu(self):
        """Mumun günü borsanın yerel günüdür: Sidney'de seans bir önceki gün 23.00'te (UTC) açılır, New York'ta 14.30'da."""
        for off, saat, gun in ((11 * 3600, "2026-12-22 23:00", 20261223), (-5 * 3600, "2026-12-23 14:30", 20261223), (9 * 3600, "2026-12-23 00:00", 20261223), (3 * 3600, "2026-12-23 07:00", 20261223)):
            v = {"bars": [dict(t=an(saat), o=1.0, h=2.0, l=0.5, c=1.5, v=9.0)]}
            self.assertEqual(bars._candles(v, off), [(gun, 1, 2, 0.5, 1.5, 9, None)], saat)

    def test_haftalik_mumun_gunu(self):
        """Haftalık mum pazartesi gece yarısıyla gelir, haftanın son işlem gününe yazılır. Yazın gece yarısı kışın saat farkıyla bir önceki gün 23.00 görünür; yine o haftadır.
        Kaynak süren haftayı bir de bugünün mumu diye ekler, o alınmaz."""
        v = lambda *ts: {"bars": [dict(t=an(t), o=c, h=c, l=c, c=float(c), v=None) for c, t in enumerate(ts, 1)]}
        gun = lambda off, week, *ts: [(x[0], x[4]) for x in bars._candles(v(*ts), off, week)]
        self.assertEqual(gun(3600, (0, 1, 2, 3, 4), "2026-07-12 22:00", "2026-12-13 23:00", "2026-12-20 23:00", "2026-12-23 08:00"), [(20260717, 1), (20261218, 2), (20261225, 3)])
        self.assertEqual(gun(3 * 3600, (6, 0, 1, 2, 3), "2026-12-13 21:00", "2026-12-20 21:00"), [(20261220, 1), (20261227, 2)])                   # Riyad pazar da açık: mumun pazarı ertesi haftanınkidir

    def test_ham_hacim(self):
        """Bölünmeden önceki ham hacim o günkü pay sayısıyladır; temettü düzeltmesi hacme dokunmaz."""
        self.saat.t += 4 * 86400
        self.gun({20261222: (25.0, 26.0, 24.0, 25.5, 400.0), 20261228: (27.0, 28.0, 26.0, 27.0, 90.0)}, "10y", split=[(20261228, 4.0)], div=[(20261228, 2.55)])
        self.yh.g["AAA.DE", "max"] = self.yh.mum({20100103: 10.0}, saat="23:00")
        bars.ensure(self.r["sym"])
        for adj, m, v in (("none", [100, 104, 96, 102], 100), ("all", [22.5, 23.4, 21.6, 22.95], 400), ("split", [25, 26, 24, 25.5], 400)):
            h = bars.hist(self.r["sym"], fresh=False, adj=adj)
            self.assertEqual(([round(h[k][0], 6) for k in "ohlc"], h["v"]), (m, [v, 90]), adj)

    def test_kucuk_duzeltme_bolunme_degil(self):
        """Kaynağın birkaç kuruşluk düzeltmesi on yılı yeniden indirtmez; süren günün mumu hiç karşılaştırılmaz."""
        self.ilk()
        self.gun({20261222: 103.0, 20261223: 120.0}, "3mo")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual((self.yh.aralik[2:], self.seri()), (["3mo"], {20261221: 100, 20261222: 103, 20261223: 120}))
        self.gun({20261221: 100 / 1.05, 20261222: 103 / 1.05, 20261223: 120.0}, "3mo")               # yirmide bir bedelsiz: küçük ama bütün geçmişi değiştirir
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.yh.aralik[3:], ["3mo", "10y", "max"])

    def test_suren_seansin_mumu_saklanmaz(self):
        """Seans sürerken kaynak o günün mumunu son fiyatla verir; kapanış diye saklanırsa akşama kadar getiriler ve RSI yanlış günden sayılır. Kapanıştan sonra saklanır."""
        self.ilk()
        self.saat.kur("2026-12-28 15:00")
        self.gun({20261222: 102.0, 20261223: 104.0, 20261228: 103.0}, "3mo")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(max(self.seri()), 20261223)
        self.saat.kur("2026-12-28 20:00")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri()[20261228], 103)

    def cnbc(self, by):
        self.cn.mum[Y.symbols(borsa.of(self.r), self.r["code"])[0]] = sorted(by.items())

    def test_yahoo_tanimiyorsa_cnbc(self):
        """Yahoo'nun hiç tanımadığı hissede geçmiş CNBC'den gelir ve sonraki yenilemelerde de oradan uzar."""
        self.cnbc({20261222: 9.0, 20261223: 10.0})
        bars.ensure(self.r["sym"])
        self.assertEqual(self.seri(), {20261222: 9, 20261223: 10})
        self.saat.t += 20 * 86400
        self.cnbc({20261223: 10.0, 20270111: 12.0, 20270112: 13.0})
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri(), {20261222: 9, 20261223: 10, 20270111: 12, 20270112: 13})
        self.saat.t += 601 * 86400
        bars.ensure(self.r["sym"], 0)
        self.assertEqual([x[1] for x in self.cn.soru], ["6M", "3M", "6M"])                              # 6M üç yılın, 3M iki yılın günlüğünü verir

    def test_gecici_ariza(self):
        """Yahoo bir an yanıt vermiyorsa eldeki uzun geçmişe başka kaynak karışmaz ve geçmiş yenilenmiş sayılmaz: beş dakika sonra yeniden denenir."""
        self.ilk()
        at = bars._state(self.r["sym"])
        self.saat.t += 7 * 3600
        self.cnbc({20261222: 9.0, 20261224: 10.0})
        self.yh.hata["AAA.DE"] = FetchError(errors.TRANSIENT)
        bars.ensure(self.r["sym"], 0)
        self.assertEqual((self.seri(), bars._state(self.r["sym"]), self.cn.soru), ({20261221: 100, 20261222: 102, 20261223: 104}, at, []))

    def test_kapatilan_yahoo(self):
        """Kullanıcı Yahoo'yu ayarlardan kapattıysa geçmiş olduğu yerde kalmaz, CNBC'den uzar."""
        self.ilk()
        self.saat.t += 5 * 86400
        self.cnbc({20261223: 104.0, 20261228: 105.0})
        self.yh.hata["AAA.DE"] = errors.Off("Yahoo Finance")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri(), {20261221: 100, 20261222: 102, 20261223: 104, 20261228: 105})

    def test_ilk_iniste_ariza(self):
        """Geçmişi hiç olmayan hissede Yahoo'nun arızası beklenmez, CNBC'nin üç yılı yazılır; Londra'da peni sterline çevrilir. Hiçbiri yoksa hata söylenir."""
        self.r = hisse("GB", "BP.L")
        self.yh.hata["BP.L"] = FetchError(errors.TRANSIENT)
        with self.assertRaises(FetchError):
            bars.ensure(self.r["sym"], 0)
        self.cnbc({20261223: 450.0, 20261224: 455.0})
        bars.ensure(self.r["sym"], 0)
        self.assertEqual(self.seri(), {20261223: 4.5, 20261224: 4.55})

    def test_aylik_gelmis_eski_gecmis(self):
        """Eskiden “bütün geçmiş” sorusuna ay ya da çeyrek adımlı yanıt yazılmıştı: öyle duran geçmiş haftalığıyla değiştirilir."""
        self.ilk()
        mdb.ex("DELETE FROM wbars WHERE inst=?", self.r["id"])
        bars.put(self.r["sym"], [(d, None, None, None, 5.0, None, None) for d in (20100131, 20100228, 20100331, 20100430, 20100531)], "yahoo", weekly=True)
        self.gun({20261222: 102.0, 20261223: 104.0}, "3mo")
        bars.ensure(self.r["sym"], 0)
        self.assertEqual((self.yh.aralik[2:], mdb.col("SELECT d FROM wbars WHERE inst=? ORDER BY d", self.r["id"])), (["10y", "max"], [20100108, 20161223]))

    def test_baska_parayla(self):
        """Avro hissenin dolar grafiği her günün kendi kuruyla; o günden önceki kur bilinmiyorsa değer boş kalır, bugünkü kurla uydurulmaz."""
        self.ilk()
        bars.put("FX:EURUSD", [(20261221, None, None, None, 1.1, None, None), (20261222, None, None, None, 1.2, None, None)], "cnbc")
        h = bars.long_hist(self.r["sym"], ccy="USD")[0]
        self.assertEqual([(d, None if c is None else round(c, 6)) for d, c in zip(h["d"], h["c"])][-3:], [(20261221, 110), (20261222, 122.4), (20261223, 124.8)])
        self.assertTrue(all(c is None for d, c in zip(h["d"], h["c"]) if d < 20261221))


if __name__ == "__main__":
    unittest.main()

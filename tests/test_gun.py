"""Gün özeti, elle kurulmuş küçük bir piyasayla."""
import datetime as dt
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from bt import fn
from bt.core import db, tr
from bt.core.db import mdb
from bt.model import ca, gun, inst, market

db.init()
fn.load_all()


def gunler(n, son):
    out, d = [], son
    while len(out) < n:
        if d.weekday() < 5:
            out.append(tr.ymd(d))
        d -= dt.timedelta(days=1)
    return out[::-1]


class Gun(unittest.TestCase):
    """Dört hisse, 300 gün. Son gün: AAA %8 artar (haberi var), BBB %5 düşer (haberi iki gün önce), CCC ve DDD yerinde sayar."""

    @classmethod
    def setUpClass(cls):
        for t in ("inst", "bars", "bist", "ca", "files", "kap", "kap_sym", "kap_days", "members", "snap", "quotes", "yab"):
            mdb.ex(f"DELETE FROM {t}")
        G = cls.G = gunler(300, dt.date(2026, 12, 18))
        inst.upsert([{"kind": "EQ", "code": c, "name": c + " A.Ş.", "ccy": "TRY", "sector": s, "meta": {}} for c, s in (("AAA", "Bir"), ("BBB", "Bir"), ("CCC", "İki"), ("DDD", "İki"))]
                    + [{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}])
        mdb.many("INSERT INTO files(src,d,status,rows) VALUES('thb',?,'ok',4)", [(d,) for d in G])
        rows, dal = [], lambda k: 1 + 0.01 * (k % 2)                       # her gün ±%1 oynayan seri: olağan oynaklık yaklaşık %1
        for c, son in (("AAA", 1.08), ("BBB", 0.95), ("CCC", 1.0), ("DDD", 1.0)):
            i = inst.iid("EQ:" + c)
            v = [100 * dal(k) for k in range(len(G) - 1)]
            v.append(v[-1] * son)
            rows += [(i, d, x, x, x, x, 1e6, 30e6 * (3 if c == "AAA" and d == G[-1] else 1), 1) for d, x in zip(G, v)]
        ix = [10000 * dal(k) for k in range(len(G) - 1)]
        ix.append(ix[-1] * 1.0075)
        rows += [(inst.iid("IDX:XU100"), d, x, x * 1.001, x * 0.999, x, 0, 0, 1) for d, x in zip(G, ix)]
        mdb.many("INSERT INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", rows)
        px = {i: x for i, d, x, *_ in rows if d == G[-1]}
        mdb.many("INSERT INTO quotes(sym,px,prev,ts,fetched,src,extra) VALUES(?,?,?,?,?,'thb',?)",
                 [("EQ:" + c, px[inst.iid("EQ:" + c)], 100.0, dt.datetime(2026, 12, 18, 18, 10).timestamp(), dt.datetime(2026, 12, 18, 18, 10).timestamp(), json.dumps({"free_shares": n, "capital": 1000.0})) for c, n in (("AAA", 500.0), ("BBB", 500.0), ("CCC", 250.0), ("DDD", 250.0))])
        mdb.many("INSERT INTO members(idx,code,d0) VALUES('XU100',?,20250101)", [("AAA",), ("BBB",), ("CCC",), ("DDD",)])
        k = lambda i, d, saat, s, b, c, cls="ODA": (i, f"{tr.iso(d)} {saat}", d, c, s, b, cls, c if cls != "DKB" else "", "")
        mdb.many("INSERT INTO kap(idx,ts,d,title,subject,summary,cls,codes,fold) VALUES(?,?,?,?,?,?,?,?,?)", [
            k(1, G[-1], "10:00:00", "Yeni İş İlişkisi", "Büyük sipariş", "AAA"), k(2, G[-3], "11:00:00", "Finansal Rapor", "", "BBB"), k(3, G[-1], "11:00:00", "Payların Geri Alınmasına İlişkin Bildirim", "Geri alım", "CCC"),
            k(4, G[-1], "15:00:00", "Pay Bazında Devre Kesici Bildirimi", "AAA.E işlem sırasında", "AAA", "DKB"), k(5, G[-1], "15:30:00", "Pay Bazında Devre Kesici Bildirimi", "AAA.E işlem sırasında", "AAA", "DKB"),
            k(6, G[-1], "19:30:00", "Haber ve Söylentilere İlişkin Açıklama", "Kapanıştan sonra", "DDD")])
        mdb.many("INSERT INTO kap_sym(code,idx) VALUES(?,?)", [("AAA", 1), ("BBB", 2), ("CCC", 3), ("AAA", 4), ("AAA", 5), ("DDD", 6)])
        mdb.ex("INSERT INTO kap_days(d,n) VALUES(?,6)", G[-1])
        market.clear(), ca.clear(), inst.clear()
        cls.d = G[-1]
        cls.xs = gun.stocks(cls.d)

    @classmethod
    def tearDownClass(cls):
        market.clear()

    def test_gun_secimi(self):
        self.assertEqual(gun.pick(self.d), self.d)
        self.assertEqual(gun.pick(20261220), self.d)                       # pazar → cuma
        self.assertEqual(gun.pick(20000101), gun.days()[0])
        self.assertEqual(len(gun.days()), 300 - gun.LOOK)

    def test_hareketin_buyuklugu_kendi_oynakligina_gore(self):
        a, c = self.xs["AAA"], self.xs["CCC"]
        self.assertAlmostEqual(a["ret"], 8.0)
        self.assertAlmostEqual(a["z"], 8.0, delta=0.2)                     # günlük oynaklık yaklaşık %1
        self.assertAlmostEqual(a["rvol"], 3.0)
        self.assertTrue(a["hi"])
        self.assertEqual((c["ret"], c["hi"], c["lo"]), (0.0, False, True))

    def test_katki_endeks_degisimini_verir(self):
        caps = gun.float_caps(self.xs)
        r = {x["code"]: x["pt"] for x in gun.contributions(self.xs, caps, ["AAA", "BBB", "CCC", "DDD"], 10000)}
        # ağırlıklar 1/3, 1/3, 1/6, 1/6
        self.assertAlmostEqual(r["AAA"], 10000 / 3 * 0.08, places=4)
        self.assertAlmostEqual(r["BBB"], -10000 / 3 * 0.05, places=4)
        s = {x["sector"]: x["ret"] for x in gun.sectors(self.xs, caps)}
        if s:
            self.assertAlmostEqual(s["Bir"], 1.5, places=4)

    def test_nedenler(self):
        r = gun.reasons(self.d, ["AAA", "BBB", "CCC", "DDD"])
        self.assertEqual([(x["idx"], x["old"]) for x in r["AAA"]], [(1, False)])
        self.assertEqual([(x["idx"], x["old"]) for x in r["BBB"]], [(2, True)])    # iki gün önceki finansal rapor, tarihiyle
        self.assertNotIn("CCC", r)                                                 # geri alım bildirimi neden sayılmaz
        self.assertNotIn("DDD", r)                                                 # kapanıştan sonra gelen haber o günü açıklamaz
        self.assertEqual(gun.exchange(self.d)["AAA"]["halt"], 2)

    def test_yazi(self):
        ix, tv = gun.index_day("XU100", self.d), gun.turnover(self.d)
        t = " ".join(gun.story(self.d, ix, tv, self.xs, [], [], [], [], []))
        self.assertIn("XU100 günü 10.075,00 puanda, %0,75 artıda kapattı", t)
        self.assertIn("1 hisse yükseldi, 1 hisse düştü", t)
        self.assertEqual(gun.names(["a"]), "a")
        self.assertEqual(gun.names(["a", "b", "c"]), "a, b ve c")

    def test_yarim_gun(self):
        """28 Ekim yarım gündür: hacmi tam günlerin ortalamasıyla "az" diye kıyaslanmaz."""
        tv = {"val": 60e9, "avg": 120e9, "since": 20261027}
        t = " ".join(gun.story(20261028, None, tv, {}, [], [], [], [], []))
        self.assertIn("yarım günde 60,0 mr TL işlem oldu; tam günlerin 20 günlük ortalaması 120 mr TL", t)
        self.assertNotIn(" az", t)
        t = " ".join(gun.story(20261027, None, tv, {}, [], [], [], [], []))
        self.assertIn("ortalamasından %50 az", t)

    def test_eksik_bulten(self):
        """Önceki işlem gününün bülteni yoksa "gün" değişimleri birkaç günlüktür; tatil ise eksik sayılmaz."""
        P = lambda *ds: mock.patch.object(gun.market, "panel", return_value=SimpleNamespace(days=list(ds), idx=lambda d: ds.index(d) if d in ds else None))
        for ds, w in (((20261217, 20261218), None), ((20261215, 20261218), 20261215), ((20261218, 20261221), None), ((20261028, 20261030), None), ((20261218,), None)):
            with P(*ds):
                self.assertEqual(gun.gap(ds[-1]), w, ds)

    def test_ekran(self):
        for p in ({}, {"d": "20261220"}, {"d": str(self.G[260])}, {"d": "20100101"}, {"d": "bozuk"}):
            v = fn.run("GUN", p)
            self.assertTrue(v.get("blocks"), v.get("error"))
        c = next(x for x in fn.run("GUN", {"d": str(self.G[-2])})["controls"] if x["id"] == "d")
        self.assertEqual((c["prev"], c["next"]), (str(self.G[-3]), str(self.G[-1])))


class Onarim(unittest.TestCase):
    def test_kap_basliklari(self):
        for a, b in (("Yatırım Bankası A.Ş.?nin Sermaye", "Yatırım Bankası A.Ş.'nin Sermaye"), ("KURULU?NUN\nII1", "KURULU'NUN II1"), ("esas sözleşmenin ?Sermaye ve Paylar? başlıklı", "esas sözleşmenin “Sermaye ve Paylar” başlıklı"),
                     ("1 Nisan 2025 ? 31 Mart 2026", "1 Nisan 2025 – 31 Mart 2026"), ("%51?i alındı", "%51'i alındı"), ("Neden mi? Çünkü öyle mi?", "Neden mi? Çünkü öyle mi?"), (None, "")):
            self.assertEqual(tr.mend(a), b)

    def test_kisaltma(self):
        self.assertEqual(tr.shorten("kısa metin", 20), "kısa metin")
        self.assertEqual(tr.shorten("bir iki üç dört beş", 12), "bir iki üç…")
        self.assertLessEqual(len(tr.shorten("a" * 50, 12)), 12)


if __name__ == "__main__":
    unittest.main()

"""Alarm motoru: olay kaçmaz, aynı olay iki kez bildirilmez, alarmdan önceki hareket çaldırmaz."""
import datetime as dt
import json
import random
import threading
import time
import unittest
from unittest import mock

from bt import fn
from bt.core import bus, cache, cal, db, tr
from bt.core.db import mdb, udb
from bt.core.errors import UserError
from bt.jobs import alerts as al
from bt.model import ca, inst, market

db.init()
S = "EQ:ALRM"
SEED = 3


class _Taban(unittest.TestCase):
    """Saat elle ilerletilir; kotasyon ve bülten depoya elle yazılır."""

    def setUp(self):
        self.t = dt.datetime(2026, 11, 2, 11, 0, tzinfo=cal.TZ)         # pazartesi, seans içi
        for p in (mock.patch.object(cal, "now", lambda: self.t), mock.patch.object(time, "time", lambda: self.t.timestamp()), mock.patch.object(al, "refresh", lambda rows: None)):
            p.start()
            self.addCleanup(p.stop)
        inst.upsert([{"kind": "EQ", "code": "ALRM", "name": "Alarm Sanayi", "ccy": "TRY", "sector": "Sanayi"}, {"kind": "EQ", "code": "ALRB", "name": "İkinci", "ccy": "TRY", "sector": "Sanayi"},
                     {"kind": "CRY", "code": "KRPUSD", "name": "Kripto", "ccy": "USD", "meta": {"src": "bin:KRPUSDT", "ord": 1}}, {"kind": "US", "code": "ALUS", "name": "ABD", "ccy": "USD"}])
        self.i = inst.iid(S)
        self.days = []
        d = 20261030
        while len(self.days) < 300:
            self.days.insert(0, d)
            d = cal.prev_trading_day(d)
        for d in self.days:
            self.bar(d, 100)
        self.quote(100, 101, 99)

    def tearDown(self):
        for t in ("bars", "bist", "quotes", "ca", "kap", "kap_sym", "snap", "members", "files"):
            mdb.ex(f"DELETE FROM {t}")
        mdb.ex("DELETE FROM inst WHERE code IN ('ALRM','ALRB','KRPUSD','ALUS')")
        udb.ex("DELETE FROM alerts")
        udb.ex("DELETE FROM alert_log")
        inst.clear()
        ca.clear()
        market._snap.clear()
        market.clear()
        al._sig.clear()
        al.ERR.clear()
        al._next.clear()

    def at(self, d, h=11, m=0):
        self.t = dt.datetime.combine(tr.to_date(d), dt.time(h, m), cal.TZ)

    def later(self, minutes):
        self.t += dt.timedelta(minutes=minutes)

    def bar(self, d, c, h=None, l=None, val=1e6, sym=S):
        i = inst.iid(sym)
        mdb.ex("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,1)", i, d, c, h or c, l or c, c, val / c, val)
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',1,0)", d)

    def quote(self, px, h=None, l=None, sym=S, val=1e5, o=100, prev=None):
        mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,prev,o,h,l,vol,val,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,?,?,?,'t',15,'{}')", sym, px, prev, o, h or px, l or px, val / px, val, self.t.timestamp(), self.t.timestamp())

    def go(self, minutes=1):
        self.later(minutes)
        al.run()
        return self.log()

    def log(self):
        return udb.col("SELECT msg FROM alert_log ORDER BY id")

    def active(self):
        return udb.val("SELECT COUNT(*) FROM alerts WHERE active=1")


class Fiyat(_Taban):
    def test_seviye_gecilince_bir_kez(self):
        al.create(S, "px", ">", 105)
        self.assertEqual(self.go(), [])
        self.quote(105.5, 105.5, 99)
        self.assertEqual(self.go(), ["ALRM 105,00 üstüne çıktı: 105,50"])
        self.assertEqual(self.active(), 0)
        self.quote(107, 107, 99)
        self.assertEqual(len(self.go()), 1)

    def test_iki_denetim_arasinda_degip_donen(self):
        al.create(S, "px", ">", 105)
        self.quote(101, 106, 99)
        self.assertEqual(self.go(), ["ALRM 105,00 üstüne çıktı: 106,00, sonra 101,00"])
        al.create(S, "px", "<", 95)
        self.quote(98, 106, 94.5)
        self.assertEqual(self.go()[-1], "ALRM 95,00 altına indi: 94,50, sonra 98,00")

    def test_alarmdan_onceki_hareket_caldirmaz(self):
        self.quote(100, 108, 93)                                          # sabah 108'i ve 93'ü görmüş
        al.create(S, "px", ">", 105)
        al.create(S, "px", "<", 95)
        for _ in range(3):
            self.assertEqual(self.go(5), [])
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 100, 108, 93)                                # akşam bülteni de aynı en yüksekle gelir
        self.assertEqual(self.go(), [])

    def gun(self, n):
        d = 20261102
        for _ in range(n):
            d = cal.next_trading_day(d)
        return d

    def test_kurulurken_saglanan_kosul(self):
        al.create(S, "px", "<", 105)                                       # fiyat zaten 105'in altında
        self.assertEqual(self.go(), [])
        self.quote(107, 107, 99)
        self.assertEqual(self.go(), [])
        self.quote(104, 107, 99)
        self.assertEqual(len(self.go()), 1)

    def test_yon_kendiliginden(self):
        a, b = al.create(S, "px", "", "110,5"), al.create(S, "px", "", 90)
        self.assertEqual([udb.val("SELECT op FROM alerts WHERE id=?", i) for i in (a, b)], [">", "<"])
        self.assertEqual(json.loads(udb.val("SELECT value FROM alerts WHERE id=?", a)), 110.5)

    def test_son_fiyat_degistirilmeden(self):
        """Formda son fiyat hazır durur; değiştirilmeden kurulursa yönü yoktur. Yönü seçen o seviyeye de kurabilir."""
        with self.assertRaises(UserError) as e:
            al.create(S, "px", "", "100,00")
        self.assertIn("şimdiki fiyat", str(e.exception))
        self.assertIn("105,00 üstüne çıkınca", e.exception.hint)
        self.assertEqual(self.active(), 0)
        al.create(S, "px", ">", "100")
        self.assertEqual(self.active(), 1)

    def test_oranin_formu(self):
        """“ALRM/ALRM ALRT”: oran forma hazır gelir, tanınmayan sözcük sayılmaz."""
        fn.load_all()
        r = fn.run("ALRT", {"s": f"{S[3:]}/{S[3:]}"})
        f = next(b for b in r["blocks"] if b and b["t"] == "form")
        self.assertEqual(({x["id"]: x.get("value") for x in f["fields"]}["sym"], r["warn"]), (f"{S[3:]}/{S[3:]}", []))

    def test_program_kapaliyken_gecen_gunler(self):
        al.create(S, "px", ">", 105)
        self.go()
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 100, 101, 99)
        self.go()
        for n, h in ((1, 103), (2, 109), (3, 102)):                         # üç gün kapalı; ikinci gün seviyeye değdi
            self.bar(self.gun(n), 100, h, 99)
        self.at(self.gun(4), 10, 30)
        self.quote(100, 100.5, 99)
        m = self.go()
        self.assertEqual(len(m), 1)
        self.assertIn(f"{tr.day(self.gun(2), False)} · ALRM 105,00 üstüne çıktı: 109,00, kapanış 100,00", m[0])
        self.assertIn("Şu an 100,00", m[0])

    def test_seans_oncesi_kurulan_alarm_o_gunu_kacirmaz(self):
        """Sabah kuruldu, program kapandı; seviyeye gün içinde değildi. Öğlen, zirve görüldükten sonra kurulanı aynı zirve çaldırmaz."""
        mdb.ex("DELETE FROM quotes")
        self.at(self.gun(0), 8, 30)
        a = al.create(S, "px", ">", 105)
        self.at(self.gun(0), 12, 0)
        self.quote(100, 106, 99)
        b = al.create(S, "px", ">", 105.5)
        self.at(self.gun(1), 9, 0)
        self.bar(self.gun(0), 100, 106, 99)
        self.assertEqual(len(self.go()), 1)
        self.assertEqual(udb.col("SELECT alert FROM alert_log"), [a])
        self.assertEqual(udb.val("SELECT active FROM alerts WHERE id=?", b), 1)

    def test_bultenler_yeniden_eskiye_gelirse(self):
        al.create(S, "px", ">", 105)
        self.go()
        self.at(self.gun(4), 9, 0)
        self.bar(self.gun(3), 100, 102, 99)
        self.assertEqual(self.go(), [])
        self.bar(self.gun(2), 100, 102, 99)
        self.assertEqual(self.go(), [])
        self.bar(self.gun(1), 100, 107, 99)                                  # en son inen gün seviyeye değmiş
        self.assertEqual(self.go(), [])                                       # 0. gün hâlâ yok: beklenir
        self.bar(self.gun(0), 100, 101, 99)
        self.assertEqual(len(self.go()), 1)

    def test_hic_gelmeyen_bulten_sonsuza_dek_bekletmez(self):
        al.create(S, "px", ">", 105)
        self.at(self.gun(8), 9, 0)
        self.bar(self.gun(6), 100, 107, 99)                                   # 0–5. günlerin bülteni yok
        self.go()
        self.at(self.gun(12), 9, 0)
        self.assertEqual(len(self.go()), 1)

    def test_kapanistan_sonra_gelen_daha_yuksek_en_yuksek(self):
        al.create(S, "px", ">", 105)
        self.quote(104, 104, 99)
        self.assertEqual(self.go(), [])
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 104.5, 105.5, 99)                               # kapanış seansında değmiş, kotasyonda görünmemişti
        self.assertEqual(len(self.go()), 1)

    def test_tekrarli_alarm(self):
        al.create(S, "px", ">", 105, repeat=True)
        for px in (106, 104.8, 105.2, 104.9, 106, 103, 106):                    # eşikte gidip geliyor
            self.quote(px, 106, 99)
            self.go(5)
        self.assertEqual(len(self.log()), 1)
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 106, 106, 99)
        self.assertEqual(len(self.go()), 1)                                       # aynı günün bülteni yeni olay değil
        self.at(self.gun(1), 10, 0)
        self.quote(107, 107, 106)
        self.assertEqual(len(self.go()), 1)                                       # üstünde kalmaya devam
        self.quote(103, 107, 103)
        self.go()
        self.at(self.gun(1), 18, 45)
        self.bar(self.gun(1), 103, 107, 103)
        self.go()
        self.at(self.gun(2), 10, 0)
        self.quote(105.5, 105.5, 103)
        self.assertEqual(len(self.go()), 2)
        self.assertEqual(self.active(), 1)

    def test_bedelsizde_esik_bolunur(self):
        a = al.create(S, "px", "<", 90)
        self.go()
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 100, 101, 99)
        self.go()
        mdb.ex("INSERT INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('ALRM',?,'BEDELSIZ',0,1.0,0,0)", self.gun(1))
        ca.clear()
        self.at(self.gun(1), 10, 0)
        self.assertEqual(self.go(), [])
        self.quote(50, 50.5, 49.5)                                                  # yüzde yüz bedelsiz: fiyat yarılandı
        self.assertEqual(self.go(), [])
        self.assertEqual(json.loads(udb.val("SELECT value FROM alerts WHERE id=?", a)), 45)
        self.at(self.gun(1), 18, 45)
        self.bar(self.gun(1), 50, 50.5, 49.5)
        ca.clear()
        self.assertEqual(self.go(), [])
        self.assertEqual(json.loads(udb.val("SELECT value FROM alerts WHERE id=?", a)), 45)   # iki kez bölünmez
        self.at(self.gun(2), 11, 0)
        self.quote(44.9, 50, 44.9)
        self.assertEqual(len(self.go()), 1)

    def hak_gunu(self, sonra, **k):
        """90'ın altı alarmı kurulu, kapanış 100 iken ertesi gün olay olur ve hisse `sonra` fiyatından işlem görür: (yeni eşik, çalan alarmlar)"""
        a = al.create(S, "px", "<", 90)
        self.go()
        self.at(self.gun(0), 18, 45)
        self.bar(self.gun(0), 100, 101, 99)
        self.go()
        r = dict({"code": "ALRM", "d": self.gun(1), "paid": 0, "bonus": 0, "cash": 0, "cash_net": 0, "factor": None}, **k)
        mdb.ex(f"INSERT INTO ca({','.join(r)}) VALUES({','.join('?' * len(r))})", *r.values())
        ca.clear()
        self.at(self.gun(1), 10, 0)
        self.quote(sonra, sonra * 1.01, sonra * .99)
        self.go()
        self.at(self.gun(1), 18, 45)
        self.bar(self.gun(1), sonra, sonra * 1.01, sonra * .99)
        ca.clear()
        self.go()
        return round(json.loads(udb.val("SELECT value FROM alerts WHERE id=?", a)), 2), self.log()

    def test_geri_alinan_paylarin_iptalinde_esik_ayni(self):
        self.assertEqual(self.hak_gunu(101, typ="AZALTIM", paid=-0.05), (90, []))

    def test_azaltimda_esik_yukselir(self):
        self.assertEqual(self.hak_gunu(250, typ="AZALTIM", paid=-0.6), (225, []))

    def test_bedelsizle_temettu(self):
        self.assertEqual(self.hak_gunu(48, typ="BEDELSIZ+TEMETTU", bonus=1.0, cash=4, cash_net=3.4), (45, []))      # eşik bedelsiz kadar bölünür; temettü düşüşü gerçek fiyattır, eşiği değiştirmez

    def test_halka_arz_kaydi_esigi_degistirmez(self):
        self.assertEqual(self.hak_gunu(99, typ="HALKA ARZ", paid=0.5), (90, []))

    def test_bozuk_kotasyon(self):
        al.create(S, "px", ">", 105)
        al.create(S, "px", "<", 50)
        self.quote(1000, 1000, 1)
        self.assertEqual(self.go(), [])
        self.quote(100, 101, 99)
        self.assertEqual(self.go(), [])

    def test_kapali_alarm_acilinca_eskiyi_bildirmez(self):
        a = al.create(S, "px", ">", 105)
        al.set_active(a, False)
        self.quote(106, 106, 99)
        self.assertEqual(self.go(), [])
        self.quote(101, 106, 99)
        al.set_active(a, True)
        self.assertEqual(self.go(), [])
        self.quote(107, 107, 99)
        self.assertEqual(len(self.go()), 1)

    def test_kayan_24_saat_penceresi(self):
        k = "CRY:KRPUSD"
        self.quote(95, 100, 90, sym=k)                                                # 23 saat önce 100, 20 saat önce 98 görülmüş
        al.create(k, "px", ">", 97)
        self.later(180)
        self.quote(95, 98, 90, sym=k)                                                 # 100 pencereden çıktı, 98 duruyor: alarmdan önceki hareket
        self.assertEqual(self.go(), [])
        self.quote(96, 98.5, 90, sym=k)
        self.assertEqual(len(self.go()), 1)

    def test_rastgele_yol(self):
        """Fiyat yolu, denetim araları ve programın kapalı olduğu günler rastgele. Alarm yalnız ve ancak yol seviyeye değdiyse, bir kez çalar.
        Seviye kurulduğu günün o ana kadarki aralığının dışındadır; içindeyse günlük veriden ayırt edilemez."""
        rnd = random.Random(SEED)
        for run in range(60):
            self.tearDown()
            self.setUp_again()
            lvl = round(100 * (1 + rnd.choice((-1, 1)) * rnd.uniform(0.01, 0.06)), 2)
            px, day, made, hit = 100.0, 0, None, None
            up = lvl > 100
            for day in range(4):
                d = self.gun(day)
                kapali = rnd.random() < 0.4
                hi = lo = None
                for step in range(50):                                                  # 10:00'dan 10'ar dakikalık adımlar
                    self.at(d, 10 + step // 6, step % 6 * 10)
                    px *= 1 + rnd.gauss(0, 0.004)
                    px = round(min(max(px, 92), 108), 2)
                    hi, lo = max(hi or px, px), min(lo or px, px)
                    if made and hit is None and (px >= lvl if up else px <= lvl):
                        hit = (day, step)
                    if day == 0 and step == 20:
                        self.quote(px, hi, lo)
                        if lo <= lvl <= hi or ((px >= lvl) if up else (px <= lvl)):
                            break
                        al.create(S, "px", ">" if up else "<", lvl)
                        made = True
                    elif made and not kapali and rnd.random() < 0.3:
                        self.quote(px, hi, lo)
                        al.run()
                if day == 0 and not made:
                    break
                self.at(d, 18, 45)
                self.bar(d, px, hi, lo)
                if made and rnd.random() < 0.6:
                    al.run()
            if not made:
                continue
            self.at(self.gun(4), 9, 0)
            al.run()
            n = len(self.log())
            self.assertEqual(n, 1 if hit else 0, (run, lvl, hit, self.log()))

    def setUp_again(self):
        inst.upsert([{"kind": "EQ", "code": "ALRM", "name": "Alarm Sanayi", "ccy": "TRY", "sector": "Sanayi"}])
        for d in self.days[-3:]:
            self.bar(d, 100)
        self.at(20261102, 9, 0)


class Degisim(_Taban):
    def test_gunluk_yuzde(self):
        al.create(S, "pct", ">", 5)
        al.create(S, "pct", "<", "-5")
        self.quote(104, 104, 99)
        self.assertEqual(self.go(), [])
        self.quote(103, 105.2, 99)
        self.assertEqual(self.go(), ["ALRM · günlük değişim %5 üstüne çıktı: %5,2, sonra %3,0"])
        self.quote(94, 105.2, 94)
        self.assertEqual(self.go()[-1], "ALRM · günlük değişim −%5 altına indi: −%6,0")

    def test_her_gun_yeniden(self):
        al.create(S, "pct", ">", 5, repeat=True)
        self.quote(106, 106, 99)
        self.assertEqual(len(self.go()), 1)
        self.at(20261102, 18, 45)
        self.bar(20261102, 106, 106, 99)
        self.go()
        self.at(20261103, 11, 0)
        self.quote(112, 112, 106)
        self.assertEqual(len(self.go()), 2)

    def test_temettu_gunu_dusus_sayilmaz(self):
        self.at(20261102, 9, 0)
        self.quote(100)
        al.create(S, "pct", "<", -5)
        mdb.ex("INSERT INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('ALRM',20261103,'TEMETTU',0,0,8.0,6.8)")
        ca.clear()
        self.at(20261102, 18, 45)
        self.bar(20261102, 100)
        self.assertEqual(self.go(), [])
        self.at(20261103, 11, 0)
        self.quote(92, 92.5, 91.5, prev=100)                                            # 8 TL temettü düştü, değişim sıfır
        self.assertEqual(self.go(), [])
        self.quote(87, 92.5, 87, prev=100)
        self.assertEqual(len(self.go()), 1)


class Gosterge(_Taban):
    def test_hacim_patlamasi(self):
        al.create(S, "rvol", ">", 3)
        self.quote(100, val=2.9e6)
        self.assertEqual(self.go(), [])
        self.quote(100, val=3.1e6)
        self.assertEqual(self.go(), ["ALRM · hacim patlaması 3 kat üstüne çıktı: 3,1 kat"])

    def test_yeni_zirve_haftada_bir(self):
        self.quote(100, 100, 99)
        al.create(S, "zirve", repeat=True)
        self.quote(100.4, 100.4, 99)
        self.assertEqual(self.go(), ["ALRM yeni 52 hafta zirvesi: 100,40"])
        for i, d in enumerate((20261102, 20261103, 20261104, 20261105, 20261106)):
            self.at(d, 11, 0)
            self.quote(101 + i, 101 + i, 99)
            self.go()
            self.at(d, 18, 45)
            self.bar(d, 101 + i, 101 + i, 99)
            self.go()
        self.assertEqual(len(self.log()), 1)
        self.at(20261109, 11, 0)
        self.quote(110, 110, 99)
        self.assertEqual(len(self.go()), 2)

    def test_kurulurken_zirvede(self):
        self.quote(103, 103, 99)
        al.create(S, "zirve")
        self.quote(104, 104, 99)
        self.assertEqual(self.go(), [])

    def test_ortalama_kesisimi_ve_kacirilan_gun(self):
        for k, d in enumerate(self.days[-60:]):
            self.bar(d, 100 - k * .1)
        self.quote(94, 94, 94)
        al.create(S, "x50", ">", repeat=True)
        self.assertEqual(self.go(), [])
        self.at(20261102, 18, 45)
        self.bar(20261102, 94)
        self.bar(20261103, 99)                                                             # program kapalıyken kesti
        self.at(20261104, 10, 0)
        self.quote(99.2, 99.2, 99)
        m = self.go()
        self.assertEqual(m, ["3 Kas · ALRM · fiyat 50 günlük ortalamayı yukarı kesti"])
        self.assertEqual(len(self.go()), 1)

    def test_rsi_ayni_formul(self):
        from bt.model import ta
        cs = [100 + (i % 7) for i in range(300)]
        for d, c in zip(self.days, cs):
            self.bar(d, c)
        self.quote(cs[-1] - 6)
        v = al.look({"sym": S, "field": "rsi", "op": ">", "value": "70"})["v"]
        self.assertAlmostEqual(v, ta.rsi([float(x) for x in cs] + [cs[-1] - 6], 14)[-1], places=6)

    def test_gecmiste_kac_kez(self):
        self.bar(self.days[-100], 100, 111, 99)
        self.bar(self.days[-50], 100, 112, 99)
        self.assertEqual(al.past(S, "px", ">", 110), [self.days[-100], self.days[-50]])
        self.assertEqual(al.past(S, "pct", ">", 10), [self.days[-100], self.days[-50]])
        self.assertIsNone(al.past(S, "kap", "~", ""))


class Kap(_Taban):
    def kap(self, idx, ts, subject="Özel Durum Açıklaması", summary="Yeni iş ilişkisi", cls="ODA", code="ALRM", period=None):
        mdb.ex("INSERT INTO kap(idx,ts,d,title,subject,summary,cls,typ,codes,year,period,fold) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", idx, ts, int(ts[:10].replace("-", "")), "ALARM", subject, summary, cls, cls, code, 2026, period, tr.fold(f"{subject} {summary}"))
        mdb.ex("INSERT INTO kap_sym(code,idx) VALUES(?,?)", code, idx)

    def test_her_bildirim_bir_kez(self):
        self.kap(100, "2026-11-02 10:00:00")
        al.create(S, "kap")
        self.assertEqual(self.go(), [])
        self.kap(105, "2026-11-02 11:05:00")
        self.assertEqual(self.go(10), ["ALRM: Özel Durum Açıklaması · Yeni iş ilişkisi"])
        self.kap(103, "2026-11-02 11:04:00", summary="Geç gelen")                             # küçük numaralı bildirim sonra geldi
        self.assertEqual(len(self.go()), 2)
        self.kap(99, "2026-11-01 20:00:00", summary="Alarmdan önce yayımlanmış")
        for _ in range(3):
            self.assertEqual(len(self.go()), 2)
        self.assertEqual(self.active(), 1)

    def test_sozcuk_ve_tek_sefer(self):
        al.create(S, "kap", value="geri alım, sözleşme", repeat=False)
        self.kap(110, "2026-11-02 11:05:00")
        self.assertEqual(self.go(10), [])
        self.kap(111, "2026-11-02 11:20:00", "Payların Geri Alınması", "Pay Geri Alım İşlemleri")
        self.assertEqual(len(self.go(20)), 1)
        self.assertEqual(self.active(), 0)

    def test_uzun_aradan_sonra_tek_bildirimde(self):
        al.create(S, "kap")
        for i in range(9):
            self.kap(200 + i, f"2026-11-0{3 + i % 3} 12:0{i}:00", summary=f"Konu {i}")
        self.at(20261106)
        m = self.go()
        self.assertEqual(len(m), 1)
        self.assertIn("9 yeni bildirim", m[0])

    def test_bilanco(self):
        al.create(S, "bilanco")
        self.kap(300, "2026-11-02 18:30:00", "Sorumluluk Beyanı (Konsolide)", "", "FR", period="3")
        self.kap(301, "2026-11-02 18:31:00", "Finansal Rapor", "", "FR", period="3")
        self.at(20261102, 19)
        self.assertEqual(self.go(), ["ALRM: 2026 9 aylık bilançosu açıklandı"])

    def test_eski_surumun_kaydi(self):
        self.kap(400, "2026-11-01 10:00:00")
        self.kap(401, "2026-11-01 11:00:00")
        udb.ex("INSERT INTO alerts(sym,field,op,value,note,repeat,active,created,state) VALUES(?,'kap','~','\"\"','',1,1,?,'400')", S, self.t.timestamp())
        self.assertEqual(len(self.go()), 1)


class Tarama(_Taban):
    def snap(self, **k):
        d = self.days[-1]
        for c, v in k.items():
            mdb.ex("INSERT OR REPLACE INTO snap(code,d,data) VALUES(?,?,?)", c, d, json.dumps(v))
        market._snap.clear()
        al._sig.clear()

    def test_yalniz_yeni_giren(self):
        self.snap(ALRM={"rsi": 25, "c": 100}, ALRB={"rsi": 40, "c": 10})
        al.create("", "tarama", value="rsi<30")
        self.assertEqual(self.go(), [])
        self.snap(ALRB={"rsi": 28, "c": 10})
        self.assertEqual(self.go(), ["Taramaya 1 yeni hisse girdi: ALRB · rsi<30"])
        self.snap(ALRB={"rsi": 31, "c": 10})
        self.go()
        self.snap(ALRB={"rsi": 29, "c": 10})
        self.assertEqual(len(self.go()), 1)                                                     # sınırda gidip gelen yeniden bildirilmez

    def test_serbest_kosul(self):
        self.snap(ALRM={"rsi": 45, "fk": 6.0, "c": 100})
        al.create(S, "kosul", value="rsi<30 & fk<8")
        self.assertEqual(self.go(), [])
        self.snap(ALRM={"rsi": 29, "fk": 6.0, "c": 100})
        self.assertEqual(self.go(), ["ALRM: koşul gerçekleşti · rsi<30 & fk<8"])
        self.assertRaises(UserError, al.create, S, "kosul", "", "yokboyle<3")

    def test_carpan(self):
        self.snap(ALRM={"fk": 9.0})
        al.create(S, "fk", "<", 8)
        self.assertEqual(self.go(), [])
        self.snap(ALRM={"fk": 7.9})
        self.assertEqual(self.go(), ["ALRM · F/K 8 kat altına indi: 7,9 kat"])

    def test_carpan_canli_fiyatla(self):
        """Oranlar dünkü kapanışla hesaplanmıştır; gün içinde fiyatla birlikte değişmeleri gerekir."""
        self.snap(ALRM={"fk": 9.0, "pddd": 1.0, "dy": 4.0, "mcap": 1000.0, "mcap_s": 1000.0, "ev": 1500.0, "fd_favok": 6.0, "c": 100, "r_px": 100, "r_d": self.days[-1]})
        al.create(S, "pddd", "<", 0.95)
        self.quote(96, 100, 96)
        self.assertEqual(self.go(), [])
        x = market.snap(True)[1]["ALRM"]
        self.assertAlmostEqual(x["fk"], 8.64)
        self.assertAlmostEqual(x["dy"], 4 / 0.96)
        self.assertAlmostEqual(x["fd_favok"], 6 * 1460 / 1500)
        self.quote(94, 100, 94)
        al._sig.clear()
        self.assertEqual(self.go(), ["ALRM · PD/DD 0,95 kat altına indi: 0,94 kat"])              # eşik yuvarlanmaz

    def test_bolunme_gununde_carpan_degismez(self):
        g = cal.next_trading_day(self.days[-1])
        self.snap(ALRM={"fk": 9.0, "mcap": 1000.0, "mcap_s": 1000.0, "c": 100, "r_px": 100, "r_d": self.days[-1]})
        mdb.ex("INSERT INTO ca(code,d,typ,paid,bonus,cash,cash_net) VALUES('ALRM',?,'BEDELSIZ',0,1.0,0,0)", g)
        ca.clear()
        self.at(g)
        self.quote(51, 51, 50, o=50)
        x = market.snap(True)[1]["ALRM"]
        self.assertAlmostEqual(x["fk"], 9.18)                                                    # %2 yükseliş; yarılanma değil
        self.assertAlmostEqual(x["mcap"], 1020)

    def test_olanaksiz_esik_kurulamaz(self):
        self.snap(ALRM={"fk": 9.0, "c": 100})
        for f, op, v in (("rsi", ">", 130), ("rsi", "<", 0), ("hi52", ">", 5), ("lo52", "<", -5), ("fk", "<", 0), ("dy", "<", -1), ("pct", ">", 25), ("pct", "<", -120), ("sma50", "<", -100.5)):
            self.assertRaises(UserError, al.create, S, f, op, v)
        for f, op, v in (("rsi", ">", 70), ("hi52", ">", 0), ("lo52", "<", 0), ("pct", ">", 9.5), ("sma50", "<", -20)):
            al.create(S, f, op, v)


class Saglamlik(_Taban):
    def test_ayni_anda_iki_denetim(self):
        al.create(S, "px", ">", 105)
        self.quote(106, 106, 99)
        self.later(1)
        ts = [threading.Thread(target=al.run, kwargs={"force": True}) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.log()), 1)

    def test_yarida_kesilen_kayit(self):
        a = al.create(S, "px", ">", 105)
        self.quote(106, 106, 99)
        st = udb.val("SELECT state FROM alerts WHERE id=?", a)
        with mock.patch.object(al, "_save", side_effect=RuntimeError("elektrik gitti")), self.assertLogs("bt", "ERROR") as g:
            self.assertEqual(self.go(), [])
            self.go()
        self.assertEqual(len(g.records), 1)                                                        # aynı hata her turda günlüğü doldurmaz
        self.assertIn("RuntimeError", al.ERR[a])
        self.assertEqual(udb.val("SELECT state FROM alerts WHERE id=?", a), st)
        self.assertEqual(len(self.go()), 1)                                                        # bir sonraki turda bildirilir
        self.assertEqual(al.ERR, {})

    def test_bir_alarmin_hatasi_otekileri_susturmaz(self):
        a, _ = al.create(S, "rsi", ">", 90), al.create(S, "px", ">", 105)
        udb.ex("UPDATE alerts SET state='{\"q\": 5, \"bd\": 1}' WHERE id=?", a)                   # okunabilen ama anlamsız durum
        self.quote(106, 106, 99)
        with self.assertLogs("bt", "ERROR"):
            self.assertEqual(self.go(), ["ALRM 105,00 üstüne çıktı: 106,00"])
        self.assertIn("Yeniden kur", al.ERR[a])
        al.set_active(a, False), al.set_active(a, True)
        self.go()
        self.assertEqual(al.ERR, {})

    def test_bildirim_yayini(self):
        q = bus.subscribe()
        self.addCleanup(bus.unsubscribe, q)
        al.create(S, "px", ">", 105, note="hedef")
        self.quote(106, 106, 99)
        self.go()
        ev, x = q.get_nowait()
        self.assertEqual((ev, x["sym"], x["note"]), ("alert", S, "hedef"))

    def test_girdi(self):
        for a in ((S, "px", ">", "abc"), (S, "px", ">", ""), (S, "px", ">", -5), (S, "px", ">", 99999), ("YOKKI", "px", ">", 5), ("CRY:KRPUSD", "fk", ">", 5), ("CRY:KRPUSD", "kap", "", ""), (S, "yok", ">", 5), ("", "px", ">", 5)):
            self.assertRaises(UserError, al.create, *a)
        al.create(S, "px", ">", 110)
        self.assertRaises(UserError, al.create, S, "px", ">", "110,00")                              # aynısı ikinci kez kurulmaz
        self.assertEqual(json.loads(udb.val("SELECT value FROM alerts")), 110)                        # grafikteki çizgi bu sayıyı okur

    def test_sembol_silinirse_digerleri_calisir(self):
        udb.ex("INSERT INTO alerts(sym,field,op,value,note,repeat,active,created,state) VALUES('EQ:SILINDI','px','>','5','',0,1,?,NULL)", self.t.timestamp())
        al.create(S, "px", ">", 105)
        self.quote(106, 106, 99)
        self.assertEqual(len(self.go()), 1)
        self.assertEqual(len(al.ERR), 1)


class BozukSatir(_Taban):
    """Yarım yazılmış ya da daha yeni bir sürümün eklediği alarm: ne ekranı götürür ne yanlış çalar; nedeniyle görünür, silinebilir."""
    KOTU = [(dict(op=">="), "Yön tanınmıyor"), (dict(op=""), "Yön tanınmıyor"), (dict(op="~"), "Yön tanınmıyor"), (dict(field="yeni"), "tanıdığı bir alarm türü değil"), (dict(field="rsi", op="?"), "Yön tanınmıyor"), (dict(field="zirve", op="<"), "Yön tanınmıyor"),
            (dict(value="abc"), "Eşik okunamıyor"), (dict(value=""), "Eşik okunamıyor"), (dict(value="null"), "Eşik okunamıyor"), (dict(value="true"), "Eşik okunamıyor"), (dict(value="[]"), "Eşik okunamıyor"), (dict(value="NaN"), "Eşik okunamıyor"),
            (dict(sym=""), "Sembol yok"), (dict(sym="CRY:KRPUSD", field="kap", op="", value='""'), "yalnız BIST hisselerinde"), (dict(field="kosul", value='""'), "Koşul yok"), (dict(field="tarama", op="~", value='""'), "Koşul yok")]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fn.load_all()

    def ham(self, **k):
        a = dict({"sym": S, "field": "px", "op": ">", "value": "50", "note": "", "active": 1, "repeat": 0, "created": self.t.timestamp() - 3600, "state": None}, **k)
        return udb.ex(f"INSERT INTO alerts({','.join(a)}) VALUES({','.join('?' * len(a))})", *a.values())

    def test_hicbiri_calmaz_saglam_olan_calar(self):
        ids = [self.ham(**k) for k, _ in self.KOTU]
        for i, (k, why) in zip(ids, self.KOTU):
            self.assertIn(why, al.get(i)["why"], k)
        al.create(S, "px", ">", 105)
        self.quote(106, 106, 99)
        self.assertEqual(self.go(), ["ALRM 105,00 üstüne çıktı: 106,00"])
        self.assertEqual({i: al.get(i)["why"] for i in ids}, al.ERR)                                # beklenmeyen hata değil, bilinen neden
        self.go(60)
        self.assertEqual(len(self.log()), 1)

    def test_ekranda_nedeniyle_durur_ve_silinir(self):
        ids = [self.ham(**k) for k, _ in self.KOTU]
        for p in ({}, {"s": S}):
            r = fn.run("ALRT", p)
            self.assertIsNone(r.get("error"), p)
        self.assertIn(f"{len(ids)} alarm", " ".join(fn.run("ALRT", {})["warn"]))
        body = str(fn.run("ALRT", {})["blocks"])
        for _, why in self.KOTU:
            self.assertIn(why, body)
        for i in ids:
            fn.ACTIONS["alert_del"]({"id": i})
        self.assertEqual(al.load(), [])
        self.assertNotIn("alarm okunamadı", " ".join(fn.run("ALRT", {})["warn"]))

    def test_acilamaz(self):
        i = self.ham(op=">=", active=0)
        with self.assertRaises(UserError):
            al.set_active(i, True)
        self.assertEqual(udb.val("SELECT active FROM alerts WHERE id=?", i), 0)
        j = self.ham(op=">=")
        al.set_active(j, False)                                                                  # kapatmak her zaman olur
        self.assertEqual(udb.val("SELECT active FROM alerts WHERE id=?", j), 0)

    def test_okunamayan_kurulus_ani(self):
        """Ne zaman kurulduğu bilinmeyen alarm o andan başlar, eski hareketi bildirmez."""
        self.quote(100, 108, 93)
        for i, c in enumerate((None, "x", 1e18, -1, 0)):
            self.ham(value=str(105 + i / 10), created=c)
        k = self.ham(field="kap", op="", value='""', created=None)
        self.assertEqual(self.go(), [])
        self.assertEqual(al.ERR, {})
        self.assertAlmostEqual(udb.val("SELECT created FROM alerts WHERE id=?", k), self.t.timestamp())
        self.quote(110, 110, 93)
        self.assertEqual(len(self.go()), 5)

    def test_tabloda_okunamayan_an_bos_neden_acik(self):
        for i, c in enumerate((None, "x", 1e18, -1)):
            self.ham(value=str(105 + i), created=c, fired=c)
        rows = lambda: next(b for b in fn.run("ALRT", {})["blocks"] if b.get("id") == "kurulu")["rows"]
        self.assertEqual([(r["c"], r["f"]) for r in rows()], [(None, None)] * 4)
        udb.ex("DELETE FROM alerts")
        self.ham(sym="EQ:SILINDI")
        self.go()
        self.assertIn("bulunamadı", rows()[0]["v"]["v"])

    def test_metin_yazilmis_sayi(self):
        self.ham(value='"105"')
        a, b = al.load()[0], al.get(al.create("EQ:ALRB", "px", ">", 105))
        self.assertEqual((a["why"], al.text(a)), ("", al.text(b).replace("ALRB", "ALRM")))
        self.assertEqual(self.go(), [])
        self.quote(106, 106, 99)
        self.assertEqual(self.go(), ["ALRM 105,00 üstüne çıktı: 106,00"])

    def test_grafik_cizgileri(self):
        self.ham(value="105"), self.ham(value='"110"'), self.ham(value="abc"), self.ham(op=">="), self.ham(field="rsi", value="70"), self.ham(value="120", active=0), self.ham(sym="EQ:ALRB", value="130")
        self.assertEqual([x["p"] for x in al.lines(S)], [105.0, 110.0])

    def test_kodu_degisen_hisse(self):
        cache.write("bist.renames", [{"old": "ALRESKI", "new": "ALRM", "d": 20261102}], "test")
        self.addCleanup(cache.drop, "bist.renames")
        self.ham(sym="EQ:ALRESKI", value="105", created=self.t.timestamp() - 30 * 86400)
        self.assertEqual(al.load()[0]["sym"], S)
        self.assertEqual([x["p"] for x in al.lines(S)], [105.0])

    def test_izleme_listesinde_isaret(self):
        """Okunamayan alarm izleme listesinde “alarm kurulu” diye görünmez."""
        udb.ex("INSERT INTO watch(name,ord,syms) VALUES('deneme',1,?)", S)
        self.addCleanup(udb.ex, "DELETE FROM watch WHERE name='deneme'")
        x = lambda: str(fn.run("MON", {})["blocks"])
        bos = x()
        self.ham(op=">=")
        self.assertEqual(x(), bos)
        al.create(S, "px", ">", 105)
        self.assertNotEqual(x(), bos)


if __name__ == "__main__":
    unittest.main()

"""Uydurma küçük bir piyasa ve sabitlenebilen bir saat.

Ekran testleri bununla çalışır: sayılar gerçek değildir ama birbiriyle tutarlıdır ve her çalıştırmada aynıdır.
Elle de kullanılabilir; klasörün adı bt-test- ile başlamalı, yoksa geçici bir klasör açılır:

    BT_DATA_DIR=/tmp/bt-test-ornek python3 -m tests.ornek kur 2026-12-24T19:30
    BT_DATA_DIR=/tmp/bt-test-ornek python3 -m tests.ornek gez 2026-12-24T19:30 [KOD…] [--sig: yalnız ilk açılışlar] [--tam: verisi eksik kalan ekran da sorundur]
    BT_DATA_DIR=/tmp/bt-test-ornek python3 -m tests.ornek sun 2026-12-24T19:30 --port 8799      (tarayıcıda aç)
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import sys
import time
from typing import Dict, List, Tuple

SON = dt.date(2026, 12, 24)                    # son bülten günü
GUN = 700                                      # kaç işlem günü
# kod, ad, sektör, pazar, tablo grubu, ilk fiyat, ödenmiş sermaye (milyon)
HISSELER = [("THYAO", "Türk Hava Yolları", "Ulaştırma", "Z", "XI_29", 210, 1380), ("GARAN", "Garanti Bankası", "Bankacılık", "Z", "UFRS", 90, 4200), ("AKBNK", "Akbank", "Bankacılık", "Z", "UFRS", 45, 5200),
            ("ANSGR", "Anadolu Sigorta", "Sigorta", "Z", "UFRS_K", 60, 500), ("ASELS", "Aselsan", "Teknoloji", "Z", "XI_29", 60, 4560), ("EREGL", "Ereğli Demir Çelik", "Metal ana", "Z", "XI_29", 24, 7000),
            ("KCHOL", "Koç Holding", "Holding ve yatırım", "Z", "XI_29", 170, 2536), ("TUPRS", "Tüpraş", "Kimya, petrol ve plastik", "Z", "XI_29", 150, 1927), ("BIMAS", "BİM Mağazalar", "Ticaret", "Z", "XI_29", 400, 600),
            ("SISE", "Şişecam", "Taş ve toprak", "Z", "XI_29", 45, 3063), ("EKGYO", "Emlak Konut GYO", "Gayrimenkul YO", "Z", "XI_29", 11, 3800), ("FENER", "Fenerbahçe Futbol", "Spor", "Z", "XI_29", 40, 98),
            ("YENIH", "Yeni Halka Arz", "Teknoloji", "A", "XI_29", 30, 100), ("ESKIH", "Eski Hisse", "Metal ana", "A", "XI_29", 5, 50)]
# piyasa geneli ekranlar en az 20-30 hisse ister: kod, ad, sektör; geri kalanı kurarken üretilir
OTEKILER = [[y.replace("_", " ") for y in x.split(":")] for x in """
    PGSUS:Pegasus:Ulaştırma ISCTR:İş_Bankası_(C):Bankacılık YKBNK:Yapı_Kredi_Bankası:Bankacılık VAKBN:Vakıfbank:Bankacılık SAHOL:Sabancı_Holding:Holding_ve_yatırım FROTO:Ford_Otosan:Metal_eşya_ve_makine
    TOASO:Tofaş_Fabrika:Metal_eşya_ve_makine ARCLK:Arçelik:Metal_eşya_ve_makine TCELL:Turkcell:İletişim TTKOM:Türk_Telekom:İletişim PETKM:Petkim:Kimya,_petrol_ve_plastik SASA:Sasa_Polyester:Kimya,_petrol_ve_plastik
    MGROS:Migros:Ticaret CCOLA:Coca-Cola_İçecek:Gıda_ve_içecek ULKER:Ülker_Bisküvi:Gıda_ve_içecek AEFES:Anadolu_Efes:Gıda_ve_içecek ENKAI:Enka_İnşaat:İnşaat KRDMD:Kardemir_(D):Metal_ana GUBRF:Gübre_Fabrikaları:Kimya,_petrol_ve_plastik
    ALARK:Alarko_Holding:Holding_ve_yatırım TKFEN:Tekfen_Holding:Holding_ve_yatırım TAVHL:TAV_Holding:Holding_ve_yatırım DOHOL:Doğan_Holding:Holding_ve_yatırım ODAS:Odaş_Elektrik:Elektrik AKSEN:Aksa_Enerji:Elektrik TSKB:TSKB:Bankacılık""".split()]
HISSELER += [(k, a, s, "Z", "UFRS" if s == "Bankacılık" else "XI_29", 15 + 11 * i % 180, 400 + 370 * i % 5000) for i, (k, a, s) in enumerate(OTEKILER)]
FIYATSIZ = "FIYSZ"
ENDEKSLER = [x.split(":") for x in ("XU100:BIST 100,XU030:BIST 30,XUTUM:BIST Tüm,XUSIN:BIST Sınai,XUMAL:BIST Mali,XUHIZ:BIST Hizmetler,XUTEK:BIST Teknoloji,XBANK:BIST Banka,XHOLD:BIST Holding ve Yatırım,XSGRT:BIST Sigorta,XGMYO:BIST Gayrimenkul Y.O.,XGIDA:BIST Gıda İçecek,"
             "XTCRT:BIST Ticaret,XKMYA:BIST Kimya Petrol Plastik,XMANA:BIST Metal Ana,XMESY:BIST Metal Eşya Makine,XTAST:BIST Taş Toprak,XELKT:BIST Elektrik,XULAS:BIST Ulaştırma,XILTM:BIST İletişim,XINSA:BIST İnşaat,XSPOR:BIST Spor").split(",")]
BILANCO_GUNU = {3: 40, 6: 45, 9: 40, 12: 65}


# --- saat ----------------------------------------------------------------------------------------------------------
def saat(an: str) -> None:
    """Programın gördüğü zamanı `an`a kurar (İstanbul saati, 2026-12-24T19:30). Zaman oradan akmaya devam eder."""
    from bt.core import cal
    asil, bas = time.time, time.time()
    t0 = dt.datetime.strptime(an, "%Y-%m-%dT%H:%M").replace(tzinfo=cal.TZ).timestamp()
    time.time = lambda: t0 + asil() - bas
    cal.now = lambda: dt.datetime.fromtimestamp(time.time(), cal.TZ)


def _sabit(an: str) -> None:
    """Her çalışan sürecin başında."""
    if an:
        saat(an)


def _gezgin(an: str) -> None:
    """Gezinin her çalışan süreci: hesap yavaş makinede de bitene kadar beklenir. Ayar burada verilir; yeni süreç ana süreçtekini görmez."""
    _sabit(an)
    from bt.fn import strateji
    strateji.SABIR = 60


# --- üretim --------------------------------------------------------------------------------------------------------
def _yol(r: random.Random, n: int, p0: float, yillik: float, oynaklik: float, piyasa: List[float] = None, beta: float = 1.0) -> List[float]:
    """Günlük kapanışlar: ortak piyasa hareketi + kendi hareketi."""
    out, p = [], p0
    for i in range(n):
        x = r.gauss(yillik / 250, oynaklik) + (beta * piyasa[i] if piyasa else 0)
        p *= math.exp(max(-0.098, min(0.095, x)))
        out.append(p)
    return out


def _mum(r: random.Random, c: List[float], oyn: float) -> List[Tuple[float, float, float, float]]:
    out, e = [], c[0]
    for x in c:
        o = e * math.exp(r.gauss(0, oyn / 3))
        out.append((o, max(o, x) * (1 + abs(r.gauss(0, oyn / 3))), min(o, x) * (1 - abs(r.gauss(0, oyn / 3))), x))
        e = x
    return out


def _tablo(r: random.Random, grp: str, olcek: float, ay: int, buyume: float) -> Dict[str, float]:
    """Yıl başından bugüne birikimli gelir ve dönem sonu bilanço. Ara toplamlar kalemlerin toplamıdır."""
    k, s = ay / 12, olcek * buyume
    j = lambda a: a * r.uniform(0.93, 1.07)
    if grp == "UFRS":
        v = {"3A": j(300) * k, "3B": -j(200) * k, "3CA": j(60) * k, "3CC": j(20) * k, "3CB": 1 * k, "3CD": j(15) * k, "3CF": -j(40) * k, "3CG": -j(70) * k, "3CJ": j(5) * k}
        v["3AA"], v["3BA"] = v["3A"] * 0.7, v["3B"] * 0.8
        v["3C"] = v["3A"] + v["3B"]
        v["3CE"] = v["3C"] + v["3CA"] + v["3CC"] + v["3CB"] + v["3CD"]
        v["3CH"] = v["3CE"] + v["3CF"] + v["3CG"]
        v["3CL"] = v["3CH"] + v["3CJ"]
        v["3CM"] = -0.24 * v["3CL"]
        v["3ZA"] = v["3Z"] = v["3CL"] + v["3CM"]
        v.update({"1A": j(300), "1AA": j(60), "1AE": j(120), "1AF": j(1400), "1AFD": j(35), "1AH": j(180), "1AT": j(90), "2A": j(1500), "2C": j(100), "2D": j(90), "2E": j(60), "2OA": 4200 / olcek * 1e6})
        v["1Z"] = sum(v[x] for x in ("1A", "1AA", "1AE", "1AF", "1AH", "1AT"))
        v["2O"] = v["1Z"] * 0.11
        v["2Z"] = v["1Z"]
    elif grp == "UFRS_K":
        v = {"3AA": j(80) * k, "3BA": -j(62) * k, "3BD": -j(20) * k, "3L": j(30) * k, "3M": -j(8) * k}
        v["3A"], v["3B"] = v["3AA"], v["3BA"] + v["3BD"]
        v["3C"] = v["3K"] = v["3A"] + v["3B"]
        v["3Z"] = v["3K"] + v["3L"] + v["3M"]
        v.update({"1A": j(30), "1B": j(50), "1C": j(25), "1Z": j(120), "2E": j(70), "2O": j(35), "2OA": 500e6 / olcek})
        v["2Z"] = v["1Z"]
    else:
        v = {"3C": j(100) * k, "4B": j(6) * k, "3DD": j(3) * k, "3DE": -j(3) * k, "3HA": j(2) * k, "3HB": j(3) * k, "3HC": -j(6) * k}
        v["3CA"] = -v["3C"] * r.uniform(0.72, 0.8)
        v["3D"] = v["3C"] + v["3CA"]
        v["3DA"], v["3DB"], v["3DC"] = -0.05 * v["3C"], -0.03 * v["3C"], -0.005 * v["3C"]
        v["3DF"] = v["3D"] + v["3DA"] + v["3DB"] + v["3DC"] + v["3DD"] + v["3DE"]
        v["3HACA"] = v["3DF"] + v["3HA"]
        v["3I"] = v["3HACA"] + v["3HB"] + v["3HC"]
        v["3IA"] = -0.25 * v["3I"]
        v["3L"] = v["3Z"] = v["3I"] + v["3IA"]
        v["4BC"], v["4BD"] = v["3C"] * 0.6, v["3C"] * 0.4
        v["4CA"], v["4CAB"], v["4CAF"], v["4CAI"] = v["3L"], v["4B"], -j(3) * k, -j(7) * k
        v["4C"] = v["4CA"] + v["4CAB"] + v["4CAF"]
        v["4CAK"], v["4CBB"], v["4CBE"] = v["4CAI"], -j(2) * k, -j(3) * k
        v.update({"1AA": j(18), "1AB": j(6), "1AC": j(14), "1AF": j(12), "1AH": j(5), "1BG": j(60), "1BH": j(6), "1BD": j(5), "2AA": j(14), "2AAGAA": j(13), "2AAGE": j(4), "2BA": j(20), "2BE": j(5), "2OA": 1.0})
        v["1A"], v["1AK"] = sum(v[x] for x in ("1AA", "1AB", "1AC", "1AF", "1AH")), sum(v[x] for x in ("1BG", "1BH", "1BD"))
        v["1BL"] = v["2ODB"] = v["1A"] + v["1AK"]
        v["2A"], v["2B"] = v["2AA"] + v["2AAGAA"] + v["2AAGE"], v["2BA"] + v["2BE"]
        v["2N"] = v["2O"] = v["1BL"] - v["2A"] - v["2B"]
        v["2OCF"], v["2OCE"] = v["3Z"], v["2O"] * 0.5
        v["4BE"] = -j(10)
    return {a: round(b * s, 0) for a, b in v.items()}


def kur(son: dt.date = SON) -> None:
    """Depoyu baştan doldurur. Veriyi yalnız kaynakların yazdığı tablolara koyar; gösterge fotoğrafını programın kendi işi çıkarır."""
    from bt.core import cal, db, tr
    from bt.core.db import mdb, udb
    from bt.jobs import derived
    from bt.model import ca, inst, market, series, surum
    from tests import ornek_dunya
    r = random.Random(20261224)
    db.init()
    inst.load_world()
    series.load()
    G = [d for d in cal.trading_days(tr.ymd(son - dt.timedelta(days=int(GUN * 1.5))), tr.ymd(son))][-GUN:]
    n, simdi = len(G), dt.datetime.combine(son, dt.time(18, 35), cal.TZ).timestamp()
    mdb.many("INSERT INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',?,?)", [(d, len(HISSELER), simdi) for d in G])
    cal.learn(G)

    # hisseler
    ilk = {"YENIH": n - 90}
    bit = {"ESKIH": n - 200}
    inst.upsert([{"kind": "EQ", "code": c, "name": ad, "ccy": "TRY", "grp": pz, "sector": sk, "first_d": G[ilk.get(c, 0)], "last_d": G[bit.get(c, n) - 1], "active": c not in bit,
                  "meta": {"oid": f"oid{i:029d}", "title": ad.upper() + " A.Ş.", "city": "İstanbul", "auditor": "ÖRNEK BAĞIMSIZ DENETİM A.Ş.", "link": f"{i}-{c.lower()}"}} for i, (c, ad, sk, pz, *_) in enumerate(HISSELER)]
                + [{"kind": "EQ", "code": FIYATSIZ, "name": "Fiyatsız Pay", "ccy": "TRY", "sector": "Spor"}]
                + [{"kind": "IDX", "code": c, "name": a, "ccy": "TRY", "grp": "Ana" if c in ("XU100", "XU030") else "Sektör"} for c, a in ENDEKSLER]
                + [{"kind": "ETF", "code": "GLDTR", "name": "Altın Borsa Yatırım Fonu", "ccy": "TRY", "grp": "BYF", "first_d": G[0], "last_d": G[-1]}]
                + [{"kind": "US", "code": c, "name": a, "ccy": "USD", "grp": "ABD hissesi"} for c, a in (("AAPL", "Apple"), ("NVDA", "NVIDIA"), ("MSFT", "Microsoft"))])
    piyasa = [r.gauss(0.0006, 0.012) for _ in range(n)]
    bars, bist, q, uye = [], [], [], []
    ham: Dict[str, List[float]] = {}
    for c, ad, sk, pz, grp, p0, cap in HISSELER:
        i, a, b = inst.iid("EQ:" + c), ilk.get(c, 0), bit.get(c, n)
        ys = _yol(r, b - a, p0, r.uniform(-0.05, 0.25), r.uniform(0.012, 0.022), piyasa[a:b], r.uniform(0.7, 1.3))
        if c == "EREGL":                                       # bölünme: %100 bedelsiz
            k = b - a - 150
            ys = ys[:k] + [x / 2 for x in ys[k:]]
        ham[c] = ys
        for d, (o, h, l, x), e in zip(G[a:b], _mum(r, ys, 0.015), [ys[0]] + ys[:-1]):
            adet = cap * 1e6 * 0.004 * r.uniform(0.4, 1.8)
            bars.append((i, d, round(o, 2), round(h, 2), round(l, 2), round(x, 2), adet, adet * x, 1))
            bist.append((i, d, round(e, 2), round((h + l + x) / 3, 3), int(adet / 900), adet * x * r.uniform(0, 0.2), adet * r.uniform(0, 0.2), adet * x * 0.02, adet * x * 0.05, None, None, "HOB" if cap > 1000 else "O"))
        if b == n:
            q.append(("EQ:" + c, round(ys[-1], 2), round(ys[-2], 2), dt.datetime.combine(son, dt.time(18, 10), cal.TZ).timestamp(), simdi, "İş Yatırım", 15,
                      json.dumps({"capital": cap * 1e6, "free_shares": cap * 1e6 * r.uniform(0.2, 0.6), "limit_up": round(ys[-1] * 1.1, 2), "limit_down": round(ys[-1] * 0.9, 2), "tick": 0.01})))
            uye += [("XUTUM", c)] + ([("XU100", c)] if c != "YENIH" else []) + ([("XU030", c)] if cap > 1500 else []) + ([("XBANK", c)] if grp == "UFRS" else []) + ([("XUSIN", c)] if sk in ("Metal ana", "Taş ve toprak", "Metal eşya ve makine", "Gıda ve içecek") else [])
    ix = _yol(r, n, 9000, 0, 0.0005, piyasa)
    for c, kat in ((c, {"XU100": 1, "XU030": 1.27, "XBANK": 1.5}.get(c, 1.2)) for c, _ in ENDEKSLER):
        i, ys = inst.iid("IDX:" + c), [x * kat * math.exp(r.gauss(0, 0.002)) for x in ix]
        bars += [(i, d, *m, 0, 9e10, 2) for d, m in zip(G, _mum(r, ys, 0.01))]
        q.append(("IDX:" + c, ys[-1], ys[-2], dt.datetime.combine(son, dt.time(18, 10), cal.TZ).timestamp(), simdi, "İş Yatırım", 15, "{}"))
    i, gl = inst.iid("ETF:GLDTR"), _yol(r, n, 40, 0.3, 0.01)
    bars += [(i, d, *m, 1e5, 5e6, 1) for d, m in zip(G, _mum(r, gl, 0.01))]
    q.append(("ETF:GLDTR", gl[-1], gl[-2], simdi, simdi, "İş Yatırım", 15, "{}"))

    # dünya: hafta içi her gün, kripto her gün
    D = [son - dt.timedelta(days=k) for k in range(900, -1, -1)]
    dov: Dict[str, Tuple[List[tuple], tuple]] = {}
    taban = {"USDTRY": 35, "EURTRY": 38, "EURUSD": 1.1, "GOLD": 2700, "BRENT": 75, "SPX": 6000, "BTCUSD": 90000}
    for s, kind, code, meta in mdb.tuples("SELECT sym,kind,code,meta FROM inst WHERE kind IN ('W','CMD','FX','RT','CRY','US') AND active=1"):
        gs = [d for d in D if kind == "CRY" or d.weekday() < 5]
        p0 = taban.get(code) or (r.uniform(2, 5) if kind == "RT" else r.uniform(0.5, 3) if kind == "FX" else r.uniform(20, 3000))
        ys = [max(0.05, x) for x in ([p0 + (k * 0.0004) + r.gauss(0, 0.05) for k in range(len(gs))] if kind == "RT" else _yol(r, len(gs), p0, 0.3 if code.endswith("TRY") else 0.05, 0.002 if kind == "FX" else 0.012))]
        i = inst.iid(s)
        yer = dov if kind == "FX" else {}
        yer[code] = ([(i, tr.ymd(d), *m, None, None, 3) for d, m in zip(gs, _mum(r, ys, 0.002 if kind in ("FX", "RT") else 0.01))],
                     (s, ys[-1], ys[-2], simdi, simdi, (json.loads(meta or "{}").get("src") or "CNBC").split(":")[0], 0, json.dumps({"ld": tr.ymd(gs[-1])})))
        if kind != "FX":
            bars += yer[code][0]
            q.append(yer[code][1])
    for b, k in ornek_dunya.kurlar(dov):
        bars += b
        q.append(k)
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", bars)
    mdb.many("INSERT INTO bist(inst,d,prev,vwap,trades,ss_val,ss_vol,open_val,close_val,block_val,ref,flags) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", bist)
    mdb.many("INSERT OR REPLACE INTO quotes(sym,px,prev,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,?)", q)
    mdb.many("INSERT INTO members(idx,code,d0) VALUES(?,?,?)", [(a, b, G[0]) for a, b in uye])

    # sermaye işlemleri
    v = [("EREGL", G[n - 150], "BEDELSIZ", {"bonus": 1.0, "cap0": 3500e6, "cap1": 7000e6}), ("YENIH", G[n - 90], "HALKA ARZ", {"price": 30.0, "cap0": 80e6, "cap1": 100e6})]
    for c in ("THYAO", "GARAN", "TUPRS", "EREGL", "KCHOL"):
        for g in range(n - 20 - 250 * 2, n, 250):
            v.append((c, G[g], "TEMETTU", {"cash": round(ham[c][g] * 0.03, 2), "cash_net": round(ham[c][g] * 0.03 * 0.85, 4)}))
    v.append(("GARAN", tr.ymd(son + dt.timedelta(days=11)), "TEMETTU", {"cash": 2.5, "cash_net": 2.125}))
    mdb.many("INSERT OR IGNORE INTO ca(code,d,typ,paid,bonus,cash,cash_net,price,cap0,cap1,descr,src) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
             [(c, d, t, x.get("paid"), x.get("bonus"), x.get("cash"), x.get("cash_net"), x.get("price"), x.get("cap0"), x.get("cap1"), "Uydurma kayıt", "örnek") for c, d, t, x in v])

    # mali tablolar: 14 çeyrek
    p = son.year * 100 + (son.month - 1) // 3 * 3 if son.month > 3 else (son.year - 1) * 100 + 12
    ps = []
    while len(ps) < 14:
        ps.append(p)
        p = p - 3 if p % 100 > 3 else (p // 100 - 1) * 100 + 12
    for c, ad, sk, pz, grp, p0, cap in HISSELER:
        olcek = cap * 1e6 * p0 * (0.01 if grp == "XI_29" else 0.004)
        for k, p in enumerate(ps if c not in bit else ps[4:]):
            t = _tablo(r, grp, olcek, p % 100, 1.35 ** (-k / 4))
            t["2OA"] = cap * 1e6 * (0.5 if c == "EREGL" and k > 3 else 1)
            mdb.ex("INSERT INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,?,?,?,?)", c, p, grp, len(t), json.dumps(t), simdi)
        mdb.ex("INSERT INTO fin_state(code,grp,last_try,last_ok,last_period,first_period) VALUES(?,?,?,?,?,?)", c, grp, simdi, simdi, ps[0], ps[-1])

    # KAP bildirimleri
    konu = [("ODA", "Özel Durum Açıklaması", "Yeni sözleşme imzalanması"), ("ODA", "Pay Alım Satım Bildirimi", "Pay satışı"), ("ODA", "Payların Geri Alınmasına İlişkin Bildirim", "Geri alım işlemleri"), ("FR", "Finansal Rapor", ""),
            ("DKB", "Pay Bazında Devre Kesici Bildirimi", "işlem sırasında devre kesici"), ("ODA", "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim", "Temettü"), ("ODA", "Yeni İş İlişkisi", "Sipariş alınması"), ("ODA", "Genel Kurul İşlemlerine İlişkin Bildirim", "Olağan genel kurul")]
    kap, ks = [], []
    for k in range(420):
        c, ad = HISSELER[k % 13][:2]
        sinif, baslik, ozet = konu[(k * 5 + k // 13) % len(konu)]
        g = G[n - 1 - k // 5]
        kap.append((1600000 - k, f"{tr.iso(g)} {9 + k % 11:02d}:{k % 60:02d}:00", g, ad.upper() + " A.Ş.", baslik, ozet, sinif, sinif, sinif, c, "", 0, 0, son.year if sinif == "FR" else None, "3" if sinif == "FR" else None, tr.fold(f"{ad} {baslik} {ozet} {c}")))
        ks.append((c, 1600000 - k))
    mdb.many("INSERT INTO kap(idx,ts,d,title,subject,summary,cls,typ,cat,codes,related,late,attach,year,period,fold) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", kap)
    mdb.many("INSERT INTO kap_sym(code,idx) VALUES(?,?)", ks)
    mdb.many("INSERT INTO kap_days(d,n,fetched) VALUES(?,5,?)", [(d, simdi) for d in G[-300:]])

    # yabancı payı, hedef fiyatlar
    yab, hedef = [], []
    for c, *_ in HISSELER[:13]:
        o = r.uniform(10, 60)
        for d in G[-260:]:
            o = max(1, min(95, o + r.gauss(0, 0.3)))
            yab.append((c, d, round(o, 4)))
        for k in range(0, 200, 25):
            x = ham[c][-1 - min(k, len(ham[c]) - 1)]
            hedef.append((c, G[n - 1 - k], r.choice(("AL", "TUT", "SAT")), round(x * r.uniform(0.95, 1.6), 2), 20.0, r.choice(("İş Yatırım", "Örnek Yatırım"))))
    mdb.many("INSERT INTO yab(code,d,ratio) VALUES(?,?,?)", yab)
    mdb.many("INSERT OR IGNORE INTO target(code,d,rec,px,upside,src) VALUES(?,?,?,?,?,?)", hedef)

    # makro seriler: türetilmişler program tarafından hesaplanır
    obs, kunye = [], []
    bilinen = {"TUFE": (900, 0.024), "TUFE2003": (900, 0.024), "UFE": (1500, 0.022), "TLREF": (36, 0), "POLITIKA": (36, 0), "USD.TCMB": (35, 0.02)}           # başlangıç ve aylık artış
    disari = [{"id": "FRED." + k, "name": k, "unit": "endeks", "freq": "A", "src": "fred:" + k, "grp": "FRED"} for k in ("CPILFESL", "ICSA", "DGS10")]
    for q0 in list(series.CAT.values()) + disari:
        s, birim, sik, kaynak = q0["id"], q0["unit"], q0["freq"], q0["src"]
        if kaynak.startswith("="):
            continue
        adim, adet = {"G": (1, 900), "I": (1, 900), "H": (7, 260), "A": (0, 130), "C": (0, 44), "Y": (0, 14)}.get(sik, (0, 130))
        yuzde = birim == "%"
        x, art = bilinen.get(s, (r.uniform(5, 45) if yuzde else r.uniform(80, 900), 0.012 if sik == "A" else 0.0005))
        seri = []
        for k in range(adet):
            if adim:
                g = son - dt.timedelta(days=adim * k)
                if sik in ("G", "I") and g.weekday() > 4:
                    continue
                d = tr.ymd(g)
            else:
                ay = son.year * 12 + son.month - 2 - k * {"A": 1, "C": 3, "Y": 12}.get(sik, 1)
                d = ay // 12 * 10000 + (ay % 12 + 1) * 100 + 1
            seri.append(d)
        for d in sorted(set(seri)):
            x = max(0.1, x + r.gauss(0, 0.6)) if yuzde else x * math.exp(r.gauss(art, 0.006))
            obs.append((s, d, round(x, 4)))
        kunye.append((s, q0["name"], birim, sik, kaynak, q0["grp"], obs[-1][1], simdi))
    mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", obs)
    mdb.many("INSERT OR REPLACE INTO series(id,name,unit,freq,src,grp,last_d,updated) VALUES(?,?,?,?,?,?,?,?)", kunye)

    _tahvil_vadeli_fon(G, ix, ham, gl, simdi)
    _fon_raporu(G, ham)

    _kisisel(G, ham, simdi)
    _onbellek(r, son, G, ix, ham)
    ornek_dunya.kur(son, simdi)
    mdb.ex("UPDATE kv SET fetched=?", simdi)
    inst.clear(), ca.clear(), market.clear()
    surum.refresh()

    class Is:
        step = staticmethod(lambda *a, **k: None)
        sleep = staticmethod(lambda *a, **k: None)
        stopping = staticmethod(lambda: False)
        again = staticmethod(lambda *a: None)
    derived.snapshot(Is)


def _tahvil_vadeli_fon(G: List[int], ix: List[float], ham: Dict[str, List[float]], gl: List[float], simdi: float) -> None:
    """VİOP, tahvil bülteni, Eurobond ve fonlar. Fiyatlar programın kendi formülleriyle üretilir: ekranlar geri çözünce verilen oynaklık, kupon ve getiri çıkmalı."""
    from bt.core import cache, cal, tr
    from bt.core.db import mdb
    from bt.model import bars, bonds, fund, inst, kupon as kp, stats
    r, n, son = random.Random(7), len(G), tr.to_date(G[-1])
    kalan = lambda d, e: (tr.to_date(e) - tr.to_date(d)).days
    ileri = lambda k: tr.ymd(son + dt.timedelta(days=k))
    dosya = lambda src, ds: mdb.many("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES(?,?,'ok',50,?)", [(src, d, simdi) for d in ds])

    # VİOP: üç vade, vadesi dolmuş ve esnek sözleşmeler; opsiyonlar gülümsemeli oynaklıkla, dolar opsiyonu 1.000 dolar başına
    vi: List[tuple] = []

    def yaz(d, kod, typ, cls, und, e, cp, st, s, adet, oi):
        s = round(s, 4 if s < 1000 else 2)
        vi.append((d, kod, typ, cls, und, e, cp, st, s, s) + ((s, s, s, s, s, adet * (st or s) * (1 if und.endswith("K") else 100), float(adet), 1 + adet // 10) if adet else (None,) * 5 + (0.0, 0.0, 0)) + (float(oi), 10.0))
    for g, d in enumerate(G[-70:]):
        i = n - 70 + g
        for und, cls, kod, p, adim, kat, oyn in (("D_XU030D", "BIST30", "XU030", ix[i] * 1.27, 250, 1, 0.28), ("D_USDTRY", "USDTRY", "USDTRY", 44.5 + g * 0.05, 1, 1000, 0.12),
                                                 ("THYAO", "THYAO", "THYAO", ham["THYAO"][i], 10, 1, 0.38), ("GARAN", "GARAN", "GARAN", ham["GARAN"][i], 0, 1, 0), ("D_XAUUSD", "XAUUSD", "XAUUSD", 2700 + g, 0, 1, 0)):
            pay, k = und == cls, 0
            for e in (G[-20], ileri(7), ileri(64), ileri(127)):
                t, ay = kalan(d, e) / 365, f"{e // 100 % 100:02d}{e // 10000 % 100:02d}"
                if t < 0:
                    continue
                f = p * (1.04 if und == "D_XAUUSD" else 1.36) ** t
                yaz(d, f"F_{kod}{ay}", "F", f"DE_{cls}_{'FPD' if pay else 'FUT'}", und, e, None, None, f, 5000 // (k + 1), 40000 // (k + 1))
                k += 1
                if not adim or e == G[-20] or t <= 0 or k > 3:
                    continue
                for j in range(-6, 7):
                    st = round(p / adim) * adim + j * adim
                    for cp in "CP":
                        ok = "K" if kat > 1 else ""
                        s = stats.black(cp, f, st, t, oyn * (1 + 0.01 * j * j), 0.32, fut=True)["px"] * kat
                        yaz(d, f"O_{kod}{ok}E{ay}{cp}{st * kat:.0f}" if ok else f"O_{kod}E{ay}{cp}{st:.2f}", "O", f"DE_{cls}{ok}_E{cp}{'P' if pay else 'O'}", und + ok, e, cp, float(st * kat), s, 60 if abs(j) < 3 else 0, 900 - 100 * abs(j))
        yaz(d, f"TM_F_USDTRY{ileri(40) % 100:02d}{ileri(40) // 100 % 100:02d}{ileri(40) // 10000 % 100:02d}", "F", "DE_USDTRY_FUT", "D_USDTRY", ileri(40), None, None, (44.5 + g * 0.05) * 1.36 ** (kalan(d, ileri(40)) / 365), 1, 36)
    mdb.many("INSERT OR REPLACE INTO viop VALUES(" + ",".join("?" * 20) + ")", vi)
    dosya("viop", G[-70:])
    inst.upsert([{"kind": "FUT", "code": x[1], "name": f"{x[4]} vadeli {tr.day(x[5])}", "grp": x[3], "ccy": "TRY", "last_d": x[5], "meta": {"und": x[4]}} for x in vi if x[0] == G[-1] and x[2] == "F"])

    # Tahvil bülteni: (ön ek, vade günü, son ek, para, kupon, nominal getiriden farkı ya da reel getiri; getirisi yoksa fiyat)
    kagit = [("TRB", 150, "T11", "TRY", 0, 0.0, None), ("TRB", 260, "T12", "TRY", 0, 0.2, None), ("TRD", 400, "T51", "TRY", 29.0, -0.8, None), ("TRD", 1240, "T52", "TRY", 27.0, -0.9, None), ("TRT", 290, "F21", "USD", 5.0, 4.6, None),
             ("TRT", 520, "T41", "TRY", 0, None, 100.6), ("TRT", 1200, "T42", "TRY", 0, None, 99.2), ("TRD", 220, "T61", "TRY", 0, None, 6200.0)] + [("TRT", k, "T31", "TRY", 3.0, x, None) for k, x in ((800, 6.6), (1860, 6.2), (3020, 5.6))]
    kagit += [("TRB", -15, "T13", "TRY", 0, 0.1, None), ("TRT", -9, "T19", "TRY", 34.0, 0.1, None)]             # vadesi dolmuş: portföyde itfa edilir
    kagit += [("TRT", int(365.25 * y) + a, f"T{10 + y}", "TRY", c, b, None) for y, c in ((1, 32.0), (2, 30.0), (3, 28.0), (5, 27.0), (7, 26.0), (9, 25.0)) for a, b in ((60, 0.1), (240, -0.1))]
    tt = []
    for g, d in enumerate(G[-70:]):
        for j, (on, k, ek, ccy, kupon, fark, px) in enumerate(kagit):
            m = ileri(k)
            isin, gun = f"{on}{m % 100:02d}{m // 100 % 100:02d}{m // 10000 % 100:02d}{ek}", kalan(d, m)
            t, y = gun / 365, None
            if gun <= 0:
                continue
            n, w = bonds._periods(gun)
            faiz = {"T41": 20 * w, "T42": 19 * w, "T61": None}.get(ek, kupon / 2 * w or None)
            sonraki = tr.ymd(tr.to_date(d) + dt.timedelta(days=gun - (n - 1) * bonds.PER)) if kupon or ek in ("T41", "T42", "T61") else None
            kat = round(kp.ref_index(d) / kp.ref_index(G[-200]), 5) if ek == "T31" else 1.0
            if px is None:
                y = round(fark if fark > 1 else 38 + 2 * t * math.exp(-t) - 0.5 * t + 0.6 * math.sin(g / 9) + fark, 3)
                px = round(bonds.tl_price(y, kupon, gun)[0], 3)
            tt.append((d, isin, isin + "_KESN_T1", "OPSN", ccy, gun, px, y, None if y is None else round(bonds.compound(y, gun, not kupon), 3), 4e7 * (1 + j % 5), 8, d, faiz, sonraki, kat))
            if j < 3:
                tt.append((d, isin, isin + "_KESS_T0", "OPSS", ccy, gun, px, y, None, 2e5, 3, d, faiz, sonraki, kat))
        for kod, y in (("TRFORNK12715", 43.0), ("TRFDENE32711", 44.5), ("TRSORNK12811", None)):
            tt.append((d, kod, kod + "_KESN_T1", "OPSN", "TRY", 90, 90.2 if y else 101.3, y, None, 3e6, 2, d, None, None, 1.0))
        for kod, pz, px, y in (("S", "GCREPO", 36.8, None), ("K", "GCREPS", 35.9, None), ("USDTRY_SWAP", "FX SWAP", 160.0, 37.2)):
            tt.append((d, kod, kod + "_T0-ON", pz, "TRY", 1, px, y, None, 9e9, None, d, None, None, None))
    mdb.many("INSERT OR REPLACE INTO ttb(d,isin,code,market,ccy,dtm,px,yld,cyld,val,trades,s,acc,kup,ratio) VALUES(" + ",".join("?" * 15) + ")", tt)
    dosya("ttb", G[-70:])
    bonds.register()

    # Eurobond: alış işlem gününe, satış iki iş günü sonrasına fiyatlanır
    eb = [("USD", 365 * k + 47 * k % 300, c) for k, c in enumerate((6.0, 5.125, 7.625, 9.375, 6.5, 9.125, 7.25, 7.125, 6.75, 6.8, 7.0, 8.0, 6.0, 5.75), 1)] + [("EUR", 365 * k + 31 * k % 200, c) for k, c in enumerate((4.375, 5.875, 5.2, 5.5, 6.0), 1)]
    for k in (0, 1, 2, 3, 4, 10, 21, 42, 63, 126, 189, 250, 500):
        d, v = G[-1 - k], []
        for j, (ccy, k_, c) in enumerate(eb):
            e, (frq, bs) = ileri(k_), bonds.eb_conv(ccy)
            y = (5.2 if ccy == "USD" else 3.6) + 0.85 * math.log1p(kalan(d, e) / 365) + 0.3 * math.sin(k / 9)
            ys = {"bid": round(y + 0.1, 2), "ask": round(y - 0.1, 2)}
            px = {q: round(stats.bond(bonds.eb_settle(d, q), tr.to_date(e), c, frq, y=ys[q], basis=bs)["dirty"], 6) for q in ys}
            v.append({"isin": f"US900123{chr(65 + j)}X{10 + j}" if ccy == "USD" else f"XS{2100000000 + j * 1234567}", "maturity": e, "dtm": float(kalan(d, e)), "ccy": ccy, "bid": px["bid"], "bid_yld": ys["bid"], "ask": px["ask"], "ask_yld": ys["ask"], "d": d})
        cache.write(f"eurobond:{d}", v, "Ziraat Bankası", tr.iso(d))
        if not k:
            inst.upsert([{"kind": "EUB", "code": x["isin"], "name": f"Hazine {x['ccy']} {tr.day(x['maturity'])}", "ccy": x["ccy"], "grp": "Eurobond", "last_d": x["maturity"]} for x in v])

    # Fonlar: 100 fonun 290 günlük fiyatı, payı, yatırımcısı ve dağılımı. TEFAS fiyatı bir gün geriden gelir. Aralarında durmuş, çökmüş, yeni ve listeden düşmüş olanlar var
    fund._tables()
    tur = [("YAT", "Hisse Senedi", {"hs": 88.0, "tr": 9.0, "vint": 3.0}), ("YAT", "Para Piyasası", {"tr": 40.0, "bpp": 15.0, "vmtl": 30.0, "ost": 15.0}), ("YAT", "Kıymetli Madenler", {"km": 80.0, "kmbyf": 20.0}),
           ("EMK", "OKS Standart Fon", {"dt": 60.0, "hs": 20.0, "tr": 20.0}), ("BYF", "Borsa Yatırım Fonu", {"km": 100.0})]
    D, liste, gunluk, dag, kunye = G[-290:], [], [], [], {}
    son_ay = [d for d, e in zip(D, D[1:]) if d // 100 != e // 100][-13:] + [D[-1]]
    for k in range(100):
        c, (t, kat, w) = "F" + chr(65 + k // 26) + chr(65 + k % 26), tur[k % 5]
        ad, ucret, p, pay, yat = f"Örnek Portföy {kat} Fonu {k + 1}", round(r.uniform(0.3, 3.5), 2), r.uniform(1, 40), r.uniform(1e6, 9e8), r.randint(40, 90000)
        yol = []
        for i, d in enumerate(D):
            j = len(G) - 290 + i
            h, a = math.log(ix[j - 1] / ix[j - 2]), math.log(gl[j - 1] / gl[j - 2])
            p *= math.exp({0: 0.9 * h + r.gauss(0.0004, 0.004), 1: 0.0014 - ucret / 25000, 2: 0.95 * a + r.gauss(0, 0.001), 3: 0.3 * h + 0.0009 + r.gauss(0, 0.001), 4: a}[k % 5] + (math.log(0.05) if k == 20 and i == 250 else 0))
            if not (k == 5 and i > 220):                       # FAF: alım satımı durmuş
                pay *= math.exp(r.gauss(0.0005, 0.004))
                yat = max(3, yat + r.randint(-9, 12))
            if k == 15 and i < 260 or k == 10 and i > 250:     # FAP yeni, FAK listeden düşmüş
                continue
            m = gl[j - 1] if k == 4 else p * 1.004 if t == "BYF" else None
            yol.append((c, d, m / 1.004 if k == 4 else p, round(pay), 0 if t == "BYF" else yat, round(m, 6) if m else None))
        gunluk += yol
        g = lambda q: (yol[-1][2] / yol[-1 - q][2] - 1) * 100 if len(yol) > q else None
        if k != 10:
            liste.append((c, ad, t, kat, 1 + k % 7, g(21), g(63), g(125), g(248), g(250), None, None, tr.fold(f"{c} {ad}"), simdi))
            kunye[c] = [ad, t, kat, "ORN", ucret, k % 9 != 0]
            dag += [(c, d, json.dumps({a: q for a, q in w.items()})) for d in son_ay]
    mdb.many("INSERT INTO funds(code,name,typ,cat,risk,r1m,r3m,r6m,ytd,r1y,r3y,r5y,fold,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", liste)
    mdb.many("INSERT OR REPLACE INTO fund_d(code,d,px,shares,inv,mkt) VALUES(?,?,?,?,?,?)", gunluk)
    mdb.many("INSERT OR REPLACE INTO fund_a(code,d,data) VALUES(?,?,?)", dag)
    cache.write("fon:kunye", kunye, "TEFAS", str(G[-1]))
    cache.write("fon:adlar", {"FAK": ["Örnek Portföy Kapanan Fon", "YAT"]}, "TEFAS", str(G[-1]))
    dosya("fon_gun", G[-1:]), dosya("fon_dagilim", son_ay)
    for t in ("YAT", "EMK", "BYF"):
        dosya("fon_son:" + t, G[-1:]), dosya("fon_ay:" + t, [d // 100 * 100 + 1 for d in son_ay[:-1]])
    inst.upsert([{"kind": "FON", "code": x[0], "name": x[1], "ccy": "TRY", "grp": x[3]} for x in liste])
    kim = {x[0]: inst.iid("FON:" + x[0]) for x in liste}                  # TEFAS'ın uzun geçmişi; borsa fonunda borsa kapanışıdır
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,c,src) VALUES(?,?,?,?)", [(kim[x[0]], x[1], x[5] or x[2], bars.SRC["tefas"]) for x in gunluk if x[0] in kim])
    for c in ("FAA", "FAE"):
        q = [x for x in gunluk if x[0] == c][-1]
        cache.write("fon:bilgi:" + c, {"code": c, "name": kunye[c][0], "px": q[2], "day": 0.4, "shares": q[3], "size": q[2] * q[3], "cat": kunye[c][2], "rank": 3, "rank_n": 20, "investors": q[4], "share": 0.4}, "TEFAS")
        cache.write("fon:kosul:" + c, {"isin": "TRYORNK00018", "open": "09:00", "close": "13:30", "min_buy": 1, "min_sell": 1, "buy_days": 1, "sell_days": 2, "entry_fee": None, "exit_fee": None, "risk": 6, "status": "TEFAS'ta işlem görüyor", "kap": None, "interest": None}, "TEFAS")
    fund.board(True)


def _fon_raporu(G: List[int], ham: Dict[str, List[float]]) -> None:
    """Hisse fonlarının son iki aydaki portföy raporları: ay içinde alınan, satılan, yeni giren ve çıkan hisseler; biri maliyet yazmıyor, birinin raporu okunamamış."""
    from bt.core import cache
    from bt.core.db import mdb
    from bt.model import tutan
    r, kod = random.Random(11), [c for c, ys in ham.items() if len(ys) == len(G)]
    aylar = sorted({d // 100 for d in G})[-3:-1]
    son = {ym: max(d for d in G if d // 100 == ym) for ym in aylar}
    for q, (f,) in enumerate(mdb.tuples("SELECT code FROM funds WHERE cat='Hisse Senedi' ORDER BY code")):
        sec = r.sample(kod[:45], 16)
        agir = [r.uniform(1, 9) for _ in sec]
        lot: Dict[str, float] = {}
        mal = {c: r.uniform(0.75, 1.25) * ham[c][G.index(son[aylar[0]])] for c in sec}
        for ym in aylar:
            j, x = G.index(son[ym]), mdb.tuples("SELECT px*shares FROM fund_d WHERE code=? AND d=?", f, son[ym])
            if not x:
                continue
            top = x[0][0]
            if not lot:
                lot = {c: float(round(0.88 * top * w / sum(agir[:15]) / ham[c][j])) for c, w in zip(sec[:15], agir)}
            else:                                              # ikinci ay: herkes biraz alıp satmış, biri çıkmış, biri girmiş
                lot = {c: float(round(v * r.uniform(0.8, 1.25))) for c, v in lot.items()}
                lot[sec[15]] = lot.pop(sec[0])
            H = {c: [v, None if q == 3 else round(mal[c], 6), ham[c][j], v * ham[c][j], 100 * v * ham[c][j] / top] for c, v in lot.items()}
            red = q == 5 and ym == aylar[-1]
            tutan.store(f, ym, {"idx": ym * 100 + q, "ts": ""}, {"state": "red" if red else "ok", "why": "Hisse tablosu okunamadı" if red else "", "d": son[ym], "total": top, "w": sum(h[4] for h in H.values()), "hs": 88.0, "H": H})
    cache.write("pdr:durum", {"ym": aylar[-1], "n": 17}, "KAP", str(aylar[-1]))


def _kisisel(G: List[int], ham: Dict[str, List[float]], simdi: float) -> None:
    """İki portföyde her işlem türünden, listelerde ve alarmlarda her türden en az bir satır. En sondaki işlem ve alarm, daha yeni bir sürümün yazdığı tanınmayan kayıtlardır."""
    from bt.core.db import mdb, udb
    from bt.model import bonds, inst, kupon as kp
    px = lambda s, g: round(mdb.val("SELECT c FROM bars WHERE inst=? AND d<=? ORDER BY d DESC LIMIT 1", inst.iid(s), G[g]), 4)
    vadeli, vpx = mdb.tuples("SELECT code,settle FROM viop WHERE d=? AND code LIKE 'F_THYAO%' ORDER BY expiry LIMIT 1 OFFSET 1", G[-30])[0]
    dolmus, dpx = mdb.tuples("SELECT code,settle FROM viop WHERE d=? AND code LIKE 'F_GARAN%' ORDER BY expiry LIMIT 1", G[-30])[0]          # vadesi G[-20]'de dolar, kapanışı girilmemiştir
    opsiyon, opx = mdb.tuples("SELECT code,settle FROM viop WHERE d=? AND code LIKE 'O_THYAO%' AND cp='C' AND vol>0 ORDER BY expiry DESC,settle LIMIT 1", G[-15])[0]
    kagit = lambda son, g: next(("BOND:" + i, round(kp.paper("BOND:" + i).full(G[g]), 3)) for i in mdb.col("SELECT isin FROM ttb WHERE d=? AND market='OPSN' AND isin LIKE ? ORDER BY isin", G[g], "TR%" + son))
    avro = next(x for x in bonds.eurobonds()[1] if x["ccy"] == "USD")
    udb.many("INSERT INTO pf(id,name,ccy,created) VALUES(?,?,'TRY',?)", [(1, "Örnek", simdi - 86400 * 400), (2, "Birikim", simdi - 86400 * 200)])
    tx = lambda pf, g, typ, sym=None, qty=None, p=None, ccy="TRY", fee=0, amt=None: (pf, G[g], typ, sym, qty, p, ccy, fee, amt, simdi)
    udb.many("INSERT INTO tx(pf,d,typ,sym,qty,px,ccy,fee,amt,created) VALUES(?,?,?,?,?,?,?,?,?,?)", [
        tx(1, -260, "PARA_GIR", amt=500000.0), tx(1, -255, "AL", "EQ:THYAO", 500, px("EQ:THYAO", -255), fee=25), tx(1, -250, "AL", "EQ:EREGL", 2000, px("EQ:EREGL", -250), fee=10), tx(1, -230, "AL", "EQ:ESKIH", 1000, px("EQ:ESKIH", -230)),
        tx(1, -200, "AL", "EQ:GARAN", 800, px("EQ:GARAN", -200), fee=15), tx(1, -180, "AL", "CMD:GRAMALTIN", 10, 2500.0), tx(1, -170, "AL", "FX:USDTRY", 1000, 40.0), tx(1, -160, "AL", "EQ:KCHOL", 100, px("EQ:KCHOL", -160)), tx(1, -150, "AL", "OZEL:EV", 1, 90000.0),
        tx(1, -140, "AL", "EQ:SISE", 200, px("EQ:SISE", -140)), tx(1, -120, "AL", "US:AAPL", 1, px("US:AAPL", -120) * 2, "USD"), tx(1, -110, "AL", "FON:FAA", 1000, px("FON:FAA", -110)), tx(1, -100, "VIRMAN_GIR", "EQ:TUPRS", 100, round(px("EQ:TUPRS", -100) * 0.8, 2)),
        tx(1, -90, "SAT", "EQ:KCHOL", 100, px("EQ:KCHOL", -90)), tx(1, -70, "BEDELLI", "EQ:SISE", 100, 1.0), tx(1, -68, "RUCHAN", "EQ:SISE", amt=250.0), tx(1, -60, "SAT", "EQ:THYAO", 200, px("EQ:THYAO", -60), fee=12), tx(1, -50, "VIRMAN_CIK", "EQ:TUPRS", 40),
        *(tx(1, -40, "AL", s, 10 if son == "T61" else 20000, p) for son in ("T19", "T31", "T41", "T13", "T61") for s, p in [kagit(son, -40)]), tx(1, -40, "AL", "EUB:" + avro["isin"], 1000, round(avro["px"], 2), "USD"), tx(1, -35, "FAIZ", amt=1200.0), tx(1, -30, "AL", "FUT:" + vadeli, 1, vpx), tx(1, -30, "SAT", "FUT:" + dolmus, 2, dpx), tx(1, -30, "MASRAF", amt=150.0), tx(1, -25, "PARA_CIK", amt=10000.0),
        tx(1, -18, "TEMETTU", "EQ:GARAN", amt=round(800 * ham["GARAN"][-20] * 0.03 * 0.85, 2)), tx(1, -15, "AL", "OPT:" + opsiyon, 1, opx), tx(1, -15, "BOLUNME", "US:AAPL", 2), tx(2, -140, "AL", "ETF:GLDTR", 100, px("ETF:GLDTR", -140)),
        tx(2, -100, "AL", "CRY:BTCUSD", 0.01, px("CRY:BTCUSD", -100), "USD"), tx(2, -100, "AL", "EQ:GARAN", 100, px("EQ:GARAN", -100)), tx(2, -80, "AL", "EQ:GARAN", 100, px("EQ:GARAN", -80)), tx(2, -10, "SAT", "EQ:GARAN", 150, px("EQ:GARAN", -10)),
        tx(1, -12, "NAKIT", "EQ:THYAO", amt=1000.0)])
    udb.many("INSERT INTO kv(k,v,at) VALUES(?,?,?)", [("pf.2", '{"m": "fifo", "div": false, "cash": "kapali"}', simdi), ("ozel.OZEL:EV", '{"name": "Ev", "ccy": "TRY"}', simdi), ("fiyat.OZEL:EV", json.dumps({str(G[-60]): 95000.0, str(G[-3]): 101000.0}), simdi)])
    udb.many("INSERT INTO watch(name,ord,syms) VALUES(?,?,?)", [("Örnek liste", 0, "EQ:THYAO,EQ:GARAN,IDX:XU100,FX:USDTRY"), ("Karma", 1, "EQ:YENIH,EQ:ESKIH,US:AAPL,CRY:BTCUSD,CMD:GRAMALTIN,FON:FAA,THYAO/XU100,EQ:YOKBU")])
    udb.many("INSERT INTO notes(sym,title,body,tags,created,updated) VALUES(?,?,?,?,?,?)", [("EQ:THYAO", "Örnek not", "Metin", "deneme", simdi, simdi), (None, "Genel", "Hisseye bağlı olmayan\niki satırlık not", "deneme,plan", simdi - 86400, simdi)])
    udb.many("INSERT INTO alerts(sym,field,op,value,note,active,repeat,created) VALUES(?,?,?,?,'',?,?,?)", [(s, f, o, json.dumps(v, ensure_ascii=False), a, t, simdi) for s, f, o, v, a, t in (
        ("EQ:THYAO", "px", ">", 9999.0, 1, 0), ("EQ:THYAO", "px", "<", 1.0, 0, 0), ("EQ:GARAN", "pct", "<", -3.0, 1, 1), ("EQ:EREGL", "rsi", "<", 30.0, 1, 0), ("EQ:TUPRS", "rvol", ">", 3.0, 1, 0), ("EQ:SISE", "zirve", ">", "", 1, 1), ("IDX:XU100", "x200", "~", "", 1, 0),
        ("EQ:KCHOL", "fk", "<", 5.0, 1, 0), ("EQ:AKBNK", "kap", "~", "temettü", 1, 1), ("EQ:ASELS", "bilanco", "~", "", 1, 1), ("EQ:BIMAS", "kosul", ">", "fk<15 & rsi<40", 1, 0), ("", "tarama", "~", "endeks=XU100 & rsi<30", 1, 1), ("THYAO/GARAN", "px", "<", 0.1, 1, 0), ("EQ:THYAO", "px", ">=", 1.0, 1, 0))])
    udb.many("INSERT INTO alert_log(alert,at,sym,msg,value,seen) VALUES(?,?,?,?,?,?)", [(3, simdi - 86400 * 3, "EQ:GARAN", "GARAN günlük değişim −%3,2", -3.2, 1), (9, simdi - 3600, "EQ:AKBNK", "AKBNK KAP: Kar Payı Dağıtım İşlemlerine İlişkin Bildirim", None, 0)])


def _onbellek(r: random.Random, son: dt.date, G: List[int], ix: List[float], ham: Dict[str, List[float]]) -> None:
    """Kaynaktan bir kerede gelip önbellekte duran veriler. Biçimleri kaynak adaptörlerinin döndürdüğünün aynısıdır."""
    from bt.core import cache, cal, tr
    from bt.sources import isy, news
    an = lambda d, s, dk=0: dt.datetime.combine(d, dt.time(s, dk), cal.TZ).timestamp()
    gun = lambda k: son + dt.timedelta(days=k)

    # gün içi: 09:55-18:10 arası, son nokta gün sonu kapanışı
    def gunici(d, son_px, adim):
        px, out = son_px * 0.99, []
        for k in range(0, 496, adim):
            px *= math.exp(r.gauss(0, 0.0008 * math.sqrt(adim)))
            out.append({"t": int(an(d, 9, 55)) + k * 60, "c": round(px, 2)})
        out[-1]["c"] = round(son_px, 2)
        return out
    for s, c in [("EQ:" + k, ham[k][-1]) for k in ("THYAO", "GARAN", "ASELS")] + [("IDX:XU100", ix[-1]), ("IDX:XU030", ix[-1] * 1.27)]:
        cache.write(f"gip:{s}:1:1", gunici(son, c, 1), "İş Yatırım")
        cache.write(f"gip:{s}:5:5", [x for g in G[-5:] for x in gunici(tr.to_date(g), c, 5)], "İş Yatırım")

    # CFTC pozisyonları: haftalık, üç yıl
    ad = ["EURO FX", "BRITISH POUND", "JAPANESE YEN", "SWISS FRANC", "USD INDEX", "MEXICAN PESO", "GOLD", "SILVER", "COPPER", "PLATINUM", "WTI", "NATGAS", "WHEAT", "CORN", "SOYBEANS", "COFFEE", "SUGAR", "COTTON", "SP500", "NASDAQ", "VIX", "UST10", "UST2", "BITCOIN"]
    sali = [tr.ymd(son - dt.timedelta(days=(son.weekday() - 1) % 7 + 7 * k)) for k in range(156)][::-1]
    v = {}
    for a in ad:
        net, z = 0.0, {"d": sali, **{k: [] for k in ("oi", "nc_long", "nc_short", "c_long", "c_short", "nr_long", "nr_short")}}
        for _ in sali:
            net = max(-0.3, min(0.3, net + r.gauss(0, 0.03)))
            for k, y in (("oi", 1), ("nc_long", 0.3 + net / 2), ("nc_short", 0.3 - net / 2), ("c_long", 0.55 - net / 2), ("c_short", 0.55 + net / 2), ("nr_long", 0.15), ("nr_short", 0.15)):
                z[k].append(int(400000 * y))
        v[a] = z
    cache.write("cot:all", v, "CFTC")

    # kripto toplamları
    cache.write("crypto:global", {"mcap": 1.8e12, "vol": 7.7e10, "dom": {"btc": 54.5, "eth": 10.4, "usdt": 9.2}, "chg": 0.77, "coins": 20000}, "CoinGecko")
    cache.write("crypto:top50", [{"id": f"para{k}", "sym": "BTC" if not k else f"P{k}", "name": "Bitcoin" if not k else f"Örnek Para {k}", "px": 50000 / (k + 1) ** 2, "mcap": 1e12 / (k + 1), "rank": k + 1, "vol": 1e10 / (k + 1), "h24": 51000 / (k + 1) ** 2, "l24": 49000 / (k + 1) ** 2,
                                  "supply": 2e7 * (k + 1), "max": None if k % 3 else 2.1e7 * (k + 1), "ath": 126000 / (k + 1) ** 2, "ath_pct": -60.0, "p1h": r.gauss(0, 1), "p24h": r.gauss(0, 4), "p7d": r.gauss(0, 9), "p30d": r.gauss(0, 20), "p1y": r.gauss(0, 60)} for k in range(50)], "CoinGecko")

    # halka arzlar, takvimler, haberler
    cache.write("ipos", [{"first": c + ".E", "code": c, "raw": c + ".E", "name": a.upper(), "d": d, "px": p} for c, a, d, p in [("YENIH", "Yeni Halka Arz", G[-90], 30.0)] + [(f"HA{k:03d}", f"Örnek Arz {k}", G[-1 - k * 9], 10.0 + k) for k in range(1, 60)]], "Borsa İstanbul")
    pzt = son - dt.timedelta(days=son.weekday())
    olay = [{"ts": an(pzt + dt.timedelta(days=k % 5), 10 + k % 9, 30), "ccy": c, "country": u, "title": t, "impact": e, "forecast": "0.4%", "previous": "0.3%", "actual": "0.5%" if k < 9 else ""} for k, (c, u, t, e) in enumerate([
        ("USD", "ABD", "Core CPI m/m", "High"), ("USD", "ABD", "Unemployment Claims", "Medium"), ("EUR", "Avro Bölgesi", "German Ifo Business Climate", "Medium"), ("GBP", "Birleşik Krallık", "GDP q/q", "High"), ("JPY", "Japonya", "BOJ Policy Rate", "High")] * 4)]
    for k in ("takvim", f"takvim:{tr.ymd(pzt)}"):
        cache.write(k, olay, "ForexFactory")
    cache.write("rip:" + str(son.year), [[f"{gun(k):%Y-%m-%d}T10:00", "TÜİK", a, b, "https://veriportali.tuik.gov.tr"] for k, a, b in [(-21, "Tüketici Fiyat Endeksi", "Kasım"), (-10, "İşgücü İstatistikleri", "Ekim"), (0, "Tüketici Güven Endeksi", "Aralık"), (5, "Dış Ticaret İstatistikleri", "Kasım")]], "Resmî İstatistik Programı")
    cache.write("tcmb:takvim", [[tr.ymd(gun(k)), a] for k, a in ((28, "Para Politikası Kurulu Toplantı Kararı"), (35, "Para Politikası Kurulu Toplantı Özeti"))], "TCMB")
    cache.write("anket:" + str(son.year), [[f"{gun(-13):%Y-%m-%d} 10:00", "bie_pkauo", "Aralık"]], "TCMB EVDS")
    basliklar = ["Merkez Bankası faiz kararını açıkladı", "THYAO yeni uçak siparişi verdi", "Altın haftayı yükselişle kapattı", "Borsa günü artıda tamamladı", "Enflasyon beklentileri geriledi", "Petrol fiyatları düştü", "Bankacılık sektörü kârı arttı", "Dolar yatay seyretti"]
    for i, k in enumerate(news.FEEDS):
        cache.write("news:" + k, [{"title": b if j % 3 else f"{b} ({i + 1})", "url": f"https://ornek.test/{k}/{j}", "ts": an(son, 18) - 3600 * (j * 3 + i % 3), "src": k, "name": news.FEEDS[k][0], "lang": "tr"} for j, b in enumerate(basliklar)], "Haber akışları")

    # IMF ve Dünya Bankası ülke verisi
    from bt.model import makro
    for g in [x[0] if isinstance(x, (tuple, list)) else x for x in getattr(makro, "IMF", {}) or []]:
        cache.write("imf:" + g, {u: {str(y): round(r.uniform(-3, 40), 1) for y in range(2005, son.year + 6)} for u in ("TUR", "USA", "DEU", "CHN", "JPN", "GBR", "FRA", "ITA", "IND", "BRA", "RUS", "KOR", "ZAF", "MEX", "POL", "ARG", "IDN", "SAU", "GRC", "BGR", "EGY", "HUN", "CZE", "ESP", "NLD", "CAN", "AUS")}, "IMF WEO")
    # ülke karşılaştırma: IMF'nin tahmin sınırı, merkez bankası faizleri, aylık enflasyon, Dünya Bankası göstergeleri. Kendi zarını atar, öteki örnek sayılar kaymasın
    from bt.model import ulke
    z, aylar = random.Random(11), [(k // 12) * 100 + k % 12 + 1 for k in range((son.year - 8) * 12, son.year * 12 + son.month - 1)]
    ks = [u for u, x in ulke.hepsi().items() if x.borsa] + ["EURO"]
    cache.write("ulke:weo", {"d": (son.year if son.month > 10 else son.year - 1) * 10000 + 1013, "n": len(ks), "son": {g: {u: son.year - (2 if g == "GGXWDG_NGDP" and u in ("ARG", "EGY") else 1) for u in ks} for g in makro.IMF if g != "PPPPC"}}, "IMF WEO")
    olcek = {"NGDPD": (30, 9000), "NGDPDPC": (900, 60000), "PPPPC": (3000, 90000), "LP": (2, 300)}
    for g in makro.IMF:                                       # borsası olan öteki ülkeler, bölge toplamları ve büyüklüklerin gerçeğe yakın ölçeği
        q, (a, b) = cache.read("imf:" + g)[0], olcek.get(g, (-3, 12))
        for u in ks + [k for k in makro.BOLGE if k != "EURO"]:
            t = z.uniform(a, b)
            if g in olcek or u not in q:
                q[u] = {str(y): round(t * 1.03 ** (y - son.year) if g in olcek else t + z.gauss(0, 2), 1) for y in range(2005, son.year + 6)}
        cache.write("imf:" + g, q, "IMF WEO")
    for k, n, a, b, u0 in (("ulke:faiz", 40, 0.0, 14.0, "ARG"), ("ulke:tufe", 44, -0.5, 9.0, "AUS")):         # biri faizsiz, biri aylık enflasyonsuz kalsın
        cache.write(k, {"n": n, "v": {u: [(m, round(max(-1.0, t + z.gauss(0, 0.4)), 2)) for m in aylar] for u in ks if u != u0 for t in (z.uniform(a, b),)}}, "TCMB EVDS")
    ix = {}
    for u, q in cache.read("ulke:tufe")[0]["v"].items():          # aynı enflasyonun endeksi: REEL ile WECO örnekte de tutsun
        w = ix[u] = [100 * (1 + q[0][1] / 1200) ** (i - 12) for i in range(12)]
        for _, x in q:
            w.append(w[-12] * (1 + x / 100))
    cache.write("ulke:endeks", {"n": len(ix), "v": {u: [((m // 100 - (i < 12)) * 100 + m % 100, round(x, 4)) for i, (m, x) in enumerate(zip(aylar[:12] + aylar, w))] for u, w in ix.items()}}, "TCMB EVDS")
    for g, (_, f, _d) in ulke.DB.items():
        cache.write("ulke:db:" + g, {"d": son.year * 10000 + 701, "n": len(ks), "v": {u: {str(y): round(t * z.uniform(0.95, 1.05), 2) for y in range(2004, son.year - z.choice((0, 0, 1, 5)))} for u in ks for t in (z.uniform(2e9, 6e11) if f == "big" else z.uniform(1, 90),)}}, "Dünya Bankası")
    cache.write("evds:katalog", [{"id": 100 + k, "parent": 1 + k // 4, "level": 2, "name": f"ÖRNEK KONU {k}", "groups": [{"code": f"bie_ornek{k}{j}", "name": f"Örnek grup {k}.{j}", "freq": "AYLIK", "src": "TCMB"} for j in range(4)]} for k in range(12)], "TCMB EVDS")

    # şirket kartı, bilanço bildirim süreleri
    for c in (FIYATSIZ, "ESKIH"):
        cache.write("card:" + c, {"v": isy.CARD_V, "code": c, "profile": {}, "est": [], "avg": {}, "weights": {}, "rec": {}, "years": [], "rev": [], "target": None}, "İş Yatırım", tr.iso(tr.ymd(son)))
    for c, a, sk, pz, grp, p0, cap in HISSELER:
        if c == "ESKIH":
            continue
        x, s = ham[c][-1], cap * p0 / 25
        cache.write("card:" + c, {"v": isy.CARD_V, "code": c, "profile": {"Ünvanı": a, "Kuruluş": "01.01.1980", "Faal Alanı": "Örnek faaliyet", "Adres": "İstanbul"},
                                  "est": [{"year": son.year + k, "actual": k < 0, "sales": s * 1.3 ** k, "net": s * 0.08 * 1.3 ** k, "ebitda": s * 0.15 * 1.3 ** k, "pe": 8 / 1.2 ** k, "ev_ebitda": 5 / 1.2 ** k, "ev_sales": 0.7, "pb": 0.9, "yield": 3.0, "dps": x * 0.03, "div": s * 0.02} for k in (2, 1, 0, -1)],
                                  "avg": {"pe": 7.0, "pe_prem": -12.0, "ev_ebitda": 5.0, "ev_ebitda_prem": 4.0, "pb": 1.0, "pb_prem": -9.0}, "weights": {"XU100": 2.0}, "rec": {"d": G[-10], "w1": {"rec": "AL", "px": round(x * 1.3, 2)}, "m1": {"rec": "AL", "px": round(x * 1.25, 2)}, "m3": {"rec": "TUT", "px": round(x * 1.1, 2)}},
                                  "years": [], "rev": [{"k": k, "year": son.year, "v": s * y, "d": G[-10], "w1": 0.0, "m1": s * y * 0.03, "m3": -s * y * 0.02} for k, y in (("net", 0.08), ("sales", 1), ("ebitda", 0.15))], "target": round(x * 1.3, 2)}, "İş Yatırım", tr.iso(tr.ymd(son)))

    # ortaklar, yönetim kurulları, iştirakler (KAP) ve genel kurullar
    kisi, tab = ["AYŞE ÖRNEK", "MEHMET DENEME", "ZEYNEP MİSAL", "ALİ NUMUNE", "ELİF TASLAK"], {"ortak": {}, "kurul": {}, "istirak": {}, "dolasim": {}, "konu": {}}
    for i, (c, a, *_, cap) in enumerate(HISSELER):
        k, pay = f"{i}-{c.lower()}", cap * 1e6
        tab["ortak"][k] = [["KOÇ HOLDİNG A.Ş." if c in ("TUPRS", "YKBNK", "FROTO", "ARCLK") else a.upper() + " VAKFI", pay * 0.45, 45.0, 45.0], ["Diğer", pay * 0.55, 55.0, 55.0]]
        tab["kurul"][k] = [[kisi[(i + j) % 5], "", "Yönetim Kurulu Başkanı" if not j else "Yönetim Kurulu Üyesi", "Ekonomist", 20200101 + j, int(j == 1), int(j == 2), 0.0, "Örnek Derneği Üyesi", ""] for j in range(3)]
        tab["istirak"][k] = [[a + " Hizmet A.Ş.", "Hizmet", 1e6, 1e6, "TRY", 100.0, "Bağlı Ortaklık"]]
        tab["dolasim"][k] = [[c, pay, pay * 0.45, pay * 0.55, 0.0, 0.0, pay * 0.5, 50.0]]
        tab["konu"][k] = "Örnek faaliyet"
    for k, v in tab.items():
        cache.write("kapo:" + k, v, "KAP", tr.iso(tr.ymd(son)))
    cache.write(f"gk:{son.year}", [{"code": c, "d": tr.ymd(gun(k)), "t": "10:00", "typ": "Olağan", "agenda": "Faaliyet raporu", "place": "İstanbul", "done": "Evet" if k < 0 else ""} for c, k in (("THYAO", -30), ("GARAN", 4))], "Borsa İstanbul")
    cache.write("ern:sure", [{"title": a.upper() + " A.Ş.", "term": "Yıllık", "d0": (son.year + 1) * 10000 + 101, "d1": (son.year + 1) * 10000 + 311, "year": son.year, "subject": "Finansal Rapor"} for _, a, *_ in HISSELER[:20]], "KAP")


def main(a: List[str]) -> int:
    an = a[1] if len(a) > 1 else ""
    if a[0] == "kur":
        kur(dt.date.fromisoformat(an[:10]) if an else SON)
        return 0
    _sabit(an)
    if a[0] == "sun":
        from bt.server.main import main as calistir
        return calistir(["--no-browser", "--offline"] + a[2:])
    from functools import partial
    from bt.fn import _gez
    return 1 if _gez.scan([x.upper() for x in a[2:] if not x.startswith("-")] or None, deep="--sig" not in a, full="--tam" in a, start=partial(_gezgin, an)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["kur"]))

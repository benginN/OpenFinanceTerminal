"""Örnek deponun yabancı şirketleri: yedi borsadan altmış hisse ve bir ABD fonu. ornek.kur çağırır.

Kodlar gerçek, sayıların hepsi uydurma ama birbirini tutar: piyasa değeri, çarpanlar, mali tablo ve temettü aynı şirketi anlatır. Göstergeleri, oranları ve
borsa genişliğini programın kendi işi çıkarır. Kendi zarını atar; örneğin öteki sayıları kaymaz.
Kurulduğu anda (24 Aralık 18.35) Asya kapanmış; Londra, Frankfurt ve New York'ta seans sürüyor. Kore ile Kuveyt'in fiyatı yalnız
Yahoo'dan gelir; Kuveyt'in endeksi de yoktur.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import zlib
from typing import Dict, List, Tuple
from unittest import mock

# borsa → kod:ad:sektör:kol:büyüklük (1–6, kaynak vermiyorsa 0). Asıl hissesi başka borsada olan, o borsadan sonra gelir
SIRKET = {k: [[y.replace("_", " ") for y in x.split(":")] for x in v.split()] for k, v in {
    "DE": """SAP.DE:SAP_SE:Teknoloji:Yazılım:6 DBK.DE:Deutsche_Bank_AG:Finans:Banka:5 ALV.DE:Allianz_SE:Finans:Sigorta:5 SIE.DE:Siemens_AG:Sanayi:Makine:6 DTE.DE:Deutsche_Telekom_AG:İletişim:Telekom:5 BAS.DE:BASF_SE:Malzeme:Kimya:5
             VOW3.DE:Volkswagen_AG:Döngüsel_tüketim:Otomobil:5 VOW.DE:Volkswagen_AG:Döngüsel_tüketim:Otomobil:5 IFX.DE:Infineon_Technologies_AG:Teknoloji:Yarı_iletken:5 HLT.DE:Halt_Muster_AG:Sanayi:Makine:4 KUC.DE:Kleine_Muster_AG:::1""",
    "JP": """7203.T:Toyota_Motor_Corp.:Döngüsel_tüketim:Otomobil:6 8306.T:Mitsubishi_UFJ_Financial_Group,_Inc.:Finans:Banka:6 6758.T:Sony_Group_Corp.:Döngüsel_tüketim:Dayanıklı_ev_eşyası:5 9984.T:SoftBank_Group_Corp.:İletişim:Telekom:6
             8035.T:Tokyo_Electron_Ltd.:Teknoloji:Yarı_iletken:5 7974.T:Nintendo_Co.:İletişim:Eğlence:5 4063.T:Shin-Etsu_Chemical:Malzeme:Kimya:5 8766.T:Tokio_Marine_Holdings,_Inc.:Finans:Sigorta:5 6501.T:Hitachi,_Ltd.:Sanayi:Holding:4 9999.T:Nodata_Holdings:Sanayi:Holding:3""",
    "GB": """SHEL.L:Shell_plc:Enerji:Petrol,_gaz_ve_yakıt:6 HSBA.L:HSBC_Holdings_Plc:Finans:Banka:6 AZN.L:AstraZeneca_PLC:Sağlık:İlaç:6 BP.L:BP_p.l.c.:Enerji:Petrol,_gaz_ve_yakıt:5 ULVR.L:Unilever_PLC:Temel_tüketim:Ev_bakım_ürünleri:5
             RIO.L:Rio_Tinto_plc:Malzeme:Maden_ve_metal:5 VOD.L:Vodafone_Group_plc:İletişim:Telekom:5 CPG.L:Compass_Group_PLC:Döngüsel_tüketim:Otel,_restoran_ve_eğlence:5 OLD.L:Old_Example_plc:Sanayi:Makine:3""",
    "HK": """0700.HK:Tencent_Holdings_Ltd.:İletişim:İnternet_hizmetleri:6 9988.HK:Alibaba_Group_Ltd.:Döngüsel_tüketim:Genel_ve_internet_perakendesi:6 0005.HK:HSBC_Holdings_Plc:Finans:Banka:6 1299.HK:AIA_Group_Ltd.:Finans:Sigorta:5
             0941.HK:China_Mobile_Limited:İletişim:Telekom:5 1810.HK:Xiaomi_Corp.:Teknoloji:Bilgisayar_ve_donanım:5 0388.HK:Hong_Kong_Exchanges_and_Clearing_Ltd.:Finans:Sermaye_piyasası:4""",
    "KR": """005930.KS:Samsung_Electronics_Co.:Teknoloji:Elektronik_bileşen:6 005935.KS:Samsung_Electronics_Co.:Teknoloji:Elektronik_bileşen:6 000660.KS:SK_hynix_Inc.:Teknoloji:Yarı_iletken:6 005380.KS:Hyundai_Motor_Company:Döngüsel_tüketim:Otomobil:5
             105560.KS:KB_Financial_Group_Inc.:Finans:Banka:5 035420.KS:NAVER_Corp.:İletişim:İnternet_hizmetleri:5 068270.KS:Celltrion,_Inc.:Sağlık:Biyoteknoloji:4 247540.KQ:Ecopro_BM_Co.,_Ltd.:Sanayi:Elektrikli_ekipman:3""",
    "KW": "KFH.KW:Kuwait_Finance_House_K.S.C.P.:Finans:Banka:0 NBK.KW:National_Bank_of_Kuwait_S.A.K.P.:Finans:Banka:0 ZAIN.KW:Mobile_Telecommunications_Company_K.S.C.P.:İletişim:Telekom:0",
    "US": """AAPL:Apple_Inc.:Teknoloji:Bilgisayar_ve_donanım:6 NVDA:NVIDIA_Corporation:Teknoloji:Yarı_iletken:6 MSFT:Microsoft_Corporation:Teknoloji:Yazılım:6 JPM:JP_Morgan_Chase_&_Co.:Finans:Banka:6 GOOGL:Alphabet_Inc._(A):İletişim:İnternet_hizmetleri:6
             GOOG:Alphabet_Inc._(C):İletişim:İnternet_hizmetleri:6 BRK.B:Berkshire_Hathaway_Inc.:Finans:Sigorta:6 XOM:ExxonMobil_Corporation:Enerji:Petrol,_gaz_ve_yakıt:6 KO:Coca-Cola_Company_(The):Temel_tüketim:İçecek:5 JNJ:Johnson_&_Johnson:Sağlık:İlaç:6
             TM:Toyota_Motor_Corporation:Döngüsel_tüketim:Otomobil:6 SAP:SAP_SE_ADR:Teknoloji:Yazılım:6 SMLX:Small_Example_Inc.:Sağlık:Biyoteknoloji:2"""}.items()}
YER = {x[0]: m for m, xs in SIRKET.items() for x in xs}
ASIL = {"TM": ("7203.T", 10), "SAP": ("SAP.DE", 1), "0005.HK": ("HSBA.L", 1), "GOOG": ("GOOGL", 0.99), "VOW.DE": ("VOW3.DE", 1.04), "005935.KS": ("005930.KS", 0.8)}         # aynı şirketin öteki kâğıdı → asıl hisse ve bir payının ona oranı
VERISIZ, DURMUS, ESKI = "9999.T", "HLT.DE", "OLD.L"              # iki kaynağın da tanımadığı; doksan seanstır işlem görmeyen; borsadan çıkmış
ZARAR, YALIN = ("SMLX", "9984.T"), ("KUC.DE", "SMLX")            # zarar edenler; kaynağın piyasa değerini bile vermedikleri
YAHOO, YILLIK = ("VOD.L",), ("CPG.L", "RIO.L", "BP.L", "NBK.KW")            # CNBC'nin tanımadığı; yalnız yıllık tablosu olanlar
PARA = {"0700.HK": "CNY", "SHEL.L": "USD", "HSBA.L": "USD"}      # tablosunu hissesinden başka parayla yayımlayanlar
YIL = {"AAPL": 9, "7203.T": 3, "6758.T": 3, "CPG.L": 9}          # hesap yılı aralıkta bitmeyenler
FIYAT, KUSUR = {"JP": 3000, "KR": 90000, "KW": 0.8, "HK": 90, "GB": 20}, {"JP": 1, "KR": 0, "KW": 3}                      # fiyatların büyüklüğü ve ondalığı
# Dolar paritelerinin başlangıç düzeyi: yuvarlak ve yaklaşık sayılar
KUR = {a: float(b) for a, _, b in (x.partition("=") for x in """EURUSD=1.1 GBPUSD=1.28 AUDUSD=0.66 NZDUSD=0.61 USDJPY=150 USDCHF=0.88 USDCAD=1.36 USDCNY=7.2 USDCNH=7.2 USDINR=83 USDBRL=5.4 USDMXN=18 USDZAR=18 USDRUB=90 USDPLN=4 USDHUF=360
    USDRON=4.6 USDCZK=23 USDKRW=1370 USDIDR=15800 USDTHB=35 USDSGD=1.34 USDHKD=7.8 USDILS=3.7 USDEGP=48 USDUAH=41 USDKZT=470 USDAZN=1.7 USDGEL=2.7 USDSAR=3.75 USDAED=3.67 USDQAR=3.64 USDKWD=0.31 USDSEK=10.5 USDNOK=10.8 USDDKK=6.9 USDISK=138
    USDMYR=4.5 USDPHP=57 USDTWD=32 USDVND=25000 USDCOP=4100 USDCLP=930 USDARS=950 DXY=105""".split())}
BOLUNME = {"NVDA": (150, 10.0), "8035.T": (200, 3.0)}            # kaç seans önce, oran
DOLAR = {6: 4e11, 5: 6e10, 4: 6e9, 3: 1e9, 2: 1.5e8, 1: 3e7, 0: 5e9}


def _tablo(r: random.Random, kol: str, gelir: float, marj: float, pay: float, para: str, ay: int, ceyrek: bool) -> Tuple[Dict[str, List[tuple]], Dict[str, float]]:
    """yahoo.statements biçiminde dört yıl, altı çeyrek, son 12 ay; yanında bugünün kalemleri. Son 12 ayın geliri tam `gelir`dir, ara toplamlar kalemlerin toplamıdır."""
    from bt.model import wfin
    ds = [y * 10000 + a * 100 + (31 if a in (3, 12) else 30) for y in range(2021, 2027) for a in (3, 6, 9, 12)][3:23]          # 31.12.2021 – 30.09.2026
    g = [1.02 ** k * math.exp(r.gauss(0, 0.02)) for k in range(20)]
    akis: List[Dict[str, float]] = []
    stok: List[Dict[str, float]] = []
    for x in (q * gelir / sum(g[-4:]) for q in g):
        net, a = x * (marj + r.gauss(0, 0.01)), 4 * x
        pbt, art = net / 0.78 if net > 0 else net, max(net, 0)
        v = {"rev": x, "pbt": pbt, "tax": pbt - net, "net": net, "norm": net * 1.01, "cfo": net + 0.06 * x, "sbc": 0.01 * x, "capex": -0.06 * x, "acq": -0.01 * x, "cfi": -0.07 * x, "divp": -0.35 * art, "buyback": -0.1 * art, "cff": -0.45 * art}
        if kol == "Banka":
            v.update({"nii": 0.6 * x, "nonii": 0.4 * x, "intinc": 1.5 * x, "intexp": 0.9 * x, "prov": 0.08 * x})
            s = {"assets": 26, "cash": 2, "loans": 13, "deposits": 18, "liab": 23.9, "debt": 2, "eq": 2.1, "tbv": 1.95}
        elif kol == "Sigorta":
            v.update({"prem": 0.82 * x, "claims": 0.6 * x, "intexp": 0.01 * x})
            s = {"assets": 5, "cash": 0.2, "invest": 3.5, "liab": 4.2, "debt": 0.3, "eq": 0.8, "tbv": 0.65}
        else:
            op = pbt + 0.007 * x
            v.update({"cogs": 0.8 * x - op, "gross": op + 0.2 * x, "sga": 0.14 * x, "rd": 0.06 * x, "opex": 0.2 * x, "op": op, "ebit": op, "dep": 0.05 * x, "intexp": 0.01 * x, "intinc": 0.003 * x})
            s = {"assets": 1.5, "ca": 0.6, "cash": 0.1, "cashst": 0.16, "rec": 0.14, "inv": 0.1, "ppe": 0.4, "goodwill": 0.2, "intang": 0.1, "liab": 0.85, "cl": 0.38, "pay": 0.1, "debtst": 0.08, "debtlt": 0.3, "debt": 0.38, "minor": 0.01, "eq": 0.64, "re": 0.5, "tbv": 0.34}
        akis.append(v)
        stok.append(dict({k: z * a for k, z in s.items()}, n=pay))
    out: Dict[str, List[tuple]] = {}
    for k, ad in wfin.SRC.items():
        q = akis if k in akis[0] else stok
        if k not in q[0]:
            continue
        yil = lambda i: sum(q[j][k] for j in range(i - 3, i + 1)) if q is akis else q[i][k]
        p = "" if k == "n" else para
        out["annual" + ad[0]] = [(ds[i], yil(i), p) for i in range(3, 20) if ds[i] // 100 % 100 == ay]
        if ceyrek:
            out["quarterly" + ad[0]] = [(ds[i], q[i][k], p) for i in range(14, 20)]
            if q is akis:
                out["trailing" + ad[0]] = [(ds[-1], yil(19), p)]
    return out, dict(stok[-1], **{k: sum(x[k] for x in akis[-4:]) for k in akis[0]})


class _Kur:
    def __init__(self, son: dt.date, simdi: float):
        self.r, self.son, self.simdi = random.Random(11), son, simdi
        self.gun = [son - dt.timedelta(days=k) for k in range(900, -1, -1)]
        self.ortak = [self.r.gauss(0.0003, 0.008) for _ in self.gun]          # dünyanın ortak hareketi
        self.yol: Dict[str, Dict[int, float]] = {}                            # kod → gün → kapanış
        self.pay: Dict[str, float] = {}
        self.tab: Dict[str, Tuple[dict, Dict[str, float], str]] = {}          # kod → tablo, bugünün kalemleri, parası
        self.ham: Dict[str, dict] = {}                                        # Yahoo kodu → tablo

    def dizin(self) -> None:
        from bt.model import borsa, inst, yurtdisi
        rows = []
        for m, xs in SIRKET.items():
            for c, ad, sk, kol, sz in xs:
                a = ASIL.get(c, (c, 1))[0]
                a = c if YER[a] == m else a
                meta = {"exch": "NASDAQ" if m == "US" else "", "ind": kol, "sz": int(sz), "ctry": borsa.need(YER[a]).home[0], "dup": int(a != c), "home": _sym(a) if a != c else ""}
                rows.append({"kind": _sym(c).partition(":")[0], "code": c, "name": ad, "ccy": _para(c), "grp": yurtdisi._grp(m)[1], "sector": sk or None, "isin": f"XX{zlib.crc32(a.encode()):010d}", "active": c != ESKI, "meta": {k: v for k, v in meta.items() if v}})
        inst.upsert(rows + [{"kind": "US", "code": "VOO", "name": "Vanguard S&P 500 ETF", "ccy": "USD", "grp": "ABD fonu", "meta": {"exch": "NYSE Arca"}}])

    def fiyat(self, m: str, c: str, uzun: bool) -> Dict[int, float]:
        """Kapanışları üretir ve mumlarını yazar. ornek.py'nin çizdiği üç hissenin mumları olduğu gibi kalır."""
        from bt.core import tr
        from bt.core.db import mdb
        from bt.model import bars, borsa, inst
        from tests.ornek import _mum, _yol
        b, r = borsa.need(m), self.r
        i, son = inst.iid(_sym(c)), borsa.last_day(b)
        gs = [(tr.ymd(d), x) for d, x in zip(self.gun, self.ortak) if d.weekday() in b.days and tr.ymd(d) <= son]
        mdb.ex("DELETE FROM bars WHERE inst=? AND d>?", i, son)              # New York'ta seans sürüyor: bugünün mumu yoktur
        var = dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d<=? ORDER BY d", i, son))
        if c in ASIL:
            a, oran = ASIL[c]
            k, x, ys = oran * _fx(_para(a), _para(c)), 0.0, []
            for d, _ in gs:
                x = self.yol[a].get(d, x)
                ys.append(x * k * math.exp(r.gauss(0, 0.002)))
        else:
            ys = _yol(r, len(gs), FIYAT.get(m, 120) * r.uniform(0.3, 2), r.uniform(-0.1, 0.3), 0.014, [x for _, x in gs], r.uniform(0.6, 1.4))
        by = var or {d: round(y, KUSUR.get(m, 2)) for (d, _), y in zip(gs, ys)}
        ds = sorted(by)[:{DURMUS: -90, ESKI: -300}.get(c)]
        if not var:
            g = ds if uzun else ds[-270:]
            mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,src) VALUES(?,?,?,?,?,?,?,?)", [(i, d, *x, round(1e6 * r.uniform(0.4, 1.8)), bars.SRC["yahoo"]) for d, x in zip(g, _mum(r, [by[d] for d in g], 0.012))])
        _iz("hist:" + _sym(c), self.simdi)
        self.yol[c] = {d: by[d] for d in ds}
        return self.yol[c]

    def temel(self, m: str, c: str, kol: str, sz: int, px: float) -> Dict[str, float]:
        """Pay sayısı ve mali tablo; dönen: bugünün kalemleri, hissenin parasıyla. Aynı şirketin öteki kâğıdı asıl hissenin tablosunu taşır."""
        from bt.model import borsa, yurtdisi
        r, a = self.r, ASIL.get(c, (c, 1))[0]
        if a == c:
            self.pay[c] = round(DOLAR[sz] * r.uniform(0.6, 1.6) * _fx("USD", _para(c)) / px)
            marj, fk = (-0.08, -6.0) if c in ZARAR else (0.3, r.uniform(6, 13)) if kol == "Banka" else (0.09, r.uniform(8, 14)) if kol == "Sigorta" else (r.uniform(0.06, 0.3), r.uniform(9, 34))
            para = PARA.get(c, _para(c))
            self.tab[c] = (*_tablo(r, kol, self.pay[c] * px / (fk * marj) * _fx(_para(c), para), marj, self.pay[c], para, YIL.get(c, 12), c not in YILLIK), para)
        else:
            self.pay[c], self.tab[c] = self.pay[a] / (ASIL[c][1] if YER[a] != m else 1), self.tab[a]          # aynı borsadaki ikinci sınıfta kaynak şirketin bütün paylarını yazar
        self.ham[yurtdisi.symbols(borsa.need(m), c)[1]] = self.tab[c][0]
        return {k: v * _fx(self.tab[c][2], _para(c)) for k, v in self.tab[c][1].items() if k != "n"}

    def kotasyon(self, m: str, c: str, t: Dict[str, float]) -> None:
        """Seans sürüyorsa bugünün son fiyatı, kapanmışsa son kapanış. t boşsa kaynak temel veri vermemiştir."""
        from bt.core import tr
        from bt.core.db import mdb
        from bt.model import borsa, quotes, yurtdisi
        b, r, by, n = borsa.need(m), self.r, self.yol[c], self.pay[c]
        ds = sorted(by)
        ld, px, prev = ds[-1], by[ds[-1]], by[ds[-2]]
        ts = borsa.sessions(b, tr.to_date(ld))[-1][1].timestamp()
        if borsa.state(b)[0] == borsa.ACIK and c != DURMUS:
            ld, px, prev, ts = tr.ymd(self.son), round(px * math.exp(r.gauss(0.002, 0.012)), KUSUR.get(m, 2)), px, self.simdi - 900
        ort = 0.002 * n * (0.3 if c in ASIL else 1)
        q = dict.fromkeys(yurtdisi.KEEP + ("vol",))
        q.update(px=px, prev=prev, o=prev, h=max(px, prev) * 1.004, l=min(px, prev) * 0.996, ts=ts, delay=0 if m == "US" else 15, ld=ld, vol=round(ort * r.uniform(0.4, 1.8)), avg_vol=round(ort), y_high=max(by[d] for d in ds[-252:]), y_low=min(by[d] for d in ds[-252:]))
        if t:
            cap, eps, div = px * n, t["net"] / n, -t["divp"] / n
            q.update(mcap=cap, shares=n, eps=eps, pe=px / eps, beta=round(r.uniform(0.5, 1.6), 2), div=div or None, dy=div / px * 100 or None, rev=t["rev"], margin=t["net"] / t["rev"] * 100, roe=t["net"] / t["eq"] * 100, de=t["debt"] / t["eq"] * 100, psr=cap / t["rev"],
                     ev=cap + t["debt"] - t.get("cashst", t["cash"]), fpe=px / eps * 0.9 if m == "US" and eps > 0 else None, feps=eps / 0.9 if m == "US" and eps > 0 else None)
            if "gross" in t:
                q.update(gross=t["gross"] / t["rev"] * 100, ebitda=t["op"] + t["dep"])
        if c in YAHOO or not b.cnbc:
            mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,prev,vol,val,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,'Yahoo',15,?)", _sym(c), px, prev, q["vol"], q["vol"] * px, ts, self.simdi, json.dumps({"ld": ld, "avg_vol": q["avg_vol"], "av_d": ld}))
        else:
            quotes._put([yurtdisi.row(_sym(c), q, self.simdi)])
        if c == "AAPL":
            self.gunici(b, c, px, prev, ld)

    def gunici(self, b, c: str, px: float, prev: float, ld: int) -> None:
        """Son seansın dakikaları, seans öncesi ve kapanış sonrasıyla."""
        from bt.core import cache, tr
        from bt.model import borsa
        g = tr.to_date(ld)
        (on, son), (ilk, bit) = (tuple(int(t.timestamp()) for t in x) for x in (borsa.sessions(b, g)[0], borsa.extended(b, g)))
        bit, v = min(bit, int(self.simdi)), []
        for t in range(ilk, bit, 60):
            x, s = prev + (px - prev) * (t - ilk) / (bit - ilk), 1 if t < on else 2 if t >= son else 0
            v.append(dict({"t": t, "o": x, "h": x * 1.0005, "l": x * 0.9995, "c": x, "v": None if s else 1000.0}, **({"s": s} if s else {})))
        cache.write(f"gip:y:{_sym(c)}:1:1:sd", {"src": "Yahoo Finance", "v": v}, "Yahoo Finance")

    def olay(self, m: str, c: str, temettu: float) -> None:
        """Üç yılın temettüleri ve bölünme."""
        from bt.core.db import mdb
        from bt.model import inst
        ds, kere = sorted(self.yol[c]), {"US": 4, "DE": 1, "KW": 1}.get(m, 2)
        v = [(ds[-20 - 250 * j // kere], "T", round(temettu / kere * 0.95 ** (j // kere), 6)) for j in range(3 * kere) if temettu > 0 and len(ds) > 20 + 250 * j // kere]
        if c in BOLUNME:
            v.append((ds[-BOLUNME[c][0]], "B", BOLUNME[c][1]))
        mdb.many("INSERT OR REPLACE INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", [(inst.iid(_sym(c)), *x) for x in v])

    def hisse(self, m: str, n: int, c: str, ad: str, kol: str, sz: int) -> None:
        from bt.core.db import mdb
        from bt.model import borsa, inst, wfin, yurtdisi
        r, b = inst.need(_sym(c)), borsa.need(m)
        if c == VERISIZ:
            mdb.ex("INSERT INTO wser(inst,m,at,cn,yh,tried) VALUES(?,?,?,0,0,?)", r["id"], m, self.simdi, self.simdi)
            mdb.ex("INSERT INTO wfin(inst,at,err) VALUES(?,?,'yok')", r["id"], self.simdi)
            return _iz("hist:" + r["sym"], self.simdi)
        by = self.fiyat(m, c, n < 2 or m == "US")
        if c == ESKI:
            return
        ds = sorted(by)[-270:]
        mdb.ex("INSERT INTO wser(inst,m,d,c,at,cn,yh) VALUES(?,?,?,?,?,?,1)", r["id"], m, *yurtdisi._pack(ds, [by[d] for d in ds]), self.simdi, 0 if c in YAHOO or not b.cnbc else 1)
        t = self.temel(m, c, kol, sz, by[ds[-1]])
        self.kotasyon(m, c, {} if c in YALIN else t)
        wfin.fetch(r)
        if n % 3 != 2:
            tanit = {"s": f"{ad} is described here with invented words. The sample data says nothing about the real company.", "w": "https://ornek.test", "c": "Example City", "u": b.home[0]}
            mdb.ex("INSERT INTO wprof(inst,data) VALUES(?,?)", r["id"], zlib.compress(json.dumps(tanit).encode(), 9))
        self.olay(m, c, -t["divp"] / self.pay[c])

    def fon(self) -> None:
        self.fiyat("US", "VOO", True)
        self.pay["VOO"] = 1e9
        self.kotasyon("US", "VOO", {})
        self.olay("US", "VOO", self.yol["VOO"][max(self.yol["VOO"])] * 0.012)

    def endeks(self) -> None:
        """Üç dünya endeksinin üye listesi, örnek hisselerden: katkı ekranı ile “Evren” ve “Endeks” seçenekleri bunlarla açılır."""
        from bt.core import cache
        for ix, m, at in (("SP500", "US", 20261201), ("DAX", "DE", 20261110), ("NIKKEI225", "JP", 20250601)):          # sonuncunun listesi eski: ekran bunu söyler
            ss = [_sym(c) for c in (x[0] for x in SIRKET[m]) if c not in ("TM", "SAP", "SMLX", "KUC.DE", VERISIZ)]
            w = {x: 30.0 - 4 * k for k, x in enumerate(ss[:5])} if ix == "DAX" else {}
            cache.write("uye:" + ix, {"s": ss, "w": w, "won": at if w else 0, "on": at, "miss": [], "n": len(ss), "lang": "en", "title": "Örnek", "rev": 1, "at": at}, src="Vikipedi", as_of=str(at))

    def kisisel(self) -> None:
        """Dolarla tutulan üçüncü portföy, bir izleme listesi, alarmlar. Bölünmeden önce alınan, işlemi durmuş, borsadan çıkmış ve fiyatı hiç bilinmeyen hisse de var."""
        from bt.core.db import udb

        def tx(typ: str, c: str, k: int, qty: float = None, kat: float = 1, amt: float = None) -> tuple:
            d, p = list(self.yol[c].items())[-k]
            return 3, d, typ, _sym(c), qty, None if amt else round(p * kat, 4), _para(c), 0, amt, self.simdi
        udb.ex("INSERT INTO pf(id,name,ccy,created) VALUES(3,'Dünya','USD',?)", self.simdi - 86400 * 300)
        udb.many("INSERT INTO tx(pf,d,typ,sym,qty,px,ccy,fee,amt,created) VALUES(?,?,?,?,?,?,?,?,?,?)", [
            tx("AL", "SAP.DE", 200, 20), tx("AL", "8035.T", 240, 100, 3), tx("AL", "7203.T", 150, 300), tx("AL", "CPG.L", 120, 100), tx("AL", "GOOGL", 90, 10), tx("AL", DURMUS, 100, 30), tx("AL", ESKI, 60, 40), tx("AL", "VOO", 180, 5),
            tx("SAT", "SAP.DE", 40, 5), tx("TEMETTU", "SAP.DE", 20, amt=60.0), (3, list(self.yol["7203.T"])[-30], "AL", _sym(VERISIZ), 100, 850.0, "JPY", 0, None, self.simdi)])
        udb.ex("INSERT INTO watch(name,ord,syms) VALUES('Dünya',2,?)", ",".join([_sym(c) for c in ("SAP.DE", "7203.T", "MSFT", "CPG.L", "VOO", DURMUS, VERISIZ, ESKI)] + ["INT:SAP.DE/W:DAX"]))
        udb.many("INSERT INTO alerts(sym,field,op,value,note,active,repeat,created) VALUES(?,?,?,?,'',1,0,?)", [(_sym(c), f, o, json.dumps(v), self.simdi) for c, f, o, v in (
            ("SAP.DE", "px", ">", 9999.0), ("7203.T", "pct", "<", -3.0), ("MSFT", "fk", "<", 5.0), ("0700.HK", "zirve", ">", ""), (DURMUS, "x200", "~", ""), (VERISIZ, "px", ">", 1.0))])


def _sym(c: str) -> str:
    return ("US:" if YER.get(c, "US") == "US" else "INT:") + c


def _para(c: str) -> str:
    from bt.model import borsa
    return "USD" if c == "CPG.L" else borsa.need(YER.get(c, "US")).ccy             # Londra'da dolarla işlem görür


def _fx(a: str, b: str) -> float:
    from bt.model import wfin
    return wfin.fx(a, b)


def kurlar(ham: Dict[str, Tuple[List[tuple], tuple]]) -> List[Tuple[List[tuple], tuple]]:
    """{parite: (mumlar, kotasyon)}. Dolar pariteleri akla yatkın düzeye çekilir, çaprazlar ve TL kurları parçalarından hesaplanır: bir tutar hangi yoldan çevrilirse çevrilsin aynı çıkmalı."""
    yol = {k: [x[5] for x in b] for k, (b, _) in ham.items()}
    yeni = {k: [x * KUR[k] / v[0] for x in v] for k, v in yol.items() if k in KUR}
    yeni["USDTRY"], bir = yol["USDTRY"], [1.0] * len(yol["USDTRY"])

    def usd(k: str) -> List[float]:
        return bir if k == "USD" else yeni[k + "USD"] if k + "USD" in yeni else [1 / x for x in yeni["USD" + k]]
    for k in sorted(yol.keys() - yeni.keys(), key=lambda k: k == "SEPET"):
        yeni[k] = [(a + b) / 2 for a, b in zip(yeni["USDTRY"], yeni["EURTRY"])] if k == "SEPET" else [a / b * (100 if k == "JPYTRY" else 1) for a, b in zip(usd(k[:3]), usd(k[3:]))]
    return [([(*x[:2], *(z * v / x[5] for z in x[2:6]), *x[6:]) for x, v in zip(b, yeni[k])], (q[0], yeni[k][-1], yeni[k][-2], *q[3:])) for k, (b, q) in ham.items()]


def _iz(k: str, at: float) -> None:
    from bt.core.db import mdb
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", k, at)


def kur(son: dt.date, simdi: float) -> None:
    from bt.core import cal
    from bt.model import yurtdisi
    from bt.sources import yahoo
    from tests import ornek_sec
    K = _Kur(son, simdi)
    with mock.patch("time.time", lambda: simdi), mock.patch.object(cal, "now", lambda: dt.datetime.fromtimestamp(simdi, cal.TZ)), mock.patch.object(yahoo, "statements", lambda s, t: K.ham[s]):
        K.dizin()
        for m, xs in SIRKET.items():
            for n, (c, ad, _, kol, sz) in enumerate(xs):
                K.hisse(m, n, c, ad, kol, int(sz))
            _iz("wq:" + m, simdi)
            yurtdisi.touch(m)
            yurtdisi.compute(m)
        K.fon()
        K.endeks()
        ornek_sec.kur([x[0] for x in SIRKET["US"]])
        K.kisisel()

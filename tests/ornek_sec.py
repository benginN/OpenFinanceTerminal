"""Örnek deponun SEC kayıtları: ABD borsasındaki örnek şirketlerin bildirim listesi ve son yıllık rapordaki satış dağılımı. ornek_dunya.kur çağırır.

Şirket numaraları gerçek, sayılar uydurmadır; toplam satış örnek mali tablonun kendi yıllarıdır. Biçimler sırayla değişir: ürün ve ülke, bölge olan bölümler,
yalnız bölümler, ürün × bölge. SMLX daha yıllık rapor vermemiştir.
"""
from __future__ import annotations

import datetime as dt
from typing import List

U, B, S, M = "ProductOrService", "StatementGeographical", "StatementBusinessSegments", "MajorCustomers"
SATIS = "RevenueFromContractWithCustomerExcludingAssessedTax"
AD = {"or:Alpha": "Alpha", "or:Beta": "Beta", "or:Gamma": "Gamma Services", "or:AmericasSegment": "Americas Segment", "or:EuropeSegment": "Europe Segment", "or:GreaterChinaSegment": "Greater China Segment", "or:NorthSegment": "North Division", "or:SouthSegment": "South Division",
      "or:CustomerA": "Customer A", "or:OtherCountries": "Other countries"}


def _dagilim(bicim: int, T: List[float]) -> List[list]:
    """Üç yılın olguları; paylar yıldan yıla biraz kayar, son parça kalanı alır ki toplam tutsun."""
    f = [[SATIS, {}, i, t, -6] for i, t in enumerate(T)]

    def bol(eksen: str, uye: List[str], pay: List[float], kayma: float, ek: dict = {}, kat: float = 1.0) -> None:
        for i, t in enumerate(T):
            p = [pay[0] + kayma * i, *pay[1:-1]]
            for u, x in zip(uye, p + [1 - sum(p)]):
                f.append([SATIS, dict({eksen: u}, **ek), i, round(t * kat * x), -6])
    if bicim in (0, 1):
        bol(U, ["or:Alpha", "or:Beta", "us-gaap:Service"], [0.5, 0.3, 0.2], 0.02)
    if bicim == 0:
        bol(B, ["country:US", "country:CN", "srt:Europe", "or:OtherCountries"], [0.45, 0.2, 0.2, 0.15], -0.01)
        f += [["ConcentrationRiskPercentage1", {M: "or:CustomerA", "ConcentrationRiskByBenchmark": "us-gaap:SalesRevenueNet", "ConcentrationRiskByType": "us-gaap:CustomerConcentrationRisk"}, i, v, 2] for i, v in enumerate((0.11, 0.15, 0.19))]
    if bicim in (1, 2):
        ss = ["or:AmericasSegment", "or:EuropeSegment", "or:GreaterChinaSegment"] if bicim == 1 else ["or:NorthSegment", "or:SouthSegment"]
        bol(S, ss, [0.5, 0.3, 0.2] if bicim == 1 else [0.8, 0.2], 0.01)
        f += [["OperatingIncomeLoss", {S: s, "ConsolidationItems": "us-gaap:OperatingSegments"}, i, round(t * x), -6] for i, t in enumerate(T) for s, x in zip(ss, (0.1, 0.12, 0.05))]
    if bicim == 3:
        bol(U, ["or:Alpha", "or:Beta", "or:Gamma"], [0.5, 0.3, 0.2], 0.02, {B: "country:US"}, 0.6)
        bol(U, ["or:Alpha", "or:Beta", "or:Gamma"], [0.4, 0.4, 0.2], 0.02, {B: "us-gaap:NonUs"}, 0.4)
    return f


def kur(kodlar: List[str]) -> None:
    from bt.core import cache
    from bt.model import edgar, inst, kirilim, wfin
    for n, c in enumerate(kodlar):
        sym = "US:" + c
        no, f = edgar.cik(sym), wfin.ensure(inst.need(sym), 0)
        if not no:
            continue
        ys = sorted(d for d, v in (f.A.get("rev", {}) if f else {}).items() if v and v > 0)[-3:]
        if len(ys) < 3:
            ys = [20231231, 20241231, 20251231]
        T = [float(round((f.A.get("rev", {}).get(y) if f else 0) or 1e9)) for y in ys]
        gun = [int((dt.date(ys[-1] // 10000, ys[-1] // 100 % 100, ys[-1] % 100) + dt.timedelta(k)).strftime("%Y%m%d")) for k in (45, 130, 135)]
        ts = lambda g: int(dt.datetime(g // 10000, g // 100 % 100, g % 100, 21, 5, tzinfo=dt.timezone.utc).timestamp())
        ek, b = f"{no:010d}-26-00000", c.lower().replace(".", "")
        d = [[ek + "3", "10-Q", gun[2], gun[1], ts(gun[2]), "", f"{b}-q.htm", "10-Q", True, 900], [ek + "2", "8-K", gun[1], gun[1], ts(gun[1]), "2.02,9.01", f"{b}-8k.htm", "8-K", True, 90]]
        if c != "SMLX":
            d.append([ek + "1", "20-F" if c in ("TM", "SAP") else "10-K", gun[0], ys[-1], ts(gun[0]), "", f"{b}-{ys[-1]}.htm", "10-K", True, 9000])
            cache.write(f"sec:kir:{no}", {"y": ys, "ccy": f.ccy if f and f.ccy else "USD", "xsd": "", "f": _dagilim(n % 4, T), "ad": AD, "no": ek + "1"}, "SEC", f"{ek}1:{kirilim.SUR}")
        cache.write(f"sec:dos:{no}", {"ad": c, "sic": "", "ye": str(ys[-1])[4:], "sinif": "", "d": d, "eski": []}, "SEC")

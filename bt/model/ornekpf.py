"""Örnek portföyler: hiç işlemi olmayan kullanıcı, portföy ekranlarının ne yaptığını bunlarla görür.

Kullanıcının kayıtlarına hiçbir şey yazılmaz. İşlemler istendikçe bellekte kurulur ve portföy numaraları eksidir: pf.view(-1), pf.holdings(-1), pf.txs(-1)
kullanıcınınki gibi çalışır. Üç yıl önce alınmış gibidir: ilk gün toplu alış, sonra düzenli alışlar, hisselerde bir de satış. Fiyatlar o günlerin gerçek
kapanışı, bölünme ve temettü kaynağın kaydıdır. Şirketler getirisine bakılarak değil, üç yıl önce de ülkenin en büyükleri arasında olan bilinen adlardan
seçildi; hiçbiri öneri değildir.
"""
from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_left
from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core import cal, tr
from . import ev, inst, stats, surum

YIL = 3
_PAY = 10                                                            # günlük endeks geçmişi tam üç yıldır; ilk alış birkaç gün içeriden başlar ki kıyas da başlasın
SIRKET = {
    "TR": "THYAO ASELS KCHOL TUPRS BIMAS AKBNK ISCTR SISE EREGL FROTO",
    "US": "AAPL MSFT GOOGL AMZN NVDA META TSLA BRK.B LLY V",
    "DE": "SAP.DE SIE.DE ALV.DE DTE.DE MBG.DE BMW.DE BAS.DE MUV2.DE IFX.DE ADS.DE",
    "GB": "SHEL.L AZN.L HSBA.L ULVR.L BP.L GSK.L DGE.L RIO.L REL.L BATS.L",
    "FR": "MC.PA OR.PA TTE.PA SAN.PA AI.PA AIR.PA SU.PA BNP.PA EL.PA RMS.PA",
    "NL": "ASML.AS PRX.AS INGA.AS AD.AS HEIA.AS ADYEN.AS PHIA.AS WKL.AS KPN.AS DSFIR.AS",
    "ES": "ITX.MC IBE.MC SAN.MC BBVA.MC AMS.MC FER.MC REP.MC TEF.MC CABK.MC AENA.MC",
    "IT": "ENEL.MI ISP.MI RACE.MI UCG.MI ENI.MI STLAM.MI G.MI STMMI.MI MONC.MI PRY.MI",
    "CH": "NESN.SW NOVN.SW ROP.SW UBSG.SW ZURN.SW ABBN.SW CFR.SW SIKA.SW LONN.SW HOLN.SW",
    "SE": "INVE-B.ST VOLV-B.ST ATCO-A.ST ERIC-B.ST SEB-A.ST SWED-A.ST HM-B.ST ASSA-B.ST SAND.ST EVO.ST",
    "CA": "RY.TO TD.TO SHOP.TO CNR.TO ENB.TO CP.TO BMO.TO CNQ.TO BNS.TO TRI.TO",
    "AU": "BHP.AX CBA.AX CSL.AX NAB.AX WBC.AX ANZ.AX WES.AX MQG.AX TLS.AX WOW.AX",
    "IN": "RELIANCE.NS TCS.NS HDFCBANK.NS ICICIBANK.NS INFY.NS HINDUNILVR.NS ITC.NS SBIN.NS BHARTIARTL.NS LT.NS",
    "JP": "7203.T 6758.T 8306.T 6861.T 9984.T 9432.T 8035.T 4063.T 9983.T 7974.T",
    "KR": "005930.KS 000660.KS 005380.KS 035420.KS 051910.KS 000270.KS 068270.KS 105560.KS 005490.KS 012330.KS",
    "BR": "PETR4.SA VALE3.SA ITUB4.SA BBDC4.SA ABEV3.SA WEGE3.SA BBAS3.SA B3SA3.SA RENT3.SA SUZB3.SA"}
_KITA = frozenset("DE FR CH NL ES IT SE NO DK FI BE AT IE PT PL GR CZ HU RO IS EE LV LT".split())
_AVRO = ("INT:VWCE.DE", "INT:EUNH.DE", "INT:4GLD.DE")                # dünya hisseleri, tahvil, altın: oradaki yatırımcının gerçekten alabildiği fonlar
_LONDRA = ("INT:VWRD.L", "INT:AGGU.L", "INT:IGLN.L")
_DOLAR = ("US:VT", "US:AGG", "US:GLD")


class Ornek(NamedTuple):
    id: int                              # eksi: gerçek portföylerin numarasıyla karışmaz
    ad: str
    pay: Tuple[Tuple[str, float], ...]   # (sembol, ilk alıştaki payı)
    hisse: bool                          # True: tam sayı adet, üç ayda bir sırayla iki hisse ve bir satış. False: her ay pay oranında


def _sirketler(e: ev.Ev) -> List[str]:
    """Ülkenin on şirketi. Hazır listesi olmayan ülkede borsanın bugünkü en büyükleri."""
    if e.id in SIRKET:
        return [("EQ:" if e.bist else "US:" if e.id == "US" else "INT:") + k for k in SIRKET[e.id].split()]
    from . import yurtdisi
    q = sorted(((x["mcap"], k) for k, x in yurtdisi.snap(e.id)[1].items() if x.get("mcap") and not x.get("dup")), reverse=True)
    return ["INT:" + k for _, k in q[:10]]


def hepsi(e: Optional[ev.Ev] = None) -> List[Ornek]:
    """Ülkenin örnekleri; ilki boş portföyde açılır."""
    e = e or ev.ev()
    xs = _sirketler(e)
    dunya, tahvil, altin = _AVRO if e.id in _KITA else _LONDRA if e.id == "GB" else _DOLAR
    out: List[Tuple[str, Tuple[Tuple[str, float], ...], bool]] = []
    if len(xs) >= 5:
        out.append(("10 BIST hissesi" if e.bist else f"10 büyük hisse, {e.ad}", tuple((s, 1 / len(xs)) for s in xs), True))
    if e.bist:
        out += [("Hisse fonu, altın ve dolar", (("ETF:ZPX30", 0.5), ("CMD:GRAMALTIN", 0.3), ("FX:USDTRY", 0.2)), False), ("Dünya fonu ve altın", (("US:VT", 0.7), ("CMD:GRAMALTIN", 0.3)), False)]
    else:
        out += [("60/40: hisse ve tahvil fonu", ((dunya if e.id != "US" else "US:VTI", 0.6), (tahvil, 0.4)), False), ("Dünya fonu ve altın", ((dunya, 0.8), (altin, 0.2)), False)]
    return [Ornek(-i, *x) for i, x in enumerate(out, 1)]


def liste() -> List[Tuple[int, str]]:
    return [(x.id, x.ad) for x in hepsi()]


def al(i: int) -> Optional[Ornek]:
    return next((x for x in hepsi() if x.id == i), None)


def semboller(i: int) -> List[str]:
    x = al(i)
    return [s for s, _ in x.pay] if x else []


def portfoyler() -> List[dict]:
    """pf.portfolios() biçiminde; n: işlemi var."""
    return [{"id": x.id, "name": x.ad, "ccy": ev.ev().ccy, "note": "", "created": 0.0, "n": 1} for x in hepsi()]


def yuvarla(x: float) -> float:
    """1, 2 ya da 5 ile başlayan en yakın yuvarlak tutar"""
    k = 10 ** math.floor(math.log10(x))
    return min((1, 2, 5, 10), key=lambda m: abs(math.log(x / (m * k)))) * k


def _gunler(a: dt.date, son: dt.date, ay: int) -> List[int]:
    out, i = [], ay
    while stats.add_months(a, i) < son - dt.timedelta(days=20):
        out.append(tr.ymd(stats.add_months(a, i)))
        i += ay
    return out


_mem: Dict[tuple, Tuple[List[dict], List[str]]] = {}


def _kur(i: int, env) -> Tuple[List[dict], List[str]]:
    """(işlemler, geçmişi elde olmadığı için dışarıda kalan semboller)"""
    x, e = al(i), ev.ev()
    if x is None:
        return [], []
    key = (i, e.id, cal.today(), surum.rev())
    if key in _mem:
        return _mem[key]
    bas = stats.add_months(cal.date(), -12 * YIL) + dt.timedelta(days=_PAY)
    d0, rows, yok = tr.ymd(bas), [], []
    var: Dict[str, Tuple[List[int], List[float], dict]] = {}
    for s, _ in x.pay:
        ds, cs = env.series(s) if inst.get(s) else ([], [])
        if ds and ds[0] <= d0 and (env.today - ds[-1]) < 10000 and env.rate(env.asset(s)["ccy"], d0):
            var[s] = ds, cs, env.asset(s)
        else:
            yok.append(s)
    k = env.rate(e.ccy, d0) or 1.0
    usd = env.rate("USD", d0) or k
    para = yuvarla(20000 * usd / k) * k                              # her ülkede 20 bin dolar dolayında yuvarlak bir tutar; k: 1 birim paranın TL karşılığı

    def yaz(typ: str, s: str, d: int, tutar: float, adet: float = 0.0) -> float:
        ds, cs, a = var[s]
        j = bisect_left(ds, d)
        if j >= len(ds):
            return 0.0
        d, px = ds[j], cs[j]
        q = adet or tutar / (px * a["mult"] * (env.rate(a["ccy"], d) or 0) or math.inf)
        q = max(1.0, float(round(q))) if x.hisse or a["kind"] == "ETF" else float(round(q, -1) or 10) if a["kind"] == "FX" else round(q, 2)
        if q > 0:
            rows.append({"id": i * 1000 - len(rows), "pf": i, "d": d, "typ": typ, "sym": s, "qty": q, "px": round(px, 6), "ccy": a["ccy"], "fx": None, "fee": 0.0, "tax": 0.0, "amt": None, "note": "", "batch": None, "created": 0.0})
        return q
    pay = [(s, w) for s, w in x.pay if s in var]
    top = sum(w for _, w in pay) or 1.0
    ilk = {s: yaz("AL", s, d0, para * w / top) for s, w in pay}
    son = cal.date()
    if x.hisse and pay:
        for n, d in enumerate(_gunler(bas, son, 3)):
            for j in (0, 1):
                yaz("AL", pay[(2 * n + j) % len(pay)][0], d, para * 0.025)
        s = pay[6 % len(pay)][0]                                     # satış ekranı da boş kalmasın: yedinci hissenin yarısı 20 ay sonra satılır
        if ilk[s] >= 2:
            yaz("SAT", s, tr.ymd(stats.add_months(bas, 20)), 0.0, float(int(ilk[s] // 2)))
    else:
        for d in _gunler(bas, son, 1):
            for s, w in pay:
                yaz("AL", s, d, para * 0.025 * w / top)
    rows.sort(key=lambda r: r["d"])
    if len(_mem) > 12:
        _mem.clear()
    if not yok:                                                      # geçmişi inmekte olan sembol gelince yeniden kurulur
        _mem[key] = rows, yok
    return rows, yok


def islemler(i: int, env=None) -> List[dict]:
    from . import pf
    return [dict(r) for r in _kur(i, env or pf.Env())[0]]


def eksik(i: int, env=None) -> List[str]:
    """Fiyat geçmişi daha inmediği için portföye girmeyen semboller."""
    from . import pf
    return list(_kur(i, env or pf.Env())[1])


def kur(i: int, unit: str = ""):
    """pf.view gibi: (defter, günlük seri, Env)"""
    from . import pf
    return pf.view(i, unit or ev.ev().ccy)

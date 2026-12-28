"""Kullanıcının ülkesi: hangi borsa, hangi para, hangi enflasyon, hangi saat. Ana ekran, portföy kıyası, reel getiri ve üst şerit buradan okur.

Yeni kurulum ABD ile açılır; ülke sorulmaz, AYAR ülke bölümünden değişir. Arayüzü Türkçe kullanan ve programın ilk günlerinden beri kullananlar Türkiye'de kalır. Kullanıcının ayrıca seçmediği her varsayılan (borsa, para, şerit, kutular, faiz) buradan gelir.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core import cal, saat as S, settings, tr
from . import borsa, inst, ulke


class Ev(NamedTuple):
    id: str                      # config/borsalar.csv kodu: TR, US, DE
    ulke: str                    # IMF kodu: TUR, USA, DEU; politika faizi ve enflasyon bununla bulunur
    ad: str                      # Türkçe adı; ekranda seçili dile çevrilir
    ccy: str                     # parası
    idx: str                     # ana endeksi: IDX:XU100, W:SPX; bazı ülkelerde boş
    b: borsa.Borsa

    @property
    def bist(self) -> bool:
        return self.id == "TR"


def of(id: str) -> Optional[Ev]:
    b = borsa.get(id)
    u = next((u for u in ulke.hepsi().values() if u.borsa == id), None)
    return Ev(b.id, u.weo, b.country, b.ccy, b.idx, b) if b and u else None


def secildi() -> bool:
    """Kullanıcı ülkesini kendisi mi seçti?"""
    return bool(settings.get("ulke"))


def ev() -> Ev:
    k = settings.get("ulke") or ("TR" if settings.eski() or settings.get("lang") == "tr" else "US")
    return of(k) or of("US")          # type: ignore[return-value]


def hepsi() -> List[Ev]:
    return [e for e in (of(b.id) for b in borsa.every()) if e]


def saat(e: Optional[Ev] = None, t: Optional[dt.datetime] = None) -> dt.datetime:
    """O ülkenin yerel saati."""
    return borsa.local((e or ev()).b, t)


# --- ülkenin varsayılanları ---------------------------------------------------------------------------------------------
def varsayilan(e: Optional[Ev] = None) -> dict:
    """Kullanıcı ayrıca seçmediyse geçerli olan ayarlar (settings.ULKEDEN)."""
    e = e or ev()
    if e.bist:
        return {k: settings.DEFAULTS[k] for k in settings.ULKEDEN}
    return {"pazar": e.id, "currency": e.ccy if e.ccy in settings.CHOICE["currency"] else "USD", "borsalar": "US" if e.id == "US" else e.id + ",US", "risk_free": "ULKE"}


SERIT = ["IDX:XU100", "IDX:XU030", "FX:USDTRY", "FX:EURTRY", "CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:BRENT", "CRY:BTCUSD", "W:SPX", "RT:US10Y"]                                             # Türkiye
KUTU = ["IDX:XU100", "IDX:XU030", "IDX:XBANK", "FX:USDTRY", "FX:EURTRY", "CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:BRENT", "W:SPX", "W:NDX", "RT:US10Y", "CRY:BTCUSD"]
IKINCI = {"US": "W:NDX", "DE": "W:MDAX", "GB": "W:UKM", "JP": "W:TPX", "HK": "W:HSTECH", "CN": "W:SZCOMP", "KR": "W:KOSDAQ", "CA": "W:TSX60", "IL": "W:TA35"}          # ülkenin ikinci endeksi
BOLGE = {"Avrupa": "W:SX5E", "Asya ve Pasifik": "W:NKY"}


def _var(xs: List[str]) -> List[str]:
    return [x for x in dict.fromkeys(xs) if x and inst.get(x)]


def _kur(e: Ev) -> str:
    """Ülkenin parasının dolar karşısındaki kuru; ABD'de dolar endeksi."""
    return "FX:DXY" if e.ccy == "USD" else next(iter(_var([f"FX:{e.ccy}USD", f"FX:USD{e.ccy}"])), "FX:DXY")


def on_yil(e: Ev) -> str:
    """10 yıllık devlet tahvili; avro ülkesinde kendi tahvili yoksa Almanya'nınki, ötekilerde ABD'ninki."""
    return next(iter(_var([f"RT:{'UK' if e.id == 'GB' else e.id}10Y", "RT:DE10Y" if e.ccy == "EUR" else ""])), "RT:US10Y")


def serit(e: Optional[Ev] = None) -> List[str]:
    """Üst şeridin varsayılanı."""
    e = e or ev()
    if e.bist:
        return SERIT
    if e.id == "US":
        return _var(["W:SPX", "W:NDX", "RT:US10Y", "FX:DXY", "CMD:XAUUSD", "CMD:WTI", "CRY:BTCUSD", "W:VIX", "W:RUT", "FX:EURUSD"])
    return _var([e.idx, BOLGE.get(e.b.region, ""), "W:SPX", _kur(e), on_yil(e), "CMD:XAUUSD", "CMD:BRENT", "CRY:BTCUSD", IKINCI.get(e.id, ""), "W:NDX"])


def kutular(e: Optional[Ev] = None) -> List[str]:
    """TOP'un üst kutularının varsayılanı: on iki kutu, kendi piyasası önce."""
    e = e or ev()
    if e.bist:
        return KUTU
    if e.id == "US":
        return _var(["W:SPX", "W:NDX", "W:DJI", "W:RUT", "W:VIX", "RT:US10Y", "RT:US2Y", "FX:DXY", "FX:EURUSD", "CMD:XAUUSD", "CMD:WTI", "CRY:BTCUSD"])
    return _var([e.idx, IKINCI.get(e.id, ""), BOLGE.get(e.b.region, ""), _kur(e), "FX:EURGBP" if e.id == "GB" else f"FX:EUR{e.ccy}", on_yil(e), "W:SPX", "W:NDX", "W:VIX", "RT:US10Y", "CMD:XAUUSD", "CMD:BRENT", "CRY:BTCUSD", "FX:DXY"])[:12]


# Örneklerde ve turda geçen, herkesin tanıdığı şirket
HISSE = {"TR": "THYAO", "US": "AAPL", "CA": "RY.TO", "BR": "PETR4.SA", "MX": "WALMEX.MX", "CL": "FALABELLA.SN", "AR": "GGAL.BA", "GB": "AZN.L", "DE": "SAP.DE", "FR": "MC.PA", "CH": "NESN.SW", "NL": "ASML.AS", "ES": "ITX.MC", "IT": "RACE.MI", "SE": "VOLV-B.ST", "NO": "EQNR.OL",
         "DK": "NOVO-B.CO", "FI": "NOKIA.HE", "BE": "ABI.BR", "AT": "OMV.VI", "IE": "RYA.IR", "PT": "EDP.LS", "PL": "PKO.WA", "GR": "ETE.AT", "CZ": "CEZ.PR", "HU": "OTP.BD", "RO": "TLV.RO", "JP": "7203.T", "CN": "600519.SS", "HK": "0700.HK", "IN": "RELIANCE.NS", "KR": "005930.KS",
         "TW": "2330.TW", "AU": "CBA.AX", "SG": "D05.SI", "MY": "1155.KL", "TH": "PTT.BK", "ID": "BBCA.JK", "NZ": "FPH.NZ", "SA": "2222.SR", "AE": "EMAAR.AE", "QA": "QNBK.QA", "KW": "NBK.KW", "EG": "COMI.CA", "IL": "TEVA.TA", "ZA": "NPN.JO"}


def hisse(e: Optional[Ev] = None) -> dict:
    """Ülkenin örnek hissesi. Şirket listesi daha inmediyse (yeni kurulum) ya da o kod yoksa Apple; o da yoksa yalnız kodu bilinen bir kayıt."""
    e = e or ev()
    for k in (HISSE.get(e.id, ""), "AAPL"):
        r = inst.find(k) if k else None
        if r and r["kind"] in inst.STOCKS:
            return r
    k = "THYAO" if e.bist else "AAPL"
    return {"sym": ("EQ:" if e.bist else "US:") + k, "code": k, "name": "Türk Hava Yolları" if e.bist else "Apple", "kind": "EQ" if e.bist else "US", "ccy": e.ccy if e.bist else "USD"}


_UNVAN = re.compile(r"(?:,? (?:inc|corp|corporation|plc|se|ag|sa|nv|ltd|limited|co|company|companies|group|holdings?|a/s|ab|asa|oyj|spa|kgaa|bhd|pjsc|qpsc|saog|tbk|pcl|jsc|[a-z]\.(?:[a-z]\.)+|a\.ş|a\.o))+\.?$", re.I)


_ADI = {"INT:PETR4.SA": "Petrobras", "INT:2330.TW": "TSMC", "INT:2222.SR": "Aramco", "INT:600519.SS": "Moutai", "INT:CBA.AX": "Commonwealth Bank", "INT:GGAL.BA": "Galicia", "INT:CEZ.PR": "CEZ",
        "INT:COMI.CA": "Commercial International Bank", "INT:RY.TO": "Royal Bank of Canada"}          # resmi adının başı günlük adını vermeyenler


def adlar(sym: str, name: str) -> List[str]:
    """Şirketin konuşurken kullanılan adı için adaylar, kısadan uzuna: “Reliance Industries Limited” → Reliance"""
    x = _UNVAN.sub("", re.sub(r"\s*\(.*?\)|^The ", "", name or "")).strip(" .,&")
    w = x.split()
    return [y for y in dict.fromkeys([x] if sym[:3] == "EQ:" or len(x) < 13 else [_ADI.get(sym, ""), w[0], x.rpartition(" - ")[2], " ".join(w[:2]), x]) if len(y) > 2] if w else []


def kendi(rs: List[dict]) -> Optional[dict]:
    """Aynı kodu taşıyan kayıtlardan kullanıcının ülkesindeki. Almanya'da “SAP” New York'taki değil Frankfurt'taki hissedir; ABD'de “BND” bir Türk fonu değildir. Türkiye'de sıra değişmez."""
    e = ev()
    if e.bist:
        return None
    ad = lambda x: (tr.fold(x["name"] or "").split() or [""])[0]
    var = {x["kind"]: x for x in rs if x["active"]}
    u, fon = var.get("US"), "FON" in var and not {"EQ", "IDX", "ETF"} & set(var)
    o = next((x for s in e.b.yahoo for x in [inst.get(f"INT:{rs[0]['code'].replace('.', '-')}.{s}")] if x and x["active"]), None) if (u or fon) and e.id != "US" else None
    return o if o and (not u or ad(o) == ad(u)) else u if fon else None


def faiz(e: Optional[Ev] = None) -> Optional[Tuple[float, str]]:
    """Ülkenin risksiz kısa vadeli faizi (yıllık %, adı): ABD'de 3 aylık hazine bonosu, ötekilerde merkez bankasının politika faizi. Bilinmiyorsa None."""
    from . import quotes
    e = e or ev()
    if e.id == "US":
        q = quotes.get("RT:US3M")
        if q["px"] is not None:
            return q["px"], f"ABD 3 aylık hazine bonosu, %{tr.fmt(q['px'], 2)}"
    d, v = ulke.faiz_seri(e.ulke)
    return (v[-1], f"{e.ad} politika faizi, %{tr.fmt(v[-1], 2)}") if v else None


def endeks(e: Optional[Ev] = None) -> str:
    """Sembol yazılmayınca kullanılan endeks: ülkenin ana endeksi, bilinmiyorsa S&P 500."""
    e = e or ev()
    return "XU100" if e.bist else e.idx or "W:SPX"


def kisa(ad: str) -> str:
    """Üst şeritte yer az: “Almanya DAX” orada “DAX”, “Altın ons” “Altın” yazılır. Türkiye'de gram altınla karışmasın diye ons kalır."""
    son = next((ad[len(e.ad) + 1:] for e in hepsi() if ad.startswith(e.ad + " ")), "")
    return son if len(son) > 2 and not son[0].isdigit() else ad.replace(" (TL)", "") if ev().bist else ad.replace(" ons", "")


DURUM = {"acik": "açık", "ara": "öğle arası", "kapandi": "kapandı", "acilmadi": "açılmadı", "tatil": "kapalı"}


def seans(e: Optional[Ev] = None) -> dict:
    """Üst çubuktaki borsa durumu. Saatler kullanıcının saatiyledir. Resmî tatil, seans saatinde bugünün fiyatının gelmemesinden anlaşılır (quotes.idle); Borsa İstanbul'un takvimi bilinir."""
    from . import quotes
    e, n = e or ev(), cal.now()
    if e.bist:
        a, z = (dt.datetime.combine(n.date(), x, cal.TZ) for x in cal.session(n.date()))
        st = cal.state()
        nx = cal.next_trading_day(n.date()) if st in ("kapandi", "tatil") else cal.today()
    else:
        s, t = borsa.state(e.b)
        st = {borsa.ACIK: "acik", borsa.ARA: "ara", borsa.ONCE: "acilmadi", borsa.SONRA: "kapandi"}.get(s, "tatil")
        gun = borsa.local(e.b, n).date()
        ss = next((x for x in (borsa.sessions(e.b, gun + dt.timedelta(days=i)) for i in range(0, 8)) if x), [(n, n)])
        a, z, nx = ss[0][0], ss[-1][1], tr.ymd(borsa.local(e.b, t).date())
        if quotes.idle(e.b):
            st = "tatil"
    son = None if e.bist or not e.idx else (quotes.many([e.idx]) or [{}])[0].get("d")          # Türkiye'de bunun yerini son bültenin günü tutar
    return {"state": st, "note": DURUM[st], "open": S.hm(a), "close": S.hm(z), "next": nx, "borsa": e.b.name, "son": son}

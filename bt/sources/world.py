"""Resmi istatistik ve merkez bankası kaynakları: ECB, FRED, Dünya Bankası, IMF, CFTC."""
from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict, List, Tuple

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import fetch

ECB = "https://www.ecb.europa.eu/stats/eurofxref/"


# --- ECB ----------------------------------------------------------------------------
def ecb_daily() -> Tuple[int, Dict[str, float]]:
    """1 avro = x (güncel referans kurlar)."""
    x = ET.fromstring(fetch("ecb", ECB + "eurofxref-daily.xml", expect="xml").body)
    for c in x.iter():
        if c.get("time"):
            return tr.ymd(c.get("time")), {q.get("currency"): float(q.get("rate")) for q in c if q.get("currency")}
    raise FetchError(errors.CONTRACT, "ECB dosyasında tarih yok")


def ecb_history() -> List[Tuple[int, Dict[str, float]]]:
    """1999'dan beri günlük referans kurlar."""
    r = fetch("ecb", ECB + "eurofxref-hist.zip", expect="zip", timeout=60)
    z = zipfile.ZipFile(io.BytesIO(r.body))
    rows = list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))
    hd = [h.strip() for h in rows[0]]
    out = []
    for q in rows[1:]:
        v = {hd[i]: tr.num(q[i]) for i in range(1, min(len(hd), len(q))) if hd[i]}
        out.append((tr.ymd(q[0]), {k: x for k, x in v.items() if x}))
    if len(out) < 5000:
        raise FetchError(errors.CONTRACT, f"ECB geçmişinde {len(out)} gün")
    return sorted(out, key=lambda a: a[0])


# --- FRED -----------------------------------------------------------------------------
def fred(series: str, start: str = "1990-01-01") -> List[Tuple[int, float]]:
    r = fetch("fred", "https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": series, "cosd": start}, expect="csv", timeout=40)
    rows = list(csv.reader(io.StringIO(r.text())))
    if not rows or len(rows[0]) < 2 or not rows[0][0].lower().startswith("observation"):
        raise FetchError(errors.CONTRACT, "FRED başlığı tanınmadı")
    out = []
    for q in rows[1:]:
        v = tr.num(q[1]) if len(q) > 1 else None
        if v is not None:
            out.append((tr.ymd(q[0]), v))
    return out


def fred_info(series: str) -> str:
    m = re.search(r"<title>(.*?)\(", fetch("fred", f"https://fred.stlouisfed.org/series/{series}", expect="html").text())
    return m.group(1).strip() if m else series


# --- Dünya Bankası, IMF ------------------------------------------------------------------
def worldbank(country: str, indicator: str, n: int = 40) -> List[Tuple[int, float]]:
    v = fetch("worldbank", f"https://api.worldbank.org/v2/country/{country}/indicator/{indicator}", params={"format": "json", "per_page": 400, "mrv": n}, expect="json", timeout=30).json()
    if not isinstance(v, list) or len(v) < 2:
        raise FetchError(errors.CONTRACT, str(v)[:120])
    return sorted((int(x["date"]), float(x["value"])) for x in v[1] or [] if x.get("value") is not None and str(x["date"]).isdigit())


def worldbank_all(indicator: str) -> Dict[str, Tuple[int, float, str]]:
    """Bütün ülkelerin son değeri: {TUR: (yıl, değer, ad)}"""
    v = fetch("worldbank", f"https://api.worldbank.org/v2/country/all/indicator/{indicator}", params={"format": "json", "per_page": 400, "mrnev": 1}, expect="json", timeout=45).json()
    if not isinstance(v, list) or len(v) < 2:
        raise FetchError(errors.CONTRACT, str(v)[:120])
    return {x["countryiso3code"]: (int(x["date"]), float(x["value"]), x["country"]["value"]) for x in v[1] or [] if x.get("value") is not None and x.get("countryiso3code")}


def imf(indicator: str) -> Dict[str, Dict[str, float]]:
    """IMF WEO göstergesi: {TUR: {'2026': …}} (tahmin yılları dahil)"""
    v = fetch("imf", f"https://www.imf.org/external/datamapper/api/v1/{indicator}", expect="json", timeout=45).json()
    x = (v.get("values") or {}).get(indicator)
    if not x:
        raise FetchError(errors.CONTRACT, "IMF yanıtı boş")
    return x


# --- CFTC ---------------------------------------------------------------------------------------
COT = {"EURO FX": ("099741", "Avro"), "BRITISH POUND": ("096742", "Sterlin"), "JAPANESE YEN": ("097741", "Japon yeni"), "SWISS FRANC": ("092741", "İsviçre frangı"),
       "USD INDEX": ("098662", "Dolar endeksi"), "MEXICAN PESO": ("095741", "Meksika pezosu"), "GOLD": ("088691", "Altın"), "SILVER": ("084691", "Gümüş"),
       "COPPER": ("085692", "Bakır"), "PLATINUM": ("076651", "Platin"), "WTI": ("067651", "WTI petrol"), "NATGAS": ("023651", "Doğal gaz"), "WHEAT": ("001602", "Buğday"),
       "CORN": ("002602", "Mısır"), "SOYBEANS": ("005602", "Soya"), "COFFEE": ("083731", "Kahve"), "SUGAR": ("080732", "Şeker"), "COTTON": ("033661", "Pamuk"),
       "SP500": ("13874A", "S&P 500 e-mini"), "NASDAQ": ("209742", "Nasdaq 100 e-mini"), "VIX": ("1170E1", "VIX"), "UST10": ("043602", "ABD 10 yıllık"),
       "UST2": ("042601", "ABD 2 yıllık"), "BITCOIN": ("133741", "Bitcoin")}


def _cot_row(x: dict) -> dict:
    n = lambda k: tr.num(x.get(k)) or 0.0
    return {"d": tr.ymd(x["report_date_as_yyyy_mm_dd"][:10]), "name": x.get("contract_market_name"), "oi": n("open_interest_all"), "nc_long": n("noncomm_positions_long_all"), "nc_short": n("noncomm_positions_short_all"),
            "c_long": n("comm_positions_long_all"), "c_short": n("comm_positions_short_all"), "nr_long": n("nonrept_positions_long_all"), "nr_short": n("nonrept_positions_short_all")}


def cot_all(since: int) -> Dict[str, List[dict]]:
    """Bütün ürünlerin since gününden sonraki raporları tek istekte: {COT anahtarı: eskiden yeniye satırlar}."""
    ad = {k: a for a, (k, _) in COT.items()}
    v = fetch("cftc", "https://publicreporting.cftc.gov/resource/6dca-aqww.json",
              params={"$select": "cftc_contract_market_code,contract_market_name,report_date_as_yyyy_mm_dd,open_interest_all,noncomm_positions_long_all,noncomm_positions_short_all,comm_positions_long_all,comm_positions_short_all,nonrept_positions_long_all,nonrept_positions_short_all",
                      "$where": "cftc_contract_market_code in(%s) and report_date_as_yyyy_mm_dd >= '%s'" % (",".join("'%s'" % k for k in ad), tr.iso(since)), "$order": "report_date_as_yyyy_mm_dd", "$limit": 50000}, expect="json", timeout=60).json()
    if not isinstance(v, list) or not v:
        raise FetchError(errors.CONTRACT, str(v)[:120])
    out: Dict[str, List[dict]] = {}
    for x in v:
        out.setdefault(ad[x["cftc_contract_market_code"].strip()], []).append(_cot_row(x))
    return out

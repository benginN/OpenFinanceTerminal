"""Ülke verisinin toplu kaynakları: bir göstergenin bütün ülkeleri tek istekte gelir.

IMF SDMX: WEO'da her ülke ve gösterge için hangi yıla kadar gerçekleşme olduğu. Değerlerin kendisi world.imf ile alınır, ECST ve ECFC de onu okur.
Dünya Bankası: kalkınma göstergeleri (WDI), CC BY 4.0.
TCMB EVDS: merkez bankası faizleri (aslı BIS) ve aylık tüketici fiyat endeksleri (aslı IMF). İkisi de TCMB'nin yayımladığı hâliyle alınır.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Sequence, Tuple

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import fetch
from . import evds

SDMX = "https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/"
DB = "https://api.worldbank.org/v2/country/all/indicator/"
AY = {a: i + 1 for i, a in enumerate("January February March April May June July August September October November December".split())}
FAIZ, TUFE = "bie_bispolfaiz", "bie_imfcpind"      # EVDS veri grupları


def mali_yil(s: str, bas: int = 1) -> int:
    """'2025' → 2025. 'FY2024/25' → IMF'nin o mali yılı yazdığı takvim yılı: ayların çoğu hangi yıldaysa o, eşitse bittiği yıl.
    Hindistan (nisan–mart) 2024, Mısır (temmuz–haziran) 2025. Okunamazsa 0."""
    m = re.match(r"^(?:FY)?(\d{4})(/\d{2,4})?$", (s or "").strip())
    return int(m[1]) + (1 if m[2] and bas > 6 else 0) if m else 0


def weo_sinir(inds: Sequence[str]) -> Tuple[int, Dict[str, Dict[str, int]]]:
    """(WEO'nun yayın günü, {gösterge: {ülke: gerçekleşen son yıl}}). Gözlem istenmez, yalnız serilerin künyesi gelir."""
    r = fetch("imf", SDMX + "." + "+".join(inds) + ".A", params={"detail": "nodata"}, expect="xml", timeout=60)
    try:
        x = ET.fromstring(r.body)
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"IMF yanıtı okunamadı: {e}")
    d, ham, ay = 0, [], {}
    for e in x.iter():
        t = e.tag.rpartition("}")[2]
        if t == "DataSet" and (e.get("PUBLICATION_DATE") or e.get("UPDATE_DATE")):
            d = tr.ymd((e.get("PUBLICATION_DATE") or e.get("UPDATE_DATE"))[:10])                    # type: ignore[index]
        elif t == "Group" and e.get("COUNTRY") and e.get("INDICATOR"):
            u, g = e.get("COUNTRY"), e.get("INDICATOR")
            b = AY.get((e.get("START_END_MONTHS_OF_REPORTING_YEAR") or "").partition("/")[0])
            if b:
                ay[u, g] = b
                ay[u, ""] = max(b, ay.get((u, ""), 1))
            if e.get("LATEST_ACTUAL_ANNUAL_DATA"):
                ham.append((u, g, e.get("LATEST_ACTUAL_ANNUAL_DATA")))
    if not d:
        raise FetchError(errors.CONTRACT, "WEO künyesinde yayın günü yok")
    out: Dict[str, Dict[str, int]] = {}
    for u, g, s in ham:
        y = mali_yil(s, ay.get((u, g)) or ay.get((u, ""), 1))
        if 1980 <= y <= d // 10000 + 1:
            out.setdefault(g, {})[u] = y
    if sum(1 for v in out.values() if len(v) >= 100) < min(3, len(inds)):
        raise FetchError(errors.CONTRACT, "WEO künyesi eksik geldi")
    return d, out


def dunya_bankasi(ind: str, a: int, b: int) -> Tuple[int, Dict[str, Dict[int, float]]]:
    """(kaynağın güncelleme günü, {ISO3: {yıl: değer}}). WLD, EMU, EUU gibi toplamlar da içindedir."""
    v = fetch("worldbank", DB + ind, params={"format": "json", "per_page": 20000, "date": f"{a}:{b}"}, expect="json", timeout=60).json()
    if not isinstance(v, list) or len(v) < 2 or not isinstance(v[0], dict) or not isinstance(v[1], list):
        raise FetchError(errors.CONTRACT, f"Dünya Bankası {ind}: {str(v)[:120]}")
    if int(v[0].get("pages") or 0) != 1:
        raise FetchError(errors.CONTRACT, f"Dünya Bankası {ind}: yanıt sayfalara bölündü")
    out: Dict[str, Dict[int, float]] = {}
    for x in v[1]:
        n, y = tr.num(x.get("value")), str(x.get("date") or "")
        if n is not None and x.get("countryiso3code") and y.isdigit():
            out.setdefault(x["countryiso3code"], {})[int(y)] = n
    if len(out) < 60:
        raise FetchError(errors.CONTRACT, f"Dünya Bankası {ind}: yalnız {len(out)} ülke")
    return tr.ymd(v[0].get("lastupdated") or 0) if v[0].get("lastupdated") else 0, out


def _evds(grup: str, a: int, b: int, agg: str, en_az: int) -> Dict[str, List[Tuple[int, float]]]:
    """Veri grubunun bütün ülkeleri iki istekte: {ISO3: [(yyyymm, değer)]}. Gruba yeni ülke eklenirse kendiliğinden gelir."""
    ks = [x["code"] for x in evds.group(grup)]
    if len(ks) < en_az:
        raise FetchError(errors.CONTRACT, f"EVDS {grup}: yalnız {len(ks)} seri")
    out = {k.rpartition(".")[2]: [(d // 100, v) for d, v in q] for k, q in evds.series(ks, a, b, "A", agg).items() if q}
    if len(out) < en_az * 2 // 3:
        raise FetchError(errors.CONTRACT, f"EVDS {grup}: yalnız {len(out)} ülke dolu")
    return out


def politika_faizleri(a: int, b: int) -> Dict[str, List[Tuple[int, float]]]:
    """Merkez bankası politika faizleri, ay sonu. Avro bölgesi XM kodundadır, üyeleri boş gelir."""
    q = _evds(FAIZ, a, b, "last", 30)
    return {k: [(m, x) for m, x in v if -5 <= x <= 300] for k, v in q.items()}


def tufe(a: int, b: int) -> Dict[str, List[Tuple[int, float]]]:
    """Tüketici fiyat endeksleri (2010=100), aylık."""
    q = _evds(TUFE, a, b, "avg", 70)
    return {k: [(m, x) for m, x in v if x > 0] for k, v in q.items()}

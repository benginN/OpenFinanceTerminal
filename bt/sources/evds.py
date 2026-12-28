"""TCMB EVDS: Türkiye'nin makro veri dağıtım sistemi.

Sitenin ziyaretçiye açık veri ucu kullanılır, anahtar gerekmez. Ayarlardan anahtar girilirse
belgelenmiş REST hizmeti denenir. Tarih damgası: günlük kur serilerinde değer, bir önceki iş
gününde ilan edilen kurdur (bkz. fx_shift).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..core import cal, errors, tr
from ..core.errors import FetchError
from ..core.http import fetch

BASE = "https://evds3.tcmb.gov.tr/igmevdsms-dis/"
FREQ = {"G": 1, "I": 2, "H": 3, "A": 5, "C": 6, "Y": 8}      # günlük, iş günü, haftalık, aylık, çeyreklik, yıllık


def _day(t: str) -> Optional[int]:
    """EVDS tarihleri frekansa ve dile göre değişir: 24-12-2026, 2026-12, 2026-Q3, 2026-3Ç, 2026"""
    m = re.match(r"^(\d{1,2})-(\d{1,2})-(\d{4})$", t)
    if m:
        return int(m.group(3)) * 10000 + int(m.group(2)) * 100 + int(m.group(1))
    m = re.match(r"^(\d{4})-(\d{1,2})$", t)
    if m:
        return int(m.group(1)) * 10000 + int(m.group(2)) * 100 + 1
    m = re.match(r"^(\d{4})-(?:Q(\d)|(\d)Ç)$", t)
    if m:
        return int(m.group(1)) * 10000 + (int(m.group(2) or m.group(3)) * 3 - 2) * 100 + 1
    m = re.match(r"^(\d{4})$", t)
    return int(t) * 10000 + 101 if m else None


def series(codes: List[str], start: int, end: int, freq: str = "A", agg: str = "avg", key: str = "") -> Dict[str, List[Tuple[int, float]]]:
    """Bir ya da birkaç seri: {kod: [(gün, değer)]}"""
    f = lambda d: f"{d % 100:02d}-{d // 100 % 100:02d}-{d // 10000}"
    n = len(codes)
    if key:
        r = fetch("evds", f"{BASE}series={'-'.join(codes)}&startDate={f(start)}&endDate={f(end)}&type=json&frequency={FREQ[freq]}"
                          f"&aggregationTypes={'-'.join([agg] * n)}", headers={"key": key}, expect="json", timeout=45)
    else:
        b = {"type": "json", "series": "-".join(codes), "aggregationTypes": "-".join([agg] * n), "formulas": "-".join(["0"] * n), "startDate": f(start),
             "endDate": f(end), "frequency": str(FREQ[freq]), "decimalSeperator": ".", "decimal": "6", "dateFormat": "0", "lang": "tr", "yon": "asc", "sira": "1",
             "ozelFormuller": [], "groupSeperator": False, "isRaporSayfasi": False}
        r = fetch("evds", BASE + "fe", body=b, expect="json", timeout=45)
    v = r.json()
    items = v.get("items") if isinstance(v, dict) else None
    if items is None:
        raise FetchError(errors.CONTRACT, "EVDS yanıtında kayıt yok")
    out: Dict[str, List[Tuple[int, float]]] = {c: [] for c in codes}
    for x in items:
        d = _day(str(x.get("Tarih") or ""))
        if not d:
            continue
        for c in codes:
            n_ = tr.num_us(x.get(c.replace(".", "_")))
            if n_ is not None:
                out[c].append((d, n_))
    return out


def catalog() -> List[dict]:
    """Kategori ağacı ve veri grupları."""
    v = fetch("evds", BASE + "categories/withDatagroups/type=json", expect="json", timeout=45).json()
    out = []
    for c in v:
        g = [{"code": x["DATAGROUP_CODE"], "name": x.get("DATAGROUP_TYPE") or x.get("DATAGROUP_NAME") or x["DATAGROUP_CODE"], "freq": (x.get("FREQUENCY_STR") or "").strip(),
              "src": x.get("DATASOURCE") or ""} for x in c.get("DATAGROUPS") or []]
        out.append({"id": c["CATEGORY_ID"], "parent": c.get("UST_CATEGORY_ID"), "level": c.get("SEVIYE"), "name": (c.get("TOPIC_TITLE_TR") or "").strip(), "groups": g})
    if sum(len(c["groups"]) for c in out) < 200:
        raise FetchError(errors.CONTRACT, "EVDS kataloğu eksik geldi")
    return out


FREQ_OF = {"GÜNLÜK": "G", "İŞ GÜNÜ": "I", "HAFTALIK": "H", "HAFTALIK(CUMA)": "H", "AYLIK": "A", "ÜÇ AYLIK": "C", "YILLIK": "Y"}


def freq_code(s: str) -> str:
    s = (s or "").upper()
    for k, v in FREQ_OF.items():
        if s.startswith(k):
            return v
    return "A"


def group(code: str) -> List[dict]:
    """Veri grubundaki seriler."""
    v = fetch("evds", f"{BASE}serieList/fe/type=json&code={code}", expect="json", timeout=30).json()
    return [{"code": x["SERIE_CODE"], "name": re.sub(r"\s+", " ", x.get("SERIE_NAME") or "").strip(), "freq": freq_code(x.get("FREQUENCY_STR")), "agg": x.get("DEFAULT_AGG_METHOD") or "avg",
             "level": x.get("SEVIYE") or 1} for x in v]


def fx_announced(rows: List[Tuple[int, float]]) -> List[Tuple[int, float]]:
    """EVDS kur serisini ilan gününe taşır: D tarihindeki değer, D'den önceki iş gününün 15:30 kurudur."""
    out = []
    for d, v in rows:
        p = cal.prev_trading_day(tr.to_date(d))
        out.append((tr.ymd(p), v))
    return out

"""Türkiye Cumhuriyet Merkez Bankası sayfaları: resmi kurlar, TÜFE, politika faizi. EVDS serileri evds.py içindedir."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import List, Tuple

from ..core import errors, htmlx, tr
from ..core.errors import FetchError
from ..core.http import fetch

BASE = "https://www.tcmb.gov.tr"
CPI = BASE + "/wps/wcm/connect/tr/tcmb+tr/main+menu/istatistikler/enflasyon+verileri/tuketici+fiyatlari"
RATE = BASE + "/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Temel+Faaliyetler/Para+Politikasi/Merkez+Bankasi+Faiz+Oranlari/"


def _rates(b: bytes) -> dict:
    try:
        x = ET.fromstring(b)
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"Kur dosyası okunamadı: {e}")
    out = {}
    for c in x.iter("Currency"):
        k = c.get("CurrencyCode") or c.get("Kod")
        n = lambda t: tr.num(c.findtext(t))
        u = n("Unit") or 1
        buy, sell = n("ForexBuying"), n("ForexSelling")
        if k and buy:
            out[k] = {"name": (c.findtext("Isim") or "").strip(), "buy": buy / u, "sell": (sell or buy) / u,
                      "bbuy": (n("BanknoteBuying") or 0) / u or None, "bsell": (n("BanknoteSelling") or 0) / u or None}
    if "USD" not in out or "EUR" not in out:
        raise FetchError(errors.CONTRACT, "Kur dosyasında dolar ya da avro yok")
    return {"d": tr.ymd(x.get("Tarih")), "no": x.get("Bulten_No"), "rates": out}


def today() -> dict:
    return _rates(fetch("tcmb.kur", BASE + "/kurlar/today.xml", expect="xml").body)


def rates(day: int) -> dict:
    d = tr.to_date(day)
    return _rates(fetch("tcmb.kur", f"{BASE}/kurlar/{d:%Y%m}/{d:%d%m%Y}.xml", expect="xml").body)


def cpi() -> List[dict]:
    """TÜFE yıllık ve aylık değişim (Ocak 2005'ten): [{m: 202611, yoy, mom}]"""
    page = fetch("tcmb.makro", CPI, expect="html", timeout=45).text()
    out = {}
    for t in htmlx.tables(page):
        for r in t["rows"]:
            if len(r) >= 3 and re.match(r"^\d\d-\d{4}$", r[0].strip()):
                m, y = r[0].strip().split("-")
                a, b = tr.num_us(r[1].replace(",", ".")), tr.num_us(r[2].replace(",", "."))
                if a is not None and b is not None:
                    out[int(y) * 100 + int(m)] = (a, b)
    if len(out) < 150:
        raise FetchError(errors.CONTRACT, f"TÜFE tablosunda {len(out)} ay okundu")
    return [{"m": k, "yoy": v[0], "mom": v[1]} for k, v in sorted(out.items())]


def policy_rate() -> List[Tuple[int, float]]:
    """1 haftalık repo faizi kararları: [(gün, oran)]"""
    page = fetch("tcmb.makro", RATE + "1+Hafta+Repo", expect="html", timeout=45).text()
    out = {}
    for t in htmlx.tables(page):
        for r in t["rows"]:
            m = re.match(r"^(\d\d)\.(\d\d)\.(\d{2,4})$", r[0].strip()) if r else None
            if not m:
                continue
            y = int(m.group(3))
            y += 2000 if y < 100 else 0
            v = [tr.num_us(c.replace(",", ".")) for c in r[1:]]
            v = [x for x in v if x is not None]
            if v:
                out[y * 10000 + int(m.group(2)) * 100 + int(m.group(1))] = v[-1]
    if len(out) < 20:
        raise FetchError(errors.CONTRACT, f"Politika faizi tablosunda {len(out)} karar okundu")
    return sorted(out.items())

"""Ziraat Bankası'nın yayımladığı eurobond alış-satış fiyat ve getirileri (gösterge niteliğinde)."""
from __future__ import annotations

import re
from typing import List

from ..core import errors, htmlx, tr
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://www.ziraatbank.com.tr/tr/_layouts/15/Ziraat/FaizOranlari/Ajax.aspx/GetZBBonoTahvilOran"


def eurobonds(day: int) -> List[dict]:
    r = fetch("ziraat", URL, body={"kiymetTipi": "EURO", "date": tr.iso(day), "hideIfStartWith": ""}, expect="json", timeout=30)
    d = r.json().get("d") or {}
    page = d.get("Data") if isinstance(d, dict) else d
    rows = [q for t in htmlx.tables(page or "") for q in t["rows"]]
    hd = next((q for q in rows if any(c.startswith("Kıymet") for c in q)), None)
    if not hd:
        raise FetchError(errors.EMPTY if not rows else errors.CONTRACT, "Eurobond tablosu bulunamadı")
    col = lambda s: next((i for i, c in enumerate(hd) if c.startswith(s)), None)
    ix = {"isin": col("Kıymet"), "mat": col("Vade"), "dtm": col("Vadeye"), "ccy": col("Döviz"), "bid": col("Alış Fiyatı"), "bidy": col("Alış Oranı"), "ask": col("Satış Fiyatı"), "asky": col("Satış Oranı")}
    out = []
    for q in rows:
        g = lambda k: q[ix[k]].strip() if ix[k] is not None and ix[k] < len(q) else ""
        if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", g("isin")):
            out.append({"isin": g("isin"), "maturity": tr.ymd(g("mat")), "dtm": tr.num_tr(g("dtm")), "ccy": g("ccy"), "bid": tr.num_tr(g("bid")), "bid_yld": tr.num_tr(g("bidy")),
                        "ask": tr.num_tr(g("ask")), "ask_yld": tr.num_tr(g("asky")), "d": day})
    return out

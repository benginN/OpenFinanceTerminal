"""ABD'de işlem gören menkul kıymetlerin adları (Nasdaq Trader'ın herkese açık günlük dosyası)."""
from __future__ import annotations

import re
from typing import List

from ..core import errors
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://www.nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt"
EXCH = {"Q": "NASDAQ", "N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX", "M": "NYSE Texas"}
_CUT = re.compile(r"\s*(?:-\s*)?(?:New\s+)?(?:Class\s+[A-Z]\s+)?(?:Common Stock|Common Shares?|Ordinary Shares?|Capital Stock)\b.*$", re.I)

_ADR = re.compile(r"\s*(?:-\s*)?\(?(?:Sponsored\s+|Unsponsored\s+)?(?:American Deposit[ao]ry (?:Shares?|Receipts?)|\bADR\b|\bADS\b|New York Registry Shares?).*$", re.I)


_BORC = re.compile(r"\b(?:Notes?|Debentures?|Bonds?)\b", re.I)
_ETN = re.compile(r"\bETNs?\b|\bExchange[- ]Traded Notes?\b|^iPath\b", re.I)


def symbols() -> List[dict]:
    """[{code, name, exch, etf, debt}]. debt: şirketin borsada yazılan tahvili. Endekse bağlı kâğıtlar (ETN) fon gibi alınıp satılır, fonlarla sayılır."""
    lines = fetch("nasdaq.sym", URL, timeout=40).text().splitlines()
    if not lines or not lines[0].startswith("Nasdaq Traded|Symbol|Security Name"):
        raise FetchError(errors.CONTRACT, "Sembol dosyasının başlığı değişmiş")
    out = []
    for ln in lines[1:]:
        x = ln.split("|")
        if len(x) < 8 or x[7] == "Y" or not re.match(r"^[A-Z][A-Z.]*$", x[1]):      # test, imtiyazlı ve varantlar hariç
            continue
        nm = re.sub(r"(\d)\?", r"\1x", x[2].strip())
        if x[5] == "Y":                                      # fonun adındaki Preferred ya da ADR izlediği şeydir, pay türü değil: ad kesilmez
            out.append({"code": x[1], "name": re.sub(r"\bETF ETF$", "ETF", nm), "exch": EXCH.get(x[3], x[3]), "etf": True})
            continue
        if x[5] != "Y" and re.search(r"\b(?:Warrants?|Rights?|Units?)\b|-\s*(?:one\W.*)?(?:warrants?|rights?|units?)\b", nm):
            continue
        etn = bool(_ETN.search(nm))
        if x[5] != "Y" and (etn or _BORC.search(nm) and re.search(r"%|\bdue\b", nm, re.I)):
            out.append({"code": x[1], "name": nm, "exch": EXCH.get(x[3], x[3]), "etf": etn, "debt": not etn})
            continue
        adr = _ADR.search(nm)
        pref = None if adr else re.search(r"(?<=\W)Preferred\b|\bPfd\b", nm)            # Preferred Bank imtiyazlı pay değildir
        short = _ADR.sub("", nm) if adr else re.sub(r"\s*(?:-\s*)?(?:Depositary Shares?|\d[\d./]*%?\s.*?Preferred|\w*\s?Preferred)\b.*$", "", nm, flags=re.I) if pref else _CUT.sub("", nm)
        short = short.strip(" -,")
        if (adr or pref) and x[5] != "Y":
            out.append({"code": x[1], "name": (short or nm) + (" ADR" if adr else " imtiyazlı pay"), "exch": EXCH.get(x[3], x[3]), "etf": False})
            continue
        cl = re.search(r"Class ([A-Z])\b", nm)
        if cl and x[5] != "Y":
            short = re.sub(r"\s*-?\s*Class [A-Z]\b.*$", "", short) + f" ({cl.group(1)})"
        out.append({"code": x[1], "name": short or nm, "exch": EXCH.get(x[3], x[3]), "etf": x[5] == "Y"})
    if len(out) < 5000:
        raise FetchError(errors.CONTRACT, f"Sembol dosyasında {len(out)} satır")
    return out

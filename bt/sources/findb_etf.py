"""FinanceDatabase'in borsa fonu dizini: ad, ihraççı, kategori, para, borsa ve kısa tanıtım. MIT lisanslı açık bir derleme (NOTICE).

Bir fonun her borsadaki kotası ayrı satırdır (32 bin satır); aynı fonu isin birleştirir.
"""
from __future__ import annotations

import bz2
import csv
import io
from typing import Dict, Iterator

from ..core import errors
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://raw.githubusercontent.com/JerBouma/FinanceDatabase/main/compression/etfs.bz2"
NEED = ("symbol", "name", "currency", "summary", "category_group", "category", "family", "exchange", "isin")


def download() -> bytes:
    b = fetch("findb", URL, timeout=90).body
    if b[:3] != b"BZh" or len(b) < 300_000:
        raise FetchError(errors.CONTRACT, "Fon dizini beklenen biçimde değil")
    return b


def rows(b: bytes) -> Iterator[Dict[str, str]]:
    with bz2.open(io.BytesIO(b), "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        head = next(r, [])
        miss = [c for c in NEED if c not in head]
        if miss:
            raise FetchError(errors.CONTRACT, f"Fon dizininde sütun eksik: {', '.join(miss)}")
        at, n = [(c, head.index(c)) for c in NEED], len(head)
        for x in r:
            if len(x) == n:
                yield {c: x[i] for c, i in at}

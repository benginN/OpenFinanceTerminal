"""Sermaye Piyasası Kurulu: ilk halka arz için başvurmuş, sonucu bekleyen şirketlerin listesi."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..core import errors, htmlx, tr
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://spk.gov.tr/istatistikler/basvurular/ilk-halka-arz-basvurusu"


def liste_oku(t: str) -> Tuple[Optional[int], List[Tuple[str, int]]]:
    """(sayfanın güncellendiği gün, [(şirket, başvuru günü)]). Kaynak satırları numaralar: son numara satır sayısını tutmuyorsa tablo eksik okunmuştur."""
    out, son = [], 0
    for q in (q for x in htmlx.tables(t) for q in x["rows"]):
        m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(20\d\d)$", q[2].strip()) if len(q) >= 3 and q[0].strip().isdigit() else None
        if m:
            out.append((" ".join(q[1].split()), int(m.group(3)) * 10000 + int(m.group(2)) * 100 + int(m.group(1))))
            son = int(q[0])
    if not out or son != len(out):
        raise FetchError(errors.CONTRACT, f"Başvuru listesi okunamadı: {len(out)} satır, son numara {son}")
    m = re.search(r'class="tarih">\s*(\d{1,2}) (\w+) (20\d\d)', t)
    ay = tr.AYLAR.index(m.group(2)) + 1 if m and m.group(2) in tr.AYLAR else 0
    return int(m.group(3)) * 10000 + ay * 100 + int(m.group(1)) if ay else None, out


def liste() -> Tuple[Optional[int], List[Tuple[str, int]]]:
    return liste_oku(fetch("spk", URL, expect="html").text())

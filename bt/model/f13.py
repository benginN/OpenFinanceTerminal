"""Bir ABD hissesini tutan bütün kurumlar: `python3 -m bt.arac.sec13f` ile çıkarılmış özetten. Dosya program tarafından indirilmez; veri klasöründe yoksa her soru None döner."""
from __future__ import annotations

import json
import sqlite3
import zlib
from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core import paths
from . import unluler

AD = "sec13f.sqlite"


class Tutan(NamedTuple):
    d: int                              # çeyrek sonu
    n: int                              # kurum sayısı
    q: float                            # toplam adet
    once_n: Optional[int]
    once_q: Optional[float]
    top: List[Tuple[str, float]]        # (kurum, adet), en büyük 40


def var() -> bool:
    return (paths.DATA / AD).is_file()


def tutan(kod: str, ops: str = "") -> Optional[Tutan]:
    """kod: borsa kodu; ops: "" hisse, P satım, C alım opsiyonu. Aynı kodun eski ve yeni CUSIP'inden çok kurumu olan alınır."""
    if not var():
        return None
    cs = [c for c, k in unluler.kusip().items() if k == kod]
    try:
        db = sqlite3.connect(f"file:{paths.DATA / AD}?mode=ro", uri=True)
        try:
            b: Dict[str, int] = dict(db.execute("SELECT k,v FROM bilgi"))
            if b.get("bicim") != 1:
                return None
            r = max((x for c in cs for x in db.execute("SELECT n,q,on_,oq,top FROM h WHERE c=?", (f"{c}|{ops}",))), key=lambda x: x[0], default=None)
            if not r:
                return None
            top = json.loads(zlib.decompress(r[4]))
            ad = dict(db.execute(f"SELECT cik,ad FROM ad WHERE cik IN ({','.join('?' * len(top))})", [m for m, _ in top]))
            return Tutan(b["donem"], r[0], r[1], r[2], r[3], [(ad.get(m) or str(m), q) for m, q in top])
        finally:
            db.close()
    except (sqlite3.Error, zlib.error, ValueError, KeyError):
        return None

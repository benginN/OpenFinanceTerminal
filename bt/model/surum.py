"""Hisse fiyat geçmişinin sürümü.

Yeni bülten gelince, eski bir gün yeniden okununca ya da bir sermaye işlemi değişince sürüm değişir. Fiyattan hesaplanıp saklanan her sonuç
bu sürüme bağlanır; yalnız son güne bağlansaydı geçmişteki bir onarım eski sonuçların içinde kalırdı.
"""
from __future__ import annotations

import zlib

from typing import List

from ..core import cache, cal
from ..core.db import mdb

KEY = "surum:hisse"
HESAP = 5          # bir oranın ya da getirinin formülü değişince artırılır: saklanmış bütün sonuçlar yeniden hesaplanır


def last() -> int:
    """Son işlenmiş bülten günü."""
    return mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'", default=0)


def days(since: int = 0) -> List[int]:
    """Hisse fiyatı bulunan işlem günleri, eskiden yeniye. Bülten kaydı olmayan ama fiyatları duran gün de sayılır; atlansaydı dönem
    getirileri bir gün kayar, o günün değişimi ertesi güne eklenirdi."""
    ok = set(mdb.col("SELECT d FROM files WHERE src='thb' AND status='ok' AND d>=?", since))
    if ok:
        ok.update(d for d in cal.trading_days(max(since, min(ok)), max(ok)) if d not in ok and mdb.val("SELECT COUNT(*) FROM bars WHERE d=? AND src=1", d, default=0) >= 100)
    return sorted(ok)


def rev() -> str:
    """"20261224.1a2b3c4d.2": son bülten günü, fiyatların özeti, formül sürümü."""
    x = cache.read(KEY)
    return f"{last()}.{x[0] if x else 0}.{HESAP}"


def refresh() -> bool:
    """Bülten ya da sermaye işlemi yazıldıktan sonra çağrılır. Değiştiyse True."""
    n, at = mdb.tuples("SELECT COUNT(*),MAX(fetched) FROM files WHERE src='thb' AND status='ok'")[0]
    k = zlib.crc32(f"{n} {at}".encode())
    for r in mdb.tuples("SELECT code,d,typ,paid,bonus,cash,factor FROM ca ORDER BY code,d,typ"):
        k = zlib.crc32(repr(tuple(r)).encode("utf-8"), k)
    x = cache.read(KEY)
    if x and x[0] == f"{k:08x}":
        return False
    cache.write(KEY, f"{k:08x}")
    return True

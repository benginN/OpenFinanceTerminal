"""Dünya borsa fonları: ayda bir dizin; borsaların kapanışından sonra seçilmiş fonların kotasyonu, bir yıllık geçmişi ve dağıtımları."""
from __future__ import annotations

import datetime as dt

from ..core import cache, cal, errors, health, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..model import etf
from .borsalar import lane


@lane
def run(ctx) -> str:
    """Tek seferde az iş yapar: ilk kurulumda geçmiş ve dağıtımlar birkaç tura yayılır."""
    if not mdb.val("SELECT 1 FROM inst WHERE kind='US' AND grp=? LIMIT 1", etf.ABD[0]):
        ctx.again(600)
        return "ABD sembol listesi bekleniyor"
    said = []
    x = cache.read("etf:dizin")
    if not x or tr.to_date(x[0]["at"]) < cal.date() - dt.timedelta(days=30):
        said.append(etf.directory(ctx))
    q = "" if ctx.stopping else etf.close(ctx)
    if q:
        said.append("kotasyon: " + q)
    n, left = (0, 0) if ctx.stopping else etf.history(ctx)
    if n:
        said.append(f"{n} fonun geçmişi")
    m, wait = (0, 0) if ctx.stopping else etf.payouts(ctx)
    if m:
        said.append(f"{m} fonun dağıtımları")
    if left or wait:
        ctx.again(300)
        said.append(f"{left + wait} kaldı")
    old = 0 if ctx.stopping or all(map(health.closed, ("cnbc", "yahoo"))) else sum(map(len, etf.late().values()))
    if old:                                                  # kaynak yanıt verdi ama fonları göndermedi: iş tamam sayılırsa durum ışığı yanlış yere yeşil kalır
        raise FetchError(errors.TRANSIENT, f"{old} fonun son kapanışı gelmedi", source="CNBC")
    return "; ".join(said) or "yeni kapanış yok"

"""Bankaların haftalık nabzı: kredi, mevduat ve takibe düşen kredi. Kaynak TCMB'nin haftalık para ve banka istatistikleridir; bankaların toplamıdır, tek tek banka yoktur."""
from __future__ import annotations

from typing import List, Optional, Tuple

from . import kart, series

SEKTOR = "Bankacılık"
KREDI, TUKETICI, MEVDUAT = "KREDI", "KREDI.T", "MEVTL"
ORAN = (("TAKIP.O", "Bütün krediler"), ("TAKIP.OT", "Tüketici kredisi ve kart"), ("TAKIP.OI", "Ticari krediler"))
YATAY = 0.2                      # puan; oran bir yılda bundan az değiştiyse yönü yoktur


def _yil(sid: str) -> Optional[Tuple[int, float, Optional[float]]]:
    """(son hafta, değer, 52 hafta önceki değer)"""
    d, v = series.maybe(sid)
    if not d:
        return None
    return d[-1], v[-1], v[-53] if len(d) > 52 and kart.ayni_hafta(d[-1], d[-53]) else None


def ozet() -> Optional[dict]:
    """Son haftanın sayıları; kredi ya da takip serisi yoksa None."""
    k, o, m = _yil(KREDI), {s: _yil(s) for s, _ in ORAN}, _yil(MEVDUAT)
    g = {s: (kart.buyume(s, 1) or [(0, None)])[-1][1] for s in (KREDI, TUKETICI, MEVDUAT)}
    if not k or k[2] is None or g[KREDI] is None or not o["TAKIP.O"] or o["TAKIP.O"][2] is None:
        return None
    ic = [(ad, *o[s][1:]) for s, ad in ORAN[1:] if o[s] and o[s][2] is not None]
    return {"d": k[0], "kredi": k[1], "tl": (k[1] / k[2] - 1) * 100, "reel": g[KREDI], "tuketici": g[TUKETICI], "mevduat": g[MEVDUAT], "oran": o["TAKIP.O"][1], "oran0": o["TAKIP.O"][2], "ic": ic,
            "km": k[1] / m[1] * 100 if m and m[0] == k[0] and m[1] else None}


def cizgi(sid: str, reel: bool, bas: int) -> List[Tuple[int, float]]:
    """Grafik için: gerçek yıllık büyüme ya da serinin kendisi, bas gününden bugüne."""
    v = kart.buyume(sid, 1) if reel else list(zip(*series.maybe(sid)))
    return [x for x in v if x[0] >= bas]

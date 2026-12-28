"""Dünya serilerinin son günleri ve yakın vadeli emtia serilerinde vade geçişi.

Kaynağın günlük mumu bir iki gün geriden gelir; kotasyonda ise biten seansın kapanışı ve bir önceki kapanış hazırdır. Eksik günler
kotasyondan yazılır (kaynak "kotasyon"), asıl mum gelince üzerine yazılır.

Yakın vade serisi (Brent, WTI...) sözleşme bitince bir sonraki vadeye geçer. O günkü fark, fiyat değişimi değil iki vadenin farkıdır:
geçiş günü, yeni vadenin önceki kapanışıyla birlikte saklanır ve günlük değişim ona göre hesaplanır.
"""
from __future__ import annotations

import datetime as dt
import time
from typing import List, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import FetchError
from . import bars, inst, uzun

QUIET = 3 * 3600                 # bu kadar süredir işlem yoksa seans bitmiştir


def step(d: int, n: int) -> int:
    """n iş günü ileri ya da geri; her yerde tatil olan 25 Aralık ve 1 Ocak sayılmaz."""
    t, k = tr.to_date(d), 1 if n > 0 else -1
    for _ in range(abs(n)):
        t += dt.timedelta(days=k)
        while t.weekday() > 4 or (t.month, t.day) in ((12, 25), (1, 1)):
            t += dt.timedelta(days=k)
    return tr.ymd(t)


def same(a: Optional[float], b: Optional[float]) -> bool:
    return bool(a and b) and abs(a / b - 1) < 1e-6


def fill(rows: List[dict], now: Optional[float] = None) -> int:
    """rows: sym ld px prev o h l vol ts settle settle_d fut. Yazılan mum sayısını döndürür."""
    now, n, tl = now or time.time(), 0, []
    mdb.ex("DELETE FROM bars WHERE d>? AND src=?", tr.ymd(dt.datetime.fromtimestamp(now, cal.TZ)), bars.SRC["kot"])      # yarının mumu olamaz
    for x in rows:
        i = inst.iid(x["sym"])
        last = mdb.tuples("SELECT d,c FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", i) if i else None
        fut = x.get("fut")
        sd, px = (x.get("settle_d"), x.get("settle")) if fut else (x.get("ld"), x.get("px"))
        if not last or not sd or px is None:
            continue
        d0, c0 = last[0]
        if sd <= d0 or (tr.to_date(sd) - tr.to_date(d0)).days > 10:           # uzun boşluğu geçmiş işi kapatır
            continue
        out, p = [], step(sd, -1)
        # bir önceki seans: önceki kapanış son mumdan farklıysa aradaki gün eksiktir. Son fiyata eşitse kaynak onu yenilemiş, eskisi bilinmiyordur
        if d0 < p and x.get("prev") and not same(x["prev"], c0) and not same(x["prev"], px):
            out.append((p, None, None, None, x["prev"], None, None))
        if fut:
            out.append((sd, None, None, None, px, None, None))
        elif x.get("ts") and now - x["ts"] > QUIET:
            out.append((sd, x.get("o"), x.get("h"), x.get("l"), px, x.get("vol"), None))
        if out:
            n += bars.put(x["sym"], out, "kot")
            tl += [x["sym"]] if x["sym"] in uzun.TL else []
    for s in sorted(tl, key=uzun.TL.index):
        try:
            uzun.mend(inst.get(s))
        except FetchError:                    # TCMB'ye ulaşılamadı; sonraki geçmiş yenilemesinde düzelir
            pass
    return n


def before(px: float, ld: int, xs: Sequence[tuple]) -> Optional[float]:
    """Son fiyatı px, son işlem günü ld olan seanstan önceki kapanış; bilinmiyorsa None. xs: yeniden eskiye (gün, kapanış, kaynak).

    CNBC, seans bittikten bir süre sonra "önceki kapanış" alanına biten seansın kapanışını yazar ve değişim 0 görünür; o zaman mumdan bulunur."""
    xs = [x for x in xs if x[0] <= ld and x[1]]
    d = xs[0][0] if xs and same(xs[0][1], px) else ld                       # kapanışı px olan mum varsa seans onundur
    xs = [x for x in xs if x[0] < d and not (x[2] == bars.SRC["kot"] and same(x[1], px))]
    return xs[0][1] if xs and xs[0][0] >= step(d, -1) else None


# --- vade geçişi --------------------------------------------------------------------------------------------------------------
def learn(sym: str, old: Optional[str], new: Optional[str], ld: Optional[int], prev: Optional[float]) -> bool:
    """Kotasyondaki bitiş tarihi değiştiyse geçiş gününü yazar. prev: yeni vadenin önceki kapanışı."""
    if not old or not new or old == new:
        return False
    a, b = tr.ymd(old), tr.ymd(new)
    if b <= a:
        return False
    d = step(a, 1)
    mdb.ex("INSERT OR IGNORE INTO roll(sym,d,prev) VALUES(?,?,?)", sym, d, prev if ld and ld <= d else None)       # geç fark edildiyse kapanış bilinemez
    return True


def expiry(code: str, y: int, m: int) -> Optional[int]:
    """Kuralı basit olan sözleşmelerin y/m içindeki son işlem günü (tatiller hariç)."""
    if code == "BRENT":                         # ayın son iş günü; aralıkta yılbaşından önceki gün olamaz
        d = step(tr.ymd(dt.date(y + m // 12, m % 12 + 1, 1)), -1)
        return step(d, -1) if m == 12 else d
    if code == "WTI":                           # ayın 25'inden önceki üçüncü iş günü; 25'i tatilse dördüncü
        t = dt.date(y, m, 25)
        return step(tr.ymd(t), -4 if t.weekday() > 4 or m == 12 else -3)
    return None


def roll(sym: str, d: int, before: int) -> Tuple[bool, Optional[float]]:
    """(d günü vade geçişi mi, yeni vadenin önceki kapanışı). before: serideki önceki gün."""
    r = mdb.tuples("SELECT prev FROM roll WHERE sym=? AND d>? AND d<=? ORDER BY d DESC LIMIT 1", sym, before, d)
    if r:
        return True, r[0][0]
    code = sym.partition(":")[2]
    for y, m in {(d // 10000, d // 100 % 100), (before // 10000, before // 100 % 100)}:
        e = expiry(code, y, m)
        if e and before <= e < d:
            return True, None
    return False, None

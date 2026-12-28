"""Borsa İstanbul takvimi. Geçmiş için gerçek işlem günleri, gelecek için tatil tablosu."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
from typing import Optional, Set, Tuple

from . import tr

TZ = dt.timezone(dt.timedelta(hours=3), "TRT")

# Dini bayramların ilk günü; arife yarım gündür. 2015'e kadarki bütün günler XU100'ün gerçek işlem günleriyle karşılaştırıldı, hiçbiri çakışmıyor.
RAMAZAN = (19970209, 19980130, 19990119, 20000108, 20001227, 20011216, 20021205, 20031125, 20041114, 20051103, 20061023, 20071012, 20080930, 20090920, 20100909, 20110830, 20120819, 20130808, 20140728, 20150717,
           20160705, 20170625, 20180615, 20190604, 20200524, 20210513, 20220502, 20230421, 20240410, 20250330, 20260320, 20270309, 20280226, 20290214, 20300204)
KURBAN = (19970418, 19980407, 19990328, 20000316, 20010305, 20020222, 20030211, 20040201, 20050120, 20060110, 20061231, 20071220, 20081208, 20091127, 20101116, 20111106, 20121025, 20131015, 20141004, 20150924,
          20160912, 20170901, 20180821, 20190811, 20200731, 20210720, 20220709, 20230628, 20240616, 20250606, 20260527, 20270516, 20280505, 20290424, 20300413)
FIXED = {"0101": 0, "0423": 0, "0501": 2009, "0519": 0, "0715": 2017, "0830": 0, "1029": 0}      # gün: tatil olduğu ilk yıl
# Borsanın tatil olmadığı hâlde kapalı kaldığı günler: sekiz arife, köprü tatiller, 17 Ağustos 1999 depremi, yıl sonu geçişleri, kar, saldırılar, 6 Şubat 2023 depremi
SPECIAL = frozenset((19980129, 19980406, 19990118, 20000315, 20001226, 20030210, 20031124, 20060109,
                     19970422, 19980102, 19981030, 19990122, 19990401, 19990402, 19990817, 19990818, 19990819, 19990820, 19990823, 19990824, 19990825, 19991229, 19991230, 19991231, 20000313, 20000314, 20001225,
                     20010309, 20010912, 20011231, 20020104, 20031121, 20031128, 20040123, 20041230, 20041231, 20230208, 20230209, 20230210, 20230213, 20230214))

_known: Set[int] = set()      # bülteni olan, yani kesin işlem günleri
_shut: Set[int] = set()       # bülten arşivinden öğrenilen kapalı günler


def learn(days=(), shut=()) -> None:
    """Resmi bültenden öğrenilen günler tatil tablosunu ezer."""
    _known.update(days)
    _shut.update(shut)
    _shut.difference_update(_known)


@lru_cache(maxsize=None)
def _holidays(year: int) -> Tuple[frozenset, frozenset]:
    full = {year * 10000 + int(f) for f, y in FIXED.items() if year >= y}
    half = {year * 10000 + 1028}
    for table, n in ((RAMAZAN, 3), (KURBAN, 4)):
        for x in table:
            if abs(x // 10000 - year) <= 1:                              # yılbaşına taşan bayram: 31 Aralık 2006
                first = tr.to_date(x)
                full |= {tr.ymd(first + dt.timedelta(days=i)) for i in range(n)}
                half.add(tr.ymd(first - dt.timedelta(days=1)))
    return frozenset(full), frozenset(half - full)


def now() -> dt.datetime:
    return dt.datetime.now(TZ)


def today() -> int:
    return tr.ymd(now())


def date() -> dt.date:
    return now().date()


def is_trading_day(d) -> bool:
    n = tr.ymd(d)
    if n in _known:
        return True
    if n in _shut or n in SPECIAL:
        return False
    day = tr.to_date(n)
    if day.weekday() >= 5:
        return False
    return n not in _holidays(day.year)[0]


def is_half_day(d) -> bool:
    n = tr.ymd(d)
    return is_trading_day(n) and n in _holidays(n // 10000)[1]


def session(d) -> Tuple[dt.time, dt.time]:
    """Seansın açılış ve kapanış saati."""
    return dt.time(9, 40), (dt.time(12, 40) if is_half_day(d) else dt.time(18, 10))


def is_open(t: Optional[dt.datetime] = None) -> bool:
    t = t or now()
    if not is_trading_day(t.date()):
        return False
    a, b = session(t.date())
    return a <= t.time().replace(tzinfo=None) <= b


def state(t: Optional[dt.datetime] = None) -> str:
    t = t or now()
    if not is_trading_day(t.date()):
        return "tatil"
    a, b = session(t.date())
    x = t.time().replace(tzinfo=None)
    return "acilmadi" if x < a else "acik" if x <= b else "kapandi"


def prev_trading_day(d) -> int:
    day = tr.to_date(d)
    for _ in range(30):
        day -= dt.timedelta(days=1)
        if is_trading_day(day):
            return tr.ymd(day)
    raise ValueError("30 gün geriye işlem günü yok")


def next_trading_day(d) -> int:
    day = tr.to_date(d)
    for _ in range(30):
        day += dt.timedelta(days=1)
        if is_trading_day(day):
            return tr.ymd(day)
    raise ValueError("30 gün ileriye işlem günü yok")


def bulletin_time(d) -> dt.datetime:
    """Resmi gün sonu bülteninin beklendiği an."""
    close = session(d)[1]
    return dt.datetime.combine(tr.to_date(d), close, TZ) + dt.timedelta(minutes=25)


def last_expected_eod(t: Optional[dt.datetime] = None) -> int:
    """Şu an elde olması gereken en yeni gün sonu tarihi."""
    t = t or now()
    d = tr.ymd(t)
    return d if is_trading_day(d) and t >= bulletin_time(d) else prev_trading_day(d)


def trading_days(a, b):
    """[a, b] aralığındaki işlem günleri, eskiden yeniye."""
    day, end = tr.to_date(a), tr.to_date(b)
    out = []
    while day <= end:
        if is_trading_day(day):
            out.append(tr.ymd(day))
        day += dt.timedelta(days=1)
    return out

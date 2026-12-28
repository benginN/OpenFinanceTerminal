"""Yahoo Finance'in herkese açık grafik ve mali tablo servisleri. CNBC'nin kapsamadığı borsalar, toplu kapanış geçmişi, temettü, bölünme ve
yabancı şirketlerin mali tabloları buradan gelir. Resmî bir hizmet değildir; az ve seyrek istek gönderilir, olmazsa ekran elindekiyle açılır.
"""
from __future__ import annotations

import time
from bisect import bisect_left, bisect_right
from collections import Counter
from typing import Dict, List

from ..core import errors
from ..core.errors import FetchError
from ..core.http import HOSTS, NEUTRAL, Host, fetch
from .birim import MINOR, money          # noqa: F401  (dışarıdan yahoo.money diye de okunur)

SPARK = "https://query1.finance.yahoo.com/v8/finance/spark"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
SERIES = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
BATCH = 20                                                  # spark tek çağrıda en çok bu kadar kod alır
HOSTS.update({"query1.finance.yahoo.com": Host(1.0, 1, 25, NEUTRAL, cool=600), "query2.finance.yahoo.com": Host(1.0, 1, 30, NEUTRAL, cool=600)})


def spark(symbols: List[str], rng: str = "1y", iv: str = "1d") -> Dict[str, dict]:
    """{kod: {"t": [unix…], "c": [kapanış…], "prev": dönemden önceki kapanış}}; bulunamayan kod sözlükte yer almaz. Kapanış bölünmeye göre düzeltilmiştir."""
    v = fetch("yahoo", SPARK, params={"symbols": ",".join(symbols), "range": rng, "interval": iv}, expect="json").json()
    if not isinstance(v, dict) or "spark" in v:
        raise FetchError(errors.CONTRACT, "Toplu fiyat yanıtı tanınmadı")
    out = {}
    for s, x in v.items():
        t, c = (x or {}).get("timestamp") or [], (x or {}).get("close") or []
        q = [(a, float(b)) for a, b in zip(t, c) if b]
        if q:
            out[s] = {"t": [a for a, _ in q], "c": [b for _, b in q], "prev": x.get("chartPreviousClose")}
    return out


def restore(v: Dict[str, dict]) -> Dict[str, dict]:
    """spark() yanıtına kaynağın attığı günleri geri koyar; kodlar aynı borsadan ve günlük olmalı. Toplu servis, iki yanıyla aynı doğru üzerinde duran kapanışı
    yanıttan çıkarır (10,00 · 10,05 · 10,10 dizisinde ortadaki gün yoktur); önceki kapanış iki gün öncesininki olur, günlük değişim iki katı görünür.
    Kodların en az beşte birinde olan gün açık gündür. Art arda eksik günler ancak iki uç eşitse doldurulur: değilse kâğıdın işlemi durmuş olabilir."""
    n = Counter(t for x in v.values() for t in x["t"])
    days = sorted(t for t, k in n.items() if k >= max(3, len(v) / 5))
    for x in v.values():
        t, c = x["t"][:1], x["c"][:1]
        for a, p, z, q in zip(x["t"], x["c"], x["t"][1:], x["c"][1:]):
            miss = days[bisect_right(days, a + 64800):bisect_left(days, z - 64800)]                     # 18 saat: son nokta açılışın değil son işlemin saati olabilir
            if p == q or len(miss) == 1 and 0.5 < q / p < 2:
                t += miss
                c += [p + (q - p) * round((d - a) / 86400) / round((z - a) / 86400) for d in miss]
            t.append(z)
            c.append(q)
        x["t"], x["c"] = t, c
    return v


def chart(symbol: str, rng: str = "5y", iv: str = "1d", ext: bool = False) -> dict:
    """{"meta": …, "bars": [{t,o,h,l,c,v}], "div": [(t, tutar)], "split": [(t, oran)]}. Fiyatlar ana parayla, bölünmeye göre düzeltilmiş.
    meta.prev istenen dönemin başından önceki kapanıştır; rng 1d ise dünkü kapanış. rng max bütün geçmiştir; tarihle istenir, çünkü kaynak
    "range=max" sorusunda adımı kendiliğinden aya ya da çeyreğe çıkarır. ext: ABD'de seans öncesi ve kapanış sonrası mumlar da gelir; hacimleri yoktur."""
    p = {"period1": -2208988800, "period2": int(time.time())} if rng == "max" else {"range": rng}
    v = fetch("yahoo", CHART + symbol, params=dict(p, interval=iv, events="div,splits", **({"includePrePost": "true"} if ext else {})), expect="json").json()
    r = ((v.get("chart") or {}).get("result") or [None])[0]
    if not r:
        raise FetchError(errors.NOTFOUND, symbol)
    m = r.get("meta") or {}
    ccy, k = money(m.get("currency"))
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    n = lambda x: None if x is None else x / k
    bars, ts = [], r.get("timestamp") or []
    rows = [x for x in zip(ts, *(q.get(f) or [None] * len(ts) for f in ("open", "high", "low", "close", "volume"))) if x[4] and x[4] > 0]
    for (t, o, h, l, c, vol), (_, o1, *_) in zip(rows, rows[1:] + [(0, None)]):
        if o and h and l and o1 and 1.03 < max(c / h, l / c) < 10 and l / 1.03 < o1 < h * 1.03:           # kapanış günün aralığının dışında, ertesi sabah içinde: kapanış değil (yatırım ortaklığında net varlık değeri). Yüz katlık birim hatasını bars düzeltir
            continue
        if None in (o, h, l) or min(o, h, l) <= 0:
            o, h, l = o or c, h or c, l or c
        bars.append({"t": t, "o": n(o), "h": n(max(o, h, l, c)), "l": n(min(o, h, l, c)), "c": n(c), "v": vol or None})
    ev = r.get("events") or {}
    div = sorted((x["date"], x["amount"] / k) for x in (ev.get("dividends") or {}).values() if x.get("amount"))
    spl = sorted((x["date"], x["numerator"] / x["denominator"]) for x in (ev.get("splits") or {}).values() if x.get("numerator") and x.get("denominator"))
    return {"meta": {"ccy": ccy, "name": m.get("longName") or m.get("shortName") or "", "px": n(m.get("regularMarketPrice")), "prev": n(m.get("chartPreviousClose")), "ts": m.get("regularMarketTime"), "off": m.get("gmtoffset") or 0,
                     "y_high": n(m.get("fiftyTwoWeekHigh")), "y_low": n(m.get("fiftyTwoWeekLow")), "vol": m.get("regularMarketVolume"), "h": n(m.get("regularMarketDayHigh")), "l": n(m.get("regularMarketDayLow")),
                     "typ": m.get("instrumentType"), "exch": m.get("fullExchangeName") or ""}, "bars": bars, "div": div, "split": spl}


def statements(symbol: str, types: List[str]) -> Dict[str, List[tuple]]:
    """Mali tablo kalemleri: {"annualTotalAssets": [(dönem sonu yyyymmdd, değer, para birimi), …]}. Kaynakta olmayan kalem yanıtta yer almaz."""
    v = fetch("yahoo", SERIES + symbol, params={"symbol": symbol, "type": ",".join(types), "merge": "false", "period1": 493590046, "period2": int(time.time())}, expect="json", timeout=30).json()
    r = (v.get("timeseries") or {}).get("result")
    if r is None:
        raise FetchError(errors.CONTRACT, "Mali tablo yanıtı tanınmadı")
    out = {}
    for x in r:
        k = ((x.get("meta") or {}).get("type") or [""])[0]
        q = [(int(z["asOfDate"].replace("-", "")), (z.get("reportedValue") or {}).get("raw"), z.get("currencyCode") or "") for z in x.get(k) or [] if z and z.get("asOfDate")]
        q = sorted(z for z in q if z[1] is not None)
        if q:
            out[k] = q
    return out

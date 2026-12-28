"""Dünya serilerinin uzun geçmişi ve günlük kayıttaki hataların düzeltilmesi.

CNBC'nin günlük kaydı Aralık 2023'te başlar, haftalığı 2011'e iner. Daha eski günler yedek kaynaktan gelir: TCMB, ECB, FRED.
Ons altında resmî günlük kaynak kalmadı; Binance'teki altın karşılığı PAXG ile Borsa İstanbul'un ons fiyatı CNBC'nin haftalık
kapanışlarına bağlanır. 2024 sonrasında sınandı: tek başına PAXG'nin medyan hatası %0,35, bağlanınca %0,21.
"""
from __future__ import annotations

import datetime as dt
import math
import threading
import time
from bisect import bisect_left
from typing import Dict, List, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import cnbc, crypto, evds, world as wsrc

RETRY = 3 * 86400                                    # alınamayan uzun geçmiş bu kadar sonra yeniden denenir
SAPMA = 0.0035                                       # dolar/TL kapanışı TCMB kurundan bundan çok uzaksa hatalı sayılır
_ecb_mem: Tuple[float, list] = (0, [])
_ecb_lock = threading.Lock()


def friday(d: int) -> int:
    """Kaynak haftalık mumu haftanın pazar günüyle tarihler; kapanış o haftanın cumasınındır."""
    t = tr.to_date(d)
    return tr.ymd(t + dt.timedelta(days=5)) if t.weekday() == 6 else d


# --- uzun geçmiş ------------------------------------------------------------------------------------------------------------
def due(r: dict) -> bool:
    """Haftalık ya da yedek geçmiş eksik mi, yeniden denemenin zamanı geldi mi?"""
    x = cache.read("uzun:" + r["sym"])
    if x:
        return not x[0] and time.time() - x[1] > RETRY
    week = mdb.val("SELECT 1 FROM wbars WHERE inst=? LIMIT 1", r["id"])
    old = not r["meta"].get("fb") or mdb.val("SELECT 1 FROM bars WHERE inst=? AND src NOT IN (3,12,13) LIMIT 1", r["id"])
    if week and old:
        cache.write("uzun:" + r["sym"], True)
        return False
    return True


def extend(r: dict) -> bool:
    """Haftalık mumlar ve günlükten eski günler. Bir bölümü alınamazsa kalan yazılır, eksiği sonra tamamlanır."""
    from . import bars
    ok = True
    try:
        bars.put(r["sym"], [(x["d"], x["o"], x["h"], x["l"], x["c"], x["v"], None) for x in cnbc.chart(r["meta"].get("src") or r["code"], "10Y")], "cnbc", weekly=True)
    except FetchError as e:
        ok = False
        log.info("Haftalık geçmiş alınamadı %s: %s", r["sym"], e)
    try:
        fallback(r, mdb.val("SELECT MIN(d) FROM bars WHERE inst=? AND src IN (3,12,13)", r["id"], default=None) or 99999999)
    except FetchError as e:
        ok = False
        log.info("Uzun geçmiş alınamadı %s: %s", r["sym"], e)
    cache.write("uzun:" + r["sym"], ok)
    return ok


def fallback(r: dict, first: int) -> None:
    """Yedek kaynaktaki, first gününden eski kapanışlar."""
    from . import bars
    fb = r["meta"].get("fb") or ""
    if not fb:
        return
    kind, _, k = fb.partition(":")
    if kind == "fred":
        v, src = wsrc.fred(k, "1980-01-01"), "fred"
    elif kind == "evds":
        v = evds.series([k], 19900101, tr.ymd(cal.today()), "I")[k]
        v, src = (evds.fx_announced(v) if k.startswith("TP.DK.") else v), "evds"
    elif kind == "ecb":
        a, b = k.split("/")
        v, src = [], "ecb"
        for d, q in _ecb():
            x, y = 1.0 if a == "EUR" else q.get(a), 1.0 if b == "EUR" else q.get(b)
            if x and y:
                v.append((d, y / x))
    elif kind == "ons":
        v, src = _gold(r["id"]), "ons"
    else:
        return
    bars.put(r["sym"], [(d, None, None, None, x, None, None) for d, x in v if d < first], src)


def _ecb() -> list:
    global _ecb_mem
    with _ecb_lock:
        if time.time() - _ecb_mem[0] > 6 * 3600 or not _ecb_mem[1]:
            _ecb_mem = (time.time(), wsrc.ecb_history())
    return _ecb_mem[1]


def anchor(days: Dict[int, float], weeks: Dict[int, float]) -> Dict[int, float]:
    """Günlük seriyi haftalık kapanışlara bağlar: cuma haftalığın kendisidir, aradaki günler iki cumadaki oranla ölçeklenir.
    İki yanında da haftalık kapanış olmayan gün atılır."""
    ks = [(tr.to_date(d).toordinal(), math.log(weeks[d] / days[d])) for d in sorted(weeks) if days.get(d)]
    xs, out = [k for k, _ in ks], {}
    for d, v in days.items():
        x = tr.to_date(d).toordinal()
        j = bisect_left(xs, x)
        if j < len(xs) and xs[j] == x:
            out[d] = weeks[d]
        elif 0 < j < len(xs) and xs[j] - xs[j - 1] <= 16:
            (a, p), (b, q) = ks[j - 1], ks[j]
            out[d] = v * math.exp(p + (q - p) * (x - a) / (b - a))
    return out


def _gold(i: int) -> List[Tuple[int, float]]:
    weeks = {friday(d): c for d, c in mdb.tuples("SELECT d,c FROM wbars WHERE inst=? AND c>0", i)}
    if not weeks:
        raise FetchError("EMPTY", "Haftalık ons altın yok, günlük geçmiş bağlanamadı")

    def paxg():
        out, s = {}, int(dt.datetime(2020, 8, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
        while True:
            k = crypto.klines("PAXGUSDT", "1d", s)
            out.update({tr.ymd(tr.utc(x["t"])): x["c"] for x in k})
            if len(k) < 1000:
                return out
            s = (k[-1]["t"] + 86400) * 1000

    out: Dict[int, float] = {}
    err = None
    for get in (lambda: dict(evds.series(["TP.ALTINPIYASA.KAP03"], 20180101, tr.ymd(cal.today()), "I")["TP.ALTINPIYASA.KAP03"]), paxg):       # ikincisi daha doğru, üstüne yazar
        try:
            out.update(anchor(get(), weeks))
        except FetchError as e:
            err = e
            log.info("Ons altının eski günleri eksik: %s", e)
    if not out and err:
        raise err
    return sorted((d, v) for d, v in out.items() if tr.to_date(d).weekday() < 5)


# --- TL kurları -------------------------------------------------------------------------------------------------------------
TL = ("FX:USDTRY", "FX:EURTRY", "FX:GBPTRY")


def _official() -> Dict[int, float]:
    """TCMB'nin dolar kuru, alış satış ortası; açıklandığı güne göre."""
    def get():
        v = evds.series(["TP.DK.USD.A", "TP.DK.USD.S"], 20231201, tr.ymd(cal.today()), "I")
        a, b = (dict(evds.fx_announced(v[k])) for k in ("TP.DK.USD.A", "TP.DK.USD.S"))
        return [[d, (a[d] + b[d]) / 2] for d in sorted(a) if d in b]
    return dict(cache.get("kur:tcmb", 6 * 3600, get, src="TCMB EVDS", swr=False)[0])


def mend(r: dict) -> int:
    """CNBC kimi günün TL kapanışına gece yarısı ince piyasadaki kotasyonu yazar (24.12.2024: 34,78; TCMB 35,21). Ertesi gün geri dönen
    bu sıçrama oynaklığı ikiye katlar, dolar bazında getiriyi bozar. TCMB'nin 15.30 kurundan %0,35'ten çok sapan dolar kapanışı TCMB'ninkiyle
    değişir; aynı günün avro ve sterlin kuru aynı oranda düzeltilir."""
    from . import bars
    if r["sym"] not in TL:
        return 0
    usd = r["sym"] == TL[0]
    if usd:
        off = _official()
        q = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND src IN (3,12)", r["id"])
        k = {d: off[d] / c for d, c in q if d in off and abs(c / off[d] - 1) > SAPMA}
        old = cache.read("kur:oran")
        cache.write("kur:oran", sorted({**dict((old or [[]])[0]), **k}.items()), "TCMB EVDS")
    else:
        bars.ensure(TL[0])
        k = dict((cache.read("kur:oran") or [[]])[0])
    with mdb.tx() as c:
        n = sum(c.execute("UPDATE bars SET c=c*?, h=MAX(h,c*?), l=MIN(l,c*?), src=? WHERE inst=? AND d=? AND src IN (3,12)", (x, x, x, bars.SRC["tcmb"], r["id"], d)).rowcount for d, x in k.items())
    return n

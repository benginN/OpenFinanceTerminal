"""Makro seriler. Katalog config/seriler.csv; katalogda olmayan EVDS, FRED, Dünya Bankası ve IMF serileri de
doğrudan koduyla çağrılabilir: TP.DK.USD.A.YTL, FRED.DGS10, WB.TUR.NY.GDP.MKTP.CD, IMF.TUR.PCPIPCH"""
from __future__ import annotations

import csv
import datetime as dt
import math
import re
import time
from bisect import bisect_left
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cal, errors, paths, req, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.log import log
from ..sources import bist, evds, world as wsrc
from . import bonds, expr, inst

TTL = {"G": 6 * 3600, "I": 6 * 3600, "H": 12 * 3600, "A": 12 * 3600, "C": 24 * 3600, "Y": 7 * 86400}
FREQ = {"G": "Günlük", "I": "İş günü", "H": "Haftalık", "A": "Aylık", "C": "Çeyreklik", "Y": "Yıllık"}
PER_YEAR = {"G": 365, "I": 250, "H": 52, "A": 12, "C": 4, "Y": 1}
CAT: Dict[str, dict] = {}
_seedmem: Dict[int, float] = {}


def load() -> int:
    """Kataloğu okur, arama için enstrüman olarak kaydeder."""
    CAT.clear()
    with open(paths.CONFIG / "seriler.csv", encoding="utf-8") as f:
        for i, r in enumerate(csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";")):
            if len(r) < 6 or r[4] not in FREQ:
                raise ValueError(f"config/seriler.csv satırı okunamadı: {r}")
            CAT[r[0]] = {"id": r[0], "name": r[1], "grp": r[2], "unit": r[3], "freq": r[4], "src": r[5], "note": r[6] if len(r) > 6 else "", "ord": i}
    inst.upsert([{"kind": "MAC", "code": s["id"], "name": s["name"], "grp": s["grp"], "ccy": s["unit"], "meta": {"src": s["src"], "freq": s["freq"]}} for s in CAT.values()])
    return len(CAT)


def info(sid: str) -> dict:
    if not CAT:
        load()
    s = CAT.get(sid)
    if s:
        return s
    r = mdb.row("SELECT * FROM series WHERE id=?", sid)
    if r:
        return {"id": sid, "name": r["name"] or sid, "grp": r["grp"] or "", "unit": r["unit"] or "", "freq": r["freq"] or "A", "src": r["src"], "note": ""}
    if sid.startswith("TP."):
        return {"id": sid, "name": sid, "grp": "EVDS", "unit": "", "freq": "A", "src": "evds:" + sid, "note": ""}
    if sid.startswith("FRED."):
        return {"id": sid, "name": sid[5:], "grp": "FRED", "unit": "", "freq": "A", "src": "fred:" + sid[5:], "note": ""}
    for p, k in (("WB.", "wb"), ("IMF.", "imf")):
        if sid.startswith(p):
            c, _, x = sid[len(p):].partition(".")
            return {"id": sid, "name": f"{c} {x}", "grp": p[:-1], "unit": "", "freq": "Y", "src": f"{k}:{c}/{x}", "note": ""}
    raise UserError(f"“{sid}” serisi tanınmıyor", 404)


def register(sid: str, name: str, freq: str, unit: str = "", grp: str = "EVDS") -> None:
    """Katalog dışı seriyi adıyla birlikte tanıtır (EVDS gezgininden seçilenler)."""
    if sid in CAT:
        return
    src = "evds:" + sid if sid.startswith("TP.") else "fred:" + sid[5:] if sid.startswith("FRED.") else ""
    if not src:
        raise UserError("Bu kod kaydedilemiyor")
    mdb.ex("INSERT INTO series(id,name,unit,freq,src,grp) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, freq=excluded.freq", sid, name, unit, freq, src, grp)
    inst.upsert([{"kind": "MAC", "code": sid, "name": name, "grp": grp, "ccy": unit, "meta": {"src": src, "freq": freq}}])


def _fetch(s: dict, since: int) -> List[Tuple[int, float]]:
    k, _, c = s["src"].partition(":")
    end = tr.ymd(cal.today())
    if k == "evds":
        return evds.series([c], since or 19900101, end + (100 if s["freq"] in "ACY" else 0) if (end // 100 % 100) < 12 else end, s["freq"], "avg", settings.get("evds_key"))[c]
    if k == "fred":
        return wsrc.fred(c, tr.iso(since) if since else "1960-01-01")
    if k == "wb":
        a, b = c.split("/")
        return [(y * 10000 + 1231, v) for y, v in wsrc.worldbank(a, b, 60)]
    if k == "imf":
        a, b = c.split("/")
        return sorted((int(y) * 10000 + 1231, float(v)) for y, v in wsrc.imf(b).get(a, {}).items())
    if c == "tlref":
        return [(x["d"], x["v"]) for x in bist.tlref_history()]
    raise UserError(f"Seri kaynağı tanınmıyor: {s['src']}")


def _kept(s: dict) -> dict:
    """Depodaki kayıt. Katalogda serinin kaynağı değiştiyse boş döner: eldeki gözlemler başka bir serinindir."""
    r = mdb.row("SELECT last_d, updated, src FROM series WHERE id=?", s["id"]) or {}
    return {} if r.get("src") and r["src"] != s["src"] else r


def ensure(sid: str, force: bool = False) -> None:
    """Seri bayatsa yeniler. Ekran, elde veri varsa beklemez: yenisi arkada iner, gelince ekran tazelenir."""
    s = info(sid)
    if s["src"].startswith("="):
        return
    r = _kept(s)
    if not force and r.get("updated") and time.time() - r["updated"] < TTL[s["freq"]]:
        return
    have = bool(r.get("last_d"))
    try:
        req.run("seri:" + sid, lambda: _load(s), wait=0 if have and not force else 9, again=0 if force else 300)
    except FetchError as e:
        if not have:
            raise
        log.info("%s serisi yenilenemedi, eldeki kullanılıyor: %s", sid, e)


def _load(s: dict) -> bool:
    """Seriyi indirip yazar. Dönen: gözlemlerde değişiklik var mı."""
    sid = s["id"]
    r = _kept(s)
    since = 0
    if r.get("last_d") and r.get("updated"):        # revizyonlar için geriye pay bırakılır
        since = max(19900101, r["last_d"] - (10000 if s["freq"] in "ACY" else 100 if r["last_d"] // 100 % 100 > 1 else 8900))
    v = _fetch(s, since)
    if not v and not since:
        raise FetchError(errors.EMPTY, sid, source=s["src"])
    sig = lambda: mdb.tuples("SELECT COUNT(*),MAX(d),SUM(v) FROM obs WHERE id=?", sid)[0]
    old = sig()
    with mdb.tx() as c:
        if not r:
            c.execute("DELETE FROM obs WHERE id=?", (sid,))
            c.execute("DELETE FROM series WHERE id=?", (sid,))
        c.executemany("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", [(sid, d, x) for d, x in v])
        c.execute("""INSERT INTO series(id,name,unit,freq,src,grp,last_d,updated) VALUES(?,?,?,?,?,?,?,?)
                     ON CONFLICT(id) DO UPDATE SET last_d=MAX(COALESCE(last_d,0),excluded.last_d), updated=excluded.updated""",
                  (sid, s["name"], s["unit"], s["freq"], s["src"], s["grp"], v[-1][0] if v else (r.get("last_d") or 0), time.time()))
    return sig() != old


def _shift(d: int, years: int) -> int:
    return d - years * 10000


def _derived(s: dict) -> Tuple[List[int], List[float]]:
    m = re.match(r"^=(yoy|mom|sum12)\(([\w.]+)\)$", s["src"])
    if m:
        d, v = get(m.group(2))
        f = m.group(1)
        out = []
        n = PER_YEAR[info(m.group(2))["freq"]]
        for i in range(len(d)):
            if f == "mom":
                if i:
                    out.append((d[i], (v[i] / v[i - 1] - 1) * 100 if v[i - 1] else None))
            elif f == "sum12":
                if i >= n - 1:
                    out.append((d[i], math.fsum(v[i - n + 1:i + 1])))
            else:
                t = _shift(d[i], 1)
                j = bisect_left(d, t)
                if j < len(d) and n >= 52:            # hafta ve gün: en yakın kayıt
                    j = min((q for q in (j - 1, j) if q >= 0), key=lambda q: abs((tr.to_date(d[q]) - tr.to_date(t if t % 10000 != 229 else t - 1)).days))
                    if abs((tr.to_date(d[j]) - tr.to_date(t if t % 10000 != 229 else t - 1)).days) > 6:
                        continue
                elif j >= len(d) or d[j] != t:
                    continue
                if v[j]:
                    out.append((d[i], (v[i] / v[j] - 1) * 100))
        out = [x for x in out if x[1] is not None]
        return [x[0] for x in out], [x[1] for x in out]
    t = expr.parse(s["src"][1:])
    names = expr.symbols(t)
    data = {}
    for n in names:
        if n in CAT or n.startswith("TP."):
            data[n] = get(n)
        else:
            from . import bars
            data[n] = bars.closes(n)
    slow = max(names, key=lambda n: -PER_YEAR.get(info(n)["freq"], 365) if n in CAT else -365)
    from .bars import asof
    fs = {n: asof(d, v, 45 if n in CAT and info(n)["freq"] in "ACY" else 12) for n, (d, v) in data.items()}
    out = [(d, expr.value(t, lambda n: fs[n](d))) for d in data[slow][0]]
    return [d for d, v in out if v is not None], [v for _, v in out if v is not None]


def get(sid: str, start: int = 0, end: int = 99999999) -> Tuple[List[int], List[float]]:
    """(günler, değerler). Eldeki veri bayatsa önce yenilemeyi dener."""
    s = info(sid)
    if s["src"].startswith("="):
        d, v = _derived(s)
        i, j = bisect_left(d, start), bisect_left(d, end + 1)
        return d[i:j], v[i:j]
    ensure(sid)
    rs = mdb.tuples("SELECT d,v FROM obs WHERE id=? AND d BETWEEN ? AND ? ORDER BY d", sid, start, end)
    return [r[0] for r in rs], [r[1] for r in rs]


def maybe(sid: str, start: int = 0, end: int = 99999999) -> Tuple[List[int], List[float]]:
    """Ekranın asıl konusu olmayan seri: okunamazsa boş döner ve eksikliği ekranda yazar, ekranı kapatmaz."""
    try:
        d, v = get(sid, start, end)
    except (FetchError, UserError) as e:
        log.info("%s okunamadı: %s", sid, e)
        req.gap(info(sid)["name"] if sid in CAT else sid)
        return [], []
    return d, v


def last(sid: str, optional: bool = False) -> Optional[dict]:
    """Son değer, bir önceki ve bir yıl önceki. optional: seri okunamazsa ekran kapanmaz, None döner."""
    d, v = (maybe if optional else get)(sid)
    if not d:
        return None
    j = bisect_left(d, _shift(d[-1], 1))
    return {"id": sid, "d": d[-1], "v": v[-1], "prev": v[-2] if len(v) > 1 else None, "prev_d": d[-2] if len(d) > 1 else None, "y": v[j] if j < len(d) - 1 else None,
            "min5": min(v[bisect_left(d, _shift(d[-1], 5)):]), "max5": max(v[bisect_left(d, _shift(d[-1], 5)):]), **{k: info(sid)[k] for k in ("name", "unit", "freq", "grp")}}


# --- faizin türü -------------------------------------------------------------------------------------------
# TCMB haftalık mevduat ve kredi faizini yıllık BİLEŞİK yayımlar (metaveri: mevduatta ((1 + a·b/365)^(365/b) − 1), kredide efektif
# yıllık faiz). Politika faizi, fonlama maliyeti ve TLREF ise yıllık basittir.
COMPOUND = ("evds:TP.TRY.MT", "evds:TP.USD.MT", "evds:TP.EUR.MT", "evds:TP.KTF")
TERM = 32                     # TL mevduatta olağan vade, gün


def compounded(sid: str) -> bool:
    return info(sid)["src"].startswith(COMPOUND)


def simple(sid: str, v: float, n: int) -> float:
    """Serideki yıllık faizin n günlük vadede basit karşılığı, %."""
    return bonds.simple(v, n) if compounded(sid) else v


def effective(sid: str, v: float) -> float:
    """Serideki yıllık faizin yıllık bileşik karşılığı, %. Gecelik faiz her gün, politika faizi her hafta yeniden yatırılmış sayılır."""
    return v if compounded(sid) else bonds.compound(v, 7 if sid == "POLITIKA" else 1)


def deposit(d: Sequence[int], v: Sequence[float], end: int, cut: float = 0.0, sid: str = "MEVDUAT3A") -> Tuple[List[int], List[float]]:
    """TL mevduatta duran paranın gün gün değeri, ilk gün 100. Faiz haftalık ortalamayı izler, her vadede anaparaya katılır.
    cut: her vadenin faizinden kesilen stopaj, %."""
    od, ov, x = [], [], 100.0
    for i, a in enumerate(d):
        t, z = tr.to_date(a), tr.to_date(d[i + 1] if i + 1 < len(d) else end)
        k = (1 + simple(sid, v[i], TERM) * (1 - cut / 100) * TERM / 36500) ** (1 / TERM)
        while t < z:
            od.append(tr.ymd(t))
            ov.append(x)
            x *= k
            t += dt.timedelta(days=1)
    return (od + [max(end, d[-1])], ov + [x]) if d else ([], [])


def _seed() -> Dict[int, float]:
    """Programla gelen TÜFE listesi: kaynağa hiç ulaşılamayan yeni kurulumda bile reel hesaplar yapılabilsin."""
    if not _seedmem:
        try:
            with open(paths.CONFIG / "tufe.csv", encoding="utf-8") as f:
                _seedmem.update((int(a), float(b)) for a, b in (ln.strip().split(";") for ln in f if ln[:1].isdigit()))
        except (OSError, ValueError) as e:
            log.warning("config/tufe.csv okunamadı: %s", e)
    return _seedmem


def cpi_index() -> Dict[int, float]:
    """{202611: 4530.7}. Seri indirilememişse programla gelen liste; o da yoksa boş."""
    try:
        d, v = get("TUFE")
        if d:
            return {x // 100: y for x, y in zip(d, v)}
    except (FetchError, UserError) as e:
        log.info("TÜFE okunamadı, programla gelen liste kullanılıyor: %s", e)
    ix = _seed()
    now = cal.today()
    if not ix or (now // 10000 - max(ix) // 100) * 12 + now // 100 % 100 - max(ix) % 100 > 2:          # en çok iki ay geriden gelir
        req.gap("TÜFE")
    return dict(ix)


def _next(ym: int, n: int = 1) -> int:
    i = ym // 100 * 12 + ym % 100 - 1 + n
    return i // 12 * 100 + i % 12 + 1


def cpi_expected() -> Dict[int, float]:
    """TCMB Piyasa Katılımcıları Anketi'nin aylık TÜFE beklentisi, %: {202612: 0.79}. Yalnız depodan; aynı ay için en yeni anket geçerlidir."""
    out: Dict[int, Tuple[int, float]] = {}
    for h, k in enumerate(("BEKAY", "BEKAY1", "BEKAY2")):          # içinde bulunulan ay, bir ve iki ay sonrası
        for d, v in mdb.tuples("SELECT d,v FROM obs WHERE id=? ORDER BY d DESC LIMIT 6", k):
            m = _next(d // 100, h)
            if m not in out or out[m][0] < d:
                out[m] = (d, v)
    return {m: v for m, (_, v) in out.items()}


def cpi_at(ym: int) -> Optional[float]:
    """Ay sonu TÜFE endeksi. Yayımlanmamış ay anketin aylık beklentisiyle, o da yoksa son üç ayın hızıyla uzatılır; seri hiç yoksa None."""
    ix = cpi_index()
    if ym in ix:
        return ix[ym]
    if not ix or ym < min(ix):
        return None
    m = max(ix)
    q = _next(m, -3)
    if ym < m or ym > _next(m, 6) or q not in ix:
        return None
    x, pace, exp = ix[m], (ix[m] / ix[q]) ** (1 / 3), cpi_expected()
    while m < ym:
        m = _next(m)
        x *= 1 + exp[m] / 100 if m in exp else pace
    return x


def cpi_note() -> str:
    """Bugünün parasına çeviren ekranların dipnotu: hangi aylar henüz açıklanmadı ve neyle tamamlandı."""
    ix = cpi_index()
    now = cal.today() // 100
    if not ix or max(ix) >= now:
        return ""
    ms, m, exp = [], max(ix), cpi_expected()
    while m < now:
        m = _next(m)
        ms.append((m, exp.get(m)))
    a = [f"{tr.month(x)} (%{tr.fmt(v, 2)})" for x, v in ms if v is not None]
    b = [tr.month(x) for x, v in ms if v is None]
    return f"Son açıklanan TÜFE {tr.month(max(ix))} ayının." + (f" {', '.join(a)} için TCMB anketinin beklentisi kullanıldı." if a else "") + (f" {', '.join(b)} son üç ayın hızıyla uzatıldı." if b else "")


def cpi_daily(ay: Optional[Callable[[int], Optional[float]]] = None):
    """Gün → TÜFE endeksi. Ay sonları arasında üstel ara değer. ay: başka bir aylık endeksin işlevi (ABD TÜFE'si)."""
    memo: Dict[int, Optional[float]] = {}

    def at(ym):
        if ym not in memo:
            memo[ym] = (ay or cpi_at)(ym)
        return memo[ym]

    def f(d: int) -> Optional[float]:
        ym = d // 100
        p = ym - 1 if ym % 100 > 1 else ym - 89
        a, b = at(p), at(ym)
        if a is None or b is None:
            return b
        return a * (b / a) ** min(1.0, (d % 100) / 30.0)
    return f

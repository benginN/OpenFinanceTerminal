"""VİOP hesapları: dayanak eşleme, sözleşme büyüklüğü, ima edilen faiz, opsiyon zinciri, örtük oynaklık, azami sızı.

Sözleşme büyüklükleri ve kod kuralları Borsa İstanbul VİOP Prosedürü'nden (30.PRO.01, sürüm 64) alındı; bültendeki
hacim ÷ (adet × fiyat) aynı sayıları verir. TM_ ile başlayan kodlar esnek sözleşmelerdir: vadeyi ve kullanım fiyatını taraflar belirler.
Sonu N1, N2 olanlar sermaye artırımı sonrası uyarlanmış sözleşmelerdir; büyüklükleri bültenden bulunur. Nakit temettüde uyarlama yapılmaz.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
from bisect import bisect_left
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cache, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from . import bars, bonds, series, stats

GROUPS = ("Endeks", "Döviz", "Maden", "Pay", "Faiz ve enerji")


def _u(spot: str, name: str, grp: int, size: Optional[float], usd: bool = False, scale: float = 1) -> dict:
    return {"spot": spot, "name": name, "grp": GROUPS[grp], "size": size, "usd": usd, "scale": scale}


# size: sözleşme kaç birim dayanağı temsil eder. usd: fiyat dolarlı, kâr zarar TL. scale: kullanım fiyatı ve prim kaç birim için yazılır
UND: Dict[str, dict] = {
    "D_XU030D": _u("IDX:XU030", "BIST 30", 0, 10), "D_XLBNKD": _u("IDX:XLBNK", "BIST Likit Banka", 0, 10), "D_X10XBD": _u("IDX:X10XB", "BIST Banka Dışı Likit 10", 0, 10),
    "D_XSD25D": _u("IDX:XSD25", "BIST Sürdürülebilirlik 25", 0, 10), "D_SASX10": _u("", "Saraybosna SASX 10", 0, 1),
    "D_USDTRY": _u("FX:USDTRY", "Dolar/TL", 1, 1000), "USDTRYP": _u("FX:USDTRY", "Dolar/TL, fiziki teslim", 1, 1000), "D_USDTRYK": _u("FX:USDTRY", "Dolar/TL", 1, 1000, scale=1000),
    "USDTRYKP": _u("FX:USDTRY", "Dolar/TL, fiziki teslim", 1, 1000, scale=1000),
    "D_EURTRY": _u("FX:EURTRY", "Avro/TL", 1, 1000), "D_RUBTRY": _u("FX:RUBTRY", "Rus rublesi/TL", 1, 100000), "D_CNHTRY": _u("FX:CNYTRY", "Çin yuanı/TL", 1, 10000),
    "D_EURUSD": _u("FX:EURUSD", "Avro/dolar", 1, 1000, True), "D_GBPUSD": _u("FX:GBPUSD", "Sterlin/dolar", 1, 1000, True),
    "D_XAUTRY": _u("CMD:GRAMALTIN", "Altın, TL/gram", 2, 1), "D_XAUUSD": _u("CMD:XAUUSD", "Altın, dolar/ons", 2, 1, True), "D_XAGUSD": _u("CMD:XAGUSD", "Gümüş, dolar/ons", 2, 10, True),
    "D_XPTUSD": _u("CMD:XPTUSD", "Platin, dolar/ons", 2, 1, True), "D_XPDUSD": _u("CMD:XPDUSD", "Paladyum, dolar/ons", 2, 1, True), "D_XCUUSD": _u("", "Bakır, dolar/ton", 2, 0.1, True),
    "D_TLREF1M": _u("", "TLREF, 1 aylık", 4, 1e6 * 30 / 360 * 0.01),
}
OPT_OF = {"D_USDTRY": "D_USDTRYK", "USDTRYP": "USDTRYKP"}              # vadelisi ile opsiyonu ayrı kodlu dayanak
FUT_OF = {v: k for k, v in OPT_OF.items()}
MAIN = {q["spot"]: u for u, q in reversed(list(UND.items())) if q["spot"] and u not in ("USDTRYP", "D_USDTRYK", "USDTRYKP")}


_AY_KODU = {f"{i:02d}" for i in range(1, 13)}


def und(u: str) -> dict:
    """Dayanak kodunun künyesi; tablodakiler dışındakiler paydır."""
    if u in UND:
        return UND[u]
    if u.startswith("D_ELCBAS"):
        k = u[8:]
        return _u("", "Elektrik baz yükü, " + ("yıllık" if k == "Y" else f"{k[1:]}. çeyrek" if k[:1] == "Q" else tr.lower(tr.AYLAR[int(k) - 1]) if k in _AY_KODU else k), 4, None)
    m = re.match(r"^(TR[TBD]\w{9})_", u)
    if m:
        return _u("BOND:" + m.group(1), m.group(1) + " tahvili", 4, 1000)
    return _u("EQ:" + u, u, 3, 100)


def und_of(sym: str) -> Optional[str]:
    """Enstrüman → vadeli dayanak kodu: IDX:XU030 → D_XU030D, EQ:THYAO → THYAO. Sözleşme olup olmadığına bakmaz."""
    return MAIN.get(sym) or (sym[3:] if sym.startswith("EQ:") else None)


def flex(code: str) -> bool:
    return code.startswith("TM_")


def adjusted(code: str) -> bool:
    return re.search(r"\dN\d$", code) is not None


# --- depodan okuma -------------------------------------------------------------------------------------------
# Bellektekiler (sürüm, değer) çiftidir ya da anahtarında sürüm vardır; sürüm rev()'dir
_days: Tuple[Optional[tuple], List[int]] = (None, [])
_day: Dict[tuple, List[dict]] = {}
_adj: Dict[tuple, float] = {}
_iv: Tuple[Optional[tuple], Dict[str, dict]] = (None, {})
_sp: Tuple[Optional[tuple], Dict[str, Dict[int, float]]] = (None, {})
_lock, _ivlock = threading.Lock(), threading.Lock()


def rev() -> tuple:
    """Bülten arşivinin sürümü: yeni ya da geriden bir gün gelince de, eski bir gün yeniden okununca da değişir."""
    global _days
    k = (mdb.val("SELECT MAX(d) FROM viop"),) + tuple(mdb.tuples("SELECT COUNT(*),MAX(fetched) FROM files WHERE src='viop'")[0])
    if k != _days[0]:
        _days = (k, [r[0] for r in mdb.tuples("SELECT DISTINCT d FROM viop ORDER BY d")])
    return k


def days() -> List[int]:
    rev()
    return _days[1]


def day_before(d: int, n: int) -> Optional[int]:
    """d'den en az n takvim günü önceki son bülten; bir haftadan fazla sapıyorsa None."""
    t = tr.ymd(tr.to_date(d) - dt.timedelta(days=n))
    q = next((x for x in reversed(days()) if x <= t), None)
    return q if q and (tr.to_date(t) - tr.to_date(q)).days <= 7 else None


def _adj_size(u: str, code: str) -> Optional[float]:
    """Uyarlanmış sözleşmenin büyüklüğü: bültendeki hacim ÷ (adet × fiyat). Borsa tam sayıya yuvarlar."""
    k = (_days[0], u, code[-2:])
    if k not in _adj:
        r = mdb.tuples("SELECT val/vol/vwap FROM viop WHERE code LIKE ? AND typ='F' AND vol>0 AND vwap>0 ORDER BY vol DESC LIMIT 9", f"F_{u}____{code[-2:]}")
        v = stats.median([x[0] for x in r if x[0]])
        _adj[k] = float(round(v)) if v else 0.0
    return _adj[k] or None


def size(u: str, code: str = "") -> Optional[float]:
    return _adj_size(u, code) if code and adjusted(code) else und(u)["size"]


def day(d: int) -> List[dict]:
    """Bir günün bütün sözleşmeleri; n vadeye kalan gün, flex esnek mi, size büyüklük."""
    k = (_days[0], d)
    r = _day.get(k)
    if r is None:
        r = mdb.rows("SELECT * FROM viop WHERE d=?", d)
        for x in r:
            x["n"] = (tr.to_date(x["expiry"]) - tr.to_date(d)).days
            x["flex"], x["size"] = flex(x["code"]), size(x["und"], x["code"])
        with _lock:
            while len(_day) >= 12:
                _day.pop(next(iter(_day)))
            _day[k] = r
    return r


def futs(u: str, d: int, every: bool = False) -> List[dict]:
    """Dayanağın o günkü vadeli sözleşmeleri, vade sırasıyla. every: esnek ve uyarlanmış olanlar da."""
    return sorted((x for x in day(d) if x["und"] == u and x["typ"] == "F" and x["settle"] and (every or not x["flex"] and not adjusted(x["code"]))), key=lambda x: x["expiry"])


# --- vadeli --------------------------------------------------------------------------------------------------
def ann(f: Optional[float], s: Optional[float], n: int) -> Optional[float]:
    """İki fiyat arasındaki farkın yıllık bileşik karşılığı, %: (F/S)^(365/n) − 1."""
    return None if not f or not s or n <= 0 or f <= 0 or s <= 0 else ((f / s) ** (365 / n) - 1) * 100


def pick(fs: Sequence[dict], lo: int = 20, aim: int = 45) -> Optional[dict]:
    """İma edilen faizin okunacağı sözleşme: o gün işlem görenlerden 45 güne en yakını. İşlem olmayan günde uzlaşma bir önceki günün fiyatıdır, spotla kıyaslanmaz;
    vadesine 20 günden az kalanda küçük fiyat farkı yıllığa çevrilince şişer."""
    return min((x for x in fs if x["n"] >= lo and x["vol"]), key=lambda x: abs(x["n"] - aim), default=None)


PAIR = ("Döviz", "Maden")


def carry(u: str, fs: Sequence[dict], s: Optional[float] = None, div: Callable[[int], float] = lambda e: 0.0) -> Optional[dict]:
    """Vadelilerden okunan yıllık taşıma, %: {a, n: gün, x: sözleşme, y: yakın sözleşme}. div(vade): o güne dek düşecek temettü.
    Pay ve endekste spot vadeliyle birlikte kapanır, pick() ile seçilen vade spotla kıyaslanır. Kur ve madende eldeki spot kapanışı başka saattedir;
    yıllığa çevrilince günlük oynamayı 2–14 katına çıkardığı ölçüldü. Orada iki vadenin farkı okunur: arası en az 25 gün, ortası 45 güne en yakın çift."""
    if und(u)["grp"] not in PAIR:
        x = pick(fs)
        a = ann(x["settle"] + div(x["expiry"]), s, x["n"]) if x and s else None
        return None if a is None else {"a": a, "n": x["n"], "x": x, "y": None}
    p = [x for x in fs if x["n"] >= 5 and x["vol"]]
    c = min(((abs((a["n"] + b["n"]) / 2 - 45), i, j) for i, a in enumerate(p) for j, b in enumerate(p) if b["n"] - a["n"] >= 25), default=None)
    if not c:
        return None
    y, x = p[c[1]], p[c[2]]
    return {"a": ann(x["settle"], y["settle"], x["n"] - y["n"]), "n": (x["n"] + y["n"]) / 2, "x": x, "y": y}


def spot_hist(u: str) -> Dict[int, float]:
    """Kur ve madende vadeli kapanışındaki spot: en yakın vade, taşıma kadar geriye indirgenir. Dolar/TL'de vadesi dolan 38 sözleşmenin resmi uzlaşmasından
    medyan sapması %0,04; depodaki gece kapanışınınki %0,14."""
    global _sp
    now = rev()
    if _sp[0] != now:
        us = [k for k, q in UND.items() if q["grp"] in PAIR and k not in FUT_OF]
        by: Dict[Tuple[str, int], List[dict]] = {}
        for k, d, e, px, v in mdb.tuples(f"SELECT und,d,expiry,settle,vol FROM viop WHERE typ='F' AND vol>0 AND settle>0 AND code NOT LIKE 'TM%' AND und IN ({','.join('?' * len(us))}) ORDER BY d,expiry", *us):
            by.setdefault((k, d), []).append({"n": (tr.to_date(e) - tr.to_date(d)).days, "settle": px, "vol": v, "expiry": e})
        h: Dict[str, Dict[int, float]] = {}
        for (k, d), fs in by.items():
            c, f = carry(k, fs), next((x for x in fs if x["n"] > 0), None)
            if c and f and c["a"] is not None:
                h.setdefault(k, {})[d] = f["settle"] / (1 + c["a"] / 100) ** (f["n"] / 365)
        _sp = (now, h)
    return _sp[1].get(FUT_OF.get(u, u), {})


def spot_at(u: str, start: int) -> Callable[[int], Optional[float]]:
    """Dayanağın o günkü spotu; kaynağa gitmez. Pay ve endekste ham kapanış, kur ve madende vadeli kapanışındaki spot (spot_hist), o yoksa depodaki kapanış."""
    q, raw = und(u), lambda d: None
    if q["spot"]:
        try:
            h = bars.hist(q["spot"], start, adj="none", fresh=False)
            raw = bars.asof(h["d"], h["c"], 6)
        except (FetchError, UserError):
            pass
    if q["grp"] not in PAIR:
        return raw
    z = spot_hist(u)
    return lambda d: z.get(d) or raw(d)


def usd_yields(d: int) -> List[Tuple[float, float]]:
    """O günkü ABD Hazine eğrisi: [(yıl, yıllık bileşik %)]. Kaynak yarı yıllık bileşik yazar; vadelinin ima ettiği faiz yıllık bileşik olduğundan ona çevrilir."""
    out = []
    for t, k in [(1 / 12, "US1M")] + bonds.CURVES["USD"]:
        try:
            h = bars.hist("RT:" + k, tr.ymd(tr.to_date(d) - dt.timedelta(days=20)), fresh=False)
        except (FetchError, UserError):
            continue
        y = bars.asof(h["d"], h["c"])(d)
        if y is not None:
            out.append((t, ((1 + y / 200) ** 2 - 1) * 100))
    return out


def implied_tl(u: str, d: int, s: Optional[float], own: Callable[[float], Optional[float]]) -> List[Tuple[int, float]]:
    """Vadelilerin ima ettiği TL faizi: [(vadeye kalan gün, yıllık bileşik %)] = (1 + taşıma) × (1 + dayanağın kendi faizi) − 1. s: spot, own: yıl → dolarda ABD faizi.
    Yalnız o gün işlem gören ve en az 20 günü kalan vadeler; ötekilerin uzlaşma fiyatı eskidir ya da küçük fiyat farkını yıllığa şişirir."""
    out = []
    for x in futs(u, d):
        a, f = ann(x["settle"], s, x["n"]) if x["n"] >= 20 and x["vol"] else None, own(x["n"] / 365)
        if a is not None and f is not None:
            out.append((x["n"], ((1 + a / 100) * (1 + f / 100) - 1) * 100))
    return out


def tick(px: float) -> float:
    """Pay vadelisinde en küçük fiyat adımı (Prosedür, Ek-1 B)."""
    return 0.01 if px < 100 else 0.05 if px < 500 else 0.1 if px < 1000 else 0.25 if px < 2500 else 0.5


def reading(dp: Optional[float], doi: Optional[float]) -> str:
    """Fiyat ile açık pozisyonun birlikte okunuşu."""
    if not dp or not doi:
        return ""
    return ("yeni alım" if doi > 0 else "satış kapanıyor") if dp > 0 else ("yeni satış" if doi > 0 else "alış kapanıyor")


# --- opsiyon -------------------------------------------------------------------------------------------------
def ivol(cp: str, px: Optional[float], f: float, k: float, t: float, r: float) -> Optional[float]:
    """Vadeli fiyat f üzerinden örtük oynaklık (ondalık). stats.black üzerinde Newton; ıraksarsa stats.implied."""
    if not px or t <= 0 or f <= 0 or k <= 0:
        return None
    w = 1 if cp == "C" else -1
    if px <= max(0.0, w * (f - k)) * math.exp(-r * t) * (1 + 1e-9):
        return None
    v = min(4.0, max(0.05, math.sqrt(2 * abs(math.log(f / k)) / t)))
    for _ in range(14):
        q = stats.black(cp, f, k, t, v, r, fut=True)
        if q["vega"] <= 1e-12 * f:
            break
        dv = (q["px"] - px) / (q["vega"] * 100)
        v -= max(-0.6, min(0.6, dv))
        if v <= 1e-4 or v > 8:
            break
        if abs(dv) < 1e-7:
            return v
    return stats.implied(cp, px, f, k, t, r, fut=True)


def parity(pairs: Iterable[Tuple[float, float, float]], df: float) -> Optional[float]:
    """Aynı kullanım fiyatlı alım ve satımın farkındaki vadeli fiyat: F = K + (C − P) ÷ iskonto. Paraya en yakın beş fiyatın medyanı."""
    p = sorted(((abs(c - q), k + (c - q) / df) for k, c, q in pairs if c and q), key=lambda x: x[0])[:5]
    return stats.median([x[1] for x in p]) if p else None


def max_pain(rows: Iterable[dict]) -> Optional[float]:
    """Vade sonunda opsiyon alanlara ödenecek toplamı en küçük yapan kullanım fiyatı. rows: {strike, cp, oi}."""
    rs = [(r["strike"], r["cp"], r["oi"]) for r in rows if r["oi"]]
    if len({k for k, _, _ in rs}) < 3:
        return None
    pay = lambda s: math.fsum(q * max(0.0, s - k if cp == "C" else k - s) for k, cp, q in rs)
    return min(sorted({k for k, _, _ in rs}), key=pay)


def at_money(side: Sequence[Tuple[float, Optional[float]]], f: float) -> Optional[float]:
    """Kullanım fiyatı–oynaklık noktalarından f'deki değer; f iki yanından sarılmıyorsa en yakın nokta %5 içindeyse o."""
    p = sorted((k, v) for k, v in side if v)
    lo, hi = [q for q in p if q[0] <= f], [q for q in p if q[0] >= f]
    if lo and hi:
        (a, x), (b, y) = lo[-1], hi[0]
        return x if a == b else x + (y - x) * (f - a) / (b - a)
    q = min(p, key=lambda q: abs(q[0] / f - 1), default=None)
    return q[1] if q and abs(q[0] / f - 1) < 0.05 else None


def const_mat(pts: Sequence[Tuple[int, float]], n: int = 30) -> Optional[float]:
    """Vadeleri farklı oynaklıklardan n güne: toplam varyans vadeye göre doğrusal. Tek yanda kalıyorsa en yakın vade."""
    p = sorted((a, v) for a, v in pts if v and a > 0)
    if not p:
        return None
    lo, hi = [q for q in p if q[0] <= n], [q for q in p if q[0] >= n]
    if not lo or not hi or lo[-1][0] == hi[0][0]:
        return (hi[0] if hi else lo[-1])[1]
    (a, x), (b, y) = lo[-1], hi[0]
    w = x * x * a + (y * y * b - x * x * a) * (n - a) / (b - a)
    return math.sqrt(w / n) if w > 0 else None


def discount(d: int) -> Callable[[float], float]:
    """O günün iskonto çarpanı: TL verim eğrisi; o gün bülten yoksa TLREF."""
    f = bonds.fit(d) if d in bonds.days() else None
    if f:
        return f.df
    ds, v = tlref()
    r = bars.asof(ds, v)(d) or 0.0
    return lambda t: 1 / (1 + r / 100 / 365) ** (t * 365)


def tlref() -> Tuple[List[int], List[float]]:
    """TLREF'in depodaki geçmişi; okunamazsa boş."""
    try:
        return series.get("TLREF")
    except (FetchError, UserError):
        return [], []


def _expiry(rows: Sequence[dict], k: float, df: float, fut: Optional[float], t: float) -> dict:
    """Tek vadenin zinciri. Fiyatlar bir birim dayanağa indirgenir (k: ölçek)."""
    ks: Dict[float, Dict[str, dict]] = {}
    for x in rows:
        ks.setdefault(x["strike"] / k, {})[x["cp"]] = x
    r = -math.log(df) / t if t > 0 else 0.0
    f, how = parity(((q, v["C"]["settle"] / k, v["P"]["settle"] / k) for q, v in ks.items() if "C" in v and "P" in v and v["C"]["settle"] and v["P"]["settle"]), df), "parite"
    if f is None or fut and abs(f / fut - 1) > 0.05:
        f, how = fut, "vadeli"
    return {"ks": ks, "r": r, "F": f, "how": how}


def _smile(ks: Dict[float, dict], f: float, t: float, r: float, k: float) -> List[Tuple[float, Optional[float]]]:
    """Kullanım fiyatı → zararda (OTM) tarafın örtük oynaklığı; o taraf yoksa öteki."""
    out = []
    for q in sorted(ks):
        a, b = ("C", "P") if q >= f else ("P", "C")
        v = None
        for s in (a, b):
            x = ks[q].get(s)
            if x and x["settle"]:
                v = ivol(s, x["settle"] / k, f, q, t, r)
                if v:
                    break
        out.append((q, v))
    return out


def chains(u: str, d: int) -> List[dict]:
    """Dayanağın o günkü standart opsiyon zincirleri, vade sırasıyla: {e, n, t, df, r, F, how, fut, atm, ks: {K: {C, P}}}. Oynaklık ve duyarlılıklar satırlara yazılır."""
    q = und(u)
    k = q["scale"]
    by: Dict[int, List[dict]] = {}
    for x in day(d):
        if x["und"] == u and x["typ"] == "O" and not x["flex"] and not adjusted(x["code"]):
            by.setdefault(x["expiry"], []).append(x)
    fs = {x["expiry"]: x["settle"] for x in futs(FUT_OF.get(u, u), d)}
    df = discount(d)
    out = []
    for e, rows in sorted(by.items()):
        n = rows[0]["n"]
        t = n / 365
        c = _expiry(rows, k, df(t) if n > 0 else 1.0, fs.get(e), t)
        c.update(e=e, n=n, t=t, df=df(t) if n > 0 else 1.0, fut=fs.get(e))
        f = c["F"]
        for q_, v in c["ks"].items():
            for s, x in v.items():
                # fiyat en küçük adıma dayanmışsa oynaklık okunmaz
                iv = ivol(s, x["settle"] / k, f, q_, t, c["r"]) if f and n > 0 and (x["settle"] or 0) > (0.2 if k > 1 else 0.02) else None
                g = stats.black(s, f, q_, t, iv, c["r"], fut=True) if iv else {}
                x.update(iv=iv, **{z: g.get(z) for z in ("delta", "gamma", "theta", "vega", "itm")})
        c["atm"] = at_money([(q_, (v.get("C" if q_ >= f else "P") or v.get("P" if q_ >= f else "C") or {}).get("iv")) for q_, v in c["ks"].items()], f) if f and n > 0 else None
        out.append(c)
    return out


def atm30(u: str, d: int, df: Optional[Callable[[float], float]] = None, rows: Optional[Sequence[tuple]] = None) -> Optional[float]:
    """30 güne indirgenmiş, paraya yakın örtük oynaklık. rows: (vade, kullanım fiyatı, C|P, uzlaşma)."""
    k = und(u)["scale"]
    if rows is None:
        rows = [(x["expiry"], x["strike"], x["cp"], x["settle"]) for x in day(d) if x["und"] == u and x["typ"] == "O" and not x["flex"] and not adjusted(x["code"])]
    df = df or discount(d)
    t0, by = tr.to_date(d), {}
    for e, q, cp, px in rows:
        if px:
            by.setdefault(e, {}).setdefault(q / k, {})[cp] = {"settle": px}
    pts = []
    for e, ks in by.items():
        n = (tr.to_date(e) - t0).days
        if n < 5:
            continue
        t = n / 365
        z = df(t)
        f = parity(((q, v["C"]["settle"] / k, v["P"]["settle"] / k) for q, v in ks.items() if "C" in v and "P" in v), z)
        if not f:
            continue
        near = dict(sorted(ks.items(), key=lambda q: abs(q[0] / f - 1))[:4])
        v = at_money(_smile(near, f, t, -math.log(z) / t, k), f)
        if v:
            pts.append((n, v))
    return const_mat(pts)


def iv_all() -> Dict[str, dict]:
    """Bütün dayanaklarda 30 günlük örtük oynaklığın geçmişi, %: {dayanak: {d, v}}. Hesaplanan günler depoda durur; yalnız yeni gelen, yeniden okunan
    ya da faiz eğrisi sonradan inen günler hesaplanır. İlk kurulumda eski bültenler sonradan geldiği için bunlar geride de olabilir."""
    global _iv
    ds, now = days(), (rev(), bonds.stamp())
    with _ivlock:
        if _iv[0] == now:
            return _iv[1]
        got, curve = dict(mdb.tuples("SELECT d,fetched FROM files WHERE src='viop'")), set(bonds.days())
        at = {d: [got.get(d), d in curve] for d in ds}
        c = cache.read("viop:iv")
        h, done = (c[0]["h"], dict(c[0]["at"])) if c and "at" in c[0] else ({}, {})
        todo = [d for d in ds if done.get(d) != at[d]]
        by: Dict[Tuple[int, str], List[tuple]] = {}
        for d in todo:
            for u, code, e, q, cp, px in mdb.tuples("SELECT und,code,expiry,strike,cp,settle FROM viop WHERE d=? AND typ='O'", d):
                if not flex(code) and not adjusted(code):
                    by.setdefault((d, u), []).append((e, q, cp, px))
        df = {d: discount(d) for d in {d for d, _ in by}}
        for (d, u), rows in by.items():
            v, z = atm30(u, d, df[d], rows), h.setdefault(u, {"d": [], "v": []})
            i = bisect_left(z["d"], d)
            j = i + (z["d"][i:i + 1] == [d])                       # aynı günün eski değeri varsa yerine geçer
            z["d"][i:j], z["v"][i:j] = ([d], [round(v * 100, 3)]) if v else ([], [])
        h = {u: z for u, z in h.items() if z["d"]}
        if todo:
            cache.write("viop:iv", {"at": list(at.items()), "h": h}, "Borsa İstanbul", str(ds[-1]))
        _iv = (now, h)
        return h


def iv_hist(u: str) -> Tuple[List[int], List[float]]:
    z = iv_all().get(u) or {"d": [], "v": []}
    return z["d"], z["v"]


def rv_hist(sym: str, start: int, n: int = 20) -> Tuple[List[int], List[Optional[float]]]:
    """Son n işlem gününün gerçekleşen oynaklığı, yıllık %; her gün için."""
    h = bars.hist(sym, start, adj="all", fresh=False)
    r = [None] + [math.log(b / a) if a and b else None for a, b in zip(h["c"], h["c"][1:])]
    out = []
    for i in range(len(r)):
        w = [x for x in r[max(0, i - n + 1): i + 1] if x is not None]
        s = stats.std(w) if len(w) >= n * 0.8 else None
        out.append(s * math.sqrt(stats.DAYS) * 100 if s else None)
    return h["d"], out


def option_unds(d: int) -> List[str]:
    """O gün standart opsiyonu olan dayanaklar, açık pozisyona göre."""
    n: Dict[str, float] = {}
    for x in day(d):
        if x["typ"] == "O" and not x["flex"]:
            n[x["und"]] = n.get(x["und"], 0) + (x["oi"] or 0)
    return sorted(n, key=lambda u: -n[u])


def contract(code: str) -> Optional[dict]:
    """Kodun son bültendeki satırı; işlemden kalktıysa son görüldüğü gün."""
    r = mdb.row("SELECT * FROM viop WHERE code=? ORDER BY d DESC LIMIT 1", code)
    if r:
        r.update(n=(tr.to_date(r["expiry"]) - tr.to_date(r["d"])).days, flex=flex(code), size=size(r["und"], code))
    return r


def track(r: dict, spot: Callable[[int], Optional[float]], since: int = 0) -> List[dict]:
    """Opsiyon sözleşmesinin since gününden beri her günü: fiyat, dayanağın o vadeli fiyatı (F), örtük oynaklık ve duyarlılıklar.
    F alım–satım paritesinden; aynı vadede çift yoksa (esnek sözleşme) spot ile vadelilerin arasından bulunur."""
    u, k = r["und"], und(r["und"])["scale"]
    q = r["strike"] / k
    prs: Dict[int, Dict[float, Dict[str, float]]] = {}
    for d, x, cp, px in mdb.tuples("SELECT d,strike,cp,settle FROM viop WHERE und=? AND expiry=? AND d>=? AND typ='O' AND settle>0 AND code NOT LIKE 'TM%'", u, r["expiry"], since):
        prs.setdefault(d, {}).setdefault(x / k, {})[cp] = px / k
    fut: Dict[int, List[Tuple[int, float]]] = {}
    for d, e, x in mdb.tuples("SELECT d,expiry,settle FROM viop WHERE und=? AND d>=? AND typ='F' AND settle>0 AND code NOT LIKE 'TM%' ORDER BY d,expiry", FUT_OF.get(u, u), since):
        fut.setdefault(d, []).append(((tr.to_date(e) - tr.to_date(d)).days, x))
    out = []
    for x in mdb.rows("SELECT d,settle,prev,vol,val,oi,oi_chg,trades FROM viop WHERE code=? AND d>=? ORDER BY d", r["code"], since):
        d = x["d"]
        n = (tr.to_date(r["expiry"]) - tr.to_date(d)).days
        t, z = n / 365, discount(d)(n / 365) if n > 0 else 1.0
        f = parity(((a, v["C"], v["P"]) for a, v in prs.get(d, {}).items() if "C" in v and "P" in v), z)
        if f is None:
            f = between([(0, spot(d))] + fut.get(d, []), n)
        x.update(n=n, F=f, px=x["settle"] / k if x["settle"] else None)
        iv = ivol(r["cp"], x["px"], f, q, t, -math.log(z) / t) if f and n > 0 else None
        g = stats.black(r["cp"], f, q, t, iv, -math.log(z) / t, fut=True) if iv else {}
        x.update(iv=iv, **{a: g.get(a) for a in ("delta", "gamma", "theta", "vega", "itm")})
        out.append(x)
    return out


def now(code: str, today: int) -> Optional[dict]:
    """Opsiyonun bugünkü durumu: {cp, k, F, t, iv, r, px, delta, scale, size, usd, spot}. Fiyatı oynaklık okunamayacak kadar küçükse dayanağın
    30 günlük oynaklığı kullanılır. Vadesi geçmişte ya da dayanağının fiyatı bilinmiyorsa None."""
    r = contract(code)
    if not r or r["typ"] != "O" or r["expiry"] < today:
        return None
    u, q = r["und"], und(r["und"])

    def spot(d: int) -> Optional[float]:
        if q["grp"] in PAIR:
            return spot_hist(u).get(d)
        try:
            h = bars.hist(q["spot"], d, d, adj="none", fresh=False)
        except (UserError, FetchError):
            return None
        return h["c"][-1] if h["c"] else None
    x = track(r, spot, r["d"])[-1]
    f, t = x["F"], (tr.to_date(r["expiry"]) - tr.to_date(max(today, r["d"]))).days / 365
    iv = x["iv"] or atm30(u, r["d"])
    if not f or not iv or t <= 0:
        return None
    k, z = r["strike"] / q["scale"], -math.log(discount(r["d"])(t)) / t
    g = stats.black(r["cp"], f, k, t, iv, z, fut=True)
    return {"cp": r["cp"], "k": k, "F": f, "t": t, "iv": iv, "r": z, "px": g["px"], "delta": g["delta"], "scale": q["scale"], "size": r["size"], "usd": q["usd"], "spot": q["spot"]}


def between(p: Sequence[Tuple[int, Optional[float]]], n: int) -> Optional[float]:
    """Vadelere göre fiyat; ara vadede logaritmik doğrusal, uçta son iki noktanın eğimiyle."""
    q = sorted((a, math.log(v)) for a, v in p if v and v > 0)
    if len(q) < 2:
        return math.exp(q[0][1]) if q else None
    i = next((i for i in range(1, len(q)) if q[i][0] >= n), len(q) - 1)
    (a, x), (b, y) = q[i - 1], q[i]
    return math.exp(x + (y - x) * (n - a) / (b - a)) if b > a else math.exp(y)


def reset() -> None:
    """Süreç içi önbelleği boşaltır (testler için)."""
    global _days, _iv, _sp
    _days, _iv, _sp = (None, []), (None, {}), (None, {})
    _day.clear()
    _adj.clear()

"""Bütün piyasa: bellek içi fiyat matrisi, teknik özet, genişlik, sektörler ve tarayıcının kullandığı gün sonu fotoğrafı."""
from __future__ import annotations

import datetime as dt
import json
import math
import threading
from bisect import bisect_left, bisect_right
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..core import bus, cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from . import ca, inst, metrics, quotes, stats as st, surum, ta

# Fotoğraftaki teknik ve sahiplik alanları: (ad, grup, birim, formül). Oranların tanımı metrics.CAT içindedir.
TECH: Dict[str, tuple] = {
    "px": ("Fiyat", "Fiyat", "tl", "Son fiyat"), "pct": ("Günlük değişim", "Fiyat", "%", "Düzeltilmiş önceki kapanışa göre"),
    "w1": ("1 hafta", "Getiri", "%", "Temettü dahil getiri, 7 gün önceki kapanışa göre"), "m1": ("1 ay", "Getiri", "%", "Temettü dahil getiri"), "m3": ("3 ay", "Getiri", "%", "Temettü dahil getiri"),
    "m6": ("6 ay", "Getiri", "%", "Temettü dahil getiri"), "ytd": ("Yıl başından beri", "Getiri", "%", "Temettü dahil getiri"), "y1": ("1 yıl", "Getiri", "%", "Temettü dahil getiri"),
    "y3": ("3 yıl", "Getiri", "%", "Temettü dahil toplam getiri"), "y5": ("5 yıl", "Getiri", "%", "Temettü dahil toplam getiri"), "rs3": ("XU100'e göre 3 ay", "Getiri", "%", "(1 + 3 aylık getiri) ÷ (1 + XU100'ün getirisi) − 1"),
    "sma20": ("20 günlük ortalamaya uzaklık", "Teknik", "%", "Fiyat ÷ 20 günlük ortalama − 1"), "sma50": ("50 günlük ortalamaya uzaklık", "Teknik", "%", "Fiyat ÷ 50 günlük ortalama − 1"),
    "sma100": ("100 günlük ortalamaya uzaklık", "Teknik", "%", "Fiyat ÷ 100 günlük ortalama − 1"), "sma200": ("200 günlük ortalamaya uzaklık", "Teknik", "%", "Fiyat ÷ 200 günlük ortalama − 1"),
    "rsi": ("RSI 14", "Teknik", "puan", "Wilder göreli güç endeksi, 14 gün"), "macd": ("MACD histogramı", "Teknik", "%", "(MACD − sinyal) ÷ fiyat"), "gc": ("50/200 günlük ortalama kesişimi", "Teknik", "puan", "Son 10 günde 50 günlük ortalama 200 günlüğü yukarı (1) ya da aşağı (−1) kesti"),
    "hi52": ("52 hafta zirvesine uzaklık", "Teknik", "%", "Fiyat ÷ son 250 günün en yükseği − 1"), "lo52": ("52 hafta dibine uzaklık", "Teknik", "%", "Fiyat ÷ son 250 günün en düşüğü − 1"),
    "rng52": ("52 hafta aralığındaki yeri", "Teknik", "%", "0 dip, 100 zirve"), "streak": ("Üst üste gün", "Teknik", "gün", "Artı: aralıksız yükseliş, eksi: aralıksız düşüş"),
    "vol60": ("Oynaklık 60 gün", "Risk", "%", "Günlük getirilerin standart sapması, yıllık"), "vol250": ("Oynaklık 1 yıl", "Risk", "%", "Günlük getirilerin standart sapması, yıllık"),
    "beta": ("Beta", "Risk", "puan", "XU100'e karşı, son 250 gün"), "corr": ("XU100 korelasyonu", "Risk", "puan", "Günlük getiriler, son 250 gün"), "atr": ("ATR 14", "Risk", "%", "Ortalama günlük aralık ÷ fiyat"),
    "val": ("İşlem hacmi", "Hacim", "big", "Günün işlem tutarı"), "val20": ("Ortalama hacim", "Hacim", "big", "Son 20 günün ortalama işlem tutarı"), "rvol": ("Göreli hacim", "Hacim", "x", "Bugünkü işlem tutarı ÷ önceki 20 günün ortalaması"),
    "ss20": ("Açığa satış payı", "Hacim", "%", "Son 20 günde açığa satış tutarı ÷ işlem tutarı"),
    "yab": ("Yabancı payı", "Sahiplik", "%", "Halka açık paylarda yabancı oranı (İş Yatırım)"), "yab_w": ("Yabancı payı, 1 hafta", "Sahiplik", "pp", "Bir haftalık değişim, yüzde puan"), "yab_m": ("Yabancı payı, 1 ay", "Sahiplik", "pp", "Bir aylık değişim, yüzde puan"),
    "tp": ("Hedef fiyat", "Analist", "tl", "İş Yatırım'ın son hedef fiyatı"), "tp_up": ("Hedefe uzaklık", "Analist", "%", "Hedef fiyat ÷ fiyat − 1"),
    "score": ("Toplam puan", "Puan", "puan", "Beş başlığın ortalaması; aynı tablo türündeki şirketler arasında yüzdelik"),
    "s_deger": ("Değer puanı", "Puan", "puan", "F/K, PD/DD, FD/FAVÖK, SNA verimi, temettü verimi"), "s_kalite": ("Kalite puanı", "Puan", "puan", "ROE, ROIC, FAVÖK marjı, kâr kalitesi, ROA"),
    "s_buyume": ("Büyüme puanı", "Puan", "puan", "Reel satış, FAVÖK ve kâr büyümesi"), "s_saglam": ("Sağlamlık puanı", "Puan", "puan", "Net borç/FAVÖK, cari oran, Altman Z, Piotroski F, faiz karşılama"),
    "s_momentum": ("Momentum puanı", "Puan", "puan", "3, 6, 12 ay getirisi; 200 günlük ortalamaya ve zirveye uzaklık"),
}


# Yurt dışı hisselerde tanımı değişen alanlar
_ABROAD = {"rs3": ("Endekse göre 3 ay", "Getiri", "%", "(1 + 3 aylık fiyat getirisi) ÷ (1 + borsanın ana endeksinin getirisi) − 1; endeksin geçmişi yoksa en büyük 150 şirketin ortalamasına göre"),
           "beta": ("Beta", "Risk", "puan", "Borsanın ana endeksine karşı, son 250 gün"), "corr": ("Endeks korelasyonu", "Risk", "puan", "Borsanın ana endeksiyle günlük getiriler, son 250 gün")}


def field(k: str, abroad: bool = False) -> tuple:
    """(ad, grup, birim, formül) hem oranlar hem teknik alanlar için. abroad: yurt dışı hisse; getirisi temettüsüz, büyümesi nominal ve yıllık tablodan."""
    if abroad:
        if k in _ABROAD:
            return _ABROAD[k]
        n, g, u, f = field(k)
        if g == "Büyüme":
            f = "Son çeyrek ÷ geçen yılın aynı çeyreği, nominal" if k.startswith("gq_") else "Son mali yıl ÷ önceki yıl, nominal"
        return n.replace(" (reel)", ""), g, u, f.replace("Temettü dahil toplam getiri", "Fiyat getirisi, temettü hariç").replace("Temettü dahil getiri", "Fiyat getirisi, temettü hariç")
    if k in TECH:
        return TECH[k]
    v = metrics.CAT[k]
    return v[0], v[1], v[2], v[4]


UNIT = {"%": "pc", "x": "x", "big": "big", "tl": "n2", "gün": "n0", "puan": "n2", "pp": "pp"}


def fmt_of(k: str) -> str:
    """Alanın ekran biçimi. Getiriler işaretli ve renkli gösterilir."""
    n, g, u, _ = field(k)
    if g in ("Getiri", "Büyüme") or k in ("pct", "tp_up", "macd", "sma20", "sma50", "sma100", "sma200", "hi52", "lo52"):
        return "pct"
    if g == "Puan" or k in ("rsi", "f"):
        return "n0"
    return UNIT.get(u, "n2")


_lock = threading.Lock()
_mem: Dict[int, "Panel"] = {}


class Panel:
    """Etkin hisselerin ortak takvime dizilmiş serileri. C bölünme, T temettü dahil düzeltilmiş kapanış."""
    days: List[int]
    C: Dict[str, list]
    T: Dict[str, list]
    H: Dict[str, list]
    L: Dict[str, list]
    V: Dict[str, list]          # işlem değeri, TL

    def __init__(self, n: int):
        self.rev = surum.rev()
        last = surum.last()
        self.days = [d for d in surum.days(tr.ymd(tr.to_date(last) - dt.timedelta(days=int(n * 1.6) + 30))) if d <= last][-n:] if last else []
        if not self.days:
            raise UserError("Fiyat geçmişi henüz yüklenmedi", 503, "İlk veri yüklemesi sürüyor; `DURUM` ekranından izleyebilirsin.")
        pos = {d: i for i, d in enumerate(self.days)}
        codes = dict(mdb.tuples("SELECT id,code FROM inst WHERE kind='EQ' AND active=1"))
        m = len(self.days)
        raw = {i: ([None] * m, [None] * m, [None] * m, [None] * m) for i in codes}
        for i, d, h, l, c, val in mdb.tuples("SELECT inst,d,h,l,c,val FROM bars WHERE d>=? AND inst IN (SELECT id FROM inst WHERE kind='EQ' AND active=1)", self.days[0]):
            k = pos.get(d)
            if k is not None and i in raw:
                r = raw[i]
                r[0][k], r[1][k], r[2][k], r[3][k] = c, h, l, val
        self.C, self.T, self.H, self.L, self.V = {}, {}, {}, {}, {}
        for i, code in codes.items():
            c, h, l, v = raw[i]
            a, b = ca.cumulative(code, self.days, "split"), ca.cumulative(code, self.days, "all")
            mul = lambda x, k: x if k is None else [None if q is None else q * w for q, w in zip(x, k)]
            self.C[code], self.T[code], self.H[code], self.L[code], self.V[code] = mul(c, a), mul(c, b), mul(h, a), mul(l, a), v

    def idx(self, d: int) -> int:
        """O gün ya da öncesindeki son işlem gününün sırası."""
        return bisect_right(self.days, d) - 1

    def tail(self, n: int) -> "Panel":
        """Son n günü. Sayılar kopyalanmaz, yalnız diziler kesilir."""
        p = Panel.__new__(Panel)
        p.rev, p.days = self.rev, self.days[-n:]
        for k in ("C", "T", "H", "L", "V"):
            setattr(p, k, {c: v[-n:] for c, v in getattr(self, k).items()})
        return p


def panel(n: int = 520) -> Panel:
    """Tam n işlem günü (geçmiş kısaysa hepsi). Bellekte daha uzunu varsa ondan kesilir; sonuç hangi ekranın önce açıldığına bağlı olmaz."""
    now = surum.rev()
    with _lock:
        for k in [k for k, p in _mem.items() if p.rev != now]:
            _mem.pop(k)
        p = _mem.pop(n, None)
        if p is None:
            p = _mem[max(_mem)].tail(n) if _mem and max(_mem) > n else Panel(n)
        _mem[n] = p                                            # en son kullanılan sona geçer
        while len(_mem) > 6:                                   # en uzunu dışında en eski kesit bırakılır
            _mem.pop(next(k for k in _mem if k != max(_mem)))
        return p


def clear() -> None:
    with _lock:
        _mem.clear()


# --- teknik özet ----------------------------------------------------------------------------------------
def _last(v: list) -> Optional[float]:
    return next((x for x in reversed(v) if x is not None), None)


def period_starts(d: int) -> Dict[str, int]:
    """Getiri dönemlerinin başlangıç günü (o gün ya da öncesindeki kapanış esas)."""
    t = tr.to_date(d)
    b = lambda n: tr.ymd(t - dt.timedelta(days=n))
    m = lambda n: tr.ymd(st.add_months(t, -n))
    return {"w1": b(7), "m1": m(1), "m3": m(3), "m6": m(6), "ytd": (t.year - 1) * 10000 + 1231, "y1": m(12), "y3": m(36), "y5": m(60)}


def returns(d: Sequence[int], c: Sequence[Optional[float]], diff: bool = False, end: int = 0) -> Dict[str, float]:
    """Dönem getirileri, %; bütün ekranlar buradan alır. Dönemler serinin son gününden geriye sayılır. diff: faiz ve oranlarda puan farkı. end: dönemlerin sayıldığı
    son gün; kıyas serisinde asıl serinin son günü verilir."""
    out: Dict[str, float] = {}
    if not d:
        return out
    for k, s in period_starts(end or d[-1]).items():
        i = bisect_right(d, s) - 1
        if i >= 0 and c[i] and (tr.to_date(s) - tr.to_date(d[i])).days < 15:
            out[k] = c[-1] - c[i] if diff else (c[-1] / c[i] - 1) * 100                    # type: ignore[operator]
    return out


YEAR = 250          # "52 hafta" ve "1 yıl": son 250 işlem günü; seyrek işlem görende en çok 400 takvim günü geriye gidilir


def year(d: Sequence[int], n: int = YEAR) -> int:
    """Son bir yılın ilk satırı. Getiri hesabında bir önceki kapanış da gerekir: n + 1."""
    return max(0, len(d) - n, bisect_left(d, tr.ymd(tr.to_date(d[-1]) - dt.timedelta(days=400)))) if d else 0


def band(d: Sequence[int], c: Sequence[Optional[float]], h: Sequence[Optional[float]] = (), l: Sequence[Optional[float]] = (), n: int = YEAR) -> Optional[Tuple[float, float]]:
    """52 haftalık aralığın iki ucu: son bir yılın gün içi en yükseği ve en düşüğü, gün içi değeri olmayan günde kapanış."""
    i = year(d, n)
    a, b = ([x if x is not None else y for x, y in zip(v[i:] or [None] * (len(c) - i), c[i:]) if x is not None or y is not None] for v in (h, l))
    return (max(a), min(b)) if a else None


RETS, SMAS = ("w1", "m1", "m3", "m6", "ytd", "y1", "y3", "y5"), (20, 50, 100, 200)


def ahead(d: Sequence[int], c: Sequence[float], t: Sequence[float], day: int) -> list:
    """Son kapanıştan sonraki seans (day) için hazırlık; advance gün içinde bunlarla yürür. Dönem getirileri son kapanışa kadar ama o günden geriye sayılmış
    başlangıçlarla; ortalamaların son n − 1 kapanışlık toplamı ve RSI'ın ortalama hareketi, son kapanışa oranla."""
    r, a = returns(d, t, end=day), ta.rma([None] + [abs(y - x) for x, y in zip(c[-160:], c[-159:])], 14)[-1]                  # type: ignore[list-item]
    v = [r.get(k) for k in RETS] + [sum(c[-n + 1:]) / c[-1] if len(c) >= n else None for n in SMAS] + [a / c[-1] if a is not None else None]
    return [day] + [None if x is None else round(x, 6) for x in v]


def advance(x: Dict[str, Any], nx: Optional[list], k: float, kt: float) -> None:
    """Kapanışta hesaplanmış satırı seans içi fiyata taşır. Tek hissenin ekranı geçmişe bugünün fiyatını ekleyip hesaplar (live_closes); listeler de aynı sayıyı
    verir. k: son kapanıştan beri fiyat ÷ kapanış, kt: temettü dahil. nx yoksa (kapanışı eksik hisse) dönemler son kapanıştan geriye sayılmış kalır."""
    for i, f in enumerate(RETS):
        v = nx[i + 1] if nx else x.get(f)
        if v is not None:
            x[f] = ((1 + v / 100) * kt - 1) * 100
        elif nx:
            x.pop(f, None)
    for i, n in enumerate(SMAS):
        f, v = f"sma{n}", nx[i + 9] if nx else None
        if x.get(f) is not None:
            x[f] = ((1 + x[f] / 100) * k if v is None else n * k / (v + k)) * 100 - 100
    a = nx[13] if nx else None
    if a and x.get("rsi") is not None:                              # Wilder ortalamasının bir adımı
        up, dn = 13 * a * x["rsi"] / 100 + max(k - 1, 0), 13 * a * (1 - x["rsi"] / 100) + max(1 - k, 0)
        x["rsi"] = 100 * up / (up + dn)


STALE = 10          # takvim günü


def technicals(code: str, P: Optional[Panel] = None, bench: Optional[list] = None, nxt: int = 0) -> Dict[str, Any]:
    """Göstergeler hissenin kendi işlem günlerinden hesaplanır: işlem görmediği gün son fiyat yeni bir gün gibi sayılmaz, dönemler kendi son gününden geriye
    sayılır. DES, TA, HVT ve BETA fiyat geçmişinden aynı sayıları bulur. Günlerdir işlem görmeyen hissede yalnız son fiyat kalır: eski getirisi sıralamaya girmesin.
    nxt: sıradaki seans günü; verilirse gün içinde kullanılacak hazırlık (ahead) da çıkar."""
    P = P or panel()
    raw = P.C.get(code)
    ix = [i for i, x in enumerate(raw) if x is not None] if raw else []
    if not raw or not ix:
        return {}
    days = [P.days[i] for i in ix]
    c, t, h, l = ([v[code][i] for i in ix] for v in (P.C, P.T, P.H, P.L))
    v = P.V[code]
    n, px = len(c), c[-1]
    out: Dict[str, Any] = {"c": px}
    if (tr.to_date(P.days[-1]) - tr.to_date(days[-1])).days > STALE:
        return out
    if n > 1:
        out["d1"] = (t[-1] / t[-2] - 1) * 100
    out.update(returns(days, t))
    if nxt:
        out["nx"] = ahead(days, c, t, nxt)
    for k in (20, 50, 100, 200):
        if n >= k:
            out[f"sma{k}"] = (px / (sum(c[-k:]) / k) - 1) * 100
    out["rsi"] = ta.rsi(c[-160:], 14)[-1]
    w, y = band(days, c, h, l), c[year(days):]
    if w and n > 20:
        hi, lo = w
        out.update(hi52=(px / hi - 1) * 100, lo52=(px / lo - 1) * 100, rng52=(px - lo) / (hi - lo) * 100 if hi > lo else None, hi52_px=hi, lo52_px=lo, hi_c=max(y), lo_c=min(y))
    i0 = year(days, YEAR + 1)
    y = t[i0:]
    if len(y) > 20:
        out["vol60"] = st.vol(y[-61:])
    if len(y) > 60:
        out["vol250"] = st.vol(y)
    a = ta.atr([x if x is not None else y for x, y in zip(h[-80:], c[-80:])], [x if x is not None else y for x, y in zip(l[-80:], c[-80:])], c[-80:], 14)[-1]
    out["atr"] = a / px * 100 if a else None
    vv = [x or 0 for x in v]                                             # hacim borsanın gününe göredir: işlem görmeyen günün hacmi sıfırdır
    m, age = len(vv), len(vv) - ix[0]                                    # yeni hissede arz öncesi günler ortalamaya girmesin
    if m >= 20:
        k, j = min(20, age), min(20, age - 1)
        out["val"], out["val20"] = vv[-1], sum(vv[-k:]) / k
        out["rvol"] = vv[-1] / (sum(vv[-j - 1:-1]) / j) if j >= 5 and sum(vv[-j - 1:-1]) else None
    mc, s, hh = ta.macd(c[-200:])
    if len(hh) > 1 and hh[-1] is not None and hh[-2] is not None:
        out["macd"] = hh[-1] / px * 100
        out["macdx"] = ta.cross(mc, s)
    s50, s200 = ta.sma(c, 50), ta.sma(c, 200)
    out["gc"] = next((g for g in (ta.cross(s50[:n - i], s200[:n - i]) for i in range(0, 10)) if g), 0) if n > 200 else None
    if bench and len(bench) == len(P.days):
        q = [(x, y) for x, y in zip(t[i0:], (bench[i] for i in ix[i0:])) if y]            # ikisinin de işlem gördüğü günler
        x, y2 = [b / a - 1 for (_, a), (_, b) in zip(q, q[1:])], [b / a - 1 for (a, _), (b, _) in zip(q, q[1:])]
        o = st.ols(y2, x) if len(x) > 60 else None
        if o:
            out["beta"], out["corr"] = o["b"], st.corr(x, y2)
        bf = [(d, z) for d, z in zip(P.days[:ix[-1] + 1], bench) if z]
        br = returns([d for d, _ in bf], [z for _, z in bf], end=days[-1]).get("m3")
        if br is not None and out.get("m3") is not None:
            out["rs3"] = ((1 + out["m3"] / 100) / (1 + br / 100) - 1) * 100
    k = 0
    for i in range(n - 1, 0, -1):          # üst üste artı ya da eksi kapanış
        if t[i] == t[i - 1]:
            break
        g = 1 if t[i] > t[i - 1] else -1
        if k and (k > 0) != (g > 0):
            break
        k += g
    out["streak"] = k
    return {a_: b_ for a_, b_ in out.items() if b_ is not None}


def bench_col(P: Panel, sym: str = "IDX:XU100") -> list:
    i = inst.iid(sym)
    q = dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=?", i, P.days[0])) if i else {}
    return [q.get(d) for d in P.days]


# --- gün sonu fotoğrafı ---------------------------------------------------------------------------------------
VER = f"snap:v{surum.HESAP}"          # bu kayıt yoksa fotoğraf eski formüllerle çekilmiştir; açılışta yenilenir


def snapshot(ctx=None, codes: Optional[List[str]] = None) -> str:
    """Bütün hisselerin temel ve teknik göstergelerini hesaplayıp saklar. Mali tablosu inmemiş hissede yalnız teknik yazılır."""
    P = panel(1300)
    d = P.days[-1]
    b, nxt = bench_col(P), cal.next_trading_day(d)
    yab = _foreign()
    tg = _targets()
    out = {}
    q = quotes.market()
    cs = codes or sorted(P.C)
    for i, c in enumerate(cs):
        if ctx and i % 20 == 0:
            ctx.step(i, len(cs), c)
        x = technicals(c, P, b, nxt)
        r = inst.get("EQ:" + c) or {}
        x["sector"] = r.get("sector")
        try:
            m = metrics.current(c, q.get(c), fetch=False, prices=q)
            x.update({k: v for k, v in m["r"].items()})
            x["mcap_s"] = m["own"]
            x["r_px"], x["r_d"] = m["q"]["px"], m["q"]["d"]                 # oranların hesaplandığı fiyat ve günü; canlı fotoğraf buradan ölçekler
            x["grp"], x["period"], x["tms"] = m["f"].grp, m["f"].last, m["f"].tms
        except (UserError, FetchError):
            n, _ = metrics.shares(c)
            px = (q.get(c) or {}).get("px")
            if n and px:
                x["mcap"], x["mcap_s"] = metrics.value(c, q.get(c), n, q)
            dp = metrics.dps12(c)
            x["dps"], x["dy"] = dp, dp / px * 100 if px else None
        x.update(yab.get(c, {}))
        x.update(tg.get(c, {}))
        ss = mdb.row("SELECT SUM(ss_val) a, SUM(open_val) o, SUM(close_val) k FROM bist WHERE inst=? AND d>?", r.get("id"), P.days[-21] if len(P.days) > 21 else 0) if r else None
        if ss and ss["a"] and x.get("val20"):
            x["ss20"] = ss["a"] / (x["val20"] * 20) * 100
        out[c] = x
    if not codes:
        _scores(out)
    with mdb.tx() as con:
        con.executemany("INSERT OR REPLACE INTO snap(code,d,data) VALUES(?,?,?)", [(c, d, json.dumps({k: (round(v, 6) if isinstance(v, float) else v) for k, v in x.items() if v is not None}, separators=(",", ":"), ensure_ascii=False)) for c, x in out.items()])
        con.execute("DELETE FROM snap WHERE d<? AND d NOT IN (SELECT MAX(d) FROM snap GROUP BY d/100)", (tr.ymd(tr.to_date(d) - dt.timedelta(days=30)),))
    if not codes:
        cache.drop("snap:v")
        cache.write(VER, 1)
    _snap.clear()
    bus.publish("snap", {"d": d})
    return f"{len(out)} hisse, {tr.day(d)}"


def _foreign() -> Dict[str, dict]:
    ds = mdb.col("SELECT DISTINCT d FROM yab ORDER BY d DESC LIMIT 60")
    if not ds:
        return {}
    now = dict(mdb.tuples("SELECT code,ratio FROM yab WHERE d=?", ds[0]))
    out = {c: {"yab": v} for c, v in now.items()}
    t = tr.to_date(ds[0])
    for k, n in (("yab_w", 7), ("yab_m", 30)):
        d = next((x for x in ds if x <= tr.ymd(t - dt.timedelta(days=n))), None)
        if d:
            for c, v in mdb.tuples("SELECT code,ratio FROM yab WHERE d=?", d):
                if c in out and v is not None and now.get(c) is not None:
                    out[c][k] = now[c] - v
    return out


def _targets() -> Dict[str, dict]:
    out = {}
    for c, d, rec, px, up in mdb.tuples("SELECT code,d,rec,px,upside FROM target WHERE d>=? ORDER BY d", tr.ymd(cal.date() - dt.timedelta(days=270))):
        if px:
            out[c] = {"tp": px, "tp_d": d, "rec": rec}
    return out


def target(code: str, card: dict) -> Tuple[Optional[float], Optional[int], Optional[str]]:
    """(hedef fiyat, günü, tavsiye): listelerdeki hedefin aynısı. Kaynağın hisse kartı daha yeniyse ya da hisse listede yoksa karttan."""
    x, rec = _targets().get(code) or {}, card.get("rec") or {}
    d, t = rec.get("d"), card.get("target")
    if t and (not x or (d or 0) > x["tp_d"]):
        return t, d, (rec.get("w1") or {}).get("rec")
    return x.get("tp"), x.get("tp_d"), x.get("rec")


SCORE = {
    "s_deger": ("Değer", ("fk", "pddd", "fd_favok", "fcfy", "dy")),
    "s_kalite": ("Kalite", ("roe", "roic", "ebitdam", "cfon", "roa")),
    "s_buyume": ("Büyüme", ("g_rev", "g_ebitda", "g_net", "gq_rev", "gq_net")),
    "s_saglam": ("Sağlamlık", ("nde", "cr", "z", "f", "icr")),
    "s_momentum": ("Momentum", ("m3", "m6", "y1", "sma200", "hi52")),
}


def _scores(out: Dict[str, dict]) -> None:
    """Her başlıkta aynı tablo şablonundaki şirketler arasında yüzdelik ortalaması (0-100)."""
    groups: Dict[str, List[str]] = {}
    for c, x in out.items():
        groups.setdefault(x.get("grp") or "", []).append(c)
    for g, cs in groups.items():
        if len(cs) < 5:
            continue
        for sid, (_, ks) in SCORE.items():
            pct: Dict[str, List[float]] = {}
            for k in ks:
                sign = metrics.CAT[k][3] if k in metrics.CAT else 1
                vals = sorted(out[c][k] * sign for c in cs if out[c].get(k) is not None)
                if len(vals) < 5:
                    continue
                for c in cs:
                    v = out[c].get(k)
                    if v is not None:
                        v *= sign
                        pct.setdefault(c, []).append(100 * (bisect_left(vals, v) + bisect_right(vals, v)) / 2 / len(vals))
                    elif k == "fk" and out[c].get("ey") is not None and out[c]["ey"] <= 0:
                        pct.setdefault(c, []).append(0.0)                  # zarar eden şirketin F/K'sı yok, puanı en düşük
            for c, v in pct.items():
                if len(v) >= max(2, len(ks) // 2):
                    out[c][sid] = sum(v) / len(v)
        for c in cs:
            v = [out[c][s] for s in SCORE if out[c].get(s) is not None]
            if len(v) >= 4:
                out[c]["score"] = sum(v) / len(v)


_snap: Dict[int, Dict[str, dict]] = {}


def _reprice(v: Dict[str, dict], q: Dict[str, dict], d: int) -> None:
    """Piyasa değerini, fiyatla kurulan oranları ve seans içinde getirilerle göstergeleri son fiyata taşır. Hak kullanım gününde fiyatla birlikte pay sayısı da değişir; değer sıçramaz."""
    days = [q[c]["d"] for c in v if q.get(c) and q[c]["d"]]
    split: Dict[str, List[Tuple[int, float, float]]] = {}
    for c in mdb.col("SELECT DISTINCT code FROM ca WHERE d>? AND d<=?", min([x.get("r_d") or d for x in v.values()] or [d]), max(days or [d])):
        if c in v:
            split[c] = ca.steps(c, d, max(days)) if days else []
    gain: Dict[str, float] = {}                                          # pay grubunun değerindeki değişim, TL
    for c, x in v.items():
        px, p0 = (q.get(c) or {}).get("px"), x.get("r_px") or x.get("c")
        if px and p0 and x.get("mcap_s"):
            k = px / p0
            for e, s, _ in split.get(c, ()):
                if (x.get("r_d") or d) < e <= (q[c]["d"] or 0):
                    k /= s
            gain[c] = x["mcap_s"] * (k - 1)
    for c, x in v.items():
        g = sum(gain.get(z, 0.0) for z in (inst.classes(c) if x.get("mcap") != x.get("mcap_s") else (c,)))
        if not g or not x.get("mcap") or x["mcap"] + g <= 0:
            continue
        k = 1 + g / x["mcap"]
        for f in ("mcap", "fk", "pddd", "fs", "pfcf"):
            if x.get(f) is not None:
                x[f] *= k
        for f in ("ey", "fcfy"):
            if x.get(f) is not None:
                x[f] /= k
        if x.get("dy") is not None and gain.get(c) is not None:
            x["dy"] /= 1 + gain[c] / x["mcap_s"]
        if x.get("ev"):
            for f in ("fd_favok", "fd_satis"):
                if x.get(f) is not None:
                    x[f] = x[f] * (x["ev"] + g) / x["ev"] if x["ev"] + g > 0 or f == "fd_satis" else None
            x["ev"] += g
        if x.get("mcap_s") and c in gain:
            x["mcap_s"] += gain[c]
    for c, x in v.items():
        nx, z, day = x.pop("nx", None), q.get(c) or {}, (q.get(c) or {}).get("d") or 0
        if day <= d or not z["px"] or not x.get("c"):                                     # seans açılmamış ya da hisse bugün işlem görmemiş
            continue
        a, b = math.prod(s for e, s, _ in split.get(c, ()) if d < e <= day), math.prod(t for e, _, t in split.get(c, ()) if d < e <= day)
        k = z["px"] / x["c"] / a
        advance(x, nx if nx and nx[0] == day else None, k, k / b)
        if x.get("hi52_px") and x.get("lo52_px"):
            hi, lo = max(x["hi52_px"] / x["c"], k), min(x["lo52_px"] / x["c"], k)
            x.update(hi52=(k / hi - 1) * 100, lo52=(k / lo - 1) * 100, rng52=(k - lo) / (hi - lo) * 100 if hi > lo else None, hi_c=x["hi_c"] * a, lo_c=x["lo_c"] * a)
        if z.get("val") and x.get("val20"):
            x["rvol"] = z["val"] / x["val20"]


def snap(live: bool = False) -> Tuple[int, Dict[str, dict]]:
    """Son fotoğraf: (gün, {kod: alanlar}). live: fiyat, piyasa değeri, fiyatla kurulan oranlar, getiriler, ortalamalara uzaklık ve RSI son kotasyona göre;
    oynaklık, beta, MACD ve puanlar son kapanışa göre."""
    d = mdb.val("SELECT MAX(d) FROM snap", default=0)
    if d not in _snap:
        v = {c: json.loads(x) for c, x in mdb.tuples("SELECT code,data FROM snap WHERE d=?", d)}
        sec = dict(mdb.tuples("SELECT code,sector FROM inst WHERE kind='EQ'"))      # sektör tek yerden okunur; fotoğraf çekildikten sonra düzelmiş olabilir
        for c, x in v.items():
            x["sector"] = sec.get(c) or x.get("sector")
        _snap.clear()
        _snap[d] = v
    v = _snap[d]
    if live:
        q = quotes.market()
        v = {c: dict(x, px=(q.get(c) or {}).get("px"), pct=(q.get(c) or {}).get("pct"), val=(q.get(c) or {}).get("val") or x.get("val")) for c, x in v.items()}
        _reprice(v, q, d)
        for c, x in v.items():
            if x.get("tp") and x.get("px") and not ca.split(c, x.get("tp_d") or d):
                x["tp_up"] = (x["tp"] / x["px"] - 1) * 100
    return d, v


def peers(sn: Dict[str, dict], code: str, same: str = "sector") -> List[str]:
    """Aynı sektördeki (ya da aynı tablo türündeki) bütün şirketler, kendisi dahil. Birden çok payı olan şirket ana payıyla bir kez sayılır.
    Sektör medyanı bütün ekranlarda bu kümeden hesaplanır."""
    g = (sn.get(code) or {}).get(same) or (inst.get("EQ:" + code) or {}).get(same) or ""
    return [c for c, x in sn.items() if (x.get(same) or "") == g and (c == code or c == inst.main_class(c) and c != inst.main_class(code))]


def peer_med(sn: Dict[str, dict], code: str, k: str) -> Optional[float]:
    return st.median([sn[c][k] for c in peers(sn, code) if sn[c].get(k) is not None])


FLAG = {"XU100": "H", "XU030": "O"}          # bültenin gün gün üyelik işareti verdiği endeksler


def attribution(code: str, start: int, live: Optional[Dict[str, float]] = None) -> Optional[dict]:
    """Endeksin `start` kapanışından bugüne değişimine hisselerin katkısı, puan. Her günün katkısı o günün üyeleri, bir önceki kapanıştaki
    dolaşım değeri ve endeksin bir önceki kapanışıyla hesaplanıp toplanır. live: seans sürerken {kod: günlük değişim %}."""
    P = panel()
    i0 = P.idx(start)
    lv = bench_col(P, "IDX:" + code)
    if i0 < 0 or not lv[i0]:
        return None
    today = set(mdb.col("SELECT code FROM members WHERE idx=? AND d1 IS NULL", code))
    mem: Dict[int, set] = {}
    if code in FLAG:
        for d, c, f in mdb.tuples("SELECT b.d,i.code,b.flags FROM bist b JOIN inst i ON i.id=b.inst WHERE b.d>? AND i.kind='EQ' AND b.flags IS NOT NULL", P.days[i0]):
            if FLAG[code] in f.split("|")[0]:
                mem.setdefault(d, set()).add(c)
    who = set().union(*mem.values()) if mem else set()
    who |= today
    now = float_caps(who)
    F, cap = {}, {}
    for c in who:
        f = ta._fill(P.C[c])[0] if c in P.C else None
        if f and f[-1] and now.get(c):
            F[c], cap[c] = f, now[c] / f[-1]
    by: Dict[str, dict] = {}
    n = 0

    def step(ms, w, r, level):
        den = sum(w.values())
        for c in ms:
            x = by.setdefault(c, {"pt": 0.0, "n": 0})
            x["n"] += 1
            x["pt"] += w[c] / den * r[c] * level
    for t in range(i0 + 1, len(P.days)):
        ms = [c for c in mem.get(P.days[t], today) if c in F and F[c][t - 1] and F[c][t]]
        if not ms or not lv[t - 1]:
            continue
        n += 1
        step(ms, {c: cap[c] * F[c][t - 1] for c in ms}, {c: F[c][t] / F[c][t - 1] - 1 for c in ms}, lv[t - 1])
    if live and lv[-1]:
        ms = [c for c in today if c in F and live.get(c) is not None]
        if ms:
            n += 1
            step(ms, {c: cap[c] * F[c][-1] for c in ms}, {c: live[c] / 100 for c in ms}, lv[-1])
    for c, x in by.items():
        a, b = F[c][i0], F[c][-1] * (1 + ((live or {}).get(c) or 0) / 100)
        x["chg"] = (b / a - 1) * 100 if a else None
    return {"by": by, "lv0": lv[i0], "lv1": next((x for x in reversed(lv) if x), None), "n": n, "dated": bool(mem)} if by else None


# --- piyasa genişliği ---------------------------------------------------------------------------------------------
def breadth(n: int = 500, only: Optional[Set[str]] = None) -> Dict[str, list]:
    """Gün gün yükselen, düşen, ortalama üstü, yeni zirve ve dip. only: yalnız bu hisselerle. Son fotoğrafta ortalaması olan hisse, işlem görmediği günde ortalama
    oranlarında son fiyatıyla sayılır (above); günlerdir işlem görmeyenin fotoğrafta ortalaması yoktur, son işlem gününden sonra sayılmaz."""
    P = panel(n + 260)
    m, kot = len(P.days), {c for c, x in snap()[1].items() if x.get("sma50") is not None}
    k = dict(d=P.days, up=[0] * m, dn=[0] * m, eq=[0] * m, hi=[0] * m, lo=[0] * m, a50=[0] * m, n50=[0] * m, a200=[0] * m, n200=[0] * m, upv=[0.0] * m, dnv=[0.0] * m)
    for c in P.C if only is None else only & set(P.C):
        x, t, v = P.C[c], P.T[c], P.V[c]
        f, i0 = ta._fill(x)
        ft, _ = ta._fill(t)
        s50, s200 = ta.sma(f, 50), ta.sma(f, 200)
        hh, ll = ta.highest(f, 250), ta.lowest(f, 250)
        son = m if c in kot else max((i for i, a in enumerate(x) if a is not None), default=-1) + 1
        for i in range(max(1, i0 + 1), son):
            if s50[i] is not None:
                k["n50"][i] += 1
                k["a50"][i] += f[i] > s50[i]
            if s200[i] is not None:
                k["n200"][i] += 1
                k["a200"][i] += f[i] > s200[i]
            if x[i] is None:
                continue
            a, b = ft[i], ft[i - 1]
            if a > b * 1.000001:
                k["up"][i] += 1
                k["upv"][i] += v[i] or 0
            elif a < b * 0.999999:
                k["dn"][i] += 1
                k["dnv"][i] += v[i] or 0
            else:
                k["eq"][i] += 1
            if hh[i] is not None and i - i0 >= 249:
                k["hi"][i] += f[i] >= hh[i]
                k["lo"][i] += f[i] <= ll[i]
    pct = lambda a, b: [100 * x / y if y else None for x, y in zip(a, b)]
    ad = [u - q for u, q in zip(k["up"], k["dn"])]
    line, s = [], 0
    for x in ad:
        s += x
        line.append(s)
    e19, e39 = ta.ema([float(x) for x in ad[1:]], 19), ta.ema([float(x) for x in ad[1:]], 39)
    mc = [None] + [None if a is None or b is None else a - b for a, b in zip(e19, e39)]
    i = max(0, m - n)
    out = {"d": P.days, "up": k["up"], "dn": k["dn"], "eq": k["eq"], "hi": k["hi"], "lo": k["lo"], "p50": pct(k["a50"], k["n50"]), "p200": pct(k["a200"], k["n200"]), "ad": line, "mc": mc, "upv": k["upv"], "dnv": k["dnv"]}
    return {a: b[i:] for a, b in out.items()}


# --- sektörler ------------------------------------------------------------------------------------------------------
def float_caps(codes=None) -> Dict[str, Optional[float]]:
    """Fiili dolaşımdaki payların piyasa değeri. Ağırlıklı ortalamalar bununla alınır: halka açıklığı binde birkaç olan
    bir hissenin kâğıt üzerindeki dev değeri sektörü ya da endeksi tek başına sürüklemesin (örnek: QNBTR)."""
    q = quotes.market()
    out = {}
    for c in codes if codes is not None else q:
        x = q.get(c) or {}
        e = x.get("extra") or {}
        n = e.get("free_shares") or e.get("capital")
        out[c] = n * x["px"] if n and x.get("px") else None
    return out


def typical(sn: Dict[str, dict], k: str) -> Optional[float]:
    """Bütün hisselerin medyanı; birden çok payı olan şirket bir kez sayılır, sektör medyanlarındaki gibi."""
    return st.median([x[k] for c, x in sn.items() if x.get(k) is not None and c == inst.main_class(c)])


def above(xs: Iterable[dict], k: str) -> Optional[float]:
    """Ortalamasının (k: sma50, sma200) üstündeki hisselerin oranı, %. Son gün işlem görmeyen hisse son fiyatıyla sayılır. TOP, BRD, MKT ve BORS buradan okur."""
    v = [x[k] for x in xs if x.get(k) is not None]
    return 100 * sum(1 for a in v if a > 0) / len(v) if v else None


def grow(q: Iterable[Tuple[Optional[float], Optional[float]]]) -> Optional[float]:
    """Toplam değerin değişimi, %. q: hisselerin (bugünkü değeri, dönem getirisi). Her hisse dönemin başındaki değeriyle ağırlıklıdır: bugünkü değerle
    ağırlıklandırmak yükselenlerin payını şişirir. Dönemin başında işlem görmeyen hisse sayılmaz."""
    v = [(a, b) for a, b in q if a and b is not None and b > -99.9]
    t = sum(a / (1 + b / 100) for a, b in v)
    return (sum(a for a, _ in v) / t - 1) * 100 if t else None


def sectors(members: Optional[set] = None) -> List[dict]:
    """Sektör özeti. Getiri, dolaşımdaki payların toplam değerindeki değişimdir (grow). Temettü ve yabancı payı değerle ağırlıklı, çarpanlar medyandır."""
    _, v = snap(True)
    fl = float_caps(v)
    g: Dict[str, List[tuple]] = {}
    for c, x in v.items():
        if members is None or c in members:
            g.setdefault(x.get("sector") or "Diğer", []).append((c, x))
    out = []
    for s, xs in g.items():
        w = [(fl[c], x) for c, x in xs if fl.get(c)]
        tot = sum(x.get("mcap_s") or 0 for _, x in xs)

        def wavg(k):
            q = [(a, x[k]) for a, x in w if x.get(k) is not None]
            t = sum(a for a, _ in q)
            return sum(a * b for a, b in q) / t if t else None

        def med(k):
            return st.median([x[k] for c, x in xs if x.get(k) is not None and c == inst.main_class(c)])

        out.append({"sector": s, "n": len(xs), "mcap": tot, "up": sum(1 for _, x in xs if (x.get("pct") or 0) > 0), "dn": sum(1 for _, x in xs if (x.get("pct") or 0) < 0),
                    "val": sum(x.get("val") or 0 for _, x in xs), **{k: grow((a, x.get(k)) for a, x in w) for k in ("pct", "w1", "m1", "m3", "m6", "ytd", "y1")}, "dy": wavg("dy"), "yab": wavg("yab"), **{k: med(k) for k in ("fk", "pddd", "fd_favok", "roe", "ebitdam", "nde", "g_rev", "beta")},
                    "codes": [c for c, _ in sorted(xs, key=lambda q: -(q[1].get("mcap") or 0))]})
    return sorted(out, key=lambda r: -r["mcap"])

"""Teknik ve istatistik ekranları: TA SINY BETA HVT CORR SPRD"""
from __future__ import annotations

import math
import re
import time
import zlib
from bisect import bisect_right
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, req, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, borsa, etken, ev as evi, expr, fund, inst, kiyas, market, quotes, reg, series, stats as st, surum, ta, yurtdisi
from . import _pazar, fn
from . import ui as U
from ._ortak import PRICED, ago, duyarlik, incoming, listele
from .piyasa import members, name, universe

TREND = ("EQ", "IDX", "ETF", "FON", "US", "INT", "W", "FX", "CMD", "RT", "CRY", "FUT")
VOLS = tuple(k for k in TREND if k != "RT")
FREQ = [("D", "Günlük"), ("W", "Haftalık"), ("M", "Aylık")]
STEP = {"D": 252, "W": 52, "M": 12}
UNIT = {"D": "gün", "W": "hafta", "M": "ay"}
EKLI = {"gün": ("günün", "günde", "gündür", "gündeki"), "hafta": ("haftanın", "haftada", "haftadır", "haftadaki"), "ay": ("ayın", "ayda", "aydır", "aydaki")}
PAST = "Geçmişteki sonuç geleceği göstermez."
LOCAL = kiyas.LOCAL            # İstanbul'da kapanan fiyatlar


# --- ortak yardımcılar --------------------------------------------------------------------------------------
def _hl(h: dict) -> Tuple[list, list]:
    """En yüksek ve en düşük; kaynakta yoksa kapanış."""
    return [a if a is not None else b for a, b in zip(h["h"], h["c"])], [a if a is not None else b for a, b in zip(h["l"], h["c"])]


def _ranged(h: dict, n: int = 250) -> bool:
    """Son günlerde gün içi aralık ve açılış var mı?"""
    k = min(n, len(h["d"]))
    return k > 20 and sum(1 for o, a, b in zip(h["o"][-k:], h["h"][-k:], h["l"][-k:]) if None not in (o, a, b) and a > b) > 0.8 * k


def _ended(c, d: int, code: str = "") -> bool:
    """Artık işlem görmeyen sembolü bildirir; pencereler o zaman bugünden değil son işlem gününden geriye sayılır."""
    if d >= ago(days=15):
        return False
    c.warn(f"{code or c.code} {tr.day(d)} gününden sonra işlem görmedi; bütün değerler o güne ait.")
    return True


def _words_of(c) -> List[str]:
    """Komuttaki öteki sözcükler; virgül ve noktalı virgül boşlukla aynıdır."""
    return " ".join(c.args).replace(",", " ").replace(";", " ").split()


def _live(h: dict, sym: str) -> bool:
    """Seriden yeni olan kotasyonu son mum olarak ekler. Eklenmişse True."""
    if not h["d"] or expr.is_expr(sym):
        return False
    q = quotes.get(sym)
    if not quotes.newer(q, h["d"][-1]):
        return False
    for k, v in (("d", q["d"]), ("o", q["o"]), ("h", max(x for x in (q["h"], q["px"]) if x)), ("l", min(x for x in (q["l"], q["px"]) if x)), ("c", q["px"]), ("v", None), ("val", None)):
        h[k] = list(h[k]) + [v]
    return True


def _since(s: Sequence[Optional[int]]) -> Optional[int]:
    """Son durum kaç çubuktur sürüyor? Serinin başından beri değişmediyse None."""
    n = len(s)
    if not n or s[-1] is None:
        return None
    i = n - 1
    while i > 0 and s[i - 1] == s[-1]:
        i -= 1
    return n - i if i > 0 and s[i - 1] is not None else None


def _sg(x: Optional[float], dead: float = 0.0) -> Optional[int]:
    return None if x is None else 1 if x > dead else -1 if x < -dead else 0


def _place(v: Sequence[Optional[float]], n: int = 500) -> Optional[float]:
    """Son değerin, son n değer içindeki yüzdeliği."""
    q = [x for x in v[-n:] if x is not None]
    return st.rank_pct(q[-1], q) if len(q) >= 60 and v[-1] is not None else None


def _sub(a, b, k: float = 1.0) -> list:
    return [None if x is None or y is None else (x - y) * k for x, y in zip(a, b)]


def _gap(a, b) -> list:
    """a'nın b'ye uzaklığı, %"""
    return [None if x is None or not y else (x / y - 1) * 100 for x, y in zip(a, b)]


ARROW = {1: "▲ ", -1: "▼ ", 0: "• "}
TONE = {1: "up", -1: "down", 0: "mute"}


def _state(s: Optional[int], text: str, tip: str = "") -> dict:
    return U.cell(None, "Bu gösterge için yeterli geçmiş yok") if s is None else U.cell(ARROW[s] + text, tip, TONE[s])


# --- TA: göstergeler ------------------------------------------------------------------------------------------
def indicators(h: dict, vol: bool = True, ranged: bool = True, per: int = 252) -> List[dict]:
    """Gösterge satırları: {k, g, n, v (değer), f (biçim), s (durum serisi), say (açıklama), p (yüzdelik), d (fiyatın çizgiye uzaklığı, %), tip}. s: 1 olumlu, −1 olumsuz, 0 nötr.
    per: bir yıldaki mum sayısı (haftalıkta 52, aylıkta 12); yıllığa çevirmede ve yazılan birimde kullanılır."""
    c = h["c"]
    hi, lo = _hl(h)
    out: List[dict] = []

    def put(k, g, n, v, f, s, say, tip="", dirless=False, hist=None):
        if not v or v[-1] is None:
            return
        out.append({"k": k, "g": g, "n": n, "v": v[-1], "f": f, "s": s, "say": say, "p": _place(hist if hist is not None else v), "d": hist[-1] if hist else None, "tip": tip, "dirless": dirless})

    P = lambda x: ("−" if x < 0 else "") + "%" + tr.fmt(abs(x), 1)
    of, u_ = {52: ("haftalık", "hafta"), 12: ("aylık", "ay")}.get(per, ("günlük", "gün"))
    inn, loc = EKLI[u_][:2]          # günün, günde
    side = lambda d: f"fiyat {P(abs(d))} {'üstünde' if d >= 0 else 'altında'}"
    for n in (20, 50, 100, 200):
        m = ta.sma(c, n)
        d = _gap(c, m)
        put(f"sma{n}", "Trend", f"{n} {of} ortalama", m, "px", [_sg(x) for x in d], side(d[-1] or 0), "Basit ortalama; son sütun fiyatın ortalamaya uzaklığının yüzdeliğidir", hist=d)
    a, b = ta.sma(c, 50), ta.sma(c, 200)
    d = _gap(a, b)
    put("cross", "Trend", f"50 / 200 {of} ortalama", d, "pct", [_sg(x) for x in d], "50'lik üstte" if (d[-1] or 0) > 0 else "50'lik altta", "50'lik ortalamanın 200'lüğe uzaklığı. Yukarı kesişime altın, aşağı kesişime ölüm kesişimi denir")
    sl = [None if i < 20 or x is None or b[i - 20] is None else (x / b[i - 20] - 1) * 100 for i, x in enumerate(b)]
    put("slope", "Trend", f"Eğim, 200 {of} ortalama", sl, "pct", [_sg(x) for x in sl], "yükseliyor" if (sl[-1] or 0) > 0 else "alçalıyor", f"200 {of} ortalamanın son 20 {loc} değişimi")
    v, dr = ta.supertrend(hi, lo, c)
    put("st", "Trend", "Supertrend 10,3", v, "px", [x or None for x in dr], "yükseliş yönünde" if dr and dr[-1] > 0 else "düşüş yönünde", "Aralığa göre uzaklığı değişen iz süren çizgi; değer, yönün döneceği fiyattır", hist=_gap(c, v))
    ic = ta.ichimoku(hi, lo, c)
    sh = lambda x: [None] * 26 + x[:-26] if len(x) > 26 else [None] * len(x)
    ca_, cb_ = sh(ic["a"]), sh(ic["b"])
    top, bot = [None if None in (x, y) else max(x, y) for x, y in zip(ca_, cb_)], [None if None in (x, y) else min(x, y) for x, y in zip(ca_, cb_)]
    s = [None if x is None or u is None else 1 if x > u else -1 if x < w else 0 for x, u, w in zip(c, top, bot)]
    if s and s[-1] is not None:
        put("ichi", "Trend", "Ichimoku bulutu", top if s[-1] >= 0 else bot, "px", s, {1: "bulutun üstünde", -1: "bulutun altında", 0: "bulutun içinde"}[s[-1]], "9,26,52. Değer: bulutun fiyata yakın kenarı", hist=_gap(c, top))
    ps = ta.psar(hi, lo)
    put("psar", "Trend", "Parabolik SAR", ps, "px", [None if None in (x, y) else _sg(x - y) for x, y in zip(c, ps)], "fiyatın altında" if ps and ps[-1] is not None and c[-1] > ps[-1] else "fiyatın üstünde", "İz süren durdurma noktası", hist=_gap(c, ps))
    ax, p, m = ta.adx(hi, lo, c)
    if ranged:
        put("adx", "Trend", "ADX 14", ax, "n0", [None if None in (x, y, z) else 0 if x < 20 else _sg(y - z) for x, y, z in zip(ax, p, m)],
            "trend zayıf" if (ax[-1] or 0) < 20 else ("yükseliş" if (p[-1] or 0) > (m[-1] or 0) else "düşüş") + (" trendi güçlü" if ax[-1] >= 25 else " trendi oluşuyor"), "Trendin gücü: 20 altı yönsüz, 25 üstü belirgin. Yönü +DI ile −DI'nin farkı verir")
    n = 100
    if len(c) > n:
        ln = [math.log(x) if x and x > 0 else None for x in c]
        if all(x is not None for x in ln[-n:]):
            y, g = ta.linreg(ln, n)
            o = st.ols(ln[-n:], list(range(n)))
            r2 = o["r2"] if o else 0
            yr = [None if x is None else (math.exp(max(-5, min(5, x * per))) - 1) * 100 for x in g]
            put("reg", "Trend", f"100 {of} eğilim", yr, "pct", [_sg(x) for x in g], f"uyum (R²) {tr.fmt(r2, 2)}" + (", düzgün" if r2 > 0.7 else ", dağınık" if r2 < 0.3 else ""), f"Fiyata en iyi uyan doğrunun eğimi, yıllığa çevrilmiş (logaritmik fiyat, son 100 {u_}). R² 1'e yaklaştıkça fiyat doğruya yakın gitmiştir")
    r = ta.rsi(c)
    x = r[-1] if r else None
    if x is not None:
        put("rsi", "Momentum", "RSI 14", r, "n0", [_sg(None if q is None else q - 50) for q in r], "aşırı alım bölgesi" if x >= 70 else "aşırı satım bölgesi" if x <= 30 else "50'nin üstünde" if x >= 50 else "50'nin altında", "Wilder yumuşatması. 70 üstü aşırı alım, 30 altı aşırı satım; güçlü trendde uzun süre uçta kalabilir")
    mm, sg, q = ta.macd(c)
    put("macd", "Momentum", "MACD 12,26,9", [None if a_ is None or not b_ else a_ / b_ * 100 for a_, b_ in zip(q, c)], "pct", [_sg(z) for z in q], ("sinyal üstü" if (q[-1] or 0) > 0 else "sinyal altı") + (", sıfır üstü" if (mm[-1] or 0) > 0 else ", sıfır altı"), "Durum: MACD'nin sinyal çizgisine ve sıfıra göre yeri. Değer: histogram ÷ fiyat")
    if ranged:
        k, d_ = ta.stoch(hi, lo, c)
        x = k[-1]
        if x is not None and d_[-1] is not None:
            put("stoch", "Momentum", "Stokastik 14,3,3", k, "n0", [None if z is None else _sg(z - 50) for z in k], "aşırı alım bölgesi" if x >= 80 else "aşırı satım bölgesi" if x <= 20 else "orta bölge", f"Kapanışın son 14 {inn} aralığındaki yeri: 0 en düşük, 100 en yüksek")
        cc = ta.cci(hi, lo, c)
        put("cci", "Momentum", "CCI 20", cc, "n0", [None if z is None else _sg(z, 100) for z in cc], "+100 üstünde" if (cc[-1] or 0) > 100 else "−100 altında" if (cc[-1] or 0) < -100 else "olağan aralıkta", "Tipik fiyatın ortalamadan sapması; ±100 dışı güçlü hareket")
    ro = ta.roc(c, 20)
    put("roc", "Momentum", f"20 {of} getiri", ro, "pct", [_sg(z) for z in ro], "artıda" if (ro[-1] or 0) > 0 else "ekside")
    # hacim: yalnız tamamlanan çubuklar
    e = len(c)
    while e and not h["v"][e - 1]:
        e -= 1
    if vol and e > 60 and e >= len(c) - 2 and sum(1 for z in h["v"][e - 60:e] if z) > 50:
        cv, vv, val, hh, ll = c[:e], [z or 0 for z in h["v"][:e]], h["val"][:e], hi[:e], lo[:e]
        base = val if sum(1 for z in val[-60:] if z) > 50 else [None if None in (z, w) else z * w for z, w in zip(vv, cv)]
        av = ta.sma([z or 0 for z in base], 20)
        rv = [None] + [None if not a_ or b_ is None else b_ / a_ for a_, b_ in zip(av, base[1:])]
        ch = [0] + [1 if y > x else -1 if y < x else 0 for x, y in zip(cv, cv[1:])]
        put("rvol", "Hacim", "Göreli hacim", rv, "x", [None if z is None else (w if z > 1.5 else 0) for z, w in zip(rv, ch)], (f"yükselen {loc} yoğun" if ch[-1] > 0 else f"düşen {loc} yoğun") if (rv[-1] or 0) > 1.5 else "olağan" if (rv[-1] or 0) > 0.6 else "ilgisiz", f"Son {inn} işlem değeri ÷ önceki 20 {inn} ortalaması")
        ob = ta.obv(cv, vv)
        d = _sub(ob, ta.sma(ob, 50))
        up20 = cv[-1] > cv[-21]
        dv = "hacim yükselişi desteklemiyor" if up20 and ob[-1] < ob[-21] else "düşerken alım birikiyor" if not up20 and ob[-1] > ob[-21] else "birikim" if (d[-1] or 0) > 0 else "dağıtım"
        put("obv", "Hacim", "Denge hacmi (OBV)", ob, "big", [_sg(z) for z in d], dv, f"Yükselen {inn} hacmi eklenir, düşenin hacmi çıkarılır; durum 50 {of} ortalamasına göredir", hist=d)
        if ranged:
            mf = ta.mfi(hh, ll, cv, vv)
            x = mf[-1] or 0
            put("mfi", "Hacim", "Para akışı endeksi 14", mf, "n0", [None if z is None else _sg(z - 50) for z in mf], "aşırı alım bölgesi" if x >= 80 else "aşırı satım bölgesi" if x <= 20 else "para girişi ağır basıyor" if x > 50 else "para çıkışı ağır basıyor", "Hacim ağırlıklı RSI")
            cm = ta.cmf(hh, ll, cv, vv)
            put("cmf", "Hacim", "Chaikin para akışı 20", cm, "n2", [None if z is None else _sg(z, 0.05) for z in cm], "alıcılar baskın" if (cm[-1] or 0) > 0.05 else "satıcılar baskın" if (cm[-1] or 0) < -0.05 else "dengede", f"Kapanışın {of} aralıktaki yerinin hacim ağırlıklı ortalaması; artı: kapanışlar aralığın üst yarısında")
        y0 = next((i for i, z in enumerate(h["d"][:e]) if z // 10000 == h["d"][e - 1] // 10000), None)
        if y0 is not None and e - y0 > 5:
            vw = ta.vwap(hh, ll, cv, val, vv, y0)
            put("vwap", "Hacim", "Yılbaşından VWAP", vw, "px", [None if None in (z, w) else _sg(z - w) for z, w in zip(cv, vw)], side((cv[-1] / vw[-1] - 1) * 100) if vw[-1] else "", "Bu yılın hacim ağırlıklı ortalama fiyatı: üstündeyse bu yıl alanlar ortalama olarak kârda", hist=[])
    if ranged:
        at = _gap([None if None in (x, y) else x + y for x, y in zip(ta.atr(hi, lo, c), c)], c)
        pl = _place(at)
        put("atr", "Oynaklık", "ATR 14", at, "pc", [0] * len(c), "geçmişine göre geniş" if (pl or 50) > 80 else "geçmişine göre dar" if (pl or 50) < 20 else "olağan", f"Ortalama {of} aralık (en yüksek − en düşük) ÷ fiyat", True)
    m, u, w = ta.bollinger(c)
    pb = [None if None in (x, y, z) or y == z else (x - z) / (y - z) * 100 for x, y, z in zip(c, u, w)]
    x = pb[-1]
    if x is not None:
        put("pb", "Oynaklık", "Bollinger konumu", pb, "n0", [0] * len(c), "üst bandın dışında" if x > 100 else "alt bandın dışında" if x < 0 else "üst yarıda" if x > 50 else "alt yarıda", "0 alt bant, 100 üst bant (20 ortalama ± 2 standart sapma)", True)
    bw = [None if None in (x, y, z) or not x else (y - z) / x * 100 for x, y, z in zip(m, u, w)]
    pl = _place(bw)
    put("bw", "Oynaklık", "Bollinger bant genişliği", bw, "pc", [0] * len(c), "sıkışma" if (pl if pl is not None else 50) < 10 else "çok geniş" if (pl or 50) > 90 else "olağan", "Bantlar arası mesafe ÷ ortalama. Sıkışma: geçmişinin en dar yüzde onunda, çoğu kez sert hareketin öncesi", True)
    v20 = reg.vol_close(c, 20, per)
    pl = _place(v20)
    put("hv", "Oynaklık", f"Oynaklık, 20 {u_}", v20, "pc", [0] * len(c), "geçmişine göre yüksek" if (pl or 50) > 80 else "geçmişine göre düşük" if (pl or 50) < 20 else "olağan", f"{of.capitalize()} getirilerin standart sapması, yıllığa çevrilmiş. Ayrıntı HVT ekranında", True)
    return out


def balance(rows: List[dict]) -> Tuple[int, int, int]:
    """(olumlu, olumsuz, nötr) gösterge sayısı; oynaklık göstergeleri yön bildirmediği için sayılmaz."""
    s = [r["s"][-1] for r in rows if not r["dirless"] and r["s"][-1] is not None]
    return sum(1 for x in s if x > 0), sum(1 for x in s if x < 0), sum(1 for x in s if x == 0)


# --- TA: seviyeler ve hacim profili ---------------------------------------------------------------------------
def profile(h: dict, days: int = 250, bins: int = 24) -> Optional[dict]:
    """Fiyata göre hacim. Günün hacmi o günün düşük–yüksek aralığına eşit yayılır; gün içi dağılım kaynakta yoktur.
    Dönen: bot (alt sınır), w (aralık), q (paylar, %), poc (en yoğun fiyat), lo/hi (hacmin %70'inin döndüğü alan)."""
    hi, lo = _hl(h)
    rs = [(a, b, v) for a, b, v in zip(hi[-days:], lo[-days:], h["v"][-days:]) if v and a and b]
    if len(rs) < 30:
        return None
    top, bot = max(x[0] for x in rs), min(x[1] for x in rs)
    if not top > bot:
        return None
    w = (top - bot) / bins
    q = [0.0] * bins
    for a, b, v in rs:
        i, j = min(bins - 1, int((b - bot) / w)), min(bins - 1, int((a - bot) / w))
        for k in range(i, j + 1):
            q[k] += v if i == j else v * max(0.0, min(a, bot + (k + 1) * w) - max(b, bot + k * w)) / (a - b)
    tot = sum(q)
    p = max(range(bins), key=lambda k: q[k])
    i = j = p
    got = q[p]
    while got < 0.7 * tot:
        a, b = q[i - 1] if i else -1, q[j + 1] if j < bins - 1 else -1
        if a >= b:
            i -= 1
            got += a
        else:
            j += 1
            got += b
    return {"bot": bot, "w": w, "q": [x / tot * 100 for x in q], "poc": bot + (p + 0.5) * w, "lo": bot + i * w, "hi": bot + (j + 1) * w}


def _merge(pts: List[Tuple[float, str, int]], tol: float) -> List[dict]:
    """Birbirine tol'dan yakın fiyatları tek seviyede toplar."""
    out: List[dict] = []
    for p, t, k in sorted(pts):
        g = out[-1] if out else None
        if g and p - g["ps"][0] <= tol:
            g["ps"].append(p)
            g["why"].append(t)
            g["n"] += k
        else:
            out.append({"ps": [p], "why": [t], "n": k})
    for g in out:
        g["p"] = sum(g["ps"]) / len(g["ps"])
    return out


def levels(h: dict, px: float, atr: float, prof: Optional[dict] = None) -> List[dict]:
    """Destek ve dirençler, fiyata göre artan: salınım dönüşleri, 52 hafta uçları, ortalamalar, haftalık pivot ve hacim alanı."""
    hi, lo = _hl(h)
    n = len(hi)
    a = max(0, n - 300)
    i1, i2 = ta.swings(hi[a:], lo[a:], 5)
    turn = [(hi[a + i], tr.day(h["d"][a + i]), h["d"][a + i]) for i in i1] + [(lo[a + i], tr.day(h["d"][a + i]), h["d"][a + i]) for i in i2]
    pts: List[Tuple[float, str, int]] = []
    for g in _merge([(p, str(d), 1) for p, _, d in turn], max(atr * 0.6, px * 0.006)):
        last = tr.day(max(int(x) for x in g["why"]))
        pts.append((g["p"], f"{g['n']} dönüş, son {last}" if g["n"] > 1 else f"dönüş {last}", g["n"]))
    y = min(250, n)
    if y >= 20:
        pts += [(max(hi[-y:]), "52 hafta zirvesi" if y == 250 else "dönem zirvesi", 2), (min(lo[-y:]), "52 hafta dibi" if y == 250 else "dönem dibi", 2)]
    for k in (50, 100, 200):
        m = ta.sma(h["c"][-k - 1:], k)
        if m and m[-1]:
            pts.append((m[-1], f"{k} günlük ortalama", 1))
    w = bars.resample({k: v[-15:] for k, v in h.items()}, "W")
    j = -1 if tr.to_date(w["d"][-1]).weekday() >= 4 else -2          # son tamamlanan hafta
    if len(w["d"]) > 1 and _ranged(h, 60):
        pv = ta.pivots(w["h"][j], w["l"][j], w["c"][j])
        pts += [(pv[k], f"haftalık pivot {k}", 1) for k in ("S2", "S1", "P", "R1", "R2") if pv[k] > 0]
    if prof:
        pts += [(prof["poc"], "en yoğun işlem fiyatı", 2), (prof["hi"], "hacim alanının üstü", 1), (prof["lo"], "hacim alanının altı", 1)]
    return _merge([p for p in pts if p[0] and p[0] > 0], max(atr * 0.35, px * 0.003))


def nearest(xs: List[dict], n: int = 6) -> List[dict]:
    """En yakın n seviye. Yılın zirvesi ya da dibi daha uzaktaysa son sırayı o alır."""
    far = [l for l in xs[n:] if any(w.endswith(("zirvesi", "dibi")) for w in l["why"])]
    return xs[:n - 1] + far[:1] if far else xs[:n]


# --- TA: sinyaller ve geçmiş sonuçları --------------------------------------------------------------------------
SURE = 3.0         # sinyal karnesinde belirgin sayılan t. 20 sinyal × 3 süre, 60 ölçüm birden yapıldığı için 2 yetmez: onu ikisi üçü şansla da geçer
SIG: Dict[str, Tuple[str, int, str]] = {
    "gc": ("50 günlük ortalama 200 günlüğü yukarı kesti", 1, "Altın kesişim"), "dc": ("50 günlük ortalama 200 günlüğü aşağı kesti", -1, "Ölüm kesişimi"),
    "p200u": ("Fiyat 200 günlük ortalamanın üstüne çıktı", 1, "En az 10 gün altında kaldıktan sonra"), "p200d": ("Fiyat 200 günlük ortalamanın altına indi", -1, "En az 10 gün üstünde kaldıktan sonra"),
    "stu": ("Supertrend yükselişe döndü", 1, "10,3"), "std": ("Supertrend düşüşe döndü", -1, "10,3"),
    "ichu": ("Ichimoku bulutunun üstüne çıktı", 1, "Son 10 günde ilk kez"), "ichd": ("Ichimoku bulutunun altına indi", -1, "Son 10 günde ilk kez"),
    "hi52": ("52 haftanın en yüksek kapanışı", 1, "Son 60 günde ilk kez"), "lo52": ("52 haftanın en düşük kapanışı", -1, "Son 60 günde ilk kez"),
    "dcu": ("55 günün en yüksek kapanışı", 1, "Son 20 günde ilk kez"), "dcd": ("55 günün en düşük kapanışı", -1, "Son 20 günde ilk kez"),
    "rsiu": ("RSI 30'un üstüne döndü", 1, "Aşırı satımdan çıkış"), "rsid": ("RSI 70'in altına döndü", -1, "Aşırı alımdan çıkış"),
    "macu": ("MACD sıfırın altında yukarı kesti", 1, "MACD, sıfırın altındayken sinyal çizgisinin üstüne çıktı"), "macd": ("MACD sıfırın üstünde aşağı kesti", -1, "MACD, sıfırın üstündeyken sinyal çizgisinin altına indi"),
    "sqzu": ("Sıkışmadan yukarı çıkış", 1, "Bantlar 120 günün en darına yakınken kapanış üst bandın üstünde"), "sqzd": ("Sıkışmadan aşağı çıkış", -1, "Bantlar 120 günün en darına yakınken kapanış alt bandın altında"),
    "volu": ("Hacim patlaması, yükseliş günü", 1, "İşlem değeri 20 gün ortalamasının 3 katı, gün en az %3 artıda"), "vold": ("Hacim patlaması, düşüş günü", -1, "İşlem değeri 20 gün ortalamasının 3 katı, gün en az %3 ekside"),
}
NEAR = tuple(k for k in SIG if k not in ("stu", "std", "ichu", "ichd", "volu", "vold"))          # yalnız kapanışla bulunabilen sinyaller
HOR = (5, 20, 60)


def events(h: dict, ranged: bool = True) -> Dict[str, List[int]]:
    """Her sinyalin oluştuğu çubukların sırası. Yalnız o güne kadarki veriyi kullanır. ranged=False: elde yalnız kapanış var, gün içi aralık ve hacim isteyen sinyaller aranmaz."""
    c, n = h["c"], len(h["c"])
    hi, lo = _hl(h)
    out: Dict[str, List[int]] = {k: [] for k in SIG}
    if n < 60:
        return {}
    s50, s200 = ta.sma(c, 50), ta.sma(c, 200)
    r = ta.rsi(c)
    m, sg, _ = ta.macd(c)
    dr = ta.supertrend(hi, lo, c)[1] if ranged else [0] * n
    ic = ta.ichimoku(hi, lo, c) if ranged else {"a": [None] * n, "b": [None] * n}
    mean, var = reg._roll(c, 20)
    up = [None if x is None else x + 2 * math.sqrt(v * 0.95) for x, v in zip(mean, var)]          # 0,95: örneklem varyansından bant tanımındaki varyansa
    dn = [None if x is None else 2 * x - u for x, u in zip(mean, up)]
    bw = [None if x is None or not x else (u - d) / x for x, u, d in zip(mean, up, dn)]
    tight = ta.lowest(bw, 120)
    h55, l55, h250, l250 = ta.highest(c, 55), ta.lowest(c, 55), ta.highest(c, 250), ta.lowest(c, 250)
    val = [0.0] * n if not ranged else [x or 0 for x in h["val"]] if any(h["val"][-60:]) else [(x or 0) * y for x, y in zip(h["v"], c)]
    avg = ta.sma(val, 20)
    last = {k: -999 for k in SIG}

    def hit(k: str, i: int, quiet: int = 0) -> None:
        if i - last[k] > quiet:
            out[k].append(i)
        last[k] = i
    side = 0          # 200 günlüğün hangi yanında kaç gündür: artı üst, eksi alt
    cloud = None
    for i in range(1, n):
        x, p = c[i], c[i - 1]
        if None not in (s50[i], s200[i], s50[i - 1], s200[i - 1]):
            if s50[i - 1] <= s200[i - 1] and s50[i] > s200[i]:
                hit("gc", i)
            elif s50[i - 1] >= s200[i - 1] and s50[i] < s200[i]:
                hit("dc", i)
        if s200[i] is not None:
            if x > s200[i]:
                if side <= -10:
                    hit("p200u", i)
                side = max(side, 0) + 1
            elif x < s200[i]:
                if side >= 10:
                    hit("p200d", i)
                side = min(side, 0) - 1
        if r[i] is not None and r[i - 1] is not None:
            if r[i - 1] < 30 <= r[i]:
                hit("rsiu", i)
            elif r[i - 1] > 70 >= r[i]:
                hit("rsid", i)
        if None not in (m[i], sg[i], m[i - 1], sg[i - 1]):
            if m[i - 1] <= sg[i - 1] and m[i] > sg[i] and m[i] < 0:
                hit("macu", i)
            elif m[i - 1] >= sg[i - 1] and m[i] < sg[i] and m[i] > 0:
                hit("macd", i)
        if dr[i] and dr[i - 1] and dr[i] != dr[i - 1]:
            hit("stu" if dr[i] > 0 else "std", i)
        if i >= 26 and ic["a"][i - 26] is not None and ic["b"][i - 26] is not None:
            a, b = max(ic["a"][i - 26], ic["b"][i - 26]), min(ic["a"][i - 26], ic["b"][i - 26])
            q = 1 if x > a else -1 if x < b else 0
            if q == 1:
                if cloud is not None and cloud != 1:
                    hit("ichu", i, 10)
                last["ichu"] = i
            elif q == -1:
                if cloud is not None and cloud != -1:
                    hit("ichd", i, 10)
                last["ichd"] = i
            cloud = q
        if i >= 55 and h55[i - 1] is not None:
            if x > h55[i - 1]:
                hit("dcu", i, 20)
            elif x < l55[i - 1]:
                hit("dcd", i, 20)
        if i >= 250 and h250[i - 1] is not None:
            if x > h250[i - 1]:
                hit("hi52", i, 60)
            elif x < l250[i - 1]:
                hit("lo52", i, 60)
        if i >= 140 and up[i] is not None and tight[i] and any(bw[j] is not None and tight[j] and bw[j] <= tight[j] * 1.15 for j in range(i - 5, i)):
            if x > up[i] and p <= (up[i - 1] or x):
                hit("sqzu", i, 10)
            elif x < dn[i] and p >= (dn[i - 1] or x):
                hit("sqzd", i, 10)
        if avg[i - 1] and val[i] >= 3 * avg[i - 1] and p:
            if x / p >= 1.03:
                hit("volu", i)
            elif x / p <= 0.97:
                hit("vold", i)
    return out


def _bench(days: List[int], sym: str = "IDX:XU100") -> List[Optional[float]]:
    h = bars.hist(sym, fresh=False)
    f = bars.asof(h["d"], h["c"])
    return [f(d) for d in days]


def forward(c: Sequence[float], b: Optional[Sequence[Optional[float]]], k: int) -> List[Optional[float]]:
    """i gününde oluşan sinyale ertesi gün kapanışta uyulsaydı k gün sonraki getiri; b verilirse ölçütün getirisi düşülür (puan)."""
    n = len(c)
    out: List[Optional[float]] = [None] * n
    for i in range(n - k - 1):
        x = c[i + 1 + k] / c[i + 1] - 1
        if b is not None:
            if not b[i + 1] or not b[i + 1 + k]:
                continue
            x -= b[i + 1 + k] / b[i + 1] - 1
        out[i] = x * 100
    return out


def _tally(ev: Dict[str, List[int]], fw: Dict[int, List[Optional[float]]], base: Dict[int, Optional[float]]) -> Dict[str, dict]:
    out = {}
    for k, ix in ev.items():
        x = {"n": len(ix)}
        for w in HOR:
            v = [fw[w][i] for i in ix if fw[w][i] is not None]
            if v and base[w] is not None:
                x[f"m{w}"], x[f"n{w}"] = st.mean(v) - base[w], len(v)
                x[f"h{w}"] = 100 * sum(1 for y in v if y > 0) / len(v)
        out[k] = x
    return out


def _signal_stats() -> dict:
    """XU100 üyelerinde her sinyalden sonraki getiri, XU100'e göre. Yalnız hissenin o gün endekste olduğu günler sayılır; bugünkü üyelere bakmanın
    yaratacağı sağ kalma yanlılığı böylece girmez. Aynı ayın sinyalleri birbirinden bağımsız olmadığı için önce aylık ortalama alınır; ortalama ve t değeri aylar üzerindendir. 20 ve 60 günlük getiriler sonraki aylara taştığı için t değeri Newey–West'tir."""
    mem: Dict[int, set] = {}
    for i, d in mdb.tuples("SELECT inst,d FROM bist WHERE instr(substr(flags,1,instr(flags||'|','|')-1),'H')>0"):
        mem.setdefault(i, set()).add(d)
    codes = dict(mdb.tuples("SELECT id,sym FROM inst WHERE kind='EQ'"))
    sums = {w: [0.0, 0, 0] for w in HOR}
    acc: Dict[str, Dict[int, List[Tuple[int, float]]]] = {k: {w: [] for w in HOR} for k in SIG}
    cnt = {k: 0 for k in SIG}
    d0, d1 = 99999999, 0
    for i, ds in mem.items():
        if i not in codes:
            continue
        h = bars.hist(codes[i], fresh=False)
        if len(h["d"]) < 60:
            continue
        b = _bench(h["d"])
        fw = {w: forward(h["c"], b, w) for w in HOR}
        ok = [d in ds for d in h["d"]]
        d0, d1 = min(d0, h["d"][0]), max(d1, h["d"][-1])
        for w in HOR:
            q = [x for x, y in zip(fw[w], ok) if y and x is not None]
            sums[w][0] += math.fsum(q)
            sums[w][1] += len(q)
            sums[w][2] += sum(1 for x in q if x > 0)
        for k, ix in events(h).items():
            for j in ix:
                if ok[j]:
                    cnt[k] += 1
                    for w in HOR:
                        if fw[w][j] is not None:
                            acc[k][w].append((h["d"][j] // 100, fw[w][j]))
    base = {w: s / n if n else 0.0 for w, (s, n, _) in sums.items()}
    out = {}
    for k in SIG:
        x: Dict[str, float] = {"n": cnt[k]}
        for w in HOR:
            v = acc[k][w]
            if len(v) < 20:
                continue
            by: Dict[int, List[float]] = {}
            for mth, y in v:
                by.setdefault(mth // 100 * 12 + mth % 100, []).append(y - base[w])
            q = {m: st.mean(z) for m, z in by.items()}
            x[f"m{w}"], x[f"t{w}"] = st.mean(list(q.values())), reg.nw_t(q, math.ceil(w / 21)) if len(q) > 11 else None
            x[f"h{w}"] = 100 * sum(1 for _, y in v if y > 0) / len(v)
        out[k] = x
    return {"sig": out, "base": {str(w): v for w, v in base.items()}, "hit": {str(w): 100 * k / n if n else None for w, (_, n, k) in sums.items()}, "d0": d0, "d1": d1, "codes": len(mem)}




def _stamp() -> str:
    """Hesap kodunun özeti. Kod değişince saklanan sonuçlar kendiliğinden yenilenir; eski biçimli kayıt okunmaz."""
    k = 0
    for f in (__file__, reg.__file__, ta.__file__):
        try:
            with open(f, "rb") as h:
                k = zlib.crc32(h.read(), k)
        except OSError:
            pass
    return f"{k:08x}"


STAMP = _stamp()


def _kept(key: str, day, f: Callable[[], Any], wait: bool = True, rev: Any = None):
    """Günde bir kez yapılan ağır hesap. Sonuç ait olduğu günle saklanır; gün değişince aynı kaydın üstüne yazılır. rev: BIST fiyatlarına değil başka veriye bakan hesabın sürümü.
    wait=False: beklemez. Elde önceki günün sonucu varsa onu, hiç yoksa None döner; hesap arkada biter ve ekranlar yenilenir."""
    tag = f"{STAMP}:{day}:{surum.rev() if rev is None else rev}"
    v = cache.keep(key, tag, f, src="Hesaplandı", wait=12.0 if wait else 0)
    if v is None and not wait:
        hit = cache.read(key)
        return hit[0] if hit and hit[2].startswith(STAMP + ":") else None
    return v


def _karne_rows(own: Optional[Dict[str, dict]], ev: Dict[str, List[int]], days: List[int], ks: Optional[dict]) -> List[dict]:
    """Sinyal karnesi: bu hissede ve XU100 genelinde sinyalden sonraki getiri farkı."""
    out = []
    for k, (n, g, tip) in SIG.items():
        x, y = (own or {}).get(k) or {}, (ks or {}).get("sig", {}).get(k) or {}
        if own is not None and not x.get("n"):
            continue
        weak = lambda t: t is None or abs(t) < SURE
        r = {"n": U.cell(ARROW[g] + n, tip, TONE[g]), "last": days[ev[k][-1]] if ev.get(k) else None, "on": x.get("n"), "gn": y.get("n")}
        for w in HOR:
            few = (x.get(f"n{w}") or 0) < 5
            r[f"o{w}"] = U.cell(None if few else x.get(f"m{w}"), "5'ten az örnek: ortalama yazılmadı" if few else f"{x.get(f'n{w}')} örnek")
            r[f"g{w}"] = U.cell(y.get(f"m{w}"), f"t = {tr.fmt(y[f't{w}'], 1)}" + (": rastlantıdan ayrışmıyor" if weak(y.get(f"t{w}")) else ": belirgin") if y.get(f"t{w}") is not None else "", "mute" if weak(y.get(f"t{w}")) else "")
        r["gh"], r["gt"] = y.get("h20"), y.get("t20")
        out.append(r)
    return out


KARNE = [U.col("gn", "Örnek", "int", nm=True), U.col("g5", "5 gün", "pct", nm=True), U.col("g20", "20 gün", "pct"), U.col("g60", "60 gün", "pct", nm=True), U.col("gh", "İsabet, 20 gün", "pc", nm=True, tip="Sinyalden sonraki 20 günde XU100'ü geçenlerin payı", dec=0), U.col("gt", "t, 20 gün", "n1", nm=True, tip=f"Farkın belirsizliğine oranı. Mutlak değeri {tr.fmt(SURE, 0)}'ün altındaysa fark rastlantıdan ayrışmıyor")]


def _yaradi(own: Dict[str, dict], fw: List[Optional[float]], ks: Optional[dict], code: str) -> str:
    """Sinyaller geçmişte işe yaradı mı: olumlu ve olumsuz sinyallerden sonraki 20 günün farkı, BIST'te bir de XU100 genelindeki karne."""
    g = {}
    for yon in (1, -1):
        xs = [x for k, x in own.items() if SIG[k][1] == yon and x.get("n20")]
        n = sum(x["n20"] for x in xs)
        if n >= 20:
            g[yon] = (sum(x["m20"] * x["n20"] for x in xs) / n, n)
    out = []
    if len(g) == 2:
        (a, na), (b, nb) = g[1], g[-1]
        v = [x for x in fw if x is not None]
        hata = (st.std(v) or 0) * math.sqrt(1 / na + 1 / nb) if len(v) > 60 else 0          # aynı günlere denk gelen sinyaller bağımsız değildir; bu yüzden sınır 2 değil SURE
        out.append(f"{code}, sinyalden sonraki 20 günde olağan bir 20 güne göre ortalama ne kazandırmış: olumlu sinyalden sonra {tr.fmt(a, 1, True)} puan, olumsuz sinyalden sonra {tr.fmt(b, 1, True)} puan.")
        out.append("Aradaki fark rastlantıdan ayrışmıyor: bu ekran bugünü anlatır, yarını göstermez." if abs(a - b) < SURE * hata else
                   "Olumlular gerçekten daha iyi geçti; yine de geçmiş geleceğin sözü değildir." if a > b else "Olumsuzlar daha iyi geçti: bu hissede sinyallerin yönü ters çalışmış.")
    sig = {k: x for k, x in ((ks or {}).get("sig") or {}).items() if x.get("t20") is not None}
    if len(sig) >= 5:
        iyi = [k for k, x in sig.items() if abs(x["t20"]) >= SURE]
        out.append(f"XU100 hisselerinde denenen {len(sig)} sinyalin hiçbiri rastlantıdan ayrışmadı." if not iyi else
                   f"XU100 hisselerinde denenen {len(sig)} sinyalden rastlantıdan ayrışanlar: {', '.join(SIG[k][0] for k in iyi[:4])}.")
    return " ".join(out)


def _karne_note(ks: Optional[dict]) -> str:
    if not ks:
        return "XU100 geneli ilk kez hesaplanıyor; bitince ekran yenilenir."
    if not ks["codes"] or not ks["d1"]:
        return "XU100 geneli için yeterli geçmiş yok."
    b = ks["base"]
    return (f"Ertesi günün kapanışından alınıp tutulsaydı XU100'e göre getiri, eksi sıradan bir günün ortalaması (20 günde {tr.pct(b['20'], 1, True)}, isabet %{tr.fmt(ks['hit']['20'], 0)}). "
            f"Genel sütunlar {tr.month(ks['d0'] // 100)} – {tr.month(ks['d1'] // 100)} arasında o gün XU100'de olan {ks['codes']} hisseden, her ay eşit ağırlıkla. Soluk sayılar rastlantıdan ayrışmıyor: bu kadar çok sinyal birden denenince t değeri 3'ün altındaki sonuç şansla da çıkar. Temettü ve komisyon dahil değil. {PAST}")


FEW = {"D": ("sma20", "sma50", "sma200", "cross", "st", "ichi", "adx", "rsi", "macd", "roc")}


def _align_rows(tf: Dict[str, List[dict]], dec: int = 2) -> List[dict]:
    """Aynı göstergenin günlük, haftalık ve aylık durumu. Ortalamalarda fiyatın ortalamaya uzaklığı yazılır."""
    P = lambda x: tr.pct(x, 1, True)
    out = []
    for k in FEW["D"]:
        r: Dict[str, object] = {}
        for f, rows in tf.items():
            x = next((y for y in rows if y["k"] == k), None)
            if x is None:
                r[f] = U.cell(None, "Yeterli geçmiş yok")
                continue
            n, sma = re.sub("günlük|haftalık|aylık", "dönemlik", x["n"]), k.startswith("sma")
            r["n"] = U.cell(n, "Fiyatın bu ortalamaya uzaklığı") if sma else n
            v = P(x["d"]) if sma else tr.fmt(x["v"], 0) if x["f"] == "n0" else P(x["v"]) if x["f"] == "pct" else tr.fmt(x["v"], dec)
            r[f] = _state(x["s"][-1], v, x["say"] if sma or x["f"] == "n0" else "")
        if "n" in r:
            out.append(r)
    tot: Dict[str, object] = {"n": U.cell("Olumlu / olumsuz", "Yön bildiren bütün göstergeler; tabloda başlıcaları var"), "_s": "b"}
    for f, rows in tf.items():
        a, b, z = balance(rows)
        tot[f] = f"{a} / {b}" if a + b + z >= 5 else U.cell(None, "Yeterli geçmiş yok")
    return out + [tot]


def _words(c, d: Dict[str, dict], tf: Dict[str, List[dict]], near: Tuple[Optional[dict], Optional[dict]], px: float) -> str:
    """Ekranın tek paragraflık özeti; yalnız ekrandaki sayılardan kurulur."""
    def way(rows):
        a, b, _ = balance([r for r in rows if r["g"] == "Trend"])
        return None if a + b < 3 else "yukarı" if a >= 0.7 * (a + b) else "aşağı" if b >= 0.7 * (a + b) else "kararsız"
    w = [(n, way(tf[f])) for f, n in (("D", "günlükte"), ("W", "haftalıkta"), ("M", "aylıkta"))]
    w = [x for x in w if x[1]]
    out = "Trend " + ", ".join(f"{n} {y}" for n, y in w) + ". " if w else ""
    x = d.get("rsi")
    if x:
        out += f"RSI {tr.fmt(x['v'], 0)}, " + ("aşırı alım bölgesinde. " if x["v"] >= 70 else "aşırı satım bölgesinde. " if x["v"] <= 30 else "uçlarda değil. ")
    x = d.get("bw")
    if x and x["p"] is not None and x["p"] < 10:
        out += "Bantlar geçmişine göre çok dar: yönü belli olmayan sert bir hareketin öncesi olabilir. "
    up, dn = near
    f = lambda q: f"{tr.fmt(q['p'], inst.decimals(c.r) if c.r['kind'] != 'X' else 4)} (%{tr.fmt(abs(q['p'] / px - 1) * 100, 1)})"
    if up:
        out += f"Üstteki ilk belirgin seviye {f(up)}"
    if dn:
        out += (", alttaki " if up else "Alttaki ilk belirgin seviye ") + f(dn)
    return out + ("." if up or dn else "")


@fn("TA", "Teknik görünüm", "Analiz", kinds=TREND, alias=("TEKNIK", "STDY"), expr_ok=True, topics=("eod", "quotes", "snap"), refresh=300, ex="THYAO TA",
    desc="Göstergeler, günlük–haftalık–aylık uyum, destek ve direnç, hacim profili; her sinyalin geçmişte ne getirdiği. Bütün piyasa için SINY")
def teknik(c):
    """Göstergeler bölünmeye göre düzeltilmiş fiyatla hesaplanır. Süre sütunu, göstergenin bugünkü durumunun kaç gün, hafta ya da aydır sürdüğüdür.
    Yüzdelik, bugünkü değerin son 500 gün (hafta, ay) içindeki yeridir."""
    f = c.opt("f", "Gösterge sıklığı", FREQ, "D")
    h = bars.hist(c.sym, adj="split")
    pw = int(c.opt("pw", "Hacim profili", [("60", "3 ay"), ("120", "6 ay"), ("250", "1 yıl"), ("500", "2 yıl")], "250")) if sum(1 for x in h["v"][-60:] if x) >= 30 else 0
    if len([x for x in h["c"] if x is not None]) < 30:
        raise NoData("Teknik görünüm için en az 30 işlem günü gerekir", f"Bulunan: {len(h['d'])} gün.")
    ix = [i for i, x in enumerate(h["c"]) if x is not None and x > 0]
    h = {k: [v[i] for i in ix] for k, v in h.items()}
    full = {k: v[-2600:] for k, v in h.items()}                    # tamamlanan günler, en çok on yıl: sinyaller ve profil
    live = _live(h, c.sym)
    k, x_ = c.r["kind"], c.r["kind"] == "X"
    q = None if x_ else c.quote()
    if x_:
        c.src("Hesaplandı", h["d"][-1])
    _ended(c, h["d"][-1])
    incoming(c)
    rg, far = _ranged(full), k in inst.FOREIGN
    if not rg and not (far and bars.coming(c.r)):
        c.warn("Kaynakta gün içi en yüksek ve en düşük yok; aralığa dayanan göstergeler (ADX, Stokastik, ATR) gösterilmiyor, ötekiler kapanıştan hesaplandı.")
    px = (q or {}).get("px") or h["c"][-1]
    tf = {w: indicators({k: v[-1500:] for k, v in (h if w == "D" else bars.resample(h, w)).items()}, ranged=rg, per=365 if w == "D" and c.r["kind"] == "CRY" else STEP[w]) for w, _ in FREQ}
    rows = tf[f]
    d = {r["k"]: r for r in rows}
    hi, lo = _hl(full)
    at = ta.atr(hi, lo, full["c"])[-1] or px * 0.02
    pf = profile(full, pw) if pw else None
    lv = levels(full, px, at, pf)
    up, dn = nearest([l for l in lv if l["p"] > px]), nearest([l for l in lv if l["p"] <= px][::-1])
    near = tuple(next((l for l in v if l["n"] > 1 and abs(l["p"] - px) < 5 * at), v[0] if v else None) for v in (up, dn))
    a, b, n0 = balance(rows)
    by = lambda g: balance([r for r in rows if r["g"] == g])
    dec = inst.decimals(c.r) if not x_ else 4
    tl = [("Gösterge dengesi", f"{a} olumlu, {b} olumsuz", "str", f"{n0} nötr", "str", "Yön bildiren göstergelerin sayımı; öngörü değildir")]
    for g in ("Trend", "Momentum", "Hacim"):
        u, v, z = by(g)
        if u + v + z:
            tl.append((g, f"{u} / {u + v + z}", "str", "olumlu gösterge", "str"))
    for l, t in ((near[0], "Yakın direnç"), (near[1], "Yakın destek")):
        if l:
            tl.append((t, tr.fmt(l["p"], dec), "str", (l["p"] / px - 1) * 100, "pct", "; ".join(l["why"])))
    out = [x for x in (U.tiles(tl), U.yorum(_words(c, {r["k"]: r for r in tf["D"]}, tf, near, px))) if x]
    s50, s200 = ta.sma(h["c"], 50), ta.sma(h["c"], 200)
    dd, i0 = h["d"], max(0, len(h["d"]) - 1000)
    ch = U.line("Fiyat ve ortalamalar", [U.series(c.code, dd[i0:], h["c"][i0:], color=1), *(U.series(f"{w} günlük", dd[i0:], [z and round(z, 4) for z in v[i0:]], color=j, w=1.5) for w, v, j in ((50, s50, 2), (200, s200, 3)) if v and v[-1])],
                f="px", dec=dec, h=250, range=366, log=True, refs=[(l["p"], t) for l, t in ((near[0], "direnç"), (near[1], "destek")) if l])
    out.append(U.row(ch, U.table("Üç sıklıkta aynı göstergeler", [U.col("n", "Gösterge")] + [U.col(w, l, "str") for w, l in FREQ], _align_rows(tf, dec), nosort=True, search=False, csv=False,
                                 note="Ortalama satırları fiyatın ortalamaya uzaklığıdır (50 / 200: iki ortalamanın arası). Supertrend ve Ichimoku satırındaki sayı fiyattır."), w=(3, 2)))
    since_ = lambda s: U.cell(None, "Elde olan geçmişin başından beri aynı" if s and s[-1] is not None else "") if _since(s) is None else _since(s)
    ir = [{"g": r["g"], "n": U.cell(r["n"], r["tip"]), "v": U.cell(r["v"], f=r["f"]), "s": _state(r["s"][-1], r["say"]) if not r["dirless"] else r["say"], "t": None if r["dirless"] else since_(r["s"]), "p": r["p"], "_d": dec, **({"_cmd": f"{c.sym} HVT"} if r["k"] in ("hv", "bw", "atr") and k in VOLS else {})} for r in rows]
    it = U.table(f"Göstergeler, {dict(FREQ)[f].lower()}", [U.col("n", "Gösterge"), U.col("v", "Değer", "px"), U.col("s", "Durum"), U.col("t", f"Süre, {UNIT[f]}", "int", tip=f"Bugünkü durum kaç {EKLI[UNIT[f]][2]} sürüyor"), U.col("p", "Yüzdelik", "n0", tip=f"Bugünkü değerin son 500 {EKLI[UNIT[f]][3]} yeri: 0 en düşük, 100 en yüksek. Ortalamalarda fiyatın ortalamaya uzaklığının yeridir")], ir, group="g", nosort=True, search=False,
                 note="Hacim göstergeleri tamamlanan günlerle hesaplanır." if live else None)
    lr = [{"p": l["p"], "u": (l["p"] / px - 1) * 100, "a": abs(l["p"] - px) / at, "w": "; ".join(l["why"]), "n": l["n"]} for l in up[::-1]]
    lr.append({"p": px, "w": "Son fiyat", "_s": "hl b"})
    lr += [{"p": l["p"], "u": (l["p"] / px - 1) * 100, "a": abs(l["p"] - px) / at, "w": "; ".join(l["why"]), "n": l["n"]} for l in dn]
    lt = U.table("Destek ve direnç", [U.col("p", "Fiyat", "px", dec=dec), U.col("u", "Uzaklık", "pct"), U.col("a", "ATR" if rg else "Günlük hareket", "n1", tip="Uzaklık, olağan bir günün " + ("aralığının (ATR)" if rg else "hareketinin") + " kaç katı"), U.col("n", "Dayanak", "int", tip="Seviyeyi destekleyen dönüş ve gösterge sayısı"), U.col("w", "Neden", "str", w="wide")], lr, nosort=True, search=False)
    right = [lt]
    if pf:
        n = len(pf["q"])
        rng = lambda i: f"{tr.fmt(pf['bot'] + i * pf['w'], 0 if px > 500 else dec)}–{tr.fmt(pf['bot'] + (i + 1) * pf['w'], 0 if px > 500 else dec)}"
        at_ = min(n - 1, max(0, int((px - pf["bot"]) / pf["w"])))
        cats = [("▸ " if i == at_ else "") + rng(i) for i in range(n)][::-1]
        above = sum(v for i, v in enumerate(pf["q"]) if pf["bot"] + (i + 0.5) * pf["w"] > px)
        right.append(U.bars("Hacim profili", cats, [{"name": "Son fiyatın altında", "v": [v if i <= at_ else None for i, v in enumerate(pf["q"])][::-1], "color": 1}, {"name": "Son fiyatın üstünde", "v": [v if i > at_ else None for i, v in enumerate(pf["q"])][::-1], "color": 2}], f="pc", horiz=True, stack=True,
                            note=f"Bugünkü fiyatın üstünde el değiştiren pay %{tr.fmt(above, 0)}. En yoğun fiyat {tr.fmt(pf['poc'], dec)}; hacmin %70'i {tr.fmt(pf['lo'], dec)} – {tr.fmt(pf['hi'], dec)} arasında. Varsayım: günün hacmi o günün düşük–yüksek aralığına eşit yayıldı."))
    out.append(U.row(it, {"t": "stack", "blocks": right}, w=(1, 1)))
    # sinyaller
    ev = events(full, rg or not far)
    tr_like = k in ("EQ", "ETF")
    kb = kiyas.of(c.r, fresh=False) if tr_like or far else None
    bn = [bars.asof(kb.d, kb.c)(x) for x in full["d"]] if kb else None
    wide = bn is not None and sum(x is not None for x in bn) > 0.8 * len(bn)          # endeksin geçmişi hisseninkinden çok kısaysa karne ölçütsüz kurulur
    fw = {w: forward(full["c"], bn if wide else None, w) for w in HOR}
    base = {w: st.mean([v for v in fw[w] if v is not None]) for w in HOR}
    own = _tally(ev, fw, base)
    since = tr.ymd(st.add_months(tr.to_date(full["d"][-1]), -4))
    rs = sorted(((full["d"][i], s_, i) for s_, v in ev.items() for i in v if full["d"][i] >= since), key=lambda t: (-t[0], t[1]))[:14]
    if rs:
        bl = (quotes.get(kb.sym)["px"] if kb.sym else 0) or kb.c[-1] if kb else None
        go = lambda s_: {"_cmd": f"SINY k={s_} g=5"} if not far else {"_cmd": f"SINY m={borsa.of(c.r).id} k={s_} g=5"} if s_ in NEAR else {}
        out.append(U.table("Son dört ayın sinyalleri", [U.col("d", "Gün", "date"), U.col("n", "Sinyal"), U.col("px", "O günkü fiyat", "px", dec=dec), U.col("r", "O günden beri", "pct")] + ([U.col("x", kb.to[0].upper() + kb.to[1:], "pct", tip=kb.tip)] if kb else []),
                           [{"d": dy, "n": U.cell(ARROW[SIG[s_][1]] + SIG[s_][0], SIG[s_][2], TONE[SIG[s_][1]]), "px": full["c"][i], "r": (px / full["c"][i] - 1) * 100, "x": ((px / full["c"][i]) / (bl / bn[i]) - 1) * 100 if kb and bl and bn[i] else None, **go(s_)} for dy, s_, i in rs], search=False, nosort=True, note="Satıra tıkla: aynı sinyalin son günlerde oluştuğu hisseler."))
    if ev:
        ks = _kept("ta:karne", surum.last(), _signal_stats, wait=False) if tr_like else None
        cols = [U.col("n", "Sinyal", w="wide"), U.col("last", "Son görülme", "date", nm=True)] + [U.col(k, n, f, top=c.code if tr_like else "", **kw) for k, n, f, kw in (("on", "Örnek", "int", {"tip": f"{c.code} geçmişinde kaç kez oluştu", **({"nm": True} if tr_like else {})}), ("o5", "5 gün", "pct", {"nm": True}), ("o20", "20 gün", "pct", {}), ("o60", "60 gün", "pct", {"nm": True}))]
        if tr_like:
            cols += [dict(x, top="XU100 geneli") for x in KARNE]
        soz = _yaradi(own, fw[20], ks, c.code)
        soz = soz and U.yorum(soz, title="Sinyaller işe yarıyor mu?")
        if soz:
            out.insert(2, soz)
        out.append(U.table("Bu sinyallerden sonra ne oldu?", cols, _karne_rows(own, ev, full["d"], ks), nosort=True, search=False,
                           note=_karne_note(ks) if tr_like else f"Ertesi günün kapanışından tutulsaydı {kb.to + ' ' if kb and wide else ''}getiri, eksi {c.code} için sıradan bir günün ortalaması. {tr.month(full['d'][0] // 100)} sonrası{'; temettü ve komisyon dahil değil' if far else ''}. {PAST}"))
    return out


def prepare() -> None:
    """Ekranların beklediği ağır hesaplar; bültenden sonra bir kez yapılır (SINY, TA, SPRD)."""
    last = surum.last()
    if last:
        scan()
        _kept("ta:karne", last, _signal_stats)
        _kept("makas:tarama", last, _pair_scan)


# --- SINY: bütün piyasada sinyaller ---------------------------------------------------------------------------------
_scan: Dict[int, List[dict]] = {}


def scan(back: int = 5) -> Tuple[int, List[int], List[dict]]:
    """Etkin hisselerin son günlerdeki sinyalleri: (son gün, günler, [{code, k, d}])"""
    P = market.panel(520)
    d = P.days[-1]
    if d not in _scan:
        def run():
            out = []
            first = P.days[-10:][0]
            for code in sorted(P.C):
                c = P.C[code]
                ix = [i for i in range(len(c)) if c[i]][-420:]
                if len(ix) < 60 or P.days[ix[-1]] < first:
                    continue
                h = {"d": [P.days[i] for i in ix], "c": [c[i] for i in ix], "h": [P.H[code][i] for i in ix], "l": [P.L[code][i] for i in ix], "val": [P.V[code][i] for i in ix], "v": [P.V[code][i] for i in ix]}
                for k, v in events(h).items():
                    out += [{"code": code, "k": k, "d": h["d"][i]} for i in v if h["d"][i] >= first]
            return out
        v = _kept("ta:tarama", d, run)
        _scan.clear()
        _scan[d] = v
    return d, P.days[-back:], [x for x in _scan[d] if x["d"] >= P.days[-back]]


@fn("SINY", "Teknik sinyaller", "Analiz", alias=("SINYAL", "TARAMATA"), topics=("eod", "quotes", "snap"), refresh=120, ex="SINY",
    desc="Bütün piyasada son günlerde oluşan teknik sinyaller ve her sinyalin geçmişteki karnesi")
def sinyaller(c):
    """Sinyaller gün sonu kapanışıyla oluşur. Karne, aynı sinyalin XU100 üyelerinde 2015'ten beri ortalama ne getirdiğini gösterir.
    Öteki borsalarda elde bir yılın kapanışları vardır: gün içi aralık ve hacim isteyen sinyaller aranmaz, karne çıkarılmaz."""
    b = _pazar.pick(c)
    if b.id != "TR":
        return _abroad(c, b)
    sn = universe(c, "XU100")
    back = int(c.opt("g", "Süre", [("1", "Son gün"), ("3", "3 gün"), ("5", "5 gün")], "1"))
    way = c.opt("y", "Yön", [("", "Hepsi"), ("1", "Olumlu"), ("-1", "Olumsuz")], "")
    only = c.opt("k", "Sinyal", [("", "Bütün sinyaller")] + [(k, v[0]) for k, v in SIG.items()], "", kind="select")
    d, days, xs = scan(back)
    c.sub = tr.day(d)
    xs = [x for x in xs if x["code"] in sn]
    ks = _kept("ta:karne", surum.last(), _signal_stats, wait=False)
    cnt = {k: sum(1 for x in xs if x["k"] == k) for k in SIG}
    a, b = sum(v for k, v in cnt.items() if SIG[k][1] > 0), sum(v for k, v in cnt.items() if SIG[k][1] < 0)
    many: Dict[str, int] = {}
    for x in xs:
        many[x["code"]] = many.get(x["code"], 0) + SIG[x["k"]][1]
    best = sorted(many.items(), key=lambda t: -t[1])
    out = [U.tiles([("Olumlu sinyal", a, "int", f"{len({x['code'] for x in xs if SIG[x['k']][1] > 0})} hissede", "str"), ("Olumsuz sinyal", b, "int", f"{len({x['code'] for x in xs if SIG[x['k']][1] < 0})} hissede", "str"),
                    ("En çok olumlu", best[0][0], "sym", f"{best[0][1]} sinyal", "str", "Olumlu eksi olumsuz sinyal sayısı", best[0][0] + " TA") if best and best[0][1] > 1 else None,
                    ("En çok olumsuz", best[-1][0], "sym", f"{-best[-1][1]} sinyal", "str", "Olumsuz eksi olumlu sinyal sayısı", best[-1][0] + " TA") if best and best[-1][1] < -1 else None])]
    rows = []
    for x in sorted(xs, key=lambda x: (-x["d"], x["code"])):
        n, g, tip = SIG[x["k"]]
        if way and str(g) != way or only and x["k"] != only:
            continue
        y, z = sn[x["code"]], (ks or {}).get("sig", {}).get(x["k"]) or {}
        t = z.get("t20")
        rows.append({"code": x["code"], "name": name(x["code"]), "sig": U.cell(ARROW[g] + n, tip, TONE[g]), "d": x["d"], "px": y.get("px"), "pct": y.get("pct"), "rvol": y.get("rvol"), "rsi": y.get("rsi"), "s200": y.get("sma200"), "rs3": y.get("rs3"),
                     "g20": U.cell(z.get("m20"), f"t = {tr.fmt(t, 1)}" if t is not None else "", "mute" if t is None or abs(t) < SURE else "")})
    out.append(U.table("Oluşan sinyaller", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sig", "Sinyal"), U.col("d", "Oluştuğu gün", "date"), U.col("px", "Fiyat", "px"), U.col("pct", "Son gün", "pct", tip="Son işlem gününün fiyat değişimi"), U.col("rvol", "Göreli hacim", "x", tip="Son günün işlem değeri ÷ önceki 20 günün ortalaması"), RSI_, U200, U.col("rs3", "XU100'e göre 3 ay", "pct", tip="Son üç ayın getirisi, XU100'ünkine göre"),
                                            U.col("g20", "Karnesi, 20 gün", "pct", tip="Aynı sinyalden sonra XU100 üyelerinde 20 günlük ortalama fark; soluksa rastlantıdan ayrışmıyor")], rows, cmd="{code} TA", limit=80, empty="Bu ölçütlerle sinyal yok"))
    if ks is None:
        out.insert(1, U.note("Sinyallerin geçmişteki karnesi hesaplanıyor; bitince ekran kendiliğinden yenilenir."))
    used = [k for k in SIG if cnt[k]]
    kr = _karne_rows(None, {}, days, ks)
    for r, k in zip(kr, SIG):
        r["now"] = cnt[k]
    out.append(U.row(U.bars("Türlerine göre sinyal sayısı", [SIG[k][0] for k in used], [{"name": "Olumlu", "v": [cnt[k] if SIG[k][1] > 0 else None for k in used], "color": "up"}, {"name": "Olumsuz", "v": [cnt[k] if SIG[k][1] < 0 else None for k in used], "color": "down"}], f="int", horiz=True, stack=True) if used else None,
                     U.table("Sinyal karnesi, XU100 üyeleri", [U.col("n", "Sinyal", w="wide"), U.col("now", "Şimdi", "int")] + KARNE, kr, search=False, note=_karne_note(ks)), w=(2, 3)))
    return out


RSI_ = U.col("rsi", "RSI", "n0", tip="Son 14 günün yükselişlerini düşüşleriyle kıyaslar, 0–100. 70 üstü aşırı alım, 30 altı aşırı satım sayılır")
U200 = U.col("s200", "200 günlük ort.", "pct", tip="Fiyatın 200 günlük ortalamaya uzaklığı")
FEW_ = 60          # bundan az büyük ve orta boy şirketi olan borsada bütün hisseler taranır


_yuzde: Dict[str, int] = {}        # borsa → arkada süren taramanın yüzdesi
ADIM = 2.0                         # yüzde bu kadar saniyede bir yenilenir


def _scan_abroad(m: str, codes: Sequence[str]) -> dict:
    G = yurtdisi.grid(m)
    want, out, n, at = set(codes), [], 0, time.monotonic()
    todo = [x for x in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *yurtdisi._grp(m)) if x[1] in want]
    _yuzde[m] = 0
    for nth, (i, code) in enumerate(todo):
        if time.monotonic() - at >= ADIM:
            _yuzde[m], at = 100 * nth // len(todo), time.monotonic()
            req.step()
        v = G.C.get(i)
        ix = [j for j, x in enumerate(v) if x] if v else []
        if len(ix) < 60 or ix[-1] < len(G.days) - 5:
            continue
        n += 1
        c = [v[j] for j in ix]
        for k, q in events({"d": ix, "c": c, "h": c, "l": c, "v": c, "val": c}, False).items():
            out += [[code, k, G.days[ix[j]]] for j in q if ix[j] >= len(G.days) - 10]
    _yuzde.pop(m, None)
    return {"days": G.days[-10:], "n": n, "xs": out}


def _abroad(c, b) -> list:
    """SINY, yabancı borsa: bir yıllık kapanışlardan bulunan sinyaller."""
    p = _pazar.pazar(c, b=b)
    big = lambda z: {k: v for k, v in p.sn.items() if (v.get("sz") or 0) >= z}
    few = len(big(3)) < FEW_
    z = 0 if few else int(c.opt("u", "Şirketler", [("5", "Büyük"), ("4", "Orta ve büyük"), ("3", "Küçük dahil")], "4" if len(big(4)) >= FEW_ else "3"))
    back = int(c.opt("g", "Süre", [("1", "Son gün"), ("3", "3 gün"), ("5", "5 gün")], "1"))
    way = c.opt("y", "Yön", [("", "Hepsi"), ("1", "Olumlu"), ("-1", "Olumsuz")], "")
    only = c.opt("k", "Sinyal", [("", "Bütün sinyaller")] + [(k, SIG[k][0]) for k in NEAR], "", kind="select")
    day, n = mdb.tuples("SELECT MAX(d),COUNT(*) FROM wsnap WHERE m=?", b.id)[0]
    if not n:
        raise NoData(f"{b.country} hisselerinin fiyat geçmişi daha inmedi", "Bir yıllık kapanışlar arka planda borsa borsa iner; ilerleme `SRC` ekranında.")
    all_ = list(p.sn if few else big(3))
    v = _kept("ta:tarama:" + b.id, day, lambda: _scan_abroad(b.id, all_), wait=False, rev=n)
    c.title, c.sub = f"Teknik sinyaller: {b.country}", ""
    if v is None:
        return [U.note(f"{b.country}: {tr.fmt(len(all_), 0)} hisse taranıyor, %{_yuzde.get(b.id, 0)}. Bitince ekran kendiliğinden açılır.")]
    if not v["n"]:
        raise NoData(f"{b.country} hisselerinde sinyal aramaya yetecek geçmiş yok", "En az 60 günlük kapanış gerekir.")
    days, sn = v["days"][-back:], big(z)
    c.sub = tr.day(days[-1])
    xs = [x for x in v["xs"] if x[2] in days and x[0] in sn]
    cnt = {k: sum(1 for x in xs if x[1] == k) for k in NEAR}
    many: Dict[str, int] = {}
    for x in xs:
        many[x[0]] = many.get(x[0], 0) + SIG[x[1]][1]
    best = sorted(many.items(), key=lambda t: (-t[1], -(sn[t[0]].get("mcap") or 0)))
    on = lambda g: sum(q for k, q in cnt.items() if SIG[k][1] == g)
    who = lambda g: f"{len({x[0] for x in xs if SIG[x[1]][1] == g})} hissede"
    out = [U.tiles([("Olumlu sinyal", on(1), "int", who(1), "str"), ("Olumsuz sinyal", on(-1), "int", who(-1), "str"), ("Taranan", len([k for k in sn if sn[k].get("sma20") is not None]), "int", "hisse", "str", "Seçilen büyüklükte, elde en az 60 günlük kapanışı olan hisseler"),
                    ("En çok olumlu", p.label(best[0][0]), "str", f"{best[0][1]} sinyal", "str", p.name(best[0][0]) + ". Olumlu eksi olumsuz sinyal sayısı", p.sym(best[0][0]) + " TA") if best and best[0][1] > 1 else None,
                    ("En çok olumsuz", p.label(best[-1][0]), "str", f"{-best[-1][1]} sinyal", "str", p.name(best[-1][0]) + ". Olumsuz eksi olumlu sinyal sayısı", p.sym(best[-1][0]) + " TA") if best and best[-1][1] < -1 else None])]
    rows = []
    for code, k, d in sorted(xs, key=lambda x: (-x[2], -(sn[x[0]].get("mcap") or 0), x[0])):
        q, g, tip = SIG[k]
        if way and str(g) != way or only and k != only:
            continue
        y = sn[code]
        rows.append({"code": U.link(code, p.sym(code)), "name": p.name(code), "sig": U.cell(ARROW[g] + q, tip, TONE[g]), "d": d, "px": y.get("px"), "pct": y.get("pct"), "rsi": y.get("rsi"), "s200": y.get("sma200"), "rs3": y.get("rs3"), "mcap": y.get("mcap"), "_cmd": p.sym(code) + " TA"})
    idx = kiyas.short(b.idx) if b.idx else kiyas.average_name(b)
    out.append(U.table("Oluşan sinyaller", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sig", "Sinyal"), U.col("d", "Oluştuğu gün", "date"), U.col("px", f"Fiyat, {p.ccy}", "px"), U.col("pct", "Son gün", "pct", tip="Son işlem gününün fiyat değişimi"), RSI_, U200, U.col("rs3", "3 ay, göreli", "pct", tip=f"Son üç ayın getirisi, {idx} ölçütüne göre"), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big")],
                       rows, limit=80, empty="Bu ölçütlerle sinyal yok", note="Büyük şirketler üstte. Sinyaller son bir yılın kapanışlarından bulunur; gün içi aralık ve hacim isteyenler (Supertrend, Ichimoku, hacim patlaması) aranmaz. Bir sinyalin tek hissede on yılda ne getirdiği, satıra tıklayınca açılan TA ekranının altındadır."))
    used = [k for k in NEAR if cnt[k]]
    if used:
        out.append(U.bars("Türlerine göre sinyal sayısı", [SIG[k][0] for k in used], [{"name": "Olumlu", "v": [cnt[k] if SIG[k][1] > 0 else None for k in used], "color": "up"}, {"name": "Olumsuz", "v": [cnt[k] if SIG[k][1] < 0 else None for k in used], "color": "down"}], f="int", horiz=True, stack=True))
    return out


# --- BETA -----------------------------------------------------------------------------------------------------------
WIN = [("0.5", "6 ay"), ("1", "1 yıl"), ("2", "2 yıl"), ("3", "3 yıl"), ("5", "5 yıl")]
PER = {"D": 250, "W": 52, "M": 12}
ADV = {"D": "günlük", "W": "haftalık", "M": "aylık"}
MONEY = [("", "Kendi"), ("TRY", "TL"), ("USD", "Dolar")]
F_TR = [("IDX:XU100", "BIST 100"), ("FX:USDTRY", "Dolar/TL"), ("CMD:XAUUSD", "Ons altın"), ("RT:TR2Y", "TR 2 yıl faizi"), ("CMD:BRENT", "Brent petrol"), ("W:SPX", "S&P 500")]
F_W = [("W:SPX", "S&P 500"), ("FX:DXY", "Dolar endeksi"), ("RT:US10Y", "ABD 10 yıl faizi"), ("CMD:XAUUSD", "Ons altın"), ("CMD:BRENT", "Brent petrol")]


def _closes(sym: str, start: int = 0, adj: str = "", ccy: str = "") -> Tuple[List[int], List[float]]:
    """adj boşsa getirinin ölçüldüğü seri: BIST'te temettü dahil, yabancı hissede fiyat. ORT:CL, Şili borsasının kendi ortalamasıdır."""
    k, _, code = sym.partition(":")
    if k == "ORT":
        b = borsa.need(code)
        d, c = bars.recast(*kiyas.average(b), b.ccy, ccy)
        i = bisect_right(d, start - 1)
        return d[i:], c[i:]
    h = bars.hist(sym, start, adj=adj or bars.basis(k), ccy=ccy)
    return fund.value_dates(h["d"]) if sym.startswith("FON:") else h["d"], h["c"]      # TEFAS'ın T günlü fiyatı bir önceki iş gününün kapanışını taşır


def _grid(syms: Sequence[str], start: int, adj: str = "", ccy: str = "") -> Tuple[List[int], List[List[float]], List[str]]:
    """Seriler ortak günlerinde: (günler, seriler, verisi olmayanlar). Verisi olmayanın serisi boştur."""
    got, miss = [], []
    for s in syms:
        try:
            d, c = _closes(s, start, adj, ccy)
        except (FetchError, UserError, NoData):
            d, c = [], []
        got.append({a: b for a, b in zip(d, c) if b})
        if not got[-1]:
            miss.append(s)
    live = [g for g in got if g]
    days = sorted(set.intersection(*(set(g) for g in live))) if live else []
    return days, [[g[d] for d in days] if g else [] for g in got], miss


def _ends(days: Sequence[int], freq: str) -> List[int]:
    """Her haftanın ya da ayın son gününün sırası."""
    if freq == "D":
        return list(range(len(days)))
    b = [bars.bucket(d, freq) for d in days]
    return [i for i in range(len(b)) if i == len(b) - 1 or b[i] != b[i + 1]]


def _pct(c: Sequence[float]) -> List[float]:
    return [(b / a - 1) * 100 for a, b in zip(c, c[1:])]


def _title(sym: str) -> str:
    return kiyas.average_name(borsa.need(sym[4:])) if sym.startswith("ORT:") else sym if expr.is_expr(sym) else (inst.get(sym) or {}).get("name") or sym


def _short(sym: str) -> str:
    return borsa.need(sym[4:]).country + " ort." if sym.startswith("ORT:") else sym if expr.is_expr(sym) else sym.split(":", 1)[-1]


def _src(syms: Sequence[str]) -> str:
    """Künyede yazılacak kaynaklar."""
    ks = {"EQ" if expr.is_expr(s) else s.split(":")[0] for s in syms}
    return ", ".join(n for n, g in (("Borsa İstanbul", LOCAL), ("CNBC", ("W", "FX", "CMD", "RT", "US", "INT", "ORT")), ("Yahoo", ("US", "INT", "ORT")), ("Binance", ("CRY",))) if ks & set(g)) or "Borsa İstanbul"


def _biggest(sn: Dict[str, dict], n: int) -> List[str]:
    """Borsanın en değerli n şirketi."""
    return sorted((k for k, v in sn.items() if v.get("mcap_s")), key=lambda k: -sn[k]["mcap_s"])[:n]


def _second(c, default: str, kinds: Sequence[str] = VOLS) -> str:
    """Komut satırında kalan ilk sembol; yoksa varsayılan."""
    for a in list(c.args):
        r = None if expr.is_expr(a) else inst.find(a)
        if r and r["sym"] != c.sym and r["kind"] in kinds:
            c.args.remove(a)
            return r["code"]
    return default


def _own_bench(r: dict) -> str:
    """Yabancı hissenin kendi borsasının kıyası: endeksin sembolü, endeksi yoksa ORT:<borsa>, o da yoksa boş."""
    k = kiyas.of(r, fresh=False) if r["kind"] in inst.FOREIGN else None
    return "" if k is None else k.sym or "ORT:" + borsa.of(r).id


def _bench_of(r: dict) -> str:
    k, code = r["kind"], r["code"]
    if k in inst.FOREIGN:
        s = _own_bench(r)
        return "ORT" if s.startswith("ORT:") else s.partition(":")[2] or "SPX"
    if k in ("EQ", "ETF", "FON", "FUT", "X") or k == "IDX" and code != "XU100":
        return "XU100"
    if k == "CRY" and code != "BTCUSD":
        return "BTCUSD"
    if k in ("FX", "CMD") and code != "DXY":
        return "DXY"
    return "SXXP" if code == "SPX" else "SPX"


def _facs_of(r: dict) -> List[Tuple[str, str]]:
    """Yabancı hissenin etkenleri: kendi borsası, S&P 500, parasının dolar kuru, ABD faizi, altın, petrol. ABD hissesinde kur yerine dolar endeksi."""
    if r["kind"] not in inst.FOREIGN or r["kind"] == "US":
        return F_W
    own = _own_bench(r)
    out = [(own, kiyas.name(r))] if own else []
    x = next((inst.get("FX:" + p) for p in (r["ccy"] + "USD", "USD" + r["ccy"]) if inst.get("FX:" + p)), None)
    return out + [F_W[0]] + ([(x["sym"], x["name"])] if x else []) + F_W[2:]


def factor_model(sym: str, facs: Sequence[Tuple[str, str]], years: int = 3, ccy: str = "") -> Optional[dict]:
    """Haftalık logaritmik getirinin etkenlere regresyonu. Faiz etkeni puan değişimiyle girer.
    Dönen: mols alanları + d, y, x (etken başına liste), names, last (son 13 haftanın etken toplamı)."""
    days, c = _closes(sym, ago(days=20, years=years), ccy=ccy)
    ix = _ends(days, "W")
    if len(ix) < 40:
        return None
    d = [days[i] for i in ix]
    y = [math.log(c[b] / c[a]) * 100 if c[a] and c[b] else None for a, b in zip(ix, ix[1:])]
    xs, use = [], []
    for s, n in facs:
        q = _closes(s, ago(days=60, years=years)) if s.startswith("ORT:") else [bars.maybe(s, ago(days=60, years=years))[z] for z in "dc"]
        if not q[0]:                    # etkenin geçmişi inmemişse model onsuz kurulur
            continue
        use.append((s, n))
        f = bars.asof(*q)
        v = [f(q) for q in d]
        rate = s.startswith("RT:")
        xs.append([None if None in (a, b) or not rate and (a <= 0 or b <= 0) else b - a if rate else math.log(b / a) * 100 for a, b in zip(v, v[1:])])
    facs = use
    if not facs:
        return None
    ok = [i for i in range(len(y)) if y[i] is not None and all(x[i] is not None for x in xs)]
    if len(ok) < max(40, 8 * len(facs)):
        return None
    y, xs = [y[i] for i in ok], [[x[i] for i in ok] for x in xs]
    m = reg.mols(y, xs)
    if m is None:
        return None
    n = 13
    return dict(m, d=[d[i + 1] for i in ok], y=y, x=xs, names=[b for _, b in facs], syms=[a for a, _ in facs],
                part=[b * math.fsum(x[-n:]) for b, x in zip(m["b"], xs)], const=m["a"] * n, rest=math.fsum(m["res"][-n:]), tot=math.fsum(y[-n:]), move=[math.fsum(x[-n:]) for x in xs])


def _olculen(c, drop: str, ccy: str) -> Optional[List[dict]]:
    """Katsayılar etken.py'den: NEOLUR, STRS ve SEKT'te de aynı sayılar. Orada ölçülmeyen varlıkta ve başka paraya çevrilmişken None."""
    k = c.r["kind"]
    if k not in ("EQ", "US", "INT", "IDX", "W") or ccy not in ("", c.r["ccy"] or "TRY"):
        return None
    b = borsa.get("TR") if k in ("EQ", "IDX") else borsa.of(c.r) if k != "W" else borsa.of_index(c.r)
    try:
        T = etken.taban(b.id if b and b.id in etken.ulkeler() else "US")
        A = etken.varlik(T, c.sym)
    except NoData:
        return None
    if not A:
        return None
    n, cik = 13, [e.k for e in T.es if e.sym in (c.sym, drop) or e.k == "vix"]
    ws, y = sorted(T.x)[-n:], etken.adim(etken.hafta(c.sym))
    xs = etken.duyarlik(T, A, cik)
    mv = {e.k: math.fsum(T.x[w][T.no[e.k]] for w in ws) for e, _, _ in xs}
    ps = sorted(((e.ad, b.v * mv[e.k]) for e, _, b in xs), key=lambda q: -abs(q[1]))
    tot = math.fsum(y.get(w, 0.0) for w in ws)
    ps += [("Açıklanamayan", tot - math.fsum(v for _, v in ps)), ("Toplam", tot)]
    if isinstance(A, etken.Olcu):
        q, bx = etken.aciklanan(T, A, [e.k for e, _, _ in xs]), next((e for e, _, _ in xs if e.k == "borsa"), None)
        one = etken.aciklanan(T, A, ["borsa"]) if bx else None
        txt = f"{min(A.y)} yılından beri haftalık değişimler. Etkenler birlikte hareketin %{tr.fmt(q or 0, 0)} kadarını açıklıyor" + (f"; yalnız {bx.ad} ile %{tr.fmt(one, 0)}." if bx and one is not None else ".")
    else:
        txt = f"Uzun geçmişi yok: {(inst.get(A.ana) or {}).get('code')} duyarlığının {tr.fmt(A.b)} katı ve kendi son bir yılı."
    return [U.row(duyarlik(T, A, "Çok etkenli model, haftalık", cik, {e.k: {"mv": U.cell(mv[e.k], "puan" if e.puan else "%"), "p": b.v * mv[e.k]} for e, _, b in xs},
                           [U.col("mv", "Son 13 hafta", "chg", heat=False, nm=True, tip="Etkenin son 13 haftadaki toplam değişimi: % ya da faizde puan"), U.col("p", "Katkı", "pct", tip="“Yalnız bu” katsayısı × etkenin son 13 haftadaki değişimi")], txt),
                  U.bars("Son 13 haftanın hareketi nereden geldi?", [a for a, _ in ps], [{"name": "Katkı", "v": [round(b, 2) for _, b in ps]}], f="pct", horiz=True, sign=True, note="Logaritmik getiri; toplanabilir olsun diye. Katkı = katsayı × etkenin toplam değişimi."), w=(3, 2))]


def _factors(c, facs: Sequence[Tuple[str, str]], drop: str, ccy: str) -> List[dict]:
    """Çok etkenli model blokları. drop: modele girmeyecek endeks."""
    q = _olculen(c, drop, ccy)
    if q:
        return q
    facs = [f for f in facs if f[0] != c.sym and f[0] != drop]
    m = factor_model(c.sym, facs, ccy=ccy)
    if not m:
        return [U.note("Çok etkenli model için etkenlerle örtüşen en az 48 haftalık geçmiş gerekir.")]
    facs = list(zip(m["syms"], m["names"]))          # geçmişi okunamayan etken modele girmez
    rows = []
    for i, (s, n) in enumerate(facs):
        rate, t = s.startswith("RT:"), m["t"][i]
        weak = t is None or abs(t) < 2
        sd = st.std(m["x"][i]) or 0
        rows.append({"n": U.cell(n + (", puan" if rate else ""), sym=_short(s)), "b": U.cell(m["b"][i], "Faiz 1 puan artınca hissede beklenen % değişim" if rate else "Etken %1 artınca beklenen % değişim, ötekiler sabitken", "mute" if weak else ""), "se": m["sb"][i], "t": U.cell(t, "Rastlantıdan ayrışmıyor" if weak else "Belirgin", "mute" if weak else ""),
                     "s": m["b"][i] * sd, "sd": U.cell(sd, "puan" if rate else "%"), "vif": U.cell(m["vif"][i], c="warn" if m["vif"][i] > 5 else ""), "mv": U.cell(m["move"][i], "puan" if rate else "%"), "p": m["part"][i]})
    hi = []
    for i in range(len(facs)):
        for j in range(i):
            q = st.corr(m["x"][i], m["x"][j]) or 0
            if abs(q) > 0.6:
                hi.append(f"{facs[j][1]} ile {facs[i][1]} ({tr.fmt(q, 2)})")
    one = st.ols(m["y"], m["x"][0]) if facs[0][0].split(":")[0] in ("IDX", "W", "ORT") else None
    txt = f"{tr.day(m['d'][0])} – {tr.day(m['d'][-1])}, {m['n']} hafta. Etkenler birlikte hareketin %{tr.fmt(m['r2'] * 100, 0)} kadarını açıklıyor" + (f"; yalnız {facs[0][1]} ile %{tr.fmt(one['r2'] * 100, 0)}." if one else ".")
    if hi:
        txt += " Birbirine bağlı etkenler: " + ", ".join(hi) + ". Bu etkenlerin katsayıları tek tek değil birlikte okunmalı."
    txt += " Soluk katsayı rastlantıdan ayrışmıyor." + (" Gram altın ayrıca konmadı: ons ve dolar onun iki bileşeni." if {"FX:USDTRY", "CMD:XAUUSD"} <= {s for s, _ in facs} else "")
    ps = [(n, v) for n, v in zip(m["names"], m["part"])] + [("Sabit terim", m["const"]), ("Açıklanamayan", m["rest"])]
    ps.sort(key=lambda q: -abs(q[1]))
    ps.append(("Toplam", m["tot"]))
    return [U.row(U.table("Çok etkenli model, haftalık", [U.col("n", "Etken"), U.col("b", "Katsayı", "n2", tip="Etken %1 (faizde 1 puan) artınca beklenen % değişim, öteki etkenler sabitken"), U.col("se", "±", "n2", tip="Standart hata"), U.col("t", "t", "n1", tip="Katsayı ÷ standart hata. Mutlak değeri 2'nin altındaysa etki rastlantıdan ayrışmıyor"), U.col("s", "Olağan etki", "pct", tip="Etkenin bir standart sapmalık haftalık hareketi hisseyi ne kadar oynatır"), U.col("vif", "VIF", "n1", tip="Etkenin ötekilerle örtüşmesi; 5'in üstünde katsayı güvenilmez"), U.col("mv", "Son 13 hafta", "chg", heat=False, tip="Etkenin son 13 haftadaki toplam değişimi: % ya da faizde puan"), U.col("p", "Katkı", "pct", tip="Katsayı × etkenin son 13 haftadaki değişimi")],
                          rows, nosort=True, search=False, note=txt),
                  U.bars("Son 13 haftanın hareketi nereden geldi?", [a for a, _ in ps], [{"name": "Katkı", "v": [round(b, 2) for _, b in ps]}], f="pct", horiz=True, sign=True, note="Logaritmik getiri; toplanabilir olsun diye. Katkı = katsayı × etkenin toplam değişimi."), w=(3, 2))]


@fn("BETA", "Beta ve etkenler", "Analiz", kinds=VOLS, alias=("REGRESYON", "HRA"), expr_ok=True, topics=("eod", "snap"), refresh=1800, ex="THYAO BETA",
    desc="Seçilen ölçüte karşı regresyon: ham ve düzeltilmiş beta, alfa, R², yuvarlanan beta, yükseliş ve düşüş betası, çok etkenli model")
def beta(c):
    """BIST'te getiriler temettü dahildir, yabancı hissede yalnız fiyat. Hissenin kendi borsasının endeksine karşı günlük 1 yıllık betası tarayıcıdaki
    Beta alanıyla aynıdır. Kendi endeksi olmayan borsada ölçüt kutusundaki ORT, borsanın büyük şirketlerinin ortalamasıdır."""
    far = c.r["kind"] in inst.FOREIGN
    b0 = c.text("b", "Ölçüt", _second(c, _bench_of(c.r)), "sym", w=90)
    b = "ORT:" + borsa.of(c.r).id if far and b0.upper() == "ORT" else b0 if expr.is_expr(b0) and not inst.find(b0) else inst.resolve(b0, TREND)["sym"]
    if b == c.sym:
        raise UserError("Ölçüt sembolün kendisi olamaz", hint="Ölçüt kutusuna başka bir sembol yaz.")
    incoming(c)
    late = kiyas.late(c.sym, b)
    f = c.opt("f", "Sıklık", FREQ, "W" if late else "D")
    w = float(c.opt("w", "Pencere", WIN, {"D": "1", "W": "2", "M": "5"}[f]))
    ccy = c.opt("ccy", "Para birimi", MONEY, "")
    home = c.r["kind"] in LOCAL or c.r["kind"] == "X" or c.r["ccy"] == "TRY"
    own_ = kiyas.XU if home and c.code != "XU100" else _own_bench(c.r) if far else ""
    drop = own_ if own_ and not c.flag("mk", "Modelde " + ("BIST 100" if home else kiyas.name(c.r)), True) else ""
    days, (ya, xa), miss = _grid([c.sym, b], ago(years=11), ccy=ccy)
    if miss or len(days) < 30:
        raise NoData(f"{_short(miss[0]) if miss else c.code} için yeterli fiyat geçmişi yok", "Regresyon için iki serinin en az 30 ortak günü gerekir.")
    if c.r["kind"] != "X":
        c.quote()
    c.src(", ".join(x for x in _src((c.sym, b)).split(", ") if not any(y["src"].startswith(x) for y in c.sources)), days[-1])          # fiyatın yazdığı kaynak yinelenmesin
    bn, me = kiyas.short(b) if far and b.startswith("W:") else _title(b), c.code
    fr = {}
    for q, _ in FREQ:
        ix = _ends(days, q)
        fr[q] = ([days[i] for i in ix][1:], _pct([ya[i] for i in ix]), _pct([xa[i] for i in ix]))
    allday = c.sym.startswith("CRY:") and b.startswith("CRY:")          # hafta sonu da işlem gören çiftin yılı 365 gündür
    pn = dict(PER, D=365) if allday else PER
    n = round(pn[f] * w)
    dd, y, x = fr[f]
    if len(y) < 20:
        raise NoData(f"Regresyon için en az 20 getiri gerekir; {len(y)} {ADV[f]} getiri var", "Daha sık veri seç.")
    if len(y) < n:
        c.warn(f"Ortak geçmiş {tr.day(dd[0])} gününden başlıyor: {len(y)} {ADV[f]} getiri var. Sayı azaldıkça belirsizlik büyür; güven aralığına bak.")
    _ended(c, days[-1])
    D, Y, X = dd[-n:], y[-n:], x[-n:]
    n = len(Y)
    o, m = st.ols(Y, X), reg.mols(Y, [X])
    if not o or not m:
        raise NoData("Regresyon hesaplanamadı: serilerden biri hiç değişmemiş")
    bt, se, per = o["b"], m["sb"][0], 365 if allday and f == "D" else STEP[f]
    lo, hi = bt - 1.96 * se, bt + 1.96 * se
    alf, ta_ = o["a"] * per, m["ta"]
    half = {}
    for g, s in (("up", 1), ("dn", -1)):
        ix = [i for i in range(n) if X[i] * s > 0]
        q = reg.mols([Y[i] for i in ix], [[X[i] for i in ix]]) if len(ix) >= 20 else None
        half[g] = (q["b"][0], q["sb"][0], len(ix), st.mean([Y[i] for i in ix]) / st.mean([X[i] for i in ix]) * 100) if q else None
    dm = reg.dimson(Y, X)
    vr = o["se"] * math.sqrt(per)
    jen = None
    if ccy in ("", "TRY") and (inst.get(b) or {}).get("ccy") in ("TRY", None) and (c.r["ccy"] or "TRY") == "TRY":
        q = [v for d_, v in zip(*series.maybe("TLREF")) if D[0] <= d_ <= D[-1]]
        if q:
            jen = (alf - st.mean(q) * (1 - bt), st.mean(q))
    sgn = "%1 oynadığında"
    say = f"{bn} {sgn} {me} ortalama {tr.pct(bt, 2)} oynadı (%95 güven aralığı {tr.fmt(lo, 2)} – {tr.fmt(hi, 2)}). " + ("Beta 1'den istatistik olarak ayrışmıyor. " if lo <= 1 <= hi else f"Beta 1'den belirgin biçimde {'yüksek' if bt > 1 else 'düşük'}. ")
    say += f"Hareketin %{tr.fmt(o['r2'] * 100, 0)} kadarı ölçütten, kalanı {me} serisinin kendisinden geliyor. "
    if half["up"] and half["dn"]:
        d_ = half["dn"][0] - half["up"][0]
        s_ = math.sqrt(half["dn"][1] ** 2 + half["up"][1] ** 2)
        say += f"Beta ölçüt yükselirken {tr.fmt(half['up'][0], 2)}, düşerken {tr.fmt(half['dn'][0], 2)}" + ("; fark belirgin: düşüşler büyüyerek yansıyor. " if d_ > 2 * s_ else "; fark belirgin: yükselişler büyüyerek yansıyor. " if d_ < -2 * s_ else "; fark rastlantıdan ayrışmıyor. ")
    if late:
        say += kiyas.late_text(c.sym, b)
    if b.startswith("ORT:"):
        say += (" " if late else "") + kiyas.average_note(borsa.of(c.r))
    out = [U.tiles([("Beta", bt, "n2", f"± {tr.fmt(se, 2)} standart hata", "str", f"{bn} %1 oynadığında {me} ortalama yüzde kaç oynadı. 1'in üstü ölçütten sert, altı yumuşak"), ("Düzeltilmiş beta", 0.67 * bt + 0.33, "n2", "0,67 × beta + 0,33", "str", "Betaların zamanla 1'e yaklaşma eğilimini hesaba katar (Blume)"),
                    ("Açıklama gücü (R²)", o["r2"] * 100, "pc", f"korelasyon {tr.fmt(st.corr(Y, X), 2)}", "str", "Hareketin ölçütle açıklanan payı"), ("Alfa, yıllık", alf, "pct", f"t = {tr.fmt(ta_, 1)}: " + ("belirgin" if abs(ta_ or 0) >= 2 else "belirsiz"), "str", "Ölçütün hareketi çıkınca kalan getiri: regresyonun sabit terimi, yıllığa çevrilmiş. t'nin mutlak değeri 2'nin altındaysa sıfırdan ayırt edilemiyor"),
                    ("Yükselişte beta", half["up"][0], "n2", f"{half['up'][2]} dönem", "str") if half["up"] else None, ("Düşüşte beta", half["dn"][0], "n2", f"{half['dn'][2]} dönem", "str") if half["dn"] else None]), U.note(say)]
    rc = max(1, n - 20)
    pts = [{"x": round(a, 3), "y": round(q, 3), "n": tr.day(d_), "g": 1 if i >= rc else 0} for i, (a, q, d_) in enumerate(zip(X, Y, D))]
    ks = [("Beta", bt, "n2", "Eğim: ölçüt 1 birim değişince beklenen değişim"), ("Standart hata", se, "n2", "Değişen oynaklığa dayanıklı (HC1)"), ("t (beta = 0)", bt / se if se else None, "n1", "Mutlak değeri 2'yi geçerse ilişki rastlantıdan ayrışır"),
          ("t (beta = 1)", (bt - 1) / se if se else None, "n1", "Mutlak değeri 2'yi geçerse beta 1'den farklıdır"), ("Düzeltilmiş beta", 0.67 * bt + 0.33, "n2"), ("Gecikmeli beta (Dimson)", dm[0] if dm else None, "n2", "Ölçütün bir önceki, aynı ve bir sonraki dönemine göre katsayıların toplamı; az işlem gören ve farklı saatte kapanan serilerde daha doğru" + (f". Standart hata {tr.fmt(dm[1], 2)}" if dm else "")),
          ("Alfa, yıllık", alf, "pct", f"Dönem başına {tr.fmt(o['a'], 3)} × {per}"), ("Faize göre alfa (Jensen)", jen[0] if jen else None, "pct", f"Sabit terim − ortalama TLREF (%{tr.fmt(jen[1], 1)}) × (1 − beta)" if jen else "Yalnız TL seriler için hesaplanır"),
          ("Korelasyon", st.corr(Y, X), "n2", "Yuvarlanan korelasyon için tıkla", "", "" if "X" in (c.r["kind"], "X" if expr.is_expr(b) else "") else f"{c.sym} {b} CORR"), ("R²", o["r2"], "n2"), ("Oynaklık, yıllık", st.std([math.log1p(v / 100) for v in Y]) * math.sqrt(per) * 100, "pc", "Logaritmik getirilerden, öteki ekranlardaki gibi"), ("Ölçütten bağımsız oynaklık", vr, "pc", "Regresyon artığının standart sapması, yıllık"),
          ("Yükselişi yakalama", half["up"][3] if half["up"] else None, "pc", f"Ölçütün arttığı dönemlerde ortalama getiri ÷ ölçütünki. 100'ün üstü: ölçütten fazla kazandı"), ("Düşüşü yakalama", half["dn"][3] if half["dn"] else None, "pc", "Ölçütün düştüğü dönemlerde ortalama getiri ÷ ölçütünki. 100'ün altı: ölçütten az kaybetti"),
          ("Gözlem", n, "int")]
    out.append(U.row(U.scatter(f"{me} ve {bn}, {ADV[f]} getiri", pts, (f"{bn}, %", "n1", 0), (f"{me}, %", "n1", 0), line=(o["a"], bt), groups=["Daha önce", f"Son {min(20, n)} {UNIT[f]}"], h=400, note="Çizgi regresyon doğrusudur. Doğrudan uzak noktalar ölçütün açıklamadığı hareketlerdir."), {"t": "stack", "blocks": [U.kv("Regresyon", ks, cols=2, note=f"{tr.day(D[0])} – {tr.day(D[-1])}, {n} {ADV[f]} getiri.")]}, w=(3, 2)))
    # yuvarlanan beta
    ws = {"D": (60, 250), "W": (26, 104), "M": (12, 36)}[f]
    ss = []
    for k_, col in zip(ws, (2, 1)):
        r = reg.rolling_beta(y, x, k_)
        q = [(a, round(v, 3)) for a, v in zip(dd, r) if v is not None]
        if len(q) > 5:
            ss.append(U.series(f"{k_} {UNIT[f]}", *U.thin([a for a, _ in q], [v for _, v in q], 900), color=col, w=2 if k_ == ws[1] else 1.2))
    tb = []
    for v, l in WIN:
        r = {"w": l}
        for q, _ in FREQ:
            k_ = round(pn[q] * float(v))
            yy, xx = fr[q][1][-k_:], fr[q][2][-k_:]
            z = reg.mols(yy, [xx]) if len(yy) >= max(20, 0.95 * k_) else None
            r[q] = U.cell(z["b"][0], f"± {tr.fmt(z['sb'][0], 2)} · R² {tr.fmt(z['r2'], 2)} · {len(yy)} gözlem") if z else U.cell(None, "Gözlem 20'nin altında ya da geçmiş yetmiyor")
            r[q + "s"] = z["sb"][0] if z else None
        if float(v) == w:
            r["_s"] = "hl"
        if any(r[q + "s"] is not None for q, _ in FREQ):
            tb.append(r)
    if tb:
        out[-1]["blocks"][1]["blocks"].append(U.table("Sıklık ve pencereye göre", [U.col("w", "Pencere")] + [z for q, l in FREQ for z in (U.col(q, l, "n2"), U.col(q + "s", "±", "n2", tip="Standart hata"))], tb, nosort=True, search=False, note="Aralarındaki fark, tek bir beta değerine ne kadar güvenilebileceğini gösterir."))
    roll = U.line("Yuvarlanan beta" + (f", {ws[0]} {UNIT[f]}" if len(ss) == 1 else ""), ss, f="n2", h=260, refs=[(1, "ölçütle aynı")], note="Beta sabit değildir: geçmişteki aralığı, bugünkü değerin ne kadar kalıcı olabileceğini gösterir.") if ss else None
    at = len(out)
    out += _factors(c, F_TR if home else _facs_of(c.r), drop, ccy)
    if c.r["kind"] == "EQ" or far:
        sn = market.snap(True)[1] if not far else yurtdisi.snap(borsa.of(c.r).id)[1]
        sec = (sn.get(c.code) or {}).get("sector")
        ps = [(k_, v) for k_, v in sn.items() if v.get("sector") == sec and v.get("beta") is not None and (not far or v.get("corr") is not None and (v.get("mcap_s") and (v.get("sz") or 0) >= 3 or k_ == c.code))] if sec else []          # korelasyonu boş olanın betası bizim hesabımız değil, kaynağınkidir
        big = members("XU100") or () if not far else _biggest(sn, 100)
        xu = [v["beta"] for k_, v in sn.items() if v.get("beta") is not None and v.get("corr") is not None and k_ in big]
        if len(ps) > 2 and any(k_ == c.code for k_, _ in ps):
            ps.sort(key=lambda q: -(q[1].get("mcap") or q[1].get("mcap_s") or 0))
            top = ps[:12] + [q for q in ps[12:] if q[0] == c.code]
            top.sort(key=lambda q: -q[1]["beta"])
            own = next(v for k_, v in ps if k_ == c.code)["beta"]
            roll = U.row(roll, U.table(f"Aynı sektörde beta: {sec}", [U.col("code", "Kod", "sym"), U.col("beta", "Beta", "n2"), U.col("corr", "Korelasyon", "n2"), U.col("vol", "Oynaklık", "pc", tip="Günlük getirinin standart sapması, yıllığa çevrilmiş; son 250 gün"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri" + (", " + _pazar.SIM.get(borsa.of(c.r).ccy, borsa.of(c.r).ccy) if far else ""), "big")],
                               [{"code": U.cell(k_, v["name"] if far else name(k_)), "beta": v["beta"], "corr": v.get("corr"), "vol": v.get("vol250"), "y1": v.get("y1"), "mcap": v.get("mcap"), "_cmd": f"{c.r['kind']}:{k_} BETA", "_s": "hl" if k_ == c.code else ""} for k_, v in top], search=False,
                               note=f"{kiyas.name(c.r) if far else 'BIST 100'} ölçütüne karşı, günlük, son 250 gün. Sektörün medyanı {tr.fmt(st.median([v['beta'] for _, v in ps]), 2)}" + (f"; {'borsanın en büyük 100 şirketinin' if far else 'BIST 100 üyelerinin'} %{tr.fmt(100 * sum(1 for v in xu if v < own) / len(xu), 0)} kadarından yüksek." if xu else ".")), w=(3, 2))
    out.insert(at, roll)
    return out


# --- HVT ------------------------------------------------------------------------------------------------------------
HW = (10, 20, 60, 120, 250)
CONE = (10, 15, 20, 30, 45, 60, 90, 120, 180, 250)


def _iv_history(und: str, fut: str, mul: float) -> dict:
    """Dayanak varlığın 30 günlük başa baş örtük oynaklık geçmişi ve son günün vade yapısı."""
    ft = {(d, e): s * mul for d, e, s in mdb.tuples("SELECT d,expiry,settle FROM viop WHERE typ='F' AND und=? AND settle>0", fut)}
    days: Dict[int, Dict[int, Dict[float, Dict[str, float]]]] = {}
    oi: Dict[int, List[float]] = {}
    last = mdb.val("SELECT MAX(d) FROM viop WHERE typ='O' AND und=?", und, default=0)
    for d, e, k, cp, s, o, v in mdb.tuples("SELECT d,expiry,strike,cp,settle,oi,vol FROM viop WHERE typ='O' AND und=? AND settle>0", und):
        if cp in ("C", "P") and k and e > d:
            days.setdefault(d, {}).setdefault(e, {}).setdefault(k, {})[cp] = s
        if d == last and e > d:
            x = oi.setdefault(e, [0.0, 0.0])
            x[0] += o or 0
            x[1] += v or 0
    td, tv = series.maybe("TLREF")
    rate = bars.asof(td, tv) if td else bars.asof(*series.maybe("POLITIKA"), 100)
    out: dict = {"d": [], "v": [], "term": [], "last": last}
    for d in sorted(days):
        r = math.log(1 + (rate(d) or 0) / 100)
        ps = []
        for e, ch in days[d].items():
            n = (tr.to_date(e) - tr.to_date(d)).days
            if n < 5 or len(ch) < 2:
                continue
            x = reg.atm_iv(ch, ft.get((d, e)), n / 365, r)
            if x:
                ps.append((n / 365, x[0]))
                if d == last:
                    out["term"].append([e, n, x[1], x[0], *oi.get(e, (None, None))])
        v = reg.iv_at(ps, 30 / 365)
        if v:
            out["d"].append(d)
            out["v"].append(round(v, 2))
    out["term"].sort()
    v = out["v"]          # tek günlük sıçrama uzlaşma fiyatındaki tutarsızlıktır; komşularının ikisinden de bir buçuk kat uzaktaki gün atılır
    ok = [i for i in range(len(v)) if i in (0, len(v) - 1) or not (v[i] > 1.5 * max(v[i - 1], v[i + 1]) or v[i] * 1.5 < min(v[i - 1], v[i + 1]))]
    out["d"], out["v"] = [out["d"][i] for i in ok], [v[i] for i in ok]
    return out


def implied30(sym: str) -> Optional[dict]:
    """Örtük oynaklık: hisse, BIST 30 (BIST 100 için de o) ve dolar/TL. Opsiyonu olmayan için None. note: hangi opsiyondan geldiği."""
    k, _, code = sym.partition(":")
    x = {"IDX:XU030": ("D_XU030D", "D_XU030D", 1, ""), "IDX:XU100": ("D_XU030D", "D_XU030D", 1, "BIST 30 opsiyonundan"), "FX:USDTRY": ("D_USDTRYK", "D_USDTRY", 1000, "")}.get(sym) or ((code, code, 1, "") if k == "EQ" else None)
    if not x:
        return None
    last = mdb.val("SELECT MAX(d) FROM viop", default=0)
    if not last or not mdb.val("SELECT 1 FROM viop WHERE d=? AND und=? AND typ='O' LIMIT 1", last, x[0]):
        return None
    v = _kept(f"iv30:{x[0]}", last, lambda: _iv_history(*x[:3]))
    return dict(v, note=x[3], src_d=last) if v["d"] else None


def _forecast(sym: str, d: int, r: List[float], per: int) -> dict:
    """GARCH kestirimi ve öngörü sınavı; günde bir kez hesaplanır."""
    def run():
        g = reg.garch(r[-2500:])
        return {"g": {k: v for k, v in g.items() if k != "v"} if g else None, "race": reg.vol_race(r, 20, 250, per)}
    return _kept(f"garch:{sym}", f"{d}:{len(r)}", run)


@fn("HVT", "Oynaklık", "Analiz", kinds=VOLS, alias=("OYNAKLIK", "HVG"), expr_ok=True, topics=("eod", "snap"), refresh=1800, ex="THYAO HVT",
    desc="Gerçekleşen oynaklık ve konisi, aralığa dayalı tahminler, EWMA ve GARCH öngörüsü, opsiyonun fiyatladığı oynaklık, getiri dağılımı, VaR, en kötü ve en iyi günler")
def oynaklik(c):
    """Oynaklık, günlük logaritmik getirinin standart sapmasının yıllığa çevrilmişidir (252 işlem günü, kriptoda 365). Temettü ve bedelsiz düşüşleri sayılmaz."""
    n = int(c.opt("n", "Pencere", [(str(k), f"{k} gün") for k in HW], "20"))
    yr = int(c.opt("y", "Geçmiş", [("1", "1 yıl"), ("3", "3 yıl"), ("5", "5 yıl"), ("0", "Tümü")], "5"))
    h = bars.hist(c.sym, adj=bars.basis(c.r["kind"]))
    ix = [i for i, x in enumerate(h["c"]) if x is not None and x > 0]
    h = {k: [v[i] for i in ix] for k, v in h.items()}
    d, cl = h["d"], h["c"]
    incoming(c)
    if len(d) < 60:
        raise NoData("Oynaklık için en az 60 işlem günü gerekir", f"Bulunan: {len(d)} gün.")
    k, x_ = c.r["kind"], c.r["kind"] == "X"
    q = None if x_ else c.quote()
    if x_:
        c.src("Hesaplandı", d[-1])
    px, dec = (q or {}).get("px") or cl[-1], 4 if x_ else inst.decimals(c.r)
    per = 365 if k == "CRY" else st.DAYS
    end = tr.to_date(d[-1]) if _ended(c, d[-1]) else cal.date()
    back = tr.ymd(st.add_months(end, -12 * yr))
    a0 = bisect_right(d, back) if yr else 0
    if len(d) - a0 < 60:
        a0 = max(0, len(d) - 60)
    y1 = 365 if k == "CRY" else 250                         # bir yıl
    V = {w: reg.vol_close(cl, w, per) for w in sorted({*HW, *CONE, y1})}
    span = f"son {yr} yıl" if yr and d[0] <= back else f"{tr.month(d[0] // 100)} sonrası"
    cur = lambda w: V[w][-1]
    pool = lambda w: [v for v in V[w][a0:] if v is not None]
    pl = {w: st.rank_pct(cur(w), pool(w)) if cur(w) is not None and len(pool(w)) >= 60 else None for w in V}
    lr = [math.log(b / a) for a, b in zip(cl, cl[1:])]
    fc = _forecast(c.sym, d[-1], lr, per)
    g, race = fc["g"], fc["race"]
    ew = math.sqrt(reg.ewma(lr)[-1] * per) * 100
    # Öngörü GARCH ile EWMA'nın ortalaması. 17 sembolde dört yıllık ileri sınavda tek tek yöntemlerden ve "önceki yılın kazananını seç"
    # kuralından biraz az yanıldı; sembolden sembole ve günden güne sıçramıyor.
    ga = {w: reg.garch_vol(g, w, per) if g else None for w in (1, 5, 20, 60, 250)}
    fo = {w: (v + ew) / 2 if g else ew for w, v in ga.items()}
    lng = math.sqrt(g["lr"] * per) * 100 if g else None
    iv = None if x_ else implied30(c.sym)
    ivn = iv["v"][-1] if iv else None
    rf_ = bars.asof(d, V[20])
    gap = [a - b for a, b in ((v, rf_(x)) for x, v in zip(iv["d"], iv["v"])) if b is not None] if iv else []
    avg = st.mean(gap) if len(gap) > 60 else None          # örtük ile gerçekleşen arasındaki olağan fark
    R = [(math.exp(x) - 1) * 100 for x in lr][max(0, a0 - 1):]
    RD = d[1:][max(0, a0 - 1):]
    v95, e95 = reg.tail(R, 0.95)
    sd = (cur(20) or cur(10) or st.std(R) * math.sqrt(per)) / math.sqrt(per)
    kb = kiyas.of(c.r, fresh=False) if k in ("EQ", "ETF", "FON", "FUT") + inst.FOREIGN else None
    bh, bn = ({"d": kb.d, "c": kb.c}, "BIST 100" if kb.sym == kiyas.XU else kb.name) if kb else (None, "")
    if bh:          # işlem görmeyen hissede karşılaştırma da aynı günde biter
        bh = {z: v[:bisect_right(bh["d"], d[-1])] for z, v in bh.items() if isinstance(v, list)}
    bv = reg.vol_close(bh["c"], n, per) if bh and bh["d"] else None
    by = reg.vol_close(bh["c"], 250)[-1] if bv else None
    if len(d) < 250:
        c.warn(f"{c.code} için {len(d)} işlem günü var; yüzdelik, koni ve GARCH için yetmediği yerler boş.")
    dp = 2 if (cur(250) or cur(20) or cur(10) or 9) < 2 else 1          # dolar/TL gibi neredeyse kıpırdamayan seride bir ondalık yetmez
    pc = lambda x: None if x is None else tr.pct(x, dp)
    wide_ = lambda a, b_: f"{tr.fmt(abs(a - b_), dp)} puan {'yüksek' if a >= b_ else 'düşük'}"
    para = "" if x_ or k in ("IDX", "W", "RT") else " " + _pazar.SIM.get(c.r["ccy"] or "TRY", c.r["ccy"] or "TL")
    tl = [(f"Oynaklık, {n} gün", pc(cur(n)), "str", f"yüzdelik {tr.fmt(pl[n], 0)}" if pl[n] is not None else None, "str", f"Günlük getirinin standart sapması, yıllığa çevrilmiş. Yüzdelik, {span} içindeki yeridir: 0 en sakin, 100 en oynak"),
          ("Oynaklık, 1 yıl", pc(cur(y1)), "str", f"{bn}: {pc(by)}" if by else None, "str", "Son bir yılın günlük getirilerinin standart sapması, yıllığa çevrilmiş") if n != y1 and cur(y1) is not None else None,
          ("Öngörü, 20 gün", pc(fo[20]), "str", f"GARCH {pc(ga[20])}, EWMA {pc(ew)}" if g else "EWMA", "str", "Önümüzdeki 20 işlem gününün ortalama oynaklığı için kestirim" + (": iki yöntemin ortalaması" if g else "") + (f". Son bir yılda ortalama hatası {tr.fmt(race['both'], dp)} puan" if race else "")),
          ("Örtük, 30 gün", pc(ivn), "str", f"gerçekleşenden {wide_(ivn, cur(20))}" + (f"; {iv['note']}" if iv["note"] else ""), "str", "Örtük oynaklık: opsiyon fiyatlarının önümüzdeki 30 gün için içerdiği oynaklık (VİOP uzlaşma fiyatlarından). Gerçekleşen, son 20 gündür") if ivn and cur(20) else None,
          ("Olağan günlük hareket", pc(sd), "str", f"± {tr.fmt(px * sd / 100, dec)}{para}", "str", "Bir standart sapma, son 20 günün oynaklığıyla. Günlerin kabaca üçte ikisi bu aralıkta kalır"),
          ("VaR %95, 1 gün", pc(v95), "str", f"aşılırsa ortalama {pc(e95)}", "str", f"Riske maruz değer: {span} içinde 100 günün 95'inde kayıp bundan küçük kaldı. İkinci sayı kalan 5 günün ortalama kaybı (ES)")]
    say = f"{c.code} için son {n} günün oynaklığı {pc(cur(n))}" if cur(n) is not None else ""
    if pl[n] is not None:
        say += f"; {span} içinde günlerin %{tr.fmt(pl[n], 0)} kadarından yüksek" if pl[n] >= 50 else f"; {span} içinde günlerin %{tr.fmt(100 - pl[n], 0)} kadarından düşük"
    say += ". "
    if g:
        say += f"Önümüzdeki 20 gün için öngörü {pc(fo[20])}; uzun dönem ortalaması {pc(lng)}. "
    if ivn and cur(20):
        e, w = ivn - cur(20), max(2.0, 0.12 * ivn)
        say += f"Opsiyonlar önümüzdeki 30 gün için {pc(ivn)} fiyatlıyor, gerçekleşenden {wide_(ivn, cur(20))}"
        say += f"; {tr.month(iv['d'][0] // 100)} sonrası ortalama fark {tr.fmt(avg, dp, True)} puan, yani opsiyon oynaklığı " + ("olağandan yüksek. " if e - avg > w else "olağandan düşük. " if e - avg < -w else "olağan düzeyinde. ") if avg is not None else ". "
    out = [x for x in (U.tiles(tl), U.yorum(say.strip())) if x]
    # geçmiş
    a1 = max(0, len(d) - 2600)
    ss = [U.series(f"{n} gün", *U.thin(d[a1:], [v and round(v, 2) for v in V[n][a1:]], 1200), color=1), U.series("250 gün", *U.thin(d[a1:], [v and round(v, 2) for v in V[250][a1:]], 500), color=3) if n != 250 and cur(250) else None,
          U.series(f"{bn}, {n} gün", *U.thin([x for x in bh["d"] if x >= d[a1]], [v and round(v, 2) for x, v in zip(bh["d"], bv) if x >= d[a1]], 700), color="mute", w=1.2) if bv else None,
          U.series("Örtük, 30 gün" + (f" ({iv['note']})" if iv["note"] else ""), iv["d"], iv["v"], color=4) if iv else None]
    hist_ = U.line("Oynaklık geçmişi", [z for z in ss if z], f="pc", h=300, range=1096, zero=False, note="Yıllığa çevrilmiş oynaklık.", **({"dec": 2} if dp == 2 else {}))
    cw = [w for w in CONE if cur(w) is not None and len(pool(w)) >= max(60, w)]
    cone = None
    if len(cw) > 3:
        qs = {p: [(w, round(st.quantile(pool(w), p), 2)) for w in cw] for p in (0, .1, .25, .5, .75, .9, 1)}
        far = qs[1][0][1] > 4 * max(qs[.9][0][1], cur(cw[0]))          # tek bir olağanüstü dönem ölçeği bozuyorsa en yüksek çizilmez
        ps_ = (0, .1, .25, .75, .9) if far else (0, .1, .25, .75, .9, 1)
        pts = [{"x": w, "y": round(cur(w), 2), "c": "hot", "n": f"bugün, {w} gün"} for w in cw]
        pts += [{"x": cw[-1], "y": qs[p][-1][1], "c": "mute", "r": 2, "l": l, "n": f"{l}, {cw[-1]} gün"} for p, l in ((0, "en düşük"), (.5, "medyan"), (.9, "%90") if far else (1, "en yüksek"))]
        cone = U.scatter("Oynaklık konisi", pts, ("Pencere, işlem günü", "n0"), ("Yıllık oynaklık, %", "n0" if dp == 1 else "n2"), curve=qs[.5], h=300,
                         trails=[{"p": qs[p], "g": 0 if p in (0, 1) else 2} for p in ps_] + [{"p": [(cw[-1] * 1.11, qs[.5][-1][1])]}],          # sonuncusu görünmez: sağda adlara yer açar
                         note=f"Noktalar bugün. Kalın çizgi medyan, içteki çizgiler %25–75 ve %10–90 aralığı, " + (f"en alttaki en düşük; en yüksek değer (10 günde %{tr.fmt(qs[1][0][1], 0)}) ölçeği bozduğu için çizilmedi" if far else "dıştakiler en düşük ve en yüksek") + f"; {span}.")
    out.append(U.row(hist_, cone, w=(3, 2)) if cone else hist_)
    # yüzdelik ve tahminler
    rows = []
    for w in HW:
        z = pool(w)
        if cur(w) is None or len(z) < 60:
            continue
        rows.append({"w": f"{w} gün", "v": cur(w), "p": pl[w], "lo": min(z), "q1": st.quantile(z, .25), "q2": st.median(z), "q3": st.quantile(z, .75), "hi": max(z), "_s": "hl" if w == n else ""})
    tb = U.table("Bugün geçmişe göre nerede?", [U.col("w", "Pencere"), U.col("v", "Bugün", "pc", dec=dp), U.col("p", "Yüzdelik", "n0", tip="Bugünkü değerin geçmişteki yeri: 0 en sakin, 100 en oynak"), U.col("lo", "En düşük", "pc", dec=dp), U.col("q1", "%25", "pc", dec=dp, tip="Günlerin dörtte birinde oynaklık bundan düşüktü"), U.col("q2", "Medyan", "pc", dec=dp), U.col("q3", "%75", "pc", dec=dp, tip="Günlerin dörtte üçünde oynaklık bundan düşüktü"), U.col("hi", "En yüksek", "pc", dec=dp)], rows, nosort=True, search=False, empty="Yüzdelik için en az 70 işlem günü gerekir", note=f"Karşılaştırma dönemi: {span}." if rows else None)
    if _ranged(h):
        E = {"pk": lambda w: reg.vol_parkinson(h["h"], h["l"], w, per), "gk": lambda w: reg.vol_gk(h["o"], h["h"], h["l"], cl, w, per), "yz": lambda w: reg.vol_yz(h["o"], h["h"], h["l"], cl, w, per)}
        er = [dict({"w": f"{w} gün", "cc": cur(w)}, **{a: f(w)[-1] for a, f in E.items()}) for w in HW if cur(w) is not None]
        w = min(250, len(cl) - 2)
        ngt = [math.log(o / p) for o, p in zip(h["o"][-w:], cl[-w - 1:-1]) if o and p]
        day = [math.log(e / o) for o, e in zip(h["o"][-w:], cl[-w:]) if o and e]
        vn, vd = (st.std(ngt) or 0) ** 2, (st.std(day) or 0) ** 2
        est = U.table("Dört ayrı tahmin", [U.col("w", "Pencere"), U.col("cc", "Kapanış", "pc", dec=dp, tip="Kapanıştan kapanışa standart sapma"), U.col("pk", "Parkinson", "pc", dec=dp, tip="Gün içi en yüksek–en düşük aralığından; gece boşluğunu görmez"), U.col("gk", "Garman–Klass", "pc", dec=dp, tip="Aralık ve açılış–kapanış; gece boşluğunu görmez"), U.col("yz", "Yang–Zhang", "pc", dec=dp, tip="Gece boşluğu, gün içi hareket ve aralık birlikte; en verimli tahmin")], er, nosort=True, search=False,
                      note=(f"Son {w} günde oynaklığın %{tr.fmt(vn / (vn + vd) * 100, 0)} kadarı gece boşluğundan. " if vn + vd else "") + ("Aralık tahminleri kapanıştan yüksek: fiyat gün içinde gidip geliyor; kaynaktaki tek tük aykırı en yüksek ve en düşük de bu tahmini büyütür." if (er[-1]["pk"] or 0) > 1.15 * er[-1]["cc"] else "Aralık tahminleri kapanıştan düşük: hareketin önemli kısmı gece ve açılışta oluyor." if (er[-1]["pk"] or 1e9) < 0.87 * er[-1]["cc"] else "Aralık ve kapanış tahminleri uyumlu."))
    else:
        est = U.note("Aralığa dayalı tahminler (Parkinson, Garman–Klass, Yang–Zhang) açılış, en yüksek ve en düşük ister; " + ("uzun geçmiş inince hesaplanır." if c.r["kind"] in inst.FOREIGN and bars.coming(c.r) else "kaynakta güvenilir biçimde olmadıkları için hesaplanmadı."))
    out.append(U.row(tb, est, w=(1, 1)))
    # öngörü
    fr = [("both", "GARCH–EWMA ortalaması", "Yukarıdaki öngörü: iki yöntemin ortalaması", fo) if g else None,
          ("garch", "GARCH (1,1)", "Bugünkü oynaklıktan uzun dönem ortalamasına kademeli dönüş", ga) if g else None,
          ("ewma", "EWMA (0,94)", "Son günlere ağırlık veren ortalama; geleceği düz bir çizgi varsayar", dict.fromkeys(ga, ew)),
          ("past", "Son 20 gün sürerse", "Basit devam varsayımı", dict.fromkeys(ga, cur(20))) if cur(20) is not None else None,
          ("mean", "Uzun dönem ortalaması", "GARCH kestiriminin döndüğü düzey", dict.fromkeys(ga, lng)) if g else None]
    fr = [z for z in fr if z]
    best = min(fr, key=lambda z: race[z[0]])[1] if race else ""
    fr = [dict({"m": U.cell(l, t), "e": race[z] if race else None, "_s": "hl" if z == "both" else ""}, **{str(w): x for w, x in v.items()}) for z, l, t, v in fr]
    pers = g["a"] + g["b"] if g else None
    half = math.log(0.5) / math.log(pers) if pers and 0 < pers < 1 else None
    ft = U.table("Öngörüler, yıllık oynaklık", [U.col("m", "Yöntem")] + [U.col(str(w), f"{w} gün", "pc", dec=dp) for w in ga] + [U.col("e", "Hata", f"n{dp}", tip="Son bir yılda 20 günlük öngörünün ortalama hatası, oynaklık puanı (karesel ortalama)")], fr, nosort=True, search=False,
                 note=((f"Sınav: son {race['n']} günün her birinde, o güne kadarki veriyle. En az yanılan: {best}. " if race else "Öngörü sınavı için en az 770 günlük geçmiş gerekir. ") + (f"GARCH: a {tr.fmt(g['a'], 3)}, b {tr.fmt(g['b'], 3)}; bir şokun etkisi {tr.fmt(half, 0)} günde yarıya iniyor." if g and half and half < 500 else "GARCH: şokların etkisi çok yavaş sönüyor." if g else "GARCH için en az 250 günlük getiri gerekir.")))
    it = None
    if iv:
        it = U.table("Opsiyonun fiyatladığı oynaklık", [U.col("e", "Vade", "date"), U.col("n", "Gün", "int"), U.col("f", "Vadeli fiyat", "px", dec=dec if k != "FX" else 2), U.col("v", "Örtük", "pc", dec=dp, tip="Opsiyon fiyatının içerdiği yıllık oynaklık"), U.col("r", "Beklenen aralık", "str", tip="Vadeye kadar bir standart sapma; fiyatın kabaca üçte iki olasılıkla kalacağı aralık"), U.col("oi", "Açık pozisyon", "int"), U.col("vol", "Hacim", "int")],
                     [{"e": e, "n": m, "f": f, "v": v, "r": f"{tr.fmt(f * math.exp(-v / 100 * math.sqrt(m / 365)), dec if k != 'FX' else 0)} – {tr.fmt(f * math.exp(v / 100 * math.sqrt(m / 365)), dec if k != 'FX' else 0)}", "oi": o, "vol": z} for e, m, f, v, o, z in iv["term"]], nosort=True, search=False,
                     note=(f"{iv['note']}. " if iv["note"] else "") + ("Fiyatlar 1.000 dolar karşılığı. " if k == "FX" else "") + f"{tr.day(iv['last'])} uzlaşma fiyatlarından, başa baş. İşlem olmayan vadede uzlaşma borsanın kuramsal fiyatıdır.")
        c.src("Borsa İstanbul VİOP", iv["last"])
    out.append(U.row(ft, it, w=(1, 1)))
    # dağılım
    s = st.std(R) or 1e-9
    wide = min(3.6 * s, max(abs(x) for x in R))          # günlük fiyat sınırına sıkışan hissede boş uçlar çizilmez
    step = next((x for x in (.05, .1, .2, .25, .5, 1, 2, 5) if 12 * x >= wide), 5)
    got, nrm = reg.histogram(R, step, 12)
    sdp = 0 if step >= 1 else 2 if step in (.05, .25) else 1
    cats = [("≤" if i == 0 else "≥" if i == 24 else "") + tr.fmt((i - 12) * step, sdp) for i in range(25)]
    v99, e99 = reg.tail(R, 0.99)
    m = st.mean(R)
    big, exp_ = sum(1 for x in R if abs(x - m) > 3 * s), len(R) * 2 * st.cdf(-3)
    r10 = [(math.exp(math.fsum(lr[i - 9:i + 1])) - 1) * 100 for i in range(max(9, a0 - 1 + 9), len(lr))]
    v10 = reg.tail(r10, 0.95) if len(r10) > 100 else None
    ks = [("Gözlem", len(R), "int"), ("Artıda kapanan gün", 100 * sum(1 for x in R if x > 0) / len(R), "pc"), ("Günlük ortalama", m, "pct"), ("Günlük standart sapma", pc(s), "str"), ("Çarpıklık", st.skew(R), "n2", "Eksi: büyük hareketler daha çok düşüş yönünde"), ("Fazla basıklık", st.kurt(R), "n2", "Normal dağılımda 0; büyüdükçe uç günler sıklaşır"),
          ("VaR %95, 1 gün", pc(v95), "str", f"100 günün 95'inde kayıp bundan küçük kaldı; {span}"), ("VaR %99, 1 gün", pc(v99), "str", f"100 günün 99'unda kayıp bundan küçük kaldı. Normal dağılım varsaysaydık {pc(2.326 * s - m)}"), ("Aşılırsa ortalama, %95", pc(e95), "str", "Kaybın VaR'ı aştığı günlerin ortalaması (beklenen kayıp, ES)"), ("Aşılırsa ortalama, %99", pc(e99), "str", "Kaybın VaR'ı aştığı günlerin ortalaması (beklenen kayıp, ES)"),
          ("VaR %95, 10 gün", pc(v10[0]) if v10 else None, "str", "Örtüşen on günlük getirilerden"), ("3 sapmayı aşan gün", big, "int", f"Normal dağılımda {tr.fmt(exp_, 1)} gün beklenirdi")]
    yb: Dict[int, List[float]] = {}
    for x, v in zip(d[1:], lr):
        yb.setdefault(x // 10000, []).append(v)
    bb: Dict[int, List[float]] = {}
    for x, u, v in zip(bh["d"][1:], bh["c"], bh["c"][1:]) if bh else ():
        if u and v:
            bb.setdefault(x // 10000, []).append(math.log(v / u))
    ann = lambda v: st.std(v) * math.sqrt(per) * 100 if v and len(v) >= 20 else None
    yr_ = [{"y": str(y), "v": ann(v), "b": ann(bb.get(y)), "lo": (math.exp(min(v)) - 1) * 100, "hi": (math.exp(max(v)) - 1) * 100, "n": sum(1 for z in v if abs((math.exp(z) - 1) * 100 - m) > 3 * s)} for y, v in sorted(yb.items(), reverse=True)[:6]]
    ty = U.table("Yıllara göre", [U.col("y", "Yıl"), U.col("v", "Oynaklık", "pc", dec=dp)] + ([U.col("b", bn, "pc", dec=dp, tip=f"{bn}, aynı yılın oynaklığı")] if bb else []) + [U.col("lo", "En kötü gün", "pct"), U.col("hi", "En iyi gün", "pct")]
                 + ([U.col("n", f"±%{tr.fmt(3 * s, 1 if 3 * s < 10 else 0)} aşan", "int", tip=f"Günlük hareketin seçili dönemin 3 standart sapmasını (%{tr.fmt(3 * s, 1)}) aştığı gün sayısı")] if any(x["n"] for x in yr_) else []), yr_, nosort=True, search=False)
    lim = " Hissede günlük fiyat sınırı büyük hareketi birkaç güne yayar; tek günlük kayıp ölçüleri bu yüzden riski küçük gösterebilir." if k == "EQ" else ""
    out.append(U.row(U.bars("Günlük getirinin dağılımı", cats, [{"name": "Gerçekleşen gün", "v": got, "color": 1}, {"name": "Normal dağılımda", "v": [round(x, 1) for x in nrm], "color": 2}], f="int", h=260, note=f"Yatayda günlük getiri, %; {span}. Aynı ortalama ve sapmaya sahip normal dağılımla karşılaştırma.{lim}"), {"t": "stack", "blocks": [U.kv("Dağılım ve kayıp ölçüleri", ks, cols=2), ty]}, w=(3, 2)))
    # uç günler
    bf = bars.asof(bh["d"], bh["c"]) if bh and bh["d"] else None
    ii = sorted(range(len(R)), key=lambda i: R[i])
    off = len(cl) - len(R)          # R[i], cl[off + i] kapanışının getirisi
    dc = {"date": U.col("d", "Gün", "date"), "r": U.col("r", "Getiri", "pct"), "b": U.col("b", bn, "pct"), "n1": U.col("n1", "Ertesi gün", "pct"), "n5": U.col("n5", "Sonraki 5 gün", "pct")}
    cols = [dc["date"], dc["r"]] + ([dc["b"]] if bf else []) + [dc["n1"], dc["n5"]]

    def ext(xs):
        rs = []
        for i in xs:
            j = off + i
            b0, b1 = (bf(d[j - 1]), bf(d[j])) if bf else (None, None)
            rs.append({"d": RD[i], "r": R[i], "b": (b1 / b0 - 1) * 100 if b0 and b1 else None, "n1": (cl[j + 1] / cl[j] - 1) * 100 if j + 1 < len(cl) else None, "n5": (cl[j + 5] / cl[j] - 1) * 100 if j + 5 < len(cl) else None})
        return rs
    out.append(U.row(U.table("En kötü 10 gün", cols, ext(ii[:10]), search=False, note=f"{span[0].upper() + span[1:]}{', temettü dahil' if k in ('EQ', 'ETF') else ', temettü hariç fiyat getirisi' if k in inst.FOREIGN else ''}."), U.table("En iyi 10 gün", cols, ext(ii[::-1][:10]), search=False)))
    if kb and kb.own:
        c.warn(kb.note)
    far = k in inst.FOREIGN
    if k == "EQ" or far:
        sn = market.snap()[1] if not far else yurtdisi.snap(borsa.of(c.r).id)[1]
        big, who = (members("XU100") or (), "BIST 100 üyeleri") if not far else (_biggest(sn, 100), "borsanın en büyük 100 şirketi")
        xs = sorted(((v["vol60"], z) for z, v in sn.items() if v.get("vol60") is not None and z in big), reverse=True)
        own = (sn.get(c.code) or {}).get("vol60")
        if own is not None and len(xs) > 20:
            sec = (sn.get(c.code) or {}).get("sector")
            ps = sorted(((v["vol60"], z) for z, v in sn.items() if v.get("sector") == sec and v.get("vol60") is not None and (not far or v.get("mcap_s") or z == c.code)), reverse=True)
            show = ps if len(ps) <= 16 else sorted(sorted(ps, key=lambda t: -(sn[t[1]].get("mcap") or 0))[:15] + [t for t in ps if t[1] == c.code and t not in sorted(ps, key=lambda t: -(sn[t[1]].get("mcap") or 0))[:15]], reverse=True)
            show = show[::-1]          # küçükten büyüğe: medyan çizgisinin adı kısa çubukların üstünde kalır
            out.append(U.bars(f"Aynı sektörde 60 günlük oynaklık: {sec}", [z for _, z in show], [{"name": "Sektör", "v": [v if z != c.code else None for v, z in show], "color": 1}, {"name": c.code, "v": [v if z == c.code else None for v, z in show], "color": "hot"}], f="pc", h=220, stack=True, cmds=[f"{k}:{z} HVT" for _, z in show], labels=True,
                              refs=[(st.median([v for v, _ in xs]), "ilk 100'ün medyanı" if far else "BIST 100 medyanı")], note=f"{c.code}, {who}yle birlikte sıralansa en oynaktan {1 + sum(1 for v, z in xs if v > own and z != c.code)}. olurdu ({len(xs)} {'şirket' if far else 'üye'})."))
    return out


# --- CORR -----------------------------------------------------------------------------------------------------------
KUME = {
    "V": ("Varlıklar", "W", "2", ["IDX:XU100", "IDX:XBANK", "FX:USDTRY", "FX:DXY", "CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:BRENT", "CRY:BTCUSD", "W:SPX", "W:VIX", "RT:TR2Y", "RT:US10Y"]),
    "S": ("BIST sektörleri", "D", "1", ["IDX:" + x for x in ("XU100", "XBANK", "XHOLD", "XSGRT", "XGMYO", "XGIDA", "XTCRT", "XKMYA", "XMANA", "XMESY", "XTAST", "XELKT", "XULAS", "XTRZM", "XILTM", "XBLSM", "XINSA", "XMADN", "XTEKS", "XKAGT")]),
    "30": ("BIST 30", "D", "1", []),
    "U": ("Dolar ve dünya", "W", "2", ["W:SPX", "W:NDX", "W:SX5E", "W:NKY", "W:HSI", "W:VIX", "FX:DXY", "FX:EURUSD", "CMD:XAUUSD", "CMD:BRENT", "CRY:BTCUSD", "RT:US10Y"]),
    "W": ("Dünya borsaları", "W", "2", ["IDX:XU100", "W:SPX", "W:NDX", "W:SX5E", "W:DAX", "W:UKX", "W:NKY", "W:HSI", "W:SHCOMP", "W:KOSPI", "W:TWSE", "W:NIFTY", "W:IBOV", "W:MEXBOL"]),
    "C": ("Döviz ve emtia", "W", "2", ["FX:USDTRY", "FX:EURUSD", "FX:GBPUSD", "FX:USDJPY", "FX:USDCNH", "FX:USDZAR", "FX:USDBRL", "CMD:XAUUSD", "CMD:XAGUSD", "CMD:HG1", "CMD:BRENT", "CMD:NG1"]),
}
WORLD = ["IDX:XU100", "IDX:XBANK", "FX:USDTRY", "FX:EURUSD", "FX:DXY", "FX:USDZAR", "FX:USDBRL", "CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:XAGUSD", "CMD:BRENT", "CMD:NG1", "CMD:HG1", "W:SPX", "W:NDX", "W:SX5E", "W:DAX", "W:NKY", "W:HSI", "W:IBOV", "W:VIX", "RT:TR2Y", "RT:TR10Y", "RT:US10Y", "RT:DE10Y", "CRY:BTCUSD"]


def moves(data: Dict[str, Tuple[List[int], List[float]]], a: int, b: int, freq: str) -> Tuple[List[int], Dict[str, List[float]]]:
    """a–b aralığında bütün serilerin ortak getirileri: (dönem sonu günleri, {sembol: logaritmik % ya da faizde puan}).
    Geçmişi aralığın ilk %15'inden sonra başlayan seri dışarıda kalır. Haftalık ve aylıkta her piyasanın dönemin son işlem gününe en yakın kapanışı alınır."""
    da, db = tr.to_date(a), tr.to_date(b)
    lim = tr.ymd(st.add_months(da, 0)) if db <= da else tr.ymd(da + (db - da) * 0.15)
    keep = {}
    for s, (d, c) in data.items():
        i, j = bisect_right(d, a - 1), bisect_right(d, b)
        if j - i >= 10 and d[i] <= lim:
            keep[s] = (d[max(0, i - 1):j], c[max(0, i - 1):j])
    if not keep:
        return [], {}
    if freq == "D":
        days = sorted(set.intersection(*(set(q[0]) for q in keep.values())))
        px = {}
        for s, q in keep.items():
            m = dict(zip(*q))
            px[s] = [m[x] for x in days]
    else:
        u = sorted({x for q in keep.values() for x in q[0]})
        u = [x for x in u if tr.to_date(x).weekday() < 5]
        days = [u[i] for i in _ends(u, freq)]
        px = {}
        for s, q in keep.items():
            f = bars.asof(q[0], q[1], 8)
            px[s] = [f(x) for x in days]
    ch = {s: [None if x is None or y is None or not s.startswith("RT:") and (x <= 0 or y <= 0) else y - x if s.startswith("RT:") else math.log(y / x) * 100 for x, y in zip(v, v[1:])] for s, v in px.items()}
    ok = [i for i in range(len(days) - 1) if all(v[i] is not None for v in ch.values())]
    return [days[i + 1] for i in ok], {s: [v[i] for i in ok] for s, v in ch.items()}


def corr_matrix(xs: Sequence[Sequence[float]]) -> List[List[Optional[float]]]:
    n = len(xs)
    z = []
    for x in xs:
        m, s = st.mean(x), st.std(x)
        z.append([(v - m) / s for v in x] if s else None)
    out: List[List[Optional[float]]] = [[None] * n for _ in range(n)]
    for i in range(n):
        for j in range(i, n):
            if z[i] and z[j]:
                out[i][j] = out[j][i] = max(-1.0, min(1.0, sum(a * b for a, b in zip(z[i], z[j])) / (len(z[i]) - 1))) if i != j else 1.0
    return out


def _load(syms: Sequence[str], start: int, ccy: str = "", adj: str = "") -> Dict[str, Tuple[List[int], List[float]]]:
    out = {}
    for s in syms:
        try:
            d, c = _closes(s, start, adj, "" if s.startswith("RT:") else ccy)
        except (FetchError, UserError, NoData):
            continue
        q = [(a, b) for a, b in zip(d, c) if b is not None]
        if len(q) > 10:
            out[s] = ([a for a, _ in q], [b for _, b in q])
    return out


def _span(w: float) -> Tuple[int, int, int]:
    """(önceki dönemin başı, bu dönemin başı, bugün)"""
    t = cal.date()
    m = round(w * 12)
    return tr.ymd(st.add_months(t, -2 * m)), tr.ymd(st.add_months(t, -m)), tr.ymd(t)


def _fit_span(c, data: Dict[str, Tuple[List[int], List[float]]], syms: Sequence[str], p1: int, p2: int) -> int:
    """Pencerenin başı: ortak geçmiş pencereden kısaysa ilk ortak güne çekilir ve bildirilir. Artık işlem görmeyen sembolde NoData."""
    for s in syms:
        d = data[s][0] if s in data else bars.hist(s, fresh=False)["d"]
        if not d:
            raise NoData(f"{_short(s)} için fiyat geçmişi yok")
        if d[-1] < ago(days=15):
            raise NoData(f"{_short(s)} {tr.day(d[-1])} gününden sonra işlem görmedi", "Korelasyon son döneme bakar; artık işlem görmeyen bir sembol için hesaplanmaz.")
        if s not in data:
            raise NoData(f"{_short(s)} için yalnız {len(d)} günlük geçmiş var", "Korelasyon için en az 20 getiri gerekir.")
    a = max(data[s][0][0] for s in syms)
    if a <= tr.ymd(tr.to_date(p1) + (tr.to_date(p2) - tr.to_date(p1)) * 0.1):
        return p1
    c.warn(f"Ortak geçmiş {tr.day(a)} gününde başlıyor; pencere ona göre kısaltıldı.")
    return a


def _force(r: Optional[float]) -> str:
    if r is None:
        return ""
    a = abs(r)
    return ("çok güçlü" if a > .8 else "güçlü" if a > .6 else "orta" if a > .35 else "zayıf" if a > .15 else "yok denecek kadar az") + (" ters" if r < -.15 else "")


def _corr_ctl(c, f0: str, w0: str, short: bool = False) -> Tuple[str, float, str]:
    """short: elde yalnız bir yıllık geçmiş var."""
    f = c.opt("f", "Sıklık", FREQ[:2] if short else FREQ, f0)
    w = float(c.opt("w", "Pencere", WIN[:2] if short else WIN, w0 if f == f0 or short else {"D": "1", "W": "2", "M": "5"}[f]))
    return f, w, c.opt("ccy", "Para birimi", MONEY, "")


@fn("CORR", "Korelasyon", "Analiz", opt=PRICED, alias=("KORELASYON", "CORREL"), topics=("eod", "snap"), refresh=1800, ex="THYAO CORR",
    desc="Varlıklar arası bağ haritası; bir hissenin en yakın ve en uzak eşleri; iki varlığın yuvarlanan korelasyonu ve hangisinin önce hareket ettiği")
def korelasyon(c):
    """Korelasyon getiriler arasındadır, fiyat düzeyleri arasında değil. −1 ters, 0 bağımsız, +1 birlikte hareket."""
    extra, k0 = [], "V" if evi.ev().id == "TR" else "U"
    from .kisisel import kumesi                                       # portföy (yoksa örnek) da bir kümedir: CORR portföy, CORR örnek
    if any(tr.fold(a) in ("portfoy", "portfoyum", "portfolio", "ornek", "example") for a in c.args):
        k0, c.args = "P", [a for a in c.args if tr.fold(a) not in ("portfoy", "portfoyum", "portfolio")]
    for a in _words_of(c) if k0 != "P" else ():
        if a == "30":          # öteki kümelerin harfleri ABD hisse kodlarıyla çakışır; onlar denetimden ya da k=S yazılarak seçilir
            k0 = a
        elif expr.is_expr(a):
            extra += [inst.resolve(x, PRICED)["sym"] for x in a.split("/")] if a.count("/") == 1 and not any(z in a for z in "()+*-") else [a]
        else:
            extra.append(inst.resolve(a, PRICED)["sym"])
    if extra and "l" not in c.p:                        # komuta yazılan liste kutuda görünür, oradan değiştirilir
        c.p["l"] = listele(dict.fromkeys(([c.sym] if c.sym else []) + extra))
    xs = c.syms("l", "Semboller", "", PRICED, 30, w=220, hint="THYAO, PGSUS, BRENT")
    box = c.controls[-1]
    if len(xs) == 1:
        c.r = inst.find(xs[0]) if not expr.is_expr(xs[0]) else None
        c.sym, c.code = xs[0], _short(xs[0])
        xs = []
    if len(xs) == 2:
        c.r, c.rest = None, None
        return _pair_view(c, *xs)
    if c.sym and not xs:
        box["value"] = listele([c.sym])
        return _peer_view(c)
    c.r, c.rest = None, None
    if xs:
        nm, late = "Kendi listen", kiyas.late(*xs)
        f0, w0 = ("W", "2") if late else ("D", "1")
    else:
        k = c.opt("k", "Küme", [(a, b[0]) for a, b in KUME.items()] + [("P", "Portföyüm")], k0)
        nm, f0, w0, xs = KUME[k] if k != "P" else kumesi(c)
        if k == "30":
            xs = ["EQ:" + x for x in sorted(members("XU030") or ())]
        box["value"] = listele(xs)
    f, w, ccy = _corr_ctl(c, f0, w0)
    p0, p1, p2 = _span(w)
    data = _load(xs, tr.ymd(tr.to_date(p0) - (tr.to_date(p2) - tr.to_date(p1)) * 0.02), ccy)
    incoming(c, *xs)
    days, mv = moves(data, p1, p2, f)
    if len(mv) < 3 and nm == "Kendi listen":          # kısa geçmişli sembol çıkınca harita kurulamıyor: pencere ona göre kısalır
        q1 = _fit_span(c, data, xs, p1, p2)
        if q1 != p1:
            p0 = p1 = q1
            days, mv = moves(data, p1, p2, f)
    out_ = [x for x in xs if x not in mv]
    if out_:
        c.warn("Bu pencere için geçmişi yetmeyen semboller dışarıda: " + ", ".join(_short(x) for x in out_[:12]) + ".")
    if len(mv) < 3 or len(days) < 15:
        raise NoData("Korelasyon için yeterli ortak geçmiş yok" if data else "Fiyat geçmişi henüz yüklenmedi", "Daha kısa pencere ya da daha sık veri seç." if data else "İlk veri yüklemesi bitince ekran dolar.")
    c.src(_src(list(mv)), days[-1])
    ks = list(mv)
    cm = corr_matrix([mv[x] for x in ks])
    od = reg.order(cm)
    ks, cm = [ks[i] for i in od], [[cm[i][j] for j in od] for i in od]
    n, N = len(ks), len(days)
    pd_, pm = moves({x: data[x] for x in ks}, p0, p1, f)
    old = {}
    if len(pd_) >= 15:
        pk = [x for x in ks if x in pm]
        q = corr_matrix([pm[x] for x in pk])
        old = {(a, b): q[i][j] for i, a in enumerate(pk) for j, b in enumerate(pk)}
    prs = []
    for i in range(n):
        for j in range(i):
            v = cm[i][j]
            if v is None:
                continue
            o = old.get((ks[i], ks[j]))
            z = (math.atanh(max(-.999, min(.999, v))) - math.atanh(max(-.999, min(.999, o)))) / math.sqrt(1 / (N - 3) + 1 / (len(pd_) - 3)) if o is not None else None
            prs.append({"a": ks[j], "b": ks[i], "v": v, "o": o, "z": z})
    lab = lambda x: _short(x)
    prs.sort(key=lambda q: -q["v"])
    ev = st.pca([[v or 0 for v in r] for r in cm], min(4, n))
    share = [x / n * 100 for x, _ in ev]
    ind = n * n / math.fsum(v * v for r in cm for v in r if v is not None)
    av, ao = st.mean([q["v"] for q in prs]), st.mean([q["o"] for q in prs if q["o"] is not None])
    c.sub = nm
    pn = lambda q: f"{lab(q['a'])} – {lab(q['b'])}"
    pt = lambda q: f"{_title(q['a'])} – {_title(q['b'])}"
    cmd = lambda q: f"{q['a']} {q['b']} CORR f={f}"
    far = f"{kiyas.late_text(*ks)} " if f == "D" and kiyas.late(*ks) else ""
    best, worst = prs[0], prs[-1]
    ch = sorted([q for q in prs if q["z"] is not None], key=lambda q: (abs(q["z"]) < 2, -abs(q["v"] - q["o"])))
    out = [U.tiles([("Ortalama korelasyon", av, "n2", f"önceki dönem {tr.fmt(ao, 2)}" if ao is not None else None, "str", "Bütün çiftlerin ortalaması. Yükselmesi, çeşitlendirmenin zayıfladığını gösterir"), ("Bağımsız varlık karşılığı", ind, "n1", f"{n} varlıktan", "str", "Bağlar hesaba katılınca kaç bağımsız varlığa denk: n² ÷ korelasyonların kareleri toplamı"),
                    ("İlk ortak etken", share[0], "pc", f"ilk üçü %{tr.fmt(sum(share[:3]), 0)}", "str", "Hareketin tek bir ortak etkenle açıklanan payı (temel bileşen)"), ("En güçlü bağ", best["v"], "n2", pn(best), "str", pt(best), cmd(best)), ("En ters bağ" if worst["v"] < 0 else "En zayıf bağ", worst["v"], "n2", pn(worst), "str", pt(worst), cmd(worst)),
                    ("En çok değişen", ch[0]["v"] - ch[0]["o"], "chg", pn(ch[0]), "str", f"{pt(ch[0])}: önceki dönem {tr.fmt(ch[0]['o'], 2)}, şimdi {tr.fmt(ch[0]['v'], 2)}", cmd(ch[0])) if ch else None])]
    m_ = 100 if n > 20 else 1          # kalabalık haritada hücreler dar: yüzde olarak yazılır
    out.append(U.heat("Korelasyon haritası" + (", %" if m_ == 100 else ""), [{"v": lab(x), "n": _title(x), "sym": x, "cmd": x + " CORR"} for x in ks], [{"v": lab(x), "n": _title(x), "sym": x} for x in ks], [[None if v is None or i == j else round(v * m_, 2 if m_ == 1 else 0) + 0.0 for j, v in enumerate(r)] for i, r in enumerate(cm)], "n2" if m_ == 1 else "n0", lo=-m_, hi=m_, scale="div", cmd="{r} {c} CORR f=" + f,
                      tips=[[(f"önceki dönem {tr.fmt(old[(a, b)], 2)}" if old.get((a, b)) is not None else "") for b in ks] for a in ks],
                      note=f"{tr.day(days[0])} – {tr.day(days[-1])}, {N} {ADV[f]} getiri" + (f", {'dolar' if ccy == 'USD' else 'TL'} bazında" if ccy else "") + f". {'+100' if m_ == 100 else '+1'} hep birlikte, 0 bağsız, {'−100' if m_ == 100 else '−1'} hep ters. {far}Benzer hareket edenler yan yana. Hücreye tıkla: iki varlığın yuvarlanan korelasyonu."))
    tc = [U.col("p", "Çift"), U.col("v", "Şimdi", "n2"), U.col("ci", "%95 aralık", "str", tip="Örnekleme belirsizliği: gerçek değer %95 olasılıkla bu aralıkta"), U.col("o", "Önceki dönem", "n2")]

    def rows(qs):
        return [{"p": U.cell(pn(q), pt(q)), "v": q["v"], "ci": "{} … {}".format(*(tr.fmt(x, 2) for x in reg.corr_ci(q["v"], N))), "o": q["o"], "d": None if q["o"] is None else q["v"] - q["o"], "z": q["z"], "_cmd": cmd(q)} for q in qs]
    far = sorted(prs, key=lambda q: q["v"])
    out.append(U.row(U.table("En güçlü bağlar", tc, rows(prs[:10]), search=False), U.table("En zayıf ve ters bağlar", tc, rows(far[:10]), search=False),
                     U.table("En çok değişen bağlar", [tc[0], tc[1], tc[3], U.col("d", "Fark", "chg"), U.col("z", "z", "n1", tip="Farkın standart hatasına oranı; mutlak değeri 2'nin altındaysa rastlantıdan ayrışmaz")], rows(ch[:10]), search=False) if ch else None))
    # seçilen çift
    opts = [(f"{q['a']}|{q['b']}", pn(q)) for q in (ch or prs)]
    sel = c.opt("p", "Çift", opts, opts[0][0], kind="select")
    a, b = sel.split("|")
    rl = _rolling(data[a], data[b], f, _short(a), _short(b), rates=(a, b))
    load = U.bars("Ortak etkenler", [f"{i + 1}. etken" for i in range(len(share))], [{"name": "Açıklanan pay", "v": [round(x, 1) for x in share]}], f="pc", h=200, note=f"Temel bileşenler: ilk etken {n} varlığın hareketinin %{tr.fmt(share[0], 0)} kadarını tek başına taşıyor.")
    v1, v2 = ev[0][1], ev[1][1] if len(ev) > 1 else [0] * n
    ldt = U.scatter("Varlıkların ortak etkenlere bağı", [{"x": round(v1[i] * math.sqrt(max(0, ev[0][0])), 3), "y": round(v2[i] * math.sqrt(max(0, ev[1][0])), 3), "l": lab(ks[i]), "sym": ks[i]} for i in range(n)], ("1. etkenle korelasyon", "n1", 0), ("2. etkenle korelasyon", "n1", 0), h=300, fn="CORR", note="Yan yana duranlar aynı etkenlerle hareket ediyor; karşılıklı duranlar birbirini dengeliyor.") if len(ev) > 1 else None
    out.append(U.row(rl, load, w=(3, 2)) if rl else load)
    if ldt:
        out.append(ldt)
    return out


def _rolling(a, b, f: str, na: str, nb: str, rates=("", "")) -> Optional[dict]:
    """İki serinin bütün ortak geçmişinde yuvarlanan korelasyon çizimi."""
    d0 = max(a[0][0], b[0][0])
    days, mv = moves({"RT:a" if rates[0].startswith("RT:") else "a": a, "RT:b" if rates[1].startswith("RT:") else "b": b}, d0, min(a[0][-1], b[0][-1]), f)
    if len(mv) < 2 or len(days) < 40:
        return None
    x, y = mv.values()
    ss = []
    for n, col, w in ((({"D": 60, "W": 26, "M": 12}[f]), 2, 1.2), ({"D": 250, "W": 104, "M": 36}[f], 1, 2)):
        q = [(p, round(v, 3)) for p, v in zip(days, reg.rolling_corr(x, y, n)) if v is not None]
        if len(q) > 5:
            ss.append(U.series(f"{n} {UNIT[f]}", *U.thin([p for p, _ in q], [v for _, v in q], 900), color=col, w=w))
    allc = st.corr(x, y)
    return U.line(f"Yuvarlanan korelasyon: {na} – {nb}", ss, f="n2", h=240, refs=[(allc, "bütün dönem")] if allc is not None else [], zero=True, note="Bağ sabit değildir; kısa pencere sert oynar, uzun pencere eğilimi gösterir.") if ss else None


def _pair_view(c, a: str, b: str) -> list:
    """İki varlık arasındaki bağ."""
    if a == b:
        raise UserError("İki farklı sembol yaz", hint="Örnek: `THYAO PGSUS CORR`")
    late = kiyas.late(a, b)
    f, w, ccy = _corr_ctl(c, "W" if late else "D", "2" if late else "1")
    na, nb = _short(a), _short(b)
    c.sub = f"{na} – {nb}"
    p0, p1, p2 = _span(w)
    data = _load([a, b], 0, ccy)
    incoming(c, a, b)
    p1 = _fit_span(c, data, (a, b), p1, p2)
    days, mv = moves(data, p1, p2, f)
    if len(mv) < 2 or len(days) < 15:
        raise NoData("Bu pencerede yeterli ortak geçmiş yok", f"{len(days)} {ADV[f]} ortak getiri var; en az 15 gerekir. Daha sık veri seç.")
    c.src(_src((a, b)), days[-1])
    x, y = mv[a], mv[b]
    N = len(days)
    v = st.corr(x, y)
    if v is None:
        raise NoData("Serilerden biri bu pencerede hiç değişmemiş")
    lo, hi = reg.corr_ci(v, N)
    pd_, pm = moves(data, p0, p1, f)
    o = st.corr(pm[a], pm[b]) if len(pm) == 2 and len(pd_) >= 15 else None
    # sıklık ve pencereye göre
    tb = []
    for wv, l in WIN:
        q0 = _span(float(wv))[1]
        r = {"w": l}
        for q, _ in FREQ:
            dd, m = moves(data, q0, p2, q)
            z = st.corr(m[a], m[b]) if len(m) == 2 and len(dd) >= 20 else None
            lo, hi = reg.corr_ci(z, len(dd)) if z is not None else (0.0, 0.0)
            r[q] = U.cell(None, "20'den az ortak getiri var") if z is None else U.cell(z, f"%95 aralık {tr.fmt(lo, 2)} … {tr.fmt(hi, 2)}, {len(dd)} gözlem")
        if float(wv) == w:
            r["_s"] = "hl"
        tb.append(r)
    # öncülük: günlük
    dd, m = moves(data, _span(max(w, 2.0))[1], p2, "D")
    lead = []
    if len(m) == 2 and len(dd) > 120:
        u, t = m[a], m[b]
        for k in range(-5, 6):
            lead.append(st.corr(u[max(0, -k):len(u) - max(0, k)], t[max(0, k):len(t) - max(0, -k)]))
    out = [U.tiles([("Korelasyon", v, "n2", f"%95 aralık {tr.fmt(lo, 2)} … {tr.fmt(hi, 2)}", "str", f"{N} {ADV[f]} getiri"), ("Önceki dönem", o, "n2", f"{tr.fmt(v - o, 2, True)} fark" if o is not None else None, "str"), ("Ortak hareket (R²)", v * v * 100, "pc", "birinin ötekini açıkladığı pay", "str"),
                    (f"{na} betası", st.ols(x, y)["b"], "n2", f"{nb} 1 birim oynadığında", "str", "Regresyon eğimi; ayrıntı BETA ekranında", f"{a} BETA b={nb if (inst.find(nb) or {}).get('sym') == b else b}") if a.split(":")[0] in VOLS else None, ("Oran ve makas", f"{na}/{nb}", "str", "SPRD ekranı", "str", "İki fiyatın oranı ortalamasından ne kadar uzak?", f"{a}/{b} SPRD") if not (a + b).count("RT:") else None])]
    say = f"{_title(a)} ile {_title(b)} arasındaki bağ {_force(v)} ({tr.fmt(v, 2)})."
    if o is not None:
        z = (math.atanh(max(-.999, min(.999, v))) - math.atanh(max(-.999, min(.999, o)))) / math.sqrt(1 / (N - 3) + 1 / (len(pd_) - 3))
        say += f" Önceki dönemde {tr.fmt(o, 2)} idi; " + ("fark belirgin." if abs(z) > 2 else "fark rastlantıdan ayrışmıyor.")
    if lead:
        k = max(range(11), key=lambda i: abs(lead[i] or 0)) - 5
        s2 = 2 / math.sqrt(len(dd))
        if k and abs(lead[k + 5]) > s2 and abs(lead[k + 5]) > abs(lead[5]) + 0.05:
            say += f" Günlük veride en güçlü bağ {abs(k)} gün kaymayla: {na if k > 0 else nb} önce, {nb if k > 0 else na} {abs(k)} gün sonra hareket ediyor."
        elif max(abs(lead[4] or 0), abs(lead[6] or 0)) > 1.3 * s2:
            j = 6 if abs(lead[6] or 0) > abs(lead[4] or 0) else 4
            say += f" Bir gün kaymalı bağ da var ({tr.fmt(lead[j], 2)}): {na if j == 6 else nb} hareketinin bir kısmı {nb if j == 6 else na} serisine ertesi gün yansıyor."
    if late:
        say += " " + kiyas.late_text(a, b)
    out.append(U.note(say))
    rl = _rolling(data[a], data[b], f, na, nb, rates=(a, b))
    out.append(U.row(rl, U.table("Sıklık ve pencereye göre", [U.col("w", "Pencere")] + [U.col(q, l, "n2") for q, l in FREQ], tb, nosort=True, search=False, note="Boş hücrede 20'den az ortak getiri var."), w=(3, 2)))
    o_ = st.ols(y, x)
    unit = lambda s: "puan" if s.startswith("RT:") else "%"
    out.append(U.row(U.scatter(f"{ADV[f].capitalize()} getiriler", [{"x": round(p, 3), "y": round(q, 3), "n": tr.day(d_), "g": 1 if i >= N - 20 else 0} for i, (p, q, d_) in enumerate(zip(x, y, days))], (f"{na}, {unit(a)}", "n1", 0), (f"{nb}, {unit(b)}", "n1", 0), line=(o_["a"], o_["b"]) if o_ else None, groups=["Daha önce", f"Son 20 {UNIT[f]}"], h=300),
                     U.bars("Hangisi önce hareket ediyor?", [f"{k:+d}".replace("-", "−").replace("+0", "0") for k in range(-5, 6)], [{"name": "Korelasyon", "v": [None if z is None else round(z, 2) for z in lead]}], f="n2", h=300, labels=False, refs=[(2 / math.sqrt(len(dd)), "rastlantı sınırı"), (-2 / math.sqrt(len(dd)), "rastlantı sınırı")],
                            note=f"Günlük getiriler, kaydırılmış. Artı k: {na} bugün, {nb} k gün sonra; sıfırdan uzak artı değerler {na} serisinin önce hareket ettiğini gösterir.") if lead else None))
    s0 = max(p1, data[a][0][0], data[b][0][0])
    ln = []
    for s, col in ((a, 1), (b, 2)):
        if s.startswith("RT:"):
            continue
        q = [(p, z) for p, z in zip(*data[s]) if p >= s0]
        ln.append(U.series(_short(s), *U.thin([p for p, _ in q], [round(z / q[0][1] * 100, 2) for _, z in q], 800), color=col))
    if len(ln) == 2:
        out.append(U.line("Fiyatlar, dönem başı = 100", ln, f="n1", h=240, log=True))
    return out


def _big_closes(r: dict, sn: Dict[str, dict], ccy: str, n: int = 250) -> Dict[str, Tuple[List[int], List[float]]]:
    """Yabancı hissenin borsasındaki en değerli n şirketin ve kendi sektörünün en değerli 50 şirketinin bir yıllık kapanışları."""
    b = borsa.of(r)
    sec = (sn.get(r["code"]) or {}).get("sector")
    top = _biggest(sn, len(sn))
    want = set(top[:n]) | set([k for k in top if sec and sn[k].get("sector") == sec][:50])
    G = yurtdisi.grid(b.id)
    k = dict(zip(*bars.recast(G.days, [1.0] * len(G.days), b.ccy, ccy))) if ccy else None
    out = {}
    for i, code in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *yurtdisi._grp(b.id)):
        if code in want and i in G.C and not sn[code].get("ccy"):
            q = [(d, v * k[d] if k else v) for d, v in zip(G.days, G.C[i]) if v and (not k or k.get(d))]
            out[f"{r['kind']}:{code}"] = ([d for d, _ in q], [v for _, v in q])
    return out


def _peer_view(c) -> list:
    """Bir sembolün büyük hisselerle ve dünya varlıklarıyla bağı: BIST 100 üyeleri, yabancı hissede kendi borsasının en değerli şirketleri."""
    k = c.r["kind"] if c.r else "X"
    eq, far = k == "EQ", k in inst.FOREIGN
    f, w, ccy = _corr_ctl(c, *(("D", "1") if k in LOCAL or far else ("W", "2")), short=far)
    p0, p1, p2 = _span(w)
    d0 = tr.ymd(tr.to_date(p0) - (tr.to_date(p2) - tr.to_date(p1)) * 0.02)
    data = _load([c.sym], d0, ccy)
    me = c.sym
    incoming(c)
    q1 = _fit_span(c, data, (me,), p1, p2)
    p0, p1 = (p0, p1) if q1 == p1 else (q1, q1)          # kısalan pencerenin önceki dönemi yoktur
    if far:
        b = borsa.of(c.r)
        sn, kb = yurtdisi.snap(b.id)[1], kiyas.of(c.r, ccy=ccy, fresh=False)
        px = _big_closes(c.r, sn, ccy)
        if len(px) < 5:
            raise NoData(f"{b.country} hisselerinin fiyat geçmişi daha inmedi", f"Bir yıllık kapanışlar arka planda borsa borsa iner; ilerleme `SRC` ekranında. İki sembol yazarsan (`{c.code} SPX CORR`) bağları şimdi de görünür.")
        bm, bn, who = (kb.sym or "ORT:" + b.id if kb else ""), kb.name if kb else "", f"{b.country} borsasının en değerli şirketleri"
        data[bm] = (kb.d, kb.c) if kb else ([], [])
        end = max(q[0][-1] for q in px.values())
    else:
        P, sn = market.panel(520), market.snap()[1]
        bm, bn, who, end = kiyas.XU, "BIST 100", "BIST 100 üyeleri", P.days[-1]
        mem = sorted(members("XU100") or ())
        if not mem:
            mem = sorted(sorted(P.T, key=lambda x: -((sn.get(x) or {}).get("val20") or 0))[:100])
            c.warn("BIST 100 üye listesi okunamadı; yerine en çok işlem gören 100 hisse kullanıldı.")
        data[bm] = _load([bm], d0, ccy).get(bm, ([], []))
        if d0 >= P.days[0] and not ccy:
            px = {"EQ:" + x: ([d for d, v in zip(P.days, P.T[x]) if v], [v for v in P.T[x] if v]) for x in mem if x in P.T}
        else:
            px = _load(["EQ:" + x for x in mem], d0, ccy)

    def one(s, a, b):
        """(korelasyon, piyasa etkisi çıkarılmış korelasyon, gözlem)"""
        dd, m = moves({me: data[me], s: (data if s in data else px)[s], bm: data[bm]}, a, b, f)
        if me not in m or s not in m or len(dd) < 20:
            return None, None, len(dd)
        r = st.corr(m[me], m[s])
        q = None
        if bm in m and bm not in (s, me):
            u, v = st.corr(m[me], m[bm]), st.corr(m[s], m[bm])
            if None not in (r, u, v) and abs(u) < .999 and abs(v) < .999:
                q = (r - u * v) / math.sqrt((1 - u * u) * (1 - v * v))
        return r, q, len(dd)
    rows = []
    for s in px:
        if s == me:
            continue
        r, q, n = one(s, p1, p2)
        if r is None:
            continue
        x = s.partition(":")[2]
        rows.append({"code": U.link(x, s) if far else x, "name": sn[x]["name"] if far else name(x), "sector": (sn.get(x) or {}).get("sector"), "r": r, "q": q, "n": n, "s": s})
    if not rows:
        raise NoData(f"{c.code} için en az 20 {ADV[f]} getiri gerekir", "Daha sık veri seç ya da geçmişin birikmesini bekle.")
    rows.sort(key=lambda t: -t["r"])
    for t in rows[:12] + rows[-8:]:
        t["o"] = one(t["s"], p0, p1)[0]
    mk, _, nm = one(bm, p1, p2) if bm and me != bm else (None, None, 0)
    pure = sorted([t for t in rows if t["q"] is not None], key=lambda t: -t["q"])
    for t in pure[:12]:
        t.setdefault("o", None)
    sec = (sn.get(c.code) or {}).get("sector") if eq or far else None
    own = [t["r"] for t in rows if sec and t["sector"] == sec]
    av = st.mean([t["r"] for t in rows])
    cell = lambda t: dict(t, _cmd=f"{me} {t['s']} CORR f={f}")
    out = [U.tiles([(f"{bn} ile", mk, "n2", f"{nm} {ADV[f]} getiri", "str", "", f"{me} BETA" if c.r["kind"] in VOLS else "") if mk is not None else None, ("En yakın eş", rows[0]["r"], "n2", _short(rows[0]["s"]), "str", rows[0]["name"], f"{me} {rows[0]['s']} CORR"),
                    ("Piyasa dışı en yakın", pure[0]["q"], "n2", _short(pure[0]["s"]), "str", f"{pure[0]['name']}. {bn} ölçütünün ortak etkisi çıkarıldıktan sonra kalan bağ", f"{me} {pure[0]['s']} CORR") if pure else None,
                    ("En uzak", rows[-1]["r"], "n2", _short(rows[-1]["s"]), "str", rows[-1]["name"], f"{me} {rows[-1]['s']} CORR"), ("Büyüklerle ortalama" if far else "Üyelerle ortalama", av, "n2", f"{len(rows)} hisse", "str"), ("Kendi sektörüyle", st.mean(own), "n2", f"{sec}, {len(own)} hisse", "str") if own else None])]
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("r", "Korelasyon", "n2"), U.col("q", "Piyasa dışı", "n2", tip=f"{bn} ölçütünün ortak etkisi çıkarıldıktan sonra kalan korelasyon (kısmi korelasyon)"), U.col("o", "Önceki dönem", "n2")]
    span = f"{tr.day(p1)} sonrası, {rows[0]['n']} {ADV[f]} getiri, {who}"
    was = [cols[5]] if any(t.get("o") is not None for t in rows) else []
    out.append(U.row(U.table("En yakın eşler", cols[:5] + was, [cell(t) for t in rows[:12]], search=False, note=span + ". Satıra tıkla: ikilinin yuvarlanan korelasyonu."),
                     U.table("Piyasa etkisi çıkarılınca en yakınlar", [cols[0], cols[2], cols[4], cols[3]], [cell(t) for t in pure[:12]], search=False, note="Aynı işe ya da aynı ortağa bağlı şirketler burada öne çıkar. Çift işlemi için adaylar: `SPRD`.") if pure else None, w=(4, 3)))
    ps = [x for x in WORLD if x != me and not (k == "IDX" and x == "IDX:XU100" and c.code == "XU100")]
    wd = _load(ps, _span(4.0)[1], ccy)
    wd[me] = _load([me], _span(4.0)[1], ccy)[me]
    q1, q0 = _span(2.0)[1], _span(2.0)[0]
    wr = []
    for s in ps:
        if s not in wd:
            continue
        dd, m = moves({me: wd[me], s: wd[s]}, q1, p2, "W")
        r = st.corr(m[me], m[s]) if len(m) == 2 and len(dd) >= 30 else None
        if r is None:
            continue
        do, mo = moves({me: wd[me], s: wd[s]}, q0, q1, "W")
        lo, hi = reg.corr_ci(r, len(dd))
        sure = lo > 0 or hi < 0
        wr.append({"n": U.cell(_title(s), sym=_short(s)), "r": U.cell(r, "" if sure else "Sıfırdan ayrışmıyor", "" if sure else "mute"), "ci": f"{tr.fmt(lo, 2)} … {tr.fmt(hi, 2)}", "o": st.corr(mo[me], mo[s]) if len(mo) == 2 and len(do) >= 30 else None, "_cmd": f"{me} {s} CORR f=W", "_k": r})
    wr.sort(key=lambda t: -t["_k"])
    for t in wr:
        t.pop("_k")
    wt = U.table("Dünya varlıklarıyla bağ", [U.col("n", "Varlık"), U.col("r", "Korelasyon", "n2"), U.col("ci", "%95 aralık", "str"), U.col("o", "Önceki 2 yıl", "n2")], wr, search=False, empty="En az 30 haftalık ortak geçmiş gerekir", note="Haftalık getiri, son 2 yıl. Faizlerde puan değişimi. Soluk değer sıfırdan ayrışmıyor. Saat farkı yüzünden günlük değil haftalık." + (" TL varlıklar TL, ötekiler kendi para biriminde." if not ccy else ""))
    ft = U.table("En uzak hisseler", [cols[0], cols[2], cols[3]] + was, [cell(t) for t in rows[::-1][:8]], search=False, note="Çeşitlendirme için: bu hisseyle en az birlikte hareket edenler.")
    near = [me] + [t["s"] for t in rows[:9]]
    dd, m = moves({s: (data if s in data else px)[s] for s in near}, p1, p2, f)
    ht = None
    if len(m) > 3:
        ks = list(m)
        cm = corr_matrix([m[s] for s in ks])
        od = reg.order(cm)
        ht = U.heat("En yakınların kendi aralarındaki bağ", [{"v": _short(ks[i]), "n": _title(ks[i]), "sym": ks[i], "cmd": ks[i] + " CORR"} for i in od], [{"v": _short(ks[i]), "n": _title(ks[i]), "sym": ks[i]} for i in od], [[None if i == j or cm[i][j] is None else round(cm[i][j], 2) for j in od] for i in od], "n2", lo=-1, hi=1, scale="div", cmd="{r} {c} CORR")
    out.append(U.row(wt, {"t": "stack", "blocks": [b for b in (ft, ht) if b]}, w=(1, 1)))
    c.src("CNBC, Yahoo" if far else "Borsa İstanbul", end)
    c.src("CNBC, Binance", max(q[0][-1] for x, q in wd.items() if x.split(":")[0] not in LOCAL) if any(x.split(":")[0] not in LOCAL for x in wd) else None)
    return out


# --- SPRD -----------------------------------------------------------------------------------------------------------
ORAN = [("CMD:XAUUSD", "CMD:XAGUSD", "Altın / gümüş"), ("CMD:BRENT", "CMD:WTI", "Brent / WTI"), ("CMD:HG1", "CMD:XAUUSD", "Bakır / altın"), ("IDX:XBANK", "IDX:XU100", "Banka / BIST 100"), ("IDX:XUSIN", "IDX:XU100", "Sınai / BIST 100"), ("IDX:XU030", "IDX:XYUZO", "BIST 30 / BIST 100-30"),
        ("IDX:XHOLD", "IDX:XU100", "Holding / BIST 100"), ("IDX:XU100", "CMD:GRAMALTIN", "BIST 100 / gram altın"), ("IDX:XU100", "FX:USDTRY", "BIST 100 / dolar"), ("W:NDX", "W:SPX", "Nasdaq 100 / S&P 500"), ("CRY:BTCUSD", "CRY:ETHUSD", "Bitcoin / Ethereum"), ("CRY:BTCUSD", "CMD:XAUUSD", "Bitcoin / altın")]


RATE_HINT = "İki faizin farkı için GP ekranına ifade yaz: `TR10Y-TR2Y GP`"
LAG = 10          # birim kök testinde denenecek en çok gecikme; tarama ile ayrıntı aynı p değerini versin diye her yerde aynı


def _tests(la: List[float], lb: List[float]) -> dict:
    """Bir pencerede iki logaritmik fiyatın bağı: oranın ve korunma oranlı makasın birim kök testi, yarı ömür, z."""
    r = [x - y for x, y in zip(la, lb)]
    u, v = reg.adf(r, LAG), reg.coint(la, lb, LAG)
    m, s = st.mean(r), st.std(r) or 1e-12
    out = {"n": len(r), "rp": u and u["p"], "rs": u and u["stat"], "rh": reg.half_life(r), "m": m, "s": s, "z": (r[-1] - m) / s, "corr": st.corr(_diff(la), _diff(lb))}
    if v:
        e = v["res"]
        sd = math.sqrt(math.fsum(x * x for x in e) / (len(e) - 2)) or 1e-12
        out.update(k=v["k"], a=v["a"], cp=v["p"], cs=v["stat"], crit=v["crit"], ch=reg.half_life(e), cz=e[-1] / sd, csd=sd, r2=v["r2"])
    return out


def _diff(v: Sequence[float]) -> List[float]:
    return [b - a for a, b in zip(v, v[1:])]


def _xu_on(d: int) -> set:
    """O gün BIST 100'de olan hisseler."""
    x = mdb.val("SELECT MIN(d) FROM bist WHERE d>=?", d)
    return set(mdb.col("SELECT i.code FROM bist b JOIN inst i ON i.id=b.inst WHERE b.d=? AND instr(substr(b.flags,1,instr(b.flags||'|','|')-1),'H')>0", x)) if x else set()


def _whole(v: Optional[Sequence[Optional[float]]], a: int, b: int) -> Optional[List[float]]:
    """[a, b) aralığının logaritmik fiyatı. Başı, sonu ya da 5 günden çoğu eksikse None; tek tük boşluk önceki kapanışla dolar."""
    q = list(v[a:b]) if v and a >= 0 else []
    if len(q) < b - a or not q or not q[0] or not q[-1] or sum(1 for z in q if not z) > 5:
        return None
    return [math.log(z) for z in ta._fill(q)[0]]


def _pairs_at(T: Dict[str, list], end: int, codes: Sequence[str], sec: Dict[str, str], n: int = 500) -> Tuple[List[dict], int]:
    """end sırasındaki günde, son n güne bakarak aynı sektördeki çiftler: iki yönde de eşbütünleşik olanlar ve denenen çift sayısı."""
    L = {}
    for x in codes:
        q = _whole(T.get(x), end - n + 1, end + 1) if sec.get(x) else None
        if q:
            L[x] = q
    out, tried = [], 0
    ks = sorted(L)
    for i, a in enumerate(ks):
        for b in ks[i + 1:]:
            if sec[a] != sec[b]:
                continue
            tried += 1
            u = reg.coint(L[a], L[b], LAG)
            if not u or u["p"] > 0.1 or not 0.3 < u["k"] < 3:
                continue
            v = reg.coint(L[b], L[a], LAG)
            p = max(u["p"], v["p"]) if v else 1
            h = reg.half_life(u["res"])
            if p > 0.1 or not h or not 2 <= h <= 90:
                continue
            sd = math.sqrt(math.fsum(x * x for x in u["res"]) / (n - 2))
            out.append({"a": a, "b": b, "sec": sec[a], "p": p, "k": u["k"], "c": u["a"], "sd": sd, "z": u["res"][-1] / sd, "h": h, "corr": st.corr(_diff(L[a]), _diff(L[b]))})
    return out, tried


def _pair_scan() -> dict:
    """Bugünkü çiftler ve bir yıl önceki eleğin sonrası. Geçmiş sınavda o günkü BIST 100 üyeleri kullanılır; ortalama, sapma ve korunma oranı seçim gününde sabitlenir."""
    days = bars.hist("IDX:XU100", fresh=False)["d"][-760:]
    sn = market.snap()[1]
    sec = {k: v.get("sector") for k, v in sn.items() if v.get("sector")}
    end = len(days) - 1
    t = end - 250
    liq = sorted(k for k in (members("XU100") or ()) if ((sn.get(k) or {}).get("val20") or 0) >= 5e7)
    old = sorted(_xu_on(days[t])) if t >= 500 else []
    T = {}
    for x in set(liq) | set(old):
        m = dict(zip(*_closes("EQ:" + x, days[0])))
        T[x] = [m.get(d) for d in days]
    now, tried = _pairs_at(T, end, liq, sec)
    out = {"d": days[end], "pairs": now, "tried": tried, "codes": len(liq), "past": None}
    if old:
        was, tr0 = _pairs_at(T, t, old, sec)
        cost = float(settings.get("commission_bps") or 0) / 1e4
        res = []
        for q in was:
            if q["p"] > 0.05:
                continue
            a, b = ta._fill(T[q["a"]][t:])[0], ta._fill(T[q["b"]][t:])[0]
            z = [(math.log(x) - q["c"] - q["k"] * math.log(y)) / q["sd"] for x, y in zip(a, b)]
            run = reg.pair_run(a, b, [q["k"]] * len(a), z, 2.0, 0.5, cost)
            res.append({"a": q["a"], "b": q["b"], "r": (run["eq"][-1] - 1) * 100, "n": len(run["trades"])})
        out["past"] = {"d": days[t], "tried": tr0, "res": res}
    return out


def _peers_of(code: str) -> dict:
    """Bir hisse için eş adayları: aynı sektörün likit hisseleri ve BIST 100'de onunla en çok birlikte hareket eden sekiz hisse.
    Son 500 gün; geçmişi daha kısa olan hissede en az 250 gün."""
    P = market.panel(520)
    sn = market.snap()[1]
    end = len(P.days)
    v = P.T.get(code) or []
    n = min(500, end - next((i for i, x in enumerate(v) if x), end))
    la = _whole(v, end - n, end) if n >= 250 else None
    if not la:
        return {"n": n, "rows": []}
    sec, xu = (sn.get(code) or {}).get("sector"), members("XU100") or set()
    q = {x: _whole(P.T.get(x), end - n, end) for x, s in sn.items() if x != code and (x in xu or s.get("sector") == sec) and (s.get("val20") or 0) >= 2e7}
    return {"n": n, "rows": _tested(la, q, sn, sec, "val20", xu)}


def _tested(la: List[float], q: Dict[str, Optional[List[float]]], sn: Dict[str, dict], sec: Optional[str], size: str, big) -> List[dict]:
    """Adaylar ve makas testleri: aynı sektörün en büyük 15'i, sonra big içinden onunla en çok birlikte hareket eden sekizi."""
    da = _diff(la)
    r = {x: st.corr(da, _diff(v)) or 0 for x, v in q.items() if v}
    same = sorted((x for x in r if sn[x].get("sector") == sec), key=lambda x: -(sn[x].get(size) or 0))[:15]
    near = sorted((x for x in r if x not in same and x in big), key=lambda x: -r[x])[:8]
    out = []
    for x in same + near:
        t = _tests(la, q[x])
        out.append({"b": x, "sec": sn[x].get("sector"), **{k: t.get(k) for k in ("cp", "rp", "z", "k", "ch", "rh", "corr")}, "dev": (math.exp(t["z"] * t["s"]) - 1) * 100})
    return out


def _peers_abroad(r: dict) -> dict:
    """Yabancı hissede eş adayları, elde olan son bir yıldan: borsasında aynı sektörün en değerli 15 şirketi ve ilk 100'den onunla en çok birlikte hareket eden sekizi."""
    b = borsa.of(r)
    sn, G = yurtdisi.snap(b.id)[1], yurtdisi.grid(b.id)
    v, end = G.C.get(r["id"]) or [], len(G.days)
    n = min(250, end - next((i for i, x in enumerate(v) if x), end))
    la = _whole(v, end - n, end) if n >= 200 else None
    if not la:
        return {"n": n, "rows": []}
    top, sec = [x for x in _biggest(sn, len(sn)) if x != r["code"]], (sn.get(r["code"]) or {}).get("sector")
    want = set(top[:100]) | set([x for x in top if sec and sn[x].get("sector") == sec][:40])
    q = {code: _whole(G.C.get(i), end - n, end) for i, code in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *yurtdisi._grp(b.id)) if code in want}
    return {"n": n, "rows": _tested(la, q, sn, sec, "mcap_s", set(top[:100]))}


@fn("SPRD", "Makas", "Analiz", opt=PRICED, alias=("MAKAS", "PAIR", "ORAN"), topics=("eod", "snap"), refresh=1800, ex="GARAN/AKBNK SPRD",
    desc="İki varlığın oranı ya da korunma oranlı makası: ortalamadan sapma, eşbütünleşme, yarı ömür ve komisyonlu geçmiş testi; sembolsüz: aynı sektörde makası açılmış çiftler")
def makas(c):
    """A / B oranı ya da ln A − k·ln B. Fiyatlar temettü dahil düzeltilmiştir; bir yıldan kısa geçmişle açılan yabancı hissede temettü, uzun geçmişle birlikte iner."""
    xs = [c.sym] if c.sym else []
    for a in _words_of(c):
        for x in a.split("/") if a.count("/") == 1 else [a]:
            z = inst.resolve(x, PRICED)["sym"]
            if z not in xs:
                xs.append(z)
    xs += [""] * (2 - len(xs))
    A = c.text("x", "A", _short(xs[0]), "sym", w=90)
    B = c.text("y", "B", _short(xs[1]), "sym", w=90)
    if B and not A:
        A, B = B, ""
    if A and B:
        c.r, c.rest = None, None
        k = lambda t: next((s for s in xs if s and _short(s) == t), None) or inst.resolve(t, PRICED)["sym"]
        return _spread(c, k(A), k(B))
    if A:
        c.r = inst.resolve(A, PRICED)
        c.sym, c.code = c.r["sym"], c.r["code"]
        return _candidates(c)
    return _spread_scan(c)


def _ratios(xs: Sequence[Tuple[str, str, str]]) -> dict:
    """Oranların bugünkü yeri: (A, B, ad) üçlülerinden tablo."""
    rows = []
    data = _load(sorted({x for a, b, _ in xs for x in (a, b)}), ago(years=5), adj="all")
    for a, b, n in xs:
        if a not in data or b not in data:
            continue
        m = dict(zip(*data[b]))
        q = [(x, y / m[x]) for x, y in zip(*data[a]) if m.get(x) and m[x] > 0]
        if len(q) < 260:
            continue
        v = [y for _, y in q]
        lv = [math.log(y) for y in v[-500:]]
        i = bisect_right([x for x, _ in q], ago(years=1)) - 1
        rows.append({"n": n, "v": v[-1], "y1": (v[-1] / v[i] - 1) * 100 if i >= 0 else None, "z": (lv[-1] - st.mean(lv)) / (st.std(lv) or 1), "p": st.rank_pct(v[-1], v), "s": [round(y, 6) for y in v[-250::5]], "f": tr.month(q[0][0] // 100), "_d": 1 if v[-1] >= 100 else 2 if v[-1] >= 10 else 3 if v[-1] >= .1 else 5, "_cmd": f"{a}/{b} SPRD"})
    return U.table("Sık izlenen oranlar", [U.col("n", "Oran"), U.col("v", "Şimdi", "px"), U.col("y1", "1 yıl", "pct"), U.col("z", "z, 2 yıl", "n1", tip="Son 500 günün ortalamasından uzaklık, standart sapma"), U.col("p", "Yüzdelik", "bar", dec=0, tip="Son beş yıldaki yeri; geçmiş daha kısaysa elde olan kadarı"), U.col("f", "Geçmiş"), U.col("s", "Seyir", "spark", tip="Son bir yıl")], rows, nosort=True, search=False, note="Oran artıyorsa ilk yazılan görece değerleniyor. Seriler kendi para biriminde. Satıra tıkla: ayrıntı ve geçmiş testi.")


def _candidates(c) -> list:
    if c.r["kind"] == "RT":
        raise UserError("Faizlerde oran anlamlı değil", hint=RATE_HINT)
    if c.r["kind"] in inst.FOREIGN:
        return _abroad_pairs(c)
    if c.r["kind"] != "EQ":
        xs = [(a, b) for a, b, _ in ORAN if c.sym in (a, b)]
        xs += [(c.sym, x) for x in ("IDX:XU100", "FX:USDTRY", "CMD:GRAMALTIN", "CMD:XAUUSD", "W:SPX", "CMD:BRENT", "CRY:BTCUSD") if x != c.sym and not any({c.sym, x} == {a, b} for a, b in xs)]
        t = _ratios([(a, b, f"{_title(a)} / {_title(b)}") for a, b in xs])
        if not t["rows"]:
            raise NoData(f"{c.code} için en az bir yıllık fiyat geçmişi yok")
        c.src("Hesaplandı", None)
        return [U.note(f"İkinci sembolü yazarsan (`{c.code} SPRD {'USDTRY' if c.code == 'XU100' else 'XU100'}`) oranın geçmişi, bantları ve geçmiş testi açılır. Aşağıda hazır karşılaştırmalar var."), t]
    d = market.panel(520).days[-1]
    c.src("Borsa İstanbul", d)
    v = _kept(f"makas:es:{c.code}", d, lambda: _peers_of(c.code))
    rs, n = v["rows"], v["n"]
    if not rs:
        h = bars.hist(c.sym, fresh=False)["d"]
        if h and h[-1] < ago(days=15):
            raise NoData(f"{c.code} {tr.day(h[-1])} gününden sonra işlem görmedi", "Eş önerisi yalnız işlem gören hisseler için yapılır.")
        raise NoData(f"{c.code} için eş önerisi yapılamıyor", f"En az 250 günlük kesintisiz geçmiş gerekir; son iki yılda {n if n < 520 else 0} gün var. İkinci sembolü kendin yazabilirsin: `{c.code}/XU100 SPRD`")
    return _pair_table(c, rs, n, "aynı sektörün likit hisseleri ve BIST 100'de onunla en çok birlikte hareket edenler", name)


def _abroad_pairs(c) -> list:
    """SPRD, tek yabancı hisse: kendi borsasından eş adayları, sonra endekse ve altına oranı."""
    b = borsa.of(c.r)
    d, n = mdb.tuples("SELECT MAX(d),COUNT(*) FROM wsnap WHERE m=?", b.id)[0]
    v = _kept(f"makas:es:{c.sym}", d, lambda: _peers_abroad(c.r), rev=n) if n else {"n": 0, "rows": []}
    out = []
    if v["rows"]:
        c.src("CNBC, Yahoo", d)
        sn = yurtdisi.snap(b.id)[1]
        out += _pair_table(c, v["rows"], v["n"], f"{b.country} borsasında aynı sektörün en değerli şirketleri ve ilk 100'den onunla en çok birlikte hareket edenler", lambda x: sn.get(x, {}).get("name") or x)
    own = _own_bench(c.r)
    incoming(c)
    t = _ratios([(c.sym, x, f"{c.code} / {_title(x)}") for x in dict.fromkeys([own if own.startswith("W:") else "", "W:SPX", "CMD:XAUUSD"]) if x])
    if t["rows"]:
        out.append(dict(t, title="Endekse ve altına oranı"))
    if not out:
        raise NoData(f"{c.code} için en az bir yıllık fiyat geçmişi yok", "Uzun geçmiş ilk açılışta kaynaktan iner; birazdan yeniden dene.")
    return out if v["rows"] else [U.note(f"{b.country} hisselerinin bir yıllık kapanışları daha inmediği ya da {c.code} yeni olduğu için eş önerisi yok. İkinci sembolü kendin yazabilirsin: `{c.code}/{_short(own) if own.startswith('W:') else 'SPX'} SPRD`.")] + out


def _pair_table(c, rs: List[dict], n: int, who: str, nm: Callable[[str], str]) -> list:
    """Tek hissenin eş adayları, makasın ortalamaya döndüğüne kanıtı güçlü olan önce."""
    far = c.r["kind"] in inst.FOREIGN
    go = lambda x: f"{c.sym}/{c.r['kind']}:{x} SPRD" if far else f"{c.code}/{x} SPRD"
    fit = lambda x: 0.3 < (x["k"] or 0) < 3
    p_ = lambda x: min(x["rp"] if x["rp"] is not None else 1, x["cp"] if x["cp"] is not None and fit(x) else 1)
    rs.sort(key=p_)
    good = [x for x in rs if p_(x) < .05]
    own = sum(1 for x in rs if (x["cp"] or 1) < .05 and not fit(x))
    say = f"{c.code} için {len(rs)} aday, son {n} işlem günü: {who}. "
    say += f"Makasın ortalamaya döndüğüne dair kanıt olanlar: {', '.join(x['b'] for x in good)}. " if good else "Hiçbirinde makasın ortalamaya döndüğüne dair belirgin kanıt yok: açık makas kapanmayabilir. "
    say += f"{len(rs)} aday denenince bir iki tanesi rastlantıyla da küçük p verir."
    if own > len(rs) / 3:
        say += f" Eşbütünleşme sütunundaki küçük ama soluk p değerlerinde korunma oranı 0,3–3 dışında: bir bağı değil, {c.code} fiyatının kendisinin bu dönemde yatay bir bantta kaldığını gösterirler."
    rows = [{"b": U.link(x["b"], f"{c.r['kind']}:{x['b']}") if far else x["b"], "name": nm(x["b"]), "sec": x["sec"], "corr": x["corr"], "dev": x["dev"], "z": x["z"], "rp": U.cell(x["rp"], c="" if (x["rp"] or 1) < .05 else "mute"), "cp": U.cell(x["cp"], c="" if fit(x) and (x["cp"] or 1) < .05 else "mute"), "k": x["k"], "h": x["rh"] if x["rh"] and x["rh"] <= 250 else None, "_cmd": go(x["b"])} for x in rs]
    return [U.note(say),
            U.table("Eş adayları", [U.col("b", "Kod", "sym"), U.col("name", "Ad"), U.col("sec", "Sektör"), U.col("corr", "Korelasyon", "n2"), U.col("dev", "Oranın sapması", "pct", tip=f"{c.code} ÷ hisse oranının dönem ortalamasından uzaklığı; artı: {c.code} görece pahalı"), U.col("z", "z", "n1", tip="Oranın sapması, standart sapma olarak"), U.col("rp", "Oran p", "n3", tip="0,05'in altı: oranın ortalamasına döndüğüne dair kanıt"), U.col("cp", "Eşbütünleşme p", "n3", tip="0,05'in altı: korunma oranlı makasın ortalamaya döndüğüne dair kanıt"), U.col("k", "Korunma oranı", "n2", tip=f"1 {'birim' if far else 'TL'} {c.code} için kaç {'birim' if far else 'TL'} öteki hisse. 0,3–3 dışındaysa gerçek bir çift sayılmaz"), U.col("h", "Yarı ömür, gün", "n0", tip="Oranın sapmasının yarısının kapanması için geçen ortalama süre")], rows, note="Yarı ömür boşsa oran ortalamasına dönmüyor ya da 250 günden yavaş dönüyor. Satıra tıkla: oran, z-skoru ve geçmiş testi.")]


def _spread_scan(c) -> list:
    pm = float(c.opt("pm", "En çok p", [("0.01", "0,01"), ("0.05", "0,05"), ("0.1", "0,10")], "0.05", tip="Eşbütünleşme testinin p değeri: iki fiyatın arasındaki makasın ortalamasına döndüğüne dair kanıt. Küçüldükçe kanıt güçlenir"))
    zm = float(c.opt("zm", "En az |z|", [("0", "Hepsi"), ("1", "1"), ("1.5", "1,5"), ("2", "2")], "1", tip="Makas ortalamasından en az bu kadar standart sapma uzakta olsun"))
    last = surum.last()
    d = _kept("makas:tarama", last, _pair_scan, wait=False) if last else None
    out = []
    if not last:
        out.append(U.note("Hisse fiyatları henüz yüklenmedi; çift taraması ilk yüklemeden sonra çalışır."))
    elif d is None:
        out.append(U.note("Aynı sektördeki BIST 100 çiftleri taranıyor; ilk hesap birkaç saniye sürer, bitince ekran yenilenir."))
    else:
        c.src("Borsa İstanbul", d["d"])
        ok = [x for x in d["pairs"] if x["p"] <= pm]
        xs = sorted((x for x in ok if abs(x["z"]) >= zm), key=lambda x: -abs(x["z"]))
        past = d.get("past")
        res = past["res"] if past else []
        av = st.mean([x["r"] for x in res]) if res else None
        out.append(U.tiles([("Denenen çift", d["tried"], "int", f"{d['codes']} likit üye", "str", "Aynı sektörden, iki yıllık kesintisiz geçmişi olan BIST 100 üyeleri; günlük ortalama işlem en az 50 mn TL"), ("Eşbütünleşik", len(ok), "int", f"rastlantıyla en çok {tr.fmt(d['tried'] * pm, 0)} beklenir", "str", f"Ayrı ayrı dalgalansa da aralarındaki makas ortalamasına dönen çiftler: test iki yönde de p ≤ {tr.fmt(pm, 2)} veriyor"),
                            ("Makası açık", sum(1 for x in ok if abs(x["z"]) >= 2), "int", "|z| ≥ 2", "str", "Makası iki yıllık ortalamasından en az iki standart sapma uzakta olanlar"), ("Geçen yılın eleği", av, "pct", f"{len(res)} çift, kazanan {sum(1 for x in res if x['r'] > 0)}", "str", "Bir yıl önce aynı ölçütle (p ≤ 0,05) seçilen çiftlerin sonraki bir yıldaki ortalama net getirisi, brüt pozisyona göre") if past else None]))
        out.append(U.note(f"{d['tried']} çift denendiği için bir kısmı yalnız rastlantıyla eşbütünleşik görünür: listede {len(ok)} çift varken rastlantı beklentisi en çok {tr.fmt(d['tried'] * pm, 0)}. " + (f"Gerçeklik denetimi: {tr.day(past['d'])} gününde aynı elekten geçen {len(res)} çiftin sonraki bir yılı ortalama {tr.pct(av, 1, True)} getirdi, {sum(1 for x in res if x['r'] > 0)} tanesi kazandı" + (f", {sum(1 for x in res if not x['n'])} tanesinde hiç işlem doğmadı." if any(not x['n'] for x in res) else ".") + (" Örnek çok küçük; tek başına kanıt sayılmaz." if len(res) < 20 else "") if res else "Bir yıl önce bu elekten geçen çift yok.")))
        main = (U.table("Makası açılmış çiftler", [U.col("p", "Çift"), U.col("sec", "Sektör"), U.col("z", "z", "n1", tip="Makasın iki yıllık ortalamasından uzaklığı, standart sapma"), U.col("w", "Görece pahalı → ucuz"), U.col("pv", "p", "n3", tip="Eşbütünleşme testi, iki yönden büyük olanı"), U.col("h", "Yarı ömür", "n0", tip="Sapmanın yarısının kapanması için geçen ortalama işlem günü"), U.col("k", "Korunma", "n2", tip="1 TL A için kaç TL B"), U.col("corr", "Korel.", "n2", tip="Günlük getirilerin korelasyonu"), U.col("g", "Kapanırsa", "pct", tip="Makas ortalamaya dönerse iki bacaklı pozisyonun brüt getirisi, komisyonsuz")],
                           [{"p": f"{x['a']} / {x['b']}", "sec": x["sec"], "z": x["z"], "w": f"{x['a']} → {x['b']}" if x["z"] > 0 else f"{x['b']} → {x['a']}", "pv": x["p"], "h": x["h"], "k": x["k"], "corr": x["corr"], "g": (math.exp(abs(x["z"]) * x["sd"]) - 1) * 100 / (1 + x["k"]), "_cmd": f"{x['a']}/{x['b']} SPRD"} for x in xs], empty="Bu ölçütlerle çift yok", limit=40, note="Son 500 işlem günü, temettü dahil logaritmik fiyat. Satıra tıkla: ayrıntı ve komisyonlu geçmiş testi."))
        side = None
        if res:
            side = (U.table("Geçen yılın eleği sonra ne yaptı?", [U.col("p", "Çift"), U.col("n", "İşlem", "int"), U.col("r", "Bir yıl, net", "pct")], [{"p": f"{x['a']} / {x['b']}", "n": x["n"], "r": x["r"] if x["n"] else None, "_cmd": f"{x['a']}/{x['b']} SPRD"} for x in sorted(res, key=lambda q: -q["r"])], limit=12, search=False, note=f"{tr.day(past['d'])} gününde o günkü BIST 100 üyelerinden seçildi; giriş |z| ≥ 2, çıkış 0,5; ortalama ve korunma oranı o gün sabitlendi; komisyon dahil."))
        out.append(U.row(main, side, w=(3, 1)) if side else main)
    out.append(_ratios(ORAN))
    return out


def _spread(c, a: str, b: str) -> list:
    if a == b:
        raise UserError("İki farklı sembol yaz", hint="Örnek: `GARAN/AKBNK SPRD`")
    if "RT" in (a.split(":")[0], b.split(":")[0]):
        raise UserError("Faizlerde oran anlamlı değil", hint=RATE_HINT)
    m = c.opt("m", "Yöntem", [("o", "Oran A/B"), ("k", "Korunma oranlı")], "o", tip="Korunma oranlı: B, geçmişte A'ya ne kadar eşlik ettiyse o ağırlıkla sayılır")
    w = float(c.opt("w", "Dönem", WIN, "2"))
    n = int(c.opt("n", "z penceresi", [("60", "60 gün"), ("120", "120 gün"), ("250", "250 gün")], "120", tip="z-skoru, makasın son kaç günün ortalamasına göre ölçüleceği"))
    ccy = c.opt("ccy", "Para birimi", MONEY, "")
    hi, lo = c.num("zi", "Giriş z", 2.0, 0.5, 5, w=60, tip="Geçmiş testi: makas ortalamasından kaç standart sapma açılınca işleme girilmiş sayılsın"), c.num("zo", "Çıkış z", 0.5, 0, 3, w=60, tip="Geçmiş testi: makas ortalamaya ne kadar yaklaşınca çıkılmış sayılsın")
    if lo >= hi:
        raise UserError("Çıkış z, giriş z'den küçük olmalı")
    na, nb = _short(a), _short(b)
    c.sub = f"{na} / {nb}"
    late = kiyas.late(a, b)
    days, (pa, pb), miss = _grid([a, b], ago(years=11), "all", ccy)
    incoming(c, a, b)
    if miss:
        raise NoData(f"{_short(miss[0])} için fiyat geçmişi yok")
    if len(days) < 120:
        raise NoData("İki serinin ortak geçmişi çok kısa", f"Ortak gün: {len(days)}; en az 120 gerekir.")
    c.src(_src((a, b)), days[-1])
    ended = _ended(c, days[-1], f"{na}/{nb}")
    start = lambda y: tr.ymd(st.add_months(tr.to_date(days[-1]) if ended else cal.date(), -round(y * 12)))
    la, lb = [math.log(x) for x in pa], [math.log(x) for x in pb]
    i0 = min(bisect_right(days, start(w) - 1), len(days) - 100)
    T = _tests(la[i0:], lb[i0:])
    per = f"{tr.day(days[i0])} – {tr.day(days[-1])}"
    eg = m == "k"
    k = T.get("k") if eg else 1.0
    if eg and (k is None or k <= 0):
        raise NoData("Bu dönemde korunma oranı eksi ya da hesaplanamadı", "İki varlık ters yönde hareket etmiş; Oran yöntemini kullan ya da dönemi değiştir.")
    # yuvarlanan z: her gün yalnız o güne kadarki veriyle
    if eg:
        ks, er, sd = reg.rolling_fit(la, lb, n)
        z = [None if x is None or not s else x / s for x, s in zip(er, sd)]
        sp = [x - T["a"] - k * y for x, y in zip(la, lb)]
        mu, sg, zz, p, hl = 0.0, T["csd"], T["cz"], T["cp"], T["ch"]
    else:
        ks = [1.0] * len(la)
        sp = [x - y for x, y in zip(la, lb)]
        z = reg.zscore(sp, n)
        mu, sg, zz, p, hl = T["m"], T["s"], T["z"], T["rp"], T["rh"]
    dev = (math.exp(sp[-1] - mu) - 1) * 100
    good = p is not None and p < 0.05
    cost = float(settings.get("commission_bps") or 0) / 1e4
    run = reg.pair_run(pa, pb, ks, z, hi, lo, cost)
    j0 = next((i for i, v in enumerate(z) if v is not None), 0)
    yrs = max(0.1, (tr.to_date(days[-1]) - tr.to_date(days[j0])).days / 365.25)
    ann = lambda e: ((e[-1] / e[j0]) ** (1 / yrs) - 1) * 100 if e[-1] > 0 else -100.0
    done = run["trades"]
    win = sum(1 for t in done if t[3] > 0)
    q = [y / x - 1 for x, y in zip(run["eq"][j0:], run["eq"][j0 + 1:]) if x > 0]
    vol = (st.std(q) or 0) * math.sqrt(st.DAYS) * 100
    dd = min(st.drawdown(run["eq"][j0:]) or [0])
    bust = next((days[i] for i in range(j0, len(days)) if run["eq"][i] <= 0), None)          # satılan bacağın zararı bütün sermayeyi götürdü; ondan sonra işlem yok
    rich, poor = (na, nb) if dev > 0 else (nb, na)
    out = [U.tiles([("Oran", pa[-1] / pb[-1], "n2" if pa[-1] / pb[-1] >= 10 else "n4", f"{'makas ' if eg else ''}ortalamadan {tr.pct(dev, 1, True)}", "str", f"{na} ÷ {nb}, son kapanış"), ("z-skoru", zz, "n2", f"son {n} güne göre {tr.fmt(z[-1], 2)}" if z[-1] is not None else None, "str", f"{per} ortalamasından uzaklık, standart sapma olarak"),
                    ("Ortalamaya dönüş", p, "n3", "kanıt var (p < 0,05)" if good else "kanıt zayıf (p ≥ 0,05)", "str", "Birim kök testinin p değeri: küçükse makasın ortalamasına döndüğü söylenebilir"), ("Yarı ömür", hl, "days", None, "str", "Sapmanın yarısının kapanması için geçen ortalama süre, işlem günü"),
                    ("Korelasyon", T["corr"], "n2", "günlük getiri", "str", "", f"{a} {b} CORR"), ("Geçmiş testi, yıllık", ann(run["eq"]), "pct", f"{tr.day(bust)} gününde para bitti" if bust else f"{len(done)} işlem, {win} kazanan", "str", "Makas açılınca girip kapanınca çıkan kuralın yıllık net getirisi: brüt pozisyona göre, komisyon dahil. " + PAST)])]
    say = f"{na}/{nb} " + ("korunma oranlı makası" if eg else "oranı") + f" {per} ortalamasının %{tr.fmt(abs(dev), 1)} {'üstünde' if dev > 0 else 'altında'} (z {tr.fmt(zz, 1, True)}): {rich} görece pahalı, {poor} görece ucuz. "
    say += (f"Birim kök testi ortalamaya dönüşü destekliyor (p {tr.fmt(p, 3)}); sapmanın yarısı ortalama {tr.fmt(hl, 0)} günde kapanmış. " if good and hl else f"Ortalamaya dönüş için istatistik kanıt yok (p {tr.fmt(p, 2)}): açık makas daha da açılabilir. ")
    if eg and not 0.3 < k < 3:
        say += f"Korunma oranı {tr.fmt(k, 2)}: seriler birbirini taşımıyor, bu gerçek bir çift değil. "
    mon = [None if expr.is_expr(s) else "TRY" if s.split(":")[0] in LOCAL else (inst.get(s) or {}).get("ccy") for s in (a, b)]
    if None not in mon and mon[0] != mon[1] and not ccy:
        say += "İki seri farklı para biriminde; oran kur hareketini de içerir. "
    if late:
        say += "Kapanış saatleri farklı olduğu için günlük makasın bir kısmı saat farkından gelir. "
    out.append(U.note(say.strip()))
    # oran ve bantlar
    j = max(0, i0 - (len(days) - i0))
    if eg:
        ys = [round(x * 100, 2) for x in sp[j:]]
        rf_, f_, dc = [(0, "ortalama")] + [(s * sg * 100, f"{s:+d}σ".replace("-", "−")) for s in (-2, -1, 1, 2)], "pct", None
        ttl = f"Makas: ln {na} − {tr.fmt(k, 2)} × ln {nb}, ortalamadan %"
    else:
        ys = [round(x / y, 6) for x, y in zip(pa[j:], pb[j:])]
        rf_, f_ = [(math.exp(mu), "ortalama")] + [(math.exp(mu + s * sg), f"{s:+d}σ".replace("-", "−")) for s in (-2, -1, 1, 2)], "n2"
        dc, ttl = 2 if ys[-1] >= 10 else 3 if ys[-1] >= 1 else 4, f"Oran: {na} ÷ {nb}"
    g1 = U.line(ttl, [U.series(f"{na}/{nb}", *U.thin(days[j:], ys, 900), color=1)], f=f_, h=300, refs=rf_, note=f"Çizgiler {per} ortalaması ve ±1, ±2 standart sapma. Daha eski günler karşılaştırma içindir.", **({"dec": dc} if dc else {}))
    pxa, pxb = pa[-1], pb[-1]
    kv = [("Son fiyatlar", f"{tr.fmt(pxa, 2)} / {tr.fmt(pxb, 2)}", "str"), ("Dönem ortalaması", math.exp(T["m"]), "n4", "Oranın geometrik ortalaması"), ("Oranın testi: p", T["rp"], "n3", f"Oranın ADF istatistiği {tr.fmt(T['rs'], 2)}" if T["rs"] is not None else ""),
          ("Eşbütünleşme: p", T.get("cp"), "n3", f"Engle–Granger istatistiği {tr.fmt(T['cs'], 2)}; %5 sınırı {tr.fmt(T['crit'][1], 2)} (MacKinnon)" if T.get("cs") is not None else ""), ("Korunma oranı k", T.get("k"), "n2", f"ln {na} = a + k · ln {nb}. 1 birim {na} için k birim {nb}, aynı parayla"),
          (f"100 {na} için {nb}", 100 * pxa * k / pxb if (ccy or mon[0] == mon[1]) and all(x.split(":")[0] in ("EQ", "ETF") + inst.FOREIGN for x in (a, b)) else None, "n0", "Seçili yönteme göre karşı bacağın adedi; yalnız iki pay için"), ("Yarı ömür, oran", T["rh"], "days", "Oranın sapmasının yarısının kapanması için geçen ortalama süre, işlem günü"), ("Yarı ömür, makas", T.get("ch"), "days", "Korunma oranlı makasın sapması için aynı süre"), ("Makas kapanırsa", (math.exp(abs(sp[-1] - mu)) - 1) * 100 / (1 + k), "pct", "İki bacaklı pozisyonun brüt getirisi, komisyonsuz"), ("Olağan günlük oynama", (st.std(_diff(sp[i0:])) or 0) * 100, "pc", "Makasın günlük değişiminin standart sapması")]
    sn = market.snap()[1]
    for s in (a, b):
        if s.startswith("EQ:"):
            x = sn.get(s[3:]) or {}
            fut = mdb.val("SELECT 1 FROM viop WHERE d=(SELECT MAX(d) FROM viop) AND und=? AND typ='F' LIMIT 1", s[3:])
            v = x.get("ss20")
            kv.append((f"{s[3:]} açığa satış payı", v or "yok", "pc" if v else "str", ("Son 20 günde açığa satış ÷ işlem tutarı. " if v else "Son 20 günde açığa satış görülmedi. ") + ("VİOP vadelisi var: satış bacağı vadeliyle de kurulabilir" if fut else "VİOP vadelisi de yok: satış bacağı kurulamayabilir" if not v else "VİOP vadelisi yok"), "" if v or fut else "warn"))
    tb = []
    for wv, l in WIN:
        i1 = bisect_right(days, start(float(wv)) - 1)
        if len(days) - i1 < 100 or i1 == 0 and float(wv) > 1:
            tb.append({"w": l})
            continue
        t = T if i1 == i0 else _tests(la[i1:], lb[i1:])
        tb.append({"w": l, "z": t["z"], "rp": t["rp"], "cp": t.get("cp"), "k": t.get("k"), "h": t["rh"], "corr": t["corr"], "_s": "hl" if float(wv) == w else ""})
    wt = U.table("Döneme göre", [U.col("w", "Dönem"), U.col("z", "z", "n1", tip="Oranın dönem ortalamasından uzaklığı, standart sapma"), U.col("rp", "Oran p", "n3", tip="Oranın ortalamasına döndüğünün testi: 0,05'in altı kanıt sayılır"), U.col("cp", "Eşb. p", "n3", tip="Eşbütünleşme: korunma oranlı makasın ortalamasına döndüğünün testi; 0,05'in altı kanıt sayılır"), U.col("k", "k", "n2", tip="Korunma oranı"), U.col("h", "Yarı ömür", "n0", tip="Oranın sapmasının yarısının kapanması için geçen ortalama işlem günü"), U.col("corr", "Korel.", "n2", tip="Günlük getirilerin korelasyonu")], tb, nosort=True, search=False, note="Sonuç dönemden döneme değişiyorsa ilişki kalıcı değildir. 6 aylık pencerede testin gücü düşüktür.")
    out.append(U.row(g1, {"t": "stack", "blocks": [U.kv("Makasın özeti", kv, cols=2), wt]}, w=(3, 2)))
    # z ve işlemler
    mk = []
    for u, v, side, r, op in done:
        mk.append((days[u], f"{na} alındı, {nb} satıldı" if side > 0 else f"{na} satıldı, {nb} alındı", "up" if side > 0 else "down"))
    z0 = max(0, len(days) - 1250)
    out.append(U.line(f"z-skoru, son {n} güne göre", [U.series("z", *U.thin(days[z0:], [v if v is None else round(v, 3) for v in z[z0:]], 1200), color=1)], f="n2", h=220, range=1096, refs=[(hi, "giriş"), (-hi, "giriş")], marks=[x for x in mk if x[0] >= days[z0]][-40:], zero=True, note=f"Her gün yalnız o güne kadarki veriyle hesaplanır. Dikey çizgiler geçmiş testinin girişleridir: kırmızıda {na} satılıp {nb} alınmış, yeşilde tersi."))
    sw = reg.switch_run(pa[j0:], pb[j0:], z[j0:], 1.0, cost)
    D = days[j0:]
    eq = [round(x / run["eq"][j0] * 100, 2) for x in run["eq"][j0:]]
    g3 = U.line("Geçmiş testi: 100'ün gelişimi", [U.series("İki bacaklı işlem", *U.thin(D, eq, 700), color=1)], f="n1", h=240, zero=False, note=(f"{tr.day(bust)} gününde para bitti: açığa satılan taraf yükseldi ve zarar bütün sermayeyi götürdü. Sonrasında işlem yok. " if bust else "") + f"Kural: |z| ≥ {tr.fmt(hi, 1)} olunca ertesi kapanışta girilir, {tr.fmt(lo, 1)} kalınca çıkılır. Komisyon bacak başına {tr.fmt(cost * 1e4, 0)} baz puan. Ödünç pay ücreti, fiyat kayması ve teminat faizi dahil değil.")
    ow, oh = ann([1.0] * j0 + sw["eq"]) if j0 else ann(sw["eq"]), ann([1.0] * j0 + sw["hold"]) if j0 else ann(sw["hold"])
    s3 = [("Dönem", f"{tr.day(D[0])} – {tr.day(D[-1])}", "str"), ("Yıllık net getiri", ann(run["eq"]), "pct", "Brüt pozisyona göre; nakitteki günler sıfır getirili sayılır"), ("Paranın bittiği gün", bust, "date", "Açığa satılan tarafın zararı bütün sermayeyi götürdü; sonrasında işlem yok") if bust else ("Yıllık oynaklık", vol, "pc"), ("En büyük düşüş", dd, "pct"), ("İşlem", len(done), "int"), ("Kazanan", 100 * win / len(done) if done else None, "pc"), ("İşlem başına net", st.mean([t[3] for t in done]) * 100 if done else None, "pct"),
          ("Ortalama süre", st.mean([(tr.to_date(days[t[1]]) - tr.to_date(days[t[0]])).days for t in done]) if done else None, "days", "Takvim günü"), ("Pozisyonda geçen süre", 100 * run["held"] / max(1, len(D)), "pc"), ("Açığa satışsız, ucuz olanda kal: yıllık", ow, "pct", f"z ≤ −1 iken {na}, z ≥ 1 iken {nb} tutulur, arada değişmez; {sw['n']} değişim"), ("Yarı yarıya alıp bekle: yıllık", oh, "pct", "Karşılaştırma için: ikisini eşit alıp beklemek")]
    V, W = (60, 120, 250), (1.5, 2.0, 2.5)
    gr = []
    for v in V:
        if eg:
            q1, q2, q3 = reg.rolling_fit(la, lb, v)
            zv = [None if x is None or not s else x / s for x, s in zip(q2, q3)]
        else:
            q1, zv = ks, reg.zscore(sp, v)
        gr.append([round(ann(reg.pair_run(pa, pb, q1, zv, x, min(lo, x / 2), cost)["eq"]), 2) for x in W])
    ht = U.heat("Ayar değişince yıllık net getiri", [f"{v} gün" for v in V], [f"giriş {tr.fmt(x, 1)}" for x in W], gr, "pct", scale="dir", note="Komşu ayarlar da kazandırmıyorsa sonuç büyük olasılıkla rastlantıdır." + (" −%100: açığa satılan taraf sermayeyi sıfırladı." if any(x is not None and x <= -99.9 for v in gr for x in v) else ""))
    tt = U.table("Son işlemler", [U.col("d0", "Giriş", "date"), U.col("d1", "Çıkış", "date"), U.col("s", "Yön"), U.col("n", "Gün", "int"), U.col("r", "Net", "pct")], [{"d0": days[u], "d1": U.cell(None, "Pozisyon hâlâ açık") if op else days[v], "s": U.cell(f"▲ {na} alındı, {nb} satıldı" if side > 0 else f"▼ {na} satıldı, {nb} alındı", c="up" if side > 0 else "down"), "n": (tr.to_date(days[v]) - tr.to_date(days[u])).days, "r": r * 100} for u, v, side, r, op in done[::-1]], limit=12, search=False, nosort=True, empty="Bu kuralla işlem doğmadı")
    out.append(U.row(g3, U.kv("Test sonucu", s3, cols=1), w=(3, 2)))
    out.append(U.row(tt, ht, w=(3, 2)))
    out.append(U.note(PAST + " Açığa satış " + ("borsa ve SPK kararıyla" if any(s.split(":")[0] in LOCAL for s in (a, b)) else "borsaların ve düzenleyicilerin kararıyla") + " kısıtlanabilir; pay ödünç bulunamazsa satış bacağı kurulamaz.", "warn"))
    return out

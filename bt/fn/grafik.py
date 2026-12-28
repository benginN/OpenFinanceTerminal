"""Fiyat grafikleri: GP (günlük ve üstü) ve GIP (gün içi). Göstergeler burada hesaplanır, web/js/panels/gp.js çizer."""
from __future__ import annotations

import datetime as dt
from typing import Dict, List, Tuple

from ..core import cache, cal, errors, saat as S, settings, tr
from ..core.errors import FetchError, NoData, UserError
from ..jobs import alerts as al
from ..model import bars, borsa, expr, inst, kiyas, pf, quotes, ta, yurtdisi
from ..sources import cnbc, crypto, isy, yahoo
from . import action, fn
from . import _olay, _ortak, ui as U
from ._olay import world_events          # noqa: F401  temettü ve bölünme metinleri; testler buradan alır
from ._ortak import UNIT, incoming, units

# --- gösterge kataloğu ----------------------------------------------------------------------------------------
# kod: (ad, varsayılan parametreler, bölme, hesap). bölme: '' fiyatın üstünde, 'alt' kendi bölmesinde.
# hesap(h, *p) → [(ad, değerler, tür, renk)]; tür: line | hist | dots; renk: None sıradaki.
IND: Dict[str, tuple] = {}


def ind(code: str, name: str, params: tuple = (), pane: str = "", refs: tuple = ()):
    def deco(f):
        IND[code] = (name, params, pane, refs, f)
        return f
    return deco


def _hl(h):
    c = h["c"]
    f = lambda k: [x if x is not None else y for x, y in zip(h[k], c)]
    return f("h"), f("l"), c


ind("sma", "Basit ortalama (SMA)", (20,))(lambda h, n: [(f"SMA {n}", ta.sma(h["c"], n), "line", None)])
ind("ema", "Üstel ortalama (EMA)", (20,))(lambda h, n: [(f"EMA {n}", ta.ema(h["c"], n), "line", None)])
ind("wma", "Ağırlıklı ortalama (WMA)", (20,))(lambda h, n: [(f"WMA {n}", ta.wma(h["c"], n), "line", None)])


@ind("bb", "Bollinger bantları", (20, 2))
def _bb(h, n, k):
    m, u, l = ta.bollinger(h["c"], n, k)
    return [(f"BB üst {n},{k:g}", u, "line", None), ("BB orta", m, "line", "same-dash"), ("BB alt", l, "line", "same")]


@ind("kc", "Keltner kanalı", (20, 2))
def _kc(h, n, k):
    m, u, l = ta.keltner(*_hl(h), n, k)
    return [(f"KC üst {n},{k:g}", u, "line", None), ("KC orta", m, "line", "same-dash"), ("KC alt", l, "line", "same")]


@ind("dc", "Donchian kanalı", (20,))
def _dc(h, n):
    hh, ll, _ = _hl(h)
    m, u, l = ta.donchian(hh, ll, n)
    return [(f"DC üst {n}", u, "line", None), ("DC alt", l, "line", "same")]


@ind("st", "Supertrend", (10, 3))
def _st(h, n, k):
    v, d = ta.supertrend(*_hl(h), n, k)
    return [("Supertrend yukarı", [x if q > 0 else None for x, q in zip(v, d)], "line", "up"), ("Supertrend aşağı", [x if q < 0 else None for x, q in zip(v, d)], "line", "down")]


@ind("psar", "Parabolik SAR", (0.02, 0.2))
def _psar(h, s, t):
    hh, ll, _ = _hl(h)
    return [("SAR", ta.psar(hh, ll, s, t), "dots", None)]


@ind("ichi", "Ichimoku", (9, 26, 52))
def _ichi(h, a, b, s):
    r = ta.ichimoku(*_hl(h), a, b, s)
    sh = lambda v: [None] * b + v[:-b] if len(v) > b else [None] * len(v)      # bulut b mum ileri kaydırılır
    return [("Tenkan", r["tenkan"], "line", None), ("Kijun", r["kijun"], "line", None), ("Senkou A", sh(r["a"]), "line", None), ("Senkou B", sh(r["b"]), "line", None)]


@ind("avwap", "Dönem başından VWAP", ())
def _avwap(h):
    return [("VWAP", ta.vwap(*_hl(h), h["val"], h["v"]), "line", None)]


@ind("reg", "Doğrusal eğilim kanalı", (100,))
def _reg(h, n):
    y, s = ta.linreg(h["c"], n)
    k = len(h["c"])
    if k < n or y[-1] is None:
        return []
    import math
    c = h["c"][-n:]
    mx, my = (n - 1) / 2, sum(c) / n
    b = sum((i - mx) * (v - my) for i, v in enumerate(c)) / sum((i - mx) ** 2 for i in range(n))
    a = my - b * mx
    sd = math.sqrt(sum((v - a - b * i) ** 2 for i, v in enumerate(c)) / n)
    mk = lambda q: [None] * (k - n) + [a + b * i + q * sd for i in range(n)]
    return [(f"Eğilim {n}", mk(0), "line", None), ("+2σ", mk(2), "line", "same-dash"), ("−2σ", mk(-2), "line", "same-dash")]


ind("vol", "Hacim", (), "alt")(lambda h: [("Hacim", h["val"] if any(h["val"]) else h["v"], "hist", "dir")])
ind("rsi", "RSI", (14,), "alt", (70, 30))(lambda h, n: [(f"RSI {n}", ta.rsi(h["c"], n), "line", None)])


@ind("macd", "MACD", (12, 26, 9), "alt", (0,))
def _macd(h, a, b, s):
    m, g, q = ta.macd(h["c"], a, b, s)
    return [("Histogram", q, "hist", "sign"), (f"MACD {a},{b}", m, "line", None), (f"Sinyal {s}", g, "line", None)]


@ind("stoch", "Stokastik", (14, 3, 3), "alt", (80, 20))
def _stoch(h, n, k, d):
    a, b = ta.stoch(*_hl(h), n, k, d)
    return [("%K", a, "line", None), ("%D", b, "line", None)]


@ind("adx", "ADX ve yön", (14,), "alt", (25,))
def _adx(h, n):
    a, p, m = ta.adx(*_hl(h), n)
    return [("ADX", a, "line", None), ("+DI", p, "line", "up"), ("−DI", m, "line", "down")]


ind("atr", "ATR", (14,), "alt")(lambda h, n: [(f"ATR {n}", ta.atr(*_hl(h), n), "line", None)])
ind("cci", "CCI", (20,), "alt", (100, -100))(lambda h, n: [(f"CCI {n}", ta.cci(*_hl(h), n), "line", None)])
ind("wr", "Williams %R", (14,), "alt", (-20, -80))(lambda h, n: [(f"%R {n}", ta.willr(*_hl(h), n), "line", None)])
ind("roc", "Değişim oranı (ROC)", (12,), "alt", (0,))(lambda h, n: [(f"ROC {n}", ta.roc(h["c"], n), "line", None)])
ind("obv", "Denge hacmi (OBV)", (), "alt")(lambda h: [("OBV", ta.obv(h["c"], h["v"]), "line", None)])
ind("mfi", "Para akışı endeksi (MFI)", (14,), "alt", (80, 20))(lambda h, n: [(f"MFI {n}", ta.mfi(*_hl(h), h["v"], n), "line", None)])
ind("cmf", "Chaikin para akışı", (20,), "alt", (0,))(lambda h, n: [(f"CMF {n}", ta.cmf(*_hl(h), h["v"], n), "line", None)])


def parse_ind(text: str) -> List[Tuple[str, tuple]]:
    """'sma:50,rsi:14,macd' → [(kod, parametreler)]"""
    out = []
    for t in (text or "").split(","):
        k, *p = t.strip().split(":")
        if k not in IND:
            continue
        d = IND[k][1]
        v = []
        for i, q in enumerate(d):
            x = tr.num(p[i]) if i < len(p) else None
            x = q if x is None else x
            if not 0 < x <= 1000:
                raise UserError(f"{IND[k][0]}: parametre 0 ile 1000 arasında olmalı")
            v.append(int(x) if isinstance(q, int) else x)
        out.append((k, tuple(v)))
    return out[:12]


def compute(h: dict, text: str) -> List[dict]:
    out = []
    for k, p in parse_ind(text):
        name, d, pane, refs, f = IND[k]
        if k in ("vol", "obv", "mfi", "cmf", "avwap") and not any(h["v"]):
            continue
        try:
            rows = f(h, *p)
        except (ValueError, ZeroDivisionError, TypeError, IndexError):
            continue
        out.append({"id": k + "".join(f":{x:g}" for x in p), "code": k, "name": name, "p": p, "pane": pane, "refs": refs,
                    "s": [{"n": n, "v": [None if x is None else round(x, 6) for x in v], "k": kd, "c": col} for n, v, kd, col in rows]})
    return out


def catalog() -> List[dict]:
    return [{"code": k, "name": v[0], "p": v[1], "pane": v[2]} for k, v in IND.items()]


def trades(sym: str, first: int) -> List[dict]:
    return [{"d": r["d"], "k": "I", "y": 1 if r["typ"] == "AL" else -1, "t": f"{'Aldın' if r['typ'] == 'AL' else 'Sattın'}: {tr.fmt(r['qty'], 0)} × {tr.fmt(r['px'], 2)}", "cmd": sym + " ISL"} for r in pf.txs() if r["sym"] == sym and r["typ"] in ("AL", "SAT") and r["d"] >= first]


PARALI = ("EQ", "ETF", "FON", "US", "INT", "IDX", "W", "CMD", "CRY", "FUT")       # fiyatı para olan türler; faiz, kur ve gösterge başka birime çevrilmez


@fn("GP", "Fiyat grafiği", "Hisse", kinds=inst.KINDS, alias=("G", "GRAFIK", "GPO", "GPC"), expr_ok=True, topics=("quotes", "eod", "user"), refresh=45, desc="Mum, çizgi ya da alan grafiği; 22 gösterge, karşılaştırma, çizim araçları, para birimi ve enflasyon düzeltmesi", ex="THYAO GP")
def gp(c):
    """Sembol yerine ifade yazılabilir: THYAO/USDTRY, GARAN/AKBNK, XU100/GRAMALTIN. Birim denetimi aynı işi hazır yapar.
    Düzeltme: 'Bölünme' bedelsiz ve bölünmeleri, 'Temettü dahil' ayrıca nakit temettüyü geriye yansıtır; 'Ham' tahtada o gün görülen fiyattır."""
    x = expr.is_expr(c.sym)
    k = "X" if x else c.r["kind"]
    f = c.opt("f", "Sıklık", [("D", "Gün"), ("W", "Hafta"), ("M", "Ay")], "D")
    ty = c.opt("ty", "Tür", [("mum", "Mum"), ("cizgi", "Çizgi"), ("alan", "Alan"), ("ha", "Heikin Ashi")], settings.get("gp_type"))
    adj = c.opt("adj", "Düzeltme", [("split", "Bölünme"), ("all", "Temettü dahil"), ("none", "Ham")], "split") if k in (*inst.STOCKS, "X") else "split"
    own, cc = c.r.get("ccy") or "", [] if x else units(c.r)
    ccy = c.opt("ccy", "Birim", cc, "") if cc else ""
    h, note = bars.long_hist(c.sym, 0, adj=adj, ccy=ccy)
    if not h["d"]:
        raise NoData(f"{c.code} için fiyat geçmişi yok")
    incoming(c)
    dec = c.r["meta"].get("dec", 4) if x else inst.decimals(c.r)
    q = None
    if not x and k not in ("MAC", "BOND", "EUB"):
        q = c.quote()
        if quotes.newer(q, h["d"][-1]) and not ccy:      # bugünün oluşan mumu
            for n, v in zip(("d", "o", "h", "l", "c", "v", "val"), (q["d"], q["o"], q["h"], q["l"], q["px"], q["vol"], q["val"])):
                h[n].append(v)
    else:
        c.src(k == "MAC" and "TCMB EVDS" or "Hesaplandı", h["d"][-1], "")
    if f != "D":
        h = bars.resample(h, f)
    y = h["o"][-250:]
    has = sum(v is not None for v in y) > 0.8 * len(y)                                      # yalnız son günlerinin açılışı bilinen seri (BIST endeksleri) mum çizilmez
    if ccy:
        dec = 2 if h["c"][-1] >= 20 else 4 if h["c"][-1] >= 0.02 else 8
    if not has:
        q_ = next(x for x in c.controls if x["id"] == "ty")
        q_["options"] = [o for o in q_["options"] if o[0] in ("cizgi", "alan")]
        ty = q_["value"] = ty if ty in ("cizgi", "alan") else "alan"
    text = c.p.get("ind")
    if text is None:
        text = settings.load("gp.ind") or ("vol,sma:50,sma:200" if k in (*inst.STOCKS, "ETF", "CRY") else "sma:50,sma:200")
    ins = compute(h, text)
    unit, cmp_ = ccy or own, []
    for s in [s for s in (c.p.get("cmp") or "").replace(";", ",").split(",") if s.strip()][:7]:
        try:
            r = s.strip() if expr.is_expr(s) and not inst.find(s) else inst.resolve(s.strip())["sym"]
            y = inst.get(r) or {}
            to = unit if unit and k in PARALI and y.get("kind") in PARALI and (y.get("ccy") or unit) != unit else ""         # ayrı paralar aynı eksende kıyaslanmaz
            z = bars.long_hist(r, h["d"][0], adj=adj, ccy=to)[0]
            z = z if f == "D" else bars.resample(z, f)
            at = bars.asof(z["d"], z["c"], 40)
            cmp_.append({"sym": r, "n": r.split(":")[-1] + (f" ({UNIT.get(to, to)})" if to else ""), "v": [at(d) for d in h["d"]]})
        except (UserError, FetchError) as e:
            c.warn(f"{s}: {e}")
    r3 = lambda v: None if v is None else round(v, 6)
    lines = al.lines(c.sym) if not ccy and adj != "all" else []
    ev = _olay.blok(None if x else c.r, h["d"][0], h["d"][-1]) or {"v": [], "kapali": settings.load("gr.olay", [])}
    if not x:
        ev["v"] = sorted(ev["v"] + trades(c.sym, h["d"][0]), key=lambda e: e["d"])
    if note:
        c.src("Uzun geçmiş", None, "", note)
    b = kiyas.index(c.r) if k in (*inst.STOCKS, "ETF") else ""
    b = b and {"s": b.partition(":")[2], "n": kiyas.short(b)}
    e = _ortak._endeks(c.r, h["d"][0]) if not x and not ccy and adj != "none" else None
    return U.custom("gp", {"flush": True, "key": f"{c.sym}|{f}|{adj}|{ccy}", "sym": c.sym, "code": c.code, "name": c.r["name"], "type": ty, "ohlc": has, "dec": dec, "f": f,
                           "d": h["d"], "o": [r3(v) for v in h["o"]] if has else None, "h": [r3(v) for v in h["h"]] if has else None, "l": [r3(v) for v in h["l"]] if has else None, "c": [r3(v) for v in h["c"]],
                           "ind": ins, "itext": text, "cat": catalog(), "cmp": cmp_, "ctext": c.p.get("cmp") or "", "bench": b or None, "kiyas": e, "tam": _ortak.gunluk(h["d"]) if f == "D" else 0, "baslik": {"D": "Günlük fiyat", "W": "Haftalık fiyat", "M": "Aylık fiyat"}[f], "adj": adj if k in inst.STOCKS else "", "kaynak": _ortak.kaynak(None if x else c.r), "olc": "puan" if k == "RT" else None, "ev": ev, "lines": lines, "draw": settings.load("draw:" + c.sym, []) if f == "D" and not ccy else [], "candraw": f == "D" and not ccy, "prev": q["prev"] if q else None,
                           "unit": UNIT.get(unit, unit), "dis": quotes.off_hours(q) if q and f == "D" and not ccy else None})


@action("draw")
def draw(b):
    """Grafik çizimleri sembol başına saklanır."""
    s, v = str(b.get("sym") or ""), b.get("items")
    if not s or not isinstance(v, list) or len(v) > 200:
        raise UserError("Çizim kaydedilemedi")
    settings.put("draw:" + s, v)
    return {"ok": True}


@action("gpdef")
def gpdef(b):
    settings.put("gp.ind", str(b.get("ind") or ""))
    return {"msg": "Bu göstergeler yeni grafiklerde kendiliğinden açılacak"}


# --- gün içi -----------------------------------------------------------------------------------------------------
def intraday(r: dict, days: int, step: int, ext: bool = False) -> Tuple[List[dict], str]:
    """Gün içi noktalar: [{t, o, h, l, c, v}], kaynak. ext: seans dışı mumlar da gelir; onlarda "s" 1 (seans öncesi) ya da 2 (kapanış sonrası)"""
    k, now = r["kind"], cal.now()
    if k in ("EQ", "IDX"):
        d = cal.today() if cal.is_trading_day(cal.date()) and now.time() >= dt.time(9, 50) else cal.prev_trading_day(cal.date())
        for _ in range(days - 1):
            d = cal.prev_trading_day(tr.to_date(d))
        a = dt.datetime.combine(tr.to_date(d), dt.time(9, 0))
        v = isy.chart(r["code"], 1 if step < 5 else 5 if step < 60 else 60, a, dt.datetime.combine(cal.date(), dt.time(23, 59)))
        return [{"t": t, "c": x} for t, x in v if x], "İş Yatırım"
    if k in inst.FOREIGN:
        return _seans(r, days, step, ext)
    src = r["meta"].get("src") or ""
    if src.startswith("bin:"):
        iv = {1: "1m", 5: "5m", 15: "15m", 60: "1h"}[step]
        start = int((now.timestamp() - days * 86400) * 1000)
        out = []
        for _ in range(4):
            v = crypto.klines(src[4:], iv, start)
            out += [{q: x[q] for q in ("t", "o", "h", "l", "c", "v")} for x in v]
            if len(v) < 1000:
                break
            start = (v[-1]["t"] + 1) * 1000
        return out, "Binance"
    if src.startswith("=") or not src:
        raise NoData(f"{r['code']} için gün içi seri yok", "Türetilmiş serilerde yalnız günlük grafik vardır: " + r["code"] + " GP")
    v = [x for x in cnbc.chart(src, "1D" if days == 1 else "5D") if x["t"]]
    if days == 1 and len(v) < 10:                       # hafta sonu ve tatilde "1D" boş gelir; son seans "5D"nin içindedir
        v = [x for x in cnbc.chart(src, "5D") if x["t"]]
    b = borsa.by_index(r["sym"])
    # kaynağın günü New York'undur; Asya'da seansı ikiye böler
    day = lambda x: borsa.day_of(b, x["t"]) if b else tr.ymd(tr.an(x["t"] + 8 * 3600, dt.timezone.utc)) if r["grp"] == "Asya" else x["d"]
    keep = set(sorted({day(x) for x in v})[-days:])     # "1D" bazen önceki günün sonunu da taşır
    return [{q: x[q] for q in ("t", "o", "h", "l", "c", "v")} for x in v if day(x) in keep], "CNBC"


def _seans(r: dict, days: int, step: int, ext: bool = False) -> Tuple[List[dict], str]:
    """Yabancı hissenin seans içi mumları, ana parayla. Yahoo bütün borsaları ve yalnız seans saatlerini verir; olmazsa CNBC'nin son beş günü."""
    b = borsa.of(r)
    if b is None:
        raise NoData(f"{r['code']} için gün içi seri yok")
    (cn, yh), v, name, miss = yurtdisi.symbols(b, r["code"]), [], "Yahoo Finance", None
    if yh:
        try:
            iv = {1: "1m", 5: "5m", 15: "15m"}.get(step, "60m")          # seans öncesinde bugün daha başlamamıştır: istenen günlerin yanına eklenir
            v = yahoo.chart(yh, f"{days + (borsa.state(b)[0] == borsa.ONCE)}d", iv, True)["bars"] if ext else yahoo.chart(yh, "1d" if days == 1 else "5d" if days <= 5 else "1mo", iv)["bars"]
        except FetchError as e:
            miss = e
    if not v and cn:
        q = [x for x in cnbc.chart(cn, "5D") if x["t"]]
        k = yurtdisi.unit(r, b, q[-1]["c"]) if q else 1
        v, name, miss = [dict(x, **{f: x[f] / k for f in ("o", "h", "l", "c")}) for x in q], "CNBC", None
    if miss:
        raise miss
    out: Dict[int, List[dict]] = {}
    for x in v:
        d = borsa.day_of(b, x["t"])
        ss, y = borsa.sessions(b, tr.to_date(d)), {q: x[q] for q in ("t", "o", "h", "l", "c", "v")}
        w = borsa.extended(b, tr.to_date(d)) if ext else None
        if w:
            on, son = ss[0][0].timestamp(), ss[-1][1].timestamp()
            if w[0].timestamp() <= x["t"] < w[1].timestamp():
                s = 1 if x["t"] < on else 2 if x["t"] >= son + (120 if x["v"] else 0) else 0          # kapanış müzayedesinin hacmi 16.00 mumundadır
                out.setdefault(d, []).append(dict(y, s=s) if s else y)
        elif not ss or ss[0][0].timestamp() - 300 <= x["t"] <= ss[-1][1].timestamp() + 900:          # kapanış müzayedesi seansın birkaç dakika sonrasına düşer
            out.setdefault(d, []).append(y)
    for d, xs in out.items() if ext else ():
        _erken(b, xs)
    ds = sorted(out)
    if ext and ds and all(x.get("s") for x in out[ds[-1]]):          # bugünün yalnız seans öncesi varsa son seansın yanında durur
        days += 1
    return [x for d in ds[-days:] for x in out[d]], name


def _erken(b: borsa.Borsa, xs: List[dict]) -> None:
    """Yarım gün: ABD borsaları bazı tatil arifelerinde 13.00'te kapanır, takvim bunu bilmez. Sonraki mumların hacmi yoktur; kapanış sonrası sayılırlar."""
    son = max((x["t"] for x in xs if x["v"] and not x.get("s")), default=0)
    if son and 12 * 60 <= (z := borsa.local(b, tr.an(son, borsa.UTC))).hour * 60 + z.minute <= 13 * 60 + 5:
        son = z.replace(hour=13, minute=0, second=0).timestamp()
        art = [x for x in xs if x["t"] >= son and not x.get("s") and not x["v"]]
        if art and xs[-1]["t"] - son >= 900:
            for x in art:
                x["s"] = 2


def _adim(v: List[dict], sec: int) -> List[dict]:
    """Seans dışı da olan mumları istenen adıma toplar. Seans saat başında açılmaz: 9.00'daki seans öncesi mumuyla 9.30'daki açılış ayrı kalır."""
    out: List[dict] = []
    son = None
    for x in v:
        k = (x["t"] // sec, x.get("s"))
        if out and k == son and sec > 60:
            y = out[-1]
            y.update(h=max(y["h"], x.get("h") or x["c"]), l=min(y["l"], x.get("l") or x["c"]), c=x["c"], v=(y["v"] or 0) + (x.get("v") or 0) or None)
        elif sec > 60:
            out.append({"o": x["c"], "h": x["c"], "l": x["c"], "v": None, **x})
        else:
            out.append(dict(x))
        son = k
    return out


def breaks(b: borsa.Borsa, ts: List[int], step: int) -> List[int]:
    """Öğle arasının boş geçen adımları: Tokyo ve Hong Kong'da sabah ile öğleden sonra arasındaki boşluk grafikte de gerçek uzunluğunda durur."""
    gap = sorted(y - x for x, y in zip(ts, ts[1:]))
    out, sec = [], max(step * 60, gap[len(gap) // 2] if gap else 0)            # CNBC "1 dk" istense de beş dakikalık verir
    for x, y in zip(ts, ts[1:]):
        ss = borsa.sessions(b, tr.to_date(borsa.day_of(b, x)))
        if len(ss) > 1 and x <= ss[0][1].timestamp() + 900 and ss[0][1].timestamp() < y and borsa.day_of(b, y) == borsa.day_of(b, x):
            out += range(x + sec, y, sec)
    return out


def _saat(b: borsa.Borsa, d: int) -> str:
    """Seans saatleri kullanıcının saatiyle ve borsanın yerelinde."""
    ss = borsa.sessions(b, tr.to_date(d))
    f = lambda z: " ve ".join("–".join(z(t).strftime("%H.%M") for t in s) for s in ss)
    x, y = f(S.yerel), f(lambda t: t)
    return "" if not ss else f"Seans {S.yer()} saatiyle {x}" if x == y else f"Seans {S.yer()} saatiyle {x}, {b.country} saatiyle {y}"


@fn("GIP", "Gün içi grafik", "Hisse", kinds=("EQ", "IDX", "W", "FX", "CMD", "RT", "CRY", "US", "INT", "ETF"), alias=("GI", "GUNICI"), topics=("quotes",), refresh=60, desc="Dakikalık fiyat, kendi saatinle; BIST 15 dakika gecikmeli", ex="XU100 GIP")
def gip(c):
    """Eksen ekrandaki saatledir (`AYAR görünüm`); yabancı hissede imlecin yanında borsanın yerel saati de yazar. Öğle arası veren borsalarda ara boş bırakılır."""
    k = c.r["kind"]
    tr_, world = k in ("EQ", "IDX"), k in inst.FOREIGN
    b = borsa.of(c.r) if world else borsa.by_index(c.sym) if k == "W" else None
    n = int(c.opt("n", "Dönem", [("1", "1 gün"), ("2", "2 gün"), ("5", "5 gün")] + ([("10", "10 gün")] if tr_ or world or k == "CRY" else []), "1"))
    st = int(c.opt("st", "Adım", [("1", "1 dk")] * (not world or n <= 5) + [("5", "5 dk"), ("15", "15 dk"), ("60", "1 saat")], "5" if n > 1 else "1"))
    dis = bool(world and b and b.id in borsa.UZUN) and c.opt("sd", "Saatler", [("tam", "Seans dışı dahil"), ("dar", "Yalnız seans")], "tam") == "tam"
    q = c.quote()
    def load():
        v, name = intraday(c.r, n, st, True) if dis else intraday(c.r, n, st)
        if not v:                                  # boş yanıt önbelleğe girmez; varsa son dolu yanıt gösterilir
            raise FetchError(errors.EMPTY, f"{c.code} gün içi")
        return {"src": name, "v": v} if world else v
    ttl = (60 if cal.is_open() else 1800) if tr_ else {borsa.ACIK: 60, borsa.ARA: 300, borsa.SONRA: 600}.get(borsa.state(b)[0], 3600) if world else 60
    if dis and ttl > 60:                           # seans dışında da işlem var; açılmadan önceki gece on dakikada bir bakılır
        ttl = 60 if borsa.off_hours(b) else 600
    v, m = cache.get(f"gip:{'y:' if world else ''}{c.sym}:{n}:{st}{':sd' if dis else ''}", ttl, load, src="İş Yatırım" if tr_ else "Binance" if k == "CRY" else "CNBC", max_age=86400)
    if world:
        m, v = dict(m, source=v["src"]), v["v"]
    c.meta(m)
    if not v:
        raise NoData("Bugün için gün içi veri yok")
    if not tr_ and k != "CRY" and not world:       # kaynak kapanıştan sonra aynı fiyatı dakikalarca yineliyor
        i = len(v)
        while i > 1 and v[i - 1]["c"] == v[i - 2]["c"] and v[i - 1].get("h") == v[i - 1].get("l"):
            i -= 1
        if len(v) - i > 5:
            v = v[:i]
    if dis:
        v = _adim(v, st * 60)
    elif st > 1:                                   # istenen adıma toplanır
        out: List[dict] = []
        for x in v:
            t = int(x["t"] // (st * 60) * st * 60)
            o = x.get("o", x["c"])
            if out and out[-1]["t"] == t:
                y = out[-1]
                y["h"], y["l"], y["c"] = max(y["h"], x.get("h") or x["c"]), min(y["l"], x.get("l") or x["c"]), x["c"]
                y["v"] = (y["v"] or 0) + (x.get("v") or 0)
            else:
                out.append({"t": t, "o": o, "h": x.get("h") or x["c"], "l": x.get("l") or x["c"], "c": x["c"], "v": x.get("v")})
        v = out
    has = all(x.get("o") is not None for x in v) and (st > 1 or not tr_)
    h = {f: [x.get(f) for x in v] for f in ("o", "h", "l", "c", "v")}
    h["val"] = [None] * len(v)
    text = c.p.get("ind") if c.p.get("ind") is not None else "ema:20"
    ins, d = compute(h, text), [int(x["t"]) for x in v]
    ses = [x.get("s") or 0 for x in v] if dis and any(x.get("s") for x in v) else None
    tz: List[list] = []
    if b and b.id != "TR":
        empty = breaks(b, d, st)
        if empty:                                  # ara, değeri olmayan mumlarla dolar; göstergeler aradan etkilenmez
            at = {t: i for i, t in enumerate(d)}
            d = sorted([*d, *empty])
            wide = lambda xs: [None if (i := at.get(t)) is None else xs[i] for t in d]
            h = {f: wide(xs) for f, xs in h.items()}
            for x in ins:
                for y in x["s"]:
                    y["v"] = wide(y["v"])
        for t in d:
            o = int(borsa.zone(b, tr.an(t, borsa.UTC)).utcoffset(None).total_seconds())
            if not tz or tz[-1][1] != o:
                tz.append([t, o])
        c.sub = _saat(b, borsa.day_of(b, d[-1]))
        if ses:
            c.sub += "; gölgeli bölüm seans dışıdır"
    elif tr_ and not S.istanbul():
        tz, c.sub = [[0, 10800]], _saat(borsa.need("TR"), borsa.day_of(borsa.need("TR"), d[-1]))
    return U.custom("gp", {"flush": True, "intra": True, "key": f"{c.sym}|i{n}|{st}", "sym": c.sym, "code": c.code, "name": c.r["name"], "type": "mum" if has else "alan", "ohlc": has, "dec": inst.decimals(c.r), "f": "I", "d": d, "tz": tz,
                           "o": h["o"] if has else None, "h": h["h"] if has else None, "l": h["l"] if has else None, "c": h["c"], "ind": ins, "itext": text, "cat": catalog(), "cmp": [], "ev": {"v": []}, "lines": [], "draw": [], "candraw": False, "prev": q["prev"], "ses": ses, "kap": q["px"] if ses and ses[-1] else None, "baslik": f"{n} dakikalık fiyat", "unit": UNIT.get(c.r["ccy"], c.r["ccy"])})

"""Hisse ekranları: HP COMP SEAG YAB ACS LIKI TAVAN"""
from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_left, bisect_right
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import cal, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, ca, dunya, etf, ev as evim, expr, hisse as H, inst, kiyas, market, quotes, reel as RL, stats, wfin
from . import _odunc, _sahip, _yabanci as yb, fn, REG
from . import ui as U
from ._ortak import CCY, PRICED, _Birim, ago, birim_adi, cizgiler, listele, med, reel_adi, reel_para, rets, rf, units
from .piyasa import SETS, members, name, universe
from .reel import enf_kaynak

PER = [("1A", "1 ay"), ("3A", "3 ay"), ("6A", "6 ay"), ("YB", "Yılbaşı"), ("1Y", "1 yıl"), ("3Y", "3 yıl"), ("5Y", "5 yıl"), ("T", "Tümü"), ("A", "Aralık")]
FREQ = [("D", "Gün"), ("W", "Hafta"), ("M", "Ay"), ("Q", "Çeyrek"), ("Y", "Yıl")]
UNIT_NAME = _Birim({"TRY": "TL", "": "", "USD": "dolar", "EUR": "avro", "ALTIN": "gram altın"})


# --- ortak küçük parçalar -------------------------------------------------------------------------------------
def _window(c, default: str = "1Y", live: bool = False) -> Tuple[str, int, int]:
    """Dönem denetimi: (kod, ilk gün, son gün). Getiri ilk günden önceki kapanışa göre ölçülür. Dönem bugünden değil son fiyatın gününden geriye
    sayılır; öteki ekranların dönem getirileriyle böyle aynı çıkar. live: bugünün anlık fiyatı da tabloya giriyor."""
    if ("d0" in c.p or "d1" in c.p) and "p" not in c.p:
        default = "A"
    p = c.opt("p", "Dönem", PER, default)
    end, t = 99999999, cal.date()
    z = bars.last_close(c.sym if c.r and c.r["kind"] not in ("MAC", "X") else evim.ev().idx or "IDX:XU100") if p not in ("A", "T") else None
    if z:
        n = max(z[0], (quotes.get(c.sym)["d"] or 0) if live and c.r and c.r["kind"] not in ("MAC", "X") else 0)
        if c.r and c.r["kind"] in ("EQ", "ETF", "FON") and (t - tr.to_date(z[0])).days > 30:
            n = z[0]
            c.warn(f"{c.code} {tr.day(n)} gününden beri işlem görmüyor; dönem o günden geriye sayıldı.")
        t = min(t, tr.to_date(n))
    if p == "A":
        a, b = c.date("d0", "Başlangıç"), c.date("d1", "Bitiş")
        if a and b and a > b:
            raise UserError("Başlangıç tarihi bitişten sonra olamaz")
        return p, a or ago(years=1), b or end
    if p == "T":
        return p, 0, end
    n = {"1A": 1, "3A": 3, "6A": 6, "1Y": 12, "3Y": 36, "5Y": 60}.get(p)
    return p, (t.year * 10000 + 101 if p == "YB" else tr.ymd(stats.add_months(t, -n) + dt.timedelta(days=1))), end


def _unit(c) -> str:
    """Para birimi denetimi; '' enstrümanın kendi parası."""
    tl = c.code in ("USDTRY", "EURTRY")                      # kurun başka parayla değeri olmaz; Türkiye'de enflasyona göre değeri olur
    ops = ([("", "TL")] + [("REEL", "Reel")] * evim.ev().bist) if tl else units(c.r)
    return c.opt("ccy", "Birim", ops, "") if len(ops) > 1 else ""


def _r(v: Optional[float], n: int = 4) -> Optional[float]:
    return None if v is None else round(v, n if abs(v) >= 1 else n + 2)


def _pct(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return (a / b - 1) * 100 if a is not None and b else None


def _rel(a: Optional[float], b: Optional[float]) -> Optional[float]:
    """Göreli getiri: (1 + a) ÷ (1 + b) − 1, hepsi %."""
    return ((1 + a / 100) / (1 + b / 100) - 1) * 100 if a is not None and b is not None and b > -100 else None


def _sp(x: Optional[float], n: int = 1) -> str:
    """İşaretli yüzde metni: +%3,1"""
    if x is None:
        return "–"
    t = tr.fmt(x, n, True)
    return f"{t[0]}%{t[1:]}" if t[0] in "+−" else f"%{t}"


def _off(px: Optional[float], ref: Optional[float], what: str = "son fiyat") -> Optional[str]:
    """'son fiyat %3,1 üstünde'"""
    x = _pct(px, ref)
    return None if x is None else f"{what} aynı düzeyde" if abs(x) < 0.05 else f"{what} %{tr.fmt(abs(x), 1)} {'üstünde' if x > 0 else 'altında'}"


def _trim(x: float, n: int = 4) -> str:
    s = tr.fmt(x, n)
    return s.rstrip("0").rstrip(",") if "," in s else s


def _events(code: str, a: int, b: int) -> List[Tuple[int, str, str]]:
    """Dönemdeki temettü ve sermaye işlemleri: (gün, tür harfi, metin)"""
    return [(e["d"], "T" if e["typ"] == "TEMETTU" else "S", ca.text(e)) for e in ca.events(code) if a <= e["d"] <= b]


def _marks(ev: List[Tuple[int, str, str]]) -> List[tuple]:
    return [(d, t, "hot" if k == "S" else "mute") for d, k, t in ev]


def _hist_bins(v: Sequence[float], title: str, h: int = 170, bp: bool = False) -> Optional[dict]:
    """Değişimlerin dağılımı. Kutu genişliği örneğin yayılımına göre seçilir."""
    v = [x for x in v if x is not None]
    if len(v) < 15:
        return None
    a = max(abs(stats.quantile(v, 0.01)), abs(stats.quantile(v, 0.99))) or 1
    w = next((x for x in (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10) if a / x <= 11), 20)
    n = int(math.ceil(a / w))
    cnt = [0] * (2 * n)
    for x in v:
        cnt[max(0, min(2 * n - 1, int(math.floor(x / w)) + n))] += 1
    f = lambda i: _trim((i - n) * w, 2)
    cats = [f"{f(1)} altı"] + [f"{f(i)} … {f(i + 1)}" for i in range(1, 2 * n - 1)] + [f"{f(2 * n - 1)} üstü"]
    m = stats.median(v)
    return U.bars(title, cats, [{"name": "Gün", "v": cnt, "color": 1}], f="int", h=h, note=f"Yatay eksen günlük değişim, {'baz puan' if bp else '%'}. Medyan gün: {tr.fmt(m, 0, True) + ' bp' if bp else tr.pct(m, 2)}.")


def _live(c, h: Dict[str, list], ccy: str) -> Optional[dict]:
    """Bugünün oluşan satırı: son resmi günden yeni kotasyon varsa."""
    if expr.is_expr(c.sym) or not h["d"]:
        return None
    q = c.quote()
    return q if quotes.newer(q, h["d"][-1]) and not ccy else None


# --- HP ------------------------------------------------------------------------------------------------------------
HP_MAX = 1500
HP_SRC = {"US": "Yahoo", "INT": "Yahoo", "EQ": "Borsa İstanbul", "ETF": "Borsa İstanbul", "FUT": "Borsa İstanbul", "OPT": "Borsa İstanbul", "FON": "TEFAS", "X": "Hesaplandı"}


def _daily(c, h: Dict[str, list], adj: str, q: Optional[dict], kt_: Dict[int, float]) -> List[dict]:
    """Günlük satırlar: fiyat, toplam getiri serisi (t), ortalama fiyat (w), işlem sayısı (n), açığa satış (ss, sv). kt_: yabancı hissede fiyattan toplam getiriye katsayılar."""
    eq = c.r["kind"] == "EQ"
    X: Dict[int, tuple] = {}
    if eq:
        have = set(mdb.col("SELECT d FROM files WHERE src='thb' AND status='ok' AND d>=?", tr.ymd(tr.to_date(h["d"][0]) - dt.timedelta(days=15))))
        X = {r[0]: r[1:] for r in mdb.tuples("SELECT b.d,b.c,b.val,t.vwap,t.trades,t.ss_val,t.prev,t.flags FROM bars b JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.inst=? AND b.d>=?", c.r["id"], h["d"][0])}
    ka, kt = (ca.cumulative(c.code, h["d"], adj), ca.cumulative(c.code, h["d"], "all")) if eq else (None, None)
    out: List[dict] = []
    pc = None
    for i, d in enumerate(h["d"]):
        x, px = X.get(d), h["c"][i]
        w = x[2] * px / x[0] if x and x[2] and x[0] else (h["val"][i] / h["v"][i] if not eq and h["val"][i] and h["v"][i] else None)
        odd = 1 if x and pc and x[5] and abs(x[5] / pc - 1) > 0.004 and "|" not in (x[6] or "") else 0
        if odd and cal.prev_trading_day(d) not in have:
            odd = 2                  # uyuşmazlığın nedeni bizde eksik olan bülten
        pc = x[0] if x else pc
        out.append({"d": d, "o": h["o"][i], "h": h["h"][i], "l": h["l"][i], "c": px, "v": h["v"][i], "val": h["val"][i], "t": px * (kt[i] if kt else kt_.get(d, 1.0)) / (ka[i] if ka else 1), "w": w,
                    "n": x[3] if x else None, "ss": x[4] if x else None, "sv": x[1] if x and x[4] is not None else None, "odd": odd})
    if q:
        z = out[-1]
        out.append({"d": q["d"], "o": q["o"], "h": q["h"], "l": q["l"], "c": q["px"], "v": q["vol"], "val": q["val"], "t": z["t"] * q["px"] / (q["prev"] or z["c"]), "w": q["val"] / q["vol"] if eq and q["val"] and q["vol"] else None,
                    "n": None, "ss": None, "sv": None, "odd": 0, "live": True})
    return out


def _group(D: List[dict], f: str) -> List[dict]:
    """Günlük satırları hafta, ay, çeyrek ya da yıla toplar."""
    G: List[dict] = []
    for r in D:
        g = bars.bucket(r["d"], f) if f != "D" else r["d"]
        if not G or G[-1]["g"] != g:
            G.append({"g": g, "a": r["d"], "o": r["o"], "h": None, "l": None, "v": 0.0, "val": 0.0, "wv": 0.0, "w": 0.0, "n": 0, "ss": 0.0, "sv": 0.0, "odd": 0, "k": 0})
        y = G[-1]
        y["d"], y["c"], y["t"], y["live"] = r["d"], r["c"], r["t"], r.get("live")
        y["k"] += 1
        y["h"] = max(x for x in (y["h"], r["h"], r["c"]) if x is not None)
        y["l"] = min(x for x in (y["l"], r["l"], r["c"]) if x is not None)
        y["v"] += r["v"] or 0
        y["val"] += r["val"] or 0
        if r["w"] and r["v"]:
            y["w"] += r["w"] * r["v"]
            y["wv"] += r["v"]
        y["n"] += r["n"] or 0
        if r["ss"] is not None and r["sv"]:
            y["ss"] += r["ss"]
            y["sv"] += r["sv"]
        y["odd"] = y["odd"] or r["odd"]
    return G


@fn("HP", "Fiyat tablosu", "Hisse", kinds=PRICED, alias=("TABLO", "GECMIS"), expr_ok=True, topics=("eod", "quotes"), refresh=300, desc="Gün gün fiyat, hacim, ortalama fiyat, işlem sayısı ve açığa satış payı; XU100 farkı, haftalık ve üstü toplama, dönem özeti", ex="THYAO HP 6A W")
def hp(c):
    """Değişim sütunu her zaman düzeltilmiş önceki kapanışa göredir; ham fiyat seçilse de bölünme ve temettü günleri düşüş gibi görünmez.
    ABD ve dünya hisselerinde kıyas, hissenin kendi borsasının ana endeksiyledir."""
    k = c.r["kind"]
    rt, eq, ya = k == "RT", k == "EQ", yb.yabanci(c)
    p, d0, d1 = _window(c, "6A", live=True)
    f = c.opt("f", "Sıklık", FREQ, "D")
    yarim = yb.eksik(c.r, wfin.own(c.r)) if ya else ""
    adj = c.opt("adj", "Fiyat", [("split", "Bölünme düzeltilmiş")] + ([("all", "Temettü dahil")] if not yarim else []) + [("none", "Ham")], "split") if eq or ya else "split"
    if yarim:
        c.warn(f"{yarim}; değişim ve getiri yalnız fiyattan hesaplandı.")
    ccy = _unit(c)
    own = c.r.get("ccy") or ""
    nd = None if ccy or rt or inst.decimals(c.r) == 2 else inst.decimals(c.r)          # yen, won ve kurda fiyatın kendi basamağı; ötekilerde büyüklüğe göre
    lo = tr.ymd(tr.to_date(d0) - dt.timedelta(days={"D": 20, "W": 25, "M": 70, "Q": 200, "Y": 760}[f])) if d0 else 0
    h, wk = H.long(c.sym, lo, d1, adj) if f != "D" else (bars.hist(c.sym, lo, d1, adj=adj), 0)
    if not h["d"]:
        z = bars.last_close(c.sym)
        raise NoData(f"{c.code} için bu aralıkta fiyat yok", f"Son işlem günü {tr.day(z[0])}. Dönem olarak Tümü'nü ya da bir tarih aralığı seçebilirsin." if z else "")
    q = _live(c, h, ccy) if d1 > cal.today() else None
    if k in HP_SRC and (not q or k == "X"):
        c.src(HP_SRC[k], h["d"][-1])
    kt = yb.kat(c.r, h, adj) if ya else {}
    if ccy:
        h = H.in_unit(h, own or "TRY", ccy)
        if not h["d"]:
            raise NoData(f"{c.code} bu dönemde {UNIT_NAME.get(ccy, ccy)} birimine çevrilemiyor")
    D = _daily(c, h, adj, q, kt)
    if D[-1]["d"] < d0:
        raise NoData(f"{c.code} bu dönemde işlem görmemiş", f"Son işlem günü {tr.day(D[-1]['d'])}. Dönem olarak Tümü'nü ya da bir tarih aralığı seçebilirsin.")
    ev = _events(c.code, max(d0, h["d"][0]), h["d"][-1]) if eq else yb.olaylar(c.r, max(d0, h["d"][0]), h["d"][-1]) if ya else []
    bad = set(H.odd_days(c.code, max(d0, h["d"][0]))) if eq else set()

    bx, B, bn = None, "IDX:XU100", "XU100"                       # kıyas endeksi, aynı günlerde ve aynı birimde
    if ya:
        e = yb.endeks(c.r)
        B, bn = (e[0]["sym"], e[1]) if e else ("", "")
    if not rt and B and (ya or k in ("EQ", "ETF", "FON") or k == "IDX" and c.code != "XU100"):
        kur = own if ya and not ccy and e and e[0]["ccy"] != own else ccy                                        # Londra'da dolarla yazılan hisse, sterlinle yazılan endeks
        b = bars.hist(B, tr.ymd(tr.to_date(h["d"][0]) - dt.timedelta(days=20)), ccy=kur)
        bd, bc = list(b["d"]), list(b["c"])
        z = quotes.get(B) if q and not kur else None
        if z and z["px"] and z["d"] and bd and z["d"] > bd[-1]:
            bd, bc = bd + [z["d"]], bc + [z["px"]]
        bx = bars.asof(bd, bc, 12)

    G = _group(D, f)
    ends = [g["d"] for g in G]
    said: Dict[int, List[str]] = {}
    for d, _, t in ev:
        i = bisect_left(ends, d)
        if i < len(G):
            said.setdefault(i, []).append(t if f == "D" else f"{t} ({tr.day(d, False)})")
    rows, first = [], c.r.get("first_d") or 0
    for i, g in enumerate(G):
        if g["d"] < d0:
            continue
        pr = G[i - 1] if i else None
        ch = None if not pr else (g["c"] - pr["c"]) * 100 if rt else _pct(g["t"], pr["t"])
        b = _pct(bx(g["d"]), bx(pr["d"])) if bx and pr else None
        es, tip, tone = list(said.get(i, [])), "", ""
        if f == "D" and eq:
            if g["d"] == first and first > 20151201:
                es.append("İlk işlem günü")
            if g["d"] in bad and g["odd"] != 2:
                es.append("Günlük sınırın dışında")
                tip, tone = "Günlük sınır %10 (13.03.2020 öncesi %20). Serbest marjlı bir gün olabilir, kaydı eksik bir sermaye işlemi de; bu satıra güvenme.", "warn"
            if g["odd"] == 1:
                es.append("Bülten satırı şüpheli")
                tip, tone = "Bültendeki önceki kapanış eldeki kapanışla uyuşmuyor; fiyat ya da hacim yanlış olabilir.", "warn"
            if g["odd"] == 2:
                es.append("Önceki gün eksik")
                tip, tone = f"{tr.day(cal.prev_trading_day(g['d']))} bülteni depoda yok; bu satırdaki değişim iki günlüktür.", "warn"
        if g["live"]:
            es.append("Bugün, geçici")
        tam = g["o"] is not None                                # açılışı bilinmeyen günde yüksek ve düşük de kapanışın kopyasıdır
        row = {"d": g["d"], "o": _r(g["o"]), "h": _r(g["h"]) if tam else None, "l": _r(g["l"]) if tam else None, "c": _r(g["c"]), "ch": _r(ch, 2), "b": _r(b, 2), "x": _r(_rel(ch, b), 2), "v": round(g["v"], 2) or None, "val": round(g["val"], 2) or None, "w": _r(g["w"] / g["wv"]) if g["wv"] else None,
               "n": g["n"] or None, "sz": round(g["val"] / g["n"]) if g["n"] and g["val"] else None, "ss": _r(g["ss"] / g["sv"] * 100, 2) if g["sv"] else None}
        if f != "D":
            row["k"] = g["k"]
        if es:
            row["e"] = U.cell(" · ".join(es), tip, tone)
            if not g["live"]:
                row["_s"] = "hl"
        rows.append({a: v for a, v in row.items() if v is not None})
    rows.reverse()
    has = {x for r in rows for x in r}

    # dönem özeti günlük veriden
    j = next(i for i, r in enumerate(D) if r["d"] >= d0)
    W, b0 = D[j:], D[max(0, j - 1)]
    S = D[max(0, j - 1):]
    ds = [((y["c"] - x["c"]) * 100 if rt else (y["t"] / x["t"] - 1) * 100, y["d"]) for x, y in zip(S, S[1:]) if x["t"] and y["odd"] != 2 and not (wk and y["d"] <= wk)]
    ohl = 2 * sum(r["o"] is not None for r in W) > len(W)          # BIST endekslerinde yalnız son günlerin açılışı bilinir
    hi_, lo_ = (lambda r: r["h"] if ohl and r["h"] is not None else r["c"]), (lambda r: r["l"] if ohl and r["l"] is not None else r["c"])
    top, low = max(W, key=hi_), min(W, key=lo_)
    px, av = W[-1]["c"], stats.mean([r["c"] for r in W])
    vv = sum(r["v"] for r in W if r["w"] and r["v"])
    vw = sum(r["w"] * r["v"] for r in W if r["w"] and r["v"]) / vv if vv else None
    tv = sum(r["val"] or 0 for r in W)
    ch = (px - b0["c"]) * 100 if rt else _pct(W[-1]["t"], b0["t"])
    bb = _pct(bx(W[-1]["d"]), bx(b0["d"])) if bx else None
    fx = "bp" if rt else "pct"
    unit = yb.para(own) if ya and not ccy else UNIT_NAME.get(ccy or own, own)
    c.sub = f"{tr.day(W[0]['d'])} – {tr.day(W[-1]['d'])}" + (f", {unit}" if unit and not rt else "")
    vs = _rel(ch, bb)
    tl = [("Dönem değişimi" if rt else "Dönem getirisi", ch, fx, None if vs is None else f"XU100'e göre {_sp(vs)}" if not ya else f"endekse göre {_sp(vs)}", "str", ("Temettü dahil. " if eq or ya and not yarim else "") + ("" if bb is None else f"Endeks aynı dönemde {_sp(bb)} değişti." if not ya else f"{bn} aynı dönemde {_sp(bb)} değişti; bu endeks temettüyü {'de sayar' if inst.gross(B) else 'saymaz'}.")),
          ("En yüksek" + ("" if ohl else " kapanış"), hi_(top), "px", tr.day(top["d"])), ("En düşük" + ("" if ohl else " kapanış"), lo_(low), "px", tr.day(low["d"])),
          ("Ortalama kapanış", av, "px", f"son {tr.fmt((px - av) * 100, 0, True)} bp" if rt else _off(px, av))]
    if vw:
        tl.append(("Dönem AOF'si", vw, "px", _off(px, vw), "str", "Ağırlıklı ortalama fiyat: toplam tutar ÷ toplam miktar"))
    if tv:
        tl.append(("Toplam tutar", tv, "big", f"günde {tr.big(tv / len(W))}", "str", "İşlem değeri. Ayrıntısı LIKI ekranında", f"{c.code} LIKI" if eq else None))
    if len(ds) > 1:
        up, dn = sum(1 for x, _ in ds if x > 1e-9), sum(1 for x, _ in ds if x < -1e-9)
        tl += [("Yükselen / düşen", f"{up} / {dn} gün", "str", f"{len(ds) - up - dn} değişmeyen"), ("En iyi gün", max(ds)[0], fx, tr.day(max(ds)[1])), ("En kötü gün", min(ds)[0], fx, tr.day(min(ds)[1]))]
    out: List[dict] = [U.tiles(tl, dec=nd)]
    if adj == "none" and any(a == "S" and "%" in t for _, a, t in ev):
        c.warn("Dönemde bölünme, bedelsiz ya da bedelli var: ham fiyatlar birbiriyle karşılaştırılamaz. Değişim sütunu yine düzeltilmiş kapanışa göredir.")
    if any(r["odd"] == 1 for r in W):
        c.warn("Bazı günlerin bülten satırı bir önceki kapanışla uyuşmuyor; o günlerin fiyatı ve hacmi yanlış olabilir. Olay sütununda işaretli.")
    old = f"{tr.day(wk)} öncesi haftalık kapanışlardan." if wk else ""
    if len(W) > 2:
        dd, cc = U.thin([r["d"] for r in W], [_r(r["c"]) for r in W], 700)
        out.append(U.row(U.line("Kapanış", [U.series(c.code, dd, cc, kind="area", color=1)], f="px", dec=nd, h=170, ranges=False, marks=_marks(ev), refs=[(_r(av), "Ortalama")], note=" ".join(x for x in (old, cizgiler(ev, "temettü ve bölünme" if ya else "temettü ve sermaye işlemi")) if x)), _hist_bins([x for x, _ in ds], "Günlük değişimlerin dağılımı", bp=rt), w=(3, 2)))
    cols = [U.col("d", "Tarih" if f == "D" else "Dönem sonu", "date", al="l"), U.col("k", "Gün", "int", tip="Dönemdeki işlem günü sayısı"), U.col("o", "Açılış", "px", dec=nd), U.col("h", "Yüksek", "px", dec=nd), U.col("l", "Düşük", "px", dec=nd), U.col("c", "Kapanış", "px", dec=nd),
            U.col("ch", "Değişim", fx, heat=not rt, tip="Düzeltilmiş önceki kapanışa göre: bölünme ve temettü düşüş sayılmaz" if eq or ya and not yarim else "Önceki kapanışa göre"),
            U.col("b", bn, "pct", tip="Endeksin aynı aralıktaki değişimi" + (f", {CCY.get(ccy, ccy)} cinsinden" if ccy else "")), U.col("x", "XU100'e göre" if not ya else "Endekse göre", "pct", tip=f"(1 + değişim) ÷ (1 + {bn} değişimi) − 1"),
            U.col("v", "Miktar", "big", tip="İşlem gören adet" + (", bölünmeye göre düzeltilmiş" if eq and adj != "none" or ya else "")), U.col("val", "Tutar", "big", tip="İşlem değeri" + (f", {unit}" if unit else "")),
            U.col("w", "AOF", "px", tip="Ağırlıklı ortalama fiyat; kapanışla aynı düzeltmeyle"), U.col("n", "İşlem sayısı", "int"), U.col("sz", "Ort. işlem", "big", tip="Tutar ÷ işlem sayısı"),
            U.col("ss", "Açığa satış", "pc", tip="Açığa satış tutarı ÷ işlem tutarı. Yalnız hissenin açığa satışa açık olduğu günlerde veri var. Ayrıntısı ACS ekranında"), U.col("e", "Olay")]
    cols = [x for x in cols if x["id"] in has and (ohl or x["id"] not in ("o", "h", "l"))]
    more = len(rows) - HP_MAX
    note = {"split": "Fiyat ve miktar bölünme ve bedelsize göre düzeltildi.", "all": "Fiyatlar temettü dahil düzeltildi.", "none": "Fiyatlar tahtada görüldüğü gibi, düzeltmesiz."}[adj] if eq or ya else ""
    out.append(U.table({"D": "Günlük", "W": "Haftalık", "M": "Aylık", "Q": "Çeyreklik", "Y": "Yıllık"}[f] + " fiyatlar", cols, rows[:HP_MAX], limit=130, search=False, dense=True,
                       note=" ".join(x for x in (note, f"En yeni {tr.fmt(HP_MAX, 0)} satır gösteriliyor; {tr.fmt(more, 0)} eski satır için tarih aralığı ver ya da sıklığı büyüt." if more > 0 else "", old) if x)))
    return out


# --- COMP ----------------------------------------------------------------------------------------------------------
ASSETS = ["IDX:XU100", "CMD:GRAMALTIN", "FX:USDTRY", "FX:EURTRY", "MAC:TLREF", "MAC:TUFE", "W:SPX", "CRY:BTCUSD", "MAC:MEVDUAT3A"]
WORLDX = ["IDX:XU100", "W:SPX", "W:NDX", "W:SX5E", "W:DAX", "W:NKY", "W:HSI", "W:EEM", "W:IBOV", "W:NIFTY"]
BIST_KINDS = ("EQ", "IDX", "ETF", "FON", "MAC")
SHORT = {"MAC:TLREF": "TLREF", "MAC:MEVDUAT3A": "Mevduat", "MAC:TUFE": "TÜFE", "ENF": "Enflasyon", "FAIZ": "Kısa faiz"}


def _label(sym: str) -> str:
    return SHORT.get(sym) or SHORT.get(sym.split(":")[0]) or sym.split(":")[-1]


def _sinif() -> List[str]:
    """Varlık sınıfları kümesi: ülkenin endeksi, S&P 500, dünya, altın, döviz, Bitcoin. Türkiye dışında faiz ve enflasyonu comp() birimin ülkesinden ekler."""
    e = evim.ev()
    if e.bist:
        return ASSETS
    k = "FX:EURUSD" if e.ccy == "USD" else next((s for s, u in [dunya.usd_pair(e.ccy)] if u < 0), "")          # doların o parayla değeri
    return [s for s in dict.fromkeys(["W:NDX" if e.id == "US" else e.idx, "US:SPY", "US:VT", "CMD:XAUUSD", k, "CRY:BTCUSD"]) if s and inst.get(s)]


def _borsalar() -> List[str]:
    """Dünya borsaları kümesi; kullanıcının ülkesi başta."""
    e = evim.ev()
    return WORLDX if e.bist else [s for s in dict.fromkeys([e.idx, *WORLDX[1:], "IDX:XU100"]) if s]


def _warm(syms: Sequence[str]) -> None:
    """Dış serilerin geçmişini birlikte tazeler; ulaşılamayan kaynak eldekiyle geçilir."""
    xs = [s for s in syms if not expr.is_expr(s) and s.split(":")[0] in inst.WORLD + ("FON",)]
    need = list(dict.fromkeys(xs + ["FX:USDTRY"] if xs else []))

    def one(s):
        try:
            bars.ensure(s)
        except (FetchError, UserError):
            pass
    req.each(one, need, 12)


def _rf_for(d0: int, d1: int, ccy: str) -> Tuple[Optional[float], str]:
    """Dönemin risksiz getirisi, yıllık bileşik %: TLREF'in, başka parada o ülkenin politika faizinin dönemdeki birikimi. Verisi yoksa lirada bugünkü oran."""
    u = RL.para_ulke(ccy or "TRY")
    if u != "TUR":
        h = H.worth("FAIZ:" + u, d0, d1, ccy)[0] if u else {"d": []}
        n = (tr.to_date(h["d"][-1]) - tr.to_date(h["d"][0])).days if h["d"] else 0
        if n < 20 or (tr.to_date(h["d"][0]) - tr.to_date(d0)).days > 20:
            return None, ""
        x = stats.cagr(h["c"][0], h["c"][-1], n)
        return x, f"{RL.ulke_adi(u)} politika faizinin bu dönemdeki birikimi, enflasyondan sonra yıllık %{tr.fmt(x, 1)}" if ccy == "REEL" else f"{RL.ulke_adi(u)} politika faizinin bu dönemdeki birikimi, yıllık %{tr.fmt(x, 1)}"
    h = H.worth("MAC:TLREF", d0, d1, ccy)[0]
    if h["d"] and h["d"][0] - d0 < 20 and len(h["d"]) > 20:
        n = (tr.to_date(h["d"][-1]) - tr.to_date(h["d"][0])).days
        x = stats.cagr(h["c"][0], h["c"][-1], n)
        return x, f"TLREF'in bu dönemdeki birikimi, yıllık %{tr.fmt(x, 1)}" + (" reel" if ccy == "REEL" else "")
    if ccy == "REEL":
        return None, ""
    x, t = rf()
    return x, "Bugünkü " + t


def _comp_list(c) -> Tuple[List[str], str, bool]:
    """Karşılaştırılacak semboller, küme kodu ve listenin programın seçimi olup olmadığı."""
    has = bool(c.r)
    ya = yb.yabanci(c)
    words = {x for x, _ in PER} | {"USD", "EUR", "TL", "TRY", "REEL", "VARLIK", "SEKTOR", "ENDEKS", "DUNYA", "KOL", evim.ev().ccy} | ({c.r["ccy"]} if ya else set())      # denetim sözcükleri; ALTIN burada semboldür
    yerli = c.r["kind"] in BIST_KINDS if has else evim.ev().bist
    extra = [a for a in c.args if tr.fold(a).upper() not in words]
    c.args = [a for a in c.args if a not in extra]
    sets = [("", "Kendi listem"), ("varlik", "Varlık sınıfları")] + ([("sektor", "Sektörü")] if has and c.r["kind"] == "EQ" else [("kol", "Sanayi kolu")] if ya and not etf.is_fund(c.r) else []) + ([("endeks", "BIST sektörleri")] if yerli or evim.ev().bist and not ya else []) + [("dunya", "Dünya borsaları")]
    k = c.opt("k", "Küme", sets, "" if has or "q" in c.p or extra else "varlik")
    if k == "varlik":
        xs = _sinif()
        return ([c.sym] if has and c.sym not in xs else []) + xs, k, True
    if k == "endeks":
        return ["IDX:" + x for x in ("XU100", "XBANK", "XUSIN", "XHOLD", "XULAS", "XKMYA", "XMANA", "XGIDA", "XELKT", "XTCRT", "XGMYO", "XBLSM", "XILTM", "XINSA", "XTAST", "XSGRT", "XMADN", "XTRZM", "XSPOR", "XTEKS") if inst.get("IDX:" + x)], k, True
    if k == "dunya":
        xs = _borsalar()
        return ([c.sym] if has and c.sym not in xs else []) + [s for s in xs if inst.get(s)], k, True
    if k == "kol":
        return [s for s in yb.kiyas_listesi(c.r, 8) if s not in ("W:SPX", "IDX:XU100", "CMD:GRAMALTIN", "CMD:XAUUSD", evim.ev().idx) or s == yb.ana(c.r)[0]], k, True
    if k == "sektor":
        sec = c.r.get("sector")
        _, sn = market.snap()
        xs = sorted((x for x in sn if sn[x].get("sector") == sec and x != c.code), key=lambda x: -(sn[x].get("mcap") or 0))[:14]
        sx = inst.sector_index(sec)
        return [c.sym] + (["IDX:" + sx] if sx else []) + ["IDX:XU100"] + ["EQ:" + x for x in xs], k, True
    base = [c.sym] if has else []
    if ya and not extra:
        base = yb.kiyas_listesi(c.r)
    elif has and not extra:
        sx = inst.sector_index(c.r.get("sector")) if c.r["kind"] == "EQ" else None
        base += ([f"IDX:{sx}"] if sx else []) + [s for s in (("IDX:XU100", "CMD:GRAMALTIN", "FX:USDTRY", "MAC:TLREF", "MAC:TUFE") if yerli or evim.ev().bist else _sinif()) if s != c.sym]
    for a in extra:
        base += [x for x in a.replace(";", ",").split(",") if x]
    q = listele(base) or ("THYAO, XU100" if evim.ev().bist else listele(_sinif()[:3]))
    return c.syms("q", "Semboller", q, PRICED + ("MAC",), 25, w=330), k, not extra and c.p.get("q", q) == q


def _riskler(x: dict, p: dict, b: dict, a: int, z: int, weekly: bool, year: bool, rf: float) -> Dict[str, Optional[float]]:
    """Serinin a–z dönemindeki riski kendi işlem günlerinden, betası kıyas endeksiyle ortak günlerden: listedeki başka bir borsanın tatilleri hissenin sayısını
    değiştirmez. x: getiri serisi, p: öteki ekranların oynaklık ve beta ölçtüğü seri (bars.basis). year: "1 yıl" onlardaki gibi son 250 işlem günüdür (market.YEAR)."""
    def cut(ds: List[int]) -> List[int]:
        ds = [d for d in ds if a <= d <= z] if not year else [d for d in ds if d <= z][-market.YEAR - 1:]
        return [d for i, d in enumerate(ds) if i + 1 == len(ds) or bars.bucket(d, "W") != bars.bucket(ds[i + 1], "W")] if weekly else ds
    per, cx, cp, cb = 52 if weekly else stats.DAYS, *(dict(zip(q["d"], q["c"])) for q in (x, p, b))
    own, com = cut(p["d"]), cut([d for d in p["d"] if d in cb])
    if len(own) < 21:
        return {}
    r = stats.risk(own, [cx.get(d, cp[d]) for d in own], rf, None, per)
    o = stats.risk(com, [cp[d] for d in com], rf, [cb[d] for d in com], per) if len(com) > 20 else {}
    dd = [d for d in p["d"] if own[0] <= d <= z]                                          # düşüş haftalık seçimden geçmez: dip hafta ortasında da olabilir
    return {"vol": stats.vol([cp[d] for d in own], per), "sharpe": r.get("sharpe"), "beta": o.get("beta"), "corr": o.get("corr"), "dd": (stats.max_dd(dd, [cp[d] for d in dd]) or {}).get("dd")}


@fn("COMP", "Getiri kıyası", "Hisse", opt=PRICED + ("MAC",), alias=("KIYAS", "KARSILASTIR"), topics=("eod",), refresh=600, desc="Hisse, endeks, altın, döviz, mevduat, enflasyon ve dünya borsalarının aynı dönemdeki getirisi; oynaklık, en sert düşüş, Sharpe, beta, takvim yılları", ex="THYAO COMP 3Y")
def comp(c):
    """Bütün getiriler seçilen birimdedir ve hissede temettü dahildir. Mevduat ve TLREF, faizin yeniden yatırıldığı birikimdir.
    ABD ve dünya hissesiyle açılırsa birim hissenin kendi parası, kıyas endeksi kendi borsasınınkidir; farklı paralar günün kuruyla aynı birime çevrilir."""
    ya, yurt = yb.yabanci(c), evim.ev()
    syms, k, hazir = _comp_list(c)
    kind = lambda s: "X" if expr.is_expr(s) else s.split(":")[0]
    yerli = yurt.bist or (kind(c.sym) in BIST_KINDS if c.r else k == "endeks" or k == "" and all(kind(s) in BIST_KINDS for s in syms))            # yalnız BIST'e bakanın kıyası XU100, birimi TL'dir
    B, bn = yb.ana(c.r) if ya else ("IDX:XU100", "XU100") if yerli or not yurt.idx else (yurt.idx, kiyas.short(yurt.idx))          # kıyas endeksi
    p, d0, d1 = _window(c, "1Y")
    ilk = c.r["ccy"] if ya else "TRY" if yerli else yurt.ccy
    ops = ("TRY", "USD", "EUR", "ALTIN")
    ops = [x for x in dict.fromkeys(((ilk,) if ilk not in ops else ()) + ((yurt.ccy,) if yurt.ccy not in ops else ()) + ops) if x != "TRY" or yerli or ilk == x]
    ccy = c.opt("ccy", "Birim", [(x, birim_adi(x) if x in ("TRY", "USD", "EUR", "ALTIN") else yb.para(x)) for x in ops] + [("REEL", "Reel")], ilk)
    un = UNIT_NAME.get(ccy) or yb.para(ccy)
    if k != "" and c.r and c.sym not in syms:
        syms = [c.sym] + syms
    if ccy != "TRY":
        syms = [s for s in syms if s != "MAC:TUFE"]
    yer = RL.para_ulke(ccy)                                                                    # enflasyonun ve faizin ülkesi, IMF kodu; gram altında boş
    if hazir and k in ("", "varlik") and yer and yer != "TUR":
        syms += ["FAIZ:" + yer] + ["ENF:" + yer] * (ccy != "REEL")
    bad = [s for s in syms if kind(s) == "RT" or s.startswith("MAC:") and s not in H.MONEY]
    if bad:
        c.warn(f"{', '.join(_label(s) for s in bad)}: faiz ya da gösterge serisinin getirisi olmaz, listeden çıkarıldı. Faiz için TLREF ve MEVDUAT3A, enflasyon için TUFE yazabilirsin.")
        syms = [s for s in syms if s not in bad]
    _warm(syms)
    lo = min(tr.ymd(tr.to_date(d0) - dt.timedelta(days=20)) if d0 else 0, ago(years=11) // 10000 * 10000 + 1201)
    S: Dict[str, dict] = {}
    for s in dict.fromkeys(syms + [B]):
        try:
            h, wk = H.worth(s, lo, d1, ccy)
        except (FetchError, UserError, NoData) as e:
            c.warn(f"{_label(s)}: {e.message() if isinstance(e, FetchError) else e}")
            continue
        if h["d"]:
            S[s] = {"d": h["d"], "c": h["c"], "wk": wk, "at": bars.asof(h["d"], h["c"], 12)}
        elif s in syms and kind(s) != "FAIZ":                                                   # politika faizi yayımlanmayan ülkede satır yoktur
            c.warn(f"{_label(s)} için bu dönemde veri yok")
    syms = [s for s in syms if s in S]
    if not syms or B not in S:
        raise NoData("Karşılaştırılacak seri bulunamadı", "Örnek: `COMP THYAO PGSUS XU100`")
    yarim = [(_label(s), yb.eksik(r, wfin.own(r))) for s in syms if kind(s) in inst.FOREIGN for r in [inst.get(s)] if r]
    for w in dict.fromkeys(w for _, w in yarim if w):
        c.warn(f"{w}: {', '.join(s for s, x in yarim if x == w)}. Getirisi olduğundan düşük görünür.")
    ref = c.sym if ya and c.sym in S else "IDX:XU100" if "IDX:XU100" in S and any(kind(s) in BIST_KINDS for s in syms) else next((s for s in syms if kind(s) not in ("CRY",)), syms[0])
    grid = [d for d in S[ref]["d"] if d <= d1]
    i0 = max(0, bisect_left(grid, d0) - 1)
    late = [(S[s]["d"][0], s) for s in syms if S[s]["d"][0] > grid[i0] and (tr.to_date(S[s]["d"][0]) - tr.to_date(grid[i0])).days > 12]
    if late and hazir:                   # programın seçtiği listede yeni hisse bütün dönemi kısaltmasın; kullanıcının yazdığı listede kalır
        drop = [s for _, s in late if s != c.sym]
        syms = [s for s in syms if s not in drop]
        if drop:
            c.warn(f"Dönem başında verisi olmayanlar dışarıda bırakıldı: {', '.join(_label(s) for s in drop)}.")
        late = [x for x in late if x[1] in syms]
    if late:
        d, s = max(late)
        i0 = bisect_left(grid, d)
        if i0 >= len(grid) - 1:
            raise NoData(f"{_label(s)} serisi yeterli değil")
        c.warn(f"{_label(s)} {tr.day(d)} gününde başlıyor; karşılaştırma bütün seriler için o günden yapıldı.")
    grid = grid[i0:]
    V = {s: [S[s]["at"](d) for d in grid] for s in dict.fromkeys(syms + [B])}
    ok = [i for i in range(len(grid)) if all(V[s][i] for s in V)]
    grid, V = [grid[i] for i in ok], {s: [v[i] for i in ok] for s, v in V.items()}
    if len(grid) < 3:
        raise NoData("Ortak işlem günü yeterli değil")
    a, z = grid[0], grid[-1]
    days = (tr.to_date(z) - tr.to_date(a)).days

    real = [s for s in V if not H.birikim(s)]
    weekly = days > 1100 or any(S[s]["wk"] > a for s in real)
    per = 52 if weekly else stats.DAYS
    rfv, rft = _rf_for(a, z, ccy)
    enf = "" if ccy == "REEL" or not yer else "MAC:TUFE" if yer == "TUR" else "ENF:" + yer                      # birimin ülkesindeki fiyatlar
    gece = "" if not yer else "MAC:TLREF" if yer == "TUR" else "FAIZ:" + yer                                     # ve gecelik faizi
    cpi = H.worth(enf, a, z)[0] if enf else None
    cr = _pct(cpi["c"][-1], cpi["c"][0]) if cpi and cpi["d"] else None
    tl = H.worth(gece, a, z, ccy)[0] if gece else None
    tlr = _pct(tl["c"][-1], tl["c"][0]) if tl and tl["d"] and (tr.to_date(tl["d"][0]) - tr.to_date(a)).days < 10 else None
    br = _pct(V[B][-1], V[B][0])
    Y = {s: H.year_returns(S[s]["d"], S[s]["c"], H.odd_days(s[3:]) if kind(s) == "EQ" else ()) for s in syms}
    infl = H.year_returns(*[H.worth(enf, lo, d1)[0][q] for q in ("d", "c")]) if enf else {}
    rows = []
    for s in syms:
        v, m = V[s], H.birikim(s)
        q = {} if m else _riskler(S[s], H.worth(s, lo, d1, ccy, "split")[0] if kind(s) in inst.FOREIGN else S[s], S[B], a, z, weekly, p == "1Y", rfv or 0.0)
        r = None if expr.is_expr(s) else inst.get(s)
        ret = _pct(v[-1], v[0])
        wins = [y for y in Y[s] if Y[s][y] is not None and infl.get(y) is not None and y < z // 10000]
        ulk = RL.ulke_adi(s.partition(":")[2]) if kind(s) in H.YERLI else ""
        rows.append({"s": s, "code": U.cell(_label(s), f"{ulk}: tüketici fiyatları" if kind(s) == "ENF" else f"{ulk}: politika faiziyle birikim, yaklaşık mevduat", cmd="REEL" if yer == yurt.ulke else "WECO") if ulk else U.cell(_label(s), sym=s, cmd=None if expr.is_expr(s) else f"{s} DES"), "name": ulk or H.MONEY.get(s) or (r["name"] if r else "İfade"), "ret": ret, "cagr": stats.cagr(v[0], v[-1], days) if days >= 365 else None, "x": None if s == B else _rel(ret, br), "real": _rel(ret, cr) if s != enf else None,
                     "tl": _rel(ret, tlr) if s != gece else None, "vol": q.get("vol"), "dd": q.get("dd"), "sh": q.get("sharpe") if rfv is not None else None, "beta": q.get("beta") if s != B else None, "corr": q.get("corr") if s != B else None,
                     "win": f"{sum(1 for y in wins if Y[s][y] > infl[y])}/{len(wins)}" if wins and s != enf else None, "_s": "hl" if c.r and s == c.sym else ""})
    c.sub = f"{tr.day(a)} – {tr.day(z)}, {un}"
    if any(kind(s) in BIST_KINDS for s in (*syms, B)):
        c.src("Borsa İstanbul", z)
    if any(kind(s) in H.YERLI for s in syms):
        enf_kaynak(c, yer)
    for n, ks in (("Yahoo", inst.FOREIGN), ("CNBC", ("W", "CMD", "RT", "FX")), ("Binance", ("CRY",)), ("TEFAS", ("FON",)), ("TCMB EVDS", ("MAC",))):
        q = [S[s]["d"][-1] for s in syms if kind(s) in ks]
        if q:
            c.src(n, min(q))

    show = syms[:8]
    ss = []
    for i, s in enumerate(show):
        d, v = U.thin(grid, [round(x / V[s][0] * 100, 2) for x in V[s]], 500)
        ss.append(U.series(_label(s), d, v, color=i + 1, dash=H.birikim(s)))
    out: List[dict] = [U.line(f"{tr.day(a)} gününde yatırılan 100 {un if ccy != 'REEL' else f'{reel_para()} (enflasyondan arındırılmış)'}", ss, f="n1", h=330, base=True, log=True, ranges=False,
                              note=" ".join(x for x in ("Kesikli çizgiler faiz birikimi ve enflasyon." if any(H.birikim(s) for s in show) else "", f"Grafikte ilk 8 seri var; ötekiler tabloda." if len(syms) > 8 else "") if x))]
    yk = "cagr" if days >= 365 else "ret"
    pts = [{"x": round(r["vol"], 2), "y": round(r[yk], 2), "l": _label(r["s"]), "sym": r["s"], "n": r["name"], "g": {"EQ": 0, "US": 0, "INT": 0, "IDX": 1, "FX": 2, "CMD": 2}.get(kind(r["s"]), 3)} for r in rows if r["vol"] is not None and r[yk] is not None]
    if len(pts) > 1:
        ty = stats.cagr(tl["c"][0], tl["c"][-1], days) if tlr is not None and days >= 365 else tlr
        left = U.scatter("Risk ve getiri", pts, ("Oynaklık, yıllık", "pc"), ("Yıllık bileşik getiri" if days >= 365 else "Dönem getirisi", "pct", ty), h=300, groups=["Hisse", "BIST endeksi", "Döviz ve emtia", "Diğer"], note="Sol üst köşe daha iyi: az dalgalanma, çok getiri." + ("" if ty is None else " Yatay çizgi TLREF birikimi; altında kalanlar gecelik faizi geçemedi." if yer == "TUR" else " Yatay çizgi kısa vadeli faizin birikimi; altında kalanlar onu geçemedi."))
        q = sorted(rows, key=lambda r: -r["ret"])[:16]
        right = U.bars("Dönem getirisi", [_label(r["s"]) for r in q], [{"name": "Getiri", "v": [round(r["ret"], 2) for r in q]}], f="pct", horiz=True, sign=True, cmds=[None if expr.is_expr(r["s"]) or kind(r["s"]) in H.YERLI else f"{r['s']} GP" for r in q], refs=[(round(cr, 2), "Enflasyon")] if cr is not None else [])
        out.append(U.row(left, right, w=(3, 2)))
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("ret", "Getiri", "pct", heat=True, tip="Dönem getirisi; hissede temettü dahil"), U.col("cagr", "Yıllık bileşik", "pct", tip="Bir yıldan kısa dönem yıllığa çevrilmez"),
            U.col("x", "XU100'e göre" if B == "IDX:XU100" else "Endekse göre", "pct", tip=f"(1 + getiri) ÷ (1 + {bn} getirisi) − 1. {bn} " + ("temettüyü de sayan bir endekstir" if inst.gross(B) else "fiyat endeksidir, temettü içermez")), U.col("real", "Enflasyona göre", "pct", tip=(f"{RL.ulke_adi(yer)} enflasyonundan arındırılmış getiri; dönem enflasyonu %{tr.fmt(cr, 1)}" if cr is not None else "Enflasyondan arındırılmış getiri")),
            U.col("tl", "TLREF'e göre", "pct", tip="Aynı parayı gecelik faizde biriktirmeye göre fark" + (f"; TLREF birikimi %{tr.fmt(tlr, 1)}" if tlr is not None else "")) if yer == "TUR" else U.col("tl", "Kısa faize göre", "pct", tip="Aynı parayı merkez bankasının politika faizinde biriktirmeye göre fark" + (f"; faizin birikimi %{tr.fmt(tlr, 1)}" if tlr is not None else "")), U.col("vol", "Oynaklık", "pc", tip=f"{'Haftalık' if weekly else 'Günlük'} getirilerin yıllık standart sapması"),
            U.col("dd", "En sert düşüş", "pct", tip="Dönem içinde zirveden dibe en büyük kayıp"), U.col("sh", "Sharpe", "n2", tip=f"(Ortalama getiri − risksiz faiz) ÷ oynaklık. Risksiz faiz: {rft}" if rft else ""), U.col("beta", "Beta", "n2", tip=f"{bn}'e karşı" if B == "IDX:XU100" else f"Endekse karşı: {bn}"), U.col("corr", "Korelasyon", "n2", tip=f"{bn} ile"),
            U.col("win", "TÜFE üstü yıl" if yer == "TUR" else "Enfl. üstü yıl", "str", al="r", tip="Tamamlanan takvim yıllarında enflasyonun üstünde getiri sağladığı yıl sayısı, son 10 yıl")]
    use = {x for r in rows for x in r if r[x] is not None}
    out.append(U.table("Karşılaştırma", [x for x in cols if x["id"] in use], rows, sort=["ret", -1], search=False, note=f"Oynaklık ve düşüş her serinin kendi işlem günlerinden{', son 250 gün' if p == '1Y' and not weekly else ''}; beta ve korelasyon {bn} ile ortak {'haftalardan' if weekly else 'günlerden'}. {'Yabancı hissede bunlar yalnız fiyattan ölçülür, getiri ise temettü dahildir. ' if any(kind(s) in inst.FOREIGN for s in syms) else ''}Grafikte kapalı borsanın son kapanışı taşınır."))
    ps = [("m1", "1 ay"), ("m3", "3 ay"), ("m6", "6 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"), ("y3", "3 yıl"), ("y5", "5 yıl")]
    n = {s: bisect_right(S[s]["d"], z) if H.birikim(s) else len(S[s]["d"]) for s in syms}      # faiz birikimi ve TÜFE her güne yazılır; dönemleri borsanın son gününden sayılır
    R = {s: rets(S[s]["d"][:n[s]], S[s]["c"][:n[s]]) for s in syms}
    lab = [_label(s) if kind(s) in H.YERLI else s if expr.is_expr(s) else {"v": _label(s), "cmd": f"{s} GP"} for s in syms]
    ys = [y for y in range(z // 10000 - 10, z // 10000 + 1) if any(Y[s].get(y) is not None for s in syms)]
    out.append(U.row(U.heat("Son dönemler", lab, [l for _, l in ps], [[_r(R[s].get(q), 2) for q, _ in ps] for s in syms], f="pct", dec=1, scale="dir", lo=-60, hi=60, note="Her serinin kendi son kapanışından geriye."),
                     U.heat("Takvim yılları", lab, [str(y) for y in ys], [[_r(Y[s].get(y), 2) for y in ys] for s in syms], f="pct", dec=1, scale="dir", lo=-100, hi=100, note=f"{ys[-1]} yılı sürüyor.") if ys else None, w=(2, 3) if len(ys) > 5 else (1, 1)))
    if len(syms) > 1:
        out.append(U.defs("Buradan", [{"cmd": "CORR " + " ".join(s for s in syms if not H.birikim(s))[:200], "l": "CORR", "v": "aynı serilerin korelasyonu"}] + ([{"cmd": f"{c.sym} GP cmp={','.join(_label(s) for s in syms if s != c.sym and not H.birikim(s))[:80]}", "l": f"{c.code} GP", "v": "aynı serileri fiyat grafiğinde karşılaştır"}] if c.r else []), look="cmd"))
    return out


# --- SEAG ----------------------------------------------------------------------------------------------------------
SEAG_KINDS = tuple(k for k in PRICED if k not in ("RT", "FUT", "OPT"))
SIG = {2: ("Belirgin", "", "Fark, aynı anda bakılan bütün gruplar hesaba katılsa bile rastlantıyla zor açıklanır"), 1: ("Zayıf", "", "Tek başına bakılsa anlamlı görünürdü; bu kadar çok gruba birden bakınca böyle bir fark rastlantıyla da çıkar"),
       0: ("Rastlantı olabilir", "mute", "Fark, örneğin olağan dalgalanmasından büyük değil")}


def _grow(label: str, v: List[float], rest: List[float], tests: int, **kw) -> dict:
    """Mevsimsellik tablosunun satırı: grubun özeti, geri kalana göre farkı ve anlamlılığı."""
    g = H.group_stats(v, rest, tests)
    if not g["n"]:
        return dict({"g": label, "n": 0}, **kw)
    n = g["n"]
    return dict({"g": label, "n": n, "avg": _r(g["avg"], 3), "med": _r(g["med"], 3), "up": round(g["up"], 1), "best": _r(g["best"], 2), "worst": _r(g["worst"], 2), "diff": _r(g["diff"], 3), "t": _r(g["t"], 2) if n >= 5 else None,
                 "sig": U.cell("Örnek az", "En az 5 örnek gerekir", "mute") if n < 5 or g["t"] is None else U.cell(SIG[g["sig"]][0], SIG[g["sig"]][2] + f". Eşik: t en az {tr.fmt(g['crit'], 1)}.", SIG[g["sig"]][1])}, **kw)


@fn("SEAG", "Mevsimsellik", "Hisse", kinds=SEAG_KINDS, expr_ok=True, alias=("MEVSIM", "MEVSIMSELLIK"), topics=("eod",), refresh=900, desc="Yıl yıl aylık getiriler, ay ortalamaları ve rastlantı sınaması, bu yılın ortalama yıla göre gidişi, haftanın günü ve ay dönümü etkisi", ex="XU100 SEAG")
def seag(c):
    """Bir ayın ortalaması tek başına bir şey söylemez: örnek sayısına ve sonuç sütununa bak. Enflasyon yüksekken TL getiriler her ayı iyi gösterir; reel ya da XU100'e göre seçeneği bunu ayıklar."""
    k = c.r["kind"]
    ya, own = yb.yabanci(c), c.r.get("ccy") or ""
    ops = [("", yb.para(own) if ya else {"TRY": "TL", "USD": "Dolar"}.get(own, "Kendi birimi"))] + [x for x in units(c.r) if x[0] in ("USD", evim.ev().ccy)]
    if k != "X" and own and (own == evim.ev().ccy or bars.rate(own, evim.ev().ccy)):
        ops.append(("REEL", reel_adi(own)))
    if k in ("EQ", "ETF", "FON", "IDX") and c.code != "XU100":
        ops.append(("XU100", "XU100'e göre"))
    b = c.opt("b", "Birim", ops, "")
    ny = c.opt("y", "Geçmiş", [("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl"), ("T", "Tümü")], "T")
    yarim = yb.eksik(c.r, wfin.own(c.r)) if ya else ""
    if yarim:
        c.warn(f"{yarim}; getiriler yalnız fiyattan hesaplandı.")
    h, wk = H.worth(c.sym, 0, 99999999, "" if b in ("", "XU100") else b, "split" if yarim else "all")
    d, v = h["d"], h["c"]
    if len(d) < 25:
        raise NoData(f"{c.code} için geçmiş çok kısa", "Aylık karşılaştırma için en az birkaç ay işlem görmüş olmalı.")
    if b == "XU100":
        x = bars.hist("IDX:XU100", max(0, d[0] - 100))
        at = bars.asof(x["d"], x["c"], 12)
        q = [(a, y / at(a)) for a, y in zip(d, v) if at(a)]
        d, v = [a for a, _ in q], [y for _, y in q]
    c.src({"EQ": "Borsa İstanbul", "IDX": "Borsa İstanbul", "ETF": "Borsa İstanbul", "FON": "TEFAS", "CRY": "Binance", "X": "Hesaplandı"}.get(k, "Yahoo" if ya else "CNBC"), d[-1])
    if b == "REEL":
        enf_kaynak(c, evim.ev().ulke)
    bist = k in ("EQ", "IDX", "ETF", "FON")
    bad = H.odd_days(c.code) if k == "EQ" else []
    M = H.month_returns(d, v, bad)
    Y = H.year_returns(d, v, bad)
    now = tr.ymd(cal.today()) // 100
    y1 = d[-1] // 10000
    done = [m for m in M if M[m] is not None and m < now]              # süren ay ortalamaya girmez
    first = min([m // 100 for m in M if M[m] is not None], default=y1)
    if ny != "T":
        first = max(first, y1 - int(ny))
    done = [m for m in done if m // 100 >= first]
    years = [y for y in range(y1, first - 1, -1)]
    if not done:
        raise NoData(f"{c.code} için tamamlanmış ay yok", "En az bir tam ay geçmesi gerekir.")
    if len(years) - 1 < 5:
        c.warn(f"Yalnız {len(done)} tam ay var. Ay ortalamaları birkaç gözleme dayanıyor; mevsim etkisi diye okunmamalı.")
    by = {a: [M[m] for m in done if m % 100 == a] for a in range(1, 13)}
    al = [M[m] for m in done]
    what = {"": yb.para(own) if ya else "", "REEL": "reel" if own == evim.ev().ccy else f"reel {reel_para()}", "XU100": "XU100'e göre"}.get(b) or UNIT_NAME.get(b) or yb.para(b)
    c.sub = ", ".join(x for x in (f"{first}–{y1}" if first < y1 else str(y1), what, ("yalnız fiyat" if yarim else "temettü dahil") if ya or k == "EQ" else "") if x)

    # özet
    t = cal.date()
    a0, a1 = t.month, t.month % 12 + 1
    av = lambda a: stats.mean(by[a]) if by[a] else None
    hit = lambda a: f"{sum(1 for x in by[a] if x > 0)}/{len(by[a])} kez artı" if by[a] else "geçmiş yok"
    rank = sorted((a for a in by if len(by[a]) >= 3), key=lambda a: -av(a))
    keys, ap, mp = H.year_path(d, v, [y for y in years if y < y1], bad)
    cur = [(x, (y / p0 - 1) * 100) for p0 in [next((y for x, y in zip(reversed(d), reversed(v)) if x // 10000 < y1), None)] if p0 for x, y in zip(d, v) if x // 10000 == y1]
    out: List[dict] = []
    tl = [(f"{tr.AYLAR[a0 - 1]} ortalaması", av(a0), "pct", hit(a0), "str", "Geçmiş yılların aynı ayı; süren ay katılmadı") if by[a0] else None, (f"{tr.AYLAR[a0 - 1]} {y1}, şu ana dek", M.get(now), "pct") if M.get(now) is not None else None,
          (f"{tr.AYLAR[a1 - 1]} ortalaması", av(a1), "pct", hit(a1), "str", "Sıradaki ay") if by[a1] else None]
    if rank:
        tl += [("En iyi ay", tr.AYLAR[rank[0] - 1], "str", f"ortalama {_sp(av(rank[0]))}"), ("En zayıf ay", tr.AYLAR[rank[-1] - 1], "str", f"ortalama {_sp(av(rank[-1]))}")]
    if cur and keys:
        i = bisect_right(keys, cur[-1][0] % 10000) - 1
        n = len([y for y in years if y < y1 and Y.get(y) is not None])
        tl.append((f"{y1}, yılbaşından beri", cur[-1][1], "pct", f"aynı günde ortalama {_sp(ap[i])}", "str", f"Ortalama yıl: {n} tam yılın aynı gündeki ortalama birikimi"))
    if any(tl):
        out.append(U.tiles(tl))

    # ısı haritası
    cols = list(tr.AY) + ["Yıl"]
    mat, lab = [], []
    if len(done) > 12:
        lab += ["Ortalama", "Medyan"]
        yv = [Y[y] for y in years if y < y1 and Y.get(y) is not None]
        mat += [[_r(av(a), 2) for a in range(1, 13)] + [_r(stats.mean(yv), 2) if yv else None], [_r(stats.median(by[a]), 2) if by[a] else None for a in range(1, 13)] + [_r(stats.median(yv), 2) if yv else None]]
    for y in years:
        lab.append(str(y))
        mat.append([_r(M.get(y * 100 + a), 2) for a in range(1, 13)] + [_r(Y.get(y), 2)])
    lim = max(4.0, round(stats.quantile([abs(x) for x in al], 0.9) or 10, 0))
    out.append(U.heat("Aylık getiriler", lab, cols, mat, f="pct", dec=1, scale="dir", lo=-lim, hi=lim, note=" ".join(x for x in (f"{tr.month(now)} sürüyor; ortalamaya katılmadı." if M.get(now) is not None else "", "Boş hücre: o ay öncesinde fiyat yok" + (" ya da ay içinde fiyat günlük sınırın dışına taşmış, yani kaydı şüpheli." if bad else "."), f"{tr.day(wk)} öncesinde ay sonu, ayın son haftalık kapanışıdır." if wk else "") if x)))

    # aylar tablosu
    rows = []
    for a in range(1, 13):
        rest = [M[m] for m in done if m % 100 != a]
        rows.append(_grow(tr.AYLAR[a - 1], by[a], rest, 12, _s="hl" if a == a0 else "", a=a))
    gc = lambda name, dec: [U.col("g", name, "str"), U.col("n", "Örnek", "int"), U.col("avg", "Ortalama", "pct", dec=dec, heat=True), U.col("med", "Medyan", "pct", dec=dec), U.col("up", "Artı oranı", "pc", dec=0, tip="Artıyla kapanan örneklerin oranı"), U.col("diff", "Farkı", "pct", dec=dec, tip="Ortalamanın, geri kalan bütün örneklerin ortalamasından farkı"),
                             U.col("t", "t", "n1", tip="Farkın standart hatasına oranı. Büyükse rastlantı olma olasılığı küçüktür"), U.col("sig", "Sonuç", "str"), U.col("best", "En iyi", "pct"), U.col("worst", "En kötü", "pct")]
    ln = None
    if keys and cur:
        yy = y1 * 10000
        dd = [yy + q for q in keys]
        ss = [U.series(f"{y1}", [x for x, _ in cur], [_r(y, 2) for _, y in cur], color=1), U.series("Ortalama yıl", dd, [_r(x, 2) for x in ap], color=2, dash=True), U.series("Medyan yıl", dd, [_r(x, 2) for x in mp], color=3, dash=True)]
        ln = U.line("Bu yılın gidişi ve ortalama yıl", ss, f="pct", h=300, ranges=False, zero=True, note=f"Yılbaşından birikimli getiri. Ortalama ve medyan {len([y for y in years if y < y1 and Y.get(y) is not None])} tam yıldan; tahmin değildir.")
    if len(done) >= 24:
        out.append(U.row(U.table("Aylar", gc("Ay", 2), rows, search=False, note="Fark ve t, ayı öteki on bir ayla karşılaştırır; sıfırla değil. Enflasyonlu yıllarda bütün ayların ortalaması artıdır."), ln, w=(3, 2)))

    # gün etkileri, yalnız günlük veriden
    j = bisect_left(d, max(wk, first * 10000))
    skip = set(bad) | (set(H.gap_days(d)) if bist else set())
    r, g = H.day_groups(d[max(0, j - 1):], v[max(0, j - 1):], skip)
    if len(r) >= 120:
        wd = [x for x in range(7) if len(g.get(f"g{x}", [])) >= 8]
        rr = []
        for x in wd:
            rr.append(_grow(tr.GUN[x], g[f"g{x}"], [y for z in wd if z != x for y in g[f"g{z}"]], len(wd)))
        if k != "CRY":
            rr.append(_grow("Ay dönümü", g.get("donum", []), g.get("orta", []), 2))
            rr.append(_grow("Ayın geri kalanı", g.get("orta", []), g.get("donum", []), 2))
            allr = [y for _, y in r]
            for key, l in (("once", "Uzun tatil öncesi"), ("sonra", "Uzun tatil sonrası")):
                if len(g.get(key, [])) >= 5:
                    rr.append(_grow(l, g[key], allr, 2))
        out.append(U.row(U.table("Gün etkileri", gc("Gün", 3), rr, nosort=True, search=False, note=f"{tr.fmt(len(r), 0)} günlük getiri. Ay dönümü ayın son işlem günü ile sonraki ilk üç gündür; uzun tatil arada en az dört kapalı gün demektir. İşlem maliyeti düşülmedi: günlük %0,1'lik fark alım satım masrafını karşılamaz."),
                         U.bars("Haftanın günü, ortalama getiri", [tr.GUN[x] for x in wd], [{"name": "Ortalama", "v": [round(stats.mean(g[f"g{x}"]), 3) for x in wd]}], f="pct", sign=True, h=230, labels=False), w=(3, 2)))
    return out


# --- YAB -----------------------------------------------------------------------------------------------------------
YPER = [("w1", "Hafta"), ("m1", "Ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")]
YLONG = {"w1": "1 hafta", "m1": "1 ay", "m3": "3 ay", "ytd": "yılbaşından beri", "y1": "1 yıl"}


def _yback(f: "H.Foreign") -> Dict[str, Optional[int]]:
    st = market.period_starts(f.days[-1])
    return {k: f.back(st[k]) for k, _ in YPER}


def _yrow(f: "H.Foreign", c: str, B: Dict[str, Optional[int]]) -> dict:
    """Bir hissenin oranı ve dönem değişimleri, puan."""
    r, n = f.R[c], len(f.days) - 1
    return {k: r[n] - r[i] if i is not None and r[n] is not None and r[i] is not None else None for k, i in B.items()}


def _yavg(f: "H.Foreign", codes: Sequence[str], B: Dict[str, Optional[int]]) -> dict:
    """Ağırlıklı oran ve değişimi. Değişim aynı hisselerle ölçülür: yeni halka arz ortalamayı oynatmasın."""
    n = len(f.days) - 1
    out = {"r": f.avg(codes, n)}
    for k, i in B.items():
        both = [c for c in codes if i is not None and c in f.R and f.R[c][n] is not None and f.R[c][i] is not None and f.cap(c, i)]
        out[k] = f.avg(both, n) - f.avg(both, i) if both else None
    return out


@fn("YAB", "Yabancı payı", "Hisse", opt=("EQ",), uni=True, alias=("YABANCI", "FOREIGN"), topics=("eod", "snap"), refresh=900, desc="Halka açık paylarda yabancı oranı: piyasa geneli ve seyri, sektörler, en çok artan ve azalan; hissede fiyatla ilişkisi, sektör ve endeksle kıyası", ex="THYAO YAB",
    only=("Yabancı oranı İş Yatırım'dan gelir ve yalnız Borsa İstanbul paylarını kapsar.", "RV N"))
def yab(c):
    """Oran, halka açık payların yüzde kaçının yabancıda olduğudur (İş Yatırım). Net alım tutarı kestirimdir: oran değişimi × fiili dolaşım × ortalama fiyat."""
    f = H.foreign()
    if len(f.days) < 2:
        raise NoData("Yabancı oranı henüz yüklenmedi", "Arka plan işi günde birkaç kez dener; durumu `SRC` ekranında.")
    c.src("İş Yatırım", f.days[-1], "eod" if (cal.date() - tr.to_date(f.days[-1])).days < 6 else "stale")
    c.sub = tr.day(f.days[-1])
    return _yab1(c, f) if c.r else _yab0(c, f)


def _yab0(c, f: "H.Foreign") -> list:
    sn = universe(c, "")
    p = c.opt("p", "Dönem", YPER, "m1")
    mn = c.num("min", "En az ort. hacim, mn TL", 20, 0)
    _left(c)
    B, n = _yback(f), len(f.days) - 1
    cs = [x for x in sn if x in f.R and f.R[x][n] is not None]
    if not cs:
        raise NoData("Bu evrende yabancı oranı yok")
    a = _yavg(f, cs, B)
    big = members("XU030") or set()
    i = B[p]
    if i is None:
        raise NoData(f"Yabancı oranı bu dönem için yeterince geriye gitmiyor (ilk gün {tr.day(f.days[0])})", "Daha kısa dönem seç.")
    rows = []
    for x in cs:
        r = _yrow(f, x, B)
        t = f.T.get(x)
        rows.append(dict({k: _r(v, 3) for k, v in r.items()}, code=x, name=name(x), sector=sn[x].get("sector"), r=_r(f.R[x][n], 3), net=f.flow(x, i, n), ret=_r(_pct(t[n], t[i]), 2) if t and t[i] else None, val=sn[x].get("val20"), s=[round(v, 2) for v in f.R[x] if v is not None][-60:]))
        rows[-1]["net"] = None if rows[-1]["net"] is None else round(rows[-1]["net"])
    liq = [r for r in rows if (r["val"] or 0) >= mn * 1e6 and r[p] is not None]
    up, dn = sum(1 for r in liq if r[p] > 0.005), sum(1 for r in liq if r[p] < -0.005)
    flow = {k: sum(f.flow(x, j, n) or 0 for x in cs) for k, j in B.items() if j is not None}
    held = f.held(cs, n)
    fl = sum(f.cap(x, n) or 0 for x in cs)
    lp = YLONG[p]
    out: List[dict] = [U.tiles([("Yabancı payı", a["r"], "pc", "ağırlıklı ortalama", "str", "Hisselerin oranı, fiili dolaşımdaki değerleriyle ağırlıklı")]
                               + [(l, a[k], "pp", _net(flow.get(k)), "str", f"{tr.day(f.days[B[k]])} gününden beri. Oran, yabancının çok tuttuğu hisseler pahalanınca alım olmadan da artar; alttaki tutar yalnız pay değişiminden gelir ve kestirimdir") for k, l in YPER if a.get(k) is not None]
                               + [("Yabancıdaki değer", held, "big", f"dolaşımın %{tr.suf(tr.fmt(held / fl * 100, 1))}" if held and fl else None, "str", "Kestirim: oran × fiili dolaşım × fiyat, TL"), (f"Artan / azalan", f"{up} / {dn}", "str", f"{lp}, {len(liq)} hisse")])]

    g30, oth = [x for x in cs if x in big], [x for x in cs if x not in big]
    ss = [U.series("Seçilen evren", f.days, [_r(f.avg(cs, j), 3) for j in range(n + 1)], color=1)]
    if g30 and oth:
        ss += [U.series("BIST 30", f.days, [_r(f.avg(g30, j), 3) for j in range(n + 1)], color=2), U.series("BIST 30 dışı", f.days, [_r(f.avg(oth, j), 3) for j in range(n + 1)], color=3)]
    wk = f.weeks()
    fw = [(f.days[v], sum(f.flow(x, u, v) or 0 for x in cs)) for u, v in zip(wk, wk[1:])]
    out.append(U.row(U.line("Ağırlıklı yabancı payı", ss, f="pc", dec=2, h=250, ranges=False, note="Bugünkü üyeler ve bugünkü fiili dolaşımla. Fiyat değişimi de ağırlığı oynatır."),
                     U.line("Haftalık net alım, kestirim (TL)", [U.series("Net alım", [d for d, _ in fw], [round(v) for _, v in fw], kind="hist", color="sign")], f="big", h=250, ranges=False, zero=True, note="Oran değişimi × fiili dolaşım × ortalama fiyat; resmi takas verisi değildir. Tek adımda 15 puandan büyük sıçramalar (blok devir, sınıflama) katılmadı."), w=(1, 1)))

    base = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("r", "Oran", "pc", dec=2), U.col(p, "Değişim", "pp", tip="Oran değişimi, puan"), U.col("net", "Net alım", "big", tip="Kestirim, TL"), U.col("ret", "Fiyat", "pct", tip="Aynı dönemde temettü dahil getiri")]
    kw = dict(search=False, limit=12, nosort=True, cmd="{code} YAB")
    q = sorted(liq, key=lambda r: -r[p])
    out.append(U.row(U.table(f"En çok artan, {lp}", base, [r for r in q[:12] if r[p] > 0], **kw), U.table(f"En çok azalan, {lp}", base, [r for r in q[::-1][:12] if r[p] < 0], **kw)))
    q = sorted((r for r in rows if r["net"] is not None), key=lambda r: -r["net"])
    out.append(U.row(U.table(f"En çok alınan, {lp}", base, [r for r in q[:12] if r["net"] > 0], note="Tutar kestirimine göre.", **kw), U.table(f"En çok satılan, {lp}", base, [r for r in q[::-1][:12] if r["net"] < 0], note="Tutar kestirimine göre.", **kw)))

    sec: Dict[str, List[str]] = {}
    for x in cs:
        sec.setdefault(sn[x].get("sector") or "Diğer", []).append(x)
    sr = []
    for s, xs in sec.items():
        y = _yavg(f, xs, B)
        fs = [f.flow(x, i, n) for x in xs]
        sr.append(dict(y, sector=s, n=len(xs), med=med(f.R[x][n] for x in xs), net=sum(v for v in fs if v is not None), held=f.held(xs, n)))
    pts = [{"x": round(r[p], 3), "y": round(r["ret"], 2), "l": r["code"], "sym": "EQ:" + r["code"], "n": r["name"], "g": 0 if r["code"] in big else 1} for r in liq if r["ret"] is not None and (r["code"] in big or abs(r[p]) > 1)]
    rel = [(r[p], r["ret"]) for r in liq if r["ret"] is not None]
    cr = stats.corr([x for x, _ in rel], [y for _, y in rel]) if len(rel) > 20 else None
    out.append(U.row(U.table("Sektörler", [U.col("sector", "Sektör"), U.col("n", "Hisse", "int"), U.col("r", "Ağırlıklı oran", "pc", dec=2), U.col("med", "Medyan", "pc", dec=2)] + [U.col(k, l, "chg", heat=True, tip="Ağırlıklı orandaki değişim, puan") for k, l in YPER if B[k] is not None] + [U.col("net", "Net alım", "big", tip=f"Kestirim, {lp}, TL"), U.col("held", "Yabancıdaki", "big", tip="Yabancıdaki payların değeri, TL (kestirim)")],
                             sr, sort=["r", -1], search=False, cmd="SEKT {sector}", note="Dönem sütunları puandır."),
                     U.scatter(f"Oran değişimi ve getiri, {lp}", pts, ("Oran değişimi", "pp", 0), ("Getiri", "pct", 0), h=430, groups=["BIST 30", "Diğer (oranı 1 puandan çok değişen)"],
                               note=f"Sağ alt: yabancı alırken fiyat düşmüş; sol üst: satarken fiyat çıkmış. {len(rel)} hissede korelasyon {tr.fmt(cr, 2)}." if cr is not None else "") if len(pts) > 5 else None, w=(2, 1)))
    q = sorted(rows, key=lambda r: -r["r"])
    top = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("r", "Oran", "pc", dec=2), U.col("y1", "1 yıl", "pp"), U.col("s", "Seyir", "spark")]
    out.append(U.row(U.table("Yabancı payı en yüksek", top, q[:12], **kw), U.table("Yabancı payı en düşük", top, [r for r in q[::-1] if (r["val"] or 0) >= mn * 1e6][:12], note=f"Günlük hacmi {tr.fmt(mn, 0)} mn TL'nin üstünde olanlar.", **kw)))
    out.append(U.table("Bütün hisseler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("r", "Oran", "pc", dec=2)] + [U.col(k, l, "chg", tip="Orandaki değişim, puan") for k, l in YPER if B[k] is not None] + [U.col("net", "Net alım", "big", tip=f"Kestirim, {lp}, TL"), U.col("ret", "Fiyat", "pct", tip=f"{lp}, temettü dahil"), U.col("s", "Seyir", "spark")],
                       [{k: v for k, v in dict(r, s=r["s"][::3][-22:], val=None).items() if v is not None} for r in rows], sort=["r", -1], limit=30, cmd="{code} YAB", note=_ynote(f)))
    return out


def _net(x: Optional[float]) -> Optional[str]:
    return None if x is None else f"net {'alım' if x >= 0 else 'satım'} {tr.big(abs(x))}"


def _ynote(f: "H.Foreign") -> str:
    t = f"Oran verisi {tr.day(f.days[0])} gününde başlıyor; eskisi haftalık, son haftalar günlük. Dönem sütunları puandır."
    return t + (" Kaynakta eski bir günün aynısı gelen gözlemler atlandı: " + ", ".join(tr.day(d) for d, _ in f.skipped[-4:]) + "." if f.skipped else "")


def _yab1(c, f: "H.Foreign") -> list:
    x, n = c.code, len(f.days) - 1
    if x not in f.R or not any(v is not None for v in f.R[x]):
        raise NoData(f"{x} için yabancı oranı yok", "İş Yatırım'ın listesinde bulunmuyor; işlem görmeyen ya da yeni kodlarda olabilir.")
    R = f.R[x]
    B = _yback(f)
    d, v = [a for a, b in zip(f.days, R) if b is not None], [b for b in R if b is not None]
    if R[n] is None:
        c.warn(f"Son oran {tr.day(d[-1])} gününden.")
    _, sn = market.snap()
    sec = (sn.get(x) or {}).get("sector") or c.r.get("sector")
    peers = [k for k in sn if sn[k].get("sector") == sec and k in f.R]
    x100 = [k for k in (members("XU100") or ()) if k in f.R]
    me = dict(_yrow(f, x, B), r=v[-1])
    S, M, A = _yavg(f, peers, B), _yavg(f, x100, B), _yavg(f, [k for k in sn if k in f.R], B)
    pool = [f.R[k][n] for k in sn if k in f.R and f.R[k][n] is not None]
    net = {k: f.flow(x, i, n) for k, i in B.items() if i is not None}
    val = (sn.get(x) or {}).get("val20")
    fc = f.cap(x, n)
    lo, hi = min(v), max(v)
    yer = (v[-1] - lo) / (hi - lo) * 100 if hi > lo else 0
    out: List[dict] = [U.tiles([("Yabancı payı", v[-1], "pc", tr.day(d[-1]), "str", "Halka açık payların yabancıdaki yüzdesi")] + [(l, me[k], "pp", _net(net.get(k)), "str", "Alttaki tutar kestirimdir: oran değişimi × fiili dolaşım × ortalama fiyat") for k, l in YPER if me.get(k) is not None]
                               + [("Piyasadaki sırası", f"{sum(1 for y in pool if y > v[-1]) + 1}. / {len(pool)}", "str", f"hisselerin %{tr.suf(tr.fmt(stats.rank_pct(v[-1], pool), 0), 'nden')} yüksek"), ("Eldeki aralık", f"%{tr.fmt(lo, 1)} – %{tr.fmt(hi, 1)}", "str", f"{tr.day(d[0])} gününden beri; şimdi " + ("en yüksek hâlinde" if yer > 99.5 else "en düşük hâlinde" if yer < 0.5 else f"dipten zirveye yolun %{tr.suf(tr.fmt(yer, 0), 'nde')}") if hi > lo else None),
                                  ("Yabancıdaki değer", v[-1] / 100 * fc if fc else None, "big", f"{tr.fmt(v[-1] / 100 * fc / val, 1)} günlük hacim" if fc and val else None, "str", "Kestirim: oran × fiili dolaşım × fiyat")])]
    for q, y0, y1 in f.jumps(x):
        c.warn(f"{tr.day(q)} gözleminde oran bir kerede %{tr.fmt(y0, 1)} düzeyinden %{tr.fmt(y1, 1)} düzeyine geçti: blok devir ya da sınıflama değişikliği olabilir, net alım tutarına katılmadı.")
    h = bars.hist(c.sym, tr.ymd(tr.to_date(d[0]) - dt.timedelta(days=3)))
    rng = [(e[0], e[2], "hot" if e[1] == "S" else "mute") for e in _events(x, d[0], 99999999)]
    dv = lambda codes: [None if a is None else a for a in (f.avg(codes, j) for j in range(n + 1))]
    s0, m0 = dv(peers), dv(x100)
    rel = [U.series(x, d, [round(a - v[0], 3) for a in v], color=1)]
    j0 = f.days.index(d[0])
    for nm, q, col in ((f"{sec} (ağırlıklı)", s0, 2), ("XU100 (ağırlıklı)", m0, 3)):
        if q[j0] is not None:
            rel.append(U.series(nm, f.days[j0:], [None if a is None else round(a - q[j0], 3) for a in q[j0:]], color=col))
    out.append(U.row({"t": "stack", "blocks": [U.line("Yabancı payı", [U.series("Oran", d, [round(a, 3) for a in v], kind="area", color=1)], f="pc", dec=2, h=190, ranges=False), U.line("Fiyat", [U.series(x, h["d"], [_r(a) for a in h["c"]], color=2)], f="px", h=170, ranges=False, marks=rng, note="Bölünme düzeltilmiş kapanış, aynı tarihler. " + cizgiler(rng))]},
                     {"t": "stack", "blocks": [U.line("Başından beri değişim, puan", rel, f="chg", h=190, ranges=False, zero=True, note="İlk günkü orana göre fark; hisse, sektörü ve XU100 birlikte."),
                                               U.table("Kıyas", [U.col("n", ""), U.col("r", "Oran", "pc", dec=2)] + [U.col(k, l, "chg", tip="Orandaki değişim, puan") for k, l in YPER if B[k] is not None], [dict(me, n=x, _s="hl"), dict(S, n=f"{sec} (ağırlıklı)"), {"n": f"{sec} (medyan)", "r": med(f.R[k][n] for k in peers), **{k: med(_yrow(f, q, B)[k] for q in peers) for k in B}}, dict(M, n="XU100 (ağırlıklı)"), dict(A, n="Bütün piyasa (ağırlıklı)")], nosort=True, search=False, csv=False)]}, w=(3, 2)))

    # haftalık oran değişimi ile getiri
    T, X = f.T.get(x), f.X
    w = [i for i in f.weeks() if R[i] is not None and T and T[i] and X[i]]
    pts, nxt = [], []
    for a, b in zip(w, w[1:]):
        if (tr.to_date(f.days[b]) - tr.to_date(f.days[a])).days > 16 or abs(R[b] - R[a]) > f.JUMP:
            continue
        r = _rel(_pct(T[b], T[a]), _pct(X[b], X[a]))
        pts.append((R[b] - R[a], r, f.days[b], b))
    ix = {p_[3]: p_[1] for p_ in pts}
    pos = {b: k for k, b in enumerate(w)}
    nxt = [(p_[0], ix[w[pos[p_[3]] + 1]]) for p_ in pts if pos[p_[3]] + 1 < len(w) and w[pos[p_[3]] + 1] in ix]
    if len(pts) >= 12:
        o = stats.ols([p_[1] for p_ in pts], [p_[0] for p_ in pts])
        o2 = stats.ols([y for _, y in nxt], [q for q, _ in nxt]) if len(nxt) >= 12 else None
        t_ = lambda q: "anlamlı" if q and q["t"] and abs(q["t"]) > H.tcrit(q["n"] - 2) else "anlamlı değil"
        a1, a0 = [p_[1] for p_ in pts if p_[0] > 0], [p_[1] for p_ in pts if p_[0] <= 0]
        b1, b0 = [y for q, y in nxt if q > 0], [y for q, y in nxt if q <= 0]
        rows = [{"n": "Aynı hafta", "up": stats.mean(a1), "dn": stats.mean(a0), "nu": len(a1), "nd": len(a0), "r": stats.corr([p_[0] for p_ in pts], [p_[1] for p_ in pts]), "s": t_(o)}, {"n": "Sonraki hafta", "up": stats.mean(b1), "dn": stats.mean(b0), "nu": len(b1), "nd": len(b0), "r": stats.corr([q for q, _ in nxt], [y for _, y in nxt]) if len(nxt) > 2 else None, "s": t_(o2)}]
        fw = [(f.days[b], f.flow(x, a, b)) for a, b in zip(w, w[1:])]
        out.append(U.row(U.scatter("Haftalık oran değişimi ve XU100'e göre getiri", [{"x": round(p_[0], 3), "y": round(p_[1], 2), "l": "", "n": tr.day(p_[2])} for p_ in pts], ("Oran değişimi", "pp", 0), ("XU100'e göre getiri", "pct", 0), line=(o["a"], o["b"]) if o else None, h=330),
                         {"t": "stack", "blocks": [U.table("Yabancı alınca ne olmuş?", [U.col("n", ""), U.col("up", "Oran artınca", "pct", tip="XU100'e göre ortalama getiri"), U.col("nu", "Hafta", "int"), U.col("dn", "Oran azalınca", "pct", tip="XU100'e göre ortalama getiri"), U.col("nd", "Hafta", "int"), U.col("r", "Korelasyon", "n2"), U.col("s", "Sonuç")], rows, nosort=True, search=False, csv=False,
                                                           note="“Aynı hafta” ilişkidir, öngörü değil; işe yarayabilecek olan “sonraki hafta” satırıdır. Örnek bir yıllık, sonuç değişebilir."),
                                                   U.line("Haftalık net alım, kestirim (TL)", [U.series("Net alım", [a for a, b in fw if b is not None], [round(b) for _, b in fw if b is not None], kind="hist", color="sign")], f="big", h=170, ranges=False, zero=True)]}, w=(1, 1)))
    q = [dict(_yrow(f, k, B), code=k, name=name(k), r=f.R[k][n], net=f.flow(k, B["m1"], n) if B["m1"] is not None else None, val=sn[k].get("val20"), s=[a for a in f.R[k] if a is not None][-60:], _s="hl" if k == x else "") for k in peers if f.R[k][n] is not None]
    out.append(U.table(f"{sec}", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("r", "Oran", "pc", dec=2)] + [U.col(k, l, "chg", heat=True, tip="Orandaki değişim, puan") for k, l in YPER if B[k] is not None] + [U.col("net", "Net alım, 1 ay", "big", tip="Kestirim, TL"), U.col("val", "Ort. hacim", "big"), U.col("s", "Seyir", "spark")], q, sort=["r", -1], limit=25, search=False, cmd="{code} YAB", note=_ynote(f)))
    return out


# --- ACS -----------------------------------------------------------------------------------------------------------
SPER = [("6A", "6 ay"), ("1Y", "1 yıl"), ("3Y", "3 yıl"), ("T", "Tümü")]
ACS_NOTE = "Açığa satış payı, o günkü işlem hacminin yüzde kaçının açığa satış emriyle yapıldığıdır. Açık pozisyon değildir: gün içinde kapatılan satışlar da sayılır. Ertesi güne kalan, geri verilmemiş ödünçte görünür."


def _since(p: str) -> int:
    """Seçilen dönemin ilk günü. Uzun süre güncellenmemiş depoda dönem son bültenden geriye sayılır."""
    n = {"3A": 3, "6A": 6, "1Y": 12, "3Y": 36, "5Y": 60}.get(p)
    if not n:
        return 0
    last = mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'") or cal.today()
    return tr.ymd(stats.add_months(tr.to_date(min(last, cal.today())), -n))


def _blank(M: List[list], since: int) -> List[Tuple[int, int, int]]:
    """Piyasada açığa satış verisi olmayan aralıklar."""
    return [g for g in H.gaps([r[0] for r in M], [r[4] >= 20 for r in M]) if g[1] >= since]


def _span(a: int, b: int) -> str:
    return f"{tr.day(a)} – {tr.day(b)}"


def _left(c) -> None:
    """Sembolsüz görünümde komuttan artan sözcük: hisse değilse söylenir, sessizce yutulmaz."""
    if c.args:
        c.other(c.args[0])
        c.warn(f"“{' '.join(c.args)}” bir BIST hissesi değil; piyasa geneli gösteriliyor.")


@fn("ACS", "Açığa satış", "Hisse", opt=inst.STOCKS, alias=("ACIGA", "ACIGASATIS", "SHORT"), topics=("eod", "snap"), refresh=900, desc="Hissenin düşeceğine kim oynuyor. Fransa, İsveç ve Norveç'te fonların adıyla, ABD'de teslim edilemeyen hisseler, BIST'te günlük açığa satış payı; sembolsüz ülke geneli", ex="RNO.PA ACS")
def acs(c):
    """Bültende açığa satışı olan hisseler. Bu hacimdir, açık pozisyon değildir."""
    if _sahip.yabanci(c):
        return _sahip.acs(c)
    if not c.r:
        if c.p.get("f"):
            return _sahip.acs_fon(c, c.p["f"])
        m = _sahip.piyasa(c, _sahip.ACS_ULKE)
        if m != "TR":
            return _sahip.acs_piyasa(c, m)
    M = H.short_market()
    on = [r for r in M if r[4] >= 20]
    if not on:
        raise NoData("Depoda açığa satış verisi yok", "Günlük bülten yüklenince dolar; durumu `SRC` ekranında.")
    c.src("Borsa İstanbul", M[-1][0], "eod")
    return _acs1(c, M, on) if c.r else _acs0(c, M, on)


REG["ACS"].uygun = _sahip.acs_var          # verisi olmayan ülkenin hissesinde sekme çıkmasın


def _acs0(c, M: List[list], on: List[list]) -> list:
    k = c.opt("k", "Sıralama", [("1", "Son gün"), ("5", "5 gün"), ("20", "20 gün"), ("60", "60 gün")], "1")
    p = c.opt("p", "Grafik", SPER, "1Y")
    _left(c)
    d0 = _since(p)
    last = on[-1][0]
    if last < M[-1][0]:
        c.warn(f"Son açığa satış verisi {tr.day(last)} gününden; sonraki bültenlerde açığa satış yok.")
    c.sub = tr.day(last)
    _, sn = market.snap()
    ids = {r[0]: r[1] for r in mdb.tuples("SELECT i.id,i.code FROM inst i WHERE i.kind='EQ' AND i.id IN (SELECT inst FROM bist WHERE ss_val>0 AND d>=?)", on[-min(5, len(on))][0])}
    A = H.shorts(list(ids), tr.ymd(tr.to_date(last) - dt.timedelta(days=H.SHORT_BACK + 5)))
    rows = []
    for i, code in ids.items():
        a, x = A.get(i), sn.get(code) or {}
        if not a:
            continue
        n = next((j for j in range(len(a["d"]) - 1, -1, -1) if a["d"][j] <= last), None)
        if n is None or a["d"][n] != last:
            continue
        av = {m: H.rolling_ratio(a["ss"], a["val"], m)[n] for m in (5, 20, 60)}
        own = H.rolling_ratio(a["ss"], a["val"], 60)[n - 1] if n else None          # dünkü 60 günlük ortalama: bugünün kendisi katılmasın
        pool = H.short_pool(a["d"], a["share"], n)
        rows.append({"code": code, "name": name(code), "px": a["c"][n], "pct": x.get("d1"), "s1": a["share"][n], "s5": av[5], "s20": av[20], "s60": av[60], "x": a["share"][n] / own if own and a["share"][n] is not None else None, "z": H.pct_rank(a["share"][n], pool), "np": len(pool),
                     "ss": a["ss"][n], "off": a["avgoff"][n], "m1": x.get("m1"), "w1": x.get("w1"), "sector": x.get("sector"), "s": [None if v is None else round(v, 2) for v in a["share"][max(0, n - 29):n + 1]]})
    key = "s" + k
    lab = dict([("1", "son gün"), ("5", "5 gün"), ("20", "20 gün"), ("60", "60 gün")])[k]

    d, sh = [r[0] for r in M], [r[1] / r[2] * 100 if r[4] >= 20 and r[2] else None for r in M]
    a20, a60 = (H.rolling_ratio([r[1] if r[4] >= 20 else None for r in M], [r[2] for r in M], q) for q in (20, 60))
    z = on[-1]
    now = z[1] / z[2] * 100
    j = d.index(last)
    pool = H.short_pool(d, sh, j)
    jump = sorted((r for r in rows if (r["x"] or 0) >= 1.5), key=lambda r: -r["x"])
    low = sorted((r for r in rows if r["x"] is not None and r["x"] <= 0.5), key=lambda r: r["x"])
    out: List[dict] = [U.tiles([("Açığa satış payı", now, "pc", "açığa satılan hisselerin hacminde", "str", "Açığa satış tutarı ÷ açığa satış görülen hisselerin toplam işlem hacmi"),
                                ("20 günlük ortalama", a20[j], "pc", f"son gün {tr.fmt(now / a20[j], 2)} katı" if a20[j] else None, "str"),
                                ("60 günlük ortalama", a60[j], "pc", _before(a60, sh, j), "str", "Önceki dönemle büyük fark, payın düzeyinin kalıcı değiştiğini gösterir; o zaman yıllık yüzdelik yanıltır"),
                                ("Geçmişteki yeri", H.pct_rank(now, pool), "n0", f"100 üzerinden; son {len(pool)} verili gün", "str", "0: dönemin en düşüğü, 100: en yükseği"),
                                ("Açığa satış tutarı", z[1], "big", f"bütün hisse hacminin %{tr.suf(tr.fmt(z[1] / z[3] * 100, 1))}", "str"),
                                ("Hisse sayısı", z[4], "int", "hepsi BIST 50 üyesi" if rows and {r["code"] for r in rows} <= (members("XU050") or set()) else "bültende açığa satışı olan", "str", "O gün bültende açığa satışı olan hisseler"),
                                ("Sıçrayan / çekilen", f"{len(jump)} / {len(low)}", "str", "payı 60 günlük ortalamasının 1,5 katını geçen / yarısına inen")])]

    keep = [j for j, x in enumerate(d) if x >= d0]
    blank = [g for g in _blank(M, d0)]
    dd = [d[j] for j in keep]
    h = bars.hist("IDX:XU100", dd[0])
    mk = [(max(a, dd[0]), "Veri yok", "mute") for a, b, _ in blank]
    gap = " Bültende açığa satış olmayan aralıklar: " + "; ".join(_span(a, b) for a, b, _ in blank[-5:]) + "." if blank else ""
    long = len(dd) > 520
    out.append(U.row(U.line("Piyasada açığa satış payı", ([] if long else [U.series("Günlük", dd, [_r(sh[j], 2) for j in keep], kind="hist", color="mute")]) + [U.series("20 günlük ortalama", dd, [_r(a20[j], 2) if sh[j] is not None else None for j in keep], color=1)], f="pc", dec=1, h=220, ranges=False, zero=True, marks=mk, note=ACS_NOTE + gap),
                     U.line("XU100", [U.series("XU100", h["d"], h["c"], color=2)], f="px", h=220, ranges=False, note="Aynı tarihler."), w=(3, 2)))

    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct"), U.col("s1", "Son gün", "pc", heat="seq", tip="Açığa satış tutarı ÷ işlem hacmi"), U.col("s5", "5 gün", "pc", heat="seq", tip="5 günün toplam açığa satışı ÷ toplam hacmi"), U.col("s20", "20 gün", "pc", heat="seq", tip="20 günün toplam açığa satışı ÷ toplam hacmi"),
            U.col("s60", "60 gün", "pc", heat="seq", tip="60 günün toplam açığa satışı ÷ toplam hacmi; günlerin en az %60'ında veri olmalı"), U.col("x", "Kendi ort. katı", "n2", tip="Son günün payı ÷ önceki 60 günün ortalaması"), U.col("z", "Yüzdelik", "n0", tip="Son günün payının, önceki 250 verili gün içindeki yeri (0–100)"),
            U.col("ss", "Tutar", "big", tip="Son gün açığa satılan tutar, TL"), U.col("off", "Fiyat farkı", "pct", tip="Ortalama açığa satış fiyatı, günün ağırlıklı ortalama fiyatına (AOF) göre", dec=2), U.col("m1", "1 ay", "pct", tip="Hissenin 1 aylık getirisi"), U.col("s", "30 gün", "spark")]
    sm = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("pct", "Gün", "pct"), U.col("s1", "Son gün", "pc"), U.col("s60", "60 gün", "pc"), U.col("x", "Katı", "n2"), U.col("ss", "Tutar", "big")]
    pts = [{"x": round(r["s20"], 2), "y": round(r["m1"], 2), "l": r["code"], "sym": "EQ:" + r["code"], "n": r["name"]} for r in rows if r["s20"] is not None and r["m1"] is not None]
    cr = stats.corr([q["x"] for q in pts], [q["y"] for q in pts]) if len(pts) > 15 else None
    out.append(U.row({"t": "stack", "blocks": [U.table("Sıçrayanlar", sm, jump, search=False, nosort=True, limit=10, cmd="{code} ACS", empty="Payı kendi 60 günlük ortalamasının 1,5 katını geçen hisse yok.", note="Son günün payı, önceki 60 günün ortalamasının en az 1,5 katı."),
                                               U.table("Çekilenler", sm, low, search=False, nosort=True, limit=6, cmd="{code} ACS", empty="Payı kendi 60 günlük ortalamasının yarısına inen hisse yok.", note="Son günün payı, önceki 60 günün ortalamasının yarısı ya da altı.")]},
                     U.scatter("20 günlük açığa satış payı ve 1 aylık getiri", pts, ("20 günlük pay", "pc", None), ("1 aylık getiri", "pct", 0), h=400, note=f"Sağ alt: çok açığa satılıp düşen; sağ üst: çok açığa satılıp yükselen. Korelasyon {tr.fmt(cr, 2)}, {len(pts)} hisse; aynı dönemin ilişkisi, öngörü değil." if cr is not None else "") if len(pts) > 5 else None))
    out.append(U.table(f"Açığa satış payı, {lab}", cols, rows, sort=[key, -1], cmd="{code} ACS", note="20 günlük pay, tarayıcıdaki (`EQS`) açığa satış alanıyla aynı hesaptır."))
    od = _odunc.piyasa(c)
    if od:                                                       # payı ödünç almanın maliyeti: cümlesi en üstte, tabloları hacim grafiğinin altında
        out[2:2] = od[1]
        out[:0] = od[0]
    return out


def _before(avg: Sequence[Optional[float]], sh: Sequence[Optional[float]], j: int, m: int = 60) -> Optional[str]:
    """60 günlük ortalamanın, ondan önceki verili 60 günün sonundaki değeri."""
    k = [i for i in range(j) if sh[i] is not None]
    v = avg[k[-m]] if len(k) >= m else None
    return None if v is None else f"önceki 60 günde %{tr.fmt(v, 1)}"


def _acs1(c, M: List[list], on: List[list]) -> list:
    p = c.opt("p", "Dönem", SPER, "1Y")
    a = H.shorts([c.r["id"]]).get(c.r["id"])
    have = [j for j, v in enumerate(a["share"]) if v is not None] if a else []
    if not have:
        raise NoData(f"{c.code} için açığa satış kaydı yok", f"Bültende bu hisse için hiç açığa satış görünmüyor. {tr.day(on[-1][0])} günü {on[-1][4]} hissede vardı; liste için `ACS`.")
    d, sh = a["d"], a["share"]
    n = have[-1]
    if d[n] < M[-1][0]:
        c.warn(f"{c.code} için son açığa satış kaydı {tr.day(d[n])} gününden. Sonraki bültenlerde bu hissede açığa satış görünmüyor.")
    c.sub = tr.day(d[n])
    m1 = {r[0]: r for r in M}[d[n]]
    R = {m: H.rolling_ratio(a["ss"], a["val"], m) for m in (5, 20, 60)}
    pool = H.short_pool(d, sh, n)
    peers = {}
    for i, code, ss, val in mdb.tuples("SELECT i.id,i.code,t.ss_val,b.val FROM bist t JOIN bars b ON b.inst=t.inst AND b.d=t.d JOIN inst i ON i.id=t.inst AND i.kind='EQ' WHERE t.d=? AND t.ss_val>0", d[n]):
        if val:
            peers[code] = (ss / val * 100, ss)
    mk = m1[1] / m1[2] * 100 if m1[2] else None
    t = lambda m: (f"{m} günlük ortalama", R[m][n], "pc", None if not R[m][n] else f"son gün {tr.fmt(sh[n] / R[m][n], 2)} katı", "str", f"Son {m} günün toplam açığa satışı ÷ toplam işlem hacmi")
    out: List[dict] = [U.tiles([("Açığa satış payı", sh[n], "pc", tr.day(d[n]), "str", "Açığa satış tutarı ÷ günün işlem hacmi"), t(5), t(20),
                                ("60 günlük ortalama", R[60][n], "pc", _before(R[60], sh, n), "str", "Önceki dönemle büyük fark, payın düzeyinin kalıcı değiştiğini gösterir; o zaman yıllık yüzdelik yanıltır"),
                                ("Geçmişteki yeri", H.pct_rank(sh[n], pool), "n0", f"100 üzerinden; son {len(pool)} verili gün", "str", "0: dönemin en düşüğü, 100: en yükseği"),
                                ("Piyasaya göre", sh[n] / mk if mk else None, "n2", f"katı; piyasa %{tr.fmt(mk, 1)}" if mk else None, "str", "Hissenin payı ÷ açığa satış olan hisselerin toplam payı"),
                                ("Açığa satılan tutar", a["ss"][n], "big", f"{sum(1 for v in peers.values() if v[1] > (a['ss'][n] or 0)) + 1}. sırada, {len(peers)} hisse" if peers else None, "str"),
                                ("Ort. açığa satış fiyatı", a["px"][n], "px", _off(a["px"][n], a["c"][n], "kapanışın") if a["px"][n] else None, "str", "Açığa satış tutarı ÷ adedi; o günün ham fiyatıyla")])]
    d0 = max(_since(p), d[have[0]])
    if d[n] < d0:                      # hissede veri seçilen dönemden önce bitmiş
        d0 = tr.ymd(tr.to_date(d[n]) - dt.timedelta(days=370))
        c.warn("Seçilen dönemde veri yok; hissenin son verili yılı gösteriliyor.")
    keep = [j for j, x in enumerate(d) if x >= d0]
    dd = [d[j] for j in keep]
    blank = H.gaps(dd, [sh[j] is not None for j in keep])
    mk_ = [(x, "Veri yok", "mute") for x, _, _ in blank[-6:]]
    gap = "Bu hissede veri olmayan aralıklar: " + "; ".join(_span(x, y) for x, y, _ in blank[-5:]) + "." if blank else ""
    big = len(dd) > 520
    h = bars.hist(c.sym, d0)
    ev = [(x, e, "hot" if q == "S" else "mute") for x, q, e in _events(c.code, d0, 99999999)] if not big else []
    off = [(d[j], a["off"][j]) for j in keep if a["off"][j] is not None]
    x_ = bars.hist(c.sym, adj="all")
    b_ = bars.hist("IDX:XU100")
    fx, fb = dict(zip(x_["d"], x_["c"])), dict(zip(b_["d"], b_["c"]))
    prev = [None] + R[60][:-1]
    sig = [v / q if v is not None and q else None for v, q in zip(sh, prev)]
    G = H.after_groups(d, sig, [fx.get(x) for x in d], [fb.get(x) for x in d], 5, H.gap_days(d))
    rows = [{"g": ("En düşük", "Düşük", "Orta", "Yüksek", "En yüksek")[i], "k": f"{tr.fmt(g['lo'], 2)} – {tr.fmt(g['hi'], 2)}", "n": g["n"], "r0": g["r0"], "r1": g["r1"], "r5": g["r5"], "sig": U.cell(SIG[g["test"]["sig"]][0], SIG[g["test"]["sig"]][2], SIG[g["test"]["sig"]][1])} for i, g in enumerate(G)]
    blk = [U.line("Ortalama açığa satış fiyatı, kapanışa göre", [U.series("Fark", [x for x, _ in off], [_r(v, 2) for _, v in off], kind="hist", color="sign")], f="pct", dec=2, h=165, ranges=False, zero=True, note="Eksi: açığa satanlar kapanışın altından satmış, gün sonunda zararda. Artı: kapanıştan pahalıya satmış.") if len(off) > 5 else None]
    if rows:
        first = d[next(j for j, v in enumerate(sig) if v is not None)]
        blk.append(U.table("Açığa satış artınca ne olmuş?", [U.col("g", "Pay"), U.col("k", "Ort. katı", "str", al="r", tip="Payın, önceki 60 günün ortalamasına oranı"), U.col("n", "Gün", "int"), U.col("r0", "O gün", "pct", dec=2), U.col("r1", "Ertesi", "pct", dec=2), U.col("r5", "5 gün", "pct", dec=2), U.col("sig", "Fark", tip="Ertesi gün getirisinin öteki gruplardan farkı")], rows, nosort=True, search=False, csv=False,
                           note=f"XU100'e göre ortalama getiri, {tr.day(first)} gününden beri verili günler. Günler, payın önceki 60 günlük ortalamaya oranına göre beşe bölündü."))
    out.append(U.row({"t": "stack", "blocks": [U.line("Açığa satış payı", ([] if big else [U.series("Günlük", dd, [_r(sh[j], 2) for j in keep], kind="hist", color="mute")]) + [U.series("20 günlük", dd, [_r(R[20][j], 2) if sh[j] is not None else None for j in keep], color=1), U.series("60 günlük", dd, [_r(R[60][j], 2) if sh[j] is not None else None for j in keep], color=2)], f="pc", dec=1, h=220, ranges=False, zero=True, marks=mk_, note=ACS_NOTE + (" " + gap if gap else "")),
                                               U.line("Fiyat", [U.series(c.code, h["d"], [_r(v) for v in h["c"]], color=3)], f="px", h=170, ranges=False, marks=ev, note="Bölünme düzeltilmiş kapanış, aynı tarihler. " + cizgiler(ev))]},
                     {"t": "stack", "blocks": [b for b in blk if b]}, w=(3, 2)))
    T = []
    for j in have[::-1][:250]:
        T.append({"d": d[j], "c": a["c"][j], "pct": _pct(fx.get(d[j]), fx.get(d[j - 1])) if j else None, "val": a["val"][j], "ss": a["ss"][j], "sh": sh[j], "a20": R[20][j], "x": sig[j], "px": a["px"][j], "off": a["off"][j], "av": a["avgoff"][j]})
    rk = sorted(((v[0], k, v[1]) for k, v in peers.items()), reverse=True)
    pos = next((i for i, r in enumerate(rk) if r[1] == c.code), None)
    last, sn = market.snap()
    pr = [{"i": i + 1, "code": k, "s1": v, "ss": q, "s20": (sn.get(k) or {}).get("ss20"), "pct": (sn.get(k) or {}).get("d1") if d[n] == last else None, "_s": "hl" if k == c.code else ""} for i, (v, k, q) in enumerate(rk)]
    out.append(U.row(U.table("Gün gün", [U.col("d", "Tarih", "date"), U.col("c", "Kapanış", "px"), U.col("pct", "Gün", "pct", tip="Temettü dahil"), U.col("sh", "Pay", "pc", heat="seq"), U.col("a20", "20 gün", "pc"), U.col("x", "Kendi ort. katı", "n2", tip="Önceki 60 günün ortalamasına göre"), U.col("ss", "Tutar", "big"), U.col("val", "İşlem hacmi", "big"), U.col("px", "Ort. fiyat", "px", tip="Ortalama açığa satış fiyatı"), U.col("off", "Kapanışa göre", "pct", dec=2), U.col("av", "AOF'ye göre", "pct", dec=2)], T, sort=["d", -1], limit=20, search=False),
                     U.table(f"Aynı gün öteki hisseler", [U.col("i", "Sıra", "int"), U.col("code", "Kod", "sym"), U.col("s1", "Pay", "pc", heat="seq"), U.col("s20", "20 gün", "pc"), U.col("ss", "Tutar", "big")] + ([U.col("pct", "Gün", "pct")] if d[n] == last else []), pr, limit=20, search=False, sort=["i", 1], cmd="{code} ACS", note=f"{c.code} {pos + 1}. sırada." if pos is not None else "") if pr else None, w=(2, 1)))
    od = _odunc.hisse(c, _since(p))
    if od:                                                       # payı ödünç almanın maliyeti: cümlesi ve kutuları en üstte, grafikleri hacim grafiklerinin altında
        out[2:2] = [od[1]] if od[1] else []
        out[:0] = od[0]
    return out


# --- LIKI ----------------------------------------------------------------------------------------------------------
def _dayn(x: Optional[float]) -> str:
    """Gün sayısı metni."""
    return "–" if x is None else "1 günden az" if x < 1 else f"{tr.fmt(x, 1 if x < 100 else 0)} gün"


def _small(x: Optional[float], unit: str = "%") -> Optional[str]:
    """Küçük sayıda anlamlı iki basamağı korur: %0,073 · %0,0041 · %12,3"""
    if x is None:
        return None
    a = abs(x)
    return unit + tr.fmt(x, 1 if a >= 10 else 2 if a >= 0.1 or not a else min(5, 1 - int(math.floor(math.log10(a)))))


def _mn(x: float) -> str:
    """Yuvarlak tutar: 10 mn, 2,5 mr"""
    return f"{_trim(x / 1e9, 2)} mr" if x >= 1e9 else f"{_trim(x / 1e6, 3)} mn"


def _exit_controls(c) -> Tuple[float, float]:
    x = c.num("x", "Pozisyon, mn TL", 10, 0.001)
    y = c.num("y", "Günlük hacmin yüzdesi", 10, 0.1, 100)
    return x * 1e6, y


SPREAD_TIP = "Son görülen alış ve satış kotasyonu arasındaki fark ÷ ortası (15 dakika gecikmeli). Tavanda ya da tabanda tek taraf kaldığında boştur"
AMI_TIP = "Amihud ölçüsü: 1 milyon TL'lik işlem başına ortalama mutlak fiyat değişimi, baz puan; son 60 gün. Yüksekse fiyat az parayla oynuyor"


@fn("LIKI", "Likidite", "Hisse", opt=("EQ",), uni=True, alias=("LIKIDITE", "LIQ", "HACIM"), topics=("eod", "snap"), refresh=900, desc="Ortalama hacim, işlem sayısı ve büyüklüğü, fiyat etkisi, makas, haftanın günlerine göre hacim, pozisyonu kaç günde kapatırsın; endeksteki sırası. Sembolsüz: bütün hisseler", ex="THYAO LIKI",
    only=("Likidite Borsa İstanbul'un günlük bülteninden hesaplanır. Yabancı hissenin günlük işlem adedi HP tablosundadır.", "HP GIP GP"))
def liki(c):
    """Süre = pozisyon ÷ (ortalama günlük hacim × seçilen yüzde). Fiyat etkisi karekök kuralıyla kaba kestirimdir."""
    L = H.liquidity()
    c.src("Borsa İstanbul", market.panel(260).days[-1], "eod")
    return _liki1(c, L) if c.r else _liki0(c, L)


def _makas(T: Dict[str, tuple], code: str) -> Optional[float]:
    t = T.get(code)
    return (t[1] - t[0]) / ((t[1] + t[0]) / 2) * 100 if t else None


def _liki0(c, L: Dict[str, dict]) -> list:
    sn = universe(c, "XU100")
    size, y = _exit_controls(c)
    _left(c)
    T = H.touch()
    P = market.panel(260)
    cs = [k for k in sn if k in L and L[k]["v20"] is not None]
    if not cs:
        raise NoData("Bu evrende hacim verisi yok")
    rows = []
    for k in cs:
        z, x = L[k], sn[k]
        rows.append({"code": k, "name": name(k), "px": x.get("px"), "v20": z["v20"], "v5": z["v5"], "v60": z["v60"], "r": z["v5"] / z["v60"] if z["v60"] else None, "tr": z.get("tr20"), "sz": z.get("size"), "turn": z["turn"], "am": z["am"], "mk": _makas(T, k), "tick": z["tick"],
                     "ex": H.exit_days(size, z["v20"], y), "imp": H.impact(size, z["v20"], x.get("vol60")), "sector": x.get("sector")})
    rows.sort(key=lambda r: -r["v20"])
    tot = sum(r["v20"] for r in rows)
    day = [sum(P.V[k][i] or 0 for k in cs) for i in range(len(P.days))]
    top = [sum(sorted((P.V[k][i] or 0 for k in cs), reverse=True)[:10]) / t * 100 if t else None for i, t in enumerate(day)]
    a20 = H.rolling_mean([v or None for v in day], 20)
    one = sum(1 for r in rows if r["ex"] is not None and r["ex"] <= 1)
    mid = med(r["v20"] for r in rows)
    out: List[dict] = [U.tiles([("Günlük hacim, 20 gün", tot, "big", f"{len(rows)} hisse, TL", "str"), ("Son gün", day[-1], "big", f"20 günün %{tr.suf(tr.fmt(day[-1] / tot * 100, 0))}", "str"), ("İlk 10 hissenin payı", sum(r["v20"] for r in rows[:10]) / tot * 100, "pc", "20 günlük hacimde", "str"),
                                ("Medyan hisse", mid, "big", "günlük hacim, TL", "str", "Hisselerin yarısının günlük hacmi bunun altında"), ("Medyan makas", _small(med(r["mk"] for r in rows)), "str", f"{sum(1 for r in rows if r['mk'] is not None)} hissede kotasyon var", "str", SPREAD_TIP),
                                (f"{_mn(size)} TL'yi bir günde", f"{one} hisse", "str", f"hacmin %{tr.suf(_trim(y, 1), 'yle')}; {len(rows) - one} hissede daha uzun", "str")])]
    out.append(U.row(U.line("Günlük işlem hacmi (TL)", [U.series("Günlük", P.days, [round(v) or None for v in day], kind="hist", color="mute"), U.series("20 günlük ortalama", P.days, [None if v is None else round(v) for v in a20], color=1)], f="big", h=210, ranges=False, zero=True, note="Seçilen evrenin bugünkü üyeleriyle."),
                     U.line("Hacmin ilk 10 hissedeki payı", [U.series("İlk 10", P.days, [_r(v, 2) for v in top], color=2)], f="pc", dec=0, h=210, ranges=False, note="Her günün en çok işlem gören on hissesi. Yükselişi, paranın az sayıda hissede toplandığını gösterir."), w=(3, 2)))
    BK = [(1e9, None, "1 mr TL üstü"), (2.5e8, 1e9, "250 mn – 1 mr"), (1e8, 2.5e8, "100 – 250 mn"), (2.5e7, 1e8, "25 – 100 mn"), (1e7, 2.5e7, "10 – 25 mn"), (0, 1e7, "10 mn altı")]
    bk = []
    for a, b, lab in BK:
        q = [r for r in rows if r["v20"] >= a and (b is None or r["v20"] < b)]
        if q:
            bk.append({"b": lab, "n": len(q), "sh": sum(r["v20"] for r in q) / tot * 100, "mk": med(r["mk"] for r in q), "am": med(r["am"] for r in q), "sz": med(r["sz"] for r in q), "turn": med(r["turn"] for r in q), "ex": med(r["ex"] for r in q), "imp": med(r["imp"] for r in q)})
    wk, nw = H.week_share(P.days, day)
    out.append(U.row(U.table("Hacim dilimlerine göre", [U.col("b", "Günlük hacim"), U.col("n", "Hisse", "int"), U.col("sh", "Payı", "pc", tip="Evrenin toplam hacmindeki payı"), U.col("mk", "Makas", "pc", dec=2, tip=SPREAD_TIP), U.col("am", "Fiyat etkisi", "n2", tip=AMI_TIP), U.col("sz", "İşlem boyu", "big", tip="Hacim ÷ işlem sayısı, TL"), U.col("turn", "Devir hızı", "pc", dec=2, tip="Günlük hacim ÷ fiili dolaşımın değeri"),
                                                       U.col("ex", "Kapatma, gün", "n2", tip=f"{_mn(size)} TL'lik pozisyon, günlük hacmin %{tr.suf(_trim(y, 1), 'yle')}"), U.col("imp", "Tahmini etki", "pc", dec=1, tip="Karekök kuralı: günlük oynaklık × √(pozisyon ÷ günlük hacim); kaba kestirim")], bk, nosort=True, search=False, note="Hacim dışındaki sütunlar dilimin medyanıdır."),
                     U.bars("Haftanın günlerine göre hacim", tr.GUN[:5], [{"name": "Haftalık hacimdeki pay", "v": [round(v, 2) for v in wk], "color": 1}], f="pc", h=200, note=f"Beş işlem günlük {nw} haftanın ortalaması; eşit dağılsa her gün %20 olurdu.") if wk else None, w=(2, 1)))
    out.append(U.table("Hisseler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("v20", "Hacim, 20 gün", "big", tip="Ortalama günlük işlem hacmi, TL"), U.col("v5", "5 gün", "big"), U.col("v60", "60 gün", "big"), U.col("r", "5 / 60 gün", "n2", tip="Son 5 günün hacmi ÷ son 60 günün hacmi; 1'in üstü ilginin arttığını gösterir"), U.col("tr", "İşlem sayısı", "int", tip="Günlük ortalama, 20 gün"), U.col("sz", "İşlem büyüklüğü", "big", tip="Hacim ÷ işlem sayısı, TL"),
                                    U.col("turn", "Devir hızı", "pc", dec=2, tip="Günlük hacim ÷ fiili dolaşımın değeri"), U.col("mk", "Makas", "pc", dec=2, tip=SPREAD_TIP), U.col("tick", "Adım", "pc", dec=2, tip="En küçük fiyat adımının fiyata oranı; makas bundan dar olamaz"), U.col("am", "Fiyat etkisi", "n2", tip=AMI_TIP), U.col("ex", "Kapatma, gün", "n2", heat="seq", tip=f"{_mn(size)} TL'lik pozisyon, günlük hacmin %{tr.suf(_trim(y, 1), 'yle')}"), U.col("imp", "Tahmini etki", "pc", dec=1, tip="Karekök kuralı; kaba kestirim")],
                       rows, sort=["v20", -1], limit=40, cmd="{code} LIKI", note="20 günlük hacim, tarayıcıdaki (`EQS`) hacim alanıyla aynıdır. Yeni hissede ortalama, günü yetmiyorsa boştur."))
    return out


SIZES = (1e5, 2.5e5, 5e5, 1e6, 2.5e6, 5e6, 1e7, 2.5e7, 5e7, 1e8, 2.5e8, 5e8, 1e9, 2.5e9, 5e9, 1e10, 2.5e10)
SHARES = (5, 10, 15, 20, 30, 50)


def _liki1(c, L: Dict[str, dict]) -> list:
    z = L.get(c.code)
    if not z:
        x = bars.last_close(c.sym)
        raise NoData(f"{c.code} son 20 işlem gününde işlem görmedi", f"Son işlem günü {tr.day(x[0])}." if x else "")
    size, y = _exit_controls(c)
    p = c.opt("p", "Grafik", SPER[:3], "1Y")
    if z["n"] < 60:
        c.warn(f"Yalnız {z['n']} işlem günü var; bazı ortalamalar hesaplanamadı.")
    _, sn = market.snap()
    x = sn.get(c.code) or {}
    T = H.touch()
    mk = _makas(T, c.code)
    adv = z["v20"] or z["v5"] or z["last"]
    ix = next((k for k in ("XU030", "XU100", "XU500") if c.code in (members(k) or ())), "")
    pool = [k for k in ((members(ix) if ix else None) or L) if k in L and L[k]["v20"] is not None]
    title = dict(SETS)[ix] if ix else "bütün hisseler"
    rank = lambda f, rev=True: (lambda v: None if v is None else f"{sum(1 for k in pool if f(k) is not None and (f(k) > v if rev else f(k) < v)) + 1}. / {sum(1 for k in pool if f(k) is not None)}")(f(c.code))
    out: List[dict] = [U.tiles([("Hacim, 5 gün", z["v5"], "big", None if not z["v60"] or z["v5"] is None else f"60 günün {tr.fmt(z['v5'] / z['v60'], 2)} katı", "str", "Ortalama günlük işlem hacmi, TL"), ("Hacim, 20 gün", z["v20"], "big", f"{title}: {rank(lambda k: L[k]['v20'])}" if z["v20"] is not None else None, "str"), ("Hacim, 60 gün", z["v60"], "big", f"sakin gün {tr.big(z['q25'])}" if z["q25"] is not None else None, "str", "Sakin gün: son 60 günün alt çeyreği"),
                                ("İşlem sayısı", z.get("tr20"), "int", "günlük, 20 gün", "str"), ("İşlem büyüklüğü", z.get("size"), "big", "TL, 20 gün", "str", "Hacim ÷ işlem sayısı"), ("Devir hızı", z["turn"], "pc", "fiili dolaşımın günde el değiştiren payı", "str"),
                                ("Son makas", _small(mk), "str", f"en küçük adım {_small(z['tick'])}" if z["tick"] else None, "str", SPREAD_TIP), ("Fiyat etkisi", _small(z["am"], ""), "str", "bp / 1 mn TL", "str", AMI_TIP)])]
    d_ = lambda v: H.exit_days(size, v, y)
    imp = H.impact(size, adv, x.get("vol60"))
    half = max(mk or 0, z["tick"] or 0) / 2
    kv = [("Pozisyon", f"{_mn(size)} TL"), ("Pay adedi", size / z["px"] if z["px"] else None, "int"), ("Fiili dolaşıma oranı", _small(size / z["free"] * 100) if z["free"] else None), ("20 günlük hacme oranı", _small(size / z["v20"] * 100) if z["v20"] else None),
          ("Süre, 5 günlük hacimle", _dayn(d_(z["v5"]))), ("Süre, 20 günlük hacimle", _dayn(d_(z["v20"])), "str", None, "hot"), ("Süre, 60 günlük hacimle", _dayn(d_(z["v60"]))), ("Süre, sakin günlerde", _dayn(d_(z["q25"])), "str", "Günlük hacim son 60 günün alt çeyreğinde kalırsa"),
          ("Bir günde en çok", z["v20"] * y / 100 if z["v20"] else None, "big", f"Günlük hacmin %{tr.suf(_trim(y, 1))}, TL"), ("Tahmini fiyat etkisi", _small(imp), "str", "Karekök kuralı: günlük oynaklık × √(pozisyon ÷ günlük hacim). Tek günde kapatılırsa; kaba kestirim"),
          ("Yarım makas", _small(half or None), "str", "Son makasın yarısı; kotasyon yoksa yarım fiyat adımı"), ("Tahmini maliyet", size * ((imp or 0) + half) / 100 if imp is not None else None, "big", "Fiyat etkisi + yarım makas, TL. Komisyon ve vergi yok")]
    ses = [(a, z.get(b), "pc", tip) for a, b, tip in (("Açılış seansı", "op", None), ("Kapanış seansı", "cl", None), ("Özel işlem bildirimi", "bl", "Toptan işlemler; fiyat oluşumuna katılmaz")) if z.get(b) is not None]
    rk = [("Hacim", rank(lambda k: L[k]["v20"])), ("İşlem sayısı", rank(lambda k: L[k].get("tr20"))), ("Devir hızı", rank(lambda k: L[k]["turn"])), ("İşlem büyüklüğü", rank(lambda k: L[k].get("size"))), ("Fiyat etkisi (en düşük 1.)", rank(lambda k: L[k]["am"], False)), ("Makas (en dar 1.)", rank(lambda k: _makas(T, k), False))]
    sizes = [a for a in SIZES if adv * 0.008 <= a <= adv * 8] if adv else []
    M = [[_r(H.exit_days(a, z["v20"], b), 2) for b in SHARES] for a in sizes] if z["v20"] and sizes else None
    out.append(U.row({"t": "stack", "blocks": [U.kv("Pozisyonu kapatma hesabı", kv, cols=2), U.kv(f"Sırası, {title}", rk, cols=2), U.kv("Hacmin seanslara dağılımı, 20 gün", ses, cols=2) if ses else None]},
                     U.heat("Kaç günde kapanır?", [f"{_mn(a)} TL" for a in sizes], [f"%{b}" for b in SHARES], M, f="n1", lo=0, hi=20, scale="seq", corner="Pozisyon", dec=1, note="Sütunlar: günlük hacmin yüzde kaçı kadar işlem yapıldığı. 20 günlük ortalama hacimle, işlem günü olarak.") if M else None, w=(1, 1)))

    n = {"6A": 130, "1Y": 260, "3Y": 760}[p]
    P = market.panel(max(260, n))
    i0 = max(len(P.days) - n, next(i for i, v in enumerate(P.C[c.code]) if v is not None))
    k0 = max(0, i0 - 20)
    d, v, t = P.days[k0:], P.V[c.code][k0:], P.T[c.code][k0:]
    cut = i0 - k0
    Q = {r[0]: r[1:] for r in mdb.tuples("SELECT t.d,t.trades,t.open_val,t.close_val,t.block_val,b.h,b.l FROM bist t JOIN bars b ON b.inst=t.inst AND b.d=t.d WHERE t.inst=? AND t.d>=?", c.r["id"], d[0])}
    nt = [(Q.get(q) or (None,))[0] for q in d]
    a20 = H.rolling_mean([q or 0.0 for q in v], 20)
    s20 = H.rolling_ratio(v, nt, 20)
    am = H.rolling_mean(H.illiq(t, v), 20)
    dd = d[cut:]
    out.append(U.row(U.line("Günlük işlem hacmi (TL)", [U.series("Günlük", dd, [None if q is None else round(q) for q in v[cut:]], kind="hist", color="mute"), U.series("20 günlük ortalama", dd, [None if q is None else round(q) for q in a20[cut:]], color=1)], f="big", h=200, ranges=False, zero=True),
                     U.line("İşlem büyüklüğü (TL)", [U.series("20 günlük", dd, [None if q is None else round(q / 100) for q in s20[cut:]], color=2)], f="big", h=200, ranges=False, note="Hacim ÷ işlem sayısı. Büyümesi, iri emirlerin arttığına işaret eder; enflasyon da büyütür."),
                     U.line("Fiyat etkisi (bp / 1 mn TL)", [U.series("Amihud, 20 günlük", dd, [_r(q, 3) for q in am[cut:]], color=3)], f="n2", h=200, ranges=False, zero=True, note="Düşükse aynı para fiyatı daha az oynatıyor."), w=(1, 1, 1)))
    wk, nw = H.week_share(P.days[-260:], P.V[c.code][-260:])
    allv = [sum(P.V[k][i] or 0 for k in L if k in P.V) for i in range(max(0, len(P.days) - 260), len(P.days))]
    wa, _ = H.week_share(P.days[-260:], allv)
    G: Dict[int, dict] = {}
    for i in range(cut, len(d)):
        if v[i] is None:
            continue
        g = G.setdefault(d[i] // 100, {"m": d[i] // 100, "v": 0.0, "n": 0, "t": 0, "am": [], "top": (0, 0)})
        g["v"] += v[i]
        g["n"] += 1
        g["t"] += nt[i] or 0
        g["top"] = max(g["top"], (v[i], d[i]))
        if i and t[i] and t[i - 1] and v[i]:
            g["am"].append(abs(t[i] / t[i - 1] - 1) * 1e4 / (v[i] / 1e6))
    mon = [{"m": k, "v": g["v"] / g["n"], "tr": g["t"] / g["n"], "sz": g["v"] / g["t"] if g["t"] else None, "am": stats.mean(g["am"]) if len(g["am"]) >= 10 else None, "top": g["top"][0], "td": g["top"][1], "n": g["n"]} for k, g in sorted(G.items())]
    dec = 3 if (z["am"] or 1) < 0.1 else 2 if (z["am"] or 1) < 10 else 1
    out.append(U.row(U.table("Ay ay", [U.col("m", "Ay", "ym"), U.col("n", "Gün", "int"), U.col("v", "Günlük hacim", "big", tip="TL"), U.col("tr", "İşlem sayısı", "int", tip="Günlük ortalama"), U.col("sz", "İşlem büyüklüğü", "big"), U.col("am", "Fiyat etkisi", "n2", tip="Amihud, baz puan / 1 mn TL", dec=dec), U.col("top", "En yüksek gün", "big"), U.col("td", "Tarihi", "date")], mon, sort=["m", -1], limit=13, search=False),
                     U.bars("Haftanın günlerine göre hacim", tr.GUN[:5], [{"name": c.code, "v": [round(q, 2) for q in wk], "color": 1}, {"name": "Bütün hisseler", "v": [round(q, 2) for q in wa], "color": 2}], f="pc", h=220, note=f"Haftalık hacimdeki pay, beş işlem günlük {nw} haftanın ortalaması; eşit dağılsa her gün %20 olurdu.") if wk and wa else None, w=(3, 2)))
    return out


# --- TAVAN ---------------------------------------------------------------------------------------------------------
TAVAN_NOTE = "Günlük sınır, baz fiyatın %10 altı ve üstüdür; fiyat adımına yuvarlanır. İlk işlem günü sayılmaz: halka arz fiyatı bültende yok. Sınırın dışına taşan günler (serbest marj ya da kaydı eksik sermaye işlemi) istatistiğe katılmaz."
RUNS = [("T1", "1. tavan"), ("T2", "2. tavan"), ("T3", "3. tavan"), ("T4", "4. tavan"), ("T5", "5. tavan ve sonrası"), ("A1", "1. taban"), ("A2", "2. taban"), ("A3", "3. taban"), ("A4", "4. taban"), ("A5", "5. taban ve sonrası")]


def _run(n: int) -> str:
    return "–" if not n else f"{abs(n)}. {'tavan' if n > 0 else 'taban'}"


def _study_rows(S: dict, keys: Sequence[Tuple[str, str]]) -> List[dict]:
    """Örneği 20'den az olan sonuç yazılmaz."""
    out = []
    for k, lab in keys:
        g = S["g"].get(k)
        if g and g["n"]:
            v = {a: g.get(a) for a, n in (("again", "n"), ("r1", "r1n"), ("r1m", "r1n"), ("r1u", "r1n"), ("gap", "gapn"), ("o5", "o5n"), ("o5m", "o5n"), ("r20", "r20n"), ("r20m", "r20n")) if g.get(n, 0) >= 20}
            out.append(dict(v, k=lab, n=g["n"], _s="i1" if k[1] in "2345" else ""))
    return out


def _study_cols(first: str) -> List[dict]:
    return [U.col("k", first), U.col("n", "Örnek", "int"), U.col("again", "Ertesi gün yine", "pc", tip="Ertesi günü de aynı yönde sınırda kapatanların oranı"), U.col("r1", "Ertesi gün", "pct", dec=2, tip="Kapanıştan ertesi kapanışa ortalama getiri"), U.col("r1m", "Medyan", "pct", dec=2), U.col("r1u", "Artı oranı", "pc", tip="Ertesi gün yükselenlerin oranı", dec=0), U.col("gap", "Açılış farkı", "pct", dec=2, tip="Kapanıştan ertesi günün açılışına"),
            U.col("o5", "Açılıştan 5 gün", "pct", dec=2, tip="Ertesi günün açılışından beşinci günün kapanışına ortalama getiri. Tavanda kapanışta pay bulmak zor olduğundan uygulanabilir olan budur"), U.col("o5m", "Medyan", "pct", dec=2), U.col("r20", "20 gün", "pct", dec=2, tip="Kapanıştan 20 işlem günü sonrasına ortalama"), U.col("r20m", "Medyan", "pct", dec=2)]


def _study() -> dict:
    B = H.board(H.LIMIT_DAY)
    S = H.limit_study(B)
    S.update(d=max(b["d"][-1] for b in B.values()), since=min(b["d"][0] for b in B.values()), codes=len(B), odd=sum(len(b["odd"]) for b in B.values()))
    return S


@fn("TAVAN", "Tavan ve taban", "Hisse", opt=("EQ",), uni=True, alias=("TABAN", "LIMIT"), topics=("quotes", "eod"), refresh=120, desc="Bugün tavan ve taban yapanlar, üst üste seriler, tavanı bozanlar, hacim kuruması; tavandan sonra ne olduğunun istatistiği. Hissede: tavan–taban geçmişi, sıradaki sınırlar", ex="THYAO TAVAN",
    only=("Tavan ve taban Borsa İstanbul'un günlük fiyat sınırıdır; öteki borsaların kuralları farklıdır ve terminalde izlenmez.", "HP GIP TA"))
def tavan(c):
    """İstatistik 13.03.2020'den başlar; o güne kadar sınır %20 idi. Artık işlem görmeyen hisseler de dahildir."""
    return _tavan1(c) if c.r else _tavan0(c)


def _tavan0(c) -> list:
    sn = universe(c, "")
    hepsi = not c.controls[-1]["value"]                  # geçmiş bütün borsanındır; bir endeksin sayısı onunla kıyaslanmaz
    p = c.opt("p", "Grafik", SPER, "1Y")
    _left(c)
    B = H.recent()
    if not B:
        raise NoData("Fiyat geçmişi henüz yüklenmedi", "İlk veri yüklemesi sürüyor; `DURUM` ekranından izleyebilirsin.")
    last = max(b["d"][-1] for b in B.values())
    Q = quotes.market()
    live = {k: q for k, q in Q.items() if q["d"] and q["d"] > last and q["status"] not in ("eod", "stale") and q["px"] and q["prev"]}
    now = len(live) > 100
    rows = []
    for k, b in B.items():
        if k not in sn or b["d"][-1] != last:
            continue
        i = len(b["d"]) - 1
        s, t, run, w, h, l, px, pct = b["s"][i], b["t"][i], b["run"][i], H.vol_x(b, i), b["h"][i], b["l"][i], b["c"][i], sn[k].get("pct")
        if now:
            q = live.get(k)
            if not q:
                continue
            s, t = H.state(q["h"], q["l"], q["px"], q["prev"], 1 if ca.day_factor(k, q["d"]) != 1 else 0)
            run = 0 if not s else run + s if run * s > 0 else s
            m = sum(b["val"][-20:]) / 20 if i >= 19 else None
            h, l, px, pct, w = q["h"], q["l"], q["px"], q["pct"], q["val"] / m if q["val"] and m else None
        z = b["s"][-19:] + [s] if now else b["s"][-20:]
        a = i - abs(run) + (1 if now else 0)                 # serinin başlamasından önceki kapanış
        base = b["c"][a] * b["adj"][a] if run and a >= 0 else None
        lo, hi = H.limits(px)
        rows.append({"code": k, "name": name(k), "sector": sn[k].get("sector"), "px": px, "pct": pct, "s": s, "t": t, "run": run, "up20": sum(1 for v in z if v == 1), "dn20": sum(1 for v in z if v == -1), "w": w, "lock": "evet" if h and h == l else None, "sret": (px / base - 1) * 100 if base else None,
                     "hi": hi, "lo": lo, "m1": sn[k].get("m1"), "val": q["val"] if now else b["val"][i], "top": max(b["run"][-60:] + [run]), "low": min(b["run"][-60:] + [run]), "prev": b["run"][i] if now else (b["run"][i - 1] if i else 0)})
    if now:
        c.warn("Seans sürüyor: tavan ve taban listesi 15 dakika gecikmeli fiyatlarla, kapanışa kadar değişebilir.")
        c.sub = "seans içi"
    else:
        c.src("Borsa İstanbul", last, "eod")
        c.sub = tr.day(last)
    up, dn = sorted((r for r in rows if r["s"] == 1), key=lambda r: (-r["run"], -(r["val"] or 0))), sorted((r for r in rows if r["s"] == -1), key=lambda r: (r["run"], -(r["val"] or 0)))
    bu, bd = [r for r in rows if r["t"] == 1], [r for r in rows if r["t"] == -1]
    was = [r for r in rows if r["prev"] > 0]
    S = c.cached("hisse.tavan.2", 43200, _study, "Hesaplandı")
    days = {d: (a, b) for d, a, b in S["days"]}
    rec: Dict[int, List[int]] = {}                 # istatistik günde iki kez yenilenir; son günlerin sayısı eldeki tablodan
    for b in B.values():
        for d, v in zip(b["d"], b["s"]):
            q = rec.setdefault(d, [0, 0])
            if v:
                q[0 if v > 0 else 1] += 1
    days.update({d: (a, b) for d, (a, b) in rec.items() if d > S["d"] or d in days or a + b})
    pool = [days[d][0] for d in sorted(days)[-250:]]
    out: List[dict] = [U.tiles([("Tavan", len(up), "int", f"son 250 günün %{tr.suf(tr.fmt(H.pct_rank(len(up), pool), 0), 'nden')} çok" if hepsi and len(pool) > 9 else None, "str", None, None), ("Taban", len(dn), "int", None if not up and not dn else f"sınırda kapananların %{tr.suf(tr.fmt(len(dn) / (len(up) + len(dn)) * 100, 0))}", "str"),
                                ("Tavanı bozan", len(bu), "int", f"değenlerin %{tr.suf(tr.fmt(len(bu) / (len(bu) + len(up)) * 100, 0))}" if bu or up else None, "str", "Gün içinde tavana değip altında kapananlar"), ("Tabandan dönen", len(bd), "int", f"değenlerin %{tr.suf(tr.fmt(len(bd) / (len(bd) + len(dn)) * 100, 0))}" if bd or dn else None, "str", "Gün içinde tabana değip üstünde kapananlar"),
                                ("Dünkü tavanlardan süren", f"{sum(1 for r in was if r['s'] == 1)} / {len(was)}", "str", f"geçmişte %{tr.fmt(_again(S, 'T'), 0)}" if hepsi else None, "str", "Bir önceki gün tavanda kapanıp bugün de tavanda olanlar" + ("; altındaki, 2020'den beri bütün tavanların devam oranı" if hepsi else "")),
                                ("En uzun tavan serisi", f"{up[0]['run']} gün" if up else "–", "str", up[0]["code"] if up else None, "str"), ("En uzun taban serisi", f"{-dn[0]['run']} gün" if dn else "–", "str", dn[0]["code"] if dn else None, "str")])]
    base = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct")]
    both = bool(up and dn)
    wide = [] if both else [U.col("m1", "1 ay", "pct"), U.col("val", "İşlem hacmi", "big"), U.col("sector", "Sektör")]

    def lst(title: str, v: List[dict], w1: str, cnt: str, nxt: str) -> dict:
        cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("k", "Seri", "int", tip=f"Üst üste kaçıncı {w1}"), U.col("sret", "Getiri", "pct", tip="Serinin getirisi: başlamasından önceki kapanıştan bugüne, temettü dahil"), U.col(cnt, "20 günde", "int", tip=f"Son 20 işlem gününde kaç kez {w1} yaptı"),
                U.col("w", "Hacim katı", "n2", tip="Bugünkü hacim ÷ önceki 20 günün ortalaması. Çok küçükse sınırda karşı taraf kalmamıştır"), U.col("lock", "Tek fiyat", tip="Gün boyu tek fiyattan işlem gördü: açılıştan kapanışa sınırda kilitli"), U.col(nxt, "Sıradaki", "px", tip=f"Sıradaki seansın {w1} fiyatı")]
        return U.table(title, cols + wide, [dict(r, k=abs(r["run"])) for r in v], search=False, nosort=True, cmd="{code} TAVAN", limit=25)
    if up or dn:
        q = [lst("Tavan yapanlar", up, "tavan", "up20", "hi") if up else None, lst("Taban yapanlar", dn, "taban", "dn20", "lo") if dn else None]
        out.append(U.row(*q) if both else q[0] or q[1])
    d0 = _since(p)
    ds = [d for d in sorted(days) if d >= d0]
    big = len(ds) > 520
    v = [(a, b) for a, b in (days[d] for d in ds)]
    if big:
        A, Z = (H.rolling_mean([x[j] for x in v], 20) for j in (0, 1))
        ch = U.line("Günlük tavan ve taban sayısı, 20 günlük ortalama", [U.series("Tavan", ds, [_r(x, 1) for x in A], color="up"), U.series("Taban", ds, [_r(x, 1) for x in Z], color="down")], f="n1", h=210, ranges=False, zero=True, note="Bütün hisseler, kapanışta sınırda olanlar.")
    else:
        ch = U.line("Günlük tavan ve taban sayısı", [U.series("Tavan", ds, [a for a, _ in v], kind="hist", color="up"), U.series("Taban", ds, [-b for _, b in v], kind="hist", color="down")], f="int", h=210, ranges=False, zero=True, note="Taban sayısı eksi yönde çizildi. Bütün hisseler, kapanışta sınırda olanlar.")
    h = bars.hist("IDX:XU100", ds[0]) if ds else None
    out.append(U.row(ch, U.line("XU100", [U.series("XU100", h["d"], h["c"], color=1)], f="px", h=210, ranges=False, note="Aynı tarihler.") if h else None, w=(3, 2)))

    b0 = S["base"]
    ref = {"k": "Sıradan gün, bütün hisseler", "n": b0["r1"]["n"], "r1": b0["r1"]["avg"], "r1u": b0["r1"]["up"], "r20": b0["r20"]["avg"], "_s": "b"}
    out.append(U.table("Tavandan ve tabandan sonra ne olmuş?", _study_cols("Üst üste kaçıncı"), _study_rows(S, RUNS) + [ref], nosort=True, search=False,
                       note=f"{tr.day(S['since'])} – {tr.day(S['d'])}, {S['codes']} hisse; borsadan çıkanlar dahil, {S['odd']} sınır dışı gün hariç. Örnekler bağımsız değil: aynı hissenin ve aynı günlerin serileri birlikte hareket eder. Ortalamayı az sayıda büyük seri yukarı çekiyor; medyana da bak. Tavanda kapanışta alış emri çoğu kez gerçekleşmez."))
    vk = lambda z: [(f"{z}V{i}", lab) for i, (_, lab) in enumerate(H.VOLS)] + [(z + "K", "Gün boyu tek fiyat")]
    vc = [q for q in _study_cols("O günün hacmi") if q["id"] in ("k", "n", "again", "r1", "r1m", "o5", "o5m")]
    out.append(U.row(U.table("Hacim kuruyunca: tavanda", vc, _study_rows(S, vk("T")), nosort=True, search=False, note="Hacim, önceki 20 günün ortalamasına göre. Kuruyan hacim satıcı kalmadığını gösterir; devam oranı bunun ne kadar işe yaradığını söyler."),
                     U.table("Hacim kuruyunca: tabanda", vc, _study_rows(S, vk("A")), nosort=True, search=False)))
    fr = sorted((r for r in rows if r["up20"] + r["dn20"] >= 3), key=lambda r: (-(r["up20"] + r["dn20"]), -r["up20"]))
    out.append(U.row(U.table("Son 20 günde en çok sınıra dayananlar", base + [U.col("up20", "Tavan", "int"), U.col("dn20", "Taban", "int"), U.col("top", "En uzun tavan", "int", tip="Son 60 günün en uzun tavan serisi"), U.col("lowa", "En uzun taban", "int", tip="Son 60 günün en uzun taban serisi"), U.col("m1", "1 ay", "pct")], [dict(r, lowa=-min(0, r["low"]), top=max(0, r["top"])) for r in fr], search=False, sort=["up20", -1], limit=20, cmd="{code} TAVAN", empty="Son 20 günde üç kez sınıra dayanan yok."),
                     U.table("Tavanı bozanlar ve tabandan dönenler", base + [U.col("ne", "Durum"), U.col("w", "Hacim katı", "n2")], [dict(r, ne="bozdu" if r["t"] == 1 else "döndü") for r in sorted(bu + bd, key=lambda r: (-r["t"], r["pct"] or 0))], search=False, nosort=True, limit=20, cmd="{code} TAVAN", empty="Sınıra değip dönen hisse yok."), w=(3, 2)))
    out.append(U.note(TAVAN_NOTE))
    return out


def _again(S: dict, z: str) -> Optional[float]:
    """Bütün tavanların (T) ya da tabanların (A) ertesi gün sürme oranı, %."""
    g = [S["g"][k] for k in (z + str(i) for i in range(1, 6)) if k in S["g"]]
    n = sum(x["n"] for x in g)
    return sum(x["again"] * x["n"] for x in g) / n if n else None


def _tavan1(c) -> list:
    b = H.board(H.LIMIT_DAY, [c.code]).get(c.code)
    if not b:
        x = bars.last_close(c.sym)
        raise NoData(f"{c.code} için {tr.day(H.LIMIT_DAY)} sonrasında işlem yok", f"Son işlem günü {tr.day(x[0])}. Günlük sınır o tarihte %20 idi." if x else "")
    p = c.opt("p", "Dönem", SPER, "T")
    q = c.quote()
    n = len(b["d"])
    active = c.r.get("active", 1) and (cal.date() - tr.to_date(b["d"][-1])).days < 15
    live = active and q["d"] and q["d"] > b["d"][-1] and q["status"] not in ("eod", "stale") and q["px"] and q["prev"]
    if not active:
        c.warn(f"{c.code} {tr.day(b['d'][-1])} gününden beri işlem görmüyor.")
    ups, dns = sum(1 for s in b["s"] if s == 1), sum(1 for s in b["s"] if s == -1)
    tu, td = sum(1 for t in b["t"] if t == 1), sum(1 for t in b["t"] if t == -1)
    st = H.streaks(b)
    lu = max((x for x in st if x["n"] > 0), key=lambda x: x["n"], default=None)
    ld = min((x for x in st if x["n"] < 0), key=lambda x: x["n"], default=None)
    base = q["prev"] if live else b["c"][-1]
    lo, hi = H.limits(base)
    px = q["px"] if live else b["c"][-1]
    hit = next((i for i in range(n - 1, -1, -1) if b["s"][i]), None)
    k20, k250 = b["s"][-20:], b["s"][-250:]
    cnt = lambda v: f"{sum(1 for s in v if s == 1)} / {sum(1 for s in v if s == -1)}"
    when = "Bugünün" if live else "Sıradaki seansın"
    tl = [(f"{when} tavanı", hi, "px", _sp(_pct(hi, px), 1) + " uzakta" if live else _sp(_pct(hi, base), 2), "str"), (f"{when} tabanı", lo, "px", _sp(_pct(lo, px), 1) + " uzakta" if live else _sp(_pct(lo, base), 2), "str")] if active else []
    if active and not live:
        c.sub = tr.day(b["d"][-1])
    if live:
        s0, t0 = H.state(q["h"], q["l"], q["px"], q["prev"], 1 if ca.day_factor(c.code, q["d"]) != 1 else 0)
        run = b["run"][-1] + s0 if s0 and b["run"][-1] * s0 > 0 else s0
        tl.insert(0, ("Şu an", _run(run) if s0 else "sınırda değil", "str", {1: "gün içinde tavana değdi", -1: "gün içinde tabana değdi"}.get(t0, "15 dakika gecikmeli"), "str"))
    tl += [("Tavan / taban", f"{ups} / {dns}", "str", f"{tr.day(b['d'][0])} gününden beri", "str"), ("Son 20 günde", cnt(k20), "str", f"250 günde {cnt(k250)}", "str", "Tavan / taban sayısı"), ("En uzun tavan serisi", f"{lu['n']} gün" if lu else "–", "str", tr.day(b["d"][lu["b"]]) if lu else None, "str", "Altındaki, serinin son günü"), ("En uzun taban serisi", f"{-ld['n']} gün" if ld else "–", "str", tr.day(b["d"][ld["b"]]) if ld else None, "str", "Altındaki, serinin son günü"),
           ("Tavanı tutma oranı", ups / (ups + tu) * 100 if ups + tu >= 5 else None, "pc", f"{ups + tu} değmede", "str", "Tavana değdiği günlerin kaçında tavanda kapandı?"), ("Son sınır günü", _run(b["run"][hit]) if hit is not None else "–", "str", tr.day(b["d"][hit]) if hit is not None else None, "str")]
    out: List[dict] = [U.tiles(tl)]
    d0 = _since(p)
    if d0 > b["d"][-1]:
        d0 = 0
    i0 = next(i for i, d in enumerate(b["d"]) if d >= d0)
    x = [a * k for a, k in zip(b["c"], b["adj"])]
    k = b["adj"][-1]
    long = [s for s in st if abs(s["n"]) >= (2 if len(st) < 40 else 3) and s["b"] >= i0]
    mk = [(b["d"][s["b"]], _run(s["n"]) + f", seri {_sp(s['ret'], 0)}", "up" if s["n"] > 0 else "down") for s in sorted(long, key=lambda s: -abs(s["n"]))[:14]]
    G: Dict[int, List[int]] = {}
    for d, s in zip(b["d"][i0:], b["s"][i0:]):
        g = G.setdefault(d // 100 if n - i0 <= 800 else bars.bucket(d, "Q"), [0, 0])
        if s:
            g[0 if s > 0 else 1] += 1
    lab = [f"{tr.AY[m % 100 - 1]} {m // 100 % 100:02d}" if m > 99999 else f"{m // 10}/{m % 10}" for m in G]
    ch = U.line("Fiyat ve seriler", [U.series(c.code, b["d"][i0:], [_r(v / k) for v in x[i0:]], color=1)], f="px", h=250, ranges=False, log=len(x) - i0 > 260 and max(x[i0:]) > 4 * min(x[i0:]), marks=mk, note="Temettü ve bölünme düzeltilmiş." + (" İşaretler en uzun seriler." if mk else ""))
    ay = U.bars("Aylara göre" if n - i0 <= 800 else "Çeyreklere göre", lab, [{"name": "Tavan", "v": [g[0] for g in G.values()], "color": "up"}, {"name": "Taban", "v": [-g[1] for g in G.values()], "color": "down"}], f="int", h=250, labels=False, note="Kapanışta sınırda olan gün sayısı; tabanlar eksi yönde.") if max(map(max, G.values())) > 3 else None  # birkaç gün varsa alttaki tablo yeter
    out.append(U.row(ch, ay, w=(3, 2)) if ay else ch)

    A = c.cached("hisse.tavan.2", 43200, _study, "Hesaplandı")
    me = H.limit_study({c.code: b})
    rows = []
    for z, lab1 in (("T", "Tavandan sonra"), ("A", "Tabandan sonra")):
        for who, S in ((c.code, me), ("bütün hisseler", A)):
            g = [S["g"][z + str(i)] for i in range(1, 6) if z + str(i) in S["g"]]
            m = sum(v["n"] for v in g)
            if not m:
                continue
            w = lambda f, nn="n": (lambda a: sum(v[f] * v[nn] for v in a) / sum(v[nn] for v in a) if sum(v[nn] for v in a) >= 10 else None)([v for v in g if v.get(f) is not None and v.get(nn)])
            rows.append({"k": f"{lab1}: {who}", "n": m, "again": w("again"), "r1": w("r1", "r1n"), "r1u": w("r1u", "r1n"), "o5": w("o5", "o5n"), "r20": w("r20", "r20n"), "_s": "hl" if who == c.code else ""})
    b0 = A["base"]
    rows.append({"k": "Sıradan gün: bütün hisseler", "n": b0["r1"]["n"], "r1": b0["r1"]["avg"], "r1u": b0["r1"]["up"], "r20": b0["r20"]["avg"]})
    sc = [q_ for q_ in _study_cols("") if q_["id"] in ("k", "n", "again", "r1", "r1u", "o5", "r20")]
    lad = H.ladder(base, 10) if active else []
    out.append(U.row(U.table("Sonra ne olmuş?", sc, rows, nosort=True, search=False, csv=False, note=f"Ortalama getiriler. {tr.day(H.LIMIT_DAY)} gününden beri; örnek 10'dan azsa sonuç yazılmaz (20 günlük getiride örnek daha azdır). Seri sırasına göre ayrıntı için `TAVAN`."),
                     U.table("Üst üste sınıra dayanırsa", [U.col("i", "Gün", "int"), U.col("u", "Tavan", "px"), U.col("up", "Toplam", "pct"), U.col("d", "Taban", "px"), U.col("dp", "Toplam", "pct")], [{"i": i, "u": u, "up": u_, "d": d, "dp": d_} for i, u, u_, d, d_ in lad], nosort=True, search=False, limit=10, note=f"Baz {tr.fmt(base, 2)} TL; her gün fiyat adımına yuvarlanır." + (" 1. gün bugün." if live else " 1. gün sıradaki seans.")) if lad else None, w=(3, 2)))
    T = []
    for s in st[::-1]:
        i = s["b"]
        T.append({"d0": b["d"][s["a"]], "d1": b["d"][i], "n": s["n"], "ne": "tavan" if s["n"] > 0 else "taban", "ret": s["ret"], "w": H.vol_x(b, i), "lock": sum(1 for j in range(s["a"], i + 1) if b["h"][j] and b["h"][j] == b["l"][j]), "r1": H.after(b, i, 1), "r5": H.after(b, i, 5), "r20": H.after(b, i, 20), "_s": "hl" if s["open"] and active else ""})
    out.append(U.table("Seriler", [U.col("d1", "Son günü", "date"), U.col("d0", "İlk günü", "date"), U.col("ne", "Yön"), U.col("len", "Gün", "int"), U.col("ret", "Seri getirisi", "pct"), U.col("lock", "Tek fiyat günü", "int", tip="Serinin kaç gününde hisse gün boyu tek fiyattan işlem gördü"), U.col("w", "Son gün hacim katı", "n2", tip="Önceki 20 günün ortalamasına göre"), U.col("r1", "Ertesi gün", "pct"), U.col("r5", "5 gün", "pct"), U.col("r20", "20 gün", "pct")], [dict(r, len=abs(r["n"])) for r in T], sort=["d1", -1], limit=20, search=False,
                       empty="Bu dönemde tavan ya da taban yok.", note="Getiriler serinin son gününün kapanışından; temettü dahil."))
    odd = [d for d in b["odd"]]
    out.append(U.note(TAVAN_NOTE + (f" {c.code} için dışarıda bırakılan günler: " + ", ".join(tr.day(d) for d in odd[-6:]) + "." if odd else "")))
    return out

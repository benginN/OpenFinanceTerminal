"""CNBC'nin herkese açık kotasyon ve grafik servisi: dünya endeksleri, tahviller, emtia, döviz, ABD payları."""
from __future__ import annotations

import datetime as dt
import re
from typing import List, Optional, Tuple

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import HOSTS, NEUTRAL, Host, fetch
from . import birim
from .birim import dated, fx_day, fx_last          # noqa: F401  (dışarıdan cnbc.dated diye de okunur)

QUOTE = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
CHART = "https://ts-api.cnbc.com/harmony/app/charts/"
RANGES = ("1D", "5D", "1M", "3M", "6M", "YTD", "1Y", "5Y", "10Y", "ALL")
HOSTS.update({"quote.cnbc.com": Host(0.2, 3, 15, NEUTRAL), "ts-api.cnbc.com": Host(0.2, 3, 20, NEUTRAL)})


def _ts(s: str) -> Optional[float]:
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d{4})$", s or "")
    if m:
        return dt.datetime.strptime(m.group(1) + m.group(2), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    if re.match(r"\d{4}-\d\d-\d\d$", s or ""):          # kapanmış piyasada saat verilmez; Avrupa kapanışı esas alınır
        return dt.datetime.strptime(s + " 16:30+0000", "%Y-%m-%d %H:%M%z").timestamp()
    return None


def _date(s: str) -> Optional[int]:
    """Piyasanın kendi saatiyle gün."""
    return int(s[:10].replace("-", "")) if re.match(r"\d{4}-\d\d-\d\d", s or "") else None


def _unit(symbol: str, ccy: str) -> int:
    """Londra fiyatı peniyle gelir ve para kodu bunu söyler (GBp); Tel Aviv agorayla gelir ama kod yine ILS'dir."""
    return 100 if ccy == "GBp" or symbol.endswith(("-IL", ".TA")) and ccy == "ILS" else 1


def quotes(symbols: List[str]) -> List[dict]:
    """En çok 60 sembol tek çağrıda. Fiyatlar ve tutarlar ana paradadır."""
    p = {"symbols": "|".join(symbols), "requestMethod": "itv", "noform": 1, "partnerId": 2, "fund": 1, "exthrs": 1, "events": 1, "output": "json"}
    v = fetch("cnbc.quote", QUOTE, params=p, expect="json").json()
    q = (v.get("FormattedQuoteResult") or {}).get("FormattedQuote")
    if q is None:
        raise FetchError(errors.CONTRACT, "Kotasyon yanıtı tanınmadı")
    out = []
    for x in q:
        px = tr.num_us(x.get("last"))
        if px is None or x.get("code") not in (0, "0", None):
            continue
        g = lambda k: tr.num_us(x.get(k))
        a = lambda k: tr.num_abbr(x.get(k))
        ccy = x.get("currencyCode") or ""
        u = _unit(str(x.get("symbol")), ccy)
        m = g if u == 1 else lambda k: None if g(k) is None else g(k) / u
        il = u if ccy == "ILS" else 1                    # Tel Aviv'de piyasa değeri de agora
        ev = g("enterpriseValue")
        e = x.get("ExtendedMktQuote") or {}
        ts, prev, chg = _ts(x.get("last_time")), g("previous_day_closing"), g("change")
        if chg and prev in (None, px):          # seans bitince kaynak bu alana biten seansın kapanışını yazıyor; değişim alanı doğru kalıyor
            prev = round(px - chg, 6)
        ld = _date(x.get("last_time"))
        if ts and str(x.get("symbol")).endswith("="):
            ts = fx_last(ts)
            ld = fx_day(ts)
        elif ld and x.get("type") == "BOND":          # tahvilde de cumartesi gelen saat kaynağın yenilemesidir
            ld = birim.friday(tr.to_date(ld))
        out.append({"cs": x.get("symbol"), "name": x.get("name") or "", "px": px / u, "prev": None if prev is None else prev / u, "o": m("open") or None, "h": m("high") or None,
                    "l": m("low") or None, "chg": None if chg is None else chg / u, "pct": g("change_pct"), "vol": g("volume"), "ts": ts, "ccy": "GBP" if ccy == "GBp" else ccy,
                    "delay": 0 if x.get("realTime") == "true" else 15, "typ": x.get("type"), "exch": x.get("exchange") or "", "state": x.get("curmktstatus") or "",
                    "y_high": m("yrhiprice"), "y_low": m("yrloprice"), "expiry": x.get("expiration_date"), "oi": g("open_interest"), "settle": g("settlePrice"),
                    "ld": ld, "settle_d": _date(x.get("settleDate")),
                    "coupon": g("coupon"), "maturity": x.get("maturity_date"), "bond_px": g("bond_last_price"),
                    "mcap": a("mktcapView") / il if a("mktcapView") else None, "pe": g("pe"), "fpe": g("fpe"), "eps": m("eps"), "feps": m("feps"), "beta": g("beta"), "div": m("dividend"), "dy": g("dividendyield"),
                    "rev": a("revenuettm"), "roe": g("ROETTM"), "margin": g("NETPROFTTM"), "gross": g("GROSMGNTTM"), "de": g("DEBTEQTYQ"), "psr": g("psales") / il if g("psales") else None, "pb": g("pbk"), "ev": ev * 1e6 if ev else None,
                    "shares": a("sharesout"), "ebitda": a("TTMEBITD"), "avg_vol": a("tendayavgvol"),
                    "ext": {"px": tr.num_us(e.get("last")), "pct": tr.num_us(e.get("change_pct")), "ts": _ts(e.get("last_time")), "type": e.get("type")} if e.get("last") else None, **_events(x.get("EventData") or {}, m("dividend"), u)})
        if il > 1:
            _shekel(out[-1])
    return out


def _shekel(q: dict) -> None:
    """Tel Aviv'de hisse başına kazanç kimi şirkette agorayla (iki borsada işlem görenler), çoğunda şekelle gelir; ikincide F/K yüz kat büyük çıkar.
    Hangisi olduğu piyasa değerinin kâra oranından anlaşılır."""
    pe, ni = q["pe"], (q["rev"] or 0) * (q["margin"] or 0) / 100
    if pe and abs(pe) > 100 and (not ni or not q["mcap"] or abs(pe * ni / q["mcap"]) > 5):
        q["pe"] = pe / 100
        q["eps"] = q["eps"] * 100 if q["eps"] is not None else None


def _mdy(v: object) -> Tuple[Optional[int], bool]:
    """“01/27/2027(est)” → (20270127, tahmini mi)"""
    m = re.match(r"(\d\d)/(\d\d)/(\d{4})(\(est\))?", str(v or ""))
    return (int(m.group(3) + m.group(1) + m.group(2)), bool(m.group(4))) if m else (None, False)


def _events(e: dict, year: Optional[float], u: int) -> dict:
    """Hisseyi bekleyen günler: er_d sıradaki bilanço (ABD dışında pek verilmez), er_est tahmini mi, er_when "A" kapanıştan sonra | "B" açılıştan önce; ex_d son açıklanan temettünün hak düşümü, ex_a tutarı.
    year: kaynağın yıllık temettüsü, ana parayla. Tutar bazen başka borsanın parasıyla geliyor (Hong Kong'daki HSBC sterlinle); yıllığa oranı bir yılda 1-13 ödemeye uymuyorsa yazılmaz."""
    d, est = _mdy(e.get("next_earnings_date"))
    x, a = _mdy(e.get("div_ex_date"))[0], tr.num_us(e.get("div_amount"))
    a = next((v for v in ((a, a / u) if a else ()) if year and 0.45 < year / v < 13.5), None)
    return {"er_d": d, "er_est": est if d else None, "er_when": str(e.get("announce_time") or "") if d else None, "ex_d": x, "ex_a": a if x else None}


def chart(symbol: str, rng: str) -> List[dict]:
    """Mum verisi. t: unix sn; d: yerel gün; 1D/5D gün içi, 1M bir yıl, 3M iki yıl, 6M üç yıl günlük, 10Y on beş yıl haftalık."""
    v = fetch("cnbc.chart", f"{CHART}{rng}.json", params={"symbol": symbol}, expect="json", timeout=30).json()
    b = (v.get("barData") or {}).get("priceBars")
    if b is None:
        raise FetchError(errors.NOTFOUND, symbol)
    out, last = [], ""
    for x in b:
        c, tt = tr.num(x.get("close")), str(x.get("tradeTime") or "")
        if c is None or len(tt) < 8 or tt <= last:
            continue
        last = tt
        o, h, l = tr.num(x.get("open")), tr.num(x.get("high")), tr.num(x.get("low"))
        if None in (o, h, l) or not (min(o, h, l, c) > 0):
            o, h, l = o or c, h or c, l or c
        out.append({"t": int((x.get("tradeTimeinMills") or 0) // 1000), "d": int(tt[:8]), "o": o, "h": max(h, o, c), "l": min(l, o, c), "c": c, "v": tr.num(x.get("volume")) or None})
    return out

"""Kripto: Binance (herkese açık piyasa verisi) ve CoinGecko."""
from __future__ import annotations

from typing import List, Optional

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import fetch

BIN = "https://data-api.binance.vision/api/v3/"


def tickers(pairs: Optional[List[str]] = None) -> List[dict]:
    q = "ticker/24hr" + ("?symbols=[" + ",".join(f"%22{p}%22" for p in pairs) + "]" if pairs else "")
    out = []
    for x in fetch("binance", BIN + q, expect="json", timeout=25).json():
        n = lambda k: tr.num(x.get(k))
        if n("lastPrice"):
            out.append({"pair": x["symbol"], "px": n("lastPrice"), "prev": n("prevClosePrice"), "o": n("openPrice"), "h": n("highPrice"), "l": n("lowPrice"),
                        "pct": n("priceChangePercent"), "vol": n("volume"), "val": n("quoteVolume"), "bid": n("bidPrice"), "ask": n("askPrice"), "ts": (x.get("closeTime") or 0) / 1000})
    return out


def klines(pair: str, interval: str = "1d", start_ms: int = 0, limit: int = 1000) -> List[dict]:
    p = {"symbol": pair, "interval": interval, "limit": limit}
    if start_ms:
        p["startTime"] = start_ms
    v = fetch("binance", BIN + "klines", params=p, expect="json", timeout=25).json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, str(v)[:120])
    return [{"t": x[0] // 1000, "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5]), "val": float(x[7])} for x in v]


def depth(pair: str, n: int = 50) -> dict:
    v = fetch("binance", BIN + "depth", params={"symbol": pair, "limit": n}, expect="json").json()
    return {"bids": [[float(a), float(b)] for a, b in v.get("bids", [])], "asks": [[float(a), float(b)] for a, b in v.get("asks", [])]}


def markets(n: int = 100) -> List[dict]:
    """Piyasa değerine göre ilk n kripto."""
    v = fetch("coingecko", "https://api.coingecko.com/api/v3/coins/markets", params={"vs_currency": "usd", "per_page": n, "page": 1, "price_change_percentage": "1h,24h,7d,30d,1y"},
              expect="json", timeout=25).json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, str(v)[:120])
    return [{"id": x["id"], "sym": x["symbol"].upper(), "name": x["name"], "px": x.get("current_price"), "mcap": x.get("market_cap"), "rank": x.get("market_cap_rank"),
             "vol": x.get("total_volume"), "h24": x.get("high_24h"), "l24": x.get("low_24h"), "supply": x.get("circulating_supply"), "max": x.get("max_supply"),
             "ath": x.get("ath"), "ath_pct": x.get("ath_change_percentage"), "p1h": x.get("price_change_percentage_1h_in_currency"), "p24h": x.get("price_change_percentage_24h_in_currency"),
             "p7d": x.get("price_change_percentage_7d_in_currency"), "p30d": x.get("price_change_percentage_30d_in_currency"), "p1y": x.get("price_change_percentage_1y_in_currency")} for x in v]


def global_stats() -> dict:
    x = fetch("coingecko", "https://api.coingecko.com/api/v3/global", expect="json").json().get("data") or {}
    return {"mcap": (x.get("total_market_cap") or {}).get("usd"), "vol": (x.get("total_volume") or {}).get("usd"), "dom": x.get("market_cap_percentage") or {},
            "chg": x.get("market_cap_change_percentage_24h_usd"), "coins": x.get("active_cryptocurrencies")}

"""Read your finance terminal from Python. One file, standard library only; copy it next to your script or notebook.

    from terminal import Terminal
    t = Terminal()                                   # finds the terminal that is open on this computer

    t.history("AAPL", "5Y")                          # daily prices
    t.history(["AAPL", "SAP.DE", "THYAO"], "3Y")     # closing prices side by side
    t.table("AAPL RV")                               # the main table of any screen: write what you would type in the terminal
    t.tables("AAPL RV")                              # the tables that screen has; t.table("AAPL RV", 2) reads the second
    t.screen("US", "pe<12 & roe>15")                 # stocks that meet your criteria
    t.quote(["AAPL", "THYAO"], ["px", "pct", "pe"])  # chosen fields, one row per symbol
    t.financials("AAPL", "income")                   # income, balance, cash_flow, ratios, summary
    t.series("TUFE.Y")                               # an economic series; t.find_series("inflation") lists the codes
    t.search("toyota")                               # symbols by name

You get a pandas DataFrame when pandas is installed, otherwise a list of dicts. Percentages are numbers: 15 means 15%.
The terminal has to be open, and it answers this computer only. Every method has a Turkish name too:
gecmis, tablo, tablolar, tara, fiyat, mali, seri, seri_ara, ara.

From the command line: python3 terminal.py AAPL HP 5Y > prices.csv
"""
import datetime
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

PORTS = range(8787, 8797)


class TerminalError(Exception):
    """The terminal is closed, or it answered that the request cannot be met; the text says why."""


class Terminal:
    def __init__(self, port=None, pandas=True, timeout=60):
        """port: only needed when several terminals are open. pandas: False returns lists of dicts even when pandas is installed."""
        self.timeout, self.pd = timeout, None
        if pandas:
            try:
                import pandas as pd
                self.pd = pd
            except ImportError:
                pass
        self.port = port or self._find()

    # -- prices --
    def history(self, symbol, start="1Y", end=None, freq="D", adjust="split", currency=""):
        """Prices, oldest first. start: "5Y", "6M", "30D", "max" or a date (2024-01-31). freq: D W M Q Y.
        adjust: split (price return), total (dividends reinvested) or none (as quoted on the day). currency: TRY USD EUR, ALTIN (grams of gold) or REEL (today's money, for lira).
        A list of symbols returns closing prices, one column each."""
        many = not isinstance(symbol, str)
        out, cols = {}, []
        for s in symbol if many else [symbol]:
            v = self._get("hist", s=s, start=_day(start, first=True), end=_day(end) or 99999999, freq=freq, adj={"total": "all"}.get(adjust, adjust), ccy=currency or "")
            keys = [("close", "c")] if many else [(n, k) for n, k in (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c"), ("volume", "v")) if any(x is not None for x in v.get(k) or ())]
            for n, k in keys:
                n = s if many else n
                cols.append(n)
                for d, x in zip(v["d"], v[k]):
                    out.setdefault(d, {})[n] = _clean(x)
        return self._frame([dict({"date": _iso(d)}, **{c: r.get(c) for c in cols}) for d, r in sorted(out.items())], ["date"], "date")

    def quote(self, symbols, fields=("px", "chg", "pct")):
        """Chosen fields for one or more symbols. Fields: price (px), day change (pct), market cap (mcap), pe, pb, dy, roe and every other name on the terminal's FLDS screen."""
        s, f = _words(symbols), _words(fields)
        return self._table(self._get("csv", s=s, fields=f, format="json", lang="en")["table"])

    # -- screens --
    def table(self, command, which=None):
        """One table of a screen. command: what you would type in the terminal (AAPL RV). which: its number or part of its title; the main table by default."""
        return self._table(self._get("csv", t=command, table=which, format="json", lang="en")["table"])

    def tables(self, command):
        """The tables a screen has: number, title, how many rows."""
        return self._frame([{"n": x["n"], "title": x["title"], "rows": x["rows"], "columns": x["columns"]} for x in self._get("csv", t=command, table="list", format="json", lang="en")["tables"]], [])

    def screen(self, market, criteria, columns=(), sort=None, descending=True, limit=1000):
        """Stocks that meet the criteria. market: a country (US, Germany, Japan, Turkey), an index (SP500, NASDAQ100) or "world". criteria: pe<12 & roe>15"""
        a = {"market": market, "criteria": criteria, "columns": [columns] if isinstance(columns, str) else list(columns), "descending": descending, "limit": limit}
        v = self._tool("screen_stocks", dict(a, **({"sort": sort} if sort else {})))
        return self._rows([c["id"] for c in v["columns"]], v["rows"])

    def financials(self, symbol, statement="summary", period="annual"):
        """Financial statements in the reporting currency. statement: summary income balance cash_flow ratios. period: annual quarterly, and ttm for Turkish companies."""
        t, v = {"summary": "ozet", "income": "gelir", "balance": "bilanco", "cash_flow": "nakit", "ratios": "oran"}.get(statement), {"annual": "y", "quarterly": "q", "ttm": "ttm"}.get(period)
        if not t or not v:
            raise ValueError("statement: summary income balance cash_flow ratios; period: annual quarterly ttm")
        return self.table(f"{symbol} FA t={t} v={v}")

    # -- economy --
    def series(self, codes, start=None):
        """One or more economic series: TUFE.Y, POLITIKA, FRED.UNRATE, IMF.BRA.NGDP_RPCH"""
        out, cols = {}, []
        for x in self._tool("economic_data", dict({"series": _words(codes), "rows": 20000}, **({"start": _iso(_day(start, first=True))} if start else {})))["series"]:
            cols.append(x["code"])
            for d, y in x["rows"]:
                out.setdefault(str(d), {})[x["code"]] = y
        return self._frame([dict({"date": (d + "-01-01")[:10] if len(d) < 10 else d}, **{c: r.get(c) for c in cols}) for d, r in sorted(out.items())], ["date"], "date")

    def find_series(self, words):
        """Codes of the economic series whose name contains the words."""
        return self._frame(self._tool("economic_data", {"search": words})["matches"], [])

    def search(self, text, limit=10):
        """Symbols by name or ticker."""
        return self._frame(self._tool("find_symbol", {"query": text, "limit": limit})["matches"], [])

    gecmis, fiyat, tablo, tablolar, tara, mali, seri, seri_ara, ara = history, quote, table, tables, screen, financials, series, find_series, search

    # -- connection --
    def _open(self, port, path, timeout):
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/{path}"), timeout=timeout) as r:
            return r.read()

    def _find(self):
        for p in PORTS:
            try:
                if json.loads(self._open(p, "ping", 2)).get("app") == "bt":
                    return p
            except (OSError, ValueError, AttributeError):
                pass
        raise TerminalError("The terminal is not open on this computer. Start it, then try again; if it runs on another port, use Terminal(port=...).")

    def _get(self, path, **q):
        u = path + "?" + urllib.parse.urlencode({k: v for k, v in q.items() if v is not None})
        try:
            v = json.loads(self._open(self.port, u, self.timeout))
        except urllib.error.HTTPError as e:
            try:
                x = json.loads(e.read())["error"]
                raise TerminalError(re.sub(r"`(?:[^`|]+\|)?([^`]+)`", r"\1", " ".join(y for y in (x.get("msg"), x.get("hint")) if y))) from None
            except (ValueError, KeyError, TypeError):
                raise TerminalError(f"The terminal answered {e.code}.") from None
        except urllib.error.URLError as e:
            raise TerminalError(f"The terminal did not answer on port {self.port}: {e.reason}. Is it still open?") from None
        return v

    def _tool(self, name, a):
        v = self._get("arac/" + name, a=json.dumps(a), lang="en")
        if v["error"]:
            raise TerminalError(v["text"])
        return v["data"]

    # -- shape --
    def _table(self, t):
        names = [c["name"] + (f" ({c['unit']})" if c.get("unit") else "") for c in t["columns"]]
        for i, n in enumerate(names):          # two columns may share a name
            names[i] = n if n and n not in names[:i] else f"{n or 'column'} {i + 1}"
        return self._rows(names, t["rows"], [n for n, c in zip(names, t["columns"]) if c["type"] in ("date", "datetime", "month")])

    def _rows(self, names, rows, dates=()):
        return self._frame([dict(zip(names, r)) for r in rows], dates, columns=names)

    def _frame(self, rows, dates, index=None, columns=None):
        if self.pd is None:
            return rows
        f = self.pd.DataFrame(rows, columns=columns or (list(rows[0]) if rows else None))
        for c in dates:
            if c in f:
                f[c] = self.pd.to_datetime(f[c], errors="coerce")
        return f.set_index(index) if index and index in f else f


def _clean(x):
    """Some sources store 342.43 as 342.429993; anything that is not that close to a round price is left as it is"""
    return next((round(x, n) for n in (2, 4) if abs(x - round(x, n)) <= 2e-7 * abs(x)), x) if isinstance(x, float) else x


def _words(x):
    return x if isinstance(x, str) else ",".join(map(str, x))


def _iso(d):
    s = str(d)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _day(x, first=False):
    """20240131 from a date, "2024-01-31", "2024", 20240131, or a period counted back from today: 5Y, 6M, 2W, 30D, max"""
    if x is None:
        return None
    if hasattr(x, "strftime"):
        return int(x.strftime("%Y%m%d"))
    s = str(x).strip()
    if s.lower() == "max":
        return 0
    m = re.fullmatch(r"(\d+)\s*([DWMY])", s.upper())
    if m:
        n, t = int(m[1]), datetime.date.today()
        if m[2] in "DW":
            t -= datetime.timedelta(days=n * (7 if m[2] == "W" else 1))
        else:
            y, a = divmod(t.year * 12 + t.month - 1 - n * (12 if m[2] == "Y" else 1), 12)
            t = datetime.date(y, a + 1, min(t.day, 28))
        return int(t.strftime("%Y%m%d"))
    q = re.sub(r"\D", "", s)
    if len(q) not in (4, 6, 8):
        raise ValueError(f'"{x}" is not a date; write 2024-01-31 or a period such as 5Y')
    return int(q + ("0101" if first else "1231")[len(q) - 4:]) if len(q) < 8 else int(q)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    try:
        t = Terminal(pandas=False)
        sys.stdout.buffer.write(t._open(t.port, "csv?" + urllib.parse.urlencode({"t": " ".join(sys.argv[1:])}), t.timeout))
    except urllib.error.HTTPError as e:
        sys.exit(e.read().decode("utf-8"))
    except TerminalError as e:
        sys.exit(str(e))

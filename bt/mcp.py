"""Terminalin verisini kullanıcının kendi yapay zekâsına açan yerel MCP sunucusu: python3 -m bt mcp

İstemci (Claude Desktop, Claude Code, Cursor…) bu süreci kendisi başlatır; konuşma standart girdi ve çıktıdan, satır başına bir JSON-RPC iletisiyle yürür,
ağa hiçbir kapı açılmaz. Terminal açıksa istek ona iletilir (ikinci bir sunucu ya da veri toplayıcı başlamaz); kapalıysa depo salt okunur açılır,
internete çıkılmaz ve verinin hiçbir satırı değişmez. Bütün araçlar yalnız okur.

Protokol: modelcontextprotocol.io, 2026-07-28 sürümü (el sıkışmasız; her istek kendi _meta'sını taşır) ve initialize ile başlayan eski sürümler. Hangisinin
konuşulduğuna istemci karar verir. Tanımlar burada sabittir: araç listesi, ekranlar yüklenmeden anında yanıtlanır.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO, Dict, List, Optional, Tuple
from urllib.parse import quote

from . import AD, KISA, VERSION
from .core import paths

YENI = "2026-07-28"
ESKI = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
ON = "io.modelcontextprotocol/"
AYNI = 4                                             # aynı anda çalışan en çok araç çağrısı
BEKLE = 12.0                                         # girdi kapanınca süren çağrılara tanınan süre, saniye

TALIMAT = """Market data and company figures from the user's own finance terminal, running on this computer. Use these tools whenever a question needs prices, returns, financial statements, valuation multiples, peers, stock screening, exchange rates, commodities, bond yields, funds, news or economic data, instead of answering from memory.

Coverage: listed companies on about 50 exchanges (deepest for the US and Borsa Istanbul), world indices, FX, metals, crypto, US and European ETFs, Turkish funds and bonds, macro series for Turkey, the US and the euro area, IMF and World Bank data by country.

How to choose: `price_history` for past prices and returns; `financials` for income statement, balance sheet, cash flow and ratios; `screen_stocks` to find companies by criteria; `economic_data` for inflation, rates, growth; `find_symbol` when unsure of a code; `run_screen` for everything else. The terminal is driven by short commands, a symbol plus a screen code: `AAPL` (overview), `AAPL RV` (peers), `SAP.DE DVD` (dividends), `GC` (yield curves), `MKT JAPAN` (one market), `MOST` (movers). `list_screens` lists them.

Every answer states its source and date. Prices can be delayed or end of day: tell the user the date, and say so when a figure is missing instead of guessing. Everything is read-only: nothing can be bought, sold, written or changed. The user's portfolio, trades, notes, alerts and watchlists are closed unless the user has opened them in the terminal."""

_M = {"type": "string"}
_SAY = {"type": "integer", "minimum": 1}
_HUCRE = {"type": ["string", "number", "boolean", "null"]}
_SATIR = {"type": "array", "items": {"type": "array", "items": _HUCRE}}


def _arac(name: str, title: str, desc: str, props: Dict[str, dict], need: List[str], out: Optional[dict] = None) -> dict:
    t = {"name": name, "title": title, "description": desc, "inputSchema": dict({"type": "object", "properties": props, "additionalProperties": False}, **({"required": need} if need else {}))}
    if out:
        t["outputSchema"] = {"type": "object", "properties": out, "required": list(out)}
    t["annotations"] = {"title": title, "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
    return t


ARACLAR = [
    _arac("find_symbol", "Find a symbol",
          "Find the code of a company, index, currency, commodity, fund or crypto asset by name or ticker, in 50 markets. Returns symbol, name, type, market, currency and sector. Use it when you are not sure how the terminal writes a symbol: US tickers have no suffix (AAPL), other markets have one "
          "(SAP.DE, 7203.T, 0700.HK, SHEL.L), Borsa Istanbul has none (THYAO), currencies are written USDTRY or EURUSD.",
          {"query": dict(_M, description="Name or ticker, for example: Toyota, SAP, gold, S&P 500, euro dollar"), "type": dict(_M, enum=["stock", "fund", "index", "currency", "commodity", "rate", "crypto", "bond", "derivative", "series"], description="Only this kind; leave out for all"),
           "limit": dict(_SAY, maximum=30, description="How many matches, 10 by default")}, ["query"],
          {"matches": {"type": "array", "items": {"type": "object", "properties": {k: _M for k in ("symbol", "name", "type", "market", "currency", "sector")}}}}),
    _arac("run_screen", "Read a terminal screen",
          "Open one of the terminal's 80 screens by its command and read it as text: key figures, tables, chart summaries, notes, sources and dates. A command is a symbol plus a screen code, or a code with words. Common ones: `AAPL` company overview; `AAPL RV` peers and relative valuation; `AAPL DVD` dividends; "
          "`AAPL ANR` analyst targets; `AAPL ERN` earnings; `AAPL TA` technicals; `AAPL N` news; `AAPL DCF` cash flow valuation; `SPY` or `SPY ETFS` fund; `AAPL MSFT NVDA COMP` comparison; `MKT GERMANY` one market; `BORS` all exchanges; `WEI` world indices; `MOST US` movers; `FX` currencies; `GC` yield curves; `WB` world bonds; "
          "`ECO` economic calendar; `WECO` countries side by side; `EMT gold` commodities; `CORR` correlation; `MC AAPL` simulation; `BTST` strategy test. Turkish market: `THYAO KAP` filings, `XU100`, `BOND`, `AFT FON`. Call `list_screens` for all codes. "
          "Long tables are cut: the answer says which `table` number and `start` row to ask for next. Options listed at the end of an answer are added to the command as id=value, for example `AAPL HP p=1Y f=W`.",
          {"command": dict(_M, description="What you would type in the terminal, for example: AAPL RV"), "table": {"type": ["integer", "string"], "description": "Only this part of the screen: its number from an earlier answer, or words from its title"},
           "start": dict(_SAY, description="First row of that table, 1 by default"), "rows": dict(_SAY, maximum=300, description="How many rows to show; 40 by default for a screen, 100 for one table")}, ["command"]),
    _arac("price_history", "Price history",
          "Past prices of any symbol (stock, index, currency, commodity, fund, crypto) with a summary of the period: change, yearly rate, highest and lowest close, largest fall from a peak, volatility. Use it for returns, trends and comparisons over time. Can convert to another currency, to grams of gold or to today's money (inflation-adjusted, "
          "for Turkish lira). `adjustment` matters: \"split\" is the price return, \"total_return\" also counts dividends. Ratios work as a symbol: THYAO/XU100. The summary covers the whole period even when fewer rows are shown, so ask for a longer period rather than more rows.",
          {"symbol": dict(_M, description="AAPL, SAP.DE, THYAO, SPX, EURUSD, XAUUSD, BTCUSD"), "start": dict(_M, description="First day, 2024-01-31; one year ago by default"), "end": dict(_M, description="Last day; today by default"),
           "frequency": dict(_M, enum=["daily", "weekly", "monthly", "quarterly", "yearly"], description="daily by default"), "adjustment": dict(_M, enum=["split", "total_return", "none"], description="split by default"),
           "currency": dict(_M, enum=["TRY", "USD", "EUR", "GOLD", "REAL"], description="Leave out for the symbol's own currency"), "rows": dict(_SAY, maximum=500, description="How many of the latest rows to list, 60 by default")}, ["symbol"],
          {"symbol": _M, "name": _M, "currency": _M, "frequency": _M, "adjustment": _M, "total_rows": {"type": "integer"}, "summary": {"type": "object"}, "columns": {"type": "array", "items": _M}, "rows": _SATIR}),
    _arac("financials", "Financial statements",
          "A company's reported financial statements: summary, income statement, balance sheet, cash flow or ratios (margins, returns, debt, efficiency), several periods side by side, in the currency it reports in. Amounts are in millions. For Turkish companies the figures are restated to the purchasing power of the latest period (inflation accounting); "
          "the answer says so. Not for funds or indices. For valuation multiples against peers use `run_screen` with `AAPL RV`.",
          {"symbol": dict(_M, description="AAPL, SAP.DE, 7203.T, THYAO"), "statement": dict(_M, enum=["summary", "income", "balance", "cash_flow", "ratios"], description="summary by default"),
           "period": dict(_M, enum=["annual", "quarterly", "ttm"], description="annual by default; ttm (last four quarters) exists for Turkish companies")}, ["symbol"],
          {"symbol": _M, "name": _M, "statement": _M, "period": _M, "basis": _M, "amounts_in": _M, "tables": {"type": "array", "items": {"type": "object", "properties": {"title": _M, "columns": {"type": "array", "items": _M}, "rows": _SATIR}}}}),
    _arac("screen_stocks", "Screen stocks",
          "Find companies that meet numeric criteria in one market, one index or the whole world. Criteria join with & (and), | (or) and parentheses, for example: `pe<15 & roe>20 & mcap>10bn`, `dy>4 & payout<70`, `sector=Technology & y1>30`, `pe<0.7*sector_median(pe)`, `rank(y1)>90`. "
          "Fields: price, change (day, %), w1 m1 m3 m6 ytd y1 (returns, %), mcap, pe, pb, ps, ev_ebitda, ev_sales, fcfy, dy (dividend yield, %), roe, roa, roic, gm, ebitdam, nm (margins, %), g_rev, g_net (growth, %), nde (net debt/EBITDA), de, cr, rsi, sma50, sma200, hi52 (distance to 52-week high, %), beta, vol60, rvol, sector. "
          "Percentages are written as numbers: 15 means 15%. Money amounts are in the market's own currency, in dollars for \"world\". An unknown field returns the full list. The result is a filter, not a recommendation.",
          {"criteria": dict(_M, description="pe<15 & roe>20"), "market": dict(_M, description="Country (US, Germany, Japan, Turkey), index (SP500, NASDAQ100, DAX) or \"world\"; US by default"), "sort": dict(_M, description="Field to sort by; market cap by default"),
           "descending": {"type": "boolean", "description": "true by default"}, "columns": {"type": "array", "items": _M, "maxItems": 12, "description": "Extra fields to show"}, "limit": dict(_SAY, maximum=200, description="25 by default")}, ["criteria"],
          {"market": _M, "criteria": _M, "matched": {"type": "integer"}, "universe": {"type": "integer"}, "columns": {"type": "array", "items": {"type": "object", "properties": {"id": _M, "name": _M, "unit": _M}}}, "rows": _SATIR}),
    _arac("economic_data", "Economic data",
          "Macroeconomic series and country figures: inflation, policy and market rates, growth, unemployment, trade, budget, reserves, credit, housing. Three ways to use it, one at a time: `search` finds series codes in the catalog by words (\"inflation\", \"reserves\"); `series` reads one or more codes with their history "
          "(TUFE.Y Turkish annual inflation, POLITIKA Turkish policy rate, FRED.UNRATE, FRED.DGS10, IMF.BRA.NGDP_RPCH, WB.TUR.NY.GDP.PCAP.CD); `country` gives one country's growth, inflation, debt, budget and current account for past years with IMF projections. Figures for years not yet finished are projections, not outcomes.",
          {"search": dict(_M, description="Words, for example: core inflation"), "series": dict(_M, description="Code or codes separated by commas"), "country": dict(_M, description="English name or three-letter code: Brazil, BRA"), "start": dict(_M, description="First day or year for `series`"),
           "end": dict(_M, description="Last day or year for `series`"), "rows": dict(_SAY, maximum=400, description="How many of the latest values per series, 36 by default")}, [],
          {"series": {"type": "array", "items": {"type": "object"}}, "matches": {"type": "array", "items": {"type": "object"}}}),
    _arac("list_screens", "List the terminal's screens",
          "List the screens that `run_screen` can open, with what each one is for and an example command. With a `topic` word (dividend, options, funds) only the related ones; with a screen code (RV) how to read that screen, its options and what to watch out for. Call it when none of the other tools clearly answers the question.",
          {"topic": dict(_M, description="A word or a screen code; leave out for the full list")}, []),
]
_BY = {t["name"]: t for t in ARACLAR}


def denetle(a: Any, sema: dict) -> str:
    """Girdinin tanımıyla uyuşmayan ilk yeri, modelin düzeltebileceği açıklıkta. Sayı yazılmış metin sayıya çevrilir."""
    if not isinstance(a, dict):
        return "`arguments` must be an object."
    ps = sema["properties"]
    for k in a:
        if k not in ps:
            return f"There is no argument `{k}`. Arguments: {', '.join(ps)}."
    for k in sema.get("required", ()):
        if a.get(k) in (None, ""):
            return f"The argument `{k}` is required: {ps[k]['description']}"
    for k, v in list(a.items()):
        p = ps[k]
        t = p["type"] if isinstance(p["type"], list) else [p["type"]]
        if v is None:
            del a[k]
            continue
        if "integer" in t and "string" not in t and isinstance(v, (str, float)) and re.fullmatch(r"\d+(\.0+)?", str(v).strip()):
            v = a[k] = int(float(v))
        ok = {"string": isinstance(v, str), "integer": isinstance(v, int) and not isinstance(v, bool), "boolean": isinstance(v, bool), "array": isinstance(v, list) and all(isinstance(x, str) for x in v)}
        if not any(ok[x] for x in t):
            return f"`{k}` must be of type {' or '.join(t)}."
        if p.get("enum") and v not in p["enum"]:
            return f"`{k}` can be: {', '.join(p['enum'])}."
        if "integer" in t and isinstance(v, int) and not p.get("minimum", v) <= v <= p.get("maximum", v):
            a[k] = max(p.get("minimum", v), min(v, p.get("maximum", v)))
    return ""


# --- işi yapan taraf: açık terminal ya da salt okunur depo -----------------------------------------------------------------
class Uzak:
    """Çalışan terminal. Her çağrıda yeniden aranır: kullanıcı onu konuşmanın ortasında açabilir ya da kapatabilir."""

    def __init__(self) -> None:
        self.kapi = 0

    def _sor(self, kapi: int, yol: str, sure: float) -> tuple:
        c = http.client.HTTPConnection("127.0.0.1", kapi, timeout=sure)
        try:
            c.request("GET", yol, headers=dict({"Accept-Encoding": "identity"}, **self._cerez(kapi)))
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    @staticmethod
    def _cerez(kapi: int) -> dict:
        """Sunucu kipinde terminal bu bilgisayardan geleni de anahtarla tanır; aynı veri klasörünü okuyan bu süreç anahtarı bilir."""
        if os.environ.get("BT_SERVER") != "1":
            return {}
        from .core import net
        return {"Cookie": f"bt{kapi}={net.token()}"}

    def bul(self) -> int:
        """Bu veri klasörünün açık terminali; yoksa 0. Açık terminal kapısını veri klasörüne yazar; başka kapı yoklanmaz, yanıtlayan başka bir programsa ona da istek gitmez."""
        self.kapi = 0
        try:
            p = int((paths.DATA / "kapi").read_text())
            s, v = self._sor(p, "/api/ping", 3) if 0 < p < 65536 else (0, {})
            if s == 200 and v.get("data") == paths.ident():
                self.kapi = p
        except (OSError, ValueError, http.client.HTTPException, AttributeError):
            pass
        return self.kapi

    def calistir(self, ad: str, a: dict, kim: str) -> dict:
        s, v = self._sor(self.kapi, f"/api/arac/{ad}?a={quote(json.dumps(a, ensure_ascii=False))}&kim={quote(kim)}", 120)
        if s == 404 and "text" not in v:
            return {"text": "The terminal that is open now was started before this version. Ask the user to close it and start it again.", "data": None, "error": True}
        if "text" not in v:
            return {"text": str((v.get("error") or {}).get("msg") or "The terminal could not answer."), "data": None, "error": True}
        return v


class Yerel:
    """Terminal kapalıyken: depo salt okunur açılır, internete çıkılmaz, kişisel kayıtların yalnız bellekteki kopyası vardır. İlk çağrıda yüklenir."""

    def __init__(self) -> None:
        self._kilit, self._hata, self._hazir = threading.Lock(), "", False

    def _yukle(self) -> None:
        import sqlite3
        from .core import db
        from .core.errors import DbBlocked, NewerData
        yok = "The terminal is not running, and there is no data on this computer yet that can be read. Ask the user to start the terminal once and let it finish loading."
        try:
            db.mdb.salt_ac()
            src = sqlite3.connect(db.udb.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        except NewerData:
            self._hata = "The terminal is not running, and its data was written by another version of the program. Ask the user to start the terminal once."
            return
        except (DbBlocked, sqlite3.Error):
            self._hata = yok
            return
        try:
            if src.execute("PRAGMA user_version").fetchone()[0] != len(db.udb.migrations):
                self._hata = "The terminal is not running, and its records are from another version of the program. Ask the user to start the terminal once."
                return
            r = src.execute("SELECT v FROM kv WHERE k='set.ai_portfoy'").fetchone()
            on = bool(r and r[0] == "true")
            from . import yz
            db.udb.perde = db.Perde(src, lambda c: yz.kes(c, on))
        finally:
            src.close()
        from . import fn
        from .jobs import ingest
        from .model import inst, series
        ingest.learn_days()
        inst.load_world()
        series.load()
        fn.load_all()
        self._hazir = True

    def calistir(self, ad: str, a: dict) -> dict:
        with self._kilit:
            if not self._hazir and not self._hata:
                self._yukle()
        if self._hata:
            hata, self._hata = self._hata, ""          # kullanıcı bu arada düzeltmiş olabilir; bir sonraki çağrı yeniden dener
            return {"text": hata, "data": None, "error": True}
        from . import yz
        from .core.errors import UserError
        try:
            v = yz.calistir(ad, a)
        except UserError as e:
            return {"text": str(e), "data": None, "error": True}
        v["text"] += "\n\nNote: the terminal is not running, so these are the figures it stored last; nothing was refreshed. For current prices ask the user to start it."
        return v


# --- konuşma ----------------------------------------------------------------------------------------------------------------
class Hata(Exception):
    def __init__(self, kod: int, msg: str, data: Any = None):
        super().__init__(msg)
        self.kod, self.data = kod, data


class Sunucu:
    def __init__(self, cikti: BinaryIO):
        self.cikti, self._yaz = cikti, threading.Lock()
        self.uzak, self.yerel = Uzak(), Yerel()
        self._sira = threading.BoundedSemaphore(AYNI)
        self._suren: Dict[Any, bool] = {}            # istek kimliği → vazgeçildi mi
        self._kilit = threading.Lock()
        self.koptu, self.kim = False, ""

    def gonder(self, v: dict) -> None:
        b = json.dumps(dict({"jsonrpc": "2.0"}, **v), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
        with self._yaz:
            try:
                self.cikti.write(b)
                self.cikti.flush()
            except (OSError, ValueError):            # istemci gitti
                self.koptu = True

    def _hata(self, i: Any, e: Hata) -> None:
        self.gonder({"id": i, "error": dict({"code": e.kod, "message": str(e)}, **({"data": e.data} if e.data is not None else {}))})

    # -- gelen satır --
    def satir(self, ham: bytes) -> None:
        if not ham.strip():
            return
        try:
            m = json.loads(ham.decode("utf-8"))
        except (ValueError, RecursionError):
            return self._hata(None, Hata(-32700, "Parse error: each line must be one JSON-RPC message"))
        if isinstance(m, list):                      # 2025-03-26 sürümünde toplu istek vardı, sonra kalktı
            return self._hata(None, Hata(-32600, "Batches are not supported; send one message per line"))
        i = m.get("id") if isinstance(m, dict) else None
        if not isinstance(m, dict) or m.get("jsonrpc") != "2.0" or "id" in m and (isinstance(i, bool) or not isinstance(i, (str, int))) or not isinstance(m.get("method"), str):
            if isinstance(m, dict) and "method" not in m and ("result" in m or "error" in m):
                return                               # sorulmamış yanıt
            return self._hata(i if isinstance(i, (str, int)) and not isinstance(i, bool) else None, Hata(-32600, "Invalid request"))
        p = m.get("params")
        if p is None:
            p = {}
        if "id" not in m:
            if m["method"] == "notifications/cancelled" and isinstance(p, dict):
                with self._kilit:
                    if p.get("requestId") in self._suren:
                        self._suren[p["requestId"]] = True
            return
        try:
            if not isinstance(p, dict):
                raise Hata(-32602, "`params` must be an object")
            self._istek(i, m["method"], p)
        except Hata as e:
            self._hata(i, e)

    def _surum(self, p: dict, zorunlu: bool = False) -> bool:
        """İstek yeni sürümle mi geldi? Yeni sürümde her istek sürümünü ve istemcinin yeteneklerini kendisi taşır."""
        meta = p.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        if not zorunlu and not any(ON + k in meta for k in ("protocolVersion", "clientCapabilities", "clientInfo")):
            return False
        v = meta.get(ON + "protocolVersion")
        if not isinstance(v, str):
            raise Hata(-32602, f"Missing _meta field: {ON}protocolVersion")
        if v != YENI:
            raise Hata(-32022, "Unsupported protocol version", {"supported": [YENI, *ESKI], "requested": v})
        if not isinstance(meta.get(ON + "clientCapabilities"), dict):
            raise Hata(-32602, f"Missing _meta field: {ON}clientCapabilities")
        return True

    @staticmethod
    def _kimlik() -> dict:
        return {"name": KISA, "title": AD, "version": VERSION}

    def _sonuc(self, i: Any, v: dict, yeni: bool, sakla: bool = False) -> None:
        if yeni:
            v = dict({"resultType": "complete"}, **v, **({"ttlMs": 3600000, "cacheScope": "public"} if sakla else {}), _meta={ON + "serverInfo": self._kimlik()})
        self.gonder({"id": i, "result": v})

    def _istek(self, i: Any, ad: str, p: dict) -> None:
        ci = p.get("clientInfo") or (p["_meta"].get(ON + "clientInfo") if isinstance(p.get("_meta"), dict) else None)
        if isinstance(ci, dict):                     # terminalin API ekranı kimin bağlandığını yazar
            self.kim = str(ci.get("title") or ci.get("name") or "")[:60]
        if ad == "initialize":
            v = p.get("protocolVersion")
            return self._sonuc(i, {"protocolVersion": v if v in ESKI else ESKI[0], "capabilities": {"tools": {}}, "serverInfo": self._kimlik(), "instructions": TALIMAT}, False)
        if ad == "server/discover":
            self._surum(p, True)
            return self._sonuc(i, {"supportedVersions": [YENI], "capabilities": {"tools": {}}, "instructions": TALIMAT}, True, True)
        yeni = self._surum(p)
        if ad == "ping" and not yeni:
            return self._sonuc(i, {}, False)
        if ad == "tools/list":
            return self._sonuc(i, {"tools": ARACLAR}, yeni, True)
        if ad != "tools/call":
            raise Hata(-32601, f"Method not found: {ad}")
        t = _BY.get(p.get("name") if isinstance(p.get("name"), str) else "")
        if t is None:
            raise Hata(-32602, f"Unknown tool: {p.get('name')}")
        a = p.get("arguments")
        a = {} if a is None else a
        why = denetle(a, t["inputSchema"])
        if why:
            return self._sonuc(i, {"content": [{"type": "text", "text": why}], "isError": True}, yeni)
        with self._kilit:
            self._suren[i] = False
        threading.Thread(target=self._calis, args=(i, t["name"], a, yeni), daemon=True, name=f"arac {t['name']}").start()

    def _calis(self, i: Any, ad: str, a: dict, yeni: bool) -> None:
        with self._sira:
            try:
                v = self._yap(ad, a) if not self._suren.get(i) else {}
                r: Optional[dict] = {"content": [{"type": "text", "text": v["text"]}], "isError": bool(v["error"])} if v else None
                if r and v.get("data") is not None:
                    r["structuredContent"] = v["data"]
            except Exception as e:                   # tek çağrının hatası konuşmayı bitirmesin
                print(f"{ad}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                r = {"content": [{"type": "text", "text": f"The terminal failed on this request ({type(e).__name__}). Try a different command or a shorter period."}], "isError": True}
        with self._kilit:
            birak = self._suren.pop(i, False)
        if r is not None and not birak:
            self._sonuc(i, r, yeni)

    def _yap(self, ad: str, a: dict) -> dict:
        for _ in range(2):
            if self.uzak.bul():
                try:
                    return self.uzak.calistir(ad, a, self.kim)
                except socket.timeout:
                    return {"text": "The terminal is busy and did not answer within two minutes. Try again.", "data": None, "error": True}
                except (OSError, ValueError, http.client.HTTPException):
                    self.uzak.kapi = 0               # tam bu sırada kapandı
                    continue
            break
        return self.yerel.calistir(ad, a)

    def bitir(self) -> None:
        """Girdi kapandı. Süren çağrının yanıtı beklenir: tek seferlik denemede girdi istekle birlikte biter."""
        son = time.monotonic() + BEKLE
        while self._suren and not self.koptu and time.monotonic() < son:
            time.sleep(0.05)


# --- bağlantı satırları: API ekranı gösterir ---------------------------------------------------------------------------------
def komut() -> Tuple[List[str], Dict[str, str]]:
    """İstemcinin çalıştıracağı komut ve ortamı, bu bilgisayardaki gerçek yollarla"""
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():          # penceresiz çalışan Python'un standart girdisi olmaz
        py = py.with_name("python.exe")
    return [str(py), str(paths.ROOT / "bt"), "mcp"], {"BT_DATA_DIR": str(paths.DATA)} if os.environ.get("BT_DATA_DIR") else {}


def ayar() -> Dict[str, Any]:
    """İstemcilerin ayarına yapıştırılacak satırlar ve ayar dosyalarının yeri"""
    import shlex
    import subprocess
    win, mac, ev = os.name == "nt", sys.platform == "darwin", Path.home()
    q = (lambda x: subprocess.list2cmdline([x])) if win else shlex.quote
    cmd, env = komut()
    s = {KISA: dict({"command": cmd[0], "args": cmd[1:]}, **({"env": env} if env else {}))}
    return {"kod": "claude mcp add " + "".join(f"--env {q(f'{k}={v}')} " for k, v in env.items()) + f"--scope user {KISA} -- " + " ".join(map(q, cmd)),          # --env'in ardından doğrudan ad gelirse ad da değişken sanılır
            "json": json.dumps({"mcpServers": s}, ensure_ascii=False), "parca": json.dumps(s, ensure_ascii=False)[1:-1], "komut": " ".join(map(q, cmd)),
            "masaustu": "%APPDATA%\\Claude\\claude_desktop_config.json" if win else "~/Library/Application Support/Claude/claude_desktop_config.json" if mac else "~/.config/Claude/claude_desktop_config.json",
            "cursor": "%USERPROFILE%\\.cursor\\mcp.json" if win else "~/.cursor/mcp.json",
            "izin": mac and any(str(paths.ROOT).startswith(str(ev / k) + os.sep) for k in ("Desktop", "Documents", "Downloads"))}          # Mac bu klasörlere giren programa bir kez izin sorar


def sina(sure: float = 40.0) -> Dict[str, Any]:
    """İstemcinin yapacağını yapar: komutu başka bir klasörden çalıştırır, araçları listeler, bir fiyat sorar"""
    import subprocess
    cmd, env = komut()
    ms = [{"id": 1, "method": "initialize", "params": {"protocolVersion": ESKI[0], "capabilities": {}, "clientInfo": {"name": "", "version": ""}}}, {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
          {"id": 3, "method": "tools/call", "params": {"name": "price_history", "arguments": {"symbol": "AAPL", "rows": 1}}}]
    t = time.time()
    r = subprocess.run(cmd, input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in ms).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=sure, env=dict(os.environ, **env), cwd=str(Path.home()))
    y = {m["id"]: m["result"] for m in map(json.loads, r.stdout.splitlines()) if "result" in m}
    x = y[3]
    d = (x.get("structuredContent") or {}).get("summary") or {}
    return {"n": len(y[2]["tools"]), "sn": round(time.time() - t, 1), "px": d.get("last_close"), "d": int(str(d.get("last_date") or "0").replace("-", "")), "ne": x["content"][0]["text"] if x.get("isError") else ""}


def main(argv: Optional[List[str]] = None) -> int:
    if argv:
        print("Kullanım: python3 -m bt mcp\nBu komutu yapay zekâ istemcisi çalıştırır; ayarı terminalin API ekranında yazar.", file=sys.stderr)
        return 0 if argv[0] in ("-h", "--help") else 2
    if hasattr(sys.stdin, "isatty") and sys.stdin.isatty():
        print("Terminalin yapay zekâ bağlantısı (MCP). Bu pencereye yazılacak bir şey yok: komutu yapay zekâ istemcisi çalıştırır, ayarı API ekranında yazar. Çıkmak için Ctrl+C.", file=sys.stderr, flush=True)
    os.environ["BT_OFFLINE"] = "1"                   # bu süreç internete çıkmaz; veriyi terminal toplar
    girdi, cikti = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr                          # standart çıktı yalnız protokolündür: araya giren tek satır konuşmayı bozar
    s = Sunucu(cikti)
    try:
        for ham in iter(girdi.readline, b""):
            s.satir(ham)
            if s.koptu:
                break
        s.bitir()
    except KeyboardInterrupt:
        pass
    os._exit(0)                                      # arkada kalan okuma, süreci ayakta tutmasın

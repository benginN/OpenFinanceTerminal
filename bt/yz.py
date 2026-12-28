"""Yapay zekânın kullandığı araçların işi: ekranı, fiyat geçmişini, mali tabloyu, taramayı ve makro seriyi metin ve sayı olarak verir.

Protokol ve araçların tanımı bt/mcp.py'dedir. Burası açık terminalin içinde (/api/arac/…) ya da terminal kapalıyken onun sürecinde çalışır.
Kurallar: araç yalnız okur; kişisel kayıtlar kullanıcı açmadıkça görünmez, açıkken de dosyanın kendisi değil bellekteki kopyası okunur (core/db.Perde);
her yanıtta kaynak ve tarih vardır. Çerçeve sözleri modele yazıldığı için İngilizcedir, ekranın içeriği kullanıcının dilindedir.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from . import dil, fn
from .core import cal, db, req, settings, tr
from .core.db import udb
from .core.errors import FetchError, UserError
from .fn import _komut
from .model import bars, borsa, inst, makro, quotes, screen, series, stats, uyelik
from .server import disa
from .server.disa import Hucre, Tablo

KISISEL = {"PORT": "portfolio", "ISL": "trades", "NOT": "notes", "ALRT": "alerts", "MON": "watchlists"}
PORTFOYLE = ("STRS", "MC", "OPT")                    # sembol verilmezse kullanıcının portföyünü hesaplar
YERINDE = ("AYAR", "API")                            # bilgisayarın başındaki kişi içindir: bağlantı anahtarı, dosya yolları
SURE = 14.0                                          # bir çağrının kaynak başında bekleyeceği en uzun süre, saniye
SON: Dict[str, Any] = {"n": 0, "at": 0.0, "kim": "", "ne": ""}          # yapay zekâ programından açılıştan beri gelen istek; API ekranı bağlantının kurulduğunu bununla gösterir
SIGAR = 24000                                        # bir yanıtın hedeflenen en uzun boyu, harf (yaklaşık 7–8 bin belirteç)


# --- kişisel kayıtların perdesi --------------------------------------------------------------------------------------------
# Kapalıyken kopyada kalan ayarlar: ekranın dilini, parasını, borsasını seçenler ve veri kaynağının istediği anahtar ile adres (ikisini hiçbir ekran yazmaz, _gizle örter)
KALAN = ("lang", "ulke", "pazar", "borsalar", "currency", "risk_free", "commission_bps", "bond_tax", "kapali", "history_from", "kap_days", "evds_key", "sec_ad", "ai_portfoy")


def acik() -> bool:
    """Kullanıcı kişisel kayıtlarını yapay zekâya açtı mı?"""
    return bool(settings.get("ai_portfoy"))


def kes(c: sqlite3.Connection, on: bool) -> None:
    """Kopyadan paylaşılmayanı siler. Kural tersine kurulur: sonradan eklenen kişisel tablo kendiliğinden kapalı doğar."""
    if on:
        c.execute("DELETE FROM kv WHERE k='lan.key'")
        return
    for t in [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]:
        if t != "kv":
            c.execute(f'DELETE FROM "{t}"')
    c.execute(f"DELETE FROM kv WHERE k NOT IN ({','.join('?' * len(KALAN))})", ["set." + k for k in KALAN])


@contextmanager
def perdeli(kod: str = "") -> Iterator[None]:
    """kod: yanıtın dili; kopyadaki ayar değişir, kullanıcınınki değişmez."""
    if udb.perde is not None:                        # terminal kapalı: kopya süreç boyunca durur
        yield
        return
    on = acik()

    def hazirla(c: sqlite3.Connection) -> None:
        kes(c, on)
        if kod:
            c.execute("INSERT OR REPLACE INTO kv(k,v,at) VALUES('set.lang',?,0)", (json.dumps(kod),))
    k = db.perde.set(db.Perde(udb.conn, hazirla))
    try:
        yield
    finally:
        db.perde.reset(k)


def _kapali(code: str) -> str:
    return (f"`{code}` is closed: the user has not shared their {KISISEL[code]} with AI. This is the user's choice. The switch \"{dil.t('Portföyümü yapay zekâya aç')}\" is on the terminal's `API` screen "
            "and is off by default, because everything an AI model reads is sent to the company that runs the model. Work with what the user tells you in the chat, or with market data, which is open.")


# --- sayı ve metin ----------------------------------------------------------------------------------------------------------
def _bicim() -> Any:
    d = dil.yukle(dil.secili())
    return d.bicim if d else None


def _px(v: float, dec: Optional[int]) -> int:
    a = abs(v)
    return dec if dec is not None else 2 if a >= 1 or a == 0 or a >= 0.01 and abs(a * 100 - round(a * 100)) < 1e-7 else 4 if a >= 0.1 else 5 if a >= 0.001 else 8


def yaz(h: Hucre, B: Any = None) -> str:
    """Hücrenin ekrandaki yazılışı (web/js/core/fmt.js f ile aynı kurallar); yalnız tarih her dilde 2026-12-24'tür. B: seçili dilin sayı yazımı."""
    v, f, d = h.v, h.f, h.dec
    if h.t:
        return h.t
    if v is None or v == "" or isinstance(v, (list, tuple, dict)):
        return "–"
    if f == "yn" or isinstance(v, bool):
        return "yes" if v else "no"
    if f in disa.TARIH:
        return str(disa.duz(h) or "–")
    if not isinstance(v, (int, float)):
        return " ".join(str(v).replace("\u00a0", " ").replace("\u2060", "").split())
    if not math.isfinite(v):
        return "–"
    n = {"int": 0, "n0": 0, "n1": 1, "n3": 3, "n4": 4}
    if f == "px":
        s = tr.fmt(v, _px(v, d))
    elif f in ("pct", "pc"):
        s = tr.pct(v, d if d is not None else 2 if f == "pct" else 1, f == "pct")
    elif f == "chg":
        s = tr.fmt(v, d if d is not None else 2, True)
    elif f == "big":
        s = tr.big(v, d)
    elif f == "x":
        s = tr.fmt(v, d if d is not None else 0 if abs(v) >= 100 else 1 if abs(v) >= 10 else 2) + "x"
    elif f == "bp":
        s = tr.fmt(v, 0, True) + " bp"
    elif f == "pp":
        s = tr.fmt(v, d if d is not None else 2, True) + " pp"
    elif f == "days":
        s = tr.fmt(v, 0) + " days"
    elif f == "n24":
        s = re.sub(r"00$", "", tr.fmt(v, 4))
    elif f in n:
        s = tr.fmt(v, n[f])
    elif f in ("str", "sym"):
        s = tr.fmt(v, 0 if v == int(v) else 2)
    else:
        s = tr.fmt(v, d if d is not None else 2)
    return (B.cevir(s) if B else s).replace("\u00a0", " ").replace("−", "-")


def metin(v: Any) -> str:
    """Komut taşıyan metin; komut ters tırnak içinde kalır ki model onu çalıştırabilsin: `OLAY t=bilanco|bilanço takvimi` → bilanço takvimi (`OLAY t=bilanco`)"""
    if isinstance(v, (list, tuple)):
        return "".join((f"{x['l']} (`{x['cmd']}`)" if x.get("l") and x["l"] != x["cmd"] else f"`{x['cmd']}`") if isinstance(x, dict) and x.get("cmd") else str(x) for x in v)
    return re.sub(r"`([^`|]+)\|([^`]+)`", lambda m: f"{m[2]} (`{m[1]}`)" if m[1] != m[2] else f"`{m[1]}`", str(v or "")).replace("\u00a0", " ").replace("\u2060", "")


def _hc(s: str, n: int = 160) -> str:
    s = s.replace("|", "\\|").replace("\n", " ")
    return s if len(s) <= n else tr.shorten(s, n)


def md(cols: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return "\n".join(["| " + " | ".join(_hc(c) or " " for c in cols) + " |", "|" + "---|" * len(cols)] + ["| " + " | ".join(_hc(c) for c in r) + " |" for r in rows])


def _dizi(t: Tablo, B: Any, bas: int = 0, son: Optional[int] = None) -> str:
    """Kümeli tabloda küme adı her satırda yinelenmez, kendi satırında durur."""
    g = 1 if t.tur == "table" and t.blok and t.blok.get("group") and t.cols[0].id == t.blok["group"] else 0
    out, onceki = [], None
    for r in t.rows[bas:son]:
        if g and r[0].v != onceki:
            onceki = r[0].v
            out.append([f"**{yaz(r[0], B)}**"] + [" "] * (len(t.cols) - 2))
        out.append([yaz(h, B) for h in r[g:]])
    return md([disa.baslik(c) if c.f not in ("pct", "pc", "x", "bp", "pp", "days") else c.ad for c in t.cols[g:]], out)


def _haber(t: Tablo, B: Any, n: int) -> str:
    """Haber ve olay satırları; yönlendirme adresi yüzlerce harf tuttuğu için yalnız kısa olanı yazılır"""
    out = []
    for r in t.rows[:n]:
        x = {c.id: yaz(h, B) for c, h in zip(t.cols, r) if not disa._bos(h.v)}
        src, url = x.get("src") or x.get("s") or "", x.get("url") or x.get("u") or ""
        out.append("- " + " ".join(y for y in (x.get("d", ""), f"[{x['sym']}]" if x.get("sym") else "", x.get("title") or x.get("t") or "", f"({src})" if src else "") if y)
                   + (f": {tr.shorten(x['text'], 300)}" if x.get("text") else "") + (f" {url}" if 0 < len(url) <= 120 else ""))
    return "\n".join(out)


# --- ekran → metin ----------------------------------------------------------------------------------------------------------
def _cizgi(t: Tablo, B: Any, n: int) -> str:
    """Uzun seri: ekranın ilk gösterdiği aralıktan eşit aralıklı örnekler, her çizginin en düşüğü ve en yükseği. Bütün noktalar table=… ile istenir."""
    rs = [r for r in t.rows[::-1] if r[0].v >= t.gor]          # eskiden yeniye
    dolu = lambda i: sum(h.v is not None for h in rs[i][1:])
    k: List[int] = []
    for j in range(n):                                       # tatiller borsadan borsaya değişir: örnek, yakındaki en dolu günden
        i = round(j * (len(rs) - 1) / (n - 1))
        k.append(max((x for x in range(max(0, i - 3), min(len(rs), i + 4))), key=lambda x: (dolu(x), -abs(x - i))))
    out = [md([c.ad for c in t.cols], [[yaz(h, B) for h in rs[i]] for i in sorted(set(k))])]
    for j, c in enumerate(t.cols[1:], 1):
        x = [(r[j].v, r[0]) for r in rs if isinstance(r[j].v, (int, float)) and r[j].f != "yn"]
        if x:
            a, b = min(x, key=lambda q: q[0]), max(x, key=lambda q: q[0])
            z = lambda q: yaz(Hucre(q[0], c.f, rs[0][j].dec), B)
            out.append(f"- {c.ad or t.ad}: lowest {z(a)} ({yaz(a[1], B)}), highest {z(b)} ({yaz(b[1], B)}), latest {z(x[-1])} ({yaz(x[-1][1], B)})")
    return "\n".join(out[:1]) + "\n\n" + "\n".join(out[1:])


def _baslik(b: dict, ad: str) -> str:
    return f"### {ad}" + (f" ({b['sub']})" if b.get("sub") else "")


def _parca(b: dict, ts: List[Tablo], B: Any, n: int) -> List[str]:
    """Bir bloğun metni. n: tablodan en çok bu kadar satır."""
    k = b["t"]
    if k == "note":
        return ["> " + metin(b["text"]).replace("\n", "\n> ")]
    if k == "text":
        x = metin(b["body"])
        return ([f"### {b['title']}"] if b.get("title") else []) + [x if len(x) <= 60 * n else tr.shorten(x, 60 * n)]
    if k == "form":
        return []
    out: List[str] = []
    for t in ts:
        top = t.tur in ("tiles", "kv")
        if top:
            q = [f"- {_hc(str(r[0].v))}: {yaz(r[1], B)}" + (f" ({yaz(r[3], B)})" if len(r) > 3 and r[3].v not in (None, "") else "") for r in t.rows]
            out += ([f"### {b['title']}"] if b.get("title") else []) + ["\n".join(q)]
            continue
        out.append(_baslik(b if k != "custom" else b["data"], t.ad))
        if t.tur == "defs":
            out.append("\n".join("- " + (f"{r[0].v}: " if r[0].v else "") + str(r[2].v or "") + (f" (`{r[1].v}`)" if r[1].v else "") for r in t.rows))
            continue
        if not t.rows:
            out.append(metin(b.get("empty") or "") or "No rows.")
            continue
        if t.tur == "items" or t.cols[-1].id == "u" and t.cols[0].f == "dt":
            m = min(n, 25)
            out.append(_haber(t, B, m))
            if len(t.rows) > m:
                out.append(f"The first {m} of {len(t.rows)}; more: `table`={t.n}, `start`={m + 1}.")
            continue
        uzun = t.tur == "line" or k == "custom" and b["mod"] == "gp"
        if uzun and len(t.rows) > n:
            out.append(_cizgi(t, B, max(5, min(9, n))))
            out.append(f"Chart with {len(t.rows)} points; all of them: `table`={t.n}.")
        else:
            m = min(n, 12) if t.tur in ("scatter", "tree", "bars") else n
            out.append(_dizi(t, B, 0, m))
            if len(t.rows) > m:
                out.append(f"Rows 1–{m} of {len(t.rows)}; more: `table`={t.n}, `start`={m + 1}.")
    if ts and b.get("foot") and ts[0].rows:
        f = b["foot"]
        x = [(c.ad, yaz(disa._h(f[c.id], c.f), B)) for c in ts[0].cols if f.get(c.id) not in (None, "")]
        out.append("Total: " + "; ".join(f"{a} {v}" if a else v for a, v in x))
    x = b.get("note") or (b.get("data") or {}).get("note")
    return out + ([metin(x)] if x and ts else [])


_DURUM = {"eod": "end of day", "live": "live", "delayed": "delayed", "stale": "not up to date"}


def _kaynak(out: dict) -> str:
    x = []
    for s in out.get("src") or ():
        a = [str(s["as_of"])] if s.get("as_of") else []
        a += [_DURUM.get(s.get("status") or "", s.get("status") or "")] + ([metin(s["note"])] if s.get("note") else [])
        x.append(s["src"] + (f" ({', '.join(y for y in a if y)})" if any(a) else ""))
    return "Sources: " + "; ".join(x) + "." if x else ""


def _denetim(out: dict) -> str:
    """Ekranın seçenekleri, komuta nasıl yazılacağıyla"""
    x = []
    for c in out.get("controls") or ():
        o = c.get("options")
        if o:
            q = [f"{a}={b}" if a and tr.fold(a) != tr.fold(b) else a or f"(empty)={b}" for a, b in o]
            x.append(f"- `{c['id']}` {c.get('label') or ''}: " + ", ".join(q[:14]) + (f", … {len(q)} choices" if len(q) > 14 else "") + f" [now {c['value'] or '(empty)'}]")
        elif c["type"] == "check":
            x.append(f"- `{c['id']}` {c['label']}: 1 or 0 [now {1 if c['value'] else 0}]")
        else:
            x.append(f"- `{c['id']}` {c['label']} [now {c['value'] if c['value'] not in (None, '') else '(empty)'}]")
    return "Options, added to the command as `id=value`:\n" + "\n".join(x) if x else ""


def _tepe(out: dict, B: Any) -> List[str]:
    s, q = out.get("sym"), out.get("quote")
    x = [f"# {out['title']}" + (f": {s['name']} ({s['code']})" if s and s["name"] and s["name"] not in out["title"] else "") + f" [{out['komut']}]"]
    if out.get("sub"):
        x.append(metin(out["sub"]))
    if q and q.get("px") is not None:
        d = q.get("dec")
        x.append(f"Last price {yaz(Hucre(q['px'], 'px', d), B)} {q.get('ccy') or ''}".rstrip() + (f", {yaz(Hucre(q['pct'], 'pct'), B)} on the day" if q.get("pct") is not None else "") + f"; {disa._gun(q['d']) if q.get('d') else ''} {_DURUM.get(q.get('status') or '', '')}, {q.get('src') or ''}".replace("  ", " ")
                 + (f"; {metin(q['note'])}" if q.get("note") else "") + ".")
    return x


def ekran_metni(out: dict, tablo: Any = None, bas: int = 1, satir: int = 0) -> str:
    """Ekran, sade metin olarak. tablo verilirse yalnız o parça, bas'tan başlayarak. Boyu sığana dek tabloların gösterilen satırı azalır; kalanı nasıl isteneceği yazılır."""
    B, ts = _bicim(), disa.tablolar(out)
    tepe, alt = _tepe(out, B), [x for x in (_kaynak(out), *("Note: " + metin(w) for w in out.get("warn") or ())) if x]
    if tablo not in (None, ""):
        t = disa.sec(ts, str(tablo))
        a, n = max(1, bas), min(satir or 100, 300)
        rows = t.rows[a - 1:a - 1 + n]
        govde = _dizi(t, B, a - 1, a - 1 + n)
        while len(govde) > 2 * SIGAR and n > 5:
            n = n * 2 // 3
            govde = _dizi(t, B, a - 1, a - 1 + n)
        rows = rows[:n]
        yer = f"Rows {a}–{a + len(rows) - 1} of {len(t.rows)}" + (f"; more: `start`={a + len(rows)}" if a + len(rows) <= len(t.rows) else "") + "." if rows else f"No rows from {a}; the table has {len(t.rows)}."
        return "\n\n".join([*tepe, f"### {t.ad} (table {t.n})", govde, yer, *alt])
    by: Dict[int, List[Tablo]] = {}
    for t in ts:
        by.setdefault(id(t.blok), []).append(t)
    s = ""
    for n in ((satir,) if satir else (40, 25, 15, 10, 6)):
        x = list(tepe)
        for b in disa.duz_bloklar(out.get("blocks") or ()):
            x += [p for p in _parca(b, by.get(id(b), []), B, min(n, 200)) if p]
        s = "\n\n".join([*x, *alt, *([_denetim(out)] if out.get("controls") else [])])
        if len(s) <= SIGAR:
            return s
    return s if len(s) <= 2 * SIGAR else s[:s.rfind("\n", 0, 2 * SIGAR)] + "\n\nCut here. Ask for one part with `table`: " + "; ".join(f"{t.n} {t.ad} ({len(t.rows)} rows)" for t in ts)


# --- araçlar: her biri (metin, veri) döndürür ------------------------------------------------------------------------------
def run_screen(a: dict) -> Tuple[str, Optional[dict]]:
    k = " ".join(str(a["command"]).split())
    q = _komut.solve(k)
    c = q.get("fn") or ""
    if c in YERINDE:
        raise UserError(f"`{c}` is for the person at the computer (settings, addresses, keys); it is closed to AI.")
    if c in KISISEL and not acik():
        raise UserError(_kapali(c))
    try:
        out = dil.out(disa.calistir(k, 12.0, q))
    except UserError as e:
        if c in PORTFOYLE and not q.get("a") and not q.get("s") and not acik():
            raise UserError(f"Without a symbol `{c}` works on the user's portfolio. " + _kapali("PORT") + f" With symbols it is open: `{c} AAPL TLT` takes them as an equally weighted list.")
        raise e
    return ekran_metni(out, a.get("table"), int(a.get("start") or 1), int(a.get("rows") or 0)), None


def _tur(r: dict) -> str:
    return {"EQ": "stock", "US": "stock", "INT": "stock", "IDX": "index", "W": "index", "FX": "currency", "CMD": "commodity", "RT": "interest rate", "CRY": "crypto", "ETF": "fund", "FON": "fund", "FUT": "futures", "OPT": "option", "MAC": "economic series",
            "BOND": "bond", "EUB": "eurobond"}.get(r["kind"], r["kind"]) if r.get("grp") not in inst.FUNDS else "fund"


def _adi(r: dict) -> str:
    """Kayıt adının İngilizcesi; şirket adı olduğu gibi kalır"""
    d = dil.yukle("en")
    return d.ad(r["name"] or r["code"]) if d else r["name"] or r["code"]


def find_symbol(a: dict) -> Tuple[str, dict]:
    q, n = str(a["query"]).strip(), max(1, min(int(a.get("limit") or 10), 30))
    kat = {"stock": inst.STOCKS, "fund": ("ETF", "FON", "US", "INT"), "index": ("IDX", "W"), "currency": ("FX",), "commodity": ("CMD",), "rate": ("RT",), "crypto": ("CRY",), "bond": ("BOND", "EUB"), "derivative": ("FUT", "OPT"), "series": ("MAC",)}.get(a.get("type") or "")
    xs = inst.search(q, 4 * n if a.get("type") in ("stock", "fund") else n, tuple(kat) if kat else None)
    rs = [r for r in (inst.get(x["sym"]) for x in xs) if r]
    c = _komut.solve(q)                              # komut satırının açacağı kayıt başa: "gold", "euro"; listede olmayan yabancı kod kaynağa sorulur
    r0 = inst.find(c["s"]) if c.get("fn") == "DES" and c.get("s") else None
    if r0 and (not kat or r0["kind"] in kat):
        rs = [r0] + [r for r in rs if r["sym"] != r0["sym"]]
    if a.get("type") in ("stock", "fund"):
        rs = [r for r in rs if (_tur(r) == "fund") == (a["type"] == "fund")]
    out = []
    for r in rs[:n]:
        b = borsa.of(r)
        out.append({"symbol": r["code"], "name": _adi(r), "type": _tur(r), "market": dil.t(b.country, "en") + f" ({b.id})" if b else "", "currency": r["ccy"] or "", "sector": dil.t(r["sector"], "en") if r.get("sector") else ""})
    if not out:
        raise UserError(f"Nothing matches \"{q}\". Try the ticker, the company's full name, or a country with `run_screen` (for example `MKT GERMANY`).")
    return md(["Symbol", "Name", "Type", "Market", "Currency", "Sector"], [[x[k] for k in ("symbol", "name", "type", "market", "currency", "sector")] for x in out]) + f"\n\nUse the symbol in a command, for example `{out[0]['symbol']}` for the overview or `{out[0]['symbol']} HP 1Y` for prices.", {"matches": out}


_SIK = {"daily": "D", "weekly": "W", "monthly": "M", "quarterly": "Q", "yearly": "Y"}
_DUZ = {"split": "split", "total_return": "all", "none": "none"}
_PARA = {"": "", "own": "", "TRY": "TRY", "USD": "USD", "EUR": "EUR", "GOLD": "ALTIN", "REAL": "REEL"}


def _gunu(s: Any, bos: int, son: bool = False) -> int:
    """2024-01-31, 2024-01 ya da 2024; son: dönemin bittiği gün"""
    if s in (None, ""):
        return bos
    try:
        t = str(s).strip()
        if re.fullmatch(r"\d{4}(-\d\d)?", t):          # 31 her aya sığar: yalnız karşılaştırmada kullanılır
            y, _, m = t.partition("-")
            return int(y) * 10000 + (int(m or (12 if son else 1))) * 100 + (31 if son else 1)
        return tr.ymd(t)
    except ValueError:
        raise UserError(f"\"{s}\" is not a date. Write it as 2024-01-31.")


def _sembol(s: Any) -> Tuple[str, Optional[dict]]:
    from .model import expr
    s = str(s or "").strip()
    if expr.is_expr(s) and not inst.find(s):
        expr.parse(s)
        return s, None
    try:
        r = inst.resolve(s)
    except UserError:
        r = inst.guess(s, _komut.ADLI) or inst.discover(s)
        if not r:
            raise UserError(f"\"{s}\" was not found. Look it up with `find_symbol`.")
    return r["sym"], r


def price_history(a: dict) -> Tuple[str, dict]:
    sym, r = _sembol(a["symbol"])
    if r and r["kind"] == "MAC":
        raise UserError(f"\"{r['code']}\" is an economic series; use `economic_data`.")
    bugun = cal.today()
    end = _gunu(a.get("end"), 99999999, True)
    start = _gunu(a.get("start"), min(end, bugun) - 10000)
    f, adj, ccy, n = a.get("frequency") or "daily", a.get("adjustment") or "split", tr.upper(str(a.get("currency") or "")), max(1, min(int(a.get("rows") or 60), 500))
    if ccy not in _PARA:
        raise UserError("currency can be TRY, USD, EUR, GOLD (grams of gold) or REAL (in today's money); leave it out for the symbol's own currency.")
    h = bars.hist(sym, start, end, _SIK[f], _DUZ[adj], _PARA[ccy])
    d, c = h["d"], h["c"]
    if not d:
        raise UserError(f"There is no price between {disa._gun(start)} and {disa._gun(min(end, bugun))} in the terminal for {r['code'] if r else sym}.")
    own = (r or {}).get("ccy") or ""
    para = {"ALTIN": "grams of gold", "REEL": f"{own}, in today's money"}.get(_PARA[ccy], _PARA[ccy] or own)
    xs = [(g, v) for g, v in zip(d, c) if v is not None]
    hi, lo, ilk, son = max(xs, key=lambda x: x[1]), min(xs, key=lambda x: x[1]), xs[0], xs[-1]
    yil = (tr.to_date(son[0]) - tr.to_date(ilk[0])).days / 365.25
    r4 = lambda v: None if v is None else float(f"{v:.6g}")
    st: Dict[str, Any] = {"first_date": disa._gun(ilk[0]), "first_close": r4(ilk[1]), "last_date": disa._gun(son[0]), "last_close": r4(son[1]), "change_pct": r4((son[1] / ilk[1] - 1) * 100) if ilk[1] else None,
                          "annualized_pct": r4(((son[1] / ilk[1]) ** (1 / yil) - 1) * 100) if yil >= 1 and ilk[1] and son[1] / ilk[1] > 0 else None, "highest_close": r4(hi[1]), "highest_date": disa._gun(hi[0]), "lowest_close": r4(lo[1]), "lowest_date": disa._gun(lo[0]),
                          "max_drawdown_pct": r4(min(stats.drawdown([v for _, v in xs]))), "volatility_pct": r4(stats.vol([v for _, v in xs])) if f == "daily" and len(xs) > 40 else None}
    ohlc = any(v is not None for v in h.get("o") or ())
    ks = [("date", "Date", "d")] + ([("open", "Open", "o"), ("high", "High", "h"), ("low", "Low", "l")] if ohlc else []) + [("close", "Close", "c")] + ([("volume", "Volume", "v")] if any(h.get("v") or ()) else [])
    rows = [[disa._gun(d[i]) if k == "d" else None if h[k][i] is None else int(h[k][i]) if k == "v" else r4(h[k][i]) for _, _, k in ks] for i in range(max(0, len(d) - n), len(d))]
    ad = _adi(r) if r else sym
    aciklama = {"split": "adjusted for splits and bonus issues, dividends not included", "all": "total return: dividends reinvested, splits adjusted", "none": "as quoted on the day, not adjusted"}[_DUZ[adj]]
    q = quotes.get(sym)
    s = [f"# {ad} ({r['code'] if r else sym}): {f} prices" + (f", {para}" if para else ""),
         f"{st['first_date']} to {st['last_date']}, {len(d)} rows; {aciklama}. Source: {q.get('src') or 'terminal'}.",
         f"First close {st['first_close']}, last close {st['last_close']}: {st['change_pct']:+.2f}%" + (f" ({st['annualized_pct']:+.2f}% a year)" if st["annualized_pct"] is not None else "") + f". Highest close {st['highest_close']} on {st['highest_date']}, lowest {st['lowest_close']} on {st['lowest_date']}. "
         f"Largest fall from a peak {st['max_drawdown_pct']:.2f}%." + (f" Annualized volatility {st['volatility_pct']:.1f}%." if st["volatility_pct"] is not None else "") if st["change_pct"] is not None else "",
         md([x[1] for x in ks], [["–" if v is None else str(v) for v in x] for x in rows])]
    if len(d) > n:
        s.append(f"The last {n} of {len(d)} rows. For earlier ones set `end` to {disa._gun(d[len(d) - n - 1])}, raise `rows` (up to 500) or choose a lower `frequency`. The summary above covers the whole period.")
    return "\n\n".join(x for x in s if x), {"symbol": r["code"] if r else sym, "name": ad, "currency": para, "frequency": f, "adjustment": adj, "total_rows": len(d), "summary": st, "columns": [x[0] for x in ks], "rows": rows}


_TABLO = {"summary": "ozet", "income": "gelir", "balance": "bilanco", "cash_flow": "nakit", "ratios": "oran"}
_DONEM = {"annual": "y", "quarterly": "q", "ttm": "ttm"}


def _sade(v: float, n: int) -> Any:
    v = round(v, n)
    return int(v) if v == int(v) else v


def _milyon(t: Tablo) -> List[List[Any]]:
    """Mali tablonun hücreleri: tutar milyon olarak, yüzde iki, kalanı dört basamakla"""
    return [[disa.duz(h) if not isinstance(h.v, (int, float)) or isinstance(h.v, bool) or h.f in disa.TARIH else _sade(h.v / 1e6, 1 if abs(h.v) >= 1e7 else 3) if h.f == "big" else _sade(h.v, 2 if h.f in ("pct", "pc") else 4) for h in r] for r in t.rows]


def financials(a: dict) -> Tuple[str, dict]:
    sym, r = _sembol(a["symbol"])
    if not r or r["kind"] not in inst.STOCKS or _tur(r) == "fund":
        raise UserError(f"{r['name'] if r else sym} has no financial statements; they exist for companies only.")
    st, per = a.get("statement") or "summary", a.get("period") or "annual"
    out = dil.out(disa.calistir(f"{sym} FA t={_TABLO[st]} v={_DONEM[per]}", 12.0))
    gercek = {k: v for v, k in _DONEM.items()}.get(next((c["value"] for c in out["controls"] if c["id"] == "v"), ""), "")
    ts = [t for t in disa.tablolar(out) if t.tur == "table" and t.rows]
    if not ts:
        raise UserError(f"The terminal has no {st.replace('_', ' ')} for {r['code']}.")
    v = [{"title": t.ad, "columns": [disa.baslik(c) for c in t.cols], "rows": _milyon(t)} for t in ts]
    n = lambda x: "–" if x is None else str(x)
    s = [f"# {r['name']} ({r['code']}): {st.replace('_', ' ')}", f"{metin(out.get('sub') or '')}. Amounts are in millions" + ("; ratios and per-share values as shown." if st != "ratios" else "."), *(f"### {t['title']}\n{md(t['columns'], [[n(x) for x in y] for y in t['rows']])}" for t in v)]
    if gercek and gercek != per and st != "ratios":
        s.insert(2, f"The {per} view does not exist for this company; this is the {gercek} one.")
    s += ["Note: " + metin(w) for w in out.get("warn") or ()] + [_kaynak(out)]
    return "\n\n".join(x for x in s if x), {"symbol": r["code"], "name": r["name"], "statement": st, "period": gercek or per, "basis": metin(out.get("sub") or ""), "amounts_in": "millions", "tables": v}


def _alanlar(yab: bool) -> str:
    out = []
    for k in [*screen.market.TECH, *screen.metrics.CAT]:
        ad = screen.market.field(k, yab)[0]
        en = dil.t(ad, "en")
        out.append(screen.ING.get(k, k) + (f" ({en})" if en != ad or ad.isascii() else ""))
    return ", ".join(out)


def _borsa(s: str) -> Optional["borsa.Borsa"]:
    """Ülke ya da borsa adı, komut satırının tanıdığı bütün yazılışlarıyla: Turkey, United Kingdom, South Korea"""
    m = re.fullmatch(r"m=([A-Z]+)", _komut.solve(f"MKT {s}", net=False).get("a") or "")
    return borsa.named(s) or next((b for b in borsa.every() if m and b.id == m[1] or tr.fold(dil.t(b.country, "en")) == tr.fold(s)), None)


def _pazar(s: str) -> Tuple[str, str, str]:
    """(borsa, endeks, ad)"""
    t = tr.fold(s)
    if t in ("world", "all", "global", "dunya", "w"):
        return "W", "", "world, companies above about 2 billion dollars"
    ix = uyelik.named(s) if s else None
    if ix:
        return ix.ms[0], ix.id, ix.name
    b = _borsa(s)
    if not b:
        raise UserError(f"\"{s}\" is not a market in the terminal. Write a country (US, Germany, Japan, Turkey), an index (SP500, NASDAQ100, DAX) or \"world\". Markets: " + ", ".join(dil.t(b.country, "en") for b in borsa.every()) + ".")
    return b.id, "", dil.t(b.country, "en")


def screen_stocks(a: dict) -> Tuple[str, dict]:
    m, u, ad = _pazar(str(a.get("market") or "US").strip())
    yab, q, n = m != "TR", str(a.get("criteria") or "").strip(), max(1, int(a.get("limit") or 25))          # en çoğu bt/mcp.py sınırlar; Python istemcisi hepsini ister
    try:
        ic = dil.oku(q)
        screen.parse(ic)
    except UserError as e:
        raise UserError(_cumle(dil.t(str(e)), f"Fields: {_alanlar(yab)}."))
    al = lambda x: screen.alan(str(x)) or _yok(x, yab)
    cols = [al(x) for x in a.get("columns") or ()]
    out = fn.run("EQS", {"m": m, "u": u, "q": ic, "cols": ",".join(cols)})
    if out.get("wait") and req.settle(out["wait"], 10):
        out = fn.run("EQS", {"m": m, "u": u, "q": ic, "cols": ",".join(cols)})
    if out.get("error"):
        raise UserError(_cumle(dil.t(out["error"]["msg"]), dil.t(out["error"].get("hint") or "")))
    bs = list(disa.duz_bloklar(out["blocks"]))
    x = next((b["data"] for b in bs if b["t"] == "custom"), {})
    if x.get("err"):
        raise UserError(_cumle(dil.t(x["err"]), f"Fields: {_alanlar(yab)}."))
    ham = next((b for b in bs if b["t"] == "table"), None)
    if ham is None:
        raise UserError("The screener returned no table.")
    k = al(a["sort"]) if a.get("sort") else (ham.get("sort") or ["mcap"])[0]
    deger = lambda r: disa._h(r.get({"sektor": "sector", "ulke": "ctry", "kod": "sym", "ad": "name"}.get(k, k))).v
    rows = sorted((r for r in ham["rows"] if deger(r) is not None), key=deger, reverse=a.get("descending") is not False)
    rows += [r for r in ham["rows"] if deger(r) is None]
    b = dict(ham, rows=rows[:n])
    out["blocks"] = [b]
    t = disa.tablolar(dil.out(out))[0]
    v = [{"id": screen.ING.get(c.id, c.id) if c.id not in ("code", "name", "sector", "ctry") else {"code": "symbol", "ctry": "country"}.get(c.id, c.id), "name": c.ad, "unit": c.birim} for c in t.cols]
    dz = [[float(f"{x:.6g}") if isinstance(x, float) else x for x in map(disa.duz, r)] for r in t.rows]
    B = _bicim()
    s = [f"# {len(rows)} of {x.get('all')} companies match: {ad}", f"Criteria: `{x.get('q') or q}`. Sorted by {screen.ING.get(k, k)}, {'highest' if a.get('descending') is not False else 'lowest'} first" + (f"; the first {n} shown" if len(rows) > n else "") + ".", _dizi(t, B) if t.rows else "No company matches. Loosen the criteria.",
         metin(dil.t(ham["note"])) if ham.get("note") else "", _kaynak(dil.out({"src": out["src"]}))] + ["Note: " + metin(dil.t(w)) for w in out.get("warn") or ()]
    return "\n\n".join(y for y in s if y), {"market": ad, "criteria": str(x.get("q") or q), "matched": len(rows), "universe": int(x.get("all") or 0), "columns": v, "rows": dz}


def _yok(x: Any, yab: bool) -> str:
    raise UserError(f"\"{x}\" is not a field of the screener. Fields: {_alanlar(yab)}.")


_FREK = {"G": "daily", "I": "business days", "H": "weekly", "A": "monthly", "C": "quarterly", "Y": "yearly"}


def _birim(u: str) -> str:
    return "index" if u == "endeks" else dil.t(u, "en") if u else ""


def _seri(s: str) -> Optional[str]:
    """Yazılan seri kodu; katalogda yoksa dış kaynağın koduna benziyor mu"""
    k = s.strip().upper().replace("İ", "I")
    return k if k in series.CAT or re.fullmatch(r"(TP|FRED|WB\.[A-Z]{3}|IMF\.[A-Z]{3})\.[A-Z0-9_.]+", k) else None


def _seri_ara(q: str) -> List[dict]:
    w = [x for x in tr.fold(q).split() if x not in ("the", "of", "in", "for", "rate", "data", "turkish")]
    en = lambda x: dil.t(x, "en") if x else ""
    out = []
    for s in series.CAT.values():
        hay = tr.fold(" ".join((s["id"], s["name"], en(s["name"]), s["grp"], en(s["grp"]), s["note"], en(s["note"]))))
        n = sum(1 for x in w if x in hay)
        if n:
            out.append((-n, s["ord"], s))
    en_cok = min((x[0] for x in out), default=0)
    return [s for n, _, s in sorted(out, key=lambda x: x[:2]) if n == en_cok]


def economic_data(a: dict) -> Tuple[str, dict]:
    kod, ara, ulke = str(a.get("series") or "").strip(), str(a.get("search") or "").strip(), str(a.get("country") or "").strip()
    if not (kod or ara or ulke):
        raise UserError("Give one of: `series` (a code), `search` (words) or `country`.")
    if ulke and not kod:
        b = _borsa(ulke)
        u = makro.ulke_bul(ulke) or next((k for k, ad in makro.ULKE.items() if tr.fold(dil.t(ad, "en")) == tr.fold(ulke)), None) or (makro.ulke_bul(b.country) if b else None)
        if not u:
            raise UserError(f"\"{ulke}\" is not a country in the terminal. Write its English name or the three-letter code: Brazil, BRA.")
        out = dil.out(disa.calistir(f"ECST {u}", 12.0))
        return ekran_metni(out), {"series": [], "matches": [], "country": dil.t(makro.ULKE[u], "en")}
    if ara and not kod:
        ms = _seri_ara(ara)
        if not ms:
            raise UserError(f"No series in the catalog matches \"{ara}\". The catalog covers Turkey, the US and the euro area; for other countries use `country`, or a FRED code such as `FRED.UNRATE`.")
        v = [{"code": s["id"], "name": dil.t(s["name"]), "unit": _birim(s["unit"]), "frequency": _FREK[s["freq"]]} for s in ms[:25]]
        return f"{len(ms)} series match \"{ara}\"" + (", the first 25" if len(ms) > 25 else "") + ". Read one with `series`:\n\n" + md(["Code", "Name", "Unit", "Frequency"], [list(x.values()) for x in v]), {"series": [], "matches": v}
    ks = [x for x in re.split(r"[,\s]+", kod) if x][:5]
    v, s = [], []
    n = max(1, int(a.get("rows") or 36))
    for x in ks:
        k = _seri(x)
        if not k:
            raise UserError(f"\"{x}\" is not a series code. Find it with `search`, or use FRED.CODE, WB.TUR.CODE, IMF.TUR.CODE.")
        i = series.info(k)
        d, y = series.get(k, _gunu(a.get("start"), 0), _gunu(a.get("end"), 99999999, True))
        if not d:
            raise UserError(f"{k} has no value in this period.")
        ay = i["freq"] in "ACY"
        g = lambda q: (disa._gun(q) or "")[:7 if ay and i["freq"] != "Y" else 4 if i["freq"] == "Y" else 10]
        rows = [[g(p), float(f"{z:.10g}")] for p, z in zip(d[-n:], y[-n:])]
        bir, ad, kay = _birim(i["unit"]), dil.t(i["name"]), _seri_kaynak(i["src"])
        v.append({"code": k, "name": ad, "unit": bir, "frequency": _FREK[i["freq"]], "source": kay, "total_rows": len(d), "rows": rows})
        s.append(f"# {ad} ({k})\n\n{_FREK[i['freq']].capitalize()}" + (f", {bir}" if bir else "") + f"; source: {kay}." + (f" {metin(dil.t(i['note']))}." if i["note"] else "") + f"\n\nLatest: {rows[-1][1]} ({rows[-1][0]})." + (f" {len(d)} values from {g(d[0])}; the last {n} follow." if len(d) > n else "") + "\n\n" + md(["Date", "Value"], [[p, str(z)] for p, z in rows]))
    return "\n\n".join(s), {"series": v, "matches": []}


def _seri_kaynak(src: str) -> str:
    return {"evds": "Central bank of Türkiye (EVDS)", "fred": "FRED, St. Louis Fed", "wb": "World Bank", "imf": "IMF World Economic Outlook", "bist": "Borsa Istanbul"}.get(src.partition(":")[0], "calculated by the terminal from official series" if src.startswith("=") else src)


def list_screens(a: dict) -> Tuple[str, Optional[dict]]:
    t = str(a.get("topic") or "").strip()
    f = fn.lookup(t.split()[0]) if t and len(t.split()) == 1 else None
    if f:
        return ekran_metni(dil.out(disa.calistir(f"HELP {f.code}", 5.0))), None
    from .fn import yardim
    on = acik()
    gr: Dict[str, List[str]] = {}
    w = [x for x in tr.fold(t).split() if len(x) > 2]
    for x in fn.catalog():
        c = x["code"]
        if c in YERINDE or c in KISISEL and not on:
            continue
        ad, ne = dil.t(x["title"]), dil.t(x["desc"])
        if w:
            hay = tr.fold(" ".join((c, x["title"], ad, dil.t(x["title"], "en"), x["desc"], ne, dil.t(x["desc"], "en"), *x["alias"], dil.t((yardim.SCREENS.get(c) or {}).get("what") or "", "en"))))
            if not any(y in hay for y in w):
                continue
        gr.setdefault(dil.t(x["grp"]), []).append(f"- `{c}` {ad}: {metin(ne)}. Example: `{x['ex'] or c}`")
    if not gr:
        return f"No screen matches \"{t}\"; call `list_screens` without a topic for all of them.", None
    return ("Commands are a symbol plus a code (`AAPL RV`) or a code with words (`MKT GERMANY`, `BORS ccy=usd`). Codes marked for Borsa Istanbul work with Turkish shares only. For how to read one screen and its options: `list_screens` with its code as `topic`.\n\n"
            + "\n\n".join(f"## {g}\n" + "\n".join(x) for g, x in gr.items())), None


ARAC: Dict[str, Callable[[dict], Tuple[str, Optional[dict]]]] = {f.__name__: f for f in (find_symbol, run_screen, price_history, financials, screen_stocks, economic_data, list_screens)}


def _cumle(a: str, b: str) -> str:
    return f"{a}{'' if a.endswith(('.', '!', '?', ':')) else '.'} {b}".strip() if b else a


def _gizle(s: str) -> str:
    """İkinci kilit: anahtarlar ve kullanıcının adresi hiçbir ekranda yazmaz, yine de geçerse örtülür. Ev klasörünün yolu kullanıcının adını taşır."""
    for v in (settings.get("evds_key"), settings.get("sec_ad"), settings.load("lan.key")):
        if isinstance(v, str) and len(v) > 3:
            s = s.replace(v, "•••")
    h = str(Path.home())
    return s.replace(h, "~") if len(h) > 3 else s


def geldi(kim: str, ad: str, a: dict) -> None:
    ne = next((str(a[k]) for k in ("command", "symbol", "query", "criteria", "series", "country", "search", "topic") if a.get(k)), "")
    SON.update(n=SON["n"] + 1, at=time.time(), kim=tr.shorten(kim, 30), ne=tr.shorten(ne, 60))


def calistir(ad: str, a: dict, kod: str = "") -> Dict[str, Any]:
    """Aracı çalıştırır. Beklenen hata da yanıttır: model metni okuyup isteğini düzeltebilir. kod: yanıtın dili; boşsa kullanıcınınki"""
    f = ARAC.get(ad)
    if f is None:
        raise UserError(f"Unknown tool: {ad}", 404)
    t = time.time()
    with perdeli(kod if kod in dil.BICIM else ""), req.screen(SURE):
        try:
            s, v = f(a)
            bad = False
        except UserError as e:
            s, v, bad = metin(_cumle(dil.t(str(e)), dil.t(e.hint) if e.hint else "")), None, True
        except FetchError as e:
            s, v, bad = f"The data source did not answer: {dil.t(e.message())} Try again in a minute.", None, True
    if v is not None:
        ham = json.dumps(v, ensure_ascii=False)
        v = v if _gizle(ham) == ham else json.loads(_gizle(ham))
    return {"text": _gizle(s), "data": v, "error": bad, "ms": round((time.time() - t) * 1000)}

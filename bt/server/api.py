"""Arayüzün kullandığı uçlar."""
from __future__ import annotations

import json
import re
from typing import Dict

from .. import VERSION, dil, fn, yz
from ..core import ad, bus, cal, health, paths, settings, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..core.jobs import scheduler
from ..fn import _karsila, _kaynaksec, _komut, ayar
from ..model import bars, durum, ev, expr, inst, market, pf, quotes
from .http import get, post, Raw
from . import disa


@get("ping")
def ping(p):
    return {"app": "bt", "v": VERSION, "data": paths.ident()}


def _ws(w):
    """Kayıtlı sekmeler olduğu gibi gider: içindeki seçim ve ölçütler çevrilirse bozulur. Yalnız programın koyduğu sekme adı ("Piyasa") seçili dile döner."""
    d = dil.yukle(dil.secili())
    return dil.HamSoz(w, tabs=[dict(t, n=d.ad(t["n"])) if isinstance(t.get("n"), str) else t for t in w["tabs"]]) if d and w and w.get("tabs") else w


@get("boot")
def boot(p):
    """Sayfa açılışında gereken her şey tek istekte."""
    return {"v": VERSION, "ad": ad.AD, "fns": fn.catalog(), "settings": ayar.view(), "ws": _ws(settings.workspace(settings.load("ui.ws"))), "kinds": inst.KINDS, "status": status(p), "tur": [{"ad": a, "s": s, "cmd": k} for a, s, k in _karsila.tur()],
            "fiyat": _kaynaksec.fiyat_siteleri()}


@get("ayar")
def get_ayar(p):
    """Kişisel ayarlar; başka pencerede değişince arayüz bunu yeniden okur."""
    return ayar.view()


@get("status")
def status(p):
    n = cal.now()
    js = scheduler.status()
    run = [{"name": j["name"], "title": j["title"], "p": j["progress"], "note": j["note"]} for j in js if j["running"]]
    bad = [r["src"] for r in mdb.rows("SELECT src FROM health WHERE fails>=3") if not health.closed(r["src"])]
    return {"now": n.timestamp(), **ev.seans(),
            "jobs": run, "bad": bad, "unseen": udb.val("SELECT COUNT(*) FROM alert_log WHERE seen=0", default=0), "eod": mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'"),
            "ready": bool(mdb.val("SELECT 1 FROM snap LIMIT 1")), "notice": [x for x in (mdb.recovered, udb.recovered, durum.saat_yanlis()) if x], "isik": durum.ozet()}


@get("fn/*")
def run_fn(code: str, p: Dict[str, str]):
    return fn.run(code, p)


@get("search")
def search(p):
    q = (p.get("q") or "").strip()
    kinds = tuple(k for k in (p.get("k") or "").split(",") if k in inst.KINDS) or None
    return {"q": q, "items": inst.search(q, min(30, int(p.get("n") or 12)), kinds) if q else []}


@get("komut")
def komut(p):
    """Komut satırı. t: yazılan, s: paneldeki sembol. Yanıt açılacak ekran ya da neden açılamadığı; ara=1 ile yazarken çıkan öneriler."""
    t, s = p.get("t") or "", p.get("s") or ""
    return _komut.suggest(t, s) if p.get("ara") else _komut.solve(t, s)


@get("quotes")
def get_quotes(p):
    s = [x for x in (p.get("s") or "").split(",") if x][:200]
    return {"q": [dict({k: q.get(k) for k in ("sym", "code", "name", "px", "chg", "pct", "dec", "status", "ts", "ccy")}, dis=quotes.off_hours(q)) for q in quotes.many(s)]}


@get("hist")
def get_hist(p):
    """Günlük geçmiş: s sembol ya da ifade; start, end 20240101; freq D W M Q Y; adj none split all; ccy USD EUR ALTIN REEL"""
    s = (p.get("s") or "").strip()
    if not s:
        raise UserError("s parametresi gerekli", hint="Örnek: /api/hist?s=THYAO&start=20240101")
    try:
        a, b = int(p.get("start") or 0), int(p.get("end") or 99999999)
    except ValueError:
        raise UserError("start ve end 20240101 biçiminde olmalı")
    freq, adj, ccy = tr.upper(p.get("freq") or "D"), p.get("adj") or "split", tr.upper(p.get("ccy") or "")
    if freq not in "DWMQY" or adj not in ("none", "split", "all") or ccy not in ("", "TRY", "TL", "USD", "EUR", "ALTIN", "REEL"):
        raise UserError("freq, adj ya da ccy değeri tanınmıyor", hint="freq: D W M Q Y · adj: none split all · ccy: USD EUR ALTIN REEL")
    sym = s if expr.is_expr(s) else inst.resolve(s)["sym"]
    return dict(bars.hist(sym, a, b, freq, adj, ccy), sym=sym, freq=freq, adj=adj, ccy=ccy)


def _sec(p: Dict[str, str], *ks: str) -> str:
    """Adreste Türkçe ya da İngilizce yazılabilen seçenek"""
    return next((p[k].strip() for k in ks if (p.get(k) or "").strip()), "")


@get("csv")
def get_csv(p):
    """Ekranın bir tablosu, hesap tablosunun ve programların okuyacağı biçimde. t: komut satırına yazılan (AAPL HP 5Y); tablo: ekrandaki sırası ya da başlığından bir parça, "liste" olanları sayar.
    s ve alan: sembollerin tek tek değerleri (s=AAPL,MSFT alan=px,fk); ikisi de tekse yanıt yalnız o değerdir. ondalik: "," ya da "."; ayrac; dil; bicim=json.
    İngilizce adlar da olur: cmd table symbol field decimal sep lang format"""
    js = tr.fold(_sec(p, "bicim", "format")) == "json"
    try:
        v, ad = _tablo(p, js)
        return v if js else Raw(v, "text/csv; charset=utf-8" if ad else "text/plain; charset=utf-8", ad, acik=True)
    except (UserError, FetchError) as e:
        if js:
            raise
        k = _sec(p, "dil", "lang")          # hesap tablosu hata metnini göstermez ama adresi tarayıcıda açan okur
        s = [e.message(), ""] if isinstance(e, FetchError) else [str(e), e.hint]
        return Raw("\n".join(disa.yazi(dil.t(x, k if k in dil.BICIM else "")) for x in s if x).encode("utf-8"), "text/plain; charset=utf-8", kod=502 if isinstance(e, FetchError) else e.status)


def _tablo(p: Dict[str, str], js: bool):
    kod, ond, ayr = _sec(p, "dil", "lang"), _sec(p, "ondalik", "decimal") or ".", _sec(p, "ayrac", "sep")
    if kod and kod not in dil.BICIM:
        raise UserError(f"“{kod}” diye bir dil yok", hint=" ".join(dil.diller()))
    ayr = {"tab": "\t", "sekme": "\t", "virgul": ",", "comma": ",", "noktalivirgul": ";", "semicolon": ";"}.get(tr.fold(ayr), ayr)
    ond = {"virgul": ",", "comma": ",", "nokta": ".", "dot": ".", "point": "."}.get(tr.fold(ond), ond)
    if ond not in (",", ".") or ayr not in ("", ",", ";", "\t", "|") or ayr == ond:
        raise UserError("ondalik ya da ayrac değeri tanınmıyor", hint="ondalik: , ya da . · ayrac: ; , | tab. İkisi aynı olamaz.")
    t, alan = _sec(p, "t", "cmd", "command"), _sec(p, "alan", "field", "fields")
    if alan:
        x = disa.degerler(_sec(p, "s", "symbol", "symbols") or t, alan, kod)
        if js:
            return dil.HamSoz({"table": disa.nesne(x)}), ""
        if len(x.rows) == 1 and len(x.cols) == 2:
            return disa.csv_hucre(disa.duz(x.rows[0][1]), ond, "\0").encode("utf-8"), ""
        return disa.csv(x, ond, ayr), disa.dosya("degerler")
    if not t:
        raise UserError("t parametresi gerekli: komut satırına yazdığın komut", hint="Örnek: /api/csv?t=AAPL HP 5Y")
    out = dil.out(disa.calistir(t), kod)
    ts, k = disa.tablolar(out, kod), _sec(p, "tablo", "table")
    if tr.fold(k) in ("liste", "list"):
        x = disa.dizin(ts, kod)
        return (dil.HamSoz({"tables": disa.liste(ts)}), "") if js else (disa.csv(x, ond, ayr), disa.dosya(t))
    x = disa.sec(ts, k)
    if js:
        return dil.HamSoz({"command": out["komut"], "title": out["title"], "sub": out["sub"], "symbol": out.get("sym"), "table": disa.nesne(x), "tables": disa.liste(ts), "sources": out["src"], "warnings": out["warn"]}), ""
    return disa.csv(x, ond, ayr), disa.dosya(t, x.n if k else "")


@get("arac_son")
def arac_son(p):
    return dil.HamSoz(yz.SON)


@get("arac/*")
def run_arac(ad: str, p):
    """Yapay zekâ aracı; bt/mcp.py iletir, istemci/terminal.py de kullanır. a: girdiler, JSON; dil; kim: bağlanan programın adı. Kişisel kayıtların kapısı bu çağrının içindedir (bt/arac.py)."""
    try:
        a = json.loads(p.get("a") or "{}")
        if not isinstance(a, dict):
            raise ValueError
    except ValueError:
        raise UserError("a parametresi JSON nesnesi olmalı")
    if p.get("kim"):
        yz.geldi(p["kim"], ad, a)
    return dil.HamSoz(yz.calistir(ad, a, _sec(p, "dil", "lang")))


@get("snap")
def get_snap(p):
    """Bütün hisselerin göstergeleri; alanların anlamı FLDS ekranında."""
    d, x = market.snap(True)
    return {"d": d, "rows": x}


@get("ribbon")
def ribbon(p):
    s = ayar.ribbon()
    pf.live(s)
    q = get_quotes({"s": ",".join(s)})
    for x in q["q"]:
        x["kisa"] = ev.kisa(x["name"] or "")
    return q


# Kişisel kaydı değiştiren işlemler: öteki pencerede açık not defteri, işlem listesi, portföy de hemen tazelenir
_KAYIT = re.compile(r"(watch|note|screen|btst|pf|seri)_|tx_(save|commit|undo|del)$|alert_(new|on|del|seen)$")


@post("do/*")
def do(name: str, body: dict):
    f = fn.ACTIONS.get(name)
    if not f:
        raise UserError(f"Bilinmeyen işlem: {name}", 404)
    r = f(body)
    if _KAYIT.match(name):
        bus.publish("user", {"action": name})
    return r if isinstance(r, dict) else {"ok": True, "result": r}


@post("ws")
def save_ws(b):
    """Ekran düzeni. Tarayıcıda da tutulur; burada durması başka tarayıcıda da aynı düzenle açılmasını sağlar."""
    if len(str(b)) > 60000:
        raise UserError("Düzen çok büyük")
    settings.put("ui.ws", b.get("ws"))
    return {"ok": True}

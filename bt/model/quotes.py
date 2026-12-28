"""Tek fiyat servisi. Ekrandaki her fiyat ve günlük değişim buradan gelir; aynı hisse her yerde aynı sayıdır.

Kural: resmi gün sonu varsa o esas, gün içinde gecikmeli kotasyon. Temettü ya da bölünme gününde
baz fiyat düzeltilir, yoksa hisse %60 düşmüş görünür.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from typing import Dict, Iterable, List, Optional

from ..core import bus, cal, errors, health, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.log import log
from ..sources import cnbc, crypto, isy, yahoo
from . import bars, borsa, ca, expr, inst, uzun, vade

STATUS = {"live": "canlı", "delayed": "gecikmeli", "eod": "gün sonu", "stale": "eski", "derived": "hesaplandı"}
DURGUN = 6 * 3600                # sn; borsası olmayan döviz, emtia ve faiz bu kadar kıpırdamadıysa piyasası kapalıdır: son fiyat kapanıştır
FAIZ_SAPMA = 0.5                 # puan; kaynağın önceki kapanışı depodakinden bundan çok uzaksa bozuktur
_run = threading.Lock()


# --- yazma ------------------------------------------------------------------------------------
def _put(rows: List[tuple]) -> None:
    mdb.many("INSERT OR REPLACE INTO quotes(sym,px,prev,o,h,l,vol,val,bid,ask,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def fetch_bist(codes: Iterable[str]) -> int:
    """Pay ve endeks kotasyonları, 20'lik partiler."""
    codes = list(dict.fromkeys(codes))
    n, now = 0, time.time()
    for i in range(0, len(codes), isy.BATCH):
        part = codes[i:i + isy.BATCH]
        out = []
        for q in isy.quotes(part):
            kind = "IDX" if q["code"].startswith("X") and inst.get("IDX:" + q["code"]) else "EQ"
            ex = {k: q[k] for k in ("limit_up", "limit_down", "tick", "capital", "free_shares", "y_high", "y_low", "week_close", "month_close", "year_close", "auction_px", "auction_qty") if q.get(k)}
            out.append((f"{kind}:{q['code']}", q["px"], q["prev"], q["o"], q["h"], q["l"], q["vol"], q["val"], q["bid"], q["ask"], q["ts"], now, "İş Yatırım", 15, json.dumps(ex)))
        _put(out)
        n += len(out)
    return n


def fetch_world(rows: Optional[List[dict]] = None) -> int:
    """Dünya kotasyonları: CNBC, orada olmayanlar Yahoo."""
    from . import yurtdisi
    rows = rows if rows is not None else inst.world(*inst.WORLD)
    by: Dict[str, List[str]] = {}
    for r in rows:
        s = bars.source(r)
        if s and s[0] != "=" and not s.startswith("bin:"):
            by.setdefault(s, []).append(r["sym"])
    yh = {k[3:]: by.pop(k) for k in list(by) if k.startswith("yh:")}
    abroad = {r["sym"]: r for r in rows if r["kind"] in inst.FOREIGN}
    ks, n, now = list(by), 0, time.time()
    fs = [s for k in ks if k.startswith("@") for s in by[k]]
    exp = {k: v for k, v in mdb.tuples(f"SELECT sym,json_extract(extra,'$.expiry') FROM quotes WHERE sym IN ({','.join('?' * len(fs))})", *fs) if v} if fs else {}
    got = set()
    for i in range(0, len(ks), 50):
        out, ends = [], []
        for q in cnbc.quotes(ks[i:i + 50]):
            own = next((abroad[s] for s in by.get(q["cs"], ()) if s in abroad), None)
            if own and not yurtdisi.fits(own, q):         # başka borsadaki başka kâğıt: Yahoo'dan sorulur
                continue
            if own:
                yurtdisi.sane(own, q)
            ex = {k: q[k] for k in ("y_high", "y_low", "expiry", "oi", "settle", "coupon", "maturity", "bond_px", "mcap", "pe", "fpe", "eps", "feps", "beta", "div", "dy", "rev", "roe", "margin",
                                    "gross", "de", "psr", "pb", "ev", "shares", "ebitda", "avg_vol", "ext", "exch", "state", "ld", *yurtdisi.OLAY) if q.get(k) is not None}
            fut = q["cs"].startswith("@")
            got.add(q["cs"])
            for sym in by.get(q["cs"], ()):
                ts = q["ts"]
                if ts and ts > now + 60:          # kaynağın saat dilimi bazen kayıyor
                    ts = now
                out.append((sym, q["px"], q["prev"], q["o"], q["h"], q["l"], q["vol"] or None, (q["vol"] or 0) * q["px"] or None if own else None, None, None, ts or now, now, "CNBC", q["delay"],
                            json.dumps(ex, ensure_ascii=False)))
                ends.append(dict(q, sym=sym, ts=ts, fut=fut))
                if fut:
                    vade.learn(sym, exp.get(sym), q["expiry"], q["ld"], q["prev"])
        _put(out)
        vade.fill(ends, now)
        n += len(out)
    for r in rows:                             # CNBC'nin tanımadığı yabancı hisse
        b = borsa.of(r) if r["kind"] in inst.FOREIGN and not r["meta"].get("src") and bars.source(r) in by and bars.source(r) not in got else None
        if b:
            y = yurtdisi.symbols(b, r["code"])[1]
            if y:
                yh.setdefault(y, []).append(r["sym"])
    return n + (fetch_yahoo(yh) if yh else 0)


def fetch_yahoo(by: Dict[str, List[str]]) -> int:
    """{Yahoo kodu: [semboller]}. Az sayıda kodda günün aralığı ve hacmi de gelir; çok sayıda kodda yalnız son iki kapanış. Kaynağın tanımadığı kod ötekileri durdurmaz."""
    from . import yurtdisi
    out, ends, now = [], [], time.time()
    stored = lambda s: (mdb.tuples("SELECT px,extra,o,h,l,vol,val FROM quotes WHERE sym=?", s) or [None])[0]

    def kept(was: Optional[tuple], px: float, d: int) -> tuple:
        """Toplu yanıtta yalnız fiyat vardır. Gün ve fiyat eldekiyle aynıysa seans bitmiştir: o günün yazılmış aralığı ve hacmi (yurtdisi.volumes) durur."""
        return was[2:] if was and vade.same(was[0] or 0, px) and json.loads(was[1] or "{}").get("ld") == d else (None,) * 5
    if len(by) <= 3:
        for y, syms in by.items():
            try:
                v = yahoo.chart(y, "5d")
            except FetchError as e:
                if e.kind != errors.NOTFOUND or len(by) == 1:
                    raise
                continue
            m, xs = v["meta"], v["bars"]
            if not m["px"] or not m["ts"]:
                continue
            day = lambda t: tr.ymd(dt.datetime.fromtimestamp(t + m["off"], dt.timezone.utc))
            ld = day(m["ts"])
            x = xs[-1] if xs and day(xs[-1]["t"]) == ld else {}
            old = [z["c"] for z in xs if day(z["t"]) < ld] or [yahoo.chart(y, "1d")["meta"]["prev"]]                 # geçmişi olmayan endekslerde (WIG20, TASI) dünkü kapanış ayrıca sorulur
            for s in syms:
                ex, vol = yurtdisi.carry(stored(s), m["px"], ld), x.get("v") or m["vol"] or None
                ex.update({k: m[k] for k in ("y_high", "y_low") if m[k]})
                val = vol * m["px"] if vol and s.split(":")[0] in inst.FOREIGN else None
                out.append((s, m["px"], old[-1], x.get("o"), x.get("h"), x.get("l"), vol, val, None, None, m["ts"], now, "Yahoo", 15, json.dumps(ex, ensure_ascii=False)))
    else:
        ys = list(by)
        for i in range(0, len(ys), yahoo.BATCH):
            try:
                got = yahoo.spark(ys[i:i + yahoo.BATCH], "5d")
            except FetchError as e:
                if e.kind != errors.NOTFOUND:
                    raise
                continue
            one = [y for y, v in got.items() if len(v["c"]) < 2]
            day1 = yahoo.spark(one, "1d") if one else {}
            for y, v in got.items():
                v["c"][:0] = [day1[y]["prev"]] if y in day1 and day1[y]["prev"] else []
                for s in by.get(y, ()):
                    r = inst.get(s) or {}
                    b = borsa.of(r)
                    k = yurtdisi.unit(r, b, v["c"][-1]) if b else 1
                    d = borsa.day_of(b, v["t"][-1]) if b else _day(v["t"][-1])
                    px = yurtdisi.tidy(v["c"][-1] / k)
                    was = stored(s)
                    out.append((s, px, yurtdisi.tidy(v["c"][-2] / k) if len(v["c"]) > 1 else None, *kept(was, px, d), None, None, v["t"][-1], now, "Yahoo", 15, json.dumps(yurtdisi.carry(was, px, d))))
    _put(out)
    for x in out:
        ends.append({"sym": x[0], "px": x[1], "prev": x[2], "o": x[3], "h": x[4], "l": x[5], "vol": x[6], "ts": x[10], "ld": json.loads(x[14])["ld"], "fut": False})
    vade.fill(ends, now)
    return len(out)


def fetch_crypto() -> int:
    rs = {r["meta"]["src"][4:]: r["sym"] for r in inst.world("CRY") if r["meta"].get("src", "").startswith("bin:")}
    now = time.time()
    out = [(rs[q["pair"]], q["px"], q["prev"], q["o"], q["h"], q["l"], q["vol"], q["val"], q["bid"], q["ask"], q["ts"], now, "Binance", 0, "{}") for q in crypto.tickers(list(rs)) if q["pair"] in rs]
    _put(out)
    return len(out)


def on_demand(sym: str, max_age: float = 60) -> None:
    """Açılan ekranın sembolü bayatsa yeniler. Kaynak 2,5 saniyede yanıt vermezse ekran eldekiyle açılır, fiyat gelince tazelenir.
    Hata ekrana değil, tazelik rozetine yansır."""
    r = inst.get(sym)
    if not r:
        return
    at = mdb.val("SELECT fetched FROM quotes WHERE sym=?", sym, default=0)
    if time.time() - at < max_age:
        return
    key, f = "kot:" + sym, None
    if r["kind"] in ("EQ", "IDX"):
        if cal.state() == "tatil" and at > time.time() - 6 * 3600:
            return
        f = lambda: fetch_bist([r["code"]]) > 0
    elif r["kind"] in inst.WORLD:
        s = bars.source(r)
        if s.startswith("="):
            parts = [q["sym"] for q in map(inst.find, expr.symbols(expr.parse(s[1:]))) if q]
            req.each(lambda x: on_demand(x, max_age), parts, 4)
            return
        if s.startswith("bin:"):
            key, f = "kot:kripto", lambda: fetch_crypto() > 0
        else:
            f = lambda: fetch_world([r]) > 0
    if f is None:
        return
    try:
        req.run(key, f, wait=2.5, again=30)
    except FetchError as e:
        log.info("Kotasyon yenilenemedi %s: %s", sym, e)


# --- okuma ------------------------------------------------------------------------------------------
def _day(ts: float) -> int:
    return tr.ymd(dt.datetime.fromtimestamp(ts, cal.TZ))


def _q(r: dict) -> Optional[dict]:
    q = mdb.row("SELECT * FROM quotes WHERE sym=?", r["sym"])
    if q:
        q["extra"] = json.loads(q["extra"] or "{}")
    return q


def off_hours(q: dict, now: Optional[dt.datetime] = None) -> Optional[dict]:
    """Seans dışındaki son fiyat, son kapanışa göre değişimiyle: {px, chg, pct, ts, k: pre | post}. Yalnız ABD kâğıtlarında vardır; seans açıkken, fiyat
    kapanıştan eskiyse ve dört günden uzun süre yenilenmediyse yoktur."""
    e, now = (q.get("extra") or {}).get("ext") or {}, now or cal.now()
    if q.get("kind") not in inst.FOREIGN or not e.get("px") or not q.get("px") or (e.get("ts") or 0) <= (q.get("ts") or 0) or not 0 <= now.timestamp() - e["ts"] + 120 < 4 * 86400:
        return None
    b = borsa.of(inst.get(q["sym"]))
    if b is None or b.id not in borsa.UZUN:
        return None
    t = borsa.local(b, tr.an(e["ts"], borsa.UTC))
    ss = borsa.sessions(b, t.date())
    if not ss or borsa.state(b, now)[0] == borsa.ACIK and e.get("type") != "POST_MKT":          # yarım günde takvim seansı açık sanır; kaynak "kapanış sonrası" diyorsa kapanmıştır
        return None
    return {"px": e["px"], "chg": e["px"] - q["px"], "pct": (e["px"] / q["px"] - 1) * 100, "ts": e["ts"], "k": borsa.ONCESI if t < ss[0][0] else borsa.SONRASI}


def _pack(r: dict, px, prev, **kw) -> dict:
    out = {"sym": r["sym"], "code": r["code"], "name": r["name"], "kind": r["kind"], "ccy": r["ccy"], "dec": inst.decimals(r), "px": px, "prev": prev, "chg": None, "pct": None}
    out.update({k: kw.get(k) for k in ("o", "h", "l", "vol", "val", "bid", "ask", "ts", "d", "status", "src", "delay", "note")})
    out["extra"] = kw.get("extra") or {}
    if px is not None and prev:
        out["chg"] = px - prev
        out["pct"] = None if r["kind"] == "RT" else (px / prev - 1) * 100
    return out


def _bulten() -> int:
    return mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'", default=0) or 0


def _equity(r: dict, bar, q: Optional[dict], top: int = 0) -> dict:
    """bar: (d, o, h, l, c, v, val, prev) son resmi gün. top: eldeki en yeni bültenin günü"""
    last = cal.last_expected_eod()
    if q and q["ts"] and q["px"]:
        d = _day(q["ts"])
        if not bar or d > bar[0]:
            base = q["prev"]
            if bar and bar[0] == cal.prev_trading_day(d):
                base = bar[4] * (ca.day_factor(r["code"], d) if r["kind"] == "EQ" else 1)
            live = d == cal.today() and cal.state() in ("acik", "kapandi")
            return _pack(r, q["px"], base, o=q["o"], h=q["h"], l=q["l"], vol=q["vol"], val=q["val"], bid=q["bid"], ask=q["ask"], ts=q["ts"], d=d, status="delayed" if live or d >= last else "stale",
                         src=q["src"], delay=q["delay"], extra=q["extra"])
    if bar:
        prev = bar[7]
        if prev and r["kind"] == "EQ":
            prev *= ca.day_factor(r["code"], bar[0])
        s, e = cal.session(bar[0])
        if not prev and q and q["ts"] and _day(q["ts"]) == bar[0]:
            prev = q["prev"]
        ts = dt.datetime.combine(tr.to_date(bar[0]), e, cal.TZ).timestamp()
        same = q and q["ts"] and _day(q["ts"]) == bar[0]
        gone = r["kind"] == "EQ" and bar[0] < min(last, top or last)       # sonraki bültenler elde ama hisse onlarda yok; bülten daha inmediyse eksik olan hisse değil veridir
        if gone:                                                 # aylar önceki son değişim bugünün değişimi gibi görünmesin
            prev = None
        return _pack(r, bar[4], prev, o=bar[1] or (q["o"] if same else None), h=bar[2] or (q["h"] if same else None), l=bar[3] or (q["l"] if same else None), vol=bar[5] or (q["vol"] if same else None),
                     val=bar[6] or (q["val"] if same else None), ts=ts, d=bar[0], status="eod" if bar[0] >= last else "stale", src="Borsa İstanbul", delay=0, extra=q["extra"] if q else {},
                     note="O günden sonra işlem görmedi" if gone else "Daha yeni bülten inmedi" if r["kind"] == "EQ" and bar[0] < last else "")
    return _pack(r, None, None, status="stale", src="", note="Fiyat yok")


def newer(q: dict, last: int) -> bool:
    """Kotasyon saklanan serinin son gününden (last) yeni mi? Yeniyse her ekranda serinin son noktası odur. Kaynağı bir süredir yenilenmemiş ("eski") olsa da:
    başlıkta yazan ve listelerdeki getirilere giren fiyat aynı fiyattır."""
    return bool(q["px"] and q["d"] and q["d"] > last)


def _bars_last(ids: Dict[int, str]) -> Dict[int, tuple]:
    """Enstrüman başına son gün ve önceki kapanış."""
    if not ids:
        return {}
    out = {}
    if len(ids) > 60:
        d = mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'", default=0)
        for x in mdb.tuples("SELECT b.inst,b.d,b.o,b.h,b.l,b.c,b.v,b.val,t.prev FROM bars b LEFT JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.d=?", d):
            out[x[0]] = x[1:]
    for i in ids:
        if i in out and out[i][7] is not None:
            continue
        x = mdb.tuples("SELECT b.d,b.o,b.h,b.l,b.c,b.v,b.val,t.prev FROM bars b LEFT JOIN bist t ON t.inst=b.inst AND t.d=b.d WHERE b.inst=? ORDER BY b.d DESC LIMIT 2", i)
        if x:
            a = list(x[0])
            if a[7] is None and len(x) > 1:
                a[7] = x[1][4]
            out[i] = tuple(a)
    return out


def _before(r: dict, q: dict) -> Optional[float]:
    """Dünya kotasyonunda önceki kapanış. TL kurlarında hep depodan alınır: kaynağınki gece yarısı ince piyasadan gelebiliyor.
    Faizde kaynağınki depodakinden FAIZ_SAPMA'dan çok ayrılıyorsa (TR 2 yıl: 36,78'e karşı 38,33) depodaki geçerlidir; önceki iş günü depoda yoksa boş kalır."""
    ld, prev = q["extra"].get("ld") or (_day(q["ts"]) if q["ts"] else None), q["prev"]
    if r["kind"] in inst.FOREIGN and ld and (not q["prev"] or vade.same(q["px"], q["prev"])):
        from . import yurtdisi
        x = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", r["id"], ld)
        return x[0][1] if x and (tr.to_date(ld) - tr.to_date(x[0][0])).days <= 5 else yurtdisi.before(r["id"], ld) or q["prev"]
    if prev is None and ld and r["kind"] != "RT":                  # kaynak önceki kapanışı vermiyorsa eldeki son kapanış
        x = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", r["id"], ld)
        return x[0][1] if x and (tr.to_date(ld) - tr.to_date(x[0][0])).days <= 5 else None
    if q["src"] != "CNBC" or not ld or (r["meta"].get("src") or "=").startswith(("=", "@")):
        return prev
    tl, rt = r["sym"] in uzun.TL, r["kind"] == "RT"
    own = prev and (not vade.same(q["px"], prev) or r["kind"] != "W" and time.time() - (q["ts"] or 0) < vade.QUIET)      # endeks tam önceki kapanışındaysa daha açılmamıştır
    if own and not tl and not rt:
        return prev
    xs = mdb.tuples("SELECT d,c,src FROM bars WHERE inst=? AND d<=? ORDER BY d DESC LIMIT 6", r["id"], ld)
    p = vade.before(q["px"], ld, xs)
    if own and rt:
        k = p or next((c for d, c, _ in xs if d < ld and c), None)
        return prev if k is None or abs(prev - k) <= FAIZ_SAPMA else p
    return p if p or not tl else prev


def _dayless(b: borsa.Borsa, d: Optional[int], got: float) -> bool:
    """Seans saati, ama açılıştan yarım saat sonra alınmış fiyat hâlâ önceki günün: o gün işlem yok. Tatilleri program bilmez, buradan anlar."""
    day = borsa.local(b).date()
    ss = borsa.sessions(b, day)
    return bool(d and d < tr.ymd(day) and ss and got >= ss[0][0].timestamp() + 1800 and borsa.state(b)[0] in (borsa.ACIK, borsa.ARA))


def idle(b: borsa.Borsa) -> bool:
    """Saate göre açık olan borsada bugünün fiyatı yok mu; ana endeksinden anlaşılır."""
    r = inst.find(b.idx) if b.idx and b.id != "TR" and borsa.state(b)[0] in (borsa.ACIK, borsa.ARA) else None
    q = _q(r) if r else None
    return bool(q) and _dayless(b, q["extra"].get("ld") or (_day(q["ts"]) if q["ts"] else None), q["fetched"] or 0)


def _shut(r: dict, q: dict, d: Optional[int], old: bool) -> bool:
    """Fiyat biten seansın kapanışı mı: kapanıştan sonra alınmıştır ve yeni seansa kadar geçerlidir."""
    got, b = q["fetched"] or 0, borsa.of(r) or borsa.of_index(r)
    if not b:                                                     # döviz, emtia ve faiz cuma New York 17.00'den pazar 17.00'ye kapalıdır
        cuma = cnbc.fx_last(time.time())
        return r["kind"] != "CRY" and cuma < time.time() and got >= cuma
    st = borsa.state(b)[0]
    if st in (borsa.ACIK, borsa.ARA) and d and d >= tr.ymd(borsa.local(b).date()):              # süren seansın içinden bir fiyat, gün sonu değil
        return False
    return _dayless(b, d, got) or (old or st != borsa.ACIK) and got >= borsa.last_close(b, late=0).timestamp() + 900


def _world(r: dict, q: Optional[dict]) -> dict:
    if q and q["px"] is not None:
        now = time.time()
        old, idle = now - (q["fetched"] or 0) > 3600, q["ts"] and now - q["ts"] > 4 * 86400
        d = q["extra"].get("ld") or (_day(q["ts"]) if q["ts"] else None)
        if _shut(r, q, d, old):
            late = q["ts"] and now - q["ts"] > 12 * 86400
            return _pack(r, q["px"], None if late else _before(r, q), o=q["o"], h=q["h"], l=q["l"], vol=q["vol"], val=q["val"], ts=q["ts"], d=d, status="stale" if late else "eod",
                         src=q["src"], delay=0, extra=q["extra"], note="O günden sonra işlem görmedi" if late else "")
        durgun = q["ts"] and now - q["ts"] > DURGUN and not (borsa.of(r) or borsa.of_index(r))
        return _pack(r, q["px"], _before(r, q), o=q["o"], h=q["h"], l=q["l"], vol=q["vol"], val=q["val"], bid=q["bid"], ask=q["ask"], ts=q["ts"], d=d,
                     status="stale" if old or idle else "eod" if durgun else "delayed" if q["delay"] else "live", src=q["src"], delay=q["delay"], extra=q["extra"], note="Kaynak yenilenmedi" if old else "")
    i = r["id"]
    x = mdb.tuples("SELECT d,o,h,l,c,v,val FROM bars WHERE inst=? ORDER BY d DESC LIMIT 2", i)
    if x:
        a = x[0]
        return _pack(r, a[4], x[1][4] if len(x) > 1 else None, o=a[1], h=a[2], l=a[3], vol=a[5], val=a[6], d=a[0], status="stale", src="geçmiş", delay=0)
    return _pack(r, None, None, status="stale", src="", note="Fiyat yok")


def _at(sym: str, d: int) -> Optional[float]:
    """Sembolün d günündeki kapanışı, yalnız depodan; hesaplanan sembolde bacaklarından."""
    r = inst.find(sym)
    src = (r["meta"].get("src") or "") if r else ""
    if src.startswith("="):
        return expr.value(expr.parse(src[1:]), lambda n: _at(n, d))
    return mdb.val("SELECT c FROM bars WHERE inst=? AND d BETWEEN ? AND ? AND c IS NOT NULL ORDER BY d DESC LIMIT 1", r["id"], tr.ymd(tr.to_date(d) - dt.timedelta(days=12)), d) if r else None


def _derived(r: dict, src: str, seen: tuple = ()) -> dict:
    t = expr.parse(src)
    qs = {}
    for n in expr.symbols(t):
        x = inst.find(n)
        if x is None or x["sym"] in seen:
            raise UserError(f"“{n}” bulunamadı", 404)
        qs[n] = get(x["sym"], seen + (r["sym"],))
    if not qs:
        raise UserError(f"“{src}” içinde sembol yok")
    ev = max((q["d"] for q in qs.values() if q["kind"] in ("EQ", "ETF", "IDX") and q["d"]), default=None)
    for n, q in list(qs.items()) if ev else ():        # borsa kapandıktan sonra kur yeni güne geçer; öteki bacaklar borsanın son gününden ve önceki seansından okunur
        if q["d"] and q["d"] != ev and q["kind"] not in ("EQ", "ETF", "IDX"):
            son = q["px"] if q["d"] < ev else q["prev"] if q["prev"] and vade.step(q["d"], -1) == ev else _at(q["sym"], ev) or q["px"]
            qs[n] = dict(q, d=min(q["d"], ev), px=son, prev=_at(q["sym"], cal.prev_trading_day(ev)) or q["prev"])
    g = lambda k: expr.value(t, lambda n: qs[n][k])
    ts = [q["ts"] for q in qs.values() if q["ts"]]
    order = {"stale": 0, "eod": 1, "delayed": 2, "derived": 3, "live": 4}
    worst = min((q["status"] or "stale" for q in qs.values()), key=lambda s: order.get(s, 0))
    return _pack(r, g("px"), g("prev"), ts=min(ts) if ts else None, d=min((q["d"] for q in qs.values() if q["d"]), default=None), status=worst, src=" + ".join(dict.fromkeys(q["src"] for q in qs.values() if q["src"])),
                 delay=max((q["delay"] or 0 for q in qs.values()), default=0), note="Hesaplandı: " + src)


def _other(r: dict) -> dict:
    """Fon, vadeli, seri: geçmişin son iki değeri."""
    h = bars.hist(r["sym"], 0, fresh=False) if r["kind"] != "MAC" else bars.hist(r["sym"])
    if not h["d"]:
        return _pack(r, None, None, status="stale", src="", note="Fiyat yok")
    n = len(h["d"])
    return _pack(r, h["c"][-1], h["c"][-2] if n > 1 else None, o=h["o"][-1], h=h["h"][-1], l=h["l"][-1], vol=h["v"][-1], val=h["val"][-1], d=h["d"][-1], status="eod",
                 src={"FON": "TEFAS", "FUT": "Borsa İstanbul", "OPT": "Borsa İstanbul"}.get(r["kind"], ""), delay=0)


def get(sym: str, _seen: tuple = ()) -> dict:
    if expr.is_expr(sym):
        return _derived({"sym": sym, "code": sym, "name": "", "kind": "X", "ccy": "", "meta": {"dec": 4}}, sym, _seen)
    r = inst.find(sym)
    if r is None:
        raise UserError(f"“{sym}” bulunamadı", 404)
    src = r["meta"].get("src") or ""
    if src.startswith("=") and r["kind"] != "MAC":
        return _derived(r, src[1:], _seen)
    if r["kind"] in ("EQ", "IDX", "ETF"):
        return _equity(r, _bars_last({r["id"]: sym}).get(r["id"]), _q(r), _bulten())
    if r["kind"] in inst.WORLD:
        return _world(r, _q(r))
    return _other(r)


def many(syms: Iterable[str]) -> List[dict]:
    """Toplu okuma; bulunamayan sembol hata satırı olarak döner."""
    out, rs = [], []
    for s in syms:
        rs.append((s, None if expr.is_expr(s) else inst.find(s)))
    eq = {r["id"]: s for s, r in rs if r and r["kind"] in ("EQ", "IDX", "ETF")}
    lb, top = _bars_last(eq), _bulten()
    qs: Dict[str, dict] = {}
    if len(rs) > 30:
        ss = [r["sym"] for _, r in rs if r]
        for i in range(0, len(ss), 500):
            for q in mdb.rows(f"SELECT * FROM quotes WHERE sym IN ({','.join('?' * len(ss[i:i + 500]))})", *ss[i:i + 500]):
                q["extra"] = json.loads(q["extra"] or "{}")
                qs[q["sym"]] = q
    for s, r in rs:
        try:
            if r and r["kind"] in ("EQ", "IDX", "ETF"):
                out.append(_equity(r, lb.get(r["id"]), qs.get(r["sym"]) if qs else _q(r), top))
            elif r and r["kind"] in inst.WORLD and not (r["meta"].get("src") or "").startswith("="):
                out.append(_world(r, qs.get(r["sym"]) if qs else _q(r)))
            else:
                out.append(get(s))
        except (UserError, FetchError) as e:
            out.append({"sym": s, "code": s, "name": "", "kind": "", "px": None, "prev": None, "chg": None, "pct": None, "status": "stale", "src": "", "note": str(e), "extra": {}, "dec": 2, "ts": None, "d": None,
                        "o": None, "h": None, "l": None, "vol": None, "val": None, "bid": None, "ask": None, "delay": 0, "ccy": ""})
    return out


def market() -> Dict[str, dict]:
    """Bütün BIST payları: {kod: kotasyon}. Piyasa yeni güne geçince o gün henüz işlem görmeyen hissenin değişimi ve hacmi boş kalır;
    dünkü değişim bugünün sıralamasına karışmaz."""
    qs = many([r["sym"] for r in inst.equities()])
    ds = sorted((q["d"] for q in qs if q["d"]), reverse=True)
    ref = ds[len(ds) // 5] if ds else 0                          # hisselerin en az beşte birinin ulaştığı gün
    for q in qs:
        if q["d"] and q["d"] < ref:
            q.update(chg=None, pct=None, vol=None, val=None, o=None, h=None, l=None)
    return {q["code"]: q for q in qs}


# --- iş ------------------------------------------------------------------------------------------------
def job_bist(ctx) -> str:
    """Seans içinde bütün piyasa. Kapalıyken son resmi bülten yeterli, kaynak yorulmaz."""
    eq = mdb.col("SELECT code FROM inst WHERE kind='EQ' AND active=1 ORDER BY code")
    if not eq:                                   # yeni kurulum: hisse listesi daha inmedi; sektör ortalamaları ve halka açıklık bu kotasyonlardaki pay sayısına dayanır
        ctx.again(20)
        return "hisse listesi bekleniyor"
    ix = [c for c in mdb.col("SELECT code FROM inst WHERE kind='IDX' AND grp='Endeks' AND active=1")]
    newest = mdb.val("SELECT MAX(ts) FROM quotes WHERE src='İş Yatırım'", default=0)
    if cal.state() not in ("acik",) and newest and _day(newest) >= cal.last_expected_eod() and mdb.val("SELECT COUNT(*) FROM quotes WHERE src='İş Yatırım'") > len(eq) * 0.8:
        return "piyasa kapalı, kotasyon güncel"
    with _run:
        n = 0
        al = ix + eq
        for i in range(0, len(al), isy.BATCH * 5):
            ctx.step(i, len(al))
            n += fetch_bist(al[i:i + isy.BATCH * 5])
    newest = mdb.val("SELECT MAX(ts) FROM quotes WHERE src='İş Yatırım'", default=0)
    health.ok("isy.quote", as_of=dt.datetime.fromtimestamp(newest, cal.TZ).strftime("%Y-%m-%d %H:%M") if newest else None)
    bus.publish("quotes", {"g": "bist"})
    return f"{n} kotasyon"


def job_world(ctx) -> str:
    n = fetch_world()
    bus.publish("quotes", {"g": "dunya"})
    return f"{n} kotasyon"


def job_crypto(ctx) -> str:
    n = fetch_crypto()
    bus.publish("quotes", {"g": "kripto"})
    return f"{n} kotasyon"

"""Fiyat geçmişi. Bütün ekranlar ve hesaplar geçmişi buradan, hist() ile alır."""
from __future__ import annotations

import datetime as dt
import time
from bisect import bisect_left
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import errors, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, Slow, UserError
from ..core.log import log
from ..sources import cnbc, crypto, tefas, yahoo
from . import borsa, ca, expr, inst

SRC = {"thb": 1, "isyadj": 2, "cnbc": 3, "ecb": 4, "fred": 5, "binance": 6, "tefas": 7, "bistidx": 8, "evds": 9, "isyidx": 10, "kot": 12, "tcmb": 13, "ons": 14, "yahoo": 15}
SRC_NAME = {1: "Borsa İstanbul", 2: "İş Yatırım (düzeltilmiş)", 3: "CNBC", 4: "ECB", 5: "FRED", 6: "Binance", 7: "TEFAS", 8: "Borsa İstanbul", 9: "TCMB EVDS", 10: "İş Yatırım", 12: "kotasyon", 13: "CNBC, TCMB kuruyla düzeltilmiş", 14: "PAXG ve Borsa İstanbul, haftalık CNBC kapanışına bağlı", 15: "Yahoo Finance"}
Hist = Dict[str, list]


def _yields(rows: List[tuple]) -> List[tuple]:
    """Kaynak, kaydı olmayan tahvile sıfır (Portekiz 10 yıl, bütün 2012) ya da olmayacak bir sayı (−31,88) yazıyor. Böyle bir değer en yakın gerçek
    komşularının ikisinden de 2 puandan uzaksa boştur; faizin gerçekten sıfıra indiği günler (ABD 1 ay 2020, Japonya) kalır."""
    odd = lambda c: abs(c) < 0.05 or c < -5
    ok = sorted((r[0], r[4]) for r in rows if not odd(r[4]))
    ds = [d for d, _ in ok]

    def gap(r: tuple) -> float:
        i = bisect_left(ds, r[0])
        return min((abs(c - r[4]) for _, c in ok[max(0, i - 1):i + 1]), default=0)
    return [r for r in rows if not odd(r[4]) or gap(r) <= 2]


def put(sym: str, rows: List[tuple], src: str, weekly: bool = False) -> int:
    """rows: (d, o, h, l, c, v, val)"""
    i = inst.iid(sym)
    if i is None:
        raise UserError(f"{sym} kayıtlı değil")
    s = SRC[src]
    rows = [r for r in rows if r[4] is not None and r[4] == r[4] and (r[4] > 0 or sym.startswith("RT:"))]
    rows = _yields(rows) if sym.startswith("RT:") else rows
    if src in ("cnbc", "kot") and not weekly and sym.partition(":")[0] in ("FX", "CMD", "RT"):       # hafta sonu satırı cumanın tekrarı ya da pazar gecesinin ilk dakikaları
        rows = [r for r in rows if tr.to_date(r[0]).weekday() < 5]
    return mdb.many(f"INSERT OR REPLACE INTO {'wbars' if weekly else 'bars'}(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", [(i, *r, s) for r in rows])


def source(r: dict) -> str:
    """Kotasyon ve geçmişin kaynağı: CNBC kodu, "yh:" Yahoo, "bin:" Binance, "=" ifade; istek üzerine getirilmeyen türde boş."""
    s = r["meta"].get("src") or ""
    if s or r["kind"] not in inst.FOREIGN:
        return s
    from . import yurtdisi
    return yurtdisi.source(r)


def _state(sym: str) -> float:
    return mdb.val("SELECT fetched FROM kv WHERE k=?", "hist:" + sym, default=0)


def _mark(sym: str) -> None:
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "hist:" + sym, time.time())


_fd: Dict[int, tuple] = {}                    # fon → günlük listenin en son hangi haliyle tamamlandığı


def _fund_days(r: dict) -> None:
    """Fonun son günleri, her gün bütün fonlar için inen listeden: fon başına istek gitmeden taze, kaynak kapalıyken de var."""
    from . import fund
    k = (str(mdb.path), fund.last_day())
    if _fd.get(r["id"]) == k:
        return
    _fd[r["id"]] = k
    last = mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", r["id"], default=0) or 0
    rows = [(x[0], None, None, None, x[1], None, None) for x in fund.exchange_track(r["code"]) or fund.track(r["code"]) if x[0] > last and x[1]]        # borsa fonunda TEFAS'ın uzun geçmişi de borsa fiyatıdır
    if rows:
        put(r["sym"], rows, "tefas")


def ensure(sym: str, max_age: float = 6 * 3600, wait: float = 9) -> None:
    """Geçmişi istek üzerine getirilen türler: dünya, döviz, emtia, faiz, yabancı hisse, kripto, fon.
    Ekran, elde geçmiş varsa beklemez: yenisi arkada iner, gelince ekran tazelenir."""
    r = inst.get(sym)
    if not r or r["kind"] in ("EQ", "ETF", "IDX", "FUT", "OPT", "MAC", "BOND", "EUB"):
        return
    src = source(r)
    if src.startswith("="):
        return
    age = time.time() - _state(sym)
    if age < max_age:
        return
    have = bool(mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"])) or coming(r)
    try:
        req.run("hist:" + sym, lambda: _load(r, src), wait=0 if have and max_age else wait, again=300 if max_age else 0)
    except FetchError as e:
        if isinstance(e, Slow) and r["kind"] in inst.FOREIGN:
            raise Slow("On yıllık fiyat geçmişi kaynaktan iniyor; gelince ekran kendiliğinden yenilenir.") from None
        if not have:
            raise
        log.info("%s geçmişi yenilenemedi, eldeki kullanılıyor: %s", sym, e)


def coming(r: dict) -> bool:
    """Yabancı hissenin on yıllık geçmişi daha inmemiş ama bir yıllık kapanışı elde: ekran onunla açılır, geçmiş arkada iner."""
    return r["kind"] in inst.FOREIGN and not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"]) and bool(mdb.val("SELECT 1 FROM wser WHERE inst=? AND d IS NOT NULL", r["id"]))


def _load(r: dict, src: str) -> bool:
    """Geçmişi indirip yazar. Dönen: mumlarda değişiklik var mı."""
    from . import uzun
    sym, age = r["sym"], time.time() - _state(r["sym"])
    sig = lambda: mdb.tuples("SELECT MIN(d),MAX(d),COUNT(*),SUM(c) FROM bars WHERE inst=?", r["id"])[0]
    have = sig()
    try:
        if r["kind"] == "FON":
            put(sym, [(d, None, None, None, v, None, None) for d, v in tefas.prices(r["code"], 60 if not have[0] or age > 25 * 86400 else 1)], "tefas")
        elif src.startswith("bin:"):
            _binance(sym, src[4:], have[1])
        elif r["kind"] in inst.FOREIGN:
            _foreign(r, have, age)
            _mend(r)
            if r["grp"] == "Dünya fonu":                         # Yahoo Avrupa fonlarında bazı günleri atlıyor: eksik gün bir yıllık seriden (CNBC) tamamlanır
                from . import etf
                etf.onar(r)
            else:                                                # hissede tersi: toplu inen bir yıllık seri gün atlıyor, tamı burada
                from . import yurtdisi
                yurtdisi.patch(r["id"])
        elif src.startswith("yh:"):
            v = yahoo.chart(src[3:], "10y" if not have[0] or age > 80 * 86400 else "3mo")
            put(sym, _candles(v, v["meta"]["off"]), "yahoo")
        else:
            rng = "6M" if not have[0] or age > 600 * 86400 else "3M"         # 6M üç yıl, 3M iki yıl günlük verir; 1M kimi zaman bir gün geriden gelir
            b = cnbc.chart(src, rng)
            if b:                            # kotasyondan geçici yazılan mumların yerini asılları alır
                mdb.ex("DELETE FROM bars WHERE inst=? AND src=? AND d<=?", r["id"], SRC["kot"], b[-1]["d"])
            put(sym, [(x["d"], x["o"], x["h"], x["l"], x["c"], x["v"], None) for x in b], "cnbc")
            if uzun.due(r):
                uzun.extend(r)
            try:
                uzun.mend(r)
            except FetchError as e:
                log.info("TCMB kuruyla karşılaştırılamadı %s: %s", sym, e)
        _mark(sym)
    except FetchError:
        if have[0]:
            raise
        uzun.fallback(r, 99999999)
        if not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"]):
            raise
    return sig() != have


def _candles(v: dict, off: float, week: Sequence[int] = ()) -> List[tuple]:
    """Yahoo mumları → satırlar. off: borsanın UTC farkı, saniye. week: haftalık mumda borsanın açık olduğu günler (0 pazartesi). Haftalık mum
    pazartesi gece yarısıyla tarihlenir ve pazar gününe dek sürer; kapanışı aradaki son işlem gününündür (Riyad'da ertesi pazar)."""
    out: List[tuple] = []
    was = None
    for x in v["bars"]:
        d = tr.utc(x["t"] + off + (21600 if week else 0)).date()      # yaz saatinde gece yarısı bir önceki güne düşmesin
        if week:
            if was and (d - was).days < 6:                       # kaynak süren haftayı bir de bugünün mumu olarak ekler
                continue
            was = d
            d += dt.timedelta(days=6)
            while d.weekday() not in week:
                d -= dt.timedelta(days=1)
        out.append((tr.ymd(d), x["o"], x["h"], x["l"], x["c"], x["v"], None))
    return out


def _settled(b: borsa.Borsa, rows: List[tuple]) -> List[tuple]:
    """Süren seansın mumu kapanış değildir, saklanmaz; o günün fiyatı kotasyondan gelir."""
    son = borsa.last_day(b, late=15)
    return [x for x in rows if x[0] <= son]


def _coarse(i: int) -> bool:
    """Eldeki eski geçmiş haftalık değil, ay ya da çeyrek adımlı mı (kaynağa "bütün geçmiş" denince öyle gelir)?"""
    n, a, b = mdb.tuples("SELECT COUNT(*),MIN(d),MAX(d) FROM wbars WHERE inst=? AND src=?", i, SRC["yahoo"])[0]
    return n > 3 and (tr.to_date(b) - tr.to_date(a)).days > 15 * n


def _dolu(r: dict, rows: List[tuple]) -> List[tuple]:
    """Yahoo yarım seansın mumunu günlerce tek fiyat ve hacimsiz verebiliyor (Hong Kong, 24 Aralık). O günün dolu mumu depodaysa ona dokunulmaz, değilse aynı günün kotasyonu yazılır."""
    out = []
    for i, x in enumerate(rows):
        if len(rows) - i <= 10 and not x[5] and x[1] == x[2] == x[3] == x[4]:
            if mdb.val("SELECT v FROM bars WHERE inst=? AND d=? AND h>l", r["id"], x[0]):
                x = (x[0], *mdb.tuples("SELECT o,h,l,c,v,val FROM bars WHERE inst=? AND d=?", r["id"], x[0])[0])
            else:
                q = mdb.row("SELECT px,o,h,l,vol,json_extract(extra,'$.ld') ld FROM quotes WHERE sym=?", r["sym"]) or {}
                if q.get("ld") == x[0] and q["px"] and q["vol"] and (q["h"] or 0) > (q["l"] or 0) > 0:
                    x = (x[0], q["o"] or q["px"], q["h"], q["l"], q["px"], q["vol"], None)
        out.append(x)
    return out


def _foreign(r: dict, have: tuple, age: float) -> None:
    """Yabancı hisse: on yıllık günlük, borsaya girişinden bu yana haftalık mum, bütün temettü ve bölünmeler Yahoo'dan; olmazsa CNBC'nin üç yılı."""
    from . import yurtdisi
    b = borsa.of(r)
    if b is None:
        return
    cn, yh = yurtdisi.codes(r)
    miss: Optional[FetchError] = None
    if yh:
        try:
            full = not have[0] or age > 80 * 86400 or _coarse(r["id"]) or not mdb.val("SELECT 1 FROM bars WHERE inst=? AND src=? LIMIT 1", r["id"], SRC["yahoo"])
            v = yahoo.chart(yh, "10y" if full else "3mo")
            rows = _settled(b, _candles(v, v["meta"]["off"]))
            if not full:                                         # bölünme bütün geçmişi değiştirir: ortak günlerin kapanışı tutmuyorsa hepsi yeniden iner
                old = dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=? AND src=?", r["id"], rows[0][0] if rows else 0, SRC["yahoo"]))
                if any(x[0] in old and abs(x[4] / old[x[0]] - 1) > 0.02 for x in rows[:-1]):
                    full, v = True, yahoo.chart(yh, "10y")
                    rows = _settled(b, _candles(v, v["meta"]["off"]))
            if rows:
                rows = _dolu(r, rows)
                if full:
                    mdb.ex("DELETE FROM bars WHERE inst=? AND d<=?", r["id"], rows[-1][0])
                    w = yahoo.chart(yh, "max", "1wk")
                    mdb.ex("DELETE FROM wbars WHERE inst=?", r["id"])
                    put(r["sym"], _candles(w, w["meta"]["off"], b.days), "yahoo", weekly=True)
                    yurtdisi.put_events(r["id"], w, True)
                put(r["sym"], rows, "yahoo")
                yurtdisi.put_events(r["id"], v)
                return
        except FetchError as e:
            miss = e
    if miss and (not cn or have[0] and miss.kind != errors.NOTFOUND and not isinstance(miss, errors.Off)):
        raise miss                                               # Yahoo'nun geçici arızasında eldeki uzun geçmişe başka kaynak karışmasın; birazdan yeniden denenir
    q = cnbc.chart(cn, "6M" if not have[0] or age > 600 * 86400 else "3M") if cn else []
    if q:
        k = yurtdisi.unit(r, b, q[-1]["c"])
        n = lambda x: None if x is None else x / k
        put(r["sym"], [(x["d"], n(x["o"]), n(x["h"]), n(x["l"]), n(x["c"]), x["v"], None) for x in q], "cnbc")


def _mend(r: dict) -> None:
    """Kaynağın işlemediği bölünmeleri işler, peniyle ve sterlinle karışık verdiği günleri aynı birime getirir. Eldeki bütün geçmişe bakar: birim aylar önce değişmiş olabilir."""
    from . import yurtdisi
    b = borsa.of(r)
    if b is None:
        return
    for g, k in yurtdisi.breaks(b.id).get(r["id"], ()):
        if k:
            _split(r["id"], g, k)
    if b.unit == 1 or r.get("ccy") and r["ccy"] != b.ccy:
        return
    px, u = mdb.val("SELECT px FROM quotes WHERE sym=?", r["sym"]), b.unit
    for t in ("bars", "wbars"):
        q, up = mdb.tuples(f"SELECT o,h,l,c,d FROM {t} WHERE inst=? AND o>0 AND h>0 AND l>0 ORDER BY d", r["id"]), []
        for x, f in zip(q, yurtdisi.level([x[3] for x in q], u, px)):
            c = x[3] * f
            o, h, l = (next((y for y in (v * f, v) if 4 / u < y / c < u / 4), c) for v in x[:3])      # tek başına bozuk açılış, yüksek ya da düşük atılır
            if f != 1 or (o, h, l) != x[:3]:
                up.append((o, max(o, h, c), min(o, l, c), c, r["id"], x[4]))
        mdb.many(f"UPDATE {t} SET o=?,h=?,l=?,c=? WHERE inst=? AND d=?", up)


def _split(i: int, g: int, k: float) -> None:
    """yurtdisi.seam'in bulduğu bölünmeyi hissenin kendi geçmişine de işler. Kaynak onu sonradan işlemişse o gün çevresinde böyle bir sıçrama yoktur, dokunulmaz."""
    for t in ("bars", "wbars"):
        q = mdb.tuples(f"SELECT d,o,h,l,c,v FROM {t} WHERE inst=? AND c>0 ORDER BY d", i)
        j = next((n for n in range(1, len(q)) if abs((tr.to_date(q[n][0]) - tr.to_date(g)).days) <= 8 and 0.59 < q[n][4] / q[n - 1][4] / k < 1.7 and not 0.6 < q[n][4] / q[n - 1][4] < 1.67), 0)
        if j:
            mdb.many(f"UPDATE {t} SET o=o*?,h=h*?,l=l*?,c=c*?,v=v/? WHERE inst=? AND d=?", [(k, k, k, k, k, i, x[0]) for x in q[:j]])
            c = q[j][4]
            o, h, l = (y if y and 0.4 < y / c < 2.5 else c for y in q[j][1:4])                      # haftalık mumda eski payın fiyatı kalmış olabilir
            mdb.ex(f"UPDATE {t} SET o=?,h=?,l=? WHERE inst=? AND d=?", o, max(o, h, c), min(o, l, c), i, q[j][0])


def _binance(sym: str, pair: str, last: Optional[int]) -> None:
    start = int(dt.datetime(2017, 8, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    if last:
        start = int((dt.datetime.combine(tr.to_date(last), dt.time(), dt.timezone.utc) - dt.timedelta(days=2)).timestamp() * 1000)
    for _ in range(8):
        k = crypto.klines(pair, "1d", start)
        put(sym, [(tr.ymd(dt.datetime.fromtimestamp(x["t"], dt.timezone.utc)), x["o"], x["h"], x["l"], x["c"], x["v"], x["val"]) for x in k], "binance")
        if len(k) < 1000:
            return
        start = (k[-1]["t"] + 86400) * 1000


# --- okuma ------------------------------------------------------------------------------
KEYS = ("d", "o", "h", "l", "c", "v", "val")


def _empty() -> Hist:
    return {k: [] for k in KEYS}


def raw(sym: str, start: int = 0, end: int = 99999999) -> Hist:
    i = inst.iid(sym)
    if i is None:
        return _empty()
    rs = mdb.tuples("SELECT d,o,h,l,c,v,val FROM bars WHERE inst=? AND d BETWEEN ? AND ? ORDER BY d", i, start, end)
    return {k: list(c) for k, c in zip(KEYS, zip(*rs))} if rs else _empty()


def _year(sym: str, start: int, end: int) -> Hist:
    """Bir yıllık kapanışlar, hist() biçiminde."""
    from . import yurtdisi
    q = [(d, c) for d, c in zip(*yurtdisi.closes(sym)) if start <= d <= end]
    return dict({k: [None] * len(q) for k in KEYS}, d=[d for d, _ in q], c=[c for _, c in q])


def _macro(r: dict, start: int, end: int) -> Hist:
    from . import series
    d, v = series.get(r["code"], start, end)
    n = len(d)
    return {"d": d, "o": [None] * n, "h": [None] * n, "l": [None] * n, "c": v, "v": [None] * n, "val": [None] * n}


def _derive(text: str, start: int, end: int, adj: str, fresh: bool = True) -> Hist:
    """İfadenin serisi. Takvim ilk sembolünkidir; diğerleri en çok 10 gün geriden taşınır."""
    t = expr.parse(text)
    names = expr.symbols(t)
    if not names:
        raise UserError("İfadede sembol yok")
    data, base = {}, None
    for n in names:
        h = hist(n, start - 200 if start > 200 else 0, end, adj=adj, fresh=fresh)
        data[n] = (h["d"], h["c"])
        base = base or n
    # 24 saat işlem gören varlıkla borsa karışınca borsanın takvimi esas alınır
    for n in names:
        r = inst.find(n)
        if r and r["kind"] in ("EQ", "ETF", "IDX"):
            base = n
            break
    days = [d for d in data[base][0] if d >= start]
    ptr = {n: 0 for n in names}
    out = _empty()
    for d in days:
        cur = {}
        for n in names:
            ds, cs = data[n]
            i = ptr[n]
            while i + 1 < len(ds) and ds[i + 1] <= d:
                i += 1
            ptr[n] = i
            ok = ds and ds[i] <= d and (d - ds[i] < 10 or (tr.to_date(d) - tr.to_date(ds[i])).days <= 10)
            cur[n] = cs[i] if ok else None
        v = expr.value(t, cur.get)
        if v is not None:
            out["d"].append(d)
            out["c"].append(v)
    n = len(out["d"])
    for k in ("o", "h", "l", "v", "val"):
        out[k] = [None] * n
    return out


def _viop(r: dict, start: int, end: int) -> Hist:
    rs = mdb.tuples("SELECT d,o,h,l,COALESCE(NULLIF(c,0),settle),vol,val FROM viop WHERE code=? AND d BETWEEN ? AND ? ORDER BY d", r["code"], start, end)
    return {k: list(c) for k, c in zip(KEYS, zip(*rs))} if rs else _empty()


def hist(sym: str, start: int = 0, end: int = 99999999, freq: str = "D", adj: str = "split", ccy: str = "", fresh: bool = True) -> Hist:
    """Fiyat geçmişi: {d,o,h,l,c,v,val}

    adj: none ham | split bölünme ve bedelsiz düzeltilmiş | all temettü dahil (toplam getiri)
    ccy: '' kendi parası | USD | EUR | ALTIN (gram) | REEL (kullanıcının ülkesinin parası, bugünkü alım gücüyle)
    freq: D gün | W hafta | M ay | Q çeyrek | Y yıl
    """
    if expr.is_expr(sym):
        h = _derive(sym, start, end, adj, fresh)
        r = None
    else:
        r = inst.find(sym)
        if r is None:
            raise UserError(f"“{sym}” bulunamadı", 404)
        src = r["meta"].get("src") or ""
        if r["kind"] == "MAC":
            h = _macro(r, start, end)
        elif src.startswith("="):
            h = _derive(src[1:], start, end, adj, fresh)
        elif r["kind"] in ("FUT", "OPT"):
            h = _viop(r, start, end)
        else:
            if r["kind"] == "FON":
                _fund_days(r)
            if fresh:
                ensure(r["sym"])
            h = raw(r["sym"], start, end)
            if not h["d"] and coming(r):
                h = _year(r["sym"], start, end)
            if r["kind"] in inst.FOREIGN:
                _readjust(r, h, adj)
            if r["kind"] == "EQ" and adj != "none":
                k = ca.cumulative(r["code"], h["d"], adj)
                if k:
                    for f in ("o", "h", "l", "c"):
                        h[f] = [None if x is None else x * m for x, m in zip(h[f], k)]
                    sp = ca.cumulative(r["code"], h["d"], "split")
                    if sp:
                        h["v"] = [None if x is None else x / m for x, m in zip(h["v"], sp)]
    own, ccy = (r or {}).get("ccy") or "TRY", "TRY" if ccy == "TL" else ccy
    if ccy and ccy != own and h["d"]:                              # TL de istenebilir: ABD hissesinin TL grafiği
        h = convert(h, own, ccy)
    return h if freq == "D" else resample(h, freq)


def convert(h: Hist, own: str, ccy: str) -> Hist:
    """Seriyi başka birime çevirir."""
    if own == ccy or not h["d"]:
        return h
    if ccy == "REEL":                                         # önce ülkenin parasına, sonra o ülkenin enflasyonuyla bugünkü alım gücüne
        from . import ev, reel
        e = ev.ev()
        if own != e.ccy:
            h = convert(h, own, e.ccy)
        idx = reel.duzey(e)
        last = idx(h["d"][-1]) if h["d"] else None
        k = [last / x if x and last else None for x in map(idx, h["d"])]
    else:
        pair = rate(own, ccy)
        if not pair:
            raise UserError(f"{own} serisi {ccy} birimine çevrilemiyor", hint="Bu paranın kuru config/dunya.csv dosyasında yok.")
        q = hist(pair[0], max(0, h["d"][0] - 200))
        f = asof(q["d"], q["c"])
        k = [None if x is None else x ** pair[1] for x in map(f, h["d"])]
    keep = [i for i, x in enumerate(k) if x is not None]
    out = {"d": [h["d"][i] for i in keep]}
    for f in ("o", "h", "l", "c", "val"):
        out[f] = [None if h[f][i] is None else h[f][i] * k[i] for i in keep]
    out["v"] = [h["v"][i] for i in keep]
    return out


PAIR = {("TRY", "USD"): ("USDTRY", -1), ("TRY", "EUR"): ("EURTRY", -1), ("TRY", "GBP"): ("GBPTRY", -1), ("TRY", "ALTIN"): ("GRAMALTIN", -1), ("USD", "TRY"): ("USDTRY", 1), ("EUR", "TRY"): ("EURTRY", 1), ("GBP", "TRY"): ("GBPTRY", 1),
        ("USD", "EUR"): ("EURUSD", -1), ("EUR", "USD"): ("EURUSD", 1), ("USD", "ALTIN"): ("XAUUSD/31.1034768", -1)}


def rate(own: str, ccy: str) -> Optional[Tuple[str, int]]:
    """own cinsinden tutarı ccy'ye çeviren (sembol ya da ifade, üs). Doğrudan paritesi olmayan para dolar üzerinden çevrilir; kuru bilinmiyorsa None."""
    if (own, ccy) in PAIR:
        return PAIR[(own, ccy)]

    def usd(k: str) -> Optional[Tuple[str, bool]]:                             # 1 birimin dolar değeri: (parite, ters mi)
        if k in ("USD", "ALTIN"):
            return ("", False) if k == "USD" else ("XAUUSD/31.1034768", False)
        return (k + "USD", False) if inst.get(f"FX:{k}USD") else ("USD" + k, True) if inst.get(f"FX:USD{k}") else None
    a, b = usd(own), usd(ccy)
    if not a or not b:
        return None
    if not a[0]:
        return b[0], 1 if b[1] else -1
    if not b[0]:
        return a[0], -1 if a[1] else 1
    return {(False, False): f"{a[0]}/({b[0]})", (False, True): f"{a[0]}*{b[0]}", (True, True): f"{b[0]}/{a[0]}", (True, False): f"1/({a[0]}*{b[0]})"}[(a[1], b[1])], 1


def asof(days: List[int], vals: list, max_days: int = 12):
    """O gün ya da öncesindeki son değeri veren fonksiyon."""
    def f(d: int):
        i = bisect_left(days, d + 1) - 1
        if i < 0 or vals[i] is None:
            return None
        if d - days[i] > max_days and (tr.to_date(d) - tr.to_date(days[i])).days > max_days:
            return None
        return vals[i]
    return f


def bucket(d: int, freq: str) -> int:
    if freq == "M":
        return d // 100
    if freq == "Q":
        return d // 10000 * 10 + (d // 100 % 100 + 2) // 3
    if freq == "Y":
        return d // 10000
    x = tr.to_date(d).isocalendar()
    return x[0] * 100 + x[1]


def resample(h: Hist, freq: str) -> Hist:
    out = _empty()
    last = None
    for i, d in enumerate(h["d"]):
        b = bucket(d, freq)
        o, hi, lo, c, v, val = h["o"][i], h["h"][i], h["l"][i], h["c"][i], h["v"][i], h["val"][i]
        if b != last:
            last = b
            for k, x in zip(KEYS, (d, o if o is not None else c, hi if hi is not None else c, lo if lo is not None else c, c, v, val)):
                out[k].append(x)
        else:
            out["d"][-1], out["c"][-1] = d, c
            out["h"][-1] = max(out["h"][-1], hi if hi is not None else c)
            out["l"][-1] = min(out["l"][-1], lo if lo is not None else c)
            for k, x in (("v", v), ("val", val)):
                if x is not None:
                    out[k][-1] = (out[k][-1] or 0) + x
    return out


def long_hist(sym: str, start: int = 0, adj: str = "split", ccy: str = "", freq: str = "D") -> Tuple[Hist, str]:
    """Grafik için en uzun geçmiş: günlüğün öncesine haftalık ya da kaynağın düzeltilmiş kapanışı eklenir."""
    r = None if expr.is_expr(sym) else inst.find(sym)
    if r and r["kind"] in inst.FOREIGN:
        return _long_foreign(r, start, adj, ccy, freq)
    h = hist(sym, start, adj=adj, ccy=ccy)
    note = ""
    if r and h["d"] and h["d"][0] > max(start, 0):
        i, first = r["id"], h["d"][0]
        old = []
        if r["kind"] in inst.WORLD and not ccy:
            old = mdb.tuples("SELECT d,o,h,l,c,v,val FROM wbars WHERE inst=? AND d<? AND d>=? ORDER BY d", i, first, start)
            # CNBC haftalık mumu haftanın pazar günüyle tarihler; kapanışı o haftanın cumasına aittir
            old = [(tr.ymd(tr.to_date(x[0]) + dt.timedelta(days=5)), *x[1:]) if tr.to_date(x[0]).weekday() == 6 else x for x in old]
            old = [x for x in old if x[0] < first]
            note = f"{tr.day(first)} öncesi haftalık." if old else ""
        elif r["kind"] == "EQ" and adj == "all":
            q = mdb.tuples("SELECT d,o,h,l,c,v,val FROM wbars WHERE inst=? AND src=2 ORDER BY d", i)
            j = next((x for x in q if x[0] >= first), None)
            if j:      # iki serinin ortak günündeki oranla ölçeklenir
                k = h["c"][bisect_left(h["d"], j[0])] / j[4] if bisect_left(h["d"], j[0]) < len(h["d"]) else 1
                old = [(x[0], None, None, None, x[4] * k, None, None) for x in q if start <= x[0] < first]
                note = f"{tr.day(first)} öncesi İş Yatırım'ın düzeltilmiş kapanışı."
                if ccy and old:
                    cv = convert({k2: list(c) for k2, c in zip(KEYS, zip(*old))}, r["ccy"] or "TRY", ccy)
                    old = list(zip(*(cv[k2] for k2 in KEYS)))
        if old:
            cols = list(zip(*old))
            h = {k: list(cols[n]) + h[k] for n, k in enumerate(KEYS)}
    return (h if freq == "D" else resample(h, freq)), note


def _readjust(r: dict, h: Hist, adj: str) -> None:
    """Yabancı hissenin bölünmeye göre düzeltilmiş mumlarını temettü dahil ya da ham fiyata çevirir; ham fiyatta hacim de o günkü pay sayısıyladır."""
    from . import yurtdisi
    k = yurtdisi.factors(r["id"], h["d"], h["c"], adj) if adj != "split" else None
    if k:
        for f in ("o", "h", "l", "c"):
            h[f] = [None if x is None else x * m for x, m in zip(h[f], k)]
        if adj == "none":
            h["v"] = [None if x is None else x / m for x, m in zip(h["v"], k)]


def _long_foreign(r: dict, start: int, adj: str, ccy: str, freq: str) -> Tuple[Hist, str]:
    h, note = hist(r["sym"], start), ""
    if h["d"] and h["d"][0] > start:
        first = h["d"][0]
        old = mdb.tuples("SELECT d,o,h,l,c,v,val,src FROM wbars WHERE inst=? AND d<? AND d>=? ORDER BY d", r["id"], first, start)
        old = [(tr.ymd(tr.to_date(x[0]) + dt.timedelta(days=5)), *x[1:7]) if x[7] == SRC["cnbc"] and tr.to_date(x[0]).weekday() == 6 else x[:7] for x in old]        # CNBC haftalığı pazarla tarihler
        old = [x for x in old if x[0] < first]
        if old:
            cols = list(zip(*old))
            h = {k: list(cols[n]) + h[k] for n, k in enumerate(KEYS)}
            note = f"{tr.day(first)} öncesi haftalık."
    _readjust(r, h, adj)
    own, ccy = r["ccy"] or "USD", "TRY" if ccy == "TL" else ccy
    if ccy and ccy != own and h["d"]:
        h = convert(h, own, ccy)
    return (h if freq == "D" else resample(h, freq)), note


def basis(kind: str) -> str:
    """Getiri, oynaklık ve betanın ölçüldüğü seri: BIST'te temettü dahil, yabancı hissede yalnız fiyat. Binlerce yabancı hissenin temettüsü
    elde olmadığından günlük tablo fiyatla hesaplanır; tek hisseye bakan ekran da aynı sayıyı göstersin diye bu seriyi kullanır."""
    return "split" if kind in inst.FOREIGN else "all"


def recast(d: List[int], c: list, own: str, ccy: str) -> Tuple[List[int], List[float]]:
    """Kapanış dizisini başka birime çevirir; her gün kendi kuruyla."""
    if not d or not ccy or ccy == own:
        return d, c
    h = convert(dict({k: [None] * len(d) for k in KEYS}, d=d, c=c), own, ccy)
    return h["d"], h["c"]


def closes(sym: str, start: int = 0, end: int = 99999999, adj: str = "all", ccy: str = "") -> Tuple[List[int], List[float]]:
    h = hist(sym, start, end, adj=adj, ccy=ccy)
    return h["d"], h["c"]


def maybe(sym: str, start: int = 0, end: int = 99999999, adj: str = "all", ccy: str = "", fresh: bool = True) -> Hist:
    """Ekranın asıl konusu olmayan geçmiş: okunamazsa boş döner ve eksikliği ekranda yazar, ekranı kapatmaz."""
    try:
        h = hist(sym, start, end, adj=adj, ccy=ccy, fresh=fresh)
    except (FetchError, UserError) as e:
        log.info("%s geçmişi okunamadı: %s", sym, e)
        h = _empty()
    if not h["d"]:
        r = None if expr.is_expr(sym) else inst.find(sym)
        req.gap(r["name"] if r else sym)
    return h


def align(syms: List[str], start: int = 0, end: int = 99999999, adj: str = "all", ccy: str = "", how: str = "inner") -> Tuple[List[int], List[List[float]], List[str]]:
    """Birden çok seriyi ortak günlere hizalar. Dönen: günler, seriler, verisi bulunamayanlar."""
    got, miss = [], []
    for s in syms:
        try:
            d, c = closes(s, start, end, adj, ccy)
        except (FetchError, UserError, NoData):
            d, c = [], []
        got.append(dict(zip(d, c)))
        if not d:
            miss.append(s)
    live = [g for g in got if g]
    if not live:
        return [], [[] for _ in syms], miss
    if how == "inner":
        days = sorted(set.intersection(*(set(g) for g in live)))
        return days, [[g[d] for d in days] if g else [] for g in got], miss
    days = sorted(set.union(*(set(g) for g in live)))
    out = []
    for g in got:
        last, col = None, []
        for d in days:
            last = g.get(d, last)
            col.append(last)
        out.append(col if g else [])
    return days, out, miss


def last_close(sym: str) -> Optional[Tuple[int, float]]:
    i = inst.iid(sym)
    rs = mdb.tuples("SELECT d,c FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", i) if i else []
    return rs[0] if rs else None

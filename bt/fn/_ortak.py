"""Ekranların paylaştığı parçalar: dönem getirileri, fiyat bloğu, KAP listesi, DES ayrıntı kaydı."""
from __future__ import annotations

import datetime as dt
from bisect import bisect_left, bisect_right
from contextlib import nullcontext
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cal, req, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..model import bars, ca, etken, ev, expr, inst, kiyas, market, metrics, quotes, series, stats
from ..sources import cnbc
from . import ui as U

ANY = tuple(inst.KINDS)
PRICED = tuple(k for k in inst.KINDS if k not in ("MAC", "BOND", "EUB"))
DETAIL: Dict[str, Callable] = {}
PERIODS = (("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("m6", "6 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"), ("y3", "3 yıl"), ("y5", "5 yıl"))
CCY = {"": "TL", "TRY": "TL", "USD": "Dolar", "EUR": "Avro", "GBP": "Sterlin", "JPY": "Yen", "CHF": "Frank", "CNY": "Yuan", "KRW": "Won", "ALTIN": "Gram altın", "REEL": "Reel (TÜFE)"}


def reel_para() -> str:
    """"Reel" birimin parası: kullanıcının ülkesininki (bars.convert)."""
    k = ev.ev().ccy
    return {"TRY": "TL", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}.get(k, k)


def reel_adi(own: str) -> str:
    """Birim düğmesindeki adı; fiyat başka parayla yazılıyorsa hangi paraya çevrildiği de yazar."""
    return "Reel" if own == ev.ev().ccy else f"Reel {reel_para()}"


def birim_adi(k: str) -> str:
    """Birim düğmesinin yazısı. Gram altın Türkiye'de TL fiyatı olan bir varlıktır; başka ülkede yalnız ölçüdür."""
    return "Altın, gram" if k == "ALTIN" and not ev.ev().bist else CCY.get(k, k)


class _Birim(dict):
    """Sayının yanındaki birim; ötekiler kendi koduyla. "Reel"in adı ülkeye bağlıdır, okunduğu anda kurulur."""
    def get(self, k, d=None):
        return f"bugünkü {reel_para()}" if k == "REEL" else super().get(k, d)


UNIT = _Birim({"TRY": "TL", "ALTIN": "gram altın"})


def listele(syms: Sequence[str]) -> str:
    """Sembolleri liste kutusuna yazılacak biçime getirir: tek başına doğru sembolü bulmayan kodun türü de yazılır."""
    ayni = lambda s, k: (inst.find(k) or {}).get("sym") in (s, None)
    return ", ".join(s if expr.is_expr(s) or not ayni(s, s.split(":")[-1]) else s.split(":")[-1] for s in syms)


def tepki(q: Optional[etken.Etki]) -> Any:
    """Ölçülen duyarlık hücresi: aralığı üstüne gelince, yönü belirsizse soluk."""
    if q is None:
        return None
    if q.h < 1e-6:
        return U.cell(q.v, "Tanımı gereği")
    return U.cell(q.v, f"Olası aralık {tr.fmt(q.v - q.h, 2, True)} ile {tr.fmt(q.v + q.h, 2, True)}" + (f"; {q.yil} yılın {q.ayni} tanesinde aynı yönde" if q.yil else ""), "mute" if q.belirsiz else "")


def duyarlik(T: etken.Taban, A: Any, title: str, cik: Sequence[str] = (), ek: Optional[Dict[str, dict]] = None, cols: Sequence[dict] = (), note: str = "") -> dict:
    """Bir varlığın her etkene duyarlığı, iki soruyla. SEKT ve BETA bunu gösterir; sayılar NEOLUR ve STRS'ninkilerle aynıdır (bt/model/etken.py).
    ek: etken → satıra eklenecek alanlar, cols: onların sütunları."""
    rows = [{"n": U.cell(e.ad, cmd=f"{e.sym.split(':')[1]} GP"), "u": "+1 puan" if e.puan else "+%1", "a": tepki(a), "r": f"{tr.fmt(a.v - a.h, 2, True)} ile {tr.fmt(a.v + a.h, 2, True)}", "b": tepki(b), **(ek or {}).get(e.k, {})} for e, a, b in etken.duyarlik(T, A, cik)]
    return U.table(title, [U.col("n", "Etken"), U.col("u", "Değişirse", al="r"), U.col("a", "Onlarla birlikte", "n2", tip="Öteki etkenler geçmişte bu harekete nasıl eşlik ettiyse öyle oynarsa yüzde değişim. NEOLUR ekranının sayısı budur"), U.col("r", "Olası aralık", al="r", nm=True, tip="Geçmişte dört yılın üçünde etki bu aralıkta kaldı"),
                           U.col("b", "Yalnız bu", "n2", tip="Öteki etkenler hiç oynamazsa yüzde değişim: çoklu regresyonun katsayısı"), *cols], rows, nosort=True, search=False, note=note + " Soluk sayının yönünü geçmiş ayırt edemiyor.")


def detail(*kinds: str):
    """DES ekranının o tür için çizeceği ayrıntı."""
    def deco(f):
        for k in kinds:
            DETAIL[k] = f
        return f
    return deco


def politika(start: int = 0) -> Tuple[List[int], List[float], str]:
    """Politika faizi, günlük grafikte basamak: (günler, değerler, grafiğin notu). Kaynak ay sonu düzeyini ayın ilk gününe yazar; çizgi son ayın
    sonuna kadar uzatılır. Sonrası çizilmez: arada açıklanan bir karar kaynağa daha girmemiş olabilir."""
    try:
        d, v = series.get("POLITIKA", start)
    except (FetchError, UserError):
        d, v = [], []
    if not d:
        return [], [], ""
    son = min(tr.ymd(stats.add_months(tr.to_date(d[-1]), 1) - dt.timedelta(days=1)), cal.today())
    if son > d[-1]:
        d, v = d + [son], v + [v[-1]]
    return d, v, f" Politika faizi ay sonu düzeyidir; kaynaktaki son ay {tr.month(son // 100)}."


def ago(days: int = 0, years: int = 0) -> int:
    t = cal.date()
    if years:
        t = stats.add_months(t, -12 * years)
    return tr.ymd(t - dt.timedelta(days=days))


def units(r: dict) -> List[Tuple[str, str]]:
    """Serinin çevrilebileceği birimler, ilki kendi parası: (değer, ad). Kuru bilinmeyen parada boş."""
    own, k, e = r.get("ccy") or "", r["kind"], ev.ev()
    if k in ("RT", "MAC", "X", "BOND", "EUB", "OPT") or r["code"] in ("USDTRY", "EURTRY") or own not in ("TRY", "USD") and (k == "FX" or not own or not bars.rate(own, "USD")):
        return []
    out = [("", CCY.get(own, own))] + [(x, birim_adi(x)) for x in dict.fromkeys(("USD", e.ccy, "EUR", "ALTIN")) if x != own]
    return out + ([("REEL", reel_adi(own))] if own == e.ccy or k in inst.STOCKS else [])


def incoming(c, *syms: str) -> None:
    """Yabancı hissenin (syms verilmezse ekranın sembolünün) on yıllık geçmişi daha inmediyse ekranın neyle açıldığını söyler; indiyse kaynağını yazar."""
    rs = [r for r in ([None if expr.is_expr(s) else inst.get(s) for s in syms] if syms else [c.r]) if r and r["kind"] in inst.FOREIGN and bars.coming(r)]
    if rs:
        who = ", ".join(r["code"] for r in rs[:6]) + " için on" if syms else "On"
        c.warn(f"{who} yıllık fiyat geçmişi kaynaktan iniyor; gelince ekran kendiliğinden yenilenir. Şimdilik son bir yılın kapanışları kullanılıyor, temettü hariç." if any(req.busy("hist:" + r["sym"]) for r in rs) else
               "Uzun fiyat geçmişi şu an alınamadı; ekran son bir yılın kapanışlarıyla açıldı, temettü hariç.")
    elif not syms and c.r and c.r["kind"] in inst.FOREIGN:
        x = mdb.tuples("SELECT src,d FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", c.r["id"])
        if x and bars.SRC_NAME.get(x[0][0]) not in [y["src"] for y in c.sources]:
            c.src(bars.SRC_NAME.get(x[0][0], ""), x[0][1], "eod", "fiyat geçmişi")


def live_closes(sym: str, start: int, adj: str = "all", ccy: str = "") -> Tuple[List[int], List[float]]:
    """Kapanışlar; gün içindeyse son fiyat bugünün noktası olarak eklenir. Başka birimde her gün kendi kuruyla çevrilir."""
    h = bars.hist(sym, start, adj=adj)
    d, c = list(h["d"]), list(h["c"])
    own = "TRY"
    if d and not expr.is_expr(sym):
        q = quotes.get(sym)
        own = q["ccy"] or own
        if quotes.newer(q, d[-1]):
            d, c = _today(q, d, c, adj)
    return bars.recast(d, c, own, ccy)


def _today(q: dict, d: Sequence[int], c: Sequence[float], adj: str = "all") -> Tuple[List[int], List[float]]:
    """Seriye bugünün fiyatını ekler. Hak kullanım gününde geçmiş, bülten gelene dek düzeltilmemiş durur; önce o çevrilir."""
    a, b = ca.day_factors(q["code"], q["d"]) if q["kind"] == "EQ" and adj != "none" else (1.0, 1.0)
    k = a * (b if adj == "all" else 1.0)
    return [*d, q["d"]], [*(c if k == 1 else (None if x is None else x * k for x in c)), q["px"]]


rets = market.returns


def temettu_payi(c, note: str, reel: bool = False) -> Optional[dict]:
    """Temettü dahil ve hariç getiri, kendi parasıyla. Seri ve dönemler özetin getiri tablosundakiyle aynı: bugünden değil son fiyatın gününden geriye. reel: TÜFE'den arındırılmış sütun."""
    try:
        a, b = ({"d": x, "c": y} for x, y in (live_closes(c.sym, ago(years=10) - 200, k) for k in ("split", "all")))
        r = live_closes(c.sym, ago(years=10) - 200, "all", "REEL") if reel else ([], [])
    except (UserError, FetchError):
        return None
    if len(a["d"]) < 60 or a["d"] != b["d"]:
        return None
    s = tr.ymd(stats.add_months(tr.to_date(a["d"][-1]), -120))
    i = max(0, bisect_right(a["d"], s) - 1)                                              # kaynağın günlük geçmişi tam on yıldır, birkaç gün sonra başlayabilir
    R = [rets(a["d"], a["c"]), rets(b["d"], b["c"]), rets(*r)]
    if abs((tr.to_date(a["d"][i]) - tr.to_date(s)).days) <= 15:
        for x, (d, v) in zip(R, ((a["d"], a["c"]), (b["d"], b["c"]), r)):
            k = max(0, bisect_right(d, s) - 1) if d else 0
            x["y10"] = (v[-1] / v[k] - 1) * 100 if d and v[k] and v[-1] else None
    P, T, G = R
    rows = [{"n": n, "p": P[y], "t": T[y], "k": ((1 + T[y] / 100) / (1 + P[y] / 100) - 1) * 100, "r": G.get(y)} for n, y in (("1 yıl", "y1"), ("3 yıl", "y3"), ("5 yıl", "y5"), ("10 yıl", "y10")) if P.get(y) is not None and T.get(y) is not None]    # type: ignore[operator]
    if not any(x["k"] > 0.01 for x in rows):
        return None
    a, b = ({k: v[k][i:] for k in ("d", "c")} for v in (a, b))
    k0 = next(i for i, v in enumerate(a["c"]) if v and b["c"][i])
    da, va = U.thin(a["d"], [100 * v / a["c"][k0] if v else None for v in a["c"]], 600)
    db, vb = U.thin(b["d"], [100 * v / b["c"][k0] if v else None for v in b["c"]], 600)
    return U.row(U.line("Temettü dahil ve hariç, başlangıç 100", [U.series("Yalnız fiyat", da, va, color=2), U.series("Temettü yeniden yatırılmış", db, vb, color=1)], f="n0", h=210, log=True, logon=True, range=3660),
                 U.table("Temettünün getiriye katkısı", [U.col("n", "Dönem"), U.col("p", "Yalnız fiyat", "pct"), U.col("t", "Temettü dahil", "pct"), U.col("k", "Katkısı", "pct", tip="Temettü dahil ÷ hariç")] + ([U.col("r", "Dahil, reel", "pct", tip="TÜFE'den arındırılmış")] if reel else []), rows, nosort=True, search=False, csv=False, note=note))


def returns_table(c, sym: str, kind: str, own: str) -> dict:
    """Farklı birimlerde dönem getirileri; her satırın iki ucu da kendi gününün kuruyla çevrilir."""
    start, note = ago(years=5) - 200, ""
    rows, f = [], "pct"
    if kind == "RT":
        d, v = live_closes(sym, start, "none")
        rows.append(dict({"n": "Değişim, puan"}, **rets(d, v, True)))
        f = "chg"
    else:
        world = kind in inst.FOREIGN
        e = ev.ev().ccy
        want = [""] + [x for x in dict.fromkeys(("USD", e, "ALTIN")) if x != own] + ["REEL"] * (own == e) if own in ("USD", "TRY") or kind != "FX" and own and bars.rate(own, "USD") else [""]
        base, full, end = None, {}, 0
        for x in want:
            try:
                with req.brief(2.5) if x else nullcontext():         # kur ya da altın geçmişi daha inmediyse satırı sonra eklenir, ekran onu beklemez
                    d, v = live_closes(sym, start, bars.basis(kind), x)
            except (UserError, FetchError):
                continue
            r = rets(d, v)
            if not base:
                base, end = r, d[-1] if r else 0
            if any(abs(y) > 1e-9 for y in r.values()):           # kendi cinsinden satır hep sıfırdır (gram altın, altın ile)
                rows.append(dict({"n": CCY.get(x or own, x or own) + (" (temettü dahil)" if not x and kind == "EQ" else "")}, **r))
            if world and not x and base:
                full = rets(*live_closes(sym, start, "all"))
                paid = any(abs(full[k] - base[k]) > 1e-9 for k in base if k in full)
                if paid:
                    rows.append(dict({"n": f"{CCY.get(own, own)}, temettü dahil"}, **full))
                note = "Fiyat getirisidir; temettü yalnız “temettü dahil” satırında sayılır." if paid else "Fiyat getirisidir, temettü içermez."
        if world and base:
            q = kiyas.of(inst.get(sym), start)
            if q:
                i = bisect_right(q.d, end)
                b = rets(q.d[:i], q.c[:i], end=end)
                tr_ = inst.gross(q.sym)                         # temettülü endeksle temettülü getiri kıyaslanır
                n = f"{q.name}, temettü dahil" if tr_ else q.name
                rows += [dict({"n": U.cell(n, q.note, sym=q.sym, cmd=q.sym + " DES") if q.sym else U.cell(n, q.note)}, **b), dict({"n": f"{q.name} endeksine göre" if q.sym else "Ortalamaya göre"}, **_rel(full if tr_ else base, b))]
        elif kind in ("EQ", "ETF", "FON") and base:
            bd, bv = live_closes("IDX:XU100", start)
            i = bisect_right(bd, end)                              # işlemi durmuş hissede endeks de hissenin son gününde kesilir
            b = rets(bd[:i], bv[:i])
            rows += [dict({"n": U.cell("XU100", sym="IDX:XU100", cmd="XU100 DES")}, **b), dict({"n": "XU100'e göre"}, **_rel(base, b))]
    return U.table("Getiri", [U.col("n", "Birim")] + [U.col(k, l, f) for k, l in PERIODS], rows, nosort=True, search=False, note=note)


def _rel(a: dict, b: dict) -> dict:
    return {k: ((1 + a[k] / 100) / (1 + b[k] / 100) - 1) * 100 for k in b if k in a}


def gunluk(d: Sequence[int]) -> int:
    """Serinin kesintisiz günlük olduğu ilk gün: öncesi haftalıksa iki nokta arasındaki seans sayılamaz. Arka arkaya iki uzun aralık haftalık demektir, tek uzun aralık bayramdır."""
    n = [tr.to_date(x).toordinal() for x in d]
    return next((d[i + 1] for i in range(len(n) - 2, 0, -1) if n[i + 1] - n[i] > 5 and n[i] - n[i - 1] > 5), d[0] if d else 0)


def kaynak(r: Optional[dict]) -> str:
    """Fiyat geçmişinin kaynağı; kaydedilen resimde yazar."""
    return bars.SRC_NAME.get(mdb.val("SELECT src FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", r["id"]), "") if r else ""


def price_chart(sym: str, title: str = "Fiyat", years: int = 5, rng: int = 366, ek: str = "", **kw) -> dict:
    """ek: notun sonuna eklenecek söz. Hissede olay işaretleri ve kıyas endeksinin aynı dönemdeki getirisi kendiliğinden gelir."""
    from . import _olay
    h, note = bars.long_hist(sym, ago(years=years))
    note = " ".join(x for x in (note, ek) if x)
    i = bisect_left(h["d"], ago(days=740))                        # son iki yıl olduğu gibi kalır: seyreltilirse açılıştaki bir yıllık görünüm köşeli çıkar
    d, c = U.thin(h["d"][:i], h["c"][:i], max(400, 1400 - len(h["d"]) + i))
    kw.setdefault("tam", h["d"][i] if len(d) < i and i < len(h["d"]) else gunluk(h["d"]))
    d, c = d + list(h["d"][i:]), c + list(h["c"][i:])
    r = None if expr.is_expr(sym) else inst.find(sym)
    if r and d:
        q = quotes.get(r["sym"])
        if quotes.newer(q, d[-1]):
            d, c = d + [q["d"]], c + [q["px"]]
        kw.setdefault("olay", _olay.blok(r, d[0], d[-1]))
        kw.setdefault("kiyas", _endeks(r, d[0]))
        kw.setdefault("kaynak", kaynak(r))
        kw.setdefault("birim", "" if r["kind"] in ("IDX", "W", "RT") else UNIT.get(r["ccy"], r["ccy"]) or "")
        if r["kind"] == "RT":
            kw.setdefault("olc", "puan")
    return U.line(title, [U.series((r or {}).get("code") or sym, d, c, kind="area", color=1)], f="px", range=rng, h=kw.pop("h", 230), dec=inst.decimals(r) if r else None, note=note, log=True, **kw)


def _endeks(r: dict, a: int) -> Optional[dict]:
    """Grafiğin başlığında ve ölçüde yanına yazılan kıyas endeksi; getiri tablosundakiyle aynı seri."""
    if r["kind"] in ("EQ", "ETF", "FON"):
        d, v = live_closes(kiyas.XU, a)
        n = kiyas.short(kiyas.XU)
    elif r["kind"] in inst.FOREIGN:
        q = kiyas.of(r, a)
        d, v, n = (q.d, q.c, q.name) if q else ([], [], "")
    else:
        return None
    return {"n": n, "d": d, "v": v} if d else None


def year(sym: str) -> Tuple[List[float], str]:
    """Oynaklığın ölçüldüğü son bir yılın kapanışları (BIST'te temettü dahil) ve etiketi. Geçmişi bir yıldan kısa olanda "1 yıl" yerine gün sayısı yazar;
    kaynağın yer yer gün atladığı seride (Tayland) yıl, takvimden anlaşılır."""
    n = 365 if sym.startswith("CRY:") else market.YEAR
    h = bars.hist(sym, ago(days=430), adj=bars.basis(sym.partition(":")[0]))
    q = [(d, x) for d, x in zip(h["d"], h["c"]) if x]
    q = q[market.year([d for d, _ in q], n + 1):]
    full = len(q) > 0.95 * n or len(q) > 0.8 * n and (tr.to_date(q[-1][0]) - tr.to_date(q[0][0])).days >= 360
    return [x for _, x in q], "1 yıl" if full else f"{max(0, len(q) - 1)} gün"


def uclar(q: dict, h: Dict[str, list]) -> Optional[Tuple[float, float]]:
    """52 haftanın en yükseği ve en düşüğü: son 250 işlem gününün gün içi uçları ile son fiyat; yabancı hissede kaynağın verdiği uçlar (market.band, yurtdisi.snap).
    Tarayıcı, DES, izleme listesi ve kotasyon tabloları aynı aralığı kullanır. h: bölünme düzeltilmiş geçmiş."""
    e, px, d = q.get("extra") or {}, q["px"], q["d"] or 0
    z = (e["y_high"], e["y_low"]) if q["kind"] in inst.FOREIGN and e.get("y_high") and e.get("y_low") else market.band(h["d"], h["c"], h["h"], h["l"], 365 if q["kind"] == "CRY" else market.YEAR)
    if z is None or not px or not h["d"] or d < h["d"][-1]:
        return z
    k = ca.day_factors(q["code"], d)[0] if q["kind"] == "EQ" and d > h["d"][-1] else 1.0          # hak kullanım gününde geçmiş, bülten gelene dek düzeltilmemiş durur
    return max(z[0] * k, px), min(z[1] * k, px)


def stats_kv(sym: str) -> List[tuple]:
    """Son bir yılın aralığı, oynaklık ve en sert düşüş. Oynaklık ve düşüş her ekranda aynı tanımdadır: son 60 ve 250 işlem günü, BIST'te temettü dahil."""
    h = bars.hist(sym, ago(days=430))
    if len(h["c"]) < 30:
        return []
    q, (t, y) = quotes.get(sym), year(sym)
    per, w = 365 if sym.startswith("CRY:") else stats.DAYS, "52 haftanın" if y == "1 yıl" else f"{len(t)} günün"
    z = uclar(q, h)
    if z is None:
        return []
    hi, lo = z
    px = q["px"] if q["px"] and (q["d"] or 0) >= h["d"][-1] else h["c"][-1]
    m = stats.max_dd(range(len(t)), t)
    return [(w + " en yükseği", hi, "px", f"Son fiyat zirvenin %{(1 - px / hi) * 100:.1f} altında".replace(".", ",")), (w + " en düşüğü", lo, "px"), ("Oynaklık, 60 gün", stats.vol(t[-61:], per) if len(t) > 60 else None, "pc", "Günlük getirilerin yıllık standart sapması"),
            (f"Oynaklık, {y}", stats.vol(t, per), "pc") if len(t) != 61 else None, (f"En sert düşüş, {y}", m["dd"] if m else None, "pct", "Zirveden dibe en büyük kayıp" + {"EQ": ", temettü dahil", "ETF": ", temettü dahil", "US": "; yalnız fiyattan, temettü hariç", "INT": "; yalnız fiyattan, temettü hariç"}.get(sym.partition(":")[0], ""))]


def kap_items(rows: List[dict], sym: bool = True) -> List[dict]:
    out = []
    for r in rows:
        t = dt.datetime.strptime(r["ts"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=cal.TZ)
        cs = [x for x in (r["codes"] or "").split(",") if x]
        out.append({"ts": t.timestamp(), "title": (r["summary"] or r["subject"] or "").strip() or r["subject"], "tag": r["subject"] if r["summary"] else (r["title"] if not cs else ""), "sym": cs[:4] if sym else None, "cmd": f"KAP {r['idx']}",
                    "text": "" if cs or not sym else r["title"]})
    return out


def kap_of(code: str, n: int = 10, cls: Sequence[str] = ()) -> List[dict]:
    q = "SELECT k.* FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=?"
    if cls:
        q += f" AND k.cls IN ({','.join('?' * len(cls))})"
    return mdb.rows(q + " ORDER BY k.idx DESC LIMIT ?", code, *cls, n)


EKSI = {"fk": ("ey", "Zarar", "Son 12 ayın net sonucu zarar; F/K zararda hesaplanmaz"), "fd_favok": ("ebitdam", "FAVÖK eksi", "Son 12 ayın FAVÖK'ü eksi; çarpan hesaplanmaz")}


def carpan(v: dict, k: str, f: str, how: str) -> Tuple[object, str, str]:
    """Kutuya yazılan (değer, biçim, açıklama). Payda eksi olduğu için hesaplanamayan çarpan boş kalmaz, nedeni yazar."""
    a, w, why = EKSI.get(k, ("", "", ""))
    return (w, "str", f"{why}. {how}") if a and v.get(k) is None and (v.get(a) or 0) < 0 else (v.get(k), f, how)


def carpan_notu(code: str, k: str, d: Sequence[int], v: Sequence[float], gun: int, yil: int = 0) -> str:
    """Çarpan geçmişinin altındaki söz. gun: son fiyatın günü; seri ondan önce bittiyse bugünkü çarpan yoktur, son değer bugünün sayısı gibi yazılmaz."""
    if (tr.to_date(gun) - tr.to_date(d[-1])).days > 20:
        a = f"Bugün hesaplanamıyor: {metrics.yokluk(code, k)}. Son değer {tr.fmt(v[-1], 1)}x, {tr.day(d[-1])}."
    else:
        a = f"Şu an {tr.fmt(v[-1], 1)}x; geçmişin %{tr.fmt(stats.rank_pct(v[-1], sorted(v)) or 0, 0)} dilimi."
    return a + (f" {yil} yıllık medyanı {tr.fmt(stats.median(v), 1)}x." if yil else "")


def cizgiler(marks: Sequence, ne: str = "temettü ve sermaye işlemi", a: int = 0) -> str:
    """Grafikteki dikey çizgilerin ne olduğu; a: grafiğin açılışta görünen ilk günü, o aralıkta çizgi yoksa boş."""
    return f"Dikey çizgi: {ne} günü, üstüne gelince yazar." if any(m[0] >= a for m in marks) else ""


def buyume(v: Optional[float], why: str = "Geçen yılın aynı dönemi artıda, bu dönem ekside") -> Any:
    """Büyüme hücresi, %. Artıdan eksiye dönen kalemde oran −%100'ün altına iner ve büyüklüğü bir şey anlatmaz: yerine söz yazılır, sıralama ve CSV sayıyla sürer."""
    return U.cell(v, why, t="eksiye geçti") if v is not None and v < -100 else v


def kutu_alti(g: Optional[float], b: Optional[float], ne: str = "geçen yıl") -> Any:
    """Kutunun altındaki yıllık değişim g, %. Kıyaslanan dönem (b) ekside ya da sıfırsa oran kurulamaz: yerine o dönemin tutarı yazılır."""
    return U.cell(None, "Kıyaslanan dönem ekside; oran hesaplanmaz", t=f"{ne}: {tr.big(b)}") if g is None and b is not None and b <= 0 else buyume(g)


YONLU = frozenset(("rev", "gross", "op", "ebit", "ebitda", "nii", "nonii", "fee", "prem", "intinc", "pbt", "pretax", "net", "net_all", "norm", "eps", "eq", "eq_all", "re", "tbv", "cfo", "fcf"))          # artması iyi olan kalemler


def yon(k: str, v: Any) -> Any:
    """Kalemin değişimi, % ya da hazır hücre. Borç, pay sayısı, gider, kredi gibi kalemlerde artış tek başına iyi ya da kötü değildir: yeşil ve kırmızı yazılmaz."""
    if v is None or k in YONLU:
        return v
    return dict(v, c=v.get("c") or "duz") if isinstance(v, dict) else U.cell(v, "", "duz")


def degisim(a: Optional[float], b: Optional[float], ne: str = "Geçen yılın aynı dönemi") -> Any:
    """a'nın b'ye göre değişimi, %; kıyaslanamıyorsa nedeni ya da dönüşün adı. İki tutar aynı paradadır. ne: kıyas döneminin adı."""
    if a is None or b is None:
        return None if a is None else U.cell(None, ne + " kaynaktaki sayılardan bulunamıyor")
    if b <= 0:
        return U.cell(None, ne + " ekside, bu dönem artıda", "up", t="artıya geçti") if a > 0 > b else U.cell(None, ne + (" de ekside" if b < 0 else " sıfır") + "; oran hesaplanmaz")
    return buyume((a / b - 1) * 100, ne + " artıda, bu dönem ekside")


def med(vals) -> Optional[float]:
    return stats.median([v for v in vals if v is not None])


# --- kotasyon tablosu --------------------------------------------------------------------------------------
_perf: Dict[tuple, dict] = {}


def perf(q: dict) -> dict:
    """Bir kotasyonun dönem getirileri (faizde baz puan), 52 haftalık aralıktaki yeri ve son 40 günün çizgisi.
    Yalnız depodaki geçmişi okur, kaynağa gitmez."""
    sym, rt = q["sym"], q["kind"] == "RT"
    k = (sym, q.get("d"), cal.today())
    x = _perf.get(k)
    if x is None:
        try:
            x = bars.hist(sym, ago(days=430), adj="split", fresh=False)
            t = bars.hist(sym, ago(days=430), adj="all", fresh=False)["c"] if q["kind"] in ("EQ", "ETF") else x["c"]          # aralık fiyatındır, getiri temettü dahil
            x = {"d": x["d"], "c": t, "p": x["c"], "h": x["h"], "l": x["l"]}
        except (UserError, FetchError):
            x = {"d": [], "c": []}
        if len(_perf) > 4000:
            _perf.clear()
        if x["d"]:                                                  # boş geçmiş saklanmaz: yabancı hisseninki az sonra iner
            _perf[k] = x
    d, c = x["d"], x["c"]
    if q["px"] and q["d"] and d and q["d"] >= d[-1]:
        d, c = (d[:-1] + [q["d"]], c[:-1] + [q["px"]]) if q["d"] == d[-1] else _today(q, d, c)
    v = [y for y in c if y is not None]
    if len(v) < 3:
        return {}
    out = {a: (b * 100 if rt else b) for a, b in rets(d, c, rt).items()}
    hi, lo = uclar(q, dict(x, c=x["p"])) or (max(v), min(v))
    p = q["px"] or v[-1]
    out.update(lo52=lo, hi52=hi, pos=(min(max(p, lo), hi) - lo) / (hi - lo) * 100 if hi > lo else None, s=v[-40:])
    return out


def _zaman(q: dict):
    """Son işlemin anı. Kapanış fiyatında ve kaynağın saat vermediği yerde yalnız borsanın günü yazılır."""
    if not q["d"] or q["status"] != "eod" and not cnbc.dated(q["ts"]):
        return q["ts"]
    return U.cell(dt.datetime.combine(tr.to_date(q["d"]), dt.time(13, 30), cal.TZ).timestamp(), f="dg")          # 10.30 UTC: Honolulu'dan Auckland'a her saat diliminde aynı gün


def quote_rows(syms: Sequence[str], full: bool = True) -> List[dict]:
    """Kotasyon tablosunun satırları: fiyat, değişim, dönem getirileri, mini çizgi. Fiyatı olmayan sembol nedeniyle birlikte kalır."""
    out = []
    for q in quotes.many(syms):
        rt = q["kind"] == "RT"
        r = {"sym": q["sym"], "kind": q["kind"], "code": U.cell(q["code"], sym=q["sym"], cmd=f"{q['sym']} DES"), "name": q["name"], "ccy": q["ccy"], "px": U.cell(q["px"], " · ".join(x for x in (q["src"], q["note"]) if x)), "chg": (q["chg"] * 100 if rt else q["chg"]) if q["chg"] is not None else None,
             "pct": q["pct"], "ts": q["ts"], "tz": _zaman(q), "o": q["o"], "h": q["h"], "l": q["l"], "vol": q["vol"], "val": q["val"], "_d": q["dec"], "_st": q["status"], "extra": q["extra"]}
        if q["status"] == "stale" and q["px"] is not None:
            r["px"] = U.cell(q["px"], q["note"] or "Eski fiyat", "warn")
        if full:
            r.update(perf(q))
        out.append(r)
    return out


def quote_cols(rt: bool = False, name: bool = True, extra: Sequence[dict] = (), ts: bool = True) -> List[dict]:
    """quote_rows satırlarının sütunları. rt: faizler (değişimler baz puan)."""
    f = "bp" if rt else "pct"
    cs = [U.col("code", "Kod", "sym")] + ([U.col("name", "Ad")] if name else []) + [U.col("px", "Son", "px"), U.col("chg", "Değişim, bp" if rt else "Değişim", "bp" if rt else "chg")]
    if not rt:
        cs.append(U.col("pct", "Gün", "pct"))
    n = None if rt else "Son fiyata kadar değişim. BIST hissesinde temettü dahildir, yabancı hissede yalnız fiyat değişimidir. Bölünme ve bedelsiz düzeltilmiştir"
    cs += [U.col(k, t, f, tip=n) for k, t in (("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"))] + list(extra)
    cs += [U.col("pos", "52 hafta", "bar", tip="Son fiyatın 52 haftalık aralıktaki yeri: 0 dip, 100 zirve", dec=0), U.col("s", "40 gün", "spark")]
    return cs + ([U.col("tz", "Zaman", "dt")] if ts else [])


def rf() -> Tuple[float, str]:
    """Ayarlarda seçilen risksiz faiz: (yıllık bileşik %, açıklama)."""
    k = settings.get("risk_free") or "TLREF"
    x = ev.faiz() if k == "ULKE" and not ev.ev().bist else None
    if x:
        return x
    for s in (k if k != "ULKE" else "TLREF", "TLREF", "POLITIKA"):
        try:
            x = series.last(s)
        except (UserError, FetchError):
            x = None
        if x and x["v"]:
            return series.effective(s, x["v"]), f"{x['name']} %{tr.fmt(x['v'], 2)}, yıllık bileşiği"
    return 0.0, "risksiz faiz okunamadı, sıfır alındı"

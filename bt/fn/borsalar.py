"""Dünya borsaları: BORS (bütün borsalar bir arada) MKT (tek borsanın ana ekranı)"""
from __future__ import annotations

import datetime as dt
from typing import Dict, List, Optional, Tuple

from ..core import cache, cal, saat as S, tr
from ..core.errors import NoData
from ..model import bars, borsa, dunya as D, inst, market, quotes, ta, yurtdisi
from ..model.borsa import Borsa
from . import fn
from . import ui as U
from ._ortak import ago, med
from ._pazar import Pazar, big_enough, cap, eksik, pazar, usd

PER = [("pct", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")]
REGION = ("Türkiye", "Amerika", "Avrupa", "Asya ve Pasifik", "Orta Doğu ve Afrika")
TON = {borsa.ACIK: "good", borsa.ARA: "warn"}


def _saat(t: dt.datetime) -> str:
    return S.gunlu(t)


def _durum(b: Borsa) -> dict:
    """Açık mı, ne zaman değişecek; kullanıcının saatiyle."""
    st, t = borsa.state(b)
    s = {borsa.ACIK: f"kapanış {_saat(t)}", borsa.ARA: f"devamı {_saat(t)}"}.get(st, f"açılış {_saat(t)}")
    y = borsa.local(b)
    if quotes.idle(b):
        return U.cell("işlem yok", f"{b.name}, orada saat {y.strftime('%H:%M')}. Seans saati, ama bugünün fiyatı yok: tatil olabilir", "mute")
    return U.cell({borsa.ACIK: "açık", borsa.ARA: "ara"}.get(st, "kapalı"), f"{b.name}, orada saat {y.strftime('%H:%M')}. {S.yer()} saatiyle {s}", TON.get(st, "mute"))


def _own(b: Borsa) -> Tuple[List[int], List[float]]:
    """Endeksin geçmişi kaynakta yoksa borsanın en büyük 150 şirketinin ağırlıklı ortalaması."""
    x = cache.read("wavg:" + b.id)
    if not x or not x[0].get("d"):
        return [], []
    q = [(d, v) for d, v in zip(x[0]["d"], x[0]["v"]) if v is not None]
    return [d for d, _ in q], [v for _, v in q]


def _getiri(b: Borsa, q: Optional[dict], hedef: str) -> Tuple[Dict[str, Optional[float]], bool]:
    """(endeksin dönem getirileri, kendi ortalamamız mı). hedef: "" yerel para, USD, TRY"""
    start = ago(years=1) - 100
    d, v = D.closes(q["sym"], start) if q else ([], [])
    own = len(d) < 60
    if own:
        d, v = _own(b)
    elif q and q["px"] and q["d"] and q["d"] >= d[-1]:
        d, v = (d[:-1] + [q["d"]], v[:-1] + [q["px"]]) if q["d"] == d[-1] else (d + [q["d"]], v + [q["px"]])
    fx = None
    if hedef and hedef != b.ccy:
        x, y = D.usd(b.ccy, start - 100), D.usd(hedef, start - 100)
        if not x or not y:
            return {}, own
        fx = lambda k: x(k) / y(k) if x(k) and y(k) else None                                             # type: ignore[misc]
    out = D.periods(d, v, fx) if len(d) > 5 else {}
    out["pct"] = out.pop("d1", None)
    if q and q["pct"] is not None:                       # günün değişimi her zaman endeksin kendisinden: WEI ve MKT'deki sayı
        a, z = (fx(d[-2]), fx(d[-1])) if fx and len(d) > 1 else (1, 1)
        out["pct"] = ((1 + q["pct"] / 100) * z / a - 1) * 100 if a and z else None
    return out, own


def _ozet(b: Borsa) -> dict:
    if b.id != "TR":
        return (cache.read("wsum:" + b.id) or ({},))[0]
    _, sn = market.snap(True)
    p = [x["pct"] for x in sn.values() if x.get("pct") is not None]
    return {"n": len(sn), "up": sum(1 for v in p if v > 0), "dn": sum(1 for v in p if v < 0), "mcap": sum(x.get("mcap_s") or 0 for x in sn.values()) or None, "val": sum(x.get("val") or 0 for x in sn.values()) or None, "med": med(p),
            "p200": market.above(sn.values(), "sma200"), "p50": market.above(sn.values(), "sma50"), "fk": market.typical(sn, "fk"), "dy": yurtdisi.div_yield(sn.values(), True)}


# --- BORS -----------------------------------------------------------------------------------------------------------------------
@fn("BORS", "Dünya borsaları", "Dünya", alias=("BORSA", "BORSALAR", "SEANS", "BOURSE"), topics=("quotes", "eod"), refresh=60, ex="BORS ccy=usd",
    desc="Bütün borsalar bir arada: hangisi açık, endeksi, getirisi, kaç hissesi yükseldi, toplam değeri; seanslar kendi saatinle")
def bors(c):
    """Endeks getirileri fiyat getirisidir, temettü içermez; “temettülü” yazanlar (DAX, Bovespa gibi) dağıtılan temettüyü de sayar. Endeksinin geçmişi kaynakta bulunmayan ülkede borsanın en büyük 150 şirketinin piyasa değeri ağırlıklı ortalaması kullanılır ve ~ ile işaretlenir."""
    ccy = c.opt("ccy", "Getiri", [("", "Yerel para"), ("USD", "Dolar"), ("TRY", "TL")], "")
    rg = c.opt("r", "Bölge", [("", "Hepsi")] + [(r, r) for r in REGION[1:]], "")
    fav = yurtdisi.followed()
    on = [b for b in borsa.every() if borsa.state(b)[0] == borsa.ACIK and not quotes.idle(b)]
    bs = [b for b in borsa.every() if not rg or b.region in (rg, "Türkiye")]
    qs = {q["sym"]: q for q in quotes.many([b.idx for b in bs if b.idx])}
    rows = []
    for b in bs:
        q = qs.get(b.idx) if b.idx else None
        q = q if q and q["px"] is not None else None
        g, own = _getiri(b, q, ccy)
        s = _ozet(b)
        k = usd(b.ccy)
        lo = lambda k: U.cell(g[k], "Endeksin geçmişi kaynakta yok: borsanın en büyük şirketlerinin ağırlıklı ortalaması", "") if own and g.get(k) is not None and not (q and k == "pct") else g.get(k)
        n = (s.get("up") or 0) + (s.get("dn") or 0)
        rows.append({"id": b.id, "u": U.cell(("★ " if b.id in fav else "") + b.country, b.name, cmd=f"MKT m={b.id}"), "rg": b.region, "st": _durum(b), "ix": U.cell((q["name"].replace(b.country, "").strip() or q["code"]) + (" (temettülü)" if inst.gross(q["sym"]) else " ~" if own else ""), "Günlük değişim endeksin kendisinin. Geçmişi kaynakta yok; öteki dönemler borsanın en büyük şirketlerinin ağırlıklı ortalaması" if own else "", sym=q["sym"], cmd=q["sym"] + " DES") if q else U.cell("~ ortalama", "Bu borsanın endeksi kaynaklarda yok", "mute"),
                     "px": q["px"] if q else None, **{a: lo(a) for a, _ in PER}, "yk": U.cell(100 * s["up"] / n, f"{s['up']} yükselen, {s['dn']} düşen") if n else None, "n": s.get("n"), "mcap": s["mcap"] * k if s.get("mcap") and k else None,
                     "fk": s.get("fk"), "dy": s.get("dy"), "p200": s.get("p200"), "d": q["d"] if q else s.get("d"), "_o": b in on})
    if not rows:
        raise NoData("Borsa listesi boş", "config/borsalar.csv dosyasını denetle.")
    c.src("CNBC, Yahoo, Borsa İstanbul", max((r["d"] for r in rows if r["d"]), default=None), "", "")
    nx = sorted((borsa.state(b)[1], b) for b in borsa.every() if borsa.state(b)[0] not in (borsa.ACIK,))
    v = lambda r, k: r[k]["v"] if isinstance(r.get(k), dict) else r.get(k)
    q = sorted((r for r in rows if v(r, "pct") is not None), key=lambda r: -v(r, "pct"))
    tot = sum(r["mcap"] or 0 for r in rows)
    pl = {"": "yerel para", "USD": "dolar", "TRY": "TL"}[ccy]
    tl = [("Şu an açık", f"{len(on)} borsa", "str", tr.shorten(", ".join(b.country for b in on), 60) if on else "hafta sonu" if cal.date().weekday() > 4 else None),
          ("Sıradaki açılış" if nx else "", f"{nx[0][1].country} {_saat(nx[0][0])}", "str", f"{S.yer()} saatiyle") if nx else None,
          ("Günün en çok yükseleni", v(q[0], "pct"), "pct", v(q[0], "u").replace("★ ", ""), "str", None, f"MKT m={q[0]['id']}") if q else None, ("En çok düşeni", v(q[-1], "pct"), "pct", v(q[-1], "u").replace("★ ", ""), "str", None, f"MKT m={q[-1]['id']}") if q else None,
          ("Dünya medyanı, gün", med(v(r, "pct") for r in rows), "pct", pl), ("Yılbaşından beri", med(v(r, "ytd") for r in rows), "pct", "medyan, " + pl), ("Toplam piyasa değeri", tot or None, "big", "dolar")]
    cols = [U.col("u", "Borsa"), U.col("st", "Durum", tip="Hafta sonu ve seans saatine göre. O ülkenin resmî tatili, açılıştan sonra yeni fiyat gelmemesinden anlaşılır"), U.col("ix", "Endeks", nm=True), U.col("px", "Son", "px", nm=True)] + [U.col(k, l, "pct", heat=True, nm=k in ("m3", "y1")) for k, l in PER] + [
        U.col("yk", "Yükselen", "pc", tip="Son günde yükselenlerin, değişen hisseler içindeki payı", dec=0), U.col("p200", "200 gün üstü", "pc", tip="Kapanışı 200 günlük ortalamasının üstünde olan hisselerin oranı", dec=0, nm=True), U.col("n", "Hisse", "int"), U.col("mcap", "Değer, $", "big", tip="Borsadaki yerli şirketlerin toplam piyasa değeri. Hong Kong'da, Çin'de de işlem gören şirketler bütün değerleriyle sayılır; borsanın kendi açıkladığı toplam bu yüzden daha küçüktür"),
        U.col("fk", "F/K", "x", tip="Medyan"), U.col("dy", "Temettü", "pc", tip="Piyasa değeri ağırlıklı verim: borsanın bütün şirketlerini değerleri oranında alsan yılda eline geçecek brüt temettü", nm=True), U.col("d", "Tarih", "date")]
    rows.sort(key=lambda r: (REGION.index(r["rg"]), -(r["mcap"] or 0)))
    mp = [{"l": b.country, "cmd": f"MKT m={b.id}", "g": b.region, "w": r["mcap"], "c": v(r, "pct"), "n": b.name, "s": f"{r['n']} şirket"} for r in rows for b in (borsa.need(r["id"]),) if r["mcap"]]
    return [U.tiles(t for t in tl if t),
            U.table("Borsalar", cols, rows, group="rg", limit=80, cmd="MKT m={id}", search=True, note="Getiri endeksin fiyat getirisidir, temettü içermez; “temettülü” yazan endeksler dağıtılan temettüyü de saydığı için yılda birkaç puan yüksek çıkar. ~: endeksin geçmişi kaynakta yok, bir hafta ve daha uzun dönemler borsanın en büyük şirketlerinin ağırlıklı ortalaması. ★ izlediğin borsalar (`AYAR borsalar` ekranından değişir). Hisse sayısı, değer ve oranlar o borsada işlem gören yerli şirketlerindir; aynı şirketin başka ülkedeki kopyası sayılmaz."),
            U.tree("Borsaların büyüklüğü", mp, h=260, lo=-3, hi=3, wl="Piyasa değeri, $", note="Alan borsadaki şirketlerin dolar cinsinden toplam değeri, renk endeksin son günkü değişimi.") if len(mp) > 5 else None,
            _seans(bs, fav)]


def _seans(bs: List[Borsa], fav) -> dict:
    """Bugünün seansları kullanıcının saatiyle. Bugün kapalı olan borsada sıradaki seansın saatleri çerçeve olarak gösterilir."""
    now, out = S.yerel(), []
    day = now.date()
    t0 = dt.datetime.combine(day, dt.time(), now.tzinfo)
    for b in bs:
        at = lambda k: [(x - dt.timedelta(days=k), y - dt.timedelta(days=k)) for i in (-1, 0, 1) for x, y in borsa.sessions(b, day + dt.timedelta(days=k + i)) if y - dt.timedelta(days=k) > t0 and x - dt.timedelta(days=k) < t0 + dt.timedelta(days=1)]
        k = next((k for k in range(0, 14) if at(k)), 0)
        st, t = borsa.state(b)
        out.append({"id": b.id, "n": b.country, "g": b.region, "s": [[x.timestamp(), y.timestamp()] for x, y in at(k)], "off": k, "l": (borsa.zone(b).utcoffset(None) - now.utcoffset()).total_seconds(), "st": st, "nx": _saat(t), "f": b.id in fav})
    return U.custom("seans", {"title": "Seans saatleri", "sub": f"{S.yer()} saatiyle", "t0": t0.timestamp(), "rows": out,
                              "note": "Yeşil: şu an açık. Dolu gri: bugünün seansı. Çerçeve: bugün seans yok, sıradaki iş gününün saatleri. Yaz saati hesaba katılır; ülkelerin resmî tatilleri bilinmez."})


# --- MKT ------------------------------------------------------------------------------------------------------------------------
@fn("MKT", "Borsa özeti", "Dünya", alias=("PAZAR", "ULKE"), topics=("quotes", "eod", "snap"), refresh=60, ex="MKT ALMANYA",
    desc="Seçtiğin borsanın ana ekranı: endeks, ısı haritası, sektörler, hareketliler, en değerli şirketler ve çarpanları")
def mkt(c):
    """Sektörler GICS sınıflamasıdır; Borsa İstanbul'da borsanın kendi sektör endeksleri kullanılır. Getiriler fiyat getirisidir; Borsa İstanbul'da temettü dahildir."""
    p = pazar(c)
    b = p.b
    secs = [s for s in (market.sectors() if p.tr else yurtdisi.sectors(p.sn))]
    pick = c.opt("sec", "Sektör", [("", "Hepsi")] + sorted(((s["sector"], s["sector"]) for s in secs), key=lambda t: tr.fold(t[0])), "", kind="select")
    c.title, c.sub = f"{b.country}: borsa özeti", b.name
    return _sektor(c, p, pick, next((s for s in secs if s["sector"] == pick), {})) if pick else genel(c, p)


def kisa() -> Optional[dict]:
    """Ana ekrandaki küçük tablo: Türkiye, izlenenler ve en büyük borsalar."""
    ids = list(dict.fromkeys(["TR"] + yurtdisi.followed() + ["US", "DE", "GB", "JP", "CN", "HK", "IN"]))[:9]
    bs = [borsa.need(m) for m in ids]
    qs = {q["sym"]: q for q in quotes.many([b.idx for b in bs if b.idx])}
    rows = []
    for b in bs:
        q = qs.get(b.idx)
        q = q if q and q["px"] is not None else None
        g, _ = _getiri(b, q, "")
        rows.append({"id": b.id, "u": U.cell(b.country, b.name, cmd=f"MKT m={b.id}"), "st": _durum(b), "ix": U.cell(q["name"].replace(b.country, "").strip() if q else "–", sym=q["sym"] if q else None), "pct": g.get("pct"), "m1": g.get("m1"), "ytd": g.get("ytd")})
    return U.table("Dünya borsaları", [U.col("u", "Borsa"), U.col("st", "Durum"), U.col("ix", "Endeks", nm=True), U.col("pct", "Gün", "pct"), U.col("m1", "1 ay", "pct"), U.col("ytd", "Yılbaşı", "pct")], rows, search=False, csv=False, nosort=True, cmd="MKT m={id}", note="Hepsi: `BORS`")


def genel(c, p: Pazar) -> list:
    """Tek borsanın blokları; MKT ve başka bir borsa seçilen TOP kullanır."""
    b = p.b
    q = quotes.get(b.idx) if b.idx else None
    if q:
        c.src(q["src"], q["d"], q["status"], q["note"])
    s = _ozet(b) if p.tr else yurtdisi.summary(b.id)
    k = usd(b.ccy)
    st, t = borsa.state(b)
    out = [U.tiles([(q["name"], q["px"], "px", q["pct"], "pct", None, q["sym"] + " DES") if q and q["px"] is not None else ("Ağırlıklı ortalama", yurtdisi.grow(p.sn.values(), "pct"), "pct", "en büyük şirketler"),
                    ("Seans", "işlem yok", "str", "tatil olabilir") if quotes.idle(b) else ("Seans", {borsa.ACIK: "açık", borsa.ARA: "ara"}.get(st, "kapalı"), "str", {borsa.ACIK: "kapanış ", borsa.ARA: "devamı "}.get(st, "açılış ") + _saat(t)),
                    ("Yükselen / düşen", f"{tr.fmt(s.get('up') or 0, 0)} / {tr.fmt(s.get('dn') or 0, 0)}", "str", f"{tr.fmt(s.get('n') or 0, 0)} hisse"), ("Medyan değişim", s.get("med"), "pct"),
                    ("Piyasa değeri" if b.id != "HK" else "Değer, Çin payları dahil", s.get("mcap"), "big", "kaynakta eksik" if not s.get("mcap") else f"{tr.big(s['mcap'] * k)} $" if k and b.ccy != "USD" else p.ccy), ("Günün hacmi", s.get("val"), "big", p.ccy) if s.get("val") else None, ("Medyan F/K", s.get("fk"), "x"),
                    ("200 gün ort. üstünde", s.get("p200"), "pc", "hisselerin oranı")])]
    secs = [x for x in (market.sectors() if p.tr else yurtdisi.sectors(p.sn)) if x["pct"] is not None and x["mcap"]]
    secs.sort(key=lambda x: -x["pct"])
    top = sorted((kv for kv in p.sn.items() if cap(p, kv[1])), key=lambda kv: -(cap(p, kv[1]) or 0))
    ad = p.labels(a for a, _ in top[:150])
    tree = U.tree(f"En değerli {min(150, len(top))} şirket", [{"l": ad[a], "sym": p.sym(a), "n": p.name(a), "g": x.get("sector") or "Diğer", "w": cap(p, x), "c": x.get("pct"), "s": p.yaz(a)} for a, x in top[:150]], h=330, lo=-4, hi=4, note=eksik(p))
    out.append(U.row([_grafik(b, q)], U.bars("Sektörler, " + ("bugün" if p.day == cal.today() else tr.day(p.day, False)), [x["sector"] for x in secs], [{"name": "Değişim", "v": [x["pct"] for x in secs]}], f="pct", horiz=True, sign=True, cmds=[f"MKT m={b.id} sec={x['sector']}" for x in secs], note="Piyasa değeriyle ağırlıklı."), w=(3, 2)))
    out.append(tree)
    if not p.tr:
        from .endeks import kisa as katki
        out.append(katki(p))
    ok = {a: x for a, x in big_enough(p).items() if x.get("pct") is not None}
    hv = sorted((kv for kv in p.sn.items() if kv[1].get("val")), key=lambda kv: -kv[1]["val"])[:10]
    kisa = p.labels((a for a, _ in hv), 20)
    mv = lambda rs, adla=False: [{"code": U.link(kisa[a] if adla else a if p.sayi else p.label(a), p.sym(a)), "sym": p.sym(a), "name": p.name(a), "px": x["px"], "_d": p.dec(a), "pct": x["pct"], "val": x.get("val")} for a, x in rs]
    cols = [U.col("code", "Kod", "sym"), dict(p.ad(), nm=False), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct")]
    srt = sorted(ok.items(), key=lambda kv: kv[1]["pct"])
    kw = dict(search=False, csv=False, nosort=True, cmd="{sym} DES")
    out.append(U.row(U.table("Yükselenler", cols, mv([kv for kv in srt[::-1] if kv[1]["pct"] > 0][:10]), empty="Yükselen hisse yok", **kw), U.table("Düşenler", cols, mv([kv for kv in srt if kv[1]["pct"] < 0][:10]), empty="Düşen hisse yok", **kw), U.table("En çok işlem gören", [U.col("code", "Şirket" if p.sayi else "Kod", "sym")] + cols[2:] + [U.col("val", f"Hacim, {p.ccy}", "big")], mv(hv, True), **kw) if hv else None))
    out.append(U.table("En değerli şirketler", _cols(p), [_sat(p, a, x) for a, x in top[:60]], limit=20, cmd="{sym} DES", sort=["mcap", -1], note=_not(p)))
    out.append(_sektorler(p, secs))
    return out


def _grafik(b: Borsa, q: Optional[dict]) -> dict:
    own = False
    if q:
        h = bars.hist(q["sym"], ago(years=5), fresh=False)
        d, v = list(h["d"]), list(h["c"])
        if d and q["px"] and q["d"] and q["d"] > d[-1]:
            d.append(q["d"])
            v.append(q["px"])
    if not q or len(d) < 60:
        (d, v), own = _own(b), True
    nm = f"{b.country}, en büyük şirketlerin ortalaması" if own else q["name"]                         # type: ignore[index]
    ss = [U.series(nm, d, v, color=1)] + [U.series(f"{n} gün ort.", d, ta.sma(v, n), color=col, w=1.5) for n, col in ((50, 2), (200, 3)) if len(d) > n]
    return U.line(nm, ss, f="n2", range=366, h=300, log=True, empty="Endeksin geçmişi kaynaklarda yok; ortalama çıkarmaya yetecek kadar şirket de yok.", note="Bu borsanın endeks geçmişi kaynaklarda yok; en büyük 150 şirketin piyasa değeri ağırlıklı ortalaması, başlangıç 100." if own else "")


def _not(p: Pazar) -> str:
    return "" if p.tr else "Getiriler fiyat getirisidir, temettü içermez. Çarpanlar son 12 ayın kârıyladır."


ORAN = [("fk", "F/K", "x"), ("pddd", "PD/DD", "x"), ("fd_favok", "FD/FAVÖK", "x"), ("fs", "F/S", "x"), ("roe", "ROE", "pc"), ("nm", "Net marj", "pc"), ("dy", "Temettü", "pc"), ("beta", "Beta", "n2")]


def _cols(p: Pazar, sec: bool = True) -> List[dict]:
    has = lambda k: any(x.get(k) is not None for x in p.sn.values())
    return [U.col("code", "Kod", "sym"), p.ad(), U.col("sector", "Sektör", nm=True) if sec else None, U.col("px", f"Fiyat, {p.ccy}", "px"), U.col("pct", "Gün", "pct", heat=True)] + [U.col(k, l, "pct", heat=True, nm=k != "ytd") for k, l in PER[1:]] + [  # type: ignore[list-item]
        U.col("mcap", f"Değer, {p.ccy}", "big", tip="Piyasa değeri")] + [U.col(k, l, f, nm=k not in ("fk", "roe")) for k, l, f in ORAN if has(k)]


def _sat(p: Pazar, a: str, x: dict) -> dict:
    return dict({"code": U.link(a, p.sym(a)), "sym": p.sym(a), "name": p.name(a), "sector": x.get("sector"), "px": x.get("px"), "_d": p.dec(a), "mcap": x.get("mcap_s") or x.get("mcap")}, **{k: x.get(k) for k, _ in PER}, **{k: x.get(k) for k, _, _ in ORAN})


def _sektorler(p: Pazar, secs: List[dict]) -> dict:
    return U.table("Sektörler", [U.col("sector", "Sektör"), U.col("n", "Hisse", "int", nm=True), U.col("mcap", f"Değer, {p.ccy}", "big", nm=True, tip="Piyasa değeri")] + [U.col(k, l, "pct", heat=True) for k, l in PER] + [U.col("up", "Yükselen", "int"), U.col("dn", "Düşen", "int")]
                   + [U.col(k, l, f, tip=t) for k, l, f, t in (("fk", "F/K", "x", "Medyan"), ("roe", "ROE", "pc", "Medyan"), ("beta", "Beta", "n2", "Medyan"), ("dy", "Temettü", "pc", "Piyasa değeriyle ağırlıklı")) if any(x.get(k) is not None for x in secs)],
                   secs, sort=["mcap", -1], cmd=f"MKT m={p.b.id} sec={{sector}}", limit=40, search=False, note="Getiriler piyasa değeriyle ağırlıklı, çarpanlar medyandır.")


def _sektor(c, p: Pazar, sec: str, s: dict) -> list:
    """Borsanın tek sektörü: harita, sanayi kolları, şirketler. s: sektörün özeti; kutular borsanın sektör tablosundaki satırla aynıdır."""
    xs = {a: x for a, x in p.sn.items() if (x.get("sector") or ("Diğer" if p.tr else "Sınıflanmamış")) == sec}
    if not xs:
        raise NoData(f"{p.b.country} borsasında bu sektörde şirket yok")
    c.sub = f"{p.b.name} · {sec}"
    top = sorted((kv for kv in xs.items() if cap(p, kv[1])), key=lambda kv: -(cap(p, kv[1]) or 0))
    sq, ad = Pazar(p.b, p.day, xs, p.pre), p.labels(a for a, _ in top[:120])
    ind = [] if p.tr else [y for y in yurtdisi.sectors(xs, "ind") if y["mcap"]]
    return [U.tiles([(l, s.get(k), "pct") for k, l in PER] + [("Piyasa değeri", s.get("mcap"), "big", p.ccy), ("Hisse", len(xs), "int"), ("Medyan F/K", s.get("fk"), "x"), ("Medyan ROE", s.get("roe"), "pc")]),
            U.row(U.tree("Şirketler", [{"l": ad[a], "sym": p.sym(a), "n": p.name(a), "g": x.get("ind") or sec, "w": cap(p, x), "c": x.get("pct"), "s": p.yaz(a)} for a, x in top[:120]], h=300, lo=-4, hi=4),
                  U.scatter("Kârlılık ve değerleme", [{"x": x["roe"], "y": x["fk"], "l": ad[a], "sym": p.sym(a), "n": p.name(a)} for a, x in top[:80] if x.get("roe") is not None and x.get("fk") is not None and -20 < x["roe"] < 80 and x["fk"] < 80], ("ROE", "pc"), ("F/K", "x"), h=300, note="Sağ alt köşe: kârlılığı yüksek, çarpanı düşük."), w=(3, 2)),
            U.table("Sanayi kolları", [U.col("sector", "Kol"), U.col("n", "Hisse", "int", nm=True), U.col("mcap", f"Değer, {p.ccy}", "big", nm=True, tip="Piyasa değeri")] + [U.col(k, l, "pct", heat=True) for k, l in PER] + [U.col("fk", "F/K", "x", tip="Medyan"), U.col("roe", "ROE", "pc", tip="Medyan")], ind, limit=20, search=False, sort=["mcap", -1]) if len(ind) > 1 else None,
            U.table("Şirketler", _cols(sq, False), [_sat(sq, a, x) for a, x in top] + [_sat(sq, a, x) for a, x in xs.items() if not cap(p, x)], sort=["mcap", -1], cmd="{sym} DES", limit=60, search=True, note=_not(p))]

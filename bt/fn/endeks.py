"""Dünya endeksleri: üyeler ve ağırlıklar (W türünün DES sayfası), endeksi ne oynattı (IMOV'un dünya tarafı ve MKT'deki kısa blok)."""
from __future__ import annotations

from typing import Dict, List, Optional

from ..core import cal, saat as S, tr
from ..core.db import mdb
from ..core.errors import NoData
from ..model import borsa, inst, uyelik
from ..model.uyelik import DEGER, FIYAT, Endeks
from . import ui as U
from ._ortak import detail, live_closes, med, rets
from ._pazar import SIM, Pazar, uye
from .ozet import other

PER = [("pct", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")]


def _bos(c, ix: Endeks) -> Pazar:
    """Üyelerin fotoğrafı; kaynak ve uyarı ekrana yazılır."""
    b = borsa.need(ix.ms[0])
    p = uye(c, Pazar(b, 0, {}, "US:" if b.id == "US" else "INT:"), ix.id)
    c.sub = ""
    return p


def nasil(ix: Endeks, a: uyelik.Agirlik) -> str:
    """Ağırlıkların nereden geldiği"""
    z = uyelik.info(ix.id)
    on = f" ({uyelik.label(z['won'])})" if z.get("won") else ""
    if a.how == FIYAT:
        s = "Fiyat ağırlıklı endeks: ağırlık hissenin fiyatının bütün üyelerin fiyat toplamına oranıdır"
        s += f"; en büyük {len(z['w'])} üyeninki Vikipedi'deki listeden{on}, kalanlarda endeksin fiyat katsayıları bilinmediği için yaklaşıktır" if z.get("w") else ""
    elif a.how == DEGER:
        s = "Ağırlıklar şirketlerin bütün piyasa değerinden hesaplanan yaklaşık değerlerdir; endeks yalnız halka açık payı sayar" + (f". Tek hissenin payı endeksin kuralındaki gibi en çok %{ix.cap:g}" if ix.cap else "")
    else:
        s = f"Ağırlıklar Vikipedi'deki listede yazanlar{on}, sonrası fiyatlarla taşınmış; yaklaşıktır"
    return s + (f". {a.miss} üyenin fiyatı ya da değeri bilinmiyor, hesaba girmiyor." if a.miss else ".")


def _eksik(ix: Endeks) -> str:
    ms = uyelik.info(ix.id).get("miss") or []
    return f" Şirket dizininde bulunmayan {len(ms)} üye tabloda yok: {', '.join(tr.shorten(x, 28).rstrip('.') for x in ms[:8])}{' ve ötekiler' if len(ms) > 8 else ''}." if ms else ""


def _saat(ix: Endeks, rows: List[dict]) -> Optional[str]:
    """Borsa açıkken üyelerin fiyatının alındığı saat. Endeksin değeri daha sık yenilenir; seans içindeki farkın bir kısmı bundandır."""
    if all(borsa.state(borsa.need(m))[0] != borsa.ACIK for m in ix.ms):
        return None
    ss = [r["sym"] for r in sorted(rows, key=lambda r: -r["w"])[:5]]
    at = mdb.val(f"SELECT MIN(fetched) FROM quotes WHERE sym IN ({','.join('?' * len(ss))})", *ss)
    return f"üye fiyatları {S.hm(at)}" if at else None


def _isabet(t: Optional[dict]) -> Optional[tuple]:
    return ("Hesabın isabeti", t["ex"], "pc", f"günde ort. {tr.fmt(t['mae'], 2)} puan sapma", "str",
            f"Son {len(t['d'])} seansta üyelerden hesaplanan günlük değişimin endeksin gerçek günlük değişimini ne kadar açıkladığı (R²). %100 birebir demektir; %95'in altındaysa katkılar kabaca doğrudur.") if t and t["ex"] is not None else None


def _uclar(rows: List[dict], n: int) -> List[dict]:
    """En çok yukarı ve en çok aşağı çeken n'er hisse; bir yönde n hisse yoksa yerini öteki yön doldurur. rows katkıya göre azalan sırada."""
    up, dn = [r for r in rows if r["pp"] > 0], [r for r in rows if r["pp"] < 0]
    i = max(n, 2 * n - len(dn))
    return up[:i] + dn[-max(n, 2 * n - len(up)):]


def _sektor(rows: List[dict], k: str) -> List[tuple]:
    g: Dict[str, float] = {}
    for r in rows:
        g[r["sector"]] = g.get(r["sector"], 0) + r[k]
    return sorted(g.items(), key=lambda t: -t[1])


def _gun(d: int) -> str:
    return "bugün" if d == cal.today() else tr.day(d, False)


def _bars(p: Pazar, rows: List[dict], lv0: Optional[float], title: str, **kw) -> dict:
    """Hisselerin katkısı: endeksin değeri izleniyorsa puan, yoksa yüzde puan"""
    ad = p.labels((r["code"] for r in sorted(rows, key=lambda r: -r["w"])), 18)
    return U.bars(title + ("" if lv0 else ", yüzde puan"), [ad[r["code"]] for r in rows], [{"name": "Puan" if lv0 else "Yüzde puan", "v": [r["pp"] / 100 * lv0 if lv0 else r["pp"] for r in rows]}], f="n1" if lv0 and lv0 > 500 else "n2", sign=True, cmds=[r["sym"] + " DES" for r in rows], **kw)


def _kim(p: Pazar) -> List[dict]:
    return [U.col("code", "Kod", "sym"), p.ad(), U.col("sector", "Sektör", nm=True)]


def katki(c) -> list:
    """IMOV, dünya endeksi"""
    ix = next((x for x in uyelik.every() if x.w == c.sym), None)
    if not ix or not uyelik.members(ix.id):
        var = ", ".join(x.name for x in uyelik.indexes())
        raise NoData(f"{c.r['name']} için üye listesi yok", uyelik.why_not(ix) if ix else f"Üyeleri bilinen endeksler: {var}." if var else "Endekslerin üye listeleri ilk yüklemeyle birlikte iner; gelince ekran kendiliğinden dolar.")
    k = c.opt("k", "Dönem", PER, "pct")
    q = c.quote()
    p = _bos(c, ix)
    a, m = uyelik.weights(ix.id), uyelik.moves(ix.id, k)
    rows = m["rows"]
    if not rows:
        raise NoData(f"{ix.name} üyelerinin katkısı hesaplanamıyor", "Bu borsadaki şirketlerin piyasa değeri kaynaklarda yok ya da daha inmedi." if not a.w else "Üyelerin bu dönem için geçmişi daha inmedi.")
    real, lv0 = uyelik.actual(ix.id, m["d"])
    if k != "pct":
        d, v = live_closes(c.sym, 0)
        real = rets(d, v).get(k)
        lv0 = q["px"] / (1 + real / 100) if real is not None and q["px"] else None
    t = uyelik.track(ix.id)
    for r in rows:
        r["pt"] = r["pp"] / 100 * lv0 if lv0 else None
    up, dn = sum(1 for r in rows if r["chg"] > 0), sum(1 for r in rows if r["chg"] < 0)
    top = sorted((r["w"] for r in rows), reverse=True)[:5]
    ss = _sektor(rows, "pp")
    sag = [U.bars("Yüzde puan katkısı, sektörler", [s for s, _ in ss], [{"name": "Katkı", "v": [v for _, v in ss]}], f="n2", horiz=True, sign=True, cmds=[f"MKT m={p.b.id} sec={s}" for s, _ in ss])]
    if t:
        x = y = 100.0
        A, B = [], []
        for u, w in zip(t["real"], t["calc"]):
            x, y = x * (1 + u / 100), y * (1 + w / 100)
            A.append(x)
            B.append(y)
        sag.append(U.line(f"Hesap tutuyor mu? Son {len(A)} seans", [U.series(ix.name, t["d"], A, color=1), U.series("Üyelerden hesaplanan", t["d"], B, color=2, dash=True)], f="n1", h=190, ranges=False,
                          note="Başlangıç 100. Kesikli çizgi, bugünkü üyelerin bugünkü ağırlıklarla geriye doğru hesaplanan değeri; iki çizgi ne kadar yakınsa katkılar o kadar güvenilirdir." + (" Bu endeks dağıtılan temettüyü de sayar, hesaplanan saymaz." if inst.gross(c.sym) else "")))
    eski = "Üyeler ve ağırlıklar bugünkülerdir: dönem içinde giren ve çıkan şirketler hesaba girmez, dönem uzadıkça iki değişim birbirinden uzaklaşır." + (" Bu endeks dağıtılan temettüyü de sayar, hesaplanan saymaz." if inst.gross(c.sym) else "")
    out = [U.tiles([("Endeks değişimi", real, "pct", _gun(m["d"]) if k == "pct" else None, "str"), ("Üyelerden hesaplanan", m["calc"], "pct", _saat(ix, rows) if k == "pct" else None, "str", nasil(ix, a)), ("Yükselen", up, "int"), ("Düşen", dn, "int"), ("İlk 5 hissenin payı", sum(top), "pc"), _isabet(t)]),
           U.note(eski, "info") if k != "pct" else None,
           U.row([_bars(p, _uclar(rows, 12), lv0, "Puan katkısı, hisseler" if lv0 else "Katkı, hisseler", horiz=True)], sag)]
    out.append(U.table("Bütün üyeler", _kim(p) + [U.col("w", "Ağırlık", "pc", dec=2, nm=True, tip=nasil(ix, a)), U.col("chg", "Değişim" if k == "pct" else dict(PER)[k], "pct", tip="Fiyat değişimi, temettü hariç"), U.col("pt", "Katkı, puan", "chg") if lv0 else None, U.col("pp", "Katkı, yüzde puan", "chg", dec=3)],
                       [dict(r, code=U.link(r["code"], r["sym"])) for r in rows], sort=["pp", -1], cmd="{sym} DES", limit=40, search=True, note=nasil(ix, a) + _eksik(ix)))
    return out


@detail("W")
def des(c):
    """Dünya endeksi: fiyat, getiri, üyeler ve ağırlıkları"""
    out = other(c)
    ix = next((x for x in uyelik.every() if x.w == c.sym), None)
    if not ix:
        return out
    if not uyelik.members(ix.id):
        return out + [U.note(f"{ix.name} üye listesi elde yok: {uyelik.why_not(ix)}", "info")]
    p = _bos(c, ix)
    a, m = uyelik.weights(ix.id), uyelik.moves(ix.id)
    real, lv0 = uyelik.actual(ix.id, m["d"])
    by = {r["code"]: r["pp"] for r in m["rows"]}
    top = sorted(a.w.values(), reverse=True)
    xs = list(p.sn.values())
    up, dn = sum(1 for x in xs if (x.get("pct") or 0) > 0), sum(1 for x in xs if (x.get("pct") or 0) < 0)
    sec = _sektor([{"sector": x.get("sector") or "Sınıflanmamış", "w": a.w[k]} for k, x in p.sn.items() if k in a.w], "w")
    rows = [{"code": U.link(k, p.sym(k)), "sym": p.sym(k), "name": p.name(k), "sector": x.get("sector"), "w": a.w.get(k), "px": x.get("px"), "_d": p.dec(k), "pct": x.get("pct"), "pt": by[k] / 100 * lv0 if k in by and lv0 else None, "m1": x.get("m1"), "ytd": x.get("ytd"), "y1": x.get("y1"), "mcap": x.get("mcap"), "fk": x.get("fk"), "dy": x.get("dy")} for k, x in p.sn.items()]
    ccy = SIM.get(p.b.ccy, p.b.ccy)
    has = lambda k: any(r[k] is not None for r in rows)
    mine = [U.tiles([("Üye", len(uyelik.members(ix.id)), "int", "haritada gör", "str", None, f"IMAP {ix.id}"), ("Yükselen / düşen", f"{up} / {dn}", "str", _gun(m["d"]), "str", None, f"MOST {ix.id}"),
                     ("Üyelerden hesaplanan", m["calc"], "pct", f"gerçekleşen {tr.pct(real, 2, True)}" if real is not None else None, "str", nasil(ix, a), f"{c.sym} IMOV") if m["rows"] else None,
                     _isabet(uyelik.track(ix.id)), ("En büyük 10 üyenin payı", sum(top[:10]), "pc") if len(top) > 20 else ("En büyük 5 üyenin payı", sum(top[:5]), "pc") if top else None, ("Medyan F/K", med(x.get("fk") for x in xs), "x"), ("Medyan 1 yıl", med(x.get("y1") for x in xs), "pct")])]
    if m["rows"]:
        mine.append(U.row(_bars(p, _uclar(m["rows"], 7), lv0, f"Endekse puan katkısı, {_gun(m['d'])}" if lv0 else f"Endekse katkı, {_gun(m['d'])}", horiz=True), U.bars("Sektörlerin payı", [s for s, _ in sec], [{"name": "Pay", "v": [v for _, v in sec]}], f="pc", horiz=True), w=(3, 2)))
    mine.append(U.table(f"{ix.name} üyeleri", _kim(p) + [U.col("w", "Ağırlık", "pc", dec=2, tip=nasil(ix, a)) if a.w else None, U.col("px", "Fiyat", "px"), U.col("pct", "%", "pct", heat=True), U.col("pt", "Katkı, puan", "chg") if lv0 and has("pt") else None]
                        + [U.col(k, l, "pct", heat=True, nm=True) for k, l in (("m1", "1 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")) if has(k)] + [U.col("mcap", f"Piyasa değeri, {ccy}", "big") if has("mcap") else None, U.col("fk", "F/K", "x") if has("fk") else None, U.col("dy", "Temettü", "pc", nm=True) if has("dy") else None],
                        rows, sort=["w" if a.w else "mcap", -1], cmd="{sym} DES", limit=25, search=True, note=(nasil(ix, a) if a.w else "Bu borsada şirketlerin piyasa değeri kaynaklarda yok ya da daha inmedi; ağırlık ve katkı hesaplanamıyor.") + _eksik(ix)))
    out[2:2] = mine
    return out


def kisa(p: Pazar) -> Optional[dict]:
    """MKT: borsanın ana endeksini en çok yukarı ve aşağı çekenler, sektörlerin katkısı"""
    ix = (uyelik.by_sym(p.b.idx) if p.b.idx else None) or next(iter(uyelik.indexes(p.b.id)), None)
    m = uyelik.moves(ix.id) if ix else None
    if not ix or not m or len(m["rows"]) < 10:
        return None
    a = uyelik.weights(ix.id)
    q = p._replace(sn=a.sn)
    _, lv0 = uyelik.actual(ix.id, m["d"])
    ss = _sektor(m["rows"], "pp")
    return U.row(_bars(q, _uclar(m["rows"], 6), lv0, f"{ix.name}: en çok yukarı ve aşağı çekenler, {_gun(m['d'])}", horiz=True, note="Ağırlıklar yaklaşık. Bütün üyeler: " + ("IMOV " if ix.w else "MOST ") + ix.id),
                 U.bars(f"{ix.name}: sektörlerin katkısı, yüzde puan", [s for s, _ in ss], [{"name": "Katkı", "v": [v for _, v in ss]}], f="n2", horiz=True, sign=True, cmds=[f"MKT m={p.b.id} sec={s}" for s, _ in ss]), w=(3, 2))

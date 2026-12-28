"""GUN: seçilen işlem gününün özeti."""
from __future__ import annotations

import datetime as dt
from typing import List

from .. import dil
from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import NoData
from ..model import ca, gun, inst
from . import fn
from . import ui as U
from ._ortak import kap_items


AY_SAY = {"1": "3 aylık", "2": "6 aylık", "3": "9 aylık", "4": "yıllık"}


def _day(c) -> int:
    """Komuttaki ya da denetimdeki tarih; işlem günü değilse önceki işlem günü."""
    v = c.p.get("d") or next((a for a in c.args if any(x.isdigit() for x in a)), "")
    try:
        ds = gun.days()
        if not ds:
            raise NoData("Bültenlerin geçmişi henüz yeterince yüklenmedi")
        if not v:
            return ds[-1]
        n = tr.ymd(v)
        if n < ds[0]:
            c.warn(f"Bu ekran {tr.day(ds[0])} gününe kadar geri gidebiliyor; o gün gösteriliyor.")
        elif n > ds[-1]:
            c.warn(f"Son resmi bülten {tr.day(ds[-1])} gününe ait.")
        return gun.pick(n)
    except ValueError:
        c.warn(f"“{v}” tarih olarak okunamadı; son gün gösteriliyor. Örnek: 19.03.2025")
        return gun.days()[-1]


def _flags(x: dict, e: dict, acts: List[str]) -> str:
    """Hareketin yanına konan kısa işaretler."""
    t = list(acts)
    if x["top"]:
        t.append("tavan")
    if x["bot"]:
        t.append("taban")
    if x["hi"]:
        t.append("52 hafta zirvesi")
    if x["lo"]:
        t.append("52 hafta dibi")
    if x["idle"]:
        t.append("aradan sonra ilk işlem")
    if e.get("halt"):
        t.append("devre kesici" + (f" {e['halt']} kez" if e["halt"] > 1 else ""))
    return ", ".join(t + e.get("tags", []))


@fn("GUN", "Günün özeti", "Piyasa", alias=("BRIEF",), topics=("eod", "kap"), refresh=300, desc="Seçtiğin işlem gününde ne oldu: endeks, sektörler, olağan dışı hareketler ve nedenleri, bildirimler, dünya", ex="GUN 19.03.2025")
def ozet(c):
    """Geçmiş günlerde endeks üyeleri ve dolaşım oranları bugünküdür; bu yüzden eski bir günün puan katkısı yaklaşıktır. Hareketin büyüklüğü (σ), değişimin hissenin önceki 60 gündeki günlük oynaklığına oranıdır.
    Bildirim sütunu, önceki kapanıştan o günün kapanışına kadar KAP'a düşen önemli bildirimi gösterir; o gün yoksa son üç işlem gününün önemlisi tarihiyle yazılır. Bildirim, hareketin kesin nedeni değildir."""
    ds = gun.days()
    d = _day(c)
    i = ds.index(d)
    go = lambda j: tr.iso(ds[j]).replace("-", "") if 0 <= j < len(ds) else None
    c.controls.append({"id": "d", "label": "Gün", "type": "date", "value": str(d), "prev": go(i - 1), "next": go(i + 1), "min": tr.iso(ds[0]), "max": tr.iso(ds[-1])})
    c.sub = f"{tr.day(d)} {gun.weekday(d)}" + (", yarım gün" if cal.is_half_day(d) else "")
    if gun.gap(d):
        c.warn(f"{tr.day(cal.prev_trading_day(d))} gününün bülteni eksik; değişimler {tr.day(gun.gap(d))} kapanışına göredir.")
    c.src("Borsa İstanbul", d, "eod" if i == len(ds) - 1 else "")
    xs = gun.stocks(d)
    caps = gun.float_caps(xs)
    ix, tv = gun.index_day("XU100", d), gun.turnover(d)
    secs = gun.sectors(xs, caps)
    ms = mdb.col("SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL")
    pts = gun.contributions(xs, caps, ms, ix["prev"]) if ix else []
    wd = gun.world(d)
    ks = gun.notices(d)
    groups = gun.by_group(ks)
    ex = gun.exchange(d)
    acts = {}
    for e in gun.actions(d, d):
        acts.setdefault(e["code"], []).append(ca.text(e))
    liq = [k for k, x in xs.items() if (x["avg"] or 0) >= gun.LIQUID and x["z"] is not None]
    mv = sorted(liq, key=lambda k: -abs(xs[k]["z"]))
    up, dn = [k for k in mv if xs[k]["ret"] > 0][:14], [k for k in mv if xs[k]["ret"] < 0][:14]
    pick = [k for k in mv if k in up or k in dn]
    why = gun.reasons(d, pick) if gun.covered(d) else {}
    if ks:
        c.src("KAP", d)

    def news(k):
        r = (why.get(k) or [None])[0]
        if not r:
            return None
        t = (r["summary"] or r["subject"]).strip()
        if r["subject"] == "Finansal Rapor":
            t = "Finansal rapor" + (f", {r['year']} {AY_SAY[str(r['period'])]}" if r["year"] and str(r["period"]) in AY_SAY else "")
        more = len([q for q in why[k] if not q["old"]]) - 1
        it = kap_items([r])[0]
        ham = (lambda x: x) if r["subject"] == "Finansal Rapor" else dil.Ham          # şirketin kendi başlığı
        return U.cell(ham((f"{dil.t(tr.day(r['d'], False))}: " if r["old"] else "") + tr.shorten(t, 90) + (f" (+{more})" if more > 0 else "")), "" if len(t) <= 90 else ham(t), "mute" if r["old"] else "", cmd=it.get("cmd"), url=it.get("url"))
    rows = [{"code": k, "name": (inst.get("EQ:" + k) or {}).get("name"), "ret": xs[k]["ret"], "z": abs(xs[k]["z"]), "rvol": xs[k]["rvol"], "val": xs[k]["val"], "flag": _flags(xs[k], ex.get(k, {}), acts.get(k, [])), "why": news(k)} for k in pick]
    w = {x["sym"]: x for x in wd}
    tile = lambda s, n, f="px": (n, w[s]["px"], "n2" if f == "px" else f, *((w[s]["ret"], "bp" if s.startswith("RT:") else "pct", None) if w[s]["d"] == d else (f"{tr.day(w[s]['d'], False)} kapanışı", "str", "O gün işlem yoktu")), f"{s} GP") if s in w else None
    out = [U.tiles([("XU100", ix["px"], "n2", ix["ret"], "pct", None, "XU100 GP") if ix else None, ("İşlem hacmi", tv["val"], "big", f"yarım gün; tam gün ort. {tr.big(tv['avg'])}", "str", "Altta: önceki 20 günün ortalaması. Yarım günde seans 12:40'ta biter, tam günle kıyaslanmaz") if cal.is_half_day(d) and tv["avg"] else
                    ("İşlem hacmi", tv["val"], "big", f"ort. {tr.pct(abs(tv['val'] / tv['avg'] - 1) * 100, 0)} {'üstünde' if tv['val'] > tv['avg'] else 'altında'}" if tv["avg"] else None, "str", "Altta: önceki 20 günün ortalamasına göre"),
                    ("Yükselen / düşen", f"{sum(1 for x in xs.values() if x['ret'] > 0)} / {sum(1 for x in xs.values() if x['ret'] < 0)}", "str", None, None, None, "BRD"),
                    tile("FX:USDTRY", "Dolar/TL"), tile("CMD:GRAMALTIN", "Gram altın"), tile("RT:TR10Y", "10 yıllık TL faizi", "pc"), tile("W:SPX", "S&P 500"), tile("CMD:BRENT", "Brent")])]
    lines = gun.story(d, ix, tv, xs, secs, pts, wd, groups, [f"{k} ({tr.pct(xs[k]['ret'], 2, True)})" for k in mv[:4]])
    chg = [U.col("ret", "Gün", "pct"), U.col("w1", "1 hafta", "pct"), U.col("m1", "1 ay", "pct"), U.col("ytd", "Yılbaşı", "pct"), U.col("y1", "1 yıl", "pct")]
    idx = U.table("BIST endeksleri", [U.col("code", "Kod", "sym"), U.col("name", "Endeks", nm=True), U.col("px", "Kapanış", "n2")] + chg, gun.indices(d), nosort=True, search=False, cmd="{code} GP")
    out.append(U.row([U.text("Ne oldu", "\n\n".join(lines)), idx], U.bars("Sektörler", [s["sector"] for s in secs], [{"name": "Değişim", "v": [s["ret"] for s in secs]}], f="pct", horiz=True, sign=True, cmds=[f"SEKT {s['sector']}" for s in secs], note="Dolaşımdaki değerle ağırlıklı."), w=(1, 1)))
    out.append(U.table("Olağan dışı hareketler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("ret", "Gün", "pct", heat=True), U.col("z", "σ", "n1", tip="Hareketin büyüklüğü ÷ hissenin önceki 60 gündeki günlük oynaklığı"),
                                                    U.col("rvol", "Hacim", "x", dec=1, tip="O günkü hacim ÷ önceki 20 günün ortalaması"), U.col("val", "İşlem, TL", "big"), U.col("flag", "İşaretler"), U.col("why", "KAP'ta") if gun.covered(d) else None], rows, sort=["z", -1], limit=16, cmd="{code} DES",
                       note=f"Ortalama günlük hacmi en az {tr.big(gun.LIQUID, 0)} TL olan hisseler." + ("" if gun.covered(d) else " Bu günün KAP bildirimleri henüz bilgisayarda değil.")))
    e = sorted(sorted(pts, key=lambda r: -abs(r["pt"]))[:20], key=lambda r: -r["pt"])
    wcols = [U.col("n", "Ad"), U.col("px", "Kapanış", "px"), U.col("ret", "Gün"), U.col("w1", "1 hafta"), U.col("m1", "1 ay"), U.col("ytd", "Yılbaşı")]
    wrows = [{"n": U.link(x["sym"], x["sym"], x["name"]) if x["d"] == d else U.cell(x["name"], f"{tr.day(x['d'])} kapanışı", sym=x["sym"]), "px": x["px"], "_d": (inst.get(x["sym"]) or {}).get("meta", {}).get("dec", 2),
              **{k: U.cell(x[k], f="bp" if x["kind"] == "RT" else "pct") if x[k] is not None else None for k in ("ret", "w1", "m1", "ytd")},
              **({"ret": U.cell("vade geçişi", "Seri bugün bir sonraki vadeye geçti; önceki günün kapanışı başka vadeye ait, karşılaştırılamaz", "mute")} if x["roll"] and x["ret"] is None else {})} for x in wd]
    out.append(U.row(U.bars("XU100'e puan katkısı", [r["code"] for r in e], [{"name": "Puan", "v": [r["pt"] for r in e]}], f="n1", horiz=True, sign=True, cmds=[r["code"] + " DES" for r in e],
                            note=f"Üyelerden hesaplanan toplam {tr.fmt(sum(r['pt'] for r in pts), 1, True)}, gerçek değişim {tr.fmt(ix['px'] - ix['prev'], 1, True)} puan.") if ix and pts else U.note("O günün endeks verisi yok"),
                     U.table("Dünya ve döviz", [dict(q, al="r") if q["id"] != "n" else q for q in wcols], wrows, nosort=True, search=False, note="Faizde değişimler baz puandır." + (" Günü boş olan piyasa o gün kapalıydı." if any(x["d"] != d for x in wd) else "")), w=(1, 1)))
    sh, fo = gun.shorts(d, xs), gun.foreign(d)
    kw = dict(search=False, nosort=True, cmd="{code} DES")
    fcol = [U.col("code", "Kod", "sym"), U.col("v", "Yabancı payı", "pc", dec=2), U.col("x", "Değişim, puan", "chg", dec=2)]
    out.append(U.row(U.table("Açığa satış payı", [U.col("code", "Kod", "sym"), U.col("ret", "Gün", "pct"), U.col("ss", "Açığa satış, TL", "big"), U.col("share", "Hacme oranı", "pc"), U.col("avg", "20 gün ort.", "pc")], sh, empty="Açığa satış verisi yok", **kw),
                     U.table("Yabancı payı artanlar", fcol, [{"code": a, "v": b, "x": x} for a, b, x in fo["up"]], **kw) if fo else None,
                     U.table("Yabancı payı azalanlar", fcol, [{"code": a, "v": b, "x": x} for a, b, x in fo["dn"]], **kw) if fo else None, w=(5, 4, 4) if fo else None))
    if acts:
        out.append(U.table("Uygulanan sermaye işlemleri", [U.col("code", "Kod", "sym"), U.col("name", "Ad", nm=True), U.col("t", "İşlem"), U.col("ret", "Gün", "pct", tip="İşleme göre düzeltilmiş")],
                           [{"code": k, "name": (inst.get("EQ:" + k) or {}).get("name"), "t": ", ".join(v), "ret": (xs.get(k) or {}).get("ret")} for k, v in acts.items()], **kw))
    if ks:
        top = [r for r in ks if gun.SUBJECT.get(r["subject"], ("", 0))[1] >= 4 and (r["summary"] or r["subject"] == "Finansal Rapor")]
        top.sort(key=lambda r: -caps.get(r["codes"].split(",")[0], 0))
        out.append(U.row(U.items("Önemli bildirimler, büyük şirketler önce", kap_items(top[:60]), days=False, limit=18),
                         U.table("Bildirimler, konusuna göre", [U.col("g", "Konu"), U.col("n", "Bildirim", "int"), U.col("k", "Şirket", "int")], [{"g": g, "n": n, "k": k} for g, n, k in groups], search=False, nosort=True), w=(3, 1)))
    if i == len(ds) - 1:
        nx = gun.actions(d + 1, tr.ymd(tr.to_date(d) + dt.timedelta(days=10)))
        if nx:
            out.append(U.table("Önümüzdeki 10 günde uygulanacaklar", [U.col("d", "Gün", "date"), U.col("code", "Kod", "sym"), U.col("name", "Ad", nm=True), U.col("t", "İşlem")], [{"d": e["d"], "code": e["code"], "name": (inst.get("EQ:" + e["code"]) or {}).get("name"), "t": ca.text(e)} for e in nx], **kw))
    return out

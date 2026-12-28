"""DES: her türden enstrümanın özet ekranı."""
from __future__ import annotations

import re
from typing import List, Optional

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..model import ca, etf, fin, hukum, inst, kapx, market, metrics, quotes
from . import fn
from . import _hukum, _yabanci, ui as U          # noqa: F401  yabancı hissenin DES'i orada kayıtlı
from .etf import fon
from ._ortak import ANY, DETAIL, ago, cizgiler, detail, kap_items, kap_of, med, price_chart, returns_table, stats_kv, yon
from .gelir import kucuk


@fn("DES", "Özet", "Hisse", kinds=ANY, alias=("OZET", "Q", "BQ"), topics=("quotes", "eod", "snap", "kap"), refresh=60, expr_ok=True, desc="Fiyat, piyasa değeri, çarpanlar, getiriler, bilanço özeti, bildirimler; her tür sembol için", ex="THYAO DES")
def des(c):
    """Hissede ekran altı yanıtla başlar: ucuz mu, büyüyor mu, sağlam mı, kim alıyor, riski ne, sırada ne var. Her yanıt sabit eşikli bir kuraldan çıkar; eşik, yanıtın üstüne gelince yazar.
    Yanıtların dayandığı sayılar “Neye göre?” tablosundadır: şirketin kendisi, benzerleri, kendi geçmişi ve borsasının medyanı yan yana. Benzer, aynı işi yapan ve büyüklüğü yakın şirkettir.
    BIST'te getiriler temettü dahildir ve TL, dolar, gram altın ile enflasyondan arındırılmış olarak ayrı ayrı verilir. ABD ve dünya hisselerinde getiriler hissenin kendi parası, dolar ve TL iledir.
    Endeks, döviz, emtia, faiz, kripto ve fonda üç yanıt vardır: kendi geçmişine göre nerede, ne kadar oynak, neyle birlikte hareket ediyor."""
    k = c.r["kind"]
    if k == "X":
        c.title = "İfade"
        return [price_chart(c.sym, c.sym), returns_table(c, c.sym, "X", ""), U.kv("İstatistik", stats_kv(c.sym))]
    if etf.is_fund(c.r) or k in UC:
        out = fon(c) if etf.is_fund(c.r) else (DETAIL.get(k) or other)(c)
        return [_hukum.uc(c.r, c.quote(), next((b for b in out if b and b.get("title") == "Getiri"), None))] + out
    return (DETAIL.get(k) or other)(c)


UC = ("IDX", "W", "FX", "CMD", "RT", "CRY", "ETF", "FON")


NEXT = {"XI_29": ("fk", "fd_favok", "pddd", "roe", "ebitdam", "nde", "g_rev", "dy"), "UFRS": ("fk", "pddd", "roe", "nim", "cor", "cir", "g_net", "dy"), "UFRS_K": ("fk", "pddd", "roe", "comb", "loss", "g_rev", "g_net", "dy"), "XI_29K": ("fk", "pddd", "roe", "npl", "eqa", "g_rev", "g_net", "dy")}


@detail("EQ")
def equity(c):
    code, r = c.code, c.r
    q = c.quote()
    _, sn = market.snap(True)
    me = sn.get(code, {})
    out: List[Optional[dict]] = []
    f = None
    m = {"r": {}, "n": None, "note": ""}
    try:
        m = metrics.current(code, q, prices=quotes.market())
        f = m["f"]
        c.src("İş Yatırım", None, "", f"mali tablo {fin.label(f.last)}")
        for x in f.odd:
            c.warn(x)
    except (FetchError, UserError) as e:
        c.warn(f"Mali tablo okunamadı: {e.message() if isinstance(e, FetchError) else e}")
    x = q["extra"]
    fl = x.get("free_shares") / x["capital"] * 100 if x.get("free_shares") and x.get("capital") else None
    ev = [(e["d"], ca.text(e), "mute") for e in ca.events(code) if e["d"] <= cal.today()]
    who = kapx.profile(r["meta"].get("link"))
    g = returns_table(c, c.sym, "EQ", "TRY")
    v = hukum.Veri(r, f, m["r"] or None, q["px"])
    out.append(_hukum.alti(v, q, g))
    out.append(U.row(
        price_chart(c.sym, "Fiyat, bölünme düzeltilmiş", marks=ev, h=300, ek=cizgiler(ev, a=ago(days=366))),
        _hukum.kiyas(v, NEXT.get(f.grp if f else "", ("fk", "pddd", "dy")) + ("beta",), q), w=(3, 2)))
    out.append(g)
    out.append(U.row(_fin_table(f) if f else None,
                     {"t": "stack", "blocks": [U.kv("Günün işlemleri", [("Önceki kapanış", q["prev"], "px", "Temettü ya da bölünme günündeyse düzeltilmiş"), ("Açılış", q["o"], "px"), ("En yüksek", q["h"], "px"), ("En düşük", q["l"], "px"), ("Tavan", x.get("limit_up"), "px"), ("Taban", x.get("limit_down"), "px"),
                                                                        ("İşlem hacmi", q["val"], "big", "TL"), ("Lot", q["vol"], "big"), ("Hacim / 20 gün ort.", me.get("rvol"), "x")], cols=2),
                                               U.kv("Aralık ve risk", stats_kv(c.sym) + [("RSI 14", me.get("rsi"), "n0")], cols=2)]}, w=(3, 2) if f else None))
    out += kucuk(c)
    pu = [(market.SCORE[k][0], me.get(k)) for k in market.SCORE if me.get(k) is not None]
    out.append(U.row(U.text("Ne iş yapar", who["about"], note="Şirketin KAP'taki kendi tanımından") if who.get("about") else None,
                     U.bars("Puan: aynı tablo türündeki şirketler arasında yüzdelik", [a for a, _ in pu], [{"name": "Puan", "v": [b for _, b in pu]}], f="n0", horiz=True, lo=0, hi=100, refs=[(50, "medyan")], cmds=[f"{code} SKOR"] * len(pu)) if pu else None, w=(3, 2) if pu and who.get("about") else None))
    idx = mdb.tuples("SELECT i.code,i.name FROM members m JOIN inst i ON i.kind='IDX' AND i.code=m.idx WHERE m.code=? AND m.d1 IS NULL", code)
    pri = {k: i for i, k in enumerate(("XU030", "XU050", "XU100", "XU500", "XUTUM"))}
    idx = [k for k, _ in sorted(idx, key=lambda t: (pri.get(t[0], 9), t[0]))]
    own = [("Yabancı payı", me.get("yab"), "pc", "Halka açık paylarda", "", f"{code} YAB"), ("Bir ayda değişim", me.get("yab_m"), "pp"), ("Halka açıklık", fl, "pc"), ("Ödenmiş sermaye", x.get("capital") or metrics.capital(code), "big", "TL, pay sayısına eşittir"),
           ("Açığa satış payı, 20 gün", me.get("ss20"), "pc", "Açığa satış tutarı ÷ işlem tutarı", "", f"{code} ACS"), ("Hedef fiyat", me.get("tp"), "px", f"İş Yatırım, {tr.day(me['tp_d'])}" if me.get("tp_d") else "", "", f"{code} ANR"), ("Hedefe uzaklık", me.get("tp_up"), "pct"),
           ("Son temettü", *_last_div(code)), ("Sektör", r["sector"], "str", "", "", f"SEKT {r['sector']}" if r["sector"] else ""), ("Pazar", {"Z": "Yıldız Pazar", "N": "Ana Pazar"}.get(r["grp"], r["grp"]), "str")]
    meta = r["meta"]
    out.append(U.row(
        U.items("KAP bildirimleri", kap_items(kap_of(code, 9), False), empty="Yerel kayıtta bildirim yok", days=True),
        {"t": "stack", "blocks": [U.kv("Sahiplik ve beklenti", own, cols=1), U.kv("Şirket", [t for t in [("Unvan", meta.get("title")), ("Merkez", meta.get("city")), ("Kuruluş", who.get("founded"), "date", "Ticaret siciline tescil günü"), ("Site", U.cell(re.sub("^https?://(www[.])?", "", who["site"]), url=who["site"]) if who.get("site") else None), ("Bağımsız denetçi", meta.get("auditor")), ("Borsada ilk gün", mdb.val("SELECT MIN(d) FROM bars WHERE inst=?", r["id"]) if (r["first_d"] or 0) > 20151130 else None, "date"), ("Endeksler", ", ".join(idx[:12]) or None)] if t[1]], cols=1)]}, w=(3, 2)))
    return out


def _gunu(q: dict) -> str:
    """Kutunun başlığı: seans günüyse “Bugün”, hafta sonu ve tatilde kapanışın günü."""
    return "Bugün" if not q["d"] or q["d"] == cal.today() else tr.day(q["d"])


def _f(v, f):
    return "–" if v is None else tr.fmt(v, 1) + "x" if f == "x" else ("+" if f == "pct" and v > 0 else "−" if v < 0 else "") + "%" + tr.fmt(abs(v), 1)


def _last_div(code):
    ds = metrics.dividends(code, 0, 99999999)
    if not ds:
        return None, "str", "2001'den beri nakit temettü kaydı yok"
    return ds[-1]["gross"], "n2", f"Brüt TL, bugünkü pay sayısına göre · {tr.day(ds[-1]['d'])}", "", f"{code} DVD"


def _fin_table(f: "fin.Fin") -> dict:
    """Son yedi çeyreğin ana kalemleri, son dönemin parasıyla."""
    ps = f.axis("q", 7)
    keys = {"XI_29": (("rev", "Satış"), ("ebitda", "FAVÖK"), ("net", "Net kâr"), ("fcf", "Serbest nakit akımı"), ("netdebt", "Net borç"), ("eq", "Özkaynak")), "UFRS": (("nii", "Net faiz geliri"), ("fee", "Komisyon"), ("net", "Net kâr"), ("loans", "Krediler"), ("deposits", "Mevduat"), ("eq", "Özkaynak")),
            "UFRS_K": (("prem", "Kazanılmış prim"), ("net", "Net kâr"), ("eq", "Özkaynak")), "XI_29K": (("rev", "Gelir"), ("net", "Net kâr"), ("eq", "Özkaynak"))}[f.grp]
    rows = []
    for k, n in keys:
        r = {"n": n, "_f": "big"}
        for p in ps:
            r[str(p)] = f.get(k, p, "q", "reel")
        r["g"] = yon(k, {"v": f.growth(k, f.last, "q", "reel"), "f": "pct"})
        vs = [r[str(p)] for p in ps]
        r["s"] = yon(k, vs)
        if any(v is not None for v in vs):
            rows.append(r)
    return U.table("Çeyreklik bilanço özeti", [U.col("n", "TL")] + [U.col(str(p), fin.label(p), "big") for p in ps] + [U.col("g", "Yıllık", "pct", tip="Geçen yılın aynı çeyreğine göre, enflasyondan arındırılmış"), U.col("s", "Eğilim", "spark")], rows, nosort=True, search=False, note=f.note("reel"), cmd=f"{f.code} FA")


@detail("IDX")
def index(c):
    code = c.code
    q = c.quote()
    ms = mdb.col("SELECT code FROM members WHERE idx=? AND d1 IS NULL", code)
    _, sn = market.snap(True)
    rows = []
    fl = market.float_caps(ms)
    tot = sum(v for v in fl.values() if v) or 0
    for m in ms:
        x = sn.get(m)
        if not x:
            continue
        w = (fl.get(m) or 0) / tot * 100 if tot else None
        rows.append({"code": m, "name": (inst.get("EQ:" + m) or {}).get("name"), "px": x.get("px"), "pct": x.get("pct"), "w": w, "ctr": w * x["pct"] / 100 * (q["prev"] or 0) / 100 if w and x.get("pct") is not None and q["prev"] else None, "val": x.get("val"), "mcap": x.get("mcap_s"), "fk": x.get("fk"), "pddd": x.get("pddd"), "ytd": x.get("ytd"), "y1": x.get("y1")})
    up, dn = sum(1 for r in rows if (r["pct"] or 0) > 0), sum(1 for r in rows if (r["pct"] or 0) < 0)
    st = stats_kv(c.sym)
    out = [U.row(price_chart(c.sym, "Endeks"), U.kv(_gunu(q), [("Önceki kapanış", q["prev"], "px"), ("Açılış", q["o"], "px"), ("En yüksek", q["h"], "px"), ("En düşük", q["l"], "px"), ("Yükselen / düşen", f"{up} / {dn}" if rows else None), ("Toplam işlem hacmi", sum(r["val"] or 0 for r in rows) or None, "big"),
                                                        ("Medyan F/K", med(r["fk"] for r in rows), "x"), ("Medyan PD/DD", med(r["pddd"] for r in rows), "x")] + st, cols=2), w=(3, 2)), returns_table(c, c.sym, "IDX", "TRY")]
    if rows:
        s = sorted((r for r in rows if r["ctr"] is not None), key=lambda r: r["ctr"])
        e = (s[-8:][::-1] + s[:8][::-1]) if len(s) > 16 else s[::-1]
        out.append(U.bars(f"Endekse puan katkısı, {_gunu(q).replace('B', 'b')}", [r["code"] for r in e], [{"name": "Puan", "v": [r["ctr"] for r in e]}], f="n1", sign=True, h=190, cmds=[r["code"] + " DES" for r in e], note="Katkı = ağırlık × değişim × önceki kapanış. Ağırlık fiili dolaşımdaki piyasa değerinden tahmin edilir; resmi ağırlıkta üst sınır ve katsayı da vardır."))
        out.append(U.table("Üyeler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct"), U.col("w", "Ağırlık", "pc", tip="Fiili dolaşımdaki piyasa değerinden tahmin", dec=2), U.col("ctr", "Katkı, puan", "chg"), U.col("val", "Hacim", "big"), U.col("mcap", "Piyasa değeri", "big"), U.col("fk", "F/K", "x"), U.col("pddd", "PD/DD", "x"), U.col("ytd", "Yılbaşı", "pct"), U.col("y1", "1 yıl", "pct")], rows, sort=["w", -1], cmd="{code} DES"))
    return out


def other(c):
    """Dünya endeksi, döviz, emtia, faiz, kripto, borsa fonu."""
    r, k = c.r, c.r["kind"]
    q = c.quote()
    x = q["extra"]
    day = [("Önceki kapanış", q["prev"], "px"), ("Açılış", q["o"], "px"), ("En yüksek", q["h"], "px"), ("En düşük", q["l"], "px"), ("Hacim", q["vol"], "big"), ("Alış", q["bid"], "px"), ("Satış", q["ask"], "px")]
    if k == "RT":
        day = [("Önceki kapanış", q["prev"], "n3"), ("Değişim", (q["chg"] or 0) * 100 if q["chg"] is not None else None, "bp"), ("Kupon", x.get("coupon"), "n3"), ("Vade", x.get("maturity")), ("Fiyat", x.get("bond_px"), "n3")]
    day = [t for t in day if t[1] is not None]
    out = [U.row(price_chart(c.sym, r["name"], years=30), U.kv(_gunu(q), day + stats_kv(c.sym) + [("Para birimi", r["ccy"]), ("Grup", r["grp"] or None)] + ([("Getiri", "temettü dahil", "str", "Bu endeks dağıtılan temettüyü yeniden yatırılmış sayar; yalnız fiyatı izleyen endekslerden yılda birkaç puan yüksek çıkar")] if inst.gross(c.sym) else []), cols=2, dec=q["dec"]), w=(3, 2)), returns_table(c, c.sym, k, r["ccy"])]
    if k in ("FX", "CMD", "W", "CRY", "RT"):
        rel = inst.world(k, grp=r["grp"]) if r["grp"] else []
        rel = [y for y in rel if y["sym"] != c.sym][:14]
        rows = [_mini(quotes.get(y["sym"])) for y in rel]
        if rows:
            out.append(U.table(f"Aynı grup: {r['grp']}", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Son", "px"), U.col("chg", "Değişim", "chg"), U.col("pct", "Gün", "pct")], rows, search=False, cmd="{sym} DES"))
    return out


def _mini(q: dict) -> dict:
    return {"code": U.link(q["code"], q["sym"]), "sym": q["sym"], "name": q["name"], "px": q["px"], "chg": q["chg"], "pct": q["pct"], "_d": q["dec"]}

"""Sektör sayfası: SEKT"""
from __future__ import annotations

from typing import Dict, Optional

from ..core import tr
from ..core.db import mdb
from ..core.errors import NoData
from ..model import borsa, etken, fin, inst, market, sektor, stats, yurtdisi
from . import _banka, _listeler as liste, fn
from . import ui as U
from ._ortak import duyarlik, kap_items, med
from ._pazar import bist_src, pazar, pick
from .piyasa import name

WORDS = {"rev": "Satış", "ebitda": "FAVÖK", "net": "Net kâr", "cfo": "İşletme nakdi", "capex": "Yatırım harcaması", "nii": "Net faiz geliri", "fee": "Net komisyon", "prov": "Kredi karşılığı", "opex": "Faaliyet gideri", "prem": "Kazanılmış prim",
         "tech": "Teknik kâr", "fin_exp": "Finansman gideri", "eq": "Özkaynak", "netdebt": "Net borç", "tot_a": "Aktif toplamı", "loans": "Krediler", "npl": "Takipteki krediler", "deposits": "Mevduat"}
KEYS = ("fk", "pddd", "fd_favok", "roe", "ebitdam", "nm", "nim", "cir", "cor", "comb", "g_rev", "g_net", "nde", "dy", "beta", "vol60", "yab", "m1", "ytd", "y1")


def _names() -> Dict[str, str]:
    return {tr.fold(s): s for s in mdb.col("SELECT DISTINCT sector FROM inst WHERE kind='EQ' AND active=1 AND sector IS NOT NULL")}


def _pick(c) -> str:
    names = _names()
    if not names:
        raise NoData("Şirket künyeleri henüz indirilmedi", "İlk açılışta arka planda iner; `SRC` ekranından izleyebilirsin.")
    want = c.p.get("sec")
    if want is None:
        t = tr.fold(" ".join(c.args)) if c.args else ""
        want = (c.r["sector"] if c.r else "") or names.get(t) or next((v for k, v in sorted(names.items()) if t and k.startswith(t)), next((v for k, v in sorted(names.items()) if t and t in k), ""))
        if t and not want:
            c.warn(f"“{' '.join(c.args)}” diye bir sektör yok; Bankacılık gösteriliyor.")
    if want and tr.fold(want) not in names:                      # başka bir borsadan geliniyor: dünya sınıflamasındaki sektörün buradaki en kalabalık karşılığı
        x = next((k for k, v in yurtdisi.BIST_SEKTOR.items() if v == want and tr.fold(k) in names), "Bankacılık")
        c.warn(f"Borsa İstanbul'un sınıflamasında “{want}” yok; {x} gösteriliyor.")
        want = x
    return c.opt("sec", "Sektör", sorted(names.values(), key=tr.fold), want or "Bankacılık", kind="select")


def _pct(a, b) -> Optional[float]:
    return (a / b - 1) * 100 if a is not None and b and b > 0 else None


def _duyarli(sec: str, days, lvl) -> Optional[dict]:
    """Sektörün borsa endeksi varsa onun uzun geçmişiyle ölçülür, yoksa sayfadaki sepetle."""
    try:
        T = etken.taban("TR")
    except NoData:
        return None
    k = inst.sector_index(sec, False)
    X = etken.varlik(T, "IDX:" + k) if k else None
    A = X or etken.olc(T, etken.adim(etken.haftala(days, lvl)))
    return duyarlik(T, A, "Neye duyarlı", note=(f"{k} endeksinin" if X else "Sektördeki hisselerin") + f" {min(A.y)} yılından beri haftalık değişimleriyle; neden göstermez.") if A else None


@fn("SEKT", "Sektör sayfası", "Piyasa", opt=inst.STOCKS, alias=("SECT",), topics=("eod", "snap", "fin"), desc="Bir sektörün endeksi, toplam kârı, kâr havuzu, geçmişe göre ucuzluğu, piyasadan farkı ve neye duyarlı olduğu; başka borsalarda ve bütün dünyada da: SEKT ABD teknoloji", ex="SEKT Ulaştırma")
def sekt(c):
    """Sektör endeksi bugünkü şirketlerden, dolaşımdaki değer ağırlığıyla ve temettü dahil hesaplanır; borsadan çıkan şirketler yoktur, bu yüzden geçmiş biraz iyimserdir. Karşılaştırma çizgisi bütün hisselerin aynı yöntemle hesabıdır.
    Toplam mali tabloda örneklem her çeyrekte aynıdır ve tutarlar son çeyreğin alım gücüyledir. Toplam F/K, zarar eden şirketleri de içerir: Σ değer ÷ Σ kâr; ikisi de dolaşım oranıyla ağırlıklıdır."""
    b = pick(c, (borsa.of(c.r) or borsa.need("TR")).id if c.r else "TR" if tr.fold(" ".join(c.args)) in _names() else "", world=True)          # BIST ekranlarındaki bağlantı "SEKT Ulaştırma" yazar
    if b.id != "TR":
        return liste.sekt(c, pazar(c, b=b))
    sec = _pick(c)
    c.sub = sec
    d, sn = market.snap(True)
    bist_src(c, d)
    codes = [k for k in sektor.members(sec) if k in sn]
    if not codes:
        raise NoData(f"{sec} sektöründe işlem gören şirket yok")
    cap = {k: sn[k].get("mcap_s") for k in codes}
    fl = market.float_caps(sn)
    tot, whole = sum(v for v in cap.values() if v), sum(v.get("mcap_s") or 0 for v in sn.values())
    P = market.panel(520)
    ix = sektor.index(codes, P, fl)
    mk = c.daily("sektor:tum", P.rev, lambda: sektor.index(list(sn), P, fl))
    calc = lambda k, f: c.daily(f"sektor:{k}:{sec}", P.rev, f, 6 * 3600)
    agg = calc("mali", lambda: sektor.aggregate(codes, cap))
    ms = calc("carpan", lambda: sektor.multiples(codes, {k: fl[k] / cap[k] for k in codes if cap[k] and fl.get(k)}))
    c.sources = [s for s in c.sources if s["src"]]

    sm = {r["sector"]: r for r in market.sectors()}
    g = lambda k: ((sm.get(sec) or {}).get(k), market.grow((fl.get(x), v.get(k)) for x, v in sn.items()))          # borsa özetindeki sektör tablosuyla aynı sayı
    fk = [m["fk"] for m in ms if m["fk"] is not None]
    pb = [m["pddd"] for m in ms if m["pddd"] is not None]
    span = f"{tr.day(ms[0]['d'])} tarihinden beri ay sonları" if ms else ""
    rk = lambda v: stats.rank_pct(v[-1], v) if len(v) > 12 else None
    a = agg["sum"] if agg else {}
    grow = lambda k: _pct(a[k][-1], a[k][-5]) if k in a and len(a[k]) > 4 else None
    (today, tm), m1, y1 = g("pct"), g("m1"), g("y1")
    up = sum(1 for k in codes if (sn[k].get("pct") or 0) > 0)
    off = inst.sector_index(sec, False)
    top = "rev" if "rev" in a else "nii" if "nii" in a else "prem" if "prem" in a else None
    out = [U.tiles([("Bugün", today, "pct", today - tm if today is not None and tm is not None else None, "pp", "Altta: bütün hisselerin ağırlıklı değişimine göre fark", f"{off} GP" if off else "IMAP"),
                    ("1 ay", m1[0], "pct", m1[0] - m1[1] if None not in m1 else None, "pp", "Temettü dahil. Altta: piyasaya göre fark"),
                    ("1 yıl", y1[0], "pct", y1[0] - y1[1] if None not in y1 else None, "pp", "Temettü dahil, nominal. Altta: piyasaya göre fark"),
                    ("Toplam F/K", ms[-1]["fk"] if ms else None, "x", f"kendi geçmişinin %{tr.fmt(rk(fk), 0)} diliminde" if fk and rk(fk) is not None and ms[-1]["fk"] else None, "str", f"Şirketlerin toplam değeri ÷ toplam son 12 ay kârı, zarar edenler dahil. İkisi de borsa endekslerindeki gibi dolaşımdaki paylarla ağırlıklandırılır; bu yüzden yandaki piyasa değeri ile net kârın birbirine oranından farklı çıkar. Dilim, 0: en ucuz, 100: en pahalı. {span}"),
                    ("Toplam PD/DD", ms[-1]["pddd"] if ms else None, "x", f"kendi geçmişinin %{tr.fmt(rk(pb), 0)} diliminde" if pb and rk(pb) is not None else None, "str", f"Toplam değer ÷ toplam özkaynak, dolaşımdaki paylarla ağırlıklı. {span}"),
                    (f"{WORDS[top]}, 12 ay" if top else "Satış", a[top][-1] if top else None, "big", grow(top) if top else None, "pct", "Altta: yıllık reel değişim"),
                    ("Net kâr, 12 ay", a["net"][-1] if "net" in a else None, "big", grow("net"), "pct", "Altta: yıllık reel değişim"),
                    ("Piyasa değeri", tot, "big", f"piyasanın %{tr.fmt(tot / whole * 100, 1)} kadarı" if whole else None, "str", f"{len(codes)} hisse, bugün {up} yükselen")])]
    rel = [100 * x / y for x, y in zip(ix, mk)]
    dd = [x for x in P.days]
    out.append(U.row(U.line("Getiri, temettü dahil", [U.series(sec, dd, ix, color=1), U.series("Bütün hisseler", dd, mk, color="mute")], f="n1", base=True, range=366, h=230, note="İki çizgi de aynı yöntemle, bugünkü şirketlerden hesaplanır. Yeni halka açılan hisse çizgiye ilk gününden sonra katılır; yukarıdaki getiriler ise yalnız dönemin başında da işlem görenlerdendir." + (f" Borsanın kendi endeksi: {off} (temettü hariç)." if off else "")),
                     U.line("Piyasaya göre güç", [U.series(f"{sec} ÷ bütün hisseler", dd, rel, color=2)], f="n1", base=True, range=366, h=230, note="Görünen aralığın başı 100. Yükseliyorsa sektör piyasadan iyi gidiyor.")))
    if sec == _banka.B.SEKTOR:
        out += _banka.haftalik(c)
    if ms:
        dd = [m["d"] for m in ms]
        ln = lambda k, t, col: U.line(t, [U.series(t, dd, [m[k] for m in ms], color=col)], f="x", h=200, refs=[(stats.median([m[k] for m in ms if m[k] is not None]), "medyan")] if any(m[k] is not None for m in ms) else [])
        out.append(U.row(ln("fk", "Toplam F/K", 3), ln("pddd", "Toplam PD/DD", 4)))
    if agg:
        ps, kinds = agg["periods"], sektor.FLOWS[agg["grp"]]
        lab = [fin.label(p) for p in ps]
        money = tr.month(agg["money"])
        bar = lambda ks, t: U.bars(t, lab, [{"name": WORDS[k], "v": a[k], "color": i + 1} for i, k in enumerate(ks) if k in a], f="big", h=200)
        ratio = lambda k, b, t, col: {"name": t, "v": [x / y * 100 if y else None for x, y in zip(a[k], a[b])], "color": col} if k in a and b in a else None
        if agg["grp"] == "XI_29":
            rs = [r for r in (ratio("ebitda", "rev", "FAVÖK marjı", 2), ratio("net", "rev", "Net marj", 3)) if r]
            pair = (bar(("rev",), "Satış, son 12 ay"), bar(("ebitda", "net"), "FAVÖK ve net kâr, son 12 ay"))
        else:
            rs = [r for r in (ratio("net", "eq", "Özkaynak kârlılığı", 3), ratio("prov", "loans", "Kredi karşılığı ÷ kredi", 5)) if r]
            pair = (bar(tuple(k for k in kinds if k != "net"), "Gelir ve gider, son 12 ay"), bar(("net",), "Net kâr, son 12 ay"))
        out.append(U.row(*pair))
        rows = [dict({"n": WORDS[k], "_f": "big", "y": U.cell(_pct(a[k][-1], a[k][-5]), f="pct") if len(a[k]) > 4 else None, "s": a[k]}, **{l: v for l, v in zip(lab[-5:], a[k][-5:])}) for k in a]
        rows += [dict({"n": r["name"], "_f": "pc", "s": r["v"], "y": U.cell(r["v"][-1] - r["v"][-5], f="pp") if len(r["v"]) > 4 and None not in (r["v"][-1], r["v"][-5]) else None}, **{l: v for l, v in zip(lab[-5:], r["v"][-5:])}) for r in rs]
        out.append(U.table("Sektörün toplam tablosu", [U.col("n", "TL")] + [U.col(l, l, "big", nm=i < 3) for i, l in enumerate(lab[-5:])] + [U.col("y", "Yıllık, reel", "pct"), U.col("s", "Seyir", "spark")], rows, nosort=True, search=False,
                           note=f"{len(agg['codes'])} şirket, sektör değerinin %{tr.fmt(agg['share'] * 100, 0)} kadarı; her çeyrekte aynı şirketler. Akımlar son 12 aylık. {money} alım gücüyle."))
    main = {x for x in sn if x == inst.main_class(x)}          # birden çok payı olan şirket bir kez sayılır, öteki ekranlardaki sektör medyanı gibi
    rows = []
    for k in KEYS:
        n, _, u, f = market.field(k)
        mine = [sn[x].get(k) for x in codes if x in main and sn[x].get(k) is not None]
        rest = [sn[x].get(k) for x in main if sn[x].get(k) is not None]
        if len(mine) < 3 or not rest:
            continue
        m = med(mine)
        q = [stats.quantile(mine, z) for z in (0.25, 0.75)]
        others = [med([sn[y].get(k) for y in s["codes"] if y in main]) for s in sm.values() if s["n"] >= 4]
        others = sorted(x for x in others if x is not None)
        tek = len(others) < 2                              # yalnız bankalarda ya da sigortalarda olan ölçü: karşılaştıracak başka sektör yok
        rows.append({"n": U.cell(n, f), "m": m, "all": None if tek else med(rest), "q1": q[0], "q3": q[1], "r": None if tek else f"{sum(1 for x in others if x > m) + 1} / {len(others)}", "_f": market.fmt_of(k)})
    out.append(U.table("Piyasadan farkı", [U.col("n", "Ölçü"), U.col("m", sec, "n1", top="Medyan"), U.col("all", "Bütün hisseler", "n1", top="Medyan"), U.col("q1", "Alt çeyrek", "n1", tip="Sektördeki şirketlerin dörtte biri bunun altında"), U.col("q3", "Üst çeyrek", "n1", tip="Sektördeki şirketlerin dörtte biri bunun üstünde"), U.col("r", "Sektörler içinde sıra", al="r", tip="1: medyanı en yüksek sektör. En az 4 hissesi olan sektörler arasında")], rows, nosort=True, search=False))
    pool = agg["parts"] if agg else {}
    share = lambda k, x: pool[k][x] / a[k][-1] * 100 if k in pool and x in pool[k] and a[k][-1] > 0 else None
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct", heat=True), U.col("m1", "1 ay", "pct", heat=True), U.col("ytd", "Yılbaşı", "pct", heat=True), U.col("mcap_s", "Piyasa değeri", "big"), U.col("wc", "Değer payı", "pc"), U.col("ff", "Dolaşım", "pc", tip="Fiili dolaşımdaki payların oranı"),
            U.col("wr", f"{WORDS[top]} payı" if top else "Satış payı", "pc", tip="Sektörün son 12 aylık toplamındaki pay"), U.col("wn", "Kâr payı", "pc", tip="Sektörün son 12 aylık net kârındaki pay; eksi olan zarar ediyor"), U.col("fk", "F/K", "x"), U.col("pddd", "PD/DD", "x"), U.col("fd_favok", "FD/FAVÖK", "x"),
            U.col("roe", "ROE", "pc"), U.col("g_rev", "Satış büy.", "pct"), U.col("yab", "Yabancı", "pc"), U.col("score", "Puan", "n0")]
    rows = [dict(code=k, name=name(k), wc=cap[k] / tot * 100 if cap[k] and tot else None, ff=fl[k] / cap[k] * 100 if cap[k] and fl.get(k) else None, wr=share(top, k) if top else None, wn=share("net", k), **{x: sn[k].get(x) for x in ("px", "pct", "m1", "ytd", "mcap_s", "fk", "pddd", "fd_favok", "roe", "g_rev", "yab", "score")}) for k in codes]
    if c.r:
        for r in rows:
            if r["code"] == c.code:
                r["_s"] = "hl"
    big = sorted((r["wc"] or 0 for r in rows), reverse=True)
    out.append(U.table("Şirketler ve kâr havuzu", [x for x in cols if x["id"] in ("code", "name") or any(r.get(x["id"]) is not None for r in rows)], rows, sort=["mcap_s", -1], limit=25, cmd="{code} DES",
                       note=f"Değerin %{tr.fmt(sum(big[:3]), 0)} kadarı ilk üç hissede."))
    out.append(_duyarli(sec, P.days, ix))
    ks = mdb.rows("SELECT k.*,GROUP_CONCAT(s.code) c_ FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code IN (%s) AND k.cls IN ('ODA','FR') GROUP BY k.idx ORDER BY k.idx DESC LIMIT 14" % ",".join("?" * len(codes)), *codes)
    if ks:
        out.append(U.items("Sektörden son bildirimler", kap_items(ks)))
    return out

"""Mali analiz ekranları: FA RV DCF EE"""
from __future__ import annotations

from typing import List, Optional, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, ca, deger, emsal, fin, fin_tpl as tpl, hukum, inst, market, metrics, quotes, stats
from ..sources import isy
from . import _hukum, _yabanci as yb, fn
from . import ui as U
from ._ortak import ago, buyume, carpan_notu, kutu_alti, med, yon

VIEW = [("q", "Çeyrek"), ("ttm", "Son 12 ay"), ("y", "Yıl"), ("ytd", "Birikimli")]
SEKTOR = "Sektörün bütün şirketleri. DES ve RV'deki benzer medyanı yalnız benzer büyüklüktekilerdendir, bu yüzden farklı olabilir"
MODE = [("reel", "Sabit alım gücü"), ("tl", "Raporlanan"), ("usd", "Dolar")]


def _load(c, quarters: int = 20) -> fin.Fin:
    try:
        f = fin.load(c.code, quarters)
    except FetchError as e:
        try:
            f = fin.load(c.code, quarters, fetch=False)
            c.warn(f"Yeni tablo istenemedi, eldeki kayıt gösteriliyor: {e.message()}")
        except UserError:
            raise NoData(f"{c.code} için mali tablo alınamadı", e.message())
    except UserError:
        raise NoData(f"{c.code} için mali tablo yok", "Fonlarda ve yeni halka arzlarda tablo bulunmayabilir.")
    c.src("İş Yatırım", None, "", f"son dönem {fin.label(f.last)}")
    for x in f.odd:
        c.warn(x)
    if fin.pending(c.code):
        c.warn("Daha eski dönemler arka planda indiriliyor; bitince ekran kendiliğinden yenilenir.")
    return f


def _lab(p: int, view: str) -> str:
    return str(p // 100) if view == "y" else fin.label(p)


def _yok(f: fin.Fin, ps: List[int]) -> str:
    """Kaynağın gelir tablosunu verip bilançosunu vermediği dönemler."""
    q = [fin.label(p) for p in ps if not f.has(p, True)]
    return f" Kaynakta {', '.join(q)} bilançosu yok; o dönemde bilanço kalemleri boştur." if q else ""


def _unit(f: fin.Fin, mode: str) -> str:
    return "dolar" if mode == "usd" else f"TL, {tr.month(f.real(f.last))} alım gücü" if mode == "reel" else "TL, raporlandığı para"


# --- FA ----------------------------------------------------------------------------------------------------------
@fn("FA", "Mali tablolar", "Hisse", kinds=inst.STOCKS, alias=("BILANCO", "MALI", "CN"), topics=("fin",), desc="Gelir tablosu, bilanço, nakit akışı ve oranlar; çeyrek, son 12 ay, yıl; sabit alım gücüyle ya da dolarla", ex="THYAO FA")
def fa(c):
    """Kaynak birikimli rakam verir; çeyrek ve son 12 ay burada hesaplanır. Enflasyon muhasebesi uygulayan şirkette farklı dönemlerin rakamları önce TÜFE ile aynı paraya getirilir, sonra toplanır ya da kıyaslanır.
    'Sabit alım gücü' bütün sütunları son raporun parasıyla gösterir; büyümeler bu yüzden reeldir. 'Raporlanan' kaynağın verdiği paradır ve dönemler arası kıyasa uygun değildir.
    ABD ve dünya hisselerinde tablo şirketin rapor parasıyladır, büyümeler nominaldir; kaynak son dört yılı ve beş altı çeyreği verir."""
    if yb.yabanci(c):
        return yb.fa(c)
    t = c.opt("t", "", [("ozet", "Özet"), ("gelir", "Gelir tablosu"), ("bilanco", "Bilanço"), ("nakit", "Nakit akışı"), ("oran", "Oranlar")], "ozet")
    view = c.opt("v", "Dönem", {"ozet": VIEW[:3], "oran": VIEW[1:3]}.get(t, VIEW), "q" if t != "oran" else "ttm") if t != "bilanco" else "q"
    mode = c.opt("m", "Para", MODE, "reel") if t != "oran" else "reel"
    n = int(c.opt("n", "Sütun", ["6", "8", "12", "16", "24"], "8" if t != "ozet" else "12"))
    show = c.opt("g", "Göster", [("tutar", "Tutar"), ("dikey", "Pay %"), ("yatay", "Yıllık %")], "tutar") if t in ("gelir", "bilanco", "nakit") else "tutar"
    f = _load(c, min(48, (n + 1) * 4 if view == "y" else n + 9))
    if t == "nakit" and f.grp not in tpl.CASH:
        raise NoData(f"{f.name} için kaynak nakit akış tablosu vermiyor")
    note = f.note(mode)
    if t == "ozet":
        return _summary(c, f, view, mode, n)
    if t == "oran":
        return _ratio_table(c, f, view, n)
    title, spec = tpl.SHEETS[t]
    ps = f.axis(view, n)
    stock = t == "bilanco"
    base = {"bilanco": {"XI_29": "1BL", "UFRS": "1Z", "UFRS_K": "1Z", "XI_29K": "A1AK"}, "gelir": {"XI_29": "3C", "UFRS": "3CE", "UFRS_K": "3AA", "XI_29K": "A3A"}, "nakit": {"XI_29": "3C"}}[t].get(f.grp)
    rows = []
    for e, name, lvl, k in spec[f.grp]:
        val = lambda p, x=e, to=0: f.value(p, x, "ytd" if k == "s" else view, mode, stock, to)
        r = {"n": name, "_s": " ".join(x for x in ("b" if k == "b" else "", f"i{lvl}" if lvl else "") if x)}
        vs = []
        for p in ps:
            if k == "%":
                a, b = e.rsplit("/", 1)
                x, y = val(p, a), val(p, b)
                v = metrics.div(x, y, 100) if y and y > 0 else None
            elif show == "yatay":
                x, y = val(p, e, p), val(p - 100, e, p)
                v = (x / y - 1) * 100 if x is not None and y and y > 0 else None
            elif show == "dikey":
                y = f.value(p, base, view, mode, stock)
                v = metrics.div(val(p), y, 100) if y and y > 0 else None
            else:
                v = val(p)
            r[str(p)] = v if k == "%" or show != "yatay" else yon("eq" if _iyi(t, f.grp, e) else "", v)
            vs.append(v)
        if all(v in (None, 0) for v in vs):
            continue
        r["_f"] = "pc" if k == "%" or show == "dikey" else "pct" if show == "yatay" else "big"
        r["s"] = yon("eq" if _iyi(t, f.grp, e) or k == "%" else "", vs if len([v for v in vs if v is not None]) > 2 else None)
        rows.append(r)
    c.sub = _unit(f, mode)
    return U.table(f"{title}, {dict(VIEW)[view].lower() if not stock else 'dönem sonu'}", [U.col("n", {"tutar": _unit(f, mode), "dikey": "Satışa oran" if t != "bilanco" else "Toplama oran", "yatay": "Geçen yılın aynı dönemine göre"}[show], w="wide")] + [U.col(str(p), _lab(p, view), "big") for p in ps] + [U.col("s", "Eğilim", "spark")],
                   rows, nosort=True, search=False, limit=200, note=note + (_yok(f, ps) if stock else ""))


GIDER = {"XI_29": ("3CA", "3DA", "3DB", "3DC", "4B", "3DE", "3HAA", "3HC", "3IA", "3KA", "3LB"), "UFRS": ("3B", "3BA", "3BB", "3BC", "3BD", "3CF", "3CG", "3CM", "3ZB"), "UFRS_K": ("3B", "3BA", "3BC", "3BD", "3E", "3FJ", "3M"), "XI_29K": ("A3AE", "A3AF", "A3AG", "A3AL", "A3C")}
OZ = ("2N", "2O", "2OCE", "2OCF", "2OM", "2OT", "A2OC", "A2OD", "4CA", "4C", "4C+4CAI")


def _iyi(t: str, grp: str, e: str) -> bool:
    """Kalemin artması iyi mi: gelir tablosunda gider ve vergi dışındakiler, bilançoda yalnız özkaynak, nakit akışında kâr, işletme nakdi ve serbest nakit"""
    return e not in GIDER[grp] if t == "gelir" else e in OZ


def _summary(c, f: fin.Fin, view: str, mode: str, n: int) -> list:
    ps = f.axis(view, n)
    lab = [_lab(p, view) for p in ps]
    g = lambda k: [f.get(k, p, view, mode) for p in ps]
    ttm = lambda k: [f.get(k, p, "ttm" if view != "y" else "y", mode) for p in ps]
    has = lambda v: any(x is not None for x in v)
    unit = _unit(f, mode)
    B = lambda title, ss, **k: U.bars(title, lab, [dict({"name": a, "v": v, "color": i + 1}) for i, (a, v) in enumerate(ss) if has(v)], f="big", h=190, **k)
    R = lambda title, ss, f_="pc": U.line(title, [U.series(a, [f.real(p) * 100 + 28 for p in ps], v, color=i + 1) for i, (a, v) in enumerate(ss) if has(v)], f=f_, h=190, ranges=False, note="Son 12 ay üzerinden." if view != "y" else None, olc="fark" if f_ == "n0" else None)
    rat = [metrics.ratios(f, p) for p in ps]
    q = lambda k: [r.get(k) for r in rat]
    out = []
    kp = {"XI_29": ("rev", "ebitda", "net", "fcf", "netdebt", "eq"), "UFRS": ("nii", "fee", "net", "loans", "deposits", "eq"), "UFRS_K": ("prem", "net", "eq"), "XI_29K": ("rev", "net", "eq")}[f.grp]
    nm = {"rev": "Satış" if f.grp == "XI_29" else "Gelir", "ebitda": "FAVÖK", "net": "Net kâr", "fcf": "Serbest nakit", "netdebt": "Net borç", "eq": "Özkaynak", "nii": "Net faiz geliri", "fee": "Komisyon", "loans": "Krediler", "deposits": "Mevduat", "prem": "Kazanılmış prim"}
    tiles = []
    for k in kp:
        w = view if view != "y" or f.last % 100 == 12 else "ttm"
        v = f.get(k, f.last, w, mode)
        gr = yon(k, kutu_alti(f.growth(k, f.last, "q" if view == "q" else "ttm", "reel" if mode != "usd" else "usd"), f.get(k, f.last - 100, w, mode)))
        tiles.append((nm[k], v, "big", gr, "pct", "Altta: geçen yılın aynı dönemine göre " + ("reel" if mode != "usd" else "dolar cinsinden") + " değişim"))
    son = f"{fin.label(f.last)} çeyreği" if view == "q" else f"{f.last // 100} yılı" if view == "y" and f.last % 100 == 12 else f"{fin.label(f.last)} döneminde biten son 12 ay"
    out.append(U.tiles(tiles, note=f"{son}. Altta geçen yılın aynı dönemine göre " + ("reel değişim: enflasyondan arındırıldı." if mode != "usd" else "dolar cinsinden değişim.")))
    c.sub = _unit(f, mode)
    if f.grp == "XI_29":
        out.append(U.row(B("Satış", [("Satış", g("rev"))]), B("FAVÖK ve net kâr", [("FAVÖK", g("ebitda")), ("Net kâr", g("net"))])))
        out.append(U.row(R("Marjlar", [("Brüt", q("gm")), ("FAVÖK", q("ebitdam")), ("Net", q("nm"))]), R("Kârlılık", [("ROE", q("roe")), ("ROIC", q("roic"))])))
        out.append(U.row(B("İşletme nakdi ve serbest nakit, son 12 ay", [("İşletme nakdi", ttm("cfo")), ("Serbest nakit", ttm("fcf"))]), R("Net borç / FAVÖK", [("Net borç / FAVÖK", q("nde"))], "x")))
        out.append(U.row(B("Nakit ve finansal borç", [("Nakit ve kısa vadeli yatırım", [None if a is None else a + (b or 0) for a, b in zip(g("cash"), g("st_inv"))]), ("Finansal borç", g("debt"))]), R("İşletme sermayesi, gün", [("Stok", q("dio")), ("Alacak", q("dso")), ("Ticari borç", q("dpo"))], "n0")))
    elif f.grp == "UFRS":
        out.append(U.row(B("Net faiz geliri ve komisyon", [("Net faiz geliri", g("nii")), ("Komisyon", g("fee"))]), B("Net kâr", [("Net kâr", g("net"))])))
        out.append(U.row(R("Net faiz marjı ve risk maliyeti", [("Net faiz marjı", q("nim")), ("Risk maliyeti", [None if v is None else abs(v) for v in q("cor")])]), R("Özkaynak kârlılığı", [("ROE", q("roe"))])))
        out.append(U.row(B("Krediler ve mevduat", [("Krediler", g("loans")), ("Mevduat", g("deposits"))]), R("Kredi / mevduat", [("Kredi / mevduat", q("ldr"))])))
    else:
        k = "prem" if f.grp == "UFRS_K" else "rev"
        out.append(U.row(B(nm[k], [(nm[k], g(k))]), B("Net kâr", [("Net kâr", g("net"))])))
        out.append(U.row(R("Özkaynak kârlılığı", [("ROE", q("roe"))]), R("Bileşik oran", [("Bileşik oran", q("comb")), ("Hasar oranı", q("loss"))]) if f.grp == "UFRS_K" else R("Özkaynak / aktif", [("Özkaynak / aktif", q("eqa"))])))
    rows = []
    for k in kp:
        r = {"n": nm[k], "_f": "big", **{str(p): f.get(k, p, view, mode) for p in ps[-8:]}}
        rows.append(r)
    for k in {"XI_29": ("gm", "ebitdam", "nm", "roe", "roic", "nde", "cr"), "UFRS": ("roe", "nim", "cor", "cir", "ldr"), "UFRS_K": ("roe", "loss", "expi", "comb"), "XI_29K": ("roe", "roa", "eqa", "npl")}[f.grp]:
        rows.append({"n": metrics.CAT[k][0], "_f": market.fmt_of(k), **{str(p): r.get(k) for p, r in list(zip(ps, rat))[-8:]}})
    out.append(U.table("Ana kalemler ve oranlar", [U.col("n", unit)] + [U.col(str(p), _lab(p, view), "big") for p in ps[-8:]], rows, nosort=True, search=False, note=f.note(mode) + " Oranlar son 12 aya göredir." + _yok(f, ps)))
    return out


TUTAR = ("nd", "eps", "bvps", "sps", "dps")         # şirketin büyüklüğüne ya da pay sayısına bağlı: şirketler arası medyanı bir şey anlatmaz


def _ratio_table(c, f: fin.Fin, view: str, n: int) -> dict:
    ps = f.axis(view, n)
    cur = metrics.current(c.code, prices=quotes.market())["r"]
    sn = market.snap(True)[1]
    rat = metrics.period_ratios(f, ps)
    for p in ps:
        rat[p]["nd"] = f.get("netdebt", p, mode="reel")                # tutar: Özet'teki gibi aynı alım gücüyle
    rows = []
    for k, (name, grp, unit, d, formula, t) in metrics.CAT.items():
        if f.grp not in t or k in ("mcap", "ev"):
            continue
        vs = [rat[p].get(k) for p in ps]
        r = {"n": U.cell(name, formula), "g": grp, "_f": market.fmt_of(k), **{str(p): buyume(v) if grp == "Büyüme" else v for p, v in zip(ps, vs)}}
        r["now"] = buyume(cur.get(k)) if grp == "Büyüme" else cur.get(k)
        r["sec"] = market.peer_med(sn, c.code, k) if k not in TUTAR else None
        r["s"] = yon("eq" if (metrics.CAT[k][3] or 0) > 0 else "", vs if sum(v is not None for v in vs) > 2 else None)
        if r["now"] is not None or r["s"]:
            rows.append(r)
    at = tr.month(f.real(f.last))
    c.sub = "son 12 ay" if view != "y" else "yıl sonları"
    return U.table("Oranlar, son 12 ay", [U.col("n", "Oran")] + [U.col(str(p), _lab(p, view), "n2") for p in ps] + [U.col("s", "Eğilim", "spark"), U.col("now", "Bugün", "n2", tip="Son fiyat ve son 12 ay"), U.col("sec", "Sektör medyanı", "n2", tip=SEKTOR)], rows, group="g", nosort=True, search=False, limit=200,
                   note="Büyümeler reeldir: enflasyondan arındırıldı. " + (f"Net borç {at} alım gücüyle; hisse" if f.grp in metrics.CAT["nd"][5] else "Hisse") + f" başı değerler dönemin kendi parasıyla ve bugünkü pay sayısıyla. Geçmiş çarpanlar dönemin son günündeki fiyatla ve o dönemin tablosuyla; gün gün seyri `{c.code} RV` ekranında. Formüller adın üstüne gelince görünür." + _yok(f, ps))


# --- RV ----------------------------------------------------------------------------------------------------------
RVK = {"XI_29": ["fk", "fd_favok", "pddd", "fd_satis", "fcfy", "roe", "roic", "ebitdam", "g_rev", "nde", "dy"], "UFRS": ["fk", "pddd", "roe", "nim", "cor", "cir", "ldr", "g_net", "dy"], "UFRS_K": ["fk", "pddd", "roe", "comb", "loss", "g_rev", "dy"], "XI_29K": ["fk", "pddd", "roe", "roa", "eqa", "npl", "g_net", "dy"]}


@fn("RV", "Göreli değerleme", "Hisse", kinds=inst.STOCKS, alias=("BENZER", "PEER", "EQRV"), topics=("snap", "quotes", "fin"), refresh=300, desc="Benzer şirketlerle çarpan karşılaştırması, kendi geçmişine göre ucuzluk ve ima edilen fiyat", ex="THYAO RV")
def rv(c):
    """Tepede üç yanıt: benzerlerine ve kendi geçmişine göre ucuz mu, benzerleri gibi fiyatlansa kaç ederdi, farkı açıklayan bir büyüme ya da kârlılık var mı. Çarpanlar çok ayrı fiyat veriyorsa nedeni yazar.
    Benzerler aynı işi yapan, piyasa değeri onda bir ile on kat arasındaki en çok 24 şirkettir; DES aynı kümeyi kullanır. BIST sektöründe o boyda sekiz şirket yoksa boya bakılmaz. Kendi listeni yazabilirsin. FA ve SKOR'daki sektör medyanı sektörün bütün şirketleridir. Geçmiş çarpanlar, o gün bilinen son 12 aylık rakamla hesaplanır (ara dönem raporu 45, yıl sonu raporu 75 gün sonra bilinir varsayılır).
    'Dünya benzerleri' aynı sanayi kolundaki yabancı şirketlerle kıyaslar; tutarlar dolardır. ABD ve dünya hisselerinde benzerler bütün dünyadan ya da kendi borsasından seçilir."""
    if yb.yabanci(c):
        return yb.rv(c)
    _, sn = market.snap(True)
    me = sn.get(c.code, {})
    if c.opt("m", "Benzerler", [("bist", "BIST"), ("dunya", "Dünya benzerleri")], "bist") == "dunya":
        return yb.rv(c, dict(me, **metrics.current(c.code, c.quote(), prices=quotes.market())["r"]))
    f = _load(c, 24)
    raw = c.text("p", "Benzerler (boşsa sektörden)", "", "syms", w=260)
    ks = [k for k in RVK[f.grp]]
    key = c.opt("k", "Geçmiş çarpan", [("fk", "F/K"), ("fd_favok", "FD/FAVÖK"), ("pddd", "PD/DD"), ("fd_satis", "FD/Satış")] if f.grp == "XI_29" else [("fk", "F/K"), ("pddd", "PD/DD")], "fd_favok" if f.grp == "XI_29" else "pddd")
    yr = int(c.opt("y", "Süre", [("3", "3 yıl"), ("5", "5 yıl"), ("10", "10 yıl")], "5"))
    q = c.quote()
    cur = metrics.current(c.code, q, prices=quotes.market())
    v = hukum.Veri(c.r, f, dict(me, **cur["r"]), q["px"])
    me = v.me
    if raw:
        ss = ["EQ:" + inst.resolve(s, ("EQ",))["code"] for s in raw.replace(";", ",").replace(" ", ",").split(",") if s]
        ss = [s for s in dict.fromkeys(ss) if s != c.sym and s[3:] in sn]
        v.E = emsal.Emsal(ss, {s: sn[s[3:]] for s in ss}, "", False, False, True)
    cs = [s[3:] for s in v.E.syms]
    md = {k: v.benzer(k) for k in ks}
    rows = [dict({"code": k, "name": (inst.get("EQ:" + k) or {}).get("name"), "mcap": sn[k].get("mcap"), "y1": sn[k].get("y1")}, **{a: sn[k].get(a) for a in ks}) for k in cs if k in sn]
    mine = dict({"code": c.code, "name": c.r["name"], "mcap": me.get("mcap"), "y1": me.get("y1"), "_s": "hl"}, **{a: me.get(a) for a in ks})
    c.sub = "kendi listen" if raw else f"{c.r['sector']}, {len(rows) + 1} şirket"
    rows = [mine] + sorted(rows, key=lambda r: -(r["mcap"] or 0))
    out = []
    xs = hukum.ima(me, md, q["px"], ("fk", "fd_favok", "pddd", "fd_satis"))
    yok = [f"{metrics.CAT[k][0]} ({metrics.yokluk(c.code, k)})" for k in ("fk", "fd_favok", "pddd", "fd_satis") if md.get(k) and not me.get(k)]
    notu = f"Aşağıdaki {len(cs)} şirketin medyanı. Tek başına hedef fiyat değildir: şirketin büyüme, kârlılık ve borç farkını hesaba katmaz." + (f" Çarpanı hesaplanamayan: {', '.join(yok)}." if yok else "")
    d, y = metrics.multiple_history(c.code, key, ago(years=yr), 1)
    nm = metrics.CAT[key][0]
    hist = None
    if len(y) > 60:
        g = q["d"] or d[-1]
        hist = U.line(f"{nm}, kendi geçmişi", [U.series(nm, *U.kopuk(d, y, son=g), color=1)], f="x", h=240, ranges=False, refs=[(stats.median(y), "medyan"), (stats.quantile(y, 0.75), "üst çeyrek"), (stats.quantile(y, 0.25), "alt çeyrek")], note=carpan_notu(c.code, key, d, y, g, yr))
    out += [x for x in (_hukum.rv(v, xs), U.row(hist or U.note(f"{nm} geçmişi için yeterli veri yok (zarar edilen dönemlerde çarpan hesaplanmaz)."), _hukum.ima(v, xs, notu), w=(3, 2))) if x]
    a, b = ("roe", "pddd") if f.grp != "XI_29" or key in ("pddd",) else ("ebitdam", "fd_satis") if key == "fd_satis" else ("g_rev", key)
    pts = [{"x": r[a], "y": r[b], "l": r["code"], "sym": "EQ:" + r["code"], "n": r["name"], "c": "hot" if r is mine else None} for r in rows if r.get(a) is not None and r.get(b) is not None]
    if len(pts) > 5:
        top = lambda vs: 6 * max(1e-9, stats.median([abs(v) for v in vs]))              # tek uç değer ölçeği bozmasın
        mx, my = top([p["x"] for p in pts]), top([p["y"] for p in pts])
        keep = [p for p in pts if p["l"] == c.code or abs(p["x"]) <= mx and abs(p["y"]) <= my]
        ln, nt = _hukum.egilim(keep)
        bs = [r for r in rows if r.get(key)]
        bt = 6 * (md.get(key) or stats.median([r[key] for r in bs]) or 1)
        cut = [r for r in bs if r[key] > bt and r is not mine]
        bs = sorted((r for r in bs if r not in cut), key=lambda r: -r[key])
        out.append(U.row(U.scatter(f"{metrics.CAT[b][0]} ve {metrics.CAT[a][0]}", keep, (metrics.CAT[a][0], "pc"), (metrics.CAT[b][0], "x"), h=270, line=ln, note=nt),
                         U.bars(f"{metrics.CAT[key][0]}, benzerler", [r["code"] for r in bs], [{"name": metrics.CAT[key][0], "v": [r[key] for r in bs]}], f="x", h=270, refs=[(md[key], "medyan")] if md.get(key) else [], cmds=[r["code"] + " RV" for r in bs], hot=next((i for i, r in enumerate(bs) if r is mine), None),
                                note="Ölçek dışında kalan: " + ", ".join(f"{r['code']} {tr.fmt(r[key], 0)}x" for r in cut) if cut else None)))
    foot = dict({"code": "Medyan", "name": "benzerler, kendisi hariç", "y1": med(r["y1"] for r in rows[1:])}, **md)
    out.append(U.table("Benzer şirketler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("mcap", "Piyasa değeri", "big")] + [U.col(k, metrics.CAT[k][0].replace(" (reel)", ""), market.fmt_of(k), tip=metrics.CAT[k][4]) for k in ks] + [U.col("y1", "1 yıl", "pct")], rows, foot=foot, cmd="{code} RV", search=False, limit=40))
    return out


# --- DCF ---------------------------------------------------------------------------------------------------------
def _pct(x: float) -> str:
    return ("−" if x < 0 else "") + "%" + tr.fmt(abs(x), 1)


_carry = deger.tasima


def _bridge(x: dict, eq: float, n: float) -> list:
    """Bilanço günündeki değerden bugünkü değere satırlar."""
    return [("Özkaynak değeri, bilanço günü", eq, "big", tr.day(x["d"])), ("Bugüne taşıma", (x["k"] - 1) * 100, "pct", f"TÜFE {tr.pct((x['infl'] - 1) * 100, 1)}, gerisi geçen sürenin özkaynak getirisi"),
            ("Sonradan ödenen temettü", -x["div"] * n, "big") if x["div"] else None, ("Bedelliyle gelen para", x["add"] * n, "big", "Bilanço gününden sonraki sermaye artırımı") if x["add"] else None,
            ("Özkaynak değeri, bugün", eq * x["k"] + (x["add"] - x["div"]) * n, "big")]


YOK = "Boş hücre: o varsayımlarla özkaynağa değer kalmıyor."
UYARI = {"Holding ve yatırım": "Holdingin değeri büyük ölçüde iştiraklerinden gelir; birleştirilmiş nakit akımı bunu iyi yansıtmaz. İştirak değerleri ve PD/DD ile birlikte oku.",
         "Gayrimenkul YO": "Gayrimenkul ortaklığında değer, arsa ve binaların rayiç bedelindedir; proje teslimleri nakit akımını yıldan yıla oynatır. PD/DD daha sağlam bir ölçüdür."}


@fn("DCF", "İndirgenmiş nakit akımı", "Hisse", kinds=inst.STOCKS, alias=("DEGERLEME", "WACC"), topics=("quotes", "fin"), refresh=300, desc="Bugünkü fiyat hangi büyümeyi bekliyor; kendi tahminini dene, varsayımları değiştir", ex="BIMAS DCF")
def dcf(c):
    """Ekran tersinden başlar: bugünkü fiyatın haklı çıkması için satışların (finans şirketinde özkaynak kârlılığının) ne olması gerektiğini söyler ve şirketin yaptığıyla kıyaslar. Kaydırakla kendi tahminini denersin.
    Varsayım kutuları, nakit akımı ve değerin hisseye nasıl indiği “Model ve varsayımlar” sekmesindedir. Tek bir hesaplanan değere güvenme: model büyük şirketlerin dörtte üçünü fiyatının altında bulur.
    Sanayi şirketi: 10 yıllık serbest nakit akımı, enflasyondan arındırılmış (reel) TL ile; iskonto oranı da reeldir. Özkaynak maliyeti = ABD 10 yıllık reel faizi + Türkiye ülke primi + beta × hisse primi.
    Yatırım harcaması son yılların düzeyinden başlar, 10. yılda varlıkların aşınmasını ve kalıcı büyümeyi karşılayan düzeye gelir. Aşınma, kiralanan mağaza ve uçakların kullanım hakkı amortismanını da içerir.
    Bulunan değer bilanço gününden bugüne TÜFE ve özkaynak maliyetiyle taşınır; o günden sonra ödenen temettü düşülür, bedelliyle gelen para eklenir.
    Banka, sigorta, finansal kiralama, aracı kurum, yatırım ortaklığı ve girişim sermayesi: artık kazanç modeli. Değer = özkaynak + gelecekteki (ROE − özkaynak maliyeti) × özkaynak akımlarının bugünkü değeri; reel ROE ile.
    ABD ve dünya hisselerinde aynı iki model, enflasyonu içeren (nominal) sayılarla ve şirketin rapor parasıyla kurulur; risksiz faiz o paranın 10 yıllık devlet tahvilidir. Bulunan değer son kurla hissenin parasına çevrilir."""
    if yb.yabanci(c):
        return yb.dcf(c)
    f = _load(c, 16)
    c.sub = _unit(f, "reel")
    q = c.quote()
    r, px = metrics.current(c.code, q, prices=quotes.market())["r"], q["px"]
    if not px or not r.get("mcap"):
        raise NoData("Fiyat ya da piyasa değeri yok")
    t, i0 = c.opt("t", "", _hukum.GORUNUM, "model"), len(c.controls)
    b1, (rf0, how) = (market.snap()[1].get(c.code) or {}).get("beta"), deger.prim()
    v = {"beta": c.num("beta", "Beta", deger._beta(b1), 0.1, 3, w=56), "erp": c.num("erp", "Hisse primi, %", deger.PRIM, 0, 15, w=50), "rf": c.num("rf", "Reel risksiz, %", rf0, -5, 30, w=50)}
    m = deger.yerli(c.r, f, r, px, v)
    ke, d, mcap = m.ke(v), m.d, m.mcap
    if m.artik:
        return _residual(c, f, r, m, v, how, t, i0)
    v["g1"] = g1 = c.num("g1", "Reel satış büyümesi, %", d["g1"], -30, 60, w=56)
    v["gt"] = gt = c.num("gt", "Sonsuz büyüme, %", d["gt"], -5, 5, w=50)
    v["mg"] = mg = c.num("mg", "FAVÖK marjı, %", d["mg"], -50, 90, w=56)
    v["cx"] = cx = c.num("cx", "Yatırım / satış, %", d["cx"], 0, 80, w=56)
    v["wc"] = c.num("wc", "İşl. sermayesi / satış, %", d["wc"], -80, 120, w=56)
    v["tx"] = c.num("tx", "Vergi, %", d["tx"], 0, 50, w=46)
    v["w"] = w = c.num("w", "Reel WACC, %", m.wacc(v), 1, 40, w=50)
    if w <= gt + 0.5:
        raise UserError("İskonto oranı sonsuz büyümeden en az 0,5 puan büyük olmalı")
    kendi = _hukum.kutular(c, t, i0)
    uyar, uyarilar = _hukum.uyarici(c, t)
    da, nd, ebitda, rev, n = cx if m.da is None else m.da, m.nd, m.ebitda, m.rev, m.n
    pos = lambda x: x if x > 0 else None
    (ev, rows), val = m.akim(v), pos(m.deger(v))
    root, im = m.ima(v), m.ima_marj(v)
    ws, gs = [w - 2, w - 1, w, w + 1, w + 2], [gt - 1, gt - 0.5, gt, gt + 0.5, gt + 1]
    sens = [[pos(m.deger(v, w=a, gt=b)) if a >= b + 0.5 else None for b in gs] for a in ws]
    ms = [mg - 4, mg - 2, mg, mg + 2, mg + 4]
    g1s = _hukum.sutunlar(m, v, root) if t == "bekle" else [g1 - 4, g1 - 2, g1, g1 + 2, g1 + 4]
    sens2 = [[pos(m.deger(v, g1=b, mg=a)) for b in g1s] for a in ms]
    tvp = rows[-1]["pv"] / ev * 100 if ev > 0 and rows[-1]["pv"] > 0 else None
    if val is None:
        uyar("Bu varsayımlarla özkaynağa değer kalmıyor: " + ("firma nakit üretmiyor." if ev <= 0 else f"firma değeri ({tr.big(ev)}) net borcun ve azınlık payının altında.") + " Marjı, büyümeyi ya da yatırımı değiştirip dene; zarardaki ya da büyük yatırım yapan şirkette bu model anlamlı sonuç vermeyebilir.")
    elif not 0.25 < val / px < 4:
        uyar(f"Hesaplanan değer fiyatın {'dörtte birinden az' if val < px else tr.fmt(val / px, 0) + ' katı'}. Bu büyüklükte fark çoğunlukla varsayımların şirkete uymadığını gösterir: kullanılan FAVÖK marjı {_pct(mg)}, son 12 ayınki {_pct(m.marj)}"
               + (f"; net borç piyasa değerinin {tr.fmt(nd / mcap, 1)} katı, küçük bir varsayım farkı sonucu çok oynatır" if nd > mcap else "") + ". Fiyatın ima ettiği büyüme ve marj daha çok şey söyler.")
    if c.r["sector"] in UYARI:
        uyar(UYARI[c.r["sector"]])
    c.src("Hesaplandı", None, "", f"ülke primi {how}")
    P = _pct
    lo, hi = px * 0.4, px * 1.6
    isi2 = U.heat("Hisse değeri, TL: FAVÖK marjı ve satış büyümesi", [P(a) for a in ms], [P(b) for b in g1s], sens2, f="px", scale="dir", lo=lo, hi=hi, mid=px, note="Satır: FAVÖK marjı. Sütun: ilk 5 yılın reel büyümesi. Renk bugünkü fiyata göre. " + YOK)
    son = U.note("Varsayılan değerler şirketin son yıllarının medyanından gelir; geleceği bilmez. Varsayımları “Model ve varsayımlar” sekmesinden değiştirip sonucun ne kadar oynadığına bak. Yatırım tavsiyesi değildir.")
    if t == "bekle":
        return [_hukum.bekle(m, v, _tahmin(c.code, f))] + uyarilar + [
                _hukum.tek(c, kendi, [("Hesaplanan değer, TL", val, "px"), ("Fiyat, TL", px, "px"), ("Fiyata göre fark", (val / px - 1) * 100 if val else None, "pct"), ("Fiyatın ima ettiği FAVÖK marjı", im, "pc", f"Büyüme {P(g1)} iken fiyatı haklı çıkaran kalıcı marj; son 12 ay {P(m.marj)}"), ("Reel WACC", w, "pc", f"özkaynak {P(ke)}, borç payı {P(m.wd * 100)}"),
                                      ("İma edilen FD/FAVÖK", ev / ebitda if ebitda > 0 and ev > 0 else None, "x", f"şu an {tr.fmt(r.get('fd_favok'), 1)}x" if r.get("fd_favok") else "")], None, _betafarki(b1, v["beta"])),
                isi2, son]
    return [U.tiles([("Hesaplanan değer, TL", val, "px", (val / px - 1) * 100, "pct", "Hisse başı, bugünkü alım gücüyle") if val else ("Hesaplanan değer, TL", None, "px", "bu varsayımlarla değer çıkmıyor", "str"), ("Fiyat, TL", px, "px"), ("Fiyatın ima ettiği büyüme", root, "pc", "ilk 5 yıl, reel, yıllık", "str", "Öteki varsayımlar sabitken fiyatı haklı çıkaran satış büyümesi"), ("Fiyatın ima ettiği FAVÖK marjı", im, "pc", f"son 12 ay {P(m.marj)}", "str", "Öteki varsayımlar sabitken fiyatı haklı çıkaran kalıcı marj"), ("Reel WACC", w, "pc", f"özkaynak {P(ke)}, borç payı {P(m.wd * 100)}", "str"), ("İma edilen FD/FAVÖK", ev / ebitda if ebitda > 0 and ev > 0 else None, "x", f"şu an {tr.fmt(r.get('fd_favok'), 1)}x" if r.get("fd_favok") else None, "str")]),
            U.row(U.table("Nakit akımı projeksiyonu, " + c.sub, [U.col("y", "Dönem"), U.col("g", "Büyüme", "pct"), U.col("s", "Satış", "big"), U.col("eb", "FAVÖK", "big"), U.col("tax", "Vergi", "big"), U.col("cx", "Yatırım", "big"), U.col("wc", "İşl. serm.", "big"), U.col("fc", "Serbest nakit", "big"), U.col("pv", "Bugünkü değer", "big")], rows, nosort=True, search=False),
                  U.kv("Firma değerinden hisse değerine, TL", [("Firma değeri", ev, "big"), ("Net borç", nd, "big"), ("Azınlık payı", m.share or None, "big", "Defter değeriyle")] + _bridge(m.fw, ev - nd - m.share, n) + [("Piyasa değeri", mcap, "big"), ("10. yıldan sonrasının payı", tvp, "pc", "Firma değerinin sonsuz değerden gelen kısmı; yüksekse sonuç varsayımlara çok duyarlıdır"), ("Son 12 ay satış", rev, "big"), ("Amortisman / satış", da, "pc"), ("Yatırım / satış, 10. yıl", da + gt * m.kf / 100, "pc", "Aşınma ve kalıcı büyümenin gerektirdiği yatırım"), ("Reel satış büyümesi", m.uc, "pct", f"Son {m.ucn} yılın yıllık ortalaması" if m.ucn else "")], cols=1, note=_betafarki(b1, v["beta"]) or None), w=(3, 1.2)),
            U.row(U.heat("Hisse değeri, TL: WACC ve sonsuz büyüme", [P(a) for a in ws], [P(b) for b in gs], sens, f="px", scale="dir", lo=lo, hi=hi, mid=px, note="Satır: reel WACC. Sütun: sonsuz büyüme. Renk bugünkü fiyata göre. " + YOK), isi2), son]


def _betafarki(b1: Optional[float], b: float) -> str:
    """DES'teki betayla buradaki aynı değilse nedeni"""
    return f"Beta burada {tr.fmt(b, 2)}, DES'te {tr.fmt(b1, 2)}: uç betalar kalıcı olmadığı için hesapta 1'e üçte bir yaklaştırılır." if b1 is not None and abs(b1 - b) >= 0.05 else ""


def _tahmin(code: str, f: fin.Fin) -> Optional[Tuple[str, float]]:
    """Kurumun satış tahmini, son açıklanan yıldan son tahmin yılına yıllık ve reel. Tahmini sabit parayla yapılmayan şirkette büyüme enflasyonu da içerir, kıyaslanmaz."""
    T = yillar(_card(code), f)
    if not T or T["mode"] != "reel":
        return None
    ys = [e["year"] for e in T["es"] if (T["val"].get(("sales", e["year"])) or 0) > 0]
    a, b = T["now"]["year"] - 1, max(ys, default=0)
    if a not in ys or b <= a:
        return None
    x = ((T["val"]["sales", b] / T["val"]["sales", a]) ** (1 / (b - a)) - 1) * 100
    return f"İş Yatırım tahmini, {b} sonuna", x


def _residual(c, f, r, m: deger.Model, v: dict, how: str, t: str, i0: int) -> list:
    """Finansal şirketler için reel artık kazanç modeli."""
    d, ke, eq, px, n, b1 = m.d, m.ke(v), m.eq, m.px, m.n, (market.snap()[1].get(c.code) or {}).get("beta")
    v["roe"] = c.num("roe", "Bugünkü reel ROE, %", d["roe"], -40, 60, w=56)
    v["rt"] = rt = c.num("rt", "Normal reel ROE, %", d["rt"], -10, 40, w=56)
    v["ny"] = ny = c.num("ny", "Normalleşme, yıl", 3, 1, 10, w=46)
    v["po"] = c.num("po", "Dağıtım oranı, %", d["po"], 0, 100, w=50)
    kendi = _hukum.kutular(c, t, i0)
    uyar, uyarilar = _hukum.uyarici(c, t)
    pos = lambda x: x if x > 0 else None
    (oz, rows), val, roe_n = m.akim(v), pos(m.deger(v)), m.nominal
    if val is None:
        uyar("Bu varsayımlarla özkaynağa değer kalmıyor: reel kârlılık, özkaynak maliyetinin çok altında.")
    imp = m.ima(v)
    ks, rs = [ke - 2, ke - 1, ke, ke + 1, ke + 2], _hukum.sutunlar(m, v, imp) if t == "bekle" else [rt - 6, rt - 3, rt, rt + 3, rt + 6]
    # Satırda özkaynak maliyeti değişir, değerin bugüne taşındığı oran bugünkü varsayımda kalır
    ps = lambda x: x / n * m.fw["k"] + m.fw["add"] - m.fw["div"]
    sens = [[pos(ps(m.akim(dict(v, rf=v["rf"] + a - ke), rt=b)[0])) for b in rs] for a in ks]
    c.src("Hesaplandı", None, "", f"ülke primi {how}")
    isi = U.heat("Hisse değeri, TL: özkaynak maliyeti ve normal ROE", [_pct(a) for a in ks], [_pct(b) for b in rs], sens, f="px", scale="dir", lo=px * 0.4, hi=px * 1.6, mid=px, note="Satır: reel özkaynak maliyeti. Sütun: normalleşmiş reel ROE. " + YOK)
    son = U.note("ROE bugünkü reel düzeyinden başlayıp seçilen sürede normal düzeye doğrusal olarak gelir. Varsayılan normal düzey özkaynak maliyetine eşittir, yani uzun vadede ek değer üretilmediği kabul edilir; 10. yıldan sonra ek değer eklenmez. Yatırım tavsiyesi değildir.")
    if t == "bekle":
        return [_hukum.bekle(m, v)] + uyarilar + [
                _hukum.tek(c, kendi, [("Hesaplanan değer, TL", val, "px"), ("Fiyat, TL", px, "px"), ("Fiyata göre fark", (val / px - 1) * 100 if val else None, "pct"), ("Son 12 ay ROE", roe_n, "pc", f"reel {_pct(m.son or 0)}. Banka tabloları nominaldir; reel ROE yıllık TÜFE ile arındırılmıştır"), ("Reel özkaynak maliyeti", ke, "pc"), ("İma edilen PD/DD", oz / eq, "x", f"şu an {tr.fmt(r.get('pddd'), 2)}x" if r.get("pddd") else "")], None, _betafarki(b1, v["beta"])),
                isi, son]
    return [U.tiles([("Hesaplanan değer, TL", val, "px", (val / px - 1) * 100, "pct", "Hisse başı, bugünkü alım gücüyle") if val else ("Hesaplanan değer, TL", None, "px", "bu varsayımlarla değer çıkmıyor", "str"), ("Fiyat, TL", px, "px"), ("Fiyatın ima ettiği normal ROE", imp, "pc", f"reel, {tr.fmt(ny, 0)}. yıldan 10. yıla", "str", "Öteki varsayımlar sabitken bugünkü fiyatı haklı çıkaran reel özkaynak kârlılığı"), ("Reel özkaynak maliyeti", ke, "pc"), ("Son 12 ay ROE", roe_n, "pc", f"reel {_pct(m.son or 0)}", "str", "Banka tabloları nominaldir; reel ROE yıllık TÜFE ile arındırılmıştır"), ("İma edilen PD/DD", oz / eq, "x", f"şu an {tr.fmt(r.get('pddd'), 2)}x" if r.get("pddd") else None, "str")]),
            U.row(U.table("Artık kazanç, " + c.sub, [U.col("y", "Dönem"), U.col("b", "Özkaynak", "big"), U.col("roe", "ROE", "pc"), U.col("e", "Kâr", "big"), U.col("ex", "Artık kazanç", "big", tip="(ROE − özkaynak maliyeti) × özkaynak"), U.col("pv", "Bugünkü değer", "big")], rows, nosort=True, search=False), isi, w=(1, 1)),
            U.kv("Özkaynak değerinden hisse değerine, TL", [x for x in _bridge(m.fw, oz, n) if x] + [("Piyasa değeri", m.mcap, "big")], cols=3, note=_betafarki(b1, v["beta"]) or None), son]


# --- EE ----------------------------------------------------------------------------------------------------------
def _card(code: str) -> dict:
    """Depodaki şirket kartı; kaynağa gitmez."""
    r = cache.read("card:" + code)
    return kart(r[0]) if r else {}


def kart(x: dict) -> dict:
    """Kaynak, satırı olmayan yılları da başlığa yazabiliyor ve yıllar kayıyor; açıklanan yıl en geç geçen yıldır, fazlası kaymadır."""
    es = x.get("est") or []
    off = max((e["year"] for e in es if e.get("actual")), default=0) - cal.today() // 10000 + 1
    return dict(x, est=[dict(e, year=e["year"] - off) for e in es]) if off > 0 else x


def _next(es: List[dict]) -> Optional[dict]:
    return min((e for e in es if not e["actual"]), key=lambda e: e["year"], default=None)


def _chg(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return (a / b - 1) * 100 if a is not None and b and b > 0 else None


KALEM = (("sales", "Satış", "rev"), ("prem", "Kazanılmış prim", "prem"), ("nii", "Net faiz geliri", "nii"), ("ebitda", "FAVÖK", "ebitda"), ("net", "Net kâr", "net"), ("equity", "Özkaynak", "eq"), ("deposits", "Mevduat", "deposits"))


def yillar(card: dict, f: Optional[fin.Fin]) -> Optional[dict]:
    """Kurumun yıllık tahminleri, EE ve ANR için tek yerden: es yıllar (gerçekleşen son yıl ve tahminler), val {(kalem, yıl): TL}, mode ve to tutarların parası, own şirketin tablosundan aynı parayla okur.
    Gerçekleşen yıl şirketin tablosundan alınır; kaynağın kendi sütunu yıl sonlarını bir sonraki yılın parasına taşıdığı için yalnız tablo yoksa kullanılır (src)."""
    es = sorted(kart(card).get("est") or [], key=lambda e: e["year"])
    now = _next(es)
    if not now:
        return None
    to, y0, mode = now["year"] * 100 + 12, now["year"] - 1, "reel" if f and f.tms else "tl"
    own = lambda k, p, v: f.get(k, p, v, mode, to) if f and f.real(p) == p else None      # özel hesap dönemlerinde yıl sonları çakışmaz
    items = [(k, n, fk) for k, n, fk in KALEM if any(e.get(k) for e in es if not e["actual"])]          # hayat sigortasında kaynak prim tahminini sıfır yazıyor
    es, val, src = [e for e in es if e["year"] >= y0], {}, False
    for k, _, fk in items:
        for e in es:
            v = own(fk, e["year"] * 100 + 12, "y") if e["actual"] else None
            src = src or e["actual"] and v is None and k == "net"
            val[k, e["year"]] = v if v is not None else e[k] * 1e6 if e.get(k) is not None else None
    return {"es": es, "now": now, "items": items, "val": val, "own": own, "mode": mode, "to": to, "src": src}


@fn("EE", "Analist tahminleri", "Hisse", kinds=("EQ",), alias=("TAHMIN",), topics=("fin",), desc="Satış, FAVÖK ve kâr tahminleri; yılın gidişi, revizyonlar, ileri çarpanlar ve sektör kıyası", ex="THYAO EE",
    only=("Tahminler İş Yatırım'dan gelir ve yalnız BIST şirketlerini kapsar. Yabancı hissede beklenen kârla hesaplanan ileri F/K DES'tedir.", "DES ERN RV"))
def ee(c):
    """Tahminler tek kurumundur (İş Yatırım), piyasa ortalaması değildir. Gerçekleşen yıl şirketin tablosundan alınır; kaynağın kendi sütunu yıl sonlarını bir sonraki yılın parasına taşıdığı için kullanılmaz.
    Enflasyon muhasebesi uygulayan şirkette geçmiş rakamlar tahmin yılının sonundaki paraya getirilir; böylece bu yılın büyümesi reeldir. Yayımlanmamış ayların TÜFE'si son üç ayın hızıyla uzatılır."""
    ttl = 3 * 86400 if _card(c.code).get("v") == isy.CARD_V else 0
    x = kart(c.cached("card:" + c.code, ttl, lambda: isy.card(c.code), src="İş Yatırım"))
    es = sorted(x.get("est") or [], key=lambda e: e["year"])
    q, rec, a = c.quote(), x.get("rec") or {}, x.get("avg") or {}
    t, td, tag = market.target(c.code, x)
    if not es and not t:
        raise NoData(f"{c.code} için yayımlanmış analist tahmini yok", f"İş Yatırım yalnız takip ettiği yaklaşık 70 şirket için tahmin yayımlar; listesi `ANR` ekranında. Açıklanan sonuçlar: `{c.code} ERN`.")
    now = _next(es)
    hist = lambda k: a[k] / (1 + a[k + "_prem"] / 100) if a.get(k) and a.get(k + "_prem") is not None and a[k + "_prem"] > -95 else None
    fwd = f"{now['year']} tahminiyle" if now else ""
    out = [U.tiles([("Hedef fiyat", t, "px", None if td and ca.split(c.code, td) else _chg(t, q["px"]), "pct", "Altta: son fiyata göre potansiyel", f"{c.code} ANR"), ("Tavsiye", tag, "str", td, "date", "Altta: öneri tarihi")]
                   + [(f"{n}, {fwd}", a[k], "x", f"geçmiş ortalaması {tr.fmt(hist(k), 1)}x" if hist(k) else None, "str", f"Hisse kendi geçmiş ortalamasına göre {tr.pct(a[k + '_prem'], 0, True)}" if hist(k) else None) for k, n in (("pe", "F/K"), ("ev_ebitda", "FD/FAVÖK"), ("pb", "PD/DD")) if a.get(k)])]
    if not now:
        return out + [U.note(f"{c.code} için hedef fiyat var, yıllık tahmin tablosu yayımlanmamış.")]
    try:
        f = _load(c, 8)
    except NoData:
        f = None
    T = yillar(x, f)
    es, items, val, own, mode, to, src, y0 = [T[k] for k in ("es", "items", "val", "own", "mode", "to", "src")] + [now["year"] - 1]
    lab = [f"{e['year']}{'' if e['actual'] else ' T'}" for e in es]
    chg = lambda k: [_chg(val[k, e["year"]], val.get((k, e["year"] - 1))) for e in es]
    rows = []
    for k, n, _ in items:
        rows.append(dict({"n": n, "_f": "big", "_s": "b"}, **{l: val[k, e["year"]] for l, e in zip(lab, es)}))
        rows.append(dict({"n": "değişim", "_f": "pct", "_s": "i1"}, **dict(zip(lab, chg(k)))))
    loss = lambda e, k: e.get(k) if (e.get(k) or 0) >= 0 else U.cell(None, "Zarar bekleniyor, çarpan anlamsız")
    for k, n, u in (("roe", "Özkaynak kârlılığı", "pc"), ("pe", "F/K", "x"), ("ev_ebitda", "FD/FAVÖK", "x"), ("ev_sales", "FD/Satış", "x"), ("pb", "PD/DD", "x"), ("yield", "Temettü verimi", "pc"), ("dps", "Hisse başı temettü", "n2")):
        if any(e.get(k) is not None for e in es):
            rows.append(dict({"n": n, "_f": u}, **{l: e.get(k) if k in ("roe", "yield", "dps") else loss(e, k) for l, e in zip(lab, es)}))
    dec = tr.month(to)
    # Kapsamdaki TMS 29 şirketlerinde gelecek yılların medyan satış artışı %2-3, ötekilerde %28-30: kurum ilkini sabit parayla tahmin ediyor.
    why = "T: tahmin. " + (f"{y0} rakamları {dec} parasına getirildi. Kurum bu şirketi sabit parayla tahmin ettiği için değişimler enflasyondan arındırılmıştır." if mode == "reel" else "Rakamlar ve değişimler nominaldir, enflasyonu içerir.") + (f" {y0} sütunu kaynaktan alındı: şirketin tablosunda bu yıl yok." if src else "")
    e0 = next((e for e in es if e["actual"]), {})
    mine = own("ebitda", y0 * 100 + 12, "y") if e0.get("ebitda") else None
    gap = _chg(e0["ebitda"] * 1e6, mine) if mine and mine > 0 else None
    if gap is not None and 10 < abs(gap) < 400:
        why += f" Kurumun FAVÖK tanımı farklı: {y0} için tablodan hesaplanana göre {tr.pct(gap, 0, True)}. FAVÖK değişimini buna göre oku."
    odd = []
    for k, n, fk in items:
        p = y0 * 100 + 12
        v = f.get(fk, p, "y", "tl") if k != "ebitda" and e0.get(k) and f and f.real(p) == p else None
        z = _chg(e0[k] * 1e6, v * f.undone.get(p, 1.0)) if v and v > 0 else None
        if z is not None and abs(z) > 3:
            odd.append(f"{n if n.isupper() else n[0].lower() + n[1:]} {tr.pct(z, 0, True)}")
    if odd:
        why += f" Kurumun {y0} rakamı şirketin tablosundan farklı ({', '.join(odd)}); büyük olasılıkla solo tabloyu kullanıyor. Gerçekleşme ve değişim oranları bu kadar kayabilir."

    # Yılın gidişi: açıklanan dönemler tahminin ne kadarını doldurdu, kalan döneme ne kalıyor
    if f and f.last // 100 == now["year"] and f.last % 100 < 12 and f.real(f.last) == f.last:
        p, w = f.last, []
        for k, n, fk in items:
            if fk not in f.F:
                continue
            tot, y1, p1 = val[k, now["year"]], val.get((k, y0)), own(fk, p - 100, "ytd")
            done = own(fk, p, "ytd")
            if tot is None or done is None:
                continue
            left, was = tot - done, y1 - p1 if y1 is not None and p1 is not None else None
            w.append({"n": n, "est": tot, "done": done, "share": done / tot * 100 if tot > 0 else None, "was": p1 / y1 * 100 if p1 is not None and y1 and y1 > 0 else None, "left": left, "ly": was, "need": U.cell("tahmin aşıldı", f="str") if left <= 0 < tot else _chg(left, was)})
        if w:
            m, k = p % 100, 12 - p % 100
            out.append(U.table("Yılın gidişi", [U.col("n", "TL"), U.col("est", f"{now['year']} tahmini", "big"), U.col("done", f"İlk {m} ay", "big"), U.col("share", "Gerçekleşen", "pc", tip="İlk dönemlerin yıllık tahmine oranı"), U.col("was", "Geçen yıl aynı noktada", "pc", tip="Geçen yılın aynı dönemi, geçen yılın tamamının yüzde kaçıydı"),
                                                U.col("left", f"Kalan {k} aya düşen", "big"), U.col("ly", "Geçen yıl aynı aylar", "big"), U.col("need", "Gereken değişim", "pct", tip="Tahminin tutması için kalan ayların geçen yılın aynı aylarına göre değişmesi gereken oran")], w, nosort=True, search=False,
                               note=(f"Bütün tutarlar {dec} parasıyla ({'reel' if mode == 'reel' else 'nominal'} karşılaştırma). Tahminin hangi ayın parasıyla yapıldığı kaynakta yazmıyor; yıl sonu parası varsayıldı." if mode == "reel" else "Tutarlar nominaldir.")))
    rv = [r for r in x.get("rev") or [] if any(r[k] is not None for k in ("w1", "m1", "m3")) and r["year"] == now["year"]]
    names = {k: n for k, n, _ in items}
    back = lambda r, k: None if r[k] is None else _chg(r["v"], r["v"] - r[k]) if r["v"] - r[k] > 0 else None
    blk = []
    if rv:
        blk.append(U.table(f"{now['year']} tahmininin revizyonu", [U.col("n", "Kalem"), U.col("v", "Tahmin, TL", "big"), U.col("d", "Son güncelleme", "date"), U.col("w1", "1 hafta", "pct"), U.col("m1", "1 ay", "pct"), U.col("m3", "3 ay", "pct")],
                           [{"n": names.get(r["k"], r["k"]), "v": r["v"] * 1e6, "d": r["d"], "w1": back(r, "w1"), "m1": back(r, "m1"), "m3": back(r, "m3")} for r in rv], nosort=True, search=False, note="Tahminin o kadar süre önceki hâline göre değişimi."))
    elif x.get("rev"):
        blk.append(U.note("Tahminler son üç ayda başka para birimine çevrildiği için kaynağın verdiği revizyon farkları anlamsız; gösterilmiyor."))
    if rec:
        h = bars.hist(c.sym, ago(days=130), adj="split")
        at = bars.asof(h["d"], h["c"], 12)
        w = [{"n": "Şimdi", "rec": (rec.get("w1") or {}).get("rec"), "t": t, "px": q["px"], "up": _chg(t, q["px"])}]
        for k, n, dd in (("m1", "1 ay önce", 30), ("m3", "3 ay önce", 91)):
            r = rec.get(k) or {}
            px = at(ago(days=dd))
            w.append({"n": n, "rec": r.get("rec"), "t": r.get("px"), "px": px, "up": _chg(r.get("px"), px)})
        blk.append(U.table("Hedef fiyatın seyri", [U.col("n", "Zaman"), U.col("rec", "Tavsiye"), U.col("t", "Hedef", "px"), U.col("px", "O günkü fiyat", "px"), U.col("up", "Potansiyel", "pct")], w, nosort=True, search=False, cmd=f"{c.code} ANR"))
    if blk:
        out.append(U.row(*blk) if len(blk) > 1 else blk[0])
    hue = {"sales": 1, "prem": 1, "nii": 1, "ebitda": 2, "net": 3, "equity": 4}
    ch = lambda *ks: U.bars(" ve ".join(w if i == 0 else w[0].lower() + w[1:] if w != "FAVÖK" else w for i, w in enumerate(n for k, n, _ in items if k in ks)), lab, [{"name": n, "v": [val[k, e["year"]] for e in es], "color": hue[k]} for k, n, _ in items if k in ks], f="big", h=190)
    has = {k for k, _, _ in items}
    out.append(U.row(ch("sales"), ch("ebitda", "net")) if "sales" in has and "ebitda" in has else U.row(ch("sales", "prem", "nii", "net"), ch("equity")) if "equity" in has else ch("sales", "prem", "nii", "net"))
    out.append(U.table("Yıllık tahminler", [U.col("n", "TL")] + [U.col(l, l, "big") for l in lab], rows, nosort=True, search=False, note=why))
    peers = []
    for code, name in mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ' AND active=1 AND sector=? ORDER BY code", (c.r.get("sector") or "?")):
        y = x if code == c.code else _card(code)
        n1 = _next(y.get("est") or [])
        if not n1 and not y.get("target"):
            continue
        n2 = next((e for e in y.get("est") or [] if n1 and e["year"] == n1["year"] + 1), {})
        px = quotes.get("EQ:" + code)["px"]
        r = next((r for r in y.get("rev") or [] if r["k"] == "net"), None)
        peers.append({"code": U.link(code, "EQ:" + code), "name": name, "rec": ((y.get("rec") or {}).get("w1") or {}).get("rec"), "up": _chg(y.get("target"), px), "pe": loss(n1 or {}, "pe"), "pe2": loss(n2, "pe"), "ev": loss(n1 or {}, "ev_ebitda"), "pb": loss(n1 or {}, "pb"),
                      "g": _chg(n2.get("net"), (n1 or {}).get("net")), "rv": back(r, "m1") if r else None, "_s": "hl" if code == c.code else ""})
    if len(peers) > 1:
        yy = now["year"]
        cols = [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("rec", "Tavsiye"), U.col("up", "Potansiyel", "pct"), U.col("pe", f"F/K {yy}T", "x"), U.col("pe2", f"F/K {yy + 1}T", "x"), U.col("ev", f"FD/FAVÖK {yy}T", "x"), U.col("pb", f"PD/DD {yy}T", "x"), U.col("g", f"Net kâr {yy + 1}T/{yy}T", "pct"), U.col("rv", "Kâr tahmini, 1 ay", "pct")]
        ms = {k: med([p[k] for p in peers if not isinstance(p[k], dict)]) for k in ("up", "pe", "pe2", "ev", "pb", "g", "rv")}
        out.append(U.table(f"Aynı sektörde tahmin yapılanlar: {c.r['sector']}", [k for k in cols if k["id"] in ("code", "name", "rec") or any(p[k["id"]] is not None for p in peers)], peers, search=False, foot=dict({"code": "Medyan"}, **ms), limit=25))
    return out

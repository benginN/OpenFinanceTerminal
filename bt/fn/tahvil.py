"""Tahvil ekranları: BOND (TL tahvil), EUB (Eurobond), YAS (tahvil hesabı) ve BOND/EUB türlerinin DES ayrıntısı."""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, bonds, inst, opt, quotes, series, stats
from . import fn
from . import ui as U
from ._ortak import ago, detail, med, politika

BIST = "Borsa İstanbul borçlanma araçları bülteni"
ZIRAAT = "Ziraat Bankası Eurobond fiyatları"
GOLD_G = 31.1034768


def xy(title: str, x: Tuple[str, str], y: Tuple[str, str], lines: Sequence[dict] = (), pts: Sequence[dict] = (), **kw) -> dict:
    """Yatay ekseni tarih olmayan grafik (web/js/panels/tahvil.js). lines: {n, p: [(x, y)], c, dash}. pts: {x, y, l, n, g, cmd, t}. kw: groups, refs, vrefs, h, note, sub"""
    r = lambda v: None if v is None else round(v, 5)
    return U.custom("tahvil", dict({"title": title, "x": {"label": x[0], "f": x[1]}, "y": {"label": y[0], "f": y[1]}, "lines": [dict(q, p=[(r(a), r(b)) for a, b in q["p"] if a is not None and b is not None]) for q in lines if q and q["p"]],
                                    "pts": [dict(p, x=r(p["x"]), y=r(p["y"])) for p in pts if p["x"] is not None and p["y"] is not None]}, **kw))


def serie(sid: str) -> dict:
    """Serinin son değeri; okunamazsa boş sözlük."""
    try:
        return series.last(sid) or {}
    except (FetchError, UserError):
        return {}


def px_of(sym: str) -> Optional[float]:
    try:
        return quotes.get(sym)["px"]
    except (FetchError, UserError):
        return None


def hist_at(sym: str, start: int) -> Callable[[int], Optional[float]]:
    """Depodaki kapanışlardan 'o gün ya da öncesi' okuyucusu; kaynağa gitmez."""
    try:
        h = bars.hist(sym, start, fresh=False)
        return bars.asof(h["d"], h["c"])
    except (FetchError, UserError):
        return lambda d: None


def term(t: float, lik: bool = False) -> str:
    """0.25 → 3 ay, 2 → 2 yıl; lik: 3 aylık, 2 yıllık"""
    n = f"{round(t * 12)}" if t < 0.99 else f"{t:g}".replace(".", ",")
    if lik:
        return f"{n} aylık" if t < 0.99 else f"{n} yıllık"
    return f"{n} ay" if t < 0.99 else f"{n} yıl"


def _bps(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None else (a - b) * 100


def P2(v: Optional[float], dec: int = 2) -> Optional[str]:
    """Kutularda iki ondalıklı yüzde; tahvilde ikinci ondalık önemlidir."""
    return None if v is None else f"{'−' if round(v, dec) < 0 else ''}%{tr.fmt(abs(v), dec)}"


def BP(v: Optional[float], sg: bool = False) -> Optional[str]:
    """Düzey olarak baz puan (ülke primi, eğim): renksiz yazılır, çünkü renk yalnız değişimi anlatır."""
    return None if v is None else f"{tr.fmt(v, 0, sg)} bp"


def duz(v: Optional[float]) -> Optional[dict]:
    """Değişim olmayan işaretli hücre: işareti kalır, rengi olmaz."""
    return None if v is None else U.cell(v, c="duz")


def dolu(cols: List[dict], rows: List[dict]) -> List[dict]:
    """Hiçbir satırda değeri olmayan sütun çizilmez: değişken faizlinin kuponu ve getirisi hiç yoktur."""
    return [q for q in cols if any(r.get(q["id"]) is not None for r in rows)]


def _short(m: int) -> str:
    """20310416 → Nis 31"""
    return tr.day(m).split(" ", 1)[1].replace(" 20", " ")


# --- BOND ----------------------------------------------------------------------------------------------------
@fn("BOND", "TL tahvil", "Tahvil", opt=("BOND",), alias=("TAHVIL", "DIBS", "EGRI"), topics=("eod",), refresh=300, ex="BOND",
    desc="TL verim eğrisi, reel getiri ve başabaş enflasyon, bütün devlet tahvilleri, özel sektör kâğıtları, para piyasası; ISIN yazılırsa geçmişi")
def bond(c):
    """Bülten tahvilin türünü ve kuponunu yazmaz. İhraççı, vade, para birimi ve kira sertifikası olduğu ISIN'den okunur. Kupon, fiyat ile getiriden geri çözülür. Tür de bu ikisinden anlaşılır:
    getirisi nominal düzeyin çok altındaki TÜFE'ye endeksli, bültenin getiri hesaplamadığı değişken faizli, fiyatı binlerce lira olan altına dayalıdır. Değişken faizlinin TLREF'e mi ihale faizine mi bağlı olduğu bu veriden ayırt edilemez."""
    if not bonds.days():
        raise NoData("Tahvil bülteni henüz inmedi", "SRC ekranında “ttb” işinin durumuna bakabilirsin.")
    bonds.register()
    if c.r:
        return paper(c, c.code)
    if c.args:
        i = tr.upper(c.args[0])
        if mdb.val("SELECT 1 FROM ttb WHERE isin=? LIMIT 1", i) and re.match(r"^TR[A-Z]", i):
            r = inst.get(f"BOND:{i}")
            if r:
                c.r, c.sym, c.code = r, r["sym"], r["code"]
            return paper(c, i)
        c.warn(f"“{c.args[0]}” bülten arşivinde yok; genel görünüm açıldı.")
    return board(c)


def _yl(r: tuple, mode: str) -> Optional[float]:
    return r[4] if mode == "b" else r[3]


def _chg(x: dict, r: tuple, n: int, i: int = 4) -> Optional[float]:
    """Satırın i alanının n takvim günü öncesine göre farkı; arada işlem yoksa boş."""
    t = tr.ymd(tr.to_date(r[0]) - dt.timedelta(days=n))
    lo = tr.ymd(tr.to_date(r[0]) - dt.timedelta(days=n + max(6, n // 2)))
    p = next((q for q in reversed(x["rows"]) if lo <= q[0] <= t and q[i] is not None), None)
    return None if p is None or r[i] is None else r[i] - p[i]


def _fits(d: int) -> List[Tuple[str, bonds.Fit]]:
    out = []
    for n, k in (("Bugün", 0), ("1 hafta önce", 7), ("1 ay önce", 30), ("3 ay önce", 91)):
        q = bonds.day_before(d, k) if k else d
        f = bonds.fit(q) if q else None
        if f and (not k or (tr.to_date(d) - tr.to_date(q)).days <= k + 6):
            out.append((n if k else tr.day(d), f))
    return out


def board(c):
    mode = c.opt("g", "Getiri", [("b", "Bileşik"), ("s", "Basit")], tip="Basit: bültenin kuponlu tahvilde kullandığı, yarı yıllık bileşik getiri. Bileşik: yılda bir bileşik karşılığı; enflasyon ve mevduatla kıyaslanacak olan budur")
    old = c.flag("hep", "30 gündür işlem görmeyenler de", False)
    bk, ds = bonds.book(), bonds.days()
    d = ds[-1]
    c.src(BIST, d, "eod")
    fs = _fits(d)
    if not fs:
        raise NoData("Son bültende verim eğrisi çizecek kadar işlem yok", "ISIN yazarak tek bir tahvile bakabilirsin.")
    f = fs[0][1]
    F_ = {n: q for n, q in fs}
    w, m, q3 = F_.get("1 hafta önce"), F_.get("1 ay önce"), F_.get("3 ay önce")
    val = (lambda q, t: q.par(t)) if mode == "b" else (lambda q, t: bonds.simple(q.par(t), round(t * 365)))
    top = int(f.t1) if f.t1 >= 8 else None
    T = [t for t in (0.25, 0.5, 1, 2, 3, 5, 7) if f.t0 - 0.06 <= t <= f.t1 + 0.1] + ([top] if top else [])
    long = T[-1]
    lab = "Yıllık bileşik getiri, %" if mode == "b" else "Basit getiri, %"

    # gerçek getiri: TÜFE'ye endeksliler
    reals = []
    lim = ds[-23] if len(ds) > 23 else ds[0]
    for x in bk.values():
        if x["typ"] != "TUFE":
            continue
        r = next((r for r in reversed(x["rows"]) if r[3] is not None), None)
        if r and (r[0] >= lim or old):
            nf = bonds.fit(r[0])
            n = nf.par(r[1] / 365) if nf and r[1] / 365 <= nf.t1 + 0.1 else None
            reals.append((x, r, n, ((1 + n / 100) / (1 + r[4] / 100) - 1) * 100 if n is not None and r[4] is not None else None, sum(q[5] for q in x["rows"] if q[0] >= lim)))
    ref = max((q for q in reals if q[1][1] > 365 and q[3] is not None), key=lambda q: q[4], default=None)

    tl, pol, b12, b24, bf12, tufe = serie("TLREF"), serie("POLITIKA"), serie("BEK12"), serie("BEK24"), serie("BEKFAIZ12"), serie("TUFE.Y")
    tlc = ((1 + tl["v"] / 36500) ** 365 - 1) * 100 if tl.get("v") else None
    slope = val(f, long) - val(f, 2)
    kur = {k: hist_at(f"FX:{k}TRY", ago(days=60)) for k in ("USD", "EUR")}
    byday: Dict[int, float] = {}
    for x in bk.values():
        for r in x["rows"]:
            if r[0] >= ds[-21:][0]:         # döviz tahvilinin hacmi bültende kendi para biriminde yazar
                byday[r[0]] = byday.get(r[0], 0) + r[5] * ((kur[x["ccy"]](r[0]) or 0) if x["ccy"] in kur else 1)
    gvol, avg = byday.get(d, 0), med([v for q, v in byday.items() if q != d])
    tur = "yıllık bileşik" if mode == "b" else "basit"
    tiles = [(term(t, True), P2(val(f, t)), "str", _bps(val(f, t), val(w, t)) if w else None, "bp", f"Bu vadedeki Hazine tahvilini bugün alıp vadeye kadar tutanın {tur} getirisi; verim eğrisinden okunur") for t in (1, 2, 5, long) if t in T]
    tiles += [(f"Eğim, {term(long)} − 2 yıl", BP(slope * 100), "str", _bps(slope, val(w, long) - val(w, 2)) if w else None, "bp", "Uzun ve kısa vadeli getirinin farkı. Eksi: uzun vade kısadan düşük, yani piyasa faizin ve enflasyonun gerilemesini bekliyor"),
              ("TLREF, bileşik", P2(tlc), "str", f"basit %{tr.fmt(tl['v'], 2)}" if tl.get("v") else None, "str", "Gecelik referans faiz her gün yeniden yatırılırsa yılda bu getiriyi verir")]
    if ref:
        tiles += [("Reel getiri", P2(ref[1][4]), "str", f"{_short(ref[0]['maturity'])} TÜFE'li, {tr.day(ref[1][0], False)}", "str", f"Bir yıldan uzun, en çok işlem gören TÜFE'ye endeksli tahvilin enflasyon üstü yıllık bileşik getirisi. Her gün işlem görmez; son işlemi {tr.day(ref[1][0])}", f"{ref[0]['isin']} BOND"),
                  ("Başabaş enflasyon", P2(ref[3]), "str", f"anket, 24 ay: %{tr.fmt(b24['v'], 1)}" if b24.get("v") else None, "str", "Alttaki sayı TCMB anketindeki 24 ay sonrası enflasyon beklentisi. Yıllık enflasyon başabaşın üstünde olursa TÜFE'ye endeksli, altında olursa sabit kuponlu tahvil daha çok kazandırır")]
    tiles.append(("Günün hacmi", gvol, "big", f"olağanı {tr.big(avg)}" if avg else None, "str", "Devlet tahvillerinin kesin alım satımı, normal emirler, TL. Olağanı: son 20 günün medyanı"))
    out: List[Optional[dict]] = [U.tiles(tiles, note=f"Vadeli kutular Hazine tahvilinin {tur} getirisidir. Renkli küçük sayılar bir haftalık değişim; 100 bp (baz puan) = 1 puan.")]

    grid = lambda q: [q.t0 + (q.t1 - q.t0) * (i / 90) ** 1.6 for i in range(91)]
    pts = []
    for x in bk.values():
        if x["typ"] not in ("SABIT", "KUPONSUZ"):
            continue
        r = x["rows"][-1]
        if r[0] < ds[-3 if len(ds) > 3 else 0] or _yl(r, mode) is None or r[1] < 14:
            continue
        rc = bonds.rich(x, r, f)
        pts.append({"x": r[1] / 365, "y": _yl(r, mode), "l": _short(x["maturity"]), "n": x["isin"], "g": 1 if x["sukuk"] else 0, "cmd": f"{x['isin']} BOND",
                    "t": [["Fiyat", tr.fmt(r[2], 3)], ["Kupon", f"%{tr.fmt(x['coupon'], 2)}" if x["coupon"] else "kuponsuz"], ["Eğriye göre", f"{tr.fmt(rc, 0, True)} bp" if rc is not None else "–"], ["Hacim", tr.big(r[5]) + " TL"]]})
    rows = []
    for t in T:
        fwd = f.fwd(t, t + 1) if t + 1 <= f.t1 + 0.15 else None
        rows.append({"t": term(t), "y": val(f, t), "w": _bps(val(f, t), val(w, t)) if w else None, "m": _bps(val(f, t), val(m, t)) if m else None, "q": _bps(val(f, t), val(q3, t)) if q3 else None, "z": f.zero(t), "f": fwd})
    chart = xy("Verim eğrisi", ("Vadeye kalan yıl", "n1"), (lab, "n2"), [{"n": n, "p": [(t, val(q, t)) for t in grid(q)], "dash": i > 1, "c": (1, 2, 3, 4)[i], "smooth": 1} for i, (n, q) in enumerate(fs[:3])], pts, groups=["Tahvil ve bono", "Kira sertifikası"], gcol=[1, 6], h=430,
               note=f"Çizgi, sabit kuponlu ve kuponsuz {f.n} Hazine kâğıdının fiyatlarına oturtulan eğridir (Nelson–Siegel, hacimle ağırlıklı; ortalama sapma {tr.fmt(f.err, 0)} bp). Kira sertifikaları eğriye girmez; getirileri çoğunlukla daha düşüktür.")
    vade = U.table("Vadeye göre getiri", [U.col("t", "Vade"), U.col("y", "Getiri", "pc", dec=2), U.col("w", "1 hafta", "bp", tip="Getirinin bir haftalık değişimi"), U.col("m", "1 ay", "bp", tip="Getirinin bir aylık değişimi"), U.col("q", "3 ay", "bp", tip="Getirinin üç aylık değişimi"), U.col("z", "Kuponsuz", "pc", dec=2, tip="Ara ödemesi olmayan, tek ödemeli paranın yıllık bileşik faizi. Kuponlu tahvilin getirisi bunların karışımıdır"),
                                          U.col("f", "Sonraki 1 yıl", "pc", dec=2, tip="Eğrinin, bu vadenin sonundan başlayan bir yıl için ima ettiği yıllık bileşik faiz. İçinde vade primi de vardır")], rows, nosort=True, search=False)
    y1 = f.par(1) if 1 in T else None
    ay = lambda s: tr.month(s["d"] // 100) if s.get("d") else "–"
    fact = [("1 yıllık tahvil", P2(y1), "str", "Eğriden, yıllık bileşik"), ("Bir yıl sonraki 1 yıllık faiz", P2(f.fwd(1, 2) if 2 in T else None), "str", "Eğrinin ima ettiği, yıllık bileşik"),
            ("TLREF, bileşik", P2(tlc), "str", "Tahvilin getirisi bunun altındaysa piyasa faiz indirimi bekliyor demektir"), ("Politika faizi, basit", P2(pol.get("v")), "str", "1 hafta repo" + (f"; kaynaktaki son ay {tr.month(pol['d'] // 100)}" if pol.get("d") else "")),
            ("12 ay sonrası politika faizi, basit", P2(bf12.get("v")), "str", f"TCMB piyasa katılımcıları anketi, {ay(bf12)}"), (f"Yıllık TÜFE, {ay(tufe)}", P2(tufe.get("v")), "str"),
            ("12 ay sonrası enflasyon, anket", P2(b12.get("v")), "str", f"TCMB piyasa katılımcıları anketi, {ay(b12)}"),
            ("Beklenen reel getiri, 1 yıl", ((1 + y1 / 100) / (1 + b12["v"] / 100) - 1) * 100 if y1 is not None and b12.get("v") else None, "pct", "1 yıllık tahvil getirisinin anketteki 12 ay sonrası enflasyona göre reel karşılığı"),
            ("Geçmiş enflasyona göre reel", ((1 + y1 / 100) / (1 + tufe["v"] / 100) - 1) * 100 if y1 is not None and tufe.get("v") else None, "pct", "1 yıllık tahvil getirisinin son yıllık TÜFE'ye göre reel karşılığı")]
    if tl:
        c.src("Borsa İstanbul TLREF", tl["d"], "eod")
    if b12:
        c.src("TCMB EVDS", note=ay(b12))
    t2, t10 = _rt("RT:TR2Y"), _rt("RT:TR10Y")
    pd, pv, pn = politika(ago(years=3))
    g2 = bars.asof(*t2) if t2[0] else (lambda q: None)
    eg = [(q, (v - g2(q)) * 100) for q, v in zip(*t10) if v is not None and g2(q) is not None]
    out.append(U.row(chart, [vade, U.kv("Getiri neyi fiyatlıyor?", fact, cols=1)], w=(1.65, 1)))
    out.append(U.row(
        U.line("Gösterge tahviller ve politika faizi", [U.series("2 yıllık", *t2, color=1), U.series("10 yıllık", *t10, color=2), U.series("Politika faizi", pd, pv, kind="step", color=4, dash=True)], f="n2", range=366, h=240, note="Gösterge tahvillerin basit getirisi, %." + pn, olc="puan"),
        U.line("Eğim: 10 yıllık − 2 yıllık, baz puan", [U.series("Eğim", [q for q, _ in eg], [v for _, v in eg], kind="area", color=1)], f="n0", range=366, h=240, zero=True, note="Eksi eğim, kısa vadeli faizin uzun vadeliden yüksek olduğunu gösterir; piyasa faizin gerileyeceğini bekliyor demektir.") if len(eg) > 30 else None, w=(1.65, 1) if len(eg) > 30 else (1,)))
    yn, ys = _obs("YAB.DIBS.N", ago(days=380)), serie("YAB.DIBS")
    money = _money(c, d)
    out.append(U.row(
        U.line("Yabancıların haftalık net tahvil alımı, milyon dolar", [U.series("Net alım", yn[0], yn[1], kind="hist", color="sign")], f="n0", h=190, note=f"Kur ve fiyat etkisinden arındırılmış. Ellerindeki stok {tr.fmt(ys['v'] / 1000, 1)} milyar dolar ({tr.day(ys['d'])}); bir yıl önce {tr.fmt(ys['y'] / 1000, 1)}." if ys.get("v") and ys.get("y") else "") if yn[0] else None,
        money, w=(1, 1.1)))
    out += _tables(c, bk, ds, f, mode, old, reals)
    out.append(U.note(U.doc(bond), title="Türler nasıl ayrılıyor?"))
    return out


def _rt(sym: str) -> Tuple[list, list]:
    try:
        h = bars.hist(sym, ago(years=3), fresh=False)
        return h["d"], h["c"]
    except (FetchError, UserError):
        return [], []


def _obs(sid: str, start: int) -> Tuple[list, list]:
    try:
        return series.get(sid, start)
    except (FetchError, UserError):
        return [], []


def swap_rate(points: float, spot: float, days: int, usd: float) -> float:
    """Döviz takasının ima ettiği TL faizi, basit %. points: BIST takas puanı (1/10.000 TL)."""
    return ((spot + points / 10000) / spot * (1 + usd / 100 * days / 360) - 1) * 36500 / days


def _money(c, d: int) -> dict:
    """Para piyasası: gecelik ve kısa vadeli TL faizleri, bugünkü ve geçmiş."""
    usd = hist_at("RT:US1M", ago(days=140))
    src: Dict[str, Dict[int, float]] = {}
    for q, isin, mk, n, px, y in mdb.tuples("SELECT d,isin,market,dtm,px,yld FROM ttb WHERE market IN ('GCREPO','GCREPS','FX SWAP') AND px IS NOT NULL ORDER BY d, dtm DESC"):
        if mk != "FX SWAP":
            src.setdefault(mk, {})[q] = px                     # aynı günün en kısa vadelisi en sonda gelir
        elif isin == "USDTRY_SWAP" and y and n:
            u = usd(q)
            if u:
                src.setdefault("SW1" if n >= 6 else "SW0", {})[q] = swap_rate(px, y, int(n), u)
    s = lambda sid: dict(zip(*_obs(sid, ago(days=200))))
    items = [("TLREF", s("TLREF"), "BIST gecelik repo işlemlerinden hesaplanan referans faiz", 1), ("Gecelik repo ortalaması", s("AOFM"), "BIST repo pazarı ağırlıklı ortalaması", 1), ("Küçük emir repo", src.get("GCREPS", {}), "Bireysel yatırımcıya açık küçük tutarlı gecelik repo, son işlem", 1),
             ("Döviz takası, gecelik", src.get("SW0", {}), "BIST takas pazarında dolar karşılığı TL'nin ima edilen faizi", 1), ("Döviz takası, 1 hafta", src.get("SW1", {}), "BIST takas pazarında dolar karşılığı TL'nin ima edilen faizi", 7), ("Mevduat, 3 aya kadar", {q: series.simple("MEVDUAT3A", x, series.TERM) for q, x in s("MEVDUAT3A").items()}, f"Bankaların yeni açılan TL mevduata verdiği ortalama faiz, haftalık. TCMB bileşik yayımlar; basit sütunu {series.TERM} günlük vadenin karşılığıdır", series.TERM)]
    rows = []
    for name, v, tip, n in items:
        if not v:
            continue
        k = sorted(v)
        f = bars.asof(k, [v[i] for i in k], 12)
        t = tr.to_date(k[-1])
        a, b = f(tr.ymd(t - dt.timedelta(days=7))), f(tr.ymd(t - dt.timedelta(days=30)))
        x = v[k[-1]]
        rows.append({"n": U.cell(name, tip), "v": x, "e": bonds.compound(x, n), "w": _bps(x, a), "m": _bps(x, b), "d": k[-1]})
    return U.table("Para piyasası", [U.col("n", "Faiz"), U.col("v", "Basit", "pc", dec=2), U.col("e", "Bileşik", "pc", dec=2, tip="Vade sonunda aynı faizle yeniden yatırılırsa yıllık getiri"), U.col("w", "1 hafta", "bp", tip="Basit faizin bir haftalık değişimi"), U.col("m", "1 ay", "bp", nm=True, tip="Basit faizin bir aylık değişimi"), U.col("d", "Tarih", "date", nm=True)], rows, nosort=True, search=False)


def _tables(c, bk: dict, ds: List[int], f, mode: str, old: bool, reals: list) -> List[Optional[dict]]:
    d, lim = ds[-1], ds[-23] if len(ds) > 23 else ds[0]
    out = []
    lk = lambda x: U.cell(x["isin"], bonds.title(x), sym=x["isin"], cmd=f"{x['isin']} BOND")
    avg = lambda x: sum(r[5] for r in x["rows"] if r[0] >= lim) / min(len(ds), 23)
    live = lambda x, r: old or r[0] >= lim
    dg = lambda sure: f"{'Bileşik' if mode == 'b' else 'Basit'} getirinin bir {sure} değişimi"
    rows = []
    for x in sorted(bk.values(), key=lambda x: (x["sukuk"], x["maturity"])):
        r = next((r for r in reversed(x["rows"]) if r[3] is not None), None)
        if x["typ"] not in ("SABIT", "KUPONSUZ") or r is None or not live(x, r) or x["maturity"] <= d:
            continue
        k = bonds.tl_bond(tr.to_date(x["maturity"]) - dt.timedelta(days=r[1]), tr.to_date(x["maturity"]), x["coupon"], y=r[3]) if x["coupon"] is not None else None
        i = 4 if mode == "b" else 3
        rows.append({"g": "Kira sertifikası (sabit getirili)" if x["sukuk"] else "Sabit kuponlu ve kuponsuz", "i": lk(x), "m": x["maturity"], "t": r[1] / 365, "c": x["coupon"] if x["coupon"] else U.cell(None, "Kuponsuz") if x["coupon"] == 0 else U.cell(None, "Fiyat ve getiri tek bir kupona oturmuyor"), "px": r[2], "y": r[3], "e": r[4], "w": _x100(_chg(x, r, 7, i)), "h": _x100(_chg(x, r, 30, i)),
                     "s": k["mod"] if k else None, "f": bonds.rich(x, r, bonds.fit(r[0])), "v": x["rows"][-1][5], "a": avg(x), "d": x["rows"][-1][0], "_f": None})
    out.append(U.table("Sabit getirili devlet kâğıtları", [U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("t", "Yıl", "n1", nm=True, tip="Vadeye kalan"), U.col("c", "Kupon", "pc", dec=2, nm=True, tip="Yıllık. Fiyat ve getiriden geri çözüldü; kuponlar 182 günde bir yarısı kadar ödenir"), U.col("px", "Fiyat", "n3", nm=True, tip="100 lira nominal için, işlemiş kupon hariç"),
        U.col("y", "Basit", "pc", dec=2, nm=True, tip="Bültendeki getiri: kuponluda yarı yıllık bileşik, kuponsuzda ve son kupon döneminde basit"), U.col("e", "Bileşik", "pc", dec=2, tip="Bugün alıp vadeye kadar tutanın yıllık bileşik getirisi"), U.col("w", "1 hafta", "bp", tip=dg("haftalık")), U.col("h", "1 ay", "bp", nm=True, tip=dg("aylık")), U.col("s", "Süre", "n2", nm=True, tip="Düzeltilmiş süre: getiri 1 puan artarsa fiyat yaklaşık bu kadar yüzde düşer"),
        U.col("f", "Eğriye göre", "bp", heat=True, nm=True, tip="Getirisi eğrinin üstündeyse artı: aynı vadedeki öteki kâğıtlara göre ucuz"), U.col("v", "Son gün hacmi", "big", nm=True, tip="TL"), U.col("a", "Günlük ort., mn", "bar", dec=0, nm=True, tip="Son 23 bülten gününün ortalama hacmi, milyon TL"), U.col("d", "Son işlem", "date", nm=True)],
        [dict(r, a=r["a"] / 1e6) for r in rows], group="g", limit=80, search=False, note="Kupon ve süre bültenin kendi yöntemiyle hesaplanır: kuponlar vadeden geriye 182 günde bir, son dönemde basit iskonto. Vadeye kalan süre valöre göredir."))
    rr = []
    for x, r, n, be, v in sorted(reals, key=lambda q: q[0]["maturity"]):
        if x["maturity"] <= d:
            continue
        rr.append({"i": lk(x), "m": x["maturity"], "t": r[1] / 365, "c": x["coupon"], "px": r[2], "e": r[4], "h": _x100(_chg(x, r, 30)), "n": n, "b": U.cell(be, "Vadesi bir yıldan kısa: TÜFE'nin iki ay gecikmeli işlemesi ve mevsimsellik sonucu bozar", "mute") if r[1] < 365 else be, "v": v, "d": r[0]})
    b12 = serie("BEK12")
    if rr:
        out.append(U.table("TÜFE'ye endeksli devlet tahvilleri", [U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("t", "Yıl", "n1", nm=True, tip="Vadeye kalan"), U.col("c", "Reel kupon", "pc", dec=2, nm=True, tip="Yıllık; ödenen tutar enflasyonla büyür"), U.col("px", "Fiyat", "n3", tip="100 lira nominal için; enflasyon düzeltmesi ve işlemiş kupon hariç"), U.col("e", "Reel getiri", "pc", dec=2, tip="Enflasyonun üstüne yıllık bileşik"),
            U.col("h", "1 ay", "bp", nm=True, tip="Reel getirinin bir aylık değişimi"), U.col("n", "Aynı vadede nominal", "pc", dec=2, nm=True, tip="Enflasyon farkı ödemeyen tahvilin getirisi; o günün TL verim eğrisinden"), U.col("b", "Başabaş enflasyon", "pc", dec=2, nm=True, tip="(1 + nominal) ÷ (1 + reel) − 1: iki tahvili eşitleyen ortalama yıllık enflasyon"), U.col("v", "23 günlük hacim", "big", nm=True, tip="TL"), U.col("d", "Son fiyat", "date", nm=True)], rr, search=False,
            note=f"Piyasanın 12 ay sonrası için enflasyon beklentisi ankette %{tr.fmt(b12['v'], 1)}. Başabaş enflasyon bir tahmin değil, iki tahvili eşitleyen sınırdır; TÜFE'lilerin az işlem görmesi onu aşağı ya da yukarı kaydırabilir." if b12.get("v") else ""))
    fl = []
    for x in sorted(bk.values(), key=lambda x: (x["sukuk"], x["maturity"])):
        r = next((r for r in reversed(x["rows"]) if r[2] is not None), None)
        if x["typ"] != "DEGISKEN" or r is None or not live(x, r) or x["maturity"] <= d:
            continue
        ft = bonds.fit(r[0])
        an = ft.annuity(r[1]) if ft and r[1] > 30 else None
        fl.append({"i": lk(x), "tt": "Kira sertifikası" if x["sukuk"] else "Tahvil", "m": x["maturity"], "t": r[1] / 365, "px": r[2], "h": _chg(x, r, 30, 2), "s": (100 - r[2]) / an if an and an > 0.05 else None, "v": x["rows"][-1][5], "a": avg(x) / 1e6, "d": r[0]})
    near = {id(q): med([z["s"] for z in fl if z is not q and z["tt"] == q["tt"] and abs(z["t"] - q["t"]) < 1]) for q in fl}
    for q in fl:
        m = near[id(q)]
        if q["s"] is not None and m is not None and q["s"] > m + 1.5:
            q["s"] = U.cell(q["s"], f"Benzer vadelilerin medyanı {tr.fmt(m, 2, True)} puan. Belirgin ucuz olması kuponun başka bir kurala bağlı olduğunu gösterebilir", "warn")
    if fl:
        out.append(U.table("Değişken faizli devlet kâğıtları", [U.col("i", "ISIN", "sym"), U.col("tt", "Tür", nm=True), U.col("m", "Vade", "date"), U.col("t", "Yıl", "n1", nm=True, tip="Vadeye kalan"), U.col("px", "Fiyat", "n3", tip="100 lira nominal için"), U.col("h", "1 ay", "chg", tip="Fiyatın bir aylık değişimi, lira"), U.col("s", "İskontonun yıllık karşılığı", "pp", nm=True, tip="100'ün altındaki fiyatın vadeye yayılmış yıllık getirisi. Kuponda gösterge faize eklenen bir pay varsa bunun üstüne gelir"),
            U.col("v", "Son gün hacmi", "big", nm=True, tip="TL"), U.col("a", "Günlük ort., mn", "bar", dec=0, nm=True, tip="Son 23 bülten gününün ortalama hacmi, milyon TL"), U.col("d", "Son fiyat", "date", nm=True)], fl, search=False,
            note="Bülten bu kâğıtlara getiri hesaplamaz, çünkü sonraki kuponlar belli değildir. Sütun yaklaşık bir kestirimdir: (100 − fiyat) ÷ kupon akımının bugünkü değeri; vade boyunca elde tutulacağı varsayılır."))
    gold = hist_at("CMD:GRAMALTIN", ago(days=200))
    au = []
    for x in sorted(bk.values(), key=lambda x: x["maturity"]):
        r = next((r for r in reversed(x["rows"]) if r[2] is not None), None)
        if x["typ"] != "ALTIN" or r is None or not live(x, r) or x["maturity"] <= d:
            continue
        g = gold(r[0])
        au.append({"i": lk(x), "tt": "Kira sertifikası" if x["sukuk"] else "Tahvil", "m": x["maturity"], "t": r[1] / 365, "px": r[2], "g": g, "p": (r[2] / g - 1) * 100 if g else None, "v": x["rows"][-1][5], "d": r[0]})
    fx = []
    cv = {k: ref_curve(k) for k in ("USD", "EUR")}
    for x in sorted(bk.values(), key=lambda x: (x["ccy"], x["maturity"])):
        r = next((r for r in reversed(x["rows"]) if r[3] is not None), None)
        if x["typ"] != "DOVIZ" or r is None or not live(x, r) or x["maturity"] <= d:
            continue
        b = cv.get(x["ccy"], lambda t: None)(r[1] / 365)
        fx.append({"i": lk(x), "cc": x["ccy"], "m": x["maturity"], "t": r[1] / 365, "c": x["coupon"], "px": r[2], "y": r[3], "h": _x100(_chg(x, r, 30, 3)), "s": duz(_bps(r[3], b)), "v": x["rows"][-1][5], "d": r[0]})
    if fx or au:
        out.append(U.row(
            U.table("Yurt içinde çıkan döviz tahvilleri", [U.col("i", "ISIN", "sym"), U.col("cc", "Para"), U.col("m", "Vade", "date"), U.col("c", "Kupon", "pc", dec=2, nm=True, tip="Yıllık"), U.col("px", "Fiyat", "n3", nm=True), U.col("y", "Getiri", "pc", dec=2, tip="Kendi para biriminde, yarı yıllık bileşik"), U.col("h", "1 ay", "bp", nm=True, tip="Getirinin bir aylık değişimi"), U.col("s", "Fark", "bp", nm=True, tip="Aynı vadedeki ABD (dolar) ya da Almanya (avro) devlet tahviline göre getiri farkı"), U.col("v", "Hacim", "big", nm=True, tip="Son gün, tahvilin kendi para biriminde"), U.col("d", "Gün", "date", nm=True)], fx, search=False, note="Aynı devletin yurt dışında çıkardıkları için `EUB` ekranına bak.") if fx else None,
            U.table("Altına dayalı kâğıtlar", [U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("px", "Fiyat", "n2", tip="1 gram altın karşılığı kâğıdın TL fiyatı"), U.col("g", "Gram altın", "n2", nm=True, tip="O günün kapanışı: ons altın × dolar kuru"), U.col("p", "Prim", "pct", tip="Kâğıdın fiyatı ile gram altın arasındaki fark"), U.col("v", "Hacim", "big", nm=True, tip="Son gün, TL"), U.col("d", "Gün", "date", nm=True)], au, search=False) if au else None, w=(1.35, 1) if fx and au else (1,)))
    out.append(_private(d, lim, mode))
    return out


def _x100(v: Optional[float]) -> Optional[float]:
    return None if v is None else v * 100


PRIV = {"TRF": "Finansman bonosu", "TRS": "Tahvil", "TRD": "Kira sertifikası", "TRP": "Varlığa dayalı"}


def _private(d: int, lim: int, mode: str) -> Optional[dict]:
    """Özel sektör: son 23 bülten gününde getirisi olan kâğıtlar, eğriye göre farkıyla."""
    best: Dict[str, list] = {}
    tot = [0.0, 0]
    for q, isin, n, px, y, cy, v in mdb.tuples("SELECT d,isin,dtm,px,yld,cyld,val FROM ttb WHERE d>=? AND market='OPSN' AND ccy='TRY' AND substr(isin,1,3) IN ('TRF','TRS','TRD','TRP') ORDER BY d", lim):
        if bonds.parse(isin):
            continue
        tot[0] += v or 0
        x = best.setdefault(isin, [None, 0.0])
        x[1] += v or 0
        if y is not None and px and n and n > 3:
            x[0] = (q, int(n), px, y, cy)
    tot[1] = len(best)
    rows = []
    for isin, (r, v) in best.items():
        if r is None:
            continue
        f = bonds.fit(r[0])
        e = r[4] if r[4] is not None else bonds.compound(r[3], r[1])
        g = f.par(max(f.t0, r[1] / 365)) if f else None
        rows.append({"i": U.cell(isin, cmd=f"BOND {isin}"), "k": PRIV[isin[:3]], "s": isin[3:7], "n": r[1], "px": r[2], "y": r[3], "e": e, "f": _bps(e, g), "v": v, "d": r[0]})
    if not rows:
        return None
    rows.sort(key=lambda r: -r["v"])
    m = med([r["f"] for r in rows if r["n"] <= 400])
    return U.table("Özel sektör kâğıtları, son bir ay", [U.col("i", "ISIN"), U.col("k", "Tür", nm=True), U.col("s", "İhraççı", tip="ISIN'deki kurum kısaltması"), U.col("n", "Vadeye", "days"), U.col("px", "Fiyat", "n3", nm=True), U.col("y", "Basit", "pc", dec=2, nm=True), U.col("e", "Bileşik", "pc", dec=2, tip="Yıllık bileşik getiri"), U.col("f", "Hazine'ye göre", "bp", heat=True, nm=True, tip="Bileşik getirinin aynı vadedeki Hazine eğrisinden farkı"), U.col("v", "Hacim, 23 gün", "big", nm=True, tip="TL"), U.col("d", "Son fiyat", "date", nm=True)], rows, limit=25, sort=["v", -1],
                   note=f"Bu sürede {tot[1]} kâğıtta {tr.big(tot[0])} TL işlem oldu; bülten yalnız {len(rows)} tanesi için getiri hesaplıyor. Bir yıldan kısa olanların Hazine'ye göre farkının ortası {tr.fmt(m, 0, True)} bp. Fark ihraççının ödeyememe riskini ve satma güçlüğünü yansıtır." if m is not None else "")


def paper(c, isin: str):
    """Tek bir TL tahvil: fiyat, getiri, eğriye göre yeri, nakit akımı, işlem geçmişi."""
    x = bonds.book().get(isin)
    if x is None:
        return _plain(c, isin)
    c.src(BIST, x["rows"][-1][0], "eod")
    ty, mat = x["typ"], tr.to_date(x["maturity"])
    r = next((r for r in reversed(x["rows"]) if r[2] is not None), x["rows"][-1])
    d, n, px, y, cy = r[:5]
    f = bonds.fit(d)
    alive = x["maturity"] > cal.today()
    if not alive:
        c.warn(f"Bu kâğıdın vadesi {tr.day(x['maturity'])} günü doldu.")
    elif (cal.date() - tr.to_date(d)).days > 15:
        c.warn(f"Son fiyat {tr.day(d)} tarihli; o günden beri fiyat oluşmadı.")
    settle = mat - dt.timedelta(days=n)
    k = bonds.tl_bond(settle, mat, x["coupon"], y=y) if y is not None and x["coupon"] is not None and n > 0 else None
    ds = bonds.days()
    a20 = sum(q[5] for q in x["rows"] if q[0] >= (ds[-20] if len(ds) >= 20 else ds[0])) / min(20, len(ds))
    pb = {"TRY": "TL", "": "TL"}.get(x["ccy"], x["ccy"])
    pf = "n2" if ty == "ALTIN" else "n3"
    if ty == "DOVIZ":
        c.title = "Yurt içi döviz tahvili"
    tiles: List[tuple] = [("Fiyat", px, pf, tr.day(d), "str", "Bir gram altın karşılığı kâğıdın TL fiyatı" if ty == "ALTIN" else f"100 {pb} nominal için, işlemiş kupon hariç")]
    if ty == "TUFE":
        nom = f.par(n / 365) if f and n / 365 <= f.t1 + 0.1 else None
        be = ((1 + nom / 100) / (1 + cy / 100) - 1) * 100 if nom is not None and cy is not None else None
        tiles += [("Reel getiri, bileşik", P2(cy), "str", _x100(_chg(x, r, 7)), "bp", "Bugün alıp vadeye kadar tutanın enflasyonun üstüne yıllık getirisi"), ("Reel kupon", P2(x["coupon"]), "str", "yıllık", "str", "Ödenen tutar enflasyonla büyür"), ("Aynı vadede nominal", P2(nom), "str", "TL eğrisi", "str", "Aynı vadede, enflasyon farkı ödemeyen tahvilin yıllık bileşik getirisi"), ("Başabaş enflasyon", P2(be), "str", "yıllık ortalama", "str", "Enflasyon bunun üstünde kalırsa bu tahvil sabit kuponludan çok kazandırır")]
    elif ty == "DEGISKEN":
        an = f.annuity(n) if f and n > 30 else None
        tiles += [("1 ayda fiyat", _chg(x, r, 30, 2), "chg", "100 nominal için", "str", f"Fiyatın bir aylık değişimi, {pb}"), ("İskontonun yıllık karşılığı", (100 - px) / an if an and an > 0.05 and px else None, "pp", "kestirim", "str", "100'ün altındaki fiyatın vadeye yayılmış yıllık getirisi; gösterge faizin ve varsa kupondaki ek payın üstüne gelir")]
    elif ty == "ALTIN":
        g = hist_at("CMD:GRAMALTIN", ago(days=200))(d)
        tiles += [("Gram altın", g, "n2", "aynı gün", "str"), ("Prim", (px / g - 1) * 100 if g and px else None, "pct", None, None, "Kâğıdın fiyatı ile gram altın arasındaki fark")]
    else:
        tiles += [("Basit getiri", P2(y), "str", _x100(_chg(x, r, 7, 3)), "bp", "Bültendeki getiri: kuponluda yarı yıllık bileşik, kuponsuzda ve son kupon döneminde basit"), ("Bileşik getiri", P2(cy), "str", _x100(_chg(x, r, 7)), "bp", "Bugün alıp vadeye kadar tutanın yıllık bileşik getirisi; mevduat ve enflasyonla kıyaslanacak olan budur"), ("Kupon", P2(x["coupon"] or None), "str", "kuponsuz" if x["coupon"] == 0 else "yıllık" if x["coupon"] else None, "str", "Bülten kuponu yazmaz; fiyat ile getiriden geri çözüldü. 182 günde bir yarısı ödenir")]
        rc = bonds.rich(x, r, f) if ty != "DOVIZ" else None
        if ty == "DOVIZ":
            b = ref_curve(x["ccy"])(n / 365)
            tiles.append(("ABD'ye göre" if x["ccy"] == "USD" else "Almanya'ya göre", BP(_bps(y, b), True), "str", f"aynı vade %{tr.fmt(b, 2)}" if b else None, "str", "Getirisinin aynı vadedeki güvenli tahvile göre farkı; 100 bp (baz puan) = 1 puan"))
        else:
            tiles.append(("Eğriye göre", BP(rc, True), "str", "ucuz" if (rc or 0) > 15 else "pahalı" if (rc or 0) < -15 else "yerinde" if rc is not None else None, "str", "Getirisinin, aynı vadedeki Hazine kâğıtlarının verim eğrisine göre farkı. Artı: getirisi daha yüksek, yani fiyatı görece ucuz"))
    if k:
        tiles.append(("Düzeltilmiş süre", k["mod"], "n2", "yıl", "str", "Getiri 1 puan artarsa fiyat yaklaşık bu kadar yüzde düşer"))
    tiles += [("Vadeye kalan", n / 365, "n2", "yıl", "str"), ("Günlük hacim", a20, "big", f"20 gün ortalaması, {pb}", "str")]
    ps = [q for q in x["rows"] if q[2] is not None]
    ys = [q for q in x["rows"] if q[4] is not None]
    crv = []
    if ty in ("SABIT", "KUPONSUZ") and len(ys) > 2:
        for q in ys:
            g = bonds.fit(q[0])
            e = bonds.rich(x, q, g)
            crv.append(None if e is None else q[4] - e / 100)
    who = "kira sertifikası" if x["sukuk"] else "bono" if x["bill"] else "tahvil"
    info = [("Tür", bonds.TYPES[ty] + (" kira sertifikası" if x["sukuk"] else ""), "str", "ISIN, fiyat ve getiriden çıkarıldı"), ("Vade", x["maturity"], "date"), ("Para birimi", {"TRY": "TL", "USD": "ABD doları", "EUR": "Avro"}.get(x["ccy"], x["ccy"]), "str"), ("Son valör", tr.ymd(settle), "date", "Son fiyatın ödeme günü")]
    if x["coupon"]:
        info.insert(3, ("Kupon dönemi", "182 gün", "str"))
    if k:
        info += [("İşlemiş kupon", k["accrued"], "n3", "Alıcının fiyata ek olarak ödediği, 100 nominal için"), ("Ödenecek fiyat", k["dirty"], "n3"), (f"DV01, 100 bin nominal, {pb}", k["dv01"] * 1000, "n2", "Getiri 1 baz puan (0,01 puan) değişince tutardaki değişim"), ("Dışbükeylik", k["convexity"], "n2", "Süre tahmininin büyük faiz değişimlerindeki düzeltmesi")]
    info += [("İlk görülen gün", x["rows"][0][0], "date", "Bülten arşivinin başladığı gün olabilir"), ("İşlem gördüğü gün", len(x["rows"]), "int", f"Arşivdeki {len(ds)} günün")]
    out: List[Optional[dict]] = [U.tiles(tiles, note="Getirinin altındaki renkli sayı bir haftalık değişimdir; 100 bp (baz puan) = 1 puan." if cy is not None and _chg(x, r, 7) is not None else "")]
    lbl = "Reel getiri, yıllık bileşik" if ty == "TUFE" else "Bileşik getiri"
    out.append(U.row(
        U.line(lbl, [U.series(isin, [q[0] for q in ys], [q[4] for q in ys], color=1)] + ([U.series("Eğriye göre", [q[0] for q in ys], crv, color=4, dash=True)] if any(v is not None for v in crv) else []), f="n2", h=230, note="Kesik çizgi: aynı ödemelerin o günkü verim eğrisinden okunan getirisi." if any(v is not None for v in crv) else "") if len(ys) > 2 else None,
        U.line("Fiyat", [U.series("Fiyat", [q[0] for q in ps], [q[2] for q in ps], color=2, kind="area")], f="n2", h=230) if len(ps) > 2 else None,
        U.kv(f"Künye: {who}", info, cols=1), w=[q for q, z in ((1.2, len(ys) > 2), (1.2, len(ps) > 2), (1, True)) if z]))
    if k and ty in ("SABIT", "KUPONSUZ", "DOVIZ", "TUFE"):
        base = k["dirty"]
        df = k["df"]
        fr = [{"d": tr.ymd(q), "n": (q - settle).days, "c": x["coupon"] / 2 if x["coupon"] else None, "a": 100.0 if q == mat else None, "t": a, "p": a * df((q - settle).days), "s": a * df((q - settle).days) / base * 100} for q, a in k["flows"]]
        sh = [{"s": duz(s), "y": y + s / 100, "p": (z := bonds.tl_bond(settle, mat, x["coupon"], y=y + s / 100))["clean"], "g": (z["dirty"] / base - 1) * 100, "t": (z["dirty"] - base) * 1000} for s in (-500, -300, -200, -100, 0, 100, 200, 300, 500) if y + s / 100 > 0]
        sg = "Reel ödemeler; gerçek tutar enflasyonla büyür." if ty == "TUFE" else ""
        out.append(U.row(
            U.table("Kalan ödemeler, 100 nominal", [U.col("d", "Gün", "date"), U.col("n", "Kalan", "days", nm=True), U.col("c", "Kupon", "n3"), U.col("a", "Anapara", "n2"), U.col("p", "Bugünkü değer", "n3", tip="Bu getiriyle bugüne indirilmiş tutar; toplamı ödenecek fiyattır"), U.col("s", "Pay, %", "bar", nm=True, tip="Ödenecek fiyatın içindeki payı")], fr, nosort=True, search=False, limit=24, note=sg + " Ödeme günleri vadeden geriye 182'şer gün sayılarak bulundu; tatile gelen ödeme ertesi iş günü yapılır."),
            U.table("Getiri değişirse", [U.col("s", "Kayma", "bp", tip="Getirinin değişimi; 100 bp = 1 puan"), U.col("y", "Reel getiri" if ty == "TUFE" else "Basit getiri", "pc", dec=2), U.col("p", "Fiyat", "n3"), U.col("g", "Etki", "pct", tip="Ödenecek fiyatın değişimi"), U.col("t", f"100 bin nominal, {pb}", "chg", nm=True, tip="Tutarın değişimi", dec=0)], sh, nosort=True, search=False, cmd=f"{isin} YAS", note=f"Elde tutma süresini, kuponu ve başka senaryoları denemek için `{isin} YAS|YAS` ekranını aç."), w=(1.3, 1)))
    peers = sorted((q for q in bonds.book().values() if q["isin"] != isin and q["typ"] == ty and q["ccy"] == x["ccy"] and q["maturity"] > cal.today()), key=lambda q: abs(tr.to_date(q["maturity"]) - mat))[:8]
    pr = []
    for q in sorted(peers + [x], key=lambda q: q["maturity"]):
        z = next((z for z in reversed(q["rows"]) if z[2] is not None), None)
        if z:
            pr.append({"i": U.cell(q["isin"], sym=q["isin"], cmd=f"{q['isin']} BOND"), "m": q["maturity"], "c": q["coupon"] or None, "px": z[2], "e": z[4], "f": duz(bonds.rich(q, z, bonds.fit(z[0]))), "v": sum(w[5] for w in q["rows"] if w[0] >= (ds[-20] if len(ds) >= 20 else ds[0])), "d": z[0], "_s": "hl" if q["isin"] == isin else ""})
    hist = [{"d": q[0], "p": q[2], "y": q[3], "e": q[4], "v": q[5], "t": q[6] or None} for q in reversed(x["rows"])]
    out.append(U.row(
        U.table("Yakın vadeliler", dolu([U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("c", "Kupon", "pc", dec=2, nm=True), U.col("px", "Fiyat", pf, nm=bool(ys)), U.col("e", "Bileşik", "pc", dec=2), U.col("f", "Eğriye göre", "bp", nm=True, tip="Getirisi verim eğrisinin üstündeyse artı"), U.col("v", "20 gün hacmi", "big", nm=True), U.col("d", "Son fiyat", "date", nm=True)], pr), pr, nosort=True, search=False) if len(pr) > 1 else None,
        U.table("İşlem günleri", dolu([U.col("d", "Gün", "date"), U.col("p", "Fiyat", pf), U.col("y", "Basit", "pc", dec=2), U.col("e", "Bileşik", "pc", dec=2), U.col("v", "Hacim", "big"), U.col("t", "İşlem", "int", nm=True, tip="İşlem sayısı")], hist), hist, nosort=True, search=False, limit=15), w=(1.25, 1) if len(pr) > 1 else (1,)))
    return out


def _plain(c, isin: str):
    """Türü çözülemeyen (özel sektör) kâğıt: yalnız bülten satırları."""
    rs = mdb.tuples("SELECT d,market,ccy,dtm,px,yld,cyld,val,trades,code FROM ttb WHERE isin=? ORDER BY d", isin)
    if not rs:
        raise NoData(f"{isin} bülten arşivinde yok", "BOND yazarak bütün listeye bakabilirsin.")
    c.src(BIST, rs[-1][0], "eod")
    c.title = f"{isin} · {PRIV.get(isin[:3], 'borçlanma aracı')}"
    r = next((r for r in reversed(rs) if r[4] is not None), rs[-1])
    f = bonds.fit(r[0])
    e = r[6] if r[6] is not None else bonds.compound(r[5], int(r[3])) if r[5] is not None and r[3] else None
    g = f.par(max(f.t0, r[3] / 365)) if f and r[3] else None
    p = [q for q in rs if q[4] is not None]
    return [U.tiles([("Fiyat", r[4], "n3", tr.day(r[0]), "str"), ("Basit getiri", P2(r[5]), "str", "yıllık", "str", "Bültendeki getiri"), ("Bileşik getiri", P2(e), "str", "yıllık", "str", "Vade sonunda aynı faizle yeniden yatırılırsa bir yıllık getiri"), ("Hazine'ye göre", BP(_bps(e, g), True), "str", "aynı vade", "str", "Bileşik getirinin aynı vadedeki Hazine eğrisinden farkı; ihraççının ödeyememe riskini ve satma güçlüğünü yansıtır. 100 bp (baz puan) = 1 puan"), ("Vadeye kalan", r[3], "days", tr.day(r[0]) + " itibarıyla", "str"), ("Toplam hacim", sum(q[7] or 0 for q in rs), "big", f"{len({q[0] for q in rs})} gün", "str")]),
            U.line("Fiyat", [U.series(isin, [q[0] for q in p], [q[4] for q in p])], f="n2", h=200) if len(p) > 2 else None,
            U.table("Bülten satırları", [U.col("d", "Gün", "date"), U.col("m", "Pazar", nm=True), U.col("n", "Vadeye", "days", nm=True), U.col("p", "Fiyat", "n3"), U.col("y", "Basit", "pc", dec=2, nm=True), U.col("e", "Bileşik", "pc", dec=2), U.col("v", "Hacim", "big"), U.col("t", "İşlem", "int", nm=True)],
                    [{"d": q[0], "m": MARKETS.get(q[1], q[1]), "n": q[3], "p": q[4], "y": q[5], "e": q[6], "v": q[7], "t": q[8]} for q in reversed(rs)], nosort=True, limit=40),
            U.note("Özel sektör kâğıdında bülten kupon, ihraççı adı ve derecelendirme vermez. Ayrıntı ihraççının KAP bildirimlerindedir.")]


MARKETS = {"OPSN": "Kesin alım satım", "OPSS": "Küçük emirler", "CTM": "Taahhütlü işlem", "SPCL REPO": "Özel repo", "WATCH LIST": "Gözaltı pazarı", "GCREPO": "Genel repo", "GCREPS": "Küçük emir repo"}


@detail("BOND")
def _des_bond(c):
    return paper(c, c.code)


# --- EUB -----------------------------------------------------------------------------------------------------
def ref_curve(ccy: str, d: int = 0) -> Callable[[float], Optional[float]]:
    """Dolarda ABD, avroda Almanya devlet tahvili eğrisi: vade yıl → getiri. d verilirse o günün kapanışı."""
    pts = []
    for t, k in bonds.CURVES.get(ccy, ()):
        v = hist_at(f"RT:{k}", tr.ymd(tr.to_date(d) - dt.timedelta(days=20)))(d) if d else px_of(f"RT:{k}")
        if v is not None:
            pts.append((t, v))
    return stats.curve(pts)


REF = {"USD": ("ABD", "ABD Hazine tahvili"), "EUR": ("Almanya", "Almanya devlet tahvili")}
TARAF = {"mid": ("orta", "Bankanın alış ve satış getirisinin ortası"), "ask": ("alırken", "Bankanın satış fiyatından: bugün alıp vadeye kadar tutanın getirisi"), "bid": ("satarken", "Bankanın alış fiyatından")}


@fn("EUB", "Eurobond", "Tahvil", opt=("EUB",), alias=("EUROBOND", "EURO"), topics=("eod", "quotes"), refresh=600, ex="EUB",
    desc="Hazine'nin dolar ve avro tahvilleri: fiyat, getiri, kupon, süre, ABD ve Almanya eğrisine göre fark, TL tahvile göre başabaş kur")
def euro(c):
    """Fiyatlar bankanın müşteriye alış ve satış fiyatıdır, işlemiş faiz içindedir. Kupon kaynakta yazmaz; alış ve satış tarafından ayrı ayrı çözülür, ikisi tutuyorsa gösterilir."""
    d, bs = bonds.eurobonds()
    if not bs:
        raise NoData("Eurobond fiyatları henüz inmedi", "SRC ekranında “eurobond” işinin durumuna bakabilirsin.")
    if c.r:
        return eb_page(c, c.code, d)
    ccy = c.opt("para", "Para birimi", [("USD", "Dolar"), ("EUR", "Avro")])
    side = c.opt("taraf", "Getiri", [("mid", "Orta"), ("ask", "Alırken"), ("bid", "Satarken")], tip="Alırken: bankanın satış fiyatından. Satarken: bankanın alış fiyatından. Orta: ikisinin ortası. Getiri, fark, eğri ve başabaş kur seçilen taraftandır; temiz fiyat ve süre hep satış fiyatından")
    ty, ny = TARAF[side]
    c.src(ZIRAAT, d, "eod")
    cp = bonds.eb_coupons()
    now = ref_curve(ccy)
    all_ = bonds.eb_days()
    B = {n: bonds.near_day(all_, d, n) for n in (7, 30, 91, 365)}
    old = {n: bonds.eb_on(q) if q else {} for n, q in B.items()}
    fxs = "FX:USDTRY" if ccy == "USD" else "FX:EURTRY"
    fx = px_of(fxs)
    mine = [b for b in bs if b["ccy"] == ccy]
    rows, pts = [], []
    for b in sorted(mine, key=lambda b: b["maturity"]):
        k = cp.get(b["isin"], {}).get("c")
        ka, kb = bonds.eb_calc(b, k, d, "ask"), bonds.eb_calc(b, k, d, "bid")
        ex = bonds.eb_ex(b, d) if k and b["bid"] and b["ask"] else None
        y = bonds.eb_yield(b, side)
        sp = _bps(y, now(b["years"]))
        dy = {n: _bps(y, bonds.eb_yield(old[n][b["isin"]], side)) if b["isin"] in old[n] else None for n in B}
        rows.append({"i": U.cell(b["isin"], sym=b["isin"], cmd=f"{b['isin']} EURO"), "m": b["maturity"], "t": b["years"], "c": k if k is not None else U.cell(None, "Alış ve satış tarafı aynı kuponu vermiyor"), "b": U.cell(b["bid"], f"{tr.day(ex)} kuponunu içerir", "warn") if ex else b["bid"], "a": U.cell(b["ask"], f"{tr.day(ex)} kuponunu içermez", "warn") if ex else b["ask"], "p": ka["clean"] if ka else None, "y": y, "s": ka["mod"] if ka else None, "f": duz(sp), "_ex": ex,
                     "w": dy[7], "h": dy[30], "r1": bonds.eb_return(b["isin"], k, B[30], d) if B[30] else None, "r12": bonds.eb_return(b["isin"], k, B[365], d) if B[365] else None, "k": (ka["clean"] / kb["clean"] - 1) * 100 if ka and kb else None, "tl": b["ask"] * 10 * fx if b["ask"] and fx else None, "q": {"v": "YAS", "cmd": f"{b['isin']} YAS"}})
        pts.append({"x": b["years"], "y": y, "l": _short(b["maturity"]), "n": b["isin"], "g": 0, "cmd": f"{b['isin']} EURO", "t": [["Kupon", f"%{tr.fmt(k, 3).rstrip('0').rstrip(',')}" if k else "–"], ["Satış fiyatı", tr.fmt(b["ask"], 2) if b["ask"] else "–"], [f"{REF[ccy][0]} farkı", f"{tr.fmt(sp, 0, True)} bp" if sp is not None else "–"]]})
    s0, s1, s12 = (_eb_egri(xs, ccy, side) for xs in (mine, old[30].values(), old[365].values()))
    hi = max(b["years"] for b in mine)
    grid = [0.75 + (hi - 0.75) * (i / 50) ** 1.4 for i in range(51)]
    lines = [{"n": f"Türkiye, {tr.day(d)}", "p": [(t, s0(t)) for t in grid], "c": 1, "smooth": 1}] if s0 else []
    for s, n, col in ((s1, 30, 3), (s12, 365, 4)):
        if s:
            lines.append({"n": f"Türkiye, {tr.day(B[n])}", "p": [(t, s(t)) for t in grid], "c": col, "dash": 1, "smooth": 1})
    lines.append({"n": REF[ccy][1], "p": [(t, now(t)) for t in grid if now(t) is not None], "c": 2, "smooth": 1})
    us10, de10 = px_of("RT:US10Y"), px_of("RT:DE10Y")
    cs, how = bonds.country_spread(us10) if us10 else (None, "")
    dd, sv, uv, tv = _spread_hist()
    was = dict(zip(dd, sv))
    csm, csy = was.get(B[30]), was.get(B[365])
    ed, ev = _obs("EMSPREAD", ago(days=60))
    em = bars.asof(ed, ev, 12) if ed else (lambda q: None)
    mk = med([r["k"] for r in rows])
    tiles = [("Türkiye ülke primi", BP(cs * 100) if cs is not None else None, "str", _bps(cs, csm), "bp", f"Türkiye'nin dolarla borçlanırken ABD'den ne kadar fazla ödediği: 7–13 yıl vadeli dolar tahvillerinin orta getirilerinin medyanı − ABD 10 yıllık ({how}). Seçilen taraf bu sayıyı değiştirmez"),
             ("Bir yıl önce", BP(csy * 100) if csy is not None else None, "str", f"o günden beri {BP(_bps(cs, csy), True)}" if csy is not None and cs is not None else None, "str", "Ülke priminin bir yıl önceki düzeyi"),
             ("Gelişen piyasa farkı", BP(ev[-1] * 100) if ev else None, "str", _bps(ev[-1], em(tr.ymd(tr.to_date(ed[-1]) - dt.timedelta(days=30)))) if ev else None, "bp", f"Gelişen ülke şirket tahvillerinin ABD Hazinesine göre farkı (ICE BofA, FRED{', ' + tr.day(ed[-1]) if ed else ''}). Türkiye'ye özgü olanı ayırmak için"),
             (f"{REF[ccy][0]} 10 yıl", P2(us10 if ccy == "USD" else de10), "str", _bps(us10 if ccy == "USD" else de10, hist_at(f"RT:{'US' if ccy == 'USD' else 'DE'}10Y", ago(days=60))(ago(days=30))), "bp", f"{REF[ccy][1]}nin yıllık getirisi", f"RT:{'US' if ccy == 'USD' else 'DE'}10Y GP")]
    for t in (5, 10):
        if s0 and s0(t) is not None:
            tiles.append((f"{t} yıllık getiri, {ty}", P2(s0(t)), "str", _bps(s0(t), s1(t)) if s1 else None, "bp", f"{ny}. Türkiye eğrisinden okunur"))
    tiles += [("Alış satış makası", P2(mk), "str", "medyan, fiyata göre", "str", "Bankanın satış ve alış temiz fiyatları arasındaki fark. Alıp hemen satan bunu kaybeder")]
    cols = [U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("t", "Yıl", "n1", nm=True, tip="Vadeye kalan"), U.col("c", "Kupon", "pc", dec=3, nm=True, tip="Yıllık; alış ve satış fiyatlarından geri çözüldü"), U.col("b", "Alış", "n2", nm=True, tip="Bankanın alış fiyatı, 100 nominal için; işlemiş faiz dahil"), U.col("a", "Satış", "n2", tip="Bankanın satış fiyatı, 100 nominal için; işlemiş faiz dahil"), U.col("p", "Temiz satış", "n2", nm=True, tip="Satış fiyatından işlemiş faiz çıkarılınca"),
            U.col("y", f"Getiri, {ty}", "pc", dec=2, tip=ny), U.col("s", "Süre", "n2", nm=True, tip="Düzeltilmiş süre, satış fiyatından: getiri 1 puan artarsa fiyat yaklaşık bu kadar yüzde düşer"), U.col("f", f"{REF[ccy][0]} farkı", "bp", nm=True, tip=f"Aynı vadedeki {REF[ccy][1]} getirisine göre fark; ara vadeler doğrusal bulunur"),
            U.col("w", "1 hafta", "bp", nm=True, tip="Getirinin bir haftalık değişimi"), U.col("h", "1 ay", "bp", nm=True, tip="Getirinin bir aylık değişimi"), U.col("r1", "1 ay kazanç", "pct", nm=True, tip="Bir ay önce alıp tutanın kazancı: fiyat ve kupon, kendi para biriminde; bankanın alış fiyatları arasında"), U.col("r12", "1 yıl kazanç", "pct", nm=True, tip="Bir yıl önce alıp tutanın kazancı, kuponlar dahil; bankanın alış fiyatları arasında"), U.col("k", "Makas", "pc", dec=2, nm=True, tip="Bankanın satış ve alış temiz fiyatları arasındaki fark"), U.col("tl", "1.000 nominal, TL", "n0", nm=True, tip=f"Satış fiyatı ve anlık {'dolar' if ccy == 'USD' else 'avro'} kuruyla ödenecek tutar"), U.col("q", "Hesap", nm=True)]
    out: List[Optional[dict]] = [U.tiles(tiles, note="Renkli küçük sayılar bir aylık değişimdir; 100 bp (baz puan) = 1 puan."), U.row(
        xy(f"Getiri eğrisi, {ty}", ("Vadeye kalan yıl", "n1"), (f"Getiri ({ty}), %", "n2"), lines, pts, groups=["Tahviller"], gcol=[1], h=340, note="Türkiye çizgileri noktalara oturtulmuş düzgün eğrilerdir; ara vadeyi okumak içindir. " + ("Dolar tahvillerinde getiri yarı yıllık bileşiktir." if ccy == "USD" else "Avro tahvillerinde getiri yıllık bileşiktir.")),
        U.line("Ülke primi ve bileşenleri, %", [U.series("Türkiye, dolar", dd, tv, color=1), U.series("ABD 10 yıl", dd, uv, color=2), U.series("Ülke primi", dd, sv, color=4)], f="n2", h=300, note=f"Depodaki {len(dd)} günden. Türkiye: 7–13 yıl vadeli dolar tahvillerinin medyanı." + (" Her iş günü bir nokta eklenir." if len(dd) < 60 else "")) if len(dd) > 1 else None, w=(1.45, 1))]
    out.append(U.table("Dolar tahvilleri" if ccy == "USD" else "Avro tahvilleri", cols, rows, nosort=False, search=False, limit=60, note="Fiyatlar tek bir bankanın gösterge fiyatıdır; başka kurumun fiyatı ve en az tutarı farklı olabilir. " + ("Sarı fiyatlarda kupon günü iki valörün arasına düşer: alış fiyatı kuponu içerir, satış fiyatı içermez. Alış bu yüzden satıştan yüksek görünebilir. " if any(r["_ex"] for r in rows) else "") + (f"Karşılaştırma günleri: {', '.join(tr.day(q) for q in sorted(set(filter(None, B.values()))))}." if any(B.values()) else "Karşılaştırma için geçmiş gün henüz birikmedi.")))
    out.append(_parity(c, ccy, s0, fx, ty))
    out.append(U.note(U.doc(euro), title="Hesap nasıl yapılıyor?"))
    return out


def _spread_hist() -> Tuple[List[int], List[float], List[float], List[float]]:
    """Depodaki her gün için (gün, ülke primi, ABD 10 yıl, Türkiye medyanı)."""
    ds = bonds.eb_days()
    if not ds:
        return [], [], [], []
    us = hist_at("RT:US10Y", tr.ymd(tr.to_date(ds[0]) - dt.timedelta(days=20)))
    out = []
    for q in ds:
        t = med([b["yld"] for b in bonds.eb_on(q).values() if b["ccy"] == "USD" and 7 <= b["years"] <= 13])
        u = (px_of("RT:US10Y") if q == ds[-1] else None) or us(q)
        if t is not None and u is not None:
            out.append((q, t - u, u, t))
    a = list(zip(*out)) if out else [(), (), (), ()]
    return list(a[0]), list(a[1]), list(a[2]), list(a[3])


def fut_curve(und: str) -> Tuple[Optional[int], List[Tuple[float, float]]]:
    """VİOP'ta o dayanağın olağan vadeleri: (gün, [(o günden vadeye yıl, uzlaşma)]). Süre bugünden değil uzlaşma gününden sayılır; FX ve ECFC'deki 12 ay sonrası kur da öyledir."""
    d = mdb.val("SELECT MAX(d) FROM viop WHERE und=?", und)
    return d, [(x["n"] / 365, x["settle"]) for x in opt.futs(und, d) if x["n"] > 0] if d else []


def _eb_egri(xs: Iterable[dict], ccy: str, side: str) -> Optional[Callable[[float], Optional[float]]]:
    """Eurobond getirilerine oturtulan eğri. En kısa ve en uzun vadenin dışında boş döner: avroda en kısa kâğıt üç yılı aşınca eğri 1 yıla uzatılırsa eksi getiri çıkar."""
    p = sorted((b["years"], y) for b in xs for y in [bonds.eb_yield(b, side)] if b["ccy"] == ccy and y and b["years"] > 0.7)
    s = bonds.smooth(p)
    return (lambda t: s(t) if p[0][0] - 0.1 <= t <= p[-1][0] + 0.1 else None) if s else None


def _parity(c, ccy: str, s0, fx: Optional[float], taraf: str) -> Optional[dict]:
    """TL tahvil ile döviz tahvilini eşitleyen kur."""
    ds = bonds.days()
    f = bonds.fit(ds[-1]) if ds else None
    if not f or not s0 or not fx:
        return None
    vd, vi = fut_curve("D_USDTRY" if ccy == "USD" else "D_EURTRY")
    vf = stats.curve(vi) if len(vi) > 1 else None
    sv = serie("BEKKUR12") if ccy == "USD" else {}
    rows = []
    for t in (1, 2, 3, 5, 7):
        y = s0(t)
        if t > f.t1 + 0.1 or y is None:
            continue
        tl = f.par(t)
        e = ((1 + y / 200) ** 2 - 1) * 100 if ccy == "USD" else y
        g = (1 + tl / 100) / (1 + e / 100) - 1
        rows.append({"t": term(t), "tl": tl, "y": e, "g": g * 100, "k": fx * (1 + g) ** t, "v": vf(t) if vf and t <= vi[-1][0] + 0.05 else None, "s": sv.get("v") if t == 1 else None})
    if not rows:
        return None
    c.src(BIST, ds[-1], "eod")
    if any(r["v"] is not None for r in rows):
        c.src("Borsa İstanbul VİOP", vd, "eod", "uzlaşma fiyatları")
    n = "Dolar" if ccy == "USD" else "Avro"
    return U.table(f"{n} tahvili mi TL tahvil mi? Başabaş kur", dolu([U.col("t", "Vade"), U.col("tl", "TL tahvil", "pc", dec=2, tip="TL verim eğrisinden, yıllık bileşik"), U.col("y", f"{n} tahvili", "pc", dec=2, tip=f"Getiri eğrisinden ({taraf}), yıllık bileşik"), U.col("g", "Yıllık kur artışı", "pc", dec=2, nm=True, tip="İki tahvili eşitleyen artış. Kur her yıl bundan çok artarsa döviz tahvili, az artarsa TL tahvil daha çok kazandırır"),
                                                                 U.col("k", "Başabaş kur", "n2", tip="Vade sonunda iki tahvili eşitleyen kur"), U.col("v", "Vadeli piyasada kur", "n2", nm=True, tip="VİOP uzlaşma fiyatlarından, aynı vade"), U.col("s", "Anketteki kur", "n2", nm=True, tip="TCMB piyasa katılımcıları anketi, 12 ay sonrası")], rows), rows, nosort=True, search=False, cmd="BOND",
                   note=("" if s0(1) is not None else f"Kısa vadede eğri çizecek {tr.lower(n)} tahvili yok. ") + "Vergi, alış satış makası ve kuponların yeniden yatırılması hesapta yoktur. Vadeli piyasadaki kur bir tahmin değildir; faiz farkını yansıtır.")


def eb_page(c, isin: str, d: int):
    days = bonds.eb_days()
    dd = next((q for q in reversed(days) if isin in bonds.eb_on(q)), None)
    if dd is None:
        raise NoData(f"{isin} için fiyat yok", "EUB yazarak bütün listeye bakabilirsin.")
    b = bonds.eb_on(dd)[isin]
    c.src(ZIRAAT, dd, "eod")
    if dd < d:
        c.warn(f"Banka bu tahvili {tr.day(dd)} gününden sonra fiyatlamadı.")
    ccy = b["ccy"]
    cp = bonds.eb_coupons().get(isin, {})
    k, now = cp.get("c"), ref_curve(ccy)
    ka, kb = bonds.eb_calc(b, k, dd, "ask"), bonds.eb_calc(b, k, dd, "bid")
    fx = px_of("FX:USDTRY" if ccy == "USD" else "FX:EURTRY")
    f, basis = bonds.eb_conv(ccy)
    n = "dolar" if ccy == "USD" else "avro"
    mine = [q for q in days if isin in bonds.eb_on(q)]
    R = {m: (bonds.eb_return(isin, k, q, dd), q) for m in (7, 30, 91, 182, 365, 730) for q in [bonds.near_day(mine, dd, m)] if q}
    sp = _bps(b["yld"], now(b["years"]))
    ex = bonds.eb_ex(b, dd) if k and b["bid"] and b["ask"] else None
    tiles = [("Satış fiyatı", b["ask"], "n2", f"alış {tr.fmt(b['bid'], 2)}" + (f", {tr.day(ex, False)} kuponuyla" if ex else "") if b["bid"] else None, "str", "Bankanın müşteriye fiyatı; işlemiş faiz dahil" + (f". Kupon günü {tr.day(ex)} iki valörün arasına düşüyor: alış fiyatı kuponu içerir, satış fiyatı içermez" if ex else "")),
             ("Getiri, orta", P2(b["yld"]), "str", " · ".join(f"{TARAF[q][0]} %{tr.fmt(b[q + '_yld'], 2)}" for q in ("ask", "bid") if b[q + "_yld"]), "str", TARAF["mid"][1] + ". Listede, grafikte ve farkta bu kullanılır; alıp vadeye kadar tutanın getirisi satış fiyatından hesaplanandır"),
             ("Kupon", P2(k, 3), "str", f"yılda {f} kez" if k else "çözülemedi", "str", "Alış ve satış fiyatlarından geri çözüldü"), ("Düzeltilmiş süre", ka["mod"] if ka else None, "n2", "yıl", "str", "Satış fiyatından. Getiri 1 puan artarsa fiyat yaklaşık bu kadar yüzde düşer"),
             (f"{REF[ccy][0]} farkı", BP(sp, True), "str", f"aynı vade %{tr.fmt(now(b['years']), 2)}" if now(b["years"]) else None, "str", "Orta getirinin aynı vadedeki güvenli tahvile göre fazlası; 100 bp (baz puan) = 1 puan"), ("Vadeye kalan", b["years"], "n1", "yıl", "str"),
             ("1.000 nominal", b["ask"] * 10 * fx if b["ask"] and fx else None, "n0", f"TL; {tr.fmt(b['ask'] * 10, 0)} {n}" if b["ask"] else None, "str", "Satın almak için ödenecek tutar")]
    hs = [(q, bonds.eb_on(q)[isin]) for q in days if isin in bonds.eb_on(q)]
    cur = []
    for q, z in hs:
        cur.append(ref_curve(ccy, q)(z["years"]))
    info = [("Vade", b["maturity"], "date"), ("Para birimi", ccy, "str"), ("Kupon ödemesi", "Yılda iki kez, 30/360" if f == 2 else "Yılda bir kez, gerçek gün", "str"), ("Kupon kaç gözlemden", cp.get("n"), "int", "Kaç fiyatın aynı kuponu verdiği")]
    if ka:
        info += [("Temiz satış fiyatı", ka["clean"], "n3"), ("İşlemiş faiz", ka["accrued"], "n3", "Satış valörüne göre, 100 nominal için"), ("Cari verim", P2(k / ka["clean"] * 100) if k else None, "str", "Yıllık kupon ÷ temiz fiyat"), ("Dışbükeylik", ka["convexity"], "n2", "Süre tahmininin büyük faiz değişimlerindeki düzeltmesi"), (f"DV01, 100 bin nominal, {n}", ka["dv01"] * 1000, "n2", "Getiri 1 baz puan (0,01 puan) değişince tutardaki değişim"),
                 ("Alış satış makası", P2((ka["clean"] / kb["clean"] - 1) * 100) if kb else None, "str", "Temiz fiyatlar arasında")]
    out: List[Optional[dict]] = [U.tiles(tiles), U.row(
        U.line("Getiri, %", [U.series("Bu tahvil", [q for q, _ in hs], [z["yld"] for _, z in hs], color=1), U.series(REF[ccy][1] + ", aynı vade", [q for q, _ in hs], cur, color=2, dash=True)], f="n2", h=230, note=f"Depodaki {len(hs)} günden; orta getiri.") if len(hs) > 1 else None,
        U.table("Toplam getiri", [U.col("p", "Dönem"), U.col("r", n.capitalize(), "pct", tip="Kuponlar dahil, bankanın alış fiyatları arasında"), U.col("t", "TL", "pct"), U.col("d", "Başlangıç", "date")], _eb_perf(R, dd, ccy), nosort=True, search=False) if R else None,
        U.kv("Künye", info, cols=1), w=[q for q, z in ((1.5, len(hs) > 1), (0.9, bool(R)), (1, True)) if z])]
    if ka:
        s = bonds.eb_settle(dd, "ask")
        fl = [{"d": tr.ymd(q), "n": (q - s).days, "c": k / f * 1000 if k else None, "a": 100000.0 if q == tr.to_date(b["maturity"]) else None, "tl": a * 1000 * fx if fx else None} for q, a in ka["flows"]]
        sh = [{"s": duz(x), "y": b["ask_yld"] + x / 100, "p": (z := stats.bond(s, tr.to_date(b["maturity"]), k, f, y=b["ask_yld"] + x / 100, basis=basis))["clean"], "g": (z["dirty"] / ka["dirty"] - 1) * 100} for x in (-200, -100, -50, 0, 50, 100, 200, 300) if b["ask_yld"] + x / 100 > 0]
        out.append(U.row(
            U.table(f"Kalan ödemeler, 100 bin nominal ({n})", [U.col("d", "Gün", "date"), U.col("n", "Kalan", "days", nm=True), U.col("c", "Kupon", "n2"), U.col("a", "Anapara", "n0"), U.col("tl", "TL karşılığı", "n0", tip="Bugünkü kurla")], fl, nosort=True, search=False, limit=16),
            U.table("Getiri değişirse", [U.col("s", "Kayma", "bp", tip="Getirinin değişimi; 100 bp = 1 puan"), U.col("y", "Getiri, alırken", "pc", dec=2), U.col("p", "Temiz satış", "n2"), U.col("g", "Etki", "pct", tip="Ödenecek fiyatın değişimi")], sh, nosort=True, search=False, cmd=f"{isin} YAS", note=f"Başka senaryolar, elde tutma süresi ve tutarlar için `{isin} YAS|YAS` ekranını aç."), w=(1.3, 1)))
    peers = sorted((q for q in bonds.eb_on(dd).values() if q["ccy"] == ccy), key=lambda q: abs(q["years"] - b["years"]))[:7]
    cps = bonds.eb_coupons()
    out.append(U.table("Yakın vadeliler", [U.col("i", "ISIN", "sym"), U.col("m", "Vade", "date"), U.col("c", "Kupon", "pc", dec=3, nm=True), U.col("a", "Satış", "n2"), U.col("y", "Orta getiri", "pc", dec=2), U.col("f", f"{REF[ccy][0]} farkı", "bp", nm=True), U.col("s", "Süre", "n2", nm=True, tip="Düzeltilmiş süre: getiri 1 puan artarsa fiyat yaklaşık bu kadar yüzde düşer")],
                       [{"i": U.cell(q["isin"], sym=q["isin"], cmd=f"{q['isin']} EURO"), "m": q["maturity"], "c": cps.get(q["isin"], {}).get("c"), "a": q["ask"], "y": q["yld"], "f": duz(_bps(q["yld"], now(q["years"]))), "s": (bonds.eb_calc(q, cps.get(q["isin"], {}).get("c"), dd) or {}).get("mod"), "_s": "hl" if q["isin"] == isin else ""} for q in sorted(peers, key=lambda q: q["maturity"])], nosort=True, search=False))
    return out


def _eb_perf(R: dict, d: int, ccy: str) -> List[dict]:
    g = hist_at("FX:USDTRY" if ccy == "USD" else "FX:EURTRY", tr.ymd(tr.to_date(d) - dt.timedelta(days=1100)))
    nm = {7: "1 hafta", 30: "1 ay", 91: "3 ay", 182: "6 ay", 365: "1 yıl", 730: "2 yıl"}
    out = []
    for m, (r, q) in R.items():
        a, b = g(q), g(d)
        out.append({"p": nm[m], "r": r, "t": ((1 + r / 100) * b / a - 1) * 100 if r is not None and a and b else None, "d": q})
    return out


@detail("EUB")
def _des_eub(c):
    d, bs = bonds.eurobonds()
    return eb_page(c, c.code, d)


# --- YAS -----------------------------------------------------------------------------------------------------
BASIS = [("TL", "TL devlet tahvili (182 gün)"), ("30/360", "30/360"), ("ACT/ACT", "Gerçek/gerçek")]


def calc(basis: str, settle: dt.date, mat: dt.date, coupon: float, freq: int, y: Optional[float] = None, clean: Optional[float] = None) -> Optional[dict]:
    if basis == "TL":
        return bonds.tl_bond(settle, mat, coupon, y=y, clean=clean)
    return stats.bond(settle, mat, coupon, freq if coupon > 0 else 0, y=y, clean=clean, basis=basis)


def _default_bond() -> Optional[str]:
    """En çok işlem gören, vadesi 2–6 yıl sabit kuponlu tahvil."""
    ds = bonds.days()
    if not ds:
        return None
    lim = ds[-10] if len(ds) > 10 else ds[0]
    xs = [(sum(r[5] for r in x["rows"] if r[0] >= lim), i) for i, x in bonds.book().items() if x["typ"] == "SABIT" and not x["sukuk"] and x["coupon"] and x["rows"][-1][0] >= lim and 700 < x["rows"][-1][1] < 2200]
    return max(xs)[1] if xs else None


@fn("YAS", "Tahvil hesabı", "Tahvil", opt=("BOND", "EUB"), alias=("TAHVILHESAP", "YA"), refresh=0, ex="US900123AT75 YAS",
    desc="Fiyattan getiri ya da getiriden fiyat; işlemiş faiz, süre, dışbükeylik, DV01, nakit akımı, elde tutma ve getiri kayması senaryoları")
def yas(c):
    bonds.register()
    if not c.r and "vade" not in c.p:
        if c.args:
            r = inst.get(f"BOND:{tr.upper(c.args[0])}") or inst.get(f"EUB:{tr.upper(c.args[0])}")
        else:
            i = _default_bond()
            r = inst.get(f"BOND:{i}") if i else None
            if r:
                c.warn("ISIN yazmadığın için en çok işlem gören tahvillerden biri örnek olarak açıldı. Alanları değiştirip kendi tahvilini de hesaplayabilirsin.")
        if r:
            c.r, c.sym, c.code = r, r["sym"], r["code"]
    today = cal.today()
    t1 = cal.next_trading_day(today)
    z: Dict[str, Any] = {"mat": 0, "cp": None, "freq": 2, "basis": "TL", "settle": t1, "px": None, "y": None, "ccy": "TL", "reel": False}
    if c.r and c.r["kind"] == "BOND":
        x = bonds.book().get(c.code)
        if not x:
            raise NoData(f"{c.code} bülten arşivinde yok")
        r = next((r for r in reversed(x["rows"]) if r[3] is not None), None)
        if x["typ"] in ("DEGISKEN", "ALTIN", "") or x["coupon"] is None:
            raise UserError(f"{c.code} için hesap yapılamıyor: {tr.lower(bonds.TYPES[x['typ']])}, sonraki ödemeleri belli değil", hint=f"Fiyat geçmişi için {c.code} BOND")
        z.update(mat=x["maturity"], cp=x["coupon"], freq=2 if x["coupon"] else 0, px=r[2] if r else None, y=r[3] if r else None, ccy={"TRY": "TL"}.get(x["ccy"], x["ccy"]))
        c.src(BIST, x["rows"][-1][0], "eod")
        z["reel"] = x["typ"] == "TUFE"
        if z["reel"]:
            c.warn("TÜFE'ye endeksli tahvil: bütün sayılar reeldir, gerçek tutarlar enflasyonla büyür.")
    elif c.r:
        dd = next((q for q in reversed(bonds.eb_days()) if c.code in bonds.eb_on(q)), None)
        if dd is None:
            raise NoData(f"{c.code} için fiyat yok")
        b = bonds.eb_on(dd)[c.code]
        k = bonds.eb_coupons().get(c.code, {}).get("c")
        f, bs = bonds.eb_conv(b["ccy"])
        q = bonds.eb_calc(b, k, dd)
        s0 = tr.ymd(bonds.eb_settle(dd, "ask"))
        z.update(mat=b["maturity"], cp=k, freq=f, basis=bs, settle=s0 if s0 >= today else cal.next_trading_day(t1), px=q["clean"] if q else None, y=b["ask_yld"], ccy=b["ccy"])
        c.src(ZIRAAT, dd, "eod", "satış fiyatı ve alırken getirisi")
        if k is None:
            c.warn("Kupon fiyatlardan çözülemedi; elle yaz.")
    way = c.opt("yon", "Hesapla", [("g", "Getiriden fiyat"), ("f", "Fiyattan getiri")])
    vs = c.date("valor", "Valör", z["settle"], ex="28.12.2026")
    ms = c.date("vade", "Vade", z["mat"] or stats.add_months(cal.date(), 60), ex="16.04.2031")
    cp = c.num("kupon", "Yıllık kupon, %", z["cp"] if z["cp"] is not None else 30.0, 0, 200, w=70)
    basis = c.opt("esas", "Yöntem", BASIS, z["basis"], kind="select", tip="TL devlet tahvili: kuponlar vadeden geriye 182 günde bir, son dönemde basit iskonto. 30/360: dolar tahvilleri. Gerçek/gerçek: avro ve çoğu devlet tahvili")
    freq = 2 if basis == "TL" else int(c.opt("sik", "Yılda kupon", [("1", "1"), ("2", "2"), ("4", "4")], str(z["freq"] or 2)))
    if way == "g":
        y = c.num("getiri", "Getiri, %", round(z["y"], 3) if z["y"] is not None else 35.0, -50, 500, w=70)
        px = None
    else:
        px = c.num("fiyat", "Temiz fiyat", round(z["px"], 4) if z["px"] else 100.0, 0.01, 5000, w=80)
        y = None
    nom = c.num("nominal", "Nominal", 100000.0, 1, 1e12, w=100) or 100000.0
    if not vs or not ms:
        raise UserError(("Vade" if vs else "Valör") + " boş", hint="Takvimden bir gün seç")
    s, m = tr.to_date(vs), tr.to_date(ms)
    if m <= s:
        raise UserError("Vade valörden sonra olmalı")
    if (m - s).days > 36600:
        raise UserError("Vade en çok 100 yıl olabilir")
    if way == "g" and y is None or way == "f" and px is None or cp is None:
        raise UserError("Kupon ile getiri ya da fiyat alanlarından biri boş", hint="Eksik alanı doldur")
    k = calc(basis, s, m, cp, freq, y=y, clean=px)
    if not k:
        raise UserError("Bu fiyat için bir getiri bulunamadı", hint="Fiyat 100 nominal içindir; işlemiş faizi ekleme")
    y = k["ytm"]
    kk = nom / 100
    cur = z["ccy"]
    c.sub = f"vade {tr.day(tr.ymd(m))}, kupon %{tr.fmt(cp, 2)}"
    if cp <= 0:
        last, ip = ("basit", "Kuponsuz: vadede tek ödeme. Faiz kalan gün ÷ 365 ile basit hesaplanır; bülten de böyle yazar") if basis == "TL" else ("yıllık bileşik", "Kuponsuz: vadede tek ödeme. Faiz yılda bir bileşik, süre kalan gün ÷ 365")
    elif basis == "TL" and (m - s).days <= bonds.PER:
        last, ip = "son kupon döneminde basit", "Tek ödeme kaldı: faiz kalan gün ÷ 365 ile basit hesaplanır"
    else:
        last, ip = {1: "yıllık", 2: "yarı yıllık", 4: "üç ayda bir"}[freq] + " bileşik", "Kuponla aynı sıklıkta bileşik"
    gun = round(k["accrued"] / cp * 360) if cp > 0 and basis == "30/360" else (s - k["prev"]).days
    tiles = [("Temiz fiyat", k["clean"], "n4" if k["clean"] < 1000 else "n2", "100 nominal için", "str"), ("Getiri", P2(y, 3), "str", last, "str", ip), ("Yıllık bileşik", P2(k["ytm_eff"], 3), "str", "karşılığı", "str", "Farklı sıklıktaki tahvilleri ve mevduatı kıyaslamak için"), ("İşlemiş faiz", k["accrued"], "n4", f"{gun} gün" + (", 30/360" if basis == "30/360" else ""), "str", "Son kupondan valöre kadar biriken; alıcı satıcıya öder" + (f". 30/360 yönteminde her ay 30 gün sayılır; takvimde {(s - k['prev']).days} gün" if basis == "30/360" else "")) if cp > 0 else None,
             ("Ödenecek fiyat", k["dirty"], "n4", "temiz + işlemiş" if cp > 0 else "kuponsuz: işlemiş faiz yok", "str"), ("Süre", k["mac"], "n2", "yıl (Macaulay)", "str", "Ödemelerin bugünkü değerle ağırlıklı ortalama vadesi"), ("Düzeltilmiş süre", k["mod"], "n2", f"1 puan ≈ −\u2060%{tr.fmt(k['mod'], 1)}", "str", "Getiri 1 puan artarsa fiyatın yaklaşık yüzde kaybı"), ("Dışbükeylik", k["convexity"], "n2", "ikinci derece", "str", "Süre tahmininin büyük faiz değişimlerindeki düzeltmesi"), ("DV01", k["dv01"] * kk, "n2", f"{cur}, nominalin tümü", "str", "Getiri 1 baz puan değişince değerin değişimi")]
    fl = []
    tot = 0.0
    for q, a in k["flows"]:
        n = (q - s).days
        pv = a * k["df"](n) if "df" in k else None
        tot += a
        fl.append({"d": tr.ymd(q), "n": n, "c": (a - (100 if q == m else 0)) * kk or None, "a": nom if q == m else None, "p": pv * kk if pv is not None else None})
    if "df" not in k:                       # stats.bond akımı: aynı getiriyle iskonto
        t0 = [i for i in range(len(k["flows"]))]
        w = (s - k["prev"]).days / max(1, (k["flows"][0][0] - k["prev"]).days) if cp > 0 else 0
        if basis == "30/360" and cp > 0:
            w = k["accrued"] / (cp / freq)
        for i, (r_, (q, a)) in enumerate(zip(fl, k["flows"])):
            e = (t0[i] + 1 - w) if cp > 0 else (q - s).days / 365
            r_["p"] = a / (1 + y / 100 / (freq if cp > 0 else 1)) ** e * kk
    paid = k["dirty"] * kk
    amt = [("Ödenecek tutar", paid, "n2", cur), ("Temiz tutar", k["clean"] * kk, "n2"), ("İşlemiş faiz", k["accrued"] * kk, "n2"), ("Kalan kuponların toplamı", (tot - 100) * kk, "n2"), ("Vadede anapara", nom, "n2"), ("Toplam geri dönüş", tot * kk, "n2"), ("Kazanç, yeniden yatırım hariç", tot * kk - paid, "n2"), ("Getiri 1 puan artarsa", (calc(basis, s, m, cp, freq, y=y + 1)["dirty"] - k["dirty"]) * kk, "chg"), ("Getiri 1 puan düşerse", (calc(basis, s, m, cp, freq, y=y - 1)["dirty"] - k["dirty"]) * kk, "chg")]
    out: List[Optional[dict]] = [U.tiles(tiles)]
    span = max(3.0, y * 0.45)
    ys = [y + span * (i / 20 - 1) for i in range(41) if y + span * (i / 20 - 1) > 0]
    cv = [(q, calc(basis, s, m, cp, freq, y=q)["clean"]) for q in ys]
    tan = [(q, k["clean"] - k["mod"] * k["dirty"] * (q - y) / 100) for q in ys]
    out.append(U.row(U.kv(f"{tr.fmt(nom, 0)} nominal için, {cur}", amt, cols=1),
                     xy("Getiri ile fiyat", ("Getiri, %", "n2"), ("Temiz fiyat", "n2"), [{"n": "Fiyat", "p": cv, "c": 1, "smooth": 1}, {"n": "Yalnız süreyle tahmin", "p": tan, "c": 4, "dash": 1, "smooth": 1}], [{"x": y, "y": k["clean"], "l": "şimdi", "g": 0}], groups=["Bu tahvil"], gcol=[2], h=270), w=(1, 1.5)))
    out.append(_scen(basis, s, m, cp, freq, y, k, cur, z["reel"]))
    out.append(U.table(f"Nakit akımı, {tr.fmt(nom, 0)} nominal, {cur}", [U.col("d", "Gün", "date"), U.col("n", "Valörden", "days", nm=True), U.col("c", "Kupon", "n2"), U.col("a", "Anapara", "n2"), U.col("p", "Bugünkü değer", "n2")], fl, nosort=True, search=False, limit=40, foot={"d": {"v": "Toplam", "f": "str"}, "c": (tot - 100) * kk, "a": nom, "p": math.fsum(r["p"] or 0 for r in fl)}))
    return out


def horizon(basis: str, s: dt.date, m: dt.date, cp: float, freq: int, y: float, shift: float, h: dt.date, paid: float) -> Optional[float]:
    """h gününe kadar elde tutmanın toplam getirisi, %: o gün getiri y + shift olur, aradaki kuponlar y ile yeniden yatırılır."""
    e = calc(basis, s, m, cp, freq, y=y)
    got = 0.0
    yy = e["ytm_eff"] / 100
    for q, a in e["flows"]:
        if q <= h:
            got += a * (1 + yy) ** ((h - q).days / 365)
    if h < m:
        r = calc(basis, h, m, cp, freq, y=y + shift)
        if not r:
            return None
        got += r["dirty"]
    return (got / paid - 1) * 100


def _scen(basis: str, s: dt.date, m: dt.date, cp: float, freq: int, y: float, k: dict, cur: str, real: bool = False) -> Optional[dict]:
    left = (m - s).days
    H = [(n, l) for n, l in ((30, "1 ay"), (91, "3 ay"), (182, "6 ay"), (365, "1 yıl"), (730, "2 yıl"), (1095, "3 yıl")) if n < left - 10][:6]
    if not H:
        H = [(left, "Vade")]
    big = y > 15
    S = (-1000, -500, -300, -100, 0, 100, 300, 500, 1000) if big else (-200, -100, -50, -25, 0, 25, 50, 100, 200)
    S = tuple(q for q in S if y + q / 100 > 0)
    V = [[horizon(basis, s, m, cp, freq, y, q / 100, s + dt.timedelta(days=n), k["dirty"]) for n, _ in H] for q in S]
    heat = U.heat("Elde tutma getirisi: sütun süre, satır getiri kayması", [f"{tr.fmt(q, 0, True)} bp" if q else "değişmezse" for q in S], [l for _, l in H], V, "pct", scale="dir", lo=-40 if big else -20, hi=40 if big else 20, note=f"Dönemin toplam getirisi, {cur}. Getiri elde tutma süresinin sonunda kayar; aradaki kuponlar bugünkü getiriyle yeniden yatırılır.")
    if real:
        return heat
    # Aynı paranın kısa vadeli faizde duracağı seçenekle başabaş
    if cur == "TL":
        t = serie("TLREF")
        alt, name, cash = t.get("v"), "TLREF", (lambda n: ((1 + t["v"] / 36500) ** n - 1) * 100) if t.get("v") else None
    else:
        v = px_of("RT:US3M") if cur == "USD" else (serie("ECBRATE") or {}).get("v")
        alt, name, cash = v, "ABD 3 ay" if cur == "USD" else "ECB mevduat faizi", (lambda n: ((1 + v / 200) ** (n / 182.5) - 1) * 100) if v else None
    rows = []
    for n, l in H:
        h = s + dt.timedelta(days=n)
        flat = horizon(basis, s, m, cp, freq, y, 0, h, k["dirty"])
        r = cash(n) if cash else None
        be = stats._bisect(lambda q: horizon(basis, s, m, cp, freq, y, q, h, k["dirty"]) - r, -y + 0.01, 60.0) if r is not None and h < m else None
        rows.append({"l": l, "f": flat, "r": r, "x": flat - r if r is not None else None, "b": duz(be * 100 if be is not None else None)})
    be = U.table(f"{name} ile kıyas", [U.col("l", "Süre"), U.col("f", "Tahvil", "pct", tip="Getiri değişmezse elde tutma getirisi"), U.col("r", name, "pct", tip="Aynı sürede kısa vadeli faizin, bugünkü düzeyinde kalırsa getirisi"), U.col("x", "Fark", "pp"), U.col("b", "Başabaş kayma", "bp", nm=True, tip="Süre sonunda getiri bu kadar kayarsa tahvil ile kısa vadeli faiz eşitlenir. Artıysa o kadar artışa dayanır; eksiyse kazanmak için getirinin en az bu kadar düşmesi gerekir")], rows, nosort=True, search=False,
                 note=f"{name} bugün %{tr.fmt(alt, 2)}; süre boyunca değişmeyeceği varsayılır." if alt else f"{name} okunamadı.")
    return U.row(heat, be, w=(1.5, 1))

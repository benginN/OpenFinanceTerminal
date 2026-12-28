"""VİOP ekranları: VIOP (vadeli piyasa, dayanak ve sözleşme sayfaları), OMON (opsiyon zinciri, oynaklık, kazanç grafiği) ve FUT/OPT türlerinin DES ayrıntısı."""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import tr
from ..core.db import mdb
from ..core.errors import NoData
from ..model import bars, inst, opt, stats
from . import fn
from . import ui as U
from ._ortak import ago, detail, med, rf
from .tahvil import P2, _bps, duz, ref_curve, xy

SAAT = "Kur ve madende eldeki spot kapanışı vadelininkinden başka saattedir. Bu yüzden taşıma iki vadenin farkından okunur, spot da en yakın vadeden o oranla geriye hesaplanır"
SRC = "Borsa İstanbul VİOP bülteni"
GRP_COL = {"Endeks": 1, "Pay": 2, "Döviz": 3, "Maden": 4}
OKU = "Fiyat ile açık pozisyonun birlikte yönü. Fiyat ve pozisyon artıyorsa yeni alım, fiyat artıp pozisyon azalıyorsa satış kapanıyor; fiyat düşüp pozisyon artıyorsa yeni satış, ikisi de düşüyorsa alış kapanıyor. Olağan yorumdur, kanıt değildir"
YAZIM = re.compile(r"^(TM_)?[FO]_[A-Z0-9_.]+$")


def _days() -> List[int]:
    ds = opt.days()
    if not ds:
        raise NoData("VİOP bülteni henüz inmedi", "SRC ekranında “viop” işinin durumuna bakabilirsin.")
    return ds


def _pf(u: str, v: Optional[float]) -> str:
    """Dayanağın fiyat biçimi: kurda dördüncü haneye dek, ötekilerde olağan."""
    return "px" if not v or opt.und(u)["grp"] != "Döviz" else "n4" if v < 10 else "n3"


def _px(u: str, v: Optional[float]) -> Any:
    f = _pf(u, v)
    return v if f == "px" else U.cell(v, f=f)


def _cell(u: str, fn_: str) -> Any:
    """Dayanak adı; sembolü varsa ekrana bağlı."""
    q = opt.und(u)
    k = q["spot"].split(":", 1)[-1] if q["spot"] else ""
    return U.cell(q["name"], cmd=f"{k} {fn_}" if k and opt.und_of(q["spot"]) else "")


def _uzak(v: Optional[float], ad: str = "uzaklık") -> Optional[str]:
    """Düzey olan yüzde: değişim sanılmasın diye adıyla ve renksiz yazılır."""
    return None if v is None else f"{ad} {tr.pct(v, 2, True)}"


def _gore(v: Optional[float], ad: str = "tahvil") -> Optional[str]:
    """Kıyaslanan faizin kendisi: okur farkı değil iki sayıyı yan yana görür."""
    return None if v is None else f"{ad} {tr.pct(v, 1)}"


def _ay(v: Optional[float]) -> Optional[str]:
    return None if v is None else f"1 ayda {tr.fmt(v, 1, True)} puan"


def spots(d: int) -> Callable[[str], Optional[float]]:
    """Bir günün spot kapanışları: pay ve endeks tek sorguyla, ötekiler kendi geçmişinden."""
    b = {r[0]: r[1] for r in mdb.tuples("SELECT i.sym,b.c FROM bars b JOIN inst i ON i.id=b.inst WHERE b.d=? AND i.kind IN ('EQ','IDX')", d)}
    a = tr.ymd(tr.to_date(d) - dt.timedelta(days=12))
    return lambda u: b.get(opt.und(u)["spot"]) or opt.spot_at(u, a)(d)


class Rates:
    """Bir günün karşılaştırma faizleri: TL eğrisi, TLREF, dolar ve avro devlet tahvili eğrisi. Hepsi yıllık bileşik, %."""

    def __init__(self, d: int):
        self.d, self.df = d, opt.discount(d)
        self.tlref, self.how = rf()
        self.usd, self.eur = stats.curve(opt.usd_yields(d)), ref_curve("EUR", d)

    def tl(self, t: float) -> float:
        return (self.df(t) ** (-1 / t) - 1) * 100

    def foreign(self, u: str, t: float) -> Optional[float]:
        """Dayanağın kendi getirisi: dolarda ABD, avroda Almanya faizi; öteki TL dayanaklarda sıfır."""
        if u in ("D_USDTRY", "USDTRYP", "D_USDTRYK"):
            return self.usd(t)
        if u in ("D_EURTRY", "D_EURUSD"):
            return self.eur(t)
        return None if opt.und(u)["grp"] in ("Döviz", "Faiz ve enerji") else 0.0

    def implied_tl(self, u: str, a: Optional[float], t: float) -> Optional[float]:
        """Vadeli fiyatın ima ettiği TL faizi: (1 + taşıma) × (1 + dayanağın kendi faizi) − 1. Dolarla fiyatlanan dayanakta tanımsız."""
        f = self.foreign(u, t)
        return None if a is None or f is None or opt.und(u)["usd"] else ((1 + a / 100) * (1 + f / 100) - 1) * 100

    def fair(self, u: str, t: float) -> Optional[float]:
        """Faiz farkının gerektirdiği yıllık taşıma, %."""
        f = self.foreign(u, t)
        if f is None:
            return None
        own = self.usd(t) if opt.und(u)["usd"] else self.tl(t)
        return ((1 + own / 100) / (1 + f / 100) - 1) * 100 if own is not None else None


def _gereken(u: str) -> str:
    """Adil taşımanın kaynağı: iki parayla yazılan dayanakta faiz farkı, ötekilerde fiyatın yazıldığı paranın faizi."""
    q = opt.und(u)
    return "iki paranın faiz farkının" if q["grp"] == "Döviz" else "ABD faizinin" if q["usd"] else "TL faizinin"


def divs(u: str, a: int, b: int) -> float:
    """(a, b] arasında payın fiyatından düşecek brüt nakit temettü."""
    if not opt.und(u)["spot"].startswith("EQ:"):
        return 0.0
    return mdb.val("SELECT SUM(cash) FROM ca WHERE code=? AND cash>0 AND d>? AND d<=?", u, a, b) or 0.0


# --- VIOP: genel -------------------------------------------------------------------------------------------
@fn("VIOP", "Vadeli piyasa", "Vadeli", opt=("EQ", "IDX", "FX", "CMD", "FUT", "OPT"), alias=("VADELI", "FUTURES"), topics=("eod",), refresh=300, ex="XU030 VIOP",
    desc="Vadeli sözleşmeler: baz, fiyatların ima ettiği faiz, açık pozisyon ve hacim; dayanak yazılırsa vade yapısı ve geçmişi, kod yazılırsa sözleşmenin sayfası")
def viop(c):
    ds = _days()
    if c.r and c.r["kind"] in ("FUT", "OPT"):
        return contract(c, c.code)
    if not c.r and c.args and YAZIM.match(tr.upper(c.args[0])):
        return contract(c, tr.upper(c.args[0]))
    if c.r:
        u = opt.und_of(c.sym)
        if not u or not opt.futs(u, ds[-1], True):
            raise NoData(f"{c.code} üzerine vadeli sözleşme yok", "Borsa İstanbul'da en yakını BIST 30: `XU030 VIOP`. Bütün dayanaklar için yalnız `VIOP` yaz." if c.r["kind"] == "IDX" else "Bütün dayanaklar için yalnız `VIOP` yaz.")
        return under(c, u, ds)
    if c.args:
        c.warn(f"“{' '.join(c.args)}” bir dayanak ya da sözleşme değil; genel görünüm açıldı.")
    return board(c, ds)


_oih: Dict[tuple, tuple] = {}


def oi_hist() -> Tuple[List[int], Dict[str, List[float]]]:
    """Gruplara göre açık pozisyon tutarı, milyar dolar. Vadelide uzlaşma fiyatı, opsiyonda dayanağın fiyatı ile. Bülten arşivi değişene dek bellekte kalır."""
    k = opt.rev()
    v = _oih.get(k)
    if v is None:
        v = _oi_hist()
        _oih.clear()
        _oih[k] = v
    return v


def _oi_hist() -> Tuple[List[int], Dict[str, List[float]]]:
    fx = opt.spot_at("D_USDTRY", opt.days()[0])
    ref: Dict[Tuple[int, str], float] = {(d, u): s for d, u, s, _ in mdb.tuples("SELECT d,und,settle,MIN(expiry) FROM viop WHERE typ='F' AND settle>0 AND code NOT LIKE 'TM%' GROUP BY 1,2")}
    out: Dict[int, Dict[str, float]] = {}
    for d, u, typ, m, n in mdb.tuples("SELECT d,und,typ,SUM(oi*settle),SUM(oi) FROM viop WHERE oi>0 GROUP BY 1,2,3"):
        q = opt.und(u)
        k = fx(d)
        if not k or not q["size"]:
            continue
        v = m if typ == "F" else n * (ref.get((d, opt.FUT_OF.get(u, u))) or 0)
        x = out.setdefault(d, {})
        g = q["grp"] if typ == "F" else "Opsiyon"
        x[g] = x.get(g, 0) + v * q["size"] * (1 if q["usd"] else 1 / k) / 1e9
    ds = sorted(out)
    return ds, {g: [out[d].get(g, 0) for d in ds] for g in ("Endeks", "Pay", "Döviz", "Maden", "Opsiyon")}


def board(c, ds: List[int]):
    d = ds[-1]
    c.src(SRC, d, "eod")
    R, m = Rates(d), opt.day_before(d, 30)
    base = min(m or d, ds[-21] if len(ds) > 21 else ds[0])
    H: Dict[str, Dict[int, Tuple[float, float]]] = {}
    for q, u, val, oi in mdb.tuples("SELECT d,und,SUM(val),SUM(oi) FROM viop WHERE typ='F' AND d>=? GROUP BY 1,2", base):
        H.setdefault(u, {})[q] = (val or 0, oi or 0)
    sp = spots(d)
    fx = sp("D_USDTRY") or 0
    rows, days20 = [], [q for q in ds[-21:-1]]
    for u, h in H.items():
        fs = [x for x in opt.futs(u, d) if x["n"] > 0]
        if not fs:
            continue
        q, f, z = opt.und(u), fs[0], opt.futs(u, d, True)
        s = sp(u)
        p = opt.carry(u, fs, s, lambda e: divs(u, d, e))
        a = p["a"] if p else None
        r = R.implied_tl(u, a, p["n"] / 365) if p else None
        err = opt.tick(s) / s * 36500 / p["n"] if p and q["grp"] == "Pay" else 0          # fiyat adımının yıllığa etkisi, puan
        why = "" if p else "Son bültende, aralarında 25 gün olan iki vade işlem görmedi" if q["grp"] in opt.PAIR else "Spot fiyatı yok" if not s else "Vadesine 20 günden çok kalan sözleşme son bültende işlem görmedi; uzlaşma fiyatı eski"
        oi, doi = sum(x["oi"] or 0 for x in z), sum(x["oi_chg"] or 0 for x in z)
        val, usual = h.get(d, (0, 0))[0], med([h.get(k, (0, 0))[0] for k in days20])
        if not oi and not val:
            continue
        chg = (f["settle"] / f["prev"] - 1) * 100 if f["prev"] else None
        k = fx if q["usd"] else 1
        rows.append({"g": q["grp"], "u": _cell(u, "VIOP"), "s": _px(u, s), "e": f["expiry"], "p": _px(u, f["settle"]), "c": chg, "b": duz((f["settle"] / s - 1) * 100 if s else None), "a": U.cell(a, why), "r": U.cell(r, f"Fiyat adımı büyük kalıyor: bir adım bu faizi {tr.fmt(err, 1)} puan oynatır", "mute") if err > 2 and r is not None else r, "x": duz(_bps(r, R.tl(p["n"] / 365)) if p and err <= 2 else None),
                     "v": val, "vx": val / usual if usual else None, "oi": oi, "do": doi / (oi - doi) * 100 if oi - doi > 0 else None, "om": (oi / h[m][1] - 1) * 100 if m and h.get(m, (0, 0))[1] else None,
                     "t": sum((x["oi"] or 0) * x["settle"] * (x["size"] or 0) for x in z) * k, "n": opt.reading(chg, doi) if oi * (q["size"] or 0) else ""})
    rows.sort(key=lambda r: (opt.GROUPS.index(r["g"]), -r["t"]))
    by = {r["g"]: 0.0 for r in rows}
    for r in rows:
        by[r["g"]] += r["t"]

    # ima edilen TL faizi: dolar, gram altın ve BIST 30 vadelilerinden
    lines, val = [], {}
    for u, n, col in (("D_USDTRY", "Dolar/TL vadelisinden", 1), ("D_XAUTRY", "Gram altın vadelisinden", 4), ("D_XU030D", "BIST 30 vadelisinden", 2)):
        s = sp(u)
        p = opt.implied_tl(u, d, s, lambda t, u=u: R.foreign(u, t))
        val[u] = stats.curve(p)(90) if p else None
        lines.append({"n": n, "p": p, "c": col})
    hi = max([x for q in lines for x, _ in q["p"]] or [365])
    lines.append({"n": "TL devlet tahvili", "p": [(n, R.tl(n / 365)) for n in range(20, int(hi) + 1, 10)], "c": 3, "dash": 1, "smooth": 1})

    od, og = oi_hist()
    tot = [sum(x) for x in zip(*og.values())]
    vday: Dict[int, float] = {}
    for h in H.values():
        for q, (v, _) in h.items():
            vday[q] = vday.get(q, 0) + v
    vu = med([vday.get(q) for q in days20])
    xu = opt.futs("D_XU030D", d)
    xc, ux = opt.carry("D_XU030D", xu, sp("D_XU030D")), opt.pick(opt.futs("D_USDTRY", d), 20, 90)
    xp, xr = (xc["x"], xc["a"]) if xc else (None, None)
    cp = _pc("D_XU030D", d)
    iv, ivu = opt.iv_hist("D_XU030D"), opt.iv_hist("D_USDTRYK")
    back = lambda h, n: bars.asof(h[0], h[1], 8)(tr.ymd(tr.to_date(d) - dt.timedelta(days=n)))
    pt = lambda a, b: None if a is None or b is None else a - b
    out: List[Optional[dict]] = [U.tiles([
        ("BIST 30 vadelisi", xu[0]["settle"] if xu else None, "n0", (xu[0]["settle"] / xu[0]["prev"] - 1) * 100 if xu and xu[0]["prev"] else None, "pct", f"En yakın vade, {tr.day(xu[0]['expiry'])}; uzlaşma fiyatı" if xu else "", "XU030 VIOP"),
        ("BIST 30'un faizi", P2(xr), "str", _gore(R.tl(xp["n"] / 365)) if xp else None, "str", f"{tr.day(xp['expiry'])} vadelisi ile endeks arasındaki farkın yıllık bileşiği. Alttaki sayı aynı vadeli devlet tahvilinin getirisi: vadelinin faizi ondan düşükse vadeli, endeksi alıp taşımaya göre ucuz" if xp else "", "XU030 VIOP"),
        ("Dolar/TL vadelisi", ux["settle"] if ux else None, "n2", f"{tr.day(ux['expiry'], False)}" if ux else None, "str", "Üç aya en yakın vadenin uzlaşma fiyatı. Kur tahmini değildir; TL ile dolar faizi arasındaki farkı taşır", "USDTRY VIOP"),
        ("Dolardan TL faizi", P2(val.get("D_USDTRY")), "str", _gore(R.tl(90 / 365)), "str", "Üç aylık dolar vadelisinin ima ettiği TL faizi, yıllık bileşik. Alttaki sayı aynı vadeli devlet tahvilinin getirisi: dolardan okunan ondan yüksekse kur riskinden korunmak pahalı", "USDTRY VIOP"),
        ("Vadeli hacmi", vday.get(d), "big", f"olağanın {tr.fmt(vday.get(d, 0) / vu, 1)} katı" if vu else None, "str", "Opsiyonlar hariç, TL. Olağanı: önceki 20 günün medyanı"),
        ("Açık pozisyon", tot[-1] if tot else None, "n1", "milyar dolar", "str", "Opsiyonlar dahil, sözleşmelerin temsil ettiği tutar; kapanmamış pozisyonların tek yanı"),
        ("BIST 30 satım/alım", cp["r"], "n2", "opsiyonlarda", "str", "Standart satım opsiyonlarındaki açık pozisyon ÷ alım opsiyonlarındaki. 1'in üstü: düşüşe karşı korunma ağır basıyor", "XU030 OMON"),
        ("BIST 30 oynaklığı", P2(iv[1][-1], 1) if iv[1] else None, "str", _ay(pt(iv[1][-1], back(iv, 30))) if iv[1] else None, "str", "Örtük oynaklık: opsiyon fiyatlarının önümüzdeki 30 gün için biçtiği oynaklık, yıllık. Yüksekse piyasa sert hareket bekliyor", "XU030 OMON"),
        ("Dolar/TL oynaklığı", P2(ivu[1][-1], 1) if ivu[1] else None, "str", _ay(pt(ivu[1][-1], back(ivu, 30))) if ivu[1] else None, "str", "Örtük oynaklık: opsiyon fiyatlarının önümüzdeki 30 gün için biçtiği oynaklık, yıllık", "USDTRY OMON")]),
        U.row(xy("Vadeli fiyatların ima ettiği TL faizi", ("Vadeye kalan gün", "n0"), ("Yıllık bileşik, %", "n1"), lines, refs=[[R.tlref, "TLREF"]], h=330,
                 note="Vadeli fiyat, dayanağı bugün alıp vadeye dek taşımanın maliyetidir. Dolardan okunan faiz, ABD faizi eklenerek TL'ye çevrildi. BIST 30'da vadeden önceki temettüler okunan faizi düşürür."),
              U.line("Açık pozisyon, milyar dolar", [U.series(g, *U.thin(od, v), color={"Opsiyon": 5}.get(g) or GRP_COL[g]) for g, v in og.items()], f="n2", h=300, range=0, note="Vade sonlarında düşmesi olağandır: biten sözleşmeler listeden çıkar, yenileri dolar."), w=(1.15, 1))]
    yk, yl, ap = "En yakın vadeli", "Yıllık bileşik", "Açık pozisyon"
    cols = [U.col("u", "Dayanak"), U.col("s", "Spot", "px", nm=True, tip="Dayanağın kendi fiyatı. " + SAAT), U.col("e", "Vade", "date", top=yk, nm=True), U.col("p", "Uzlaşma", "px", top=yk, tip="Borsanın gün sonunda ilan ettiği fiyat; kâr ve zarar bununla hesaplanır"), U.col("c", "Gün", "pct", top=yk, tip="Bir günlük değişim"), U.col("b", "Baz", "pct", top=yk, nm=True, tip="Vadeli ÷ spot − 1"), U.col("a", "Taşıma", "pc", dec=1, top=yl, nm=True, tip="Yıllık bileşik. Payda ve endekste 45 güne en yakın vade ile spotun farkı, vadeden önceki bilinen temettü eklenerek; kur ve madende iki vadenin farkı"),
            U.col("r", "TL faizi", "pc", dec=1, top=yl, nm=True, tip="Vadeli fiyatın ima ettiği yıllık TL faizi. Dövizde yabancı para faizi eklenir; dolarla fiyatlananlarda yoktur"), U.col("x", "Tahvile göre", "bp", top=yl, nm=True, tip="TL faizinin aynı vadeli devlet tahviline göre farkı; 100 bp (baz puan) = 1 puan. Eksi: vadeli, spotu alıp taşımaya göre ucuz"), U.col("v", "TL", "big", top="Hacim"), U.col("vx", "Olağanın", "x", top="Hacim", nm=True, tip="Önceki 20 günün medyanının kaç katı"),
            U.col("oi", "Sözleşme", "int", top=ap, nm=True, tip="Kapanmamış sözleşme sayısı"), U.col("do", "Gün", "pct", top=ap, nm=True, tip="Bir günlük değişim"), U.col("om", "1 ay", "pct", top=ap, nm=True, tip="Bir aylık değişim"), U.col("t", "Tutarı", "big", top=ap, nm=True, tip="Açık pozisyonun temsil ettiği tutar, TL"), U.col("n", "Okunuşu", nm=True, tip=OKU)]
    out.append(U.table("Dayanaklar", cols, rows, group="g", search=True, limit=90, note="Payda düşük çıkan faiz, vadelinin spota göre ucuz kaldığını ya da yaklaşan temettüyü gösterir: vadeli fiyat, ödenecek temettü kadar düşük oluşur."))
    top = sorted((x for x in opt.day(d) if x["typ"] == "F" and x["vol"]), key=lambda x: -(x["val"] or 0))[:60]
    out.append(U.table("En çok işlem gören sözleşmeler", [U.col("k", "Sözleşme"), U.col("u", "Dayanak", nm=True), U.col("e", "Vade", "date", nm=True), U.col("p", "Uzlaşma", "px"), U.col("c", "Gün", "pct", tip="Bir günlük değişim"), U.col("v", "TL", "big", top="Hacim"), U.col("q", "Adet", "int", top="Hacim", nm=True), U.col("oi", "Sözleşme", "int", top=ap, nm=True), U.col("do", "Değişim", "int", top=ap, nm=True, tip="Bir günde, sözleşme"), U.col("n", "Okunuşu", nm=True, tip=OKU)],
                       [_crow(x) for x in top], limit=15, search=False))
    fl = [x for x in opt.day(d) if x["flex"]]
    if fl:
        n = {}
        for x in fl:
            n[x["und"]] = n.get(x["und"], 0) + (x["oi"] or 0)
        big = sorted(n.items(), key=lambda q: -q[1])[:3]
        out.append(U.note(f"Son bültende {len(fl)} esnek sözleşme var; açık pozisyonları {tr.big(sum(n.values()))}. En çok " + ", ".join(f"{opt.und(u)['name']} ({tr.big(q)})" for u, q in big) + ". Kodları TM_ ile başlar; vadeyi ve kullanım fiyatını taraflar belirler. Açık pozisyona katılır, faiz ve oynaklık hesabına girmez.", title="Esnek sözleşmeler."))
    return out


def _crow(x: dict) -> dict:
    chg = (x["settle"] / x["prev"] - 1) * 100 if x["settle"] and x["prev"] else None
    return {"k": U.cell(x["code"], cmd=f"{x['code']} VIOP"), "u": opt.und(x["und"])["name"], "e": x["expiry"], "p": _px(x["und"], x["settle"]), "c": chg, "v": x["val"], "q": x["vol"], "oi": x["oi"], "do": x["oi_chg"], "n": opt.reading(chg, x["oi_chg"])}


def _pc(u: str, d: int, e: int = 0) -> dict:
    """Standart alım ve satım opsiyonlarının açık pozisyonu, hacmi ve oranı. Esnek sözleşmeler tarafların kendi korunmasıdır, orana katılmaz."""
    z = {"C": 0.0, "P": 0.0, "vC": 0.0, "vP": 0.0}
    for x in opt.day(d):
        if x["und"] == u and x["typ"] == "O" and not x["flex"] and (not e or x["expiry"] == e):
            z[x["cp"]] += x["oi"] or 0
            z["v" + x["cp"]] += x["vol"] or 0
    z["r"] = z["P"] / z["C"] if z["C"] else None
    return z


# --- VIOP: dayanak -----------------------------------------------------------------------------------------
def _fut_rows(u: str) -> Dict[int, List[dict]]:
    out: Dict[int, List[dict]] = {}
    for r in mdb.rows("SELECT d,code,expiry,settle,prev,vol,val,oi,oi_chg FROM viop WHERE und=? AND typ='F' ORDER BY d,expiry", u):
        r["n"] = (tr.to_date(r["expiry"]) - tr.to_date(r["d"])).days
        out.setdefault(r["d"], []).append(r)
    return out


def _std(rows: Sequence[dict]) -> List[dict]:
    return [x for x in rows if x["settle"] and not opt.flex(x["code"]) and not opt.adjusted(x["code"])]


def carry_hist(u: str, H: Dict[int, List[dict]], s: Callable[[int], Optional[float]]) -> Tuple[List[int], List[float]]:
    """Yıllık taşımanın geçmişi (opt.carry); tek günlük kapanış uyumsuzluğunu ayıklamak için 5 günlük medyan."""
    ca = mdb.tuples("SELECT d,cash FROM ca WHERE code=? AND cash>0 AND d>?", u, min(H)) if opt.und(u)["spot"].startswith("EQ:") else []
    ds, vs = [], []
    for d, rows in H.items():
        p = opt.carry(u, _std(rows), s(d), lambda e: sum(q or 0 for k, q in ca if d < k <= e))
        if p and p["a"] is not None:
            ds.append(d)
            vs.append(p["a"])
    return ds, [stats.median(vs[max(0, i - 4): i + 1]) for i in range(len(vs))]


def under(c, u: str, ds: List[int]):
    d, q = ds[-1], opt.und(u)
    c.src(SRC, d, "eod")
    H = _fut_rows(u)
    sp = opt.spot_at(u, min(H) - 100)
    R, s = Rates(d), sp(d)
    fs = _std(H.get(d, []))
    live = [x for x in fs if x["n"] > 0] or fs
    if not live:
        raise NoData(f"{q['name']} üzerine işlem gören standart sözleşme yok", "Bütün dayanaklar için yalnız `VIOP` yaz.")
    f, ca, size, two = live[0], opt.carry(u, live, s, lambda e: divs(u, d, e)), q["size"] or 0, q["grp"] in opt.PAIR
    fx = opt.spot_at("D_USDTRY", ago(days=60))(d) or 0
    k = fx if q["usd"] else 1
    p, a = (ca["x"], ca["a"]) if ca else (None, None)
    div = divs(u, d, p["expiry"]) if p else 0
    tl = R.implied_tl(u, a, ca["n"] / 365) if ca else None
    fair = R.fair(u, ca["n"] / 365) if ca else None
    tot = {x: sum(r["oi"] or 0 for r in rs) for x, rs in H.items()}
    vols = {x: sum(r["val"] or 0 for r in rs) for x, rs in H.items()}
    doi = sum(r["oi_chg"] or 0 for r in H[d])
    usual = med([vols.get(x, 0) for x in ds[-21:-1]])
    amount = sum((x["oi"] or 0) * x["settle"] * (opt.size(u, x["code"]) or 0) for x in H[d] if x["settle"]) * k
    spv = None
    if q["spot"].startswith("EQ:"):
        spv = med([v for v in bars.hist(q["spot"], ago(days=40), adj="none", fresh=False)["val"][-20:]])
    ou = opt.OPT_OF.get(u, u)
    pc = _pc(ou, d)
    chg = (f["settle"] / f["prev"] - 1) * 100 if f["prev"] else None
    lot, pf = f["settle"] * size * k, _pf(u, f["settle"])
    tiles = [("En yakın vadeli", f["settle"], pf, chg, "pct", f"{f['code']}, {tr.day(f['expiry'])}; uzlaşma fiyatı", f"{f['code']} VIOP"), ("Spot", s, pf, "seans sonunda" if two else tr.day(d, False), "str", SAAT if two else "Aynı günün kapanışı", f"{c.code} DES"),
             ("Baz", tr.pct((f["settle"] / s - 1) * 100, 2, True) if s else None, "str", f"{f['n']} gün kaldı", "str", "En yakın vadeli ÷ spot − 1"),
             ("Yıllık taşıma", P2(a, 1), "str", _gore(fair, "gereken"), "str", ((f"{tr.day(ca['y']['expiry'])} ile {tr.day(p['expiry'])} vadelerinin farkı, yıllık bileşik" if ca["y"] else f"{tr.day(p['expiry'])} vadelisinin spota göre farkı, yıllık bileşik") + (f"; vadeden önceki {tr.fmt(div, 2)} TL temettü eklendi" if div else "") + f". Alttaki sayı, {_gereken(u)} gerektirdiği taşıma: taşıma ondan düşükse vadeli ucuz, yüksekse pahalı") if p else "Vadesine 20 günden çok kalan sözleşme son bültende işlem görmedi")]
    if tl is not None and q["grp"] == "Döviz":
        tiles.append(("TL faizi", P2(tl, 1), "str", _gore(R.tl(ca["n"] / 365)), "str", "Vadeli kurun ima ettiği TL faizi, yıllık bileşik; yabancı para faizi eklenmiştir. Alttaki sayı aynı vadeli devlet tahvilinin getirisi"))
    tiles += [("Açık pozisyon", tot[d], "int", doi / (tot[d] - doi) * 100 if tot[d] - doi > 0 else None, "pct", "Kapanmamış sözleşme sayısı, bütün vadeler. Alttaki sayı bir günlük değişim"),
              ("Tutarı", amount, "big", f"{tr.fmt(amount / spv, 1)} günlük hacim" if spv else "TL", "str", "Açık pozisyonun temsil ettiği tutar, TL. Alttaki sayı, payın son 20 günlük medyan işlem hacminin kaç katı olduğu" if spv else "Açık pozisyonun temsil ettiği tutar, TL"),
              ("Hacim", vols.get(d), "big", f"olağanın {tr.fmt(vols.get(d, 0) / usual, 1)} katı" if usual else None, "str", "TL. Olağanı: önceki 20 günün medyanı"),
              ("Bir sözleşme", lot, "big", f"%1 = {tr.big(lot / 100)} TL", "str", f"{tr.fmt(size, 0 if size >= 1 else 1)} birim dayanak × uzlaşma fiyatı{' × dolar kuru' if q['usd'] else ''}, TL. Pozisyon açmak için yatırılacak teminat bundan azdır; tutarını Takasbank belirler, burada yoktur") if size else None,
              ("Satım/alım", pc["r"], "n2", "opsiyonlarda", "str", "Standart satım opsiyonlarındaki açık pozisyon ÷ alım opsiyonlarındaki; esnek sözleşmeler hariç", f"{c.code} OMON") if pc["C"] else None]
    out: List[Optional[dict]] = [U.tiles(tiles)]

    # vade yapısı
    lines, best = [], fs[-1]["n"]
    ger = ("Faiz farkının" if q["grp"] == "Döviz" else _gereken(u)) + " gerektirdiği"
    for n, nm, col in ((0, tr.day(d), 1), (7, "1 hafta önce", 3), (30, "1 ay önce", 4)):
        x = opt.day_before(d, n) if n else d
        r = _std(H.get(x, [])) if x else []
        if r:
            lines.append({"n": nm, "p": ([(0, sp(x))] if sp(x) else []) + [(z["n"], z["settle"]) for z in r if z["n"] > 0], "c": col, "dash": 1 if n else 0})
    if s and fair is not None:
        lines.append({"n": ger, "p": [(t, s * (1 + R.fair(u, t / 365) / 100) ** (t / 365)) for t in range(5, best + 1, max(1, best // 40))], "c": 2, "smooth": 1})
    rate = [(x["n"], opt.ann(x["settle"] + divs(u, d, x["expiry"]), s, x["n"])) for x in live if x["n"] >= 10 and x["vol"]] if s else []
    # iki vade arasındaki fark spot kapanışından etkilenmez
    fwd = [((x["n"] + y["n"]) / 2, opt.ann(y["settle"] + divs(u, x["expiry"], y["expiry"]), x["settle"], y["n"] - x["n"])) for x, y in zip(live, live[1:]) if min(x["vol"] or 0, y["vol"] or 0) >= 50]
    rl = [{"n": "Spota göre", "p": rate, "c": 1}, {"n": "Bir önceki vadeye göre", "p": fwd, "c": 5, "dash": 1}]
    if fair is not None and rate:
        rl.append({"n": ger, "p": [(t, R.fair(u, t / 365)) for t in range(5, best + 1, max(1, best // 40))], "c": 2, "smooth": 1})
    ref = [[R.tlref, "TLREF"]] if not q["usd"] and q["grp"] != "Döviz" else []
    why = {"Döviz": "Kurun taşıması iki paranın faiz farkıdır; tahmin değildir.", "Maden": "Dolarla fiyatlanan madende taşıma ABD faizine, gramda TL faizine yaklaşır.", "Pay": "Payda taşıma TL faizine yaklaşır; vadeden önceki temettü vadeli fiyatı düşürür, sözleşmede düzeltme yapılmaz.", "Endeks": "Endekste taşıma TL faizinden, vadeye dek ödenecek temettüler kadar düşük olur."}.get(q["grp"], "")
    out.append(U.row(xy("Vade yapısı", ("Vadeye kalan gün", "n0"), ("Fiyat", pf), lines, h=290, x0=0, note=("Sıfırıncı gün spot fiyattır" + (", en yakın vadeden taşıma kadar geriye hesaplanmıştır." if two else ".")) if s else None),
                     xy("Yıllık taşıma", ("Vadeye kalan gün", "n0"), ("Yıllık bileşik, %", "n1"), rl, h=290, refs=ref, note=why) if rate else None))
    # geçmiş
    hd = [x for x in H if tot.get(x) is not None]
    near = {x: next((z["settle"] for z in _std(H[x]) if z["n"] > 0), None) for x in hd}
    cd, cv = carry_hist(u, H, sp)
    mark = sorted({z["expiry"] for x in hd for z in _std(H[x]) if z["n"] <= 0})
    out.append(U.row([U.line("Fiyat", [U.series("En yakın vadeli", hd, [near[x] for x in hd], color=1), U.series("Spot", hd, [sp(x) for x in hd], color=2, dash=1)], f=pf, h=190, range=0, olc="yuzde"),
                                              U.line("Açık pozisyon, bin sözleşme", [U.series("Bütün vadeler", hd, [tot[x] / 1e3 for x in hd], kind="area", color=3)], f="n1", h=150, range=0, zero=True)],
                     [U.line("Yıllık taşımanın seyri, %", [U.series("Taşıma, 45 gün dolayı", cd, cv, color=1)] + ([_tlref_series(cd)] if not q["usd"] and q["grp"] != "Döviz" else []), f="n1", h=190, range=0, note="Beş günlük medyan." + (" Sert düşüşlerde çökmesi, korunmak için vadeli satanların çoğaldığını gösterir." if q["grp"] in ("Endeks", "Pay") else "")) if len(cd) > 5 else None,
                                              U.line("Günlük hacim, milyar TL", [U.series("Bütün vadeler", hd, [vols[x] / 1e9 for x in hd], kind="hist", color=1)], f="n2", h=150, range=0)]))
    rows = []
    for x in H[d]:
        if opt.flex(x["code"]) and (x["n"] <= 0 or not x["oi"] and not x["vol"]):
            continue
        z = _crow(dict(x, und=u))
        an = opt.ann(x["settle"] + divs(u, d, x["expiry"]), s, x["n"]) if s and x["settle"] and x["n"] >= 10 and x["vol"] else None
        why = "Vadeye 10 günden az kaldı; küçük fiyat farkı yıllığa çevrilince anlamını yitirir" if x["n"] < 10 else "Son bültende işlem görmedi; uzlaşma fiyatı eski olabilir"
        z.update(d=x["n"], b=duz((x["settle"] / s - 1) * 100 if s and x["settle"] else None), a=an if an is not None else U.cell(None, why))
        rows.append(z)
    out.append(U.table("Sözleşmeler", [U.col("k", "Sözleşme"), U.col("e", "Vade", "date", nm=True), U.col("d", "Kalan", "days", nm=True), U.col("p", "Uzlaşma", "px"), U.col("c", "Gün", "pct", tip="Bir günlük değişim"), U.col("b", "Baz", "pct", nm=True, tip="Vadeli ÷ spot − 1"), U.col("a", "Taşıma", "pc", dec=1, tip="Bazın yıllık bileşiği"), U.col("v", "TL", "big", top="Hacim", nm=True), U.col("q", "Adet", "int", top="Hacim", nm=True), U.col("oi", "Sözleşme", "int", top="Açık pozisyon", nm=True), U.col("do", "Değişim", "int", top="Açık pozisyon", nm=True, tip="Bir günde, sözleşme"), U.col("n", "Okunuşu", nm=True, tip=OKU)], rows, search=False, nosort=False, limit=24))
    last = []
    for i in range(len(hd) - 1, max(0, len(hd) - 61), -1):
        x, y = hd[i], hd[i - 1]
        z = next((r for r in _std(H[x]) if r["n"] > 0), None)
        cg = (z["settle"] / z["prev"] - 1) * 100 if z and z["prev"] else None
        dq = sum(r["oi_chg"] or 0 for r in H[x])
        last.append({"d": x, "p": _px(u, near[x]), "c": cg, "s": _px(u, sp(x)), "b": duz((near[x] / sp(x) - 1) * 100 if near[x] and sp(x) else None), "oi": tot[x], "do": tot[x] - tot[y], "v": vols[x], "n": opt.reading(cg, dq)})
    out.append(U.table("Günler", [U.col("d", "Tarih", "date"), U.col("p", "Uzlaşma", "px", top="En yakın vadeli"), U.col("c", "Gün", "pct", top="En yakın vadeli", tip="Bir günlük değişim"), U.col("s", "Spot", "px", nm=True), U.col("b", "Baz", "pct", nm=True, tip="Vadeli ÷ spot − 1"), U.col("oi", "Sözleşme", "int", top="Açık pozisyon"), U.col("do", "Değişim", "int", top="Açık pozisyon", nm=True, tip="Bir günde; biten vadenin silinmesi dahil"), U.col("v", "Hacim", "big", nm=True, tip="TL"), U.col("n", "Okunuşu", nm=True, tip=OKU)], last, nosort=True, search=False, limit=10))
    if u == "D_USDTRY" and opt.futs("USDTRYP", d):
        out.append(U.note("Fiziki teslimli dolar sözleşmeleri de var (kodları F_P_USDTRY ile başlar); " + ("son bültende işlem görmedi." if not sum(x["vol"] or 0 for x in opt.futs("USDTRYP", d)) else "tablolara katılmadı."), title="Fiziki teslim."))
    return out


def _tlref_series(ds: Sequence[int]) -> dict:
    a, v = opt.tlref()
    f = bars.asof(a, [((1 + x / 36500) ** 365 - 1) * 100 for x in v], 12)
    return U.series("TLREF, bileşik", list(ds), [f(x) for x in ds], color=4, dash=1)


# --- sözleşme sayfası ----------------------------------------------------------------------------------------
def _sgn(v: Optional[float]) -> Optional[str]:
    return None if v is None else "bir günde " + tr.fmt(v, 0, True)


def _kind(cls: str) -> str:
    return "fiziki teslim" if re.search(r"_(FPD|ECP|EPP)$", cls or "") else "nakit"


def contract(c, code: str):
    r = opt.contract(code)
    if not r:
        raise NoData(f"{code} bülten arşivinde yok", "Kodu `VIOP` ya da `OMON` ekranındaki tablolardan seçebilirsin.")
    if not c.r:
        name = f"{opt.und(r['und'])['name']} {'vadeli' if r['typ'] == 'F' else 'alım' if r['cp'] == 'C' else 'satım'} {tr.day(r['expiry'])}" + (f" {tr.fmt(r['strike'], 2)}" if r["typ"] == "O" else "")
        c.r = inst.ensure("FUT" if r["typ"] == "F" else "OPT", code, name, ccy="USD" if opt.und(r["und"])["usd"] else "TRY", grp=r["cls"], last_d=r["expiry"], active=r["expiry"] >= opt.days()[-1], meta={"und": r["und"]})
        c.sym, c.code = c.r["sym"], c.r["code"]
    c.src(SRC, r["d"], "eod")
    if r["d"] < opt.days()[-1]:
        c.warn(f"Bu sözleşme {tr.day(r['d'])} bülteninden beri listede yok" + ("; vadesi doldu." if r["expiry"] < opt.days()[-1] else "."))
    return future(c, r) if r["typ"] == "F" else option(c, r)


def _hist(code: str) -> List[dict]:
    return mdb.rows("SELECT d,settle,prev,h,l,vol,val,oi,oi_chg,trades FROM viop WHERE code=? ORDER BY d", code)


def _spot_code(u: str) -> str:
    s = opt.und(u)["spot"]
    return s.split(":", 1)[-1] if s else ""


def future(c, r: dict):
    u, q, d = r["und"], opt.und(r["und"]), r["d"]
    h = _hist(r["code"])
    sp = opt.spot_at(u, h[0]["d"] - 100)
    s, R = sp(d), Rates(d)
    fx = opt.spot_at("D_USDTRY", tr.ymd(tr.to_date(d) - dt.timedelta(days=20)))(d) or 0
    k = fx if q["usd"] else 1
    div = divs(u, d, r["expiry"])
    a = opt.ann(r["settle"] + div, s, r["n"]) if s and r["settle"] and r["n"] >= 10 and r["vol"] else None
    fair = R.fair(u, r["n"] / 365) if r["n"] > 0 else None
    chg = (r["settle"] / r["prev"] - 1) * 100 if r["settle"] and r["prev"] else None
    lot = r["settle"] * r["size"] * k if r["settle"] and r["size"] else None
    k0, pf = _spot_code(u), _pf(u, r["settle"])
    out = [U.tiles([("Uzlaşma", r["settle"], pf, chg, "pct", tr.day(d)), ("Vadeye kalan", r["n"], "days", tr.day(r["expiry"]), "str"), ("Spot", s, pf, _uzak((r["settle"] / s - 1) * 100 if s and r["settle"] else None, "baz"), "str", "Dayanağın kendi fiyatı. Baz: uzlaşma ÷ spot − 1" + (". " + SAAT if q["grp"] in opt.PAIR else ""), f"{k0} DES" if k0 else None),
                    ("Yıllık taşıma", P2(a, 1), "str", _gore(fair, "gereken") if a is not None else "vadeye az kaldı" if r["n"] < 10 else "işlem görmedi" if not r["vol"] else None, "str", f"Spota göre farkın yıllık bileşiği. Alttaki sayı, {_gereken(u)} gerektirdiği taşıma. Vadeye 10 günden az kalınca hesaplanmaz: küçük fiyat farkı yıllığa çevrilince anlamını yitirir" + (f". Vadeden önceki {tr.fmt(div, 2)} TL temettü eklendi" if div else "")),
                    ("Açık pozisyon", r["oi"], "int", _sgn(r["oi_chg"]), "str", "Sözleşme; alttaki sayı günlük değişim"), ("Hacim", r["val"], "big", f"{tr.fmt(r['vol'] or 0, 0)} adet", "str", "TL"),
                    ("Bir sözleşme", lot, "big", f"%1 = {tr.big(lot / 100)} TL" if lot else None, "str", "Temsil ettiği tutar, TL")])]
    d_ = [x["d"] for x in h]
    st = [x["settle"] or None for x in h]
    ok = [x for x in st if x]
    out.append(U.row([U.line("Uzlaşma ve spot", [U.series("Uzlaşma", d_, st, color=1), U.series("Spot", d_, [sp(x) for x in d_], color=2, dash=1)], f=pf, h=210, range=0),
                                              U.line("Açık pozisyon", [U.series("Sözleşme", d_, [x["oi"] for x in h], kind="area", color=3)], f="int", h=140, range=0, zero=True)],
                     U.kv("Künye", [("Dayanak", q["name"], "str", "", "", f"{k0} VIOP" if k0 and opt.und_of(q["spot"]) else None), ("Kod", r["code"], "str"), ("Son işlem", r["c"] or None, pf, "Günün son işlem fiyatı; başlıkta bu yazar. Günlük kâr ve zarar uzlaşma fiyatıyla hesaplanır"), ("Vade", r["expiry"], "date"), ("Uzlaşma şekli", _kind(r["cls"]), "str"),
                                    ("Büyüklük", r["size"], "n0" if r["size"] >= 1 else "n1", "Bir sözleşmenin temsil ettiği dayanak birimi") if r["size"] else None, ("Fiyat birimi", "dolar; kâr ve zarar TL" if q["usd"] else "TL", "str"), ("İlk görülen gün", h[0]["d"], "date"),
                                    ("En yüksek uzlaşma", max(ok) if ok else None, pf), ("En düşük uzlaşma", min(ok) if ok else None, pf), ("Ömür boyu değişim", (ok[-1] / ok[0] - 1) * 100 if len(ok) > 1 else None, "pct"), ("Sınıf", r["cls"], "str"),
                                    ("Uyarlanmış", "evet", "str", "Sermaye artırımı sonrası büyüklüğü değişti") if opt.adjusted(r["code"]) else None], cols=1), w=(1.9, 1)))
    sib = [_crow(x) for x in opt.futs(u, d, True)]
    for x in sib:
        x["_s"] = "hl" if x["k"]["v"] == r["code"] else None
    out.append(U.row(U.table("Aynı dayanağın vadeleri", [U.col("k", "Sözleşme"), U.col("e", "Vade", "date", nm=True), U.col("p", "Uzlaşma", "px"), U.col("c", "Gün", "pct", tip="Bir günlük değişim"), U.col("oi", "Açık pozisyon", "int", nm=True), U.col("v", "Hacim", "big", tip="TL")], sib, search=False, limit=18),
                     U.table("Günler", [U.col("d", "Tarih", "date"), U.col("p", "Uzlaşma", "px"), U.col("c", "Gün", "pct", tip="Bir günlük değişim"), U.col("oi", "Sözleşme", "int", top="Açık pozisyon"), U.col("do", "Değişim", "int", top="Açık pozisyon", nm=True, tip="Bir günde, sözleşme"), U.col("n", "Okunuşu", nm=True, tip=OKU)],
                             [{"d": x["d"], "p": _px(u, x["settle"]), "c": g, "oi": x["oi"], "do": x["oi_chg"], "n": opt.reading(g, x["oi_chg"])} for x in reversed(h) for g in [(x["settle"] / x["prev"] - 1) * 100 if x["settle"] and x["prev"] else None]], nosort=True, search=False, limit=12)))
    return out


def option(c, r: dict):
    u, q, d = r["und"], opt.und(r["und"]), r["d"]
    k, size = q["scale"], r["size"] or 0
    K, w, pf = r["strike"] / k, 1 if r["cp"] == "C" else -1, "n4" if k > 1 else "n2"
    sp = opt.spot_at(u, ago(days=560))
    h = opt.track(r, sp)
    x, s, k0 = h[-1], sp(d), _spot_code(u)
    px, f = x["px"], x["F"]
    chg = (r["settle"] / r["prev"] - 1) * 100 if r["settle"] and r["prev"] else None
    prem = px * size if px else None
    core = max(0.0, w * (s - K)) if s else None
    be = K + w * px if px else None
    side = "Alım" if w > 0 else "Satım"
    win = stats.black(r["cp"], f, be, x["n"] / 365, x["iv"], 0.0, fut=True)["itm"] if x["iv"] and be and be > 0 else None
    iv = [(z["d"], z["iv"] * 100) for z in h if z["iv"]]
    tiles = [("Uzlaşma", r["settle"], "px", chg, "pct", f"{tr.day(d)} bülteni" + (f"; {tr.fmt(k, 0)} birim dayanak için, TL" if k > 1 else "")), ("Bir sözleşme", prem, "big", "TL prim", "str", f"Bir sözleşme {tr.fmt(size, 0)} birim dayanağı temsil eder"),
             ("Dayanak", s, "px", _uzak((s / K - 1) * 100 if s else None, "kullanıma"), "str", "Dayanağın son fiyatı. Alttaki sayı kullanım fiyatına uzaklığı", f"{k0} DES" if k0 else None), ("Vadeye kalan", r["n"], "days", tr.day(r["expiry"]), "str"),
             ("Örtük oynaklık", P2(iv[-1][1], 1) if iv and iv[-1][0] == d else None, "str", iv[-1][1] - iv[-2][1] if len(iv) > 1 and iv[-1][0] == d else None, "pp", "Opsiyon fiyatının dayanağa biçtiği yıllık oynaklık; alttaki sayı bir günlük değişim. Boşsa fiyat, alınıp hemen kullanılacak değerin altında ya da vade dolmuş"),
             ("Delta", x["delta"], "n2", "dayanak 1 oynarsa", "str", "Dayanak 1 birim artınca opsiyon fiyatı yaklaşık bu kadar değişir"), ("Zaman kaybı", x["theta"] * size if x["theta"] is not None else None, "n2", "TL/gün, sözleşme", "str", "Teta: başka hiçbir şey değişmezse bir takvim gününde eriyen değer"),
             ("Başabaş", be, "px", _uzak((be / s - 1) * 100 if be and s else None, "spota"), "str", "Alan kişinin vade sonunda ne kazanıp ne kaybettiği dayanak fiyatı. Alttaki sayı son fiyata uzaklığı"), ("Kâr olasılığı", P2(win * 100, 0) if win is not None else None, "str", "alan için", "str", "Vade sonunda dayanağın başabaşı aşma olasılığı; fiyatın ima ettiği oynaklıkla, primin faizi hariç. Tahmin değildir"),
             ("Açık pozisyon", r["oi"], "int", _sgn(r["oi_chg"]), "str", "Sözleşme; alttaki sayı günlük değişim")]
    out: List[Optional[dict]] = [U.tiles(tiles)]
    ds = [z["d"] for z in h]
    rd, rv = opt.rv_hist(q["spot"], ds[0] - 10000) if q["spot"] else ([], [])
    rf_ = bars.asof(rd, rv, 6) if rd else (lambda _: None)
    out.append(U.row([U.line("Fiyat, bir birim dayanak için" if k > 1 else "Fiyat", [U.series("Uzlaşma", ds, [z["px"] for z in h], color=1), U.series("Hemen kullanım değeri", ds, [max(0.0, w * (sp(z) - K)) if sp(z) else None for z in ds], color=2, dash=1)], f=pf, h=190, range=0),
                                              U.line("Dayanak ve kullanım fiyatı", [U.series("Spot", ds, [sp(z) for z in ds], color=1)], f="px", h=150, range=0, refs=[(K, "kullanım")])],
                     [U.line("Oynaklık, %", [U.series("Bu opsiyonun ima ettiği", [a for a, _ in iv], [b for _, b in iv], color=1), U.series("Gerçekleşen, 20 gün", ds, [rf_(z) for z in ds], color=2, dash=1)], f="n1", h=190, range=0) if iv else None,
                                              U.line("Açık pozisyon", [U.series("Sözleşme", ds, [z["oi"] for z in h], kind="area", color=3)], f="int", h=150, range=0, zero=True)]))
    leg = f"{r['cp']}{K:g}@{r['expiry']}"
    out.append(U.row(U.kv("Künye", [("Tür", f"{side} opsiyonu, Avrupa tipi", "str", "Yalnız vade sonunda kullanılır"), ("Dayanak", q["name"], "str", "", "", f"{k0} OMON" if k0 else None), ("Kod", r["code"], "str"), ("Son işlem", r["c"] or None, "px", "Günün son işlem fiyatı; başlıkta bu yazar. Günlük kâr ve zarar uzlaşma fiyatıyla hesaplanır"), ("Kullanım fiyatı", K, "px"), ("Vade", r["expiry"], "date"), ("Uzlaşma şekli", _kind(r["cls"]), "str"), ("Büyüklük", size, "n0", "Bir sözleşmenin temsil ettiği dayanak birimi"),
                                      ("Vadeli fiyat", f, "px", "Aynı vadeli alım ve satım opsiyonlarının farkındaki, dayanağın vade sonu fiyatı"), ("Hemen kullanım değeri", core, pf), ("Zaman değeri", px - core if px and core is not None else None, pf, "Fiyatın, hemen kullanılsa elde edilecek değeri aşan kısmı"),
                                      ("Gama, %1 için", x["gamma"] * s * 0.01 if x["gamma"] is not None and s else None, "n4", "Dayanak %1 oynayınca deltanın değişimi"), ("Vega, 1 puan", x["vega"] * size if x["vega"] is not None else None, "n2", "Oynaklık 1 puan artarsa bir sözleşmenin değeri kaç TL artar"), ("Değerli bitme olasılığı", P2(x["itm"] * 100, 0) if x["itm"] is not None else None, "str", "Vade sonunda kullanım değeri kalma olasılığı; prim hesaba katılmaz"), ("Esnek sözleşme", "evet", "str", "Vadesini ve kullanım fiyatını taraflar belirlemiş") if r["flex"] else None,
                                      ("Kazanç grafiği", "OMON", "str", "Bu opsiyonla başlayan kurucu", "", f"{k0} OMON vade={r['expiry']} bacak={leg}") if k0 and r["n"] > 0 and not r["flex"] else None], cols=2),
                     U.table("Günler", [U.col("d", "Tarih", "date"), U.col("p", "Uzlaşma", "px"), U.col("c", "Gün", "pct", tip="Bir günlük değişim"), U.col("i", "Oynaklık", "pc", tip="Örtük oynaklık, yıllık"), U.col("g", "Delta", "n2", nm=True, tip="Dayanak 1 birim artınca opsiyon fiyatının yaklaşık değişimi"), U.col("v", "Adet", "int", nm=True, tip="O gün işlem gören sözleşme"), U.col("oi", "Sözleşme", "int", top="Açık pozisyon", nm=True), U.col("do", "Değişim", "int", top="Açık pozisyon", nm=True, tip="Bir günde, sözleşme")],
                             [{"d": z["d"], "p": z["settle"], "c": (z["settle"] / z["prev"] - 1) * 100 if z["settle"] and z["prev"] else None, "i": z["iv"] * 100 if z["iv"] else None, "g": z["delta"], "v": z["vol"], "oi": z["oi"], "do": z["oi_chg"]} for z in reversed(h)], nosort=True, search=False, limit=12)))
    if not r["vol"]:
        out.append(U.note("Bu sözleşme son bültende işlem görmedi. İşlem olmayan günde uzlaşma fiyatını borsa kuramsal olarak hesaplar; ekrandaki oynaklık o varsayımı gösterir.", title="Fiyat işlemden gelmiyor."))
    return out


@detail("FUT", "OPT")
def _des(c):
    return contract(c, c.code)


# --- OMON ----------------------------------------------------------------------------------------------------
@fn("OMON", "Opsiyon", "Vadeli", opt=("EQ", "IDX", "FX", "CMD", "FUT", "OPT"), alias=("OPSIYON", "OPSIYONLAR"), topics=("eod",), refresh=300, ex="THYAO OMON",
    desc="Opsiyon zinciri, örtük oynaklık gülümsemesi ve geçmişi, alım/satım oranı, azami sızı ve kazanç grafiği kurucusu")
def omon(c):
    """Örtük oynaklık, uzlaşma fiyatından Black-76 ile çözülür. Dayanağın vadeli fiyatı aynı kullanım fiyatlı alım ve satım opsiyonlarının farkından bulunur; TL verim eğrisiyle iskonto edilir.
    O gün işlem görmeyen sözleşmenin uzlaşma fiyatını borsa kuramsal hesaplar; oradaki oynaklık piyasanın değil borsanın varsayımıdır. Gülümsemede işlem görenler dolu noktayla gösterilir."""
    ds = _days()
    d = ds[-1]
    if c.r and c.r["kind"] == "OPT":
        return contract(c, c.code)
    if not c.r and c.args and re.match(r"^(TM_)?O_", tr.upper(c.args[0])):
        return contract(c, tr.upper(c.args[0]))
    us = opt.option_unds(d)
    if c.r:
        u = (c.r["meta"] or {}).get("und") if c.r["kind"] == "FUT" else opt.und_of(c.sym)
        u = opt.OPT_OF.get(u, u)
        if u not in us:
            raise NoData(f"{c.code} üzerine opsiyon yok", ("Endekste yalnız BIST 30 üzerine var: `XU030 OMON`." if c.r["kind"] == "IDX" else "Opsiyonu olan dayanaklar için yalnız `OMON` yaz.") + (f" Vadelisi için `{c.code} VIOP`." if c.r["kind"] != "IDX" and opt.futs(u or "", d) else ""))
    else:
        if c.args:
            c.warn(f"“{' '.join(c.args)}” üzerine opsiyon bulunamadı; BIST 30 açıldı.")
        u = "D_XU030D"
        c.sub = "BIST 30"
    q = opt.und(u)
    c.src(SRC, d, "eod")
    cs = [x for x in opt.chains(u, d) if x["n"] > 0 and x["F"]]
    if not cs:
        raise NoData(f"{q['name']} üzerine vadesi dolmamış opsiyon yok")
    oi = lambda x, s=None: sum(z["oi"] or 0 for v in x["ks"].values() for y, z in v.items() if s in (None, y))
    pick = max([x for x in cs if x["n"] >= 5] or cs, key=oi)
    e = int(c.opt("vade", "Vade", [(str(x["e"]), f"{tr.day(x['e'])} · {x['n']} gün") for x in cs], str(pick["e"])))
    x = next(z for z in cs if z["e"] == e)
    sp = opt.spot_at(u, ago(days=400))
    s, k0 = sp(d), _spot_code(u)
    hd, hv = opt.iv_hist(u)
    at = bars.asof(hd, hv, 8)
    back = lambda n: at(tr.ymd(tr.to_date(d) - dt.timedelta(days=n)))
    now = hv[-1] if hd and hd[-1] == d else None
    pt = lambda a, b: None if a is None or b is None else a - b
    rd, rv = opt.rv_hist(q["spot"], ago(days=460))
    real = rv[-1] if rv else None
    atm = x["atm"] * 100 if x["atm"] else None
    move = (math.exp(x["atm"] * math.sqrt(x["t"])) - 1) * 100 if x["atm"] else None
    pain = opt.max_pain([dict(z, strike=K) for K, v in x["ks"].items() for z in v.values()])
    cc, pp = oi(x, "C"), oi(x, "P")
    rank = stats.rank_pct(now, hv) if now is not None and len(hv) > 60 else None
    out: List[Optional[dict]] = [U.tiles([
        ("Dayanak", s, "px", f"vadelisi {tr.fmt(x['F'], 2)}", "str", f"Aynı günün kapanışı. Vadeli: alım ve satım opsiyonlarının farkındaki {tr.day(e)} fiyatı", f"{k0} DES"),
        ("Oynaklık, bu vade", P2(atm, 1), "str", f"{x['n']} gün", "str", "Örtük oynaklık: kullanım fiyatı dayanağa yakın opsiyonların, vadeye dek dayanağa biçtiği yıllık oynaklık. Yüksekse piyasa sert hareket bekliyor, opsiyon pahalı"),
        ("Oynaklık, 30 gün", P2(now, 1), "str", _ay(pt(now, back(30))), "str", "Vadeler arasından 30 güne indirgenmiş örtük oynaklık; günler arasında bu kıyaslanır"),
        ("Yıl içindeki yeri", rank, "n0", "yüzdelik sıra", "str", f"30 günlük örtük oynaklığın son {len(hv)} gün içindeki yeri: 0 en düşük, 100 en yüksek. Yüksekse opsiyonlar pahalı"),
        ("Gerçekleşen, 20 gün", P2(real, 1), "str", f"örtükten {tr.fmt(abs(now - real), 1)} puan {'az' if real < now else 'çok'}" if now is not None and real is not None else None, "str", "Dayanağın son 20 gündeki gerçek oynaklığı, yıllık. Örtükten azsa opsiyon satan, geçmiş oynaklığa göre fazlasını alıyor"),
        ("Beklenen oynama", f"±%{tr.fmt(move, 1)}" if move else None, "str", f"{tr.day(e, False)} gününe dek", "str", "Fiyatların biçtiği bir standart sapma: kabaca üçte iki olasılıkla bu aralıkta kalır"),
        ("Satım/alım", pp / cc if cc else None, "n2", "bu vadede", "str", "Satım opsiyonlarındaki açık pozisyon ÷ alım opsiyonlarındaki"),
        ("Azami sızı", pain, "px", _uzak((pain / s - 1) * 100 if pain and s else None, "spota"), "str", "Vade sonunda opsiyon alanlara ödenecek toplamı en küçük yapan fiyat. Alttaki sayı spota uzaklığı. Bir çekim gücü olduğu kanıtlı değildir")])]
    out.append(U.custom("opsiyon", _panel(c, u, cs, e, s)))
    out.append(U.row(_smile_chart(u, d, cs, e), U.line("Örtük ve gerçekleşen oynaklık, %", [U.series("Örtük, 30 gün", hd, hv, color=1), U.series("Gerçekleşen, 20 gün", *_cut(rd, rv, hd[0] if hd else 0), color=2)], f="n1", h=290, range=0, note="Örtük olan gerçekleşenin üstündeyse opsiyonlar, dayanağın son hareketine göre pahalıdır. Örtük çizginin düz gittiği dönemlerde opsiyonlar az işlem görmüş, borsanın varsayımı değişmemiştir.")))
    ks = sorted(K for K, v in x["ks"].items() if any(z["oi"] for z in v.values()))
    if len(ks) > 34 and s:
        ks = sorted(sorted(ks, key=lambda K: abs(K / s - 1))[:34])
    get = lambda K, t: (x["ks"][K].get(t) or {}).get("oi") or 0
    dec = 0 if all(float(K).is_integer() for K in ks) else 2
    out.append(U.row(U.bars(f"Açık pozisyon, kullanım fiyatına göre, {tr.day(e)}", [tr.fmt(K, dec) for K in ks], [{"name": "Alım", "v": [get(K, "C") for K in ks], "color": 1}, {"name": "Satım", "v": [get(K, "P") for K in ks], "color": 2}], f="int", h=270, note="Yığılmanın olduğu fiyatlar, vade sonuna yaklaşırken izlenir.") if ks else None, _terms(cs, s, oi), w=(1, 1.25)))
    out += [_all(us, d), _flex(u, d, cs, s), U.note(U.doc(omon), title="Hesap nasıl yapılıyor?")]
    return out


def _cut(ds: Sequence[int], vs: Sequence, a: int) -> Tuple[list, list]:
    p = [(d, v) for d, v in zip(ds, vs) if d >= a]
    return [x[0] for x in p], [x[1] for x in p]


def _g(v: Optional[float], n: int = 5) -> Optional[float]:
    return None if v is None else float(f"{v:.{n}g}")


def _panel(c, u: str, cs: List[dict], e: int, s: Optional[float]) -> dict:
    """opsiyon.js verisi. Satır: [kullanım, alım, satım]; taraf: [kod, fiyat, değişim %, oynaklık, delta, gama, teta, vega, olasılık, adet, açık pozisyon, değişimi]. Fiyatlar bir birim dayanak için."""
    q = opt.und(u)
    k = q["scale"]
    side = lambda z: None if not z else [z["code"], _g((z["settle"] or 0) / k, 8) or None, _g((z["settle"] / z["prev"] - 1) * 100, 4) if z["settle"] and z["prev"] else None, _g(z["iv"]), _g(z["delta"], 4), _g(z["gamma"]), _g(z["theta"]), _g(z["vega"]), _g(z["itm"], 4), z["vol"], z["oi"], z["oi_chg"]]
    legs = []
    for m in re.finditer(r"([+-]?)(\d*)([CPFS])([\d.]*)@(\d{8})", c.p.get("bacak") or ""):
        legs.append([(-1 if m.group(1) == "-" else 1) * int(m.group(2) or 1), m.group(3), int(m.group(5)), float(m.group(4)) if m.group(4) else None])
    return {"u": u, "name": q["name"], "code": _spot_code(u), "spot": s, "size": q["size"], "scale": k, "share": q["spot"].startswith("EQ:"), "e": e, "legs": legs,
            "exp": [{"e": x["e"], "n": x["n"], "r": _g(x["r"]), "F": _g(x["F"], 8), "atm": _g(x["atm"]), "rows": [[_g(K, 9), side(v.get("C")), side(v.get("P"))] for K, v in sorted(x["ks"].items())]} for x in cs]}


def _smile_chart(u: str, d: int, cs: List[dict], e: int) -> dict:
    def pts(x: dict) -> List[Tuple[float, float, dict]]:
        p = []
        for K, v in sorted(x["ks"].items()):
            z = v.get("C" if K >= x["F"] else "P") or v.get("P" if K >= x["F"] else "C")
            if z and z.get("iv") and 0.02 < abs(z["delta"]) < 0.98:
                p.append((K / x["F"] * 100, z["iv"] * 100, z))
        return p
    lines, dots = [], []
    for i, x in enumerate(cs[:4]):
        p = pts(x)
        lines.append({"n": f"{tr.day(x['e'])}", "p": [(a, b) for a, b, _ in p], "c": (1, 3, 4, 5)[i], "smooth": 1})
        dots += [{"x": a, "y": b, "n": z["code"], "l": "", "g": 0, "cmd": f"{z['code']} OMON", "t": [["Kullanım", tr.fmt(z["strike"] / opt.und(u)["scale"], 2)], ["Adet", tr.fmt(z["vol"], 0)]]} for a, b, z in p if z["vol"]]
    q = opt.day_before(d, 7)
    old = next((y for y in (opt.chains(u, q) if q else []) if y["e"] == e and y["F"]), None)
    if old:
        lines.append({"n": f"{tr.day(e)}, 1 hafta önce", "p": [(a, b) for a, b, _ in pts(old)], "c": 2, "dash": 1, "smooth": 1})
    return xy("Oynaklık gülümsemesi", ("Kullanım ÷ vadeli fiyat, %", "n0"), ("Örtük oynaklık, %", "n1"), lines, dots, groups=["Son bültende işlem gören"], gcol=[6], h=290, vrefs=[[100, "paraya yakın"]], note="Uçlarda yükselmesi, sert hareketlere karşı korunmanın pahalı olduğunu gösterir. Her fiyatta, o an kullanılsa değeri olmayan opsiyon alındı.")


def _skew(x: dict) -> Optional[float]:
    """25 deltalı satım ile alımın oynaklık farkı, puan."""
    p = {}
    for t, a in (("P", -0.25), ("C", 0.25)):
        z = sorted((v[t]["delta"], v[t]["iv"] * 100) for v in x["ks"].values() if t in v and v[t].get("iv"))
        if not z or not z[0][0] <= a <= z[-1][0]:
            return None
        p[t] = stats.curve(z)(a)
    return p["P"] - p["C"]


def _terms(cs: List[dict], s: Optional[float], oi: Callable) -> dict:
    rows = []
    for x in cs:
        a, b = oi(x, "C"), oi(x, "P")
        pain = opt.max_pain([dict(z, strike=K) for K, v in x["ks"].items() for z in v.values()])
        rows.append({"e": x["e"], "n": x["n"], "f": x["F"], "v": x["atm"] * 100 if x["atm"] else None, "m": (math.exp(x["atm"] * math.sqrt(x["t"])) - 1) * 100 if x["atm"] else None, "k": duz(_skew(x)), "c": a, "p": b, "r": b / a if a else None, "a": pain})
    return U.table("Vadeler", [U.col("e", "Vade", "date"), U.col("n", "Kalan", "days", nm=True), U.col("f", "Vadeli", "px", nm=True, tip="Alım ve satım opsiyonlarının farkındaki fiyat"), U.col("v", "Oynaklık", "pc", tip="Kullanım fiyatı dayanağa yakın opsiyonların örtük oynaklığı, yıllık"), U.col("m", "Oynama ±", "pc", tip="Vadeye dek bir standart sapma"), U.col("k", "Eğiklik", "pp", dec=1, nm=True, tip="25 deltalı satım − alım opsiyonunun oynaklığı. Artı: düşüşe karşı korunma daha pahalı"),
                                  U.col("c", "Alım", "int", top="Açık pozisyon", nm=True, tip="Alım opsiyonlarında, sözleşme"), U.col("p", "Satım", "int", top="Açık pozisyon", nm=True, tip="Satım opsiyonlarında, sözleşme"), U.col("r", "Satım/alım", "n2", top="Açık pozisyon", tip="Satım opsiyonlarındaki ÷ alım opsiyonlarındaki"), U.col("a", "Azami sızı", "px", nm=True, tip="Vade sonunda opsiyon alanlara ödenecek toplamı en küçük yapan fiyat")], rows, nosort=True, search=False)


def _all(us: Sequence[str], d: int) -> dict:
    rows, H = [], opt.iv_all()
    b7, b30 = (tr.ymd(tr.to_date(d) - dt.timedelta(days=n)) for n in (7, 30))
    for u in us:
        q, z = opt.und(u), H.get(u) or {"d": [], "v": []}
        at = bars.asof(z["d"], z["v"], 8)
        v = z["v"][-1] if z["d"] and z["d"][-1] == d else None
        rv = opt.rv_hist(q["spot"], ago(days=60))[1]
        r = rv[-1] if rv else None
        o = _pc(u, d)
        s = opt.spot_at(u, ago(days=20))(d)
        f = lambda x: None if x is None or v is None else v - x
        rows.append({"u": _cell(u, "OMON"), "v": v, "w": f(at(b7)), "m": f(at(b30)), "r": r, "f": duz(f(r)), "k": stats.rank_pct(v, z["v"]) if v is not None and len(z["v"]) > 60 else None, "q": o["r"], "oi": o["C"] + o["P"], "t": (o["C"] + o["P"]) * (q["size"] or 0) * s if s else None, "n": o["vC"] + o["vP"]})
    return U.table("Bütün dayanaklar", [U.col("u", "Dayanak"), U.col("v", "Oynaklık, 30 gün", "pc", tip="Paraya yakın opsiyonların ima ettiği yıllık oynaklık, 30 güne indirgenmiş"), U.col("w", "1 hafta", "pp", dec=1, nm=True, tip="Oynaklığın bir haftalık değişimi"), U.col("m", "1 ay", "pp", dec=1, tip="Oynaklığın bir aylık değişimi"), U.col("r", "Gerçekleşen", "pc", nm=True, tip="Dayanağın son 20 gündeki gerçek oynaklığı, yıllık"), U.col("f", "Fark", "pp", dec=1, nm=True, tip="Örtük − gerçekleşen"),
                                          U.col("k", "Yıl içinde yeri", "bar", dec=0, nm=True, tip="Oynaklığın son bir yıldaki yüzdelik sırası; 100 en yüksek"), U.col("q", "Satım/alım", "n2", nm=True, tip="Açık pozisyona göre"), U.col("oi", "Açık pozisyon", "int", nm=True, tip="Standart sözleşmeler; esnekler hariç"), U.col("t", "Tutarı", "big", nm=True, tip="Açık pozisyonun temsil ettiği dayanak tutarı, TL"), U.col("n", "Adet", "int", nm=True, tip="Son bültende işlem gören sözleşme")], rows, search=False, nosort=False, limit=40)


def _flex(u: str, d: int, cs: List[dict], s: Optional[float]) -> Optional[dict]:
    q, df = opt.und(u), opt.discount(d)
    k, pts = q["scale"], [(0, s)] + [(x["n"], x["F"]) for x in cs]
    pts += [(x["n"], x["settle"]) for x in opt.futs(opt.FUT_OF.get(u, u), d) if x["n"] > cs[-1]["n"]]
    rows = []
    for x in sorted((x for x in opt.day(d) if x["und"] == u and x["typ"] == "O" and x["flex"] and x["n"] > 0 and (x["oi"] or x["vol"])), key=lambda x: -(x["oi"] or 0))[:60]:
        t = x["n"] / 365
        v = opt.ivol(x["cp"], (x["settle"] or 0) / k, opt.between(pts, x["n"]) or 0, x["strike"] / k, t, -math.log(df(t)) / t)
        rows.append({"k": U.cell(x["code"], cmd=f"{x['code']} OMON"), "e": x["expiry"], "t": "Alım" if x["cp"] == "C" else "Satım", "s": x["strike"] / k, "p": x["settle"], "v": v * 100 if v else None, "oi": x["oi"], "n": x["vol"]})
    if not rows:
        return None
    return U.table("Esnek opsiyonlar", [U.col("k", "Sözleşme"), U.col("e", "Vade", "date", nm=True), U.col("t", "Tür"), U.col("s", "Kullanım", "px"), U.col("p", "Uzlaşma", "px", nm=True), U.col("v", "Oynaklık", "pc", nm=True, tip="Örtük oynaklık; dayanağın vadeli fiyatı komşu vadelerden bulunur"), U.col("oi", "Açık pozisyon", "int", nm=True), U.col("n", "Adet", "int", nm=True, tip="Son bültende işlem gören sözleşme")], rows, search=False, nosort=False, limit=12,
                   note="Vadesini ve kullanım fiyatını tarafların belirlediği sözleşmeler; yukarıdaki zincire katılmaz.")

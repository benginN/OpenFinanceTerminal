"""Dünya ekranları: WEI FX EMT KRP WB GC COT"""
from __future__ import annotations

import datetime as dt
import math
import re
from bisect import bisect_right
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cal, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, bonds, dunya as D, ev, inst, opt, quotes, series, stats
from ..sources import crypto, evds, tcmb, world
from . import faizyol, fn
from . import ui as U
from ._ortak import ago, med, politika, quote_cols, quote_rows

DON = [("d1", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")]
UZUN = DON + [("y3", "3 yıl"), ("y5", "5 yıl")]


def _son(sid: str) -> Optional[dict]:
    """Makro serinin son değeri; okunamazsa None, ekran o parçayı boş bırakır."""
    try:
        return series.last(sid)
    except (UserError, FetchError):
        return None


def _seri(sid: str, start: int = 0) -> Tuple[List[int], List[float]]:
    try:
        return series.get(sid, start)
    except (UserError, FetchError):
        return [], []


def _seyrek(d: List[int], v: List[float], gunluk: int = 400) -> Tuple[List[int], List[float]]:
    """Son gunluk gün günlük, öncesi haftalık: uzun grafik hem hafif hem son dönemde ayrıntılı kalır.
    Kaynağın 45 günden uzun boşluğuna boş nokta konur; çizgi orada kopar, düz çizgiyle örtülmez."""
    i = bisect_right(d, ago(days=gunluk))
    a, b = D.weekly_only(d[:i], v[:i])
    a, b = a + list(d[i:]), b + list(v[i:])
    out = []
    for j, (x, y) in enumerate(zip(a, b)):
        if j and x - a[j - 1] > 45 and D.gun(a[j - 1], x) > 45:
            out.append((tr.ymd(tr.to_date(a[j - 1]) + dt.timedelta(days=8)), None))
        out.append((x, y))
    return [x for x, _ in out], [y for _, y in out]


def _yer(p: Optional[float]) -> str:
    """Yüzdeliğin sözle karşılığı."""
    return "" if p is None else "çok yüksek" if p >= 90 else "yüksek" if p >= 70 else "çok düşük" if p <= 10 else "düşük" if p <= 30 else "orta"


def _donem(q: dict, hedef: str = "", years: int = 5) -> Dict[str, Optional[float]]:
    """Kotasyonun dönem getirileri; hedef para verilirse iki uç da kendi gününün kuruyla çevrilir. Kur bilinmiyorsa boş.
    Günlük değişim kotasyondan gelir: geçmiş bir iki gün geriden gelebilir."""
    start = ago(years=years) - 200
    d, c = D.closes(q["sym"], start, weekly=True)
    own = "USD" if q["ccy"] == "USc" else q["ccy"]
    if not hedef or hedef == own:
        return dict(D.periods(d, c), d1=q["pct"])
    a, b = D.usd(own, start, weekly=True), D.usd(hedef, start, weekly=True)
    if not a or not b:
        return {}
    k = lambda x: a(x) / b(x) if a(x) and b(x) else None
    return dict(D.periods(d, c, k), d1=D.daily(q, k, d, c))


def _adet(ad: str, ks: Sequence[str], var: Callable[[str, str], bool]) -> str:
    """Küme adı ve ortalamaya giren kayıt sayısı; sayı dönemden döneme değişiyorsa aralık olarak. var(kayıt, dönem): değeri var mı."""
    n = [sum(1 for s in ks if var(s, k)) for k, _ in DON]
    return f"{ad} ({max(n)})" if min(n) == max(n) else f"{ad} ({min(n)}–{max(n)})"


def _cubuk(title: str, xs: List[tuple], vurgu: str = "", ad: str = "", f: str = "pct", art: str = "Artan", az: str = "Azalan", **kw) -> dict:
    """xs: [(anahtar, ad, değer, komut)]. Büyükten küçüğe yatay çubuk; vurgulanan ayrı renkte ve ok işaretli."""
    xs = sorted((x for x in xs if x[2] is not None), key=lambda x: -x[2])
    one = lambda t: [x[2] if t(x) else None for x in xs]
    ss = [{"name": art, "v": one(lambda x: x[2] >= 0 and x[0] != vurgu), "color": "up"}, {"name": az, "v": one(lambda x: x[2] < 0 and x[0] != vurgu), "color": "down"}]
    if vurgu:
        ss.append({"name": ad, "v": one(lambda x: x[0] == vurgu), "color": "hot"})
    return U.bars(title, [x[1] + (" ◀" if x[0] == vurgu else "") for x in xs], [q for q in ss if any(v is not None for v in q["v"])], f=f, horiz=True, stack=True, cmds=[x[3] for x in xs], **kw)


# --- WEI -----------------------------------------------------------------------------------------------------
# Her ülkeden bir endeks: ABD'nin dokuz endeksi ortalamayı ve sıralamayı kendine çekmesin.
ANA = ("SPX SPTSX IBOV MEXBOL COLCAP DAX UKX CAC FTSEMIB IBEX AEX SMI BEL20 PSI20 ATX ISEQ OMX OBX OMXC25 HEX25 OMXI ASE BUX PX WIG20 BET OMXT OMXR OMXV "
       "NKY HSI SHCOMP KOSPI TWSE NIFTY STI KLCI SET JCI VNI PCOMP AS51 NZX TA125 DFM TASI QE EGX30 JALSH").split()
GELISEN = "IBOV MEXBOL COLCAP ASE BUX PX SHCOMP KOSPI TWSE NIFTY KLCI SET PCOMP EGX30 DFM".split()
VADELI = "ABD endeks vadelileri (borsa kapalıyken yönü bunlar gösterir)"
BOLGE = ("Türkiye", "Amerika", "Avrupa", "Asya", "Orta Doğu", "Afrika", VADELI)
KIYAS = [("IDX:XU100", "BIST 100"), ("W:SPX", "S&P 500"), ("US:EEM", "Gelişen piyasalar (EEM)"), ("W:DAX", "Almanya DAX"), ("W:NKY", "Japonya Nikkei"), ("W:IBOV", "Brezilya Bovespa")]


@fn("WEI", "Dünya endeksleri", "Dünya", alias=("DUNYA", "ENDEKSLER"), topics=("quotes", "eod"), refresh=60, desc="Dünya borsaları bölge bölge; yerel para ve dolar getirisi, bölge ortalamaları, BIST'in dünya sıralaması, oynaklık", ex="WEI ccy=usd p=ytd")
def wei(c):
    """Sıralama ve ortalamalar her ülkeden bir endeksle yapılır. Dolar getirisi, dönemin iki ucundaki kapanışın kendi gününün kuruyla çevrilmesidir."""
    ccy = c.opt("ccy", "Getiri", [("yerel", "Yerel para"), ("usd", "Dolar")], "yerel")
    p = c.opt("p", "Dönem", DON, "d1")
    pl, us = dict(DON)[p], ccy == "usd"
    ws = [r for r in inst.world("W") if r["grp"] in BOLGE[1:] or r["grp"] == "Vadeli"]
    rows = quote_rows(["IDX:XU100", "IDX:XU030"] + [r["sym"] for r in ws])
    grp = {r["sym"]: r["grp"] if r["grp"] != "Vadeli" else VADELI for r in ws}
    qs = {q["sym"]: q for q in quotes.many([r["sym"] for r in rows])}
    G: Dict[str, Tuple[dict, dict]] = {}
    for r in rows:
        a, b = G[r["sym"]] = _donem(qs[r["sym"]]), _donem(qs[r["sym"]], "USD")
        g, o = (b, a) if us else (a, b)
        r.update({k: g.get(k) for k, _ in DON}, grp=grp.get(r["sym"], "Türkiye"), oytd=o.get("ytd"), oy1=o.get("y1"))
        if us and not b:
            r["ytd"] = U.cell(None, f"Dolar/{r['ccy']} kuru katalogda yok")
    bos = [r["name"] for r in rows if qs[r["sym"]]["px"] is None]           # bütünüyle boş satır tabloyu uzatmaktan başka işe yaramaz
    rows = sorted((r for r in rows if qs[r["sym"]]["px"] is not None), key=lambda r: BOLGE.index(r["grp"]))

    ana = ["IDX:XU100"] + ["W:" + k for k in ANA if "W:" + k in G]
    ad = {s: ("BIST 100" if s == "IDX:XU100" else qs[s]["name"]) for s in ana}
    evde = ev.ev().bist                                # Türkiye dışında kullanıcının kendi endeksi öne çıkar, BIST herhangi bir satırdır
    oz = "IDX:XU100" if evde else ev.endeks() if ev.endeks() in ad else "W:SPX"
    oad = "BIST 100" if evde else ad.get(oz, "S&P 500")
    ix = 1 if us else 0
    val = lambda s, k, i=ix: G[s][i].get(k)
    dunya = [s for s in ana if s != "IDX:XU100"]
    sec = sorted((s for s in ana if val(s, p) is not None), key=lambda s: -val(s, p))
    if not sec:
        raise NoData("Dünya endekslerinin fiyatı henüz alınmadı", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    up = sum(1 for s in sec if val(s, p) > 0)
    yer, n = D.rank({s: val(s, p, 0) for s in ana}, "IDX:XU100")
    yu, nu = D.rank({s: val(s, p, 1) for s in ana}, "IDX:XU100")
    vix, dxy, eem = quotes.get("W:VIX"), quotes.get("FX:DXY"), quotes.get("US:EEM")
    vp, _ = D.pct_of(*D.closes("W:VIX", ago(years=5) - 50, weekly=True), 5)
    eg = dict(D.periods(*D.closes("US:EEM", ago(years=2), weekly=True)), d1=eem["pct"])
    dg = dict(D.periods(*D.closes("FX:DXY", ago(years=2), weekly=True)), d1=dxy["pct"])
    bist = [("BIST 100, TL" if us else "BIST 100", val("IDX:XU100", p, 0), "pct", (f"yerel parayla {n} borsada" if us else f"{n} borsada") + f" {yer}. sıra" if yer else None, None, None, "XU100 DES"),
            ("BIST 100, dolar", val("IDX:XU100", p, 1), "pct", f"{nu} borsada {yu}. sıra" if yu else None, None, "Dolar kuru bilinen borsalar arasında", "XU100USD GP")]
    out = [U.tiles([("Artıda", f"{up} / {len(sec)}", "str", f"borsa, {pl.lower()}", None, "Her ülkeden bir endeks sayılır"),
                    ("Dünya medyanı", med(val(s, p) for s in dunya), "pct", "dolar" if us else "yerel para"),
                    *(bist if evde else [(oad, val(oz, p, 0), "pct", None, None, None, oz + " DES")] if oz != "W:SPX" else []),
                    ("S&P 500", val("W:SPX", p, 0), "pct", None, None, None, "SPX DES"), ("Gelişen piyasalar (EEM)", eg.get(p), "pct", None, None, "MSCI Emerging Markets endeksini izleyen fon, dolar", "US:EEM DES"),
                    ("Dolar endeksi", dg.get(p), "pct", tr.fmt(dxy["px"], 2) if dxy["px"] else None, None, None, "DXY GP"), ("VIX", vix["px"], "n2", f"5 yılın %{vp:.0f} diliminde, {_yer(vp)}" if vp is not None else None, None, "S&P 500'ün beklenen 30 günlük oynaklığı", "VIX GP")])]

    ren = _cubuk(f"{pl}, {'dolar' if us else 'yerel para'}", [(s, ad[s], val(s, p), s + " DES") for s in sec], oz, oad)

    ss = []
    for i, (s, nm) in enumerate(KIYAS if evde else [(oz, oad)] + [x for x in KIYAS if x[0] not in (oz, "IDX:XU100")]):
        q = quotes.get(s)
        fx = D.usd(q["ccy"], ago(years=5) - 200, weekly=True)
        d, v = D.closes(s, ago(years=5), weekly=True)
        xy = [(a, b * fx(a)) for a, b in zip(d, v) if fx and fx(a) and b]
        ss.append(U.series(nm, *_seyrek([a for a, _ in xy], [round(b, 4) for _, b in xy]), color="ink" if i == 0 else i, w=3 if i == 0 else 2))
    bas = D.base_day(D.closes(oz, ago(years=2))[0], p if p not in ("d1", "w1") else "m1") or ago(days=31)
    cmp_ = U.line("Dolar bazında kıyas, dönem başı = 100", ss, f="n1", base=True, range=max(31, (cal.date() - tr.to_date(bas)).days), h=250, id=f"wei-k-{p}", note="Hepsi dolar fiyatıyla. Gelişen piyasalar, MSCI endeksini izleyen EEM fonudur; temettü dahil değil.")

    kume = [(oad, [oz])] + [(b, [s for s in dunya if grp.get(s) == b]) for b in BOLGE[1:6]] + [("Gelişen ülkeler", ["W:" + k for k in GELISEN if "W:" + k in G]), ("Bütün dünya", dunya)]
    avg = lambda ks, k: stats.mean([val(s, k) for s in ks if val(s, k) is not None])
    isi = U.heat(f"Bölge ortalaması, {'dolar' if us else 'yerel para'}", [_adet(b, ks, lambda s, k: val(s, k) is not None) if len(ks) > 1 else b for b, ks in kume], [l for _, l in DON], [[avg(ks, k) for k, _ in DON] for _, ks in kume], f="pct", scale="dir", lo=-25, hi=25,
                 note="Ülke endekslerinin eşit ağırlıklı ortalaması; parantez içi, verisi olan borsa sayısı.")

    sira = []
    for k, l in UZUN:
        v = {s: val(s, k, 1) for s in ana}
        y, m = D.rank(v, "IDX:XU100")
        w = {s: x for s, x in v.items() if s != "IDX:XU100" and x is not None}
        if y is None or len(w) < 5:
            continue
        hi, lo = max(w, key=w.get), min(w, key=w.get)
        dm = med(w.values())
        sira.append({"k": l, "tl": val("IDX:XU100", k, 0), "usd": v["IDX:XU100"], "yer": f"{y} / {m}", "dm": dm, "gm": med(v.get("W:" + x) for x in GELISEN), "sp": v.get("W:SPX"), "fark": v["IDX:XU100"] - dm, "up": f"{sum(1 for x in w.values() if x > 0)} / {len(w)}",
                     "hi": U.cell(f"{ad[hi]} {tr.fmt(w[hi], 1)}", cmd=hi + " DES"), "lo": U.cell(f"{ad[lo]} {tr.fmt(w[lo], 1)}", cmd=lo + " DES"), "_s": "hl" if k == p else ""})
    tab = U.table("BIST'in dünya sıralaması, dolar bazında", [U.col("k", "Dönem"), U.col("tl", "BIST 100, TL", "pct", nm=True), U.col("usd", "BIST 100, dolar", "pct"), U.col("yer", "Sıra", al="r", tip="1 en iyi. Dolar kuru bilinen ülke endeksleri arasında"), U.col("dm", "Dünya medyanı", "pct"), U.col("gm", "Gelişen medyanı", "pct"), U.col("sp", "S&P 500", "pct"),
                                                                 U.col("fark", "BIST − dünya", "pp", tip="Yüzde puan"), U.col("up", "Artıda", al="r"), U.col("hi", "En iyi, %"), U.col("lo", "En kötü, %")], sira, nosort=True, search=False)
    vr = quote_rows([r["sym"] for r in inst.world("W") if r["grp"] == "Oynaklık"])
    for r in vr:
        yz, b = D.pct_of(*D.closes(r["sym"], ago(years=5) - 50, weekly=True), 5)
        r["yz"] = U.cell(round(yz), f"{tr.day(b)} sonrasına göre") if yz is not None else None
    vol = U.table("Oynaklık endeksleri", [x for x in quote_cols(ts=False) if x["id"] in ("code", "name", "px", "pct", "w1", "m1")] + [U.col("yz", "5 yıllık yüzdelik", "bar", dec=0, tip="0 son beş yılın en düşüğü, 100 en yükseği")], vr, search=False, cmd="{sym} GP")
    out += [U.row(ren, {"t": "stack", "blocks": [cmp_, isi, vol]}, w=(2, 3))] + ([tab] if evde else [])

    ek = [U.col("oytd", "Yılbaşı, " + ("yerel" if us else "dolar"), "pct"), U.col("oy1", "1 yıl, " + ("yerel" if us else "dolar"), "pct")]
    cols = [x for x in quote_cols(extra=ek) if x["id"] != "chg"]
    if us:
        cols = [U.col("d1", "%, dolar", "pct") if x["id"] == "pct" else x for x in cols]
    out.append(U.table("Endeksler, " + ("getiriler dolar bazında" if us else "getiriler yerel para"), cols, rows, group="grp", cmd="{sym} DES", limit=120, csv="dunya_endeksleri",
                       note=" ".join(x for x in (f"Temettüyü de sayan endeksler: {', '.join(r['name'] for r in rows if inst.gross(r['sym']))}. Ötekiler yalnız fiyatı izler; yılda birkaç puan fark eder.",
                                                 f"Dolar kuru katalogda olmadığı için dolar sütunu boş: {', '.join(r['name'] for r in rows if not G[r['sym']][1])}." if any(not G[r["sym"]][1] for r in rows) else "",
                                                 f"Günlük geçmişi kaynakta bulunmayan, yalnız son günü bilinenler: {', '.join(r['name'] for r in rows if r['pct'] is not None and r.get('w1') is None)}." if any(r["pct"] is not None and r.get("w1") is None for r in rows) else "",
                                                 f"Fiyatı daha gelmediği için tabloda olmayanlar: {', '.join(bos)}." if bos else "") if x)))
    for src in ("CNBC", "Yahoo", "Borsa İstanbul", "İş Yatırım"):
        d = max((q["d"] or 0 for q in qs.values() if q["src"] == src), default=0)
        if d:
            c.src(src, d)
    return out


# --- FX ------------------------------------------------------------------------------------------------------
PARA = {"TRY": "Türk lirası", "USD": "ABD doları", "EUR": "Avro", "GBP": "İngiliz sterlini", "JPY": "Japon yeni", "CHF": "İsviçre frangı", "CAD": "Kanada doları", "AUD": "Avustralya doları", "NZD": "Yeni Zelanda doları", "CNY": "Çin yuanı", "INR": "Hindistan rupisi",
        "BRL": "Brezilya reali", "MXN": "Meksika pezosu", "ZAR": "Güney Afrika randı", "RUB": "Rus rublesi", "PLN": "Polonya zlotisi", "HUF": "Macar forinti", "CZK": "Çek korunası", "KRW": "Güney Kore wonu", "IDR": "Endonezya rupisi", "THB": "Tayland bahtı", "SGD": "Singapur doları",
        "HKD": "Hong Kong doları", "ILS": "İsrail şekeli", "EGP": "Mısır lirası", "UAH": "Ukrayna grivnası", "KZT": "Kazakistan tengesi", "AZN": "Azerbaycan manatı", "GEL": "Gürcistan larisi", "SAR": "Suudi riyali", "AED": "BAE dirhemi", "SEK": "İsveç kronu", "NOK": "Norveç kronu"}
KUME = [("ana", "Ana paralar", "TRY USD EUR GBP JPY CHF CAD AUD CNY"), ("gel", "Gelişen ülkeler", "TRY USD BRL MXN ZAR INR KRW PLN HUF"), ("kom", "Komşular ve Körfez", "TRY USD EUR RUB AZN GEL EGP ILS SAR AED")]
EM = "TRY BRL MXN ZAR INR IDR KRW THB CNY PLN HUF CZK EGP UAH KZT GEL RUB ILS".split()
SEKME = [("ozet", "Özet"), ("matris", "Çapraz"), ("gelisen", "Gelişen paralar"), ("resmi", "TCMB"), ("reel", "Reel kur"), ("vadeli", "Vadeli"), ("hesap", "Hesaplayıcı")]


def _usdq(ccy: str) -> dict:
    """Paranın dolar değeri ve günlük değişimi, kotasyondan."""
    if ccy == "USD":
        return {"v": 1.0, "pct": 0.0, "d": None}
    s, k = D.usd_pair(ccy)
    q = quotes.get(s) if s else None
    if not q or not q["px"]:
        return {"v": None, "pct": None, "d": None}
    return {"v": q["px"] ** k, "pct": ((1 + q["pct"] / 100) ** k - 1) * 100 if q["pct"] is not None else None, "d": q["d"]}


def _para_getiri(ccy: str, years: int = 5) -> Dict[str, Optional[float]]:
    """Paranın dolar karşısında dönem getirileri; artı değer kazandığını gösterir."""
    s, k = D.usd_pair(ccy)
    d, v = D.closes(s, ago(years=years) - 200, weekly=True) if s else ([], [])
    out = D.periods(d, [x ** k if x else None for x in v])
    out["d1"] = _usdq(ccy)["pct"]
    return out


@fn("FX", "Kurlar", "Dünya", opt=("FX",), alias=("KUR", "KURLAR", "DOVIZ"), topics=("quotes",), refresh=30, desc="TL kurları, çapraz matris, gelişen ülke paraları, TCMB kurları, reel kur, vadeli kur ve faiz paritesi, hesaplayıcı", ex="FX 1000 USD TRY")
def fx(c):
    """Çapraz kurlar iki paranın dolar kurundan hesaplanır. Bir paranın getirisi artıysa o para değer kazanmıştır."""
    par = [a for a in map(tr.upper, c.args) if a in PARA]
    say = next((tr.num_in(a) for a in c.args if tr.num_in(a) is not None), None)
    t = c.opt("t", "", SEKME, "hesap" if say is not None or len(par) > 1 else "ozet")
    if t in ("ozet", "matris", "gelisen") and quotes.get("FX:USDTRY")["px"] is None and quotes.get("FX:EURUSD")["px"] is None:
        raise NoData("Kurlar henüz alınmadı", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    return {"ozet": _fx_ozet, "matris": _fx_matris, "gelisen": _fx_gelisen, "resmi": _fx_resmi, "reel": _fx_reel, "vadeli": _fx_vadeli}.get(t, lambda x: _fx_hesap(x, par, say))(c)


def _fx_ozet(c):
    sym = c.sym or "FX:USDTRY"
    q = {k: quotes.get("FX:" + k) for k in ("USDTRY", "EURTRY", "GBPTRY", "SEPET", "EURUSD", "DXY")}
    c.src("CNBC", q["USDTRY"]["d"], q["USDTRY"]["status"], q["USDTRY"]["note"] or "")
    d, v = D.closes("FX:USDTRY", ago(years=5) - 200, weekly=True)
    g = D.periods(d, v)
    rows = _tasima(d, v)
    y1 = next((r for r in rows if r["k"] == "1 yıl"), {})
    out = [U.tiles([(n, q[k]["px"], "n2" if k == "DXY" else "n4", q[k]["pct"], "pct", None, f"FX:{k} GP") for k, n in (("USDTRY", "Dolar/TL"), ("EURTRY", "Avro/TL"), ("GBPTRY", "Sterlin/TL"), ("SEPET", "Döviz sepeti"), ("EURUSD", "Avro/dolar"), ("DXY", "Dolar endeksi"))] +
                   [("Dolar/TL, 1 yıl", g.get("y1"), "pct", f"TÜFE %{tr.fmt(y1['cpi'], 1)}" if y1.get("cpi") is not None else None, None, "Kurdaki artış enflasyondan azsa TL reel olarak değer kazanmıştır"),
                    ("TL faizi, dolar bazında 1 yıl", y1.get("tasi"), "pct", f"dolar faizi %{tr.fmt(y1['sofr'], 1)}" if y1.get("sofr") is not None else None, None, "TL'yi gecelik faizde tutup dönem sonunda dolara çevirmenin getirisi")])]
    d2, v2 = D.closes(sym, 0, weekly=True)
    r = inst.get(sym)
    if d2:
        out.append(U.row(U.line(f"{r['name']}", [U.series(r["code"], *_seyrek(d2, v2), kind="area", color=1)], f="px", dec=inst.decimals(r), range=366, log=True, h=230, id="fx-" + r["code"], note=f"Son 400 günden öncesi haftalık. Ayrıntılı grafik için `{r['code']} GP`."),
                         U.table("TL tutmak mı, dolar tutmak mı?", [U.col("k", "Dönem"), U.col("fx", "Dolar/TL", "pct"), U.col("yil", "Yıllık hızı", "pct", tip="Kur aynı hızla artsa bir yıldaki artış", nm=True), U.col("cpi", "TÜFE", "pct", tip="Aynı günler arasında; yayımlanmamış ay son üç ayın hızıyla tahmin edilir", nm=True),
                                                                    U.col("tlr", "TL faizi", "pct", tip="TLREF gecelik faizinin her gün yeniden yatırılmasıyla biriken getiri; vergi ve masraf yok", nm=True), U.col("tasi", "TL faizi, dolarla", "pct", tip="TL faizinde birikenin dolara çevrilince getirisi"), U.col("sofr", "Dolar faizi", "pct", tip="SOFR gecelik faizinin birikimi"), U.col("reel", "TL, reel", "pct", tip="Kur, iki ülkenin enflasyon farkından arındırılınca. Artı: TL reel olarak değer kazandı")], rows, nosort=True, search=False,
                                 note="“TL faizi, dolarla” sütunu “Dolar faizi”ni geçtiyse o dönemde TL'de kalmak daha çok kazandırmıştır. “TL, reel” artıysa kur enflasyon farkından az artmıştır. Geçmiş getiri geleceği göstermez."), w=(1, 1.35)))
    grp = lambda g: [x["sym"] for x in inst.world("FX") if x["grp"] == g]
    cols = [x for x in quote_cols() if x["id"] != "chg"]
    out.append(U.table("TL kurları", cols, quote_rows(grp("TL")), cmd="{sym} FX", search=False, note="Frank, yen, riyal, dirhem, manat, ruble ve yuan kurları dolar/TL ile o paranın dolar kurundan hesaplanır. Yen 100 birimdir."))
    kc = [x for x in cols if x["id"] in ("code", "name", "px", "pct", "m1", "ytd", "y1", "pos")]
    out.append(U.row(U.table("Büyük paralar", kc, quote_rows(grp("Majör")), cmd="{sym} FX", search=False), U.table("Çapraz kurlar", kc, quote_rows(grp("Çapraz")), cmd="{sym} FX", search=False)))
    return out


def _tasima(d: List[int], v: List[float]) -> List[dict]:
    """Dönem dönem: kur artışı, TÜFE, biriken TL ve dolar faizi, TL faizinin dolar getirisi, reel değişim."""
    try:
        tc, uc = series.cpi_daily(), _cpi_us()
    except (UserError, FetchError):
        tc = uc = lambda x: None
    td, tv = _seri("TLREF")
    sd, sv = _seri("SOFR")
    out = []
    for k, l in (("m1", "1 ay"), ("m3", "3 ay"), ("m6", "6 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"), ("y3", "3 yıl"), ("y5", "5 yıl")):
        s = D.base_day(d, k)
        if not s or D.gun(s, d[-1]) < 5:
            continue
        a, n = v[-1] / v[bisect_right(d, s) - 1], D.gun(s, d[-1])
        cp = tc(d[-1]) / tc(s) if tc(s) and tc(d[-1]) else None
        us = uc(d[-1]) / uc(s) if uc(s) and uc(d[-1]) else None
        tl, usd = D.accrue(td, tv, s, d[-1]) if td else None, D.accrue(sd, sv, s, d[-1], 360) if sd else None
        p = lambda x: None if x is None else (x - 1) * 100
        out.append({"k": l, "fx": p(a), "yil": p(a ** (365 / n)), "cpi": p(cp), "tlr": p(tl), "tasi": p(tl / a if tl else None), "sofr": p(usd), "reel": p(cp / us / a if cp and us else None)})
    return out


_uc: Dict[int, object] = {}


def _cpi_us():
    """Gün → ABD TÜFE endeksi. Son yayımlanan aydan sonrası, son on iki ayın hızıyla uzatılır (en çok 6 ay)."""
    t = cal.today()
    if t not in _uc:
        d, v = _seri("USCPI")
        m = {x // 100: y for x, y in zip(d, v)}
        z = max(m) if m else 0
        g = (m[z] / m[z - 100]) ** (1 / 12) if z and m.get(z - 100) else 1.0

        def at(ym):
            n = (ym // 100 - z // 100) * 12 + ym % 100 - z % 100
            return m.get(ym) if n <= 0 else m[z] * g ** n if n <= 6 else None

        def f(day):
            ym = day // 100
            a, b = at(ym - 1 if ym % 100 > 1 else ym - 89), at(ym)
            return b if a is None or b is None else a * (b / a) ** min(1.0, day % 100 / 30.0)
        _uc.clear()
        _uc[t] = f if m else (lambda day: None)
    return _uc[t]


def _kur(x: float) -> str:
    """Kur, büyüklüğüne göre anlamlı basamakla."""
    return tr.fmt(x, 2 if x >= 1000 else 3 if x >= 100 else 4 if x >= 1 else 5)


def _tutar(x: float) -> str:
    return tr.fmt(x, 0 if float(x).is_integer() else 2)


def _fx_matris(c):
    k = c.opt("k", "Paralar", [(a, b) for a, b, _ in KUME] + [("sec", "Kendi seçimin")], "ana")
    if k == "sec":
        xs = [x for x in map(tr.upper, c.text("ps", "Kodlar", "TRY USD EUR GBP CHF JPY").replace(",", " ").split()) if x]
        bad = [x for x in xs if x not in PARA]
        if bad:
            raise UserError(f"Tanınmayan para: {', '.join(bad)}", hint="Bilinenler: " + " ".join(PARA))
        xs = list(dict.fromkeys(xs))[:12]
    else:
        xs = next(z for a, _, z in KUME if a == k).split()
    g = c.opt("g", "Göster", [("kur", "Kur")] + UZUN[:7], "kur")
    if len(xs) < 2:
        raise UserError("En az iki para gerekir")
    q = {x: _usdq(x) for x in xs}
    c.src("CNBC", max((x["d"] or 0) for x in q.values()) or None, "", "çapraz kurlar dolar kurlarından hesaplanır")
    out = []
    if g == "kur":
        rows = []
        for a in xs:
            r = {"p": U.cell(f"{'100' if a in ('JPY', 'HUF', 'KRW', 'IDR', 'KZT') else '1'} {a}", PARA[a])}
            m = 100 if a in ("JPY", "HUF", "KRW", "IDR", "KZT") else 1
            for b in xs:
                if a == b or not q[a]["v"] or not q[b]["v"]:
                    r[b] = None
                    continue
                ch = ((1 + q[a]["pct"] / 100) / (1 + q[b]["pct"] / 100) - 1) * 100 if q[a]["pct"] is not None and q[b]["pct"] is not None else None
                r[b] = U.cell(_kur(m * q[a]["v"] / q[b]["v"]), f"{PARA[a]} / {PARA[b]}" + (f", gün %{tr.fmt(ch, 2)}" if ch is not None else ""), cmd=f"FX t=hesap n={m} f={a} g={b}")
            rows.append(r)
        out.append(U.table("Çapraz kur matrisi", [U.col("p", "Tutar")] + [U.col(b, b, al="r", tip=PARA[b]) for b in xs], rows, nosort=True, search=False, note="Satırdaki tutar, sütundaki paradan kaç birim eder. Hücreye tıklayınca geçmişi ve hesaplayıcı açılır."))
        g = "d1"
    G = {x: ({p: 0.0 for p, _ in UZUN} if x == "USD" else _para_getiri(x)) for x in xs}
    rel = lambda a, b: None if a == b or G[a].get(g) is None or G[b].get(g) is None else ((1 + G[a][g] / 100) / (1 + G[b][g] / 100) - 1) * 100
    l = dict(UZUN)[g]
    lim = {"d1": 1, "w1": 3, "m1": 6, "m3": 10, "ytd": 25, "y1": 25, "y3": 60}[g]
    out.append(U.heat(f"Satırdaki paranın sütundakine karşı değişimi, {tr.lower(l)}", xs, xs, [[rel(a, b) for b in xs] for a in xs], f="pct", scale="dir", lo=-lim, hi=lim, cmd="FX t=hesap f={r} g={c}"))
    avg = sorted(((x, stats.mean([rel(x, y) for y in xs if rel(x, y) is not None])) for x in xs if any(rel(x, y) is not None for y in xs)), key=lambda z: -z[1])
    out.append(U.bars(f"Kümedeki öteki paralara karşı ortalama değişim, {tr.lower(l)}", [PARA[x] for x, _ in avg], [{"name": "Ortalama", "v": [v for _, v in avg]}], f="pct", horiz=True, sign=True))
    return out


def _fx_gelisen(c):
    p = c.opt("p", "Dönem", UZUN, "ytd")
    pl = dict(UZUN)[p]
    G = {x: _para_getiri(x) for x in EM}
    c.src("CNBC", quotes.get("FX:USDTRY")["d"], "", "geçmiş: CNBC ve ECB")
    d, v = D.closes("FX:USDTRY", ago(years=5) - 200, weekly=True)
    tas = {{"1 ay": "m1", "3 ay": "m3", "Yılbaşı": "ytd", "1 yıl": "y1", "3 yıl": "y3", "5 yıl": "y5"}.get(r["k"]): r for r in _tasima(d, v)}
    y, n = D.rank({x: G[x].get(p) for x in EM}, "TRY")
    m = med(G[x].get(p) for x in EM if x != "TRY")
    w = tas.get(p) or {}
    out = [U.tiles([("TL, " + tr.lower(pl), G["TRY"].get(p), "pct", f"{n} para arasında {y}. sıra" if y else None), ("Gelişen para medyanı", m, "pct", "TL hariç"), ("TL − medyan", G["TRY"][p] - m if m is not None and G["TRY"].get(p) is not None else None, "pp"),
                    ("TL, faiz dahil", w.get("tasi"), "pct", "gecelik faizde, dolar bazında", None, "TLREF gecelik faizinin birikimi eklenmiş dolar getirisi"),
                    ("Dolar endeksi", dict(D.periods(*D.closes("FX:DXY", ago(years=5) - 200, weekly=True)), d1=quotes.get("FX:DXY")["pct"]).get(p), "pct", None, None, None, "DXY GP")])]
    b = _cubuk(f"Dolar karşısında değişim, {tr.lower(pl)}", [(x, PARA[x], G[x].get(p), f"FX t=hesap f=USD g={x}") for x in EM], "TRY", "Türk lirası", art="Değer kazanan", az="Değer yitiren")
    sira = []
    for k, l in UZUN:
        z = {x: G[x].get(k) for x in EM}
        yy, nn = D.rank(z, "TRY")
        o = {x: a for x, a in z.items() if x != "TRY" and a is not None}
        if yy is None or not o:
            continue
        hi, lo = max(o, key=o.get), min(o, key=o.get)
        sira.append({"k": l, "tl": z["TRY"], "yer": f"{yy} / {nn}", "m": med(o.values()), "f": z["TRY"] - med(o.values()), "tas": (tas.get(k) or {}).get("tasi"), "hi": f"{PARA[hi]} {tr.fmt(o[hi], 1)}", "lo": f"{PARA[lo]} {tr.fmt(o[lo], 1)}", "_s": "hl" if k == p else ""})
    out.append(U.row(b, U.table("TL'nin sırası", [U.col("k", "Dönem"), U.col("tl", "TL", "pct"), U.col("yer", "Sıra", al="r", tip="1 en çok değer kazanan"), U.col("m", "Medyan", "pct"), U.col("f", "Fark", "pp"), U.col("tas", "TL, faiz dahil", "pct", tip="Dolar bazında, TLREF gecelik faizinin birikimiyle"), U.col("hi", "En iyi, %"), U.col("lo", "En kötü, %")], sira, nosort=True, search=False,
                                note="Kurdaki değişim tek başına yatırımın sonucu değildir: faizi yüksek ülkelerin parası yıllar içinde genellikle değer yitirir, farkı faiz karşılar. Öteki ülkelerin faizi burada yok."), w=(2, 3)))
    out[-1]["blocks"][1] = {"t": "stack", "blocks": [out[-1]["blocks"][1], _em_grafik(d, v, p)]}
    rows = []
    for x in EM:
        s, e = D.usd_pair(x)
        q = quotes.get(s)
        cl = D.closes(s, ago(days=400))[1]
        rows.append(dict({"code": U.cell(x, cmd=f"{s} GP"), "ad": PARA[x], "px": q["px"], "_d": q["dec"], "vol": stats.vol(cl[-61:]) if len(cl) > 40 else None, "s": [1 / a if a else None for a in cl[-40:]]}, **{k: G[x].get(k) for k, _ in UZUN}, **{"_s": "hl" if x == "TRY" else ""}))
    out.append(U.table("Dönem getirileri, dolar karşısında", [U.col("code", "Para"), U.col("ad", "Ad"), U.col("px", "1 dolar", "px")] + [U.col(k, l, "pct") for k, l in UZUN] + [U.col("vol", "Oynaklık, 60 gün", "pc", tip="Günlük değişimlerin yıllık standart sapması"), U.col("s", "40 gün", "spark")], rows, sort=[p, -1], search=False, limit=40,
                       note="Artı: para dolara karşı değer kazandı. Suudi riyali, BAE dirhemi, manat ve Hong Kong doları kuru dolara sabit olduğu için listede yok."))
    return out


def _em_grafik(d: List[int], v: List[float], p: str) -> dict:
    """TL (faizsiz ve faizli) ile öteki gelişen paraların eşit ağırlıklı sepeti, dolar karşısında."""
    fs = [f for f in (D.usd(x, ago(years=5) - 200, weekly=True) for x in EM if x != "TRY") if f]
    bas = ago(years=5)
    dd, vv = _seyrek([a for a in d if a >= bas], [b for a, b in zip(d, v) if a >= bas])
    ilk = [f(dd[0]) for f in fs]
    sep = []
    for a in dd:
        z = [math.log(f(a) / i) for f, i in zip(fs, ilk) if i and f(a)]
        sep.append(100 * math.exp(stats.mean(z)) if len(z) > 10 else None)
    td, tv = _seri("TLREF")
    k = D.accrual(td, tv) if td else (lambda x: None)
    son = {"d1": 31, "w1": 31, "m1": 31, "m3": 92, "y1": 366, "y3": 1096, "y5": 0}.get(p) or (0 if p == "y5" else max(31, D.gun(cal.today() // 10000 * 10000 - 10000 + 1231, cal.today())))
    return U.line("Dolar karşısında değer, dönem başı = 100", [U.series("Türk lirası", dd, [round(100 / b, 5) for b in vv], color="hot", w=3), U.series("TL, gecelik faiz dahil", dd, [round(100 * k(a) / b, 5) if k(a) else None for a, b in zip(dd, vv)], color=1), U.series("Öteki gelişen paralar", dd, [round(b, 4) if b else None for b in sep], color=3)],
                  f="n1", base=True, range=son, h=200, id=f"emg-{p}", note="Öteki paralar: 17 paranın eşit ağırlıklı sepeti, faiz hariç.")


RESMI = "USD EUR GBP CHF JPY CAD AUD SEK NOK DKK SAR AED KWD QAR CNY RUB AZN KZT KRW RON PKR".split()
KOL = (("buy", "A.YTL"), ("sell", "S.YTL"), ("bbuy", "A.EF.YTL"), ("bsell", "S.EF.YTL"))


def _resmi() -> List[dict]:
    """Son günlerin TCMB kurları, tek istekle: [{d: geçerli olduğu gün, r: {USD: {buy, sell, bbuy, bsell}}}]. EVDS'nin tarihi kurun geçerli
    olduğu gündür; kur bir önceki iş günü 15.30'da ilan edilmiştir. EVDS yanıt vermezse sitedeki bülten okunur."""
    try:
        v = evds.series([f"TP.DK.{k}.{x}" for k in RESMI for _, x in KOL], ago(days=16), tr.ymd(cal.date() + dt.timedelta(days=5)), "I")
    except FetchError:
        x = tcmb.today()
        r = {k: {a: (q[a] * (100 if k == "JPY" else 1) if q[a] else None) for a, _ in KOL} for k, q in x["rates"].items()}
        return [{"d": tr.ymd(tr.to_date(cal.next_trading_day(x["d"]))), "r": r}]
    out: Dict[int, dict] = {}
    for k in RESMI:
        for a, x in KOL:
            for d, y in v.get(f"TP.DK.{k}.{x}", ()):
                out.setdefault(d, {}).setdefault(k, {})[a] = y or None
    return [{"d": d, "r": {k: q for k, q in r.items() if q.get("buy") and q.get("sell")}} for d, r in sorted(out.items())]


def _resmi_gun(k: str, gun: int) -> dict:
    """Bir günün resmi kuru: gec o gün geçerli olan (önceki iş günü ilan edildi), ilan o gün 15.30'da ilan edilen."""
    t = tr.to_date(gun)
    v = evds.series([f"TP.DK.{k}.A.YTL", f"TP.DK.{k}.S.YTL"], tr.ymd(t), tr.ymd(t + dt.timedelta(days=14)), "I")
    a, b = v[f"TP.DK.{k}.A.YTL"], dict(v[f"TP.DK.{k}.S.YTL"])
    rs = [(d, x, b[d]) for d, x in a if b.get(d)]
    if not rs:
        raise FetchError(errors.EMPTY, "o gün için kur yok")
    m = 100 if k == "JPY" else 1
    f = lambda r: {"d": r[0], "buy": r[1] / m, "sell": r[2] / m}
    return {"gec": f(rs[0]), "ilan": f(rs[1]) if len(rs) > 1 and rs[0][0] == gun else None}


def _fx_resmi(c):
    c.sub = "TCMB gösterge kurları"
    try:
        g = c.cached("fx:resmi", 1800, _resmi, src="TCMB EVDS", as_of=lambda x: tr.iso(cal.prev_trading_day(x[-1]["d"])))
    except FetchError as e:
        raise NoData("TCMB kurları alınamadı", e.message())
    x, o = g[-1], (g[-2] if len(g) > 1 else None)
    try1 = _usdq("TRY")["v"]
    ilan = tr.ymd(tr.to_date(cal.prev_trading_day(x["d"])))
    rows = []
    for k in [k for k in RESMI if k in x["r"]]:
        r, m = x["r"][k], 100 if k == "JPY" else 1
        p = ((o or {}).get("r") or {}).get(k)
        u = _usdq(k)["v"]
        piy, mid = (m * u / try1 if u and try1 else None), (r["buy"] + r["sell"]) / 2
        rows.append({"k": k, "ad": PARA.get(k) or {"DKK": "Danimarka kronu", "KWD": "Kuveyt dinarı", "QAR": "Katar riyali", "RON": "Rumen leyi", "PKR": "Pakistan rupisi"}.get(k, k), "br": m, "buy": r["buy"], "sell": r["sell"], "eb": r.get("bbuy"), "es": r.get("bsell"), "chg": (mid / ((p["buy"] + p["sell"]) / 2) - 1) * 100 if p else None,
                     "sp": (r["sell"] / r["buy"] - 1) * 100, "esp": (r["bsell"] / r["bbuy"] - 1) * 100 if r.get("bbuy") and r.get("bsell") else None, "piy": piy, "f": (piy / mid - 1) * 100 if piy else None, "_cmd": f"FX t=hesap f={k} g=TRY" if k in PARA else ""})
    u, z = x["r"]["USD"], quotes.get("FX:USDTRY")
    fark = (z["px"] / ((u["buy"] + u["sell"]) / 2) - 1) * 100 if z["px"] else None
    return [U.tiles([("Dolar, döviz satış", u["sell"], "n4", f"{tr.day(x['d'])} için geçerli"), ("Dolar, efektif satış", u.get("bsell"), "n4", "nakit"), ("Avro, döviz satış", x["r"]["EUR"]["sell"], "n4"), ("Piyasa, dolar/TL", z["px"], "n4", z["pct"], "pct", None, "USDTRY GP"),
                     ("Piyasa − resmi", fark, "pct", "alış satış ortasına göre", None, "Resmi kur bir önceki iş günü Türkiye saatiyle 15.30'da belirlenir; fark çoğunlukla o andan beri olan hareketi gösterir")]),
            U.table(f"TCMB kurları, {tr.day(ilan)} günü ilan edilen", [U.col("k", "Para"), U.col("ad", "Ad"), U.col("br", "Birim", "int"), U.col("buy", "Döviz alış", "n4"), U.col("sell", "Döviz satış", "n4"), U.col("chg", "Değişim", "pct", tip="Önceki bültene göre, alış satış ortası"), U.col("eb", "Efektif alış", "n4", tip="Nakit döviz"), U.col("es", "Efektif satış", "n4"),
                                                                       U.col("sp", "Makas", "pc", dec=2, tip="Döviz satış ÷ alış − 1"), U.col("esp", "Efektif makas", "pc", dec=2), U.col("piy", "Piyasa", "n4", tip="Şu anki piyasa kuru"), U.col("f", "Piyasa farkı", "pct")], rows, nosort=False, search=False, limit=40,
                    note="TCMB kurları iş günlerinde Türkiye saatiyle 15.30'da ilan eder, ertesi gün geçerli olur; vergi, gümrük ve sözleşmelerde bu kurlar kullanılır. Bankaların müşteriye uyguladığı makas çok daha geniştir. Boş efektif sütunu: o para için nakit kur ilan edilmiyor.")]


def _fx_reel(c):
    d, v = _seri("RDK")
    if len(d) < 60:
        raise NoData("Reel efektif kur serisi henüz inmedi", "Makro seriler arka planda indiriliyor.")
    c.src("TCMB EVDS", d[-1], "", "TÜFE bazlı reel efektif döviz kuru, 2025=100")
    n = int(c.opt("n", "Ortalama", [("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl")], "10"))
    w = v[-n * 12:]
    m, s = stats.mean(w), stats.std(w)
    son, pr = v[-1], stats.rank_pct(v[-1], w)
    # geçmişte aynı uzaklıktan sonra ne oldu
    ud, uv = D.closes("FX:USDTRY", 0, weekly=True)
    fu = bars.asof(ud, uv, 40)
    P = []
    for i in range(n * 12 - 1, len(v)):
        o = v[i] / stats.mean(v[i - n * 12 + 1:i + 1]) - 1
        if i + 12 < len(v):
            a, b = fu(d[i]), fu(d[i + 12])
            P.append({"d": d[i], "o": o * 100, "r": (v[i + 12] / v[i] - 1) * 100, "u": (b / a - 1) * 100 if a and b else None})
    now = (son / m - 1) * 100
    kov = [(-99, -15, "%15'ten çok altında"), (-15, -5, "%5–15 altında"), (-5, 5, "%5'ten yakın"), (5, 15, "%5–15 üstünde"), (15, 99, "%15'ten çok üstünde")]
    rows = []
    for a, b, l in kov:
        q = [x for x in P if a <= x["o"] < b]
        rows.append({"k": l, "n": len(q), "r": med(x["r"] for x in q), "u": med(x["u"] for x in q), "dn": 100 * sum(1 for x in q if x["r"] < 0) / len(q) if q else None, "_s": "hl" if a <= now < b else ""})
    px = quotes.get("FX:USDTRY")["px"]
    tc, uc = series.cpi_daily(), _cpi_us()
    T = cal.today()
    rl = [(a, b * (tc(T) / tc(a)) / (uc(T) / uc(a))) for a, b in zip(ud, uv) if a >= 20050101 and tc(a) and uc(a) and tc(T) and uc(T)]
    out = [U.tiles([("Reel efektif kur", son, "n2", tr.month(d[-1] // 100) if d[-1] else None, None, "Artış TL'nin ticaret ortaklarına göre reel değer kazandığını gösterir"), (f"{n} yıllık ortalama", m, "n2"), ("Ortalamaya göre", now, "pct", f"{(son - m) / s:+.1f} standart sapma".replace(".", ",") if s else None),
                    (f"{n} yıllık yüzdelik", pr, "n0", _yer(pr)), ("12 ayda", (son / v[-13] - 1) * 100, "pct"),
                    ("Ortalamaya dönseydi dolar/TL", px * son / m if px else None, "n2", "tahmin değil, hesap", None, "Reel kurun bugün, enflasyon farkı değişmeden, ortalamasına inmesi için gereken dolar/TL. Avro/dolar ve öteki paralar sabit varsayılır; kurun oraya gideceği anlamına gelmez")]),
           U.line("Reel efektif döviz kuru (TÜFE bazlı, 2025 = 100)", [U.series("Reel kur", d, v, color=1)], f="n1", h=270, xf="ym", refs=[(m, f"{n} yıl ort."), (m + s, "+1 sapma"), (m - s, "−1 sapma")], range=0, id=f"rdk{n}", note="Yukarı: TL reel olarak değerli, ihracatçı için pahalı. Aşağı: TL reel olarak ucuz."),
           U.row(U.line("Dolar/TL, bugünün fiyatlarıyla", [U.series("Reel dolar/TL", [a for a, _ in rl], [round(b, 3) for _, b in rl], color=2)], f="n2", h=230, id="rusd", refs=[(stats.mean([b for _, b in rl]), "ortalama")] if rl else [], note="Geçmişteki kur, Türkiye ve ABD enflasyonunun farkıyla bugüne taşındı. Yüksek değer TL'nin o gün reel olarak ucuz olduğunu gösterir."),
                 U.table("Reel kur ortalamasından uzaklaşınca sonraki 12 ay", [U.col("k", f"{n} yıllık ortalamaya göre"), U.col("n", "Ay", "int", tip="Gözlem sayısı; birbirini izleyen aylar bağımsız değildir"), U.col("r", "Reel kur", "pct", tip="Sonraki 12 aydaki değişim, medyan"), U.col("dn", "Düşen", "pc", dec=0, tip="Reel kurun 12 ay sonra daha düşük olduğu ayların oranı"), U.col("u", "Dolar/TL", "pct", tip="Sonraki 12 aydaki değişim, medyan")], rows, nosort=True, search=False,
                         note=f"Her ayın sapması o güne kadarki {n} yılın ortalamasıyla ölçülür. Boyalı satır bugünkü yer. Kur rejimi değiştikçe ilişki de değişir."))]
    return out


def _fx_vadeli(c):
    day = mdb.val("SELECT MAX(d) FROM viop WHERE und='D_USDTRY'")
    if not day:
        raise NoData("VİOP gün sonu verisi henüz yok", "Bülten arka planda indiriliyor.")
    c.src("Borsa İstanbul VİOP", day, "eod", "uzlaşma fiyatları")
    rs = mdb.rows("SELECT * FROM viop WHERE d=? AND code GLOB 'F_USDTRY[0-9][0-9][0-9][0-9]' ORDER BY expiry", day)
    spot = opt.spot_at("D_USDTRY", ago(years=2))(day)
    fit = bonds.fit(day) if mdb.val("SELECT 1 FROM ttb WHERE d<=? LIMIT 1", day) else None
    us = opt.usd_yields(day)
    tl, so = _son("TLREF"), _son("SOFR")
    gec = D.overnight(tl["v"]) if tl else None
    usg = D.overnight(so["v"], 360) if so else None
    old = {}
    hd = mdb.val("SELECT MAX(d) FROM viop WHERE und='D_USDTRY' AND d<=?", tr.ymd(tr.to_date(day) - dt.timedelta(days=7)))
    if hd:
        old = dict(mdb.tuples("SELECT expiry,settle FROM viop WHERE d=? AND code GLOB 'F_USDTRY[0-9][0-9][0-9][0-9]'", hd))
    rows = []
    for r in rs:
        n = D.gun(day, r["expiry"])
        if n < 1 or not r["settle"] or not spot:
            continue
        t = n / 365
        yu = D.point(us, t, 1.0) if us else None
        yt = fit.zero(max(t, fit.t0)) if fit and t <= fit.t1 else None
        teo = D.forward(spot, yt, yu, n) if yt is not None and yu is not None else None
        im = D.implied_rate(spot, r["settle"], yu, n) if yu is not None and n >= 20 else None
        rows.append({"e": r["expiry"], "code": U.cell(r["code"], cmd=f"FUT:{r['code']} DES") if inst.get("FUT:" + r["code"]) else r["code"], "n": n, "f": r["settle"], "chg": (r["settle"] / r["prev"] - 1) * 100 if r["prev"] else None, "h": (r["settle"] / old[r["expiry"]] - 1) * 100 if old.get(r["expiry"]) else None, "pr": (r["settle"] / spot - 1) * 100, "yil": ((r["settle"] / spot) ** (365 / n) - 1) * 100 if n >= 20 else None,
                     "teo": teo, "fark": (r["settle"] / teo - 1) * 100 if teo else None, "im": im if r["vol"] or im is None else U.cell(im, "Bugün işlem görmedi; uzlaşma fiyatı eski olabilir", "mute"), "tah": yt, "gec": D.forward(spot, gec, usg, n) if gec and usg else None, "oi": r["oi"], "vol": r["vol"]})
    if not rows:
        raise NoData("Dolar/TL vadelisi bulunamadı")
    H = _ima_gecmis()
    y12 = _ara([(r["n"], r["f"]) for r in rows], 365)
    b12, bys = _son("BEKKUR12"), _son("BEKKURYS")
    i3 = stats.curve(opt.implied_tl("D_USDTRY", day, spot, stats.curve(us)))(90)
    out = [U.tiles([("Dolar/TL", spot, "n4", f"{tr.day(day)}, vadeli kapanışında", None, "Vadeli fiyatın karşısına aynı saatteki spot konur: en yakın iki vadenin farkından geriye hesaplanır. Gece kapanışı başka saattedir ve ima edilen faizi 1 puana kadar kaydırır"), ("12 ay sonrası, VİOP", y12, "n2", (y12 / spot - 1) * 100 if y12 else None, "pct", "Vadeler arasında doğrusal ara değer"), ("12 ay sonrası, anket", b12["v"] if b12 else None, "n2", (b12["v"] / spot - 1) * 100 if b12 else None, "pct", f"TCMB Piyasa Katılımcıları Anketi, {tr.month(b12['d'] // 100)}" if b12 else None),
                    ("VİOP − anket", (y12 / b12["v"] - 1) * 100 if b12 and y12 else None, "pct", None, None, "Artı: vadeli kur, anketin beklediği kurdan yüksek; riskten korunmanın bedeli gibi okunabilir"), ("İma edilen TL faizi, 3 ay", i3, "pc", "yıllık bileşik"), ("Gecelik faiz (TLREF)", gec, "pc", "yıllık bileşik", None, f"TLREF %{tr.fmt(tl['v'], 2)}, her gün yeniden yatırılırsa" if tl else None)]),
           U.row(U.line("Vadeli kur eğrisi", [U.series("VİOP uzlaşma", [day] + [r["e"] for r in rows], [spot] + [r["f"] for r in rows], color=1), U.series("Teorik (tahvil faizi)", [day] + [r["e"] for r in rows if r["teo"]], [spot] + [r["teo"] for r in rows if r["teo"]], color=2, dash=True), U.series("Gecelik faiz hiç değişmezse", [day] + [r["e"] for r in rows if r["gec"]], [spot] + [r["gec"] for r in rows if r["gec"]], color=3, dash=True)],
                        f="n2", h=280, ranges=False, refs=[(b12["v"], "anket, 12 ay")] if b12 else [], id="fxv", note="Teorik kur = spot × (1 + TL faizi)^t ÷ (1 + dolar faizi)^t. TL faizi Hazine tahvil eğrisinden, dolar faizi ABD Hazine eğrisinden."),
                 U.line("VİOP'un ima ettiği TL faizi, 3 ay", [U.series("İma edilen, 5 günlük medyan", H[0], D.smooth(H[1]), color=1), U.series("TLREF, yıllık bileşik", *_tlref_bil(H[0][0] if H[0] else day), color=2, dash=True)], f="pc", h=280, ranges=False, id="fxi", note="Dolar/TL vadelisi ile spot arasındaki farkın karşılık geldiği yıllık TL faizi. Gecelik faizin altındaysa piyasa faiz indirimi bekliyor ya da TL likiditesi ucuz demektir. Son 5 günün medyanı çizilir.")),
           U.table("Vade vade", [U.col("e", "Vade", "date", al="l"), U.col("code", "Sözleşme"), U.col("n", "Kalan gün", "int"), U.col("f", "Uzlaşma", "n3"), U.col("chg", "Gün", "pct"), U.col("h", "1 hafta", "pct"), U.col("pr", "Spota göre", "pct"), U.col("yil", "Yıllığa çevrilmiş", "pct", tip="Kurun bu vadeye kadarki artış hızı, yıllık bileşik"),
                                 U.col("teo", "Teorik", "n3", tip="Aynı vadeli Hazine tahvil faiziyle"), U.col("fark", "VİOP − teorik", "pct"), U.col("im", "İma edilen TL faizi", "pc", tip="Yıllık bileşik"), U.col("tah", "Tahvil faizi", "pc", tip="Aynı vadede Hazine eğrisi, yıllık bileşik"), U.col("oi", "Açık pozisyon", "int"), U.col("vol", "Hacim, adet", "int")], rows, nosort=True, search=False, limit=30,
                   note="Uzak vadelerde işlem azdır; açık pozisyonu düşük sözleşmenin uzlaşma fiyatı borsanın hesabıdır, piyasa fiyatı sayılmaz." + (f" Yıl sonu anket beklentisi {tr.fmt(bys['v'], 2)}." if bys else ""))]
    ot = []
    for u, n in (("EURTRY", "Avro/TL"), ("EURUSD", "Avro/dolar"), ("GBPUSD", "Sterlin/dolar"), ("RUBTRY", "Ruble/TL"), ("CNHTRY", "Yuan/TL")):
        s0 = opt.spot_at("D_" + u, ago(days=60))(day)
        for r in mdb.rows("SELECT * FROM viop WHERE d=? AND code GLOB ? ORDER BY expiry", day, f"F_{u}[0-9][0-9][0-9][0-9]"):
            m = D.gun(day, r["expiry"])
            k = 10 if u == "RUBTRY" and s0 and r["settle"] / s0 > 5 else 1
            if m > 0 and r["settle"] and r["oi"]:
                ot.append({"ad": n, "code": r["code"], "e": r["expiry"], "f": r["settle"], "pr": (r["settle"] / k / s0 - 1) * 100 if s0 else None, "yil": ((r["settle"] / k / s0) ** (365 / m) - 1) * 100 if s0 and m >= 20 else None, "oi": r["oi"], "vol": r["vol"]})
    if ot:
        out.append(U.table("Öteki döviz vadelileri", [U.col("ad", "Kur"), U.col("code", "Sözleşme"), U.col("e", "Vade", "date", al="l"), U.col("f", "Uzlaşma", "n4"), U.col("pr", "Spota göre", "pct"), U.col("yil", "Yıllığa çevrilmiş", "pct"), U.col("oi", "Açık pozisyon", "int"), U.col("vol", "Hacim, adet", "int")], ot, group="ad", nosort=True, search=False, limit=30, note="Açık pozisyonu olmayan sözleşmeler gösterilmez. Kalan süresi 20 günden kısa vadelerde yıllığa çevirmek yanıltır, boş bırakılır."))
    return out


def _ara(ps: List[Tuple[float, float]], x: float) -> Optional[float]:
    """Vadeler arasında doğrusal ara değer; uçların dışında None."""
    ps = sorted(ps)
    if not ps or x < ps[0][0] or x > ps[-1][0]:
        return None
    return stats.curve(ps)(x)


def _ima_gecmis() -> Tuple[List[int], List[float]]:
    """Her gün için dolar/TL vadelisinin ima ettiği 90 günlük TL faizi (yıllık bileşik)."""
    by: Dict[int, List[Tuple[int, float]]] = {}
    for d, e, s in mdb.tuples("SELECT d,expiry,settle FROM viop WHERE und='D_USDTRY' AND code GLOB 'F_USDTRY[0-9][0-9][0-9][0-9]' AND settle>0 AND vol>0"):
        n = D.gun(d, e)
        if 5 <= n <= 220:
            by.setdefault(d, []).append((n, s))
    sp = opt.spot_at("D_USDTRY", ago(years=3))
    us = bars.asof(*D.closes("RT:US3M", ago(years=3), weekly=True))
    out = []
    for d in sorted(by):
        f, s, y = _ara(by[d], 90), sp(d), us(d)
        if f and s and y is not None:
            out.append((d, D.implied_rate(s, f, ((1 + y / 200) ** 2 - 1) * 100, 90)))
    return [a for a, _ in out], [round(b, 2) for _, b in out]


def _tlref_bil(start: int) -> Tuple[List[int], List[float]]:
    d, v = _seri("TLREF", start)
    return d, [round(D.overnight(x), 2) for x in v]


def _fx_hesap(c, par: List[str], say: Optional[float]):
    n = c.num("n", "Tutar", say if say is not None else 1000, 0, w=90)
    a0, b0 = (par + ["USD" if (par or ["TRY"])[0] != "USD" else "TRY", "TRY"])[:2] if par else (c.code[:3], c.code[3:]) if c.r and len(c.code) == 6 and c.code[:3] in PARA and c.code[3:] in PARA else ("USD", "TRY")
    ops = [(k, f"{k} · {v}") for k, v in PARA.items()]
    a, b = c.opt("f", "Şu paradan", ops, a0, kind="select"), c.opt("g", "Şuna", ops, b0 if b0 != a0 else "TRY", kind="select")
    gun = c.date("d", "Tarih")
    if a == b:
        raise UserError("İki para aynı", hint="Farklı bir para seç")
    d, v = D.cross(a, b, 0, weekly=True)
    if not d:
        raise NoData(f"{a}/{b} için kur geçmişi yok", "Kur geçmişi arka planda indiriliyor; ilerlemesi `SRC` ekranında.")
    q = _usdq(a)["v"], _usdq(b)["v"]
    simdi = q[0] / q[1] if q[0] and q[1] else v[-1]
    c.src("CNBC, ECB, TCMB", d[-1], "", "piyasa kuru")
    f = bars.asof(d, v)
    out = []
    T = cal.today()
    if gun:
        if gun > T:
            raise UserError("Gelecek bir tarih seçildi", hint="Vadeli kurlar için: FX t=vadeli")
        k = f(gun)
        if k is None:
            raise NoData(f"{tr.day(gun)} için {a}/{b} kuru yok", f"Geçmiş {tr.day(d[0])} gününden başlıyor.")
        its = [("Kur, " + tr.day(gun), k, "n4"), (f"{_tutar(n)} {a} o gün", n * k, "n2", f"{b} olarak"), ("Bugünkü kur", simdi, "n4"), (f"{_tutar(n)} {a} bugün", n * simdi, "n2", f"{b} olarak"), (f"{a}, {b} karşısında", (simdi / k - 1) * 100, "pct", "O günden bugüne değişim")]
        o = b if a == "TRY" else a
        if "TRY" in (a, b) and o in RESMI:
            try:
                x = c.cached(f"fx:resmi:{o}:{gun}", 3650 * 86400 if gun < ago(days=20) else 3600, lambda: _resmi_gun(o, gun), src="TCMB EVDS")
                for r, l in ((x["gec"], "O gün geçerli resmi kur"), (x["ilan"], "O gün 15.30'da ilan edilen")):
                    if r:
                        its += [(l, f"{tr.fmt(r['buy'], 4)} / {tr.fmt(r['sell'], 4)}", "str", f"Döviz alış / satış, 1 {o} kaç TL. " + ("Bir önceki iş günü ilan edilmişti" if r is x["gec"] else "Ertesi iş günü geçerli oldu"))]
                its.append(("Geçerli resmi alış kuruyla", n * x["gec"]["buy"] if a == o else n / x["gec"]["buy"], "n2", f"{b} olarak"))
            except FetchError as e:
                c.warn("O günün TCMB kuru alınamadı: " + e.message())
        out.append(U.kv(f"{_tutar(n)} {a} → {b}", its, cols=2))
    else:
        out.append(U.tiles([(f"{_tutar(n)} {a}", n * simdi, "n2", b), (f"1 {a}", simdi, "n4", b), (f"1 {b}", 1 / simdi, "n4", a)]))
    try:
        tc = series.cpi_daily()
    except (UserError, FetchError):
        tc = lambda x: None
    rows = [{"k": "Bugün", "d": T, "kur": simdi, "t": n * simdi, "chg": None, "reel": n * simdi if b == "TRY" else None}]
    for l, a_, g in [("1 hafta önce", 0, 7)] + [(f"{n_} ay önce", n_, 0) for n_ in (1, 3, 6)] + [(f"{n_} yıl önce", 12 * n_, 0) for n_ in (1, 2, 3, 5, 10, 15, 20)]:
        x = tr.ymd(stats.add_months(cal.date(), -a_) - dt.timedelta(days=g))
        k = f(x)
        if k:
            rows.append({"k": l, "d": x, "kur": k, "t": n * k, "chg": (simdi / k - 1) * 100, "reel": n * k * tc(T) / tc(x) if b == "TRY" and tc(x) and tc(T) else None})
    cols = [U.col("k", "Zaman"), U.col("d", "Tarih", "date"), U.col("kur", f"1 {a}, {b}", "px"), U.col("t", f"{_tutar(n)} {a}, {b}", "n2"), U.col("chg", "O günden bugüne", "pct", tip=f"{a} parasının {b} karşısındaki değişimi")]
    if b == "TRY":
        cols.append(U.col("reel", "Bugünün parasıyla, TL", "n2", tip="O günkü TL tutarın TÜFE ile bugüne taşınmış değeri. Bugünkü tutardan yüksekse o para o zamandan beri reel olarak değer yitirmiştir"))
    out.append(U.row(U.table("Aynı tutar geçmişte", cols, rows, nosort=True, search=False, note="Yakın dönem piyasa kapanışı; eski günler TCMB ya da Avrupa Merkez Bankası'nın günlük kuru."), U.line(f"1 {a} kaç {b}", [U.series(f"{a}/{b}", *_seyrek(d, v), kind="area", color=1)], f="px", h=280, range=1827, log=True, id=f"h{a}{b}", marks=[(gun, "seçtiğin gün", "hot")] if gun else [])))
    return out


# --- EMT -----------------------------------------------------------------------------------------------------
EGRUP = ("Değerli metal", "Enerji", "Sanayi metali", "Tarım")
ORAN = [("au_ag", "Altın / gümüş", "XAUUSD/XAGUSD", "n1", "1 ons altın kaç ons gümüş eder. Yüksekse gümüş altına göre ucuzdur; korku dönemlerinde yükselir"), ("au_oil", "Altın / Brent", "XAUUSD/BRENT", "n1", "1 ons altın kaç varil petrol eder"),
        ("cu_au", "Bakır / altın (×1000)", "1000*HG1/XAUUSD", "n3", "Büyüme beklentisinin göstergesi sayılır; genellikle ABD tahvil faiziyle birlikte hareket eder"), ("pt_au", "Platin / altın", "PL1/XAUUSD", "n3", "1'in altı: platin altından ucuz"),
        ("oil_gas", "Brent / doğal gaz", "BRENT/NG1", "n1", "Petrolün ABD doğal gazına göre pahalılığı"), ("brent_wti", "Brent − WTI, dolar", "BRENT-WTI", "n2", "Avrupa petrolünün ABD petrolüne göre primi"), ("w_c", "Buğday / mısır", "W1/C1", "n2", "Yem ikamesi: 1'e yaklaştıkça buğday yem olarak da kullanılır"), ("s_c", "Soya / mısır", "S1/C1", "n2", "Çiftçinin ekim tercihini belirler; 2,5'in üstü soyayı öne çıkarır")]
# Darphane'nin ağırlık tablosu; sikke (Cumhuriyet, Ata) ve ziynet ağırlıkları farklıdır. Hepsi 22 ayar, 916,6 milyem.
SIKKE = [("Çeyrek (ziynet)", 1.754), ("Yarım (ziynet)", 3.508), ("Tam (ziynet)", 7.016), ("Cumhuriyet, Ata lirası", 7.216), ("İki buçuk (ziynet)", 17.54), ("Beşli (ziynet)", 35.08)]
AYAR22 = 0.9166


@fn("EMT", "Emtia ve altın", "Dünya", opt=("CMD",), alias=("EMTIA", "ALTIN", "GLCO"), topics=("quotes",), refresh=60, desc="Enerji, metal ve tarım fiyatları; altının ons ve kur payı, çeyrek ve tam altının has değeri, BIST altın primi, reel altın", ex="EMT altın")
def emt(c):
    """Gram altın = ons × dolar/TL ÷ 31,1034768. Çeyrek, yarım ve tam altın yalnız has altın değeridir; kuyumcu primi, işçilik ve alış satış makası dahil değildir."""
    t = c.opt("t", "", [("ozet", "Emtia"), ("altin", "Altın"), ("oran", "Oranlar")], "altin" if c.code in ("XAUUSD", "GRAMALTIN", "GC1") else "ozet")
    return {"ozet": _emt_ozet, "altin": _emt_altin, "oran": _emt_oran}[t](c)


def _emt_ozet(c):
    ccy = c.opt("ccy", "Getiri", [("usd", "Dolar"), ("tl", "TL")], "usd")
    p = c.opt("p", "Dönem", DON, "m1")
    pl, tl = dict(DON)[p], ccy == "tl"
    ws = [r for r in inst.world("CMD") if r["grp"] in EGRUP]
    rows = quote_rows([r["sym"] for r in ws])
    grp = {r["sym"]: r["grp"] for r in ws}
    qs = {q["sym"]: q for q in quotes.many([r["sym"] for r in ws])}
    G = {s: _donem(q, "TRY" if tl else "USD") for s, q in qs.items()}
    for r in rows:
        g = G[r["sym"]]
        r.update({k: g.get(k) for k, _ in DON}, grp=grp[r["sym"]], birim={"USc": "sent", "USD": "dolar", "TRY": "TL"}.get(r["ccy"], r["ccy"]), y3=g.get("y3"), y5=g.get("y5"))
    rows.sort(key=lambda r: EGRUP.index(r["grp"]))
    ikinci = ("CMD:GC1", "CMD:SI1") + (("CMD:XPTUSD",) if "CMD:PL1" in G else ())           # aynı metalin ikinci kaydı ortalamayı bozmasın; spot platinin geçmişi yok
    ham = [s for s in G if qs[s]["ccy"] != "TRY" and s not in ikinci]
    if not any(G[s].get(p) is not None for s in ham):
        raise NoData("Emtia fiyatları henüz alınmadı", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    c.src("CNBC", max(q["d"] or 0 for q in qs.values()) or None, "", "vadeli işlemlerde en yakın vade")
    x = lambda k: qs["CMD:" + k]
    ag, _ = D.pct_of(*D.formula("XAUUSD/XAGUSD", ago(years=5) - 60, weekly=True), 5)
    out = [U.tiles([(n, x(k)["px"], f, x(k)["pct"], "pct", tip, k + " GP") for k, n, f, tip in (("XAUUSD", "Altın, ons", "n2", "dolar"), ("GRAMALTIN", "Gram altın", "n2", "TL"), ("XAGUSD", "Gümüş, ons", "n2", "dolar"), ("BRENT", "Brent petrol", "n2", "dolar, varil"), ("NG1", "Doğal gaz, ABD", "n3", "dolar, milyon BTU"), ("HG1", "Bakır", "n4", "dolar, libre"), ("W1", "Buğday", "n2", "sent, kile"))] +
                   [("Altın / gümüş", x("XAUUSD")["px"] / x("XAGUSD")["px"] if x("XAGUSD")["px"] else None, "n1", f"5 yılın %{ag:.0f} diliminde" if ag is not None else None, None, None, "EMT t=oran o=au_ag")])]
    kis = [r for r in rows if r["sym"] in ham]
    avg = lambda g, k: stats.mean([G[s][k] for s in ham if grp[s] == g and G[s].get(k) is not None])
    d0 = ago(years=5)
    ss = []
    for i, g in enumerate(EGRUP):
        ks = [D.usd(qs[s]["ccy"]) and D.closes(s, d0, weekly=True) for s in ham if grp[s] == g]
        ks = [k for k in ks if k and k[0] and k[0][0] <= d0 + 30]
        if not ks:
            continue
        fs, dd = [bars.asof(*k) for k in ks], _seyrek(*ks[0])[0]
        base = [f(dd[0]) or k[1][0] for f, k in zip(fs, ks)]
        v = [[math.log(f(a) / b) for f, b in zip(fs, base) if f(a) and f(a) > 0] for a in dd]
        ss.append(U.series(g, dd, [round(100 * math.exp(stats.mean(z)), 3) if z else None for z in v], color=i + 1))
    son = {"d1": 31, "w1": 31, "m1": 92, "m3": 183}.get(p, 366)
    cizim = U.line("Emtia kümeleri, dolar bazında, dönem başı = 100", ss, f="n1", base=True, range=son, h=230, id=f"emt-{p}", note="Kümedeki ürünlerin eşit ağırlıklı ortalaması.")
    if c.r:
        d, v = D.closes(c.sym, 0, weekly=True)
        cizim = U.line(c.r["name"], [U.series(c.code, *_seyrek(d, v), kind="area", color=1)], f="px", dec=inst.decimals(c.r), log=True, range=1096, h=230, id="emt" + c.code)
    out.append(U.row(_cubuk(f"{pl}, {'TL' if tl else 'dolar'} bazında", [(r["sym"], r["name"], r.get(p), r["sym"] + " EMT") for r in kis], c.sym, c.code), {"t": "stack", "blocks": [cizim, U.heat(f"Küme ortalaması, {'TL' if tl else 'dolar'}", [_adet(g, [s for s in ham if grp[s] == g], lambda s, k: G[s].get(k) is not None) for g in EGRUP], [l for _, l in DON], [[avg(g, k) for k, _ in DON] for g in EGRUP], f="pct", scale="dir", lo=-30, hi=30)]}, w=(2, 3)))
    cols = [q for q in quote_cols(extra=[U.col("y3", "3 yıl", "pct"), U.col("y5", "5 yıl", "pct")]) if q["id"] != "chg"]
    cols.insert(3, U.col("birim", "Birim"))
    out.append(U.table("Emtia fiyatları, getiriler " + ("TL" if tl else "dolar") + " bazında", cols, rows, group="grp", cmd="{sym} EMT", limit=60, search=False, csv="emtia",
                       note="Fiyatlar kendi birimiyle, getiriler seçilen para birimiyle. Vadeli sözleşmelerde vade değişince fiyat sıçrayabilir; uzun dönem getirisi bir yatırımcının eline geçen getiri değildir." + (" Getirisi boş olanların kaynakta günlük geçmişi yok." if any(r.get("m1") is None for r in rows) else "")))
    return out


def _emt_oran(c):
    o = c.opt("o", "Oran", [(k, n) for k, n, x, *_ in ORAN if "PL1" not in x or inst.get("CMD:PL1")], "au_ag")
    rows = []
    S = {}
    for k, n, ex, f, tip in ORAN:
        d, v = D.formula(ex, 0, weekly=True)
        if len(d) < 60 or D.gun(d[-2], d[-1]) > 20:        # bacaklardan birinin geçmişi kopmuşsa oran yanıltır
            continue
        S[k] = d, v
        wd, wv = D.weekly_only(d, v)
        p5, _ = D.pct_of(wd, wv, 5)
        p15, b = D.pct_of(wd, wv, 15)
        dec = int(f[1])
        rows.append({"k": U.cell(n, tip, cmd=f"EMT t=oran o={k}"), "v": tr.fmt(v[-1], dec), "m1": _oncesi(d, v, "m1"), "y1": _oncesi(d, v, "y1"), "ort": tr.fmt(stats.mean(wv), dec), "p5": p5, "p15": p15,
                     "lo": f"{tr.fmt(min(wv), dec)} ({tr.month(wd[wv.index(min(wv))] // 100)})", "hi": f"{tr.fmt(max(wv), dec)} ({tr.month(wd[wv.index(max(wv))] // 100)})", "n": tip, "_s": "hl" if k == o else "", "_b": b})
    if o not in S:
        raise NoData("Bu oran için fiyat geçmişi yok", "Fiyat geçmişi arka planda indiriliyor; ilerlemesi `SRC` ekranında.")
    k, n, ex, f, tip = next(x for x in ORAN if x[0] == o)
    d, v = S[o]
    m, sd = stats.mean(D.weekly_only(d, v)[1]), stats.std(D.weekly_only(d, v)[1])
    c.src("CNBC", d[-1], "", "2023 öncesi haftalık")
    return [U.line(n, [U.series(n, *_seyrek(d, [round(x, 5) for x in v]), kind="area" if o != "brent_wti" else "line", color=1)], f=f, h=290, refs=[(m, "ortalama"), (m + 2 * sd, "+2 sapma", "soft"), (m - 2 * sd, "−2 sapma", "soft")], range=0, id="or" + o, note=f"{tip}. Grafiğin kendisi: `{ex} GP`"),
            U.table("Bütün oranlar", [U.col("k", "Oran"), U.col("v", "Şimdi", al="r"), U.col("m1", "1 ay", "pct"), U.col("y1", "1 yıl", "pct"), U.col("ort", "Ortalama", al="r", tip="Eldeki bütün geçmiş, haftalık"), U.col("p5", "5 yıllık yüzdelik", "bar", dec=0), U.col("p15", "15 yıllık yüzdelik", "bar", dec=0, tip="Geçmiş Aralık 2011'de başlar"), U.col("lo", "En düşük", al="r"), U.col("hi", "En yüksek", al="r"), U.col("n", "Ne anlatır", w="wide")], rows, nosort=True, search=False)]


def _oncesi(d: List[int], v: List[float], k: str) -> Optional[float]:
    """Dönem başına göre değişim, %. İki uçtan biri artı değilse (Brent − WTI farkı) oran anlamsızdır, boş kalır."""
    x = D.periods(d, v).get(k)
    return x if x is not None and v[-1] > 0 and x > -100 else None


def _emt_altin(c):
    qo, qg, qk, qs = quotes.get("CMD:XAUUSD"), quotes.get("CMD:GRAMALTIN"), quotes.get("FX:USDTRY"), quotes.get("CMD:XAGUSD")
    if not qo["px"] or not qk["px"]:
        raise NoData("Altın ya da dolar/TL fiyatı yok", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    ons, kur = qo["px"], qk["px"]
    gram = ons * kur / D.OZ
    c.src("CNBC", qo["d"], qo["status"], "ons altın ve dolar/TL")
    od, ov = D.closes("CMD:XAUUSD", 0, weekly=True)
    kd, kv = D.closes("FX:USDTRY", 0, weekly=True)
    fo, fk = bars.asof(od, ov), bars.asof(kd, kv)
    gd = [d for d in od if fk(d)]
    if not gd:
        raise NoData("Altın ve dolar/TL geçmişi henüz yüklenmedi")
    gv = [fo(d) * fk(d) / D.OZ for d in gd]
    # BIST kapanışı ile dünya fiyatı
    bd, bv = _seri("ALTINTL")
    prim = [(d, (b / 1000 / (fo(d) * fk(d) / D.OZ) - 1) * 100) for d, b in zip(bd, bv) if fo(d) and fk(d)]
    pm = D.smooth([x for _, x in prim])
    bson = (bd[-1], bv[-1] / 1000) if bd else None
    try:
        tc, uc = series.cpi_daily(), _cpi_us()
    except (UserError, FetchError):
        tc = uc = lambda x: None
    T = gd[-1]
    rt = [(d, g * tc(T) / tc(d)) for d, g in zip(gd, gv) if tc(d) and tc(T)]
    ru = [(d, o * uc(T) / uc(d)) for d, o in zip(od, ov) if uc(d) and uc(T)]
    prt = D.pct_of(*D.weekly_only(*map(list, zip(*rt))), 15)[0] if rt else None
    pru = D.pct_of(*D.weekly_only(*map(list, zip(*ru))), 15)[0] if ru else None
    out = [U.tiles([("Ons, dolar", ons, "n2", qo["pct"], "pct", None, "XAUUSD GP"), ("Gram, TL", gram, "n2", qg["pct"], "pct", "Ons × dolar/TL ÷ 31,1034768", "GRAMALTIN GP"), ("BIST altın, gram TL", bson[1] if bson else None, "n2", tr.day(bson[0]) + " kapanışı" if bson else None, None, "Borsa İstanbul Kıymetli Madenler Piyasası, standart altın"),
                    ("Yurt içi primi", pm[-1] if pm else None, "pct", "BIST − dünya, 5 gün", None, "BIST kapanışının aynı günün dünya fiyatından hesaplanan gramına göre farkı; 5 günün medyanı"), ("Altın / gümüş", ons / qs["px"] if qs["px"] else None, "n1", None, None, None, "EMT t=oran o=au_ag"),
                    ("Reel gram, 15 yılda", prt, "n0", "yüzdelik, " + _yer(prt) if prt is not None else None, None, "TÜFE ile bugünün parasına çevrilmiş gram altının Aralık 2011'den beri olan geçmişteki yeri"), ("Reel ons, 15 yılda", pru, "n0", "yüzdelik, " + _yer(pru) if pru is not None else None, None, "ABD TÜFE'siyle bugünün dolarına çevrilmiş ons")])]
    # ons ve kur payı
    pay = []
    for k, l in UZUN:
        s = D.base_day(gd, k)
        if not s:
            continue
        o0, k0 = (qo["prev"], qk["prev"]) if k == "d1" else (fo(s), fk(s))
        if o0 and k0:
            x = D.gold_split(o0, k0, ons, kur)
            pay.append(dict(x, k=l, enf=(tc(T) / tc(s) - 1) * 100 if k != "d1" and tc(s) and tc(T) else None))
    out.append(U.row(U.bars("Gram altının değişimi nereden geldi?", [x["k"] for x in pay[1:6]], [{"name": "Ons payı", "v": [x["oz"] for x in pay[1:6]], "color": 1}, {"name": "Kur payı", "v": [x["fx"] for x in pay[1:6]], "color": 2}, {"name": "Ortak etki", "v": [x["both"] for x in pay[1:6]], "color": 3}], f="pct", h=230),
                     U.table("Ons ve kur ayrıştırması", [U.col("k", "Dönem"), U.col("gram", "Gram, TL", "pct"), U.col("oz", "Ons payı", "pct", tip="Ons fiyatının dolar bazındaki değişimi"), U.col("fx", "Kur payı", "pct", tip="Dolar/TL değişimi"), U.col("both", "Ortak", "pct", tip="İkisi birlikte değiştiği için oluşan çarpım: ons × kur"), U.col("tl", "Gram başına, TL", "chg", dec=2), U.col("share", "Kurun payı", "pc", dec=0, tip="Logaritmik pay. Ons ve kur ters yönde gittiyse pay anlamsızdır, boş bırakılır"), U.col("enf", "TÜFE", "pct", tip="Aynı günler arasında; son ay tahmini olabilir")], pay, nosort=True, search=False,
                             note="(1 + ons) × (1 + kur) − 1 = gramdaki değişim. TÜFE'nin üstünde kalan kısım reel kazançtır."), w=(2, 3)))
    # has değerler
    y1 = D.base_day(gd, "y1")
    g1 = fo(y1) * fk(y1) / D.OZ if y1 else None
    sk = [{"ad": "Gram (24 ayar)", "w": 1.0, "has": 1.0}] + [{"ad": n, "w": w, "has": w * AYAR22} for n, w in SIKKE] + [{"ad": "22 ayar bilezik, gram", "w": 1.0, "has": AYAR22}, {"ad": "Külçe, 1 kg", "w": 1000.0, "has": 1000.0}]
    for r in sk:
        r.update(tl=r["has"] * gram, usd=r["has"] * ons / D.OZ, b=r["has"] * bson[1] if bson else None, y=r["has"] * g1 if g1 else None)
    out.append(U.row(U.table("Has altın değerleri", [U.col("ad", "Ürün"), U.col("w", "Ağırlık, g", "n3"), U.col("has", "Has altın, g", "n4", tip="Ağırlık × 0,9166 (22 ayar)"), U.col("tl", "Değeri, TL", "n2"), U.col("b", "BIST fiyatıyla, TL", "n2", tip="Son BIST kapanışıyla"), U.col("usd", "Dolar", "n2"), U.col("y", "1 yıl önce, TL", "n2")], sk, nosort=True, search=False,
                             note="Kuyumcu fiyatı değildir: serbest piyasa primi, işçilik ve alış satış makası dahil değil. Ağırlıklar Darphane'nin tablosundan; Cumhuriyet (Ata) sikkesi aynı adlı ziynetten ağırdır."),
                     U.kv("Gram altın nasıl hesaplanır?", [("Ons altın, dolar", ons, "n2"), ("× dolar/TL", kur, "n4"), ("÷ 1 ons, gram", "31,1034768", "str"), ("= gram altın, TL", gram, "n2"), ("Ons %1 artarsa gram", gram * 0.01, "n2", "TL, kur sabitken"), ("Kur %1 artarsa gram", gram * 0.01, "n2", "TL, ons sabitken")], cols=1), w=(3, 1)))
    # tasarruf seçenekleri
    out.append(_secenekler(gd, gv))
    out.append(U.row(U.line("Yurt içi altın primi, BIST − dünya", [U.series("Prim", *U.thin([d for d, _ in prim], [round(x, 3) for x in pm], 900), color=1)], f="pct", zero=True, h=220, range=1096, id="prim", refs=[(stats.median(pm), "medyan")] if pm else [], note="BIST kapanışı ile dünya gününün kapanışı aynı saatte değildir; 5 günün medyanı alındı. İthalat kısıtı ve yurt içi talep primi yükseltir."),
                     U.line("Altın / gümüş oranı", [U.series("Oran", *_seyrek(*D.formula("XAUUSD/XAGUSD", 0, weekly=True)), color=2)], f="n1", h=220, range=0, id="auag", refs=[(stats.mean(D.weekly_only(*D.formula("XAUUSD/XAGUSD", 0, weekly=True))[1]), "ortalama")])))
    if rt and ru:
        w1, w2 = D.weekly_only(*map(list, zip(*rt))), D.weekly_only(*map(list, zip(*ru)))
        out.append(U.row(U.line("Gram altın, bugünün TL'siyle", [U.series("Reel gram", w1[0], [round(x, 1) for x in w1[1]], kind="area", color=1)], f="n0", h=220, range=0, id="rgr", refs=[(stats.mean(w1[1]), "ortalama")], note="TÜFE ile düzeltildi."),
                         U.line("Ons altın, bugünün dolarıyla", [U.series("Reel ons", w2[0], [round(x, 1) for x in w2[1]], kind="area", color=2)], f="n0", h=220, range=0, id="ron", refs=[(stats.mean(w2[1]), "ortalama")], note="ABD tüketici fiyatlarıyla düzeltildi.")))
    # vadeli ve korelasyon
    day = mdb.val("SELECT MAX(d) FROM viop WHERE und='D_XAUTRY'")
    vr = []
    if day:
        g0 = fo(day) * fk(day) / D.OZ if fo(day) and fk(day) else None
        for r in mdb.rows("SELECT * FROM viop WHERE d=? AND code GLOB 'F_XAUTRYM[0-9][0-9][0-9][0-9]' ORDER BY expiry", day):
            n = D.gun(day, r["expiry"])
            if n > 0 and r["settle"] and g0:
                vr.append({"code": r["code"], "e": r["expiry"], "n": n, "f": r["settle"], "pr": (r["settle"] / g0 - 1) * 100, "yil": ((r["settle"] / g0) ** (365 / n) - 1) * 100 if n >= 20 else None, "oi": r["oi"], "vol": r["vol"]})
    kor = []
    for s, n in (("FX:DXY", "Dolar endeksi"), ("RT:US10YTIP", "ABD 10 yıllık reel faiz"), ("W:SPX", "S&P 500"), ("CMD:XAGUSD", "Gümüş"), ("CMD:BRENT", "Brent petrol"), ("CRY:BTCUSD", "Bitcoin"), ("IDX:XU100", "BIST 100 (TL)")):
        x = D.closes(s, ago(years=2))
        if s.startswith("RT:"):                      # faizde yüzde değil puan farkı
            x = (x[0], [math.exp(y) for y in x[1]])
        a, m = D.corr_pair(D.closes("CMD:XAUUSD", ago(years=2)), x, 60)
        b, k = D.corr_pair(D.closes("CMD:XAUUSD", ago(years=2)), x, 250)
        kor.append({"n": n, "a": a, "b": b, "k": k})
    out.append(U.row(U.table("VİOP gram altın vadelileri", [U.col("code", "Sözleşme"), U.col("e", "Vade", "date", al="l"), U.col("n", "Kalan gün", "int"), U.col("f", "Uzlaşma", "n2"), U.col("pr", "Spota göre", "pct", tip="Dünya fiyatından hesaplanan grama göre"), U.col("yil", "Yıllığa çevrilmiş", "pct"), U.col("oi", "Açık pozisyon", "int")], vr, nosort=True, search=False, empty="VİOP gün sonu verisi henüz yok", note="Spota göre fark büyük ölçüde TL faizidir; yurt içi primi de içerir."),
                     U.table("Altın neyle birlikte hareket ediyor?", [U.col("n", "Seri"), U.col("a", "60 gün", "n2", heat=True), U.col("b", "250 gün", "n2", heat=True)], kor, nosort=True, search=False, note="Ons altının günlük getirileriyle korelasyon. +1 birlikte, −1 ters, 0 ilişkisiz. Reel faizde günlük puan değişimi kullanılır.")))
    return out


def _secenekler(gd: List[int], gv: List[float]) -> dict:
    """TL ile başlayan birinin seçenekleri. Her fiyat, WEI, COMP ve REEL'deki gibi kendi son veri gününden geriye sayılır; faiz ve TÜFE'nin kendi
    fiyat günü olmadığından onlar BIST 100'ün günlerini izler."""
    ps = [(p, l) for p, l in UZUN if p not in ("d1", "w1")]
    uz = lambda s: D.closes(s, 0, weekly=True)
    bd, bv = uz("IDX:XU100")
    rows = []
    for n, (d, v), cmd in (("Gram altın", (gd, gv), "GRAMALTIN GP"), ("Gram gümüş", uz("CMD:GRAMGUMUS"), "GRAMGUMUS GP"), ("Dolar", uz("FX:USDTRY"), "USDTRY GP"), ("Avro", uz("FX:EURTRY"), "EURTRY GP"), ("BIST 100 (temettü hariç)", (bd, bv), "XU100 GP")):
        x = D.periods(d, v)
        rows.append({"n": n, "_cmd": cmd, "_s": "", **{p: x.get(p) for p, _ in ps}})
    td, tv = _seri("TLREF")
    try:
        tc = series.cpi_daily()
    except (UserError, FetchError):
        tc = lambda x: None
    gun = bd or gd
    for n, f, cmd in (("TL gecelik faiz", D.accrual(td, tv) if td else (lambda x: None), "FX t=vadeli"), ("TÜFE", tc, "")):
        r = {"n": n, "_cmd": cmd, "_s": "b" if n == "TÜFE" else ""}
        for p, _ in ps:
            s = D.base_day(gun, p)
            a, b = (f(s), f(gun[-1])) if s else (None, None)
            r[p] = (b / a - 1) * 100 if a and b else None
        rows.append(r)
    en = {p: max((r for r in rows if r[p] is not None and r["n"] != "TÜFE"), key=lambda r: r[p], default=None) for p, _ in ps}
    for p, _ in ps:
        if en[p]:
            en[p][p] = U.cell(en[p][p], "Bu dönemin en iyisi", "hot")
    return U.table("TL tasarrufu için: altın, döviz, borsa, faiz", [U.col("n", "Seçenek")] + [U.col(p, l, "pct") for p, l in ps], rows, nosort=True, search=False, note="Her fiyat kendi son gününden geriye sayılır, faiz ve TÜFE borsanın günlerini izler. TL bazında, vergi ve masraf hariç. TÜFE satırının altında kalan seçenek satın alma gücü kaybettirmiştir. TL faizi: TLREF gecelik faizinin her gün yeniden yatırılması.")


# --- KRP -----------------------------------------------------------------------------------------------------
SABIT = {"usdt", "usdc", "dai", "fdusd", "usde", "usds", "pyusd", "tusd", "usd1", "usdd", "busd", "usdf", "bfusd", "rlusd", "usdg", "usdtb"}
YARILANMA = (20121128, 20160709, 20200511, 20240420)


@fn("KRP", "Kripto", "Dünya", opt=("CRY",), alias=("KRIPTO", "COIN", "CRYP"), topics=("quotes",), refresh=60, desc="Toplam piyasa, ilk 50 kripto para, baskınlık, Bitcoin'in TL karşılığı ve Türkiye primi, borsa ve altınla ilişkisi", ex="BTCUSD KRP")
def krp(c):
    """Türkiye primi = USDT/TL ÷ dolar/TL − 1. Döviz piyasasının kapalı olduğu hafta sonları hesaba katılmaz; 1 USDT'nin 1 dolar ettiği varsayılır."""
    ad = next((f"CRY:{a}USD" for a in map(tr.upper, c.args) if inst.get(f"CRY:{a}USD")), "")      # "KRP SOL"
    sym = c.sym if c.r and c.r["ccy"] == "USD" else ad or "CRY:BTCUSD"
    r = inst.get(sym)
    g = top = None
    try:
        g = c.cached("crypto:global", 600, crypto.global_stats, src="CoinGecko", as_of=lambda _: tr.iso(cal.today()))
    except FetchError as e:
        c.warn("Küresel toplam alınamadı: " + e.message())
    try:
        top = c.cached("crypto:top50", 300, lambda: crypto.markets(50), src="CoinGecko", as_of=lambda _: tr.iso(cal.today()))
    except FetchError as e:
        c.warn("İlk 50 listesi alınamadı: " + e.message())
    q, b, bt_, ut, u = quotes.get(sym), quotes.get("CRY:BTCUSD"), quotes.get("CRY:BTCTRY"), quotes.get("CRY:USDTTRY"), quotes.get("FX:USDTRY")
    if not b["px"] and not top:
        raise NoData("Kripto fiyatları henüz alınmadı", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    c.src("Binance", b["d"], b["status"], b["note"] or "")
    d, v = D.closes(sym, 0)
    fu = bars.asof(*D.closes("FX:USDTRY", 20191201, weekly=True), 4)
    pr = [(a, (x / fu(a) - 1) * 100) for a, x in zip(*D.closes("CRY:USDTTRY", 0)) if tr.to_date(a).weekday() < 5 and fu(a)]
    pm = D.smooth([x for _, x in pr])
    prem = (ut["px"] / u["px"] - 1) * 100 if ut["px"] and u["px"] else None
    zd, zv = max(zip(d, v), key=lambda x: x[1]) if d else (None, None)
    zirve = next((x for x in top or [] if x["sym"].upper() + "USD" == r["code"]), None)
    zv = max(zv or 0, (zirve or {}).get("ath") or 0) or None
    dom = (g or {}).get("dom") or {}
    st = sum(x["mcap"] or 0 for x in top or [] if x["sym"].lower() in SABIT)
    out = [U.tiles([("Toplam piyasa değeri", g["mcap"], "big", g["chg"], "pct", "Dolar; 24 saatlik değişim") if g else None, ("24 saat hacim", g["vol"], "big", "dolar") if g else None,
                    ("Bitcoin baskınlığı", dom.get("btc"), "pc", f"Ethereum %{tr.fmt(dom.get('eth') or 0, 1)}", None, "Bitcoin'in toplam kripto piyasa değerindeki payı") if dom else None,
                    ("Dolara sabit paralar", 100 * st / g["mcap"], "pc", "toplamdaki pay", None, "USDT, USDC ve benzerleri. Payın yükselmesi paranın kenarda beklediğini gösterir") if g and st and g["mcap"] else None,
                    ("Bitcoin, dolar", b["px"], "n0", b["pct"], "pct", None, "BTCUSD GP"), ("Bitcoin, TL", bt_["px"], "n0", bt_["pct"], "pct", None, "BTCTRY GP"),
                    ("Türkiye primi", prem, "pct", "USDT/TL ÷ dolar/TL", None, "Artı: Türkiye'de kripto dolar, bankalar arası dolardan pahalı; döviz talebinin arttığı günlerde açılır"),
                    (f"{r['code'][:-3]} zirveden", (q["px"] / zv - 1) * 100 if q["px"] and zv else None, "pct", tr.day(zd) if zd and (not zirve or not zirve["ath"] or abs(zirve["ath"] / max(v) - 1) < 0.03) else None, None, f"Zirve {tr.fmt(zv, 0 if (zv or 0) > 100 else 4)} dolar")])]
    # getiri kıyası
    w = [(sym, r["name"])] + ([("CRY:BTCUSD", "Bitcoin")] if sym != "CRY:BTCUSD" else []) + ([("CRY:ETHUSD", "Ethereum")] if sym != "CRY:ETHUSD" else []) + [("CMD:XAUUSD", "Altın"), ("W:NDX", "Nasdaq 100"), ("W:SPX", "S&P 500"), ("IDX:XU100", "BIST 100"), ("FX:USDTRY", "Dolar/TL")]
    rows = []
    for s, n in w:
        x = quotes.get(s)
        a, t = (_donem(x, "USD") if s != "FX:USDTRY" else {}), (_donem(x, "TRY") if s != "FX:USDTRY" else _donem(x))
        rows.append(dict({"n": U.cell(n, cmd=s + " GP"), "y1t": t.get("y1"), "y3t": t.get("y3"), "vol": stats.vol(D.closes(s, ago(days=400))[1][-(366 if s.startswith("CRY") else 251):], 365 if s.startswith("CRY") else 252)}, **{k: a.get(k) for k, _ in UZUN}))
    y = [z for z in v[-365:]]
    s200 = stats.mean(v[-200:]) if len(v) >= 200 else None
    hv = max((h for h in YARILANMA if d and h <= d[-1]), default=None)
    bil = [("52 hafta en yüksek", max(y), "px"), ("52 hafta en düşük", min(y), "px"), ("200 günlük ortalamaya göre", (v[-1] / s200 - 1) * 100 if s200 else None, "pct"), ("Oynaklık, 30 gün", stats.vol(v[-31:], 365), "pc", "Yıllık; hafta sonu dahil 365 gün üzerinden"), ("Oynaklık, 1 yıl", stats.vol(v[-366:], 365), "pc"),
           ("En sert düşüş, 1 yıl", (stats.max_dd(d[-365:], y) or {}).get("dd"), "pct")] if len(y) > 30 else []
    if sym == "CRY:BTCUSD" and hv:
        k = bisect_right(d, hv) - 1
        bil += [("Son yarılanma", hv, "date", "Üretilen yeni Bitcoin'in yarıya indiği gün; sonraki 2028 ilkbaharında bekleniyor"), ("Yarılanmadan beri", (v[-1] / v[k] - 1) * 100 if k >= 0 else None, "pct", f"{D.gun(hv, d[-1])} gün")]
    if d:
        out.append(U.row(U.line(f"{r['name']}, dolar", [U.series(r["code"], *_seyrek(d, v), kind="area", color=1)], f="px", dec=0 if v[-1] > 1000 else None, log=True, range=1096, h=270, id="krp" + r["code"], marks=[(h, "yarılanma", "mute") for h in YARILANMA if sym == "CRY:BTCUSD" and h >= d[0]]), U.kv(r["name"], bil, cols=1), w=(3, 1)))
    out.append(U.table("Getiri kıyası, dolar bazında", [U.col("n", "Varlık")] + [U.col(k, l, "pct") for k, l in UZUN] + [U.col("y1t", "1 yıl, TL", "pct"), U.col("y3t", "3 yıl, TL", "pct"), U.col("vol", "Oynaklık", "pc", tip="Son 1 yılın günlük getirileri, yıllık")], rows, nosort=True, search=False, note="Dolar/TL satırında yalnız TL sütunları doludur. Kripto haftanın her günü işlem gördüğü için oynaklığı 365 güne göre yıllıklandırılır."))
    if top:
        cat = {x["code"]: x["sym"] for x in inst.world("CRY")}
        rs = []
        for x in top:
            k = cat.get(x["sym"].upper() + "USD")
            rs.append({"i": x["rank"], "code": U.cell(x["sym"].upper(), sym=k, cmd=(k or "") + " KRP") if k else x["sym"].upper(), "n": x["name"], "px": x["px"], "p1h": x["p1h"], "p24h": x["p24h"], "p7d": x["p7d"], "p30d": x["p30d"], "p1y": x["p1y"], "mcap": x["mcap"], "vol": x["vol"], "dev": 100 * x["vol"] / x["mcap"] if x["mcap"] and x["vol"] else None,
                       "ath": x["ath_pct"], "arz": 100 * x["supply"] / x["max"] if x.get("max") and x.get("supply") else None, "_s": ""})
        up = sum(1 for x in top if (x["p24h"] or 0) > 0 and x["sym"].lower() not in SABIT)
        n = sum(1 for x in top if x["p24h"] is not None and x["sym"].lower() not in SABIT)
        out.append(U.row(U.bars("Piyasa değerindeki pay", [k.upper() for k, _ in sorted(dom.items(), key=lambda t: -t[1])[:8]] + ["Öteki"], [{"name": "Pay", "v": [x for _, x in sorted(dom.items(), key=lambda t: -t[1])[:8]] + [100 - sum(x for _, x in sorted(dom.items(), key=lambda t: -t[1])[:8])]}], f="pc", h=210) if dom else None,
                         _cubuk("İlk 50'nin 7 günlük uçları", [(x["sym"], x["name"], x["p7d"], (cat[x["sym"].upper() + "USD"] + " KRP") if x["sym"].upper() + "USD" in cat else None) for x in sorted((x for x in top if x["p7d"] is not None and x["sym"].lower() not in SABIT), key=lambda x: x["p7d"])[:5] + sorted((x for x in top if x["p7d"] is not None and x["sym"].lower() not in SABIT), key=lambda x: x["p7d"])[-5:]])))
        out.append(U.table("İlk 50 kripto para", [U.col("i", "Sıra", "int"), U.col("code", "Kod"), U.col("n", "Ad", nm=True), U.col("px", "Fiyat, dolar", "px"), U.col("p1h", "1 saat", "pct", nm=True), U.col("p24h", "24 saat", "pct"), U.col("p7d", "7 gün", "pct"), U.col("p30d", "30 gün", "pct"), U.col("p1y", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big"), U.col("vol", "24 saat hacim", "big"), U.col("dev", "Devir", "pc", tip="24 saatlik hacim ÷ piyasa değeri"),
                                                  U.col("ath", "Zirveden", "pct", tip="Tarihi zirveye göre"), U.col("arz", "Arz, %", "bar", dec=0, tip="Dolaşımdaki miktarın azami arza oranı; azami arzı olmayanlarda boş")], rs, limit=25, csv="kripto50", note=f"Dolara sabit paralar dışındaki {n} paranın {up} tanesi son 24 saatte artıda. Mavi kodların ayrıntılı ekranı var."))
    # Türkiye primi, korelasyon
    cor = []
    bd = D.closes("CRY:BTCUSD", 0)
    for i, (s, n) in enumerate((("W:SPX", "S&P 500"), ("W:NDX", "Nasdaq 100"), ("CMD:XAUUSD", "Altın"))):
        cor.append(U.series(n, *U.thin(*D.rolling_corr(bd, D.closes(s, 20170801), 90), 700), color=i + 1))
    ds = [x for x in zip(d, stats.drawdown(v))] if d else []
    out.append(U.row(U.line("Türkiye primi, USDT/TL ÷ dolar/TL − 1", [U.series("Prim", *U.thin([a for a, _ in pr], [round(x, 3) for x in pm], 900), color=1)], f="pct", zero=True, range=1096, h=220, id="usdt", note="5 günün medyanı, yalnız hafta içi. Kur baskısının arttığı dönemlerde prim açılır."),
                     U.line("Bitcoin'in 90 günlük korelasyonu", cor, f="n2", refs=[(0, "")], range=1096, h=220, id="btck", note="Ortak işlem günlerindeki günlük getiriler. 0'a yakınsa birbirinden bağımsız hareket ediyorlar.")))
    if ds:
        t = U.thin([a for a, _ in ds], [round(x, 2) for _, x in ds], 900)
        out.append(U.line(f"{r['name']}: zirveden uzaklık", [U.series("Zirveden düşüş", *t, kind="area", color="down")], f="pct", h=180, range=0, id="kdd" + r["code"], note=f"Geçmiş {tr.day(d[0])} gününden başlar (Binance)."))
    return out


# --- WB ------------------------------------------------------------------------------------------------------
AVRO = ("DE", "FR", "IT", "ES", "GR", "PT", "NL")
VADE = {"M": "ay", "Y": "yıl"}


def _faizler() -> Dict[str, dict]:
    """Katalogdaki devlet tahvili faizleri: {ülke: {"ad": …, "v": {yıl: sembol}}}. Katalogla birlikte kendiliğinden büyür."""
    out: Dict[str, dict] = {}
    for r in inst.world("RT"):
        m = re.match(r"^([A-Z]{2})(\d+)([MY])$", r["code"])
        if m:
            t = int(m[2]) / (12 if m[3] == "M" else 1)
            u = out.setdefault(m[1], {"ad": re.sub(r" \d+ (ay|yıl)$", "", r["name"]), "grp": r["grp"], "v": {}})
            u["v"][t] = r["sym"]
    return out


def _vade(t: float) -> str:
    return f"{round(t * 12)} ay" if t < 0.99 else f"{round(t)} yıl"


def _bp(d: List[int], c: List[float], q: Optional[dict] = None) -> Dict[str, Optional[float]]:
    """Dönem değişimleri, baz puan. Günlük değişim kotasyondan."""
    out = {k: v * 100 if v is not None else None for k, v in D.periods(d, c, diff=True).items()}
    if q:
        out["d1"] = q["chg"] * 100 if q["chg"] is not None else None
    return out


def _fark(a: Tuple[List[int], List[float]], b: Tuple[List[int], List[float]]) -> Tuple[List[int], List[float]]:
    """İki faizin farkı, baz puan; ikincinin o güne kadarki son değeriyle. Birinin son günü ötekinden yeniyse son nokta ikisinin son değerleriyledir:
    tabloda yan yana duran iki faizin farkı, gösterilen farkla aynı çıkar."""
    f, g = bars.asof(a[0], a[1], 10), bars.asof(b[0], b[1], 10)
    z = [(d, (f(d) - g(d)) * 100) for d in list(a[0]) + list(b[0][bisect_right(b[0], a[0][-1]):] if a[0] else ()) if f(d) is not None and g(d) is not None]
    return [x for x, _ in z], [y for _, y in z]


def _enf(u: str) -> Tuple[Optional[float], str]:
    """Ülkenin son yıllık enflasyonu ve kaynağı."""
    k = {"TR": ("TUFE.Y", "TÜFE"), "US": ("USCPI.Y", "ABD TÜFE")}.get(u) or (("EZCPI.Y", "Avro Bölgesi TÜFE") if u in AVRO else None)
    x = _son(k[0]) if k else None
    return (x["v"], f"{k[1]}, {tr.month(x['d'] // 100)}") if x and x.get("v") is not None else (None, "")


@fn("WB", "Dünya faizleri", "Dünya", opt=("RT",), alias=("FAIZLER", "DUNYAFAIZ", "GOVY"), topics=("quotes",), refresh=120, desc="Ülkelerin devlet tahvili faizleri: vade vade düzey, baz puan değişim, Almanya ve ABD farkı, eğim, reel faiz", ex="WB")
def wb(c):
    """Fark = ülkenin faizi − ABD (ya da Almanya) faizi. Reel faiz = (1 + 10 yıllık faiz) ÷ (1 + son yıllık enflasyon) − 1. Türkiye satırı TL tahvillerin basit getirisidir; reel hesapta yıllık bileşiğe çevrilir."""
    U_ = _faizler()
    if not U_:
        raise NoData("Faiz kataloğu boş")
    sec = c.code[:2] if c.r and c.code[:2] in U_ else ""
    ts = [t for t in (2, 5, 10, 30) if sum(1 for u in U_.values() if t in u["v"]) >= 3]
    m = re.match(r"^[A-Z]{2}(\d+)Y$", c.code or "")
    v = int(c.opt("v", "Vade", [(str(t), f"{t} yıl") for t in ts], m[1] if m and int(m[1]) in ts else "10"))
    p = c.opt("p", "Değişim", DON, "w1")
    pl = dict(DON)[p]
    qs = {q["sym"]: q for q in quotes.many([s for u in U_.values() for s in u["v"].values()])}
    y = lambda u, t: (qs.get(U_[u]["v"].get(t) or "") or {}).get("px") if u in U_ else None
    if y("US", 10) is None and y("DE", 10) is None:
        raise NoData("Faizler henüz alınmadı", "Kotasyonlar arka planda indiriliyor; birazdan yenile.")
    H = {u: D.closes(x["v"][v], ago(years=6), weekly=True) for u, x in U_.items() if v in x["v"]}
    G = {u: _bp(*H[u], q=qs[U_[u]["v"][v]]) if H[u][0] else {"d1": (qs[U_[u]["v"][v]]["chg"] or 0) * 100 if qs[U_[u]["v"][v]]["chg"] is not None else None} for u in H}
    c.src("CNBC", max(q["d"] or 0 for q in qs.values()) or None, "", "en son ihraç edilen gösterge tahviller")
    ad = lambda u: U_[u]["ad"] + (" (TL)" if u == "TR" else "")
    # tablo
    qr = {r["sym"]: r for r in quote_rows([x["v"][v] for u, x in U_.items() if v in x["v"]])}
    rows = []
    for u, x in U_.items():
        e, src = _enf(u)
        y10, y2 = y(u, 10), y(u, 2)
        yb = bonds.compound(y10) if u == "TR" and y10 is not None else y10
        a = qr.get(x["v"].get(v)) or {}
        g = G.get(u, {})
        us, de = y("US", v), y("DE", v)
        own = y(u, v)
        rows.append({"u": U.cell(ad(u), cmd=(x["v"].get(v) or x["v"].get(10) or next(iter(x["v"].values()))) + " GP"), "grp": x["grp"], "y2": y2, "y5": y(u, 5), "y10": y10, "y30": y(u, 30), "d1": g.get("d1"), "w1": g.get("w1"), "m1": g.get("m1"), "m3": g.get("m3"), "ytd": g.get("ytd"), "y1": g.get("y1"),
                     "sl": (y10 - y2) * 100 if None not in (y10, y2) else None, "us": (own - us) * 100 if None not in (own, us) and u != "US" else None, "de": (own - de) * 100 if None not in (own, de) and u != "DE" else None,
                     "e": U.cell(e, src) if e is not None else None, "r": ((1 + yb / 100) / (1 + e / 100) - 1) * 100 if None not in (yb, e) else None, "pos": a.get("pos"), "s": a.get("s"), "ts": a.get("ts"), "_s": "hl" if u == sec else "b" if u == "TR" else "", "_u": u, "_v": own})
    GR = ["Türkiye", "ABD", "Amerika", "Avrupa", "Asya", "Afrika"]
    rows.sort(key=lambda r: (GR.index(r["grp"]) if r["grp"] in GR else 9, -(r["y10"] or 0)))
    for r in rows:
        r["grp"] = "Amerika" if r["grp"] == "ABD" else r["grp"]
    w = [G[u].get("w1") for u in G if G[u].get("w1") is not None]
    it = (y("IT", 10) - y("DE", 10)) * 100 if None not in (y("IT", 10), y("DE", 10)) else None
    cs, csn = bonds.country_spread(y("US", 10)) if y("US", 10) else (None, "")
    sl = lambda u: (y(u, 10) - y(u, 2)) * 100 if None not in (y(u, 10), y(u, 2)) else None
    d10 = lambda u: (qs[U_[u]["v"][10]]["chg"] or 0) * 100 if u in U_ and 10 in U_[u]["v"] and qs[U_[u]["v"][10]]["chg"] is not None else None
    out = [U.tiles([(n, y(u, 10), "n3", d10(u), "bp", None, f"{u}10Y GP") for u, n in (("US", "ABD 10 yıl, %"), ("DE", "Almanya 10 yıl, %"), ("UK", "İngiltere 10 yıl, %"), ("JP", "Japonya 10 yıl, %"), ("TR", "Türkiye 10 yıl, TL, %"))] +
                   [("İtalya − Almanya", it, "bp", "10 yıl; avro bölgesi riski", None, "Farkın açılması avro bölgesinde borç kaygısının arttığını gösterir"), ("Türkiye dolar primi", cs * 100 if cs is not None and csn != "varsayılan" else None, "bp", "Eurobond − ABD 10 yıl", None, f"7–13 yıl vadeli dolar Eurobond'ların medyan getirisi, {csn}", "EURO"),
                    ("Faizi artan", f"{sum(1 for x in w if x > 0)} / {len(w)}", "str", f"ülke, 1 hafta, {v} yıl")])]
    # çubuklar: Türkiye ölçeği bozduğu için dışarıda
    bs = [(r["_u"], U_[r["_u"]]["ad"], r["_v"], U_[r["_u"]]["v"][v] + " GP") for r in rows if r["_v"] is not None and r["_u"] != "TR"]
    bs.sort(key=lambda x: -x[2])
    vur = sec if sec and sec != "TR" else "US"
    cub = U.bars(f"{v} yıllık devlet tahvili faizi", [x[1] for x in bs], [{"name": U_[vur]["ad"], "v": [x[2] if x[0] == vur else None for x in bs], "color": "hot"}, {"name": "Öteki ülkeler", "v": [x[2] if x[0] != vur else None for x in bs], "color": 1}], f="pc", horiz=True, stack=True, cmds=[x[3] for x in bs],
                 note=f"Türkiye TL tahvili %{tr.fmt(y('TR', v), 2)}; ölçeği bozduğu için grafikte yok." if y("TR", v) else "")
    ch = [(r["_u"], U_[r["_u"]]["ad"], G.get(r["_u"], {}).get(p), U_[r["_u"]]["v"][v] + " GP") for r in rows if r["_v"] is not None and r["_u"] != "TR"]
    deg = _cubuk(f"Faiz değişimi, {tr.lower(pl)}, bp", ch, sec if sec != "TR" else "", U_[sec]["ad"] if sec else "", f="bp", art="Faizi artan", az="Faizi düşen")
    out.append(U.row(cub, deg))
    ana = [u for u in ([sec] if sec else []) + ["US", "DE", "UK", "JP", "FR", "CN"] if u in H and H[u][0]]
    ana = list(dict.fromkeys(ana))[:6]
    ren = {"US": 1, "DE": 2, "UK": 3, "JP": 4, "FR": 5, "CN": 6}
    if sec == "TR":                       # TL faizi ötekilerle aynı eksende onları düz çizgiye çevirir
        pd, pv, pn = politika(20111201)
        cz = U.line("Türkiye, TL tahviller ve politika faizi", [U.series(f"{t:g} yıllık", *_seyrek(*D.closes(s, 0, weekly=True)), color=i + 1) for i, (t, s) in enumerate(sorted(U_["TR"]["v"].items()))] + [U.series("Politika faizi", pd, pv, kind="step", color=4, dash=True)],
                    f="n2", range=1096, h=260, id="wbTR", note="Basit getiri, yüzde. Son 400 günden öncesi haftalık." + pn)
    else:
        cz = U.line(f"{v} yıllık faizler", [U.series(ad(u), *_seyrek(*D.closes(U_[u]["v"][v], 0, weekly=True)), color="ink" if u == sec else ren.get(u, 7)) for u in ana if u != "TR"], f="n2", range=1096, h=260, id=f"wb{v}{sec}", note="Yüzde. Son 400 günden öncesi haftalık.", olc="puan")
    av = []
    for i, u in enumerate(("IT", "ES", "FR", "PT", "GR")):
        if u in U_ and "DE" in U_ and 10 in U_[u]["v"]:
            z = _fark(D.closes(U_[u]["v"][10], 0, weekly=True), D.closes(U_["DE"]["v"][10], 0, weekly=True))
            if len(z[0]) > 60:
                x, k = _seyrek(*z)
                av.append(U.series(U_[u]["ad"], x, D.despike(k), color=i + 1))
    out.append(U.row(cz, U.line("Avro bölgesi: 10 yıllık faizin Almanya'ya farkı, bp", av, f="n0", range=1096, h=260, zero=True, id="avro", note="Fark, piyasanın o ülke için Almanya'ya göre istediği risk primidir. Kaynaktaki tek noktalık sıçramalar ayıklandı.") if av else None))
    bp = lambda k, l, tip: U.col(k, l, "bp", dec=0, tip=tip)
    for r in rows:                        # birim başlıkta: her hücrede "bp" yazınca dizüstü ekranında son sütun dışarıda kalıyor
        r.update({k: U.cell(r[k] if abs(r[k]) >= 0.5 else 0, f="chg") for k in [q for q, _ in DON] + ["sl", "us", "de"] if r[k] is not None})
    out.append(faizyol.ozet_tablo())
    out.append(U.table("Ülke ve vade tablosu: düzey yüzde, değişim ve fark baz puan", [U.col("u", "Ülke")] + [U.col(f"y{t}", f"{t} yıl", "pc", dec=3) for t in ts] + [bp(k, "Gün" if k == "d1" else l, f"{v} yıllık faizin değişimi, baz puan") for k, l in DON] +
                       [bp("sl", "10y − 2y", "Eğim. Eksi: kısa faiz uzun faizden yüksek, piyasa faiz indirimi bekliyor"), bp("us", "ABD farkı", f"{v} yıllık faizin ABD'ye farkı"), bp("de", "Almanya farkı", f"{v} yıllık faizin Almanya'ya farkı"),
                        U.col("e", "Enflasyon", "pc", dec=1), U.col("r", "Reel, 10y", "pct", tip="10 yıllık faizin son yıllık enflasyondan arındırılmışı"), U.col("pos", "52 hafta", "bar", dec=0, tip="0 dip, 100 zirve"), U.col("s", "40 gün", "spark")],
                       rows, group="grp", limit=60, search=False, csv="dunya-faiz", note=f"Değişim, fark, 52 hafta ve grafik sütunları {v} yıllık vade içindir. 1 bp = 0,01 puan. Enflasyon yalnız serisi olan ülkelerde var; avro ülkelerinde Avro Bölgesi TÜFE'si kullanılır. Türkiye'nin TL faizi basit getiridir." + (
                           " Gün sütunu boş olanlarda kaynağın bir önceki iş günü kaydı daha gelmedi." if any(r["_v"] is not None and r["d1"] is None for r in rows) else "")))
    return [x for x in out if x]


# --- GC ------------------------------------------------------------------------------------------------------
KIYAS_GUN = [("w1", "1 hafta önce", 7), ("m1", "1 ay önce", 30), ("y1", "1 yıl önce", 365)]
DURGUNLUK = (19800201, 19810801, 19900801, 20010401, 20080101, 20200301)      # ABD durgunluklarının ilk ayı (NBER)
TL_VADE = (0.25, 0.5, 1, 2, 3, 5, 7)
USD_VADE = (0.5, 1, 2, 3, 5, 7, 10, 15, 20)


def _bicim(s: float, l: float) -> str:
    """Eğrinin nasıl değiştiği. s ve l kısa ve uzun vadedeki değişim, bp."""
    k = l - s
    if abs(k) < 5:
        return "Eğri paralel kaydı" if max(abs(s), abs(l)) >= 5 else "Eğri belirgin biçimde değişmedi"
    ad = "Eğri dikleşti" if k > 0 else "Eğri yataylaştı"
    if s * l < 0 and min(abs(s), abs(l)) >= 2:
        return f"{ad}: kısa vadede faiz {'düştü' if s < 0 else 'yükseldi'}, uzun vadede {'yükseldi' if l > 0 else 'düştü'}"
    uc = "kısa" if abs(s) > abs(l) else "uzun"
    return f"{ad}: {uc} vadede faiz daha çok {'yükseldi' if (s if uc == 'kısa' else l) > 0 else 'düştü'}"


def _egri_piyasa(vs: Dict[float, str]) -> Tuple[Dict[str, List[Tuple[float, float]]], Dict[str, int], Dict[float, Tuple[List[int], List[float]]]]:
    """Kotasyonu olan vadelerin bugünkü ve geçmiş eğrileri. Her vade kendi son gününden geriye bakar."""
    H = {t: D.closes(s, 0, weekly=True) for t, s in vs.items()}
    H = {t: x for t, x in H.items() if len(x[0]) > 20}
    T = max((x[0][-1] for x in H.values()), default=0)
    E: Dict[str, List[Tuple[float, float]]] = {"": [(t, x[1][-1]) for t, x in sorted(H.items())]}
    G = {"": T}
    for k, _, _ in KIYAS_GUN:
        p = []
        for t, (d, v) in sorted(H.items()):
            b = D.periods(d, v, diff=True).get(k)
            if b is not None:
                p.append((t, v[-1] - b))
                G[k] = max(G.get(k, 0), D.base_day(d, k) or 0)
        E[k] = p
    return E, G, H


@fn("GC", "Getiri eğrisi", "Dünya", opt=("RT", "EUB", "BOND"), alias=("EGRILER", "GETIRIEGRISI", "YCRV"), topics=("quotes", "eod"), refresh=300, desc="ABD, Almanya, İngiltere, Japonya, Türkiye TL ve Türkiye dolar eğrisi: bugün, 1 hafta, 1 ay ve 1 yıl önce; eğim geçmişi ve başabaş enflasyon", ex="GC us")
def gc(c):
    """Eğim = uzun vadeli faiz − kısa vadeli faiz. Başabaş enflasyon = (1 + sabit getirili tahvilin faizi) ÷ (1 + enflasyona endeksli tahvilin reel faizi) − 1. Türkiye eğrileri tahvil fiyatlarına oturtulmuş yumuşak eğrilerdir."""
    F_ = {u: x for u, x in _faizler().items() if len(x["v"]) >= 3}
    ilk = [u for u in ("US", "DE", "UK", "JP") if u in F_] + [u for u in F_ if u not in ("US", "DE", "UK", "JP", "TR")]
    on = "US"
    if c.r:
        on = {"EUB": "USD", "BOND": "TR"}.get(c.r["kind"]) or (c.code[:2] if c.code[:2] in F_ or c.code[:2] == "TR" else "US")
    elif c.args:                          # "GC türkiye", "GC eurobond"
        on = next((k for k, w in (("USD", ("eurobond", "dolar", "usd")), ("TR", ("turkiye", "tl", "try"))) if any(tr.fold(a) in w for a in c.args)), on)
    u = c.opt("u", "Eğri", [(k, F_[k]["ad"]) for k in ilk] + [("TR", "Türkiye, TL"), ("USD", "Türkiye, dolar")], on)
    if u == "TR":
        return _gc_tl(c)
    if u == "USD":
        return _gc_usd(c)
    return _gc_piyasa(c, u, F_)


def _egri_blok(title: str, E: Dict[str, List[tuple]], G: Dict[str, int], ts: List[float], note: str = "", ek: Optional[List[dict]] = None, pts: Optional[List[dict]] = None, pn: str = "", smooth: bool = False) -> dict:
    """Eğri paneli (web/js/panels/dunya.js) için veri."""
    at = lambda p, t: next((y for x, y in p if abs(x - t) < 1e-6), None)
    r = lambda x: round(x, 4)
    lines = [{"n": f"Bugün ({tr.day(G[''])})" if G.get("") else "Bugün", "c": 1, "smooth": smooth, "p": [(r(a), r(b)) for a, b in E[""]]}]
    chg = []
    for i, (k, n, _) in enumerate(KIYAS_GUN):
        if E.get(k):
            lines.append({"n": n, "c": i + 2, "dash": k == "y1", "smooth": smooth and len(E[k]) > 5, "p": [(r(a), r(b)) for a, b in E[k]]})
            f = [(r(t), round((at(E[""], t) - at(E[k], t)) * 100, 1)) for t in ts if at(E[""], t) is not None and at(E[k], t) is not None]
            if f:
                chg.append({"n": n, "c": i + 2, "p": f})
    return U.custom("dunya", {"title": title, "note": note, "ticks": [(r(t), _vade(t)) for t in ts], "lines": lines + (ek or []), "chg": chg, "pts": pts or [], "pn": pn})


def _egri_tablo(E: Dict[str, List[tuple]], ts: List[float], gun: Optional[Dict[float, float]] = None, H: Optional[dict] = None, ek: Optional[Dict[float, dict]] = None, cols: Optional[List[dict]] = None, dec: int = 3) -> dict:
    at = lambda p, t: next((y for x, y in p if abs(x - t) < 1e-6), None)
    rows, bas = [], ago(years=1)
    for t in ts:
        y = at(E[""], t)
        if y is None:
            continue
        r = {"t": _vade(t), "y": y, "d1": (gun or {}).get(t)}
        for k, _, _ in KIYAS_GUN:
            z = at(E.get(k) or [], t)
            r[k] = (y - z) * 100 if z is not None else None
        if H and t in H:
            v = [b for a, b in zip(*H[t]) if a >= bas]
            r["pos"] = U.cell((y - min(v)) / (max(v) - min(v)) * 100, f"%{tr.fmt(min(v), 2)} – %{tr.fmt(max(v), 2)}") if v and max(v) > min(v) else None
        r.update((ek or {}).get(t) or {})
        rows.append(r)
    var = lambda k: any(r.get(k) is not None for r in rows)
    return U.table("Vadeye göre", [U.col("t", "Vade"), U.col("y", "Faiz", "pc", dec=dec)] + [U.col(k, l, "bp") for k, l in (("d1", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("y1", "1 yıl")) if var(k)] + ([U.col("pos", "1 yıl aralığı", "bar", dec=0, tip="Son bir yılın en düşüğü 0, en yükseği 100; üstüne gelince sınırlar görünür")] if H else []) + (cols or []), rows, nosort=True, search=False)


def _gc_piyasa(c, u: str, F_: dict):
    vs = F_[u]["v"] if u in F_ else {}
    E, G, H = _egri_piyasa(vs)
    if len(E.get("", ())) < 2:
        raise NoData("Bu ülkenin faiz geçmişi henüz indirilmedi", "Arka planda tamamlanıyor; ilerlemesi `SRC` ekranında.")
    ad, ts = F_[u]["ad"], [t for t, _ in E[""]]
    qs = {t: quotes.get(s) for t, s in vs.items()}
    gun = {t: q["chg"] * 100 for t, q in qs.items() if q["chg"] is not None}
    y = dict(E[""])
    c.src("CNBC", G[""], "", "ABD geçmişi: FRED" if u == "US" else "2023 öncesi haftalık")
    c.sub = ad
    kisa, uzun = (2 if 2 in y else min(y)), (10 if 10 in y else max(y))
    sl = _fark(H[uzun], H[kisa])
    s3 = _fark(H[10], H[0.25]) if 0.25 in H and 10 in H else None
    pr, w0 = D.pct_of(*D.weekly_only(*sl), 20)
    pol = _son({"US": "FEDFUNDS", "DE": "ECBRATE"}.get(u, "")) if u in ("US", "DE") else None
    poln = {"US": "Fed faizi", "DE": "ECB mevduat faizi"}.get(u, "")
    tip = f"2 yıllık faiz, piyasanın önümüzdeki iki yıl için beklediği {poln} yolunun ortalamasına yakındır. Eksi fark indirim, artı fark artırım beklentisi demektir"
    out = [U.tiles([(_vade(t), y[t], "n3", gun.get(t), "bp", None, vs[t] + " GP") for t in ([kisa, 5, uzun, 30] if 30 in y else [kisa, 5, uzun]) if t in y] +
                   [("10y − 2y" if (kisa, uzun) == (2, 10) else f"{_vade(uzun)} − {_vade(kisa)}", (y[uzun] - y[kisa]) * 100, "bp", f"{max(1, round(D.gun(w0, G['']) / 365))} yılın %{pr:.0f} diliminde" if pr is not None else None, None, "Eğim. Eksiyse kısa faiz uzundan yüksek: piyasa faiz indirimi bekliyor"),
                    ("10y − 3 ay", (y[10] - y[0.25]) * 100, "bp", "Fed'in izlediği eğim" if u == "US" else None) if 0.25 in y and 10 in y else None,
                    (f"2 yıl − {poln}", (y[2] - pol["v"]) * 100, "bp", f"%{tr.fmt(pol['v'], 2)}", None, tip) if pol and pol.get("v") is not None and 2 in y else None,
                    faizyol.karo({"US": "USA", "DE": "EURO", "UK": "GBR"}.get(u, ""))])]
    s = {k: ((y[kisa] - dict(E[k])[kisa]) * 100, (y[uzun] - dict(E[k])[uzun]) * 100) for k, _, _ in KIYAS_GUN if kisa in dict(E[k]) and uzun in dict(E[k])}
    yorum = [(f"Son {n.replace(' önce', '')}", U.cell(_bicim(*s[k]), f"{_vade(kisa)} {s[k][0]:+.0f} bp, {_vade(uzun)} {s[k][1]:+.0f} bp"), "str") for k, n, _ in KIYAS_GUN if k in s]
    out.append(U.row(_egri_blok(f"{ad} devlet tahvili eğrisi", E, G, ts, "Vade ekseni karekök ölçekli; kısa vadeler açık görünsün diye." + (" Bu ülkede katalogda yalnız " + str(len(ts)) + " vade var." if len(ts) < 5 else "")),
                     {"t": "stack", "blocks": [_egri_tablo(E, ts, gun, H), U.kv("Ne oldu?", yorum, cols=1) if yorum else None]}, w=(3, 2)))
    ss = [U.series(f"{_vade(uzun)} − {_vade(kisa)}", *_seyrek(*sl), color=1)] + ([U.series("10 yıl − 3 ay", *_seyrek(*s3), color=2)] if s3 else [])
    mk = [(x, "durgunluk", "mute") for x in DURGUNLUK if u == "US" and x > sl[0][0]]
    egim = U.line("Eğim geçmişi, bp", ss, f="n0", zero=True, h=250, range=0, id="egim" + u, marks=mk, note=("Dikey çizgiler ABD durgunluklarının başlangıcı (NBER). Hepsinden önceki iki yıl içinde eğri eksiye dönmüştü; ama her eksiye dönüş durgunluk getirmedi (örneğin 1998)." if u == "US" else "Eksi: kısa vadeli faiz uzun vadeliden yüksek."))
    sag = None
    if u == "US":
        n, r = D.closes("RT:US10Y", 20030101, weekly=True), D.closes("RT:US10YTIP", 20030101, weekly=True)
        b = [(a, x / 100) for a, x in zip(*_fark(n, r))]
        be = _son("USBE10") or {}
        if b:
            pb, _ = D.pct_of(*D.weekly_only(*map(list, zip(*b))), 20)
            e, _ = _enf("US")
            sag = U.line("ABD 10 yıllık faizin iki parçası", [U.series("Reel faiz (TIPS)", *_seyrek(*r), color=2), U.series("Başabaş enflasyon", *_seyrek(*map(list, zip(*b))), color=3)], f="n2", h=250, zero=True, range=0, id="usbe",
                         note=f"Başabaş enflasyon {tr.fmt(b[-1][1], 2)}: piyasanın önümüzdeki 10 yıl için fiyatladığı ortalama enflasyon (risk primi dahil), son 20 yılın %{pb:.0f} diliminde. Son yıllık enflasyon %{tr.fmt(e, 1) if e is not None else '–'}." + (f" Fed'in kendi serisi: {tr.fmt(be['v'], 2)}." if be.get("v") is not None else ""), olc="puan")
    elif 30 in H and 10 in H:
        z = _fark(H[30], H[10])
        k = _fark(H[10], D.closes("RT:US10Y", 20111201, weekly=True))
        sag = U.line(f"{ad}: 30y − 10y ve ABD farkı, bp", [U.series("30 yıl − 10 yıl", *_seyrek(*z), color=3), U.series("10 yıl, ABD'ye fark", *_seyrek(*k), color=4)], f="n0", zero=True, h=250, range=0, id="uz" + u, note="Bu ülkede enflasyona endeksli tahvil verisi katalogda yok; başabaş enflasyon hesaplanmıyor.")
    out.append(U.row(egim, sag))
    out.append(_ulke_egim(F_))
    return out


def _ulke_egim(F_: dict) -> dict:
    """Bütün eğrilerin eğimi yan yana."""
    rows = []
    for u, x in _faizler().items():
        if 2 not in x["v"] or 10 not in x["v"]:
            continue
        a, b = D.closes(x["v"][10], 0, weekly=True), D.closes(x["v"][2], 0, weekly=True)
        if not a[0] or not b[0]:
            continue
        d, v = _fark(a, b)
        if not d:
            continue
        g = D.periods(d, v, diff=True)
        p, _ = D.pct_of(*D.weekly_only(d, v), 15)
        rows.append({"u": U.cell(x["ad"] + (" (TL)" if u == "TR" else ""), cmd=f"GC u={u}" if u in F_ or u == "TR" else ""), "s": bars.asof(*b)(d[-1]), "l": bars.asof(*a)(d[-1]), "e": v[-1], "w1": g.get("w1"), "m1": g.get("m1"), "y1": g.get("y1"), "p": p, "ters": 100 * sum(1 for z in D.weekly_only(d, v)[1] if z < 0) / max(1, len(D.weekly_only(d, v)[1])), "sp": D.weekly_only(d, v)[1][-52:]})
    rows.sort(key=lambda r: r["e"])
    return U.table("Ülkelerin eğimi, 10 yıl − 2 yıl", [U.col("u", "Ülke"), U.col("s", "2 yıl", "pc", dec=2), U.col("l", "10 yıl", "pc", dec=2), U.col("e", "Eğim", "bp"), U.col("w1", "1 hafta", "bp"), U.col("m1", "1 ay", "bp"), U.col("y1", "1 yıl", "bp"), U.col("p", "15 yıllık yüzdelik", "bar", dec=0), U.col("ters", "Ters kaldığı süre", "pc", dec=0, tip="Eldeki geçmişte (çoğunda Aralık 2011'den, ABD'de 1980'den) eğimin eksi olduğu haftaların payı"), U.col("sp", "Seyir, 1 yıl", "spark")],
                   rows, nosort=True, search=False, note="Türkiye satırı gösterge tahvillerin basit getirileriyledir. Yüzdelik: bugünkü eğim geçmişin yüzde kaçından yüksek.")


def _izgara(a: float, b: float, ts: Tuple[float, ...]) -> Tuple[List[float], List[float]]:
    """Yumuşak eğri için noktalar (karekök aralıklı) ve gösterilecek vadeler."""
    v = [t for t in ts if a - 0.06 <= t <= b + 0.1]
    x, y = math.sqrt(a), math.sqrt(b)
    return sorted(set([round((x + (y - x) * i / 36) ** 2, 4) for i in range(37)] + [t for t in v if a <= t <= b])), [t for t in v if a <= t <= b]


def _gc_tl(c):
    ds = bonds.days()
    f = bonds.fit(ds[-1]) if ds else None
    if not f:
        raise NoData("Son bültende TL eğrisi çizecek kadar tahvil işlemi yok", "Borsa İstanbul borçlanma araçları bülteni arka planda indiriliyor.")
    T = ds[-1]
    c.src("Borsa İstanbul borçlanma araçları bülteni", T, "eod", f"{f.n} tahvil, ortalama sapma {tr.fmt(f.err, 0)} bp")
    c.sub = "Türkiye, TL"
    g, ts = _izgara(f.t0, f.t1, TL_VADE)
    if f.t1 >= 8 and ts[-1] < int(f.t1):          # BOND ekranındaki en uzun vadeyle aynı
        ts.append(int(f.t1))
    E: Dict[str, List[tuple]] = {"": [(t, f.par(t)) for t in sorted(set(g + ts))]}
    G = {"": T}
    for k, _, n in KIYAS_GUN:
        d = bonds.day_before(T, n)
        o = bonds.fit(d) if d and D.gun(d, T) <= n * 1.2 + 4 else None
        if o:
            E[k] = [(t, o.par(t)) for t in sorted(set(g + ts)) if o.t0 - 0.1 <= t <= o.t1 + 0.35]
            G[k] = d
    s2, s10 = D.closes("RT:TR2Y", 0, weekly=True), D.closes("RT:TR10Y", 0, weekly=True)
    if "y1" not in E and s2[0] and s10[0]:         # bülten geçmişi bir yıl geriye gitmiyorsa iki gösterge tahvil
        t1 = tr.ymd(tr.to_date(T) - dt.timedelta(days=365))
        a, b = bars.asof(*s2, 15)(t1), bars.asof(*s10, 15)(t1)
        if a and b:
            E["y1"] = [(2, bonds.compound(a)), (10, bonds.compound(b))]
    y, at = dict(E[""]), lambda k, t: dict(E.get(k) or []).get(t)
    dv = lambda k, t: (y[t] - at(k, t)) * 100 if t in y and at(k, t) is not None else None
    uz = ts[-1]
    pts = []
    for i, x in bonds.book().items():
        r = x["rows"][-1] if x["rows"] else None
        if x["typ"] in ("SABIT", "KUPONSUZ") and not x["sukuk"] and r and r[0] == T and r[4] is not None and f.t0 - 0.1 <= r[1] / 365 <= f.t1 + 0.1 and abs(r[4] - f.par(max(f.t0, min(f.t1, r[1] / 365)))) < 6:
            pts.append({"x": round(r[1] / 365, 3), "y": round(r[4], 3), "n": f"{i} · {tr.day(x['maturity'])}", "cmd": f"{i} BOND"})
    tl, pol, b12, b24 = _son("TLREF"), _son("POLITIKA"), _son("BEK12"), _son("BEK24")
    enf, _ = _enf("TR")
    out = [U.tiles([(_vade(t), y[t], "n2", dv("w1", t), "bp", "Eğriden okunan yıllık bileşik getiri; alttaki sayı 1 haftalık değişim") for t in (1, 2, 5, uz) if t in y] +
                   [(f"{_vade(uz)} − 2 yıl", (y[uz] - y[2]) * 100, "bp", "eğim", None, "Eksi: piyasa faizin gerilemesini bekliyor") if 2 in y and uz > 2 else None, ("Politika faizi", pol["v"], "n2", "basit", None, None, "POLITIKA GP") if pol else None,
                    ("Reel, 1 yıl", ((1 + y[1] / 100) / (1 + b12["v"] / 100) - 1) * 100 if 1 in y and b12 else None, "pct", "beklentiye göre", None, "1 yıllık tahvil getirisinin TCMB anketindeki 12 ay sonrası enflasyona göre reel karşılığı")])]
    yorum = [(f"Son {n.replace(' önce', '')}", _bicim(dv(k, 2), dv(k, uz)), "str") for k, n, _ in KIYAS_GUN if dv(k, 2) is not None and dv(k, uz) is not None]
    ek = {t: {"z": f.zero(t), "f": f.fwd(t, t + 1) if t + 1 <= f.t1 else None} for t in ts}
    not_ = "Çizgi, sabit kuponlu ve kuponsuz Hazine kâğıtlarının fiyatlarına oturtulan eğri; noktalar son bültendeki tahviller. Getiriler yıllık bileşik."
    if len(E.get("y1") or []) == 2:
        not_ += " Bülten geçmişi bir yıl geriye gitmediği için geçen yılın eğrisi yalnız 2 ve 10 yıllık gösterge tahvillerden çizildi."
    out.append(U.row(_egri_blok("TL verim eğrisi", E, G, ts, not_, pts=pts, pn="Son işlem", smooth=True),
                     {"t": "stack", "blocks": [_egri_tablo(E, ts, ek=ek, cols=[U.col("z", "Kuponsuz", "pc", dec=2, tip="Ara ödemesiz tek ödemeli kâğıdın getirisi"), U.col("f", "Sonraki 1 yıl", "pc", dec=2, tip="Eğrinin, bu vadenin bitiminden başlayan bir yıl için ima ettiği faiz; vade primi de içerir")], dec=2), U.kv("Ne oldu?", yorum, cols=1) if yorum else None]}, w=(3, 2)))
    sl = _fark(s10, s2) if s2[0] and s10[0] else ([], [])
    e10 = U.line("Eğim geçmişi: 10 yıl − 2 yıl, bp", [U.series("Eğim", *_seyrek(sl[0], D.despike(sl[1])), kind="area", color=1)], f="n0", zero=True, h=250, range=0, id="egimTR", note="Gösterge tahvillerin basit getirileriyle (CNBC). Eksi eğim, yüksek enflasyonun ve faizin gerileyeceği beklentisidir.") if sl[0] else None
    # başabaş enflasyon
    bb = []
    lim = ds[-23] if len(ds) > 23 else ds[0]
    for i, x in bonds.book().items():
        r = next((r for r in reversed(x["rows"]) if r[3] is not None and r[4] is not None), None) if x["typ"] == "TUFE" else None
        if r and r[0] >= lim and r[1] > 180:
            q = bonds.fit(r[0])
            n = q.par(r[1] / 365) if q and r[1] / 365 <= q.t1 + 0.1 else None
            bb.append({"i": U.cell(i, cmd=f"{i} BOND"), "m": x["maturity"], "r": r[4], "n": n, "b": ((1 + n / 100) / (1 + r[4] / 100) - 1) * 100 if n is not None else None, "d": r[0], "vol": sum(z[5] for z in x["rows"] if z[0] >= lim)})
    bb = sorted(sorted(bb, key=lambda r: -r["vol"])[:8], key=lambda r: r["m"])
    out.append(U.row(e10, U.table("Başabaş enflasyon", [U.col("i", "TÜFE'ye endeksli"), U.col("m", "Vade", "date"), U.col("r", "Reel getiri", "pc", dec=2), U.col("n", "Aynı vadede nominal", "pc", dec=2), U.col("b", "Başabaş", "pc", dec=2, tip="Enflasyon vade sonuna kadar ortalama bunun üstünde olursa TÜFE'li, altında olursa sabit faizli tahvil kazandırır"), U.col("d", "Son işlem", "date")], bb, nosort=True, search=False,
                                                   empty="Son bir ayda işlem gören TÜFE'ye endeksli tahvil yok", note="Kıyas için TCMB anketi: 12 ay sonrası " + (f"%{tr.fmt(b12['v'], 1)}" if b12 else "–") + ", 24 ay sonrası " + (f"%{tr.fmt(b24['v'], 1)}" if b24 else "–") + (f"; son yıllık TÜFE %{tr.fmt(enf, 1)}" if enf is not None else "") + ". Bütün tahviller: BOND")))
    out.append(_ulke_egim(_faizler()))
    return out


def _gc_usd(c):
    ds = bonds.eb_days()
    if not ds:
        raise NoData("Eurobond fiyatları henüz alınmadı", "Hazine Eurobond listesi arka planda indiriliyor.")
    T = ds[-1]
    al = lambda d: sorted((b["years"], b["yld"], i, b) for i, b in bonds.eb_on(d).items() if b["ccy"] == "USD" and b.get("yld") is not None and b["years"] > 0.2)
    p = al(T)
    f = bonds.smooth([(a, b) for a, b, _, _ in p])
    if not f:
        raise NoData("Eğri çizecek kadar dolar Eurobond fiyatı yok")
    c.src("Ziraat Bankası", T, "eod", f"{len(p)} dolar tahvilinin satış getirisi")
    c.sub = "Türkiye, dolar"
    a, b = p[0][0], p[-1][0]
    g, ts = _izgara(a, b, USD_VADE)
    E: Dict[str, List[tuple]] = {"": [(t, f(t)) for t in sorted(set(g + ts))]}
    G = {"": T}
    for k, _, n in KIYAS_GUN:
        d = bonds.near_day(ds, T, n)
        q = bonds.smooth([(x, y) for x, y, _, _ in al(d)]) if d else None
        if q:
            E[k] = [(t, q(t)) for t in sorted(set(g + ts))]
            G[k] = d
    us = [(t, v) for t, v in ((t, bars.asof(*D.closes("RT:" + s, ago(days=60)), 12)(T)) for t, s in bonds.CURVES["USD"]) if v is not None and t >= a - 0.3]
    fu = stats.curve(us) if len(us) > 2 else (lambda t: None)
    ek = [{"n": "ABD tahvili", "c": 6, "p": us}] if us else []
    y = dict(E[""])
    pts = [{"x": round(x, 3), "y": round(v, 3), "n": f"{i} · {tr.day(tr.ymd(tr.to_date(T) + dt.timedelta(days=round(x * 365.25))))}", "cmd": f"{i} EURO"} for x, v, i, _ in p]
    sp = {t: {"us": fu(t), "s": (y[t] - fu(t)) * 100 if fu(t) is not None else None} for t in ts}
    cs, csn = bonds.country_spread(fu(10)) if fu(10) else (None, "")
    out = [U.tiles([(_vade(t), y[t], "n2", sp[t]["s"], "bp", "Eğriden okunan getiri; alttaki sayı aynı vadeli ABD tahviline farkı") for t in (2, 5, 10, 20) if t in y and t in sp] +
                   [("Ülke primi", cs * 100 if cs is not None and csn != "varsayılan" else None, "bp", "7–13 yıl medyanı − ABD 10 yıl", None, csn, "EURO"), ("10 yıl − 2 yıl", (y[10] - y[2]) * 100 if 10 in y and 2 in y else None, "bp", "eğim")])]
    out.append(U.row(_egri_blok("Türkiye dolar Eurobond eğrisi", E, G, ts, "Çizgi tahvil getirilerine oturtulan eğri; noktalar tahviller. ABD çizgisiyle aradaki açıklık ülke primidir.", ek=ek, pts=pts, pn="Tahviller", smooth=True),
                     _egri_tablo(E, ts, ek=sp, cols=[U.col("us", "ABD", "pc", dec=2), U.col("s", "Fark", "bp", tip="Aynı vadeli ABD tahviline göre: ülke primi")], dec=2), w=(3, 2)))
    h = []
    fu10 = bars.asof(*D.closes("RT:US10Y", 0, weekly=True), 10)
    for d in ds:
        m = stats.median([v for x, v, _, _ in al(d) if 7 <= x <= 13])
        if m is not None and fu10(d) is not None:
            h.append((d, m, fu10(d), (m - fu10(d)) * 100))
    if len(h) >= 4:
        out.append(U.row(U.line("Ülke primi: 7–13 yıl Eurobond medyanı − ABD 10 yıl, bp", [U.series("Fark", [x[0] for x in h], [x[3] for x in h], kind="area", color=1)], f="n0", h=230, range=0, id="ulkeprimi"),
                         U.line("Getirinin parçaları", [U.series("Türkiye, dolar", [x[0] for x in h], [x[1] for x in h], color=1), U.series("ABD 10 yıl", [x[0] for x in h], [x[2] for x in h], color=6)], f="n2", h=230, range=0, id="parca")))
    else:
        out.append(U.note(f"Eurobond listesinin geçmişi yeni birikiyor: depoda {len(ds)} gün var. 1 hafta, 1 ay ve 1 yıl öncesinin eğrileri o günler tamamlandıkça çizilir. Tek tek tahviller, avro tahvilleri ve TL tahville kıyas `EUB` ekranında."))
    out.append(_ulke_egim(_faizler()))
    return out


# --- COT -----------------------------------------------------------------------------------------------------
# ürün: (küme, fiyat ifadesi, bir sözleşmenin fiyatla çarpanı [dolar], fiyat ekranı). Tahvilde çarpan nominal tutardır.
URUN = {"GOLD": ("Metal", "XAUUSD", 100, "XAUUSD"), "SILVER": ("Metal", "XAGUSD", 5000, "XAGUSD"), "COPPER": ("Metal", "HG1", 25000, "HG1"), "PLATINUM": ("Metal", "XPTUSD", 50, "XPTUSD"), "WTI": ("Enerji", "WTI", 1000, "WTI"), "NATGAS": ("Enerji", "NG1", 10000, "NG1"),
        "WHEAT": ("Tarım", "W1", 50, "W1"), "CORN": ("Tarım", "C1", 50, "C1"), "SOYBEANS": ("Tarım", "S1", 50, "S1"), "COFFEE": ("Tarım", "KC1", 375, "KC1"), "SUGAR": ("Tarım", "SB1", 1120, "SB1"), "COTTON": ("Tarım", "CT1", 500, "CT1"),
        "SP500": ("Endeks", "SPX", 50, "SPX"), "NASDAQ": ("Endeks", "NDX", 20, "NDX"), "VIX": ("Endeks", "VIX", 1000, "VIX"), "UST2": ("Faiz", "US2Y", 200000, "US2Y"), "UST10": ("Faiz", "US10Y", 100000, "US10Y"), "BITCOIN": ("Kripto", "BTCUSD", 5, "BTCUSD"),
        "EURO FX": ("Döviz", "EURUSD", 125000, "EURUSD"), "BRITISH POUND": ("Döviz", "GBPUSD", 62500, "GBPUSD"), "JAPANESE YEN": ("Döviz", "100/USDJPY", 125000, "USDJPY"), "SWISS FRANC": ("Döviz", "1/USDCHF", 125000, "USDCHF"), "MEXICAN PESO": ("Döviz", "100/USDMXN", 5000, "USDMXN"), "USD INDEX": ("Döviz", "DXY", 1000, "DXY")}
COT_SEM = {"GC1": "GOLD", "GRAMALTIN": "GOLD", "SI1": "SILVER", "GRAMGUMUS": "SILVER", "PL1": "PLATINUM", "BRENT": "WTI", "RB1": "WTI", "HO1": "WTI", "ES1": "SP500", "SPXEW": "SP500", "NQ1": "NASDAQ", "IXIC": "NASDAQ", "VVIX": "VIX", "BTCTRY": "BITCOIN", "EURTRY": "EURO FX", "GBPTRY": "BRITISH POUND"}
_cot_mem: dict = {}


def _cot(c) -> Dict[str, List[dict]]:
    v = c.cached("cot:all", 6 * 3600, D.cot_all)
    k = (id(v), len(v), max(x["d"][-1] for x in v.values()))
    if _cot_mem.get("k") != k:
        _cot_mem.update(k=k, v={u: [dict(zip(D.COT_KEYS, r)) for r in zip(*[x[s] for s in D.COT_KEYS])] for u, x in v.items()})
    return _cot_mem["v"]


def _cot_fiyat(u: str) -> Tuple[List[int], List[float]]:
    e = URUN[u][1]
    if u == "PLATINUM" and inst.get("CMD:PL1"):
        e = "PL1"
    return D.formula(e, 20190101, weekly=True)


def _cot_takvim(d: int) -> str:
    n = D.gun(d, cal.today())
    return f"Son rapor {tr.day(d)} kapanışını gösteriyor ({n} gün önce). CFTC 16 Aralık 2026'dan beri haftada iki kez yayımlıyor: pazartesi verisi çarşamba, çarşamba verisi cuma, New York saatiyle 15.30'da. Öncesinde salı verisi cuma günü çıkardı. ABD tatillerinde gecikir; rapordan sonraki fiyat hareketi bu sayılarda yoktur."


@fn("COT", "Vadeli pozisyonlar", "Dünya", opt=("CMD", "FX", "W", "RT", "CRY"), alias=("CFTC", "POZISYON"), refresh=3600, desc="ABD vadeli piyasalarında fonların ve büyük spekülatörlerin net pozisyonu: haftalık değişim, 3 yıllık yüzdelik, aşırı uçlar ve sonrasında fiyat", ex="XAUUSD COT")
def cot(c):
    """Net pozisyon = ticari olmayanların (fonlar ve büyük spekülatörler) uzun − kısa sözleşme sayısı. Ticariler korunma için işlem yapan üretici, tüketici ve bankalardır; genellikle ters taraftadır."""
    ters = {x[3]: u for u, x in URUN.items()}
    s = ""
    if c.r:
        s = ters.get(c.code) or COT_SEM.get(c.code) or ""
        if not s:
            raise NoData(f"{c.r['name']} için CFTC raporu yok", "Rapor ABD vadeli piyasalarındaki belli ürünleri kapsar. Hepsi için: COT")
    g = c.opt("g", "Küme", [("", "Hepsi")] + [(x, x) for x in ("Metal", "Enerji", "Tarım", "Döviz", "Endeks", "Faiz", "Kripto")], "") if not s else ""
    u = c.opt("u", "Ürün", [("", "Liste")] + [(k, world.COT[k][1]) for k in URUN], s) or s
    R = _cot(c)
    S = {k: D.cot_stats(R[k]) for k in URUN if k in R}
    S = {k: v for k, v in S.items() if v}
    if not S:
        raise NoData("CFTC raporu okunamadı")
    c.src("CFTC", max(x["d"] for x in S.values()), "eod", "vadeli işlem, eski biçim rapor")
    return _cot_urun(c, u, R, S) if u in S else _cot_liste(c, g, S)


def _cot_liste(c, g: str, S: Dict[str, dict]):
    ks = [k for k in URUN if k in S and (not g or URUN[k][0] == g)]
    rows, KG = [], ("Metal", "Enerji", "Tarım", "Döviz", "Endeks", "Faiz", "Kripto")
    for k in ks:
        x, (grp, e, mult, sym) = S[k], URUN[k]
        d, v = _cot_fiyat(k)
        px, faiz = v[-1] if v else None, grp == "Faiz"
        deg = D.periods(d, v, diff=faiz) if v else {}
        rows.append({"k": U.cell(world.COT[k][1], cmd=f"{sym} COT"), "grp": grp, "net": x["net"], "chg": x["chg"], "chg4": x["chg4"], "op": x["oi_pct"], "p": U.cell(x["pct"], "Uçta" if x["pct"] >= 95 or x["pct"] <= 5 else "", "hot" if x["pct"] >= 95 or x["pct"] <= 5 else ""),
                     "l": x["long"], "s": x["short"], "com": x["com"], "oi": x["oi"], "val": x["net"] * mult * (1 if faiz else px) if px or faiz else None, "px": U.cell(tr.fmt(px, 4 if grp == "Döviz" and k != "USD INDEX" else 2), cmd=f"{sym} GP") if px else None, "pw": None if faiz else deg.get("w1"), "sp": x["wv"][-52:]})
    rows.sort(key=lambda r: (KG.index(r["grp"]), -(r["oi"] or 0)))
    hi, lo = [k for k in S if S[k]["pct"] >= 95], [k for k in S if S[k]["pct"] <= 5]
    w = sorted((k for k in S if S[k]["chg_oi"] is not None), key=lambda k: S[k]["chg_oi"])
    ad = lambda k: world.COT[k][1]
    d = max(x["d"] for x in S.values())
    out = [U.tiles([("Rapor günü", d, "date", f"{D.gun(d, cal.today())} gün önce"), ("Aşırı uzun", len(hi), "int", ", ".join(map(ad, hi)) or "yok", None, "Net pozisyon son 3 yılın en yüksek %5'inde: kalabalık alım. Haber ters gelirse satış hızlı olur"), ("Aşırı kısa", len(lo), "int", ", ".join(map(ad, lo)) or "yok", None, "Net pozisyon son 3 yılın en düşük %5'inde: kalabalık satış. Kısa kapatma yükselişi hızlandırabilir"),
                    ("Haftanın en çok alınanı", ad(w[-1]), "str", S[w[-1]]["chg_oi"], "pct", "Net değişimin açık pozisyona oranı"), ("Haftanın en çok satılanı", ad(w[0]), "str", S[w[0]]["chg_oi"], "pct", "Net değişimin açık pozisyona oranı")])]
    cmd = lambda k: f"{URUN[k][3]} COT"
    uc = sorted(ks, key=lambda k: -S[k]["pct"])
    ek = lambda k: S[k]["pct"] >= 95 or S[k]["pct"] <= 5
    out.append(U.row(U.bars("Net pozisyonun 3 yıllık yüzdeliği", [ad(k) for k in uc], [{"name": "Aşırı uç", "v": [S[k]["pct"] if ek(k) else None for k in uc], "color": "hot"}, {"name": "Olağan", "v": [S[k]["pct"] if not ek(k) else None for k in uc], "color": 1}], f="n0", horiz=True, stack=True, cmds=[cmd(k) for k in uc], refs=[(50, "medyan")], note="0: son 3 yılın en çok satılmış hâli, 100: en çok alınmış hâli."),
                     _cubuk("Bir haftada net alım, açık pozisyonun yüzdesi", [(k, ad(k), S[k]["chg_oi"], cmd(k)) for k in ks], art="Net alım", az="Net satış")))
    G1 = "Fonlar ve büyük spekülatörler"
    out.append(U.table("Fonların ve büyük spekülatörlerin net pozisyonu, sözleşme", [U.col("k", "Ürün"), U.col("net", "Net", "int", tone=True, top=G1), U.col("chg", "1 hafta", "chg", dec=0, top=G1), U.col("chg4", "4 hafta", "chg", dec=0, top=G1), U.col("op", "Net ÷ açık poz.", "pct", dec=1, top=G1), U.col("p", "Yüzdelik, 3 yıl", "bar", dec=0, top=G1), U.col("l", "Uzun", "int", top=G1), U.col("s", "Kısa", "int", top=G1), U.col("com", "Ticari net", "int", tip="Üretici ve tüccarların net pozisyonu"), U.col("oi", "Açık pozisyon", "int"),
                                                               U.col("val", "Net, dolar", "big", tip="Net sözleşme × sözleşme büyüklüğü × güncel fiyat; tahvilde nominal tutar"), U.col("px", "Son", al="r", top="Fiyat"), U.col("pw", "1 hafta", "pct", top="Fiyat"), U.col("sp", "Net, 1 yıl", "spark")],
                       rows, group="grp", limit=60, search=False, csv="cot", note=_cot_takvim(d) + " Yen, frank ve pezo sözleşmeleri o paranın dolar değeri üzerinedir: net alım, paranın değer kazanacağı beklentisidir."))
    return out


def _cot_urun(c, u: str, R: Dict[str, List[dict]], S: Dict[str, dict]):
    x, ad, (grp, e, mult, sym), rs = S[u], world.COT[u][1], URUN[u], R[u]
    faiz = grp == "Faiz"
    c.sub = ad
    d, v = _cot_fiyat(u)
    f = bars.asof(d, v) if v else (lambda q: None)
    px = v[-1] if v else None
    kor, n = D.step_corr(x["wd"], x["wv"], d, v, inv=faiz) if v else (None, 0)
    isa = lambda n_: None if n_ is None else ("+" if n_ > 0 else "") + tr.fmt(n_, 0)
    uc = f"Fonlar ve büyük spekülatörler son 3 yılın en kalabalık {'alım' if x['pct'] >= 95 else 'satış'} pozisyonunda." if x["pct"] >= 95 or x["pct"] <= 5 else ""
    out = [U.tiles([("Net pozisyon", x["net"], "int", "uzun − kısa, sözleşme", None, None, None), ("1 haftada", isa(x["chg"]), "str", tr.day(x["prev_d"]) + " raporuna göre" if x["prev_d"] else None), ("4 haftada", isa(x["chg4"]), "str"), ("3 yıllık yüzdelik", x["pct"], "n0", _yer(x["pct"])), ("Net ÷ açık pozisyon", x["oi_pct"], "pct"),
                    ("Uzun ÷ kısa", x["long"] / x["short"] if x["short"] else None, "n2", "sözleşme oranı"), ("Net değeri, dolar", x["net"] * mult * (1 if faiz else px) if px or faiz else None, "big", "nominal" if faiz else "güncel fiyatla"), ("Faiz", px, "n2", (D.periods(d, v, diff=True).get("w1") or 0) * 100 if v else None, "bp", "Alttaki sayı 1 haftalık değişim", f"{sym} GP") if faiz else ("Fiyat", px, "px", D.periods(d, v).get("w1") if v else None, "pct", "Alttaki sayı 1 haftalık değişim", f"{sym} GP")])]
    if uc:
        out.append(U.note(uc + " Kalabalık pozisyon tek başına dönüş işareti değildir; ters bir haberde hareketi büyütür."))
    k0 = x["wd"][0]
    ser = lambda a, b: U.thin(*D.weekly_only([r["d"] for r in rs], [r[a] - r[b] for r in rs]), 900)
    fd = [(a, b) for a, b in zip(*_seyrek(d, v)) if a >= k0]
    out.append(U.row(U.line(f"{ad}: net pozisyon, sözleşme", [U.series("Fonlar ve büyük spekülatörler", *ser("nc_long", "nc_short"), color=1), U.series("Ticariler", *ser("c_long", "c_short"), color=2), U.series("Küçük yatırımcı", *ser("nr_long", "nr_short"), color=3)], f="big", zero=True, h=270, range=1096, id="cotn",
                            note="CFTC'nin ayrımı: “ticari olmayan” (fonlar ve büyük spekülatörler), korunma için işlem yapan “ticari” ve raporlama eşiğinin altında kalan küçük hesaplar. Üçünün toplamı sıfırdır."),
                     U.line(f"{ad}: fiyat" if not faiz else f"{ad}: faiz", [U.series({"100/USDJPY": "100 yen, dolar", "1/USDCHF": "1 frank, dolar", "100/USDMXN": "100 pezo, dolar"}.get(e, ad), [a for a, _ in fd], [b for _, b in fd], kind="area", color=4)], f="px", h=270, range=1096, id="cotp",
                            note="Tahvilde fiyat faizin tersine gider: net alım, faizin düşeceği beklentisidir." if faiz else "") if fd else None))
    # uçlardan sonra
    ev = D.after_extreme(x["wd"], x["wv"], f, diff=faiz) if v else None
    blok = []
    if ev:
        er = [{"k": n2, "n": ev[k]["n"], "a": ev[k][28], "b": ev[k][91], "son": ", ".join(f"{q // 100 % 100:02d}.{q // 10000}" for q, _ in ev[k]["ev"][-4:]) or "–"} for k, n2 in (("hi", "Aşırı uzun"), ("lo", "Aşırı kısa"))]
        blok.append(U.table(f"Aşırı uçtan sonra {'faiz' if faiz else 'fiyat'}, medyan", [U.col("k", "Durum"), U.col("n", "Olay", "int"), U.col("a", "4 hafta", "bp" if faiz else "pct"), U.col("b", "13 hafta", "bp" if faiz else "pct"), U.col("son", "Son olaylar")], er, nosort=True, search=False,
                            note=f"O günkü 3 yıllık yüzdelik 95'in üstüne ya da 5'in altına geldiğinde; {tr.day(x['wd'][0])} sonrası, ilk üç yıl yalnız ölçü için. Olay sayısı az, bu bir tahmin değil."))
    blok.append(U.kv("Fiyatla ilişkisi", [("Haftalık korelasyon", kor, "n2", f"{n} hafta: net pozisyondaki değişim ile fiyat değişimi aynı yönde ne kadar gidiyor" + (" (faizin tersi)" if faiz else "")), ("3 yılın en yükseği", x["hi"], "int", tr.day(x["hi_d"])), ("3 yılın en düşüğü", x["lo"], "int", tr.day(x["lo_d"])), ("Uzun", x["long"], "int"), ("Kısa", x["short"], "int"), ("Açık pozisyon", x["oi"], "int"), ("Ticari net", x["com"], "int"), ("Küçük yatırımcı net", x["small"], "int")], cols=2))
    son = []
    for i in range(len(rs) - 1, max(0, len(rs) - 13), -1):
        a, b = rs[i], rs[i - 1]
        n1, n0 = a["nc_long"] - a["nc_short"], b["nc_long"] - b["nc_short"]
        son.append({"d": a["d"], "l": a["nc_long"], "s": a["nc_short"], "n": n1, "c": n1 - n0, "cl": a["nc_long"] - b["nc_long"], "cs": a["nc_short"] - b["nc_short"], "oi": a["oi"], "p": f(a["d"])})
    out.append(U.row(U.table("Son raporlar", [U.col("d", "Rapor günü", "date", al="l"), U.col("n", "Net", "int"), U.col("c", "Değişim", "chg", dec=0, tip="Bir önceki rapora göre"), U.col("cl", "Uzunda", "chg", dec=0), U.col("cs", "Kısada", "chg", dec=0), U.col("oi", "Açık pozisyon", "int"), U.col("p", "Faiz" if faiz else "Fiyat", "px")], son, nosort=True, search=False), {"t": "stack", "blocks": blok}, w=(3, 2)))
    out.append(U.note("\n".join([_cot_takvim(x["d"])] + ([] if c.code in ("", sym) or not c.r else [f"{c.r['name']} için ayrı rapor yok; en yakın ürün {ad} gösteriliyor."]))))
    return out

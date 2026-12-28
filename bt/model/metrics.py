"""Temel oranlar. Katalog tek yerde: ad, birim, yön, formül. Ekran, tarayıcı, karşılaştırma ve alarm aynı hesabı kullanır."""
from __future__ import annotations

import datetime as dt
from bisect import bisect_right
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from . import bars, ca, fin, inst, quotes

S, B, I, K = "XI_29", "UFRS", "UFRS_K", "XI_29K"
ALL = (S, B, I, K)
TAX = 0.25

# kod: (ad, grup, birim, yön, formül, uygulanan şablonlar). birim: x, %, tl, big, gün, puan
CAT: Dict[str, tuple] = {
    "mcap": ("Piyasa değeri", "Değerleme", "big", 0, "Fiyat × toplam pay sayısı", ALL),
    "ev": ("Firma değeri", "Değerleme", "big", 0, "Piyasa değeri + net borç + azınlık payları", (S,)),
    "fk": ("F/K", "Değerleme", "x", -1, "Piyasa değeri ÷ son 12 ay ana ortaklık net kârı", ALL),
    "pddd": ("PD/DD", "Değerleme", "x", -1, "Piyasa değeri ÷ ana ortaklık özkaynağı", ALL),
    "fd_favok": ("FD/FAVÖK", "Değerleme", "x", -1, "Firma değeri ÷ son 12 ay FAVÖK", (S,)),
    "fd_satis": ("FD/Satış", "Değerleme", "x", -1, "Firma değeri ÷ son 12 ay satış", (S,)),
    "fs": ("F/S", "Değerleme", "x", -1, "Piyasa değeri ÷ son 12 ay satış", (S, K)),
    "pfcf": ("F/SNA", "Değerleme", "x", -1, "Piyasa değeri ÷ son 12 ay serbest nakit akımı", (S,)),
    "fcfy": ("SNA verimi", "Değerleme", "%", 1, "Son 12 ay serbest nakit akımı ÷ piyasa değeri", (S,)),
    "ey": ("Kazanç verimi", "Değerleme", "%", 1, "Son 12 ay net kâr ÷ piyasa değeri", ALL),
    "dy": ("Temettü verimi", "Değerleme", "%", 1, "Son 12 ayda ödenen brüt temettü ÷ fiyat", ALL),
    "roe": ("ROE", "Kârlılık", "%", 1, "Son 12 ay net kâr ÷ ortalama özkaynak", ALL),
    "roa": ("ROA", "Kârlılık", "%", 1, "Son 12 ay net kâr ÷ ortalama aktif", ALL),
    "roic": ("ROIC", "Kârlılık", "%", 1, "FVÖK × (1 − %25) ÷ ortalama yatırılan sermaye (özkaynak + finansal borç − nakit)", (S,)),
    "gm": ("Brüt marj", "Kârlılık", "%", 1, "Son 12 ay brüt kâr ÷ satış", (S,)),
    "ebitm": ("FVÖK marjı", "Kârlılık", "%", 1, "Son 12 ay esas faaliyet kârı ÷ satış", (S,)),
    "ebitdam": ("FAVÖK marjı", "Kârlılık", "%", 1, "Son 12 ay FAVÖK ÷ satış", (S,)),
    "nm": ("Net marj", "Kârlılık", "%", 1, "Son 12 ay net kâr ÷ gelir", ALL),
    "fcfm": ("SNA marjı", "Kârlılık", "%", 1, "Son 12 ay serbest nakit akımı ÷ satış", (S,)),
    "g_rev": ("Satış büyümesi (reel)", "Büyüme", "%", 1, "Son 12 ay ÷ önceki 12 ay, aynı alım gücüyle", ALL),
    "g_ebitda": ("FAVÖK büyümesi (reel)", "Büyüme", "%", 1, "Son 12 ay ÷ önceki 12 ay, aynı alım gücüyle", (S,)),
    "g_net": ("Net kâr büyümesi (reel)", "Büyüme", "%", 1, "Son 12 ay ÷ önceki 12 ay, aynı alım gücüyle", ALL),
    "gq_rev": ("Çeyrek satış büyümesi (reel)", "Büyüme", "%", 1, "Son çeyrek ÷ geçen yılın aynı çeyreği, aynı alım gücüyle", ALL),
    "gq_ebitda": ("Çeyrek FAVÖK büyümesi (reel)", "Büyüme", "%", 1, "Son çeyrek ÷ geçen yılın aynı çeyreği, aynı alım gücüyle", (S,)),
    "gq_net": ("Çeyrek net kâr büyümesi (reel)", "Büyüme", "%", 1, "Son çeyrek ÷ geçen yılın aynı çeyreği, aynı alım gücüyle", ALL),
    "g_eq": ("Özkaynak büyümesi (reel)", "Büyüme", "%", 1, "Özkaynak ÷ bir yıl önceki, aynı alım gücüyle", ALL),
    "cr": ("Cari oran", "Sağlamlık", "x", 1, "Dönen varlıklar ÷ kısa vadeli yükümlülükler", (S,)),
    "qr": ("Asit test", "Sağlamlık", "x", 1, "(Dönen varlıklar − stoklar) ÷ kısa vadeli yükümlülükler", (S,)),
    "lev": ("Kaldıraç", "Sağlamlık", "%", -1, "Toplam yükümlülük ÷ toplam varlık", (S,)),
    "de": ("Borç/özkaynak", "Sağlamlık", "%", -1, "Finansal borç ÷ özkaynak", (S,)),
    "nde": ("Net borç/FAVÖK", "Sağlamlık", "x", -1, "(Finansal borç − nakit − kısa vadeli finansal yatırım) ÷ son 12 ay FAVÖK", (S,)),
    "nd": ("Net borç", "Sağlamlık", "big", -1, "Finansal borç − nakit − kısa vadeli finansal yatırım", (S,)),
    "icr": ("Faiz karşılama", "Sağlamlık", "x", 1, "Son 12 ay FVÖK ÷ finansman gideri (net parasal pozisyon dahil)", (S,)),
    "z": ("Altman Z″", "Sağlamlık", "puan", 1, "3,25 + 6,56·işletme sermayesi/aktif + 3,26·birikmiş kâr/aktif + 6,72·FVÖK/aktif + 1,05·özkaynak/borç. 5,85 üstü güvenli, 4,35 altı riskli", (S,)),
    "f": ("Piotroski F", "Sağlamlık", "puan", 1, "Dokuz sınamadan geçilenlerin sayısı: kârlılık, nakit, borç, likidite, marj, devir hızı", (S,)),
    "at": ("Aktif devir hızı", "Etkinlik", "x", 1, "Son 12 ay satış ÷ ortalama aktif", (S,)),
    "dio": ("Stok süresi", "Etkinlik", "gün", -1, "Ortalama stok ÷ satış maliyeti × 365", (S,)),
    "dso": ("Alacak süresi", "Etkinlik", "gün", -1, "Ortalama ticari alacak ÷ satış × 365", (S,)),
    "dpo": ("Borç ödeme süresi", "Etkinlik", "gün", 0, "Ortalama ticari borç ÷ satış maliyeti × 365", (S,)),
    "ccc": ("Nakit döngüsü", "Etkinlik", "gün", -1, "Stok süresi + alacak süresi − borç ödeme süresi", (S,)),
    "capexs": ("Yatırım/satış", "Etkinlik", "%", 0, "Son 12 ay yatırım harcaması ÷ satış", (S,)),
    "cfon": ("Kâr kalitesi", "Etkinlik", "x", 1, "Son 12 ay işletme nakdi ÷ net kâr", (S,)),
    "expr": ("İhracat payı", "Etkinlik", "%", 0, "Yurt dışı satış ÷ toplam satış", (S,)),
    "nim": ("Net faiz marjı", "Banka", "%", 1, "Son 12 ay net faiz geliri ÷ ortalama aktif", (B,)),
    "ldr": ("Kredi/mevduat", "Banka", "%", 0, "Krediler ÷ mevduat", (B,)),
    "npl": ("Takipteki alacak oranı", "Finansman", "%", -1, "Takipteki alacaklar ÷ (canlı + takipteki alacaklar)", (K,)),
    "cir": ("Gider/gelir", "Banka", "%", -1, "Faaliyet giderleri ÷ toplam faaliyet geliri", (B,)),
    "cor": ("Risk maliyeti", "Banka", "%", -1, "Son 12 ay kredi karşılığı ÷ ortalama kredi. Kaynak 2018'den beri takipteki krediyi ayrı vermiyor; kredi kalitesi bu orandan izlenir", (B,)),
    "eqa": ("Özkaynak/aktif", "Banka", "%", 1, "Özkaynak ÷ toplam aktif", (B, I, K)),
    "feer": ("Komisyon payı", "Banka", "%", 1, "Net ücret ve komisyon ÷ toplam faaliyet geliri", (B,)),
    "loss": ("Hasar oranı", "Sigorta", "%", -1, "Gerçekleşen hasar ÷ kazanılmış prim; yalnız hayat dışı branşlar", (I,)),
    "expi": ("Gider oranı", "Sigorta", "%", -1, "Faaliyet gideri ÷ kazanılmış prim; yalnız hayat dışı branşlar", (I,)),
    "comb": ("Bileşik oran", "Sigorta", "%", -1, "Hasar oranı + gider oranı; yalnız hayat dışı branşlar. 100'ün altı: sigortacılığın kendisi kâr ediyor", (I,)),
    "eps": ("Hisse başı kâr", "Hisse başı", "tl", 1, "Son 12 ay net kâr ÷ pay sayısı", ALL),
    "bvps": ("Hisse başı defter değeri", "Hisse başı", "tl", 1, "Özkaynak ÷ pay sayısı", ALL),
    "sps": ("Hisse başı satış", "Hisse başı", "tl", 1, "Son 12 ay satış ÷ pay sayısı", ALL),
    "dps": ("Hisse başı temettü", "Hisse başı", "tl", 1, "Son 12 ayda ödenen brüt temettü", ALL),
    "payout": ("Dağıtım oranı", "Hisse başı", "%", 0, "Son 12 ayda ödenen temettü ÷ hisse başı kâr", ALL),
}


def div(a, b, k: float = 1.0) -> Optional[float]:
    return None if a is None or not b else a / b * k


# --- pay sayısı ve temettü -------------------------------------------------------------------------
siblings = inst.classes


def capital(code: str) -> Optional[float]:
    """Pay grubunun ödenmiş sermayesi; pay sayısına eşittir (nominal 1 TL)."""
    x = mdb.val("SELECT json_extract(extra,'$.capital') FROM quotes WHERE sym=?", "EQ:" + code)
    if x:
        return x
    e = [e for e in ca.events(code) if e["cap1"] and e["d"] <= cal.today()]
    return e[-1]["cap1"] if e else None


def shares(code: str, f: Optional[fin.Fin] = None) -> Tuple[Optional[float], str]:
    """Şirketin toplam pay sayısı ve varsa uyarı. Fiyatla çarpılan sayı borsadaki pay sayısıdır; mali tablodaki sermaye, tescil edilmiş ama
    payları henüz dağıtılmamış artırımı da içerebilir (MTRKS, SARKY) ve yalnız borsa verisi yoksa kullanılır."""
    n = sum(x for x in (capital(c) for c in siblings(code)) if x) or None
    if n:
        return n, ""
    book = f.get("cap", mode="tl") if f else None
    return book or None, "Pay sayısı mali tablodan" if book else ""


def value(code: str, q: Optional[dict] = None, n: Optional[float] = None, prices: Optional[Dict[str, dict]] = None) -> Tuple[Optional[float], Optional[float]]:
    """(şirketin piyasa değeri, yalnız bu pay grubunun değeri). Çok paylı şirkette gruplar kendi fiyatıyla toplanır."""
    q = q or quotes.get("EQ:" + code)
    px = q["px"]
    own = capital(code)
    cs = siblings(code)
    if len(cs) == 1:
        v = px * n if px and n else None
        return v, v
    tot = 0.0
    for c in cs:
        k, x = capital(c), px if c == code else ((prices or {}).get(c) or quotes.get("EQ:" + c))["px"]
        if k and x:
            tot += k * x
    return tot or None, px * own if px and own and own >= 1 else None                    # kurucu hissesinin (ISKUR) sermayede payı yok; kaynak sıfıra yakın bir sayı yazar


def dividends(code: str, since: int, until: int = 99999999) -> List[dict]:
    """Temettüler, bugünkü pay sayısına düzeltilmiş (sonradan bölünen hissede tutar küçülür)."""
    fs = [(d, a) for d, a, _ in ca.factors(code) if a != 1]
    out = []
    for e in ca.events(code):
        if e["cash"] and e["d"] >= since and e["d"] <= until:
            k = 1.0
            for d, a in fs:
                if d > e["d"]:
                    k *= a
            out.append({"d": e["d"], "gross": e["cash"] * k, "net": (e["cash_net"] or 0) * k or None, "raw": e["cash"], "factor": e["factor"]})
    return out


def year_sum(ev: Sequence[Tuple[int, float]], d: int) -> float:
    """Son bir yılın temettüsü. ev: (gün sırası, tutar). Bu yılın ödemesi geçen yılınkinden birkaç gün önce gelince
    365 günlük pencereye aynı ödemenin iki yılı birden girer; yerine yenisi gelen eski ödeme sayılmaz."""
    w = [(t, g) for t, g in ev if d - 365 < t <= d]
    return sum(g for t, g in w if not any(340 <= u - t < 365 for u, _ in w))


def dps12(code: str, d: int = 0) -> float:
    d = d or cal.today()
    return year_sum([(tr.to_date(x["d"]).toordinal(), x["gross"]) for x in dividends(code, tr.ymd(tr.to_date(d) - dt.timedelta(days=365)) + 1, d)], tr.to_date(d).toordinal())


# --- hesap --------------------------------------------------------------------------------------------
def fscore(f: fin.Fin, p: int) -> Tuple[Optional[int], List[tuple]]:
    """Piotroski: (puan, [(sınama, sonuç, açıklama)])"""
    g = lambda k, q=p: f.get(k, q, "ttm", "", p)
    A, A0 = g("tot_a"), g("tot_a", p - 100)
    n, n0, c = g("net"), g("net", p - 100), g("cfo")
    if None in (A, A0, n, n0, c):
        return None, []
    roa, roa0 = n / A, n0 / A0
    rt = lambda a, b, q: div(g(a, q), g(b, q))
    tests = [("Net kâr artıda", n > 0, f"kâr ÷ dönem sonu aktif {tr.pct(roa * 100)}"), ("İşletme nakdi artıda", c > 0, ""), ("ROA artıyor", roa > roa0, f"dönem sonu aktifle {tr.pct(roa0 * 100)} → {tr.pct(roa * 100)}"), ("Nakit, kârdan büyük", c > n, "")]
    x, y = rt("lt_debt", "tot_a", p), rt("lt_debt", "tot_a", p - 100)
    tests.append(("Uzun vadeli borç payı azalıyor", None if x is None or y is None else x <= y, "" if x is None or y is None else f"{tr.pct(y * 100)} → {tr.pct(x * 100)}"))
    x, y = rt("cur_a", "cur_l", p), rt("cur_a", "cur_l", p - 100)
    tests.append(("Cari oran artıyor", None if x is None or y is None else x > y, "" if x is None or y is None else f"{tr.fmt(y)} → {tr.fmt(x)}"))
    a, b = f.get("cap", p, mode="tl"), f.get("cap", p - 100, mode="tl")
    paid = any(e["paid"] for e in ca.events(f.code) if f.real(p - 100) * 100 + 31 < e["d"] <= f.real(p) * 100 + 31)
    tests.append(("Bedelli sermaye artırımı yok", None if a is None or b is None else not paid, ""))
    x, y = rt("gross", "rev", p), rt("gross", "rev", p - 100)
    tests.append(("Brüt marj artıyor", None if x is None or y is None else x > y, "" if x is None or y is None else f"{tr.pct(y * 100)} → {tr.pct(x * 100)}"))
    x, y = rt("rev", "tot_a", p), rt("rev", "tot_a", p - 100)
    tests.append(("Aktif devir hızı artıyor", None if x is None or y is None else x > y, "" if x is None or y is None else f"{tr.fmt(y)} → {tr.fmt(x)}"))
    if sum(1 for t in tests if t[1] is None) > 2:
        return None, tests
    return sum(1 for t in tests if t[1]), tests


def ratios(f: fin.Fin, p: int = 0, mcap: Optional[float] = None, n: Optional[float] = None, dps: Optional[float] = None, px: Optional[float] = None) -> Dict[str, Optional[float]]:
    """p dönemi rakamlarıyla oranlar; tutarlar p döneminin parasında."""
    p = p or f.last
    g = lambda k, q=p, v="ttm": f.get(k, q, v, "", p)
    r: Dict[str, Optional[float]] = {"mcap": mcap}
    net, rev, eq, ta_ = g("net"), g("rev"), g("eq"), g("tot_a")
    if f.has(p, True) is False and f.has(fin.back(p), True):     # gelir tablosu yayımlanmış, bilançosu eksik
        eq, ta_ = g("eq", fin.back(p)), g("tot_a", fin.back(p))
    r["fk"] = div(mcap, net) if net and net > 0 else None
    r["ey"] = div(net, mcap, 100)
    r["pddd"] = div(mcap, eq) if eq and eq > 0 else None
    aeq, aa = f.avg("eq", p), f.avg("tot_a", p)
    r["roe"] = div(net, aeq, 100) if aeq and aeq > 0 and eq and eq > 0 else None
    r["roa"], r["nm"] = div(net, aa, 100), div(net, rev, 100)
    for k, v in (("rev", "g_rev"), ("net", "g_net")):
        r[v], r[v.replace("g_", "gq_")] = f.growth(k, p, "ttm", "reel"), f.growth(k, p, "q", "reel")
    a, b = f.get("eq", p, mode="reel", to=p), f.get("eq", p - 100, mode="reel", to=p)
    r["g_eq"] = (a / b - 1) * 100 if a and b and b > 0 else None
    if n:
        r["eps"], r["bvps"], r["sps"] = div(net, n), div(eq, n), div(rev, n)
    if dps is not None:
        r["dps"], r["dy"] = dps, div(dps, px, 100)
        r["payout"] = div(dps, r.get("eps"), 100) if r.get("eps") and r["eps"] > 0 else None
    if f.grp == S:
        gross, ebit, ebitda, cfo, fcf, nd, minb = g("gross"), g("ebit"), g("ebitda"), g("cfo"), g("fcf"), g("netdebt"), g("min_bs") or 0
        ev = mcap + nd + max(0.0, minb) if mcap is not None and nd is not None else None
        r["ev"], r["nd"] = ev, nd
        r["fd_favok"] = div(ev, ebitda) if ebitda and ebitda > 0 and ev and ev > 0 else None
        r["fd_satis"], r["fs"] = div(ev, rev) if rev and rev > 0 else None, div(mcap, rev) if rev and rev > 0 else None
        r["pfcf"] = div(mcap, fcf) if fcf and fcf > 0 else None
        r["fcfy"] = div(fcf, mcap, 100)
        if rev and rev > 0:
            r["gm"], r["ebitm"], r["ebitdam"], r["fcfm"] = div(gross, rev, 100), div(ebit, rev, 100), div(ebitda, rev, 100), div(fcf, rev, 100)
            r["capexs"] = div(-(g("capex") or 0), rev, 100)
        ic, ic0 = [None if x is None or y is None else x + y for x, y in ((g("eq_all"), nd), (g("eq_all", p - 100), g("netdebt", p - 100)))]
        aic = ic if ic0 is None else None if ic is None else (ic + ic0) / 2
        r["roic"] = div((ebit or 0) * (1 - TAX), aic, 100) if ebit is not None and aic and aic > 0 else None
        r["g_ebitda"], r["gq_ebitda"] = f.growth("ebitda", p, "ttm", "reel"), f.growth("ebitda", p, "q", "reel")
        ca_, cl, inv = g("cur_a"), g("cur_l"), g("stock") or 0
        r["cr"], r["qr"] = div(ca_, cl), div(None if ca_ is None else ca_ - inv, cl)
        r["lev"], r["de"] = div(g("tot_l"), ta_, 100), div(g("debt"), g("eq_all"), 100) if (g("eq_all") or 0) > 0 else None
        r["nde"] = div(nd, ebitda) if ebitda and ebitda > 0 else None
        fe = g("fin_exp")
        r["icr"] = div(ebit, -fe) if fe is not None and fe < 0 and ebit is not None else None
        if ta_ and ca_ is not None and cl is not None and ebit is not None and g("tot_l"):
            re_ = f.value(p, "2OCD+2OCE+2OCF", stock=True, to=p) or 0
            r["z"] = 3.25 + 6.56 * (ca_ - cl) / ta_ + 3.26 * re_ / ta_ + 6.72 * ebit / ta_ + 1.05 * (g("eq_all") or 0) / g("tot_l")
        r["f"] = fscore(f, p)[0]
        cogs = -(g("cogs") or 0)
        r["at"] = div(rev, aa)
        r["dio"], r["dpo"] = (div(f.avg("stock", p), cogs, 365), div(f.avg("pay", p), cogs, 365)) if cogs > 0 else (None, None)
        r["dso"] = div(f.avg("rec", p), rev, 365) if rev and rev > 0 else None
        r["ccc"] = r["dio"] + r["dso"] - r["dpo"] if None not in (r["dio"], r["dso"], r["dpo"]) else None
        r["cfon"] = div(cfo, net) if net and net > 0 else None
        ex, dm = g("exp"), g("dom")
        r["expr"] = div(ex, ex + dm, 100) if ex and dm is not None and ex + dm > 0 else None
    elif f.grp == B:
        r["nim"], r["ldr"] = div(g("nii"), aa, 100), div(g("loans"), g("deposits"), 100)
        r["cir"], r["cor"], r["feer"] = div(g("opex"), rev, 100), div(g("prov"), f.avg("loans", p), 100), div(g("fee"), rev, 100)
        r["eqa"] = div(eq, ta_, 100)
    elif f.grp == I:
        pr, tot = g("prem_nl"), g("prem")
        if pr and tot and pr > tot * 0.05:                         # hayat şirketinin birkaç milyonluk kaza primi oranı anlamsız kılar
            r["loss"], r["expi"] = div(-(g("claims_nl") or 0), pr, 100), div(-(g("opex_nl") or 0), pr, 100)
            r["comb"] = r["loss"] + r["expi"]
        r["eqa"] = div(eq, ta_, 100)
    else:
        r["eqa"] = div(eq, ta_, 100)
        r["fs"] = div(mcap, rev) if rev and rev > 0 else None
        bad, good = g("npl"), g("loans")
        r["npl"] = div(bad, good + bad, 100) if bad and good and good > 0 else None
    return {k: v for k, v in r.items() if v is not None}


def current(code: str, q: Optional[dict] = None, quarters: int = 12, fetch: bool = True, prices: Optional[Dict[str, dict]] = None) -> dict:
    """Bugünkü fiyatla oranlar: {f, r, px, n, note}"""
    f = fin.load(code, quarters, fetch)
    q = q or quotes.get("EQ:" + code)
    n, note = shares(code, f)
    mcap, own = value(code, q, n, prices)
    if mcap and n and q["px"] and own and own != mcap:          # hisse başı değerler bu grubun fiyatına göre
        note = note or "Çok paylı şirket: piyasa değeri bütün pay gruplarının toplamı"
    return {"f": f, "r": ratios(f, f.last, mcap, n, dps12(code), q["px"]), "q": q, "n": n, "note": note, "own": own}


def applies(k: str, grp: str) -> bool:
    return grp in CAT[k][5]


# --- geçmiş çarpanlar ------------------------------------------------------------------------------------
def available(p: int, off: int = 0) -> int:
    """Raporun piyasada bilindiği varsayılan gün: ara dönem 45, yıl sonu 75 gün sonra."""
    y, m = divmod(fin.shift(p, off) if off else p, 100)
    e = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)) + dt.timedelta(days=75 if p % 100 == 12 else 45)
    return tr.ymd(e)


EK = {202312: 70, 202403: 42, 202406: 42}          # SPK 28.12.2023, 81/1820: enflasyon muhasebesine geçilen yıl sonu raporuna 10 hafta, ardından gelen ilk iki ara döneme 6 hafta ek süre


def known(p: int, off: int = 0, grp: str = "XI_29") -> int:
    """Raporun en geç hangi gün açıklanmış olduğu: yasal son gün, SPK'nın ek süreleri dahil. Açıklama günü elde olmayan rapor geçmişe dönük sınamada
    bundan önce kullanılmaz. Bankalar ve sigortacılar enflasyon muhasebesine geçmedi, ek süreleri yoktu."""
    d = tr.to_date(available(p, off)) + dt.timedelta(days=(5 if p % 100 == 6 else 0) + (EK.get(p, 0) if grp == S else 0))
    return tr.ymd(d)


def mcap_history(code: str, start: int = 0, now: Optional[float] = None) -> Tuple[List[int], List[float]]:
    """Şirketin gün gün piyasa değeri: o günkü ham fiyat × o günkü pay sayısı. Çok paylı şirkette bütün grupların toplamı."""
    kin = [c for c in siblings(code) if (capital(c) or 0) >= 1]
    n = {c: capital(c) for c in kin} if len(kin) > 1 else {code: now or shares(code)[0]}
    if not all(n.values()):
        return [], []
    rows = []
    for c, k in n.items():
        h = bars.hist("EQ:" + c, 0 if rows else start, adj="none")
        steps = sorted({e["d"] for e in ca.events(c) if e["cap0"] and e["cap1"] and e["cap0"] != e["cap1"]})
        memo: Dict[int, float] = {}
        v = []
        for d, x in zip(h["d"], h["c"]):
            s = bisect_right(steps, d)
            if s not in memo:
                memo[s] = ca.shares_at(c, d, k) or k
            v.append(x * memo[s])
        rows.append((h["d"], v))
    ds, tot = rows[0]
    for d2, v2 in rows[1:]:
        at = bars.asof(d2, v2, 3660)                             # seyrek işlem gören grupta son bilinen fiyat
        tot = [t + (at(d) or 0) for d, t in zip(ds, tot)]
    return ds, tot


def period_ratios(f: fin.Fin, ps: Sequence[int]) -> Dict[int, Dict[str, Optional[float]]]:
    """Dönem dönem oranlar: her dönemin kendi tablosu, piyasa değeri ve temettüsü dönemin son günündeki. Hisse başı değerler dönemin kendi parasıyla ve bugünkü pay sayısıyladır."""
    n = shares(f.code, f)[0]
    a = min((f.real(p) for p in ps), default=0) * 100 - 100
    ds, cs = mcap_history(f.code, a, n) if ps else ([], [])
    h = bars.hist("EQ:" + f.code, a, adj="split", fresh=False)
    cap, px, out = bars.asof(ds, cs, 30), bars.asof(h["d"], h["c"], 30), {}
    for p in ps:
        d = f.real(p) * 100 + 31
        out[p] = ratios(f, p, cap(d), n, dps12(f.code, _month_end(f.real(p))), px(d))
    return out


def _month_end(ym: int) -> int:
    y, m = divmod(ym, 100)
    return tr.ymd(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))


PAYDA = {"fk": "net", "pddd": "eq", "fs": "rev", "fd_favok": "ebitda", "fd_satis": "rev", "ey": "net"}


def yokluk(code: str, key: str) -> str:
    """Çarpanın bugün neden hesaplanamadığı: son tablodaki paydanın durumu."""
    f = fin.load(code, 8, fetch=False)
    x = f.get(PAYDA[key], f.last, "ttm", "", f.last)
    if x is None:
        return f"{fin.label(f.last)} tablosunda gereken kalem yok"
    if x <= 0:
        return {"net": "son 12 ay zarar", "eq": "özkaynak eksi", "ebitda": "son 12 ayın FAVÖK'ü eksi", "rev": "son 12 ayda satış yok"}[PAYDA[key]]
    return "net nakdi piyasa değerinden büyük" if key.startswith("fd_") else "piyasa değeri yok"


def multiple_history(code: str, key: str, start: int = 0, step: int = 1) -> Tuple[List[int], List[float]]:
    """Günlük çarpan: o günkü piyasa değeri ÷ o gün bilinen son 12 ay."""
    f = fin.load(code, 40)
    ds, caps = mcap_history(code, start, shares(code, f)[0])
    ps = [p for p in f.periods if f.get("net", p) is not None or f.get("eq", p) is not None]
    av = [available(p, f.off) for p in ps]
    memo: Dict[int, tuple] = {}
    out_d, out_v = [], []
    for d, m in list(zip(ds, caps))[::step]:
        i = bisect_right(av, d) - 1
        if i < 0 or not m:
            continue
        p = ps[i]
        if p not in memo:
            g = lambda k: f.get(k, p, "ttm", "", p)
            memo[p] = (g(PAYDA[key]), (g("netdebt") or 0) + max(0.0, g("min_bs") or 0) if key.startswith("fd_") else 0.0)
        x, nd = memo[p]
        if not x or x <= 0:
            continue
        v = (m + nd) / x if key != "ey" else x / m * 100
        if v > 0:
            out_d.append(d)
            out_v.append(v)
    return out_d, out_v

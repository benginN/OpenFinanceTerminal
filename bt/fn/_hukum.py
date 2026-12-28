"""Hüküm blokları: ekranın tepesinde duran cümleler ve hemen altındaki kıyas tablosu. Sayılar bt/model/hukum.py ile bt/model/deger.py'den gelir; burada yalnız dizilir.
Çizen: web/js/panels/hukum.js (altı soru) ve web/js/panels/bekle.js (fiyatın beklentisi)."""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cal, req, settings, tr
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, deger, hukum, inst, market, reg, stats, wfin
from . import REG, ui as U
from ._ortak import ago, carpan

GECMIS = 5                                 # oynaklığın kendi geçmişi, yıl
SAKIN, CALKANTI = 0.8, 1.25                # son 60 günün oynaklığı ÷ kendi 5 yılının medyanı
BAG = 0.35                                 # bundan zayıf ilişki yazılmaz: 104 haftada rastlantıyla da 0,2'ye çıkar
ETKEN = (("W:SPX", "S&P 500"), ("RT:US10Y", "ABD 10 yıllık faizi"), ("FX:DXY", "dolar endeksi"), ("CMD:XAUUSD", "altının ons fiyatı"), ("CMD:BRENT", "Brent petrolü"), ("CRY:BTCUSD", "Bitcoin"), ("IDX:XU100", "BIST 100"), ("FX:USDTRY", "dolar/TL kuru"))


def _git(*cmds: str) -> List[dict]:
    """Satırın sonundaki bağlantılar: ekranın kodu ve adı"""
    out = []
    for c in cmds:
        k = next((w for w in c.split() if w in REG), "")
        if k:
            out.append({"cmd": c, "kod": k, "ad": REG[k].title})
    return out


def _birim(r: dict) -> str:
    """Fiyatın yanına yazılan para; endekste ve kurda yazılmaz"""
    return "" if r["kind"] in ("W", "IDX", "FX") else inst.SIM.get(r["ccy"], r["ccy"])


def _satir(x: dict) -> dict:
    return {"id": x["k"], "soru": x["soru"], "hukum": x["hukum"], "ton": x["ton"], "s": x["s"], "ek": x.get("ek") or "", "tip": x["tip"], "git": _git(*(c for c in (x.get("cmd"), x.get("cmd2")) if c))}


def _fiyat(r: dict, q: dict, g: Optional[dict], mcap: Optional[float] = None) -> Optional[dict]:
    """Fiyat satırı. Bir yıllık getiriler, aynı ekrandaki getiri tablosunun sayılarıdır: iki yerde iki sayı çıkmaz."""
    if q["px"] is None:
        return None
    bir = "%" if r["kind"] == "RT" else _birim(r)
    out: Dict[str, Any] = {"px": q["px"], "dec": inst.decimals(r), "bir": bir, "pct": q["pct"], "gun": "" if q["d"] == cal.today() else tr.day(q["d"]) if q["d"] else "", "mcap": mcap}
    usd = wfin.fx(r["ccy"], "USD") if mcap and r["ccy"] != "USD" else None
    if mcap and usd:
        out["usd"] = mcap * usd
    rows = (g or {}).get("rows") or []
    if rows and rows[0].get("y1") is not None and r["kind"] != "RT":
        me, i = rows[0], next((x for x in rows if isinstance(x["n"], dict) and (x["n"].get("cmd") or "").endswith(" DES")), None)
        brut = i is not None and inst.gross(i["n"]["cmd"][:-4])                       # temettülü endeksle temettülü getiri kıyaslanır
        me = next((x for x in rows if isinstance(x["n"], str) and x["n"].endswith("temettü dahil")), me) if brut else me
        out["y1"], out["dahil"] = me["y1"], bool(brut or r["kind"] == "EQ")
        if i is not None and i.get("y1") is not None:
            out["ix"] = {"ad": i["n"]["v"].split(",")[0], "v": i["y1"], "cmd": i["n"]["cmd"]}
    return out


def _neden(r: dict, q: dict) -> List[dict]:
    """Olağan dışı hareket gününde tek satır: neden. Hesap bt/model/neden.py'nindir."""
    try:
        from ..model import neden                                                      # type: ignore[attr-defined]
    except ImportError:
        return []
    gun = hukum.olagan_gun(r["sym"], r["kind"])
    if not gun or q["pct"] is None or abs(q["pct"]) < 2 * gun:
        return []
    x = neden.neden(r)
    if not x or not x.get("cumle"):
        return []
    return [{"id": "neden", "soru": "Bugün ne oldu?" if q["d"] == cal.today() else "Son gün ne oldu?", "hukum": "Olağan dışı", "ton": "yok", "s": x["cumle"], "ek": "", "git": _git(x.get("cmd") or f"{r['sym']} GP"),
             "tip": f"Günün değişimi, bu hissenin olağan günlük hareketinin ({tr.pct(gun, 1)}) iki katını aşınca yazar."}]


NOT = "Yanıtlar sabit eşikli kurallardan çıkar; eşik, yanıtın üstüne gelince yazar. Al ya da sat demek değildir."


def yorumlu() -> bool:
    """Kurala bağlı yanıtlar yazılsın mı? Kapalıyken (varsayılan) ekranlarda yalnız sayılar durur."""
    return bool(settings.get("yorum"))


def _yalniz_fiyat(r: dict, q: dict, g: Optional[dict], mcap: Optional[float] = None) -> Optional[dict]:
    f = _fiyat(r, q, g, mcap)
    return U.custom("hukum", {"fiyat": f, "xs": [], "not": ""}) if f else None


def alti(v: hukum.Veri, q: dict, g: Optional[dict]) -> Optional[dict]:
    """Hissenin tepesi: fiyat satırı ve altı soru"""
    if not yorumlu():
        return _yalniz_fiyat(v.r, q, g, v.me.get("mcap"))
    xs = hukum.alti(v.r, v)
    return U.custom("hukum", {"fiyat": _fiyat(v.r, q, g, v.me.get("mcap")), "xs": _neden(v.r, q) + [_satir(x) for x in xs], "not": NOT}) if xs else None


def kiyas(v: hukum.Veri, ks: Sequence[str], q: dict, ileri: Optional[float] = None) -> dict:
    """Altı sorunun dayandığı sayılar yan yana: kendisi, benzerleri, kendi geçmişi, borsasının medyanı"""
    sym, bir = v.kod, inst.SIM.get(v.r["ccy"], v.r["ccy"])
    me = v.me if v.bist else dict(v.me, ey=v.me["ey"] if v.me.get("ey") is not None else q["extra"].get("eps"))
    mcap = me.get("mcap")
    rows: List[dict] = [{"n": U.cell(f"Piyasa değeri, {bir}", "Fiyat × pay sayısı", cmd=f"{sym} FA"), "_f": "big", "me": U.cell(mcap, "" if mcap else "Kaynak piyasa değerini vermiyor")}]
    for k in ks:
        ad, _, _, how = market.field(k, not v.bist)
        f = market.fmt_of(k)
        x, fm, tip = carpan(me, k, f, how)
        ge, n = v.gecmis(k)
        if x is None and v.benzer(k) is None and ge is None:
            continue
        if k == "beta":
            tip = "Hissenin borsasının ana endeksine duyarlılığı, son bir yılın günlük getirileriyle. DCF ekranındaki beta bundan farklıdır: uzun dönemlidir ve 1'e yaklaştırılır."
        rows.append({"n": U.cell(ad if k.startswith("g_") else ad.replace(" (reel)", ""), tip, cmd=f"{sym} {'BETA' if k == 'beta' else 'RV' if k in ('fk', 'fd_favok', 'pddd', 'fs', 'fd_satis') else 'FA'}"), "_f": f, "me": U.cell(x, tip if fm == "str" else "", f="str" if fm == "str" else ""),
                     "es": v.benzer(k), "ge": U.cell(ge, f"{n} yılın medyanı") if ge is not None else None, "pz": v.pazar(k)})
        if k == "fk" and ileri:
            rows.append({"n": U.cell("İleri F/K", "Fiyat ÷ analistlerin gelecek 12 ay için beklediği hisse başı kâr (CNBC)", cmd=f"{sym} RV"), "_f": "x", "me": ileri})
    ns = {n for k in ks for x, n in [v.gecmis(k)] if x is not None}
    nn = f"Benzerleri: {v.E.tarif()} ({v.E.adlar()})." if v.E.syms else "Bu şirket için yeterli benzer bulunamadı."
    nn += "" if not ns else " Kendi geçmişi: çarpanlarda son beş yılın her günü, oranlarda yıl sonları; hepsinde medyan." if v.bist else " Kendi geçmişi: mali yıl sonlarının medyanı."
    return U.table("Temel oranlar", [U.col("n", "Ölçü"), U.col("me", v.r["code"], "x"), U.col("es", "Benzerleri", "x", tip="Medyan. Aynı işi yapan, benzer büyüklükteki şirketler; şirketin kendisi hariç", nt=True), U.col("ge", "Kendi geçmişi", "x", nt=True), U.col("pz", v.ulke() or "Borsa", "x", tip="Borsadaki hisselerin medyanı", nt=True)],
                   rows, nosort=True, search=False, csv=True, note=nn, id="kiyas")


# --- RV ve SKOR ----------------------------------------------------------------------------------------------------------------------
EGILIM = 0.3                               # saçılımda eğilim çizgisinin çizildiği en düşük R²: altındaki çizgi olmayan bir ilişkiyi gösterir


def _liste(xs: Sequence[Optional[dict]], notu: str = NOT) -> Optional[dict]:
    q = [_satir(x) for x in xs if x] if yorumlu() else []
    return U.custom("hukum", {"fiyat": None, "xs": q, "not": notu}) if q else None


def rv(v: hukum.Veri, xs: List[Dict[str, Any]]) -> Optional[dict]:
    """RV'nin tepesi: ucuz mu, benzerleri gibi fiyatlansa kaç ederdi, farkı açıklayan bir yanı var mı. xs: hukum.ima()"""
    ks = hukum.olcut(v)                                                                 # holdingde satışın, gayrimenkulde kârın çarpanı fiyat söylemez; tabloda durur, cümleye girmez
    u, a, f = hukum.ucuz(v), hukum.aralik(v, [x for x in xs if x["k"] in ks]), hukum.fark(v)
    return _liste([dict(x, k=k, soru=hukum.SORU[k]) for k, x in (("ucuz", dict(u, cmd=u.get("cmd2") or "", cmd2="") if u else None), ("kac", a), ("fark", f)) if x])


def ima(v: hukum.Veri, xs: List[Dict[str, Any]], notu: str) -> dict:
    """Benzerlerin medyan çarpanı × şirketin kendi rakamı"""
    r, px = v.r, v.px or 0
    return U.table("Benzerlerin medyanının ima ettiği fiyat", [U.col("k", "Çarpan"), U.col("me", r["code"], "x"), U.col("sec", "Benzer medyanı", "x"), U.col("p", f"Fiyat, {inst.SIM.get(r['ccy'], r['ccy'])}", "px", dec=inst.decimals(r)), U.col("up", "Fark", "pct")],
                   [{"k": v.ad(x["k"]), "me": x["me"], "sec": x["es"], "p": x["p"] if x["p"] else U.cell(None, "Bu çarpanla firma değeri net borcun altında kalıyor, hisseye değer düşmüyor"), "up": (x["p"] / px - 1) * 100 if x["p"] and px else None} for x in xs],
                   search=False, csv=False, nosort=True, empty="Hesaplanamadı: kâr yok ya da benzerlerinin çarpanı bilinmiyor", note=notu)


def egilim(ps: Sequence[dict]) -> Tuple[Optional[Tuple[float, float]], Optional[str]]:
    """Saçılımın eğilim çizgisi ve altındaki söz. ps: [{x, y}]"""
    o = stats.ols([p["y"] for p in ps], [p["x"] for p in ps]) if len(ps) > 5 else None
    if not o:
        return None, None
    a, b = tr.fmt(o["r2"], 2), tr.pct(o["r2"] * 100, 0)
    return ((o["a"], o["b"]), f"Çizgi: benzerlerin eğilimi. Yataydaki ölçü, çarpanlar arasındaki farkın {b} kadarını açıklıyor (R² {a}).") if o["r2"] >= EGILIM else \
        (None, f"Eğilim çizgisi çizilmedi: yataydaki ölçü, çarpanlar arasındaki farkın yalnız {b} kadarını açıklıyor (R² {a}).")


def karne(score: Optional[float], ps: List[dict], i: Optional[int], n: int, kol: str = "", kod: str = "") -> Optional[dict]:
    """SKOR'un tepesi: toplam, en güçlü yan, en zayıf halka"""
    return _liste(hukum.karne(score, ps, i, n, kol, kod), "Puan bir sıralamadır: şirketin kıyaslandığı şirketler arasındaki yerini söyler, ne olacağını söylemez.")


# --- DCF: fiyat ne bekliyor? ---------------------------------------------------------------------------------------------------------
GORUNUM = [("model", "Model ve varsayımlar"), ("bekle", "Fiyatın ima ettiği büyüme")]
TEK_SAYI = "Bu değer hedef fiyat değildir. Aynı model hazır varsayımlarla S&P 500, DAX, Nikkei ve BIST 100'ün 769 şirketinden yüzde 74'ünü fiyatının altında buldu, medyan fark −%38 (Aralık 2026). Bir varsayım biraz oynayınca sonuç çok oynar."


def _dizi(m: deger.Model, v: Dict[str, float], ister: Optional[float]) -> Tuple[float, List[Optional[float]]]:
    """Kaydırağın altındaki değerler: yarım puan arayla, büyümeye (finans şirketinde normal ROE'ye) göre bir hissenin değeri"""
    k, lo, hi = ("rt", -5.0, 40.0) if m.artik else ("g1", -20.0, 40.0)
    if ister is not None:
        lo, hi = min(lo, math.floor(ister) - 5.0), min(80.0, max(hi, math.ceil(ister) + 10.0))
    return lo, [m.deger(v, **{k: lo + i / 2}) for i in range(int((hi - lo) * 2) + 1)]


def bekle(m: deger.Model, v: Dict[str, float], tahmin: Optional[Tuple[str, float]] = None) -> dict:
    """DCF'nin ilk sorusu tersinden: hesap fiyattan başlar, fiyatın istediği büyümeyi şirketin yaptığıyla kıyaslar. v: ekrandaki varsayımlar; tahmin: (ad, yıllık satış büyümesi)"""
    e = deger.oku(m, v)
    lo, xs = _dizi(m, v, e.ister)
    marj = not m.artik and e.ister is None and e.marj is not None
    if m.artik:
        olcu = "Özkaynak kârlılığı, enflasyondan arındırılmış" if m.reel else "Özkaynak kârlılığı"
        cubuk = [("Son 12 ay", m.son, ""), ("Özkaynağın maliyeti", m.ke(v), "")]
    elif marj:
        olcu, cubuk = "FAVÖK marjı", [("Son 12 ay", m.marj, "")]
    else:
        olcu = "Satışın yıllık büyümesi, enflasyondan arındırılmış" if m.reel else "Satışın yıllık büyümesi"
        cubuk = [("Son 12 ay", m.son, ""), (f"Son {m.ucn} yıl, yıllık" if m.ucn > 1 else "", m.uc, ""), (tahmin[0] if tahmin else "", tahmin[1] if tahmin else None, "")]
    ister = e.marj if marj else e.ister
    cubuk = [{"ad": a, "v": x} for a, x, _ in cubuk if a and x is not None] + ([{"ad": "Fiyatın istediği", "v": ister, "hot": 1}] if ister is not None else [])
    bas = next((x for x in ((m.son, m.ke(v)) if m.artik else (m.uc, m.son, v["g1"])) if x is not None), 0.0)
    bas = lo + round((max(lo, min(lo + (len(xs) - 1) / 2, bas)) - lo) * 2) / 2
    ny = tr.fmt(v["ny"], 0) if m.artik else ""
    soru = (f"Özkaynak kârlılığı {ny}. yıldan sonra enflasyonun ne kadar üstünde olur?" if m.reel else f"Özkaynak kârlılığı {ny}. yıldan sonra kaç olur?") if m.artik else "Satış önümüzdeki 5 yılda, enflasyonun üstünde yılda kaç büyür?" if m.reel else "Satış önümüzdeki 5 yılda yılda kaç büyür?"
    return U.custom("bekle", {"s": e.s, "hukum": e.hukum if yorumlu() else "", "ton": e.ton if yorumlu() else "yok", "tip": deger.KIYAS_ROE if m.artik else deger.KIYAS, "olcu": olcu, "cubuk": cubuk, "sik": _sik(m, None if marj else e.ister), "soru": soru, "lo": lo, "v": [None if x <= 0 else float(f"{x:.6g}") for x in xs], "bas": bas,
                              "px": m.px, "dec": inst.decimals(m.r), "bir": inst.SIM.get(m.r["ccy"], m.r["ccy"]), "not": "Öteki varsayımlar sabit tutulur; kaydırak yalnız bunu değiştirir. Değer, bugünkü fiyat gibi bir hissenin değeridir."})


def kutular(c, t: str, i0: int) -> bool:
    """Varsayım kutuları yalnız model sekmesinde durur; kullanıcı birini değiştirdiyse ilk sekmede de görünür. Dönen: değiştirilmiş varsayım var mı"""
    kendi = any(c.p.get(x["id"]) not in (None, "") for x in c.controls[i0:])
    if t == "bekle" and not kendi:
        del c.controls[i0:]
    return kendi


def uyarici(c, t: str) -> Tuple[Callable[[str], None], List[dict]]:
    """(uyarıyı ekleyen işlev, ilk sekmenin uyarıları): ilk sekmede ekran yanıtla başlar, uyarı onun altında durur"""
    out: List[dict] = []
    return (c.warn, out) if t != "bekle" else (lambda s: out.append(U.note(s, "warn")), out)


def sutunlar(m: deger.Model, v: Dict[str, float], ister: Optional[float]) -> List[float]:
    """Duyarlılık tablosunun sütunları: şirketin kendi hızından fiyatın istediğine, bir adım da ötesine"""
    k, a = ("rt", m.son) if m.artik else ("g1", m.uc if m.uc is not None else m.son)
    a = v[k] if a is None else a
    if ister is None or not -30 < a < 60:
        return [v[k] + x for x in ((-6, -3, 0, 3, 6) if m.artik else (-4, -2, 0, 2, 4))]
    ad = max(1.0, abs(ister - a) / 3)
    return [a + i * ad for i in range(-1, 4)] if abs(ister - a) < 1.5 else [a + i * ad for i in range(5)] if ister > a else [ister + i * ad for i in range(-1, 4)]


def tek(c, kendi: bool, xs: List[Optional[tuple]], dec: Optional[int], ek: str = "") -> dict:
    """Modelin tek sayısı, öne çıkarılmadan: varsayımlarla bulunan değer ve ne kadar güvenileceği"""
    kw = {} if dec is None else {"dec": dec}
    return U.kv("Senin varsayımlarınla" if kendi else "Hazır varsayımlarla", xs, cols=3, note=" ".join(x for x in (TEK_SAYI, ek, f"Varsayımları değiştir: `{c.sym if c.r['kind'] != 'EQ' else c.code} DCF t=model|Model ve varsayımlar`.") if x), **kw)


def _sik(m: deger.Model, x: Optional[float]) -> str:
    """İstenenin ne kadar görülmüş bir şey olduğu: bunu geçen yıl kaç şirket yaptı"""
    if x is None or x < 3:
        return ""
    n, pay = hukum.siklik(m.r, x, m.artik)
    if n < 50:
        return ""
    p = tr.pct(pay, 0) if pay >= 1 or not pay else "%1'den azı"
    if m.artik:
        return f"Dünyadaki {tr.fmt(n, 0)} orta ve büyük banka, sigorta ve finans şirketinin {p} kadarında özkaynak kârlılığı bu düzeyde ya da üstünde." if not m.reel else ""
    if m.reel:
        return f"BIST'teki {tr.fmt(n, 0)} şirketin {p} kadarı satışını son 12 ayda enflasyonun en az bu kadar üstünde artırdı; burada beş yıl üst üste gerekiyor."
    return f"Dünyadaki {tr.fmt(n, 0)} orta ve büyük şirketin {p} kadarı satışını son 12 ayda en az bu kadar artırdı; burada beş yıl üst üste gerekiyor."


# --- hisse dışındakiler: üç soru ---------------------------------------------------------------------------------------------------
def _yer(r: dict, q: dict, g: Optional[dict]) -> Optional[dict]:
    """Kendi geçmişine göre nerede"""
    h = bars.hist(r["sym"], ago(years=10))
    d, c = zip(*[(a, b) for a, b in zip(h["d"], h["c"]) if b is not None]) if any(b is not None for b in h["c"]) else ((), ())
    if len(c) < 250 or q["px"] is None:
        return None
    n = max(1, round((tr.to_date(d[-1]) - tr.to_date(d[0])).days / 365.25))
    s, px, faiz = sorted(c), q["px"], r["kind"] == "RT"
    k, ust = stats.rank_pct(px, s) or 0.0, s[-1]
    zirve = px >= ust - 1e-9
    uz = ust - px if faiz else (1 - px / ust) * 100
    huk = "Zirvede" if zirve else "Yüksek" if k >= 80 else "Düşük" if k <= 20 else "Ortada"
    if zirve:
        t = f"Son {n} yılın en yüksek kapanışında."
    else:
        t = f"Son {n} yıldaki günlerin {tr.pct(k, 0)} kadarından yüksek; en yüksek düzeyinin {tr.fmt(uz, 2)} puan altında." if faiz else f"Son {n} yıldaki günlerin {tr.pct(k, 0)} kadarından yüksek; en yüksek kapanışının {tr.pct(uz, 1)} altında."
    m = next(iter((g or {}).get("rows") or []), {})
    a, b = m.get("y1"), m.get("y5")
    ek = "" if a is None else (f"1 yılda {tr.fmt(a, 2, True)} puan, 5 yılda {tr.fmt(b, 2, True)} puan değişti." if b is not None else f"1 yılda {tr.fmt(a, 2, True)} puan değişti.") if faiz else \
        f"1 yılda {tr.pct(a, 1, True)}, 5 yılda {tr.pct(b, 1, True)}." if b is not None else f"1 yılda {tr.pct(a, 1, True)}."
    return dict(k="yer", soru="Nerede duruyor?", hukum=huk, ton="yok", s=t, ek=ek, cmd=f"{r['sym']} GP", tip="Son fiyatın, en çok 10 yıllık kapanışların yüzde kaçından yüksek olduğu. %80 ve üstü yüksek, %20 ve altı düşük, arası ortada. Yüksek olmak iyi ya da kötü demek değildir.")


def _oynak(r: dict, q: dict) -> Optional[dict]:
    h = bars.hist(r["sym"], ago(years=GECMIS) - 10000, adj=bars.basis(r["kind"]))
    c = [x for x in h["c"] if x is not None]
    if len(c) < 130 or q["px"] is None:
        return None
    per = 365 if r["kind"] == "CRY" else stats.DAYS
    if r["kind"] == "RT":                                                               # faizde yüzde değil baz puan
        f = [(b - a) * 100 for a, b in zip(c, c[1:])]
        sd = lambda n: [stats.std(f[i - n:i]) for i in range(n, len(f) + 1)]
        gun, seri = sd(20)[-1], sd(60)
        s = f"Olağan bir günde {tr.fmt(gun or 0, 1)} baz puan iner ya da çıkar."
        yaz = lambda x: tr.fmt(x, 1)
    else:
        if min(c) <= 0:
            return None
        gun, seri = hukum.olagan_gun(r["sym"], r["kind"]), [x for x in reg.vol_close(c, 60, per) if x]
        if gun is None:
            return None
        t = q["px"] * gun / 100
        dec = inst.decimals(r)
        bir = _birim(r)
        s = f"Olağan bir günde {tr.fmt(t, dec)} {bir} ({tr.pct(gun, 1)}) iner ya da çıkar." if bir else f"Olağan bir günde {tr.fmt(t, dec)} ({tr.pct(gun, 1)}) iner ya da çıkar."
        yaz = lambda x: tr.pct(x, 1)
    seri = [x for x in seri if x is not None][-GECMIS * per:]
    if not seri:
        return None
    son, ort = seri[-1], stats.median(seri)
    if not ort:
        return None
    o = son / ort
    huk, ton = ("Çalkantılı", "bad") if o > CALKANTI else ("Sakin", "good") if o < SAKIN else ("Olağan", "mid")
    ek = f"Son 60 günde bir günün olağan oynaması {yaz(son)} baz puan; kendi geçmişinin medyanı {yaz(ort)}." if r["kind"] == "RT" else f"Son 60 günün yıllık oynaklığı {yaz(son)}; kendi geçmişinin medyanı {yaz(ort)}."
    return dict(k="oynak", soru="Ne kadar oynak?", hukum=huk, ton=ton, s=s, ek=ek, cmd=f"{r['sym']} HVT" if r["kind"] != "RT" else f"{r['sym']} GP",
                tip="Son 60 günün oynaklığı, kendi son beş yılının medyanıyla kıyaslanır: 1,25 katından çoksa çalkantılı, 0,8 katından azsa sakin, arası olağan. Olağan gün: son 20 günün oynaklığıyla bir standart sapma; günlerin kabaca üçte ikisi bu aralıkta kalır.")


def _bag(r: dict) -> Optional[dict]:
    """Haftalık hareketi en çok neye benziyor; sayılar CORR ekranınınkiyle aynıdır"""
    from .analiz import _load, _span, moves
    sym = r["sym"]
    ks = [(s, n) for s, n in ETKEN if s != sym and not (r["kind"] in ("IDX", "ETF", "FON") and s == "CMD:BRENT")]
    _, p1, p2 = _span(2.0)
    with req.brief(2.5):                                                                # geçmişi inmemiş etken beklenmez, sonraki açılışta sayılır
        data = _load([sym] + [s for s, _ in ks], p1 - 100)
    out = []
    for s, n in ks:
        if s not in data or sym not in data:
            continue
        days, m = moves({k: data[k] for k in (sym, s)}, p1, p2, "W")
        x = stats.corr(m[sym], m[s]) if len(m) == 2 and len(days) >= 60 else None
        if x is not None:
            out.append((x, s, n))
    if len(out) < 3:
        return None
    out.sort(key=lambda x: -abs(x[0]))
    tip = "Son iki yılın haftalık getirileri sekiz dünya fiyatıyla kıyaslanır. Korelasyon +1 birlikte, −1 ters, 0 bağımsız hareket demektir; 0,35'ten zayıfı yazılmaz. Birlikte hareket, birinin ötekine neden olduğunu göstermez."
    (x, s, n), son = out[0], out[1]
    if abs(x) < BAG:
        return dict(k="bag", soru="Neyle hareket ediyor?", hukum="Kendi başına", ton="yok", s=f"Haftalık hareketi dünya fiyatlarından hiçbirine belirgin biçimde bağlı değil; en yakını {n}, korelasyon {tr.fmt(x, 2)}.", ek="", cmd=f"{sym} CORR {s} f=W w=2", tip=tip)
    huk = "Güçlü bağ" if abs(x) >= 0.7 else "Orta bağ"
    t = f"Haftalık hareketi en çok {n} ile aynı yönde; korelasyon {tr.fmt(x, 2)}." if x > 0 else f"Haftalık hareketi en çok {n} ile ters yönde; korelasyon {tr.fmt(x, 2)}."
    ek = "" if abs(son[0]) < BAG else f"Ondan sonra {son[2]} geliyor: {tr.fmt(son[0], 2)}."
    return dict(k="bag", soru="Neyle hareket ediyor?", hukum=huk, ton="yok", s=t, ek=ek, cmd=f"{sym} CORR {s} f=W w=2", tip=tip)


def uc(r: dict, q: dict, g: Optional[dict]) -> Optional[dict]:
    """Endeks, döviz, emtia, faiz, kripto ve fonda üç soru. Yeterli geçmişi olmayan soru yazılmaz."""
    if not yorumlu():
        return _yalniz_fiyat(r, q, g)
    xs: List[Tuple[Any, ...]] = [(_yer, (r, q, g)), (_oynak, (r, q)), (_bag, (r,))]
    out = []
    for f, a in xs:
        try:
            x = f(*a)
        except (UserError, FetchError, NoData, ZeroDivisionError, ValueError):
            x = None
        if x:
            out.append(_satir(x))
    return U.custom("hukum", {"fiyat": _fiyat(r, q, g), "xs": out, "not": NOT}) if out else None

"""Ülke karşılaştırma ekranı: WECO"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import tr
from ..core.errors import NoData, UserError
from ..model import borsa, dunya as D, makro as M, quotes, stats, ulke as K
from . import fn
from . import ui as U
from ._ortak import med
from ._pazar import usd
from .borsalar import _getiri, _ozet
from .makro import cift, grafik

GOR = (("tablo", "Tablo"), ("sirala", "Sıralama"), ("sacilim", "Saçılım"), ("borsa", "Borsa ÷ ekonomi"), ("benzer", "Benzeyenler"), ("ulke", "Ülke"))
FAIZ, ENFLASYON = ("POL", "Y10"), ("ENF", "PCPIPCH", "PCPIEPCH")
LOG = ("NGDPD", "LP", "NGDPDPC", "PPPPC", "FI.RES.TOTL.CD")                       # ülkeler arasında kat kat değişen büyüklükler
IKILI = (("ENF", "POL", "Enflasyon ve politika faizi"), ("ENF", "NGDP_RPCH", "Enflasyon ve büyüme"), ("GGXWDG_NGDP", "Y10", "Borç ve 10 yıllık faiz"), ("GGXCNL_NGDP", "BCA_NGDPD", "Bütçe ve cari denge"), ("NGDPDPC", "B5", "Gelir ve büyüme"), ("NY.GNS.ICTR.ZS", "BCA_NGDPD", "Tasarruf ve cari denge"))
BOLUM = (("Faiz ve fiyatlar", ("POL", "ENF", "REEL", "Y10", "R10", "PCPIPCH", "PCPIEPCH")), ("Büyüme ve gelir", ("NGDP_RPCH", "B5", "LUR", "NGDPD", "LP", "NGDPDPC", "PPPPC")),
         ("Borç ve denge", ("GGXWDG_NGDP", "BORC5", "GGXCNL_NGDP", "BCA_NGDPD", "DT.DOD.DECT.GN.ZS", "FI.RES.TOTL.CD", "FI.RES.TOTL.MO", "NY.GNS.ICTR.ZS")),
         ("Yapı", ("NE.EXP.GNFS.ZS", "NV.IND.MANF.ZS", "BX.KLT.DINV.WD.GD.ZS", "FS.AST.PRVT.GD.ZS", "CM.MKT.LCAP.GD.ZS", "SL.TLF.CACT.ZS", "SP.POP.GROW", "SP.POP.65UP.TO.ZS", "SP.DYN.TFRT.IN")))
SOZ = {"borç": "GGXWDG_NGDP", "bütçe": "GGXCNL_NGDP", "bütçe açığı": "GGXCNL_NGDP", "cari": "BCA_NGDPD", "cari açık": "BCA_NGDPD", "faiz": "POL", "reel": "REEL", "gelir": "NGDPDPC", "gsyh": "NGDPD", "ekonomi": "NGDPD", "nüfus": "LP", "rezerv": "FI.RES.TOTL.CD", "tahvil": "Y10"}     # komut satırındaki gündelik adlar
SATIR = {"Y10": "10 yıllık faiz", "R10": "10 yıllık faiz, reel", "NGDPDPC": "Kişi başı gelir, $", "PPPPC": "Kişi başı gelir, SAGP", "B5": "5 yıllık büyüme", "BORC5": "Borçta 5 yıllık fark", "FI.RES.TOTL.CD": "Rezerv, $", "FI.RES.TOTL.MO": "Rezerv, aylık ithalat",
         "DT.DOD.DECT.GN.ZS": "Dış borç ÷ milli gelir", "BX.KLT.DINV.WD.GD.ZS": "Doğrudan yatırım ÷ GSYH", "NE.EXP.GNFS.ZS": "İhracat ÷ GSYH", "NV.IND.MANF.ZS": "İmalat ÷ GSYH", "FS.AST.PRVT.GD.ZS": "Özel kredi ÷ GSYH", "CM.MKT.LCAP.GD.ZS": "Borsa değeri ÷ GSYH", "SL.TLF.CACT.ZS": "İşgücüne katılım", "SP.DYN.TFRT.IN": "Doğurganlık hızı"}      # telefonda sığan satır adları; uzunu ipucunda
AD = lambda u: K.hepsi()[u].ad if u in K.hepsi() else M.ULKE.get(u) or M.BOLGE.get(u, u)


def git(u: str, k: str = "") -> str:
    """Ülke sayfasının komutu. Kod “u=” ile verilir: ISL, MAC gibi ülke kodları başka ekranların da adıdır."""
    return f"WECO u={u}" + (f" u2={k}" if k and k != u else "")


# --- ortak ------------------------------------------------------------------------------------------------------------------
def _soluk(P: K.Panel, g: str, x: K.Deger, y: int) -> bool:
    """Ötekilerle aynı dönemi anlatmayan hücre: geçmiş yılda tahmin, aylık veri yerine IMF yılı, iki yıldan eski Dünya Bankası verisi.
    Bu yılın ve sonrasının IMF rakamı bütün ülkelerde tahmindir; o, sütun başlığında yazar."""
    t = K.G[g].tur
    return x.est and (t == "ay" or y < P.yayin // 10000) or t == "db" and int(x.d) < y - 2


def _hucre(P: K.Panel, g: str, u: str, y: Optional[int] = None, **kw):
    y = y or P.yil
    x = P.deger(g, u, y)
    return U.cell(x.v, x.n or x.d, "mute" if _soluk(P, g, x, y) else "duz" if K.G[g].f in ("bp", "pp") else "", **kw) if x else None      # duz: artış iyi ya da kötü diye boyanmaz


def _duz(g: str, v: Optional[float]):
    """Renksiz sayı: artış iyi ya da kötü diye boyanmaz."""
    return {"v": K.yaz(g, v), "f": "str"} if v is not None and K.G[g].f in ("bp", "pp") else v


def _kolon(P: K.Panel, g: str, y: int, **kw) -> dict:
    q = K.G[g]
    return U.col(g, q.kisa, q.f, dec=None if q.f == "big" else q.dec, tip=q.tip + (f". IMF'nin {y} tahmini" if q.tur in ("imf", "he") and y >= P.yayin // 10000 else ""), **kw)


def _tahmin(P: K.Panel, y: int, sutun: bool = True) -> str:
    return "" if y < P.yayin // 10000 else f"IMF sütunları {y} tahminidir. " if sutun else f"IMF göstergeleri {y} tahminidir. "


SOLUK = "Soluk sayı aynı dönemin gerçekleşmesi değildir (IMF tahmini, IMF yıl sonu enflasyonu ya da eski yıl); üzerine gelince dönemi ve kaynağı yazar."


def _kaynak(c, P: K.Panel) -> dict:
    """Kaynak satırları ve lisansları. Kaynak yanıt vermiyorsa eldeki verinin tarihi görünür."""
    z = max((K.zaman("imf:" + k) for k in P.imf), default=0)
    c.src("IMF WEO", P.yayin or None, fetched=z or None)
    db = [K.zaman("ulke:db:" + k) for k in K.DB]
    if any(db):
        c.src("Dünya Bankası", fetched=min(x for x in db if x))
    if K.zaman("ulke:faiz") or K.zaman("ulke:tufe"):
        c.src("TCMB EVDS (BIS, IMF)", fetched=min(x for x in (K.zaman("ulke:faiz"), K.zaman("ulke:tufe")) if x))
    for ad, gun in K.eskiyen():
        c.warn(f"{ad} verisi {tr.day(gun)} tarihli; kaynak o günden beri yenisini vermedi.")
    return U.note(f"IMF: World Economic Outlook{', ' + tr.month(P.yayin // 100) if P.yayin else ''}, © IMF (imf.org/external/terms.htm). Dünya Bankası: World Development Indicators, CC BY 4.0. Merkez bankası faizlerini BIS, aylık tüketici fiyat endekslerini IMF derler; "
                  "ikisi de TCMB EVDS'ten alınır. Türkiye'nin faizi ve enflasyonu TCMB ve TÜİK, ABD'ninkiler FRED, avro faizi Avrupa Merkez Bankası; `MAC` ekranındaki serilerin aynısı.", title="Kaynaklar")


def _grup(c, P: K.Panel, ilk: str = "borsali") -> Tuple[str, List[str], str]:
    g = c.opt("grup", "Ülkeler", [(k, a) for k, a, _ in K.GRUP], ilk, kind="select")
    return g, P.uyeler(g), next(a for k, a, _ in K.GRUP if k == g)


def _yil(c, P: K.Panel, son: int = 0) -> int:
    ust = max((y for y in P.imf.get("NGDP_RPCH", {}).get("TUR", {})), default=P.yil)
    return int(c.opt("y", "Yıl", [(str(k), f"{k}{' (tahmin)' if k >= P.yayin // 10000 else ''}") for k in range(son or ust, P.yil - 21, -1)], str(P.yil), kind="select"))


def _gosterge(c, id: str, label: str, ilk: str) -> str:
    """Gösterge seçimi; komut satırında kısa adı da yazılabilir: WECO sırala cari denge"""
    k = _sozcuk(c.args, sil=id not in c.p)
    if k and id not in c.p:
        c.p[id] = k
    return c.opt(id, label, [(k, q.ad) for k, q in K.G.items()], ilk, kind="select")


def _sozcuk(ws: List[str], sil: bool = False) -> Optional[str]:
    """Sözcüklerde adı geçen ilk gösterge; aynı yerde birkaçı uyuyorsa en uzunu."""
    ad = {tuple(tr.fold(t).split()): g for g, q in K.G.items() for t in (g, q.kisa, q.ad)}
    ad.update({tuple(tr.fold(t).split()): g for t, g in SOZ.items()})
    f = [tr.fold(w) for w in ws]
    for i in range(len(f)):
        for n in range(len(f) - i, 0, -1):
            g = ad.get(tuple(f[i:i + n]))
            if g:
                if sil:
                    del ws[i:i + n]
                return g
    return None


def _gorunum(ws: List[str]) -> str:
    """Yazılana en uygun görünüm: iki gösterge saçılım, bir gösterge sıralama açar. “Faiz”, “denge” gibi tek başına yazılan konu adı tablodur."""
    ws, n, t = list(ws), 0, " ".join(tr.fold(w) for w in ws)
    if any(tr.fold(a) in t for a, _ in K.TEMA.values() if " " in a) or [w for w in ws if tr.fold(w) in K.TEMA and not _sozcuk([x for x in ws if x != w])]:
        return "tablo"
    while _sozcuk(ws, sil=True):
        n += 1
    return "sacilim" if n > 1 else "sirala" if n else "tablo"


def _sirasi(P: K.Panel, g: str, u: str, us: Sequence[str], y: Optional[int] = None) -> Tuple[str, str]:
    """("51 ülkede 2.", medyan)"""
    r = P.sira(g, u, us, y)
    return (f"{r[1]} ülkede {r[0]}.", K.yaz(g, r[2])) if r else ("", "")


# --- WECO -------------------------------------------------------------------------------------------------------------------------
@fn("WECO", "Ülke karşılaştırma", "Makro", alias=("ULKELER", "COUNTRY"), topics=("snap",), refresh=600, ex="WECO Brezilya",
    desc="197 ülke yan yana: enflasyon, politika faizi, reel faiz, büyüme, borç, cari denge, gelir; sıralama, saçılım, borsanın ekonomiye oranı, Türkiye'ye en çok benzeyen ülkeler")
def weco(c):
    """Reel politika faizi = politika faizi − son yıllık enflasyon (puan). 10 yıllığın reel getirisi = (1 + faiz) ÷ (1 + enflasyon) − 1. Büyüme, borç, bütçe, cari denge ve gelir IMF'nindir; içinde bulunulan yıl ve sonrası tahmindir. Mali yılı takvim yılı olmayan ülkede yıl, IMF'nin yazdığı yıldır.
    Sıra her yerde büyükten küçüğedir. Benzerlik: her göstergede nüfusu bir milyonu aşan ülkeler dizilir ve 0–100 arasında bir yer alır; uzaklık, iki ülkenin yer farklarının ortalamasıdır."""
    ws = K.ayikla(c.args, [a for _, a, _ in K.GRUP])
    yazilan = list(c.args)
    us = [c.p[k] if k in c.p else ws[i] if i < len(ws) else "" for i, k in enumerate(("u", "u2", "u3"))]
    us = list(dict.fromkeys(u for u in us if u in K.hepsi()))
    P = K.Panel()
    kapali = K.kapali()
    if not P.imf and "IMF" in kapali:
        raise NoData("IMF ayarlardan kapalı", "Ülke verisinin çoğu oradan gelir. `AYAR veri kaynakları` bölümünden açınca kendiliğinden iner.")
    if not P.imf:
        raise NoData("Ülke verisi henüz alınmadı", "Arka planda iniyor; gelince ekran kendiliğinden açılır. Uzun sürerse kaynağa ulaşılamıyor demektir.")
    if kapali:
        c.warn(f"{' ve '.join(kapali)} ayarlardan kapalı; oradan gelen göstergeler boş.")
    eksik = ([] if "IMF" in kapali else [M.IMF[k][1] for k in P.eksik]) + K.hazirla()
    if eksik:
        c.warn("Bazı veriler alınıyor: " + ", ".join(eksik[:5]) + (f" ve {len(eksik) - 5} parça daha" if len(eksik) > 5 else ""))
    v = c.opt("v", "Görünüm", GOR, "ulke" if us else _gorunum(c.args))
    out = {"tablo": _tablo, "sirala": _sirala, "sacilim": _sacilim, "borsa": _borsa, "benzer": _benzer, "ulke": _ulke}[v](c, P, us)
    if c.args:
        t = " ".join(c.args)
        if not us and "v" not in c.p and c.args == yazilan:
            raise UserError(f"“{t}” adlı ülke ya da gösterge bulunamadı", 404, "Türkçe adını ya da kodunu yaz: `WECO Brezilya` · `WECO TR BR ZA` · `WECO cari denge`. Listede IMF'nin izlediği 197 ülke var; Kuzey Kore, Küba ve Monako yok.")
        c.warn(f"“{t}” anlaşılmadı ya da bu görünümde karşılığı yok.")
    return [x for x in out if x] + [_kaynak(c, P)]


# --- tablo ------------------------------------------------------------------------------------------------------------------------
def _tablo(c, P: K.Panel, us) -> list:
    grup, ul, gad = _grup(c, P)
    tema = c.opt("tema", "Konu", [(k, a) for k, (a, _) in K.TEMA.items()], "genel")
    y = _yil(c, P)
    gs = K.TEMA[tema][1]
    c.sub = f"{gad}, {y}"
    rs = []
    for u in ul:
        r = {g: _hucre(P, g, u, y) for g in gs}
        if any(x is not None for x in r.values()):
            if "ENF" in gs:
                x = P.deger("ENF", u, y)
                r["don"] = U.cell(x.d, x.n, "mute" if x.est else "") if x else None
            r.update(ad=U.cell(AD(u), K.hepsi()[u].bolge, cmd=git(u)), _cmd=git(u))
            if u == "TUR":
                r.update(_s="hl", _pin=1)
            rs.append(r)
    if not rs:
        raise NoData(f"{y} için veri yok")
    kol = [U.col("ad", "Ülke")]
    for g in gs:
        kol.append(_kolon(P, g, y))
        if g == "ENF" and tema == "faiz":
            kol.append(U.col("don", "Dönem", tip="Enflasyonun ait olduğu ay. “Sonu” yazıyorsa aylık veri yoktur, IMF'nin yıl sonu rakamıdır"))
    say = lambda g: {u: P.v(g, u, y) for u in ul if P.v(g, u, y) is not None}
    ts = []
    if tema in ("genel", "faiz"):
        q = say("REEL")
        if len(q) >= 5:
            ts.append(("Reel faizi artı", f"{sum(1 for x in q.values() if x > 0)} ülke", "str", f"faizi bilinen {len(q)} ülkede", "str", "Politika faizi son yıllık enflasyonun üstünde olan ülkeler", f"WECO sirala g=REEL grup={grup} y={y}"))
    for g in gs:
        s, o = _sirasi(P, g, "TUR", ul, y)
        if s and len(ts) < 8:
            ts.append((K.G[g].kisa, K.yaz(g, P.v(g, "TUR", y)), "str", f"{s} · medyan {o}", "str", f"Türkiye. {K.G[g].tip}. Sıra büyükten küçüğe", f"WECO sirala g={g} grup={grup} y={y}"))
    out = [U.tiles(ts, note="Türkiye'nin sayıları; sıra büyükten küçüğedir." if ts else ""), U.table("Ülkeler", kol, rs, sort=[{"genel": "NGDPD", "faiz": "REEL", "denge": "GGXWDG_NGDP", "gelir": "NGDPDPC"}[tema], -1], limit=60, search=len(rs) > 25, csv="ulkeler", foot=dict({"ad": "Medyan"}, **{g: _duz(g, med(P.v(g, u, y) for u in ul)) for g in gs}),
                                   note=_tahmin(P, y) + SOLUK + " Satıra tıklayınca ülke sayfası açılır.")]
    if tema == "denge":
        q = sorted((P.v("BCA_NGDPD", u, y), u) for u in ul if (P.v("GGXWDG_NGDP", u, y) or 0) > 60 and (P.v("BCA_NGDPD", u, y) or 0) < -3)
        out.insert(1, U.note(("; ".join(f"{AD(u)} (borç {K.yaz('GGXWDG_NGDP', P.v('GGXWDG_NGDP', u, y))}, cari denge {K.yaz('BCA_NGDPD', b)})" for b, u in q[:12]) + (f" ve {len(q) - 12} ülke daha" if len(q) > 12 else "") + ".") if q else "Bu ülkeler arasında ikisi birden aşan yok.", title=f"Kamu borcu GSYH'nin %60'ını, cari açığı %3'ünü aşanlar, {y}"))
    return out + [_bolgeler(P, y)]


def _bolgeler(P: K.Panel, y: int) -> Optional[dict]:
    """IMF'nin bölge toplamları; ülke sıralarına ve medyanlara girmez."""
    gs = [g for g in ("NGDP_RPCH", "PCPIPCH", "PCPIEPCH", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "NGDPD", "LP") if g in P.imf]
    rs = [dict({"ad": M.BOLGE[b]}, **{g: _hucre(P, g, b, y) for g in gs}) for b in M.BOLGE]
    rs = [r for r in rs if any(r[g] is not None for g in gs)]
    return U.table(f"Dünya ve bölgeler, {y}", [U.col("ad", "Toplam")] + [_kolon(P, g, y) for g in gs], rs, nosort=True, search=False, note="IMF'nin ağırlıklı toplamlarıdır; yukarıdaki sıralara ve medyanlara katılmaz.") if rs else None


# --- sıralama ----------------------------------------------------------------------------------------------------------------------
def _sirala(c, P: K.Panel, us) -> list:
    g = _gosterge(c, "g", "Gösterge", "REEL")
    q = K.G[g]
    grup, ul, gad = _grup(c, P)
    y = _yil(c, P, P.yil if q.tur in ("ay", "db") else 0)
    xs = sorted(((x.v, u) for u in ul for x in (P.deger(g, u, y),) if x), key=lambda t: -t[0])
    if not xs:
        raise NoData(f"{q.ad}: {gad} için {y} verisi yok", "Başka yıl ya da ülke grubu seç.")
    tahmin = q.tur in ("imf", "he") and y >= P.yayin // 10000
    c.sub = f"{q.ad}, {y}{' tahmini' if tahmin else ''}"
    o = med(v for v, _ in xs)
    goster = xs
    if len(xs) > 45:                                          # bütün ülkeler: iki uç ve Türkiye
        orta = [x for x in xs[20:-20] if x[1] == "TUR"]
        goster = xs[:20] + orta + xs[-20:]
    f = "big" if q.f == "n0" and max(abs(v) for v, _ in xs) >= 1e6 else q.f
    b = U.bars(f"{q.ad}, {y}", [AD(u) for _, u in goster], [{"name": "Öteki ülkeler", "v": [None if u == "TUR" else v for v, u in goster], "color": 1}, {"name": "Türkiye", "v": [v if u == "TUR" else None for v, u in goster], "color": 2}], f=f, stack=True, horiz=True,
               refs=[(o, "medyan")] if o is not None and len(xs) >= 5 else [], cmds=[git(u) for _, u in goster], tips=[[["Dönem", P.deger(g, u, y).d]] for _, u in goster],
               note=("Uçlardaki yirmişer ülke ve Türkiye. " if len(goster) < len(xs) else "") + ("IMF tahmini. " if tahmin else "") + q.tip + ".")
    rs = []
    for i, (v, u) in enumerate(xs):
        x = P.deger(g, u, y)
        rs.append(dict({"i": i + 1, "ad": U.cell(AD(u), cmd=git(u)), "v": _hucre(P, g, u, y), "d": U.cell(x.d, x.n), "o": _hucre(P, g, u, y - 1), "o5": _hucre(P, g, u, y - 5), "_cmd": git(u)}, **({"_s": "hl", "_pin": 1} if u == "TUR" else {})))
    s, _ = _sirasi(P, g, "TUR", ul, y)
    yok = len(ul) - len(xs)
    t = U.table("Sıra", [U.col("i", "Sıra", "int"), U.col("ad", "Ülke"), dict(_kolon(P, g, y), id="v"), U.col("d", "Dönem", al="r"), dict(_kolon(P, g, y - 1), id="o", label=str(y - 1), nm=True), dict(_kolon(P, g, y - 5), id="o5", label=str(y - 5), nm=True)], rs, sort=["i", 1], limit=60, search=len(rs) > 25, csv="siralama",
                note=(f"{yok} ülkede veri yok. " if yok else "") + SOLUK)
    return [U.tiles([("Türkiye", K.yaz(g, P.v(g, "TUR", y)), "str", s, "str"), ("En yüksek", K.yaz(g, xs[0][0]), "str", AD(xs[0][1]), "str", None, git(xs[0][1])), ("Medyan", K.yaz(g, o), "str", f"{len(xs)} ülke", "str"), ("En düşük", K.yaz(g, xs[-1][0]), "str", AD(xs[-1][1]), "str", None, git(xs[-1][1])),
                     ("Sıfırın üstünde", sum(1 for v, _ in xs if v > 0), "int", f"{len(xs)} ülke içinde", "str") if min(v for v, _ in xs) < 0 else None]), U.row([b], [t], w=[1, 1])]


# --- saçılım ------------------------------------------------------------------------------------------------------------------------
def _sacilim(c, P: K.Panel, us) -> list:
    x, y = _gosterge(c, "x", "Yatay", "ENF"), _gosterge(c, "yy", "Dikey", "POL")
    if x == y:
        raise UserError("Yatay ve dikey eksende aynı gösterge var", hint="Birini değiştir.")
    grup, ul, gad = _grup(c, P)
    yl = _yil(c, P, P.yil if {K.G[x].tur, K.G[y].tur} & {"ay", "db"} else 0)
    a, b = K.G[x], K.G[y]
    c.sub = f"{a.kisa} ve {b.kisa}, {yl}"
    ps = [(u, p, q) for u in ul for p, q in ((P.deger(x, u, yl), P.deger(y, u, yl)),) if p and q]
    lx, ly = x in LOG, y in LOG
    ps = [t for t in ps if (not lx or t[1].v > 0) and (not ly or t[2].v > 0)]
    if len(ps) < 5:
        raise NoData(f"{gad}: {yl} için iki göstergesi de bilinen yeterli ülke yok", "Ülke grubunu genişlet ya da başka gösterge seç.")
    fx, fy = (math.log10 if lx else float), (math.log10 if ly else float)
    uc = _uclar([fx(t[1].v) for t in ps], [fy(t[2].v) for t in ps], [t[0] for t in ps])
    if c.flag("yak", "Türkiye'siz yakınlaştır", tip="Türkiye uçtaysa öteki ülkeler sıkışır; işaretlenince grafik yalnız onları gösterir"):
        uc |= {"TUR"}
    ic = [t for t in ps if t[0] not in uc]
    o = stats.ols([fy(t[2].v) for t in ic], [fx(t[1].v) for t in ic]) if len(ic) >= 8 else None
    esit = x in ENFLASYON and y in FAIZ                       # aynı birimde iki oran: çapraz çizgi faizin enflasyona eşit olduğu yer
    kw: dict = {}
    if esit:
        lo, hi = min(min(t[1].v, t[2].v) for t in ic), max(min(max(t[1].v for t in ic), max(t[2].v for t in ic)), 1)
        kw["curve"] = [(max(lo, min(t[1].v for t in ic)), max(lo, min(t[1].v for t in ic))), (hi, hi)]
        ust = sum(1 for t in ps if t[2].v > t[1].v)
        ac = f"Çizgi faizin enflasyona eşit olduğu yerdir: üstündeki ülkede faiz enflasyonun üstünde ({len(ps)} ülkenin {ust} tanesi)."
    elif o:
        kw["line"] = (o["a"], o["b"])
        ac = f"Çizginin açıklama gücü (R²) %{tr.fmt(o['r2'] * 100, 0)}; ilişki neden sonuç göstermez."
    else:
        ac = ""
    ax = lambda q, lg, ref: (q.ad + (", logaritmik" if lg else ""), q.f, ref)
    sc = U.scatter(f"{a.ad} – {b.ad}, {yl}", [{"x": t[1].v, "y": t[2].v, "l": AD(t[0]), "g": 1 if t[0] == "TUR" else 0, "n": t[1].d if t[1].d == t[2].d or not t[2].d else f"{t[1].d or '–'} ve {t[2].d}", "sym": f"WECO u={t[0]}"} for t in ic],
                   ax(a, lx, 0 if not lx and min(t[1].v for t in ic) < 0 < max(t[1].v for t in ic) else None), ax(b, ly, 0 if not ly and min(t[2].v for t in ic) < 0 < max(t[2].v for t in ic) else None), groups=["Öteki ülkeler"] + ([] if "TUR" in uc else ["Türkiye"]), h=520, fn="v=ulke", lx=lx, ly=ly,
                   note=f"{len(ic)} ülke. {ac}" + (" Çizilmeyen: " + "; ".join(f"{AD(t[0])} ({K.yaz(x, t[1].v)}, {K.yaz(y, t[2].v)})" for t in ps if t[0] in uc) + "." if uc else "") + (" " + _tahmin(P, yl, False).strip() if "imf" in (a.tur, b.tur) or "he" in (a.tur, b.tur) else ""), **kw)
    rs = [dict({"ad": U.cell(AD(t[0]), cmd=git(t[0])), "x": _hucre(P, x, t[0], yl), "y": _hucre(P, y, t[0], yl), "_cmd": git(t[0])}, **({"_s": "hl", "_pin": 1} if t[0] == "TUR" else {})) for t in ps]
    hz = U.kv("Hazır ikililer", [(ad, "aç", "str", f"Yatay: {K.G[i].ad}. Dikey: {K.G[j].ad}", "", f"WECO sacilim x={i} yy={j} grup={grup}") for i, j, ad in IKILI if (i, j) != (x, y)], cols=1)
    return [sc, U.row(U.table("Değerler", [U.col("ad", "Ülke"), dict(_kolon(P, x, yl), id="x"), dict(_kolon(P, y, yl), id="y")], rs, sort=["y", -1], limit=20, search=len(rs) > 25, note=SOLUK), hz, w=[2, 1])]


def _uclar(X: Sequence[float], Y: Sequence[float], us: Sequence[str]) -> set:
    """Grafiği tek başına ezen ülkeler: çeyrekler arası genişliğin sekiz katından uzakta kalanlar. Türkiye hiç çıkarılmaz."""
    out = set()
    for v in (X, Y):
        a, b = stats.quantile(v, 0.25), stats.quantile(v, 0.75)
        k = 8 * ((b or 0) - (a or 0))
        out |= {u for u, x in zip(us, v) if k and (x < a - k or x > b + k) and u != "TUR"}                   # type: ignore[operator]
    return out


# --- borsa ÷ ekonomi --------------------------------------------------------------------------------------------------------------------
def _piyasa(P: K.Panel, u: str) -> dict:
    """Ülkenin borsası: toplam değer (dolar), GSYH'ye oranı, medyan F/K. Sayılar BORS ekranındakilerin aynısı."""
    q = K.hepsi()[u]
    b = borsa.get(q.borsa) if q.borsa else None
    s = _ozet(b) if b else {}
    k = usd(b.ccy) if b and s.get("mcap") else None
    g = P.deger("NGDPD", u)
    m = s["mcap"] * k if k else None
    return {"b": b, "mcap": m, "gsyh": g.v * 1e9 if g else None, "oran": 100 * m / (g.v * 1e9) if m and g and g.v > 0 else None, "fk": s.get("fk"), "dy": s.get("dy"), "n": s.get("n"), "db": P.deger("CM.MKT.LCAP.GD.ZS", u)}


def _borsa(c, P: K.Panel, us) -> list:
    c.sub = "borsadaki şirketlerin değeri ÷ ülkenin GSYH'si"
    xs = [(u, _piyasa(P, u)) for u, q in K.hepsi().items() if q.borsa]
    var = sorted(((x["oran"] if x["oran"] is not None else x["db"].v, u, x) for u, x in xs if x["oran"] is not None or x["db"]), key=lambda t: -t[0])
    if not var:
        raise NoData("Borsaların toplam değeri henüz hesaplanmadı", "Dünya hisseleri taranınca dolar; durumu `SRC` ekranında görünür.")
    bizim = [t for t in var if t[2]["oran"] is not None]
    tasan = var[:1] if len(var) > 5 and var[0][0] > 2.5 * var[1][0] else []          # Hong Kong ötekileri görünmez kılıyor
    ciz = var[len(tasan):]
    ser = lambda f: [round(v, 2) if f(u, x) else None for v, u, x in ciz]
    ort = med(v for v, _, _ in bizim)
    tur = next((t for t in var if t[1] == "TUR"), None)
    bar = U.bars("Borsa değeri ÷ GSYH", [AD(u) for _, u, _ in ciz], [{"name": "Öteki ülkeler", "v": ser(lambda u, x: x["oran"] is not None and u != "TUR"), "color": 1}, {"name": "Türkiye", "v": ser(lambda u, x: u == "TUR"), "color": 2}]
                 + ([{"name": "Dünya Bankası'nın oranı (toplamı bizde yok)", "v": ser(lambda u, x: x["oran"] is None and u != "TUR"), "color": 3}] if len(bizim) < len(var) else []), f="pc", stack=True, horiz=True, refs=[(ort, "medyan")] if len(bizim) >= 5 else [], cmds=[git(u) for _, u, _ in ciz],
                 tips=[[["F/K, medyan", tr.fmt(x["fk"], 1) + "x" if x["fk"] else "–"]] for _, _, x in ciz], note=f"{AD(tasan[0][1])} ({tr.pct(tasan[0][0], 0)}) ölçeği bozmasın diye grafikte yok." if tasan else "")
    rs = []
    for v, u, x in var:
        rs.append(dict({"ad": U.cell(AD(u), cmd=git(u)), "o": x["oran"], "mcap": U.cell(x["mcap"], x["b"].name + ("" if x["mcap"] else ": toplam henüz hesaplanmadı"), cmd=f"MKT m={x['b'].id}"), "g": x["gsyh"], "fk": x["fk"], "dy": x["dy"], "db": U.cell(x["db"].v, x["db"].n, "mute" if int(x["db"].d) < P.yil - 2 else "") if x["db"] else None, "_cmd": git(u)}, **({"_s": "hl", "_pin": 1} if u == "TUR" else {})))
    t = U.table("Borsalar ve ekonomileri", [U.col("ad", "Ülke"), U.col("o", "Değer ÷ GSYH", "pc", dec=0, tip="Asıl kaydı bu borsada olan şirketlerin bugünkü toplam değeri ÷ IMF'nin bu yılki GSYH tahmini, ikisi de dolar"),
                                             U.col("db", "Dünya Bankası", "pc", dec=0, tip="Aynı oranın Dünya Bankası'ndaki son yılı, borsanın o yılın sonundaki değeriyle; hangi yıl olduğu hücrenin ipucunda"), U.col("mcap", "Borsa değeri, $", "big", tip="Tıklayınca borsanın piyasa ekranı açılır"), U.col("g", f"GSYH {P.yil}, $", "big", tip="IMF tahmini"),
                                             U.col("fk", "F/K", "x", tip="Şirketlerin fiyat ÷ kazanç oranlarının medyanı; zarar edenler dışarıda"), U.col("dy", "Temettü", "pc", tip="Piyasa değeri ağırlıklı verim", nm=True)],
                rs, sort=["o", -1], limit=60, search=False, csv="borsa-gsyh", note="Borsa değeri ve F/K, `BORS` ekranındaki toplamlardır. Toplamı henüz hesaplanmamış ülkede yalnız Dünya Bankası'nın oranı vardır.")
    return [U.tiles([("Türkiye", tr.pct(tur[0], 0), "str", f"{len(var)} ülkede {var.index(tur) + 1}.", "str", "Borsa İstanbul şirketlerinin toplam değeri ÷ GSYH") if tur else None, ("Medyan", tr.pct(ort, 0) if ort is not None else None, "str", f"{len(bizim)} ülke", "str"),
                     ("En yüksek", tr.pct(var[0][0], 0), "str", AD(var[0][1]), "str", None, git(var[0][1])), ("Türkiye F/K", tur[2]["fk"], "x", "ülkelerin medyanı " + (tr.fmt(med(x["fk"] for _, _, x in var), 1) + "x" if med(x["fk"] for _, _, x in var) else "–"), "str", "Fiyat ÷ kazanç; borsadaki hisselerin ortancası") if tur else None]),
            U.note("Yüksek oran tek başına “pahalı” demek değildir. Hong Kong, İsviçre ve Hollanda'da borsaya kayıtlı şirketler (Çin'in büyük şirketleri, Nestlé ve Roche, ASML) kazancının çoğunu ülke dışında elde eder; değerleri küçük bir ekonomiye bölününce oran şişer. "
                   "Oran, borsaya açılmış şirketlerin payına da bağlıdır: büyük şirketlerini borsa dışında tutan ülkede düşük çıkar. Fiyatın kazanca göre yüksekliğine F/K sütunu bakar.", title="Nasıl okunur"),
            U.row([bar], [t], w=[3, 5])]


# --- benzeyenler ------------------------------------------------------------------------------------------------------------------------
def _benzer(c, P: K.Panel, us) -> list:
    u = us[0] if us else "TUR"
    c.p["u"] = u
    c.opt("u", "Ülke", [(k, q.ad) for k, q in K.hepsi().items()], u, kind="select")
    ol = c.opt("olcut", "Ölçüt", [(k, a) for k, (a, _) in K.OLCUT.items()], "genel")
    gs = K.OLCUT[ol][1]
    c.sub = f"{AD(u)}, {K.OLCUT[ol][0].lower()}"
    xs = P.benzer(u, ol)
    if not xs:
        raise NoData(f"{AD(u)} için yeterli gösterge yok", "Başka ölçüt seç; verisi eksik ülkede uzaklık hesaplanmaz.")
    sat = lambda k, **kw: dict({"ad": U.cell(AD(k), cmd=git(u, k)), "_cmd": git(u, k)}, **{g: _hucre(P, g, k) for g in gs}, **kw)
    rs = [sat(u, _s="hl", _pin=1, uzak=None, enc=None)]
    for x in xs:
        g, f = max(x["fark"].items(), key=lambda t: t[1])
        rs.append(sat(x["u"], uzak=round(x["uzak"], 1), enc=U.cell(K.G[g].kisa, f"Yer farkı {tr.fmt(f, 0)}: {AD(u)} {K.yaz(g, P.v(g, u))}, {AD(x['u'])} {K.yaz(g, P.v(g, x['u']))}")))
    return [U.table(f"{AD(u)}: en çok benzeyen on ülke", [U.col("ad", "Ülke"), U.col("uzak", "Uzaklık", "n1", tip="Yer farklarının ortalaması: 0 aynı, 33 rastgele iki ülke arasında beklenen")] + [_kolon(P, g, P.yil) for g in gs] + [U.col("enc", "En farklı", tip="İki ülkenin en çok ayrıldığı gösterge")], rs, nosort=True, search=False, limit=20,
                    note=_tahmin(P, P.yil) + "Satıra tıklayınca iki ülke yan yana açılır."),
            U.note(f"{len(gs)} göstergenin her birinde nüfusu bir milyonu aşan ülkeler küçükten büyüğe dizilir; en küçüğün yeri 0, en büyüğünki 100'dür. İki ülkenin uzaklığı, yer farklarının ortalamasıdır ve bütün göstergeler eşit sayılır. Sayının kendisi yerine sırası kullanıldığı için tek bir aşırı değer sonucu bozmaz. "
                   "Göstergelerin dörtte birinden fazlası eksik olan ülke dışarıda kalır. Benzerlik bugünkü sayıların benzerliğidir; iki ülkenin piyasasının birlikte hareket edeceğini söylemez.", title="Yöntem")]


# --- ülke sayfası -------------------------------------------------------------------------------------------------------------------------
def _renk(us: Sequence[str]) -> Dict[str, int]:
    """Türkiye her grafikte aynı renktedir."""
    oteki = iter((1, 3, 4))
    return {u: 2 if u == "TUR" else next(oteki) for u in us}


def _ulke(c, P: K.Panel, us: List[str]) -> list:
    acik = [c.p[k] for k in ("u2", "u3") if c.p.get(k) in K.hepsi()] or us[1:]                 # kullanıcının adını verdiği kıyas ülkeleri
    u = us[0] if us else "TUR"
    if not acik and u != "TUR" and c.p.get("u2") != "":
        us = [u, "TUR"]
    else:
        us = list(dict.fromkeys([u] + acik))[:3]
    ops = [(k, q.ad) for k, q in K.hepsi().items()]
    for i, (k, ad) in enumerate((("u", "Ülke"), ("u2", "Kıyas"), ("u3", "Kıyas"))):
        c.p[k] = us[i] if i < len(us) else ""
        c.opt(k, ad, ops if not i else [("", "–")] + ops, "TUR" if not i else "", kind="select")
    ad, renk = AD(u), _renk(us)
    c.title, c.sub = " · ".join(AD(k) for k in us) if len(acik) else ad, "ülke karşılaştırma" if acik else f"{K.hepsi()[u].bolge}"
    if P.deger("NGDPD", u) is None and P.deger("NGDPD", u, P.yil - 1) is None:
        c.warn(f"IMF {ad} için güncel tahmin yayımlamıyor; sayıların çoğu boş.")
    herkes = list(K.hepsi())
    out = []
    if not acik:
        ts = []
        for g in ("NGDP_RPCH", "ENF", "POL", "REEL", "LUR", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "NGDPDPC", "NGDPD"):
            x = P.deger(g, u)
            if x:
                s, _ = _sirasi(P, g, u, herkes)
                t = K.yaz(g, P.v(g, "TUR")) if u != "TUR" and P.v(g, "TUR") is not None else ""
                ts.append((K.G[g].kisa, K.yaz(g, x.v), "str", " · ".join(q for q in (x.d + (" tahmini" if x.est and K.G[g].tur == "imf" else ""), s, f"Türkiye {t}" if t else "") if q), "str", f"{K.G[g].tip}. {x.n + '. ' if x.n else ''}Sıra dünyada, büyükten küçüğe", f"WECO sirala g={g} grup=hepsi"))
        out.append(U.tiles(ts))
    out.append(_piyasalar(P, us if acik else [k for k in us if k == u or k == "TUR"]))
    out.append(_yan(P, us, herkes))
    out += _grafikler(P, us, renk)
    if not acik:
        out += [_yil_tablosu(P, u), _yakinlar(P, u)]
    return out


def _piyasalar(P: K.Panel, us: Sequence[str]) -> Optional[dict]:
    """Borsa, 10 yıllık faiz ve kur; her ülke bir satır."""
    rs = []
    qs = {q["sym"]: q for q in quotes.many([s for u in us for s in (_kur(u)[0], (borsa.get(K.hepsi()[u].borsa).idx if K.hepsi()[u].borsa else "")) if s])}
    for u in us:
        q, p = K.hepsi()[u], _piyasa(P, u)
        b = p["b"]
        r: dict = {"ad": U.cell(q.ad, cmd=git(u)), "o": p["oran"], "mcap": p["mcap"], "fk": p["fk"], "dy": p["dy"], "y10": _hucre(P, "Y10", u, cmd=f"RT:{'UK' if q.iso2 == 'GB' else q.iso2}10Y GP")}
        if b:
            i = qs.get(b.idx) if b.idx else None
            i = i if i and i["px"] is not None else None
            r["b"] = U.cell(b.name, "Borsanın piyasa ekranı", cmd=f"MKT m={b.id}")
            r["ix"] = U.cell(i["name"], cmd=i["sym"] + " GP") if i else None
            r["y1"] = _getiri(b, i, "")[0].get("y1")
        else:
            r["b"] = U.cell("programda yok", "Bu ülkenin borsası programın kapsamında değil", "mute")
        s, k = _kur(u)
        x = qs.get(s) if s else None
        if x and x["px"]:
            r["kur"] = U.cell(x["px"], f"{x['name']}, " + ("1 birim kaç dolar" if k > 0 else "1 dolar kaç " + q.ccy), cmd=s + " GP")
            y = D.periods(*D.closes(s)).get("y1")
            r["ky"] = y if k > 0 or y is None else ((1 / (1 + y / 100)) - 1) * 100
        r["ccy"] = q.ccy
        if u == "TUR":
            r["_s"] = "hl"
        rs.append(r)
    return U.table("Piyasalar", [U.col("ad", "Ülke"), U.col("b", "Borsa"), U.col("ix", "Endeks", nm=True), U.col("y1", "Endeks, 1 yıl", "pct", dec=1, tip="Kendi parasıyla, temettüsüz fiyat getirisi"), U.col("mcap", "Değer, $", "big", tip="Borsadaki yerli şirketlerin toplam değeri"), U.col("o", "÷ GSYH", "pc", dec=0, tip="Borsa değerinin ülke ekonomisine oranı; bütün ülkeler: WECO borsa"),
                                  U.col("fk", "F/K", "x", tip="Medyan"), U.col("dy", "Temettü", "pc", tip="Piyasa değeri ağırlıklı verim", nm=True), U.col("y10", "10 yıllık faiz", "pc", dec=2, tip=K.G["Y10"].tip), U.col("ccy", "Para", al="r", nm=True), U.col("kur", "Kur", "px", tip="Dolara karşı; kaç birimin kaç dolar ettiği hücrenin ipucunda"), U.col("ky", "Para, 1 yıl", "pct", dec=1, tip="Paranın dolar karşısındaki bir yıllık değişimi; eksi ise para değer yitirmiş")],
                   rs, nosort=True, search=False, csv="ulke-piyasa") if any(len(r) > 5 for r in rs) else None


def _kur(u: str) -> Tuple[str, int]:
    k = K.hepsi()[u].ccy
    return ("", 0) if not k or k == "USD" else D.usd_pair(k)


def _yan(P: K.Panel, us: Sequence[str], herkes: Sequence[str]) -> dict:
    """Göstergeler satırda, ülkeler sütunda; her değerin yanında dünya sırası."""
    don = {"imf": f"{P.yil}{' tahmini' if P.yil >= P.yayin // 10000 else ''}", "he": f"{P.yil}{' tahmini' if P.yil >= P.yayin // 10000 else ''}", "ay": "son ay", "db": "son yıl"}
    rs = []
    for bol, gs in BOLUM:
        for g in gs:
            q = K.G[g]
            r = {"grp": bol, "ad": U.cell(SATIR.get(g) or q.ad.replace(", GSYH'ye oranı", " ÷ GSYH"), q.tip if q.tip.startswith(q.ad) else f"{q.ad}. {q.tip}", cmd=f"WECO sirala g={g} grup=hepsi"), "don": don[q.tur] if g != "Y10" else "son kotasyon"}
            for i, u in enumerate(us):
                x = P.deger(g, u)
                if not x:
                    continue
                s = P.sira(g, u, herkes)
                r[f"v{i}"] = U.cell(K.yaz(g, x.v), x.n or x.d, "mute" if _soluk(P, g, x, P.yil) else "")
                r[f"s{i}"] = U.cell(s[0], f"{s[1]} ülke içinde, büyükten küçüğe") if s else None
            if any(f"v{i}" in r for i in range(len(us))):
                s = next((P.sira(g, u, herkes) for u in us if P.v(g, u) is not None), None)
                r["m"], r["n"] = (K.yaz(g, s[2]), s[1]) if s else (None, None)
                rs.append(r)
    kol = [U.col("ad", "Gösterge"), U.col("don", "Dönem", nm=True)]
    for i, u in enumerate(us):
        kol += [U.col(f"v{i}", AD(u), al="r"), U.col(f"s{i}", "Sıra", "int", tip=f"{AD(u)}: dünyada büyükten küçüğe kaçıncı", nm=True)]
    return U.table("Yan yana" if len(us) > 1 else "Göstergeler", kol + [U.col("m", "Dünya medyanı", al="r", nm=True), U.col("n", "Ülke sayısı", "int", nm=True)], rs, group="grp", nosort=True, search=False, limit=60, csv="ulke-kiyas", note=SOLUK)


def _cizgi(ad: str, d: Sequence[int], v: Sequence[float], renk, **kw) -> Optional[dict]:
    return U.series(ad, d, v, color=renk, **kw) if d else None


def _grafikler(P: K.Panel, us: Sequence[str], renk: Dict[str, int]) -> list:
    bas, out = P.yil - 20, []
    ay = [("POL", "Politika faizi", {"kind": "step"}, "Ay sonundaki düzey. Avro ülkelerinde Avrupa Merkez Bankası'nın mevduat faizi, avroya geçmeden önce kendi merkez bankasınınki."), ("ENF", "Yıllık enflasyon, aylık veri", {}, "Tüketici fiyatlarının bir yıl önceye göre değişimi.")]
    gr = []
    for t, b, kw, n in ay:
        ss = [_cizgi(AD(u), *U.thin([d for d in q[0] if d >= bas * 10000], [v for d, v in zip(*q) if d >= bas * 10000], 700), renk[u], slack=62, **kw) for u in us for q in (P.seri(t, u),)]
        gr.append(grafik(b, ss, range=0, dec=2, note=n + "".join(f" {AD(u)} için aylık veri yok." for u, s in zip(us, ss) if not s)))
    for g in ("PCPIEPCH", "NGDP_RPCH", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "LUR", "NGDPDPC", "PPPPC"):
        q = P.imf.get(g, {})
        ss = []
        for u in us:
            ys = [y for y in sorted(q.get(u, {})) if y >= bas]
            ss.append(_cizgi(AD(u), [y * 10000 + 101 for y in ys], [q[u][y] for y in ys], renk[u], slack=400, fc=P.sinir(g, u) * 10000 + 101) if ys else None)                                 # type: ignore[operator]
        if len(us) == 1:                                      # tek ülke: karşılaştıracak bir ölçü olsun
            gel = [u for u, z in K.hepsi().items() if "GEL" not in z.grup]
            o = [(y, med(q.get(u, {}).get(y) for u in gel)) for y in range(bas, max(q.get(us[0], {bas: 0})) + 1)]
            o = [(y, v) for y, v in o if v is not None]
            ss.append(_cizgi("Gelişen ülkeler, medyan", [y * 10000 + 101 for y, _ in o], [round(v, 3) for _, v in o], 3, slack=400, fc=(P.yayin // 10000 - 1) * 10000 + 101 if P.yayin else 0))
        gr.append(grafik(M.IMF[g][0], ss, f=K.G[g].f, range=0, xf="y", dec=1 if K.G[g].f == "pc" else None, refs=[(0, "")] if g in ("NGDP_RPCH", "GGXCNL_NGDP", "BCA_NGDPD") else [], ranges=False))
    gr = [x for x in gr if x]
    if len(gr) > 2:
        son = ", ".join(f"{AD(u)} {P.sinir('NGDP_RPCH', u)}" for u in us)
        gr[-1]["note"] = f"Kesik çizgi IMF tahminidir. Büyümede gerçekleşen son yıl: {son}."
    out += [cift(*gr[k:k + 2]) for k in range(0, len(gr), 2)]
    return out


def _yil_tablosu(P: K.Panel, u: str) -> Optional[dict]:
    son = max((y for q in P.imf.values() for y in q.get(u, {})), default=P.yil)
    ys, rs = list(range(P.yil - 7, son + 1)), []
    for g, (ad, _, _, _) in M.IMF.items():
        q = K.G[g]
        r = {str(y): {"v": x.v, "f": q.f, **({"c": "mute", "n": x.n} if x.est else {})} for y in ys for x in (P.deger(g, u, y),) if x}
        if r:
            rs.append(dict({"ad": U.cell(ad, cmd=f"WECO sirala g={g} grup=hepsi")}, **r))
    return U.table(f"{AD(u)}: yıl yıl", [U.col("ad", "Gösterge")] + [U.col(str(y), str(y), "pc", dec=1) for y in ys], rs, nosort=True, search=False, csv=f"weo-{u.lower()}", note="Soluk yıllar IMF tahminidir. Rapor yılda iki kez, nisan ve ekimde yenilenir.") if rs else None


def _yakinlar(P: K.Panel, u: str) -> Optional[dict]:
    xs = P.benzer(u, "genel", 6)
    kom = [(AD(x["u"]), f"uzaklık {tr.fmt(x['uzak'], 0)}", "str", "Göstergelerdeki yer farklarının ortalaması; yöntemi “Benzeyenler” görünümünde", "", git(u, x["u"])) for x in xs]
    return U.kv("Sayıları en yakın ülkeler", kom + [("Bütün liste", "aç", "str", "", "", f"WECO v=benzer u={u}"), ("IMF ve Dünya Bankası'nın uzun geçmişi", "ECST", "str", "", "", f"ECST {u}"), ("Dünya borsaları", "BORS", "str", "", "", "BORS")], cols=3) if xs else None

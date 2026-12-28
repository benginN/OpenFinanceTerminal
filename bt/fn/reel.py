"""Gerçekte ne kazandın: REEL. Bir hissenin ya da ülkedeki seçeneklerin kendi paranla, temettülerle ve enflasyondan sonra bıraktığı. Hesaplar bt/model/reel.py'de."""
from __future__ import annotations

import datetime as dt
import re
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .. import dil
from ..core import cal, tr
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, borsa, ev, inst, makro as M, reel as R, series, stats, ulke as K, wfin
from . import _yabanci as yb
from . import fn
from . import ui as U
from ._ortak import incoming
from ._pazar import SIM
from .makro import KAYNAK

UFUK = (1, 3, 5, 10)
SURE = [("1", "1 yıl"), ("3", "3 yıl"), ("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl"), ("0", "En eski"), ("t", "Tarih seç")]
FAIZLI = ("MEV", "GECE", "FAIZ", "FED")          # kendi son günü olmayanlar: ülkenin endeksinin gününden geriye sayılır
TUFE_BAS = 20030131


def para(v: float, ccy: str) -> str:
    """12.834 € · 10.000 TL; İngilizcede işaret önde: €12,834"""
    s, k = tr.fmt(v, 0 if abs(v) >= 100 else 2), SIM.get(ccy, ccy)
    if k == "TL":
        return f"{s} TL"                                     # çeviri motoru "TL"yi sayının yanında, düz boşlukla tanır
    return f"{k}{s}" if k in ("$", "€", "£", "¥") and dil.secili() == "en" else f"{s}\u00a0{k}"


def _tutar_gun(c) -> tuple:
    """Komuta yazılan tutar ve tarih: REEL 10000 01.01.2020 · REEL 2015"""
    n = g = None
    for a in list(c.args):
        t = a.strip()
        try:
            if re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$", t):
                g = tr.ymd(t)
            elif re.match(r"^(19|20)\d\d$", t):
                g = int(t) * 10000 + 101
            elif re.match(r"^\d{1,2}[./]\d{4}$", t):
                q = re.split(r"[./]", t)
                g = tr.ymd(dt.date(int(q[1]), int(q[0]), 1))
            elif re.match(r"^\d[\d.,]*$", t) and t not in ("1", "3", "5", "10", "20"):
                n = tr.num_in(t)
            else:
                continue
        except ValueError:
            raise UserError(f"“{t}” tarih değil", hint="Örnek: REEL 10000 01.01.2020")
        c.args.remove(a)
    return n, g


def _ulke(c) -> Tuple[ev.Ev, bool]:
    """Ölçünün ülkesi ve dolarla mı ölçüleceği. Komuta ülke adı ya da para yazılabilir: REEL AAPL almanya · REEL THYAO dolar"""
    e, dolar = ev.ev(), c.p.get("e") == "USD"
    for a in list(c.args):
        t = tr.fold(a)
        if t in ("dolar", "usd", "$"):
            dolar = True
        elif t in ("tl", "try", "lira"):
            e, dolar = ev.of("TR") or e, False
        else:
            continue
        c.args.remove(a)
    for u in K.ayikla(c.args, [x for _, x in SURE]):
        x = K.hepsi()[u].borsa
        e = ev.of(x) or e if x else e
    xs = sorted(ev.hepsi(), key=lambda x: (x.id != ev.ev().id, x.id not in ("US", "DE", "GB", "JP", "TR"), tr.fold(x.ad)))
    e = ev.of(c.opt("u", "Ülke", [(x.id, f"{x.ad} · {x.ccy}") for x in xs], e.id, kind="select")) or e
    if e.ccy == "USD":
        return e, False
    return e, c.opt("e", "Ölçü", [(e.ccy, SIM.get(e.ccy, e.ccy)), ("USD", "Dolar")], "USD" if dolar else e.ccy) == "USD"


class Hal(NamedTuple):
    """Ekranın ölçüsü: hangi ülke, hangi para, hangi enflasyon, ne kadar para."""
    e: ev.Ev
    ccy: str
    O: R.Olcu
    n: float                 # baştaki tutar
    m: float                 # her ay eklenen
    y: int                   # yıl; 0 en eski, −1 seçilen gün
    gun: int                 # seçilen başlangıç günü

    @property
    def enf(self) -> str:
        """Hangi ülkenin fiyatları"""
        return "ABD" if self.O.ulke == "USA" else self.e.ad

    def kalan(self, s: R.Seri, a: int, b: int, tol: int = 12) -> Optional[dict]:
        """a gününden b gününe: {"son": tutar, "bas": o günün alım gücüyle, "nom": %, "reel": %, "yr": yıllık reel %, "yat": yatırılan}. Aylık ekleme varsa getiriler para ağırlıklıdır."""
        if self.m:
            p = R.plan(s, self.O.f, self.n, self.m, a, b)
            return {"son": p.son, "bas": p.son / p.yatr * p.yat, "nom": (p.son / p.yat - 1) * 100, "reel": (p.son / p.yatr - 1) * 100, "yr": p.yr, "yat": p.yat, "yatr": p.yatr, "a": p.d[0], "b": p.d[-1]} if p else None
        q = R.getiri(s, a, b, self.O.f, tol)
        return {"son": self.n * (1 + q["nom"] / 100), "bas": self.n * (1 + q["reel"] / 100), "nom": q["nom"], "reel": q["reel"], "yr": q["yreel"], "yat": self.n, "yatr": self.n * (1 + q["enf"] / 100), "a": q["a"][0], "b": q["b"][0], "p0": q["a"][1], "p1": q["b"][1]} if q else None


@fn("REEL", "Gerçekte ne kazandın", "Makro", opt=("EQ", "ETF", "FON", "IDX", "W", "US", "INT", "CMD", "FX", "CRY"), alias=("VARLIK", "ALIMGUCU"), topics=("snap", "eod"), ex="REEL AAPL",
    desc="Bir hissenin ya da borsa, altın, döviz, faiz, konut ve Bitcoin'in temettülerle, kendi paranla ve enflasyondan sonra bıraktığı; ne zaman başlasaydın ne olurdu, her ay ekleseydin ne birikirdi")
def reel(c):
    n0, g0 = _tutar_gun(c)
    e, dolar = _ulke(c)
    c.title, c.sub = "Gerçekte ne kazandın", f"{e.ad} · {'USD' if dolar else e.ccy}"
    v = c.opt("v", "Görünüm", [("k", "Özet"), ("y", "Yıl yıl")], "k")
    y = c.opt("y", "Süre", SURE, "t" if g0 else "10") if v == "k" else "0"
    M.hazirla((["TUFE", "KONUT", "MEVDUAT3A", "TLREF"] if e.bist else ["ECBRATE"] if e.ccy == "EUR" else []) + ["USCPI", "FEDFUNDS", M.kod("ALTINAY")])
    if not e.bist:
        K.hazirla()
        M.imf_hepsi(["PCPIEPCH"], 0)
    ccy = "USD" if dolar else e.ccy
    O = R.olcu("USA" if dolar else e.ulke)
    if not O.ix:
        raise NoData(f"{e.ad}: enflasyon verisi henüz alınmadı", "Arka planda iniyor; birkaç dakika sonra yeniden aç.")
    if O.f(cal.today()) is None:
        raise NoData(f"{e.ad}: enflasyon verisi {tr.month(max(O.ix))} ayında kalmış", "Bugünün parasıyla hesap yapılamıyor. Veri güncellenince ekran açılır; `SRC` ekranında makro işinin durumuna bakabilirsin.")
    gun = 0
    if y == "t":
        gun = c.date("d", "Başlangıç", g0 or M._geri(cal.today(), 5)) or M._geri(cal.today(), 5)
        if gun >= cal.today():
            raise UserError("Tarih bugünden önce olmalı")
        if gun < min(O.ix) * 100 + 28:
            raise UserError(f"{e.ad}: enflasyon verisi {tr.month(min(O.ix))} ayında başlıyor", hint=f"{tr.day(M.ay_sonu(min(O.ix)))} ya da sonrasını seç")
    n = c.num("n", f"Tutar, {SIM.get(ccy, ccy)}", n0 or R.tutar(ccy), 1, 1e15, w=110) if v == "k" else R.tutar(ccy)
    m = c.num("m", "Her ay eklenen", 0, 0, 1e13, w=90) if v == "k" else 0
    H = Hal(e, ccy, O, n, m or 0, {"0": 0, "t": -1}.get(y) if y in ("0", "t") else int(y), gun)          # type: ignore[arg-type]
    kes = c.num("st", "Mevduat stopajı, %", 0, 0, 40, w=60) if e.bist and not c.r else 0
    L, yok = R.secenekler(e, dolar, kes or 0)
    if not L:
        raise NoData("Fiyat geçmişi henüz alınmadı", "Arka planda iniyor; birkaç dakika sonra yeniden aç.")
    if yok:
        c.warn(f"Geçmişi henüz inmeyen: {', '.join(yok)}. Gelince ekrana eklenir.")
    _kaynak(c, H, L)
    X = _seri(c, H) if c.r else None
    if v == "y":
        out = _yil_yil(H, L, X, c)
    elif X:
        out = _sembol(c, H, L, X)
    else:
        out = _secenek(c, H, L)
    return [x for x in out if x] + [_nasil(c, H, X, kes or 0)]


def _yer(k: str) -> str:
    """Serinin kaynağı: TCMB EVDS"""
    return KAYNAK.get(series.info(k)["src"].partition(":")[0], "")


def enf_kaynak(c, u: str) -> None:
    """Ülkenin enflasyonunun kaynak satırı; COMP ve SEAG de kullanır."""
    O, k, ad = R.olcu(u), {"TUR": "TUFE", "USA": "USCPI", "EURO": "EZCPI"}.get(u), R.ulke_adi(u)
    c.src(_yer(k) if k else "TCMB EVDS (BIS, IMF)" if O.son else "IMF WEO", None, "", f"{tr.month(O.son)}: {ad} tüketici fiyatları" if O.son else f"{ad} yıl sonu enflasyonu")


def _kaynak(c, H: Hal, L: List[R.Secenek]) -> None:
    """Enflasyonun, faizin ve fiyatların nereden geldiği."""
    yer = _yer
    enf_kaynak(c, H.O.ulke)
    if H.e.bist:
        c.src(yer("MEVDUAT3A"), None, "", "mevduat, konut")
    elif any(x.k in ("FAIZ", "FED") for x in L):
        c.src(yer("FEDFUNDS") if H.e.id == "US" else "TCMB EVDS (BIS, IMF)", None, "", "politika faizi")
    c.src("Borsa İstanbul, CNBC, Yahoo Finance, Binance" if H.e.bist else "CNBC, Yahoo Finance, Binance", min(cal.today(), max(x.s[0][-1] for x in L if x.k not in FAIZLI)), "", "fiyatlar")          # hafta sonu kotasyonu pazartesinin tarihini taşır


# --- sembol -------------------------------------------------------------------------------------------------------------------
class Sembol(NamedTuple):
    ad: str
    own: str                 # fiyatının parası
    P: R.Seri                # yalnız fiyat, kendi parasıyla
    T: R.Seri                # temettüler eklenmiş; temettüsü olmayanda P ile aynı nesne
    fx: R.Gun
    S: R.Seri                # T, ölçü parasıyla
    yarim: str               # temettü listesi eksikse nedeni
    gelen: bool              # yalnız son bir yılın kapanışı var
    dagitan: bool            # temettü dağıtabilen tür (hisse, borsa fonu)
    icinde: bool             # temettüyü kendisi sayan endeks: ayrıca eklenmez
    yerli: bool              # ölçünün ülkesinin borsasında


def _seri(c, H: Hal) -> Optional[Sembol]:
    r, own = c.r, c.r["ccy"] or "TRY"
    try:
        P = R.dizi(r, "split")
    except FetchError as x:                                  # geçmişi ilk kez iniyor: ülkenin seçenekleri beklemez
        c.warn(f"{c.code}: {x.message()}")
        return None
    if len(P[0]) < 2:
        raise NoData(f"{c.code} için fiyat geçmişi yok")
    fx = R.kur(own, H.ccy)
    if not fx:                                               # hisse yerine ülkenin seçenekleri görünür; kur gelince ekran yenilenir
        c.warn(f"{own} ile {H.ccy} arasındaki kurun geçmişi henüz inmedi; {c.code} o gelince hesaplanır.")
        return None
    gelen, yarim = r["kind"] in inst.FOREIGN and bars.coming(r), ""
    if r["kind"] in inst.FOREIGN:
        incoming(c)
        yarim = "" if gelen else yb.eksik(r, wfin.own(r))
        if yarim:
            c.warn(f"{yarim}; {c.code} temettüsüz hesaplandı, gerçek getirisi buradakinden yüksektir.")
    pay = r["kind"] in (*inst.STOCKS, "ETF")
    T = R.dizi(r, "all") if pay and not gelen and not yarim else P
    if T[0] == P[0] and abs(T[1][0] / P[1][0] - T[1][-1] / P[1][-1]) < 1e-6:
        T = P                                                # hiç temettü dağıtmamış
    endeks = r["kind"] in ("W", "IDX")
    icinde = endeks and inst.gross(r["sym"])
    ad = dil.Ham(c.code) if pay or r["kind"] == "FON" else r["name"] if not endeks else f"{r['name']} (temettülü)" if icinde else f"{r['name']} (temettü hariç)"
    return Sembol(ad, own, P, T, fx, R.cevir(T, own, H.ccy) if own != H.ccy else T, yarim, gelen, pay, icinde, getattr(borsa.of(r), "id", "TR" if r["kind"] in ("ETF", "IDX") else "") == H.e.id)


def _oran(x: float) -> str:
    return tr.pct(x, 1 if abs(x) < 99.95 else 0)


def _sembol(c, H: Hal, L: List[R.Secenek], X: Sembol) -> list:
    if len(X.S[0]) < 2:
        raise NoData(f"{c.code} için bu tarihlerde fiyat, kur ve enflasyon birlikte yok")
    son = X.S[0][-1]
    g = H.gun if H.y < 0 else M._geri(son, H.y) if H.y else max(X.T[0][0], M.ay_sonu(min(H.O.ix)))
    Z = R.zincir(X.P, X.T, X.fx, H.O.f, g)
    if not Z:
        raise NoData(f"{c.code} için bu tarihlerde fiyat, kur ve enflasyon birlikte yok")
    tam = H.y > 0 and abs((tr.to_date(Z.a) - tr.to_date(g)).days) <= R.ILERI          # istenen sürenin tamamı var
    if H.y > 0 and not tam:
        c.warn(f"{c.code} için eldeki fiyat {tr.day(Z.a)} gününde başlıyor; hesap o günden.")
    p = R.plan(X.S, H.O.f, H.n, H.m, Z.a, Z.b) if H.m else None
    out = [_manset(c, H, L, X, Z, p, tam)]
    if p:
        out.append(_birikim(H, X.ad, p))
    out += [_dort_cizgi(H, X, Z), U.row(_adim(c, H, X, Z), _ayni_para(c, H, L, X, Z), w=[1, 1.25])]
    out += _basla(H, X.S, X.ad)
    out += [U.row(_yillar(H, X.S, X.ad), _baska_ulke(c, H, X)) if (tr.to_date(X.S[0][-1]) - tr.to_date(X.S[0][0])).days > 800 else _baska_ulke(c, H, X)]
    return out


def _manset(c, H: Hal, L, X: Sembol, Z: R.Zincir, p: Optional[R.Plan], tam: bool) -> dict:
    """Bir iki cümle: ne kadar para ne oldu, enflasyondan sonra ne kaldı, aynı sürede başkası ne verdi."""
    x0, ad = para(H.n, H.ccy), X.ad
    if p:
        yat, x1 = para(p.yat, H.ccy), para(p.son, H.ccy)
        s = [f"{ad}: {H.y} yıl önce {x0} ile başlayıp her ay {para(H.m, H.ccy)} ekleseydin toplam {yat} yatırırdın; bugün {x1} ederdi." if tam else f"{ad}: {tr.day(Z.a)} günü {x0} ile başlayıp her ay {para(H.m, H.ccy)} ekleseydin toplam {yat} yatırırdın; bugün {x1} ederdi."]
        if p.yr is not None:
            s.append(f"Yatırdıkların bugünkü parayla {para(p.yatr, H.ccy)}; enflasyondan sonra yılda {_oran(p.yr)} kazanç." if p.yr >= 0 else f"Yatırdıkların bugünkü parayla {para(p.yatr, H.ccy)}; enflasyondan sonra yılda {_oran(-p.yr)} kayıp.")
        yr = p.yr
    else:
        x1, x2, yr = para(H.n * Z.ev, H.ccy), para(H.n * Z.reel, H.ccy), Z.yil
        s = [f"{ad}: {H.y} yıl önce yatırılan {x0} bugün {x1}." if tam else f"{ad}: {tr.day(Z.a)} günü yatırılan {x0} bugün {x1}."]
        r = _oran(abs(yr if yr is not None else (Z.reel - 1) * 100))
        if Z.reel >= 1:
            s.append(f"Enflasyondan sonra, o günün alım gücüyle {x2}: yılda {r} gerçek kazanç." if yr is not None else f"Enflasyondan sonra, o günün alım gücüyle {x2}: toplam {r} gerçek kazanç.")
        elif Z.ev >= 1:
            s.append(f"Ama fiyatlar daha hızlı arttı; o günün alım gücüyle {x2}: yılda {r} gerçek kayıp." if yr is not None else f"Ama fiyatlar daha hızlı arttı; o günün alım gücüyle {x2}: toplam {r} gerçek kayıp.")
        else:
            s.append(f"Enflasyonla birlikte o günün alım gücüyle {x2}: yılda {r} gerçek kayıp." if yr is not None else f"Enflasyonla birlikte o günün alım gücüyle {x2}: toplam {r} gerçek kayıp.")
    if yr is not None:
        q = []
        for k in (*(("XU100", "IDX", "SPX") if X.yerli else ("SPX", "DUNYA") if c.r["kind"] == "US" else ("DUNYA", "SPX")), "MEV", "FAIZ", "FED"):          # biri borsa, biri faiz
            x = next((x for x in L if x.k == k and x.sym != c.sym), None)
            t = H.kalan(x.s, Z.a, Z.b, x.tol) if x and not (q and (k in FAIZLI) == (q[0][2] in FAIZLI)) else None
            if t and t["yr"] is not None:
                q.append((x.ad, t["yr"], k))                                # type: ignore[union-attr]
        if len(q) >= 2:
            s.append(f"Aynı sürede yıllık gerçek getiri: {q[0][0]} {tr.pct(q[0][1], 1, True)}, {q[1][0]} {tr.pct(q[1][1], 1, True)}.")
    return U.note(" ".join(s), "oz")


def _dort_cizgi(H: Hal, X: Sembol, Z: R.Zincir) -> dict:
    """Aynı para, dört adımda: yalnız fiyat, temettüler, kendi paranla, enflasyondan sonra. Bir öncekiyle aynı olan çizgi çizilmez, neden olmadığı yazılır."""
    kat = lambda s: U.thin(s[0], [round(H.n * x, 2) for x in s[1]], 420)
    oc, hc = SIM.get(X.own, X.own), SIM.get(H.ccy, H.ccy)
    ss, yok = [], []
    if X.T is not X.P:
        if Z.P[0]:
            ss.append(U.series(f"Yalnız fiyat, {oc}", *kat(Z.P), color=2))
        else:
            yok.append("Bu tarihe uzanan geçmiş yalnız temettülü.")
        ss.append(U.series(f"Temettülerle, {oc}", *kat(Z.T), color=4))
    else:
        ss.append(U.series(f"Temettülerle, {oc}" if X.icinde else f"Yalnız fiyat, {oc}", *kat(Z.T), color=4 if X.icinde else 2))
        yok += ["Temettü listesi kaynakta eksik olduğu için temettülü çizgi yok."] if X.yarim else ["Temettüler daha inmedi."] if X.gelen else ["Bu dönemde temettü dağıtmadı."] if X.dagitan else []
    if X.own != H.ccy:
        ss.append(U.series(f"Kendi paranla, {hc}", *kat(Z.H), color=5))
    ss.append(U.series("Enflasyondan sonra", *kat(Z.R), color=1, w=2.6))
    uz = max(Z.ev, Z.top) > 8
    return U.line(f"{tr.day(Z.a)} günü yatırılan {para(H.n, H.ccy)} nereye geldi", ss, f="big", h=340, range=0, ranges=False, xf="date", log=True, logon=uz, refs=[(H.n, "başlangıç")],
                  note=" ".join(["Kalın çizgi gerçekte elinde kalan: paranın, başlangıç günündeki alım gücüyle değeri." + (" Dikey eksen logaritmiktir." if uz else "")] + yok))


def _adim(c, H: Hal, X: Sembol, Z: R.Zincir) -> dict:
    """Fiyattan elde kalana: her adım bir öncekinin üstüne."""
    pr = SIM.get(H.ccy, H.ccy)
    rows = [{"ad": f"Başlangıç, {tr.day(Z.a)}", "x": H.n}]
    son = H.n

    def ekle(ad, kat: float, tip: str = "", **kw) -> None:
        nonlocal son
        x = son * kat
        rows.append(dict({"ad": U.cell(ad, tip) if tip else ad, "p": (kat - 1) * 100, "f": x - son, "x": x}, **kw))
        son = x
    if X.icinde:
        ekle("Fiyat ve temettüler", Z.top, "Endeks dağıtılan temettüleri kendisi sayar")
    elif Z.fiyat:
        ekle("Fiyat", Z.fiyat, f"Kapanışlar, {X.own}; bölünmeler düzeltilmiş" if X.dagitan else "")
        if X.T is not X.P:
            ekle("Temettüler", Z.top / Z.fiyat, "Dağıtıldığı gün aynı hisseye yatırılmış sayılır", cmd=f"{c.sym} DVD" if c.r["kind"] in inst.STOCKS else None)
    else:
        ekle("Fiyat ve temettüler", Z.top, "Bu tarihte yalnız temettüsü içinde olan kapanışlar var")
    if X.own != H.ccy:
        ekle(f"Kur, {X.own} → {H.ccy}", Z.ev / Z.top, f"Bir {X.own}, başta {tr.fmt(X.fx(Z.a), 4)}; sonda {tr.fmt(X.fx(Z.b), 4)} {H.ccy}", cmd=f"{X.own}{H.ccy} GP" if inst.find(f"FX:{X.own}{H.ccy}") else None)
    ekle("Enflasyon", 1 / Z.enf, f"{H.enf}: fiyatlar bu sürede {tr.pct((Z.enf - 1) * 100, 1)} arttı", cmd="WECO " + H.e.ad if not H.e.bist else "MAC enflasyon")
    rows.append({"ad": U.cell("Gerçekte elinde kalan", "Başlangıç günündeki alım gücüyle"), "p": (Z.reel - 1) * 100, "f": son - H.n, "x": son, "_s": "b"})
    return U.table(f"Adım adım: {para(H.n, H.ccy)} nasıl {para(H.n * Z.reel, H.ccy)} oldu", [U.col("ad", "Adım", w="wide"), U.col("p", "Etkisi", "pct", dec=1), U.col("f", f"Fark, {pr}", "n0", cs=True), U.col("x", f"Tutar, {pr}", "n0")], rows, nosort=True, search=False,
                   note=None if X.T is X.P else "Temettüden kesilen vergi düşülmedi." if X.yerli else "Yabancı temettüden kaynakta vergi kesilir, çoğu ülkede %10–30; burada düşülmedi.")


def _ayni_para(c, H: Hal, L: List[R.Secenek], X: Sembol, Z: R.Zincir) -> dict:
    """Aynı gün aynı para başka yere konsaydı."""
    pr, rows, yok = SIM.get(H.ccy, H.ccy), [], []
    for x in [R.Secenek("X", X.ad, 8, X.S)] + [x for x in L if x.sym != c.sym]:
        q = H.kalan(x.s, Z.a, Z.b, x.tol)
        if not q:
            yok.append(x.ad)
            continue
        rows.append({"ad": U.cell(x.ad, x.tip, cmd=f"{x.sym} REEL" if x.sym else None), "x": q["son"], "b": q["bas"], "y": q["yr"] if q["yr"] is not None else q["reel"], **({"_s": "hl"} if x.k == "X" else {})})
        yat = q
    rows.sort(key=lambda r: -r["y"])
    e = H.O.f(Z.b) / H.O.f(Z.a)                                                      # type: ignore[operator]
    i = next((j for j, r in enumerate(rows) if r["y"] < 0), len(rows))
    rows.insert(i, {"ad": U.cell("Enflasyonla başa baş", "Alım gücünü korumak için gereken tutar"), "x": yat["yatr"] if H.m else H.n * e, "b": yat["yat"] if H.m else H.n, "y": 0.0, "_s": "b"})
    return U.table("Aynı para başka yerde", [U.col("ad", "Nereye", w="wide"), U.col("x", f"Bugün, {pr}", "n0"), U.col("b", f"Gerçek, {pr}", "n0", tip="Enflasyondan sonra: başlangıç günündeki alım gücüyle"), U.col("y", "Yılda, gerçek" if Z.gun > 300 else "Gerçek", "pct", dec=1, heat=True, tip="Enflasyondan sonra yıllık bileşik getiri")],
                   rows, sort=None, search=False, note="Aynı günler arasında, aynı tutar" + (f" ve her ay {para(H.m, H.ccy)}." if H.m else ".") + (f" O tarihte verisi olmayan: {', '.join(yok)}." if yok else ""))


def _birikim(H: Hal, ad: str, p: R.Plan) -> dict:
    hc = SIM.get(H.ccy, H.ccy)
    ss = [U.series("Birikimin değeri", *U.thin(p.d, [round(x, 2) for x in p.v], 400), color=1, w=2.6), U.series("Yatırdığın, o günkü alım gücüne çevrilmiş", *U.thin(p.d, [round(x, 2) for x in p.r], 400), color="mute", dash=True), U.series("Yatırdığın", *U.thin(p.d, [round(x, 2) for x in p.y], 400), color=2)]
    return U.line(f"Her ay ekleyerek, {hc}", ss, f="big", h=300, range=0, ranges=False, xf="date", log=True, note=f"{p.n} ödeme; her biri o ayın aynı günündeki, borsa kapalıysa önceki kapanışla. Kesikli çizginin üstü enflasyonu yenmiş demektir.")


# --- ne zaman başlasaydın --------------------------------------------------------------------------------------------------------
def _basla(H: Hal, s: R.Seri, ad: str) -> list:
    """En kötü ne zaman başlasaydım, en iyi ne zaman? Kayan dönemler: her ay sonunda başlayan 1, 3, 5, 10, 20 yıl."""
    q = {y: R.donemler(s, H.O.f, y) for y in (*UFUK, 20)}
    D = {y: R.dagilim(x) for y, x in q.items()}
    rows, hc = [], SIM.get(H.ccy, H.ccy)
    ay = lambda m: tr.month(m, True)
    for y, d in D.items():
        if d:
            t = lambda r: f"{ay(r[0])} sonunda konan {para(H.n, H.ccy)}, {y} yıl sonra o günün alım gücüyle {para(H.n * (1 + r[1] / 100) ** y, H.ccy)}"
            rows.append({"y": f"{y} yıl", "p": U.cell(d["pay"], f"{d['n']} dönem"), "k": U.cell(d["kotu"][1], t(d["kotu"])), "kg": ay(d["kotu"][0]), "m": d["med"], "i": U.cell(d["iyi"][1], t(d["iyi"])), "ig": ay(d["iyi"][0]), "s": d["son"][1]})
    if not rows:
        return []
    u = ([y for y in (10, 5, 3, 1) if D[y] and D[y]["n"] >= 36] or [y for y in (10, 5, 3, 1) if D[y]])[:2]          # üç yıldan az başlangıç ayı olan süre cümleye konmaz
    b, d = u[0], D[u[0]]
    k, i = d["kotu"], d["iyi"]                                                                                                       # type: ignore[index]
    bas = f"{b} yıl beklemek yetti mi? {tr.month(d['kotu'][0])} sonunda başlayan yılda {tr.pct(k[1], 1, True)}, {tr.month(i[0])} sonunda başlayan {tr.pct(i[1], 1, True)} gerçek getiri aldı."          # type: ignore[index]
    n, p = d["n"], d["pay"]                                                                                                          # type: ignore[index]
    bas += " " + (f"{n} başlangıç ayının hepsi enflasyonu geçti." if p == 100 else f"{n} başlangıç ayının hiçbiri enflasyonu geçemedi." if p == 0 else f"{n} başlangıç ayının {tr.pct(p, 0 if 1 <= p <= 99 else 1)} kadarı enflasyonu geçti.")
    ss = [U.series(f"Sonraki {y} yıl", [M.ay_sonu(m) for m, _ in q[y]], [round(x, 2) for _, x in q[y]], color=1 if y == b else 2, w=2.4 if y == b else 1.4) for y in u]
    return [U.note(bas, "", "En kötü ve en iyi başlangıç."),
            U.row(U.line("Başladığın aya göre yıllık gerçek getiri", ss, f="pct", dec=0, h=260, range=0, ranges=False, xf="ym", refs=[(0, "enflasyon")], marks=[(M.ay_sonu(k[0]), "en kötü", "down"), (M.ay_sonu(i[0]), "en iyi", "up")], note="Yatay eksen başlangıç ayıdır; değer, o ay sonunda alıp o kadar yıl beklemenin yıllık getirisi."),
                  U.table("Ne kadar beklersen", [U.col("y", "Bekleme"), U.col("p", "Kazandırdı", "pc", dec=0, heat="seq", tip="Her ay sonunda başlayan dönemlerin kaçında alım gücü arttı. Dönemler iç içe geçer; bağımsız gözlem sayısı çok daha azdır"), U.col("k", "En kötü", "pct", dec=1, tip="Yıllık, enflasyondan sonra"), U.col("kg", "başlangıcı"), U.col("m", "Ortanca", "pct", dec=1), U.col("i", "En iyi", "pct", dec=1), U.col("ig", "başlangıcı"), U.col("s", "Son", "pct", dec=1, tip="Bugün biten dönem")],
                          rows, nosort=True, search=False, note="Yıllık bileşik, enflasyondan sonra. Geçmişteki sıklık gelecek için olasılık değildir."), w=[1.1, 1])]


def _yillar(H: Hal, s: R.Seri, ad: str) -> Optional[dict]:
    """Takvim yıllarının gerçek getirisi."""
    b, cs, vs = s[0][-1], [], []
    for y in range(max(s[0][0] // 10000 + 1, b // 10000 - 24), b // 10000 + 1):
        q = M.getiri(s, (y - 1) * 10000 + 1231, min(b, y * 10000 + 1231), H.O.f, 40)
        if q:
            cs.append(str(y))
            vs.append(round(q["reel"], 2))
    if len(cs) < 3:
        return None
    return U.bars("Yıl yıl gerçek getiri", cs, [{"name": "Gerçek getiri", "v": vs}], f="pct", dec=0, sign=True, h=230, note=f"{sum(1 for x in vs if x > 0)} / {len(vs)} yılda enflasyonun üstünde. Son çubuk bu yılın bugüne kadarki kısmıdır.")


def _baska_ulke(c, H: Hal, X: Sembol) -> Optional[dict]:
    """Aynı varlık başka ülkedeki yatırımcıya ne kazandırdı: kur ve enflasyon farkı."""
    ids = list(dict.fromkeys([H.e.id, "US", "DE", "GB", "JP", "TR", "IN", "BR"]))[:7]
    rows = []
    for i in ids:
        e = ev.of(i)
        o, fx = R.olcu(e.ulke), R.kur(X.own, e.ccy)                    # type: ignore[union-attr]
        if not o.ix or not fx:
            continue
        s = R.cevir(X.T, X.own, e.ccy)                                  # type: ignore[union-attr]
        r: dict = {"u": U.cell(e.ad, "", cmd=f"{c.sym} REEL u={i}"), "c": e.ccy, **({"_s": "hl"} if i == H.e.id else {})}          # type: ignore[union-attr]
        for y in (1, 5, 10):
            q = R.getiri(s, M._geri(s[0][-1], y), s[0][-1], o.f) if s[0] else None
            if q:
                r[f"n{y}"], r[f"r{y}"] = q["ynom"], q["yreel"]
        if len(r) > 3:
            rows.append(r)
    if len(rows) < 2:
        return None
    cols = [U.col("u", "Yatırımcının ülkesi", w="wide"), U.col("c", "Para")]
    for y in (1, 5, 10):
        cols += [U.col(f"n{y}", "Getiri", "pct", dec=1, top=f"{y} yıl", tip="Kendi parasıyla, yıllık bileşik, enflasyon düşülmeden"), U.col(f"r{y}", "Gerçek", "pct", dec=1, heat=True, top=f"{y} yıl", tip="Kendi ülkesinin enflasyonundan sonra, yıllık bileşik")]
    return U.table("Başka ülkedeki yatırımcıya", cols, rows, nosort=True, search=False, note="Yıllık bileşik. Ülkeler arasındaki fark, kurun ve enflasyonun farkıdır; varlık aynı varlık.")


# --- sembolsüz: ülkenin seçenekleri -----------------------------------------------------------------------------------------------------
def _uclar(H: Hal, L: Sequence[R.Secenek]) -> Tuple[Dict[str, R.Seri], Callable[[str, int], Tuple[int, int]]]:
    """Her varlığın kendi son gününden geriye sayan dönem işlevi; faiz ve enflasyon ülkenin endeksinin gününü izler (makro.donem ile aynı kural)."""
    V = {x.k: x.s for x in L}
    V["XU100"] = V.get("XU100") or V.get("IDX") or V.get("SPX") or L[0].s
    return V, lambda k, y: M.donem(V, "MEV" if k in FAIZLI else k, y)


def _secenek(c, H: Hal, L: List[R.Secenek]) -> list:
    f, ccy, pr = H.O.f, H.ccy, SIM.get(H.ccy, H.ccy)
    V, donem = _uclar(H, L)
    ref = M.son_gun(V)
    ilk = max(M.ay_sonu(min(H.O.ix)), min(x.s[0][0] for x in L))
    uc = lambda k: (H.gun, donem(k, 1)[1]) if H.y < 0 else donem(k, H.y) if H.y else (ilk, donem(k, 1)[1])
    a, b = uc("")
    if H.y < 0:                                              # tarihten bugüne: faiz ve enflasyon bugüne kadar
        b = cal.today()
        uc = lambda k: (H.gun, b)
    p0, p1 = f(a), f(b)
    if not p0 or not p1:
        raise NoData(f"{H.enf}: enflasyon verisi {tr.day(a)} gününe kadar gitmiyor", "Daha yeni bir tarih seç.")
    e = p1 / p0
    rows, yok = [], []
    for x in L:
        q = H.kalan(x.s, *uc(x.k), x.tol)
        if not q:
            yok.append(x.ad)
            continue
        ip = " ".join(z for z in (x.tip and x.tip + ".", f"{tr.day(q['a'])} – {tr.day(q['b'])}") if z)
        rows.append({"k": x.k, "ad": U.cell(x.ad, ip, cmd=f"{x.sym} REEL" if x.sym else None), "_ad": x.ad, "x": q["son"], "b": q["bas"], "n": q["nom"], "r": q["reel"], "y": q["yr"]})
    rows.sort(key=lambda r: -r["r"])
    out = [_manset_ulke(H, rows, a, e)]
    nakit = H.kalan(([a, b], [1.0, 1.0]), a, b)
    kes = {"ad": U.cell("Enflasyonla başa baş", "Alım gücünü korumak için gereken tutar"), "x": nakit["yatr"] if nakit else H.n * e, "b": nakit["yat"] if nakit else H.n, "n": ((nakit["yatr"] / nakit["yat"] if nakit else e) - 1) * 100, "r": 0.0, "y": 0.0 if H.y > 0 or (tr.to_date(b) - tr.to_date(a)).days > 300 else None, "_s": "b"}
    i = next((j for j, r in enumerate(rows) if r["r"] < 0), len(rows))
    tab = rows[:i] + [kes] + rows[i:]
    if nakit:
        tab.append({"ad": U.cell("Nakit", f"Yastık altındaki {pr}"), "x": nakit["son"], "b": nakit["bas"], "n": nakit["nom"], "r": nakit["reel"], "y": nakit["yr"]})
    baslik = f"{H.y} yıl önce konan {para(H.n, ccy)} bugün" if H.y > 0 else f"{tr.day(a)} günü konan {para(H.n, ccy)} bugün"
    out.append(U.row(_yol(H, L, uc, a, b), U.table(baslik, [U.col("ad", "Nereye", w="wide"), U.col("x", f"Bugün, {pr}", "n0"), U.col("b", f"Gerçek, {pr}", "n0", tip="Enflasyondan sonra: başlangıç günündeki alım gücüyle"), U.col("n", "Getiri", "pct", dec=1, tip="Enflasyon düşülmeden, toplam"), U.col("r", "Gerçek", "pct", dec=1, heat=True, tip="Enflasyondan sonra, toplam"), U.col("y", "Yılda", "pct", dec=1, tip="Enflasyondan sonra, yıllık bileşik")],
                                               tab, sort=None, search=False, note="Satıra tıklayınca o varlığın ayrıntısı açılır." + (f" Her ay {para(H.m, ccy)} eklenmiş; yıllık oran para ağırlıklıdır." if H.m else "") + (f" O tarihte verisi olmayan: {', '.join(yok)}." if yok else "") + (" 2005 öncesi tutar yeni TL olarak girilir: 1.000.000 eski TL = 1 TL." if a < 20050101 and ccy == "TRY" else "")), w=[1, 1]))
    out += _dortlu(c, H, L, V, donem, ref)
    out += _siklik(H, L)
    out.append(_isi(H, L, V, ref))
    return out


def _manset_ulke(H: Hal, rows: List[dict], a: int, e: float) -> dict:
    x0, x1, art = para(H.n, H.ccy), para(H.n * e, H.ccy), tr.pct((e - 1) * 100, 0 if e > 1.1 else 1)
    s = [f"{H.enf}: fiyatlar {H.y} yılda {art} arttı. O gün {x0} ile alınanı bugün almak için {x1} gerekiyor." if H.y > 0 else f"{H.enf}: fiyatlar {tr.day(a)} gününden beri {art} arttı. O gün {x0} ile alınanı bugün almak için {x1} gerekiyor."]
    if len(rows) >= 3:
        i, k, g = rows[0], rows[-1], sum(1 for r in rows if r["r"] > 0)
        s.append(f"Aynı parayla en çok kazandıran {i['_ad']}: bugün {para(i['x'], H.ccy)}. En geride kalan {k['_ad']}: {para(k['x'], H.ccy)}.")
        s.append(f"{len(rows)} seçenekten {g} tanesi enflasyonu geçti.")
    return U.note(" ".join(s), "oz")


def _yol(H: Hal, L, uc, a: int, b: int) -> dict:
    """Alım gücünün seyri; en çok yedi çizgi."""
    ss, yok = [], []
    for x in L:
        if len(ss) >= 7 or x.k in ("GECE", "TL", "YEREL", "BTC", "EUR"):
            yok.append(x.ad)
            continue
        d, v = M.reel_ay(x.s, H.O.f, uc(x.k)[0], 40)
        if len(d) > 1:
            ss.append(U.series(x.ad, *U.thin(d, [round(H.n * q / 100, 2) for q in v], 300), color=x.renk, slack=70))
        else:
            yok.append(x.ad)
    uz = any(max(s["v"]) > 8 * H.n for s in ss)
    return U.line(f"{para(H.n, H.ccy)} tutarın alım gücü", ss, f="big", h=360, range=0, ranges=False, xf="ym", log=True, logon=uz, refs=[(H.n, "enflasyon")], note="Çizgi başlangıcın üstündeyse o varlık enflasyonu yenmiş demektir." + (" Dikey eksen logaritmiktir." if uz else "") + (f" Çizilmeyen: {', '.join(yok)}." if yok else ""))


def _dortlu(c, H: Hal, L, V, donem, ref: int) -> list:
    """1, 3, 5, 10 yılda getiri ve gerçek getiri."""
    f = H.O.f
    g = c.opt("g", "Getiri", [("t", "Toplam"), ("y", "Yıllık")], "t")
    yl = lambda x, y: x ** (1 / y) if g == "y" else x
    enf = {y: f(ref) / f(a) for y in UFUK for a in donem("", y)[:1] if f(a) and f(ref)}
    rs = []
    for x in L:
        r: dict = {"ad": U.cell(x.ad, x.tip, cmd=f"{x.sym} REEL" if x.sym else None)}
        for y in UFUK:
            q = R.getiri(x.s, *donem(x.k, y), f, x.tol)
            if q:
                r[f"n{y}"], r[f"r{y}"] = (yl(1 + q["nom"] / 100, y) - 1) * 100, (yl(1 + q["reel"] / 100, y) - 1) * 100
        rs.append(r)
    nakit = {"ad": U.cell("Nakit", f"Yastık altındaki {SIM.get(H.ccy, H.ccy)}"), **{f"n{y}": 0.0 for y in enf}, **{f"r{y}": (yl(1 / e, y) - 1) * 100 for y, e in enf.items()}}
    foot = {"ad": "Enflasyon", **{f"n{y}": (yl(e, y) - 1) * 100 for y, e in enf.items()}}
    cols = [U.col("ad", "Varlık", w="wide")]
    for y in UFUK:
        cols += [U.col(f"n{y}", "Getiri", "pct", dec=1, top=f"{y} yıl", tip="Enflasyon düşülmeden"), U.col(f"r{y}", "Gerçek", "pct", dec=1, heat=True, top=f"{y} yıl", tip="Enflasyondan sonra")]
    return [U.table("Bir, üç, beş ve on yılda", cols, rs + [nakit], foot=foot, sort=None, search=False, note=("Yıllık bileşik oran." if g == "y" else "Dönemin toplamı.") + f" Süre her varlığın kendi son fiyat gününden geriye sayılır; faiz, nakit ve enflasyonda {tr.day(ref)} gününden." + (" Konutta son ay henüz yayımlanmadıysa dönem ve enflasyon bir ay önce biter." if H.e.bist else ""))]


def _siklik(H: Hal, L) -> list:
    """Enflasyonu ne sıklıkta yendi, en derin gerçek kayıp."""
    ws = []
    for x in L:
        r: dict = {"ad": x.ad}
        for y in UFUK:
            d = R.dagilim(R.donemler(x.s, H.O.f, y))
            if d:
                r[f"w{y}"] = U.cell(d["pay"], f"{d['n']} dönem. Yıllık gerçek getirinin ortancası {tr.pct(d['med'], 1, True)}; en kötüsü {tr.pct(d['kotu'][1], 1, True)} ({tr.month(d['kotu'][0])}), en iyisi {tr.pct(d['iyi'][1], 1, True)} ({tr.month(d['iyi'][0])})")
        d, v = M.reel_ay(x.s, H.O.f)
        m = stats.max_dd(d, v) if len(d) > 24 else None
        if m:
            ay = lambda g: tr.month(g // 100, True)
            r.update(bas=ay(d[0]), dd=m["dd"], tp=f"{ay(m['peak'])} – {ay(m['low'])}", rc=ay(m["rec"]) if m["rec"] else "hâlâ altında", sm=(v[-1] / max(v) - 1) * 100)
        if len(r) > 1:
            ws.append(r)
    return [U.table("Enflasyonu ne sıklıkta yendi, en kötüsü ne oldu", [U.col("ad", "Varlık", w="wide"), U.col("bas", "Veri başı")] + [U.col(f"w{y}", f"{y} yıl", "pc", dec=0, heat="seq", tip=f"Her ay sonunda başlayan {y} yıllık dönemlerin kaçında enflasyonun üstünde getiri var. Dönemler iç içe geçer; bağımsız gözlem sayısı azdır.") for y in UFUK]
                    + [U.col("dd", "En derin gerçek kayıp", "pct", dec=0), U.col("tp", "Tepe – dip"), U.col("rc", "Toparlandı"), U.col("sm", "Şimdi tepeye göre", "pct", dec=0, tip="Bugünkü alım gücü, tarihinin en yüksek ay sonu değerine göre")], ws, nosort=True, search=False,
                    note="Yıl sütunları: enflasyonu yenen dönemlerin payı. Geçmişteki sıklık gelecek için olasılık değildir.")] if ws else []


def _isi(H: Hal, L, V, ref: int) -> Optional[dict]:
    """Başlangıç yılına göre 100 birimin bugünkü alım gücü."""
    f, b = H.O.f, ref
    bas = max(min(H.O.ix) // 100 + 1, min(x.s[0][0] for x in L) // 10000 + 1, b // 10000 - 24)
    ys = list(range(b // 10000, bas - 1, -1))
    h = []
    for y in ys:
        a = (y - 1) * 10000 + 1231
        p, q = f(a), f(b)
        h.append([(lambda z: 100 + z["reel"] if z else None)(R.getiri(x.s, a, M.son_gun(V, "MEV" if x.k in FAIZLI else x.k), f, x.tol)) for x in L] + [100 * p / q if p and q else None])
    return U.heat("Yılın başında konan 100 birim bugün kaç birimlik alım gücü", [str(y) for y in ys], [x.ad for x in L] + ["Nakit"], h, f="n0", scale="div", lo=0, hi=200, note="100: enflasyonla başa baş; kırmızı altı, mavi üstü. Boş hücre: o yılın başında veri yok.") if len(ys) > 1 else None


def _yil_yil(H: Hal, L, X: Optional[Sembol], c) -> list:
    b, f = cal.today(), H.O.f
    g = c.opt("g", "Getiri", [("r", "Gerçek"), ("n", "Nominal")], "r")
    L = ([R.Secenek("X", X.ad, 8, X.S, c.sym)] if X else []) + [x for x in L if not (X and x.sym == c.sym)]
    ad = {x.k: x.ad for x in L}
    rs, bir = [], {}
    bas = max(min(H.O.ix) // 100 + 1, min(x.s[0][0] for x in L) // 10000 + 1, b // 10000 - 40)
    for y in range(b // 10000, bas - 1, -1):
        a, z = (y - 1) * 10000 + 1231, min(b, y * 10000 + 1231)
        q = {x.k: M.getiri(x.s, a, z, f, max(x.tol, 12)) for x in L}
        w = sorted(((v["reel"], k) for k, v in q.items() if v), reverse=True)          # yıl sonuna ulaşmayan seri o yıl sayılmaz
        p0, p1 = f(a), f(z)
        if not w or not p0 or not p1:
            continue
        s = [(r, k) for r, k in w if k != "X"]
        if y < b // 10000 and s:
            bir.setdefault(s[0][1], []).append(y)
        rs.append({"y": f"{y} (bugüne)" if y == b // 10000 else str(y), "_y": y, "e": (p1 / p0 - 1) * 100, **{k: (v["reel"] if g == "r" else v["nom"]) if v else None for k, v in q.items()}, "_r": {k: v["reel"] for k, v in q.items() if v},
                   "b": ad[s[0][1]] if s else None, "w": ad[s[-1][1]] if s else None, "n": f"{sum(1 for r, _ in s if r > 0)} / {len(s)}"})
    tam, oz = [r for r in rs if r["_y"] < b // 10000], []
    for x in L:
        rl = [r["_r"][x.k] for r in tam if x.k in r["_r"]]
        if len(rl) >= 3:
            oz.append({"ad": x.ad, "n": len(rl), "p": 100 * sum(1 for v in rl if v > 0) / len(rl), "b": len(bir.get(x.k, [])), "m": stats.median(rl), "lo": min(rl), "hi": max(rl), "s": stats.std(rl), **({"_s": "hl"} if x.k == "X" else {})})
    for r in rs:
        r.pop("_r"), r.pop("_y")
    return [U.table("Yıl yıl gerçek getiri" if g == "r" else "Yıl yıl nominal getiri", [U.col("y", "Yıl"), U.col("e", "Enflasyon", "pc", dec=1)] + [U.col(x.k, x.ad, "pct", dec=0, heat=True) for x in L] + [U.col("b", "En iyi"), U.col("w", "En kötü"), U.col("n", "Enflasyonu yenen")], rs, nosort=True, search=False,
                    note=("Gerçek: enflasyondan sonra." if g == "r" else "Nominal: enflasyon düşülmeden.") + " Aralık sonundan aralık sonuna."),
            U.table("Tam yılların özeti", [U.col("ad", "Varlık", w="wide"), U.col("n", "Yıl", "int"), U.col("p", "Enflasyonu yendiği yıllar", "pc", dec=0), U.col("b", "En iyi olduğu yıl sayısı", "int"), U.col("m", "Ortanca gerçek getiri", "pct", dec=1), U.col("lo", "En kötü yıl", "pct", dec=0), U.col("hi", "En iyi yıl", "pct", dec=0), U.col("s", "Oynaklık, puan", "n0", tip="Yıllık gerçek getirilerin standart sapması")], oz, nosort=True, search=False)]


# --- nasıl hesaplandı ------------------------------------------------------------------------------------------------------------------------
def _nasil(c, H: Hal, X: Optional[Sembol], kes: float) -> dict:
    O, xs = H.O, ["Gerçek getiri: varlığın ölçü parasıyla artışının, aynı günler arasında fiyatlardaki artışa oranı."]
    if O.ulke == "TUR":
        xs.append(f"Enflasyon TÜİK'in tüketici fiyat endeksiyle (TÜFE) ölçülür. {series.cpi_note()} Yeni veri gelince düzelir; ay içindeki günler iki ay sonu arasında ara değerdir.")
    elif O.ulke == "USA":
        xs.append(f"Enflasyon ABD'nin mevsim etkisi ayıklanmamış tüketici fiyat endeksiyle ölçülür. Son açıklanan {tr.month(O.son)} ayının; sonrası son üç ayın hızıyla, en çok altı ay uzatılır. ABD Ekim 2025'i hiç açıklamadı; o ay komşularının arasından geçer.")
    elif O.son:
        xs.append(f"Enflasyon {H.enf} için ülkenin tüketici fiyat endeksiyle ölçülür (IMF derlemesi). Son açıklanan {tr.month(O.son)} ayının; sonrası son üç ayın hızıyla, en çok altı ay uzatılır.")
        if O.ulke == "GBR":
            xs.append("İngiltere'de konut gideri dahil endeks (CPIH) kullanılır; manşet orandan biraz ayrılır.")
        xs.append(f"{tr.month(O.ilk)} öncesi IMF'nin yıl sonu enflasyonundan kurulur; yıl içindeki aylar iki aralık arasında ara değerdir.")
    else:
        xs.append(f"{H.enf} için aylık fiyat endeksi elde yok: enflasyon IMF'nin yıl sonu oranlarından kurulur, bu yılınki tahmindir. Sonuçlar bu yüzden yaklaşıktır.")
    if X:
        yab = c.r["kind"] in inst.FOREIGN
        if X.T is not X.P:
            xs.append("Temettüler hak kullanım gününde aynı hisseye yatırılmış sayılır; temettü vergisi düşülmez.")
        if X.own != H.ccy:
            xs.append(f"{X.own} ile yazılan fiyat her gün o günün kuruyla {H.ccy} yapılır.")
        if c.r["kind"] in ("W", "IDX"):
            xs.append("Bu endeks dağıtılan temettüleri kendisi sayar; ayrıca eklenmez." if inst.gross(c.sym) else "Bu bir fiyat endeksidir: şirketlerin dağıttığı temettü içinde yoktur, gerçek getiri bundan yüksektir.")
        if c.r["kind"] in inst.STOCKS:
            xs.append("Bugün bildiğin bir hisseyi geçmişe götürmek seçim yanlılığı taşır; batan şirketler akla gelmez.")
    if H.e.bist and not X:
        t = c.daily("reel:temettu", cal.today(), M.temettu_payi)
        xs.append(f"BIST 100 temettü hariçtir. Temettü 1996'dan beri yılda ortalama {tr.fmt(t[0], 1)} puan eklemiş (temettü dahil endeksle kıyas)." if t else "BIST 100 temettü hariçtir.")
        xs.append(f"Mevduat: bankaların üç aya kadar vadeli TL mevduata uyguladığı ortalama faiz. TCMB'nin yıllık bileşik yayımladığı oran {series.TERM} günlük vadeye çevrilir, kazanç her vadede anaparaya eklenir.")
        xs.append(f"Mevduatta bütün yıllar için %{tr.fmt(kes, 1)} stopaj düşüldü." if kes else "Mevduatta vergi düşülmedi; stopaj oranını yukarıdan girebilirsin.")
        xs.append("Konut: TCMB konut fiyat endeksi. Kira geliri, vergi ve bakım gideri içinde değildir.")
    elif not X:
        xs.append("Kısa vadeli faiz, merkez bankasının politika faiziyle yaklaşık mevduattır; eksi faiz dönemi sıfır sayılır. Bankanın gerçekte verdiği faiz genelde biraz altındadır.")
    xs.append("Alım satım makası, komisyon ve kişisel vergi hiçbirinde yok. Geçmiş getiri geleceği söylemez.")
    return U.text("Nasıl hesaplandı", "\n".join(xs))

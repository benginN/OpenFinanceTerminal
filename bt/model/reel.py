"""Gerçekte ne kazandım (REEL): bir varlığın herhangi bir ülkedeki yatırımcıya kendi parasıyla, temettülerle ve enflasyondan sonra bıraktığı.

Zincir dört halkadır: fiyat → temettü → kur → enflasyon. Enflasyon ülkenin yayımladığı tüketici fiyat endeksidir ve tek yerden, buradan okunur:
portföyün (PORT), grafiğin (GP) ve karşılaştırmanın (COMP) "reel"i de aynı endekstir. Dışarıya verilenler: endeks, duzelt, yillik (ülke: IMF kodu, ev().ulke).
"""
from __future__ import annotations

import datetime as dt
import os
import time
from bisect import bisect_right
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.log import log
from . import bars, dunya, ev, inst, makro as M, series, stats, ulke

Seri = Tuple[List[int], List[float]]
Gun = Callable[[int], Optional[float]]
YIL_SONU = "PCPIEPCH"      # IMF: yıl sonu enflasyonu
ILERI = 15                 # başlangıç günündeki fiyat yoksa en çok bu kadar gün sonraki ilk fiyat alınır


# --- fiyat endeksi --------------------------------------------------------------------------------------------------------------
class Olcu(NamedTuple):
    """Bir ülkenin fiyat düzeyi."""
    ulke: str                # IMF kodu
    ix: Dict[int, float]     # {202611: düzey}, ay sonu
    f: Gun                   # gün → düzey; ay içi iki ay sonunun arasından geçer
    ilk: int                 # ülkenin yayımladığı ilk ay; daha eskisi IMF'nin yıl sonu enflasyonundan
    son: int                 # yayımladığı son ay; 0: aylık endeksi yok ya da kesilmiş, düzey IMF'nin yıl sonu enflasyonundan

    @property
    def yak(self) -> bool:
        return not self.son


def _aylik(u: str) -> Dict[int, float]:
    """Yayımlanmış aylar. Türkiye, ABD ve Avro Bölgesi MAC'taki uzun serilerden, ötekiler EVDS'in dağıttığı IMF serilerinden (2010'dan beri)."""
    if u == "TUR":
        return series.cpi_index()
    s = {"USA": "USCPI", "EURO": "EZCPI"}.get(u)
    return ({d // 100: v for d, v in zip(*M.oku(s))} if s else {}) or ulke.tufe_seri(u)


def _imf(u: str) -> Dict[int, float]:
    """Yıl sonu enflasyonu, %: {2026: 2.4}; içinde bulunulan yıl ve sonrası tahmindir."""
    q = M.imf_hepsi([YIL_SONU], 0)[0].get(YIL_SONU, {}).get(u, {})
    return ulke._yil_sonu({u: q})[u]


def _uzat(ay: Dict[int, float], yil: Dict[int, float], bugun: int) -> Tuple[Dict[int, float], bool]:
    """Aylık endeksin öncesine yıl sonu enflasyonundan aralık düzeyleri ekler; seri yoksa ya da bugüne uzatılamayacak kadar eskiyse sonrasına da.
    Dönen: (endeks, son ay ülkenin kendisinden mi). Aradaki ayları makro.endeks_at doldurur."""
    ix, by = dict(ay), bugun // 100
    if not ix:
        y0 = by + 1
        while y0 in yil:
            y0 -= 1
        if y0 >= by:
            return {}, False
        ix[y0 * 100 + 12] = 100.0
    else:
        y = min(ix) // 100 if min(ix) % 100 == 12 else next((k // 100 for k in sorted(ix) if k % 100 == 12), 0)
        while y in yil and ix.get(y * 100 + 12) and yil[y] > -100:
            ix.setdefault((y - 1) * 100 + 12, ix[y * 100 + 12] / (1 + yil[y] / 100))
            y -= 1
    if ay and M.endeks_at(ay, bugun) is not None:
        return ix, True
    y = max(k for k in ix if k % 100 == 12) // 100 + 1 if any(k % 100 == 12 for k in ix) else by + 2
    while y <= by + 1 and y in yil:
        ix[y * 100 + 12] = ix[(y - 1) * 100 + 12] * (1 + yil[y] / 100)
        y += 1
    return ix, False


_olcu: Dict[str, tuple] = {}


def olcu(u: str) -> Olcu:
    """Ülkenin fiyat düzeyi. Hiç verisi yoksa ix boştur ve f hep None döner."""
    ay = _aylik(u)
    if u == "TUR":                                             # yayımlanmamış ay TCMB anketinin beklentisiyle uzar; bütün TL ekranlarıyla aynı işlev
        return Olcu(u, ay, series.cpi_daily(), min(ay, default=0), max(ay, default=0))
    dam = (ulke.zaman("ulke:endeks"), ulke.zaman("imf:" + YIL_SONU), cal.today(), len(ay), max(ay, default=0))
    q = _olcu.get(u)
    if not q or q[0] != dam:
        ix, var = _uzat(ay, _imf(u), cal.today() // 100)
        q = _olcu[u] = (dam, Olcu(u, ix, series.cpi_daily(lambda ym: M.endeks_at(ix, ym)), min(ay, default=0), max(ay, default=0) if var else 0))
    return q[1]


def duzey(e: ev.Ev) -> Gun:
    """Gün → ülkenin fiyat düzeyi. Endeks daha hiç inmediyse arkada istenir ve UserError verilir."""
    o = olcu(e.ulke)
    if not o.ix:
        M.hazirla(["TUFE"]) if e.bist else ulke.hazirla()
        raise UserError(f"{e.ad}: enflasyon verisi henüz alınmadı", hint="Arka planda iniyor; birkaç dakika sonra yeniden aç.")
    return o.f


def endeks(u: str) -> Dict[int, float]:
    """{202611: düzey}: ülkenin aylık tüketici fiyat endeksi. Yalnız bilinen aylar; ara ayı ve yayımlanmamış ayı makro.endeks_at(endeks(u), ay) verir."""
    return dict(olcu(u).ix)


def duzelt(seri: Seri, u: str) -> Seri:
    """Tutarları serinin son günündeki alım gücüne çevirir: geçmiş değerler aradaki enflasyon kadar büyür, son değer aynı kalır. Endeksi olmayan gün düşer."""
    d, v = seri
    f = olcu(u).f
    s = f(d[-1]) if d else None
    if not s:
        return [], []
    q = [(a, x * s / p) for a, x, p in zip(d, v, map(f, d)) if p and x is not None]
    return [a for a, _ in q], [x for _, x in q]


def yillik(u: str) -> Optional[Tuple[float, int]]:
    """(son yıllık enflasyon %, ayı). WECO'nun yazdığı sayıdır; aylık verisi olmayan ülkede IMF'nin yıl sonu enflasyonu, ayı aralık."""
    d, v = ulke.enf_seri(u)
    b = cal.today() // 100
    if d and ulke._ay_farki(d[-1] // 100, b) <= ulke.YAS:
        return v[-1], d[-1] // 100
    y = b // 100 - (b % 100 < 7)
    x = _imf(u).get(y)
    return (x, y * 100 + 12) if x is not None else None


def para_ulke(ccy: str) -> str:
    """Bir paranın enflasyonu ve faizi hangi ülkeninkiyle ölçülür (IMF kodu): parası oysa kullanıcının ülkesi, avroda yoksa Avro Bölgesi. Ülkesi olmayan birimde (gram altın) boş."""
    e = ev.ev()
    if ccy == "REEL" or e.ccy == ccy:
        return e.ulke
    return {"USD": "USA", "EUR": "EURO"}.get(ccy) or next((x.ulke for x in ev.hepsi() if x.ccy == ccy), "")


def para(u: str) -> str:
    """Ülkenin parası (IMF kodundan)."""
    return "EUR" if u == "EURO" else next((x.ccy for x in ev.hepsi() if x.ulke == u), "USD")


def ulke_adi(u: str) -> str:
    return "Avro Bölgesi" if u == "EURO" else next((x.ad for x in ev.hepsi() if x.ulke == u), u)


# --- kur ve seriler ---------------------------------------------------------------------------------------------------------------
def kur(a: str, b: str) -> Optional[Gun]:
    """Gün → 1 birim a'nın b ile değeri; doğrudan paritesi varsa ondan (bars.rate ile aynı), yoksa dolar üzerinden. Yalnız depodan; hiç inmemiş kur arkada iner, gelene dek None."""
    if a == b:
        return lambda d: 1.0
    p, u = bars.PAIR.get((a, b), ("", 0))
    M.fiyat_hazirla(*(["FX:" + p] if p else [s for x in (a, b) if x != "USD" for s in (dunya.usd_pair(x)[0],) if s]))
    d, v = dunya.closes("FX:" + p, 0, weekly=True) if p else ([], [])
    if d:
        g = bars.asof(d, v)
        return lambda x: (lambda y: y ** u if y else None)(g(x))
    fa, fb = dunya.usd(a, 0, True), dunya.usd(b, 0, True)
    if not fa or not fb:
        return None

    def f(d: int) -> Optional[float]:
        x, y = fa(d), fb(d)
        return x / y if x and y else None
    return f


def cevir(s: Seri, a: str, b: str) -> Seri:
    """Seriyi b parasına taşır; her gün kendi kuruyla."""
    if a == b:
        return s
    f = kur(a, b)
    q = [(d, v * k) for d, v, k in zip(s[0], s[1], map(f, s[0])) if k] if f else []
    return [d for d, _ in q], [v for _, v in q]


def dizi(r: dict, adj: str = "all") -> Seri:
    """Sembolün kendi parasıyla en uzun geçmişi. adj: split yalnız fiyat, all temettüler dağıtıldığı gün aynı kâğıda yatırılmış."""
    if r["kind"] in inst.WORLD and r["kind"] not in inst.FOREIGN:
        M.fiyat_hazirla(r["sym"])
        return dunya.closes(r["sym"], 0, weekly=True)
    h, _ = bars.long_hist(r["sym"], adj=adj)
    q = [(a, b) for a, b in zip(h["d"], h["c"]) if b]
    return [a for a, _ in q], [b for _, b in q]


def _fon(sym: str) -> Seri:
    """Yabancı fonun temettü dahil kapanışı. Geçmişi hiç inmemişse arkada iner; ekran beklemez."""
    r = inst.get(sym)
    if not r:
        return [], []
    if not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"]):
        if os.environ.get("BT_OFFLINE") != "1":
            M.arkada("fiyat:" + sym, lambda: bars.ensure(sym, 0))
        return [], []
    return dizi(r)


def bas(s: Seri, g: int, tol: int = 12) -> Optional[Tuple[int, float]]:
    """Dönemin ilk fiyatı: g günündeki ya da en çok `tol` gün önceki; yoksa en çok ILERI gün sonraki ilk gözlem.
    On yıllık günlük geçmiş çoğu zaman tam on yıl öncenin birkaç gün sonrasında başlar."""
    u = M.uc(s, g, tol)
    if u:
        return u
    i = bisect_right(s[0], g)
    return (s[0][i], s[1][i]) if i < len(s[0]) and (tr.to_date(s[0][i]) - tr.to_date(g)).days <= ILERI else None


def getiri(s: Seri, a: int, b: int, f: Gun, tol: int = 12) -> Optional[dict]:
    """makro.getiri ile aynı hesap; başlangıç günü bas() kuralıyla bulunur."""
    u = bas(s, a, tol)
    return M.getiri(s, u[0], b, f, tol) if u else None


# --- aynı parayla ne yapılabilirdi ------------------------------------------------------------------------------------------------------
# Endeksi temettüyü saymayan ülkede temettülü karşılığı: o ülkenin hisselerini tutan ve ABD'de işlem gören borsa fonu
FON = {"CA": "EWC", "MX": "EWW", "CL": "ECH", "AR": "ARGT", "GB": "EWU", "FR": "EWQ", "CH": "EWL", "NL": "EWN", "ES": "EWP", "IT": "EWI", "SE": "EWD", "DK": "EDEN", "FI": "EFNL", "BE": "EWK", "AT": "EWO",
       "IE": "EIRL", "PL": "EPOL", "GR": "GREK", "JP": "EWJ", "CN": "MCHI", "HK": "EWH", "IN": "INDA", "KR": "EWY", "TW": "EWT", "AU": "EWA", "SG": "EWS", "MY": "EWM", "TH": "THD", "ID": "EIDO", "PH": "EPHE",
       "SA": "KSA", "AE": "UAE", "QA": "QAT", "KW": "KWT", "ZA": "EZA"}


class Secenek(NamedTuple):
    k: str
    ad: str
    renk: int
    s: Seri                  # ölçü parasıyla düzey
    sym: str = ""            # tıklanınca açılan sembol
    tol: int = 12
    tip: str = ""


def faiz(u: str) -> Seri:
    """Politika faiziyle işletilen para, başlangıç 100: kısa vadeli mevduatın yaklaşığı. Eksi politika faizi küçük mevduata yansımadı, sıfır sayılır."""
    d, v = M.oku("FEDFUNDS", 19891229) if u == "USA" else ([], [])
    if d:
        v = [x * 365 / 360 for x in v]                         # dolar faizi 360 gün üzerinden yazılır
    else:
        d, v = ulke.faiz_seri(u)
        if d and ulke._ay_farki(d[-1] // 100, cal.today() // 100) > ulke.YAS:
            return [], []
    if not d:
        return [], []
    son = max(cal.today(), d[-1])
    q = [tr.to_date(x) for x in d] + [tr.to_date(son)]
    dd, vv = [], []
    for i, x in enumerate(v):                                  # aylık kayıtta haftalık ara nokta: dönem ayın ortasında başlayınca da değer bulunsun
        g = q[i]
        while g < q[i + 1] or g == q[i]:
            dd.append(tr.ymd(g))
            vv.append(max(0.0, x))
            g += dt.timedelta(days=7)
    return M.faiz_endeksi(dd, vv, son)


def ara(d: Sequence[int], v: Sequence[float]) -> Gun:
    """Gün → birikim endeksi; iki kaydın arası aynı hızla büyür."""
    ds = [tr.to_date(x).toordinal() for x in d]

    def f(g: int) -> Optional[float]:
        x = tr.to_date(g).toordinal()
        i = bisect_right(ds, x) - 1
        if i < 0 or i + 1 == len(ds) and x > ds[i]:
            return None
        return v[i] if x == ds[i] else v[i] * (v[i + 1] / v[i]) ** ((x - ds[i]) / (ds[i + 1] - ds[i]))
    return f


def _ons() -> Seri:
    """Bir ons altın, dolar. 2011 öncesi TCMB'nin aylık ortalama fiyatından."""
    k = M._kapanis("FX:USDTRY")
    d, v = M._altin(k) if k[0] else ([], [])
    return (d, [x * M.ONS for x in v]) if d else dunya.closes("CMD:XAUUSD", 0, weekly=True)


_sec: Dict[tuple, tuple] = {}


def secenekler(e: ev.Ev, dolar: bool = False, kes: float = 0.0) -> Tuple[List[Secenek], List[str]]:
    """Ülkedeki birinin aynı parayla yapabilecekleri: (seçenekler, geçmişi daha inmeyenlerin adları). dolar: hepsi ülkenin parası yerine dolarla."""
    k, now = (e.id, dolar, kes), int(time.time() // 60)
    q = _sec.get(k)
    if not q or q[0] != now:
        if len(_sec) > 60:
            _sec.clear()
        q = _sec[k] = (now, _secenekler(e, dolar, kes))
    return q[1]


def _secenekler(e: ev.Ev, dolar: bool, kes: float) -> Tuple[List[Secenek], List[str]]:
    p = "USD" if dolar else e.ccy
    spy = ("SPX", "S&P 500 (temettülü)", 7, lambda: cevir(_fon("US:SPY"), "USD", p), "US:SPY", "S&P 500'ü izleyen SPY fonu; temettüler aynı fona yatırılmış, fonun yılda %0,09 masrafı düşmüş")
    vt = ("DUNYA", "Dünya hisseleri (temettülü)", 8, lambda: cevir(_fon("US:VT"), "USD", p), "US:VT", "Gelişmiş ve gelişen ülkelerin yaklaşık on bin hissesini tutan VT fonu; temettüler aynı fona yatırılmış")
    btc = ("BTC", "Bitcoin", 8, lambda: cevir(dunya.closes("CRY:BTCUSD", 0, weekly=True), "USD", p), "CRY:BTCUSD", "")
    eur = ("EUR", "Avro", 5, lambda: cevir(_bir("EUR"), "USD", p), "FX:EURUSD", "Faize yatırılmadan elde tutulan avro")
    usd = ("USD", "Dolar", 2, lambda: _ters(p), dunya.usd_pair(p)[0], "Faize yatırılmadan elde tutulan dolar")
    fed = ("FED", "Dolar (Fed faiziyle)", 2, lambda: faiz("USA"), "", "Bankalar arası gecelik faiz her gün anaparaya eklenir, vergi düşülmez; bir bankanın dolar mevduatına vereceği faiz genelde bunun altındadır")
    M.fiyat_hazirla("CRY:BTCUSD", "CMD:XAUUSD", "FX:EURUSD", "FX:USDTRY", *([e.idx] if e.idx else []), *[s for s in (dunya.usd_pair(e.ccy)[0],) if s])
    if e.bist:
        V = M.varliklar(kes)
        V = M.dolara(V) if dolar else V
        al = lambda k: (lambda: V.get(k, ([], [])))
        L = [("XU100", "BIST 100 (temettü hariç)", 1, al("XU100"), "IDX:XU100", ""), ("KONUT", "Konut (Türkiye)" if dolar else "Konut", 6, al("KONUT"), "", "TCMB konut fiyat endeksi; kira geliri, vergi ve bakım gideri içinde değil"),
             ("ALTIN", "Altın" if dolar else "Gram altın", 4, al("ALTIN"), "CMD:GRAMALTIN", "2011 öncesi aylık ortalama fiyat"), ("MEV", "TL mevduat", 3, al("MEV"), "", "Bankaların üç aya kadar vadeli mevduata uyguladığı ortalama faiz; kazanç her vadede anaparaya eklenir"),
             ("GECE", "Gecelik repo (TLREF)", 3, al("GECE"), "", "Para piyasası fonlarının yaklaşık getirisi")]
        L += [fed, ("TL", "TL nakit", 8, al("TL"), "FX:USDTRY", "Faize yatırılmadan elde tutulan lira")] if dolar else [("USD", "Dolar", 2, al("USD"), "FX:USDTRY", usd[5])]
        L += [("EUR", "Avro", 5, al("EUR"), "FX:EURTRY", eur[5]), spy, vt, btc]
    else:
        fk, br = FON.get(e.id, ""), inst.gross(e.idx) if e.idx else False
        L = []
        if e.idx and e.id != "US":
            n = (inst.get(e.idx) or {}).get("name") or e.idx
            L.append(("IDX", f"{n} (temettülü)" if br else f"{n} (temettü hariç)", 1, lambda: cevir(dunya.closes(e.idx, 0, weekly=True), e.ccy, p), e.idx, "Endeks dağıtılan temettüleri kendisi sayar" if br else "Endeks yalnız fiyatı izler; dağıtılan temettüler sayılmaz"))
        if fk and not br:
            L.append(("FON", f"{e.ad} hisseleri (temettülü)", 6, lambda: cevir(_fon("US:" + fk), "USD", p), "US:" + fk, f"O ülkenin hisselerini tutan, ABD'de işlem gören {fk} fonu; temettüler yeniden yatırılmış, fonun masrafı düşmüş"))
        L += [spy, vt, ("ALTIN", "Altın", 4, lambda: cevir(_ons(), "USD", p), "CMD:XAUUSD", "2011 öncesi aylık ortalama fiyat")]
        if e.id == "US":
            L.append(("FED", "Kısa vadeli faiz (yaklaşık)", 3, fed[3], "", fed[5]))
        else:
            L.append(("FAIZ", "Kısa vadeli faiz (yaklaşık)", 3, lambda: cevir(faiz(e.ulke), e.ccy, p), "", "Merkez bankasının politika faizi her gün anaparaya eklenmiş gibi. Bankanın verdiği faiz genelde biraz altındadır; vergi düşülmez"))
            L += [fed, ("YEREL", f"Nakit {e.ccy}", 8, lambda: cevir(_bir(e.ccy), "USD", p), dunya.usd_pair(e.ccy)[0], "Faize yatırılmadan elde tutulan yerel para")] if dolar and e.ccy != "USD" else [usd] if p != "USD" else []
        L += ([eur] if p != "EUR" and not (dolar and e.ccy == "EUR") else []) + [btc]
    out, yok = [], []
    for k, ad, renk, f, sym, tip in L:
        try:
            s = f()
        except (FetchError, UserError) as x:
            log.info("%s seçeneği kurulamadı: %s", ad, x)
            s = ([], [])
        if len(s[0]) > 1:
            out.append(Secenek(k, ad, renk, s, sym, 45 if k == "KONUT" else 12, tip))
        elif k not in ("FAIZ",):                               # politika faizi yayımlanmayan ülkede satır hiç yoktur; "inecek" denmez
            yok.append(ad)
    return out, yok


def _bir(ccy: str) -> Seri:
    """Bir birim paranın dolar değeri."""
    s, u = dunya.usd_pair(ccy)
    d, v = dunya.closes(s, 0, weekly=True) if s else ([], [])
    q = [(a, x ** u) for a, x in zip(d, v) if x]
    return [a for a, _ in q], [x for _, x in q]


def _ters(ccy: str) -> Seri:
    """Bir doların ccy ile değeri."""
    d, v = _bir(ccy)
    return d, [1 / x for x in v]


# --- fiyat, temettü, kur, enflasyon ---------------------------------------------------------------------------------------------------------
class Zincir(NamedTuple):
    """Bir sembolün yolu; katlar başlangıçta 1'dir."""
    a: int
    b: int
    fiyat: Optional[float]   # yalnız fiyat, kendi parasıyla; o tarihte ayrı fiyat geçmişi yoksa None
    top: float               # temettüler eklenmiş
    ev: float                # ölçü parasıyla
    enf: float               # aynı günler arasında fiyat düzeyinin katı
    P: Seri                  # yollar, a gününden b gününe
    T: Seri
    H: Seri
    R: Seri

    @property
    def reel(self) -> float:
        return self.ev / self.enf

    @property
    def gun(self) -> int:
        return (tr.to_date(self.b) - tr.to_date(self.a)).days

    @property
    def yil(self) -> Optional[float]:
        """Yıllık reel getiri, %; bir yıldan kısa dönemde None."""
        return stats.cagr(1, self.reel, self.gun) if self.gun > 300 else None


def zincir(P: Seri, T: Seri, fx: Gun, f: Gun, g: int) -> Optional[Zincir]:
    """P yalnız fiyat, T temettü dahil geçmiş (aynıysa aynı nesne); fx gün → kur, f gün → fiyat düzeyi. g: istenen başlangıç; seri daha yeni başlıyorsa ilk günü."""
    if not T[0]:
        return None
    u = bas(T, g) or (T[0][0], T[1][0])
    q = [(d, v, fx(d), f(d)) for d, v in zip(*T) if d >= u[0]]
    q = [x for x in q if x[1] and x[2] and x[3]]
    if len(q) < 2:
        return None
    a, t0, k0, e0 = q[0]
    b, t1, k1, e1 = q[-1]
    d = [x[0] for x in q]
    p = {x: y for x, y in zip(*P) if a <= x <= b} if P is not T else {}
    p0, p1 = (t0, t1) if P is T else (p.get(a), p.get(b))
    yol = ([x for x in d if x in p], [p[x] / p0 for x in d if x in p]) if p0 and P is not T else ([], [])
    return Zincir(a, b, p1 / p0 if p0 and p1 else None, t1 / t0, t1 * k1 / (t0 * k0), e1 / e0, yol, (d, [x[1] / t0 for x in q]), (d, [x[1] * x[2] / (t0 * k0) for x in q]), (d, [x[1] * x[2] * e0 / (t0 * k0 * x[3]) for x in q]))


# --- ne zaman başlasaydım ----------------------------------------------------------------------------------------------------------------------
def donemler(s: Seri, f: Gun, yil: int, tol: int = 40) -> List[Tuple[int, float]]:
    """Her ay sonunda başlayan `yil` yıllık dönemlerin yıllık bileşik reel getirisi: [(başlangıç ayı, %)]. Bitmemiş son ay sayılmaz."""
    if not s[0]:
        return []
    q: Dict[int, float] = {}
    ym = s[0][0] // 100
    while M.ay_sonu(ym) <= s[0][-1]:
        u = M.uc(s, M.ay_sonu(ym), tol)
        p = f(u[0]) if u else None
        if u and p and u[1]:
            q[ym] = u[1] / p
        ym = M.ay_ekle(ym, 1)
    return [(m, ((q[m + yil * 100] / x) ** (1 / yil) - 1) * 100) for m, x in q.items() if m + yil * 100 in q]


def dagilim(q: Sequence[Tuple[int, float]]) -> Optional[dict]:
    """donemler çıktısının özeti; bir yıldan az başlangıç ayı varsa None."""
    if len(q) < 12:
        return None
    v = [x for _, x in q]
    return {"n": len(q), "pay": 100 * sum(1 for x in v if x > 0) / len(v), "med": stats.median(v), "a10": stats.quantile(v, 0.1), "a90": stats.quantile(v, 0.9), "kotu": min(q, key=lambda x: x[1]), "iyi": max(q, key=lambda x: x[1]), "son": q[-1]}


# --- her ay eklenen para --------------------------------------------------------------------------------------------------------------------------
class Plan(NamedTuple):
    son: float               # bugünkü değer
    yat: float               # yatırılan toplam
    yatr: float              # yatırılan toplam, bugünkü alım gücüyle
    n: int                   # ödeme sayısı
    yn: Optional[float]      # para ağırlıklı yıllık getiri, %
    yr: Optional[float]      # enflasyondan sonra
    d: List[int]
    v: List[float]           # birikimin değeri
    y: List[float]           # o güne dek yatırılan
    r: List[float]           # o güne dek yatırılanın o günkü alım gücüyle karşılığı


def plan(s: Seri, f: Gun, n: float, m: float, a: int, b: int, tol: int = 40) -> Optional[Plan]:
    """a günü n, sonraki her ay aynı günde m yatırılırsa b gününe ne kalır. s ölçü parasıyla düzey; ödeme günü kapalıysa önceki kapanışla alınır."""
    u, w = bas(s, a), M.uc(s, b, tol)
    if not u or not w or u[0] >= w[0]:
        return None
    a, b, g0 = u[0], w[0], tr.to_date(u[0])
    od = [(a, n)]
    for i in range(1, 1300):
        ym = M.ay_ekle(a // 100, i)
        g = ym * 100 + min(g0.day, M.ay_sonu(ym) % 100)
        if g >= b:
            break
        if m:
            od.append((g, m))
    adet = yat = yatr = 0.0
    d: List[int] = []
    v: List[float] = []
    y: List[float] = []
    r: List[float] = []
    ak: List[Tuple[dt.date, float]] = []
    akr: List[Tuple[dt.date, float]] = []
    pb = f(b)
    onceki = None
    for g, x in od:
        q, p = M.uc(s, g, tol), f(g)
        if not q or not p or not pb:
            return None
        adet += x / q[1]
        yat += x
        yatr = yatr * (p / onceki if onceki else 1) + x
        onceki = p
        d.append(g)
        v.append(adet * q[1])
        y.append(yat)
        r.append(yatr)
        ak.append((tr.to_date(g), -x))
        akr.append((tr.to_date(g), -x * pb / p))
    son = adet * w[1]
    yatr = yatr * pb / onceki          # type: ignore[operator]
    bg = tr.to_date(b)
    uzun = (bg - g0).days > 300
    return Plan(son, yat, yatr, len(od), stats.xirr(ak + [(bg, son)]) if uzun else None, stats.xirr(akr + [(bg, son)]) if uzun else None, d + [b], v + [son], y + [yat], r + [yatr])


def tutar(ccy: str) -> int:
    """Hesabın açılış tutarı: aşağı yukarı on bin dolar eden yuvarlak sayı (1.000.000 yen). Türkiye'de 10.000 TL."""
    k = dunya.usd(ccy) if ccy not in ("USD", "TRY") else None
    x = k(cal.today()) if k else None
    if not x:
        return 10000
    n = 0
    while 2 / x >= 10 ** (n + 1):
        n += 1
    return 10 ** (4 + n) if x < 2 else 1000

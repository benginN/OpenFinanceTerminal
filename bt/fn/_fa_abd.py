"""FA'nın ABD hâli: ABD'de rapor veren şirketin yirmi yıla yakın tabloları, ilk açıklanan ve son hâliyle; her sayı çıktığı belgeye bağlı.

Kaynak SEC'tir (model/sectablo). Şirketin orada kaydı ya da verisi yoksa fa() None döner ve Yahoo'nun dört yıllık görünümü açılır (_yabanci.fa).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.errors import FetchError, NoData, Slow
from ..model import edgar, metrics, sectablo as S, wfin
from . import _sec, _yabanci as yb, ui as U
from ._ortak import buyume

KAYNAK = [("sec", "SEC, 20 yıl"), ("yahoo", "Yahoo, 4 yıl")]
DONEM = [("y", "Yıl"), ("q", "Çeyrek"), ("t", "Son 12 ay")]
SURE = [("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl")]
HAL = [("son", "Son hâli"), ("ilk", "İlk açıklanan")]
GERI, BEKLE = 12, 21                                                         # SEC'in sayı dosyası bir yıl gerideyse ekran Yahoo'nun tablosuyla açılır; yeni verilen raporun girmesi için üç hafta beklenir
# (kalem, ad, düzey). Düzeyi 0 olan kalın yazılır
GELIR = [("rev", "Satış gelirleri", 0), ("cogs", "Satışların maliyeti", 1), ("gross", "Brüt kâr", 0), ("rd", "Araştırma ve geliştirme", 1), ("sm", "Satış ve pazarlama", 1), ("ga", "Genel yönetim", 1), ("sga", "Pazarlama ve genel yönetim", 1), ("restr", "Yeniden yapılanma", 1), ("imp", "Değer düşüklüğü", 1),
         ("op", "Faaliyet kârı", 0), ("dep", "Amortisman", 1), ("ebitda", "FAVÖK", 0), ("intexp", "Faiz gideri", 1), ("intinc", "Faiz geliri", 1), ("pbt", "Vergi öncesi kâr", 0), ("tax", "Vergi", 1), ("disc", "Satılan ya da kapatılan işlerin kârı", 1), ("mi", "Azınlığın kâr payı", 1),
         ("net", "Net kâr (ana ortaklık)", 0), ("eps", "Hisse başı kâr, seyreltilmiş", 0), ("epsb", "Hisse başı kâr, temel", 1), ("dps", "Hisse başı temettü", 1), ("nd", "Ortalama pay sayısı, seyreltilmiş", 1)]
BANKA = [("rev", "Toplam gelir", 0), ("nii", "Net faiz geliri", 1), ("nonii", "Faiz dışı gelir", 1), ("prov", "Kredi karşılığı", 1), ("nie", "Faiz dışı gider", 1)] + GELIR[14:]
SIGORTA = [("rev", "Toplam gelir", 0), ("prem", "Kazanılan prim", 1), ("invinc", "Yatırım geliri", 1), ("claims", "Hasar ve tazminat", 1), ("costs", "Toplam gider", 1)] + GELIR[14:]
BILANCO = [("assets", "Toplam varlıklar", 0), ("ca", "Dönen varlıklar", 0), ("cash", "Nakit ve benzerleri", 1), ("cashst", "Nakit ve kısa vadeli yatırım", 1), ("rec", "Ticari alacaklar", 1), ("inv", "Stoklar", 1), ("loans", "Finansman alacakları, net", 1), ("ppe", "Maddi duran varlıklar", 1), ("rou", "Kiralanan varlıkların kullanım hakkı", 1),
           ("goodwill", "Şerefiye", 1), ("intang", "Diğer maddi olmayan varlıklar", 1), ("liab", "Toplam yükümlülükler", 0), ("cl", "Kısa vadeli yükümlülükler", 0), ("pay", "Ticari borçlar", 1), ("defrev", "Peşin tahsil edilen gelir", 1), ("deposits", "Mevduat", 1), ("kvb", "Kısa vadeli finansal borç", 1), ("uvb", "Uzun vadeli finansal borç", 1),
           ("borc", "Finansal borç, kiralama hariç", 0), ("kira", "Kiralama borcu", 1), ("netborc", "Net borç, kiralama hariç", 0), ("eq", "Özkaynak (ana ortaklık)", 0), ("minor", "Azınlık payları", 1), ("re", "Birikmiş kârlar", 1), ("tbv", "Maddi defter değeri", 0), ("n", "Pay sayısı", 0)]
NAKIT = [("cfo", "İşletme nakdi", 0), ("dep", "Amortisman", 1), ("sbc", "Hisse bazlı ödemeler", 1), ("wc", "İşletme sermayesindeki artış", 1), ("cfi", "Yatırım nakdi", 0), ("capex", "Yatırım harcaması", 1), ("acq", "Satın almalar", 1), ("fcf", "Serbest nakit akımı", 0), ("cff", "Finansman nakdi", 0), ("divp", "Ödenen temettü", 1),
         ("buyback", "Hisse geri alımı", 1), ("issue", "Hisse ihracından gelen", 1), ("debtin", "Alınan uzun vadeli borç", 1), ("debtout", "Ödenen uzun vadeli borç", 1)]
OZET = [("rev", "Satış gelirleri", 0), ("gross", "Brüt kâr", 1), ("op", "Faaliyet kârı", 0), ("net", "Net kâr (ana ortaklık)", 0), ("eps", "Hisse başı kâr, seyreltilmiş", 0), ("dps", "Hisse başı temettü", 1), ("fcf", "Serbest nakit akımı", 0), ("borc", "Finansal borç, kiralama hariç", 1), ("cashst", "Nakit ve kısa vadeli yatırım", 1), ("eq", "Özkaynak (ana ortaklık)", 0),
        ("nd", "Ortalama pay sayısı, seyreltilmiş", 1)]
OZET_B = [("rev", "Toplam gelir", 0), ("nii", "Net faiz geliri", 1), ("prov", "Kredi karşılığı", 1), ("net", "Net kâr (ana ortaklık)", 0), ("eps", "Hisse başı kâr, seyreltilmiş", 0), ("dps", "Hisse başı temettü", 1), ("loans", "Krediler, net", 1), ("deposits", "Mevduat", 1), ("eq", "Özkaynak (ana ortaklık)", 0), ("nd", "Ortalama pay sayısı, seyreltilmiş", 1)]
OZET_S = [("rev", "Toplam gelir", 0), ("prem", "Kazanılan prim", 1), ("claims", "Hasar ve tazminat", 1), ("net", "Net kâr (ana ortaklık)", 0), ("eps", "Hisse başı kâr, seyreltilmiş", 0), ("dps", "Hisse başı temettü", 1), ("assets", "Toplam varlıklar", 0), ("eq", "Özkaynak (ana ortaklık)", 0), ("nd", "Ortalama pay sayısı, seyreltilmiş", 1)]
MARJ = {"gross": "Brüt marj", "op": "Faaliyet kâr marjı", "ebitda": "FAVÖK marjı", "net": "Net marj", "fcf": "Satışa oranı"}
HISSE = ("eps", "epsb", "dps")
YONLU = {"rev", "nii", "nonii", "prem", "invinc", "gross", "op", "ebitda", "pbt", "net", "eps", "epsb", "cfo", "fcf"} | {"gm", "ebitm", "nm", "fcfm", "roe", "roic", "roa", "nim"}          # artışı iyi, düşüşü kötü olan satır ve oranlar: yalnız bunlar yeşil ya da kırmızı
# Belgede tek satır olarak yazmayan ya da başka satırlardan bulunan kalemin hesabı
HESAP = {"rev": "Net faiz geliri + faiz dışı gelir", "gross": "Satış gelirleri − satışların maliyeti", "sga": "Satış ve pazarlama + genel yönetim", "op": "Vergi öncesi kâr + faiz gideri; şirket faaliyet kârı satırı yazmıyor", "dep": "Amortisman + maddi olmayan varlıkların itfası", "ebitda": "Faaliyet kârı + amortisman",
         "intexp": "Faiz giderinden faiz geliri düşülmüş net tutar", "pbt": "Net kâr + azınlık payı + vergi; ayrı yazan şirkette ABD ile yurt dışı kârının toplamı", "net": "Net kâr − azınlığın payı", "cash": "Kısıtlı nakit düşülerek", "cashst": "Nakit + kısa vadeli yatırımlar", "kvb": "Vadesi bir yılın altına inen borç + kısa vadeli krediler",
         "uvb": "Uzun vadeli borç toplamı − bir yıl içinde ödenecek kısmı", "borc": "Kısa vadeli + uzun vadeli finansal borç", "kira": "Faaliyet kiralaması + finansal kiralama borcu", "netborc": "Finansal borç − nakit ve kısa vadeli yatırım", "eq": "Özkaynak − imtiyazlı pay", "tbv": "Özkaynak − şerefiye − diğer maddi olmayan varlıklar",
         "liab": "Toplam varlıklar − özkaynak", "n": "Çıkarılmış pay − geri alınan pay; sınıf sınıf yazan şirkette ortalama pay sayısı", "fcf": "İşletme nakdi − yatırım harcaması", "eps": "Çeyreğin net kârı ÷ ortalama pay sayısı", "epsb": "Çeyreğin net kârı ÷ ortalama pay sayısı", "nd": "Yılın ortalamasından bulunan son çeyrek", "nb": "Yılın ortalamasından bulunan son çeyrek"}
TOPLAM = "Art arda dört çeyreğin toplamı"
NEDEN = {"rapor": "Düzeltilmiş rapor verildi", "kar": "Net kâr da değişti: muhasebe kuralı ya da hata düzeltmesi", "adi": "Toplam net kâr aynı: adi paylara düşen bölümün hesabı değişti", "satilan": "Satılan ya da ayrılan iş kolu rakamlardan çıkarıldı", "sinif": "Net kâr aynı: kalemler yeniden sınıflandı", "enflasyon": "Enflasyon muhasebesi: tutar yeni raporun alım gücüyle yazıldı"}


def fa(c) -> Optional[list]:
    """SEC'ten beslenen görünüm. Şirketin ABD'de kaydı ya da verisi yoksa, kullanıcı öteki kaynağı seçtiyse None: Yahoo'nun dört yıllık görünümü açılır."""
    if not edgar.cik(c.sym):
        return None
    if c.p.get("k") == "yahoo":
        c.opt("k", "Kaynak", KAYNAK, "sec")
        return None
    y = wfin.load(c.r["id"])
    try:
        T, m = S.veri(c.sym, wait=6)
    except Slow:
        if not y:
            raise Slow("SEC'ten yirmi yıllık tablolar alınıyor; gelince ekran kendiliğinden dolar.") from None
        c.warn("SEC'ten yirmi yıllık tablolar alınıyor; gelince ekran kendiliğinden yenilenir. O zamana kadar Yahoo'nun dört yılı gösteriliyor.")
        return None
    except FetchError as e:
        if not _sec.red(e):
            c.warn(f"SEC'in tabloları şu an alınamadı; Yahoo'nun dört yıllık tablosu gösteriliyor. {e.message()}")
            return None
        c.p["k"] = "yahoo"
        return _sec.kapi(e, "Yirmi yıllık mali tablo") + yb.fa(c)
    if T is None or m is None or not T.yil:
        return None
    geri = S.ay(y.years[-1]) - T.yil[-1] if y and y.years else 0             # kurumun sayı dosyası kaç ay geride
    ck, son = edgar.cik(c.sym), T.belge[-1]
    try:
        edgar.sirket(c.sym, wait=0)
    except FetchError:
        pass
    b = S.bekleyen(ck, son[2], (x[0] for x in T.belge))
    yeni = b if b and (tr.to_date(cal.today()) - tr.to_date(b.gun)).days <= BEKLE else None
    if c.opt("k", "Kaynak", KAYNAK, "yahoo" if geri >= GERI and not yeni else "sec") == "yahoo":
        c.warn(f"SEC'te daha uzun bir geçmiş var ama sayı dosyasında son yıl eksik: {yb.yil(S.gun(T.yil[-1]))} döneminde bitiyor. Görmek için: `{c.sym} FA k=sec`")
        return None
    c.src("SEC", son[2], m.get("status", ""), f"{len(T.belge)} rapor, sonuncusu {son[1]}", m.get("fetched"))
    if yeni:
        c.warn(f"{tr.day(yeni.gun)} günü verilen {yeni.tur} raporunun sayıları SEC'in dosyasına daha girmemiş; buradaki son rapor {tr.day(son[2])} tarihli. Belgenin kendisi: `{edgar.adres(ck, yeni)}|{yeni.tur}`")
    elif geri >= GERI:
        c.warn(f"SEC'in sayı dosyasında bu şirketin son yılı eksik: tablo {yb.yil(S.gun(T.yil[-1]))} döneminde bitiyor. Sonrası Yahoo'nun tablosunda: `{c.sym} FA k=yahoo`")
    elif b:
        c.warn(f"{tr.day(b.gun)} günü verilen {b.tur} raporu SEC'in sayı dosyasında yok; tablo {tr.day(son[2])} tarihli rapora kadar. Belgenin kendisi: `{edgar.adres(ck, b)}|{b.tur}`")
    return _ekran(c, T)


def _ekran(c, T: S.Tablo) -> list:
    t = c.opt("t", "", yb.GORUNUM, "ozet")
    tur = "UFRS" if T.banka() else "UFRS_K" if T.sigorta() else "XI_29"
    v = c.opt("v", "Dönem", DONEM if len(T.cey) > 3 else DONEM[:1], "y") if t != "oran" else "y"
    n = int(c.opt("y", "Süre", SURE, "10"))
    h = c.opt("h", "Rakamlar", HAL, "son")
    s = c.opt("g", "Göster", yb.GOSTER, "tutar") if t != "oran" else "tutar"
    c.controls.append(c.controls.pop(0))                                     # kaynak seçimi en sonda dursun
    c.sub = f"{yb.para(T.ccy)}, " + ("ilk açıklandığı gibi" if h == "ilk" else "raporlandığı gibi")
    D = {"y": "Y", "q": "Q", "t": "T"}[v]
    ds = T.donemler(D)
    ds = [L for L in ds if L > ds[-1] - 12 * n] if ds else []
    if not ds:
        raise NoData("Bu görünüm için dönem yok", "Şirketin art arda dört çeyreği yok; `Yıl` seçilince tablolar gelir.")
    out: List[Any] = [_hukum(T, tur, ds, D)]
    if t == "oran":
        return [x for x in out + [_oranlar(c, T, tur, ds, h == "son")] if x]
    out.append(_grafik(T, t, tur, ds, D, h == "son"))
    out.append(_tablo(c, T, t, tur, ds, D, v, h, s))
    out.append(_degisen(T, tur, D, ds))
    return [x for x in out if x]


# --- hüküm -----------------------------------------------------------------------------------------------------------------------
def _hukum(T: S.Tablo, tur: str, ds: List[int], D: str) -> Optional[dict]:
    """Görünen dönemlerin tek bakışta söylediği, üç dört kısa cümle; anılan her yıl tabloda vardır. Marj 2 puandan, pay sayısı %5'ten az oynadıysa değişmemiş sayılır (sectablo.ESIK_MARJ, ESIK_PAY)."""
    h = S.hukum(T, ds, D)
    if h is None:
        return None
    ne, k, z = "Satışlar" if tur == "XI_29" else "Gelir", h.kiyas, h.kiyas - h.artan
    if D == "Q":
        out = [f"{ne} son {k} çeyreğin hepsinde bir yıl öncesinden yüksek." if not z else f"{ne} son {k} çeyreğin hiçbirinde bir yıl öncesini geçemedi." if not h.artan else f"{ne} son {k} çeyreğin {h.artan} tanesinde bir yıl öncesinden yüksek, {z} tanesinde düşük."]
    else:
        out = [f"{ne} son {k} yılın hepsinde arttı." if not z else f"{ne} son {k} yılın hiçbirinde artmadı." if not h.artan else f"{ne} son {k} yılın {h.artan} tanesinde arttı, {z} tanesinde azaldı."]
    g = h.buyume
    if T.ccy == "TRY":
        out.append("Dönemler ayrı alım gücüyle yazıldığı için büyüme oranı verilmedi.")
    elif g is not None and D == "Q":
        out.append(f"Son çeyrekteki artış {tr.pct(g)}." if g >= 0.5 else f"Son çeyrekteki düşüş {tr.pct(-g)}." if g <= -0.5 else "Son çeyrekte pek değişmedi.")
    elif g is not None:
        out.append(f"Yılda ortalama {tr.pct(g)} büyüdü." if g >= 0.5 else f"Yılda ortalama {tr.pct(-g)} küçüldü." if g <= -0.5 else "Bugün başladığı yerde sayılır.")
    if h.marj:
        a, m0, b, m1 = _ad(h.marj[0], D), h.marj[1], _ad(h.marj[2], D), h.marj[3]
        if m1 <= 0:
            out.append(f"Son dönem ({b}) zararla kapandı; tablodaki {h.zarar[1]} dönemin {h.zarar[0]} tanesinde zarar var.")
        elif m0 <= 0:
            out.append(f"Zarar ediyordu ({a}), kâra geçti ({b}): her 100 birim gelirden {tr.fmt(m1, 1)} birim net kâr kalıyor.")
        elif m1 - m0 >= S.ESIK_MARJ:
            out.append(f"Net kâr marjı {tr.pct(m0)} ({a}) iken {tr.pct(m1)} ({b}) oldu: aynı gelirden daha çok kâr kalıyor.")
        elif m0 - m1 >= S.ESIK_MARJ:
            out.append(f"Net kâr marjı {tr.pct(m0)} ({a}) iken {tr.pct(m1)} ({b}) oldu: aynı gelirden daha az kâr kalıyor.")
        else:
            out.append(f"Net kâr marjı pek değişmedi: {tr.pct(m0)} ({a}), {tr.pct(m1)} ({b}).")
    if h.pay and abs(h.pay[1]) >= S.ESIK_PAY:
        y, x = h.pay
        out.append(f"Pay sayısı {y} yılda {tr.pct(-x, 0)} azaldı: kâr daha az paya bölünüyor." if x < 0 else f"Pay sayısı {y} yılda {tr.pct(x, 0)} arttı: kâr daha çok paya bölünüyor." if x < 200 else f"Pay sayısı {y} yılda {tr.fmt(1 + x / 100, 1)} katına çıktı: kâr daha çok paya bölünüyor.")
    if h.kar_degisen:
        out.append(f"Net kâr {h.kar_degisen} dönemde ilk açıklanandan farklı; ayrıntısı en altta.")
    return U.note(" ".join(out), "one")


# --- tablo -----------------------------------------------------------------------------------------------------------------------
def _ad(L: int, D: str) -> str:
    d = S.gun(L)
    return yb.yil(d) if D == "Y" else yb.ceyrek(d)


def _hucre(T: S.Tablo, key: str, L: int, D: str, son: bool) -> Optional[dict]:
    """Değer ve izi (web/js/ui/izle.js okur). iz: belgede yazan kalemde her hâli [yazılan değer, belge, bölünmüşse bugünkü paya göre değer]; hesaplananda (h: 1) [son hâli, ilk hâli] ile bakılan belgeler (b)."""
    i = T.iz(key, L, D)
    if i.v is None:
        return None
    o: Dict[str, Any] = {"v": i.v if son or i.ilk is None else i.ilk}
    if i.surum:
        o["iz"] = [[x.ham, x.d] + ([x.v] if abs(x.v - x.ham) > 1e-9 * abs(x.ham) else []) for x in i.surum]
        if i.surum[-1].once is not None:
            o.update(h=2, b=i.surum[-1].once)                               # birikimli iki toplamın farkı
    else:
        o.update(iz=[i.v, i.ilk], h=1, b=i.belge)
    if i.degisti:
        o["dz"] = 1
    return o


def _egilim(vs: List[Optional[float]], key: str) -> Any:
    """Satırın küçük çizgisi. Borcun, pay sayısının, nakdin azalması kötü değildir: o satırlarda çizgi renksizdir."""
    v = vs if sum(y is not None for y in vs) > 2 else None
    return v if key in YONLU and v else {"v": v, "c": "duz"}


def _satirlar(T: S.Tablo, t: str, tur: str) -> List[Tuple[str, str, int]]:
    spec = {"ozet": {"XI_29": OZET, "UFRS": OZET_B, "UFRS_K": OZET_S}[tur], "gelir": {"XI_29": GELIR, "UFRS": BANKA, "UFRS_K": SIGORTA}[tur], "bilanco": BILANCO, "nakit": NAKIT}[t]
    tek = bool(T.Y.get("sga"))                                             # pazarlama ile genel yönetimi tek satırda yazan şirket
    return [("loans", "Krediler, net", 1) if x[0] == "loans" and tur == "UFRS" else x for x in spec if not (x[0] in ("sm", "ga") and tek or x[0] == "sga" and not tek)]


def _tablo(c, T: S.Tablo, t: str, tur: str, ds: List[int], D: str, v: str, h: str, s: str) -> dict:
    son, taban = h == "son", "assets" if t == "bilanco" else "rev"
    rows: List[dict] = []
    al = lambda k, L: T.deger(k, L, D, son)
    bil = t == "bilanco"
    for key, ad, lvl in _satirlar(T, t, tur):
        if tur != "XI_29" and key in ("netborc", "borc", "ebitda", "capex", "fcf"):
            continue
        x: Dict[str, Any] = {}
        for L in ds:
            q = _hucre(T, key, L, D, son)
            if q and s == "dikey":
                q = dict(q, v=None if key in ("n", "nd") + HISSE else metrics.div(q["v"], wfin._pos(al(taban, L)), 100))
            elif q and s == "yatay":
                b = al(key, L - 12)
                q = dict(q, v=(q["v"] / b - 1) * 100 if b and q["v"] * b > 0 else None, **{} if key in YONLU else {"c": "duz"})
            x[str(L)] = q if q and q["v"] is not None else None
        if all(q is None or not q["v"] for q in x.values()):
            continue
        vs = [q["v"] if q else None for q in x.values()]
        rows.append(dict({"n": ad, "_k": key, "_f": "pc" if s == "dikey" else "pct" if s == "yatay" else "n2" if key in HISSE else "big", "_s": "i1" if lvl else "b", "_p": key in ("n", "nd") or None, "s": _egilim(vs, key)}, **x))
        if s == "tutar" and key in MARJ and tur == "XI_29" and not lvl:
            m = [metrics.div(al(key, L), wfin._pos(al("rev", L)), 100) for L in ds]
            rows.append(dict({"n": MARJ[key], "_f": "pc", "_s": "i1 mute", "s": _egilim(m, key)}, **{str(L): x for L, x in zip(ds, m)}))
        if s == "tutar" and key in ("rev", "net", "eps") and t in ("ozet", "gelir"):
            rows.append(dict({"n": "Bir yıl öncesine göre", "_f": "pct", "_s": "i1 mute", "s": _egilim([], "")}, **{str(L): buyume(_buyume(al(key, L), al(key, L - 12))) for L in ds}))
    head = {"tutar": f"{T.ccy}, " + ("ilk açıklandığı gibi" if h == "ilk" else "son hâliyle"), "dikey": "Toplam varlığa oran" if bil else "Satışa oran" if tur == "XI_29" else "Gelire oran", "yatay": "Bir yıl öncesine göre, nominal"}[s]
    ad = {"ozet": "Ana kalemler", "gelir": "Gelir tablosu", "bilanco": "Bilanço", "nakit": "Nakit akışı"}[t] + {"y": ", mali yıl", "q": ", çeyrek", "t": ", son 12 ay"}[v]
    hesap = {k: TOPLAM if D == "T" and k not in S.ANLIK and k not in ("nd", "nb") else HESAP.get(k) for k in (r.get("_k") for r in rows) if k}
    kol = [U.col("n", head, w="wide")] + [U.col(str(L), _ad(L, D), "big", tip=_bitis(T, L)) for L in ds] + [U.col("s", "Eğilim", "spark")]
    return U.table(ad, kol, rows, nosort=True, search=False, limit=200, son=True, id=f"fa-{t}-{v}", belge=[[b[0], b[1], b[2], b[3]] for b in T.belge], ccy=T.ccy, para={k: "n2" for k in HISSE}, hesap={k: x for k, x in hesap.items() if x}, note=_dipnot(T, D, ds, h, c.r))


def _buyume(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return (a / b - 1) * 100 if a is not None and b and b > 0 else None


def _bitis(T: S.Tablo, L: int) -> Optional[str]:
    """Dönemin gerçek bitiş günü, ay sonundan başkaysa"""
    return f"Dönem {tr.day(T.bitis[L])} günü bitti" if L in T.bitis else None


def _dipnot(T: S.Tablo, D: str, ds: List[int], h: str, r: dict) -> str:
    out = ["Sayıya tıkla: hangi belgede yazdığı, kaç kez değiştiği ve belgenin bağlantısı açılır. Köşesi işaretli sayı ilk açıklandıktan sonra değişmiştir."]
    q = "Q" if D == "T" else D
    g = T.gec(q)
    if g and T.donemler(q)[g - 1] >= ds[0]:                                  # halka arzdan önceki yıllar da böyledir
        out.append(f"{_ad(T.donemler(q)[g - 1], q)} ve öncesinin kendi raporu SEC'in sayı kayıtlarında yok (kayıtlar 2009'da başladı); o dönemlerin ilk hâli sonraki raporlardan alındı.")
    if T.bol:
        out.append("Hisse başı tutarlar ve pay sayıları bugünkü paya göre yazılır; bölünme düzeltme sayılmaz.")
    if T.ccy == "TRY":
        out.append("Şirket enflasyon muhasebesi uyguluyor: her rapor geçmiş yılları kendi alım gücüyle yeniden yazar, bu yüzden yıllar tam kıyaslanamaz.")
    elif T.ccy and T.ccy != r["ccy"]:
        out.append(f"Şirket {yb.para(T.ccy)} ile raporluyor, hissenin fiyatı {yb.para(r['ccy'])}.")
    if D == "T":
        out.append("Son 12 ay, art arda dört çeyreğin toplamıdır.")
    return " ".join(out + ["Büyüme nominaldir: enflasyondan arındırılmamıştır."])


# --- grafikler -------------------------------------------------------------------------------------------------------------------
def _cubuk(baslik: str, T: S.Tablo, ds: Sequence[int], D: str, son: bool, ss: Sequence[Tuple[str, str, int]], f: str = "big", oran: str = "", **kw) -> Optional[dict]:
    q = []
    for k, n, isaret in ss:
        v = [T.deger(k, L, D, son) for L in ds]
        v = [metrics.div(x, wfin._pos(T.deger(oran, L, D, son)), 100) for x, L in zip(v, ds)] if oran else [None if x is None else x * isaret for x in v]
        if any(x for x in v):
            q.append((n, v))
    return U.bars(baslik, [_ad(L, D) for L in ds], [{"name": n, "v": v, "color": i + 1} for i, (n, v) in enumerate(q)], f=f, h=190, **kw) if q else None


def _grafik(T: S.Tablo, t: str, tur: str, ds: List[int], D: str, son: bool) -> Optional[dict]:
    ds = ds[-40:]
    b = lambda *a, **k: _cubuk(a[0], T, ds, D, son, a[1], **k)
    if t == "bilanco":
        q = [b("Varlık ve özkaynak", [("assets", "Toplam varlıklar", 1), ("eq", "Özkaynak", 1)]),
             b("Krediler ve mevduat", [("loans", "Krediler", 1), ("deposits", "Mevduat", 1)]) if tur == "UFRS" else b("Nakit ve finansal borç", [("cashst", "Nakit ve kısa vadeli yatırım", 1), ("borc", "Finansal borç", 1)]) if tur == "XI_29" else None]
    elif t == "nakit":
        q = [b("İşletme nakdi ve serbest nakit", [("cfo", "İşletme nakdi", 1)] + ([("fcf", "Serbest nakit", 1)] if tur == "XI_29" else [])), b("Ortaklara giden para", [("divp", "Temettü", -1), ("buyback", "Hisse geri alımı", -1)], stack=True)]
    else:
        q = [b("Satış ve net kâr" if tur == "XI_29" else "Gelir ve net kâr", [("rev", "Satış" if tur == "XI_29" else "Gelir", 1), ("net", "Net kâr", 1)]),
             b("Marjlar", [("gross", "Brüt", 1), ("op", "Faaliyet kârı", 1), ("net", "Net", 1)], f="pc", oran="rev") if tur == "XI_29" else b("Net kârın gelire oranı", [("net", "Net", 1)], f="pc", oran="rev"),
             b("Hisse başı kâr", [("eps", "Hisse başı kâr", 1)], f="n2")]
    q = [x for x in q if x]
    return U.row(*q) if q else None


# --- sonradan düzeltilenler -------------------------------------------------------------------------------------------------------
ANA = {"XI_29": ("rev", "gross", "op", "pbt", "net", "eps", "cfo", "assets", "eq"), "UFRS": ("rev", "nii", "pbt", "net", "eps", "assets", "eq"), "UFRS_K": ("rev", "prem", "pbt", "net", "eps", "assets", "eq")}


def _degisen(T: S.Tablo, tur: str, D: str, ds: List[int]) -> Optional[dict]:
    """İlk açıklandıktan sonra değişen ana kalemler; bölünme sayılmaz."""
    t = "Q" if D == "Q" else "Y"
    ad = {k: n for q in (GELIR, BILANCO, NAKIT, {"UFRS": BANKA, "UFRS_K": SIGORTA}.get(tur, ())) for k, n, _ in q}
    x = [d for d in T.duzeltmeler(ANA[tur], t) if d.L >= ds[0]]
    son = tr.day(T.belge[-1][2])
    if not x:
        return U.note(f"Bu dönemde ana kalemlerin hiçbiri ilk açıklandıktan sonra %0,5'ten çok değişmemiş ({len(T.belge)} rapora bakıldı, sonuncusu {son})." + (" Hisse bölünmeleri düzeltme sayılmaz." if T.bol else ""))
    rows = []
    for d in x:
        b = T.belge[d.d]
        f, k = "n2" if d.key in HISSE else "big", d.ilk.v / d.ilk.ham if d.ilk.ham else 1.0         # iki değer de ilk açıklandığı günün pay sayısına göre
        rows.append({"p": _ad(d.L, t), "n": ad[d.key], "a": U.cell(d.ilk.ham, f=f), "b": U.cell(d.son.v / k, f=f), "c": _yuzde(d.ilk.v, d.son.v), "d": b[2], "f": U.cell(b[1], url=edgar.ozet_adres(b[3], b[0])), "w": NEDEN[d.neden]})
    return U.table("Sonradan düzeltilen rakamlar", [U.col("p", "Dönem"), U.col("n", "Kalem", w="wide"), U.col("a", "İlk açıklanan", "big"), U.col("b", "Son hâli", "big"), U.col("c", "Fark", "pct", nt=True), U.col("d", "Değiştiren rapor", "date"), U.col("f", "Belge"), U.col("w", "Tablodan anlaşılan neden", w="wide", nm=True)],
                   rows, limit=18, search=False, id="fa-duzelt", note="Ana kalemlerde %0,5'i aşan değişiklikler. Neden, tablolardaki izden çıkarılır; kesin nedeni belgenin kendisi yazar. Hisse bölünmesi düzeltme sayılmaz: iki değer aynı pay sayısına göredir.")


def _yuzde(a: float, b: float) -> Any:
    return (b / a - 1) * 100 if a * b > 0 else U.cell(None, "İşaret değiştirdi; oran hesaplanmaz", t="işaret değiştirdi")


# --- oranlar ---------------------------------------------------------------------------------------------------------------------
ORAN = {"XI_29": ("gm", "ebitm", "nm", "fcfm", "roe", "roic", "roa", "at", "cr", "de", "nde", "icr", "dso", "dio", "dpo", "capexs"), "UFRS": ("nim", "roe", "roa", "eqa", "ldr", "cor"), "UFRS_K": ("roe", "roa", "nm", "eqa", "loss")}


def _oranlar(c, T: S.Tablo, tur: str, ds: List[int], son: bool) -> dict:
    """Fiyata bağlı olmayan oranlar, yıl yıl. Formüller öteki ekranlardakiyle aynıdır (wfin.basics)."""
    f = S.wfin_bicimi(T, son)
    assert f is not None
    yer = {S.ay(y): y for y in f.years}
    O = {L: wfin.of_year(f, yer[L]) for L in ds if L in yer}
    rows = []
    for k in ORAN[tur]:
        n, fmt, tip = yb.oran(k)
        x = {str(L): O[L].get(k) for L in O}
        vs = [v for v in x.values()]
        if sum(v is not None for v in vs) > 1:
            rows.append(dict({"n": U.cell(n, tip), "_f": fmt, "s": _egilim(vs, k)}, **x))
    return U.table("Oranlar, mali yıl", [U.col("n", "Oran", w="wide")] + [U.col(str(L), _ad(L, "Y"), "n2") for L in ds] + [U.col("s", "Eğilim", "spark")], rows, nosort=True, search=False, son=True, id="fa-oran",
                   note="Fiyata bağlı olmayan oranlar; F/K gibi çarpanların geçmişi `" + c.code + " RV` ekranındadır. Ortalama isteyen oran, bir önceki yılın bilançosu yoksa boştur. Borçta kiralama da sayılır; 2019'dan önce kiralama bilançoya yazılmıyordu.")

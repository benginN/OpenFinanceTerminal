"""GELIR: para hangi üründen, ülkeden ve müşteriden kazanılıyor.

New York'ta kaydı olan şirkette son yıllık rapordan (SEC, bt/model/kirilim.py): ürün, bölge, bölüm kârı ve büyük müşteriler, üç yıl. BIST'te sanayi şirketinin
yurt içi ve yurt dışı satışı, bankanın ve sigortanın gelir kalemleri. Cümlelerin eşikleri burada, denetimi tests/test_kirilim.py'dedir.
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional, Sequence, Tuple

from ..core import req, tr
from ..core.errors import FetchError, NoData, Slow, UserError
from ..model import edgar, etf, fin, inst, kirilim as K, market, stats, wfin
from . import fn, ui as U
from ._sec import kapi, red
from ._yabanci import sim, yil
from .mali import _load

ANLAMLI = 5.0                 # cümlede adı geçecek parçanın satıştaki en küçük payı, %
SIFIR = 0.05                  # üç yılda da bundan küçük kalan satır tabloya yazılmaz, %
TABAN = 0.25                  # bir önceki yıl satıştaki payı bundan küçük olan satırın büyümesi yazılmaz, %: neredeyse sıfırdan başlayan satır binlerce büyür
HIPER = ("TRY", "ARS")        # enflasyon muhasebesi: önceki yıllar da son yılın parasıyla yazılır, büyüme reeldir
PAY_OYNAR = 1.0               # payın değiştiğini söylemek için en az fark, puan
KAR_FARK = 15.0               # bölümün kârdaki payı satıştakinden bu kadar ayrılırsa söylenir, puan
TEK_MUSTERI = 10.0            # uyarı: tek müşterinin satıştaki payı, %
COK_MUSTERI = 50.0            # uyarı: birkaç müşterinin toplam payı, %
KURAL = (f"Büyümede yalnız satışın en az %{tr.fmt(ANLAMLI, 0)} kadarı olan parçalara bakılır. Bir payın eski hâli, en az {tr.fmt(PAY_OYNAR, 0)} puan değiştiyse yazılır. "
         f"Kârdaki payı satıştakinden en az {tr.fmt(KAR_FARK, 0)} puan fazla olan bölüm söylenir. Tek müşterinin payı %{tr.fmt(TEK_MUSTERI, 0)} ve üstüyse uyarı çıkar.")
GIRINTI = ("", "i1 mute", "i2 mute")
_yuz = lambda x: tr.fmt(x, 0)


class Satir(NamedTuple):
    u: str
    ad: str
    v: K.Dizi
    pay: K.Dizi                      # satıştaki payı, %
    g: Optional[float]               # son yılın büyümesi, %
    puan: Optional[float]            # toplam büyümeye katkısı, puan
    ic: int
    grup: bool
    yan: dict


def satir(k: K.Kirilim, d: K.Dal, bolge: bool = False, ic: int = 0) -> Satir:
    v, T = d.v, k.T
    a, b = (v[-2], v[-1]) if len(v) > 1 else (None, v[-1])
    return Satir(d.u, k.isim(d.u, bolge), v, [100 * x / t if x is not None and t else None for x, t in zip(v, T)], 100 * (b / a - 1) if a and T[-2] and 100 * a / T[-2] >= TABAN and b is not None and b >= 0 else None,
                 100 * ((b or 0.0) - (a or 0.0)) / T[-2] if len(T) > 1 and T[-2] and (a is not None or b is not None) else None, ic, bool(d.alt), d.yan)


def satirlar(k: K.Kirilim, b: K.Bolus, bolge: bool = False) -> List[Satir]:
    """Tablonun satırları: büyükten küçüğe, parçalar üst satırın altında."""
    def gez(ds: Sequence[K.Dal], ic: int) -> List[Satir]:
        return [s for d in sorted(ds, key=lambda d: -(d.v[-1] or 0.0)) for s in (satir(k, d, bolge, ic), *gez(K.ust(d.alt), ic + 1)) if any(abs(p or 0) >= SIFIR for p in s.pay)]
    return gez(K.ust(b.dal), 0)


def acik(k: K.Kirilim, b: K.Bolus, bolge: bool = False, en: int = 12) -> List[Satir]:
    """Grafiğin ve cümlenin satırları, büyükten küçüğe. Eleme ve merkez gibi satış olmayan satırlar girmez."""
    ss = [satir(k, d, bolge) for d in K.ac(K.ust(b.dal), k.T, en) if (d.v[-1] or 0.0) > 0 and d.u[0] != "~"]
    return sorted((s for s in ss if any((p or 0) >= SIFIR for p in s.pay)), key=lambda s: -(s.v[-1] or 0.0))


def ana(k: K.Kirilim) -> Tuple[Optional[K.Bolus], str]:
    """İlk dağılım: ürün. Ürünü ayırmayan şirkette bölüm; yongacıda (TSMC) yonganın kullanıldığı yer ürün adından daha çok şey söyler."""
    if k.pazar and (k.urun is None or k.urun.uc < 3 or k.urun_bolum):
        return k.pazar, "Kullanım alanı"
    return k.urun, "Bölüm" if k.urun_bolum else "Ürün"


# --- cümleler -----------------------------------------------------------------------------------------------------------------
def cumleler(k: K.Kirilim) -> List[str]:
    """En büyük parça, büyümenin geldiği yer, en büyük pazar ile Çin, kârın satıştan ayrıldığı bölüm. Sayı yetersizse cümle kurulmaz."""
    out: List[str] = []
    b, _ = ana(k)
    if b:
        kok = [satir(k, d) for d in K.ust(b.dal) if d.u[0] != "~"]
        ss = acik(k, b)
        en = max(kok, key=lambda s: s.v[-1] or 0.0, default=None)
        alt = ss[0] if ss else None
        if en and alt and en.grup and (en.pay[-1] or 0) >= 50 and alt.u != en.u and alt.u in {d.u for x in b.dal for y in K._hepsi([x]) if y.u == en.u for d in K._hepsi(y.alt)}:
            out.append(f"Satışın %{tr.suf(_yuz(en.pay[-1]))} {en.ad}; onun en büyük parçası {alt.ad} (satışın %{tr.suf(_yuz(alt.pay[-1]))}).")
        elif alt and len(ss) > 1:
            out.append(f"Satışın %{tr.suf(_yuz(alt.pay[-1]))} {alt.ad}.")
        out += buyume(k, ss)
    if k.bolge:
        out += pazar(k)
    q = karli(k)
    if q:
        out.append(q)
    return out


def buyume(k: K.Kirilim, ss: List[Satir]) -> List[str]:
    """Toplam büyüme ve en çok katkı veren parça; ondan hızlı büyüyen bir parça varsa o da."""
    if len(k.T) < 2 or not k.T[-2] or not ss:
        return []
    G = 100 * (k.T[-1] / k.T[-2] - 1)                                                          # type: ignore[operator]
    iyi = [s for s in ss if s.puan is not None and s.g is not None]
    if not iyi or abs(G) < 1:
        return []
    out = []
    if G > 0:
        a = max(iyi, key=lambda s: s.puan or 0)
        g, p = tr.fmt(G, 1), tr.fmt(a.puan, 1, True)
        out.append(f"Satış bir yılda, enflasyon ayıklanınca, %{g} arttı; en çok büyüten parça {a.ad} ({p} puan)." if k.ccy in HIPER else f"Satış bir yılda %{g} arttı; en çok büyüten parça {a.ad} ({p} puan).")
    else:
        a = min(iyi, key=lambda s: s.puan or 0)
        g, p = tr.fmt(-G, 1), tr.fmt(a.puan, 1, True)
        out.append(f"Satış bir yılda, enflasyon ayıklanınca, %{g} azaldı; en çok düşüren parça {a.ad} ({p} puan)." if k.ccy in HIPER else f"Satış bir yılda %{g} azaldı; en çok düşüren parça {a.ad} ({p} puan).")
    h = max((s for s in iyi if (s.pay[-1] or 0) >= ANLAMLI), key=lambda s: s.g or 0, default=None)
    if h and h.u != a.u and (h.g or 0) > max(G, 0) + 2:
        out.append(f"En hızlı büyüyen parça {h.ad}: {tr.pct(h.g, 0, True)}.")
    return out


def pazar(k: K.Kirilim) -> List[str]:
    """En büyük pazar ve Çin'in payı, iki yıl öncesiyle. Çin en büyük pazarsa bir kez geçer."""
    out = []
    ss = [s for s in acik(k, k.bolge, True) if (K.yer(s.u, k.ad.get(s.u, ""), k.ev) or ("", ""))[1]]          # type: ignore[arg-type]
    eski = f"{'iki' if len(k.T) > 2 else 'bir'}"
    en = ss[0] if ss else None
    cin = k.ulke.get("CN")
    p = [100 * x / t if x is not None and t else None for x, t in zip(cin, k.T)] if cin else []
    if en and len(ss) > 1 and (K.yer(en.u, k.ad.get(en.u, ""), k.ev) or ("", ""))[1] != "CN" and en.u != "us-gaap:NonUs":
        if en.pay[0] is not None and abs(en.pay[0] - en.pay[-1]) >= PAY_OYNAR and len(k.T) > 2:                # type: ignore[operator]
            out.append(f"En büyük pazar {en.ad}: %{_yuz(en.pay[-1])}, iki yıl önce %{_yuz(en.pay[0])} idi.")
        else:
            out.append(f"En büyük pazar {en.ad}: %{_yuz(en.pay[-1])}.")
    if p and p[-1] is not None and max(x or 0 for x in p) >= ANLAMLI:
        if p[0] is None or len(k.T) < 3:
            out.append(f"Çin'in payı %{_yuz(p[-1])}.")
        elif abs(p[-1] - p[0]) >= PAY_OYNAR:
            out.append(f"Çin'in payı %{_yuz(p[-1])}, iki yıl önce %{_yuz(p[0])} idi.")
        else:
            out.append(f"Çin'in payı %{_yuz(p[-1])}; iki yıldır aşağı yukarı aynı.")
    return out


def bolumler(k: K.Kirilim) -> List[Tuple[K.Bolum, Satir]]:
    """Kârı açıklanan bölümler; ara toplamlar ve merkez girmez."""
    return [(b, satir(k, b.dal, k.bolge_bolum)) for b in k.bolum if b.kar[-1] is not None and not K._genel(b.dal) and b.dal.u[0] != "~" and not any(x.kar[-1] is not None for x in k.bolum if x.dal in b.dal.alt)]


def karli(k: K.Kirilim) -> str:
    """Kârdaki payı satıştakinden belirgin ayrılan bölüm: AWS satışın %18'i, bölümlerin kârının %57'si"""
    bs = bolumler(k)
    top = sum(b.kar[-1] or 0.0 for b, _ in bs)
    if len(bs) < 2 or top <= 0:
        return ""
    b, s = max(bs, key=lambda x: 100 * (x[0].kar[-1] or 0) / top - (x[1].pay[-1] or 0))
    p = 100 * (b.kar[-1] or 0) / top
    if p - (s.pay[-1] or 0) < KAR_FARK or not s.pay[-1]:
        return ""
    return f"{s.ad} satışın %{tr.suf(_yuz(s.pay[-1]))} ama bölümlerin toplam kârının %{tr.suf(_yuz(p))}." if p <= 100 else f"{s.ad} satışın %{tr.suf(_yuz(s.pay[-1]))}; öteki bölümler zararda olduğu için kârın tamamı ondan geliyor."


def musteri(k: K.Kirilim) -> str:
    """Tek müşteriye bağımlılık uyarısı"""
    if not k.musteri:
        return ""
    tek = [m for m in k.musteri if m.kac == 1 and 100 * (m.pay[-1] or 0) >= TEK_MUSTERI]
    cok = next((m for m in k.musteri if m.kac > 1), None)
    if tek:
        m, p = tek[0], 100 * (tek[0].pay[-1] or 0)
        if len(tek) > 1:
            return f"Satışın %{tr.suf(_yuz(p))} tek müşteriden geliyor ({m.ad}); payı %10'u geçen {len(tek)} müşterinin toplamı %{_yuz(sum(100 * (x.pay[-1] or 0) for x in tek))}."
        return f"Satışın %{tr.suf(_yuz(p))} tek müşteriden geliyor: {m.ad}." if m.ad else f"Satışın %{tr.suf(_yuz(p))} tek müşteriden geliyor; rapor adını yazmıyor."
    if cok:
        p = 100 * (cok.pay[-1] or 0)
        if cok.en and cok.en > (cok.pay[-1] or 0):
            return f"En büyük {cok.kac} müşterinin her biri satışın %{_yuz(p)} ile %{_yuz(100 * cok.en)} arasında bir bölümünü alıyor."
        if p >= COK_MUSTERI:
            return f"Satışın %{tr.suf(_yuz(p))} yalnız {cok.kac} müşteriden geliyor."
    return ""


# --- bloklar ------------------------------------------------------------------------------------------------------------------
IPUCU = {"pay": "Bu satırın şirketin toplam satışındaki payı", "p0": "Aynı payın iki yıl önceki hâli", "g": "Satışın bir önceki yıla göre değişimi; raporun parasıyla, kur ve enflasyon ayıklanmamış", "gr": "Satışın bir önceki yıla göre değişimi. Şirket enflasyon muhasebesi uyguluyor: önceki yıl da son yılın parasıyla yazıldığı için büyüme reeldir",
         "puan": "Bu satırın satış artışı ÷ şirketin bir önceki yılki toplam satışı. Satırların puanları toplanınca şirketin büyümesini verir"}


def _tablo(k: K.Kirilim, b: K.Bolus, baslik: str, ad: str, bolge: bool = False, note: str = "") -> dict:
    ss = satirlar(k, b, bolge)
    yan = list(dict.fromkeys(u for s in ss for u in s.yan))[:3]
    rows: List[dict] = []
    for s in ss:
        rows.append({"ad": s.ad, "v": U.cell(s.v[-1], url=k.url), "pay": s.pay[-1] if (s.v[-1] or 0) > 0 else None, "p0": s.pay[0] if len(s.pay) > 2 else None, "g": s.g, "puan": s.puan, "_s": GIRINTI[min(s.ic, 2)],
                     **{f"y{i}": s.yan.get(u) for i, u in enumerate(yan)}})
    if not b.tam and b.oran < 1:
        t = (k.T[-1] or 0) * (1 - b.oran)
        rows.append({"ad": "Kalan", "v": t, "pay": 100 * (1 - b.oran), "_s": "mute"})
    return U.table(baslik, [U.col("ad", ad), U.col("v", f"Satış, {sim(k.ccy)}", "big"), U.col("pay", "Pay, %", "bar", tip=IPUCU["pay"]), U.col("p0", "İki yıl önce", "pc", tip=IPUCU["p0"], dec=0, nm=True) if len(k.y) > 2 else None,
                            U.col("g", "Bir yılda", "pct", tip=IPUCU["gr" if k.ccy in HIPER else "g"], dec=0), U.col("puan", "Büyümeye katkı", "pp", tip=IPUCU["puan"], dec=1, nm=True) if not yan else None]
                   + [U.col(f"y{i}", k.isim(u, True), "big", nm=True) for i, u in enumerate(yan)], rows, nosort=any(s.ic for s in ss), note=note, limit=24)


def _yigin(k: K.Kirilim, b: K.Bolus, baslik: str, bolge: bool = False) -> Optional[dict]:
    """Yıllara göre yığılmış satış, soldaki tablo boyunda. Yediden çok parça varsa küçükler tek renkte toplanır."""
    ss = acik(k, b, bolge)
    boy = 23 * min(24, len(satirlar(k, b, bolge))) + 22 * min(9, len(ss)) + 70
    if len(ss) < 2:
        return None
    ilk, son = (ss, []) if len(ss) <= 7 else (ss[:6], ss[6:])
    dizi = [{"name": s.ad, "v": [x if x and x > 0 else None for x in s.v]} for s in ilk]
    if son:
        dizi.append({"name": "Öteki parçalar", "v": [sum(s.v[i] or 0 for s in son) or None for i in range(len(k.T))], "color": "mute"})
    return U.bars(baslik, [yil(y) for y in k.y], dizi, f="big", stack=True, h=max(250, min(460, boy)))


def _katki(k: K.Kirilim, b: K.Bolus, baslik: str, bolge: bool = False) -> Optional[dict]:
    ss = sorted((s for s in acik(k, b, bolge) if s.puan is not None), key=lambda s: -(s.puan or 0))
    if len(ss) < 2 or len(k.T) < 2 or not k.T[-2]:
        return None
    if len(ss) > 9:
        orta = sorted(ss, key=lambda s: abs(s.puan or 0))[:len(ss) - 8]
        ss = [s for s in ss if s not in orta]
        t = sum(s.puan or 0 for s in orta)
        ad, v = [s.ad for s in ss] + ["Öteki parçalar"], [s.puan for s in ss] + [t]
    else:
        ad, v = [s.ad for s in ss], [s.puan for s in ss]
    return U.bars(baslik, ad, [{"name": "Büyümeye katkı", "v": v}], f="pp", horiz=True, sign=True)


def _bolum(k: K.Kirilim) -> Optional[dict]:
    bs = bolumler(k)
    if len(bs) < 2:
        return None
    top = sum(max(b.kar[-1] or 0.0, 0.0) for b, _ in bs) or 1.0
    marj = lambda b, i: 100 * b.kar[i] / b.ciro[i] if len(b.kar) >= -i and b.kar[i] is not None and b.ciro[i] else None
    rows = [{"ad": s.ad, "v": b.ciro[-1], "kar": U.cell(b.kar[-1], url=k.url), "kp": 100 * (b.kar[-1] or 0) / top if (b.kar[-1] or 0) > 0 else None, "m": marj(b, -1), "m1": marj(b, -2) if len(b.kar) > 1 else None,
             "dm": marj(b, -1) - marj(b, -2) if len(b.kar) > 1 and marj(b, -1) is not None and marj(b, -2) is not None else None} for b, s in sorted(bs, key=lambda x: -(x[0].kar[-1] or 0.0))]
    n = "Bölümlere dağıtılmayan merkez giderleri burada yoktur; bölüm kârlarının toplamı bu yüzden şirketin kârından büyük olabilir."
    return U.table("Bölümler ne kazandırıyor", [U.col("ad", "Bölüm"), U.col("v", f"Satış, {sim(k.ccy)}", "big", tip="Bölümler arası satış dahil"), U.col("kar", k.kar, "big", tip="Bölümün raporda açıklanan kârı"), U.col("kp", "Kârdaki payı, %", "bar", tip="Kâr eden bölümlerin toplam kârına göre", nm=True),
                                                U.col("m", "Marj", "pc", dec=1, tip="Bölüm kârı ÷ bölüm satışı"), U.col("m1", "Bir yıl önce", "pc", dec=1, nm=True), U.col("dm", "Marjda değişim", "pp", dec=1, nm=True)], rows, note=n)


def _musteri(k: K.Kirilim) -> Optional[dict]:
    if not k.musteri:
        return None
    y = [yil(x) for x in k.y]
    rows = [{"ad": m.ad or "Raporda adı yazılmayan müşteri", **{f"p{i}": U.cell(100 * p, t=f"%{_yuz(100 * p)} ile %{_yuz(100 * m.en)} arası") if m.en and i == len(y) - 1 and p is not None else 100 * p if p is not None else None for i, p in enumerate(m.pay)}} for m in k.musteri[:12]]
    return U.table("Büyük müşteriler: satıştaki payları", [U.col("ad", "Müşteri")] + [U.col(f"p{i}", x, "pc", dec=0) for i, x in enumerate(y)], rows, note="Şirketler satışının %10'unu geçen müşteriyi açıklamak zorundadır; çoğu adını yazmaz. Bu, malı başkasına satan bir dağıtıcı da olabilir.")


def _belge(k: K.Kirilim, sym: str) -> dict:
    b = k.b
    not_ = "Sayılar şirketin yıllık raporundaki işaretli tablolardan gelir; ara toplamlar ayıklanır ve parçaların toplamı şirketin toplam satışıyla karşılaştırılır (%1 içinde)."
    return U.kv("Kaynak", [("Belge", U.cell(f"{b.tur}, {tr.day(b.gun)}", url=k.url)), ("Mali yılın sonu", k.y[-1], "date"), ("Toplam satış", k.T[-1], "big", sim(k.ccy), "", f"{sym} FA"), ("Tepedeki cümleler", "kuralla kurulur", "str", KURAL)], cols=2, note=not_) if b else U.note(not_)


def _ulkeler(k: K.Kirilim) -> str:
    """Bölge tablosunda ayrı satırı olmayan ama raporda sayısı verilen ülkeler (Apple: ABD, Meta: ABD)"""
    var = {(K.yer(d.u, k.ad.get(d.u, ""), k.ev) or ("", ""))[1] for d in K._hepsi(k.bolge.dal)} if k.bolge else set()
    xs = sorted(((100 * v[-1] / k.T[-1], u) for u, v in k.ulke.items() if u not in var and v[-1] and k.T[-1]), reverse=True)[:4]
    return f"Tek başına açıklanan ülkeler: {', '.join(f'{K.ulke_adi(u)} %{_yuz(p)}' for p, u in xs)}." if xs else ""


def bloklar(k: K.Kirilim, sym: str) -> List[Optional[dict]]:
    b, ad = ana(k)
    s, m = cumleler(k), musteri(k)
    g = tr.pct(100 * (k.T[-1] / k.T[-2] - 1), 1, True) if len(k.T) > 1 and k.T[-2] and k.T[-1] else ""
    out: List[Optional[dict]] = [U.note(" ".join(s)) if s else None, U.note(m, "warn") if m else None]
    if b:
        t = {"Ürün": "Ürünlere göre satış", "Bölüm": "Bölümlere göre satış", "Kullanım alanı": "Kullanım alanına göre satış"}[ad]
        out.append(U.row([_tablo(k, b, t, ad), _katki(k, b, f"Satışın {g} değişimi hangi parçadan geldi, puan") if g else None],
                         _yigin(k, b, "Yıllara göre, ürünler" if ad == "Ürün" else "Yıllara göre, bölümler" if ad == "Bölüm" else "Yıllara göre, kullanım alanları"), w=(3, 2)))
    if k.bolge:
        n = " ".join(x for x in ("Şirket satışını ülkelere değil kendi iş bölgelerine ayırıyor." if k.bolge_bolum else "", _ulkeler(k)) if x)
        out.append(U.row([_tablo(k, k.bolge, "Bölgelere göre satış", "Bölge", True, n), _katki(k, k.bolge, f"Satışın {g} değişimi hangi bölgeden geldi, puan", True) if g else None], _yigin(k, k.bolge, "Yıllara göre, bölgeler", True), w=(3, 2)))
    out.append(U.row(_bolum(k), _musteri(k), w=(3, 2)) if _bolum(k) and _musteri(k) else _bolum(k) or _musteri(k))
    ek = [_tablo(k, x, t, a) for x, t, a in ((k.urun if b is k.pazar and not k.urun_bolum else None, "Ürünlere göre satış", "Ürün"), (k.kanal, "Satış kanalına göre", "Kanal"), (k.tur, "Müşteri türüne göre", "Müşteri türü")) if x and x.uc > 1]
    out += [U.row(*ek[i:i + 2]) for i in range(0, len(ek), 2)]
    out.append(_belge(k, sym))
    return out


def kisa(k: K.Kirilim) -> List[str]:
    """DES'teki cümle: yalnız altındaki iki çubukta görünen sayılar; büyüme ve geçmiş GELIR ekranında"""
    b, _ = ana(k)
    u = acik(k, b, False, 8) if b else []
    g = [s for s in acik(k, k.bolge, True, 8) if (K.yer(s.u, k.ad.get(s.u, ""), k.ev) or ("", ""))[1] not in ("", "-US", "-EV")] if k.bolge else []
    cin = 100 * (k.ulke["CN"][-1] or 0) / k.T[-1] if "CN" in k.ulke and k.T[-1] else 0.0
    out = [f"Satışın %{tr.suf(_yuz(u[0].pay[-1]))} {u[0].ad}."] if len(u) > 1 else []
    if g and g[0].u != (u[0].u if u else ""):
        out.append(f"En büyük pazar {g[0].ad}: %{_yuz(g[0].pay[-1])}.")
        if cin >= ANLAMLI and (K.yer(g[0].u, k.ad.get(g[0].u, ""), k.ev) or ("", ""))[1] != "CN":
            out.append(f"Çin'in payı %{_yuz(cin)}.")
    return out


def kucuk(c) -> List[Optional[dict]]:
    """DES'teki küçük bölüm: bir cümle ve iki yatay çubuk. Veri yoksa ekranı bekletmez; arkada alınır, gelince ekran yenilenir."""
    git = f"{c.sym} GELIR"
    bizde = c.r["kind"] == "EQ"
    if bizde and c.sym not in K.NY:
        return yerli_kucuk(c, git)
    if etf.is_fund(c.r):
        return []
    try:
        with req.brief(0.05):
            k = K.al(c.sym, 0.05)
    except FetchError as e:
        if bizde:
            return yerli_kucuk(c, git)                                                      # Turkcell: SEC'teki ayrıntı gelene kadar İş Yatırım'ın verdiği ayrım
        if isinstance(e, Slow):
            return [U.note("Satışın ürünlere ve bölgelere dağılımı SEC'ten alınıyor; gelince burada görünür.")]
        return kapi(e, "Satışın ürünlere ve bölgelere dağılımı") if red(e) else []
    if k is None:
        return []
    b, ad = ana(k)
    f = lambda t, ss: U.bars(t, [s.ad for s in ss], [{"name": "Satıştaki payı", "v": [s.pay[-1] for s in ss]}], f="pc", horiz=True, lo=0, hi=100, cmds=[git] * len(ss)) if len(ss) > 1 else None
    u, g = acik(k, b, False, 8)[:6] if b else [], acik(k, k.bolge, True, 8)[:6] if k.bolge else []
    if len(u) < 2 and len(g) < 2:
        return []
    t = f("Para nereden geliyor: ürünler" if ad == "Ürün" else "Para nereden geliyor: bölümler" if ad == "Bölüm" else "Para nereden geliyor: kullanım alanları", u)
    return [U.row([U.note(" ".join(kisa(k) + [x for x in (musteri(k),) if x]) + f" `{git}|Ayrıntısı`")]), U.row(t, f("Para nereden geliyor: bölgeler", g))]


# --- cüzdan -------------------------------------------------------------------------------------------------------------------
CIN_PAYI = 3.0                # cüzdan cümlesinde Çin'in adı geçsin diye en küçük pay, %
SATISA = {"US": "ABD'deki satışa", "CN": "Çin ve Hong Kong'daki satışa", "TR": "Türkiye'deki satışa", "+EM": "Avrupa, Orta Doğu ve Afrika'daki satışa", "+AP": "Asya Pasifik'in kalanındaki satışa", "+LA": "Amerika kıtasının kalanındaki satışa"}


def cuzdan_cumle(z: K.Cuzdan) -> List[str]:
    """Paranın dayandığı en büyük yer, Çin'in payı ve hesaba girmeyenler. Bilinen kısım paranın yarısından azsa cümle kurulmaz."""
    if not z.bilinen or z.bilinen < 0.5 * z.toplam:
        return []
    ad = lambda s: s.partition(":")[2]
    q = [y for y in z.yer if y]
    out = [f"Hisselerindeki paranın %{tr.suf(_yuz(z.pay(q[0])))} {SATISA[q[0]]} dayanıyor."] if q else []
    if q and q[0] != "CN" and z.pay("CN") >= CIN_PAYI:
        out.append(f"%{tr.suf(_yuz(z.pay('CN')))} Çin'deki satışa dayanıyor, en çok {ad(z.kim['CN'][0][0])} üzerinden.")
    d = 100 * (1 - z.bilinen / z.toplam)
    if d >= 1:
        out.append(f"Paranın %{tr.suf(_yuz(d))} bu hesapta yok: o şirketlerin satışını nerede yaptığı bilinmiyor.")
    return out


def cuzdan(pozisyonlar) -> List[Optional[dict]]:
    """Cüzdan ekranı için hazır bölüm: [(tam sembol, tutar)], tutarlar aynı parayla. Hisseler merkezlerine göre değil, sattıkları yere göre dağılır."""
    z = K.portfoy(pozisyonlar)
    ad = lambda s: s.partition(":")[2]
    rows = [{"yer": K.BUYUK[y], "pay": z.pay(y), "kim": U.cell(", ".join(f"{ad(s)} %{_yuz(100 * v / z.yer[y])}" for s, v in z.kim[y][:3]), cmd=f"{z.kim[y][0][0]} GELIR")} for y in z.yer]
    yok = ", ".join(ad(s) for s in z.yok[:6]) + (f" ve {len(z.yok) - 6} hisse daha" if len(z.yok) > 6 else "")
    n = ["Şirketin merkezi değil, malını sattığı yer sayılır; son yıllık raporundan."] + ([f"Satışının yeri bilinmeyenler: {yok}."] if z.yok else []) + ([f"{len(z.yolda)} şirketin raporu SEC'ten alınıyor; gelince hesaba girer."] if z.yolda else [])
    s = cuzdan_cumle(z)
    return [U.note(" ".join(s)) if s else None,
            U.table("Hisselerin parayı nerede kazanıyor", [U.col("yer", "Satışın yapıldığı yer"), U.col("pay", "Pay, %", "bar", tip="Hisselerindeki paranın, satışının yeri bilinen kısmına göre"), U.col("kim", "En çok hangi hisseden", tip="O yere dayanan paranın hisselere dağılımı")], rows, note=" ".join(n))
            if rows else U.note(" ".join(n[1:])) if n[1:] else None]


# --- ekran --------------------------------------------------------------------------------------------------------------------
@fn("GELIR", "Para nereden geliyor", "Hisse", kinds=inst.STOCKS, alias=("SEG", "SEGMENT", "KIRILIM"), topics=("fin",), ex="AAPL GELIR",
    desc="Satışın ürünlere, ülkelere, bölümlere ve büyük müşterilere dağılımı; büyümenin hangi parçadan geldiği")
def gelir(c):
    bizde = c.r["kind"] == "EQ"
    if bizde and c.sym not in K.NY:
        return bist(c)
    if etf.is_fund(c.r):
        return [U.note(f"{c.code} bir fondur: satışı yok, içinde şirketler var. İçindekiler ve ülke dağılımı: `{c.sym} DES`")]
    try:
        k = K.al(c.sym, 12)
    except FetchError as e:
        if bizde:
            return bist(c)
        if red(e):
            return kapi(e, "Satışın ürünlere ve bölgelere dağılımı")
        raise
    if k is None:
        return bist(c) if bizde else yok(c)
    c.src("SEC", k.y[-1], "", k.b.tur if k.b else "")
    return bloklar(k, c.sym)


def yok(c) -> List[Optional[dict]]:
    """SEC'e yıllık rapor vermeyen şirket: neden olmadığı ve aynı işte olup dağılımını yayımlayanlar"""
    ad = " ".join((c.r["name"] or c.code).split())
    if c.r["kind"] == "US" and edgar.cik(c.sym):
        out = [U.note(f"{ad} henüz SEC'e yıllık rapor vermedi: yeni halka arz olmuş ya da bir fon olabilir. Rapor gelince dağılım burada görünür.")]
    else:
        out = [U.note(f"{ad} yıllık raporunu SEC'e vermiyor. Ürün ve ülke dağılımını şirketler yalnız kendi raporunda yazar; bu program onu New York'ta kaydı olan şirketlerde okuyabiliyor.")]
    _, kol, W = wfin.kin(c.r, True)
    ss = [s for s in wfin.near(W, c.sym, 80) if s in W and edgar.cik(s)][:10] if c.sym in W else []
    rows = [{"ad": U.cell(W[s].get("name") or s.partition(":")[2], cmd=f"{s} GELIR"), "mcap": W[s].get("mcap"), "_cmd": f"{s} GELIR"} for s in ss]
    if rows:
        out.append(U.table(f"Aynı işte olup dağılımını yayımlayanlar: {kol}", [U.col("ad", "Şirket"), U.col("mcap", "Piyasa değeri, $", "big")], rows))
    return out


# --- Borsa İstanbul -----------------------------------------------------------------------------------------------------------
def yerli_cumle(c, y: K.Yerli) -> List[str]:
    """Sanayide yurt dışı satışın payı, geçmişi ve sektörü; ötekilerde en büyük iki gelir kalemi"""
    n = len(y.y)
    if y.tur == "XI_29":
        p, p0 = y.pay(0, -1), y.pay(0, 0)
        if p is None:
            return []
        eski = f"{y.y[0] // 100}"
        out = [f"Satışın %{tr.suf(_yuz(p))} yurt dışından; {eski} yılında %{_yuz(p0)} idi." if n > 1 and p0 is not None and abs(p - p0) >= PAY_OYNAR and p >= 0.5 else f"Satışın %{tr.suf(_yuz(p))} yurt dışından." if p >= 0.5 else "Satışın neredeyse tamamı yurt içinden."]
        m = sektor(c)[0]
        if m is not None:
            out.append(f"Sektörün ortası %{_yuz(m)}.")
        return out + yerli_buyume(y)
    ss = sorted(((y.pay(i, -1) or 0.0, ad, y.pay(i, 0)) for i, (ad, _) in enumerate(y.p)), reverse=True)
    (a, ad, a0), (b, ad2, _) = ss[0], ss[1]
    if a <= 0:
        return []
    out = [f"Gelirin en büyük parçası {ad}: %{_yuz(a)}, {y.y[0] // 100} yılında %{_yuz(a0)} idi." if a0 is not None and abs(a - a0) >= PAY_OYNAR else f"Gelirin en büyük parçası {ad}: %{_yuz(a)}."]
    if b >= ANLAMLI:
        out.append(f"İkincisi {ad2}: %{_yuz(b)}.")
    if ss[-1][0] <= -ANLAMLI:
        out.append(f"{ss[-1][1]} ise eksi: gelirin %{_yuz(-ss[-1][0])} kadarını götürüyor.")
    return out + yerli_buyume(y)


def yerli_kucuk(c, git: str) -> List[Optional[dict]]:
    """DES'teki tek cümle; büyüme DES'in kutularında zaten yazar"""
    try:
        y = K.yerli(fin.load(c.code, fetch=False))
    except (UserError, FetchError):
        return []
    s = yerli_cumle(c, y)[:2] if y else []
    return [U.note(" ".join(s) + f" `{git}|Ayrıntısı`")] if s else []


def yerli_buyume(y: K.Yerli) -> List[str]:
    """Son 12 ayın reel büyümesi ve en çok katkı veren parça. Dipnot satışın tamamını kapsamıyorsa katkı bulunamaz, cümle kurulmaz."""
    a, b = y.once[-1], y.T[-1]
    if not a or not b or a <= 0 or any(x is None for x in y.once) or not 0.95 <= y.kapsam() <= 1.05:
        return []
    G = 100 * (b / a - 1)
    ps = [(100 * ((v[-1] or 0.0) - (o or 0.0)) / a, ad) for (ad, v), o in zip(y.p, y.once)]
    if abs(G) < 1:
        return []
    x, ad = max(ps) if G > 0 else min(ps)
    g, p, dis = tr.fmt(abs(G), 1), tr.fmt(x, 1, True), ad == "Yurt dışı"
    if y.tur != "XI_29":
        return [f"Son 12 ayın geliri, enflasyon ayıklanınca, %{g} arttı; en çok büyüten parça {ad} ({p} puan)." if G > 0 else f"Son 12 ayın geliri, enflasyon ayıklanınca, %{g} azaldı; en çok düşüren parça {ad} ({p} puan)."]
    if G > 0:
        return [f"Son 12 ayın satışı, enflasyon ayıklanınca, %{g} arttı; en çok büyüten yurt dışı satış ({p} puan)." if dis else f"Son 12 ayın satışı, enflasyon ayıklanınca, %{g} arttı; en çok büyüten yurt içi satış ({p} puan)."]
    return [f"Son 12 ayın satışı, enflasyon ayıklanınca, %{g} azaldı; en çok düşüren yurt dışı satış ({p} puan)." if dis else f"Son 12 ayın satışı, enflasyon ayıklanınca, %{g} azaldı; en çok düşüren yurt içi satış ({p} puan)."]


def sektor(c) -> Tuple[Optional[float], List[Tuple[str, float]]]:
    """Sektörde yurt dışı satışın payı: medyan ve şirketler, büyükten küçüğe"""
    _, sn = market.snap(True)
    xs = sorted(((k, sn[k]["expr"]) for k in market.peers(sn, c.code) if 0 <= (sn[k].get("expr") if sn[k].get("expr") is not None else -1) <= 100), key=lambda x: -x[1])
    return (stats.median([v for _, v in xs]) if len(xs) > 4 else None), xs


def bist(c) -> List[Optional[dict]]:
    f = _load(c, 24)
    y = K.yerli(f)
    if y is None:
        if f.grp != "XI_29":
            raise NoData(f"{c.code} için gelirin parçaları kaynakta yok", f"Tablonun tamamı {c.code} FA ekranında.")
        return [U.note(f"Kaynakta {c.code} için yurt içi ve yurt dışı satış ayrımı yok. Bölümlere göre satış, varsa, mali tablonun KAP'taki dipnotunda yazar: `{c.code} KAP`. Satış ve kâr: `{c.code} FA`."), _sektor(c, sektor(c)[1])]
    son = y.son % 100 == 12                                                                # son rapor yıl sonuysa "son 12 ay" o yılın kendisidir
    J = list(range(len(y.y))) + ([] if son else [len(y.y)])
    yil_ = [str(d // 100) for d in y.y] + ([] if son else ["Son 12 ay"])
    s = yerli_cumle(c, y)
    sanayi = y.tur == "XI_29"
    rows = [{"ad": ad, "v": v[-1], "pay": y.pay(i, -1), "g": 100 * (v[-1] / o - 1) if o and o > 0 and (v[-1] or 0) > 0 else None, **{f"p{j}": y.pay(i, j) for j in range(len(y.y))}} for i, ((ad, v), o) in enumerate(zip(y.p, y.once))]
    k = y.kapsam()
    nt = f"Dipnottaki iki satışın toplamı, gelir tablosundaki satışın %{tr.suf(_yuz(100 * k))}; paylar dipnotun kendi içinde hesaplanır." if sanayi and abs(k - 1) > 0.05 else ""
    out: List[Optional[dict]] = [U.note(" ".join(s)) if s else None,
                                 U.row(U.table("Yurt içi ve yurt dışı satışın payı" if sanayi else "Gelirin parçaları",
                                               [U.col("ad", "Parça"), U.col("v", "Son 12 ay, TL", "big"), U.col("pay", "Pay, %", "bar", tip="Son 12 ayda toplamdaki payı"), U.col("g", "Bir yılda, reel", "pct", dec=0, tip="Son 12 ay, bir yıl önceki 12 aya göre; enflasyondan arındırılmış", nm=True)]
                                               + [U.col(f"p{j}", str(d // 100), "pc", dec=0, nm=True, tip="O yıl toplamdaki payı", top="Eski payı") for j, d in enumerate(y.y)], rows, nosort=True, note=nt),
                                       U.bars("Yurt içi ve yurt dışı satış, bugünkü TL" if sanayi else "Gelirin parçaları, bugünkü TL", yil_, [{"name": ad, "v": [v[j] for j in J]} for ad, v in y.p], f="big", stack=True, h=230), w=(3, 2))]
    if sanayi:
        out.append(_sektor(c, sektor(c)[1]))
    out.append(U.note(f"{y.f.note()} Tablonun tamamı: `{c.code} FA`."))
    return out


def _sektor(c, xs: List[Tuple[str, float]]) -> Optional[dict]:
    if len(xs) < 3:
        return None
    i = next((i for i, (k, _) in enumerate(xs) if k == c.code), None)
    xs = xs if len(xs) <= 16 else xs[:15] + [xs[i]] if i is not None and i > 15 else xs[:16]
    return U.bars("Sektördekiler: satışın yurt dışından gelen payı", [k for k, _ in xs], [{"name": "Yurt dışı payı", "v": [v for _, v in xs]}], f="pc", horiz=True, lo=0, hi=100, cmds=[f"{k} GELIR" for k, _ in xs], hot=next((j for j, (k, _) in enumerate(xs) if k == c.code), None))

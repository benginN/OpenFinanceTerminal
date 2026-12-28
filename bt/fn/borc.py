"""Şirketin borcu ne zaman doluyor, kasası yetiyor mu, yenilenirse kârı ne olur: BORC. Hesap bt/model/borc.py'dedir."""
from __future__ import annotations

import datetime as dt
import math
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import tr
from ..core.errors import FetchError, NoData, Slow, UserError
from ..model import borc as B
from ..model import borsa, deger, edgar, etf, ev, fin, inst, market, metrics, series, yurtdisi
from . import _sec, fn
from . import _yabanci as yb
from . import ui as U
from ._pazar import artan, cap, pazar, pick
from .bildirim import stray
from .piyasa import name

DERECE = {"yok": ("Borcu yok", "good", "Faiz ödenen borcu, kasasının %2'sinden az"),
          "tum": ("Kasası bütün borcuna yeter", "good", "Nakit ve kısa vadeli yatırımı, vadesi ne olursa olsun bütün borcundan çok"),
          "kasa": ("Kasası bir yıllığa yeter", "good", "Nakit ve kısa vadeli yatırımı, 12 ay içinde dolan borcundan çok"),
          "nakit": ("Kasası ve bir yıllık nakdi yeter", "", "Kasa tek başına yetmiyor; son 12 ayda işletme nakdinden yatırım harcaması çıkınca kalan para eklenince yetiyor"),
          "yeni": ("Yeni borç gerekir", "warn", "Kasa ile bir yılda elinde kalan nakdin toplamı, 12 ay içinde dolan borcundan az")}
SINIF = "Kasa bütün borca yetiyorsa, yalnız bir yıllığa yetiyorsa, bir yılda elinde kalan nakitle birlikte yetiyorsa ya da hiçbiri yetmiyorsa. Bir yılda kalan nakit: son 12 ayın işletme nakdi eksi yatırım harcaması."
LIMIT = "Bankaların açtığı ama kullanılmamış kredi limitleri bu hesapta yok; limiti olan şirket, kasası yetmese de borcunu oradan ödeyebilir."
FINANS = ("Bankada, sigortada ve aracı kurumda borç işin ham maddesidir: toplanan mevduat ve ihraç edilen tahvil kredi ya da yatırım olarak kullanılır. Kasanın bir yıllık borca yetip yetmemesi ödeme gücünü göstermez; "
          "özkaynağın varlıklara oranı ve takipteki krediler gösterir.")
KOL = "Bu borcun büyük bölümü müşterilere verilen taşıt ve makine kredilerinin kaynağı olabilir: otomobil ve iş makinesi üreticileri bu kredileri kendi finansman şirketleriyle verir. O krediler geri ödendikçe borç da kapanır; bilanço ikisini ayrı yazmadığı için kasa kıyası olduğundan kötü görünür."
AZ = 8                                                # bundan az şirketi olan kolda "çoğu böyle" denmez


@fn("BORC", "Borç takvimi", "Hisse", opt=inst.STOCKS, alias=("DDIS", "DEBT"), topics=("fin", "snap"),
    desc="Şirketin borcu hangi yıl doluyor, kasası ve bir yıllık nakdi buna yetiyor mu, faiz artarsa kârı ne olur; bütün borsada kasası yetmeyen şirketler", ex="AAPL BORC")
def borc(c):
    """Borç, faiz ödenen borçtur: krediler, tahviller, finansman bonoları. Tedarikçilere borç, vergi ve (ayrı yazılabildiği yerde) kiralama yükümlülükleri içinde değildir.
    Yıl yıl takvim ABD'ye bildirim veren şirketlerin yıllık raporundan gelir; ötekilerde bilanço borcu ikiye ayırır: 12 ay içinde dolan ve sonra dolan."""
    if not c.r:
        return _piyasa(c)
    return stray(c, _yabanci(c) if yb.yabanci(c) else _bist(c))


# --- tek şirket ------------------------------------------------------------------------------------------------------------
def _p(x: Optional[float], s: str) -> str:
    return f"{tr.big(x)} {s}"


def _ay(d: int) -> str:
    """Mali yılın bittiği ay. Yılı 1 Şubat'ta biten şirketin yılı Ocak'ta bitmiş sayılır; takvim yılıyla aynıysa yalnız yıl."""
    g = tr.ymd(tr.to_date(d) - dt.timedelta(days=10))
    return str(g // 10000) if g // 100 % 100 == 12 else tr.month(g // 100, True)


def cumle(D: B.Durum, s: str, yeni: Optional[float] = None, kol: str = "", kredi: bool = False, elle: bool = False) -> List[str]:
    """Ekranın başındaki cevap. Eşikler DERECE'dedir; veri yetmiyorsa cümle yoktur. kol: benzerlerinin durumu. kredi: borcun çoğu müşteri kredilerinin kaynağı; faizini müşteri öder, kâra etkisi yazılmaz. elle: yenileme faizini kullanan yazdı."""
    k, out = B.derece(D.kasa, D.kisa, D.borc, D.fcf), []
    if not k:
        return []
    kisa, kasa, borc_, gun = D.kisa or 0, D.kasa or 0, D.borc or 0, tr.day(D.d)
    if k == "yok":
        return [f"Şirketin faiz ödediği borcu yok; {gun} bilançosunda kasasında {_p(kasa, s)} var." if borc_ <= 0 else f"Borcu yok denecek kadar az: {gun} bilançosunda {_p(borc_, s)} borcuna karşı kasasında {_p(kasa, s)} var."]
    if k == "tum":
        out.append(f"Kasasındaki {_p(kasa, s)}, {_p(borc_, s)} tutan bütün borcunu ödemeye yetiyor. " + (f"Borcun {_p(kisa, s)} kadarı 12 ay içinde doluyor." if kisa > 0 else "12 ay içinde dolan borcu yok."))
    elif k == "kasa":
        out.append(f"{gun} bilançosuna göre 12 ay içinde {_p(kisa, s)} borcu doluyor; kasasında {_p(kasa, s)} var." if kisa > 0 else f"{gun} bilançosuna göre 12 ay içinde dolan borcu yok; kasasında {_p(kasa, s)}, toplam {_p(borc_, s)} borcu var.")
    else:
        out.append(f"{gun} bilançosuna göre 12 ay içinde {_p(kisa, s)} borcu doluyor; kasasında yalnız {_p(kasa, s)} var.")
        acik = kisa - kasa
        if k == "nakit":
            out.append(f"Aradaki {_p(acik, s)}, şirketin yatırımlarından sonra bir yılda elinde kalan nakitle ({_p(D.fcf, s)}) kapanıyor.")
        elif D.fcf is None:
            out.append(f"Aradaki {_p(acik, s)} için ya işletmesinden nakit üretmesi ya da yeni borç bulması gerekiyor.")
        elif D.fcf > 0:
            out.append(f"Yatırımlarından sonra bir yılda elinde kalan nakit ({_p(D.fcf, s)}) aradaki farka yetmiyor; {_p(acik - D.fcf, s)} için borcunu yenilemesi gerekiyor.")
        else:
            out.append("Yatırımları bir yılda ürettiği nakdi aştığı için elinde para da kalmıyor; dolan borcu ancak yenileyerek ödeyebilir.")
    if kol:
        out.append(kol)
    if D.net and borc_ > 0 and not kredi:
        if D.net < 0:
            out.append(f"Şirket son 12 ayda zarar etti; borcunun faizi 1 puan artarsa zararı yılda {_p(B.etki(D, borc_, 1)[0], s)} büyür.")
        elif D.ort is not None and yeni is not None:
            x = B.etki(D, borc_, yeni - D.ort)[1] or 0
            f_, p_ = tr.pct(yeni, 1), tr.pct(abs(x), 1)
            if elle:
                out.append(f"Borcunun tamamını {f_} faizle yenilerse yıllık kârı {p_} azalır." if x < -0.05 else f"Borcunun tamamını {f_} faizle yenilerse yıllık kârı {p_} artar." if x > 0.05 else f"Borcunun tamamını {f_} faizle yenilemesi yıllık kârını değiştirmez.")
            else:
                out.append(f"Borcunun tamamını bugünkü faizle ({f_}) yenilerse yıllık kârı {p_} azalır." if x < -0.05 else f"Borcunun tamamını bugünkü faizle ({f_}) yenilerse yıllık kârı {p_} artar: bugün daha yüksek faiz ödüyor." if x > 0.05
                           else f"Borcunun tamamını bugünkü faizle ({f_}) yenilemesi yıllık kârını değiştirmez.")
        else:
            x = B.etki(D, borc_, 1)[1] or 0
            out.append(f"Borcunun faizi 1 puan artarsa yıllık kârı {tr.pct(abs(x), 1)} azalır." if abs(x) >= 0.05 else "Borcu kârına göre küçük: faizin 1 puan artması yıllık kârını binde birden az azaltır.")
    return out


def _ton(k: str) -> str:
    return "warn" if k == "yeni" else "info"


def _neyle(k: str) -> Optional[dict]:
    """Tablo hücresi: dolan borcu neyle öder"""
    ad = {"yok": "Borcu yok", "tum": "Kasa (bütün borç)", "kasa": "Kasa", "nakit": "Kasa + nakit", "yeni": "Yeni borç"}
    return U.cell(ad[k], DERECE[k][2], DERECE[k][1]) if k else None


def _seri(id: str) -> Tuple[Optional[float], int]:
    try:
        d, v = series.get(id, 0)
        return (v[-1], d[-1]) if d else (None, 0)
    except (FetchError, UserError):                   # seri daha inmemiş: ekranın asıl konusu değil, faiz kutusu boş kalır
        return None, 0


def _yeni_faiz(c, D: B.Durum) -> Tuple[Optional[float], str]:
    """Bugün borçlansa ödeyeceği faizin tahmini ve nasıl bulunduğu: devletin 10 yıllık faizi + şirket tahvillerinin farkı."""
    if D.ccy == "TRY":
        v, d = _seri("KRTICARI")
        return v, ""
    v, i = deger.faiz(c.r, D.ccy, c.quote)
    if v is None:
        return None, ""
    ad = i["name"] if i else ""
    iyi = B.makas(D, (c.r or {}).get("sector"))
    g, gd = _seri("HYSPREAD" if iyi is False else "IGSPREAD")
    if g is None:
        return v, f"{ad} devlet tahvilinin faizi ({tr.pct(v, 2)}) alındı; şirketlerin fazladan ödediği fark daha inmedi."
    a, b, d = tr.pct(v, 2), tr.pct(g, 2), tr.day(gd)
    if iyi is False:
        return v + g, f"{ad} devlet tahvilinin faizine ({a}) kredi notu düşük şirketlerin ABD'de fazladan ödediği {b} eklendi ({d}); düşük not farkı, faaliyet kârı faizinin yalnız {tr.fmt(D.fk, 1)} katı olduğu için kullanıldı. Tahmindir: şirketin gerçek faizi notuna ve vadeye göre değişir."
    return v + g, f"{ad} devlet tahvilinin faizine ({a}) kredi notu yüksek şirketlerin ABD'de fazladan ödediği {b} eklendi ({d}). Tahmindir: şirketin gerçek faizi notuna ve vadeye göre değişir."


def _kutular(D: B.Durum, s: str, yeni: Optional[float], nereden: str) -> dict:
    k = B.derece(D.kasa, D.kisa, D.borc, D.fcf)
    n, renk, neden = DERECE.get(k, ("Bilinmiyor", "mute", "Bir yıllık borç ya da kasa kaynakta yok"))
    yat = None if D.nakit is None or D.kasa is None else D.kasa - D.nakit
    kasa_tip = "Nakit ve bir yıl içinde paraya çevrilecek yatırımlar" + (f": {_p(D.nakit, s)} nakit, {_p(yat, s)} kısa vadeli yatırım" if yat and yat > 0 else "") + (f". Ayrıca {_p(D.uzy, s)} uzun vadeli menkul kıymeti var; kasaya sayılmadı" if D.uzy else "")
    kat = metrics.div(D.kasa, D.kisa)
    kat_yazi = None if kat is None else f"dolan borcun {tr.fmt(kat, 1)} katı" if kat >= 1 else f"dolan borcun {tr.pct(kat * 100, 0)} kadarı"
    yil = metrics.div(D.borc, D.fcf) if D.fcf and D.fcf > 0 else None
    yk = "Bilançonun borç toplamı; kiralama yükümlülükleri içinde olabilir" if D.kira else "Krediler, tahviller ve finansman bonoları; kiralama yükümlülükleri dışında"
    eski = D.ortd and not B._yakin(D.ortd, D.d, 100)
    return U.tiles([
        ("Dolan borcu ödeme gücü", U.cell(n, neden, renk), "str", None, "str", SINIF),
        ("12 ay içinde dolan borç", D.kisa, "big", f"toplam borç {_p(D.borc, s)}", "str", yk),
        ("Kasa", D.kasa, "big", kat_yazi, "str", kasa_tip),
        ("Bir yılda elinde kalan nakit", D.fcf, "big", None if D.cfo is None else f"işletme nakdi {_p(D.cfo, s)}", "str", "Son 12 ayın işletme nakdi eksi yatırım harcaması. Temettü ve geri alım bundan ödenir"),
        ("Borç kaç yılda kapanır", yil, "n1", "elinde kalan nakdin hepsiyle" if yil is not None else "elinde nakit kalmıyor" if D.fcf is not None and D.fcf <= 0 and D.borc else None, "str", "Toplam borç ÷ bir yılda elinde kalan nakit"),
        ("Ödediği ortalama faiz", D.ort, "pc", f"{D.ortd // 10000} yılında; sonrasını açıklamadı" if D.ort is not None and eski else f"bugün yenilense {tr.pct(yeni, 1)}" if D.ort is not None and yeni is not None else None, "str", "Yıllık faiz gideri ÷ yılın başı ve sonundaki borcun ortalaması") if D.ccy != "TRY" else None,
        ("Faizi karşılama", D.fk, "x", "faaliyet kârı ÷ faiz gideri" if not eski else f"faiz gideri {D.ortd // 10000} yılının", "str", "1'in altı: faaliyet kârı faizi ödemeye yetmiyor. 3'ün üstü rahat sayılır; elektrik, su ve gayrimenkulde 1,5") if D.fk is not None else None])


def _takvim(D: B.Durum, s: str, yan: Optional[dict] = None) -> List[Optional[dict]]:
    """Yıl yıl dolan borç; takvim yoksa iki dilim. yan: sağ sütunda alta gelen tablo."""
    e = B.egri(D)
    neyle = U.bars("Neyle ödeyecek?", ["12 ay içinde dolan borç", "Kasa", "Bir yıllık işletme nakdi", "Yatırım harcaması"], [{"name": s, "v": [D.kisa, D.kasa, D.cfo, None if D.capex is None else abs(D.capex)], "color": 1}], f="big", horiz=True, h=210, hot=0,
                   note="İşletme nakdi ve yatırım harcaması son 12 ayındır. Yatırım harcaması işletme nakdinden çıkar; kalanı borç ödemeye, temettüye ve geri alıma gider.")
    sag = [neyle, yan] if yan else neyle
    if not e:
        if D.uzun is not None and D.kisa is not None and D.borc:
            return [U.row(U.bars("Borç ne zaman doluyor?", ["12 ay içinde", "Daha sonra"], [{"name": s, "v": [D.kisa, D.uzun], "color": 1}], f="big", h=230, labels=True, refs=[(D.kasa, "Kasa")] if D.kasa and D.kasa < 3 * max(D.kisa, D.uzun) else [],
                                 note="Bu şirkette yıl yıl takvim yok: bilanço borcu yalnız ikiye ayırıyor. " + LIMIT), sag)]
        return [neyle]
    t = D.tak[0]
    ad = [_ay(d) for d, _, _ in e[:-1]] + ["sonrası"]
    ss = [{"name": "Uzun vadeli borcun dolan bölümü", "v": [x for _, x, _ in e], "color": 1}]
    if e[0][2]:
        ss.append({"name": "Kısa vadeli borçlanma", "v": [x or None for _, _, x in e], "color": 2})
    tepe = max(x + y for _, x, y in e)
    not_ = f"Takvim {tr.day(t.d)} tarihli rapordan ({t.tur}); her çubuk o ay biten mali yılda ödenecek tutar." if e[0][0] % 10000 // 100 != 12 else f"Takvim {tr.day(t.d)} tarihli rapordan ({t.tur}); her çubuk o yıl ödenecek tutar."
    if not B._yakin(t.d, D.d, 10):
        not_ += f" Şirketler bu dökümü yılda bir verir. {tr.day(D.d)} bilançosuna göre bugünkü 12 aylık borç {_p(D.kisa, s)}: ilk çubuğun bir bölümü o günden beri ödendi ya da yenilendi."
    return [U.row(U.bars("Borç hangi yıl doluyor?", ad, ss, f="big", stack=True, h=300, refs=[(D.kasa, "Kasa")] if D.kasa and D.kasa < 2.5 * tepe else [], labels=len(ss) == 1, note=not_ + " Kiralama yükümlülükleri ve ödenecek faiz içinde değil. " + LIMIT), sag, w=[3, 2])]


def _fark(D: B.Durum, s: str, cik: int) -> Optional[dict]:
    F = B.fark(D.tak)
    if not F:
        return None
    a, b = B.yillik(D.tak)[1], B.yillik(D.tak)[0]
    rows: List[dict] = [{"d": "Bu yıl ödenecekti", "a": F.dolan, "b": None, "f": None}] + [{"d": _ay(d) if d else "Sonrası", "a": x, "b": y, "f": y - x} for d, x, y in F.satir]
    n = (f"Geçen yılki rapora göre son bir yılda {_p(F.dolan, s)} ödemesi gerekiyordu. " +
         (f"Toplam borcu {_p(F.onceki, s)} iken {_p(F.simdi, s)} oldu: dolanı ödedi, üstüne {_p(F.yeni, s)} yeni uzun vadeli borç aldı." if F.yeni > 0.02 * F.onceki
          else f"Toplam borcu {_p(F.onceki, s)} iken {_p(F.simdi, s)} oldu: dolanı ödedi, vadesi gelmeyen {_p(-F.yeni, s)} borcu da erken kapattı." if F.yeni < -0.02 * F.onceki
          else f"Toplam borcu {_p(F.onceki, s)} iken {_p(F.simdi, s)} oldu: dolanı ödedi, yeni uzun vadeli borç almadı."))
    return U.table("Geçen yılın takvimiyle fark", [U.col("d", "Dolduğu mali yıl"), U.col("a", f"{_ay(a.d)} raporu", "big"), U.col("b", f"{_ay(b.d)} raporu", "big"), U.col("f", "Fark", "big", nt=True, tip="Artı: araya yeni borç girdi ya da borç o yıla ertelendi. Eksi: erken ödendi")],
                   rows, nosort=True, search=False, csv=False, foot={"d": "Toplam", "a": F.onceki, "b": F.simdi, "f": F.simdi - F.onceki}, note=n)


def _gecmis(D: B.Durum, not_: str = "") -> Optional[dict]:
    g = [x for x in D.gec if x[1] is not None and x[2] is not None][-28:]
    if len(g) < 4:
        return None
    d = [x[0] for x in g]
    return U.line("Kasa ve 12 ay içinde dolan borç", [U.series("Kasa", d, [x[1] for x in g], color=2), U.series("12 ay içinde dolan borç", d, [x[2] for x in g], color=1)], "big", h=260, zero=True,
                  note="Kasa çizgisi borcun altına indiği dönemlerde şirket dolan borcu kasasından ödeyemezdi." + not_)


def _dilimler(D: B.Durum) -> Optional[dict]:
    ys = B.yillik(D.tak)[:12][::-1]
    if len(ys) < 4:
        return None
    g = [(t.v[0][1], sum(x for _, x in t.v[1:5]), sum(x for _, x in t.v[5:])) for t in ys]
    return U.bars("Vadelerin geçmişi", [_ay(t.d) for t in ys], [{"name": n, "v": [x[i] for x in g], "color": i + 1} for i, n in enumerate(("Bir yıl içinde", "2-5 yıl", "5 yıldan sonra"))], f="big", stack=True, h=260,
                  note="Her yıllık raporun takvimi. Uzun vadeye yayılan borç, faiz yükseldiğinde şirketi daha geç etkiler.")


def _yenileme(c, D: B.Durum, s: str, once: Optional[float], nereden: str) -> Optional[dict]:
    """Borç vadesi geldikçe yenilenir; faiz farkı kâra yavaş yavaş girer."""
    if not D.borc:
        return None
    yeni = c.num("faiz", "Yenileme faizi, %", round(once, 2) if once is not None else None, 0, 100, w=64, tip=nereden) if D.ort is not None and D.ccy != "TRY" else None
    artis = c.num("puan", "Faiz kaç puan artarsa", 1, 0.25, 20, w=48, tip="Tablonun son sütunları: yenilenen borcun faizi bu kadar puan yükselirse")
    var = yeni is not None and D.ort is not None
    kar = bool(D.net and D.net > 0)
    rows = []
    for d, x in B.birikimli(D):
        e0 = B.etki(D, x, yeni - D.ort) if var else (None, None)                                       # type: ignore[operator]
        e1 = B.etki(D, x, artis or 0)
        rows.append({"d": "Borcun tamamı" if not d else f"{tr.month(d // 100)} sonuna kadar dolan", "x": x, "e0": e0[0], "p0": e0[1], "e1": e1[0], "p1": e1[1]})
    t = tr.fmt(artis, 2 if (artis or 0) % 1 else 0)
    ust = f"Bugünkü faizle ({tr.pct(yeni, 1)})" if not c.p.get("faiz") else f"{tr.pct(yeni, 1)} faizle"
    n = ["Şirketin sabit faizli borcu vadesi gelene kadar eski faizle kalır; bu yüzden etki yıllara yayılır.", "Faiz gideri vergiden düşüldüğü için kâra etkisi vergiden sonrasıdır."]
    if var:
        n[:0] = [f"Bugün ortalama {tr.pct(D.ort, 1)} faiz ödüyor."] + ([f"Yenileme faizi nasıl bulundu: {nereden}"] if not c.p.get("faiz") else [])
    return U.table("Borç yenilendikçe faiz faturası", [U.col("d", "Yenilenen borç", w="wide"), U.col("x", "Tutar", "big"),
                   *([U.col("e0", "Yıllık ek faiz", "big", top=ust, nt=True, tip="Eksi: bugün ödediğinden az faiz öder"), U.col("p0", "Yıllık kâra etkisi", "pct", top=ust)] if var else []),
                   U.col("e1", "Yıllık ek faiz", "big", top=f"Faiz {t} puan artarsa", nt=True), U.col("p1", "Yıllık kâra etkisi", "pct", top=f"Faiz {t} puan artarsa") if kar else None],
                   rows, nosort=True, search=False, csv=False,
                   note=" ".join(n))


def _kol(c, m: str) -> Tuple[Optional[dict], str]:
    """Aynı sanayi kolunda, aynı borsada büyüklüğü yakın şirketler; kolun çoğu aynı durumdaysa bunu söyleyen cümle."""
    sn = (market.snap(True) if m == "TR" else yurtdisi.snap(m))[1]
    try:
        xs = [x for x in B.tablo(m, 2) if x.code in sn]
    except (FetchError, NoData):                                                                  # ilk kez hesaplanıyor: ekran onsuz açılır, bitince yenilenir
        return None, ""
    k = c.code if m != "TR" else inst.main_class(c.code)
    me = sn.get(k) or {}
    ad = me.get("ind") or me.get("sector")
    q = [x for x in xs if ad and (sn[x.code].get("ind") or sn[x.code].get("sector")) == ad]
    if len(q) < 4:
        return None, ""
    al = lambda x: sn[x.code].get("mcap_s") or sn[x.code].get("mcap") or 0
    ben = next((al(x) for x in q if x.code == k), me.get("mcap") or 0)
    q.sort(key=lambda x: abs(math.log((al(x) or 1) / (ben or 1))))
    pre = "EQ:" if m == "TR" else c.sym.partition(":")[0] + ":"
    rows = [{"code": U.cell(x.code, sym=pre + x.code), "name": name(x.code) if m == "TR" else sn[x.code].get("name"), "k": x.kisa * x.k, "c": x.kasa * x.k, "o": metrics.div(x.kasa, x.kisa) if x.kisa else None, "der": _neyle(x.der),
             "_s": "hl" if x.code == k else "", "_pin": x.code == k, "_cmd": f"{pre}{x.code} BORC"} for x in q[:12] if al(x)]
    n = sum(1 for x in q if x.der in ("nakit", "yeni"))
    cc = yb.sim(borsa.need(m).ccy)
    az = next((x.der for x in q if x.code == k), "") in ("nakit", "yeni") and len(q) >= AZ and 2 * n >= len(q)
    return U.table(f"Aynı koldaki şirketler: {ad}", [U.col("code", "Kod"), U.col("name", "Ad", w="wide", nm=True), U.col("k", f"12 ayda dolan, {cc}", "big"), U.col("c", f"Kasa, {cc}", "big"), U.col("o", "Kasa ÷ dolan", "x", tip="1'in altı: kasa bir yıllık borca yetmiyor"), U.col("der", "Neyle öder", tip=SINIF)],
                   rows, nosort=True, search=False, csv=False, note=f"Büyüklüğü en yakın olanlar önce. Bu kolda borcu bilinen {len(q)} şirketin {n} tanesinin kasası bir yıllık borcuna yetmiyor." if len(q) >= AZ else ""), \
        f"Bu kolda olağan bir durum: borcu bilinen {len(q)} şirketin {n} tanesinin kasası da bir yıllık borcuna yetmiyor." if az else ""


def _sonra(c, ek: Sequence[str] = ()) -> dict:
    s = c.sym if yb.yabanci(c) else c.code
    return U.note(" · ".join([*ek, f"Sağlamlık puanı ve iflas uyarısı: `{s} SKOR`", f"Bilançonun ayrıntısı: `{s} FA`", "Kasası yetmeyen öteki şirketler: `BORC`"]))


def _finans(c, D: Optional[B.Durum], s: str, oz: Sequence[Tuple[int, Optional[float], Optional[float]]], cik: int = 0) -> list:
    """oz: [(gün, özkaynak, varlıklar)], eskiden yeniye"""
    P = [(d, metrics.div(a, b, 100)) for d, a, b in oz if a is not None and b]
    out: List[Optional[dict]] = []
    if P and P[-1][1] is not None:
        d1, v = P[-1]
        xs = [f"{tr.day(d1)} bilançosunda özkaynağı varlıklarının {tr.pct(v, 1)} kadarı: varlıkları bu kadar değer yitirirse ortakların payı sıfırlanır."]
        e = next(((d, x) for d, x in P if abs((tr.to_date(d1) - tr.to_date(d)).days - 1826) < 60), None) or (P[0] if (tr.to_date(d1) - tr.to_date(P[0][0])).days > 700 else None)
        if e:
            xs.append(f"Oran {tr.month(e[0] // 100)} sonunda {tr.pct(e[1], 1)} idi.")
        out.append(U.note(" ".join(xs)))
    out.append(U.note(FINANS))
    if len(P) >= 4:
        out.append(U.line("Özkaynak ÷ varlıklar", [U.series("Özkaynak ÷ varlıklar", [d for d, _ in P], [x for _, x in P])], "pc", h=260, note="Oran yükseldikçe şirket zarara daha dayanıklıdır. Bankalarda çoğunlukla %5 ile %15 arasındadır; sigortada ve aracı kurumda işin türüne göre değişir."))
    if D and D.tak and B.egri(D):
        t = D.tak[0]
        e = B.egri(D._replace(kay=""))
        out.append(U.bars("Uzun vadeli borç hangi yıl doluyor?", [_ay(d) for d, _, _ in e[:-1]] + ["sonrası"], [{"name": s, "v": [x for _, x, _ in e], "color": 1}], f="big", h=280, labels=True, note=f"Takvim {tr.day(t.d)} tarihli rapordan ({t.tur}). Mevduat ve kısa vadeli fonlama içinde değil."))
        F, V = _fark(D, s, cik), _dilimler(D)
        out.append(U.row(F, V) if F and V else F or V)
    k = c.sym if yb.yabanci(c) else c.code
    out.append(U.note(f"Kârlılığı ve benzerleri arasındaki yeri: `{k} SKOR` · Sermaye, mevduat ve kredi kalemleri: `{k} FA`"))
    return [x for x in out if x]


def _yabanci(c) -> list:
    r = c.r
    if etf.is_fund(r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur; borç takvimi şirketler içindir", f"Fonun ne tuttuğu ve maliyeti: `{c.sym} DES`")
    out: List[Optional[dict]] = []
    s_, sirket, kapi_ = None, None, []
    f = yb.tablo(c, 5, sus=True)
    try:
        s_, sirket, m = B.sec_ozet(c.sym, 6)
        if m:
            c.meta(m)
    except Slow:
        kapi_ = [U.note("Yıl yıl takvim ABD'nin sermaye piyasası kurumundan (SEC) alınıyor; gelince ekran kendiliğinden yenilenir.")]
    except FetchError as e:
        kapi_ = _sec.kapi(e, "Yıl yıl borç takvimi")
    D = B.yabanci(r, f, s_)
    cik = sirket.cik if sirket else 0
    if f and (f.bank() or f.insurer()) or r["sector"] == "Finans" and (f or D):
        ccy = f.ccy if f else D.ccy                                                                          # type: ignore[union-attr]
        c.sub = f"{yb.para(ccy)}, raporlandığı gibi"
        a, e = ({**(f.A.get(k) or {}), **(f.Q.get(k) or {})} if f else {} for k in ("assets", "eq"))
        return kapi_ + _finans(c, D, yb.sim(ccy), [(d, e.get(d), a[d]) for d in sorted(a)], cik)
    if not D or D.kisa is None and D.uzun is None and not D.tak:
        if kapi_:
            return kapi_ + [_sonra(c)]
        raise NoData(f"{c.code} için bilançonun borç kalemleri kaynakta yok", "Bu borsadaki şirketlerin tabloları kaynakta bulunmuyor." if not f else "Şirketin borcu olmayabilir ya da kaynak kalemi vermiyor.")
    s = yb.sim(D.ccy)
    me = r["meta"].get("ind") or ""
    c.sub = f"{yb.para(D.ccy)}, raporlandığı gibi"
    fav = f.ttm("ebitda") if f else None
    kredi = me in ("Otomobil", "Makine") and bool(D.borc) and (fav is None or (D.borc or 0) > 2.5 * fav)
    if kredi:                                                                                       # finansman kolunun faizi satış maliyetinde durur: gider ÷ borç oranı anlamsız
        D = D._replace(ort=None, fk=None)
    once, nereden = _yeni_faiz(c, D)
    tablo = _yenileme(c, D, s, once, nereden)
    elle = c.p.get("faiz")
    yeni = tr.num_in(elle) if elle else once
    k = B.derece(D.kasa, D.kisa, D.borc, D.fcf)
    b = borsa.of(r)
    K, olagan = _kol(c, b.id) if b else (None, "")
    xs = cumle(D, s, yeni, olagan, kredi, bool(elle))
    if xs:
        out.append(U.note(" ".join(xs), "info" if olagan else _ton(k)))
    out += kapi_
    out.append(_kutular(D, s, once, nereden))
    if kredi:
        out.append(U.note(KOL))
    out += _takvim(D, s, _fark(D, s, cik))
    V, G = _dilimler(D), _gecmis(D)
    out.append(U.row(V, G) if V and G else V or G)
    out += [tablo, K]
    if D.tak and cik:
        t = D.tak[0]
        out.append(U.table("Belgeler", [U.col("ad", "Ne", w="wide"), U.col("d", "Bilanço günü", "date"), U.col("g", "Verildiği gün", "date"), U.col("no", "Belge")],
                           [{"ad": "Vade takvimi: " + ("yıllık rapor" if x.tur.split("/")[0] in B.YILLIK else "ara rapor"), "d": x.d, "g": x.gun, "no": U.cell(f"{x.tur} {x.no}", url=edgar.ozet_adres(cik, x.no))} for x in [t] + [y for y in B.yillik(D.tak)[:2] if y.no != t.no][:1]]
                           + ([{"ad": "Son bilanço: kasa ve bir yıllık borç", "d": D.d, "g": None, "no": U.cell(D.no, url=edgar.ozet_adres(cik, D.no))}] if D.no and D.no != t.no else []), nosort=True, search=False, csv=False))
    out.append(_sonra(c))
    return [x for x in out if x]


def _bist(c) -> list:
    D, f = B.bist(c.code, 28)
    c.src("İş Yatırım", None, "eod", f"mali tablo {fin.label(f.last)}")
    if not D or yurtdisi.gics(c.code, c.r["sector"])[0] == "Finans":
        return _finans(c, None, "TL", [(B._ay_sonu(f.real(q)), f.get("eq", q), f.get("tot_a", q)) for q in f.axis("q", 28)])
    if D.kisa is None and D.uzun is None:
        raise NoData(f"{c.code} bilançosunda borç kalemleri yok", f"Bilançonun tamamı: `{c.code} FA`")
    s = "TL"
    k = B.derece(D.kasa, D.kisa, D.borc, D.fcf)
    tablo = _yenileme(c, D, s, None, "")
    K, olagan = _kol(c, "TR")
    xs = cumle(D, s, None, olagan)
    fx, net = f.get("fxpos"), f.value(f.last, "4BEB", "ttm", "", True)
    pay = metrics.div(f.value(f.last, "4BD", "ttm"), f.get("rev"), 100)
    out: List[Optional[dict]] = [U.note(" ".join(xs), "info" if olagan else _ton(k)) if xs else None]
    acik = net if net else fx
    if acik and D.borc and abs(acik) > 0.05 * D.borc:
        yurt = f" Satışlarının {tr.pct(pay, 0)} kadarı yurt dışına; döviz geliri bu etkiyi zamanla dengeler." if pay and pay >= 20 else ""
        kor = f" Kurdan korunma sözleşmeleri sayılmadan açık {_p(-fx, s)}." if net and fx and fx < 0 and fx < 1.1 * net else ""
        out.append(U.note((f"Döviz borcu ve öteki döviz yükümlülükleri, döviz varlıklarından {_p(-acik, s)} fazla. TL %10 değer kaybederse {_p(-acik * 0.1, s)} kur farkı gideri doğar." if acik < 0
                           else f"Döviz varlıkları, döviz borcu ve öteki döviz yükümlülüklerinden {_p(acik, s)} fazla. TL %10 değer kaybederse {_p(acik * 0.1, s)} kur farkı geliri doğar.") + yurt + kor, "warn" if acik < -0.5 * D.borc and not yurt else "info", "Kur riski"))
    out.append(_kutular(D, s, None, ""))
    out += _takvim(D, s)
    G = _gecmis(D, " Tutarlar son raporun alım gücüyledir." if f.tms else "")
    kr, kd = _seri("KRTICARI")
    faiz = [tablo] if tablo else []
    if kr is not None and tablo:
        faiz.append(U.note(f"Bankalar {tr.day(kd)} haftasında şirketlere TL krediyi ortalama {tr.pct(kr, 1)} yıllık bileşik faizle verdi. Şirketin borcunun ne kadarı TL, ne kadarı döviz ve değişken faizli, bilançoda değil rapor dipnotunda yazar; bu yüzden burada yalnız faizin artmasının etkisi hesaplandı."))
    out += [U.row(G, faiz)] if G and faiz else [G, *faiz]
    out.append(K)
    out.append(_sonra(c, [f"Şirketin kredi ve tahvil bildirimleri: `{c.code} KAP`"]))
    return [x for x in out if x]


# --- bütün borsa ------------------------------------------------------------------------------------------------------------
def _piyasa(c) -> list:
    b = pick(c, ev.ev().id)
    p = pazar(c, b=b)
    gr = c.opt("g", "Şirketler", [("ana", "Sanayi ve hizmet"), ("ayri", "Gayrimenkul ve kiralama")], "ana", tip="Bankalar ve öteki finans şirketleri listede yok: onlarda borç işin ham maddesidir")
    v = c.opt("v", "Göster", [("az", "Kasası yetmeyenler"), ("yeni", "Yeni borç gerekenler"), ("tum", "Hepsi")], "az")
    artan(c)
    sn = p.sn
    L = [x for x in B.tablo(b.id) if x.code in sn]
    tur = B.turler(b.id, sn)
    q = [x for x in L if tur[x.code] == gr]
    if b.id == "US" and B.hazir():
        c.src("SEC", str(max(x.d for x in q)) if q else None, "", "borç, kasa ve vade takvimi")
    elif b.id != "TR":
        c.src("Yahoo", None, "", "bilançolar")
    n = Counter(x.der for x in q)
    az = n["nakit"] + n["yeni"]
    pay = metrics.div(az, len(q), 100)
    out: List[Optional[dict]] = []
    if len(q) >= 5:
        N, A = tr.fmt(len(q), 0), tr.fmt(az, 0)
        bas = ((f"{b.country}: borcu bilinen {N} gayrimenkul ve kiralama şirketinin {A} tanesinin kasası, 12 ay içinde dolacak borcuna yetmiyor." if az else f"{b.country}: borcu bilinen {N} gayrimenkul ve kiralama şirketinin hepsinin kasası, 12 ay içinde dolacak borcuna yetiyor.") if gr == "ayri" else
               f"{b.country}: borcu bilinen {N} şirketin {A} tanesinin kasası, 12 ay içinde dolacak borcuna yetmiyor." if az else f"{b.country}: borcu bilinen {N} şirketin hepsinin kasası, 12 ay içinde dolacak borcuna yetiyor.")
        out.append(U.note(" ".join([bas] + ([f"Bunların {tr.fmt(n['yeni'], 0)} tanesi, bir yılda elinde kalan nakit eklenince de açığı kapatamıyor: borcunu yenilemek zorunda."] if n["yeni"] else []))))
    ks = ("yok", "tum", "kasa", "nakit", "yeni")
    al = lambda x: cap(p, sn[x.code]) or 0
    kat: Dict[str, List[B.Satir]] = {}
    for x in q:
        kat.setdefault(sn[x.code].get("sector") or "Belirsiz", []).append(x)
    ds = sorted(((a, xs) for a, xs in kat.items() if len(xs) >= AZ and a != "Belirsiz"), key=lambda t: -sum(1 for x in t[1] if x.der in ("nakit", "yeni")) / len(t[1]))
    out.append(U.row(U.bars("Dolan borcu neyle öder?", [DERECE[k][0] for k in ks], [{"name": "Şirket sayısı", "v": [n[k] for k in ks], "color": 1}], f="int", horiz=True, h=230, hot=4, note=SINIF),
                     U.bars("Kasası yetmeyenlerin payı, sektörlere göre", [a for a, _ in ds], [{"name": "Pay", "v": [100 * sum(1 for x in xs if x.der in ("nakit", "yeni")) / len(xs) for _, xs in ds], "color": 1}], f="pc", horiz=True, h=60 + 24 * len(ds),
                            note="Geliri düzenli olan elektrik ve su şirketlerinde borcu yenileyerek taşımak olağandır; aynı durum satışı dalgalanan şirkette daha risklidir.") if len(ds) > 2 else None))
    q2 = [x for x in q if v == "tum" or x.der == "yeni" or v == "az" and x.der == "nakit"]
    q2.sort(key=lambda x: -al(x))
    rows = [{"code": U.cell(p.code(x.code), sym=p.sym(x.code)), "name": p.name(x.code), "sector": sn[x.code].get("sector"), "k": x.kisa * x.k, "c": x.kasa * x.k, "o": metrics.div(x.kasa, x.kisa), "f": None if x.fcf is None else x.fcf * x.k,
             "a": None if x.fcf is None else min(0.0, (x.kasa + x.fcf - x.kisa)) * x.k or None, "b": (x.kisa + (x.uzun or 0)) * x.k, "der": _neyle(x.der), "mcap": al(x) or None,
             "_cmd": f"{p.sym(x.code)} BORC"} for x in q2]
    cc = p.ccy
    out.append(U.table({"az": "Kasası bir yıllık borcuna yetmeyenler", "yeni": "Yeni borç bulması gerekenler", "tum": "Bütün şirketler"}[v],
                       [U.col("code", "Kod"), dict(p.ad(), nm=not p.sayi), U.col("sector", "Sektör", nm=True), U.col("k", f"12 ayda dolan, {cc}", "big"), U.col("c", f"Kasa, {cc}", "big", tip="Nakit ve kısa vadeli yatırım"), U.col("o", "Kasa ÷ dolan", "x", tip="1'in altı: kasa bir yıllık borca yetmiyor"),
                        U.col("f", f"Kalan nakit, {cc}", "big", tip="Bir yılda: son 12 ayın işletme nakdi eksi yatırım harcaması", nm=True), U.col("a", f"Karşılanmayan, {cc}", "big", tip="Kasa ve bir yılda kalan nakit çıkınca karşılanmayan bölüm", nm=True),
                        U.col("b", f"Toplam borç, {cc}", "big", nm=True), U.col("der", "Neyle öder", tip=SINIF, nm=True), U.col("mcap", f"Piyasa değeri, {cc}", "big")],
                       rows, sort=["mcap", -1], limit=60, search=True, note=LIMIT + " Otomobil ve iş makinesi üreticilerinde borcun büyük bölümü müşterilere verilen kredilerin kaynağı olabilir. " + ("Kiralama yükümlülükleri kısa borcun içinde olabilir." if b.id not in ("US",) or not B.hazir() else "Kiralama yükümlülükleri dışarıda; borcunu yalnız dipnotta bildiren şirketlerde mali tablodaki toplam kullanıldı."),
                       empty="Bu seçimde şirket yok"))
    return [x for x in out if x]

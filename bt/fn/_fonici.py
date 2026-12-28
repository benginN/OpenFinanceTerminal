"""Fonun içi: ETFS'nin tek fon, birden çok fon ve hisse görünümleri ile portföyün “Fonların içi” sekmesi.

Ağırlıkların iki hâli var: raporda yazan (portföyün günü) ve o günden bugüne fiyatlarla taşınan tahmin. Cümleler tahminle kurulur, tabloda ikisi de durur.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import cal, req, tr
from ..core.errors import FetchError, Slow
from ..model import etf, fonici as F, haberad, inst, pf, stats, yurtdisi
from . import ui as U
from ._sec import kapi

SATIR = 600                          # tabloya konan en çok şirket; dünya fonunda on bin var
P500 = "US:VOO"                      # S&P 500'ün raporu olan fonu
TAHMIN = "Rapordaki ağırlık, şirketin o günden bugüne fiyat değişimiyle taşındı. Fon arada alım satım yaptıysa gerçek ağırlık farklıdır"
YOLDA = "Fonun içindekiler SEC'ten alınıyor; gelince ekran kendiliğinden tazelenir."
y1 = lambda x: tr.fmt(x, 1)
yuv = lambda x: None if x is None else round(x, 3)               # tabloda görünenden bir basamak fazlası; yanıt yarı yarıya küçülür


def _kisa(ad: str) -> str:
    return haberad.kisa(ad)


def _kod(sym: str) -> str:
    return (inst.get(sym) or {}).get("code") or sym.partition(":")[2]


def _al(sym: str, wait: float = 1.0) -> Tuple[Optional[F.Icerik], List[dict]]:
    """(içerik, yoksa yerine yazılacaklar)"""
    try:
        return F.ic(sym, wait), []
    except Slow:
        return None, [U.note(YOLDA)]
    except FetchError as e:
        return None, kapi(e, "Fonun içindekiler")


# --- tek fon ---------------------------------------------------------------------------------------------------------------
class Ozet:
    """Fonun ekranda kullanılan sayıları: rapordaki ve bugünkü ağırlıklar aynı şirket anahtarıyla."""

    def __init__(self, x: F.Icerik):
        self.x = x
        self.y, self.R = F.bugun(x)
        self.bag = F._bag(x.rows)
        self.sir = F.sirketler(self.y.rows, bag=self.bag)
        self.once = {s.key: s.w for s in F.sirketler(x.rows, bag=self.bag)}
        self.etki = F.etki(x, self.R, self.bag)
        self.ws = [s.w for s in self.sir if s.w > 0]
        self.n, self.yari = len(self.ws), F.yari(self.ws)
        self.hisse, self.fon = self.y.pay("hisse"), self.y.pay("fon")
        self.tahvil = F.tahvil(x)
        self.tahmin = bool(self.R) and self.y is not x


def cumle(o: Ozet, degisim: Optional[float] = None) -> Tuple[str, str]:
    """Fonun tepesindeki söz: (başlık, metin). Dağılımın adı kuralla: 30'dan çok şirkette paranın yarısı şirketlerin beşte birinden azındaysa “ama”,
    üçte birinden çoğundaysa “aşağı yukarı eşit”. Hisse fonun yarısından azsa ve tahvili de yoksa cümle kurulmaz."""
    if o.hisse >= 50 and o.n >= 5:
        n, h = tr.fmt(o.n, 0), o.yari
        bas = f"{n} şirket var, ama paranın yarısı {h} şirkette." if o.n >= 30 and h <= 0.2 * o.n else f"{n} şirkete aşağı yukarı eşit bölünmüş." if o.n >= 30 and h >= 0.35 * o.n else f"{n} şirket var; paranın yarısı {h} şirkette."
        s, a = [], o.sir[0]
        if o.n > 20:
            s.append(f"En büyük 10 şirketin payı %{y1(sum(o.ws[:10]))}; {n} şirkete eşit bölünse %{y1(sum(o.ws) / o.n * 10)} olurdu.")
        s.append(f"En büyüğü {dil.Ham(_kisa(a.ad))}, payı %{y1(a.w)}: hissesi %10 düşerse fon yalnız bundan %{tr.fmt(a.w / 10, 2)} düşer.")
        if degisim is not None and o.etki and o.n > 5:
            q = sorted(o.etki.items(), key=lambda t: t[1])
            ad = {k.key: _kisa(k.ad) for k in o.sir}
            az, cok = q[0], q[-1]
            if az[1] <= -0.05 and cok[1] >= 0.05 and abs(degisim) >= 0.05:
                g, d, e, b = tr.day(o.x.gun), y1(abs(degisim)), y1(-az[1]), y1(cok[1])
                aa, bb = dil.Ham(ad.get(az[0], "")), dil.Ham(ad.get(cok[0], ""))
                s.append(f"{g} gününden bu yana fon %{d} düştü: en çok aşağı çeken {aa} (−%{e}), en çok yukarı taşıyan {bb} (+%{b})." if degisim < 0 else
                         f"{g} gününden bu yana fon %{d} yükseldi: en çok yukarı taşıyan {bb} (+%{b}), en çok aşağı çeken {aa} (−%{e}).")
        if o.hisse < 90:
            t, w = max(((t, w) for t, w in F.dagilim(o.y.rows, lambda k: k.tur) if t != "hisse"), key=lambda q: q[1])
            s.append(f"Fonun %{y1(100 - o.hisse)} kadarı hisse değil; en büyük kalemi: {F.AD[t]}, %{y1(w)}.")
        return bas, " ".join(s)
    t = o.tahvil
    if t and t.pay >= 50:
        s = []
        if t.art is not None and t.az is not None and t.kapsam >= 90:
            s.append(f"Bütün faizler 1 puan artarsa içindekilerin değeri yaklaşık %{y1(-t.art)} düşer, 1 puan inerse %{y1(t.az)} artar.")
            s.append(f"Rapor günündeki fiyatlarıyla vadelerine kadar tutulsalar yılda %{y1(t.getiri)} getirirler.")
        elif t.art is not None and t.az is not None and t.kapsam >= 50:
            s.append(f"Faizler 1 puan artarsa içindeki düz tahvillerin (tahvillerin %{tr.fmt(t.kapsam, 0)} kadarı) değeri yaklaşık %{y1(-t.art)} düşer, 1 puan inerse %{y1(t.az)} artar.")
        return f"{tr.fmt(t.n, 0)} tahvil var; vadelerine ortalama {y1(t.vade)} yıl kalmış.", " ".join(s)
    if o.fon >= 50:
        return "Bu fon başka fonları tutar.", ""
    return "", ""


def _yerine(x: F.Icerik, sym: str) -> str:
    """Fonun kendi raporu değilse neye bakıldığı"""
    if not x.yol:
        return ""
    k, a = etf.picks().get(sym), _kod(sym)
    ix = dil.Ham(k.index if k else "")
    if x.yol == "endeks":
        return f"{a}, içindekileri SEC'e bildiren fonlardan değil. İzlediği endeksin ({ix}) üye listesi gösteriliyor; ağırlıklar bizim piyasa değerlerimizle hesaplandı."
    if x.yol == "ayni":
        return f"{a}, içindekileri SEC'e bildiren fonlardan değil. Aynı endeksi ({ix}) izleyen `ETFS {x.kod}|{x.kod}` fonunun içi gösteriliyor; ikisinin içi hemen hemen aynıdır."
    return f"{a}, içindekileri SEC'e bildiren fonlardan değil. Yakın bir endeksi izleyen `ETFS {x.kod}|{x.kod}` fonunun içi gösteriliyor; şirketler büyük ölçüde aynı, ağırlıklar biraz farklıdır."


def bolum(c, f: dict) -> Tuple[Optional[dict], List[Optional[dict]]]:
    """Fon sayfasının iki parçası: (tepedeki cümle, “Fonun içi” bölümü). f: etf.info(c.r)"""
    if f.get("s") in ("emtia", "kripto", "doviz", "oynaklik") and not f.get("k"):
        return None, []
    x, bk = _al(c.sym)
    if not x:
        return None, bk or [U.note("İçindekilerin listesi için açık bir kaynak yok: bu fon portföyünü okuyabildiğimiz bir kuruma bildirmiyor, aynı endeksi izleyip bildiren bir fon da bulunamadı. Güncel liste ihraççının sayfasındadır.", title="Fonun içi.")]
    if x.meta:
        c.meta(x.meta)
    o = Ozet(x)
    own = F.oranlar([c.sym], x.gun).get(c.sym) if o.R else None
    bas, metin = cumle(o, (own - 1) * 100 if own else None) if not f.get("k") else ("", "")
    out: List[Optional[dict]] = []
    if x.yol:
        out.append(U.note(_yerine(x, c.sym), title="Fonun içi."))
    if f.get("k"):
        out.append(U.note(f"Hedefini türev sözleşmelerle kurar; hisselerin payı fonun %{y1(o.hisse)} kadarı. Liste yalnız doğrudan tuttuklarıdır, fonun gerçek oynaklığını göstermez.", title="Fonun içi."))
    out.append(_kutular(c, o))
    out += _tahvil(o) if o.tahvil and o.tahvil.pay >= 50 else _hisse(c, o, (own - 1) * 100 if own else None) if o.n >= 3 else _fonlar(o)
    return (U.note(metin, title=bas) if bas else None), out


def _kutular(c, o: Ozet) -> dict:
    x, it = o.x, []                                                                                            # type: Tuple[F.Icerik, List[Optional[tuple]]]
    t = o.tahvil
    if o.n >= 5 and o.hisse >= 10:
        ulk = [(a, w) for a, w in F.dagilim((k for k in o.y.rows if k.tur == "hisse" and k.w > 0), lambda k: k.ulke) if a]
        it += [("Şirket sayısı", o.n, "int", f"yarısı {o.yari} şirkette", "str", "Aynı şirketin iki pay grubu (GOOGL ile GOOG) bir sayılır. Alttaki: hisselere ayrılan paranın yarısını tutan en az sayıda şirket"),
               ("İlk 10 şirket", sum(o.ws[:10]), "pc", f"en büyüğü %{y1(o.ws[0])}", "str", "En büyük 10 şirketin fondaki payı, bugünkü tahmin"),
               ("En büyük ülke", ulk[0][0], "str", f"%{y1(ulk[0][1])}", "str", "Şirketin yönetildiği ülke; bilinmiyorsa raporda yazan") if ulk else None]
    if t and t.pay >= 50:
        it += [("Tahvil sayısı", t.n, "int", f"fonun %{y1(t.pay)} kadarı", "str"), ("Ortalama kalan vade", t.vade, "n1", "yıl", "str", "Ağırlıklı ortalama"),
               ("Vadeye kadar getiri", t.getiri, "pc", "yıllık, rapor gününde", "str", "Raporda yazan fiyattan, tahviller vadesine kadar tutulursa; yılda iki kuponla bileşik. Fonun kendi getirisi değildir, ücret düşülmedi") if t.getiri is not None and t.kapsam >= 50 else None,
               ("Faiz 1 puan artarsa", t.art, "pct", f"inerse +%{y1(t.az)}", "str", "Her düz tahvil 1 puan yüksek ve düşük getiriyle yeniden fiyatlandı; ağırlıklı ortalama") if t.art is not None and t.az is not None and t.kapsam >= 50 else None]
    v = etf.picks().get(c.sym)
    if o.hisse >= 50 and c.sym != P500 and not (v and v.index == "S&P 500") and x.kod != "VOO":
        p = _sp()
        if p:
            q = F.ortusme(o.y, p)
            it.append(("S&P 500 ile örtüşme", q.pay, "pc", f"{_kod(c.sym)} ile VOO", "str", "Her şirkette iki fondaki ağırlığın küçüğü alınıp toplanır. %100: aynı fon, %0: hiç ortak şirket yok", " ".join(("ETFS", _kod(c.sym), "VOO"))))
    it += [("Net varlık", x.net, "big", "dolar", "str", "Raporun günündeki net varlık; aynı fonun borsada işlem görmeyen payları da içinde") if x.net else None,
           ("Portföyün günü", x.gun, "date", f"yayımlandığı gün {tr.day(x.ver)}" if x.ver and x.ver != x.gun else None, "str", "Fon üç ayda bir rapor verir; rapor portföyün gününden yaklaşık 60 gün sonra yayımlanır")]
    return U.tiles(it)


def _sp() -> Optional[F.Icerik]:
    """S&P 500 fonunun bugüne taşınmış içi; elde yoksa arkada istenir, ekran beklemez."""
    try:
        x = F.raporu(P500, 0.05)
        return F.bugun(x)[0] if x else None
    except FetchError:
        return None


def _kaynak(o: Ozet) -> List[str]:
    x = o.x
    if x.yol == "endeks":
        return ["Ağırlık: piyasa değeri; fiyat ağırlıklı endekste fiyat."]
    s = [f"Kaynak: {x.kod} fonunun ABD'nin sermaye piyasası kurumuna (SEC) verdiği portföy raporu, {tr.day(x.gun)} günü.", "Rapor üç ayda bir gelir ve yaklaşık iki ay geriden yayımlanır."]
    if o.tahmin:
        s.append("“Bugün” sütunu tahmindir: ağırlıklar o günden bugüne fiyatlarla taşındı, fonun arada yaptığı alım satım bilinmez.")
    return s


def _satirlar(o: Ozet, ss: Sequence[F.Sirket]) -> List[dict]:
    rows = []
    for s in ss:
        r, e = o.once.get(s.key, 0.0), o.etki.get(s.key)
        rows.append({"n": U.cell(dil.Ham(s.ad), "" if s.sym else "Borsada işlem görmüyor ya da dizinde yok"), "k": U.link(_kod(s.sym), s.sym) if s.sym else None, "w": yuv(s.w), "r": yuv(r), "d": yuv(e / r * 100) if e is not None and r else None, "e": yuv(e),
                     "s": s.sektor or None, "u": s.ulke or None, "_cmd": f"{s.sym} DES" if s.sym else None})
    return rows


def _hisse(c, o: Ozet, own: Optional[float]) -> List[Optional[dict]]:
    ss = o.sir
    not_ = _kaynak(o)
    if len(ss) > SATIR:
        not_ = [f"En büyük {tr.fmt(SATIR, 0)} şirket yazıldı; kalan {tr.fmt(len(ss) - SATIR, 0)} şirketin toplam payı %{y1(sum(s.w for s in ss[SATIR:]))}."] + not_
    tek = not o.tahmin
    cols = [U.col("n", "Şirket", w="wide"), U.col("k", "Kod", "sym", nm=True), U.col("w", "Ağırlık, %" if tek else "Bugün, %", "bar", dec=2, tip="" if tek else TAHMIN), None if tek else U.col("r", "Raporda, %", "n2", tip=f"{tr.day(o.x.gun)} günü fonun net varlığındaki payı"),
            None if tek else U.col("d", "Rapordan beri", "pct", tip=f"Hissenin fiyatı {tr.day(o.x.gun)} gününden bu yana dolarla ne kadar değişti; temettü hariç"), None if tek else U.col("e", "Fona etkisi", "pct", dec=2, tip="Rapordaki ağırlık × fiyat değişimi: bu şirket tek başına fonu yüzde kaç oynattı"),
            U.col("s", "Sektör", nm=True), U.col("u", "Ülke", nm=True)]
    foot = None if tek else {"n": "Toplam", "r": sum(o.once.values()), "e": sum(o.etki.values())}
    t = U.table("Fonun içindeki şirketler", cols, _satirlar(o, ss[:SATIR]), limit=25, search=len(ss) > 25, foot=foot, note=" ".join(not_), id="ici")
    return [U.row(t, _dagilimlar(c, o) + [_oynatan(o, own), _bilesim(o)], w=(5, 3))]


def _dagilimlar(c, o: Ozet) -> List[Optional[dict]]:
    """Sektör ve ülke çubukları; S&P 500'ün sektörleri eldeyse yanında"""
    H = [k for k in o.y.rows if k.tur == "hisse" and k.w > 0]
    top = sum(k.w for k in H) or 1
    s = [(a or "Bilinmiyor", w / top * 100) for a, w in F.dagilim(H, lambda k: k.sektor)]
    p = _sp() if c.sym != P500 and o.x.kod != "VOO" else None
    ss = [{"name": _kod(c.sym), "v": [w for _, w in s], "color": 1}]
    if p:
        B = [k for k in p.rows if k.tur == "hisse" and k.w > 0]
        tb = sum(k.w for k in B)
        g = {a or "Bilinmiyor": w / tb * 100 for a, w in F.dagilim(B, lambda k: k.sektor)}
        ek = [(a, 0.0) for a in g if a not in dict(s) and g[a] >= 1]
        s += ek
        ss[0]["v"] = [w for _, w in s]
        ss.append({"name": "S&P 500", "v": [g.get(a, 0.0) for a, _ in s], "color": "mute"})
    u = [(a or "Bilinmiyor", w / top * 100) for a, w in F.dagilim(H, lambda k: k.ulke)]
    tek = u[0][1] >= 90
    liste = " · ".join(f"{a} %{y1(w)}" for a, w in u[:4])
    sek = U.bars("Sektörler", [a for a, _ in s], ss, f="pc", horiz=True, note=f"Hisselere ayrılan paranın yüzdesi. Ülkeler: {liste}." if tek else "Hisselere ayrılan paranın yüzdesi.")
    if tek:
        return [sek]
    bas, kalan = u[:9], sum(w for _, w in u[9:])
    if kalan > 0:
        bas = bas + [(f"Öteki {len(u) - 9} ülke", kalan)]
    return [sek, U.bars("Ülkeler", [a for a, _ in bas], [{"name": "Ağırlık", "v": [w for _, w in bas], "color": 1}], f="pc", horiz=True, note="Şirketin yönetildiği ülke; işlem gördüğü borsa başka olabilir.")]


def _oynatan(o: Ozet, own: Optional[float]) -> Optional[dict]:
    """Rapordan bu yana fonu en çok oynatan şirketler, puan olarak"""
    if not o.etki or o.x.gun >= cal.today():
        return None
    q = sorted(((k, e) for k, e in o.etki.items() if abs(e) >= 0.005), key=lambda t: -t[1])
    if len(q) < 6:
        return None
    ad = {s.key: s for s in o.sir}
    bas = [t for t in q[:7] if t[1] > 0] + [t for t in q[-7:] if t[1] < 0]
    if len(bas) < 4:
        return None
    t = sum(o.etki.values())
    not_ = [f"Şirketin rapordaki ağırlığı × o günden bu yana fiyat değişimi. Bütün şirketlerin toplamı {tr.pct(t, 1, True)}."]
    if own is not None and abs(own - t) >= 1:
        not_.append(f"Fonun kendi fiyatı {tr.pct(own, 1, True)} oynadı: aradaki fark, dağıttığı temettüden ve o günden sonra yaptığı alım satımdan gelir.")
    return U.bars(f"{tr.day(o.x.gun)} gününden bu yana fonu ne oynattı", [dil.Ham(_kisa(ad[k].ad)) for k, _ in bas], [{"name": "Fona etkisi", "v": [e for _, e in bas], "color": "sign"}], f="pct", horiz=True, sign=True, cmds=[f"{ad[k].sym} GP" if ad[k].sym else None for k, _ in bas], note=" ".join(not_))


def _bilesim(o: Ozet) -> Optional[dict]:
    """Hisse dışında kayda değer bir şey varsa fonun bileşimi"""
    g = [(t, w) for t, w in F.dagilim(o.y.rows, lambda k: k.tur)]
    if sum(w for t, w in g if t not in ("hisse",)) < 5:
        return None
    return U.bars("Fonun bileşimi", [F.AD[t] for t, _ in g if abs(_) >= 0.05], [{"name": "Ağırlık", "v": [w for _, w in g if abs(w) >= 0.05], "color": 1}], f="pc", horiz=True, note="Net varlığın yüzdesi. Türev sözleşmelerde yalnız o günkü kâr ya da zarar yazılır, taşıdıkları pozisyonun büyüklüğü değil.")


def _fonlar(o: Ozet) -> List[Optional[dict]]:
    """Başka fonları tutan fon, ya da ne hisse ne tahvil: kalemler türüyle"""
    rows = [{"n": U.cell(dil.Ham(k.ad)), "k": U.link(_kod(k.sym), k.sym) if k.sym else None, "t": F.AD[k.tur], "w": k.w, "u": k.ulke or None, "_cmd": (f"{k.sym} ETFS" if k.tur == "fon" else f"{k.sym} DES") if k.sym else None} for k in o.y.rows[:SATIR] if abs(k.w) >= 0.005]
    return [U.table("Fonun içindekiler", [U.col("n", "Ad", w="wide"), U.col("k", "Kod", "sym", nm=True), U.col("t", "Tür"), U.col("w", "Ağırlık, %", "bar", dec=2), U.col("u", "Ülke", nm=True)], rows, limit=25, note=" ".join(_kaynak(o)), id="ici")]


DILIM = ((1, "1 yıldan az"), (3, "1–3 yıl"), (5, "3–5 yıl"), (7, "5–7 yıl"), (10, "7–10 yıl"), (20, "10–20 yıl"), (999, "20 yıldan çok"))


def _dilimler(x: F.Icerik) -> List[float]:
    """Tahvillerin ağırlığı, kalan süre dilimlerine göre (DILIM sırasıyla)"""
    g, v = tr.to_date(x.gun), [0.0] * len(DILIM)
    for k in x.rows:
        if k.tur in ("tahvil", "menkul") and k.w > 0 and k.vade > x.gun:
            v[next(i for i, (n, _) in enumerate(DILIM) if (tr.to_date(k.vade) - g).days / 365.25 <= n)] += k.w
    return v


def _vadeler(xs: Sequence[Tuple[str, F.Icerik]]) -> dict:
    V = [_dilimler(x) for _, x in xs]
    var = [i for i in range(len(DILIM)) if any(v[i] >= 0.05 for v in V)] or [0]
    a, b = var[0], var[-1] + 1
    return U.bars("Vadeye kalan süre", [n for _, n in DILIM][a:b], [{"name": k, "v": v[a:b], "color": i + 1} for i, ((k, _), v) in enumerate(zip(xs, V))], f="pc", horiz=True, note="Fonun net varlığının yüzdesi. Uzun vadeli tahvilin fiyatı faiz değişiminden daha çok etkilenir.")


def _tahvil(o: Ozet) -> List[Optional[dict]]:
    x = o.x
    ts = [k for k in x.rows if k.tur in ("tahvil", "menkul") and k.w > 0]
    kim = F.dagilim(ts, lambda k: "Konut kredisi ve öteki alacaklar" if k.tur == "menkul" else F.KIM.get(k.kim, "Öteki"))
    kur = [k.kim == "UST" for k in ts]
    rows = [{"n": U.cell(dil.Ham(k.ad)), "v": k.vade or None, "f": k.faiz if k.faiz else None, "p": k.fiyat or None, "w": k.w, "i": "Konut kredisi ve öteki alacaklar" if k.tur == "menkul" else F.KIM.get(k.kim, "Öteki"), "u": k.ulke or None} for k in ts[:SATIR]]
    not_ = _kaynak(o)[:2]
    if len(ts) > SATIR:
        not_ = [f"En büyük {tr.fmt(SATIR, 0)} tahvil yazıldı; kalan {tr.fmt(len(ts) - SATIR, 0)} tahvilin toplam payı %{y1(sum(k.w for k in ts[SATIR:]))}."] + not_
    t = U.table("Fonun içindeki tahviller", [U.col("n", "Tahvil", w="wide"), U.col("v", "Vade", "date"), U.col("f", "Kupon, %", "n2", nm=True), U.col("p", "Fiyat", "n2", tip="100 dolar nominalin rapor günündeki değeri", nm=True), U.col("w", "Ağırlık, %", "bar", dec=2), None if all(kur) else U.col("i", "Kim çıkardı", nm=True), U.col("u", "Ülke", nm=True)], rows, limit=25,
                note=" ".join(not_), id="ici")
    sag: List[Optional[dict]] = [_vadeler([("Ağırlık", x)]),
                                 U.bars("Kim çıkardı", [a for a, _ in kim], [{"name": "Ağırlık", "v": [w for _, w in kim], "color": 1}], f="pc", horiz=True) if len(kim) > 1 else None]
    b = o.tahvil
    if b and b.oyna and b.kapsam >= 50:
        sag.append(U.bars("Bütün faizler değişirse fonun değeri", [f"{'+' if d > 0 else '−'}{tr.fmt(abs(d), 1)} puan" for d in F.PUAN], [{"name": "Değer değişimi", "v": [b.oyna[d] for d in F.PUAN], "color": "sign"}], f="pct", horiz=True, sign=True,
                          note="Her tahvil yeni getiriyle baştan fiyatlandı; faizlerin her vadede aynı ölçüde değiştiği varsayılır. Arada alınan faiz hesaba katılmadı."))
    return [U.row(t, sag, w=(5, 3)), _bilesim(o) if o.hisse >= 5 else None]


# --- birden çok fon ------------------------------------------------------------------------------------------------------------
def _derece(p: float) -> str:
    """Örtüşmenin sözü: 80 ve üstü, 50 ve üstü, 20 ve üstü, altı"""
    return "Neredeyse aynı fon." if p >= 80 else "Paranın çoğu aynı yerde." if p >= 50 else "Bir bölümü aynı, çoğu farklı." if p >= 20 else "İçleri büyük ölçüde farklı."


ORT = "Her şirkette iki fondaki ağırlığın küçüğü alınıp toplanır. 80 ve üstü: neredeyse aynı fon; 50–80: paranın çoğu aynı yerde; 20–50: bir bölümü aynı; 20'nin altı: büyük ölçüde farklı"


def kiyas(c, syms: Sequence[str]) -> List[Optional[dict]]:
    """ETFS VOO QQQ: iki fon ne kadar aynı? Üç ve daha çok fonda tablo."""
    X: Dict[str, F.Icerik] = {}
    out: List[Optional[dict]] = []
    for s in syms:                                                 # hepsinin raporu birden istenir, sonra birlikte beklenir
        _al(s, 0.02)
    for i, s in enumerate(syms):
        x, bk = _al(s, 1.5 if i == 0 else 0.4)
        if x:
            X[s] = x
            if x.meta:
                c.meta(x.meta)
        elif bk:
            out += [b for b in bk if b not in out]
        else:
            out.append(U.note(f"{_kod(s)} içindekilerini okuyabildiğimiz bir kuruma bildirmiyor; kıyaslamaya katılamadı.", "warn"))
    if len(X) < 2:
        return out
    ks = list(X)
    Y = {s: F.bugun(X[s])[0] for s in ks}
    ek = [_yerine(X[s], s) for s in ks if X[s].yol]
    return (_ikili(c, ks[0], ks[1], X, Y) if len(ks) == 2 else _matris(c, ks, X, Y)) + [U.note(" ".join(ek)) if ek else None] + out


def _korel(a: str, b: str) -> Tuple[Optional[float], int]:
    """Son bir yılda günlük getirilerin korelasyonu"""
    (d, v), (e, w) = yurtdisi.closes(a), yurtdisi.closes(b)
    A, B = dict(zip(d, v)), dict(zip(e, w))
    g = [x for x in d if x in B][-253:]
    if len(g) < 60:
        return None, 0
    p, q = [A[j] / A[i] - 1 for i, j in zip(g, g[1:])], [B[j] / B[i] - 1 for i, j in zip(g, g[1:])]
    return stats.corr(p, q), len(p)


def _soz(A: str, B: str, p: float, tahvil: bool, r: Optional[float]) -> Tuple[str, List[str]]:
    """İki fonun örtüşme cümlesi: (başlık, cümleler). r: günlük getirilerin korelasyonu"""
    bas = f"{A} ile {B} arasında ortak bir kalem yok." if p < 0.05 else f"{A} ile {B} %{tr.fmt(p, 0 if p >= 1 else 1)} örtüşüyor."
    s = [_derece(p)] if p >= 0.05 else []
    if 1 <= p < 99.5:
        s.append(f"{A} satıp {B} alsan paranın %{tr.fmt(p, 0)} kadarı aynı tahvillerde kalır, %{tr.fmt(100 - p, 0)} kadarı yer değiştirir." if tahvil else f"{A} satıp {B} alsan paranın %{tr.fmt(p, 0)} kadarı aynı şirketlerde kalır, %{tr.fmt(100 - p, 0)} kadarı yer değiştirir.")
    if r is not None and p < 20 and r >= 0.6:
        s.append(f"Yine de çoğu gün birlikte oynuyorlar: günlük getirilerinin korelasyonu {tr.fmt(r, 2)}. Farklı kâğıtlar tek başına riski dağıtmaz.")
    elif r is not None and p < 20 and r < 0.3:
        s.append(f"Getirileri de ayrı oynuyor: günlük getirilerinin korelasyonu {tr.fmt(r, 2)}.")
    return bas, s


def _ikili(c, a: str, b: str, X: Dict[str, F.Icerik], Y: Dict[str, F.Icerik]) -> List[Optional[dict]]:
    A, B = _kod(a), _kod(b)
    c.title, c.sub = "İki fonun örtüşmesi", f"{A} ve {B}"
    r, n = _korel(a, b)
    kor = ("Getirilerin korelasyonu", r, "n2", f"son {n} seans", "str", "Günlük getiriler birlikte mi oynuyor: 1 hep aynı yönde, 0 ilgisiz. Ortak şirketi az iki fon da aynı piyasada birlikte oynayabilir", f"COMP {A} {B}") if r is not None else None
    if X[a].no and X[a].no == X[b].no or X[a].yol == X[b].yol == "endeks" and X[a].kod == X[b].kod:       # ikisi için de aynı rapora bakıldı: hesaplanacak örtüşme yok
        return [U.note(f"İçleri hemen hemen aynı: ikisini birden tutmak yeni bir şirket getirmez. Aralarındaki fark ücret, dağıtım biçimi ve işlem gördükleri borsadır. Getirilerini yan yana görmek için `COMP {A} {B}`.", title=f"{A} ile {B} aynı endeksi izliyor." if "yakin" not in (X[a].yol, X[b].yol) else f"{A} ile {B} çok yakın iki endeksi izliyor."),
                U.tiles([kor]) if kor else None, _sektorler([(A, Y[a])])]
    q = F.ortusme(Y[a], Y[b])
    p = q.pay
    ta, tb = F.tahvil(X[a]), F.tahvil(X[b])
    tah = bool(ta and tb and ta.pay >= 50 and tb.pay >= 50)
    bas, s = _soz(A, B, p, tah, r)
    if not tah:
        fark = sorted(((z, x - y) for z, x, y in q.ortak), key=lambda t: -abs(t[1]))
        en = max(fark[:1] + [(z, z.w) for z in q.a[:1]] + [(z, -z.w) for z in q.b[:1]], key=lambda t: abs(t[1]), default=None)
        if en and 1 <= p < 99:
            ad, d = dil.Ham(_kisa(en[0].ad)), y1(abs(en[1]))
            s.append(f"En büyük fark {ad}: {A} fonunda {d} puan daha ağır." if en[1] > 0 else f"En büyük fark {ad}: {B} fonunda {d} puan daha ağır.")
    elif ta and tb and ta.art is not None and tb.art is not None and min(ta.kapsam, tb.kapsam) >= 50:
        s.append(f"Faizler 1 puan artarsa {A} yaklaşık %{y1(-ta.art)}, {B} %{y1(-tb.art)} değer kaybeder.")
    oa, ob = sum(x for _, x, _ in q.ortak), sum(y for _, _, y in q.ortak)
    out: List[Optional[dict]] = [U.note(" ".join(s), title=bas),
                                 U.tiles([("Örtüşme", p, "pc", f"{len(q.ortak)} ortak kalem" if tah else f"{len(q.ortak)} ortak şirket", "str", ORT), (f"Ortakların {A} içindeki payı", oa, "pc", f"yalnız {A}: {tr.fmt(len(q.a), 0)} kalem", "str", "İki fonda da bulunanların toplam ağırlığı. Örtüşmeden büyük olması, aynı şirketleri başka ağırlıkla tuttuklarını gösterir"),
                                          (f"Ortakların {B} içindeki payı", ob, "pc", f"yalnız {B}: {tr.fmt(len(q.b), 0)} kalem", "str", "İki fonda da bulunanların toplam ağırlığı"), kor])]
    sat = lambda z, x, y: {"n": U.cell(dil.Ham(z.ad)), "k": U.link(_kod(z.sym), z.sym) if z.sym else None, "a": yuv(x), "b": yuv(y), "m": yuv(min(x, y)), "f": yuv(x - y), "s": z.sektor or None, "_cmd": f"{z.sym} DES" if z.sym else None}
    ad_, kod, ca, cb = U.col("n", "Tahvil" if tah else "Şirket", w="wide"), None if tah else U.col("k", "Kod", "sym", nm=True), U.col("a", f"{A}, %", "n2"), U.col("b", f"{B}, %", "n2")
    hep = [sat(z, x, y) for z, x, y in q.ortak] + [sat(z, z.w, 0.0) for z in q.a] + [sat(z, 0.0, z.w) for z in q.b]
    yan = _vadeler([(A, X[a]), (B, X[b])]) if tah else _sektorler([(A, Y[a]), (B, Y[b])])
    out.append(yan if not q.ortak else U.row(U.table("İkisinde de olanlar", [ad_, kod, ca, cb, U.col("m", "Ortak pay, %", "bar", dec=2, tip="İki ağırlığın küçüğü; toplamı örtüşmeyi verir"), None if tah else U.col("s", "Sektör", nm=True)], [sat(z, x, y) for z, x, y in q.ortak[:SATIR]], limit=20, note=_gunler(X, (a, b))), yan, w=(5, 3)))
    if p < 99:
        xa, xb = sorted((h for h in hep if h["f"] > 0.005), key=lambda h: -h["f"])[:200], sorted((h for h in hep if h["f"] < -0.005), key=lambda h: h["f"])[:200]
        out.append(U.row(*(U.table(f"{k} fonunda daha ağır olanlar", [ad_, ca, cb, U.col("f", "Fark, puan", "n2", nt=True)], [dict(h, f=abs(h["f"])) for h in t], limit=10, search=False) for k, t in ((A, xa), (B, xb)) if t)))
    u = "SCHD" if "SCHD" not in (A, B) else "VT"
    out.append(U.note(f"Getirilerini yan yana görmek için `COMP {A} {B}`. Üçüncü bir fon eklemek için: `ETFS {A} {B} {u}`."))
    return out


def _gunler(X: Dict[str, F.Icerik], ks: Sequence[str]) -> str:
    gun = " · ".join(f"{_kod(s)} {tr.day(X[s].gun)}" for s in ks)
    return " ".join(("Ağırlıklar bugünkü tahmindir; fonların SEC'e verdiği son raporlar fiyatlarla bugüne taşındı.", f"Raporların günü: {gun}."))


def _sektorler(xs: Sequence[Tuple[str, F.Icerik]]) -> Optional[dict]:
    g: List[Dict[str, float]] = []
    for _, x in xs:
        H = [k for k in x.rows if k.tur == "hisse" and k.w > 0]
        t = sum(k.w for k in H) or 1
        g.append({a: w / t * 100 for a, w in F.dagilim(H, lambda k: k.sektor) if a})
    adlar = sorted({a for q in g for a in q}, key=lambda a: -max(q.get(a, 0.0) for q in g))
    return U.bars("Sektörler", adlar, [{"name": k, "v": [q.get(a, 0.0) for a in adlar], "color": i + 1} for i, ((k, _), q) in enumerate(zip(xs, g))], f="pc", horiz=True, note="Hisselere ayrılan paranın yüzdesi.") if adlar else None


def _tablo(xs: Sequence[F.Icerik]) -> List[List[Optional[float]]]:
    """Fonların ikişer ikişer örtüşmesi; köşegen boş"""
    M: List[List[Optional[float]]] = [[None] * len(xs) for _ in xs]
    for i, x in enumerate(xs):
        for j in range(i):
            M[i][j] = M[j][i] = F.ortusme(x, xs[j]).pay
    return M


def _matris(c, ks: Sequence[str], X: Dict[str, F.Icerik], Y: Dict[str, F.Icerik]) -> List[Optional[dict]]:
    n = len(ks)
    K = [_kod(s) for s in ks]
    M = _tablo([Y[s] for s in ks])
    c.title, c.sub = "Fonların örtüşmesi", ", ".join(K)
    ij = sorted(((M[i][j] or 0.0, i, j) for i in range(n) for j in range(i)), reverse=True)
    (hi, a, b), (lo, d, e) = ij[0], ij[-1]
    s = f"En çok benzeyen ikisi {K[b]} ile {K[a]}: %{tr.fmt(hi, 0)} örtüşüyor. En az benzeyen ikisi {K[e]} ile {K[d]}: %{tr.fmt(lo, 0)}."
    return [U.note(s, title=_derece(hi)), U.heat("Örtüşme, %", K, K, M, "n0", lo=0, hi=100, scale="seq", cmd="ETFS {r} {c}", note=" ".join((ORT + ".", "Kutuya tıklayınca iki fonun ortak şirketleri açılır.", _gunler(X, ks)))), _sektorler([(_kod(s), Y[s]) for s in ks]) if n <= 4 else None]


# --- hissenin fonları -------------------------------------------------------------------------------------------------------------
def adaylar(r: dict) -> List[str]:
    """Şirketi tutması en olası, en bilinen fonlar: ülkesinin ve sektörünün fonu ile geniş endeksler."""
    k = F._kayitlar([r["sym"]]).get(r["sym"])
    if not k:
        return []
    P = [p for p in etf.picks().values() if p.m == "US"]
    ulk = next((p.sym for p in P if p.s == "ulke" and p.a == k.ulke), "")
    sek = next((p.sym for p in P if p.s == "sektor" and p.a == k.sektor), "")
    xs = ["US:VOO", "US:QQQ", sek, "US:VTV", "US:VUG", "US:SCHD"] if k.ulke == "ABD" else [ulk, "US:VEA", "US:VWO", "US:VXUS"]
    L = F.liste(1.0)
    return [s for s in dict.fromkeys(xs) if s and inst.get(s) and _kod(s).replace(".", "-") in L]


def _getir(syms: Sequence[str]) -> bool:
    """Fonların raporlarını sırayla ister; biri gelmezse ötekiler sürer."""
    n = 0
    for s in syms:
        try:
            n += F.raporu(s, 60.0) is not None
        except FetchError:
            pass
    return n > 0


def tersi(c) -> List[Optional[dict]]:
    """AAPL ETFS: şirketi hangi fonlar tutuyor? Yalnız içi burada açılmış fonlara bakılır."""
    r = c.r
    ad = dil.Ham(_kisa(r["name"]))
    c.title, c.sub = "Hangi fonların içinde", r["name"]
    out: List[Optional[dict]] = []
    try:
        var = set(F.acilmis().values())
        eksik = [s for s in adaylar(r) if s not in var]
    except FetchError as e:
        return [U.note(YOLDA)] if isinstance(e, Slow) else kapi(e, "Fonların içindekiler")
    if eksik:
        req.run("fonici:" + ",".join(eksik), lambda: _getir(eksik), wait=0, again=900)
        out.append(U.note("Şimdi en bilinen fonların raporları alınıyor: " + ", ".join(_kod(s) for s in eksik) + ". Geldikçe liste dolar."))
    xs, n = F.tersi(r["sym"])
    if xs:
        a = xs[0]
        s = f"En ağır olduğu fon {_kod(a.sym)}: payı %{y1(a.w)}, {tr.fmt(a.n, 0)} şirket içinde {a.sira}. sırada."
        out.insert(0, U.note(" ".join((s, f"Bu fona koyulan her 100 doların {y1(a.w)} doları {ad} hissesine gider.")), title=f"{ad}, içine baktığımız {n} fonun {len(xs)} tanesinde var."))
    elif n and not eksik:
        out.insert(0, U.note(f"{ad}, içine baktığımız {n} fonun hiçbirinde yok."))
    if xs:
        out.append(U.table("Bu şirketi tutan fonlar", [U.col("k", "Fon", "sym"), U.col("n", "Ad", w="wide"), U.col("w", "Bugün, %", "bar", dec=2, tip=TAHMIN), U.col("r", "Raporda, %", "n2"), U.col("s", "Sırası", tip="Fonun şirketleri arasında kaçıncı büyük"), U.col("g", "Raporun günü", "date", nm=True)],
                           [{"k": U.cell(_kod(x.sym), cmd=f"{x.sym} ETFS"), "n": x.ad, "w": x.w, "r": x.rapor, "s": U.cell(x.sira, t=f"{x.sira} / {tr.fmt(x.n, 0)}"), "g": x.gun, "_cmd": f"{x.sym} ETFS"} for x in xs], limit=40, search=False,
                           note=f"Tam liste değildir: yalnız burada içi açılmış {n} fona bakıldı. Bir fonun sayfasını açtıkça (örnek `ETFS VT`) o da buraya katılır."))
    return out


# --- portföyün içi -----------------------------------------------------------------------------------------------------------------
NEDEN = {"yolda": "raporu alınıyor; gelince ekran kendiliğinden tazelenir", "hata": "raporu şu an alınamadı", "kaldirac": "kaldıraçlı: hedefini türev sözleşmeyle kurar, tuttuğu hisseler gerçek payını göstermez",
         "yok": "içindekileri okuyabildiğimiz bir kuruma bildirmiyor", "yerli": "KAP'taki aylık portföy raporu daha okunmadı"}


def _en(a: F.Pay, acik: bool) -> str:
    """Portföyün en büyük şirketi: doğrudan ve fonlardan gelen payı"""
    ad = dil.Ham(_kisa(a.ad))
    if a.oz >= 0.05 and a.fon >= 0.05:
        return f"En büyüğü {ad}: doğrudan %{y1(a.oz)}, fonlarının içinden %{y1(a.fon)} daha; toplam %{y1(a.w)}."
    if a.fon >= 0.05:
        return f"En büyüğü {ad}: doğrudan almadın ama fonlarının içinden %{y1(a.fon)} sahipsin."
    return f"En büyüğü {ad}, payı %{y1(a.oz)}; fonlarının içinde yok." if acik else f"En büyüğü {ad}, payı %{y1(a.oz)}."


def portfoy(c, pid: int, b, t: dict, env, u: str) -> List[Optional[dict]]:
    """PORT'un “Fonların içi” sekmesi: fonlar açılınca elde gerçekte hangi şirketler, ülkeler, sektörler var"""
    toplam = t["v"][-1] if t["v"] else 0.0
    if toplam <= 0:
        return [U.note("Portföyün değeri sıfır ya da eksi; paylar hesaplanamıyor.")]
    p = F.portfoy(pf.holdings(pid, u))
    for _, x in p.acik:
        if x.meta:
            c.meta(x.meta)
    if not p.sirket:
        return [U.note("Portföyünde hisse ya da içi açılabilen bir fon yok; bu sekme doğrudan ve fonların içinden sahip olduğun şirketleri toplar.")] + _kapali(p)
    ws = [s.w for s in p.sirket if s.w > 0]
    n, h, top, fon, f = len(ws), F.yari(ws), sum(ws), sum(s.fon for s in p.sirket), len(p.acik)
    s = [_en(p.sirket[0], f > 0)]
    iki = next((x for x in p.sirket[1:] if x.oz >= 0.5 and x.fon >= 0.5), None)
    if iki:
        s.append(f"{dil.Ham(_kisa(iki.ad))} için de aynı: doğrudan %{y1(iki.oz)}, fonlardan %{y1(iki.fon)}; toplam %{y1(iki.w)}.")
    if n > 20:
        s.append(f"İlk 10 şirket, şirketlere ayırdığın paranın %{y1(sum(ws[:10]) / top * 100)} kadarı.")
    kac = tr.fmt(n, 0)
    bas = f"{f} fonun ve hisselerinin arkasında {kac} şirket var; paranın yarısı {h} şirkette." if f and any(x.oz > 0 for x in p.sirket) else f"{f} fonunun arkasında {kac} şirket var; paranın yarısı {h} şirkette." if f else f"Portföyünde {kac} şirket var; paranın yarısı {h} şirkette."
    out: List[Optional[dict]] = [U.note(" ".join(s), title=bas), U.tiles([
        ("Şirket sayısı", n, "int", f"yarısı {h} şirkette", "str", "Doğrudan aldıkların ve fonlarının içindekiler bir arada. Alttaki: şirketlere ayrılan paranın yarısını tutan en az sayıda şirket"),
        ("İlk 10 şirket", sum(ws[:10]), "pc", "portföyün bütününde", "str", "En büyük 10 şirketin doğrudan ve fonlardan gelen payı, portföyün bütününe göre"),
        ("Fonların içinden gelen", fon, "pc", f"doğrudan %{y1(top - fon)}", "str", "Portföyün fonlar üzerinden şirketlere giden bölümü. Kalanı doğrudan aldığın hisseler, tahvil, altın, nakit ve içi açılamayan fonlar") if f else None,
        ("İçi açılan fon", f"{f} / {f + len(p.kapali)}", "str", "ötekiler aşağıda" if p.kapali else None, "str") if f + len(p.kapali) else None])]
    para = pf.UNITS.get(u, u)
    yol = lambda x: U.cell(", ".join(k for k, w in x.yol[:3] if w >= 0.005) or None, " · ".join(f"{k} %{tr.fmt(w, 2)}" for k, w in x.yol[:6] if w >= 0.005))
    rows = [{"n": U.cell(dil.Ham(x.ad)), "k": U.link(_kod(x.sym), x.sym) if x.sym else None, "w": yuv(x.w), "o": yuv(x.oz) or None, "f": yuv(x.fon) or None, "y": yol(x), "t": round(x.w * toplam / 100, 2), "s": x.sektor or None, "u": x.ulke or None, "_cmd": f"{x.sym} DES" if x.sym else None} for x in p.sirket[:SATIR] if x.w > 0]
    not_ = ["Paylar portföyün bütününe göredir."]
    if f:
        not_.append("Fonların içi, açıkladıkları son raporun bugünkü fiyatlara taşınmış hâlidir; arada yaptıkları alım satım bilinmez.")
    if n > SATIR:
        not_.append(f"En büyük {SATIR} şirket yazıldı.")
    tab = U.table("Gerçekte sahip olduğun şirketler" if f else "Sahip olduğun şirketler", [U.col("n", "Şirket", w="wide"), U.col("k", "Kod", "sym", nm=True), U.col("w", "Toplam, %", "bar", dec=2), U.col("o", "Doğrudan, %", "n2") if f else None, U.col("f", "Fonlardan, %", "n2") if f else None, U.col("y", "Hangi fondan", nm=True, tip="En çok pay getiren üç fon; üzerine gelince payları yazar") if f else None,
                                                  U.col("t", f"Tutar, {para}", "big", nm=True), U.col("s", "Sektör", nm=True), U.col("u", "Ülke", nm=True)], rows, limit=25, search=n > 25, note=" ".join(not_), id="ici")
    out.append(U.row(tab, _paylar(p), w=(5, 3)))
    return out + _aralarinda(p) + _kapali(p)


def ozet(hs: Sequence[dict]) -> Optional[Dict[str, str]]:
    """Portföyün özetine konacak tek cümle (s) ve açacağı komut (cmd); en büyük şirket hem doğrudan hem fonlardan gelmiyorsa None. Yalnız eldekine bakar."""
    p = F.portfoy(hs, 0.02)
    a = next((x for x in p.sirket[:5] if x.oz >= 0.5 and x.fon >= 0.5), None)
    return {"s": f"{dil.Ham(_kisa(a.ad))}: doğrudan %{y1(a.oz)}, fonlarının içinden %{y1(a.fon)} daha; toplam %{y1(a.w)}.", "cmd": " ".join(("PORT", "v=i"))} if a else None


def _paylar(p: F.Portfoy) -> List[Optional[dict]]:
    """Sektör ve ülke, fonlar açılmış hâliyle; şirket payı olmayan bölüm ayrıca"""
    def grup(alan: str, n: int) -> List[Tuple[str, float]]:
        g: Dict[str, float] = {}
        for x in p.sirket:
            a = getattr(x, alan) or "Bilinmiyor"
            g[a] = g.get(a, 0.0) + x.w
        q = sorted(((a, w) for a, w in g.items() if w >= 0.005), key=lambda t: -t[1])
        return q[:n] + ([(f"Öteki {len(q) - n}", sum(w for _, w in q[n:]))] if len(q) > n else [])
    cub = lambda ad, q, **kw: U.bars(ad, [a for a, _ in q], [{"name": "Pay", "v": [w for _, w in q], "color": 1}], f="pc", horiz=True, **kw)
    return [cub("Sektörler", grup("sektor", 12), note="Fonlar açılmış hâliyle, portföyün bütününün yüzdesi."), cub("Ülkeler", grup("ulke", 8), note="Şirketin yönetildiği ülke."),
            cub("Şirket payı olmayan bölüm", p.oteki[:8]) if sum(abs(w) for _, w in p.oteki) >= 0.5 else None]


def _aralarinda(p: F.Portfoy) -> List[Optional[dict]]:
    """Portföydeki fonların birbirleriyle örtüşmesi"""
    xs = sorted(p.acik, key=lambda t: -(t[0].get("w") or 0))[:10]
    if len(xs) < 2:
        return []
    K, n = [q["code"] for q, _ in xs], len(xs)
    M = _tablo([x for _, x in xs])
    hi, i, j = max((M[i][j] or 0.0, i, j) for i in range(n) for j in range(i))
    s = f"En çok örtüşen iki fonun {K[j]} ile {K[i]}: içleri %{tr.fmt(hi, 0)} aynı." if hi >= 1 else "Fonlarının ortak bir kalemi yok denecek kadar az."
    ad = [{"v": q["code"], "n": q["name"]} for q, _ in xs]
    ac = dict(cmd="ETFS {r} {c}") if all(q["kind"] in ("US", "INT") for q, _ in xs) else {}
    return [U.heat("Fonların birbiriyle örtüşmesi, %", ad, ad, M, "n0", lo=0, hi=100, scale="seq", note=" ".join((s, ORT + ".")), **ac)]


def _kapali(p: F.Portfoy) -> List[Optional[dict]]:
    if not p.kapali:
        return []
    return [U.table("İçi açılamayan fonlar", [U.col("k", "Fon", "sym"), U.col("n", "Ad", w="wide"), U.col("w", "Pay, %", "n2"), U.col("s", "Neden", w="wide")], [{"k": U.link(q["code"], q["sym"]), "n": q["name"], "w": q.get("w"), "s": NEDEN[s]} for q, s in p.kapali], nosort=True, search=False)]

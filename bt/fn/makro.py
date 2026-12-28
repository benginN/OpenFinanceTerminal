"""Makro ekranlar: MAC ECO ECST ECFC"""
from __future__ import annotations

import datetime as dt
import math
import re
import time
from typing import Dict, List, Optional, Sequence

from ..core import cache, cal, saat as S, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, ev, faizyol, inst, makro as M, opt, series, stats, ulke as K
from ..sources import news
from . import fn
from . import ui as U
from ._ortak import ago, detail, med

CEYREK = ("I", "II", "III", "IV")


# --- ortak parçalar ------------------------------------------------------------------------------------------
def donem(d: Optional[int], f: str, uzun: bool = False) -> str:
    """Gözlemin dönemi: Kas 2026 · 2026 III. çeyrek · 18.12.2026 · 2026"""
    if not d:
        return "–"
    if f == "A":
        return tr.month(d // 100, not uzun)
    if f == "C":
        return f"{d // 10000} {CEYREK[(d // 100 % 100 - 1) // 3]}. çeyrek"
    return str(d // 10000) if f == "Y" else f"{d % 100:02d}.{d // 100 % 100:02d}.{d // 10000}"


def kisa_donem(d: int, f: str) -> str:
    """Kutunun alt yazısındaki dönem: Kas · III. çeyrek · 18 Ara. Bu yıldan değilse yılı da yazılır."""
    y = d // 10000 != cal.date().year
    if f == "A":
        return tr.month(d // 100, True) if y else tr.AY[d // 100 % 100 - 1]
    if f == "C":
        return f"{CEYREK[(d // 100 % 100 - 1) // 3]}. çeyrek" + (f" {d // 10000}" if y else "")
    return str(d // 10000) if f == "Y" else tr.day(d, y)


def ileri(n: int) -> int:
    return tr.ymd(cal.date() + dt.timedelta(days=n))


def hucre(v: Optional[float], u: str, n: str = "", c: str = "") -> object:
    """Sayı hücresi; biçimi birimden gelir, CSV'ye sayı olarak iner."""
    if v is None:
        return None
    k, _, f = M.birim(u, abs(v) >= 1e5)
    return dict({"v": v * k, "f": f}, **({"n": n} if n else {}), **({"c": c} if c else {}))


def fark(v: Optional[float], o: Optional[float], u: str, akim: bool = False) -> Optional[str]:
    """Değişim: oranda puan, artı değerli düzeyde yüzde, işaret değiştiren akımda tutar farkı. Renksizdir; iyi ya da kötü yorumu yapılmaz."""
    if v is None or o is None:
        return None
    if u in ("%", "puan"):
        return M.yaz(v - o, "puan", True)
    if v > 0 and o > 0 and not akim:
        return tr.pct((v / o - 1) * 100, 1, True)
    return M.yaz(v - o, u, True)


def cizgi(k: str, ad: str = "", t: str = "d", renk: object = 0, start: int = 0, n: int = 1000, **kw) -> Optional[dict]:
    """Seriyi grafik çizgisine çevirir; tutarlar tam birime (dolar, TL) taşınır. Veri yoksa None."""
    s = M.bilgi(k)
    d, v = M.veri(k)
    if not d:
        return None
    u = s["unit"]
    if t != "d":
        d, v, u, _ = M.donustur(d, v, t, s["freq"], u, series.cpi_daily() if t == "r" else None)
    if start:
        i = next((j for j, x in enumerate(d) if x >= start), len(d))
        d, v = d[i:], v[i:]
    if kw.get("kind") == "hist":                             # çubuk seyreltilmez, eskisi atılır
        d, v = d[-500:], v[-500:]
    c = M.birim(u)[0]
    d, v = U.thin(d, [x * c for x in v] if c != 1 else v, n)
    return U.series(ad or s["name"], d, v, slack={"C": 120, "A": 45, "H": 12, "Y": 400}.get(s["freq"], 6), **dict({"color": renk} if renk else {}, **kw))


def grafik(baslik: str, xs: Sequence[Optional[dict]], f: str = "pc", **kw) -> Optional[dict]:
    """Boş serileri atar; hiç seri kalmazsa grafiği çizmez."""
    xs = [x for x in xs if x and x["d"]]
    if not xs:
        return None
    if f == "pc":
        kw.setdefault("dec", 2)
    return U.line(baslik, xs, f=f, **dict({"range": 1827, "h": 230, "xf": "ym"}, **kw))


def cift(*bs, w=None) -> Optional[dict]:
    """Yan yana bloklar; biri boşsa öteki tek başına, ikisi de boşsa hiç."""
    xs = [b for b in bs if b]
    return None if not xs else xs[0] if len(xs) == 1 else U.row(*xs, w=w if w and len(w) == len(xs) else None)


def olcum(k: str) -> Optional[dict]:
    """Göstergenin künyesi, özeti ve mini çizgisi."""
    d, v = M.veri(k)
    if not d:
        return None
    s = M.bilgi(k)
    o = M.ozet(d, v, s["freq"], s["unit"])
    n = {"H": 52, "A": 36, "C": 20, "Y": 20}.get(s["freq"], 120)
    return dict(o, k=k, s=s, spark=U.thin(d[-n:], v[-n:], 60)[1])


def satir(k: str, grp: str = "", ad: str = "") -> Optional[dict]:
    o = olcum(k)
    if not o:
        return None
    s, u = o["s"], o["s"]["unit"]
    bu = "%" if o["taban"] == "y" else u
    kisa = f"Seri {donem(o['bas'], 'A', True)} ayında başlıyor" if o["bas"] > M._geri(o["d"], 5) + 100 else "Son 5 yıl"
    tip = f"{kisa}: en düşük {M.yaz(o['min5'], bu)}, en yüksek {M.yaz(o['max5'], bu)}" + (" (yıllık değişim)" if o["taban"] == "y" else "") + ("" if o["yuzde"] is not None else ". Sıralama için geçmişi kısa")
    eski, br = _eski(o["d"], s["freq"]), M.birim(u, abs(o["v"]) >= 1e5)[1]
    ara = o["prev_d"] is None or M.donem_once([o["prev_d"], o["d"]], 1, s["freq"]) == 0
    return {"grp": grp or s["grp"], "ad": U.cell(ad or s["name"], s.get("note") or "", cmd=f"MAC {k}"), "donem": U.cell(donem(o["d"], s["freq"]), "Seri uzun süredir güncellenmedi" if eski else "", "warn" if eski else ""), "br": {"USD": "dolar"}.get(br, br), "v": hucre(o["v"], u), "p": hucre(o["prev"], u, "" if ara else donem(o["prev_d"], s["freq"]) + " değeri; arada değer yok"), "ch": fark(o["v"], o["prev"], u, o["akim"]), "y": hucre(o["y"], u),
            "yz": U.cell(o["yuzde"], tip), "s": o["spark"], "_cmd": f"MAC {k}", "_o": o}


ESIK = {"G": 12, "I": 12, "H": 25, "A": 130, "C": 260, "Y": 800}


def _eski(d: int, f: str) -> bool:
    return (cal.date() - tr.to_date(d)).days > ESIK.get(f, 130)


def gosterge_tablosu(baslik: str, ks: Sequence, grup: bool = True, **kw) -> Optional[dict]:
    """ks: kod ya da (grup, kod)."""
    rs = [r for r in (satir(*(reversed(k) if isinstance(k, tuple) else (k,))) for k in ks) if r]
    if not rs:
        return None
    for r in rs:
        r.pop("_o")
    return U.table(baslik, [U.col("ad", "Gösterge", w="wide"), U.col("donem", "Dönem"), U.col("br", "Birim", nm=True), U.col("v", "Son", "n2", dec=2), U.col("p", "Önceki", "n2", dec=2), U.col("ch", "Değişim", al="r", tip="Önceki döneme göre; oranlarda puan, tutar ve endekslerde yüzde"), U.col("y", "Geçen yıl", "n2", dec=2),
                             U.col("yz", "5 yıldaki yeri", "bar", dec=0, tip="Son değerin beş yıllık dağılımdaki sırası: 0 en düşük, 100 en yüksek. Hep büyüyen tutar ve endekslerde yıllık değişimin sırasıdır."), U.col("s", "Eğilim", "spark")], rs, nosort=True, search=False, **dict({"group": "grp"} if grup else {}, **kw))


def kutu(k: str, ad: str, alt: str = "", tip: str = "") -> Optional[tuple]:
    """Başlıktaki sayı: son değer; altında dönemi, sonra önceki değere göre değişim ya da verilen yazı."""
    o = olcum(k)
    if not o:
        return None
    u = o["s"]["unit"]
    alt = alt or (fark(o["v"], o["prev"], u, o["akim"]) if o["prev"] is not None else None)
    return ad, M.yaz(o["v"], u), "str", " · ".join(x for x in (kisa_donem(o["d"], o["s"]["freq"]), alt) if x), "str", " · ".join(x for x in (donem(o["d"], o["s"]["freq"], True), tip or o["s"].get("note")) if x), f"MAC {k}"


def kaynak(c, ad: str, d: Optional[int], f: str) -> None:
    """Kaynak satırı. Aylık ve daha seyrek seride gün değil dönem yazılır: 1 Aralık değil, Aralık 2026."""
    c.src(ad, d if f in "IGH" else None, note="" if f in "IGH" or not d else donem(d, f))


def son(k: str) -> Optional[float]:
    v = M.veri(k)[1]
    return v[-1] if v else None


# --- MAC ----------------------------------------------------------------------------------------------------------
BOLUM = [("ozet", "Özet"), ("enf", "Enflasyon"), ("faiz", "Faiz"), ("rezerv", "Rezerv"), ("dis", "Dış denge"), ("buyume", "Büyüme"), ("kredi", "Kredi ve konut"), ("butce", "Bütçe"), ("dunya", "ABD ve Avrupa")]
SOZCUK = {"enflasyon": "enf", "fiyatlar": "enf", "faizler": "faiz", "para politikasi": "faiz", "rezervler": "rezerv", "yabanci": "rezerv", "dis": "dis", "dis ticaret": "dis", "cari denge": "dis", "odemeler dengesi": "dis", "isgucu": "buyume", "guven": "buyume",
          "kredi": "kredi", "krediler": "kredi", "bankacilik": "kredi", "butce": "butce", "abd": "dunya", "avrupa": "dunya", "dunya": "dunya"}
TABLO = {
    "enf": [("Fiyatlar", k) for k in ("TUFE.Y", "TUFE.M", "TUFEB.Y", "TUFEC.Y", "TUFEC.M", "GIDA.Y", "HIZMET.Y", "KIRA.Y", "UFE.Y", "UFE.M")] + [("Beklenti", k) for k in ("BEKAY", "BEKYS", "BEK12", "BEKGY", "BEK24", "BEK5Y", "BEK12R", "BEK12H")],
    "faiz": [("Para politikası", k) for k in ("POLITIKA", "FONMAL", "TLREF", "AOFM", "REEL.POL", "REEL.EX", "BEKFAIZ12")] + [("Mevduat, yıllık bileşik", k) for k in ("MEVDUAT", "MEVDUAT1A", "MEVDUAT3A", "MEVDUAT6A", "MEVDUAT12A", "MEVDUATUSD")] + [("Kredi, yıllık bileşik", k) for k in ("KRTICARI", "KRIHTIYAC", "KRTASIT", "KRKONUT")],
    "rezerv": [("Rezerv", k) for k in ("REZBRUT", "REZALTIN", "REZDOVIZ", "REZNET", "REZSH", "SWAPAL", "SWAPSAT")] + [("Likidite", k) for k in ("FONNET", "APIFON.N")] + [("Yabancı yatırımcı", k) for k in ("YAB.HISSE", "YAB.HISSE.N", "YAB.DIBS", "YAB.DIBS.N")],
    "dis": [("Ödemeler dengesi", k) for k in ("CARI", "CARI12", "CARIGSYH", "CARICEK", "CARICEK12", "MALDENGE", "ENERJINET", "ALTINNET", "NHN")] + [("Dış ticaret ve turizm", k) for k in ("IHRACAT", "ITHALAT", "DISTIC", "DISTIC12", "TURIZM")] + [("Dış borç ve kur", k) for k in ("KVBORC", "RDK")],
    "buyume": [("Büyüme", k) for k in ("GSYH.Y", "SANAYI.Y", "SANAYI.M", "PERAKENDE.Y", "PERAKENDE.M", "KKO", "ONCU")] + [("İşgücü", k) for k in ("ISSIZLIK", "ISTIHDAM")] + [("Güven", k) for k in ("RKGE", "TGE", "EGE")] + [("Beklenti", k) for k in ("BEKBUY", "BEKBUYGY")],
    "kredi": [("Kredi", k) for k in ("KREDI", "KREDI.Y", "KREDI13", "KREDI.T", "TAKIPORAN", "KART")] + [("Mevduat ve para", k) for k in ("MEVTL", "MEVYP", "MEVYPG", "PARITESIZ", "MEVTLPAY", "M2", "M2.Y")] + [("Konut", k) for k in ("KONUT.Y", "KONUTIST.Y", "KONUTR", "KIRAYENI.Y", "KONUTSATIS", "KONUTKRSAT", "KRKONUT")],
    "butce": [("Merkezi bütçe", k) for k in ("BUTCE", "BUTCEFD", "BUTCE12", "BUTCER", "BUTCEGSYH", "BUTCEFDGSYH", "ICBORC")],
    "dunya": [("ABD: fiyatlar", k) for k in ("USCPI.Y", "USCORE.Y", "USPCE.Y", "USBE10")] + [("ABD: faiz ve finansal koşullar", k) for k in ("FEDFUNDS", "SOFR", "US10Y2Y", "US10Y3M", "HYSPREAD", "IGSPREAD", "EMSPREAD", "NFCI", "USBS")] + [("ABD: faaliyet", k) for k in ("USGDP.Y", "USUNEMP", "USNFP", "USCLAIMS", "USSENT", "USM2")] + [("Avro Bölgesi", k) for k in ("EZCPI.Y", "ECBRATE")],
}
TABLO["ozet"] = [("Enflasyon", k) for k in ("TUFE.Y", "TUFE.M", "TUFEC.Y", "GIDA.Y", "HIZMET.Y", "KIRA.Y", "UFE.Y")] + [("Beklenti", k) for k in ("BEKYS", "BEK12", "BEK12R", "BEK12H", "BEKFAIZ12", "BEKKUR12")] + [("Faiz", k) for k in ("POLITIKA", "TLREF", "REEL.POL", "REEL.EX", "MEVDUAT", "KRTICARI", "KRKONUT")] + \
    [("Rezerv ve yabancı", k) for k in ("REZBRUT", "REZNET", "REZSH", "YAB.HISSE.N", "YAB.DIBS.N")] + [("Dış denge", k) for k in ("CARI", "CARI12", "CARICEK12", "DISTIC", "IHRACAT", "ITHALAT", "TURIZM", "KVBORC", "RDK")] + [("Büyüme ve işgücü", k) for k in ("GSYH.Y", "SANAYI.Y", "PERAKENDE.Y", "KKO", "ISSIZLIK")] + \
    [("Güven", k) for k in ("RKGE", "TGE", "EGE")] + [("Kredi ve para", k) for k in ("KREDI.Y", "KREDI.T", "M2.Y", "MEVTLPAY")] + [("Konut", k) for k in ("KONUT.Y", "KONUTR", "KIRAYENI.Y", "KONUTSATIS")] + [("Bütçe", k) for k in ("BUTCE", "BUTCE12", "BUTCEGSYH")]


@fn("MAC", "Türkiye makro", "Makro", opt=("MAC",), alias=("MAKRO", "EKONOMI"), topics=("snap", "eod"), refresh=300, ex="MAC TUFE.Y",
    desc="Enflasyon, faiz, rezerv, dış denge, büyüme, kredi ve bütçe; her göstergenin geçmişe göre yeri. Kod yazınca o serinin ayrıntısı")
def mac(c):
    ham = (c.p.get("a") or c.p.get("s") or "").strip()
    if ham != tr.upper(ham) or tr.fold(ham) == "enflasyon":      # “MAC kredi” bölümü, büyük harfle “MAC KREDI” seriyi açar
        if tr.fold(ham) in ("beklenti", "beklentiler", "tahminler"):
            c.r, c.rest, c.args = None, None, []
            return ecfc(c)
        if tr.fold(ham) in SOZCUK:
            c.r, c.rest, c.args = None, None, []
            c.p.setdefault("b", SOZCUK[tr.fold(ham)])
    if c.r:
        return seri(c, c.code)
    b = c.opt("b", "Bölüm", BOLUM, "ozet")
    ws = list(c.args)
    us = K.ayikla(ws)
    if c.args and not (us == ["TUR"] and not ws):
        try:
            x, yok = M.coz(" ".join(c.args)), None
            if x["kod"].startswith(("WB.", "IMF.")):
                return seri(c, x["kod"])
            if x["cmd"].startswith("MAC "):
                return seri(c, x["cmd"][4:])
            yok = UserError(f"{x['ad']} bir makro seri değil", hint=f"Fiyat grafiği: {x['kod'].split(':')[-1]} GP · Makro serilerle birlikte çizmek için: SERI {x['kod'].split(':')[-1]}")
        except UserError as e:
            yok = e
        if tr.fold(ham) in SOZCUK:                                # MAC DÜNYA: öyle bir seri yok, bölüm var
            c.p.update(a=tr.lower(ham), s="")
            return mac(c)
        if us and not ws:                                         # MAC ALMANYA: ülkenin kendi sayfası
            from .ulke import weco
            c.p.pop("b", None)
            return weco(c)
        raise yok
    ks = [k for _, k in TABLO[b]]
    eksik = M.hazirla(M.kokler(ks + list(EK_SERI.get(b, ()))))
    if eksik:
        c.warn(f"{eksik} seri ilk kez alınıyor; geldikçe ekrana eklenir.")
    c.title = "Türkiye makro" if b != "dunya" else "ABD ve Avrupa makro"
    c.sub = dict(BOLUM)[b] if b not in ("ozet", "dunya") else ""
    out = [x for x in CIZ[b](c) if x]
    out.append(gosterge_tablosu("Göstergeler", TABLO[b], note="Mavi adlar serinin ayrıntısını açar. Beş yıldaki yer, iyi ya da kötü anlamı taşımaz; yalnız sıradır."))
    q = [o for o in map(olcum, ks) if o]
    q = max([o for o in q if o["s"]["freq"] in "IGH"] or q, key=lambda o: o["d"], default=None)
    kaynak(c, "FRED" if b == "dunya" else "TCMB EVDS", q["d"] if q else None, q["s"]["freq"] if q else "I")
    if b != "dunya":
        c.src("TÜİK")
    return [x for x in out if x]


EK_SERI = {"ozet": ("FONMAL", "CARICEK", "BEKAY", "GSYHTL", "BUTCER"), "enf": ("TUFEMA", "TUFECMA", "HIZMETMA", "MALMA", "POLITIKA"), "faiz": ("BEK12", "TUFE", "FEDFUNDS"), "buyume": ("TUKETIM", "KAMUTUK", "YATIRIM", "IHRHACIM", "ITHHACIM", "GSYHMA"), "kredi": ("TUFE", "KRIHTIYAC"), "butce": ("GSYHTL",), "dis": ("GSYHTL", "REZBRUT")}


def _ozet(c):
    t = []
    ay, bek = M.veri("TUFE.M"), dict(zip(*M.veri("BEKAY")))
    b = bek.get(ay[0][-1]) if ay[0] else None
    g = son("CARIGSYH")
    bg = olcum("BUTCEGSYH")
    kr = olcum("KREDI.Y")
    enf = son("TUFE.Y")
    t += [kutu("TUFE.Y", "Yıllık enflasyon"), kutu("TUFE.M", "Aylık enflasyon", f"anket {M.yaz(b, '%')}" if b is not None else "", "Alttaki sayı, aynı ayın Piyasa Katılımcıları Anketi beklentisidir"), kutu("TUFEC.Y", "Çekirdek (C)"), kutu("BEK12", "12 ay sonrası beklenti", tip="Piyasa Katılımcıları Anketi"),
          kutu("POLITIKA", "Politika faizi", f"fonlama {M.yaz(son('FONMAL'), '%')}" if son("FONMAL") is not None else "", "Alttaki, TCMB'nin bankaları fiilen fonladığı ortalama maliyettir"), kutu("REEL.EX", "Reel faiz", f"enflasyona göre {M.yaz(son('REEL.POL'), '%', dec=1)}" if son("REEL.POL") is not None else "", "Politika faizi eksi 12 ay sonrası enflasyon beklentisi; alttaki, gerçekleşen yıllık enflasyona göre"),
          kutu("REZBRUT", "Brüt rezerv"), kutu("REZSH", "Swap hariç net rezerv"), kutu("CARI12", "Cari denge, 12 ay", f"GSYH'ye oranı {M.yaz(g, '%', dec=1)}" if g is not None else ""), kutu("GSYH.Y", "Büyüme, yıllık"), kutu("ISSIZLIK", "İşsizlik"), kutu("SANAYI.Y", "Sanayi üretimi, yıllık"),
          kutu("KREDI.Y", "Kredi büyümesi, yıllık", f"reel {M.yaz(((1 + kr['v'] / 100) / (1 + enf / 100) - 1) * 100, '%', dec=1)}" if kr and enf is not None else ""), kutu("BUTCEGSYH", "Bütçe dengesi / GSYH", "", "") if bg else kutu("BUTCE12", "Bütçe dengesi, 12 ay")]
    dk, pf, fm = [], olcum("POLITIKA"), olcum("FONMAL")
    if pf and fm and abs(fm["v"] - pf["v"]) >= 1:
        dk.append((9.0, {"ad": U.cell("TCMB fonlama maliyeti", cmd="MAC FONMAL"), "ne": f"politika faizinin {tr.fmt(abs(fm['v'] - pf['v']), 1)} puan {'üstünde' if fm['v'] > pf['v'] else 'altında'}", "v": M.yaz(fm["v"], "%"), "_cmd": "MAC b=faiz"}))
    for g_, k in TABLO["ozet"] + [("Büyüme ve işgücü", "ONCU")]:
        if k == "TLREF":                                     # günlük faiz, fonlama satırında zaten var
            continue
        o = olcum(k)
        if o and not _eski(o["d"], o["s"]["freq"]):
            for p, y in M.dikkat(o, o["s"]["freq"], o["s"]["unit"])[:1]:
                dk.append((p, {"ad": U.cell(o["s"]["name"], cmd=f"MAC {k}"), "ne": y, "v": M.yaz(o["v"], o["s"]["unit"]), "_cmd": f"MAC {k}"}))
    dk.sort(key=lambda x: -x[0])
    yak, _ = M.tr_takvim(cal.today(), ileri(45), bekle=False)
    simdi = time.time()
    yak = [x for x in yak if x["onem"] > 1 and (x["ts"] > simdi or not x["saat"] and x["d"] >= cal.today())]
    t = [x for x in t if x]
    return [U.tiles(t[:7]), U.tiles(t[7:]),
            U.row(grafik("Enflasyon ve politika faizi", [cizgi("TUFE.Y", "Enflasyon, yıllık", renk=1), cizgi("TUFEC.Y", "Çekirdek (C)", renk=2), cizgi("POLITIKA", "Politika faizi", renk=4, kind="step"), cizgi("BEK12", "12 ay sonrası beklenti", renk=3, dash=True)], h=330),
                  U.table("Dikkat çekenler", [U.col("ad", "Gösterge", w="wide"), U.col("ne", "Durum", w="wide"), U.col("v", "Son", al="r")], [x for _, x in dk[:10]], nosort=True, search=False, csv=False, empty="Beş yıllık dağılımın ucunda gösterge yok", note="Kural tabanlı liste: beş yılın ucu, uzun süren yön, sert hareket."), w=(3, 2)),
            cift(grafik("Reel politika faizi", [cizgi("REEL.EX", "12 ay sonrası beklentiye göre", renk=1), cizgi("REEL.POL", "Gerçekleşen yıllık enflasyona göre", renk=2)], refs=[(0, "")], range=3660, note="Politika faizinden enflasyon çıkarılır (basit fark)."),
                 grafik("TCMB rezervleri", [cizgi("REZBRUT", "Brüt", renk=1), cizgi("REZNET", "Net", renk=2), cizgi("REZSH", "Net, swap hariç", renk=3)], f="big", refs=[(0, "")], note="Dolar. Swap hariç hesap, yurt içi bankalarla yapılan swapları düşer.")),
            cift(grafik("Kredi ve para büyümesi, yıllık", [cizgi("KREDI.Y", "Krediler", renk=1), cizgi("M2.Y", "M2 para arzı", renk=2), cizgi("TUFE.Y", "Enflasyon", renk=4)], note="Kredi serisi Haziran 2024'te başlar. Enflasyonun altındaki büyüme, reel daralma demektir."),
                 grafik("Cari denge, 12 aylık", [cizgi("CARI12", "Cari denge", renk=1), cizgi("CARICEK12", "Altın ve enerji hariç", renk=2)], f="big", refs=[(0, "")], range=3660, note="Dolar")),
            cift(_butce_ana(), _buyume_ana()),
            _yaklasan(yak)]


def _gunu(x: dict) -> int:
    """Olayın kullanıcının saatindeki günü; saati belli değilse takvimdeki günü."""
    return S.gun(x["ts"]) if x["saat"] else x["d"]


def _yaklasan(yak: List[dict], n: int = 8, baslik: str = "Sıradaki açıklamalar", not_: str = "Tamamı ve dünya takvimi: ECO", **kw) -> Optional[dict]:
    if not yak:
        return None
    rs = []
    for x in yak[:n]:
        k = x["seri"]
        o = olcum(k) if k else None
        b = M.tr_deger(x)["b"]
        rs.append({"d": _gunu(x), "s": x["ts"] if x["saat"] else None, "ad": U.cell(x["ad"], cmd=f"MAC {k}") if k else U.cell(x["ad"], url=x["url"]) if x["url"] else x["ad"], "p": x["donem"] or None, "son": M.yaz(o["v"], o["s"]["unit"]) if o else None, "sd": donem(o["d"], o["s"]["freq"]) if o else None, "b": M.yaz(b, "%") if b is not None else None, **({"_cmd": f"MAC {k}"} if k else {})})
    return U.table(baslik, [U.col("d", "Gün", "date", al="l"), U.col("s", "Saat", "time", tip=f"{S.yer()} saatiyle"), U.col("ad", "Veri", w="wide"), U.col("p", "Açıklanacak dönem", nm=True), U.col("son", "Son değer", al="r"), U.col("sd", "Dönemi", nm=True), U.col("b", "Anket beklentisi", al="r")], rs, nosort=True, search=False, **dict({"csv": False, "note": not_}, **kw))


def _butce_ana() -> Optional[dict]:
    if M.veri("BUTCEGSYH")[0]:
        return grafik("Bütçe dengesi, GSYH'ye oranı", [cizgi("BUTCEGSYH", "Bütçe dengesi", renk=1), cizgi("BUTCEFDGSYH", "Faiz dışı denge", renk=2)], refs=[(0, "")], range=0, note="Çeyrek sonlarında son 12 ayın toplamı ÷ son dört çeyreğin GSYH'si.")
    return grafik("Bütçe dengesi, 12 aylık, bugünün parasıyla", [cizgi("BUTCER", "Bütçe dengesi", renk=1)], f="big", refs=[(0, "")], range=0, note="TL; her ay TÜFE ile son ayın parasına taşınır.")


ARINDIRMA = "Yıllık değişim takvim etkisinden arındırılmış endeksten hesaplanır; TÜİK'in açıkladığı yıllık oran budur. Aylık değişimde mevsim etkisi de arındırılır."


def _buyume_ana() -> Optional[dict]:
    g = cizgi("GSYH.Y", "GSYH", renk=1, kind="hist")
    return grafik("Büyüme, yıllık", [g], refs=[(0, "")], range=3660, dec=1, note="Önceki yılın aynı çeyreğine göre hacim artışı; TÜİK'in açıkladığı manşet büyüme") if g else grafik("Sanayi üretimi ve perakende satış, yıllık", [cizgi("SANAYI.Y", "Sanayi üretimi", renk=1), cizgi("PERAKENDE.Y", "Perakende satış hacmi", renk=2)], refs=[(0, "")], note=ARINDIRMA)


def hiz(k: str, ad: str) -> Optional[tuple]:
    """Mevsimsellikten arındırılmış endeksin son üç aylık hızı, yıllığa çevrilmiş."""
    d, v = M.veri(k)
    if len(d) < 5:
        return None
    y = M.donustur(d, v, "k", "A", "endeks")[1]
    a = (v[-1] / v[-2] - 1) * 100
    return ad, M.yaz(y[-1], "%", dec=1), "str", f"{kisa_donem(d[-1], 'A')} · aylık {M.yaz(a, '%')}", "str", f"{donem(d[-1], 'A', True)} · Mevsimsellikten arındırılmış endeksin son üç aydaki hızı, yıllığa çevrilmiş. Yıllık orandan önce döner.", f"MAC {k}"


DEMET = (("Gıda, içecek, tütün", ("01", "02"), 1), ("Konut ve enerji", ("04",), 2), ("Ulaştırma", ("07",), 3), ("Lokanta ve konaklama", ("11",), 4), ("Eşya, giyim, iletişim", ("03", "05", "08"), 5), ("Sağlık, eğitim, diğer hizmet", ("06", "09", "10", "12", "13"), 6))


def _enf(c):
    a, m = M.sepet()
    out = [U.tiles([kutu("TUFE.Y", "Yıllık enflasyon"), kutu("TUFE.M", "Aylık enflasyon"), kutu("TUFEC.Y", "Çekirdek (C), yıllık"), hiz("TUFEMA", "Ana eğilim: TÜFE"), hiz("TUFECMA", "Ana eğilim: çekirdek"), hiz("HIZMETMA", "Ana eğilim: hizmet"), hiz("MALMA", "Ana eğilim: temel mal"), kutu("GIDA.Y", "Gıda, yıllık"), kutu("KIRA.Y", "Kira, yıllık"), kutu("UFE.Y", "Yurt içi ÜFE, yıllık")])]
    if a:
        out += _katki(a)
    else:
        c.warn("TÜFE sepetinin grup verisi alınıyor; hazır olunca katkı tablosu eklenir.")
    out.append(cift(grafik("Ana eğilim: üç aylık hız, yıllığa çevrilmiş", [cizgi("TUFEMA", "TÜFE", "k", 1), cizgi("TUFECMA", "Çekirdek (C)", "k", 2), cizgi("HIZMETMA", "Hizmet", "k", 3), cizgi("MALMA", "Temel mal", "k", 5)], dec=1, note="Mevsimsellikten arındırılmış endekslerden. Yıllık enflasyon bu hızların gerisinden gelir."),
                    grafik("Yıllık enflasyon, alt kalemler", [cizgi("TUFE.Y", "TÜFE", renk=1), cizgi("GIDA.Y", "Gıda", renk=2), cizgi("HIZMET.Y", "Hizmet", renk=3), cizgi("KIRA.Y", "Kira", renk=4), cizgi("UFE.Y", "Yurt içi ÜFE", renk=6)])))
    out.append(_ay_haritasi("TUFE", "Aylık enflasyon, aylara göre", 14))
    if m:
        y = m["yay"]
        g = [x["ym"] * 100 + 1 for x in y]
        out.append(cift(grafik("Zamların yaygınlığı", [U.series("O ay fiyatı artan maddelerin payı", g, [x["artan"] for x in y], color=1)], dec=0, refs=[(50, "")], note=f"O ay fiyatı artan maddelerin payı. {y[-1]['n']} alt madde eşit sayılır; %50'nin üstünde maddelerin çoğu zamlanmıştır."),
                        grafik("Ortadaki maddenin yıllık zammı ve manşet", [U.series("Ortadaki (medyan) madde", [q for q, x in zip(g, y) if x["yil"] is not None], [x["yil"] for x in y if x["yil"] is not None], color=2), cizgi("TUFE.Y", "TÜFE, yıllık", renk=1, start=20160101)], dec=1, note="Manşet medyanın üstündeyse enflasyonu az sayıda, ağırlığı yüksek kalem sürüklüyor demektir.")))
        cs = [U.col("ad", "Madde", w="wide"), U.col("a", "Aylık", "pc"), U.col("y", "Yıllık", "pc")]
        sr = lambda xs: [{"ad": x[0], "a": x[1], "y": x[2]} for x in xs]
        out.append(U.row(U.table(f"En çok artan maddeler, {tr.month(m['ym'])}", cs, sr(m["madde"][:12]), nosort=True, search=False), U.table(f"En çok düşen maddeler, {tr.month(m['ym'])}", cs, sr([x for x in m["madde"][::-1][:12] if x[1] < 0]), nosort=True, search=False)))
    out.append(grafik("12 ay sonrası enflasyon beklentisi: kim ne bekliyor", [cizgi("BEK12", "Piyasa", renk=1), cizgi("BEK12R", "Reel sektör", renk=2), cizgi("BEK12H", "Hanehalkı", renk=3), cizgi("TUFE.Y", "Gerçekleşen yıllık", renk=4, start=20150101)], note="Beklentilerin ne kadar tuttuğu: `ECFC isabet`"))
    return out


def _katki(a: dict) -> List[dict]:
    ym = max(a["ix"]["GENEL"])
    k, k0 = M.tufe_katki(a["ix"], a["w"], ym), M.tufe_katki(a["ix"], a["w"], M.ay_ekle(ym, -1))
    if not k:
        return []
    ad = dict(M.GRUPLAR)
    rs = sorted(({"ad": ad[g], "w": x["w"] * 100, "a": x["a"], "y": x["y"], "ka": x["ka"] * 100, "ky": x["ky"] * 100, "dk": (x["ky"] - k0[g]["ky"]) * 100 if k0 else None} for g, x in k.items()), key=lambda x: -x["ky"])
    g = a["ix"]["GENEL"]
    top = {"ad": "TÜFE", "w": sum(x["w"] for x in rs), "a": (g[ym] / g[M.ay_ekle(ym, -1)] - 1) * 100, "y": (g[ym] / g[ym - 100] - 1) * 100, "ka": sum(x["ka"] for x in rs), "ky": sum(x["ky"] for x in rs), "dk": (g[ym] / g[ym - 100] - g[M.ay_ekle(ym, -1)] / g[M.ay_ekle(ym, -1) - 100]) * 100 if k0 else None}
    ay = [M.ay_ekle(ym, -i) for i in range(35, -1, -1)]
    z = {y: M.tufe_katki(a["ix"], a["w"], y) for y in ay}
    ay = [y for y in ay if z[y]]
    return [U.row(U.table(f"Enflasyonu ne artırdı, {tr.month(ym)}", [U.col("ad", "Ana grup", w="wide"), U.col("w", "Ağırlık", "pc", tip="Yılbaşında belirlenen sepet ağırlığı", nm=True), U.col("a", "Aylık", "pc", dec=2, nm=True), U.col("y", "Yıllık", "pc", dec=2), U.col("ka", "Aylık katkı", "n2", tip="Aylık enflasyona katkı, puan", nm=True), U.col("ky", "Yıllık katkı", "n2", tip="Yıllık enflasyona katkı, puan", heat="seq"), U.col("dk", "Değişim", "n2", tip="Yıllık katkının bir önceki aya göre değişimi, puan", nm=True)], rs, sort=["ky", -1], foot=top, search=False, note="Katkılar TÜİK'in zincirleme yöntemiyle hesaplanır; toplamları manşet enflasyona eşittir."),
                  U.bars("Yıllık enflasyona katkı, puan", [tr.month(y, True) for y in ay], [{"name": n, "v": [sum(z[y][g]["ky"] for g in gs) * 100 for y in ay], "color": r} for n, gs, r in DEMET], f="n2", stack=True, h=330, note="Son 36 ay"), w=(6, 5))]


def _ay_haritasi(k: str, baslik: str, yil: int = 12) -> Optional[dict]:
    """Yıl × ay haritası: endekste aylık yüzde değişim, oranda düzey, akımda tutar."""
    s = M.bilgi(k)
    d, v = M.veri(k)
    if s["freq"] != "A" or len(d) < 24:
        return None
    u = s["unit"]
    akim = any(x <= 0 for x in v)
    if u not in ("%", "puan") and not akim:
        d, v, _, _ = M.donustur(d, v, "a", "A", u)
        f, dec, kat = "pc", 1, 1.0
    else:
        kat, ad, f = M.birim(u)
        dec = 1
        if f == "big":                                       # hücreler dar kalsın: ölçek başlığa yazılır
            enb = max(abs(x) for x in v[-12 * yil:]) * kat
            b, bad = next(((q, n) for q, n in ((1e12, "tn"), (1e9, "mr"), (1e6, "mn"), (1e3, "bin")) if enb >= 10 * q), (1.0, ""))
            kat, f, baslik = kat / b, "n1", f"{baslik}, {(bad + ' ' + ad).strip()}"
    m = {x // 100: y * kat for x, y in zip(d, v)}
    ys = sorted({x // 100 for x in m}, reverse=True)[:yil]
    g = [[m.get(y * 100 + i) for i in range(1, 13)] for y in ys]
    md = [med(r[i] for r in g) for i in range(12)]
    ic = [x for r in g for x in r if x is not None]
    q = sorted(abs(x) for x in ic)[int(len(ic) * 0.95)] or 1
    eksi = min(ic) < 0
    etiket = {}
    if k == "TUFE":                                          # satır başına yıl sonu enflasyonu
        ix = {x // 100: y for x, y in zip(*M.veri("TUFE"))}
        for y in ys:
            a, b = ix.get((y - 1) * 100 + 12), ix.get(y * 100 + 12) or ix.get(max(x for x in ix if x // 100 == y))
            etiket[y] = f"{y} · {tr.pct((b / a - 1) * 100, 1)}" if a else str(y)
    return U.heat(baslik, [etiket.get(y, str(y)) for y in ys] + ["Ortadaki yıl"], list(tr.AY), g + [md], f=f, dec=dec, lo=-q if eksi else 0, hi=q, scale="div" if eksi else "seq", mid=0 if eksi else None,
                  note=("Yılın yanında o yılın aralıktan aralığa enflasyonu (bu yıl: yılbaşından beri). " if etiket else "") + "Son satır, listelenen yılların o aydaki medyan değeridir.")


def _makas(a: str, b: str, ad: str, renk: int = 1) -> Optional[dict]:
    d, v = M.veri(a)
    f = bars.asof(*M.veri(b), 45) if M.veri(b)[0] else lambda x: None
    q = [(x, y - f(x)) for x, y in zip(d, v) if f(x) is not None]
    return U.series(ad, *U.thin([x for x, _ in q], [y for _, y in q], 700), color=renk) if q else None


def _faiz(c):
    vd = [("MEVDUAT1A", "1 aya kadar"), ("MEVDUAT3A", "3 aya kadar"), ("MEVDUAT6A", "6 aya kadar"), ("MEVDUAT12A", "1 yıla kadar")]
    o = [olcum(k) for k, _ in vd]
    return [U.tiles([kutu("POLITIKA", "Politika faizi"), kutu("FONMAL", "TCMB fonlama maliyeti"), kutu("TLREF", "TLREF"), kutu("REEL.EX", "Reel faiz, beklentiye göre"), kutu("MEVDUAT", "TL mevduat"), kutu("KRTICARI", "Ticari kredi"), kutu("KRIHTIYAC", "İhtiyaç kredisi"), kutu("KRKONUT", "Konut kredisi")]),
            cift(grafik("Politika faizi ve gecelik faizler", [cizgi("POLITIKA", "Politika faizi", renk=1, kind="step"), cizgi("FONMAL", "TCMB fonlama maliyeti", renk=2), cizgi("TLREF", "TLREF", renk=3)], range=1096, xf="date", note="Fonlama maliyeti politika faizinin üstündeyse TCMB piyasayı daha pahalıdan fonluyor demektir. Politika faizi aylık seridir; değişiklik, karar ayının başında görünür."),
                 grafik("Mevduat ve kredi faizleri", [cizgi("MEVDUAT", "TL mevduat", renk=1), cizgi("KRTICARI", "Ticari kredi", renk=2), cizgi("KRIHTIYAC", "İhtiyaç kredisi", renk=3), cizgi("KRKONUT", "Konut kredisi", renk=5), cizgi("POLITIKA.B", "Politika faizi, bileşik", renk=4, kind="step")], range=1096, xf="date", note="Haftalık, yeni açılanların ağırlıklı ortalaması. Hepsi yıllık bileşik; TCMB mevduat ve kredi faizini böyle yayımlar, politika faizi buna çevrildi.")),
            cift(grafik("Reel politika faizi", [cizgi("REEL.EX", "12 ay sonrası beklentiye göre", renk=1), cizgi("REEL.POL", "Gerçekleşen yıllık enflasyona göre", renk=2)], refs=[(0, "")], range=3660, note="Politika faizinden enflasyon çıkarılır (basit fark)."),
                 U.bars("Vadeye göre TL mevduat faizi", [n for _, n in vd], [{"name": "Son hafta", "v": [x["v"] for x in o], "color": 1}, {"name": "Bir yıl önce", "v": [x["y"] for x in o], "color": 4}], f="pc", h=230, note="Yıllık bileşik") if all(o) else None),
            cift(grafik("Kredi ile mevduat faizi arasındaki fark", [_makas("KRTICARI", "MEVDUAT", "Ticari kredi eksi mevduat"), _makas("KRIHTIYAC", "MEVDUAT", "İhtiyaç kredisi eksi mevduat", 2)], f="n2", refs=[(0, "")], xf="date", note="Puan. Bankaların yeni işlemlerdeki brüt faiz farkı; ikisi de yıllık bileşik."),
                 grafik("Türkiye ile ABD politika faizi farkı", [_makas("POLITIKA", "FEDFUNDS", "Politika faizi eksi Fed faizi")], f="n2", refs=[(0, "")], range=3660, note="Puan"))]


def _rezerv(c):
    kb, rz, fn_ = olcum("KVBORC"), olcum("REZBRUT"), olcum("FONNET")
    nr, sh = M.veri("REZNET"), M.veri("REZSH")
    net = bars.asof(*nr)(sh[0][-1]) - sh[1][-1] if sh[0] else None                  # üç kutu birbirini tutsun: swap, net rezervin gününden
    return [U.tiles([kutu("REZBRUT", "Brüt rezerv"), kutu("REZALTIN", "Altın"), kutu("REZDOVIZ", "Döviz"), kutu("REZNET", "Net rezerv"), kutu("REZSH", "Swap hariç net"),
                     ("Net swap stoku", M.yaz(net, "mn USD"), "str", f"{tr.day(sh[0][-1], False)} · alım eksi satım", "str", "TCMB'nin yurt içi bankalarla yaptığı swaplar: alım yönlü eksi satım yönlü. Net rezervden bu çıkarılınca swap hariç net kalır", "MAC SWAPAL") if net is not None else None,
                     ("Kısa vadeli dış borca oranı", rz["v"] / kb["v"] * 100, "pc", f"rezerv {tr.day(rz['d'], False)} · borç {donem(kb['d'], kb['s']['freq'])}", "str", "Brüt rezerv ÷ kısa vadeli dış borç: bir yıl içinde vadesi gelecek dış borcun ne kadarı rezervle karşılanır", "MAC KVBORC") if kb and rz else None,
                     kutu("FONNET", "TCMB net fonlama", "piyasadan TL çekiyor" if fn_["v"] < 0 else "piyasaya TL veriyor", "Açık piyasa işlemlerinin net tutarı. Artı: TCMB piyasaya TL veriyor. Eksi: piyasadan TL çekiyor") if fn_ else None]),
            cift(grafik("TCMB rezervleri", [cizgi("REZBRUT", "Brüt", renk=1), cizgi("REZNET", "Net", renk=2), cizgi("REZSH", "Net, swap hariç", renk=3)], f="big", refs=[(0, "")], range=3660, xf="date", note="Dolar. Net rezerv: dış varlıklar eksi toplam döviz yükümlülükleri. Başka merkez bankalarıyla yapılan swaplar ayıklanamaz."),
                 grafik("Brüt rezervin bileşimi", [cizgi("REZDOVIZ", "Döviz", renk=1), cizgi("REZALTIN", "Altın", renk=3)], f="big", range=3660, xf="date", note="Dolar. Altın kaleminin değişimi fiyat artışını da içerir.")),
            cift(grafik("Brüt rezervde haftalık değişim", [cizgi("REZBRUT", "Haftalık değişim", "f", "sign", kind="hist")], f="big", range=366, xf="date", note="Dolar"),
                 grafik("TCMB'nin net fonlaması", [cizgi("FONNET", "Net fonlama", renk=1, kind="area")], f="big", refs=[(0, "")], range=1096, xf="date", note="TL. Artı: TCMB piyasaya TL veriyor. Eksi: piyasadan TL çekiyor (sistemde fazla likidite var).")),
            cift(grafik("Yabancıların haftalık net alımı", [cizgi("YAB.HISSE.N", "Hisse", renk=1, kind="hist"), cizgi("YAB.DIBS.N", "Devlet tahvili (DİBS)", renk=2, kind="hist")], f="big", range=366, xf="date", note="Dolar; fiyat ve kur etkisinden arındırılmış işlem tutarı."),
                 grafik("Yabancıların elindeki stok", [cizgi("YAB.HISSE", "Hisse", renk=1), cizgi("YAB.DIBS", "Devlet tahvili (DİBS)", renk=2)], f="big", range=0, xf="date", note="Dolar; fiyat ve kur değişimini de içerir. Hisse bazında: `YAB`"))]


def _dis(c):
    return [U.tiles([kutu("CARI", "Cari denge, aylık"), kutu("CARI12", "Cari denge, 12 ay"), kutu("CARIGSYH", "GSYH'ye oranı"), kutu("CARICEK12", "Altın ve enerji hariç, 12 ay"), kutu("DISTIC12", "Dış ticaret dengesi, 12 ay"), kutu("TURIZM", "Turizm geliri, aylık", _yy("TURIZM")), kutu("KVBORC", "Kısa vadeli dış borç"), kutu("RDK", "Reel efektif kur", tip="Artış, TL'nin reel değer kazandığını gösterir")]),
            cift(grafik("Cari denge, 12 aylık", [cizgi("CARI12", "Cari denge", renk=1), cizgi("CARICEK12", "Altın ve enerji hariç", renk=2)], f="big", refs=[(0, "")], range=0, note="Dolar"), grafik("Cari denge, GSYH'ye oranı", [cizgi("CARIGSYH", "Cari denge", renk=1, kind="hist")], refs=[(0, "")], range=0, dec=1, note="12 aylık toplam ÷ son dört çeyreğin dolar GSYH'si")),
            cift(grafik("Açığın iki kaynağı: enerji ve altın, 12 aylık", [cizgi("ENERJINET", "Net enerji", "t", 1), cizgi("ALTINNET", "Net altın", "t", 3)], f="big", refs=[(0, "")], range=3660, note="Dolar; eksi: net ithalat"), grafik("İhracat ve ithalat, 12 aylık", [cizgi("IHRACAT", "İhracat", "t", 1), cizgi("ITHALAT", "İthalat", "t", 2)], f="big", range=3660, note="Dolar, genel ticaret sistemi")),
            cift(grafik("Kaynağı belirsiz döviz: net hata ve noksan, 12 aylık", [cizgi("NHN", "Net hata ve noksan", "t", 1)], f="big", refs=[(0, "")], range=3660, note="Dolar"), _rdk())]


def _yy(k: str) -> str:
    """Alt yazı: geçen yılın aynı dönemine göre değişim."""
    o = olcum(k)
    return f"yıllık {fark(o['v'], o['y'], o['s']['unit'], o['akim'])}" if o and o["y"] is not None else ""


def _rdk() -> Optional[dict]:
    d, v = M.veri("RDK")
    q = [y for x, y in zip(d, v) if x >= ago(years=10)]
    return grafik("Reel efektif döviz kuru", [cizgi("RDK", "Reel kur endeksi", renk=1)], f="n1", refs=[(stats.mean(q), "10 yıl ortalaması")] if len(q) > 60 else [], range=3660, note="Yükselen çizgi TL'nin reel değer kazandığını gösterir (TÜFE bazlı).")


def _buyume(c):
    kal = [("TUKETIM", "Hanehalkı tüketimi"), ("KAMUTUK", "Kamu tüketimi"), ("YATIRIM", "Sabit sermaye yatırımı"), ("IHRHACIM", "İhracat"), ("ITHHACIM", "İthalat"), ("GSYH", "GSYH")]
    y = {k: dict(zip(*M.donustur(*M.veri(k), "y", "C", "endeks")[:2])) for k, _ in kal if M.veri(k)[0]}
    q = sorted(y.get("GSYH") or {})[-11:]
    ma = M.veri("GSYHMA")
    qq = (ma[1][-1] / ma[1][-2] - 1) * 100 if len(ma[1]) > 1 else None
    return [U.tiles([kutu("GSYH.Y", "Büyüme, yıllık"), ("Büyüme, çeyreklik", M.yaz(qq, "%", dec=1), "str", f"{kisa_donem(ma[0][-1], 'C')} · arındırılmış", "str", f"{donem(ma[0][-1], 'C')} · Mevsim ve takvim etkisinden arındırılmış, önceki çeyreğe göre", "MAC GSYHMA") if qq is not None else None, kutu("SANAYI.Y", "Sanayi üretimi, yıllık"), kutu("PERAKENDE.Y", "Perakende satış, yıllık"), kutu("KKO", "Kapasite kullanımı"), kutu("ISSIZLIK", "İşsizlik"), kutu("ISTIHDAM", "İstihdam oranı"), kutu("RKGE", "Reel kesim güveni")]),
            cift(_buyume_ana(), U.heat("Harcama kalemlerinin yıllık büyümesi", [a for k, a in kal if k in y], [f"{x // 10000} {CEYREK[(x // 100 % 100 - 1) // 3]}" for x in q], [[y[k].get(x) for x in q] for k, _ in kal if k in y], f="pc", lo=-15, hi=15, mid=0, scale="div", note="Önceki yılın aynı çeyreğine göre hacim artışı, TÜİK bültenindeki oranlar. İthalat artışı büyümeyi düşürür.") if q and len(y) > 1 else None, w=(3, 5)),
            cift(grafik("Sanayi üretimi ve perakende satış, yıllık", [cizgi("SANAYI.Y", "Sanayi üretimi", renk=1), cizgi("PERAKENDE.Y", "Perakende satış hacmi", renk=2)], refs=[(0, "")], dec=1, note=ARINDIRMA), grafik("İşsizlik oranı", [cizgi("ISSIZLIK", "İşsizlik, arındırılmış", renk=1)], range=0, dec=1)),
            cift(grafik("Güven endeksleri", [cizgi("RKGE", "Reel kesim", renk=1), cizgi("TGE", "Tüketici", renk=2), cizgi("EGE", "Ekonomik güven", renk=3)], f="n1", refs=[(100, "iyimserlik sınırı")], range=3660), grafik("Kapasite kullanım oranı", [cizgi("KKO", "İmalat sanayi", renk=1)], range=0, dec=1)),
            grafik("Bileşik öncü göstergeler endeksi", [cizgi("ONCU", "Öncü göstergeler (TCMB)", renk=1)], f="n1", refs=[(100, "uzun dönem eğilimi")], range=0, note="100'ün altı, sanayi üretiminin eğilimin altında seyrettiğini gösterir; dönüş noktalarını önceden haber vermesi beklenir.")]


def _kredi(c):
    return [U.tiles([kutu("KREDI.Y", "Krediler, yıllık"), kutu("KREDI13", "Krediler, 13 haftalık hız"), kutu("TAKIPORAN", "Tüketici kredisi takip oranı"), kutu("M2.Y", "M2 para arzı, yıllık"), kutu("MEVTLPAY", "TL mevduatın payı"), kutu("KONUT.Y", "Konut fiyatı, yıllık"), kutu("KONUTR", "Reel konut fiyatı", _yy("KONUTR")), kutu("KONUTSATIS", "Konut satışı, aylık", _yy("KONUTSATIS"))]),
            cift(grafik("Kredi büyümesi", [cizgi("KREDI.Y", "Yıllık", renk=1), cizgi("KREDI13", "13 haftalık, yıllığa çevrilmiş", renk=2), cizgi("TUFE.Y", "Enflasyon", renk=4, start=20240601)], range=0, xf="date", note="Kur etkisi ayıklanmamıştır: TL değer kaybettiğinde döviz kredileri TL olarak büyür."), grafik("Tüketici kredilerinde takip oranı", [cizgi("TAKIPORAN", "Takipteki ÷ toplam", renk=1)], range=0, xf="date")),
            cift(grafik("TL mevduatın toplam içindeki payı", [cizgi("MEVTLPAY", "TL payı", renk=1)], range=0, dec=1, xf="date"), grafik("Yabancı para mevduat", [cizgi("MEVYP", "Toplam", renk=1), cizgi("MEVYPG", "Yerleşik gerçek kişiler", renk=2)], f="big", range=0, xf="date", note="Dolar; avro ve altın hesapları günün paritesiyle çevrilir.")),
            cift(grafik("Konut fiyatı, yeni kira ve enflasyon, yıllık", [cizgi("KONUT.Y", "Konut fiyatı", renk=1), cizgi("KIRAYENI.Y", "Yeni kiracı kirası", renk=2), cizgi("TUFE.Y", "Enflasyon", renk=4, start=20110101)], range=3660, dec=1), grafik("Reel konut fiyatı", [cizgi("KONUTR", "Konut fiyatı ÷ TÜFE", renk=1)], f="n1", refs=[(100, "")], range=0, note="Ocak 2010 = 100. 100'ün üstü, konutun o günden beri enflasyondan fazla arttığını gösterir.")),
            cift(grafik("Konut satışları, 12 aylık toplam", [cizgi("KONUTSATIS", "Toplam", "t", 1), cizgi("KONUTKRSAT", "İpotekli", "t", 2)], f="big", range=0, note="Adet"), grafik("Konut ve ihtiyaç kredisi faizi", [cizgi("KRKONUT", "Konut kredisi", renk=1), cizgi("KRIHTIYAC", "İhtiyaç kredisi", renk=2)], range=1827, xf="date", note="Yıllık bileşik faiz"))]


def _butce(c):
    d, v = M.veri("BUTCE")
    fd = dict(zip(*M.veri("BUTCEFD")))
    faiz = [(x, fd[x] - y) for x, y in zip(d, v) if x in fd]
    f12 = M.donustur([x for x, _ in faiz], [y for _, y in faiz], "t", "A")[:2] if faiz else ([], [])
    g = M.gsyh12()
    ay = lambda x: M.ay_ekle(x // 100, 2) * 100 + 1
    fm, bm = dict(zip(*f12)), dict(zip(*M.veri("ICBORC")))
    fo = [(x, fm[ay(x)] * 1e3 / y * 100) for x, y in sorted(g.items()) if ay(x) in fm]
    bo = [(x, bm[ay(x)] * 1e3 / y * 100) for x, y in sorted(g.items()) if ay(x) in bm]
    ix = {x // 100: y for x, y in zip(*M.veri("TUFE"))}
    rl = dict(zip(*M.donustur(d, v, "r", "A", "bin TL", lambda x: ix.get(x // 100))[:2])) if d and ix else {}
    ys = sorted({x // 10000 for x in rl})[-4:]
    bir = []
    for i, y in enumerate(ys):
        t, w = 0.0, []
        for a in range(1, 13):
            q = rl.get(y * 10000 + a * 100 + 1)
            t = t + q * 1e3 if q is not None and t is not None else None
            w.append(t)
        bir.append({"name": str(y), "v": w, "color": (8, 5, 2, 1)[i - len(ys)]})
    return [U.tiles([kutu("BUTCE", "Bütçe dengesi, aylık"), kutu("BUTCE12", "12 aylık denge"), kutu("BUTCEGSYH", "GSYH'ye oranı"), kutu("BUTCEFDGSYH", "Faiz dışı denge / GSYH"), ("Faiz gideri, 12 ay", tr.big(f12[1][-1] * 1e3) + " TL", "str", kisa_donem(f12[0][-1], "A") + (f" · GSYH'ye oranı {tr.pct(fo[-1][1], 1)}" if fo else ""), "str", f"{donem(f12[0][-1], 'A', True)} · Faiz dışı denge eksi bütçe dengesi") if f12[1] else None, kutu("ICBORC", "İç borç stoku", f"GSYH'ye oranı {tr.pct(bo[-1][1], 1)}" if bo else "")]),
            cift(_butce_ana(), U.bars("Yılbaşından beri birikimli denge, bugünün parasıyla", list(tr.AY), bir, f="big", h=230, note=f"TL; her ay TÜFE ile {tr.month(max(ix))} fiyatlarına taşınır.") if bir else None),
            cift(grafik("Bütçe dengesi, 12 aylık, bugünün parasıyla", [cizgi("BUTCER", "Bütçe dengesi", renk=1)], f="big", refs=[(0, "")], range=0, note="TL") if M.veri("BUTCEGSYH")[0] else None,
                 grafik("Faiz gideri ve iç borç, GSYH'ye oranı", [U.series("Faiz gideri, 12 aylık", [x for x, _ in fo], [y for _, y in fo], color=1, slack=120), U.series("İç borç stoku", [x for x, _ in bo], [y for _, y in bo], color=2, slack=120)], range=0, dec=1) if fo and bo else None),
            _ay_haritasi("BUTCE", "Aylık bütçe dengesi (cari fiyatlarla)", 8)]


def _dunya(c):
    return [U.tiles([kutu("USCPI.Y", "ABD enflasyonu"), kutu("USCORE.Y", "ABD çekirdek"), kutu("USPCE.Y", "ABD çekirdek PCE", tip="Fed'in hedef aldığı ölçü; hedef %2"), kutu("FEDFUNDS", "Fed faizi"), kutu("USUNEMP", "ABD işsizlik"), kutu("USGDP.Y", "ABD büyüme"), kutu("US10Y2Y", "10 yıl eksi 2 yıl"), kutu("HYSPREAD", "Riskli tahvil farkı"), kutu("EZCPI.Y", "Avro Bölgesi enflasyonu"), kutu("ECBRATE", "Avrupa Merkez Bankası faizi")]),
            cift(grafik("ABD: enflasyon ve Fed faizi", [cizgi("USCPI.Y", "TÜFE", renk=1), cizgi("USCORE.Y", "Çekirdek TÜFE", renk=2), cizgi("USPCE.Y", "Çekirdek PCE", renk=3), cizgi("FEDFUNDS", "Fed faizi", renk=4, start=19900101)], refs=[(2, "hedef")], range=3660), grafik("Avro Bölgesi: enflasyon ve faiz", [cizgi("EZCPI.Y", "TÜFE", renk=1), cizgi("ECBRATE", "Mevduat faizi", renk=4)], refs=[(2, "hedef")], range=3660)),
            cift(grafik("ABD getiri eğrisinin eğimi", [cizgi("US10Y2Y", "10 yıl eksi 2 yıl", renk=1), cizgi("US10Y3M", "10 yıl eksi 3 ay", renk=2)], f="n2", refs=[(0, "")], range=0, xf="date", note="Puan. Sıfırın altı (ters eğri) geçmişte çoğu ABD durgunluğundan önce görüldü."), grafik("Kredi riski farkları", [cizgi("HYSPREAD", "ABD, düşük notlu şirket", renk=1), cizgi("EMSPREAD", "Gelişen ülke şirketleri", renk=2), cizgi("IGSPREAD", "ABD, yüksek notlu şirket", renk=3)], f="n2", range=0, xf="date", note="Hazine tahvili üstüne ödenen ek faiz, puan. FRED yalnız son üç yılı veriyor.")),
            cift(grafik("ABD: tarım dışı istihdam, aylık değişim", [cizgi("USNFP", "Değişim", "f", 1, kind="hist")], f="big", refs=[(0, "")], range=1096, note="Kişi"), grafik("ABD: işsizlik oranı", [cizgi("USUNEMP", "İşsizlik oranı", renk=1)], range=0, dec=1)),
            cift(grafik("Chicago Fed finansal koşullar", [cizgi("NFCI", "Finansal koşullar", renk=1)], f="n2", refs=[(0, "ortalama")], range=3660, xf="date", note="Sıfırın üstü, uzun dönem ortalamasından sıkı koşullar demektir."), grafik("Fed bilançosu", [cizgi("USBS", "Toplam varlıklar", renk=1)], f="big", range=0, xf="date", note="Dolar"))]


CIZ = {"ozet": _ozet, "enf": _enf, "faiz": _faiz, "rezerv": _rezerv, "dis": _dis, "buyume": _buyume, "kredi": _kredi, "butce": _butce, "dunya": _dunya}


# --- seri ayrıntısı ----------------------------------------------------------------------------------------------------
KAYNAK = {"evds": "TCMB EVDS", "fred": "FRED", "wb": "Dünya Bankası", "imf": "IMF", "bist": "Borsa İstanbul"}
ISLEM = {"yoy": "yıllık değişim", "mom": "önceki döneme göre değişim", "sum12": "son 12 ayın toplamı"}


def _kaynak(src: str) -> tuple:
    """Künyenin kaynak satırı: kurum ve oradaki kod; hesaplanan seride hangi serilerden çıktığı."""
    a, _, b = src.partition(":")
    if not src.startswith("="):
        return KAYNAK.get(a, a), "str", f"oradaki kodu {b}" if a != "bist" else "", "", f"EVDS {b}" if a == "evds" else ""
    ad = lambda k: (series.CAT.get(k) or {}).get("name") or (M.bilgi(k)["name"] if k in M.SANAL or k in M.EK else (inst.get("FX:" + k) or {}).get("name") or k)
    m = re.match(r"(yoy|mom|sum12)\((.+)\)$", src[1:])
    if m:
        return f"{ad(m.group(2))} serisinden: {ISLEM[m.group(1)]}", "str", "hesaplanır"
    if ";" in src or src[1:] in series.CAT or src[1:] in M.EK:
        return " · ".join(ad(k.strip()) for k in src[1:].split(";")), "str", "bu seriden hesaplanır" if ";" not in src else "bu serilerden hesaplanır"
    ara = {"-": " − ", "/": " ÷ ", "*": " × ", "+": " + "}
    return "".join(ad(x) if x[0].isalpha() else ara.get(x, x) for x in re.findall(r"[A-Z][A-Z0-9_.]*|\d+|.", src[1:])), "str", "hesaplanır"


@detail("MAC")
def mac_des(c):
    return seri(c, c.code)


def seri(c, k: str):
    x = M.coz(k)
    u, f = x["birim"], x["f"]
    d, v = x["al"]()
    if not d:
        raise NoData(f"{x['ad']} için kayıt yok", "Seri kaynakta boş ya da yayımı durmuş olabilir.")
    c.title, c.sub = x["ad"], ""
    s = M.bilgi(k)
    akim = any(q < 0 for q in v) and u not in ("%", "puan")
    ops = [(a, b) for a, b in M.DONUSUM if not (a == "k" and f == "Y") and not (a in ("t", "o") and f in ("Y", "I", "G", "H")) and not (a == "t" and not akim and u in ("%", "endeks", "puan", ""))
           and not (a == "r" and not (u == "TL" or u in M.OLCEK and "TL" in u or u == "%" and _nominal(s)))]
    ad = {"a": {"A": "Aylık", "C": "Çeyreklik", "H": "Haftalık", "I": "Günlük", "G": "Günlük", "Y": "Yıllık"}[f] + " değişim", "f": {"A": "Aylık", "C": "Çeyreklik", "H": "Haftalık", "I": "Günlük", "G": "Günlük", "Y": "Yıllık"}[f] + " fark"}
    t = c.opt("t", "Gösterim", [(a, ad.get(a, b)) for a, b in ops if not (a == "f" and u in ("%", "puan"))], "d")
    o = M.ozet(d, v, f, u)
    dd, vv, uu, ek = M.donustur(d, v, t, f, u, series.cpi_daily() if t == "r" else None)
    kat, bad, bf = M.birim(uu, max(abs(q) for q in v) >= 1e5)
    yk = lambda z: M.yaz(z, u)
    cs = [("Son değer", yk(o["v"]), "str", donem(o["d"], f, True), "str")]
    if o["prev"] is not None:
        cs.append(("Önceki", yk(o["prev"]), "str", f"{donem(o['prev_d'], f)} · fark {fark(o['v'], o['prev'], u, akim)}", "str"))
    if o["y"] is not None:
        cs.append(("Geçen yıl", yk(o["y"]), "str", f"fark {fark(o['v'], o['y'], u, akim)}", "str"))
    if o["yuzde"] is not None:
        bu = "%" if o["taban"] == "y" else u
        cs.append(("5 yıldaki yeri", f"{o['yuzde']:.0f} / 100", "str", "yıllık değişimin sırası" if o["taban"] == "y" else "0 en düşük, 100 en yüksek", "str", "Son değerin beş yıllık dağılımdaki sırası" + (". Hep büyüyen bir seri olduğu için yıllık değişimi sıralanır" if o["taban"] == "y" else "")))
        cs.append(("5 yılın aralığı", _aralik(o["min5"], o["max5"], bu), "str", "yıllık değişim" if o["taban"] == "y" else None, "str"))
    if abs(o["seri"]) > 1:
        cs.append(("Yön", f"{abs(o['seri'])} {M.SURE[f]} {'yükseliyor' if o['seri'] > 0 else 'düşüyor'}", "str"))
    yak = [q for q in M.tr_takvim(cal.today(), ileri(60), bekle=False)[0] if q["seri"] and (q["ts"] > time.time() or not q["saat"]) and k in _ailesi(q["seri"])]
    if yak:
        q = yak[0]
        cs.append(("Sonraki açıklama", tr.day(_gunu(q)), "str", f"{q['donem']}" + (f", saat {S.hm(q['ts'])}" if q["saat"] else ""), "str", f"{q['kurum']} · {q['ad']}", "ECO"))
    out = [U.tiles(cs)]
    if _eski(o["d"], f):
        c.warn(f"Bu serinin son gözlemi {donem(o['d'], f, True)}. Kaynak güncellemeyi durdurmuş olabilir.")
    hist = akim and t in ("d", "f", "a") or t in ("a", "f") and f in ("A", "C") and len(dd) < 700
    td, tv = U.thin(dd, [q * kat for q in vv], 1500) if not hist else (dd[-600:], [q * kat for q in vv][-600:])
    q5 = [z for y, z in zip(dd, vv) if y >= M._geri(dd[-1], 5)] if dd else []
    out.append(U.line(x["ad"] + (f": {ek}" if ek else ""), [U.series(x["ad"], td, tv, color=1, kind="hist" if hist else "area" if not any(z < 0 for z in tv) else "line")], f=bf if uu != "ss" else "n2", h=320, range=1827 if f in "AC" else 1096 if f in "IGH" else 0, xf="ym" if f == "A" else "date",
                      refs=([(0, "")] if any(z < 0 for z in tv) else []) + ([(stats.mean(q5) * kat, "5 yıl ortalaması")] if len(q5) > 20 and (uu in ("%", "puan", "ss") or akim) else []), log=not hist and all(z > 0 for z in tv) and uu not in ("%", "puan"), dec=2 if bf in ("pc", "n2") else None, note=" · ".join(z for z in (x.get("not"), f"Birim: {bad}" if bad and bad != "%" else "") if z)))
    n = 400 if f in ("I", "G") else len(d)
    ya = dict(zip(*M.donustur(d, v, "y", f, u)[:2])) if f != "Y" else {}
    kt = M.birim(u, max(abs(q) for q in v) >= 1e5)
    rows = [{"d": donem(d[i], f), "v": v[i] * kt[0], "a": fark(v[i], v[i - 1], u, akim) if M.donem_once(d, i, f) == i - 1 else None, "y": (M.yaz(ya[d[i]], "puan", True) if u in ("%", "puan") else tr.pct(ya[d[i]], 1, True) if all(z > 0 for z in v) else M.yaz(ya[d[i]], u, True)) if d[i] in ya else None} for i in range(len(d) - 1, max(-1, len(d) - 1 - n), -1)]
    tb = U.table("Son değerler", [U.col("d", "Dönem"), U.col("v", kt[1] if kt[1] not in ("%", "") else "Değer", kt[2], dec=2 if kt[2] in ("pc", "n2") else None), U.col("a", ad["a"], al="r"), U.col("y", "Yıllık değişim", al="r")], rows, nosort=True, search=False, limit=18)
    sr = M.mdb.row("SELECT updated FROM series WHERE id=?", s["id"]) or {}
    kn = U.kv("Künye", [("Kod", k, "str"), ("Kaynak", *_kaynak(s["src"])), ("Frekans", series.FREQ[f], "str"), ("Birim", u or "bilinmiyor", "str"), ("Grup", s["grp"] or None, "str"), ("İlk gözlem", donem(d[0], f, True), "str"), ("Gözlem sayısı", len(d), "int"), ("Son denetim", sr.get("updated"), "dt"),
                        ("Başka serilerle çiz", f"SERI {k}", "str", "Dönüşüm, kıyas, gecikmeli ilişki", "", f"SERI {k}")] + ([("Beklentilerle kıyas", "ECFC isabet", "str", "", "", "ECFC isabet")] if k in ("TUFE", "TUFE.Y", "TUFE.M", "POLITIKA", "BEK12", "BEKFAIZ12", "BEKKUR12") else []) + [("Göstergelerin tümü", "MAC", "str", "", "", "MAC")], cols=2)
    hr = _ay_haritasi(k, "Aylara göre " + ("aylık değişim" if u not in ("%", "puan") and not akim else "değerler")) if f == "A" else _yil_tablosu(d, v, f, u)
    out.append(U.row({"t": "stack", "blocks": [b for b in (hr, kn) if b]}, tb, w=(3, 2)))
    il = _ilgili(k, s["grp"])
    if il:
        M.hazirla(M.kokler(il))
        out.append(gosterge_tablosu("İlgili seriler", il, grup=False))
    kaynak(c, KAYNAK.get(s["src"].split(":")[0], "TCMB EVDS" if s["grp"] not in ("ABD", "Avrupa") else "FRED"), d[-1], f)
    return [b for b in out if b]


def _aralik(a: float, b: float, u: str) -> str:
    """'−934,5 … 265,6 mr TL': ortak ek bir kez yazılır."""
    x, y = M.yaz(a, u), M.yaz(b, u)
    ek = y[len(y.split(" ")[0]):]
    return f"{x[:-len(ek)] if ek and x.endswith(ek) else x} … {y}"


def _nominal(s: dict) -> bool:
    """Enflasyondan arındırılması anlamlı olan oranlar: nominal faiz ve nominal büyüme."""
    ad = tr.fold(s["name"])
    return s["grp"] not in ("Enflasyon", "Büyüme", "Bütçe", "Dış denge", "ABD", "Avrupa") and "reel" not in ad and any(k in ad for k in ("faiz", "tlref", "repo", "kredi buyumesi", "m2", "konut fiyat", "kira", "fonlama")) and "enflasyon" not in ad


def _yil_tablosu(d: List[int], v: List[float], f: str, u: str) -> Optional[dict]:
    """Aylık olmayan serinin yıllara göre özeti."""
    g: Dict[int, List[float]] = {}
    for x, y in zip(d, v):
        g.setdefault(x // 10000, []).append(y)
    if f == "Y" or len(g) < 2:
        return None
    kat, ad, bf = M.birim(u, max(abs(q) for q in v) >= 1e5)
    akim = any(x < 0 for x in v) and u not in ("%", "puan")
    rs = [{"y": y, "o": stats.mean(q) * kat, "a": min(q) * kat, "b": max(q) * kat, "s": q[-1] * kat, "t": sum(q) * kat if akim else None} for y, q in sorted(g.items(), reverse=True)]
    return U.table("Yıllara göre" + (f", {ad}" if ad and ad != "%" else ""), [U.col("y", "Yıl", "str", al="l")] + ([U.col("t", "Toplam", bf)] if akim else []) + [U.col("o", "Ortalama", bf, dec=2 if bf in ("pc", "n2") else None), U.col("a", "En düşük", bf, dec=2 if bf in ("pc", "n2") else None), U.col("b", "En yüksek", bf, dec=2 if bf in ("pc", "n2") else None), U.col("s", "Son", bf, dec=2 if bf in ("pc", "n2") else None, tip="Yılın son gözlemi")], rs, nosort=True, search=False, limit=12)


def _ailesi(k: str) -> set:
    """Aynı bültenle yenilenen kodlar: TUFE, TUFE.Y, TUFE.M"""
    b = k.split(".")[0] if not k.startswith(("TP.", "YAB.")) else k
    aile = {"TUFE": ("TUFEB", "TUFEC", "GIDA", "HIZMET", "KIRA"), "REZBRUT": ("REZALTIN", "REZDOVIZ"), "CARI": ("CARI12", "MALDENGE", "NHN", "CARICEK", "CARICEK12", "ALTINNET", "ENERJINET"), "KREDI": ("KREDI.T", "TAKIP", "MEVTL", "MEVYP", "MEVYPG", "M2", "KREDI13", "TAKIPORAN", "MEVTLPAY"), "BUTCE": ("BUTCEFD", "BUTCE12", "BUTCER"),
            "DISTIC": ("IHRACAT", "ITHALAT", "DISTIC12"), "ISSIZLIK": ("ISTIHDAM",), "SANAYI": ("SANAYITA",), "PERAKENDE": ("PERAKENDETA",), "KONUT": ("KONUTIST", "KONUTR"), "MEVDUAT": ("MEVDUAT1A", "MEVDUAT3A", "MEVDUAT6A", "MEVDUAT12A", "MEVDUATUSD"), "KRTICARI": ("KRIHTIYAC", "KRTASIT", "KRKONUT"), "YAB.HISSE.N": ("YAB.HISSE",), "YAB.DIBS.N": ("YAB.DIBS",), "BEK12": ("BEKYS", "BEKGY", "BEK24", "BEKFAIZ1", "BEKFAIZYS", "BEKFAIZ12", "BEKKURYS", "BEKKUR12", "BEKBUY", "BEKBUYGY", "BEKAY", "BEK5Y")}
    ks = {k, b} | set(aile.get(b, ())) | set(aile.get(k, ()))
    return ks | {q + e for q in ks for e in (".Y", ".M")}


def _ilgili(k: str, grp: str) -> List[str]:
    for b in ("enf", "faiz", "rezerv", "dis", "buyume", "kredi", "butce", "dunya"):
        for g, q in TABLO[b]:
            if q == k:
                return [z for h, z in TABLO[b] if h == g and z != k][:10] or [z for _, z in TABLO[b] if z != k][:8]
    kok = k.split(".")[0]
    xs = [s["id"] for s in series.CAT.values() if s["grp"] == grp and s["id"] != k]
    return sorted(xs, key=lambda z: (not z.startswith(kok), series.CAT[z]["ord"]))[:8]


# --- ECO ----------------------------------------------------------------------------------------------------------------
YER = [("", "Hepsi"), ("TRY", "Türkiye"), ("USD", "ABD"), ("EUR", "Avro Bölgesi"), ("GBP", "İngiltere"), ("JPY", "Japonya"), ("CNY", "Çin"), ("x", "Diğer")]
ONEM = {3: ("yüksek", "hot"), 2: ("orta", ""), 1: ("düşük", "mute"), 0: ("tatil", "mute")}
FF = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}
HAFTA_GUN = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def _hafta_adi(p: int, bu: int) -> str:
    a = tr.to_date(p)
    b = a + dt.timedelta(days=6)
    t = f"{a.day}–{b.day} {tr.AY[b.month - 1]}" if a.month == b.month else f"{a.day} {tr.AY[a.month - 1]} – {b.day} {tr.AY[b.month - 1]}"
    n = (a - tr.to_date(bu)).days // 7
    return ({0: "Bu hafta", 1: "Gelecek hafta", -1: "Geçen hafta"}.get(n, "") + f" ({t})").strip() if -2 < n < 2 else t + (f" {b.year}" if b.year != cal.date().year else "")


def _gun_adi(d: int) -> str:
    q, b = tr.to_date(d), S.yerel().date()
    return f"{HAFTA_GUN[q.weekday()]}, {q.day} {tr.AYLAR[q.month - 1]}" + {0: " · bugün", 1: " · yarın", -1: " · dün"}.get((q - b).days, "")


def _kalan(ts: float) -> str:
    """'3 saat sonra', '2 gün sonra'"""
    s = max(0, ts - time.time())
    return f"{round(s / 60)} dakika sonra" if s < 5400 else f"{round(s / 3600)} saat sonra" if s < 36 * 3600 else f"{round(s / 86400)} gün sonra"


def _dunya_olay(x: dict, soz: dict) -> dict:
    ad, ok = M.olay_adi(x["title"], soz["olay"])
    fr = soz["abd"].get(x["title"]) if x["ccy"] == "USD" else None
    _, y = M.surpriz(x.get("actual"), x.get("forecast"))
    at = M.olay_sayi(x.get("actual"))[1]
    return {"ts": x["ts"], "d": S.gun(x["ts"]) if x["impact"] != "Holiday" else tr.ymd(dt.datetime.fromtimestamp(x["ts"], cal.TZ)), "saat": x["impact"] != "Holiday", "ccy": x["ccy"], "yer": x["country"], "ad": ad, "oz": x["title"] if ok else "", "onem": FF.get(x["impact"], 1), "cmd": f"SERI FRED.{fr[0]}" if fr else "", "url": "",
            "a": at, "an": ("FRED" + ("; açıklamadan sonra güncellenmiş olabilir" if x.get("alate") else "")) if at and x.get("asrc") else "", "b": M.olay_sayi(x.get("forecast"))[1], "p": M.olay_sayi(x.get("previous"))[1], "s": y}


def _tr_olay(x: dict) -> dict:
    z = M.tr_deger(x)
    u = z["u"]
    yz = lambda v: M.yaz(v, u) if v is not None else ""
    f = z["a"] - z["b"] if z["a"] is not None and z["b"] is not None else None
    return {"ts": x["ts"], "d": _gunu(x), "saat": x["saat"], "ccy": "TRY", "yer": "Türkiye", "ad": x["ad"] + (f" ({x['donem']})" if x["donem"] else ""), "oz": f"{x['kurum']} · {x.get('tam') or 'önem derecesini bu terminal verir'}", "onem": x["onem"], "cmd": f"MAC {x['seri']}" if x["seri"] else "", "url": x["url"],
            "a": yz(z["a"]), "an": "Serinin bugünkü değeri; açıklandıktan sonra revize edilmiş olabilir" if z["a"] is not None else "", "b": yz(z["b"]), "p": yz(z["p"]), "s": "" if f is None else "= beklenti" if abs(f) < 0.005 else f"{'▲' if f > 0 else '▼'} {tr.fmt(abs(f), 2)} puan"}


def siradaki(c, n: int = 12, onem: int = 2) -> List[dict]:
    """Şu andan sonraki önemli açıklamalar, dünya ve Türkiye birlikte; ECO ekranındaki satırların aynısı."""
    bu, now = M.pazartesi(cal.today()), time.time()
    try:
        M.takvim_kaydet(c.cached("takvim", 3600, news.calendar_week, "ForexFactory", max_age=8 * 86400, wait=2.5))
    except FetchError as e:
        c.warn(f"Dünya takvimi yenilenemedi: {e.message()}")
    soz = M.sozluk()
    xs = [_dunya_olay(x, soz) for x in M.takvim_hafta(bu)[0]] + [_tr_olay(x) for x in M.tr_takvim(bu, tr.ymd(tr.to_date(bu) + dt.timedelta(days=20)), bekle=False)[0]]
    return sorted((x for x in xs if x["saat"] and x["ts"] > now and x["onem"] >= onem), key=lambda x: (x["ts"], -x["onem"]))[:n]


@fn("ECO", "Ekonomik takvim", "Makro", alias=("EKOTAKVIM", "VERITAKVIMI"), topics=("snap",), refresh=300, ex="ECO Türkiye",
    desc="Türkiye ve dünyada haftanın veri açıklamaları: beklenti, önceki, gerçekleşen ve sürpriz. Geçmiş haftalar, resmî Türkiye yayın takvimi")
def eco(c):
    bu = M.pazartesi(cal.today())
    ek = lambda n: tr.ymd(tr.to_date(bu) + dt.timedelta(days=7 * n))
    try:
        M.takvim_kaydet(c.cached("takvim", 3600, news.calendar_week, "ForexFactory", max_age=8 * 86400, wait=5))
    except FetchError as e:
        c.warn(f"Dünya takvimi yenilenemedi: {e.message()}")
    kayit = M.takvim_haftalari()
    hs = sorted(set([ek(i) for i in range(4, -27, -1)] + [p for p in kayit if p <= ek(4)][:60]), reverse=True)
    g = c.p.get("h") or next((a for a in c.args if re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$", a)), None)
    if g and g not in map(str, hs):                          # listede olmayan hafta: ECO 15.01.2024
        try:
            q = M.pazartesi(tr.ymd(g))
        except ValueError:
            raise UserError(f"“{g}” tarih değil", hint="Örnek: ECO 15.01.2024")
        if not 20150101 <= q <= ek(52):
            raise UserError("Takvim 2015'ten bir yıl sonrasına kadar açılır", hint="Örnek: ECO 15.01.2024")
        c.args = [a for a in c.args if a != g]
        c.p["h"] = str(q)
        hs = sorted({*hs, q}, reverse=True)
    yer = c.opt("u", "Ülke", YER, "")
    on = int(c.opt("i", "Önem", [("2", "Orta ve yüksek"), ("3", "Yalnız yüksek"), ("1", "Hepsi")], "2"))
    p = int(c.opt("h", "Hafta", [(str(q), _hafta_adi(q, bu)) for q in hs], str(bu), kind="select"))
    son = tr.ymd(tr.to_date(p) + dt.timedelta(days=6))
    if p <= bu:
        r = cache.read(f"takvimfred:{p}")
        if not r or time.time() - r[1] > 3600 and time.time() - r[1] < 40 * 86400 and p >= ek(-2):
            M.arkada(f"takvimfred:{p}", lambda: M.takvim_tamamla(p))
    soz = M.sozluk()
    dn, _ = M.takvim_hafta(p)
    xs = [_dunya_olay(x, soz) for x in dn]
    M.hazirla(M.kokler([y["seri"] for q in soz["yayin"].values() for y in q if y["seri"]] + ["BEKAY", "BEKFAIZ1"]))
    tk, sorun = M.tr_takvim(p, son, hepsi=on == 1, bekle=False)
    xs = sorted(xs + [_tr_olay(x) for x in tk], key=lambda x: (x["d"], x["saat"], x["ts"], -x["onem"], x["yer"]))
    bilinen = {q for q, _ in YER[1:-1]}
    sec = [x for x in xs if not yer or x["ccy"] == yer or yer == "x" and x["ccy"] not in bilinen]
    gor = [x for x in sec if x["onem"] >= on or x["onem"] == 0 and (on == 1 or yer)]
    now = time.time()
    sira = next((x for x in gor if x["ts"] > now and x["saat"]), None)
    rs = []
    for x in gor:
        ad = U.cell(x["ad"], x["oz"], cmd=x["cmd"]) if x["cmd"] else U.cell(x["ad"], x["oz"], url=x["url"]) if x["url"] else U.cell(x["ad"], x["oz"])
        rs.append({"g": _gun_adi(x["d"]), "saat": x["ts"] if x["saat"] else None, "yer": x["yer"], "ad": ad, "onem": U.cell(ONEM[x["onem"]][0], c=ONEM[x["onem"]][1]), "a": U.cell(x["a"], x["an"]) if x["a"] else None, "b": x["b"] or None, "p": x["p"] or None, "s": x["s"] or None, **({"_s": "hl"} if x is sira else {}), **({"_cmd": x["cmd"]} if x["cmd"] else {})})
    gizli = len(sec) - len(gor)
    notlar = [f"{gizli} düşük önemli olay gizli." if gizli and on > 1 else "", "Sürpriz, gerçekleşen eksi beklentidir; iyi ya da kötü demek değildir.", "Gerçekleşenler serinin bugünkü hâlidir; ilk açıklanan sayı sonradan revize edilmiş olabilir." if p < bu else ""]
    if not dn and yer != "TRY":
        c.warn("Dünya takvimi kaynakta yalnız içinde bulunulan hafta için yayımlanıyor; bu hafta için yalnız Türkiye yayınları var." if p > bu else f"Bu haftanın dünya takvimi yerelde yok: kayıt {tr.day(kayit[-1]) if kayit else 'bugün'} haftasında başladı.")
    for q in sorun:
        if q.startswith("TCMB faiz kararı"):
            notlar.append(q)
        else:
            c.warn(q)
    c.title, c.sub = "Ekonomik takvim", _hafta_adi(p, bu)
    out = []
    if p == bu:
        e = ev.ev()
        kc = "TRY" if e.bist else e.ccy
        trs = next((x for x in xs if x["ccy"] == kc and x["ts"] > now and x["onem"] > 1), None)
        if not trs and e.bist:
            y = next((x for x in M.tr_takvim(ek(1), ek(6), bekle=False)[0] if x["onem"] > 1), None)
            trs = _tr_olay(y) if y else None
        yk = next((x for x in xs if x["ts"] > now and x["onem"] == 3 and x["ccy"] != kc), None) or next((x for x in xs if x["ts"] > now and x["onem"] == 2 and x["ccy"] != kc), None)
        km = lambda x, ad: (ad, tr.day(x["d"]) + (f" {S.hm(x['ts'])}" if x["saat"] else ""), "str", f"{x['yer'] + ': ' if x['ccy'] != kc else ''}{x['ad']}", "str", _kalan(x["ts"]), x["cmd"] or None) if x else None
        sp = [x["s"][0] for x in gor if x["s"]]
        out.append(U.tiles([km(yk, "Dünyada sıradaki"), km(trs, "Türkiye'de sıradaki" if e.bist else "Kendi ülkende sıradaki"), ("Bu hafta kalan", sum(1 for x in xs if x["ts"] > now and x["onem"] == 3), "int", f"yüksek önemli · {sum(1 for x in xs if x['ts'] > now and x['onem'] == 2)} orta", "str"),
                            ("Beklentiye göre", f"▲ {sp.count('▲')} · ▼ {sp.count('▼')} · = {sp.count('=')}", "str", "açıklananlar: üstünde, altında, aynı", "str", "Listedeki olaylardan beklentisi ve gerçekleşeni bilinenler") if sp else None]))
    out.append(U.table("Açıklamalar", [U.col("saat", "Saat", "time", al="l", tip=f"{S.yer()} saatiyle"), U.col("yer", "Ülke"), U.col("ad", "Olay", w="wide"), U.col("onem", "Önem", nm=True), U.col("a", "Gerçekleşen", al="r", tip="Takvimin kaynağı sonucu vermez. Türkiye verileri TCMB ve TÜİK, ABD verileri FRED serilerinden doldurulur; seride olmayan boş kalır"), U.col("b", "Beklenti", al="r", tip="Açıklamadan önceki uzman tahmini"), U.col("p", "Önceki", al="r", tip="Bir önceki dönemin değeri"), U.col("s", "Sürpriz", al="r", tip="Gerçekleşen eksi beklenti")], rs, group="g", nosort=True, search=len(rs) > 40, limit=200, empty="Bu süzgeçte açıklama yok", note=" ".join(x for x in notlar if x)))
    if yer == "TRY" or not yer and ev.ev().bist:
        a = max(ek(1), tr.ymd(tr.to_date(son) + dt.timedelta(days=1)))
        yak, eksik = M.tr_takvim(a, tr.ymd(tr.to_date(a) + dt.timedelta(days=45)), bekle=False)
        yak = [x for x in yak if x["onem"] >= on]
        t = _yaklasan(yak, 60, "Türkiye'de sonraki haftalar", "TÜİK ve TCMB saatleri resmî veri yayımlama takvimindendir; faiz kararı ve rapor günleri TCMB'nin duyurduğu takvimden." + "".join(f" {q}" + ("" if q.endswith(".") else ".") for q in eksik if not q.startswith("TCMB faiz kararı")), limit=20)
        out.append(t or (U.note("Türkiye'de sonraki haftalar: " + " ".join(eksik)) if eksik else None))
    out.append(U.kv("Bu ekranda nereden ne geliyor", [("Dünya takvimi", "ForexFactory", "str", "Haftalık liste her açılışta yerele de kaydedilir; geçmiş haftalar bu kayıttan gelir"), ("ABD gerçekleşenleri", "FRED", "str", "Takvim kaynağı gerçekleşen değeri vermiyor; ABD verileri FRED serilerinden hesaplanır, öteki ülkelerde sütun boş kalır"), ("Türkiye", "TÜİK, TCMB", "str", "Beklenti, TCMB Piyasa Katılımcıları Anketi'ndendir. Türkiye takvimi 2015'e kadar geriye açılır"),
                                                             ("Eski bir hafta (Türkiye)", "ECO 15.01.2024", "str", "O haftanın içindeki herhangi bir günü yaz", "", "ECO 15.01.2024 Türkiye"), ("Şirket takvimi", "CACS", "str", "Temettü, sermaye artırımı ve genel kurullar", "", "CACS"), ("Beklentiler ne kadar tuttu", "ECFC isabet", "str", "", "", "ECFC isabet"), ("Faiz kararlarından ne bekleniyor", "WIRP", "str", "Fed, ECB, İngiltere Merkez Bankası ve TCMB, toplantı toplantı", "", "WIRP"), ("Türkiye göstergeleri", "MAC", "str", "", "", "MAC")], cols=3))
    c.src("Resmî İstatistik Programı")
    return [x for x in out if x]


# --- ECST ---------------------------------------------------------------------------------------------------------------
ANA = ("NGDP_RPCH", "PCPIEPCH", "LUR", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "NGDPDPC", "NGDPD")
IMF_NOT = "Bu yıl ve sonrası IMF öngörüsüdür; bazı ülkelerde önceki yıl da tahmindir."


def _imf(c, inds: Sequence[str]) -> dict:
    v, eksik = M.imf_hepsi(inds)
    if not v:
        raise NoData("IMF ülke verisi henüz alınmadı", "Arka planda iniyor; gelince ekran kendiliğinden açılır. Uzun sürerse kaynağa ulaşılamıyor demektir.")
    if eksik:
        c.warn("Bazı göstergeler alınıyor: " + ", ".join(M.IMF[i][1] for i in eksik))
    f = max((mdb.val("SELECT fetched FROM kv WHERE k=?", "imf:" + i) or 0 for i in v), default=0)
    c.src("IMF WEO", fetched=f or None)
    return v


def _sira(q: dict, u: str, ulkeler: Sequence[str], y: int) -> Optional[tuple]:
    """(sıra, ülke sayısı, medyan): büyükten küçüğe."""
    w = {k: q[k][y] for k in ulkeler if y in q.get(k, {})}
    if u not in w or len(w) < 5:
        return None
    return 1 + sum(1 for x in w.values() if x > w[u]), len(w), med(w.values())


def _yil_cizgi(ad: str, q: dict, a: int, b: int, renk: int) -> Optional[dict]:
    """Yıllık IMF serisi; içinde bulunulan yıl ve sonrası öngörüdür, kesik çizilir."""
    ys = [y for y in sorted(q) if a <= y <= b]
    return U.series(ad, [y * 10000 + 101 for y in ys], [q[y] for y in ys], color=renk, slack=400, fc=(cal.today() // 10000 - 1) * 10000 + 101) if ys else None


EK_BIRIM = {"NGDPDPC": " $", "PPPPC": " $", "NGDPD": " mr $", "LP": " mn"}      # IMF tutarlarının ekrandaki birimi
yalin = lambda i: re.sub(r",? (mr \$|\$|mn)$", "", M.IMF[i][1])                  # birim sayının yanına yazılınca adda yinelenmez


def _imf_yaz(i: str, x: float) -> str:
    f = M.IMF[i][3]
    return tr.pct(x, 1) if f in ("pct", "pc") else tr.fmt(x, 1 if f == "n1" else 0) + EK_BIRIM.get(i, "")


WB_TIP = {"SI.POV.GINI": "0: herkesin geliri eşit, 100: bütün gelir tek kişide", "FI.RES.TOTL.MO": "Merkez bankası rezervinin kaç aylık ithalatı karşıladığı", "NY.GNS.ICTR.ZS": "Milli gelirden tüketim çıkınca kalan"}


@fn("ECST", "Ülke verisi", "Makro", topics=("snap",), ex="ECST Brezilya",
    desc="Bir ülkenin büyüme, enflasyon, borç, cari denge ve gelir geçmişi ile IMF öngörüleri; ülke kıyas tablosu, sıralama ve saçılım")
def ecst(c):
    g = c.opt("v", "Görünüm", [("u", "Ülke"), ("k", "Kıyas"), ("s", "Saçılım")], "u")
    if g == "k":
        return _kiyas(c)
    if g == "s":
        return _sacilim(c)
    yazi = c.p.get("u") or " ".join(c.args)
    ulke = M.ulke_bul(yazi) if yazi else "TUR"
    if not ulke:
        raise UserError(f"“{yazi}” adlı ülke bulunamadı", 404, "Türkçe adı ya da üç harfli kodu yaz: ECST Brezilya · ECST BRA · Bütün liste: ECST kıyas")
    c.p["u"] = ulke
    v = _imf(c, list(M.IMF))
    c.opt("u", "Ülke", sorted(((k, a) for k, a in M.ULKE.items() if k in v.get("NGDP_RPCH", M.ULKE) or k == ulke), key=lambda x: tr.fold(x[1])), "TUR", kind="select")
    yil, ad = cal.today() // 10000, M.ULKE[ulke]
    c.title, c.sub = ad, "ülke verisi"
    grup = M.GRUP["g"][1]
    t = []
    for i in ANA:
        q = v.get(i, {}).get(ulke, {})
        if yil not in q:
            continue
        a, _, _, f = M.IMF[i]
        r = _sira(v[i], ulke, grup, yil) if ulke in grup else _sira(v[i], ulke, list(M.ULKE), yil)
        yz = lambda x: _imf_yaz(i, x)
        t.append((yalin(i) + f" {yil}", yz(q[yil]), "str", " · ".join(x for x in ("öngörü", f"{yil - 1}: {yz(q[yil - 1])}" if yil - 1 in q else "", f"sıra {r[0]}/{r[1]}" if r else "") if x), "str", f"{a}, IMF öngörüsü. Sıra, büyükten küçüğe; {'G20 ve gelişen ülkeler' if ulke in grup else 'bütün ülkeler'} arasında" + (f". Medyan {yz(r[2])}" if r else ""), f"ECST v=k g={i}"))
    if not t:
        raise NoData(f"IMF'de {ad} için {yil} verisi yok")
    out = [U.tiles(t[:8])]
    kv = yil - 25
    gr = []
    for i, ref in (("NGDP_RPCH", 0), ("PCPIEPCH", None), ("GGXWDG_NGDP", None), ("GGXCNL_NGDP", 0), ("BCA_NGDPD", 0), ("LUR", None), ("NGDPDPC", None), ("PPPPC", None)):
        q = v.get(i, {})
        if not q.get(ulke):
            continue
        son = max(q[ulke])
        ort = {y: med(q[k][y] for k in M.EMSAL if k != ulke and y in q.get(k, {})) for y in range(kv, son + 1)}
        ss = [_yil_cizgi(ad, q[ulke], kv, son, 1), _yil_cizgi("Gelişen emsaller, medyan", {y: x for y, x in ort.items() if x is not None}, kv, son, 2)]
        if i in ("NGDP_RPCH", "PCPIEPCH"):
            ss.append(_yil_cizgi("Dünya", q.get("WEOWORLD", {}), kv, son, 3))
        gr.append(grafik(M.IMF[i][0], ss, f="pc" if M.IMF[i][2] == "%" else "n0", range=0, xf="ym", dec=1, refs=[(0, "")] if ref == 0 else [], ranges=False, note=f"Kesik çizgi IMF öngörüsü: {yil} ve sonrası."))
    gr = [x for x in gr if x]
    out += [cift(*gr[k:k + 2]) for k in range(0, len(gr), 2)]
    ys = list(range(yil - 7, yil)) + [y for y in range(yil, yil + 6) if y in v.get("NGDP_RPCH", {}).get(ulke, {})]
    rs = []
    for i, (a, _, _, f) in M.IMF.items():
        q = v.get(i, {}).get(ulke, {})
        if q:
            rs.append(dict({"ad": U.cell(a, cmd=f"ECST v=k g={i}")}, **{str(y): {"v": q[y], "f": "pc" if f == "pct" else f} if y in q else None for y in ys}))
    out.append(U.table(f"{ad}: göstergeler ve öngörüler", [U.col("ad", "Gösterge", w="wide")] + [U.col(str(y), f"{y}{'ö' if y >= yil else ''}", "pc", dec=1) for y in ys], rs, nosort=True, search=False, note=f"ö: öngörü. {IMF_NOT} Kaynak yılda iki kez, nisan ve ekimde yenilenir."))
    w = M.wb(ulke)
    if w:
        rs = []
        for i, (a, u, f) in M.WB.items():
            q = w.get(i) or []
            if q:
                m = dict((y, x) for y, x in q)
                o = m.get(q[-1][0] - 10)
                rs.append({"ad": U.cell(a, WB_TIP.get(i, "")), "y": str(q[-1][0]), "v": {"v": q[-1][1], "f": f}, "o": {"v": o, "f": f} if o is not None else None, "mn": {"v": min(x for _, x in q), "f": f}, "mx": {"v": max(x for _, x in q), "f": f}, "s": U.thin([y for y, _ in q], [x for _, x in q], 60)[1], "_cmd": f"SERI WB.{ulke}.{i}"})
        out.append(U.table("Yapısal göstergeler", [U.col("ad", "Gösterge", w="wide"), U.col("v", "Son", "pc", dec=1), U.col("y", "Yıl"), U.col("o", "10 yıl önce", "pc", dec=1), U.col("mn", "En düşük", "pc", dec=1), U.col("mx", "En yüksek", "pc", dec=1), U.col("s", "Eğilim", "spark")], rs, nosort=True, search=False, note="Dünya Bankası; en düşük ve en yüksek son 40 yıl içindir. Bu göstergeler bir iki yıl geriden gelir."))
        c.src("Dünya Bankası")
    elif w is None:
        c.warn("Dünya Bankası göstergeleri alınıyor; hazır olunca eklenir.")
    if ulke == "TUR":
        out.append(U.kv("Daha sık yenilenen Türkiye verisi", [("Aylık ve haftalık göstergeler", "MAC", "str", "", "", "MAC"), ("IMF, anket ve piyasa beklentileri", "ECFC", "str", "", "", "ECFC"), ("Emsallerle tablo", "ECST kıyas", "str", "", "", "ECST kıyas")], cols=3))
    return [x for x in out if x]


def _grup_sec(c) -> tuple:
    g = c.opt("grup", "Ülkeler", [(k, a) for k, (a, _) in M.GRUP.items()], "g")
    return g, M.GRUP[g][1]


def _kiyas(c):
    yil = cal.today() // 10000
    grup, ulkeler = _grup_sec(c)
    v = _imf(c, list(M.IMF))
    son = max(y for q in v.values() for y in q.get("TUR", {yil: 0}))
    y = int(c.opt("y", "Yıl", [(str(k), f"{k}{' (öngörü)' if k >= yil else ''}") for k in range(son, yil - 21, -1)], str(yil), kind="select"))
    ga = [i for i in M.IMF if i in v]
    gs = c.opt("g", "Sıralama grafiği", [(i, M.IMF[i][1]) for i in ga], "PCPIEPCH" if "PCPIEPCH" in v else ga[0], kind="select")
    c.title, c.sub = "Ülke kıyası", f"{M.GRUP[grup][0]}, {y}" + (" öngörüsü" if y >= yil else "")
    deg = lambda i, k: v.get(i, {}).get(k, {}).get(y)
    rs = []
    for k in ulkeler:
        r = {i: deg(i, k) for i in ga}
        if all(x is None for x in r.values()):
            continue
        b = [v["NGDP_RPCH"].get(k, {}).get(y - j) for j in range(5)] if "NGDP_RPCH" in v else [None]
        r.update(ad=U.cell(M.ULKE[k], k, cmd=f"ECST {k}"), b5=_geo(b) if all(x is not None for x in b) else None, _cmd=f"ECST {k}")
        if k == "TUR":
            r["_s"] = "hl"
        rs.append(r)
    if not rs:
        raise NoData(f"{y} için veri yok")
    kol = [U.col("ad", "Ülke", w="wide")]
    for i in ga:
        a, kisa, _, f = M.IMF[i]
        kol.append(U.col(i, kisa, "pc" if f == "pct" else f, tip=a, dec=1 if f in ("pct", "pc", "n1") else 0))
        if i == "NGDP_RPCH":
            kol.append(U.col("b5", "Büyüme, 5 yıl", "pc", tip="Son beş yılın yıllık ortalama büyümesi", dec=1))
    alt = dict({"ad": "Medyan"}, **{k: med(r[k] for r in rs) for k in ga + ["b5"]})
    out = []
    tur = next((r for r in rs if r.get("_s")), None)
    if tur:
        ts = []
        for i in ga:
            r = _sira(v[i], "TUR", ulkeler, y)
            if r:
                yz = lambda x: _imf_yaz(i, x)
                ts.append((yalin(i), f"{r[0]}. / {r[1]}", "str", f"Türkiye {yz(tur[i])} · medyan {yz(r[2])}", "str", f"{M.IMF[i][0]}: Türkiye'nin büyükten küçüğe sırası. Medyan, ortadaki ülkenin değeri"))
        out.append(U.tiles(ts[:8]))
    f = M.IMF[gs][3]
    xs = sorted(((deg(gs, k), k) for k in ulkeler if deg(gs, k) is not None), reverse=True)
    if len(xs) > 45:                                          # bütün ülkeler: iki uç ve Türkiye
        tk = next((x for x in xs if x[1] == "TUR"), None)
        xs = xs[:20] + ([tk] if tk and tk not in xs[:20] + xs[-20:] else []) + xs[-20:]
    m = med(x for x, _ in xs)
    out.append(U.table("Ülkeler", kol, rs, sort=["NGDPD" if "NGDPD" in v else gs, -1], limit=60, foot=alt, search=len(rs) > 30, note=f"Sütun başlığına tıklayınca sıralanır. {IMF_NOT if y >= yil - 1 else ''}"))
    out.append(U.bars(f"{M.IMF[gs][0]}, {y}", [M.ULKE[k] for _, k in xs], [{"name": "Öteki ülkeler", "v": [x if k != "TUR" else None for x, k in xs], "color": 1}, {"name": "Türkiye", "v": [x if k == "TUR" else None for x, k in xs], "color": 2}], f="pc" if f == "pct" else "big" if f == "n0" else f, stack=True, h=300, refs=[(m, "medyan")] if m is not None else [], cmds=[f"ECST {k}" for _, k in xs], note="Bütün ülkelerden yalnız iki uçtaki yirmişer ülke gösterilir." if grup == "t" else ""))
    return out


def _geo(b: Sequence[float]) -> Optional[float]:
    """Yıllık yüzde değişimlerin bileşik ortalaması."""
    x = 1.0
    for q in b:
        x *= 1 + q / 100
    return (x ** (1 / len(b)) - 1) * 100 if x > 0 else None


def _sacilim(c):
    yil = cal.today() // 10000
    grup, ulkeler = _grup_sec(c)
    ops = [(i, M.IMF[i][1]) for i in M.IMF]
    x = c.opt("x", "Yatay", ops, "PCPIEPCH", kind="select")
    y = c.opt("yy", "Dikey", ops, "NGDP_RPCH", kind="select")
    v = _imf(c, list(dict.fromkeys((x, y))))
    if x not in v or y not in v:
        raise NoData("Seçilen göstergelerden biri henüz alınamadı", "Birkaç saniye sonra yenile.")
    son = max(max(q) for q in v[x].values() if q)
    yl = int(c.opt("y", "Yıl", [(str(k), f"{k}{' (öngörü)' if k >= yil else ''}") for k in range(son, yil - 21, -1)], str(yil), kind="select"))
    pts = [(k, v[x][k][yl], v[y][k][yl]) for k in ulkeler if yl in v[x].get(k, {}) and yl in v[y].get(k, {})]
    if len(pts) < 5:
        raise NoData(f"{yl} için yeterli ülke yok")
    lx = c.flag("lx", "Yatay eksen logaritmik", x in ("NGDPDPC", "PPPPC", "NGDPD", "LP") or x == "PCPIEPCH" and max(p[1] for p in pts) > 60)
    if lx and any(p[1] <= 0 for p in pts):
        n = sum(1 for p in pts if p[1] <= 0)
        pts = [p for p in pts if p[1] > 0]
        c.warn(f"Logaritmik eksende gösterilemeyen {n} ülke dışarıda (değeri sıfır ya da altında).")
    fx = (lambda q: math.log10(q)) if lx else (lambda q: q)
    X, Y = [fx(p[1]) for p in pts], [p[2] for p in pts]
    a, b, r2 = 0.0, 0.0, 0.0
    if len(pts) >= 8:
        o = stats.ols(Y, X)
        a, b, r2 = o["a"], o["b"], o["r2"]
    fm = lambda i: "pc" if M.IMF[i][2] == "%" else "big"
    c.title, c.sub = "Ülke saçılımı", f"{M.IMF[x][1]} ve {M.IMF[y][1]}, {yl}" + (" öngörüsü" if yl >= yil else "")
    return [U.scatter(f"{M.IMF[y][0]} – {M.IMF[x][0]}", [{"x": round(q, 6), "y": p[2], "l": p[0] if grup == "t" else M.ULKE[p[0]], "g": 1 if p[0] == "TUR" else 0, "n": f"{M.ULKE[p[0]]}: {M.yaz(p[1], M.IMF[x][2], dec=1)} · {M.yaz(p[2], M.IMF[y][2], dec=1)}", "sym": f"ECST {p[0]}"} for p, q in zip(pts, X)],
                      (M.IMF[x][0] + (" (10 tabanlı logaritma)" if lx else ""), "n2" if lx else fm(x), None), (M.IMF[y][0], fm(y), 0 if min(Y) < 0 < max(Y) else None), line=(a, b) if b else None, groups=["Öteki ülkeler", "Türkiye"], h=460, fn="v=u",
                      note=(f"{len(pts)} ülke. Çizginin açıklama gücü (R²) %{tr.fmt(r2 * 100, 0)}; ilişki neden–sonuç göstermez." if b else f"{len(pts)} ülke.") + (" " + IMF_NOT if yl >= yil - 1 else ""))]


# --- ECFC ----------------------------------------------------------------------------------------------------------------
SORU = [  # kısa ad, ekran adı, hedef, gerçekleşen, oransal mı, birim
    ("BEK12", "Enflasyon, 12 ay sonrası (piyasa)", 12, "TUFE.Y", False, "%"), ("BEK12R", "Enflasyon, 12 ay sonrası (reel sektör)", 12, "TUFE.Y", False, "%"), ("BEK12H", "Enflasyon, 12 ay sonrası (hanehalkı)", 12, "TUFE.Y", False, "%"), ("BEK24", "Enflasyon, 24 ay sonrası (piyasa)", 24, "TUFE.Y", False, "%"),
    ("BEKAY", "Aylık enflasyon, içinde bulunulan ay", 0, "TUFE.M", False, "%"), ("BEKFAIZ12", "Politika faizi, 12 ay sonrası", 12, "POLITIKA", False, "%"), ("BEKKUR12", "Dolar/TL, 12 ay sonrası", 12, "", True, "TL"),
]
KISA = {"BEK12": "Enflasyon, piyasa", "BEK12R": "Enflasyon, reel sektör", "BEK12H": "Enflasyon, hanehalkı", "BEK24": "Enflasyon, 24 ay", "BEKAY": "Aylık enflasyon", "BEKFAIZ12": "Politika faizi", "BEKKUR12": "Dolar/TL"}
ENF_YOL = (("BEKYS", "ys"), ("BEK12", "12"), ("BEKGY", "gy"), ("BEK24", "24"))
FAIZ_YOL = (("BEKFAIZYS", "ys"), ("BEKFAIZ12", "12"), ("BEKFAIZGY", "gy"), ("BEKFAIZ24", "24"))
KUR_YOL = (("BEKKURYS", "ys"), ("BEKKUR12", "12"))
g1 = lambda ym: ym * 100 + 1


@fn("ECFC", "Tahminler", "Makro", alias=("BEKLENTI", "BEKLENTILER", "ONGORU"), topics=("snap", "eod"), ex="ECFC isabet",
    desc="Enflasyon, faiz, kur ve büyüme beklentileri: TCMB anketi, IMF, tahvil eğrisi ve vadeli kur yan yana; geçmişte ne kadar tuttukları")
def ecfc(c):
    v = c.opt("v", "Görünüm", [("o", "Özet"), ("a", "Anket"), ("i", "İsabet"), ("p", "Piyasa"), ("m", "IMF")], "o")
    eksik = M.hazirla([M.kod(k) for k in list(M.ANKET) + ["BEK12R", "BEK12H", "TUFE", "POLITIKA", "CARI", "ISSIZLIK", "FONMAL"]] + M.kokler(["GSYH.Y", "BUTCEGSYH"]))
    if eksik:
        c.warn(f"{eksik} seri ilk kez alınıyor; geldikçe ekrana eklenir.")
    c.title = "Tahminler"
    c.sub = {"o": "", "a": "TCMB Piyasa Katılımcıları Anketi", "i": "beklentiler ne kadar tuttu", "p": "piyasanın ima ettikleri", "m": "IMF öngörüleri"}[v]
    out = {"o": _ecfc_ozet, "a": _anket, "i": _isabet, "p": _piyasa, "m": _imf_ongoru}[v](c)
    if v != "m":
        x = M.veri("BEK12")[0]
        kaynak(c, "TCMB EVDS", x[-1] if x else None, "A")
    return [x for x in out if x]


def _yol_cizgi(ad: str, xs: Sequence[tuple], renk: object, **kw) -> Optional[dict]:
    """[(ay, değer)] → çizgi; 'yyyymm' ya da 'yyyymmdd' kabul eder."""
    return U.series(ad, [g1(a) if a < 1000000 else a for a, _ in xs], [b for _, b in xs], color=renk, slack=4000, **kw) if len(xs) > 1 else None


def _ankt() -> Optional[int]:
    """Son anketin ayı."""
    m = M.aylik("BEK12")
    return max(m) if m else None


def _enf_grafik(h: int = 300) -> Optional[dict]:
    s, ger = _ankt(), M.aylik("TUFE.Y")
    if not s or not ger:
        return None
    a0 = max(ger)
    baz = M.baz_yolu(M.aylik("TUFE"), [q for q in (M.aylik(k).get(s) for k in ("BEKAY", "BEKAY1", "BEKAY2")) if q is not None]) if M.ay_ekle(a0, 1) == s else []
    yol = {**dict(M.anket_yolu(s, ENF_YOL)), **dict(baz)}
    im = (M.imf_hepsi(["PCPIEPCH"], 0)[0].get("PCPIEPCH") or {}).get("TUR", {})
    bu = a0 // 100
    ss = [U.series("Gerçekleşen yıllık", *zip(*[(g1(k), x) for k, x in sorted(ger.items()) if k >= a0 - 300]), color=1), _yol_cizgi("Anket", [(a0, ger[a0])] + sorted(yol.items()), 2, dash=True),
          _yol_cizgi("IMF, yıl sonları", [(y * 100 + 12, x) for y, x in sorted(im.items()) if bu <= y <= bu + 2], 3, dash=True)]
    return U.line("Enflasyon: buradan nereye", [x for x in ss if x], f="pc", dec=2, h=h, ranges=False, xf="ym", marks=[(g1(a0), "son veri", "mute")], note="Anketin ilk üç noktası aylık enflasyon beklentilerinden hesaplanır (baz etkisi dahil); sonrakiler doğrudan sorulan yıl sonu, 12 ve 24 aydır.")


def _faiz_grafik(h: int = 300) -> Optional[dict]:
    s, ger = _ankt(), M.aylik("POLITIKA")
    if not s or not ger:
        return None
    a0 = max(ger)
    yol = [x for x in M.anket_yolu(s, FAIZ_YOL) if x[0] > a0]
    y = faizyol.turkiye_yol() or {}                               # hangi yanıtın hangi toplantıya ait olduğu orada: anket çoğu ay toplantıdan önce doldurulur, sonra yayımlanır
    ilk = [(x["d"], x["sonra"]) for x in y.get("adim", [])] if y.get("ay") == s else []
    yol = sorted({**{g1(a): b for a, b in yol if not ilk or g1(a) > ilk[-1][0] or a // 100 == s // 100 and a == s}, **dict(ilk)}.items())
    d, eg = M.egri_faiz([k / 4 for k in range(1, 9)])             # üç aydan kısa uçta kâğıt az, eğri orada güvenilmez
    eg = [(tr.ymd(tr.to_date(d) + dt.timedelta(days=round(t * 365))), y) for t, y in eg]
    fm = M.veri("FONMAL")
    fk = [(a, b) for a, b in zip(*fm) if a >= g1(a0 - 200)]
    ss = [U.series("Politika faizi", *zip(*[(g1(k), x) for k, x in sorted(ger.items()) if k >= a0 - 200]), color=1, kind="step"), U.series("TCMB fonlama maliyeti", *U.thin([a for a, _ in fk], [b for _, b in fk], 300), color=4) if fk else None,
          _yol_cizgi("Anket", [(g1(a0), ger[a0])] + [x for x in yol if x[0] > g1(a0)], 2, dash=True), _yol_cizgi("Tahvil eğrisinin ima ettiği", eg, 3, dash=True)]
    return U.line("Politika faizi: buradan nereye", [x for x in ss if x], f="pc", dec=2, h=h, ranges=False, xf="ym", note="Eğri: Hazine tahvillerinin ima ettiği üç aylık faiz, haftalık repo gibi basit faize çevrilmiş. İçinde risk primi de vardır, tahmin değildir.")


def _kur_grafik(h: int = 300) -> Optional[dict]:
    s = _ankt()
    d, sp, xs = M.kur_vadeli()
    kd, kv_ = M.kapanis("FX:USDTRY", ago(years=2))
    if not kd or not s:
        return None
    ay = M.kur_ay()
    yol = [(M.ay_sonu(a) if a % 100 == 12 and k == "ys" else a * 100 + 15, x) for k, a, x in ((u, a, x) for q, u in KUR_YOL for a, x in M.anket_yolu(s, ((q, u),)))]
    son = (kd[-1], kv_[-1])
    ss = [U.series("Dolar/TL", *U.thin(kd, kv_, 500), color=1), _yol_cizgi("Anket", [(s * 100 + 15, ay.get(s, son[1]))] + sorted(x for x in yol if x[0] > s * 100 + 15), 2, dash=True), _yol_cizgi("Vadeli kur (VİOP)", [(d, sp)] + [(x["expiry"], x["settle"]) for x in xs if x["oi"]], 3, dash=True) if xs and sp else None]
    return U.line("Dolar/TL: buradan nereye", [x for x in ss if x], f="n2", h=h, ranges=False, xf="ym", note="Vadeli kur tahmin değildir: TL ile dolar faizi arasındaki farkı yansıtır. Bu yüzden çoğu zaman anketin üstünde kalır.", olc="yuzde")


def _ecfc_ozet(c):
    s = _ankt()
    if not s:
        raise NoData("Anket verisi henüz alınmadı", "Arka planda iniyor; birkaç dakika sonra yeniden aç.")
    im, _ = M.imf_hepsi(list(M.IMF), 0)
    I = lambda i, y: im.get(i, {}).get("TUR", {}).get(y)
    A = lambda k: M.aylik(k).get(s)
    y = s // 100
    d, eg = M.egri_faiz([1, 2])
    eg = dict(eg)
    v12 = M.kur_vade(365)
    enf, pf, kur = olcum("TUFE.Y"), olcum("POLITIKA"), M.kapanis("FX:USDTRY", ago(days=20))
    cr, bu, bt, is_ = olcum("CARI12"), olcum("GSYH.Y"), olcum("BUTCEGSYH"), olcum("ISSIZLIK")
    yz = lambda o: (M.yaz(o["v"], o["s"]["unit"]), donem(o["d"], o["s"]["freq"])) if o else (None, "")
    pc = lambda x: M.yaz(x, "%") if x is not None else None
    cd = lambda k: (A(k) or 0) / 1000 if A(k) is not None else None
    mr = lambda x: tr.fmt(x, 1) + " mr $" if x is not None else None
    ic = lambda q: I("BCA_NGDPD", q) * I("NGDPD", q) / 100 if I("BCA_NGDPD", q) is not None and I("NGDPD", q) is not None else None
    en, po, ku = yz(enf), yz(pf), (tr.fmt(kur[1][-1], 2), donem(kur[0][-1], "I")) if kur[0] else (None, "")
    R = []

    def ek(g, ad, son, a=None, i=None, p=None, cmd="", tip=""):
        if a or i or p:
            R.append({"g": g, "ad": U.cell(ad, tip), "son": U.cell(son[0], son[1]) if son[0] else None, "a": a, "i": i, "p": p, **({"_cmd": cmd} if cmd else {})})
    ek("Enflasyon", f"{y} sonu", en, pc(A("BEKYS")), pc(I("PCPIEPCH", y)), cmd="MAC BEKYS")
    ek("Enflasyon", f"{y + 1} sonu", en, pc(A("BEKGY")), pc(I("PCPIEPCH", y + 1)), cmd="MAC BEKGY")
    ek("Enflasyon", "12 ay sonrası", en, pc(A("BEK12")), cmd="MAC BEK12")
    ek("Enflasyon", "12 ay sonrası, reel sektör", en, pc(M.aylik("BEK12R").get(s)), cmd="MAC BEK12R", tip="TCMB İktisadi Yönelim Anketi")
    ek("Enflasyon", "12 ay sonrası, hanehalkı", en, pc(M.aylik("BEK12H").get(s)), cmd="MAC BEK12H", tip="Tüketici Eğilim Anketi")
    ek("Enflasyon", "24 ay sonrası", en, pc(A("BEK24")), cmd="MAC BEK24")
    ek("Enflasyon", "5 yıl sonrası", en, pc(A("BEK5Y")), pc(I("PCPIEPCH", y + 5)), cmd="MAC BEK5Y", tip=f"IMF sütunu {y + 5} yıl sonudur")
    ek("Politika faizi", "12 ay sonrası", po, pc(A("BEKFAIZ12")), None, pc(eg.get(1)), "MAC BEKFAIZ12", "Piyasa: tahvil eğrisinin 12 ay sonraki üç aylık faizi, basit faize çevrilmiş")
    ek("Politika faizi", f"{y + 1} sonu", po, pc(A("BEKFAIZGY")), cmd="MAC BEKFAIZGY")
    ek("Politika faizi", "24 ay sonrası", po, pc(A("BEKFAIZ24")), None, pc(eg.get(2)), "MAC BEKFAIZ24")
    ek("Dolar/TL", f"{y} sonu", ku, tr.fmt(A("BEKKURYS"), 2) if A("BEKKURYS") else None, cmd="MAC BEKKURYS")
    ek("Dolar/TL", "12 ay sonrası", ku, tr.fmt(A("BEKKUR12"), 2) if A("BEKKUR12") else None, None, tr.fmt(v12, 2) if v12 else None, "MAC BEKKUR12", "Piyasa: VİOP vadeli kuru, vadeler arasında doğrusal ara değer")
    ek("Büyüme", str(y), yz(bu), pc(A("BEKBUY")), pc(I("NGDP_RPCH", y)), cmd="MAC BEKBUY")
    ek("Büyüme", str(y + 1), yz(bu), pc(A("BEKBUYGY")), pc(I("NGDP_RPCH", y + 1)), cmd="MAC BEKBUYGY")
    ek("Cari denge", str(y), yz(cr), mr(cd("BEKCARI")), mr(ic(y)), cmd="MAC BEKCARI", tip="IMF: GSYH'ye oranı × dolar GSYH")
    ek("Cari denge", str(y + 1), yz(cr), mr(cd("BEKCARIGY")), mr(ic(y + 1)), cmd="MAC BEKCARIGY", tip="IMF: GSYH'ye oranı × dolar GSYH")
    ek("Bütçe ve işgücü", f"Bütçe dengesi / GSYH, {y}", yz(bt), None, pc(I("GGXCNL_NGDP", y)), cmd="MAC BUTCEGSYH", tip="IMF tanımı genel devlettir, son değer merkezi bütçedir")
    ek("Bütçe ve işgücü", f"Bütçe dengesi / GSYH, {y + 1}", yz(bt), None, pc(I("GGXCNL_NGDP", y + 1)), cmd="MAC BUTCEGSYH")
    ek("Bütçe ve işgücü", f"İşsizlik, {y + 1}", yz(is_), None, pc(I("LUR", y + 1)), cmd="MAC ISSIZLIK")
    iz = []
    for k, ad, ay, g, on, _ in SORU:
        q = M.hata_ozeti(_isabet_veri(k, ay, g, on))
        if q:
            iz.append({"ad": U.cell(KISA[k], ad, cmd=f"ECFC v=i q={k}"), "y": q["yan"], "m": q["mae"], "s": q["saf"], "k": "anket" if q["mae"] < q["saf"] * 0.98 else "aynen sürer" if q["saf"] < q["mae"] * 0.98 else "başa baş", "_cmd": f"ECFC v=i q={k}"})
    baz = M.baz_yolu(M.aylik("TUFE"), [q for q in (A("BEKAY"), A("BEKAY1"), A("BEKAY2")) if q is not None])
    an = f"TCMB Piyasa Katılımcıları Anketi, {tr.month(s)}"
    T = [("Enflasyon, 12 ay sonra", pc(A("BEK12")), "str", f"anket · şimdi {en[0]}", "str", an, "MAC BEK12"), ("Politika faizi, 12 ay sonra", pc(A("BEKFAIZ12")), "str", f"anket · şimdi {po[0]}", "str", an, "MAC BEKFAIZ12"),
         ("Dolar/TL, 12 ay sonra", tr.fmt(A("BEKKUR12"), 2), "str", f"anket · vadeli {tr.fmt(v12, 2)}" if v12 else "anket", "str", an + ". Vadeli: VİOP'ta 12 ay sonrası için bugünden yapılan işlemlerin kuru", "MAC BEKKUR12") if A("BEKKUR12") else None, (f"Büyüme, {y + 1}", pc(A("BEKBUYGY")), "str", "anket" + (f" · IMF {pc(I('NGDP_RPCH', y + 1))}" if I("NGDP_RPCH", y + 1) is not None else ""), "str", an, "MAC BEKBUYGY")]
    if baz and max(M.aylik("TUFE")) < s:
        T.append((f"Sıradaki TÜFE ({tr.month(baz[0][0], True)})", pc(baz[0][1]), "str", f"yıllık · aylık {pc(A('BEKAY'))} gelirse", "str", "Anketin aylık beklentisi tutarsa yıllık enflasyonun alacağı değer: geçen yılın aynı ayı hesaptan çıkar", "ECO Türkiye"))
    return [U.tiles(T), cift(_enf_grafik(), _faiz_grafik()),
            cift(U.table("Kim ne bekliyor", [U.col("ad", "Konu", w="wide"), U.col("son", "Şimdi", al="r", nm=True), U.col("a", "TCMB anketi", al="r"), U.col("i", "IMF", al="r"), U.col("p", "Piyasa", al="r")], R, group="g", nosort=True, search=False, note=f"Anket {tr.month(s)}; IMF son Dünya Ekonomik Görünümü (nisan ve ekimde yenilenir). Piyasa sütunu fiyatların ima ettiğidir, risk primi içerir."),
                 {"t": "stack", "blocks": [x for x in (_kur_grafik(280), U.table("Anketler geçmişte ne kadar tuttu", [U.col("ad", "Soru"), U.col("y", "Sapma", "n1", nm=True, tip="Ortalama gerçekleşen − beklenti; artı: beklenenden yüksek geldi"), U.col("m", "Hata", "n1", tip="Ortalama mutlak hata; kurda yüzde, ötekilerde puan"), U.col("s", "Aynen sürer", "n1", tip="Bugünkü değerin hiç değişmeyeceğini varsayan tahminin ortalama mutlak hatası"), U.col("k", "Daha iyi")], iz, nosort=True, search=False, csv=False, note="12 ay sonrası için sorulan beklentiler (yazılanlar dışında). Kurda yüzde, ötekilerde puan. Ayrıntı: `ECFC isabet`") if iz else None) if x]}, w=(1, 1))]


def _isabet_veri(k: str, ay: int, ger: str, oransal: bool) -> List[dict]:
    b = M.aylik(k)
    if k == "BEKKUR12":
        q = M.kur_ay()
        return M.isabet(b, q, ay, q, 0, True)
    return M.isabet(b, M.aylik(ger), ay)


def _isabet(c):
    sc = c.opt("q", "Soru", [(k, ad) for k, ad, *_ in SORU], "BEK12", kind="select")
    veri = {k: _isabet_veri(k, ay, g, on) for k, _, ay, g, on, _ in SORU}
    # Anketler farklı tarihte başlar; kıyas ortak hedef aylarda yapılır
    ort = max(min((x["t"] for x in veri[k]), default=0) for k in ("BEK12", "BEK12R", "BEK12H"))
    rs = []
    for k, ad, ay, g, on, u in SORU:
        xs = [x for x in veri[k] if x["t"] >= ort] if k in ("BEK12", "BEK12R", "BEK12H") else veri[k]
        o = M.hata_ozeti(xs)
        if not o:
            continue
        en = max((x for x in xs if x["h"] is not None), key=lambda x: abs(x["h"]))
        rs.append({"ad": U.cell(ad, cmd=f"ECFC v=i q={k}"), "n": o["n"], "ilk": tr.month(xs[0]["t"], True), "y": o["yan"], "m": o["mae"], "s": o["saf"], "u": o["ust"], "e": U.cell(tr.fmt(en["h"], 1, True), tr.month(en["t"])), "ed": tr.month(en["t"], True), "k": "anket" if o["mae"] < o["saf"] * 0.98 else "aynen sürer" if o["saf"] < o["mae"] * 0.98 else "başa baş", "_cmd": f"ECFC v=i q={k}", **({"_s": "hl"} if k == sc else {})})
    out = [U.table("Beklenti ile gerçekleşen", [U.col("ad", "Soru", w="wide"), U.col("ilk", "İlk hedef ay"), U.col("n", "Ay", "int"), U.col("y", "Ortalama sapma", "n1", tip="Gerçekleşen − beklenti. Artı: beklenenden yüksek geldi"), U.col("m", "Ortalama hata", "n1", tip="Mutlak hata"), U.col("s", "“Aynen sürer” hatası", "n1", tip="Soru sorulduğunda bilinen son değerin değişmeyeceğini varsayan tahminin mutlak hatası"), U.col("k", "Daha iyi olan"), U.col("u", "Beklentiyi aşma payı", "pc", dec=0, tip="Gerçekleşenin beklentinin üstünde kaldığı ayların payı"), U.col("e", "En büyük sapma", al="r"), U.col("ed", "Ayı")], rs, nosort=True, search=False,
                   note="Kurda hata yüzde, ötekilerde puan. Üç enflasyon anketi aynı hedef aylarda kıyaslanır. Kur, anket günlerine denk gelsin diye ayın 15'indeki kapanıştır.")]
    k, ad, ay, g, on, u = next(x for x in SORU if x[0] == sc)
    xs = veri[k]
    if not xs:
        return out + [U.note("Bu soru için karşılaştırılacak dönem yok.")]
    b = M.aylik(k)
    ger = M.kur_ay() if k == "BEKKUR12" else M.aylik(g)
    bek = [(M.ay_ekle(s, ay), x) for s, x in sorted(b.items())]
    f = "n2" if u == "TL" else "pc"
    son = max(b)
    ar = M.hata_araligi(b[son], xs, on)
    if ar:
        o = M.hata_ozeti(xs)
        yz = lambda x: M.yaz(x, u)
        out.append(U.tiles([("Son beklenti", yz(b[son]), "str", f"{tr.month(son, True)} anketi → {tr.month(M.ay_ekle(son, ay), True)}", "str"), ("Geçmiş hatalar eklenince", f"{yz(ar[0])} … {yz(ar[1])}", "str", "hataların ortadaki %80'i", "str", "Geçmişteki sapmaların en uç onda birlik iki dilimi atılıp bugünkü beklentiye eklendi. Geçmişin tekrarlanacağı varsayımıdır; 2021–2023 dalgası örneklemi genişletir."),
                            ("Son sonuç", tr.pct(xs[-1]["h"], 1, True) if on else M.yaz(xs[-1]["h"], "puan", True, 1), "str", f"{tr.month(xs[-1]['t'], True)}: beklenen {yz(xs[-1]['b'])}, gerçekleşen {yz(xs[-1]['g'])}", "str"), ("Beklentiyi aşma payı", o["ust"], "pc", f"{o['n']} ayda", "str") if o else None]))
    q0 = bek[0][0]
    out.append(cift(U.line(f"{ad}: beklenti ve gerçekleşen", [U.series("Gerçekleşen", [g1(a) for a, _ in sorted(ger.items()) if a >= q0], [x for a, x in sorted(ger.items()) if a >= q0], color=1), U.series("Beklenti (hedef ayına yazılı)", [g1(a) for a, _ in bek], [x for _, x in bek], color=2, dash=True)], f=f, dec=2, h=300, range=0, xf="ym", log=on, logon=on, note="Her beklenti, sorulduğu aya değil, ait olduğu aya yazılır." if ay else "Beklenti, verinin ait olduğu ay içinde sorulur."),
                    U.line("Sapma: gerçekleşen − beklenti", [U.series("Sapma, %" if on else "Sapma, puan", [g1(x["t"]) for x in xs if x["h"] is not None], [x["h"] for x in xs if x["h"] is not None], color=1, kind="hist")], f="pc" if on else "n1", h=300, range=0 if ay else 1827, xf="ym", refs=[(0, "")], note="Sıfırın üstü: beklenenden yüksek geldi.")))
    if k in ("BEK12", "BEK24"):
        out.append(_yollar())
        out.append(_yil_sonu())
    elif k == "BEK12R" or k == "BEK12H":
        out.append(grafik("Üç anketin 12 ay sonrası beklentisi", [cizgi("BEK12", "Piyasa", renk=1), cizgi("BEK12R", "Reel sektör", renk=2), cizgi("BEK12H", "Hanehalkı", renk=3), cizgi("TUFE.Y", "Yıllık enflasyon", renk=4, start=20150101)], range=0, note="Sorulduğu aya yazılı"))
    elif k == "BEKAY":
        out.append(U.table("Son 24 ay", [U.col("t", "Ay"), U.col("b", "Beklenti", "pc", dec=2), U.col("g", "Gerçekleşen", "pc", dec=2), U.col("h", "Sapma, puan", "n2")], [{"t": tr.month(x["t"], True), "b": x["b"], "g": x["g"], "h": x["h"]} for x in xs[::-1][:24]], nosort=True, search=False, limit=12))
    return out


def _yollar() -> Optional[dict]:
    """Her yılın son anketindeki enflasyon yolu ile gerçekleşen: beklentiler hangi yöne sapmış."""
    ger, b = M.aylik("TUFE.Y"), M.aylik("BEK12")
    if not ger or not b:
        return None
    son = max(b)
    ss = [U.series("Gerçekleşen yıllık", [g1(k) for k in sorted(ger) if k >= 201801], [ger[k] for k in sorted(ger) if k >= 201801], color=1)]
    for i in range(6, -1, -1):
        s = son - i * 100
        y = M.anket_yolu(s, ENF_YOL)
        q = ger.get(M.ay_ekle(s, -1))
        if y and q is not None:
            ss.append(U.series(f"{tr.month(s, True)} anketi", [g1(M.ay_ekle(s, -1))] + [g1(a) for a, _ in y if a >= s], [q] + [x for a, x in y if a >= s], color=2 if i == 0 else "mute", dash=True, slack=4000))
    return U.line("Beklenti yolları: her yıl aynı ayda sorulan enflasyon ve gerçekleşen", ss, f="pc", dec=1, h=320, range=0, ranges=False, xf="ym", note="Kesikli çizgiler o ayın anketindeki yıl sonu, 12 ve 24 ay sonrası beklentilerini birleştirir. Gerçekleşenin altında kalan yollar, enflasyonun hafife alındığı dönemlerdir.")


def _yil_sonu() -> Optional[dict]:
    b, ger = M.aylik("BEKYS"), M.aylik("TUFE.Y")
    ys = sorted({k // 100 for k in b}, reverse=True)[:12]
    if len(ys) < 3:
        return None
    v = [[b.get(y * 100 + a) for a in range(1, 13)] + [ger.get(y * 100 + 12)] for y in ys]
    ic = [x for r in v for x in r if x is not None]
    return U.heat("Yıl sonu enflasyon beklentisi, anket ayına göre", [str(y) for y in ys], list(tr.AY) + ["Gerçekleşen"], v, f="pc", dec=1, scale="seq", lo=min(ic), hi=stats.quantile(ic, 0.95), note="Satır boyunca beklentinin yıl içinde nasıl değiştiği okunur; son sütun aralık ayı enflasyonudur.")


def _anket(c):
    s = _ankt()
    if not s:
        raise NoData("Anket verisi henüz alınmadı", "Arka planda iniyor; birkaç dakika sonra yeniden aç.")
    dg = M.dagilim()
    if dg is None:
        c.warn("Katılımcı dağılımı alınıyor; hazır olunca tabloya eklenir.")
    G = [("Enflasyon, %", ("BEKAY", "BEKAY1", "BEKAY2", "BEKYS", "BEK12", "BEKGY", "BEK24", "BEK5Y")), ("Politika faizi, %", ("BEKFAIZ1", "BEKFAIZ2", "BEKFAIZ3", "BEKFAIZYS", "BEKFAIZ12", "BEKFAIZGY", "BEKFAIZ24")), ("Dolar/TL", ("BEKKURYS", "BEKKUR12")), ("Cari denge, milyar dolar", ("BEKCARI", "BEKCARIGY")), ("Büyüme, %", ("BEKBUY", "BEKBUYGY"))]
    kisa = {"BEKAY": f"{tr.month(s)}, aylık", "BEKAY1": f"{tr.month(M.ay_ekle(s, 1))}, aylık", "BEKAY2": f"{tr.month(M.ay_ekle(s, 2))}, aylık", "BEKYS": f"{s // 100} sonu", "BEK12": "12 ay sonrası", "BEKGY": f"{s // 100 + 1} sonu", "BEK24": "24 ay sonrası", "BEK5Y": "5 yıl sonrası", "BEKFAIZ1": "İlk toplantı", "BEKFAIZ2": "İkinci toplantı", "BEKFAIZ3": "Üçüncü toplantı", "BEKFAIZYS": f"{s // 100} sonu", "BEKFAIZ12": "12 ay sonrası", "BEKFAIZGY": f"{s // 100 + 1} sonu", "BEKFAIZ24": "24 ay sonrası",
            "BEKKURYS": f"{s // 100} sonu", "BEKKUR12": "12 ay sonrası", "BEKCARI": str(s // 100), "BEKCARIGY": str(s // 100 + 1), "BEKBUY": str(s // 100), "BEKBUYGY": str(s // 100 + 1)}
    sabit = {"BEK12", "BEK24", "BEK5Y", "BEKFAIZ12", "BEKFAIZ24", "BEKKUR12"}      # ufku her ay kayan sorular; ötekilerde geçen yılla kıyas başka hedefi ölçer
    rs = []
    for g, ks in G:
        for k in ks:
            m = M.aylik(k)
            if s not in m:
                continue
            kt = 0.001 if k.startswith("BEKCARI") else 1.0
            q = (dg or {}).get(k) or {}
            if q.get("d") != g1(s):
                q = {}
            al = lambda n: m[M.ay_ekle(s, -n)] * kt if M.ay_ekle(s, -n) in m else None
            hedef = lambda n: k in sabit or (k in ("BEKYS", "BEKGY", "BEKFAIZYS", "BEKFAIZGY", "BEKKURYS", "BEKCARI", "BEKCARIGY", "BEKBUY", "BEKBUYGY") and M.ay_ekle(s, -n) // 100 == s // 100)
            rs.append({"g": g, "ad": U.cell(kisa[k], cmd=f"MAC {k}"), "v": m[s] * kt, "a": al(1) if hedef(1) else None, "ch": tr.fmt(m[s] * kt - al(1), 2, True) if hedef(1) and al(1) is not None else None, "u": al(3) if hedef(3) else None, "y": al(12) if k in sabit else None, "mn": q["K"] * kt if "K" in q else None, "md": q["M"] * kt if "M" in q else None, "mx": q["B"] * kt if "B" in q else None, "sd": q["S"] * kt if "S" in q else None, "n": q.get("X"), "_cmd": f"MAC {k}"})
    bek, sp = M.aylik("BEKKUR12"), M.kur_ay()
    ar = [(g1(k), (x / sp[k] - 1) * 100) for k, x in sorted(bek.items()) if k in sp]
    b12 = M.aylik("BEK12")
    rl = [(d, ((1 + q / 100) / (1 + b12[d // 100] / 100) - 1) * 100) for d, q in ar if d // 100 in b12]
    fz, pf = M.aylik("BEKFAIZ12"), M.aylik("POLITIKA")
    ind = [(g1(k), x - pf[k]) for k, x in sorted(fz.items()) if k in pf]
    return [U.table(f"{tr.month(s)} anketi", [U.col("ad", "Soru", w="wide"), U.col("v", "Beklenti", "n2", tip="Uygun ortalama: TCMB'nin aykırı yanıtları ayıkladığı ortalama"), U.col("a", "Önceki ay", "n2"), U.col("ch", "Değişim", al="r", tip="Önceki aya göre; oranlarda puan"), U.col("u", "3 ay önce", "n2"), U.col("y", "1 yıl önce", "n2"), U.col("mn", "En düşük", "n2", tip="Katılımcıların verdiği en düşük yanıt"), U.col("md", "Ortadaki", "n2", tip="Medyan: yanıtlar sıralandığında tam ortada kalan"), U.col("mx", "En yüksek", "n2"), U.col("sd", "Standart sapma", "n2", tip="Katılımcılar arasındaki görüş ayrılığı"), U.col("n", "Katılımcı", "int")], rs, group="g", nosort=True, search=False, note="Hedefi değişen sorularda (yıl sonu gibi) geçmiş değer ancak aynı hedef içinse yazılır."),
            cift(grafik("Enflasyon beklentileri", [cizgi("BEK12", "12 ay sonrası", renk=1), cizgi("BEK24", "24 ay sonrası", renk=2), cizgi("BEK5Y", "5 yıl sonrası", renk=3), cizgi("TUFE.Y", "Gerçekleşen yıllık", renk=4, start=20130101)], range=0), grafik("Politika faizi beklentileri", [cizgi("BEKFAIZ12", "12 ay sonrası", renk=1), cizgi("BEKFAIZ24", "24 ay sonrası", renk=2), cizgi("POLITIKA", "Politika faizi", renk=4, kind="step", start=20130101)], range=0)),
            cift(grafik("Kur beklentisi: 12 ayda beklenen dolar artışı", [U.series("Nominal", [a for a, _ in ar], [b for _, b in ar], color=1), U.series("Enflasyon beklentisinden arındırılmış", [a for a, _ in rl], [b for _, b in rl], color=2)], range=0, dec=1, refs=[(0, "")], note="Sıfırın altındaki turuncu çizgi: katılımcılar kurun enflasyondan az artmasını, yani TL'nin reel değerlenmesini bekliyor."),
                 grafik("12 ayda beklenen faiz değişimi, puan", [U.series("Beklenen politika faizi − bugünkü", [a for a, _ in ind], [b for _, b in ind], color=1, kind="hist")], f="n1", range=0, refs=[(0, "")], note="Sıfırın altı indirim, üstü artış beklentisidir.")),
            cift(grafik("Büyüme beklentisi", [cizgi("BEKBUY", "İçinde bulunulan yıl", renk=1, kind="step"), cizgi("BEKBUYGY", "Gelecek yıl", renk=2, kind="step")], range=0, dec=1), grafik("Cari denge beklentisi", [cizgi("BEKCARI", "İçinde bulunulan yıl", renk=1, kind="step"), cizgi("BEKCARIGY", "Gelecek yıl", renk=2, kind="step")], f="big", range=0, refs=[(0, "")], note="Dolar")),
            _yil_sonu(), U.kv("İlgili", [("Beklentiler ne kadar tuttu", "ECFC isabet", "str", "", "", "ECFC isabet"), ("Anketin yayın günleri", "ECO Türkiye", "str", "", "", "ECO Türkiye")], cols=2)]


def _piyasa(c):
    s = _ankt()
    d, eg = M.egri_faiz([k / 4 for k in range(1, 21)])
    kd, sp, xs = M.kur_vadeli()
    if not eg and not xs:
        raise NoData("Tahvil ve vadeli fiyatları henüz yok", "Borsa bülteni arka planda iniyor.")
    e = dict(eg)
    A = lambda k: M.aylik(k).get(s) if s else None
    pf, fm, po = son("POLITIKA"), son("FONMAL"), olcum("POLITIKA")
    v12 = M.kur_vade(365)
    pc = lambda x: M.yaz(x, "%") if x is not None else None
    T = [("Politika faizi", pc(pf), "str", kisa_donem(po["d"], po["s"]["freq"]) + (f" · fonlama {pc(fm)}" if fm is not None else ""), "str", "Fonlama: TCMB'nin bankalara verdiği paranın ortalama maliyeti", "MAC POLITIKA") if pf is not None else None,
         ("Tahvil eğrisi, 12 ay sonra", pc(e.get(1)), "str", f"anket {pc(A('BEKFAIZ12'))}" if A("BEKFAIZ12") is not None else None, "str", "Tahvil eğrisinin ima ettiği üç aylık faiz, basit faize çevrilmiş", "BOND") if e.get(1) else None,
         ("Tahvil eğrisi, 24 ay sonra", pc(e.get(2)), "str", f"anket {pc(A('BEKFAIZ24'))}" if A("BEKFAIZ24") is not None else None, "str", "Tahvil eğrisinin iki yıl sonrası için ima ettiği üç aylık faiz, basit faize çevrilmiş", "BOND") if e.get(2) else None,
         ("Vadeli dolar/TL, 12 ay sonra", tr.fmt(v12, 2), "str", f"anket {tr.fmt(A('BEKKUR12'), 2)}" if A("BEKKUR12") else None, "str", "VİOP uzlaşma fiyatları arasında ara değer", "FX") if v12 else None,
         ("Vadelinin ima ettiği artış", (v12 / sp - 1) * 100, "pc", "12 ayda, spota göre", "str") if v12 and sp else None]
    R = []
    for t, k, ku in ((0.25, "", ""), (0.5, "", ""), (1, "BEKFAIZ12", "BEKKUR12"), (1.5, "", ""), (2, "BEKFAIZ24", ""), (3, "", ""), (5, "", "")):
        f, a = e.get(t), A(k) if k else None
        kv_, ka = M.kur_vade(round(t * 365)), A(ku) if ku else None
        if f is None and kv_ is None:
            continue
        R.append({"t": f"{round(t * 12)} ay sonrası" if t < 2 else f"{tr.fmt(t, 0)} yıl sonrası", "f": f, "a": a, "fk": f - a if f is not None and a is not None else None, "k": kv_, "ka": ka, "kf": (kv_ / ka - 1) * 100 if kv_ and ka else None, "y": opt.ann(kv_, sp, round(t * 365)) if kv_ and sp else None})
    tl = mdb.row("SELECT SUM(vol) v, SUM(oi) o, COUNT(*) n FROM viop WHERE und='D_TLREF1M' AND d>=?", ago(days=45)) or {}
    if d:
        c.src("Borsa İstanbul", d)
    return [U.tiles(T), cift(_faiz_grafik(320), _kur_grafik(320)),
            U.table("Vade vade: piyasa ve anket", [U.col("t", "Ufuk"), U.col("f", "Eğrinin ima ettiği faiz", "pc", dec=2, tip="O tarihte başlayacak üç aylık faiz; politika faizi gibi haftalık basit faize çevrilmiş"), U.col("a", "Anket", "pc", dec=2), U.col("fk", "Fark, puan", "n2"), U.col("k", "Vadeli dolar/TL", "n2"), U.col("ka", "Anket", "n2"), U.col("kf", "Vadeli − anket", "pc", dec=1, tip="Vadeli kur anketin yüzde kaç üstünde"), U.col("y", "Vadelide yıllık artış", "pc", dec=1, tip="Spottan vadeliye, yıllık bileşik")], R, nosort=True, search=False, note="Fiyatların ima ettiği değer beklenti değildir: vade ve risk primi, işlem kısıtları içinde kalır. Fark, bu primin ya da görüş ayrılığının kaba ölçüsüdür."),
            U.note("TLREF vadelilerinde son 45 günde işlem de açık pozisyon da yok; kısa vadeli faiz beklentisi oradan okunamıyor. Bu yüzden yalnız tahvil eğrisi kullanıldı." if tl.get("n") and not tl.get("v") and not tl.get("o") else "TLREF vadelilerinde işlem var: ayrıntısı VIOP ekranında."),
            U.kv("Ayrıntı", [("Tahvil eğrisi", "BOND", "str", "", "", "BOND"), ("Vadeli kur ve faiz paritesi", "FX vadeli", "str", "", "", "FX vadeli"), ("Vadeli sözleşmeler", "VIOP", "str", "", "", "VIOP"), ("Toplantı toplantı faiz beklentisi", "WIRP Türkiye", "str", "", "", "WIRP Türkiye")], cols=3)]


def _imf_ongoru(c):
    yil = cal.today() // 10000
    i = c.opt("g", "Gösterge", [(k, x[1]) for k, x in M.IMF.items()], "PCPIEPCH", kind="select")
    grup, ulkeler = _grup_sec(c)
    v = _imf(c, [i])
    if i not in v:
        raise NoData("Bu gösterge henüz alınamadı", "Birkaç saniye sonra yenile.")
    q, (ad, kisa, u, f) = v[i], M.IMF[i]
    ys = list(range(yil - 3, yil + 6))
    rs = []
    for k in ulkeler:
        w = q.get(k, {})
        if yil in w:
            rs.append(dict({"ad": U.cell(M.ULKE[k], cmd=f"ECST {k}"), "ch": w[yil + 5] - w[yil] if yil + 5 in w else None, "_cmd": f"ECST {k}", **({"_s": "hl"} if k == "TUR" else {})}, **{str(y): w.get(y) for y in ys}))
    if not rs:
        raise NoData("Bu grup için öngörü yok")
    ff = "pc" if f == "pct" else f
    dec = 1 if f in ("pct", "pc", "n1") else 0
    ort = dict({"ad": "Medyan"}, **{str(y): med(r[str(y)] for r in rs) for y in ys})
    em = [k for k in ("TUR", "BRA", "MEX", "ZAF", "POL", "IDN", "EGY") if k in q and yil in q[k]]
    ss = [_yil_cizgi(M.ULKE[k], q[k], yil - 10, yil + 5, r_) for k, r_ in zip(em, (1, 2, 3, 4, 5, 6, 7))]
    if u in ("%",):
        ss.append(_yil_cizgi("Gelişen ekonomiler", q.get("OEMDC", {}), yil - 10, yil + 5, 8))
    return [grafik(f"{ad}: Türkiye ve emsaller", [x for x in ss if x], f="pc" if u == "%" else "big", dec=1, range=0, ranges=False, h=300, note=f"Kesik çizgi IMF öngörüsü: {yil} ve sonrası."),
            U.table(f"{ad}: ülkelere göre öngörüler", [U.col("ad", "Ülke", w="wide")] + [U.col(str(y), f"{y}{'ö' if y >= yil else ''}", ff, dec=dec) for y in ys] + ([U.col("ch", "5 yılda değişim, puan", "n1", tip=f"{yil + 5} öngörüsü eksi {yil}")] if u == "%" else []), rs, sort=[str(yil), -1], limit=40, foot=ort, search=len(rs) > 30, note=f"ö: öngörü. {IMF_NOT} Bütün göstergeleri bir arada görmek için: `ECST kıyas`")]

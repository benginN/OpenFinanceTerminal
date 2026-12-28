"""Ülke karşılaştırma (WECO): 197 ülkenin IMF, Dünya Bankası, merkez bankası ve enflasyon verisi tek panelde.

Ülkelerin kodları config/ulkeler.csv'dedir; içeride anahtar IMF'nin kodudur (makro.ULKE ile aynı). Veri toplu isteklerle depoya yazılır:
IMF ve Dünya Bankası ayda bir, politika faizi ve aylık enflasyon haftada bir. Ekran yalnız depoyu okur. IMF değerleri ECST ve ECFC ile
aynı kayıttan gelir; Türkiye, ABD ve avro faizi MAC serilerindendir. Böylece aynı büyüklük her ekranda aynı sayıdır.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import re
import time
from bisect import bisect_right
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, cal, errors, health, paths, req, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import ulke as kay, world
from . import bonds, makro as M, quotes, stats

Seri = Tuple[List[int], List[float]]
YAS = 7                    # aylık veri bundan çok ay geride kaldıysa "güncel" sayılmaz
BASLA = 2004               # aylık serilerin ve Dünya Bankası göstergelerinin ilk yılı


# --- ülkeler ------------------------------------------------------------------------------------------------------------------
class Ulke(NamedTuple):
    iso2: str
    iso3: str
    weo: str
    borsa: str               # config/borsalar.csv kodu; boşsa borsası programda yok
    ccy: str
    ad: str
    bolge: str
    grup: Tuple[str, ...]
    es: Tuple[str, ...]


_ulke: Dict[str, Ulke] = {}
_ad: Dict[str, str] = {}
_yalin = lambda t: re.sub(r"[^a-z0-9]+", " ", tr.fold(t)).strip()


def hepsi() -> Dict[str, Ulke]:
    """{IMF kodu: ülke}, Türk alfabesiyle ada göre sıralı."""
    if not _ulke:
        out, ad = {}, {}
        with open(paths.CONFIG / "ulkeler.csv", encoding="utf-8") as f:
            for r in csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";"):
                if len(r) != 9:
                    raise ValueError(f"config/ulkeler.csv satırı okunamadı: {r}")
                u = out[r[2]] = Ulke(r[0], r[1], r[2], r[3], r[4], r[5], r[6], tuple(r[7].split()), tuple(x.strip() for x in r[8].split(",") if x.strip()))
                for k in (u.ad,) + u.es + (u.iso2, u.iso3, u.weo):
                    ad.setdefault(_yalin(k), u.weo)
        _ad.update(ad)
        _ulke.update(out)
    return _ulke


def bul(t: str) -> Optional[str]:
    """Kod (BR, BRA), Türkçe ad ya da takma ad → IMF kodu. En az beş harflik ad başı da olur, tek ülkeyi gösteriyorsa: brezi → BRA.
    Tam sözcükte kesilen ad başı sayılmaz: "kuzey" Kuzey Makedonya demek değildir."""
    hepsi()
    k = _yalin(t)
    if k in _ad:
        return _ad[k]
    q = {w for a, w in _ad.items() if a.startswith(k) and a[len(k)] != " "} if len(k) >= 5 else set()
    return q.pop() if len(q) == 1 else None


def ayikla(ws: List[str], koru: Sequence[str] = ()) -> List[str]:
    """Komut sözcüklerinden ülkeleri çıkarır: ["guney", "kore", "br", "tablo"] → ["KOR", "BRA"], listede "tablo" kalır.
    koru: içinde ülke adı geçen seçenek adları ("Amerika kıtası"). İki sözcük arasındaki "ve" Venezuela'nın kodu değil bağlaçtır."""
    out, i, k, son = [], 0, {_yalin(t) for t in koru} | {"kuzey kore"}, -1          # kuzey kore IMF'de yok; "kore" Güney Kore sanılmasın
    while i < len(ws):
        if _yalin(ws[i]) in ("ve", "ile") and i + 1 < len(ws) and (i or out):
            if son == i:                                       # iki ülkenin arasında: düşer. Değilse seçenek adının parçasıdır, yerinde kalır
                del ws[i]
            else:
                i += 1
            continue
        for n in range(min(5, len(ws) - i), 0, -1):
            t = _yalin(" ".join(ws[i:i + n]))
            if t in k:
                i += n
                break
            u = bul(t) if t else None
            if u:
                out.append(u)
                del ws[i:i + n]
                son = i
                break
        else:
            i += 1
    return list(dict.fromkeys(out))


# (kod, ad, üyeler). "yakin" ülkeleri hesaplandığı için Panel.uyeler'de bulunur.
GRUP: Tuple[Tuple[str, str, Callable[[Ulke], bool]], ...] = (
    ("borsali", "Borsası olanlar", lambda u: bool(u.borsa)), ("emsal", "G20 ve gelişenler", lambda u: u.weo in M.GRUP["g"][1]), ("g20", "G20", lambda u: "G20" in u.grup), ("gelismis", "Gelişmiş", lambda u: "GEL" in u.grup),
    ("gelisen", "Gelişen", lambda u: "GEL" not in u.grup), ("ab", "Avrupa Birliği", lambda u: "AB" in u.grup), ("avro", "Avro Bölgesi", lambda u: "AVRO" in u.grup), ("avrupa", "Avrupa", lambda u: u.bolge == "Avrupa"),
    ("ortadogu", "Orta Doğu ve Kuzey Afrika", lambda u: u.bolge == "Orta Doğu ve Kuzey Afrika"), ("ortaasya", "Kafkasya ve Orta Asya", lambda u: u.bolge == "Kafkasya ve Orta Asya"), ("asya", "Asya ve Pasifik", lambda u: u.bolge == "Asya ve Pasifik"),
    ("afrika", "Sahra Altı Afrika", lambda u: u.bolge == "Sahra Altı Afrika"), ("kita", "Amerika kıtası", lambda u: u.bolge == "Amerika"), ("yakin", "Türkiye'ye benzeyenler", lambda u: False), ("hepsi", "Bütün ülkeler", lambda u: True))
AVRO_YIL = {"SVN": 2007, "CYP": 2008, "MLT": 2008, "SVK": 2009, "EST": 2011, "LVA": 2014, "LTU": 2015, "HRV": 2023, "BGR": 2026}      # ötekiler kuruluştan beri


# --- göstergeler ----------------------------------------------------------------------------------------------------------------
class Gosterge(NamedTuple):
    ad: str
    kisa: str
    f: str                   # ekran biçimi
    dec: int
    tur: str                 # imf: WEO · db: Dünya Bankası · ay: aylık ve günlük veri · he: IMF'den hesaplanan
    tip: str = ""


DB = {
    "NE.EXP.GNFS.ZS": ("İhracat", "pc", 1), "FI.RES.TOTL.CD": ("Rezerv, $", "big", 0), "FI.RES.TOTL.MO": ("Rezerv, ay", "n1", 1), "NY.GNS.ICTR.ZS": ("Tasarruf", "pc", 1), "DT.DOD.DECT.GN.ZS": ("Dış borç", "pc", 1), "BX.KLT.DINV.WD.GD.ZS": ("Doğr. yatırım", "pc", 1),
    "CM.MKT.LCAP.GD.ZS": ("Borsa ÷ GSYH", "pc", 0), "FS.AST.PRVT.GD.ZS": ("Özel kredi", "pc", 1), "NV.IND.MANF.ZS": ("İmalat payı", "pc", 1), "SL.TLF.CACT.ZS": ("Katılım", "pc", 1), "SP.POP.GROW": ("Nüfus artışı", "pc", 2), "SP.POP.65UP.TO.ZS": ("65 yaş üstü", "pc", 1), "SP.DYN.TFRT.IN": ("Doğurganlık", "n2", 2)}
_DB_AD = {"FI.RES.TOTL.CD": "Döviz ve altın rezervi, dolar", "CM.MKT.LCAP.GD.ZS": "Borsadaki yerli şirketlerin değeri, GSYH'ye oranı", "SP.POP.GROW": "Yıllık nüfus artışı", "SP.DYN.TFRT.IN": "Doğurganlık hızı, kadın başına çocuk"}
_IMF_KISA = {"PCPIEPCH": "Yıl sonu enf.", "PCPIPCH": "Ortalama enf.", "NGDPDPC": "Kişi başı, $", "PPPPC": "Kişi başı, SAGP"}
_IMF_TIP = {"NGDP_RPCH": "GSYH'nin fiyat artışından arındırılmış yıllık değişimi", "LUR": "İş arayanların işgücüne oranı, yıl ortalaması; tanım ülkeden ülkeye biraz değişir",
            "PCPIEPCH": "Aralık fiyatlarının bir önceki aralığa göre artışı. İçinde bulunulan yılda tahmindir; yayımlanan son ay “Yıllık enflasyon, son ay” göstergesindedir",
            "PCPIPCH": "On iki ayın ortalama fiyat düzeyinin önceki yılın ortalamasına göre artışı; enflasyon düşerken yıl sonu rakamının üstünde kalır",
            "GGXWDG_NGDP": "Genel devletin brüt borcu ÷ GSYH: merkezi yönetim, yerel yönetimler ve sosyal güvenlik birlikte", "GGXCNL_NGDP": "Genel devletin geliri eksi gideri ÷ GSYH, faiz giderleri dahil; eksi ise açık",
            "BCA_NGDPD": "Ülkenin dış dünyayla mal, hizmet, faiz ve kâr payı dengesi ÷ GSYH; eksi ise dışarıdan kaynak kullanıyor", "NGDPD": "Yıllık GSYH, o yılın ortalama kuruyla milyar dolar",
            "NGDPDPC": "GSYH ÷ nüfus, o yılın ortalama kuruyla dolar", "PPPPC": "GSYH ÷ nüfus, ülkeler arasındaki fiyat farkı düzeltilerek (satın alma gücü paritesi, SAGP)"}


def _gostergeler() -> Dict[str, Gosterge]:
    out = {"ENF": Gosterge("Yıllık enflasyon, son ay", "Enflasyon", "pc", 1, "ay", "Tüketici fiyatlarının bir yıl önceye göre artışı, yayımlanan son ayda. Aylık verisi olmayan ülkede IMF'nin yıl sonu rakamı soluk yazılır"),
           "POL": Gosterge("Politika faizi", "Politika faizi", "pc", 2, "ay", "Merkez bankasının ilan ettiği faiz. Avro ülkelerinde Avrupa Merkez Bankası'nın mevduat faizi, ABD'de Fed efektif faizi"),
           "REEL": Gosterge("Reel politika faizi", "Reel faiz", "pc", 1, "ay", "Politika faizi eksi son yıllık enflasyon, puan. Artı ise faiz enflasyonun üstündedir"),
           "POLD": Gosterge("Politika faizinin 12 aylık değişimi", "Faiz farkı, 12 ay", "bp", 0, "ay", "Politika faizinin bir yıl önceye göre değişimi; 100 bp = 1 puan"),
           "Y10": Gosterge("10 yıllık devlet tahvili faizi", "10 yıllık", "pc", 2, "ay", "Ülkenin kendi parasıyla çıkardığı 10 yıllık gösterge tahvilin piyasadaki getirisi. Türkiye'ninki basit getiridir"),
           "R10": Gosterge("10 yıllık faizin reel getirisi", "10 yıllık, reel", "pc", 1, "ay", "(1 + 10 yıllık faiz) ÷ (1 + son yıllık enflasyon) − 1. WB ekranındaki gibi avro ülkelerinde Avro Bölgesi enflasyonu kullanılır, Türkiye'nin faizi önce yıllık bileşiğe çevrilir")}
    for k, (ad, kisa, _, f) in M.IMF.items():
        out[k] = Gosterge(ad, _IMF_KISA.get(k, kisa), "pc" if f == "pct" else f, 1 if f in ("pct", "pc", "n1") else 0, "imf", _IMF_TIP.get(k, ad))
    out["B5"] = Gosterge("Büyüme, 5 yılın ortalaması", "Büyüme, 5 yıl", "pc", 1, "he", "Seçilen yılla biten beş yılın yıllık bileşik reel büyümesi")
    out["BORC5"] = Gosterge("Kamu borcunun 5 yıllık değişimi", "Borç farkı, 5 yıl", "pp", 1, "he", "Kamu borcu ÷ GSYH oranının beş yıl önceye göre değişimi, puan")
    for k, (kisa, f, dec) in DB.items():
        out[k] = Gosterge(_DB_AD.get(k) or M.WB[k][0], kisa, f, dec, "db", (_DB_AD.get(k) or M.WB[k][0]) + ". Dünya Bankası; seçilen yılda yoksa en çok dört yıl öncesi")
    return out


G = _gostergeler()
TEMA = {"genel": ("Genel", ("NGDP_RPCH", "ENF", "POL", "REEL", "LUR", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "NGDPDPC", "NGDPD", "LP")),
        "faiz": ("Faiz ve enflasyon", ("POL", "POLD", "ENF", "REEL", "Y10", "R10", "PCPIPCH", "PCPIEPCH")),
        "denge": ("Borç ve denge", ("GGXWDG_NGDP", "BORC5", "GGXCNL_NGDP", "BCA_NGDPD", "DT.DOD.DECT.GN.ZS", "FI.RES.TOTL.CD", "FI.RES.TOTL.MO", "NY.GNS.ICTR.ZS", "NE.EXP.GNFS.ZS", "BX.KLT.DINV.WD.GD.ZS")),
        "gelir": ("Gelir ve nüfus", ("NGDPDPC", "PPPPC", "B5", "NGDPD", "LP", "SP.POP.GROW", "SP.POP.65UP.TO.ZS", "SP.DYN.TFRT.IN", "SL.TLF.CACT.ZS", "NV.IND.MANF.ZS"))}
# Benzerlik ölçütleri. Enflasyon burada aylık değil IMF'nindir: bütün ülkelerde aynı tanım.
OLCUT = {"genel": ("Genel görünüm", ("PPPPC", "NGDPD", "LP", "B5", "PCPIEPCH", "LUR", "GGXWDG_NGDP", "GGXCNL_NGDP", "BCA_NGDPD", "NE.EXP.GNFS.ZS", "NV.IND.MANF.ZS", "SP.POP.65UP.TO.ZS")),
         "denge": ("Borç ve denge", ("GGXWDG_NGDP", "BORC5", "GGXCNL_NGDP", "BCA_NGDPD", "DT.DOD.DECT.GN.ZS", "FI.RES.TOTL.MO", "NY.GNS.ICTR.ZS")),
         "gelir": ("Gelir ve nüfus", ("PPPPC", "B5", "LP", "SP.POP.GROW", "SP.POP.65UP.TO.ZS", "SP.DYN.TFRT.IN", "SL.TLF.CACT.ZS", "NV.IND.MANF.ZS"))}


class Deger(NamedTuple):
    v: float
    d: str                   # ait olduğu dönem: "2025", "Kas 2026"
    est: bool = False        # tahmin ya da vekil: ekranda soluk
    n: str = ""


def yaz(g: str, v: Optional[float]) -> str:
    """Göstergeyi kendi biçimiyle yazar: %30,1 · 18.420 · 185,6 mr"""
    if v is None:
        return "–"
    q = G[g]
    return tr.pct(v, q.dec) if q.f == "pc" else tr.big(v) if q.f == "big" else tr.fmt(v, 0, True) + " bp" if q.f == "bp" else tr.fmt(v, q.dec, True) + " puan" if q.f == "pp" else tr.fmt(v, q.dec)


# --- toplama ------------------------------------------------------------------------------------------------------------------------
_ES = {"XKX": "UVK", "KOS": "UVK", "PSE": "WBG", "WLD": "WEOWORLD", "EMU": "EURO", "XM": "EURO", "G163": "EURO", "EUU": "EU"}


def _weo(k: str) -> Optional[str]:
    """Kaynağın ülke kodu → IMF kodu. Tanınmayan bölge toplamları None: ülke gibi sıralamaya girmesinler."""
    k = _ES.get(k, k)
    return k if k in hepsi() or k in M.BOLGE else None


def _cevir(q: Dict[str, object]) -> dict:
    return {_weo(k): v for k, v in q.items() if _weo(k)}


def _yaz(k: str, v: dict, n: int, src: str, as_of: int = 0) -> None:
    """Depoya yazar. n: ülke sayısı; eskisinin beşte dördünden azsa yazmaz, eldeki sağlam veri kalır."""
    old = cache.read(k)
    if old and n < 0.8 * (old[0].get("n") or 0):
        raise FetchError(errors.CONTRACT, f"{src}: {old[0]['n']} ülke yerine {n} geldi, eldeki korundu")
    cache.write(k, dict(v, n=n), src, tr.iso(as_of) if as_of else "")


def _al_sinir() -> None:
    d, q = kay.weo_sinir([k for k in M.IMF if k != "PPPPC"])           # satın alma gücüyle gelirin künyesi yok, kişi başı gelirinki geçerli
    q = {g: _cevir(v) for g, v in q.items()}
    _yaz("ulke:weo", {"d": d, "son": q}, max(len(v) for v in q.values()), "IMF WEO", d)


def _al_db(ind: str) -> None:
    d, q = kay.dunya_bankasi(ind, BASLA - 4, cal.today() // 10000)
    q = _cevir(q)                                                      # type: ignore[arg-type]
    _yaz("ulke:db:" + ind, {"d": d, "v": q}, len(q), "Dünya Bankası", d)


def _al_faiz() -> None:
    q = _cevir(kay.politika_faizleri(BASLA * 10000 + 101, cal.today()))                     # type: ignore[arg-type]
    _yaz("ulke:faiz", {"v": q}, len(q), "TCMB EVDS")


def _al_tufe() -> None:
    """Yıllık enflasyon ve endeksin kendisi (2010 = 100) aynı istekten yazılır: reel getiri (model/reel.py) ile WECO'nun enflasyonu ayrışmasın."""
    q = _cevir(kay.tufe(BASLA * 10000 + 101, cal.today()))             # type: ignore[arg-type]
    out = {}
    for u, v in q.items():
        ix = dict(v)
        out[u] = [(m, round((x / ix[m - 100] - 1) * 100, 4)) for m, x in v if ix.get(m - 100)]
    _yaz("ulke:tufe", {"v": out}, len(out), "TCMB EVDS")
    _yaz("ulke:endeks", {"v": q}, len(q), "TCMB EVDS")


def _al_imf(ind: str) -> None:
    cache.write("imf:" + ind, world.imf(ind), "IMF WEO")


def parcalar() -> List[Tuple[str, float, str, str, Callable[[], None]]]:
    """(depo anahtarı, kaç günde bir, kaynak, ad, iş)"""
    return [("ulke:faiz", 7, "evds", "politika faizleri", _al_faiz), ("ulke:endeks", 7, "evds", "aylık enflasyon", _al_tufe), ("ulke:weo", 30, "imf", "IMF tahmin sınırı", _al_sinir)] + [
        ("imf:" + k, 30, "imf", "IMF " + v[1], lambda k=k: _al_imf(k)) for k, v in M.IMF.items()] + [("ulke:db:" + k, 30, "worldbank", "Dünya Bankası " + v[0], lambda k=k: _al_db(k)) for k, v in DB.items()]


def zaman(k: str) -> float:
    return mdb.val("SELECT fetched FROM kv WHERE k=?", k) or 0.0


def yenile(ctx=None, pay: float = 1.0) -> Tuple[int, List[str], Optional[FetchError]]:
    """Süresi geçen parçaları sırayla alır; biri gelmezse ötekiler yine yazılır, kapalı kaynağın kalanı denenmez. pay: sürenin kaç katı beklenir."""
    ps, n, bad, son, kapali = parcalar(), 0, [], None, set()
    for i, (k, gun, src, ad, f) in enumerate(ps):
        if ctx:
            ctx.step(i, len(ps), ad)
        if time.time() - zaman(k) < (gun * pay - 0.5) * 86400 or src in kapali:
            continue
        try:
            f()
            n += 1
        except errors.Off:                                    # kullanıcı bu kaynağı kapatmış: hata değil
            kapali.add(src)
        except FetchError as e:
            log.info("Ülke verisi alınamadı, %s: %s", ad, e)
            bad.append(ad)
            son = e
            if e.kind in (errors.OPEN, errors.BLOCKED, errors.RATE):
                kapali.add(src)
    return n, bad, son


def job(ctx=None) -> str:
    """Zamanlanan iş. Hiçbir parça gelmediyse hata sayılır; bir bölümü gelmediyse iş altı saat sonra kalandan sürer."""
    n, bad, son = yenile(ctx)
    if bad and not n and son:
        raise son
    if bad and ctx:
        ctx.again(6 * 3600)
    return f"{n} parça yenilendi" + (f", alınamadı: {', '.join(bad[:4])}" if bad else "") if n or bad else "güncel"


def eskiyen() -> List[Tuple[str, int]]:
    """Süresinin iki buçuk katı geçtiği hâlde yenilenemeyen kaynaklar: [(ad, eldeki verinin alındığı gün)]"""
    out: Dict[str, float] = {}
    for k, gun, src, _, _ in parcalar():
        z = zaman(k)
        if z and time.time() - z > gun * 2.5 * 86400:
            out[src] = min(z, out.get(src, z))
    return [({"evds": "Politika faizi ve aylık enflasyon", "imf": "IMF", "worldbank": "Dünya Bankası"}[s], tr.ymd(dt.datetime.fromtimestamp(z, cal.TZ))) for s, z in out.items()]


def kapali() -> List[str]:
    """Ayarlardan kapatılmış, verisi de hiç inmemiş kaynaklar"""
    return sorted({health.SOURCES[p[2]][0] for p in parcalar() if health.closed(p[2]) and not zaman(p[0])})


def hazirla() -> List[str]:
    """Hiç inmemiş parçaların adları. Eksik ya da iş çalışmadığı için çok eskiyen parça arkada alınır, ekran eldekiyle açılır."""
    ps = [p for p in parcalar() if not p[0].startswith("imf:") and not health.closed(p[2])]            # IMF değerlerini makro.imf_hepsi kendisi yeniler
    eksik = [p[3] for p in ps if not zaman(p[0])]
    if os.environ.get("BT_OFFLINE") != "1" and (eksik or any(time.time() - zaman(p[0]) > p[1] * 2 * 86400 for p in ps)):
        req.run("ulke:veri", lambda: yenile(pay=2.0)[0] > 0, again=3600)
    return eksik


# --- okuma ----------------------------------------------------------------------------------------------------------------------------
_bellek: Dict[str, Tuple[float, dict]] = {}


def _oku(k: str) -> dict:
    """Depodaki parça; yeniden yazılana dek çözülmüş hâli bellekte kalır. JSON'da metne dönen yıl anahtarları sayıya çevrilir."""
    z = zaman(k)
    if not z:
        return {}
    q = _bellek.get(k)
    if not q or q[0] != z:
        v = (cache.read(k) or ({},))[0]
        if k.startswith("ulke:db:"):
            v["v"] = {u: {int(y): x for y, x in w.items()} for u, w in v["v"].items()}
        q = _bellek[k] = (z, v)
    return q[1]


def _ay_farki(a: int, b: int) -> int:
    return (b // 100 - a // 100) * 12 + b % 100 - a % 100


def faiz_seri(u: str) -> Seri:
    """Politika faizi, (gün, değer); aylık kayıtlar ay sonuna yazılır. Avroya sonradan geçen ülkede geçişten önce kendi merkez bankasının faizi."""
    ay = lambda k: [(M.ay_sonu(m), v) for m, v in _oku("ulke:faiz").get("v", {}).get(k, [])]
    if u == "TUR":
        q = [(M.ay_sonu(d // 100), v) for d, v in zip(*M.oku("POLITIKA", BASLA * 10000))] or ay(u)
    elif u == "USA":
        q = list(zip(*M.oku("FEDFUNDS", BASLA * 10000))) or ay(u)
    elif u in hepsi() and "AVRO" in hepsi()[u].grup or u == "EURO":
        bas = AVRO_YIL.get(u, 0) * 10000
        q = [x for x in ay(u) if x[0] < bas] + [x for x in list(zip(*M.oku("ECBRATE", BASLA * 10000))) or ay("EURO") if x[0] >= bas]
    else:
        q = ay(u)
    return [d for d, _ in q], [v for _, v in q]


def enf_seri(u: str) -> Seri:
    """Yıllık tüketici enflasyonu, aylık (gün, değer). Türkiye, ABD ve Avro Bölgesi MAC'taki serilerdendir."""
    s = {"TUR": "TUFE.Y", "USA": "USCPI.Y", "EURO": "EZCPI.Y"}.get(u)
    q = [(d // 100, v) for d, v in zip(*M.oku(s, BASLA * 10000))] if s else []
    q = q or [(m, v) for m, v in _oku("ulke:tufe").get("v", {}).get(u, [])]
    return [M.ay_sonu(m) for m, _ in q], [v for _, v in q]


def tufe_seri(u: str) -> Dict[int, float]:
    """Tüketici fiyat endeksi, {202611: düzey}. Yalnız yayımlanmış aylar; aylık endeksi olmayan ülkede boş."""
    return {int(m): v for m, v in _oku("ulke:endeks").get("v", {}).get(u, []) if v}


def _yil_sonu(q: Dict[str, Dict[int, float]]) -> Dict[str, Dict[int, float]]:
    """IMF'nin yıl sonu fiyat endeksi bazen bir yıl yerinde kalıyor: o yıl tam %0, ertesi yıl iki yılın artışı görünür (Portekiz 2025).
    Aynı aralıkta aylık enflasyon en az bir puansa o iki yıl boş bırakılır; öteki sıfırlar gerçektir."""
    t, out = _oku("ulke:tufe").get("v", {}), dict(q)
    for u, w in q.items():
        ay = dict(t.get(u, ())) if 0 in w.values() else {}
        ters = {y + j for y, x in w.items() if x == 0 and abs(ay.get(y * 100 + 12, 0)) >= 1 for j in (0, 1)}
        if ters:
            out[u] = {y: x for y, x in w.items() if y not in ters}
    return out


class Panel:
    """Bir ekran çağrısının okuduğu veri. Aynı çağrıda her blok aynı sayıyı görür."""

    def __init__(self, sure: float = 3.0):
        self.imf, self.eksik = M.imf_hepsi(list(M.IMF), sure)
        if self.imf.get("PCPIEPCH"):
            self.imf["PCPIEPCH"] = _yil_sonu(self.imf["PCPIEPCH"])
        s = _oku("ulke:weo")
        self.son: Dict[str, Dict[str, int]] = s.get("son", {})
        self.yayin: int = s.get("d", 0)
        self.bugun = cal.today()
        self.yil = self.bugun // 10000
        self._mem: Dict[tuple, Optional[Deger]] = {}
        self._seri: Dict[tuple, Seri] = {}
        self._rt: Optional[Dict[str, float]] = None

    # -- gerçekleşme ve tahmin --
    def sinir(self, g: str, u: str) -> Optional[int]:
        """Gerçekleşen son yıl. Künyesi olmayan bölge toplamlarında ve hiç bilinmeyende IMF'nin yayın yılından önceki yıl."""
        g = {"PPPPC": "NGDPDPC", "B5": "NGDP_RPCH", "BORC5": "GGXWDG_NGDP"}.get(g, g)
        y = self.son.get(g, {}).get(u)
        return y if y is not None else (self.yayin // 10000 or self.yil) - 1

    # -- tek değer --
    def deger(self, g: str, u: str, y: Optional[int] = None) -> Optional[Deger]:
        y = y or self.yil
        k = (g, u, y)
        if k not in self._mem:
            self._mem[k] = getattr(self, "_" + G[g].tur)(g, u, y)
        return self._mem[k]

    def v(self, g: str, u: str, y: Optional[int] = None) -> Optional[float]:
        x = self.deger(g, u, y)
        return x.v if x else None

    def _imf(self, g: str, u: str, y: int) -> Optional[Deger]:
        x = self.imf.get(g, {}).get(u, {}).get(y)
        if x is None:
            return None
        s = self.sinir(g, u)
        return Deger(x, str(y), y > s, f"IMF tahmini; gerçekleşen son yıl {s}" if y > s else "")                   # type: ignore[operator]

    def _he(self, g: str, u: str, y: int) -> Optional[Deger]:
        if g == "B5":
            q = [self._imf("NGDP_RPCH", u, y - j) for j in range(5)]
            if any(x is None for x in q):
                return None
            c = math.prod(1 + x.v / 100 for x in q)                    # type: ignore[union-attr]
            return Deger(round((c ** 0.2 - 1) * 100, 6), f"{y - 4}–{y}", q[0].est, q[0].n) if c > 0 else None          # type: ignore[union-attr]
        a, b = self._imf("GGXWDG_NGDP", u, y), self._imf("GGXWDG_NGDP", u, y - 5)
        return Deger(round(a.v - b.v, 6), f"{y - 5}–{y}", a.est, a.n) if a and b else None

    def _db(self, g: str, u: str, y: int) -> Optional[Deger]:
        q = _oku("ulke:db:" + g).get("v", {}).get(u, {})
        k = max((a for a in q if y - 4 <= a <= y), default=None)
        return Deger(q[k], str(k), False, f"Dünya Bankası, {k}") if k else None

    def seri(self, tur: str, u: str) -> Seri:
        k = (tur, u)
        if k not in self._seri:
            self._seri[k] = faiz_seri(u) if tur == "POL" else enf_seri(u)
        return self._seri[k]

    def _son(self, tur: str, u: str, y: int) -> Optional[Tuple[float, int]]:
        """Seçilen yılın son kaydı (değer, gün). İçinde bulunulan yılda en yeni kayıt; o da çok eskiyse None."""
        d, v = self.seri(tur, u)
        i = bisect_right(d, self.bugun if y >= self.yil else y * 10000 + 1231) - 1
        if i < 0:
            return None
        ref = self.bugun // 100 if y >= self.yil else y * 100 + 12
        return (v[i], d[i]) if _ay_farki(d[i] // 100, ref) <= (YAS if y >= self.yil else 0) else None

    def _ay(self, g: str, u: str, y: int) -> Optional[Deger]:
        if y > self.yil:
            return None
        if g == "POL":
            x = self._son(g, u, y)
            if not x:
                return None
            avro = u != "TUR" and "AVRO" in hepsi()[u].grup and y >= AVRO_YIL.get(u, 0) if u in hepsi() else False
            return Deger(x[0], tr.month(x[1] // 100, True), False, ("Avrupa Merkez Bankası mevduat faizi, " if avro else "Fed efektif faizi, " if u == "USA" else "TCMB haftalık repo, " if u == "TUR" else "BIS, ") + (tr.day(x[1]) if avro or u == "USA" else tr.month(x[1] // 100)))
        if g == "ENF":
            x = self._son(g, u, y)
            if x:
                return Deger(x[0], tr.month(x[1] // 100, True), False, ("TÜİK, " if u == "TUR" else "ABD Çalışma Bakanlığı, " if u == "USA" else "Konut gideri dahil tüketici fiyatları (CPIH), " if u == "GBR" else "Ulusal tüketici fiyat endeksi (IMF), ") + tr.month(x[1] // 100))
            w = y - 1 if y == self.yil and self.bugun // 100 % 100 < 7 else y           # yılın ilk yarısında geçen yılın sonu daha yakındır
            q = self._imf("PCPIEPCH", u, w)
            return Deger(q.v, f"{w} sonu", True, f"Aylık verisi yok. IMF, {w} yıl sonu" + (" tahmini" if q.est else "")) if q else None
        if g == "REEL":
            p, e = self.deger("POL", u, y), self.deger("ENF", u, y)
            return Deger(round(p.v - e.v, 6), e.d, e.est, f"{yaz('POL', p.v)} − {tr.pct(e.v, 2)}. Faiz: {p.n}. Enflasyon: {e.n}") if p and e else None
        if g == "POLD":
            a, d = self.deger("POL", u, y), self.seri("POL", u)
            x = self._son("POL", u, y)
            if not a or not x:
                return None
            i = bisect_right(d[0], x[1] - 10000) - 1
            return Deger(round((a.v - d[1][i]) * 100, 6), a.d, False, f"{tr.day(d[0][i])}: {yaz('POL', d[1][i])}") if i >= 0 and _ay_farki(d[0][i] // 100, x[1] // 100 - 100) <= 1 else None
        if y != self.yil or u not in hepsi():
            return None
        x10 = self.on_yil().get(u)
        if x10 is None:
            return None
        if g == "Y10":
            return Deger(x10, "", False, "Basit getiri, TL tahvil" if u == "TUR" else "")
        e = self.deger("ENF", "EURO" if "AVRO" in hepsi()[u].grup else u, y)
        yb = bonds.compound(x10) if u == "TUR" else x10
        return Deger(round(((1 + yb / 100) / (1 + e.v / 100) - 1) * 100, 6), e.d, False, f"{tr.pct(yb, 2)} faiz, {tr.pct(e.v, 2)} enflasyon ({'Avro Bölgesi, ' if 'AVRO' in hepsi()[u].grup else ''}{e.d})") if e and not e.est else None

    def on_yil(self) -> Dict[str, float]:
        """{ülke: 10 yıllık devlet tahvili faizi}, WB ekranındaki kotasyonlar."""
        if self._rt is None:
            s = {f"RT:{'UK' if x.iso2 == 'GB' else x.iso2}10Y": w for w, x in hepsi().items() if x.borsa}
            var = set(mdb.col(f"SELECT sym FROM quotes WHERE sym IN ({','.join('?' * len(s))})", *s))
            self._rt = {s[q["sym"]]: q["px"] for q in quotes.many([k for k in s if k in var]) if q["px"] is not None}
        return self._rt

    # -- sıralama ve gruplar --
    def uyeler(self, g: str) -> List[str]:
        """Grubun ülkeleri, ada göre. Türkiye her grupta vardır."""
        if g == "yakin":
            return [w for w in hepsi() if w in {"TUR"} | {x["u"] for x in self.benzer("TUR")}]
        f = next(q[2] for q in GRUP if q[0] == g)
        return [w for w, u in hepsi().items() if w == "TUR" or f(u)]

    def sira(self, g: str, u: str, ulkeler: Sequence[str], y: Optional[int] = None) -> Optional[Tuple[int, int, float]]:
        """(büyükten küçüğe sırası, ülke sayısı, medyan). Beşten az ülkede verisi varsa None."""
        w = {k: x for k in ulkeler for x in (self.v(g, k, y),) if x is not None}
        return (1 + sum(1 for x in w.values() if x > w[u]), len(w), stats.median(list(w.values()))) if u in w and len(w) >= 5 else None

    def benzer(self, u: str = "TUR", olcut: str = "genel", n: int = 10) -> List[dict]:
        """u'ya en yakın n ülke: [{"u", "uzak", "fark": {gösterge: yer farkı}}].
        Her göstergede nüfusu bir milyonu aşan ülkeler küçükten büyüğe dizilir ve 0–100 arasında bir yer alır; uzaklık, iki ülkenin yer farklarının ortalamasıdır.
        Aşırı değerler sonucu bozmasın diye sayının kendisi değil sırası kullanılır. Ölçütlerin dörtte üçünde verisi olmayan ülke dışarıda kalır; u'nun kendisi öyleyse liste boştur."""
        gs = OLCUT[olcut][1]
        aday = [k for k in hepsi() if k == u or (self.v("LP", k) or 0) >= 1]
        yer: Dict[str, Dict[str, float]] = {}
        for g in gs:
            q = sorted((x, k) for k in aday for x in (self.v(g, k),) if x is not None)
            if len(q) < 30:
                continue
            i = 0
            while i < len(q):                                          # eşit değerler aynı yeri paylaşır
                j = i
                while j + 1 < len(q) and q[j + 1][0] == q[i][0]:
                    j += 1
                for k in range(i, j + 1):
                    yer.setdefault(q[k][1], {})[g] = 100 * (i + j) / 2 / (len(q) - 1)
                i = j + 1
        a = yer.get(u, {})
        if len(a) < 0.75 * len(gs):
            return []
        out = []
        for k in aday:
            f = {g: abs(yer.get(k, {})[g] - a[g]) for g in a if g in yer.get(k, {})}
            if k != u and len(f) >= 0.75 * len(a):
                out.append({"u": k, "uzak": sum(f.values()) / len(f), "fark": f})
        return sorted(out, key=lambda x: x["uzak"])[:n]

"""ABD'de bildirim veren şirketin olay defteri: resmî bildirimlerin gündelik adı, kırmızı bayraklar, bilanço günleri ve o günlerde fiyatın yaptığı.

Hepsi edgar.sirket'in listesinden çıkar: 8-K'nın konusu madde koduyla yazılıdır (sec.gov, Form 8-K), öteki belgelerinki türünden bellidir. Tek ayrık 3.01 maddesidir:
aynı kod hem borsadan çıkarma uyarısı hem uyarının kalkması hem borsa değişikliği için kullanılır; hangisi olduğunu belgenin kendisi söyler, o okunur.
Tepki günü, bildirimin kurumca kabul edildiği andan bulunur: borsa kapanmadan geldiyse aynı gün, sonra geldiyse ertesi işlem günü. Getiriler temettüsüzdür,
fark hissenin borsasının ana endeksine göredir. Basın duyurusu bildirimden saatler önce çıkmış olabilir; belge açılmadan bu bilinmez, ekranda söylenir.
"""
from __future__ import annotations

import datetime as dt
import html
import math
import re
import time
from bisect import bisect_left, bisect_right
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from ..core import cache, cal, req, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..sources import sec
from . import bars, borsa, edgar, etf, inst, kiyas, stats
from .edgar import Bildirim, Sirket

VER = "2"
ADET, YIL = 20, 5                # tepkisi ölçülen bilanço sayısı; olağan günün hesaplandığı süre
AZ = 8                           # bundan az açıklamayla ortalama cümlesi kurulmaz
ADIM = (1, 5, 20)

# --- bildirimin gündelik adı -----------------------------------------------------------------------------------------------
# 8-K maddesi → (ad, önem 1–3, küme). Önem: 3 şirketin geleceğini ya da tablolarına güveni ilgilendirir, 2 fiyatı çoğu kez ilgilendirir, 1 olağan
MADDE: Dict[str, Tuple[str, int, str]] = {
    "1.01": ("Büyük bir sözleşme imzaladı", 2, "sozlesme"), "1.02": ("Büyük bir sözleşmesi sona erdi", 2, "sozlesme"), "1.03": ("İflas başvurusu yaptı", 3, "bayrak"),
    "1.04": ("Maden güvenliği olayı bildirdi", 1, "diger"), "1.05": ("Siber saldırı bildirdi", 3, "diger"), "2.01": ("Bir satın alma ya da satış tamamlandı", 2, "sozlesme"),
    "2.02": ("Bilanço açıkladı", 2, "bilanco"), "2.03": ("Yeni borç aldı", 2, "sermaye"), "2.04": ("Bir borcunu vadesinden önce ödemesi istenebilir", 3, "sermaye"),
    "2.05": ("Küçülme ya da işten çıkarma gideri açıkladı", 2, "diger"), "2.06": ("Varlıklarının değerini düşürdü", 2, "diger"), "3.01": ("Borsadan çıkarma uyarısı aldı", 3, "bayrak"),
    "3.02": ("Halka arz dışında yeni hisse verdi", 2, "sermaye"), "3.03": ("Ortakların hakları değişti", 2, "sermaye"), "4.01": ("Denetçisi değişti", 3, "bayrak"),
    "4.02": ("Eski tablolarına güvenilmemesini istedi", 3, "bayrak"), "5.01": ("Şirketin kontrolü el değiştirdi", 3, "yonetim"), "5.02": ("Yönetici değişikliği ya da ücret kararı", 2, "yonetim"),
    "5.03": ("Ana sözleşmesini değiştirdi", 1, "yonetim"), "5.04": ("Çalışanların hisse planında işlem durdu", 1, "yonetim"), "5.05": ("Etik kurallarını değiştirdi", 1, "yonetim"),
    "5.06": ("Paravan şirket olmaktan çıktı", 2, "diger"), "5.07": ("Genel kurul oylamasının sonucu", 1, "yonetim"), "5.08": ("Yönetim kuruluna aday gösterme süresi", 1, "yonetim"),
    "7.01": ("Yatırımcılara bilgi verdi", 1, "diger"), "8.01": ("Başka bir gelişme duyurdu", 1, "diger"),
}
_YIL, _CEY, _GEC = ("Yıllık raporunu verdi", 2, "bilanco"), ("Çeyrek raporunu verdi", 1, "bilanco"), ("Genel kurul çağrısı ve yönetici ücretleri", 1, "yonetim")
_KAYIT, _BELGE = ("İleride hisse ya da tahvil satabilmek için kayıt yaptırdı", 1, "sermaye"), ("Sattığı hisse ya da tahvilin belgesi", 1, "sermaye")
_ETKIN, _PAY = ("Yönetimi etkileyebilecek büyük ortaklık bildirimi", 2, "ortak"), ("%5'i aşan ortaklık bildirimi", 1, "ortak")          # şirketin kendi ortağı da olabilir, onun başka şirketteki payı da; liste ayırmaz
BELGE: Dict[str, Tuple[str, int, str]] = {
    "10-K": _YIL, "20-F": _YIL, "40-F": _YIL, "10-Q": _CEY, "10-KT": ("Geçiş dönemi raporunu verdi", 1, "bilanco"), "10-QT": ("Geçiş dönemi raporunu verdi", 1, "bilanco"), "6-K": ("Ara bildirim verdi", 1, "diger"),
    "10-K/A": ("Yıllık raporunu düzeltti", 2, "bilanco"), "20-F/A": ("Yıllık raporunu düzeltti", 2, "bilanco"), "40-F/A": ("Yıllık raporunu düzeltti", 2, "bilanco"), "10-Q/A": ("Çeyrek raporunu düzeltti", 2, "bilanco"),
    "NT 10-K": ("Yıllık raporunu geciktirdi", 3, "bayrak"), "NT 20-F": ("Yıllık raporunu geciktirdi", 3, "bayrak"), "NT 10-Q": ("Çeyrek raporunu geciktirdi", 3, "bayrak"), "NT 11-K": ("Çalışan planının raporunu geciktirdi", 1, "diger"),
    "DEF 14A": _GEC, "DEFA14A": ("Genel kurul için ek bilgi", 1, "yonetim"), "PRE 14A": ("Genel kurul çağrısının taslağı", 1, "yonetim"), "ARS": ("Ortaklara yıllık rapor", 1, "yonetim"),
    "DEFM14A": ("Birleşme için ortakların oyunu istiyor", 3, "sozlesme"), "PREM14A": ("Birleşme oylamasının taslağı", 2, "sozlesme"), "DEFC14A": ("Yönetim kurulu için rakip aday çıktı", 2, "yonetim"),
    "PREC14A": ("Yönetim kurulu için rakip aday çıktı", 2, "yonetim"), "PX14A6G": ("Bir ortak öteki ortaklara oy çağrısı yaptı", 1, "yonetim"), "PX14A6N": ("Bir ortak öteki ortaklara oy çağrısı yaptı", 1, "yonetim"),
    "SC 13D": _ETKIN, "SCHEDULE 13D": _ETKIN,
    "SC 13G": _PAY, "SCHEDULE 13G": _PAY, "SC 13G/A": _PAY, "SCHEDULE 13G/A": _PAY,
    "S-1": ("Halka hisse satmak için başvurdu", 2, "sermaye"), "F-1": ("Halka hisse satmak için başvurdu", 2, "sermaye"), "S-3": _KAYIT, "S-3ASR": _KAYIT, "F-3": _KAYIT, "F-3ASR": _KAYIT, "S-8": ("Çalışanlarına hisse ayırdı", 1, "sermaye"),
    "S-4": ("Birleşme ya da hisse değişimi belgesi", 2, "sozlesme"), "F-4": ("Birleşme ya da hisse değişimi belgesi", 2, "sozlesme"), "425": ("Birleşme hakkında duyuru", 2, "sozlesme"), "RW": ("Hisse satış başvurusunu geri çekti", 2, "sermaye"),
    "424B1": _BELGE, "424B2": _BELGE, "424B3": _BELGE, "424B4": _BELGE, "424B5": _BELGE, "424B7": _BELGE, "424B8": _BELGE, "FWP": _BELGE, "D": ("Halka arz dışında hisse sattığını bildirdi", 2, "sermaye"),
    "SC TO-I": ("Ortaklarına geri alım teklifi yaptı", 2, "sermaye"), "SC TO-T": ("Şirketi satın almak için teklif geldi", 3, "sozlesme"), "SC 14D9": ("Satın alma teklifine yanıt verdi", 3, "sozlesme"),
    "25": ("Bir menkul kıymetini borsadan çekti", 1, "sermaye"), "25-NSE": ("Borsa bir menkul kıymetinin kaydını sildi", 1, "sermaye"), "8-A12B": ("Bir menkul kıymetini borsaya kaydettirdi", 1, "sermaye"),
    "15-12B": ("Bildirim verme yükümlülüğünü bitirdi", 2, "sermaye"), "15-12G": ("Bildirim verme yükümlülüğünü bitirdi", 2, "sermaye"), "15-15D": ("Bildirim verme yükümlülüğünü bitirdi", 2, "sermaye"),
    "UPLOAD": ("Kurum şirkete soru sordu", 1, "diger"), "CORRESP": ("Şirket kurumun sorusunu yanıtladı", 1, "diger"), "11-K": ("Çalışan planının raporu", 1, "diger"), "13F-HR": ("Elindeki başka şirket hisselerinin listesi", 1, "diger"),
    "SD": ("Hammadde kaynakları raporu", 1, "diger"),
}
KONU = {"bilanco": "Bilanço", "yonetim": "Yönetim", "sozlesme": "Sözleşme", "sermaye": "Sermaye", "ortak": "Ortaklık", "bayrak": "Kırmızı bayrak", "diger": "Öteki"}
BASKA, EK = "Başka bir bildirim", "Önceki bildirimine ek"
TASINDI, SATILDI, BELIRSIZ = "Hissesini başka borsaya taşıdı", "Satın alındı, hissesi borsadan çıkıyor", "Borsadan çıkarma uyarısı ya da borsa değişikliği"
KALKTI, CIKIYOR = "Borsadan çıkarma uyarısı kalktı", "Bir kâğıdını kendi isteğiyle borsadan çekiyor"
# Kırmızı bayraklar: anahtar → (adı, hangi bildirimden okunduğu)
BAYRAK = {"gecikme": ("Geciken rapor", "NT 10-K, NT 10-Q ya da NT 20-F: şirket raporunu süresinde yetiştiremeyeceğini bildirdi"), "denetci": ("Denetçi değişikliği", "8-K, 4.01. madde: bağımsız denetçi ayrıldı ya da değiştirildi. Nedeni belgede yazar; olağan bir yenileme de olabilir"),
          "guven": ("Geri çekilen tablolar", "8-K, 4.02. madde: şirket daha önce yayımladığı mali tablolara güvenilmemesini istedi"), "borsa": ("Borsadan çıkarma uyarısı", "8-K, 3.01. madde: şirket borsanın bir koşulunu karşılamıyor. Başka borsaya geçen ya da satın alınan şirketler sayılmaz"),
          "iflas": ("İflas başvurusu", "8-K, 1.03. madde: şirket ya da bir bağlı ortaklığı için iflas ya da kayyum süreci başladı")}
_BAYRAK = {"4.01": "denetci", "4.02": "guven", "3.01": "borsa", "1.03": "iflas", "NT 10-K": "gecikme", "NT 10-Q": "gecikme", "NT 20-F": "gecikme"}
ICERI = {"3", "4", "5", "144"}          # yönetici ve ortakların kendi işlemleri: yılda yüzlercesi gelir, ayrı ekranın konusu
RAPOR = ("10-Q", "10-K", "10-QT", "10-KT")
YILLIK = ("10-K", "20-F", "40-F")


class Olay(NamedTuple):
    b: Bildirim
    adlar: Tuple[str, ...]           # en önemlisi önce
    onem: int
    konu: Tuple[str, ...]            # KONU anahtarları
    bayrak: str                      # BAYRAK anahtarı ya da boş


def _gun(ts: float) -> int:
    return tr.ymd(edgar.yerel(ts))


def _fark(a: int, b: int) -> int:
    """İki gün arasındaki takvim günü"""
    return (tr.to_date(a) - tr.to_date(b)).days


# 3.01 maddesinin kalıp sözleri. Koşullu cümle ("fiyat 1 doların üstünde kalırsa uyduğu yazılacak") uyarının parçasıdır, kalktığını söylemez.
_KALK = re.compile(r"matter is (now |hereby )?(closed|resolved)|now (complies|in compliance)|(has|had|have) (now |since |again )?(regained|returned to) compliance|regained compliance with")
_KOSUL = re.compile(r"\b(if|unless|until|once|should|whether|in the event|no assurance|will (provide|notify|send|be))\b")
_TASI = re.compile(r"(transfer|voluntar|mov(e|ing)\b|switch).{0,200}\blist(ing|ed)?\b|\blist(ing|ed)?\b.{0,200}(transfer|voluntar|mov(e|ing)\b|switch)")
_CEK = re.compile(r"voluntar\w+.{0,120}(delist|withdraw)|(delist|withdraw).{0,120}voluntar")
_UYMA = re.compile(r"not in compliance|non-?compliance|not compl(y|ied|iant)|no longer (in compliance|meet|satisf|compl)|fail(s|ed|ure|ing)? to (comply|satisfy|meet|maintain|timely|file|hold)|did not (comply|satisfy|meet|maintain|timely)|deficien|below (the )?(minimum|required|\$)")


def borsa_sozu(belge: str) -> str:
    """8-K belgesinin 3.01 bölümünden ne olduğu: "uyari", "kalkti" (şirket kurala yeniden uydu), "tasindi" (borsa değiştiriyor), "cikiyor" (kendi isteğiyle çekiliyor); kalıplardan biri yoksa boş."""
    t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", belge))).split()).lower()
    yer = [m.end() for m in re.finditer(r"item\s*3\.01", t)]
    if not yer:
        return ""
    a = next((i for i in yer if "delisting" in t[i:i + 60]), yer[0])
    son = re.search(r"item\s*\d\.\d\d\W", t[a + 150:])
    m = t[a:a + 150 + son.start()] if son else t[a:a + 6000]
    m = re.sub(r"^\W*notice of delisting.{0,90}?transfer of listing\W*", "", m)
    cum = re.split(r"(?<=[.;])\s+", m)
    if any(_KALK.search(c) and not _KOSUL.search(c) for c in cum):
        return "kalkti"
    if _UYMA.search(m):
        return "uyari"
    if any(_CEK.search(c) and not _TASI.search(c) for c in cum):
        return "cikiyor"
    return "tasindi" if any(_TASI.search(c) for c in cum) else "uyari" if "delist" in m else ""


def okunmus(xs: Sequence[Bildirim]) -> Dict[str, str]:
    """3.01 maddeli bildirimlerden belgesi daha önce okunmuş olanlar: {bildirim no: borsa_sozu}"""
    out = {b.no: cache.read("sec:301:" + b.no) for b in xs if b.tur == "8-K" and b.var("3.01")}
    return {k: v[0] for k, v in out.items() if v}


def borsa_okuma(s: Sirket, xs: Sequence[Bildirim], en: int = 12) -> Dict[str, str]:
    """okunmus() ve son beş yılın okunmamış belgeleri için arkada bir iş: her belge bir kez okunur, bitince ekran yenilenir."""
    bas, out = cal.today() - YIL * 10000, okunmus(xs)
    yok = [b for b in xs if b.tur == "8-K" and b.var("3.01") and b.gun >= bas and b.belge and b.no not in out][:en]

    def oku() -> bool:
        for b in yok:
            cache.get("sec:301:" + b.no, 3650 * 86400, lambda b=b: borsa_sozu(sec.belge(s.cik, b.no, b.belge).decode("utf-8", "replace")), src="SEC")
        return True
    if yok:
        req.run(f"sec:301:{s.cik}", oku, again=600)
    return out


def olaylar(xs: Sequence[Bildirim], okunan: Optional[Dict[str, str]] = None) -> List[Olay]:
    """Bildirimlerin gündelik karşılığı, verilen sırayla. Yöneticilerin kendi işlemleri (3, 4, 5, 144) girmez. okunan: 3.01 maddesinde ne yazdığı (borsa_okuma)."""
    kayit, silme = ([b.gun for b in xs if b.tur == t] for t in ("8-A12B", "25"))
    son = max((b.gun for b in xs), default=0)
    yakin = lambda gs, g: any(-10 <= _fark(x, g) <= 75 for x in gs)
    oku = {"uyari": MADDE["3.01"], "kalkti": (KALKTI, 2, "sermaye"), "tasindi": (TASINDI, 2, "sermaye"), "cikiyor": (CIKIYOR, 2, "sermaye")}

    def coz(b: Bildirim) -> Olay:
        t = b.tur[:-2] if b.tur.endswith("/A") else b.tur
        ek = b.tur != t                                      # düzeltme ya da ek bilgi: kendi başına yeni bir olay değildir, bir derece aşağıda durur
        if t != "8-K":
            ad, onem, konu = BELGE.get(b.tur) or BELGE.get(t) or (BASKA, 1, "diger")
            ek = ek and b.tur not in BELGE
            return Olay(b, (ad, EK) if ek else (ad,), max(1, onem - ek), (konu,), _BAYRAK.get(b.tur, ""))
        ms = [m for m in b.madde.split(",") if m in MADDE]
        q = {m: MADDE[m] for m in ms}
        if "3.01" in q:                                      # maddenin adı "uyarı ya da kaydın taşınması"dır; belge okunmadıysa yanındaki kayıtlara bakılır
            q["3.01"] = (SATILDI, 3, "sozlesme") if {"2.01", "5.01"} & set(ms) else oku[(okunan or {})[b.no]] if (okunan or {}).get(b.no) else (TASINDI, 2, "sermaye") if yakin(kayit, b.gun) and yakin(silme, b.gun) else (BELIRSIZ, 3, "bayrak") if _fark(son, b.gun) <= 75 else q["3.01"]
        if not q:
            return Olay(b, (BASKA,), 1, ("diger",), "")
        s = sorted(q, key=lambda m: (-q[m][1], m != "2.02", m))
        by = next((_BAYRAK[m] for m in s if m in _BAYRAK and q[m][2] == "bayrak"), "") if not ek else ""
        return Olay(b, tuple(q[m][0] for m in s) + ((EK,) if ek else ()), max(1, max(x[1] for x in q.values()) - ek), tuple(dict.fromkeys(q[m][2] for m in s)), by)

    return [coz(b) for b in xs if (b.tur[:-2] if b.tur.endswith("/A") else b.tur) not in ICERI]


def bayraklar(os: Sequence[Olay]) -> Dict[str, List[Olay]]:
    """Her kırmızı bayrağın olayları, yeniden eskiye; hiç yoksa boş liste."""
    return {k: sorted((o for o in os if o.bayrak == k), key=lambda o: -o.b.ts) for k in BAYRAK}


def yetisen(o: Olay, xs: Sequence[Bildirim]) -> Optional[Bildirim]:
    """Geciktirilen raporun sonradan gelen kendisi: aynı dönemin raporu, o hiç gelmediyse sonraki dönemin raporu. Üst üste geciken şirkette arada başka dönemlerin raporları gelir."""
    t = o.b.tur[3:].replace("/A", "")
    d = o.b.donem if o.b.donem and _fark(o.b.gun, o.b.donem) > 10 else 0                  # kimi şirket dönemin yerine bildirimin gününü yazıyor
    ys = sorted((b for b in xs if b.tur == t and b.ts > o.b.ts and b.donem), key=lambda b: b.ts)
    return next((b for b in ys if (abs(_fark(b.donem, d)) <= 10 if d else 10 < _fark(o.b.gun, b.donem) < 130)), None) or next((b for b in ys if b.donem > (d or o.b.gun)), None)


def bildirir(sym: str) -> bool:
    """SEC'e şirket olarak bildirim veriyor mu? Borsa fonlarının da kurum numarası vardır ama olay bildirmezler."""
    return bool(edgar.cik(sym)) and not etf.is_fund(inst.get(sym))


def disli(s: Sirket) -> bool:
    """Şirket yabancı kuruluş olarak mı bildirim veriyor (20-F, 40-F, 6-K)? 6-K'nın konusu kodlanmaz; hangisinin bilanço olduğu güvenle ayrılamaz."""
    y = next((b.tur for b in s.hepsi if b.tur in YILLIK), "")
    return y in ("20-F", "40-F") or not y and any(b.tur == "6-K" for b in s.hepsi) and not any(b.tur == "10-Q" for b in s.hepsi)


# --- bilanço günleri --------------------------------------------------------------------------------------------------------
class Duyuru(NamedTuple):
    b: Bildirim
    donem: int                       # ait olduğu çeyreğin sonu; rapor daha gelmediyse kestirilen gün
    tur: str                         # asil | on (asıl bilançodan önceki ön duyuru) | ara (çeyrek raporundan sonra, dönem bitmeden)


def _donemler(xs: Sequence[Bildirim], son: int) -> Dict[int, float]:
    """{çeyrek sonu: raporun (10-Q, 10-K) kabul anı}. Raporu gelmemiş son çeyrekler geçen yılın aynı çeyreğinden kestirilir, anı 0'dır."""
    out: Dict[int, float] = {}
    for b in xs:
        if b.tur in RAPOR and b.donem:
            out[b.donem] = min(b.ts, out.get(b.donem, b.ts))
    while out:
        ds = sorted(out)
        y = next((d for d in ds if 260 <= _fark(ds[-1], d) <= 290), 0)                    # sıradaki çeyreğin geçen yılki eşi
        g = tr.ymd(tr.to_date(y) + dt.timedelta(days=365)) if y else tr.ymd(tr.to_date(ds[-1]) + dt.timedelta(days=91))
        if g >= son or g <= ds[-1]:
            break
        out[g] = 0.0
    return out


def duyurular(xs: Sequence[Bildirim]) -> List[Duyuru]:
    """2.02 maddeli 8-K'lar, yeniden eskiye, ait oldukları çeyrekle.

    Dönemin raporundan önce birden çok açıklama varsa asıl bilanço, çeyrek sonuna uzaklığı şirketin alışkanlığına en yakın olandır; ondan öncekiler ön duyurudur.
    Bir öncekinin gününü yineleyen ya da asıl bilançoyu on gün içinde izleyen bildirim (toplantının yazıya dökümü) sayılmaz."""
    ev: Dict[int, Bildirim] = {}
    for b in sorted((b for b in xs if b.tur == "8-K" and b.var("2.02") and b.ts), key=lambda b: b.ts):
        ev.setdefault(_gun(b.ts), b)                         # aynı günün ikinci bildirimi aynı açıklamanın ekidir
    if not ev:
        return []
    rap = _donemler(xs, max(ev))
    ds = sorted(rap)
    kume: Dict[int, List[int]] = {}
    for g in ev:
        i = bisect_left(ds, g)
        kume.setdefault(ds[i - 1] if i else 0, []).append(g)
    once: Dict[int, List[int]] = {}
    for p, gs in kume.items():
        t = _gun(rap[p]) if rap.get(p) else 0
        q = [g for g in gs if not t or _fark(g, t) <= 1] or [g for g in gs[:1] if _fark(g, t) <= 10]
        once[p] = [g for i, g in enumerate(q) if ev[g].donem not in q[:i]]
    gec = lambda ps: [_fark(once[p][0], p) for p in ps if p and len(once[p]) == 1]
    out = []
    for p, gs in kume.items():
        q = once[p]
        ay = gec([x for x in once if x // 100 % 100 == p // 100 % 100])
        med = stats.median(ay if len(ay) > 2 else gec(once)) if p and len(q) > 1 else None
        asil = min(q, key=lambda g: (abs(_fark(g, p) - med), -g)) if med is not None else q[-1] if q else 0
        for g in gs:
            ek = g not in q and g <= max(q, default=0) or asil and 0 < _fark(g, asil) <= 10
            if not ek:
                out.append(Duyuru(ev[g], p, "asil" if g == asil else "on" if g in q and g < asil else "ara"))
    return sorted(out, key=lambda x: -x.b.ts)


COK = 40                        # çok belge veren bankada (JPMorgan yılda binlerce) arkada alınacak en çok eski dosya


def bildirimler(s: Sirket, yeter: Callable[[List[Bildirim]], bool], dosya: int = 2) -> Tuple[List[Bildirim], bool]:
    """(liste, yetti mi). Son bin bildirim yetmiyorsa eskilerin dosyaları da alınır; her biri bir istektir, bir kez iner ve ekranı bekletmez.
    İlk ikisi hemen istenir; daha çoğu gerekiyorsa hepsi arkada tek işte iner, bitince ekran bir kez yenilenir."""
    n, xs = min(COK, len(s.eski)), list(s.hepsi)

    def ekle(k: int) -> List[Bildirim]:
        return list({b.no: b for b in s.hepsi + edgar.eskiler(s, k)}.values())          # dosyaların sınırı kaydıkça aynı bildirim iki dosyada olabilir

    def topla() -> bool:
        return any(yeter(ekle(k)) for k in range(dosya + 1, n + 1)) or True
    for k in range(1, min(dosya, n) + 1):
        if yeter(xs):
            return xs, True
        try:
            with req.brief(0.3):
                xs = ekle(k)
        except FetchError:
            return xs, False
    if yeter(xs) or n <= dosya:
        return xs, True
    var = min(n, mdb.val("SELECT COUNT(*) FROM kv WHERE k LIKE ?", f"sec:dos:{s.cik}:%", default=0))
    if var > dosya:
        try:
            with req.brief(0.3):
                xs = ekle(var)
        except FetchError:
            pass
    if not yeter(xs) and var < n:
        req.run(f"sec:cok:{s.cik}", topla, again=3600)
        return xs, False
    return xs, yeter(xs) or n == len(s.eski)


def suruyor(s: Sirket) -> bool:
    """Eski bildirimler şu an arkada iniyor mu"""
    return req.busy(f"sec:cok:{s.cik}") or any(req.busy(f"kv:sec:dos:{s.cik}:{ad[-8:-5]}") for ad in s.eski[:2])


def gecmis(s: Sirket, yil: int = YIL) -> Tuple[List[Bildirim], int]:
    """(son beş yılı da içeren bildirim listesi, liste o kadar geri gitmiyorsa başladığı gün; gidiyorsa 0)"""
    bas = cal.today() - yil * 10000
    xs, tam = bildirimler(s, lambda q: bool(q) and q[-1].gun <= bas)
    return xs, 0 if tam or not xs else xs[-1].gun


# --- fiyatın yaptığı --------------------------------------------------------------------------------------------------------
Fiyat = Tuple[List[int], List[float], List[Optional[float]]]


def fiyatlar(r: dict, start: int = 0) -> Fiyat:
    """(günler, kapanışlar, aynı günlerin endeks kapanışı). Bölünmeye göre düzeltilmiş, temettüsüz: endeks de temettüsüzdür."""
    h = bars.hist(r["sym"], start)
    q = [(d, c) for d, c in zip(h["d"], h["c"]) if c]
    k = kiyas.of(r, start)
    at = bars.asof(k.d, k.c) if k else lambda d: None
    return [d for d, _ in q], [c for _, c in q], [at(d) for d, _ in q]


def ilk(b: borsa.Borsa, d: Sequence[int], ts: float) -> int:
    """Bildirimi fiyatlayan ilk kapanışın sırası; kapanış daha yoksa len(d)."""
    x = borsa.local(b, dt.datetime.fromtimestamp(ts, dt.timezone.utc))
    s = borsa.sessions(b, x.date())
    return (bisect_right if s and x >= s[-1][1] else bisect_left)(d, tr.ymd(x))


def olc(b: borsa.Borsa, ts: float, f: Fiyat) -> Dict[str, Any]:
    """Bildirimden önceki son kapanıştan 1., 5. ve 20. kapanışa getiri (r) ve endekse göre fark (x); o: önceki beş iş günündeki fark, d: tepki günü. Kapanış yoksa boş."""
    d, c, e = f
    out: Dict[str, Any] = {"d": 0, "o": None}
    out.update({k + str(n): None for n in ADIM for k in "rx"})
    i = ilk(b, d, ts)
    if not 1 <= i < len(d) or _fark(d[i], borsa.day_of(b, ts)) > 7:          # hisse o sırada işlem görmüyordu ya da kapanış daha gelmedi
        return out
    fark = lambda j, k: ((c[j] / c[k]) / (e[j] / e[k]) - 1) * 100 if e[j] and e[k] else None          # type: ignore[operator]
    out["d"] = d[i]
    for n in ADIM:
        j = i + n - 1
        if j < len(d):
            out[f"r{n}"], out[f"x{n}"] = (c[j] / c[i - 1] - 1) * 100, fark(j, i - 1)
    if i >= 6:
        out["o"] = fark(i - 1, i - 6)
    return out


def olagan(f: Fiyat, yil: int = YIL) -> Optional[float]:
    """Hissenin olağan günü: son beş yılın ortanca günlük değişimi, yönüne bakmadan, %"""
    d, c, _ = f
    i = bisect_left(d, d[-1] - yil * 10000) if d else 0
    v = [abs(b / a - 1) * 100 for a, b in zip(c[i:], c[i + 1:])]
    return stats.median(v) if len(v) >= 60 else None


def saat(b: borsa.Borsa, ts: float) -> str:
    """B açılıştan önce, S seans içinde, A kapanıştan sonra; borsanın kapalı olduğu gün T"""
    x = borsa.local(b, dt.datetime.fromtimestamp(ts, dt.timezone.utc))
    s = borsa.sessions(b, x.date())
    return "T" if not s else "B" if x < s[0][0] else "A" if x >= s[-1][1] else "S"


def ozet(xs: Iterable[Optional[float]]) -> Optional[Dict[str, float]]:
    """n, ort (büyüklük), med (yönlü ortanca), buy (ortanca büyüklük), art, dus, hi, lo"""
    v = [x for x in xs if x is not None]
    return {"n": len(v), "ort": sum(map(abs, v)) / len(v), "yon": sum(v) / len(v), "med": stats.median(v), "buy": stats.median([abs(x) for x in v]), "art": sum(x > 0 for x in v), "dus": sum(x < 0 for x in v), "hi": max(v), "lo": min(v)} if v else None


def _yeter(xs: List[Bildirim]) -> bool:
    return sum(x.tur == "asil" for x in duyurular(xs)) >= ADET or bool(xs) and _fark(cal.today(), xs[-1].gun) > (YIL + 1) * 366


def _hesap(r: dict, s: Sirket, xs: List[Bildirim], tam: bool, f: Fiyat) -> dict:
    b = borsa.of(r)
    assert b is not None
    hep, q, n = duyurular(xs), [], 0
    for x in hep:
        if x.tur == "ara":
            continue
        n += x.tur == "asil"
        if n > ADET or n == ADET and x.tur == "on" and q[-1]["tur"] == "asil" and q[-1]["donem"] != x.donem:
            break
        q.append(dict({"no": x.b.no, "ts": x.b.ts, "gun": _gun(x.b.ts), "donem": x.donem, "tur": x.tur, "saat": saat(b, x.b.ts), "url": edgar.adres(s.cik, x.b)}, **olc(b, x.b.ts, f)))
    u = olagan(f)
    z = ozet(x["r1"] for x in q)
    return {"rows": q, "ozet": z, "olagan": u, "kat": z["ort"] / u if z and u else None, "ara": sum(x.tur == "ara" and x.b.ts >= q[-1]["ts"] for x in hep) if q else 0, "tam": tam, "ilk": f[0][0] if f[0] else 0, "son": f[0][-1] if f[0] else 0}


def _etiket(xs: List[Bildirim], tam: bool, f: Fiyat) -> str:
    b = next((b for b in xs if b.tur == "8-K" and b.var("2.02")), None)
    q = next((b for b in xs if b.tur in RAPOR), None)
    return ":".join(map(str, (VER, b.no if b else "", q.no if q else "", len(xs) if not tam else 0, int(tam), len(f[0]), f[0][0] if f[0] else 0, f[0][-1] if f[0] else 0)))


def tepki(sym: str, wait: float = 8.0) -> Optional[dict]:
    """Son yirmi bilançonun ardından fiyat: {rows, ozet, olagan, kat, …}. SEC'e bildirim vermiyorsa ya da bilanço günü bildirimlerden çıkmıyorsa None.
    Liste ya da fiyat geçmişi daha elde değilse FetchError (çoğu kez Slow) fırlar; gelince ekran kendiliğinden yenilenir."""
    r = inst.get(sym)
    s = edgar.sirket(sym, wait) if r and borsa.of(r) else None
    if not r or not s or disli(s):
        return None
    xs, tam = bildirimler(s, _yeter)
    f = fiyatlar(r, tr.ymd(cal.date() - dt.timedelta(days=366 * (YIL + 1))))
    return cache.keep("sec:tep:" + sym, _etiket(xs, tam, f), lambda: _hesap(r, s, xs, tam, f), src="Hesaplandı")


def hazir(sym: str) -> Optional[dict]:
    """tepki(), yalnız eldekiyle ve ağa gitmeden; bildirim listesi ya da uzun fiyat geçmişi yoksa None. Listeler ve öteki ekranlar için."""
    x = cache.read("sec:tep:" + sym)
    if x and x[0]["son"] >= tr.ymd(cal.date() - dt.timedelta(days=10)):
        return x[0]
    r = inst.get(sym)
    b = borsa.of(r) if r else None
    n = edgar.cik(sym) if b else 0
    v = cache.read(f"sec:dos:{n}") if n else None
    if not v or not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1 OFFSET 250", r["id"]):              # type: ignore[index]
        return x[0] if x else None
    k = v[0]
    s = Sirket(n, k["ad"], k["sic"], k["ye"], k["sinif"], [Bildirim(*q) for q in k["d"]], k["eski"], cache.Meta())
    if disli(s):
        return None
    try:
        with req.brief(0):
            f = fiyatlar(r, tr.ymd(cal.date() - dt.timedelta(days=366 * (YIL + 1))))                     # type: ignore[arg-type]
    except (FetchError, UserError):
        return None
    return _hesap(r, s, s.hepsi, not s.eski, f)                                                          # type: ignore[arg-type]


def hazirlar(ks: Sequence[str]) -> Dict[str, dict]:
    """Kodlardan geçmiş bilanço tepkisi eldeki verilerle çıkanlar; ağa gitmez. Binlerce kodda da hızlıdır: yalnız bildirim listesi ya da hesabı duranlara bakar."""
    var = set(mdb.col("SELECT k FROM kv WHERE k LIKE 'sec:tep:%' OR k LIKE 'sec:dos:%'"))
    xs = ((k, hazir(k)) for k in ks if f"sec:tep:{k}" in var or f"sec:dos:{edgar.cik(k)}" in var) if var else ()
    return {k: t for k, t in xs if t and t["ozet"]}


def yazi_tura(k: int, n: int) -> float:
    """Yönü rastlantı olan n açıklamada, bir yönün en az k kez gelme olasılığı (iki yönlü), %"""
    return min(100.0, 200.0 * sum(math.comb(n, i) for i in range(max(k, n - k), n + 1)) / 2 ** n)


def oynak(xs: Iterable[Optional[float]], u: float) -> int:
    """Olağan gününden çok oynadığı kez. Olağan gün ortanca olduğundan rastgele günlerin de yarısı böyledir."""
    return sum(abs(x) > u for x in xs if x is not None)


def etkili(k: int, n: int) -> bool:
    """n olayın k'sinde fiyat olağandan çok oynadıysa bu rastlantıyla açıklanamayacak kadar çok mu? Ortalamadan farkı: tek bir sert gün sonucu değiştirmez."""
    return 2 * k > n and yazi_tura(k, n) <= 5


def cumle(t: Optional[dict]) -> str:
    """Tepkinin tek cümlesi. Yönü ağır basıyorsa (üçte iki) yalnız o yön yazılır. Az açıklamada boş."""
    z = (t or {}).get("ozet")
    if not z or z["n"] < AZ or not t["kat"]:                                                             # type: ignore[index]
        return ""
    n, k = z["n"], t["kat"]                                                                              # type: ignore[index]
    o, kat = tr.pct(z["ort"], 1), tr.fmt(k, 0 if k >= 5 else 1)
    if 3 * z["dus"] >= 2 * n:
        return f"Son {n} açıklamanın {tr.suf(str(z['dus']), 'nde')} düştü; ortalama hareketi {o}, olağan gününün {kat} katı."
    if 3 * z["art"] >= 2 * n:
        return f"Son {n} açıklamanın {tr.suf(str(z['art']), 'nde')} yükseldi; ortalama hareketi {o}, olağan gününün {kat} katı."
    return f"Son {n} açıklamanın {tr.suf(str(z['art']), 'nde')} yükseldi, {tr.suf(str(z['dus']), 'nde')} düştü; ortalama hareketi {o}, olağan gününün {kat} katı."


def tepki_cumlesi(sym: str) -> str:
    """Başka ekranlar için: geçmiş bilanço tepkisinin tek cümlesi, yalnız eldekiyle; bilinmiyorsa boş."""
    return cumle(hazir(sym))


SAAT = {"A": "kapanıştan sonra", "B": "açılıştan önce", "S": "seans içinde", "T": "tatil günü"}


def bilanco_gunleri(sym: str) -> List[dict]:
    """Fiyat grafiğindeki bilanço işaretleri, eskiden yeniye: {d: tepki günü, k: "F", t: söz, cmd, no}. Ağı beklemez: liste elde değilse arkada istenir, boş döner ve ekran gelince yenilenir."""
    try:
        s = edgar.sirket(sym, 0)
    except FetchError:
        return []
    r = inst.get(sym)
    b = borsa.of(r) if r else None
    if not s or not b or disli(s):
        return []
    f = fiyatlar(r) if mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"]) else ([], [], [])     # type: ignore[index,arg-type]
    out = []
    for x in duyurular(s.hepsi):
        q = olc(b, x.b.ts, f)
        ad = {"asil": "Bilanço açıklandı", "on": "Bilançosu için ön duyuru yaptı", "ara": "Çeyrek ortasında sonuç duyurdu"}[x.tur]
        out.append({"d": q["d"] or _gun(x.b.ts), "k": "F", "t": f"{ad} · {tr.pct(q['r1'], 1, True)}" if q["r1"] is not None else ad, "cmd": f"{sym} ERN", "no": x.b.no})
    return out[::-1]


# --- olay sayımı ------------------------------------------------------------------------------------------------------------
SAYIM: Tuple[Tuple[str, str], ...] = (("2.02", "Bilanço açıkladı"), ("5.02", MADDE["5.02"][0]), ("1.01", MADDE["1.01"][0]), ("1.02", MADDE["1.02"][0]), ("2.01", MADDE["2.01"][0]), ("2.03", MADDE["2.03"][0]), ("2.05", MADDE["2.05"][0]), ("2.06", MADDE["2.06"][0]),
                                      ("3.02", MADDE["3.02"][0]), ("4.01", MADDE["4.01"][0]), ("4.02", MADDE["4.02"][0]), ("3.01", MADDE["3.01"][0]), ("5.01", MADDE["5.01"][0]), ("5.07", MADDE["5.07"][0]), ("7.01", MADDE["7.01"][0]), ("8.01", MADDE["8.01"][0]), ("NT", "Raporunu geciktirdi"))


def turler(b: Bildirim, okunan: Optional[Dict[str, str]] = None) -> Set[str]:
    """Bildirimin sayıldığı türler. Aynı bildirimde bilanço da varsa öteki maddeler sayılmaz: o günün hareketi bilançonundur. 3.01 yalnız uyarıysa sayılır."""
    if b.tur in ("NT 10-K", "NT 10-Q", "NT 20-F"):
        return {"NT"}
    if b.tur != "8-K":
        return set()
    ms = {m for m, _ in SAYIM if b.var(m)}
    if "3.01" in ms and ((okunan or {}).get(b.no, "uyari") != "uyari" or b.var("2.01") or b.var("5.01")):
        ms.discard("3.01")
    return {"2.02"} if "2.02" in ms else ms


def say(r: dict, xs: Sequence[Bildirim], f: Fiyat) -> Dict[str, List[dict]]:
    """Tür → son beş yılın olayları ve ardından fiyat, yeniden eskiye. Aynı güne düşen iki bildirim bir kez sayılır; bilançonun fiyatlandığı güne düşen öteki bildirimler sayılmaz."""
    b = borsa.of(r)
    out: Dict[str, List[dict]] = {}
    if b is None or not f[0]:
        return out
    bas, var = max(f[0][0], cal.today() - YIL * 10000), set()
    oku = okunmus(xs)
    hep = [(x, ts, olc(b, x.ts, f)) for x, ts in ((x, turler(x, oku)) for x in sorted(xs, key=lambda x: -x.ts) if x.gun >= bas and x.ts) if ts]
    bil = {q["d"] for _, ts, q in hep if "2.02" in ts}
    for x, ts, q in hep:
        for t in ts:
            if q["r1"] is not None and (t, q["d"]) not in var and (t == "2.02" or q["d"] not in bil):
                var.add((t, q["d"]))
                out.setdefault(t, []).append(dict(q, ts=x.ts, no=x.no, belge=x.belge))
    return out


def eldekiler() -> List[str]:
    """Bildirim listesi de uzun fiyat geçmişi de elde olan ABD hisseleri; şirket başına bir kâğıt."""
    no = {int(k[8:]) for k in mdb.col("SELECT k FROM kv WHERE k LIKE 'sec:dos:%'") if k[8:].isdigit()}
    if not no:
        return []
    kod: Dict[int, str] = {}
    for k, n in edgar.numaralar().items():
        r = inst.get("US:" + k.replace("-", ".")) if n in no and n not in kod else None
        if r and mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1 OFFSET 250", r["id"]):
            kod[n] = r["sym"]
    return sorted(kod.values())


def havuz() -> Dict[str, Any]:
    """Eldeki bütün şirketlerin olayları: {"n": şirket sayısı, "t": {tür: [[r1, x1, x20, hareketin olağan güne oranı], …]}}"""
    ks = eldekiler()

    def hesap() -> Dict[str, Any]:
        t: Dict[str, List[list]] = {}
        var = 0
        for sym in ks:
            r, v = inst.get(sym), cache.read(f"sec:dos:{edgar.cik(sym)}")
            try:
                f = fiyatlar(r, cal.today() - (YIL + 1) * 10000) if r and v else ([], [], [])
            except (FetchError, UserError):
                continue
            u = olagan(f)
            if not u:
                continue
            var += 1
            for a, q in say(r, [Bildirim(*x) for x in v[0]["d"]], f).items():                            # type: ignore[arg-type,index]
                t.setdefault(a, []).extend([x["r1"], x["x1"], x["x20"], abs(x["r1"]) / u] for x in q)
        return {"n": var, "t": t}

    son = mdb.val("SELECT MAX(fetched) FROM kv WHERE k LIKE 'sec:dos:%'", default=0) or 0
    return cache.keep("sec:havuz", f"{VER}:{len(ks)}:{int(son)}:{cal.today()}", hesap, src="Hesaplandı")


# --- alarm ------------------------------------------------------------------------------------------------------------------
IZLE = 30                        # bildirimleri yoklanan en çok şirket


def izlenenler() -> List[str]:
    """Portföydeki ve izleme listelerindeki hisselerden SEC'e bildirim verenler, önce portföy; en çok 30"""
    from . import pf
    xs = [x["sym"] for x in pf.holdings()] + [k for r in udb.col("SELECT syms FROM watch ORDER BY ord,id") for k in (r or "").split(",")]
    return [k for k in dict.fromkeys(xs) if k and bildirir(k)][:IZLE]


def _kabul(x: dt.datetime) -> dt.datetime:
    """Kurumun en son belge aldığı an, New York saatiyle: iş günü 6.00 ile 22.00 arası şimdi, dışında son kapanışı"""
    if x.weekday() < 5 and 6 <= x.hour < 22:
        return x
    g = x if x.hour >= 22 and x.weekday() < 5 else x - dt.timedelta(days=1)
    while g.weekday() > 4:
        g -= dt.timedelta(days=1)
    return g.replace(hour=22, minute=0, second=0, microsecond=0)


def yokla(ks: Sequence[str]) -> bool:
    """Alarmı olan hisselerin bildirim listesini tazeler; boş kod izlenenler() demektir. Şirket başına üç saatte bir istek, hepsi arkada tek işte ve sırayla.
    Kurumun belge almadığı gece ve hafta sonunda son kapanıştan sonra bir kez sorulur. Dönen: iş başladı mı"""
    hep = list(dict.fromkeys(k for q in ks for k in ([q] if q else izlenenler()) if edgar.cik(k)))[:IZLE]
    now = time.time()
    son = min(now - edgar.TAZE, _kabul(edgar.yerel(now)).timestamp())
    var = {k: f or 0 for k, f in mdb.tuples("SELECT k,fetched FROM kv WHERE k LIKE 'sec:dos:%'")}
    eski = [k for k in hep if var.get(f"sec:dos:{edgar.cik(k)}", 0) < son]

    def al() -> bool:
        hata = 0
        for k in eski:
            try:
                edgar.sirket(k, 20)
            except FetchError as e:
                hata += 1
                if hata > 2:                         # kaynak kapalı: ötekiler sonraki turda
                    raise e
        return hata < len(eski)
    if eski:
        req.run("sec:izle", al, thread=True, again=600)
    return bool(eski)


def _yeniler(ks: Sequence[str], bas: float) -> List[Tuple[str, Olay]]:
    """Bu andan sonra verilmiş önemli bildirimler, eskiden yeniye; yalnız eldeki listelerden"""
    out = []
    for k in ks:
        v = cache.read(f"sec:dos:{edgar.cik(k)}")
        xs = [Bildirim(*q) for q in v[0]["d"][:80]] if v else []
        out += [(k, o) for o in olaylar(xs, okunmus(xs)) if o.b.ts >= bas and o.onem > 1]
    return sorted(out, key=lambda t: t[1].b.ts)


def alarm(sym: str, st: Dict[str, Any]) -> List[Tuple[str, dict]]:
    """Alarm kurulduktan sonra gelen önemli bildirimler: [(söz, {"sym", "cmd"})]. Boş sym izlenenler() demektir. st alarmın durumudur:
    "from" kuruluş anı, "seen" haber verilmiş bildirimler. Program bir aydan uzun kapalı kaldıysa yalnız son ay bildirilir."""
    bas, out = max(st.get("from") or 0, time.time() - 30 * 86400), []
    gor = {n: ts for n, ts in st.get("seen") or [] if ts >= bas}
    for k, o in _yeniler([sym] if sym else izlenenler(), bas):
        if o.b.no not in gor:
            gor[o.b.no] = o.b.ts
            out.append((f"{k.partition(':')[2]}: {' · '.join(o.adlar[:3])}", {"sym": k, "cmd": f"{k} KAP"}))
    st["seen"] = sorted(([n, ts] for n, ts in gor.items()), key=lambda x: x[1])
    return out


def son_onemli(ks: Sequence[str]) -> Optional[Tuple[str, Olay]]:
    """Bu hisselerin en son önemli bildirimi, eldeki listelerden: (hisse, olay)"""
    return next(iter(_yeniler(ks, 0)[::-1]), None)


def onemli_gunler(sym: str, gun: int = 365) -> Optional[List[int]]:
    """Alarm geçmişte kurulu olsaydı çalacağı günler, eldeki listeden; liste yoksa None"""
    v = cache.read(f"sec:dos:{edgar.cik(sym)}")
    if not v:
        return None
    bas = tr.ymd(cal.date() - dt.timedelta(days=gun))
    xs = [Bildirim(*q) for q in v[0]["d"]]
    return sorted(o.b.gun for o in olaylar(xs, okunmus(xs)) if o.onem > 1 and o.b.gun >= bas)

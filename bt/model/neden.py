"""Bir hisse neden oynadı? Bölüşüm (bolusum.py) ile o günün kanıtları tartılır.

Güç elle verilmez, ölçülür: 2026'da o tür haberin girdiği seansların yüzde kaçında hisse piyasadan iki olağan dalgadan çok ayrıştı? Sıradan bir seansta 7.
%20 ve üstü güçlü (3), %14–20 orta (2), %9–14 zayıf (1); altındaki neden sayılmaz. Yön de ölçümden gelir. Ölçümü nedenolcu.py yapar, NEDEN ekranı gösterir.
Örneği az üç tür (ceza, kaza, faaliyetin durması) zayıf sayılır.
Ölçüsü küçük olan, hareketle ters yönde olan ve hareketin sonucu olan (hacim, zirve, tavan) neden sayılmaz. Elenenler de nedeniyle birlikte döner:
yanlış neden, boş nedenden kötüdür. Hiçbir cümle kesinlik ileri sürmez, "olası neden" der.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from bisect import bisect_right
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

from .. import dil
from ..core import bus, cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import news
from . import bars, bolusum as B, borsa, edgar, fin, gun, haberad, inst, kapx, market

GUC = {3: "güçlü", 2: "orta", 1: "zayıf"}
OLAGAN = 2.0                     # kendine özgü bölüm olağan dalganın bu kadar katını geçmiyorsa gün olağandır
SEANS = 3                        # bakılan bildirimler: o seansın ve önceki iki seansın
BOS = "Bilinen neden yok"
GENEL = ("piyasa", "sektor", "kur")          # şirketin dışından gelen nedenler


def _k(guc: int, ad: str, s: str, cmd: str = "", yon: int = 0, k: str = "", sira: int = 50, **kw) -> dict:
    """guc 3–1; ad tablo hücresine sığan kısa hali; s tam cümle; yon +1 yükseltir, −1 düşürür, 0 bilinmiyor; k türü; sira aynı güçteki kanıtların önceliği."""
    return dict(guc=guc, ad=ad, s=s, cmd=cmd, yon=yon, k=k, sira=sira, **kw)


def _yuzde(x: float, dec: int = 1) -> str:
    """8.68 → 8,7'si; ondalığı sıfırsa yazılmaz"""
    t = tr.fmt(x, dec)
    return tr.suf(t[:-2] if t.endswith(",0") else t)


def _soru(n: int) -> str:
    return ",".join("?" * n)


# === KAP bildirimlerinin anlamı =========================================================================================
# Rutin: fiyatı oynatması beklenmeyen açıklamalar
RUTIN = re.compile(r"atama|atanma|istifa|gorev(?:den|e|i|lend| dag| deg)|ayril(?:ma|is)|komite|kurulu? (?:uye|baskan)|(?:yonetim|organizasyon)\w* (?:degis|yapilan)|adres|polic|yatirimci (?:iliski|bulten|sunum|webinar)|yatirimcilar|genel kurul|esas sozlesme|"
                   r"tahvil|bono|eurobond|kira sertifika|borclanma|varlik kiralama|\bihrac|itfa|kupon|derecelendirme|kredi not|net aktif deger|prim uretim|yazilan prim|surdurulebilir|turquality|odul|award|takvim|likidite sag|piyasa yap|sendikasyon|"
                   r"kredi (?:sozles|anlas|kullan|limit|onay|temin)|toplu is|merkez(?:i|imiz)? deg|\bsube|internet|web site|degerleme (?:rapor|sirket|firma)|duzeltme|vekalet|imza yetki|mkk|saklama|fon kurul|portfoy|gelen soru|sermaye avans|denetim|denetci|bilgi formu|"
                   r"politika|teknopark|ar-?ge merkez|bagis|etik|kurumsal yonetim|islem yasag|varant|teblig|izahname|tertip|fon(?:un)? kullan|pay grub|kayitli sermaye|zaman asim|unvan|iletisim|hukuk musavir|rekortmen|surec iptal|"
                   r"sorumluluk sigorta|yer teslim|kesin kabul|gecici kabul|fiyat istikrar|kuresel ilkeler|kamuoyu (?:acikla|duyuru|bilgi)|"
                   r"yonetici|genel mudur|irtibat buro|varlik finansman|ictuzuk|ic tuzuk|oturum sonucu|stg artis|tescil|istirak edil|taahhut|bist pay endeks|magaza (?:acil|sayi)|analist|toplanti|konsolide (?:finansal|mali)|tasfiye")
BAGLI = re.compile(r"bagli ort|istirak|grup sirket|%\s?100|kolaylastir")
IPTAL = re.compile(r"iptal|vazgec|kaldiril|geri cek|\bfesih|\bfesh|sona er|sonlan|durdurul|reddedil|iadesi|varilama|katilinma|gerceklesme(?:me|yec)")

# (tür, kısa ad, güç, yön, sıra, desen, bunlar geçiyorsa değil). İlk uyan geçerlidir. Yön bilinmiyorsa 0.
_r = re.compile
OZEL: List[Tuple[str, str, int, int, int, Any, Any]] = [
    ("borc", "Ödeme güçlüğü süreci", 3, 0, 5, _r(r"temerrut|konkordato|iflas|odeme guclug|odenememe|odenmeme|kayyim|haciz|gerceklestirilememe|tedrici tasfiye|kesin muhlet|tmsf|yeniden yapilandir|odemelerinde yasanan|gecikmeler"), _r(r"tahsili gecikmis")),
    ("ceza", "Soruşturma ya da ceza", 1, 0, 16, _r(r"sorusturma|gozalt|tutukla|idari (?:para )?ceza|para cezasi|sulh ceza|savcili|el konul|vergi (?:incele|ceza|ziya)|suc duyuru|rekabet kurulu"), _r(r"\bizni|\bizin|onay|bulunmad|benzerli")),
    ("sermaye", "", 0, 0, 0, _r(r"bedelsiz|bedelli|tahsisli|sermaye (?:art|azal)"), None),
    ("gerial", "Geri alım programı", 2, 1, 10, _r(r"geri al[iı]"), _r(r"bono|borclanma|menkul kiymet|ucretlendirme|fonlar|web site|ruchan|tahvil")),
    ("temettu", "", 0, 0, 0, _r(r"kar pay|temettu|kar dagit"), None),
    ("teklif", "Pay alım teklifi", 3, 0, 4, _r(r"pay alim teklif|gonullu.*teklif|zorunlu.*teklif"), None),
    ("kontrol", "Ortaklık değişiyor", 3, 0, 4, _r(r"cogunluk|hakim (?:ortak|pay)|yonetim kontrol|kontrol(?:u|un) (?:deg|dev)"), _r(r"unvan|\bnevi|finansal sonuc")),
    ("ortak", "Ortaklık payı değişiyor", 2, 0, 12, _r(r"ortag(?:i|in|imiz)\w* pay|pay sahipl|ortaklik yapi|stratejik (?:ortak|yatirimci)|(?:pay|hisse)(?:lar)?(?:i|inin|larinin)? dev[ir]"), _r(r"duzeltme|portfoy yonet")),
    ("birlesme", "Birleşme ya da bölünme", 1, 0, 12, _r(r"\bbirlesme|bolunme"), None),
    ("arz", "Halka arz planı", 1, 1, 12, _r(r"halka arz"), _r(r"fon|sertifika|dagitim esas|sonuc|tamamlan|endeks|tahvil")),
    ("afet", "Kaza ya da afet", 1, -1, 8, _r(r"yangin|\bsel (?:olay|baskin|felaket)|deprem|patlama|\bkaza(?:si)?\b|siber saldiri"), None),
    ("", "", 0, 0, 0, RUTIN, None),
    ("dava", "Dava", 0, 0, 23, _r(r"dava|mahkeme|tahkim|\bicra t"), None),
    ("rezerv", "Rezerv ya da maden", 1, 1, 11, _r(r"rezerv|kesif|sondaj|cevher|maden (?:kaynak|ruhsat)"), _r(r"rezerv yapi|sozlesme")),
    ("kapasite", "Kapasite artışı", 1, 1, 14, _r(r"kapasite|devreye al|uretime (?:bas|gec)|faaliyete (?:bas|gec)|seri uretim"), None),
    ("isbirligi", "İş birliği", 1, 1, 18, _r(r"is ?birli|mutabakat|niyet (?:mektub|anlas)|ortak girisim|protokol|ortaklik kurul"), None),
    ("is", "Yeni iş", 1, 1, 9, _r(r"siparis|sozles|ihale|is iliski|yeni is\b(?! firsat)|teslimat|tedarik|anlasma|kontrat|distribut|bayilik|satis duyuru|imzalan"),
     _r(r"ihale (?:ilan|duyur)|ihalesine katil|kredi|finansman|\bkira|leasing|likidite|toplu is|aracilik|danisman|sponsor|reklam|gizlilik|opsiyon")),
    ("yatirim", "Yatırım", 1, 1, 20, _r(r"yatirim (?:karar|tesvik|plan|harca|hak)|yatirimi(?:n|m)?|fabrika|tesis|santral|\bges\b|\bres\b|temel atma|\bced\b|insaat"), _r(r"yatirimci|finansal yatirim|girisim sermaye")),
    ("izin", "İzin, ruhsat ya da patent", 0, 1, 21, _r(r"ruhsat|patent|lisans|sertifika|onay|\bfda\b|\bizin|akredit|yetkilend"), None),
    ("beklenti", "Şirketin beklentisi", 3, 0, 13, _r(r"beklenti|ongoru|hedefler|revize"), None),
    ("sonuc", "Finansal sonuçlar", 3, 0, 15, _r(r"finansal (?:sonuc|tablo)|bilanco|net kar|mali tablo|ceyrek"), None),
    ("veri", "Satış ve üretim verisi", 0, 0, 22, _r(r"uretim (?:mik|veri|rakam|ade)|satis (?:ade|mik|veri|rakam|bilgi)|on satis|konut satis|trafik|yolcu"), None),
    ("alim", "Satın alma", 1, 0, 19, _r(r"satin al|devral|(?:pay|hisse)(?:lari)?(?:nin|n)? al|edin(?:im|il)"), None),
    ("satis", "Varlık satışı", 1, 0, 19, _r(r"satis|elden cikar"), None),
]
KONU: Dict[str, str] = {
    "Yeni İş İlişkisi": "is", "İhale Süreci / Sonucu": "is", "Sözleşme İmzalanması": "is", "Finansal Rapor": "rapor",
    "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim": "temettu", "Kar Payı Avansı Ödemesi İşlemlerine İlişkin Bildirim": "temettu",
    "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim": "sermaye", "Sermaye Artırımı veya Azaltımı Bildirimi": "sermaye",
    "Birleşme İşlemlerine İlişkin Bildirim": "birlesme", "Bölünme İşlemlerine İlişkin Bildirim": "birlesme", "Pay Alım Teklifi Yoluyla Pay Toplanmasına İlişkin Bildirim": "teklif",
    "Finansal Duran Varlık Edinimi": "alim", "Finansal Duran Varlık Satışı": "satis", "Maddi Duran Varlık Alımı": "alim", "Maddi Duran Varlık Satımı": "satis",
    "Haber ve Söylentilere İlişkin Açıklama": "haber", "Geleceğe Dönük Değerlendirmeler": "beklenti",
    "Faaliyetlerin Kısmen veya Tamamen Durdurulması ya da İmkansız Hale Gelmesi": "durma", "TTK'nın 376. Maddesi Kapsamında Yapılan İşlemler": "ozkaynak",
    "Ortaklık Aleyhine Dava Açılması veya Davaya İlişkin Gelişmeler": "dava", "Özel Durum Açıklaması": "*"}
SABIT = {"haber": ("Basındaki habere açıklama", 3, -1, 16), "durma": ("Faaliyet durdu", 1, -1, 8), "ozkaynak": ("Sermaye kaybı", 0, -1, 16)}
DIGER = ("diger", "Şirket açıklaması", 1, 0, 30)                                  # özel durum açıklaması; türü başlığından anlaşılmıyor
_AD = {x[0]: x[1:5] for x in OZEL if x[1]}


OLCU_PROGRAM = ("Geri alım programı, şirketin %3'ünden büyük", "Geri alım programı, şirketin %1–3'ü")


def sinif(konu: str, baslik: str) -> Optional[Tuple[str, str, int, int, int]]:
    """KAP bildirimi fiyatı oynatabilecek türdense (tür, kısa ad, güç, yön, sıra); rutinse ya da başlığından anlaşılmıyorsa None."""
    t, f = KONU.get(konu.strip(), ""), tr.fold(baslik or "")
    if t == "*":
        t = next((x[0] or "rutin" for x in OZEL if x[5].search(f) and not (x[6] and x[6].search(f))), "")
        if not t:
            return None if not f.strip(" -.") or BAGLI.search(f) else DIGER
    if t in ("", "rutin"):
        return None
    son, bagli = bool(IPTAL.search(f)), bool(BAGLI.search(f))
    if t == "rapor":
        return t, "Finansal rapor", 3, 0, 3
    if t == "sermaye":
        return None if re.search(r"bagli ort|istirak|geri alinan", f) or RUTIN.search(f) and not re.search(r"sermaye|bedel|tahsis", f) else _sermaye(f, son)
    if t == "temettu":
        if re.search(r"dagitilma(?:ma|yac)|dagitim yapilma|dagitmama", f):
            return t, "Temettü dağıtmama kararı", 1, -1, 12
        if re.search(r"odeme(?:si)? tarih|odemeleri|hak kullanim|tamamlan|politika|tarihinin", f):          # tarih bildirimi; karar daha önce belliydi
            return None
        return t, "Temettü kararı", 1, 1, 15
    ad, g, y, s = SABIT.get(t) or _AD[t]
    if t == "borc":
        return t, ad, 2 if bagli else g, y, s
    if t == "ceza" and re.search(r"lehimize|beraat|iptal|sonuc", f):
        return t, "Soruşturma sonucu", 1, 0, s
    if t == "dava" and "lehimize" in f:
        return t, "Lehine sonuçlanan dava", 1, 1, s
    if t == "is" and re.search(r"kredi|ihale (?:ilan|duyur)|katilim", f):
        return None
    if t == "is" and son:
        return t, "Sözleşme feshi ya da iptali", 2, -1, s
    if t == "teklif":
        return None if "gunluk" in f else (t, ad, 1 if son or "tamamlan" in f else g, 0, s)
    if t == "ortak" and re.search(r"ortag(?:i|in|imiz)\w* pay", f):                      # ortağın kendi alım satımı; büyüklüğü bildirimde
        return t, "Ortak satışı" if "satis" in f else "Ortak alımı", 1, -1 if "satis" in f else 1, s
    if t == "satis" and bagli:
        return t, "Bağlı ortaklık satışı", 2, 0, s
    if t == "beklenti" and not re.search(r"beklenti|ongoru|hedef|revize|guncel", f):       # sunum ve toplantı duyurusu
        g = 1
    if t in ("kontrol", "ortak") and bagli:
        g = 1
    if son and y > 0:                                                                    # olumlu bir işin iptali
        return t, "Vazgeçilen ya da iptal edilen iş", 1, -1, s
    return t, ad, g, y, s


def _sermaye(f: str, son: bool) -> Optional[Tuple[str, str, int, int, int]]:
    gec = bool(re.search(r"tescil|esas sozles|ihrac belge|tamamlan|sonuc|hak(?:ki)? kullanim|kullanilmayan|fon(?:un)? kullan|rapor|izahname|tasarruf sahip|duzeltme|kisi degis", f))         # karar ve onay değil, işin yürütülmesi
    az = 1 if gec or "basvuru" in f else 2                                         # bedellide bir derece daha güçlü
    if "bedelsiz" in f:
        return ("sermaye", "Bedelsizden vazgeçildi", 1, -1, 10) if son else ("sermaye", "Bedelsiz pay", az, 1, 10)
    if "bedelli" in f:
        return ("sermaye", "Bedelliden vazgeçildi", 2, 1, 10) if son else ("sermaye", "Bedelli sermaye artırımı", az + 1, -1, 10)
    if "tahsisli" in f:
        return ("sermaye", "Tahsisli artırımdan vazgeçildi", 1, 0, 11) if son else ("sermaye", "Tahsisli sermaye artırımı", 1, 0, 11)
    if "azal" in f:
        return "sermaye", "Sermaye azaltımı", 1, 0, 17
    return None if gec else ("sermaye", "Sermaye artırımı", 3, 0, 17)


# --- tutarlar ---------------------------------------------------------------------------------------------------------------
_PARA = {"tl": "TRY", "try": "TRY", "turk lirasi": "TRY", "usd": "USD", "abd dolari": "USD", "amerikan dolari": "USD", "dolar": "USD", "eur": "EUR", "euro": "EUR", "avro": "EUR", "gbp": "GBP", "sterlin": "GBP"}
_KATI = {"bin": 1e3, "milyon": 1e6, "mn": 1e6, "milyar": 1e9, "mr": 1e9}
_TUTAR = re.compile(r"(\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)?)\s*(bin|milyon|milyar|mn|mr)?\s*(?:\([^)]{0,80}\)\s*)?(tl|try|turk lirasi|usd|abd dolari|amerikan dolari|dolar|eur|euro|avro|gbp|sterlin)\b")
_ORAN = re.compile(r"(?:hasilat|ciro|satis gelir|net satis)[^.%]{0,80}%\s?(\d+(?:[.,]\d+)?)|%\s?(\d+(?:[.,]\d+)?)[^.%]{0,60}(?:hasilat|ciro)")
_BASKA = re.compile(r"hasilat|ciro|sermaye|aktif|ozkaynak|piyasa deger|kredi|birim fiyat|teminat")


def _sayi(s: str) -> float:
    a, b = s.rfind("."), s.rfind(",")
    if a >= 0 and b >= 0:
        s = s.replace("." if b > a else ",", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)
    return float(s.replace(",", "."))


def tutar(x: dict, d: int) -> Tuple[Optional[float], Optional[float]]:
    """Yeni iş bildiriminin metninden (TL tutar, yıllık satışa oranı %). Metinde yoksa None. Satışı, sermayeyi, krediyi anlatan cümledeki tutar işin tutarı sayılmaz."""
    parca = [str(b["x"]) if b.get("t") == "p" else " . ".join(f"{q[0]} {q[-1]}" for q in b["x"] if q) if b.get("t") == "kv" else "" for b in x.get("body") or []]
    f = tr.fold(re.sub(r"\s+", " ", " . ".join(p for p in parca if p)))
    m = _ORAN.search(f)
    oran = _sayi(m[1] or m[2]) if m else None
    en = None
    for c in re.split(r"(?<=[a-z)%])\s*[.;]\s+", f):
        if _BASKA.search(c) and not re.search(r"siparis|sozlesme|ihale|bedel", c):
            continue
        for q in _TUTAR.finditer(c):
            v = _sayi(q[1]) * _KATI.get(q[2] or "", 1)
            tl = v if _PARA[q[3]] == "TRY" else _cevir(v, _PARA[q[3]], d)
            if tl and (en is None or tl > en):
                en = tl
    return en, oran if oran is None or oran < 1000 else None


def _cevir(v: float, ccy: str, d: int) -> Optional[float]:
    h = bars.maybe(f"FX:{ccy}TRY", tr.ymd(tr.to_date(d) - dt.timedelta(days=20)), d, fresh=False)
    return v * h["c"][-1] if h["d"] and h["c"][-1] else None


def govde(idx: int) -> Optional[dict]:
    """Bildirimin daha önce okunmuş metni (KAP ekranının sakladığı); ağa gitmez."""
    x = cache.read(f"kapn{kapx.VER}:{idx}")
    return x[0] if x else None


def _govde_al(idx: int) -> None:
    cache.write(f"kapn{kapx.VER}:{idx}", kapx.load(idx), "KAP")


# === Borsa İstanbul ======================================================================================================
class _Bist:
    """Bir günün, istenen hisseler için topluca okunmuş kayıtları."""

    def __init__(self, A: B.Alan, d: int, codes: Sequence[str]):
        self.A, self.d = A, d
        g = [d]
        for _ in range(SEANS):
            g.append(cal.prev_trading_day(g[-1]))
        self.g = g
        self.w = [gun.window(x) for x in g[:SEANS]]                               # her seansın fiyatına girebilen bildirimlerin aralığı
        q, son = _soru(len(codes)), f"{tr.iso(cal.next_trading_day(d))} 10:00:00"
        ilk_no = mdb.val("SELECT MIN(idx) FROM kap WHERE d>=?", g[SEANS], default=0) or 0
        self.kap: Dict[str, List[dict]] = {}
        self.aksam: Dict[str, List[dict]] = {}                                     # o günün kapanışından sonra gelen: ertesi seansa girer
        self.geri: Dict[str, List[str]] = {}                                       # geri alım bildirimlerinin anları, yeniden eskiye
        self.kesici: Dict[str, int] = {}
        self.tedbir: Dict[str, dict] = {}                                          # borsanın ya da SPK'nın o seansa giren tedbir duyurusu
        for r in mdb.rows(f"SELECT s.code c,k.idx,k.ts,k.d,k.title,k.subject,k.summary,k.cls,k.codes,k.related,k.year,k.period FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.idx>=? AND k.ts>? AND k.ts<=? AND s.code IN ({q}) ORDER BY k.idx DESC", ilk_no, self.w[-1][0], son, *codes):
            konu = r["subject"].strip()
            if konu == "Payların Geri Alınmasına İlişkin Bildirim":
                self.geri.setdefault(r["c"], []).append(r["ts"])
                continue
            if r["cls"] == "DKB":
                if self.w[0][0] < r["ts"] <= self.w[0][1] and re.search(r"volatilite bazli tedbir|kurulu tedbir", tr.fold(f"{konu} {r['summary'] or ''}")):
                    self.tedbir[r["c"]] = r
                self.kesici[r["c"]] = self.kesici.get(r["c"], 0) + (konu == "Pay Bazında Devre Kesici Bildirimi" and r["d"] == d)
                continue
            if r["ts"] > self.w[0][1]:
                self.aksam.setdefault(r["c"], []).append(r)
                continue
            r["once"] = next(i for i, (a, _) in enumerate(self.w) if r["ts"] > a)
            self.kap.setdefault(r["c"], []).append(r)
        self.islem: Dict[str, List[dict]] = {}
        for x in kapx.deals("", g[1]):
            if x["d"] <= d:
                self.islem.setdefault(x["code"], []).append(x)
        ilk = A.days[max(0, bisect_right(A.days, d) - 62)]
        self.adet = {(c, x): (v, val) for c, x, v, val in mdb.tuples(f"SELECT i.code,b.d,b.v,b.val FROM bars b JOIN inst i ON i.id=b.inst WHERE i.kind='EQ' AND b.d IN ({_soru(SEANS)}) AND i.code IN ({q})", *g[:SEANS], *codes)}
        self.canli = d > A.P.days[-1]
        if self.canli:
            self.adet.update({(c, d): (A.kot[c]["vol"], A.kot[c]["val"]) for c in codes if (A.kot.get(c) or {}).get("d") == d})
        self.yab: Dict[str, List[Tuple[int, float]]] = {}
        for c, x, v in mdb.tuples(f"SELECT code,d,ratio FROM yab WHERE d>=? AND d<=? AND ratio IS NOT NULL AND code IN ({q}) ORDER BY d", ilk, d, *codes):
            self.yab.setdefault(c, []).append((x, v))
        a20 = A.days[max(0, bisect_right(A.days, d) - 21)]
        self.bul: Dict[str, Dict[int, tuple]] = {}
        for c, x, fl, ss in mdb.tuples(f"SELECT i.code,b.d,b.flags,b.ss_val FROM bist b JOIN inst i ON i.id=b.inst WHERE i.kind='EQ' AND b.d>=? AND b.d<=? AND i.code IN ({q})", a20, d, *codes):
            self.bul.setdefault(c, {})[x] = ((fl or "").split("|")[0], ss or 0)
        self.ca: Dict[str, List[dict]] = {}
        for e in mdb.rows(f"SELECT * FROM ca WHERE d=? AND code IN ({q})", d, *codes):
            self.ca.setdefault(e["code"], []).append(e)
        self.kapsam = gun.covered(d)
        self.foto = market.snap()[1]
        self.bekleyen: List[int] = []                                             # tutarı daha okunmamış yeni iş bildirimleri

    # -- ölçüler
    def satis(self, c: str) -> Optional[float]:
        """Son dört çeyreğin satışı, TL."""
        x = self.foto.get(c) or {}
        return x["mcap"] / x["fs"] if x.get("mcap") and x.get("fs") else None

    def bak(self, c: str, z: dict) -> Tuple[List[dict], List[dict]]:
        """(kanıtlar, eşlik eden bilgiler)"""
        kan, bil = [], []
        i, P = z["i"], self.A.P
        x = gun.stock(P, c, i) if not self.canli else None
        vol, val = self.adet.get((c, self.d)) or (None, None)
        if c in self.geri:
            kan += self._geri(c, vol)
        kan += self._islem(c, vol)
        kan += self._tedbir(c)
        kan += self._bildirim(c)
        kan += self._bulten(c)
        bil += self._yabanci(c)
        T = P.T.get(c) or []
        ilk = next((j for j, v in enumerate(T) if v), None)
        if ilk and i - ilk <= 10 and ilk > 0:
            kan.append(_k(2, f"Yeni halka arz, {i - ilk + 1}. işlem günü", f"Hisse yeni halka açıldı; borsadaki {i - ilk + 1}. işlem günü. İlk günlerde fiyat genelde sert oynar.", "HARZ", 0, "arz", 7))
        for e in self.ca.get(c, ()):
            bil.append(_k(0, "Hak kullanım günü", f"O gün hak kullanıldı: {_eylem(e)}. Değişim, hak eklenerek hesaplandı; bu yüzden düşüş gibi görünmez.", f"{c} CACS", 0, "hak"))
        bil += _once(P.C.get(c) or [], i, z["ret"], c)
        if x:
            bil += self._sonuc(c, x, val)
        return kan, bil

    def _tedbir(self, c: str) -> List[dict]:
        """Borsanın volatilite bazlı tedbiri ve SPK'nın tedbir kararı. Ölçüm: 378 ve 66 örnekte hisse o seans piyasanın ortanca %3,6 ve %6,1 altında kaldı."""
        r = self.tedbir.get(c)
        if not r:
            return []
        spk = "Kurulu" in r["subject"]
        x = govde(r["idx"])
        if x is None:
            self.bekleyen.append(r["idx"])
        ne = _yasak(x)
        ad = "SPK tedbir kararı" if spk else "Borsa tedbiri"
        s = "Sermaye Piyasası Kurulu bu hisse için tedbir kararı aldı." if spk else "Borsa hisseyi volatilite bazlı tedbir sistemine aldı: alım satım bir süre kısıtlanıyor."
        return [_k(3, ad, s + (f" Yasaklanan: {ne}." if ne else ""), f"KAP {r['idx']}", -1, "tedbir", 6, ts=r["ts"], once=0, olcu=ad)]

    def _geri(self, c: str, vol: Optional[float]) -> List[dict]:
        """Şirketin kendi hissesini alması. Ölçüm: piyasa değerinin %3'ünü geçen program açıklandığı seansta 100 hissenin 32'sini olağandışı yükseltti (sıradan seansta 5);
        haftalardır süren alım ise ne kadar büyük olursa olsun hiçbir iz bırakmadı. Bu yüzden program ve ilk alımlar nedendir, süren alım değildir."""
        b = kapx.buybacks(c)
        by: Dict[int, float] = {}
        tl: Dict[int, float] = {}
        for r in b["rows"]:
            if r.get("b"):
                by[r["d"]] = by.get(r["d"], 0) + r["b"]
                tl[r["d"]] = tl.get(r["d"], 0) + r["b"] * (r.get("px") or 0)
        cmd, out = f"{c} ICR", []
        prog = next((p for p in b["plans"] if p["d"] >= self.g[SEANS]), None)
        mc = (self.foto.get(c) or {}).get("mcap")
        pay = prog["budget"] / mc * 100 if prog and prog.get("budget") and mc else None
        an = [t for t in self.geri[c] if prog and t[:10] == tr.iso(prog["d"])]
        kac = next((i for i, (a, z) in enumerate(self.w) if an and a < min(an) <= z), None)            # program kaç seans önce fiyata girdi
        if prog and kac == 0:
            g = 3 if (pay or 0) >= 1 else 1
            out.append(_k(g, f"Geri alım programı, şirketin %{_yuzde(pay)}" if pay else "Geri alım programı", f"Şirket geri alım programı açıkladı: en çok {tr.big(prog['budget'])} TL ile kendi hissesini alacak, piyasa değerinin %{_yuzde(pay)}." if pay
                          else "Şirket geri alım programı açıkladı: borsadan kendi hissesini alacak.", cmd, 1, "gerial", 7, ts=min(an), once=0, olcu=OLCU_PROGRAM[0 if (pay or 0) >= 3 else 1] if g == 3 else ""))
        gunler = [x for x in self.g[:SEANS] if by.get(x)]
        if not gunler:
            return out or ([_k(0, "Geri alım", "Şirket son günlerde kendi hissesini aldığını bildirdi; tutarı daha okunmadı.", cmd, 1, "gerial", neden="ölçülemedi")] if b["next"] else [])
        d = gunler[0]
        v = vol if d == self.d else (self.adet.get((c, d)) or (None, None))[0]
        if not v:
            return out
        oran = by[d] / v * 100
        dizi = [x for x in sorted(by) if x <= d]                                    # aralıksız (en çok 30 gün ara veren) alım dizisinin kaçıncı günü
        n = 1
        while n < len(dizi) and (tr.to_date(dizi[-n]) - tr.to_date(dizi[-n - 1])).days <= 30:
            n += 1
        if prog and pay and kac:                                                    # büyük program yeni başladı ve şirket her gün önemli bir pay alıyor
            g = (2 if oran >= 5 else 1) if pay >= 3 else 1 if pay >= 1 and oran >= 5 else 0
        else:
            g = 0 if d != self.d else 3 if n == 1 and oran >= 10 else 1 if n <= 3 and oran >= 5 else 0
        s = f"Şirket kendi hissesinden {tr.big(by[d])} pay aldı: o gün işlem gören payların %{_yuzde(oran)}." if d == self.d else f"Şirket {tr.day(d, False)} günü kendi hissesinden {tr.big(by[d])} pay aldı: o gün işlem gören payların %{_yuzde(oran)}."
        top = sum(tl[x] for x in gunler)
        if len(gunler) > 1 and top:
            s += f" Son {len(gunler)} alım gününde toplam {tr.big(top)} TL ödedi."
        if prog and pay:
            s += f" {tr.big(prog['budget'])} TL sınırlı geri alım programı (piyasa değerinin %{_yuzde(pay)}) {tr.day(prog['d'], False)} günü açıklandı."
        ek = {"olcu": "İlk geri alım, günün işleminin %10'undan büyük" if g == 3 else ""} if g else {"neden": "ölçüsü küçük" if n <= 3 or oran < 2 else "haftalardır süren alım", "olcu": "Haftalardır süren geri alım" if n > 3 else ""}
        return out + [_k(g, f"Geri alım, işlemin %{_yuzde(oran)}", s, cmd, 1, "gerial", 8, **ek)]

    def _islem(self, c: str, vol: Optional[float]) -> List[dict]:
        """Ortağın, yöneticinin ya da büyük fonun bildirdiği alım satım: o günkü ve bildirimi o seansa giren önceki günkü işlem. Eşikler ölçümden."""
        out = []
        for d in self.g[:2]:
            xs = [x for x in self.islem.get(c, ()) if x["d"] == d]
            v = vol if d == self.d else (self.adet.get((c, d)) or (None, None))[0]
            if not xs or not v:
                continue
            x = max(xs, key=lambda q: abs((q["b"] or 0) - (q["s"] or 0)))
            net = (x["b"] or 0) - (x["s"] or 0)
            if not net or not x["who"]:
                continue
            oran, al, kim, bug = abs(net) / v * 100, net > 0, x["role"], d == self.d
            g = ((2 if oran >= 20 else 1 if oran >= 5 else 0) if al else (2 if oran >= 5 else 1 if oran >= 1 else 0)) if bug else ((2 if oran >= 100 else 1 if oran >= 20 else 0) if al else (1 if oran >= 5 else 0))
            ad = {"yonetici": "Yönetici alımı", "yabanci": "Yabancı kurum alımı", "kurum": "Fon alımı"}.get(kim, "Ortak alımı") if al else {"yonetici": "Yönetici satışı", "yabanci": "Yabancı kurum satışı", "kurum": "Fon satışı"}.get(kim, "Ortak satışı")
            if bug:
                s = f"{x['who']} {tr.big(net)} pay aldı: o gün işlem gören payların %{_yuzde(oran)}." if al else f"{x['who']} {tr.big(-net)} pay sattı: o gün işlem gören payların %{_yuzde(oran)}."
            else:
                s = f"{x['who']} önceki seansta {tr.big(net)} pay aldı: o gün işlem gören payların %{_yuzde(oran)}." if al else f"{x['who']} önceki seansta {tr.big(-net)} pay sattı: o gün işlem gören payların %{_yuzde(oran)}."
            out.append(_k(g, ad, s, f"{c} ICR", 1 if al else -1, "ortakislem", 11, **({} if g else {"neden": "ölçüsü küçük"})))
        return out

    def _bildirim(self, c: str) -> List[dict]:
        out: List[dict] = []
        for r in self.kap.get(c, ()):
            kodlar = (r["codes"] or "").split(",")
            konu, baslik = r["subject"].strip(), (r["summary"] or "").strip()
            if r["related"] and c in kodlar and c not in r["related"].split(",") and KONU.get(konu) in ("teklif", ""):       # aracı kurum başka şirket için bildirmiş
                continue
            x = sinif(konu, baslik)
            if not x:
                continue
            t, ad, g, y, sira = x
            if c not in kodlar and t not in ("teklif", "kontrol", "ortak"):                                                 # başka şirketin bildiriminde adı geçiyor
                g = min(g, 1)
            cmd, once = f"KAP {r['idx']}", r["once"]
            s, ek = f"{ad}: “{baslik}”.", {}
            if t == "rapor":
                q = self._rapor(c, r)
                if not q:
                    continue
                ad, s, y = q
                cmd = f"{c} ERN"
            elif t == "is":
                g, ad, s, ek = self._is(c, r, g, ad, y, s)
            elif t == "diger" and (once or c not in kodlar):                            # ne olduğu bilinmeyen açıklama ancak kendi seansında ipucudur
                continue
            elif t == "temettu" and y > 0:                                              # ölçüm: verimi %4'ün altındaki karar fiyatı oynatmıyor
                e = mdb.row("SELECT cash FROM ca WHERE code=? AND d>? AND d<=? AND cash>0 ORDER BY d LIMIT 1", c, r["d"], tr.ymd(tr.to_date(r["d"]) + dt.timedelta(days=150)))
                px = (self.foto.get(c) or {}).get("c")
                if e and px:
                    v = e["cash"] / px * 100
                    g, y = (3, 1) if v >= 8 else (2, 0) if v >= 4 else (0, 0)
                    ad, s, ek = f"Temettü kararı, verimi %{tr.fmt(v, 1)}", f"Temettü kararı: “{baslik}”. Pay başına {tr.fmt(e['cash'])} TL, fiyatın %{_yuzde(v)}.", {} if g else {"neden": "ölçüsü küçük"}
            if not g and "neden" not in ek:
                ek = {"neden": "bu tür haber fiyatı pek oynatmıyor"}
            if g and once:                                                         # bildirimi önceki seans fiyatladı; geriye kalan etkisi daha zayıf bir açıklamadır
                g -= 1
                if not g:
                    ek = {"neden": "önceki seansta fiyatlandı"}
            out.append(_k(g, ad, s, cmd, y, t, sira, ts=r["ts"], once=once, olcu=x[1], **ek))
        return out

    def _rapor(self, c: str, r: dict) -> Optional[Tuple[str, str, int]]:
        """Finansal rapor: net kârın geçen yılın aynı çeyreğine göre değişimi, aynı alım gücüyle. Yön yazılmaz: piyasa rapora beklentiye göre tepki verir."""
        p = kapx.donem(r)
        try:
            f = fin.load(c, 8, False)
            a, b = f.get("net", p, "q", "reel", p), f.get("net", p - 100, "q", "reel", p)
        except Exception:                                                          # tablo daha inmemiş
            a = b = None
        ad = "Finansal rapor"
        if a is None or b is None:
            return ad, "Şirket finansal raporunu açıkladı.", 0
        if a < 0 <= b:
            return "Bilanço: kârdan zarara", f"Şirket finansal raporunu açıkladı: çeyreklik {tr.big(-a)} TL net zarar; geçen yılın aynı çeyreğinde kâr vardı.", 0
        if a < 0:
            return "Bilanço: zarar", f"Şirket finansal raporunu açıkladı: çeyreklik {tr.big(-a)} TL net zarar; geçen yılın aynı çeyreğinde de zarar vardı.", 0
        if b <= 0:
            return "Bilanço: zarardan kâra", f"Şirket finansal raporunu açıkladı: çeyreklik {tr.big(a)} TL net kâr; geçen yılın aynı çeyreğinde zarar vardı.", 0
        g = (a / b - 1) * 100
        return (f"Bilanço: net kâr {tr.pct(g, 0, True)}", f"Şirket finansal raporunu açıkladı: çeyreklik {tr.big(a)} TL net kâr, geçen yılın aynı çeyreğinden %{tr.fmt(g, 0)} fazla." if g >= 0 else
                f"Şirket finansal raporunu açıkladı: çeyreklik {tr.big(a)} TL net kâr, geçen yılın aynı çeyreğinden %{tr.fmt(-g, 0)} az.", 0)

    def _is(self, c: str, r: dict, g: int, ad: str, y: int, s: str) -> Tuple[int, str, str, dict]:
        """Yeni iş: tutarın yıllık satışa oranı. Bildirimin metni daha okunmadıysa ölçülemez; zayıf sayılır ve arkada okunur."""
        if y < 0:
            return g, ad, s, {}
        x = govde(r["idx"])
        if x is None:
            self.bekleyen.append(r["idx"])
            return g, ad, s + " Tutarı daha okunmadı.", {}
        tl, oran = tutar(x, r["d"])
        sat = self.satis(c)
        if tl and sat:
            oran = tl / sat * 100
        if oran is None:
            return g, ad, s + " Bildirimde tutar yazmıyor.", {}
        g = 3 if oran >= 20 else 2 if oran >= 5 else 1 if oran >= 1 else 0
        t = f"%{_yuzde(oran, 0 if oran >= 10 else 1)}"
        s += f" Tutarı yaklaşık {tr.big(tl)} TL: yıllık satışın {t}." if tl else f" Tutarı yıllık satışın {t}."
        return g, f"Yeni iş, yıllık satışın {t}", s, {} if g else {"neden": "ölçüsü küçük"}

    def _yabanci(self, c: str) -> List[dict]:
        """Yabancı payındaki sıçrama. Neden sayılmaz: 2026'da payın bir puandan çok arttığı 1.093 günde olağandışı yükseliş, sıradan bir günden sık değildi."""
        v = self.yab.get(c) or []
        if len(v) < 20 or v[-1][0] != self.d:
            return []
        fark = [b[1] - a[1] for a, b in zip(v, v[1:])]
        son, tipik = fark[-1], sorted(abs(x) for x in fark[:-1])[len(fark) // 2]
        kat = abs(son) / max(tipik, 0.02)
        if abs(son) < 0.4 or kat < 3:
            return []
        s = f"Yabancı yatırımcının payı bir günde {tr.fmt(abs(son))} puan arttı ve %{tr.fmt(v[-1][1])} oldu; olağan bir gündeki değişimin {tr.fmt(kat, 0)} katı." if son > 0 else \
            f"Yabancı yatırımcının payı bir günde {tr.fmt(abs(son))} puan azaldı ve %{tr.fmt(v[-1][1])} oldu; olağan bir gündeki değişimin {tr.fmt(kat, 0)} katı."
        return [_k(0, f"Yabancı payı {tr.fmt(son, 2, True)} puan", s, f"{c} YAB", 1 if son > 0 else -1, "yabanci")]

    def _bulten(self, c: str) -> List[dict]:
        """Endeks üyeliği. Değişiklik haftalar önce duyurulduğu için o gün fiyatı pek oynatmaz (36 girişin 1'i)."""
        b = self.bul.get(c) or {}
        gs = sorted(b)
        if len(gs) < 2 or gs[-1] != self.d:
            return []
        a, z = set(b[gs[-2]][0]), set(b[self.d][0])
        for h, ad in (("O", "BIST 30"), ("H", "BIST 100")):
            if h in z and h not in a:
                return [_k(0, f"{ad} endeksine girdi", f"Hisse o gün {ad} endeksine girdi; endeksi izleyen fonlar almak zorundadır.", "OLAY t=giris" + ("30" if h == "O" else ""), 1, "endeks", 9, neden="haftalar önce duyurulmuştu")]
            if h in a and h not in z:
                return [_k(1, f"{ad} endeksinden çıktı", f"Hisse o gün {ad} endeksinden çıktı; endeksi izleyen fonlar satmak zorundadır.", "OLAY t=cikis" + ("30" if h == "O" else ""), -1, "endeks", 9)]
        return []

    def _sonuc(self, c: str, x: dict, val: Optional[float]) -> List[dict]:
        """Hareketin sonucu olan, neden sayılmayan bilgiler."""
        out = []
        if x["top"] or x["bot"]:
            T, n = self.A.P, 1
            i = T.idx(self.d)
            while n < 30:
                y = gun.stock(T, c, i - n)
                if not y or not (y["top"] if x["top"] else y["bot"]):
                    break
                n += 1
            az = (x["rvol"] or 9) < 0.5
            u = x["top"]
            ad = (f"Tavanda kilitli, işlem {tr.fmt(x['rvol'], 1)} kat" if u else f"Tabanda kilitli, işlem {tr.fmt(x['rvol'], 1)} kat") if az else (f"Tavanda, üst üste {n}. gün" if u else f"Tabanda, üst üste {n}. gün") if n > 1 else "Tavanda" if u else "Tabanda"
            s = ("Hisse tavanda kapandı." if n == 1 else f"Hisse üst üste {n}. gün tavanda kapandı.") if u else "Hisse tabanda kapandı." if n == 1 else f"Hisse üst üste {n}. gün tabanda kapandı."
            s += " Fiyat günlük sınıra takıldı; sınır olmasa daha çok oynayabilirdi."
            if az:
                s += " Neredeyse hiç el değiştirmedi: bu fiyattan almak ya da satmak mümkün olmamış olabilir."
            out.append(_k(0, ad, s, f"{c} TAVAN", 0, "sinir", az=az, n=n))
        if x["rvol"] and x["rvol"] >= 2:
            out.append(_k(0, f"Hacim {tr.fmt(x['rvol'], 1)} kat", f"İşlem hacmi son 20 günün ortalamasının {tr.fmt(x['rvol'], 1)} katı: hareketin arkasında olağandan çok alım satım var.", f"{c} HP", 0, "hacim"))
        if x["hi"] or x["lo"]:
            out.append(_k(0, "52 haftanın zirvesi" if x["hi"] else "52 haftanın dibi", "Kapanış son bir yılın en yükseği." if x["hi"] else "Kapanış son bir yılın en düşüğü.", f"{c} GP", 0, "uc"))
        b = self.bul.get(c) or {}
        ss = (b.get(self.d) or ("", 0))[1]
        if ss and val:
            P, i = self.A.P, self.A.P.idx(self.d)
            tot = sum(v for v in P.V[c][max(0, i - 20):i] if v)
            avg = sum(v[1] for k, v in b.items() if k != self.d) / tot * 100 if tot else None
            pay = ss / val * 100
            if avg is not None and pay >= 5 and pay >= 1.3 * avg:
                out.append(_k(0, f"Açığa satış %{tr.fmt(pay, 1)}", f"Açığa satışın payı %{tr.fmt(pay, 1)}; son 20 günün ortalaması %{tr.fmt(avg, 1)}. Düşüş bekleyenlerin işlemi arttı.", f"{c} ACIGA", -1, "aciga"))
        h = self.kesici.get(c)
        if h:
            out.append(_k(0, f"{h} devre kesici", f"Sert oynama yüzünden işlemler o gün {h} kez kısa süreyle durduruldu.", f"{c} KAP", 0, "kesici"))
        return out


def _eylem(e: dict) -> str:
    from . import ca
    return ca.text(e)


def _yasak(x: Optional[dict]) -> str:
    """Tedbir duyurusunun metninden kısıtlananlar."""
    f = tr.fold(" ".join(str(b.get("x")) for b in (x or {}).get("body") or [] if b.get("t") == "p").split("Not:")[0])
    return ", ".join(ad for ad, r in (("açığa satış", r"aciga satis"), ("kredili işlem", r"kredili"), ("gün içi al-sat kolaylığı (brüt takas)", r"brut takas"), ("sürekli işlem (tek fiyata geçti)", r"tek fiyat"), ("piyasa emri", r"piyasa emr"), ("internetten emir", r"internet"))
                     if re.search(r, f))


def _once(C: Sequence[Optional[float]], i: int, ret: float, c: str) -> List[dict]:
    """Hareketten önceki beş seans: sert bir yürüyüşün ardından gelen ters hareket çoğu kez onun geri alınmasıdır; nedenini değil, zeminini anlatır."""
    if i < 6 or not C[i - 1] or not C[i - 6]:
        return []
    x = (C[i - 1] / C[i - 6] - 1) * 100                                          # type: ignore[operator]
    if abs(x) < 15 or abs(x) < 3 * abs(ret):
        return []
    s = f"Hisse bu günden önceki beş seansta {tr.pct(x, 0)} yükselmişti." if x > 0 else f"Hisse bu günden önceki beş seansta {tr.pct(-x, 0)} düşmüştü."
    return [_k(0, f"önceki 5 günde {tr.pct(x, 0, True)}", s, f"{c} GP", 0, "once", ters=x * ret < 0)]


# === öteki borsalar =======================================================================================================
# 8-K maddeleri: (kısa ad, güç, yön, sıra)
MADDE: Dict[str, Tuple[str, int, int, int]] = {
    "2.02": ("Bilanço açıklandı", 3, 0, 3), "1.03": ("İflas ya da kayyım", 3, -1, 4), "4.02": ("Eski tablolar geri çekildi", 3, -1, 4), "5.01": ("Şirketin kontrolü değişti", 3, 0, 4),
    "1.01": ("Önemli sözleşme", 2, 0, 9), "2.01": ("Satın alma ya da elden çıkarma", 2, 0, 9), "1.02": ("Önemli sözleşme sona erdi", 2, -1, 9), "2.04": ("Borcun erken ödenmesi istendi", 2, -1, 9),
    "2.05": ("Yeniden yapılanma gideri", 2, 0, 9), "2.06": ("Değer düşüklüğü", 2, -1, 9), "3.01": ("Borsadan çıkarılma uyarısı", 2, -1, 9), "3.02": ("Borsa dışı pay satışı", 2, -1, 9), "1.05": ("Siber saldırı", 2, -1, 9),
    "5.02": ("Üst yönetim değişikliği", 1, 0, 14), "4.01": ("Denetçi değişikliği", 1, -1, 14), "2.03": ("Yeni borçlanma", 1, 0, 14), "8.01": ("Önemli gelişme bildirimi", 1, 0, 15), "7.01": ("Yatırımcılara açıklama", 1, 0, 15)}
FORM: Dict[str, Tuple[str, int, int, int]] = {
    "SC TO-T": ("Pay alım teklifi", 3, 0, 4), "DEFM14A": ("Birleşme oylaması belgesi", 2, 0, 9), "425": ("Birleşme açıklaması", 2, 0, 9), "424B5": ("Yeni pay satışı", 2, -1, 8), "424B4": ("Yeni pay satışı", 2, -1, 8), "424B1": ("Yeni pay satışı", 2, -1, 8),
    "SC 13D": ("Yeni büyük ortak", 2, 1, 9), "SCHEDULE 13D": ("Yeni büyük ortak", 2, 1, 9), "NT 10-Q": ("Raporunu geciktirdi", 2, -1, 9), "NT 10-K": ("Raporunu geciktirdi", 2, -1, 9),
    "25-NSE": ("Borsadan çıkıyor", 3, -1, 4), "10-Q": ("Üç aylık rapor", 1, 0, 14), "10-K": ("Yıllık rapor", 1, 0, 14), "20-F": ("Yıllık rapor", 1, 0, 14), "6-K": ("Şirket açıklaması (6-K)", 1, 0, 15)}


class Pencere(NamedTuple):
    """Bir seansın anları. Önceki kapanışla bu kapanış arasında çıkan haber o günün fiyatına girer; kapanıştan sonra çıkan haber o günü anlatır."""
    onceki: float                # önceki kapanış
    acilis: float
    kapanis: float
    sonraki: float               # ertesi açılış


def pencere(b: borsa.Borsa, onceki: int, d: int) -> Pencere:
    f = lambda x: borsa.sessions(b, tr.to_date(x))
    a, s = f(onceki), f(d)
    son = lambda x, q: q[-1][1].timestamp() if q else dt.datetime.combine(tr.to_date(x), dt.time(18), borsa.zone(b)).timestamp()
    n, y = tr.to_date(d) + dt.timedelta(days=1), None
    for _ in range(5):
        y = borsa.sessions(b, n)
        if y:
            break
        n += dt.timedelta(days=1)
    z = son(d, s)
    return Pencere(son(onceki, a), s[0][0].timestamp() if s else z - 8 * 3600, z, y[0][0].timestamp() if y else z + 14 * 3600)


def _sec(r: dict, a: float, z: float) -> List[dict]:
    """ABD'de bildirim veren şirketin o seansa giren bildirimleri; liste elde yoksa boş (ağa gitmez)."""
    if not edgar.kayitli(r["sym"]):
        return []
    S = edgar.sirket(r["sym"], wait=0)
    out: Dict[str, dict] = {}
    for b in S.hepsi if S else ():
        if b.ts <= a - 5 * 86400:
            break
        if not a < b.ts <= z:
            continue
        adr = edgar.adres(S.cik, b)                                                # type: ignore[union-attr]
        kod = [m for m in b.madde.split(",") if m in MADDE] if b.tur.startswith("8-K") else []
        if kod:
            ad, g, y, s = min((MADDE[m] for m in kod), key=lambda q: (-q[1], q[3]))
            if ad not in out:
                out[ad] = _k(g, ad, f"{ad}: şirket sermaye piyasası kurumuna (SEC) {tr.day(b.gun, False)} günü 8-K bildirimi verdi.", f"{r['code']} N", y, "sec", s, ts=b.ts, url=adr)
        elif b.tur in FORM and not (b.tur.startswith("424") and r.get("sector") == "Finans"):
            ad, g, y, s = FORM[b.tur]
            if ad not in out:
                out[ad] = _k(g, ad, f"{ad}: şirket sermaye piyasası kurumuna (SEC) {tr.day(b.gun, False)} günü {b.tur} belgesini verdi.", f"{r['code']} N", y, "sec", s, ts=b.ts, url=adr)
    v = list(out.values())
    if any(x["ad"] == "Bilanço açıklandı" for x in v):                              # aynı günün üç aylık raporu ve sunumu aynı olaydır
        v = [x for x in v if x["guc"] > 1 or x["ad"] == "Bilanço açıklandı"]
    return v


def _dunya(A: B.Alan, r: dict, z: dict, tek: bool = True) -> Tuple[List[dict], List[dict]]:
    """Türkiye dışındaki hissenin (kanıtları, eşlik eden bilgileri)."""
    kan: List[dict] = []
    bil: List[dict] = []
    c, d, i = r["code"], z["d"], z["i"]
    x = A.sn.get(c) or {}
    son = d == A.days[-1]
    s = r["sym"]
    w = pencere(A.b, z["onceki"], d)
    olay = {t: v for t, v in mdb.tuples("SELECT typ,v FROM wca WHERE inst=? AND d=?", r["id"], d)}
    onceki = B._dolu(A.C[c])[i - 1]
    tem = olay.get("T") or (x["ex_a"] if x.get("ex_d") == d and x.get("ex_a") else None)
    if tem and onceki:
        v = tem / onceki * 100
        ret = z["ret"]
        g = 3 if ret < 0 and v >= 0.5 * -ret else 2 if ret < 0 and v >= 0.25 * -ret else 0
        t = f"Temettü hakkı o gün ayrıldı: pay başına {tr.fmt(tem)}, fiyatın %{_yuzde(v)}. Fiyat bu kadar düşük açılır; elinde tutanın kaybı değildir."
        (kan if g else bil).append(_k(g, f"Temettü hakkı ayrıldı, %{tr.fmt(v, 1)}", t, f"{c} CACS", -1, "hak", 5))
    if olay.get("B"):
        bil.append(_k(0, "Bölünme günü", "Hisse o gün bölündü; değişim bölünmeye göre düzeltilmiş fiyatla hesaplandı.", f"{c} CACS", 0, "bolunme"))
    sec = _sec(r, w.onceki, w.kapanis) if tek or r["kind"] == "US" else []                        # başka borsadaki hissenin ABD kodunu bulmak yavaş; tabloda aranmaz
    kan += sec
    bilanco = any(q["ad"] == "Bilanço açıklandı" for q in sec)
    e = _bilanco_gunu(A, c, x, z)
    if e and not bilanco:
        kan.append(_k(3, "Bilanço açıklandı", e, f"{c} ERN", 0, "bilanco", 3))
    ana = z.get("asil")
    if ana:
        kan += _asil(r, ana, z)
    ilk = next((j for j, v in enumerate(A.C[c]) if v), 0)
    if ilk > 5 and i - ilk <= 10:
        kan.append(_k(2, f"Yeni halka arz, {i - ilk + 1}. işlem günü", f"Hisse yeni halka açıldı; borsadaki {i - ilk + 1}. işlem günü. İlk günlerde fiyat genelde sert oynar.", "", 0, "arz", 7))
    hk, hb = _haber(r, z, w)
    kan += hk
    bil += hb
    rv = x.get("rvol") if son else _hacim(r["id"], d)
    if rv and rv >= 2:
        bil.append(_k(0, f"Hacim {tr.fmt(rv, 1)} kat", f"İşlem hacmi olağan günlerin {tr.fmt(rv, 1)} katı: hareketin arkasında olağandan çok alım satım var.", f"{c} HP", 0, "hacim", kat=rv))
    seri = [q for q in A.C[c][max(0, i - 250):i] if q]
    px = A.C[c][i]
    if len(seri) > 200 and px:
        if px >= max(seri) or px <= min(seri):
            hi = px >= max(seri)
            bil.append(_k(0, "52 haftanın zirvesi" if hi else "52 haftanın dibi", "Kapanış son bir yılın en yükseği." if hi else "Kapanış son bir yılın en düşüğü.", f"{c} GP", 0, "uc"))
    bil += _once(B._dolu(A.C[c]), i, z["ret"], c)
    for q in kan + bil:                                                              # komutlar tam sembolle: kod başka borsada da olabilir
        if q["cmd"].startswith(c + " "):
            q["cmd"] = s.partition(":")[2] + q["cmd"][len(c):] if r["kind"] != "US" else q["cmd"]
    return kan, bil


def _bilanco_gunu(A: B.Alan, c: str, x: dict, z: dict) -> str:
    """CNBC'nin verdiği bilanço günü bu seansa düşüyor mu? Kapanıştan sonra açıklanan ertesi seansı oynatır."""
    e, w = x.get("er_d"), x.get("er_when")
    if e == z["d"] and w != "A":
        return "Şirketin bilanço günü: sonuçlar o gün açılıştan önce ya da seansta açıklandı."
    if e == z["onceki"] and w == "A":
        return "Şirket bilançosunu önceki kapanıştan sonra açıkladı; fiyat ilk kez o gün tepki verebildi."
    return ""


def _asil(r: dict, ana: dict, z: dict) -> List[dict]:
    """Yurt dışındaki asıl hissesinin aynı günkü hareketi: kâğıt onu izler."""
    b = borsa.of(ana)
    if b is None or b.id == "TR":
        return []
    A = B.alan(b.id)
    A.yukle([ana["code"]])
    C = A.C.get(ana["code"])
    i = A.pos.get(z["d"])
    if not C or not i or not C[i]:
        return []
    p = next((v for v in reversed(C[:i]) if v), None)
    if not p:
        return []
    y = (C[i] / p - 1) * 100
    if abs(y) < 0.5 or y * z["ret"] <= 0 or abs(y) < 0.3 * abs(z["ret"]):
        return []
    s = f"Şirketin asıl hissesi ({b.country}) aynı gün {tr.pct(abs(y))} yükseldi; bu kâğıt onu izler." if y > 0 else f"Şirketin asıl hissesi ({b.country}) aynı gün {tr.pct(abs(y))} düştü; bu kâğıt onu izler."
    return [_k(2, f"Asıl hissesi {tr.pct(y, 1, True)}", s, ana["sym"].partition(":")[2] + " NEDEN", 1 if y > 0 else -1, "asil", 16)]


def _hacim(i: int, d: int) -> Optional[float]:
    v = [x for x, in mdb.tuples("SELECT v FROM bars WHERE inst=? AND d<=? AND v>0 ORDER BY d DESC LIMIT 21", i, d)]
    return v[0] / (sum(v[1:]) / len(v[1:])) if len(v) == 21 and mdb.val("SELECT 1 FROM bars WHERE inst=? AND d=?", i, d) else None


# --- başlıklar --------------------------------------------------------------------------------------------------------------
_ars: Tuple[float, List[dict]] = (0.0, [])
semboller: Optional[Callable[[str], List[str]]] = None          # başlıkta geçen BIST hisselerini bulan (bt/fn/haber.py kaydeder)


@lru_cache(maxsize=20000)
def _gecen(baslik: str) -> Tuple[str, ...]:
    """Başlıkta adı geçen hisseler. haberad.bul bütün borsaları tanır; o yoksa ekran katmanının verdiği işlev yalnız BIST'i."""
    bul = getattr(haberad, "bul", None)
    return tuple(bul(baslik, "tr")) if bul else tuple(semboller(baslik)) if semboller else ()


@lru_cache(maxsize=20000)
def _sozler(baslik: str) -> frozenset:
    """Başlığın sözcükleri: adının hiçbir sözcüğü geçmeyen başlığa ayrıntılı bakılmaz."""
    return frozenset(haberad.yalin(baslik).split())


def arsiv() -> List[dict]:
    """Biriken haber başlıkları, yeniden eskiye; ağa gitmez."""
    global _ars
    if time.time() - _ars[0] > 120:
        x = cache.read("news:arsiv")
        _ars = (time.time(), sorted((h for h in (x[0] if x else []) if h.get("ts")), key=lambda h: -h["ts"]))
    return _ars[1]


# Yön bildiren başlık iki türlüdür. Fiyatı anlatan ("… stock slides as …") ancak sebebini de söylüyorsa nedendir ve o gün açıldıktan sonra yazılmış olmalıdır: gece çıkanı önceki günü anlatır.
# Şirketin işini anlatan ("… sales fall for 10th month") o günün kapanışından önce çıktıysa kendisi nedendir. Görüş ve soru başlıkları, kendiliğinden üretilen fiyat sayfaları sayılmaz.
_ART = re.compile(r"\b(?:jump|surg|soar|rall(?:y|ies|ied)\b|climb|gain|ris(?:es?|ing)\b|rose\b|pop(?:s|ped)?\b|spik|rocket|skyrocket|advanc|higher\b|record high|all-time high|upgrad)|\b(?:yuksel|firla|uctu|tavan|zirve|rekor|sicra|primli|deger kazan|coskulu)")
_DUS = re.compile(r"\b(?:fall(?:s|ing|en)?\b|fell\b|drop|plung|tumbl|sink|sank\b|slid|slump|plummet|crash|declin|div(?:es|ed|ing)\b|los(?:es|ing) |lower\b|sell-?off|downgrad|tank(?:s|ed)\b)|\b(?:dustu|dusus|dusuyor|geril|cakil|taban\b|sert satis|deger kayb|eridi|coktu)")
_BOS_LAF = re.compile(r"\b(?:should|could|would|might|may|if|better|best|vs|versus|to buy|predict\w*|forecast|millionaire|forever|history says|by 20\d\d|in 20\d\d|before 20\d\d|outlook|valuation)\b|(?<!\w)(?:almali|olur mu|ne olur|hedef fiyat|teknik analiz|yorum)|\?\s*$|historically|\bto (?:[$€£¥]|(?:usd|eur|gbp|jpy|inr|rs)\b)\s?\d|\((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec) \d|\byear of gains|annual gain")
_FIYAT = re.compile(r"\b(?:stocks?|shares?|share price|rall(?:y|ies|ied)|hisse(?:si|leri|ler)?|pay(?:lari)?|borsa)\b")
_SEBEP = re.compile(r"\b(?:as (?!of\b|much|little|low|high|well|it happened|ceo|chief|president|chair)|after\b|amid\b|following\b|due to\b|because\b|on (?!mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|nasdaq|nyse|xetra|the (?:day|week|month|year)|\d)|"
                    r"over (?!\d|the (?:past|last))|thanks to\b|driven by|boosted by|lifted by|hurt by|hit by|(?:sends?|sent|fuels?|fueled|sparks?|sparked|boosts?|lifts?|drags?|weighs?)\b)|\b(?:sonras|uzerine|nedeniyle|ardindan|etkisiyle|sayesinde|yuzunden|destegiyle|haberiyle|beklentisiyle)")


def _yon(baslik: str, adlar: Sequence[str] = ()) -> int:
    """Başlık fiyatın hangi yöne gittiğini söylüyor: +1, −1, söylemiyorsa 0. Yön sözü şirketin adından sonra gelmeli: “Nissan jumps on Toyota deal” Toyota'yı anlatmaz."""
    f = tr.fold(baslik)
    if _BOS_LAF.search(f) and not re.match(r"why\b|neden\b", f):
        return 0
    if adlar:
        yer = [i for i in (f.find(a) for a in adlar) if i >= 0]
        if not yer:
            return 0
        f = f[min(yer):]
    a, d = _ART.search(f), _DUS.search(f)
    return 0 if bool(a) == bool(d) else 1 if a else -1


def _adlari(r: dict) -> List[str]:
    ad = [r["code"].partition(".")[0], haberad.kisa(r["name"] or ""), *(getattr(haberad, "BIST", {}).get(r["code"], ()) if r["kind"] == "EQ" else haberad.taniyan(r).adlar)]
    return [f for f in (tr.fold(a) for a in ad) if len(f) > 1]


def gecenler(r: dict, xs: Sequence[dict]) -> List[dict]:
    """Başlığında şirketin adı geçenler; kendiliğinden üretilen sayfalar çıkarılmış."""
    if r["kind"] == "EQ":
        return [h for h in xs if r["sym"] in _gecen(h["title"])]
    t = haberad.taniyan(r)
    soz = set(haberad.yalin(" ".join([*t.adlar, r["name"] or "", r["code"]])).split()) | set(haberad.anahtar(r["name"] or r["code"]).split())
    buyuk = [a.title() for a in t.adlar if a.isupper() and len(a) > 4]                # NVIDIA başlıkta Nvidia diye geçer
    return [h for h in xs if not soz.isdisjoint(_sozler(h["title"])) and (t.uyar(h["title"], h.get("lang") == "tr") or any(a in h["title"] for a in buyuk)) and not haberad.sablon(r, h["title"])]


def anlatan(r: dict, z: dict, h: dict, w: Pencere, ad: Sequence[str]) -> int:
    """Başlık bu hareketi: 2 sebebiyle anlatıyor, 1 yalnız fiyatın gittiği yönü yazıyor, 0 anlatmıyor."""
    if _yon(h["title"], ad) * z["ret"] <= 0:
        return 0
    f = tr.fold(h["title"])
    if not _FIYAT.search(f):
        return 2 if h["ts"] <= w.kapanis else 0
    if h["ts"] < w.acilis - 4 * 3600:
        return 0
    return 2 if _SEBEP.search(f) else 1


def _haber(r: dict, z: dict, w: Pencere) -> Tuple[List[dict], List[dict]]:
    """(kanıt, bilgi). Büyük şirketin her gün haberi çıkar; bu yüzden haberin varlığı neden değildir. Hareketi kendi yönünde ve sebebiyle anlatan başlık kanıttır: iki ayrı kaynakta orta, tek kaynakta zayıf."""
    seen: Dict[str, dict] = {}
    for h in _gunun(r, z["d"]) + gecenler(r, [h for h in arsiv() if w.onceki < h["ts"] <= w.sonraki]):
        seen.setdefault(tr.fold(h["title"])[:70], h)
    v = list(seen.values())
    if not v:
        return [], []
    ad, kod = _adlari(r), r["sym"].partition(":")[2] if r["kind"] != "EQ" else r["code"]
    q = [(anlatan(r, z, h, w, ad), h) for h in v] if abs(z["ret"]) >= 1 else []
    ayni = [h for g, h in q if g == 2]
    if not ayni:
        yalniz = sum(1 for g, _ in q if g)
        s = f"O gün adı geçen {len(v)} başlık var." if not q else f"O gün adı geçen {len(v)} başlık var; {yalniz} tanesi hareketi yazıyor ama sebebini söylemiyor." if yalniz else f"O gün adı geçen {len(v)} başlık var; hiçbiri hareketi anlatmıyor."
        return [], [_k(0, "Haber", s, f"{kod} N", 0, "haber", n=len(v))]
    b = min(ayni, key=lambda h: (h["ts"] > w.kapanis + 6 * 3600, h["ts"]))
    n = len({h.get("name") or h.get("src") for h in ayni})
    s = f"“{b['title']}” ({b.get('name') or 'haber'})"
    return [_k(2 if n > 1 else 1, "Haber", s, f"{kod} N", 0, "haber", 17, ts=b["ts"], url=b.get("url") or "", baslik=b["title"], kaynak=n)], []


def basliklar(r: dict, d: int, onceki: int) -> List[dict]:
    """O günün, şirketin adı geçen başlıkları: Google Haberler'in iki güne sınırlı araması. Ağa gider; geçmiş gün bir kez alınır."""
    lang = "tr" if r["kind"] == "EQ" else "en"
    q = f"{haberad.sorgu(haberad.taniyan(r), lang)} after:{tr.iso(onceki)} before:{tr.iso(tr.ymd(tr.to_date(d) + dt.timedelta(days=2)))}"
    w = pencere(borsa.of(r) or borsa.need("US"), onceki, d)
    v = [{k: h.get(k) for k in ("ts", "title", "name", "url", "lang")} for h in news.search(q, lang) if w.onceki < (h["ts"] or 0) <= w.sonraki]
    seen: Dict[str, dict] = {}
    for h in sorted(gecenler(r, v), key=lambda h: h["ts"]):
        seen.setdefault(tr.fold(h["title"])[:70], h)
    return list(seen.values())[:60]


def anahtar(r: dict, d: int) -> str:
    return f"news:s:gun:{r['sym']}:{d}"


def taze(k: str, d: int) -> bool:
    """Günden üç gün sonra alınan başlıklar kesindir; daha yeni günlerinki altı saatte bir yenilenir."""
    x = mdb.val("SELECT fetched FROM kv WHERE k=?", k)
    return bool(x) and (x > dt.datetime.combine(tr.to_date(d), dt.time()).timestamp() + 3 * 86400 or x > time.time() - 6 * 3600)


def _gunun(r: dict, d: int) -> List[dict]:
    """O gün için daha önce alınmış başlıklar; ağa gitmez."""
    x = cache.read(anahtar(r, d))
    return x[0] if x else []


# === tartı ====================================================================================================================
def _genel(A: B.Alan, code: str, z: dict) -> List[dict]:
    """Piyasa ve kol: hareketin yarısını taşıyorsa güçlü, dörtte birini taşıyorsa orta neden."""
    out: List[dict] = []
    ret, p = z["ret"], z["pay"]
    if abs(ret) < 0.3:
        return out
    pay = lambda x: x / ret
    ulke = A.b
    if pay(p["piyasa"]) >= 0.25 and not z["eksik"]:
        ad = endeks_adi(ulke)
        s = f"{ad} o gün {tr.pct(abs(z['m']), 2)} yükseldi; hisseye düşen pay {tr.fmt(p['piyasa'], 2, True)} puan." if z["m"] > 0 else f"{ad} o gün {tr.pct(abs(z['m']), 2)} düştü; hisseye düşen pay {tr.fmt(p['piyasa'], 2, True)} puan."
        out.append(_k(3 if pay(p["piyasa"]) >= 0.5 else 2, f"Piyasa: {ad} {tr.pct(z['m'], 1, True)}", s, "GUN" if ulke.id == "TR" else f"GUN {tr.upper(ulke.country)}", 1 if ret > 0 else -1, "piyasa", 1))
    if pay(p["sektor"]) >= 0.25 and z["s"] is not None:
        _, _, R = A.ortalama((("ind" if (A.sn.get(code) or {}).get("ind") == z["kol"] else "sector"), z["kol"]))
        es, i = A.es(code), z["i"]
        v = [q[1][i] for c, q in R.items() if c not in es and q[1][i] == q[1][i]]
        ust = sum(1 for q in v if (q > 0) == (ret > 0) and q)
        if ret > 0:
            s = f"Aynı koldaki ({z['kol']}) {len(v)} büyük şirketin {ust} tanesi yükseldi, ortalama değişim {tr.pct(z['s'], 1, True)}; hisseye düşen pay {tr.fmt(p['sektor'], 2, True)} puan."
        else:
            s = f"Aynı koldaki ({z['kol']}) {len(v)} büyük şirketin {ust} tanesi düştü, ortalama değişim {tr.pct(z['s'], 1, True)}; hisseye düşen pay {tr.fmt(p['sektor'], 2, True)} puan."
        out.append(_k(3 if pay(p["sektor"]) >= 0.5 else 2, f"Sektör: {z['kol']} {tr.pct(z['s'], 1, True)}", s, sektor(ulke, z["kol"]), 1 if ret > 0 else -1, "sektor", 2))
    if z["kur"] and pay(p["kur"]) >= 0.25:
        own, ccy, f = z["kur"]
        out.append(_k(3 if pay(p["kur"]) >= 0.5 else 2, f"Kur: {own} {tr.pct(f, 1, True)}", f"Asıl hissesinin parası {own}, {ccy} karşısında {tr.pct(abs(f), 2)} değer kazandı." if f > 0 else f"Asıl hissesinin parası {own}, {ccy} karşısında {tr.pct(abs(f), 2)} değer yitirdi.", "FX", 1 if ret > 0 else -1, "kur", 3))
    return sorted(out, key=lambda q: -pay(p[q["k"]]))                              # en çok taşıyan önce


def sektor(b: borsa.Borsa, kol: str) -> str:
    return f"SEKT {kol}" if b.id == "TR" else f"SEKT {tr.upper(b.country)} {kol}"


def endeks_adi(b: borsa.Borsa) -> str:
    from . import kiyas
    return "BIST 100" if b.id == "TR" else kiyas.short(b.idx) if b.idx else "Borsa ortalaması"


def tart(z: dict, kan: List[dict], genel: List[dict]) -> Tuple[List[dict], List[dict]]:
    """(neden sayılanlar güçten zayıfa, elenenler). Hareketle ters yöndeki ve ölçüsü küçük kanıt elenir; kendine özgü bölümü küçük bir günde şirket haberi en çok zayıf bir nedendir."""
    al, ele = [], []
    ret, kendi = z["ret"], z["pay"]["kendi"]
    ozgu = (z["kat"] or 0) >= 1 and abs(kendi) >= 0.3 * abs(ret) and kendi * ret > 0
    for x in kan:
        if not x["guc"]:
            ele.append(x)
        elif x["yon"] and x["yon"] * ret < 0:
            ele.append(dict(x, guc=0, neden="hareketle ters yönde"))
        else:
            al.append(x if ozgu else dict(x, guc=1))
    tek: Dict[str, dict] = {}
    for x in sorted(al, key=lambda q: (-q["guc"], q.get("once") or 0, q["sira"])):     # aynı türden en güçlüsü yeter: bir işin iki bildirimi iki neden değildir
        if x["k"] not in tek:
            tek[x["k"]] = x
    return sorted(genel + list(tek.values()), key=lambda q: (-q["guc"], q["k"] in GENEL if ozgu else q["k"] not in GENEL)), ele


def _cumle(z: dict, kan: List[dict], bil: List[dict], kapsam: bool) -> str:
    """Tek satırlık yanıt."""
    ret, p, kat = z["ret"], z["pay"], z["kat"] or 0
    if abs(ret) < 0.005:
        return "Fiyat değişmedi."
    x = tr.pct(abs(ret), 2)
    k = tr.fmt(kat, 1 if kat < 10 else 0)
    o = tr.fmt(p["kendi"], 1, True)
    en = kan[0] if kan else None
    if kat < OLAGAN:
        if en and en["k"] in GENEL and en["guc"] == 3:
            return {("piyasa", True): f"{x} yükseldi; hareketin çoğu piyasadan geldi, şirkete özgü bölüm olağan dalgası içinde.",
                    ("piyasa", False): f"{x} düştü; hareketin çoğu piyasadan geldi, şirkete özgü bölüm olağan dalgası içinde.",
                    ("sektor", True): f"{x} yükseldi; hareketin çoğu sektöründen geldi, şirkete özgü bölüm olağan dalgası içinde.",
                    ("sektor", False): f"{x} düştü; hareketin çoğu sektöründen geldi, şirkete özgü bölüm olağan dalgası içinde.",
                    ("kur", True): f"{x} yükseldi; hareketin çoğu kurdan geldi, şirkete özgü bölüm olağan dalgası içinde.",
                    ("kur", False): f"{x} düştü; hareketin çoğu kurdan geldi, şirkete özgü bölüm olağan dalgası içinde."}[(en["k"], ret > 0)]
        return f"{x} yükseldi; olağan dalgası içinde bir gün, özel bir neden aramak gerekmez." if ret > 0 else f"{x} düştü; olağan dalgası içinde bir gün, özel bir neden aramak gerekmez."
    s = f"{x} yükseldi; {o} puanı şirkete özgü, olağan dalgasının {k} katı." if ret > 0 else f"{x} düştü; {o} puanı şirkete özgü, olağan dalgasının {k} katı."
    en = next((q for q in kan if q["k"] not in GENEL), None)
    if en and en["k"] == "haber":
        return s + f" Basının yazdığı: {en['s']}."
    if en and en["guc"] >= 2:
        return s + f" Olası neden: {en['ad']}."
    if en:
        return s + f" Zayıf bir ipucu: {en['ad']}."
    if not kapsam:
        return s + " O günün KAP bildirimleri arşivde yok; neden aranamadı."
    if abs(p["kendi"]) >= 0.9 * abs(ret):
        return s + " Bilinen bir neden yok; hareketin tamamı kendine özgü."
    return s + " Bilinen bir neden yok."


def _kisa(z: dict, kan: List[dict], bil: List[dict]) -> Tuple[str, int]:
    """Tablo hücresi: (metin, güç)"""
    kat = z["kat"] or 0
    en = next((q for q in kan if q["guc"] >= 2), None) if kat < OLAGAN else next((q for q in kan if q["k"] not in GENEL), None) or next((q for q in kan if q["guc"] == 3), None)
    if en:
        return dil.Ham(f"“{tr.shorten(en['baslik'], 70)}”") if en["k"] == "haber" else en["ad"], en["guc"]
    sinir = next((q for q in bil if q["k"] == "sinir" and q.get("az")), None)
    if sinir:
        return sinir["ad"], 0
    if kat < OLAGAN:
        return "Olağan dalgası içinde", 0
    ek = next((q for q in bil if q["k"] == "sinir" and (q.get("n") or 0) > 1), None) or next((q for q in bil if q["k"] == "once" and q["ters"]), None) or next((q for q in bil if q["k"] == "hacim"), None)
    return (f"{BOS}; {tr.lower(ek['ad'])}" if ek else BOS), 0


# === sözleşme =================================================================================================================
def _bak(A: B.Alan, r: dict, d: Optional[int], X: Optional[_Bist], tek: bool = True) -> Optional[dict]:
    z = B.bolusum(A, r["code"], d, r)
    if not z:
        return None
    genel = _genel(A, r["code"], z)
    kapsam = True
    if A.m == "TR":
        X = X if X and X.d == z["d"] else _Bist(A, z["d"], [r["code"]])
        kan, bil = X.bak(r["code"], z)
        kapsam = X.kapsam
        hk, hb = _haber(r, z, pencere(A.b, z["onceki"], z["d"]))
        kan += hk
        bil += hb
    else:
        kan, bil = _dunya(A, r, z, tek)
    al, ele = tart(z, kan, genel)
    t, g = _kisa(z, al, bil)
    return dict(z, kanit=al, elenen=ele, bilgi=bil, cumle=_cumle(z, al, bil, kapsam), kisa=t, guc=g, kapsam=kapsam)


def _alan(r: dict, d: Optional[int]) -> Optional[B.Alan]:
    b = borsa.of(r)
    if b is None or r["kind"] not in inst.STOCKS or r["grp"] in inst.FUNDS or r["grp"] == inst.NOTES:
        return None
    A = B.alan(b.id)
    if A.m == "TR" and d and A.days and d < A.days[min(B.N, len(A.days) - 1)]:      # bir yıldan eski gün: uzun pencere
        A = B.alan("TR", True)
    return A if A.days else None


def neden(r: Union[dict, str], d: Optional[int] = None) -> Optional[dict]:
    """Hissenin d günündeki (boşsa son işlem günündeki) hareketi neden oldu? Fonda, endekste, o gün işlem görmeyen ya da kaydı olmayan hissede None.

    d gün · ret değişim % · pay {piyasa, sektor, kur, kendi} toplamı ret · kanit [{guc 3|2|1, ad, s, cmd}] güçlüden zayıfa · cumle tek satır
    Ayrıca: kat (kendine özgü bölüm ÷ olağan dalga), k (duyarlıklar), elenen, bilgi, kisa, guc, m (endeks %), s (kol %), kol, uye."""
    x = inst.get(r) if isinstance(r, str) else r
    A = _alan(x, d) if x else None
    if not x or A is None:
        return None
    if d and d not in A.pos:                                                         # işlem olmayan gün: önceki işlem günü
        i = bisect_right(A.days, d) - 1
        if i < 1:
            return None
        d = A.days[i]
    return _bak(A, x, d, None)


def toplu(rows: Iterable[Any], d: Optional[int] = None) -> Dict[str, dict]:
    """Birçok hissenin nedeni tek geçişte: {sembol: neden()}. rows: semboller ya da sym alanı olan satırlar. Hesaplanamayan dönmez."""
    by: Dict[str, List[dict]] = {}
    for q in rows:
        r = inst.get(q if isinstance(q, str) else q.get("sym") or q.get("_sym") or "")
        b = borsa.of(r) if r else None
        if r and b:
            by.setdefault(b.id, []).append(r)
    out: Dict[str, dict] = {}
    for m, rs in by.items():
        A = next((a for a in (_alan(r, d) for r in rs) if a), None)
        if A is None:
            continue
        g = d
        if d and d not in A.pos:
            i = bisect_right(A.days, d) - 1
            if i < 1:
                continue
            g = A.days[i]
        A.yukle([r["code"] for r in rs])
        X = _Bist(A, g or A.days[-1], [r["code"] for r in rs]) if m == "TR" else None
        for r in rs:
            z = _bak(A, r, g, X, False) if _alan(r, d) else None
            if z:
                out[r["sym"]] = z
    return out


def komut(sym: str, d: Optional[int] = None) -> str:
    return f"{sym.partition(':')[2] if sym[:3] in ('EQ:', 'US:') or sym[:4] == 'INT:' else sym} NEDEN" + (f" d={d}" if d else "")


def kisa(rows: Iterable[Any], d: Optional[int] = None) -> Dict[str, Tuple[str, str]]:
    """Tablo hücresi için toplu: {sembol: (kısa neden, açılacak komut)}"""
    return {s: (z["kisa"], komut(s, z["d"])) for s, z in toplu(rows, d).items()}


def sert(r: Union[dict, str], n: int = 10) -> List[Tuple[int, float]]:
    """Hissenin son bir yıldaki en sert günleri: [(gün, değişim %)], büyükten küçüğe."""
    x = inst.get(r) if isinstance(r, str) else r
    A = _alan(x, None) if x else None
    if not x or A is None:
        return []
    A.yukle([x["code"]])
    C = A.C.get(x["code"]) or []
    v, p = [], None
    for i, q in enumerate(C):
        if q:
            if p and i >= len(C) - B.N and -80 < (q / p - 1) * 100 < 400:
                v.append((A.days[i], (q / p - 1) * 100))
            p = q
    return sorted(v, key=lambda t: -abs(t[1]))[:n]


_surer: Dict[str, float] = {}
_skilit = threading.Lock()


def _arka(key: str, isler: Sequence[Callable[[], Any]], ara: float = 1.2) -> bool:
    """İşleri arkada, aralıkla ve sırayla yapar; bitince ekranlar yenilenir. Aynı iş yarım saatten önce yinelenmez. Dönen: iş sürüyor mu."""
    with _skilit:
        t = _surer.get(key)
        if t is not None and (t == 0 or time.time() - t < 1800):
            return t == 0
        if len(_surer) > 500:
            _surer.clear()
        _surer[key] = 0

    def go() -> None:
        try:
            for i, f in enumerate(isler):
                if i:
                    time.sleep(ara)
                try:
                    f()
                except FetchError as e:
                    log.info("Neden, arka plan %s: %s", key, e)
        except Exception:
            log.exception("Neden, arka plan %s", key)
        finally:
            _surer[key] = time.time()
            bus.publish("snap", {"key": "neden"})
    threading.Thread(target=go, daemon=True, name="neden").start()
    return True


def hazirla(rows: Iterable[str], d: Optional[int] = None, en: int = 10) -> bool:
    """Nedeni ancak ağdan okunacak bir metinle anlaşılacak hisseler için: BIST'te okunmamış iş ve tedbir bildirimleri, ötekilerde o günün başlıkları ve SEC'in bildirim listesi.
    Verilen sıradaki ilk hisselere bakılır, en çok `en` istek yapılır. Dönen: iş sürüyor mu."""
    rows = list(rows)
    if not rows or kapx.offline():
        return False
    if rows[0].startswith("EQ:"):
        kod = [s[3:] for s in rows if s.startswith("EQ:")]
        X = _Bist(B.alan("TR"), d or B.alan("TR").days[-1], kod)
        for c in kod:
            X._tedbir(c)
            X._bildirim(c)
        ids = list(dict.fromkeys(X.bekleyen))[:en]
        return bool(ids) and _arka(f"kap:{ids[0]}:{len(ids)}", [lambda i=i: _govde_al(i) for i in ids], kapx.GAP)
    isler: List[Callable[[], Any]] = []
    for sym in rows:
        r = inst.get(sym)
        A = _alan(r, d) if r else None
        if not r or A is None or len(isler) >= en:
            continue
        g = d if d in A.pos else A.days[-1]
        k = anahtar(r, g)
        if not taze(k, g):
            isler.append(lambda r=r, g=g, k=k, o=A.days[A.pos[g] - 1]: cache.write(k, basliklar(r, g, o), "Google Haberler"))
        if r["kind"] == "US" and len(isler) < en and edgar.cik(sym) and not edgar.kayitli(sym):
            isler.append(lambda sym=sym: edgar.sirket(sym, wait=10))
    return bool(isler) and _arka(f"{rows[0]}:{d}:{len(isler)}", isler)

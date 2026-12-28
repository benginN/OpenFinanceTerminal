"""Borsa fonunun içi: SEC'e verilen portföy raporundaki kalemler, iki fonun örtüşmesi, portföyün fonlar açılmış hâli.

Rapor üç ayda birdir ve portföyün gününden 60 gün sonra yayımlanır; ağırlıklar o günündür, her ekranda günü yazar. Kendi raporu olmayan fonda (SPY,
Avrupa fonları) aynı endeksi izleyen ve raporu olan fonun içine, o da yoksa endeksin üye listesine bakılır; hangisine bakıldığı ekranda yazar.

Şirket başına toplam: iki pay grubu (GOOGL ile GOOG) ve başka borsadaki kopya (TSM ile 2330.TW) tek şirkettir.
"""
from __future__ import annotations

import datetime as dt
import functools
import math
import re
import time
from bisect import bisect_right
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, Slow
from ..sources import nport
from . import bars, borsa, edgar, etf, inst, ulke, uyelik, yurtdisi

TAZE = 7 * 86400.0                   # yeni rapor üç ayda bir çıkar; haftada bir 2 KB'lık liste sorulur
AY = 30 * 86400.0
ON = "sec:ic1:"                      # saklanan biçim değişirse sayı artar
KISI = ("hisse",)
AD = {"hisse": "Hisse", "fon": "Başka fonlar", "tahvil": "Tahvil", "menkul": "Varlığa dayalı tahvil", "nakit": "Nakit ve para piyasası", "turev": "Türev", "not": "Yapılandırılmış not", "emtia": "Emtia", "gayrimenkul": "Gayrimenkul", "diger": "Öteki"}


class Kalem(NamedTuple):
    ad: str                          # bizdeki adı; dizinde yoksa raporda yazan
    w: float                         # fonun net varlığındaki payı, %
    tur: str                         # AD'ın anahtarı
    sym: str                         # bizdeki sembol; yoksa boş
    key: str                         # şirketin anahtarı (tahvilde kâğıdın)
    ulke: str                        # Türkçe ad; bilinmiyorsa boş
    sektor: str                      # dünya sınıflamasıyla; bilinmiyorsa boş
    lei: str = ""                    # ihraççının uluslararası numarası
    adet: float = 0.0
    vade: int = 0
    faiz: float = 0.0
    kim: str = ""                    # ihraççı türü: UST Hazine, CORP şirket, MUN belediye …
    fiyat: float = 0.0               # tahvilde 100 dolar nominalin rapor günündeki değeri
    sabit: int = 0                   # faizi sabit mi


class Icerik(NamedTuple):
    sym: str                         # sorulan fon
    kod: str                         # raporuna bakılan fon: kendisi ya da yerine bakılan
    yol: str                         # "" kendi raporu | "ayni" aynı endeksi izleyen fonun raporu | "yakin" yakın endeksi izleyeninki | "endeks" endeksin üye listesi
    ad: str
    gun: int                         # portföyün günü
    ver: int                         # yayımlandığı gün
    net: float                       # net varlık, dolar; bilinmiyorsa 0
    rows: List[Kalem]                # ağırlığa göre büyükten küçüğe
    cik: int = 0
    no: str = ""
    eski: Tuple[str, ...] = ()       # önceki raporların numaraları
    meta: Optional[cache.Meta] = None

    def pay(self, *tur: str) -> float:
        return sum(k.w for k in self.rows if k.tur in tur)


class Sirket(NamedTuple):
    key: str
    ad: str
    sym: str
    w: float
    ulke: str
    sektor: str
    syms: Tuple[str, ...]


# --- ülke adı ------------------------------------------------------------------------------------------------------------------------
_YER = {"KY": "Cayman Adaları", "BM": "Bermuda", "JE": "Jersey", "GG": "Guernsey", "IM": "Man Adası", "VG": "Britanya Virjin Adaları", "CW": "Curaçao", "GI": "Cebelitarık", "FO": "Faroe Adaları", "GL": "Grönland", "MC": "Monako", "CY": "Kıbrıs",
        "Cayman Islands": "Cayman Adaları", "Isle of Man": "Man Adası", "British Virgin Islands": "Britanya Virjin Adaları", "Gibraltar": "Cebelitarık", "Faroe Islands": "Faroe Adaları", "Greenland": "Grönland", "Monaco": "Monako", "Cyprus": "Kıbrıs",
        "Bahamas": "Bahamalar", "Bangladesh": "Bangladeş", "Botswana": "Botsvana", "Cambodia": "Kamboçya", "Costa Rica": "Kosta Rika", "Ivory Coast": "Fildişi Sahili", "Liechtenstein": "Lihtenştayn", "Macedonia": "Kuzey Makedonya", "Mongolia": "Moğolistan",
        "Papua New Guinea": "Papua Yeni Gine", "Puerto Rico": "Porto Riko", "Zambia": "Zambiya", "Macau": "Makao"}


@functools.lru_cache(maxsize=None)
def yer(x: str) -> str:
    """Raporun iki harfi (DE) ya da dizinin İngilizce adı (Germany) → Almanya"""
    if not x or x in ("XX", "N/A"):
        return ""
    b = next((b for b in borsa.every() if b.id == x or b.home[:1] == (x,)), None)
    if b or x in _YER:
        return b.country if b else _YER[x]
    k = ulke.bul(x)
    return ulke.hepsi()[k].ad if k else x


# --- kalemi bizdeki hisseye bağlama --------------------------------------------------------------------------------------------------------
_EK = re.compile(r"/[A-Z]{2}$|\b(?:anonim (?:sirketi|ortakligi)|a\.? ?[so]\.?)$", re.I)
_ILK = re.compile(r"\S+ (?:l['’])?(?:the )?([a-z0-9]+)")                                       # inst.fold: "kod ad …"
_yalin = lambda s: " ".join(re.sub(r"[^a-z0-9]+", " ", tr.fold(s)).split())
_dizin_: Tuple[Any, Dict[str, str]] = (None, {})


def _isin(cusip: str) -> str:
    """ABD ve Kanada kâğıdının ISIN'i CUSIP'inden: 037833100 → US0378331005"""
    if not re.fullmatch(r"[A-Z0-9]{9}", cusip):
        return ""
    s = "".join(str(int(c, 36)) for c in "US" + cusip)
    t = sum(sum(divmod(int(c) * (2 if i % 2 == 0 else 1), 10)) for i, c in enumerate(reversed(s)))
    return f"US{cusip}{-t % 10}"


def _dizin() -> Dict[str, str]:
    """{ISIN: sembol}. Aynı ISIN birkaç satırdaysa yurdundaki asıl hisse, sonra kopyası; borsadan çıkmış olan en son."""
    global _dizin_
    tag = (str(mdb.path), inst._ver, mdb.val("SELECT COUNT(*) FROM inst"))
    if _dizin_[0] != tag:
        iyi: Dict[str, Tuple[tuple, str]] = {}
        for s, i, a, m in mdb.tuples("SELECT sym,isin,active,meta FROM inst WHERE kind IN ('US','INT') AND isin!=''"):
            q = (not a, '"dup"' in (m or ""), len(s), s)
            if i not in iyi or q < iyi[i][0]:
                iyi[i] = (q, s if a else "")                           # borsadan çıkmış satır yerine adıyla bugünkü aranır
        _dizin_ = (tag, {i: s for i, (_, s) in iyi.items() if s})
    return _dizin_[1]


def _unvan(ad: str) -> str:
    """Türk şirketinin unvanı, ortaklık türü atılmış: BİM BİRLEŞİK MAĞAZALAR A.Ş. → bim birlesik magazalar"""
    s = tr.fold(ad).replace(".", "").strip()
    return _yalin(_EK.sub("", _EK.sub("", s)))


def _firma(ad: str) -> str:
    """Adı eşleştirme anahtarı: L'Air Liquide SA → air liquide; AES Corp/The → aes"""
    return yurtdisi.firm(re.sub(r"^L['’]|/(?:[A-Z]{2}|The)$", "", ad))


def _adla(eksik: Dict[int, list]) -> Dict[int, str]:
    """ISIN'i dizinde bulunmayan hisseler: bölünme ya da yeniden kuruluşla numarası değişenler (Lam Research), Borsa İstanbul şirketleri ve yeni gelenler.
    Sırayla: Türk ISIN'inin içindeki kod, rapordaki borsa kodu (adı da tutuyorsa), aynı ülkede aynı ad."""
    out: Dict[int, str] = {}
    ara: Dict[str, List[int]] = {}
    for i, r in eksik.items():
        if r[1][:3] in ("TRA", "TRE") and inst.get("EQ:" + r[1][3:8]):
            out[i] = "EQ:" + r[1][3:8]
        else:
            k = _firma(r[0])
            if k:
                ara.setdefault(k.split()[0], []).append(i)
    if not ara:
        return out
    adlar: Dict[str, List[Tuple[str, str]]] = {}
    bist = any(eksik[i][1][:2] == "TR" or eksik[i][6] == "TR" for q in ara.values() for i in q)
    for s, n, f, m in mdb.tuples("SELECT sym,name,fold,meta FROM inst WHERE kind IN ('US','INT') AND active=1 AND grp NOT IN (%s)" % ",".join("?" * len(inst.FUNDS + (inst.NOTES,))), *inst.FUNDS, inst.NOTES):
        w = _ILK.match(f)
        if w and w[1] in ara:
            adlar.setdefault(_firma(n), []).append((s, m or ""))
    turk = {_unvan((inst._row({"meta": m}) or {})["meta"].get("title") or n): s for s, n, m in mdb.tuples("SELECT sym,name,meta FROM inst WHERE kind='EQ' AND active=1")} if bist else {}
    for q in ara.values():
        for i in q:
            r = eksik[i]
            if r[1][:2] == "TR" or r[6] == "TR":
                u = _unvan(r[0])
                s = turk.get(u) or next((s for k, s in turk.items() if len(u) > 8 and (k.startswith(u) or u.startswith(k) and len(k) > 8)), "")
            else:
                k = _firma(r[0])
                xs = adlar.get(k)
                if not xs:                                     # “BlackRock Funding Inc/DE”: adının başı tek bir şirketi gösteriyorsa odur
                    kisa = [a for a in adlar if len(a) > 5 and k.startswith(a + " ")]
                    xs = adlar[kisa[0]] if len(kisa) == 1 else []
                s = _aday(r, xs)
            if s:
                out[i] = s
    return out


def _aday(r: list, xs: List[Tuple[str, str]]) -> str:
    """Aynı adlı adaylardan raporun ülkesine uyan; asıl hisse kopyadan, kod tutuyorsa o ötekilerden önce."""
    if not xs:
        return ""
    M = {s: (inst._row({"meta": m}) or {})["meta"] for s, m in xs}
    ulk = {yer(r[1][:2]), yer(r[6])} - {""}

    def puan(s: str) -> tuple:
        b = borsa.of(inst.get(s) or {"kind": "", "grp": ""})
        return (s.partition(":")[2] != r[3], not ({yer(M[s].get("ctry") or ""), b.country if b else ""} & ulk), bool(M[s].get("dup")), -(M[s].get("sz") or 0), len(s), s)
    s = min(M, key=puan)
    kod, yad = puan(s)[:2]
    return s if not kod or not yad or len({M[x].get("home") or x for x in M}) == 1 else ""


class _Kayit(NamedTuple):
    ad: str
    kind: str
    grp: str
    sektor: str
    ulke: str
    key: str


def _kayitlar(syms: Iterable[str]) -> Dict[str, _Kayit]:
    """Sembollerin adı, sektörü, ülkesi ve şirket anahtarı; toplu okunur (dünya fonunda on bin hisse)."""
    xs, out, no = sorted(set(syms)), {}, edgar.numaralar()
    for i in range(0, len(xs), 900):
        for s, code, n, k, g, sek, m in mdb.tuples("SELECT sym,code,name,kind,grp,sector,meta FROM inst WHERE sym IN (%s)" % ",".join("?" * len(xs[i:i + 900])), *xs[i:i + 900]):
            q = (inst._row({"meta": m}) or {})["meta"]
            if k == "EQ":
                out[s] = _Kayit(n, k, g, yurtdisi.gics(code, sek)[0], "Türkiye", f"KAP:{q['oid']}" if q.get("oid") else s)
                continue
            b = borsa.of({"kind": k, "grp": g, "sym": s, "code": code, "meta": q})
            c = no.get(code.replace(".", "-").replace("/", "-")) if k == "US" and not q.get("dup") else 0
            out[s] = _Kayit(n, k, g, sek or "", yer(q.get("ctry") or "") or (b.country if b and k == "INT" else ""), q.get("home") or (f"CIK:{c}" if c else s))
    return out


def _anahtar(r: list) -> str:
    return "L:" + r[4] if r[4] and r[7] in ("hisse", "fon") else "I:" + (r[1] or r[2]) if r[1] or r[2] else "N:" + _yalin(r[0])


def _fonlar(eksik: Dict[int, list]) -> Dict[int, str]:
    """Fonun içindeki fon: adıyla bizdeki borsa fonu"""
    if not eksik:
        return {}
    at = {_yalin(n): s for s, n in mdb.tuples("SELECT sym,name FROM inst WHERE kind='US' AND active=1 AND grp IN (%s)" % ",".join("?" * len(inst.FUNDS)), *inst.FUNDS)}
    at.update({_yalin(k.name): k.sym for k in etf.picks().values() if k.m == "US"})
    return {i: at[_yalin(r[0])] for i, r in eksik.items() if _yalin(r[0]) in at}


def esle(rows: Sequence[list]) -> Dict[str, str]:
    """{satırın sırası (metin): bizdeki sembol}. Numarasıyla, olmazsa adıyla; bulunamayan yazılmaz."""
    D = _dizin()
    at = {i: D.get(r[1]) or D.get(_isin(r[2])) or "" for i, r in enumerate(rows) if r[7] in ("hisse", "fon")}
    at.update(_adla({i: rows[i] for i, s in at.items() if not s and rows[i][7] == "hisse" and rows[i][5] > 0}))
    at.update(_fonlar({i: rows[i] for i, s in at.items() if not s and rows[i][7] == "fon"}))
    return {str(i): s for i, s in at.items() if s}


def coz(rows: Sequence[list], es: Optional[Dict[str, str]] = None) -> List[Kalem]:
    """Raporun satırları → kalemler, ağırlığa göre büyükten küçüğe. Dizinde bulunmayanın adı, ülkesi rapordaki gibi kalır; sektörü bilinmez.
    es: esle()'nin saklanmış sonucu."""
    at = esle(rows) if es is None else es
    K = _kayitlar(at.values())
    out = []
    for i, r in enumerate(rows):
        s = at.get(str(i)) or ""
        k = K.get(s)
        tur = r[7] if not k else "fon" if k.grp in inst.FUNDS else "hisse"
        out.append(Kalem(k.ad if k else r[0], r[5], tur, s if k else "", k.key if k else _anahtar(r), (k.ulke if k and tur == "hisse" else "") or yer(r[6]), k.sektor if k and tur == "hisse" else "", r[4], r[8], r[9], r[10], r[11], r[12], r[13]))
    return sorted(out, key=lambda x: -x.w)


# --- fonun raporu --------------------------------------------------------------------------------------------------------------------------
_liste: Tuple[Any, float, Dict[str, List[Any]]] = (None, 0.0, {})
_mem: "OrderedDict[tuple, List[Kalem]]" = OrderedDict()


def liste(wait: float = 8.0) -> Dict[str, List[Any]]:
    """{kod: [ortaklığın numarası, fonun numarası]}; ayda bir yenilenir"""
    global _liste
    if _liste[0] != str(mdb.path) or time.time() - _liste[1] > 600:
        v, _ = cache.get("sec:fonlar", AY, nport.fonlar, src="SEC", wait=wait)
        _liste = (str(mdb.path), time.time(), v)
    return _liste[2]


def _al(cik: int, seri: str) -> dict:
    """Son rapor. Eldeki hâlâ sonuncuysa belge yeniden indirilmez."""
    xs = nport.raporlar(seri)
    if not xs:
        return {"no": "", "cik": cik}
    x = cache.read(ON + seri)
    if x and x[0].get("no") == xs[0][0]:
        return x[0]
    return dict(nport.rapor(cik, xs[0][0]), no=xs[0][0], ver=xs[0][1], cik=cik, eski=[a for a, _ in xs[1:6]])


def _kalemler(seri: str, no: str, rows: Sequence[list]) -> List[Kalem]:
    """Çözülmüş kalemler bellekte; toplam 60 bin satırı aşınca en eskisi düşer. Eşlemesi depoda da durur: dizin değişmedikçe yeniden aranmaz."""
    tag = (seri, no, str(mdb.path), inst._ver)
    if tag not in _mem:
        _mem[tag] = coz(rows, cache.keep("sec:es1:" + seri, f"{no}:{mdb.val('SELECT COUNT(*) FROM inst')}", lambda: esle(rows)))
        while len(_mem) > 1 and sum(map(len, _mem.values())) > 60000:
            _mem.popitem(last=False)
    _mem.move_to_end(tag)
    return _mem[tag]


def raporu(sym: str, wait: float = 8.0) -> Optional[Icerik]:
    """Fonun kendi raporu; kurumun listesinde yoksa ya da hiç rapor vermemişse None. Veri yoldaysa Slow, alınamadıysa FetchError."""
    r = inst.get(sym)
    if not r or r["kind"] != "US" or r["grp"] not in inst.FUNDS:
        return None
    k = liste(wait).get(r["code"].replace(".", "-"))
    if not k:
        return None
    v, m = cache.get(ON + k[1], TAZE, lambda: _al(k[0], k[1]), src="SEC", as_of=lambda v: str(v.get("gun") or ""), wait=wait)
    return Icerik(sym, r["code"], "", v["ad"], v["gun"], v["ver"], v["net"], _kalemler(k[1], v["no"], v["rows"]), v["cik"], v["no"], tuple(v["eski"]), m) if v.get("no") else None


# --- raporu olmayan fon ---------------------------------------------------------------------------------------------------------------------
# Endeks → raporu olan ABD fonu. "~" varsa aynı pazarın yakın endeksi: tek hisse tavanı ya da küçük şirketlerin girip girmediği ayrılır
_YERINE = {a: (b.lstrip("~"), b[0] != "~") for a, _, b in (x.partition("=") for x in (
    "MSCI World=URTH|MSCI ACWI IMI=SPGM|MSCI China A Inclusion=CNYA|DAX=DAX|S&P 500 (avro korumalı)=VOO|ICE US Treasury 1-3 Year Bond=SHY|"
    "ICE US Treasury 3-7 Year Bond=IEI|ICE US Treasury 7-10 Year Bond=IEF|ICE US Treasury 20+ Year Bond=TLT|ICE US Treasury Short Bond=~SHV|"
    "Bloomberg US Government Inflation-Linked Bond=~TIP|iBoxx $ Liquid High Yield Capped=~HYG|FTSE All-World=~VT|"
    "Solactive GBS Global Markets Large & Mid Cap=~ACWI|FTSE Developed Europe=~VGK|MSCI Europe=~IEUR|STOXX Europe 600=~IEUR|FTSE Emerging=~VWO|"
    "MSCI Brazil=~EWZ|MSCI Japan IMI=~EWJ|MSCI Korea 20/35=~EWY|MSCI Taiwan 20/35=~EWT|MSCI Saudi Arabia 20/35=~KSA|MSCI Turkey=~TUR|"
    "S&P 500 Capped 35/20 Information Technology=~XLK|S&P 500 Capped 35/20 Communication Services=~XLC|S&P 500 Capped 35/20 Consumer Discretionary=~XLY|"
    "S&P 500 Capped 35/20 Consumer Staples=~XLP|S&P 500 Capped 35/20 Energy=~XLE|S&P 500 Capped 35/20 Financials=~XLF|S&P 500 Capped 35/20 Health Care=~XLV|"
    "S&P 500 Capped 35/20 Industrials=~XLI|S&P 500 Capped 35/20 Materials=~XLB|S&P 500 Capped 35/20 Utilities=~XLU"
).split("|"))}


def yerine(sym: str) -> List[Tuple[str, bool]]:
    """Fonun kendi raporu yoksa bakılabilecek ABD fonları, iyiden kötüye: [(sembol, aynı endeks mi)]. SPY → VOO, IVV; VWCE.DE → VT."""
    k = etf.picks().get(sym)
    if not k or not k.index or k.s == "kaldirac":
        return []
    same = [p for p in etf.picks().values() if p.index == k.index and p.sym != sym and p.m == "US" and p.s != "kaldirac"]
    out = [(p.sym, True) for p in sorted(same, key=lambda p: p.ord)]
    v = _YERINE.get(k.index)
    return out + [("US:" + v[0], v[1])] if v and inst.get("US:" + v[0]) and all(s != "US:" + v[0] for s, _ in out) else out


def _endeksten(sym: str) -> Optional[Icerik]:
    """Endeksin üye listesinden: ağırlıklar bizim piyasa değerimizle (fiyat ağırlıklı endekste fiyatla) hesaplanır."""
    k = etf.picks().get(sym)
    ix = uyelik.named(k.index) or uyelik.named(k.index.replace("Industrial Average", "").strip()) if k and k.index else None
    a = uyelik.weights(ix.id) if ix else None
    if not ix or not a or len(a.w) < 10:
        return None
    ss = {("US:" if (inst.get("US:" + c) and "US" in ix.ms) else "INT:") + c: w for c, w in a.w.items()}
    K = _kayitlar(ss)
    rows = [Kalem(K[s].ad, w, "hisse", s, K[s].key, K[s].ulke, K[s].sektor) for s, w in ss.items() if s in K]
    return Icerik(sym, ix.name, "endeks", ix.name, a.d, a.d, 0.0, sorted(rows, key=lambda x: -x.w))


def ic(sym: str, wait: float = 8.0) -> Optional[Icerik]:
    """Fonun içindekiler: kendi raporu, yoksa aynı ya da yakın endeksi izleyen fonunki, o da yoksa endeksin üye listesi. Hiçbiri yoksa None."""
    x = raporu(sym, wait)
    if x:
        return x
    ys = yerine(sym)
    for tam in (True, False):
        for s, t in ys:
            y = raporu(s, wait) if t == tam else None
            if y:
                return y._replace(sym=sym, yol="ayni" if t else "yakin")
        if tam:
            e = _endeksten(sym)
            if e:
                return e
    return None


# --- şirket başına -----------------------------------------------------------------------------------------------------------------------------
def _bag(rows: Iterable[Kalem]) -> Dict[str, str]:
    """{anahtar: ortak anahtar}: raporda ihraççı numarası aynı olan pay grupları tek şirkettir (VOLV-A ile VOLV-B). Numara yanlış yazılmış
    olabilir; adlarının ilk sözcüğü de tutmalı."""
    ata: Dict[str, str] = {}

    def kok(x: str) -> str:
        while x in ata:
            x = ata[x]
        return x
    lei: Dict[str, Dict[str, str]] = {}
    for k in rows:
        if k.lei and k.tur == "hisse":
            lei.setdefault(k.lei, {}).setdefault(k.key, k.ad)
    for ks in lei.values():
        if len(ks) > 1:                                    # adlar yalnız gerekince ayıklanır: dünya fonunda on bin şirket var
            ilk: Dict[str, str] = {}
            for key, ad in ks.items():
                a, b = kok(ilk.setdefault(_yalin(ad).split(" ")[0], key)), kok(key)
                if a != b:
                    ata[max(a, b)] = min(a, b)
    return {x: kok(x) for x in ata}


def sirketler(rows: Sequence[Kalem], tur: Sequence[str] = KISI, bag: Optional[Dict[str, str]] = None) -> List[Sirket]:
    """Kalemler şirket başına toplanmış, büyükten küçüğe. Kapatılmış (sıfır değerli) kalemler sayılmaz."""
    bag = _bag(rows) if bag is None else bag
    g: Dict[str, List[Kalem]] = {}
    for k in rows:
        if k.tur in tur and k.w:
            g.setdefault(bag.get(k.key, k.key), []).append(k)
    out = []
    for key, ks in g.items():
        b = max(ks, key=lambda k: (bool(k.sym), k.w))
        out.append(Sirket(key, kagit(b) if b.vade else b.ad, b.sym, sum(k.w for k in ks), b.ulke, b.sektor, tuple(dict.fromkeys(k.sym for k in ks if k.sym))))
    return sorted(out, key=lambda s: -s.w)


def kagit(k: Kalem) -> str:
    """Tahvilin ayırt edici adı: Hazine'nin 46 tahvilinin adı aynıdır. “U.S. Treasury Bonds 4.75% 2055-05”"""
    return f"{k.ad} {k.faiz:g}% {k.vade // 10000}-{k.vade // 100 % 100:02d}"


def yari(ws: Sequence[float], pay: float = 0.5) -> int:
    """Toplamın yarısını tutan en az sayıda kalem. ws büyükten küçüğe."""
    hedef, t = sum(ws) * pay, 0.0
    for i, w in enumerate(ws):
        t += w
        if t >= hedef - 1e-9:
            return i + 1
    return len(ws)


def dagilim(rows: Iterable[Kalem], alan: Callable[[Kalem], str]) -> List[Tuple[str, float]]:
    """[(ad, toplam ağırlık)], büyükten küçüğe; adı boş olan en sonda."""
    g: Dict[str, float] = {}
    for k in rows:
        a = alan(k)
        g[a] = g.get(a, 0.0) + k.w
    return sorted(g.items(), key=lambda x: (not x[0], -x[1]))


# --- tahvil fonu --------------------------------------------------------------------------------------------------------------------------------
KIM = {"UST": "ABD Hazinesi", "USGA": "ABD kamu kurumları", "USGSE": "ABD kamu kurumları", "CORP": "Şirketler", "MUN": "Belediye ve eyaletler", "NUSS": "Yabancı devletler"}


class Tahvil(NamedTuple):
    n: int
    pay: float                                     # tahvillerin fondaki payı, %
    vade: float                                    # kalan vade, yıl; ağırlıklı ortalama
    kupon: float                                   # yıllık kupon, %; ağırlıklı ortalama
    kapsam: float                                  # aşağıdakilerin hesaplandığı düz tahvillerin (sabit faizli, dolar) tahviller içindeki payı, %
    getiri: Optional[float]                        # rapor günündeki fiyatla vadeye kadar tutulursa yıllık getiri, %
    oyna: Dict[float, float]                       # {bütün faizler şu kadar puan değişirse: değerinin değişimi, %}; hesaplanamıyorsa boş

    @property
    def art(self) -> Optional[float]:
        """Faizler 1 puan artarsa"""
        return self.oyna.get(1.0)

    @property
    def az(self) -> Optional[float]:
        return self.oyna.get(-1.0)


PUAN = (-2.0, -1.0, -0.5, 0.5, 1.0, 2.0)


def _fiyat(y: float, c: float, n: float) -> float:
    """Yarım yılda bir kupon ödeyen, vadesine n yıl kalan tahvilin işlemiş faiziyle birlikte fiyatı; y ve c yıllık %"""
    k = math.ceil(n * 2 - 1e-9)
    f, i = n * 2 - k + 1, y / 200                                              # ilk kupona kalan, yarım yılın kesri olarak
    v = 1 / (1 + i)
    a = k if abs(i) < 1e-12 else (1 - v ** k) / i * (1 + i)                    # ilk ödeme günündeki değeriyle k eşit ödeme
    return (c / 2 * a + 100 * v ** (k - 1)) * v ** f


def _islemis(c: float, n: float) -> float:
    return c / 2 * (math.ceil(n * 2 - 1e-9) - n * 2)


def _verim(px: float, c: float, n: float) -> Optional[float]:
    """Temiz fiyattan yıllık getiri; kiriş yöntemiyle"""
    a, b = c / max(px, 1) * 100, c / max(px, 1) * 100 + 1
    px += _islemis(c, n)
    fa, fb = _fiyat(a, c, n) - px, _fiyat(b, c, n) - px
    for _ in range(40):
        if abs(fb) < 1e-7:
            return b
        if fa == fb:
            return None
        a, b, fa = b, min(max(b - fb * (b - a) / (fb - fa), -50.0), 150.0), fb
        fb = _fiyat(b, c, n) - px
    return None


def tahvil(x: Icerik) -> Optional[Tahvil]:
    """Fonun tahvilleri bir arada. Faiz duyarlılığı yalnız düz tahvilden hesaplanır: konut kredisi destekli kâğıtta geri ödeme erken gelir,
    belediye tahvili erken geri alınır, enflasyona endeksli olanın faizi reeldir; üçünde de vadeye bakan hesap yanıltır."""
    g = tr.to_date(x.gun)
    ts = [(k, (tr.to_date(k.vade) - g).days / 365.25) for k in x.rows if k.tur in ("tahvil", "menkul") and k.w > 0 and k.vade > x.gun]
    top = sum(k.w for k, _ in ts)
    if not ts or top <= 0:
        return None
    s: List[Tuple[float, float, List[float]]] = []
    for k, n in ts:
        if k.tur == "tahvil" and k.sabit and 20 < k.fiyat < 250 and n > 0.02 and k.kim != "MUN" and not re.search(r"inflation|\btips?\b|\btii\b", k.ad, re.I):
            y = _verim(k.fiyat, k.faiz, n)
            if y is not None and -5 < y < 40:
                p = k.fiyat + _islemis(k.faiz, n)
                s.append((k.w, y, [_fiyat(y + d, k.faiz, n) / p - 1 for d in PUAN]))
    w = sum(q[0] for q in s)
    return Tahvil(len(ts), top, sum(k.w * n for k, n in ts) / top, sum(k.w * k.faiz for k, _ in ts) / top, w / top * 100, sum(a * y for a, y, _ in s) / w if w > 0 else None,
                  {d: sum(q[0] * q[2][i] for q in s) / w * 100 for i, d in enumerate(PUAN)} if w > 0 else {})


# --- iki fon -----------------------------------------------------------------------------------------------------------------------------------
class Ortusme(NamedTuple):
    pay: float                                     # %; her şirkette iki ağırlığın küçüğü, toplanmış
    ortak: List[Tuple[Sirket, float, float]]       # (şirket, a'daki ağırlığı, b'deki), ortak payı büyük olan önce
    a: List[Sirket]                                # yalnız a'da olanlar
    b: List[Sirket]


KAGIT = ("hisse", "fon", "tahvil", "menkul", "not", "emtia", "gayrimenkul")


def ortusme(a: Icerik, b: Icerik) -> Ortusme:
    """İki fonun ortak payı: 100 lirayı bölüştürürken kaç lira aynı şirketlere aynı ağırlıkla gider. Aynı endeksi izleyen iki fonda 100'e yakındır."""
    bag = _bag(a.rows + b.rows)
    x, y = ({s.key: s for s in sirketler(z.rows, KAGIT, bag) if s.w > 0} for z in (a, b))
    ortak = sorted(((s, s.w, y[k].w) for k, s in x.items() if k in y), key=lambda q: -min(q[1], q[2]))
    return Ortusme(sum(min(p, q) for _, p, q in ortak), ortak, [s for k, s in x.items() if k not in y], [s for k, s in y.items() if k not in x])


# --- bugüne taşıma ------------------------------------------------------------------------------------------------------------------------
def oranlar(syms: Iterable[str], gun: int) -> Dict[str, float]:
    """{sembol: rapor gününden bu yana dolarla fiyatının kaç katı olduğu}. O günü ya da yakın geçmişi depoda olmayan yazılmaz."""
    xs, out, kur = sorted(set(syms)), {}, {}                                                                         # type: Tuple[List[str], Dict[str, float], Dict[str, Optional[float]]]
    g, son = tr.to_date(gun).toordinal() - yurtdisi._ORG, cal.date().toordinal() - yurtdisi._ORG
    bas = tr.ymd(tr.to_date(gun) - dt.timedelta(days=20))

    def carpan(ccy: str) -> Optional[float]:
        if ccy not in kur:
            try:
                f = etf.to(ccy, "USD", bas)
                a, b = (f(gun), f(cal.today())) if f else (1.0, 1.0)
                kur[ccy] = b / a if a and b else None
            except KeyError:
                kur[ccy] = None
        return kur[ccy]
    for i in range(0, len(xs), 900):
        q = xs[i:i + 900]
        for s, ccy, d, c in mdb.tuples("SELECT i.sym,i.ccy,w.d,w.c FROM inst i JOIN wser w ON w.inst=i.id WHERE w.d IS NOT NULL AND i.sym IN (%s)" % ",".join("?" * len(q)), *q):
            a, b = yurtdisi._unpack(d, c)
            j, k = bisect_right(a, g) - 1, carpan(ccy or "USD")
            if j >= 0 and g - a[j] <= 10 and son - a[-1] <= 20 and b[j] > 0 and k:
                out[s] = b[-1] / b[j] * k
    for s in (s for s in xs if s.startswith("EQ:")):
        h, k = bars.hist(s, bas, fresh=False), carpan("TRY")
        j = bisect_right(h["d"], gun) - 1
        if j >= 0 and h["c"][j] and h["c"][-1] and k:
            out[s] = h["c"][-1] / h["c"][j] * k
    return out


_bugun: Dict[tuple, tuple] = {}


def bugun(x: Icerik) -> Tuple[Icerik, Dict[str, float]]:
    """Ağırlıkların bugünkü tahmini: fon o günden beri alım satım yapmamış sayılır, paylar fiyatlarıyla bugüne taşınır. Fiyatı bilinmeyen hisse
    ötekilerin ortalaması kadar oynar; tahvil, nakit ve türev yerinde sayılır. Hisselerin %80'inden azının fiyatı biliniyorsa tahmin yapılmaz: x aynen, {} döner."""
    key = (x.sym, x.kod, x.no, x.gun, str(mdb.path), inst._ver)
    hit = _bugun.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1], hit[2]
    R = oranlar((k.sym for k in x.rows if k.sym and k.tur in ("hisse", "fon")), x.gun)
    tum = x.pay("hisse", "fon")
    var = sum(k.w for k in x.rows if k.sym in R and k.w > 0)
    y = x
    if tum > 1 and var >= 0.8 * tum:
        ort = sum(k.w * R[k.sym] for k in x.rows if k.sym in R and k.w > 0) / var
        w = [k.w * (R.get(k.sym, ort) if k.tur in ("hisse", "fon") else 1.0) for k in x.rows]
        top = sum(k.w for k in x.rows) / (sum(w) or 1)
        y = x._replace(rows=sorted((k._replace(w=v * top) for k, v in zip(x.rows, w)), key=lambda k: -k.w))
    else:
        R = {}
    if len(_bugun) > 40:
        _bugun.clear()
    _bugun[key] = (time.time(), y, R)
    return y, R


def etki(x: Icerik, R: Dict[str, float], bag: Optional[Dict[str, str]] = None) -> Dict[str, float]:
    """{şirketin anahtarı: rapordan bu yana fonu tek başına yüzde kaç oynattığı}. x rapordaki ağırlıklarla, R: bugun()'ün ikinci değeri."""
    bag = _bag(x.rows) if bag is None else bag
    g: Dict[str, float] = {}
    for k in x.rows:
        if k.sym in R and k.w and k.tur == "hisse":
            a = bag.get(k.key, k.key)
            g[a] = g.get(a, 0.0) + k.w * (R[k.sym] - 1)
    return g


# --- portföy ---------------------------------------------------------------------------------------------------------------------------------
class Pay(NamedTuple):
    key: str
    ad: str
    sym: str
    ulke: str
    sektor: str
    oz: float                                      # doğrudan sahip olunan, portföyün %'si
    fon: float                                     # fonların içinden gelen
    yol: List[Tuple[str, float]]                   # [(fonun kodu, oradan gelen pay)], büyükten küçüğe

    @property
    def w(self) -> float:
        return self.oz + self.fon


class Portfoy(NamedTuple):
    sirket: List[Pay]                              # toplam payı büyük olan önce
    acik: List[Tuple[dict, Icerik]]                # içi açılan fonlar ve bugüne taşınmış içerikleri
    kapali: List[Tuple[dict, str]]                 # açılamayanlar ve nedeni: yolda | hata | kaldirac | yerli | yok
    oteki: List[Tuple[str, float]]                 # şirket payı olmayan bölüm, türüyle


def _yerli(kod: str) -> Optional[Icerik]:
    """TEFAS ya da Borsa İstanbul fonunun içindeki hisseler: KAP'taki aylık portföy raporundan. Raporu okunmamışsa None."""
    try:
        from . import tutan                                                                                                                # type: ignore[attr-defined]
    except ImportError:
        return None
    k = tutan.exchange_codes().get(kod, kod)
    v = tutan.inside(k)
    if not v:
        return None
    ws = {"EQ:" + r["sym"]: r["w"] for r in v["rows"] if r["w"]}
    K = _kayitlar(ws)
    return Icerik(k, kod, "", kod, v["d"] or 0, 0, 0.0, sorted((Kalem(K[s].ad, w, "hisse", s, K[s].key, "Türkiye", K[s].sektor) for s, w in ws.items() if s in K), key=lambda q: -q.w))


def _fonu(p: dict, wait: float) -> Tuple[Optional[Icerik], str]:
    """Portföydeki bir fonun içi ya da açılamama nedeni."""
    if p["kind"] in ("FON", "ETF"):
        x = _yerli(p["code"])
        return x, "" if x else "yerli"
    f = etf.info(inst.need(p["sym"]))
    if f.get("s") in ("emtia", "kripto", "doviz"):
        return None, "mal"
    if f.get("k"):
        return None, "kaldirac"
    try:
        x = ic(p["sym"], wait)
    except Slow:
        return None, "yolda"
    except FetchError:
        return None, "hata"
    return x, "" if x else "yok"


def portfoy(ps: Sequence[dict], wait: float = 0.3) -> Portfoy:
    """Fonlar açılınca elde gerçekte ne var? ps: pf.holdings() satırları. Paylar portföyün bütününe göredir; fonların içi bugünkü fiyatlarla tahmindir."""
    from . import pf
    oz: List[Kalem] = []
    acik: List[Tuple[dict, Icerik]] = []
    kapali: List[Tuple[dict, str]] = []
    ot: Dict[str, float] = {}

    def koy(ad: str, w: float) -> None:
        if abs(w) > 1e-9:
            ot[ad] = ot.get(ad, 0.0) + w
    K = _kayitlar(p["sym"] for p in ps if pf.is_firm(p))
    for p in ps:
        w = p.get("w") or 0.0
        if p["sym"] in K:
            k = K[p["sym"]]
            oz.append(Kalem(k.ad, w, "hisse", p["sym"], k.key, k.ulke, k.sektor))
        elif pf.is_fund(p) or p["kind"] in ("FON", "ETF"):
            x, neden = _fonu(p, wait)
            if x:
                acik.append((p, bugun(x)[0]))
            elif neden == "mal":                            # altın fonunun içinde açılacak şirket yok, altındır
                koy(etf.info(inst.need(p["sym"])).get("a") or "Emtia", w)
            else:
                kapali.append((p, neden))
                koy("İçi açılamayan fonlar", w)
        else:
            koy(pf.kind_of(p), w)
    bag = _bag(oz + [k for _, x in acik for k in x.rows])
    g: Dict[str, dict] = {}

    def ekle(k: Kalem, w: float, yol: str) -> None:
        q = g.setdefault(bag.get(k.key, k.key), {"en": (0, 0.0), "k": k, "oz": 0.0, "yol": {}})
        if yol:
            q["yol"][yol] = q["yol"].get(yol, 0.0) + w
        else:
            q["oz"] += w
        if (not yol, w) > q["en"]:                           # adı, doğrudan sahip olunandan; yoksa en büyük kalemden
            q["en"], q["k"] = (not yol, w), k
    for k in oz:
        ekle(k, k.w, "")
    for p, x in acik:
        w, top = p.get("w") or 0.0, 0.0
        for k in x.rows:
            if k.tur == "hisse":
                ekle(k, w * k.w / 100, p["code"])
            elif k.tur != "nakit":
                koy(AD[k.tur], w * k.w / 100)
            top += k.w if k.tur != "nakit" else 0.0
        koy("Fonların nakdi ve kalanı", w * (100 - top) / 100)
    sirket = [Pay(a, q["k"].ad, q["k"].sym, q["k"].ulke, q["k"].sektor, q["oz"], sum(q["yol"].values()), sorted(q["yol"].items(), key=lambda t: -t[1])) for a, q in g.items()]
    return Portfoy(sorted(sirket, key=lambda s: -s.w), acik, kapali, sorted(((a, w) for a, w in ot.items() if abs(w) >= 0.005), key=lambda t: -t[1]))


# --- tersi: şirketi hangi fonlar tutuyor -------------------------------------------------------------------------------------------------------
def acilmis() -> Dict[str, str]:
    """İçi daha önce açılmış ve saklanan fonlar: {fonun numarası: sembol}"""
    ks = {k[len(ON):] for k, in mdb.tuples("SELECT k FROM kv WHERE k>=? AND k<?", ON, ON[:-1] + ";")}
    out: Dict[str, str] = {}
    for kod, (_, seri) in liste().items() if ks else ():
        if seri in ks and seri not in out:                                  # aynı fonun borsada işlem görmeyen payları da listededir
            r = inst.get("US:" + kod.replace("-", ".")) or inst.get("US:" + kod)
            if r and r["active"] and r["grp"] in inst.FUNDS:
                out[seri] = r["sym"]
    return out


class Tutan(NamedTuple):
    sym: str
    ad: str
    w: float                                       # bugünkü tahmin; yapılamıyorsa rapordaki
    rapor: float
    sira: int                                      # fondaki kaçıncı büyük şirket
    n: int
    gun: int


def _icinde(f: str) -> dict:
    """Fonun şirketleri aranmaya hazır: {"gun", "n", "k": {şirketin anahtarı: [bugün, rapordaki, sırası]}}. Kaldıraçlı fonun hisse listesi gerçek payını göstermez, sayılmaz."""
    x = None if etf.info(inst.need(f)).get("k") else raporu(f, 5.0)
    if not x or not x.pay("hisse"):
        return {}
    y, bag = bugun(x)[0], _bag(x.rows)
    r = {s.key: s.w for s in sirketler(x.rows, bag=bag)}
    ss = sirketler(y.rows, bag=bag)
    w = {s.key: [round(s.w, 4), round(r.get(s.key, 0.0), 4), i + 1] for i, s in enumerate(ss)}
    return {"gun": x.gun, "n": len(ss), "k": {k.key: w[bag.get(k.key, k.key)] for k in x.rows if k.tur == "hisse" and bag.get(k.key, k.key) in w}}


def tersi(sym: str) -> Tuple[List[Tutan], int]:
    """Şirketi tutan fonlar, ağırlığı büyük olan önce; yalnız içi burada açılmış olanlardan. İkinci değer bakılan (hisse tutan) fon sayısı."""
    K = _kayitlar([sym]).get(sym)
    out, n = [], 0
    for seri, f in acilmis().items() if K else ():
        at = mdb.val("SELECT fetched FROM kv WHERE k=?", ON + seri, default=0)
        try:
            v = cache.keep("sec:ters1:" + seri, f"{cal.today()}:{at:.0f}", lambda f=f: _icinde(f))                                         # type: ignore[misc]
        except FetchError:
            continue
        if v:
            n += 1
            e = v["k"].get(K.key)                                                                                                   # type: ignore[union-attr]
            if e:
                out.append(Tutan(f, (inst.get(f) or {}).get("name") or f, e[0], e[1], e[2], v["n"], v["gun"]))
    return sorted(out, key=lambda t: -t.w), n

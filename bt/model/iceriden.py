"""Yöneticiler kendi şirketlerinin hissesini alıyor mu, satıyor mu? Kaynak: SEC'e verilen Form 4 bildirimleri (iki iş günü içinde verilir).

Alış, borsadan kendi parasıyla alıştır (kod P); satış, borsada satıştır (S). Hak ediş, opsiyon kullanımı, vergi kesintisi, hediye alış ya da satış sayılmaz.
Aylar önce verilmiş otomatik talimatla (10b5-1) yapılan satış ayrı tutulur: bugünkü görüşü göstermez.
Bir şirketin son bir yılı tek tek bildirimlerden okunur (bir kez; belge değişmez), bütün piyasa kurumun üç ayda bir yayımladığı toplu dosyadan.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import time
import zipfile
from bisect import bisect_right
from collections import Counter
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from ..core import cache, cal, errors, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, Slow
from ..sources import sec, secform
from ..sources.secform import KURUL, ORTAK10, YONETICI
from . import bars, edgar, inst, wfin, yurtdisi

YIL, COK = 366, 130                                   # okunan geriye dönük gün; bir şirket için en çok bildirim
FORM = ("4", "4/A", "5", "5/A")
KODLAR = {"P": "Alış", "S": "Satış", "A": "Şirket verdi", "M": "Hak kullandı", "X": "Hak kullandı", "F": "Vergiye kesildi", "G": "Hediye", "C": "Dönüştürdü", "D": "Şirkete geri verdi", "U": "Çağrıda sattı", "W": "Miras"}


class Islem(NamedTuple):
    d: int                           # işlemin günü
    f: int                           # bildirimin verildiği gün
    kc: int                          # kişinin SEC numarası
    kim: str
    bag: int                         # YONETICI | KURUL | ORTAK10
    unvan: str
    k: str                           # P alış, S satış, ötekiler KODLAR'da
    q: float                         # artı aldı, eksi elinden çıktı
    p: Optional[float]               # ortalama fiyat
    kalan: Optional[float]           # aynı hesapta kalan
    plan: bool                       # önceden verilmiş talimat (10b5-1)
    dol: bool                        # eş, vakıf, şirket gibi başka hesap üzerinden
    no: str
    ek: int                          # aynı bildirimi birlikte veren öteki kişi sayısı
    hak: bool                        # satılan, aynı gün hak kullanılarak alınanlar

    @property
    def yon(self) -> bool:
        """Yönetici ya da kurul üyesi mi? Yalnız %10 ortağı olan fon değildir."""
        return bool(self.bag & (YONETICI | KURUL))


class Defter(NamedTuple):
    s: edgar.Sirket
    x: List[Islem]                   # yeniden eskiye
    n: int                           # okunacak bildirim: son bir yılınkiler, en çok COK
    okunan: int
    hata: Optional[FetchError]
    hepsi: int                       # son bir yılda verilen


# --- adlar -----------------------------------------------------------------------------------------------------------
_KURUM = re.compile(r"\b(inc|corp|corporation|llc|llp|lp|l\.p|ltd|limited|plc|funds?|trust|partners?|partnership|capital|holdings?|management|group|co|company|sa|s\.a|ag|gmbh|nv|bank|advis[oe]rs?|investments?|investors?|associates|foundation|ventures?|master|gp|equity|global|international|se|ab|asa|oyj|bv|b\.v)\b", re.I)
_EK, _ON = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq"}, {"van", "von", "de", "der", "den", "la", "le", "del", "della", "di", "da", "dos", "ter", "st", "al", "el", "du"}


def _harf(w: str) -> str:
    if not w.isupper() or len(w) < 2 or w.endswith(".") and len(w) < 3:
        return w
    if w.startswith("MC") and len(w) > 3:
        return "Mc" + w[2:].capitalize()
    return re.sub(r"[^\W\d_]+", lambda m: m[0].capitalize(), w)


def ad(s: str) -> str:
    """Kurum kişi adını soyadı önde yazar: "COOK TIMOTHY D" → "Timothy D Cook". Şirket ve fon adlarına dokunulmaz."""
    s = " ".join((s or "").replace(",", " ").split())
    w = s.split(" ")
    if _KURUM.search(s) or len(w) < 2 or len(w) > 6 or re.search(r"[\d&/]", s):
        return " ".join(x if len(x) < 4 and x.isupper() else _harf(x) for x in w)
    ek = [x for x in w if x.lower().strip(".") in _EK]
    w = [x for x in w if x not in ek]
    n = 1
    while n < len(w) - 1 and w[n - 1].lower() in _ON:
        n += 1
    return " ".join([_harf(x) for x in w[n:] + w[:n]] + [x if x.isupper() and len(x) < 4 and x != "JR" else x.capitalize() for x in ek])


_UNVAN = ((r"\b(ceo|chief exec\w*|principal exec\w*)\b", "Genel müdür (CEO)"), (r"\b(cfo|chief fin\w*|principal fin\w*)\b", "Mali işler (CFO)"), (r"\b(coo|chief oper\w*)\b", "Operasyon (COO)"), (r"^(?!.*vice).*\bchair(man|woman|person)?\b", "Kurul başkanı"))


def gorev(bag: int, unvan: str = "") -> str:
    for rx, t in _UNVAN:
        if bag & (YONETICI | KURUL) and re.search(rx, unvan or "", re.I):
            return t
    return "Üst yönetici" if bag & YONETICI else "Kurul üyesi" if bag & KURUL else "%10'dan büyük ortak" if bag & ORTAK10 else "Bildirimde yazmıyor"


# --- bir şirketin son yılı ---------------------------------------------------------------------------------------------
def _anahtar(cik: int) -> str:
    return f"sahip:f4:{cik}"


def _kayit(cik: int) -> Dict[str, list]:
    x = cache.read(_anahtar(cik))
    return x[0] if x else {}


def _topla(cik: int, L: List[edgar.Bildirim]) -> bool:
    """Eksik bildirimleri yeniden eskiye okur. Okunan hemen saklanır; yarıda kalırsa kaldığı yerden sürer."""
    v, n = _kayit(cik), 0
    try:
        for b in L:
            f = secform.form4(sec.belge(cik, b.no, b.belge.rsplit("/", 1)[-1]))
            v[b.no] = [b.gun, f["cik"], int(f["plan"]), f["kim"], f["x"], int(b.tur.endswith("/A"))]
            n += 1
            if n in (3, 6) or n % 10 == 0:
                cache.write(_anahtar(cik), v, "SEC")
                req.step()
    finally:
        if n:
            cache.write(_anahtar(cik), v, "SEC")
    return n > 0


def _islemler(cik: int, v: Dict[str, list], bas: int) -> List[Islem]:
    out: List[Islem] = []
    duz: Set[tuple] = set()                              # düzeltme bildiriminin yerine geçtiği işlemler
    for no in sorted(v, reverse=True):
        gun, sirket, plan, kim, xs, a = v[no]
        if sirket != cik or not kim or gun < bas:          # şirketin kendisinin başka şirketlerde yaptığı işlemler de aynı listede durur
            continue
        o = next((w for w in kim if w[2] & (YONETICI | KURUL)), kim[0])
        g: Dict[tuple, list] = {}
        hak: Counter = Counter()
        for d, k, yon, q, p, kalan, dol, _ in xs:
            if k in ("M", "X") and yon == "A":
                hak[d] += q
            if d < bas or not a and (o[0], d, k) in duz:
                continue
            t = g.setdefault((d, k, yon, bool(dol) and k in ("P", "S")), [0.0, 0.0, 0.0, None, dol])
            t[0] += q
            if p:
                t[1] += q * p
                t[2] += q
            t[3] = kalan
            t[4] = t[4] and dol
        if a:
            duz |= {(o[0], d, k) for d, k, _, _ in g}
        for (d, k, yon, _), t in g.items():
            out.append(Islem(d, gun, o[0], ad(o[1]), o[2], o[3], k, t[0] if yon == "A" else -t[0], t[1] / t[2] if t[2] else None, t[3], bool(plan), bool(t[4]), no, len(kim) - 1, k == "S" and hak[d] >= 0.8 * t[0]))
    out.sort(key=lambda x: (-x.d, -x.f, x.no))
    gor: Dict[tuple, Islem] = {}
    son = []
    for x in out:                                       # fon ile yöneticisi aynı işlemi ayrı ayrı bildirir: bir kez sayılır, yönetici olan kalır
        k = (x.d, x.k, round(x.q, 2), round(x.p or 0, 4))
        y = gor.get(k)
        if y and x.k in ("P", "S") and y.kc != x.kc and (x.dol or y.dol or not x.yon or not y.yon):
            if x.yon and not y.yon:
                son[son.index(y)] = gor[k] = x
            continue
        gor[k] = x
        son.append(x)
    return son


def _defter(s: edgar.Sirket, L: List[edgar.Bildirim], v: Dict[str, list], bas: int, hata: Optional[FetchError]) -> Defter:
    return Defter(s, _islemler(s.cik, v, bas), min(len(L), COK), sum(1 for b in L[:COK] if b.no in v), hata, len(L))


def oku(sym: str, wait: float = 7.0) -> Optional[Defter]:
    """Son bir yılın bildirimleri; SEC'e bildirim vermeyen şirkette None. İlk açılışta en yenileri beklenir, gerisi arkada okunur ve ekran kendiliğinden dolar."""
    s = edgar.sirket(sym)
    if not s:
        return None
    bas = geri(YIL)
    L = [b for b in s.hepsi if b.tur in FORM and b.gun >= bas and b.belge.endswith(".xml")]
    v, hata = _kayit(s.cik), None
    eksik = [b for b in L[:COK] if b.no not in v]
    if eksik:
        try:
            req.run(f"f4:{s.cik}", lambda: _topla(s.cik, eksik), wait=wait if len(eksik) > 0.3 * len(L) or len(eksik) <= 4 else 0, again=600)
        except Slow:
            pass
        except FetchError as e:
            hata = e
        v = _kayit(s.cik)
    return _defter(s, L, v, bas, hata)


def elde(sym: str) -> Optional[Defter]:
    """Yalnız depodaki kayıt; ağa hiç gitmez, arkada da iş başlatmaz: başka ekranların tek cümlesi için."""
    n = edgar.cik(sym)
    if not n or not mdb.val("SELECT 1 FROM kv WHERE k=?", _anahtar(n)):
        return None
    x = cache.read(f"sec:dos:{n}")
    if not x:
        return None
    d = x[0]
    s = edgar.Sirket(n, d["ad"], d["sic"], d["ye"], d["sinif"], [edgar.Bildirim(*q) for q in d["d"]], d["eski"], None)
    bas = geri(YIL)
    return _defter(s, [b for b in s.hepsi if b.tur in FORM and b.gun >= bas and b.belge.endswith(".xml")], _kayit(n), bas, None)


def geri(gun: int, d: int = 0) -> int:
    """Bugünden (ya da d gününden) o kadar gün öncesi"""
    return tr.ymd(tr.to_date(d or cal.today()) - dt.timedelta(days=gun))


# --- değer -----------------------------------------------------------------------------------------------------------
class Deger(NamedTuple):
    x: Islem
    t: Optional[float]               # tutar, dolar; fiyatı güvenilmeyende None
    simdi: Optional[float]           # o günün kapanışından bugüne, %
    kap: Optional[float]             # o günün kapanışı, bugünkü pay sayısına göre


def _seri(r: dict, bas: int) -> Tuple[List[int], List[float], List[tuple], float]:
    """(günler, bölünme düzeltilmiş kapanışlar, sonraki bölünmeler, 1 birimin doları)"""
    h = bars.hist(r["sym"], bas, adj="split", fresh=False)
    return h["d"], h["c"], mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B' AND v<=100", r["id"]), (1.0 if r["ccy"] == "USD" else wfin.fx(r["ccy"], "USD") or 0.0)


def _gunun(d: List[int], c: List[float], g: int) -> Optional[float]:
    i = bisect_right(d, g) - 1
    return c[i] if i >= 0 and (tr.to_date(g) - tr.to_date(d[i])).days <= 7 else None


def degerle(sym: str, xs: Iterable[Islem]) -> List[Deger]:
    """Tutar = adet × bildirimdeki fiyat, dolar. Fiyat o günün borsa fiyatının yarısından az ya da iki katından çoksa tutar yazılmaz (yazım yanlışı).
    Yabancı şirketin yöneticisi asıl borsadaki payını, bazen kendi parasıyla bildirir: fiyat önce ABD'deki, sonra asıl borsadaki fiyatla, iki parada da denenir."""
    xs = list(xs)
    r = inst.get(sym)
    if not xs or not r:
        return []
    bas = geri(10, min(x.d for x in xs))
    S = [_seri(x, bas) for x in (r, wfin.home(r) if r["kind"] == "US" else None, *(wfin.copies(r) if r["kind"] == "INT" else ())) if x]
    d, c = S[0][:2]
    out = []
    for x in xs:
        kap, t = _gunun(d, c, x.d), None
        if x.p:
            ref = [(k, fx) for dd, cc, bol, fx in S for k in [_gunun(dd, cc, x.d)] if k and fx for k in [k * _carp(bol, x.d)]]
            fx = next((1.0 for k, f in ref if 0.5 < x.p / (k * f) < 2), None) or next((f for k, f in ref if f != 1 and 0.5 < x.p / k < 2), None)
            t = abs(x.q) * x.p * fx if fx else abs(x.q) * x.p if not ref else None
        out.append(Deger(x, t, (c[-1] / kap - 1) * 100 if kap and c else None, kap))
    return out


def _carp(bol: List[tuple], g: int) -> float:
    """O günden sonraki bölünmelerin çarpımı: düzeltilmiş kapanışı o günün ham fiyatına çevirir"""
    k = 1.0
    for d, v in bol:
        k *= v if d > g else 1
    return k


class Say(NamedTuple):
    alan: int                        # alan kişi
    al: float                        # tutar
    satan: int
    sat: float
    plan: float                      # satışın önceden planlanmış bölümü, tutar


def say(xs: Iterable[Deger], a: int, z: int = 99999999, yon: bool = True) -> Say:
    """[a, z] günleri arasında borsada alıp satanlar. yon: yöneticiler ve kurul üyeleri; False: yalnız büyük ortaklar."""
    q = [v for v in xs if a <= v.x.d <= z and v.x.yon == yon and v.x.k in ("P", "S")]
    al, sat = [v for v in q if v.x.k == "P"], [v for v in q if v.x.k == "S"]
    return Say(len({v.x.kc for v in al}), sum(v.t or 0 for v in al), len({v.x.kc for v in sat}), sum(v.t or 0 for v in sat), sum(v.t or 0 for v in sat if v.x.plan))


# --- bütün piyasa: üç aylık toplu dosya ----------------------------------------------------------------------------------
ANAHTAR = "sahip:345"
_bellek: Tuple[float, dict] = (0.0, {})


def _indir() -> dict:
    d, a = secform.son("345")
    x = cache.read(ANAHTAR)
    if x and x[0].get("q") == d:                           # yeni dönem daha çıkmamış
        return x[0]
    with zipfile.ZipFile(io.BytesIO(sec.al(a, "zip", timeout=180).body)) as z:
        xs = secform.uc_aylik(z)
    if len(xs) < 1000:
        raise FetchError(errors.CONTRACT, f"dosyada yalnız {len(xs)} işlem")
    return {"q": d, "x": xs}


def toplu(wait: float = 20.0) -> Tuple[dict, Any]:
    """({q: "2026q3", x: satırlar}, künye). On günde bir yeni dönem çıktı mı diye bakılır; dosya 9 MB'tır ve dönem başına bir kez iner."""
    global _bellek
    t = mdb.val("SELECT fetched FROM kv WHERE k=?", ANAHTAR, default=0)
    if t and t == _bellek[0] and time.time() - t < 10 * 86400:
        return _bellek[1], {"source": "SEC", "status": "", "fetched": t, "as_of": "", "note": ""}
    v, m = cache.get(ANAHTAR, 10 * 86400, _indir, src="SEC", as_of=lambda v: v["q"], wait=wait)
    _bellek = (mdb.val("SELECT fetched FROM kv WHERE k=?", ANAHTAR, default=0), v)
    return v, m


def toplu_var() -> Optional[dict]:
    """Depoda varsa toplu dosya; ağa gitmez."""
    t = mdb.val("SELECT fetched FROM kv WHERE k=?", ANAHTAR, default=0)
    if not t:
        return None
    if t != _bellek[0]:
        x = cache.read(ANAHTAR)
        globals()["_bellek"] = (t, x[0]) if x else (0.0, {})
    return _bellek[1] or None


def donem(q: str) -> Tuple[int, int]:
    """2026q3 → (20260701, 20260930)"""
    y, c = int(q[:4]), int(q[5])
    return y * 10000 + (3 * c - 2) * 100 + 1, y * 10000 + 3 * c * 100 + (31 if c in (1, 4) else 30)


_kod: Dict[int, str] = {}


def kod(cik: int, yazan: str) -> str:
    """Şirketin bizdeki kodu; dizinde yoksa boş. Bildirimdeki kod elle yazılır, eski ya da yanlış olabilir: önce numaraya bakılır."""
    if not _kod:
        for k, n in edgar.numaralar().items():
            if n not in _kod or len(k) < len(_kod[n]):
                _kod[n] = k
    for k in (yazan.replace("-", ".").replace("/", "."), _kod.get(cik, "").replace("-", ".")):
        if k and inst.get("US:" + k):
            return k
    return ""


class Kume(NamedTuple):
    kod: str                         # bizdeki kod; yoksa boş
    ad: str
    cik: int
    kisi: int                        # alan yönetici
    tutar: float
    gun: int                         # ayrı gün sayısı
    ilk: int
    son: int
    fiyat: float                     # ağırlıklı ortalama
    sat: float                       # aynı dönemde yöneticilerin satışı
    kim: List[Tuple[str, str, float]]        # (ad, görev, tutar), büyükten küçüğe
    ay: float                        # aynı fiyattan yapılanların payı


def tekil(xs: List[list]) -> List[list]:
    """Aynı alışı fon, fonun yöneticisi ve ana şirketi ayrı ayrı bildirir. Şirket, gün, adet ve tutarı aynı olanlardan toplamı en büyük kişininki kalır; ikisi de gerçek kişi olan yöneticilere dokunulmaz."""
    top: Counter = Counter()
    for x in xs:
        top[x[1], x[5]] += x[10]
    gor: Dict[tuple, list] = {}
    out: List[list] = []
    for x in sorted(xs, key=lambda x: (not x[7] & (YONETICI | KURUL), -top[x[1], x[5]])):
        k = (x[1], x[3], x[4], round(x[9]), round(x[10]))
        y = gor.setdefault(k, x)
        if y is x or x[7] & (YONETICI | KURUL) and y[7] & (YONETICI | KURUL) and not _KURUM.search(x[6]) and not _KURUM.search(y[6]):
            out.append(x)
    return out


def gruplar(xs: List[list], en_az: int = 3, tutar: float = 25000) -> Tuple[List[Kume], int]:
    """(birden çok yöneticinin borsadan aldığı şirketler, elenen şirket sayısı).
    Yalnız yönetici ve kurul üyesi, kişi başına en az 25 bin dolar. Toplu alım elenir: işlemlerin %60'ı tek fiyattansa (halka arz) ya da aynı gün kuruşu kuruşuna aynı fiyattan en az üç kişi
    almışsa (temettüyle alım, çalışan planı) kimse borsaya gidip karar vermemiştir. Fiyatı hissenin borsa fiyatıyla tutmayan (yerel para) da elenir."""
    A: Dict[int, Dict[int, List[list]]] = {}
    sat: Counter = Counter()
    for x in tekil(xs):
        if not x[7] & (YONETICI | KURUL):
            continue
        if x[4] == "S":
            sat[x[1]] += x[10]
        elif not x[7] & ORTAK10:
            A.setdefault(x[1], {}).setdefault(x[5], []).append(x)
    out, elenen = [], 0
    for cik, kisi in A.items():
        kisi = {k: v for k, v in kisi.items() if sum(x[10] for x in v) >= tutar}
        if len(kisi) < en_az:
            continue
        ys = [x for v in kisi.values() for x in v]
        tek = Counter(round(x[10] / x[9], 2) for x in ys).most_common(1)[0][1] / len(ys)
        ayni = Counter((x[3], round(x[11], 2)) for x in ys)
        ay = max(tek, sum(n for n in ayni.values() if n >= 3) / len(ys))
        t, q, k = sum(x[10] for x in ys), sum(x[9] for x in ys), kod(cik, ys[0][0])
        if ay >= 0.6 or not tutar_saglam(k, min(x[3] for x in ys), max(x[3] for x in ys), t / q):
            elenen += 1
            continue
        kim = sorted(((ad(v[0][6]), gorev(v[0][7], v[0][8]), sum(x[10] for x in v)) for v in kisi.values()), key=lambda w: -w[2])
        out.append(Kume(k, ys[0][2], cik, len(kisi), t, len({x[3] for x in ys}), min(x[3] for x in ys), max(x[3] for x in ys), t / q, sat[cik], kim, ay))
    out.sort(key=lambda k: (-k.kisi, -k.tutar))
    return out, elenen


def _ara(k: str, a: int, z: int) -> Tuple[Optional[float], Optional[float]]:
    """([a, z] günlerinin ortalama kapanışı, son kapanış); bir yıllık kapanış serisinden"""
    d, c = yurtdisi.closes("US:" + k) if k else ([], [])
    i, j = bisect_right(d, a - 1), bisect_right(d, z)
    q = c[i:j] or (c[i - 1:i] if i and (tr.to_date(a) - tr.to_date(d[i - 1])).days <= 7 else [])
    return (sum(q) / len(q) if q else None), (c[-1] if c else None)


def tutar_saglam(k: str, a: int, z: int, p: float) -> bool:
    """Bildirimdeki ortalama fiyat o günlerin borsa fiyatına uyuyor mu; serisi olmayan hissede sorulmaz"""
    o, _ = _ara(k, a, z)
    return not o or 0.5 < p / o < 2


def sonra(k: str, a: int, z: int) -> Optional[float]:
    """Alış günlerinin ortalama kapanışından son kapanışa getiri, %"""
    o, s = _ara(k, a, z)
    return (s / o - 1) * 100 if o and s else None


def buyukler(xs: List[list], k: str, ortak: bool = False, tutar: float = 1e6) -> List[list]:
    """Kişi ve şirket başına toplanmış büyük alışlar (P) ya da satışlar (S), büyükten küçüğe: [kod, şirket, cik, kişi, görev, tutar, adet, ilk gün, son gün, planlı payı, bildirim].
    ortak: yönetici olmayan %10 ortakları ve şirket adına oturan üyeler (fon, ana şirket). Yalnız borsada işlem gören ve fiyatı tutan."""
    g: Dict[tuple, list] = {}
    xs = tekil(xs)
    arz = {q for q, n in Counter((x[1], x[3], round(x[11], 2)) for x in xs if x[4] == "P" and x[11] == x[12]).items() if n >= 3}          # aynı gün aynı fiyattan en az üç kişi: halka arz
    for x in xs:
        if x[4] != k or k == "P" and (x[1], x[3], round(x[11], 2)) in arz or bool(x[7] & (YONETICI | KURUL) and not _KURUM.search(x[6])) == ortak:
            continue
        t = g.setdefault((x[1], x[5]), [x[0], x[2], x[1], x[6], x[7], x[8], 0.0, 0.0, x[3], x[3], 0.0, x[14]])
        t[6] += x[10]
        t[7] += x[9]
        t[8], t[9] = min(t[8], x[3]), max(t[9], x[3])
        t[10] += x[10] if x[13] else 0
    out = [[kod(t[2], t[0]), t[1], t[2], ad(t[3]), gorev(t[4], t[5]), t[6], t[7], t[8], t[9], t[10] / t[6] * 100, t[11]] for t in g.values() if t[6] >= tutar]
    kap = {c: x.get("mcap") for c, x in yurtdisi.snap("US")[1].items()}
    return sorted((t for t in out if t[0] and tutar_saglam(t[0], t[7], t[8], t[5] / t[6]) and t[5] < 0.5 * (kap.get(t[0]) or 1e18)), key=lambda t: -t[5])


_kume: Tuple[str, Any] = ("", None)


def kumeler(v: dict) -> Tuple[List[Kume], int]:
    """gruplar(), dönem başına bir kez hesaplanmış"""
    global _kume
    if _kume[0] != v["q"]:
        _kume = (v["q"], gruplar(v["x"]))
    return _kume[1]


def yer(cik: int) -> Optional[Tuple[int, int, str]]:
    """Şirket son toplu dosyada kümeler arasında mı: (sırası, küme sayısı, dönem)"""
    v = toplu_var()
    if not v:
        return None
    ks = kumeler(v)[0]
    i = next((i for i, k in enumerate(ks) if k.cik == cik), None)
    return None if i is None else (i + 1, len(ks), v["q"])


def ceyrekte(cik: int) -> Optional[Tuple[Say, str]]:
    """(son toplu dosyadaki alış ve satışların özeti, dönem): tek tek bildirimleri daha okunmamış şirkette. Yalnız yöneticiler."""
    v = toplu_var()
    if not v:
        return None
    xs = [x for x in _sirkette(v).get(cik, ()) if x[7] & (YONETICI | KURUL)]
    al, sat = [x for x in xs if x[4] == "P"], [x for x in xs if x[4] == "S"]
    return Say(len({x[5] for x in al}), sum(x[10] for x in al), len({x[5] for x in sat}), sum(x[10] for x in sat), sum(x[10] for x in sat if x[13])), v["q"]


_dizin: Tuple[str, Dict[int, list]] = ("", {})


def _sirkette(v: dict) -> Dict[int, list]:
    global _dizin
    if _dizin[0] != v["q"]:
        g: Dict[int, list] = {}
        for x in tekil(v["x"]):
            g.setdefault(x[1], []).append(x)
        _dizin = (v["q"], g)
    return _dizin[1]


def job_yonetici(ctx) -> str:
    """Yeni dönemin toplu dosyası çıktı mı? Dosya üç ayda bir gelir; aradaki turlarda yalnız kurumun sayfasına bakılır."""
    if "US" not in yurtdisi.followed():
        return "ABD izlenmiyor"
    v, _ = toplu(120)
    return v["q"]


# --- cümleler ------------------------------------------------------------------------------------------------------------
def once(gun: int) -> int:
    return tr.ymd(cal.date() - dt.timedelta(days=gun))


def dolar(v: Optional[float], birim: str = "$") -> str:
    """Tutar: 5,1 mn $"""
    return f"{tr.big(v or 0)} {birim}"


def ceyrek(q: str) -> str:
    """2026q3 → Temmuz–Eylül 2026"""
    y = q[:4]
    return {"1": f"Ocak–Mart {y}", "2": f"Nisan–Haziran {y}", "3": f"Temmuz–Eylül {y}", "4": f"Ekim–Aralık {y}"}[q[5]]


def cumle(V: Sequence[Deger], gun: int, sira: Optional[Tuple[int, int, str]] = None, birim: str = "$") -> Tuple[List[str], str]:
    """(cümleler, ton). Yalnız yönetici ve kurul üyelerinin borsadaki alış ve satışı; planlı satış ayrıca söylenir.
    İyi: en az iki yönetici almış ve satan yok, ya da alış satıştan çok. Satış tek başına kötü sayılmaz: vergi, ev, çeşitlendirme gibi nedenleri vardır."""
    s, y, para = say(V, once(gun)), say(V, once(365)), lambda v: dolar(v, birim)
    b = {90: "Son 3 ayda", 180: "Son 6 ayda"}.get(gun, "Son bir yılda")
    if s.alan and not s.satan:
        out = [f"{b} {s.alan} yönetici borsadan kendi parasıyla {para(s.al)} değerinde hisse aldı; satan yok." if s.al else f"{b} {s.alan} yönetici borsadan kendi parasıyla hisse aldı; satan yok."]
    elif s.alan:
        out = [f"{b} {s.alan} yönetici {para(s.al)} değerinde hisse aldı, {s.satan} yönetici {para(s.sat)} değerinde sattı."]
    elif s.satan:
        out = [f"{b} hisse alan yönetici yok; {s.satan} yönetici {para(s.sat)} değerinde sattı." if s.sat else f"{b} hisse alan yönetici yok; {s.satan} yönetici sattı, tutarı bildirimden hesaplanamıyor."]
    else:
        out = [f"{b} borsadan alan ya da satan yönetici yok."]
    if s.sat and s.plan >= 0.1 * s.sat:
        k = s.plan / s.sat * 100
        out.append("Satışların tamamı aylar önce verilmiş otomatik talimatla yapıldı; bugünkü görüşlerini göstermez." if k > 99.5 else f"Satışların %{tr.fmt(k, 0)} kadarı aylar önce verilmiş otomatik talimatla yapıldı; o bölüm bugünkü görüşlerini göstermez.")
    if gun < 365:
        if y.alan > s.alan or y.satan > s.satan or y.al > s.al * 1.05:
            out.append(f"Son bir yılda {y.alan} yönetici {para(y.al)} aldı, {y.satan} yönetici {para(y.sat)} sattı." if y.alan and y.satan else f"Son bir yılda {y.alan} yönetici {para(y.al)} aldı, satan olmadı." if y.alan else f"Son bir yılda da alan yok, {y.satan} yönetici {para(y.sat)} sattı.")
    if sira:
        out.append(f"{ceyrek(sira[2])} döneminde ABD'de en az üç yöneticisi birden hisse alan {sira[1]} şirketten biriydi.")
    return out, "good" if s.alan >= 2 and not s.satan or s.al > s.sat > 0 else "yok" if not s.alan and not s.satan else "mid"

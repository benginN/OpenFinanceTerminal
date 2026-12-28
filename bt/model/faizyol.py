"""Faiz yolu: piyasa ve anketler, merkez bankasından hangi toplantıda ne bekliyor. WIRP ekranı ve ana ekrandaki tek cümle (cumle) buradan okur.

Her ülkede bir ya da birkaç yol vardır; ekran hangisini kullandığını yazar:
  vadeli  ABD: Fed fonları vadelilerinin (CNBC) ay ortalamaları toplantılara ayrılır. Kaynak kapalıysa bu yol yoktur, ötekiler kalır.
  takas   İngiltere: merkez bankasının yayımladığı gecelik faiz takası (OIS) eğrisi, aynı ayrıştırma.
  anket   ABD: New York Fed, avro: Avrupa Merkez Bankası, Türkiye: TCMB anketi. Toplantı toplantı orta yanıt.
  egri    ABD Hazinesi, avro bölgesi ve TL devlet tahvili eğrisi: yaklaşık düzey; toplantıya ayrılmaz, olasılık verilmez.

Vadelinin ay ortalaması nasıl toplantıya ayrılır (ayristir): yeni faiz toplantının ertesi günü başlar. Toplantının ertesindeki ayda yeni bir karar yoksa o ayın
ortalaması yeni faizdir; varsa toplantı ayı gün sayısıyla bölünür: yeni = (ortalama × gün − eski × toplantıya kadarki gün) ÷ kalan gün.
Olasılık = beklenen değişim ÷ 0,25 puan. Bu, bankanın 0,25 puanlık adımlarla gittiği varsayımıdır; ekranda yazar.
"""
from __future__ import annotations

import bisect
import datetime as dt
import math
import time
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, cal, health, paths, req, tr
from ..core.db import mdb
from ..core.errors import CONTRACT, NOTFOUND, FetchError, Slow
from ..sources import cnbc
from ..sources import merkez as K
from . import makro as M
from . import stats
from . import ulke as UL

ADIM = 25.0                 # bp; olasılık bu adıma göre yazılır
YIL = 365
Dilim = Tuple[int, int, float]          # (ilk gün, son gün, o günlerin beklenen ortalama faizi)


class Banka(NamedTuple):
    kod: str                # config/toplanti.csv
    ulke: str               # IMF kodu; avro bölgesi EURO
    yer: str
    ad: str
    nin: str                # cümlede: Fed'in
    faiz: str               # ekranda izlenen faizin adı


BANKA: Dict[str, Banka] = {b.ulke: b for b in (
    Banka("FED", "USA", "ABD", "Fed", "Fed'in", "Fed'in gecelik faizi (EFFR)"),
    Banka("ECB", "EURO", "Avro bölgesi", "Avrupa Merkez Bankası", "Avrupa Merkez Bankası'nın", "ECB mevduat faizi"),
    Banka("BOE", "GBR", "İngiltere", "İngiltere Merkez Bankası", "İngiltere Merkez Bankası'nın", "Bank Rate (İngiltere'nin politika faizi)"),
    Banka("TCMB", "TUR", "Türkiye", "TCMB", "TCMB'nin", "TCMB politika faizi (bir hafta vadeli repo)"),
)}


# --- toplantı günleri ----------------------------------------------------------------------------------------------------
class Toplanti(NamedTuple):
    d: int
    tur: str                # karar | ara (faiz kararı yok) | taslak (gün geçici)
    url: str


@lru_cache(maxsize=1)
def _takvim() -> Dict[str, List[Toplanti]]:
    out: Dict[str, List[Toplanti]] = {}
    for s in (paths.CONFIG / "toplanti.csv").read_text(encoding="utf-8").splitlines():
        if s.strip() and not s.startswith("#"):
            b, d, t, u = s.split(";", 3)
            out.setdefault(b, []).append(Toplanti(int(d), t, u))
    for x in out.values():
        x.sort()
    return out


def toplantilar(kod: str, bas: int = 0, bit: int = 99999999, ara: bool = False) -> List[Toplanti]:
    """Bankanın bas–bit günleri arasındaki (ikisi dahil) karar toplantıları; ara=True faiz kararı olmayanları da verir."""
    return [x for x in _takvim().get(kod, []) if bas <= x.d <= bit and (ara or x.tur != "ara")]


# --- ayrıştırma ----------------------------------------------------------------------------------------------------------
_g = tr.to_date


def ileri(d: int, n: int) -> int:
    return tr.ymd(_g(d) + dt.timedelta(days=n))


def ay_dilimi(ym: int, v: float) -> Dilim:
    son = (dt.date(ym // 100 + ym % 100 // 12, ym % 100 % 12 + 1, 1) - dt.timedelta(days=1)).day
    return ym * 100 + 1, ym * 100 + son, v


def ayristir(bas: float, dilim: Iterable[Dilim], gunler: Sequence[int]) -> List[dict]:
    """Dönem ortalamalarından toplantı toplantı beklenen faiz.

    bas: bugünkü gecelik faiz. dilim: art arda dönemler (vadelide takvim ayları) ve ortalamaları. gunler: karar günleri, eskiden yeniye.
    Dönen her adım: d toplantı günü, once/sonra beklenen faiz, bp değişim, ve hesabı göstermek için: nasil ("sonraki": ertesi dönemin ortalaması,
    "bol": toplantı döneminin bölünmesi, "yakin": kalan gün çok az, ertesi dönemin ortalaması yaklaşık alındı), a, z, ort (kullanılan dönem), n gün, g toplantıya kadarki gün.
    """
    ds = sorted(dilim)
    out: List[dict] = []
    r = bas
    for i, d in enumerate(gunler):
        ilk = ileri(d, 1)                                   # yeni faizin ilk günü
        j = next((k for k, (a, z, _) in enumerate(ds) if a <= ilk <= z), None)
        if j is None:
            break
        a, z, v = ds[j]
        obur = ileri(gunler[i + 1], 1) if i + 1 < len(gunler) else 99999999
        n, g = (_g(z) - _g(a)).days + 1, (_g(d) - _g(a)).days + 1
        s = ds[j + 1] if j + 1 < len(ds) and _g(ds[j + 1][0]) == _g(z) + dt.timedelta(days=1) else None
        if g <= 0 and obur > z:                             # dönemin tamamı toplantıdan sonra
            nasil, yeni = "sonraki", v
        elif s and obur > s[1]:
            nasil, yeni, (a, z, v), g, n = "sonraki", s[2], s, 0, (_g(s[1]) - _g(s[0])).days + 1
        elif n - g < 5 and s:
            nasil, yeni, (a, z, v), g, n = "yakin", s[2], s, 0, (_g(s[1]) - _g(s[0])).days + 1
        elif n - g < 5:
            break
        else:
            nasil, yeni = "bol", (v * n - r * max(g, 0)) / (n - max(g, 0))
        out.append({"d": d, "once": r, "sonra": yeni, "bp": (yeni - r) * 100, "nasil": nasil, "a": a, "z": z, "ort": v, "n": n, "g": max(g, 0)})
        r = yeni
    return out


def olasilik(bp: float, adim: float = ADIM) -> Tuple[int, float]:
    """Beklenen değişim → (kesin sayılan adım, bir adım daha atılma ihtimali %). 21,5 bp → (0, 86); 31 bp → (1, 24); −5,5 bp → (0, 22)."""
    k = int(abs(bp) / adim + 1e-9)
    return k, max(0.0, (abs(bp) / adim - k) * 100)


def dagilim(adimlar: Sequence[dict], adim: float = ADIM) -> List[Dict[int, float]]:
    """Her toplantıdan sonra, bugünden kaç adım uzakta olunacağının dağılımı: [{adım: %}]. Her toplantının sonucu ötekilerden bağımsız sayılır."""
    out: List[Dict[int, float]] = []
    p: Dict[int, float] = {0: 100.0}
    for x in adimlar:
        k, q = olasilik(x["bp"], adim)
        y = 1 if x["bp"] >= 0 else -1
        yeni: Dict[int, float] = {}
        for s, w in p.items():
            for kac, pay in ((k, 100 - q), (k + 1, q)):
                if pay > 1e-9:
                    yeni[s + y * kac] = yeni.get(s + y * kac, 0) + w * pay / 100
        p = yeni
        out.append(dict(sorted(p.items())))
    return out


def duzey(bas: float, adimlar: Sequence[dict], d: int) -> float:
    """d gününde beklenen faiz"""
    return next((x["sonra"] for x in reversed(adimlar) if x["d"] < d), bas)


def basamak(d0: int, bas: float, adimlar: Sequence[dict], son: int) -> Tuple[List[int], List[float]]:
    """Grafikteki basamaklı çizgi: bugünden son gününe"""
    d, v = [d0], [bas]
    for x in adimlar:
        if d0 < ileri(x["d"], 1) <= son:
            d.append(ileri(x["d"], 1))
            v.append(x["sonra"])
    if son > d[-1]:
        d.append(son)
        v.append(v[-1])
    return d, v


def _svensson(p: Sequence[float], t: float) -> float:
    """t yıl sonrasının anlık faizi, % (Svensson eğrisi)"""
    b0, b1, b2, b3, t1, t2 = p
    return b0 + b1 * math.exp(-t / t1) + b2 * t / t1 * math.exp(-t / t1) + b3 * t / t2 * math.exp(-t / t2)


# --- saklanan veriler ----------------------------------------------------------------------------------------------------
SAAT, GUN = 3600, 86400
SOZLESME = "FGHJKMNQUVXZ"                # vadeli sözleşmenin ay harfleri


def _al(k: str, ttl: float, f: Callable[[], Any], src: str, wait: float) -> Any:
    """Saklanan değer; yoksa en çok wait sn beklenir, gelmezse None ve iş arkada sürer. Neden gelmediği eksik listesinden okunur (sorunlar)."""
    yazi, b = mdb.val("SELECT fetched FROM kv WHERE k=?", "faizyol:" + k), _bellek.get(k)
    if b and b[0] == str(mdb.path) and b[1] == yazi and time.time() - b[1] < ttl:          # değişmediyse yeniden çözülmez; geçmişi çizen döngü aynı diziyi yüzlerce kez ister
        return b[2]
    try:
        v, m = cache.get("faizyol:" + k, ttl, f, src=src, wait=wait)
    except FetchError as e:
        if wait and not isinstance(e, Slow):
            _sorun[k] = e.message()
        return None
    _sorun.pop(k, None)
    _bellek[k] = (str(mdb.path), m["fetched"], v)
    if m.get("note"):
        _sorun[k] = m["note"]
    return v


_sorun: Dict[str, str] = {}
_bellek: Dict[str, Tuple[str, float, Any]] = {}          # çözülmüş diziler: (depo, yazıldığı an, değer); değerler paylaşılır, değiştirilmez
_ANK = "anket:"
_ULKE_VERI = {"USA": ("effr", "ffson", "ff", "hazine", _ANK + "FED"), "EURO": ("avroegri", "estr", _ANK + "ECB"), "GBR": ("sterlin", "sterlinarsiv", "bankrate", _ANK + "BOE")}


def sorunlar(ulke: str) -> List[str]:
    """O ülkenin verisinde alınamayanlar, okunur cümleyle. Kullanıcının kapattığı kaynak sorun sayılmaz: yerine öteki yol gösterilir."""
    kapali = {k for k, s in (("ffson", "cnbc.quote"), ("ff", "cnbc.chart")) if health.closed(s)}
    return sorted({_sorun[k] for k in _ULKE_VERI.get(ulke, ()) if k in _sorun and k not in kapali})


def iniyor(ulke: str) -> bool:
    """O ülkenin henüz hiç gelmemiş bir verisi şu an arkada iniyor mu?"""
    return any(req.busy("kv:faizyol:" + k) and cache.read("faizyol:" + k) is None for k in _ULKE_VERI.get(ulke, ()))


def _ekle(k: str, yeni: Iterable[Sequence], tut: int) -> List[list]:
    """Günlü satırları depodakilerin üstüne yazar; geçmiş birikir, her gün yalnız son günler istenir."""
    e = cache.read("faizyol:" + k)
    s = {x[0]: x for x in (e[0] if e else [])}
    s.update({x[0]: list(x) for x in yeni})
    return [s[d] for d in sorted(s)][-tut:]


def _son_gun(k: str, bas: int, geri: int = 15) -> int:
    e = cache.read("faizyol:" + k)
    return ileri(e[0][-1][0], -geri) if e and e[0] else bas


def effr(wait: float = 8.0) -> List[list]:
    """Fed'in gecelik faizi, 2023'ten beri: [[gün, faiz, hedefin altı, üstü]]"""
    f = lambda: _ekle("effr", ([x["d"], x["v"], x["alt"], x["ust"]] for x in K.nyfed_faiz(_son_gun("effr", 20230101), cal.today())), 2500)
    return _al("effr", 6 * SAAT, f, "New York Fed", wait) or []


def _ff_kodlari() -> List[Tuple[int, str]]:
    a = cal.today() // 100
    return [(ym, f"FF{SOZLESME[ym % 100 - 1]}{ym // 100 % 100:02d}") for ym in (M.ay_ekle(a, i) for i in range(15))]


def vadeli_gecmis(wait: float = 8.0) -> Dict[str, List[list]]:
    """Fed fonları vadelilerinin günlük kapanışları, faiz olarak: {"202701": [[gün, 100 − fiyat]]}. Süresi dolan sözleşme silinmez: bir yıl sonraki sınama onunla yapılır."""
    def f() -> dict:
        e = cache.read("faizyol:ff")
        out = dict(e[0]) if e else {}

        def al(x: Tuple[int, str]) -> Tuple[int, List[list]]:
            try:
                return x[0], [[b["d"], round(100 - b["c"], 4)] for b in cnbc.chart(x[1], "3M")]
            except FetchError as h:
                if h.kind == NOTFOUND:
                    return x[0], []
                raise
        for ym, xs in req.each(al, _ff_kodlari(), 3):
            if xs:
                s = {d: v for d, v in out.get(str(ym), [])}
                s.update(dict(xs))
                out[str(ym)] = [[d, s[d]] for d in sorted(s)][-800:]
        if not out:
            raise FetchError(CONTRACT, "vadeli geçmişi boş")
        return out
    return _al("ff", 20 * SAAT, f, "CNBC", wait) or {}


def vadeli_son(wait: float = 8.0) -> Optional[dict]:
    """Son fiyatlar: {"d": gün, "v": {"202701": 100 − fiyat}}"""
    def f() -> dict:
        q = [x for x in cnbc.quotes([f"@FF.{i}" for i in range(1, 16)]) if x.get("expiry") and 80 < x["px"] < 101]
        v = {str(tr.ymd(x["expiry"]) // 100): round(100 - x["px"], 4) for x in q}
        d = max((x["settle_d"] or x["ld"] or 0 for x in q), default=0)
        if len(v) < 3 or not d:
            raise FetchError(CONTRACT, "Fed fonları vadelileri tanınmadı")
        return {"d": d, "v": v}
    return _al("ffson", 900, f, "CNBC", wait)


def hazine(wait: float = 8.0) -> List[list]:
    """ABD Hazinesi eğrisinin kısa ucu, iki yıl: [[gün, {"1": %, "12": %}]]"""
    def f() -> List[list]:
        y = cal.today() // 10000
        e = cache.read("faizyol:hazine")
        yil = [y] if e and e[0] and e[0][-1][0] > y * 10000 else [y - 1, y]
        out: List[list] = []
        for z in yil:
            try:
                out += [[x["d"], {str(k): v for k, v in x["v"].items()}] for x in K.hazine(z)]
            except FetchError:
                if z != y or not out and cal.today() % 10000 > 110:          # yılın ilk günlerinde dosya boştur
                    raise
        return _ekle("hazine", out, 520)
    return _al("hazine", 6 * SAAT, f, "ABD Hazinesi", wait) or []


def avro_egri(wait: float = 8.0) -> List[list]:
    """Avro bölgesi AAA devlet tahvili eğrisi, iki yıl: [[gün, [β0, β1, β2, β3, τ1, τ2]]]"""
    f = lambda: _ekle("avroegri", ([x["d"], [round(y, 6) for y in x["p"]]] for x in K.ecb_egri(_son_gun("avroegri", ileri(cal.today(), -760)))), 520)
    return _al("avroegri", 6 * SAAT, f, "Avrupa Merkez Bankası", wait) or []


def estr(wait: float = 8.0) -> List[list]:
    return _al("estr", 6 * SAAT, lambda: [list(x) for x in K.ecb_estr(20)], "Avrupa Merkez Bankası", wait) or []


def sterlin_egri(wait: float = 8.0) -> List[list]:
    """Sterlin gecelik faiz takası eğrisi: [[gün, [1…36 aya kadar ortalama faiz]]]. Banka yalnız içinde bulunulan ayı günlük verir; günler burada birikir, öncesi ay sonlarıdır."""
    f = lambda: _ekle("sterlin", ([x["d"], x["s"][:36]] for x in K.boe_egri()), 1200)
    return _al("sterlin", 8 * SAAT, f, "İngiltere Merkez Bankası", wait) or []


def sterlin_arsiv(wait: float = 8.0) -> List[list]:
    """Aynı eğrinin 2009'dan beri ay sonları."""
    return _al("sterlinarsiv", 30 * GUN, lambda: [[x["d"], x["s"][:36]] for x in K.boe_arsiv()], "İngiltere Merkez Bankası", wait) or []


def bank_rate(wait: float = 8.0) -> Optional[dict]:
    """İngiltere'nin bugünkü politika faizi, bankanın sayfasından: {"d": bakılan gün, "v": %}"""
    return _al("bankrate", 6 * SAAT, lambda: {"d": cal.today(), **K.boe_faiz()}, "İngiltere Merkez Bankası", wait)


# --- anketler ------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _anket_arsivi() -> Dict[str, Dict[int, dict]]:
    """config/faizanket.csv: geçmiş anketlerin orta yanıtları (New York Fed 2023'ten, ECB 2021'den beri). Yenileri ağdan eklenir."""
    out: Dict[str, Dict[int, dict]] = {}
    try:
        t = (paths.CONFIG / "faizanket.csv").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    for s in t.splitlines():
        if s.strip() and not s.startswith("#"):
            b, ay, d, hedefler = s.split(";", 3)
            yol = [[int(h), *(float(x) for x in v.split("/"))] for h, v in (q.split(":") for q in hedefler.split(" "))]
            out.setdefault(b, {})[int(ay)] = {"d": int(d), "yol": yol, "dag": {}}
    return out


def anketler(kod: str, wait: float = 8.0) -> Dict[int, dict]:
    """Bankanın anketleri, ayına göre: {202610: {"d": yanıtların son günü, "yol": [[hedef gün, %25, orta, %75]], "dag": …}}"""
    ars = _anket_arsivi().get(kod, {})

    def f() -> dict:
        e = cache.read("faizyol:" + _ANK + kod)
        var = dict(e[0]) if e else {}
        inen = {x.get("u") for x in var.values()}
        eski = set(ars) | {x["d"] for x in ars.values()}
        if kod == "BOE":                                    # sonuçlar kararın ertesi günü yayımlanır; sayfanın adında toplantının ayı yazar
            liste = [(t.d // 100, K.boe_anket_adresi(t.d)) for t in toplantilar(kod, 0, ileri(cal.today(), -1))[:-3:-1]]
        else:
            liste = (K.nyfed_anketler() if kod == "FED" else K.ecb_anketler())[:4]          # FED'de anketin ayı, ECB'de yanıt günü
        for i, (ne, u) in enumerate(liste):
            if u in inen or i and ne in eski:               # en yeni tur arşivde olsa da alınır: toplantı olasılıkları yalnız oradadır
                continue
            try:
                x = {"FED": K.nyfed_anket, "ECB": K.ecb_anket, "BOE": K.boe_anket}[kod](u)
            except FetchError as h:
                if kod == "BOE" and h.kind == NOTFOUND:     # henüz yayımlanmamış
                    continue
                raise
            var[str(x["ay"] if kod == "ECB" else ne)] = {"d": x.get("d") or ne, "yol": x["yol"], "dag": x["dag"], "u": u}
        return var
    yeni = _al(_ANK + kod, 2 * GUN, f, {"FED": "New York Fed", "ECB": "Avrupa Merkez Bankası", "BOE": "İngiltere Merkez Bankası"}[kod], wait) or {}
    return {**ars, **{int(k): v for k, v in yeni.items()}}


# --- bugünkü faiz --------------------------------------------------------------------------------------------------------
Seri = Tuple[List[int], List[float]]


def ulke_of(u: str) -> str:
    """IMF ülke kodu → faiz yolu izlenen yer: avro ülkeleri EURO, izlenmeyenler boş"""
    x = UL.hepsi().get(u)
    return u if u in BANKA else "EURO" if x and "AVRO" in x.grup else ""


def faiz_seri(ulke: str, wait: float = 8.0) -> Seri:
    """İzlenen faizin geçmişi, günlük ya da değişim günleriyle"""
    if ulke == "USA":
        x = effr(wait)
        return ([a[0] for a in x], [a[1] for a in x]) if x else M.veri("FEDFUNDS")
    if ulke == "EURO":
        return M.veri("ECBRATE")
    if ulke == "TUR":
        return M.veri("POLITIKA")
    d, v = UL.faiz_seri(ulke)                               # İngiltere: BIS, ay sonları; son karar bankanın sayfasından
    b = bank_rate(wait)
    if d and b and b["d"] > d[-1]:
        t = [q.d for q in toplantilar("BOE", ileri(d[-1], 1), b["d"])]
        ek = [(t[-1], b["v"])] if t and b["v"] != v[-1] else []
        ek += [(b["d"], b["v"])] if not ek or ek[0][0] < b["d"] else []
        d, v = [*d, *(x for x, _ in ek)], [*v, *(x for _, x in ek)]
    return d, v


AYLIK = ("GBR", "TUR")                   # faiz serisi ay sonlarıyla gelen ülkeler: karar, seriye o ay bitince işlenir


def simdi(ulke: str, wait: float = 8.0) -> Optional[dict]:
    """Bugünkü faiz: {"d", "v", "degisti" bu düzeyi getiren toplantı}; ABD'de hedef aralığı da ("alt", "ust").
    Ay sonu serisi gelen ülkede "bekleyen": son toplantının kararı seriye henüz işlenmediyse o toplantının günü."""
    d, v = faiz_seri(ulke, wait)
    if not d:
        return None
    b, bugun = BANKA[ulke], cal.today()
    x = effr(wait) if ulke == "USA" else []
    if x and x[-1][2] is not None:
        i = next((k for k in range(len(x) - 1, 0, -1) if x[k - 1][3] != x[-1][3]), 0)
        return {"d": d[-1], "v": v[-1], "degisti": _karari(b.kod, x[i][0]), "alt": x[-1][2], "ust": x[-1][3]}
    i = next((k for k in range(len(v) - 1, 0, -1) if v[k - 1] != v[-1]), 0)
    out = {"d": d[-1], "v": v[-1], "degisti": _karari(b.kod, d[i])}
    if ulke in AYLIK:
        ay = [q.d for q in toplantilar(b.kod) if q.d // 100 == d[i] // 100]
        out["degisti"] = ay[-1] if ay else d[i] // 100 * 100
        son = [q.d for q in toplantilar(b.kod, 0, ileri(bugun, -1)) if q.d // 100 > d[-1] // 100]
        if son and not _ayni_kaldi(ulke, son[-1]):
            out["bekleyen"] = son[-1]
    return out


def _karari(kod: str, d: int) -> int:
    """d günü başlayan faizin kararlaştırıldığı toplantı; listede yoksa d'nin kendisi"""
    return max((q.d for q in toplantilar(kod, ileri(d, -9), ileri(d, -1))), default=d)


def _ayni_kaldi(ulke: str, d: int) -> bool:
    """Seriye henüz işlenmemiş kararda faiz aynı mı kaldı? Türkiye'de gecelik TLREF, İngiltere'de bir aylık takas karardan sonra 0,15 puandan az oynadıysa evet."""
    xs = list(zip(*M.veri("TLREF"))) if ulke == "TUR" else [(x[0], x[1][0]) for x in sterlin_egri(0)]
    once, sonra = [v for g, v in xs if ileri(d, -12) <= g < d], [v for g, v in xs if g > d or g == d and ulke == "GBR"]
    a, b = stats.median(once), stats.median(sonra[:5])
    return a is not None and b is not None and abs(b - a) < 0.15


def _deger(d: Sequence[int], v: Sequence[float], g: int) -> Optional[float]:
    """Serinin g günündeki değeri (o gün yoksa ondan önceki son değer)"""
    i = bisect.bisect_right(d, g) - 1
    return v[i] if i >= 0 else None


def _once(xs: Sequence[Sequence], d: int, eski: int = 10) -> Optional[Sequence]:
    """d günündeki ya da ondan önceki son satır; eski günden daha geride kalmışsa None"""
    i = bisect.bisect_right([x[0] for x in xs], d) - 1
    return xs[i] if i >= 0 and (_g(d) - _g(xs[i][0])).days <= eski else None


# --- yollar --------------------------------------------------------------------------------------------------------------
def _yol(k: str, d: int, bas: float, adimlar: List[dict], **kw: Any) -> dict:
    """Ortak biçim. uf: on iki ay sonrası, son: o gün beklenen faiz (yol oraya kadar uzanmıyorsa None)"""
    uf = ileri(d, YIL)
    ulas = kw.pop("ulas", 0) or (adimlar[-1]["z"] if adimlar else d)
    return {"k": k, "d": d, "bas": bas, "adim": adimlar, "uf": uf, "son": duzey(bas, adimlar, uf) if ulas >= uf else None, "ulas": ulas, **kw}


def vadeli_yol(d: int = 0, wait: float = 8.0) -> Optional[dict]:
    """ABD, Fed fonları vadelileri. d: o günün kapanışlarıyla (0: son fiyatlar)."""
    e = effr(wait)
    if not e:
        return None
    ort: Dict[int, float] = {}
    g = d
    if not d:
        q = vadeli_son(wait)
        if q:
            g, ort = q["d"], {int(k): v for k, v in q["v"].items()}
        else:
            g = max((x[-1][0] for x in vadeli_gecmis(wait).values()), default=0)
    if not ort and g:
        for ym, xs in vadeli_gecmis(wait).items():
            s = _once(xs, g, 7)
            if s:
                ort[int(ym)] = s[1]
    s = _once(e, g) if g else None
    if len(ort) < 3 or not s:
        return None
    a = ayristir(s[1], [ay_dilimi(k, v) for k, v in ort.items() if k >= s[0] // 100], [t.d for t in toplantilar("FED", s[0])])
    gecen = [x for x in a if x["d"] < g]                    # karar açıklandı, gecelik faiz ertesi gün değişecek
    return _yol("vadeli", g, gecen[-1]["sonra"] if gecen else s[1], [x for x in a if x["d"] >= g], ort=dict(sorted(ort.items()))) if a else None


def _ay_dugumu(d: int, m: int) -> int:
    """Eğrinin m. ayının son günü. Eğride ay, yılın on ikide biridir (30,4 gün), takvim ayı değil."""
    return ileri(d, round(m * YIL / 12))


def takas_yol(d: int = 0, wait: float = 8.0, eski: int = 20) -> Optional[dict]:
    """İngiltere, gecelik faiz takası eğrisi. Bir aylık ortalama, içinde toplantı yoksa bugünkü gecelik faizdir; politika faizinden farkı bütün vadelerde aynı sayılır."""
    xs = sorted({**{x[0]: x for x in sterlin_arsiv(wait)}, **{x[0]: x for x in sterlin_egri(wait)}}.values())
    fd, fv = faiz_seri("GBR", wait)
    if not xs or not fd:
        return None
    x = _once(xs, d, eski) if d else xs[-1]
    if not x:
        return None
    gun = [t.d for t in toplantilar("BOE")]
    bos = lambda g: not any(g < t < _ay_dugumu(g, 1) for t in gun)          # önündeki bir ayda karar yok; eğri gün sonunundur, o günkü karar içindedir
    temiz = next((y for y in reversed(xs) if y[0] <= x[0] and bos(y[0]) and gun and y[0] >= gun[0]), None)
    if not temiz:
        return None
    bank = lambda g: _deger(fd, fv, g)
    once, sonra = bank(temiz[0]), bank(x[0])
    if once is None or sonra is None:
        return None
    fark = once - temiz[1][0]                               # politika faizi − gecelik faiz
    G = [0.0] + [v * m * YIL / 12 for m, v in enumerate(x[1], 1)]          # bugünden m. ayın sonuna birikmiş faiz, gün × %

    def birikmis(n: int) -> float:                          # n. günün sonuna kadar
        m = min(int(n * 12 / YIL), len(G) - 2)
        return G[m] + (G[m + 1] - G[m]) * (n * 12 / YIL - m)
    uc = [round(m * YIL / 12) for m in range(len(G))]
    dilim = [(ileri(x[0], a + 1), ileri(x[0], z), (birikmis(z) - birikmis(a)) / (z - a) + fark) for a, z in zip(uc, uc[1:])]
    a = ayristir(sonra, dilim, [g for g in gun if g > x[0]])
    return _yol("takas", x[0], sonra, a, fark=fark, temiz=temiz[0], ulas=min(dilim[-1][1], a[-1]["z"] if a else x[0]))


def anket_yol(ulke: str, sira: int = 0, wait: float = 8.0) -> Optional[dict]:
    """ABD ve avro: son (sira=0) ya da ondan önceki anketin toplantı toplantı orta yanıtı. Çeyrek sonu yanıtı, o çeyrekte sonraki son toplantıya yazılır."""
    b = BANKA[ulke]
    xs = anketler(b.kod, wait)
    s = simdi(ulke, wait)
    if len(xs) <= sira or not s:
        return None
    ay = sorted(xs)[-1 - sira]
    x = xs[ay]
    bugun = cal.today()
    bas = (s["alt"] + s["ust"]) / 2 if "alt" in s else s["v"]
    out, r = [], bas
    top = toplantilar(b.kod, bugun)
    for i, t in enumerate(top):
        obur = top[i + 1].d if i + 1 < len(top) else 99999999
        h = next((q for q in x["yol"] if q[0] >= t.d), None)
        if h is None:
            break
        if h[0] >= obur and not (b.kod == "ECB" and h[0] // 100 == t.d // 100):
            continue                                        # bu toplantı ayrıca sorulmamış; sonraki yanıtın içindedir
        out.append({"d": t.d, "once": r, "sonra": h[2], "p25": h[1], "p75": h[3], "bp": (h[2] - r) * 100, "z": h[0], "dag": _anket_dag(x["dag"], h[0], b.kod, bas if not out else None)})
        r = h[2]
    return _yol("anket", x["d"], bas, out, ay=ay, ulas=max((q[0] for q in x["yol"]), default=0)) if out else None


def _anket_dag(dag: Dict[str, List[list]], h: int, kod: str, bas: Optional[float]) -> List[List[float]]:
    """Ankette o toplantı için verilen olasılıklar: [[değişim bp, %]]. ECB doğrudan değişimi, New York Fed faizin aralığını sorar; aralık, ondan önce karar yoksa değişime çevrilir."""
    q = dag.get(str(h)) or []
    if kod == "ECB":
        return [[a, p] for a, p in q if p >= 0.05]
    if kod == "BOE":
        return [[round((a - bas) * 100), p] for a, p in q if p >= 0.05] if bas is not None else []
    return [[round((a + .125 - bas) * 100) if a is not None else round((u - .125 - bas) * 100), p] for a, u, p in q if p >= 0.05] if bas is not None else []


def hazine_yol(d: int = 0, wait: float = 8.0) -> Optional[dict]:
    """ABD Hazinesi eğrisinin kısa ucu. İki vadenin farkı, aradaki dönemin beklenen ortalama faizini verir; bononun gecelik faizden farkı, önünde karar olmayan son günde bir aylık bonoyla ölçülür."""
    xs, e = hazine(wait), effr(wait)
    x = (_once(xs, d) if d else xs[-1]) if xs else None
    if not x or not e:
        return None
    gun = [t.d for t in toplantilar("FED")]
    bos = lambda g: not any(g <= t < ileri(g, 30) for t in gun)
    temiz = next((y for y in reversed(xs) if y[0] <= x[0] and "1" in y[1] and bos(y[0]) and _once(e, y[0])), None)
    s = _once(e, x[0])
    if not temiz or not s:
        return None
    fark = temiz[1]["1"] - _once(e, temiz[0])[1] * 365 / 360          # type: ignore[index]
    v = sorted((float(k), y) for k, y in x[1].items())
    G = [(0.0, 0.0)] + [(m / 12, y * m / 12) for m, y in v]
    orta = [((a + b) / 2, ((q - p) / (b - a) - fark) * 360 / 365) for (a, p), (b, q) in zip(G, G[1:]) if b - a > .1 or a == 0]
    f = stats.curve(orta)
    nokta = [[ileri(x[0], round(k * YIL)), f(k)] for k in (0.25, 0.5, 0.75, 1, 1.5, 2) if k <= orta[-1][0] + .5]
    return {"k": "egri", "d": x[0], "bas": s[1], "nokta": nokta, "uf": ileri(x[0], YIL), "son": f(1.0), "fark": fark, "temiz": temiz[0]}


def avro_yol(d: int = 0, wait: float = 8.0) -> Optional[dict]:
    """Avro bölgesi AAA devlet tahvili eğrisi. Mevduat faizinin gecelik piyasa faizinden (€STR) farkı bütün vadelerde aynı sayılır; üç aydan kısa uçta kâğıt azdır, çizilmez."""
    xs, es = avro_egri(wait), estr(wait)
    x = (_once(xs, d) if d else xs[-1]) if xs else None
    fd, fv = faiz_seri("EURO")
    bas = _deger(fd, fv, x[0]) if x and fd else None
    ort = [_deger(fd, fv, a) - v * 365 / 360 for a, v in es[-10:] if _deger(fd, fv, a) is not None]          # €STR 360 günle verilir
    if not x or bas is None or not ort:
        return None
    fark = stats.median(ort)
    nokta = [[ileri(x[0], round(k * YIL)), _svensson(x[1], k) + fark] for k in (0.25, 0.5, 0.75, 1, 1.5, 2)]
    return {"k": "egri", "d": x[0], "bas": bas, "nokta": nokta, "uf": ileri(x[0], YIL), "son": nokta[3][1], "fark": fark}


def turkiye_yol(geri: int = 0) -> Optional[dict]:
    """TCMB Piyasa Katılımcıları Anketi: sıradaki üç toplantı, sonrası yıl sonu, 12 ve 24 ay. geri=1: bir önceki ayın anketi.
    Anket toplantıdan sonra yayımlansa da yanıtlar önce toplanır; "ilk toplantı", yayın gününden altı gün öncesinden sonraki ilk toplantıdır (Haziran 2025'ten beri on dokuz ankette tuttu)."""
    q = M.aylik("BEKFAIZ12")
    s = simdi("TUR")
    if not q or not s:
        return None
    ay = M.ay_ekle(max(q), -geri)
    yayin = next((x["d"] for x in M.tr_takvim(ay * 100 + 1, ay * 100 + 31, bekle=False)[0] if x.get("seri") == "BEK12"), ay * 100 + 15)
    top = ppk(ileri(yayin, -6))
    ilk = [(g, v) for g, v in zip(top, (M.aylik(k).get(ay) for k in ("BEKFAIZ1", "BEKFAIZ2", "BEKFAIZ3"))) if v is not None]
    bugun = cal.today()
    out, r = [], s["v"]
    for g, v in ilk:
        if g >= bugun:
            out.append({"d": g, "once": r, "sonra": v, "bp": (v - r) * 100, "z": g})
            r = v
    uzak = [[M.ay_sonu(a), v] for a, v in M.anket_yolu(ay, (("BEKFAIZYS", "ys"), ("BEKFAIZ12", "12"), ("BEKFAIZGY", "gy"), ("BEKFAIZ24", "24"))) if M.ay_sonu(a) > max(bugun, ilk[-1][0] if ilk else 0)]
    on2 = M.aylik("BEKFAIZ12").get(ay)
    return {"k": "anket", "d": yayin, "ay": ay, "bas": s["v"], "adim": out, "uzak": uzak, "uf": M.ay_sonu(M.ay_ekle(ay, 12)), "son": on2}


def turkiye_egri() -> Optional[dict]:
    """TL devlet tahvillerinin ima ettiği üç aylık faiz, haftalık repo gibi basit faize çevrilmiş (ECFC'deki eğriyle aynı hesap). İçinde risk primi de vardır."""
    d, xs = M.egri_faiz([k / 4 for k in range(1, 9)])
    s = simdi("TUR")
    if not d or not xs or not s:
        return None
    return {"k": "egri", "d": d, "bas": s["v"], "nokta": [[ileri(d, round(t * YIL)), y] for t, y in xs], "uf": ileri(d, YIL), "son": dict(xs).get(1.0)}


def ppk(bas: int, bit: int = 0) -> List[int]:
    """Türkiye'nin faiz kararı günleri: geçmiş toplanti.csv'den, sonrası resmî takvimden"""
    bit = bit or ileri(max(bas, cal.today()), 420)
    return sorted({t.d for t in toplantilar("TCMB", bas, bit)} | {x["d"] for x in M.tr_takvim(max(bas, 20270101), bit, bekle=False)[0] if x.get("seri") == "POLITIKA"})


# --- bir arada -----------------------------------------------------------------------------------------------------------
def tazele(ulke: str, wait: float = 8.0) -> None:
    """Ekranın açılırken gereken verileri aynı anda ister; hiçbiri ötekini bekletmez."""
    f = {"USA": (effr, vadeli_son, vadeli_gecmis, hazine, lambda w: anketler("FED", w)), "EURO": (avro_egri, estr, lambda w: anketler("ECB", w)), "GBR": (sterlin_egri, sterlin_arsiv, bank_rate, lambda w: anketler("BOE", w))}.get(ulke, ())
    req.each(lambda g: g(wait), f, 5)


def isi(ctx=None) -> str:
    """Arka plan işi: bütün ülkelerin verisini günceller; ekran hiç açılmasa da ana ekrandaki cümle güncel kalır. Hiçbiri gelmediyse iş başarısızdır, biri gelmediyse iki saat sonra yeniden denenir."""
    for u in _ULKE_VERI:
        if not (ctx and ctx.stopping):
            tazele(u, 60)
    ek = sorted({s for u in _ULKE_VERI for s in sorunlar(u)})
    n = sum(cache.read("faizyol:" + k) is not None for v in _ULKE_VERI.values() for k in v)
    if ek and not n:
        raise FetchError(CONTRACT, ek[0])
    if ek and ctx:
        ctx.again(2 * SAAT)
    return f"{n} veri dizisi" + (f"; alınamadı: {' · '.join(ek)}"[:300] if ek else "")


def yol(ulke: str, wait: float = 8.0) -> Dict[str, Optional[dict]]:
    """Ekranın ve cümlenin ortak verisi: ana (toplantı toplantı), hafta ve ay (aynı yolun bir hafta, bir ay önceki hâli), anket, egri, simdi."""
    out: Dict[str, Optional[dict]] = dict.fromkeys(("ana", "hafta", "ay", "anket", "anket1", "egri", "egri_ay"))
    out["simdi"] = simdi(ulke, wait)
    if ulke == "USA":
        a = out["ana"] = vadeli_yol(0, wait)
        if a:
            out["hafta"], out["ay"] = vadeli_yol(ileri(a["d"], -7), wait), vadeli_yol(ileri(a["d"], -30), wait)
        out["anket"], out["anket1"], out["egri"] = anket_yol(ulke, 0, wait), anket_yol(ulke, 1, wait), hazine_yol(0, wait)
    elif ulke == "EURO":
        out["anket"], out["anket1"], out["egri"] = anket_yol(ulke, 0, wait), anket_yol(ulke, 1, wait), avro_yol(0, wait)
    elif ulke == "GBR":
        a = out["ana"] = takas_yol(0, wait)
        if a:
            h = takas_yol(ileri(a["d"], -7), wait, 4)
            out["hafta"], out["ay"] = h if h and h["d"] < a["d"] else None, takas_yol(ileri(a["d"], -30), wait, 22) or takas_yol(ileri(a["d"], -15), wait, 8)
        out["anket"], out["anket1"] = anket_yol(ulke, 0, wait), anket_yol(ulke, 1, wait)
    else:
        out["anket"], out["anket1"], out["egri"] = turkiye_yol(), turkiye_yol(1), turkiye_egri()
    bugun = cal.today()
    for k, gun in (("ana", 45 if ulke == "GBR" else 10), ("egri", 20), ("anket", 130)):          # kaynağı kapalı ya da kesik yol "bugün" diye gösterilmez; yerini öteki yol alır
        x = out[k]
        if x and x["d"] < ileri(bugun, -gun):
            out[k] = None
    if not out["ana"]:
        out["hafta"] = out["ay"] = None
    e = out["egri"]
    if e and ulke in ("USA", "EURO"):
        out["egri_ay"] = (hazine_yol if ulke == "USA" else avro_yol)(ileri(e["d"], -30), wait)
    return out


# --- cümleler ------------------------------------------------------------------------------------------------------------
def gun_adi(d: int) -> str:
    """Cümlede ay adı kısaltılmaz: 27 Ocak"""
    return f"{d % 100} {tr.AYLAR[d // 100 % 100 - 1]}"


_p = lambda x: tr.pct(x, 0)
_f = lambda x: tr.pct(x, 2)


def _zaman(d: int, bugun: int) -> str:
    n = (_g(bugun) - _g(d)).days
    return "bir ay önce" if 24 <= n <= 37 else "bir hafta önce" if 5 <= n <= 9 else f"{gun_adi(d)} günü"


def toplanti_cumlesi(b: Banka, x: dict, eski: Optional[dict] = None, zaman: str = "") -> str:
    """Sıradaki toplantı için fiyatların söylediği. Eşikler: ihtimal %50 ve üstüyse beklenti artış ya da indirim, altındaysa sabit kalmasıdır; %5'in altı yazılmaz."""
    k, p = olasilik(x["bp"])
    p = round(p)                                            # eşik, ekranda yazan yuvarlak sayıya uygulanır: "%50 beklemiyor" yazılmaz
    g, art = gun_adi(x["d"]), x["bp"] > 0
    ke, pe = olasilik(eski["bp"]) if eski else (0, 0.0)
    pe = min(100.0, pe + 100 * ke)
    ayni = eski is not None and (eski["bp"] > 0) == art
    if k == 0 and p >= 50:
        if not eski:
            return f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan artırmasına {_p(p)} ihtimal veriyor." if art else f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan indirmesine {_p(p)} ihtimal veriyor."
        if not ayni:
            return f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan artırmasına {_p(p)} ihtimal veriyor; {zaman} artış beklemiyordu." if art else f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan indirmesine {_p(p)} ihtimal veriyor; {zaman} indirim beklemiyordu."
        return f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan artırmasına {_p(p)} ihtimal veriyor; {zaman} bu ihtimal {_p(pe)} idi." if art else f"Piyasa {g} toplantısında {b.nin} faizi 0,25 puan indirmesine {_p(p)} ihtimal veriyor; {zaman} bu ihtimal {_p(pe)} idi."
    if k == 0:
        if p < 5:
            return f"Piyasa {g} toplantısında {b.nin} faizi değiştirmesini beklemiyor."
        if not eski or not ayni:
            return f"Piyasa {g} toplantısında {b.nin} faizi değiştirmesini beklemiyor; 0,25 puan artış ihtimali {_p(p)}." if art else f"Piyasa {g} toplantısında {b.nin} faizi değiştirmesini beklemiyor; 0,25 puan indirim ihtimali {_p(p)}."
        return f"Piyasa {g} toplantısında {b.nin} faizi değiştirmesini beklemiyor; 0,25 puan artış ihtimali {_p(p)}; {zaman} bu ihtimal {_p(pe)} idi." if art else f"Piyasa {g} toplantısında {b.nin} faizi değiştirmesini beklemiyor; 0,25 puan indirim ihtimali {_p(p)}; {zaman} bu ihtimal {_p(pe)} idi."
    kesin, ust = tr.fmt(k * ADIM / 100, 2), tr.fmt((k + 1) * ADIM / 100, 2)
    if p < 10:
        return f"Piyasa {g} toplantısında {b.nin} faizi {kesin} puan artırmasına kesin gözüyle bakıyor." if art else f"Piyasa {g} toplantısında {b.nin} faizi {kesin} puan indirmesine kesin gözüyle bakıyor."
    return f"Piyasa {g} toplantısında {b.nin} faizi en az {kesin} puan artırmasını bekliyor; {ust} puan ihtimali {_p(p)}." if art else f"Piyasa {g} toplantısında {b.nin} faizi en az {kesin} puan indirmesini bekliyor; {ust} puan ihtimali {_p(p)}."


def anket_cumlesi(b: Banka, a: dict) -> str:
    """Ankette sıradaki toplantı: olasılık sorulduysa olasılıkla, yoksa orta yanıtın ilk değişikliğiyle. Anketin günü hep yazılır: piyasa fiyatı gibi her gün değişmez."""
    x, g = a["adim"][0], gun_adi(a["d"])
    kim = f"New York Fed'in {g} anketinde" if b.kod == "FED" else f"İngiltere Merkez Bankası'nın {g} anketinde" if b.kod == "BOE" else f"Avrupa Merkez Bankası'nın {g} anketinde"
    g = gun_adi(x["d"])
    dag = {0: 0.0, 1: 0.0, -1: 0.0}
    for bp, p in x.get("dag") or []:
        dag[0 if abs(bp) < 12 else 1 if bp > 0 else -1] += p
    if sum(dag.values()) > 90:
        s, o = sorted(((p, y) for y, p in dag.items()), reverse=True)[:2]
        if s[1] == 0:
            if o[0] < 5:
                return f"{kim} analistler {g} toplantısında faizin değişmesini beklemiyordu."
            return f"{kim} analistler {g} toplantısında faizin değişmemesine {_p(s[0])}, artmasına {_p(o[0])} ihtimal verdi." if o[1] > 0 else f"{kim} analistler {g} toplantısında faizin değişmemesine {_p(s[0])}, inmesine {_p(o[0])} ihtimal verdi."
        return f"{kim} analistler {g} toplantısında faizin artmasına {_p(s[0])} ihtimal verdi." if s[1] > 0 else f"{kim} analistler {g} toplantısında faizin inmesine {_p(s[0])} ihtimal verdi."
    ilk = next((y for y in a["adim"] if abs(y["bp"]) >= 12), None)
    if not ilk:
        return f"{kim} orta yanıt, faizin {gun_adi(a['adim'][-1]['d'])} toplantısına kadar değişmeyeceği yönünde."
    m = tr.fmt(abs(ilk["bp"]) / 100, 2)
    if ilk is x:
        return f"{kim} orta yanıt, faizin {g} toplantısında {m} puan artacağı yönünde." if ilk["bp"] > 0 else f"{kim} orta yanıt, faizin {g} toplantısında {m} puan ineceği yönünde."
    h = gun_adi(ilk["d"])
    return f"{kim} orta yanıt, faizin {g} toplantısında değişmeyeceği, {h} toplantısında {m} puan artacağı yönünde." if ilk["bp"] > 0 else f"{kim} orta yanıt, faizin {g} toplantısında değişmeyeceği, {h} toplantısında {m} puan ineceği yönünde."


def turkiye_cumlesi(a: dict) -> str:
    """Anketin ortalaması 0,25 puanın altında oynuyorsa sabit kalması bekleniyor demektir."""
    m = tr.month(a["ay"])
    if not a["adim"]:
        return f"TCMB'nin {m} anketine katılanlar 12 ay sonrası için politika faizini {_f(a['son'])} bekliyor; bugün {_f(a['bas'])}." if a.get("son") is not None else ""
    x = a["adim"][0]
    g, y = gun_adi(x["d"]), a["adim"][1] if len(a["adim"]) > 1 else None
    if abs(x["bp"]) < 25:
        if y and abs(y["sonra"] - a["bas"]) >= 0.25:
            if y["sonra"] < a["bas"]:
                return f"TCMB'nin {m} anketine katılanlar, politika faizinin {g} toplantısında {_f(a['bas'])} düzeyinde kalmasını, {gun_adi(y['d'])} toplantısında {_f(y['sonra'])} düzeyine inmesini bekliyor."
            return f"TCMB'nin {m} anketine katılanlar, politika faizinin {g} toplantısında {_f(a['bas'])} düzeyinde kalmasını, {gun_adi(y['d'])} toplantısında {_f(y['sonra'])} düzeyine çıkmasını bekliyor."
        return f"TCMB'nin {m} anketine katılanlar, politika faizinin {g} toplantısında {_f(a['bas'])} düzeyinde kalmasını bekliyor."
    if x["bp"] > 0:
        return f"TCMB'nin {m} anketine katılanlar, politika faizinin {g} toplantısında {_f(x['sonra'])} düzeyine çıkmasını bekliyor; bugün {_f(a['bas'])}."
    return f"TCMB'nin {m} anketine katılanlar, politika faizinin {g} toplantısında {_f(x['sonra'])} düzeyine inmesini bekliyor; bugün {_f(a['bas'])}."


def egri_anket_cumlesi(y: Dict[str, Optional[dict]]) -> str:
    """Türkiye: tahvil eğrisi ile anketin 12 ay sonrası arasındaki fark; 1 puandan küçükse yazılmaz."""
    e, k = y.get("egri"), y.get("anket")
    if not e or not k or e.get("son") is None or k.get("son") is None or abs(e["son"] - k["son"]) < 1:
        return ""
    f = tr.fmt(abs(e["son"] - k["son"]), 1)
    if e["son"] > k["son"]:
        return f"Tahvil eğrisi 12 ay sonrası için {_f(e['son'])} gösteriyor, anketten {f} puan yüksek: tahvil alan ya faizin daha yavaş ineceğini bekliyor ya da taşıdığı risk için fazladan getiri istiyor."
    return f"Tahvil eğrisi 12 ay sonrası için {_f(e['son'])} gösteriyor, anketten {f} puan düşük: tahvil alan faizin daha hızlı ineceğini bekliyor."


def ilk_cumle(ulke: str, y: Dict[str, Optional[dict]]) -> str:
    """Ekranın ilk cümlesi; TOP'taki tek cümle de budur."""
    b, a = BANKA[ulke], y.get("ana")
    if a and a["adim"]:
        x, e = a["adim"][0], y.get("ay")
        eski = next((z for z in e["adim"] if z["d"] == x["d"]), None) if e else None
        return toplanti_cumlesi(b, x, eski, _zaman(e["d"], a["d"]) if e and eski else "")
    k = y.get("anket")
    if not k:
        return ""
    return turkiye_cumlesi(k) if ulke == "TUR" else anket_cumlesi(b, k)


def uzak_yol(y: Dict[str, Optional[dict]]) -> Optional[dict]:
    """On iki ay sonrası hangi yoldan okunur: vadeli ya da takas, yoksa tahvil eğrisi. Türkiye'de ankettir; TL eğrisinin içindeki risk primi büyüktür."""
    k = y.get("anket")
    return y.get("ana") or (k if k and "uzak" in k else None) or y.get("egri") or k


def ufuk_cumlesi(y: Dict[str, Optional[dict]]) -> str:
    """On iki ay sonrası: 0,10 puandan küçük fark "aynı" sayılır."""
    a = uzak_yol(y)
    if not a or a.get("son") is None:
        return ""
    f = a["son"] - a["bas"]
    v, m = _f(a["son"]), tr.fmt(abs(f), 2)
    if abs(f) < 0.1:
        return f"On iki ay sonrası için beklenen faiz {v}, bugünkünden farksız."
    if a["k"] == "egri":
        return f"Devlet tahvili eğrisi on iki ay sonrası için yaklaşık {v} gösteriyor; bugünkünden {m} puan yüksek." if f > 0 else f"Devlet tahvili eğrisi on iki ay sonrası için yaklaşık {v} gösteriyor; bugünkünden {m} puan düşük."
    return f"On iki ay sonrası için beklenen faiz {v}: bugünkünden {m} puan yüksek." if f > 0 else f"On iki ay sonrası için beklenen faiz {v}: bugünkünden {m} puan düşük."


def zirve(a: Optional[dict]) -> Optional[Tuple[int, float]]:
    """Yol önce yükselip sonra iniyorsa (ya da tersi) döndüğü nokta: (gün, faiz). Dönüş 0,05 puandan küçükse None."""
    if not a:
        return None
    x = [(ileri(q["d"], 1), q["sonra"]) for q in a.get("adim") or []] or [(g, v) for g, v in a.get("nokta") or []]
    x = [q for q in x if q[0] <= ileri(a["d"], 420)]
    if len(x) < 2:
        return None
    u = max(x, key=lambda q: abs(q[1] - a["bas"]))
    return u if abs(u[1] - a["bas"]) >= 0.1 and abs(u[1] - x[-1][1]) >= 0.05 and u[0] < x[-1][0] else None


def zirve_cumlesi(y: Dict[str, Optional[dict]]) -> str:
    a = y.get("ana")
    z = zirve(a)
    if not a or not z:
        return ""
    ay = tr.month(z[0] // 100)
    return f"Yolun en yüksek noktası {ay}: {_f(z[1])}; sonrasında hafif iniş bekleniyor." if z[1] > a["bas"] else f"Yolun en düşük noktası {ay}: {_f(z[1])}; sonrasında hafif artış bekleniyor."


def cumle(ulke: str = "") -> str:
    """Tek cümle, ana ekran için: ülkenin (IMF kodu; boşsa kullanıcının ülkesi) merkez bankasından ne bekleniyor. Ağ beklemez; veri henüz yoksa boş döner ve arkada alınır.
    Merkez bankası izlenmeyen ülkede ABD anlatılır."""
    from . import ev
    u = ulke_of(ulke or ev.ev().ulke) or "USA"
    try:
        return ilk_cumle(u, yol(u, 0))
    except FetchError:
        return ""


# --- ne kadar yanılıyor --------------------------------------------------------------------------------------------------
UFUK = ((100, "3 aya kadar"), (190, "3-6 ay"), (380, "6-12 ay"), (760, "1-2 yıl"))
TAM_UFUK = ((100, "3 ay"), (190, "6 ay"), (380, "12 ay"), (760, "24 ay"))          # hedefi tam o kadar sonrası olan beklentiler


def _ozet(q: List[dict], ufuk: Sequence[Tuple[int, str]] = UFUK) -> List[dict]:
    """q: [{uf (gün), b beklenen, g gerçekleşen, s "faiz hiç değişmez" tahmini, d soru günü, h hedef günü}] → ufka göre ortalama sapmalar"""
    out, alt = [], 0
    for ust, ad in ufuk:
        x = [z for z in q if alt < z["uf"] <= ust]
        alt = ust
        if len(x) >= 6:
            en = max(x, key=lambda z: abs(z["g"] - z["b"]))
            out.append({"ad": ad, "ust": ust, "n": len(x), "mae": stats.mean([abs(z["g"] - z["b"]) for z in x]), "yan": stats.mean([z["g"] - z["b"] for z in x]), "saf": stats.mean([abs(z["g"] - z["s"]) for z in x]), "en": en})
    return out


def isabet(ulke: str, wait: float = 8.0) -> Optional[dict]:
    """Geçmişteki beklentiler ne kadar tuttu: {"satir": _ozet, "q": ham, "ad": hangi beklenti, "tur": kaç anket ya da ay}"""
    bugun = cal.today()
    q: List[dict] = []
    if ulke == "TUR":                                       # ECFC isabet ekranıyla aynı hesap (M.isabet)
        ger = M.aylik("POLITIKA")
        for k, m in (("BEKFAIZ12", 12), ("BEKFAIZ24", 24)):
            q += [{"uf": m * 365 // 12, "b": x["b"], "g": x["g"], "s": x["g"] - x["n"], "d": M.ay_sonu(x["s"]), "h": M.ay_sonu(x["t"])} for x in M.isabet(M.aylik(k), ger, m) if x["n"] is not None]
        ds = {x["d"] for x in q}
        return {"satir": _ozet(q, TAM_UFUK), "q": q, "tur": len(ds), "bas": min(ds), "kay": "anket"} if q else None
    if ulke == "GBR":
        fd, fv = faiz_seri("GBR")
        xs = sterlin_arsiv(wait)
        fark = stats.median([b - x[1][0] for x in xs for b in [_deger(fd, fv, x[0])] if b is not None])
        for d, s in xs:
            simdiki = _deger(fd, fv, d)
            for m in (3, 6, 12, 24):
                h = _ay_dugumu(d, m)
                if h <= min(bugun, fd[-1] if fd else 0) and simdiki is not None and fark is not None:
                    q.append({"uf": round(m * 30.44), "b": s[m - 1] * m - s[m - 2] * (m - 1) + fark, "g": _deger(fd, fv, h), "s": simdiki, "d": d, "h": h})
        return {"satir": _ozet(q, TAM_UFUK), "q": q, "tur": len(xs), "bas": xs[0][0], "kay": "takas"} if q else None
    if ulke == "USA":
        e = effr(wait)
        fd, fv = [x[0] for x in e if x[2] is not None], [(x[2] + x[3]) / 2 for x in e if x[2] is not None]
        olan = lambda h: fv[i] if (i := bisect.bisect_right(fd, h)) < len(fd) else None          # karardan sonraki ilk iş günü
    else:
        fd, fv = faiz_seri("EURO")
        olan = lambda h: _deger(fd, fv, ileri(h, 10)) if fd and ileri(h, 10) <= fd[-1] else None          # ECB kararı toplantıdan altı gün sonra yürürlüğe girer
    ank = anketler(BANKA[ulke].kod, wait)
    for ay in sorted(ank):
        x = ank[ay]
        s = _deger(fd, fv, x["d"]) if fd else None
        for h, _, b, _ in x["yol"]:
            g = olan(h) if h <= bugun else None
            if g is not None and s is not None and h > x["d"]:
                q.append({"uf": (_g(h) - _g(x["d"])).days, "b": b, "g": g, "s": s, "d": x["d"], "h": h})
    return {"satir": _ozet(q), "q": q, "tur": len(ank), "bas": min(x["d"] for x in ank.values()), "kay": "anket"} if q else None


def son_kararlar(ulke: str, wait: float = 8.0) -> List[dict]:
    """Geçmiş kararlar ve toplantıdan hemen önce beklenen, eskiden yeniye: [{"d" toplantı, "a" beklentinin günü, "o" önceki faiz, "b" beklenen, "g" çıkan}].
    ABD, avro ve Türkiye'de beklenti toplantıdan önceki son ankettir (ABD'de sonucu henüz çıkmamışsa vadelinin bir gün önceki fiyatı); İngiltere'de toplantıdan önceki son takas eğrisi."""
    b, bugun, out = BANKA[ulke], cal.today(), {}          # type: Tuple[Banka, int, Dict[int, dict]]
    if ulke == "TUR":
        ger, q = M.aylik("POLITIKA"), M.aylik("BEKFAIZ1")
        if not q:
            return []
        yay = {x["d"] // 100: x["d"] for x in M.tr_takvim(min(q) * 100 + 1, bugun, bekle=False)[0] if x.get("seri") == "BEK12"}
        kurul = ppk(min(q) * 100 + 1)
        for ay, v in sorted(q.items()):
            yayin = yay.get(ay, ay * 100 + 15)
            t = next((g for g in kurul if g >= ileri(yayin, -6)), 0)
            g, o = ger.get(t // 100), ger.get(M.ay_ekle(t // 100, -1)) if t else None
            if g is None and o is not None and t < bugun and _ayni_kaldi(ulke, t):          # seriye ay bitince işlenir; gecelik faiz oynamadıysa karar sabittir
                g = o
            if g is not None and o is not None and t < bugun:
                out[t] = {"d": t, "a": yayin, "o": o, "b": v, "g": g}
        return [out[k] for k in sorted(out)]
    top = [t.d for t in toplantilar(b.kod, 0, ileri(bugun, -1))]
    if ulke == "GBR":
        fd, fv = faiz_seri(ulke, wait)
        for t in top[-24:]:
            y = takas_yol(ileri(t, -1), wait, 35)
            x = next((q for q in y["adim"] if q["d"] == t), None) if y else None
            if x and fd and fd[-1] >= t:
                out[t] = {"d": t, "a": y["d"], "o": x["once"], "b": x["sonra"], "g": _deger(fd, fv, max(ileri(t, 1), M.ay_sonu(t // 100)))}
        return [out[k] for k in sorted(out)]
    if ulke == "USA":
        orta = [(x[0], (x[2] + x[3]) / 2) for x in effr(wait) if x[2] is not None]
        fd, fv, gec = [x[0] for x in orta], [x[1] for x in orta], 1
    else:
        (fd, fv), gec = faiz_seri(ulke, wait), 8            # ECB kararı izleyen çarşamba başlar
    for x in anketler(b.kod, wait).values():
        i = bisect.bisect_right(top, x["d"])
        if i >= len(top) or not fd or fd[-1] < ileri(top[i], gec) and bugun < ileri(top[i], gec):
            continue
        t, obur = top[i], top[i + 1] if i + 1 < len(top) else 99999999
        h = next((q for q in x["yol"] if q[0] >= t and (q[0] < obur or q[0] // 100 == t // 100)), None)
        g, o = _deger(fd, fv, ileri(t, gec)), _deger(fd, fv, t)
        if h and g is not None and o is not None:
            out[t] = {"d": t, "a": x["d"], "o": o, "b": h[2], "g": g}
    if ulke == "USA":                                       # anketin sonucu birkaç hafta sonra yayımlanır; son karar vadelinin bir gün önceki fiyatıyla
        for t in top[-2:]:
            y = vadeli_yol(ileri(t, -1), wait) if t not in out and fd and fd[-1] > t else None
            x = next((q for q in y["adim"] if q["d"] == t), None) if y else None
            g, o = _deger(fd, fv, ileri(t, 1)), _deger(fd, fv, t)
            if x and g is not None and o is not None:
                out[t] = {"d": t, "a": y["d"], "o": o, "b": round(o + x["bp"] / 100, 3), "g": g}          # type: ignore[index]
    return [out[k] for k in sorted(out)]


def tuttu(ulke: str, x: dict) -> bool:
    """Beklenen, karara yarım adımdan yakın mı? Adım 0,25 puan; Türkiye'de 1 puan."""
    return abs(x["g"] - x["b"]) < (0.5 if ulke == "TUR" else 0.125) - 1e-9


def karar_cumlesi(ulke: str, xs: Sequence[dict]) -> str:
    if len(xs) < 5:
        return ""
    n = sum(tuttu(ulke, x) for x in xs)
    if n == len(xs):
        return f"Toplantıdan önceki beklenti son {len(xs)} kararın hepsinde tuttu."
    return f"Toplantıdan önceki beklenti son {len(xs)} kararın {n} tanesinde tuttu."


def isabet_cumlesi(i: dict) -> str:
    """Bir yıla kadarki beklentinin ortalama sapması, faizin hiç değişmeyeceğini söylemekle kıyaslanır. Sapmanın yarısı aynı yöndeyse yön de yazılır."""
    s = next((x for x in i["satir"] if x["ust"] == 380), i["satir"][-1] if i["satir"] else None)
    if not s:
        return ""
    out = [f"{s['ad']} sonrası için beklenen faiz gerçekleşenden ortalama {tr.fmt(s['mae'], 2)} puan saptı; faiz hiç değişmez diyen {tr.fmt(s['saf'], 2)} puan yanılırdı."]
    if s["mae"] and abs(s["yan"]) >= 0.5 * s["mae"]:
        out.append("Faiz çoğunlukla beklenenden yüksek çıktı." if s["yan"] > 0 else "Faiz çoğunlukla beklenenden düşük çıktı.")
    out.append(f"Hesap {tr.month(i['bas'] // 100)} sonrasındaki {i['tur']} ankete dayanıyor." if i["kay"] == "anket" else f"Hesap {tr.month(i['bas'] // 100)} sonrasındaki {i['tur']} ay sonuna dayanıyor.")
    return " ".join(out)


def beklenti_gecmisi(ulke: str, wait: float = 8.0) -> Optional[dict]:
    """Beklentinin kendi geçmişi: {"ad", "d", "v" beklenen, "s" o günkü faiz, "not"}"""
    fd, fv = faiz_seri(ulke, wait)
    if ulke == "USA":
        ym = M.ay_ekle(cal.today() // 100, 12)
        xs = [(d, v) for d, v in vadeli_gecmis(wait).get(str(ym), [])]
        ad, n = f"{tr.month(ym)} için beklenen faiz nasıl değişti", "O ayın Fed fonları vadelisi, gün gün."
        if not xs:
            q = [(x[0], (hazine_yol(x[0], wait) or {}).get("son")) for x in hazine(wait)[::5]]
            xs, ad, n = [(d, v) for d, v in q if v is not None], "On iki ay sonrası için beklenen faiz nasıl değişti", "ABD Hazinesi eğrisinden, yaklaşık; haftada bir gün."
    elif ulke == "EURO":
        q = [(x[0], avro_yol(x[0], wait)) for x in avro_egri(wait)[::3]]
        xs, ad, n = [(d, v["son"]) for d, v in q if v], "On iki ay sonrası için beklenen faiz nasıl değişti", "Avro bölgesi devlet tahvili eğrisinden, yaklaşık."
    elif ulke == "GBR":
        q = {x[0]: x[1] for x in sterlin_arsiv(wait)}
        q.update({x[0]: x[1] for x in sterlin_egri(wait)})
        f = (takas_yol(0, wait) or {}).get("fark", 0.03)
        xs, ad, n = [(d, s[12] * 13 - s[11] * 12 + f) for d, s in sorted(q.items()) if d >= ileri(cal.today(), -7 * YIL)], "On iki ay sonrası için beklenen faiz nasıl değişti", "Gecelik faiz takası eğrisinden; geçmiş aylar ay sonudur."          # 12. ayı izleyen ayın ortalaması
    else:
        xs, ad, n = [(M.ay_sonu(a), v) for a, v in sorted(M.aylik("BEKFAIZ12").items())], "On iki ay sonrası için beklenen faiz nasıl değişti", "TCMB Piyasa Katılımcıları Anketi, ayda bir."
        fd = [M.ay_sonu(d // 100) for d in fd]
    xs = [(d, v, _deger(fd, fv, d)) for d, v in xs]
    xs = [x for x in xs if x[2] is not None]
    return {"ad": ad, "d": [x[0] for x in xs], "v": [round(x[1], 4) for x in xs], "s": [x[2] for x in xs], "not": n} if len(xs) > 10 else None


def bir_yil_once(wait: float = 8.0) -> Optional[dict]:
    """ABD vadelileri bir yıl önce içinde bulunduğumuz ay için ne gösteriyordu: {"d", "ay", "b", "g" (ayın bugüne kadarki ortalaması)}"""
    a = cal.today() // 100
    e = effr(wait)
    s = _once(vadeli_gecmis(wait).get(str(a), []), ileri(cal.today(), -YIL), 8)
    v = [x[1] for x in e if x[0] // 100 == a]
    return {"d": s[0], "ay": a, "b": s[1], "g": stats.mean(v)} if s and v else None

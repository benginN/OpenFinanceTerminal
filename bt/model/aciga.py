"""Bir hissenin düşeceğine kim, ne kadar oynuyor: Borsa İstanbul dışı.

Avrupa (Fransa, İsveç, Norveç): binde beşi aşan pozisyonların sahibi adıyla. ABD: teslim edilemeyen paylar (SEC, serbest) ve kullanıcı açtıysa FINRA'nın iki haftalık açık pozisyonu.
Eşleme ISIN ve borsa koduyladır, adla değil.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .. import dil
from ..core import cache, cal, errors, health, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, Slow
from ..sources import aciga as A, sec, secform
from . import borsa, inst, stats, wfin, yurtdisi

ULKE = ("FR", "SE", "NO")
GUN = 86400.0


# --- Avrupa: adıyla ------------------------------------------------------------------------------------------------------
def _bas() -> int:
    d = cal.date()
    return (d.year - 3) * 10000 + d.month * 100 + min(d.day, 28)


def _tazele(u: str) -> dict:
    v = A.ayikla(A.kayitlar(u, _bas()), cal.today())
    H = hisseler(list(v))                                # hisse bölünüp birleşince ISIN'i değişir; eski ISIN'deki kapanmamış kayıtlar aynı bahsi iki kez gösterir
    yeni = {anahtar(v[i]["ad"]) for i in H}
    v = {i: x for i, x in v.items() if i in H or anahtar(x["ad"]) not in yeni}
    eski = (cache.read(f"sahip:aciga:{u}") or ({},))[0].get("x", {})
    if u == "SE":                                        # İsveç yalnız bugünü verir: toplamın seyri elde biriken günlerden oluşur
        for i, e in eski.items():
            x = v.setdefault(i, {"ad": e["ad"], "k": [], "s": []})
            son = x["s"] or ([[cal.today(), 0.0]] if e["s"] and e["s"][-1][1] else [])
            x["s"] = [q for q in e["s"] if not son or q[0] < son[-1][0]] + son
    return {"gun": max((q[0] for x in v.values() for q in x["s"][-1:]), default=0), "x": v}


def _al(k: str, ttl: float, fn, wait: Optional[float], **kw) -> Tuple[Any, Any]:
    """cache.get; wait None ise yalnız depodaki kayıt: ağa gidilmez, arkada iş de başlamaz. Kayıt yoksa Slow."""
    if wait is not None:
        return cache.get(k, ttl, fn, wait=wait, **kw)
    x = cache.read(k)
    if not x:
        raise Slow(k)
    return x[0], cache.Meta(key=k, fetched=x[1], as_of=x[2], source=x[3], status="", note="", refreshing=False)


def ulke(u: str, wait: Optional[float] = 15.0) -> Tuple[dict, Any]:
    """({gun, x: {ISIN: {ad, k: [[fon, %, gün]], s: [[gün, toplam]]}}}, künye). Günde bir tazelenir."""
    return _al(f"sahip:aciga:{u}", GUN, lambda: _tazele(u), src={"FR": "AMF", "SE": "Finansinspektionen", "NO": "Finanstilsynet"}[u], wait=wait, as_of=lambda v: tr.iso(v["gun"]) if v["gun"] else "")


def asil(r: dict) -> dict:
    """Kopyaysa (New York'taki Equinor) yurdundaki asıl hisse, değilse kendisi"""
    return wfin.home(r) or r


def ulkesi(r: dict) -> str:
    """Hissenin açığa satış kaydını tutan ülke: asıl işlem gördüğü borsanınki; kaydı okunmayan ülkedeyse boş"""
    b = borsa.of(asil(r))
    return b.id if b and b.id in ULKE else ""


class Poz(NamedTuple):
    kim: str
    oran: float
    gun: int


class Durum(NamedTuple):
    u: str
    ad: str                          # kayıttaki şirket adı
    k: List[Poz]                     # bugünkü pozisyonlar, büyükten küçüğe
    s: List[Tuple[int, float]]       # toplamın değiştiği günler
    gun: int                         # kaydın son günü
    meta: Any

    @property
    def top(self) -> float:
        return round(sum(p.oran for p in self.k), 2)

    def o_gun(self, d: int) -> Optional[float]:
        """O gün açıklanmış toplam; seri daha sonra başlıyorsa None"""
        q = [t for g, t in self.s if g <= d]
        return q[-1] if q else None


def avrupa(r: dict, wait: Optional[float] = 15.0) -> Optional[Durum]:
    """Hissenin açıklanmış düşüş bahisleri; kaydı okunan ülkede değilse None. Kayıtta adı hiç geçmeyende k boştur; ISIN'i başka ülkeninse
    kaydı o ülkenin kurumunda olabilir (Paris'teki Airbus, Hollanda'nın): "bahis yok" denemez, None döner."""
    u, r = ulkesi(r), asil(r)
    if not u or not r.get("isin"):
        return None
    v, m = ulke(u, wait)
    x = v["x"].get(r["isin"])
    if not x and r["isin"][:2] != u:
        return None
    x = x or {"ad": "", "k": [], "s": []}
    return Durum(u, x["ad"], [Poz(*q) for q in x["k"]], [tuple(q) for q in x["s"]], v["gun"], m)


def sira(u: str) -> List[Tuple[str, float]]:
    """[(ISIN, bugünkü toplam)], çoktan aza; yalnız açıklanmış pozisyonu olanlar"""
    x = cache.read(f"sahip:aciga:{u}")
    return sorted(((i, round(sum(k[1] for k in q["k"]), 2)) for i, q in (x[0]["x"] if x else {}).items() if q["k"]), key=lambda q: -q[1])


def hisseler(isin: Sequence[str]) -> Dict[str, dict]:
    """{ISIN: hisse}: asıl borsasındaki, yabancı kopyalar değil"""
    out: Dict[str, dict] = {}
    xs = list(isin)
    for i in range(0, len(xs), 400):
        q = xs[i:i + 400]
        for r in map(inst._row, mdb.rows(f"SELECT * FROM inst WHERE kind IN ('INT','US') AND active=1 AND isin IN ({','.join('?' * len(q))})", *q)):
            if r and not r["meta"].get("dup") and (r["isin"] not in out or (r["meta"].get("sz") or 0) > (out[r["isin"]]["meta"].get("sz") or 0)):
                out[r["isin"]] = r
    return out


def fonlar(kim: str = "") -> Dict[str, List[Tuple[str, str, str, float, int]]]:
    """{fon anahtarı: [(ülke, ISIN, şirket, %, gün)]}, eldeki bütün ülkeler; ağa gitmez"""
    out: Dict[str, List[Tuple[str, str, str, float, int]]] = {}
    for u in ULKE:
        x = cache.read(f"sahip:aciga:{u}")
        for i, q in (x[0]["x"] if x else {}).items():
            for f, p, g in q["k"]:
                if not kim or anahtar(f) == kim:
                    out.setdefault(anahtar(f), []).append((u, i, q["ad"], p, g))
    return out


_SON = re.compile(r"\b(l\.?l\.?c|l\.?l\.?p|l\.?p|ltd|limited|inc|plc|company|co|corp|corporation|partnership|s\.?a|ab|gmbh|n\.?v|the)\b\.?", re.I)


def anahtar(kim: str) -> str:
    """Aynı fon ülkeden ülkeye başka yazılır: "MARSHALL WACE LLP" ve "Marshall Wace LLP" → "marshall wace" """
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", _SON.sub(" ", tr.fold(kim))).split())


_KUCUK = {"AIR": "Air", "AND": "and", "OF": "of", "THE": "the", "FOR": "for", "DE": "de", "INC": "Inc", "LTD": "Ltd", "CO": "Co", "PUBL": "publ"}


_yazim: Tuple[float, Dict[str, str]] = (-1.0, {})


def _yazimlar() -> Dict[str, str]:
    """{fon anahtarı: ad}: bir ülkede büyük harfle yazılan fonun başka ülkedeki düzgün yazımı (JPMORGAN → JPMorgan)"""
    global _yazim
    t = mdb.val("SELECT SUM(fetched) FROM kv WHERE k>='sahip:aciga:' AND k<'sahip:aciga:~'", default=0) or 0
    if _yazim[0] != t:
        _yazim = (t, {anahtar(f): f for u in ULKE for x in [cache.read(f"sahip:aciga:{u}")] if x for q in x[0]["x"].values() for f, _, _ in q["k"] if f != f.upper()})
    return _yazim[1]


def fon_adi(kim: str) -> str:
    """Hepsi büyük harfle yazılan yabancı ad okunur hâle gelir; kısaltmalar (LLC, KLM) durur. Türkçe büyük-küçük harf kuralı uygulanmaz: AIR → Air."""
    if kim != kim.upper():
        return kim
    if anahtar(kim) in _yazimlar():
        return _yazimlar()[anahtar(kim)]
    s = re.sub(r"[^\W\d_]+", lambda m: _KUCUK.get(m[0]) or (m[0] if len(m[0]) < 4 else m[0].capitalize()), kim)
    return s[:1].upper() + s[1:]


# --- ABD: teslim edilemeyen paylar ---------------------------------------------------------------------------------------
FTD, KUSIP, DOSYA = "sahip:ftd", "sahip:kusip", 4         # dosya: yarım ay


def _ftd() -> dict:
    """Son iki ayın dosyaları: {f: [dosya], d: [gün], v: {kod: [[gün sırası, adet]]}}. CUSIP → kod eşlemesi ayrı birikir (13F'in kâğıtları bununla bulunur)."""
    s = sec.al(secform.SAYFA["ftd"], "html").text()
    ds = sorted({m[1]: m[0] for m in re.finditer(secform._ADRES["ftd"], s)}.items(), reverse=True)[:DOSYA]
    if not ds:
        raise FetchError(errors.CONTRACT, "teslim edilemeyen paylar sayfasında dosya yok")
    x = cache.read(FTD)
    eski = x[0] if x else {"f": {}}
    f = {k: v for k, v in eski["f"].items() if k in dict(ds)}
    kus = (cache.read(KUSIP) or ({},))[0]
    for k, a in ds:
        if k in f:
            continue
        g: Dict[str, list] = {}
        for d, c, kod, q, _, _ in secform.takas(sec.al("https://www.sec.gov" + a, "zip", timeout=90).body):
            g.setdefault(kod, []).append([d, q])
            kus[c] = kod
        if len(g) < 2000:
            raise FetchError(errors.CONTRACT, f"{k} dosyasında yalnız {len(g)} hisse")
        f[k] = g
    cache.write(KUSIP, kus, "SEC")
    return {"f": f}


_ftd_bellek: Tuple[float, Dict[str, Dict[int, int]], int, Any] = (0.0, {}, 0, None)


def teslim(wait: Optional[float] = 15.0) -> Tuple[Dict[str, Dict[int, int]], int, Any]:
    """({kod: {gün: adet}}, son gün, künye)"""
    global _ftd_bellek
    t = mdb.val("SELECT fetched FROM kv WHERE k=?", FTD, default=0)
    if t and t == _ftd_bellek[0] and (wait is None or time.time() - t < 7 * GUN):
        return _ftd_bellek[1:]
    v, m = _al(FTD, 7 * GUN, _ftd, wait, src="SEC")
    out: Dict[str, Dict[int, int]] = {}
    for g in v["f"].values():
        for kod, xs in g.items():
            out.setdefault(kod, {}).update((d, q) for d, q in xs)
    _ftd_bellek = (mdb.val("SELECT fetched FROM kv WHERE k=?", FTD, default=0), out, max((d for g in out.values() for d in g), default=0), m)
    return _ftd_bellek[1:]


def kusip() -> Dict[str, str]:
    """{CUSIP: borsa kodu}: SEC'in dosyasından ve elimizdeki ISIN'lerden (ABD ve Kanada ISIN'inin içi CUSIP'tir)"""
    rs = mdb.tuples("SELECT code,isin FROM inst WHERE kind='US'")
    out = {i[2:11]: k for k, i in rs if i and len(i) == 12}
    var = {k: k for k, _ in rs}
    var.update((ftd_kodu(k), k) for k in list(var) if ftd_kodu(k) not in var)
    for c, k in ((cache.read(KUSIP) or ({},))[0]).items():
        if c not in out and var.get(k):
            out[c] = var[k]
    return out


_kod: Dict[Tuple[str, int], str] = {}


def abd_kodu(r: dict) -> str:
    """Hissenin New York'taki kodu; orada işlem görmüyorsa boş"""
    if r["kind"] != "INT":
        return r["code"] if r["kind"] == "US" else ""
    k = (r["sym"], inst.version())
    if k not in _kod:
        if len(_kod) > 3000:
            _kod.clear()
        _kod[k] = next((x["code"] for x in wfin.copies(r) if x["kind"] == "US"), "")
    return _kod[k]


def ftd_kodu(kod: str) -> str:
    return kod.replace(".", "").replace("-", "")


def pay(kod: str) -> Optional[float]:
    """Piyasa değeri ÷ fiyat: yaklaşık pay sayısı"""
    x = yurtdisi.snap("US")[1].get(kod) or {}
    m = x.get("mcap_s") or x.get("mcap")
    return m / x["px"] if m and x.get("px") else None


def acik() -> bool:
    """FINRA'nın dosyasını kullanıcı açmış mı. Kaynak kapalı gelir; ayarını FINRA'dan önce kaydetmiş kullanıcıda da ilk seferinde kapatılır, sonrası onun kararıdır."""
    if settings.load("finra.geldi") is None:
        ks = settings.get("kapali").split()
        if "finra" not in ks:
            settings.set("kapali", " ".join([*ks, "finra"]))
        settings.put("finra.geldi", 1)
    return not health.closed("finra")


def finra(wait: Optional[float] = 12.0) -> Tuple[Dict[str, list], int, Any]:
    """({kod: [açık pozisyon, önceki, günlük ortalama hacim, kapatma günü]}, gün, künye). Yalnız son dosya durur: koşulu arşive izin vermez."""
    d = tr.ymd(A.finra_gunu(cal.date()))
    x = cache.read("sahip:finra")
    v, m = _al("sahip:finra", 60 * GUN if x and x[0].get("gun") == d else 0, lambda: A.finra(cal.date()), wait, src="FINRA", as_of=lambda v: tr.iso(v["gun"]))
    return v["v"], v["gun"], m


class Acik(NamedTuple):
    n: int                           # açık pozisyon, adet
    once: int                        # iki hafta önce
    gun: float                       # kapatma günü: açık pozisyon ÷ günlük ortalama hacim
    oran: Optional[float]            # pay sayısına oranı, %
    orta: Optional[float]            # aynı büyüklükteki hisselerin ortancası, %


_orta: Dict[tuple, Optional[float]] = {}


def acik_pozisyon(kod: str, wait: Optional[float] = 12.0) -> Tuple[Optional[Acik], int, Any]:
    v, g, m = finra(wait)
    x = v.get(kod) or v.get(ftd_kodu(kod))
    if not x:
        return None, g, m
    n, sn = pay(kod), yurtdisi.snap("US")[1]
    sz = (sn.get(kod) or {}).get("sz")
    if (g, sz) not in _orta:
        _orta[g, sz] = stats.median([v[k][0] / p * 100 for k, q in sn.items() if q.get("sz") == sz and k in v for p in [pay(k)] if p])
    return Acik(x[0], x[1], x[3], x[0] / n * 100 if n else None, _orta[g, sz]), g, m


class Teslim(NamedTuple):
    """Vadesinde teslim edilemeyen paylar, son iki ay"""
    d: List[int]                     # takas günleri
    q: List[int]                     # o gün teslim edilmemiş duran adet
    oran: Optional[List[float]]      # şirketin hisselerine oranı, %; pay sayısı bilinmiyorsa None
    ust: int                         # %0,5'i üst üste aşan en uzun gün sayısı
    m: Any

    @property
    def tepe(self) -> int:
        """En yüksek günün sırası"""
        return max(range(len(self.q)), key=lambda i: self.q[i]) if self.q else 0


SINIR, UST = 0.5, 5                  # ABD'nin uyarı listesi: 10 bin paydan ve sermayenin %0,5'inden çok, beş takas günü üst üste


def _gunler(v: Dict[str, Dict[int, int]]) -> List[int]:
    return sorted({d for k in ("AAPL", "TSLA", "SPY", "NVDA", "QQQ", "AMZN", "MSFT", "IWM") for d in v.get(k, ())})


def teslim_of(kod: str, wait: Optional[float] = 15.0) -> Teslim:
    v, _, m = teslim(wait)
    g, ds, n = v.get(ftd_kodu(kod), {}), _gunler(v), pay(kod)
    q = [g.get(d, 0) for d in ds]
    o = [x / n * 100 for x in q] if n else None
    return Teslim(ds, q, o, _ust(q, o), m)


def _ust(q: Sequence[int], o: Optional[Sequence[float]]) -> int:
    best = n = 0
    for x, y in zip(q, o or ()):
        n = n + 1 if y >= SINIR and x >= 10000 else 0
        best = max(best, n)
    return best


# --- cümleler ------------------------------------------------------------------------------------------------------------
YUKSEK = 5.0                         # açıklanmış pozisyonların toplamı bundan çoksa yüksek sayılır, sermayenin yüzdesi


def once(D: Durum, gun: int) -> Optional[float]:
    return D.o_gun(tr.ymd(cal.date() - dt.timedelta(days=gun)))


def cumle(D: Durum, ad: str) -> Tuple[List[str], str]:
    """(cümleler, ton). Kötü: açıklanmış toplam %5'ten çok. Açıklanmış pozisyon yoksa söylenir ama iyi haber sayılmaz: %0,5'ten küçükler görünmez."""
    u, n = borsa.need(D.u).country, len(D.k)
    if not n:
        return [f"{ad} hissesinin düşeceğine oynadığını açıklayan fon yok ({u} kayıtları, {tr.day(D.gun)}). %0,5'ten küçük pozisyonlar açıklanmaz."], "yok"
    b = D.k[0]
    out = [f"{n} fon {ad} hissesinin düşeceğine oynuyor; açığa sattıkları hisse şirketin {tr.pct(D.top)} kadarı. En büyüğü {dil.Ham(fon_adi(b.kim))}, {tr.pct(b.oran, 2)}." if n > 1 else f"{ad} hissesinin düşeceğine oynadığını açıklayan tek fon {dil.Ham(fon_adi(b.kim))}: açığa sattığı hisse şirketin {tr.pct(b.oran, 2)} kadarı."]
    S = sira(D.u)
    i = next((i for i, q in enumerate(S) if q[1] <= D.top), 0) + 1
    e = once(D, 90)
    if n > 1 and len(S) > 20:
        out.append(f"{u} kayıtlarındaki {len(S)} hisse arasında {i}. sırada.")
    if e is not None:
        f = D.top - e
        out.append(f"Üç ay önce {tr.pct(e)} idi: bahis büyüyor." if f >= 0.5 else f"Üç ay önce {tr.pct(e)} idi: bahis küçülüyor." if f <= -0.5 else f"Üç ay önce de {tr.pct(e)} idi; pek değişmedi.")
    return out, "bad" if D.top >= YUKSEK else "mid"


def teslim_cumle(T: Teslim, kod: str) -> Tuple[str, str]:
    """Teslim edilemeyen paylar tek cümlede. Kötü: ABD'nin uyarı listesi koşulu (10 bin paydan ve sermayenin %0,5'inden çok, beş takas günü üst üste)."""
    i = T.tepe
    if not T.q or not T.q[i]:
        return f"Son iki ayda teslim edilemeyen {kod} hissesi yok.", "yok"
    if T.oran is None:
        return f"Son iki ayda teslim edilemeyen {kod} hissesi en çok {tr.big(T.q[i])} oldu ({tr.day(T.d[i], False)}).", "mid"
    if T.ust >= UST:
        return f"Teslim edilemeyen {kod} hissesi {T.ust} gün üst üste şirketin %0,5'ini aştı: ABD'de uyarı listesine girme koşulu bu. En yükseği {tr.day(T.d[i], False)} günü {tr.pct(T.oran[i], 2)}.", "bad"
    if T.oran[i] >= SINIR:
        return f"Teslim edilemeyen {kod} hissesi {tr.day(T.d[i], False)} günü şirketin {tr.pct(T.oran[i], 2)} kadarına çıktı; uyarı listesi için bunun %0,5'in üstünde beş gün sürmesi gerekir.", "mid"
    return f"Son iki ayda teslim edilemeyen {kod} hissesi en çok {tr.big(T.q[i])} oldu ({tr.day(T.d[i], False)}); şirketin {tr.pct(T.oran[i], 3 if T.oran[i] < 0.01 else 2)} kadarı, %0,5'lik uyarı sınırının altında.", "mid"


def acik_cumle(a: Acik, kod: str) -> Tuple[List[str], str]:
    """FINRA'nın açık pozisyonu. Kötü: şirketin %10'undan çoğu açığa satılı ve aynı büyüklükteki hisselerin ortancasının en az iki katı."""
    fark = (a.n / a.once - 1) * 100 if a.once else None
    out = [f"{kod}: {tr.big(a.n)} hisse açığa satılı, şirketin {tr.pct(a.oran)} kadarı; aynı büyüklükteki hisselerde ortanca {tr.pct(a.orta)}." if a.oran is not None and a.orta is not None else f"{kod}: {tr.big(a.n)} hisse açığa satılı."]
    if a.gun:
        out.append(f"Hepsinin kapatılması ortalama hacimle {tr.fmt(a.gun, 1)} gün sürer.")
    if fark is not None and abs(fark) >= 5:
        out.append(f"İki hafta öncekinden {tr.pct(fark, 0)} çok." if fark > 0 else f"İki hafta öncekinden {tr.pct(-fark, 0)} az.")
    return out, "bad" if a.oran is not None and a.orta is not None and a.oran >= 10 and a.oran >= 2 * a.orta else "mid"

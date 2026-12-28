"""Ünlü yatırımcıların ABD'deki portföyleri: SEC'e üç ayda bir verilen 13F bildirimleri.

Yüz milyon dolardan çok ABD hissesi yöneten kurum, çeyrek sonundaki hisselerini 45 gün içinde bildirir. Yalnız ABD'de işlem gören uzun pozisyonlar ve opsiyonlar vardır;
nakit, yabancı borsalardaki hisse ve açığa satış görünmez. Değer = adet × çeyrek sonu kapanışı; kapanışı bilinmeyen kâğıtta bildirilen tutar.
"""
from __future__ import annotations

import csv
import datetime as dt
from bisect import bisect_right
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .. import dil
from ..core import cache, cal, paths, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, Slow
from ..sources import sec, secform
from . import aciga, edgar, inst, stats, yurtdisi
from .iceriden import dolar

SAKLA = 8                                              # saklanan çeyrek; bildirimler geldikçe birikir


class Kurum(NamedTuple):
    cik: int
    ad: str
    kisi: str


_liste: List[Kurum] = []


def liste() -> List[Kurum]:
    if not _liste:
        with open(paths.CONFIG / "unluler.csv", encoding="utf-8", newline="") as f:
            _liste.extend(Kurum(int(r["cik"]), r["ad"], r["kisi"]) for r in csv.DictReader((x for x in f if not x.startswith("#")), delimiter=";"))
    return _liste


def bul(q: str) -> Optional[Kurum]:
    """Kurumun ya da kişinin adından: Berkshire, Buffett, Warren Buffett, pershing square"""
    f = tr.fold(q).strip()
    if not f:
        return None
    if f.isdigit():
        return next((k for k in liste() if k.cik == int(f)), None)
    tam = lambda k: (tr.fold(k.ad), tr.fold(k.kisi), tr.fold(k.kisi).split()[-1], tr.fold(k.ad).split()[0], tr.fold(k.ad + " " + k.kisi))
    return next((k for k in liste() if f in tam(k)), None) or (next((k for k in liste() if len(f) > 4 and (tr.fold(k.ad).startswith(f) or f.startswith(tr.fold(k.ad)))), None))


def komut(k: Kurum) -> str:
    """Kurumun portföyünü açan komut; adı bir borsa kodu olanda (TCI) kişinin adı yazılır"""
    return "ORT " + (k.kisi if inst.find(k.ad.split()[0]) else k.ad)


def _anahtar(cik: int) -> str:
    return f"sahip:13f:{cik}"


def _cek(k: Kurum) -> dict:
    """Son iki çeyrek; elde olan yeniden istenmez. Bildirimin tamamı tek dosyadır: çeyrek başına bir istek, düzeltme varsa bir daha."""
    x = cache.read(_anahtar(k.cik))
    q = {c["d"]: c for c in (x[0]["q"] if x else [])}
    L = [edgar.Bildirim(*b) for b in edgar._oku(k.cik)["d"]]
    for d in sorted({b.donem for b in L if b.tur in ("13F-HR", "13F-HR/A")}, reverse=True)[:2]:
        bs = sorted((b for b in L if b.donem == d and b.tur in ("13F-HR", "13F-HR/A")), key=lambda b: b.ts)
        if d in q and q[d]["no"] == bs[-1].no:
            continue
        v: Dict[str, list] = {}
        for b in bs[-3:]:
            f = secform.f13(sec.al(f"{sec.klasor(k.cik, b.no)}/{b.no}.txt", timeout=90).body)
            if f["duz"] == "NEW HOLDINGS":
                for c, y in f["v"].items():
                    v[c] = [y[0], y[1], y[2] + v.get(c, y)[2] * (c in v), y[3] + v.get(c, y)[3] * (c in v)]
            elif f["v"]:
                v = f["v"]
        if v:
            q[d] = {"d": d, "g": bs[0].gun, "no": bs[-1].no, "v": v}
    return {"q": [q[d] for d in sorted(q, reverse=True)[:SAKLA]]}


def _omur() -> float:
    """Yeni bildirim beklenen günlerde (çeyrek bitiminden sonraki 25.–60. gün) her gün, öteki günlerde on günde bir bakılır."""
    t = cal.date()
    c = dt.date(t.year, 3 * ((t.month - 1) // 3) + 1, 1)
    return 86400.0 if 25 <= (t - c).days <= 60 else 10 * 86400.0


def _hepsini(ks: List[Kurum]) -> bool:
    n = 0
    for k in ks:
        try:
            cache.get(_anahtar(k.cik), _omur(), lambda k=k: _cek(k), src="SEC", wait=60)
            n += 1
        except (FetchError, Slow):
            if not n:                                   # ilki bile gelmediyse kurum bizi geri çeviriyordur: ötekiler sorulmaz
                raise
        if n % 4 == 0:
            req.step()
    return n > 0


def hazirla(wait: float = 0.0) -> Tuple[int, int, Optional[FetchError]]:
    """(portföyü elde olan, toplam, hata). Eksikler arkada sırayla alınır; ekran geldikçe dolar."""
    ks = liste()
    t = dict(mdb.tuples("SELECT k,fetched FROM kv WHERE k LIKE 'sahip:13f:%'"))
    import time
    eksik = [k for k in ks if time.time() - t.get(_anahtar(k.cik), 0) > _omur()]
    hata = None
    if eksik:
        try:
            req.run("unluler", lambda: _hepsini(eksik), wait=wait, again=900)
        except Slow:
            pass
        except FetchError as e:
            hata = e
        t = dict(mdb.tuples("SELECT k,fetched FROM kv WHERE k LIKE 'sahip:13f:%'"))
    return sum(1 for k in ks if _anahtar(k.cik) in t), len(ks), hata


class Kalem(NamedTuple):
    c: str                           # CUSIP
    kod: str                         # bizdeki kod; yoksa boş
    ad: str
    sinif: str
    ops: str                         # "" hisse, P satım, C alım opsiyonu
    q: float                         # adet
    t: float                         # çeyrek sonu değeri, $
    w: float                         # portföydeki ağırlığı, %
    once: Optional[float]            # önceki çeyrekteki adet, bugünkü paylarla; önceki çeyrek bilinmiyorsa None
    now: Optional[float]             # çeyrek sonundan bugüne hissenin getirisi, %

    @property
    def fark(self) -> Optional[float]:
        """Adedin çeyreklik değişimi, %; yeni alınanda ve bilinmeyende None"""
        return (self.q / self.once - 1) * 100 if self.once else None

    @property
    def ne(self) -> str:
        """yeni | cikti | artti | azaldi | ayni | ?"""
        if self.once is None:
            return "?"
        if not self.once:
            return "yeni"
        if not self.q:
            return "cikti"
        f = self.q / self.once - 1
        return "artti" if f > 0.005 else "azaldi" if f < -0.005 else "ayni"


class Portfoy(NamedTuple):
    k: Kurum
    d: int                           # çeyrek sonu
    g: int                           # bildirim günü
    no: str
    x: List[Kalem]                   # hisseler, büyükten küçüğe
    ops: List[Kalem]                 # opsiyonlar
    cikan: List[Kalem]               # önceki çeyrekte olup bu çeyrekte olmayanlar
    t: float                         # hisselerin toplamı
    once: Optional[float]            # önceki çeyreğin toplamı

    @property
    def now(self) -> Optional[float]:
        """Aynı hisselerle çeyrek sonundan bugüne, %; değerin en az %80'inin fiyatı bilinmeli"""
        b = [(x.t, x.now) for x in self.x if x.now is not None]
        s = sum(t for t, _ in b)
        return sum(t * n for t, n in b) / s if s and s > 0.8 * self.t else None


_kus: Tuple[float, Dict[str, str]] = (0.0, {})


def kusip() -> Dict[str, str]:
    global _kus
    t = mdb.val("SELECT fetched FROM kv WHERE k=?", aciga.KUSIP, default=0) + mdb.val("SELECT COUNT(*) FROM inst WHERE kind='US'", default=0)
    if _kus[0] != t or not _kus[1]:
        _kus = (t, aciga.kusip())
    return _kus[1]


def _kapanis(kod: str, d: int) -> Tuple[Optional[float], Optional[float]]:
    """(d günündeki, son) kapanış; bölünmeye göre düzeltilmiş"""
    a, c = yurtdisi.closes("US:" + kod)
    i = bisect_right(a, d) - 1
    return (c[i] if i >= 0 and (tr.to_date(d) - tr.to_date(a[i])).days <= 7 else None), (c[-1] if c else None)


def ceyrek_sonu(kod: str, d: int) -> Optional[float]:
    return _kapanis(kod, d)[0]


def _bolunme(kod: str, a: int, z: int) -> float:
    i = inst.iid("US:" + kod)
    k = 1.0
    for (v,) in mdb.tuples("SELECT v FROM wca WHERE inst=? AND typ='B' AND d>? AND d<=? AND v<=100", i, a, z) if i else ():
        k *= v
    return k


_bellek: Dict[int, Tuple[float, Any]] = {}


def portfoy(k: Kurum) -> Optional[Portfoy]:
    """Eldeki son bildirimden; ağa gitmez"""
    t = mdb.val("SELECT fetched FROM kv WHERE k=?", _anahtar(k.cik), default=0)
    if not t:
        return None
    t += mdb.val("SELECT fetched FROM kv WHERE k=?", aciga.KUSIP, default=0)
    if k.cik in _bellek and _bellek[k.cik][0] == t:
        return _bellek[k.cik][1]
    q = (cache.read(_anahtar(k.cik)) or ({"q": []},))[0]["q"]
    out = _kur(k, q) if q else None
    _bellek[k.cik] = (t, out)
    return out


def _deger(v: Dict[str, list], d: int) -> Dict[str, float]:
    """Kâğıt başına değer. Bazı kurumlar tutarı bin dolarla yazar: bildirilenin adet × kapanışa oranı ortancası binde bire yakınsa hepsi bine katlanır."""
    kus = kusip()
    kap = {c: _kapanis(kus[c[:9]], d)[0] for c in v if c[:9] in kus and c.endswith("|")}
    r = [x[3] / (x[2] * kap[c]) for c, x in v.items() if kap.get(c) and x[2]]
    m = stats.median(r) if r else 1
    k = 1000.0 if m and 0.0005 < m < 0.002 else 1.0
    return {c: x[2] * kap[c] if kap.get(c) and 0.8 < x[3] * k / (x[2] * kap[c]) < 1.25 else x[3] * k for c, x in v.items()}


def _kur(k: Kurum, q: List[dict]) -> Portfoy:
    c, o = q[0], q[1] if len(q) > 1 and _ceyrek_farki(q[1]["d"], q[0]["d"]) == 1 else None
    kus, T = kusip(), _deger(c["v"], c["d"])
    top = sum(t for x, t in T.items() if x.endswith("|")) or 1.0
    ov = o["v"] if o else {}

    def kalem(a: str, x: list, q_: float, t: float) -> Kalem:
        kod = kus.get(a[:9], "")
        e, s = _kapanis(kod, c["d"]) if kod else (None, None)
        once = None if not o else (ov[a][2] * (_bolunme(kod, o["d"], c["d"]) if kod else 1) if a in ov else 0.0)
        return Kalem(a[:9], kod, x[0], x[1], a[10:], q_, t, t / top * 100, once, (s / e - 1) * 100 if e and s else None)
    xs = [kalem(a, x, x[2], T[a]) for a, x in c["v"].items()]
    cik = [kalem(a, x, 0.0, 0.0) for a, x in ov.items() if a not in c["v"] and a.endswith("|")]
    if o:
        To = _deger(ov, o["d"])
        cik = sorted((y._replace(t=To[y.c + "|"]) for y in cik), key=lambda y: -y.t)
    sira = lambda y: -y.t
    return Portfoy(k, c["d"], c["g"], c["no"], sorted((x for x in xs if not x.ops), key=sira), sorted((x for x in xs if x.ops), key=sira), cik, top, sum(To[a] for a in ov if a.endswith("|")) if o else None)


def _ceyrek_farki(a: int, z: int) -> int:
    f = lambda d: d // 10000 * 4 + (d // 100 % 100 - 1) // 3
    return f(z) - f(a)


def getir(k: Kurum, wait: float = 8.0) -> Optional[Portfoy]:
    """Tek kurumun portföyü; elde yoksa ya da eskiyse alınır (üç istek)."""
    _, m = cache.get(_anahtar(k.cik), _omur(), lambda: _cek(k), src="SEC", wait=wait)
    return portfoy(k)


def hepsi() -> List[Portfoy]:
    """Eldeki portföyler; bildirim vermeyi bırakmış kurumun eski listesi katılmaz"""
    ps = [p for p in (portfoy(k) for k in liste()) if p]
    son = max((p.d for p in ps), default=0)
    return [p for p in ps if _ceyrek_farki(p.d, son) <= 1]


def genis(p: Portfoy) -> bool:
    """Yüzlerce hisseyi birden tutan kurum: tek tek seçim yaptığı söylenemez, ortak sayımlara katılmaz"""
    return len(p.x) > 300


def hareket(x: Kalem) -> float:
    """Son çeyrekte alınan (+) ya da satılan (−) payların tutarı, çeyrek sonu fiyatıyla, $"""
    if x.ne in ("?", "ayni"):
        return 0.0
    if not x.q:
        return -x.t
    return (x.q - (x.once or 0)) * x.t / x.q


def bugunku(x: Kalem, d: int) -> float:
    """Adet, çeyrek sonundan bugüne olan bölünmelerle"""
    return x.q * (_bolunme(x.kod, d, cal.today()) if x.kod else 1.0)


class Ortak(NamedTuple):
    """Ünlülerin birlikte tuttuğu ya da aynı çeyrekte alıp sattığı hisse"""
    kod: str
    ad: str
    kim: List[Tuple[Portfoy, Kalem]]         # bugün tutanlar
    al: List[Tuple[Portfoy, Kalem]]          # yeni alan ve artıran
    sat: List[Tuple[Portfoy, Kalem]]         # azaltan ve çıkan

    @property
    def t(self) -> float:
        return sum(x.t for _, x in self.kim)

    @property
    def net(self) -> float:
        return sum(hareket(x) for _, x in (*self.al, *self.sat))


def ortaklar() -> List[Ortak]:
    g: Dict[str, Ortak] = {}
    for p in hepsi():
        if genis(p):
            continue
        for x in (*p.x, *p.cikan):
            if x.kod:
                o = g.setdefault(x.kod, Ortak(x.kod, x.ad, [], [], []))
                if x.q:
                    o.kim.append((p, x))
                if x.ne in ("yeni", "artti"):
                    o.al.append((p, x))
                elif x.ne in ("azaldi", "cikti"):
                    o.sat.append((p, x))
    return list(g.values())


def tutanlar(kod: str) -> List[Tuple[Portfoy, Kalem]]:
    """Hisseyi son bildiriminde tutan ya da o çeyrekte çıkan ünlüler, büyükten küçüğe"""
    out = [(p, x) for p in hepsi() for x in (*p.x, *p.ops, *p.cikan) if x.kod == kod]
    return sorted(out, key=lambda q: (not q[1].q, bool(q[1].ops), -q[1].t))


# --- cümle ---------------------------------------------------------------------------------------------------------------
def cumle(kod: str, T: Sequence[Tuple[Portfoy, Kalem]], N: int, d: int) -> Tuple[List[str], str]:
    """(cümleler, ton). Artış ya da azalış: hisse sayısı binde beşten çok değişmiş. İyi: alan en az iki ve satanın iki katından çok; kötü: tersi."""
    tut = [(p, x) for p, x in T if x.q and not x.ops]
    al = sum(1 for _, x in T if not x.ops and x.ne in ("yeni", "artti"))
    sat = sum(1 for _, x in T if not x.ops and x.ne in ("azaldi", "cikti"))
    if tut:
        p, x = tut[0]
        out = [f"{N} ünlü yatırımcıdan {len(tut)} tanesinin elinde {kod} var ({tr.day(d)}); en çok {dil.Ham(p.k.ad)} tutuyor: {dolar(x.t)}, portföyünün {tr.pct(x.w)} kadarı."]
    else:
        out = [f"{N} ünlü yatırımcının hiçbirinde {kod} yok ({tr.day(d)})."]
    if al and sat:
        out.append(f"Son çeyrekte {al} tanesi aldı ya da artırdı, {sat} tanesi azalttı ya da çıktı.")
    elif al:
        out.append(f"Son çeyrekte {al} tanesi aldı ya da artırdı; azaltan yok.")
    elif sat:
        out.append(f"Son çeyrekte {sat} tanesi azalttı ya da çıktı; alan yok.")
    elif tut:
        out.append("Son çeyrekte hiçbiri elindekini değiştirmedi.")
    return out, "yok" if not tut and not sat else "good" if al >= 2 and al > 2 * sat else "bad" if sat >= 2 and sat > 2 * al else "mid"

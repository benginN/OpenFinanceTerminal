"""Almanya ve İsveç'te bir hissenin yöneticileri ne yaptı, Almanya'da büyük ortakları kim.

Yönetici işlemleri ISIN'le eşlenir. Almanya'nın ortaklar tablosunda ISIN yoktur: yalnız şirketin adı (hukuk biçimi kısaltılıp sadeleştirildikten sonra) birebir aynıysa eşlenir, benzerlik aranmaz.
"""
from __future__ import annotations

import re
import zlib
from bisect import bisect_right
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from ..core import cal, tr
from ..core.db import mdb
from ..sources import avrupa as A
from ..sources.secform import KURUL, ORTAK10, YONETICI
from . import borsa, yurtdisi
from .aciga import _al, asil
from .iceriden import YIL, Deger, Islem, once

ULKE = ("DE", "SE")
GOREV = {"yonetim": "Üst yönetici", "kurul": "Kurul üyesi", "yakin": "Yakını ya da şirketi"}
BAG = {"yonetim": YONETICI, "kurul": KURUL, "yakin": ORTAK10}


def ulkesi(r: dict) -> str:
    """Yönetici işlemlerini hangi ülkenin kaydından okuruz: asıl borsası ve ISIN'i Almanya'nın ya da İsveç'in olan"""
    r = asil(r)
    b = borsa.of(r)
    return b.id if b and b.id in ULKE and (r.get("isin") or "")[:2] == b.id else ""


def _ad(kim: str) -> str:
    """Utz, Dr. Werner → Dr. Werner Utz"""
    a, v, b = kim.partition(", ")
    return f"{b} {a}" if v and "," not in b and not re.search(r"(?i)\b(gmbh|ag|se|kg|ltd|inc|llc|b\.v|s\.a)\b", b) else kim


def _oku(r: dict, u: str) -> List[list]:
    a, z = once(YIL), cal.today()
    if u == "DE":
        return [x for x in A.almanya_sirket(r["isin"], a, z) if x[2] == r["isin"]]
    # İsveç'in kaydı adla sorulur; ISIN'i aynı olanlar alınır. "AB" başta ya da sonda yazılabildiğinden adın ayırt edici sözcüğü sorulur.
    w = [x for x in re.split(r"[^\w]+", r["name"]) if tr.fold(x) not in ("ab", "publ", "the", "group", "ser", "class", "a", "b", "")]
    return [x for x in A.isvec_sirket(max(w[:2], key=len) if w else r["name"], a, z) if x[2] == r["isin"]]


class Kayit(NamedTuple):
    u: str
    V: List[Deger]                   # alış, satış ve ötekiler, yeniden eskiye; tutarlar birim cinsinden
    birim: str
    meta: Any


def yonetici(r: dict, wait: Optional[float] = 12.0) -> Optional[Kayit]:
    """Son bir yıl. Aynı kişinin aynı gün değişik piyasalarda yaptığı aynı yönlü işlem tek satırda toplanır.
    Borsa dışında yapılan alış ya da satış, fiyatı o günün kapanışına %5'ten yakın değilse sayılmaz: şirket içi devir ya da pay planı olabilir."""
    u, r = ulkesi(r), asil(r)
    if not u:
        return None
    xs, m = _al(f"sahip:av:{r['isin']}", 86400.0, lambda: _oku(r, u), wait, src={"DE": "BaFin", "SE": "Finansinspektionen"}[u])
    g, k = yurtdisi.closes(r["sym"])
    kap = lambda d: k[bisect_right(g, d) - 1] if bisect_right(g, d) else None
    T: Dict[tuple, list] = {}
    for d, f, _, _, kim, gorev, tur, q, p, t, ccy, borsada in xs:
        c = kap(d)
        if tur != "D" and not borsada and not (p and c and abs(p / c - 1) <= 0.05):
            tur = "D"
        y = T.setdefault((d, kim, gorev, tur), [f, 0.0, 0.0, ccy, True])
        y[0], y[1], y[2], y[4] = max(y[0], f), y[1] + (q or 0), y[2] + (t or 0), y[4] and t is not None
    V = []
    for (d, kim, gorev, tur), (f, q, t, _, tam) in sorted(T.items(), key=lambda x: (-x[0][0], -x[1][2])):
        c = kap(d)
        x = Islem(d, f, zlib.crc32(kim.encode()), _ad(kim), BAG[gorev], GOREV[gorev], tur, q if tur != "S" else -q, t / q if q and t else None, None, False, gorev == "yakin", "", 0, False)
        V.append(Deger(x, t if t else None, (k[-1] / c - 1) * 100 if c and k else None, c))
    b = borsa.of(r)
    birim = next((v[3] for v in T.values() if v[3]), b.ccy if b else "EUR")
    return Kayit(u, V, {"EUR": "€", "USD": "$"}.get(birim, birim), m)


def son_haftalar(wait: float = 12.0) -> Tuple[List[list], Any]:
    """Bütün Almanya'da son birkaç haftanın bildirimleri"""
    return _al("sahip:av:DE", 6 * 3600.0, A.almanya_son, wait, src="BaFin")


# --- Almanya'da ortaklar -------------------------------------------------------------------------------------------------
_KISA = (("kommanditgesellschaft auf aktien", "kgaa"), ("aktiengesellschaft", "ag"), ("societas europaea", "se"), ("gesellschaft mit beschrankter haftung", "gmbh"))


def sade(ad: str) -> str:
    """Eşleme anahtarı: hukuk biçimi kısaltılır, noktalama ve büyüklük atılır"""
    s = re.sub(r"\(.*?\)", " ", tr.fold(ad))
    for a, b in _KISA:
        s = s.replace(a, b)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


class Ortak(NamedTuple):
    kim: str
    oran: Optional[float]            # hisseden gelen oy, %
    arac: Optional[float]            # opsiyon gibi araçlardan
    top: Optional[float]
    d: int                           # bildirimin günü
    ayni: List[str]                  # aynı payı aynı gün bildiren ötekiler


def ortaklar(r: dict, wait: Optional[float] = 12.0) -> Optional[Tuple[List[Ortak], Any]]:
    """%3'ü aşan ortaklar, büyükten küçüğe; şirket tabloda bulunamadıysa ya da adı birden çok şirkete uyuyorsa None.
    Aynı oranı aynı gün bildirenler (vakıf ile başkanı, ana şirket ile yavrusu) tek satırda durur: pay bir tanedir."""
    r = asil(r)
    b = borsa.of(r)
    if not b or b.id != "DE" or (r.get("isin") or "")[:2] != "DE":
        return None
    xs, m = _al("sahip:av:ortak", 7 * 86400.0, A.ortaklar, wait, src="BaFin")
    k = sade(r["name"])
    x = [q for q in xs if sade(q[0]) == k]
    if not x or len({q[0] for q in x}) > 1:
        return None
    ayni = {sade(n) for (n,) in mdb.tuples("SELECT name FROM inst WHERE kind='INT' AND grp=? AND active=1 AND isin LIKE 'DE%' AND isin<>?", r["grp"], r["isin"]) if sade(n) == k}
    if ayni and not _siniflar(r, k):
        return None
    g: Dict[tuple, List[list]] = {}
    for q in x:
        g.setdefault((q[4], q[5]), []).append(q)
    out = []
    for (t, d), v in g.items():
        v.sort(key=lambda q: (not re.search(r"(?i)\b(prof|dr|dipl)\b|, ", q[1]), q[1]))          # kişi, şirketinden önce yazılır
        out.append(Ortak(_ad(v[0][1]), v[0][2], v[0][3], t, d, [_ad(q[1]) for q in v[1:]]))
    return sorted(out, key=lambda o: -(o.top or 0)), m


def _siniflar(r: dict, k: str) -> bool:
    """Aynı adlı ötekiler bu şirketin başka pay sınıfı mı (VOW, VOW3): kod kökü aynı"""
    kok = lambda c: re.sub(r"\d*(\.\w+)?$", "", c)
    return all(kok(c) == kok(r["code"]) for c, n in mdb.tuples("SELECT code,name FROM inst WHERE kind='INT' AND grp=? AND active=1 AND isin LIKE 'DE%'", r["grp"]) if sade(n) == k)

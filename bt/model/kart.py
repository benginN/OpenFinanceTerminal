"""Sektör sektör kartlı harcama (TCMB, haftalık) ve o sektördeki şirketlerin satışıyla ilişkisi.

Harcama ülkenin bütünüdür, şirketin kendisi değildir. İşe yarayıp yaramadığı her şirkette ayrıca sınanır: çeyreklik gerçek harcama büyümesi ile gerçek satış büyümesinin
geçmişte birlikte hareket edip etmediği ekranda yazar. İki büyüme de enflasyondan arındırılır; arındırılmazsa ortak enflasyon, ilişki olmasa da varmış gibi gösterir.
"""
from __future__ import annotations

import math
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..core.errors import UserError
from . import fin, nabiz, series


class Sektor(NamedTuple):
    sid: str
    ad: str
    soz: str
    kod: Tuple[str, ...]


SEKTOR = (Sektor("KART.MARKET", "Market ve AVM", "market ve AVM harcaması", ("BIMAS", "MGROS", "SOKM", "CRFSA")), Sektor("KART.GIYIM", "Giyim", "giyim harcaması", ("MAVI", "VAKKO", "SUWEN")),
          Sektor("KART.HAVA", "Havayolu", "havayolu harcaması", ("THYAO", "PGSUS")), Sektor("KART.ELEKTRONIK", "Elektronik", "elektronik harcaması", ("TKNSA",)),
          Sektor("KART.MOBILYA", "Mobilya", "mobilya harcaması", ("YATAS", "DGNMO")), Sektor("KART.YEMEK", "Yemek", "yemek harcaması", ("TABGD", "BIGCH")))
SIRKET: Dict[str, Sektor] = {c: s for s in SEKTOR for c in s.kod}
HAFTA = 4                        # son bu kadar haftanın toplamı, bir yıl önceki aynı haftalarla karşılaştırılır
EN_AZ = 12                       # çeyrek; bundan azıyla ilişki sınanmaz
GUCLU, ORTA = 0.6, 0.3           # korelasyonun eşikleri


def _ay(d: int) -> int:
    return d // 100


def ayni_hafta(d: int, d0: int) -> bool:
    """d0, d'nin tam 52 hafta öncesi mi? Arada eksik hafta varsa değildir."""
    return (tr.to_date(d) - tr.to_date(d0)).days == 364


def buyume(sid: str, n: int = HAFTA) -> List[Tuple[int, float]]:
    """[(gün, son n haftanın gerçek yıllık değişimi, %)]. Geçen yılın karşılığı 52 hafta öncesidir: haftanın günleri tutar, bayramlar 11 gün kayar."""
    d, v = series.maybe(sid)
    out = []
    for i in range(51 + n, len(d)):
        a, b = sum(v[i - n + 1:i + 1]), sum(v[i - 51 - n:i - 51])
        if b <= 0 or not ayni_hafta(d[i], d[i - 52]):
            continue
        e = nabiz.enflasyon([_ay(d[i])])
        if e is not None:
            out.append((d[i], ((a / b) / (1 + e / 100) - 1) * 100))
    return out


def ceyrekler(sid: str, kay: int = 0) -> Dict[int, float]:
    """{202609: çeyreğin gerçek yıllık harcama büyümesi, %}; haftası eksik çeyrek girmez, süren çeyrek girer. kay: şirketin çeyreği takvimden kaç ay sonra bitiyor."""
    cey = lambda g: nabiz.ceyrek(nabiz._once(_ay(g), kay) if kay else _ay(g))
    d, v = series.maybe(sid)
    al: Dict[int, List[int]] = {}
    for i in range(52, len(d)):
        if ayni_hafta(d[i], d[i - 52]):
            al.setdefault(cey(d[i]), []).append(i)
    out = {}
    for p, ix in al.items():
        if len(ix) < 12 and p != cey(d[-1]):
            continue
        a, b = sum(v[i] for i in ix), sum(v[i - 52] for i in ix)
        e = nabiz.enflasyon(sorted({_ay(d[i]) for i in ix}))
        if b > 0 and e is not None:
            out[p] = ((a / b) / (1 + e / 100) - 1) * 100
    return out


def korelasyon(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    n = len(a)
    if n < 3:
        return None
    x, y = sum(a) / n, sum(b) / n
    s = math.sqrt(sum((i - x) ** 2 for i in a) * sum((j - y) ** 2 for j in b))
    return sum((i - x) * (j - y) for i, j in zip(a, b)) / s if s else None


def sira_korelasyonu(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    """Sıraların korelasyonu: salgındaki tek bir uç çeyrek bütün ilişkiyi belirlemesin."""
    sira = lambda v: [sum(1 for y in v if y < x) + (sum(1 for y in v if y == x) - 1) / 2 for x in v]
    return korelasyon(sira(a), sira(b))


def iliski(code: str) -> Optional[dict]:
    """Sektörün harcamasıyla şirketin satışı: ortak çeyreklerde sıra korelasyonu, bir de son üç yılınki. Tablo ya da harcama yoksa None."""
    s = SIRKET.get(code)
    if not s:
        return None
    try:
        f = fin.load(code, 40, fetch=False)
    except UserError:
        return None
    h = ceyrekler(s.sid, f.off)                            # hesap yılı ocakta biten şirketin (MAVI) “üçüncü çeyreği” ağustos – ekimdir
    v = [(p, h[p], g) for p in f.periods if p in h for g in [f.growth("rev", p, "q", "reel")] if g is not None and abs(g) < 200]
    if not v:
        return None
    k = lambda q: sira_korelasyonu([x[1] for x in q], [x[2] for x in q]) if len(q) >= EN_AZ else None
    r, r3 = k(v), k(v[-EN_AZ:])
    return {"s": s, "kay": f.off, "v": v, "h": h, "r": r, "r3": r3, "n": len(v), "guc": guc(r), "koptu": guc(r) in ("guclu", "orta") and guc(r3) == "zayif"}


def guc(r: Optional[float]) -> str:
    """guclu | orta | zayif | "" (sınanamadı). Ters yönlü ilişki de zayıftır: harcama artarken satışın azalması beklenmez."""
    return "" if r is None else "guclu" if r >= GUCLU else "orta" if r >= ORTA else "zayif"

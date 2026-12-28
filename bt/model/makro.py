"""Makro ekranların hesapları: birimler, dönüşümler, gecikmeli ilişki, sepet katkıları, beklenti isabeti, ülke verileri,
resmî yayın takvimi ve varlıkların enflasyona karşı getirisi.

Üst bölüm saf hesaptır (ağ ve depo bilmez); depoya ve kaynağa gidenler altta durur.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import re
import sqlite3
import threading
import time
import urllib.parse
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from statistics import NormalDist
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import bus, cache, cal, errors, htmlx, paths, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.http import fetch
from ..core.log import log
from ..sources import evds, news, world
from . import bars, bonds, dunya, expr, inst, opt, series, stats

Seri = Tuple[List[int], List[float]]

# --- birim ve yazım ---------------------------------------------------------------------------------------------
OLCEK = {"mn USD": (1e6, "USD"), "bin USD": (1e3, "USD"), "mr USD": (1e9, "USD"), "bin TL": (1e3, "TL"), "mn TL": (1e6, "TL"), "mr TL": (1e9, "TL"), "bin": (1e3, "kişi")}
DUZ = {"%": ("%", "pc"), "puan": ("puan", "n2"), "adet": ("adet", "big"), "kişi": ("kişi", "big"), "USD": ("USD", "big"), "TL": ("TL", "big")}


def birim(u: str, buyuk: bool = True) -> Tuple[float, str, str]:
    """Birimin çarpanı, ekrandaki adı ve biçimi: 'mn USD' → (1e6, 'USD', 'big'). buyuk=False: kur ve fiyat gibi küçük TL/USD değerleri."""
    if u in OLCEK:
        return OLCEK[u] + ("big",)
    a, f = DUZ.get(u, (u, "n2"))
    return 1.0, a, "n2" if u in ("TL", "USD") and not buyuk else f


def yaz(v: Optional[float], u: str = "", isaret: bool = False, dec: Optional[int] = None) -> str:
    """Değeri birimiyle yazar: %31,07 · 143,3 mr $ · 102,4"""
    if v is None:
        return "–"
    k, a, f = birim(u, abs(v) >= 1e5)
    a = "$" if a == "USD" else a
    x = v * k
    d = dec if dec is not None else 2 if u == "%" or abs(x) < 1000 else 1 if abs(x) < 10000 else 0
    s = "+" if isaret and float(f"{x:.{2 if f == 'big' else d}f}") > 0 else ""      # sıfıra yuvarlanan değişim işaretsiz yazılır
    if u == "%":
        return ("−" if round(x, d) < 0 else s) + "%" + tr.fmt(abs(x), d)
    if f == "big":
        return s + tr.big(x, 1) + (f" {a}" if a else "")
    return s + tr.fmt(x, d) + (f" {a}" if a and a != "endeks" else "")


# --- dönüşümler -----------------------------------------------------------------------------------------------------
DONEM = {"A": "aylık", "C": "çeyreklik", "H": "haftalık", "I": "günlük", "G": "günlük", "Y": "yıllık"}
SURE = {"A": "aydır", "C": "çeyrektir", "H": "haftadır", "I": "gündür", "G": "gündür", "Y": "yıldır"}
DONUSUM = [("d", "Düzey"), ("y", "Yıllık değişim"), ("a", "Dönemlik değişim"), ("k", "3 aylık, yıllıklandırılmış"), ("f", "Dönemlik fark"), ("t", "12 aylık toplam"), ("o", "12 aylık ortalama"), ("r", "Reel (TÜFE'den arındırılmış)"), ("z", "Standart puan")]


def frekans(d: Sequence[int]) -> str:
    """Gözlem aralığından frekans: G I H A C Y"""
    if len(d) < 3:
        return "A"
    q = [tr.to_date(x) for x in d[-40:]]
    m = stats.median([(b - a).days for a, b in zip(q, q[1:])])
    return "I" if m < 4 else "H" if m < 12 else "A" if m < 50 else "C" if m < 200 else "Y"


def yil_once(d: Sequence[int], i: int, n: int) -> Optional[int]:
    """d[i]'den bir yıl önceki gözlemin yeri. Hafta ve günde en yakın kayıt (en çok 6 gün), ötekilerde tam eşleşme."""
    t = d[i] - 10000
    if n < 52:
        j = bisect_left(d, t)
        return j if j < i and d[j] == t else None
    if t % 10000 == 229:
        t -= 1
    j = bisect_left(d, t)
    q = tr.to_date(t)
    best, far = None, 7
    for k in (j - 1, j):
        if 0 <= k < i:
            g = abs((tr.to_date(d[k]) - q).days)
            if g < far:
                best, far = k, g
    return best


def donem_once(d: Sequence[int], i: int, f: str, n: int = 1) -> Optional[int]:
    """d[i]'den n dönem önceki gözlemin yeri. Aylık ve daha seyrek seride takvimden bulunur: yayımlanmamış ay (ABD TÜFE'sinde Ekim 2025) iki aylık değişimi aylık göstermesin."""
    k = {"A": 1, "C": 3, "Y": 12}.get(f)
    if not k:
        return i - n if i >= n else None
    t = ay_ekle(d[i] // 100, -k * n)
    j = bisect_left(d, t * 100, max(0, i - n), i)
    return j if j < i and d[j] // 100 == t else None


def donustur(d: Sequence[int], v: Sequence[float], t: str, freq: str, unit: str = "", tufe: Optional[Callable[[int], Optional[float]]] = None) -> Tuple[List[int], List[float], str, str]:
    """(günler, değerler, birim, ad). Oran olan ya da sıfırın altına inen seride yüzde değişim yanıltır; yerine fark alınır."""
    d, v = list(d), list(v)
    n = series.PER_YEAR.get(freq, 250)
    oran = unit in ("%", "puan") or any(x <= 0 for x in v)
    pu = "puan" if unit == "%" else unit
    ad = DONEM.get(freq, "dönemlik")
    out: List[Tuple[int, float]] = []
    if t == "y":
        for i in range(len(d)):
            j = yil_once(d, i, n)
            if j is not None:
                out.append((d[i], v[i] - v[j] if oran else (v[i] / v[j] - 1) * 100))
        return [x for x, _ in out], [y for _, y in out], pu if oran else "%", "yıllık fark" if oran else "yıllık değişim"
    if t in ("a", "f"):
        for i in range(1, len(d)):
            j = donem_once(d, i, freq)
            if j is not None:
                out.append((d[i], v[i] - v[j] if oran or t == "f" else (v[i] / v[j] - 1) * 100))
        fark = oran or t == "f"
        return [x for x, _ in out], [y for _, y in out], pu if fark else "%", ad + (" fark" if fark else " değişim")
    if t == "k":
        m = n // 4
        if not m:
            raise UserError("Yıllık seride üç aylık hız hesaplanamaz")
        for i in range(1, len(d)):
            j = donem_once(d, i, freq, m)
            if j is not None:
                out.append((d[i], v[i] - v[j] if oran else ((v[i] / v[j]) ** (n / m) - 1) * 100))
        return [x for x, _ in out], [y for _, y in out], pu if oran else "%", "3 aylık fark" if oran else "3 aylık, yıllıklandırılmış"
    if t in ("t", "o"):
        s = 0.0
        for i in range(len(d)):
            s = math.fsum(v[i - n + 1:i + 1]) if i % 200 == 0 and i >= n - 1 else s + v[i] - (v[i - n] if i >= n else 0.0)      # yuvarlama hatası birikmesin
            if i >= n - 1 and donem_once(d, i, freq, n - 1) == i - n + 1:
                out.append((d[i], s if t == "t" else s / n))
        return [x for x, _ in out], [y for _, y in out], unit, "12 aylık toplam" if t == "t" else "12 aylık ortalama"
    if t == "r":
        if tufe is None:
            raise UserError("Reel dönüşüm için TÜFE gerekli")
        if unit == "%":
            for x, y in zip(d, v):
                a, b = tufe(x), tufe(_geri(x))
                if a and b:
                    out.append((x, ((1 + y / 100) / (a / b) - 1) * 100))
            return [x for x, _ in out], [y for _, y in out], "%", "reel (yıllık TÜFE'den arındırılmış)"
        z = next((tufe(x) for x in reversed(d) if tufe(x)), None)
        for x, y in zip(d, v):
            a = tufe(x)
            if a and z:
                out.append((x, y * z / a))
        return [x for x, _ in out], [y for _, y in out], unit, "reel, son dönemin TL'si"
    if t == "z":
        m, s = stats.mean(v), stats.std(v)
        if not s:
            return [], [], "", "standart puan"
        return d, [(x - m) / s for x in v], "ss", "standart puan"
    return d, v, unit, ""


def _geri(d: int, yil: int = 1) -> int:
    """Aynı günün `yil` yıl öncesi (29 Şubat 28'e iner)."""
    t = d - yil * 10000
    return t - 1 if t % 10000 == 229 and not _artik(t // 10000) else t


def _artik(y: int) -> bool:
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


def ay_ekle(ym: int, n: int) -> int:
    """202611, 3 → 202702"""
    k = ym // 100 * 12 + ym % 100 - 1 + n
    return k // 12 * 100 + k % 12 + 1


# --- özet ve hizalama ----------------------------------------------------------------------------------------------------
def ozet(d: Sequence[int], v: Sequence[float], freq: str, unit: str) -> Optional[dict]:
    """Son değer; önceki, geçen yıl; beş yıllık dağılımdaki yeri; kaç dönemdir aynı yönde gittiği.

    Hep büyüyen tutar ve endekslerde düzeyin yüzdeliği bir şey söylemez (sürekli 100); orada yıllık değişimin yeri verilir."""
    if not d:
        return None
    n = series.PER_YEAR.get(freq, 250)
    i = len(d) - 1
    j = yil_once(d, i, n)
    o = {"d": d[i], "v": v[i], "prev": v[i - 1] if i else None, "prev_d": d[i - 1] if i else None, "y": v[j] if j is not None else None, "taban": "d", "akim": any(x < 0 for x in v)}
    bas = _geri(d[i], 5)
    k = bisect_left(d, bas)
    pool, ilk = list(v[k:]), d[k]
    if unit not in ("%", "puan") and all(x > 0 for x in pool):
        yd, yv, _, _ = donustur(d[bisect_left(d, _geri(d[i], 6)):], v[bisect_left(d, _geri(d[i], 6)):], "y", freq, unit)
        q = yv[bisect_left(yd, bas):]
        if len(q) >= 8 and sum(1 for x in q if x > 0) / len(q) >= 0.95:
            o["taban"], pool, ilk = "y", q, yd[bisect_left(yd, bas)]
    o["n5"], o["son"], o["bas"] = len(pool), pool[-1], ilk
    o["yuzde"] = stats.rank_pct(pool[-1], pool) if len(pool) >= 8 and ilk <= _geri(d[i], 3) + 100 else None      # üç yıldan kısa geçmişte sıra yanıltır
    o["min5"], o["max5"] = min(pool), max(pool)
    g = [abs(b - a) if unit in ("%", "puan") or a <= 0 or b <= 0 else abs(b / a - 1) for a, b in zip(v[k:], v[k + 1:])]
    o["sert"] = stats.rank_pct(g[-1], g) if len(g) >= 30 and g[-1] else None
    s = 0
    for a in range(i, 0, -1):
        g = v[a] - v[a - 1]
        if g == 0 or (s and (g > 0) != (s > 0)):
            break
        s += 1 if g > 0 else -1
    o["seri"] = s
    return o


BUCKET = {"H": "W", "A": "M", "C": "Q", "Y": "Y"}
SIKLIK = {"G": 0, "I": 1, "H": 2, "A": 3, "C": 4, "Y": 5}


def sira(d: int, f: str) -> int:
    """Dönemin sıra numarası; ardışık dönemler 1 artar, böylece gecikme hesabında boşluk atlanmaz."""
    y, m = d // 10000, d // 100 % 100
    if f == "A":
        return y * 12 + m - 1
    if f == "C":
        return y * 4 + (m - 1) // 3
    if f == "Y":
        return y
    return (tr.to_date(d).toordinal() - 1) // 7


def donemle(d: Sequence[int], v: Sequence[float], f: str) -> Dict[int, float]:
    """Dönem sırası → dönemin son değeri."""
    return {sira(x, f): y for x, y in zip(d, v)}


def ortak_frekans(fs: Iterable[str]) -> str:
    """En seyrek serinin frekansı; günlükler haftalığa indirilir."""
    return max(list(fs) + ["H"], key=lambda f: SIKLIK.get(f, 0))


def degisim(m: Dict[int, float], oran: bool) -> Dict[int, float]:
    """Dönemden döneme değişim: oranda fark, düzeyde yüzde."""
    out = {}
    for k, x in m.items():
        p = m.get(k - 1)
        if p is not None and (oran or p):
            out[k] = x - p if oran else (x / p - 1) * 100
    return out


def gecikme(a: Dict[int, float], b: Dict[int, float], m: int, en_az: int = 12) -> List[Tuple[int, Optional[float], int]]:
    """[(k, korelasyon, gözlem)]: a'nın t dönemi ile b'nin t−k dönemi. k > 0 ise b önden gider."""
    out = []
    for k in range(-m, m + 1):
        xs = [(a[t], b[t - k]) for t in a if t - k in b]
        out.append((k, stats.corr([x for x, _ in xs], [y for _, y in xs]) if len(xs) >= en_az else None, len(xs)))
    return out


def esik(n: int, dene: int = 1) -> Optional[float]:
    """Bağımsız iki seride `dene` ayrı korelasyondan en büyüğünün %5 olasılıkla aşacağı değer."""
    return min(1.0, NormalDist().inv_cdf(1 - 0.025 / max(1, dene)) / math.sqrt(n)) if n > 3 else None


def kayan(a: Dict[int, float], b: Dict[int, float], w: int) -> List[Tuple[int, float]]:
    """Son w dönemin korelasyonu: [(dönem, r)]"""
    ts = sorted(t for t in a if t in b)
    out = []
    for i in range(w - 1, len(ts)):
        q = ts[i - w + 1:i + 1]
        c = stats.corr([a[t] for t in q], [b[t] for t in q])
        if c is not None:
            out.append((ts[i], c))
    return out


def seyrelt(d: Sequence[int], v: Sequence[float], f: str, nasil: str = "s") -> Seri:
    """Daha seyrek döneme indirir. nasil: s dönem sonu değeri | o ortalama | t toplam. Toplamda gözlemi eksik kalan dönem atılır."""
    g: Dict[int, List[Tuple[int, float]]] = {}
    for x, y in zip(d, v):
        g.setdefault(sira(x, f), []).append((x, y))
    n = stats.median([len(q) for q in g.values()]) if g else 0
    od, ov = [], []
    for k in sorted(g):
        q = g[k]
        if nasil == "t" and len(q) < 0.8 * n:
            continue
        x = q[-1][0]
        y, m = x // 10000, x // 100 % 100
        od.append(x if f == "H" else y * 10000 + 101 if f == "Y" else y * 10000 + ((m - 1) // 3 * 3 + 1 if f == "C" else m) * 100 + 1)
        ov.append(q[-1][1] if nasil == "s" else math.fsum(b for _, b in q) / (len(q) if nasil == "o" else 1))
    return od, ov


# --- TÜFE sepeti ------------------------------------------------------------------------------------------------------------
def tufe_katki(ix: Dict[str, Dict[int, float]], w: Dict[str, Dict[int, float]], ym: int, genel: str = "GENEL") -> Optional[Dict[str, dict]]:
    """Ana grupların aylık ve yıllık enflasyona katkısı, puan.

    Endeks her yıl aralık ayına zincirlenir ve ağırlık yılbaşında değişir; yıllık katkı bu yüzden geçen aralığa kadarki ve
    aralıktan sonraki iki parçanın toplamıdır. Parçaların toplamı manşet enflasyona eşittir."""
    g = ix.get(genel) or {}
    y, m = divmod(ym, 100)
    ay, once, ara, ara2 = ay_ekle(ym, -1), ym - 100, (y - 1) * 100 + 12, (y - 2) * 100 + 12
    if not all(g.get(k) for k in (ym, ay, once, ara, ara2)):
        return None
    out = {}
    for k, q in ix.items():
        if k == genel:
            continue
        a, b = (w.get(k) or {}).get(y - 1), (w.get(k) or {}).get(y)
        if a is None or b is None or not all(q.get(t) for t in (ym, ay, once, ara, ara2)):
            return None
        out[k] = {"w": b, "a": (q[ym] / q[ay] - 1) * 100, "y": (q[ym] / q[once] - 1) * 100,
                  "ka": g[ara] * b * (q[ym] - q[ay]) / q[ara] / g[ay],
                  "ky": (g[ara2] * a * (q[ara] - q[once]) / q[ara2] + g[ara] * b * (q[ym] / q[ara] - 1)) / g[once]}
    return out


def yayilim(ix: Dict[str, Dict[int, float]], ym: int) -> Optional[dict]:
    """Fiyat artışının yaygınlığı: o ay fiyatı artan maddelerin payı ve ortadaki (medyan) maddenin aylık ve yıllık değişimi. Maddeler eşit sayılır."""
    a, y = ay_ekle(ym, -1), ym - 100
    m = [(q[ym] / q[a] - 1) * 100 for q in ix.values() if q.get(ym) and q.get(a)]
    z = [(q[ym] / q[y] - 1) * 100 for q in ix.values() if q.get(ym) and q.get(y)]
    if len(m) < 50:
        return None
    return {"ym": ym, "n": len(m), "artan": 100 * sum(1 for x in m if x > 0.005) / len(m), "ay": stats.median(m), "yil": stats.median(z) if len(z) >= 50 else None}


def dikkat(o: dict, freq: str, unit: str) -> List[Tuple[float, str]]:
    """Göstergede dikkat çeken durumlar, önem puanıyla: beş yılın ucu, uzun süren yön, sert hareket."""
    out, yon = [], "yıllık değişim " if o["taban"] == "y" else ""
    if o["n5"] >= {"C": 16, "A": 48, "H": 150}.get(freq, 700) and o["yuzde"] is not None and o["max5"] > o["min5"]:
        if o["son"] >= o["max5"]:
            out.append((3.0, f"{yon}son 5 yılın en yükseği"))
        elif o["son"] <= o["min5"]:
            out.append((3.0, f"{yon}son 5 yılın en düşüğü"))
        elif o["yuzde"] >= 95 or o["yuzde"] <= 5:
            out.append((1.2, f"{yon}son 5 yılın {'en yüksek' if o['yuzde'] >= 95 else 'en düşük'} %5'lik diliminde"))
    if o["sert"] is not None and o["sert"] >= 98:
        out.append((2.0, f"son 5 yılın en sert {DONEM[freq]} değişimlerinden biri"))
    n = abs(o["seri"])
    if n >= {"C": 4, "A": 4, "H": 6}.get(freq, 99) and not (o["taban"] == "y" and o["seri"] > 0):
        out.append((1.0 + n / 10, f"{n} {SURE[freq]} {'yükseliyor' if o['seri'] > 0 else 'düşüyor'}"))
    return sorted(out, reverse=True)


# --- beklenti isabeti --------------------------------------------------------------------------------------------------------
def isabet(bek: Dict[int, float], ger: Dict[int, float], ay: int, saf: Optional[Dict[int, float]] = None, gec: int = 1, oransal: bool = False) -> List[dict]:
    """Beklenti `ay` ay sonrası için sorulur. s: soru ayı, t: hedef ay, b: beklenti, g: gerçekleşen, h: gerçekleşen − beklenti,
    n: “bugünkü değer aynen sürer” tahmininin hatası (soru anında bilinen son değer: `gec` ay öncesi). oransal: hata yüzde olarak."""
    out = []
    saf = ger if saf is None else saf
    for s in sorted(bek):
        t = ay_ekle(s, ay)
        g = ger.get(t)
        if g is None:
            continue
        f = (lambda x: (g / x - 1) * 100) if oransal else (lambda x: g - x)
        b0 = saf.get(ay_ekle(s, -gec))
        out.append({"s": s, "t": t, "b": bek[s], "g": g, "h": f(bek[s]) if bek[s] or not oransal else None, "n": f(b0) if b0 or (b0 is not None and not oransal) else None})
    return out


def baz_yolu(ix: Dict[int, float], aylik: Sequence[float]) -> List[Tuple[int, float]]:
    """Endeks aylık beklentilerle ilerlerse yıllık enflasyonun izleyeceği yol: [(ay, yıllık %)]. aylik: son açıklanan aydan sonraki ayların artışı, %."""
    if not ix:
        return []
    ym, x, out = max(ix), ix[max(ix)], []
    for a in aylik:
        ym, x = ay_ekle(ym, 1), x * (1 + a / 100)
        if ix.get(ym - 100):
            out.append((ym, (x / ix[ym - 100] - 1) * 100))
    return out


def haftalik(y: float) -> float:
    """Yıllık bileşik faizin, politika faizi gibi haftalık basit karşılığı, %."""
    return ((1 + y / 100) ** (7 / 365) - 1) * 36500 / 7


def hata_araligi(b: float, xs: Sequence[dict], oransal: bool = False) -> Optional[Tuple[float, float]]:
    """Beklentiye geçmiş hataların ortadaki %80'i eklenince çıkan aralık."""
    h = sorted(x["h"] for x in xs if x["h"] is not None)
    if len(h) < 24:
        return None
    a, z = stats.quantile(h, 0.1), stats.quantile(h, 0.9)
    return (b * (1 + a / 100), b * (1 + z / 100)) if oransal else (b + a, b + z)


def hata_ozeti(xs: Sequence[dict]) -> Optional[dict]:
    """Ortalama hata (yön), ortalama mutlak hata ve aynen sürer tahminiyle kıyas; ikisi de aynı aylarda ölçülür."""
    q = [x for x in xs if x["h"] is not None and x["n"] is not None]
    if len(q) < 6:
        return None
    h, n = [x["h"] for x in q], [x["n"] for x in q]
    return {"n": len(q), "yan": stats.mean(h), "mae": stats.mean([abs(x) for x in h]), "saf": stats.mean([abs(x) for x in n]), "ust": 100 * sum(1 for x in h if x > 0) / len(h), "enk": min(h), "enb": max(h)}


# --- varlıkların reel getirisi ----------------------------------------------------------------------------------------------------
def faiz_endeksi(d: Sequence[int], r: Sequence[float], son: int) -> Seri:
    """Gecelik basit faizi her gün anaparaya katarak endekse çevirir (başlangıç 100)."""
    if not d:
        return [], []
    q = [tr.to_date(x) for x in d]
    e = tr.to_date(son)
    od, ov, x = [d[0]], [100.0], 100.0
    for i in range(len(d)):
        z = q[i + 1] if i + 1 < len(d) else e
        k = (z - q[i]).days
        if k <= 0:
            continue
        x *= 1 + r[i] * k / 36500
        od.append(tr.ymd(z))
        ov.append(x)
    return od, ov


def uc(s: Seri, g: int, tol: int = 12) -> Optional[Tuple[int, float]]:
    """g günündeki ya da en çok `tol` gün önceki gözlem: (gün, değer)"""
    i = bisect_right(s[0], g) - 1
    return (s[0][i], s[1][i]) if i >= 0 and (tr.to_date(g) - tr.to_date(s[0][i])).days <= tol else None


def getiri(s: Seri, a: int, b: int, tufe: Callable[[int], Optional[float]], tol: int = 12) -> Optional[dict]:
    """a gününden b gününe nominal ve reel getiri, %. Uçlarda en çok `tol` gün geriden değer alınır; bulunamazsa None.
    Enflasyon, fiyatların ait olduğu günler arasında ölçülür: aylık konut endeksinde son ay henüz yoksa TÜFE de bir önceki ayda kesilir."""
    u, w = uc(s, a, tol), uc(s, b, tol)
    if not u or not w or u[0] >= w[0]:
        return None
    x, y, p, q = u[1], w[1], tufe(u[0]), tufe(w[0])
    if not x or not y or not p or not q:
        return None
    g, e = (tr.to_date(w[0]) - tr.to_date(u[0])).days, q / p
    n = y / x
    return {"a": u, "b": w, "nom": (n - 1) * 100, "reel": (n / e - 1) * 100, "enf": (e - 1) * 100, "ynom": stats.cagr(x, y, g) if g > 300 else None, "yreel": stats.cagr(1, n / e, g) if g > 300 else None}


def reel_ay(s: Seri, tufe: Callable[[int], Optional[float]], bas: int = 0, tol: int = 40) -> Seri:
    """Ay sonlarında enflasyondan arındırılmış düzey; başlangıç 100. bas verilirse o gün (ya da en yakın önceki gözlem) 100'dür."""
    d, v = s
    od: List[int] = []
    ov: List[float] = []
    if bas:
        u = uc(s, bas, tol)
        if not u or not tufe(u[0]):
            return [], []
        od, ov = [u[0]], [u[1] / tufe(u[0])]
    for i in range(len(d)):
        if (od and d[i] <= od[-1]) or (i + 1 < len(d) and d[i + 1] // 100 == d[i] // 100):      # ayın yalnız son gözlemi
            continue
        p = tufe(d[i])
        if p:
            od.append(d[i])
            ov.append(v[i] / p)
    return od, [100 * x / ov[0] for x in ov] if ov else []


def pencereler(s: Seri, tufe: Callable[[int], Optional[float]], yil: int, tol: int = 40) -> Optional[dict]:
    """Her ay sonunda başlayan `yil` yıllık dönemlerin kaçında enflasyon yenildi."""
    if not s[0]:
        return None
    ym, out = s[0][0] // 100, []
    son = s[0][-1]
    while True:
        a, b = ay_sonu(ym), ay_sonu(ym + yil * 100)
        if b > son:
            break
        x = getiri(s, a, b, tufe, tol)
        if x:
            out.append((1 + x["reel"] / 100) ** (1 / yil) * 100 - 100)
        ym = ay_ekle(ym, 1)
    if len(out) < 12:
        return None
    return {"n": len(out), "pay": 100 * sum(1 for x in out if x > 0) / len(out), "med": stats.median(out), "min": min(out), "max": max(out)}


def ay_sonu(ym: int) -> int:
    y, m = divmod(ym, 100)
    return ym * 100 + [31, 29 if _artik(y) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]


# --- takvim metinleri -----------------------------------------------------------------------------------------------------------------
_EK = (("m/m", "aylık"), ("q/q", "çeyreklik"), ("ytd/y", "yılbaşından beri, yıllık"), ("3m/3m", "3 aylık"), ("3m/y", "3 aylık, yıllık"), ("q/y", "yıllık"), ("y/y", "yıllık"))
_ASAMA = (("Prelim Flash", "ilk öncü"), ("2nd Estimate", "ikinci tahmin"), ("Prelim", "öncü"), ("Flash", "öncü"), ("Final", "kesin"), ("Revised", "düzeltilmiş"), ("Advance", "ilk tahmin"))
_YER = {"German": "Almanya", "French": "Fransa", "Italian": "İtalya", "Spanish": "İspanya", "Belgian": "Belçika", "Greek": "Yunanistan", "Portuguese": "Portekiz", "Dutch": "Hollanda", "Irish": "İrlanda", "Austrian": "Avusturya", "Eurozone": "Avro Bölgesi", "UK": "İngiltere"}
_UNVAN = (("Fed Chair", "Fed Başkanı"), ("FOMC Member", "Fed üyesi"), ("ECB President", "Avrupa Merkez Bankası Başkanı"), ("BOE Gov", "İngiltere Merkez Bankası Başkanı"), ("MPC Member", "İngiltere Para Politikası Kurulu üyesi"), ("BOJ Gov", "Japonya Merkez Bankası Başkanı"),
          ("RBA Gov", "Avustralya Merkez Bankası Başkanı"), ("RBA Deputy Gov", "Avustralya Merkez Bankası Başkan Yardımcısı"), ("RBA Assist Gov", "Avustralya Merkez Bankası Başkan Yardımcısı"), ("BOC Gov", "Kanada Merkez Bankası Başkanı"), ("BOC Senior Deputy Gov", "Kanada Merkez Bankası Başkan Yardımcısı"),
          ("BOC Deputy Gov", "Kanada Merkez Bankası Başkan Yardımcısı"), ("SNB Chairman", "İsviçre Merkez Bankası Başkanı"), ("Gov Board Member", "İsviçre Merkez Bankası yönetim üyesi"), ("RBNZ Gov", "Yeni Zelanda Merkez Bankası Başkanı"), ("German Buba President", "Almanya Merkez Bankası Başkanı"),
          ("Buba President", "Almanya Merkez Bankası Başkanı"), ("Treasury Sec", "ABD Hazine Bakanı"), ("US President", "ABD Başkanı"), ("President", "ABD Başkanı"), ("Prime Minister", "Başbakan"))


def olay_adi(t: str, soz: Dict[str, str]) -> Tuple[str, bool]:
    """Takvim olayının Türkçesi: (ad, çevrildi mi). Önce tam ad, sonra ülke + aşama + ad + dönem parçaları aranır; bulunamazsa özgün ad kalır."""
    t = re.sub(r"\s+", " ", t or "").strip()
    if t in soz:
        return soz[t], True
    m = re.match(r"^(.+?) (Speaks|Testifies)$", t)
    if m:
        for a, b in sorted(_UNVAN, key=lambda x: -len(x[0])):
            if m.group(1).startswith(a + " "):
                return f"{b} {m.group(1)[len(a) + 1:]}: konuşma", True
        return t, False
    m = re.match(r"^(?:(\w+) )?(\d+)-y Bond Auction$", t)
    if m and (not m.group(1) or m.group(1) in _YER):
        return (f"{_YER[m.group(1)]}: " if m.group(1) else "") + f"{m.group(2)} yıllık tahvil ihalesi", True
    yer, x = "", t
    a, _, b = x.partition(" ")
    if a in _YER and b:
        yer, x = _YER[a] + ": ", b
    if x in soz:
        return yer + soz[x], True
    ek = ""
    for k, y in _EK:
        if x.endswith(" " + k):
            ek, x = ", " + y, x[:-len(k) - 1]
            break
    if x in soz:
        return yer + soz[x] + ek, True
    for k, y in _ASAMA:
        if x.startswith(k + " ") and x[len(k) + 1:] in soz:
            return yer + soz[x[len(k) + 1:]] + ek + f" ({y})", True
    return t, False


_KAT = {"K": (1e3, " bin"), "M": (1e6, " mn"), "B": (1e9, " mr"), "T": (1e12, " tn"), "": (1.0, "")}
_ondalik = lambda s: len(re.sub(r"[^\d.]", "", (s or "").split("|")[0]).partition(".")[2])


def olay_sayi(s: str) -> Tuple[Optional[float], str, str]:
    """Takvim sayısı: (mutlak değer, Türkçe yazımı, birim). '213K' → (213000, '213 bin', 'K'); '-0.3%' → (-0.3, '−%0,3', '%')"""
    s = (s or "").strip().replace("−", "-")
    if not s:
        return None, "", ""
    if re.match(r"^\d+-\d+(-\d+)?$", s):                    # kurul oyları: 0-2-7
        return None, s, ""
    if "|" in s:                                             # tahvil ihalesi: faiz | talep katı
        a, b = s.split("|", 1)
        x, y = tr.num_us(a), tr.num_us(b)
        return (x, "%" + tr.fmt(x, len(a.strip().partition(".")[2])) + (f" · {tr.fmt(y, 1)} kat talep" if y is not None else ""), "%") if x is not None else (None, s, "")
    m = re.match(r"^([<>]?)\s*([-+]?)[$€£¥]?([\d,]*\.?\d+)\s*([%KMBT]?)$", s)
    if not m:
        return None, s, ""
    on, eksi, n, u = m.groups()
    x = tr.num_us(n)
    if x is None:
        return None, s, ""
    dec = len(n.partition(".")[2])
    e = "−" if eksi == "-" and x else ""
    v = -x if eksi == "-" else x
    if u == "%":
        return v, f"{on}{e}%{tr.fmt(x, dec)}", "%"
    k, ad = _KAT[u]
    return v * k, f"{on}{e}{tr.fmt(x, dec)}{ad}", u


def olay_yaz(v: float, ornek: str) -> str:
    """Hesaplanan değeri, takvimdeki örneğin (beklenti ya da önceki) biçimiyle yazar: 181000, '190K' → '181K'"""
    s = (ornek or "").strip()
    m = re.search(r"([\d,]*\.?\d+)\s*([%KMBT]?)$", s)
    dec, u = (len(m.group(1).partition(".")[2]), m.group(2)) if m else (1, "")
    x = v / _KAT.get(u, (1.0, ""))[0]
    r = round(abs(x) + 1e-9, dec)
    return ("-" if x < 0 and r else "") + f"{r:.{dec}f}{u}"


def surpriz(a: str, b: str) -> Tuple[Optional[float], str]:
    """Gerçekleşen − beklenti ve yönü. Yorum yok: yukarı ya da aşağı."""
    x, _, u = olay_sayi(a)
    y, _, w = olay_sayi(b)
    if x is None or y is None or (u == "%") != (w == "%"):
        return None, ""
    f = x - y
    if abs(f) < 1e-9 * max(1.0, abs(y)):
        return 0.0, "= beklenti"
    dec = max(_ondalik(a), _ondalik(b))
    if u == "%":
        t = tr.fmt(abs(f), dec) + " puan"
    else:
        k, ad = _KAT[u]
        t = tr.fmt(abs(f) / k, dec) + ad
    return f, ("▲ " if f > 0 else "▼ ") + t


_AYNO = {tr.fold(a): i + 1 for i, a in enumerate(tr.AYLAR)}
_AYNO.update({tr.fold(a): i + 1 for i, a in enumerate(tr.AY)})
_ROMA = {"I": 1, "II": 2, "III": 3, "IV": 4}


def donem_adi(s: str) -> str:
    """Resmî takvimin yıldan yıla değişen dönem yazımını tek biçime getirir: '48- Hafta 2025' → '48. hafta 2025', 'III. Çeyrek: Temmuz-Eylül, 2025' → 'III. çeyrek 2025'"""
    s = re.sub(r"\s+", " ", s or "").strip()
    m = re.match(r"^(\d{1,2}) ?[-.] ?[Hh]afta (\d{4})$", s)
    if m:
        return f"{m.group(1)}. hafta {m.group(2)}"
    m = re.search(r"(?:^|\()(I{1,3}|IV|[1-4]) ?[-.] ?(?:[Çç]eyrek|[Dd]önem)\b.*?(\d{4})\)?$", s)
    if m:
        return f"{[*_ROMA][int(m.group(1)) - 1] if m.group(1).isdigit() else m.group(1)}. çeyrek {m.group(2)}"
    return s


def donem_gunu(s: str, freq: str = "A") -> Optional[int]:
    """Yayın takvimindeki dönem yazısı → serideki gün: 'Kasım 2026' → 20261101, 'III. Çeyrek: Temmuz-Eylül 2026' → 20260701, '51. Hafta 2026' → 20261218"""
    s = donem_adi(s)
    m = re.match(r"^(\d{1,2})-(\d{1,2})-(\d{4})$", s)
    if m:
        return int(m.group(3)) * 10000 + int(m.group(2)) * 100 + int(m.group(1))
    m = re.match(r"^(\d{1,2})\. hafta (\d{4})$", s)
    if m:
        try:
            return tr.ymd(dt.datetime.strptime(f"{m.group(2)}-{int(m.group(1)):02d}-5", "%G-%V-%u").date())
        except ValueError:
            return None
    m = re.match(r"^(I{1,3}|IV)\. çeyrek (\d{4})$", s)
    if m:
        q = _ROMA[m.group(1)]
        return int(m.group(2)) * 10000 + (q * 3 - 2 if freq == "C" else q * 3) * 100 + 1
    m = re.match(r"^([^\W\d_]+)(?:\.| |\. )(\d{4}|\d{2})$", s)               # "Kasım 2026", "Ara.26"
    if m and tr.fold(m.group(1)) in _AYNO:
        return (int(m.group(2)) % 2000 + 2000) * 10000 + _AYNO[tr.fold(m.group(1))] * 100 + 1
    m = re.match(r"^(\d{4})$", s)
    return int(s) * 10000 + 101 if m else None


def tarih_tr(s: str) -> Optional[int]:
    """'21 Ocak 2027' → 20270121"""
    m = re.match(r"^\s*(\d{1,2}) ([^\W\d_]+) (\d{4})", s or "")
    k = _AYNO.get(tr.fold(m.group(2))) if m else None
    return int(m.group(3)) * 10000 + k * 100 + int(m.group(1)) if k else None


def pazartesi(d: int) -> int:
    q = tr.to_date(d)
    return tr.ymd(q - dt.timedelta(days=q.weekday()))


def birlestir(eski: Sequence[dict], yeni: Sequence[dict]) -> List[dict]:
    """Haftanın kayıtlı olayları ile yeni inen liste. Aynı olay güncellenir; gerçekleşen değer boşla ezilmez, listeden düşen olay silinmez."""
    m = {(x["ts"], x["ccy"], x["title"]): dict(x) for x in eski}
    yk = {(x["ts"], x["ccy"], x["title"]) for x in yeni}
    for x in yeni:
        k = (x["ts"], x["ccy"], x["title"])
        o = m.get(k)
        if o is None:
            j = next((q for q in m if q[1:] == k[1:] and abs(q[0] - k[0]) < 86400 and q not in yk), None)      # saati değişmiş
            o = m.pop(j) if j else {}
        m[k] = dict(o, **{a: b for a, b in x.items() if b not in ("", None) or a not in o})
    return sorted(m.values(), key=lambda x: (x["ts"], x["ccy"] or ""))


# --- depo: bekletmeyen okuma --------------------------------------------------------------------------------------------------------------
_havuz = ThreadPoolExecutor(3, thread_name_prefix="makro")
_bellek: Dict[tuple, tuple] = {}
_kilit = threading.Lock()
_sirada: set = set()


def arkada(ad: str, f: Callable[[], object], haber: bool = True) -> bool:
    """İşi arka planda bir kez çalıştırır; bitince ekranı yeniletir. Zaten sıradaysa False."""
    with _kilit:
        if ad in _sirada:
            return False
        _sirada.add(ad)

    def is_():
        try:
            if f() is not False:
                _bellek.clear()
                if haber:
                    bus.publish("snap", {"key": ad})
        except (FetchError, UserError) as e:
            log.info("Makro arka plan işi olmadı %s: %s", ad, e)
        except sqlite3.ProgrammingError as e:                # program kapanırken süren indirme
            log.info("Makro arka plan işi yarıda kaldı %s: %s", ad, e)
        except Exception:
            log.exception("Makro arka plan işi hatası: %s", ad)
        finally:
            with _kilit:
                _sirada.discard(ad)
    _havuz.submit(is_)
    return True


def tabanlar(sid: str) -> List[str]:
    """Türetilmiş serinin kaynaktan gelen kökleri."""
    s = series.info(sid)
    if not s["src"].startswith("="):
        return [sid]
    m = re.match(r"^=(?:yoy|mom|sum12)\(([\w.]+)\)$", s["src"])
    out: List[str] = []
    for n in [m.group(1)] if m else expr.symbols(expr.parse(s["src"][1:])):
        if n in series.CAT or n.startswith("TP."):
            out += tabanlar(n)
    return list(dict.fromkeys(out))


_deneme: Dict[str, float] = {}


def hazirla(ids: Iterable[str]) -> int:
    """Hiç alınmamış ya da süresi geçmiş serileri arkada getirir; ekran eldeki veriyle hemen açılır. Dönen: hiç verisi olmayan seri sayısı."""
    ks: Dict[str, str] = {}
    for i in ids:
        try:
            for b in tabanlar(i):
                ks[b] = series.info(b)["freq"]
        except UserError:
            continue
    if not ks:
        return 0
    now, soru = time.time(), ",".join("?" * len(ks))
    var = {r["id"]: r["updated"] or 0 for r in mdb.rows(f"SELECT id,last_d,updated FROM series WHERE id IN ({soru})", *ks) if r["last_d"]}
    yok = [k for k in ks if k not in var]
    eski = [k for k, u in var.items() if now - u >= series.TTL[ks[k]] - 60]
    ilk = [k for k in yok if now - _deneme.get(k, 0) > 3600]
    if os.environ.get("BT_OFFLINE") == "1" or not (eski or ilk):
        return len(yok)
    for k in ilk:
        _deneme[k] = now
    # Yenileme bitene kadar series.get aynı seri için ağa gidip ekranı bekletmesin: 20 dakika taze sayılır.
    mdb.many("UPDATE series SET updated=? WHERE id=?", [(now - series.TTL[ks[k]] + 1200, k) for k in eski])

    def yenile():
        son = lambda: dict(mdb.tuples(f"SELECT id,last_d FROM series WHERE id IN ({soru})", *ks))
        once = son()
        for k in ilk + eski:
            try:
                series.ensure(k, force=True)
            except (FetchError, UserError) as e:
                log.info("%s alınamadı: %s", k, e)
        return son() != once
    arkada("seri:" + ",".join(sorted(ilk + eski))[:200], yenile)
    return len(yok)


def oku(sid: str, start: int = 0) -> Seri:
    """Depodaki seri. Hiç alınmamışsa beklemeden boş döner; ekran o bölümü atlar (hazirla arkada getirir). Okunan seri 20 sn bellekte kalır."""
    k, now = ("depo", sid), time.time()
    q = _bellek.get(k)
    if not q or now - q[0] > 20:
        try:
            v: Seri = series.get(sid) if all(mdb.val("SELECT last_d FROM series WHERE id=?", b) for b in tabanlar(sid)) else ([], [])
        except (FetchError, UserError) as e:
            log.info("%s okunamadı: %s", sid, e)
            v = ([], [])
        if len(_bellek) > 400:
            _bellek.clear()
        q = _bellek[k] = (now, v)
    d, v = q[1]
    i = bisect_left(d, start) if start else 0
    return (d[i:], v[i:]) if i else (d, v)


# Katalogda olmayan ama makro ekranların kullandığı EVDS serileri: (kod, ad, frekans, birim, grup)
EK = {
    "FONMAL": ("TP.APIFON4", "TCMB ortalama fonlama maliyeti", "I", "%", "Faiz"),
    "FONNET": ("TP.APIFON3", "TCMB net fonlama", "I", "mn TL", "Rezerv"),
    "SWAPAL": ("TP.SWAPTEKTAR.TOTALSTOKALIMYONLU", "TCMB swap stoku, döviz alım yönlü", "I", "mn USD", "Rezerv"),
    "SWAPSAT": ("TP.SWAPTEKTAR.TOTALSTOKSATIMYONLU", "TCMB swap stoku, döviz satım yönlü", "I", "mn USD", "Rezerv"),
    "IHRACATT": ("TP.IHRISICREV4.TT", "İhracat", "A", "bin USD", "Dış denge"),
    "ITHALATT": ("TP.ITHISICREV4.TT", "İthalat", "A", "bin USD", "Dış denge"),
    "CARICEK": ("TP.HARICCARIACIK.K10", "Altın ve enerji hariç cari denge", "A", "mn USD", "Dış denge"),
    "ALTINNET": ("TP.HARICCARIACIK.K4", "Net altın ticareti", "A", "mn USD", "Dış denge"),
    "ENERJINET": ("TP.HARICCARIACIK.K7", "Net enerji ticareti", "A", "mn USD", "Dış denge"),
    "ONCU": ("TP.CLI2.A02", "Bileşik öncü göstergeler endeksi", "A", "endeks", "Büyüme"),
    "ICBORC": ("TP.KB.A09", "Merkezi yönetim iç borç stoku", "A", "bin TL", "Bütçe"),
    "TUFEMA": ("TP.TUKFIYARND.OKTG01", "TÜFE, mevsimsellikten arındırılmış", "A", "endeks", "Enflasyon"),
    "TUFECMA": ("TP.TUKFIYARND.OKTG04", "Çekirdek C, mevsimsellikten arındırılmış", "A", "endeks", "Enflasyon"),
    "HIZMETMA": ("TP.TUKFIYARND.OKTG23", "Hizmet, mevsimsellikten arındırılmış", "A", "endeks", "Enflasyon"),
    "MALMA": ("TP.TUKFIYARND.OKTG18", "Temel mal, mevsimsellikten arındırılmış", "A", "endeks", "Enflasyon"),
    "KONUTKRSAT": ("TP.AKONUTSAT2.KTRTOPLAM", "İpotekli konut satışları", "A", "adet", "Konut"),
    "ALTINAY": ("TP.MK.KUL.YTL", "Külçe altın satış fiyatı, aylık", "A", "TL", "Emtia"),
    "GSYHMA": ("TP.GSYIH30.HY.B1GQ", "GSYH, mevsim ve takvim arındırılmış", "C", "endeks", "Büyüme"),
    "GSYHTL": ("TP.GSYIH20.BY.B1GQ", "GSYH, cari fiyatlarla", "C", "bin TL", "Büyüme"),
    "TUKETIM": ("TP.GSYIH50.HY.P311", "Hanehalkı tüketimi (hacim endeksi)", "C", "endeks", "Büyüme"),
    "KAMUTUK": ("TP.GSYIH50.HY.P32", "Kamu tüketimi (hacim endeksi)", "C", "endeks", "Büyüme"),
    "YATIRIM": ("TP.GSYIH50.HY.P51G", "Sabit sermaye yatırımı (hacim endeksi)", "C", "endeks", "Büyüme"),
    "IHRHACIM": ("TP.GSYIH50.HY.P6", "Mal ve hizmet ihracatı (hacim endeksi)", "C", "endeks", "Büyüme"),
    "ITHHACIM": ("TP.GSYIH50.HY.P7", "Mal ve hizmet ithalatı (hacim endeksi)", "C", "endeks", "Büyüme"),
    "PARITESIZ": ("TP.HPBITABLO5.1", "Yurt içi yerleşiklerin döviz mevduatı değişimi, parite etkisi hariç", "H", "mn USD", "Bankacılık"),
    "BEKAY": ("TP.PKAUO.S01.A.U", "İçinde bulunulan ayın TÜFE beklentisi", "A", "%", "Beklenti"),
    "BEKAY1": ("TP.PKAUO.S01.B.U", "Bir ay sonrasının aylık TÜFE beklentisi", "A", "%", "Beklenti"),
    "BEKAY2": ("TP.PKAUO.S01.C.U", "İki ay sonrasının aylık TÜFE beklentisi", "A", "%", "Beklenti"),
    "BEK5Y": ("TP.PKAUO.S01.G.U", "5 yıl sonrası TÜFE beklentisi", "A", "%", "Beklenti"),
    "BEKFAIZ2": ("TP.PKAUO.S04.F.U", "İkinci toplantı politika faizi beklentisi", "A", "%", "Beklenti"),
    "BEKFAIZ3": ("TP.PKAUO.S04.G.U", "Üçüncü toplantı politika faizi beklentisi", "A", "%", "Beklenti"),
    "BEKFAIZGY": ("TP.PKAUO.S04.I.U", "Gelecek yıl sonu politika faizi beklentisi", "A", "%", "Beklenti"),
    "BEKFAIZ24": ("TP.PKAUO.S04.E.U", "24 ay sonrası politika faizi beklentisi", "A", "%", "Beklenti"),
    "BEKCARI": ("TP.PKAUO.S06.A.U", "Cari yıl cari denge beklentisi", "A", "mn USD", "Beklenti"),
    "BEKCARIGY": ("TP.PKAUO.S06.B.U", "Gelecek yıl cari denge beklentisi", "A", "mn USD", "Beklenti"),
}
# EVDS'nin geniş ekonomik gruplar (BEC) tablosundaki toplamlar bozuk: ihracatta 2017-07 ve 2024-10 eksik, ithalat TÜİK'in açıkladığı
# toplamı hiç tutmuyor. Faaliyet kolu (ISIC) tablosunun toplamı TÜİK bülteniyle aynıdır.
YERINE = {"evds:TP.IHRACATBEC.9999": "IHRACATT", "evds:TP.ITHALATBEC.9999": "ITHALATT"}
_kayitli = False


def kod(k: str) -> str:
    """Kısa adı seri koduna çevirir. Aynı ad kataloğa eklendiyse (config/seriler.csv) oradaki kullanılır."""
    global _kayitli
    if not series.CAT:
        series.load()
    if k in series.CAT:
        k = YERINE.get(series.CAT[k]["src"], k)
    if k in series.CAT or k not in EK:
        return k
    if not _kayitli:
        _kayitli = True
        for q, (c, ad, f, u, g) in EK.items():
            if q not in series.CAT:
                series.register(c, ad, f, u, g)
    return EK[k][0]


def _swapsiz() -> Seri:
    """Net rezerv eksi TCMB'nin yurt içi swap stoku (alım yönlü − satım yönlü). Swap verisi 2021'de başlar."""
    d, v = oku("REZNET")
    a, b = bars.asof(*oku(kod("SWAPAL")), 7), bars.asof(*oku(kod("SWAPSAT")), 7)
    q = [(x, y - a(x) + b(x)) for x, y in zip(d, v) if a(x) is not None and b(x) is not None]
    return [x for x, _ in q], [y for _, y in q]


def fiyat_hazirla(*syms: str) -> None:
    """Hiç inmemiş ya da altı saatten eski döviz, emtia, endeks ve kripto geçmişlerini arkada yeniler; ekran eldekiyle açılır."""
    now = time.time()
    for x in syms:
        r = inst.get(x)
        if not r or r["kind"] not in inst.WORLD or os.environ.get("BT_OFFLINE") == "1" or now - (mdb.val("SELECT fetched FROM kv WHERE k=?", "hist:" + x) or 0) < 6 * 3600 - 60:
            continue
        # bars.ensure aynı sembol için ekranı bekletmesin: yenileme bitene kadar, en çok 20 dakika, eldeki geçmiş taze sayılır
        mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "hist:" + x, now - 6 * 3600 + 1200)

        def al(x=x):
            bars.ensure(x, 0)
            _varlik.clear()
        arkada("fiyat:" + x, al)


def kapanis(sym: str, a: int = 0) -> Seri:
    """Günlük kapanışlar. Sembol daha kaydedilmemişse (yeni kurulum) hata yerine boş."""
    fiyat_hazirla(sym)
    if not inst.get(sym):
        return [], []
    h = bars.maybe(sym, a)
    return h["d"], h["c"]


def uzun(sym: str) -> dict:
    """En uzun fiyat geçmişi; sembol daha kaydedilmemişse boş."""
    return bars.long_hist(sym)[0] if inst.get(sym) else {"d": [], "c": []}


def gsyh12(usd: bool = False) -> Dict[int, float]:
    """Son dört çeyreğin cari GSYH toplamı, TL ya da dolar (her çeyrek kendi ortalama kuruyla): {son çeyreğin ilk günü: tutar}"""
    d, v = oku(kod("GSYHTL"))
    v = [x * 1e3 for x in v]
    if usd:
        kd, kv_ = kapanis("FX:USDTRY")
        o: Dict[int, List[float]] = {}
        for x, y in zip(kd, kv_):
            o.setdefault(sira(x, "C"), []).append(y)
        q = [(x, y / stats.mean(o[sira(x, "C")])) for x, y in zip(d, v) if o.get(sira(x, "C"))]
        d, v = [x for x, _ in q], [y for _, y in q]
    return {d[i]: sum(v[i - 3:i + 1]) for i in range(3, len(d)) if sira(d[i], "C") - sira(d[i - 3], "C") == 3}


def _oran(sid: str, kat: float, usd: bool) -> Seri:
    """12 aylık toplamın GSYH'ye oranı, çeyrek sonlarında."""
    d, v, _, _ = donustur(*oku(sid), "t", "A")
    m, g = dict(zip((x // 100 for x in d), v)), gsyh12(usd)
    q = [(x, m[ay_ekle(x // 100, 2)] * kat / y * 100) for x, y in sorted(g.items()) if ay_ekle(x // 100, 2) in m and y]
    return [x for x, _ in q], [y for _, y in q]


def _bol(a: str, b: str, kat: float = 1.0, bas: bool = False) -> Seri:
    """a ÷ b, aynı günlerde. bas: ilk değer 100."""
    d, v = oku(a)
    m = dict(zip(*oku(b)))
    q = [(x, y / m[x] * kat) for x, y in zip(d, v) if m.get(x)]
    k = 100 / q[0][1] if bas and q else 1.0
    return [x for x, _ in q], [y * k for _, y in q]


def _tl_payi() -> Seri:
    d, v = oku("MEVTL")
    m, k = dict(zip(*oku("MEVYP"))), bars.asof(*kapanis("FX:USDTRY"), 7)
    q = [(x, y / (y + m[x] * 1e3 * k(x)) * 100) for x, y in zip(d, v) if x in m and k(x)]
    return [x for x, _ in q], [y for _, y in q]


def _reel_toplam() -> Seri:
    """Aylık bütçe dengeleri son ayın TL'sine taşınıp 12 ay toplanır."""
    d, v = oku("BUTCE")
    ix = dict(zip((x // 100 for x in oku("TUFE")[0]), oku("TUFE")[1]))
    d, v, _, _ = donustur(d, v, "r", "A", "bin TL", lambda x: ix.get(x // 100))
    return donustur(d, v, "t", "A")[:2]


def _bilesik(k: str) -> Seri:
    d, v = oku(kod(k))
    return d, [series.effective(k, x) for x in v]


def _ticaret() -> Seri:
    d, v = oku(kod("IHRACAT"))
    m = dict(zip(*oku(kod("ITHALAT"))))
    q = [(x, y - m[x]) for x, y in zip(d, v) if x in m]
    return [x for x, _ in q], [y for _, y in q]


# Ekranda hesaplanan seriler: ad, frekans, birim, grup, kökleri, hesap, açıklama
SANAL = {
    "DISTIC": ("Dış ticaret dengesi", "A", "bin USD", "Dış denge", ("IHRACAT", "ITHALAT"), _ticaret, "İhracat eksi ithalat"),
    "DISTIC12": ("Dış ticaret dengesi, 12 aylık", "A", "bin USD", "Dış denge", ("IHRACAT", "ITHALAT"), lambda: donustur(*_ticaret(), "t", "A")[:2], ""),
    "REZSH": ("TCMB net rezerv, swap hariç", "I", "mn USD", "Rezerv", ("AB.DV", "AB.DY", "SWAPAL", "SWAPSAT"), _swapsiz, "Net rezervden TCMB'nin yurt içi swap stoku çıkarılır. Başka merkez bankalarıyla yapılan swaplar bu veride yoktur."),
    "APIFON.N": ("TCMB açık piyasa işlemleri", "I", "bin TL", "Rezerv", ("APIFON",), lambda: (oku("APIFON")[0], [-x for x in oku("APIFON")[1]]), "Analitik bilançodan, 1990'dan beri. Bilançoda yükümlülük olarak yazılır, işareti net fonlamayla aynı olsun diye çevrildi. Artı: TCMB piyasaya TL veriyor. Eksi: piyasadan TL çekiyor"),
    "CARICEK12": ("Altın ve enerji hariç cari denge, 12 aylık", "A", "mn USD", "Dış denge", ("CARICEK",), lambda: donustur(*oku(kod("CARICEK")), "t", "A")[:2], ""),
    "CARIGSYH": ("Cari denge, GSYH'ye oranı", "C", "%", "Dış denge", ("CARI", "GSYHTL"), lambda: _oran("CARI", 1e6, True), "12 aylık toplam ÷ son dört çeyreğin dolar GSYH'si (çeyrek ortalama kuruyla)"),
    "BUTCEGSYH": ("Bütçe dengesi, GSYH'ye oranı", "C", "%", "Bütçe", ("BUTCE", "GSYHTL"), lambda: _oran("BUTCE", 1e3, False), "12 aylık toplam ÷ son dört çeyreğin cari GSYH'si"),
    "BUTCEFDGSYH": ("Faiz dışı denge, GSYH'ye oranı", "C", "%", "Bütçe", ("BUTCEFD", "GSYHTL"), lambda: _oran("BUTCEFD", 1e3, False), "12 aylık toplam ÷ son dört çeyreğin cari GSYH'si"),
    "BUTCER": ("Bütçe dengesi, 12 aylık, bugünün parasıyla", "A", "bin TL", "Bütçe", ("BUTCE", "TUFE"), _reel_toplam, "Her ayın dengesi TÜFE ile son ayın TL'sine taşınıp toplanır"),
    "POLITIKA.B": ("Politika faizi, yıllık bileşik", "A", "%", "Faiz", ("POLITIKA",), lambda: _bilesik("POLITIKA"), "Bir haftalık repo her hafta yeniden yatırılırsa yıllık getirisi. TCMB'nin bileşik yayımladığı mevduat ve kredi faizleriyle bu oran kıyaslanır"),
    "TLREF.B": ("TLREF, yıllık bileşik", "I", "%", "Faiz", ("TLREF",), lambda: _bilesik("TLREF"), "Gecelik faiz her gün yeniden yatırılırsa yıllık getirisi"),
    "KONUTR": ("Reel konut fiyatı (Ocak 2010=100)", "A", "endeks", "Konut", ("KONUT", "TUFE"), lambda: _bol("KONUT", "TUFE", 1.0, True), "Konut fiyat endeksi ÷ TÜFE"),
    "MEVTLPAY": ("TL mevduatın toplam içindeki payı", "H", "%", "Bankacılık", ("MEVTL", "MEVYP"), _tl_payi, "Yabancı para mevduat o günün dolar kuruyla TL'ye çevrilir"),
    "KREDI13": ("Kredi büyümesi, 13 haftalık yıllıklandırılmış", "H", "%", "Bankacılık", ("KREDI",), lambda: donustur(*oku("KREDI"), "k", "H", "bin TL")[:2], "Kur artışı döviz kredilerini TL olarak büyütür; bu etki ayıklanmamıştır"),
    "TAKIPORAN": ("Tüketici kredilerinde takip oranı", "H", "%", "Bankacılık", ("TAKIP", "KREDI.T"), lambda: _bol("TAKIP", "KREDI.T", 100.0), "Takipteki tüketici kredileri ÷ tüketici kredileri"),
}


def kokler(ks: Iterable[str]) -> List[str]:
    """Hesaplanan serileri köklerine açar; hazirla'ya verilir."""
    return [kod(x) for k in ks for x in (SANAL[k][4] if k in SANAL else (k,))]


def bilgi(sid: str) -> dict:
    """Seri künyesi: id, name, freq, unit, grp, src, note"""
    if sid in SANAL:
        ad, f, u, g, _, _, n = SANAL[sid]
        return {"id": sid, "name": ad, "freq": f, "unit": u, "grp": g, "src": "=" + "; ".join(SANAL[sid][4]), "note": n}
    sid = kod(sid)
    s = dict(series.info(sid))
    for c, ad, f, u, g in EK.values():
        if c == sid:
            s.update(name=ad, freq=f, unit=u, grp=g)
    return s


def veri(k: str, start: int = 0) -> Seri:
    """Katalog, ek ya da hesaplanan seri; ağı beklemez."""
    if k not in SANAL:
        return oku(kod(k), start)
    q = _bellek.get(("sanal", k))
    if not q or time.time() - q[0] > 20:
        q = _bellek[("sanal", k)] = (time.time(), SANAL[k][5]())
    d, v = q[1]
    i = bisect_left(d, start) if start else 0
    return d[i:], v[i:]


# --- TÜFE sepetinin verisi ---
GRUPLAR = (("01", "Gıda ve alkolsüz içecekler"), ("02", "Alkollü içecekler ve tütün"), ("03", "Giyim ve ayakkabı"), ("04", "Konut, su, elektrik, gaz"), ("05", "Mobilya ve ev eşyası"), ("06", "Sağlık"), ("07", "Ulaştırma"), ("08", "Bilgi ve iletişim"), ("09", "Eğlence, spor, kültür"),
           ("10", "Eğitim"), ("11", "Lokanta ve konaklama"), ("12", "Sigorta ve finansal hizmetler"), ("13", "Kişisel bakım ve çeşitli"))


def _sepet() -> dict:
    """13 ana grubun endeksi ve yıllık ağırlıkları: {ix: {01: {202611: 145.2}}, w: {01: {2026: 0.24}}}"""
    ks = [k for k, _ in GRUPLAR]
    son = tr.ymd(cal.today())
    ix = evds.series(["TP.TUKFIY2025.GENEL"] + [f"TP.TUKFIY2025.{k}" for k in ks], 20041201, son, "A")
    w = evds.series([f"TP.TUKFIYAGRLK.{k}" for k in ks], 20050101, son, "Y")
    ad = lambda c: c.rsplit(".", 1)[-1]
    return {"ix": {ad(c): {str(d // 100): x for d, x in v} for c, v in ix.items()}, "w": {ad(c): {str(d // 10000): x / 100 for d, x in v} for c, v in w.items()}}


def _maddeler() -> dict:
    """Yaklaşık 190 alt maddenin fiyat endeksinden yayılım ve son ayın en çok artan, düşen maddeleri."""
    g = [x for x in evds.group("bie_tukfiy2025") if re.match(r"^TP\.TUKFIY2025\.\d{4,5}$", x["code"])]
    uc = [x for x in g if not any(y["code"] != x["code"] and y["code"].startswith(x["code"]) for y in g)]
    v = evds.series([x["code"] for x in uc], 20150101, tr.ymd(cal.today()), "A")
    ix = {c: {d // 100: x for d, x in q} for c, q in v.items() if q}
    son = max(max(q) for q in ix.values())
    y = [z for z in (yayilim(ix, ay_ekle(201502, i)) for i in range((son // 100 - 2015) * 12 + son % 100 - 1)) if z]
    ad = {x["code"]: madde_adi(x["name"]) for x in uc}
    m = [[ad[c], (q[son] / q[ay_ekle(son, -1)] - 1) * 100, (q[son] / q[son - 100] - 1) * 100 if q.get(son - 100) else None] for c, q in ix.items() if q.get(son) and q.get(ay_ekle(son, -1))]
    return {"ym": son, "yay": y, "madde": sorted(m, key=lambda t: -t[1])}


def madde_adi(s: str) -> str:
    """'01113. Ekmek Ve Unlu Mamuller' → 'Ekmek ve unlu mamuller'"""
    s = re.sub(r"^[\d.]+\s*", "", s or "").strip()
    q = " ".join(x if len(x) > 1 and x.isupper() else tr.lower(x) for x in s.split())
    return tr.upper(q[:1]) + q[1:]


def sepet() -> Tuple[Optional[dict], Optional[dict]]:
    """(ana gruplar, maddeler). Hazır değilse None gelir ve arkada alınır."""
    a, _ = _elde("makro:sepet", 12 * 3600, _sepet, "TÜİK", ilk=False)
    b, _ = _elde("makro:madde", 24 * 3600, _maddeler, "TÜİK", ilk=False)
    if a:
        a = {q: {k: {int(x): y for x, y in v.items()} for k, v in a[q].items()} for q in ("ix", "w")}
    return a, b


# --- serbest kod çözümü (SERI ekranı) ---------------------------------------------------------------------------------------------------------
BIRIM_IPUCU = ((r"exchange rate|to one|to u\.s\. dollar", ""), (r"yield|percent|unemployment rate|funds rate|interest rate|mortgage average|treasury constant|inflation rate", "%"), (r"\bindex\b", "endeks"), (r"\(%|%\)|yüzde|oran[ıi]|faiz", "%"), (r"milyar (abd )?dolar", "mr USD"), (r"milyon (abd )?dolar|mn (usd|abd)", "mn USD"), (r"bin (abd )?dolar", "bin USD"), (r"milyar tl|milyar türk", "mr TL"), (r"milyon tl|milyon türk", "mn TL"), (r"bin tl|bin türk", "bin TL"), (r"endeks", "endeks"), (r"adet|sayısı", "adet"))


def birim_tahmin(ad: str) -> str:
    """Seri adından birim; emin olunamazsa boş."""
    t = tr.lower(ad or "")
    return next((u for r, u in BIRIM_IPUCU if re.search(r, t)), "")


def _norm(t: str) -> str:
    return tr.upper(t.strip()).translate(str.maketrans("İŞĞÜÖÇ", "ISGUOC"))


def coz(t: str) -> dict:
    """Yazılan kod → {kod, ad, birim, f, cmd, al}. Katalog, TP.*, FRED.*, WB.*, IMF.*, piyasa sembolü ya da ifade olabilir."""
    t = (t or "").strip()
    k = _norm(t)
    if not series.CAT:
        series.load()
    if k in SANAL or k in EK or k in series.CAT:
        s = bilgi(k)
        return {"kod": k if k in SANAL else s["id"], "ad": s["name"], "birim": s["unit"], "f": s["freq"], "cmd": f"MAC {k}", "al": lambda a=0: _al(k, a), "not": s["note"]}
    if re.match(r"^(TP|FRED|WB|IMF)\.[\w.]+$", k):
        return _dis(k)
    if expr.is_expr(t):
        ns = expr.symbols(expr.parse(k))
        makro = any(n in series.CAT or n.startswith("TP.") for n in ns)
        f = max((series.info(n)["freq"] if n in series.CAT or n.startswith("TP.") else "I" for n in ns), key=lambda x: SIKLIK[x]) if ns else "I"
        us = {series.info(n)["unit"] for n in ns if n in series.CAT} if makro else set()
        u = us.pop() if len(us) == 1 and not re.search(r"[*/]", t) else ""

        def al(a=0):
            d, v = series._derived({"src": "=" + k}) if makro else bars.closes(k, a, adj="split")
            i = bisect_left(d, a)
            return d[i:], v[i:]
        return {"kod": k, "ad": t, "birim": u, "f": f, "cmd": "", "al": al, "not": "İfade"}
    r = inst.find(t)
    if r and r["kind"] == "MAC":
        return coz(r["code"])
    if r:
        u = "%" if r["kind"] == "RT" else {"TRY": "TL"}.get(r["ccy"], r["ccy"]) if r["kind"] not in ("IDX", "W") else "endeks"
        return {"kod": r["sym"], "ad": r["name"] or r["code"], "birim": u, "f": "I", "cmd": f"{r['sym']} DES", "al": lambda a=0: _piyasa(r["sym"], a), "not": "Kapanış; hissede bölünme ve temettü düzeltilmiş" if r["kind"] in ("EQ", "ETF") else ""}
    if re.match(r"^[A-Z][A-Z0-9]{2,24}$", k):                 # "FRED DGS10" yazımı
        try:
            return _dis("FRED." + k)
        except (FetchError, UserError):
            pass
    r = inst.guess(t, ("MAC",))                               # adının bir parçası, seçili dilde de: "tüketici güven", "retail sales"
    if r:
        return coz(r["code"])
    ben = [s["id"] for s in series.CAT.values() if tr.fold(t) in tr.fold(s["name"])][:5]
    raise UserError(f"“{t}” serisi bulunamadı", 404, "Şunlar olabilir: " + ", ".join(ben) if ben else "Kodları EVDS ekranında arayabilirsin.")


def _al(k: str, a: int = 0) -> Seri:
    """Seriyi verir. Depoda hiç yoksa kaynaktan bekler, bayatsa eldekini verip arkada yeniler."""
    ks = kokler([k])
    for x in ks:
        for b in tabanlar(x):
            if not mdb.val("SELECT last_d FROM series WHERE id=?", b):
                series.ensure(b)
    hazirla(ks)
    return veri(k, a)


def _piyasa(sym: str, a: int) -> Seri:
    h, _ = bars.long_hist(sym, a, adj="all")
    q = [(x, y) for x, y in zip(h["d"], h["c"]) if y is not None]
    return [x for x, _ in q], [y for _, y in q]


def _yillik_al(k: str, a: int = 0) -> Seri:
    """IMF ya da Dünya Bankası serisi; kaynakta olmayan kod, biçim hatası gibi görünmesin."""
    try:
        return series.get(k, a)
    except FetchError as e:
        if "Invalid value" in e.message() or "yanıtı boş" in e.message():
            raise UserError(f"{'IMF' if k[0] == 'I' else 'Dünya Bankası'} verisinde “{k.split('.', 1)[1]}” yok", 404, "Yazım: SERI WB.TUR.NY.GDP.PCAP.CD · SERI IMF.TUR.NGDP_RPCH")
        raise


def _wb_ad(g: str) -> str:
    """Dünya Bankası göstergesinin özgün adı; alınamazsa kodu."""
    try:
        v, _ = cache.get("wbad:" + g, 365 * 86400, lambda: fetch("worldbank", f"https://api.worldbank.org/v2/indicator/{g}", params={"format": "json"}, expect="json", timeout=15, retries=0).json()[1][0]["name"], src="Dünya Bankası")
        return re.sub(r"\s+", " ", str(v)).strip() or g
    except (FetchError, LookupError, TypeError):
        return g


def _dis(k: str) -> dict:
    """Katalog dışı kaynak kodu. İlk kullanımda adı ve frekansı öğrenilip kaydedilir."""
    r = mdb.row("SELECT * FROM series WHERE id=?", k)
    ad = (r or {}).get("name") or ""
    if not r or ad in ("", k, k[5:]):
        if k.startswith("TP."):
            x = next((q for q in evds_ara(k)["seriler"] if q["code"] == k), None)
            if x is None:
                raise UserError(f"EVDS'te “{k}” kodlu seri yok", 404, "Kodu EVDS ekranında arayabilirsin.")
            series.register(k, x["name"], x["freq"], birim_tahmin(x["name"]), "EVDS")
        elif k.startswith("FRED."):
            d, _ = series.get(k)
            try:
                ad = world.fred_info(k[5:])
            except FetchError:
                ad = "FRED " + k[5:]
            series.register(k, ad, frekans(d), birim_tahmin(ad), "FRED")
        r = mdb.row("SELECT * FROM series WHERE id=?", k)
    s = series.info(k)
    if k[:3] in ("WB.", "IMF"):
        u, _, g = k.split(".", 1)[1].partition(".")
        ad = IMF[g][0] if g in IMF else WB[g][0] if g in WB else _wb_ad(g) if k[0] == "W" else g
        return {"kod": k, "ad": f"{ad}, {ULKE.get(u, u)}", "birim": IMF[g][2] if g in IMF else WB[g][1] if g in WB else "%" if g.endswith((".ZG", ".ZS")) else birim_tahmin(ad), "f": "Y", "cmd": f"ECST {u}", "al": lambda a=0: _yillik_al(k, a), "not": "IMF öngörüleri dahil" if k[0] == "I" else ""}
    return {"kod": k, "ad": s["name"], "birim": s["unit"] or "", "f": s["freq"], "cmd": f"MAC {k}", "al": lambda a=0: _al(k, a), "not": ""}


# --- EVDS sitesinin arama ucu ------------------------------------------------------------------------------------------------------------------------
def evds_ara(q: str) -> dict:
    """EVDS'nin kendi araması: {gruplar: [{code,name,freq,arsiv}], seriler: [{code,name,freq,grup,arsiv}]}"""
    v = fetch("evds", evds.BASE + "searchResults?searchVal=" + urllib.parse.quote(q), expect="json", timeout=30).json()
    ad = lambda s: re.sub(r"\s+", " ", s or "").replace("(Arşiv)", "").strip()
    g = [{"code": x["dataGroupCode"], "name": ad(x.get("dataGroupType")), "freq": evds.freq_code(x.get("frequencyStr")), "arsiv": int(x.get("isArchive") or 0)} for x in v.get("veriGruplari") or []]
    s = [{"code": x["serieCode"], "name": ad(x.get("serieName")), "freq": evds.freq_code(x.get("frequencyStr")), "grup": x.get("dataGroupCode") or "", "arsiv": int((x.get("dataGroup") or {}).get("isArchive") or 0)} for x in v.get("seriler") or []]
    return {"gruplar": g, "seriler": s}


# --- ülkeler -------------------------------------------------------------------------------------------------------------------------------------------------
ULKE = dict(x.split(" ", 1) for x in """ABW Aruba|AFG Afganistan|AGO Angola|ALB Arnavutluk|AND Andorra|ARE Birleşik Arap Emirlikleri|ARG Arjantin|ARM Ermenistan|ATG Antigua ve Barbuda|AUS Avustralya|AUT Avusturya|AZE Azerbaycan|BDI Burundi|BEL Belçika|BEN Benin|BFA Burkina Faso|BGD Bangladeş|BGR Bulgaristan|BHR Bahreyn|BHS Bahamalar|BIH Bosna-Hersek|BLR Belarus|BLZ Belize|BOL Bolivya|BRA Brezilya|BRB Barbados|BRN Brunei|BTN Butan|BWA Botsvana|CAF Orta Afrika Cumhuriyeti|CAN Kanada|CHE İsviçre|CHL Şili|CHN Çin|CIV Fildişi Sahili|CMR Kamerun|COD Kongo Demokratik Cumhuriyeti|COG Kongo Cumhuriyeti|COL Kolombiya|COM Komorlar|CPV Yeşil Burun Adaları|CRI Kosta Rika|CYP Kıbrıs Cumhuriyeti|CZE Çekya|DEU Almanya|DJI Cibuti|DMA Dominika|DNK Danimarka|DOM Dominik Cumhuriyeti|DZA Cezayir|ECU Ekvador|EGY Mısır|ERI Eritre|ESP İspanya|EST Estonya|ETH Etiyopya|FIN Finlandiya|FJI Fiji|FRA Fransa|FSM Mikronezya|GAB Gabon|GBR İngiltere|GEO Gürcistan|GHA Gana|GIN Gine|GMB Gambiya|GNB Gine-Bissau|GNQ Ekvator Ginesi|GRC Yunanistan|GRD Grenada|GTM Guatemala|GUY Guyana|HKG Hong Kong|HND Honduras|HRV Hırvatistan|HTI Haiti|HUN Macaristan|IDN Endonezya|IND Hindistan|IRL İrlanda|IRN İran|IRQ Irak|ISL İzlanda|ISR İsrail|ITA İtalya|JAM Jamaika|JOR Ürdün|JPN Japonya|KAZ Kazakistan|KEN Kenya|KGZ Kırgızistan|KHM Kamboçya|KIR Kiribati|KNA Saint Kitts ve Nevis|KOR Güney Kore|KWT Kuveyt|LAO Laos|LBN Lübnan|LBR Liberya|LBY Libya|LCA Saint Lucia|LIE Lihtenştayn|LKA Sri Lanka|LSO Lesotho|LTU Litvanya|LUX Lüksemburg|LVA Letonya|MAC Makao|MAR Fas|MDA Moldova|MDG Madagaskar|MDV Maldivler|MEX Meksika|MHL Marshall Adaları|MKD Kuzey Makedonya|MLI Mali|MLT Malta|MMR Myanmar|MNE Karadağ|MNG Moğolistan|MOZ Mozambik|MRT Moritanya|MUS Mauritius|MWI Malavi|MYS Malezya|NAM Namibya|NER Nijer|NGA Nijerya|NIC Nikaragua|NLD Hollanda|NOR Norveç|NPL Nepal|NRU Nauru|NZL Yeni Zelanda|OMN Umman|PAK Pakistan|PAN Panama|PER Peru|PHL Filipinler|PLW Palau|PNG Papua Yeni Gine|POL Polonya|PRI Porto Riko|PRT Portekiz|PRY Paraguay|QAT Katar|ROU Romanya|RUS Rusya|RWA Ruanda|SAU Suudi Arabistan|SDN Sudan|SEN Senegal|SGP Singapur|SLB Solomon Adaları|SLE Sierra Leone|SLV El Salvador|SMR San Marino|SOM Somali|SRB Sırbistan|SSD Güney Sudan|STP Sao Tome ve Principe|SUR Surinam|SVK Slovakya|SVN Slovenya|SWE İsveç|SWZ Esvatini|SYC Seyşeller|SYR Suriye|TCD Çad|TGO Togo|THA Tayland|TJK Tacikistan|TKM Türkmenistan|TLS Doğu Timor|TON Tonga|TTO Trinidad ve Tobago|TUN Tunus|TUR Türkiye|TUV Tuvalu|TWN Tayvan|TZA Tanzanya|UGA Uganda|UKR Ukrayna|URY Uruguay|USA ABD|UVK Kosova|UZB Özbekistan|VCT Saint Vincent ve Grenadinler|VEN Venezuela|VNM Vietnam|VUT Vanuatu|WBG Batı Şeria ve Gazze|WSM Samoa|YEM Yemen|ZAF Güney Afrika|ZMB Zambiya|ZWE Zimbabve""".split("|"))
BOLGE = {"WEOWORLD": "Dünya", "ADVEC": "Gelişmiş ekonomiler", "OEMDC": "Gelişen ekonomiler", "EURO": "Avro Bölgesi", "EU": "Avrupa Birliği"}
G20 = "ARG AUS BRA CAN CHN DEU FRA GBR IDN IND ITA JPN KOR MEX RUS SAU TUR USA ZAF".split()
EMSAL = "TUR ARG BRA CHL CHN COL CZE EGY HUN IDN IND KAZ KOR MAR MEX MYS PAK PER PHL POL ROU THA UKR VNM ZAF".split()
AVRUPA = "TUR ALB AUT BEL BGR BIH CHE CZE DEU DNK ESP EST FIN FRA GBR GRC HRV HUN IRL ISL ITA LTU LUX LVA MDA MKD MNE NLD NOR POL PRT ROU SRB SVK SVN SWE UKR".split()
GRUP = {"g": ("G20 ve gelişenler", list(dict.fromkeys(G20 + EMSAL))), "e": ("Gelişen emsaller", EMSAL), "a": ("Avrupa", AVRUPA), "t": ("Bütün ülkeler", list(ULKE))}
# IMF göstergesi: ad, kısa ad, birim, ekran biçimi
IMF = {
    "NGDP_RPCH": ("Reel büyüme", "Büyüme", "%", "pct"), "PCPIEPCH": ("Enflasyon, yıl sonu", "Enflasyon", "%", "pc"), "PCPIPCH": ("Enflasyon, yıl ortalaması", "Enflasyon, ort.", "%", "pc"), "LUR": ("İşsizlik oranı", "İşsizlik", "%", "pc"),
    "GGXWDG_NGDP": ("Kamu borcu, GSYH'ye oranı", "Kamu borcu", "%", "pc"), "GGXCNL_NGDP": ("Bütçe dengesi, GSYH'ye oranı", "Bütçe dengesi", "%", "pct"), "BCA_NGDPD": ("Cari denge, GSYH'ye oranı", "Cari denge", "%", "pct"),
    "NGDPDPC": ("Kişi başı gelir, dolar", "Kişi başı gelir, $", "USD", "n0"), "PPPPC": ("Kişi başı gelir, satın alma gücüne göre, dolar", "Kişi başı, SAGP $", "USD", "n0"), "NGDPD": ("GSYH, milyar dolar", "GSYH, mr $", "mr USD", "n0"), "LP": ("Nüfus, milyon", "Nüfus, mn", "mn kişi", "n1"),
}
# Dünya Bankası göstergesi: ad, birim, ekran biçimi
WB = {
    "NE.EXP.GNFS.ZS": ("Mal ve hizmet ihracatı, GSYH'ye oranı", "%", "pc"), "NE.IMP.GNFS.ZS": ("Mal ve hizmet ithalatı, GSYH'ye oranı", "%", "pc"), "NE.GDI.FTOT.ZS": ("Sabit sermaye yatırımı, GSYH'ye oranı", "%", "pc"), "NY.GNS.ICTR.ZS": ("Brüt tasarruf, GSYH'ye oranı", "%", "pc"),
    "BX.KLT.DINV.WD.GD.ZS": ("Doğrudan yabancı yatırım girişi, GSYH'ye oranı", "%", "pc"), "FS.AST.PRVT.GD.ZS": ("Özel sektöre açılan kredi, GSYH'ye oranı", "%", "pc"), "FI.RES.TOTL.MO": ("Rezervin karşıladığı ithalat, ay", "ay", "n1"), "DT.DOD.DECT.GN.ZS": ("Dış borç, milli gelire oranı", "%", "pc"),
    "NV.IND.MANF.ZS": ("İmalat sanayinin GSYH'deki payı", "%", "pc"), "SL.TLF.CACT.ZS": ("İşgücüne katılım oranı (15+)", "%", "pc"), "SI.POV.GINI": ("Gelir eşitsizliği (Gini)", "", "n1"), "SP.POP.65UP.TO.ZS": ("65 yaş üstü nüfus payı", "%", "pc"),
}


def ulke_bul(t: str) -> Optional[str]:
    """'TUR', 'Türkiye', 'turkiye', 'guney kore' → ISO kodu"""
    k = _norm(t)
    if k in ULKE:
        return k
    f = tr.fold(t)
    es = {"almanya": "DEU", "amerika": "USA", "birlesik krallik": "GBR", "guney kore": "KOR", "kore": "KOR", "turkiye": "TUR", "bae": "ARE"}
    if f in es:
        return es[f]
    return next((c for c, a in ULKE.items() if tr.fold(a) == f), None) or (next((c for c, a in ULKE.items() if tr.fold(a).startswith(f)), None) if len(f) > 2 else None)


def imf(ind: str) -> Dict[str, Dict[int, float]]:
    """Göstergenin bütün ülkeler ve yıllardaki değerleri, tahminlerle: {TUR: {2026: 2.7}}. Bir hafta önbellekte kalır."""
    v, m = cache.get("imf:" + ind, 7 * 86400, lambda: world.imf(ind), src="IMF WEO")
    out = {}
    for u, q in v.items():
        out[u] = {int(y): float(x) for y, x in q.items() if x is not None}
    return out


_imf: Dict[str, tuple] = {}


def imf_hepsi(inds: Sequence[str], sure: float = 3.0) -> Tuple[Dict[str, Dict[str, Dict[int, float]]], List[str]]:
    """Birkaç gösterge birlikte: ({gösterge: {ülke: {yıl: değer}}}, henüz gelmeyenler). Kayıtlısı hemen gelir ve süresi
    geçtiyse arkada yenilenir; ilk indirme en çok `sure` saniye beklenir, kalanı arkada sürer ve ekranı yeniletir."""
    say = lambda i: mdb.val("SELECT fetched FROM kv WHERE k=?", "imf:" + i)

    def oku_(i):
        z, q = say(i), _imf.get(i)
        if not z:
            return None
        if not q or q[0] != z:
            q = _imf[i] = (z, {u: {int(y): float(x) for y, x in w.items() if x is not None} for u, w in (cache.read("imf:" + i) or ({},))[0].items()})
        return q[1]
    eksik = [i for i in inds if not say(i)]
    eski = [i for i in inds if i not in eksik and time.time() - say(i) > 7 * 86400]
    if os.environ.get("BT_OFFLINE") != "1":
        for i in eski + eksik:
            arkada("imf:" + i, lambda i=i: imf(i) and None)
        son = time.time() + sure
        while eksik and time.time() < son and any("imf:" + i in _sirada for i in eksik):
            time.sleep(0.1)
            eksik = [i for i in eksik if not say(i)]
    out = {i: oku_(i) for i in inds}
    return {i: v for i, v in out.items() if v}, [i for i in inds if not out[i]]


def wb(ulke: str) -> Optional[dict]:
    """Ülkenin Dünya Bankası göstergeleri: {gösterge: [[yıl, değer]]}. On iki ayrı istek gerektiği için arkada alınır; hazır değilse None."""
    k = "wb:" + ulke
    hit = cache.read(k)
    if (hit is None or time.time() - hit[1] > 30 * 86400) and os.environ.get("BT_OFFLINE") != "1":
        def al():
            v = {}
            for g in WB:
                try:
                    v[g] = [[y, x] for y, x in world.worldbank(ulke, g, 40)]
                except FetchError as e:
                    log.info("Dünya Bankası %s %s: %s", ulke, g, e)
            if len(v) < len(WB) // 2:
                return False
            cache.write(k, v, "Dünya Bankası")
        arkada(k, al)
    return hit[0] if hit else None


# --- takvim sözlüğü ve resmî takvimler ----------------------------------------------------------------------------------------------------------------------------------
_soz: Dict[str, object] = {}


def sozluk() -> dict:
    """config/takvim.csv: {olay: {İngilizce: Türkçe}, abd: {başlık: (FRED, dönüşüm, gecikme, çarpan)}, yayin: {bülten: [...]}, gun: [...]}"""
    p = paths.CONFIG / "takvim.csv"
    t = p.stat().st_mtime
    if _soz.get("t") != t:
        o: dict = {"olay": {}, "abd": {}, "yayin": {}, "gun": []}
        with open(p, encoding="utf-8") as f:
            for r in csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";"):
                r = [x.strip() for x in r]
                if r[0] == "olay":
                    o["olay"][r[1]] = r[2]
                elif r[0] == "abd":
                    o["abd"][r[1]] = (r[2], r[3], int(r[4]), float(r[5]))
                elif r[0] == "yayin":
                    o["yayin"].setdefault(r[1], []).append({"ad": r[2], "onem": int(r[3]), "seri": r[4] if len(r) > 4 else "", "bek": r[5] if len(r) > 5 else ""})
                elif r[0] == "gun":
                    o["gun"].append((int(r[1]), r[2], int(r[3]), r[4] if len(r) > 4 else ""))
        _soz.update(t=t, o=o)
    return _soz["o"]


RIP = "https://www.resmiistatistik.gov.tr/Home/GetTakvimHaberBulteniListesi"
PPK = "https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Duyurular/Takvim"


def rip(yil: int) -> List[list]:
    """Ulusal Veri Yayımlama Takvimi (Resmî İstatistik Programı): [[zaman, kurum, bülten, dönem, bağlantı]]. Her iş günü yinelenen bültenler dışarıda."""
    v = fetch("rip", RIP, params={"dilId": 1, "yil": yil}, expect="json", timeout=45, retries=1).json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, "Yayın takvimi liste değil")
    out, say = [], {}
    for x in v:
        a = re.sub(r"\s+", " ", x.get("Adi") or "").strip()
        k = x.get("SorumluKisaAd") or ""
        if x.get("GTarih") and a:
            out.append([x["GTarih"][:16], k, a, (x.get("Donemi") or "").strip(), x.get("Link") or ""])
            say[(k, a)] = say.get((k, a), 0) + 1
    return sorted(r for r in out if say[(r[1], r[2])] < 100)


def ppk_takvim() -> List[list]:
    """TCMB'nin yayımladığı toplantı ve rapor takvimi: [[gün, tür]]"""
    for t in htmlx.tables(fetch("tcmb.makro", PPK, expect="html", retries=0, timeout=30).text()):
        if t["rows"] and "Toplantı Kararı" in " ".join(t["rows"][0]):
            ad = t["rows"][0]
            out = [[g, ad[i].strip()] for r in t["rows"][1:] for i, c in enumerate(r) if i < len(ad) for g in [tarih_tr(c)] if g]
            if len(out) >= 8:
                return sorted(out)
    raise FetchError(errors.CONTRACT, "TCMB takvim tablosu bulunamadı")


def anket_takvimi(yil: int) -> List[list]:
    """EVDS veri takviminden TCMB anketleri: [[zaman, veri grubu, dönem]]"""
    v = fetch("evds", evds.BASE + "calendar/yillikYayinlar", expect="json", timeout=30, retries=1).json()
    return sorted([x["tarih"], x["yayinBilgi"]["veriGrubuKodu"], x.get("donem") or ""] for x in v if (x.get("yayinBilgi") or {}).get("veriGrubuKodu") in ("bie_pkauo", "bie_enfbek") and str(x.get("tarih", ""))[:4] == str(yil))


_olmadi: Dict[str, Tuple[float, str]] = {}
ALINIYOR = "alınıyor"


def _elde(k: str, ttl: float, f: Callable, src: str, ilk: bool = True) -> Tuple[Optional[list], str]:
    """Önbellekteki değer; süresi geçtiyse arkada yenilenir. Hiç yoksa beklenir; ilk=False ise ekran beklemez, arkada alınır. Dönen: (değer, sorun)."""
    def al():
        try:
            cache.write(k, f(), src)
        except FetchError as e:
            _olmadi[k] = (time.time(), e.message())
            bus.publish("snap", {"key": k})
            raise
    try:
        if not ilk and cache.read(k) is None:
            if os.environ.get("BT_OFFLINE") == "1":
                return None, "çevrimdışı kip açık, bu veri kayıtlı değil"
            t, neden = _olmadi.get(k, (0, ""))
            if time.time() - t < 600:                        # az önce olmadı: kaynağı yorma, nedenini söyle
                return None, neden
            arkada(k, al)
            return None, ALINIYOR
        v, m = cache.get(k, ttl, f, src=src)
        return v, m.get("note") or ""
    except FetchError as e:
        return None, e.message()


def tr_takvim(a: int, b: int, hepsi: bool = False, bekle: bool = True) -> Tuple[List[dict], List[str]]:
    """a–b günleri arasındaki Türkiye yayınları (ikisi dahil), zaman sırasıyla. hepsi: sözlükte olmayan bültenler de gelir. bekle=False: ilk indirme arkada yapılır. Dönen: (olaylar, sorunlar)."""
    s, out, sorun = sozluk(), [], []
    ts = lambda t: dt.datetime.strptime(t.replace("T", " ")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=cal.TZ).timestamp()
    for y in range(a // 10000, b // 10000 + 1):
        v, h = _elde(f"rip:{y}", 86400 if y >= cal.today() // 10000 else 120 * 86400, lambda y=y: rip(y), "Resmî İstatistik Programı", bekle)
        if v is None:
            sorun.append(f"{y} yılının resmî yayın takvimi alınıyor; gelince ekran yenilenir." if h == ALINIYOR else f"Resmî yayın takvimi okunamadı: {h}")
        elif not v:
            sorun.append(f"{y} yılının resmî veri yayımlama takvimi henüz yayımlanmamış.")
        for t, kurum, ad, donem, url in v or []:
            g = tr.ymd(t[:10])
            if not a <= g <= b:
                continue
            q = s["yayin"].get(ad)
            if q is None and not (hepsi and kurum in ("TÜİK", "TCMB", "HMB", "BDDK", "KTB")):
                continue
            for x in q or [{"ad": re.sub(r"\s*\(.*\)$", "", ad), "onem": 1, "seri": "", "bek": "", "tam": ad}]:
                out.append(dict(x, ts=ts(t), d=g, kurum=kurum, donem=donem_adi(donem), url=url, saat=True))
    for y in range(a // 10000 - (a % 10000 < 200), b // 10000 + 1):      # ocakta geçerli beklenti, önceki yılın son anketindendir
        if y < cal.today() // 10000:                          # kaynak yalnız içinde bulunulan yılı verir; geçmiş yıl önceden kaydedildiyse vardır
            v = (cache.read(f"anket:{y}") or [None])[0]
        else:
            v, _ = _elde(f"anket:{y}", 7 * 86400, lambda y=y: anket_takvimi(y), "TCMB EVDS", ilk=False)
        for t, grup, donem in v or []:
            g = tr.ymd(t[:10])
            for x in s["yayin"].get(grup, []) if a <= g <= b else []:
                z = donem_gunu(donem)                         # "Ara.26" → "Aralık 2026"
                out.append(dict(x, ts=ts(t), d=g, kurum="TCMB", donem=tr.month(z // 100) if z else donem, url="", saat=True))
    v, _ = _elde("tcmb:takvim", 14 * 86400, ppk_takvim, "TCMB", ilk=False)
    tur = {tr.fold(ad): (kisa, onem, seri) for ad, kisa, onem, seri in TCMB_TUR}
    gun = {(g, ad): (onem, seri) for g, ad, onem, seri in s["gun"]}
    ilk = min([g for g, *_ in s["gun"]] + ([v[0][0]] if v else []), default=0)
    if ilk and a < ilk // 100 * 100:
        sorun.append(f"TCMB faiz kararı ve rapor günleri {tr.month(ilk // 100)} öncesi için kayıtlı değil.")
    if v:                                                    # canlı takvim, kapsadığı dönemde dosyadakinin yerini alır
        gun = {k: x for k, x in gun.items() if not v[0][0] <= k[0] <= v[-1][0]}
    for g, ad in v or []:
        x = tur.get(tr.fold(ad))
        if x:
            gun[(g, x[0])] = x[1:]
    for (g, ad), (onem, seri) in gun.items():
        if a <= g <= b:
            out.append({"ad": ad, "onem": onem, "seri": seri, "bek": "BEKFAIZ1" if seri == "POLITIKA" else "", "ts": ts(tr.iso(g) + " 00:00"), "d": g, "kurum": "TCMB", "donem": "", "url": PPK, "saat": False})
    return sorted(out, key=lambda x: (x["d"], x["ts"], -x["onem"], x["ad"])), sorun


TCMB_TUR = (("Para Politikası Kurulu Toplantı Kararı", "Para Politikası Kurulu faiz kararı", 3, "POLITIKA"), ("Para Politikası Kurulu Toplantı Özeti", "Para Politikası Kurulu toplantı özeti", 1, ""), ("Enflasyon Raporu", "TCMB Enflasyon Raporu", 3, ""), ("Finansal İstikrar Raporu", "TCMB Finansal İstikrar Raporu", 1, ""))


def donem_degeri(sid: str, donem: str) -> Tuple[Optional[float], Optional[float], Optional[int]]:
    """Bültenin dönemine ait değer ve bir önceki gözlem: (değer, önceki, gün). Değer henüz seriye girmediyse None."""
    d, v = veri(sid)
    if not d:
        return None, None, None
    f = bilgi(sid)["freq"]
    g = donem_gunu(donem, f)
    if g is None:
        return None, None, None
    i = bisect_left(d, g)
    if f == "H" and i > 0 and (i == len(d) or d[i] != g) and abs((tr.to_date(d[i - 1]) - tr.to_date(g)).days) <= 3:
        i -= 1
    if i < len(d) and (d[i] == g or f == "H" and abs((tr.to_date(d[i]) - tr.to_date(g)).days) <= 3):
        return v[i], v[i - 1] if i else None, d[i]
    return None, v[i - 1] if i else None, g


def anket_once(t: float, sid: str) -> Optional[float]:
    """`t` anından önce yayımlanan son Piyasa Katılımcıları Anketi'nin `sid` değeri. Anketin yayın günü bilinmiyorsa None."""
    y, son = dt.datetime.fromtimestamp(t, cal.TZ).year, None
    for a in (y - 1, y):
        r = cache.read(f"anket:{a}")
        for z, grup, donem in (r[0] if r else []):
            if grup == "bie_pkauo" and dt.datetime.strptime(z.replace("T", " ")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=cal.TZ).timestamp() < t:
                son = donem_gunu(donem) or son
    return dict(zip(*veri(sid))).get(son) if son else None


def tr_deger(x: dict) -> dict:
    """Türkiye yayınının sayıları: {a: gerçekleşen, p: önceki, b: anket beklentisi, u: birim}. Seriye henüz girmeyen değer None kalır."""
    k = x["seri"]
    if not k:
        return {"a": None, "p": None, "b": None, "u": ""}
    u = bilgi(k)["unit"]
    if k == "POLITIKA":                                       # karar günü; seri ay sonu düzeyidir
        m, ay = {a // 100: b for a, b in zip(*veri(k))}, x["d"] // 100
        onc = m.get(ay_ekle(ay, -1))
        if onc is None and m and max(m) < ay:                 # ileri tarihli toplantı: bilinen son düzey
            onc = m[max(m)]
        ileri = max(m, default=0) < ay
        return {"a": m.get(ay) if x["ts"] < time.time() else None, "p": onc, "b": anket_once(x["ts"], x["bek"]) if x["bek"] and not (ileri and x["ts"] > _ilk_toplanti()) else None, "u": u}
    a, p, _ = donem_degeri(k, x["donem"])
    g = donem_gunu(x["donem"], "A") if x["bek"] else None
    return {"a": a, "p": p, "b": dict(zip(*veri(x["bek"]))).get(g) if g else None, "u": u}


def _ilk_toplanti() -> float:
    """Önümüzdeki ilk faiz kararının zamanı; anketin “ilk toplantı” sorusu yalnız onun içindir."""
    b = cal.today()
    return next((x["ts"] for x in tr_takvim(b, tr.ymd(cal.date() + dt.timedelta(days=100)), bekle=False)[0] if x["seri"] == "POLITIKA"), 0.0)


# -- dünya takvimi: haftalar yerelde biriktirilir --
def takvim_kaydet(xs: Sequence[dict]) -> int:
    """İnen listeyi haftalarına ayırıp kayıtlı haftalarla birleştirir."""
    h: Dict[int, list] = {}
    for x in xs:
        h.setdefault(pazartesi(tr.ymd(dt.datetime.fromtimestamp(x["ts"], cal.TZ))), []).append(x)
    n = 0
    for p, q in h.items():
        r = cache.read(f"takvim:{p}")
        y = birlestir(r[0] if r else [], q)
        if not r or y != r[0]:
            cache.write(f"takvim:{p}", y, "ForexFactory")
            n += 1
    return n


def takvim_hafta(p: int) -> Tuple[List[dict], Optional[float]]:
    r = cache.read(f"takvim:{p}")
    return (r[0], r[1]) if r else ([], None)


def takvim_haftalari() -> List[int]:
    return sorted((int(k[7:]) for k in mdb.col("SELECT k FROM kv WHERE k LIKE 'takvim:%'") if k[7:].isdigit()), reverse=True)


def abd_donem(t: int, f: str, gec: int) -> Optional[int]:
    """Yayın gününden, açıklanan değerin serideki günü. Aylık: `gec` ay öncesi; çeyreklik: önceki çeyrek; haftalık: önceki cumartesi; günlük: ertesi gün."""
    if f == "A":
        return ay_ekle(t // 100, -gec) * 100 + 1
    if f == "C":
        q = ay_ekle(t // 100, -3)
        return q // 100 * 10000 + ((q % 100 - 1) // 3 * 3 + 1) * 100 + 1
    g = tr.to_date(t)
    if f == "H":
        return tr.ymd(g - dt.timedelta(days=(g.weekday() + 2) % 7 or 7))
    return tr.ymd(g + dt.timedelta(days=1))


def abd_deger(x: dict, d: Sequence[int], v: Sequence[float]) -> Optional[str]:
    """Takvim olayının FRED serisinden okunan gerçekleşen değeri, takvimdeki biçimle. Beklenen dönem seride yoksa None."""
    m = sozluk()["abd"].get(x["title"])
    if not m or not d:
        return None
    _, t, gec, k = m
    f = {-1: "C", -2: "H", -3: "G"}.get(gec, "A")
    g = abd_donem(tr.ymd(dt.datetime.fromtimestamp(x["ts"], cal.TZ)), f, gec)
    i = bisect_left(d, g)
    if i >= len(d) or d[i] != g:
        return None
    j = donem_once(d, i, f, 12 if t == "y" else 1)
    if t != "d" and (j is None or t != "f" and not v[j]):
        return None
    y = v[i] if t == "d" else v[i] - v[j] if t == "f" else (v[i] / v[j] - 1) * 100
    return olay_yaz(y * k, x.get("forecast") or x.get("previous") or "0.0%")


def takvim_tamamla(p: int) -> bool:
    """O haftanın geçmiş ABD olaylarında boş kalan gerçekleşen değerleri FRED'den doldurur."""
    xs, _ = takvim_hafta(p)
    now, deg = time.time(), False
    bek: Dict[str, List[dict]] = {}
    for x in xs:
        if x["ccy"] == "USD" and not x.get("actual") and x["ts"] < now - 60 and x["title"] in sozluk()["abd"]:
            bek.setdefault(sozluk()["abd"][x["title"]][0], []).append(x)
    for s, ys in bek.items():
        try:
            v = world.fred(s, tr.iso(p - 20000))
        except FetchError as e:
            log.info("Takvim için FRED %s okunamadı: %s", s, e)
            continue
        for x in ys:
            a = abd_deger(x, [q for q, _ in v], [q for _, q in v])
            if a:
                x.update(actual=a, asrc="FRED", alate=now - x["ts"] > 10 * 86400)
                deg = True
    if deg:
        cache.write(f"takvim:{p}", xs, "ForexFactory")
    cache.write(f"takvimfred:{p}", {"n": len(bek)}, "FRED")
    return deg


def takvim_isi(ctx=None) -> str:
    """Zamanlanabilir iş: haftalık takvimi saklar, ABD gerçekleşenlerini tamamlar, resmî Türkiye takvimini tazeler."""
    v = news.calendar_week()
    cache.write("takvim", v, "ForexFactory")
    n = takvim_kaydet(v)
    b = pazartesi(cal.today())
    for p in (b, pazartesi(tr.ymd(tr.to_date(b) - dt.timedelta(days=3)))):
        takvim_tamamla(p)
    tr_takvim(b, tr.ymd(tr.to_date(b) + dt.timedelta(days=45)))
    return f"{len(v)} olay, {n} hafta güncellendi"


# --- varlıklar -----------------------------------------------------------------------------------------------------------------------------------------------------------------------
VARLIK = (("XU100", "Borsa (BIST 100)", 1), ("ALTIN", "Gram altın", 4), ("USD", "Dolar", 2), ("EUR", "Avro", 5), ("MEV", "TL mevduat", 3), ("KONUT", "Konut", 6), ("SPX", "S&P 500 (TL)", 7), ("BTC", "Bitcoin (TL)", 8))
# Dolarla ölçünce: doların yerini Fed faiziyle işletilen dolar alır, elde tutulan TL bir varlık olur
VARLIK_USD = tuple((k, {"KONUT": "Konut (Türkiye)", "ALTIN": "Altın", "SPX": "S&P 500", "BTC": "Bitcoin"}.get(k, a), r) for k, a, r in VARLIK if k != "USD") + (("FED", "Dolar, Fed faiziyle", 2), ("TL", "TL nakit", 8))
ONS = 31.1034768
_varlik: Dict[str, tuple] = {}


def _kapanis(sym: str, ccy: str = "") -> Seri:
    """Kapanışlar, TL. WEI, FX ve EMT ile aynı seriden okunur: son nokta anlık fiyattır, getiriler de bu yüzden oradakiyle aynı çıkar."""
    k = bars.asof(*dunya.closes(f"FX:{ccy}TRY", 0, weekly=True)) if ccy else lambda d: 1.0
    q = [(a, b * k(a)) for a, b in zip(*dunya.closes(sym, 0, weekly=True)) if b and k(a)]
    return [a for a, _ in q], [b for _, b in q]


def varliklar(kes: float = 0.0) -> Dict[str, Seri]:
    """Varlıkların TL düzeyi. Altın 2011 öncesinde aylık ortalama fiyattır. kes: mevduat faizinden düşülen stopaj, %."""
    if kes:
        return dict(varliklar(), MEV=_mevduat(kes))
    k = int(time.time() // 60)                               # dunya.closes da bir dakika aynı kalır
    q = _varlik.get("v")
    if q and q[0] == k:
        return q[1]
    fiyat_hazirla("FX:USDTRY", "FX:EURTRY", "W:SPX", "CRY:BTCUSD", "CMD:XAUUSD")
    out: Dict[str, Seri] = {}
    for a, f in (("XU100", lambda: _kapanis("IDX:XU100")), ("USD", lambda: _kapanis("FX:USDTRY")), ("EUR", lambda: _kapanis("FX:EURTRY")), ("SPX", lambda: _kapanis("W:SPX", "USD")), ("BTC", lambda: _kapanis("CRY:BTCUSD", "USD")),
                 ("ALTIN", _altin), ("KONUT", _konut), ("MEV", _mevduat), ("GECE", _gecelik)):
        try:
            s = f()
        except (FetchError, UserError) as e:
            log.info("%s serisi kurulamadı: %s", a, e)
            continue
        if s[0]:
            out[a] = s
    _varlik["v"] = (k, out)
    return out


class Olcu(NamedTuple):
    """Getirinin hangi parayla ve hangi enflasyona göre ölçüldüğü."""
    ccy: str
    para: str                                                # ekrandaki birim
    tufe: str                                                # fiyat endeksinin adı
    mac: str                                                 # yıllık enflasyon serisi
    ix: Dict[int, float]                                     # {202611: endeks}, açıklanmış aylar
    f: Callable[[int], Optional[float]]                      # gün → endeks


def olcu(ccy: str = "TRY") -> Olcu:
    if ccy != "USD":
        return Olcu("TRY", "TL", "TÜFE", "TUFE.Y", series.cpi_index(), series.cpi_daily())
    ix = {x // 100: y for x, y in zip(*oku("USCPI"))}
    return Olcu("USD", "dolar", "ABD TÜFE'si", "USCPI.Y", ix, series.cpi_daily(lambda ym: endeks_at(ix, ym)))


def endeks_at(ix: Dict[int, float], ym: int) -> Optional[float]:
    """Aylık endeksin düzeyi. Arada açıklanmamış ay (ABD'de Ekim 2025, hükümet kapalıyken fiyat toplanmadı) komşularının arasından geçer;
    son aydan sonrası en çok altı ay, son üç ayın hızıyla uzar."""
    if ym in ix or not ix or ym < min(ix):
        return ix.get(ym)
    son, fark = max(ix), lambda a, b: (b // 100 - a // 100) * 12 + b % 100 - a % 100
    if ym > son:
        a = endeks_at(ix, ay_ekle(son, -3))
        return ix[son] * (ix[son] / a) ** (fark(son, ym) / 3) if a and fark(son, ym) <= 6 else None
    a, b = max(k for k in ix if k < ym), min(k for k in ix if k > ym)
    return ix[a] * (ix[b] / ix[a]) ** (fark(a, ym) / fark(a, b))


def dolara(V: Dict[str, Seri]) -> Dict[str, Seri]:
    """varliklar() dolarla: her gün o günün kuruyla."""
    if "USD" not in V:
        return {}
    k = bars.asof(*V["USD"])
    out: Dict[str, Seri] = {}
    for a, (d, v) in V.items():
        q = [(x, y / u) for x, y, u in ((x, y, k(x)) for x, y in zip(d, v)) if u]
        if q and a != "USD":
            out[a] = [x for x, _ in q], [y for _, y in q]
    out["TL"] = list(V["USD"][0]), [1 / x for x in V["USD"][1]]
    if "ALTIN" in V:
        out["ALTIN"] = _altin(V["USD"])
    d, v = oku("FEDFUNDS", 19891229)
    if d:
        out["FED"] = faiz_endeksi(d, [x * 365 / 360 for x in v], max(cal.today(), d[-1]))          # dolar faizi 360 gün üzerinden yazılır
    return out


def tl_dizi(r: dict, ccy: str = "TRY") -> Seri:
    """Bir sembolün temettü dahil düzeyi; TL ya da istenen parayla, her gün o günün kuruyla."""
    h, _ = bars.long_hist(r["sym"], adj="all")
    if (r["ccy"] or "TRY") != ccy:
        h = bars.convert(h, r["ccy"] or "TRY", ccy)
    q = [(a, b) for a, b in zip(h["d"], h["c"]) if b]
    return [a for a, _ in q], [b for _, b in q]


def temettu_payi() -> Optional[Tuple[float, int]]:
    """BIST 100 temettü dahil getiri endeksi ile fiyat endeksinin farkı: yılda ortalama puan. İki endeks de 1996 sonunda 9,7589'dan başlar."""
    a, b = uzun("IDX:XU100_CFNNTLTL"), uzun("IDX:XU100")
    if not a["d"] or a["d"][-1] not in b["d"][-10:]:
        return None
    d = a["d"][-1]
    k = a["c"][-1] / b["c"][b["d"].index(d)]
    return (k ** (365.25 / (tr.to_date(d) - dt.date(1996, 12, 31)).days) - 1) * 100, d


def _altin(kur: Optional[Seri] = None) -> Seri:
    """Gram altın, TL. kur (dolar/TL) verilirse dolar: aylık TL ortalaması o ayın ortalama kuruyla çevrilir, günlük kur Şubat 2001'de olmayan bir çöküş gösterir."""
    d, v = _kapanis("CMD:XAUUSD", "" if kur else "USD")
    v = [x / ONS for x in v]
    od, ov = oku(kod("ALTINAY"))
    if kur:
        ay: Dict[int, List[float]] = {}
        for a, b in zip(*kur):
            ay.setdefault(a // 100, []).append(b)
        od, ov = [a for a in od if a // 100 in ay], [b / stats.mean(ay[a // 100]) for a, b in zip(od, ov) if a // 100 in ay]
    e = [(a // 100 * 100 + 15, b) for a, b in zip(od, ov) if d and a // 100 * 100 + 15 < d[0]]      # aylık ortalama, ayın ortasına yazılır
    ara: List[Tuple[int, float]] = []
    for (a, x), (b, y) in zip(e, e[1:] + ([(d[0], v[0])] if d else [])):        # ay sonları için üstel ara değer
        ara.append((a, x))
        s = ay_sonu(a // 100)
        if s < b:
            ara.append((s, x * (y / x) ** ((tr.to_date(s) - tr.to_date(a)).days / max(1, (tr.to_date(b) - tr.to_date(a)).days))))
    return [a for a, _ in ara] + d, [b for _, b in ara] + v


def _konut() -> Seri:
    d, v = oku("KONUT")
    return [ay_sonu(x // 100) for x in d], list(v)


def _mevduat(kes: float = 0.0) -> Seri:
    d, v = oku("MEVDUAT3A")
    return series.deposit(d, v, max(cal.today(), d[-1]), kes) if d else ([], [])


def _gecelik() -> Seri:
    d, v = oku("TLREF")
    return faiz_endeksi(d, v, max(cal.today(), d[-1])) if d else ([], [])


def tol(k: str) -> int:
    """Uç değer aranırken izin verilen gün: aylık seride 45, haftalık altında 12, ötekilerde 12."""
    return 45 if k == "KONUT" else 12


def son_gun(V: Dict[str, Seri], k: str = "") -> int:
    """Dönemlerin geriye sayıldığı gün: varlığın son veri günü. Faiz birikimi, nakit ve TÜFE'nin (k boş) kendi günü yoktur, borsanınkini izler."""
    s = V.get("XU100" if k in ("", "MEV", "GECE") else k)
    return s[0][-1] if s and s[0] else cal.today()


def donem(V: Dict[str, Seri], k: str, yil: int) -> Tuple[int, int]:
    """`yil` yıllık dönemin uçları; market.period_starts ile aynı kural, böylece getiri WEI, EMT ve COMP'takiyle aynı çıkar."""
    b = son_gun(V, k)
    a = _geri(b, yil)
    u = uc(V["XU100"], a) if k in ("", "MEV", "GECE") and "XU100" in V else None
    return (u[0] if u else a), b


# --- piyasanın ima ettikleri ----------------------------------------------------------------------------------------------------
def egri_faiz(ts: Sequence[float]) -> Tuple[Optional[int], List[Tuple[float, float]]]:
    """TL tahvil eğrisinin t yıl sonrası için ima ettiği üç aylık faiz, haftalık basit karşılığıyla: (gün, [(t, %)])."""
    d = mdb.val("SELECT MAX(d) FROM ttb")
    f = bonds.fit(d) if d else None
    return (d, [(t, haftalik(f.fwd(t, t + 0.25))) for t in ts if t >= f.t0 and t + 0.25 <= f.t1]) if f else (d, [])


def kur_vadeli() -> Tuple[Optional[int], Optional[float], List[dict]]:
    """Dolar/TL vadelileri: (gün, vadeli kapanışındaki spot, [{n, expiry, settle, oi, vol}])"""
    d = mdb.val("SELECT MAX(d) FROM viop WHERE und='D_USDTRY'")
    if not d:
        return None, None, []
    return d, opt.spot_at("D_USDTRY", tr.ymd(tr.to_date(d) - dt.timedelta(days=30)))(d), [x for x in opt.futs("D_USDTRY", d) if x["n"] > 0]


def kur_vade(n: int) -> Optional[float]:
    """n gün sonrası için vadeli kur; vadeler arasında doğrusal ara değer, uçların dışında None."""
    _, s, xs = kur_vadeli()
    if not s or not xs or n > xs[-1]["n"]:
        return None
    return stats.curve([(0, s)] + [(x["n"], x["settle"]) for x in xs])(n)


# Anketin soruları: kısa ad → katılımcı dağılımının EVDS kökü (TP.BEK.*). Harfler özet tablodakiyle (TP.PKAUO.*) aynı değildir;
# eşleme, iki tablodaki uygun ortalamaların 19 ay birebir tutmasıyla kuruldu.
ANKET = {"BEKAY": "S01.A", "BEKAY1": "S01.B", "BEKAY2": "S01.C", "BEKYS": "S01.D", "BEK12": "S01.E", "BEKGY": "S01.I", "BEK24": "S01.F", "BEK5Y": "S01.G", "BEKFAIZ1": "S04.F", "BEKFAIZ2": "S04.G", "BEKFAIZ3": "S04.H", "BEKFAIZYS": "S04.K", "BEKFAIZ12": "S04.D", "BEKFAIZGY": "S04.L", "BEKFAIZ24": "S04.E",
         "BEKKURYS": "S05.B", "BEKKUR12": "S05.C", "BEKCARI": "S06.A", "BEKCARIGY": "S06.B", "BEKBUY": "S07.A", "BEKBUYGY": "S07.B"}


def anket_dagilim() -> dict:
    """Son anketin katılımcı dağılımı: {BEK12: {d, K en düşük, M medyan, B en yüksek, S standart sapma, X katılımcı}}. Uygun ortalaması (U) özet tablodakiyle tutmayan soru atılır."""
    ks = {f"TP.BEK.{q}.{x}": (k, x) for k, q in ANKET.items() for x in "KMBSXU"}
    b = tr.ymd(cal.date() - dt.timedelta(days=100))
    out: Dict[str, dict] = {}
    for c, v in evds.series(list(ks), b, cal.today(), "A").items():
        if v and c in ks:
            out.setdefault(ks[c][0], {}).setdefault(v[-1][0], {})[ks[c][1]] = v[-1][1]
    son = {k: dict(m[max(m)], d=max(m)) for k, m in out.items()}
    ok = {}
    for k, q in son.items():
        a = aylik(k).get(q["d"] // 100)
        if a is not None and "U" in q and abs(a - q["U"]) <= 0.006 * max(1.0, abs(a) / 100):
            ok[k] = q
        else:
            log.info("Anket dağılımı özetle tutmuyor: %s %s %s", k, a, q.get("U"))
    return ok


def dagilim() -> Optional[dict]:
    """anket_dagilim'in bekletmeyen hali."""
    return _elde("makro:anket", 12 * 3600, anket_dagilim, "TCMB EVDS", ilk=False)[0]


def aylik(k: str) -> Dict[int, float]:
    """{202611: değer}: ayın son gözlemi."""
    return {d // 100: v for d, v in zip(*veri(k))}


def kur_ay() -> Dict[int, float]:
    """Anketin yapıldığı günlere denk gelsin diye ayın 15'indeki dolar kapanışı: {202611: 50,9}"""
    d, v = kapanis("FX:USDTRY")
    f = bars.asof(d, v, 7)
    return {ym: x for ym in sorted({q // 100 for q in d}) for x in [f(ym * 100 + 15)] if x and ym * 100 + 15 <= d[-1]}


def anket_yolu(s: int, ks: Sequence[Tuple[str, str]]) -> List[Tuple[int, float]]:
    """s ayındaki anketin hedef aylara göre beklentileri: [(ay, değer)]. ks: (kısa ad, ys|gy|ay sayısı). Aynı aya düşen iki sorudan ilki kalır."""
    out: Dict[int, float] = {}
    for k, u in ks:
        x = aylik(k).get(s)
        if x is not None:
            out.setdefault(s // 100 * 100 + 12 if u == "ys" else s // 100 * 100 + 112 if u == "gy" else ay_ekle(s, int(u)), x)
    return sorted(out.items())

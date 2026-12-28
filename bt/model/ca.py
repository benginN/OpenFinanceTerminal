"""Sermaye işlemleri ve fiyat düzeltme katsayıları.

Bülten ham fiyat verir: bölünme gününde hisse %60 düşmüş görünür. Katsayı kendi hesabımızdır,
kaynağın katsayısıyla ve o günkü fiyat marjıyla karşılaştırılır.
"""
from __future__ import annotations

import csv
import math
import threading
from bisect import bisect_left
from typing import Dict, List, Optional, Tuple

from ..core import cal, paths, tr
from ..core.db import mdb
from . import inst

_mem: Dict[str, list] = {}
_on: Dict[int, set] = {}                      # gün → o gün hakkı kullanılan hisseler
_lock = threading.Lock()
SPLITS = ("BEDELLI", "BEDELSIZ", "BEDELLI+BEDELSIZ")
KINDS = SPLITS + ("TEMETTU", "BEDELSIZ+TEMETTU", "BEDELLI+BEDELSIZ+TEMETTU", "AZALTIM", "KISMI BOLUNME")       # fiyatı değiştirenler
LIMIT = 0.14                                                      # günlük fiyat sınırı %10, yuvarlama payıyla
NAMES = {"TEMETTU": "Temettü", "BEDELLI": "Bedelli", "BEDELSIZ": "Bedelsiz", "BEDELLI+BEDELSIZ": "Bedelli ve bedelsiz", "BEDELSIZ+TEMETTU": "Bedelsiz ve temettü",
         "BEDELLI+BEDELSIZ+TEMETTU": "Bedelli, bedelsiz ve temettü", "TAHSISLI": "Tahsisli artırım", "BIRLESME": "Birleşme", "AZALTIM": "Sermaye azaltımı",
         "KISMI BOLUNME": "Kısmi bölünme", "HALKA ARZ": "Halka arz", "IKINCIL ARZ": "İkincil halka arz", "IPTAL": "Satılmayan payların iptali"}


def clear() -> None:
    with _lock:
        _mem.clear()
        _on.clear()


def load_extra(path=None) -> int:
    """config/sermaye_ek.csv: kaynağın eksik ya da yanlış verdiği işlemler, aynı günkü kaynak kayıtlarının yerine geçer."""
    p = path or paths.CONFIG / "sermaye_ek.csv"
    if not p.exists():
        return 0
    with open(p, encoding="utf-8") as f:
        rs = list(csv.DictReader((ln for ln in f if not ln.startswith("#")), delimiter=";"))
    n = lambda r, k: float(r[k]) if r[k] else None
    with mdb.tx() as c:
        for r in rs:
            d = int(r["gun"])
            c.execute("DELETE FROM ca WHERE code=? AND d=?", (r["kod"], d))
            c.execute("INSERT INTO ca(code,d,typ,paid,bonus,price,cap0,cap1,factor,descr,src,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (r["kod"], d, r["tur"], n(r, "bedelli"), n(r, "bedelsiz"), n(r, "fiyat"), n(r, "once"), n(r, "sonra"), n(r, "katsayi"), r["aciklama"], "KAP " + r["kap"], None))
    clear()
    return len(rs)


def events(code: str) -> List[dict]:
    return mdb.rows("SELECT * FROM ca WHERE code=? ORDER BY d", code)


def issue_price(e: dict) -> float:
    """Bedelli payın fiyatı: KAP'tan elle girilen satırlarda gerçektir; İş Yatırım bu alana toplam tutarı yazar, onda nominal 1 TL alınır."""
    return e["price"] if e["price"] and (e["src"] or "").startswith("KAP") else 1.0


def text(e: dict) -> str:
    """İşlemin kısa yazımı: "Bedelli %19 + Bedelsiz %100", "Temettü 3,44 TL"."""
    n = lambda x, dec: (lambda s: s.rstrip("0").rstrip(",") if "," in s else s)(tr.fmt(x, dec))
    out = []
    if e["typ"] in KINDS:
        if (e["paid"] or 0) > 0:
            out.append(f"Bedelli %{n(e['paid'] * 100, 2)}" + (f" (pay başına {n(issue_price(e), 2)} TL)" if issue_price(e) != 1 else ""))
        elif (e["paid"] or 0) < 0:
            out.append(f"Sermaye azaltımı %{n(-e['paid'] * 100, 2)}")
        if e["bonus"]:
            out.append(f"Bedelsiz %{n(e['bonus'] * 100, 2)}")
        if e["cash"]:
            out.append(f"Temettü {n(e['cash'], 4)} TL")
    return " + ".join(out) or NAMES.get(e["typ"], "Sermaye işlemi")


def theoretical(prev: Optional[float], paid: float, bonus: float, cash: float, price: float = 1.0) -> Tuple[Optional[float], Optional[float]]:
    """(bölünme katsayısı, temettü katsayısı). Bedelli payın fiyatı aksi bilinmedikçe nominal 1 TL."""
    fs: Optional[float] = 1.0
    if paid or bonus:
        if paid and not prev:
            fs = None
        else:
            fs = ((prev or 0) + paid * price) / ((1 + paid + bonus) * prev) if paid else 1 / (1 + bonus)
            if paid and fs and fs > 1:
                fs = 1.0
    fd: Optional[float] = 1.0
    if cash:
        fd = 1 - cash / prev if prev and cash < prev else None
    return fs, fd


def _day(prev: Optional[float], es: List[dict]) -> Tuple[float, float]:
    """Aynı gün uygulanan işlemlerin birlikte katsayısı: önce azaltım, sonra artırım ve temettü."""
    fs, fd, px = 1.0, 1.0, prev
    for e in sorted(es, key=lambda e: e["typ"] != "AZALTIM"):
        src = e["factor"] if e["factor"] and e["factor"] > 0 else None
        if e["typ"] == "AZALTIM":
            a = 1 / (1 + e["paid"]) if e["paid"] and -1 < e["paid"] < 0 else 1.0
            if a < 1.25 and len(es) == 1:
                a = 1.0                      # geri alınan payların iptali: borsa o gün baz fiyatı yükseltir ama ortağın pay sayısı değişmez, getirisi düzeltilmez
            b = 1.0
        elif e["typ"] == "KISMI BOLUNME":
            a, b = src or 1.0, 1.0
        else:
            a, b = theoretical(px, e["paid"] or 0, e["bonus"] or 0, e["cash"] or 0, issue_price(e))
            if e["typ"] == "TEMETTU":
                a, b = 1.0, b if b else (src if src and src < 1 else 1.0)
            else:
                b = b or 1.0
                if src and src < 1 and (a is None or abs(a * b / src - 1) > 0.02):
                    a, b = src, 1.0          # primli bedellide nominal varsayımı tutmaz, kaynağınki esas
                a = a or 1.0
        fs, fd = fs * a, fd * b
        px = px * a * b if px else px
    return fs, fd


def _others(prev: float, es: List[dict]) -> List[Tuple[float, float]]:
    """Teorik katsayı o günün fiyatına uymadığında denenecekler."""
    out = [(1.0, 1.0)] if any(e["typ"] == "AZALTIM" for e in es) else []          # bölünmeyle birlikte azaltım: fiyat değişmez (AYGAZ 2022)
    srcs = [e["factor"] for e in es if e["factor"] and e["factor"] > 0 and e["factor"] != 1]
    if srcs:
        p = 1.0
        for x in srcs:
            p *= x
        out.append((p, 1.0))
    r = next((-e["paid"] for e in es if e["typ"] == "AZALTIM" and e["paid"] and -1 < e["paid"] < 0), None)
    e = next((e for e in es if (e["paid"] or 0) > 0), None)
    if e and not r:                           # kaynağın katsayısı yanlışsa nominalden (USAK 2020)
        out.append((theoretical(prev, e["paid"], e["bonus"] or 0, 0)[0], 1.0))
    if r:
        k = 1 / (1 - r)
        if prev > r:                          # azaltılan payın nominali ortağa nakit ödendiyse
            out.append((k, (prev - r) / prev))
        e = next((e for e in es if (e["paid"] or 0) > 0), None)
        if e:                                 # azaltımla eş zamanlı bedellide oran bazen sıfır eksik yazılmış
            for m in (1, 10):
                q = e["paid"] * m
                out.append((k * (prev * k + q) / ((1 + q) * prev * k), 1.0))
    return out


def factors(code: str) -> List[Tuple[int, float, float]]:
    """[(gün, bölünme, temettü)]: gün ve sonrası etkilenmez, öncesindeki fiyatlar bunlarla çarpılır.

    Katsayı önce kendi formülümüzle bulunur, sonra o günün ilk fiyatıyla sınanır: fiyat, düzeltilmiş kapanıştan günlük sınırın izin
    verdiğinden uzaksa kayıt eksik ya da yanlıştır ve fiyata uyan seçenek kullanılır.
    """
    f = _mem.get(code)
    if f is not None:
        return f
    i = inst.iid("EQ:" + code)
    by: Dict[int, List[dict]] = {}
    last = mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", i, default=0) if i else 0
    for e in events(code):
        if e["d"] <= last and e["typ"] not in ("HALKA ARZ", "IKINCIL ARZ", "IPTAL"):
            by.setdefault(e["d"], []).append(e)
    out = []
    marked = mdb.col("SELECT d FROM bist WHERE inst=? AND flags LIKE '%|%'", i) if i else []
    for d in sorted(set(by) | set(marked)):
        es, prev = by.get(d, []), None
        if i:                                 # Eylül 2016'ya kadar bültenin "önceki kapanış"ı düzeltilmiş baz fiyattır; ham kapanış esas
            prev = mdb.val("SELECT c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", i, d) or mdb.val("SELECT prev FROM bist WHERE inst=? AND d=?", i, d)
        own = [e for e in es if e["typ"] in KINDS]
        a, b = _day(prev, own)
        if prev and (not es or any(e["typ"] != "TEMETTU" for e in es)):
            q = mdb.tuples("SELECT o,c,d FROM bars WHERE inst=? AND d>=? ORDER BY d LIMIT 1", i, d)
            px = q[0][0] or q[0][1] if q else None
            miss = lambda f: abs(math.log(px / (prev * f[0] * f[1])))
            ref = mdb.val("SELECT ref FROM bist WHERE inst=? AND d=?", i, d)
            if ref and px and any((e["paid"] or 0) > 0 for e in own):              # borsanın ilan ettiği rüçhan referansından
                x = (ref / (1 + max(e["bonus"] or 0 for e in own)) / prev, 1.0)
                if miss(x) <= LIMIT:
                    a, b = x
            src = next((e["factor"] for e in own if e["typ"] != "AZALTIM" and e["factor"]), None)
            if px and src and len(own) > 1 and any(e["typ"] == "AZALTIM" for e in own) and miss((src, 1.0)) <= LIMIT:
                a, b = src, 1.0               # azaltımla birlikteyse kaynağınki iki işlemin toplamıdır ve ihraç fiyatını bilir (CRFSA 2020: 17 TL)
            if px and q[0][2] - d < 100 and miss((a, b)) > LIMIT:
                best = min(_others(prev, es) or [(a, b)], key=miss)
                if miss(best) <= LIMIT:
                    a, b = best
                elif miss((a, b)) > (LIMIT if d >= 20200313 else 0.24):              # sınır o güne kadar %20'ydi
                    a, b = px / prev / b, b   # kayıt yok ya da tutmuyor: açılıştan okunur, en çok günlük sınır kadar yanılır
        if a != 1 or b != 1:
            out.append((d, a, b))
    with _lock:
        _mem[code] = out
    return out


def cumulative(code: str, days: List[int], adj: str) -> Optional[List[float]]:
    """Her gün için geriye dönük birikimli katsayı. Düzeltme yoksa None."""
    fs = factors(code) if adj in ("split", "all") else []
    if not fs or not days:
        return None
    out = [1.0] * len(days)
    k, hi = 1.0, len(days)
    for d, a, b in reversed(fs):
        i = bisect_left(days, d)
        if i >= len(days):
            continue
        for j in range(i, hi):
            out[j] = k
        k *= a * (b if adj == "all" else 1.0)
        hi = i
    for j in range(hi):
        out[j] = k
    return out


def day_factors(code: str, d: int) -> Tuple[float, float]:
    """O günün (bölünme, temettü) katsayısı. Bülteni henüz gelmemiş günde kayıttan hesaplanır: hak kullanım günü seans içinde fiyat düşmüş görünür, bu kayıp değildir."""
    for x, a, b in factors(code):
        if x == d:
            return a, b
    if d not in _on:
        _on[d] = set(mdb.col("SELECT DISTINCT code FROM ca WHERE d=?", d))
    i = inst.iid("EQ:" + code) if code in _on[d] else None
    p = mdb.tuples("SELECT d,c FROM bars WHERE inst=? ORDER BY d DESC LIMIT 1", i) if i else None
    if not p or p[0][0] >= d:
        return 1.0, 1.0
    return _day(p[0][1], [e for e in events(code) if e["d"] == d and e["typ"] in KINDS])


def day_factor(code: str, d: int) -> float:
    """O günün baz fiyatı = önceki kapanış × katsayı (temettü dahil)."""
    a, b = day_factors(code, d)
    return a * b


def shares_at(code: str, d: int, now: Optional[float]) -> Optional[float]:
    """Geçmişteki sermaye: bugünkünden geriye yürünür."""
    s = now
    for e in reversed([e for e in events(code) if e["cap0"] and e["cap1"] and e["cap0"] != e["cap1"]]):
        if e["d"] <= d:
            break
        s = e["cap0"]
    return s


def steps(code: str, d0: int, d1: int) -> List[Tuple[int, float, float]]:
    """(d0, d1] arasındaki sermaye işlemleri: [(gün, bölünme, temettü)]. Bülteni gelmiş günde factors'ın fiyatla sınanmış katsayısı; gelmemiş günde aynı kuralla
    kayıttan hesaplanır, çünkü hak kullanım günü seans içinde fiyat yarılanmış görünür ve bu düşüş değildir."""
    i = inst.iid("EQ:" + code)
    last = mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", i, default=0) if i else 0
    out, by = [x for x in factors(code) if d0 < x[0] <= d1], {}
    for e in events(code):
        if max(d0, last) < e["d"] <= d1 and e["typ"] in KINDS:
            by.setdefault(e["d"], []).append(e)
    for d in sorted(by):
        p = mdb.val("SELECT c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", i, d) if i else None
        out.append((d, *_day(p, by[d])))
    return out


def split(code: str, d: int) -> int:
    """O günden sonra fiyatı %5'ten çok değiştiren son bölünme ya da bedelsizin günü; yoksa 0. Ondan önce yazılmış hisse başı tutar bugünkü fiyatla kıyaslanmaz."""
    return max((e for e, a, _ in steps(code, d, cal.today()) if abs(a - 1) > 0.05), default=0)

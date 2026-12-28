"""Dondurulmuş listeler: bir hisse listesi o günkü fiyatlarıyla saklanır, sonra kendi borsasının endeksiyle kıyaslanır.

Geçmişte sınamanın iki zaafı burada yoktur: liste seçildiği gün yazılır (sonradan bilinenle seçilemez) ve batan hisse listede kalır.
Kayıt user.db'dedir (donuk): spec {"q": tarama, "m": borsa, "u": endeks}, items [[sembol, fiyat, para, fiyatın günü, dayanak gün, dayanak kapanışa oranı]].
Dayanak, dondurma anında kapanışı belli olan son gündür. Sonradan gelen bölünme ve temettü geçmişi değiştirdiğinde başlangıç da onunla değişir.
"""
from __future__ import annotations

import json
import time
from bisect import bisect_right
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import udb
from ..core.errors import FetchError, UserError
from . import bars, ca, inst, kiyas, quotes, stats

EN_COK = 200                                                 # bir listedeki hisse
ESKI = 330                                                   # yabancı hissenin toplu serisi bir yıl geriye gider; daha eski listede kendi geçmişi istenir


def seri(sym: str, start: int, fresh: bool = False) -> Tuple[List[int], List[float]]:
    """Temettü ve bölünmeye göre düzeltilmiş kapanışlar, son fiyat dahil. Ağ beklemez (fresh dışında)."""
    try:
        h = bars.hist(sym, start, adj="all", fresh=fresh)
    except (FetchError, UserError):
        return [], []
    q = quotes.get(sym)
    d, c = [], []
    for a, b in zip(h["d"], h["c"]):
        if b:
            d.append(a)
            c.append(b)
    if quotes.newer(q, d[-1] if d else 0):
        k = 1.0
        if q["kind"] == "EQ":                                # hak kullanım günü seans içinde geçmiş daha düzeltilmemiştir
            a, b = ca.day_factors(q["code"], q["d"])
            k = a * b
        d, c = d + [q["d"]], [x * k for x in c] + [q["px"]]
    return d, c


def _coz(syms: Sequence[str]) -> Tuple[List[str], List[str]]:
    ok, bad = [], []
    for s in dict.fromkeys(x.strip() for x in syms if x and x.strip()):
        r = inst.find(s)
        (ok.append(r["sym"]) if r and r["kind"] not in ("MAC", "BOND", "EUB", "RT") else bad.append(s))
    return list(dict.fromkeys(ok)), bad


def yeni(name: str, syms: Sequence[str], spec: Optional[Dict[str, Any]] = None) -> Tuple[int, List[str]]:
    """Listeyi bugünkü fiyatlarla saklar. Dönen: (kayıt no, fiyatı olmadığı için alınmayanlar)"""
    n = str(name or "").strip()[:60]
    if not n:
        raise UserError("Listeye bir ad ver")
    if udb.val("SELECT 1 FROM donuk WHERE name=?", n):
        raise UserError(f"“{n}” adında donmuş bir liste var", hint="Başka bir ad yaz ya da eskisini `DON` ekranından sil.")
    ok, bad = _coz(syms)
    if len(ok) > EN_COK:
        raise UserError(f"En çok {EN_COK} hisse dondurulabilir; seçimde {len(ok)} hisse var", hint="Ölçütleri daralt ya da satırları seç.")
    items, day = [], tr.ymd(cal.now().date())
    for s in ok:
        q = quotes.get(s)
        d, c = seri(s, tr.ymd(stats.add_months(tr.to_date(day), -2)))
        if not q["px"] or not d:
            bad.append(q["code"])
            continue
        i = len(d) - 1
        live = i > 0 and _acik(s, d[i])                      # seans sürüyorsa dayanak bir önceki kapanış, başlangıç o anki fiyattır
        b = i - 1 if live else i
        items.append([s, q["px"], q["ccy"], d[i], d[b], round(c[i] / c[b], 8)])
    if not items:
        raise UserError("Seçilen hisselerin hiçbirinin fiyatı yok")
    return udb.ex("INSERT INTO donuk(name,d,at,spec,items) VALUES(?,?,?,?,?)", n, day, time.time(), json.dumps(spec or {}, ensure_ascii=False), json.dumps(items, ensure_ascii=False)), bad


def _acik(sym: str, d: int) -> bool:
    """d, geçmişe daha kapanış olarak yazılmamış gün mü: fiyatı kotasyondan geliyor demektir."""
    h = bars.hist(sym, d, adj="none", fresh=False)
    return not h["d"] or h["d"][-1] < d


def ad(name: str) -> str:
    """Aynı adla ikinci kez dondurulunca sıra numarası alır."""
    n = str(name or "").strip()[:54] or "Liste"
    var = {r["name"] for r in udb.rows("SELECT name FROM donuk")}
    return next(x for x in [n] + [f"{n} {i}" for i in range(2, 999)] if x not in var)


def hepsi() -> List[dict]:
    return [_oku(r) for r in udb.rows("SELECT * FROM donuk ORDER BY at DESC, id DESC")]


def al(i: int) -> dict:
    r = udb.row("SELECT * FROM donuk WHERE id=?", i)
    if not r:
        raise UserError("Bu donmuş liste artık yok", 404, hint="Duranların hepsi `DON` ekranında.")
    return _oku(r)


def _oku(r) -> dict:
    return {"id": r["id"], "name": r["name"], "d": r["d"], "at": r["at"], "spec": json.loads(r["spec"]), "items": json.loads(r["items"])}


def sil(i: int) -> None:
    udb.ex("DELETE FROM donuk WHERE id=?", i)


class Satir(NamedTuple):
    sym: str
    px0: float                                               # dondurulduğu andaki fiyat
    ccy: str
    d0: int                                                  # o fiyatın günü
    r: Optional[float]                                       # o günden bugüne getiri, %
    m: Optional[float]                                       # aynı sürede kendi endeksi, %
    son: int                                                 # son fiyatın günü
    yak: bool                                                # başlangıç günü seride yok: getiri yalnız iki fiyattan, bölünme ve temettü bilinmeden


class Iz(NamedTuple):
    satir: List[Satir]
    d: List[int]                                             # grafiğin günleri; ilki dondurulan gün
    v: List[float]                                           # liste, 100'den başlar
    m: List[float]                                           # endeks, 100'den başlar
    r: Optional[float]                                       # eşit paylarla listenin getirisi, %
    e: Optional[float]                                       # endeksin getirisi, %
    idx: str                                                 # endeksin adı; birden çok borsa varsa boş
    gecen: int                                               # endeksini geçen hisse
    seans: int                                               # dondurulduktan sonra kapanan ya da süren gün sayısı
    t: Optional[float]                                       # ortalama fark, hisselerin kendi dağınıklığına göre kaç standart hata


def izle(x: dict) -> Iz:
    """Listenin dondurulduğu günden bugüne sonucu. Her hisse kendi parasıyla ve kendi borsasının endeksiyle ölçülür."""
    yas = (cal.now().date() - tr.to_date(x["d"])).days
    ix: Dict[str, Tuple[List[int], List[float]]] = {}
    S, seriler = [], []
    for s, px, ccy, d0, dp, k in x["items"]:
        r = inst.get(s)
        b = kiyas.index(r)
        if b not in ix:
            ix[b] = _endeks(r, tr.ymd(stats.add_months(tr.to_date(min(i[4] for i in x["items"])), -1)))
        d, c = seri(s, tr.ymd(stats.add_months(tr.to_date(dp), -1)), yas > ESKI) if r else ([], [])
        j = bisect_right(d, dp) - 1
        yak = j < 0 or d[j] != dp
        base = px if yak else c[j] * k
        q = [(a, v / base) for a, v in zip(d, c) if a > d0] if base else []
        md, mc = ix[b]
        mj = bisect_right(md, d0) - 1
        mq = [(a, v / mc[mj]) for a, v in zip(md, mc) if a > d0] if mj >= 0 else []
        son = q[-1][0] if q else d0
        S.append(Satir(s, px, ccy, d0, (q[-1][1] - 1) * 100 if q else 0.0 if d else None, (mq[-1][1] - 1) * 100 if mq else 0.0 if md else None, son, yak))
        seriler.append((q, mq))
    ok = [n for n, z in enumerate(S) if z.r is not None]
    days = sorted({a for n in ok for a, _ in seriler[n][0]})
    v, m = _ortala([seriler[n][0] for n in ok], days), _ortala([seriler[n][1] for n in ok if S[n].m is not None], days)
    fark = [z.r - z.m for z in S if z.r is not None and z.m is not None]
    sd = stats.std(fark) if len(fark) > 2 else 0
    rs, ms = [S[n].r for n in ok], [z.m for z in S if z.r is not None and z.m is not None]
    start = max((z.d0 for z in S), default=x["d"])
    return Iz(S, [start] + days, [100.0] + v, [100.0] + m, stats.mean(rs) if rs else None, stats.mean(ms) if ms else None, kiyas.name(inst.get(S[0].sym)) if len(ix) == 1 else "",
              sum(1 for f in fark if f > 0), len(days), stats.mean(fark) / (sd / len(fark) ** 0.5) if sd else None)


def _endeks(r: Optional[dict], start: int) -> Tuple[List[int], List[float]]:
    s = kiyas.index(r)
    if s:
        d, c = seri(s, start)
        if d:
            return d, c
    k = kiyas.of(r, start, fresh=False) if r else None
    return (k.d, k.c) if k else ([], [])


def _ortala(xs: List[List[Tuple[int, float]]], days: List[int]) -> List[float]:
    """Eşit paylı ortalama, 100 tabanlı; o gün kapanışı olmayan borsada son bilinen değer sürer."""
    out, at, val = [], [0] * len(xs), [1.0] * len(xs)
    for d in days:
        for n, q in enumerate(xs):
            while at[n] < len(q) and q[at[n]][0] <= d:
                val[n] = q[at[n]][1]
                at[n] += 1
        out.append(100 * sum(val) / len(val) if val else 100.0)
    return out


# --- taşıma ---------------------------------------------------------------------------------------------------------
def disari() -> List[dict]:
    return [{k: r[k] for k in ("name", "d", "at", "spec", "items")} for r in hepsi()]


def iceri(xs: Any) -> int:
    """Dışa aktarılmış listeleri ekler. Aynı ad ve günle duran kayıt yinelenmez; bozuk kayıt atlanır."""
    n, var = 0, {(r["name"], r["d"]) for r in hepsi()}
    for x in xs if isinstance(xs, list) else []:
        try:
            it = [[str(a), float(b), str(c), int(d), int(e), float(f)] for a, b, c, d, e, f in x["items"]][:EN_COK]
            tr.to_date(int(x["d"]))
            spec = {k: str(v)[:500] for k, v in dict(x.get("spec") or {}).items() if k in ("q", "m", "u")}
            if not it or not str(x["name"]).strip() or (x["name"], int(x["d"])) in var:
                continue
            udb.ex("INSERT INTO donuk(name,d,at,spec,items) VALUES(?,?,?,?,?)", ad(x["name"]), int(x["d"]), float(x["at"]), json.dumps(spec, ensure_ascii=False), json.dumps(it, ensure_ascii=False))
            n += 1
        except (KeyError, TypeError, ValueError):
            continue
    return n

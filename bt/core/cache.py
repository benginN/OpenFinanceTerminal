"""İsteğe bağlı kaynaklar için önbellek: tek uçuş, son bilinen iyi değer, arka planda yenileme.

Yalnız başarılı yanıt yazılır. Süresi geçen değer hemen döner, yenisi arkada alınır ve
hazır olunca arayüze haber verilir. Kaynak düşükse eski değer nedeniyle birlikte sunulur.
"""
from __future__ import annotations

import json
import time
import zlib
from typing import Any, Callable, Dict, Optional, Tuple

from . import req
from .db import mdb
from .errors import TRANSIENT, FetchError

_partial: Dict[str, Tuple[float, Any, str, str, Tuple[str, ...]]] = {}      # eksik veriyle hesaplananlar: depoya yazılmaz, kısa süre bellekte kalır
PARTIAL = 120.0
_salt: Dict[str, Tuple[Any, float, str, str]] = {}          # depo salt okunurken hesaplananlar bellekte durur


class Meta(dict):
    """Verinin künyesi: source, as_of, fetched, status (live|delayed|eod|stale), note"""


def read(k: str) -> Optional[Tuple[Any, float, str, str]]:
    if k in _salt:
        return _salt[k]
    r = mdb.conn.execute("SELECT v,fetched,as_of,src FROM kv WHERE k=?", (k,)).fetchone()
    if r is None:
        return None
    try:
        return json.loads(zlib.decompress(r[0])), r[1], r[2] or "", r[3] or ""
    except (zlib.error, ValueError):
        return None


def pack(v: Any) -> bytes:
    return zlib.compress(json.dumps(v, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)


def write(k: str, v: Any, src: str = "", as_of: str = "") -> None:
    if mdb.salt:
        if len(_salt) > 400:
            _salt.clear()
        _salt[k] = (json.loads(json.dumps(v, ensure_ascii=False)), time.time(), as_of, src)
        return
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,?,?,?,?)", k, pack(v), time.time(), as_of, src)


def drop(prefix: str) -> int:
    for k in [k for k in list(_partial) if k.startswith(prefix)]:
        _partial.pop(k, None)
    return mdb.ex("DELETE FROM kv WHERE substr(k,1,?)=?", len(prefix), prefix)


# Sembol başına biriken, istenince yeniden gelen ya da hesaplanan değerler. Arşiv olanlar (eurobond:, news:arsiv, kapx: …) burada yer almaz.
SHORT = ("gip:", "garch:", "makas:es:", "iv30:", "news:s:", "news:abd:", "sektor:", "ta:", "sec:")


def prune(days: float = 30) -> int:
    """Uzun süredir açılmayan ekranların saklanan değerlerini siler; depo gereksiz büyümesin."""
    t = time.time() - days * 86400
    return sum(mdb.ex("DELETE FROM kv WHERE substr(k,1,?)=? AND fetched<?", len(p), p, t) for p in SHORT)


def _refresh(k: str, fn: Callable, src: str, as_of) -> None:
    """Hesaplar ve saklar. Yardımcı bir veri eksikken çıkan sonuç depoya yazılmaz; veri gelince yeniden hesaplanır."""
    with req.collect() as gaps:
        v = fn()
    aof = (as_of(v) if callable(as_of) else as_of) or ""
    if gaps:
        if len(_partial) > 60:
            _partial.clear()
        _partial[k] = (time.time(), json.loads(json.dumps(v, ensure_ascii=False)), aof, src, tuple(gaps))
        return
    _partial.pop(k, None)
    write(k, v, src, aof)


def _look(k: str) -> Optional[Tuple[Any, float, str, str]]:
    """Depodaki değer; yoksa ya da eksik veriyle hesaplanmış yenisi varsa bellekteki."""
    p = _partial.get(k)
    if p and time.time() - p[0] < PARTIAL:
        for g in p[4]:
            req.gap(g)
        return p[1], p[0], p[2], p[3]
    return read(k)


def get(k: str, ttl: float, fn: Callable[[], Any], *, src: str = "", as_of=None, swr: bool = True, max_age: float = 0,
        status: str = "", wait: float = 8.0) -> Tuple[Any, Meta]:
    """ttl: taze sayılan süre (sn). swr: eskiyi hemen ver, arkada yenile. max_age: bundan eskisi hemen verilmez.
    wait: ekranın, elinde değer yokken bekleyeceği en uzun süre; dolarsa Slow fırlar, iş arkada biter ve ekran yenilenir."""
    def meta(x, st, note="", refreshing=False):
        return Meta(key=k, fetched=x[1], as_of=x[2], source=x[3], status=st, note=note, refreshing=refreshing)

    hit = _look(k)
    now = time.time()
    if hit and hit[1] > now + 120:                 # bilgisayarın saati ileriyken yazılmış; yoksa o ana kadar hep "taze" görünürdü
        hit = (hit[0], 0.0, hit[2], hit[3])
    if hit and now - hit[1] < ttl:
        return hit[0], meta(hit, status)
    load = lambda: _refresh(k, fn, src, as_of)
    if hit and swr and (not max_age or now - hit[1] < max_age):
        req.run("kv:" + k, load, again=60, thread=True)
        return hit[0], meta(hit, status, refreshing=True)
    try:
        req.run("kv:" + k, load, wait=wait, again=5)
    except FetchError as e:
        if hit:
            return hit[0], meta(hit, "stale", e.message())
        raise
    x = _look(k)
    if x is None:                      # yazıldıktan hemen sonra silindi (veri güncellendi)
        raise FetchError(TRANSIENT, "Veri tam bu sırada değişti, yeniden dene")
    return x[0], meta(x, status)


def keep(k: str, tag: str, fn: Callable[[], Any], ttl: float = 0, src: str = "", wait: float = 12.0) -> Any:
    """Etiketi (gün, fiyat geçmişinin sürümü, program sürümü) değişmedikçe geçerli ağır hesap. Anahtar sabittir: etiket değişince
    ya da ttl dolunca üstüne yazılır, depoda birikmez. wait=0: beklemez, hazır değilse None döner ve hesap arkada biter."""
    x = _look(k)
    if x and x[2] == tag and (not ttl or -120 < time.time() - x[1] < ttl):
        return x[0]
    done = req.run(f"kv:{k}:{tag}", lambda: _refresh(k, fn, src, tag), wait=wait, again=5 if wait else 120, thread=not wait, just=0)
    if not wait and not done:
        return None
    x = _look(k)
    if x is None:
        raise FetchError(TRANSIENT, "Veri tam bu sırada değişti, yeniden dene")
    return x[0]

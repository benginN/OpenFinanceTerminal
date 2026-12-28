"""Ekran isteğinin bağlamı: kaynak başında geçecek en uzun süre, eksik kalan yardımcı veriler, arkada süren işler.

Kural: ekran hiçbir kaynağı sonsuza dek beklemez. Elinde veri varsa hemen açılır, yenisi arkada alınır; hiç yoksa sınırlı
süre bekler. Arkadaki iş bitince 'fresh' olayı yayılır ve yalnız o veriyi bekleyen açık ekranlar yenilenir; iş yeni bir
şey getirmediyse (new=False) ekran yenilenmez, yalnız bekleme işareti kalkar.
Ekran dışında (zamanlanmış görevler, testler) aynı çağrılar işi yerinde yapar.
"""
from __future__ import annotations

import contextvars
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from . import bus
from .errors import FetchError, Slow, UserError
from .log import log

SCREEN = 25.0          # bir isteğin kaynak başında geçirebileceği toplam süre, saniye
AGAIN = 180.0          # olmayan iş bu kadar saniye yeniden denenmez
JUST = 20.0            # yeni bitmiş iş bu süre içinde yinelenmez


class Req:
    """Süren istek. until: kaynak beklemenin biteceği an. wait: sonucu beklenmeden bırakılan işler. tried: bu istekte bir kez beklenmiş işler; ikinci kez beklenmez."""

    def __init__(self, limit: float):
        self.until = time.monotonic() + limit
        self.wait: set = set()
        self.tried: set = set()


_req: "contextvars.ContextVar[Optional[Req]]" = contextvars.ContextVar("istek", default=None)
_gaps: "contextvars.ContextVar[Optional[list]]" = contextvars.ContextVar("eksik", default=None)
_deep: "contextvars.ContextVar[str]" = contextvars.ContextVar("arkada", default="")       # ekranın arkada başlattığı hesabın içindeyiz: işin anahtarı


@contextmanager
def screen(limit: float = SCREEN) -> Iterator[Req]:
    """İsteğin başı ve sonu. İç içe çağrıda dıştaki geçerlidir."""
    r = _req.get()
    if r is not None:
        yield r
        return
    r = Req(limit)
    tok = _req.set(r)
    try:
        yield r
    finally:
        _req.reset(tok)


@contextmanager
def brief(limit: float) -> Iterator[None]:
    """Ekranın asıl konusu olmayan veri: içeride kaynak en çok bu kadar beklenir, ekran onsuz açılır, gelince yenilenir."""
    r = _req.get()
    if r is None:
        yield
        return
    q = Req(limit)
    q.until, q.wait, q.tried = min(q.until, r.until), r.wait, r.tried
    tok = _req.set(q)
    try:
        yield
    finally:
        _req.reset(tok)


def left() -> Optional[float]:
    """Bu isteğin kaynak başında geçirebileceği kalan süre; ekran isteği değilse None."""
    r = _req.get()
    return None if r is None else r.until - time.monotonic()


# --- eksik yardımcı veri -------------------------------------------------------------------------------------------
def gap(name: str) -> None:
    """Ekranın asıl konusu olmayan bir veri okunamadı. Ekran açılır, ona dayanan sayı boş kalır ve durum ekranda yazar."""
    g = _gaps.get()
    if g is not None and name not in g:
        g.append(name)


@contextmanager
def collect() -> Iterator[List[str]]:
    """İçerideki eksikleri toplar; çıkışta dıştaki toplayana da bildirir."""
    out: List[str] = []
    tok = _gaps.set(out)
    try:
        yield out
    finally:
        _gaps.reset(tok)
        for x in out:
            gap(x)


# --- arka plan işleri ----------------------------------------------------------------------------------------------
class _Job:
    __slots__ = ("done", "err", "told", "vain")

    def __init__(self):
        self.done, self.err, self.told, self.vain = threading.Event(), None, False, False


crashed: List[str] = []       # programlama hatasıyla biten arka plan işleri; ekran gezgini (--denetle) okur
_jobs: Dict[str, _Job] = {}
_bad: Dict[str, Tuple[float, Exception]] = {}
_good: Dict[str, float] = {}
_lock = threading.Lock()


def _work(key: str, j: _Job, f: Callable[[], Any]) -> None:
    new: Any = None
    try:
        new = f()
    except (FetchError, UserError) as e:
        j.err = e
        log.info("Arka plan işi olmadı %s: %s", key, e)
    except sqlite3.ProgrammingError as e:        # program kapanırken süren iş
        j.err = e
        log.info("Arka plan işi yarıda kaldı %s: %s", key, e)
    except Exception as e:
        j.err = e
        crashed.append(f"{key}: {type(e).__name__}: {e}"[:300])
        del crashed[:-50]
        log.exception("Arka plan işi hatası %s", key)
    now = time.monotonic()
    with _lock:
        _jobs.pop(key, None)
        if j.err is None:
            _bad.pop(key, None)
            _good[key] = now
        else:
            _bad[key] = (now, j.err)
        for m, old in ((_good, now - 60), (_bad, now - 3600)):
            if len(m) > 500:
                for k in [k for k, v in m.items() if (v if m is _good else v[0]) < old]:
                    m.pop(k, None)
        told, new = j.told, new is not False if j.err is None else j.vain
    j.done.set()
    if told:
        bus.publish("fresh", {"key": key, "new": new})


def run(key: str, f: Callable[[], Any], wait: float = 0.0, again: float = AGAIN, thread: bool = False, just: float = JUST) -> bool:
    """f'yi çalıştırır; aynı anahtarla aynı anda tek iş yürür. Dönen: iş bitti mi.

    wait: ekranın elinde hiç veri yoksa bekleyebileceği süre. 0 ise hiç beklenmez ve hata fırlatılmaz.
    f False dönerse yeni bir şey yok demektir, açık ekranlar yenilenmez. Ekran dışında iş yerinde yapılır; thread=True ise orada da arkada yürür.
    Ekranın başlattığı arka plan hesabı da elindeki veriyle sürer (wait=0), kaynağı beklemez. just: yeni bitmiş işin yinelenmeyeceği süre.
    """
    r = _req.get()
    bg = thread or r is not None or not wait and _deep.get()
    with _lock:
        now = time.monotonic()
        b = _bad.get(key)
        if b and now - b[0] < again:
            if wait:
                raise b[1].with_traceback(None)
            return False
        if not wait and now - _good.get(key, -1e9) < min(just, again):
            return True
        j = _jobs.get(key)
        mine = j is None
        if j is None:
            j = _jobs[key] = _Job()
    if mine and bg:
        try:
            threading.Thread(target=_bg, args=(key, j, f), daemon=True, name="arka " + key).start()
        except RuntimeError:                     # işletim sistemi yeni iş parçacığı vermedi; anahtar açık kalırsa bu iş bir daha hiç yürümez
            with _lock:
                _jobs.pop(key, None)
            j.err = Slow("Bilgisayar şu an çok meşgul; biraz sonra yeniden dene.")
            j.done.set()
    elif mine:
        _work(key, j, f)
    lim = wait if r is None else 0.0 if key in r.tried else min(wait, max(0.0, r.until - time.monotonic()))
    if not j.done.wait(lim if bg else 300):
        if r is None and not wait:
            return False
        if r is not None:
            r.wait.add(key)
            if wait:
                r.tried.add(key)
        with _lock:
            live = _jobs.get(key) is j
            if live:
                j.told, j.vain = True, j.vain or wait > 0
        if not live:                             # tam bu arada bitti; haberi biz veririz
            bus.publish("fresh", {"key": key, "new": j.err is None or wait > 0})
        if wait:
            raise Slow()
        return False
    if j.err is not None and wait:
        raise j.err.with_traceback(None)
    return j.err is None


def _bg(key: str, j: _Job, f: Callable[[], Any]) -> None:
    from .db import background
    background()                                 # ekranların okumasını bekletmez
    _deep.set(key)
    _work(key, j, f)


def step() -> None:
    """Uzun hesap ilerledikçe çağırır: sonucu bekleyen ekran yenilenir ve yüzdeyi yeniden okur."""
    if _deep.get():
        bus.publish("fresh", {"key": _deep.get(), "new": True})


def busy(key: str) -> bool:
    with _lock:
        return key in _jobs


def settle(keys: Iterable[str], limit: float = 60.0) -> bool:
    """Verilen işlerin bitmesini bekler."""
    end = time.monotonic() + limit
    with _lock:
        js = [_jobs[k] for k in keys if k in _jobs]
    return all(j.done.wait(max(0.0, end - time.monotonic())) for j in js)


def forget(key: str = "") -> None:
    """Sonuç kayıtlarını siler; anahtar verilmezse hepsini."""
    with _lock:
        for m in (_bad, _good):
            if key:
                m.pop(key, None)
            else:
                m.clear()


def each(f: Callable[[Any], Any], xs: Iterable[Any], n: int = 6) -> List[Any]:
    """Aynı anda çalıştırır; isteğin süresi ve eksik listesi iş parçacıklarına da taşınır."""
    xs = list(xs)
    if len(xs) < 2:
        return [f(x) for x in xs]
    cs = [contextvars.copy_context() for _ in xs]
    with ThreadPoolExecutor(min(n, len(xs)), thread_name_prefix="birlikte") as ex:
        return list(ex.map(lambda a: a[0].run(f, a[1]), zip(cs, xs)))

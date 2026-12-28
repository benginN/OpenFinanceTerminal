"""Zamanlayıcı. Durum diskte tutulur: bilgisayar uyusa ya da program kapansa da kaçan iş açılışta çalışır."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from . import bus, cal, errors, health, kaynak
from .db import background, mdb
from .errors import FetchError, UserError, db_text
from .log import log


PULSE = "durum:nabiz"          # toplayan sürecin dakikalık kaydı: {up, woke}. Öteki pencere toplamanın sürdüğünü, bir sonraki açılış ne zaman durduğunu buradan bilir
SLEPT = 90.0                    # döngünün iki turu arasında bundan uzun boşluk varsa bilgisayar uyumuştur


class Stop(Exception):
    """Program kapanıyor; iş yarım kalan yerden sonra sürer."""


class Job:
    def __init__(self, name: str, title: str, fn: Callable, *, every: float = 0, open_every: float = 0, at: str = "",
                 trading_only: bool = False, retry: float = 600, prio: int = 5, heavy: bool = False, needs: tuple = ()):
        self.name, self.title, self.fn = name, title, fn
        self.every, self.open_every, self.at, self.trading_only = every, open_every, at, trading_only
        self.retry, self.prio, self.heavy = retry, prio, heavy
        self.needs = needs                                 # depoda bulunması gereken kv anahtarları; eksikse açılışta sırası beklenmez
        self.running = False
        self.hold = 0.0                                    # bu andan önce başlamaz; sonraki çalışma zamanı depoya yazılamadığında
        self.net = 0                                       # bağlantı yokken üst üste kaç kez denendi
        self.progress: Optional[float] = None
        self.note = ""

    def next_after(self, t: float, ok: bool) -> float:
        if not ok:
            return t + self.retry
        if self.at:      # günde bir, İstanbul saatiyle
            now = dt.datetime.fromtimestamp(t, cal.TZ)
            hh, mm = map(int, self.at.split(":"))
            n = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            for _ in range(20):
                if n > now and (not self.trading_only or cal.is_trading_day(n.date())):
                    break
                n += dt.timedelta(days=1)
            return n.timestamp()
        step = self.open_every if self.open_every and cal.is_open() else self.every or self.open_every
        n = t + step
        if self.open_every and not cal.is_open():       # seans açılışını kaçırma
            now = dt.datetime.fromtimestamp(t, cal.TZ)
            if cal.is_trading_day(now.date()):
                o = dt.datetime.combine(now.date(), cal.session(now.date())[0], cal.TZ).timestamp()
                if t < o < n:
                    n = o + 5
        return n


class Context:
    """İşin ilerlemesini bildirmesi ve kapanış isteğini görmesi için."""

    def __init__(self, job: Job, stop: threading.Event):
        self.job, self._stop, self._last = job, stop, 0.0
        self.later: Optional[float] = None

    def again(self, s: float) -> None:
        """Bu tur bitti ama iş bitmedi: olağan aralık beklenmeden s saniye sonra kaldığı yerden sürsün."""
        self.later = s

    def step(self, done: float, total: float, note: str = "") -> None:
        if self._stop.is_set():
            raise Stop()
        self.job.progress = done / total if total else None
        self.job.note = note
        t = time.time()
        if t - self._last > 1:
            self._last = t
            bus.publish("job", {"name": self.job.name, "title": self.job.title, "p": self.job.progress, "note": note})

    def sleep(self, s: float) -> None:
        if self._stop.wait(s):
            raise Stop()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()


class Scheduler:
    def __init__(self):
        self.jobs: Dict[str, Job] = {}
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.live = ThreadPoolExecutor(3, thread_name_prefix="canli")            # önceliği 4 ve altındaki kısa işler: ilk yüklemenin dakikalar süren indirmeleri fiyatı, haberi ve alarmı bekletmesin
        self.light = ThreadPoolExecutor(4, thread_name_prefix="is")
        self.heavy = ThreadPoolExecutor(3, thread_name_prefix="agir")
        self.thread: Optional[threading.Thread] = None
        self.mode = "kapali"                               # acik | kapali (veri toplanmıyor) | cevrimdisi | baska (öteki pencere topluyor)
        self.up = self.woke = self.beat = self.tick = 0.0  # açılış, son uyanış ya da saat düzeltmesi, son nabız, döngünün son turu
        self.unwritable = ""                               # nabız depoya yazılamadıysa nedeni

    def add(self, *jobs: Job) -> None:
        for j in jobs:
            self.jobs[j.name] = j

    def start(self) -> None:
        # Yarıda kalmış işler açıkça işaretlenir, "sürüyor" görünmez.
        mdb.ex("UPDATE jobs SET status='yarıda kaldı', next_run=0 WHERE status='çalışıyor'")
        for j in self.jobs.values():                       # program güncellenince işin yazdığı yeni bir parça depoda henüz yoktur
            if any(mdb.val("SELECT 1 FROM kv WHERE k=?", k) is None for k in j.needs):
                mdb.ex("UPDATE jobs SET next_run=0 WHERE name=? AND status='tamam'", j.name)
        self.mode, self.up = "acik", time.time()
        self.woke = self.tick = self.up
        self.thread = threading.Thread(target=self._loop, name="zamanlayici", daemon=True)
        self.thread.start()

    def _pulse(self, now: float) -> None:
        """Uyanışı fark eder, dakikada bir nabız yazar. Yazamıyorsa nedeni DURUM ekranında görünür."""
        if not -5 < now - self.tick < SLEPT:
            self.woke, self.beat = now, 0.0
        self.tick = now
        if 0 <= now - self.beat < 60:
            return
        self.beat = now
        try:
            with mdb.tx() as c:
                c.execute("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,?,?,'','')", (PULSE, json.dumps({"up": self.up, "woke": self.woke, "back": health.back}), now))
                health.alive(c, now)
            self.unwritable = ""
        except sqlite3.Error as e:
            self.unwritable = db_text(e)
            log.error("Nabız yazılamadı: %s", e)

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                now = time.time()
                self._pulse(now)
                idle = [] if kaynak.bekler() else [j for j in self.jobs.values() if not j.running]          # kaynaklar seçilmeden hiçbir iş başlamaz. Kayıttan önce bakılır: sonra bakılırsa o arada biten iş eski kaydıyla ikinci kez başlar
                nxt = {r[0]: r[1] or 0 for r in mdb.tuples("SELECT name,CASE WHEN last_end>? THEN 0 ELSE next_run END FROM jobs", now + 120)}      # saat ileriyken bitmiş iş, saat düzelince o günü beklemesin
                due = [j for j in idle if max(nxt.get(j.name, 0), j.hold) <= now]
                for j in sorted(due, key=lambda j: j.prio):
                    self._submit(j)
            except Exception:
                log.exception("Zamanlayıcı döngüsü")
                self.stop.wait(30)                         # depo okunamıyor: biten işlerin uyandırması döngüyü boşa döndürmesin
            self.wake.wait(5)
            self.wake.clear()

    def _submit(self, j: Job) -> bool:
        with self.lock:
            if j.running or self.stop.is_set():
                return False
            j.running, j.progress, j.note = True, None, ""
        try:
            (self.heavy if j.heavy else self.live if j.prio <= 4 else self.light).submit(self._run, j)
        except RuntimeError:
            j.running = False
            return False
        return True

    def after(self, j: Job, end: float, ok: bool, later: Optional[float], e: Optional[Exception], start: float) -> float:
        """Biten işin bir sonraki çalışma anı. Uyku yüzünden kopan ya da bağlantı yokken düşen iş kaynağı yormamıştır; hata sonrasının uzun bekleyişi ona uygulanmaz."""
        net = not ok and getattr(e, "net", False)
        j.net = j.net + 1 if net else 0
        if ok:
            return end + later if later is not None else j.next_after(end, True)
        if start < max(self.woke, health.back):                          # iş sürerken bilgisayar uyumuş ya da bağlantı dönmüş
            return end + 5
        if net and j.net <= 10 and (j.open_every or j.every or 86400) <= 300:          # sık çalışan işler bağlantının dönüşünü yakalar, ötekileri health sıraya koyar
            return end + min(j.retry, 15)
        return j.next_after(end, False)

    def _run(self, j: Job) -> None:
        background()
        t, err = time.time(), None
        ok, status, msg = False, "tamam", ""
        ctx = Context(j, self.stop)
        try:
            mdb.ex("""INSERT INTO jobs(name,last_start,status) VALUES(?,?,'çalışıyor')
                      ON CONFLICT(name) DO UPDATE SET last_start=excluded.last_start, status=excluded.status""", j.name, t)
            bus.publish("job", {"name": j.name, "title": j.title, "p": 0, "note": ""})
            r = j.fn(ctx)
            ok, msg = True, str(r or "")
        except Stop:
            status = "yarıda kaldı"
        except errors.Off as e:                            # kullanıcının seçimi, hata değil
            ok, status, msg = True, "kapalı", e.message()
        except (FetchError, UserError) as e:
            status, msg, err = "hata", e.message() if isinstance(e, FetchError) else str(e), e
            log.warning("%s: %s", j.name, msg)
        except Exception as e:
            status, msg = "hata", f"{type(e).__name__}: {e}"
            log.exception("İş hatası %s", j.name)
        finally:
            end = time.time()
            nxt = 0 if status == "yarıda kaldı" else self.after(j, end, ok, ctx.later, err, t)
            try:
                mdb.ex("""UPDATE jobs SET last_end=?, last_ok=CASE WHEN ? THEN ? ELSE last_ok END, status=?, msg=?,
                          runs=runs+1, fails=CASE WHEN ? THEN 0 ELSE fails+1 END, next_run=? WHERE name=?""",
                       end, ok, end, status, msg[:300], ok, nxt, j.name)
            except Exception:
                log.exception("İş durumu yazılamadı")
                j.hold = end + 300                         # sonraki çalışma zamanı depoya yazılamadı; yoksa iş hemen yeniden başlar ve durmadan döner
            j.running, j.progress = False, None
            bus.publish("job", {"name": j.name, "title": j.title, "done": True, "ok": ok, "note": msg[:200]})
            self.wake.set()

    def trigger(self, name: str) -> bool:
        j = self.jobs.get(name)
        return bool(j) and self._submit(j)

    def soon(self, name: str) -> None:
        mdb.ex("UPDATE jobs SET next_run=0 WHERE name=?", name)
        self.wake.set()

    def shutdown(self, wait: float = 12) -> None:
        self.stop.set()
        self.wake.set()
        end = time.time() + wait
        while any(j.running for j in self.jobs.values()) and time.time() < end:
            time.sleep(0.1)
        for p in (self.live, self.light, self.heavy):
            p.shutdown(wait=False)

    def status(self) -> List[dict]:
        db = {r["name"]: r for r in mdb.rows("SELECT * FROM jobs")}
        out = []
        for j in self.jobs.values():
            r = db.get(j.name, {})
            out.append({"name": j.name, "title": j.title, "running": j.running, "progress": j.progress, "note": j.note,
                        "status": r.get("status") or "bekliyor", "msg": r.get("msg") or "", "last_ok": r.get("last_ok"),
                        "last_end": r.get("last_end"), "last_start": r.get("last_start"), "next_run": r.get("next_run"),
                        "runs": r.get("runs") or 0, "fails": r.get("fails") or 0})
        return out


scheduler = Scheduler()


def durgun() -> str:
    """Veri inmeyecekse nedeni ve çaresi, iniyorsa boş. “Birazdan dolar” diyen ekran, hiçbir şey inmezken kullanıcıyı boşuna bekletmesin."""
    if kaynak.bekler():
        return "Verilerin nereden geleceğini daha seçmedin, şu an veri inmez. Seçim ana ekranın başında: komut satırına TOP yaz."
    if os.environ.get("BT_OFFLINE") == "1":
        return "Program çevrimdışı açılmış, şu an veri inmez. İnternete bağlanıp programı --offline olmadan başlat."
    return "Veri toplama kapalı, şu an veri inmez. Programı --no-jobs olmadan başlat." if scheduler.mode == "kapali" else ""

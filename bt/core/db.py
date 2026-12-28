"""SQLite erişimi. Her iş parçacığı havuzdan kendi bağlantısını alır, yazma tek kilit altında."""
from __future__ import annotations

import contextvars
import datetime as dt
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import paths, salvage, schema
from .errors import DbBlocked, NewerData, UserError, db_text
from .log import log


# Satır satır okuma her adımda Python'un ana kilidini bırakıp yeniden alır. Dörtten çok iş parçacığı aynı anda okuyunca
# işin tamamı kilit devrine gidiyor (16 ekran 1 sn yerine 20 sn). Bu yüzden aynı anda en çok iki okuma; arka plan işleri en çok birini tutar.
_slots = threading.Semaphore(2)
_bg_slot = threading.Semaphore(1)
_role = threading.local()


def background() -> None:
    """Bu iş parçacığı arka plan işidir; ekranların okumasını bekletmez."""
    _role.bg = True


class _Turn:
    __slots__ = ("bg",)

    def __enter__(self):
        self.bg = getattr(_role, "bg", False)
        if self.bg:
            _bg_slot.acquire()
        _slots.acquire()

    def __exit__(self, *a):
        _slots.release()
        if self.bg:
            _bg_slot.release()


class _Lease:
    """Bir iş parçacığına verilen bağlantı. İş parçacığı bitince bu nesne silinir ve bağlantı havuza döner;
    böylece her web isteği yeni dosya tanıtıcısı biriktirmez."""
    __slots__ = ("db", "c", "gen")

    def __init__(self, db: "DB", c: sqlite3.Connection, gen: int):
        self.db, self.c, self.gen = db, c, gen

    def __del__(self):
        try:
            self.db._give_back(self.c, self.gen)
        except Exception:      # yorumlayıcı kapanırken
            pass


class Perde:
    """Kişisel kaydın bellekteki kopyası; yapay zekânın çağrısı dosyanın kendisini değil bunu görür (bt/yz.py). kes: paylaşılmayanı kopyadan siler.
    Her iş parçacığı kendi kopyasıyla çalışır: ekranın yazmaya kalktığı bir şey dosyaya da öteki iş parçacığına da ulaşmaz."""

    def __init__(self, src: sqlite3.Connection, kes: Callable[[sqlite3.Connection], None]):
        self._ana, self._local, self._kilit = self._bos(), threading.local(), threading.Lock()
        src.backup(self._ana)
        kes(self._ana)

    @staticmethod
    def _bos() -> sqlite3.Connection:
        return sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = self._bos()
            with self._kilit:
                self._ana.backup(c)
            self._local.c = c
        return c


perde: "contextvars.ContextVar[Optional[Perde]]" = contextvars.ContextVar("perde", default=None)


class _Yazmaz:
    """Salt okunur deponun işlem bağlantısı: okuyan çalışır, yazan boşa gider."""
    in_transaction = False
    _OKUR = re.compile(r"\s*(SELECT|WITH|PRAGMA)\b", re.I)

    def __init__(self, c: sqlite3.Connection):
        self.c = c

    def execute(self, sql: str, a: Any = ()) -> sqlite3.Cursor:
        return self.c.execute(sql, a) if self._OKUR.match(sql) else self.c.execute("SELECT 1 WHERE 0")

    def executemany(self, sql: str, rows: Any) -> sqlite3.Cursor:
        return self.c.execute("SELECT 1 WHERE 0")


class DB:
    IDLE = 10                  # boşta tutulan en çok bağlantı

    def __init__(self, path: Path, migrations: List[str], precious: bool):
        self.path = path
        self.migrations = migrations
        self.precious = precious        # kişisel kayıt: bozulursa yedekten dönülür
        self._local = threading.local()
        self._wlock = threading.RLock()
        self._ready = False
        self._shut = False              # close() çağrıldı; geç kalan iş parçacığı dosyayı yeniden açmasın
        self._conns: Dict[int, sqlite3.Connection] = {}
        self._free: List[sqlite3.Connection] = []
        self._gen = 0                   # close() sonrasında eski bağlantılar havuza dönmesin
        self.recovered = ""             # açılışta yapılan onarım; kullanıcıya gösterilir
        self.lost: List[str] = []       # onarımda satırlarının bir bölümü kurtarılamayan tablolar
        self.salt = False               # salt okunur: dosyaya hiçbir şey yazılmaz
        self.perde: Optional[Perde] = None          # salt okunur çalışırken bütün iş parçacıkları kopyayı görür

    # --- bağlantı -------------------------------------------------------
    def salt_ac(self) -> sqlite3.Connection:
        """Dosyayı yazmadan açar; program kapalıyken depoyu okuyan araç kullanır (bt/mcp.py). Şema bu sürümünki değilse dokunmaz: uyarlamak programın işidir."""
        if not self.path.is_file():
            raise DbBlocked(str(self.path))
        self.salt = True
        c = self._open()
        v = c.execute("PRAGMA user_version").fetchone()[0]
        if v != len(self.migrations):
            raise NewerData(self.path.name)
        self._ready = True
        return c

    def _open(self) -> sqlite3.Connection:
        if self.salt:
            c = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30, isolation_level=None, check_same_thread=False)
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA cache_size=-12000")
            self._conns[id(c)] = c
            return c
        c = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=" + ("FULL" if self.precious else "NORMAL"))
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA temp_store=MEMORY")
        c.execute("PRAGMA cache_size=-12000")
        self._conns[id(c)] = c
        return c

    def _give_back(self, c: sqlite3.Connection, gen: int) -> None:
        """Kilitsizdir: çöp toplayıcı herhangi bir anda çağırabilir. Liste ve sözlük işlemleri tek adımdır."""
        if sys.is_finalizing():         # yorumlayıcı kapanırken sahibi hâlâ sorgunun içinde olabilir; kapatmak süreci çökertir
            return
        if gen == self._gen and not c.in_transaction and len(self._free) < self.IDLE:
            self._free.append(c)
            return
        self._conns.pop(id(c), None)
        c.close()

    def _lease(self) -> sqlite3.Connection:
        try:
            c = self._free.pop()
        except IndexError:
            c = self._open()
        self._local.c = _Lease(self, c, self._gen)
        return c

    def init(self) -> None:
        with self._wlock:
            if self._ready:
                return
            self._shut = False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            wal = Path(str(self.path) + "-wal")
            torn = not self.precious and wal.exists() and wal.stat().st_size > 0          # düzgün kapanmamış ya da çalışırken kopyalanmış: sayfaları birbirini tutmayabilir
            if torn and self.path.exists() and self.path.stat().st_size > 2e8:
                print("Program geçen sefer düzgün kapanmamış; piyasa verisi denetleniyor…", flush=True)
            st, old = self._state(full=torn), None
            if st == "bozuk" or st == "yok" and self.precious and daily_backups():
                old = self._recover(st)
            if self.path.exists() and not os.access(str(self.path), os.W_OK):
                raise DbBlocked(f"{self.path} dosyası salt okunur.")
            try:
                c = self._open()
                v = c.execute("PRAGMA user_version").fetchone()[0]
            except sqlite3.OperationalError as e:
                raise DbBlocked(f"{self.path} açılamadı. {db_text(e)}.")
            if v > len(self.migrations):
                self._conns.pop(id(c), None)
                c.close()                   # dosyaya dokunulmayacak; açık kalırsa Windows'ta taşınamaz ve silinemez
                raise NewerData(f"{self.path.name} daha yeni bir sürümle yazılmış (şema {v}). Bu klasördeki programı güncelle ya da yeni kopyayı kullan.")
            if self.precious and 0 < v < len(self.migrations):              # geçiş umulmadık bir sonuç verirse dönülecek kopya
                self.snapshot(paths.BACKUP / f"user-sema{v}-{dt.datetime.now():%Y%m%d}.db")
            elif 0 < v < len(self.migrations) and self.path.stat().st_size > 2e8:
                print("Piyasa verisi programın yeni sürümüne uyarlanıyor…", flush=True)
            for i in range(v, len(self.migrations)):
                c.execute("BEGIN IMMEDIATE")
                try:
                    m = self.migrations[i]
                    if callable(m):              # SQL ile yazılamayan veri düzeltmeleri
                        m(c)
                    else:
                        for st in m.split(";"):
                            if st.strip():
                                c.execute(st)
                    c.execute(f"PRAGMA user_version={i + 1}")
                    c.execute("COMMIT")
                except Exception:
                    if c.in_transaction:
                        c.execute("ROLLBACK")
                    raise
            self._local.c = _Lease(self, c, self._gen)
            self._ready = True
            if old and not self.precious:
                try:
                    self._salvage(old)
                except sqlite3.OperationalError as e:            # yer kalmadı: yarım depo atılır, bozuk dosya yerine döner, bir sonraki açılışta yeniden denenir
                    self.close()
                    for suf in ("", "-wal", "-shm"):
                        p, q = Path(str(self.path) + suf), Path(str(old) + suf)
                        if p.exists():
                            p.unlink()
                        if q.exists():
                            q.rename(p)
                    self._mark().write_text("onarım yarıda kaldı", encoding="utf-8")
                    raise DbBlocked(f"{self.path} onarılamadı. {db_text(e)}. Onarım için {self.path.stat().st_size / 1048576:.0f} MB boş yer gerekir.")

    def _state(self, f: Optional[Path] = None, full: bool = False) -> str:
        """saglam | bozuk | yok (dosya yok ya da içinde tablo yok). Erişim hatası bozulma sayılmaz: izin, dolu disk ya da kilit yüzünden
        sağlam kayıt kenara alınmaz, DbBlocked yükselir. full: piyasa deposunun da bütün sayfaları okunur (600 MB için 2–3 sn)."""
        f = f or self.path
        try:
            if not f.exists():
                return "yok"
            if self._mark().exists() and f == self.path:
                return "bozuk"
            c = sqlite3.connect(str(f), timeout=30)
            try:
                if not c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]:
                    return "yok"
                r = c.execute("PRAGMA integrity_check(1)" if self.precious else "PRAGMA quick_check(1)" if full else "PRAGMA schema_version").fetchone()
                if (self.precious or full) and r[0] != "ok":
                    log.error("%s bozuk: %s", f.name, r[0])
                    return "bozuk"
                return "saglam"
            finally:
                c.close()
        except (sqlite3.OperationalError, OSError) as e:
            raise DbBlocked(f"{f} açılamadı. {db_text(e)}.")
        except sqlite3.DatabaseError as e:
            log.error("%s okunamadı: %s", f.name, e)
            return "bozuk"

    def _backup_ok(self, f: Path) -> bool:
        try:
            return self._state(f) == "saglam"
        except DbBlocked as e:
            log.error("%s", e)
            return False

    def _mark(self) -> Path:
        return Path(str(self.path) + ".onar")

    def suspect(self, why: str) -> None:
        """Çalışırken ortaya çıkan bozulma: dosya bir sonraki açılışta onarılır."""
        if not self._mark().exists():
            log.error("%s bozulmuş görünüyor, sonraki açılışta onarılacak: %s", self.path.name, why)
            try:
                self._mark().write_text(why, encoding="utf-8")
            except OSError as e:
                log.error("İşaret yazılamadı: %s", e)
        self.recovered = self.recovered or f"{self.path.name} dosyasında okunamayan bölümler var. Programı kapatıp yeniden aç; kendiliğinden onarılır."

    def _recover(self, st: str) -> Optional[Path]:
        """Bozuk dosya silinmez, kenara alınır; adı döner. Kişisel kayıtlar son yedekten döner, piyasa deposunun okunabilen satırları taşınır."""
        stamp, old = dt.datetime.now().strftime("%Y%m%d-%H%M%S"), None
        for suf in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suf)
            if p.exists():
                q = p.with_name(f"{self.path.name}.bozuk-{stamp}{suf}")
                p.rename(q)
                old = old or q
        if self._mark().exists():
            self._mark().unlink()
        self.recovered = f"{self.path.name} bozuktu, kenara alındı." if st == "bozuk" else f"{self.path.name} yoktu ya da boştu."
        if self.precious:
            b = next((x for x in daily_backups() if self._backup_ok(x)), None)
            if b:
                try:
                    shutil.copy2(b, self.path)
                except OSError as e:
                    if self.path.exists():
                        self.path.unlink()
                    raise DbBlocked(f"{b.name} yedeği {self.path.parent} klasörüne kopyalanamadı ({e.strerror or e}).")
            self.recovered += f" {b.name} yedeğinden dönüldü; o yedekten sonra girilenler eksik olabilir." if b else " Sağlam yedek bulunamadı, kişisel kayıtlar boş başlıyor."
        log.error(self.recovered)
        return old

    def _salvage(self, old: Path) -> None:
        """Bozuk depodan okunabilen satırları yenisine taşır; kaybolan günler kaynaktan yeniden iner (bkz. ingest.refill)."""
        print(f"{self.path.name} onarılıyor: okunabilen kayıtlar yeni dosyaya taşınıyor. Birkaç dakika sürebilir…", flush=True)
        src = sqlite3.connect(str(old), timeout=30)
        try:
            self._carry(src, old)
        finally:
            src.close()                 # yarıda kalınca dosya adını geri alacak; Windows açık dosyayı taşımaz

    def _carry(self, src: sqlite3.Connection, old: Path) -> None:
        c, n = self.conn, 0
        try:
            names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        except sqlite3.Error as e:
            log.error("%s hiç okunamıyor: %s", old.name, e)
            self.recovered += " İçinden kayıt kurtarılamadı; piyasa verisi kaynaklardan yeniden iniyor."
            return
        for t in [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]:
            if t not in names:
                continue
            try:
                his = [r[1] for r in src.execute(f"PRAGMA table_info({t})")]
            except sqlite3.Error:
                his = []
            info = list(c.execute(f"PRAGMA table_info({t})"))
            cols = [r[1] for r in info if r[1] in his]
            key = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
            put = f"INSERT OR REPLACE INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
            whole, e = salvage.copy(src, t, cols, key, lambda rs, sql=put: self.many(sql, rs)) if cols else (False, None)
            n += c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if not whole:
                log.error("%s tablosunda okunamayan satırlar var: %s", t, str(e)[:120])
                self.lost.append(t)
        self.recovered += f" {tr_int(n)} kayıt yeni dosyaya taşındı" + (f"; {', '.join(self.lost)} tablolarında okunamayan satırlar kaynaktan yeniden iniyor." if self.lost else ", eksik yok.")
        log.error(self.recovered)

    def check(self) -> bool:
        """Dosyanın bütün sayfalarını okuyup denetler (piyasa deposu için birkaç saniye); bozuksa sonraki açılışta onarılmak üzere işaretler."""
        c = sqlite3.connect(str(self.path), timeout=30)
        try:
            r = c.execute("PRAGMA quick_check(1)").fetchone()[0]
        except sqlite3.OperationalError as e:
            raise DbBlocked(f"{self.path} okunamadı. {db_text(e)}.")
        except sqlite3.DatabaseError as e:
            r = str(e)
        finally:
            c.close()
        if r != "ok":
            self.suspect(r)
            return False
        for x in sorted(self.path.parent.glob(f"{self.path.name}.bozuk-*")):          # depo sağlamken eski bozuk kopya yer tutmasın
            if not self.precious and time.time() - x.stat().st_mtime > 14 * 86400:
                x.unlink()
        return True

    @property
    def conn(self) -> sqlite3.Connection:
        p = (perde.get() or self.perde) if self.precious else None
        if p is not None:
            return p.conn()
        if self._shut:
            raise sqlite3.ProgrammingError("Veritabanı kapatıldı")
        x = getattr(self._local, "c", None)
        if x is None and not self._ready:
            self.init()
            x = getattr(self._local, "c", None)
        return x.c if x is not None else self._lease()

    # --- okuma ----------------------------------------------------------
    def _torn(self, e: sqlite3.DatabaseError) -> None:
        if type(e) is sqlite3.DatabaseError and any(s in str(e) for s in ("malformed", "not a database", "corrupt")):
            self.suspect(str(e))

    def tuples(self, sql: str, *a) -> List[tuple]:
        c = self.conn
        try:
            with _Turn():
                return c.execute(sql, a).fetchall()
        except sqlite3.DatabaseError as e:
            self._torn(e)
            raise

    def rows(self, sql: str, *a) -> List[Dict[str, Any]]:
        c = self.conn
        try:
            with _Turn():
                cur = c.execute(sql, a)
                rs = cur.fetchall()
        except sqlite3.DatabaseError as e:
            self._torn(e)
            raise
        k = [x[0] for x in cur.description]
        return [dict(zip(k, r)) for r in rs]

    def _one(self, sql: str, a: tuple):
        try:
            cur = self.conn.execute(sql, a)
            return cur, cur.fetchone()
        except sqlite3.DatabaseError as e:
            self._torn(e)
            raise

    def row(self, sql: str, *a) -> Optional[Dict[str, Any]]:
        cur, r = self._one(sql, a)
        return None if r is None else dict(zip([x[0] for x in cur.description], r))

    def val(self, sql: str, *a, default=None):
        r = self._one(sql, a)[1]
        return default if r is None or r[0] is None else r[0]

    def col(self, sql: str, *a) -> list:
        return [r[0] for r in self.tuples(sql, *a)]

    # --- yazma ----------------------------------------------------------
    @contextmanager
    def tx(self):
        """Ya hepsi yazılır ya hiçbiri. İç içe çağrı aynı işleme katılır."""
        c = self.conn
        if self.salt and not self.precious:
            yield _Yazmaz(c)
            return
        with self._wlock:
            if self._shut:
                raise sqlite3.ProgrammingError("Veritabanı kapatıldı")
            if c.in_transaction:
                yield c
                return
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:            # disk dolunca SQLite işlemi kendisi geri alır; ikinci ROLLBACK asıl hatayı örterdi
                    c.execute("ROLLBACK")
                e = sys.exc_info()[1]
                if isinstance(e, sqlite3.DatabaseError):
                    self._torn(e)
                raise

    def ex(self, sql: str, *a) -> int:
        with self.tx() as c:
            cur = c.execute(sql, a)
            return cur.lastrowid if sql.lstrip()[:6].upper() == "INSERT" else cur.rowcount

    def many(self, sql: str, rows) -> int:
        rows = list(rows)
        if rows:
            with self.tx() as c:
                c.executemany(sql, rows)
        return len(rows)

    # --- bakım ----------------------------------------------------------
    def snapshot(self, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        if tmp.exists():
            tmp.unlink()
        c = sqlite3.connect(str(self.path), timeout=30)
        try:
            c.execute("VACUUM INTO ?", (str(tmp),))
        finally:
            c.close()
        tmp.replace(target)

    def restore(self, src: Path) -> Path:
        """Yedekteki satırları geri koyar. Önce şimdiki hâlin kopyası alınır; adı döner. Ortak sütunlar taşınır, şema korunur."""
        if not self._backup_ok(src):
            raise UserError(f"{src.name} okunamıyor, dosya bozuk", hint="Kayıtlarına dokunulmadı. Başka bir yedek seç.")
        safe = paths.BACKUP / f"user-{dt.datetime.now():%Y%m%d-%H%M%S-%f}-geri-yukleme-oncesi.db"       # ad hiç çakışmamalı
        self.snapshot(safe)
        for x in sorted(paths.BACKUP.glob("user-*-geri-yukleme-oncesi.db"))[:-5]:
            if x != src:
                x.unlink()
        c = self.conn
        c.execute("ATTACH DATABASE ? AS y", (str(src),))
        try:
            with self.tx():
                names = [r[0] for r in c.execute("SELECT name FROM y.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                for t in names:
                    mine, his = ([r[1] for r in c.execute(f"PRAGMA {s}.table_info({t})")] for s in ("main", "y"))
                    cols = ",".join(x for x in mine if x in his)
                    if cols:
                        c.execute(f"DELETE FROM main.{t}")
                        c.execute(f"INSERT INTO main.{t}({cols}) SELECT {cols} FROM y.{t}")
        finally:
            c.execute("DETACH DATABASE y")
        return safe

    def close(self) -> None:
        """WAL ana dosyaya işlenir; klasör bundan sonra güvenle kopyalanır. Başka iş parçacığının elindeki bağlantı buradan
        kapatılmaz: sorgu sürerken kapatmak Python'u çökertir. Süren sorgu kesilir, bağlantıyı sahibi bırakırken kapatır."""
        with self._wlock:
            if not self._ready:
                return
            c = self.conn
            self._shut, self._ready = True, False
            self._gen += 1
            while self._free:
                try:
                    x = self._free.pop()
                except IndexError:      # son boş bağlantıyı başka iş parçacığı aldı
                    break
                self._conns.pop(id(x), None)
                x.close()
            for x in list(self._conns.values()):
                if x is not c:
                    try:
                        x.interrupt()
                    except sqlite3.Error:
                        pass
            try:
                c.execute("PRAGMA busy_timeout=2000")
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self._local.c = None        # bu iş parçacığının bağlantısı burada kapanır


def tr_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def daily_backups() -> List[Path]:
    """Kişisel verinin günlük yedekleri, yeniden eskiye. Saat ileriyken yazılmış, geleceğin gününü taşıyan yedek en yeni sanılmaz."""
    al = sorted((p for p in paths.BACKUP.glob("user-*.db") if re.fullmatch(r"user-\d{8}\.db", p.name)), reverse=True)
    top = f"user-{dt.date.today() + dt.timedelta(days=1):%Y%m%d}.db"
    return [p for p in al if p.name <= top] or al


mdb = DB(paths.MARKET_DB, schema.MARKET, precious=False)
udb = DB(paths.USER_DB, schema.USER, precious=True)


def before_delete() -> str:
    """Toplu silmeden önce kişisel verinin kopyası, son 10'u saklanır; dosya adı döner."""
    f = paths.BACKUP / f"user-{dt.datetime.now():%Y%m%d-%H%M%S-%f}-silme-oncesi.db"
    udb.snapshot(f)
    for x in sorted(paths.BACKUP.glob("user-*-silme-oncesi.db"))[:-10]:
        x.unlink()
    return f.name


def prune_backups(keep: int = 14, months: int = 12) -> None:
    """Son 14 günlük yedek, son 12 ayın her birinden ilk yedek ve en dolu yedek kalır. Kayıtlar yanlışlıkla silinip fark edilmezse
    günlük kopyaların hepsi bir süre sonra boş olurdu."""
    al = daily_backups()
    first: Dict[str, Path] = {}
    for p in al:                                   # yeniden eskiye: ayın sonuncu yazılanı, o ayın ilk günüdür
        first[p.name[5:11]] = p
    stay = set(al[:keep]) | {first[k] for k in sorted(first, reverse=True)[:months]}
    if al:
        stay.add(max(al, key=lambda p: (_personal(p), p.name)))
    for p in al:
        if p not in stay:
            p.unlink()
    for p in sorted(paths.BACKUP.glob("user-sema*.db"))[:-3]:
        p.unlink()


def _personal(f: Path) -> int:
    """Yedekteki kişisel kayıt sayısı."""
    try:
        c = sqlite3.connect(str(f), timeout=5)
        try:
            return sum(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("tx", "notes", "alerts", "screens", "watch"))
        finally:
            c.close()
    except sqlite3.Error:
        return -1


def init() -> None:
    paths.ensure()
    mdb.init()
    udb.init()


def close() -> None:
    mdb.close()
    udb.close()

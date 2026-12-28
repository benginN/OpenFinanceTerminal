"""Klasör yolları. Her şey proje klasörüne görelidir; klasör taşınınca da çalışır."""
import atexit
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
REAL = (ROOT / "data").resolve()


def _data() -> Path:
    """Veri klasörü. Testler hangi yoldan çalıştırılırsa çalıştırılsın gerçek veriye dokunamaz: tabloları silip yeniden kurarlar."""
    d = Path(os.environ.get("BT_DATA_DIR") or REAL).expanduser().resolve()
    if ("unittest" in sys.modules or "pytest" in sys.modules) and not d.name.startswith("bt-test-"):
        d = Path(tempfile.mkdtemp(prefix="bt-test-")).resolve()
        os.environ["BT_DATA_DIR"], os.environ["BT_OFFLINE"] = str(d), "1"
        atexit.register(shutil.rmtree, str(d), True)
    return d


DATA = _data()
WEB = ROOT / "web"
CONFIG = ROOT / "config"
VENDOR = ROOT / "bt" / "vendor"
RAW = DATA / "raw"
BACKUP = DATA / "yedek"
LOGS = DATA / "log"
MARKET_DB = DATA / "market.db"
USER_DB = DATA / "user.db"


def ident() -> str:
    """Bu veri klasörünün kısa kimliği. Aynı bilgisayardaki ikinci bir kopya, birincisiyle karışmasın diye."""
    return hashlib.sha1(str(DATA).encode("utf-8")).hexdigest()[:12]


def web_id() -> str:
    """Arayüz dosyalarının kısa kimliği. Değişince açık sayfa kendini yeniler."""
    x = []
    for p in sorted(WEB.rglob("*")):
        try:
            if p.is_file():
                s = p.stat()
                x.append(f"{p.relative_to(WEB)} {s.st_size} {s.st_mtime_ns}")
        except OSError:
            pass
    return hashlib.sha1("\n".join(x).encode("utf-8")).hexdigest()[:12]


_held = []


def claim() -> bool:
    """Veri toplama kilidi: aynı klasörü kullanan iki program aynı anda indirme yapmaz. Program ölünce işletim sistemi bırakır."""
    f = open(DATA / "kilit", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _held.append(f)
    return True


def ensure() -> None:
    for p in (DATA, RAW, BACKUP, LOGS):
        p.mkdir(parents=True, exist_ok=True)

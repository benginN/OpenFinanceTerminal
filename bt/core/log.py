import logging
import logging.handlers
import re
import sys

from . import paths

_SECRET = re.compile(r"((?:api_?key|token|apikey|key)=)[^&\s\"']+", re.I)


class _Mask(logging.Filter):
    """Adres içindeki anahtarlar günlüğe yazılmaz."""

    def filter(self, r):
        r.msg = _SECRET.sub(r"\1***", str(r.getMessage()))
        r.args = ()
        return True


log = logging.getLogger("bt")


def setup(verbose: bool = False) -> None:
    if log.handlers:
        return
    paths.ensure()
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.raiseExceptions = False          # dolu diskte günlüğe yazılamayan her satır pencereye İngilizce iz dökümü basardı
    f = logging.handlers.RotatingFileHandler(paths.LOGS / "terminal.log", maxBytes=2_000_000, backupCount=4, encoding="utf-8")
    f.setFormatter(logging.Formatter("%(asctime)s %(levelname).1s %(threadName)s %(message)s"))
    c = logging.StreamHandler(sys.stderr)
    c.setLevel(logging.DEBUG if verbose else logging.WARNING)
    c.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    for h in (f, c):
        h.addFilter(_Mask())
        log.addHandler(h)

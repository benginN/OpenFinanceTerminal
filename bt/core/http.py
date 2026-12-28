"""Dış dünyaya açılan tek kapı.

Sunucu başına hız sınırı ve devre kesici, türüne göre tekrar deneme, her zaman açık sertifika
doğrulaması ve yanıtın gerçekten beklenen şey olduğunun denetimi burada. HTTP 200'e güvenilmez:
bazı sunucular hata sayfasını da 200 ile gönderir.
"""
from __future__ import annotations

import gzip
import json
import os
import random
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Optional

from .. import AD, SAYFA, VERSION
from . import errors, health, kaynak, paths, req
from .db import mdb
from .errors import FetchError, Slow
from .log import log

KITAPLIK = "Python-urllib/%d.%d" % sys.version_info[:2]
# Sitelere söylenen ad: programın adı, sürümü ve herkese açık sayfası. Sayfa daha belli değilse ad da verilmez, istekler genel adla gider
ISTEMCI = f"{re.sub(r'[^A-Za-z0-9]+', '-', AD).strip('-')}/{VERSION} ({SAYFA})" if SAYFA else ""
PLAIN, NEUTRAL = ISTEMCI or KITAPLIK, ISTEMCI or "finance-terminal/1.0"
MAX_BYTES = 80 * 1024 * 1024


class Host:
    """Bir sunucuya nasıl davranılacağı."""

    def __init__(self, gap=0.25, conc=2, timeout=20, ua=PLAIN, cool=60):
        self.gap, self.timeout, self.ua, self.cool = gap, timeout, ua, cool
        self.sem = threading.BoundedSemaphore(conc)
        self.lock = threading.Lock()
        self.next = 0.0

    def slot(self):
        """Sıradaki isteğin başlayabileceği ana kadar bekler."""
        with self.lock:
            t = time.monotonic()
            at = max(t, self.next)
            self.next = at + self.gap
        if at > t:
            time.sleep(at - t)


HOSTS: Dict[str, Host] = {
    "www.borsaistanbul.com": Host(0.4, 3, 40),
    "www.kap.org.tr": Host(0.8, 2, 30, KITAPLIK, cool=120),          # tanımadığı istemci adını geri çeviriyor
    "www.takasbank.com.tr": Host(1.5, 1, 45, NEUTRAL, cool=600),
    "spk.gov.tr": Host(3.0, 1, 30, NEUTRAL, cool=900),
    "www.tcmb.gov.tr": Host(2.0, 1, 30, cool=300),
    "evds3.tcmb.gov.tr": Host(0.3, 3, 45, NEUTRAL),
    "www.tefas.gov.tr": Host(1.3, 1, 30, cool=90),
    "fred.stlouisfed.org": Host(0.4, 2, 30),
    "nfs.faireconomy.media": Host(5.0, 1, 15, NEUTRAL, cool=900),
    "www.federalreserve.gov": Host(0.5, 1, 15, NEUTRAL),
    "markets.newyorkfed.org": Host(0.5, 1, 30, NEUTRAL), "www.newyorkfed.org": Host(1.0, 1, 60, NEUTRAL),
    "data-api.ecb.europa.eu": Host(0.5, 2, 45, NEUTRAL), "www.ecb.europa.eu": Host(0.5, 2, 45, NEUTRAL),
    "home.treasury.gov": Host(1.0, 1, 40, NEUTRAL), "www.bankofengland.co.uk": Host(2.0, 1, 60, NEUTRAL, cool=3600),
    "www.resmiistatistik.gov.tr": Host(1.0, 1, 45, NEUTRAL),
    "data-api.binance.vision": Host(0.1, 4, 15),
    "api.coingecko.com": Host(2.5, 1, 15, cool=90),
    "raw.githubusercontent.com": Host(1.0, 1, 90, NEUTRAL), "api.twelvedata.com": Host(8.0, 1, 30, NEUTRAL, cool=600),
}
for _h in ("www.ntv.com.tr", "www.dunya.com", "www.ft.com", "www.aa.com.tr", "www.ekonomim.com", "www.milliyet.com.tr", "www.theguardian.com",
           "rss.nytimes.com", "tr.investing.com", "news.google.com", "apps.bea.gov"):
    HOSTS[_h] = Host(0.5, 2, 15, NEUTRAL)
_hosts_lock = threading.Lock()


def _host(name: str) -> Host:
    h = HOSTS.get(name)
    if h is None:
        with _hosts_lock:
            h = HOSTS.setdefault(name, Host())
    return h


# --- sertifika ----------------------------------------------------------------
_ctx: Optional[ssl.SSLContext] = None


def ssl_context() -> ssl.SSLContext:
    """Sistem kökleri + klasördeki Mozilla kökleri. Doğrulama hiçbir koşulda kapatılmaz."""
    global _ctx
    if _ctx is None:
        c = ssl.create_default_context()
        for f in (paths.VENDOR / "cacert.pem", "/etc/ssl/cert.pem"):
            if os.path.exists(str(f)):
                try:
                    c.load_verify_locations(cafile=str(f))
                except ssl.SSLError as e:
                    log.warning("Sertifika dosyası okunamadı %s: %s", f, e)
        _ctx = c
    return _ctx


# --- bilgisayarın saati ---------------------------------------------------------
_saat: Dict[str, float] = {}                 # sunucu → yanıtını gönderdiği an ile buradaki saatin farkı, sn
ESKI_BELGE = "Sitenin güvenlik belgesi bu bilgisayarın tarihine göre geçerli değil. Bilgisayarın tarihi doğruysa sorun kaynaktadır."


def _clock(host: str, h: Dict[str, str]) -> None:
    try:
        _saat[host] = parsedate_to_datetime(h["date"]).timestamp() + float(h.get("age") or 0) - time.time()
    except (KeyError, TypeError, ValueError, OverflowError):
        pass


def saat_farki() -> float:
    """Bilgisayarın saati ne kadar geri (+) ya da ileri (−), sn; on dakikadan azı 0. Önbellekten gelen yanıtın anı eskidir: ileri demek için en az üç sunucunun
    hepsi, geri demek için yarısı aynı yönü göstermeli."""
    v = sorted(list(_saat.values()))
    if len(v) < 3:
        return 0.0
    return v[-1] if v[-1] < -600 else v[len(v) // 2] if v[len(v) // 2] > 600 else 0.0


# --- devre kesici ---------------------------------------------------------------
class Breaker:
    """Art arda gerçek bağlantı hatasında sunucuyu dinlendirir. 'Kayıt yok' hatası saymaz."""
    LIMIT = 4
    MOST = 7200.0

    def __init__(self):
        self.lock = threading.Lock()
        self.s: Dict[str, dict] = {}
        self.loaded = False

    def _load(self):
        if not self.loaded:
            for r in mdb.rows("SELECT * FROM breaker"):
                self.s[r["host"]] = r
            self.loaded = True

    @staticmethod
    def _left(b: Optional[dict]) -> float:
        """Kalan dinlenme süresi. En çok iki saat olabilir; daha uzunu, saat ileriyken yazılmış ve sonra düzeltilmiş demektir."""
        x = (b["open_until"] or 0) - time.time() if b else 0
        return x if x <= Breaker.MOST + 60 else 0

    def _get(self, host):
        return self.s.setdefault(host, {"host": host, "fails": 0, "open_until": 0.0, "reason": "", "trips": 0})

    def check(self, host: str) -> None:
        with self.lock:
            self._load()
            b = self.s.get(host)
            left = self._left(b)
        if left > 0:
            raise FetchError(errors.OPEN, f"{b['reason']} {int(left // 60) + 1} dk sonra yeniden denenecek.", retry_after=left)

    def good(self, host: str) -> None:
        with self.lock:
            self._load()
            b = self.s.get(host)
            if not b or not (b["fails"] or b["open_until"]):
                return
            b.update(fails=0, open_until=0.0, reason="", trips=0)
        self._save(b)

    def bad(self, host: str, e: FetchError) -> None:
        with self.lock:
            self._load()
            b = self._get(host)
            b["fails"] += 1
            wait = 0.0
            if e.kind == errors.RATE:
                wait = e.retry_after or _host(host).cool * (2 ** min(b["trips"], 4))
            elif e.kind == errors.BLOCKED:
                wait = 1800.0
            elif e.kind == errors.TRANSIENT and b["fails"] >= self.LIMIT:
                wait = 60.0 * (2 ** min(b["trips"], 5))
            if not wait:
                return
            b["open_until"] = time.time() + min(wait, self.MOST)
            b["trips"] += 1
            b["fails"] = 0
            b["reason"] = errors.MESSAGES.get(e.kind, "") + "."
        log.warning("Devre kesici: %s %.0f sn (%s)", host, wait, e.kind)
        self._save(b)

    def _save(self, b):
        mdb.ex("INSERT OR REPLACE INTO breaker(host,fails,open_until,reason,trips) VALUES(?,?,?,?,?)",
               b["host"], b["fails"], b["open_until"], b["reason"], b["trips"])

    def reset(self, host: Optional[str] = None) -> None:
        with self.lock:
            self._load()
            hs = [host] if host else list(self.s)
            for h in hs:
                self.s.pop(h, None)
        for h in hs:
            mdb.ex("DELETE FROM breaker WHERE host=?", h)

    def open_hosts(self) -> list:
        with self.lock:
            self._load()
            return [dict(b, left=self._left(b)) for b in self.s.values() if self._left(b) > 0]


breaker = Breaker()


# --- yanıt ----------------------------------------------------------------------
class Resp:
    def __init__(self, status: int, headers: Dict[str, str], body: bytes, url: str, ms: float, via: str):
        self.status, self.headers, self.body, self.url, self.ms, self.via = status, headers, body, url, ms, via

    def text(self, enc: str = "utf-8") -> str:
        b = self.body
        if enc.lower().replace("-", "") == "utf8" and b[:3] == b"\xef\xbb\xbf":
            b = b[3:]
        return b.decode(enc, "replace")

    def json(self) -> Any:
        try:
            return json.loads(self.text())
        except ValueError as e:
            raise FetchError(errors.CONTRACT, f"JSON okunamadı: {e}")


def _inflate(b: bytes, enc: str) -> bytes:
    enc = (enc or "").lower()
    if enc == "gzip" or (not enc and b[:2] == b"\x1f\x8b"):
        return gzip.decompress(b)
    if enc == "deflate":
        try:
            return zlib.decompress(b)
        except zlib.error:
            return zlib.decompress(b, -15)
    return b


class _Drip(TimeoutError):
    """Yanıt başladı ama toplam sürede bitmedi."""


def _read(r, until: float) -> bytes:
    """Gövdeyi parça parça okur. Soketin süresi tek parçayı sınırlar; damla damla gelen yanıtı toplam süre durdurur.
    Bağlantı erken kapanırsa Python uyarmaz: söylenen uzunluktan kısa gelen yanıt burada yarım sayılır."""
    out, n = [], 0
    while True:
        b = r.read1(1 << 16)
        if not b:
            break
        out.append(b)
        n += len(b)
        if n > MAX_BYTES:
            raise FetchError(errors.CONTRACT, "Yanıt beklenenden çok büyük")
        if time.monotonic() > until:
            raise _Drip("Yanıt çok yavaş geldi, yarıda bırakıldı")
    want = r.headers.get("Content-Length") or ""
    if want.isdigit() and not r.headers.get("Transfer-Encoding") and n != int(want):
        raise ConnectionError(f"Yanıt yarım kaldı: {n} / {want} bayt")
    return b"".join(out)


def _urllib(url, data, headers, timeout, total) -> Resp:
    t = time.monotonic()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=timeout, context=ssl_context())
    except urllib.error.HTTPError as e:
        r = e
    with r:
        body = _read(r, t + total)
        h = {k.lower(): v for k, v in r.headers.items()}
        status = r.status if hasattr(r, "status") else r.code
    return Resp(status, h, _inflate(body, h.get("content-encoding", "")), url, (time.monotonic() - t) * 1000, "py")


def _curl(url, data, headers, timeout) -> Resp:
    """Sertifika zinciri Python'da kurulamazsa sistemin curl'ü denenir. Doğrulama orada da açık."""
    exe = shutil.which("curl")
    if not exe:
        raise FetchError(errors.TRANSIENT, "Sertifika doğrulanamadı")
    t = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        hf, bf = os.path.join(td, "h"), os.path.join(td, "b")
        cmd = [exe, "-sS", "-L", "--compressed", "--max-time", str(int(timeout)), "--max-filesize", str(MAX_BYTES), "-D", hf, "-o", bf]
        for k, v in headers.items():
            if k.lower() != "accept-encoding":
                cmd += ["-H", f"{k}: {v}"]
        if data is not None:
            cmd += ["--data-binary", "@-"]
        p = subprocess.run(cmd + ["--url", url], input=data, capture_output=True, timeout=timeout + 5)
        if p.returncode:
            s = p.stderr.decode("utf-8", "replace").strip()
            raise FetchError(errors.TRANSIENT, ESKI_BELGE if "expired" in s or "not yet valid" in s else s[:160])
        with open(hf, encoding="latin-1") as f:
            block = [b for b in f.read().replace("\r", "").split("\n\n") if b.strip()][-1].split("\n")
        with open(bf, "rb") as f:
            body = f.read()
    h = {}
    for ln in block[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            h[k.strip().lower()] = v.strip()
    return Resp(int(block[0].split()[1]), h, body, url, (time.monotonic() - t) * 1000, "curl")


_WALL = (b"request rejected", b"support id", b"access denied", b"attention required", b"just a moment", b"are you a robot",
         "sayfa görüntülenemedi".encode(), "Sayfa Görüntülenemedi".encode(), b"captcha")


def _inspect(r: Resp, expect: Optional[str]) -> None:
    """Durum kodu ve içerik birlikte yorumlanır."""
    head = r.body[:4096]
    low = head.lower()
    html = low.lstrip(b"\xef\xbb\xbf \r\n\t")[:15].startswith((b"<!doctype html", b"<html"))
    wall = html and any(w.lower() in low for w in _WALL)
    if r.status == 429:
        ra = r.headers.get("retry-after", "")
        raise FetchError(errors.RATE, status=429, retry_after=float(ra) if ra.isdigit() else 0)
    if r.status in (404, 410):
        raise FetchError(errors.NOTFOUND, status=r.status)
    if r.status == 401:
        raise FetchError(errors.AUTH, status=401)
    if r.status in (403, 666) or wall:
        raise FetchError(errors.BLOCKED, status=r.status)
    if r.status >= 500 or r.status in (408, 425):
        raise FetchError(errors.TRANSIENT, status=r.status)
    if r.status >= 400:
        raise FetchError(errors.CONTRACT, status=r.status)
    if expect is None:
        return
    s = head.lstrip(b"\xef\xbb\xbf \r\n\t")
    if not r.body:
        raise FetchError(errors.EMPTY)
    good = {
        "json": s[:1] in (b"{", b"["), "zip": head[:2] == b"PK", "xml": s[:1] == b"<" and not html, "html": s[:1] == b"<",
        "csv": s[:1] != b"<", "pdf": b"%PDF" in head[:1024], "xls": head[:4] == b"\xd0\xcf\x11\xe0",
    }[expect]
    if not good:
        raise FetchError(errors.CONTRACT, f"{expect} beklenirken {'HTML sayfası' if html else 'başka bir şey'} geldi")


def fetch(src: str, url: str, *, params: Optional[dict] = None, body: Any = None, headers: Optional[dict] = None,
          timeout: Optional[float] = None, expect: Optional[str] = None, retries: int = 2, track: bool = True) -> Resp:
    """İsteği atar, denetler. Başaramazsa türü belli bir FetchError fırlatır."""
    host = urllib.parse.urlsplit(url).hostname or ""
    kaynak.izin(src, host)
    if os.environ.get("BT_OFFLINE") == "1":
        raise errors.Offline()
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, safe="=,|@.:")
    pol = _host(host)
    h = {"User-Agent": pol.ua, "Accept": "*/*", "Accept-Encoding": "gzip"}
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json; charset=utf-8"
        h["Accept"] = "application/json"
    h.update(headers or {})
    full = timeout or pol.timeout
    health.HOSTS.setdefault(src, set()).add(host)
    try:
        breaker.check(host)
        last: Optional[FetchError] = None
        for i in range(retries + 1):
            pause = 1.2 * (2.5 ** (i - 1)) * (0.7 + 0.6 * random.random()) if i else 0
            left = req.left()                  # ekran isteğinin kaynak başında geçirebileceği süre sınırlıdır
            if left is not None and left - pause < 2:
                last = last or Slow("Biraz sonra yeniden dene.")
                break
            time.sleep(pause)
            timeout = full if left is None else min(full, left - pause)
            try:
                if not pol.sem.acquire(timeout=None if left is None else timeout):
                    raise Slow("Aynı kaynağa giden başka istekler sürüyor; biraz sonra yeniden dene.")
                try:
                    pol.slot()
                    try:
                        r = _urllib(url, data, h, timeout, full * 4 if left is None else max(timeout, left - pause))
                    except ssl.SSLError:
                        r = _curl(url, data, h, timeout)
                    except urllib.error.URLError as e:
                        if not isinstance(e.reason, ssl.SSLError):
                            raise
                        r = _curl(url, data, h, timeout)
                finally:
                    pol.sem.release()
                _clock(host, r.headers)
                _inspect(r, expect)
                breaker.good(host)
                if track:
                    health.ok(src, r.ms)
                return r
            except FetchError as e:
                last = e
            except (socket.timeout, TimeoutError, subprocess.TimeoutExpired) as e:
                last = FetchError(errors.TRANSIENT, str(e) if isinstance(e, _Drip) else f"{int(timeout)} sn içinde yanıt gelmedi") if timeout > min(full, 8) - 0.1 else Slow("Biraz sonra yeniden dene.")
            except (urllib.error.URLError, ConnectionError, OSError, EOFError, zlib.error) as e:
                last = FetchError(errors.TRANSIENT, str(getattr(e, "reason", e))[:160])
            except Exception as e:      # http.client.IncompleteRead vb.
                last = FetchError(errors.TRANSIENT, f"{type(e).__name__}: {e}"[:160])
            if last.kind != errors.TRANSIENT:
                break
        assert last is not None
        if isinstance(last, Slow):
            raise last                 # kaynak denenmedi; suç onda değil
        if offline(last):
            last.net, last.detail = True, "Bilgisayarın internet bağlantısı yok gibi görünüyor."
            raise last                 # internet yoksa suç sunucuda değil
        breaker.bad(host, last)
        raise last
    except FetchError as e:
        e.source = e.source or health.SOURCES.get(src, (src,))[0]
        if track and e.kind not in (errors.OPEN, errors.NOTFOUND) and not isinstance(e, Slow):
            health.fail(src, e)
        raise


def offline(e: FetchError) -> bool:
    """Ad çözümleme hatası genelde 'internet yok' demektir."""
    d = e.detail.lower()
    return any(s in d for s in ("nodename nor servname", "name or service", "getaddrinfo", "network is unreachable", "no route to host",
                                "temporary failure in name", "could not resolve"))

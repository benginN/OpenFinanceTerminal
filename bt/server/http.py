"""Yerel sunucu. Yalnız standart kütüphane; varsayılan olarak yalnız bu bilgisayardan erişilir.

Güvenlik: Host başlığı denetlenir (DNS rebinding), yazan isteklerde Origin ve özel başlık aranır (CSRF),
sayfa dışarıdan hiçbir şey yükleyemez (CSP). Dosyalar yalnız web/ altından verilir. Ağdaki öteki cihazlar
bağlantı anahtarını girmeden hiçbir veriyi okuyamaz ve yazamaz. Sunucu kipinde (net.sunucu) anahtar bu bilgisayardan da istenir.
"""
from __future__ import annotations

import gzip
import hashlib
import ipaddress
import json
import math
import os
import queue
import socket
import sqlite3
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit

from .. import dil
from ..core import bus, errors, net, paths, req, settings
from ..core.errors import FetchError, UserError
from ..core.log import log

GET: Dict[str, Callable] = {}
POST: Dict[str, Callable] = {}
CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
MAX_BODY = 8 * 1024 * 1024
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2",
         ".webmanifest": "application/manifest+json"}          # sistemin tablosuna sorulmaz: Windows'ta başka programlar .js'yi düz metin yapabiliyor, tarayıcı o zaman çalıştırmaz


def get(path: str):
    def deco(f):
        GET[path] = f
        return f
    return deco


def post(path: str):
    def deco(f):
        POST[path] = f
        return f
    return deco


def clean(x: Any) -> Any:
    """NaN ve sonsuz sayılar JSON'da geçersizdir, None olur."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [clean(v) for v in x]
    return x


def dumps(v: Any) -> bytes:
    try:
        s = json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError):
        s = json.dumps(clean(v), ensure_ascii=False, separators=(",", ":"), allow_nan=False, default=str)
    return s.encode("utf-8")


class Raw:
    """JSON dışı yanıt: indirilen dosya. acik: dosya diye saklanmaz, isteyen yerinde okur (hesap tablosu, betik)."""

    def __init__(self, body: bytes, ctype: str, name: str = "", kod: int = 200, acik: bool = False):
        self.body, self.ctype, self.name, self.kod, self.acik = body, ctype, name, kod, acik


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"      # Windows'ta bu seçenek, başka programın açık kapısına ortak olur
    request_queue_size = 64

    def __init__(self, host: str, port: int, lan: bool):
        self.lan = lan
        self.sunucu, self.adlar = net.sunucu(), net.adlar()
        self.gate = threading.BoundedSemaphore(48)
        self.started = time.time()
        super().__init__((host, port), Handler)
        self.cookie = f"bt{self.server_address[1]}"      # aynı bilgisayardaki iki terminal birbirinin çerezini ezmesin

    def handle_error(self, request, client_address):
        e = traceback.format_exc()
        if not any(x in e for x in ("BrokenPipe", "ConnectionReset", "ConnectionAborted", "timed out")):
            log.warning("Bağlantı hatası: %s", e.splitlines()[-1])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "bt"
    sys_version = ""
    timeout = 65
    LOCAL = ("127.0.0.1", "::1")

    def log_message(self, *a):
        pass

    # -- güvenlik --
    def _host_ok(self) -> bool:
        h = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if h in ("127.0.0.1", "localhost", "::1"):
            return True
        if not self.server.lan:
            return False
        try:
            return ipaddress.ip_address(h).is_private or self.server.sunucu          # DNS rebinding hep bir adla gelir; sunucuda adres serbest, veriyi anahtar korur
        except ValueError:
            return self.server.sunucu and h in self.server.adlar or h == socket.gethostname().lower() or h.endswith(".local")

    def _key_ok(self) -> bool:
        """Bu bilgisayarın dışından gelen istek, bağlantı anahtarının verdiği çerezi taşımalı."""
        if self.client_address[0] in self.LOCAL and not self.server.sunucu:
            return True
        c = dict(x.strip().split("=", 1) for x in (self.headers.get("Cookie") or "").split(";") if "=" in x)
        return net.known(c.get(self.server.cookie, ""))

    def _origin_ok(self) -> bool:
        o = self.headers.get("Origin")
        return self.headers.get("X-BT") == "1" and (not o or urlsplit(o).netloc == self.headers.get("Host"))

    # -- yanıt --
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra: Optional[List[Tuple[str, str]]] = None, cache: str = "no-store") -> None:
        h = [("Content-Type", ctype), ("Cache-Control", cache), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", CSP), ("Cross-Origin-Resource-Policy", "same-origin")]
        if len(body) > 900 and "gzip" in (self.headers.get("Accept-Encoding") or "") and not ctype.startswith(("font/", "image/")):
            body = gzip.compress(body, 5)
            h += [("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")]
        self.send_response(code)
        for k, v in h + (extra or []):
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, v: Any, code: int = 200) -> None:
        self._send(code, dumps(dil.out(v)))

    def _error(self, code: int, msg: str, hint: str = "") -> None:
        self._json({"error": {"msg": msg, "hint": hint}}, code)

    # -- yönlendirme --
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "Bu adresle erişime izin yok", "Sunucunun BT_HOST ayarına bu adı ekleyip yeniden başlat." if self.server.sunucu else "")
        u = urlsplit(self.path)
        p, q = unquote(u.path), dict(parse_qsl(u.query, keep_blank_values=True))
        if p.startswith("/api/") and not self._key_ok():
            return self._error(401, "Bu cihaz terminale bağlı değil", "Sayfayı yenileyip bağlantı anahtarını gir.")
        if p == "/api/events":
            return self._events()
        if p.startswith("/api/"):
            return self._call(GET, p[5:], q)
        if p in ("/", "/index.html") and not self._key_ok():
            if q.get("anahtar"):
                return self._enter(q["anahtar"], True)
            p = "/giris.html"
        elif q.get("anahtar"):
            return self._move("/")
        self._static(p)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= MAX_BODY:
            self.close_connection = True
            return self._error(413 if n > 0 else 400, "İstek çok büyük" if n > 0 else "İstek okunamadı")
        name = unquote(urlsplit(self.path).path)[5:]
        if not self._key_ok() and (name != "giris" or n > 1000):          # tanınmayan cihazın gövdesi okunmaz
            self.close_connection = True
            return self._error(401, "Bu cihaz terminale bağlı değil", "Sayfayı yenileyip bağlantı anahtarını gir.")
        body = self.rfile.read(n) if n else b""
        if not self._host_ok() or not self._origin_ok():
            return self._error(403, "Bu istek kabul edilmedi")
        try:
            v = json.loads(body or b"{}")
            if not isinstance(v, dict):
                raise ValueError
        except ValueError:
            return self._error(400, "İstek okunamadı")
        if name == "giris":
            return self._enter(str(v.get("k") or ""), False)
        self._call(POST, name, v)

    def _move(self, to: str, extra: Optional[List[Tuple[str, str]]] = None) -> None:
        self._send(303, b"", "text/plain; charset=utf-8", [("Location", to)] + (extra or []))

    def _enter(self, k: str, page: bool) -> None:
        """Ağdaki cihazın ilk girişi: doğru anahtar tarayıcıya bir çerez bırakır."""
        try:
            ok = net.enter(k)
        except UserError as e:
            return self._move("/?hata=cok") if page else self._error(e.status, str(e), e.hint)
        if not ok:
            return self._move("/?hata=1") if page else self._error(401, "Anahtar yanlış", "Büyük küçük harf fark etmez; anahtarda I, L, O, 0 ve 1 bulunmaz.")
        c = [("Set-Cookie", f"{self.server.cookie}={net.token()}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")]
        if self.server.sunucu and self.headers.get("X-Forwarded-Proto") == "https":
            c = [(k, ";".join((v, "secure"))) for k, v in c]
        return self._move("/", c) if page else self._send(200, dumps({"ok": True}), extra=c)

    def _call(self, table: dict, name: str, params: dict) -> None:
        f, rest = table.get(name), None
        if f is None and "/" in name:
            head, rest = name.split("/", 1)
            f = table.get(head + "/*")
        if f is None:
            return self._error(404, "Bilinmeyen adres")
        if not self.server.gate.acquire(timeout=30):
            return self._error(503, "Sunucu meşgul, birazdan yeniden dene")
        try:
            with req.screen():
                v = f(params) if rest is None else f(rest, params)
            code = 200
        except UserError as e:
            v, code = {"error": {"msg": str(e), "hint": e.hint}}, e.status
        except FetchError as e:
            v, code = {"error": {"msg": e.message(), "hint": ""}}, 502
        except Exception as e:
            log.exception("İstek hatası %s", name)
            msg, hint = errors.db_why(e) if isinstance(e, sqlite3.DatabaseError) else ("", "")
            v, code = {"error": {"msg": msg or "Beklenmeyen hata. Ayrıntı data/log altında.", "hint": hint or type(e).__name__}}, 500
        finally:
            self.server.gate.release()
        if isinstance(v, Raw):
            nm = "".join(c if c.isascii() and c.isalnum() or c in "-_." else "_" for c in v.name) or "dosya"
            yer = f'attachment; filename="{nm}"'
            return self._send(v.kod, v.body, v.ctype, [("Content-Disposition", yer.replace("attachment", "inline", 1) if v.acik else yer)] if v.name or not v.acik and v.kod == 200 else None)
        self._json(v, code)

    def _static(self, p: str) -> None:
        p = p.lstrip("/") or "index.html"
        if p == "dil.js":                          # sayfanın kendi yazılarının sözlüğü; modüllerden önce yüklenir
            return self._file(dil.js(), ".js", "no-cache")
        try:
            if "\\" in p or ":" in p:              # Windows'ta ağ paylaşımı, sürücü ya da dosya akışı; varlığına bakmak bile o bilgisayara bağlanır
                raise ValueError(p)
            f = (paths.WEB / p).resolve()
            f.relative_to(paths.WEB.resolve())
        except (ValueError, OSError):
            return self._error(404, "Dosya yok")
        if not f.is_file() or f.name.startswith("."):
            return self._error(404, "Dosya yok")
        b = f.read_bytes()
        if f.suffix == ".html":
            try:
                k = dil.secili()
                b = dil.html(b.decode("utf-8"), k).replace('<html lang="tr">', settings.html(k, dil.BICIM[k].get("yon", "")), 1).encode("utf-8")
            except Exception:                  # ayar deposu okunamıyor: sayfa yine açılsın, nedenini kendi söyler
                log.exception("Görünüm ayarı okunamadı")
        self._file(b, f.suffix.lower(), "max-age=604800" if p.startswith("fonts/") else "no-cache")

    def _file(self, b: bytes, ext: str, cache: str) -> None:
        tag = '"' + hashlib.sha1(b).hexdigest()[:16] + '"'
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ct = TYPES.get(ext, "application/octet-stream")
        if ct.startswith("text/") or ct.endswith(("json", "javascript")):
            ct += "; charset=utf-8"
        self._send(200, b, ct, [("ETag", tag)], cache)

    def _events(self) -> None:
        """Tarayıcıya anlık bildirim akışı. Her 15 saniyede bir nabız gider; kopan bağlantı temizlenir."""
        q = bus.subscribe()
        self.close_connection = True
        try:
            self.send_response(200)
            for k, v in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no"), ("Connection", "close")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b"retry: 3000\nevent: hello\ndata: " + dumps({"web": paths.web_id()}) + b"\n\n")
            self.wfile.flush()
            while not getattr(self.server, "closing", False):
                try:
                    ev, data = q.get(timeout=15)
                    if ev is None:
                        break
                    self.wfile.write(b"event: " + ev.encode() + b"\ndata: " + dumps(dil.out(data)) + b"\n\n")
                except queue.Empty:
                    self.wfile.write(b": nabiz\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass
        finally:
            bus.unsubscribe(q)

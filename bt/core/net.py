"""Yerel ağ: bu bilgisayarın adresi ve ağdaki cihazların taşıması gereken bağlantı anahtarı."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import socket
import threading
import time
from collections import deque

from . import settings
from .errors import UserError

ALPHA = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # birbirine benzeyen harf ve rakamlar yok: I L O 0 1
WRONG, SPAN = 10, 600.0
_lock = threading.Lock()
_wrong: deque = deque()


def sunucu() -> bool:
    """Sunucu kipi (BT_SERVER=1; Docker böyle başlatır): anahtar herkesten istenir. Önündeki ters vekil bütün istekleri bu bilgisayardan gelmiş gösterebilir."""
    return os.environ.get("BT_SERVER") == "1"


def adlar() -> frozenset:
    """Sunucu kipinde kabul edilen alan adları: BT_HOST, virgülle ya da boşlukla ayrılmış."""
    return frozenset(x.strip(".").lower() for x in os.environ.get("BT_HOST", "").replace(",", " ").split())


def lan_ip() -> str:
    """Yerel ağ adresi. UDP soketi yalnız yönlendirme tablosuna bakar, paket gitmez."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def key(new: bool = False) -> str:
    """Bağlantı anahtarı; ilk istendiğinde üretilir ve kişisel veritabanında durur."""
    with _lock:
        k = "" if new else settings.load("lan.key", "")
        if not k:
            k = "".join(secrets.choice(ALPHA) for _ in range(8))
            settings.put("lan.key", k)
        return k


def url(port: int) -> str:
    """Ağdaki cihazda bir kez açılacak adres; anahtar tarayıcıya yazılır, sonra adres kısalır."""
    return f"http://{lan_ip()}:{port}/?anahtar={key()}"


def token() -> str:
    """Tarayıcıda saklanan değer. Anahtarın kendisi değil özetidir; anahtar yenilenince geçmez olur."""
    return hashlib.sha256(("benginterminal " + key()).encode()).hexdigest()[:40]


def known(tok: str) -> bool:
    return bool(tok) and hmac.compare_digest(tok.encode(), token().encode())


def enter(k: str) -> bool:
    """Elle girilen anahtarı sınar. Art arda yanlış girişte bir süre hiçbir deneme kabul edilmez."""
    now = time.monotonic()
    good = key()
    with _lock:
        while _wrong and now - _wrong[0] > SPAN:
            _wrong.popleft()
        if len(_wrong) >= WRONG:
            raise UserError("Çok fazla yanlış deneme oldu", 429, hint="10 dakika sonra yeniden dene. Anahtar, terminalin çalıştığı bilgisayarda AYAR ekranının “Taşıma ve erişim” bölümünde yazar.")
        ok = hmac.compare_digest("".join(c for c in str(k).upper() if c.isalnum()).encode(), good.encode())
        if not ok:
            _wrong.append(now)
        return ok

"""Ortasından bozulmuş SQLite dosyasından okunabilen satırları toplar.

Tablo anahtar sırasıyla okunur; okunamayan sayfaya gelince anahtarda ileri sıçranır, sayfanın öbür yanından geriye doğru
gelinir ve sıçranan yerden sürülür. Böylece bir bozuk sayfa yalnız kendi satırlarını götürür.
"""
from __future__ import annotations

import sqlite3
from typing import Callable, List, Optional, Tuple

PART = 5000
JUMPS = 5000          # bir tabloda aşılacak en çok bozuk yer


def _after(v, j: int):
    """v'den sonraki j'inci, giderek büyüyen sıçrama. Sayıda 1, 2, 4…; metinde sondan harf düşürüp kalan son harfi artırır. Yer kalmadıysa None."""
    if isinstance(v, (int, float)):
        x = int(v) + 2 ** j
        return x if x < 2 ** 62 else None
    s = str(v)
    s = s[:len(s) - j] if j else s
    while s:
        c = ord(s[-1]) + 1
        if c < 0x10FFFF:
            return s[:-1] + chr(0xE000 if 0xD800 <= c < 0xE000 else c)
        s = s[:-1]
    return None


def copy(src: sqlite3.Connection, table: str, cols: List[str], key: List[str], put: Callable[[List[tuple]], None]) -> Tuple[bool, Optional[Exception]]:
    """Satırları put'a parça parça verir. key: birincil anahtar sütunları (boşsa rowid). Dönen: tablo eksiksiz okundu mu, ilk hata."""
    k = key or ["rowid"]
    a, up, down = k[0], ",".join(k), ",".join(x + " DESC" for x in k)
    sel, first = f"SELECT {a},{','.join(cols)} FROM {table}", None
    buf: List[tuple] = []

    def scan(where: str, args: tuple, order: str):
        """(son okunan ilk anahtar, hata)"""
        last = None
        try:
            for r in src.execute(f"{sel} {where} ORDER BY {order}", args):
                last = r[0]
                buf.append(r[1:])
                if len(buf) >= PART:
                    put(buf[:])
                    buf.clear()
        except sqlite3.DatabaseError as e:
            return last, e
        return last, None

    def edge(order: str):
        try:
            r = src.execute(f"SELECT {a} FROM {table} ORDER BY {order} LIMIT 1").fetchone()
            return r and r[0]
        except sqlite3.DatabaseError:
            return None

    at, where, args = None, "", ()
    for _ in range(JUMPS):
        last, e = scan(where, args, up)
        if e is None:
            break
        first = first or e
        at = last if last is not None else at
        if at is None:                                        # daha ilk satırda takıldı: en küçük anahtar bilinmiyor
            top = edge(down)
            if top is None:
                break
            at = -1 if isinstance(top, (int, float)) else " "
        x, j = None, 0
        while True:
            x = _after(at, j)
            if x is None:
                break
            try:
                r = src.execute(f"SELECT {a} FROM {table} WHERE {a}>=? ORDER BY {up} LIMIT 1", (x,)).fetchone()
            except sqlite3.DatabaseError:
                j += 1
                continue
            x = r[0] if r else None
            break
        if x is None:                                         # ilerisi okunamıyor ya da yok: sondan geriye gelinir
            scan(f"WHERE {a}>=?", (at,), down)
            break
        scan(f"WHERE {a}>=? AND {a}<?", (at, x), down)        # bozuk yerin öbür yanı
        at, where, args = x, f"WHERE {a}>=?", (x,)
    if buf:
        put(buf[:])
    return first is None, first

"""Sembol ifadeleri: THYAO/USDTRY, XAUUSD*USDTRY/31.1035, (AKBNK+GARAN)/2"""
from __future__ import annotations

import re
from typing import Callable, List

from ..core.errors import UserError
from . import borsa

# Dünya hissesinin kodunda tire olabilir (NOVO-B.CO, VOLV-B.ST) ve kod sayıyla başlayabilir (0700.HK); ikisi de işlem değildir
_DIS = r"[A-Za-z0-9]+-[A-Za-z0-9]{1,3}\.(?:%s)(?![\w.])" % "|".join(sorted({x for b in borsa.every() for x in b.yahoo}, key=lambda x: (-len(x), x)))
_TOK = re.compile(r"\s*(?:(\d+(?:\.\d+)?)(?![\w:]|\.[A-Za-z])|([A-Za-zÇĞİÖŞÜçğıöşü0-9_.]+:[A-Za-z0-9_.\-]+|(?i:" + _DIS + r")|[A-Za-zÇĞİÖŞÜçğıöşü_][A-Za-zÇĞİÖŞÜçğıöşü0-9_.]*|\d[A-Za-z0-9_.]*)|([-+*/()]))")
_KOD = re.compile(r"(?:[A-Za-z]+:)?" + _DIS + r"|INT:[A-Za-z0-9.\-]+", re.I)


def is_expr(s: str) -> bool:
    s = (s or "").strip()
    return bool(re.search(r"[*/()+]|\s-\s|[A-Za-z0-9]-[A-Za-z(]", s)) and not _KOD.fullmatch(s)


def parse(s: str):
    """Ağaç döndürür: ('n', 2.0) | ('s', 'THYAO') | ('/', a, b)"""
    toks: list = []
    i = 0
    while i < len(s.rstrip()):
        m = _TOK.match(s, i)
        if not m:
            raise UserError(f"İfade okunamadı: “{s[i:i + 12]}”", hint="Örnek: THYAO/USDTRY")
        toks.append(("n", float(m.group(1))) if m.group(1) else ("s", m.group(2)) if m.group(2) else ("o", m.group(3)))
        i = m.end()
    if len(toks) > 60:
        raise UserError("İfade çok uzun")
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else ("e", None)

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def atom():
        t = peek()
        if t[0] in ("n", "s"):
            return take()
        if t == ("o", "("):
            take()
            e = add()
            if peek() != ("o", ")"):
                raise UserError("İfadede kapanmamış parantez var")
            take()
            return e
        if t == ("o", "-"):
            take()
            return ("-", ("n", 0.0), atom())
        raise UserError("İfade eksik", hint="Örnek: THYAO/USDTRY")

    def mul():
        e = atom()
        while peek() in (("o", "*"), ("o", "/")):
            o = take()[1]
            e = (o, e, atom())
        return e

    def add():
        e = mul()
        while peek() in (("o", "+"), ("o", "-")):
            o = take()[1]
            e = (o, e, mul())
        return e

    out = add()
    if pos != len(toks):
        raise UserError("İfade okunamadı", hint="Örnek: (AKBNK+GARAN)/2")
    return out


def symbols(t) -> List[str]:
    """İfadedeki semboller, ilk görünme sırasıyla."""
    if t[0] == "s":
        return [t[1]]
    if t[0] == "n":
        return []
    out = symbols(t[1])
    return out + [x for x in symbols(t[2]) if x not in out]


def value(t, get: Callable[[str], float]):
    """None ve sıfıra bölme None döndürür."""
    if t[0] == "n":
        return t[1]
    if t[0] == "s":
        return get(t[1])
    a, b = value(t[1], get), value(t[2], get)
    if a is None or b is None:
        return None
    if t[0] == "/":
        return a / b if b else None
    return a + b if t[0] == "+" else a - b if t[0] == "-" else a * b

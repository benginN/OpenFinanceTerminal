"""Strateji, faktör ve olay testlerinin hesap katmanı.

1. Kural dili: 'sma(50) > sma(200)', 'rsi(14) < 30 ve kapanis > sma(200)', 'kesisim(ema(12), ema(26))', 'hacim > 2*ort(hacim, 20)', 'kapanis[1]'.
   Her değer o günün kapanışında bilinen veriyle hesaplanır. Hesaplanamayan gün "bilinmiyor" sayılır: ne koşulu sağlar ne de değilini.
2. Motor: karar kapanışta verilir, işlem ertesi günün açılışında yapılır (açılış yoksa kapanışında).
3. Kesit: borsadan çıkanlar dahil bütün payların ortak takvimi; faktör dilimleri ve olay çevresindeki getiriler.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
from array import array
from bisect import bisect_left, bisect_right
from itertools import groupby
from operator import add, mul, truediv
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from . import bars, ca, fin, inst, metrics, series, stats, surum, ta

Col = List[Any]

# === kural dili =============================================================================================
MUL = {"bin": 1e3, "mn": 1e6, "mr": 1e9, "tn": 1e12, "%": 1.0, "": 1.0}
WORD = {"ve": "&", "and": "&", "veya": "|", "or": "|", "degil": "!", "not": "!"}
TEXT = {"&": "ve", "|": "veya", "!": "değil"}
SAME = {"==": "=", "<>": "!=", "&&": "&", "||": "|", "≤": "<=", "≥": ">=", ";": ","}
CMP = ("<", ">", "<=", ">=", "=", "!=")
_num = re.compile(r"(\d+)(?:([.,])(\d+))?")
_suf = re.compile(r"\s*(bin|mn|mr|tn|%)(?!\w)", re.I)
_op = re.compile(r"<=|>=|!=|<>|==|&&|\|\||[<>=&|!()\[\]+\-*/,;≤≥]")
_id = re.compile(r"[^\W\d]\w*(?::[\w.\-]+)?")
_str = re.compile(r"\"([^\"]*)\"|'([^']*)'|“([^”]*)”")


class Fn(NamedTuple):
    name: str
    sig: Tuple[Tuple[str, Any], ...]          # (tür, varsayılan). x seri · n gün sayısı · k sayı · b koşul · s sembol
    run: Callable
    text: str
    ex: str
    cond: bool = False


FN: Dict[str, Fn] = {}
ING: Dict[str, str] = {}                      # Türkçeden başka dilde gösterilen ad; ikisi de her dilde yazılabilir
_alias: Dict[str, str] = {}
CLOSE = ("fn", "kapanis", ())


def _key(s: str) -> str:
    return tr.fold(s).replace("_", "").replace(" ", "")


def _def(names: str, sig: str, run: Callable, text: str, ex: str = "", cond: bool = False) -> None:
    """sig: 'x=kapanis n=20' gibi; eşittirsiz olan zorunludur."""
    out = []
    for w in sig.split():
        t, eq, v = w.partition("=")
        out.append((t, None if not eq else ("fn", v, ()) if t == "x" else ("num", float(v))))
    first, *es = names.split()
    if es:
        ING[first] = es[0]
    FN[first] = Fn(first, tuple(out), run, text, ex or first, cond)
    for n in names.split():
        _alias[_key(n)] = first


def is_cond(t) -> bool:
    k = t[0]
    return k in ("&", "|", "!") or k in CMP or (k == "fn" and FN[t[1]].cond) or (k == "ref" and is_cond(t[1]))


def const(t) -> Optional[float]:
    """Yalnız sayılardan oluşan parçanın değeri."""
    if t[0] == "num":
        return t[1]
    if t[0] in "+-*/" and len(t) == 3:
        a, b = const(t[1]), const(t[2])
        if a is not None and b is not None and (t[0] != "/" or b):
            return a + b if t[0] == "+" else a - b if t[0] == "-" else a * b if t[0] == "*" else a / b
    return None


class Parser:
    HINT = "Örnek: sma(50) > sma(200) ve rsi(14) < 70"

    def __init__(self, s: str):
        self.s, self.t, self.i = s, [], 0
        fnp: List[bool] = []                    # açık parantez bir işlevin mi; içindeyken virgül değer ayırır, dışındayken ondalıktır
        i = 0
        while True:
            while i < len(s) and s[i].isspace():
                i += 1
            if i >= len(s):
                break
            a = i
            m = _num.match(s, i)
            if m:
                whole = m.group(2) == "." or (m.group(2) == "," and not any(fnp))
                v = float(m.group(1) + "." + m.group(3)) if whole else float(m.group(1))
                i = m.end() if whole else m.end(1)
                q = _suf.match(s, i)
                if q:
                    v, i = v * MUL[q.group(1).lower()], q.end()
                if i < len(s) and (s[i].isalpha() or s[i] == "_"):
                    raise UserError(f"Kuralda anlaşılmayan yer: “{s[a:a + 14]}”", hint=self.HINT)
                self.t.append(("num", v, a))
                continue
            m = _str.match(s, i)
            if m:
                self.t.append(("str", next(g for g in m.groups() if g is not None), a))
                i = m.end()
                continue
            m = _op.match(s, i)
            if m:
                o = SAME.get(m.group(0), m.group(0))
                if o == "(":
                    fnp.append(bool(self.t) and self.t[-1][0] == "id")
                elif o == ")" and fnp:
                    fnp.pop()
                self.t.append(("op", o, a))
                i = m.end()
                continue
            m = _id.match(s, i)
            if not m:
                raise UserError(f"Kuralda anlaşılmayan yer: “{s[i:i + 14]}”", hint=self.HINT)
            w = WORD.get(tr.fold(m.group(0)))
            self.t.append(("op", w, a) if w else ("id", m.group(0), a))
            i = m.end()

    def peek(self, *ops) -> bool:
        return self.i < len(self.t) and self.t[self.i][0] == "op" and self.t[self.i][1] in ops

    def take(self) -> tuple:
        if self.i >= len(self.t):
            raise UserError("Kural yarım kalmış", hint=self.HINT)
        self.i += 1
        return self.t[self.i - 1]

    def expect(self, op: str) -> None:
        if not self.peek(op):
            at = f", “{self.s[self.t[self.i][2]:][:12]}” yazan yerde" if self.i < len(self.t) else ""
            raise UserError(f"“{op}” bekleniyordu{at}", hint=self.HINT)
        self.i += 1

    def _want(self, t, cond: bool):
        if is_cond(t) != cond:
            raise UserError("Koşul bekleniyordu, sayı bulundu" if cond else "Sayı bekleniyordu, koşul bulundu", hint="Her ölçütte bir karşılaştırma olmalı: rsi(14) < 30" if cond else self.HINT)
        return t

    def either(self):
        a = self.both()
        while self.peek("|"):
            self.i += 1
            a = ("|", self._want(a, True), self._want(self.both(), True))
        return a

    def both(self):
        a = self.no()
        while self.peek("&"):
            self.i += 1
            a = ("&", self._want(a, True), self._want(self.no(), True))
        return a

    def no(self):
        if self.peek("!"):
            self.i += 1
            return ("!", self._want(self.no(), True))
        return self.cmp()

    def cmp(self):
        a, out = self.sum(), None
        while self.peek(*CMP):                   # 30 < rsi(14) < 70 zinciri de olur
            op = self.take()[1]
            b = self.sum()
            one = (op, self._want(a, False), self._want(b, False))
            out = one if out is None else ("&", out, one)
            a = b
        return out or a

    def sum(self):
        a = self.mul()
        while self.peek("+", "-"):
            op = self.take()[1]
            a = (op, self._want(a, False), self._want(self.mul(), False))
        return a

    def mul(self):
        a = self.unit()
        while self.peek("*", "/"):
            op = self.take()[1]
            a = (op, self._want(a, False), self._want(self.unit(), False))
        return a

    def unit(self):
        if self.peek("-"):
            self.i += 1
            a = self._want(self.unit(), False)
            return ("num", -a[1]) if a[0] == "num" else ("-", ("num", 0.0), a)
        a = self.atom()
        while self.peek("["):
            self.i += 1
            k = const(self.sum())
            self.expect("]")
            if k is None or k != int(k) or not 0 <= k <= 1000:
                raise UserError("Köşeli parantezin içi 0 ile 1000 arasında bir gün sayısı olmalı", hint="Dünkü kapanış: kapanis[1]")
            a = ("ref", a, int(k)) if k else a
        return a

    def atom(self):
        if self.peek("("):
            self.i += 1
            a = self.either()
            self.expect(")")
            return a
        k, v, at = self.take()
        if k == "num":
            return ("num", v)
        if k != "id":
            raise UserError(f"“{TEXT.get(v, v)}” beklenmiyordu", hint=self.HINT)
        f = FN.get(_alias.get(_key(v), ""))
        if f is None:
            near = sorted((n for n in _alias if n.startswith(_key(v)[:3])), key=len)[:3]
            raise UserError(f"“{v}” diye bir işlev ya da alan yok", hint=("Şunlar olabilir: " + ", ".join(dict.fromkeys(FN[_alias[n]].name for n in near))) if near else "Kullanılabilecekler: Kural dili sekmesi")
        return self.call(f)

    def call(self, f: Fn):
        args: list = []
        if self.peek("("):
            self.i += 1
            if f.sig and f.sig[0][0] == "s":
                k, v, _ = self.take()
                self.expect(")")
                if k not in ("id", "str"):
                    raise UserError(f"{f.name} bir sembol ister", hint=f"Örnek: {f.ex}")
                return ("fn", f.name, (("sym", v),))
            while not self.peek(")"):
                args.append(self.either())
                if self.peek(","):
                    self.i += 1
                elif not self.peek(")"):
                    self.expect(")")
            self.i += 1
        if f.sig and f.sig[0][0] == "x" and f.sig[0][1] is not None and args and const(args[0]) is not None:
            args.insert(0, f.sig[0][1])          # sma(50): seri yazılmadıysa kapanış
        if len(args) > len(f.sig):
            raise UserError(f"{f.name} en çok {len(f.sig)} değer alır", hint=f"Örnek: {f.ex}. Ondalık sayıyı işlevin içinde noktayla yaz.")
        out = []
        for j, (ty, dflt) in enumerate(f.sig):
            a = args[j] if j < len(args) else dflt
            if a is None:
                raise UserError(f"{f.name} eksik yazılmış", hint=f"Örnek: {f.ex}")
            if ty in "nk":
                v = const(a)
                if v is None:
                    raise UserError(f"{f.name}: {j + 1}. değer sabit bir sayı olmalı", hint=f"Örnek: {f.ex}")
                if ty == "n" and (v != int(v) or not 1 <= v <= 1000):
                    raise UserError(f"{f.name}: gün sayısı 1 ile 1000 arasında tam sayı olmalı")
                a = ("num", float(v))
            else:
                self._want(a, ty == "b")
            out.append(a)
        return ("fn", f.name, tuple(out))


def parse(s: str):
    """Kural metni → ağaç. Boş metin None döndürür."""
    p = Parser(s or "")
    if not p.t:
        return None
    if len(p.t) > 300:
        raise UserError("Kural çok uzun")
    a = p.either()
    if p.i < len(p.t):
        raise UserError(f"Kuralda fazlalık var: “{s[p.t[p.i][2]:][:20]}”", hint=Parser.HINT)
    if not is_cond(a):
        raise UserError("Kural bir koşul olmalı; bu bir sayı", hint=Parser.HINT)
    return a


def numbers(t, out: Optional[Dict[float, Tuple[str, str]]] = None, role: str = "k", at: str = "eşik") -> Dict[float, Tuple[str, str]]:
    """Kuraldaki sayılar, yazılış sırasıyla: {50.0: ('n', 'sma 50'), 30.0: ('k', 'eşik 30')}. n gün sayısıdır, tam kalmalıdır.
    İşaret niteliğindeki 0, 1 ve −1 sayılmaz."""
    out = {} if out is None else out
    if t is None or t[0] == "sym":
        return out
    if t[0] == "num":
        if (role == "n" or t[1] not in (0.0, 1.0, -1.0)) and out.get(t[1], ("k",))[0] != "n":
            out[t[1]] = (role, f"{at} {tr.fmt(t[1], 0 if t[1] == int(t[1]) else 2)}")
    elif t[0] == "fn":
        for (ty, _), a in zip(FN[t[1]].sig, t[2]):
            numbers(a, out, "n" if ty == "n" else "k", t[1] if ty in "nk" else "eşik")
    else:
        for a in t[1:2] if t[0] == "ref" else t[1:]:
            numbers(a, out)
    return out


def subst(t, m: Dict[float, float]):
    """Sayıları değiştirir; kuralda aynı değer birkaç yerde geçiyorsa hepsi birlikte değişir."""
    if t is None:
        return None
    if t[0] == "num":
        return ("num", m.get(t[1], t[1]))
    if t[0] == "fn":
        return ("fn", t[1], tuple(a if a[0] == "sym" else subst(a, m) for a in t[2]))
    if t[0] == "ref":
        return ("ref", subst(t[1], m), t[2])
    return (t[0],) + tuple(subst(a, m) for a in t[1:])


def _n(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:.8g}"


def show(t) -> str:
    """Ağacın metni; parse(show(t)) aynı ağacı verir. Varsayılan seri yazılmaz."""
    if t is None:
        return ""
    k = t[0]
    if k == "num":
        return _n(t[1])
    if k == "sym":
        return t[1]
    if k == "ref":
        return f"{_par(t[1], 9)}[{t[2]}]"
    if k == "fn":
        sig, a = FN[t[1]].sig, list(t[2])
        if len(a) > 1 and sig[0][0] == "x" and sig[0][1] == a[0]:
            a.pop(0)
        return t[1] + (f"({', '.join(show(x) for x in a)})" if a else "")
    if k == "!":
        return f"{TEXT[k]} {_par(t[1], 3)}"
    if k == "&":
        x, y = t[1], t[2]
        if x[0] in CMP and y[0] in CMP and x[2] == y[1] and x[0][0] == y[0][0]:
            return f"{_par(x[1], 5)} {x[0]} {_par(x[2], 5)} {y[0]} {_par(y[2], 5)}"         # 30 < rsi(14) < 70
    p = _RANK[k]
    return f"{_par(t[1], p)} {TEXT.get(k, k)} {_par(t[2], p + 1)}"


_RANK = dict({"|": 1, "&": 2, "!": 3, "+": 5, "-": 5, "*": 6, "/": 6}, **{o: 4 for o in CMP})


def _par(t, p: int) -> str:
    """Önceliği düşük parça paranteze alınır."""
    s = show(t)
    return f"({s})" if _RANK.get(t[0], 9) < p or (t[0] == "num" and t[1] < 0 and p > 5) else s


def level_bound(h: Dict[str, list], *trees) -> bool:
    """Kural fiyatın düzeyine mi bakıyor (kapanis > 100 gibi)? Bütün fiyatlar iki katına çıkınca sinyal değişiyorsa evet."""
    k = {c: [None if x is None else x * 2 for x in h[c]] if c in "ohlc" else h[c] for c in h}
    a, b = Eval(h, bench_col, other_col), Eval(k, bench_col, other_col)
    return any(a.ev(t) != b.ev(t) for t in trees if t)


def symbols(t) -> List[str]:
    if t is None or t[0] in ("num", "sym"):
        return [t[1]] if t and t[0] == "sym" else []
    kids = t[2] if t[0] == "fn" else t[1:2] if t[0] == "ref" else t[1:]
    return list(dict.fromkeys(s for a in kids for s in symbols(a)))


def _sh(v: Sequence, k: int) -> Col:
    """k gün öncesi"""
    n = len(v)
    return [None] * min(k, n) + list(v[:max(0, n - k)])


def _two(a: Col, b: Col, f: Callable) -> Col:
    return [None if x is None or y is None else f(x, y) for x, y in zip(a, b)]


class Eval:
    """Kural ağacını bir sembolün serileri üzerinde gün gün hesaplar. Aynı alt ağaç bir kez hesaplanır."""

    def __init__(self, h: Dict[str, list], bench: Optional[Callable[[List[int]], Col]] = None, other: Optional[Callable[[str, List[int]], Col]] = None):
        self.d, self.O, self.C = h["d"], h["o"], h["c"]
        self.H = [c if x is None else x for x, c in zip(h["h"], self.C)]      # yalnız kapanışı olan endekslerde gün içi uçlar yok
        self.L = [c if x is None else x for x, c in zip(h["l"], self.C)]
        self.V, self.W = h["v"], h["val"]
        self.n = len(self.d)
        self.bench, self.other = bench, other
        self.memo: Dict[Any, Col] = {}

    def f(self, name: str, *a) -> Col:
        """Başka işlevin içinden: aynı bellek kullanılsın diye ağaç düğümü olarak çağrılır."""
        return self.ev(("fn", name, tuple(x if isinstance(x, tuple) else ("num", float(x)) for x in a)))

    def ev(self, t) -> Col:
        r = self.memo.get(t)
        if r is None:
            r = self.memo[t] = self._ev(t)
        return r

    def _ev(self, t) -> Col:
        k = t[0]
        if k == "num":
            return [t[1]] * self.n
        if k == "fn":
            f = FN[t[1]]
            return f.run(self, *[self.ev(a) if ty in "xb" else int(a[1]) if ty == "n" else a[1] for (ty, _), a in zip(f.sig, t[2])])
        if k == "ref":
            return _sh(self.ev(t[1]), t[2])
        a = self.ev(t[1])
        if k == "!":
            return [None if x is None else not x for x in a]
        b = self.ev(t[2])
        if k == "&":
            return [False if x is False or y is False else None if x is None or y is None else True for x, y in zip(a, b)]
        if k == "|":
            return [True if x is True or y is True else None if x is None or y is None else False for x, y in zip(a, b)]
        if k == "+":
            return _two(a, b, add)
        if k == "-":
            return _two(a, b, lambda x, y: x - y)
        if k == "*":
            return _two(a, b, mul)
        if k == "/":
            return [None if x is None or not y else x / y for x, y in zip(a, b)]
        if k == "<":
            return [None if x is None or y is None else x < y for x, y in zip(a, b)]
        if k == ">":
            return [None if x is None or y is None else x > y for x, y in zip(a, b)]
        if k == "<=":
            return [None if x is None or y is None else x <= y for x, y in zip(a, b)]
        if k == ">=":
            return [None if x is None or y is None else x >= y for x, y in zip(a, b)]
        eq = k == "="
        return [None if x is None or y is None else (abs(x - y) < 1e-9) is eq for x, y in zip(a, b)]


def _need(v: Col, what: str) -> Col:
    if not any(v):
        raise UserError(f"Bu sembolün {what} verisi yok", hint=f"Kuraldan {what} ölçütünü çıkar ya da başka sembol seç.")
    return v


def _cross(a: Col, b: Col, up: bool) -> Col:
    out: Col = [None]
    for i in range(1, len(a)):
        w, x, y, z = a[i - 1], b[i - 1], a[i], b[i]
        out.append(None if w is None or x is None or y is None or z is None else (w <= x and y > z) if up else (w >= x and y < z))
    return out


def _count(b: Col, n: int) -> Col:
    out, s, bad = [], 0, 0
    for i, x in enumerate(b):
        s += x is True
        bad += x is None
        if i >= n:
            s -= b[i - n] is True
            bad -= b[i - n] is None
        out.append(float(s) if i >= n - 1 and not bad else None)
    return out


def _since(b: Col) -> Col:
    out, k = [], None
    for x in b:
        k = 0.0 if x is True else None if k is None else k + 1
        out.append(k)
    return out


def _vol(e: Eval, n: int) -> Col:
    r = [None] + [y / x - 1 if x and y else None for x, y in zip(e.C, e.C[1:])]
    return [None if x is None else x * math.sqrt(stats.DAYS) * 100 for x in ta.stdev(r, n, True)]


def _rel(e: Eval, n: int) -> Col:
    if e.bench is None:
        raise UserError("Endeksle karşılaştırma burada kullanılamıyor")
    a, b = ta.roc(e.C, n), ta.roc(e.f("_xu100"), n)
    return [None if x is None or y is None else ((1 + x / 100) / (1 + y / 100) - 1) * 100 for x, y in zip(a, b)]


def _other(e: Eval, s: str) -> Col:
    if e.other is None:
        raise UserError("fiyat(...) burada kullanılamıyor")
    return e.other(s, e.d)


_def("kapanis close c", "", lambda e: e.C, "Kapanış. Temettü ve bölünme düzeltilmiştir")
_def("acilis open o", "", lambda e: _need(e.O, "açılış"), "Açılış")
_def("yuksek high h", "", lambda e: e.H, "Gün içi en yüksek")
_def("dusuk low l", "", lambda e: e.L, "Gün içi en düşük")
_def("hacim volume v", "", lambda e: _need(e.V, "hacim"), "İşlem hacmi, adet (bölünme düzeltilmiş)", "hacim > 2*ort(hacim, 20)")
_def("tutar value", "", lambda e: _need(e.W, "işlem tutarı"), "İşlem değeri", "ort(tutar, 20) > 50mn")
_def("degisim change", "", lambda e: ta.roc(e.C, 1), "Günlük değişim, %", "degisim < -5")
_def("gun weekday", "", lambda e: [float(tr.to_date(d).isoweekday()) for d in e.d], "Haftanın günü: 1 pazartesi … 5 cuma", "gun = 1")
_def("ay month", "", lambda e: [float(d // 100 % 100) for d in e.d], "Ay: 1 … 12", "ay >= 11 veya ay <= 4")
_def("ay_gunu day", "", lambda e: [float(d % 100) for d in e.d], "Ayın günü", "ay_gunu >= 25")
_def("sma", "x=kapanis n=20", lambda e, x, n: ta.sma(x, n), "Basit ortalama. Seri yazılmazsa kapanış", "sma(50)")
_def("ort avg", "x n=20", lambda e, x, n: ta.sma(x, n), "Bir serinin n günlük ortalaması", "ort(hacim, 20)")
_def("ema", "x=kapanis n=20", lambda e, x, n: ta.ema(x, n), "Üstel ortalama", "ema(12)")
_def("wma", "x=kapanis n=20", lambda e, x, n: ta.wma(x, n), "Ağırlıklı ortalama", "wma(30)")
_def("rsi", "x=kapanis n=14", lambda e, x, n: ta.rsi(x, n), "Göreli güç endeksi, 0–100", "rsi(14) < 30")
_def("macd", "n=12 n=26", lambda e, a, b: _two(e.f("ema", CLOSE, a), e.f("ema", CLOSE, b), lambda x, y: x - y), "Hızlı eksi yavaş üstel ortalama", "macd(12, 26) > 0")
_def("macd_sinyal macd_signal", "n=12 n=26 n=9", lambda e, a, b, s: ta.ema(e.f("macd", a, b), s), "MACD'nin kendi ortalaması", "macd(12, 26) > macd_sinyal(12, 26, 9)")
_def("bb_ust bb_upper", "n=20 k=2", lambda e, n, k: ta.bollinger(e.C, n, k)[1], "Bollinger üst bandı", "kapanis > bb_ust(20, 2)")
_def("bb_alt bb_lower", "n=20 k=2", lambda e, n, k: ta.bollinger(e.C, n, k)[2], "Bollinger alt bandı", "kapanis < bb_alt(20, 2)")
_def("en_yuksek highest", "x=yuksek n=20", lambda e, x, n: _sh(ta.highest(x, n), 1), "Önceki n günün en yükseği; bugün sayılmaz", "kapanis > en_yuksek(20)")
_def("en_dusuk lowest", "x=dusuk n=20", lambda e, x, n: _sh(ta.lowest(x, n), 1), "Önceki n günün en düşüğü; bugün sayılmaz", "kapanis < en_dusuk(10)")
_def("atr", "n=14", lambda e, n: ta.atr(e.H, e.L, e.C, n), "Ortalama gerçek aralık, fiyat birimiyle", "atr(14)/kapanis*100 < 3")
_def("adx", "n=14", lambda e, n: ta.adx(e.H, e.L, e.C, n)[0], "Eğilimin gücü, yönü değil", "adx(14) > 25")
_def("arti_di plus_di", "n=14", lambda e, n: ta.adx(e.H, e.L, e.C, n)[1], "Yukarı yön göstergesi", "arti_di(14) > eksi_di(14)")
_def("eksi_di minus_di", "n=14", lambda e, n: ta.adx(e.H, e.L, e.C, n)[2], "Aşağı yön göstergesi")
_def("stok stoch", "n=14 n=3", lambda e, n, k: ta.stoch(e.H, e.L, e.C, n, k, 3)[0], "Stokastik %K", "stok(14, 3) < 20")
_def("stok_d stoch_d", "n=14 n=3 n=3", lambda e, n, k, d: ta.stoch(e.H, e.L, e.C, n, k, d)[1], "Stokastik %D", "kesisim(stok(14, 3), stok_d(14, 3, 3))")
_def("cci", "n=20", lambda e, n: ta.cci(e.H, e.L, e.C, n), "Emtia kanal endeksi", "cci(20) < -100")
_def("mfi", "n=14", lambda e, n: ta.mfi(e.H, e.L, e.C, _need(e.V, "hacim"), n), "Para akışı endeksi, 0–100", "mfi(14) < 20")
_def("cmf", "n=20", lambda e, n: ta.cmf(e.H, e.L, e.C, _need(e.V, "hacim"), n), "Chaikin para akışı, −1 ile 1 arası", "cmf(20) > 0.1")
_def("supertrend", "n=10 k=3", lambda e, n, k: [float(x) if x else None for x in ta.supertrend(e.H, e.L, e.C, n, k)[1]], "Süpertrend yönü: 1 yukarı, −1 aşağı", "supertrend(10, 3) = 1")
_def("sar sar psar", "", lambda e: ta.psar(e.H, e.L), "Parabolik dönüş noktası", "kapanis > sar")
_def("getiri roc", "x=kapanis n=20", lambda e, x, n: ta.roc(x, n), "n günlük değişim, %", "getiri(252) > 0")
_def("oynaklik volatility", "n=20", _vol, "n günün yıllıklandırılmış oynaklığı, %", "oynaklik(20) < 40")
_def("sapma stdev", "x=kapanis n=20", lambda e, x, n: ta.stdev(x, n), "Standart sapma", "sapma(20)")
_def("zskor zscore", "x=kapanis n=20", lambda e, x, n: [None if a is None or m is None or not s else (a - m) / s for a, m, s in zip(x, ta.sma(x, n), ta.stdev(x, n))], "Ortalamadan kaç standart sapma uzakta", "zskor(20) < -2")
_def("gore relative", "n=60", _rel, "Endekse göre n günlük getiri farkı, %. Endeks XU100'dür; yabancı hissede kendi borsasının ana endeksi", "gore(60) > 0")
_def("_xu100", "", lambda e: e.bench(e.d), "")
_def("kesisim crossover", "x x", lambda e, a, b: _cross(a, b, True), "Birinci bugün ikinciyi yukarı kesti", "kesisim(ema(12), ema(26))", True)
_def("alt_kesisim crossunder", "x x", lambda e, a, b: _cross(a, b, False), "Birinci bugün ikinciyi aşağı kesti", "alt_kesisim(ema(12), ema(26))", True)
_def("say count", "b n=10", lambda e, b, n: _count(b, n), "Koşulun son n günde kaç gün sağlandığı", "say(degisim > 0, 5) >= 4")
_def("gecen barssince", "b", lambda e, b: _since(b), "Koşul son sağlandığından beri geçen gün", "gecen(rsi(14) < 30) <= 5")
_def("mutlak abs", "x", lambda e, x: [None if a is None else abs(a) for a in x], "Mutlak değer", "mutlak(degisim) > 3")
_def("enb max", "x x", lambda e, a, b: _two(a, b, max), "İkisinden büyüğü", "enb(sma(20), sma(50))")
_def("enk min", "x x", lambda e, a, b: _two(a, b, min), "İkisinden küçüğü", "enk(sma(20), sma(50))")
_def("fiyat price", "s", _other, "Başka bir sembolün aynı günkü kapanışı", "fiyat(XU100) > sma(fiyat(XU100), 200)")


def bench_col(days: List[int]) -> Col:
    d, c = bars.closes("IDX:XU100", 0, adj="split")
    f = bars.asof(d, c)
    return [f(x) for x in days]


def other_col(s: str, days: List[int]) -> Col:
    """Yalnız işlem gören semboller: istatistik serileri o gün henüz yayımlanmamış olur, geleceği gösterir."""
    r = inst.resolve(s, tuple(k for k in inst.KINDS if k not in ("MAC", "BOND", "EUB")))
    d, c = bars.closes(r["sym"], 0, adj="all")
    f = bars.asof(d, c)
    return [f(x) for x in days]


# === motor ==================================================================================================
class Opt(NamedTuple):
    """Oranlar kesirdir: 0.001 = %0,1. fee ve slip tek yön içindir."""
    fee: float = 0.0
    slip: float = 0.0
    stop: float = 0.0
    take: float = 0.0
    trail: float = 0.0
    hold: int = 0


def locks(h: Dict[str, list], cum: Optional[Sequence[float]] = None) -> List[int]:
    """Bütün gün günlük sınırda, tek fiyattan geçen günler: 1 tavanda kilitli (alınamaz), −1 tabanda kilitli (satılamaz).

    cum: fiyatlardaki düzeltme katsayısı. Sınır fiyat adımına yuvarlandığı için o gün ekranda görülen fiyat gerekir: 0,40 TL'lik payın tavanı %7,5'tir.
    """
    out = [0]
    for i in range(1, len(h["c"])):
        s = 0
        if h["h"][i] is not None and h["h"][i] == h["l"][i]:
            k = cum[i] if cum else 1.0
            c, base = h["c"][i] / k, h["c"][i - 1] / k
            s = 1 if c > base else -1
            q = next(q for m, q in STEPS if c < m)
            if s * (c - base) < base * limit_rate(h["d"][i]) - max(0.01 * base, 1.5 * q):          # eski yıllarda adım daha iriydi: bir puanlık pay
                s = 0
        out.append(s)
    return out


def simulate(O: Col, H: Col, L: Col, C: Col, enter: Col, leave: Col, opt: Opt = Opt(), s: int = 0, grow: Optional[Col] = None, lock: Optional[Sequence[int]] = None) -> dict:
    """Kapanışta karar, ertesi günün açılışında işlem (açılış bilinmiyorsa kapanışında). Tam sermaye, yalnız alış yönü.

    s: testin ilk günü; o gün sermaye 1'dir. grow[i]: bir önceki kapanıştan i kapanışına nakdin büyümesi. lock: locks().
    Zarar kes ve kâr al gün içinde çalışır; aynı gün ikisi de görülürse zarar kes sayılır, gün boşlukla açılırsa işlem açılıştandır.
    Bu yolla ya da süre dolduğu için çıkılırsa yeni giriş için koşulun önce bozulması beklenir.
    Tavanda kilitli gün alış yapılmaz, karar o kapanışta yeniden verilir; tabanda kilitli gün satış ertesi güne kalır.
    Dönen: eq (s'den başlar), pos (kapanışta pozisyon var mı), trades, want (son kapanışın yarına emri: al | sat | ''), miss (kilit yüzünden yapılamayan emir).
    """
    n = len(C)
    buy, sell = (1 + opt.slip) * (1 + opt.fee), (1 - opt.slip) * (1 - opt.fee)
    cash, q = 1.0, 0.0
    eq: List[float] = []
    pos = bytearray(n)
    trades: List[dict] = []
    t: Optional[dict] = None
    want = why = ""
    wait = False
    miss = 0
    for i in range(s, n):
        c = C[i]
        stuck = False                           # satılamadı, emir yarına kalıyor
        if i > s:
            if not q and grow is not None:
                cash *= grow[i]
            op, lk = O[i] or None, lock[i] if lock else 0
            late = False
            px, how = None, ""
            if want == "al":
                if lk > 0:
                    miss += 1
                else:
                    p = op or c
                    q, cash, late = cash / (p * buy), 0.0, op is None
                    t = {"i0": i, "p0": p, "hi": p, "lo": p}
                    trades.append(t)
            elif want == "sat":
                if lk < 0:
                    stuck = True
                else:
                    px, how = op or c, why
            if not stuck:
                want = why = ""
            if q and px is None and not late:
                lv = max(t["p0"] * (1 - opt.stop) if opt.stop else 0.0, t["hi"] * (1 - opt.trail) if opt.trail else 0.0)
                tg = t["p0"] * (1 + opt.take) if opt.take else 0.0
                if stuck:
                    pass
                elif lv and L[i] <= lv:
                    how = "zarar kes" if not opt.trail or opt.stop and lv == t["p0"] * (1 - opt.stop) else "iz süren"
                    if lk < 0:
                        want, why, stuck = "sat", how, True
                    else:
                        px = min(op, lv) if op else c
                elif tg and H[i] >= tg:
                    px, how = max(op, tg) if op else c, "kâr al"
                if px is None:
                    t["hi"], t["lo"] = max(t["hi"], H[i]), min(t["lo"], L[i])
            miss += stuck
            if px is not None:
                cash, q = q * px * sell, 0.0
                t.update(i1=i, p1=px, why=how, ret=px * sell / (t["p0"] * buy) - 1, hi=max(t["hi"], px), lo=min(t["lo"], px))
                t, wait = None, how != "kural"
        eq.append(cash + q * c)
        en, out = enter[i], leave[i]
        if q:
            pos[i] = 1
            if stuck:
                pass
            elif out is True:
                want, why = "sat", "kural"
            elif opt.hold and i - t["i0"] + 1 >= opt.hold:
                want, why = "sat", "süre"
        else:
            if wait and en is not True:
                wait = False
            if en is True and out is not True and not wait:
                want = "al"
    if t:
        t.update(i1=None, p1=C[-1], why="açık", ret=C[-1] / (t["p0"] * buy) - 1)
    return {"eq": eq, "pos": pos, "trades": trades, "want": want, "open": t is not None, "miss": miss}


def first_known(v: Col) -> Optional[int]:
    return next((i for i, x in enumerate(v) if x is not None), None)


def run(e: Eval, enter, leave, opt: Opt, s: int = 0, grow: Optional[Col] = None, lock: Optional[Sequence[int]] = None) -> dict:
    """Ağaçlardan sonuca. Çıkış kuralı yoksa giriş koşulu bozulunca çıkılır."""
    a = e.ev(enter)
    b = e.ev(leave) if leave else [None if x is None else not x for x in a]
    return simulate(e.O, e.H, e.L, e.C, a, b, opt, s, grow, lock)


def cash_index(days: List[int], ccy: str = "TRY") -> Tuple[Optional[List[float]], str, int]:
    """Gecelik faizde duran nakdin değeri: (ilk gün 1 olan seri, açıklama, faizin bilindiği ilk gün).
    TL'de TLREF; onun başlamadığı 2019 öncesinde bankaların TL mevduat faizi."""
    ids = {"TRY": ("TLREF", "MEVDUAT"), "USD": ("FEDFUNDS",), "EUR": ("ECBRATE",)}.get(ccy)
    if not ids or not days:
        return None, "", 0
    got = []
    for k in ids:
        try:
            d, v = series.get(k)
        except (FetchError, UserError):
            continue
        if d:
            got.append((d, bars.asof(d, [series.simple(k, x, 1) for x in v], 45)))
    if not got:
        return None, "", 0
    out, k = [1.0], 1.0
    known = 0
    for a, b in zip(days, days[1:]):
        r = next((x for x in (f(a) for d, f in got if a >= d[0]) if x is not None), None)
        if r is not None:
            known = known or a
            k *= (1 + r / 36500) ** (tr.to_date(b) - tr.to_date(a)).days
        out.append(k)
    name = {"TRY": "TLREF" + (", 2019 öncesi TL mevduat faizi" if days[0] < 20181228 else ""), "USD": "ABD gecelik faizi", "EUR": "Avrupa Merkez Bankası mevduat faizi"}[ccy]
    return out, name, known


def tstat(v: Sequence[float]) -> Optional[float]:
    s = stats.std(v)
    return stats.mean(v) / (s / math.sqrt(len(v))) if s else None


def measure(d: Sequence[int], eq: Sequence[float], cash: Optional[Sequence[float]] = None, cpi: Optional[Callable[[int], Optional[float]]] = None) -> Dict[str, Any]:
    """Sermaye eğrisinin ölçüleri. Sharpe ve Sortino, o dönemde geçerli olan gecelik faizin üstündeki getiriyle hesaplanır."""
    if len(eq) < 20:
        return {}
    span = (tr.to_date(d[-1]) - tr.to_date(d[0])).days
    per = (len(eq) - 1) / (span / 365.25)
    r = [b / a - 1 for a, b in zip(eq, eq[1:])]
    x = r if cash is None else [a - (q / p - 1) for a, p, q in zip(r, cash, cash[1:])]
    s = stats.std(x)
    dn = math.sqrt(math.fsum(min(0.0, a) ** 2 for a in x) / len(x))
    dd = stats.max_dd(d, eq)
    g = stats.cagr(eq[0], eq[-1], span)
    out = {"ret": (eq[-1] / eq[0] - 1) * 100, "cagr": g, "vol": (stats.std(r) or 0) * math.sqrt(per) * 100, "sharpe": stats.mean(x) / s * math.sqrt(per) if s and s > 1e-12 else None,
           "sortino": stats.mean(x) / dn * math.sqrt(per) if dn > 1e-12 else None, "dd": dd["dd"], "peak": dd["peak"], "low": dd["low"], "rec": dd["rec"], "years": span / 365.25, "per": per}
    out["calmar"] = g / -dd["dd"] if g is not None and dd["dd"] < 0 else None
    if cpi:
        a, b = cpi(d[0]), cpi(d[-1])
        if a and b:
            out["real"] = stats.cagr(1.0, eq[-1] / eq[0] / (b / a), span)
    return out


def trade_stats(ts: List[dict]) -> Dict[str, Any]:
    """Kapanmış işlemlerin özeti."""
    done = [t for t in ts if t["i1"] is not None]
    r = [t["ret"] for t in done]
    if not r:
        return {"n": 0}
    w, l = [x for x in r if x > 0], [x for x in r if x <= 0]
    streak = worst = 0
    for x in r:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    grown = lambda v: math.exp(math.fsum(math.log(1 + x) for x in v)) - 1
    top = sorted(r)[-2:]
    return {"n": len(r), "hit": 100 * len(w) / len(r), "win": stats.mean(w) * 100 if w else None, "loss": stats.mean(l) * 100 if l else None, "payoff": stats.mean(w) / -stats.mean(l) if w and l and stats.mean(l) < 0 else None,
            "pf": sum(w) / -sum(l) if l and sum(l) < 0 else None, "avg": stats.mean(r) * 100, "days": stats.mean([t["i1"] - t["i0"] for t in done]), "best": max(r) * 100, "worst": min(r) * 100, "streak": worst,
            "all": grown(r) * 100, "less2": grown([x for x in r if x not in top]) * 100 if len(r) > 4 else None}


def monthly(d: Sequence[int], eq: Sequence[float]) -> Dict[int, float]:
    """{202611: aylık getiri %}; ilk ay ilk günden başlar."""
    out, base, prev = {}, eq[0], None
    for i, x in enumerate(d):
        ym = x // 100
        if prev is not None and ym != prev:
            base = eq[i - 1]
        out[ym] = (eq[i] / base - 1) * 100
        prev = ym
    return out


def grid_values(v: float, role: str, k: int = 7) -> List[float]:
    """Bir sayının çevresinde denenecek değerler; sayının kendisi hep içindedir."""
    if role == "n":
        out = sorted({max(2, int(round(v * m))) for m in (0.4, 0.6, 0.8, 1.2, 1.5, 2.0)} | {int(v)})
        return [float(x) for x in out]
    st = abs(v) / 6
    p = 10 ** math.floor(math.log10(st))
    st = min((1, 2, 2.5, 5, 10), key=lambda m: abs(m * p - st)) * p
    return [float(f"{v + st * j:.8g}") for j in range(-(k // 2), k // 2 + 1) if (v + st * j) * v > 0]


def ranks(v: Sequence[float]) -> List[float]:
    """0–1 arası yüzdelik sıra; eşitler ortalama sırayı alır."""
    n = len(v)
    ix = sorted(range(n), key=lambda i: v[i])
    out = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and v[ix[j + 1]] == v[ix[i]]:
            j += 1
        for q in range(i, j + 1):
            out[ix[q]] = ((i + j) / 2 + 0.5) / n
        i = j + 1
    return out


def spearman(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    return stats.corr(ranks(a), ranks(b)) if len(a) > 2 else None


# === kesit: bütün paylar ortak takvimde ==========================================================================
JUMP = 0.5


def jumps(c: Sequence[float], a: int, z: int) -> List[Tuple[int, float]]:
    """Günlük fiyat sınırının çok üstünde (−%39, +%65) kapanış sıçramaları: [(sıra, kapanış ÷ önceki kapanış)].
    Böyle bir hareket ancak kaydı eksik bir bölünme ya da sermaye azaltımı olabilir; öncesi bu katsayıyla düzeltilir."""
    r = list(map(truediv, c[a + 1:z + 1], c[a:z]))
    if not r or (max(r) < math.exp(JUMP) and min(r) > math.exp(-JUMP)):
        return []
    return [(a + 1 + i, x) for i, x in enumerate(r) if abs(math.log(x)) > JUMP]


_LEFT = "substr(flags,1,instr(flags||'|','|')-1)"          # bayraklar '|'den önce; sonrası sermaye işlemi kodu


class Cross:
    """Bütün BIST payları, borsadan çıkanlar dahil. T temettü dahil, C yalnız bölünme düzeltilmiş kapanış; işlem görmeyen günde son kapanış taşınır.
    Dünya endekslerinin aynı biçimdeki karşılığı sina.Dis'tir."""
    dis = False

    def __init__(self) -> None:
        self.days: List[int] = surum.days()
        n = self.n = len(self.days)
        if n < 60:
            raise NoData("Fiyat geçmişi henüz yüklenmedi", "İlk veri yüklemesi sürüyor; ilerlemeyi SRC ekranından izleyebilirsin.")
        self.last = self.days[-1]
        self.pos = {d: i for i, d in enumerate(self.days)}
        self.ids: Dict[int, str] = dict(mdb.tuples("SELECT id,code FROM inst WHERE kind='EQ'"))
        self.T: Dict[str, array] = {}
        self.C: Dict[str, array] = {}
        self.V: Dict[str, array] = {}
        self.on: Dict[str, bytearray] = {}
        self.a: Dict[str, int] = {}              # ilk ve son işlem gününün sırası
        self.z: Dict[str, int] = {}
        self.odd: List[Tuple[str, int, float]] = []      # kaydı bulunmayan sıçramalar: (kod, gün, %)
        zero = bytes(8 * n)
        cur = mdb.conn.execute("SELECT inst,d,c,val FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind='EQ') ORDER BY inst,d")
        for i, rs in groupby(cur, key=lambda r: r[0]):
            code, pos = self.ids[i], self.pos
            t, c, v, on = array("d", zero), array("d", zero), array("d", zero), bytearray(n)
            for _, d, x, val in rs:
                k = pos.get(d)
                if k is not None:
                    c[k], v[k], on[k] = x, val or 0.0, 1
            a = on.find(1)
            if a < 0:
                continue
            z = on.rfind(1)
            f, g = ca.cumulative(code, self.days, "all"), ca.cumulative(code, self.days, "split")
            t = array("d", map(mul, c, f)) if f else array("d", c)
            c = array("d", map(mul, c, g)) if g else c
            if on.count(1) < z - a + 1:
                for j in range(a + 1, z):
                    if not on[j]:
                        t[j], c[j] = t[j - 1], c[j - 1]
            for j, k in jumps(c, a, z):
                for y in (t, c):
                    y[a:j] = array("d", [q * k for q in y[a:j]])
                self.odd.append((code, self.days[j], (k - 1) * 100))
            self.T[code], self.C[code], self.V[code], self.on[code], self.a[code], self.z[code] = t, c, v, on, a, z
        self._drop_dead()
        h = bars.raw("IDX:XU100")
        f = bars.asof(h["d"], h["c"], 30)
        m = [f(d) for d in self.days]
        self.M = array("d", [x or 0.0 for x in m])
        self._flag: Dict[str, Dict[str, bytearray]] = {}

    def _drop_dead(self) -> None:
        """Bülteni çıkmış ama hiç işlem yapılmamış günler (8–14 Şubat 2023) takvimden düşülür; pencereler işlem günü saysın."""
        live = 0
        for on in self.on.values():
            live |= int.from_bytes(on, "big")
        dead = [i for i, q in enumerate(live.to_bytes(self.n, "big")) if not q]
        if not dead or len(dead) == self.n:
            return
        for i in reversed(dead):
            del self.days[i]
            for D in (self.T, self.C, self.V, self.on):
                for v in D.values():
                    del v[i]
        for D in (self.a, self.z):
            for c, i in D.items():
                D[c] = i - bisect_left(dead, i)
        self.n, self.last, self.pos = len(self.days), self.days[-1], {d: i for i, d in enumerate(self.days)}

    def flag(self, ch: str) -> Dict[str, bytearray]:
        """Bültendeki günlük işaret: H BIST 100, O BIST 30, B brüt takas. {kod: gün başına 0/1}"""
        if ch not in self._flag:
            out: Dict[str, bytearray] = {}
            for i, d in mdb.conn.execute(f"SELECT inst,d FROM bist WHERE instr({_LEFT},?)>0", (ch,)):
                code, k = self.ids.get(i), self.pos.get(d)
                if code and k is not None:
                    out.setdefault(code, bytearray(self.n))[k] = 1
            self._flag[ch] = out
        return self._flag[ch]

    def member(self, univ: str, code: str, i: int) -> bool:
        """Pay o gün o endekste miydi? univ boşsa bütün paylar."""
        if not univ:
            return True
        b = self.flag({"XU100": "H", "XU030": "O"}[univ]).get(code)
        return bool(b and b[i])


_xl = threading.Lock()
_x: Optional[Cross] = None
_xt: Optional[threading.Timer] = None


def cross() -> Cross:
    """Bellekteki kesit; 45 MB tuttuğu için on dakika kullanılmayınca bırakılır."""
    global _x, _xt
    with _xl:
        now = surum.rev()
        if _x is None or _x.rev != now:
            _x = None
            _x = Cross()
            _x.rev = now
        if _xt:
            _xt.cancel()
        _xt = threading.Timer(600, _free)
        _xt.daemon = True
        _xt.start()
        return _x


def _free() -> None:
    global _x
    with _xl:
        _x = None


# --- faktörler ------------------------------------------------------------------------------------------------
class Factor(NamedTuple):
    name: str
    sign: int               # 1: yüksek değer üst dilim, −1: düşük değer üst dilim
    f: str                  # ham değerin biçimi
    text: str


FACTORS: Dict[str, Factor] = {
    "mom12": Factor("Momentum, 12 ay", 1, "pct", "Son 12 ayın getirisi, son ay hariç. Üst dilim en çok yükselenler"),
    "mom6": Factor("Momentum, 6 ay", 1, "pct", "Son 6 ayın getirisi, son ay hariç. Üst dilim en çok yükselenler"),
    "donus": Factor("Kısa vadeli dönüş", -1, "pct", "Son 21 günün getirisi. Üst dilim en çok düşenler"),
    "zirve": Factor("Zirveye yakınlık", 1, "pct", "Fiyatın 52 haftalık zirveye uzaklığı. Üst dilim zirveye en yakınlar"),
    "oyn": Factor("Düşük oynaklık", -1, "pc", "252 günlük oynaklık. Üst dilim en sakinler"),
    "beta": Factor("Düşük beta", -1, "n2", "Endekse karşı 252 günlük beta. Üst dilim endekse en az duyarlılar"),
    "likit": Factor("Az işlem gören", -1, "big", "60 günlük ortalama işlem değeri. Üst dilim en az işlem görenler"),
    "kucuk": Factor("Küçük şirket", -1, "big", "Piyasa değeri. Üst dilim en küçükler"),
    "acs": Factor("Az açığa satılan", -1, "pc", "20 günlük açığa satış payı. Üst dilim en az satılanlar"),
    "yab": Factor("Yabancısı artan", 1, "pp", "Yabancı payının bir aylık değişimi. Üst dilim en çok artanlar"),
    "dy": Factor("Temettü verimi", 1, "pc", "Son 12 ayın brüt temettüsü ÷ fiyat. Üst dilim en yüksek verimliler"),
    "ey": Factor("Kâra göre ucuz", 1, "pc", "Son 12 ay net kâr ÷ piyasa değeri (F/K'nın tersi). Üst dilim kârına göre en ucuzlar"),
    "bm": Factor("Özkaynağa göre ucuz", 1, "n2", "Özkaynak ÷ piyasa değeri (PD/DD'nin tersi). Üst dilim defter değerine göre en ucuzlar"),
    "roe": Factor("Özkaynak kârlılığı", 1, "pc", "Son 12 ay net kâr ÷ ortalama özkaynak. Üst dilim en kârlılar"),
}
PER = {"A": ("M", 12, "aylık"), "H": ("W", 52, "haftalık"), "C": ("Q", 4, "üç aylık")}
LIQUID = 200


def form_days(days: Sequence[int], per: str) -> List[int]:
    """Dönem sonlarının sırası; süren dönemin sonu bilinmediği için sayılmaz."""
    b = [bars.bucket(d, PER[per][0]) for d in days]
    return [i for i in range(len(days) - 1) if b[i] != b[i + 1]]


def share_steps(code: str, now: Optional[float]) -> Callable[[int], Optional[float]]:
    """ca.shares_at'in tek okumayla çalışan hali: gün → o günkü pay sayısı."""
    ev = [(e["d"], e["cap0"]) for e in ca.events(code) if e["cap0"] and e["cap1"] and e["cap0"] != e["cap1"]]
    ds = [d for d, _ in ev]

    def f(d: int) -> Optional[float]:
        j = bisect_right(ds, d)
        return ev[j][1] if j < len(ev) else now
    return f


def _known_reports(code: str) -> List[tuple]:
    """[(raporun bilindiği gün, son 12 ay net kâr, özkaynak, ROE %)]; tutarlar o dönemin parasında."""
    try:
        f = fin.load(code, 40, fetch=False)
    except (UserError, FetchError, NoData):
        return []
    out = []
    for p in f.periods:
        net, eq, aeq = f.get("net", p, "ttm", "", p), f.get("eq", p, "ttm", "", p), f.avg("eq", p)
        out.append((metrics.known(p, f.off, f.grp), net, eq, net / aeq * 100 if net is not None and aeq and aeq > 0 else None))
    return sorted(out, key=lambda r: r[0])


class _Info:
    """Bir payın faktör hesabı için gereken, günden bağımsız verisi."""

    def __init__(self, x: Cross, code: str):
        t = x.T[code]
        a, z = x.a[code], x.z[code]
        self.R = array("d", bytes(8 * x.n))
        for j in range(a + 1, z + 1):
            self.R[j] = t[j] / t[j - 1] - 1
        if x.dis:                                            # dünya endeksi: yalnız kapanışlar bilinir
            self.rep, self.rd, self.n, self.div = [], [], lambda d: None, []
            return
        self.rep = _known_reports(code)
        self.rd = [r[0] for r in self.rep]
        now = metrics.shares(code)[0]
        if now is None:
            e = [e for e in ca.events(code) if e["cap1"]]
            now = e[-1]["cap1"] if e else None
        self.n = share_steps(code, now)
        self.div = [(d["d"], d["gross"]) for d in metrics.dividends(code, 0)]


def cube(x: Cross, univ: str, per: str, tick: Optional[Callable[[int, int], None]] = None) -> dict:
    """Her sıralama gününde evren, faktör değerleri ve bir sonraki dönemin getirisi.

    Sıralama dönemin son kapanışıyla yapılır; alım ertesi işlem gününün kapanışındandır, yani sinyal ile işlem arasında bir gün vardır.
    Getiri temettü dahildir. Dönem içinde borsadan çıkan pay son işlem gününe kadarki getirisiyle sayılır.
    x bir dünya endeksiyse (sina.Dis) evren onun bugünkü üyeleridir ve yalnız kapanıştan çıkan faktörler hesaplanır.
    """
    days = x.days
    ends = [i for i in form_days(days, per) if i >= 252]
    if len(ends) < 6:
        raise NoData("Faktör testi için yeterli geçmiş yok", "En az bir yıllık bülten geçmişi gerekir; ilerleme SRC ekranında.")
    info: Dict[str, _Info] = {}
    ss: Dict[str, array] = {}
    for i, d, v in mdb.conn.execute("SELECT inst,d,ss_val FROM bist WHERE ss_val>0") if not x.dis else ():
        code, k = x.ids.get(i), x.pos.get(d)
        if code and k is not None:
            if code not in ss:
                ss[code] = array("d", bytes(8 * x.n))
            ss[code][k] = v
    yd: Dict[str, Tuple[list, list]] = {}
    for code, d, r in mdb.tuples("SELECT code,d,ratio FROM yab ORDER BY code,d") if not x.dis else ():
        q = yd.setdefault(code, ([], []))
        q[0].append(d)
        q[1].append(r)
    xr = array("d", [0.0] + [b / a - 1 if a and b else 0.0 for a, b in zip(x.M, x.M[1:])])
    r5 = lambda v: None if v is None else float(f"{v:.5g}")

    def pick(i: int) -> List[str]:
        if x.dis:
            return list(x.C)
        if univ in ("XU100", "XU030"):
            return [c for c, b in x.flag("H" if univ == "XU100" else "O").items() if b[i]]
        val = {c: sum(v[i - 59:i + 1]) for c, v in x.V.items() if x.on[c][i]}
        return sorted(val, key=lambda c: -val[c])[:LIQUID]

    def values(code: str, i: int, sm: float, vm: float) -> Dict[str, Optional[float]]:
        q = info.get(code)
        if q is None:
            q = info[code] = _Info(x, code)
        t, c, a, d = x.T[code], x.C[code], x.a[code], days[i]
        o: Dict[str, Optional[float]] = {}
        if a <= i - 252:
            o["mom12"] = (t[i - 21] / t[i - 252] - 1) * 100
            if sum(x.on[code][i - 251:i + 1]) >= 200:
                r = q.R[i - 251:i + 1]
                s = sum(r)
                var = (sum(map(mul, r, r)) - s * s / 252) / 251
                o["oyn"] = math.sqrt(max(0.0, var) * stats.DAYS) * 100
                o["beta"] = (sum(map(mul, r, xr[i - 251:i + 1])) - s * sm / 252) / vm if vm else None
            o["zirve"] = (c[i] / max(c[i - 251:i + 1]) - 1) * 100
        if a <= i - 126:
            o["mom6"] = (t[i - 21] / t[i - 126] - 1) * 100
        if a <= i - 21:
            o["donus"] = (t[i] / t[i - 21] - 1) * 100
        if x.dis:
            return o
        if a <= i - 59:
            o["likit"] = sum(x.V[code][i - 59:i + 1]) / 60
        w = sum(x.V[code][i - 19:i + 1])
        if code in ss and w:
            o["acs"] = sum(ss[code][i - 19:i + 1]) / w * 100
        if code in yd:
            dd, vv = yd[code]
            j, k = bisect_right(dd, d) - 1, bisect_right(dd, tr.ymd(tr.to_date(d) - dt.timedelta(days=30))) - 1
            if k >= 0 and j > k and (tr.to_date(d) - tr.to_date(dd[j])).days <= 12:
                o["yab"] = vv[j] - vv[k]
        y0 = d - 10000
        o["dy"] = sum(g for e, g in q.div if y0 < e <= d) / c[i] * 100
        n = q.n(d)
        k = bisect_right(q.rd, d) - 1
        # c bugünkü pay sayısına göre düzeltilmiştir; o günkü piyasa değeri ham fiyat × o günkü sermayedir
        raw = raws[i].get(code)
        m = raw * n if raw and n else None
        if m:
            o["kucuk"] = m
            if k >= 0 and (tr.to_date(d) - tr.to_date(q.rd[k])).days < 200:
                _, net, eq, roe = q.rep[k]
                o["ey"] = net / m * 100 if net is not None else None
                o["bm"] = eq / m if eq and eq > 0 else None
                o["roe"] = roe
        return o

    live = x.n - 1
    at = ends + [live]
    raws: Dict[int, Dict[str, float]] = {}
    for i in at if not x.dis else ():
        raws[i] = {x.ids[k]: v for k, v in mdb.tuples("SELECT inst,c FROM bars WHERE d=? AND inst IN (SELECT id FROM inst WHERE kind='EQ')", days[i])}
    done, held, now = [], None, None
    for k, i in enumerate(at):
        if tick:
            tick(k, len(at))
        win = xr[i - 251:i + 1]
        sm = sum(win)
        vm = sum(map(mul, win, win)) - sm * sm / 252
        cs = [c for c in pick(i) if c in x.T and x.on[c][i] and (i == live or x.on[c][i + 1])]
        vs = [values(c, i, sm, vm) for c in cs]
        row = {"d": days[i], "c": cs, "x": {f: [r5(v.get(f)) for v in vs] for f in FACTORS if any(v.get(f) is not None for v in vs)}}
        if i == live:
            now = row
            continue
        full = k + 1 < len(ends)
        end = ends[k + 1] + 1 if full else live               # satış, bir sonraki sıralamanın ertesi günü
        row = dict(row, e=days[i + 1], z=days[end], r=[r5(x.T[c][min(end, x.z[c])] / x.T[c][i + 1] - 1) for c in cs], m=r5(x.M[end] / x.M[i + 1] - 1), out=[c for c in cs if x.z[c] < end])
        if full:
            done.append(row)
        else:
            held = row                    # süren dönem: ölçülere katılmaz, bugüne kadarki sonucu ayrıca gösterilir
    return {"univ": univ, "per": per, "dis": x.dis, "last": x.last, "p": done, "held": held, "live": now}


def scores(row: dict, f: str, f2: str = "") -> List[Optional[float]]:
    """Payların 0–1 arası yüzdelik puanı; 1 faktöre göre en iyi. İki faktörde ortalaması."""
    out: List[Optional[float]] = [None] * len(row["c"])
    parts = []
    for k in [f] + ([f2] if f2 and f2 != f else []):
        v = row["x"].get(k)
        if not v:
            return out
        ix = [i for i, a in enumerate(v) if a is not None]
        q = ranks([v[i] * FACTORS[k].sign for i in ix])
        parts.append(dict(zip(ix, q)))
    for i in range(len(out)):
        if all(i in p for p in parts):
            out[i] = sum(p[i] for p in parts) / len(parts)
    return out


def groups(sc: List[Optional[float]], codes: List[str], ng: int = 5) -> List[List[int]]:
    """Puanı olan payların eşit sayıda dilimi; 0 en alt, ng−1 en üst."""
    ix = sorted((i for i, s in enumerate(sc) if s is not None), key=lambda i: (sc[i], codes[i]))
    out: List[List[int]] = [[] for _ in range(ng)]
    for r, i in enumerate(ix):
        out[r * ng // len(ix)].append(i)
    return out


def usable(sc: List[Optional[float]], ng: int) -> bool:
    """Değeri bilinen pay evrenin %60'ından azsa o dönem faktör sınanmaz."""
    n = sum(1 for s in sc if s is not None)
    return n >= max(2 * ng, 0.6 * len(sc)) and len({s for s in sc if s is not None}) >= ng


def factor_test(q: dict, f: str, f2: str = "", cost: float = 0.0, ng: int = 5) -> dict:
    """Dilimlerin dönem getirileri. cost: tek yön işlem maliyeti (kesir). Dönem başında eşit ağırlık, dönem içinde dokunulmaz."""
    o: Dict[str, Any] = {k: [] for k in ("d", "e", "z", "u", "m", "ic", "turn", "net", "n")}
    o["g"] = [[] for _ in range(ng)]
    old: Dict[str, float] = {}
    skipped = 0
    for p in q["p"]:
        sc = scores(p, f, f2)
        if not usable(sc, ng):
            skipped += 1
            old = {}
            continue
        gs = groups(sc, p["c"], ng)
        for k, g in enumerate(gs):
            o["g"][k].append(sum(p["r"][i] for i in g) / len(g))
        top = gs[-1]
        w = {p["c"][i]: 1 / len(top) for i in top}
        moved = sum(abs(w.get(c, 0) - old.get(c, 0)) for c in set(w) | set(old))       # alınan + satılan ağırlık
        o["turn"].append(moved / 2 if old else None)
        o["net"].append((1 - cost * moved) * (1 + o["g"][-1][-1]) - 1)
        grown = {p["c"][i]: (1 + p["r"][i]) / len(top) for i in top}
        tot = sum(grown.values())
        old = {c: v / tot for c, v in grown.items()}
        ix = [i for i, s in enumerate(sc) if s is not None]
        o["ic"].append(spearman([sc[i] for i in ix], [p["r"][i] for i in ix]))
        o["u"].append(sum(p["r"][i] for i in ix) / len(ix))          # dilimlerle aynı paylar; yeni halka arz gibi puansızlar yok
        for k in ("d", "e", "z", "m"):
            o[k].append(p[k])
        o["n"].append(len(ix))
    o["skipped"] = skipped
    return o


def compound(v: Sequence[float]) -> float:
    k = 1.0
    for x in v:
        k *= 1 + x
    return k


def factor_stats(t: dict, ppy: int) -> Optional[dict]:
    """Karne satırı. ppy: yılda kaç dönem. Bütün getiriler ve farklar yıllık bileşiktir; t değerleri dönem dönem farklardan."""
    n = len(t["d"])
    if n < 6:
        return None
    g, u = t["g"], t["u"]
    yr = lambda v: (compound(v) ** (ppy / n) - 1) * 100
    sp, ac, top = [a - b for a, b in zip(g[-1], g[0])], [a - b for a, b in zip(g[-1], u)], yr(g[-1])
    ic = [x for x in t["ic"] if x is not None]
    tu = [x for x in t["turn"] if x is not None]
    return {"n": n, "top": top, "bot": yr(g[0]), "uni": yr(u), "net": yr(t["net"]), "spread": top - yr(g[0]), "t": tstat(sp), "act": top - yr(u), "t_act": tstat(ac),
            "ic": stats.mean(ic), "t_ic": tstat(ic), "hit": 100 * sum(1 for x in ac if x > 0) / n, "turn": stats.mean(tu) * 100 if tu else None, "groups": [yr(x) for x in g], "from": t["d"][0], "to": t["z"][-1]}


# --- olaylar --------------------------------------------------------------------------------------------------
class Kind(NamedTuple):
    name: str
    grp: str
    text: str
    size: str = ""                 # büyüklüğün anlamı; boşsa büyüklük yok
    lo: float = 0.0                # büyüklük eşiğinin varsayılanı
    div: bool = False              # getiri temettü dahil mi ölçülsün
    pre: int = 10


EVENTS: Dict[str, Kind] = {
    "temettu": Kind("Temettü", "Şirket", "Hak kullanım günü. Fiyattan düşen temettü getiriye eklenir", "Verim, %", 0.0, True),
    "bedelsiz": Kind("Bedelsiz", "Şirket", "Bedelsiz payın verildiği gün. Fiyat bölünmeye göre düzeltilir", "Oran, %"),
    "bedelli": Kind("Bedelli", "Şirket", "Bedelli hak kullanım günü. Fiyat, hakkın kuramsal değerine göre düzeltilir", "Oran, %"),
    "bilanco": Kind("Finansal rapor", "KAP", "Finansal raporun KAP'ta yayımlandığı gün; seanstan sonra gelen rapor ertesi güne yazılır"),
    "gerialim": Kind("Geri alıma başlama", "KAP", "En az 30 gün ara verdikten sonraki ilk pay geri alım bildirimi"),
    "yeniis": Kind("Yeni iş ilişkisi", "KAP", "Yeni iş ilişkisi bildirimi"),
    "giris": Kind("BIST 100'e giriş", "Endeks", "Payın endekste sayıldığı ilk gün. Liste genellikle iki hafta kadar önce duyurulur"),
    "cikis": Kind("BIST 100'den çıkış", "Endeks", "Payın endeksten düştüğü ilk gün"),
    "giris30": Kind("BIST 30'a giriş", "Endeks", "Payın endekste sayıldığı ilk gün"),
    "cikis30": Kind("BIST 30'dan çıkış", "Endeks", "Payın endeksten düştüğü ilk gün"),
    "tavan": Kind("Tavan", "Fiyat", "Kapanışı günlük üst fiyat sınırında olan gün: sınır 13 Mart 2020'ye kadar %20, sonra %10. Son 20 günde ikinci kez sayılmaz"),
    "taban": Kind("Taban", "Fiyat", "Kapanışı günlük alt fiyat sınırında olan gün: sınır 13 Mart 2020'ye kadar %20, sonra %10. Son 20 günde ikinci kez sayılmaz"),
    "sertartis": Kind("Sert yükseliş", "Fiyat", "Bir günde eşikten çok yükselme; tavan günleri dahil. Son 20 günde ikinci kez sayılmaz", "Yükseliş, %", 9.0),
    "sertdusus": Kind("Sert düşüş", "Fiyat", "Bir günde eşikten çok düşme; taban günleri dahil. Son 20 günde ikinci kez sayılmaz", "Düşüş, %", 9.0),
    "zirve": Kind("52 hafta zirvesi", "Fiyat", "Son 252 günün en yüksek kapanışı; önceki 60 günde yeni zirve yoksa sayılır"),
    "dip": Kind("52 hafta dibi", "Fiyat", "Son 252 günün en düşük kapanışı; önceki 60 günde yeni dip yoksa sayılır"),
    "brutgir": Kind("Brüt takasa alınma", "Tedbir", "Borsanın oynaklık tedbiri: gün içi al-sat netleştirilmez"),
    "brutcik": Kind("Brüt takastan çıkış", "Tedbir", "Brüt takas uygulamasının bittiği gün"),
    "halkaarz": Kind("Halka arz", "Şirket", "Borsadaki ilk işlem günü. Ölçüm ilk günün kapanışından başlar", pre=0),
    "kural": Kind("Kendi kuralın", "Kural", "Yazdığın koşulun sağlanmaya başladığı gün; son 20 günde ikinci kez sayılmaz"),
}
GAP = 20


def _spaced(ix: List[int], gap: int) -> List[int]:
    """Birbirine gap günden yakın olayların ilki."""
    out: List[int] = []
    for i in ix:
        if not out or i - out[-1] > gap:
            out.append(i)
    return out


def switches(b: Sequence[int], a: int, z: int, hold: int) -> List[Tuple[int, int]]:
    """Kalıcı durum değişimleri: [(sıra, yeni durum)]. hold günden kısa süren kopukluk veri boşluğudur, sayılmaz."""
    runs: List[List[int]] = []
    for i in range(a, z + 1):
        if runs and runs[-1][1] == b[i]:
            runs[-1][2] += 1
        else:
            runs.append([i, b[i], 1])
    out, cur = [], None
    for k, (i, v, n) in enumerate(runs):
        if n < (min(3, hold) if k == len(runs) - 1 else hold):
            continue
        if cur is not None and v != cur:
            out.append((i, v))
        cur = v
    return out


def _new_extreme(c: array, a: int, z: int, hi: bool) -> List[int]:
    """252 günlük yeni uç kapanış; önceki 60 günde aynı yönde uç yapılmamışsa."""
    out, prev = [], -999
    f = max if hi else min
    for i in range(a + 252, z + 1):
        if (c[i] > c[i - 1]) is not hi or c[i] == c[i - 1]:
            continue
        m = f(c[i - 252:i])
        if (c[i] > m) if hi else (c[i] < m):
            if i - prev > 60:
                out.append(i)
            prev = i
    return out


STEPS = ((20, 0.01), (50, 0.02), (100, 0.05), (250, 0.1), (500, 0.25), (1000, 0.5), (2500, 1.0), (math.inf, 2.5))      # fiyat adımları


def limit_rate(d: int) -> float:
    return 0.1 if d >= 20200313 else 0.2


def at_limit(d: int, base: float, c: float, s: int) -> bool:
    """c, baz fiyatı base olan günün üst (s=1) ya da alt (s=-1) sınırı mı? Sınır fiyat adımına yuvarlandığı için düz yüzde yetmez; sınırı aşan fiyat veri hatasıdır."""
    k, q = limit_rate(d), next(q for m, q in STEPS if c < m)
    return -0.98 * q < s * (c - base * (1 + s * k)) < 0.5 * q


def find_events(x: Cross, kind: str, univ: str = "", lo: float = 0.0, rule: str = "", only: str = "") -> List[Tuple[str, int, Optional[float]]]:
    """[(kod, günün sırası, büyüklük)], eskiden yeniye. univ: olay günündeki endeks üyeliği."""
    K = EVENTS[kind]
    out: List[Tuple[str, int, Optional[float]]] = []
    codes = [only] if only else list(x.T)
    codes = [c for c in codes if c in x.T]
    if kind in ("temettu", "bedelsiz", "bedelli"):
        # tür adları birleşik olabilir ("BEDELSIZ+TEMETTU"); bedelliyle birlikte verilen bedelsiz, bedelli sayılır
        typ = {"temettu": "typ LIKE '%TEMETTU%'", "bedelsiz": "typ LIKE '%BEDELSIZ%' AND typ NOT LIKE '%BEDELLI%'", "bedelli": "typ LIKE '%BEDELLI%'"}[kind]
        ok = set(codes)
        for e in mdb.rows(f"SELECT code,d,paid,bonus,cash FROM ca WHERE {typ} AND d>=? AND d<=?", x.days[0], x.last):
            c = e["code"]
            if c not in ok:
                continue
            i = bisect_left(x.days, e["d"])
            if i >= x.n or i <= x.a[c] or i > x.z[c]:
                continue
            if kind == "temettu":
                k = next((b for d, a, b in ca.factors(c) if d == e["d"]), None)
                size = (1 - k) * 100 if k and k < 1 else None
            else:
                size = ((e["bonus"] if kind == "bedelsiz" else e["paid"]) or 0) * 100
            if size and size >= lo:
                out.append((c, i, size))
    elif kind in ("giris", "cikis", "giris30", "cikis30", "brutgir", "brutcik"):
        fl = x.flag("B" if kind[:4] == "brut" else "O" if kind[-2:] == "30" else "H")
        up = kind in ("giris", "giris30", "brutgir")
        for c in codes:
            if c in fl:
                out += [(c, i, None) for i, v in switches(fl[c], x.a[c], x.z[c], 5 if kind[:4] == "brut" else 10) if bool(v) is up]
    elif kind in ("tavan", "taban"):
        s, ids = 1 if kind == "tavan" else -1, {c: i for i, c in x.ids.items()}
        for c in codes:
            t, on, ix = x.T[c], x.on[c], []
            act = {d for d, _, _ in ca.factors(c)}
            for i in range(x.a[c] + 1, x.z[c] + 1):
                r, d = t[i] / t[i - 1] - 1, x.days[i]
                if s * r > 0.07 and on[i]:
                    p, prev = mdb.tuples("SELECT p.c,b.prev FROM bars p LEFT JOIN bist b ON b.inst=p.inst AND b.d=p.d WHERE p.inst=? AND p.d=?", ids[c], d)[0]
                    # bültenin önceki kapanışı, bizde eksik bir gün varsa da doğrudur; bölünme ve temettü gününde baz fiyat p/(1+r)
                    if at_limit(d, prev if prev and d not in act else p / (1 + r), p, s):
                        ix.append(i)
            out += [(c, i, None) for i in _spaced(ix, GAP)]
    elif kind in ("sertartis", "sertdusus"):
        s = 1 if kind == "sertartis" else -1
        for c in codes:
            t, on = x.T[c], x.on[c]
            ix = [i for i in range(x.a[c] + 1, x.z[c] + 1) if on[i] and s * (t[i] / t[i - 1] - 1) * 100 >= lo]
            out += [(c, i, s * (t[i] / t[i - 1] - 1) * 100) for i in _spaced(ix, GAP)]
    elif kind in ("zirve", "dip"):
        for c in codes:
            out += [(c, i, None) for i in _new_extreme(x.C[c], x.a[c], x.z[c], kind == "zirve")]
    elif kind == "halkaarz":
        arz = dict(mdb.tuples("SELECT code,MAX(d) FROM ca WHERE typ='HALKA ARZ' GROUP BY code"))
        live = set(mdb.col("SELECT code FROM inst WHERE kind='EQ' AND active=1"))
        for c in codes:
            i = x.a[c]
            # kaydı çok eski olan, yeni kodla ya da seyrek işlemle sonradan görünen paydır
            if i > 60 and (abs((tr.to_date(arz[c]) - tr.to_date(x.days[i])).days) < 400 if c in arz else c in live):
                out.append((c, i, None))
    elif kind == "kural":
        t = parse(rule)
        if t is None:
            raise UserError("Olay kuralı boş", hint="Örnek: kesisim(sma(50), sma(200))")
        hv = x.flag("O" if univ == "XU030" else "H") if univ else None
        for c in codes:
            if hv is not None and c not in hv:
                continue
            h = bars.hist("EQ:" + c, x.days[0], x.last, adj="all", fresh=False)
            v = Eval(h, bench_col, other_col).ev(t)
            ix = [x.pos[h["d"][j]] for j in range(1, len(v)) if v[j] is True and v[j - 1] is False and h["d"][j] in x.pos]
            out += [(c, i, None) for i in _spaced(ix, GAP)]
    else:
        q = {"bilanco": "k.cls='FR' AND k.subject='Finansal Rapor'", "gerialim": "k.subject='Payların Geri Alınmasına İlişkin Bildirim'", "yeniis": "k.subject='Yeni İş İlişkisi'"}[kind]
        first = mdb.val("SELECT MIN(d) FROM kap", default=0)
        seen: Dict[str, List[int]] = {}
        for c, ts in mdb.tuples(f"SELECT s.code,k.ts FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE {q} ORDER BY k.ts"):
            if c not in x.T or (only and c != only):
                continue
            d = int(ts[:10].replace("-", ""))
            i = bisect_left(x.days, d)
            if i < x.n and x.days[i] == d and ts[11:16] >= "18:00":
                i += 1
            if i >= x.n:
                continue
            old = seen.setdefault(c, [])
            far = not old or (tr.to_date(d) - tr.to_date(old[-1])).days > (30 if kind == "gerialim" else 10)
            if kind == "gerialim" and not old and (tr.to_date(d) - tr.to_date(first)).days <= 30:
                far = False                      # arşivin başında: daha önce de alıyor olabilir
            old.append(d)
            if far and x.a[c] < i <= x.z[c]:
                out.append((c, i, None))
    if univ and kind not in ("giris", "cikis", "giris30", "cikis30", "halkaarz"):
        out = [e for e in out if x.member(univ, e[0], e[1])]
    return sorted(out, key=lambda e: (e[1], e[0]))


def cluster_se(v: Sequence[float], key: Sequence[int]) -> Optional[float]:
    """Ortalamanın standart hatası. Aynı kümedeki (aynı aydaki) olaylar aynı piyasa havasını paylaşır, bağımsız sayılmaz."""
    n = len(v)
    g: Dict[int, float] = {}
    if n < 5:
        return None
    m = sum(v) / n
    for a, k in zip(v, key):
        g[k] = g.get(k, 0.0) + a - m
    q = len(g)
    return math.sqrt(sum(a * a for a in g.values()) * q / (q - 1)) / n or None if q >= 4 else None


def study(x: Cross, evs: List[Tuple[str, int, Optional[float]]], pre: int, post: int, div: bool = False, keep: int = 60) -> dict:
    """Olay gününün çevresinde payın XU100'e göre birikimli farkı, %.

    Yol olaydan önceki kapanışta sıfırdır (halka arzda ilk günün kapanışında). Öncesi, o günden olaya kadarki farkın eksilisidir;
    böylece yolun sol ucu 'önceki n gün' ölçüsüyle aynıdır. Sonraki günlerin ölçüleri olay gününün kapanışından başlar: olayı görüp
    o gün alan birinin farkı budur. Penceresi tamamlanmamış olay ortalamaya katılmaz.
    """
    A = x.T if div else x.C
    M = x.M
    path: List[List[float]] = []
    use, rest = [], []
    L = pre + 1 if pre else 0                   # n günlük getiri için n + 1 kapanış gerekir
    for c, i, size in evs:
        a, z = i - L, i + post
        if a < x.a[c] or not M[a]:
            continue
        if z > x.z[c] or z >= x.n:
            rest.append((c, i, size))
            continue
        b = i - 1 if pre else i
        p, k = A[c], M[b] / A[c][b] * 100
        path.append([100 - 1e4 / k * v / u for u, v in zip(p[a:b], M[a:b])] + [u / v * k - 100 for u, v in zip(p[b:z + 1], M[b:z + 1])])
        use.append((c, i, size))
    n = len(path)
    hs = [h for h in (1, 5, 10, 20, 40, 60) if h <= post]
    ds = [x.days[e[1]] for e in use]
    weekly = not ds or (tr.to_date(ds[-1]) - tr.to_date(ds[0])).days < 550          # kısa arşivde ay kümesi çok az kalır
    grp = [bars.bucket(d, "W" if weekly else "M") for d in ds]
    o: Dict[str, Any] = {"n": n, "open": len(rest), "codes": len({e[0] for e in use}), "pre": pre, "post": post, "t": list(range(-L, post + 1)), "from": min(ds) if ds else None, "to": max(ds) if ds else None, "by": "hafta" if weekly else "ay"}

    def line(v: List[float]) -> dict:
        m, se = sum(v) / n, cluster_se(v, grp)
        return {"mean": m, "med": stats.median(v), "hit": 100 * sum(1 for a in v if a > 0) / n, "t": m / se if se else None, "q1": stats.quantile(v, 0.25), "q3": stats.quantile(v, 0.75)}
    if n >= 3:
        cols = list(zip(*path))
        o["mean"] = [sum(c) / n for c in cols]
        q = [sorted(c) for c in cols]
        o["med"], o["q1"], o["q3"] = [[stats.quantile(c, k) for c in q] for k in (0.5, 0.25, 0.75)]
        ts = [cluster_se(c, grp) for c in cols]
        o["band"] = [None if t is None else 1.96 * t for t in ts]
        rel = lambda r, h: ((100 + r[L + h]) / (100 + r[L]) - 1) * 100
        aft = {h: [rel(r, h) for r in path] for h in hs}
        rows = []
        if pre:
            rows.append(["once", -pre, [-r[0] for r in path]])
            rows.append(["gun", 0, [r[L] for r in path]])
        rows += [["sonra", h, aft[h]] for h in hs]
        o["rows"] = [dict(line(v), k=k, h=h) for k, h, v in rows]
        big = aft[hs[-1]]
        yr: Dict[int, list] = {}
        for (c, i, _), v in zip(use, big):
            yr.setdefault(x.days[i] // 10000, []).append(v)
        o["years"] = [{"y": y, "n": len(v), "mean": sum(v) / len(v), "med": stats.median(v), "hit": 100 * sum(1 for a in v if a > 0) / len(v)} for y, v in sorted(yr.items())]
        sz = [(e[2], v, k) for e, v, k in zip(use, big, grp) if e[2] is not None]
        if len(sz) >= 30 and len({a for a, _, _ in sz}) > 5:
            sz.sort(key=lambda r: r[0])
            m = len(sz)
            o["sizes"] = []
            for g in (sz[:m // 3], sz[m // 3:2 * m // 3], sz[2 * m // 3:]):
                w = [r[1] for r in g]
                a, se = sum(w) / len(w), cluster_se(w, [r[2] for r in g])
                o["sizes"].append({"lo": g[0][0], "hi": g[-1][0], "n": len(g), "mean": a, "med": stats.median(w), "hit": 100 * sum(1 for b in w if b > 0) / len(w), "t": a / se if se else None})
        edge = [-1e9, -30, -20, -15, -10, -5, 0, 5, 10, 15, 20, 30, 1e9]
        o["hist"] = [sum(1 for v in big if a <= v < b) for a, b in zip(edge, edge[1:])]
    last = []
    for c, i, size in sorted(use + rest, key=lambda e: -e[1])[:keep]:
        p, z = A[c], min(x.z[c], x.n - 1)
        r = {"c": c, "d": x.days[i], "size": size, "done": i + post <= z}
        if i > x.a[c]:
            r["gun"] = (p[i] / p[i - 1] / (M[i] / M[i - 1]) - 1) * 100
        for h in hs:
            if i + h <= z:
                r[f"h{h}"] = (p[i + h] / p[i] / (M[i + h] / M[i]) - 1) * 100
        j = min(z, i + post)
        r["now"] = (p[j] / p[i] / (M[j] / M[i]) - 1) * 100 if j > i else None
        r["k"] = j - i
        last.append(r)
    o["last"] = last
    if n <= 12 and n:
        o["paths"] = [{"c": c, "d": x.days[i], "v": r} for (c, i, _), r in zip(use, path)]
    return o

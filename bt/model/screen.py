"""Tarama dili: 'fk<10 & roe>20 & sektor=Bankacılık', 'mcap>10mr', 'fk < 0,7*sek(fk)', 'endeks=XU100 & (rsi<30 | hi52>-2)'.

Bağlaçlar: & ; ve · | veya · ! değil. Sayı ekleri: bin mn mr tn; 1.000 bindir, 1,5 ve 1.5 bir buçuktur. Boş (hesaplanamayan) değer hiçbir
karşılaştırmayı geçmez, ! ile çevrilince de geçmez: !(fk<10) zarar edenleri getirmez. sek(x): aynı sektörün medyanı. sira(x): evren içindeki yüzdelik sıra, 0–100.
"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from operator import add, ge, gt, le, lt, mul, sub
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .. import dil
from ..core import tr
from ..core.errors import UserError
from . import inst, market, metrics, stats

TEXT = {"sektor": "Sektör", "endeks": "Endeks", "kod": "Kod", "ad": "Ad", "ulke": "Ülke", "kol": "Sanayi kolu"}
ALIAS = {"pe": "fk", "pb": "pddd", "fiyat": "px", "degisim": "pct", "gun": "pct", "hacim": "val", "ortalamahacim": "val20", "piyasadegeri": "mcap", "pd": "mcap", "temettu": "dy", "puan": "score", "yabanci": "yab", "favok": "ebitdam",
         "fdfavok": "fd_favok", "evebitda": "fd_favok", "ozsermayekarliligi": "roe", "netborcfavok": "nde", "hafta": "w1", "ay": "m1", "yil": "y1", "yilbasi": "ytd", "oynaklik": "vol60", "sektör": "sektor", "hedef": "tp_up"}
# Türkçe kısaltma olan alanların İngilizcesi; Türkçeden başka dilde böyle gösterilir, her dilde böyle de yazılabilir
ING = {"fk": "pe", "pddd": "pb", "fd_favok": "ev_ebitda", "fd_satis": "ev_sales", "fs": "ps", "px": "price", "pct": "change", "val": "turnover", "val20": "avg_turnover", "sektor": "sector", "endeks": "index", "kod": "code", "ad": "name",
       "ulke": "country", "kol": "industry", "yab": "foreign", "yab_w": "foreign_w", "yab_m": "foreign_m", "s_deger": "s_value", "s_kalite": "s_quality", "s_buyume": "s_growth", "s_saglam": "s_strength", "sek": "sector_median", "sira": "rank"}
ISLEV = {"sek": "sek", "sectormedian": "sek", "median": "sek", "sira": "sira", "rank": "sira", "percentile": "sira"}
ALIAS.update({v.replace("_", ""): k for k, v in ING.items() if k not in ("sek", "sira")})
ALIAS.update({"evebitda": "fd_favok", "volume": "val", "avgvolume": "val20", "averagevolume": "val20", "averageturnover": "val20", "marketcap": "mcap", "cap": "mcap", "dividend": "dy", "dividendyield": "dy", "divyield": "dy", "yield": "dy", "week": "w1", "month": "m1",
              "year": "y1", "volatility": "vol60", "ticker": "kod", "symbol": "kod", "company": "ad", "upside": "tp_up", "target": "tp", "netdebtebitda": "nde", "debtequity": "de", "currentratio": "cr", "netmargin": "nm", "grossmargin": "gm", "margin": "nm", "growth": "g_rev"})
MUL = {"bin": 1e3, "k": 1e3, "mn": 1e6, "m": 1e6, "mr": 1e9, "bn": 1e9, "b": 1e9, "tn": 1e12, "t": 1e12}
TOK = re.compile(r"""\s*(?:(?P<kod>[\w-]+\.[A-Za-z]{1,3}(?![\w.]))|(?P<num>\d{1,3}(?:\.\d{3})+(?:,\d+)?(?!\d)|\d+(?:[.,]\d+)?)\s*(?P<suf>bin|mn|mr|bn|tn|[kmbtKMBT]|%)?(?![\w])|(?P<str>"[^"]*"|'[^']*'|“[^”]*”)|(?P<op><=|>=|!=|<>|==|[<>=&;|!()+\-*/])|(?P<id>[^\W\d][\w]*))""", re.X)
WORD = {"ve": "&", "and": "&", "veya": "|", "or": "|", "degil": "!", "not": "!"}


def fields(text: Tuple[str, ...] = ("sektor", "endeks", "kod", "ad"), keys: Optional[Set[str]] = None) -> List[dict]:
    """Seçim listesi için alanlar. keys verilirse yalnız onlar (yurt dışında BIST'e özgü alanlar yoktur)."""
    out = [{"id": k, "k": dil.alan(k), "n": TEXT[k], "g": "Tanım", "u": "metin"} for k in text]
    for k in list(market.TECH) + list(metrics.CAT):
        if keys is not None and k not in keys:
            continue
        n, g, u, f = market.field(k, keys is not None)
        out.append({"id": k, "k": dil.alan(k), "n": n, "g": g, "u": u, "f": f})
    return out


def alan(ad: str) -> str:
    """Yazılan alan adı → programdaki kodu: PE → fk, sector → sektor. Tanınmıyorsa boş."""
    n = tr.fold(ad).replace(" ", "")
    n = ALIAS.get(n) or ALIAS.get(n.replace("_", "")) or n
    return n if n in TEXT or n in market.TECH or n in metrics.CAT else ""


def islev(ad: str) -> str:
    """sector_median → sek, rank → sira; işlev değilse boş"""
    return ISLEV.get(tr.fold(ad).replace("_", ""), "")


def _known(name: str) -> str:
    n = alan(name)
    if n:
        return n
    raise UserError(f"“{name}” diye bir alan yok", hint="Alanların listesi: FLDS")


class Parser:
    def __init__(self, s: str):
        self.src, self.t, i = s, [], 0
        while i < len(s):
            if s[i:].strip() == "":
                break
            m = TOK.match(s, i)
            if not m or m.end() == i:
                raise UserError(f"Süzgeçte anlaşılmayan yer: “{s[i:i + 16].strip()}”", hint="Örnek: fk<10 & roe>20 & sektor=Bankacılık")
            a = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
            if m.group("kod"):                              # yabancı hisse kodu: SAP.DE, 7203.T
                self.t.append(("id", m.group("kod"), a, m.end()))
            elif m.group("num") is not None:
                self.t.append(("num", (tr.num_in(m.group("num")) or 0.0) * MUL.get((m.group("suf") or "").lower(), 1), a, m.end()))
            elif m.group("str"):
                self.t.append(("str", m.group("str")[1:-1], a, m.end()))
            elif m.group("op"):
                self.t.append(("op", {";": "&", "==": "=", "<>": "!="}.get(m.group("op"), m.group("op")), a, m.end()))
            else:
                w = WORD.get(tr.fold(m.group("id")))
                self.t.append(("op", w, a, m.end()) if w else ("id", m.group("id"), a, m.end()))
            i = m.end()
        self.i = 0
        self.used: List[str] = []

    def peek(self, *ops) -> bool:
        return self.i < len(self.t) and self.t[self.i][0] == "op" and self.t[self.i][1] in ops

    def take(self):
        if self.i >= len(self.t):
            raise UserError("Süzgeç yarım kalmış", hint="Örnek: fk<10 & roe>20")
        self.i += 1
        return self.t[self.i - 1]

    def expect(self, op: str) -> None:
        if not self.peek(op):
            raise UserError(f"“{op}” bekleniyordu")
        self.i += 1

    def either(self):
        a = self.both()
        while self.peek("|"):
            self.i += 1
            a = ("|", a, self.both())
        return a

    def both(self):
        a = self.no()
        while self.peek("&"):
            self.i += 1
            a = ("&", a, self.no())
        return a

    def no(self):
        if self.peek("!"):
            self.i += 1
            return ("!", self.no())
        if self.peek("("):                         # parantez koşul mu, aritmetik mi: önce koşul denenir
            j, u = self.i, list(self.used)
            try:
                self.i += 1
                a = self.either()
                self.expect(")")
                if not self.peek("<", ">", "<=", ">=", "=", "!=", "+", "-", "*", "/"):
                    return a
            except UserError:
                pass
            self.i, self.used = j, u
        return self.cmp()

    def cmp(self):
        a = self.sum()
        if not self.peek("<", ">", "<=", ">=", "=", "!="):
            raise UserError("Karşılaştırma eksik", hint="Her ölçütte <, >, <=, >= ya da = olmalı: roe>20")
        op = self.take()[1]
        if a[0] == "text":
            return ("in", a[1], op, self.words())
        b = self.sum()
        r = ("cmp", op, a, b)
        if self.peek("<", ">", "<=", ">="):         # 5 < fk < 10
            op2 = self.take()[1]
            r = ("&", r, ("cmp", op2, b, self.sum()))
        return r

    def words(self) -> str:
        """Metin alanının değeri: tırnaklı ya da bir sonraki işlece kadar sözcükler."""
        k, v, *_ = self.take()
        if k == "str":
            return v
        if k == "op":
            raise UserError("Metin değeri bekleniyordu", hint='Örnek: sektor="Gıda ve içecek"')
        out = [str(v if k == "id" else f"{v:g}")]
        while self.i < len(self.t) and self.t[self.i][0] in ("id", "num"):
            out.append(str(self.take()[1]))
        return " ".join(out)

    def sum(self):
        a = self.mul()
        while self.peek("+", "-"):
            op = self.take()[1]
            a = (op, a, self.mul())
        return a

    def mul(self):
        a = self.unit()
        while self.peek("*", "/"):
            op = self.take()[1]
            a = (op, a, self.unit())
        return a

    def unit(self):
        if self.peek("-"):
            self.i += 1
            return ("-", ("num", 0.0), self.unit())
        if self.peek("("):
            self.i += 1
            a = self.sum()
            self.expect(")")
            return a
        k, v, *_ = self.take()
        if k == "num":
            return ("num", v)
        if k != "id":
            raise UserError(f"“{v}” beklenmiyordu")
        f = islev(v)
        if f and self.peek("("):
            self.i += 1
            q = _known(self.take()[1])
            self.expect(")")
            self.used.append(q)
            return (f, q)
        q = _known(v)
        self.used.append(q)
        return ("text", q) if q in TEXT else ("f", q)


def parse(s: str) -> Tuple[Any, List[str]]:
    p = Parser(s)
    if not p.t:
        return None, []
    a = p.either()
    if p.i < len(p.t):
        raise UserError(f"Süzgeçte fazlalık var: “{s[p.t[p.i][2]:][:20]}”")
    return a, list(dict.fromkeys(p.used))


def parts(s: str) -> List[str]:
    """En dıştaki 've' ile bağlı ölçütlerin metinleri; ekranda tek tek silinebilsin diye."""
    p = Parser(s)
    out, depth, a = [], 0, 0
    for k, v, x, y in p.t:
        if k == "op" and v in "()":
            depth += 1 if v == "(" else -1
        if k == "op" and v == "|" and depth == 0:
            return [s.strip()]
        if k == "op" and v == "&" and depth == 0:
            out.append(s[a:x].strip())
            a = y
    return [x for x in out + [s[a:].strip()] if x]


class Universe:
    """Tarama evreni; sektör medyanı ve yüzdelik sıra bir kez hesaplanır."""

    def __init__(self, rows: Dict[str, dict], names: Dict[str, str], members: Dict[str, Set[str]]):
        self.rows, self.names, self.members = rows, names, members
        self._sek: Dict[str, Dict[str, Optional[float]]] = {}
        self._pool: Dict[str, List[float]] = {}
        self._ad: Dict[str, Tuple[str, ...]] = {}

    def adlar(self, x: str) -> Tuple[str, ...]:
        """Sektörün, ülkenin, kolun adı iki dilde: ölçüt “sector=Tech” diye de yazılmış olabilir"""
        r = self._ad.get(x)
        if r is None:
            r = self._ad[x] = tuple(dict.fromkeys((tr.fold(x), tr.fold(dil.t(x)))))
        return r

    def sek(self, k: str, code: str) -> Optional[float]:
        if k not in self._sek:
            g: Dict[str, list] = {}
            for c, v in self.rows.items():
                if v.get(k) is not None and (v.get("sz") is not None or c == inst.main_class(c)):
                    g.setdefault(v.get("sector") or "", []).append(v[k])
            self._sek[k] = {s: stats.median(x) for s, x in g.items()}
        return self._sek[k].get(self.rows[code].get("sector") or "")

    def sira(self, k: str, code: str) -> Optional[float]:
        if k not in self._pool:
            self._pool[k] = sorted(v[k] for v in self.rows.values() if v.get(k) is not None)
        x = self.rows[code].get(k)
        return None if x is None else stats.rank_pct(x, self._pool[k])

    def num(self, t, code: str) -> Optional[float]:
        k = t[0]
        if k == "num":
            return t[1]
        if k == "f":
            return self.rows[code].get(t[1])
        if k == "sek":
            return self.sek(t[1], code)
        if k == "sira":
            return self.sira(t[1], code)
        if k == "text":
            raise UserError(f"{TEXT[t[1]]} sayı değildir; = ile kullanılır")
        a, b = self.num(t[1], code), self.num(t[2], code)
        if a is None or b is None:
            return None
        return a + b if k == "+" else a - b if k == "-" else a * b if k == "*" else a / b if b else None

    def ok(self, t, code: str) -> Optional[bool]:
        """Ölçüt sağlanıyor mu; değeri boş olduğu için bilinmiyorsa None."""
        k = t[0]
        if k in "&|":
            stop, a = k == "|", self.ok(t[1], code)
            if a is stop:
                return a
            b = self.ok(t[2], code)
            return b if b is stop or a is not None else None
        if k == "!":
            a = self.ok(t[1], code)
            return None if a is None else not a
        if k == "in":
            f, op, v = t[1], t[2], tr.fold(t[3])
            if op not in ("=", "!="):
                raise UserError(f"{TEXT[f]} yalnız = ya da != ile karşılaştırılır")
            if f == "endeks":
                u = tr.upper(t[3])
                if u not in self.members:
                    raise UserError(f"“{t[3]}” endeksinin üye listesi yok", hint="Örnek: endeks=XU100")
                r = code in self.members[u]
            else:
                if f in ("kod", "ad"):
                    x = tr.fold(str(code.rpartition(":")[2] if f == "kod" else self.names.get(code, "") or ""))
                    r = x == v or x.partition(".")[0] == v if f == "kod" else v in x
                else:
                    r = any(x.startswith(v) or f == "kol" and v in x for x in self.adlar(str(self.rows[code].get({"sektor": "sector", "ulke": "ctry", "kol": "ind"}[f]) or "")))
            return r if op == "=" else not r
        a, b = self.num(t[2], code), self.num(t[3], code)
        if a is None or b is None:
            return None
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "=": abs(a - b) < 1e-9, "!=": abs(a - b) >= 1e-9}[t[1]]

    def run(self, q: str) -> Tuple[List[str], List[str]]:
        a, used = parse(q)
        return [c for c in self.rows if a is None or self.ok(a, c)], used


class Kesit:
    """Aynı süzgeç dili, hisse hisse değil sütun sütun: geçmişteki yüzlerce günde hızlı. Universe ile aynı sonucu verir (sınanıyor).
    col: alan adı → kodların sırasıyla değerler. kod, ad ölçütü yoktur: geçmişi adıyla seçilmiş hisse sınanmaz."""

    def __init__(self, codes: List[str], col: Callable[[str], List[Optional[float]]], text: Dict[str, List[str]], members: Dict[str, List[bool]], main: List[bool]):
        self.codes, self._col, self.text, self.members, self.main = codes, col, text, members, main
        self.n = len(codes)
        self._memo: Dict[Any, list] = {}

    def num(self, t) -> List[Optional[float]]:
        v = self._memo.get(t)
        if v is None:
            v = self._memo[t] = self._num(t)
        return v

    def _num(self, t) -> List[Optional[float]]:
        k = t[0]
        if k == "num":
            return [t[1]] * self.n
        if k == "f":
            return self._col(t[1])
        if k == "sek":
            v, sec = self._col(t[1]), self.text["sektor"]
            g: Dict[str, list] = {}
            for x, s, m in zip(v, sec, self.main):
                if x is not None and m:
                    g.setdefault(s, []).append(x)
            q = {s: stats.median(xs) for s, xs in g.items()}
            return [q.get(s) for s in sec]
        if k == "sira":
            v = self._col(t[1])
            pool = sorted(x for x in v if x is not None)
            n = len(pool)
            return [None if x is None else 50 * (bisect_left(pool, x) + bisect_right(pool, x)) / n for x in v]
        if k == "text":
            raise UserError(f"{TEXT[t[1]]} sayı değildir; = ile kullanılır")
        a, b = self.num(t[1]), self.num(t[2])
        if k == "/":
            return [None if x is None or not y else x / y for x, y in zip(a, b)]
        f = {"+": add, "-": sub, "*": mul}[k]
        return [None if x is None or y is None else f(x, y) for x, y in zip(a, b)]

    def ok(self, t) -> List[Optional[bool]]:
        k = t[0]
        if k == "&":
            return [False if x is False or y is False else None if x is None or y is None else True for x, y in zip(self.ok(t[1]), self.ok(t[2]))]
        if k == "|":
            return [True if x is True or y is True else None if x is None or y is None else False for x, y in zip(self.ok(t[1]), self.ok(t[2]))]
        if k == "!":
            return [None if x is None else not x for x in self.ok(t[1])]
        if k == "in":
            f, op, v = t[1], t[2], tr.fold(t[3])
            if op not in ("=", "!="):
                raise UserError(f"{TEXT[f]} yalnız = ya da != ile karşılaştırılır")
            if f == "endeks":
                r = self.members[tr.upper(t[3])]
            else:
                ok = {x: any(y.startswith(v) or f == "kol" and v in y for y in {tr.fold(x), tr.fold(dil.t(x))}) for x in set(self.text[f])}
                r = [ok[x] for x in self.text[f]]
            return list(r) if op == "=" else [not x for x in r]
        a, b, op = self.num(t[2]), self.num(t[3]), t[1]
        if op in ("=", "!="):
            return [None if x is None or y is None else (abs(x - y) < 1e-9) is (op == "=") for x, y in zip(a, b)]
        f = {"<": lt, ">": gt, "<=": le, ">=": ge}[op]
        return [None if x is None or y is None else f(x, y) for x, y in zip(a, b)]

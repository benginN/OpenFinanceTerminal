"""Tarama (EQS) ve kural (BTST) dillerinin yazımı.

Programın içinde, depoda ve bağlantılarda tek yazım vardır: fk<0,7*sek(fk) & sektor=Bankacılık; kapanis > sma(200). Türkçeden başka dilde alanlar İngilizce
adlarıyla gösterilir ve öyle de yazılabilir: pe<0.7*sector_median(pe) & sector=Banking; close > sma(200). İki yazımın alan adlarını ayrıştırıcılar her dilde
tanır (bt/model/screen.py ve strat.py ING); burada adlar gösterim için, sayılar ile sektör ve ülke adları iki yöne çevrilir.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..core import tr
from ..core.errors import UserError

BAG = {"ve": "and", "veya": "or", "değil": "not", "degil": "not"}
BIRIM = {"tn": "tn", "mr": "bn", "mn": "m", "bin": "k", "%": "%"}
TERS = {"tn": "tn", "t": "tn", "bn": "mr", "b": "mr", "m": "mn", "k": "bin"}
ADLI = ("sektor", "kol", "ulke")                                           # değeri çevrilen metin alanları
_BINLIK = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+)(\.\d+)?(?![\d,])")
_UCLU = re.compile(r"(?<![\w.,])(\d+\.\d{3})(?![\w.,])")
_OP = re.compile(r"[<>=]")
_IC = re.compile(r"(?<=[<>=*/])(\s*\d+),(\d+)(?![\d,])")                      # cümle içindeki ölçütte ondalık: 0,7*sek(fk)
_TUTAR = re.compile(r"(?<=[<>=*/])(\s*[\d.,]+)\s?(bin|mn|mr)(?!\w)")
_BAGLI = re.compile(r"(?<=[\d)%\]])(\s+)(ve|veya)(?=\s+[a-z_(!\d])")

_ad: Dict[str, str] = {}                                                   # iki dilin alan ve işlev adları → İngilizcesi
_tek: Optional["re.Pattern"] = None                                       # cümle içinde de tek başına koddur: fk, kapanis
_ikili: Optional["re.Pattern"] = None                                     # iki ad arasında işlem: yuksek - dusuk
_yer: Optional["re.Pattern"] = None                                       # yalnız işleç ya da parantez yanında koddur: ay >= 11, say(…)


def _kur() -> None:
    global _tek, _yer, _ikili
    from ..model import screen, strat
    _ad.update({**screen.ING, **{k: v for k, v in strat.ING.items() if k not in screen.ING}})
    tek = [k for k in _ad if "_" in k or k in ("fk", "pddd", "kapanis", "acilis", "degisim", "kesisim", "oynaklik", "zskor", "gecen", "mutlak", "enb", "enk", "val20")]
    w = lambda xs: "|".join(sorted(map(re.escape, xs), key=len, reverse=True))
    _yer = re.compile(rf"(?<![\w.])(?:{w(_ad)})(?=\s*[<>=]|[(\[]|\s*[*/]\s*\d)|(?<=[<>=(*/])(\s*)(?:{w(_ad)})(?![\w.])")
    _ikili = re.compile(rf"(?<![\w.])({w(_ad)})(\s?[-+*/]\s?)({w(_ad)})(?![\w.])")
    _tek = re.compile(rf"(?<![\w.])(?:{w(tek)})(?![\w.])")


def kodlu(s: str) -> bool:
    """Metnin içinde çevrilecek alan ya da işlev adı var mı"""
    if _tek is None:
        _kur()
    return bool(_tek.search(s) or _OP.search(s) and _yer.search(s) or _ikili.search(s))         # type: ignore[union-attr]


def metin(s: str, nokta: bool = True) -> str:
    """Çevrilmiş cümlenin içinde geçen kod parçaları: “fk<0,7*sek(fk)” → “pe<0.7*sector_median(pe)”"""
    if not kodlu(s):
        return s
    s = _ikili.sub(lambda m: _ad[m[1]] + m[2] + _ad[m[3]], s)                # type: ignore[union-attr]
    s = _yer.sub(lambda m: (m[1] or "") + _ad[m[0].strip()], s)              # type: ignore[union-attr]
    s = _tek.sub(lambda m: _ad[m[0]], s)                                     # type: ignore[union-attr]
    if nokta:
        s = _IC.sub(r"\1.\2", s)
    s = _TUTAR.sub(lambda m: m[1] + BIRIM[m[2]], s)
    return _BAGLI.sub(lambda m: m[1] + BAG[m[2]], s)


def kural(s: str) -> str:
    """Baştan sona kod olan yazı (strateji kuralı, işlev adı): tanınan her ad çevrilir, tek başına duran da."""
    if _tek is None:
        _kur()
    return re.sub(r"(?<![\w.])[a-zçğıöşü_][\wçğıöşü]*(?![\w.])", lambda m: _ad.get(m[0]) or BAG.get(m[0], m[0]), s)


def _tirnak(v: str) -> str:
    return f'"{v}"' if re.search(r"\s|[&|!()<>=]", v) else v


class Olcut:
    """Bir dilin ölçüt yazımı. k: o dilin komut sözlüğü (bt/dil/komut.py)."""

    def __init__(self, k: Any, nokta: bool):
        self.k, self.nokta = k, nokta

    # -- yazılan → programın yazımı --
    def sayilar(self, s: str) -> str:
        """1,000,000 → 1000000 ve 7.125 → 7.1250: üç basamaklı küme hangi dilde okunursa okunsun aynı sayı olsun"""
        if not self.nokta:
            return s
        return _UCLU.sub(r"\g<1>0", _BINLIK.sub(lambda m: m[1].replace(",", "") + (m[2] or ""), s))

    def oku(self, s: str) -> str:
        from ..model import screen
        s = self.sayilar(s)
        try:
            ts = screen.Parser(s).t
        except UserError:                                                  # neden okunamadığını ekran söyler
            return s
        out, son, i = [], 0, 0
        while i < len(ts):
            t, v, a, b = ts[i]
            j = i + 1
            if t == "num":
                out += [s[son:a], re.sub(r"[a-zA-Z]+", lambda m: TERS.get(m[0].lower(), m[0]), s[a:b])]
                son = b
            elif t == "op" and s[a:b].strip().isalpha():                   # and, ve → &
                out += [s[son:a], v]
                son = a + len(s[a:b].rstrip())
            elif t == "id" and j < len(ts) and ts[j][1] == "(" and screen.islev(v):
                out += [s[son:a], screen.islev(v)]
                son = b
            elif t == "id":
                f = screen.alan(v)
                if f in screen.TEXT and j < len(ts) and ts[j][:2] in (("op", "="), ("op", "!=")):
                    n = j + 1
                    while n < len(ts) and ts[n][0] != "op":
                        n += 1
                    if n > j + 1:
                        ham = s[ts[j + 1][2]:ts[n - 1][3]].strip()
                        x = self.k.turkcesi(ham.strip("\"'“”")) if f in ADLI else ""
                        out += [s[son:a], f, ts[j][1], _tirnak(x) if x else ham]
                        son, i = ts[n - 1][3], n
                        out.append(" " if son < len(s) and not s[son:son + 1].isspace() and s[son - 1:son].isspace() else "")
                        continue
                elif f:
                    out += [s[son:a], f]
                    son = b
                else:                                                      # başa ya da sona yazılan borsa: GERMANY pe<10
                    n = i
                    while n < len(ts) and ts[n][0] == "id" and not screen.alan(ts[n][1]):
                        n += 1
                    x = self.k.turkcesi(s[a:ts[n - 1][3]])
                    out += [s[son:a], tr.upper(x) if x else s[a:ts[n - 1][3]]]
                    son, i = ts[n - 1][3], n
                    continue
            i = j
        return ("".join(out) + s[son:]).strip()

    # -- programın yazımı → gösterilen --
    def _sayi(self, s: str) -> str:
        m = re.fullmatch(r"([\d.,]+)(\s*)([a-z%]*)(\s*)", s)
        if not m:
            return s
        x = m[1]
        if "," in x or "." in x:
            v = tr.num_in(x) or 0.0
            x = f"{v:.0f}" if v == int(v) else f"{v:.10g}".replace(".", "." if self.nokta else ",")
        return x + m[2] * bool(m[3]) + BIRIM.get(m[3], m[3]) + (m[4] or ("" if m[3] else m[2]))

    def goster(self, s: str) -> str:
        from ..model import screen
        if not _ad:
            _kur()
        try:
            ts = screen.Parser(s).t
        except UserError:
            return metin(s, self.nokta)
        out, son, i = [], 0, 0
        while i < len(ts):
            t, v, a, b = ts[i]
            j = i + 1
            if t == "num":
                out += [s[son:a], self._sayi(s[a:b])]
                son = b
            elif t == "op" and s[a:b].strip().isalpha():
                out += [s[son:a], BAG.get(tr.lower(s[a:b].strip()), s[a:b].strip())]
                son = a + len(s[a:b].rstrip())
            elif t == "id":
                f = screen.alan(v)
                if f in screen.TEXT and j < len(ts) and ts[j][:2] in (("op", "="), ("op", "!=")):
                    n = j + 1
                    while n < len(ts) and ts[n][0] != "op":
                        n += 1
                    if n > j + 1:
                        ham = s[ts[j + 1][2]:ts[n - 1][3]]
                        x = self.k.dilde(ham.strip().strip("\"'“”")) if f in ADLI else ""
                        out += [s[son:a], _ad.get(f, f), ts[j][1], (_tirnak(x) if x else ham.strip()) + ham[len(ham.rstrip()):]]
                        son, i = ts[n - 1][3], n
                        continue
                elif f:
                    out += [s[son:a], _ad.get(f, f)]
                    son = b
                elif screen.islev(v) and j < len(ts) and ts[j][1] == "(":
                    out += [s[son:a], _ad[screen.islev(v)]]
                    son = b
                else:
                    n = i
                    while n < len(ts) and ts[n][0] == "id" and not screen.alan(ts[n][1]):
                        n += 1
                    ham = s[a:ts[n - 1][3]]
                    x = self.k.dilde(ham)
                    out += [s[son:a], tr.fold(x).upper() if x and ham.isupper() and x.isascii() else x.upper() if x and ham.isupper() else x or ham]
                    son, i = ts[n - 1][3], n
                    continue
            i = j
        return "".join(out) + s[son:]


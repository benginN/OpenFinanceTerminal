"""Komutun dili. Program komutlarını Türkçe kurar: MOST ALMANYA, MAC faiz, EQS ABD kol="Yarı iletken". Kullanıcı seçili dilde yazar ("german gainers this week") ve
programın önerdiği komutu o dilde görür; ekranlar yalnız Türkçesini bilir. Türkçe yazılan komut her dilde anlaşılır.

soz/<dil>.json, elle yazılır:
  soz     komut → onu açan günlük sözler
  kelime  Türkçe sözcük → o dildeki karşılıkları; ilki komut gösterilirken de kullanılır
  sembol  kod → adı; yazısı serbest olan ekranların (KAP, FON) yanında uygulanmaz
  kalip   soru kalıbı → Türkçesi: "why is {0} falling" → "{0} neden düştü"
  dolgu   anlam taşımayan sözcükler
  ekranda ekran → Türkçe seçenek → yalnız o ekranın yanında geçerli karşılıkları: ECST "compare" → "kıyas"
Ülke, bölge ve sektör adları bu dosyada yazmasa da sözlüğün tersinden bulunur.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Callable, Dict, List, Set, Tuple

from ..core import tr
from . import BURA, Dil

_W = re.compile(r"(\w+)")
_YER = re.compile(r"\{(\d)\}")
_HARF = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def sade(t: str) -> str:
    """Harflerin üstündeki ve altındaki işaretler atılmış yazım; büyük küçük harfe dokunulmaz."""
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def yalin(t: str) -> str:
    return " ".join(sade(tr.fold(t)).split())


def _bol(v: str) -> List[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


class Komut:
    """Bir dilin komut sözlüğü. adlar: komutta geçebilen Türkçe adlar (ülke, bölge, sektör). ing: sektörlerin İngilizcesi; her dilde anlaşılır."""

    def __init__(self, d: Dil, adlar: List[str], ing: Dict[str, str]):
        self.kod = d.kod
        try:
            j = json.loads((BURA / "soz" / f"{d.kod}.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            j = {}
        self.soz: Dict[str, List[str]] = {c: _bol(v) for c, v in j.get("soz", {}).items()}
        self.ek: Tuple[str, ...] = tuple(_bol(j.get("ek", "")))
        self.dolgu: Set[str] = {yalin(x) for x in _bol(j.get("dolgu", ""))}
        self.kalip = [(re.compile(sade(p.translate(_HARF))), to) for p, to in j.get("kalip", [])]
        self.ekranda = {k: {yalin(y): a for a, v in m.items() for y in _bol(v)} for k, m in j.get("ekranda", {}).items()}
        self.bitisik = d.kod in ("zh", "ja")                       # sözcükler boşlukla ayrılmaz
        self.tablo: Dict[str, str] = {}                            # o dilde → Türkçesi
        self.adlar: Dict[str, str] = {}                            # yalnız ülke ve sektör adları
        self.ad: Dict[str, str] = {}                               # Türkçesi → o dilde
        for c, v in j.get("kelime", {}).items():
            for x in _bol(v):
                self.tablo.setdefault(yalin(x), c.strip())
            self.ad.setdefault(c.strip(), _bol(v)[0].upper() if c.isupper() else _bol(v)[0])
        for a in adlar:
            x = d.sade.get(a)
            if x:
                self.tablo.setdefault(yalin(x), a)
                self.adlar.setdefault(yalin(x), a)
                self.ad[a], self.ad[tr.upper(a)] = x, x.upper()
                if a in j.get("kelime", {}):                       # ülkenin kısa adı gösterilir: US
                    self.ad[tr.upper(a)] = _bol(j["kelime"][a])[0].upper() if len(_bol(j["kelime"][a])[0]) < 4 else x.upper()
        for x, a in ing.items():
            self.tablo.setdefault(yalin(x), a)
        kac: Dict[str, Set[str]] = {}
        for a in adlar:
            kac.setdefault(yalin(d.sade.get(a, a)), set()).add(a)
        self.cok = {x for x, v in kac.items() if len(v) > 1}        # iki ayrı Türkçe adın aynı karşılığı: ölçütte yazıldığı gibi kalır
        self.goster = {yalin(a): x for a, x in sorted(self.ad.items(), key=lambda q: not q[0].isupper())}         # "ALMANYA" ile "Almanya"dan ikincisi kalır
        self.soz = {c: _bol(v) for c, v in j.get("soz", {}).items()}
        self.sembol: Dict[str, str] = {yalin(x): c for c, v in j.get("sembol", {}).items() for x in _bol(v)}
        ks = [*self.tablo, *self.sembol]
        self.en = max((len(k.split()) for k in ks), default=1)
        ozel = sorted((k for k in ks if self.bitisik or not re.fullmatch(r"[\w ]+", k)), key=len, reverse=True)       # "p/e", "u.s."
        k0, k1 = ("", "") if self.bitisik else (r"(?<!\w)", r"(?!\w)")
        self._ozel = re.compile(k0 + "(?:" + "|".join(map(re.escape, ozel)) + ")" + k1, re.I) if ozel else None
        self._ad = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(self.ad, key=len, reverse=True))) + r")(?!\w)") if self.ad else None

    def turkcesi(self, x: str) -> str:
        """Ölçütte yazılan ülke, sektör, kol adının Türkçesi; bilinmiyorsa boş"""
        k = yalin(x)
        return "" if k in self.cok else self.adlar.get(k) or self.tablo.get(k, "")

    def dilde(self, x: str) -> str:
        """Programdaki adın bu dildeki karşılığı; yoksa boş"""
        return self.goster.get(yalin(x), "")

    def soru(self, t: str, ad: Callable[[str], str] = lambda x: x) -> str:
        """Soru kalıbı uyuyorsa Türkçe kalıba konmuş hali; uymuyorsa boş. ad: kalıptan çıkan parçanın yerine yazılacak: “bank of america” sözcük sözcük çevrilmesin diye kodu."""
        f = yalin(t)
        t = " ".join(t.split())
        if len(f) != len(t):
            t = f
        f = f.rstrip("?!. ")
        for p, to in self.kalip:
            m = p.fullmatch(f)
            if m:
                return " ".join(_YER.sub(lambda k: ad(t[slice(*m.span(int(k[1]) + 1))]) if m[int(k[1]) + 1] else "", to).split())
        return ""

    def cevir(self, t: str, sembol: Callable[[str], bool], ekran: Callable[[str], bool], once: Dict[str, str], dolgu: bool = True) -> str:
        """Sözcük sözcük Türkçesi: "german gainers this week" → "Almanya yükselenler bu hafta". Büyük harfle yazılmış kod olduğu gibi kalır (GOLD, MOST).
        once: genel sözlükten önce bakılacak sözler (emtia adı → sembol, söz → ekran kodu, sektör adları). dolgu: anlam taşımayan sözcükler atılır."""
        bak = lambda k: once.get(k) or self.tablo.get(k)
        if self._ozel:
            t = self._ozel.sub(lambda m: (bak(yalin(m[0])) or m[0]).join(("  ", "  ") if self.bitisik else ("", "")), t)
        ps = _W.split(t)
        ws, ar = ps[1::2], ps[2::2]
        out, i, n = [ps[0]], 0, len(ws)
        eski: List[int] = []                                       # çevrilmeden kalan sözcüklerin yeri
        while i < n:
            if i and ar[i - 1] == ".":                             # borsa eki: ETE.AT, RY.TO
                out += [ws[i], ar[i]]
                i += 1
                continue
            for k in range(min(self.en, n - i), 0, -1):
                if any(x.strip(" -") for x in ar[i:i + k - 1]):
                    continue
                v = bak(" ".join(yalin(w) for w in ws[i:i + k]))
                if v is None or k == 1 and self._kalsin(ws, i, sembol, ekran):
                    continue
                out += [v, ar[i + k - 1]]
                i += k
                break
            else:
                eski.append(len(out))
                out += [ws[i], ar[i]]
                i += 1
        s = "".join(out)
        if not dolgu or re.search(r"[<>=]", s):                    # ölçütteki "and" bağlaçtır
            return s
        for k in eski:
            if yalin(out[k]) in self.dolgu and not (len(out[k]) > 1 and out[k].isupper() and not t.isupper() and sembol(out[k])):          # “compare ON and IT”
                out[k] = ""
        return " ".join("".join(out).split()) or s

    def _kalsin(self, ws: List[str], i: int, sembol: Callable[[str], bool], ekran: Callable[[str], bool]) -> bool:
        w = ws[i]
        if w.isupper() and len(w) > 1 and (sembol(w) or ekran(w)) and yalin(w) not in ("us", "uk"):
            return True
        return i > 0 and yalin(w) in ("us", "uk") and not ekran(ws[i - 1]) and sembol(ws[i - 1])          # Bloomberg yazımı: AAPL US

    def yaz(self, a: str) -> str:
        """Komutun yazı parçası seçili dilde: ALMANYA → GERMANY, faiz → interest rate"""
        return self._ad.sub(lambda m: self.ad[m[0]], a) if self._ad and a else a

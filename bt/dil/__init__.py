"""Arayüz dili. Program Türkçe yazılır ve Türkçe hesaplar; yanıt tarayıcıya giderken seçili dile tek yerde (out) çevrilir.

Böylece ekranlar, testler, depo ve önbellek dilden habersizdir. Metnin kaynaktaki kalıbı ("{0} hisse yükseldi") bulunur, içindeki sayı, tarih ve alt
metinler ayrıca çevrilip yeni dilin kalıbına konur. Çeviri dosyaları: tr.json (kimlik → Türkçe kalıp, bt/dil/topla.py yazar) ve en.json, de.json … (kimlik → çeviri).
Bir dilde olmayan metin İngilizcesine, o da yoksa Türkçesine düşer. Şirket adı, haber, bildirim, kullanıcının kendi notu çevrilmez.
Kalıpta {0|share|shares}: 0. değerin sayısına göre sözcük seçer; kaç biçim olduğu dile bağlıdır (cogul). Kimliğe eklenen "@KOD", çevirinin yalnız o ekranda geçtiğini
söyler: aynı Türkçe sözcük iki ekranda başka şey demekse ("Alış": Bid ya da Buy).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import pathlib
import re
import threading
from itertools import islice
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from ..core import tr
from .kod import Olcut, kodlu
from .kod import kural as kod_kural
from .kod import metin as kod_yaz

BURA = pathlib.Path(__file__).resolve().parent
KAYNAK = "tr"
VARSAYILAN = "en"


def _json(ad: str) -> dict:
    try:
        return json.loads((BURA / f"{ad}.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


BICIM: Dict[str, dict] = _json("diller")


def _ek_sozluk(kod: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """yeni/<iş>.<dil>.json: daha büyük sözlüğe katılmamış çeviriler, {"Türkçe kalıp": "çeviri"}. Yalnız o ekranda geçen karşılık "Türkçe kalıp@KOD" diye yazılır."""
    a: Dict[str, str] = {}
    b: Dict[str, str] = {}
    for p in sorted((BURA / "yeni").glob(f"*.{kod}.json")):
        for s, v in json.loads(p.read_text(encoding="utf-8")).items():
            m = re.search(r"(?<=\S)@([A-Z]{2,5})$", s)
            i = hashlib.sha1((s[:m.start()] if m else s).encode("utf-8")).hexdigest()[:8]
            a[i] = s[:m.start()] if m else s
            b[i + m[0] if m else i] = v
    return a, b


def diller() -> List[str]:
    """Çevirisi olan diller; ana dil başta."""
    return [k for k in BICIM if k == KAYNAK or (BURA / f"{k}.json").exists()]


# --- sayı ve tarih ----------------------------------------------------------------------------------------------------------
_AY = {tr.fold(a): i for i, a in enumerate(tr.AYLAR)}
_AY.update({tr.fold(a): i for i, a in enumerate(tr.AY)})
_AYLAR = "|".join(sorted(set(tr.AYLAR) | set(tr.AY), key=len, reverse=True))
_TARIH = re.compile(rf"(?<![\w.])(\d{{1,2}}) ({_AYLAR})(?: (\d{{4}}))?(?!\w)")
_AYYIL = re.compile(rf"(?<!\w)({_AYLAR}) (\d{{4}})(?!\w)")
_AYYY = re.compile(rf"(?<![\w.])({'|'.join(tr.AY)}) (\d\d)(?![\w.:,]|\s\d{{4}})")
_GG = re.compile(r"(?<![\w.])(\d{2})\.(\d{2})\.(\d{4})(?![\w.]*\d)")
_SAYI = re.compile(r"(?<![\w.,/:−-])([−+±]?)(%?)([−+]?)(\d{1,3}(?:\.\d{3})+|\d+)(,\d+)?(x?)(?![\w/:]|[.,]\d)(?: (tn|mr|mn|bin)(?!\w))?(?: (TL)(?!\w))?")
_CEYREK = re.compile(r"(?<![\w.])(?:(\d{4}) )?(IV|I{1,3}|[1-4])\. çeyrek(?: (\d{4}))?(?!\w)")
_HAFTA = re.compile(r"(?<![\w.])(\d{1,2})\. hafta (\d{4})(?!\d)")
_SIRA = re.compile(r"(?<![\w.,])(\d+|\d{1,3}(?:\.\d{3})+)\. / (?=\d)")
_EK = re.compile(r"(?<=[\w%)])['’](?:[a-zçğıöşü]{1,7})(?!\w)")
_PARA = re.compile(r"TL|[A-Z]{3}")
_SAYISI = re.compile(r"[−+-]?%?\d[\d.,]*x?")
_AYGUN = frozenset([*tr.AYLAR, *tr.AY, *tr.GUN])          # "Aralık" ve "Ara" aynı zamanda gündelik sözcüktür, "Pazar" hem gün hem piyasa
_KAT = {"tn": 1e12, "mr": 1e9, "mn": 1e6, "bin": 1e3}


class Bicim:
    """Bir dilin sayı ve tarih yazımı. web/js/core/fmt.js aynı tabloyu kullanır (/dil.js ile gider)."""

    def __init__(self, kod: str):
        self.b = b = BICIM[kod]
        self.kod, self.nokta = kod, b["ondalik"] == "."
        self._swap = str.maketrans({".": b["binlik"], ",": b["ondalik"]})
        self._gun = [(re.compile(rf"(?<!\w){g}(?!\w)"), b["gunler"][i]) for i, g in enumerate(tr.GUN)]

    def tarih(self, d: int, m: int, y: Optional[int], uzun: bool = False) -> str:
        b, ay = self.b, self.b["aylar" if uzun else "ay"][m - 1]
        if y is None:
            return b.get("aykisa", "{d} {ay}").format(d=d, m=m, ay=ay)
        return b["gun"].format(d=d, m=m, ay=ay, y=y)

    def rakam(self, d: int, m: int, y: int) -> str:
        return self.b["tarih"].format(d=d, m=m, dd=f"{d:02d}", mm=f"{m:02d}", y=y, ay=self.b["ay"][m - 1])

    def _say(self, m: "re.Match") -> str:
        i1, yuz, i2, tam, ond, x, birim, para = m.groups()
        s = tam + (ond or "")
        if not ond and not yuz and not birim and not para and "." not in tam and not x:
            return m.group(0)                                 # düz tamsayı: yıl, adet
        if birim:
            v = float(s.replace(".", "").replace(",", ".")) * _KAT[birim]
            bs = [len(ond) - 1 if ond else 0]
            for k, u in self.b["birim"]:
                if v >= k * 0.9995:
                    q = v / k
                    n = bs[0] if k == _KAT[birim] else (0 if q >= 100 else 1 if q >= 10 else 2)
                    s = f"{q:,.{n}f}".translate(str.maketrans(",.", ".,"))
                    birim = u
                    break
            else:
                s, birim = f"{v:,.0f}".replace(",", "."), ""
        s = s.translate(self._swap)
        if yuz:
            s = self.b["yuzde"].format(s)
        return (i1 or i2) + s + x + ("" if not birim else birim if self.b.get("bitisik") or len(birim) == 1 and birim.isascii() and self.kod == "en" else "\u00a0" + birim) + ("" if not para else " " + self.b["para"])

    def cevir(self, s: str) -> str:
        """Türkçe yazılmış sayı, tarih ve gün adlarını bu dilin yazımına çevirir."""
        if not any(c.isdigit() for c in s) and "çeyrek" not in s:
            if s in tr.GUN:
                return self.b["gunler"][tr.GUN.index(s)]
            if s in tr.AYLAR:
                return self.b["aylar"][tr.AYLAR.index(s)]
            if s in tr.AY:
                return self.b["ay"][tr.AY.index(s)]
            return self.b["para"] if s == "TL" else s
        s = _CEYREK.sub(lambda m: self.b.get("ceyrek", "Q{q} {y}").format(q=int(m[2]) if m[2].isdigit() else ["I", "II", "III", "IV"].index(m[2]) + 1, y=m[1] or m[3] or "").strip(), s)
        s = _HAFTA.sub(lambda m: self.b.get("hafta", "week {n}, {y}").format(n=int(m[1]), y=m[2]), s)
        s = _SIRA.sub(r"\1 / ", s)
        s = _GG.sub(lambda m: self.rakam(int(m[1]), int(m[2]), int(m[3])) if 1 <= int(m[2]) <= 12 else m[0], s)
        s = _TARIH.sub(lambda m: self.tarih(int(m[1]), _AY[tr.fold(m[2])] + 1, int(m[3]) if m[3] else None, m[2] in tr.AYLAR and m[2] not in tr.AY), s)
        s = _AYYIL.sub(lambda m: self.b.get("ayyil", "{ay} {y}").format(ay=self.b["aylar" if m[1] in tr.AYLAR and m[1] not in tr.AY else "ay"][_AY[tr.fold(m[1])]], m=_AY[tr.fold(m[1])] + 1, y=m[2]), s)
        s = _AYYY.sub(lambda m: self.b.get("ayyy", "{ay} ’{yy}").format(ay=self.b["ay"][_AY[tr.fold(m[1])]], yy=m[2], m=_AY[tr.fold(m[1])] + 1), s)
        for k, g in self._gun:
            s = k.sub(g, s)
        return _SAYI.sub(self._say, s)


_COGUL: Dict[str, Callable[[float], int]] = {
    "tek": lambda n: 0,
    "": lambda n: 0 if n == 1 else 1,
    "fr": lambda n: 0 if n < 2 else 1,
    "ru": lambda n: 1 if n != int(n) else 0 if n % 10 == 1 and n % 100 != 11 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2,
    "pl": lambda n: 1 if n != int(n) else 0 if n == 1 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2,
    "ar": lambda n: 0 if n == 0 else 1 if n == 1 else 2 if n == 2 else 3 if 3 <= n % 100 <= 10 else 4 if 11 <= n % 100 <= 99 else 5,
}
_SAY = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
_YER = re.compile(r"\{(\d+)((?:\|[^{}|]*)+)?\}")


_ICCUMLE = re.compile(r"(?<=[a-zçğıöşü\d%)”]{2}[.!?])\s+(?=[A-ZÇĞİÖŞÜ“])|(?<=[a-zçğıöşü]{3}[.!?])(?<!ort\.)(?<!örn\.)\s+(?=\d)")          # metnin içinde cümle sınırı; sayıyla başlayan cümle de olur
_YENI = re.compile(r"[.)…]*\s+[A-ZÇĞİÖŞÜ(“%\d]|[A-ZÇĞİÖŞÜ“]| · |; |, |\n|[.)…!?]+\s*$")
_BITTI = re.compile(r"[.!?:]\s*$| · $|\n$")
_SONU = re.compile(r"[.)…]*")


class Kalip:
    """Boşluklu metin: "{0} hisse yükseldi" """
    __slots__ = ("src", "bas", "orta", "son", "to", "agir", "n", "demir", "kuyruk", "yanyana", "acik")

    def __init__(self, src: str, to: str, demir: List[str]):
        self.src = src
        ps, i = [], 0
        for m in _YER.finditer(src):
            ps.append(_ac(src[i:m.start()]))
            i = m.end()
        self.bas, self.orta, self.son, self.n = ps[0], ps[1:], _ac(src[i:]), len(ps)
        self.to, self.demir = to, frozenset(demir)
        self.agir = sum(not c.isspace() for q in [*ps, self.son] for c in q) if any(c.isalnum() for q in [*ps, self.son] for c in q) else 0
        dolu = next((q for q in reversed([self.bas, *self.orta]) if q.strip()), "") if not self.son else self.son          # sondaki boşluklar boş kalınca metnin sonundan silinen aralık
        self.yanyana = any(not q.strip() for q in self.orta)          # aralarında yalnız boşluk olan yerler: hangi bölünüşün doğru olduğuna parçalara bakılarak karar verilir
        q = [self.bas, *self.orta, self.son]                 # iki yanı da cümle sınırı olan boşluğa birden çok cümle düşebilir, ötekine düşemez
        self.acik = [(not a if not i else False) or bool(_BITTI.search(a)) if _SONU.fullmatch(b) and i == self.n - 1 or _YENI.match(b) else False for i, (a, b) in enumerate(zip(q, q[1:]))]
        self.kuyruk = 0 if self.son else sum(1 for q in self.orta if not q.strip()) + (dolu[-1:] == " ")

    def esle(self, s: str) -> Iterator[List[str]]:
        """Boşluklara düşen parçalar. Aradaki sabit metinde birden çok yerde geçiyorsa bölünüşlerin her biri: önce soldan ilki, en çok 12."""
        for n in range(self.kuyruk + 1):
            t = s + " " * n
            a, b = len(self.bas), len(t) - len(self.son)
            if a <= b and t.startswith(self.bas) and t.endswith(self.son):
                bir = False
                for g in islice(self._bol(t, 0, a, b), 12):
                    if self._olur(g):
                        bir = True
                        yield g
                if bir:
                    return

    def _olur(self, g: List[str]) -> bool:
        for i, x in enumerate(g):
            if "\n" in x and not self.acik[i]:                  # satırlar ayrı metinlerdir
                return False
            if len(x) > 6 and not self.acik[i] and x[0] not in ".,;:·" and (" · " in x or _ICCUMLE.search(x)):
                return False
        return True

    def _bol(self, s: str, i: int, a: int, b: int) -> Iterator[List[str]]:
        if i == len(self.orta):
            yield [s[a:b]]
            return
        q = self.orta[i]
        j = s.find(q, a, b)
        while j >= 0:
            for g in self._bol(s, i + 1, j + len(q), b):
                yield [s[a:j], *g]
            j = s.find(q, j + 1, b)


def _ac(s: str) -> str:
    return s.replace("{{", "{").replace("}}", "}")


_SOZ = re.compile(r"\w+")
_UNVAN = re.compile(r"\b(?:A\.?\s?Ş\.?|Ltd\.?(?: Şti\.?)?|Inc\.?|AG|GmbH|S\.?A\.?|B\.?V\.?|LLC|PLC)$", re.I)        # şirket unvanının sonu
_TIRNAK = re.compile(r"“[^”]*” ")
_BASI = re.compile(r"(?:; |, | · |: |\. )(?=.{3})")                         # cümleye eklenen parça: "; son yıllık TÜFE %{0}"
_SAYILI = re.compile(r"([%₺$€]?[−-]?\d[\d.,]*)['’][a-zçğıöşü]{1,7}")            # %9'u, 200'ün
_KUCUKAY = {tr.lower(x): x for x in (*tr.AYLAR, *tr.GUN)}
_AYRAC = re.compile(r"( · |\n+|; |: | \| | – | → | ÷ | \(|\)(?=$|[ ,.:;])|, | / |[“”])")
_KOMUT = re.compile(r"`([^`]+)`")
_ISARET = re.compile(r"([^\w\s“\"'(%−+-]+\s*|[±~]\s*)(?=[\w%“+−-])")          # ▲ ▼ ● ~ gibi baştaki işaret
_IMTIYAZLI = " imtiyazlı pay"
_URET = re.compile(r"Nakit [A-Z]{2,3}$|Hazine (?:TÜFE|USD|EUR|[a-zçğıöşü]+ )|.+ vadeli \d|\d+ \w+(?: \d{4})?: \S+(?: \w+)? pay geri ")          # adını programın kurduğu varlıklar: "Hazine kuponsuz 12 Ara 2026"
_SONUC = re.compile(r"[✓!] ")
_PARANTEZ = re.compile(r"(.+?) \(([^()]{1,24})\)")
_CUMLE = re.compile(r"(?<=[.!?…:])\s+(?=[A-ZÇĞİÖŞÜ“\"'%\d(])")
_TRHARF = re.compile(r"[çğıöşüÇĞİÖŞÜ]")


class Dil:
    """Bir dilin sözlüğü."""

    def __init__(self, kod: str, kaynak: Dict[str, str], ceviri: Dict[str, str]):
        self.kod, self.bicim, self.ceviri = kod, Bicim(kod), ceviri
        self.sade: Dict[str, str] = {}
        self.kucuk: Dict[str, str] = {}
        self.dizin: Dict[str, List[Kalip]] = {}
        self.her: List[Kalip] = []
        self.cogul = _COGUL[self.bicim.b.get("cogul", "")]
        self.bellek: Dict[str, Tuple[Optional[str], int]] = {}
        self.ozel: Dict[str, List[Tuple[str, str]]] = {}          # ekran kodu → yalnız orada geçerli çeviriler
        self._ekran: Dict[str, "Dil"] = {}
        for i, to in ceviri.items():
            k, at, kod = i.partition("@")
            if at and k in kaynak:
                self.ozel.setdefault(kod, []).append((kaynak[k], to))
        ks: List[Tuple[str, Kalip]] = []
        sayac: Dict[str, int] = {}
        for i, src in kaynak.items():
            to = ceviri.get(i)
            if to is None:
                continue
            if kodlu(to):
                to = kod_yaz(to, self.bicim.nokta)
            m = _BASI.match(src)
            for a, b in ((src, to),) + (((src[m.end():], to[m.end():]),) if m and to.startswith(m[0]) else ()):
                if _YER.search(a):
                    k = Kalip(a, b, self._demir(a))
                    ks.append((a, k))
                    for w in k.demir:
                        sayac[w] = sayac.get(w, 0) + 1
                elif a == src:
                    self.sade[_ac(a)] = _ac(b)
                else:
                    self.sade.setdefault(_ac(a), _ac(b))
        for s, t in self.sade.items():
            self.kucuk.setdefault(tr.lower(s), t)
        for src, k in ks:
            if k.demir:
                self.dizin.setdefault(min(sorted(k.demir), key=lambda w: (sayac[w], -len(w))), []).append(k)
            elif k.agir:
                self.her.append(k)
        for v in [*self.dizin.values(), self.her]:
            v.sort(key=lambda k: (-k.agir, k.n))
        # Yanlış eşleşmeyi ayırmaya yarar: arayüzün Türkçe sözcükleri çeviride kalmışsa o eşleşme zayıftır
        cs = {w for t in ceviri.values() for q in (t.lower(), tr.lower(t)) for w in _SOZ.findall(q)}          # tr.lower("BIST") = "bıst"
        self.turkce = {w for s in kaynak.values() for w in _SOZ.findall(tr.lower(s)) if len(w) > 2 and not w.isdigit()} - cs

    def ekran(self, kod: str) -> "Dil":
        """Bu ekrana özgü çevirileri önce deneyen sözlük; yoksa kendisi."""
        o = self.ozel.get(kod)
        if not o:
            return self
        d = self._ekran.get(kod)
        if d is None:
            d = copy.copy(self)
            d.bellek, d.sade, d.dizin, d.her = {}, dict(self.sade), dict(self.dizin), list(self.her)
            for src, to in o:
                if not _YER.search(src):
                    d.sade[_ac(src)] = _ac(to)
                    continue
                k = Kalip(src, to, self._demir(src))
                for a, xs in d.dizin.items():
                    if any(x.src == src for x in xs):
                        d.dizin[a] = [k if x.src == src else x for x in xs]
                d.her = [k if x.src == src else x for x in d.her]
            self._ekran[kod] = d
        return d

    @staticmethod
    def _demir(src: str) -> List[str]:
        """Kalıbın her örneğinde aynen geçen tam sözcükler (boşluğa bitişik olan sayılmaz)"""
        out, q = [], _YER.sub("\0", _ac(src))
        for m in _SOZ.finditer(q):
            if (m.start() == 0 or q[m.start() - 1] != "\0") and (m.end() == len(q) or q[m.end()] != "\0"):
                out.append(m.group())
        return out

    # -- eşleme --
    def _uyum(self, g: List[str]) -> int:
        """Bölünüşün parçaları ne kadar bütün: sözlükteki metin ve tarih 2, sayı ve para birimi 1"""
        return sum(2 if len(x) > 3 and x in self.sade or _TARIH.fullmatch(x) or _GG.fullmatch(x) else 1 if _PARA.fullmatch(x) or _SAYISI.fullmatch(x) else 0 for x in g)

    def _artik(self, s: str) -> int:
        return sum(1 for w in _SOZ.findall(tr.lower(s)) if w in self.turkce)

    def _doldur(self, k: Kalip, g: List[str]) -> Tuple[str, int]:
        ds: List[Tuple[str, int]] = [self.deger(x) for x in g]
        if k.agir <= 3 and k.src.startswith("{0} ve {1}"):     # iki yanı da bilinen ad değilse başkasının adıdır: "Denetim ve Müşavirlik A.Ş."
            ds = [(v, a + (any(c.islower() for c in x) and self._bul(x)[0] is None)) for (v, a), x in zip(ds, g)]

        def yer(m: "re.Match") -> str:
            i = int(m[1])
            if not m[2]:
                return ds[i][0]
            q = _SAY.findall(g[i])                            # sözcüğe en yakın sayı: "son 24 ayın 1"
            n = float(q[-1].replace(".", "").replace(",", ".")) if q else 2
            b = m[2][1:].split("|")
            return b[min(self.cogul(n), len(b) - 1)]
        return _ac(_YER.sub(yer, k.to)), sum(d[1] for d in ds)

    def _baskasinin(self, g: List[str]) -> bool:
        """"… ve …" programın iki adı mı, yoksa başkasının sözü mü? Tanınmayan yanında küçük harfli sözcük varsa ("Ham petrol ve petrol ürünleri taşımacılığı")
        ya da ikisi birlikte tek şirketin adıysa ("Deniz İşletmeciliği ve Tankerciliği A.Ş.") sözün yarısı çevrilmez."""
        yad = [x for x in g if any(c.islower() for c in x) and self._bul(x)[0] is None]
        return any(re.search(r"(?:^|\s)[a-zçğıöşü]{3,}", x) for x in yad) or bool(yad) and bool(_UNVAN.search(g[-1])) and not any(_UNVAN.search(x) for x in g[:-1])

    def deger(self, x: str) -> Tuple[str, int]:
        """Kalıptaki boşluğa düşen parça: metinse çevrilir, sayıysa biçimi değişir, adsa olduğu gibi kalır (Türkçe eki düşer)."""
        if not x:
            return "", 0
        m = _SAYILI.fullmatch(x)
        if m:
            x = m[1]
        v, a = self._bul(x)
        if v is not None:
            return v, a
        y = _EK.sub("", x)
        if y != x:
            v, a = self._bul(y)
            if v is not None:
                return v, a
        y = self.bicim.cevir(y)
        return y, self._artik(y)

    def _bul(self, s: str) -> Tuple[Optional[str], int]:
        """(çeviri ya da None, içinde kalan Türkçe sözcük sayısı)"""
        r = self.bellek.get(s)
        if r is None:
            self.bellek[s] = (None, 99)                      # kendine dönen kalıp sonsuza gitmesin
            r = self._ara(s)
            if len(self.bellek) > 60000:
                self.bellek.clear()
            self.bellek[s] = r
        return r

    def _ara(self, s: str) -> Tuple[Optional[str], int]:
        v = self.sade.get(s)
        if v is not None:
            return v, 0
        if _KODU.fullmatch(s) and kodlu(s):                 # kullanıcının ölçütü ya da kuralı
            v = _kod_metni(s)
            if v:
                return v, 0
        if _SAYI.fullmatch(s) or _CEYREK.fullmatch(s) or _HAFTA.fullmatch(s):          # "12,4 mr TL", "III. çeyrek 2026", "52. hafta 2026"
            return self.bicim.cevir(s), 0
        m = _SONUC.match(s)                                  # "✓ 31 dönemin 21 tanesinde önde": işaret kalıbın boşluğuna düşmesin
        if m:
            v = self._tam(s[m.end():])
            if v is not None:
                return m[0] + v, 0
        if " " in s:                                         # çok sözcüklü ad: "kısa vadeli dönüş", "Düşük oynaklık"
            v = self.kucuk.get(tr.lower(s))
            if v is not None:
                return self._harf(s, v), 0
            v = self._liste(s)
            if v is None:
                v = self._tam(s)
            if v is None and s[-1] in ".;:":                 # noktası birleştirilirken konmuş cümle
                v = self._tam(s[:-1])
                v = v + s[-1] if v is not None else None
            if v is None and "; " in s:
                vs = [self._tam(p) for p in s.split("; ")]
                v = "; ".join(vs) if all(vs) else None          # type: ignore[arg-type]
            if v is not None:
                return v, 0
        q = s.strip()
        if s in _KUCUKAY:                                    # "Mali yıl eylül ayında bitiyor"
            return self.bicim.cevir(_KUCUKAY[s]), 0
        if q != s:
            if not q:
                return None, 0
            v, a = self._bul(q)
            i = s.index(q)
            return (None if v is None else s[:i] + v + s[i + len(q):]), a
        if not any(c.isalpha() for c in s) or not _SOZ.search(s):
            y = self.bicim.cevir(s)
            return (y, 0) if y != s else (None, 0)
        en: Tuple[Optional[str], int] = (None, 99)
        ws = set(_SOZ.findall(s))
        dene = [k for w in ws for k in self.dizin.get(w, ()) if k.demir <= ws]
        dene.sort(key=lambda k: (-k.agir, k.n, k.src))          # src: eşit ağırlıkta kalıplardan hangisinin seçileceği süreçten sürece değişmesin
        for k in dene + self.her:
            iyi = -99
            for g in k.esle(s):
                if k.agir <= 3 and k.src.startswith("{0} ve {1}") and self._baskasinin(g):
                    continue
                v, a = self._doldur(k, g)
                u = self._uyum(g) if k.yanyana else 0
                if en[0] is None or a < en[1] or a == en[1] and u > iyi > -99:
                    en, iyi = (v.rstrip() if k.kuyruk else v, a), u
                    if not a and not k.yanyana:
                        return en
            if iyi > -99 and not en[1]:
                return en
        v, a = self._parca(s)
        if v is not None and (en[0] is None or a < en[1]):
            en = (v, a)
        if en[0] is None:
            v = self.kucuk.get(tr.lower(s))                  # cümle başında büyüyen ya da küçülen sözcük; bütünü büyük harfse sembol kodudur (ADI, NET, ON)
            if v is not None and not (1 < len(s) <= 5 and s.isascii() and s.isupper()):
                return self._harf(s, v), 0
            y = self.bicim.cevir(s)
            if y != s:
                return y, self._artik(y)
        return en

    @staticmethod
    def _harf(s: str, v: str) -> str:
        """Çevirinin ilk harfi, yazıdakinin büyüklüğünde; kısaltmaya dokunulmaz (GDP)"""
        if s[0] == tr.upper(s[0]) and s[0] != tr.lower(s[0]):
            return v[:1].upper() + v[1:]
        return v if v.split(" ")[0][1:2].isupper() else v[:1].lower() + v[1:]

    def _parca(self, s: str) -> Tuple[Optional[str], int]:
        """Birden çok metnin art arda ya da ayraçla dizildiği yazı: önce bilinen en uzun baş, olmazsa ayraçlar arasındaki parçalar tek tek."""
        if "\n" in s:                                        # paragraflar ayrı ayrı; birkaçı birlikte tek metinse bölünmez
            qs, art, i = re.split(r"(\n+)", s), 0, 0
            pr: List[str] = []
            while i < len(qs):
                for j in range(len(qs) if i else len(qs) - 2, i, -2):
                    v, k = self._tek("".join(qs[i:j])) if qs[i] else ("", 0)
                    if v is not None and not k:
                        break
                else:
                    j = i + 1
                    v, k = self.deger(qs[i])
                pr += [v or "", qs[j] if j < len(qs) else ""]
                art += k
                i = j + 1
            return "".join(pr), art
        ps = s.split(" · ")
        if len(ps) > 1 and not _ISARET.match(s):             # "Kasım 2026 · Son 12 ayın toplamı. Eksi: açık"
            vs = [self.deger(p) for p in ps]
            return " · ".join(v for v, _ in vs), sum(k for _, k in vs)
        kes = [m.span() for m in _CUMLE.finditer(s)]
        en: Tuple[Optional[str], int] = (None, 99)
        for a, b in reversed(kes):
            v, k = self._tek(s[:a])
            if v is not None and k == 0:
                v2, k2 = self.deger(s[b:])
                if k2 < en[1]:                               # "… %24. Soluk katsayı … ayrışmıyor. Gram altın …": son ikisi birlikte tek metin olabilir
                    en = v + " " + v2, k2
                if not k2:
                    break
        if en[0] is not None:
            return en
        if kes:                                              # cümleler tek tek: biri sözlükte yoksa ötekiler yine çevrilsin
            out, art, son = [], 0, 0
            uc = kes + [(len(s), len(s))]
            while son < len(s):
                kal = [q for q in uc if q[0] > son]
                for a, b in reversed(kal[1:]):               # birkaç cümlesi birlikte sözlükte olan parça bölünmez
                    v, k = self._tek(s[son:a])
                    if v is not None and not k:
                        break
                else:
                    a, b = kal[0]
                    v, k = self.deger(s[son:a])
                out += [v, " " if a < len(s) else ""]
                art += k
                son = b
            y = "".join(out)
            if y != s and art < self._artik(s):
                return y, art
        for a, b in reversed([m.span() for m in _AYRAC.finditer(s)] if len(s) > 40 else []):
            v = self.bicim.cevir(s[:a]) if _SAYI.fullmatch(s[:a]) or _TARIH.fullmatch(s[:a]) or _GG.fullmatch(s[:a]) else self._tam(s[:a])
            if v is not None:
                v2 = self._tam(s[a:]) or self._tam(s[a:].strip()) and " " + self._tam(s[a:].strip())          # type: ignore[operator]                        # ayracıyla birlikte sözlükte olan ek parça
                if v2 is not None:
                    return v + v2, 0
                v2, k2 = self.deger(s[b:])
                return v + s[a:b] + v2, k2
        m = _TIRNAK.match(s)
        if m:                                                # “yazılan” ardından gelen söz: tırnak içi olduğu gibi kalır
            v = self._tam(s[m.end():])
            if v is not None:
                return m[0] + v, 0
        m = _ISARET.match(s)
        if m:
            v, a = self._bul(s[m.end():])
            if v is not None:
                return m.group() + v, a
        if s[-1] in ".:,;!?…*" and len(s) > 1:
            v, a = self._bul(s[:-1])
            if v is not None:
                return v + s[-1], a
        ps = _AYRAC.split(s)
        if len(ps) < 3:
            return self._uc(s)
        out, art, var, son = [], 0, False, 0
        for i, p in enumerate(ps):
            if i < son:
                continue
            j = next((j for j in range(min(i + 5, len(ps)), i + 1, -1) if "".join(ps[i:j]) in self.sade), 0) if p and not i % 2 else 0          # ayracı içinde olan ad: "Genel müdür (CEO)"
            if j:
                out.append(self.sade["".join(ps[i:j])])
                var, son = True, j
                continue
            if i % 2 or not p:
                out.append(p)
                continue
            v, a = (self.bicim.cevir(p), 0) if p in _AYGUN else self._bul(p)          # "Ara · %31,1": düğme değil, ay
            if v is None:
                y = self.bicim.cevir(p)
                var = var or y != p
                out.append(y)
                art += self._artik(y)
            else:
                var = True
                out.append(v)
                art += a
        return ("".join(out), art) if var else (None, 0)

    def _uc(self, s: str) -> Tuple[Optional[str], int]:
        """Bir ucunda sayı, kod ya da işaret duran kısa yazı: "11:00 yarın", "5 yıllık TL tahvili %38,0", "GARAN günlük değişim −%3,2" """
        w = s.split(" ")
        if not 2 <= len(w) <= 12:
            return None, 0
        veri = lambda x: any(c.isdigit() for c in x) or not any(c.isalpha() for c in x) or x.isupper() and x.isascii() and x not in self.sade or x in _AYGUN
        a, b = 0, len(w)
        while a < b and veri(w[a]):
            a += 1
        while b > a and veri(w[b - 1]):
            b -= 1
        if a == b or (a, b) == (0, len(w)):
            return None, 0
        en: Tuple[Optional[str], int] = (None, 99)
        for i, j in (*((0, j) for j in range(len(w) - 1, b, -1)), (0, b), (a, len(w)), (a, b)):           # önce en az eksilen: "10 yıllık TL devlet tahvili" ve "Hindistan Nifty 50" bir bütündür
            if (i, j) != (0, len(w)):
                v, k = self._bul(" ".join(w[i:j]))
                if v is not None and k < en[1]:
                    en = " ".join(x for x in (self.bicim.cevir(" ".join(w[:i])), v, self.bicim.cevir(" ".join(w[j:]))) if x), k
                    if not k:
                        break
        return en if en[0] is not None else (None, 0)

    def _tam(self, s: str) -> Optional[str]:
        """Bölmeden, sözlükteki metin ya da içinde Türkçe kalmayan kalıp"""
        v = self.sade.get(s)
        if v is not None:
            return v
        ws = set(_SOZ.findall(s))
        for k in sorted((k for w in ws for k in self.dizin.get(w, ()) if k.demir <= ws), key=lambda k: (-k.agir, k.src)):
            for g in k.esle(s):
                v, a = self._doldur(k, g)
                if not a:
                    return v.rstrip() if k.kuyruk else v
        return None

    def _oge(self, p: str) -> Optional[str]:
        """Sıradaki tek ad: "Tekstil ve deri", "geri alım (22)", "THYAO (%1,2)" """
        v = self.sade.get(p) or self.kucuk.get(tr.lower(p))
        if v:
            return self.sade.get(p) or self._harf(p, v)
        m = _PARANTEZ.fullmatch(p)
        if not m:
            return None if any(c.islower() for c in p) or self._artik(p) or any(w in self.sade for w in _SOZ.findall(p)) else self.bicim.cevir(p)
        v = m[1] if re.fullmatch(r"[A-Z0-9._-]+", m[1]) else self.sade.get(m[1]) or self.kucuk.get(tr.lower(m[1]))
        i = self.bicim.cevir(m[2])
        if v and self._artik(i):
            i, a = self._bul(m[2])                           # type: ignore[assignment]
            v = v if i and not a else None
        return f"{self._harf(m[1], v)} ({i if i != m[2] else self._tam(i) or i})" if v else None

    def _liste(self, s: str) -> Optional[str]:
        """Bilinen adların sırası: "değer, kısa vadeli dönüş, zirveye yakınlık", "Bankacılık (%1,2), Tekstil ve deri (%1,0) ve Sigorta (%0,9)" """
        ps = s.split(", ")
        if len(ps) == 1 and " ve " not in s and s[-1] != ")":
            return None
        out, i = [], 0
        while i < len(ps):
            for j in range(min(len(ps), i + 4), i, -1):      # "Orman, kağıt ve basım" tek addır
                p = ", ".join(ps[i:j])
                v = self._oge(p)
                for m in re.finditer(" ve ", p) if not v and j == len(ps) else ():
                    a, b = self._oge(p[:m.start()]), self._oge(p[m.end():])
                    if a and b:
                        v = f"{a} {self.sade.get('ve', 've')} {b}"
                        break
                if v:
                    break
            else:
                return None
            out.append(v)
            i = j
        return ", ".join(out)

    def _tek(self, s: str) -> Tuple[Optional[str], int]:
        v = self.sade.get(s)
        return (v, 0) if v is not None else self._bul(s)

    # -- dışarıya --
    def metin(self, s: str) -> str:
        v = self._bul(s)[0]
        return s if v is None else v

    def ad(self, s: str) -> str:
        """Kaynaktan gelen ad ya da başlık: yalnız tamamı sözlükteyse çevrilir (Altın, Özel Durum Açıklaması)."""
        v = self.sade.get(s)
        if v is None and s.endswith(_IMTIYAZLI):               # "WesBanco, Inc. imtiyazlı pay": adı kaynağın, sonu programın (bt/sources/nasdaq.py)
            return s[:-len(_IMTIYAZLI)] + " " + self.sade.get(_IMTIYAZLI[1:], _IMTIYAZLI[1:])
        if v is None and _URET.match(s):
            v = self.metin(s)
            v = None if s.endswith("…") and _TRHARF.search(v) else v          # kesilmiş adın yarısı çevrilmesin
        return s if v is None else v


# --- yanıtın dolaşılması ----------------------------------------------------------------------------------------------------
# Değeri kod, bağlantı ya da kullanıcının kendi yazdığı olan alanlar
ATLA = frozenset("t id f sf cmd cmds sym code c cc ccy url u mod action kind tone type scale look color csv al w heat group sort xf lang as_of status fn a p q kb b m do body key itext form value vals renk rk isler ekran serit "
                 "sw csvname wait topics alias ex default isin src_id theme density home pazar borsalar cik ver v0 ts d days topic rowid mode ids own freq adj".split())
# Kaynaktan gelen adlar ve başlıklar: tamamı sözlükteyse çevrilir, kalıp aranmaz
AD = frozenset("name who title baslik ad_ sirket subject sum text_ mail".split())
_KIMLIK = re.compile(r"(?!ABD$)(?:[a-z0-9_.:/#+-]*|[A-Z0-9_.:/#^=+-]*)")          # ABD koda benzer ama ülke adıdır


class _Gez:
    def __init__(self, d: Dil):
        self.d, self.m = d, d.metin

    def deger(self, v: Any, k: str = "") -> Any:
        """k: alanın adı. Metin olduğu bilinmeyen alanda koda benzeyen değer (küçük harfli tek sözcük) olduğu gibi kalır."""
        if isinstance(v, (Ham, HamSoz)):
            return v
        if isinstance(v, str):
            return v if not v or k in ATLA or _KIMLIK.fullmatch(v) else self.m(v)
        if isinstance(v, dict):
            t = v.get("t")
            if isinstance(t, str):
                f = getattr(self, "b_" + t, None)
                if f:
                    return f(v)
            kod = v.get("sym") if isinstance(v.get("sym"), str) else ""
            if ":" in kod:                                   # sembolün kendi kodu sözcük değildir: ADI (Analog Devices), NET, MAR, SPOT
                kod = kod.split(":", 1)[1]
                return {a: b if isinstance(b, str) and b and (b == kod or b == kod.split(".")[0]) else self._alan(a, b) for a, b in v.items()}
            return {a: self._alan(a, b) for a, b in v.items()}
        if isinstance(v, (list, tuple)):
            if getattr(v, "src", ""):
                return self.parca(v)
            v = self.aylar(v)
            return [self.deger(x, k) if isinstance(x, (str, dict, list, tuple)) else x for x in v]
        return v

    def aylar(self, v: Any) -> Any:
        """Ay ya da gün adlarının sırası: grafiğin ekseni, tablonun sütunları. Tek başına "Ara" ile "Pazar" başka sözcük de olabilir, yan yana üçü olamaz."""
        if len(v) < 3:
            return v
        if all(isinstance(x, str) for x in v):
            return [Ham(self.d.bicim.cevir(x)) if x in _AYGUN else x for x in v] if sum(x in _AYGUN for x in v) > 2 else v
        if all(isinstance(x, dict) for x in v):
            for k in ("label", "l", "n", "k"):
                if sum(x.get(k) in _AYGUN for x in v if isinstance(x.get(k), str)) > 2:
                    v = [dict(x, **{k: Ham(self.d.bicim.cevir(x[k]))}) if isinstance(x.get(k), str) and x[k] in _AYGUN else x for x in v]
        return v

    def parca(self, v: Any) -> list:
        """ui.Parca: cümle bütün olarak çevrilir, içindeki komutlar eski bağlantılarıyla yeni yerlerine konur."""
        to, src = self.m(v.src), _KOMUT.findall(v.src)
        bag = [x for x in v if isinstance(x, dict)]
        if to == v.src or len(bag) != len(src):
            return [self.deger(x, "v") for x in v]
        out: List[Any] = []
        for i, x in enumerate(_KOMUT.split(to)):
            if i % 2:
                j = src.index(x) if x in src else min(i // 2, len(bag) - 1)
                out.append(bag[j] if x in src else dict(bag[j], l=x))
            elif x:
                out.append(x)
        return out

    METIN = frozenset("label k n s l g title sub note tip top hint submit msg warn tag desc empty ne neden yap etki kural veri ad say cl wl grp unit".split())

    def _alan(self, a: str, b: Any) -> Any:
        if isinstance(b, (Ham, HamSoz)):
            return b
        if isinstance(b, str):
            if a in ("d", "p", "f", "c") and " " in b:       # gün, biçim ve renk kodunda boşluk olmaz: özel ekranın açıklaması
                return self.m(b)
            if not b or a in ATLA:
                return b
            return self.m(b) if a in self.METIN or not _KIMLIK.fullmatch(b) else b
        if a in ("ev", "olay") and isinstance(b, dict) and isinstance(b.get("v"), (list, tuple)):          # grafiğin olay işaretleri: "Bölünme: 1 pay 2 pay oldu" (bt/fn/_olay.py)
            return dict(b, v=[dict(x, t=self.m(x["t"])) if isinstance(x.get("t"), str) and not isinstance(x["t"], Ham) else x for x in b["v"]])
        if a in ("options", "ops", "refs"):                  # değer, ad: grafikteki "ortalama" çizgisi de böyledir
            return self.secenek(b)
        if a == "t" and isinstance(b, (list, tuple)):         # dağılım noktasının ipucu satırları: [ad, değer]
            return self.deger(b, "v")
        if a in ("key", "s_", "body", "serit") or not isinstance(b, (dict, list, tuple)):
            return b
        return self.deger(b, a)

    def secenek(self, v: Any) -> Any:
        """[(değer, ad)] listesi: yalnız ad çevrilir."""
        if isinstance(v, dict):
            return {a: self.secenek(b) for a, b in v.items()}
        return [[x[0], self.m(x[1]) if isinstance(x[1], str) and not isinstance(x[1], Ham) else x[1], *x[2:]] if isinstance(x, (list, tuple)) and len(x) > 1 else x for x in v]

    # -- bloklar --
    def hucre(self, v: Any, ad: bool) -> Any:
        m = self.d.ad if ad else self.m
        if isinstance(v, (Ham, HamSoz)):
            return v
        if isinstance(v, str):
            return m(v) if v else v
        if isinstance(v, dict):
            return {a: (m(b) if a in ("v", "t") else self.m(b) if a == "n" else b) if isinstance(b, str) and b and not isinstance(b, Ham) else b for a, b in v.items()}
        return v

    def _sozlu(self, b: dict) -> dict:
        """Değeri okunacak söz olan bloklar: küçük harfli tek sözcük ("nakit", "karne") kod sayılmaz."""
        out = {a: self._alan(a, x) for a, x in b.items()}
        soz = lambda v: self.d.sade.get(v, v) if type(v) is str and v.islower() else v
        if isinstance(out.get("cols"), list):                  # ısı haritasının kısa sütun adları: "zirve"
            out["cols"] = [dict(x, v=soz(x.get("v"))) if isinstance(x, dict) and "v" in x else x for x in out["cols"]]
        if isinstance(out.get("items"), list):
            out["items"] = [dict(x, v=soz(x.get("v"))) if isinstance(x, dict) and "v" in x else [x[0], soz(x[1]), *x[2:]] if isinstance(x, list) and len(x) > 1 else x for x in out["items"]]
        return out

    b_kv = b_defs = b_heat = _sozlu

    def b_line(self, b: dict) -> dict:
        out = {a: self._alan(a, x) for a, x in b.items()}
        if isinstance(b.get("marks"), (list, tuple)):          # dikey çizginin yazısı: [gün, yazı, renk]
            out["marks"] = [[x[0], self.m(x[1]), *x[2:]] if isinstance(x, (list, tuple)) and len(x) > 1 and isinstance(x[1], str) and not isinstance(x[1], Ham) else x for x in b["marks"]]
        return out

    def b_table(self, b: dict) -> dict:
        out = {a: self._alan(a, x) if a not in ("rows", "foot", "cmd", "id") else x for a, x in b.items()}
        ay = {c["id"] for c in b["cols"] if sum(r.get(c["id"]) in _AYGUN for r in b["rows"] if isinstance(r.get(c["id"]), str)) > 2}
        if not b.get("id") and b.get("title"):
            out["ref"] = b["title"]                          # sütun seçimi gibi saklanan şeyler dilden bağımsız adla tutulur
        for c, k in zip(b["cols"], out["cols"]):
            if c.get("label") in ("Ad", "Sektör"):           # dar ekranda hangi sütunun gizleneceğine başlığın aslıyla bakılır (web/js/ui/blocks.js)
                k["tl"] = c["label"]
        ad = {c["id"]: c["id"] in AD or c.get("raw", False) for c in b["cols"] if c.get("f", "str") in ("str", "sym")}
        kod = {c["id"] for c in b["cols"] if c.get("f") == "sym"}
        rows = []
        for r in b["rows"]:
            q = dict(r)
            for k, v in r.items():
                if isinstance(v, (Ham, HamSoz)):
                    continue
                if isinstance(v, str):
                    if k in ay:
                        q[k] = self.d.bicim.cevir(v) if v in _AYGUN else self.m(v)
                    elif k in ad and v and k not in kod:
                        q[k] = self.d.ad(v) if ad[k] else self.m(v)
                    elif k == b.get("group") and v:
                        q[k] = self.m(v)
                elif isinstance(v, dict):
                    if k not in kod:
                        q[k] = self.hucre(v, ad.get(k, False))
                    else:                                    # kod çevrilmez; kodun yerine yazılan sözcük ("Mevduat", "TÜFE") çevrilir
                        x = v.get("v")
                        q[k] = dict(v, **({"v": self.d.ad(x)} if isinstance(x, str) and x and not isinstance(x, Ham) and not _KIMLIK.fullmatch(x) else {}), **({"n": self.m(v["n"])} if v.get("n") else {}))
                elif k == "_act" and v:
                    q[k] = [dict(x, **{a: self.m(x[a]) for a in ("label", "ask") if x.get(a)}) for x in v]
            rows.append(q)
        out["rows"] = rows
        if b.get("foot"):
            out["foot"] = {k: self.hucre(v, False) for k, v in b["foot"].items()}
        return out

    def b_items(self, b: dict) -> dict:
        out = {a: self._alan(a, x) for a, x in b.items() if a != "items"}
        out["items"] = [dict(x, **{a: self.d.ad(x[a]) if a in ("title", "text", "src") and not b.get("own") else self.m(x[a]) for a in ("title", "text", "src", "tag", "n") if isinstance(x.get(a), str) and x[a]}) for x in b["items"]]
        return out

    def b_text(self, b: dict) -> dict:
        return {a: x if a == "body" and b.get("lang") else self._alan("note" if a == "body" else a, x) for a, x in b.items()}

    def b_form(self, b: dict) -> dict:
        return {a: x if a in ("action", "id") else [dict(self.deger(f), id=f["id"], **({"value": f["value"]} if "value" in f else {})) for f in x] if a == "fields" else self._alan(a, x) for a, x in b.items()}


_dil: Dict[str, Dil] = {}
_kilit = threading.Lock()


def yukle(kod: str) -> Optional[Dil]:
    if kod == KAYNAK or kod not in BICIM:
        return None
    d = _dil.get(kod)
    if d is None:
        with _kilit:
            d = _dil.get(kod)
            if d is None:
                a, b = _ek_sozluk(VARSAYILAN)
                en = dict(_json(VARSAYILAN), **b) if kod != VARSAYILAN else b
                a2, b2 = _ek_sozluk(kod) if kod != VARSAYILAN else ({}, {})
                d = _dil[kod] = Dil(kod, dict(_json(KAYNAK), **a, **a2), dict(en, **_json(kod), **b2))
    return d


def secili() -> str:
    """Kullanıcının dili."""
    from ..core import settings
    k = settings.get("lang")
    return k if k in BICIM else VARSAYILAN


def t(s: str, kod: str = "") -> str:
    """Tek metni seçili dile çevirir; ekran dışında yazılan yerler (açılış penceresi, sayfa kabuğu) kullanır."""
    d = yukle(kod or secili())
    return d.metin(s) if d else s


_komut: Dict[str, Any] = {}


def komutlar(kod: str = "") -> Any:
    """Seçili (ya da verilen) dilin komut sözlüğü (bt/dil/komut.py); Türkçede None."""
    k = kod or secili()
    d = yukle(k)
    if d is None:
        return None
    if k not in _komut or _komut[k][0] is not d:
        from ..model import borsa, inst, ulke
        from ..sources import findb
        from . import komut as K
        us = ulke.hepsi().values()
        ad = [b.country for b in borsa.every()] + [u.ad for u in us] + [b.region for b in borsa.every()] + [u.bolge for u in us] + [*inst.SECTORS.values(), *inst.GROUPS.values(), *findb.SECTOR.values(), *findb.INDUSTRY.values()]
        _komut[k] = (d, K.Komut(d, list(dict.fromkeys(ad)), {**findb.SECTOR, **findb.INDUSTRY}))
    return _komut[k][1]


def olcut(q: str) -> str:
    """Programın tarama ölçütü, seçili dilde gösterilecek yazımıyla: fk<0,7*sek(fk) → pe<0.7*sector_median(pe)"""
    k = komutlar()
    return Olcut(k, BICIM[k.kod]["ondalik"] == ".").goster(q) if k and q else q


def oku(q: str) -> str:
    """Seçili dilde yazılmış ölçüt → programın yazımı"""
    k = komutlar()
    return Olcut(k, BICIM[k.kod]["ondalik"] == ".").oku(q) if k and q else q


def sayilar(q: str) -> str:
    """Yazılan sayılar programın yazımıyla: noktalı ondalık kullanan dillerde 1,000,000 → 1000000, 7.125 → 7.1250"""
    k = secili()
    return Olcut(None, True).sayilar(q) if q and k != KAYNAK and BICIM[k]["ondalik"] == "." else q


def kural(s: str) -> str:
    """Kural dilinin gösterimi: kapanis > sma(200) → close > sma(200)"""
    return kod_kural(s) if s and secili() != KAYNAK else s


_KODU = re.compile(r"[\w\s\"“”'.,<>=&|!()+*/\-\[\]]*[<>=(][\w\s\"“”'.,<>=&|!()+*/\-\[\]]*")


def _kod_metni(s: str) -> str:
    """Yazı baştan sona bir tarama ölçütü ya da kural ise seçili dildeki yazımı"""
    from ..core.errors import UserError
    from ..model import evren, screen, strat
    try:
        if screen.parse(evren.ayir(s).q)[0]:
            return olcut(s)
    except UserError:
        pass
    try:
        return kural(s) if strat.parse(s) else ""
    except UserError:
        return ""


def alan(ad: str) -> str:
    """Tarama alanının seçili dilde gösterilen kodu: fk → pe"""
    if secili() == KAYNAK:
        return ad
    from ..model import screen
    return screen.ING.get(ad, ad)


class Ham(str):
    """Kullanıcının kendi yazdığı ad: sözlükte bulunsa da çevrilmez."""


class HamSoz(dict):
    """Olduğu gibi giden sözlük: ayarlar, düzenler."""


def html(s: str, kod: str) -> str:
    """Sayfa kabuğundaki yazılar"""
    d = yukle(kod)
    if not d:
        return s
    from .topla import HTML
    kac = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    return HTML.sub(lambda m: m[0].replace(m[1] or m[2], kac(d.metin(m[1] or m[2]))), s)


_js: Dict[str, Tuple[float, bytes]] = {}


def js() -> bytes:
    """/dil.js: tarayıcı kodunun yazıları ve biçim tablosu. Kaynak dilde sözlük boştur."""
    k = secili()
    ds = [[x, BICIM[x]["ad"]] for x in diller()]
    d = yukle(k)
    m: Dict[str, str] = {}
    ad: Dict[str, str] = {}
    if d:
        from . import topla
        ad = {a: x for a, x in komutlar().ad.items() if a != x}          # komutta geçen adlar: ALMANYA → GERMANY
        web = topla.KOK / "web"
        son = max(p.stat().st_mtime for p in (web / "js").rglob("*.js"))
        if _js.get(k, (0, b""))[0] == son:
            return _js[k][1]
        for _, _, x, _ in topla.js_metinleri():
            q = x.strip()
            i = topla.kimlik(q)
            y = d.ceviri.get(i + "@JS") or d.ceviri.get(i)          # @JS: aynı sözcüğün tarayıcı kodundaki anlamı (Aç: Open)
            if y is not None:
                y = olcut(q) if y == q and "&" in q and kodlu(q) else _ac(y) if not _YER.search(x) else y
                m[x] = x[:len(x) - len(x.lstrip())] + y + x[len(x.rstrip()):] if q != x else y
    v = ("globalThis.BT_DIL=" + json.dumps({"kod": k, "b": BICIM[k] if d else None, "diller": ds, "m": m, "k": ad}, ensure_ascii=False, separators=(",", ":")) + ";").encode("utf-8")
    if d:
        _js[k] = (son, v)
    return v


def out(v: Any, kod: str = "") -> Any:
    """Sunucudan çıkan yanıt seçili dilde."""
    d = yukle(kod or secili())
    if d and isinstance(v, dict) and isinstance(v.get("fn"), str):
        d = d.ekran(v["fn"])
    return _Gez(d).deger(v) if d else v

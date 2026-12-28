"""Yıllık raporda ne değişti: art arda iki raporun riskler bölümü ve yönetim değerlendirmesi cümle cümle karşılaştırılır.

Belge SEC'ten bir kez iner; ayıklanan bölümler ve karşılaştırma saklanır (yayımlanan rapor değişmez). Cümle önce olduğu gibi aranır, bulunamazsa içindeki
seyrek sözcük ve sözcük çiftlerinin ne kadarının geçen yılın tek bir cümlesinde bulunduğuna bakılır: yarısından azı varsa cümle yenidir.
"""
from __future__ import annotations

import difflib
import functools
import math
import re
from collections import Counter, defaultdict
from html.parser import HTMLParser
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Set, Tuple

from ..core import cache, paths
from ..sources import sec
from . import edgar

RISK, MDA = "risk", "mda"

# --- belge → bloklar ------------------------------------------------------------------------------------------------------------
_BLOK = frozenset(("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "dl", "dt", "dd", "center", "blockquote", "section", "article", "header", "footer", "address", "pre"))
_BOS = frozenset(("br", "img", "hr", "input", "meta", "link", "col", "area", "base", "wbr"))
_GIZLI = frozenset(("script", "style", "head", "title", "ix:header"))
_KALIN = re.compile(r"font-weight:\s*(?:bold|[6-9]00)", re.I)
_INCE = re.compile(r"font-weight:\s*(?:normal|[1-5]00)", re.I)
_EGIK = re.compile(r"font-style:\s*(?:italic|oblique)", re.I)
_DUZ = re.compile(r"font-style:\s*normal", re.I)
_ALTI = re.compile(r"text-decoration[^;]*underline", re.I)
_YOK = re.compile(r"display:\s*none", re.I)
_SIFIR = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")


class Blok(NamedTuple):
    s: str
    bas: bool                 # baştan sona kalın, eğik ya da altı çizili: başlık adayı
    tab: bool                 # tablo satırı
    on: str                   # paragrafın başındaki vurgulu parça: "Risk başlığı. Metin…"


class _Oku(HTMLParser):
    """Paragrafları, tablo satırlarını, içindekiler bağlantılarını ve vardıkları yerleri çıkarır."""

    def __init__(self, hedef: Set[str]):
        super().__init__(convert_charrefs=True)
        self.hedef = hedef
        self.b: List[Blok] = []
        self.yer: Dict[str, int] = {}
        self.bag: List[Tuple[int, str]] = []
        self._ust: List[Tuple[str, int, int, int, bool]] = []
        self._k = self._e = self._u = self._gizli = self._tablo = 0
        self._cur: List[str] = []
        self._on: List[str] = []
        self._duz = False                 # vurgusuz harf geçti

    def _kes(self) -> None:
        t = _SIFIR.sub("", "".join(self._cur))
        if t.strip():
            s = "\t".join(x for x in ("\n".join(y for y in (" ".join(z.split()) for z in q.split("\r")) if y) for q in t.split("\t")) if x) if self._tablo else " ".join(t.split())
            if s:
                self.b.append(Blok(s, not self._duz, bool(self._tablo), " ".join(_SIFIR.sub("", "".join(self._on)).split()) if self._duz else ""))
        self._cur, self._on, self._duz = [], [], False

    def handle_starttag(self, t, attrs):
        if t in _BOS:
            if t == "br":
                self._cur.append(" ")
            elif t == "hr" and not self._tablo:
                self._kes()
            return
        d = dict(attrs)
        st = d.get("style") or ""
        g = t in _GIZLI or bool(st) and bool(_YOK.search(st))
        if self._gizli or g:
            self._ust.append((t, 0, 0, 0, g))
            self._gizli += g
            return
        k = 1 if t in ("b", "strong", "h1", "h2", "h3", "h4", "h5", "h6") or st and _KALIN.search(st) else -self._k if st and self._k and _INCE.search(st) else 0
        e = 1 if t in ("i", "em") or st and _EGIK.search(st) else -self._e if st and self._e and _DUZ.search(st) else 0
        u = 1 if t == "u" or st and _ALTI.search(st) else 0
        self._k, self._e, self._u = self._k + k, self._e + e, self._u + u
        self._ust.append((t, k, e, u, False))
        if t == "table":
            if not self._tablo:
                self._kes()
            self._tablo += 1
        elif t == "tr":
            self._kes()
        elif t in ("td", "th"):
            self._cur.append("\t")
        elif t in _BLOK:
            if self._tablo:
                self._cur.append("\r")
            else:
                self._kes()
        for n in (d.get("id"), d.get("name") if t == "a" else None):
            if n and n in self.hedef:
                self.yer.setdefault(n, len(self.b))
        if t == "a" and (d.get("href") or "").startswith("#"):
            self.bag.append((len(self.b), d["href"][1:]))

    def handle_startendtag(self, t, attrs):
        self.handle_starttag(t, attrs)
        if t not in _BOS:
            self.handle_endtag(t)

    def handle_endtag(self, t):
        if t in _BOS or not any(x[0] == t for x in self._ust[-80:]):
            return
        while self._ust:
            x = self._ust.pop()
            self._k, self._e, self._u, self._gizli = self._k - x[1], self._e - x[2], self._u - x[3], self._gizli - x[4]
            if x[0] == t:
                break
        if self._gizli:
            return
        if t == "table":
            self._kes()
            self._tablo = max(0, self._tablo - 1)
        elif t == "tr" or t in _BLOK and not self._tablo:
            self._kes()
        elif t in _BLOK:
            self._cur.append("\r")

    def handle_data(self, d):
        if self._gizli:
            return
        self._cur.append(d.replace("\r", " ").replace("\t", " ") if "\r" in d or "\t" in d else d)
        if not self._duz and d.strip():
            if self._k > 0 or self._e > 0 or self._u > 0:
                self._on.append(d)
            else:
                self._duz = True


class Belge(NamedTuple):
    b: List[Blok]
    yer: Dict[str, int]                    # bağlantının vardığı yer → oradan sonraki ilk blok
    bag: List[Tuple[int, str]]             # (bağlantının durduğu blok, vardığı yer)


def ayikla(ham: bytes) -> Belge:
    x = ham.decode("utf-8", "replace")
    p = _Oku(set(re.findall(r"href=[\"']#([^\"']+)", x)))
    p.feed(x)
    p.close()
    p._kes()
    return Belge(p.b, p.yer, p.bag)


# --- bölümler -------------------------------------------------------------------------------------------------------------------
_PART = r"^(?:part\s+[iv]+\b\W*)?"
_MDA_AD = r"management.{0,3}s\s+(?:discussion\s+(?:and|&)\s+analysis|financial\s+(?:discussion|review))|operating\s+(?:and|&)\s+financial\s+review"
_BAS = {RISK: re.compile(r"\brisk\s+factors\b", re.I), MDA: re.compile(_MDA_AD, re.I)}
_BITER = {
    RISK: re.compile(r"unresolved\s+staff|cyber\s*security|^\W*(?:item\s*2\W*)?(?:description\s+of\s+)?propert(?:y|ies)\b|legal\s+proceedings|mine\s+safety|executive\s+officers|market\s+for\s|management.{0,3}s\s+(?:discussion|report|financial)|quantitative\s+and\s+qualitative|"
                     r"selected\s+financial|controls\s+and\s+procedures|information\s+(?:on|about)\s+(?!our\s+risk)|financial\s+statements|forward.looking|exhibits|history\s+and\s+development|other\s+key\s+information", re.I),
    MDA: re.compile(r"quantitative\s+and\s+qualitative|financial\s+statements\s+and\s+suppl|report\s+of\s+(?:the\s+)?independent|management.{0,3}s\s+(?:annual\s+)?(?:report|responsib)|consolidated\s+(?:statements?\s+of|balance\s+sheets?$|financial\s+statements)|controls\s+and\s+procedures|"
                    r"risk\s+factors|cyber\s*security|unresolved\s+staff|directors,?\s+(?:senior|executive)|legal\s+proceedings|audited\s+financial|audit.{0,10}\s+reports", re.I)}
# (10-K, 20-F) maddeleri: bölümün kendisi ve ondan sonra gelenler
_MADDE = {RISK: (re.compile(_PART + r"item\s*1\s*a\b", re.I), re.compile(_PART + r"(?:item\s*)?3\W{0,3}d\b", re.I)), MDA: (re.compile(_PART + r"item\s*7\b(?!\s*a\b)", re.I), re.compile(_PART + r"item\s*5\b", re.I))}
_SONRA = {RISK: (re.compile(_PART + r"items?\s*(?:1\s*[bc]|2|3)\b", re.I), re.compile(_PART + r"item\s*4\b", re.I)), MDA: (re.compile(_PART + r"items?\s*(?:7\s*a|8|9)\b", re.I), re.compile(_PART + r"item\s*6\b", re.I))}
_SAYFA = re.compile(r"^\W*(?:(?:pages?\s*)?(?:[A-Z]{1,2}-)?\d{1,3}(?:\s*[-–,]\s*\d{1,3})*\W+)(?=\D)|[\s.…·]*\t?\W*(?:pages?\s*)?(?:[A-Z]{1,2}-)?\d{1,3}(?:\s*[-–,]\s*(?:[A-Z]{1,2}-)?\d{1,3})*\s*$", re.I)
_DEVAM = re.compile(r"\(cont(?:inued|['’]d)\.?\)\W*$", re.I)
_DONUS = re.compile(r"table\s+of\s+contents|^\W*index\W*$|^\W*(?:back|return)\s+to", re.I)
AZ = 250                     # bundan az sözcük: bölüm yerinde değil, yalnız başka yere gönderme ya da "gerekmiyor"


def _soz(s: str) -> int:
    return len(s.split())


def _ad(s: str) -> str:
    """İçindekiler satırının adı: "Item 1A. Risk Factors 14" → "Item 1A. Risk Factors" """
    t = " ".join(s.split())
    q = _SAYFA.sub("", t)
    return q if re.search(r"[^\W\d]{3}", q) else t


_SAYFABASI = re.compile(r"form\s+(?:10-k|20-f)|table\s+of\s+contents|annual\s+report", re.I)


def _kalip(s: str) -> str:
    return re.sub(r"[\W\d_]+", " ", s.lower()).strip()


def _sayfalik(x: Belge) -> Set[str]:
    """Her sayfada yinelenen satırlar: şirketin adı, "Table of Contents", bölümün adı"""
    n = Counter(_kalip(b.s) for b in x.b if _soz(b.s) <= 16)
    return {k for k, v in n.items() if v >= 6 or v >= 3 and _SAYFABASI.search(k.replace(" k", "-k").replace("form k", "form 10-k"))}


def _icindekiler(x: Belge, at: Set[str]) -> List[List[Tuple[int, str, int]]]:
    """Bağlantılı kısa satırların öbekleri: [(blok, ad, vardığı blok ya da -1)]. Uzun belgede birden çok içindekiler olabilir (JPMorgan'da iki). at: her sayfada yinelenen satırlar."""
    bos = lambda i: _soz(x.b[i].s) > 40 or _kalip(x.b[i].s) in at and (_DEVAM.search(x.b[i].s) or not any(r.match(x.b[i].s) for r in _BAS.values()))
    git: Dict[int, int] = {}
    for i, h in x.bag:
        if h in x.yer and i < len(x.b) and not _DONUS.search(x.b[i].s) and not bos(i):
            git.setdefault(i, x.yer[h])
    out: List[List[int]] = []
    for i in sorted(git):
        if out and i - out[-1][-1] <= 14:
            out[-1].append(i)
        else:
            out.append([i])
    return [[(i, _ad(x.b[i].s), git.get(i, -1)) for i in range(q[0], q[-1] + 1) if not bos(i)] for q in out if len({git[i] for i in q}) >= 4]


_ONEK = re.compile(r"^\W*(?:part\s+[iv]+\b\W*)?(?:items?\s*\d+\W{0,3}[a-d]?\b\W*)?(?:\d?\W?[a-d]\b\W+)?", re.I)


def _listeden(x: Belge, t: List[Tuple[int, str, int]], ne: str, at: Set[str]) -> List[Tuple[int, int]]:
    """İçindekiler bağlantılarına göre bölümün başı ve sonu. Bağlantısı olmayan ad (öbek başlığı) kendinden sonraki ilk bağlantıya gider."""
    out = []
    for k, (_, ad, z) in enumerate(t):
        if not _BAS[ne].match(_ONEK.sub("", ad)):
            continue
        a = z if z >= 0 else next((q[2] for q in t[k + 1:k + 4] if q[2] >= 0), -1)
        var = lambda j: t[j][2] if t[j][2] >= 0 else next((w[2] for w in t[j + 1:j + 4] if w[2] >= 0), -1)
        # riskler: adında "risk" geçmeyen ilk satır; yönetim değerlendirmesinin alt başlıkları içindekilerde de yazar, bu yüzden bilinen bir başlık ya da bağlantısız yeni bir öbek adı aranır
        son = next((var(j) for j in range(k + 1, len(t)) if t[j][2] > a and "risk" not in t[j][1].lower()), -1) if ne == RISK else next((var(j) for j in range(k + 1, len(t)) if _BITER[ne].search(t[j][1]) and not _BAS[ne].search(t[j][1]) or z < 0 and j > k + 1 and t[j][2] < 0 and _soz(t[j][1]) <= 8 and t[j][1][:1].isupper()), -1)
        if a >= 0:
            out.append((a, son if son > a else _bitis(x, a, ne, 0, at)))
    return [q for q in out if q[1] > q[0]]


def _baslik(b: Blok, r: "re.Pattern[str]") -> bool:
    return _soz(b.s) <= 22 and bool(r.search(b.s))


def _bitis(x: Belge, a: int, ne: str, f: int, at: Set[str]) -> int:
    """a'dan sonra gelen ilk "Item 1B" ya da sonraki bölümün başlığı; yoksa -1. Her sayfaya "Risk factors (continued)" yazan belgede bölüm, bu yazının son geçtiği sayfayla biter."""
    dev = [i for i in range(a, len(x.b)) if _DEVAM.search(x.b[i].s) and _BAS[ne].match(x.b[i].s)]
    if dev:
        return next((i for i in range(dev[-1] + 1, len(x.b)) if _kalip(x.b[i].s) in at), -1)
    for i in range(a + 1, len(x.b)):
        b = x.b[i]
        if _baslik(b, _SONRA[ne][f]) or b.bas and not b.tab and _soz(b.s) <= 14 and _BITER[ne].match(b.s) and not _BAS[ne].search(b.s):
            return i
    return -1


def bolum(x: Belge, ne: str, tur: str = "10-K") -> Optional[Tuple[int, int]]:
    """Bölümün ilk ve son bloğu; belgede yoksa None. Önce içindekiler bağlantıları, sonra madde başlıkları, sonra bölümün adı."""
    f = int(tur.startswith("20-F"))
    at = _sayfalik(x)
    ts = _icindekiler(x, at)
    ic = {i for t in ts for i, _, _ in t}
    say = [0]
    for b in x.b:
        n = _soz(b.s)
        say.append(say[-1] + (n if not b.tab or n > 12 else 0))
    boy = lambda q: say[q[1]] - say[q[0]]
    cok = say[-1] * (0.75 if ne == RISK else 0.45)
    a1 = [_listeden(x, t, ne, at) for t in ts]
    a2 = [(i, _bitis(x, i, ne, f, at)) for i, b in enumerate(x.b) if i not in ic and _baslik(b, _MADDE[ne][f]) and not re.search(r"\d\s*$", b.s.replace("\t", " ") if b.tab else "")]
    a3 = [(i, _bitis(x, i, ne, f, at)) for i, b in enumerate(x.b) if i not in ic and _soz(b.s) <= 14 and _BAS[ne].match(re.sub(r"^\W+", "", b.s))]
    en: Optional[Tuple[int, int]] = None
    for ad in (*a1, a2, a3):          # içindekiler belgedeki sırasıyla: sondaki madde dizini (Intel) bölümü parça parça gösterir
        son: Dict[int, int] = {}                          # aynı baştan birkaç son çıktıysa dolu olan en yakını
        for a, z in ad:
            if z > a and boy((a, z)) <= cok and (a not in son or AZ <= boy((a, z)) < boy((a, son[a])) or boy((a, son[a])) < AZ < boy((a, z))):
                son[a] = z
        q = max(son.items(), key=boy, default=None)
        if q and boy(q) >= AZ:
            return q
        if q and (en is None or boy(q) > boy(en)):
            en = q
    return en


# --- bölüm → paragraflar --------------------------------------------------------------------------------------------------------
_NUMARA = re.compile(r"^\W*(?:page\s*)?(?:[A-Z]{1,2}-)?\d{1,3}(?:\s*\W?\s*of\s+\d+)?\W*$", re.I)
_MADDEIM = re.compile(r"^(?:[•●▪■◦○∙·‣⁃➢§*–—-]|\(?(?:[ivx]{1,4}|[a-z]|\d{1,2})[).])\s*(?=\S|$)")
_IM = "•●▪■◦○∙·‣⁃➢§*–—-"
_BITIK = re.compile(r"[.!?:;][\"'”’)\]]*$")
_ASILI = re.compile(r"(?:,|\b(?:the|a|an|of|and|or|in|to|our|with|for|by|as|on|that|which|its|their|from|at|is|are|be|may|could))$", re.I)
def paragraflar(x: Belge, q: Tuple[int, int], ne: str) -> List[Tuple[str, bool]]:
    """Bölümün (paragraf, başlık mı) listesi. Sayfa başlıkları, sayfa numaraları ve sayı tabloları atılır, sayfa sonunda ikiye bölünen paragraf birleştirilir."""
    at, out = _sayfalik(x), []           # type: Set[str], List[Tuple[str, bool]]
    im = False

    def koy(s: str, bas: bool) -> None:
        nonlocal im
        s = s.strip()
        if s and len(s) <= 2 and s[0] in _IM:
            im = True
            return
        if not s or _NUMARA.match(s) or _kalip(s) in at and _soz(s) <= 16:
            return
        if s[0] in "•●▪■◦○∙‣⁃➢§*" or im:
            s, bas = "• " + s.lstrip(_IM + " "), False
        im = False
        if out and bas == out[-1][1] and s[0] != "•":
            p = out[-1][0]
            if not _BITIK.search(p) and (s[0].islower() or _ASILI.search(p) or re.match(r"[–—-]\s+[a-z]", s)):
                out[-1] = (p + " " + s, bas)
                return
        out.append((s, bas))

    for b in x.b[q[0]:q[1]]:
        n = _soz(b.s)
        if b.tab:
            hs = b.s.split("\t")
            if n > 40 and max(_soz(h) for h in hs) > 25:                                  # sayfa düzeni için kurulmuş tablo: hücrelerin içi düz yazıdır
                for h in hs:
                    for p in h.split("\n"):
                        koy(p, b.bas and _soz(p) <= 60)
                continue
            hs = [h.replace("\n", " ") for h in hs]
            if len(hs) > 1 and _MADDEIM.fullmatch(hs[0] + " ") or len(hs) == 1 and n > 7:
                koy(" ".join(hs), b.bas and n <= 60)
            elif len(hs) == 2 and _soz(hs[1]) > 9 and _soz(hs[0]) <= 12 and not re.search(r"\d", hs[0]):          # solda başlık, sağda açıklaması
                koy(hs[0], True)
                koy(hs[1], False)
            continue
        if n <= 14 and (_MADDE[ne][0].search(b.s) or _BAS[ne].match(re.sub(r"^\W+", "", b.s))):
            continue
        if b.on and not b.bas and 3 <= _soz(b.on) <= 60 and re.search(r"[.:!?—–-]$", b.on) and b.s.startswith(b.on):
            koy(b.on, True)
            koy(b.s[len(b.on):], False)
            continue
        koy(b.s, b.bas and n <= 60 and not b.s.endswith((";", ",")))
    return out


# --- cümleler -------------------------------------------------------------------------------------------------------------------
_KISALTMA = re.compile(r"(?:\b(?:Inc|Corp|Co|Cos|Ltd|LLC|No|Nos|vs|v|Mr|Mrs|Ms|Dr|Jr|Sr|St|etc|approx|Fig|Sec|Art|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec|Messrs|Gov|Gen|Prof|al|cf|ca|N\.A|S\.A|N\.V|e\.g|i\.e|a\.m|p\.m)|\b(?:[A-Za-z]\.)*[A-Z])\.$")
_CUMLE = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+(?=[\"'“‘(\[]*[A-Z0-9])")
_TOKEN = re.compile(r"[a-z0-9]+(?:[.,'’&/-][a-z0-9]+)*|[$€£¥%]")
_ESIT = str.maketrans("’‘“”–—‑\u00a0", "''\"\"--- ")


def cumleler(p: str) -> List[str]:
    out: List[str] = []
    son = 0
    for m in _CUMLE.finditer(p):
        if _KISALTMA.search(p[son:m.start()].rstrip("\"'”’)]")) and not p[m.end():m.end() + 4] in ("The ", "Our ", "If w", "We a"):
            continue
        out.append(p[son:m.end()].strip())
        son = m.end()
    if p[son:].strip():
        out.append(p[son:].strip())
    return out


def tokenlar(s: str) -> List[str]:
    return _TOKEN.findall(s.translate(_ESIT).lower())


# --- karşılaştırma --------------------------------------------------------------------------------------------------------------
AYNI, SAYI, DEGISTI, YENI = 0, 1, 2, 3          # cümlenin durumu: aynen var, yalnız sayıları değişmiş, sözcükleri değişmiş, öteki yılda yok
YARI = 0.5                                      # cümlenin ağırlığının bundan azı tek bir cümlede bulunuyorsa o cümle yenidir


@functools.lru_cache(maxsize=None)
def kume(ad: str) -> FrozenSet[str]:
    """config/rapor_genel.txt içindeki sözcük kümesi: dolgu, zayif, genel"""
    out: Dict[str, List[str]] = defaultdict(list)
    bolum_ = ""
    for x in (paths.CONFIG / "rapor_genel.txt").read_text(encoding="utf-8").splitlines():
        if x.startswith("["):
            bolum_ = x.strip("[]")
        elif not x.startswith("#"):
            out[bolum_] += x.split()
    return frozenset(out[ad])


class Cumle(NamedTuple):
    s: str
    p: int                                      # bulunduğu paragraf
    ad: str                                     # sayıları # ile değiştirilmiş yazımı
    tam: str                                    # yalnız harf büyüklüğü ve noktalaması silinmiş yazımı
    iz: FrozenSet[str]                          # sözcükler ve art arda gelen sözcük çiftleri


def _cumle(s: str, p: int) -> Cumle:
    t = tokenlar(s)
    q = ["#" if any(c.isdigit() for c in w) else w for w in t]
    iz = {w for w in q if w not in kume("dolgu") and w != "#"} | {f"{a} {b}" for a, b in zip(q, q[1:])}
    return Cumle(s, p, " ".join(q), " ".join(t), frozenset(iz))


def ayir(ps: Sequence[Sequence]) -> List[Cumle]:
    """Bölümün cümleleri; ps: [(başlık mı, [cümle…])…]. Üç sözcükten kısa parçalar (tek başına kalmış ad, tarih) sayılmaz."""
    return [c for i, (_, q) in enumerate(ps) for c in (_cumle(x, i) for x in q) if len(c.tam.split()) > 2]


class Es(NamedTuple):
    d: List[int]                                # her cümlenin durumu
    e: List[int]                                # öteki yılda ona en çok benzeyen cümlenin sırası, yoksa -1
    k: List[float]                              # ağırlığının ne kadarı öteki yılda tek bir cümlede bulundu


def esle(xs: List[Cumle], ys: List[Cumle], w: Dict[str, float]) -> Es:
    """xs'in her cümlesi ys'te var mı? w: izlerin ağırlığı; az cümlede geçen iz ağırdır, "business and results of operations" gibi kalıplar hafiftir."""
    tam: Dict[str, int] = {}
    ad: Dict[str, int] = {}
    for j, y in enumerate(ys):
        tam.setdefault(y.tam, j)
        ad.setdefault(y.ad, j)
    dizin: Dict[str, List[int]] = defaultdict(list)
    for j, y in enumerate(ys):
        for f in y.iz:
            dizin[f].append(j)
    out = Es([], [], [])
    for x in xs:
        if x.tam in tam or x.ad in ad:
            out.d.append(AYNI if x.tam in tam else SAYI)
            out.e.append(tam.get(x.tam, ad.get(x.ad, -1)))
            out.k.append(1.0)
            continue
        puan: Dict[int, float] = defaultdict(float)
        for f in x.iz:
            js = dizin.get(f, ())
            if len(js) <= 60:
                for j in js:
                    puan[j] += w[f]
        en, k = -1, 0.0
        top = sum(w[f] for f in x.iz) or 1.0
        for j in sorted(puan, key=lambda j: -puan[j])[:6]:
            v = sum(w[f] for f in x.iz & ys[j].iz) / top
            if v > k:
                en, k = j, v
        out.d.append(DEGISTI if k >= YARI else YENI)
        out.e.append(en)
        out.k.append(k)
    return out


def agirlik(*cs: List[Cumle]) -> Dict[str, float]:
    n = Counter(f for q in cs for c in q for f in c.iz)
    top = sum(len(q) for q in cs)
    return {f: math.log(1 + top / v) for f, v in n.items()}


_PARCA = re.compile(r"(?:\d[\d.,]*\d|\w+|[^\w\s])\s*")


def parcalar(eski: str, yeni: str) -> List[List]:
    """İki yazım arasındaki sözcük farkı: [[0 aynı | 1 eklenen | -1 çıkan, metin]…]. Noktalama ayrı sayılır; iki değişiklik arasında kalan tek sözcük onlara katılır, yoksa cümle okunmaz."""
    a, b = _PARCA.findall(eski), _PARCA.findall(yeni)
    x, y = [w.strip() for w in a], [w.strip() for w in b]
    kisa = min(len(x), len(y))
    bas = next((i for i in range(kisa) if x[i] != y[i]), kisa)
    son = next((i for i in range(kisa - bas) if x[-1 - i] != y[-1 - i]), kisa - bas)
    ops = [("equal", 0, bas, 0, bas)] + [(o, i + bas, j + bas, k + bas, m + bas) for o, i, j, k, m in difflib.SequenceMatcher(None, x[bas:len(x) - son], y[bas:len(y) - son], autojunk=False).get_opcodes()]
    ops.append(("equal", len(x) - son, len(x), len(y) - son, len(y)))
    out: List[List] = []
    cik: List[str] = []
    gir: List[str] = []

    def dok(i: int) -> None:                                         # biriken değişiklik: önce çıkan, sonra eklenen. i: çıkanın başladığı yer
        bosluk = " " if cik and out and i and a[i - 1][-1:].isspace() and not out[-1][1][-1:].isspace() else ""
        out.extend([d, t] for d, t in ((-1, bosluk + "".join(cik)), (1, "".join(gir))) if t)
        cik.clear()
        gir.clear()

    ilk = 0
    for n, (op, i, j, k, m) in enumerate(ops):
        if op == "equal" and (n in (0, len(ops) - 1) or sum(w[0].isalnum() for w in a[i:j]) > 1):
            dok(ilk)
            if m > k:
                out.append([0, "".join(b[k:m])])
            ilk = j
        else:
            cik += a[i:j]
            gir += b[k:m]
    dok(ilk)
    return out


# --- ne eklendi: konular ve sözler ----------------------------------------------------------------------------------------------
# (kod, adı, İngilizce metinde aranan). Cümle, bu sözlerden biri geçiyorsa o konudadır; bir cümle birden çok konuda sayılabilir.
KONU = [(k, ad, re.compile(r)) for k, ad, r in (
    ("yz", "yapay zekâ", r"\bAI\b|\bAI-|(?i:artificial intelligence|machine learning|\bgenerative\b|language models?\b|superintelligence|super intelligence|\bagentic\b)"),
    ("gumruk", "gümrük vergisi ve ticaret engelleri", r"(?i:\btariffs?\b|\btrade (?:war|restriction|dispute|barrier|tension|protection|polic)|import dut|customs dut|protectionis|international trade)"),
    ("ihracat", "ihracat denetimi ve yaptırımlar", r"(?i:export control|export licen|export restrict|export administration|economic sanctions|trade sanctions|sanctions (?:law|program|regime|impos|against)|embargo)"),
    ("savas", "savaş ve jeopolitik gerilim", r"(?i:geopolitic|\bwars?\b|armed conflict|military (?:action|conflict)|hostilities|\bUkraine\b|\bMiddle East\b|\bIsrael\b|\bIran\b)"),
    ("cin", "Çin ve Tayvan", r"\bChina\b|\bChinese\b|\bTaiwan\b|\bHong Kong\b|\bPRC\b"),
    ("siber", "siber saldırı ve veri sızıntısı", r"(?i:cyber|ransomware|malware|phishing|data breach|security (?:breach|incident)|unauthorized access|hack(?:er|ing))"),
    ("veri", "kişisel verilerin korunması", r"(?i:\bprivacy\b|data protection|personal (?:data|information)|\bGDPR\b)"),
    ("rekabet", "tekel ve rekabet davaları", r"(?i:antitrust|anti-competitive|anticompetitive|competition (?:law|authorit|commission)|digital markets act|monopol)"),
    ("dava", "dava ve soruşturma", r"(?i:litigation|lawsuit|class action|investigation|subpoena|legal proceeding)"),
    ("tedarik", "tedarik zinciri ve kıtlık", r"(?i:supply chain|shortages?\b|sole.source|single.source|supply constraint|supply disruption)"),
    ("enflasyon", "enflasyon", r"(?i:inflation)"),
    ("faiz", "faiz oranları", r"(?i:interest rates?\b)"),
    ("kur", "döviz kuru", r"(?i:exchange rates?\b|foreign currenc|currency (?:fluctuation|movement|risk))"),
    ("borc", "borç ve kredi notu", r"(?i:indebtedness|credit ratings?\b|refinanc|\bcovenants?\b|debt (?:obligation|service|financing))"),
    ("vergi", "vergi", r"(?i:\btax(?:es|ation)?\b|pillar two)"),
    ("iklim", "iklim ve çevre", r"(?i:climate|greenhouse|\bcarbon\b|emissions?\b|sustainability|extreme weather|environmental law)"),
    ("calisan", "çalışan bulma, sendika ve grev", r"(?i:key (?:personnel|employees)|(?:attract|retain|hire)\w*[^.]{0,40}(?:personnel|employees|talent)|labor union|\bunions?\b|\bstrikes?\b|work stoppage|collective bargaining)"),
    ("salgin", "salgın", r"(?i:pandemic|covid|public health)"),
    ("enerji", "veri merkezi ve elektrik", r"(?i:data cent(?:er|re)s?\b|electricity|power (?:supply|availab|capacity|grid)|energy (?:cost|price|suppl))"),
    ("kripto", "kripto varlıklar", r"(?i:crypto|bitcoin|blockchain|digital assets?\b|stablecoin)"),
    ("saglik", "ilaç fiyatı ve sağlık sigortası kuralları", r"(?i:medicare|medicaid|drug pric|\bFDA\b|food and drug administration|reimbursement)"),
    ("birlesme", "satın alma ve bölünme", r"(?i:\bacquisitions?\b|\bmergers?\b|divestitures?\b|spin-?offs?\b)"))]
_KONU = {k: (ad, r) for k, ad, r in KONU}
# İlk kez ya da daha çok geçmesi dikkat isteyen kalıplar; raporun tamamında aranır
UYARI = [(k, re.compile(r, re.I)) for k, r in (
    ("going concern", r"\bgoing concern\b"), ("substantial doubt", r"\bsubstantial doubt\b"), ("material weakness", r"\bmaterial weakness(?:es)?\b(?! exists)"),
    ("controls not effective", r"controls? (?:and procedures |over financial reporting )?(?:was|were|are|is) not effective"), ("restatement", r"(?<!amendment and )\brestatements?\b(?! (?:of (?:\w+ ){0,4}(?:certificate|articles|bylaws|agreement|plan)|that required a recovery))"),
    ("investigation", r"\binvestigations?\b"), ("subpoena", r"\bsubpoenas?\b|\bWells notice\b"), ("event of default", r"\bevents? of default\b|\bcovenant (?:breach|violation)"), ("delisting", r"\bdelist(?:ed|ing)?\b"))]
_EK = re.compile(r"(?:izations?|isations?|ations?|ingly|edly|ments?|ness|ities|ity|ies|ied|ing|ers|er|ors|or|ed|ly|es|s|e|y)$")
_SOZCUK = re.compile(r"[A-Za-z0-9]+(?:[.'’&/-][A-Za-z0-9]+)*")
def kok(w: str) -> str:
    """omni-channel ile omnichannel, U.S. ile US, tariffs ile tariff aynı sözcüktür"""
    w = re.sub(r"'s$|[^a-z0-9]", "", w)
    return _EK.sub("", w) if len(w) > 4 else w


def sozler(cs: List[Cumle], d: Sequence[int], oteki: List[Cumle], n: int = 10) -> List[Tuple[str, int]]:
    """Öteki yılın bölümünde hiç geçmeyen sözler ve kaç cümlede geçtikleri: [(söz, cümle)]. En az iki cümlede geçen özel adlar, kısaltmalar ve raporlarda
    seyrek görülen sözcükler; bir ya da iki yanındaki sözcükle birlikte daha çok şey anlatıyorsa öyle yazılır."""
    ks_ = [[kok(w) for w in c.tam.split()] for c in oteki]
    ikili = {q for ks in ks_ for q in zip(ks, ks[1:])}
    zayif, gen = kume("dolgu") | kume("zayif"), kume("genel")
    var = {w for ks in ks_ for w in ks} | {a + b for a, b in ikili}
    say: Counter = Counter()
    yazim: Dict[str, Counter] = defaultdict(Counter)
    puan: Dict[str, float] = {}
    for c, durum in zip(cs, d):
        if durum < DEGISTI:
            continue
        ws = [(m.group().translate(_ESIT), m.start(), m.end()) for m in _SOZCUK.finditer(c.s)]
        ks = [kok(w.lower()) for w, _, _ in ws]
        ozel = [w[:1].isupper() and (i > 0 or not w[1:].islower()) or bool(re.search(r"\d", w)) and not w[0].isdigit() for i, (w, _, _) in enumerate(ws)]
        gor: Set[str] = set()
        baslik = sum(ozel) > 0.6 * len(ws)                       # her sözcüğü büyük harfle yazılmış başlık: büyük harf özel ad göstermez
        for k in (1, 2, 3):
            for i in range(len(ws) - k + 1):
                q = [w.lower() for w, _, _ in ws[i:i + k]]
                if q[0] in zayif or q[-1] in zayif or q[0][0].isdigit() or q[-1].isdigit() or len(q[0]) < 2 or any(c.s[ws[j][2]:ws[j + 1][1]].strip() for j in range(i, i + k - 1)):
                    continue
                yeni = [x not in var for x in ks[i:i + k]]
                ad = all(ozel[i:i + k]) and not baslik
                if not any(yeni) and not (ad and k == 2 and (ks[i], ks[i + 1]) not in ikili and ks[i] + ks[i + 1] not in var) or not ad and not any(y and x not in gen for y, x in zip(yeni, ks[i:i + k])):
                    continue
                g = " ".join(ks[i:i + k])
                if g not in gor:
                    gor.add(g)
                    say[g] += 1
                    yazim[g][" ".join(w for w, _, _ in ws[i:i + k])] += 1
                    puan[g] = (0.5 + sum(yeni) / k) * (1 + 0.3 * (k - 1)) * (1.4 if ad else 1.0)
    out: List[Tuple[str, int]] = []
    kull: List[Set[str]] = []
    for g, v in sorted(say.items(), key=lambda q: -puan[q[0]] * q[1] ** 0.8):
        p = set(g.split())
        if v < 2 or any(p & k for k in kull):
            continue
        out.append((yazim[g].most_common(1)[0][0], v))
        kull.append(p)
        if len(out) == n:
            break
    return out


def konular(cy: List[Cumle], ce: List[Cumle]) -> List[Tuple[str, int, int]]:
    """[(konu, geçen yılki cümle, bu yılki cümle)], en çok artandan en çok azalana"""
    out = [(k, sum(1 for c in ce if r.search(c.s)), sum(1 for c in cy if r.search(c.s))) for k, _, r in KONU]
    return sorted((x for x in out if x[1] or x[2]), key=lambda x: (x[1] - x[2], -x[2]))


# Karşılaştırma ölçüsü: 28 büyük şirketin son iki raporunda yeni cümlelerin payı (%), 27 Aralık 2026'da bu dosyadaki yöntemle hesaplandı
OLCU = {RISK: (0.0, 0.7, 1.0, 1.5, 1.8, 2.1, 2.4, 3.4, 4.0, 4.6, 4.8, 4.9, 5.3, 5.5, 7.4, 10.0, 10.1, 11.0, 11.1, 11.9, 13.3, 14.6, 15.9, 17.2, 19.1, 21.8, 31.5, 45.3),
        MDA: (5.0, 6.1, 6.1, 6.3, 8.3, 10.2, 10.5, 11.3, 11.8, 12.2, 13.2, 14.1, 15.0, 15.9, 17.9, 18.1, 18.2, 18.8, 20.4, 23.0, 24.4, 24.8, 32.7, 36.3, 43.6, 50.5)}


BENZER = 0.25          # başlık bu kadar benziyorsa ve karşılığı da ortadan kalkmışsa yeni bir risk değil, yeniden yazılmış başlıktır


def _baska(y: Sequence[Sequence], cy: List[Cumle], a: Es, e: Sequence[Sequence], ce: List[Cumle], b: Es) -> List[int]:
    """Yeni görünen ama öteki yılda kalkan bir başlığın yeniden yazılmışı olan başlıkların paragraf sırası"""
    return sorted({c.p for c, d, j, k in zip(cy, a.d, a.e, a.k) if d == YENI and y[c.p][0] and k >= BENZER and b.d[j] == YENI and e[ce[j].p][0]})


def karsilastir(y: Sequence[Sequence], e: Sequence[Sequence]) -> dict:
    """Bir bölümün iki yılı. y, e: [(başlık mı, [cümle…])…] bu yıl ve geçen yıl. d: her cümlenin durumu, es: değişen cümlenin geçen yılki karşılığı."""
    cy, ce = ayir(y), ayir(e)
    w = agirlik(cy, ce)
    a, b = esle(cy, ce, w), esle(ce, cy, w)
    soz = lambda ps: sum(_soz(c) for _, q in ps for c in q)
    return {"soz": [soz(e), soz(y)], "cumle": [len(ce), len(cy)], "yeni": a.d.count(YENI), "kalkan": b.d.count(YENI), "degisen": a.d.count(DEGISTI), "sayi": a.d.count(SAYI),
            "dy": a.d, "de": b.d, "es": [[i, a.e[i], round(a.k[i], 3)] for i, d in enumerate(a.d) if d == DEGISTI], "by": _baska(y, cy, a, e, ce, b), "be": _baska(e, ce, b, y, cy, a),
            "konu": [list(x) for x in konular(cy, ce)], "girdi": [list(x) for x in sozler(cy, a.d, ce)], "cikti": [list(x) for x in sozler(ce, b.d, cy, 6)]}


# --- raporlar: SEC'ten al, sakla --------------------------------------------------------------------------------------------------
VER = "4"
TURLER = ("10-K", "10-KT", "20-F")
ONCEKI = {2115436: 34088}          # Exxon Mobil 2026'da yeni bir çatı şirketin altına girdi; önceki raporları eski numarasında duruyor


class Rapor(NamedTuple):
    cik: int
    no: str
    tur: str
    gun: int                       # verildiği gün
    donem: int                     # mali yılın son günü
    belge: str                     # asıl belgenin adı; bilinmiyorsa boş, klasörün listesinden bulunur


def _defter(n: int) -> List[list]:
    """Günde yüz bildirim veren bankanın son bin bildirimi birkaç ayı geçmez: eski raporun numarası mali kalemlerin dosyasında, bilanço toplamının yanında yazar."""
    f = sec.kalemler(n)["facts"]
    out: Dict[str, list] = {}
    for x in ((f.get("us-gaap") or f.get("ifrs-full") or {}).get("Assets") or {}).get("units", {}).values():
        for r in x:
            if r.get("form") in TURLER:
                z = int(r["end"].replace("-", ""))
                q = out.setdefault(r["accn"], [r["accn"], r["form"], int(r["filed"].replace("-", "")), z])
                q[3] = max(q[3], z)
    return sorted(out.values(), key=lambda q: -q[2])


def raporlar(s: edgar.Sirket) -> List[Rapor]:
    """Yıllık raporlar, yeniden eskiye. Düzeltmeler (10-K/A) sayılmaz: çoğu raporun tamamını içermez."""
    sec_ = lambda n, bs: [Rapor(n, b.no, b.tur, b.gun, b.donem, b.belge) for b in bs if b.tur in TURLER and b.belge]
    out = sec_(s.cik, s.hepsi)
    if len(out) < 2 and s.cik in ONCEKI:
        n = ONCEKI[s.cik]
        out += sec_(n, (edgar.Bildirim(*x) for x in cache.get(f"sec:dos:{n}", 90 * 86400, lambda: edgar._oku(n), src="SEC", wait=8)[0]["d"]))
    if len(out) < 2 and len(s.eski) > 3:
        var = {r.no for r in out}
        out += [Rapor(s.cik, no, tur, gun, donem, "") for no, tur, gun, donem in cache.get(f"sec:defter:{s.cik}", 90 * 86400, lambda: _defter(s.cik), src="SEC", wait=8)[0] if no not in var]
    elif len(out) < 2 and s.eski:
        out += sec_(s.cik, edgar.eskiler(s))
    return sorted(out, key=lambda r: (-r.gun, r.no))


def adres(r: Rapor) -> str:
    """Belgenin bağlantısı; adı bilinmiyorsa bildirimin belge listesi"""
    return f"{sec.klasor(r.cik, r.no)}/{r.belge}" if r.belge else edgar.ozet_adres(r.cik, r.no)


def _belge_adi(r: Rapor) -> str:
    """Klasördeki asıl belge: adında kısa ad ve dönem sonu olan (jpm-20241231.htm), yoksa ek olmayan en büyük sayfa"""
    xs = [(x["name"], int(x.get("size") or 0)) for x in sec.al(f"{sec.klasor(r.cik, r.no)}/index.json", "json").json()["directory"]["item"] if x["name"].endswith(".htm")]
    asil = [x for x in xs if re.fullmatch(r"[a-z]+-\d{8}\w*\.htm", x[0])] or [x for x in xs if not re.search(r"ex\w*\d|^R\d+\.htm|index", x[0], re.I)]
    if not asil:
        raise ValueError(f"{r.no}: asıl belge bulunamadı")
    return max(asil, key=lambda x: x[1])[0]


_KUTU = re.compile("[\u25a0-\u25a3\u25fb\u25fc\u2610-\u2612\u2713-\u2718\u00fe\u00a8\uf000-\uf0ff]")          # formlardaki işaret kutuları


def _cevre(s: str, r: "re.Pattern[str]", n: int = 160) -> str:
    """Sözün geçtiği cümle; uzunsa yalnız sözün çevresi"""
    c = " ".join(_KUTU.sub(" ", next((c for c in cumleler(s.replace("\t", " ").replace("\n", " ")) if r.search(c)), "")).split())
    m = r.search(c)
    if not m or len(c) <= 2 * n + 40:
        return c
    i, j = max(0, c.rfind(" ", 0, max(1, m.start() - n)) + 1), c.find(" ", m.end() + n)
    return ("… " if i else "") + c[i:j if j > 0 else len(c)] + (" …" if j > 0 else "")


def coz(ham: bytes, tur: str) -> dict:
    """Belgeden saklanacak her şey: iki bölümün paragrafları, uyarı sözlerinin sayısı ve ilk geçtikleri cümle"""
    x = ayikla(ham)
    out: dict = {"uyari": {}, "kisa": {}}
    risk = (0, 0)
    for ne in (RISK, MDA):
        q = bolum(x, ne, tur)
        ps = paragraflar(x, q, ne) if q else []
        dolu = sum(_soz(s) for s, _ in ps) >= AZ
        out[ne] = [[int(b), cumleler(s)] for s, b in ps] if dolu else []
        if ps and not dolu:                                                  # "bu bölüm Ek 13'tedir": raporun kendi cümlesi gösterilir
            out["kisa"][ne] = " ".join(s for s, _ in ps)[:400]
        if dolu and ne == RISK:
            risk = q or risk
    for k, r in UYARI:
        n = [0, 0]
        ilk = ["", ""]
        for i, b in enumerate(x.b):
            m = r.search(b.s)
            if m:
                j = int(not risk[0] <= i < risk[1])
                n[j] += len(r.findall(b.s))
                if _soz(ilk[j]) < 8:                                         # başlıkta geçiyorsa ilk tam cümle beklenir
                    c = _cevre(b.s, r)
                    ilk[j] = c if _soz(c) >= 8 or not ilk[j] else ilk[j]
        out["uyari"][k] = [n[0], n[1], ilk[1] or ilk[0]]
    return out


def al(r: Rapor, wait: float = 12.0) -> dict:
    """Raporun ayıklanmış hâli. Yayımlanan rapor değişmez: belge bir kez iner."""
    def oku() -> dict:
        ad = r.belge or _belge_adi(r)
        return dict(coz(sec.belge(r.cik, r.no, ad), r.tur), belge=ad)
    return cache.keep(f"sec:rapor:{r.cik}:{r.no}", VER, oku, src="SEC", wait=wait)


def fark(y: Rapor, e: Rapor, ne: str, wait: float = 8.0) -> dict:
    """İki raporun bir bölümü; bölümlerden biri belgede yoksa "d" boştur. Belgeler ilk açılışta arkada iner, ekran hazır olunca yenilenir."""
    def hesap() -> dict:
        a, b = al(y), al(e)
        return {"d": karsilastir(a[ne], b[ne]) if a[ne] and b[ne] else None, "belge": [b["belge"], a["belge"]], "kisa": [b["kisa"].get(ne, ""), a["kisa"].get(ne, "")], "var": [bool(b[ne]), bool(a[ne])],
                "uyari": [[k, *b["uyari"][k][:2], *a["uyari"][k]] for k, _ in UYARI]}
    return cache.keep(f"sec:fark:{y.cik}:{y.no}:{ne}", f"{VER}:{e.no}", hesap, src="SEC", wait=wait)


# --- ekrana hazırlık --------------------------------------------------------------------------------------------------------------
def kartlar(ps: Sequence[Sequence], d: Sequence[int], baska: Sequence[int] = (), rx: Optional["re.Pattern[str]"] = None) -> List[dict]:
    """Yeni (ya da geçen yılki raporda duruyorsa: kalkan) cümleler, altında durdukları başlığa göre: [{h: başlık, hy: 2 başlığın kendisi de yeni, 1 yeniden yazılmış, 0 aynı, p: [[[durum, cümle[, vurgu]]…]…], n: yeni sözcük, c: yeni cümle}].
    rx verilirse yalnız ona uyan cümle taşıyan paragraflar, değişmemişler de içinde."""
    out: List[dict] = []
    bas, k = "", 0
    kart: Optional[dict] = None
    for i, (b, q) in enumerate(ps):
        xs = []
        for s in q:
            sayilir = len(tokenlar(s)) > 2
            xs.append([d[k] if sayilir else AYNI, s])
            k += sayilir
        if b:
            bas, kart = " ".join(q).strip(), None
            if _soz(bas) >= 4 and all(x[0] == YENI for x in xs) and (not rx or rx.search(bas)):
                kart = {"h": bas, "hy": 1 if i in baska else 2, "p": [], "n": _soz(bas), "c": len(xs)}
                out.append(kart)
            continue
        if not (any(rx.search(s) for _, s in xs) if rx else any(x[0] == YENI for x in xs)):
            continue
        if kart is None:
            kart = {"h": bas, "hy": 0, "p": [], "n": 0, "c": 0}
            out.append(kart)
        kart["p"].append([[x[0], x[1], [list(m.span()) for m in rx.finditer(x[1])]] for x in xs] if rx else xs)
        kart["n"] += sum(_soz(s) for v, s in xs if v == YENI)
        kart["c"] += sum(1 for v, _ in xs if v == YENI)
    return out


def degisenler(y: Sequence[Sequence], e: Sequence[Sequence], d: dict, rx: Optional["re.Pattern[str]"] = None, n: int = 60) -> List[dict]:
    """Yeniden yazılan cümleler, en çok değişenden: [{p: [[0 | 1 | -1, metin]…], n: değişen sözcük}]"""
    cy, ce = [c for _, q in y for c in q if len(tokenlar(c)) > 2], [c for _, q in e for c in q if len(tokenlar(c)) > 2]
    out = []
    for i, j, k in d["es"]:
        if rx and not rx.search(cy[i]) and not rx.search(ce[j]) or not 1 / 3 <= _soz(cy[i]) / _soz(ce[j]) <= 3:          # biri ötekinin içinde geçen kısa bir addan ibaret
            continue
        p = parcalar(ce[j], cy[i])
        out.append({"p": p, "n": sum(_soz(s) for v, s in p if v)})
    return sorted(out, key=lambda x: -x["n"])[:n]


def cok(ne: str, pay: float) -> str:
    """Yeni cümlelerin payı (%) örnekteki şirketlere göre: az (alt çeyrek), olagan, cok (üst çeyrek)"""
    q = OLCU[ne]
    return "cok" if pay >= q[len(q) * 3 // 4] else "az" if pay <= q[len(q) // 4] else "olagan"


def var(sym: str) -> bool:
    """Bu ekran şirket için açılır mı? SEC'e bildirim veren her şirkette (ağa gitmez)."""
    return bool(edgar.cik(sym))

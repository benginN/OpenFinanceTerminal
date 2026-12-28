"""Çevrilecek metinleri kaynaktan toplar: python3 -m bt.dil.topla

Ekranlar Türkçe yazılır; bu araç Python ve JS dosyalarındaki insana yazılmış sabitleri ve f-string kalıplarını (“{0} hisse”) bulur, bt/dil/tr.json'u
yeniler. Yeni ya da değişen metnin çevirisi eksik kalırsa tests/test_dil.py söyler.
"""
from __future__ import annotations

import ast
import hashlib
import json
import pathlib
import re
import sys
from typing import Dict, Iterator, List, Optional, Tuple

KOK = pathlib.Path(__file__).resolve().parents[2]
BURA = pathlib.Path(__file__).resolve().parent
KLASOR = ("fn", "model", "jobs", "core", "server", "sources")

# Türkçe harf taşımayan küçük harfli tek sözcükler çoğunlukla koddur; ekrana metin olarak çıkanlar
KUCUK = frozenset("""yok hafta zararda tahmini kesin medyan orta dolara avroya haftada ilgisiz birikim destek hisse puan ortalama rapor ortak nakit sent emtia durgunluk nominal denenmedi durum dolar avro sterlin tahvil kripto opsiyon karma
hazine liste bilinmiyor hepsi biriktirir getiri belirgin belirsiz haber reel evet bozdu tavan taban bedelli kupon vade para itfa virman eklenmedi tamam gerekmez eklenir eklenmez oran alarm kurulu bekliyor not tarihsiz bin hedef hesaplanır repo
kira fonlama faiz rezerv kredi anket gram sabit eksik fazla seri kat sanayi banka sigorta finansal momentum kural zirve volatilite likidite kalite yol kuponsuz kestirim ucuz yerinde bono kol endeks kod piyasa opsiyonlarda bankalar konular karne
alanlar adresler iflas vergi adet tutar fiyat fon ekran kur gereken spota ekside ay gün yıl saat dakika lira kasa getirisi yeni eski ham net brut toplam son ilk alt orta sonra kapalı üstünde""".split())
_HARF = re.compile(r"[^\W\d_]{2,}")
_TR = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
_KOD = re.compile(r"SELECT |INSERT |UPDATE |DELETE |CREATE |ALTER |PRAGMA |https?://|application/|text/|\\[dwsSbD]|\(\?|<[a-z/!]")
# Değeri ekrana çıkmayan çağrılar
_ICSEL = {"compile", "match", "search", "sub", "fullmatch", "findall", "finditer", "split", "rsplit", "startswith", "endswith", "strip", "lstrip", "rstrip", "replace", "partition", "rpartition", "encode", "decode", "getattr", "hasattr", "setattr",
          "info", "debug", "warning", "error", "exception", "critical", "execute", "executemany", "rows", "row1", "val", "one", "col0", "import_module", "getLogger", "fromkeys", "ValueError", "RuntimeError", "TypeError", "KeyError", "OSError", "namedtuple",
          "strftime", "strptime", "fetch", "register", "environ", "translate", "maketrans", "rfind", "Lock", "Thread"}
# Ekrana çıkmayan sözlükler: komut satırının ve dosya okuyucuların tanıdığı yazımlar, kaynak alan adları
_IC_AD = {"_komut.py": "SOZ DOLGU KONU SIFAT _BORSA _EK KIYAS EKO TEKNIK MALI _SORU _SAAT _KIYAS METIN SECENEK _ULKEDE _ING", "ev.py": "_D _ADI HISSE", "saat.py": "IST BORSA SEHIR _INGILIZCE", "makro.py": "SOZCUK BIRIM_IPUCU", "ayar.py": "SOZCUK ALAN", "durum.py": "ALAN", "ekstre.py": "HEAD", "pf.py": "TYP_WORDS",
          "wfin.py": "SRC", "findb.py": "NEED", "findb_etf.py": "NEED", "isy.py": "CARD_COLS", "vikipedi.py": "_AY", "fund.py": "_WORD", "etf.py": "_SAYI _PAZ", "analiz.py": "EKLI", "screen.py": "ALIAS", "settings.py": "CHOICE DEFAULTS",
           "seri.py": "KISALTMA", "gelir.py": "GIRINTI", "kirilim.py": "_XML KALAN SATIS YOGUN EKSEN GENEL _KONS _NOTR _DIS _BOLGE _KAC", "news.py": "FEEDS", "strateji.py": "FGROUP", "takasbank.py": "GUNLUK ACIK", "nabiz.py": "KALIP",
           "kurum.py": "_IBB _TOPLAM _PARASI IB ADLAR BICIM DG DGH PPB IBH DEGIRO PP _PPTUR HAM MADEN KRIPTO _AY"}
_ATLA_DOSYA = {"_gez.py", "topla.py", "haberad.py", "_niyet.py"}
_ATLA_KW = {"alias", "topics", "id", "f", "cmd", "mod", "action", "ex", "default", "only", "kinds", "opt", "key", "sort", "group", "sym", "url", "name_", "encoding", "mode", "tone", "c", "k", "src_id", "daemon", "target", "scale", "flags", "look", "rowid", "case", "kind", "needs", "at", "freq", "adj"}


def kimlik(t: str) -> str:
    """Metnin değişmeyen kısa kimliği; Türkçesi değişen metnin eski çevirisi kendiliğinden düşer."""
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:8]


def _insan(s: str, yer: str) -> bool:
    q = s.strip()
    if re.fullmatch(r"\{0\}[a-zçğıöşü’']{1,7}|[a-zçğıöşü]{1,4}\{0\}|(\{0\} )?\{\d\}\. (çeyrek|hafta)( \{\d\})?", q):          # boşluğa bitişik ek ("{0}lık") her sözcüğe uyar; dönemi Bicim yazar
        return False
    if len(q) < 2 or not _HARF.search(re.sub(r"\{\d+\}", " ", q)) or _KOD.search(q):
        return False
    if re.match(r"^[A-Z0-9 ./_&:=-]+$", q) or " " not in q and re.match(r"^[a-z][a-z0-9_.{}-]*[_:=0-9-][a-z0-9_:={}.-]*$", q) or re.match(r"^[a-z]=\w+( [a-z]\w?=\w+)*$", q) or q.count("|") > 2 and " | " not in q and "=" not in q:      # "GP HP LIKI", "bedelsiz|bolunme|tahsisli"
        return False
    if re.match(r"^(\{\{\w\}\} )?[A-Z]{1,6}(\{\{\w\}\})?( \{\{\w\}\}| \w+=\w+)*$", q):          # komut kalıbı: "{s} RV", "OLAY t=bilanco"
        return False
    if q.count("|") > 3 and q.count("=") > 3:              # "Software=Yazılım|Mining=Madencilik": dizi() ayırır
        return False
    if _TR.search(q) or " " in q.strip("{}0123456789 "):
        return True
    if re.match(r"^[a-z]+$", q):
        return q in KUCUK
    if re.match(r"^[^\W\d_][\w'’-]*[.:?!…]?$", q):
        return bool(re.match(r"^[A-ZÇĞİÖŞÜ][a-zçğıöşü]", q)) or yer in ("etiket", "if", "f") and q.islower() and len(q) > 2
    return bool(re.search(r"[a-zçğıöşü]{3,}", re.sub(r"\{\d+\}", "", q))) and not re.match(r"^[a-z0-9_./:{}=&?%-]+$", q) or yer == "f" and bool(re.search(r"(?:^|[\s}(])[a-zçğıöşü]{2,}", q))


class _Gez(ast.NodeVisitor):
    def __init__(self, dosya: str = "") -> None:
        self.ic_ad = set(_IC_AD.get(dosya, "").split())
        self.cikan: List[Tuple[int, str, str]] = []          # satır, metin, bağlam

    def ekle(self, n: ast.AST, s: str, yer: str) -> None:
        if s.count("|") > 3 and s.count("=") > 3:
            for x in s.split("|"):
                self.ekle(n, x.rpartition("=")[2], "etiket")
        elif _insan(s, yer):
            self.cikan.append((getattr(n, "lineno", 0), s, yer))

    # -- kalıplar --
    def _parca(self, n: ast.AST, kosul: bool = False) -> Optional[List[List[object]]]:
        """Toplama ve f-string'i sabit parçalara ve boşluklara ayırır; metin değilse None. Kısa koşullu parça ("yükseliş" if … else "düşüş") iki ayrı
        kalıp olur: çevirmen bütün cümleyi görür. Dönen: seçenekler, her biri sabit ve boşluk listesi."""
        if isinstance(n, ast.Constant):
            return [[n.value]] if isinstance(n.value, str) else None
        if isinstance(n, ast.JoinedStr):
            out: List[List[object]] = [[]]
            for v in n.values:
                q = [[v.value]] if isinstance(v, ast.Constant) else [[v]]
                if isinstance(v, ast.FormattedValue) and v.format_spec is None and v.conversion < 0 and isinstance(v.value, ast.IfExp):
                    x = self._parca(v.value, True)
                    q = x if x and len(x) * len(out) <= 4 else q          # type: ignore[assignment]
                out = [a + b for a in out for b in q]          # type: ignore[operator]
            return out
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            a, b = self._parca(n.left, True), self._parca(n.right, True)
            if a is None and b is None:
                return None
            a, b = a or [[n.left]], b or [[n.right]]
            if len(a) * len(b) > 6:
                a, b = (a if len(a) <= 6 else [[n.left]]), [[n.right]]
            return [x + y for x in a for y in b]
        if kosul and isinstance(n, ast.IfExp):
            a, b = self._parca(n.body, True), self._parca(n.orelse, True)
            return a + b if a is not None and b is not None and len(a) + len(b) <= 4 else None
        return None

    def _kalip(self, n: ast.AST, yer: str) -> bool:
        ps = self._parca(n)
        if ps is None:
            return False
        ic = {}
        for p in ps:
            s, i = "", 0
            for x in p:
                if isinstance(x, str):
                    s += x.replace("{", "{{").replace("}", "}}") if ("{" in x or "}" in x) else x
                else:
                    s += "{%d}" % i
                    i += 1
                    ic[id(x)] = x
            self.ekle(n, s, "f" if i else yer)
        for x in ic.values():
            self._ic(x.value if isinstance(x, ast.FormattedValue) else x, "if")          # type: ignore[union-attr]
        return True

    def _ic(self, n: Optional[ast.AST], yer: str = "") -> None:
        """Bir ifadenin ekrana çıkabilecek metinleri"""
        if n is None or isinstance(n, (ast.Name, ast.Attribute)):
            return
        if isinstance(n, (ast.Constant, ast.JoinedStr)) or isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            if self._kalip(n, yer):
                return
        if isinstance(n, ast.IfExp):
            self._ic(n.test, "test")
            self._ic(n.body, yer or "if")
            self._ic(n.orelse, yer or "if")
            return
        if isinstance(n, ast.BoolOp):
            for v in n.values:
                self._ic(v, yer)
            return
        if isinstance(n, ast.Compare):
            for v in [n.left, *n.comparators]:
                if not isinstance(v, (ast.Constant, ast.Tuple, ast.List, ast.Set)):
                    self._ic(v)
            return
        if isinstance(n, ast.Subscript):
            self._ic(n.value)
            if not isinstance(n.slice, ast.Constant):
                self._ic(n.slice)
            return
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if k is not None and not isinstance(k, ast.Constant):
                    self._ic(k)
                self._ic(v, k.value if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value in ("cmd", "id", "sym", "url", "t", "c") and False else "etiket" if yer != "test" else yer)
            return
        if isinstance(n, (ast.Tuple, ast.List)):
            for i, v in enumerate(n.elts):
                self._ic(v, "etiket" if i else yer if isinstance(n, ast.List) else "")
            return
        if isinstance(n, ast.Call):
            ad = n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id if isinstance(n.func, ast.Name) else ""
            if isinstance(n.func, (ast.Attribute, ast.Call)):
                self._ic(n.func.value if isinstance(n.func, ast.Attribute) else n.func)
            for i, a in enumerate(n.args):
                if ad in _ICSEL and isinstance(a, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                    if isinstance(a, ast.Constant) or ad not in ("replace",):
                        continue
                if ad == "get" and isinstance(a, ast.Constant) and i == 0:
                    continue
                self._ic(a, "etiket" if ad in ("col", "opt", "flag", "text", "num", "date", "syms", "tiles", "kv", "cell", "series", "UserError", "NoData") and i else "")
            for k in n.keywords:
                if k.arg in _ATLA_KW and isinstance(k.value, (ast.Constant, ast.Tuple, ast.JoinedStr, ast.List)):
                    continue
                self._ic(k.value, "etiket")
            return
        if isinstance(n, ast.Lambda):
            self._ic(n.body, yer)
            return
        for c in ast.iter_child_nodes(n):
            if isinstance(c, ast.comprehension):
                self._ic(c.iter)
                for q in c.ifs:
                    self._ic(q)
            elif isinstance(c, ast.expr):
                self._ic(c, yer if isinstance(n, (ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.Starred, ast.DictComp)) else "")

    def visit_Assign(self, n: ast.Assign) -> None:
        if not any(isinstance(t, ast.Name) and t.id in self.ic_ad for t in n.targets):
            self._ic(n.value)

    def visit_AnnAssign(self, n: ast.AnnAssign) -> None:
        if not (isinstance(n.target, ast.Name) and n.target.id in self.ic_ad):
            self._ic(n.value)

    def generic_visit(self, n: ast.AST) -> None:
        govde = getattr(n, "body", None)
        for ad, v in ast.iter_fields(n):
            for i, c in enumerate(v if isinstance(v, list) else [v]):
                if not isinstance(c, ast.AST):
                    continue
                if ad == "body" and i == 0 and govde is v and isinstance(c, ast.Expr) and isinstance(c.value, ast.Constant) and isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
                    continue                                        # belge yazısı
                if isinstance(n, ast.Assert):
                    continue
                if isinstance(c, ast.expr):
                    self._ic(c)
                else:
                    self.visit(c)


def python_metinleri(kok: pathlib.Path = KOK) -> Iterator[Tuple[str, int, str, str]]:
    for k in KLASOR:
        for p in sorted((kok / "bt" / k).glob("*.py")):
            if p.name in _ATLA_DOSYA:
                continue
            g = _Gez(p.name)
            s = p.read_text(encoding="utf-8")
            agac = ast.parse(s)
            g.visit(agac)
            notlar = set(re.findall(r"\bU\.doc\((\w+)\)", s))          # açıklaması ekranda not olarak görünenler
            for n in ast.walk(agac) if notlar else ():
                if isinstance(n, ast.FunctionDef) and n.name in notlar:
                    for x in (ast.get_docstring(n, False) or "").splitlines():
                        g.ekle(n, " ".join(x.split()), "etiket")
            for ln, s, yer in sorted(g.cikan, key=lambda x: x[0]):
                yield f"{k}/{p.name}", ln, s, yer


# Ekranda görünen adların durduğu dosyalar ve sütunları
CSV = {"borsalar": (1, 2, 3), "dunya_endeks": (1,), "dunya": (1, 3), "endeksler": (1, 2), "etf": (3, 4, 11), "kaynaklar": (1, 2, 8), "sektor_ek": (1,), "seriler": (1, 2, 3, 6), "takvim": (2,), "ulkeler": (5, 6)}


def csv_metinleri(kok: pathlib.Path = KOK) -> Iterator[Tuple[str, int, str, str]]:
    for ad, st in CSV.items():
        for ln, x in enumerate((kok / "config" / f"{ad}.csv").read_text(encoding="utf-8").splitlines(), 1):
            r = x.split("|" if ad == "kaynaklar" else ";") if not x.startswith("#") else []
            if ad == "etf" and len(r) > 12:                        # açıklamanın kendisinde de noktalı virgül olur
                r[11:] = [";".join(r[11:])]
            for i in st:
                if len(r) > i and r[i].strip() and r[0] != "kod" and (_HARF.search(r[i]) and not re.match(r"^[A-Z0-9 .&-]+$", r[i])):
                    yield f"config/{ad}.csv", ln, r[i].strip().replace("{", "{{").replace("}", "}}"), "ad" if i < 2 or ad != "etf" else "etiket"


# -- tarayıcı kodu: tt('…') ve tt`… ${x} …` --
_TT = re.compile(r"(?<![\w$.])ttk?(?=\('|\(\"|`)")
_KACIS = {"n": "\n", "t": "\t", "r": "\r"}


def _sablon(s: str, i: int) -> Tuple[str, int]:
    """i: açan ters tırnağın yeri. Dönen: kalıp ve kapanıştan sonraki yer. ${…} içi atlanır; içindeki tt'ler ayrıca bulunur."""
    out, i, n = "", i + 1, 0
    while s[i] != "`":
        if s[i] == "\\":
            out += _KACIS.get(s[i + 1], s[i + 1])
            i += 2
        elif s.startswith("${", i):
            i, k = i + 2, 1
            while k:
                c = s[i]
                if c in "'\"":
                    i = _dizgi(s, i)[1]
                    continue
                if c == "`":
                    i = _sablon(s, i)[1]
                    continue
                k += (c == "{") - (c == "}")
                i += 1
            out += "{%d}" % n
            n += 1
        else:
            out += s[i]
            i += 1
    return out, i + 1


def _dizgi(s: str, i: int) -> Tuple[str, int]:
    out, q, i = "", s[i], i + 1
    while s[i] != q:
        if s[i] == "\\":
            out += _KACIS.get(s[i + 1], s[i + 1])
            i += 1
        else:
            out += s[i]
        i += 1
    return out, i + 1


def js_metinleri(kok: pathlib.Path = KOK) -> Iterator[Tuple[str, int, str, str]]:
    for p in sorted((kok / "web" / "js").rglob("*.js")):
        s = p.read_text(encoding="utf-8")
        if p.name == "dil.js":
            continue
        for m in _TT.finditer(s):
            i = m.end()
            t = _sablon(s, i)[0] if s[i] == "`" else _dizgi(s, i + 1)[0]
            yield "web/js/" + p.relative_to(kok / "web" / "js").as_posix(), s.count("\n", 0, m.start()) + 1, t, "js"


# Sayfa kabuğundaki yazılar; bt/server/http.py aynı desenle bulup çevirir
HTML = re.compile(r"(?<=>)([^<>\n]*[^\W\d_]{2}[^<>\n]*)(?=<)|(?<= )(?:title|aria-label|placeholder|data-tip)=\"([^\"]+)\"")


def html_metinleri(kok: pathlib.Path = KOK) -> Iterator[Tuple[str, int, str, str]]:
    for p in sorted((kok / "web").glob("*.html")):
        s = p.read_text(encoding="utf-8")
        for m in HTML.finditer(s):
            yield "web/" + p.name, s.count("\n", 0, m.start()) + 1, m[1] or m[2], "js"


def ek_metinler() -> List[str]:
    """Kaynaklardan gelen ama sayısı belli olan yazılar: KAP konu başlıkları, görevler (bt/dil/ek.txt, satır başına bir tane)."""
    f = BURA / "ek.txt"
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")] if f.exists() else []


def hepsi(kok: pathlib.Path = KOK) -> Dict[str, List[str]]:
    """metin → geçtiği yerler (dosya:satır:bağlam), kaynaktaki sırayla"""
    d: Dict[str, List[str]] = {}
    for f, ln, s, yer in [*python_metinleri(kok), *csv_metinleri(kok), *js_metinleri(kok), *html_metinleri(kok)]:
        d.setdefault(s.strip(), []).append(f"{f}:{ln}:{yer}")
    for i, s in enumerate(ek_metinler(), 1):
        d.setdefault(s, []).append(f"ek.txt:{i}:ad")
    return d


if __name__ == "__main__":
    kok = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else KOK
    d = hepsi(kok)
    w = lambda s: len(re.findall(r"\w+", s))
    print(len(d), "metin", sum(map(w, d)), "sözcük", sum(map(len, d)), "harf")
    if len(sys.argv) > 2:
        json.dump(d, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=0)

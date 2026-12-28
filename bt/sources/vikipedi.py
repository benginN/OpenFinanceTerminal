"""Vikipedi: dünya endekslerinin üye tabloları. İçerik CC BY-SA 4.0 (NOTICE); kaynağın adı ve sayfanın sürüm tarihi ekranda yazar.

Sayfalar MediaWiki API'sinden wikitext olarak, birkaçı tek istekte gelir. Bütün diller aynı sıraya girer: istekler tek tek ve en az 15 saniye arayladır.
"""
from __future__ import annotations

import html
import re
from typing import Dict, List, NamedTuple, Optional

from ..core import errors
from ..core.errors import FetchError
from ..core.http import HOSTS, NEUTRAL, Host, fetch

GAP = 15.0
_sira = Host(GAP, 1, 60, NEUTRAL, cool=600)           # dil siteleri aynı sunuculardır; sıra ortaktır
BATCH = 8


def pace(gap: float) -> None:
    """İstekler arası en az süre; sunucu yavaşlamamızı isteyince büyür."""
    _sira.gap = gap


def _api(lang: str) -> str:
    h = f"{lang}.wikipedia.org"
    HOSTS[h] = _sira
    return f"https://{h}/w/api.php"


def pages(titles: List[str], lang: str = "en") -> Dict[str, Optional[dict]]:
    """{istenen başlık: {title, rev, at, text}}; sayfa yoksa None. Yönlendirmeler izlenir."""
    q = {"action": "query", "prop": "revisions", "rvprop": "ids|timestamp|content", "rvslots": "main", "redirects": "1", "maxlag": "5", "format": "json", "formatversion": "2", "titles": "|".join(titles)}
    got: Dict[str, dict] = {}
    to: Dict[str, str] = {}
    more: dict = {}
    for _ in range(BATCH):
        r = fetch("wiki", _api(lang), params=dict(q, **more), expect="json", track=False)
        v = r.json()
        e = v.get("error")
        if e:                                         # sunucu meşgulse 200 ile hata gelir; ne kadar bekleneceği başlıkta yazar
            ra = r.headers.get("retry-after", "")
            busy = e.get("code") in ("maxlag", "ratelimited", "readonly")
            raise FetchError(errors.RATE if busy else errors.CONTRACT, str(e.get("info") or e.get("code"))[:160], retry_after=float(ra) if ra.isdigit() else 0)
        w = v.get("query") or {}
        to.update({x["from"]: x["to"] for k in ("normalized", "redirects") for x in w.get(k, ())})
        for p in w.get("pages", ()):
            for x in p.get("revisions", ()):
                s = (x.get("slots") or {}).get("main") or {}
                if s.get("content"):
                    got[p["title"]] = {"title": p["title"], "rev": x["revid"], "at": x["timestamp"], "text": s["content"]}
        more = v.get("continue") or {}
        if not more:
            break
    out = {}
    for t in titles:
        k = t
        for _ in range(4):
            k = to.get(k, k)
        out[t] = got.get(k)
    return out


# --- wikitext ------------------------------------------------------------------------------------------------------------
class Cell(NamedTuple):
    head: bool                       # "!" ile yazılmış
    raw: str


class Table(NamedTuple):
    id: str
    sec: str                         # içinde bulunduğu bölümün başlığı
    lead: str                        # bölüm başlığından tabloya kadarki yazı ve tablonun kendi başlığı
    on: int                          # bölümün yazısında geçen son tarih, listenin günü sayılır (20260922; gün yazmıyorsa 20260900); yoksa 0
    up: int                          # üst bölümün yazısındaki son tarih (Nikkei: tarih üstte, tablolar alt bölümlerde)
    head: List[str]                  # sütun adları; madde listesinde boş
    rows: List[List[Optional[Cell]]]


P, N = "\x01", "\x02"                # şablon ve bağlantı içindeki "|" ile satır sonu: hücre ayracı değildir
_NOT = re.compile(r"<!--.*?-->|<ref\b[^>]*/>|<ref\b[^>]*>.*?</ref\s*>|</?(?:small|big|center|span|div|nowiki|noinclude|onlyinclude|includeonly)\b[^>]*>", re.S | re.I)
_GUN = re.compile(r"\{\{\s*(?:as ?of|asof|dts|start date)\s*((?:\|\s*\d+\s*){2,3})[^{}]*\}\}|\{\{\s*date-?\s*\|([^{}|=]*)\}\}", re.I)      # {{As of|2026|09|21}}, {{date|3 juillet 2026}}
_NOTE = re.compile(r"\{\{\s*(?:efn|efn-[a-z]+|refn|sfn|note|notetag|cn|citation needed|clarify|dead link|anchor|ref label|r)\s*(?:\|[^{}]*)?\}\}", re.I)
_TOK = re.compile(r"\{\{|\}\}|\[\[|\]\]|^[ \t:]*\{\||^[ \t]*\|\}|\||\n", re.M)


def _shield(s: str) -> str:
    out, st, at = [], [], 0
    for m in _TOK.finditer(s):
        t = m.group()
        k, top = "\n" if t == "\n" else t.strip(" \t:"), st[-1] if st else ""
        out.append(s[at:m.start()])
        at = m.end()
        if k == "\n" and top == "[[":                                     # kapanmamış bağlantı satır sonunda biter
            st.pop()
            top = st[-1] if st else ""
        if k in ("{{", "[["):
            st.append(k)
        elif k == "{|":
            st.append(k)
            t = "{|"
        elif (k, top) in (("}}", "{{"), ("]]", "[[")):
            st.pop()
        elif k == "|}":
            if top == "{|":
                st.pop()
                t = "|}"
            elif top:                                                      # {{şablon|…|}}: "|" ile "}}" yan yana
                t = P + ("}" if s[at:at + 1] != "}" else "")
                at -= s[at:at + 1] == "}"
        elif top in ("{{", "[["):
            t = P if k == "|" else N if k == "\n" else t
        out.append(t)
    return "".join(out) + s[at:]


_TPL = re.compile(r"\{\{([^{}]*)\}\}")
_LINK = re.compile(r"\[\[([^\[\]{}]*)\]\]")
_FILE = re.compile(r"^:?\s*(?:file|image|datei|bild|fichier|bestand|fil|tiedosto|plik|ファイル|画像|文件|檔案|ficheiro|archivo)\s*:", re.I)
_URL = re.compile(r"\[(?:https?:)?//\S+\s+([^\]]+)\]")


def _tidy(s: str) -> str:
    s = html.unescape(re.sub(r"<[^>]*>", " ", s.replace(P, " ").replace(N, " ")))
    return re.sub(r" ([,;)])", r"\1", " ".join(re.sub(r"'{2,}", "", s).replace("\u00a0", " ").replace("\u200b", "").split()))


def words(raw: str) -> List[str]:
    """Hücredeki yazılar: önce düz yazı, sonra bağlantının etiketi ile hedefi ve şablonların sıralı değerleri. {{NyseSymbol|MMM}} → MMM"""
    got: List[str] = []

    def tpl(m) -> str:
        got.extend(x for x in m.group(1).split(P)[1:] if not re.match(r"^\s*[\w-]+\s*=", x))
        return " "

    def link(m) -> str:
        xs = m.group(1).split(P)
        if _FILE.match(xs[0]):
            return " "
        got.append(xs[-1])
        if len(xs) > 1:
            got.append(xs[0].lstrip(":"))
        return " " + xs[-1] + " "
    s = raw
    for _ in range(6):
        t = _TPL.sub(tpl, _LINK.sub(link, s))
        if t == s:
            break
        s = t
    out: List[str] = []
    for x in (_URL.sub(r" \1 ", s), *got):
        x = _tidy(x)
        if x and x not in out:
            out.append(x)
    return out


def text(raw: str) -> str:
    """Hücrenin okunan yazısı"""
    return (words(raw) or [""])[0]


_ATTR = re.compile(r"\b(row|col)span\s*=\s*[\"']?\s*(\d+)", re.I)


def _cells(line: str) -> List[tuple]:
    head = line[0] == "!"
    out = []
    for x in re.split(r"!!|\|\|" if head else r"\|\|", line[1:]):
        at, bar, body = x.partition("|")
        span = {k.lower(): min(int(v), 400) for k, v in _ATTR.findall(at)} if bar else {}
        out.append((Cell(head, (body if bar else x).strip()), max(1, span.get("col", 1)), max(1, span.get("row", 1))))
    return out


def _grid(rows: List[List[tuple]]) -> List[List[Optional[Cell]]]:
    """Birleşik hücreleri açar: her satırda her sütunun kendi hücresi olur."""
    out: List[List[Optional[Cell]]] = []
    hang: Dict[int, tuple] = {}
    for r in rows:
        line: Dict[int, Cell] = {}
        for c, (k, x) in list(hang.items()):
            line[c] = x
            if k > 1:
                hang[c] = (k - 1, x)
            else:
                del hang[c]
        c = 0
        for x, cs, rs in r:
            while c in line:
                c += 1
            for j in range(c, c + cs):
                line[j] = x
                if rs > 1:
                    hang[j] = (rs - 1, x)
            c += cs
        out.append([line.get(j) for j in range(max(line) + 1)] if line else [])
    return out


def _done(t: dict) -> Table:
    head: List[str] = []
    body: List[List[Optional[Cell]]] = []
    wide = [t["cap"]]
    for r in _grid([r for r in t["rows"] if r]):
        if len(r) > 1 and all(x is r[0] for x in r):                       # bütün sütunları kaplayan başlık, ara başlık ya da alt not
            wide.append(text(r[0].raw) if r[0] else "")
            continue
        if not body and (not head or all(x is None or x.head for x in r)):  # sütun adları: ilk satır ve hemen altındaki, bütünü "!" ile yazılmış satırlar
            names = [text(x.raw) if x else "" for x in r]
            k = max(len(names), len(head))
            head = [b if not a else a if not b or a == b else f"{a} {b}" for a, b in zip(head + [""] * (k - len(head)), names + [""] * (k - len(names)))]
        else:
            body.append(r)
    for k in (4, 3, 2):                                                    # yan yana iki liste tek listedir
        w, over = divmod(len(head), k)
        if not over and w > 1 and head == head[:w] * k:
            head, body = head[:w], [r[j * w:(j + 1) * w] for j in range(k) for r in body if any(x and x.raw for x in r[j * w:(j + 1) * w])]
            break
    m = re.search(r"\bid\s*=\s*[\"']?([\w-]+)", t["attr"])
    lead, on, up = _when(t["lead"], t["up"])
    own = _tidy(" ".join(wide))                                             # tablonun kendi yazısındaki tarih, bölümün yazısındakinden önce gelir
    return Table(m.group(1).lower() if m else "", t["sec"], f"{lead} {own}".strip(), max(dates(own), default=on), up, head, body)


def _when(lead: List[str], up: List[str]) -> tuple:
    """(okunan yazı, on, up)"""
    mine = _tidy(" ".join(lead))
    return mine, max(dates(mine), default=0), max(dates(_tidy(" ".join(up))), default=0)


def tables(src: str) -> List[Table]:
    """Sayfadaki tablolar ve madde listeleri. Kapanmamış (yarım kalmış) tablo alınmaz; art arda gelen maddeler tek sütunlu bir tablo sayılır."""
    s = _NOT.sub("", src)
    s = _GUN.sub(lambda m: " " + (m.group(1) or "").strip("|").replace("|", "-" if m.group(1) else " ") + (m.group(2) or "") + " ", s)
    for _ in range(3):
        s = _NOTE.sub("", s)
    out: List[Table] = []
    st: List[dict] = []
    sec, tree, items = "", [(0, [])], []                                  # tree: iç içe bölümlerin (düzeyi, yazısı)

    def flush() -> None:
        if items:
            out.append(Table("", sec, *_when(tree[-1][1], tree[-2][1] if len(tree) > 1 else []), [], [[Cell(False, x)] for x in items]))
            items.clear()
    for ln in _shield(s).split("\n"):
        t = ln.strip()
        if not st:
            m = re.match(r"^(=+)\s*(.+?)\s*\1$", t)
            if m:
                flush()
                sec = text(m.group(2))
                while len(m.group(1)) <= tree[-1][0]:
                    tree.pop()
                tree.append((len(m.group(1)), [sec]))
                continue
            part = [x.strip() for x in t.split(N)]
            if any(x.startswith("*") for x in part):                        # {{colonnes|…}} içindeki maddeler de satır satırdır
                items.extend(x.lstrip("*# ") for x in part if x.startswith("*"))
                continue
            if t:
                flush()
        if t.startswith("{|"):
            st.append({"attr": t, "sec": sec, "lead": list(tree[-1][1]), "up": tree[-2][1] if len(tree) > 1 else [], "cap": "", "rows": [[]], "on": None})
            continue
        if not st:
            if t:
                tree[-1][1].append(text(t))
            continue
        T = st[-1]
        if t.startswith("|}"):
            out.append(_done(st.pop()))
        elif t.startswith("|+"):
            T["cap"], T["on"] = text(t[2:].partition("|")[2] or t[2:]), None
        elif t.startswith("|-"):
            T["rows"].append([])
            T["on"] = None
        elif t[:1] in ("|", "!"):
            T["rows"][-1].extend(_cells(t))
            T["on"] = T["rows"][-1]
        elif t and T["on"]:                                                 # hücrenin alt satırı
            x, cs, rs = T["on"][-1]
            T["on"][-1] = (Cell(x.head, x.raw + " " + t), cs, rs)
    flush()
    return out


# --- listenin tarihi -------------------------------------------------------------------------------------------------------
_AY = {k: n for n, ks in enumerate(("jan janv jän ene", "feb febr fév fev", "mar märz mrz maart maa", "apr avr abr", "mai may mei maj", "jun juin", "jul juil", "aug août aou ago elo", "sep set syy", "oct okt out lok", "nov", "dec dez des déc dic jou"), 1) for k in ks.split()}
_W = r"([^\W\d_]{3,12})\.?"
_TARIH = [(re.compile(rf"\b(\d{{1,2}})\.?\s*(?:de\s+)?{_W}\s*(?:de\s+)?,?\s*(20\d\d)\b"), "dmy"), (re.compile(rf"\b{_W}\s+(\d{{1,2}}),?\s+(20\d\d)\b"), "mdy"), (re.compile(rf"\b{_W}\s+(?:de\s+)?(20\d\d)\b"), "my"),
          (re.compile(r"(20\d\d)\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*日)?"), "ymd"), (re.compile(r"\b(20\d\d)\s*-\s*(\d\d?)\s*(?:-\s*(\d\d?)\b)?"), "ymd"), (re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](20\d\d)\b"), "dmy"), (re.compile(r"^\s*(20\d\d)\s*$"), "y")]


def _month(s: str) -> int:
    s = s.lower()
    return next((_AY[s[:k]] for k in (4, 3) if s[:k] in _AY), 0) if not s.isdigit() else int(s)


def dates(s: str) -> List[int]:
    """Yazıda geçen tarihler, yirmi birinci yüzyıl: 20260922; gün yazmıyorsa 20260900. Listenin hangi güne ait olduğunu bulmak için."""
    out = []

    def one(m) -> str:
        g = dict(zip(how, m.groups()))
        mo, d = _month(g["m"]) if "m" in g else 0, int(g.get("d") or 0)
        if not (1 <= mo <= 12 or "m" not in g) or d > 31:
            return m.group()
        out.append(int(g["y"]) * 10000 + mo * 100 + d)
        return " "
    for rx, how in _TARIH:
        s = rx.sub(one, s)
    return sorted(out)

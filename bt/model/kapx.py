"""KAP bildirimlerinin içeriği.

Bildirim gövdesi yalın bloklara (başlık, etiket ve değer, tablo, metin) çevrilir; dış HTML arayüze geçmez. Pay alım satımı,
geri alım ve elden çıkarma bildirimlerindeki işlemler çıkarılıp kalıcı saklanır (kv: "kapx:<numara>"). Büyük ortak ve yabancı
kurum bildirimlerinin sayıları yalnız PDF ekindedir; bu yüzden burada küçük bir PDF metin okuyucusu da vardır.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import threading
import time
import zlib
from bisect import bisect_left, bisect_right
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from ..core import bus, cache, cal, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.http import fetch
from ..core.log import log
from ..sources import kap
from . import bars, fin, inst

GAP = 1.5                 # KAP istekleri arasında en az bu kadar saniye
VER = 1                   # çözüm biçimi değişirse artırılır, eski kayıtlar yeniden çözülür


# --- KAP uçları ----------------------------------------------------------------------------------------------
# Yeri bt/sources/kap.py'dir; ortak dosyaya eklenene kadar burada durur.
API = kap.BASE + "/api"
# "Finansal Rapor" konusunun bildirim şablonu numaraları; süre listesi hepsi birden verilince eksiksiz gelir
_REPORTS = ["4028328d527de3ba01529cd6b804035e", "4028328d537aad0a015383c58b8b451a", "4028328d6233239a01629b4d2e7250ea", "4028328d6233239a01629b4eeac75120",
            "4028328d6233239a01629b505b655131", "4028328d6233239a01629b523f5a5157", "4028328d6233239a01629b53696e5177", "4028328d6233239a01629b54a273518d",
            "8a8ae44e49f558ec014a04f3b49d0020", "8aca490d4ed89f8b014ed8d3cd1c012b", "8aca490d4ef34a6f014ef36c878300de"]


def notice(idx: int) -> dict:
    """Bir bildirimin künyesi, gövdesi ve ekleri."""
    v = fetch("kap", f"{API}/notification/attachment-detail/{int(idx)}", expect="json", timeout=45).json()
    x = v[0] if isinstance(v, list) and v and isinstance(v[0], dict) else {}
    if not ((x.get("disclosure") or {}).get("disclosureBasic") or {}).get("title"):
        raise FetchError(errors.CONTRACT, "Bildirim beklenen biçimde değil", source="KAP")
    return decode(x)


def attachment(oid: str) -> bytes:
    return fetch("kap", f"{API}/file/download/{oid}", expect="pdf", timeout=60).body


def file_url(oid: str) -> str:
    return f"{API}/file/download/{oid}"


def expected(d0: dt.date, d1: dt.date, oid: str = "") -> List[dict]:
    """Finansal raporların yasal bildirim süreleri: {title, term, d0, d1, year}. oid boşsa bütün şirketler."""
    b = {"startDate": d0.isoformat(), "endDate": d1.isoformat(), "memberTypes": ["IGS"], "mkkMemberOidList": [oid] if oid else [], "disclosureClass": "FR", "subjects": _REPORTS,
         "mainSector": "", "sector": "", "subSector": "", "market": "", "index": "", "year": "", "term": "", "ruleType": ""}
    v = fetch("kap", f"{API}/expected-disclosure-inquiry/company", body=b, expect="json", timeout=60).json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, str(v)[:120], source="KAP")
    out = {}
    for x in v:
        a, z = day(x.get("startDate")), day(x.get("endDate"))
        if x.get("kapTitle") and z:
            out[(x["kapTitle"], x.get("ruleTypeTerm"), z)] = {"title": x["kapTitle"], "term": x.get("ruleTypeTerm") or "", "d0": a, "d1": z, "year": x.get("year"), "subject": x.get("subject") or ""}
    return list(out.values())


def everyone(key: str) -> List[Tuple[str, List[str]]]:
    """Genel bilgi kaleminin bütün şirketlerdeki değeri, tek istekle: [(şirket sayfasının adı, hücreler)]"""
    rows = item_rows(fetch("kap", f"{kap.BASE}/tumKalemler/kpy41_{key}", expect="html", timeout=120).body)
    if len({a for a, _ in rows}) < 300:
        raise FetchError(errors.CONTRACT, f"{key}: {len(rows)} satır okundu", source="KAP")
    return rows


def company(link: str) -> Dict[str, Any]:
    """Şirketin genel bilgi sayfasındaki bütün kalemler: {anahtar: değer}"""
    x = page_items(fetch("kap", f"{kap.BASE}/sirket-bilgileri/genel/{link}", expect="html", timeout=60).text())
    if len(x) < 8:
        raise FetchError(errors.CONTRACT, f"Şirket sayfasında {len(x)} kalem", source="KAP")
    drop = ("gender", "credentialKey", "credentialKey2", "hideDelete")      # kişiye ilişkin, ekranda kullanılmayan alanlar saklanmaz
    return {k: [{a: b for a, b in r.items() if a not in drop} if isinstance(r, dict) else r for r in v] if isinstance(v, list) else v for k, v in x.items()}


# --- sayı ve gün ---------------------------------------------------------------------------------------------
def num(s) -> Optional[float]:
    """Bildirimlerdeki sayı: 1.234.567,89 · % 57,22 · %2,999 · -950.000 · 77,421,198.78. Okunamıyorsa None."""
    t = re.sub(r"(?i)\s|%|\b(tl|try|adet)\b\.?", "", str(s if s is not None else "").replace("\u00a0", "")).replace("−", "-").replace("–", "-")
    m = re.match(r"^(\(?-?|\+)(\d[\d.,]*)(\)?)$", t)
    if not m:
        return None
    x = m.group(2).rstrip(".,")
    if "," in x and "." in x:
        x = x.replace(".", "").replace(",", ".") if x.rfind(",") > x.rfind(".") else x.replace(",", "")
    elif x.count(",") == 1:
        x = x.replace(",", ".")
    elif "," in x:
        x = x.replace(",", "")
    elif re.match(r"^\d{1,3}(\.\d{3})+$", x):
        x = x.replace(".", "")
    try:
        v = float(x)
    except ValueError:
        return None
    return -v if "-" in m.group(1) or "(" in m.group(1) else v


def rate(s) -> Optional[float]:
    """Yüzde. Bazı formlarda ondalık noktayla yazılır (38.443); yüzü aşan değer böyle okunur."""
    v = num(s)
    if v is not None and abs(v) > 100:
        m = re.search(r"\d{1,3}\.\d+", str(s))
        v = float(m.group(0)) if m and "," not in str(s) else None
    return v if v is None or abs(v) <= 100 else None


def day(s) -> Optional[int]:
    """Metindeki son tarih; aralık yazılmışsa (22/12/2026 - 23/12/2026) bitişi alınır."""
    for y, m, d in reversed([(c, b, a) for a, b, c in re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d\d)\b", str(s or ""))]):
        try:
            return tr.ymd(dt.date(int(y), int(m), int(d)))
        except ValueError:
            continue
    return None


# --- gövde ---------------------------------------------------------------------------------------------------
_VOID = {"br", "img", "input", "hr", "meta", "link", "col", "wbr", "area", "base", "embed", "source"}
_SKIP = re.compile(r"content-en\b|taxonomy-field-name-cell|taxonomy-dimensional-context-cell|taxonomy-nondimensional-context-cell|taxonomy-field-documentation|taxonomy-footnote")
_BREAK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}
_LEGAL = re.compile(r"(?s)\s*Yukarıdaki açıklamala(?:rımız|r)ın,? (?:yürürlükteki )?Sermaye Piyasası Kurul.*$|\s*Bu açıklamamızın İngilizce (?:çevirisi|tercümesi).*$")
FLAGS = (("guncelleme mi", "Güncelleme"), ("duzeltme mi", "Düzeltme"), ("ertelenmis bir", "Ertelenmiş açıklama"))


class _Node:
    __slots__ = ("tag", "cls", "ch", "span")

    def __init__(self, tag: str, cls: str = "", span: int = 1):
        self.tag, self.cls, self.ch, self.span = tag, cls, [], span


class _Dom(HTMLParser):
    """Bildirim gövdesinin küçük ağacı; gizli ve İngilizce kopyalar atlanır."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.st, self.skip = [self.root], 0

    def handle_starttag(self, t, a):
        if self.skip:
            self.skip += t not in _VOID
            return
        if t in _BREAK or t == "br":
            self.st[-1].ch.append("\n")
        if t in _VOID:
            return
        a = dict(a)
        c, st, sp = a.get("class") or "", (a.get("style") or "").replace(" ", "").lower(), a.get("colspan") or ""
        if t in ("script", "style") or _SKIP.search(c) or "display:none" in st:
            self.skip = 1
            return
        n = _Node(t, c, max(1, min(int(sp), 40)) if sp.isdigit() else 1)
        self.st[-1].ch.append(n)
        self.st.append(n)

    def handle_endtag(self, t):
        if t in _VOID:
            return
        if self.skip:
            self.skip -= 1
            return
        for i in range(len(self.st) - 1, 0, -1):
            if self.st[i].tag == t:
                del self.st[i:]
                break
        if t in _BREAK:
            self.st[-1].ch.append("\n")

    def handle_data(self, d):
        if not self.skip:
            self.st[-1].ch.append(re.sub(r"[ \t\r\n\xa0\u200b]+", " ", d))


def _text(n) -> str:
    return n if isinstance(n, str) else "".join(_text(c) for c in n.ch)


def marks(s: str) -> str:
    """KAP'ın soru işaretine çevirdiği kesme, tırnak ve çizgiler (tr.mend), satır satır; bağlantı içeren metne dokunulmaz."""
    if "?" not in s or "://" in s or "www." in s:
        return s
    return "\n".join(tr.mend(x) for x in s.split("\n"))


_LOWER = {"VE": "ve", "İLE": "ile", "OF": "of", "AND": "and", "THE": "the", "FOR": "for", "DE": "de", "İŞ": "İş"}
_KEEP = {"GYO", "GSYO", "GMYO", "ING", "TEB", "BBVA", "ABD", "USA", "LLC", "PLC", "LLP", "OYAK", "TMSF", "SICAV", "UCITS", "ETF", "BIST", "TFI", "RE", "PIE", "UBS"}
_ALIEN = re.compile(r"[QWX]|[AEIİOÖUÜ]{2}|I[^\W\d_]*[EÖÜ]|[EÖÜ][^\W\d_]*I|ING|TH|SCH|CK|PH")


def pretty(s: str) -> str:
    """TÜMÜ BÜYÜK yazılmış kişi ya da şirket adını başlık biçimine çevirir; kısaltmalar kalır. Yabancı adda I, ı değil i olur."""
    s = re.sub(r"(?<=\w )Of(?= \w)", "of", re.sub(r"\s+", " ", s or "").strip())            # KAP aynı kurumu Bank Of America ve Bank of America diye yazıyor
    up = sum(1 for x in s if x.isupper())
    if len(s) < 5 or up < 0.8 * sum(1 for x in s if x.isalpha()):
        return s
    plain = not re.search("[ÇĞİÖŞÜ]", re.sub(r"A\.? ?Ş\.?$", "", s))                 # Türkçe harfsiz yazılmış: I'nın ı mı i mi olduğu sesten çıkarılır
    alien = plain and bool(_ALIEN.search(s))

    def one(m):
        w = m.group(0)
        if w in _LOWER:
            return _LOWER[w] if m.start() or w == "İŞ" else w[0] + tr.lower(w[1:])
        if len(w) < 3 or w in _KEEP or w != tr.upper(w) or not re.search("[AEIİOÖUÜY]", w):
            return w
        i = alien or re.search("[QWX]|ING$|SCH|CK|TION|^INT", w) or plain and re.search("I[^\\W\\d_]*[EÖÜ]|[EÖÜ][^\\W\\d_]*I", w)
        return w[0] + tr.lower(w[1:].replace("I", "İ") if i else w[1:])
    return re.sub(r"[^\W\d_]+", one, s)


def _clean(s: str) -> str:
    s = marks("\n".join(re.sub(r" +", " ", x).strip() for x in s.split("\n")))
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return re.sub(r"^([^()\n]{2,60}) \((?:Yes|No|Other|Total|None|Cash|Customer|Supplier|Domestic|Foreign|Real Estate|Exist|Does Not Exist|Available|Not Available)\)$", r"\1", s)


def _has(n: _Node, rx) -> bool:
    return any(isinstance(c, _Node) and (rx.search(c.cls) is not None or _has(c, rx)) for c in n.ch)


def _leaf_rows(n: _Node, tab: Optional[_Node] = None):
    """İçinde başka tablo olmayan satırlar ve bağlı oldukları tablo."""
    for c in n.ch:
        if not isinstance(c, _Node):
            continue
        if c.tag == "table":
            if "taxonomy-title-panel" not in c.cls:
                yield from _leaf_rows(c, c)
        elif c.tag == "tr":
            sub = list(_leaf_rows(c, tab))
            if sub:
                yield from sub
            else:
                yield c, tab
        else:
            yield from _leaf_rows(c, tab)


_TITLE = re.compile(r"bgGreen|txtWhite|abstract-title")
_BOLD = re.compile(r"\bbold\b")


def blocks(html: str, limit: int = 700) -> Tuple[List[dict], bool]:
    """Gövdenin blokları: {"t": "h"|"p", "x": metin} · {"t": "kv", "x": [[ad, değer]]} · {"t": "tb", "h": [başlıklar], "x": [[hücreler]]}.
    İkinci değer: satır sınırına takılıp kısaltıldı mı."""
    p = _Dom()
    p.feed(html)
    p.close()
    out: List[dict] = []
    head: List[str] = []
    n, last, cut = 0, None, False

    def put(kind: str, v, h=None) -> None:
        if kind == "kv" and out and out[-1]["t"] == "kv":
            out[-1]["x"].append(v)
        elif kind == "tb" and out and out[-1]["t"] == "tb" and out[-1]["h"] == h:
            out[-1]["x"].append(v)
        elif kind == "tb":
            out.append({"t": "tb", "h": h, "x": [v] if v else []})
        else:
            out.append({"t": kind, "x": [v] if kind == "kv" else v})

    for r, tab in _leaf_rows(p.root):
        tds = [c for c in r.ch if isinstance(c, _Node) and c.tag in ("td", "th")]
        cells = [_clean(_text(c)) for c in tds]
        full = [c for c in cells if c]
        if not full:
            continue
        n += 1
        if n > limit:
            cut = True
            break
        k = r.cls
        new, last = tab is not last, tab
        while len(cells) > 1 and not cells[-1] and ("new-type-row" in k or "with-plus-row" in k):
            cells.pop()                                  # satır ekleme düğmesinin boş hücresi
        if "abstract-row" in k or len(full) == 1 and len(cells) == 1 and (_TITLE.search(tds[0].cls) or _has(tds[0], _TITLE)):
            if "hidden" not in k:
                put("h", full[0])
        elif "with-plus-row" in k or tds and all("header" in c.cls for c in tds if _text(c).strip()):
            wide = [t for c, t in zip(tds, [_clean(_text(c)) for c in tds]) for _ in range(c.span)] if any(c.span > 1 for c in tds) else cells
            if head and not new and len(wide) >= len(head) > 1 and "with-plus-row" not in k:      # iki katlı başlık
                pad = [""] * (len(wide) - len(head)) + head
                wide = [" · ".join(x for x in (a.replace("\n", " "), b) if x) for a, b in zip(pad, wide)]
            head = wide
        elif "new-type-row" in k:
            put("tb", cells, head)
        elif "txtCenter" in k:
            if new or "th" in k.split():
                head = cells
            else:
                put("tb", cells, head)
        elif len(cells) > 2 and new and not any(num(c) is not None or day(c) for c in full):       # biçimsiz tablonun ilk satırı başlıktır
            head = cells
        elif len(cells) == 1:
            put("h" if _has(tds[0], _BOLD) and len(full[0]) < 140 else "p", full[0])
        elif len(cells) == 2:
            put("kv", cells)
        else:
            h = head
            if len(h) > len(cells) and not any(h[:len(h) - len(cells) + 1]):      # etiket başlıkta birden çok sütun kaplar
                h = h[len(h) - len(cells):]
            put("tb", cells, [""] + h if len(h) == len(cells) - 1 else h if len(h) == len(cells) else [])
    if not out:
        t = _clean(_text(p.root))
        out = [{"t": "p", "x": t}] if t else []
    return out, cut


def _codes(s: str) -> List[str]:
    return [c for c in re.split(r"[\[\],;\s]+", s or "") if re.match(r"^[A-Z0-9]{2,8}$", c)]


def tidy(bs: List[dict], subject: str = "") -> Tuple[List[dict], dict]:
    """Tekrarlanan künye satırlarını, boş başlıkları ve kalıp hukuk metnini ayıklar. Dönen ikinci değer: künyeden çıkanlar."""
    info: dict = {"flags": [], "related": [], "funds": [], "summary": ""}
    out: List[dict] = []
    for b in bs:
        if b["t"] == "kv":
            keep = []
            for k, v in b["x"]:
                f = tr.fold(k)
                flag = next((n for a, n in FLAGS if a in f), None)
                if flag:
                    if tr.fold(v).startswith("evet"):
                        info["flags"].append(flag)
                elif f == "ilgili sirketler":
                    info["related"] += _codes(v)
                elif f == "ilgili fonlar":
                    info["funds"] += _codes(v)
                elif f == "ozet bilgi":
                    info["summary"] = v
                elif f in ("turkce", "ingilizce") or v in ("", "-", ".") and "daha once yapilan aciklama" in f:
                    continue
                elif len(v) > 260 or f in ("aciklama", "aciklamalar"):
                    if keep:
                        out.append({"t": "kv", "x": keep})
                        keep = []
                    out += [{"t": "h", "x": k}, {"t": "p", "x": v}]
                else:
                    keep.append([k, v])
            if keep:
                out.append({"t": "kv", "x": keep})
        elif b["t"] == "p":
            x = _LEGAL.sub("", b["x"]).strip()
            if x and tr.fold(x) not in ("turkce", "ingilizce"):
                out.append({"t": "p", "x": x})
        elif b["t"] == "h":
            if tr.fold(b["x"]) not in (tr.fold(subject), "bildirim icerigi", "turkce"):
                out.append(b)
        else:
            out.append(b)
    out = [b for b, nx in zip(out, out[1:] + [{"t": "h"}]) if not (b["t"] == "h" and nx["t"] == "h")]       # altı boş başlık
    return out, info


def decode(x: dict) -> dict:
    """KAP'ın bildirim yanıtından ekranların kullandığı kayıt."""
    b, e = x["disclosure"]["disclosureBasic"], x["disclosure"].get("disclosureDetail") or {}
    bs, cut = blocks("".join(x.get("disclosureBody") or []))
    bs, info = tidy(bs, b.get("title") or "")
    ts = (b.get("publishDate") or "").replace(".", "-", 2)
    files, seen = [], set()
    for f in x.get("attachments") or []:
        k = (f.get("fileName"), f.get("objId"))
        if f.get("objId") and k not in seen:
            seen.add(k)
            files.append({"id": f["objId"], "name": f.get("fileName") or "Ek", "ext": (f.get("fileExtension") or "").lower()})
    out = {"v": VER, "idx": int(b["disclosureIndex"]), "ts": ts, "title": b.get("companyTitle") or "", "subject": b.get("title") or "", "summary": marks((b.get("summary") or info["summary"] or "").strip()),
           "cls": b.get("disclosureClass") or "", "typ": b.get("disclosureType") or "", "codes": _codes(b.get("stockCode")), "related": list(dict.fromkeys(_codes(b.get("relatedStocks")) + info["related"])),
           "funds": info["funds"], "flags": info["flags"], "late": bool(b.get("isLate")), "year": b.get("year"), "period": b.get("donem"), "member": e.get("memberType") or "",
           "body": bs, "cut": cut, "files": files}
    if e.get("opinion") or e.get("opinionMemberTitle"):
        d = _Dom()
        d.feed(e.get("opinion") or "")
        out["audit"] = {"firm": e.get("opinionMemberTitle") or "", "text": _clean(_text(d.root))[:9000]}
    if e.get("ftNiteligi"):
        out["scope"] = "Konsolide" if e["ftNiteligi"] == "CS" else "Konsolide olmayan"
    return out


# --- PDF metni -----------------------------------------------------------------------------------------------
# KAP eklerindeki formlar metin tabanlı PDF'tir. Yalnız standart kitaplıkla okunur: nesneler, sıkıştırılmış akışlar, yazı tipi
# eşlemeleri ve genişlikleri. Parçalar konumlarına göre satıra, aradaki boşluğa göre hücreye ayrılır. Taranmış belgede metin yoktur.
LIMIT = 12_000_000          # açılmış akış için üst sınır; bozuk ya da kötü niyetli dosya belleği doldurmasın
_OBJ = re.compile(rb"(?<!\d)(\d{1,7})\s+\d{1,5}\s+obj\b")
_TOK = re.compile(rb"\s*(?:(\()|(<<|>>|\[|\])|<([0-9A-Fa-f\s]*)>|(/[^\s/\[\]()<>{}%]*)|([-+]?(?:\d+\.?\d*|\.\d+))|([A-Za-z'\"][A-Za-z0-9*'\"]*)|(%[^\r\n]*)|(.))", re.S)


def _stream(o: bytes) -> bytes:
    m = re.search(rb"stream\r?\n", o)
    if not m:
        return b""
    head, d = o[:m.start()], o[m.end():]
    e = d.rfind(b"endstream")
    d = d[:e] if e >= 0 else d
    if b"/ASCII85Decode" in head:
        z = d.strip()
        z = z[:z.find(b"~>")] if b"~>" in z else z
        try:
            d = base64.a85decode(z, ignorechars=b" \t\n\r\v\x00")
        except ValueError:
            return b""
    if b"/FlateDecode" in head:
        try:
            return zlib.decompressobj().decompress(d, LIMIT)
        except zlib.error:
            return b""
    return b"" if b"/Filter" in head and b"/ASCII85Decode" not in head else d[:LIMIT]


def _objects(b: bytes) -> Dict[int, bytes]:
    out: Dict[int, bytes] = {}
    ms = list(_OBJ.finditer(b))
    for m, n in zip(ms, ms[1:] + [None]):
        x = b[m.end():n.start() if n else len(b)]
        e = x.rfind(b"endobj")
        out[int(m.group(1))] = x[:e] if e >= 0 else x
    for v in list(out.values()):
        if b"/ObjStm" not in v[:400]:
            continue
        d, a, f = _stream(v), re.search(rb"/N\s+(\d+)", v), re.search(rb"/First\s+(\d+)", v)
        if not d or not a or not f:
            continue
        first, h = int(f.group(1)), d[:int(f.group(1))].split()
        k = [(int(h[i]), int(h[i + 1])) for i in range(0, min(len(h), 2 * int(a.group(1))) - 1, 2)]
        for i, (num, at) in enumerate(k):
            out.setdefault(num, d[first + at:first + k[i + 1][1] if i + 1 < len(k) else len(d)])
    return out


def _uni(h: bytes) -> str:
    return bytes.fromhex(h.decode()).decode("utf-16-be", "ignore")


def _cmap(d: bytes) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for blk in re.findall(rb"beginbfchar(.*?)endbfchar", d, re.S):
        for a, b in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            out[int(a, 16)] = _uni(b)
    for blk in re.findall(rb"beginbfrange(.*?)endbfrange", d, re.S):
        for a, b, c in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", blk):
            lo, hi = int(a, 16), min(int(b, 16), int(a, 16) + 65535)
            if c[:1] == b"<":
                n, base = len(c) // 2 - 1, int(c[1:-1], 16)
                for i in range(lo, hi + 1):
                    out[i] = (base + i - lo).to_bytes(max(n, 2) + 2, "big").decode("utf-16-be", "ignore").lstrip("\0")
            else:
                for i, x in enumerate(re.findall(rb"<([0-9A-Fa-f]+)>", c)):
                    out[lo + i] = _uni(x)
    return out


_GLYPH = {**dict(zip(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"), "0123456789")), "space": " ", "period": ".", "comma": ",", "hyphen": "-", "minus": "-", "endash": "-", "slash": "/",
          "colon": ":", "semicolon": ";", "percent": "%", "parenleft": "(", "parenright": ")", "plus": "+", "underscore": "_", "ampersand": "&", "quotesingle": "'", "quoteright": "'", "bullet": "•",
          "Idot": "İ", "Idotaccent": "İ", "idotless": "ı", "dotlessi": "ı", "Gbreve": "Ğ", "gbreve": "ğ", "Scedilla": "Ş", "scedilla": "ş", "Ccedilla": "Ç", "ccedilla": "ç",
          "Odieresis": "Ö", "odieresis": "ö", "Udieresis": "Ü", "udieresis": "ü"}


def _names(d: bytes) -> Dict[int, str]:
    """Kodlamanın farkları: harfler adlarıyla yazılmışsa (/R/a/p/o/r/space) karşılıkları."""
    out: Dict[int, str] = {}
    m, at = re.search(rb"/Differences\s*\[([^\]]*)\]", d), 0
    for n, g in re.findall(rb"(\d+)|/([^\s/\[\]]+)", m.group(1) if m else b""):
        if n:
            at = int(n)
            continue
        g = g.decode("latin-1")
        c = _GLYPH.get(g) or (g if len(g) == 1 else "")
        if c:
            out[at] = c
        at += 1
    return out


class _Font:
    """Kod → harf ve kod → genişlik (yazı boyunun binde biri)."""

    def __init__(self, O: Dict[int, bytes], f: bytes):
        ref = lambda k, src=f: next((O.get(int(m.group(1)), b"") for m in [re.search(k + rb"\s+(\d+)\s+\d+\s+R", src)] if m), b"")
        self.two = b"/Type0" in f
        self.map = {**({} if self.two else _names(ref(rb"/Encoding") or f)), **_cmap(_stream(ref(rb"/ToUnicode")))}
        self.w: Dict[int, float] = {}
        self.dw = 500.0
        if self.two:
            d = re.search(rb"/DescendantFonts\s*\[?\s*(\d+)\s+\d+\s+R", f)
            x = O.get(int(d.group(1)), b"") if d else f            # alt yazı tipi ayrı nesne değilse sözlüğün içindedir
            if x.strip()[:1] == b"[":
                y = re.search(rb"(\d+)\s+\d+\s+R", x)
                x = O.get(int(y.group(1)), b"") if y else b""
            m = re.search(rb"/DW\s+([\d.]+)", x)
            self.dw = float(m.group(1)) if m else 1000.0
            m = re.search(rb"/W\s*\[(.*)\]", x, re.S)
            body = m.group(1) if m else ref(rb"/W", x)
            t = re.findall(rb"\[[^\]]*\]|[\d.]+", body.strip()[1:] if body.strip()[:1] == b"[" and not m else body)
            i = 0
            while i + 1 < len(t):
                if t[i + 1][:1] == b"[":
                    for j, w in enumerate(t[i + 1][1:-1].split()):
                        self.w[int(float(t[i])) + j] = float(w)
                    i += 2
                elif i + 2 < len(t) and t[i][:1] != b"[" and t[i + 2][:1] != b"[":
                    for j in range(int(float(t[i])), min(int(float(t[i + 1])), int(float(t[i])) + 9999) + 1):
                        self.w[j] = float(t[i + 2])
                    i += 3
                else:
                    i += 1
        else:
            a, m = re.search(rb"/FirstChar\s+(\d+)", f), re.search(rb"/Widths\s*\[([^\]]*)\]", f)
            body = m.group(1) if m else ref(rb"/Widths").strip().strip(b"[]")
            if a and body:
                self.w = {int(a.group(1)) + i: float(x) for i, x in enumerate(re.findall(rb"[\d.]+", body))}

    def read(self, raw: bytes) -> Tuple[str, float]:
        cs = [raw[i] * 256 + raw[i + 1] for i in range(0, len(raw) - 1, 2)] if self.two else list(raw)
        ch = lambda c: self.map.get(c) if c in self.map else "" if self.two else bytes([c]).decode("cp1254", "replace")
        return "".join(ch(c) for c in cs), sum(self.w.get(c, self.dw) for c in cs) / 1000


def _literal(d: bytes, i: int) -> Tuple[bytes, int]:
    """Parantezli dizgi; i açılış parantezinin sonrası."""
    out, depth, n = bytearray(), 1, len(d)
    while i < n:
        c = d[i]
        if c == 92 and i + 1 < n:
            m = re.match(rb"[0-7]{1,3}", d[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 255)
                i += 1 + len(m.group(0))
                continue
            x = d[i + 1]
            if x not in (10, 13):
                out.append({110: 10, 114: 13, 116: 9, 98: 8, 102: 12}.get(x, x))
            i += 2
            continue
        if c == 40:
            depth += 1
        elif c == 41:
            depth -= 1
            if not depth:
                return bytes(out), i + 1
        out.append(c)
        i += 1
    return bytes(out), i


def _mul(a, b):
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3], a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _page(O: Dict[int, bytes], pg: bytes, taban: Optional[tuple] = None, derin: int = 0) -> List[Tuple[float, float, float, float, str]]:
    """Sayfadaki yazı parçaları: (y, x, bitiş x, boy, metin). taban: sayfanın içine çizilen parçanın (Form) sayfadaki yeri; tablosu böyle gömülü raporlar var."""
    m = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", pg) if not derin else None
    d = _stream(pg) if derin else b"\n".join(_stream(O.get(int(x), b"")) for x in re.findall(rb"(\d+)\s+\d+\s+R", m.group(1))) if m else b""
    res, up = pg, 0
    while b"/Resources" not in res and up < 8:                  # kaynaklar üst düğümden miras kalabilir
        p = re.search(rb"/Parent\s+(\d+)", res)
        res, up = O.get(int(p.group(1)), b"") if p else b"", up + 1
    r = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", res)
    res = O.get(int(r.group(1)), b"") if r else res
    f = re.search(rb"/Font\s*(<<.*?>>|\d+\s+\d+\s+R)", res, re.S)
    fd = f.group(1) if f else b""
    fd = O.get(int(fd.split()[0]), b"") if fd and fd[:1] != b"<" else fd
    fonts = {k: _Font(O, O.get(int(n), b"")) for k, n in re.findall(rb"/([^\s/<>]+)\s+(\d+)\s+\d+\s+R", fd)}
    f = re.search(rb"/XObject\s*(<<.*?>>|\d+\s+\d+\s+R)", res, re.S) if derin < 3 else None
    xd = f.group(1) if f else b""
    ek = {k.decode("latin-1"): int(n) for k, n in re.findall(rb"/([^\s/<>]+)\s+(\d+)\s+\d+\s+R", O.get(int(xd.split()[0]), b"") if xd and xd[:1] != b"<" else xd)}
    I = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    ctm, stack, tm, lm, lead, size, cs, ws, hz = taban or I, [], I, I, 0.0, 10.0, 0.0, 0.0, 1.0
    font: Optional[_Font] = None
    out, args, arr = [], [], None
    i, n = 0, min(len(d), LIMIT)

    def show(raw: bytes) -> None:
        nonlocal tm
        if font is None:
            return
        s, w = font.read(raw)
        w = (w * size + cs * len(s) + ws * s.count(" ")) * hz
        a, b = _mul(tm, ctm), _mul((1, 0, 0, 1, w, 0), _mul(tm, ctm))
        if s.strip():
            out.append((a[5], a[4], b[4], size * (abs(a[3]) or abs(a[1]) or 1), s))
        tm = _mul((1, 0, 0, 1, w, 0), tm)

    while i < n and len(out) < 80_000:                          # harf harf yazılmış sayfada 25 bin parça olabiliyor
        m = _TOK.match(d, i)
        if not m:
            break
        i = m.end()
        if m.group(1):
            v, i = _literal(d, i)
            (arr if arr is not None else args).append(v)
        elif m.group(2):
            if m.group(2) == b"[":
                arr = []
            elif m.group(2) == b"]" and arr is not None:
                args.append(arr)
                arr = None
        elif m.group(3) is not None:
            h = re.sub(rb"\s", b"", m.group(3))
            (arr if arr is not None else args).append(bytes.fromhex((h + b"0" * (len(h) % 2)).decode()))
        elif m.group(4):
            args.append(m.group(4)[1:].decode("latin-1"))
        elif m.group(5):
            (arr if arr is not None else args).append(float(m.group(5)))
        elif m.group(6):
            op, a = m.group(6), args
            args = []
            try:
                if op == b"q":
                    stack.append(ctm)
                elif op == b"Q":
                    ctm = stack.pop() if stack else taban or I
                elif op == b"cm":
                    ctm = _mul(tuple(a[-6:]), ctm)
                elif op == b"BT":
                    tm = lm = I
                elif op == b"Tf":
                    font, size = fonts.get(a[-2].encode("latin-1")), a[-1]
                elif op == b"Tc":
                    cs = a[-1]
                elif op == b"Tw":
                    ws = a[-1]
                elif op == b"Tz":
                    hz = a[-1] / 100
                elif op == b"TL":
                    lead = a[-1]
                elif op in (b"Td", b"TD"):
                    lead = -a[-1] if op == b"TD" else lead
                    tm = lm = _mul((1, 0, 0, 1, a[-2], a[-1]), lm)
                elif op == b"Tm":
                    tm = lm = tuple(a[-6:])
                elif op == b"T*":
                    tm = lm = _mul((1, 0, 0, 1, 0, -lead), lm)
                elif op in (b"Tj", b"'", b'"'):
                    if op != b"Tj":
                        tm = lm = _mul((1, 0, 0, 1, 0, -lead), lm)
                    show(a[-1])
                elif op == b"TJ":
                    for q in a[-1]:
                        if isinstance(q, bytes):
                            show(q)
                        else:
                            tm = _mul((1, 0, 0, 1, -q / 1000 * size * hz, 0), tm)
                elif op == b"Do" and a[-1] in ek:
                    x = O.get(ek[a[-1]], b"")
                    if re.search(rb"/Subtype\s*/Form\b", x[:4000]):
                        q = re.search(rb"/Matrix\s*\[([^\]]*)\]", x[:4000])
                        k = tuple(float(v) for v in q.group(1).split()) if q else I
                        out += _page(O, x, _mul(k, ctm) if len(k) == 6 else ctm, derin + 1)
                elif op == b"ID":                               # sayfa içi resim: ikili veri atlanır
                    e = d.find(b"EI", i)
                    i = e + 2 if e > 0 else n
            except (IndexError, ValueError, TypeError, AttributeError):
                pass
    return out


def pdf_pages(b: bytes) -> Iterator[List[Tuple[float, float, float, float, str]]]:
    """Sayfa sayfa yazı parçaları, belgenin kendi sayfa sırasıyla; tabloyu konumlarından kuran okuyucular (fon raporları) için."""
    at = b.find(b"%PDF")
    O = _objects(b[at:]) if at >= 0 else {}
    todo, seen, left = [k for k in sorted(O) if re.search(rb"/Type\s*/Catalog\b", O[k])], set(), []
    todo = [int(m.group(1)) for m in (re.search(rb"/Pages\s+(\d+)", O[k]) for k in todo) if m]
    while todo:                                                # ağaç soldan sağa gezilir; bozuk belgede dönüp durmasın
        k = todo.pop(0)
        if k in seen or k not in O:
            continue
        seen.add(k)
        m = re.search(rb"/Kids\s*\[([^\]]*)\]", O[k])
        if m:
            todo = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", m.group(1))] + todo
        elif re.search(rb"/Type\s*/Page\b(?!s)", O[k]):
            left.append(k)
    for k in left or [k for k in sorted(O) if re.search(rb"/Type\s*/Page\b(?!s)", O[k])]:
        yield _page(O, O[k])


def pdf_lines(b: bytes, pages: int = 6) -> List[List[str]]:
    """Belgenin satırları; her satır hücrelere ayrılmış."""
    at = b.find(b"%PDF")
    if at < 0:
        return []
    O = _objects(b[at:])
    out: List[List[str]] = []
    for k in [k for k in sorted(O) if re.search(rb"/Type\s*/Page\b(?!s)", O[k])][:pages]:
        rows: List[list] = []
        for p in sorted(_page(O, O[k]), key=lambda q: -q[0]):
            r = next((r for r in rows[-6:] if abs(r[0] - p[0]) <= 0.35 * max(p[3], 4)), None)
            if r is None:
                rows.append([p[0], [p]])
            else:
                r[1].append(p)
        for _, ps in rows:
            cells, end, size = [""], None, 10.0
            for _, x, x2, size, s in sorted(ps, key=lambda q: q[1]):
                gap = 0 if end is None else x - end
                if end is not None and gap > 0.75 * size:
                    cells.append("")
                elif end is not None and gap > 0.12 * size and not cells[-1].endswith(" ") and not s.startswith(" "):
                    cells[-1] += " "
                cells[-1] += s
                end = x2 if end is None else max(end, x2)
            cells = [re.sub(r"\s+", " ", c).strip() for c in cells]
            if any(cells):
                out.append([c for c in cells if c])
    return out


# --- işlemler ------------------------------------------------------------------------------------------------
SUBJECTS = {"Payların Geri Alınmasına İlişkin Bildirim": "geri", "Geri Alınan Payların Elden Çıkarılması": "satis", "Pay Alım Satım Bildirimi": "islem",
            "Fon Kurucusu Tarafından Yapılan Pay Alım Satım Bildirimi": "islem"}
ROLES = {"sirket": "Şirketin kendisi", "yonetici": "Yönetici", "ortak": "Ortak", "yabanci": "Yabancı kurum", "kurum": "Fon ve portföy şirketi"}
_FOREIGN = re.compile(r"\b(bank of america|merrill|norges|goldman|jp ?morgan|j\.p\.|citigroup|citibank|hsbc|ubs|barclays|blackrock|vanguard|societe|bnp|morgan stanley|deutsche|credit suisse|wellington"
                      r"|fidelity|qatar|kuwait|abu dhabi|limited|ltd|llc|llp|inc|plc|corp|corporation|gmbh|sarl|s\.a\.r?\.?l?\.?|n\.v\.|b\.v\.|ag|international|fund|funds|capital partners|master)\b")
_FUND = re.compile(r"portfoy|emeklilik|yatirim fon|fon kurucu")
_YERLI = re.compile(r"\ba\. ?s\b|anonim sirket|limited sirket|\bsirketi$|\bsti\b|sanayi ve ti|kooperatifi|mudur\w*lugu\b|kurumu\b|vakfi\b|belediyesi|dernegi|birligi\b")          # Türkiye'deki tüzel kişi: "… Limited Şirketi", "AG Girişim Holding A.Ş.", "… Kooperatifi"
_POST = re.compile(r"(?i)(yönetim kurulu (?:başkan(?:ı|ımız)?(?: ve genel müdür\w*| ve icra\w*)?(?: yardımcı\w*| vekil\w*)?|üye\w*)|genel müdür(?: yardımcı\w*)?|icra (?:kurulu )?başkan\w*|murahhas \w+|direktör\w*|koordinatör\w*|yönetici\w*)")
_CAP = r"[A-ZÇĞİÖŞÜ][\w&.\-]*"
_NAME = rf"({_CAP}(?:\s+(?:ve\s+|Ve\s+|and\s+|of\s+|Of\s+|&\s+)?{_CAP}){{1,11}})"
_WHO = [re.compile(p) for p in (rf"(?:Sayın|Sn\.)\s+{_NAME}", rf"{_NAME}\s+olarak\b", rf"(?i:orta(?:ğı|ğımız|klarımızdan|klarından|ğımız olan|ğı olan))\s+{_NAME}",
                                rf"(?i:başkanı|başkanımız|üyesi|üyemiz|üyelerinden|yardımcısı|vekili|müdürü|müdürümüz)\s+{_NAME}", rf"{_NAME}(?:'?\s*\([^)]*\))?\s+tarafından", rf"{_NAME}['’](?:nin|nın|nun|nün|in|ın|un|ün|den|dan|nden|ndan)\b")]
_ROLEWORD = {"sirketimiz", "sirketin", "sirket", "ortagimiz", "ortagi", "hakim", "yonetim", "kurulu", "baskani", "baskanimiz", "baskan", "uyesi", "uyemiz", "yardimcisi", "vekili", "genel", "muduru", "mudur", "icra", "sayin",
             "sn.", "ve", "sermaye", "piyasasi", "ozel", "durumlar", "tebligi", "borsa", "istanbul", "a.s.", "bu", "pay", "kamuyu", "aydinlatma", "platformu", "murahhas", "aza", "kurucu"}
_NUM = r"(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
_RANGE = re.compile(rf"{_NUM}\s*(?:TL)?\s*(?:-|–|ile|ila|ve)\s*{_NUM}\s*(?:TL)?\s*(?:arası|(?:pay )?(?:fiyat)?\s*aralı)", re.I)
_AVG = re.compile(rf"ortalama(?:sı)?\s*(?:fiyat\w*\s*)?:?\s*{_NUM}\s*(?:TL)?|{_NUM}\s*(?:TL)?\s*(?:ağırlıklı\s*)?(?:ortalama\s*fiyat|fiyat\s*ortalama)", re.I)
_SINGLE = re.compile(rf"{_NUM}\s*-?(?:TL)?\.?\s*(?:birim\s*)?(?:pay\s*)?fiyat|{_NUM}\s*(?:TL)?\s*['’](?:den|dan|ten|tan)\b", re.I)


def kind_of(subject: str, cls: str = "") -> str:
    k = SUBJECTS.get((subject or "").strip(), "")
    return "mkk" if k == "islem" and cls in ("DKB", "DUY") else k


def price_in(text: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Açıklama metnindeki işlem fiyatı: (en düşük, en yüksek, ortalama)"""
    t = re.sub(r"\s+", " ", text or "")
    r, a = _RANGE.search(t), _AVG.search(t)
    lo, hi = (num(r.group(1)), num(r.group(2))) if r else (None, None)
    if lo and hi and (lo > hi or hi > 3 * lo):
        lo = hi = None
    avg = num(a.group(1) or a.group(2)) if a else None
    if avg is None and not r:
        s = _SINGLE.search(t)
        avg = num(s.group(1) or s.group(2)) if s else None
    if avg and lo and hi and not lo * 0.98 <= avg <= hi * 1.02:
        avg = None
    return lo, hi, avg or (lo if lo and lo == hi else None)


def _strip(name: str) -> str:
    w = name.split()
    while w and (tr.fold(w[0]) in _ROLEWORD or re.match(r"^\d", w[0])):
        w.pop(0)
    while w and tr.fold(w[-1]) in _ROLEWORD - {"a.s."}:
        w.pop()
    s = " ".join(w).rstrip(".,")
    return s + "." if s.endswith("A.Ş") else s


def who_in(text: str, own: str = "") -> str:
    """Şirketin kendi payındaki işlemi yapan ortağın ya da yöneticinin adı, açıklama metninden. own: bildirimi yapan şirket, ortak sayılmaz."""
    t, k = re.sub(r"\s+", " ", text or ""), key_of(own)
    for rx in _WHO:
        for m in rx.finditer(t[:1500]):
            s = _strip(m.group(1))
            if len(s.split()) >= 2 and len(s) < 90 and not (k and (key_of(s) in k or k in key_of(s))):
                return s
    return ""


_QTY = re.compile(rf"{_NUM}\s*(?:-?TL\s*(?:toplam\s*)?nominal|adet)", re.I)


def from_text(text: str, d: int, own: str = "") -> List[dict]:
    """Tablosuz bildirim: her cümleden kim, kaç pay, alış mı satış mı. Birden çok yöneticinin işlemi böyle bildirilir."""
    out = []
    for p in re.split(r"\n+|(?<=[a-zçğıöşü])(?<!\bSn)\.\s+(?=[A-ZÇĞİÖŞÜ0-9])", text or ""):
        f, q = tr.fold(p), _QTY.search(p)
        buy, sell = re.search(r"\bali[ms]\b|satin al|alis islem|alim islem", f), re.search(r"\bsati[ms]\b|satis islem|satim islem|satil", f)
        who = who_in(p, own)
        n = num(q.group(1)) if q else None
        if not (n and who and bool(buy) != bool(sell)):
            continue
        lo, hi, avg = price_in(p)
        m = _POST.search(p)
        post = m.group(1) if m else next(iter(re.findall(r"\b(?:CEO|CFO|COO)\b", p)), "")
        out.append({"d": day(p) or d, "b": n if buy else 0.0, "s": n if sell else 0.0, "p0": lo, "p1": hi, "px": avg, "who": who, "post": post, "role": role_of(who, p, post), "txt": 1})
    return out


_FIRM = re.compile(r"\ba\.? ?s\b\.?|\ba\.o\b|holding|limited|\bltd\b|\bs\.? ?[lar]\b\.?$|\bllc\b|\bplc\b|\bgmbh\b|\bn\.?v\b|\bb\.?v\b|\binc\b|\bcorp|\bag\b|\bvakf|\bsirket|\bs\.p\.a")


def role_of(who: str, text: str = "", post: str = "", member: str = "") -> str:
    f = tr.fold(who)
    if _FUND.search(f) or member in ("FK", "PYS"):
        return "kurum"
    if _YERLI.search(f):                                 # formdaki görev ("Muhasebe Müdürü") imzalayanındır, kuruluşu yönetici yapmaz
        return "ortak"
    if _FOREIGN.search(f):
        return "yabanci"
    if post.strip(" -:") and not re.search(r"ortak|ortag|hissedar|pay sahibi", tr.fold(post)) or _POST.search(text or ""):
        return "yonetici"
    return "ortak"


def _col(h: str) -> str:
    f = tr.fold(h)
    if "islem tarihi" in f or "islemin tarihi" in f:
        return "d"
    if f.startswith("alim islemine") or f.startswith("alis islemine"):
        return "b"
    if f.startswith("satim islemine") or f.startswith("satis islemine"):
        return "s"
    if f.startswith("islemlerin net"):
        return "n"
    if f.startswith("sahip olunan"):
        end, vote = "gun sonu" in f, f.startswith("sahip olunan oy")
        return ("zv" if end else "av") if vote else ("zp" if end else "ap") if "oran" in f else ("z" if end else "a")
    if f.startswith("isleme konu pay") and "nominal" in f:
        return "q"
    if f.startswith("isleme konu pay") and "sermaye" in f or f.startswith("sermayeye orani"):
        return "pc"
    if f.startswith("isleme konu pay"):
        return "code"
    if f.startswith("islem fiyati"):
        return "px"
    if f.startswith("islemin niteligi"):
        return "side"
    if "daha once geri alinan" in f:
        return "prev"
    if f.startswith("kalan pay"):
        return "zp"
    if "kazanc" in f and "kayip" in f:
        return "gain"
    return ""


def _tables(x: dict, need: Iterable[str]) -> List[Tuple[List[str], List[List[str]]]]:
    out = []
    for b in x.get("body") or []:
        if b["t"] == "tb" and b["h"]:
            cs = [_col(h) for h in b["h"]]
            if all(k in cs for k in need):
                out.append((cs, b["x"]))
    return out


def _labels(x: dict) -> Dict[str, str]:
    return {tr.fold(k): v for b in x.get("body") or [] if b["t"] == "kv" for k, v in b["x"]}


def _body_text(x: dict) -> str:
    ps = [b["x"] for b in x.get("body") or [] if b["t"] == "p"]
    return max(ps, key=len) if ps else ""


def _equity(codes: Iterable[str]) -> List[str]:
    return [c for c in dict.fromkeys(codes) if c and inst.get("EQ:" + c)]


def _balanced(r: dict) -> bool:
    """Gün başı + alış − satış = gün sonu mu."""
    if r.get("a") is None or r.get("z") is None:
        return True
    t = (r.get("b") or 0) - (r.get("s") or 0)
    return abs(r["a"] + t - r["z"]) <= max(2, 0.002 * max(abs(t), 1))


def _spill(lines: List[List[str]], i: int) -> List[List[str]]:
    """Tablo satırının olası okunuşları. Dar sütunda uzun sayı bölünür: üst satırda "256.500.479,", alt satırda "17"; parçalar yerine konur."""
    c, a, b = lines[i][1:], lines[i - 1] if i else [], lines[i + 1] if i + 1 < len(lines) else []
    if not a or len(a) != len(b) or not all(re.match(r"^[\d.]+[.,]$", x) for x in a) or not all(re.match(r"^\d{1,4}$", x) for x in b):
        return [c]
    w = [x + y for x, y in zip(a, b)]
    return [c[:k] + w + c[k:] for k in (3, 2, 4)]


def _form(lines: List[List[str]]) -> Tuple[List[dict], Dict[str, str], str]:
    """MKK'nın ekindeki form: işlem satırları, etiketler ve metin. Sütun sayısı değişse de denge denklemiyle doğrulanır."""
    rows, lab = [], {}
    for i, c in enumerate(lines):
        if len(c) >= 2 and c[1].startswith(":"):
            lab[tr.fold(c[0])] = c[1].lstrip(": ").strip()
        elif len(c) == 1 and re.match(r"^(Şirket|Adı Soyadı|İsim Soyisim)\s*:", c[0]):
            k, _, v = c[0].partition(":")
            lab[tr.fold(k)] = v.strip()
        if len(c) >= 6 and re.match(r"^\d{1,2}[./-]\d{1,2}[./-]20\d\d", c[0]) and day(c[0]):
            us = sum(bool(re.match(r"^-?\d{1,3}(,\d{3})+$", x)) for x in c[1:]) >= 2      # yabancı kurum: 58,115,745
            for q, (b, s, a, z, k) in [(q, f) for q in _spill(lines, i) for f in ((0, 1, 3, 4, 5), (0, 1, 2, 3, 4))]:         # net sütunu olan ve olmayan biçim
                v = [0.0 if x.strip() in ("-", "–") else tr.num_us(x) if us else num(x) for x in q]
                if len(v) > z and None not in (v[b], v[s], v[a], v[z]):
                    r = {"d": day(c[0]), "b": v[b], "s": v[s], "a": v[a], "z": v[z]}
                    if _balanced(r) and (r["b"] or r["s"]):
                        p = [rate(x) for x in q[k:]]
                        r.update(ap=p[0] if len(p) >= 2 else None, zp=p[2] if len(p) >= 4 else p[1] if len(p) == 2 else None)
                        if r not in rows:                 # iki dilli formda tablo iki kez geçer
                            rows.append(r)
                        break
    return rows, lab, " ".join(" ".join(c) for c in lines)


def held(text: str, rows: List[dict]) -> Optional[List[float]]:
    """Metinde yazan "bugüne kadar geri alınan toplam" ve sermayeye oranı. Hangi sayının toplam olduğu, tablodaki pay ve oranlardan çıkan sermayeyle sınanır."""
    cap = sorted((r["pc"], (r.get("b") or r.get("s")) / r["pc"] * 100) for r in rows if r.get("pc"))[-7:]
    if not cap:
        return None
    cap, last = sorted(v for _, v in cap)[len(cap) // 2], max(r["d"] for r in rows)
    day1 = sum(r.get("b") or r.get("s") or 0 for r in rows if r["d"] == last) if len({r["d"] for r in rows}) > 1 else 0
    ns = [num(m) for m in re.findall(r"(?<![\d.,%])(\d{1,3}(?:\.\d{3})+(?:,\d+)?)(?![\d.]*\d)", text)]
    ps = [num(m) for m in re.findall(r"(?<![\d.,])(\d{1,2}[.,]\d+|\d{1,2})(?![\d.,]*\d)", text)]
    ok = [(n, -abs(n / cap * 100 / p - 1), p) for n in ns if n and n > day1 * 1.0001 for p in ps if p and p <= 30]
    ok = [x for x in ok if x[1] > -0.04]
    return [max(ok)[0], max(ok)[2]] if ok else None


def record(x: dict, pdf: Optional[List[List[str]]] = None) -> Optional[dict]:
    """Bildirimden çıkarılan işlemler. Satır alanları: d gün, b alış, s satış, a/z gün başı/sonu pay, ap/zp oranları, px ya da p0–p1 fiyat, pt metindeki fiyat (nominal TL ve TL/pay)."""
    k = kind_of(x["subject"], x["cls"])
    if not k:
        return None
    text, lab, own = _body_text(x), _labels(x), _equity(x["codes"])
    out: dict = {"v": VER, "k": k, "idx": x["idx"], "d": day_of(x["ts"]), "ts": x["ts"], "code": "", "who": "", "role": "", "rows": [], "note": text[:700], "err": ""}
    if k in ("geri", "satis"):
        rows = []
        for cs, body in _tables(x, ("d", "q")):
            for r in body:
                v = dict(zip(cs, r))
                q, d = num(v.get("q")), day(v.get("d"))
                if q and d:
                    e = {"d": d, "b" if k == "geri" else "s": q, "pc": rate(v.get("pc")), "px": num(v.get("px"))}
                    if k == "satis":
                        e.update(zp=rate(v.get("zp")), gain=num(v.get("gain")))
                    c = next(iter(_equity(_codes(v.get("code", "")))), "")
                    rows.append(dict(e, code=c) if c else e)
        codes = [r["code"] for r in rows if "code" in r]
        out["code"] = max(sorted(set(codes)), key=codes.count) if codes else (own + _equity(x["related"]) + [""])[0]
        for r in rows:                                   # pay grubu yalnız farklıysa satırda kalır
            if r.get("code") == out["code"]:
                del r["code"]
        out["rows"] = sorted(rows, key=lambda r: r["d"])
        if len(rows) == 1 and price_in(text)[2]:         # tablodaki fiyat hücresi bazen tutarla doldurulmuş; tek günlük bildirimde metindeki fiyat yedektir
            rows[0]["pt"] = price_in(text)[2]
        who = next((v for a, v in lab.items() if "gerceklestiren ortaklik" in a), "") or x["title"]
        out.update(who=who, role="sirket")
        g = lambda *ks: next((v for a, v in lab.items() if any(q in a for q in ks)), "")
        out["plan"] = {"d": day(g("yonetim kurulu karar tarihi", "geri alim programinin tarihi")), "type": g("geri alim isleminin niteligi"), "why": g("geri alimin amaci")[:400], "span": g("programinin uygulanacagi sure")[:120],
                       "max": num(g("azami pay miktari", "geri alima konu pay miktari")), "budget": num(g("ayrilan fonun toplam tutari", "odenecek azami tutar"))}
        if (out["plan"]["d"] or 0) > out["d"]:           # bildirimden ileri tarihli karar yazım hatasıdır
            out["plan"]["d"] = None
        if k == "satis" and not rows:
            out["err"] = "Satış tablosu okunamadı"
        out["held"] = held(text, out["rows"])
        return out
    rel = _equity(x["related"])
    if k == "mkk":
        m = re.search(r"kapsamında (.{3,120}?) tarafından", text)
        rows, lb, body = _form(pdf or [])
        name = (m.group(1) if m else "") or lb.get("ad soyad / ticaret unvani", "") or lb.get("sirket", "")
        post = next((v for a, v in lb.items() if a.startswith("gorevi")), "")
        lo, hi, avg = price_in(body)
        for r in rows:
            r.update(p0=lo, p1=hi, px=avg)
        m = re.search(r"(\d{1,2}[./]\d{1,2}[./]20\d\d.{40,600}?)(?=\s*(?:Ad Soyad|Şirket\s*:|Adı Soyadı|İşlemin detay)|$)", body)
        out["note"] = m.group(1).strip() if m else ""
        out.update(code=(rel + own + [""])[0], who=name.strip(), post=post, rows=rows, role=role_of(name, "", "" if _FIRM.search(tr.fold(name)) else post),
                   err="" if rows else "Ekteki form okunamadı" if pdf else "Ekte okunabilir metin yok")
        return out
    other = [c for c in rel if c not in own]
    code = other[0] if other else (own + [""])[0]
    if len(other) > 1:                                   # birden çok şirket anılmışsa metinde adı geçen
        code = next((c for c in other if re.search(rf"\b{c}\b", text) or tr.fold(inst.get("EQ:" + c)["meta"].get("title") or "?")[:18] in tr.fold(text)), other[0])
    lo, hi, avg = price_in(text)
    rows = []
    for cs, body in _tables(x, ("d", "b", "s")):
        for r in body:
            v = dict(zip(cs, r))
            e = {"d": day(v.get("d")), "b": num(v.get("b")) or 0.0, "s": num(v.get("s")) or 0.0, "a": num(v.get("a")), "z": num(v.get("z")), "ap": rate(v.get("ap")), "zp": rate(v.get("zp")), "p0": lo, "p1": hi, "px": avg}
            if e["d"] and (e["b"] or e["s"]):
                if not _balanced(e):
                    e["odd"] = 1
                rows.append(e)
    if len(rows) > 1:                                    # tek fiyat birden çok güne yazılamaz
        for r in rows:
            r.update(p0=None, p1=None, px=None)
    for cs, body in _tables(x, ("d", "side", "q", "px")):       # fon kurucularının ayrıntı tablosunda fiyat ayrı sütundadır
        for r in rows:
            v = [(num(z.get("q")), num(z.get("px"))) for z in (dict(zip(cs, y)) for y in body) if day(z.get("d")) == r["d"] and tr.fold(z.get("side", "")).startswith("sat") == bool(r["s"])]
            q = sum(a for a, b in v if a and b)
            if q and not r["px"]:
                r["px"] = sum(a * b for a, b in v if a and b) / q
    who = x["title"] if other else who_in(text, x["title"])
    m = _POST.search(text)
    if not rows:
        rows = from_text(text, out["d"], "" if other else x["title"])
    if not other and "geri alim" in tr.fold(text):       # payı geri alımla eşik aşan şirketin kendi bildirimi
        out.update(code=code, who=x["title"], post="", rows=rows, role="sirket", float=0, err="" if rows else "İşlem tablosu okunamadı")
        return out
    out.update(code=code, who=who, post="" if other or not m else m.group(1), rows=rows, role=role_of(who, "" if other else text, "", x["member"] if other else ""),
               float=int(any("dolasim" in tr.fold(h) for b in x["body"] if b["t"] == "tb" for h in b["h"])), err="" if rows else "İşlem tablosu okunamadı")
    return out


def day_of(ts: str) -> int:
    return int(ts[:10].replace("-", ""))


# --- konu öbekleri -------------------------------------------------------------------------------------------
# (anahtar, ad, ağırlık, katlanmış konuda aranan desen). Ağırlık: 2 önemli, 1 olağan, 0 rutin. İlk uyan geçerlidir.
_T = [
    ("kesici", "Devre kesici", 0, r"devre kesici"),
    ("borc", "Borçlanma ve varant", 0, r"pay disinda sermaye piyasasi araci|pay disi sermaye|varant|borclanma|kira sertifika|tertip|itfa|kupon|ihrac tavani|ihrac belgesi|yapilandirilmis|bono|tahvil|sertifikalarin|vdmk|varliga dayali|ipotek"),
    ("fonlar", "Fon işlemleri", 0, r"^(?!.*pay alim satim).*(yatirim fonu|fon (?:surekli|bilgilendirme|gider|portfoy|toplam)|portfoy (?:dagilim|sinirlama|deger)|semsiye fon|katilma pay|izahname degisikli|performans sunum|yatirimci bilgi form|emeklilik fon)"),
    ("rapor", "Finansal rapor", 2, r"^finansal rapor$|^finansal tablo|finansal rapor ek sure"),
    ("rutinrapor", "Beyan ve faaliyet raporu", 0, r"sorumluluk beyani|faaliyet raporu|surdurulebilirlik|sirket genel bilgi formu|haftalik|gunluk bulten|kurumsal yonetim (?:bilgi|uyum)|katilim finansi|otoriteye mali|yatirimci raporu|odenen komisyon"),
    ("takvim", "Finansal takvim", 2, r"^finansal takvim"),
    ("geri", "Geri alım", 1, r"geri alinma|geri alinan|geri alim"),
    ("islem", "Pay alım satımı", 2, r"pay alim satim bildirimi|alim teklifi|toptan alis|toptan satis|pay satis bilgi|satis bilgi formu|tipe donusum"),
    ("is", "Yeni iş ve ihale", 2, r"yeni is iliskisi|ihale|sozlesme imzalan|siparis|yeni urun"),
    ("temettu", "Temettü", 2, r"kar payi|kar dagitim(?! politika)|temettu(?! politika)|mali hak kullanim"),
    ("sermaye", "Sermaye işlemi", 2, r"sermaye artirim|sermaye azaltim|kayitli sermaye|bolunme|ruchan|376|bedelsiz|tahsisli"),
    ("birlesme", "Birleşme, alım ve satım", 2, r"birlesme|devral|duran varlik|ayrilma hakki|bagli ortaklik|istirak|sirket kurul"),
    ("beklenti", "Şirket beklentisi", 2, r"gelecege donuk"),
    ("dava", "Dava ve durma", 2, r"\bdava|faaliyetlerin|iflas|konkordato|icra"),
    ("fiyat", "Fiyat hareketi açıklaması", 2, r"olagan disi|haber ve soylenti|soylenti"),
    ("tedbir", "Pazar ve tedbir", 2, r"tedbir|islem yasagi|islem sirasi|pazar degis|pazarina gecis|pazar gecis|ozsermaye halleri|kod degisikl|pazarindan|kottan|yakin izleme|^paylarin islem gormeye"),
    ("halkaarz", "Halka arz", 1, r"halka arz|izahname|fiyat tespit|tasarruf sahiplerine|borsada islem gormeye|talep toplama"),
    ("genelkurul", "Genel kurul", 1, r"genel kurul"),
    ("not", "Kredi notu", 1, r"derecelendirme|kredi not"),
    ("yonetim", "Yönetim ve şirket bilgisi", 1, r"yonetim kurulu|kurumsal yonetim|denetim kurulus|bagimsiz denetim|esas sozlesme|ana sozlesme|unvan|sirket merkezi|politika|iliskili taraf|komite|yatirimci iliskileri|genel mudur|imtiyaz"),
    ("ozel", "Özel durum açıklaması", 2, r"^ozel durum aciklamasi"),
    ("duyuru", "Piyasa duyurusu", 0, r"duyuru|bulten|^hak kullanimi$|test bildirimi|temerrut|islem iptali|piyasa yapici|likidite saglayici|takasbank|bistech|endeks|fiili dolasimdaki pay orani|teminat"),
    ("diger", "Diğer", 1, r""),
]
TOPICS = {k: (n, w) for k, n, w, _ in _T}
_TRX = [(k, re.compile(p)) for k, _, _, p in _T]
_topic: Dict[str, str] = {}


def donem(r) -> int:
    """Bildirimin anlattığı çeyrek, YYYYAA; yazılmamışsa ya da çeyrek numarası (1–4) değilse 0. Kaynağın dönem alanı serbesttir: haftalık bildirimde hafta numarasıdır."""
    y, q = str(r["year"] or ""), str(r["period"] or "").strip()
    return int(y) * 100 + int(q) * 3 if y.isdigit() and q in ("1", "2", "3", "4") else 0


def topic(subject: str) -> str:
    """Konu başlığının öbeği."""
    k = _topic.get(subject)
    if k is None:
        f = tr.fold(subject)
        k = _topic[subject] = next(a for a, rx in _TRX if rx.search(f))
    return k


def weight(subject: str, cls: str = "") -> int:
    """2 önemli, 1 olağan, 0 rutin. Her gün yinelenen büyük ortak ve geri alım bildirimleri olağan sayılır; onların yeri ICR ekranıdır. İşlem yasağı duyurusu da olağandır: şirketi değil, o payda işlem yapan kişileri ilgilendirir."""
    k = topic(subject)
    w = TOPICS[k][1]
    return 0 if cls == "FON" else min(1, w) if cls == "DKB" and (k == "islem" or "Yasağı" in subject) else w


# --- kalıcı kayıt --------------------------------------------------------------------------------------------
_mem: Dict[int, dict] = {}
_mem_at = -1.0
_mlock = threading.Lock()


def _kim(x: dict) -> dict:
    """Saklı kayıtta yabancı kurum ya da yönetici sayılmış yerli kuruluş: tür, adından yeniden bulunur."""
    fix = lambda r: dict(r, role=role_of(r["who"])) if r.get("role") in ("yabanci", "yonetici") and _YERLI.search(tr.fold(r.get("who") or "")) else r
    return dict(fix(x), rows=[fix(r) for r in x["rows"]])


def _pay(x: dict) -> dict:
    """MKK formu şirketin bütün pay gruplarını birlikte anar, hangisinde işlem yapıldığını yazmaz (ISCTR, ISBTR, ISATR): fiyatı o günün kapanışına en yakın olan grup, fiyat yazmıyorsa ana pay."""
    cs = inst.classes(x["code"]) if x.get("k") == "mkk" and x.get("code") else []
    if len(cs) < 2:
        return x
    r = next((r for r in x["rows"] if r.get("px") or r.get("p0") and r.get("p1")), None)
    if r and not r.get("px") and r["p1"] / r["p0"] > 1.23:          # bir günün sınırlarından geniş aralık: form birkaç grubu birlikte anlatıyor, fiyatı hiçbirinin değil
        return dict(x, code=cs[0], rows=[dict(q, p0=None, p1=None) for q in x["rows"]])
    px = (r.get("px") or (r["p0"] + r["p1"]) / 2) if r else None
    far = {}
    for c in cs if px else ():
        z = mdb.val("SELECT c FROM bars WHERE inst=? AND d<=? AND c>0 ORDER BY d DESC LIMIT 1", inst.iid("EQ:" + c), r["d"])
        if z:
            far[c] = max(z / px, px / z)
    c = min(far, key=far.get, default="")
    return dict(x, code=c if c and far[c] < 1.25 else cs[0])


def records() -> Dict[int, dict]:
    """Çözülmüş bütün bildirimler. Bellekte tutulur, yalnız sonradan yazılanlar okunur."""
    global _mem_at
    with _mlock:
        rs = mdb.tuples("SELECT k,v,fetched FROM kv WHERE k>='kapx:' AND k<'kapx;' AND fetched>=?", _mem_at)
        for k, v, at in rs:
            try:
                x = json.loads(zlib.decompress(v))
                if x.get("v") == VER:
                    _mem[int(k[5:])] = _pay(_kim(x))
            except (zlib.error, ValueError):
                continue
            _mem_at = max(_mem_at, at)
        return dict(_mem)


def forget() -> None:
    """Bellekteki kopyayı bırakır (test ve veri tabanı değişimi için)."""
    global _mem_at
    with _mlock:
        _mem.clear()
        _mem_at = -1.0


def load(idx: int) -> dict:
    """Bildirimi alır, işlem bildirimiyse çözüp saklar. Dönen: bildirim kaydı ("rec": çözülen işlemler)."""
    x = notice(idx)
    if kind_of(x["subject"], x["cls"]):
        store(x)
    return x


def store(x: dict) -> dict:
    """İşlemleri çıkarıp kalıcı yazar. Sayıları ekte olan bildirimde ek de indirilir."""
    lines = None
    if kind_of(x["subject"], x["cls"]) == "mkk":
        f = next((f for f in x["files"] if f["ext"] == "pdf"), None)
        if f:
            time.sleep(GAP)
            lines = pdf_lines(attachment(f["id"]))
    r = record(x, lines)
    if r:
        cache.write(f"kapx:{x['idx']}", r, "KAP", r["ts"][:10])
        x["rec"] = r
    return x


def _rows(code: str = "", since: int = 0) -> List[dict]:
    """İşlem bildirimleri, yeniden eskiye."""
    q = ",".join("?" * len(SUBJECTS))
    if code:
        return mdb.rows(f"SELECT k.idx,k.d,k.ts,k.subject,k.cls,k.title,k.codes,k.related FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.subject IN ({q}) AND k.d>=? ORDER BY k.idx DESC", code, *SUBJECTS, since)
    return mdb.rows(f"SELECT idx,d,ts,subject,cls,title,codes,related FROM kap WHERE subject IN ({q}) AND d>=? ORDER BY idx DESC", *SUBJECTS, since)


def _start(r: dict) -> Optional[int]:
    return min((x["d"] for x in r["rows"]), default=None)


def chain(rows: List[dict], rec: Dict[int, dict]) -> Tuple[List[dict], Optional[int]]:
    """Bir şirketin geri alım bildirimleri (yeniden eskiye) için: (kullanılacak kayıtlar, sıradaki çözülecek bildirim).
    Her bildirim programın bütün işlemlerini yeniden listeler; eskisi yalnız yenilerin kapsamadığı günler için gerekir."""
    use, first = [], None
    for r in rows:
        if first is not None and r["d"] >= first:
            continue
        x = rec.get(r["idx"])
        if x is None:
            return use, r["idx"]
        use.append(x)
        a = _start(x)
        if a is not None:
            first = min(a, first) if first is not None else a
    return use, None


def pending(code: str = "", limit: int = 10 ** 6, since: int = 0) -> List[int]:
    """Henüz çözülmemiş bildirimler: önce şirketlerin son geri alımları, sonra yeniden eskiye öteki işlemler."""
    rec, by, first, rest = records(), {}, [], []
    for r in _rows(code, since):
        k = kind_of(r["subject"], r["cls"])
        if k == "geri":
            by.setdefault((r["codes"] or r["title"]).split(",")[0], []).append(r)
        elif r["idx"] not in rec:
            rest.append(r["idx"])
    for rs in by.values():
        n = chain(rs, rec)[1]
        if n:
            first.append(n)
    first.sort(reverse=True)
    return (first + rest)[:limit]


def coverage(code: str = "", since: int = 0) -> Tuple[int, int]:
    """(çözülen, gereken) bildirim sayısı. Geri alımda yalnız her programın son bildirimi gerekir."""
    rec, by, n, ok = records(), {}, 0, 0
    for r in _rows(code, since):
        if kind_of(r["subject"], r["cls"]) == "geri":
            by.setdefault((r["codes"] or r["title"]).split(",")[0], []).append(r)
        else:
            n, ok = n + 1, ok + (r["idx"] in rec)
    for rs in by.values():
        use, nxt = chain(rs, rec)
        n, ok = n + len(use) + bool(nxt), ok + len(use)
    return ok, n


def _merge(code: str, rows: List[dict], rec: Dict[int, dict]) -> dict:
    """rows: şirketin işlem bildirimleri, yeniden eskiye. Aynı günün işlemlerinde son bildirim esastır."""
    rs = [r for r in rows if kind_of(r["subject"], r["cls"]) == "geri" and code in (r["codes"] or "").split(",")]
    use, nxt = chain(rs, rec)
    out, first, plans = [], None, []
    for x in use:
        p = x.get("plan") or {}
        out += [dict(r, idx=x["idx"], pd=p.get("d")) for r in x["rows"] if (first is None or r["d"] < first) and r.get("code", x["code"] or code) == code]
        a = _start(x)
        if a is not None:
            first = min(a, first) if first is not None else a
        if p.get("d") and (x["code"] or code) == code and not any(q["d"] == p["d"] for q in plans):
            plans.append(dict(p, idx=x["idx"], who=x["who"]))
    sales, have = {}, None
    for r in rows:
        x = rec.get(r["idx"])
        if have is None and x and x.get("held") and x["code"] == code:
            have = {"n": x["held"][0], "pc": x["held"][1], "d": max(q["d"] for q in x["rows"]), "idx": x["idx"]}
        if x and x["k"] == "satis" and x["code"] == code:
            for q in x["rows"]:
                sales.setdefault((q["d"], q["s"]), dict(q, idx=x["idx"]))
    return {"rows": sorted(out, key=lambda r: r["d"]), "sales": sorted(sales.values(), key=lambda r: r["d"]), "plans": plans, "held": have, "next": nxt, "n": len(rs)}


def buybacks(code: str) -> dict:
    """Şirketin geri alımları: {"rows": alışlar, "sales": satışlar, "plans": programlar, "held": son bildirimin metninde yazan toplam, "next": sıradaki çözülecek bildirim, "n": bildirim sayısı}"""
    return _merge(code, _rows(code), records())


def all_buybacks() -> Dict[str, dict]:
    """Geri alım bildirimi olan bütün şirketler."""
    rec, by = records(), {}
    for r in _rows():
        k = kind_of(r["subject"], r["cls"])
        if k in ("geri", "satis"):
            for c in (r["codes"] or "").split(","):
                if c:
                    by.setdefault(c, []).append(r)
    return {c: _merge(c, rs, rec) for c, rs in by.items()}


def deals(code: str = "", since: int = 0) -> List[dict]:
    """Ortak, yönetici, fon ve yabancı kurum işlemleri; yeniden eskiye. Aynı işlemi iki taraf da bildirmişse bir kez sayılır."""
    out, seen = [], {}
    for idx, x in sorted(records().items(), reverse=True):
        if x["k"] not in ("islem", "mkk") or code and x["code"] != code:
            continue
        for r in x["rows"]:
            if r["d"] < since:
                continue
            e = dict(r, idx=idx, ts=x["ts"], code=x["code"], who=r.get("who") or x["who"], role=r.get("role") or x["role"], post=r.get("post") or x.get("post") or "", note=x["note"], float=x.get("float", 0), k=x["k"])
            like = seen.setdefault((x["code"], r["d"], round(r["b"]), round(r["s"])), [])
            old = next((o for o in like if _same_deal(o, e)), None)
            if old is None:
                like.append(e)
                out.append(e)
            elif not old["who"] and e["who"]:
                old.update(who=e["who"], role=e["role"])
    return sorted(out, key=lambda r: (r["d"], r["idx"]), reverse=True)


def _same_deal(a: dict, b: dict) -> bool:
    """Günü ve miktarı aynı iki kayıt aynı işlem mi: kişi aynıysa (fon ve toplam için ayrı bildirim) ya da gün sonu pay tutuyorsa (şirket ve ortak ayrı bildirmiş) evet."""
    x, y = key_of(a["who"]), key_of(b["who"])
    if not x or not y or x == y:
        return True
    return a.get("z") is not None and b.get("z") is not None and abs(a["z"] - b["z"]) < 1


# --- fiyat tepkisi -------------------------------------------------------------------------------------------
_ends: Dict[int, str] = {}


_QUARTER = {"1. ceyrek": 1, "2. ceyrek": 2, "3. ceyrek": 3, "yillik": 4, "4. ceyrek": 4}


def calendar(x: dict) -> Dict[Tuple[int, int], int]:
    """Finansal Takvim bildirimindeki planlanan ilan günleri: (yıl, çeyrek) → gün"""
    out = {}
    for b in x["body"]:
        if b["t"] != "tb" or not any("ilan tarihi" in tr.fold(h) for h in b["h"]):
            continue
        for r in b["x"]:
            q, d = _QUARTER.get(tr.fold(r[0]).strip()), day(r[-1])
            if q and d:
                e = day(r[2]) if len(r) > 3 else 0
                out[(e // 10000 if e else d // 10000 - (q == 4), q)] = d
    return out


def first_index(days: List[int], ts: str) -> int:
    """Bildirimi fiyatlayan ilk işlem gününün sırası: kapanıştan önce geldiyse o gün, sonra geldiyse sonraki işlem günü."""
    d = day_of(ts)
    if d not in _ends:
        _ends[d] = cal.session(d)[1].strftime("%H:%M") if cal.is_trading_day(d) else "00:00"
    return bisect_left(days, d) if ts[11:16] < _ends[d] else bisect_right(days, d)


def move(days: List[int], c: List[Optional[float]], b: List[Optional[float]], ts: str, n: int = 1) -> Tuple[Optional[float], Optional[float]]:
    """(getiri, endekse göre getiri), %: bildirimden önceki son kapanıştan, bildirimi fiyatlayan n. kapanışa. Kapanış henüz yoksa boş."""
    i = first_index(days, ts)
    j = i + n - 1
    if i < 1 or j >= len(days) or not c[i - 1] or c[j] is None:
        return None, None
    r = (c[j] / c[i - 1] - 1) * 100
    x = (b[j] / b[i - 1] - 1) * 100 if b[i - 1] and b[j] else None
    return r, ((1 + r / 100) / (1 + x / 100) - 1) * 100 if x is not None else None


def prices(code: str, start: int) -> Tuple[List[int], List[float], List[Optional[float]]]:
    """Hissenin temettü dahil kapanışları ve aynı günlerin XU100 kapanışı."""
    h, x = bars.hist("EQ:" + code, start, adj="all", fresh=False), bars.hist("IDX:XU100", start, fresh=False)
    at = bars.asof(x["d"], x["c"])
    k = [i for i, v in enumerate(h["c"]) if v is not None]
    d = [h["d"][i] for i in k]
    return d, [h["c"][i] for i in k], [at(q) for q in d]


# --- arka plan -----------------------------------------------------------------------------------------------
_turn = threading.Lock()                # KAP istekleri tek sırada gider
_runs: Dict[str, Tuple[int, float, str]] = {}
_rlock = threading.Lock()


def later(key: str, f: Callable[[], Any], code: str = "", every: float = 900) -> bool:
    """İşi arkada çalıştırır, bitince o şirketin ekranlarını yeniler. Biten iş `every`, olmayan iş 150 saniye geçmeden yinelenmez. Dönen: iş sürüyor mu."""
    if offline():
        return False
    with _rlock:
        on, t, why = _runs.get(key) or (0, 0, "")
        if on or time.time() - t < (150 if why else every):
            return bool(on)
        _runs[key] = (1, time.time(), "")

    def go():
        why = ""
        try:
            with _turn:
                f()
        except FetchError as e:
            why = e.message()
            log.info("KAP arka plan işi olmadı %s: %s", key, e)
        except Exception as e:
            why = f"beklenmeyen hata ({type(e).__name__})"
            log.exception("KAP arka plan işi %s", key)
        finally:
            with _rlock:
                _runs[key] = (0, time.time(), why)
            if code:
                bus.publish("fin", {"code": code})
    threading.Thread(target=go, daemon=True, name="kapx").start()
    return True


def trouble(key: str) -> str:
    """Arkadaki işin son denemesi olmadıysa nedeni."""
    with _rlock:
        return (_runs.get(key) or (0, 0, ""))[2]


def offline() -> bool:
    return os.environ.get("BT_OFFLINE", "") == "1"


def fill(code: str, n: int = 5) -> bool:
    """Şirketin çözülmemiş işlem bildirimlerinden en çok n tanesini arkada çözer. Dönen: iş sürüyor mu."""
    if not pending(code, 1):
        return False

    def go():
        for i in range(n):
            left = pending(code, 1)
            if not left:
                break
            if i:
                time.sleep(GAP)
            _solve(left[0])
    return later(f"doldur:{code}", go, code, 600)


def _solve(idx: int) -> dict:
    """Tek bildirimi çözüp saklar; kalıcı olarak okunamayan bildirim nedeniyle birlikte yazılır ki yeniden denenmesin."""
    try:
        return load(idx).get("rec") or {}
    except FetchError as e:
        if e.kind not in (errors.NOTFOUND, errors.CONTRACT, errors.EMPTY):
            raise
        why = e.message()
    except Exception as e:
        log.exception("KAP bildirimi çözülemedi %s", idx)
        why = f"Bildirim çözülemedi ({type(e).__name__})"
    r = mdb.row("SELECT ts,subject,cls,codes,related,title FROM kap WHERE idx=?", idx) or {}
    cs = _equity(re.split(r"[,\s]+", f"{r.get('related') or ''},{r.get('codes') or ''}"))
    x = {"v": VER, "k": kind_of(r.get("subject", ""), r.get("cls", "")) or "islem", "idx": idx, "d": day_of(r["ts"]) if r.get("ts") else 0, "ts": r.get("ts") or "", "code": cs[0] if cs else "", "who": "", "role": "", "rows": [], "note": "", "err": why}
    cache.write(f"kapx:{idx}", x, "KAP", (r.get("ts") or "")[:10])
    return x


def _floor() -> int:
    """Günlük arşivin kesintisiz başladığı gün."""
    have, d = set(mdb.col("SELECT d FROM kap_days")), cal.date()
    d -= dt.timedelta(days=1)
    while tr.ymd(d) in have:
        d -= dt.timedelta(days=1)
    return tr.ymd(d)


def archive(code: str, since: int) -> bool:
    """Şirketin since gününden bu yana bildirimleri depoda değilse yıl yıl arkada istenir. Dönen: iş sürüyor mu."""
    r = inst.get("EQ:" + code)
    oid = (r or {}).get("meta", {}).get("oid")
    if not oid:
        return False
    k, floor, now = f"kapy:{code}", _floor(), cal.today()
    done = (cache.read(k) or [{}])[0]
    want = [y for y in range(now // 10000, since // 10000 - 1, -1) if (done.get(str(y)) or 0) < min(floor, y * 10000 + 1231) and y * 10000 + 101 <= floor]
    if not want:
        return False

    def go():
        from ..jobs import ingest
        for i, y in enumerate(want):
            if i:
                time.sleep(GAP)
            z = min(floor, y * 10000 + 1231)
            ingest.store_kap(kap.disclosures(dt.date(y, 1, 1), tr.to_date(z), oid))
            done[str(y)] = z
            cache.write(k, done, "KAP", tr.iso(now))
    return later(f"arsiv:{code}", go, code, 600)


def job_kapx(ctx, limit: int = 60) -> str:
    """Geri alım ve pay alım satım bildirimlerinin içeriğini sırayla çözer. KAP art arda isteklerde sınır koyduğu için her turda en çok 60 bildirim okunur, kalanı ara verip kaldığı yerden sürer."""
    n, bad, why = 0, 0, ""
    todo = pending()
    try:
        while todo and n < limit:                       # geri alım zincirinin devamı ancak son halka çözülünce belli olur
            for idx in todo[:limit - n]:
                ctx.step(n, min(len(todo) + n, limit), f"{min(len(todo) + n, limit) - n} kaldı")
                with _turn:
                    bad += bool(_solve(idx)["err"])
                n += 1
                ctx.sleep(GAP)
            todo = pending()
    except FetchError as e:
        if not n:
            raise
        why, todo = e.message(), pending()
    left = len(todo)
    if left:
        ctx.again(3600 if why else 1800)
    return (f"{n} bildirim çözüldü" + (f", {bad} tanesinin işlem tablosu okunamadı" if bad else "") + (f", {left} bildirim kaldı" if left else "") + (f". Durdu: {why}" if why else "")) if n else "yeni bildirim yok"


# --- şirket bilgileri ----------------------------------------------------------------------------------------
# KAP sayfaları içeriği HTML'e ek olarak parça parça JSON halinde de taşır; tablolar uzun olduğunda HTML yarım kalır, bu parçalar eksiksizdir.
_PUSH = re.compile(rb'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_HEAD = re.compile(rb"([0-9a-f]*):")
_TEXT = re.compile(rb"T([0-9a-f]+),")
_REF = re.compile(r"^\$L?([0-9a-f]+)$")
_LINK = re.compile(r"/sirket-bilgileri/ozet/([\w-]+)")


class _Flight:
    """Sayfanın numaralı parçaları; parçalar birbirine "$45" biçiminde başvurur. En büyük sayfa 60 MB olduğundan metin bayt olarak tutulur."""

    def __init__(self, page):
        b = page.encode("utf-8") if isinstance(page, str) else page
        self.text = t = b"".join(json.loads(b'"' + x.group(1) + b'"').encode("utf-8", "surrogatepass") for x in _PUSH.finditer(b))
        self.raw: Dict[str, tuple] = {}
        self.mem: Dict[str, Any] = {}
        i, n = 0, len(t)
        while i < n:
            m = _HEAD.match(t, i)
            if not m:
                j = t.find(b"\n", i)
                i = n if j < 0 else j + 1
                continue
            k, q = m.end(), _TEXT.match(t, m.end())
            if q:                                         # düz metin parçası: uzunluğu bayt olarak yazılır
                i = q.end() + int(q.group(1), 16)
                self.raw[m.group(1).decode()] = (q.end(), i, True)
                continue
            j = t.find(b"\n", k)
            j = n if j < 0 else j
            self.raw[m.group(1).decode()] = (k, j, False)
            i = j + 1

    def get(self, k: str):
        if k not in self.mem:
            self.mem[k] = None                            # kendine başvuran parça sonsuz döngüye girmesin
            a, z, plain = self.raw.get(k) or (0, 0, True)
            try:
                self.mem[k] = self.text[a:z].decode("utf-8", "replace") if plain else json.loads(self.text[a:z])
            except ValueError:
                pass
        return self.mem[k]

    def ref(self, x):
        m = _REF.match(x) if isinstance(x, str) else None
        return self.get(m.group(1)) if m and m.group(1) in self.raw else x

    def str(self, x, deep: int = 0) -> str:
        x = self.ref(x)
        if isinstance(x, bool) or x is None or deep > 30:
            return ""
        if isinstance(x, (int, float)):
            return str(x)
        if isinstance(x, str):
            return "" if x[:1] == "$" and len(x) > 1 else x
        if isinstance(x, list):
            if len(x) >= 4 and x[0] == "$" and isinstance(x[3], dict):
                h = x[3].get("dangerouslySetInnerHTML")
                return self.html(h.get("__html")) if isinstance(h, dict) else self.str(x[3].get("children"), deep + 1)
            return "".join(self.str(y, deep + 1) for y in x)
        return ""

    def html(self, x) -> str:
        """Elle yazılmış alanlar HTML olarak gelir."""
        x = self.ref(x)
        if not isinstance(x, str) or "<" not in x:
            return x if isinstance(x, str) and x[:1] != "$" else ""
        d = _Dom()
        d.feed(x)
        return _text(d.root)

    def find(self, tag: str):
        """Bütün parçalardaki <tag> öğeleri."""
        for k, (a, z, plain) in list(self.raw.items()):
            if plain or self.text.find(f'"{tag}"'.encode(), a, z) < 0:
                continue
            st = [self.get(k)]
            while st:
                x = st.pop()
                if isinstance(x, list):
                    if len(x) >= 4 and x[0] == "$" and x[1] == tag and isinstance(x[3], dict):
                        yield x
                    st.extend(x)
                elif isinstance(x, dict):
                    st.extend(x.values())
            self.mem.pop(k, None)


def item_rows(page) -> List[Tuple[str, List[str]]]:
    """Bir kalemin bütün şirketleri listeleyen sayfası: [(şirket bağlantısı, hücreler)]. Şirket adı yalnız öbeğin ilk satırında yazar."""
    f, rows = _Flight(page), {}
    for x in f.find("tr"):
        if x[2] is None or not str(x[2]).isdigit():
            continue
        ch = x[3].get("children")
        ch = ch if isinstance(ch, list) and ch[:1] != ["$"] else [ch]
        cells = [f.ref(c) for c in ch]
        link = ""
        if cells and isinstance(cells[0], list):
            m = _LINK.search(json.dumps(cells[0], ensure_ascii=False))
            if not m and len(cells[0]) > 3 and isinstance(cells[0][3], dict):
                m = _LINK.search(json.dumps(f.ref(cells[0][3].get("children")), ensure_ascii=False))
            link = m.group(1) if m else ""
        rows[int(x[2])] = (link, [re.sub(r"\s+", " ", f.str(c)).strip() for c in cells[1:]])
    out, cur = [], ""
    for k in sorted(rows):
        cur = rows[k][0] or cur
        if cur:
            out.append((cur, rows[k][1]))
    return out


_ITEM = re.compile(r'"itemKey":"kpy41_(\w+)","value":')


def page_items(page: str) -> Dict[str, Any]:
    """Şirket sayfasındaki kalemler. Uzun metinler ayrı parçadadır, HTML olanlar düz metne çevrilir."""
    f, dec, out = _Flight(page), json.JSONDecoder(strict=False), {}
    text = f.text.decode("utf-8", "replace")

    def plain(v):
        if isinstance(v, str):
            v = f.ref(v)
            if isinstance(v, str) and re.search(r"<[a-zA-Z/][^>]*>", v):
                d = _Dom()
                d.feed(v)
                v = _text(d.root)
            return _clean(v) if isinstance(v, str) else None
        if isinstance(v, list):
            return [plain(y) for y in v]
        if isinstance(v, dict):
            return _clean(str(v.get("text") or "")) if set(v) <= {"text", "key", "value", "id", "code", "order", "styleName"} and "text" in v else {k: plain(y) for k, y in v.items()}
        return v
    for m in _ITEM.finditer(text):
        try:
            v, _ = dec.raw_decode(text, m.end())
        except ValueError:
            continue
        if m.group(1) not in out:
            out[m.group(1)] = plain(v)
    return out


ALL = {"ortak": "acc5_sermayede_dogrudan", "istirak": "acc7_bagli_ortakliklar", "kurul": "acc6_yonetim_kurulu_uyeleri", "dolasim": "acc5_fiili_dolasimdaki_pay",
       "konu": "acc2_faaliyet_konu", "site": "acc1_int_addres", "tescil": "acc4_tescil_tarihi"}
ALL_ADI = {"ortak": "ortak", "istirak": "iştirak", "kurul": "yönetici", "dolasim": "fiili dolaşım oranı"}
_BLANK = ("", "-", "–", "yoktur", "yoktur.", "yok", "bulunmamaktadir", "bulunmamaktadir.")
_SHORT = ((re.compile(r"\bsan\b\.?|\bsanayii\b"), "sanayi "), (re.compile(r"\btic\b\.?"), "ticaret "), (re.compile(r"\bt ?a ?s$|\bas\.?$"), ""))
_CORP = re.compile(r"\b(anonim (?:sirketi|sti\.?|ortakligi)|limited (?:sirketi|sti\.?)|a\. ?s\.?|t\. ?a\. ?s\.?|t\. ?a\. ?o\.?|a\. ?o\.?|ltd\.? ?sti\.?|ltd\.?|sanayi ve ticaret|sanayii? ticaret|san\.? ?ve ?tic\.?|san\.? ?tic\.?|ticaret ve sanayi|tic\.? ?ve ?san\.?)(?=\W|$)")


def key_of(name: str) -> str:
    """Aynı kişi ya da şirketin farklı yazılışlarını eşleyen anahtar: KOÇ HOLDİNG A.Ş. = Koç Holding Anonim Şirketi"""
    f = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", tr.fold(name).replace("’", "'"))).strip()
    for rx, x in _SHORT:
        f = rx.sub(x, f)
    f = _CORP.sub(" ", re.sub(r"\s+", " ", f).strip())
    f = re.sub(r"[^a-z0-9]+", " ", f).strip()
    return re.sub(r"^t(?:urk)? (?=(?:garanti|is|vakiflar|halk|sinai|sise|ekonomi) )", "turkiye ", f)


def compact(kind: str, rows: List[Tuple[str, List[str]]]) -> Dict[str, list]:
    """Toplu sayfanın saklanan özeti: {şirket bağlantısı: [satırlar]}"""
    out: Dict[str, list] = {}
    g = lambda r, i: r[i] if i < len(r) and tr.fold(r[i]) not in _BLANK else ""
    for link, r in rows:
        if kind == "ortak" and g(r, 0) and not tr.fold(r[0]).startswith("toplam"):
            v = [g(r, 0), num(g(r, 1)), rate(g(r, 2)), rate(g(r, 3))]
        elif kind == "istirak" and g(r, 0):
            v = [g(r, 0), tr.shorten(g(r, 1), 160), num(g(r, 2)), num(g(r, 3)), g(r, 4), rate(g(r, 5)), g(r, 6)[:40]]
        elif kind == "kurul" and g(r, 0):
            v = [g(r, 0), g(r, 1), g(r, 3), g(r, 4)[:60], day(r[5] if len(r) > 5 else ""), int(tr.fold(g(r, 6)) == "icrada gorevli"), int(tr.fold(g(r, 12)) == "bagimsiz uye"), rate(g(r, 10)), tr.shorten(g(r, 8), 300), tr.shorten(g(r, 16), 120)]
        elif kind == "dolasim" and g(r, 0):
            v = [g(r, 0)] + [num(g(r, i)) for i in range(1, 7)] + [rate(g(r, 7))]
        elif kind == "konu" and g(r, 0):
            v = about(r[0])
        elif kind == "site" and g(r, 0):
            v = web_of(r[0])
        elif kind == "tescil" and g(r, 0):
            v = day(r[0])
        else:
            continue
        if kind in ("konu", "site", "tescil"):          # şirket başına tek değer
            if v:
                out.setdefault(link, v)
            continue
        out.setdefault(link, []).append(v)
    return out


_ARTICLE = re.compile("madde|amac|konu|kanun|mevzuat|asagida|sunlar|baslica|faaliyet")
_MARK = r"(?:\(?\d{1,2}\s*[).\-–]+\s*|\(?[A-Za-zÇĞİÖŞÜçğıöşü]\s*(?:\)|\.\s|-\s)\s*|[•·*\-–]\s*)"
_ABBR = re.compile(r"\b(LPG|LNG|CNG|GSM|LED|PVC|TV|AVM|GYO|SPK|TTK|UPS|ERP|IT|GES|RES|HES|YEKA|ABD|AB|TC|3D|CRM|POS|ATM|PET|MDF)\b", re.I)


def about(text: str, n: int = 260) -> str:
    """Şirketin yazdığı faaliyet konusunun okunur özeti: esas sözleşme girişi ve madde imleri atılır, TÜMÜ BÜYÜK yazı düzeltilir."""
    s = re.sub(r"\s+", " ", text or "").strip()
    for _ in range(4):                                  # "… 3. maddesi uyarınca: … başlıca şunlardır: 1. asıl konu"
        m = re.match(r"([^:;]{4,420})[:;]\s*", s)
        if not m or len(s) - m.end() < 30 or not _ARTICLE.search(tr.fold(m.group(1))):
            break
        s = re.sub(f"^{_MARK}", "", s[m.end():])
    s = re.sub(f"^(?:{_MARK})+", "", s)
    s = re.sub(r"(?<=[.;,:])(?:\s*\(?\d{1,2}(?:\s*[).\-–]+\s*|(?=[A-ZÇĞİÖŞÜ]))|\s+\(?[A-Za-zÇĞİÖŞÜçğıöşü]\)\s*)(?=[^\W\d_])", " ", s)
    abc = [x for x in s if x.isalpha()]
    if len(abc) < 3:
        return ""
    if sum(1 for x in abc if x.isupper()) > 0.7 * len(abc):
        if " / " in s and len(s) < 200:                 # "ULAŞTIRMA / HAVA TAŞIMACILIĞI": yalnız en dar tanım
            s = s.split(" / ")[-1]
        s = _ABBR.sub(lambda m: tr.upper(m.group(0)), tr.lower(s))
        s = re.sub(r"\btürk(?=iye|\b)", "Türk", s)
        s = re.sub(r"(?<=[.!?] )[a-zçğıöşü]", lambda m: tr.upper(m.group(0)), s)
    s = tr.upper(s[0]) + s[1:]
    if len(s) > n:
        k = max(s.rfind(x, 90, n) for x in (". ", "; "))
        s = s[:k + 1].rstrip(";") if k > 0 else tr.shorten(s, n)
    return s.strip(" ,;-–")


def web_of(text: str) -> str:
    """Yazılan adreslerin ilki, tıklanabilir biçimde. Tanınmayan yazı bağlantı olmaz."""
    m = re.search(r"(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(/[\w\-./%~]*)?", tr.lower(text or "").replace("ı", "i"))
    return f"http://{m.group(1)}{(m.group(2) or '').rstrip('/.')}" if m and "@" not in text[:m.end()] else ""


def profile(link: str) -> Dict[str, Any]:
    """Şirketin ne iş yaptığı, sitesi ve tescil günü; toplu tablodan."""
    return {k: table_of(q)[0].get(link) for k, q in (("about", "konu"), ("site", "site"), ("founded", "tescil"))} if link else {}


def job_ortak(ctx) -> str:
    """Bütün şirketlerin ortakları, iştirakleri, yönetim kurulları, fiili dolaşım oranları ve faaliyet konuları. Haftada bir, yedi istek."""
    out = []
    for i, (k, key) in enumerate(ALL.items()):
        ctx.step(i, len(ALL), ALL_ADI.get(k, "faaliyet konusu"))
        with _turn:
            v = compact(k, everyone(key))
        cache.write(f"kapo:{k}", v, "KAP", tr.iso(cal.today()))
        if k == "dolasim":                              # KAP yalnız bugünkünü verir, geçmiş burada birikir
            h = (cache.read("kapo:dolasim_gecmis") or [{}])[0]
            for rs in v.values():
                for r in rs:
                    if r[7] is not None:
                        s = h.setdefault(r[0], [])
                        if not s or s[-1][1] != r[7]:
                            s.append([cal.today(), r[7]])
            cache.write("kapo:dolasim_gecmis", h, "KAP", tr.iso(cal.today()))
        if k in ALL_ADI:
            out.append(f"{sum(map(len, v.values()))} {ALL_ADI[k]}")
        ctx.sleep(3)
    return ", ".join(out)


# --- enflasyon muhasebesi --------------------------------------------------------------------------------------
def statement(idx: int) -> dict:
    """Finansal rapordan enflasyon muhasebesini ele veren iki şey. nmp: gelir tablosundaki net parasal pozisyon satırı hem bu dönem hem
    karşılaştırma döneminde dolu mu; assets: geçen yıl sonunun aktif toplamı, raporda yazdığı gibi (TL)."""
    out: Dict[str, Any] = {"nmp": None, "assets": None}
    k = None
    for b in notice(idx)["body"]:
        for r in b.get("x") or []:
            if not isinstance(r, list) or len(r) < 2:
                continue
            h = tr.fold(str(r[0])).strip()
            if h == "sunum para birimi":
                m = re.match(r"^([\d.]*)\s*(TL|TRY)$", str(r[1]).strip())
                k = (num(m.group(1)) or 1.0) if m else None
            elif len(r) > 2 and h == "toplam varliklar" and out["assets"] is None:
                v = num(r[2])
                out["assets"] = v * k if v and k else None
            elif len(r) > 2 and h.startswith("net parasal pozisyon"):
                out["nmp"] = bool(num(r[1]) and num(r[2]))
    return out


def job_tms(ctx, limit: int = 80) -> str:
    """Tablolardaki izler TMS 29'un uygulanıp uygulanmadığını kesin göstermiyorsa şirketin son finansal raporuna bakılır; yılda bir yinelenir."""
    m = dict((cache.read(fin.TMS) or ({},))[0])
    todo = []
    for c in mdb.col("SELECT code FROM fin_state WHERE grp='XI_29' AND last_ok IS NOT NULL ORDER BY code"):
        f = fin.load(c, fetch=False)
        if f.proof:
            continue
        r = mdb.row("SELECT k.idx,k.year,k.period FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE s.code=? AND k.cls='FR' AND k.subject='Finansal Rapor' ORDER BY k.idx DESC LIMIT 1", c)
        p = donem(r) if r else 0
        p = p // 100 * 10 + p % 100 // 3
        if p and (c not in m or p >= m[c][1] + 10):
            todo.append((c, r["idx"], p))
    n, why = 0, ""
    for c, idx, p in todo[:limit]:
        ctx.step(n, min(len(todo), limit), c)
        try:
            with _turn:
                x = statement(idx)
        except FetchError as e:
            if not n:
                raise
            why = e.message()
            break
        if x["nmp"] is not None:
            m[c] = [idx, p, x["nmp"], x["assets"]]
        n += 1
        ctx.sleep(GAP)
    if n:
        cache.write(fin.TMS, m, "KAP", tr.iso(cal.today()))
        fin.forget()
    if len(todo) > n:
        ctx.again(3600)
    return (f"{n} şirketin raporu okundu" + (f". Durdu: {why}" if why else "")) if n else "belirsiz şirket yok"


def table_of(kind: str) -> Tuple[Dict[str, list], str]:
    """Saklanan toplu tablo ve günü. Yoksa boş."""
    r = _tab.get(kind)
    x = mdb.val("SELECT fetched FROM kv WHERE k=?", f"kapo:{kind}")
    if x is None:
        return {}, ""
    if r is None or r[0] != x:
        v = cache.read(f"kapo:{kind}")
        if v is None:
            return {}, ""
        r = _tab[kind] = (x, v[0], v[2])
    return r[1], r[2]


_tab: Dict[str, tuple] = {}


def sheet(x: Dict[str, Any]) -> Dict[str, list]:
    """Şirket sayfasının satırları; ortak, istirak, kurul ve dolasim toplu tablolarla (compact) aynı biçimdedir."""
    s = lambda v: "" if v is None or tr.fold(str(v)) in _BLANK else str(v)
    rows = lambda k: [r for r in x.get(k) or [] if isinstance(r, dict)]
    who = lambda k: [r for r in rows(k) if s(r.get("shareholder")) and not tr.fold(r["shareholder"]).startswith("toplam")]
    return {
        "ortak": [[r["shareholder"], num(r.get("shareInCapital")), rate(r.get("ratioInCapital")), rate(r.get("votingRightRatio"))] for r in who("acc5_sermayede_dogrudan")],
        "dolayli": [[r["shareholder"], num(r.get("shareInCapital")), rate(r.get("ratioInCapital")), rate(r.get("votingRightRatio"))] for r in who("acc5_son_durum_sermayeye")],
        "istirak": [[r["companyTitle"], tr.shorten(s(r.get("scopeOfActivitiesOfCompany")), 160), num(r.get("paidInOrIssuedCapital")), num(r.get("capitalShareOfCompany")), s(r.get("monetaryUnit")), rate(r.get("ratioOfCapitalShareOfCompany")), s(r.get("relationWithTheCompany"))[:40]]
                    for r in rows("acc7_bagli_ortakliklar") if s(r.get("companyTitle"))],
        "kurul": [[r["nameSurname"], s(r.get("personWhoBehavesOnBehalfOfLegalPersonBoardMember")), s(r.get("title")), s(r.get("profession"))[:60], day8(r.get("firstChosenDate")), int(tr.fold(s(r.get("executiveOrNon"))) == "icrada gorevli"),
                   int(tr.fold(s(r.get("independentBoardMemberOrNot"))) == "bagimsiz uye"), rate(r.get("shareInCapital")), tr.shorten(s(r.get("currentPositionsHeldOutsideTheCompany")), 300), tr.shorten(s(r.get("committeesChargedAndTask")), 120)] for r in rows("acc6_yonetim_kurulu_uyeleri") if s(r.get("nameSurname"))],
        "dolasim": [[s(r.get("isin"))] + [num(r.get(k)) for k in ("totalShares", "nonTradedShares", "tradedShares", "exclSharesC", "exclSharesDE", "actualSharesOutstanding")] + [rate(r.get("actualOutstandingSharesRatio"))] for r in rows("acc5_fiili_dolasimdaki_pay")],
        "yonetici": [[r["nameSurname"], s(r.get("title")), s(r.get("profession")), tr.shorten(s(r.get("currentPositionsHeldOutsideTheCompany")), 300)] for r in rows("acc6_yonetimde_soz_sahibi") if s(r.get("nameSurname"))],
        "grup": [[s(r.get("shareGroup")), num(r.get("nominalValueOfShares")), rate(r.get("ratioToTotalCapital")), s(r.get("typeOfPrivilege")), s(r.get("exchangeTradedOrNot"))] for r in rows("acc5_sermayeyi_temsil_eden")],
        "iletisim": [[r["nameSurname"], s(r.get("position")), s(r.get("phone")), s(r.get("email"))] for r in rows("acc1_yatirimci_iliskileri") if s(r.get("nameSurname"))]}


def day8(s) -> Optional[int]:
    """20210326000000 → 20210326"""
    m = re.match(r"^(19|20)\d{6}", str(s or ""))
    return int(m.group(0)) if m else None


_net: Dict[str, Any] = {}


def web() -> dict:
    """Haftalık tablolardan borsa şirketleri arasındaki bağlar. Kod, şirketin ana pay grubudur.
    own: ortak → [(kod, oran, oy, pay, ad)] · sits: kişi → [(kod, unvan, bağımsız mı, ad)] · code: şirket adı → kod · of/board: kod → satırlar"""
    a, b, c = table_of("ortak")[0], table_of("kurul")[0], table_of("istirak")[0]
    stamp = tuple((_tab.get(k) or (0,))[0] for k in ("ortak", "kurul", "istirak"))
    if _net.get("stamp") == stamp:
        return _net["v"]
    code, link = {}, {}
    for r in inst.equities():
        m = r.get("meta") or {}
        k = inst.main_class(r["code"])
        if m.get("title"):
            code.setdefault(key_of(m["title"]), k)
        if m.get("link"):
            link.setdefault(m["link"], k)
    own, sits = {}, {}
    of = {link[x]: rs for x, rs in a.items() if x in link}
    board = {link[x]: rs for x, rs in b.items() if x in link}
    subs = {link[x]: rs for x, rs in c.items() if x in link}
    for k, rs in of.items():
        for r in rs:
            n = key_of(r[0])
            if n and not n.startswith("diger") and r[2]:
                own.setdefault(n, []).append((k, r[2], r[3], r[1], r[0]))
    for k, rs in board.items():
        for r in rs:
            sits.setdefault(key_of(r[0]), []).append((k, r[2], r[6], r[0]))
    _net.update(stamp=stamp, v={"own": own, "sits": sits, "code": code, "of": of, "board": board, "subs": subs})
    return _net["v"]

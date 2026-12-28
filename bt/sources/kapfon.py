"""KAP: fonların portföy dağılım raporları (liste, ek, PDF'teki hisse tablosu).

Rapor ayda bir (serbest fonlarda haftada bir) PDF olarak yayımlanır; her portföy şirketinin düzeni başkadır. Okuyucu sütun başlığına değil
hesaba dayanır: bir satırda adet × fiyat = değer eşitliğini kuran üç sayı aranır, adetten hemen sonra gelen sayı alış maliyetidir.
Yapı Kredi düzeninde fiyat ve maliyet yoktur; Ziraat düzeninde dar hücreler alt satıra taşar ve sağ kenarlarından birleştirilir.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import fetch
from .kap import BASE

API = BASE + "/api"
SUBJECT = "Portföy Dağılım Raporu"
FULL = 2000                                              # liste yanıtı bu sayıda kesilir, devamı ancak dar tarihle gelir
Piece = Tuple[float, float, float, float, str]           # (y, x, bitiş x, boy, metin)


# --- KAP uçları ----------------------------------------------------------------------------------------------
def reports(d0: dt.date, d1: dt.date) -> List[dict]:
    """İki gün arasında yayımlanan portföy dağılım raporları: {idx, code, name, ts, year, week, month}. Kodu borsa fonlarında borsa kodudur."""
    v = fetch("kap", API + "/disclosure/funds/byCriteria", body={"fromDate": d0.isoformat(), "toDate": d1.isoformat()}, expect="json", timeout=60).json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, "Fon bildirimleri beklenen biçimde değil", source="KAP")
    if len(v) >= FULL and d1 > d0:
        mid = d0 + (d1 - d0) // 2
        return reports(d0, mid) + reports(mid + dt.timedelta(days=1), d1)
    return [r for r in map(_report, v) if r]


def _report(x: Any) -> Optional[dict]:
    if not isinstance(x, dict) or x.get("subject") != SUBJECT or not x.get("attachmentCount"):
        return None
    m = re.match(r"^(\d\d)\.(\d\d)\.(\d{4}) (\d\d:\d\d)", str(x.get("publishDate") or ""))
    k = re.match(r"^(\d{1,2})\. (Ay|Hafta)", str(x.get("ruleType") or ""))
    code, idx, year = str(x.get("fundCode") or "").strip().upper(), x.get("disclosureIndex"), x.get("year")
    if not m or not k or not code or not isinstance(idx, int) or not isinstance(year, int):
        return None
    n = int(k.group(1))
    return {"idx": idx, "code": code, "name": str(x.get("kapTitle") or "").strip(), "ts": f"{m.group(3)}-{m.group(2)}-{m.group(1)} {m.group(4)}", "year": year,
            "month": n if k.group(2) == "Ay" else 0, "week": n if k.group(2) == "Hafta" else 0}


def week_end(year: int, week: int) -> dt.date:
    """KAP'ın hafta numarasının cuması: sıfırıncı hafta yılın ilk ISO haftasıdır (2026'nın 48. haftası 30 Kasım - 4 Aralık)."""
    d = dt.date(year, 1, 4)
    return d - dt.timedelta(days=d.weekday()) + dt.timedelta(days=7 * week + 4)


def attachments(idx: int) -> List[dict]:
    """Bildirimin ekleri: {id, name, ext}."""
    v = fetch("kap", f"{API}/notification/attachment-detail/{int(idx)}", expect="json", timeout=45).json()
    x = v[0] if isinstance(v, list) and v and isinstance(v[0], dict) else None
    if x is None:
        raise FetchError(errors.CONTRACT, "Bildirim beklenen biçimde değil", source="KAP")
    return [{"id": str(a["objId"]), "name": str(a.get("fileName") or ""), "ext": str(a.get("fileExtension") or "").lower().lstrip(".")}
            for a in x.get("attachments") or [] if isinstance(a, dict) and a.get("objId")]


def document(oid: str) -> bytes:
    b = fetch("kap", f"{API}/file/download/{oid}", expect="pdf", timeout=60).body
    if b"%PDF" not in b[:1024]:
        raise FetchError(errors.CONTRACT, "Ek PDF değil", source="KAP")
    return b


# --- satır ve hücre ------------------------------------------------------------------------------------------
_CODE = re.compile(r"^([A-Z][A-Z0-9]{2,5})(?:\.([A-Z]{1,2}))?$")
_ISIN = re.compile(r"\b(TR[A-Z][A-Z0-9]{8}[0-9A-Z]|(?:US|GB|DE|IE|FR|NL|CH|LU|JE|KY|CA)[A-Z0-9]{9}\d)\b")
_NUMBER = re.compile(r"^-?\(?\d[\d.,]*\)?$")
_PART = re.compile(r"^[\d.,%-]+$")
_DATE = re.compile(r"^\d{1,2}[./]\d{1,2}[./](?:20)?\d\d$")
_TOTAL = re.compile(r"(?i)^(?:ana |ara )?grup(?= |$)|^toplam[ıi]?\b")
_BEGIN = re.compile(r"(?i)portf[öo]y de[ğg]er[iı](?: |$)")
_END = re.compile(r"(?i)^(?:IV|4) ?[-.)–]* ?-? ?(?:fon )?toplam de[ğg]er")
_PORT = re.compile(r"(?i)^a ?[-.)–]+ ?fon portf[öo]y de[ğg]er")
_LENT = re.compile(r"(?i)ödünç|opsiyon|v[iı]op|türev|futures|teminat|varant|rüçhan")
MONTHS = {tr.fold(m): i for i, m in enumerate(tr.AYLAR, 1)}


class Cell:
    __slots__ = ("x", "x2", "s")

    def __init__(self, x: float, x2: float, s: str):
        self.x, self.x2, self.s = x, x2, s


def lines(page: Iterable[Piece]) -> List[List[Cell]]:
    """Yazı parçalarını konumlarına göre satıra, aralarındaki boşluğa göre hücreye ayırır."""
    rows: List[list] = []
    for p in sorted(page, key=lambda q: -q[0]):
        r = next((r for r in rows[-6:] if abs(r[0] - p[0]) <= 0.35 * max(p[3], 4)), None)
        if r is None:
            rows.append([p[0], [p]])
        else:
            r[1].append(p)
    out = []
    for _, ps in rows:
        cells: List[Cell] = []
        for _, x, x2, size, s in sorted(ps, key=lambda q: q[1]):
            gap = x - cells[-1].x2 if cells else 0
            if not cells or gap > 0.75 * size:
                cells.append(Cell(x, x2, s))
                continue
            c = cells[-1]
            c.s += (" " if gap > 0.12 * size and not c.s.endswith(" ") and not s.startswith(" ") else "") + s
            c.x2 = max(c.x2, x2)
        for c in cells:
            c.s = re.sub(r"\s+", " ", c.s).strip()
        cells = [c for c in cells if c.s]
        if cells:
            out.append(cells)
    return out


def _code(cells: List[Cell]) -> Optional["re.Match"]:
    """Satırın borsa kodu: ilk sözcük; para birimiyle başlayan düzende (Rota, Perform) ortadaki tek başına duran kod."""
    m = _CODE.match(cells[0].s.split()[0])
    if m and m.group(1) in ("TRY", "TRL", "USD", "EUR", "GBP") and len(cells) > 3:
        return next((k for k in (_CODE.match(c.s) for c in cells[2:6]) if k and len(k.group(1)) >= 4), None) or m
    return m


def dotted(texts: Iterable[str]) -> bool:
    """Belgede ondalık ayırıcı nokta mı (1,234.56), virgül mü (1.234,56)?"""
    us = eu = 0
    for s in texts:
        for t in s.split():
            us += bool(re.match(r"^-?\d{1,3}(?:,\d{3})+\.\d+$", t))
            eu += bool(re.match(r"^-?\d{1,3}(?:\.\d{3})+,\d+$", t))
    return us > eu


def value(s: str, us: bool) -> Optional[float]:
    t = s.replace("%", "").strip()
    if not _NUMBER.match(t):
        return None
    neg = t[0] in "-(" or t.endswith(")")
    t = t.strip("-()")
    t = t.replace(",", "") if us else t.replace(".", "").replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


# --- rapor ---------------------------------------------------------------------------------------------------
class _Row:
    """Bir menkul kıymetin tek satıra indirilmiş hâli; alt satıra taşan parçalar sağ kenarı aynı olan hücreye eklenir."""
    def __init__(self, cells: List[Cell], group: str, total: bool = False):
        self.cells, self.group, self.total = [Cell(c.x, c.x2, c.s) for c in cells], group, total
        self.extra: List[str] = []

    def add(self, cells: List[Cell]) -> None:
        for c in cells:
            if _PART.match(c.s):
                q = [k for k in self.cells if abs(k.x2 - c.x2) <= 2.0 and re.search(r"[\d.,]$", k.s)]
                if q:
                    q[-1].s += c.s
                    continue
            self.extra.append(c.s)

    def text(self) -> str:
        return " ".join([c.s for c in self.cells] + self.extra)

    def numbers(self, us: bool, join: bool = False) -> List[Optional[float]]:
        """Soldan sağa sayılar; tarihin ve sözleşme numarasının yeri None ile tutulur. `join`: hücresine sığmayıp soluna taşan ilk basamaklar sonrakine eklenir ("86" "6.788.821,000")."""
        out: List[Optional[float]] = []
        cells = self.cells
        if join:
            cells = []
            for c in self.cells:
                a = cells[-1] if cells else None
                if a is not None and re.match(r"^-?\d{1,2}$", a.s) and re.match(r"^\d{1,2}[.,]\d{3}", c.s) and len(a.s.lstrip("-")) + len(re.split(r"[.,]", c.s)[0]) <= 3 and c.x - a.x2 < 20:
                    cells[-1] = Cell(a.x, c.x2, a.s + c.s)
                else:
                    cells.append(c)
        for c in cells:
            for t in c.s.split():
                if _DATE.match(t) or _LONG.match(t):
                    out.append(None)
                else:
                    v = value(t, us)
                    if v is not None:
                        out.append(v)
        return out


_LONG = re.compile(r"^\d{6,}$")                          # ayırıcısı olmayan uzun sayı: borsa sözleşme numarası


def _triple(v: List[Optional[float]]) -> Optional[Tuple[int, int, int]]:
    """adet × fiyat = değer eşitliğini kuran sayıların yerleri; birden çok varsa değeri en büyük, fiyatı en sağdaki."""
    best = None
    for k in range(2, len(v)):
        z = v[k]
        if not z:
            continue
        for j in range(1, k):
            p = v[j]
            if not p or p < 0:
                continue
            for i in range(j):
                n = v[i]
                if n and abs(n * p - z) <= max(0.02, 1e-6 * abs(n), 1e-7 * abs(z)):
                    if best is None or (abs(z), j) > best[0]:
                        best = ((abs(z), j), (i, j, k))
    return best[1] if best else None


def read(pages: Iterable[Iterable[Piece]]) -> Dict[str, Any]:
    """Raporun okunan hâli: {code, d, total, port, rows, sums, whole}.

    rows: {code, sfx, isin, n (adet), cost (birim alış), px, val, w (fondaki yüzde), grp}; aynı hisse her alış için ayrı satırda olabilir.
    sums: basılı ara toplamı olan her grup için (ilk satır, son satır, basılı değer, satırların toplamı). whole: tablonun sonuna gelindi mi.
    total: fonun toplam değeri (borçlar düşülmüş); port: fon portföy değeri (düşülmemiş), TEFAS dağılım yüzdelerini buna böler.
    """
    head: List[str] = []
    rows: List[_Row] = []
    group, cur, on, done, left, port, after = "", None, False, False, 1e9, "", 0
    for page in pages:
        for cells in lines(page):
            s = " ".join(c.s for c in cells)
            if not on:
                head.append(s)
                on = len(head) > 8 and bool(_BEGIN.search(s)) and not re.search(r"\d,\d|\d\.\d", s)
                continue
            if done:                                     # tablodan sonraki toplamlar: yalnız fon portföy değeri aranır
                after += 1
                port = s if _PORT.match(s) else port
                if port or after > 20:
                    break
                continue
            if _END.match(s):
                done = True
                continue
            digits = sum(1 for c in cells for t in c.s.split() if _NUMBER.match(t) and not _DATE.match(t))
            m = _code(cells)
            if _TOTAL.match(s) and not (cur is not None and cur.total and re.match(r"(?i)^toplam", s) and re.search(r"(?i)grup\b", cur.cells[0].s) and "oplam" not in cur.text().lower()):
                cur = _Row(cells, group, True)
                rows.append(cur)
            elif m and digits >= 3 and cells[0].x <= left + 6:             # ihraççı adının alt satıra taşan parçası da kod gibi durabilir ("METAL")
                left = min(left, cells[0].x)
                cur = _Row(cells, group)
                rows.append(cur)
            elif digits == 0 and len(cells) == 1 and not _ISIN.search(s) and (cur is None or cur.total or cells[0].x < cur.cells[0].x + 1) and re.match(r"(?i)^(?:[a-zçğş]{1,2} ?[.)-]+|hisse|pay |ödünç|g\.\d)", s):
                group = s                                # "HİSSE SENETLERİ", "Hisse Türk", "A.PAY", "Ödünç Verilen"
            elif len(cells) > 1 and re.match(r"(?i)^[a-zçğş]{1,2} ?[.)] ?[a-zçğıöşü]", s) and digits == 0:
                group = s
            elif cur is not None and (cur.total or _ISIN.search(cur.text())) and digits >= 3 and _ISIN.search(s):
                cur = None                               # borsa kodu olmayan kıymet (bono): önceki satırın devamı değildir
            elif cur is not None:
                cur.add(cells)
        if port or after > 20:
            break
    us = dotted([c.s for r in rows for c in r.cells] + head)
    out: List[dict] = []
    sums, at = [], 0
    for r in rows:
        v = r.numbers(us)
        if r.total:
            x = [q for q in v if q]
            mine = sum(q["val"] for q in out[at:])
            if mine and x:
                sums.append((at, len(out), min(x, key=lambda q: abs(q - mine)), mine))
            at = len(out)
            continue
        m = _code(r.cells)
        t, j = _triple(v), r.numbers(us, True)
        if len(j) != len(v):
            u = _triple(j)
            if u and (not t or abs(j[u[2]]) > abs(v[t[2]])):
                v, t = j, u
        i = _ISIN.search(r.text())
        q = {"code": m.group(1), "sfx": m.group(2) or "", "isin": i.group(1) if i else "", "grp": r.group, "n": 0.0, "cost": None, "px": None, "val": 0.0, "w": None}
        if t:
            a, b, c = t
            cost = next((z for z in v[a + 1:b] if z is not None), None) if b > a + 1 else None
            tail = [z for z in v[c + 1:] if z is not None]
            q.update(n=v[a], px=v[b], val=v[c], cost=cost if cost and cost > 0 else None, w=tail[-1] if tail else None)
        else:
            z = [k for k in v if k is not None]
            if len(z) == 3 and z[1] and abs(z[2]) <= 200:                      # fiyat sütunu olmayan düzen: adet, değer, yüzde
                q.update(n=z[0], val=z[1], w=z[2], px=round(z[1] / z[0], 6) if z[0] else None)
            else:
                q["bad"] = True
        out.append(q)
    z = [k for k in (value(t, us) for t in port.split()) if k and k > 1000]
    return {**_front(head, us), "port": z[0] if z else None, "rows": out, "sums": sums, "whole": done}


def _front(head: List[str], us: bool) -> Dict[str, Any]:
    """Kapaktaki fon kodu, dönem sonu ve fon toplam değeri. Haftası numarayla yazılmış raporda gün çıkmaz (0): hafta KAP kaydından bilinir."""
    code = ""
    for s in head[:6]:
        m = re.match(r"^\(?([A-Z][A-Z0-9]{2})\)? ?-", s) or re.match(r"^\(([A-Z][A-Z0-9]{2})\) ", s) or re.search(r"(?i)fonun ad[ıi] ?:? *\(?([A-Z][A-Z0-9]{2})\)? ?-", s)
        if m:
            code = m.group(1)
            break
    d, top = 0, " · ".join(head[:4])
    days = [(int(c), int(b), int(a)) for a, b, c in re.findall(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](20\d\d)", top)]
    days = [y * 10000 + m * 100 + g for y, m, g in days if 1 <= m <= 12 and 1 <= g <= 31]
    f = tr.fold(top)
    word = re.findall(r"(\d{1,2}) (" + "|".join(MONTHS) + r") (20\d\d)", f)
    month = re.findall(r"\b(" + "|".join(MONTHS) + r")[ -]+(20\d\d)", f)
    if days:
        d = max(days)
    elif word:
        d = int(word[-1][2]) * 10000 + MONTHS[word[-1][1]] * 100 + int(word[-1][0])
    elif month and "hafta" not in f:
        mo, y = MONTHS[month[-1][0]], int(month[-1][1])
        d = tr.ymd(dt.date(y + mo // 12, mo % 12 + 1, 1) - dt.timedelta(days=1))
    total = None
    for i, s in enumerate(head[:18]):
        if re.search(r"(?i)toplam de[ğg]er", s):
            z = [value(t, us) for q in ([s] if re.search(r"\d[.,]\d", s) else head[i + 1:i + 3]) for t in q.split()]
            z = [k for k in z if k and k > 1000]
            if z:
                total = z[0]
                break
    return {"code": code, "d": d, "total": total}

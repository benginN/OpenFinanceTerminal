"""Yapıştırılan işlem tablosu (aracı kurum ekstresi, Excel, CSV) → işlem satırları.

Yanlış okunan bir sayı portföyü sessizce bozar. Bu yüzden sütun adı, ayraç, sayı ve tarih yazımı bütün tabloya bakılarak bulunur;
iki türlü okunabilen ne varsa önizlemede söylenir. Kullanılmayan sütunların adı da döner.

Aynı ad iki kurumda iki ayrı şey demektir (“İşlem Türü” birinde yön, ötekinde “Piyasa Emri”): yön ve sembol sütunu, adına uyanlar arasında
içeriği en çok tanınandır. PDF'ten kopyalanmış, sütunu kalmamış satırlarda adet, fiyat ve tutar birbirini doğruluyorsa okunur.
"""
from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import sheet, tr
from ..core.errors import UserError
from . import borsa, inst, kurum, pf

MOST = 5000                                  # tek seferde en çok satır
# Alan → tanınan sütun adları, tercih sırasıyla: emir ve gerçekleşme birlikte yazılmışsa gerçekleşen alınır
HEAD = {
    "d": ("gerceklesme tarihi", "gerceklesme zamani", "islem tarihi", "islem zamani", "islem tarih", "islem tarihi saati", "tarih saat", "tarih", "trade date", "date", "date time", "datetime", "date utc", "gun", "emir tarihi", "emir zamani", "zaman"),
    "typ": ("islem turu", "islem tipi", "islem yonu", "alis satis", "al sat", "a s", "yon", "yonu", "side", "action", "islem", "islem tanimi", "islem aciklamasi", "islem adi", "alim satim", "emir yonu", "emir tipi", "emir turu", "tur", "tip", "type", "transaction type"),
    "sym": ("sembol", "hisse kodu", "menkul kiymet kodu", "menkul kodu", "kiymet kodu", "pay kodu", "fon kodu", "isin", "kod", "hisse", "menkul kiymet", "menkul", "kiymet", "enstruman", "symbol", "ticker", "instrument", "pair", "varlik", "pay", "fon", "sozlesme kodu", "sozlesme", "kontrat", "hisse senedi", "hisse adi", "menkul adi", "menkul tanimi", "menkul kiymet adi", "menkul kiymet tanimi", "fon adi"),
    "qty": ("gerceklesen adet", "gerceklesen miktar", "gerceklesen lot", "islem adedi", "islem miktari", "adet", "miktar", "lot", "quantity", "qty", "nominal", "nominal tutar", "pay adedi", "pay sayisi", "hisse adedi", "executed", "filled", "filled qty", "shares", "gerceklesen", "emir adedi", "emir miktari"),
    "px": ("gerceklesen fiyat", "ortalama islem fiyati", "gerceklesen ortalama fiyat", "gerceklesme fiyati", "ortalama fiyat", "ort fiyat", "islem fiyati", "birim fiyat", "fiyat", "fiyati", "ortalama", "price", "t price", "avg price", "average price", "fill price", "trade price", "pay fiyati", "emir fiyati"),
    "fee": ("komisyon", "komisyon tutari", "komisyon bsmv", "komisyon ve bsmv", "komisyon toplami", "islem ucreti", "ucret", "masraf", "fee", "fees", "commission", "comm fee", "comm"),
    "tax": ("vergi", "stopaj", "stopaj tutari", "bsmv", "tax"),
    "amt": ("islem tutari", "tutar", "islem hacmi", "hacim", "brut tutar", "net tutar", "toplam tutar", "gerceklesen tutar", "islem bedeli", "toplam", "amount", "proceeds", "total"),
    "ccy": ("para birimi", "doviz cinsi", "islem para birimi", "currency", "para", "doviz", "pb"),
    "fx": ("doviz kuru", "islem kuru", "kur", "fx", "fx rate"),
    "note": ("aciklama", "not", "note", "description"),
    "state": ("durum", "emir durumu", "islem durumu", "status", "statu"),
}
VALOR = ("valor", "valor tarihi", "takas tarihi", "settlement date", "value date")
NAME = {"d": "Tarih", "typ": "İşlem", "sym": "Sembol", "qty": "Adet", "px": "Fiyat", "fee": "Komisyon", "tax": "Vergi", "amt": "Tutar", "fx": "Kur"}
NUMS = ("qty", "px", "fee", "tax", "amt", "fx")
_RANK = {w: (k, i) for k, ws in HEAD.items() for i, w in enumerate(ws)}
_DEAD = re.compile(r"^red$|\b(iptal\w*|reddedil\w*|red edildi|beklemede|bekliyor|bekleyen|iletildi|gecersiz|basarisiz|silindi|silinmis|suresi doldu|cancel\w*|reject\w*|pending|expired)\b")
_PART = re.compile(r"\b(kismen|kismi|partial\w*)\b")
_FREE = re.compile(r"\b(bedelsiz\w*|bonus)\b")
_UNIT = re.compile(r"(?i)\s*(adet|lot|pay|tl|try|usd|usdt|usdc|eur|gbp|gr|gram|₺|\$|€|£)\.?$")
_COIN = re.compile(r"^([-−]?[\d.,]+)\s*([A-Z]{2,6})$")                  # kripto borsası: 0.0100BTC
_SIGN = re.compile(r"^[₺$€£]\s*")
_TIME = re.compile(r"[T\s,\-–]+\d{1,2}[:.]\d{2}(?:[:.]\d{2}(?:[.,]\d+)?)?\s*(?:[AaPp][Mm])?\s*Z?$")


def _norm(s: str) -> str:
    """Sütun adı: küçük harf, noktalama ve para birimi atılmış. “Fiyat (TL)” → fiyat, “Alış/Satış” → alis satis"""
    s = re.sub(r"[^a-z0-9]+", " ", tr.fold(s or "")).strip()
    return re.sub(r"\s+(tl|try|usd|eur)$", "", s)


def _cells(line: str, sep: str) -> List[str]:
    return [c.strip() for c in next(csv.reader(io.StringIO(line), delimiter=sep), [])]


def _find(ls: Sequence[str]) -> Optional[Tuple[int, str]]:
    """(başlık satırı, ayraç): en çok sütun adı tanınan satır; tarih sütunu olmadan başlık sayılmaz."""
    best = None
    for i, ln in enumerate(ls[:25]):
        for sep in ";\t|,":
            ws = [_norm(c) for c in _cells(ln, sep)] if sep in ln else []
            ks = {_RANK[w][0] for w in ws if w in _RANK} | ({"d"} if any(w in VALOR for w in ws) else set())
            if len(ks) >= 3 and "d" in ks and (best is None or len(ks) > best[0]):
                best = (len(ks), i, sep)
    return best and best[1:]


def _share(rows: Sequence[Sequence[str]], j: int, known) -> float:
    """Sütunun dolu hücrelerinden tanınanların oranı; ilk 200 satıra bakılır."""
    xs = [r[j] for r in rows[:200] if j < len(r) and r[j].strip(" -–")]
    seen = {x: bool(known(x)) for x in set(xs)}
    return sum(seen[x] for x in xs) / len(xs) if xs else 0.0


def _known(x: str) -> bool:
    """Sembol olarak tanınıyor mu? Ağa çıkmaz."""
    return bool(inst.find(x) or pf.guess(x) or pf.deriv(tr.upper(x)) or pf.renamed("EQ:" + tr.upper(x), 0) != "EQ:" + tr.upper(x))


TEST = {"typ": pf.typ_of, "sym": _known}


def _columns(head: Sequence[str], rows: Sequence[Sequence[str]]) -> Tuple[Dict[str, int], List[str], List[str]]:
    """(alan → sütun, kullanılmayan sütun adları, notlar). Aynı alana uyan birden çok sütunda yön ve sembol içeriğe, ötekiler listedeki sıraya göre seçilir."""
    fit: Dict[str, List[Tuple[int, int]]] = {}
    for j, h in enumerate(head):
        k = _RANK.get(_norm(h))
        if k:
            fit.setdefault(k[0], []).append((k[1], j))
    col, notes = {}, []
    for k, xs in fit.items():
        test = TEST.get(k) or (lambda x: re.search(r"\d", x))
        col[k] = min(xs, key=lambda q: (-round(_share(rows, q[1], test), 1) if k in TEST else not _share(rows, q[1], test), q[0]))[1]
    if "d" not in col:
        col["d"] = next(j for j, h in enumerate(head) if _norm(h) in VALOR)
    for k, test in TEST.items():                                      # adı tanınmayan sütun, içeriği tanınıyorsa kullanılır
        if k not in col or not _share(rows, col[k], test):
            free = [(s, -j) for j in range(len(head)) if j not in col.values() for s in [_share(rows, j, test)] if s >= 0.8]
            if free:
                col[k] = -max(free)[1]
                notes.append(f"{NAME[k]}, “{head[col[k]]}” sütunundan okundu.")
    return col, [h for j, h in enumerate(head) if h and j not in col.values()], notes


def _bare(s: str) -> str:
    """Birimi atılmış sayı metni: “1.000 Adet” → 1.000, “₺285,50” → 285,50"""
    s = _SIGN.sub("", (s or "").replace("\u00a0", " ").strip())
    while _UNIT.search(s) and re.search(r"\d", s):
        s = _UNIT.sub("", s)
    m = _COIN.match(s.strip())
    return m[1] if m else s.strip()


def _lines(text: str) -> Tuple[List[str], List[int]]:
    """(dolu satırlar, metindeki sıraları). Tırnak içinde alt satıra geçen Excel hücresi tek satırda birleştirilir."""
    out, num, held, at = [], [], "", 0
    for i, x in enumerate((text or "").lstrip("\ufeff").splitlines(), 1):
        held, at = (held + " " + x, at) if held else (x, i)
        if held.count('"') % 2 and len(held) < 2000:
            continue
        if held.strip(" ;,|\t"):
            out.append(held)
            num.append(at)
        held = ""
    if held.strip(" ;,|\t"):
        out.append(held)
        num.append(at)
    return out, num


def _number(s: str, style: str):
    """Hücredeki sayı: İngilizce yazımda float, ötekinde pf.num'un okuyacağı metin. (100) ve 100- muhasebe yazımında eksidir."""
    v = _bare(s)
    if not re.search(r"\d", v):
        return v
    m = re.match(r"^\((.+)\)$|^(.+?)[-−]$", v)
    v = "-" + (m[1] or m[2]) if m else v.lstrip("+").replace("−", "-")
    return float(v.replace(",", "")) if style == "en" and re.match(r"^-?(\d[\d,]*\.?\d*|\.\d+)$", v) else v


def _style(xs: Sequence[str]) -> Tuple[str, bool]:
    """(sayı yazımı tr | en | "", tek ayraçlı üçlü küme var mı). 143,50 Türkçe, 143.50 ve 1,234.56 İngilizce; 1.000 ile 1,000 tek başına belirsizdir."""
    t = e = 0
    dim = False
    for x in xs:
        x = re.sub(r"[^\d.,]", "", x)
        c, p = x.rfind(","), x.rfind(".")
        if c >= 0 and p >= 0:
            t, e = t + (c > p), e + (p > c)
        elif c >= 0 or p >= 0:
            q = "," if c >= 0 else "."
            if re.match(r"^[1-9]\d{0,2}(?:[.,]\d{3})+$", x):
                dim = dim or q == ","
                if x.count(q) > 1:                                     # 1,234,567 yalnız binlik olabilir
                    t, e = t + (q == "."), e + (q == ",")
            else:
                t, e = t + (q == ","), e + (q == ".")
    return ("tr" if t and not e else "en" if e and not t else ""), dim


def _month_first(xs: Sequence[str]) -> Tuple[Optional[bool], bool]:
    """Eğik çizgili tarihlerde (ay önce mi, belirsiz mi). 12'den büyük sayı hangi yandaysa gün odur."""
    ms = [re.match(r"^(\d{1,2})/(\d{1,2})/\d{2,4}\b", x) for x in xs]
    ps = [(int(m[1]), int(m[2])) for m in ms if m]
    a, b = any(x > 12 for x, _ in ps), any(y > 12 for _, y in ps)
    return (b and not a), bool(ps) and not a and not b


_GUNLU = re.compile(r"\b(date|time|datum|fecha|data|tarih\w*|valor|zaman|saat)\b")


def _tablo(rows: Sequence[Sequence]) -> str:
    """Excel sayfası → CSV metni. Tarih sütunundaki gün sayısı tarihe çevrilir; sayı ondalık noktasıyla yazılır."""
    bas = next(({j for j, h in enumerate(r) if isinstance(h, str) and _GUNLU.search(kurum.norm(h))} for r in rows[:60] if sum(isinstance(h, str) and bool(h.strip()) for h in r) >= 3 and any(isinstance(h, str) and _GUNLU.search(kurum.norm(h)) for h in r)), set())
    o = io.StringIO()
    w = csv.writer(o)
    for r in rows:
        w.writerow(["" if v is None else tr.iso(sheet.serial(v)) if j in bas and isinstance(v, float) and 20000 < v < 80000 else (repr(int(v)) if v == int(v) else repr(v)) if isinstance(v, float) else str(v) for j, v in enumerate(r)])
    return o.getvalue()


def metin(b: bytes) -> str:
    """Kullanıcının dosyası → read'in okuyacağı metin: CSV ve düz metin (UTF-8, UTF-16, Windows Türkçe), Excel (xlsx, xls) ve kimi kurumun .xls adıyla verdiği HTML tablo."""
    if b[:4] == b"%PDF":
        raise UserError("PDF dosyası okunmuyor", hint="PDF'yi aç, tablonun metnini seçip kopyala ve aşağıdaki kutuya yapıştır. Kurumun CSV ya da Excel dökümü veriyorsa onu kullan.")
    try:
        if b[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                if sum(i.file_size for i in z.infolist()) > 80 << 20:      # küçük görünüp açılınca belleği dolduran dosya
                    raise UserError("Excel dosyası çok büyük; daha kısa bir tarih aralığıyla yeniden al")
            xs = [_tablo(r) for r in sheet.xlsx(b).values()]
        elif b[:4] == b"\xd0\xcf\x11\xe0":
            xs = [_tablo(r) for r in sheet.xls(b).values()]
        else:
            xs = []
    except UserError:
        raise
    except Exception:                                                  # bozuk ya da parolalı dosya her türlü hatayı verebilir
        raise UserError("Excel dosyası açılamadı", hint="Parolalıysa parolasını kaldır ya da Excel'de açıp CSV olarak kaydet.")
    if xs:
        return next((t for t in xs if kurum.tani(t)), None) or next((t for t in xs if _find(_lines(t)[0])), None) or max(xs, key=len)
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        t = b.decode("utf-16", "replace")
    else:
        try:
            t = b.decode("utf-8-sig")
        except UnicodeDecodeError:
            t = b.decode("cp1254", "replace")
    if "\x00" in t:
        raise UserError("Bu dosya bir tablo değil", hint="Kurumunun CSV ya da Excel dökümünü seç.")
    if re.search(r"<t[dh][ >]", t[:20000], re.I):
        o = io.StringIO()
        csv.writer(o).writerows([html.unescape(re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.I | re.S)] for r in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.I | re.S))
        return o.getvalue()
    return t


def read(text: str, esle: Optional[Dict[str, str]] = None) -> dict:
    """{rows: [{n satır no, raw, t işlem ya da None, err, warn, info, skip neden atlandığı}], unused: kullanılmayan sütunlar, notes: tablo hakkında söylenecekler}
    Biçimi bilinen kurum dosyası kendi kurallarıyla okunur (kurum.py); esle: kullanıcının sembolünü yazdığı kodlar."""
    z = kurum.oku(text, esle)
    if z is not None:
        return z
    ls, num = _lines(text)
    if not ls:
        raise UserError("Yapıştırılan metin boş")
    if len(ls) > MOST:
        raise UserError(f"Tek seferde en çok {tr.fmt(MOST, 0)} satır eklenebilir")
    notes: List[str] = []
    at = _find(ls)
    if at:
        i0, sep = at
        head, num, width = _cells(ls[i0], sep), num[i0 + 1:], 0
        rows = [_cells(x, sep) for x in ls[i0 + 1:]]
        width = len(head)
        col, unused, notes = _columns(head, rows)
        if i0:
            notes.append(f"Başlıktan önceki {i0} satır atlandı.")
        if _norm(head[col["d"]]) in VALOR:
            notes.append("İşlem tarihi sütunu yok; valör günü kullanıldı. Hissede işlem günü bundan iki iş günü öncedir.")
    else:
        sep = max(";\t|,", key=lambda q: ls[0].count(q))
        rows, head, width, unused = [_cells(x, sep) for x in ls], [], 0, []
        col = {k: j for j, k in enumerate(("d", "typ", "sym", "qty", "px", "fee", "note"))}
        if len(rows[0]) < 4 or not _isday(rows[0][0]):
            return _plain(ls, num)
        notes.append("Başlık satırı yok; sütunlar Tarih, İşlem, Sembol, Adet, Fiyat, Komisyon, Not sırasıyla okundu.")
    get = lambda r, k: r[col[k]] if k in col and col[k] < len(r) else ""
    signs = "typ" not in col and any(re.match(r"^\s*[-−(]", get(r, "qty")) for r in rows)
    if signs:
        notes.append("İşlem türü sütunu yok; adedi eksi yazılan satırlar satış, ötekiler alış sayıldı.")
    elif "typ" not in col:
        raise UserError("Tabloda alış mı satış mı olduğunu söyleyen sütun bulunamadı", hint="Alış ya da Satış yazan sütunun başlığını “İşlem” yap. Tanınan sütunlar: " + ", ".join(head[j] for j in sorted(col.values()) if j < len(head)) + ".")
    style, dim = _style([_bare(get(r, k)) for r in rows for k in NUMS])
    first, vague = _month_first([get(r, "d") for r in rows])
    if first:
        notes.append("Tarihler ay/gün/yıl sırasıyla yazılmış; öyle okundu.")
    elif vague:
        notes.append("Eğik çizgili tarihler gün/ay/yıl olarak okundu. Ekstren ay/gün/yıl yazıyorsa tarihleri düzelt.")
    if style == "en":
        notes.append("Sayılar İngilizce yazılmış: nokta ondalık, virgül binlik ayırıcı okundu.")
    whole = sep == "," and width and not any(re.search(r"\d[.,]\d{1,2}$", _bare(get(r, k))) for r in rows for k in ("px", "amt"))
    out = []
    for n, r in zip(num, rows):
        x = {k: get(r, k) for k in col}
        if signs and x.get("qty"):
            x["typ"] = "SAT" if re.match(r"^\s*[-−(]", x["qty"]) else "AL"
        out.append(dict({"n": n, "raw": x}, **_row(x, r, col, width, style, dim, first, whole, head)))
    if unused:
        notes.append("Kullanılmayan sütunlar: " + ", ".join(unused[:12]) + (" …" if len(unused) > 12 else "") + ".")
    return {"rows": out, "unused": unused, "notes": notes}


# --- sütunu kalmamış metin -------------------------------------------------------------------------------------------------
_DAY = re.compile(r"(?<!\d)(?:\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{4}-\d{2}-\d{2}|\d{1,2} [^\W\d]{3,8} \d{4})(?!\d)")
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)")
_NUM = re.compile(r"^[-−(]?[₺$€£]?\d[\d.,]*\)?[₺$€£x*]?$")
_CODE = re.compile(r"^(?:[A-Z0-9]{2,6}(?:\.[A-Z0-9]{1,3})?|[A-Z0-9]{1,6}(?:-[A-Z]{1,2})?\.[A-Z]{1,3})$")      # THYAO · THYAO.E · SAP.DE · NOVO-B.CO
_CCY = re.compile(r"(?<![A-Za-z])(USD|EUR|GBP|GBX|GBp|CHF|JPY|HKD|KRW|CAD|AUD|NZD|SEK|NOK|DKK|PLN|CZK|HUF|CNY|INR|SGD|TWD|THB|IDR|MYR|PHP|ZAR|ZAc|ILS|ILA|BRL|MXN|SAR|AED|QAR|KWD|EGP|RON)(?![A-Za-z])")
_NOT = {"TRY", "TL", "USD", "EUR", "GBP", "ADET", "LOT", "PAY", "EMRI", "EMIR", "LIMIT", "PIYASA", "ALIS", "SATIS", "ALIM", "SATIM", "HISSE", "SENEDI", "BSMV", "BIST", "NET", "AL", "SAT", "NORMAL", "GUN", "ICI", "SAAT", "NO", "REF"}


def _isday(s: str) -> bool:
    try:
        return bool(pf.day_of(_TIME.sub("", s.strip()).strip()))
    except ValueError:
        return False


def _plain(ls: Sequence[str], num: Sequence[int]) -> dict:
    """Sütunu olmayan satırlar (PDF'ten kopyalanan ekstre): tarih, yön, kod ve sayılar satırın içinden bulunur."""
    qs = [_words(x) for x in ls]
    if not any(q["d"] and q["typ"] in ("AL", "SAT") and q["num"] for q in qs):
        seen = sorted({NAME[_RANK[w][0]] for x in ls[:25] for sep in ";\t|," for w in map(_norm, _cells(x, sep)) if w in _RANK and _RANK[w][0] in NAME})
        raise UserError("Sütunlar tanınmadı", hint="İlk satıra başlık yaz: Tarih;İşlem;Sembol;Adet;Fiyat;Komisyon." + (f" Şimdi tanınanlar: {', '.join(seen)}." if seen else ""))
    style, _ = _style([_bare(x) for q in qs if q["d"] and q["typ"] for x in q["num"]])
    first, vague = _month_first([q["d"] for q in qs if q["d"]])
    out = []
    for n, s, q in zip(num, ls, qs):
        x = {"d": q["d"], "typ": q["typ"] or "", "sym": "", "qty": None, "px": None, "fee": "", "amt": "", "note": ""}
        skip = "Toplam ya da açıklama satırı" if not q["d"] or not q["num"] else f"Gerçekleşmemiş emir: “{q['dead']}”" if q["dead"] else "" if q["typ"] in ("AL", "SAT") else "Alış ya da satış satırı değil"
        if skip:
            out.append({"n": n, "raw": dict(x, sym=s[:60]), "t": None, "err": [], "warn": [], "info": [], "skip": skip})
            continue
        x["d"] = _date(q["d"], first)
        got, err, warn = _match(q, x, [abs(v) for v in (pf.num(_number(z, style)) for z in q["num"]) if v is not None])
        x.update(got)
        t, e, w, i = pf.draft(x, table=True) if not err else (None, [], [], [])
        out.append({"n": n, "raw": x, "t": None if err else t, "err": err + e, "warn": warn + w, "info": i, "skip": ""})
    notes = ["Sütun başlığı yok; tarih, yön, kod, adet ve fiyat satırların içinden bulundu. Adet × fiyat satırdaki tutarı tutmuyorsa satır uyarılıdır."]
    if vague:
        notes.append("Eğik çizgili tarihler gün/ay/yıl olarak okundu.")
    return {"rows": out, "unused": [], "notes": notes}


def _words(s: str) -> dict:
    """Satırın parçaları: tarih, yön, kod adayları, sayılar, gerçekleşmediğini söyleyen sözcük."""
    m = _DAY.search(s)
    ws = re.split(r"[\s;|]+", _CLOCK.sub(" ", _DAY.sub(" ", s)).strip())
    far, ccy = "", _CCY.search(s)
    for i, w in enumerate(ws[1:]):                                    # Bloomberg yazımı: “VOD LN”, “7203 JP”. Sayıdan oluşan kod adet sanılmasın
        r = inst.find(f"{ws[i]} {w}") if w.isupper() and w not in _NOT and borsa.by_bloomberg(w) and ws[i] not in _NOT else None
        if r and r["kind"] in inst.FOREIGN:
            far = r["sym"]
            ws[i:i + 2] = []
            break
    nums = [w for w in ws if _NUM.match(w)]
    text = " ".join(w for w in ws if w not in nums)
    dead = _DEAD.search(tr.fold(text))
    typ = pf.typ_of(" ".join(w for w in text.split() if tr.fold(w).strip(".,:()") not in pf._COST))      # “… SATIŞ 12,05 KOMİSYON” bir satıştır
    return {"d": m[0] if m else "", "typ": typ, "num": nums, "far": far, "ccy": ccy[1] if ccy else "", "dead": dead[0] if dead and not _PART.search(tr.fold(text)) else "", "text": text,
            "sym": list(dict.fromkeys(w for w in (w.strip("()-:,") for w in ws) if _CODE.match(w) and re.search(r"[A-Z]", w) and w not in _NOT and not _NUM.match(w)))}


def _match(q: dict, x: dict, v: List[float]) -> Tuple[dict, List[str], List[str]]:
    """({sym, qty, px, fee, amt}, hatalar, uyarılar). Kod, tek başına tanınan sözcüktür; adet ile fiyat, çarpımı satırdaki tutarı veren çifttir."""
    d = pf.day_of(x["d"])
    word = {r["sym"]: w for w, r in ((w, inst.find(w)) for w in q["sym"][::-1]) if r and r["kind"] in pf.HOLD}
    syms = [q["far"]] if q["far"] else list(word)[::-1] or [r["sym"] for r in [pf.guess(q["text"])] if r]
    own = [s for s in syms if s.startswith(("EQ:", "ETF:", "BOND:"))]    # “AL”, “NET” gibi sözcükler ABD kodu da olabilir
    syms = list(dict.fromkeys(own or syms))
    if len(syms) > 1 and not own:                                       # “SAP SE”: SE de bir ABD kodudur; fiyatı satırda geçen alınır
        syms = [s for s in syms if any(pf.fits(s, d, p) for p in v)] or syms
    if len(syms) != 1:
        return {}, ["Satırda tanınan sembol yok" if not syms else "Satırda birden çok sembol var: " + ", ".join(s.split(":")[1] for s in syms[:4])], []
    a, x["ccy"] = pf.asset(syms[0]), q["ccy"]
    code = word.get(a["sym"], a["sym"]) if a["kind"] in inst.FOREIGN or q["ccy"] and a["ccy"] != q["ccy"] else a["sym"]      # aynı kod başka borsada da olabilir: kararı pf.draft verir
    a = pf.elsewhere(code, a, pf.MINOR.get(q["ccy"], (q["ccy"], 1))[0], d, None)[0]
    lo, hi = pf.span(a["sym"], d)
    best = None
    for i, n in enumerate(v):
        for j, p in enumerate(v):
            if i == j or not n or not p:
                continue
            y, far = n * p * a["mult"], not lo or not lo * 0.97 <= p <= hi * 1.03
            for k, z in enumerate(v):
                if k in (i, j) or not z:
                    continue
                cost = [f for q_, f in enumerate(v) if q_ > j and q_ not in (i, k) and f < 0.03 * y]      # fiyattan sonra gelen küçük sayılar: komisyon ve vergisi
                e = min(abs(z - y - s * f) for f in [sum(cost)] + cost + [0.0] for s in (1, -1))
                if e <= 0.0051 * n * a["mult"] + 0.011:                 # fiyat iki haneye yuvarlanmış olabilir
                    c = (far, e > 0.011, n != round(n), i > j, -i)
                    if best is None or c < best[0]:
                        best = (c, {"qty": n, "px": p, "fee": sum(cost) if cost else "", "amt": z})
    if best:
        return dict(best[1], sym=code), [], []
    ps = [p for p in v if p and lo and lo * 0.97 <= p <= hi * 1.03]
    ns = [n for n in v if n and n not in ps and n == round(n)]
    if len(ps) == 1 and len(ns) == 1:
        rest = [f for f in v if f not in (ps[0], ns[0])]
        fee = rest[0] if len(rest) == 1 and rest[0] < 0.03 * ns[0] * ps[0] * a["mult"] else ""
        return {"sym": code, "qty": ns[0], "px": ps[0], "fee": fee}, [], ["Satırda tutar yok; adet ve fiyat sayıların büyüklüğünden ayırt edildi"]
    return {"sym": code}, ["Satırdaki sayılardan adet ve fiyat ayırt edilemedi"], []


def _row(x: dict, r: Sequence[str], col: Dict[str, int], width: int, style: str, dim: bool, first: Optional[bool], whole: bool, head) -> dict:
    """Tek satır: {t, err, warn, info, skip}"""
    no = lambda why: {"t": None, "err": [], "warn": [], "info": [], "skip": why}
    if head and [_norm(c) for c in r] == [_norm(c) for c in head]:
        return no("Başlık yinelenmiş")
    if not _isday(x.get("d") or "") and (not x.get("sym") or re.match(r"^(ara |genel )?toplam", tr.fold(" ".join(r)).strip(" ;"))):
        return no("Toplam ya da açıklama satırı")
    if _FREE.search(tr.fold(x.get("typ") or "")):
        return no("Bedelsiz satırı gerekmez; program bülten kaydından kendisi uygular")
    err, warn, info = [], [], []
    spare = [c for j, c in enumerate(r) if j not in col.values() or col.get("state") == j]
    dead = next((c for c in spare + [x.get("typ") or ""] if len(c) < 60 and _DEAD.search(tr.fold(c)) and not _PART.search(tr.fold(c))), None)
    if dead:
        return no(f"Gerçekleşmemiş emir: “{dead}”")
    if any(_PART.search(tr.fold(c)) for c in spare if len(c) < 60) and not (head and "gercek" in _norm(head[col.get("qty", 0)])):
        warn.append("Emir kısmen gerçekleşmiş; adet emrin tamamı olabilir")
    if width and any(c for c in r[width:]):
        err.append("Satırda başlıktan fazla hücre var; ondalık virgül ayraç sanılmış olabilir. Dosyayı noktalı virgülle ayrılmış kaydet ya da Excel'den kopyala")
    elif whole:
        warn.append("Virgülle ayrılmış tabloda hiçbir fiyatın kuruşu yok; ondalıklar kaybolmuş olabilir")
    y = {k: v for k, v in x.items() if k != "state"}
    m = _COIN.match((x.get("fee") or "").strip())
    if m and not _UNIT.search(m[0]):                                 # komisyon alınan kripto parayla kesilmiş
        y["fee"] = x["fee"] = "0"
        info.append(f"Komisyon {m[2]} ile ödenmiş; hesaba katılmadı")
    y["d"] = _date(x.get("d") or "", first)
    for k in NUMS:
        y[k] = v = _number(x.get(k) or "", style)
        if not style and dim and isinstance(v, str) and re.match(r"^-?[1-9]\d{0,2},\d{3}$", v):
            warn.append(f"{NAME[k]} “{v}” iki türlü okunabilir; {tr.fmt(pf.num(v), 3)} sayıldı, bin demek istediysen {v.replace(',', '.')} yaz")
    t, e, w, i = pf.draft(y, table=True)
    return {"t": None if err else t, "err": err + e, "warn": warn + w, "info": info + i, "skip": ""}


def _date(s: str, first: Optional[bool]) -> str:
    """Saati atılmış tarih; ay önce yazılmışsa gün.ay.yıl'a çevrilmiş."""
    s = _TIME.sub("", s.strip()).strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", s) if first else None
    return f"{m[2]}.{m[1]}.{m[3]}" if m else s

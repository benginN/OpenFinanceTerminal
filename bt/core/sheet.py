"""Excel dosyalarını (xlsx ve eski xls) ek paket olmadan satırlara çevirir. Biçimlendirme ve formül okunmaz."""
from __future__ import annotations

import datetime as dt
import io
import struct
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, List

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _col(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def xlsx(b: bytes) -> Dict[str, List[list]]:
    """{sayfa adı: satırlar}. Boş hücre None, sayı float, metin str."""
    z = zipfile.ZipFile(io.BytesIO(b))
    names = set(z.namelist())
    sst: List[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(NS + "si"):
            sst.append("".join(t.text or "" for t in si.iter(NS + "t")))
    rel = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")):
            t = r.get("Target", "")
            rel[r.get("Id")] = t.lstrip("/") if t.startswith("/") else "xl/" + t
    out = {}
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    for i, s in enumerate(wb.iter(NS + "sheet")):
        rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
        p = rel.get(rid) or f"xl/worksheets/sheet{i + 1}.xml"
        if p not in names:
            continue
        rows = []
        for r in ET.fromstring(z.read(p)).iter(NS + "row"):
            row: list = []
            for c in r.iter(NS + "c"):
                k = _col(c.get("r", "")) if c.get("r") else len(row)
                while len(row) < k:
                    row.append(None)
                t, v = c.get("t"), c.find(NS + "v")
                if t == "inlineStr":
                    x = "".join(q.text or "" for q in c.iter(NS + "t"))
                elif v is None or v.text is None:
                    x = None
                elif t == "s":
                    x = sst[int(v.text)]
                elif t in ("str", "e"):
                    x = v.text
                elif t == "b":
                    x = v.text == "1"
                else:
                    x = float(v.text)
                row.append(x)
            rows.append(row)
        out[s.get("name") or f"Sayfa{i + 1}"] = rows
    return out


def serial(x) -> int:
    """Excel gün sayısı → 20261224"""
    d = dt.date(1899, 12, 30) + dt.timedelta(days=int(x))
    return d.year * 10000 + d.month * 100 + d.day


# --- eski xls (BIFF8) -------------------------------------------------------------
def _ole_stream(b: bytes) -> bytes:
    if b[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("xls değil")
    ss = 1 << struct.unpack_from("<H", b, 30)[0]
    ms = 1 << struct.unpack_from("<H", b, 32)[0]
    dir0, _, cut, mf0, nmf, dif, ndif = struct.unpack_from("<IIIIIII", b, 48)
    sec = lambda n: b[(n + 1) * ss:(n + 2) * ss]
    fat_s = [x for x in struct.unpack_from("<109I", b, 76) if x < 0xFFFFFFFA]
    while dif < 0xFFFFFFFA and ndif:
        q = struct.unpack(f"<{ss // 4}I", sec(dif))
        fat_s += [x for x in q[:-1] if x < 0xFFFFFFFA]
        dif, ndif = q[-1], ndif - 1
    fat: list = []
    for s in fat_s:
        fat += struct.unpack(f"<{ss // 4}I", sec(s))

    def chain(s, table, get):
        out, seen = [], 0
        while s < 0xFFFFFFFA and seen <= len(table):
            out.append(get(s))
            s = table[s]
            seen += 1
        return b"".join(out)

    d = chain(dir0, fat, sec)
    ent = []
    for i in range(0, len(d), 128):
        e = d[i:i + 128]
        n = struct.unpack_from("<H", e, 64)[0]
        ent.append((e[:max(0, n - 2)].decode("utf-16-le", "replace"), *struct.unpack_from("<II", e, 116)))
    root = ent[0]
    for name, start, size in ent:
        if name in ("Workbook", "Book"):
            if size >= cut:
                return chain(start, fat, sec)[:size]
            mini = chain(root[1], fat, sec)
            mfat = struct.unpack(f"<{nmf * ss // 4}I", chain(mf0, fat, sec)[:nmf * ss])
            return chain(start, mfat, lambda n: mini[n * ms:(n + 1) * ms])[:size]
    raise ValueError("Çalışma kitabı bulunamadı")


def _rk(v: int) -> float:
    x = float(struct.unpack("<i", struct.pack("<I", v))[0] >> 2) if v & 2 else struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return x / 100 if v & 1 else x


def _sst(chunks: List[bytes]) -> List[str]:
    """Metin tablosu. Uzun metin birden çok kayda bölünebilir; bölünme yerinde kodlama baytı tekrarlanır."""
    total = struct.unpack_from("<I", chunks[0], 4)[0]
    ci, p, out = 0, 8, []

    def need():
        nonlocal ci, p
        while ci < len(chunks) and p >= len(chunks[ci]):
            ci, p = ci + 1, 0

    for _ in range(total):
        need()
        if ci >= len(chunks):
            break
        c = chunks[ci]
        n, fl = struct.unpack_from("<HB", c, p)
        p += 3
        runs = ext = 0
        if fl & 8:
            runs, p = struct.unpack_from("<H", c, p)[0], p + 2
        if fl & 4:
            ext, p = struct.unpack_from("<I", c, p)[0], p + 4
        wide, s = fl & 1, ""
        while n > 0:
            if p >= len(chunks[ci]):
                ci, p = ci + 1, 0
                if ci >= len(chunks):
                    break
                wide, p = chunks[ci][0] & 1, 1
            c, w = chunks[ci], 2 if wide else 1
            k = min(n, (len(c) - p) // w)
            s += c[p:p + k * w].decode("utf-16-le" if wide else "latin-1", "replace")
            p, n = p + k * w, n - k
        skip = runs * 4 + ext
        while skip and ci < len(chunks):
            k = min(skip, len(chunks[ci]) - p)
            p, skip = p + k, skip - k
            if skip:
                ci, p = ci + 1, 0
        out.append(s)
    return out


def xls(b: bytes) -> Dict[str, List[list]]:
    w = _ole_stream(b)
    recs, i = [], 0
    while i + 4 <= len(w):
        t, n = struct.unpack_from("<HH", w, i)
        recs.append((i, t, w[i + 4:i + 4 + n]))
        i += 4 + n
    sheets, sst = [], []
    for k, (_, t, d) in enumerate(recs):
        if t == 0x85:
            pos, _, kind, ln, fl = struct.unpack_from("<IBBBB", d, 0)
            nm = d[8:8 + ln * (2 if fl & 1 else 1)].decode("utf-16-le" if fl & 1 else "latin-1")
            if kind == 0:
                sheets.append((pos, nm))
        elif t == 0xFC:
            ch = [d]
            j = k + 1
            while j < len(recs) and recs[j][1] == 0x3C:
                ch.append(recs[j][2])
                j += 1
            sst = _sst(ch)
    out = {}
    starts = {pos: nm for pos, nm in sheets}
    cur, cells = None, {}

    def flush():
        if cur is not None:
            rows = []
            for r in range(max((x[0] for x in cells), default=-1) + 1):
                cs = [c for rr, c in cells if rr == r]
                rows.append([cells.get((r, c)) for c in range(max(cs) + 1)] if cs else [])
            out[cur] = rows

    byrow = {}
    for pos, t, d in recs:
        if pos in starts:
            cur, cells, byrow = starts[pos], {}, {}
        elif t == 0x0A and cur is not None:
            n = max(byrow, default=-1) + 1
            out[cur] = [[byrow.get(r, {}).get(c) for c in range(max(byrow.get(r, {-1: 0})) + 1)] for r in range(n)]
            cur = None
        elif cur is not None and len(d) >= 6:
            if t in (0xFD, 0x203, 0x27E, 0x204, 0x06):
                r, c = struct.unpack_from("<HH", d, 0)
                if t == 0xFD:
                    k = struct.unpack_from("<I", d, 6)[0]
                    v = sst[k] if k < len(sst) else None
                elif t == 0x203:
                    v = struct.unpack_from("<d", d, 6)[0]
                elif t == 0x27E:
                    v = _rk(struct.unpack_from("<I", d, 6)[0])
                elif t == 0x06:
                    if d[12:14] == b"\xff\xff":
                        continue
                    v = struct.unpack_from("<d", d, 6)[0]
                else:
                    n, fl = struct.unpack_from("<HB", d, 6)
                    v = d[9:].decode("utf-16-le" if fl & 1 else "latin-1", "replace")[:n]
                byrow.setdefault(r, {})[c] = v
            elif t == 0xBD:
                r, c = struct.unpack_from("<HH", d, 0)
                for j in range((len(d) - 6) // 6):
                    byrow.setdefault(r, {})[c + j] = _rk(struct.unpack_from("<I", d, 4 + j * 6 + 2)[0])
    return out

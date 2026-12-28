"""SEC'in üç aylık 13F toplu dosyasından (100 MB'ı aşar) hisse başına en büyük kurumları çıkarır: birkaç MB'lık tek SQLite dosyası.

    python3 -m bt.arac.sec13f 01sep2026-30nov2026_form13f.zip sec13f.sqlite [onceki.sqlite]

Girdi tarayıcıyla https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets sayfasından indirilir. Çıktı veri klasörüne "sec13f.sqlite" adıyla konunca `AAPL ORT` ekranı bütün kurumları da gösterir;
dosya yoksa ekran ünlü yatırımcılarla yetinir. Önceki çeyreğin çıktısı üçüncü sözcük olarak verilirse kurum sayısı ve toplam adet onunla kıyaslanır.

Tablolar: bilgi(k, v): bicim, donem (20260930), kurum · ad(cik, ad) · h(c, ad, n, q, on_, oq, top): c = CUSIP|, CUSIP|P (satım opsiyonu), CUSIP|C (alım); n kurum sayısı, q toplam adet,
on_ ve oq önceki çeyrekte; top = zlib(JSON [[cik, adet], …]), en büyük 40 kurum. Tutar yazılmaz: bazı kurumlar bin dolarla bildirir, değer okuyan yerde adet × fiyattır.
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import heapq
import io
import json
import sqlite3
import sys
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set, Tuple

BICIM, COK = 1, 40


def _tablo(z: zipfile.ZipFile, ad: str) -> Iterable[Dict[str, str]]:
    uye = next(n for n in z.namelist() if n.split("/")[-1].upper() == ad)
    return csv.DictReader(io.TextIOWrapper(z.open(uye), encoding="utf-8", errors="replace"), delimiter="\t", quoting=csv.QUOTE_NONE)


def _gun(s: str) -> int:
    """30-SEP-2026 → 20260930"""
    return int(dt.datetime.strptime(s.strip().title(), "%d-%b-%Y").strftime("%Y%m%d"))


def secilen(S: Dict[str, Dict[str, str]], K: Dict[str, Dict[str, str]], donem: str) -> Set[str]:
    """Kurum başına dönemin geçerli bildirimleri: son özgün bildirim, onun yerine geçen düzeltme (RESTATEMENT) ve üstüne eklenenler (NEW HOLDINGS)"""
    g: Dict[str, List[str]] = {}
    for a, s in S.items():
        if s["PERIODOFREPORT"] == donem and s["SUBMISSIONTYPE"].startswith("13F-HR"):
            g.setdefault(s["CIK"], []).append(a)
    out: Set[str] = set()
    for v in g.values():
        v.sort(key=lambda a: (_gun(S[a]["FILING_DATE"]), a))
        ek = lambda a: K.get(a, {}).get("AMENDMENTTYPE", "") == "NEW HOLDINGS"
        asil = [a for a in v if not ek(a)]
        out.update(asil[-1:])
        out.update(a for a in v if ek(a))
    return out


def topla(z: zipfile.ZipFile) -> Dict[str, Any]:
    """{donem, ad: {cik: ad}, h: {"CUSIP|": [ad, {cik: adet}]}}. Dönem: dosyada en çok bildirimi olan çeyrek."""
    S = {r["ACCESSION_NUMBER"]: r for r in _tablo(z, "SUBMISSION.TSV")}
    K = {r["ACCESSION_NUMBER"]: r for r in _tablo(z, "COVERPAGE.TSV")}
    say: Dict[str, int] = {}
    for s in S.values():
        say[s["PERIODOFREPORT"]] = say.get(s["PERIODOFREPORT"], 0) + 1
    donem = max(say, key=lambda k: say[k])
    al, h = secilen(S, K, donem), {}
    for r in _tablo(z, "INFOTABLE.TSV"):
        a = r["ACCESSION_NUMBER"]
        if a not in al or r["SSHPRNAMTTYPE"] != "SH":
            continue
        try:
            q = float(r["SSHPRNAMT"] or 0)
        except ValueError:
            continue
        k = f"{r['CUSIP'].strip().upper()}|{(r.get('PUTCALL') or '').strip()[:1].upper()}"
        y = h.setdefault(k, [r["NAMEOFISSUER"].strip(), {}])
        c = int(S[a]["CIK"])
        y[1][c] = y[1].get(c, 0.0) + q
    return {"donem": _gun(donem), "ad": {int(S[a]["CIK"]): K.get(a, {}).get("FILINGMANAGER_NAME", "").strip() for a in al}, "h": h}


def yaz(v: Dict[str, Any], cikti: Path, onceki: Path = Path()) -> Tuple[int, int]:
    eski: Dict[str, Tuple[int, float]] = {}
    if onceki.is_file():
        with contextlib.closing(sqlite3.connect(f"file:{onceki}?mode=ro", uri=True)) as o:          # kapanmayan dosyayı Windows değiştirtmez
            eski = {c: (n, q) for c, n, q in o.execute("SELECT c,n,q FROM h")}
    if cikti.exists():
        cikti.unlink()
    db = sqlite3.connect(str(cikti))
    with db:
        db.execute("CREATE TABLE bilgi(k TEXT PRIMARY KEY, v)")
        db.execute("CREATE TABLE ad(cik INTEGER PRIMARY KEY, ad TEXT)")
        db.execute("CREATE TABLE h(c TEXT PRIMARY KEY, ad TEXT, n INTEGER, q REAL, on_ INTEGER, oq REAL, top BLOB) WITHOUT ROWID")
        db.executemany("INSERT INTO bilgi VALUES(?,?)", [("bicim", BICIM), ("donem", v["donem"]), ("kurum", len(v["ad"]))])
        kim: Set[int] = set()
        for c, (ad, g) in sorted(v["h"].items()):
            top = heapq.nlargest(COK, g.items(), key=lambda q: q[1])
            kim.update(m for m, _ in top)
            db.execute("INSERT INTO h VALUES(?,?,?,?,?,?,?)", (c, ad, len(g), sum(g.values()), *eski.get(c, (None, None)), zlib.compress(json.dumps([[m, int(q)] for m, q in top], separators=(",", ":")).encode(), 9)))
        db.executemany("INSERT INTO ad VALUES(?,?)", [(m, v["ad"].get(m, "")) for m in sorted(kim)])
    db.execute("VACUUM")
    db.close()
    return len(v["h"]), cikti.stat().st_size


def main(a: List[str]) -> int:
    if len(a) not in (2, 3):
        print(__doc__)
        return 2
    with zipfile.ZipFile(a[0]) as z:
        v = topla(z)
    n, b = yaz(v, Path(a[1]), Path(a[2]) if len(a) > 2 else Path())
    print(f"{v['donem']}: {len(v['ad'])} kurum, {n} kâğıt, {b / 1e6:.1f} MB → {a[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

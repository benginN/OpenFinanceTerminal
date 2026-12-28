"""SEC'in form biçimleri: yönetici işlemleri (Form 4), kurumların üç aylık portföyleri (13F) ve teslim edilemeyen paylar.

Hepsi kamu malıdır; istekler sources/sec.py'nin kapısından geçer. Belgeler dışarıdan gelir: tanımadığı satırı atlar, eksik sayıyı uydurmaz.
"""
from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..core import errors
from ..core.errors import FetchError
from . import sec

SAYFA = {"345": "https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets", "13f": "https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets",
         "ftd": "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"}
_ADRES = {"345": r"/[\w/.-]*/(\d{4}q[1-4])_form345\.zip", "13f": r"/[\w/.-]*/(\d{2}[a-z]{3}\d{4}-\d{2}[a-z]{3}\d{4})_form13f\.zip", "ftd": r"/[\w/.-]*/cnsfails(\d{6}[ab])\.zip"}
YONETICI, KURUL, ORTAK10 = 1, 2, 4                    # işlemi bildirenin şirketle bağı; bir kişi birden çoğu olabilir
AYLAR = {a: i + 1 for i, a in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}


def _say(s: Optional[str]) -> Optional[float]:
    try:
        v = float((s or "").replace(",", ""))
        return v if v == v and abs(v) != float("inf") else None
    except ValueError:
        return None


def _gun(s: Optional[str]) -> int:
    """2026-12-22 ya da 22-DEC-2026"""
    s = (s or "").strip()
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", s)
    if m:
        return int(m[1] + m[2] + m[3])
    m = re.match(r"(\d\d)-([A-Z]{3})-(\d{4})$", s.upper())
    return int(m[3]) * 10000 + AYLAR[m[2]] * 100 + int(m[1]) if m and m[2] in AYLAR else 0


def _evet(s: Optional[str]) -> bool:
    return (s or "").strip().lower() in ("1", "true", "y")


def form4(b: bytes) -> Dict[str, Any]:
    """Tek bildirim: {tur, cik (hissenin şirketi), kod, plan (önceden verilmiş talimat, 10b5-1), kim: [[cik, ad, bağ, unvan]], x: [[gün, kod, yön A|D, adet, fiyat, kalan, dolaylı mı, menkul]]}. Türevler (opsiyon tablosu) alınmaz."""
    try:
        k = ET.fromstring(b)
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"form okunamadı: {e}")
    t = lambda n, p: (n.findtext(p) or "").strip()
    kim = []
    for o in k.iter("reportingOwner"):
        r = o.find("reportingOwnerRelationship")
        bag = (YONETICI * _evet(r.findtext("isOfficer")) | KURUL * _evet(r.findtext("isDirector")) | ORTAK10 * _evet(r.findtext("isTenPercentOwner"))) if r is not None else 0
        kim.append([int(t(o, "reportingOwnerId/rptOwnerCik") or 0), t(o, "reportingOwnerId/rptOwnerName"), bag, t(r, "officerTitle") if r is not None else ""])
    x = []
    for n in k.iter("nonDerivativeTransaction"):
        q = _say(n.findtext("transactionAmounts/transactionShares/value"))
        d = _gun(n.findtext("transactionDate/value"))
        if not q or not d:
            continue
        x.append([d, t(n, "transactionCoding/transactionCode"), t(n, "transactionAmounts/transactionAcquiredDisposedCode/value"), q, _say(n.findtext("transactionAmounts/transactionPricePerShare/value")),
                  _say(n.findtext("postTransactionAmounts/sharesOwnedFollowingTransaction/value")), t(n, "ownershipNature/directOrIndirectOwnership/value") == "I", t(n, "securityTitle/value")])
    return {"tur": t(k, "documentType"), "cik": int(t(k, "issuer/issuerCik") or 0), "kod": t(k, "issuer/issuerTradingSymbol").upper(), "plan": _evet(k.findtext("aff10b5One")), "kim": kim, "x": x}


def son(tur: str) -> Tuple[str, str]:
    """(dönem, adres): kurumun sayfasındaki en yeni toplu dosya"""
    s = sec.al(SAYFA[tur], "html").text()
    ms = [(m[1], m[0]) for m in re.finditer(_ADRES[tur], s)]
    if not ms:
        raise FetchError(errors.CONTRACT, f"{tur} sayfasında dosya bağlantısı yok")
    if tur == "13f":                                   # 01sep2026-30nov2026: bitiş gününe göre
        ms = [(d, a) for d, a in ms]
        return max(ms, key=lambda q: _gun(f"{q[0][10:12]}-{q[0][12:15]}-{q[0][15:]}"))[0], "https://www.sec.gov" + max(ms, key=lambda q: _gun(f"{q[0][10:12]}-{q[0][12:15]}-{q[0][15:]}"))[1]
    d, a = max(ms)
    return d, "https://www.sec.gov" + a


def tablo(z: zipfile.ZipFile, ad: str) -> Iterator[Dict[str, str]]:
    """Toplu dosyanın içindeki bir tablo. Alanlar tırnaksızdır; tırnak yazının parçasıdır."""
    csv.field_size_limit(1 << 24)
    n = next((x for x in z.namelist() if x.rsplit("/", 1)[-1].lower() == ad.lower()), None)
    if not n:
        raise FetchError(errors.CONTRACT, f"dosyada {ad} yok")
    with z.open(n) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace", newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)


BAG = {"officer": YONETICI, "director": KURUL, "tenpercentowner": ORTAK10}


def uc_aylik(z: zipfile.ZipFile) -> List[list]:
    """Üç ayın bütün borsa içi alış (P) ve satışları (S), kişi ve gün başına toplanmış: [kod, şirket cik, şirket adı, gün, "P"|"S", kişi cik, kişi, bağ, unvan, adet, tutar, en düşük fiyat, en yüksek fiyat, plan, bildirim].
    Birden çok kişinin ortak bildirimi bir kez yazılır; yöneticisi olan varsa onun adına."""
    S = {r["ACCESSION_NUMBER"]: r for r in tablo(z, "SUBMISSION.tsv")}
    W: Dict[str, List[tuple]] = {}
    for r in tablo(z, "REPORTINGOWNER.tsv"):
        bag = 0
        for p in re.split(r"[,;/]", (r.get("RPTOWNER_RELATIONSHIP") or "").lower()):
            bag |= BAG.get(re.sub(r"[^a-z]", "", p), 0)
        W.setdefault(r["ACCESSION_NUMBER"], []).append((int(r["RPTOWNERCIK"] or 0), r["RPTOWNERNAME"].strip(), bag, (r.get("RPTOWNER_TITLE") or "").strip()))
    duz = {(r["ISSUERCIK"], tuple(sorted(o[0] for o in W.get(a, ())))) for a, r in S.items() if r["DOCUMENT_TYPE"].endswith("/A")}
    T: Dict[tuple, list] = {}
    for r in tablo(z, "NONDERIV_TRANS.tsv"):
        a, k = r["ACCESSION_NUMBER"], r["TRANS_CODE"]
        s, w = S.get(a), W.get(a)
        q, p, d = _say(r["TRANS_SHARES"]), _say(r["TRANS_PRICEPERSHARE"]), _gun(r["TRANS_DATE"])
        if k not in ("P", "S") or not s or not w or not q or not p or not d:
            continue
        o = next((x for x in w if x[2] & (YONETICI | KURUL)), w[0])
        key = (int(s["ISSUERCIK"] or 0), d, k, o[0])
        t = T.setdefault(key, [s["ISSUERTRADINGSYMBOL"].upper().strip(), key[0], s["ISSUERNAME"].strip(), d, k, o[0], o[1], o[2], o[3], 0.0, 0.0, p, p, 0, a, s["DOCUMENT_TYPE"].endswith("/A"), {}])
        # düzeltilen bildirim (4/A) aynı gün ve kişi için öncekinin yerine geçer
        t[16].setdefault(a, [0.0, 0.0, s["DOCUMENT_TYPE"].endswith("/A"), _evet(s.get("AFF10B5ONE"))])
        t[16][a][0] += q
        t[16][a][1] += q * p
        t[11], t[12] = min(t[11], p), max(t[12], p)
    out = []
    for key, t in T.items():
        g = t.pop()
        t.pop()
        if (str(key[0]).zfill(10), (key[3],)) in duz or (str(key[0]), (key[3],)) in duz:
            y = {a: v for a, v in g.items() if v[2]}
            g = y or g
        t[9], t[10], t[13] = sum(v[0] for v in g.values()), sum(v[1] for v in g.values()), int(any(v[3] for v in g.values()))
        t[14] = max(g)
        out.append(t)
    return out


NS = "{http://www.sec.gov/edgar/document/thirteenf/informationtable}"


def portfoy(b: bytes) -> Dict[str, list]:
    """13F'in bilgi tablosu: {"CUSIP|" ya da "CUSIP|P" (satım opsiyonu), "CUSIP|C" (alım): [ad, sınıf, adet, tutar]}; aynı kâğıdın satırları toplanır. Yalnız pay (SH) sayılır, tahvil anaparası (PRN) alınmaz."""
    try:
        k = ET.fromstring(b)
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"portföy tablosu okunamadı: {e}")
    out: Dict[str, list] = {}
    for t in k.iter(NS + "infoTable"):
        g = lambda p: (t.findtext(".//" + NS + p) or "").strip()
        q = _say(g("sshPrnamt"))
        if not q or g("sshPrnamtType").upper() != "SH":
            continue
        x = out.setdefault(g("cusip").upper().zfill(9) + "|" + g("putCall")[:1].upper(), [g("nameOfIssuer"), g("titleOfClass"), 0.0, 0.0])
        x[2] += q
        x[3] += _say(g("value")) or 0
    return out


def takas(b: bytes) -> List[list]:
    """Teslim edilemeyen paylar (fails to deliver): [gün, CUSIP, kod, adet, ad, fiyat]"""
    out = []
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        for s in z.read(z.namelist()[0]).decode("latin-1").splitlines()[1:]:
            x = s.split("|")
            if len(x) >= 6 and x[0].isdigit() and len(x[0]) == 8 and x[3].isdigit():
                out.append([int(x[0]), x[1].upper().zfill(9), x[2].upper(), int(x[3]), x[4], _say(x[5])])
    return out


def f13(b: bytes) -> Dict[str, Any]:
    """Bildirimin tamamı tek dosyada: {duz: "" | "RESTATEMENT" (öncekinin yerine geçer) | "NEW HOLDINGS" (öncekine eklenir), v: portfoy()}"""
    m = re.search(rb"<(?:\w+:)?amendmentType>\s*([^<]*)<", b)
    v: Dict[str, list] = {}
    for x in re.findall(rb"<XML>\s*(.*?)\s*</XML>", b, re.S):
        if b"informationTable" in x[:2000]:
            v = portfoy(x)
    return {"duz": m[1].decode("ascii", "replace").strip().upper() if m else "", "v": v}

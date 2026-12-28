"""ABD fonlarının SEC'e verdiği portföy raporu (Form N-PORT): fonun içindeki her kalem, ağırlığıyla.

Fon her çeyreğin son gününün portföyünü yazar; kurum raporu o günden 60 gün sonra herkese açar. Rapor verenler yatırım şirketi olarak kayıtlı
fonlardır (VOO, QQQ, ARKK). Birim yatırım ortaklıkları (SPY, DIA, MDY), altın ve bitcoin tutan ortaklıklar (GLD, IBIT) ve Avrupa fonları vermez.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from ..core import errors
from ..core.errors import FetchError
from . import sec

LISTE = "https://www.sec.gov/files/company_tickers_mf.json"
_N = "{http://www.sec.gov/edgar/nport}"
_et = lambda ad: _N + ad

# Kurumun varlık türleri → bizimkiler
TUR = {"EC": "hisse", "EP": "hisse", "DBT": "tahvil", "LON": "tahvil", "ABS-MBS": "menkul", "ABS-APCP": "menkul", "ABS-CBDO": "menkul", "ABS-O": "menkul", "STIV": "nakit", "RA": "nakit", "SN": "not",
       "DCO": "turev", "DCR": "turev", "DE": "turev", "DFE": "turev", "DIR": "turev", "DO": "turev", "COMM": "emtia", "RE": "gayrimenkul"}
# Türü "OTHER" olan kalemlerde ihraççının kendi sözü: "ADR", "Currency", "UNITS"
_SOZ = (("fon", re.compile(r"exchange.?traded|mutual fund|investment compan|\betf\b", re.I)), ("hisse", re.compile(r"\badrs?\b|\bgdrs?\b|deposit[ao]ry|\bunits?\b|\breits?\b|stock|equity|share|partnership|\blp\b|\bnvdr\b", re.I)),
        ("nakit", re.compile(r"currency|cash|money market|repo|deposit", re.I)), ("turev", re.compile(r"warrant|right|swap|option|future|forward", re.I)), ("tahvil", re.compile(r"bond|note|debt|loan", re.I)))


def fonlar() -> Dict[str, List[Any]]:
    """{kod: [ortaklığın numarası (CIK), fonun numarası (seri)]}. Kurumun 28 binlik listesi; çoğu borsada işlem görmeyen yatırım fonudur."""
    v = sec.al(LISTE, "json").json()
    a, b, c = (v["fields"].index(x) for x in ("cik", "seriesId", "symbol"))
    out = {str(r[c]).upper(): [int(r[a]), str(r[b])] for r in v["data"] if r[c] and re.fullmatch(r"S\d{9}", str(r[b]))}
    if len(out) < 10000:
        raise FetchError(errors.CONTRACT, f"Fon listesinde yalnız {len(out)} kod var", source="SEC")
    return out


def raporlar(seri: str) -> List[Tuple[str, int]]:
    """Fonun yayımlanmış son raporları, yeniden eskiye: [(bildirim numarası, yayımlandığı gün)]. Hiç yoksa boş."""
    if not re.fullmatch(r"S\d{9}", seri):
        raise ValueError(seri)
    b = sec.al(f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={seri}&type=NPORT-P&dateb=&owner=include&count=10&output=atom").body
    if b"<feed" not in b[:400]:                                # fonu tanımayınca düz sayfa döner
        return []
    out = []
    for e in ET.fromstring(b).iter("{http://www.w3.org/2005/Atom}entry"):
        x = {t.tag.rpartition("}")[2]: (t.text or "").strip() for t in e.iter()}
        if re.fullmatch(r"\d{10}-\d{2}-\d{6}", x.get("accession-number", "")) and x.get("filing-type", "NPORT-P").startswith("NPORT-P"):
            out.append((x["accession-number"], int(x.get("filing-date", "0").replace("-", "") or 0)))
    return sorted(set(out), key=lambda q: (-q[1], q[0]))


def _sayi(s: Optional[str]) -> float:
    try:
        return float(s or 0)
    except ValueError:                                         # "N/A", "XXXX"
        return 0.0


def _gun(s: Optional[str]) -> int:
    return int(s.replace("-", "")) if s and re.fullmatch(r"\d{4}-\d\d-\d\d", s) else 0


def _var(s: Optional[str]) -> str:
    """N/A, boş ve sıfırlardan oluşan kimlik yok demektir."""
    s = (s or "").strip()
    return "" if not s.strip("0") or s.upper() in ("N/A", "NA", "NONE") else s


def _tur(q: Dict[str, ET.Element]) -> str:
    k = q.get("assetCat")
    if k is not None:
        t = TUR.get(k.text or "", "diger")
    else:
        c = q.get("assetConditional")
        s = (c.get("desc") or "") if c is not None else ""
        t = next((a for a, r in _SOZ if r.search(s)), "diger")
    if t == "hisse" and "issuerCat" in q and q["issuerCat"].text == "RF":       # hisse diye yazılan ama ihraççısı kayıtlı fon olan: fonun içindeki fon
        return "fon"
    return t


def kalem(x: ET.Element, net: float) -> List[Any]:
    """Bir satır: [ad, isin, cusip, borsa kodu, ihraççının LEI'si, ağırlık %, ülke (iki harf), tür, adet, vade, faiz %, ihraççı türü, 100 nominalin fiyatı, faizi sabit mi].
    Ödünç verilen hisseler için alınan nakit teminat fonun malı değildir, karşılığı borçtur; ağırlıktan düşülür (TUR'da toplam %121 yerine %100 olur)."""
    q = {c.tag.rpartition("}")[2]: c for c in x}
    t = lambda k: q[k].text if k in q else None
    kim = {c.tag.rpartition("}")[2]: c.get("value") for c in q.get("identifiers") or ()}
    w = _sayi(t("pctVal"))
    c = q["securityLending"].find(_et("cashCollateralCondition")) if "securityLending" in q else None
    if c is not None and c.get("isCashCollateral") == "Y" and net > 0:
        w -= _sayi(c.get("cashCollateralVal")) / net * 100
    tur, ad, kagit, b, adet = _tur(q), _var(t("name")), _var(t("title")), q.get("debtSec"), _sayi(t("balance"))
    if kagit and (not ad or tur in ("tahvil", "menkul", "turev", "not", "diger")):          # tahvilde ihraççının adı değil kâğıdınki ayırt eder
        ad = kagit
    return [" ".join(ad.split()), _var(kim.get("isin")).upper(), _var(t("cusip")).upper(), _var(kim.get("ticker")).upper(), _var(t("lei")).upper(), round(w, 6), (t("invCountry") or "").strip().upper(), tur, adet, _gun(b.findtext(_et("maturityDt"))) if b is not None else 0, _sayi(b.findtext(_et("annualizedRt"))) if b is not None else 0.0, (t("issuerCat") or "").strip().upper(),
            round(_sayi(t("valUSD")) / adet * 100, 4) if b is not None and adet > 0 and t("units") == "PA" and t("curCd") == "USD" else 0.0, int(b is not None and b.findtext(_et("couponKind")) == "Fixed")]


def oku(b: bytes) -> Dict[str, Any]:
    """Raporun belgesi → {ad, gun, net, rows}. gun: portföyün günü; net: net varlık, dolar."""
    ad, gun, net, rows, ust = "", 0, 0.0, [], None                                                              # type: Tuple[str, int, float, List[List[Any]], Any]
    try:
        for ev, x in ET.iterparse(io.BytesIO(b), ("start", "end")):
            if ev == "start":
                if x.tag == _et("invstOrSecs"):
                    ust = x
            elif x.tag == _et("seriesName"):
                ad = " ".join((x.text or "").split())
            elif x.tag == _et("repPdDate"):
                gun = _gun(x.text)
            elif x.tag == _et("netAssets"):
                net = _sayi(x.text)
            elif x.tag == _et("invstOrSec"):
                rows.append(kalem(x, net))
                if ust is not None:
                    ust.clear()                                # 16 bin kalemli tahvil fonunda ağaç bellekte büyümesin
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"Fon raporu okunamadı: {e}", source="SEC")
    if not gun or not rows:
        raise FetchError(errors.CONTRACT, "Fon raporunda portföy yok", source="SEC")
    return {"ad": ad, "gun": gun, "net": net, "rows": rows}


def rapor(cik: int, no: str) -> Dict[str, Any]:
    """Bir raporun portföyü. Belge sıkışık 10 KB–1 MB (Vanguard'ın toplam tahvil fonunda açılınca 19 MB)."""
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", no):
        raise ValueError(no)
    return oku(sec.al(f"{sec.klasor(cik, no)}/primary_doc.xml", timeout=90).body)

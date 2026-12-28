"""SEC (ABD'nin sermaye piyasası kurumu): şirketlerin bildirim listesi, mali tablolarının her kalemi ve belgeleri.

İçerik kamu malıdır; kurum "SEC'in izni olmadan kopyalanabilir ve dağıtılabilir" der (sec.gov/privacy). Kurum, programların kendini bir iletişim adresiyle
tanıtmasını ister ve tanıtmayanı sınırlayabilir (sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data). Adres kullanıcınındır (ayar `sec_ad`),
yalnız sec.gov'a gider. Yazılmamışsa istek genel adla atılır; kurum reddederse beklenir, başka kimlikle yeniden denenmez.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..core import settings
from ..core.http import HOSTS, NEUTRAL, Host, Resp, breaker, fetch

SUNUCU = ("data.sec.gov", "www.sec.gov")
ARSIV = "https://www.sec.gov/Archives/edgar/data"
_sira = Host(0.6, 1, 40, NEUTRAL, cool=600)          # sınır saniyede 10 istektir; hepsi tek sırada ve çok altında gider
for _h in SUNUCU:
    HOSTS[_h] = _sira


def kimlik() -> str:
    """İstemci adı. Kullanıcı adresini yazdıysa kurumun istediği biçim: ad ve iletişim adresi."""
    a = settings.get("sec_ad")
    return f"{NEUTRAL} {a}" if a else NEUTRAL


def al(url: str, expect: Optional[str] = None, **kw) -> Resp:
    return fetch("sec", url, expect=expect, headers={"User-Agent": kimlik()}, **kw)


def serbest() -> None:
    """Kullanıcı adresini yazınca ya da değiştirince bekleme biter."""
    for h in SUNUCU:
        breaker.reset(h)


def dizin() -> Dict[str, int]:
    """{borsa kodu: şirket numarası (CIK)}, 10 bin kadar"""
    v = al("https://www.sec.gov/files/company_tickers.json", "json").json()
    return {str(x["ticker"]).upper(): int(x["cik_str"]) for x in v.values() if x.get("ticker") and x.get("cik_str")}


def dosyalar(cik: int, ek: str = "") -> Dict[str, Any]:
    """Şirketin künyesi ve son bin bildirimi. ek: daha eskilerin dosya adı (`filings.files[].name`); onun yanıtı yalnız sütunlardır."""
    if ek and not re.fullmatch(r"CIK\d{10}-submissions-\d{3}\.json", ek):
        raise ValueError(ek)
    return al("https://data.sec.gov/submissions/" + (ek or "CIK%010d.json" % cik), "json").json()


def kalemler(cik: int) -> Dict[str, Any]:
    """Şirketin bütün mali tablo kalemleri, bütün dönemler: {facts: {us-gaap: {Kalem: {units: {USD: [{start, end, val, accn, fy, fp, form, filed}]}}}}}. Sıkışık 0,3–3 MB; olduğu gibi saklanmaz."""
    return al(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", "json", timeout=60).json()


def cerceve(kalem: str, donem: str, birim: str = "USD", kume: str = "us-gaap") -> Dict[str, Any]:
    """Tek kalemin tek dönemde bütün şirketlerdeki değeri. donem: CY2025, CY2026Q3, CY2026Q3I (o günkü durum)"""
    if not re.fullmatch(r"\w+", kalem) or not re.fullmatch(r"CY\d{4}(Q[1-4]I?)?", donem) or not re.fullmatch(r"[\w-]+", birim + kume):
        raise ValueError(f"{kalem} {donem} {birim}")
    return al(f"https://data.sec.gov/api/xbrl/frames/{kume}/{kalem}/{birim}/{donem}.json", "json").json()


def klasor(cik: int, no: str) -> str:
    """Bildirimin arşivdeki klasörü. no: 0000320193-26-000026"""
    return f"{ARSIV}/{cik}/{no.replace('-', '')}"


def belge(cik: int, no: str, ad: str, expect: Optional[str] = None) -> bytes:
    """Bildirimin içindeki bir dosya"""
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", no) or not re.fullmatch(r"[\w.-]+(/[\w.-]+)?", ad):
        raise ValueError(f"{no} {ad}")
    return al(f"{klasor(cik, no)}/{ad}", expect).body

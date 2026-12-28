"""ABD'de bildirim veren şirketin SEC kaydı: numarası, bildirim listesi, belgelerin bağlantıları.

Numara config/sec_cik.csv'den gelir (kamu verisi), ayda bir yenilenir. New York'ta da işlem gören yabancı şirketin asıl hissesinden de bulunur: INT:ASML.AS.
"""
from __future__ import annotations

import csv
import datetime as dt
from typing import Dict, List, NamedTuple, Optional

from ..core import cache, errors, paths
from ..core.db import mdb
from ..core.errors import FetchError
from ..sources import sec
from . import borsa, inst, wfin

TAZE = 3 * 3600.0
YAPILI = ("424B2", "424B3", "424B5", "424B8", "FWP")          # bankaların yapılandırılmış ürün belgeleri; JPMorgan'da yılda 25 bin, listeyi boğar
_cik: Dict[str, int] = {}


class Bildirim(NamedTuple):
    no: str                          # 0000320193-26-000026
    tur: str                         # 10-K, 10-Q, 8-K, 20-F, 6-K, 4, 144, SC 13G …
    gun: int                         # verildiği gün
    donem: int                       # ait olduğu dönemin sonu ya da olayın günü; yoksa 0
    ts: int                          # kabul anı, epoch saniye
    madde: str                       # 8-K maddeleri: "2.02,9.01"
    belge: str                       # asıl belgenin adı
    ad: str                          # belgenin kurumdaki kısa adı
    xbrl: bool                       # sayıları makinece okunuyor
    boy: int

    def var(self, m: str) -> bool:
        return m in self.madde.split(",")


class Sirket(NamedTuple):
    cik: int
    ad: str
    sic: str                         # iş kolu kodu
    ye: str                          # mali yılın bittiği gün: "0925"
    sinif: str                       # Large accelerated filer …
    hepsi: List[Bildirim]            # yeniden eskiye; son bin bildirim ya da son bir yıl, hangisi uzunsa
    eski: List[str]                  # daha eskilerin dosyaları
    meta: cache.Meta


def numaralar() -> Dict[str, int]:
    """{BRK-B: 1067983}"""
    if not _cik:
        with open(paths.CONFIG / "sec_cik.csv", encoding="utf-8", newline="") as f:
            _cik.update((r["kod"], int(r["cik"])) for r in csv.DictReader(x for x in f if not x.startswith("#")))
        x = cache.read("sec:cik")
        _cik.update(x[0] if x else {})
    return _cik


def yenile() -> int:
    """Yeni halka arzlar ve kod değişiklikleri; ayda bir (jobs)."""
    v = sec.dizin()
    if len(v) < 5000:
        raise FetchError(errors.CONTRACT, f"yalnız {len(v)} şirket")
    cache.write("sec:cik", v, "SEC")
    _cik.clear()
    return len(v)


def _abd(sym: str) -> List[str]:
    """Hissenin New York'taki kodları: kendisi ya da yurt dışındaki asıl hissenin kopyaları"""
    r = inst.get(sym)
    if not r:
        return []
    return [r["code"]] if r["kind"] == "US" else [x["code"] for x in wfin.copies(r) if x["kind"] == "US"] if r["kind"] == "INT" else []


def cik(sym: str) -> int:
    """Şirketin SEC numarası; SEC'e bildirim vermiyorsa 0"""
    n = numaralar()
    return next((n[k] for k in (c.replace(".", "-").replace("/", "-") for c in _abd(sym)) if k in n), 0)


def _gun(s: str) -> int:
    return int(s.replace("-", "")) if s else 0


def _satirlar(r: dict) -> List[list]:
    out, cok = [], len(r["accessionNumber"]) > 1100
    for i, no in enumerate(r["accessionNumber"]):
        if cok and r["form"][i] in YAPILI:
            continue
        t = r["acceptanceDateTime"][i]
        ts = int(dt.datetime.strptime(t[:19] + "+0000", "%Y-%m-%dT%H:%M:%S%z").timestamp()) if t else 0
        out.append([no, r["form"][i], _gun(r["filingDate"][i]), _gun(r["reportDate"][i]), ts, r["items"][i] or "", r["primaryDocument"][i] or "", r["primaryDocDescription"][i] or "", bool(r["isXBRL"][i]), r["size"][i] or 0])
    return out


def _oku(n: int) -> dict:
    v = sec.dosyalar(n)
    f = v["filings"]
    return {"ad": v.get("name") or "", "sic": v.get("sic") or "", "ye": v.get("fiscalYearEnd") or "", "sinif": v.get("category") or "", "d": _satirlar(f["recent"]), "eski": [x["name"] for x in f.get("files") or ()]}


def sirket(sym: str, wait: float = 8.0) -> Optional[Sirket]:
    """Künye ve son bin bildirim; SEC'e bildirim vermiyorsa None. Liste bir istektir ve üç saat taze sayılır; eskisi hemen döner, yenisi arkada gelir."""
    n = cik(sym)
    if not n:
        return None
    v, m = cache.get(f"sec:dos:{n}", TAZE, lambda: _oku(n), src="SEC", wait=wait)
    return Sirket(n, v["ad"], v["sic"], v["ye"], v["sinif"], [Bildirim(*x) for x in v["d"]], v["eski"], m)


def eskiler(s: Sirket, dosya: int = 99) -> List[Bildirim]:
    """Son binden eskiler, yeniden eskiye. Bir kez alınır; geçmiş değişmez, yalnız yeni dosya eklenir. dosya: en yeni kaç dosya; çok belge veren bankada yüzden çoktur."""
    out: List[Bildirim] = []
    for ad in s.eski[:dosya]:
        v, _ = cache.get(f"sec:dos:{s.cik}:{ad[-8:-5]}", 90 * 86400, lambda ad=ad: _satirlar(sec.dosyalar(s.cik, ad)), src="SEC", wait=15)
        out += [Bildirim(*x) for x in v]
    return out


def yerel(ts: float) -> dt.datetime:
    """New York saatiyle an"""
    return borsa.local(borsa.need("US"), dt.datetime.fromtimestamp(ts, dt.timezone.utc))


def aksam(ts: float) -> bool:
    """Kapanıştan (16.00) sonra mı kabul edildi? O zaman fiyatın tepkisi ertesi işlem günündedir."""
    return yerel(ts).hour >= 16


def adres(cik: int, b: Bildirim) -> str:
    """Belgenin tarayıcıda açılacak bağlantısı"""
    return f"{sec.klasor(cik, b.no)}/{b.belge or b.no + '-index.htm'}"


def ozet_adres(cik: int, no: str) -> str:
    """Bildirimin bütün belgelerinin listesi"""
    return f"{sec.klasor(cik, no)}/{no}-index.htm"


def kayitli(sym: str) -> bool:
    """Bildirim listesi elde mi? (ağa gitmez)"""
    n = cik(sym)
    return bool(n and mdb.val("SELECT 1 FROM kv WHERE k=?", f"sec:dos:{n}"))

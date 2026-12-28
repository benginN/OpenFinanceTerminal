"""Avrupa'nın resmî ortaklık ve yönetici işlemi kayıtları.

Almanya: BaFin'in %3'ü aşan oy hakları tablosu ve yönetici işlemleri. Koşulu, kaynağı yazarak paylaşmaya izin verir ("may generally be stored, shared and reproduced … only with a clear citation of the source").
İsveç: Finansinspektionen'in yönetici işlemleri kaydı ("may be freely processed and re-used without special permission"; kaynak ve gün yazılır). Yanıtı bir dakikayı bulur: arkada istenir.
"""
from __future__ import annotations

import csv
import io
import re
from typing import List, Optional
from urllib.parse import quote_plus

from ..core import errors
from ..core.errors import FetchError
from ..core.http import HOSTS, NEUTRAL, Host, fetch

_DE = "https://portal.mvp.bafin.de/database"
ORTAK = f"{_DE}/AnteileInfo/aktiengesellschaft.do?d-3611442-e=1&cmd=zeigeGesamtExport&6578706f7274=1"
ISLEM = _DE + "/DealingsInfo/sucheForm.do?meldepflichtigerName=&zeitraum={z}&d-4000784-e=1&emittentButton=Suche+Emittent&emittentName=&zeitraumVon={a}&emittentIsin={isin}&6578706f7274=1&zeitraumBis={b}"
SE = "https://marknadssok.fi.se/publiceringsklient/en-GB/Search/Search?SearchFunctionType=Insyn&Utgivare={ad}&PersonILedandeSt%C3%A4llningNamn=&Transaktionsdatum.From=&Transaktionsdatum.To=&Publiceringsdatum.From={a}&Publiceringsdatum.To={b}&button=export&Page=1"
SITE = {"DE": f"{_DE}/DealingsInfo/", "DE_ORT": f"{_DE}/AnteileInfo/", "SE": "https://marknadssok.fi.se/publiceringsklient/en-GB/Search/Start/Insyn"}
HOSTS["portal.mvp.bafin.de"] = Host(2.0, 1, 60, NEUTRAL)
HOSTS["marknadssok.fi.se"] = Host(5.0, 1, 60, NEUTRAL)


def _sayi(s: str) -> Optional[float]:
    """16.450,20 EUR → 16450.2"""
    m = re.match(r"\s*(-?[\d.]+(?:,\d+)?)", s or "")
    return float(m[1].replace(".", "").replace(",", ".")) if m and re.search(r"\d", m[1]) else None


def _gun(s: str) -> int:
    """23.12.2026 ya da 23/12/2026 00:00:00 → 20261223"""
    m = re.match(r"\s*(\d\d)[./](\d\d)[./](\d{4})", s or "")
    return int(m[3] + m[2] + m[1]) if m else 0


def _t(d: int, ay: str = ".") -> str:
    return f"{d % 100:02d}.{d // 100 % 100:02d}.{d // 10000}" if ay == "." else f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d}"


GOREV_DE = {"Vorstand": "yonetim", "Aufsichtsrat": "kurul", "in enger Beziehung": "yakin", "Sonstige Führungsperson": "yonetim"}


def almanya(b: bytes) -> List[list]:
    """[işlem günü, bildirim günü, ISIN, şirket, kişi, görev, "P"|"S"|"D", adet, fiyat, tutar, para, borsada mı]. Yalnız hisseler."""
    xs = list(csv.reader(io.StringIO(b.decode("utf-8-sig", "replace")), delimiter=";"))
    if not xs or xs[0][:3] != ["Emittent", "Bafin-ID", "ISIN"]:
        raise FetchError(errors.CONTRACT, "BaFin dosyasının biçimi değişmiş")
    out = []
    for x in xs[1:]:
        if len(x) < 12 or x[5] != "Aktie" or not _gun(x[10]):
            continue
        p, t = _sayi(x[7]), _sayi(x[8])
        out.append([_gun(x[10]), _gun(x[9]) or _gun(x[10]), x[2].strip(), x[0].strip(), " ".join(x[3].split()), GOREV_DE.get(x[4], "yonetim"), {"Kauf": "P", "Verkauf": "S"}.get(x[6], "D"),
                    t / p if t and p else None, p or None, t or None, (x[8] or x[7]).strip()[-3:] if t else "", bool(x[11].strip()) and not re.search(r"au(ß|ss)er", x[11], re.I)])
    return out


def almanya_sirket(isin: str, a: int, b: int) -> List[list]:
    """Bir şirketin iki gün arasındaki bütün yönetici işlemleri"""
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", isin):
        raise ValueError(isin)
    return almanya(fetch("bafin", ISLEM.format(z=0, isin=isin, a=_t(a), b=_t(b)), expect="csv", timeout=60).body)


def almanya_son() -> List[list]:
    """Bütün Almanya, son birkaç hafta"""
    return almanya(fetch("bafin", ISLEM.format(z=2, isin="", a="", b=""), expect="csv", timeout=60).body)


GOREV_SE = (("Board", "kurul"), ("Chief", "yonetim"), ("senior", "yonetim"), ("CEO", "yonetim"))
ALIS_SE = {"Acquisition": "P", "Disposal": "S"}


def isvec(b: bytes) -> List[list]:
    """almanya() ile aynı sütunlar. Düzeltilmiş (Revised) kayıtlar atılır; hak kullanımına bağlı alış D sayılır."""
    s = b.decode("utf-16" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le", "replace")
    xs = list(csv.reader(io.StringIO(s), delimiter=";"))
    if not xs or "ISIN" not in xs[0] or "Nature of transaction" not in xs[0]:
        raise FetchError(errors.CONTRACT, "İsveç kaydının biçimi değişmiş")
    i = {n: k for k, n in enumerate(xs[0])}
    tur = i.get("Intrument type", i.get("Instrument type", 0))
    out = []
    for x in xs[1:]:
        if len(x) < len(i) - 1 or x[i["Status"]] != "Current" or x[tur] != "Share":
            continue
        d, q, p = _gun(x[i["Transaction date"]]), float(x[i["Volume"]] or 0), float(x[i["Price"]] or 0)
        g = x[i["Position"]].replace("\xa0", " ")
        if not d or x[i["Unit"]] != "Quantity":
            continue
        k = "D" if x[i["Linked to share option programme"]] else ALIS_SE.get(x[i["Nature of transaction"]], "D")
        out.append([d, _gun(x[i["Publication date"]]) or d, x[i["ISIN"]].strip(), x[i["Issuer"]].strip(), " ".join(x[i["Person discharging managerial responsibilities"]].split()), "yakin" if x[i["Closely associated"]] else next((v for w, v in GOREV_SE if w in g), "yonetim"), k,
                    q or None, p or None, q * p or None, x[i["Currency"]], "Outside" not in x[i["Trading venue"]]])
    return out


def isvec_sirket(ad: str, a: int, b: int) -> List[list]:
    """Adı bununla başlayan ihraççıların iki gün arasındaki bildirimleri; ISIN'le ayıklamak çağıranın işidir"""
    return isvec(fetch("fi", SE.format(ad=quote_plus(ad), a=_t(a, "-"), b=_t(b, "-")), timeout=170).body)


def ortaklar() -> List[list]:
    """Almanya'da oy hakkının %3'ünü aşan ortaklar: [şirket, ortak, hisse %, araç %, toplam %, gün]. Günü eski olan kayıt o günden beri değişiklik bildirilmediğini gösterir."""
    xs = list(csv.reader(io.StringIO(fetch("bafin", ORTAK, expect="csv", timeout=60).body.decode("utf-8-sig", "replace")), delimiter=";"))
    out = ortak_satirlari(xs)
    if len(out) < 500:
        raise FetchError(errors.CONTRACT, "BaFin ortaklar tablosunun biçimi değişmiş")
    return out


def ortak_satirlari(xs: List[List[str]]) -> List[list]:
    return [[x[0].strip(), " ".join(x[3].split()), _sayi(x[6]), _sayi(x[7]), _sayi(x[8]) if x[8].strip() not in ("", "0,0") else _sayi(x[6]), _gun(x[9])] for x in xs if len(x) >= 10 and _gun(x[9])]

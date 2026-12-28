"""Takasbank Ödünç Pay Piyasası: payı ödünç almanın yıllık oranı (gün gün) ve geri verilmemiş ödünç.

Kaynak iki Excel dosyası verir. Günlük bültende hisse satırları yalnız olağan emirlerdir; özel emirle kurulan sözleşmeler tek satırlık toplamda görünür. Bu yüzden
açık ödünç, günlük işlemlerden toplanarak bulunamaz; ayrı dosyadan, gün gün istenir. İşlem olmayan bir gün istenirse sunucu yanıt vermeden bekletiyor: çağıran yalnız
seans günlerini sormalıdır.
"""
from __future__ import annotations

import zipfile
from typing import Dict, List, Tuple

from ..core import errors, sheet, tr
from ..core.errors import FetchError
from ..core.http import fetch

BASE = "https://www.takasbank.com.tr/plugins/"
GUNLUK = {"d": "İşlem Tarihi", "gun": "Gün Sayısı", "code": "Kıymet Kodu", "lo": "Min. Oran", "hi": "Max. Oran", "rate": "Ort. Oran", "qty": "Adet", "val": "Piyasa Değeri(TL)", "n": "Sözleşme Sayısı"}
ACIK = {"code": "Kıymet Kodu", "vade": "Vade", "qty": "Adet", "val": "Piyasa Değeri"}


def _satirlar(b: bytes, kolon: Dict[str, str]) -> List[dict]:
    """İlk sayfanın satırları, sütunlar başlıklarındaki ada göre. Kodu olmayan satır (dipteki toplamlar) girmez."""
    try:
        v = next(iter(sheet.xlsx(b).values()), [])
    except (KeyError, ValueError, zipfile.BadZipFile, SyntaxError) as e:
        raise FetchError(errors.CONTRACT, f"Excel dosyası okunamadı: {type(e).__name__}")
    bas = [str(x or "").strip() for x in v[0]] if v else []
    yok = [x for x in kolon.values() if x not in bas]
    if yok:
        raise FetchError(errors.CONTRACT, "beklenen sütun yok: " + ", ".join(yok)[:100])
    yer = {k: bas.index(x) for k, x in kolon.items()}
    out = []
    for r in v[1:]:
        x = {k: r[i] if i < len(r) else None for k, i in yer.items()}
        if x["code"] and x["qty"]:
            out.append(x)
    return out


def _gun(x: object) -> int:
    try:
        g, a, y = str(x).split(".")
        return int(y) * 10000 + int(a) * 100 + int(g)
    except ValueError:
        raise FetchError(errors.CONTRACT, f"tarih okunamadı: {str(x)[:20]}")


def gunluk_oku(b: bytes) -> List[Tuple[str, int, float, float, float, float, float, int]]:
    """(kod, gün, ortalama oran, en düşük, en yüksek, adet, TL tutar, sözleşme). Bir hissenin aynı gün değişik vadeli satırları tutarla ağırlıklı tek satır olur."""
    top: Dict[Tuple[str, int], List[dict]] = {}
    for x in _satirlar(b, GUNLUK):
        if x["rate"] is None or not x["val"]:
            continue
        if not 0 <= x["lo"] <= x["rate"] + 0.011 <= x["hi"] + 0.022:                 # ortalama iki uçla birlikte yuvarlanmış; aralığın dışına taşan satır bozuktur
            raise FetchError(errors.CONTRACT, f"{x['code']}: oran sırası bozuk")
        top.setdefault((str(x["code"]).strip(), _gun(x["d"])), []).append(x)
    out = []
    for (k, d), xs in sorted(top.items(), key=lambda q: (q[0][1], q[0][0])):
        t = sum(x["val"] for x in xs)
        out.append((k, d, sum(x["rate"] * x["val"] for x in xs) / t, min(x["lo"] for x in xs), max(x["hi"] for x in xs), sum(x["qty"] for x in xs), t, int(sum(x["n"] or 0 for x in xs))))
    return out


def acik_oku(b: bytes) -> List[Tuple[str, float, float]]:
    """(kod, adet, TL değeri): geri verilmemiş ödünç, bütün vadeler toplanmış."""
    top: Dict[str, List[float]] = {}
    for x in _satirlar(b, ACIK):
        t = top.setdefault(str(x["code"]).strip(), [0.0, 0.0])
        t[0] += x["qty"]
        t[1] += x["val"] or 0
    return [(k, q, v) for k, (q, v) in sorted(top.items())]


def gunluk(a: int, b: int) -> list:
    """İki gün arasındaki ödünç işlemleri. İki aydan uzun aralık istenmemeli: iki ay 100 KB ve 5 saniyedir."""
    r = fetch("takasbank", BASE + "ExcelExportOPSPDailyNewsletter", params={"startDate": a, "endDate": b, "lang": "T", "language": "tr"}, expect="zip", timeout=60, retries=1)
    v = gunluk_oku(r.body)
    disi = [x for x in v if not a <= x[1] <= b]
    if disi:
        raise FetchError(errors.CONTRACT, f"istenmeyen gün geldi: {tr.iso(disi[0][1])}")
    return v


def acik(d: int) -> list:
    """O günün sonunda geri verilmemiş ödünç. Dosyada tarih yazmaz: birden çok gün istenirse günler birbirine karışır, bu yüzden tek gün sorulur. Kaydı olmayan günde yanıt boştur."""
    b = fetch("takasbank", BASE + "ExcelExportOpspOpenTransactions", params={"startDate": d, "endDate": d, "lang": "T"}, timeout=45, retries=1).body
    return acik_oku(b) if b else []

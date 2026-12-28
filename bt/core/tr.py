"""Türkçe metin, sayı ve tarih yardımcıları. Başka yerde lower()/upper() kullanılmaz."""
from __future__ import annotations

import datetime as dt
import decimal
import math
import re
from typing import Optional

_LOW = str.maketrans({"I": "ı", "İ": "i"})
_UP = str.maketrans({"i": "İ", "ı": "I"})
_FOLD = str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU")


def lower(s: str) -> str:
    return s.translate(_LOW).lower()


def upper(s: str) -> str:
    return s.translate(_UP).upper()


def fold(s: str) -> str:
    """Arama anahtarı: harf büyüklüğü ve Türkçe işaretler önemsizdir."""
    return re.sub(r"\s+", " ", (s or "").translate(_FOLD).lower().replace("\u0307", "")).strip()


def title(s: str) -> str:
    """BÜYÜK HARFLİ ada göre başlık biçimi."""
    out = []
    for w in (s or "").split():
        out.append(w if len(w) <= 2 or any(c.isdigit() for c in w) or "." in w else upper(w[0]) + lower(w[1:]))
    return " ".join(out)


_UYUM = re.compile(r"([eiöüEİÖÜ][^\W\d_aeıioöuüAEIİOÖUÜ]*)ı")


def harmony(s: str) -> str:
    """Kaynakta İ yerine I yazılmış sözcükleri onarır: Değışken → Değişken. İnce ünlüden sonra ı gelmez; soyadlarında gelir (Gürpınar), onlara uygulanmaz."""
    while _UYUM.search(s):
        s = _UYUM.sub(r"\1i", s)
    return s


_L = r"[^\W\d_]"
_QUOTE = re.compile(r"(?<![\w.)])\?(?=\S)([^?\n]{2,90}?)(?<=\S)\?(?!\w)")
_APOS = re.compile(rf"(?<=[\w.)\"”%])\?(?={_L}{{1,8}}\b)")
_DASH = re.compile(r"(?<=\S) \? (?=\S)")


def mend(s: str) -> str:
    """Kaynakta “?” olarak bozulmuş kıvrık işaretleri onarır: A.Ş.?nin → A.Ş.'nin, ?Sermaye? → “Sermaye”, 2025 ? 2026 → 2025 – 2026."""
    s = " ".join((s or "").split())
    if "?" not in s:
        return s
    return _DASH.sub(" – ", _APOS.sub("'", _QUOTE.sub(r"“\1”", s)))


def shorten(s: str, n: int) -> str:
    """Sözcüğü bölmeden en çok n harfe kısaltır."""
    s = " ".join((s or "").split())
    if len(s) <= n:
        return s
    k = s.rfind(" ", 0, n)
    return s[:k if k > n * 0.6 else n - 1].rstrip(" ,;:-–(") + "…"


def num(s, default=None) -> Optional[float]:
    """Noktalı ondalık (1234.5). Boş ve geçersiz değer None olur, asla 0 olmaz."""
    if s is None:
        return default
    if isinstance(s, (int, float)):
        return float(s) if s == s and abs(s) != float("inf") else default
    s = str(s).strip().replace("\u00a0", "")
    if s in ("", "-", "–", "N/A", "null", "None", "."):
        return default
    try:
        v = float(s)
    except ValueError:
        return default
    return v if v == v and abs(v) != float("inf") else default


def num_tr(s, default=None) -> Optional[float]:
    """Türkçe biçim (1.234,56 ya da %12,3)."""
    if s is None:
        return default
    s = str(s).strip().replace("%", "").replace("\u00a0", "").replace(" ", "")
    if s in ("", "-", "–"):
        return default
    return num(s.replace(".", "").replace(",", "."), default)


def num_in(s, default=None) -> Optional[float]:
    """Elle yazılan sayı: 1.234,56 · 1234.56 · 340.25 · 0.125 · %12,5. Tek nokta ondalıktır; 1.234 gibi üçlü küme binliktir."""
    if s is None or isinstance(s, (int, float)):
        return default if s is None or isinstance(s, bool) else num(s, default)
    s = re.sub(r"[%₺$€\s\u00a0]|TL$|TRY$|USD$|EUR$", "", str(s).strip()).replace("−", "-")
    if "," in s:
        return num(s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", ""), default)
    return num(s.replace(".", "") if re.match(r"^-?[1-9]\d{0,2}(\.\d{3})+$", s) else s, default) if s else default


def num_us(s, default=None) -> Optional[float]:
    """İngilizce biçim (1,234.56 ya da +0.71%)."""
    if s is None:
        return default
    return num(str(s).strip().replace(",", "").replace("%", "").replace("+", ""), default)


_SUF = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def num_abbr(s) -> Optional[float]:
    """5.023T, 14.53B gibi kısaltmalı sayı."""
    if s is None:
        return None
    s = str(s).strip().replace(",", "").replace("$", "")
    if s and s[-1].upper() in _SUF:
        v = num(s[:-1])
        return None if v is None else v * _SUF[s[-1].upper()]
    return num(s)


def utc(ts: float) -> dt.datetime:
    """Unix anı → UTC. Windows'un kendi çevirisi 1970'ten öncesini kabul etmez; eski ABD hisselerinin geçmişi oradan başlar."""
    return dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(seconds=ts)


_SIFIR = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def an(t: float, tz: dt.tzinfo) -> dt.datetime:
    """Zaman damgasından tarih. Windows'ta datetime.fromtimestamp 1970 öncesini kabul etmez; bu eder."""
    return (_SIFIR + dt.timedelta(seconds=t)).astimezone(tz)


def ymd(d) -> int:
    """date/datetime/'YYYY-MM-DD'/'DD.MM.YYYY'/'DD/MM/YYYY'/'YYYYMMDD' → 20261224"""
    if isinstance(d, int):
        return d
    if isinstance(d, (dt.date, dt.datetime)):
        return d.year * 10000 + d.month * 100 + d.day
    s = str(d).strip()[:10]
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s)
    if m:
        y, mo, da = map(int, m.groups())
    else:
        m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$", s)
        if m:
            da, mo, y = map(int, m.groups())
        elif re.match(r"^\d{8}", s):
            y, mo, da = int(s[:4]), int(s[4:6]), int(s[6:8])
        else:
            raise ValueError(f"Tarih okunamadı: {d!r}")
    dt.date(y, mo, da)
    return y * 10000 + mo * 100 + da


def to_date(n) -> dt.date:
    n = ymd(n)
    return dt.date(n // 10000, n // 100 % 100, n % 100)


def iso(n) -> str:
    n = ymd(n)
    return f"{n // 10000:04d}-{n // 100 % 100:02d}-{n % 100:02d}"


AYLAR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
AY = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")
GUN = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def month(ym: int, short: bool = False) -> str:
    """202609 → Eylül 2026"""
    return f"{(AY if short else AYLAR)[ym % 100 - 1]} {ym // 100}"


def day(d, year: bool = True) -> str:
    """20261224 → 24 Ara 2026"""
    d = ymd(d)
    return f"{d % 100} {AY[d // 100 % 100 - 1]}" + (f" {d // 10000}" if year else "")


_WIDE = decimal.Context(prec=340, rounding=decimal.ROUND_HALF_UP)
_SWAP = str.maketrans(",.", ".,")


def _signed(x, dec: int, sign: bool, unit: str) -> str:
    """Yuvarlama web/js/core/fmt.js ile aynıdır: yarım yukarı (12,5 → 13). Aynı sayı tabloda ve cümlede farklı görünmez."""
    if x is None or not abs(x) < math.inf:
        return "–"
    q = abs(decimal.Decimal(repr(float(x)))).quantize(decimal.Decimal(1).scaleb(-dec), context=_WIDE)
    return ("" if not q else "−" if x < 0 else "+" if sign else "") + unit + f"{q:,f}".translate(_SWAP)


def fmt(x, dec: int = 2, sign: bool = False) -> str:
    """1234.5 → 1.234,50"""
    return _signed(x, dec, sign, "")


def pct(x, dec: int = 1, sign: bool = False) -> str:
    """12.34 → %12,3 · −2.5 → −%2,5"""
    return _signed(x, dec, sign, "%")


_EK = {"0": "ı", "1": "i", "2": "si", "3": "ü", "4": "ü", "5": "i", "6": "sı", "7": "si", "8": "i", "9": "u",
       "10": "u", "20": "si", "30": "u", "40": "ı", "50": "si", "60": "ı", "70": "i", "80": "i", "90": "ı"}


def suf(n: str, case: str = "") -> str:
    """Sayıya okunuşunun aldığı iyelik ekini yazar: suf("29") → 29'u, suf("6", "nden") → 6'sından, suf("10", "yle") → 10'uyla."""
    s = n.split(",")[-1].replace(".", "")
    z = len(s) - len(s.rstrip("0"))
    e = _EK["0"] if z == len(s) else _EK[s[-1]] if not z else _EK[s[-2] + "0"] if z == 1 else "ü" if z == 2 else "i" if z < 6 else "u"       # yüz, bin, milyon
    return f"{n}'{e}{case.replace('e', 'a') if e[-1] in 'ıu' else case}"


def big(x, dec: Optional[int] = None) -> str:
    """Büyük tutar, üç anlamlı basamak: 1,23 mr · 12,3 mr · 123 mr"""
    if x is None or not abs(x) < math.inf:
        return "–"
    a = abs(x)
    for k, u in ((1e12, "tn"), (1e9, "mr"), (1e6, "mn"), (1e3, "bin")):
        if a >= k * 0.9995:
            return f"{fmt(x / k, dec if dec is not None else 0 if a / k >= 100 else 1 if a / k >= 10 else 2)} {u}"
    return fmt(x, dec if dec is not None else 0 if a >= 100 or a == int(a) else 2)

"""Ekranda yazan saat. İçeride her an Unix saniyesi ya da İstanbul saatidir; kullanıcının gördüğü her saat buradan geçer.

Saat dilimini tarayıcı söyler ve o dilimin saat değişikliklerini de gönderir: Windows'ta saat dilimi veritabanı yoktur, burada hesaplanamaz.
Sayı olarak giden anları web/js/core/fmt.js, metne yazılanları burası aynı çizelgeyle çevirir. Tarayıcı daha bağlanmadıysa İstanbul saati yazılır.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from bisect import bisect_right
from functools import lru_cache
from typing import Any, Tuple, Union

from . import settings

An = Union[float, dt.datetime]
Cizelge = Tuple[Tuple[int, int], ...]          # (bu andan başlayarak, UTC farkı sn)
IST = "Europe/Istanbul"
SABIT: Cizelge = ((0, 10800),)                 # programın içindeki saat; İstanbul için geçmişte de tek fark kullanılır
UTC = dt.timezone.utc
# Borsaların saat dilimi: "borsanın saati" seçeneği ve tarayıcı dilimi göndermeden seçilen dilim borsa.py'nin kurallarıyla hesaplanır
BORSA = {"TR": IST, "US": "America/New_York", "CA": "America/Toronto", "BR": "America/Sao_Paulo", "MX": "America/Mexico_City", "CL": "America/Santiago", "AR": "America/Argentina/Buenos_Aires", "GB": "Europe/London", "DE": "Europe/Berlin", "FR": "Europe/Paris",
         "CH": "Europe/Zurich", "NL": "Europe/Amsterdam", "ES": "Europe/Madrid", "IT": "Europe/Rome", "SE": "Europe/Stockholm", "NO": "Europe/Oslo", "DK": "Europe/Copenhagen", "FI": "Europe/Helsinki", "BE": "Europe/Brussels", "AT": "Europe/Vienna", "IE": "Europe/Dublin",
         "PT": "Europe/Lisbon", "PL": "Europe/Warsaw", "GR": "Europe/Athens", "CZ": "Europe/Prague", "HU": "Europe/Budapest", "RO": "Europe/Bucharest", "IS": "Atlantic/Reykjavik", "EE": "Europe/Tallinn", "LV": "Europe/Riga", "LT": "Europe/Vilnius", "JP": "Asia/Tokyo",
         "CN": "Asia/Shanghai", "HK": "Asia/Hong_Kong", "IN": "Asia/Kolkata", "KR": "Asia/Seoul", "TW": "Asia/Taipei", "AU": "Australia/Sydney", "SG": "Asia/Singapore", "MY": "Asia/Kuala_Lumpur", "TH": "Asia/Bangkok", "ID": "Asia/Jakarta", "PH": "Asia/Manila",
         "NZ": "Pacific/Auckland", "SA": "Asia/Riyadh", "AE": "Asia/Dubai", "QA": "Asia/Qatar", "KW": "Asia/Kuwait", "EG": "Africa/Cairo", "IL": "Asia/Jerusalem", "ZA": "Africa/Johannesburg"}
# Şehirlerin Türkçesi; öteki dillerde dilimin kendi adı yazılır
SEHIR = {"Istanbul": "İstanbul", "London": "Londra", "Athens": "Atina", "Rome": "Roma", "Moscow": "Moskova", "Vienna": "Viyana", "Zurich": "Zürih", "Brussels": "Brüksel", "Lisbon": "Lizbon", "Copenhagen": "Kopenhag", "Prague": "Prag", "Budapest": "Budapeşte",
         "Bucharest": "Bükreş", "Warsaw": "Varşova", "Kyiv": "Kiev", "Sofia": "Sofya", "Belgrade": "Belgrad", "Cairo": "Kahire", "Riyadh": "Riyad", "Baku": "Bakü", "Tehran": "Tahran", "Jerusalem": "Kudüs", "Singapore": "Singapur", "Shanghai": "Şanghay", "Seoul": "Seul",
         "Sydney": "Sidney", "Nicosia": "Lefkoşa", "Tbilisi": "Tiflis", "Yerevan": "Erivan", "Damascus": "Şam", "Baghdad": "Bağdat", "Beirut": "Beyrut", "Algiers": "Cezayir", "Tunis": "Tunus", "Luxembourg": "Lüksemburg", "Kolkata": "Kalküta", "Calcutta": "Kalküta",
         "Mexico City": "Meksiko", "Tashkent": "Taşkent", "Almaty": "Almatı", "Sarajevo": "Saraybosna", "Skopje": "Üsküp", "Jakarta": "Cakarta", "Kuwait": "Kuveyt", "Qatar": "Katar", "Reykjavik": "Reykjavik"}

_INGILIZCE = {"Calcutta": "Kolkata", "Kiev": "Kyiv"}          # tarayıcıların hâlâ gönderdiği eski adlar


def _temiz(g: Any) -> Cizelge:
    """Tarayıcının gönderdiği çizelge; biçimi bozuksa ValueError."""
    if not isinstance(g, (list, tuple)) or not 1 <= len(g) <= 400:
        raise ValueError("çizelge değil")
    out = tuple((int(a), int(f)) for a, f in g)
    if any(abs(f) > 16 * 3600 for _, f in out) or any(x[0] >= y[0] for x, y in zip(out, out[1:])):
        raise ValueError("çizelge bozuk")
    return out


def kur(ad: Any, g: Any) -> str:
    """Tarayıcıdan gelen dilim saklanır. Dönen: dilimin adı"""
    ad = settings.shape("saat", ad)
    if not ad or ad == "borsa":
        raise ValueError("saat dilimi değil")
    settings.put("saat.dilim", {"ad": ad, "g": _temiz(g)})
    return ad


@lru_cache(maxsize=16)
def _borsa(id: str, yil: int) -> Cizelge:
    """Borsanın kendi yaz saati kuralından (bt/model/borsa.py) çizelge: 2015'ten üç yıl sonrasına."""
    if id == "TR":
        return SABIT
    from ..model import borsa                  # borsa core'u içe aktarır; döngü olmasın
    b = borsa.need(id)
    f = lambda t: int(borsa.zone(b, dt.datetime.fromtimestamp(t, UTC)).utcoffset(None).total_seconds())          # type: ignore[union-attr]
    out, t, son = [(0, f(1420070400))], 1420070400, int(dt.datetime(yil + 3, 1, 1, tzinfo=UTC).timestamp())
    while b.dst and t < son:
        n = t + 14 * 86400
        if f(n) != out[-1][1]:
            a, z = t, n
            while z - a > 1:
                m = (a + z) // 2
                a, z = (m, z) if f(m) == out[-1][1] else (a, m)
            out.append((z, f(z)))
        t = n
    return tuple(out)


def cizelge() -> Tuple[str, Cizelge]:
    """(dilimin adı, saat değişiklikleri): ayarda seçilen, boşsa tarayıcınınki."""
    k, v = settings.get("saat"), settings.load("saat.dilim") or {}
    yil = time.gmtime().tm_year
    if k == "borsa":
        from ..model import ev
        e = ev.ev().id
        return BORSA.get(e, IST), _borsa(e, yil)
    ad = v.get("ad") or IST
    if k and k != ad:                          # seçilen dilimin çizelgesi daha gelmedi
        e = next((a for a, z in BORSA.items() if z == k), "")
        if e:
            return k, _borsa(e, yil)
    if ad in (IST, "Turkey", "Asia/Istanbul"):
        return IST, SABIT
    try:
        return ad, _temiz(v.get("g"))
    except (ValueError, TypeError):
        return IST, SABIT


def fark(t: float) -> int:
    """O anda kullanıcının saatinin UTC farkı, saniye."""
    g = cizelge()[1]
    return g[max(0, bisect_right(g, (t, 1 << 30)) - 1)][1]


def yerel(t: An = 0) -> dt.datetime:
    """Anın kullanıcının saatindeki karşılığı; verilmezse şimdi."""
    s = t.timestamp() if isinstance(t, dt.datetime) else float(t or time.time())
    return dt.datetime.fromtimestamp(s, dt.timezone(dt.timedelta(seconds=fark(s))))


def hm(t: An = 0) -> str:
    """17:13"""
    return yerel(t).strftime("%H:%M")


def gun(t: An = 0) -> int:
    """Anın kullanıcının takvimindeki günü: 20261227. Akşam New York'ta olan, İstanbul'da ertesi gündür."""
    x = yerel(t)
    return x.year * 10000 + x.month * 100 + x.day


def gunlu(t: An) -> str:
    """09:00 · 09:00 yarın · 09:00 Pzt"""
    x = yerel(t)
    g = (x.date() - yerel().date()).days
    return x.strftime("%H:%M") + ("" if g == 0 else " yarın" if g == 1 else " " + ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")[x.weekday()])


def bugun(h: float) -> str:
    """Her gün İstanbul'da h saatinde olan iş, kullanıcının saatiyle: 18.5 → Berlin'de 16:30"""
    from . import cal
    return hm(dt.datetime.combine(cal.date(), dt.time(), cal.TZ) + dt.timedelta(hours=h % 24))


def sehir(ad: str) -> str:
    """Europe/Berlin → Berlin, America/New_York → New York; Türkçede Londra, Atina. Etc/GMT-3 → UTC+3"""
    from .. import dil                         # dil ayarı okur; döngü olmasın
    m = re.match(r"Etc/GMT([+-])(\d+)$", ad)
    if m:
        return dil.Ham(f"UTC{'−' if m[1] == '+' else '+'}{m[2]}")          # bu adlarda işaret terstir
    x = ad.rpartition("/")[2].replace("_", " ")
    return dil.Ham(SEHIR.get(x, x) if dil.secili() == dil.KAYNAK else _INGILIZCE.get(x, x))


def yer() -> str:
    """Yazılan saatlerin yeri: "Berlin". Cümlede "Berlin saatiyle" diye geçer."""
    return sehir(cizelge()[0])


def istanbul() -> bool:
    """Yazılan saat İstanbul'unki mi"""
    return cizelge()[1] == SABIT


def gorunum() -> dict:
    """Arayüze giden: fmt.js bu çizelgeyle yazar. dilim: tarayıcının son gönderdiği; değiştiyse yenisini gönderir."""
    ad, g = cizelge()
    v = settings.load("saat.dilim") or {}
    return {"ad": ad, "yer": sehir(ad), "g": [list(x) for x in g], "dilim": v.get("ad") or "", "son": v["g"][-1][0] if v.get("g") else 0}

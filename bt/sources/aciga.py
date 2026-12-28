"""Kim düşeceğine oynuyor: açığa satışın resmî kayıtları.

Avrupa'da bir hissenin sermayesinin binde beşinden çoğunu açığa satan fonun adı yayımlanır. Fransa (AMF, Licence Ouverte 2.0), İsveç (FI: "may be freely processed and re-used",
kaynak ve gün yazılır), Norveç (Finanstilsynet'in açık veri servisi). İngiltere'nin kurumu sitesinin programla okunmasını yasakladığı için burada yoktur.
ABD'de ad açıklanmaz; toplam açık pozisyonu FINRA iki haftada bir yayımlar. FINRA'nın koşulu yalnız ticari olmayan kullanıma izin verir ve arşiv kurulmasını yasaklar:
kaynak kapalı gelir, açılırsa yalnız son dosya durur, her yenisi öncekinin üstüne yazılır.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from ..core import errors
from ..core.errors import FetchError
from ..core.http import HOSTS, NEUTRAL, Host, fetch

ADRES = {"FR": "https://www.data.gouv.fr/api/1/datasets/r/c2539d1c-8531-4937-9cba-3bd8e9786cc5", "SE": "https://www.fi.se/sv/vara-register/blankningsregistret/GetAktuellFile/", "NO": "https://ssr.finanstilsynet.no/api/v2/instruments"}
SITE = {"FR": "https://www.data.gouv.fr/fr/datasets/historique-des-positions-courtes-nettes-sur-actions-rendues-publiques-depuis-le-1er-novembre-2012/", "SE": "https://www.fi.se/en/our-registers/net-short-positions/", "NO": "https://ssr.finanstilsynet.no/",
        "GB": "https://www.fca.org.uk/markets/short-selling/notification-disclosure-net-short-positions", "US": "https://www.finra.org/finra-data/browse-catalog/equity-short-interest"}
_FINRA = "https://cdn.finra.org/equity/otcmarket/biweekly/shrt{}.csv"
ESKI = 2                                                # yıl: son bildirimi bundan eski pozisyon sayılmaz. Fon kapanmış ya da eşiğin altına indiğini bildirmemiştir (2019'dan kalma kayıtlar var)
ESIK = 0.5                                              # yayımlanan en küçük pozisyon, sermayenin yüzdesi
# Fransa'nın dosyası www.data.gouv.fr'den istenir, https://static.data.gouv.fr adresine yönlenir
for _h in ("www.data.gouv.fr", "static.data.gouv.fr", "www.fi.se", "ssr.finanstilsynet.no", "cdn.finra.org"):
    HOSTS[_h] = Host(1.5, 1, 60, NEUTRAL)

Kayit = Dict[str, Dict[str, Any]]                       # {ISIN: {ad, k: [[fon, %, gün]] bugünkü pozisyonlar, s: [[gün, toplam %]]}}


def _gun(s: str) -> int:
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", (s or "").strip())
    return int(m[1] + m[2] + m[3]) if m else 0


def _yuzde(s: str) -> float:
    try:
        return float(s.strip().replace("\xa0", "").replace(",", ".").lstrip("<> "))
    except ValueError:
        return 0.0


def fransa(b: bytes, bas: int = 0) -> Kayit:
    """AMF'nin dosyası: her satır bir fonun bir günkü pozisyonu, bitişi boş olanlar hâlâ yayımda. Fonun son satırı binde beşin altındaysa pozisyon eşiğin altına inmiştir."""
    xs = list(csv.reader(io.StringIO(b.decode("utf-8-sig", "replace")), delimiter=";"))
    if len(xs) < 1000 or len(xs[0]) < 8:
        raise FetchError(errors.CONTRACT, "AMF dosyasının biçimi değişmiş")
    g: Dict[Tuple[str, str], List[tuple]] = {}
    ad: Dict[str, Tuple[int, str]] = {}
    for x in xs[1:]:
        if len(x) < 8 or not _gun(x[5]):
            continue
        d = _gun(x[5])
        g.setdefault((x[4].strip(), " ".join(x[0].split())), []).append((d, _yuzde(x[3]), _gun(x[7])))
        ad[x[4].strip()] = max(ad.get(x[4].strip(), (0, "")), (d, " ".join(x[2].split())))
    out: Kayit = {}
    olay: Dict[str, List[Tuple[int, float]]] = {}
    for (i, kim), v in g.items():
        v.sort(key=lambda q: q[0])
        once = 0.0
        for d, p, _ in v:
            p = p if p >= ESIK else 0.0
            olay.setdefault(i, []).append((d, p - once))
            once = p
        d, p, son = v[-1]
        if once and son:
            olay[i].append((max(son, d), -once))
        elif once:
            out.setdefault(i, {"ad": "", "k": [], "s": []})["k"].append([kim, p, d])
    for i, v in olay.items():
        if max(d for d, _ in v) < bas and i not in out:
            continue
        t, s = 0.0, []
        for d, f in sorted(v):
            t += f
            if s and s[-1][0] == d:
                s[-1][1] = round(t, 2)
            else:
                s.append([d, round(t, 2)])
        k = max(0, next((j for j, q in enumerate(s) if q[0] >= bas), len(s)) - 1)
        out.setdefault(i, {"ad": "", "k": [], "s": []})["s"] = s[k:]
    for i, x in out.items():
        x["ad"] = ad[i][1]
        x["k"].sort(key=lambda q: -q[1])
    return out


def _ods(b: bytes) -> List[List[str]]:
    """ODS'nin ilk sayfası, satır satır metin"""
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        x = z.read("content.xml").decode("utf-8", "replace")
    out = []
    for r in re.findall(r"<table:table-row[^>]*>(.*?)</table:table-row>", x, re.S):
        out.append([html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<table:table-cell(?:[^>]*/>|[^>]*>(.*?)</table:table-cell>)", r, re.S)])
    return out


def isvec(b: bytes) -> Kayit:
    """FI'nin dosyası: yalnız bugünkü pozisyonlar"""
    out: Kayit = {}
    for x in _ods(b):
        if len(x) >= 5 and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", x[2]) and _gun(x[4]):
            out.setdefault(x[2], {"ad": x[1], "k": [], "s": []})["k"].append([" ".join(x[0].split()), _yuzde(x[3]), _gun(x[4])])
    if len(out) < 20:
        raise FetchError(errors.CONTRACT, "FI dosyasının biçimi değişmiş")
    for v in out.values():
        v["k"].sort(key=lambda q: -q[1])
        v["s"] = [[max(q[2] for q in v["k"]), round(sum(q[1] for q in v["k"]), 2)]]
    return out


def norvec(b: bytes, bas: int = 0) -> Kayit:
    """Finanstilsynet'in servisi: hisse başına, toplamın her değiştiği gün ve o günkü fonlar"""
    out: Kayit = {}
    for r in json.loads(b):
        ev = sorted(r.get("events") or (), key=lambda e: e["date"])
        if not ev:
            continue
        z = ev[-1]
        s = [[_gun(e["date"]), e.get("shortPercent") or 0.0] for e in ev]
        k = max(0, next((j for j, q in enumerate(s) if q[0] >= bas), len(s)) - 1)
        out[r["isin"]] = {"ad": r.get("issuerName") or "", "k": sorted(([" ".join(p["positionHolder"].split()), p["shortPercent"], _gun(p["date"])] for p in z.get("activePositions") or ()), key=lambda q: -q[1]), "s": s[k:]}
    if len(out) < 10:
        raise FetchError(errors.CONTRACT, "Norveç servisinin biçimi değişmiş")
    return out


def ayikla(v: Kayit, gun: int) -> Kayit:
    """Son bildirimi iki yıldan eski pozisyonları listeden çıkarır; günlük toplamdan da ikinci yılın dolduğu gün düşer"""
    ileri = lambda d: d + ESKI * 10000 - (d % 10000 == 229)
    for x in v.values():
        es = [q for q in x["k"] if ileri(q[2]) < gun]
        x["k"] = [q for q in x["k"] if ileri(q[2]) >= gun]
        for _, p, d in es:
            z, s = ileri(d), x["s"]
            o = [q for q in s if q[0] < z]
            y = [[g, round(max(0.0, t - p), 2)] for g, t in s if g >= z]
            x["s"] = o + ([[z, round(max(0.0, o[-1][1] - p), 2)]] if o and (not y or y[0][0] != z) else []) + y
    return v


def kayitlar(u: str, bas: int = 0) -> Kayit:
    """Bir ülkenin bütün açıklanmış pozisyonları. bas: günlük toplam serisi bu günden başlar"""
    if u == "FR":
        return fransa(fetch("amf", ADRES[u], expect="csv", timeout=120).body, bas)
    return isvec(fetch("fi", ADRES[u], expect="zip", timeout=120).body) if u == "SE" else norvec(fetch("ssr", ADRES[u], expect="json", timeout=120).body, bas)


def _is_gunu(d: dt.date) -> dt.date:
    while d.weekday() > 4:
        d -= dt.timedelta(days=1)
    return d


def finra_gunu(t: dt.date) -> dt.date:
    """Yayımlanmış son dosyanın günü. Ayın 15'i ve son günü itibarıyla sayılır, sekiz iş günü sonra yayımlanır; bir gün pay bırakılır: olmayan dosya sorulmaz."""
    adaylar = []
    for i in range(3):
        y, m = t.year, t.month - i
        y, m = (y, m) if m > 0 else (y - 1, m + 12)
        adaylar += [_is_gunu(dt.date(y, m, 15)), _is_gunu(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))]
    return max(d for d in adaylar if d + dt.timedelta(days=14) <= t)


def finra(t: Optional[dt.date] = None) -> Dict[str, Any]:
    """{gun, v: {kod: [açık pozisyon, önceki, günlük ortalama hacim, kapatma günü]}}"""
    d = finra_gunu(t or dt.date.today())
    s = fetch("finra", _FINRA.format(d.strftime("%Y%m%d")), expect="csv", timeout=90).body.decode("utf-8", "replace")
    v = {}
    for r in csv.DictReader(io.StringIO(s), delimiter="|"):
        try:
            v[r["symbolCode"].strip().upper().replace("/", ".")] = [int(r["currentShortPositionQuantity"] or 0), int(r["previousShortPositionQuantity"] or 0), int(r["averageDailyVolumeQuantity"] or 0), float(r["daysToCoverQuantity"] or 0)]
        except (KeyError, ValueError):
            continue
    if len(v) < 5000:
        raise FetchError(errors.CONTRACT, "FINRA dosyasının biçimi değişmiş")
    return {"gun": int(d.strftime("%Y%m%d")), "v": v}

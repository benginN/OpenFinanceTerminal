"""Merkez bankalarının ve hazinelerin kendi yayınları: gecelik faizler, faiz eğrileri, beklenti anketleri. Faiz yolu (bt/model/faizyol.py) bunlardan kurulur.

New York Fed ve ABD Hazinesi verisi serbesttir; Avrupa Merkez Bankası ve İngiltere Merkez Bankası kaynak gösterilmesini ister, hesaplananın hesaplandığı
ekranda yazılır. Her okuyucu iki parçadır: ağdan alan (faizler, anket …) ve yanıtı çözen (_…); testler yalnız çözeni kullanır.
İngiltere Merkez Bankası'nın veri tabanı adresi (boeapps/database) otomatik istemcilere kapalıdır (robots.txt), kullanılmaz; yayımladığı eğri dosyası açıktır.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from ..core import errors, sheet, tr
from ..core.errors import FetchError
from ..core.http import fetch

NYFED = "https://markets.newyorkfed.org/api/rates/"
NYFED_WEB = "https://www.newyorkfed.org"
NYFED_ANKET = NYFED_WEB + "/markets/market-intelligence/survey-of-market-expectations"
ECB_VERI = "https://data-api.ecb.europa.eu/service/data/"
ECB_WEB = "https://www.ecb.europa.eu"
ECB_ANKET = ECB_WEB + "/stats/ecb_surveys/sma/html/index_include.en.html"
BOE_EGRI = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip"
BOE_ARSIV = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/oismonthedata.zip"
HAZINE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
BOE_FAIZ = "https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate"
BOE_ANKET = "https://www.bankofengland.co.uk/markets/market-intelligence/survey-results/"
AYLAR_EN = "january|february|march|april|may|june|july|august|september|october|november|december".split("|")
AY_EN = {m: i + 1 for i, m in enumerate(x[:3] for x in AYLAR_EN)}
VADE = {"1 Mo": 1, "1.5 Month": 1.5, "2 Mo": 2, "3 Mo": 3, "4 Mo": 4, "6 Mo": 6, "1 Yr": 12, "2 Yr": 24, "3 Yr": 36}          # Hazine eğrisinin kısa ucu, ay


# --- New York Fed --------------------------------------------------------------------------------------------------------
def nyfed_faiz(bas: int, bit: int) -> List[dict]:
    """Fed'in efektif faizi, gün gün: [{d, v, alt, ust (hedef aralığı)}], eskiden yeniye."""
    return _nyfed(fetch("nyfed", NYFED + "unsecured/effr/search.json", params={"startDate": tr.iso(bas), "endDate": tr.iso(bit)}, expect="json", timeout=30).json())


def _nyfed(v: dict) -> List[dict]:
    out = [{"d": tr.ymd(x["effectiveDate"]), "v": float(x["percentRate"]), "alt": x.get("targetRateFrom"), "ust": x.get("targetRateTo")} for x in v.get("refRates") or [] if x.get("type") == "EFFR" and x.get("percentRate") is not None]
    if not out:
        raise FetchError(errors.CONTRACT, "EFFR yanıtı boş")
    return sorted(out, key=lambda x: x["d"])


def nyfed_son() -> Dict[str, dict]:
    """ABD'nin son gecelik faizleri: {"EFFR"|"SOFR"|"OBFR"|"TGCR"|"BGCR": {d, v, hacim (mr $)}}"""
    v = fetch("nyfed", NYFED + "all/latest.json", expect="json", timeout=20).json()
    return {x["type"]: {"d": tr.ymd(x["effectiveDate"]), "v": float(x["percentRate"]), "hacim": x.get("volumeInBillions")} for x in v.get("refRates") or [] if x.get("percentRate") is not None}


def nyfed_anketler() -> List[Tuple[int, str]]:
    """Piyasa beklentileri anketinin veri dosyaları: [(anketin ayı, adres)], yeniden eskiye. Yılda sekiz kez, toplantıdan üç hafta sonra yayımlanır."""
    return _nyfed_liste(fetch("nyfed", NYFED_ANKET, expect="html", timeout=30).text())


def _nyfed_liste(t: str) -> List[Tuple[int, str]]:
    out = {}
    for m in re.finditer(r"/medialibrary/media/markets/survey/(20\d\d)/([a-z]{3})[a-z-]*-\1-data\.xlsx", t):
        if m.group(2) in AY_EN:
            out[int(m.group(1)) * 100 + AY_EN[m.group(2)]] = NYFED_WEB + m.group(0)
    return sorted(out.items(), reverse=True)


def nyfed_anket(url: str) -> dict:
    """Bir anketin faiz soruları: {"d": son yanıt günü, "n": yanıt sayısı, "yol": [[gün, %25, orta, %75]], "dag": {gün: [[alt, üst, olasılık %]]}}"""
    return _nyfed_anket(fetch("nyfed", url, expect="zip", timeout=60).body)


def _sekizde(x: float) -> float:
    """0,0388 → 3,875: dosyada kesir dört basamağa yuvarlanmıştır, faiz ise sekizde bir puanın katıdır (aralığın ortası)."""
    return round(float(x) * 800) / 8


def _nyfed_anket(b: bytes) -> dict:
    kitap = sheet.xlsx(b)
    if not kitap or not any(kitap.values()):
        raise FetchError(errors.CONTRACT, "anket dosyası boş")
    rows = next(r for r in kitap.values() if r)
    ad = [str(x or "").strip() for x in rows[0]]
    if "question_tag" not in ad or "aggregation_value" not in ad:
        raise FetchError(errors.CONTRACT, "anket dosyasının sütunları değişmiş")
    panel = {str(r[ad.index("panel_type")]) for r in rows[1:]}
    kim = next((x for x in panel if x.lower() == "combined"), None) or next((x for x in panel if x.lower() == "dealer"), "")          # 2023'te iki grup ayrı yazılırdı; birleşik satır yoksa piyasa yapıcılar
    yol: Dict[int, Dict[str, float]] = {}
    dag: Dict[int, Dict[Tuple[Optional[float], Optional[float]], float]] = {}
    d, n = 0, 0
    for r in rows[1:]:
        x = dict(zip(ad, r))
        if x.get("panel_type") != kim or x.get("aggregation_value") is None:
            continue
        d = d or _gun(x.get("survey_due_date"))
        t, h, a = str(x.get("question_tag") or ""), _gun(x.get("horizon_date")), str(x.get("aggregation") or "")
        if not h:
            continue
        if t == "fftr_pathofmodes":
            yol.setdefault(h, {})[a] = float(x["aggregation_value"])
            n = max(n, int(float(x["aggregation_value"]))) if a == "count" else n
        elif t.startswith("fftr_probdist") and a == "avg":
            lo, hi = x.get("bucket_low"), x.get("bucket_high")
            dag.setdefault(h, {})[(_ceyrek(lo, -1), _ceyrek(hi, 0))] = round(float(x["aggregation_value"]) * 100, 1)
    out = [[h, *(_sekizde(q[k]) for k in ("pctl25", "pctl50", "pctl75"))] for h, q in sorted(yol.items()) if {"pctl25", "pctl50", "pctl75"} <= set(q)]
    if not d or not out:
        raise FetchError(errors.CONTRACT, "ankette faiz yolu yok")
    return {"d": d, "n": n, "yol": out, "dag": {str(h): sorted(([a, b, p] for (a, b), p in q.items()), key=lambda z: z[0] if z[0] is not None else -1) for h, q in sorted(dag.items())}}


def _ceyrek(x: Any, asagi: int) -> Optional[float]:
    """Kutunun sınırı, puan: 0,0401 → 4,00 (alt), 0,0425 → 4,25 (üst)"""
    if x in (None, ""):
        return None
    return round(float(x) * 400 + (asagi * .04 if asagi else 0)) / 4


def _gun(x: Any) -> int:
    """Hücredeki gün: Excel sayısı, tarih ya da '2026-10-28'"""
    if isinstance(x, (int, float)) and x > 20000:
        return sheet.serial(x) or 0
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", str(x or ""))
    return int("".join(m.groups())) if m else 0


# --- ABD Hazinesi --------------------------------------------------------------------------------------------------------
def hazine(yil: int) -> List[dict]:
    """ABD Hazinesi'nin günlük getiri eğrisi, üç yıla kadar: [{"d": gün, "v": {ay: getiri}}], eskiden yeniye."""
    return _hazine(fetch("hazine", HAZINE.format(y=yil), params={"type": "daily_treasury_yield_curve", "field_tdr_date_value": str(yil), "page": "", "_format": "csv"}, expect="csv", timeout=30).text())


def _hazine(t: str) -> List[dict]:
    rows = list(csv.reader(io.StringIO(t.lstrip("﻿"))))
    if not rows or rows[0][0] != "Date" or "3 Mo" not in rows[0]:
        raise FetchError(errors.CONTRACT, "Hazine eğrisinin sütunları değişmiş")
    out = []
    for r in rows[1:]:
        m = re.match(r"(\d\d)/(\d\d)/(\d{4})$", r[0]) if r else None
        if m:
            v = {VADE[k]: float(x) for k, x in zip(rows[0], r) if k in VADE and re.match(r"-?\d+(\.\d+)?$", x)}
            if v:
                out.append({"d": int(m.group(3) + m.group(1) + m.group(2)), "v": v})
    return sorted(out, key=lambda x: x["d"])


# --- Avrupa Merkez Bankası -----------------------------------------------------------------------------------------------
def ecb(anahtar: str, bas: int = 0, son_n: int = 0) -> Dict[str, List[Tuple[int, float]]]:
    """Veri kapısından seriler: {serinin son parçası ("SR_1Y"): [(gün, değer)]}"""
    q = {"format": "csvdata", "detail": "dataonly", **({"startPeriod": tr.iso(bas)} if bas else {}), **({"lastNObservations": str(son_n)} if son_n else {})}
    return _ecb(fetch("ecb.veri", ECB_VERI + anahtar, params=q, expect="csv", timeout=40).text())


def _ecb(t: str) -> Dict[str, List[Tuple[int, float]]]:
    out: Dict[str, List[Tuple[int, float]]] = {}
    for x in csv.DictReader(io.StringIO(t)):
        v = tr.num_us(x.get("OBS_VALUE"))
        if v is not None and re.match(r"\d{4}-\d\d-\d\d$", x.get("TIME_PERIOD") or ""):
            out.setdefault(x["KEY"].rsplit(".", 1)[-1], []).append((tr.ymd(x["TIME_PERIOD"]), v))
    if not out:
        raise FetchError(errors.CONTRACT, "ECB yanıtı boş")
    return {k: sorted(v) for k, v in out.items()}


def ecb_egri(bas: int) -> List[dict]:
    """Avro bölgesinin en yüksek notlu (AAA) devlet tahvillerinden günlük eğri: [{"d": gün, "p": [β0, β1, β2, β3, τ1, τ2]}] (Svensson, sürekli bileşik)."""
    s = ecb("YC/B.U2.EUR.4F.G_N_A.SV_C_YM.BETA0+BETA1+BETA2+BETA3+TAU1+TAU2", bas)
    k = ("BETA0", "BETA1", "BETA2", "BETA3", "TAU1", "TAU2")
    q = [dict(s.get(x) or []) for x in k]
    return [{"d": d, "p": [y[d] for y in q]} for d in sorted(q[0]) if all(d in y for y in q)]


def ecb_estr(n: int = 5) -> List[Tuple[int, float]]:
    """Avronun gecelik piyasa faizi (€STR), son n gün."""
    return next(iter(ecb("EST/B.EU000A2X2A25.WT", son_n=n).values()))


def ecb_anketler() -> List[Tuple[int, str]]:
    """Para analistleri anketinin veri dosyaları: [(yanıtların son günü, adres)], yeniden eskiye. Toplantının ertesi günü yayımlanır; dosyalar Haziran 2021'den başlar."""
    return _ecb_liste(fetch("ecb.veri", ECB_ANKET, expect="html", timeout=30).text())


def _ecb_liste(t: str) -> List[Tuple[int, str]]:
    """Sonuç dosyasının adında yayın günü, soru formununkinde gönderildiği gün yazar; anket üç gün sürer ve toplantıdan iki hafta önce biter."""
    soru = sorted({20000000 + int(x) for x in re.findall(r"/ecb\.sma(\d\d(?:0\d|1[0-2])[0-3]\d)_\w+(?:\.en)?\.pdf", t)})
    out = {}
    for m in re.finditer(r"/stats/ecb_surveys/sma/shared/pdf/ecb\.smar(\d{6})_\w+(?:\.en)?\.csv", t):
        y = 20000000 + int(m.group(1))
        q = max((s for s in soru if s < y), default=0)
        g = tr.to_date(q) + dt.timedelta(days=2) if q and (tr.to_date(y) - tr.to_date(q)).days < 45 else tr.to_date(y) - dt.timedelta(days=16)
        out[y] = (tr.ymd(g), ECB_WEB + m.group(0))
    return [out[y] for y in sorted(out, reverse=True)]


def ecb_anket(url: str) -> dict:
    """Bir anketin mevduat faizi soruları: {"ay": anketin ayı, "n", "yol": [[ay sonu, %25, orta, %75]], "dag": {ay sonu: [[değişim bp, olasılık %]]}}.
    Toplantı sorularında gün, toplantının yapıldığı ayın sonudur."""
    return _ecb_anket(fetch("ecb.veri", url, expect="csv", timeout=40).text())


def _ecb_anket(t: str) -> dict:
    ay = 0
    top: Dict[int, Dict[str, float]] = {}          # toplantı ayı sonu → yanıtlar; ceyr: çeyrek sonu
    ceyr: Dict[int, Dict[str, float]] = {}
    dag: Dict[int, Dict[int, float]] = {}
    for x in csv.DictReader(io.StringIO(t.lstrip("﻿"))):
        k = (x.get("series_key") or "").split(".")
        v = tr.num_us(x.get("value"))
        if len(k) < 5 or v is None:
            continue
        m = re.match(r"([A-Z]{3})(\d\d)$", k[1])
        ay = ay or (200000 + int(m.group(2)) * 100 + AY_EN[m.group(1).lower()] if m and m.group(1).lower() in AY_EN else 0)
        if x.get("item") == "DFR" and k[2] in ("MEDIAN", "P25", "P75") and k[3] in ("GC", "Q"):
            g = _gmy(x.get("time_stamp"))
            if g:
                (top if k[3] == "GC" else ceyr).setdefault(g, {}).setdefault(k[2], v)
        elif (x.get("item") or "").startswith("DFR_SIZE_DIST_") and k[2] == "MEAN" and re.match(r"-?\d+$", x.get("category") or ""):
            g = _gmy(x.get("date_descr")) or _gmy(x.get("date_str")) or _gmy(x.get("time_stamp"))
            if g:
                dag.setdefault(g, {})[int(x["category"])] = v
    out = [[g, q["P25"], q["MEDIAN"], q["P75"]] for g, q in sorted({**ceyr, **top}.items()) if len(q) == 3]          # aynı ay iki kez sorulursa toplantı esastır
    if not ay or not out:
        raise FetchError(errors.CONTRACT, "ECB anketinde mevduat faizi yok")
    return {"ay": ay, "yol": out, "dag": {str(g): sorted([b, p] for b, p in q.items()) for g, q in sorted(dag.items())}}


def _gmy(x: Optional[str]) -> int:
    """'2025-12-31 00:00:00', '31/12/2026 00:00', '28-Feb-27' ya da '28-Feb-2027' → 20270228. Dosyalar yıldan yıla ayrı yazıyor."""
    x = (x or "").strip()
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", x)
    if m:
        return int("".join(m.groups()))
    m = re.match(r"(\d\d)/(\d\d)/(\d{4})", x)
    if m:
        return int(m.group(3) + m.group(2) + m.group(1))
    m = re.match(r"(\d{1,2})-([A-Za-z]{3})-(?:20)?(\d\d)$", x)
    return (20000000 + int(m.group(3)) * 10000 + AY_EN[m.group(2).lower()] * 100 + int(m.group(1))) if m and m.group(2).lower() in AY_EN else 0


# --- İngiltere Merkez Bankası --------------------------------------------------------------------------------------------
def boe_egri() -> List[dict]:
    """Sterlinin gecelik faiz takaslarından (SONIA OIS) çıkan günlük eğri, içinde bulunulan ay: [{"d": gün, "s": [1…60 ay sonrasına kadar ortalama faiz]}]"""
    return _boe(fetch("boe", BOE_EGRI, expect="zip", timeout=60).body, "daily")


def boe_arsiv() -> List[dict]:
    """Aynı eğrinin 2016'dan beri ay sonları."""
    return _boe(fetch("boe", BOE_ARSIV, expect="zip", timeout=90).body, "")


def _boe(b: bytes, ad: str) -> List[dict]:
    out: Dict[int, List[float]] = {}
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        fs = [n for n in z.namelist() if re.search(r"ois", n, re.I) and ad in n.lower() and n.lower().endswith(".xlsx")]
        if not fs or sum(z.getinfo(n).file_size for n in fs) > 80_000_000:
            raise FetchError(errors.CONTRACT, "faiz eğrisi dosyası beklenen biçimde değil")
        for n in fs:
            for s, rows in sheet.xlsx(z.read(n)).items():
                if re.search(r"spot.*short", s, re.I):
                    out.update(_boe_sayfa(rows))
    if not out:
        raise FetchError(errors.CONTRACT, "faiz eğrisi dosyasında kısa vade sayfası yok")
    return [{"d": d, "s": v} for d, v in sorted(out.items())]


def _boe_sayfa(rows: List[list]) -> Dict[int, List[float]]:
    """Satır: Excel günü, 1…60 aya kadar olan ortalama faiz. Eksik vadeli gün alınmaz."""
    ay = next((r for r in rows[:8] if r and str(r[0] or "").strip().lower().startswith("months")), None)
    if ay is None:
        raise FetchError(errors.CONTRACT, "faiz eğrisinde vade satırı yok")
    sut = {round(x): i for i, x in enumerate(ay) if i and isinstance(x, (int, float)) and abs(x - round(x)) < .01}          # hücrede 1,00000004 yazar
    out = {}
    for r in rows:
        if r and isinstance(r[0], (int, float)) and r[0] > 30000:
            v = [r[sut[m]] if m in sut and sut[m] < len(r) else None for m in range(1, 61)]
            if all(isinstance(x, (int, float)) for x in v[:24]):
                out[sheet.serial(r[0])] = [round(float(x), 4) if isinstance(x, (int, float)) else None for x in v]
    return out          # type: ignore[return-value]


def boe_faiz() -> dict:
    """Bankanın bugünkü faizi, kendi sayfasından: {"v": %}. Resmî seri ay sonlarıyla ve gecikmeli gelir; karar günü burada hemen yazar."""
    return _boe_faiz(fetch("boe", BOE_FAIZ, expect="html", timeout=40).text())


def _boe_faiz(t: str) -> dict:
    m = re.search(r"Current Bank Rate\s+(\d{1,2}(?:\.\d+)?)\s*%", _sade(t))
    if not m:
        raise FetchError(errors.CONTRACT, "sayfada Bank Rate yok")
    return {"v": float(m.group(1))}


def boe_anket(url: str) -> dict:
    """Piyasa katılımcıları anketi: {"d": yanıtların son günü, "yol": [[toplantı ya da dönem sonu günü, %25, orta, %75]], "dag": {toplantı günü: [[faiz, %]]}}"""
    return _boe_anket(fetch("boe", url, expect="html", timeout=40).text())


def boe_anket_adresi(gun: int) -> str:
    """O günkü toplantının anketinin sayfası; kararın ertesi günü yayımlanır."""
    return f"{BOE_ANKET}{gun // 10000}/market-participants-survey-results-{AYLAR_EN[gun // 100 % 100 - 1]}-{gun // 10000}"


def _boe_anket(t: str) -> dict:
    t = re.sub(r"(?s)<(script|style|svg)\b.*?</\1>", " ", t)
    yol: List[list] = []
    dag: Dict[str, List[list]] = {}
    son = 0
    for m in re.finditer(r"(?s)<table\b.*?</table>", t):
        on, son = duz(t[son:m.start()])[-400:], m.end()
        R = [[duz(c) for c in re.findall(r"(?s)<t[hd]\b.*?</t[hd]>", r)] for r in re.findall(r"(?s)<tr\b.*?</tr>", m.group(0))]
        if not yol and any(re.search(r"\d{4} MPC", r[0]) for r in R if r):
            yol = [[g, *(float(x) for x in r[1:4])] for r in R if len(r) >= 4 and _sayi(r[1]) and _sayi(r[2]) and _sayi(r[3]) for g in [_ing_gun(r[0])] if g]
        q = re.search(r"levels after the (\d{1,2} [A-Z][a-z]+ \d{4}) meeting", on)
        if q:
            x = [(re.match(r"([<>]?)(\d+\.\d+)%$", r[0]), r[1]) for r in R if len(r) >= 2]
            dag[str(_ing_gun(q.group(1)))] = [[float(a.group(2)) + {"<": -0.25, ">": 0.25, "": 0.0}[a.group(1)], float(p)] for a, p in x if a and _sayi(p)]          # "<%3,75": bir adım altı sayılır
    s = re.search(r"open from (.{3,60}?) with responses", _sade(t))
    g = re.findall(r"\d{1,2} [A-Z][a-z]+ \d{4}", s.group(1).replace("–", " ")) if s else []
    if len(yol) < 4:
        raise FetchError(errors.CONTRACT, "ankette faiz yolu yok")
    return {"d": _ing_gun(g[-1]) if g else 0, "yol": yol, "dag": dag}


def _sayi(x: str) -> bool:
    return bool(re.match(r"-?\d+(\.\d+)?$", x))


def _ing_gun(x: str) -> int:
    """'4 February 2027 MPC' → 20270204; 'End-2027 Q4' ve 'One year ahead (November 2027 MPC)' → o ayın son günü"""
    m = re.search(r"(?:(\d{1,2}) )?([A-Z][a-z]{2})[a-z]* (\d{4})", x)
    if m and m.group(2).lower() in AY_EN:
        a = int(m.group(3)) * 100 + AY_EN[m.group(2).lower()]
        return a * 100 + int(m.group(1)) if m.group(1) else _ay_sonu(a)
    m = re.match(r"End-(\d{4}) Q([1-4])", x)
    return _ay_sonu(int(m.group(1)) * 100 + int(m.group(2)) * 3) if m else 0


def _ay_sonu(a: int) -> int:
    return tr.ymd(dt.date(a // 100 + a % 100 // 12, a % 100 % 12 + 1, 1) - dt.timedelta(days=1))


def _sade(t: str) -> str:
    return duz(re.sub(r"(?s)<(script|style|svg)\b.*?</\1>", " ", t))


def duz(t: str) -> str:
    """HTML hücresinin düz metni"""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()

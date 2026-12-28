"""İş Yatırım'ın herkese açık araştırma sayfalarının veri uçları.

Belgelenmiş bir hizmet değildir, haber vermeden değişebilir. Bu yüzden her yanıtın biçimi
denetlenir ve buradan gelen hiçbir şey tek kaynak kabul edilmez.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Dict, List, Optional, Tuple

from ..core import cal, errors, htmlx, tr
from ..core.errors import FetchError
from ..core.http import HOSTS, Host, fetch

BASE = "https://www.isyatirim.com.tr/_layouts/15/Isyatirim.Website/"
CARD = "https://www.isyatirim.com.tr/tr-tr/analiz/hisse/Sayfalar/sirket-karti.aspx"
# Denenecek mali tablo grupları. Sanayide XI_29, kiralama ve faktoringde XI_29K dolu; banka ve sigortada UFRS konsolide olmayan, UFRS_K konsolide.
FIN_GROUPS = ("XI_29", "UFRS_K", "UFRS", "XI_29K")
HOSTS["www.isyatirim.com.tr"] = Host(0.3, 4, 30)


def _ms_day(ms) -> Optional[int]:
    if ms is None or ms < -10 ** 12:
        return None
    return tr.ymd(tr.utc(ms / 1000).astimezone(cal.TZ))


def chart(code: str, period: int, start: dt.datetime, end: dt.datetime) -> List[Tuple[int, float]]:
    """Endeks ya da payın kapanış serisi. period: 1, 5, 60 dakika ya da 1440 (gün). Dönen: [(unix sn, değer)]"""
    r = fetch("isy.chart", BASE + "Common/ChartData.aspx/IndexHistoricalAll",
              params={"endeks": code, "period": period, "from": start.strftime("%Y%m%d%H%M%S"), "to": end.strftime("%Y%m%d%H%M%S")}, expect="json")
    d = r.json().get("data")
    if d is None:
        raise FetchError(errors.CONTRACT, "Grafik yanıtında data yok")
    out, last = [], 0
    for p in d:
        if p and len(p) > 1 and p[1] and p[0] > last:
            out.append((int(p[0] // 1000), float(p[1])))
            last = p[0]
    return out


BATCH = 20        # kaynak bir çağrıda en çok bu kadar sembol kabul ediyor


def _quote(x: dict) -> dict:
    ts = None
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", x.get("updateDate") or "")
    if m:
        ts = dt.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=cal.TZ).timestamp()
    g = lambda k: (float(x[k]) if isinstance(x.get(k), (int, float)) and x[k] else None)
    return {"code": x["symbol"], "px": g("last"), "prev": g("dayClose"), "o": g("open"), "h": g("high"), "l": g("low"), "bid": g("bid"), "ask": g("ask"),
            "vol": g("quantity"), "val": g("volume"), "ts": ts, "limit_up": g("limitUp"), "limit_down": g("limitDown"), "tick": g("priceStep"),
            "capital": g("capital"), "free_shares": g("circulationShare"), "equity": g("equity"), "net_income": g("netProceeds"),
            "y_high": g("yearHigh"), "y_low": g("yearLow"), "week_close": g("weekClose"), "month_close": g("monthClose"), "year_close": g("yearClose"),
            "auction_px": g("eqPrice"), "auction_qty": g("eqQuantity"), "status": x.get("stockStatus")}


def quotes(codes: List[str]) -> List[dict]:
    """Gecikmeli kotasyon (yaklaşık 15 dk): pay, endeks, USDTRY gibi kurlar ve VİOP sözleşmeleri."""
    if len(codes) > BATCH:
        raise ValueError("Bir çağrıda en çok 20 sembol")
    r = fetch("isy.quote", BASE + "Common/Data.aspx/OneEndeks?endeks=" + ",".join(codes), expect="json", retries=1, timeout=15)
    v = r.json()
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, f"Kotasyon yanıtı liste değil: {str(v)[:80]}")
    want = set(codes)
    return [_quote(x) for x in v if isinstance(x, dict) and x.get("symbol") in want and x.get("last")]


def history(code: str, start: int, end: int) -> List[dict]:
    """Ham ve düzeltilmiş kapanış, sermaye, piyasa değeri, dolar kuru."""
    f = lambda d: f"{d % 100:02d}-{d // 100 % 100:02d}-{d // 10000}"
    r = fetch("isy.chart", BASE + "Common/Data.aspx/HisseTekil", params={"hisse": code, "startdate": f(start), "enddate": f(end)}, expect="json", timeout=45)
    out = []
    for x in r.json().get("value") or []:
        d = tr.ymd(x.get("HGDG_TARIH"))
        if d and x.get("HG_KAPANIS"):
            out.append({"d": d, "c": x["HG_KAPANIS"], "adj": x.get("HGDG_KAPANIS"), "h": x.get("HG_MAX"), "l": x.get("HG_MIN"), "vwap": x.get("HG_AOF"),
                        "val": x.get("HG_HACIM"), "capital": x.get("SERMAYE"), "mcap": x.get("PD"), "free_mcap": x.get("HAO_PD"), "usd": x.get("DD_DEGER")})
    return out


def financials(code: str, group: str, periods: List[Tuple[int, int]]) -> Tuple[Dict[int, Dict[str, float]], List[tuple]]:
    """En çok 4 dönemlik mali tablo. Dönen: {202609: {kalem: değer}}, [(kalem, türkçe, ingilizce)]"""
    p = {"companyCode": code, "exchange": "TRY", "financialGroup": group}
    for i in range(4):
        y, m = periods[min(i, len(periods) - 1)]
        p[f"year{i + 1}"], p[f"period{i + 1}"] = y, m
    r = fetch("isy.fin", BASE + "Common/Data.aspx/MaliTablo", params=p, expect="json", timeout=45, retries=1)
    v = r.json().get("value")
    if v is None:
        raise FetchError(errors.CONTRACT, "Mali tablo yanıtı tanınmadı")
    out: Dict[int, Dict[str, float]] = {}
    items = []
    for x in v:
        k = (x.get("itemCode") or "").strip()
        if not k:
            continue
        items.append((k, (x.get("itemDescTr") or "").strip(), (x.get("itemDescEng") or "").strip()))
        for i, (y, m) in enumerate(periods[:4]):
            n = tr.num_us(x.get(f"value{i + 1}"))
            if n is not None:
                out.setdefault(y * 100 + m, {})[k] = n
    # Kaynak yayımlanmamış dönemi boş ya da birkaç sıfırla döndürüyor.
    return {k: q for k, q in out.items() if sum(1 for z in q.values() if z) >= 8}, items


CA_TYPES = {"01": "BEDELLI", "02": "BEDELSIZ", "03": "BEDELLI+BEDELSIZ", "04": "TEMETTU", "05": "BEDELSIZ+TEMETTU", "07": "TAHSISLI",
            "08": "BEDELLI+BEDELSIZ+TEMETTU", "09": "BEDELSIZ", "78": "AZALTIM", "79": "IPTAL", "90": "BIRLESME", "91": "BIRLESME", "98": "IKINCIL ARZ", "99": "HALKA ARZ"}


def corporate_actions(year: int, code: str = "") -> List[dict]:
    """Bir yılın bütün sermaye işlemleri ve temettüleri (tek çağrıda bütün şirketler)."""
    r = fetch("isy.ca", BASE + "StockInfo/CompanyInfoAjax.aspx/GetSermayeArttirimlari",
              body={"hisseKodu": code, "hisseTanimKodu": "", "yil": year, "zaman": "HEPSI", "endeksKodu": "09", "sektorKodu": ""}, expect="json", timeout=60)
    d = r.json().get("d")
    try:
        rows = json.loads(d) if isinstance(d, str) else d
    except ValueError as e:
        raise FetchError(errors.CONTRACT, f"Sermaye işlemleri okunamadı: {e}")
    if rows is None:
        raise FetchError(errors.CONTRACT, "Sermaye işlemleri yanıtı boş")
    out = []
    for x in rows:
        day = _ms_day(x.get("SHHE_TARIH"))
        if not day or not x.get("HISSE_KODU"):
            continue
        g = lambda k: float(x.get(k) or 0)
        nom = g("SHHE_BDLI_NOM_TUTAR")
        out.append({"code": x["HISSE_KODU"], "d": day, "typ": CA_TYPES.get(x.get("SHHE_TIP_KODU"), x.get("SHHE_TIP_KODU")), "t": x.get("SHHE_TIP_KODU"),
                    "paid": g("SHHE_BDLI_ORAN") / 100, "bonus": (g("SHHE_BDSZ_IK_ORAN") + g("SHHE_BDSZ_TM_ORAN") + g("SHHE_BDSZ_BU_ORAN")) / 100,
                    "cash": g("SHHE_NAKIT_TM_ORAN") / 100, "cash_net": g("SHHE_NAKIT_TM_ORAN_NET") / 100, "cash_total": g("SHHE_NAKIT_TM_TUTAR"),
                    "price": g("SHHE_BDLI_TUTAR") / nom if nom and g("SHHE_BDLI_TUTAR") else None, "restricted": g("SHHE_RHK_ORAN") / 100,
                    "cap0": g("HSP_BOLUNME_ONCESI_SERMAYE") or None, "cap1": g("HSP_BOLUNME_SONRASI_SERMAYE") or None,
                    "factor": g("SHHE_FIYAT_AYAR_OR") or None, "descr": x.get("SHT_TANIMI") or "", "note": x.get("SHHE_ACIKLAMA") or "",
                    "name": x.get("HisseTanim") or "", "sector": x.get("SEKTOR_KODU") or "", "rec": x.get("ONERI") or "",
                    "target": g("HEDEF_FIYAT") or None, "target_d": _ms_day(x.get("TARIH")), "upside": g("GETIRI_POT") or None})
    return out


def foreign(d0: int, d1: int) -> List[dict]:
    """Yabancı payı: iki tarihte bütün hisseler."""
    f = lambda d: f"{d % 100:02d}-{d // 100 % 100:02d}-{d // 10000}"
    r = fetch("isy.yab", BASE + "StockInfo/CompanyInfoAjax.aspx/GetYabanciOranlarXHR",
              body={"baslangicTarih": f(d0), "bitisTarihi": f(d1), "sektor": None, "endeks": "09", "hisse": None}, expect="json", timeout=45)
    v = r.json().get("d")
    v = json.loads(v) if isinstance(v, str) else v
    if not isinstance(v, list):
        raise FetchError(errors.CONTRACT, "Yabancı oranı yanıtı tanınmadı")
    return [{"code": x["HISSE_KODU"], "a": x.get("YAB_ORAN_START"), "b": x.get("YAB_ORAN_END"), "name": (x.get("HISSE_TANIM") or "").strip()} for x in v if x.get("HISSE_KODU")]


# --- şirket kartı -------------------------------------------------------------------
def _n(s) -> Optional[float]:
    return tr.num_tr(re.sub(r"[^\d.,\-]", "", str(s or "")))


CARD_V = 4                      # kartın alanları değişince artar; eski biçimdeki kayıt yeniden istenir
# Kartın sütunları şirket türüne göre değişir (sanayi, banka, sigorta, GYO); bu yüzden sıraya değil başlığa bakılır.
CARD_COLS = {"Satışlar": "sales", "Kazanılmış Primler": "prem", "Net Faiz Geliri": "nii", "FAVÖK": "ebitda", "Net Kar": "net", "Özsermaye": "equity", "Öz Sermaye": "equity", "Mevduat": "deposits",
             "ROE (%)": "roe", "ROA (%)": "roa", "F/K": "pe", "FD/FAVÖK": "ev_ebitda", "FD/Satışlar": "ev_sales", "PD/DD": "pb"}


def _revisions(found, est: List[dict]) -> List[dict]:
    """İçinde bulunulan yılın tahmini 1 hafta, 1 ay, 3 ay öncesine göre ne kadar değişti (mn TL).
    Hücrede değerler adsız gelir; ad, tahmin tablosundaki aynı sayıdan bulunur. Banka ve sigortada fark listesi eksik geldiği için
    hangi farkın hangi kaleme ait olduğu bilinemez; o zaman yalnız ilk sıradaki net kâr kullanılır."""
    t, i = found
    cur = min((e for e in est if not e["actual"]), key=lambda e: e["year"], default=None)
    if not t or not cur or len(t["rows"]) <= i + 1 or len(t["rows"][i + 1]) < 7:
        return []
    w = t["rows"][i + 1]
    vs, ds, chg = [_n(x) for x in w[2].split()], w[3].split(), [[_n(y) for y in x.split()] for x in w[4:7]]
    out: List[dict] = []
    for j, v in enumerate(vs):
        k = next((k for k in ("net", "sales", "ebitda", "nii", "prem", "equity") if v and cur.get(k) and abs(cur[k] / v - 1) < 1e-3), None)
        if k and not any(x["k"] == k for x in out):
            # Tahminin para birimi değişince kaynak anlamsız fark yazıyor (değerin tamamına yakın); o fark kullanılmaz.
            d = [c[j] if len(c) == len(vs) or j == 0 and c and k == "net" else None for c in chg]
            out.append({"k": k, "year": cur["year"], "v": v, "d": tr.ymd(ds[j]) if j < len(ds) else None, **{n: x if x is not None and abs(x) < 0.7 * abs(v) else None for n, x in zip(("w1", "m1", "m3"), d)}})
    return out


def card(code: str) -> dict:
    """Şirket kartı sayfası: analist tahminleri, hedef fiyat, tarihsel ortalamalar, endeks ağırlığı, künye."""
    return parse_card(code, fetch("isy.quote", CARD, params={"hisse": code}, expect="html", timeout=45, retries=1).text())


def parse_card(code: str, page: str) -> dict:
    ts = htmlx.tables(page)
    out: dict = {"v": CARD_V, "code": code, "profile": {}, "est": [], "avg": {}, "weights": {}, "rec": None, "years": []}

    def find(*heads):
        for t in ts:
            for i, row in enumerate(t["rows"][:2]):
                if all(any(c.startswith(h) for c in row) for h in heads):
                    return t, i
        return None, 0

    for t in ts:
        if "companyTag" in t["cls"]:
            out["profile"] = {row[0]: row[1] for row in t["rows"] if len(row) > 1 and row[1]}
    name = lambda h: CARD_COLS.get(h.replace("(mn TL)", "").strip())
    t, i = find("Net Kar (mn TL)", "Tahmin/Açıklanan")
    q, j = find("F/K", "PD/DD", "Tahmin/Açıklanan")
    years: List[int] = []
    if t:
        years = [int(y) for y in re.findall(r"\b(20\d\d)\b", t["before"])][-(len(t["rows"]) - 1):]
        m = re.search(r"Mutlak Rakamlar Tahmin.*?Yıl\s*((?:20\d\d\s*)+)", t["before"])
        if m:
            years = [int(y) for y in m.group(1).split()][-(len(t["rows"]) - i - 1):]      # satırı olmayan uzak yıllar da başlıkta yazar; son satır hep açıklanan yıldır
    if t and years:
        for n, row in enumerate(t["rows"][i + 1:]):
            if n < len(years) and row[0] == code:
                e = {"year": years[n], "actual": not row[-1].startswith("Tahmin")}
                for tab, at in ((t, i), (q, j)):
                    if tab and at + 1 + n < len(tab["rows"]):
                        e.update({name(h): _n(v) for h, v in zip(tab["rows"][at], tab["rows"][at + 1 + n]) if name(h) and _n(v) is not None})
                out["est"].append(e)
    box = [x["rows"] for x in ts if x["rows"] and all(len(r) == 2 for r in x["rows"]) and any(r[0] == "Net Kar" and r[1].endswith("mn TL") for r in x["rows"])]
    if len(box) == len(out["est"]):              # özet kutularında tabloda olmayan kalemler de var (net faiz geliri, GYO'nun FAVÖK'ü)
        for e, b in zip(out["est"], box):
            for h, v in b:
                v = _n(v.replace("mn TL", ""))
                if name(h) and name(h) not in e and v is not None:
                    e[name(h)] = v
    dv, k = find("Dağıtma Oranı (%)", "Hisse Başı TL", "Toplam Temettü (mn TL)")
    if dv and out["est"]:
        cols = {"yield": 2, "dps": 3, "payout": 4, "div": 5}
        for row in dv["rows"][k + 1:k + 2]:
            for nm, c in cols.items():
                vals = row[c].split() if c < len(row) else []
                if len(vals) == len(out["est"]):
                    for e, v in zip(out["est"], vals):
                        e[nm] = _n(v)
    t, i = find("Öneri Tarihi", "Hedef")
    if t and len(t["rows"]) > i + 1 and t["rows"][i + 1][0] == code:
        w = t["rows"][i + 1]
        out["rec"] = {"d": tr.ymd(w[1]), "w1": {"rec": w[2], "px": _n(w[3])}, "m1": {"rec": w[5], "px": _n(w[6])}, "m3": {"rec": w[8], "px": _n(w[9])}} if len(w) > 9 else None
    out["rev"] = _revisions(find("Kapanış Fiyat (TL)", "Cari Tahmin (mn TL)"), out["est"])
    t, i = find("F/K Tahmin", "PD/DD Tahmin")
    if t and len(t["rows"]) > i + 1:              # tahmini çarpan ve kendi geçmiş ortalamasına göre primi; bankada FD/FAVÖK sütunu yok
        for j, h in enumerate(t["rows"][i]):
            k = {"F/K Tahmin": "pe", "FD/FAVÖK Tahmin": "ev_ebitda", "PD/DD Tahmin": "pb"}.get(h)
            if k and j + 1 < len(t["rows"][i + 1]):
                out["avg"].update({k: _n(t["rows"][i + 1][j]), k + "_prem": _n(t["rows"][i + 1][j + 1])})
    t, i = find("XU100 (%)")
    if t and len(t["rows"]) > 1:
        out["weights"] = {h.split(" ")[0]: _n(v) for h, v in zip(t["rows"][0], t["rows"][1]) if _n(v) is not None}
    m = re.search(r"Hedef Fiyat\s*</?[^>]*>\s*(?:<[^>]+>\s*)*([\d.,]+)", page)
    if m:
        out["target"] = _n(m.group(1))
    if not out["profile"] and not out["est"]:
        raise FetchError(errors.CONTRACT, "Şirket kartının tabloları bulunamadı")
    return out

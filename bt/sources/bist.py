"""Borsa İstanbul'un resmi dosyaları. Anahtarsız, gün sonunda yayımlanır."""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from typing import Dict, List, Optional

from ..core import errors, sheet, tr
from ..core.errors import FetchError
from ..core.http import Resp, fetch

BASE = "https://www.borsaistanbul.com"
EQUITY = "EQT"
FUND_GROUPS = {"ETF": "Borsa yatırım fonu", "AOF": "Fon", "GMF": "Gayrimenkul fonu", "GSF": "Girişim fonu", "XCR": "Sertifika",
               "GMS": "Gayrimenkul sertifikası", "EMS": "Emtia sertifikası"}


def _unzip(r: Resp, ext: str = "") -> bytes:
    try:
        z = zipfile.ZipFile(io.BytesIO(r.body))
        names = [n for n in z.namelist() if not n.startswith("__MACOSX") and n.lower().endswith(ext)]
        return z.read(names[0])
    except (zipfile.BadZipFile, IndexError, OSError) as e:
        raise FetchError(errors.CONTRACT, f"Zip açılamadı: {e}")


def decode(b: bytes) -> str:
    """Dosyaların kodlaması karışık: UTF-16, UTF-8 ve Windows-1254 birlikte kullanılıyor."""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", "replace")
    if b[:3] == b"\xef\xbb\xbf":
        return b[3:].decode("utf-8", "replace")
    return b.decode("cp1254", "replace")


class Table:
    """Başlığı ada göre okunan noktalı virgüllü tablo. Kolon sırası değişse de bozulmaz."""

    def __init__(self, text: str, need: List[str], skip: int = 2):
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if len(lines) <= skip:
            raise FetchError(errors.CONTRACT, "Dosyada satır yok")
        self.cols = {re.sub(r"\s+", " ", c).strip().upper(): i for i, c in enumerate(lines[0].lstrip("\ufeff").split(";"))}
        miss = [c for c in need if c not in self.cols]
        if miss:
            raise FetchError(errors.CONTRACT, "Eksik kolon: " + ", ".join(miss[:4]))
        self.rows = [ln.split(";") for ln in lines[skip:]]

    def get(self, row: list, col: str) -> str:
        i = self.cols.get(col)
        return row[i].strip() if i is not None and i < len(row) else ""

    def num(self, row: list, col: str) -> Optional[float]:
        return tr.num(self.get(row, col))


def thb(day: int) -> dict:
    """Pay piyasası bülteni. Dönen satırlar: pay ve borsada işlem gören fonlar (varantlar hariç)."""
    r = fetch("bist.thb", f"{BASE}/data/thb/{day // 10000}/{day // 100 % 100:02d}/thb{day}1.zip", expect="zip")
    t = Table(decode(_unzip(r, ".csv")),
              ["TARIH", "ISLEM KODU", "ENSTRUMAN GRUBU", "KAPANIS FIYATI", "ONCEKI KAPANIS FIYATI", "EN DUSUK FIYAT", "EN YUKSEK FIYAT",
               "TOPLAM ISLEM HACMI", "TOPLAM ISLEM ADEDI"])
    out, bad, seen, rights = [], [], set(), {}
    for x in t.rows:
        g = t.get(x, "ENSTRUMAN GRUBU")
        if g == "RGT":                        # rüçhan hakkının referans fiyatı: bedelli sonrası baz fiyatı kesin verir
            q = t.num(x, "REFERANS FIYAT")
            if q:
                rights[t.get(x, "ISLEM KODU").split(".")[0]] = q
            continue
        if g != EQUITY and g not in FUND_GROUPS:
            continue
        raw = t.get(x, "ISLEM KODU")
        if g == EQUITY and (t.get(x, "ENSTRUMAN TIPI") == "PRMKTEQT" or raw.endswith(".BE")):
            continue          # birincil piyasa satırı (kullanılmayan yeni paylar) hissenin kendi satırını eziyordu
        code = raw.split(".")[0]
        if tr.ymd(t.get(x, "TARIH")) != day:
            raise FetchError(errors.CONTRACT, f"Dosyanın tarihi {t.get(x, 'TARIH')}, istenen {tr.iso(day)}")
        n = lambda c: t.num(x, c)
        o, h, l, c = n("ACILIS FIYATI"), n("EN YUKSEK FIYAT"), n("EN DUSUK FIYAT"), n("KAPANIS FIYATI")
        f = "".join(k for k, col in (("H", "BIST 100 ENDEKS"), ("O", "BIST 30 ENDEKS"), ("B", "BRUT TAKAS"), ("D", "GECICI DURDURMA"),
                                      ("K", "BIST KATILIM TUM ENDEKS")) if t.get(x, col) == "1")
        rec = {"code": code, "raw": raw, "grp": g, "name": t.get(x, "BULTEN ADI"), "market": t.get(x, "PAZAR"),
               "o": o or None, "h": h or None, "l": l or None, "c": c or None, "prev": n("ONCEKI KAPANIS FIYATI") or None,
               "vwap": n("A.O.F") or None, "val": n("TOPLAM ISLEM HACMI"), "vol": n("TOPLAM ISLEM ADEDI"),
               "trades": n("TOPLAM SOZLESME SAYISI"), "ref": n("REFERANS FIYAT") or None,
               "ss_val": n("ACIGA SATIS ISLEM HACMI"), "ss_vol": n("ACIGA SATIS ISLEM ADEDI"),
               "open_val": n("ACILIS SEANSI ISLEM HACMI"), "close_val": n("KAPANIS SEANSI ISLEM HACMI"),
               "block_val": n("OZEL ISLEM BILDIRIMI ISLEM HACMI"), "flags": f, "ca": t.get(x, "OZSERMAYE HALI")}
        if (g, code) in seen:
            continue
        seen.add((g, code))
        if rec["c"] and rec["h"] and rec["l"] and not (rec["l"] <= rec["c"] <= rec["h"] and (not o or rec["l"] <= o <= rec["h"])):
            bad.append(rec)
            continue
        out.append(rec)
    eq = sum(1 for x in out if x["grp"] == EQUITY)
    if eq < 200:
        raise FetchError(errors.CONTRACT, f"Yalnız {eq} pay satırı var")
    return {"d": day, "rows": out, "bad": bad, "n": eq, "ms": r.ms, "rights": rights}


# O_THYAOE0127C310.00 borsa, TM_O_THYAOE150127C345.00 tezgâhüstü olup merkezi takasa giren sözleşme
OPT = re.compile(r"^(?:TM_)?O_(.+?)[EA](\d{4,6})([CP])([\d.]+)")


def viop(day: int) -> List[dict]:
    r = fetch("bist.viop", f"{BASE}/data/vadeli/viop_{day}.csv", expect="csv")
    t = Table(decode(r.body), ["TARIH", "SOZLESME KODU", "DAYANAK VARLIK", "VADE TARIHI", "UZLASMA FIYATI", "ACIK POZISYON"])
    out = []
    for x in t.rows:
        code = t.get(x, "SOZLESME KODU")
        n = lambda c: t.num(x, c)
        if not code or n("UZLASMA FIYATI") is None:
            continue
        m = OPT.match(code)
        out.append({"d": tr.ymd(t.get(x, "TARIH")), "code": code, "typ": "O" if m else "F",
                    "cls": t.get(x, "SOZLESME SINIFI"), "und": t.get(x, "DAYANAK VARLIK").split(".")[0], "expiry": tr.ymd(t.get(x, "VADE TARIHI")),
                    "cp": m.group(3) if m else None, "strike": tr.num(m.group(4)) if m else None,
                    "settle": n("UZLASMA FIYATI"), "prev": n("ONCEKI UZLASMA FIYATI"), "o": n("ACILIS FIYATI") or None, "l": n("EN DUSUK FIYAT") or None,
                    "h": n("EN YUKSEK FIYAT") or None, "c": n("KAPANIS FIYATI") or None, "vwap": n("AGIRLIKLI ORTALAMA FIYAT") or None,
                    "val": n("ISLEM HACMI"), "vol": n("ISLEM MIKTARI"), "trades": n("ISLEM SAYISI"), "oi": n("ACIK POZISYON"), "oi_chg": n("ACIK POZISYON DEGISIMI")})
    if len(out) < 100:
        raise FetchError(errors.CONTRACT, f"Yalnız {len(out)} sözleşme var")
    return out


def members() -> dict:
    """Güncel endeks üyelikleri: {date, index: {kod: ad}, members: {kod: [paylar]}, names: {pay: ad}}"""
    r = fetch("bist.endeks", f"{BASE}/datum/hisse_endeks_ds.csv", expect="csv")
    t = Table(decode(r.body), ["BILESEN KODU", "ENDEKS KODU", "ENDEKS ADI"])
    idx: Dict[str, str] = {}
    mem: Dict[str, list] = {}
    names: Dict[str, str] = {}
    d = 0
    for x in t.rows:
        k, c = t.get(x, "ENDEKS KODU"), t.get(x, "BILESEN KODU").split(".")[0]
        idx[k] = t.get(x, "ENDEKS ADI")
        mem.setdefault(k, []).append(c)
        names[c] = t.get(x, "BULTEN_ADI")
        d = d or tr.ymd(x[-1])
    if len(mem.get("XU100", [])) != 100 or len(mem.get("XUTUM", [])) < 300:
        raise FetchError(errors.CONTRACT, f"XU100 {len(mem.get('XU100', []))}, XUTUM {len(mem.get('XUTUM', []))} üye")
    return {"date": d, "index": idx, "members": mem, "names": names}


def indices() -> List[dict]:
    """Bütün endekslerin son günü: TL fiyat, TL getiri, dolar ve avro bazlı."""
    r = fetch("bist.endeks", f"{BASE}/datum/PayEndeksleri.zip", expect="zip")
    z = zipfile.ZipFile(io.BytesIO(r.body))
    out = []
    for n in z.namelist():
        t = Table(decode(z.read(n)), ["ENDEKS KODU", "ENDEKSLER", "TARIH", "KAPANIS"])
        for x in t.rows:
            c = t.num(x, "KAPANIS")
            if c:
                out.append({"code": t.get(x, "ENDEKS KODU"), "name": t.get(x, "ENDEKSLER"), "ccy": t.get(x, "KUR TURU"), "d": tr.ymd(t.get(x, "TARIH")),
                            "c": c, "o": t.num(x, "ACILIS"), "l": t.num(x, "EN DUSUK"), "h": t.num(x, "EN YUKSEK"), "tr": n.startswith("Getiri")})
    if len(out) < 100:
        raise FetchError(errors.CONTRACT, f"Yalnız {len(out)} endeks var")
    return out


def ttb(day: int) -> List[dict]:
    """Borçlanma araçları bülteni: kesin alım satım ve repo."""
    r = fetch("bist.ttb", f"{BASE}/data/ttb/{day // 10000}/{day // 100 % 100:02d}/ttb{day}3.zip", expect="zip", timeout=60)
    t = Table(decode(_unzip(r)), ["PAZAR ISMI", "ISLEM TARIHI", "ISLEM KODU", "ISIN/KOD", "TOPLAM ISLEM HACMI"])
    out = []
    for x in t.rows:
        m = re.search(r"\(([^)]*)\)", t.get(x, "PAZAR ISMI"))
        n = lambda c: t.num(x, c)
        avg, acc, paid, wait = n("AG.ORT. FIYAT/ORAN/SWAP PUANI"), n("BIRIKMIS FAIZ/KIRA"), n("AG. ORT. TAKAS FIYATI"), n("KKG")
        try:
            s = tr.ymd(t.get(x, "VALOR1"))
        except ValueError:
            s = None
        # takas fiyatı = (temiz fiyat + işlemiş faiz) × katsayı; katsayı yalnız TÜFE'ye endekslide 1'den farklıdır
        out.append({"s": s, "acc": acc, "kup": tr.ymd(tr.to_date(s) + dt.timedelta(days=int(wait))) if s and wait else None, "ratio": round(paid / (avg + (acc or 0)), 5) if paid and avg and avg > 0 else None,
                    "d": tr.ymd(t.get(x, "ISLEM TARIHI")), "isin": t.get(x, "ISIN/KOD"), "code": t.get(x, "ISLEM KODU"),
                    "market": (m.group(1).strip() if m else t.get(x, "PAZAR ISMI")), "ccy": t.get(x, "PARA BIRIMI"), "dtm": n("VKG/REPO SURESI"),
                    "px": n("KAPANIS"), "yld": n("KAPANIS FIYAT/GETIRI"), "cyld": n("KAPANIS BILESIK GETIRI"),
                    "avg": n("AG.ORT. FIYAT/ORAN/SWAP PUANI"), "val": n("TOPLAM ISLEM HACMI") or n("ISLEM HACMI"), "trades": n("ISLEM SAYISI")})
    return out


def tlref_history() -> List[dict]:
    """TLREF günlük geçmişi: {d, v: oran, val: repo hacmi, n: işlem adedi}"""
    r = fetch("bist.ref", f"{BASE}/datum/TLREFORANI_D.zip", expect="zip")
    lines = decode(_unzip(r)).splitlines()
    if len(lines) < 500 or not lines[0].split(";")[5].startswith("DEGER"):
        raise FetchError(errors.CONTRACT, "TLREF geçmişinin başlığı tanınmadı")
    out = []
    for ln in lines[1:]:
        p = ln.split(";")
        d = tr.ymd(p[0]) if len(p) > 8 and re.match(r"^\d\d/\d\d/\d{4}$", p[0]) else None
        v = tr.num(p[5]) if d else None
        if v and 0 < v < 200:
            us = lambda x: tr.num_us(x)
            out.append({"d": d, "v": v, "val": us(p[7]), "n": us(p[8])})
    if len(out) < 500:
        raise FetchError(errors.CONTRACT, f"TLREF geçmişinde {len(out)} gün okundu")
    return out


def tlref_index() -> List[tuple]:
    """BIST TLREF endeksi (gecelik TL getirisinin birikimi)."""
    r = fetch("bist.ref", f"{BASE}/datum/BISTTLREFENDEKSI_D.zip", expect="zip")
    out = []
    for ln in decode(_unzip(r)).splitlines()[1:]:
        p = ln.split(";")
        if len(p) > 6 and re.match(r"^\d\d\.\d\d\.\d{4}$", p[0]) and tr.num(p[6]):
            out.append((tr.ymd(p[0]), tr.num(p[6])))
    if len(out) < 500:
        raise FetchError(errors.CONTRACT, f"TLREF endeksinde {len(out)} gün okundu")
    return out


def tlref_today() -> tuple:
    t = Table(decode(fetch("bist.ref", f"{BASE}/datum/tlreforani.csv", expect="csv").body), ["TARIH", "DEGER"])
    return tr.ymd(t.get(t.rows[0], "TARIH")), t.num(t.rows[0], "DEGER")


def meetings(year: int) -> List[dict]:
    """Genel kurul takvimi."""
    r = fetch("bist.ref", f"{BASE}/data/gk/gk{year}.zip", expect="zip")
    rows = next(iter(sheet.xlsx(_unzip(r)).values()))
    hd = [str(c or "") for c in rows[0]]
    col = lambda s: next((i for i, c in enumerate(hd) if c.startswith(s)), None)
    ix = {k: col(v) for k, v in {"code": "Pay Kodu", "name": "Şirket Adı", "typ": "Toplanti Türü", "d": "Toplantı Tarihi", "t": "Toplantı Saati",
                                 "agenda": "Gündemde", "done": "Genel Kurul Yapıldı", "div": "Kar Payı", "place": "Toplanti Adresi"}.items()}
    if ix["code"] is None or ix["d"] is None:
        raise FetchError(errors.CONTRACT, "Genel kurul tablosunun başlığı tanınmadı")
    out = []
    for x in rows[1:]:
        g = lambda k: x[ix[k]] if ix[k] is not None and ix[k] < len(x) else None
        if g("code") and isinstance(g("d"), float):
            out.append(dict({k: g(k) for k in ix}, d=sheet.serial(g("d"))))
    return out


def ipos() -> List[dict]:
    """İlk işlem tarihi ve fiyatları (halka arzlar, 1990'lardan bugüne)."""
    r = fetch("bist.ref", f"{BASE}/datum/ilkislem.zip", expect="zip")
    rows = next(iter(sheet.xlsx(_unzip(r)).values()))
    out = []
    for x in rows[1:]:
        if len(x) >= 6 and x[1] and isinstance(x[4], float):
            out.append({"first": str(x[0]), "code": str(x[1]).split(".")[0], "raw": str(x[1]), "name": str(x[2] or "").strip(),
                        "d": sheet.serial(x[4]), "px": x[5] if isinstance(x[5], float) else None})
    if len(out) < 300:
        raise FetchError(errors.CONTRACT, f"Halka arz listesinde {len(out)} satır")
    return out


def valuations(day: int) -> List[dict]:
    """Tahvil değerleme bülteni: ISIN bazında son takas fiyatı."""
    r = fetch("bist.ttb", f"{BASE}/data/tfd/{day // 10000}/{day // 100 % 100:02d}/tfd{day}.zip", expect="zip")
    out = []
    for rows in list(sheet.xlsx(_unzip(r)).values())[:1]:
        for x in rows:
            if len(x) >= 4 and isinstance(x[0], str) and re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", x[0]) and isinstance(x[2], float):
                out.append({"isin": x[0], "ccy": x[1], "px": x[2], "d": sheet.serial(x[3]) if isinstance(x[3], float) else None})
    return out


def delisted() -> List[dict]:
    r = fetch("bist.ref", f"{BASE}/datum/IslemSirasiKapananSirketler.xls", expect="xls")
    out = []
    for x in next(iter(sheet.xls(r.body).values())):
        if len(x) >= 3 and isinstance(x[0], str) and isinstance(x[2], float):
            out.append({"code": x[0].split(".")[0].strip(), "name": str(x[1]).strip(), "d": sheet.serial(x[2])})
    return out


def code_changes() -> List[dict]:
    """Pay kodu değişiklikleri: [{old, new, d}]"""
    r = fetch("bist.ref", f"{BASE}/datum/payadvekoddegisiklikleri.zip", expect="zip")
    z = zipfile.ZipFile(io.BytesIO(r.body))
    out = []
    for n in z.namelist():
        if "Kod" not in n:
            continue
        for x in next(iter(sheet.xls(z.read(n)).values())):
            if len(x) >= 3 and isinstance(x[0], str) and isinstance(x[1], str) and isinstance(x[2], float):
                a, b = x[0].split(".")[0].strip(), x[1].split(".")[0].strip()
                if a and b and a != b:
                    out.append({"old": a, "new": b, "d": sheet.serial(x[2])})
    if len(out) < 100:
        raise FetchError(errors.CONTRACT, f"Kod değişikliği listesinde {len(out)} satır")
    return out

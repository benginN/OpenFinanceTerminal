"""Yatırım fonları: TEFAS'ın günlük fiyat, pay sayısı, yatırımcı ve varlık dağılımı; net para girişi, kümeler, benzer fonlar.

Net para girişi = (bugünkü pay sayısı − önceki) × bugünkü fiyat. Fonun kazancı pay sayısını değiştirmez, yalnız giren ve çıkan para değiştirir.
TEFAS fiyatı bir iş günü geriden gelir: T tarihli fiyat bir önceki iş gününün kapanışıyla hesaplanmıştır. Hisse fonlarının BIST 100 ile günlük
korelasyonu aynı günde 0,02, bir gün kaydırılınca 0,97 ölçüldü. Endeks ve kurla her kıyas value_day() ile hizalanır.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import threading
import time
from bisect import bisect_left, bisect_right
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import bus, cache, cal, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import tefas
from . import bars, market, stats, surum

MONTHS = 13
FROZEN = 21                 # pay sayısı bu kadar iş günüdür değişmeyen fonun alım satımı durmuş görünür
VER = 7                     # özetin biçimi değişince artırılır; eski özet yeniden hesaplanır
PACE = 8.0                  # istekler arası sn; kaynak yarım dakikada 11 istekten sonra sınır koydu
TYPES = {"YAT": "Yatırım fonu", "EMK": "Emeklilik fonu", "BYF": "Borsa yatırım fonu"}
KIND = ("Hisse", "Yabancı hisse", "TL tahvil ve bono", "TL para piyasası ve mevduat", "Döviz tahvili ve mevduatı", "Kıymetli maden", "Fon payları", "Teminat ve diğer")
# TEFAS'ın varlık kodları: (ad, KIND sırası)
ASSETS: Dict[str, Tuple[str, int]] = {
    "hs": ("Hisse senedi", 0), "yhs": ("Yabancı hisse senedi", 1), "ybyf": ("Yabancı borsa yatırım fonu", 1), "dt": ("Devlet tahvili", 2), "hb": ("Hazine bonosu", 2), "fb": ("Finansman bonosu", 2), "ost": ("Özel sektör tahvili", 2),
    "vdm": ("Varlığa dayalı menkul kıymet", 2), "kkstl": ("Kamu kira sertifikası, TL", 2), "osks": ("Özel sektör kira sertifikası", 2), "tr": ("Ters repo", 3), "r": ("Repo", 3), "btas": ("Taahhütlü işlem, satım", 3), "tpp": ("Takasbank para piyasası", 3),
    "bpp": ("Borsa para piyasası", 3), "vmtl": ("Mevduat, TL", 3), "khtl": ("Katılma hesabı, TL", 3), "kba": ("Eurobond, kamu", 4), "osdb": ("Eurobond, özel sektör", 4), "kibd": ("Dövizli iç borçlanma, kamu", 4), "oksyd": ("Yurt dışı kira sertifikası, özel sektör", 4),
    "ybosb": ("Yabancı özel sektör tahvili", 4), "ybkb": ("Yabancı devlet tahvili", 4), "vmd": ("Mevduat, döviz", 4), "khd": ("Katılma hesabı, döviz", 4), "km": ("Kıymetli maden", 5), "kmkba": ("Altına dayalı kamu tahvili", 5), "kmkks": ("Altına dayalı kira sertifikası", 5),
    "byf": ("Borsa yatırım fonu payı", 6), "yyf": ("Yatırım fonu payı", 6), "gykb": ("Gayrimenkul fonu payı", 6), "gsykb": ("Girişim sermayesi fonu payı", 6), "vint": ("Vadeli işlem teminatı", 7), "d": ("Diğer", 7),
    # Kaynağın adlandırmadığı kalemler; ad, kalemi taşıyan fonların türünden çıkarıldı
    "kmbyf": ("Kıymetli maden borsa fonu", 5), "kksd": ("Kamu kira sertifikası, döviz", 4), "kksyd": ("Kamu yurt dışı kira sertifikası", 4), "btaa": ("Taahhütlü işlem, alım", 3), "vmau": ("Mevduat, altın", 5), "gas": ("Gayrimenkul sertifikası", 7), "gsyy": ("Girişim sermayesi yatırımı", 7),
}
GUESSED = ("kmbyf", "kksd", "kksyd", "btaa", "vmau", "gas", "gsyy")


# --- kaynak ------------------------------------------------------------------------------------------------
def _body(code: Optional[str], typ: str, a: int, b: int, n: int) -> dict:
    return {"fonTipi": typ, "fonKodu": code, "aramaMetni": None, "fonTurKod": None, "fonGrubu": None, "sfonTurKod": None, "basTarih": str(a), "bitTarih": str(b), "basSira": 1, "bitSira": n,
            "fonTurAciklama": None, "dil": "TR", "kurucuKod": None, "sFonTurKod": "", "fonKod": code, "fonGrup": "", "fonUnvanTip": ""}


def _call(path: str, body: dict) -> list:
    try:
        return tefas._post(path, body, 90)
    except FetchError as e:
        if "out of bounds" in str(e):              # kaynak “kayıt yok” yerine bunu söylüyor
            return []
        raise


def fetch_daily(typ: str, a: int, b: int, code: Optional[str] = None, names: Optional[Dict[str, str]] = None) -> List[Tuple[str, int, float, float, Optional[int], Optional[float]]]:
    """(kod, gün, fiyat, pay sayısı, yatırımcı, borsa kapanışı). Borsa kapanışı yalnız borsa yatırım fonunda vardır ve fiyat gibi bir önceki iş gününündür.
    Aralık en çok bir ay. Fiyatı ilan edilmemiş gün atlanır. names verilirse fon adlarıyla doldurulur."""
    out = []
    v = _call("fonGnlBlgSiraliGetir", _body(code, typ, a, b, 200000))
    if v and not {"fonKodu", "tarih", "fiyat", "tedPaySayisi", "kisiSayisi"} <= set(v[0]):
        raise FetchError(errors.CONTRACT, "TEFAS günlük fon alanları değişti")
    for x in v:
        if names is not None and x["fonKodu"] and x.get("fonUnvan"):
            names[x["fonKodu"]] = x["fonUnvan"]
        if x["fonKodu"] and x["tarih"] and x["fiyat"] and x["tedPaySayisi"]:
            out.append((x["fonKodu"], tr.ymd(x["tarih"][:10]), float(x["fiyat"]), float(x["tedPaySayisi"]), int(x["kisiSayisi"]) if x["kisiSayisi"] is not None else None, (x.get("borsaBultenFiyat") or None) if typ == "BYF" else None))
    return out


def fetch_alloc(typ: str, a: int, b: int, code: Optional[str] = None) -> List[Tuple[str, int, Dict[str, float]]]:
    """(kod, gün, {varlık kodu: yüzde}). Toplam 100'dür; borçlanan fonda eksi kalem olur."""
    out, skip = [], ("fonKodu", "fonUnvan", "tarih", "bilFiyat", "rn")
    for x in _call("dagilimSiraliGetirT", _body(code, typ, a, b, 200000)):
        w = {k: float(q) for k, q in x.items() if k not in skip and isinstance(q, (int, float)) and q}
        if x.get("fonKodu") and x.get("tarih") and w:
            out.append((x["fonKodu"], tr.ymd(x["tarih"][:10]), w))
    return out


def fetch_fees(typ: str) -> Dict[str, list]:
    """Kod → [ad, tür, şemsiye, kurucu kodu, uygulanan yönetim ücreti (yıllık %), TEFAS'ta açık mı]. Kaynaktaki “toplam gider kesinti oranı” alınmaz:
    yirmi hisse fonunda yönetim ücretinin altında kalan sınırlar yazıyor, yani kurumlar alanı aynı anlamda doldurmuyor."""
    out = {}
    for x in _call("fonYonetimBazliBilgiGetir", {"fonTipi": typ, "dil": "TR"}):
        if not x.get("fonKodu"):
            continue
        f = tr.num_tr(x.get("uygulananYu1Y"))
        # uygulanan ücret bildirilmemişse kaynak sıfır yazar; iç tüzükteki oran alınır
        if not f and not x.get("altbaslik1"):
            f = tr.num_tr(x.get("fonIcTuzukYu1G")) or None
        out[x["fonKodu"]] = [nice(x.get("fonUnvan") or ""), typ, (x.get("fonTurAciklama") or "").replace(" Şemsiye Fonu", ""), x.get("kurucuKod") or "", f, bool(x.get("tefasDurum"))]
    return out


# --- künye ve kümeler ----------------------------------------------------------------------------------------
_WORD = {"ve": "ve", "veya": "veya", "ile": "ile", "ak": "Ak", "iş": "İş", "tl": "TL", "abd": "ABD", "su": "Su", "inan2": "İnan2", "qnb": "QNB", "teb": "TEB", "hsbc": "HSBC", "hdı": "HDI", "hdi": "HDI", "bnp": "BNP", "axa": "AXA", "bist": "BIST", "bıst": "BIST", "bist30": "BIST30", "bıst30": "BIST30", "bist-30": "BIST-30", "bıst-30": "BIST-30",
         "s&p": "S&P", "s&p/oıc": "S&P/OIC", "allıanz": "Allianz", "zurıch": "Zurich", "trıve": "Trive", "azımut": "Azimut", "capıtal": "Capital", "re-pıe": "Re-Pie", "btcturk": "BtcTurk", "metlife": "MetLife", "pyş": "PYŞ", "oks": "OKS", "isedak": "İSEDAK", "icbc": "ICBC", "ıcbc": "ICBC", "comcec": "COMCEC", "fıntech": "Fintech", "blockchaın": "Blockchain", "byf": "BYF", "esg": "ESG", "tlref": "TLREF", "gyo": "GYO", "bbva": "BBVA", "tev": "TEV", "fmv": "FMV", "ted": "TED", "kar": "Kâr", "yogun": "Yoğun"}


def nice(name: str) -> str:
    """BÜYÜK HARFLİ ya da baştan sona tr.title uygulanmış fon adının okunur yazımı: “QNB Portföy Kısa Vadeli Borçlanma Araçları (TL) Fonu”."""
    s = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", re.sub(r"(?<=\w)\(", " (", re.sub(r"\)(?=\w)", ") ", name or ""))))
    word = lambda m: _WORD.get(tr.lower(m.group()), m.group() if any(c.isdigit() for c in m.group()) or "." in m.group() or len(m.group()) <= 2 else "-".join(_WORD.get(tr.lower(x), tr.title(x) if len(x) > 2 else x) for x in m.group().split("-")))
    return tr.harmony(re.sub(r"[^\s()_]+", word, s))


def group(cat: str, name: str) -> str:
    """Şemsiye türünden daha dar küme. “Serbest” para piyasasından hisseye her şeyi içerir; adında geçmesi zorunlu ibarelerle ayrılır."""
    n = tr.fold(name)
    has = lambda *k: any(x in n for x in k)
    if cat == "Serbest":
        return "Serbest, " + ("kişiye özel" if has("ozel fon") else "döviz" if has("doviz") else "hisse" if has("hisse senedi") else "TL" if has("(tl)", "para piyasasi") else "öteki")
    if cat == "Borçlanma Araçları":
        return cat + (", döviz" if has("doviz", "eurobond", "dis borclanma", "yabanci") else ", TL")
    if cat == "Katılım":
        return "Katılım, " + ("hisse" if has("hisse") else "maden" if has("altin", "kiymetli", "gumus") else "para piyasası" if has("para piyasasi") else "döviz" if has("doviz") else "kira sertifikası" if has("kira sertifika") else "öteki")
    if cat.startswith("Kamu Yabancı Para"):
        return "Kamu borçlanma, döviz"
    return re.sub(r"\s+Fonu?$", "", cat).replace("Sertifikasi", "Sertifikası") or "Türü bildirilmemiş"


def umbrella(name: str) -> str:
    """Şemsiye türü bildirilmemiş yatırım fonunda türü addan çıkarır; türün adda geçmesi zorunludur."""
    n = tr.fold(name)
    for k, t in (("serbest", "Serbest"), ("katilim", "Katılım"), ("kira sertifika", "Katılım"), ("para piyasasi", "Para Piyasası"), ("borclanma araclari", "Borçlanma Araçları"), ("fon sepeti", "Fon Sepeti"), ("degisken", "Değişken"), ("karma", "Karma"),
                 ("altin", "Kıymetli Madenler"), ("gumus", "Kıymetli Madenler"), ("kiymetli maden", "Kıymetli Madenler"), ("hisse senedi", "Hisse Senedi")):
        if k in n:
            return t
    return ""


def manager(name: str) -> str:
    """Fon adından kurucu: “Ak Portföy Birinci …” → Ak Portföy; “X Emeklilik A.Ş. Y Portföy …” → X Emeklilik."""
    m = re.match(r"^(.{2,60}?)\s+(?:A\.\s?Ş\.|Anonim|PYŞ)", name or "") or re.match(r"^(.{1,45}?\bPortföy)\b", name or "")
    n = m.group(1) if m else (name or "").split(" ")[0]
    return n + " Portföy" if " PYŞ" in (name or "") and n in name and "Portföy" not in n else n


def meta() -> Dict[str, dict]:
    """Bütün fonların künyesi: {kod: {name, typ, cat, g, fee, open, risk, r1m…r5y}}. Getiri ve risk yalnız TEFAS'ta açık fonlarda vardır.
    Kaynaklar değişmedikçe aynı sözlük döner; çağıran üstüne yazmaz."""
    tag = mdb.tuples("SELECT COUNT(*),MAX(updated),(SELECT fetched FROM kv WHERE k='fon:kunye'),(SELECT fetched FROM kv WHERE k='fon:adlar') FROM funds")[0]
    m = _mem.get("meta")
    if m and m[0] == tag:
        return m[1]
    c = cache.read("fon:kunye")
    out: Dict[str, dict] = {}
    for k, v in (c[0] if c else {}).items():
        out[k] = {"code": k, "name": v[0], "typ": v[1], "cat": v[2], "g": group(v[2], v[0]), "fee": v[4], "open": v[5]}
    c = cache.read("fon:adlar")
    for k, v in (c[0] if c else {}).items():
        if k not in out:
            out[k] = {"code": k, "name": v[0], "typ": v[1], "cat": "", "g": group(umbrella(v[0]) if v[1] == "YAT" else "", v[0]), "fee": None, "open": False}
    for r in mdb.rows("SELECT code,name,typ,cat,risk,r1m,r3m,r6m,ytd,r1y,r3y,r5y FROM funds"):
        x = out.setdefault(r["code"], {"fee": None, "open": True})
        r["name"] = x.get("name") or nice(r["name"])
        r["g"] = group(r["cat"] or "", r["name"])
        x.update(r)
    _mem["meta"] = (tag, out)
    return out


# --- depo ----------------------------------------------------------------------------------------------------
_ready, _lock = False, threading.Lock()
_mem: Dict[str, tuple] = {}                    # ad: (hangi güne ait, değer)


def _tables() -> None:
    global _ready
    if not _ready:
        mdb.ex("CREATE TABLE IF NOT EXISTS fund_d(code TEXT NOT NULL, d INTEGER NOT NULL, px REAL, shares REAL, inv INTEGER, mkt REAL, PRIMARY KEY(code, d)) WITHOUT ROWID")
        mdb.ex("CREATE TABLE IF NOT EXISTS fund_a(code TEXT NOT NULL, d INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(code, d)) WITHOUT ROWID")
        _ready = True


def last_day() -> int:
    _tables()
    return mdb.val("SELECT MAX(d) FROM files WHERE src='fon_gun'", default=0) or 0


def months(typ: str, today: dt.date) -> List[Tuple[int, int, int]]:
    """İndirilmemiş geçmiş aylar, yeniden eskiye: (baş, son, anahtar). Yeni biten ayın son günleri değişebileceği için anahtarı 5 gün sıfırdır; sıfır anahtarlı ay yeniden istenir."""
    have = {r[0] for r in mdb.tuples("SELECT d FROM files WHERE src=? AND status='ok'", "fon_ay:" + typ)}
    out, m = [], today.replace(day=1)
    for i in range(1, MONTHS + 1):
        x = stats.add_months(m, -i)
        z = stats.add_months(x, 1) - dt.timedelta(days=1)
        if tr.ymd(x) not in have:
            out.append((tr.ymd(x), tr.ymd(z), tr.ymd(x) if (today - z).days >= 5 else 0))
    return out


def _done(src: str, d: int, n: int) -> None:
    mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES(?,?,'ok',?,?)", src, d, n, time.time())


def _pull(typ: str, a: int, b: int, key: int = 0) -> int:
    """Bir aralığı indirip yazar. Beklenenden çok kısa liste yazılmaz."""
    names: Dict[str, str] = {}
    v = fetch_daily(typ, a, b, names=names)
    n = len({x[0] for x in v})
    if typ != "BYF" and n < 100:
        raise FetchError(errors.CONTRACT, f"{TYPES[typ]} listesinde yalnız {n} fon geldi")
    mdb.many("INSERT OR REPLACE INTO fund_d(code,d,px,shares,inv,mkt) VALUES(?,?,?,?,?,?)", v)
    M = meta()
    more = {k: [nice(x), typ] for k, x in names.items() if k not in M}
    if more:                                            # ücret listesinde olmayan fonlar: hiç değilse adı bilinsin
        c = cache.read("fon:adlar")
        cache.write("fon:adlar", dict(c[0] if c else {}, **more), "TEFAS", str(b))
    if key:
        _done("fon_ay:" + typ, key, len(v))
    elif v:
        _done("fon_son:" + typ, max(x[1] for x in v), len(v))
    return len(v)


def _pull_alloc(d: int, typ: str) -> int:
    rows = fetch_alloc(typ, d, d)
    mdb.many("INSERT OR REPLACE INTO fund_a(code,d,data) VALUES(?,?,?)", [(k, q, json.dumps(w, separators=(",", ":"))) for k, q, w in rows])
    return len(rows)


def daily_job(ctx) -> str:
    """Bütün fonların günlük fiyatı, pay sayısı, yatırımcısı ve varlık dağılımı; haftada bir ücretler. Önce son günler alınıp ekran hazırlanır, sonra 13 aya dek geriye gidilir
    (ilk kurulumda 90 kadar istek, 12–15 dakika; sonraki günler 6 istek). Kaynak sınır koyarsa kalan aylar sonraki çalışmaya kalır."""
    _tables()
    today, n, k = cal.date(), 0, 0
    old = [(t, m) for t in TYPES for m in months(t, today)]
    old.sort(key=lambda x: -x[1][1])
    have = {d // 100 for d in alloc_days() if d % 100 >= 20}
    holes = [ym for ym in _closed_months(today) if ym not in have]                    # ay sonu dağılımı eksik aylar
    total = 9 + len(old) + 3 * len(holes)

    def go(note: str, f: Callable, *a) -> int:
        nonlocal k
        if k:
            ctx.sleep(PACE)
        ctx.step(min(k, total - 1), total, note)
        k += 1
        try:
            return f(*a)
        except FetchError as e:
            if e.kind != errors.TRANSIENT:
                raise
            ctx.sleep(5 * PACE)                         # kaynak yorulunca bağlantıyı kapatıyor; uzun aradan sonra bir kez daha
            return f(*a)

    for t in TYPES:
        last = mdb.val("SELECT MAX(d) FROM files WHERE src=?", "fon_son:" + t)
        a = max(today - dt.timedelta(days=29), tr.to_date(last) - dt.timedelta(days=6)) if last else today - dt.timedelta(days=29)
        n += go(f"{TYPES[t]}, son günler", _pull, t, tr.ymd(a), tr.ymd(today))
    end = max(r[0] for r in mdb.tuples("SELECT MAX(d) FROM files WHERE src LIKE 'fon_son:%' GROUP BY src"))
    if end not in alloc_days():
        m = sum(go("Varlık dağılımı", _pull_alloc, end, t) for t in TYPES)
        if m > 300:                                     # o gün için henüz yayımlanmamışsa sonra yeniden sorulur
            _done("fon_dagilim", end, m)
    c = cache.read("fon:kunye")
    if not c or time.time() - c[1] > 7 * 86400:
        f: Dict[str, list] = {}
        for t in TYPES:
            go("Ücretler", lambda q: f.update(fetch_fees(q)) or 0, t)
        if len(f) > 1000:
            cache.write("fon:kunye", f, "TEFAS", str(tr.ymd(today)))
    _done("fon_gun", end, n)
    board(True)
    todo = [(m[1] // 100, 0, t, m) for t, m in old] + [(ym, 1, "", None) for ym in holes]
    todo.sort(key=lambda x: (-x[0], x[1]))
    left = 0
    for i, (ym, _, t, m) in enumerate(todo):
        try:
            if m:
                n += go(f"{TYPES[t]}, {tr.month(ym)}", _pull, t, *m)
                continue
            d = mdb.val("SELECT MAX(d) FROM fund_d WHERE d BETWEEN ? AND ?", ym * 100 + 1, ym * 100 + 31)
            q = sum(go(f"Varlık dağılımı, {tr.month(ym)}", _pull_alloc, d, x) for x in TYPES) if d else 0
            if q > 300:
                _done("fon_dagilim", d, q)
        except FetchError as e:
            if e.kind in (errors.RATE, errors.OPEN, errors.BLOCKED):
                left = len(todo) - i
                break
            log.info("Fon geçmişi alınamadı %s %s: %s", t, ym, e)
    _prune()
    if todo:
        board(True)
    return f"{n} kayıt" + (f"; {left} istek sonraki çalışmaya kaldı" if left else "")


def _closed_months(today: dt.date) -> List[int]:
    """Bitmiş son MONTHS ay, yeniden eskiye: 202611, 202610…"""
    m = today.replace(day=1)
    return [tr.ymd(stats.add_months(m, -i)) // 100 for i in range(1, MONTHS + 1)]


def alloc_days() -> List[int]:
    _tables()
    return [r[0] for r in mdb.tuples("SELECT d FROM files WHERE src='fon_dagilim' AND status='ok' ORDER BY d")]


def _prune() -> None:
    """Dağılımlarda her ayın son günü kalır; ay içindeki eski günler silinir."""
    ds = alloc_days()
    keep = {d // 100: d for d in ds}
    for d in ds:
        if keep[d // 100] != d:
            mdb.ex("DELETE FROM fund_a WHERE d=?", d)
            mdb.ex("DELETE FROM files WHERE src='fon_dagilim' AND d=?", d)


# --- hesap ---------------------------------------------------------------------------------------------------
def step(p0: float, s0: float, p1: float, s1: float) -> Tuple[float, Optional[float]]:
    """İki gün arasındaki (net para girişi, getiri). Fiyat ile pay sayısı aynı gün birlikte sıçrıyorsa pay bölünmesi ya da toplu iade vardır:
    para hareketi büyüklüğün değişimidir (bölünmede sıfıra yakın), getiri bilinmez."""
    if abs(math.log(p1 / p0)) > 0.4 and abs(math.log(s1 / s0)) > 0.4:
        return s1 * p1 - s0 * p0, None
    return (s1 - s0) * p1, p1 / p0 - 1


def starts(d: int, days: Sequence[int]) -> Dict[str, int]:
    """Getiri dönemlerinin başları. Yılbaşı, yılın ilk fiyat günüdür: o fiyat önceki yılın son kapanışıyla hesaplanmıştır (TEFAS da böyle sayar)."""
    st = market.period_starts(d)
    y = d // 10000 * 10000
    i = bisect_left(days, y + 101)
    if i < len(days) and days[i] < min(d, y + 115):
        st["ytd"] = days[i]
    return st


def summarize(rows: Sequence[tuple], grp: Callable[[str], str], stale: int = 7, listed: Callable[[str], bool] = lambda k: True) -> dict:
    """fund_d satırlarından (kod ve gün sıralı) günlük küme toplamları ve fon özetleri.
    {days, g: {küme: {size, flow, gone, inv, idx, n}}, f: {kod: {...}}, closed: [(kod, son gün, büyüklük, yatırımcı)]}.
    flow yalnız pay sayısındaki değişimdir; listeden düşen fonun son büyüklüğü gone'a yazılır (vade, birleşme ya da tasfiye: para çıkışı olup olmadığı veriden bilinemez).
    idx: bugün alınabilen (listed, alım satımı durmamış) fonların, bir yıl önceki fiyatına oranla değerinin medyanı; son değeri tablodaki bir yıllık medyanla aynıdır.
    Satırın altıncı alanı (borsa kapanışı) doluysa getiriler ve idx onunla hesaplanır: borsa yatırım fonunu alıp satan o fiyatı görür, TEFAS da böyle yayımlar.
    Fiyatı gelmeyen günde son değer taşınır; `stale` günden uzun süredir görünmeyen fon kapanmış sayılır."""
    cnt: Dict[int, int] = {}
    for r in rows:
        cnt[r[1]] = cnt.get(r[1], 0) + 1
    top = max(cnt.values()) if cnt else 0
    days = sorted(d for d, n in cnt.items() if n >= top * 0.5)          # bir iki fonun fiyat verdiği tatil günleri dışarıda
    at, n = {d: i for i, d in enumerate(days)}, len(days)
    G: Dict[str, dict] = {}
    F: Dict[str, dict] = {}
    closed = []
    y1 = starts(days[-1], days)["y1"] if days else 0
    b0 = min(bisect_left(days, y1), n - 1)
    lines: Dict[str, List[Tuple[bool, List[Optional[float]]]]] = {}
    i = 0
    while i < len(rows):
        j = i
        while j < len(rows) and rows[j][0] == rows[i][0]:
            j += 1
        code, h = rows[i][0], [r for r in rows[i:j] if r[1] in at]
        i = j
        if not h:
            continue
        k_ = grp(code)
        g = G.setdefault(k_, {"size": [0.0] * n, "flow": [0.0] * n, "gone": [0.0] * n, "inv": [0] * n, "n": [0] * n})
        fl = {}
        crash = (0, 0.0)
        for a, z in zip(h, h[1:] + [None]):
            u = at[a[1]]
            v = at[z[1]] if z else (n if n - 1 - u <= stale else u + 1)
            for q in range(u, v):
                g["size"][q] += a[2] * a[3]
                g["inv"][q] += a[4] or 0
                g["n"][q] += 1
            if z:
                f, r = step(a[2], a[3], z[2], z[3])
                fl[v] = f
                g["flow"][v] += f
                if r is not None and r < crash[1] and v == u + 1:
                    crash = (z[1], r)
            elif v == u + 1 and v < n:
                g["gone"][v] += a[2] * a[3]
                closed.append((code, a[1], a[2] * a[3], a[4]))
        u = at[h[0][1]]
        if u > 0:                                                        # sonradan kurulan fonun ilk parası
            fl[u] = h[0][2] * h[0][3]
            g["flow"][u] += fl[u]
        e = h[-1]
        if n - 1 - at[e[1]] > stale:
            continue
        ds = [x[1] for x in h]
        pc = 5 if len(e) > 5 and e[5] else 2
        x = {"d": e[1], "px": e[2], "size": e[2] * e[3], "inv": e[4], "born": u > 0}
        for k, w in (("f5", 5), ("f21", 21), ("f63", 63), ("fy", 250)):
            x[k] = sum(v for q, v in fl.items() if q > n - 1 - w) if n > w * 0.98 else None
        same = next((q for q in range(len(h) - 2, -1, -1) if h[q][3] != e[3]), -1) + 1
        if len(h) - same >= FROZEN and (e[4] or 0) >= 100 and listed(code):      # yüzden çok yatırımcısı var ama pay sayısı bu günden beri hiç değişmedi
            x["halt"] = h[same][1]
        if crash[1] < -0.25:
            x["crash"], x["cd"] = crash[1] * 100, crash[0]
        for k, q in starts(e[1], ds).items():
            m = bisect_right(ds, q) - 1
            if m >= 0 and (tr.to_date(q) - tr.to_date(ds[m])).days < 12:
                b = h[m]
                cut = any(step(*y[2:4], *z[2:4])[1] is None for y, z in zip(h[m:], h[m + 1:]) if abs(math.log(z[2] / y[2])) > 0.4)
                x[k] = None if cut or not b[pc] else (e[pc] / b[pc] - 1) * 100
                if k in ("m1", "m3", "y1"):
                    x["s" + k] = b[2] * b[3]
                    x["i" + k] = b[4]
        F[code] = x
        if u <= b0 and x.get("y1", 0) is not None:
            p: List[Optional[float]] = [None] * n
            for a, z in zip(h, h[1:] + [None]):
                for q in range(at[a[1]], at[z[1]] if z else n):
                    p[q] = a[pc]
            if p[b0]:
                lines.setdefault(k_, []).append((listed(code) and "halt" not in x, [None if q is None else q / p[b0] * 100 for q in p]))
    for k_, g in G.items():
        ls = lines.get(k_, [])
        ls = [q for ok, q in ls if ok] or [q for _, q in ls]
        g["idx"] = []
        for q in zip(*ls):
            v = [x for x in q if x is not None]
            g["idx"].append(stats.median(v) if len(v) >= max(3, 0.7 * len(ls)) else None)
        g["idx"] = g["idx"] or [None] * n
        if not any(g["inv"]):                                            # borsa yatırım fonlarında yatırımcı sayısı bildirilmiyor
            g["inv"] = [None] * n
    closed.sort(key=lambda x: -x[2])
    return {"days": days, "g": G, "f": F, "closed": closed}


def board(force: bool = False) -> Optional[dict]:
    """Küme ve fon özetleri; günde bir hesaplanır, depoda ve bellekte durur. Günlük veri inmemişse None.
    {d, days, g: {"YAT|Serbest, döviz": {...}}, f, closed: [(kod, son gün, büyüklük, yatırımcı, küme)], a: {"YAT": {days, w: [8 varlık sınıfı × gün]}}}"""
    end, now = last_day(), surum.rev()
    if not end:
        return None
    with _lock:
        x = _mem.get("b")
        if x and x[0] == end and not force:
            if x[2] != now:                                               # hisse bülteni değişti: yalnız borsa kapanışları yenilenir
                _exchange(x[1])
                _mem["b"] = (end, x[1], now)
            return x[1]
        c, tag = None if force else cache.read("fon:ozet"), f"{end}/{VER}"
        if c and c[2] == tag:
            b = c[0]
        else:
            M = meta()
            g = lambda k: (M[k]["typ"] + "|" + M[k]["g"]) if k in M else "YAT|Türü bildirilmemiş"
            b = summarize(mdb.tuples("SELECT code,d,px,shares,inv,mkt FROM fund_d ORDER BY code,d"), g, listed=lambda k: bool(M.get(k, {}).get("open")))
            b["d"] = end
            b["a"] = _alloc_total(M)
            for q in b["g"].values():
                for k in ("size", "flow", "gone"):
                    q[k] = [int(round(v / 1000)) for v in q[k]]           # bin TL
                q["idx"] = [None if v is None else round(v, 3) for v in q["idx"]]
            for x in b["f"].values():
                for k, v in x.items():
                    if isinstance(v, float):
                        x[k] = float(f"{v:.8g}") if k == "px" else round(v) if k[0] in "sf" else round(v, 3)
            b["closed"] = [(k, d, round(v), i, g(k)) for k, d, v, i in b["closed"] if v >= 1e7]
            cache.write("fon:ozet", b, "TEFAS", tag)
        _exchange(b)
        _mem.clear()
        _mem["b"] = (end, b, now)
        return b


def _exchange(b: dict) -> None:
    """Borsa yatırım fonlarının özetine borsadaki kodunu, kapanışını ve net değerden farkını yazar."""
    F = b["f"]
    for k, (sym, px, pr) in _on_exchange(b["days"][-20:]).items():
        if k in F:
            F[k] = dict(F[k], etf=sym, mkt=px, prem=round(pr, 3))


def _on_exchange(days: Sequence[int]) -> Dict[str, Tuple[str, float, float]]:
    """Borsa yatırım fonları: {kod: (borsadaki kodu, borsa kapanışı, net değerden farkı %)}. TEFAS kodu borsa kodundan farklıdır (ZGD, borsada ZGOLD);
    kapanışları son günlerde birebir aynı olan sembol aranır, bulunamazsa kod boş kalır."""
    if not days:
        return {}
    want: Dict[Tuple[int, float], List[str]] = {}
    n: Dict[str, int] = {}
    out: Dict[str, Tuple[str, float, float]] = {}
    for k, d, px, v in mdb.tuples("SELECT code,d,px,mkt FROM fund_d WHERE d>=? AND mkt>0 ORDER BY d", days[0]):
        want.setdefault((cal.prev_trading_day(d), round(v, 3)), []).append(k)
        n[k] = n.get(k, 0) + 1
        out[k] = ("", v, (v / px - 1) * 100)
    hit: Dict[str, Dict[str, int]] = {}
    for s, d, c in mdb.tuples("SELECT i.code,b.d,b.c FROM bars b JOIN inst i ON i.id=b.inst WHERE i.kind='ETF' AND b.d>=?", cal.prev_trading_day(days[0])):
        for k in want.get((d, round(c or 0, 3)), ()):
            q = hit.setdefault(k, {})
            q[s] = q.get(s, 0) + 1
    for k, q in hit.items():
        s = max(q, key=lambda x: q[x])
        if q[s] >= max(5, 0.8 * n[k]):
            out[k] = (s,) + out[k][1:]
    return out


def _alloc_total(M: Dict[str, dict]) -> Dict[str, dict]:
    """Tür başına, büyüklükle ağırlıklı varlık sınıfı payları, %; ay sonları ve son gün."""
    out: Dict[str, dict] = {}
    for d in alloc_days():
        size = {k: p * s for k, p, s in mdb.tuples("SELECT code,px,shares FROM fund_d WHERE d=?", d)}
        t: Dict[str, List[float]] = {}
        for k, x in mdb.tuples("SELECT code,data FROM fund_a WHERE d=?", d):
            w = t.setdefault(M[k]["typ"] if k in M else "YAT", [0.0] * (len(KIND) + 1))
            z = size.get(k)
            if z:
                for a, q in json.loads(x).items():
                    w[ASSETS.get(a, ("", 7))[1]] += q * z / 100
                w[-1] += z
        for k, w in t.items():
            if w[-1]:
                o = out.setdefault(k, {"days": [], "w": [[] for _ in KIND]})
                o["days"].append(d)
                for i in range(len(KIND)):
                    o["w"][i].append(round(w[i] / w[-1] * 100, 2))
    return out


# --- tek fon -------------------------------------------------------------------------------------------------
def track(code: str) -> List[Tuple[int, float, float, Optional[int]]]:
    """Depodaki günler: (gün, fiyat, pay sayısı, yatırımcı)."""
    _tables()
    return mdb.tuples("SELECT d,px,shares,inv FROM fund_d WHERE code=? ORDER BY d", code)


def exchange_track(code: str) -> List[Tuple[int, float, float]]:
    """Borsa yatırım fonu: (gün, borsa kapanışı, net değerden farkı %). Gün, fon fiyatının tarihidir; kapanış bir önceki iş gününündür."""
    _tables()
    return [(d, v, (v / p - 1) * 100) for d, v, p in mdb.tuples("SELECT d,mkt,px FROM fund_d WHERE code=? AND mkt>0 ORDER BY d", code)]


def allocs(code: str) -> List[Tuple[int, Dict[str, float]]]:
    """Fonun depodaki varlık dağılımları, eskiden yeniye. Toplu listede olmayan fonda yalnız tek başına istenmiş son günler vardır."""
    _tables()
    out = [(d, json.loads(x)) for d, x in mdb.tuples("SELECT d,data FROM fund_a WHERE code=? ORDER BY d", code)]
    if not out:
        v = cache.read("fon:dag:" + code)
        out = [(x[1], x[2]) for x in (v[0] if v else [])][-1:]
    return out


# --- tek fonun uzun geçmişi ve kartı: ekran bunları beklemez ---------------------------------------------
_runs: Dict[str, Tuple[bool, float, str]] = {}
_turn = threading.Lock()                # aynı anda açılan fonlar sırayla istenir


def card(code: str) -> dict:
    """TEFAS'ın fon kartı ve işlem koşulları; depoda ne varsa."""
    out: dict = {}
    for k in ("bilgi", "kosul"):
        v = cache.read(f"fon:{k}:{code}")
        out.update({a: b for a, b in ((v[0] if v else None) or {}).items() if b is not None})
    return out


def fill(code: str, typ: str) -> Tuple[bool, str]:
    """Beş yıllık fiyatı, fon kartını ve toplu listede yoksa dağılımı arkada getirir; bitince fonun ekranı yenilenir.
    Dönen: (iş sürüyor mu, son deneme olmadıysa nedeni)."""
    sym, now = "FON:" + code, time.time()

    def old(k: str, ttl: float) -> bool:
        v = cache.read(k)
        return not v or now - v[1] > ttl
    get = lambda k, ttl, f: cache.get(k, ttl, f, src="TEFAS", swr=False)
    todo: List[Callable] = []
    if now - bars._state(sym) > 6 * 3600:
        todo.append(lambda: bars.ensure(sym))
    if old("fon:bilgi:" + code, 43200):
        todo.append(lambda: get("fon:bilgi:" + code, 43200, lambda: tefas.info(code)))
    if old("fon:kosul:" + code, 7 * 86400):
        todo.append(lambda: get("fon:kosul:" + code, 7 * 86400, lambda: tefas.profile(code)))
    if not allocs(code) and old("fon:dag:" + code, 43200):
        a, b = tr.ymd(cal.date() - dt.timedelta(days=12)), cal.today()
        todo.append(lambda: get("fon:dag:" + code, 43200, lambda: fetch_alloc(typ, a, b, code)))
    with _lock:
        on, at, why = _runs.get(code) or (False, 0.0, "")
        if on or not todo or os.environ.get("BT_OFFLINE") == "1" or now - at < (150 if why else 600):
            return on, why
        _runs[code] = (True, now, "")

    def go():
        why = ""
        try:
            with _turn:
                for f in todo:
                    try:
                        f()
                    except FetchError as e:
                        why = why or e.message()
                        if e.kind in (errors.RATE, errors.OPEN, errors.BLOCKED):
                            break
        except Exception as e:
            why = f"beklenmeyen hata ({type(e).__name__})"
            log.exception("Fon geçmişi %s", code)
        finally:
            with _lock:
                _runs[code] = (False, time.time(), why)
            bus.publish("fin", {"code": code})
    threading.Thread(target=go, daemon=True, name="fon").start()
    return True, ""


def tops() -> Dict[str, Tuple[str, float]]:
    """Her fonun son dağılımındaki en büyük kalem: {kod: (ad, %)}."""
    ds = alloc_days()
    if not ds:
        return {}
    x = _mem.get("t")
    if not x or x[0] != ds[-1]:
        t = {}
        for k, w in mdb.tuples("SELECT code,data FROM fund_a WHERE d=?", ds[-1]):
            a, q = max(json.loads(w).items(), key=lambda v: v[1])
            t[k] = (ASSETS.get(a, (f"Tanımlanamayan kalem ({a})", 7))[0], q)
        x = _mem["t"] = (ds[-1], t)
    return x[1]


def classes(w: Dict[str, float]) -> List[float]:
    """Varlık kalemleri → 8 sınıfın payı, %."""
    out = [0.0] * len(KIND)
    for a, q in w.items():
        out[ASSETS.get(a, ("", 7))[1]] += q
    return out


def value_day(days: Sequence[int], vals: Sequence, d: int) -> Optional[float]:
    """T tarihli fon fiyatının karşılığı olan piyasa kapanışı: T'den önceki son işlem gününün değeri."""
    i = bisect_left(days, d) - 1
    return vals[i] if i >= 0 and (tr.to_date(d) - tr.to_date(days[i])).days < 15 else None


def value_dates(days: Sequence[int]) -> List[int]:
    """Fiyat günleri → fiyatın dayandığı piyasa kapanışının günleri. Fonu başka varlıkla günlük kıyaslayan her hesap bunu kullanmalı."""
    return [cal.prev_trading_day(d) for d in days]


def _matrix() -> Tuple[List[int], Dict[str, List[Optional[float]]]]:
    """Son 120 iş gününün günlük getirileri, bütün fonlar; bellekte durur."""
    b = board()
    if not b:
        return [], {}
    x = _mem.get("m")
    if not x or x[0] != b["d"]:
        ds = b["days"][-121:]
        at = {d: i for i, d in enumerate(ds)}
        P: Dict[str, List[Optional[float]]] = {}
        for k, d, p in mdb.tuples("SELECT code,d,px FROM fund_d WHERE d>=?", ds[0]):
            i = at.get(d)
            if i is not None:
                P.setdefault(k, [None] * len(ds))[i] = p
        R = {k: [math.log(y / x) if x and y else None for x, y in zip(v, v[1:])] for k, v in P.items() if sum(x is not None for x in v) > len(ds) * 0.8}
        x = _mem["m"] = (b["d"], (ds, R))
    return x[1]


def similar(code: str, pool: Sequence[str], k: int = 12) -> Tuple[List[Tuple[str, float]], str]:
    """En benzer fonlar: (kod, benzerlik) ve ölçü. Fiyatı oynayan fonda günlük getirilerin korelasyonu; para piyasası gibi düz ilerleyenlerde korelasyon anlamsızdır,
    varlık dağılımının örtüşmesi (%) kullanılır."""
    _, R = _matrix()
    y = R.get(code)
    if y is None:
        return [], ""
    s = stats.std([v for v in y if v is not None]) or 0
    if s * math.sqrt(stats.DAYS) > 0.03:
        out = []
        for q in pool:
            x = R.get(q)
            if q == code or x is None:
                continue
            p = [(a, b) for a, b in zip(y, x) if a is not None and b is not None and abs(a) < 0.3 and abs(b) < 0.3]
            r = stats.corr([a for a, _ in p], [b for _, b in p]) if len(p) > 60 else None
            if r is not None:
                out.append((q, r * 100))
        return sorted(out, key=lambda v: -v[1])[:k], "kor"
    ds = alloc_days()
    A = {q: json.loads(x) for q, x in mdb.tuples("SELECT code,data FROM fund_a WHERE d=?", ds[-1])} if ds else {}
    if code not in A:
        return [], ""
    me = A[code]
    out = [(q, sum(min(max(0.0, me.get(a, 0)), max(0.0, w.get(a, 0))) for a in me)) for q in pool for w in [A.get(q)] if q != code and w]
    return sorted(out, key=lambda v: -v[1])[:k], "dag"


def fee_effect(pairs: Sequence[Tuple[float, float]]) -> Optional[Tuple[float, bool]]:
    """(ücret, getiri) çiftlerinin sıra korelasyonu ve sıfırdan ayırt edilip edilemediği. Eksi: ucuz fon daha çok kazandırmış. 15 çiftten azında None."""
    if len(pairs) < 15 or len({a for a, _ in pairs}) < 4:
        return None

    def ranks(v: Sequence[float]) -> List[float]:
        s = sorted(v)
        return [(bisect_left(s, x) + bisect_right(s, x)) / 2 for x in v]
    c = stats.corr(ranks([a for a, _ in pairs]), ranks([b for _, b in pairs]))
    return None if c is None else (c, abs(c) * math.sqrt(len(pairs) - 1) > 1.96)


def reset() -> None:
    """Süreç içi önbelleği boşaltır (testler için)."""
    global _ready
    _ready = False
    _mem.clear()

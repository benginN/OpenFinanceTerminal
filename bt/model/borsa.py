"""Borsalar: hangi ülke, hangi para, hangi saatte açık. Tanımlar config/borsalar.csv dosyasında.

Saat dilimi veritabanı Windows'ta bulunmadığı için yaz saati kuralları burada hesaplanır. Resmî tatiller listelenmez:
o gün işlem olup olmadığını fiyatların tarihi söyler.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import unicodedata
from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core import cal, paths, tr
from ..core.errors import UserError

UTC = dt.timezone.utc
Seans = Tuple[Tuple[dt.time, dt.time], ...]


class Borsa(NamedTuple):
    id: str
    country: str
    name: str
    region: str
    ccy: str
    unit: int                      # kaynak fiyatını ana paraya bölen sayı: Londra peni 100
    off: float                     # standart saatin UTC farkı
    dst: str                       # yaz saati kuralı
    sess: Tuple[Seans, Seans]      # yerel seans; ikincisi New York yaz saatindeyken
    days: Tuple[int, ...]          # 0 pazartesi
    idx: str                       # ana endeks: "W:DAX"
    cnbc: str                      # CNBC ülke eki; "" kapsam dışı, "=" ek yok
    yahoo: Tuple[str, ...]         # Yahoo ekleri, ilki ana pazar
    served: bool                   # Yahoo'da bu borsanın verisi var
    dirs: Tuple[str, ...]
    home: Tuple[str, ...]
    bb: Tuple[str, ...]            # Bloomberg ülke kodları
    alias: Tuple[str, ...]
    ord: int


_all: Dict[str, Borsa] = {}
_suf: Dict[str, str] = {}
_bb: Dict[str, str] = {}


def _times(s: str) -> Seans:
    return tuple(tuple(dt.time(*map(int, x.split(":"))) for x in p.split("-")) for p in s.split(","))      # type: ignore[return-value,arg-type]


def _load() -> None:
    out: Dict[str, Borsa] = {}
    with open(paths.CONFIG / "borsalar.csv", encoding="utf-8") as f:
        for i, r in enumerate(csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";")):
            if len(r) != 16:
                raise ValueError(f"config/borsalar.csv satırı okunamadı: {r}")
            off, _, dst = r[6].partition("/")
            a, _, b = r[7].partition("|")
            d0, d1 = (int(x) - 1 for x in r[8].split("-"))
            days = tuple(range(d0, d1 + 1)) if d0 <= d1 else tuple(range(d0, 7)) + tuple(range(0, d1 + 1))
            out[r[0]] = Borsa(r[0], r[1], r[2], r[3], r[4], int(r[5]), float(off), dst, (_times(a), _times(b or a)), days, r[9], r[10], tuple(r[11].lstrip("-").split()), not r[11].startswith("-"), tuple(r[12].split()),
                              tuple(x.strip() for x in r[13].split(",") if x.strip()), tuple(r[14].split()), tuple(r[15].split()), i)
    _suf.clear()
    _bb.clear()
    for m in out.values():
        for s in m.yahoo:
            _suf.setdefault(s, m.id)
        for s in m.bb:
            _bb.setdefault(s, m.id)
    _all.clear()
    _all.update(out)


def every() -> List[Borsa]:
    if not _all:
        _load()
    return list(_all.values())


def get(id: str) -> Optional[Borsa]:
    if not _all:
        _load()
    return _all.get(id)


def need(id: str) -> Borsa:
    b = get(id)
    if b is None:
        raise UserError(f"“{id}” diye bir borsa yok", 404, "BORS ekranında bütün borsalar var.")
    return b


def by_suffix(s: str) -> Optional[str]:
    """Yahoo eki → borsa: DE → DE, T → JP"""
    every()
    return _suf.get(s.upper())


def by_bloomberg(s: str) -> Optional[str]:
    """Bloomberg ülke kodu → borsa: GY → DE, LN → GB"""
    every()
    return _bb.get(s.upper())


def named(text: str) -> Optional[Borsa]:
    """Ülke, şehir ya da borsa adı: “almanya”, “tokyo”, “nyse”, “São Paulo”, “DE”. Nasdaq bir endeksin de adıdır, onu uyelik.named tanır."""
    t = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", tr.fold(text)))
    if not t:
        return None
    for b in every():
        if t == b.id.lower() or t == re.sub(r"[^a-z0-9]", "", tr.fold(b.country)) or t in b.alias:
            return b
    return None


def of(r: Optional[dict]) -> Optional[Borsa]:
    """Enstrümanın borsası; yabancı fonda kodun ekinden çıkar (grubu borsa kimliği değildir). Hisse ya da fon değilse None."""
    k = (r or {}).get("kind")
    return get("TR") if k == "EQ" else get("US") if k == "US" else get(r.get("grp") or "") or get(by_suffix((r.get("code") or "").rpartition(".")[2]) or "") if r and k == "INT" else None


def by_index(sym: str) -> Optional[Borsa]:
    """Ana endeksi bu olan borsa: W:DAX → Almanya"""
    return next((b for b in every() if b.idx == sym), None)


def of_index(r: dict) -> Optional[Borsa]:
    """Endeksin borsası: ülkenin ana endeksi değilse (Nasdaq 100, MDAX, VIX) aynı paranın ilk borsası. Vadeli endeks neredeyse hep açıktır, borsası yoktur."""
    return by_index(r["sym"]) or next((b for b in every() if b.idx and b.ccy == r["ccy"]), None) if r["kind"] == "W" and r.get("grp") != "Vadeli" else None


# --- saat -----------------------------------------------------------------------------------------------------------
def _nth(y: int, m: int, wd: int, n: int) -> dt.date:
    """Ayın n'inci (−1: sonuncu) haftanın wd günü."""
    if n > 0:
        a = dt.date(y, m, 1)
        return a + dt.timedelta(days=(wd - a.weekday()) % 7 + 7 * (n - 1))
    a = (dt.date(y + m // 12, m % 12 + 1, 1)) - dt.timedelta(days=1)
    return a - dt.timedelta(days=(a.weekday() - wd) % 7)


def _span(rule: str, y: int, off: float) -> Tuple[dt.datetime, dt.datetime]:
    """O yılın yaz saati başlangıcı ve bitişi, UTC. Güney yarımkürede bitiş başlangıçtan öncedir."""
    at = lambda d, h: dt.datetime.combine(d, dt.time(), UTC) + dt.timedelta(hours=h - off)
    if rule == "US":
        return at(_nth(y, 3, 6, 2), 2), at(_nth(y, 11, 6, 1), 1)
    if rule == "EU":                                    # bütün Avrupa aynı anda, 01.00 UTC
        return at(_nth(y, 3, 6, -1), 1 + off), at(_nth(y, 10, 6, -1), 1 + off)
    if rule == "AU":
        return at(_nth(y, 10, 6, 1), 2), at(_nth(y, 4, 6, 1), 2)
    if rule == "NZ":
        return at(_nth(y, 9, 6, -1), 2), at(_nth(y, 4, 6, 1), 2)
    if rule == "CL":                                    # ayın 2'sinden sonraki ilk pazar
        s, e = dt.date(y, 9, 2), dt.date(y, 4, 2)
        return at(s + dt.timedelta(days=(6 - s.weekday()) % 7), 0), at(e + dt.timedelta(days=(6 - e.weekday()) % 7), -1)
    if rule == "EG":
        return at(_nth(y, 4, 4, -1), 0), at(_nth(y, 10, 3, -1), 23)
    if rule == "IL":
        return at(_nth(y, 3, 6, -1) - dt.timedelta(days=2), 2), at(_nth(y, 10, 6, -1), 1)
    raise ValueError(rule)


def summer(rule: str, t: dt.datetime, off: float) -> bool:
    if not rule:
        return False
    a, b = _span(rule, t.astimezone(UTC).year, off)
    return a <= t < b if a < b else not b <= t < a


def zone(b: Borsa, t: Optional[dt.datetime] = None) -> dt.timezone:
    """Borsanın o andaki saat farkı."""
    t = t or cal.now()
    return dt.timezone(dt.timedelta(hours=b.off + summer(b.dst, t, b.off)))


def local(b: Borsa, t: Optional[dt.datetime] = None) -> dt.datetime:
    t = t or cal.now()
    return t.astimezone(zone(b, t))


def day_of(b: Borsa, ts: float) -> int:
    """Unix anının borsadaki günü."""
    return tr.ymd(local(b, tr.an(ts, UTC)))


def sessions(b: Borsa, d: dt.date) -> List[Tuple[dt.datetime, dt.datetime]]:
    """O yerel günün seansları; hafta sonunda boş."""
    if d.weekday() not in b.days:
        return []
    if b.id == "TR":
        if not cal.is_trading_day(d):
            return []
        s: Seans = (cal.session(d),)
    else:
        s = b.sess[1 if summer("US", dt.datetime.combine(d, dt.time(17), UTC), -5) else 0]
    z = zone(b, dt.datetime.combine(d, dt.time(12), dt.timezone(dt.timedelta(hours=b.off))))
    return [(dt.datetime.combine(d, x, z), dt.datetime.combine(d, y, z)) for x, y in s]


ACIK, ARA, ONCE, SONRA, KAPALI = "açık", "öğle arası", "açılmadı", "kapandı", "kapalı"


def state(b: Borsa, t: Optional[dt.datetime] = None) -> Tuple[str, dt.datetime]:
    """(durum, sıradaki değişiklik anı). Tatil bilinmez; hafta sonu "kapalı"dır."""
    t = t or cal.now()
    day = local(b, t).date()
    ss = sessions(b, day)
    st = KAPALI
    if ss:
        if t < ss[0][0]:
            return ONCE, ss[0][0]
        for i, (x, y) in enumerate(ss):
            if x <= t < y:
                return ACIK, y
            if i + 1 < len(ss) and y <= t < ss[i + 1][0]:
                return ARA, ss[i + 1][0]
        st = SONRA
    for i in range(1, 15):
        n = sessions(b, day + dt.timedelta(days=i))
        if n:
            return st, n[0][0]
    return st, t


UZUN = {"US": (dt.time(4), dt.time(20))}          # kaynakların seans dışı işlemi verdiği borsalar: ilk ve son işlemin yerel saati
ONCESI, SONRASI = "pre", "post"                  # seans öncesi, kapanış sonrası


def extended(b: Optional[Borsa], d: dt.date) -> Optional[Tuple[dt.datetime, dt.datetime]]:
    """O yerel günün seans öncesinin başı ve kapanış sonrasının sonu; seans dışı işlemi izlenmeyen borsada ve kapalı günde yoktur."""
    ss = sessions(b, d) if b and b.id in UZUN else []
    return (dt.datetime.combine(d, UZUN[b.id][0], ss[0][0].tzinfo), dt.datetime.combine(d, UZUN[b.id][1], ss[0][0].tzinfo)) if b and ss else None


def off_hours(b: Optional[Borsa], t: Optional[dt.datetime] = None) -> str:
    """O an seans dışı işlem sürüyorsa ONCESI ya da SONRASI, yoksa boş."""
    t = t or cal.now()
    x = extended(b, local(b, t).date()) if b else None
    if not b or not x or not x[0] <= t < x[1]:
        return ""
    return {ONCE: ONCESI, SONRA: SONRASI}.get(state(b, t)[0], "")


def last_close(b: Borsa, t: Optional[dt.datetime] = None, late: int = 25) -> dt.datetime:
    """Kapanışı `late` dakika geride kalmış son seansın kapanış anı (hafta içi varsayımıyla)."""
    t = t or cal.now()
    day = local(b, t).date()
    for i in range(0, 20):
        ss = sessions(b, day - dt.timedelta(days=i))
        if ss and t >= ss[-1][1] + dt.timedelta(minutes=late):
            return ss[-1][1]
    return t


def last_day(b: Borsa, t: Optional[dt.datetime] = None, late: int = 25) -> int:
    """Kapanışı `late` dakika geride kalmış son işlem günü."""
    return tr.ymd(last_close(b, t, late))


# --- kod çevirileri ---------------------------------------------------------------------------------------------------
def cnbc_code(b: Borsa, base: str, suffix: str) -> str:
    """Yahoo kodunun gövdesinden CNBC kodu: 7203 → 7203.T-JP, 0700 → 700-HK, BP → BP.-GB, VOLV-B → VOLV.B-SE. Kapsam dışıysa boş."""
    if not b.cnbc or b.cnbc == "=" or b.id == "TW" and suffix == "TWO" or b.id == "IN" and suffix == "BO":
        return ""
    if b.id == "CN" or b.id == "CA" and suffix == "V":                 # bu ikisini Yahoo yazımıyla eksiksiz tanıyor, ülke ekiyle dörtte birini tanımıyor
        return f"{base}.{suffix}"
    if b.id == "CA":                                                   # imtiyazlı pay: BBD-PC → BBD'C
        base = re.sub(r"-P([A-Z])$", r"'\1", base)
    x = base.replace("-", ".")
    if b.id == "HK":
        x = x.lstrip("0")
    elif b.id == "JP":
        x += ".T"
    elif b.id == "GB" and len(x) == 2 and x.isalpha():
        x += "."
    return f"{x}-{b.cnbc}"

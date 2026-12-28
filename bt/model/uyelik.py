"""Dünya endekslerinin üyeleri. Tanımlar config/dunya_endeks.csv'de; listeler Vikipedi'den ayda bir okunur (jobs/uyelik.py) ve hisse dizinindeki koda eşlenir.

Ağırlıklar yaklaşıktır: sayfada ağırlık yazıyorsa o, yoksa bizim piyasa değerimiz kullanılır. Halka açık pay bilinmediği için şirketin bütünü sayılır; endeksin
tek hisse tavanı varsa uygulanır (uygulanmayınca AEX'te ASML %44 çıkıyordu). Yaklaşımın endeksin gerçek hareketini ne kadar açıkladığı track() ile ölçülür ve ekranda yazar.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
from bisect import bisect_right
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from ..core import cache, cal, errors, paths, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..sources import vikipedi
from . import borsa, inst, quotes, stats, yurtdisi
from .borsa import Borsa

ESKI = 30                            # ay; listenin üstünde yazan gün bundan eskiyse liste kullanılmaz
PAY = 0.85                           # üyelerin en az bu kadarı dizinde bulunmalı; %95'in altı ekranda "eksik" diye yazar


class Endeks(NamedTuple):
    id: str
    name: str
    ms: Tuple[str, ...]              # borsalar
    w: str                           # endeksin kendisi: "W:SPX"; izlenmiyorsa ""
    price: bool                      # fiyat ağırlıklı
    cap: float                       # tek hissenin ağırlık tavanı, yüzde; kuralı yoksa 0
    lo: int
    hi: int
    lang: str
    page: str
    alias: Tuple[str, ...]


_all: Dict[str, Endeks] = {}


def _csv(name: str, n: int) -> List[List[str]]:
    with open(paths.CONFIG / name, encoding="utf-8") as f:
        rows = list(csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";"))
    for r in rows:
        if len(r) != n:
            raise ValueError(f"config/{name} satırı okunamadı: {r}")
    return rows


def every() -> List[Endeks]:
    if not _all:
        _all.update({r[0]: Endeks(r[0], r[1], tuple(r[2].split()), "W:" + r[3] if r[3] else "", r[4] == "fiyat", float(r[5] or 0), int(r[6]), int(r[7]), r[8], r[9], tuple(r[10].split())) for r in _csv("dunya_endeks.csv", 11)})
    return list(_all.values())


def get(id: str) -> Optional[Endeks]:
    every()
    return _all.get(id)


# --- listeyi dizine eşleme ------------------------------------------------------------------------------------------------
_KOD = re.compile(r"[A-Z0-9&][A-Z0-9 .&/_*'-]{0,14}")
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}\d")


class Dizin:
    """Borsaların şirket dizininde kod, ISIN ve adla arama. İki borsaya kayıtlı şirketin kopya satırı da (dup) üyedir."""

    def __init__(self, ms: Tuple[str, ...]):
        self.bs: List[Borsa] = [borsa.need(m) for m in ms]
        self.code: Dict[str, str] = {}
        self.isin: Dict[str, str] = {}
        self.name: Dict[str, str] = {}
        self.key: Dict[str, List[str]] = {}
        self.word: Dict[str, set] = {}                                          # sözcük → adında geçen anahtarlar
        self.vol: Dict[str, float] = {}
        for b in self.bs:
            for sym, code, name, isin, meta, ex in mdb.tuples("""SELECT i.sym,i.code,i.name,i.isin,i.meta,q.extra FROM inst i LEFT JOIN quotes q ON q.sym=i.sym WHERE i.kind=? AND i.grp=? AND i.active=1""", *yurtdisi._grp(b.id)):
                e, sz = json.loads(ex) if ex else {}, (json.loads(meta).get("sz") or 0) if meta else 0
                self.code[code] = sym
                self.name[sym] = yurtdisi.firm(name)
                self.vol[sym] = sz * 1e15 + (e.get("avg_vol") or 0)          # aynı adın birkaç kâğıdından büyüğü, eşitse en çok işlem göreni
                if isin:
                    self.isin.setdefault(isin, sym)
                self.key.setdefault(self.name[sym], []).append(sym)
        for k in self.key:
            for w in k.split():
                self.word.setdefault(w, set()).add(k)
        self.alias = {tr.fold(a): "INT:" + c for m, a, c in _csv("dunya_endeks_ad.csv", 3) if m in ms and mdb.val("SELECT 1 FROM inst WHERE sym=? AND active=1", "INT:" + c)}

    def by_code(self, t: str) -> Optional[str]:
        """Listede yazan kod → sembol. Yazım borsaya göre değişir: BRK-B, BT.A, VOLV B, 5 (0005.HK), ADANIPORTS.BO"""
        t = re.sub(r"^[A-Z]{2,9}\s*:\s*", "", t.strip().upper())
        if not _KOD.fullmatch(t):
            return None
        if tr.fold(t) in self.alias:
            return self.alias[tr.fold(t)]
        head, dot, suf = t.rpartition(".")
        at = borsa.by_suffix(suf) if dot else None
        for b in self.bs:
            if b.id == "US":
                hit = next((self.code[x] for x in (t, t.replace("-", "."), t.replace("/", "."), t.replace(" ", ".")) if x in self.code), None)
                if hit:
                    return hit
                continue
            if at == b.id:
                base = head
            elif len(self.bs) > 1:                                             # eksiz kod hangi borsanın bilinmez
                continue
            else:
                base = t
            if b.id == "HK" and base.isdigit():
                base = base.lstrip("0").zfill(4)
            for x in dict.fromkeys((base, base.replace(" ", "-"), base.replace(".", "-"), base.replace("/", "-"), re.sub(r"[ .*]", "", base))):
                for s in b.yahoo:
                    if f"{x}.{s}" in self.code:
                        return self.code[f"{x}.{s}"]
        if at and at not in ("US", *(b.id for b in self.bs)):                       # eki başka borsayı söyleyen üye: CAC 40'ta MT.AS
            return mdb.val("SELECT sym FROM inst WHERE kind='INT' AND code=? AND active=1", t)
        return None

    def by_name(self, t: str, near: bool = False) -> Optional[str]:
        """Ada göre sembol. near: adın bir parçası da yeter (“Fresenius Medical” → Fresenius Medical Care), tek aday varsa."""
        if tr.fold(t) in self.alias:
            return self.alias[tr.fold(t)]
        k = yurtdisi.firm(re.sub(r"\([^)]*\)", " ", t))
        if len(k) < 2:
            return None
        ss = self.key.get(k)
        if not ss and near and len(k) >= 4:
            w = set(k.split())
            wide = set.intersection(*(self.word.get(x, set()) for x in w))       # yazılan adı içeren daha uzun adlar
            tight = {n for x in w for n in self.word.get(x, ()) if len(n) >= 4 and set(n.split()) < w}
            pick = wide if len(wide) == 1 else tight if len(tight) == 1 and not wide else set()
            ss = self.key[next(iter(pick))] if pick else None
        return max(ss, key=lambda s: (self.vol.get(s, 0), -len(s))) if ss else None


class Liste(NamedTuple):
    syms: List[str]
    miss: List[str]                  # dizinde bulunamayanlar, listede yazdığı gibi
    w: Dict[str, float]              # sayfada yazan ağırlıklar, yüzde; yazmayan üye yoktur
    on: int                          # listenin günü; yazmıyorsa 0
    up: int                          # üst bölümde yazan son tarih
    clash: List[str]                 # kodu bir şirketi, adı başka şirketi gösteren satırlar
    word: Dict[str, str]             # satırlarda yazanlar → sembol; aynı sayfadaki ikinci tabloyu (en büyük on üye) okumak için


_AGIR = re.compile(r"gewicht|weigh|poids|peso|比重|权重|權重|vekt|vikt|paino|weging|ウエ|構成比", re.I)


def _say(s: str) -> Optional[float]:
    s = s.replace("%", "").strip()
    return tr.num_tr(s) if "," in s else tr.num(s)


def match(t: vikipedi.Table, D: Dizin) -> Liste:
    """Tablonun satırlarını dizine eşler. Sütun adlarına ve sırasına bakılmaz: hücreleri dizinde en çok bulunan, satırındaki adla da tutan sütun kod
    sütunudur. Kodu dizinde olmayan satır ISIN'le, o da yoksa adla aranır. Kod sütunu yoksa ya da ada göre daha çok üye bulunuyorsa yalnız ada bakılır."""
    cols = range(max((len(r) for r in t.rows), default=0))
    W = [[vikipedi.words(r[c].raw) if c < len(r) and r[c] else [] for c in cols] for r in t.rows]
    if not W:
        return Liste([], [], {}, 0, 0, [], {})
    keys = [[{w for x in ws for w in yurtdisi.firm(x).split() if len(w) > 2} for ws in r] for r in W]
    tut = lambda s, i, c: any(set(D.name.get(s, "").split()) & k for j, k in enumerate(keys[i]) if j != c)
    code = [[next((s for x in ws for y in ([x] if len(x) < 16 else []) + x.split()[:1] for s in [D.by_code(y)] if s), None) for ws in r] for r in W]
    name = [[next((s for x in ws for s in [D.by_name(x)] if s), None) for ws in r] for r in W]
    n = range(len(W))
    kc = max(cols, key=lambda c: len({code[i][c] for i in n if code[i][c]}) + sum(tut(code[i][c], i, c) for i in n if code[i][c]))
    ac = max(cols, key=lambda c: len({name[i][c] for i in n if name[i][c]}))
    one = lambda c, i: (W[i][c] or [""])[0]
    kod = lambda i: any(re.fullmatch(r"[A-Z0-9][A-Z0-9 .&/-]{0,14}", x) or re.match(r"\d{4,6}\b", x) for x in W[i][kc])
    ad = lambda i: name[i][ac] or next((s for x in W[i][ac] for s in [D.by_name(x, True)] if s), None)

    def by_code() -> tuple:
        got, miss, clash = [], [], []
        for i in n:
            if not kod(i):                                                   # ara başlık, ara toplam
                continue
            s = code[i][kc] or next((D.isin[x] for ws in W[i] for x in ws if _ISIN.fullmatch(x) and x in D.isin), None) or ad(i)
            if s and name[i][ac] and s != name[i][ac] and len(D.name.get(name[i][ac], "")) > 3 and not tut(s, i, kc):
                clash.append(f"{one(kc, i)} {one(ac, i)}: {s}, {name[i][ac]}")
                s = name[i][ac]
            if s:
                got.append((s, i))
            else:
                miss.append(" ".join(dict.fromkeys(x for x in (one(kc, i), one(ac, i)) if x)))
        return got, miss, clash

    def by_name() -> tuple:
        xs = [(ad(i), i) for i in n if W[i][ac]]
        return [x for x in xs if x[0]], [one(ac, i) for s, i in xs if not s], []
    a, b = by_code(), by_name()
    got, miss, clash = b if len({s for s, _ in b[0]}) > len({s for s, _ in a[0]}) else a
    wc = next((c for c, h in enumerate(t.head) if _AGIR.search(h)), -1)
    w: Dict[str, float] = {}
    for s, i in got:
        w[s] = w.get(s, 0) + (_say(one(wc, i)) or 0 if wc >= 0 else 0)
    pub = {s: v for s, v in w.items() if v > 0}
    ok = 5 <= len(pub) and 15 < sum(pub.values()) < 110 and all(v >= 0 for v in w.values())
    word: Dict[str, str] = {}
    for s, i in got:
        for x in {tr.fold(x) for ws in W[i] for x in ws if len(x) > 1}:
            word[x] = s if word.get(x, s) == s else ""                       # sektör adı gibi birden çok satırda geçen yazı kimseyi göstermez
    return Liste(list(w), miss, pub if ok else {}, t.on, t.up, clash, {x: s for x, s in word.items() if s})


def candidates(text: str) -> List[vikipedi.Table]:
    """Üye tablosu olabilecekler: her tablo ve başlığı aynı olan tabloların birleşimi (Nikkei: sektör başına bir tablo; HS Tech: üç sütuna bölünmüş maddeler)."""
    ts = [t for t in vikipedi.tables(text) if t.rows]
    g: Dict[tuple, List[vikipedi.Table]] = {}
    for t in ts:
        g.setdefault(tuple(t.head) or (t.sec,), []).append(t)
    return ts + [xs[0]._replace(rows=[r for x in xs for r in x.rows], on=max(x.on for x in xs), up=max(x.up for x in xs)) for xs in g.values() if len(xs) > 1]


def months(d: int) -> int:
    """O günden bugüne ay sayısı; günü ya da ayı yazmayan tarihte (20260900, 20260000) en eski gün esas."""
    t = cal.date()
    return (t.year - d // 10000) * 12 + t.month - (d // 100 % 100 or 1)


def read(ix: Endeks, page: dict, D: Optional[Dizin] = None) -> dict:
    """Sayfadan üye listesi. Beklenene uymayan liste için FetchError: çağıran eldekini korur. CONTRACT sayfa bozuk ya da biçimi değişmiş, EMPTY sayfa
    sağlam ama listesi işe yaramıyor (eski, ya da üyeleri dizinde yok). D: aynı borsaların birkaç endeksi art arda okunurken dizin bir kez kurulsun diye."""
    bad = lambda why, kind=errors.CONTRACT: FetchError(kind, f"{ix.name}: {why}", source="Vikipedi")
    D = D or Dizin(ix.ms)
    best, most, small = None, 0, []
    for t in candidates(page["text"]):
        if not 0.5 * ix.lo <= len(t.rows) <= 1.5 * ix.hi:
            if 5 <= len(t.rows) < 0.5 * ix.lo and any(_AGIR.search(h) for h in t.head):
                small.append(t)
            continue
        r = match(t, D)
        n = len(r.syms) + len(r.miss)
        most = max(most, len(r.syms))
        if ix.lo <= n <= ix.hi and (best is None or len(r.syms) > len(best.syms)):
            best = r
    if best is None or len(best.syms) < 0.5 * ix.lo:
        raise bad(f"sayfada beklenen üye tablosu bulunamadı ({ix.lo}–{ix.hi} üye aranıyor, dizinde bulunan en çok {most})")
    n = len(best.syms) + len(best.miss)
    if len(best.syms) < PAY * n:
        raise bad(f"{n} üyenin yalnız {len(best.syms)} tanesi dizinde bulundu", errors.EMPTY)
    if best.on and months(best.on) > ESKI:
        raise bad(f"kaynaktaki liste {label(best.on)} tarihli, {ESKI} aydan eski", errors.EMPTY)
    on = best.on or (best.up if best.up and months(best.up) <= 12 else 0)              # üst bölümdeki tarih endeksin kuruluşu da olabilir; yalnız yeniyse listenin günüdür
    w, won = best.w if sum(best.w.values()) > 90 and len(best.w) >= 0.8 * len(best.syms) else {}, on
    if not w:                                                                         # üye tablosunda ağırlık yok; “en büyük on üye” tablosu varsa ondan (Nikkei)
        own, D.alias = D.alias, {**D.alias, **best.word}
        top = [r for t in small if t.on and months(t.on) <= 12 for r in [match(t, D)] if len(r.w) == len(r.syms) and not r.miss and set(r.w) <= set(best.syms)]
        D.alias = own
        r = max(top, key=lambda x: (x.on, len(x.w)), default=None)
        w, won = (r.w, r.on) if r else ({}, 0)
    return {"s": best.syms, "w": w, "won": won, "on": on, "miss": best.miss, "n": n, "lang": ix.lang, "title": page["title"], "rev": page["rev"], "at": tr.ymd(page["at"][:10])}


def label(d: int) -> str:
    """20260922 → 22 Eylül 2026; gün yoksa Eylül 2026; ay yoksa 2026"""
    return str(d // 10000) if not d // 100 % 100 else tr.month(d // 100) if not d % 100 else tr.day(d)


# --- depo ---------------------------------------------------------------------------------------------------------------------
def put(ix: Endeks, new: dict) -> str:
    """Listeyi yazar; giren ve çıkan üyeler kendi görüşümüzün günüyle saklanır. Eldekine hiç benzemeyen liste yazılmaz."""
    was = store().get(ix.id)
    add = drop = ()
    if was:
        a, b = set(was["s"]), set(new["s"])
        if len(a & b) < 0.7 * len(a):
            raise FetchError(errors.CONTRACT, f"{ix.name}: gelen liste eldekinden çok farklı ({len(a & b)} / {len(a)} üye aynı)", source="Vikipedi")
        add, drop = sorted(b - a), sorted(a - b)
        new["chg"] = ([[cal.today(), x, 1] for x in add] + [[cal.today(), x, 0] for x in drop] + was.get("chg", []))[:200]
    cache.write("uye:" + ix.id, new, src="Vikipedi", as_of=str(new["on"] or new["at"]))
    return f"{len(new['s'])} üye" + (f", {len(add)} giren, {len(drop)} çıkan" if add or drop else "")


_mem: Tuple[tuple, Dict[str, dict], Dict[str, List[str]]] = ((), {}, {})


def store() -> Dict[str, dict]:
    """{endeks: kayıt}: s üyeler, w sayfadaki ağırlıklar, on listenin günü, at sayfanın sürüm günü, miss eşlenmeyenler, chg değişiklikler"""
    global _mem
    tag = tuple(mdb.tuples("SELECT k,fetched FROM kv WHERE k>='uye:' AND k<'uye;'"))
    if tag != _mem[0]:
        got = {k[4:]: v[0] for k, _ in tag for v in [cache.read(k)] if v and get(k[4:])}
        by: Dict[str, List[str]] = {}
        for ix in every():
            for x in got.get(ix.id, {}).get("s", ()):
                by.setdefault(x, []).append(ix.id)
        _mem = (tag, got, by)
    return _mem[1]


def indexes(m: str = "") -> List[Endeks]:
    """Üye listesi elde olan endeksler; m verilirse o borsanınkiler, sayfadaki sırayla."""
    got = store()
    return [ix for ix in every() if ix.id in got and (not m or m in ix.ms)]


def members(id: str) -> List[str]:
    return store().get(id, {}).get("s", [])


def info(id: str) -> dict:
    return store().get(id, {})


def caution(id: str) -> str:
    """Listenin okura söylenmesi gereken eksiği; yoksa boş"""
    ix, z = get(id), info(id)
    if not ix or not z:
        return ""
    old = f"üye listesi {label(z['on'])} tarihli, sonradan giren ve çıkanlar eksik olabilir" if z["on"] and months(z["on"]) > 12 else ""
    few = f"{z['n']} üyenin {len(z['miss'])} tanesi şirket dizininde yok, hesaplara girmiyor" if len(z["s"]) < 0.95 * z["n"] else ""
    return f"{ix.name}: " + "; ".join(x for x in (old, few) if x) + "." if old or few else ""


TUR = "uyelik.tur"                   # {endeks: son denemenin sonucu}, jobs/uyelik.py yazar


def why_not(ix: Endeks) -> str:
    """Listesi elde olmayan endeksin nedeni"""
    v = cache.read(TUR)
    m = (v[0].get(ix.id) or {}).get("msg", "") if v else ""
    return m.partition(": ")[2] or "Üye listeleri ilk açılıştan sonra birkaç dakika içinde iner; ilerleme `SRC` ekranında."


def named(text: str) -> Optional[Endeks]:
    """Komutta yazılan endeks: SP500, S&P 500, NASDAQ-100, NIKKEI, W:DAX"""
    t = re.sub(r"[^a-z0-9]", "", tr.fold(re.sub(r"^W:", "", text.strip(), flags=re.I)))
    return next((ix for ix in every() if t and (t in ix.alias or t == ix.id.lower() or t == ix.w[2:].lower() or t == re.sub(r"[^a-z0-9]", "", tr.fold(ix.name)))), None)


def by_sym(sym: str) -> Optional[Endeks]:
    """W:SPX → S&P 500; listesi yoksa None"""
    return next((ix for ix in indexes() if ix.w == sym), None)


_ikiz: Dict[str, Set[str]] = {}


def of(sym: str) -> List[Endeks]:
    """Hissenin girdiği endeksler. Şirketin öteki borsadaki satırı da sayılır: AIR.PA sayfasında DAX (AIR.DE), SAP'nin ABD'deki kâğıdında DAX."""
    if not _ikiz:
        for c, a in yurtdisi._twins().items():
            _ikiz.setdefault(a, {a}).add(c)
        for ss in list(_ikiz.values()):
            for c in ss:
                _ikiz[c] = ss
    r = inst.get(sym) or {}
    home = (r.get("meta") or {}).get("home") or ""
    codes = {x for c in (sym.partition(":")[2], home.partition(":")[2]) if c for x in _ikiz.get(c, {c})}
    store()
    ids = {i for c in codes for k in ("INT:", "US:") for i in _mem[2].get(k + c, ())}
    return [ix for ix in every() if ix.id in ids]


# --- ağırlık --------------------------------------------------------------------------------------------------------------------
def market_of(sym: str) -> str:
    return "US" if sym.startswith("US:") else borsa.by_suffix(sym.rpartition(".")[2]) or ""


def rows(id: str) -> Tuple[int, Dict[str, dict], int]:
    """Üyelerin son hali: (gün, {kod: alanlar}, fiyatı elde olmayan üye sayısı). Alanlar yurtdisi.snap ile aynıdır. Üyeleri birkaç borsada olan endekste
    gün, üyelerin en az onda birinin işlem gördüğü son gündür; o gün kapalı olan borsanın hisseleri değişmemiştir (shut), fiyatı henüz gelmemiş olanınki bilinmez."""
    by: Dict[str, List[str]] = {}
    ms = members(id)
    for x in ms:
        by.setdefault(market_of(x), []).append(x.partition(":")[2])
    got = [(m, *yurtdisi.snap(m), cs) for m, cs in by.items() if borsa.get(m)]
    day = max((d for _, d, _, cs in got if len(cs) >= 0.1 * len(ms)), default=0)
    out: Dict[str, dict] = {}
    for m, d, sn, cs in got:
        have = {c: sn[c] for c in cs if c in sn}
        if d < day:
            shut = _shut(borsa.need(m), day, list(have))
            have = {c: dict(x, pct=0.0 if shut else None, shut=1) for c, x in have.items()}
        out.update(have)
    return day, out, len(ms) - len(out)


def _shut(b: Borsa, day: int, codes: List[str]) -> bool:
    """O gün kapanıştan sonra sorulan fiyatlar daha eski bir günün mü? Öyleyse borsa o gün kapalıydı."""
    ss = [("US:" if b.id == "US" else "INT:") + c for c in codes[:20]]
    at = mdb.val(f"SELECT MIN(fetched) FROM quotes WHERE sym IN ({','.join('?' * len(ss))})", *ss) if ss else None
    return bool(at) and borsa.last_day(b, dt.datetime.fromtimestamp(at, dt.timezone.utc)) >= day


def _pre(id: str) -> str:
    return "US:" if (get(id) or every()[0]).ms[0] == "US" else "INT:"


def caps(id: str, sn: Dict[str, dict]) -> Dict[str, float]:
    """Piyasa değerleri. Kopya satırınki asıl borsasından, kurla; kaynak şirketin toplamını her pay grubuna yazdığı için aynı endeksteki gruplar paylaşır (GOOGL, GOOG)."""
    out: Dict[str, float] = {}
    for c, x in sn.items():
        v = x.get("mcap")
        if not v and x.get("dup"):
            h = (inst.get(_pre(id) + c) or {}).get("meta", {}).get("home") or ""
            a, b = borsa.get(market_of(h) if h else ""), borsa.get(market_of(_pre(id) + c))
            y = yurtdisi.snap(a.id)[1].get(h.partition(":")[2]) if a and b else None
            k = 1.0 if not a or not b or a.ccy == b.ccy else yurtdisi._fx(a.ccy, b.ccy)
            v = y["mcap"] * k if y and y.get("mcap") and k else None
        if v:
            out[c] = v
    g: Dict[str, List[str]] = {}
    for c in out:
        g.setdefault(yurtdisi.firm(str(sn[c].get("name") or c)), []).append(c)
    for cs in g.values():
        if len(cs) > 1 and max(out[c] for c in cs) < 1.35 * min(out[c] for c in cs):
            for c in cs:
                out[c] /= len(cs)
    return out


def _closes(id: str, codes: List[str]) -> Dict[str, tuple]:
    """Üyelerin saklanan kapanışları: {kod: (1 Ocak 2000'den gün sayısı, kapanış)}"""
    out = {}
    for i in range(0, len(codes), 500):
        part = [_pre(id) + c for c in codes[i:i + 500]]
        for code, d, c in mdb.tuples(f"SELECT i.code,w.d,w.c FROM wser w JOIN inst i ON i.id=w.inst WHERE w.d IS NOT NULL AND i.sym IN ({','.join('?' * len(part))})", *part):
            out[code] = yurtdisi._unpack(d, c)
    return out


def _nth(d: int) -> int:
    """Saklanan kapanışların gün sayısı; günü yazmayan tarihte ayın ortası"""
    return tr.to_date(d if d % 100 else d + 15).toordinal() - yurtdisi._ORG


def _at(s: tuple, n: int) -> Optional[float]:
    """n gününde geçerli kapanış; bir haftadan eskiyse None"""
    j = bisect_right(s[0], n) - 1
    return s[1][j] if j >= 0 and n - s[0][j] <= 7 else None


SAYFA, DEGER, FIYAT = "sayfa", "değer", "fiyat"


class Agirlik(NamedTuple):
    d: int
    w: Dict[str, float]              # {kod: yüzde}, son fiyatlarla
    how: str                         # SAYFA | DEGER | FIYAT
    sn: Dict[str, dict]
    miss: int                        # fiyatı ya da değeri bilinmediği için ağırlığı olmayan üye


_agir: Dict[str, tuple] = {}


def _capped(w: Dict[str, float], top: float) -> Dict[str, float]:
    """Yüzde ağırlıklar; tavanı aşanın fazlası ötekilere ağırlıkları oranında dağılır."""
    tot = sum(w.values()) or 1
    w = {c: v / tot * 100 for c, v in w.items()}
    if not top or top * len(w) < 105:
        return w
    on: Set[str] = set()
    while True:
        new = {c for c, v in w.items() if c not in on and v > top + 1e-9}
        if not new:
            return w
        on |= new
        rest = sum(v for c, v in w.items() if c not in on)
        k = (100 - top * len(on)) / rest if rest else 0
        w = {c: top if c in on else v * k for c, v in w.items()}


def _level(ix: Endeks, d: int) -> Optional[float]:
    """Endeksin o günkü (ya da öncesindeki son) kapanışı"""
    i = inst.iid(ix.w) if ix.w else None
    return mdb.val("SELECT c FROM bars WHERE inst=? AND d<=? AND c IS NOT NULL ORDER BY d DESC LIMIT 1", i, d) if i else None


def _paged(ix: Endeks, z: dict, d: int, sn: Dict[str, dict]) -> Tuple[Dict[str, float], float]:
    """Sayfadaki ağırlıklar yazıldığı günden bugüne fiyatla taşınmış, ve toplamları. Üyelerin geçmişi inmemişse yazıldığı gibi."""
    pub = {c: v for x, v in (z.get("w") or {}).items() for c in [x.partition(":")[2]] if c in sn}
    have, on = sum(pub.values()), z.get("won") or 0
    if pub and on // 100 % 100:
        on = on if on % 100 else on + 15
        k = {c: sn[c]["px"] / p for c, s in _closes(ix.id, list(pub)).items() for p in [_at(s, _nth(on))] if p}
        part = sum(pub[c] for c in k)
        a, b = _level(ix, on), _level(ix, d)
        if part > 0.8 * have and a and b:
            mean = sum(pub[c] * v for c, v in k.items()) / part
            pub = {c: v * k.get(c, mean) * a / b for c, v in pub.items()}
            have = sum(pub.values())
    return pub, have


def weights(id: str) -> Agirlik:
    """Üyelerin yaklaşık ağırlığı: fiyat ağırlıklı endekste fiyat, ötekilerde piyasa değeri, endeksin tavanı varsa uygulanmış. Sayfada bütün ağırlıklar yazıyorsa o;
    ama son 60 seansta endeksi belirgin biçimde kötü izliyorsa (MDAX sayfasında halka açık olmayan paylar da sayılmış) yine bizimki. Sayfada yalnız en büyükler
    yazıyorsa onlar öyle, kalan pay ötekilere dağıtılır."""
    ix, z = get(id), info(id)
    d, sn, gone = rows(id)
    tag = (d, z.get("rev"), tuple(x["px"] for x in sn.values()))
    if id in _agir and _agir[id][0] == tag:
        return _agir[id][1]
    make = lambda w, how: Agirlik(d, w, how, sn, gone + len(sn) - len(w))
    a = make({}, DEGER)
    if ix and sn:
        raw, how = ({c: x["px"] for c, x in sn.items()}, FIYAT) if ix.price else (caps(id, sn), DEGER)
        a = make(_capped(raw, ix.cap), how) if raw else a
        pub, have = _paged(ix, z, d, sn)
        if len(pub) >= 0.8 * len(sn):
            base = sum(raw.get(c, 0) for c in pub)                                       # ağırlığı yazılmamış yeni üyeye değerinden pay
            pub.update({c: v * have / base for c, v in raw.items() if c not in pub} if base else {})
            b = make(_capped(pub, ix.cap if max(pub.values()) > 1.3 * ix.cap else 0), SAYFA)
            ta, tb = track(id, a=a), track(id, a=b)
            a = a if ta and tb and ta["mae"] < 0.9 * tb["mae"] else b
        elif pub and have < 95:                                                       # listeye girmeyenin payı listenin sonuncusundan büyük olamaz
            k = 1 - have / 100
            a = make({**pub, **{c: v * k for c, v in _capped({c: v for c, v in raw.items() if c not in pub}, min(pub.values()) / k).items()}}, how)
    _agir[id] = (tag, a)
    return a


# --- endeksi ne oynattı --------------------------------------------------------------------------------------------------------------
def moves(id: str, k: str = "pct") -> dict:
    """Üyelerin endekse katkısı, yüzde puan: {d, rows, calc (toplamı), how, n (fiyatı bilinen), miss}. k: gün ya da snap'teki dönem getirisi.
    Ağırlık dönemin başındaki değerdir (BIST'in IMOV ekranındaki gibi)."""
    a = weights(id)
    xs = [(c, w, a.sn[c][k]) for c, w in a.w.items() if a.sn[c].get(k) is not None and a.sn[c][k] > -99]
    base = sum(w / (1 + r / 100) for _, w, r in xs)
    out = [{"sym": _pre(id) + c, "code": c, "name": a.sn[c].get("name"), "sector": a.sn[c].get("sector") or "Sınıflanmamış", "w": w, "chg": r, "pp": (w - w / (1 + r / 100)) / base * 100} for c, w, r in xs]
    return {"d": a.d, "rows": sorted(out, key=lambda x: -x["pp"]), "calc": sum(x["pp"] for x in out) if out else None, "how": a.how, "n": len(out), "miss": len(members(id)) - len(out)}


def _calm(p: List[Optional[float]]) -> List[Optional[float]]:
    """Bir günlük bozuk kapanışı (ertesi gün geri dönen %20 üstü sıçrama) boşaltır; kaynakta oluyor."""
    bad = {j for j in range(1, len(p) - 1) for x, y, z in [p[j - 1:j + 2]] if x and y and z and abs(y / x - 1) > max(0.2, 2 * abs(z / x - 1))}
    return [None if j in bad else x for j, x in enumerate(p)]


def actual(id: str, d: int) -> Tuple[Optional[float], Optional[float]]:
    """Endeksin d günündeki gerçek değişimi (yüzde) ve bir önceki kapanışı; o günün değeri yoksa ya da endeks izlenmiyorsa (None, None)"""
    ix = get(id)
    if not ix or not ix.w or not inst.get(ix.w):
        return None, None
    q = quotes.get(ix.w)
    if q["d"] == d and q["pct"] is not None:
        return q["pct"], q["px"] / (1 + q["pct"] / 100)
    v = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d<=? AND c IS NOT NULL ORDER BY d DESC LIMIT 2", inst.iid(ix.w), d)
    return ((v[0][1] / v[1][1] - 1) * 100, v[1][1]) if len(v) == 2 and v[0][0] == d else (None, None)


_gen: Dict[str, tuple] = {}


def breadth(id: str) -> Optional[dict]:
    """Üyelerin genişliği, bir yıllık kapanışlardan; alanlar yurtdisi.breadth ile aynıdır. son: son günün yükselen ve düşen sayısı, endeks sayfasındaki gibi
    kotasyondan (temettü günü kapanış düşerken kotasyonun değişimi artı olabilir). Üyelerin çoğunun geçmişi inmemişse None."""
    ms = get(id).ms if get(id) else ()                                                                      # type: ignore[union-attr]
    tag = (info(id).get("rev"), tuple(mdb.val("SELECT fetched FROM kv WHERE k=?", "wbrd:" + m, default=0) for m in ms))
    if id not in _gen or _gen[id][0] != tag:
        codes = [x.partition(":")[2] for x in members(id)]
        G = yurtdisi.align(_closes(id, codes))
        _gen[id] = (tag, yurtdisi.breadth("", G) if len(G.C) >= 0.8 * len(codes) and len(G.days) >= 60 else None)
    P = _gen[id][1]
    if not P:
        return None
    d, sn, _ = rows(id)
    v = [x["pct"] for x in sn.values() if x["pct"] is not None] if d == P["d"][-1] else []
    return dict(P, son=(sum(x > 0 for x in v), sum(x < 0 for x in v)) if v else (P["up"][-1], P["dn"][-1]))


def track(id: str, n: int = 60, a: Optional[Agirlik] = None) -> Optional[dict]:
    """Yaklaşımın sınavı: son n seansta üyelerden hesaplanan günlük değişim ile endeksin gerçek değişimi. ex: hareketin açıklanan payı (R²), yüzde;
    mae: günlük ortalama sapma, puan. Endeksin ya da üyelerin geçmişi yoksa None."""
    ix = get(id)
    i = inst.iid(ix.w) if ix and ix.w else None
    a = a or weights(id)
    if not i or not a.w:
        return None
    ser = _closes(id, list(a.w))
    if sum(a.w[c] for c in ser) < 80:
        return None
    q = mdb.tuples("SELECT d,c FROM (SELECT d,c FROM bars WHERE inst=? AND c IS NOT NULL AND d<=? ORDER BY d DESC LIMIT ?) ORDER BY d", i, a.d, n + 1)
    end = max(s[0][-1] for s in ser.values())
    q = [(d, c) for d, c in q if _nth(d) <= end]
    P = {c: _calm([_at(s, _nth(d)) for d, _ in q]) for c, s in ser.items()}
    ds, calc, real = [], [], []
    for j in range(1, len(q)):
        xs = [(a.w[c] / a.sn[c]["px"], p[j - 1], p[j]) for c, p in P.items() if p[j - 1] and p[j] and 0.4 < p[j] / p[j - 1] < 2.5]      # bölünme düzeltilmemiş olabilir
        u = sum(k * x for k, x, _ in xs)
        if u:
            ds.append(q[j][0])
            calc.append((sum(k * y for k, _, y in xs) / u - 1) * 100)
            real.append((q[j][1] / q[j - 1][1] - 1) * 100)
    if len(ds) < 20:
        return None
    m = stats.mean(real)
    tot = sum((x - m) ** 2 for x in real)
    return {"d": ds, "calc": calc, "real": real, "ex": max(0.0, 1 - sum((x - y) ** 2 for x, y in zip(calc, real)) / tot) * 100 if tot else None, "mae": sum(abs(x - y) for x, y in zip(calc, real)) / len(ds)}

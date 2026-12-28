"""Tarama geçmişte işe yarar mıydı? Süzgeç her ay ya da çeyrek o gün bilinen veriyle yeniden uygulanır, çıkan liste eşit paylarla tutulur.

1. Geçmiş tablo (kur): borsadan çıkanlar dahil her payın, her ay sonunda o günün fiyatı ve o gün açıklanmış son mali tablosuyla hesaplanmış alanları.
   Hesap taramanınkiyle aynı işlevlerdir (market.technicals, metrics.ratios, market._scores): bugün için EQS ile aynı sayıyı verir.
2. Sınama (sina): seçim dönemin son kapanışıyla yapılır, alım ertesi işlem gününün kapanışındandır, satış bir sonraki seçimin ertesi günüdür.
3. Dünya (dunya): geçmişteki üyeler ve o gün bilinen tablolar elde olmadığı için yalnız fiyata bakan ölçütler, bugünkü endeks üyeleriyle.
"""
from __future__ import annotations

import hashlib
import random
import threading
import time
import zlib
from array import array
from bisect import bisect_left, bisect_right
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..sources import yahoo
from . import bars, borsa, ca, fin, fin_tpl, inst, market, metrics, screen, series, stats, strat, surum, ta, uyelik, yurtdisi

BIT = "sina:"
ILK = 252                                                    # bir yıllık geçmişi olan ilk ay sonundan başlar
BAYAT = 400                                                  # dönem sonu bundan (gün) eski tablo artık bilinen son tablo sayılmaz
TARIHLI = {"XU100": "H", "XU030": "O"}                       # bültenin gün gün üyelik verdiği endeksler
CODE = hashlib.sha1(b"".join(Path(m.__file__).read_bytes() for m in (market, metrics, ca, fin, fin_tpl, stats, ta)) + Path(__file__).read_bytes().split(b"\n# === 2.")[0]).hexdigest()[:10]
PUAN = tuple(market.SCORE) + ("score",)
YOK = {"yab": "Yabancı payının geçmişi elde bir yıldan kısa", "yab_w": "Yabancı payının geçmişi elde bir yıldan kısa", "yab_m": "Yabancı payının geçmişi elde bir yıldan kısa",
       "tp": "Hedef fiyatların geçmişi yok; kaynak yalnız bugünkünü veriyor", "tp_up": "Hedef fiyatların geçmişi yok; kaynak yalnız bugünkünü veriyor"}
FIYAT = ("px", "pct", "w1", "m1", "m3", "m6", "ytd", "y1", "y3", "y5", "rs3", "sma20", "sma50", "sma100", "sma200", "rsi", "macd", "gc", "hi52", "lo52", "rng52", "streak", "vol60", "vol250", "beta", "corr")      # yalnız kapanışlardan
TERS = {"vol60", "vol250", "beta", "atr", "corr", "ss20"}    # azı iyi sayılan teknik alanlar; oranlarınki metrics.CAT'te


def alanlar() -> List[str]:
    return [k for k in list(market.TECH) + list(metrics.CAT) if k not in YOK]


# === 1. geçmiş tablo ===============================================================================================
def bildirimler() -> Dict[Tuple[str, int], int]:
    """(kod, dönem) → raporun KAP'ta ilk yayımlandığı gün. Arşivin yetişmediği eski dönemlerde yoktur."""
    q = "SELECT s.code,CAST(k.year AS INT),CAST(k.period AS INT),MIN(k.d) FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE k.cls='FR' AND k.subject='Finansal Rapor' AND CAST(k.year AS INT)>0 AND CAST(k.period AS INT) BETWEEN 1 AND 4 GROUP BY 1,2,3"
    return {(c, y * 100 + n * 3): d for c, y, n, d in mdb.tuples(q)}


def bilinen(f: fin.Fin, kap: Dict[Tuple[str, int], int]) -> List[Tuple[int, int]]:
    """[(raporun bilindiği gün, dönem)], eskiden yeniye: açıklama günü eldeyse o, değilse yasal son gün."""
    c = inst.main_class(f.code)
    return sorted((kap.get((c, p)) or metrics.known(p, f.off, f.grp), p) for p in f.periods)


def son_rapor(f: fin.Fin, rep: List[Tuple[int, int]], d: int) -> int:
    """d günü bilinen en yeni dönem; yoksa ya da çok eskiyse 0"""
    p = max((q for k, q in rep if k <= d), default=0)
    return p if p and (tr.to_date(d) - tr.to_date(f.real(p) * 100 + 28)).days <= BAYAT else 0


class _Pay:
    """Bir payın ortak takvimdeki fiyatları (işlem görmediği gün boş) ve günden bağımsız verisi."""

    def __init__(self, x: strat.Cross, code: str, kap: Dict[Tuple[str, int], int], since: int):
        n, r = x.n, inst.get("EQ:" + code) or {}
        self.raw: List[Optional[float]] = [None] * n
        h, l, v = [None] * n, [None] * n, [None] * n
        for d, a, b, c, w in mdb.tuples("SELECT d,h,l,c,val FROM bars WHERE inst=? ORDER BY d", r.get("id")):
            k = x.pos.get(d)
            if k is not None:
                self.raw[k], h[k], l[k], v[k] = c, a, b, w
        s, t = ca.cumulative(code, x.days, "split"), ca.cumulative(code, x.days, "all")
        mul = lambda q, k: list(q) if k is None else [None if a is None else a * b for a, b in zip(q, k)]
        self.C, self.T, self.H, self.L, self.V = mul(self.raw, s), mul(self.raw, t), mul(h, s), mul(l, s), v
        for c, d, pct in x.odd:                              # kaydı eksik bölünme: strat.Cross ile aynı düzeltme
            if c == code:
                j = x.pos[d]
                for q in (self.C, self.T, self.H, self.L):
                    q[:j] = [None if a is None else a * (1 + pct / 100) for a in q[:j]]
        self.own = [i for i, a in enumerate(self.raw) if a is not None]
        self.od, self.ot = [x.days[i] for i in self.own], [self.T[i] for i in self.own]
        try:
            self.f: Optional[fin.Fin] = fin.load(code, 60, fetch=False)
        except (UserError, FetchError):
            self.f = None
        self.rep = bilinen(self.f, kap) if self.f else []
        self.n = metrics.shares(code, self.f)[0]
        if not self.n:
            e = [e for e in ca.events(code) if e["cap1"]]
            self.n = e[-1]["cap1"] if e else None
        ds, caps = metrics.mcap_history(code, since - 100, self.n) if self.n else ([], [])
        self.cap = bars.asof(ds, caps, 40) if ds else (lambda d: None)
        self.pay = strat.share_steps(code, metrics.capital(code) or self.n)
        self.div = [(tr.to_date(e["d"]).toordinal(), e["gross"]) for e in metrics.dividends(code, 0)]


def _satir(x: strat.Cross, q: _Pay, code: str, i: int, bench: list, ss: Optional[array]) -> Dict[str, Any]:
    """Payın i. gün kapanışındaki alanları; i'den sonrasına bakmaz."""
    d, j = x.days[i], bisect_right(q.own, i)
    a = max(0, min(i - 319, q.own[max(0, j - 260)]))         # göstergelerin en uzunu 250 gün ister; seyrek işlem görende daha geriye gidilir
    P = object.__new__(market.Panel)
    P.days = x.days[a:i + 1]
    for k in ("C", "T", "H", "L", "V"):
        setattr(P, k, {code: getattr(q, k)[a:i + 1]})
    t = market.technicals(code, P, bench[a:i + 1])
    if q.od[0] <= d - 29900:                                 # üç ve beş yıllık getiri kısa pencereye sığmaz
        t.update({k: v for k, v in market.returns(q.od[:j], q.ot[:j]).items() if k in ("y3", "y5")})
    c, dps, cap = t.get("c"), metrics.year_sum(q.div, tr.to_date(d).toordinal()), q.cap(d)
    cap = cap if cap and cap > 0 else None                   # USAK ve MERKO'nun 2020 öncesi sermayesi kaynakta eksidir: “en ucuz hisse” diye seçilmesin
    p = son_rapor(q.f, q.rep, d) if q.f else 0
    if p and cap:
        t.update(metrics.ratios(q.f, p, cap, q.n, dps, c))
    else:
        t.update(mcap=cap, dps=dps, dy=dps / c * 100 if c else None)
    if ss and t.get("val20"):
        w = sum(ss[max(0, i - 19):i + 1])
        t["ss20"] = w / (t["val20"] * 20) * 100 if w else None
    k = q.pay(d)
    t.update(px=q.raw[i], pct=t.get("d1"), _own=q.raw[i] * k if k and k > 0 else None)
    return t


def _islem(x: strat.Cross, q: _Pay, i: int) -> int:
    """Ertesi gün ne yapılabilirdi: 1 alınabilir, 2 satılabilir. Bütün gün tavanda kilitli kalan alınamaz, tabanda kilitli kalan satılamaz; işlem görmeyen ikisi de."""
    if i + 1 >= x.n or q.raw[i + 1] is None:
        return 0
    if q.H[i + 1] is None or q.H[i + 1] != q.L[i + 1]:
        return 3
    k = q.C[i + 1] / q.raw[i + 1]
    return sum(b for b, s in ((1, 1), (2, -1)) if not strat.at_limit(x.days[i + 1], q.C[i] / k, q.raw[i + 1], s))


def etiket() -> str:
    """Tablonun bağlı olduğu şeyler: programın hesabı, bültenlerin ilk günü ve son ay sonu. Ay dönünce yenilenir."""
    ds = surum.days()
    if len(ds) <= ILK:
        return ""
    b = strat.form_days(ds, "A")
    return f"{CODE}.{surum.HESAP}.{ds[0]}.{ds[b[-1]] if b else 0}"


def _iz() -> List[int]:
    """Geriye dönük düzeltme izi: sermaye işlemi ve mali tablo kayıtları. Değişirse tablo haftada bir yenilenir."""
    return [zlib.crc32(repr(mdb.tuples("SELECT COUNT(*),SUM(d),TOTAL(cash),TOTAL(factor) FROM ca")).encode()), mdb.val("SELECT COUNT(*) FROM fin") or 0]


def kur(tick: Optional[Callable[[int, int], None]] = None, ctx=None) -> dict:
    """Geçmiş tabloyu hesaplar ve alan alan saklar: bir sınama yalnız kullandığı alanları okur. Ağ kullanmaz; bir iki dakika sürer."""
    tag, x = etiket(), strat.cross()
    at = [i for i in strat.form_days(x.days, "A") if i >= ILK]
    if not at:
        raise NoData("Tarama geçmişi için yeterli bülten yok", "En az bir yıllık bülten geçmişi gerekir; ilerleme `DURUM` ekranında.")
    kap, bench, codes, ks = bildirimler(), list(x.M), sorted(x.T), alanlar() + ["_own"]
    ss: Dict[str, array] = {}
    for i, d, v in mdb.conn.execute("SELECT inst,d,ss_val FROM bist WHERE ss_val>0"):
        c, k = x.ids.get(i), x.pos.get(d)
        if c and k is not None:
            ss.setdefault(c, array("d", bytes(8 * x.n)))[k] = v
    nan, m = float("nan"), len(at)
    A = {k: array("f", [nan]) * (len(codes) * m) for k in ks}
    var, al = [[] for _ in at], [[] for _ in at]             # her gün işlem gören paylar ve ertesi gün yapılabilen (_islem)
    grp: Dict[str, str] = {}
    for j, code in enumerate(codes):
        if tick:
            tick(j, len(codes))
        if ctx:
            ctx.step(j, len(codes), code)
            ctx.sleep(0.02)                                  # uzun hesap ekranları bekletmesin
        on = x.on[code]
        if not any(on[i] for i in at):
            continue
        q = _Pay(x, code, kap, x.days[at[0]])
        grp[code] = q.f.grp if q.f else ""
        for k, i in enumerate(at):
            if not on[i]:
                continue
            for f, v in _satir(x, q, code, i, bench, ss.get(code)).items():
                if v is not None and f in A:
                    A[f][k * len(codes) + j] = v
            var[k].append(j)
            al[k].append(_islem(x, q, i))
    need = sorted({k for _, xs in market.SCORE.values() for k in xs} | {"ey"})
    for k in range(m):
        o = k * len(codes)
        s = {codes[j]: dict({f: A[f][o + j] for f in need if A[f][o + j] == A[f][o + j]}, grp=grp[codes[j]]) for j in var[k]}
        market._scores(s)
        for j in var[k]:
            for f in PUAN:
                if s[codes[j]].get(f) is not None:
                    A[f][o + j] = s[codes[j]][f]
    r5 = lambda v: float(f"{v:.5g}") if v == v else None
    sec = {c: (inst.get("EQ:" + c) or {}).get("sector") or "" for c in codes}
    out = {"d": [x.days[i] for i in at], "kod": codes, "var": var, "al": al, "sektor": [sec[c] for c in codes], "kol": [yurtdisi.gics(c, sec[c])[1] for c in codes], "tablosuz": [c for c in codes if c not in grp or not grp[c]],
           "iz": _iz(), "temettu": _temettu(x, at, codes, A["_own"])}
    _yaz("", tag, out, {f: [[r5(A[f][k * len(codes) + j]) for j in var[k]] for k in range(m)] for f in ks if f != "_own"})
    _bos()
    return {"gun": m, "pay": len(codes)}


def _yaz(on: str, tag: str, gun: dict, alan: Dict[str, list]) -> None:
    """Tabloyu tek işlemde değiştirir: yarısı eski yarısı yeni okunmasın."""
    now, pre = time.time(), BIT + on
    rows = [(pre + f, cache.pack(v), now, tag, "") for f, v in alan.items()] + [(pre + "gun", cache.pack(gun), now, tag, "")]
    with mdb.tx() as con:
        con.executemany("DELETE FROM kv WHERE k=?", [(r[0],) for r in rows])
        con.executemany("INSERT INTO kv(k,v,fetched,as_of,src) VALUES(?,?,?,?,?)", rows)


def _temettu(x: strat.Cross, at: List[int], codes: List[str], own: array) -> List[Tuple[int, float]]:
    """XU100'e temettü eklemek için: [(gün, o gün hak kullanan üyelerin endekse katkısı)]. Ağırlık son ay sonundaki piyasa değeridir (bölünme değil temettü payı)."""
    H, nc = x.flag("H"), len(codes)
    tot = [sum(own[k * nc + j] for j, c in enumerate(codes) if (H.get(c) or b"")[i:i + 1] == b"\1" and own[k * nc + j] == own[k * nc + j]) for k, i in enumerate(at)]
    out: Dict[int, float] = {}
    for j, c in enumerate(codes):
        b, T, C = H.get(c), x.T[c], x.C[c]
        for e in ca.events(c) if b else ():
            i = bisect_left(x.days, e["d"])
            k = bisect_right(at, i - 1) - 1
            if not e["cash"] or i >= x.n or k < 0 or not b[i - 1] or not x.a[c] < i <= x.z[c] or not tot[k]:
                continue
            w = own[k * nc + j] / tot[k]
            y = w * (T[i] / T[i - 1] - C[i] / C[i - 1])
            if y == y and 0 < y < 0.05:
                out[x.days[i]] = out.get(x.days[i], 0.0) + y
    return sorted(out.items())


class Gecmis:
    """Saklanan geçmiş tablo. Alan ilk istendiğinde okunur; TL tutarlar bugünün parasıyladır (para). on: dünya endeksinin tablosu ayrı anahtardadır ("w:DAX:")."""

    def __init__(self, z: dict, tag: str, at: float, on: str = ""):
        self.on, self.dunya, self.ulke = on, bool(on), z.get("ulke")
        self.tag, self.at, self.d, self.kod, self.var, self.al = tag, at, z["d"], z["kod"], z["var"], z["al"]
        self.iz, self.tablosuz, self.temettu = z.get("iz"), set(z["tablosuz"]), z["temettu"]
        self.metin = {k: [[z[k][j] for j in q] for q in self.var] for k in ("sektor", "kol") + (("ulke",) if on else ())}
        ana = [on != "" or inst.main_class(c) == c for c in self.kod]
        self.ana = [[ana[j] for j in q] for q in self.var]
        self.kodlar = [[self.kod[j] for j in q] for q in self.var]
        self.yer = [{c: j for j, c in enumerate(q)} for q in self.kodlar]
        self._c: Dict[str, list] = {}
        self.para = {k for k in alanlar() if market.field(k)[2] in ("big", "tl")} if not on else set()
        try:
            f = series.cpi_daily()
            now = f(surum.last())
            self.k = [now / f(d) if now and f(d) else None for d in self.d]
        except (UserError, FetchError, ValueError):
            self.k = [None] * len(self.d)

    def deger(self, f: str) -> List[List[Optional[float]]]:
        """Alanın her gündeki değerleri"""
        if f not in self._c:
            x = cache.read(BIT + self.on + f)
            if x is None or x[2] != self.tag:
                raise NoData("Tarama geçmişi tam bu sırada yenilendi", "Ekranı yeniden aç.")
            v = x[0]
            if f in self.para:
                v = [q if k is None else [None if a is None else a * k for a in q] for q, k in zip(v, self.k)]
            self._c[f] = v
            if len(self._c) > 30:
                self._c.pop(next(iter(self._c)))
            return v
        return self._c[f]

    def uye(self, x, i: int, k: int) -> Dict[str, List[bool]]:
        return {} if self.on else {ix: [x.member(ix, c, i) for c in self.kodlar[k]] for ix in TARIHLI}

    def kesit(self, x, k: int) -> screen.Kesit:
        i = x.pos[self.d[k]]
        return screen.Kesit(self.kodlar[k], lambda f: self.deger(f)[k], {a: v[k] for a, v in self.metin.items()}, self.uye(x, i, k), self.ana[k])

    def endeks(self, x) -> List[float]:
        """XU100, temettüler eklenmiş: hak kullanım gününde üyelerin ağırlıklı temettüsü kadar yükselir."""
        y, k, out = dict(self.temettu), 1.0, []
        for d, m in zip(x.days, x.M):
            k *= 1 + y.get(d, 0.0)
            out.append(m * k)
        return out


_lock = threading.Lock()
_g: Optional[Gecmis] = None


def _bos() -> None:
    global _g
    _g = None


def yukle() -> Optional[Gecmis]:
    """Hazır geçmiş tablo; hiç kurulmamışsa ya da programın hesabı değişmişse None."""
    global _g
    r = mdb.row("SELECT fetched,as_of FROM kv WHERE k=?", BIT + "gun")
    if not r or not (r["as_of"] or "").startswith(CODE + "."):
        return None
    with _lock:
        if _g is None or _g.tag != r["as_of"] or _g.at != r["fetched"]:
            x = cache.read(BIT + "gun")
            _g = Gecmis(x[0], x[2], x[1]) if x else None
        return _g


def bayat(g: Optional[Gecmis] = None) -> bool:
    """Yeniden kurulmalı mı: ay döndü ya da bir haftadır yenilenmeyen tablonun dayandığı kayıtlar değişti. İlk kurulumda mali tablolar günlerce iner; o sırada her gün yenilenir."""
    g = g or yukle()
    if g is None or g.tag != etiket():
        return True
    yas, iz = time.time() - g.at, _iz()
    return yas > 6 * 86400 and g.iz != iz or yas > 86400 and iz[1] > 1.1 * g.iz[1]


def job(ctx=None) -> str:
    if not etiket():
        return "Bülten geçmişi henüz kısa"
    if not bayat():
        return "güncel"
    r = kur(ctx=ctx)
    return f"{r['pay']} payın {r['gun']} aylık geçmişi"


# === 2. sınama =====================================================================================================
PER = {"C": ("üç ayda bir", 4), "A": ("her ay", 12)}
KAPSAM = {"mcap", "mcap_s", "val", "val20", "px", "sektor", "kol", "endeks"}      # hisseyi iyi diye değil, hangi havuza baktığını seçen alanlar
RASTGELE = 200                                               # karşılaştırılan rastgele liste sayısı
EN_AZ = 6                                                    # bundan az dönemle sınama yapılmaz


class Olcut(NamedTuple):
    q: str                                                   # yazıldığı gibi
    t: Any                                                   # ağacı
    f: List[str]                                             # kullandığı alanlar


def olcutler(q: str) -> List[Olcut]:
    return [Olcut(p, *screen.parse(p)) for p in screen.parts(q)]


def _endeksler(t) -> List[str]:
    if not isinstance(t, tuple):
        return []
    return [tr.upper(t[3])] if t[0] == "in" and t[1] == "endeks" else [y for x in t[1:] for y in _endeksler(x)]


def engel(os: Sequence[Olcut], dunya: bool = False) -> List[Tuple[str, str]]:
    """Geçmişi bilinmediği için sınanamayan ölçütler: [(ölçüt, neden)]"""
    out = []
    for o in os:
        why = ""
        for f in o.f:
            if f in ("kod", "ad"):
                why = "Hisse adıyla seçilmiş; bugün bildiğin bir hissenin geçmişte iyi çıkması taramayı sınamaz"
            elif dunya and f in ("sektor", "kol", "ulke"):
                continue
            elif dunya and f == "endeks":
                why = "Endeks evren seçiminden seçilir; geçmişteki üyeleri elde yok"
            elif dunya and f not in FIYAT:
                why = "Yabancı şirketin o gün açıklanmış mali tablosu ve piyasa değeri elde yok; bugünkünü geçmişe taşımak geleceği bilmek olur"
            elif f in YOK:
                why = YOK[f]
            elif f == "ulke":
                why = "Bu evrende ülke ayrımı yok"
            elif f == "endeks" and any(x not in TARIHLI for x in _endeksler(o.t)):
                why = "Bu endeksin geçmişteki üyeleri elde yok; gün gün bilinenler BIST 100 ve BIST 30"
            if why:
                break
        if why:
            out.append((o.q, why))
    return out


class Donem(NamedTuple):
    k: int                                                   # geçmiş tablodaki sıra
    i: int                                                   # seçimin günü (x.days sırası)
    a: int                                                   # alım
    z: int                                                   # satış; süren dönemde son gün
    havuz: List[int]                                         # alımın yapıldığı gün alınabilen paylar: o günün satır sıraları
    r: List[Optional[float]]                                 # her satırın dönem getirisi; bir daha işlem görmeyende boş. Şirketin öteki pay grupları (ISBTR, KRDMA) da boştur: aynı şirket iki kez alınmaz
    tam: bool                                                # dönem kapandı mı


def tablo_ister(os: Sequence[Olcut]) -> bool:
    return any(f in metrics.CAT and f not in ("mcap", "dy", "dps") or f in PUAN and f != "s_momentum" for o in os for f in o.f)


def donemler(g, x, per: str, since: int = 0) -> List[Donem]:
    ks = [k for k, d in enumerate(g.d) if d >= since and (per == "A" or d // 100 % 100 % 3 == 0) and d in x.pos and x.pos[d] + 1 < x.n]
    out = []
    for n, k in enumerate(ks):
        i = x.pos[g.d[k]]
        tam = n + 1 < len(ks)
        z = x.pos[g.d[ks[n + 1]]] + 1 if tam else x.n - 1
        if z <= i + 1:
            continue
        r = [x.T[c][min(z, x.z[c])] / x.T[c][i + 1] - 1 if ana and x.z[c] > i else None for c, ana in zip(g.kodlar[k], g.ana[k])]
        out.append(Donem(k, i, i + 1, z, [j for j, v in enumerate(r) if v is not None and g.al[k][j] & 1], r, tam))
    return out


def _yon(f: str) -> int:
    """Sıralamada hangi uç önce gelir: ucuzluk ve risk alanlarında düşük, ötekilerde yüksek."""
    return metrics.CAT[f][3] if f in metrics.CAT else -1 if f in TERS else 1


class Tarama:
    """Bir süzgecin geçmişteki seçimleri. Ölçütler ayrı ayrı saklanır: eşiği oynatılan ölçüt dışında hiçbiri yeniden hesaplanmaz."""

    def __init__(self, g, x, ds: List[Donem], os: Sequence[Olcut], en: int = 0, sira: str = ""):
        self.g, self.x, self.ds, self.os, self.en, self.sira = g, x, ds, list(os), en, sira
        self.K = [g.kesit(x, p.k) for p in ds]
        self.gec = [[q.ok(o.t) if o.t else [True] * q.n for q in self.K] for o in self.os]
        self.dolu = self._dolu()

    def kes(self, a: int) -> None:
        """İlk a dönemi atar"""
        self.ds, self.K, self.gec, self.dolu = self.ds[a:], self.K[a:], [q[a:] for q in self.gec], self.dolu[a:]

    def _dolu(self) -> List[bool]:
        """Dönemin her alanı yeterince bilinir mi: bir alan bir gün hiç yoksa boş liste "uyan hisse çıkmadı" demek değildir."""
        ok = [True] * len(self.ds)
        for f in dict.fromkeys(f for o in self.os for f in o.f if f not in screen.TEXT):
            n = [sum(1 for v in self.g.deger(f)[p.k] if v is not None) for p in self.ds]
            q = stats.median([a for a in n if a]) or 0
            ok = [a and b >= max(3, 0.3 * q) for a, b in zip(ok, n)]
        return ok

    def sec(self, gec: Optional[List[List[List[Optional[bool]]]]] = None) -> List[List[int]]:
        """Her dönem elde tutulan satırlar. Eldeki hisse ölçütleri hâlâ geçiyorsa ertesi gün alınamıyor olsa da kalır; geçmiyorsa ama ertesi gün satılamıyorsa
        (tabanda kilitli, işlem görmüyor) yine kalır. Ölçütlerin o günkü değeri elde olmayan dönemde liste değiştirilmez."""
        gec = self.gec if gec is None else gec
        out: List[List[int]] = []
        old: List[str] = []
        for n, p in enumerate(self.ds):
            yer, al, kod = self.g.yer[p.k], self.g.al[p.k], self.g.kodlar[p.k]
            elde = [j for j in (yer.get(c) for c in old) if j is not None and p.r[j] is not None]
            if self.dolu[n]:
                tut = set(elde)
                js = [j for j, v in enumerate(p.r) if v is not None and (al[j] & 1 or j in tut) and all(o[n][j] for o in gec)]
                if self.en and len(js) > self.en:
                    v, y = self.g.deger(self.sira)[p.k], _yon(self.sira)
                    js = sorted((j for j in js if v[j] is not None), key=lambda j: (-y * v[j], kod[j]))[:self.en]
                var = set(js)
                js += [j for j in elde if j not in var and not al[j] & 2]
            else:
                js = elde
            out.append(js)
            old = [kod[j] for j in js]
        return out

    def kacan(self, n: int) -> int:
        """Ölçütleri geçtiği hâlde ertesi gün alınamayan pay sayısı (tavanda kilitli ya da işlem görmeyen)"""
        al = self.g.al[self.ds[n].k]
        return sum(1 for j in range(self.K[n].n) if not al[j] & 1 and self.g.ana[self.ds[n].k][j] and all(o[n][j] for o in self.gec)) if self.dolu[n] else 0

    def degistir(self, m: int, t) -> List[List[int]]:
        """m. ölçütün yerine başka ağaç konunca seçilenler"""
        gec = list(self.gec)
        gec[m] = [q.ok(t) for q in self.K]
        return self.sec(gec)

    def kapsam(self) -> List[List[int]]:
        """Havuz: yalnız büyüklük, işlem hacmi, sektör ve endeks ölçütlerini geçen, alınabilen paylar. Rastgele liste ve "seçmeden" ortalaması buradan.
        Tablo isteyen taramada, tablosu elde hiç olmayan şirket havuza da girmez: seçilemeyecek hisseyle kıyas haksız olur."""
        ok = [o for o, q in zip(self.gec, self.os) if q.f and set(q.f) <= KAPSAM]
        no = self.g.tablosuz if tablo_ister(self.os) else ()
        return [[j for j in p.havuz if self.g.kodlar[p.k][j] not in no and all(o[n][j] for o in ok)] for n, p in enumerate(self.ds)]


def _oran(xs: Sequence[float]) -> float:
    k = 1.0
    for v in xs:
        k *= 1 + v
    return k


def net(ds: List[Donem], kod: Callable[[Donem, int], str], sec: List[List[int]], nakit: List[float], fee: float) -> Tuple[List[float], List[float]]:
    """Dönem getirileri (maliyet düşülmüş) ve her dönem alınıp satılan pay. Eşit ağırlık; dönem içinde dokunulmaz. Liste boşsa para gecelik faizde durur."""
    old: Dict[str, float] = {}
    out, turn = [], []
    for p, js, c in zip(ds, sec, nakit):
        w = {kod(p, j): 1 / len(js) for j in js}
        mv = sum(abs(w.get(k, 0.0) - old.get(k, 0.0)) for k in {**w, **old})
        out.append((1 - fee * mv) * (1 + (sum(p.r[j] for j in js) / len(js) if js else c)) - 1)
        turn.append(mv / 2)
        g = {kod(p, j): (1 + p.r[j]) / len(js) for j in js}
        tot = sum(g.values())
        old = {k: v / tot for k, v in g.items()} if tot else {}
    return out, turn


def _egri(x, codes: Sequence[str], a: int, z: int) -> List[float]:
    """Eşit ağırlıklı listenin a'dan z'ye gün gün değeri (a günü 1). Borsadan çıkan pay son fiyatıyla kalır."""
    n = z - a + 1
    tot = [0.0] * n
    for c in codes:
        t = x.T[c][a:min(z, x.z[c]) + 1]
        k = 1 / t[0]
        tot = [s + v * k for s, v in zip(tot, t)] + [s + t[-1] * k for s in tot[len(t):]]
    return [s / len(codes) for s in tot]


def esikler(t, yol: Tuple[int, ...] = (), oran: bool = False) -> List[Tuple[Tuple[int, ...], float]]:
    """Ölçütteki eşikler: [(ağaçtaki yeri, değeri)]. İşaret niteliğindeki 0 sayılmaz."""
    if not isinstance(t, tuple) or t[0] in ("in", "f", "sek", "sira", "text"):
        return []
    if t[0] == "num":
        return [(yol, t[1])] if t[1] else []
    return [e for n, q in enumerate(t[1:], 1) for e in esikler(q, yol + (n,))]


def koy(t, yol: Tuple[int, ...], v: float):
    if not yol:
        return ("num", v)
    return t[:yol[0]] + (koy(t[yol[0]], yol[1:], v),) + t[yol[0] + 1:]


def _siralar(t) -> bool:
    return isinstance(t, tuple) and (t[0] == "sira" or any(_siralar(q) for q in t[1:]))


def komsular(os: Sequence[Olcut]) -> List[Tuple[int, Any]]:
    """Her eşiğin %20 altı ve üstü (yüzdelik sırada 7 puan): [(ölçütün sırası, yeni ağacı)]"""
    return [(m, koy(o.t, y, e)) for m, o in enumerate(os) for y, v in esikler(o.t) for e in ((v - 7, v + 7) if _siralar(o.t) else (v * 0.8, v * 1.2))]


def rastgele(havuz: List[List[int]], ds: List[Donem], sec: List[List[int]], nakit: List[float], n: int = RASTGELE) -> List[float]:
    """Aynı havuzdan, her dönem aynı sayıda rastgele hisse alan n listenin toplam getirisi (maliyetsiz), küçükten büyüğe. Tohum sabittir: aynı tarama aynı sonucu verir."""
    R = random.Random(20180330)
    v = [[p.r[j] for j in h] for p, h in zip(ds, havuz)]
    out = []
    for _ in range(n):
        k = 1.0
        for h, js, c in zip(v, sec, nakit):
            m = min(len(js), len(h))
            k *= 1 + (sum(R.sample(h, m)) / m if m else c)
        out.append(k)
    return sorted(out)


class Sinama(NamedTuple):
    ds: List[Donem]
    sec: List[List[int]]
    t: Tarama
    d: List[int]                                             # günler: ilk alımdan bugüne
    eq: List[float]                                          # listenin değeri, maliyet düşülmüş
    ix: List[float]                                          # endeks (BIST'te temettü eklenmiş)
    hep: List[float]                                         # seçmeden: havuzdaki bütün paylar, maliyetsiz
    nakit: Optional[List[float]]
    net: List[float]                                         # dönem dönem: liste, endeks, havuz
    m: List[float]
    u: List[float]                                           # kıyas: BIST'te endeks; dünyada havuz, çünkü ikisi de bugün ayakta kalanlardan oluşur
    turn: List[float]
    M: Dict[str, Dict[str, Any]]                             # ölçüler: liste, endeks, hep, nakit
    fark: float                                              # endekse göre yıllık fark, puan
    sinav: List[dict]                                        # güvenilirlik sınamaları


def sina(g, x, os: Sequence[Olcut], per: str = "C", en: int = 0, sira: str = "", fee: float = 0.002, since: int = 0, ccy: str = "TRY", tick: Optional[Callable[[int, int], None]] = None) -> Sinama:
    ds = donemler(g, x, per, since)
    T = Tarama(g, x, ds, os, en, sira)
    a = next((n for n, ok in enumerate(T.dolu) if ok and all(T.dolu[n + 1:n + 3])), len(ds))         # ölçütlerin kesintisiz hesaplanabildiği ilk dönem
    var = sum(T.dolu[a:])
    if var < EN_AZ or var < 0.6 * (len(ds) - a):
        raise NoData("Bu ölçütlerin geçmişi sınamaya yetmiyor", f"O günkü değerleri bilinen {var} dönem var; en az {EN_AZ} dönem ve seçilen sürenin beşte üçü gerekir. Daha uzun bir süre ya da “her ay” seç, olmazsa ölçütlerden birini çıkar.")
    if a:
        ds = ds[a:]
        T.kes(a)
    sec = T.sec()
    if not any(sec):
        raise NoData("Bu ölçütlere geçmişte hiç hisse uymamış", "Bir ölçütü gevşet ya da çıkar.")
    s, z = ds[0].a, ds[-1].z
    days, kod = x.days[s:z + 1], lambda p, j: g.kodlar[p.k][j]
    cash, _, _ = strat.cash_index(days, ccy)
    I = g.endeks(x)
    nak = [cash[p.z - s] / cash[p.a - s] - 1 if cash else 0.0 for p in ds]
    N, turn = net(ds, kod, sec, nak, fee)
    hv = T.kapsam()
    eq, hep, old = [1.0], [1.0], 1.0
    for n, (p, js) in enumerate(zip(ds, sec)):
        if tick:
            tick(n, len(ds) + 4)
        v = _egri(x, [kod(p, j) for j in js], p.a, p.z) if js else [cash[i - s] / cash[p.a - s] for i in range(p.a, p.z + 1)] if cash else [1.0] * (p.z - p.a + 1)
        k = old * (1 + N[n]) / (old * v[-1])                 # maliyet alım gününde düşer
        eq += [old * k * q for q in v[1:]]
        old = eq[-1]
        u = _egri(x, [kod(p, j) for j in hv[n]], p.a, p.z) if hv[n] else [1.0] * (p.z - p.a + 1)
        hep += [hep[-1] * q for q in u[1:]]
    ix = [q / I[s] for q in I[s:z + 1]]
    m, u = [I[p.z] / I[p.a] - 1 for p in ds], [sum(p.r[j] for j in h) / len(h) if h else 0.0 for p, h in zip(ds, hv)]
    try:
        cpi = series.cpi_daily() if ccy == "TRY" else None
    except (UserError, FetchError, ValueError):
        cpi = None
    M = {"liste": strat.measure(days, eq, cash, cpi), "endeks": strat.measure(days, ix, cash, cpi), "hep": strat.measure(days, hep, cash, cpi)}
    if cash:
        M["nakit"] = strat.measure(days, cash, None, cpi)
    if not M["liste"]:
        raise NoData("Sınama için dönem çok kısa", "Daha uzun bir dönem seç.")
    y = M["liste"]["cagr"] - M["hep" if g.dunya else "endeks"]["cagr"]
    return Sinama(ds, sec, T, days, eq, ix, hep, cash, N, m, u, turn, M, y, _sinavlar(T, sec, hv, nak, N, u if g.dunya else m, fee, kod))


def _yil(ds: Sequence[Donem], x, v: Sequence[float]) -> float:
    """Dönem getirilerinden yıllık bileşik getiri, %. Dönemler arasında boşluk olabilir; süre onların toplamıdır."""
    n, k = sum((tr.to_date(x.days[p.z]) - tr.to_date(x.days[p.a])).days for p in ds), _oran(v)
    return (k ** (365.25 / n) - 1) * 100 if n > 0 and k > 0 else -100.0


def _sinavlar(T: Tarama, sec: List[List[int]], hv: List[List[int]], nak: List[float], N: List[float], m: List[float], fee: float, kod) -> List[dict]:
    """Sonucun şansa ya da eşiklerin geçmişe uydurulmasına bağlı olup olmadığını yoklayan altı sınama. BTST'dekilerin tarama karşılığı.
    Yalnız seçimin gerçekten yapılabildiği dönemler sayılır. ok: geçti mi; ötekiler sayıları, cümleyi ekran yazar."""
    x, out, on = T.x, [], [n for n, ok in enumerate(T.dolu) if ok]
    ds, al = [T.ds[n] for n in on], lambda v: [v[n] for n in on]
    boy = [len(js) for js in al(sec) if js]
    out.append({"k": "deneme", "ok": len(boy) >= 20 and stats.mean(boy) >= 5, "n": len(boy), "ort": stats.mean(boy) if boy else 0})
    N_, m_ = al(N), al(m)
    df = [a - b for a, b in zip(N_, m_)]
    t = strat.tstat(df)
    out.append({"k": "fark", "ok": t is not None and t > 2, "t": t, "isabet": sum(1 for v in df if v > 0), "n": len(df)})
    c = min(len(ds) - 2, int(round(len(ds) * 0.7)))
    ay = lambda a, b: _yil(ds[a:b], x, N_[a:b]) - _yil(ds[a:b], x, m_[a:b])
    out.append({"k": "son", "ok": ay(c, len(ds)) > 0, "son": ay(c, len(ds)), "ilk": ay(0, c), "gun": x.days[ds[c].a]})
    end, sonuc = _oran(m_), lambda q, f: _oran(al(net(T.ds, kod, q, nak, f)[0]))
    ko = [sonuc(T.degistir(a, b), fee) for a, b in komsular(T.os)[:24]]
    if ko:
        out.append({"k": "komsu", "ok": sum(1 for v in ko if v > end) >= 0.6 * len(ko), "gecen": sum(1 for v in ko if v > end), "n": len(ko)})
    top = sorted(((T.ds[n].r[j] / len(sec[n]), n, j) for n in on if len(sec[n]) > 1 for j in sec[n]), reverse=True)[:2]
    at = {(n, j) for _, n, j in top}
    az = al(net(T.ds, kod, [[j for j in js if (n, j) not in at] for n, js in enumerate(sec)], nak, fee)[0])
    out.append({"k": "iki", "ok": _oran(az) > end, "fark": _yil(ds, x, az) - _yil(ds, x, m_), "kim": [(kod(T.ds[n], j), x.days[T.ds[n].a], T.ds[n].r[j] * 100) for _, n, j in top]})
    R, brut = rastgele(al(hv), ds, al(sec), al(nak)), sonuc(sec, 0.0)
    out.append({"k": "rast", "ok": bisect_left(R, brut) >= 0.9 * len(R), "gecilen": 100 * bisect_left(R, brut) / len(R), "orta": _yil(ds, x, [R[len(R) // 2] - 1]), "n": len(R)})
    return out


def yillar(s: Sinama) -> List[dict]:
    """Takvim yılları: liste, endeks ve seçmeden alınanların getirisi; ilk ve son yıl eksik olabilir."""
    ix: Dict[int, List[int]] = {}
    for n, d in enumerate(s.d):
        ix.setdefault(d // 10000, []).append(n)
    out = []
    for y, q in sorted(ix.items()):
        a, z = max(0, q[0] - 1), q[-1]
        r = lambda v: (v[z] / v[a] - 1) * 100
        ps = [len(js) for p, js in zip(s.ds, s.sec) if s.d[0] <= s.t.x.days[p.a] and s.t.x.days[p.a] // 10000 == y]
        out.append({"y": y, "r": r(s.eq), "m": r(s.ix), "u": r(s.hep), "c": r(s.nakit) if s.nakit else None, "n": stats.mean(ps) if ps else None, "dd": stats.max_dd(s.d[a:z + 1], s.eq[a:z + 1])["dd"], "tam": s.d[a] % 10000 >= 1215 and s.d[z] % 10000 >= 1215})
    return out


def katkilar(s: Sinama) -> List[dict]:
    """Hisse başına: kaç dönem tutuldu, listenin toplam sonucuna kaç puan kattı (dönem getirisi ÷ hisse sayısı, dönemlerin toplamı)."""
    q: Dict[str, dict] = {}
    for p, js in zip(s.ds, s.sec):
        for j in js:
            c = s.t.g.kodlar[p.k][j]
            z = q.setdefault(c, {"c": c, "n": 0, "k": 0.0, "best": -1e9, "d": 0})
            z["n"] += 1
            z["k"] += p.r[j] / len(js) * 100
            if p.r[j] * 100 > z["best"]:
                z["best"], z["d"] = p.r[j] * 100, s.t.x.days[p.a]
    return sorted(q.values(), key=lambda z: -z["k"])


# === 3. dünya ======================================================================================================
DKOD = CODE + hashlib.sha1(Path(__file__).read_bytes().split(b"\n# === 3.")[1]).hexdigest()[:6]
YIL = "10y"
# CNBC'nin günlük endeks kaydı Aralık 2023'te başlar; uzunu Yahoo'da bu kodlarla. Uzunu bulunmayanlar (WIG20, KOSPI 200, Hang Seng Tech) burada yok
UZUN = {"W:MID": "^MID", "W:SML": "^SP600", "W:SPTSX": "^GSPTSE", "W:IBOV": "^BVSP", "W:MEXBOL": "^MXX", "W:DAX": "^GDAXI", "W:MDAX": "^MDAXI", "W:SDAX": "^SDAXI", "W:TECDAX": "^TECDAX", "W:CAC": "^FCHI", "W:CN20": "^CN20", "W:UKX": "^FTSE", "W:UKM": "^FTMC",
        "W:FTSEMIB": "FTSEMIB.MI", "W:IBEX": "^IBEX", "W:AEX": "^AEX", "W:BEL20": "^BFX", "W:SMI": "^SSMI", "W:OMX": "^OMX", "W:HEX25": "^OMXH25", "W:OBX": "OBX.OL", "W:PSI20": "PSI20.LS", "W:ISEQ": "^ISEQ", "W:ASE": "GD.AT", "W:SX5E": "^STOXX50E",
        "W:HSI": "^HSI", "W:NIFTY": "^NSEI", "W:AS51": "^AXJO", "W:STI": "^STI", "W:NZX": "^NZ50", "W:TA35": "TA35.TA", "W:SHCOMP": "000001.SS", "W:KOSPI": "^KS11", "W:TWSE": "^TWII", "W:KLCI": "^KLSE"}
_NOT = "Toplu fiyat kaynağı şu an yanıt vermiyor"


class Dis:
    """Bir dünya endeksinin bugünkü üyeleri, strat.Cross'un verdiği biçimde: aynı sınama ve aynı faktör hesabı ikisinde de çalışır.
    Kapanışlar bölünmeye göre düzeltilmiş, temettüsüzdür (T ile C aynı); işlem tutarı yoktur. Geçmişte endeksten çıkarılan, batan, satın alınan şirket burada yoktur."""
    dis = True

    def __init__(self, z: dict, endeks: Dict[int, float]):
        self.days: List[int] = z["d"]
        n = self.n = len(self.days)
        self.last, self.pos, self.odd, self.ids = self.days[-1], {d: i for i, d in enumerate(self.days)}, [], {}
        self.C: Dict[str, array] = {}
        self.on: Dict[str, bytearray] = {}
        self.a: Dict[str, int] = {}
        self.z: Dict[str, int] = {}
        for c, v in z["c"].items():
            on = bytearray(1 if q else 0 for q in v)
            a, b = on.find(1), on.rfind(1)
            if a < 0:
                continue
            t, son = array("d", bytes(8 * n)), v[a]
            for i in range(a, b + 1):
                son = t[i] = v[i] or son
            self.C[c], self.on[c], self.a[c], self.z[c] = t, on, a, b
        self.T, bos = self.C, array("d", bytes(8 * n))
        self.V = {c: bos for c in self.C}
        ds = sorted(endeks)
        f = bars.asof(ds, [endeks[d] for d in ds], 12)
        m = [f(d) for d in self.days]
        m[:10] = [q or next((v for v in m[:10] if v), None) for q in m[:10]]
        self.endeksli = all(m)                               # değilse kıyas üyelerin eşit ağırlıklı ortalamasıdır; ekran ona endeksin adını vermez
        if not self.endeksli:
            m = [1.0]
            for i in range(1, n):
                r = [t[i] / t[i - 1] for c, t in self.C.items() if self.a[c] < i <= self.z[c]]
                m.append(m[-1] * (sum(r) / len(r) if r else 1.0))
        self.M = array("d", m)

    def member(self, univ: str, code: str, i: int) -> bool:
        return self.a[code] <= i <= self.z[code]

    def flag(self, ch: str) -> Dict[str, bytearray]:
        return {}


BUYUK = 100


class Havuz(NamedTuple):
    id: str                                                  # SP500 ya da "@DE": o borsanın bugünkü en büyük 100 şirketi
    ad: str
    w: str                                                   # kıyas endeksi: W:SPX; boş olabilir
    b: borsa.Borsa
    rs: Dict[str, dict]                                      # kod → enstrüman


def havuz(id: str) -> Optional[Havuz]:
    """Dünya sınamasının evreni: bir endeksin bugünkü üyeleri; listesi elde olmayan borsada en büyük şirketler."""
    if id.startswith("@"):
        b = borsa.need(id[1:])
        _, sn = yurtdisi.snap(b.id)
        top = sorted((c for c, z in sn.items() if z.get("mcap") and not z.get("dup") and "imtiyazlı pay" not in str(z.get("name"))), key=lambda c: -sn[c]["mcap"])[:BUYUK]
        return Havuz(id, f"{b.country} borsasının en büyük {len(top)} şirketi", b.idx, b, {c: r for c in top for r in [inst.get(("US:" if b.id == "US" else "INT:") + c)] if r})
    ix = uyelik.get(id)
    rs = {s.partition(":")[2]: r for s in uyelik.members(id) for r in [inst.get(s)] if r} if ix else {}
    return Havuz(id, ix.name, ix.w, borsa.need(ix.ms[0]), rs) if ix and rs else None


def havuzlar(b: borsa.Borsa) -> List[Tuple[str, str]]:
    """O borsada sınanabilecek evrenler, ana endeksi başta"""
    xs = sorted(uyelik.indexes(b.id), key=lambda ix: ix.w != b.idx)
    return [(ix.id, ix.name) for ix in xs] + [("@" + b.id, f"En büyük {BUYUK} şirket")]


def _indir(rs: Dict[str, dict], tick: Callable[[int, int], None]) -> Dict[str, Dict[int, float]]:
    """Üyelerin on yıllık günlük kapanışı, yirmişer yirmişer: {kod: {gün: kapanış}}. Bir endeks için bir kez; sonrası programın kendi günlük serisinden eklenir."""
    out: Dict[str, Dict[int, float]] = {}
    by: Dict[str, List[str]] = {}
    for c, r in rs.items():
        by.setdefault(r["grp"] if r["kind"] == "INT" else "US", []).append(c)
    parts = [(borsa.need(m), cs[i:i + yahoo.BATCH]) for m, cs in by.items() for i in range(0, len(cs), yahoo.BATCH)]
    for n, (b, cs) in enumerate(parts):
        tick(n, len(parts))
        ys = {yurtdisi.symbols(b, c)[1]: c for c in cs}
        try:
            v = yahoo.restore(yahoo.spark([y for y in ys if y], YIL))
        except FetchError as e:
            if e.kind in (errors.NOTFOUND, errors.CONTRACT, errors.EMPTY):
                continue
            raise FetchError(e.kind, _NOT) from e
        for y, x in v.items():
            if y in ys and len(x["c"]) > 60:
                k = yurtdisi.unit(rs[ys[y]], b, x["c"][-1])
                out[ys[y]] = {borsa.day_of(b, t): p / k for t, p in zip(x["t"], x["c"])}
        time.sleep(1.1)
    return out


def _endeks(w: str, b: borsa.Borsa, ilk: int, eski: Dict[int, float]) -> Dict[int, float]:
    """Kıyas endeksinin uzun geçmişi: programınki o güne uzanmıyorsa bir kez kaynaktan alınır. Bulunamazsa boş."""
    r = inst.get(w) if w else None
    if not r:
        return {}
    h = bars.hist(w, 0, fresh=False)
    son = {d: c for d, c in zip(h["d"], h["c"]) if c}
    yeter = lambda q: bool(q) and (tr.to_date(min(q)) - tr.to_date(ilk)).days <= 10
    if yeter(son):
        return son
    y = UZUN.get(w) or (bars.source(r)[3:] if bars.source(r).startswith("yh:") else "")
    if not yeter(eski) and y:
        try:
            x = yahoo.spark([y], YIL).get(y)
        except FetchError as e:
            log.info("%s uzun geçmişi alınamadı: %s", w, e)
            x = None
        eski = {borsa.day_of(b, t): c for t, c in zip(x["t"], x["c"])} if x else {}
    if not yeter(eski):
        return {}
    k = next((son[d] / eski[d] for d in sorted(son) if d in eski), 1.0)          # iki kaynağın düzeyi ayrıysa eskisi yeniye uydurulur
    return {**{d: c * k for d, c in eski.items()}, **son}


def _ekle(old: Dict[int, float], sym: str) -> None:
    """Saklanan uzun geçmişi programın her gün yenilenen bir yıllık serisiyle bugüne uzatır; arada bölünme olduysa ortak günün oranıyla eski kapanışlar düzeltilir."""
    ds, cs = yurtdisi.closes(sym)
    son = max(old) if old else 0
    ortak = next((c / old[d] for d, c in zip(reversed(ds), reversed(cs)) if d in old and old[d]), None)
    if ortak is None:
        return
    if abs(ortak - 1) > 0.02:
        for d in old:
            old[d] *= ortak
    old.update({d: c for d, c in zip(ds, cs) if d > son})


def dunya_kur(id: str, tick: Optional[Callable[[int, int], None]] = None) -> dict:
    """Endeksin bugünkü üyelerinin fiyat geçmişini ve her ay sonundaki fiyat alanlarını hazırlar."""
    h, tick = havuz(id), tick or (lambda i, n: None)
    rs = h.rs if h else {}
    if not h or len(rs) < 10:
        raise NoData("Bu evrenin şirket listesi elde yok", "Üye listesi bilinen endeksler `BORS` ekranında.")
    on, var = f"w:{id}:", cache.read(BIT + f"w:{id}:c")
    H = {c: dict(zip(q[0], q[1])) for c, q in var[0].items() if c in rs} if var else {}
    E = dict(zip(*var[0][""])) if var and "" in var[0] else {}
    yok = {c: r for c, r in rs.items() if c not in H}
    if len(yok) > 0.1 * len(rs) or not H:
        H.update(_indir(yok, lambda i, n: tick(i, 2 * n)))
        if len(H) < 0.6 * len(rs):
            raise FetchError(errors.EMPTY, _NOT)
    for c, q in H.items():
        _ekle(q, rs[c]["sym"])
    E = _endeks(h.w, h.b, min(min(q) for q in H.values()), E)
    cache.write(BIT + on + "c", {c: [sorted(q), [float(f"{q[d]:.6g}") for d in sorted(q)]] for c, q in [*H.items(), ("", E)]}, "Yahoo Finance")
    n: Dict[int, int] = {}
    for q in H.values():
        for d in q:
            n[d] = n.get(d, 0) + 1
    top = max(n.values())
    days = [d for d in sorted(n) if n[d] >= max(3, 0.1 * top)]
    x = Dis({"d": days, "c": {c: [q.get(d) for d in days] for c, q in H.items()}}, E)
    at = [i for i in strat.form_days(days, "A") if i >= ILK]
    codes, bench = sorted(x.C), list(x.M)
    if len(at) < 2 * EN_AZ:
        raise NoData("Bu endeksin üyelerinin fiyat geçmişi sınamaya yetmiyor", "En az iki yıllık geçmiş gerekir.")
    P, V = object.__new__(market.Panel), {f: [[None] * len(codes) for _ in at] for f in FIYAT}
    ham = {c: [q.get(d) for d in days] for c, q in H.items()}
    var_, al = [[] for _ in at], [[] for _ in at]
    for j, c in enumerate(codes):
        tick(len(codes) + j, 2 * len(codes))
        own = [i for i, q in enumerate(ham[c]) if q]
        for k, i in enumerate(at):
            m = bisect_right(own, i)
            if m < 21 or own[m - 1] < i - 5:
                continue
            a = max(0, min(i - 319, own[max(0, m - 260)]))
            P.days = days[a:i + 1]
            P.C = P.T = P.H = P.L = {c: ham[c][a:i + 1]}
            P.V = {c: [None] * (i + 1 - a)}
            t = market.technicals(c, P, bench[a:i + 1])
            if own[0] < i - 700:
                t.update({f: v for f, v in market.returns([days[q] for q in own[:m]], [ham[c][q] for q in own[:m]]).items() if f in ("y3", "y5")})
            t.update(px=t.get("c"), pct=t.get("d1"))
            for f in FIYAT:
                if t.get(f) is not None:
                    V[f][k][j] = float(f"{t[f]:.5g}")
            var_[k].append(j)
            al[k].append(3 if i + 1 < len(days) and x.z[c] > i else 0)
    r = [rs[c] for c in codes]
    sn = {c: yurtdisi.snap(r_["grp"] if r_["kind"] == "INT" else "US")[1].get(c) or {} for c, r_ in zip(codes, r)}
    gun = {"d": [days[i] for i in at], "kod": codes, "var": var_, "al": al, "sektor": [sn[c].get("sector") or "" for c in codes], "kol": [sn[c].get("ind") or "" for c in codes], "ulke": [sn[c].get("ctry") or "" for c in codes],
           "tablosuz": [], "temettu": [], "gunler": days, "uye": len(rs), "ad": h.ad, "endeksli": x.endeksli, "temettulu": bool(((inst.get(h.w) or {}).get("meta") or {}).get("tr")), "ccy": h.b.ccy}
    _yaz(on, f"{DKOD}.{gun['d'][-1]}", gun, {f: [[v[j] for j in q] for v, q in zip(V[f], var_)] for f in FIYAT})
    return {"gun": len(at), "pay": len(codes)}


_d: Dict[str, Tuple[str, Gecmis, Dis, dict]] = {}


def dunya(id: str) -> Optional[Tuple[Gecmis, Dis, dict]]:
    """Hazır dünya geçmişi: (tablo, seriler, bilgisi); kurulmamışsa ya da programın hesabı değişmişse None."""
    r = mdb.row("SELECT as_of,fetched FROM kv WHERE k=?", BIT + f"w:{id}:gun")
    if not r or not (r["as_of"] or "").startswith(DKOD + "."):
        return None
    tag = f"{r['as_of']}/{r['fetched']}"
    with _lock:
        if id not in _d or _d[id][0] != tag:
            z, c = cache.read(BIT + f"w:{id}:gun"), cache.read(BIT + f"w:{id}:c")
            if not z or not c:
                return None
            by = {k: dict(zip(*q)) for k, q in c[0].items()}
            E = by.pop("", {})
            _d.clear()                                       # bellekte tek endeks
            _d[id] = (tag, Gecmis(z[0], z[2], z[1], f"w:{id}:"), Dis({"d": z[0]["gunler"], "c": {k: [q.get(d) for d in z[0]["gunler"]] for k, q in by.items()}}, E), {k: z[0][k] for k in ("uye", "ad", "endeksli", "temettulu", "ccy")})
        return _d[id][1:]


def dunyalar() -> List[str]:
    """Bir kez açılmış, tablosu hazır evrenler"""
    a = len(BIT) + 2
    return [k[a:-4] for k, in mdb.tuples("SELECT k FROM kv WHERE substr(k,1,?)=? AND substr(k,-4)=':gun'", a, BIT + "w:")]


def dunya_bayat(id: str) -> bool:
    """Bir ay döndüyse yenilenir; fiyatlar programın kendi serisinden uzadığı için ağ gerekmez."""
    x = mdb.row("SELECT as_of,fetched FROM kv WHERE k=?", BIT + f"w:{id}:gun")
    if not x or not (x["as_of"] or "").startswith(DKOD + "."):
        return True
    a, t = int(x["as_of"].rpartition(".")[2]), tr.to_date(surum.last() or 20000101)
    return (t.year * 12 + t.month) - (a // 10000 * 12 + a // 100 % 100) > 1 and time.time() - x["fetched"] > 86400

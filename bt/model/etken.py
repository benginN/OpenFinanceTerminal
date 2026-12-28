"""Faiz, kur, petrol, altın ya da borsa oynarsa ne olur: duyarlık ölçümlerinin tek yeri. NEOLUR, STRS, SEKT ve BETA buradan okur.

Ölçü 2012'den beri haftalık değişimdir: fiyatlarda logaritmik %, faizde puan. Aynı soru iki türlü sorulabilir ve cevapları başkadır:
  birlikte   faiz oynarken ötekiler geçmişte nasıl oynadıysa öyle oynar: varlığın yalnız oynatılan etkenlere regresyonu
  yalnız     ötekiler yerinde durur: bütün etkenlere regresyon
İkisi tek işlevin iki girdisidir: etki(T, A, {"faiz": 1}) ile etki(T, A, {"faiz": 1, "kur": 0, "petrol": 0, …}). Bu yüzden iki ekran aynı soruya iki sayı veremez.

Aralık iki belirsizliği toplar: ölçümün standart hatası ve ilişkinin yıldan yıla değişmesi (DerSimonian ve Laird, 1986). Yalnız ilki kullanılsa aralık yanıltır: faizle
S&P 500'ün ilişkisi 2012–2021'de artı, sonrasında eksidir ve standart hata bunu görmez. Merkez, bütün yılların ortak regresyonudur; son beş yılla ya da yılların ortalamasıyla
kurulan merkez sonraki yılı daha kötü kestirdi.

2018–2026'nın her yılı yalnız kendinden önceki yıllarla ölçülerek sınandı (sektörler ve etkenler, ABD, Türkiye, Almanya; 5.900 ölçüm): %80 için kurulan aralık yılların %76'sında tuttu,
bu yüzden ekran "dört yılın üçünde" der. Yönü belirgin sayılan satırların yönü ertesi yıl birlikte %79, yalnız %73 oranında çıktı; belirsizlerinki %65 ve %51. "Yılların beşte
dördünde aynı yöndeydi" ölçütü denendi ve bırakıldı: yalnız onunla belirgin sayılacak satırlar %70 ve %51 tutturdu.

Bir yıllık fiyatı olan hisse (yabancıların çoğu) kendi başına ölçülemez. Onun duyarlığı sektör fonununkinden ya da endeksinkinden beta ile bulunur; hissenin kendi
son bir yılı buna Bayes ağırlığıyla eklenir (düzenli regresyon): kendi verisi ne kadar gürültülüyse benzerlerine o kadar yakın kalır. Bir yıllık betanın yalnız bir kısmı
sonraki yıla kalır: BIST'te 2016–2025 arası 1.700 hisse-yılda sonraki yılın betasına eğim 0,44'tür, ölçüm hatasının açıkladığı küçülme 0,78. Aradaki fark KALAN'dır.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from bisect import bisect_left
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import cache, cal, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData
from ..sources import yahoo
from . import bars, borsa, inst, kiyas, market, reg, stats, surum, uzun, yurtdisi

SURUM = 2
BAS = 201201                                         # ilk hafta: bütün etkenlerin ortak başlangıcı
AZ = 26                                              # yılın sayılması için en az hafta
ENAZ = 60                                            # ölçüm için en az hafta
UZUN_YIL = 5                                         # hisse bu kadar tam yılı varsa doğrudan ölçülür
YARIM = 26                                           # benzer dönemlerin uzunluğu, hafta
KALAN = 0.56                                         # bir yıllık ölçümün, gürültüsü ayıklandıktan sonra ertesi yıla kalan payı
SPDR = {"Teknoloji": "XLK", "Finans": "XLF", "Sağlık": "XLV", "Döngüsel tüketim": "XLY", "İletişim": "XLC", "Sanayi": "XLI", "Temel tüketim": "XLP", "Enerji": "XLE", "Kamu hizmetleri": "XLU", "Malzeme": "XLB", "Gayrimenkul": "XLRE"}
# Depodaki geçmişten eskisi: 2000–2002, 2008 ve 1980'lerin faiz dalgaları için
ESKI = {"W:SPX": "^GSPC", "CMD:XAUUSD": "GC=F", "FX:DXY": "DX-Y.NYB", **{"US:" + k: k for k in SPDR.values()}}
ESKI_IX = {"W:DAX": "^GDAXI", "W:UKX": "^FTSE", "W:CAC": "^FCHI", "W:SX5E": "^STOXX50E", "W:HSI": "^HSI", "W:SPTSX": "^GSPTSE", "W:AS51": "^AXJO", "W:KOSPI": "^KS11", "W:IBOV": "^BVSP", "W:SMI": "^SSMI", "W:AEX": "^AEX", "W:IBEX": "^IBEX",
           "W:TWSE": "^TWII", "W:NIFTY": "^NSEI", "W:MEXBOL": "^MXX"}
AVRO = ("FR", "IT", "ES", "NL", "BE", "AT", "IE", "PT", "FI", "GR", "EE", "LV", "LT")
SABIT = ("HKD", "AED", "SAR", "QAR")                  # dolara bağlı para: kuru oynamaz, yerine dolar endeksi


class Etken(NamedTuple):
    k: str                       # faiz, kur, petrol, altin, borsa, abd, iki, sp, vix
    ad: str
    sym: str
    puan: bool                   # puanla mı (faiz), yüzdeyle mi


MAKRO = ("faiz", "abd", "kur", "petrol", "altin")    # hissenin sektöründen ayrı ölçülenler; borsa etkisi betayla gelir


def kume(u: str) -> List[Etken]:
    """Ülkenin etkenleri. Kendi on yıllık faizinin geçmişi yoksa avro bölgesinde Almanya'nınki, ötekilerde ABD'ninki."""
    b = borsa.need(u)
    own = {"GB": "UK10Y"}.get(u, u + "10Y")
    own = own if u == "US" or _dolu("RT:" + own) else "DE10Y" if u in AVRO else "US10Y"
    kur = next((p for p in ("FX:" + b.ccy + "USD", "FX:USD" + b.ccy) if inst.get(p)), "") if b.ccy not in ("USD", *SABIT) else ""
    nm = {"US10Y": "ABD", "DE10Y": "Almanya"}.get(own, b.country)
    out = [Etken("faiz", f"{nm} 10 yıllık faizi", "RT:" + own, True), Etken("kur", str((inst.get(kur) or {}).get("name") or kur) if kur else "Dolar endeksi", kur or "FX:DXY", False), Etken("petrol", "Brent petrol", "CMD:BRENT", False),
           Etken("altin", "Ons altın", "CMD:XAUUSD", False), Etken("borsa", "BIST 100" if u == "TR" else kiyas.short(b.idx) if b.idx else "S&P 500", b.idx or "W:SPX", False)]
    if own == "US10Y":
        out.append(Etken("iki", "ABD 2 yıllık faizi", "RT:US2Y", True))
    else:
        out.append(Etken("abd", "ABD 10 yıllık faizi", "RT:US10Y", True))
    if out[4].sym != "W:SPX":
        out.append(Etken("sp", "S&P 500", "W:SPX", False))
    return out + [Etken("vix", "VIX", "W:VIX", False)]


def _dolu(sym: str, n: int = 52 * UZUN_YIL) -> bool:
    i = inst.iid(sym)
    return bool(i) and ((mdb.val("SELECT COUNT(*) FROM wbars WHERE inst=?", i) or 0) >= n or (mdb.val("SELECT COUNT(*) FROM bars WHERE inst=?", i) or 0) >= 5 * n)


def ulkeler() -> List[str]:
    """Endeksinin ve kurunun en az beş yıllık geçmişi olan borsalar: ötekilerde yıldan yıla değişme ölçülemez."""
    return [b.id for b in borsa.every() if b.idx and _dolu(b.idx)]


# --- fiyat geçmişi -----------------------------------------------------------------------------------------------------
_mem: Dict[tuple, Tuple[float, Any]] = {}


def _bir(key: tuple, f, ttl: float = 1800.0):
    """Aynı gün içinde bir daha hesaplanmaz."""
    key = (cal.today(), surum.rev(), *key)
    x = _mem.get(key)
    if x is None or time.time() - x[0] > ttl:
        x = (time.time(), f())
        if len(_mem) > 400:
            _mem.clear()
        _mem[key] = x
    return x[1]


def _anahtar(sym: str) -> str:
    return ("etken:uzun:" if sym in ESKI or sym in ESKI_IX else "etken:hisse:") + sym


def eski(sym: str) -> Tuple[List[int], List[float]]:
    """Depodaki günlük kayıttan önceki kapanışlar (uzat indirir); yoksa boş."""
    x = cache.read(_anahtar(sym))
    return (x[0]["d"], x[0]["c"]) if x else ([], [])


def _kod(s: str) -> str:
    """Eski günlük kapanışların sorulacağı Yahoo kodu; gerekmeyen seride boş."""
    return ESKI.get(s) or ESKI_IX.get(s) or (yurtdisi.codes(inst.need(s))[1] if haftalik(s) else "")


def haftalik(sym: str) -> int:
    """Yabancı hissede günlük kapanışların başladığı gün, öncesi yalnız haftalıksa; değilse 0. O yılların uçları birkaç gün kayar, haftanın değişimi tek güne yazılır."""
    r = inst.get(sym)
    if not r or r["kind"] not in inst.FOREIGN or eski(sym)[0]:
        return 0
    d = mdb.val("SELECT MIN(d) FROM bars WHERE inst=?", r["id"])
    return d if d and mdb.val("SELECT 1 FROM wbars WHERE inst=? AND d<? LIMIT 1", r["id"], d) else 0


def _indir(syms: Sequence[str]) -> bool:
    for s in syms:
        try:
            v = yahoo.chart(_kod(s), "max")
        except FetchError as e:
            if e.kind != "NOTFOUND":
                raise
            v = {"bars": [], "meta": {"off": 0}}
        i = inst.iid(s)
        first = mdb.val("SELECT MIN(d) FROM bars WHERE inst=?", i) or mdb.val("SELECT MIN(d) FROM wbars WHERE inst=?", i) or 99999999
        q = {tr.ymd(tr.utc(x["t"] + v["meta"]["off"])): x["c"] for x in v["bars"]}
        ds = sorted(d for d in q if 19800101 <= d <= first + 100)                                 # yüz: ölçek ortak günlerden bulunur
        cache.write(_anahtar(s), {"d": ds, "c": [round(q[d], 6) for d in ds]}, "Yahoo")
    _mem.clear()
    return bool(syms)


def eski_say(hisse: bool = False) -> int:
    """İnmiş eski serilerin sayısı: saklanan hesaplar yenisi gelince eskir. hisse: tek tek hisselerinkiler de sayılır."""
    return mdb.val("SELECT COUNT(*) FROM kv WHERE substr(k,1,11)='etken:uzun:' OR ? AND substr(k,1,12)='etken:hisse:'", int(hisse)) or 0


def uzat(syms: Iterable[str]) -> bool:
    """Eski kapanışları arkada indirir; geçmiş değişmediği için bir kez alınır. Dönen: daha inmemiş olan var."""
    todo = [s for s in dict.fromkeys(syms) if inst.get(s) and not cache.read(_anahtar(s)) and _kod(s)]
    if todo:
        req.run("etken:uzun", lambda: _indir(todo), wait=0, again=6 * 3600, thread=True)
    return bool(todo)


def eskiler(T: Taban) -> List[str]:
    """Ülkenin ekranında 2012 öncesi de işe yarayan seriler."""
    return ["W:SPX", "CMD:XAUUSD", "FX:DXY", *(["US:" + k for k in SPDR.values()] if T.u == "US" else [e.sym for e in T.es if e.k == "borsa"])]


def gunluk(sym: str) -> Tuple[List[int], List[float]]:
    """En uzun kapanış serisi: günlük kayıt, öncesi indirilen eski kapanışlar, o da yoksa haftalık. BIST hissesinde temettü dahil."""
    def f():
        r = inst.get(sym)
        if not r:                                                                                 # yeni kurulumda daha tanınmayan seri
            return [], []
        k = r["kind"]
        if k in ("EQ", "ETF"):
            h = bars.long_hist(sym, 0, "all")[0]
        else:
            h = bars.hist(sym, 0, fresh=False)
        faiz = k == "RT"                                                                          # Almanya'nın faizi 2019–2021'de eksiydi
        q = [(d, c) for d, c in zip(h["d"], h["c"]) if c is not None and (faiz or c > 0)]
        if not q and k in inst.FOREIGN:
            q = list(zip(*yurtdisi.closes(sym)))
        if k in ("EQ", "ETF", "IDX", "FON"):
            return [d for d, _ in q], [c for _, c in q]
        first = q[0][0] if q else 99999999
        w = [(uzun.friday(d) if s == bars.SRC["cnbc"] else d, c) for d, c, s in mdb.tuples("SELECT d,c,src FROM wbars WHERE inst=? AND c IS NOT NULL AND d<? ORDER BY d", r["id"], first)]
        w = [x for x in w if x[0] < first and (faiz or x[1] > 0)]
        if len(w) > 3 and (tr.to_date(w[-1][0]) - tr.to_date(w[0][0])).days > 12 * len(w):       # ay ya da çeyrek adımlı eski geçmiş haftalık ölçüme girmez
            w = []
        q = w + q
        ed, ec = eski(sym)
        if ed and q:
            by = dict(q)
            j = next((j for j in range(len(ed) - 1, -1, -1) if ed[j] in by), None)               # bölünme ve ayrılma iki kaynakta başka işlenmiş olabilir: ortak günün oranıyla bağlanır
            if j is not None:
                m = by[ed[j]] / ec[j]
                q = [(d, c * m) for d, c in zip(ed, ec) if d < first] + [x for x in q if x[0] >= first]
        return [d for d, _ in q], [c for _, c in q]
    return _bir(("gun", sym, bars._state(sym)), f)


def son_hafta() -> int:
    """Bitmiş son hafta. Süren hafta ölçüme girmez, yoksa sayılar her gün oynardı."""
    t = cal.date()
    return bars.bucket(tr.ymd(t if t.weekday() >= 5 else t - dt.timedelta(days=t.weekday() + 1)), "W")


def hafta(sym: str) -> Dict[int, float]:
    """Hafta → son kapanış."""
    return _bir(("hafta", sym, bars._state(sym)), lambda: haftala(*gunluk(sym)))


def haftala(ds: Sequence[int], cs: Sequence[float]) -> Dict[int, float]:
    return {bars.bucket(d, "W"): c for d, c in zip(ds, cs)}


def ardisik(a: int, b: int) -> bool:
    return b - a == 1 or b % 100 == 1 and a % 100 >= 52 and b // 100 - a // 100 == 1


def adim(w: Dict[int, float], puan: bool = False) -> Dict[int, float]:
    """Art arda iki haftanın değişimi, logaritmik % ya da puan; arada boş hafta varsa atlanır."""
    ks = sorted(w)
    return {b: w[b] - w[a] if puan else 100 * math.log(w[b] / w[a]) for a, b in zip(ks, ks[1:]) if ardisik(a, b) and (puan or w[a] > 0 and w[b] > 0)}


# --- ölçüm -------------------------------------------------------------------------------------------------------------
# Her varlık yıl yıl çapraz toplamlarıyla saklanır: herhangi bir etken kümesinin regresyonu, hem ortak hem yıl yıl, bunlardan tam olarak çıkar. Tarayıcı aynı toplamları alır ve
# kaydırınca aynı hesabı yapar (web/js/panels/neolur.js). Yılın toplamı: Z = [1, etkenler] için Z'Z'nin üst üçgeni; varlığınki Z'y ve sonunda y'y.
def _zz(X: Sequence[Sequence[float]]) -> List[float]:
    k = len(X[0]) + 1
    Z = [[1.0] * len(X)] + [[r[j] for r in X] for j in range(k - 1)]
    return [math.fsum(a * b for a, b in zip(Z[i], Z[j])) for i in range(k) for j in range(i, k)]


def _yer(i: int, j: int, k: int) -> int:
    """Üst üçgende (i, j)'nin yeri; k = etken sayısı + 1."""
    if i > j:
        i, j = j, i
    return i * k - i * (i - 1) // 2 + j - i


class Taban:
    """Bir ülkenin etkenleri: haftalık değişimleri, yıl yıl toplamları, bugünkü düzeyleri."""

    def __init__(self, u: str):
        self.u, es = u, kume(u)
        A = {e.k: {w: v for w, v in adim(hafta(e.sym), e.puan).items() if BAS <= w <= son_hafta()} for e in es}
        n = max((len(a) for a in A.values()), default=0)
        self.es = [e for e in es if len(A[e.k]) >= max(ENAZ, 0.6 * n)]                         # geçmişi inmemiş etken ölçümden düşer, ötekiler kısalmaz
        if not self.es or not any(e.k == "borsa" for e in self.es):
            raise NoData("Endeks ve faiz geçmişi daha inmedi", "İlk açılıştan sonra birkaç dakika sürer; gelince ekran kendiliğinden dolar.")
        ws = sorted(set.intersection(*(set(A[e.k]) for e in self.es)))
        self.x = {w: [A[e.k][w] for e in self.es] for w in ws}
        self.yil: Dict[int, List[int]] = {}
        for w in ws:
            self.yil.setdefault(w // 100, []).append(w)
        self.yil = {y: q for y, q in self.yil.items() if len(q) >= AZ}
        if sum(map(len, self.yil.values())) < ENAZ:
            raise NoData("Bu ülkenin ölçüme yetecek ortak geçmişi yok")
        self.zz = {y: _zz([self.x[w] for w in q]) for y, q in self.yil.items()}
        self.no = {e.k: i for i, e in enumerate(self.es)}
        self.ters: Dict[tuple, Any] = {}
        self.sd = {e.k: stats.std([self.x[w][i] for q in self.yil.values() for w in q]) or 0.0 for i, e in enumerate(self.es)}

    def etken(self, k: str) -> Olcu:
        """Etkenin kendisi bir varlık gibi: öteki etken oynayınca o ne yapar."""
        i, n = self.no[k] + 1, len(self.es) + 1
        return Olcu({y: [z[_yer(i, j, n)] for j in range(n)] + [z[_yer(i, i, n)]] for y, z in self.zz.items()}, {}, self.es[i - 1].puan)


def taban(u: str) -> Taban:
    return _bir(("taban", u), lambda: Taban(u))


class Olcu(NamedTuple):
    """Doğrudan ölçülen varlık. y: yıl → [Z'y…, y'y]; x: haftaları etkenlerinkinden eksik yılın kendi Z'Z'si."""
    y: Dict[int, List[float]]
    x: Dict[int, List[float]]
    puan: bool = False

    def json(self) -> dict:
        kes = lambda v: [float(f"{a:.7g}") for a in v]
        return {"y": {str(k): kes(v) for k, v in self.y.items()}, **({"x": {str(k): kes(v) for k, v in self.x.items()}} if self.x else {}), **({"p": 1} if self.puan else {})}


def olc(T: Taban, y: Dict[int, float], puan: bool = False) -> Optional[Olcu]:
    """y: hafta → değişim (adim). Yeterli geçmiş yoksa None."""
    v, x = {}, {}
    for yr, ws in T.yil.items():
        q = [w for w in ws if w in y]
        if len(q) < AZ:
            continue
        Y = [y[w] for w in q]
        v[yr] = [math.fsum(Y)] + [math.fsum(T.x[w][j] * a for w, a in zip(q, Y)) for j in range(len(T.es))] + [math.fsum(a * a for a in Y)]
        if len(q) < len(ws):
            x[yr] = _zz([T.x[w] for w in q])
    return Olcu(v, x, puan) if v and sum((x.get(k) or T.zz[k])[0] for k in v) >= ENAZ else None


_T90 = (3.078, 1.886, 1.638, 1.533, 1.476, 1.440, 1.415, 1.397, 1.383, 1.372, 1.363, 1.356, 1.350, 1.345)


YON = 0.8416 / 1.2816                                # aralığın yarısının bu katından büyük etkinin yönü %80 olasılıkla doğrudur


def t80(g: int) -> float:
    """g yıldan bulunan %80 aralığın katsayısı (Student t)."""
    n = max(1, g - 1)
    return _T90[n - 1] if n <= len(_T90) else 1.2816 + 0.89 / n


class Etki(NamedTuple):
    v: float                     # beklenen değişim: fiyatta logaritmik %, faizde puan
    h: float                     # aralığın yarısı, aynı birimle
    yil: int                     # kaç yılda ayrı ayrı ölçüldü
    ayni: int                    # bunların kaçında yön aynıydı
    puan: bool = False

    @property
    def belirsiz(self) -> bool:
        """Yönün doğru çıkma olasılığı %80'in altında: geçmiş ayırt edemiyor."""
        return abs(self.v) < YON * self.h

    def yuzde(self) -> Tuple[float, float, float]:
        """(değişim, aralığın altı, üstü): fiyatta %, faizde puan."""
        f = (lambda a: a) if self.puan else ustel
        return f(self.v), f(self.v - self.h), f(self.v + self.h)


def ustel(v: float) -> float:
    return (math.exp(min(v, 500.0) / 100) - 1) * 100


def log100(p: float) -> float:
    """% değişim → logaritmik %"""
    return 100 * math.log(max(1e-6, 1 + p / 100))


def _coz(z: Sequence[float], y: Sequence[float], ix: Sequence[int], x: Sequence[float], k: int, bel: Optional[dict] = None, key: tuple = ()) -> Optional[Tuple[float, float]]:
    """(Σ b·x, varyansı): y'nin ix etkenlerine regresyonundan. bel: aynı haftalarda ölçülen varlıkların ortak ters matrisi."""
    m = [0] + [i + 1 for i in ix]
    n, s = z[0], [math.sqrt(z[_yer(i, i, k)]) for i in m]
    if n < len(m) + 11 or not all(s):
        return None
    q = bel.get(key) if bel is not None else None
    if q is None:
        q = reg.inverse([[z[_yer(i, j, k)] / (s[a] * s[b]) for b, j in enumerate(m)] for a, i in enumerate(m)])
        if q is None:
            return None
        if bel is not None:
            bel[key] = q
    v, X = [y[i] / s[a] for a, i in enumerate(m)], [0.0] + [w / s[a + 1] for a, w in enumerate(x)]
    b = [math.fsum(q[i][j] * v[j] for j in range(len(m))) for i in range(len(m))]
    rss = max(0.0, y[-1] - math.fsum(p * w for p, w in zip(b, v)))
    rss = 0.0 if rss < 1e-9 * y[-1] else rss
    return math.fsum(p * w for p, w in zip(b, X)), rss / (n - len(m)) * math.fsum(X[i] * q[i][j] * X[j] for i in range(len(m)) for j in range(len(m)))


def etki(T: Taban, A: Olcu, s: Dict[str, float]) -> Optional[Etki]:
    """s: oynatılan etkenler, logaritmik % ya da puan. Sözlükte olmayan etken geçmişteki gibi kendiliğinden oynar, 0 yazılan yerinde durur."""
    ks = [k for k in s if k in T.no]
    if not ks:
        return Etki(0.0, 0.0, 0, 0, A.puan)
    ix, x, k = [T.no[a] for a in ks], [s[a] for a in ks], len(T.es) + 1
    z = {y: A.x.get(y) or T.zz[y] for y in A.y}
    t = tuple(ix)
    tum = _coz([math.fsum(q) for q in zip(*z.values())], [math.fsum(q) for q in zip(*A.y.values())], ix, x, k, *(() if A.x else (T.ters, (tuple(A.y), t))))
    if tum is None:
        return None
    e, var = tum
    q = [c for c in (_coz(z[y], A.y[y], ix, x, k, *(() if y in A.x else (T.ters, (y, t)))) for y in A.y) if c and c[1] > 0]
    t2 = _dl(q) if var > 0 else 0.0
    return Etki(e, t80(len(q)) * math.sqrt(var + t2), len(q), sum(1 for a, _ in q if a * e > 0), A.puan)


def _dl(q: Sequence[Tuple[float, float]]) -> float:
    """Yıllar arası varyans (DerSimonian–Laird): yıl yıl ölçülen etkilerin, kendi ölçüm hatalarının açıklayamadığı saçılması."""
    if len(q) < 2:
        return 0.0
    w = [1 / v for _, v in q]
    sw = math.fsum(w)
    m = math.fsum(a * b for (a, _), b in zip(q, w)) / sw
    c = sw - math.fsum(b * b for b in w) / sw
    return max(0.0, (math.fsum(b * (a - m) ** 2 for (a, _), b in zip(q, w)) - (len(q) - 1)) / c) if c > 0 else 0.0


def hareket(T: Taban, s: Dict[str, float]) -> Dict[str, Etki]:
    """Bütün etkenlerin hareketi: oynatılan verildiği gibi, ötekiler geçmişte ona nasıl eşlik ettiyse."""
    out = {}
    for e in T.es:
        q = Etki(s[e.k], 0.0, 0, 0, e.puan) if e.k in s else etki(T, T.etken(e.k), s)
        out[e.k] = q or Etki(0.0, 0.0, 0, 0, e.puan)
    return out


# --- bir yıllık fiyatı olan varlık ----------------------------------------------------------------------------------------
class Vekil(NamedTuple):
    """Kendi uzun geçmişi olmayan varlık: beta × taban varlık + kendi son bir yılından gelen ek duyarlık."""
    ana: str                     # taban varlığın sembolü
    b: float
    g: Dict[str, float]          # etken → ek duyarlık
    v: Dict[str, float]          # etken → ek duyarlığın varyansı; "" betanınki

    def json(self) -> dict:
        kes = lambda q: {k: float(f"{a:.4g}") for k, a in q.items()}
        return {"ana": self.ana, "b": round(self.b, 4), "g": kes(self.g), "v": kes(self.v)}


def vekil_etki(A: Vekil, ana: Etki, m: Dict[str, Etki]) -> Etki:
    v = A.b * ana.v + math.fsum(g * m[k].v for k, g in A.g.items() if k in m)
    s = math.fsum(a * m[k].v ** 2 for k, a in A.v.items() if k in m) + A.v.get("", 0.0) * ana.v ** 2
    return Etki(v, math.sqrt((A.b * ana.h) ** 2 + (1.2816 ** 2) * s), 0, 0, False)


H5, ORT = 5, (2 * 5 * 5 + 1) / (3 * 5)               # beş günlük örtüşen değişim; örtüşmenin standart hata karesini büyütme oranı


class Yil:
    """Son bir yılın beş günlük değişimleri: borsalar farklı saatte kapandığı için bir günlük değişim ilişkiyi eksik ölçer."""

    def __init__(self, T: Taban, ana: str):
        t0 = tr.ymd(cal.date() - dt.timedelta(days=372))
        ds, cs = gunluk(ana)
        i = bisect_left(ds, t0)
        self.d = ds[i:]
        self.ana, self.ks = ana, [e.k for e in T.es if e.k in MAKRO]
        self.X: List[List[float]] = []
        cols = [self._adim(cs[i:], False)] + [self._adim(self._hiza(*gunluk(e.sym)), e.puan) for e in T.es if e.k in MAKRO]
        ok = [k for k, c in enumerate(cols) if sum(v is not None for v in c) > 0.8 * len(c)]
        self.ks = [self.ks[k - 1] for k in ok if k]
        self.cols = [cols[k] for k in ok] if ok and ok[0] == 0 else []

    def _hiza(self, ds: Sequence[int], cs: Sequence[float], most: int = 7) -> List[Optional[float]]:
        f = bars.asof(list(ds), list(cs), most)
        return [f(d) for d in self.d]

    @staticmethod
    def _adim(c: Sequence[Optional[float]], puan: bool) -> List[Optional[float]]:
        return [None if a is None or b is None or not puan and (a <= 0 or b <= 0) else b - a if puan else 100 * math.log(b / a) for a, b in zip(c, c[H5:])]

    def olc(self, ds: Sequence[int], cs: Sequence[float], on: Optional[Dict[str, float]] = None, kalan: float = KALAN) -> Optional[Tuple[List[float], List[float]]]:
        """(katsayılar, varyansları): önce beta, sonra ks sırasıyla ekler. on: önsel (onsel); verilmezse düzensiz en küçük kareler."""
        if not self.cols:
            return None
        y = self._adim(self._hiza(ds, cs), False)
        q = [i for i in range(len(y)) if y[i] is not None and all(c[i] is not None for c in self.cols)]
        if len(q) < 100:
            return None
        k = len(self.cols)
        Z = [[1.0] * len(q)] + [[c[i] for i in q] for c in self.cols]                                           # type: ignore[misc]
        Y = [y[i] for i in q]
        g = [[math.fsum(a * b for a, b in zip(Z[i], Z[j])) for j in range(k + 1)] for i in range(k + 1)]         # type: ignore[operator]
        zy = [math.fsum(a * b for a, b in zip(c, Y)) for c in Z]                                                # type: ignore[operator]
        m = reg.inverse(g)
        if m is None:
            return None
        b = [math.fsum(m[i][j] * zy[j] for j in range(k + 1)) for i in range(k + 1)]
        s2 = max(1e-9, (math.fsum(a * a for a in Y) - math.fsum(p * w for p, w in zip(b, zy))) / (len(q) - k - 1)) * ORT          # type: ignore[operator]
        if on is None:
            return b[1:], [m[i][i] * s2 for i in range(1, k + 1)]
        orta = [0.0, on.get("orta", 1.0)] + [0.0] * (k - 1)
        t2 = [0.0] + [max(1e-9, on.get(e, 0.09 if e == "beta" else 0.0)) for e in ["beta", *self.ks]]
        m = reg.inverse([[g[i][j] / s2 + (1 / t2[i] if i == j and i else 0.0) for j in range(k + 1)] for i in range(k + 1)])
        if m is None:
            return None
        zy = [zy[i] / s2 + (orta[i] / t2[i] if i else 0.0) for i in range(k + 1)]
        b = [math.fsum(m[i][j] * zy[j] for j in range(k + 1)) for i in range(k + 1)]
        return [orta[i] + kalan * (b[i] - orta[i]) for i in range(1, k + 1)], [kalan ** 2 * m[i][i] + (1 - kalan ** 2) * t2[i] for i in range(1, k + 1)]


def yil(T: Taban, ana: str) -> Yil:
    return _bir(("yil", T.u, ana), lambda: Yil(T, ana))


def onsel(xs: Sequence[Tuple[List[str], List[float], List[float]]]) -> Dict[str, float]:
    """Hisseler arası gerçek varyans (beta ve ekler) ile ortanca beta: görülen saçılmadan ölçüm hatası çıkarılır. Uçlardaki birkaç hisse belirlemesin diye çeyrekler arasından."""
    out: Dict[str, float] = {}
    for k in ["beta", *sorted({k for ks, _, _ in xs for k in ks})]:
        q = [(g[i], v[i]) for ks, g, v in xs for i in [0 if k == "beta" else ks.index(k) + 1 if k in ks else -1] if i >= 0]
        if len(q) < 20:
            continue
        a = [g for g, _ in q]
        iq = (stats.quantile(a, 0.75) or 0) - (stats.quantile(a, 0.25) or 0)
        out[k] = max(0.0, (iq / 1.349) ** 2 - (stats.median([v for _, v in q]) or 0))
        if k == "beta":
            out["orta"] = stats.median(a) or 1.0
    return out


def fonu(r: dict) -> str:
    """ABD hissesinin uzun geçmişi olan sektör fonu; yoksa boş."""
    k = "US:" + SPDR.get(r.get("sector") or "", "") if r.get("kind") == "US" and r.get("grp") not in inst.FUNDS else ""
    return k if len(k) > 3 and k != r.get("sym") and _dolu(k) else ""


def ana_of(T: Taban, r: dict) -> str:
    """Hissenin taban varlığı: ABD'de sektör fonu, BIST'te sektör endeksi, ötekilerde borsanın endeksi (sektörlerin uzun geçmişi yok)."""
    if fonu(r):
        return fonu(r)
    if r["kind"] == "EQ":
        s = inst.sector_index(r.get("sector"))
        if s and _dolu("IDX:" + s):
            return "IDX:" + s
    return next(e.sym for e in T.es if e.k == "borsa")


def yillik(sym: str) -> Tuple[List[int], List[float]]:
    """Son bir yılın kapanışları; yabancı hissede toplu inen seri, yoksa kendi geçmişi."""
    d, c = yurtdisi.closes(sym) if sym.split(":")[0] in inst.FOREIGN else ([], [])
    return (d, c) if d else gunluk(sym)


def dogrudan(T: Taban, sym: str) -> Optional[Olcu]:
    """Uzun geçmişi olan varlığın kendi ölçümü; beş tam yılı yoksa None."""
    A = olc(T, adim(hafta(sym), sym.startswith("RT:")), sym.startswith("RT:"))
    return A if A and len(A.y) >= min(UZUN_YIL, len(T.yil)) else None


def varlik(T: Taban, sym: str, on: Optional[Dict[str, float]] = None) -> Any:
    """Varlığın ölçümü: Olcu ya da Vekil; ikisi de olmuyorsa None. Bütün ekranlar buradan alır: aynı hissenin iki ekranda iki duyarlığı olmaz."""
    k = next((e.k for e in T.es if e.sym == sym), None)
    if k:
        return T.etken(k)
    A, r = _bir(("dogrudan", T.u, sym), lambda: dogrudan(T, sym)), inst.get(sym)
    if A or not r or r["kind"] not in ("EQ", "US", "INT", "FON", "ETF"):
        return A
    a = ana_of(T, r)
    if a == sym:
        return None
    if on is None:
        on = (paket(T.u, 0) or {}).get("on")

    def f():
        Y = yil(T, a)
        q = Y.olc(*yillik(sym), on=on or {})
        return Vekil(a, q[0][0], dict(zip(Y.ks, q[0][1:])), dict(zip(["", *Y.ks], q[1]))) if q else None
    return f() if on is None else _bir(("vekil", T.u, sym), f)                                 # önseller ülkenin paketindedir: paket hazır değilken bulunan sayı saklanmaz


def sonuc(T: Taban, A: Any, s: Dict[str, float], m: Optional[Dict[str, Etki]] = None) -> Optional[Etki]:
    """Olcu ya da Vekil için etki."""
    if isinstance(A, Vekil):
        a = varlik(T, A.ana)
        q = sonuc(T, a, s, m) if a else None
        return vekil_etki(A, q, m or hareket(T, s)) if q else None
    return etki(T, A, s) if A else None


def aciklanan(T: Taban, A: Olcu, ks: Sequence[str]) -> Optional[float]:
    """Haftalık değişimlerin ks etkenleriyle birlikte açıklanan payı, %."""
    k, m = len(T.es) + 1, [0] + [T.no[a] + 1 for a in ks]
    z, y = [[math.fsum(q) for q in zip(*xs)] for xs in ([A.x.get(j) or T.zz[j] for j in A.y], A.y.values())]
    q, top = reg.inverse([[z[_yer(i, j, k)] for j in m] for i in m]), y[-1] - y[0] ** 2 / z[0]
    return None if q is None or top <= 0 else max(0.0, (math.fsum(y[i] * q[a][b] * y[j] for a, i in enumerate(m) for b, j in enumerate(m)) - y[0] ** 2 / z[0]) / top * 100)


def duyarlik(T: Taban, A: Any, cik: Sequence[str] = ()) -> List[Tuple[Etken, Etki, Etki]]:
    """[(etken, kendiliğinden, yalnız)]: etken bir birim (%1, faizde 1 puan) artınca varlığın değişimi, iki soruyla. cik: "yalnız"da sabit tutulmayan etkenler."""
    es, out = [e for e in T.es if e.k not in cik], []
    for e in es:
        if e.k == "vix":
            continue
        a, b = (sonuc(T, A, s) for s in ({e.k: 1.0}, dict({j.k: 0.0 for j in es}, **{e.k: 1.0})))
        if a and b:
            out.append((e, a, b))
    return out


# --- on yıllık tahvil ------------------------------------------------------------------------------------------------------
def tahvil(y: float, dy: float, yil_: int = 10) -> Tuple[float, float]:
    """Bugün piyasa faiziyle çıkmış (kuponu faizine eşit, altı ayda bir ödeyen) tahvilin faizi dy puan değişince fiyatı % kaç değişir ve düzeltilmiş süresi, yıl.
    Ölçüm değil hesaptır; belirsizliği yoktur."""
    n, c = 2 * yil_, y / 2

    def px(z: float) -> float:
        r = z / 200
        return math.fsum(c / (1 + r) ** i for i in range(1, n + 1)) + 100 / (1 + r) ** n
    e = 0.01
    return px(max(-1.0, y + dy)) / 100 * 100 - 100, (px(y - e) - px(y + e)) / (2 * e)


# --- benzer dönemler -------------------------------------------------------------------------------------------------------
def donemler(w: Dict[int, float], puan: bool, yon: int, en: int = 14) -> List[Tuple[int, int, float]]:
    """Etkenin yarım yılda yon yönünde en çok oynadığı, üst üste binmeyen dönemler: [(ilk hafta, son hafta, değişim)], büyükten küçüğe.
    Üst üste binen pencereler aynı olayı birkaç kez sayardı."""
    ks = sorted(w)
    q = []
    for i in range(YARIM, len(ks)):
        a, b = ks[i - YARIM], ks[i]
        if abs(_say(b) - _say(a) - YARIM) <= 2 and (puan or w[a] > 0):
            q.append((w[b] - w[a] if puan else (w[b] / w[a] - 1) * 100, i))
    q.sort(key=lambda x: -x[0] * yon)
    out: List[Tuple[int, int, float]] = []
    al: List[int] = []
    for v, i in q:
        if v * yon <= 0 or len(out) >= en:
            break
        if all(abs(i - j) >= YARIM for j in al):
            al.append(i)
            out.append((ks[i - YARIM], ks[i], v))
    return out


def _say(w: int) -> int:
    """ISO haftasının sıra numarası."""
    return dt.date.fromisocalendar(w // 100, w % 100, 1).toordinal() // 7


def _gun(w: int) -> int:
    """Haftanın cuması."""
    return tr.ymd(dt.date.fromisocalendar(w // 100, w % 100, 5))


def _getiri(w: Dict[int, float], a: int, b: int, puan: bool) -> Optional[float]:
    x, y = w.get(a), w.get(b)
    return None if x is None or y is None or not puan and x <= 0 else y - x if puan else (y / x - 1) * 100


def olagan(w: Dict[int, float], puan: bool, a: int) -> Optional[float]:
    """Yarım yıllık değişimin medyanı, a haftasından beri: benzer dönemlerin yanında kıyas."""
    ks = [k for k in sorted(w) if k >= a]
    return stats.median([v for v in (_getiri(w, p, q, puan) for p, q in zip(ks, ks[YARIM:])) if v is not None])


def yasanan(w: Dict[int, float], olay: dict) -> dict:
    """Bir düzey serisinin, paketteki benzer dönemlerin her birinde değişimi: {etken: {"ol": olağan yarım yıl, "+": […], "-": […]}}"""
    c = {k: v for k, v in w.items() if k <= son_hafta()}
    g = lambda d: bars.bucket(d, "W")
    return {k: {"ol": _r(olagan(c, False, g(o["bas"]))), **{y: [_r(_getiri(c, g(x[0]), g(x[1]), False)) for x in o[y]] for y in "+-"}} for k, o in olay.items()} if c else {}


# --- portföy ---------------------------------------------------------------------------------------------------------------
def para(c: str) -> Optional[Dict[int, float]]:
    """Paranın dolara karşı haftalık değişimi; dolar ve dolara sabitlenmiş paralar boş sözlük, kuru olmayan None."""
    if c == "USD" or c in SABIT:
        return {}
    for s, m in (("FX:" + c + "USD", 1), ("FX:USD" + c, -1)):
        if inst.get(s):
            w = adim(hafta(s))
            if w:
                return {k: m * v for k, v in w.items()}
    w, u = (adim(hafta(s)) if inst.get(s) else {} for s in ("FX:" + c + "TRY", "FX:USDTRY"))      # dolar çifti olmayan para lira üzerinden
    return {k: v - u[k] for k, v in w.items() if k in u} or None


def _kendi(T: Taban, sym: str, ccy: str, env) -> Tuple[Dict[int, float], str]:
    """(haftalık değişimler, hangi parayla). Uzun geçmişi olmayan hissede vekilinden; öteki türlerde risk.history'nin vekille tamamladığı TL serisi."""
    from . import kupon, risk
    k = sym.split(":")[0]
    if k in ("NAKIT", "EUB"):                                                                 # eurobondun fiyat geçmişi yok: yalnız kuru oynar
        return {w: 0.0 for w in T.x}, ccy
    if k == "OZEL":
        return {}, ccy
    if k in ("FUT", "OPT"):
        u, usd = risk.under(sym)
        q, c = _kendi(T, u, (inst.get(u) or {}).get("ccy") or "TRY", env) if u else ({}, ccy)
        return q, "" if usd else c                                                            # dolarlı sözleşmede yalnız kâr zarar çevrilir, büyüklük değil
    if k == "BOND":
        m = (lambda p: p.mdur(env.today) if p else None)(kupon.paper(sym))
        return ({w: -m * x[T.no["faiz"]] for w, x in T.x.items()} if m is not None and T.u == "TR" and "faiz" in T.no else {}), ccy
    if sym in ("CMD:GRAMALTIN", "CMD:XAUUSD"):
        return adim(hafta("CMD:XAUUSD")), "USD"
    if k in ("EQ", "US", "INT"):
        H = _yurt(T, sym)
        A = varlik(H, sym)
        if isinstance(A, Vekil):
            a = adim(hafta(A.ana))
            return {w: A.b * a[w] + math.fsum(g * x[H.no[e]] for e, g in A.g.items()) for w, x in H.x.items() if w in a}, ccy
        if A:
            return adim(hafta(sym)), ccy
    elif k in ("FX", "CMD", "CRY", "IDX", "W") and _dolu(sym):
        r = inst.get(sym) or {}
        return adim(hafta(sym)), r.get("ccy") or ccy
    try:
        q = risk.history([sym], 20111225, env)
    except NoData:
        return {}, ccy
    v, L = 1.0, {}
    for d, r in zip(q.days[-len(q.r[sym]):], q.r[sym]):
        v *= 1 + r
        L[d] = v
    return adim(haftala(list(L), list(L.values()))), "TRY"


def _yurt(T: Taban, sym: str) -> Taban:
    """Hissenin kendi borsasının etkenleri; orada ölçüm yapılamıyorsa ekrandaki ülkeninki."""
    b = borsa.of(inst.get(sym) or {})
    try:
        return T if not b or b.id == T.u else taban(b.id)
    except NoData:
        return T


def portfoy(T: Taban, items: Sequence[Tuple[str, str, float]], p: str, env) -> Tuple[List[Any], Optional[Olcu], Dict[int, float]]:
    """items: (sembol, para, ağırlık). Dönen: kalemlerin ölçümleri (p parasıyla), bütünün ölçümü, bütünün düzeyi (bugünkü ağırlıklarla, haftalık).
    Kendi ülkesinin parasıyla tutulan hissenin ölçümü ülke listesindekinin aynısıdır; ötekilerde kurun hareketi de içindedir."""
    out, top = [], {w: 0.0 for w in T.x}
    P, bx = para(p) or {}, T.no["borsa"]
    for sym, ccy, w in items:
        q, c = _kendi(T, sym, ccy, env)
        K = para(c) if c and c != p else None
        r = {k: v + (K or {}).get(k, 0.0) - (P.get(k, 0.0) if K is not None else 0.0) for k, v in q.items() if k in T.x}
        A = varlik(T, sym) if c == p and sym.split(":")[0] in ("EQ", "US", "INT") and _yurt(T, sym) is T else olc(T, r) if r else None
        out.append(A)
        if A is None:
            continue
        hisse = sym.split(":")[0] in ("EQ", "US", "INT", "ETF", "FON")
        for k, x in T.x.items():                                                              # geçmişi başlamadan önceki haftalarda hisse endeks kadar oynamış sayılır
            top[k] += w * (r[k] if k in r else x[bx] if hisse else 0.0)
    lv, L = 0.0, {}
    for k in sorted(top):
        lv += top[k]
        L[k] = math.exp(lv / 100) * 100
    return out, olc(T, top), L


# --- ülkenin paketi --------------------------------------------------------------------------------------------------------
def sektorler(T: Taban) -> List[Tuple[str, str, Any]]:
    """[(ad, sembol, ölçüm)]. ABD'de sektör fonları, BIST'te sektör endeksleri; öteki borsalarda büyük şirketlerin bir yıllık sepeti."""
    if T.u == "US":
        q = [(n, "US:" + k) for n, k in SPDR.items() if inst.get("US:" + k)]
    elif T.u == "TR":
        q = [(n, "IDX:" + k) for k, n in inst.SECTORS.items() if inst.get("IDX:" + k)]
    else:
        out, a = [], ana_of(T, {"kind": "INT"})
        sn = yurtdisi.snap(T.u)[1]
        for s in yurtdisi.sectors(sn):
            if s["sector"] == "Sınıflanmamış" or s["n"] < 3 or not s["mcap"]:
                continue
            d, c, _, _ = yurtdisi.basket(T.u, [k for k, x in sn.items() if x.get("sector") == s["sector"]])
            z = yil(T, a).olc(d, c, {}, 1.0) if d else None
            if z:
                out.append((str(s["sector"]), "", Vekil(a, z[0][0], {}, {"": z[1][0]})))
        return out
    return [(n, s, A) for n, s in q for A in [dogrudan(T, s)] if A]


def _evren(u: str) -> List[Tuple[str, str, str]]:
    """Etkilenenler listesinin hisseleri: (sembol, ad, sektör). Piyasa değeri en büyükler; şirket bir kez."""
    if u == "TR":
        sn, pre, n = market.snap()[1], "EQ:", 100
        q = [(x.get("mcap") or 0, k, dict(x, name=(inst.get("EQ:" + k) or {}).get("name"))) for k, x in sn.items() if inst.main_class(k) == k]
    else:
        sn, pre, n = yurtdisi.snap(u)[1], "US:" if u == "US" else "INT:", 500 if u == "US" else 200
        q = [(x.get("mcap_s") or 0, k, x) for k, x in sn.items() if not x.get("dup") and not x.get("pay")]
    return [(pre + k, str(x.get("name") or k), str(x.get("sector") or "")) for m, k, x in sorted(q, key=lambda z: -z[0])[:n] if m]


def hesapla(u: str) -> dict:
    """Ülkenin bütün ölçümleri, tarayıcıya gidecek biçimde: etkenler, varlıklar, hisseler, benzer dönemler."""
    T = taban(u)
    sek = sektorler(T)
    # hisseler: önce kendi başına ölçüm, sonra sektörüne doğru çekme
    ham, tek, hs = [], [], []
    for sym, ad, s in _evren(u):
        r = inst.get(sym)
        A = dogrudan(T, sym) if r else None
        if A:
            hs.append((sym, ad, s, A))
            continue
        if not r:
            continue
        a = ana_of(T, r)
        q = yil(T, a).olc(*yillik(sym))
        if q:
            ham.append((sym, ad, s, a))
            tek.append((yil(T, a).ks, q[0], q[1]))
    on = onsel(tek)
    for sym, ad, s, a in ham:
        A = varlik(T, sym, on)
        if A:
            hs.append((sym, ad, s, A))
    kes = lambda v: [float(f"{a:.7g}") for a in v]
    ana = {A.ana for *_, A in hs if isinstance(A, Vekil)} - {s for _, s, _ in sek} - {e.sym for e in T.es}
    # benzer dönemler
    vs = [(e.k, e.sym, e.puan) for e in T.es] + [(n, s, False) for n, s, _ in sek if s]
    W = {s: hafta(s) for _, s, _ in vs}
    olay: Dict[str, dict] = {}
    for e in T.es:
        w = {k: v for k, v in W[e.sym].items() if k <= son_hafta()}
        ds = {yon: donemler(w, e.puan, yon) for yon in (1, -1)}
        a0 = min(w)
        olay[e.k] = {"bas": _gun(a0), "ol": [_r(olagan({k: v for k, v in W[s].items() if k <= son_hafta()}, p, a0)) for _, s, p in vs],
                     **{"+" if yon > 0 else "-": [[_gun(a), _gun(b), _r(v), [_r(_getiri(W[s], a, b, p)) for _, s, p in vs]] for a, b, v in q] for yon, q in ds.items()}}
    return {"u": u, "es": [list(e) for e in T.es], "sd": {k: _r(v, 4) for k, v in T.sd.items()}, "z": {str(y): kes(v) for y, v in T.zz.items()}, "bas": min(T.yil), "son": max(T.yil), "hf": sum(map(len, T.yil.values())), "on": on,
            "ana": {s: varlik(T, s).json() for s in ana}, "sek": [[n, s, A.json()] for n, s, A in sek], "his": [[sym, ad, s, A.json()] for sym, ad, s, A in hs], "vs": [n for n, _, _ in vs], "olay": olay}


def _r(v: Optional[float], n: int = 2) -> Optional[float]:
    return None if v is None else round(v, n)


def paket(u: str, wait: float = 12.0) -> Optional[dict]:
    """Ülkenin saklanan ölçümleri. Eldeki daha önceki bir güninse ekran onunla açılır, yenisi arkada hesaplanır: on beş yılın ölçümü bir günde değişmez. wait=0: hazır değilse None."""
    k, ayni = "etken:" + u, f"{SURUM}:{'-'.join(taban(u).no)}:{eski_say()}:"
    x = cache.read(k)
    v = cache.keep(k, f"{ayni}{cal.today()}:{surum.rev()}", lambda: hesapla(u), wait=0 if x and x[2].startswith(ayni) else wait)
    return x[0] if v is None and x and x[2].startswith(ayni) else v

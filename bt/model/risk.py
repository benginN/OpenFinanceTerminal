"""Portföy riski: ortak günlere dizilmiş getiriler, geçmiş dönemler, benzetim, ağırlık önerisi ve ölçüte göre farkın kaynakları. Etkenlere duyarlık etken.py'dedir.

Bugünkü ağırlıkların geçmişi kullanılır: "bugünkü portföyü o gün tutuyor olsaydım ne olurdu?" Geçmişi olmayan günler vekil bir seriyle
doldurulur; hangi varlıkta kaç günün neyle doldurulduğu sonuçla birlikte döner ve ekranda gösterilir. Bütün getiriler TL'dir ve BIST'in işlem
günlerine dizilir. Yabancı hissede temettü yeniden yatırılmış sayılır, kıyas kendi borsasının ana endeksidir, kur kendi parasınınkidir.
"""
from __future__ import annotations

import datetime as dt
import math
import threading
import random
from bisect import bisect_left, bisect_right
from itertools import accumulate
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from . import bars, bonds, borsa, etken, fund, inst, kiyas, kupon, market, opt, pf, quotes, reg, series, stats, yurtdisi

BENCH, SPX = "IDX:XU100", "W:SPX"
MONTH = 21                      # aydaki işlem günü


# --- piyasaya maruz tutar -------------------------------------------------------------------------------------------
class Item(NamedTuple):
    sym: str
    code: str
    name: str
    kind: str
    ccy: str
    sector: Optional[str]
    qty: float
    v: float                     # portföydeki değeri
    e: float                     # piyasaya açık tutar: vadelide sözleşme büyüklüğü, opsiyonda dayanağın delta karşılığı, ötekilerde değer
    o: Optional[dict] = None     # opsiyonun bugünkü durumu (opt.now) ve unit: prim 1 TL oynadığında pozisyonun oynadığı tutar


def gain(x: Item, g: float) -> float:
    """Fiyat (türevde dayanağın fiyatı) % g oynadığında pozisyonun kazancı. Opsiyon yeni fiyattan yeniden hesaplanır: alınanda kayıp primle sınırlıdır, satılanda
    dayanak uzaklaştıkça hızlanır."""
    if not x.o:
        return x.e * g / 100
    o = x.o
    return (stats.black(o["cp"], max(1e-9, o["F"] * (1 + g / 100)), o["k"], o["t"], o["iv"], o["r"], fut=True)["px"] - o["px"]) * o["unit"]


def exposure(b: pf.Book, t: dict, env) -> Tuple[List[Item], float]:
    """Açık pozisyonlar ve paydası. Vadeli pozisyonda ve satılan opsiyonda para ayrılmaz ama fiyatın tamamına maruz kalınır; nakit izlenmiyorsa payda o büyüklüğü de içerir."""
    out, base = [], 0.0
    for s, v in t["sym"].items():
        x = v[-1] if v else 0.0
        if s.startswith("NAKIT:"):
            if abs(x) > 0.005:
                c = s[6:]
                out.append(Item(s, c, f"Nakit {'TL' if c == 'TRY' else c}", "NAKIT", c, None, b.cash.get(c, 0.0), x, x))
                base += x
            continue
        p = b.pos[s]
        if abs(p.qty) <= pf.EPS:
            continue
        a, e, o = p.a, x, None
        if a["kind"] in ("FUT", "OPT"):
            if 0 < pf.expiry(s) < env.today:                           # vadesi dolmuş, kapanışı girilmemiş: kârı duruyor ama riski yok
                base += x
                continue
            z = p.qty * a["mult"] * (env.rate(a["ccy"], t["end"]) or 0) * (env.unit(b.unit, t["end"]) or 0)
            if a["kind"] == "FUT":
                e = z * (env.quote(s)["px"] or 0)
            else:
                o = opt.now(a["code"], env.today)
                e = 0.0
                if o:
                    o["unit"] = z * o["scale"]
                    e = o["unit"] * o["delta"] * o["F"]
            base += 0.0 if b.cash_on or a["kind"] == "OPT" and p.qty > 0 else abs(e)
        out.append(Item(s, a["code"], a["name"], a["kind"], a["ccy"], a["sector"], p.qty, x, e, o))
        base += x
    return sorted(out, key=lambda x: -abs(x.e)), base


def geared(items: Sequence[Item], base: float) -> None:
    """Vadelide yatırılan teminat kayıtta yoksa payda çok küçük kalır ve bütün yüzdeler anlamını yitirir. VİOP'ta kaldıraç en çok 20 kat dolayındadır."""
    k = math.fsum(abs(x.e) for x in items) / base
    if k > 25:
        raise NoData(f"Pozisyonların büyüklüğü eldeki paranın {tr.fmt(k, 0)} katı; risk bu paydayla ölçülemez", "Vadeli için yatırdığın teminat kayıtlı görünmüyor. `ISL` ekranından “Para girişi” olarak ekle.")


# --- ortak günlere dizilmiş getiri ----------------------------------------------------------------------------------
class Hist(NamedTuple):
    days: List[int]                            # ilk gün taban; r[varlık][i] = days[i] → days[i+1] getirisi
    r: Dict[str, List[float]]
    fill: Dict[str, Tuple[int, str]]           # varlık → (doldurulan gün, neyle)
    mkt: Dict[str, Tuple[List[Optional[float]], List[Optional[float]], int]] = {}      # yabancı hisse → (hissenin, kıyas endeksinin kendi parasıyla getirisi, ölçüm penceresi)


def lag(syms: Sequence[str]) -> int:
    """Oynaklık, ilişki ve kaybın ölçüleceği pencere, işlem günü. İstanbul saatiyle Tokyo 09.30'da, New York gece yarısı kapanır: aynı haber birinde bugün, ötekinde
    yarın fiyata girer. 2024–2026'da S&P 500 ile Nikkei'nin ilişkisi günlük getirilerde 0,15, beş günlüklerde 0,62'dir; dört ülkeye yayılmış bir portföyde günlük getiriyle
    ölçülen kötü gün altıda bir küçük kalır. Bu yüzden yabancı hisse varsa beş günlük pencere kullanılır. Yalnız İstanbul'da kapananlarda pencerenin etkisi yoktur."""
    return 5 if any(s.split(":")[0] in inst.FOREIGN for s in syms) else 1


def pooled(r: Sequence[float], n: int) -> List[float]:
    """n günlük örtüşen pencerelerin getirisi, bir güne indirgenmiş: ortalaması günlük ortalama, sapması pencerenin sapması ÷ √n."""
    if n < 2 or len(r) < 3 * n:
        return list(r)
    m, k, c = math.fsum(r) / len(r), math.sqrt(n), [0.0, *accumulate(r)]
    return [(b - a - n * m) / k + m for a, b in zip(c, c[n:])]


def steady(h: Hist, n: int) -> Hist:
    """Bütün getiriler n günlük pencereyle."""
    return h if n < 2 or len(h.days) <= 3 * n else Hist(h.days[n - 1:], {s: pooled(r, n) for s, r in h.r.items()}, h.fill, h.mkt)


def measure(days: Sequence[int], r: Sequence[float], m: Sequence[float], rate: float, n: int) -> Dict[str, Optional[float]]:
    """stats.risk; oynaklık, Sharpe, beta ve kötü gün n günlük pencereden."""
    k = stats.risk(days, index(r), rate, index(m))
    if n > 1 and k and len(r) >= 3 * n:
        q = stats.risk(days[n - 1:], index(pooled(r, n)), rate, index(pooled(m, n)))
        k.update({x: q[x] for x in ("vol", "sharpe", "var95", "es95", "beta", "corr") if x in q})
    return k


def home(sym: str) -> Tuple[str, str]:
    """Yabancı hissenin kıyası: (kendi borsasının ana endeksi, kısa adı). Endeksin geçmişi depoda yoksa S&P 500; fonda da o: Frankfurt'taki dünya fonu DAX'ı izlemez."""
    r = inst.get(sym) or {}
    s = "" if r.get("grp") in inst.FUNDS else kiyas.index(r)
    if s and s != SPX and (mdb.val("SELECT COUNT(*) FROM bars WHERE inst=?", inst.iid(s)) or 0) >= 250:
        return s, kiyas.short(s)
    return SPX, "S&P 500"


def home_beta(h: Hist, s: str, a: int = 0, b: Optional[int] = None) -> Optional[float]:
    """Yabancı hissenin kıyas endeksine betası, h'nin a ile b arasındaki günlerinden; ikisi de kendi parasıyla. Ortak geçmiş yetmiyorsa 1. Yabancı hisse değilse None."""
    if s not in h.mkt:
        return None
    x, y, n = h.mkt[s]
    q = [(u, v) for u, v in zip(x[a:b], y[a:b]) if u is not None and v is not None]
    o = stats.ols(pooled([u for u, _ in q], n), pooled([v for _, v in q], n)) if len(q) >= 60 else None
    return o["b"] if o else 1.0


def under(sym: str) -> Tuple[Optional[str], bool]:
    """Vadelinin ya da opsiyonun (dayanağı, dolarla mı fiyatlanıyor). Dolarlı sözleşmede yalnız kâr zarar TL'ye çevrilir: kurun değişmesi pozisyonun kendisine kazandırmaz."""
    u = mdb.val("SELECT und FROM viop WHERE code=? ORDER BY d DESC LIMIT 1", sym[4:])
    q = opt.und(u) if u else None
    return (q["spot"], q["usd"]) if q and q["spot"] and inst.get(q["spot"]) else (None, False)


def total(sym: str, env) -> Tuple[List[int], List[float]]:
    """Yabancı hissenin temettüsü yeniden yatırılmış kapanışları, kendi parasıyla: etken.py'nin en uzun serisi; hiç indirilmemişse saklanan bir yıl."""
    ds, cs = etken.gunluk(sym)
    if not ds:
        return env.series(sym)
    k = yurtdisi.factors(inst.need(sym)["id"], ds, cs, "all")
    return ds, [c * m for c, m in zip(cs, k)] if k else cs


def level(sym: str, days: Sequence[int], env, own: bool = False) -> List[Optional[float]]:
    """Varlığın o günlerdeki TL değeri: hissede temettü, tahvilde kupon yeniden yatırılmış, dövizli varlıkta kurla çarpılmış. own: kurla çarpılmaz."""
    k = sym.split(":")[0]
    if k == "NAKIT":
        c = sym[6:]
        return [1.0] * len(days) if c == "TRY" or own else [env.rate(c, d) for d in days]
    if sym == "TLREF":
        return pf.bench("TLREF", days, "TRY", env)
    if k in ("FUT", "OPT"):
        u, usd = under(sym)
        return level(u, days, env, own or usd) if u else [None] * len(days)
    if not days:
        return []
    if sym == "CMD:GRAMALTIN":
        return [1 / u if u else None for u in (env.unit("ALTIN", d) for d in days)]      # Temmuz 2018 öncesini altın fonu tamamlar
    if k in ("EQ", "ETF"):
        try:
            h = bars.hist(sym, tr.ymd(tr.to_date(days[0]) - dt.timedelta(days=30)), adj="all", fresh=False)
        except (UserError, FetchError):
            return [None] * len(days)
        ds, cs, ccy = h["d"], h["c"], "TRY"
    else:
        ds, cs = total(sym, env) if k in inst.FOREIGN else env.series(sym)
        if k in ("W", "CMD"):
            ds, cs = _oncesi(sym, ds, cs)
        if k == "FON":                                            # fon fiyatı bir gün sonra açıklanır; kaydırılmazsa piyasayla ilişkisi yok görünür
            ds = fund.value_dates(ds)
        ccy = (inst.get(sym) or {}).get("ccy") or "TRY"
        ccy = "TRY" if own or k in ("IDX", "RT") else "USD" if ccy == "USc" else ccy
    out: List[Optional[float]] = []
    for d in days:
        i = bisect_right(ds, d) - 1
        v = cs[i] if i >= 0 else None
        q = env.rate(ccy, d) if v is not None else None
        out.append(v * q if v is not None and q else None)
    if k in pf.PAPER:
        p, f, j = kupon.paper(sym), 1.0, 0
        es = [(1 + e["x"] / p.full(e["d"]), e["d"]) for e in p.events(days[0], days[-1]) if e["typ"] == "KUPON" and e["x"] and p.full(e["d"])] if p else []
        for i, d in enumerate(days):
            while j < len(es) and es[j][1] <= d:
                f *= es[j][0]
                j += 1
            if out[i] is not None:
                out[i] *= f
    return out


def _oncesi(sym: str, ds: List[int], cs: List[float]) -> Tuple[List[int], List[float]]:
    """Endeks ve maden: 2008 ve öncesi için ayrıca saklanan eski kapanışlarla uzatılmış seri; eski yılların haftalık kayıtları da günlükle değişir."""
    a, b = etken.gunluk(sym)
    return (a, b) if len(a) > len(ds) else (ds, cs)


def proxy(sym: str) -> Tuple[Optional[str], str]:
    """(vekil sembol, ekrandaki adı). None: vekil yok, fiyatı değişmemiş sayılır."""
    k = sym.split(":")[0]
    r = inst.get(sym) or {}
    f = etken.fonu(r)
    if f:                                                         # ABD hissesi önce sektörünün fonuyla: 2008'de bankalar endeksin iki katı düştü
        return f, f[3:]
    if k == "EQ":
        s = inst.sector_index(r.get("sector"))
        return ("IDX:" + s, s) if s else (BENCH, "XU100")
    if k in ("FON", "ETF"):
        t = tr.fold(f"{r.get('grp') or ''} {r.get('name') or ''}")
        for w, s, n in (("yabanci", "W:SPX", "S&P 500"), ("altin", "CMD:GRAMALTIN", "gram altın"), ("kiymetli", "CMD:GRAMALTIN", "gram altın"), ("para piyasasi", "TLREF", "TLREF"), ("hisse", BENCH, "XU100"), ("bist", BENCH, "XU100"), ("endeks", BENCH, "XU100")):
            if w in t:
                return s, n
        return None, ""
    if k in inst.FOREIGN:
        return home(sym)
    if k == "CRY":
        return (None, "") if sym == "CRY:BTCUSD" else ("CRY:BTCUSD", "bitcoin")
    if k == "EUB":
        c = r.get("ccy") or "USD"
        return f"FX:{c}TRY", f"{c}TRY"
    return None, ""


def _r(v: Sequence[Optional[float]]) -> List[Optional[float]]:
    return [None if not a or b is None else b / a - 1 for a, b in zip(v, v[1:])]


def history(syms: Sequence[str], start: int, env, end: int = 0, mkt: bool = False) -> Hist:
    """start gününün kapanışından sonraki günlük TL getirileri. Eksik günler vekilin getirisi × varlığın vekile betasıyla dolar. mkt: yabancı hisselerin kıyası da gelsin."""
    end = end or env.today
    d0 = env.days(tr.ymd(tr.to_date(start) - dt.timedelta(days=20)), start)
    days = (d0[-1:] or [start]) + env.days(start + 1, end)
    if len(days) < 2:
        raise NoData("Bu dönem için fiyat geçmişi yok")
    r: Dict[str, List[float]] = {}
    fill: Dict[str, Tuple[int, str]] = {}
    memo: Dict[object, List[Optional[float]]] = {}

    def base(p: str, own: bool) -> List[Optional[float]]:
        if (p, own) not in memo:
            memo[(p, own)] = _r(level(p, days, env, own))
        return memo[(p, own)]
    pairs = {}
    for s in syms:
        own = _r(level(s, days, env))
        far = s.split(":")[0] in inst.FOREIGN
        if mkt and far:
            p = home(s)[0]
            b, z = borsa.of(inst.get(s)), borsa.by_index(p)
            pairs[s] = (_r(level(s, days, env, True)), base(p, True), 1 if b and z and b.id == z.id else 5)
        miss = sum(1 for x in own if x is None)
        if miss:
            ps, nm = proxy(s)
            if ps:
                out = _priced(s)                                    # kendi parasıyla fiyatlananda beta yalnız o paradaki getiriye uygulanır, kur bire bir eklenir
                k = _beta(s, ps, env)
                q = [(y or 0.0) * k for y in base(ps, bool(out))]
                if far and ps != SPX:                               # endeksin geçmişi hisseninkinden kısaysa öncesi S&P 500 ile
                    j = _beta(s, SPX, env)
                    q = [a if y is not None else (z or 0.0) * j for a, y, z in zip(q, base(ps, True), base(SPX, True))]
                if out:
                    if out not in memo:
                        memo[out] = _r([env.rate(out, d) for d in days])
                    q = [(1 + y) * (1 + (f or 0.0)) - 1 for y, f in zip(q, memo[out])]
                own = [x if x is not None else y for x, y in zip(own, q)]
                fill[s] = (miss, nm + (f" × {tr.fmt(k)}" if abs(k - 1) > 0.005 else ""))
            else:
                fill[s] = (miss, "")
        r[s] = [x or 0.0 for x in own]
    return Hist(days, r, fill, pairs)


def _priced(s: str) -> str:
    """Kendi parasındaki getirisi ayrı ölçülen varlığın (yabancı hisse, kripto) parası; ötekilerde boş."""
    k = s.split(":")[0]
    return ((inst.get(s) or {}).get("ccy") or "USD") if k in inst.FOREIGN else "USD" if k == "CRY" else ""


_betas: Dict[tuple, float] = {}


def _beta(s: str, ps: str, env) -> float:
    """Varlığın vekile duyarlılığı, son iki yılın beş günlük getirilerinden: ABD kapanışı BIST'e ve fonlara bir gün geç yansır, günlük getiriler bu bağı eksik ölçer.
    Az veriyle bulunan uç değerler sınırlanır."""
    k = (s, ps, env.today)
    if k not in _betas:
        days = env.days(tr.ymd(tr.to_date(env.today) - dt.timedelta(days=730)), env.today)
        A, B = level(s, days, env, bool(_priced(s))), level(ps, days, env, bool(_priced(s)))
        xy = [(a1 / a0 - 1, b1 / b0 - 1) for a0, a1, b0, b1 in zip(A, A[5:], B, B[5:]) if a0 and a1 and b0 and b1]
        o = stats.ols([a for a, _ in xy], [b for _, b in xy]) if len(xy) >= 60 else None
        if len(_betas) > 2000:
            _betas.clear()
        _betas[k] = min(1.6, max(0.4, o["b"])) if o else 1.0
    return _betas[k]


def mix(w: Dict[str, float], h: Hist) -> List[float]:
    """Ağırlıkları her gün aynı tutulan portföyün günlük getirisi. Toplamı 1'den eksik ağırlık getirisiz nakittir."""
    cs = [(w[s], h.r[s]) for s in w if s in h.r and w[s]]
    return [math.fsum(k * r[i] for k, r in cs) for i in range(len(h.days) - 1)]


def index(r: Sequence[float], base: float = 100.0) -> List[float]:
    """Günlük getirilerden değer. Kaldıraçlı pozisyonda bir günlük kayıp paranın tamamını aşabilir; değer eksiye dönmesin diye günlük kayıp %99'da durur."""
    out = [base]
    for x in r:
        out.append(out[-1] * max(0.01, 1 + x))
    return out


def shares(w: Dict[str, float], h: Hist) -> Dict[str, float]:
    """Toplam oynaklığın varlıklara bölünmüş payı, % (toplamı 100). Eksi pay: varlık riski azaltıyor."""
    p = mix(w, h)
    v = stats.cov(p, p)
    return {s: w[s] * stats.cov(h.r[s], p) / v * 100 for s in w if s in h.r} if v else {}


def worst(days: Sequence[int], r: Sequence[float], n: int, k: int = 3) -> List[Tuple[int, int, float]]:
    """Üst üste binmeyen en kötü n günlük dönemler: (başlangıç, bitiş, getiri %)"""
    ix = index(r)
    xs = sorted((ix[i + n] / ix[i] - 1, i) for i in range(len(ix) - n))
    out: List[Tuple[int, int, float]] = []
    used: List[int] = []
    for g, i in xs:
        if all(abs(i - j) >= n for j in used):
            used.append(i)
            out.append((days[i], days[i + n], g * 100))
            if len(out) == k:
                break
    return out


# --- geçmiş dönemler ------------------------------------------------------------------------------------------------
class Window(NamedTuple):
    id: str
    name: str
    lo: int
    hi: int
    drv: str
    sign: int
    kisa: str = ""               # grafikteki adı; boşsa adın virgülden öncesi


# Dönemin yalnız adı ve aranacağı aralık bellidir. Başlangıç ve bitiş günü, aralıktaki en sert hareketin tepesi ve dibi olarak fiyat verisinden bulunur.
WINDOWS = (Window("darbe16", "Temmuz 2016, darbe girişimi", 20160711, 20160729, "IDX:XU100", -1), Window("kur18", "Ağustos 2018, kur şoku", 20180725, 20180820, "FX:USDTRY", 1),
           Window("salgin", "Şubat–Mart 2020, salgın", 20200210, 20200410, "IDX:XU100", -1, "Şub–Mar 2020"), Window("mart21", "Mart 2021, Merkez Bankası değişimi", 20210316, 20210331, "IDX:XU100", -1),
           Window("kur21", "Kasım–Aralık 2021, kur şoku", 20211110, 20211220, "FX:USDTRY", 1, "Kasım 2021"), Window("kkm21", "Aralık 2021, kurun geri dönüşü", 20211214, 20211231, "IDX:XU100", -1),
           Window("deprem", "Şubat 2023, deprem", 20230202, 20230222, "IDX:XU100", -1), Window("secim23", "Mayıs 2023, seçim", 20230511, 20230526, "IDX:XU100", -1),
           Window("mart25", "Mart 2025, 19 Mart sonrası satış", 20250314, 20250331, "IDX:XU100", -1), Window("tarife25", "Nisan 2025, gümrük vergileri", 20250328, 20250415, "W:SPX", -1),
           Window("mayis26", "Mayıs 2026 düşüşü", 20260501, 20260531, "IDX:XU100", -1))
# BIST'i az ilgilendiren, dünya borsalarının sert düştüğü dönemler: Türkiye'deki portföyde yalnız yabancı hisse varsa gösterilir
WORLD = (Window("abd18", "2018 sonu, S&P 500 düşüşü", 20180917, 20181231, SPX, -1), Window("faiz22", "2022, faiz artışları", 20220101, 20221031, SPX, -1),
         Window("yen24", "Ağustos 2024, yen ve Tokyo", 20240708, 20240812, "W:NKY", -1))
# Öteki ülkelerin portföyünde dünyanın dönemleri; günleri o ülkenin kendi endeksinden bulunur, onun geçmişi yetmezse S&P 500'den
DUNYA = (Window("balon00", "2000–2002, internet balonunun sönüşü", 20000301, 20021031, "", -1), Window("kriz08", "2007–2009, küresel mali kriz", 20071001, 20090331, "", -1),
         Window("avro11", "2011, avro borç krizi", 20110701, 20111010, "", -1), Window("cin15", "Ağustos 2015, Çin", 20150715, 20150930, "", -1), Window("abd18", "2018 son çeyrek", 20180917, 20181231, "", -1),
         Window("salgin", "Şubat–Mart 2020, salgın", 20200210, 20200410, "", -1, "Şub–Mar 2020"), Window("faiz22", "2022, faiz artışları", 20220101, 20221031, "", -1),
         Window("yen24", "Ağustos 2024, yen ve Tokyo", 20240708, 20240812, "", -1), Window("tarife25", "Şubat–Nisan 2025, gümrük vergileri", 20250210, 20250430, "", -1, "Şub–Nis 2025"))


def periods(syms: Sequence[str], u: str = "TR") -> List[Window]:
    """Ülkenin yeniden yaşatılacak dönemleri, eskiden yeniye."""
    if u != "TR":
        ix = (borsa.get(u) or borsa.need("US")).idx or SPX
        return [w._replace(drv=ix if (etken.gunluk(ix)[0] or [99999999])[0] <= w.lo else SPX) for w in DUNYA]
    return sorted(WINDOWS + (WORLD if lag(syms) > 1 else ()), key=lambda w: w.lo)


def span(w: Window, env) -> Optional[Tuple[int, int]]:
    """Dönemin fiyat verisinden bulunan (başlangıç, bitiş) kapanışları; veri kapsamıyorsa None."""
    ds, cs = env.series(w.drv)
    if w.drv[:2] == "W:":
        ds, cs = _oncesi(w.drv, ds, cs)
    q = [(d, c) for d, c in zip(ds, cs) if w.lo <= d <= w.hi and c]
    if len(q) < 3 or (tr.to_date(q[0][0]) - tr.to_date(w.lo)).days > 7:
        return None
    m = stats.max_dd([d for d, _ in q], [c if w.sign < 0 else 1 / c for _, c in q])
    a, b = m["peak"], m["low"]
    xs = env.days(w.lo, w.hi)                                     # yurt dışı serisinin günü BIST'te tatilse önceki güne
    fit = lambda d: max((x for x in xs if x <= d), default=None)
    a, b = fit(a) or a, fit(b) or b
    return (a, b) if a < b else None


def replay(syms: Sequence[str], a: int, b: int, env) -> Tuple[Dict[str, float], Dict[str, str]]:
    """a → b kapanışları arasında varlıkların TL getirisi (%), ve kendi fiyatı olmadığı için kestirilenlerin vekili."""
    h = history(list(syms), a, env, b)
    n = len(h.days) - 1
    out = {s: (index(r, 1.0)[-1] - 1) * 100 for s, r in h.r.items()}
    return out, {s: nm or "hareketsiz" for s, (k, nm) in h.fill.items() if k > n * 0.2}


# --- beklenen getiri ve ağırlık önerisi --------------------------------------------------------------------------------
MODES = (("ima", "Riskin ima ettiği"), ("kucuk", "Küçültülmüş geçmiş"), ("tarih", "Geçmişin aynısı"))
AIMS = {"sharpe": "En yüksek Sharpe", "minvar": "En düşük risk", "riskpar": "Risk eşitliği", "esit": "Eşit ağırlık"}


def simple(g: float) -> float:
    """Yıllık bileşik getiri (oran) → günlük ortalama × yıldaki işlem günü. Yüksek faizde ikisi çok ayrışır (%47,7 bileşik = %39,0); ortalama getiri ve
    oynaklık bu ölçüyle hesaplandığı için risksiz faiz de buna çevrilmeden karşılaştırılamaz."""
    return stats.DAYS * ((1 + g) ** (1 / stats.DAYS) - 1)


def compound(mu: float, vol: float = 0.0) -> float:
    """simple'ın tersi. vol verilirse medyan yolda gerçekleşen bileşik büyüme: oynaklık, bileşik getiriyi karesinin yarısı kadar aşındırır."""
    return math.exp(stats.DAYS * math.log1p(mu / stats.DAYS) - vol * vol / 2) - 1


def free(years: float, real_: bool, spare: Tuple[float, str]) -> Tuple[Optional[float], str]:
    """Ufka uyan risksiz yıllık bileşik getiri (oran) ve kaynağı. Gecelik faiz uzun ufka uzatılamaz: TL tahvil eğrisi, reelde TÜFE'ye endeksli tahviller.

    spare: tahvil eğrisi yoksa kullanılacak faiz (yıllık bileşik %, adı). O da sıfırsa faiz bilinmiyordur: (None, "")."""
    def last(sid: str) -> Optional[float]:
        try:
            return (series.last(sid) or {}).get("v")
        except (UserError, FetchError):
            return None
    ds = bonds.days()
    if real_ and ds:
        lim = ds[-min(len(ds), 44)]
        ys = [next((q[4] for q in reversed(x["rows"]) if q[0] >= lim and q[1] > 365 and q[4] is not None), None) for x in bonds.book().values() if x["typ"] == "TUFE"]
        ys = [y for y in ys if y is not None]
        if len(ys) >= 2:
            y = stats.median(ys)
            return y / 100, f"TÜFE'ye endeksli devlet tahvillerinin enflasyon üstü getirisi %{tr.fmt(y, 1)}"
    f = bonds.fit(ds[-1]) if ds else None
    if f is None:
        y, why = spare
        if not y:
            return None, ""
    else:
        t = min(max(years, f.t0), f.t1)
        y, why = f.zero(t), f"{tr.fmt(t, 0 if t >= 1 else 1)} yıllık TL devlet tahvili"
    if real_:
        b, how = last("BEK12"), "anketteki 12 aylık enflasyon beklentisi"
        if b is None:
            b, how = last("TUFE.Y"), "son 12 ayın enflasyonu"
        if b is None:
            return None, ""
        y, why = ((1 + y / 100) / (1 + b / 100) - 1) * 100, f"{why}, {how} düşülünce"
    return y / 100, f"{why} %{tr.fmt(y, 1)}"


def expected(mode: str, r: Sequence[Sequence[float]], bench: Sequence[float], rf: float, erp: float, betas: Sequence[Optional[float]] = ()) -> List[float]:
    """Yıllık beklenen getiri, oran. Hepsi simple ölçüsündedir: rf de öyle verilir.

    ima: risksiz faiz + beta × hisse primi. betas: kıyası XU100 olmayan yabancı hisselerin betası, ötekilerde None. tarih: geçmiş ortalama. kucuk: geçmiş ortalamaların, en düşük riskli karışımın ortalamasına
    doğru çekilmişi (Jorion 1986); geçmiş ne kadar gürültülüyse o kadar çok çekilir."""
    if mode == "ima":
        out = []
        for i, x in enumerate(r):
            o = {"b": betas[i]} if i < len(betas) and betas[i] is not None else stats.ols(x, bench)
            out.append(rf + (o["b"] if o else 1.0) * erp)
        return out
    mu = [stats.mean(x) for x in r]
    if mode == "kucuk" and len(r) > 1:
        n, t = len(r), len(r[0])
        q = reg.inverse(stats.shrink(stats.cov_matrix(r)))
        if q:
            one = [math.fsum(row) for row in q]
            m0 = math.fsum(a * b for a, b in zip(one, mu)) / math.fsum(one)
            z = [m - m0 for m in mu]
            d = math.fsum(z[i] * q[i][j] * z[j] for i in range(n) for j in range(n))
            k = (n + 2) / ((n + 2) + t * d) if d > 0 else 1.0
            mu = [(1 - k) * m + k * m0 for m in mu]
    return [m * stats.DAYS for m in mu]


def capped(w: Sequence[float], cap: float) -> List[float]:
    """Üst sınırı aşan ağırlığı ötekilere oranla dağıtır."""
    w, cap = list(w), max(cap, 1.0 / len(w))
    for _ in range(len(w)):
        over = [i for i, x in enumerate(w) if x > cap + 1e-12]
        if not over:
            break
        free = [i for i, x in enumerate(w) if x < cap - 1e-12]
        extra, room = sum(w[i] - cap for i in over), sum(w[i] for i in free)
        for i in over:
            w[i] = cap
        for i in free:
            w[i] += extra * (w[i] / room if room else 1 / len(free))
    return w


def cov(r: Sequence[Sequence[float]]) -> List[List[float]]:
    """Yıllık ortak değişim (kovaryans), köşegene doğru büzülmüş."""
    return [[x * stats.DAYS for x in row] for row in stats.shrink(stats.cov_matrix(r))]


def _qp(mu: Sequence[float], s: List[List[float]], lam: float, cap: float, w: Sequence[float]) -> List[float]:
    """w'Sw − lam·mu'w en küçük; toplam 1, her ağırlık 0 ile cap arasında. Her adımda en çok kazandıran iki varlık arasında ağırlık kaydırılır."""
    n, w = len(mu), list(w)
    g = [2 * math.fsum(a * b for a, b in zip(row, w)) - lam * m for row, m in zip(s, mu)]
    for _ in range(400 * n):
        i = j = -1
        for k in range(n):
            if w[k] < cap - 1e-12 and (i < 0 or g[k] < g[i]):
                i = k
            if w[k] > 1e-12 and (j < 0 or g[k] > g[j]):
                j = k
        if i < 0 or j < 0 or g[j] - g[i] < 1e-9:
            break
        a = s[i][i] + s[j][j] - 2 * s[i][j]
        t = min(cap - w[i], w[j], (g[j] - g[i]) / (2 * a) if a > 1e-15 else 1.0)
        w[i] += t
        w[j] -= t
        g = [x + 2 * t * (p - q) for x, p, q in zip(g, s[i], s[j])]
    return w


def _top(mu: Sequence[float], cap: float) -> List[float]:
    """Getirisi en yüksek izinli ağırlıklar: en iyiden başlayıp sınıra kadar doldurulur."""
    w, left = [0.0] * len(mu), 1.0
    for i in sorted(range(len(mu)), key=lambda k: -mu[k]):
        w[i] = min(cap, left)
        left -= w[i]
    return w


def suggest(aim: str, mu: Sequence[float], s: List[List[float]], rf: float, cap: float) -> Optional[List[float]]:
    """Ağırlık önerisi. mu ve rf simple ölçüsünde, s = cov(...). En yüksek Sharpe, izinli hiçbir karışımın risksiz faizi geçmesi beklenmiyorsa None."""
    n = len(mu)
    cap = max(cap, 1.0 / n)
    if n == 1 or aim in ("esit", "riskpar"):
        return capped(stats.optimize(mu, s, aim, rf, cap), cap)
    if aim == "minvar":
        return _qp(mu, s, 0.0, cap, [1 / n] * n)
    gain = lambda w: math.fsum(a * b for a, b in zip(w, mu)) - rf
    w = _top(mu, cap)
    if gain(w) <= 1e-9:
        return None
    best, top = w, gain(w) / math.sqrt(stats.port_var(w, s))
    for _ in range(60):                                             # teğet noktada lam = 2·varyans ÷ (getiri − faiz)
        w = _qp(mu, s, 2 * stats.port_var(w, s) / gain(w), cap, w)
        if gain(w) <= 0:
            break
        k = gain(w) / math.sqrt(stats.port_var(w, s))
        if k <= top * (1 + 1e-9):
            break
        best, top = w, k
    return best


def frontier(mu: Sequence[float], s: List[List[float]], cap: float, n: int = 24) -> List[Tuple[float, float]]:
    """Etkin sınır: (oynaklık, beklenen getiri), en düşük riskten en yüksek getiriye."""
    k = len(mu)
    cap = max(cap, 1.0 / k)
    w, out = [1 / k] * k, []
    m = max(max(row[i] for i, row in enumerate(s)) / max(1e-9, max(mu) - min(mu)), 1e-9)
    for i in range(n + 1):
        w = _qp(mu, s, 0.0 if i == 0 else m * 0.01 * 1000 ** ((i - 1) / (n - 1)), cap, w)
        q = (math.sqrt(max(0.0, stats.port_var(w, s))), math.fsum(a * b for a, b in zip(w, mu)))
        if not out or q[1] > out[-1][1] + 1e-6:
            out.append(q)
    return out


class Walk(NamedTuple):
    days: List[int]
    r: Dict[str, List[float]]
    turn: Dict[str, float]         # dönem başına ortalama devir, %
    n: int


def walk(h: Hist, syms: Sequence[str], fixed: Dict[str, float], mode: str, cash: Sequence[float], erp: float, cap: float, train: int = 252, step: int = 63, cost: float = 0.001, win: int = 1) -> Optional[Walk]:
    """Dönem dışı sınama: ağırlık yalnız önceki train günden bulunur, sonraki step gün boyunca izlenir. fixed: karşılaştırılacak sabit ağırlıklar.
    cash: h.days ile aynı günlerin risksiz günlük getirisi; her pencere kendi döneminin faiziyle karşılaştırılır. win: lag()."""
    n = len(h.days) - 1
    if n < train + step:
        return None
    b = h.r[BENCH]
    out: Dict[str, List[float]] = {k: [] for k in (*AIMS, "bugun")}
    turn = {k: 0.0 for k in out}
    old: Dict[str, List[float]] = {}
    i = train + (n - train) % step                                 # son dönem bugün bitsin
    s0, k = i, 0
    while i + step <= n:
        rs = [pooled(h.r[s][i - train:i], win) for s in syms]
        rf = stats.mean(cash[i - train:i]) * stats.DAYS
        mu, cv = expected(mode, rs, pooled(b[i - train:i], win), rf, erp, [home_beta(h, s, i - train, i) for s in syms]), cov(rs)
        for a in out:
            w = [fixed.get(s, 0.0) for s in syms] if a == "bugun" else suggest(a, mu, cv, rf, cap) or suggest("minvar", mu, cv, rf, cap)
            t = sum(abs(x - y) for x, y in zip(w, old[a])) if a in old else 1.0
            turn[a] += t if a in old else 0.0
            v = w[:]
            for j in range(i, i + step):                            # dönem içinde ağırlıklar kendi haline bırakılır
                q = [x * (1 + h.r[s][j]) for x, s in zip(v, syms)]
                g = sum(q) / sum(v) - 1 if sum(v) else 0.0
                out[a].append(g - (t * cost if j == i else 0.0))
                v = q
            z = sum(v)
            old[a] = [x / z for x in v] if z else w
        i += step
        k += 1
    return Walk(h.days[s0:s0 + k * step + 1], out, {a: x / max(1, k - 1) * 100 for a, x in turn.items()}, k)


# --- benzetim -----------------------------------------------------------------------------------------------------------
def paths(r: Sequence[float], months: int, start: float, add: float = 0.0, grow: Optional[float] = None, mode: str = "blok", n: int = 4000, seed: int = 7, target: float = 0.0) -> dict:
    """Portföy değerinin olası yolları: {q: {yüzdelik: ay ay değer}, loss ay ay yatırılanın altında kalma, gone ay ay tükenme, end sıralı son değerler, hit hedefe ulaşma, ever yolda değme, zero sıfırlanma, dd medyan en sert düşüş, dd95}

    blok: geçmişten üçer aylık parçalar olduğu gibi çekilir; düşüşlerin üst üste gelmesi ve uçlar korunur. normal: aylık getiri normal dağılır.
    grow: yıllık bileşik getiri varsayımı (oran). Verilirse geçmişin yalnız oynaklığı ve biçimi kullanılır, ortalaması bununla değiştirilir."""
    lg = [math.log(max(1e-6, 1 + x)) for x in r]
    if len(lg) < 126:
        raise NoData("Benzetim için en az altı aylık günlük getiri gerekir")
    want = math.log(1 + grow) / stats.DAYS if grow is not None else stats.mean(lg)
    rnd = random.Random(seed)
    top, cum = len(lg) - 3 * MONTH, index([math.exp(x) - 1 for x in lg], 1.0)
    cum = [math.log(x) for x in cum]
    got = stats.mean([cum[i + 3 * MONTH] - cum[i] for i in range(top + 1)]) / (3 * MONTH)      # geçmişin iki ucu daha az parçaya girer; ortalama parçalardan ölçülür
    cum = [x + (want - got) * i for i, x in enumerate(cum)]
    mu, sd = want * MONTH, stats.std(lg) * math.sqrt(MONTH)
    cols: List[List[float]] = [[] for _ in range(months + 1)]
    cols[0] = [start] * n
    dds, hit, zero = [], 0, 0
    exp, draw, gauss, blok = math.exp, rnd.random, rnd.gauss, mode == "blok"
    G = [exp(b - a) for a, b in zip(cum, cum[MONTH:])]             # her günden başlayan bir aylık büyüme
    for _ in range(n):
        v, peak, dd, ok, f = start, 1.0, 0.0, bool(target) and start >= target, 1.0
        m = 0
        while m < months:
            if blok:
                i = int(draw() * (top + 1))
                st = (G[i], G[i + MONTH], G[i + 2 * MONTH])
            else:
                st = (exp(gauss(mu, sd)), exp(gauss(mu, sd)), exp(gauss(mu, sd)))
            for g in st:
                if m == months:
                    break
                m += 1
                f *= g                                             # para giriş çıkışından arındırılmış değer: düşüş bununla ölçülür
                if f > peak:
                    peak = f
                elif f / peak - 1 < dd:
                    dd = f / peak - 1
                if v > 0:
                    v = v * g + add
                    if v <= 0:
                        v = 0.0
                        zero += 1
                cols[m].append(v)
                if target and not ok and v >= target:
                    ok = True
        dds.append(dd)
        hit += 1 if ok else 0
    qs = (5, 25, 50, 75, 95)
    q: Dict[int, List[float]] = {p: [] for p in qs}
    loss, gone = [], []
    for m, c in enumerate(cols):
        c.sort()
        gone.append(bisect_right(c, 0.0) / n * 100)
        loss.append(bisect_left(c, start + add * m) / n * 100)
        for p in qs:
            q[p].append(stats.quantile(c, p / 100))
    end = cols[-1]
    dds.sort()
    return {"q": q, "loss": loss, "gone": gone, "end": end, "hit": sum(1 for x in end if x >= target) / n * 100 if target else None, "ever": hit / n * 100 if target else None, "zero": zero / n * 100,
            "dd": stats.quantile(dds, 0.5) * 100, "dd95": stats.quantile(dds, 0.05) * 100, "es5": stats.mean(end[:max(1, n // 20)]), "n": n, "grow": (math.exp(want * stats.DAYS) - 1) * 100}


def regrow(P: dict, k: float, start: float, target: float = 0.0) -> dict:
    """Aynı yolların başka bir büyüme varsayımıyla sonu. Para giriş çıkışı yoksa her yol aynı katsayıyla çarpılır; yeniden benzetim gerekmez."""
    end, n = P["end"], len(P["end"])
    return {"q": {p: [v[-1] * k] for p, v in P["q"].items()}, "loss": [bisect_left(end, start / k) / n * 100], "gone": [0.0], "hit": (n - bisect_left(end, target / k)) / n * 100 if target else None}


# --- ölçüte göre farkın kaynakları ------------------------------------------------------------------------------------------
class Source(NamedTuple):
    name: str
    w: float                        # portföydeki ortalama ağırlık, %
    wb: float                       # ölçütteki ortalama ağırlık, %
    r: Optional[float]              # portföydeki getirisi, %
    rb: Optional[float]             # ölçütteki getirisi, %
    alloc: float
    pick: float


def attribution(b: pf.Book, t: dict, env, start: int) -> Optional[dict]:
    """XU100 ile getiri farkının kaynakları (Brinson–Fachler), gün gün hesaplanıp birleştirilmiş, yüzde puan.

    Birleştirme artıksızdır: Π(1+rp) − Π(1+rb) = Σ (rp−rb) · Π önceki (1+rp) · Π sonraki (1+rb).
    Endeksin sektörleri index_sectors ile kestirilir; bunun gerçek endeksten sapması ve gün içi alım satımın etkisi "rest" içindedir."""
    ds, val, rp, n = t["d"], t["v"], t["r"], len(t["d"])
    ix = index_sectors(env, start)
    if not ix or n < 3:
        return None
    i0 = max(bisect_right(ds, start) - 1, next((i for i, v in enumerate(val) if v > 0), 0))
    lim = max(0, bisect_left(ds, min(ix)) - 1)                     # ix'in ilk günü bir getiridir; tabanı önceki gündür
    cut, i0 = i0 < lim, max(i0, lim)
    if n - i0 < 3:
        return None
    bi = pf.bench("XU100", ds, "TRY", env)
    rb = [0.0] + [b1 / a1 - 1 if a1 and b1 else 0.0 for a1, b1 in zip(bi, bi[1:])]
    after = [1.0] * (n + 1)
    for x in range(n - 1, i0, -1):
        after[x] = after[x + 1] * (1 + rb[x])
    group = {s: (p.a["sector"] or "Diğer") if p.a["kind"] == "EQ" else None for s, p in b.pos.items()}
    paid: Dict[Tuple[int, str], float] = {}
    for q in b.divs:
        g = group.get(q["sym"])
        if g:
            paid[(q["d"], g)] = paid.get((q["d"], g), 0.0) + q["net"]
    last = max(ix)
    A: Dict[str, List[float]] = {}                                 # sektör → [dağılım, seçim, Σw, Σwb, Π(1+r), Π(1+rb)]
    off = div = woff = 0.0
    before, days = 1.0, 0
    for x in range(i0 + 1, n):
        V, d, dp = val[x - 1], ds[x], ds[x - 1]
        k = before * after[x + 1]                                  # günün farkının dönem farkındaki payı
        before *= 1 + rp[x]
        if V <= 0:
            continue
        sec = ix.get(d) or (_live(d) if d > last else {})
        days += 1
        mine: Dict[str, List[float]] = {}
        for s, v in t["sym"].items():
            p, u = b.pos.get(s), v[x - 1]
            if p is None:                                          # nakitte yalnız kur farkı kazançtır
                a1, b1 = env.rate(s[6:], dp), env.rate(s[6:], d)
                gain = u * (b1 / a1 - 1) if a1 and b1 else 0.0
            else:
                gain = v[x] - u - p.inn.get(d, 0.0) + p.out.get(d, 0.0)
            g = group.get(s)
            if g is None:                                          # endeks dışı varlık: endeksin yerine tutulmuş sayılır
                off += k * (gain - u * rb[x]) / V
                woff += u / V
            elif u or gain:
                q = mine.setdefault(g, [0.0, 0.0])
                q[0] += u
                q[1] += gain
        for g in set(mine) | set(sec):
            u, gain = mine.get(g, (0.0, 0.0))
            wb, r = sec.get(g, (0.0, None))
            w, dv = u / V, paid.get((d, g), 0.0)
            a = A.setdefault(g, [0.0, 0.0, 0.0, 0.0, 1.0, 1.0])
            div += k * dv / V
            if r is None:                                          # endekste bulunmayan sektörün bütün etkisi seçimdir
                r = rb[x]
            else:
                a[5] *= 1 + r
            a[0] += k * (w - wb) * (r - rb[x])
            a[1] += k * ((gain - dv) / V - w * r)
            a[2] += w
            a[3] += wb
            a[4] *= 1 + gain / u if u else 1.0
    if not days:
        return None
    src = [Source(g, a[2] / days * 100, a[3] / days * 100, (a[4] - 1) * 100 if a[2] else None, (a[5] - 1) * 100 if a[3] else None, a[0] * 100, a[1] * 100) for g, a in A.items()]
    up, ub = index(rp[i0 + 1:], 1.0)[-1], index(rb[i0 + 1:], 1.0)[-1]
    known = math.fsum(s.alloc + s.pick for s in src) + (off + div) * 100
    return {"src": sorted(src, key=lambda s: -abs(s.alloc + s.pick)), "off": off * 100, "woff": woff / days * 100, "div": div * 100, "rest": (up - ub) * 100 - known, "tot": (up - ub) * 100,
            "rp": (up - 1) * 100, "rb": (ub - 1) * 100, "start": ds[i0], "cut": cut}


_ix: Dict[str, object] = {"key": None}
_ixl = threading.Lock()


def _quarter(d: int) -> int:
    return d // 10000 * 4 + (d // 100 % 100 - 1) // 3


def index_sectors(env, start: int = 0) -> Dict[int, Dict[str, Tuple[float, float]]]:
    """XU100'ün sektörleri, start gününün çeyreğinden bugüne, en çok son iki yıl: {gün: {sektör: (önceki kapanıştaki ağırlık, günün getirisi)}}

    Geçmiş üyelik listesi yayımlanmıyor. Bugünkü üyelerle geriye gitmek yanıltır: çöküp çıkan hisse görünmez, yükselip giren baştan sayılır.
    Endeks üyelerin dolaşımdaki değerle ağırlıklı ortalaması olduğundan, her çeyrekte hangi hisse eklenir ya da çıkarılırsa gerçek endeksin
    günlük getirisine yaklaşılıyorsa üyelik öyle düzeltilir. Son çeyrekte sapma günde 2 baz puan kadardır; geriye gidildikçe büyür."""
    try:
        P = market.panel(520)
    except UserError:                                              # fiyat geçmişi henüz iniyor
        return {}
    key = (P.rev, len(P.C))
    with _ixl:
        if _ix["key"] != key:
            S = set(mdb.col("SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL"))
            q, cap = quotes.market(), market.float_caps(list(P.C))
            U = {c: [None if x is None else x * cap[c] / q[c]["px"] for x in C] for c, C in P.C.items() if cap.get(c)}
            I = pf.bench("XU100", P.days, "TRY", env)
            _ix.update(key=key, S=S, U=U, I=I, out={}, left=sorted({_quarter(d) for d in P.days[1:]}, reverse=True) if len(S) >= 50 and all(I) else [])
        S, U, I, out, left = (_ix[k] for k in ("S", "U", "I", "out", "left"))
        while left and left[0] >= _quarter(start):                  # her çeyreğin üyeliği bir sonrakinden kestirilir
            k = left.pop(0)
            ix = [i for i in range(1, len(P.days)) if _quarter(P.days[i]) == k]
            u = {c: ([v[i - 1] or 0.0 for i in ix], [v[i] - v[i - 1] if v[i] and v[i - 1] else 0.0 for i in ix]) for c, v in U.items()}
            _members(S, u, [I[i] / I[i - 1] - 1 for i in ix])
            for j, i in enumerate(ix):
                sec: Dict[str, List[float]] = {}
                for c in S:
                    if c in u and u[c][0][j]:
                        z = sec.setdefault((inst.get("EQ:" + c) or {}).get("sector") or "Diğer", [0.0, 0.0])
                        z[0] += u[c][0][j]
                        z[1] += u[c][1][j]
                tot = math.fsum(z[0] for z in sec.values())
                out[P.days[i]] = {g: (a / tot, b / a) for g, (a, b) in sec.items()}
        return out


def _members(S: set, u: Dict[str, Tuple[List[float], List[float]]], R: Sequence[float]) -> None:
    """S üyeliğini, kestirilen endeks getirisi R'ye yaklaştıkça tek tek düzeltir (yerinde). Hatayı en az onda bir azaltmayan değişiklik yapılmaz."""
    n = len(R)
    if n < 20:
        return
    A, B = [math.fsum(u[c][0][j] for c in S if c in u) for j in range(n)], [math.fsum(u[c][1][j] for c in S if c in u) for j in range(n)]
    cur = math.fsum((b / a - r) ** 2 for a, b, r in zip(A, B, R))
    for _ in range(12):
        best: Optional[Tuple[float, str, int]] = None
        if cur / n < 9e-8:                                          # günde 3 baz puanın altı: ağırlık yuvarlaması
            return
        for c, (x, y) in u.items():
            k, e = -1 if c in S else 1, 0.0
            top = best[0] if best else cur * 0.9
            for a, b, p, g, r in zip(A, B, x, y, R):
                e += ((b + k * g) / (a + k * p) - r) ** 2
                if e >= top:
                    break
            else:
                best = (e, c, k)
        if not best:
            return
        cur, c, k = best
        x, y = u[c]
        A, B = [a + k * p for a, p in zip(A, x)], [b + k * g for b, g in zip(B, y)]
        S ^= {c}


def _live(d: int) -> Dict[str, Tuple[float, float]]:
    """Bülteni henüz çıkmamış gün: sektörler kotasyonlardan. O gün daha işlem görmemiş hissenin getirisi sıfırdır."""
    q = quotes.market()
    cs = mdb.col("SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL")
    sec: Dict[str, List[float]] = {}
    for c, v in market.float_caps(cs).items():
        x = q.get(c) or {}
        r = (x.get("pct") or 0.0) if x.get("d") == d else 0.0
        if v:
            z = sec.setdefault((inst.get("EQ:" + c) or {}).get("sector") or "Diğer", [0.0, 0.0])
            a = v / (1 + r / 100)
            z[0] += a
            z[1] += v - a
    tot = math.fsum(z[0] for z in sec.values())
    return {g: (a / tot, b / a) for g, (a, b) in sec.items()} if tot else {}


# --- enflasyondan arındırma ---------------------------------------------------------------------------------------------------
def real(days: Sequence[int], r: Sequence[float]) -> Optional[List[float]]:
    """Günlük TL getirilerden aynı günlerin tüketici enflasyonunu çıkarır. Enflasyon serisi bu günlerin hepsini kapsamıyorsa None: yarısı reel yarısı cari bir seri yanıltır."""
    f = series.cpi_daily()
    ix = [f(d) for d in days]
    return [(1 + x) * p / q - 1 for p, q, x in zip(ix, ix[1:], r)] if all(ix) else None

"""Şirket ekranlarının hesabı: puanın bileşenleri ve geçmişi, Altman parçaları, bilanço açıklama günleri ve fiyat tepkisi, temettü yılları."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from . import bars, ca, fin, inst, kapx, market, metrics, series, stats
from .market import peers

# --- puan ----------------------------------------------------------------------------------------------------
LEAST = 5          # yüzdelik için gereken en az şirket; market._scores ile aynı


def sign(k: str) -> int:
    """Alanın yönü: 1 yüksek olan iyi, -1 düşük olan iyi."""
    return metrics.CAT[k][3] if k in metrics.CAT else 1


def kin(sn: Dict[str, dict], code: str) -> List[str]:
    """Aynı mali tablo türündeki bütün paylar; market._scores yüzdelikleri bu kümede hesaplıyor."""
    g = sn[code].get("grp") or ""
    return [c for c, x in sn.items() if (x.get("grp") or "") == g]


def ladder(sn: Dict[str, dict], cs: Iterable[str], k: str) -> List[float]:
    """Yönü düzeltilmiş (büyük olan iyi) sıralı değerler."""
    s = sign(k)
    return sorted(sn[c][k] * s for c in cs if sn[c].get(k) is not None)


def pct(vals: Sequence[float], v: float) -> float:
    """Sıralı listede yüzdelik; eşitlerin ortası alınır."""
    return 100 * (bisect_left(vals, v) + bisect_right(vals, v)) / 2 / len(vals)


def standing(sn: Dict[str, dict], cs: Sequence[str], code: str, k: str) -> Optional[float]:
    """Şirketin o alandaki yüzdeliği (100 en iyi). Zarar eden şirketin F/K'sı yoktur, puanı sıfırdır."""
    v = ladder(sn, cs, k)
    if len(v) < LEAST:
        return None
    x = sn[code]
    if x.get(k) is not None:
        return pct(v, x[k] * sign(k))
    return 0.0 if k == "fk" and x.get("ey") is not None and x["ey"] <= 0 else None


def missing(x: dict, k: str) -> str:
    """Değer neden yok."""
    if k in ("fk", "cfon") and (x.get("ey") or 0) <= 0:
        return "Son 12 ayda zarar var; oran anlamsız" + (", puanı sıfır sayılır" if k == "fk" else "")
    if k in ("fd_favok", "nde"):
        return "Son 12 ay FAVÖK'ü artıda değil ya da tablo eksik"
    if k == "roe" and x.get("grp") and x.get("pddd") is None:
        return "Özkaynak ekside; oran anlamsız"
    if k == "pddd":
        return "Özkaynak ekside; çarpan anlamsız"
    if k in ("m3", "m6", "y1", "sma200", "hi52"):
        return "Yeterli fiyat geçmişi yok"
    if k in ("g_ebitda", "g_net", "gq_net"):
        return "Kıyaslanan dönem zarar ya da kayıtta yok; büyüme oranı hesaplanmaz"
    return "Tabloda yeterli dönem ya da kalem yok"


def pillars(sn: Dict[str, dict], code: str) -> List[dict]:
    """Beş başlığın bileşenleri: değer, sektör medyanı, sektörde ve bütün şirketlerde yüzdelik. Bütün şirketlerdeki yüzdeliklerin ortalaması başlığın puanıdır."""
    x, cs, sec = sn[code], kin(sn, code), peers(sn, code)
    out = []
    for sid, (name, ks) in market.SCORE.items():
        rows = []
        for k in ks:
            if k in metrics.CAT and x.get("grp") and not metrics.applies(k, x["grp"]):
                continue
            v = x.get(k)
            rows.append({"k": k, "v": v, "p": standing(sn, cs, code, k), "ps": standing(sn, sec, code, k), "med": stats.median([sn[c][k] for c in sec if sn[c].get(k) is not None]), "why": "" if v is not None else missing(x, k)})
        out.append({"id": sid, "name": name, "score": x.get(sid), "med": stats.median([sn[c][sid] for c in sec if sn[c].get(sid) is not None]), "rows": rows})
    return out


def rank(sn: Dict[str, dict], cs: Iterable[str], code: str, k: str) -> Tuple[Optional[int], int]:
    """(sıra, kaç şirket içinde); en yüksek değer birincidir."""
    v = sorted((sn[c][k] for c in cs if sn[c].get(k) is not None), reverse=True)
    x = sn[code].get(k)
    return (None if x is None else bisect_left([-a for a in v], -x) + 1), len(v)


# Aynı şeyi ölçen alanlardan yalnız en uçtaki gösterilir
FAMILY = (("fk", "ey"), ("pddd",), ("fd_favok", "fd_satis", "fs"), ("fcfy", "pfcf", "fcfm"), ("dy",), ("roe", "roa", "roic"), ("gm", "ebitm", "ebitdam", "nm"), ("g_rev", "gq_rev"), ("g_ebitda", "gq_ebitda"), ("g_net", "gq_net"), ("g_eq",),
          ("cr", "qr"), ("lev", "de"), ("nde",), ("icr",), ("z",), ("f",), ("at",), ("ccc", "dio", "dso"), ("cfon",), ("nim",), ("npl", "cor"), ("cir",), ("eqa",), ("feer",), ("comb", "loss", "expi"), ("m3", "m6", "y1"), ("hi52",), ("ss20",))


def edges(sn: Dict[str, dict], code: str, lo: float = 25, hi: float = 75) -> Tuple[List[dict], List[dict]]:
    """(güçlü, zayıf): aynı tablo türündeki şirketler arasında en üst ve en alt dörtte birde kalan ölçüler, en uçtan başlayarak."""
    x, cs, sec = sn[code], kin(sn, code), peers(sn, code)
    up, dn = [], []
    for ks in FAMILY:
        best = None
        for k in ks:
            if k == "ss20" or k in metrics.CAT and x.get("grp") and not metrics.applies(k, x["grp"]):
                continue
            p = standing(sn, cs, code, k)
            if p is not None and (best is None or abs(p - 50) > abs(best["p"] - 50)):
                best = {"k": k, "v": x.get(k), "p": p, "ps": standing(sn, sec, code, k), "med": stats.median([sn[c][k] for c in sec if sn[c].get(k) is not None]), "why": "" if x.get(k) is not None else missing(x, k)}
        if best and best["p"] >= hi:
            up.append(best)
        elif best and best["p"] <= lo:
            dn.append(best)
    return sorted(up, key=lambda r: -r["p"]), sorted(dn, key=lambda r: r["p"])


ALTMAN = ((3.25, "Sabit"), (6.56, "İşletme sermayesi ÷ aktif"), (3.26, "Birikmiş kâr ÷ aktif"), (6.72, "Esas faaliyet kârı ÷ aktif"), (1.05, "Özkaynak ÷ borç"))


def altman(f: fin.Fin, p: int = 0) -> Tuple[Optional[float], List[dict]]:
    """Altman Z″ ve parçaları. Formül metrics.ratios ile aynıdır; toplam ona eşit çıkmalıdır (sınanıyor)."""
    p = p or f.last
    g = lambda k: f.get(k, p, "ttm", "", p)
    A, L, a, b, e = g("tot_a"), g("tot_l"), g("cur_a"), g("cur_l"), g("ebit")
    if f.grp != "XI_29" or not A or not L or None in (a, b, e):
        return None, []
    re_ = f.value(p, "2OCD+2OCE+2OCF", stock=True, to=p) or 0
    x = (1.0, (a - b) / A, re_ / A, e / A, (g("eq_all") or 0) / L)
    rows = [{"n": n, "x": None if i == 0 else v, "w": w, "c": w * v} for i, ((w, n), v) in enumerate(zip(ALTMAN, x))]
    return sum(r["c"] for r in rows), rows


# --- puanın geçmişi --------------------------------------------------------------------------------------------
HIST = "skor:gecmis"
NEED = sorted({k for _, ks in market.SCORE.values() for k in ks} | {"ey"})


def _cut(P: market.Panel, i: int, n: int = 320) -> market.Panel:
    """Panelin i. güne kadarki son n günü."""
    q, a = object.__new__(market.Panel), max(0, i - n + 1)
    q.days = P.days[a:i + 1]
    for k in ("C", "T", "H", "L", "V"):
        setattr(q, k, {c: v[a:i + 1] for c, v in getattr(P, k).items()})
    return q


def job_skor(ctx=None, quarters: int = 8) -> str:
    """Son çeyreklerin puanlarını o gün bilinen tablo ve fiyatla yeniden hesaplar; bilanço panosunun geçmiş çeyrek medyanlarını da yazar. Ağ kullanmaz."""
    P = market.panel(1300)
    top = max((p for p, in mdb.tuples("SELECT period FROM fin GROUP BY period HAVING COUNT(*)>=100")), default=0)
    if not top:
        return "Mali tablo yok"
    ps = [fin.back(top, i) for i in range(quarters)][::-1]
    days = [min(P.days[-1], metrics.available(p)) for p in ps]
    cut = {}
    for p, d in zip(ps, days):
        i = P.idx(d)
        if i >= 250:
            cut[p] = (d, i, _cut(P, i))
    sn = market.snap()[1]
    snaps: Dict[int, Dict[str, dict]] = {p: {} for p in cut}
    grow: Dict[int, Dict[str, list]] = {p: {} for p in ps}
    codes = sorted(P.C)
    for j, code in enumerate(codes):
        if ctx and j % 20 == 0:
            ctx.step(j, len(codes), code)
        if ctx and j % 10 == 9:
            ctx.sleep(0.05)                                # uzun hesap ekranları bekletmesin
        try:
            f = fin.load(code, fetch=False)
        except (UserError, FetchError):
            f = None
        sec = (sn.get(code) or {}).get("sector")
        if f and code == inst.main_class(code):
            for p in ps:
                if p in f.data:
                    v = [f.growth(k, p, "q", "reel") for k in ("rev", "ebitda", "net")]
                    if any(x is not None for x in v):
                        a, b = f.get("net", p, "q", "", p), f.get("net", p - 100, "q", "", p)
                        grow[p][code] = v + [None if a is None else int(a > 0), None if b is None else int(b > 0), sec]
        n = metrics.shares(code, f)[0]
        at = None
        if n and cut:
            ds, caps = metrics.mcap_history(code, min(d for d, _, _ in cut.values()) - 100, n)
            at = bars.asof(ds, caps, 40)
        for p, (d, i, Q) in cut.items():
            t = market.technicals(code, Q)
            if not t:
                continue
            x = {k: v for k, v in t.items() if k in NEED}
            if f:
                q = [z for z in f.periods if metrics.available(z, f.off) <= d and z > fin.back(p, 3)]
                cap = at(d) if at else None
                if q and cap:
                    r = metrics.ratios(f, q[-1], cap, n, metrics.dps12(code, d), t["c"])
                    x.update({k: r[k] for k in NEED if r.get(k) is not None})
                    x["grp"] = f.grp
            snaps[p][code] = x
    out: Dict[str, Any] = {"days": [], "periods": [], "codes": {}, "n": []}
    for p in sorted(snaps):
        s = snaps[p]
        market._scores(s)
        done = [c for c, x in s.items() if x.get("score") is not None]
        if len(done) < 100:
            continue
        i = len(out["days"])
        out["days"].append(cut[p][0])
        out["periods"].append(p)
        out["n"].append(len(done))
        for c, x in s.items():
            v = {k: round(x[k], 1) for k in ("score", *market.SCORE) if x.get(k) is not None}
            if v:
                for k, y in v.items():
                    out["codes"].setdefault(c, {}).setdefault(k, {})[i] = y
    out["codes"] = {c: {k: [v.get(i) for i in range(len(out["days"]))] for k, v in x.items()} for c, x in out["codes"].items()}
    cache.write(HIST, out, "Hesap", tr.iso(P.days[-1]))
    cache.write("ern:gecmis", {str(p): v for p, v in grow.items() if len(v) >= 100}, "Hesap", tr.iso(P.days[-1]))
    return f"{len(out['days'])} çeyrek, {len(out['codes'])} hisse"


# --- bilanço -----------------------------------------------------------------------------------------------------
def reports(code: str) -> Dict[int, dict]:
    """Dönem → o dönemin ilk finansal rapor bildirimi. Düzeltilen rapor sonradan yeniden yayımlanır; piyasa ilkiyle öğrenir."""
    out: Dict[int, dict] = {}
    for r in mdb.rows("SELECT k.idx,k.ts,k.d,CAST(k.year AS INT) year,CAST(k.period AS INT) period,k.late FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.cls='FR' AND k.subject='Finansal Rapor' AND CAST(k.year AS INT)>0 AND CAST(k.period AS INT) BETWEEN 1 AND 4 ORDER BY k.ts,k.idx", code):
        out.setdefault(r["year"] * 100 + r["period"] * 3, r)
    return out


def season(p: int) -> Dict[str, dict]:
    """Bir dönemin raporunu açıklayan hisseler: kod → ilk bildirim."""
    out: Dict[str, dict] = {}
    for r in mdb.rows("SELECT s.code,k.idx,k.ts,k.d,k.late FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE k.cls='FR' AND k.subject='Finansal Rapor' AND CAST(k.year AS INT)=? AND CAST(k.period AS INT)=? ORDER BY k.ts,k.idx", p // 100, p % 100 // 3):
        out.setdefault(r["code"], r)
    return out


STEPS = (1, 5, 20)


def reactions(rs: Dict[int, dict], d: List[int], c: list, b: list) -> Dict[int, dict]:
    """Her raporun ardından 1, 5, 20 işlem günü sonra getiri ve XU100'e göre fark; "o": açıklamadan önceki beş işlem günü."""
    out = {}
    for p, r in rs.items():
        x: Dict[str, Optional[float]] = {}
        for n in STEPS:
            x[f"r{n}"], x[f"x{n}"] = kapx.move(d, c, b, r["ts"], n)
        i = kapx.first_index(d, r["ts"])
        ok = 6 <= i <= len(d) and c[i - 1] and c[i - 6]
        x["o"] = ((c[i - 1] / c[i - 6]) / (b[i - 1] / b[i - 6]) - 1) * 100 if ok and b[i - 1] and b[i - 6] else None
        out[p] = x
    return out


def summary(xs: Iterable[Optional[float]]) -> Optional[dict]:
    """Bir tepki dizisinin özeti."""
    v = [x for x in xs if x is not None]
    if not v:
        return None
    return {"n": len(v), "avg": sum(v) / len(v), "med": stats.median(v), "abs": sum(abs(x) for x in v) / len(v), "win": 100 * sum(1 for x in v if x > 0) / len(v), "hi": max(v), "lo": min(v)}


# --- temettü -----------------------------------------------------------------------------------------------------
def cpi() -> Callable[[int], Optional[float]]:
    """Ay → TÜFE. Seri henüz indirilemediyse hep boş döner: reel sütunlar boş kalır ama temettü ekranı açılır."""
    try:
        series.cpi_index()
        return series.cpi_at
    except FetchError:
        return lambda ym: None


def paid_total(code: str) -> Dict[int, float]:
    """Yıl → şirketin ödediği toplam brüt temettü, ödendiği günün parasıyla (bütün pay grupları)."""
    out: Dict[int, float] = {}
    for k in inst.classes(code):
        cap = metrics.capital(k)
        for e in ca.events(k):
            if e["cash"] and e["d"] <= cal.today():
                n = ca.shares_at(k, e["d"], cap)
                if n:
                    out[e["d"] // 10000] = out.get(e["d"] // 10000, 0) + e["cash"] * n
    return out


def dividend_years(code: str, usd=None) -> List[dict]:
    """Yıl yıl hisse başına brüt temettü, bugünkü pay sayısına göre: nominal, bugünkü parayla ve ödeme günü kuruyla dolar."""
    now, at = cal.today(), cpi()
    c1 = at(now // 100)
    by: Dict[int, dict] = {}
    for x in metrics.dividends(code, 0, now):
        y = by.setdefault(x["d"] // 10000, {"y": x["d"] // 10000, "n": 0, "tl": 0.0, "reel": 0.0, "usd": 0.0})
        y["n"] += 1
        y["tl"] += x["gross"]
        c0, u = at(x["d"] // 100), usd(x["d"]) if usd else None
        y["reel"] = None if y["reel"] is None or not c0 or not c1 else y["reel"] + x["gross"] * c1 / c0
        y["usd"] = None if y["usd"] is None or not u else y["usd"] + x["gross"] / u
    return [by[y] for y in sorted(by)]


def streak(years: Iterable[int], this: int) -> int:
    """Üst üste kaç takvim yılı temettü ödendi. Bu yıl henüz ödenmediyse geçen yıldan geriye sayılır."""
    ys = set(years)
    y = this if this in ys else this - 1
    n = 0
    while y in ys:
        n, y = n + 1, y - 1
    return n


year_sum = metrics.year_sum


def dps(pays: List[dict], d: int = 0) -> float:
    """Son 12 ayda hisse başına brüt temettü, bugünkü pay sayısına göre."""
    return year_sum([(tr.to_date(p["d"]).toordinal(), p["gross"]) for p in pays], tr.to_date(d or cal.today()).toordinal())


def yield_history(days: List[int], closes: List[Optional[float]], pays: List[dict]) -> List[Optional[float]]:
    """Her gün için son bir yılın brüt temettüsü ÷ o günkü fiyat, %. Fiyat ve temettü bugünkü pay sayısına göre düzeltilmiş olmalı.
    Yıllık ödeme bir öncekinden iki aya kadar geç geldiyse aradaki günlerde önceki ödeme sayılır: verim o günlerde sıfıra inmiş değildir."""
    ev = sorted((tr.to_date(p["d"]).toordinal(), p["gross"]) for p in pays)
    out, near, s = [], None, 0.0
    for d, c in zip((tr.to_date(d).toordinal() for d in days), closes):
        k = (bisect_right(ev, (d, float("inf"))), bisect_right(ev, (d - 365, float("inf"))))
        if k != near:                                      # toplam yalnız pencereye giren ya da çıkan ödeme olunca değişir
            near, s = k, year_sum(ev, d)
            if not s and 0 < k[0] < len(ev) and ev[k[0]][0] - ev[k[0] - 1][0] <= 425:
                s = year_sum(ev, ev[k[0] - 1][0])
        out.append(100 * s / c if c else None)
    return out


def recovery(days: List[int], closes: List[Optional[float]], d: int) -> Tuple[Optional[float], Optional[int], Optional[int]]:
    """Temettü günü: (önceki kapanış, fiyatın o kapanışa yeniden ulaşması kaç işlem günü sürdü, bugüne kadar geçen işlem günü). Fiyatlar yalnız bölünmeye göre düzeltilmiş olmalı."""
    i = bisect_left(days, d)
    if i < 1 or i >= len(days) or not closes[i - 1]:
        return None, None, None
    base = closes[i - 1]
    k = next((j for j in range(i, len(days)) if closes[j] and closes[j] >= base), None)
    return base, None if k is None else k - i + 1, len(days) - i


def payers(this: int = 0) -> Dict[str, dict]:
    """Her hissenin temettü sicili: ödeme yapılan yıllar, üst üste yıl, son 12 ay ve önceki 12 ay toplamı (reel karşılaştırma)."""
    now, at = cal.today(), cpi()
    this = this or now // 10000
    cut = tr.ymd(stats.add_months(tr.to_date(now), -12))
    cut2 = tr.ymd(stats.add_months(tr.to_date(now), -24))
    ys: Dict[str, set] = {}
    for c, d in mdb.tuples("SELECT code,d FROM ca WHERE cash>0 AND d<=?", now):
        ys.setdefault(c, set()).add(d // 10000)
    out = {}
    for c, v in ys.items():
        a, b = 0.0, 0.0
        if max(v) >= this - 2:
            ps = metrics.dividends(c, cut2 + 1, now)
            real = [dict(x, gross=x["gross"] * k1 / k0) for x in ps for k0, k1 in [(at(x["d"] // 100), at(now // 100))] if k0 and k1]
            a, b = dps(real), dps([x for x in real if x["d"] <= cut], cut)
            nom = dps(ps)
        out[c] = {"years": len(v), "streak": streak(v, this), "first": min(v), "last": max(v), "dps": nom if max(v) >= this - 2 else 0.0, "reel": (a / b - 1) * 100 if a and b else None}
    return out

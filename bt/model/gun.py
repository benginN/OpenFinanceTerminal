"""Bir işlem gününün özeti: endeks, genişlik, sektörler, katkı, olağan dışı hareketler ve o gün açıklananlar."""
from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_right
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import cal, tr
from ..core.db import mdb
from . import bars, hisse, inst, market, quotes, vade

LOOK = 250                      # zirve, dip ve sıralama penceresi, işlem günü
DEPTH = 1300                    # en eski gün bu kadar işlem gününden LOOK eksiği
LIQUID = 20e6                   # olağan dışı hareket aranan hissenin en az ortalama günlük hacmi, TL

# Bildirim konuları: (grup, önem). Önemi 3'ten küçük olan, fiyat hareketine neden olarak gösterilmez.
SUBJECT: Dict[str, Tuple[str, int]] = {
    "Finansal Rapor": ("Finansal rapor", 5),
    "Yeni İş İlişkisi": ("Yeni iş ve ihale", 5), "İhale Süreci / Sonucu": ("Yeni iş ve ihale", 5), "Sözleşme İmzalanması": ("Yeni iş ve ihale", 5),
    "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim": ("Temettü", 4), "Kar Payı Avansı Ödemesi İşlemlerine İlişkin Bildirim": ("Temettü", 4), "Kar Dağıtım Politikası": ("Temettü", 2),
    "Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim": ("Sermaye işlemi", 5), "Sermaye Artırımı veya Azaltımı Bildirimi": ("Sermaye işlemi", 5), "Kayıtlı Sermaye Tavanı İşlemlerine İlişkin Bildirim": ("Sermaye işlemi", 2),
    "Birleşme İşlemlerine İlişkin Bildirim": ("Birleşme ve ortaklık", 5), "Bölünme İşlemlerine İlişkin Bildirim": ("Birleşme ve ortaklık", 5), "Pay Alım Teklifi Yoluyla Pay Toplanmasına İlişkin Bildirim": ("Birleşme ve ortaklık", 5),
    "Ayrılma Hakkı Kullanımına İlişkin Bildirim": ("Birleşme ve ortaklık", 4), "Finansal Duran Varlık Edinimi": ("Birleşme ve ortaklık", 4), "Finansal Duran Varlık Satışı": ("Birleşme ve ortaklık", 4),
    "Payların Geri Alınmasına İlişkin Bildirim": ("Geri alım", 2), "Geri Alınan Payların Elden Çıkarılması": ("Geri alım", 3),
    "Pay Alım Satım Bildirimi": ("Ortak ve yönetici işlemi", 3), "Fon Kurucusu Tarafından Yapılan Pay Alım Satım Bildirimi": ("Ortak ve yönetici işlemi", 2), "Toptan Alış Satış İşlemi Bildirimi": ("Ortak ve yönetici işlemi", 4),
    "Maddi Duran Varlık Alımı": ("Yatırım ve varlık", 3), "Maddi Duran Varlık Satımı": ("Yatırım ve varlık", 3), "Maddi Duran Varlık Kiraya Verilmesi veya Ayni Hak Tesisi": ("Yatırım ve varlık", 2),
    "Özel Durum Açıklaması": ("Özel durum", 4), "Haber ve Söylentilere İlişkin Açıklama": ("Özel durum", 5), "Olağan Dışı Fiyat ve Miktar Hareketleri": ("Özel durum", 5), "Geleceğe Dönük Değerlendirmeler": ("Özel durum", 5),
    "Faaliyetlerin Kısmen veya Tamamen Durdurulması ya da İmkansız Hale Gelmesi": ("Özel durum", 5), "TTK'nın 376. Maddesi Kapsamında Yapılan İşlemler": ("Özel durum", 5),
    "Ortaklık Aleyhine Dava Açılması veya Davaya İlişkin Gelişmeler": ("Özel durum", 4), "İlişkili Taraf İşlemleri": ("Özel durum", 2), "Kredi Derecelendirmesi": ("Kredi notu", 3),
    "Finansal Tablo ve-veya Dipnot Değişikliği": ("Finansal rapor", 4),
}


def days() -> List[int]:
    return market.panel(DEPTH).days[LOOK:]


def pick(d: int) -> int:
    """İstenen gün ya da ondan önceki son işlem günü."""
    ds = days()
    return ds[max(0, bisect_right(ds, d) - 1)]


def gap(d: int) -> Optional[int]:
    """Bir önceki işlem gününün bülteni depoda yoksa eldeki son gün; o zaman "gün" değişimleri birkaç günlüktür."""
    P = market.panel(DEPTH)
    i = P.idx(d)
    q = P.days[i - 1] if i else None
    return q if q and q != cal.prev_trading_day(d) else None


def _std(v: Sequence[float]) -> Optional[float]:
    if len(v) < 20:
        return None
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def stock(P: market.Panel, c: str, i: int) -> Optional[dict]:
    """Hissenin i. işlem günündeki hali; o gün işlem görmediyse ya da son 20 günde önceki kapanışı yoksa None."""
    T = P.T.get(c) or []
    if not 0 < i < len(T) or not T[i]:
        return None
    j = i - 1
    while j >= max(0, i - 20) and not T[j]:
        j -= 1
    if j < 0 or not T[j]:
        return None
    C, V, H, L = P.C[c], P.V[c], P.H[c], P.L[c]
    rs = [T[k] / T[k - 1] - 1 for k in range(max(1, j - 60), j + 1) if T[k] and T[k - 1]]
    sd = _std(rs)
    vs = [x for x in V[max(0, i - 20):i] if x]
    avg = sum(vs) / len(vs) if vs else None
    old = [x for x in C[max(0, i - LOOK):i] if x]
    r = T[i] / T[j] - 1
    ex = abs(C[i] / C[j] / (1 + r) - 1) > 1e-6                     # bugün temettü ya da bölünme var: baz fiyat önceki kapanış değildir
    lim = hisse.state(H[i], L[i], C[i], C[i] / (1 + r), int(ex))[0]
    return {"px": C[i], "ret": r * 100, "z": r / sd if sd else None, "val": V[i] or 0, "avg": avg, "rvol": V[i] / avg if avg and V[i] else None,
            "hi": len(old) >= LOOK * 0.9 and C[i] >= max(old), "lo": len(old) >= LOOK * 0.9 and C[i] <= min(old),
            "top": lim == 1, "bot": lim == -1, "prev": C[j], "idle": i - j > 1}


def stocks(d: int) -> Dict[str, dict]:
    """O gün işlem gören hisseler: getiri, kendi oynaklığına göre büyüklük, hacim katı, zirve ve dip."""
    P = market.panel(DEPTH)
    i = P.idx(d)
    return {c: x for c, x in ((c, stock(P, c, i)) for c in P.T) if x}


def float_caps(xs: Dict[str, dict]) -> Dict[str, float]:
    """Önceki kapanıştaki dolaşımdaki değer; bugünkü dolaşımdaki pay sayısıyla (bölünmeler düzeltilmiş fiyatta zaten var)."""
    P = market.panel(DEPTH)
    now = market.float_caps(xs)
    out = {}
    for c, x in xs.items():
        last = market._last(P.C[c])
        if now.get(c) and last:
            out[c] = now[c] * x["prev"] / last
    return out


def index_day(code: str, d: int) -> Optional[dict]:
    """Endeksin o günkü durumu ve son bir yıldaki yeri."""
    if not inst.get("IDX:" + code):
        return None
    h = bars.hist("IDX:" + code, fresh=False)
    i = bisect_right(h["d"], d) - 1
    if i < 1 or h["d"][i] != d:
        return None
    c = h["c"]
    rs = [c[k] / c[k - 1] - 1 for k in range(max(1, i - LOOK + 1), i + 1)]
    r = rs[-1]
    hi = max(c[max(0, i - LOOK):i + 1])
    out = {"px": c[i], "prev": c[i - 1], "ret": r * 100, "o": h["o"][i], "h": h["h"][i], "l": h["l"][i], "n": len(rs), "dd": (c[i] / hi - 1) * 100,
           "rank": 1 + sum(1 for x in rs[:-1] if (x > r if r >= 0 else x < r))}
    per = market.period_starts(d)
    for k in ("w1", "m1", "ytd", "y1"):
        j = bisect_right(h["d"], per[k]) - 1
        out[k] = (c[i] / c[j] - 1) * 100 if j >= 0 else None
    return out


INDICES = ["XU100", "XU030", "XUTUM", "XBANK", "XUSIN", "XHOLD", "XUTEK", "XUHIZ"]


def indices(d: int, codes: Sequence[str] = INDICES) -> List[dict]:
    """Başlıca BIST endeksleri, o gün için."""
    return [dict(x, code=c, name=inst.get("IDX:" + c)["name"] or c) for c, x in ((c, index_day(c, d)) for c in codes) if x]


def turnover(d: int, n: int = 20) -> dict:
    """Pay piyasasının toplam hacmi, son n gün ortalaması ve bundan yüksek hacimli son gün."""
    P = market.panel(DEPTH)
    i = P.idx(d)
    a = max(0, i - LOOK)
    tot = [0.0] * (i - a + 1)
    for V in P.V.values():
        for k in range(a, i + 1):
            tot[k - a] += V[k] or 0
    t = tot[-1]
    prev = tot[-1 - n:-1]
    since = next((P.days[a + k] for k in range(len(tot) - 2, -1, -1) if tot[k] > t), None)
    return {"val": t, "avg": sum(prev) / len(prev) if prev else None, "since": since}


def contributions(xs: Dict[str, dict], caps: Dict[str, float], members: Sequence[str], level: float) -> List[dict]:
    """Endekse puan katkısı; bugünkü üyeler ve dolaşım oranlarıyla yaklaşık."""
    ms = [m for m in members if m in xs and caps.get(m)]
    tot = sum(caps[m] for m in ms)
    return sorted(({"code": m, "ret": xs[m]["ret"], "w": caps[m] / tot * 100, "pt": caps[m] / tot * xs[m]["ret"] / 100 * level} for m in ms), key=lambda r: -r["pt"]) if tot else []


def sectors(xs: Dict[str, dict], caps: Dict[str, float]) -> List[dict]:
    g: Dict[str, List[str]] = {}
    for c in xs:
        g.setdefault((inst.get("EQ:" + c) or {}).get("sector") or "Diğer", []).append(c)
    out = []
    for s, cs in g.items():
        w = [(caps[c], xs[c]["ret"]) for c in cs if caps.get(c)]
        if len(cs) >= 2 and w:
            out.append({"sector": s, "n": len(cs), "ret": sum(a * b for a, b in w) / sum(a for a, _ in w), "up": sum(1 for c in cs if xs[c]["ret"] > 0), "dn": sum(1 for c in cs if xs[c]["ret"] < 0), "val": sum(xs[c]["val"] for c in cs)})
    return sorted(out, key=lambda r: -r["ret"])


# --- bildirimler ----------------------------------------------------------------------------------------------------------
def window(d: int) -> Tuple[str, str]:
    """O günün fiyatına girebilen bildirimlerin aralığı: önceki kapanıştan bu günün kapanışına."""
    f = lambda t: t.strftime("%Y-%m-%d %H:%M:%S")
    p = cal.prev_trading_day(d)
    return f(dt.datetime.combine(tr.to_date(p), cal.session(p)[1])), f(dt.datetime.combine(tr.to_date(d), cal.session(d)[1]))


def notices(d: int) -> List[dict]:
    a, b = window(d)
    return mdb.rows("SELECT * FROM kap WHERE ts>? AND ts<=? AND codes<>'' ORDER BY ts DESC", a, b)


def covered(d: int) -> bool:
    return bool(mdb.val("SELECT 1 FROM kap_days WHERE d=? LIMIT 1", d)) or bool(mdb.val("SELECT 1 FROM kap WHERE d=? LIMIT 1", d))


def reasons(d: int, codes: Sequence[str], back: int = 3) -> Dict[str, List[dict]]:
    """Hisse başına fiyata girebilecek bildirimler: önce o günün, sonra önceki `back` işlem gününün önemlileri (old=True)."""
    a, b = window(d)
    p = d
    for _ in range(back):
        p = tr.ymd(cal.prev_trading_day(p))
    first, _ = window(p)
    out: Dict[str, List[dict]] = {}
    want = set(codes)
    for r in mdb.rows("SELECT s.code c, k.* FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE k.ts>? AND k.ts<=? AND k.codes<>''", first, b):
        w = SUBJECT.get(r["subject"], ("", 0))[1]
        r["old"] = r["ts"] <= a
        if r["c"] in want and w >= (4 if r["old"] else 3):
            out.setdefault(r["c"], []).append(r)
    for v in out.values():
        v.sort(key=lambda r: (r["old"], -SUBJECT[r["subject"]][1], -r["idx"]))
    return out


EXCH = {"Pay İşlem Sırası Kapatma / Açma": "işlem sırası kapandı ya da açıldı", "Sermaye Piyasası Kurulu Tedbir Kararı": "SPK tedbiri", "Pazar Değişikliği": "pazar değişikliği", "Toptan Alış Satış İşlemi": "toptan işlem",
        "Özsermaye Hallerine İlişkin Borsa Duyurusu": "borsa duyurusu", "Rüçhan Hakkı Referans Fiyatı": "rüçhan"}


def exchange(d: int) -> Dict[str, dict]:
    """Borsa duyurularından hisse başına: devre kesici sayısı ve tedbirler."""
    out: Dict[str, dict] = {}
    for c, s in mdb.tuples("SELECT s.code,k.subject FROM kap k JOIN kap_sym s ON s.idx=k.idx WHERE k.d=? AND k.cls='DKB'", d):
        x = out.setdefault(c, {"halt": 0, "tags": []})
        s = s.strip()
        if s == "Pay Bazında Devre Kesici Bildirimi":
            x["halt"] += 1
        elif s in EXCH and EXCH[s] not in x["tags"]:
            x["tags"].append(EXCH[s])
    return out


def by_group(rows: List[dict]) -> List[Tuple[str, int, int]]:
    """(grup, bildirim sayısı, şirket sayısı)"""
    g: Dict[str, Tuple[int, set]] = {}
    for r in rows:
        s = SUBJECT.get(r["subject"])
        if s:
            n, cs = g.get(s[0], (0, set()))
            g[s[0]] = (n + 1, cs | set(r["codes"].split(",")))
    return sorted(((k, n, len(cs)) for k, (n, cs) in g.items()), key=lambda t: -t[2])


# --- akım -------------------------------------------------------------------------------------------------------------------
def shorts(d: int, xs: Dict[str, dict], n: int = 10) -> List[dict]:
    """Açığa satış payı en yüksek likit hisseler ve kendi 20 günlük ortalamaları."""
    ids = {r["id"]: r["code"] for r in inst.equities()}
    P = market.panel(DEPTH)
    k = P.idx(d)
    a = P.days[max(0, k - 20)]
    old: Dict[int, List[float]] = {}
    now: Dict[int, float] = {}
    for i, q, s in mdb.tuples("SELECT inst,d,ss_val FROM bist WHERE d>=? AND d<=? AND ss_val>0", a, d):
        if q == d:
            now[i] = s
        else:
            old.setdefault(i, []).append(s)
    out = []
    for i, s in now.items():
        x = xs.get(ids.get(i, ""))
        if x and x["val"] >= LIQUID:
            tot = sum(v for v in P.V[ids[i]][max(0, k - 20):k] if v)
            avg = sum(old.get(i, [])) / tot * 100 if tot else None
            out.append({"code": ids[i], "ret": x["ret"], "ss": s, "share": s / x["val"] * 100, "avg": avg})
    return sorted(out, key=lambda r: -r["share"])[:n]


def foreign(d: int, n: int = 8) -> Optional[dict]:
    """Yabancı payı o gün en çok artan ve azalan hisseler (puan)."""
    ds = mdb.col("SELECT DISTINCT d FROM yab WHERE d<=? ORDER BY d DESC LIMIT 2", d)
    if len(ds) < 2 or ds[0] != d:
        return None
    a, b = (dict(mdb.tuples("SELECT code,ratio FROM yab WHERE d=?", x)) for x in ds)
    v = sorted(((c, a[c], a[c] - b[c]) for c in a if c in b and a[c] is not None and b[c] is not None), key=lambda t: -t[2])
    return {"prev": ds[1], "up": [t for t in v[:n] if t[2] > 0], "dn": [t for t in v[::-1][:n] if t[2] < 0]}


def actions(a: int, b: int) -> List[dict]:
    """[a, b] aralığında uygulanan sermaye işlemleri ve temettüler."""
    return [e for e in mdb.rows("SELECT * FROM ca WHERE d>=? AND d<=? ORDER BY d,code", a, b) if inst.get("EQ:" + e["code"])]


WORLD = ["W:SPX", "W:NDX", "W:SX5E", "W:NKY", "US:EEM", "W:VIX", "FX:DXY", "FX:USDTRY", "FX:EURTRY", "CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:BRENT", "RT:US10Y", "RT:TR10Y", "RT:TR2Y", "CRY:BTCUSD"]


def world(d: int, syms: Sequence[str] = WORLD) -> List[dict]:
    """O günkü kapanışlar. Faizde değişim baz puandır."""
    out = []
    per = market.period_starts(d)
    last = market.panel(DEPTH).days[-1]
    for s in syms:
        r = inst.get(s)
        if not r:
            continue
        h = bars.maybe(s, tr.ymd(tr.to_date(d) - dt.timedelta(days=420)), adj="split", fresh=False)
        q = quotes.get(s) if d == last else None                 # son günün kapanışı seriye girmeden önce kotasyonda bulunur
        if q and q["d"] == d and q["px"] is not None and h["d"] and h["d"][-1] < d:
            if q["prev"] and h["d"][-1] < tr.ymd(cal.prev_trading_day(d)):       # arada eksik gün varsa önceki kapanış da kotasyondan
                h = {"d": h["d"] + [tr.ymd(cal.prev_trading_day(d))], "c": h["c"] + [q["prev"]]}
            h = {"d": h["d"] + [d], "c": h["c"] + [q["px"]]}
        i = bisect_right(h["d"], d) - 1
        if i < 1 or (tr.to_date(d) - tr.to_date(h["d"][i])).days > 5:
            continue
        rt = r["kind"] == "RT"
        chg = lambda j: None if j < 0 or not h["c"][j] else (h["c"][i] - h["c"][j]) * 100 if rt else (h["c"][i] / h["c"][j] - 1) * 100
        x = {"sym": s, "name": r["name"], "kind": r["kind"], "d": h["d"][i], "px": h["c"][i], "ret": chg(i - 1) if h["d"][i] == d else None, "roll": False}
        if x["ret"] is not None and r["kind"] == "CMD":
            x["roll"], base = vade.roll(s, d, h["d"][i - 1])
            if x["roll"]:
                x["ret"] = (h["c"][i] / base - 1) * 100 if base else None
        for k in ("w1", "m1", "ytd"):
            x[k] = chg(bisect_right(h["d"], per[k]) - 1)
        out.append(x)
    return out


# --- yazı ---------------------------------------------------------------------------------------------------------------------
GUN = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


def weekday(d: int) -> str:
    return GUN[tr.to_date(d).weekday()]


def names(xs: Sequence[str]) -> str:
    """a, b ve c"""
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " ve " + xs[-1] if xs else ""


def story(d: int, ix: Optional[dict], tv: dict, xs: Dict[str, dict], secs: List[dict], pts: List[dict], wd: List[dict], groups: List[tuple], movers: List[str]) -> List[str]:
    """Günün birkaç cümlelik özeti. Yalnız hesaplanan sayıları yazar, yorum katmaz."""
    p = lambda x, n=2: tr.pct(x, n, True)
    out = []
    if ix:
        r = ix["ret"]
        t = f"XU100 günü {tr.fmt(ix['px'], 2)} puanda, " + ("değişmeden" if abs(r) < 0.005 else f"{tr.pct(abs(r), 2)} {'artıda' if r > 0 else 'ekside'}") + " kapattı"
        if ix["n"] >= 200 and ix["rank"] <= 15:
            t += f"; son bir yılın en {'iyi' if r >= 0 else 'kötü'} " + ("günü" if ix["rank"] == 1 else f"{ix['rank']}. günü")
        if ix.get("h") and ix.get("l"):
            t += f". Gün içinde {tr.fmt(ix['l'], 0)} ile {tr.fmt(ix['h'], 0)} arasında gezindi"
        if ix["n"] >= 200:
            t += ". Bu, son bir yılın en yüksek kapanışı" if ix["dd"] == 0 else f". Son bir yılın en yüksek kapanışından {tr.pct(-ix['dd'], 1)} aşağıda"
        out.append(t + ".")
    if tv.get("val"):
        half = cal.is_half_day(d)
        t = f"Pay piyasasında {'yarım günde ' if half else ''}{tr.big(tv['val'])} TL işlem oldu"
        if tv.get("avg"):
            k = (tv["val"] / tv["avg"] - 1) * 100
            t += f"; tam günlerin 20 günlük ortalaması {tr.big(tv['avg'])} TL" if half else ", son 20 günün ortalamasına yakın" if abs(k) < 5 else f", son 20 günün ortalamasından {tr.pct(abs(k), 0)} {'fazla' if k > 0 else 'az'}"
        old = tv.get("since")
        if old is None or (tr.to_date(d) - tr.to_date(old)).days > 45:
            t += "; " + (f"{tr.day(old)} gününden beri en yüksek hacim" if old else "son bir yılın en yüksek hacmi")
        out.append(t + ".")
    up, dn = sum(1 for x in xs.values() if x["ret"] > 0), sum(1 for x in xs.values() if x["ret"] < 0)
    if up + dn:
        tot = sum(x["val"] for x in xs.values())
        t = f"{up} hisse yükseldi, {dn} hisse düştü"
        if tot:
            t += f"; hacmin {tr.pct(100 * sum(x['val'] for x in xs.values() if x['ret'] > 0) / tot, 0)} kadarı yükselenlerdeydi"
        hi, lo = sum(1 for x in xs.values() if x["hi"]), sum(1 for x in xs.values() if x["lo"])
        if hi + lo:
            t += f". {hi} hisse 52 haftanın zirvesinde, {lo} hisse dibinde kapandı"
        a, b = sum(1 for x in xs.values() if x["top"]), sum(1 for x in xs.values() if x["bot"])
        if a + b >= 5:
            t += f"; {a} tavan, {b} taban vardı"
        out.append(t + ".")
    if len(secs) >= 6:
        f = lambda rs: names([f"{s['sector']} ({p(s['ret'])})" for s in rs])
        ilk, alt = f(secs[:3]), f(secs[::-1][:3])
        out.append(f"Bütün sektörler yükseldi; önde {ilk}; sonda {alt}." if secs[-1]["ret"] > 0 else f"Bütün sektörler düştü; en az düşen {ilk}; sonda {alt}." if secs[0]["ret"] < 0 else f"Önde {ilk}; sonda {alt}.")
    if len(pts) >= 6:
        q = lambda rs: names([f"{r['code']} ({tr.fmt(r['pt'], 1, True)})" for r in rs])
        a, b = [r for r in pts[:3] if r["pt"] > 0], [r for r in pts[::-1][:3] if r["pt"] < 0]
        if a or b:
            out.append(f"Endekse puan olarak en çok {q(a)} ekledi; en çok {q(b)} götürdü." if a and b else f"Endekse puan olarak en çok {q(a)} ekledi." if a else f"Endekse puan olarak en çok {q(b)} götürdü.")
    w = {x["sym"]: x for x in wd}
    say = []
    for s, n, dec in (("FX:USDTRY", "dolar/TL", 2), ("CMD:GRAMALTIN", "gram altın", 0), ("CMD:BRENT", "Brent", 1), ("W:SPX", "S&P 500", 0)):
        if s in w and w[s]["ret"] is not None:
            say.append(f"{n} {tr.fmt(w[s]['px'], dec)} ({p(w[s]['ret'])})")
    t = w.get("RT:TR10Y")
    if t and t["ret"] is not None:
        say.append(f"10 yıllık TL faizi {tr.pct(t['px'], 2)} ({tr.fmt(t['ret'], 0, True)} baz puan)")
    if say:
        t = ", ".join(say)
        out.append(t[0].upper() + t[1:] + ".")
    if groups:
        out.append("KAP'ta en çok şirketin bildirim yaptığı konular: " + ", ".join(f"{tr.lower(g) if g != 'Kredi notu' else 'kredi notu'} ({n})" for g, _, n in groups[:5]) + ".")
    if movers:
        out.append(f"Kendi olağan oynaklığına göre en sert hareket edenler: {names(movers)}.")
    return out

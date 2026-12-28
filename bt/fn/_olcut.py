"""Tarama ölçütünü cümleye çevirir, sonuçtaki hissenin neden orada olduğunu ve nesine dikkat edileceğini yazar. EQS ve EQBT kullanır."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import tr
from ..model import evren, market, metrics, screen
from . import ui as U

# Alan ve yön → ölçütün kısa adı
AD = {("fk", "<"): "Düşük çarpan", ("pddd", "<"): "Düşük çarpan", ("fd_favok", "<"): "Düşük çarpan", ("fd_satis", "<"): "Düşük çarpan", ("fs", "<"): "Düşük çarpan", ("pfcf", "<"): "Düşük çarpan", ("ey", ">"): "Düşük çarpan", ("fcfy", ">"): "Nakit üreten",
      ("fk", ">"): "Yüksek çarpan", ("pddd", ">"): "Yüksek çarpan", ("roe", ">"): "Kârlı", ("roa", ">"): "Kârlı", ("roic", ">"): "Kârlı", ("nm", ">"): "Marjı yüksek", ("gm", ">"): "Marjı yüksek", ("ebitm", ">"): "Marjı yüksek", ("ebitdam", ">"): "Marjı yüksek",
      ("dy", ">"): "Temettülü", ("payout", "<"): "Dağıtımı ölçülü", ("nde", "<"): "Borcu az", ("de", "<"): "Borcu az", ("lev", "<"): "Borcu az", ("cr", ">"): "Kısa vadesi rahat", ("icr", ">"): "Faizini rahat ödeyen",
      ("mcap", ">"): "Büyük", ("mcap", "<"): "Küçük", ("val20", ">"): "Kolay alınıp satılan", ("val", ">"): "Kolay alınıp satılan", ("g_rev", ">"): "Büyüyen", ("g_net", ">"): "Kârı büyüyen", ("g_ebitda", ">"): "Faaliyet kârı büyüyen",
      ("cfon", ">"): "Kârı nakde dönen", ("f", ">"): "Sağlam", ("z", ">"): "Sağlam", ("s_saglam", ">"): "Sağlam", ("s_kalite", ">"): "Kaliteli", ("score", ">"): "Puanı yüksek", ("rs3", ">"): "Endeksten güçlü",
      ("hi52", ">"): "Zirvesine yakın", ("lo52", "<"): "Dibine yakın", ("rsi", "<"): "Aşırı satılmış", ("rsi", ">"): "Aşırı alınmış", ("vol250", "<"): "Sakin", ("vol60", "<"): "Sakin", ("beta", "<"): "Sakin", ("vol250", ">"): "Oynak",
      ("rvol", ">"): "Hacmi patlamış", ("yab_m", ">"): "Yabancı alıyor", ("yab_w", ">"): "Yabancı alıyor", ("tp_up", ">"): "Hedefine uzak"}
GETIRI = ("pct", "w1", "m1", "m3", "m6", "ytd", "y1", "y3", "y5")
SMA = {"sma20": 20, "sma50": 50, "sma100": 100, "sma200": 200}
EVREN = ("mcap", "val", "val20", "px")                       # hisseyi havuza sokan ölçüt; "neden burada" bunlarla anlatılmaz


def coz(c) -> Optional[str]:
    """Komutta yazılan evreni ve ölçütü ayırır: EQS ALMANYA fk<10, EQS NASDAQ100 fk<20, EQBT BIST 30 fk<8. Dönen: ölçüt; hiç yazılmamışsa None."""
    q, e = c.p.get("q"), evren.ayir(dil.oku(" ".join(x for x in (c._s0, *c.args) if x)))
    if e.m or any(x in e.q for x in "<>="):                      # borsa denetimi yalnız evrenin adını görsün: “de < 80” Almanya değil
        c.args = ["TR"] if e.m == "TR" else e.ad.split()
        q = q if q is not None else e.q or None
    if q is not None:
        q = c.p["q"] = dil.oku(q)
        c.sakla["q"] = q
    return q


def _n(v: float) -> str:
    return tr.fmt(v, next((d for d in (0, 1, 2) if abs(v - round(v, d)) < 1e-9), 2))


def _buyuk(v: float) -> str:
    """50 mn, 1,5 mr: eşik kullanıcının yazdığı gibi, boş basamaksız"""
    a, u = next(((x, u) for x, u in ((1e12, "tn"), (1e9, "mr"), (1e6, "mn"), (1e3, "bin")) if abs(v) >= x), (1, ""))
    return f"{_n(v / a)} {u}".strip()


def yaz(k: str, v: float, ccy: str = "TL") -> str:
    """Eşik ya da değer, alanın birimiyle: %15, 8, 2 mr €"""
    u = market.field(k)[2]
    if u == "%":
        return tr.pct(v, next((d for d in (0, 1, 2) if abs(v - round(v, d)) < 1e-9), 2))
    return f"{_buyuk(v)} {ccy}" if u == "big" else f"{_n(v)} {ccy}" if u == "tl" else f"{_n(v)} puan" if u == "pp" else f"{_n(v)} gün" if u == "gün" else _n(v)


def nin(s: str) -> str:
    """8 → 8'in, 20 → 20'nin, %15 → %15'in"""
    return tr.suf(s).replace("'s", "'n") + "n"


def _sayi(t: Any) -> Optional[float]:
    if t[0] == "num":
        return t[1]
    if t[0] in "+-*/" and t[1][0] == "num" and t[2][0] == "num" and t[1][1] == 0:
        return -t[2][1] if t[0] == "-" else None
    return None


def _kat(t: Any) -> Optional[Tuple[str, float]]:
    """0,7*sek(fk) → ("fk", 0,7)"""
    if t[0] == "sek":
        return t[1], 1.0
    if t[0] in "*/" and t[1][0] == "sek" and _sayi(t[2]):
        return t[1][1], _sayi(t[2]) if t[0] == "*" else 1 / _sayi(t[2])                              # type: ignore[operator,return-value]
    return (t[2][1], _sayi(t[1])) if t[0] == "*" and t[2][0] == "sek" and _sayi(t[1]) else None      # type: ignore[return-value]


def _tek(op: str, a: Any, b: Any, ccy: str, abroad: bool) -> Optional[Tuple[str, str]]:
    """Tek karşılaştırma: (kısa ad, cümle); kalıba uymuyorsa None"""
    if a[0] not in ("f", "sira") and b[0] in ("f", "sira"):
        a, b, op = b, a, {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
    if a[0] not in ("f", "sira"):
        return None
    k, up, v = a[1], op[0] == ">", _sayi(b)
    n = {"rsi": "RSI", "pct": "Bugün"}.get(k) or market.field(k, abroad)[0]
    if a[0] == "sira":
        if v is None or op[0] not in "<>":
            return None
        return AD.get((k, op[0]), ""), f"{n} en yüksek %{_n(100 - v)} içinde" if up else f"{n} en düşük %{_n(v)} içinde"
    s = _kat(b)
    if s and s[0] == k and op[0] in "<>":
        d = abs(1 - s[1]) * 100
        if d < 0.5:
            return AD.get((k, op[0]), ""), f"{n} sektör medyanının üstünde" if up else f"{n} sektör medyanının altında"
        if up == (s[1] > 1):
            return AD.get((k, op[0]), ""), f"{n} sektör medyanından en az {tr.pct(d, 0)} yüksek" if up else f"{n} sektör medyanından en az {tr.pct(d, 0)} düşük"
        return None
    if v is None:
        return None
    if op in ("=", "!="):
        return ("", f"{n}: {yaz(k, v, ccy)}") if op == "=" else None
    w = yaz(k, abs(v), ccy)
    if k in ("fk", "ey", "pfcf") and up and v == 0:
        return ("Kâr ediyor", "Son bir yılı kârda") if k != "pfcf" else ("Nakit üretiyor", "Son bir yılda serbest nakit akışı artıda")
    if k == "nd" and not up and v == 0:
        return "Borcundan çok nakdi var", "Net borcu sıfırın altında"
    if k == "cfon" and up and v > 0:
        return "Kârı nakde dönen", f"Net kârının en az {_n(v)} katı kadar nakit üretiyor"
    if k in ("yab_w", "yab_m") and up and v > 0:
        return "Yabancı alıyor", f"Yabancı payı bir haftada en az {_n(v)} puan artmış" if k == "yab_w" else f"Yabancı payı bir ayda en az {_n(v)} puan artmış"
    if k in GETIRI:
        if up:
            return ("Yükselen", f"{n}: en az {w} yükselmiş") if v > 0 else ("Çakılmamış", f"{n}: en çok {w} düşmüş") if v < 0 else ("Yükselen", f"{n}: yükselmiş")
        return ("Çok düşmüş", f"{n}: en az {w} düşmüş") if v < 0 else ("", f"{n}: en çok {w} yükselmiş") if v > 0 else ("Düşen", f"{n}: düşmüş")
    if k == "rs3":
        return ("Endeksten güçlü", f"3 ayda endeksinden en az {w} iyi" if v else "3 ayda endeksinden iyi") if up and v >= 0 else ("Endeksten zayıf", f"3 ayda endeksinden en az {w} kötü" if v else "3 ayda endeksinden kötü") if not up and v <= 0 else None
    if k in SMA:
        g = SMA[k]
        if v == 0:
            return ("Yükselen eğilimde", f"{g} günlük ortalamasının üstünde") if up else ("Düşen eğilimde", f"{g} günlük ortalamasının altında")
        return ("", f"{g} günlük ortalamasının en az {w} üstünde") if up and v > 0 else ("", f"{g} günlük ortalamasının en az {w} altında") if not up and v < 0 else None
    if k == "hi52" and v < 0:
        return ("Zirvesine yakın", f"52 hafta zirvesine en çok {w} uzak") if up else ("Zirvesinden düşmüş", f"52 hafta zirvesinin en az {w} altında")
    if k == "lo52" and v > 0:
        return ("Dibinden dönmüş", f"52 hafta dibinin en az {w} üstünde") if up else ("Dibine yakın", f"52 hafta dibine en çok {w} uzak")
    if market.field(k)[2] in ("big", "tl"):
        w = yaz(k, v, ccy)
        return AD.get((k, op[0]), ""), f"{n} en az {w}" if up else f"{n} en çok {w}"
    w = ("−" if v < 0 else "") + w
    if market.field(k)[2] in ("pp", "gün") or op in (">=", "<="):
        return AD.get((k, op[0]), ""), f"{n} en az {w}" if up else f"{n} en çok {w}"
    return AD.get((k, op[0]), ""), f"{n} {nin(w)} üstünde" if up else f"{n} {nin(w)} altında"


def cumle(q: str, ccy: str = "TL", abroad: bool = False) -> Tuple[str, str]:
    """Ölçüt → (kısa ad, cümle). Kalıba uymayan ölçüt formülüyle yazılır."""
    t = screen.parse(q)[0]
    if t is None:
        return "", dil.olcut(q)
    if t[0] == "cmp":
        r = _tek(t[1], t[2], t[3], ccy, abroad)
    elif t[0] == "&" and t[1][0] == t[2][0] == "cmp":                                               # 5 < fk < 10
        a, b = t[1], t[2]
        r = (AD.get((b[2][1], b[1][0]), ""), f"{market.field(b[2][1], abroad)[0]}: {yaz(b[2][1], a[2][1], ccy)} ile {yaz(b[2][1], b[3][1], ccy)} arasında") if a[2][0] == "num" and a[3] == b[2] and b[2][0] == "f" and b[3][0] == "num" else None
    elif t[0] == "in" and t[2] in ("=", "!="):
        f, v = t[1], t[3]
        r = {"sektor": ("", f"Sektör: {v}" if t[2] == "=" else f"Sektör şu değil: {v}"), "kol": ("", f"Sanayi kolu: {v}" if t[2] == "=" else f"Sanayi kolu şu değil: {v}"),
             "endeks": ("", f"Endeks: {v}" if t[2] == "=" else f"Şu endekste değil: {v}"), "ulke": ("", f"Ülke: {v}" if t[2] == "=" else f"Ülke şu değil: {v}")}.get(f)
    else:
        r = None
    return r or ("", dil.olcut(q))


# --- neden burada --------------------------------------------------------------------------------------------------
def neden(W: screen.Universe, code: str, used: Sequence[str], abroad: bool = False) -> Optional[dict]:
    """Hisseyi listeye sokan ölçütlerden, evrende en uçta durduğu. İpucunda hepsi yazar."""
    xs = []
    for k in used:
        v = W.rows[code].get(k) if k not in screen.TEXT and k not in EVREN else None
        if v is None:
            continue
        p, n, y = W.sira(k, code) or 0, market.field(k, abroad)[0], _yon(k)
        s = W.sek(k, code) if market.field(k)[2] == "x" and k in metrics.CAT else None
        w = yaz(k, float(f"{v:.3g}"), "").strip() if market.field(k)[2] != "%" else tr.pct(v, 0 if abs(v) >= 10 else 1, market.fmt_of(k) == "pct")
        if s is not None and v < s and y < 0:
            t = f"{n} {w}, sektör medyanı {_n(round(s, 1))}"
        else:
            q = min(99, max(1, p if p >= 50 else 100 - p))
            t = f"{n} {w}: hisselerin %{tr.suf(_n(round(q)), 'nden')} yüksek" if p >= 50 else f"{n} {w}: hisselerin %{tr.suf(_n(round(q)), 'nden')} düşük"
        xs.append((p if y > 0 else 100 - p, t))
    if not xs:
        return None
    xs.sort(key=lambda z: -z[0])
    return U.cell(xs[0][1], "\n".join(t for _, t in xs) if len(xs) > 1 else "")


def sebep(q: str) -> List[str]:
    """Hisseyi iyi diye seçen ölçütlerin alanları. Yalnız kötüyü eleyenler (F/K sıfırın üstünde, en çok %50 düşmüş) neden sayılmaz."""
    out: List[str] = []
    for p in screen.parts(q):
        t, used = screen.parse(p)
        if t and t[0] == "cmp" and t[2][0] == "f" and _sayi(t[3]) is not None and (_sayi(t[3]) == 0 and t[1][0] == ">" or t[2][1] in GETIRI and _sayi(t[3]) < 0 and t[1][0] == ">"):          # type: ignore[operator]
            continue
        out += [k for k in used if k not in out]
    return out


def _yon(k: str) -> int:
    return metrics.CAT[k][3] or 1 if k in metrics.CAT else -1 if k in ("vol60", "vol250", "beta", "atr", "rsi", "lo52", "corr") else 1


# --- dikkat --------------------------------------------------------------------------------------------------------
KATLANMA, COKUS = 200, -70                                   # net kâr büyümesi %200: üç katı


def dikkat(x: Dict[str, Any], abroad: bool = False, son: Optional[int] = None, az: float = 5e6) -> List[Tuple[str, str]]:
    """Hissenin listede aldatıcı görünebileceği yanlar: [(kısa söz, açıklama)], önemlisi önce.
    son: evrendeki şirketlerin çoğunun açıkladığı dönem; az: günlük işlem tutarı bunun altındaysa alıp satmak zordur."""
    out, g = [], x.get
    if g("y1") is not None and g("y1") < COKUS:
        out.append(("Bir yılda çakıldı", f"Fiyatı bir yılda {tr.pct(-g('y1'), 0)} düştü. Ucuz görünmesi kârın sürmeyeceğinin beklendiğini de gösterebilir."))
    if (g("g_net") or 0) > KATLANMA and g("g_ebitda") is not None and g("g_ebitda") <= 0:
        out.append(("Kâr tek seferlik olabilir", f"Net kârı bir yılda {_n(round(1 + g('g_net') / 100, 1))} katına çıktı ama faaliyet kârı artmadı. F/K bu kârla düşük görünür."))
    elif (g("nm") or 0) > 0 and g("ebitdam") is not None and g("ebitdam") < 0:
        out.append(("Kâr asıl işten değil", "Asıl işinden zarar ediyor, net kârı başka kalemlerden geliyor. Bu kalemler her yıl yinelenmeyebilir."))
    elif (g("nm") or 0) > 5 and g("gm") is not None and g("nm") > g("gm"):
        out.append(("Kâr tek seferlik olabilir", f"Net marjı ({tr.pct(g('nm'), 0)}) brüt marjından ({tr.pct(g('gm'), 0)}) yüksek: kârın bir bölümü satıştan değil başka kalemlerden geliyor. F/K bu kârla düşük görünür."))
    p = g("period")
    if son and p and p < son:
        out.append(("Tablosu eski", f"Son tablosu {tr.month(p)} dönemi; çoğu şirket {tr.month(son)} dönemini açıkladı."))
    if g("val20") is not None and g("val20") < az:
        out.append(("Az işlem görüyor", "Son 20 günde neredeyse hiç işlem görmedi; alıp satmak çok zor olabilir." if g("val20") < az / 50 else f"Günde ortalama {tr.big(g('val20'))} işlem görüyor. Küçük bir emir bile fiyatı oynatabilir."))
    return out


def donem(rows: Dict[str, dict]) -> Optional[int]:
    """Şirketlerin çoğunun açıkladığı son dönem"""
    n: Dict[int, int] = {}
    for x in rows.values():
        if x.get("period"):
            n[x["period"]] = n.get(x["period"], 0) + 1
    return max(n, key=lambda k: n[k]) if n else None

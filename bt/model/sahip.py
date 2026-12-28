"""Kim alıyor, kim satıyor: bir hissede alım satımı bilinenlerin tek cümlelik özeti (ozet) ve KAP'taki işlem bildirimlerinin TL karşılığı.

BIST'te yönetici ve ortak işlemleri, geri alım, yabancı payı ve açığa satış; ABD'de yöneticiler, ünlü yatırımcılar ve teslim edilemeyen hisseler; Almanya ve İsveç'te yöneticiler; Fransa, İsveç ve Norveç'te düşeceğine oynayan fonlar; yurt dışında şirketin pay sayısı.
Yeni bir kaynak kendi fonksiyonunu PARCA'ya ekler: fonksiyon hisseyi alır, söyleyecek bir şeyi yoksa None döner. Hiçbiri ağa çıkmaz ve iş başlatmaz: yalnız elde olandan konuşur.
Cümledeki tutar, açtığı ekrandaki kutunun kendisidir.
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .. import dil
from ..core import cal, tr
from ..core.db import mdb
from ..core.errors import Slow
from . import aciga as acik, avrupa, ca, edgar, hisse, iceriden as form4, inst, kapx, market, quotes, unluler, wfin

GUN = 90                       # içeriden işlem ve geri alımda bakılan süre
AZ = 0.1                       # günlük olağan hacmin bu katından küçük net tutar yön sayılmaz


def _once(n: int) -> int:
    return tr.ymd(cal.date() - dt.timedelta(days=n))


# --- işlem bildirimlerinin tutarı ----------------------------------------------------------------------------------------------------
_day: Dict[str, tuple] = {}


def raw(code: str, since: int = 99999999) -> Dict[int, tuple]:
    """Gün → (ham kapanış, ağırlıklı ortalama, işlem adedi): son iki yıl, since daha eskiyse o günden beri."""
    i, z, a = inst.iid("EQ:" + code), mdb.val("SELECT MAX(d) FROM files WHERE src='thb'", default=0), min(since, _once(740))
    x = _day.get(code)
    if x is None or x[0] != z or x[1] > a:
        v = {d: (p, w, n) for d, p, w, n in mdb.tuples("SELECT b.d,b.c,x.vwap,b.v FROM bars b LEFT JOIN bist x ON x.inst=b.inst AND x.d=b.d WHERE b.inst=? AND b.d>=?", i, a)} if i else {}
        if len(_day) > 800:
            _day.clear()
        x = _day[code] = (z, a, v)
    return x[2]


def price_of(code: str, r: dict) -> Tuple[Optional[float], str]:
    """İşlemin TL fiyatı ve kaynağı. Bildirimdeki fiyat o günkü borsa fiyatının yarısı ile iki katı dışındaysa kullanılmaz; fiyat yazılmamışsa günün ağırlıklı ortalaması alınır."""
    p = r.get("px") or ((r["p0"] + r["p1"]) / 2 if r.get("p0") and r.get("p1") else None)
    x = raw(code, r["d"]).get(r["d"])
    ref = (x[1] or x[0]) if x else None
    fits = lambda v: v and (not ref or 0.5 <= v / ref <= 2)
    if fits(p):
        return p, "Bildirimdeki fiyat"
    if fits(r.get("pt")):
        return r["pt"], "Tablodaki fiyat o günkü borsa fiyatıyla bağdaşmıyor, açıklama metnindeki fiyat alındı" if p else "Bildirimin açıklama metnindeki fiyat"
    if ref:
        return ref, "Bildirimdeki fiyat o günkü borsa fiyatıyla bağdaşmıyor, günün ortalaması alındı" if p else "Bildirimde fiyat yok, günün ağırlıklı ortalaması"
    return None, "O gün için fiyat yok"


def factor(code: str, days: List[int]) -> Dict[int, float]:
    """İşlem gününden bugüne bölünme katsayısı."""
    ds = sorted(set(days))
    k = ca.cumulative(code, ds, "split")
    return dict(zip(ds, k)) if k else {d: 1.0 for d in ds}


def enrich(code: str, rows: Iterable[dict], px: Optional[float]) -> List[dict]:
    """İşlem satırlarına TL fiyat, tutar, bugünkü fiyata göre getiri ve o günkü hacme oran ekler."""
    rows = list(rows)
    f, gun, out = factor(code, [r["d"] for r in rows]), raw(code, min((r["d"] for r in rows), default=99999999)), []
    for r in rows:
        p, why = price_of(code, r)
        q = (r.get("b") or 0) - (r.get("s") or 0)
        vol = (gun.get(r["d"]) or (None, None, None))[2]
        k = f.get(r["d"], 1.0)
        out.append(dict(r, code=code, q=q, p=p, why=why, tl=q * p if p else None, adj=p * k if p else None, now=(px / (p * k) - 1) * 100 if p and px else None, vs=abs(q) / vol * 100 if vol else None, qa=q / k if k else q))
    return out


def avg(rows: List[dict]) -> Optional[float]:
    """Bugünkü pay sayısına göre ortalama fiyat."""
    v = [(abs(r["qa"]), r["adj"]) for r in rows if r["adj"]]
    n = sum(a for a, _ in v)
    return sum(a * b for a, b in v) / n if n else None


# --- cümleler ---------------------------------------------------------------------------------------------------------------------------
def _satir(yon: int, s: str, cmd: str, ton: str = "") -> dict:
    """yon: 1 alım, −1 satım, 0 yönsüz"""
    return {"s": s, "ton": ton or {1: "good", -1: "bad"}.get(yon, "mid"), "cmd": cmd, "yon": yon}


def _olagan(r: dict) -> float:
    """Son 20 günün ortalama işlem hacmi, TL"""
    return (market.snap()[1].get(r["code"]) or {}).get("val20") or 0


def iceriden(r: dict) -> Optional[dict]:
    """Yönetici ve ortakların son üç aydaki net işlemi (ICR ekranındaki “Yönetici ve ortaklar, net” kutusu)"""
    if r["kind"] != "EQ":
        return None
    code, px = r["code"], quotes.get(r["sym"])["px"]
    ds = [x for x in enrich(code, kapx.deals(code, _once(GUN)), px) if x["role"] in ("yonetici", "ortak") and x["tl"]]
    net, n = sum(x["tl"] for x in ds), len(ds)
    if not ds or abs(net) < AZ * _olagan(r):
        return None
    return _satir(1, f"Yöneticiler ve ortaklar son 3 ayda net {tr.big(net)} TL'lik pay aldı ({n} işlem).", cmd=f"{code} ICR p=90") if net > 0 else _satir(-1, f"Yöneticiler ve ortaklar son 3 ayda net {tr.big(-net)} TL'lik pay sattı ({n} işlem).", cmd=f"{code} ICR p=90")


def geri_alim(r: dict) -> Optional[dict]:
    """Şirketin son üç ayda kendi payından aldığı"""
    if r["kind"] != "EQ":
        return None
    code, a = r["code"], _once(GUN)
    rows = [x for x in enrich(code, [x for x in kapx.buybacks(code)["rows"] if x["d"] >= a], None) if x["tl"]]
    tl = sum(x["tl"] for x in rows)
    return _satir(1, f"Şirket son 3 ayda, {len({x['d'] for x in rows})} ayrı günde, kendi payından {tr.big(tl)} TL'lik geri aldı.", cmd=f"{code} ICR p=90") if tl > AZ * _olagan(r) else None


def yabanci_payi(r: dict) -> Optional[dict]:
    x = market.snap()[1].get(r["code"]) or {} if r["kind"] == "EQ" else {}
    v, m = x.get("yab"), x.get("yab_m")
    if v is None or m is None or abs(m) < 1:
        return None
    return _satir(1, f"Yabancıların payı bir ayda {tr.fmt(m, 1)} puan artıp {tr.pct(v, 1)} oldu.", f"{r['code']} YAB") if m > 0 else _satir(-1, f"Yabancıların payı bir ayda {tr.fmt(-m, 1)} puan azalıp {tr.pct(v, 1)} oldu.", f"{r['code']} YAB")


def aciga(r: dict) -> Optional[dict]:
    """Açığa satışın işlemlerdeki payı, bütün piyasaya göre; iki katından azsa söylenecek bir şey yoktur"""
    v = (market.snap()[1].get(r["code"]) or {}).get("ss20") if r["kind"] == "EQ" else None
    M = [x for x in hisse.short_market()[-20:] if x[1] and x[2]] if v else []
    p = sum(x[1] for x in M) / sum(x[2] for x in M) * 100 if M else 0
    return _satir(-1, f"Açığa satış son 20 günde işlemlerin {tr.pct(v, 1)} kadarı; piyasada {tr.pct(p, 1)}.", f"{r['code']} ACS") if v and p and v >= 2 * p else None


def pay_sayisi(r: dict) -> Optional[dict]:
    """Yurt dışında: şirket kendi payını geri mi alıyor, yeni pay mı çıkarıyor? Kaynak eski pay sayılarını sonraki bölünmelere göre düzeltir."""
    f = wfin.load(r["id"]) if r["kind"] in inst.FOREIGN else None
    a, b = (f.last("n"), f.last("n", 1)) if f else (None, None)
    g = (a / b - 1) * 100 if a and b else 0
    if not -40 < g < 60 or -0.5 < g < 2:                        # küçük oynama çalışanlara verilen paydır; çok büyüğü birleşme ya da kaynağın düzeltmediği bölünme
        return None
    return _satir(1, f"Şirket kendi payını geri alıyor: pay sayısı bir yılda {tr.pct(-g, 1)} azaldı.", cmd=f"{r['sym']} FA t=bilanco") if g < 0 else _satir(-1, f"Şirket yeni pay çıkarıyor: pay sayısı bir yılda {tr.pct(g, 1)} arttı, her payın şirketteki yeri küçüldü.", cmd=f"{r['sym']} FA t=bilanco")


def _komut(r: dict, ekran: str) -> str:
    return f"{r['sym']} {ekran}"


def yonetici(r: dict) -> Optional[dict]:
    """Almanya'da, İsveç'te ya da ABD'de bildirim veren yöneticiler: son üç ay (ICR açılmışsa); ABD'de yoksa kurumun son üç aylık toplu dosyası"""
    if r["kind"] in inst.FOREIGN and avrupa.ulkesi(r):
        try:
            k = avrupa.yonetici(r, None)
        except Slow:
            return None
        s = form4.say(k.V, _once(GUN)) if k else None
        if not k or not s or not (s.alan or s.satan):
            return None
        c, ton = form4.cumle(k.V, GUN, None, k.birim)
        return _satir(1 if ton == "good" else 0, c[0], _komut(r, "ICR"), ton)
    n = edgar.cik(r["sym"]) if r["kind"] in inst.FOREIGN else 0
    if not n:
        return None
    D = form4.elde(r["sym"])
    if D and D.okunan >= min(D.n, 20):
        V = form4.degerle(r["sym"], D.x)
        s = form4.say(V, _once(GUN))
        if s.alan or s.satan:
            c, ton = form4.cumle(V, GUN)
            return _satir(1 if ton == "good" else 0, c[0], _komut(r, "ICR"), ton)
    x = form4.ceyrekte(n)
    if not x or not (x[0].alan or x[0].satan):
        return None
    s, q = x[0], form4.ceyrek(x[1])
    d = form4.dolar
    if s.alan and not s.satan:
        return _satir(1 if s.alan > 1 else 0, f"{q} döneminde {s.alan} yönetici borsadan kendi parasıyla {d(s.al)} değerinde hisse aldı; satan yok.", _komut(r, "ICR"))
    if s.alan:
        return _satir(1 if s.al > s.sat else 0, f"{q} döneminde {s.alan} yönetici {d(s.al)} değerinde hisse aldı, {s.satan} yönetici {d(s.sat)} değerinde sattı.", _komut(r, "ICR"))
    return _satir(0, f"{q} döneminde hisse alan yönetici yok; {s.satan} yönetici {d(s.sat)} değerinde sattı.", _komut(r, "ICR"))


def unlu(r: dict) -> Optional[dict]:
    """Ünlü yatırımcıların son bildirdiği portföylerde bu hisse; portföylerin en az üçte ikisi okunmuşsa. Yön: alan en az iki ve satanın iki katından çoksa alım, tersi satım."""
    kod = acik.abd_kodu(r) if r["kind"] in inst.FOREIGN else ""
    ps = unluler.hepsi() if kod else []
    T = unluler.tutanlar(kod) if 3 * len(ps) >= 2 * len(unluler.liste()) else []
    if not any(x.q and not x.ops for _, x in T):
        return None
    c, ton = unluler.cumle(kod, T, len(ps), max(p.d for p in ps))
    return _satir({"good": 1, "bad": -1}.get(ton, 0), " ".join(c), _komut(r, "ORT"))


def dususe(r: dict) -> Optional[dict]:
    """Avrupa'da adıyla açıklanan düşüş bahisleri; ABD'de açılmışsa FINRA'nın sayımı, yoksa yalnız uyarı koşuluna varan teslim edilemeyen hisse"""
    if r["kind"] not in inst.FOREIGN:
        return None
    kod = acik.abd_kodu(r)
    try:
        if acik.ulkesi(r):
            D = acik.avrupa(r, None)
            c, ton = acik.cumle(D, dil.Ham(r["name"])) if D and D.k else ([], "")
        elif kod and acik.acik() and acik.acik_pozisyon(kod, None)[0]:
            c, ton = acik.acik_cumle(acik.acik_pozisyon(kod, None)[0], kod)                      # type: ignore[arg-type]
        elif kod:
            t, ton = acik.teslim_cumle(acik.teslim_of(kod, None), kod)
            c = [t] if ton == "bad" else []
        else:
            return None
    except Slow:                                                # dosya daha inmemiş
        return None
    return _satir(-1 if ton == "bad" else 0, c[0], _komut(r, "ACS")) if c else None


PARCA: Tuple[Callable[[dict], Optional[dict]], ...] = (iceriden, geri_alim, yonetici, unlu, dususe, pay_sayisi, yabanci_payi, aciga)


def ozet(r: dict) -> List[dict]:
    """[{s, ton, cmd, yon}]: bilinen her alıcı ve satıcı için bir cümle, önemlisi önce. Söylenecek bir şey yoksa boş liste."""
    return [x for x in (f(r) for f in PARCA) if x] + _fonlar(r)


def _fonlar(r: dict) -> List[dict]:
    """Hisseyi tutan yatırım fonları: model/tutan.py kendi cümlelerini yazar"""
    try:
        from . import tutan
    except ImportError:
        return []
    return [dict({"yon": {"good": 1, "bad": -1}.get(x["ton"], 0)}, **x) for x in tutan.ozet(r)]

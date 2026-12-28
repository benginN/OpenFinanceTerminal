"""Portföy riski ekranları: NEOLUR faiz, kur, petrol, borsa oynarsa ne olur; OPT ağırlık önerisi, MC Monte Carlo, STRS stres testi. Hesaplar bt/model/risk.py ve etken.py içindedir."""
from __future__ import annotations

import itertools
import math
import re
import time
from bisect import bisect_right
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cal, settings, tr
from ..core.errors import NoData, UserError
from ..model import borsa, etken, ev, inst, kiyas, ornekpf, pf, risk, stats, surum
from .. import dil
from . import REG, fn
from . import ui as U
from ._ortak import ago, rf, tepki
from ._pazar import SIM
from .kisisel import HOLD, _cut, apart, coded, skipped, strict, portfoy

KINDS = HOLD + ("IDX", "W")                                        # endeks alınıp satılamaz ama riski ölçülür
LOT = 100000.0                                                     # portföy yerine sembol ya da liste verilince varsayılan tutar, TL
_memo: Dict[tuple, tuple] = {}


def _once(key: tuple, f: Callable):
    """Ağır hesabın sonucu: aynı girdilerle on dakika içinde bir daha hesaplanmaz. Yeni bülten ya da geçmişte bir onarım sonucu eskitir;
    süre, geçmişi o sırada inmekte olan bir varlıkla yapılmış hesabın kalıcı olmaması içindir."""
    key = (surum.rev(), cal.today(), *key)
    x = _memo.get(key)
    if x is None or time.time() - x[0] > 600:
        x = (time.time(), f())
        if len(_memo) > 60:
            for k in sorted(_memo, key=lambda k: _memo[k][0])[:30]:
                _memo.pop(k, None)
        _memo[key] = x
    return x[1]


class Basket:
    def __init__(self, name: str, items: List[risk.Item], base: float, env, own: bool, ornek: bool = False):
        self.name, self.items, self.base, self.env, self.own, self.ornek = name, items, base, env, own, ornek      # own: tutarları olan portföy (gerçek ya da örnek); tutarlar TL
        self.win = risk.lag([x.sym for x in items])                                              # ölçüm penceresi
        self.ulke = _agir(items)
        b = borsa.need(self.ulke)
        cs = {x.ccy for x in items}
        self.ccy = b.ccy if own or len(cs) > 1 or not env.rate(min(cs), env.today) else min(cs)      # sembol ve liste kendi parasıyla, portföy ülkesininkiyle
        self.idx = b.idx or risk.SPX
        self.ix = "XU100" if self.ulke == "TR" else kiyas.short(self.idx)

    def w(self) -> Dict[str, float]:
        return {x.sym: x.e / self.base for x in self.items}

    def key(self) -> tuple:
        return tuple(sorted((x.sym, round(x.e / self.base, 4)) for x in self.items))


def _agir(items: Sequence[risk.Item]) -> str:
    """Ağırlığın en çok olduğu borsanın ülkesi; dönemler, kıyas ve para ona göredir. Hisse yoksa kullanıcının ülkesi."""
    n: Dict[str, float] = {}
    for x in items:
        r = inst.get(x.sym) or {}
        b = borsa.get("TR") if x.kind in ("EQ", "ETF", "IDX", "FUT", "OPT", "FON", "BOND") else borsa.of_index(r) if x.kind == "W" else borsa.of(r) if x.kind in inst.FOREIGN and r.get("grp") not in inst.FUNDS else None
        if b:
            n[b.id] = n.get(b.id, 0.0) + abs(x.e)
    e = ev.ev().id
    return max(n, key=lambda k: (n[k], k == e)) if n else e


def _para(ccy: str) -> str:
    return SIM.get(ccy, ccy)


def _asset(s: str) -> dict:
    k = s.split(":")[0]
    r = inst.get(s) or {}
    if k in ("IDX", "W"):
        return {"code": r["code"], "name": r["name"] or r["code"], "kind": k, "ccy": r["ccy"] or "TRY", "sector": None}
    if k == "FX" and r.get("ccy") != "TRY":
        raise UserError(f"{s[3:]} çapraz kurdur; burada her şey TL ile ölçülür", hint="USDTRY ya da EURTRY yaz.")
    if k in ("OPT", "BOND"):
        raise UserError(f"{s[4:] if k == 'OPT' else s[5:]}: {'opsiyonun' if k == 'OPT' else 'tahvilin'} riski vadeye yaklaştıkça değişir, geçmiş fiyatından ölçülemez", hint="Opsiyonun dayanağını ya da tahvil yerine bir borçlanma fonunu dene.")
    return pf.asset(s)


def _typed(c) -> None:
    """Komut satırına yazılan liste kutuya geçer: "MC THYAO GARAN altın"."""
    xs = [r for r in itertools.takewhile(bool, (inst.find(x) for x in re.split(r"[,;\s]+", " ".join(c.args)) if x)) if r["kind"] in KINDS]
    if xs and "syms" not in c.p:
        c.p["syms"] = ", ".join(([pf.label(c.sym)] if c.r else []) + [pf.label(r["sym"]) for r in xs])
        c.args = re.split(r"[,;\s]+", " ".join(c.args))[len(xs):]
        c.r, c.rest = None, None
        c.sym = c.code = ""


def basket(c, one: bool = True) -> Basket:
    """Neyin riski: sembol yazılmışsa o, liste yazılmışsa eşit ağırlıklı liste, yoksa portföy."""
    _typed(c)
    if one and c.r:
        xs = [c.sym]
    else:
        pid, ps = portfoy(c)                                         # kendi işlemi yoksa hazır örnek
        xs = c.syms("syms", "Portföy yerine liste" if ps else "Liste", "", KINDS if one else HOLD, 25, False, hint="THYAO, GARAN, altın", w=210)
    if xs:
        for i, s in enumerate(xs):
            u = risk.under(s)[0] if s.startswith("FUT:") else None
            if u:
                c.warn(f"{s[4:]} vade sonunda biter; yerine dayanağı {u.split(':')[1]} kullanıldı.")
                xs[i] = u
        xs = list(dict.fromkeys(xs))
        env, out = pf.Env(), []
        for s in xs:
            a = _asset(s)
            out.append(risk.Item(s, a["code"], a["name"], a["kind"], a["ccy"], a["sector"], 0.0, LOT / len(xs), LOT / len(xs)))
        if pf.warm(xs):
            c.warn("Fiyat geçmişi indiriliyor, bitince ekran kendiliğinden tazelenir.")
        old = [(x.code, d) for x in out for d in [env.quote(x.sym)["d"]] if not d or (tr.to_date(cal.today()) - tr.to_date(d)).days > 30]
        if len(old) == len(out):
            raise NoData(f"{old[0][0]}: {'son fiyatı ' + tr.day(old[0][1]) if old[0][1] else 'fiyatı yok'}", "Artık işlem görmüyor olabilir; bugünden ileriye risk hesaplanamaz.")
        if old:
            c.warn(", ".join(f"{k}: son fiyat {tr.day(d) if d else 'yok'}" for k, d in old[:5]) + ". Sonrasında fiyatı değişmemiş sayıldı.")
        c.sub = "" if one and c.r else f"{len(xs)} varlık, eşit ağırlık"
        return Basket(out[0].code if len(out) == 1 else "Liste", out, LOT, env, False)
    if not ps or not any(p["n"] for p in ps if pid in (0, p["id"])):
        raise NoData("Portföyün boş", "Yukarıdaki kutuya bir liste yaz (THYAO, GARAN, altın) ya da `ISL` ekranından işlem ekle.")
    if pid < 0:
        c.warn("Bu bir örnek portföy; kendi işlemlerini `ISL` ekranından ekleyince seninki hesaplanır.")
        pf.warm(ornekpf.semboller(pid))
    b, t, env = pf.view(pid)
    skipped(c, b.bad)
    items, base = risk.exposure(b, t, env) if t["d"] else ([], 0.0)
    if base <= 0:
        raise NoData("Açık pozisyon yok", "Yukarıdaki kutuya bir liste yazarak da deneyebilirsin.")
    risk.geared(items, base)
    c.sub = next((p["name"] for p in ps if p["id"] == pid), "hepsi") if len(ps) > 1 else ps[0]["name"]
    c.src("Kapanış ve kotasyonlar", t["end"], "", "")
    return Basket("Örnek portföy" if pid < 0 else "Portföy", items, base, env, True, pid < 0)


def _filled(H: risk.Hist, items: Sequence[risk.Item]) -> str:
    """Geçmişi eksik varlıkların neyle doldurulduğu."""
    nm = {x.sym: x.code for x in items}
    xs = [f"{nm[s]} ({n} gün{', ' + p if p else ', hareketsiz sayıldı'})" for s, (n, p) in H.fill.items() if s in nm and n > 5]
    return f"Kendi fiyatı olmayan günler vekille dolduruldu: {', '.join(xs[:8])}" + (f" ve {len(xs) - 8} varlık daha" if len(xs) > 8 else "") + "." if xs else ""


def _tl(v: float) -> str:
    return f"{tr.fmt(v, 0, True)} TL"


def _days(a: int, b: int) -> str:
    """15–21 Tem 2016 · 17 Şub – 23 Mar 2020"""
    if a // 100 == b // 100:
        return f"{a % 100}–{tr.day(b)}"
    return f"{tr.day(a, a // 10000 != b // 10000)} – {tr.day(b)}"


# --- NEOLUR --------------------------------------------------------------------------------------------------------------
def _olcek(e: etken.Etken, sd: float) -> Tuple[float, float]:
    """Kaydırıcının ucu ve adımı: etkenin bir yılda görülebilecek en sert hareketi kadar."""
    y = sd * math.sqrt(52)
    if e.puan:
        r = next((x for x in (2, 3, 4, 5, 10, 15) if x >= 3.2 * y), 20)
        return r, 0.25 if r <= 5 else 0.5 if r <= 10 else 1
    p = next((x for x in (10, 15, 20, 30, 40, 50, 60, 80, 100, 150) if x >= etken.ustel(2.5 * y)), 200)
    return p, 1 if p > 20 else 0.5


def _hazir(T: etken.Taban, now: Dict[str, float], olc: Dict[str, Tuple[float, float]]) -> List[dict]:
    """Hazır senaryolar; ilki ekran açılırken uygulanır."""
    es, out = {e.k: e for e in T.es}, []
    if "faiz" in es:
        b = 5.0 if olc["faiz"][0] >= 10 else 1.0                       # Türkiye'de yarım yılda 5 puan, ABD'de 1 puan olağandışı ama görülmüş
        n = tr.fmt(b, 0)
        out.append({"ad": f"Faiz {n} puan artarsa", "s": {"faiz": b}})
    if "petrol" in es:
        k = next(x for x in (120, 150, 200, 250, 300, 400, 1000) if x > now["petrol"] * 1.15)
        out.append({"ad": f"Petrol {k} $ olursa", "s": {"petrol": round((k / now["petrol"] - 1) * 100, 2)}})
    if "kur" in es:
        b = 20.0 if olc["kur"][0] >= 40 else 10.0
        out.append({"ad": f"Dolar {tr.pct(b, 0)} değer kazanırsa", "s": {"kur": b if es["kur"].sym in ("FX:DXY",) or es["kur"].sym.startswith("FX:USD") else round((1 / (1 + b / 100) - 1) * 100, 2)}})
    out.append({"ad": f"Borsa {tr.pct(20, 0)} düşerse", "s": {"borsa": -20.0}})
    if "abd" in es:
        out.append({"ad": "ABD faizi 1 puan artarsa", "s": {"abd": 1.0}})
    elif "faiz" in es:
        out.append({"ad": "Faiz 1 puan düşerse", "s": {"faiz": -1.0}})
    return out


def _ulke(c) -> str:
    """Ekranın ülkesi: sembolünki, yoksa kullanıcınınki; ölçümü olmayan ülkede ABD."""
    var = etken.ulkeler()
    if not var:
        raise NoData("Endekslerin geçmişi daha inmedi", "İlk açılıştan sonra birkaç dakika sürer; gelince ekran kendiliğinden dolar.")
    b = borsa.of(c.r) or borsa.of_index(c.r) or (borsa.get("TR") if c.r["kind"] in ("IDX", "ETF", "FON", "EUB", "FUT") or c.r.get("ccy") == "TRY" else None) if c.r else None
    d = next((x for x in (b.id if b else "", ev.ev().id, "US") if x in var), var[0])
    ad = {x: borsa.need(x).country for x in var}
    return c.opt("u", "Ülke", [(x, ad[x]) for x in sorted(var, key=lambda x: (x != d, x != "US", x != "TR", tr.fold(ad[x])))], d, kind="select")


def _ozne(c, T: etken.Taban, p: str, olay: dict) -> Optional[dict]:
    """Kimin için: yazılan sembol, yoksa portföy, o da yoksa örnek portföy. Hiçbiri yoksa None: ekran endeks ve sektörlerle açılır."""
    if c.r:
        r = c.r
        ccy = "TRY" if r["kind"] in ("IDX", "EQ") else pf.asset(c.sym)["ccy"] if r["kind"] in HOLD else r.get("ccy") or "TRY"
        items, ad, tur, par, code = [(c.sym, ccy, 1.0)], pf.label(c.sym), "sembol", ccy, {}
        env, key = pf.Env(), (c.sym,)
    else:
        try:
            B = basket(c)
        except NoData:
            return None
        items, ad, tur, par, env, key = [(x.sym, x.ccy, x.e / B.base) for x in B.items], B.name, "ornek" if B.ornek else "portfoy" if B.own else "liste", p, B.env, B.key()
        code = {x.sym: x.code for x in B.items}
    A, t, L = _once(("neolur", T.u, par, key), lambda: etken.portfoy(T, items, par, env))
    if c.r:
        t, L = A[0], etken.hafta(c.sym) or L
    if t is None:
        if c.r:
            c.warn(f"{pf.label(c.sym)}: geçmişi ölçmeye yetmiyor.")
        return None
    git = f"{pf.label(c.sym)} STRS" if c.r else " ".join(["STRS", *(pf.label(s) for s, *_ in items)]) if tur == "liste" else "STRS" + (f" pf={c.p['pf']}" if c.p.get("pf") else "")
    q = {"ad": dil.Ham(ad) if tur == "sembol" else ad, "sym": c.sym if c.r else "", "tur": tur, "cmd": git, "ccy": par, "t": t.json(), "o": etken.yasanan(L, olay)}
    if len(items) > 1:
        q["k"] = [[dil.Ham(code[s]), round(w, 5), a.json() if a else None] for (s, _, w), a in zip(items, A)]
        yok = [code[s] for (s, _, w), a in zip(items, A) if a is None]
        if yok:
            c.warn(f"{', '.join(yok[:6])}: geçmişi ölçmeye yetmiyor, etkisi sıfır sayıldı.")
    return q


@fn("NEOLUR", "Faiz artarsa ne olur", "Kişisel", opt=KINDS, alias=("WHATIF", "NEOLURSA"), topics=("user", "eod"), refresh=600,
    desc="Faiz, dolar, petrol, altın ya da borsa oynarsa portföyüne, sektörlere, hisselere, tahvile ve altına ne olur: ölçülen etki, olası aralığı ve geçmişteki benzer dönemler", ex="NEOLUR")
@strict
def neolur(c):
    _typed(c)
    u = _ulke(c)
    T, b = etken.taban(u), borsa.need(u)
    iner = etken.uzat(etken.eskiler(T))
    P = etken.paket(u)
    env = pf.Env()
    now, es = {}, []
    olc = {e.k: _olcek(e, T.sd[e.k]) for e in T.es}
    for e in T.es:
        q = env.quote(e.sym)
        now[e.k] = q["px"]
        es.append({"id": e.k, "ad": e.ad, "sym": e.sym, "p": int(e.puan), "now": q["px"], "d": q["d"], "uc": olc[e.k][0], "adim": olc[e.k][1], "dec": 2 if e.puan else inst.decimals(inst.get(e.sym) or {})})
    ben = _ozne(c, T, b.ccy, P["olay"])
    c.sub = b.country
    c.src("Kapanışlar", max(e["d"] or 0 for e in es if e["id"] in ("borsa", "faiz")), "", "")             # kur hafta sonu da kotasyon alır
    ek = []
    if u == "TR" and "altin" in T.no and "kur" in T.no:                    # ons altın dolarladır; Türkiye'de tutulan gram altına kur da yansır
        i, j = T.no["altin"], T.no["kur"]
        A = etken.olc(T, {w: x[i] + x[j] for w, x in T.x.items()})
        ek.append(["Gram altın", "CMD:GRAMALTIN", A.json() if A else None])
    d = {**{k: P[k] for k in ("u", "z", "sd", "bas", "son", "hf", "vs", "olay", "ana")}, "es": es, "hazir": _hazir(T, now, olc), "ben": ben, "ek": ek, "iner": iner,
         "sek": P["sek"], "his": [[dil.Ham(x[0]), dil.Ham(x[1]), *x[2:]] for x in P["his"]], "n": len(P["his"]), "ad": b.country,
         "tahvil": next((f"{e.ad.split(' 10 ')[0]} 10 yıllık tahvili" for e in T.es if e.k == "faiz"), ""), "bist": u == "TR", "wirp": "WIRP" in REG}
    return [U.custom("neolur", d)]


# --- STRS ----------------------------------------------------------------------------------------------------------------
def _tut(B: Basket, v: float, sign: bool = True) -> str:
    """TL tutar, portföyün parasıyla."""
    return f"{tr.fmt(v / (B.env.rate(B.ccy, B.env.today) or 1.0), 0, sign)} {_para(B.ccy)}"


def _cevir(g: float, fx: float) -> float:
    """TL getirisi → para biriminin getirisi, %. fx: paranın aynı sürede TL karşısındaki değişimi."""
    return ((1 + g / 100) / (1 + fx / 100) - 1) * 100


def _pay(B: Basket, x: risk.Item, g: float, fx: float = 0.0) -> float:
    """Kalemin portföye katkısı, yüzde puan. g TL iledir; türevde büyüklük ayrılan para olmadığı için yalnız kâr zarar çevrilir."""
    if x.kind in ("FUT", "OPT"):
        return risk.gain(x, g) / B.base * 100 / (1 + fx / 100)
    return x.e / B.base * _cevir(g, fx)


def _windows(B: Basket) -> List[dict]:
    """Geçmiş dönemlerin her birinde bugünkü ağırlıklarla sonuç, portföyün parasıyla."""
    out = []
    P = "NAKIT:" + B.ccy
    ref = [B.idx, "FX:USDTRY", "CMD:GRAMALTIN", P, *([risk.SPX] if B.idx != risk.SPX else [])]
    own = {x.sym for x in B.items}
    for w in risk.periods([x.sym for x in B.items], B.ulke):
        q = risk.span(w, B.env)
        if not q:
            continue
        try:
            g, by = risk.replay(list(dict.fromkeys([x.sym for x in B.items] + ref)), q[0], q[1], B.env)
        except NoData:
            continue
        ix, us = _degisim(B.env, B.idx, *q), _degisim(B.env, risk.SPX, *q)
        if ix is None:
            continue
        fx = g[P]
        out.append({"id": w.id, "name": w.name, "kisa": w.kisa or w.name.split(",")[0], "a": q[0], "b": q[1], "g": {x.sym: _cevir(g[x.sym], fx) for x in B.items}, "k": {x.sym: _pay(B, x, g[x.sym], fx) for x in B.items}, "ix": ix, "us": us, "usd": g["FX:USDTRY"],
                    "au": _cevir(g["CMD:GRAMALTIN"], fx), "by": {s: n for s, n in by.items() if s in own}, "p": math.fsum(_pay(B, x, g[x.sym], fx) for x in B.items), "est": math.fsum(abs(x.e) for x in B.items if x.sym in by) / B.base * 100})
    return out


def _degisim(env, sym: str, a: int, b: int) -> Optional[float]:
    """Endeksin dönemdeki değişimi, kendi parasıyla."""
    x, y = risk.level(sym, [a, b], env, True)
    return (y / x - 1) * 100 if x and y else None


@fn("STRS", "Stres testi", "Kişisel", opt=KINDS, alias=("STRES", "SENARYO"), topics=("user", "eod"), refresh=300, desc="Bugünkü portföy 2008'i, 2020'yi, 2022'yi ya da 2018 kur şokunu yeniden yaşasa ne kaybederdi; borsa, kur, altın, petrol ya da faiz sert oynasa ne olur", ex="STRS")
@strict
def strs(c):
    B = basket(c)
    v = c.opt("v", "", [("g", "Geçmiş dönemler"), ("s", "Varsayımsal şoklar")], "g")
    if etken.uzat([*(["W:SPX", "CMD:XAUUSD", B.idx, *filter(None, (etken.fonu(inst.get(x.sym) or {}) for x in B.items))] if B.ulke != "TR" else []), *(x.sym for x in B.items)]):
        c.warn("Eski yılların fiyatları arkada iniyor; gelince dönemler kendiliğinden çoğalır.")
    return _past(c, B) if v == "g" else _whatif(c, B)


def _ad(B: Basket) -> str:
    """Cümledeki adı."""
    return "Bu örnek portföy" if B.ornek else "Portföyün" if B.own else "Bu liste" if len(B.items) > 1 else B.name


def _hukum(B: Basket, ws: List[dict], bad: dict) -> dict:
    """Ekranın cevabı: en kötü dönem, endeksle kıyası, düşüşlerin kaçında daha az kaybettirdiği."""
    ad = "Bugünkü portföyün" if B.own and not B.ornek else _ad(B)
    d = _days(bad["a"], bad["b"])
    s = [(f"{ad} en kötü “{bad['name']}” dönemini yaşardı: {tr.pct(bad['p'], 1, True)}, bugünkü değerle {_tut(B, bad['p'] * B.base / 100)}. " if B.own else f"{ad} en kötü “{bad['name']}” dönemini yaşadı: {tr.pct(bad['p'], 1, True)}. ") + f"{B.ix} aynı günlerde ({d}) {tr.pct(bad['ix'], 1, True)} oynadı."] if bad["p"] < 0 else [f"{ad} bu dönemlerin hiçbirinde kaybettirmezdi." if B.own else f"{ad} bu dönemlerin hiçbirinde kaybettirmedi."]
    fall = [x for x in ws if x["ix"] < 0]
    if len(fall) >= 3:
        less = sum(1 for x in fall if x["p"] > x["ix"])
        s.append(f"{B.ix} endeksinin düştüğü {len(fall)} dönemin {less} tanesinde endeksten az kaybettirirdi." if B.own else f"{B.ix} endeksinin düştüğü {len(fall)} dönemin {less} tanesinde ondan az kaybettirdi.")
    if bad["est"] > 50:
        s.append(f"O günlerde ağırlığın {tr.pct(bad['est'], 0)} kadarının kendi fiyatı yok; o kısım sektörünün ya da endeksinin hareketiyle kestirildi.")
    return U.yorum(" ".join(s))


def _past(c, B: Basket):
    ws = _once(("pencere", B.key(), B.ulke, B.ccy, etken.eski_say(True)), lambda: _windows(B))
    if not ws:
        raise NoData("Depoda bu dönemlerin fiyatı yok")
    bad = min(ws, key=lambda x: x["p"])
    i = c.opt("w", "Ayrıntı", [(x["id"], x["name"]) for x in ws], bad["id"], kind="select")
    cur = next((x for x in ws if x["id"] == i), bad)
    TR = B.ulke == "TR"
    out = [_hukum(B, ws, bad)]
    est, far = any(x["est"] > 0.5 for x in ws), B.idx != risk.SPX and (B.win > 1 or not TR)
    ac = lambda w: " ".join([*([B.items[0].sym] if c.r else []), "STRS", "w=" + w, *(["pf=" + c.p["pf"]] if c.p.get("pf") else [])])
    rows = [{"n": U.cell(x["name"], cmd=ac(x["id"])) if not c.p.get("syms") else x["name"], "a": _days(x["a"], x["b"]), "m": x["ix"], "us": x["us"], "fx": x["usd"], "au": x["au"], "p": x["p"], "t": x["p"] * B.base / 100 / (B.env.rate(B.ccy, B.env.today) or 1.0), "d": x["p"] - x["ix"],
             "e": U.cell(x["est"], ", ".join(f"{next(y.code for y in B.items if y.sym == s)}: {n}" for s, n in x["by"].items()) or None) if x["est"] > 0.5 else None, "_s": "hl" if x["id"] == cur["id"] else ""} for x in ws]
    out.append(U.row(U.table("Bugünkü ağırlıklarla geçmiş dönemler" if B.own else f"{B.name}: geçmiş dönemler", [U.col("n", "Dönem"), U.col("a", "Günler", nm=True), U.col("p", B.name, "pct", dec=1)] + ([U.col("t", _para(B.ccy), "chg", dec=0)] if B.own else []) + [U.col("m", B.ix, "pct", dec=1, tip="Endeks, kendi parasıyla"), U.col("d", "Fark", "n1", tip=f"{B.ix} endeksinden fark, yüzde puan")]
                             + ([U.col("us", "S&P 500", "pct", dec=1, nm=True, tip="Dolar olarak")] if far else []) + ([U.col("fx", "Dolar", "pct", dec=1, nm=True)] if TR else []) + [U.col("au", "Altın", "pct", dec=1, nm=True, tip=f"Portföyün parasıyla ({_para(B.ccy)})")]
                             + ([U.col("e", "Kestirilen", "pc", dec=0, tip="O günlerde kendi fiyatı olmayan ve vekille hesaplanan kısmın ağırlığı: hissede sektörünün ya da borsasının endeksi")] if est else []), rows, nosort=True, search=False,
                             note=f"Getiriler {_para(B.ccy)} iledir. Günler, dönemin en sert hareketinin tepe ve dibidir; {'fiyat verisinden' if TR else B.ix + ' endeksinden'} bulunur. Ağırlıkların dönem boyunca değiştirilmediği varsayılır; temettü dahildir." + (" Gram altının Temmuz 2018 öncesi, altın fonu GLDTR'nin fiyatındandır." if TR else "")),
                     U.bars("Dönem dönem sonuç, %", [x["kisa"] for x in ws], [{"name": B.name, "v": [x["p"] for x in ws], "color": 1}, {"name": B.ix, "v": [x["ix"] for x in ws], "color": 2}], f="n1", horiz=True), w=(2.2, 1)))
    out += _items(c, B, f"{cur['name']}: {_days(cur['a'], cur['b'])}", cur["g"], cur["k"], {s: ("vekil: " + n if n != "hareketsiz" else "hareketsiz sayıldı") for s, n in cur["by"].items()}, "kendi fiyatı")
    out += _own_worst(B)
    return out


SPANS = ((1, "1 gün"), (5, "1 hafta"), (21, "1 ay"), (63, "3 ay"))


def _own_worst(B: Basket) -> List[dict]:
    """Adı konmuş dönemler endekse göre seçildi; portföyün kendi en kötü günleri başka olabilir."""
    def calc():
        P, bas = "NAKIT:" + B.ccy, max([20151231, *(etken.haftalik(x.sym) for x in B.items)])
        H = risk.history(list(dict.fromkeys([x.sym for x in B.items] + [B.idx, P])), bas, B.env)
        fx, r = H.r[P], risk.mix(B.w(), H)
        r = [(1 + a) / (1 + f) - 1 for a, f in zip(r, fx)]
        k = "NAKIT:" + (inst.get(B.idx) or {}).get("ccy", "TRY")                                    # endeks kendi parasıyla
        q = fx if k == P else risk.history([k], bas, B.env).r[k]
        ix, mx = risk.index(r, 1.0), risk.index([(1 + a) / (1 + f) - 1 for a, f in zip(H.r[B.idx], q)], 1.0)
        at = {d: i for i, d in enumerate(H.days)}
        gun = etken.gunluk(B.idx)[0]

        def kiyas_(a: int, b: int, n: int) -> Optional[float]:
            """Endeksin değişimi; o günlerde yalnız haftalık kaydı varsa boş: tek günlük satırda sıfır görünürdü."""
            i, j = bisect_right(gun, a), bisect_right(gun, b)
            return (mx[at[b]] / mx[at[a]] - 1) * 100 if i and j - i >= 0.6 * n and (tr.to_date(a) - tr.to_date(gun[i - 1])).days <= 4 else None

        def back(a: int, b: int) -> Optional[int]:
            j = next((j for j in range(at[b], len(ix)) if ix[j] >= ix[at[a]]), None)
            return None if j is None else (tr.to_date(H.days[j]) - tr.to_date(b)).days
        return H.days[0], _filled(H, B.items), [(nm, a, b, g, kiyas_(a, b, n), back(a, b)) for n, nm in SPANS for a, b, g in risk.worst(H.days, r, n, 3)]
    try:
        d0, fill, xs = _once(("enkotu", B.key(), B.ulke, B.ccy, etken.eski_say(True)), calc)
    except NoData:
        return []
    kur = B.env.rate(B.ccy, B.env.today) or 1.0
    rows = [{"n": nm if not i or xs[i - 1][0] != nm else " ", "a": _days(a, b) if nm != "1 gün" else tr.day(b), "g": g, "t": g * B.base / 100 / kur, "m": m, "d": None if m is None else g - m, "k": U.cell(k, f="int") if k is not None else U.cell("henüz yok", c="warn", f="str")} for i, (nm, a, b, g, m, k) in enumerate(xs)]
    return [U.table(f"{'Portföyün' if B.own else B.name + ':'} kendi en kötü dönemleri", [U.col("n", "Süre"), U.col("a", "Günler"), U.col("g", B.name, "pct", dec=1)] + ([U.col("t", _para(B.ccy), "chg", dec=0)] if B.own else []) + [U.col("m", B.ix, "pct", dec=1), U.col("d", "Fark", "n1", tip=f"{B.ix} endeksinden fark, yüzde puan"), U.col("k", "Toparlanma, gün", "int", tip="Dibinden, dönemin başındaki değere yeniden çıkana dek geçen takvim günü")], rows, nosort=True, search=False,
                    note=f"{tr.day(d0)} sonrası, bugünkü ağırlıklarla. Aynı süredeki dönemler üst üste binmez." + (" Borsalar farklı saatlerde kapandığı için aynı satış dalgası iki güne yayılabilir; tek günlük kayıp gerçekte daha büyüktür." if B.win > 1 else "") + (" " + fill if fill else ""))]


def _deriv_tip(x: risk.Item) -> str:
    u = (risk.under(x.sym)[0] or "").split(":")[-1]
    return f"Getiri, dayanağı {u} içindir. " + ("Opsiyon o fiyattan yeniden hesaplanır: alınan opsiyonda kayıp primle sınırlıdır" if x.o else "Ağırlık, sözleşmenin büyüklüğüdür")


def _items(c, B: Basket, title: str, g: Dict[str, float], k: Dict[str, float], how: Dict[str, str], ok: str) -> List[dict]:
    """Şokun kalem kalem etkisi. g: kalemin getirisi, k: portföye katkısı."""
    kur = B.env.rate(B.ccy, B.env.today) or 1.0
    rows = [{"code": coded(x), "name": _cut(x.name), "w": x.e / B.base * 100, "g": g[x.sym], "k": k[x.sym], "t": k[x.sym] * B.base / 100 / kur,
             "h": ("sabit" if x.ccy == B.ccy else "kur") if x.kind == "NAKIT" else U.cell("dayanağıyla", _deriv_tip(x)) if x.kind in ("FUT", "OPT") and x.sym not in how else U.cell(how[x.sym], c="warn") if x.sym in how else ok} for x in B.items]
    rows.sort(key=lambda r: r["k"])
    tot = math.fsum(r["k"] for r in rows)
    top = rows if len(rows) <= 14 else rows[:9] + rows[-5:]
    return [U.row(U.table(title, [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("w", "Ağırlık", "pc", dec=1), U.col("g", "Getiri", "pct", dec=1), U.col("k", "Katkı", "pp")] + ([U.col("t", _para(B.ccy), "chg", dec=0)] if B.own else []) + [U.col("h", "Nasıl bulundu")], rows, limit=30, search=False, foot={"code": "Toplam", "k": tot, "t": tot * B.base / 100 / kur}),
                  U.bars("Katkı, yüzde puan", [r["code"]["v"] if isinstance(r["code"], dict) else r["code"] for r in top], [{"name": "Katkı", "v": [r["k"] for r in top]}], f="n1", horiz=True, sign=True), w=(2, 1)) if len(rows) > 1 else None]


def _soklar(T: etken.Taban) -> List[Tuple[str, float]]:
    """Denenecek hareketler: borsa ve kur iki yönde, ötekiler olağandışı ama görülmüş büyüklükte."""
    b = 0.0 if "faiz" not in T.no else 5.0 if _olcek(T.es[T.no["faiz"]], T.sd["faiz"])[0] >= 10 else 1.0
    q = [("borsa", -10.0), ("borsa", -20.0), ("borsa", 10.0), ("faiz", b), ("faiz", -b), ("kur", 10.0), ("kur", -10.0 if b < 5 else 20.0), ("petrol", 30.0), ("altin", 10.0), ("altin", -10.0), ("abd", 1.0), ("sp", -10.0)]
    return [(k, v) for k, v in q if k in T.no and v]


def _sok(e: etken.Etken, v: float) -> str:
    d = 0 if v == int(v) else 1
    return f"{e.ad} {tr.fmt(v, d, True)} puan" if e.puan else f"{e.ad} {tr.pct(v, d, True)}"


def _whatif(c, B: Basket):
    """Etken sert oynarsa. Ölçümler NEOLUR ekranınınkilerle aynıdır (bt/model/etken.py)."""
    u = B.ulke if B.ulke in etken.ulkeler() else "US"
    T = etken.taban(u)
    A, t, _ = _once(("neolur", u, B.ccy, B.key()), lambda: etken.portfoy(T, [(x.sym, x.ccy, x.e / B.base) for x in B.items], B.ccy, B.env))
    es = {e.k: e for e in T.es}
    own = {e.k: c.num(e.k, e.ad + (", puan" if e.puan else ", %"), 0.0, -90, 400, w=56) or 0.0 for e in T.es}
    own = {k: v for k, v in own.items() if v}
    birim = lambda k, v: v if es[k].puan else etken.log100(v)
    sabit = {k: 0.0 for k in es}
    bel: Dict[tuple, Dict[str, etken.Etki]] = {}

    def sonuc(s: Dict[str, float]) -> Dict[str, float]:
        """Kalem → etki, %. Portföyün parasıyla olduğu için kur çevrilmez."""
        m = bel.setdefault(tuple(sorted(s.items())), {}) or etken.hareket(T, s)
        return {x.sym: (lambda q: q.yuzde()[0] if q else 0.0)(etken.sonuc(T, a, s, m)) for x, a in zip(B.items, A)}
    neolur_ = " ".join([*([B.items[0].sym] if c.r else [inst.need(x.sym)["code"] for x in B.items] if c.p.get("syms") else []), "NEOLUR"])
    top = lambda g: math.fsum(_pay(B, x, g[x.sym]) for x in B.items)
    out: List[Optional[dict]] = []
    yok = [x for x, a in zip(B.items, A) if a is None]
    if own:
        s = {k: birim(k, v) for k, v in own.items()}
        g, g1 = sonuc(s), sonuc(dict(sabit, **s))
        v = top(g)
        out.append(U.tiles([("Senin senaryon", v, "pct", (f"{_tut(B, v * B.base / 100)}: " if B.own else "") + ", ".join(_sok(es[k], x) for k, x in own.items()), "str", "Yazmadığın etkenler geçmişte bu harekete nasıl eşlik ettiyse öyle oynar"),
                            ("Ötekiler yerinde dursa", top(g1), "pct", "yalnız yazdığın etkenler oynarsa", "str")]))
        out += _items(c, B, "Senin senaryonun kalemleri", g, {x.sym: _pay(B, x, g[x.sym]) for x in B.items}, {x.sym: "ölçülemedi" for x in yok}, "ölçülen duyarlık")
    rows, cats, a_, b_ = [], [], [], []
    kur = B.env.rate(B.ccy, B.env.today) or 1.0
    for k, v in _soklar(T):
        s = {k: birim(k, v)}
        m = etken.hareket(T, s)
        x, y = top(sonuc(dict(sabit, **s))), top(sonuc(s))
        q = etken.etki(T, t, s) if t else None
        ara = None
        if q:                                                                     # aralık bütün portföyün kendi geçmişinden: kalemlerin belirsizliği toplanmaz
            w, lo, hi = q.yuzde()
            ara = f"{tr.pct(y + lo - w, 1, True)} ile {tr.pct(y + hi - w, 1, True)}"
        oth = sorted((j for j in m if j not in (k, "vix") and not m[j].belirsiz), key=lambda j: -abs(m[j].v) / (T.sd[j] or 1))[:3]
        n = _sok(es[k], v)
        rows.append({"n": U.cell(n, cmd=neolur_), "x": x, "o": ", ".join(_sok(es[j], round(m[j].yuzde()[0], 1)) for j in oth) or None, "y": U.cell(y, c="mute") if q and q.belirsiz else y, "r": ara, "yt": y * B.base / 100 / kur})
        cats.append(n)
        a_.append(x)
        b_.append(y)
    kotu = min(range(len(rows)), key=lambda i: b_[i])
    out.insert(0, U.note([f"{_ad(B)} bu hareketlerin içinde en çok “{cats[kotu]}” olunca zarar görür: yaklaşık {tr.pct(b_[kotu], 1, True)}" + (f", {_tut(B, b_[kotu] * B.base / 100)}. " if B.own else ". "), {"cmd": neolur_, "l": "Kaydırıcılarla kendin dene"}], "info"))
    out.append(U.row(U.table("Tek etken sert oynarsa", [U.col("n", "Şok"), U.col("y", "Onlarla birlikte", "pct", dec=1, tip="Öteki etkenler geçmişte bu harekete nasıl eşlik ettiyse öyle oynarsa. NEOLUR ekranının sayısı budur"), U.col("r", "Olası aralık", nm=True, tip="Geçmişte dört yılın üçünde etki bu aralıkta kaldı")] + ([U.col("yt", _para(B.ccy), "chg", dec=0)] if B.own else [])
                             + [U.col("x", "Yalnız bu", "pct", dec=1, tip="Öteki etkenler hiç oynamazsa"), U.col("o", "Geçmişte birlikte oynayanlar", w="wide", nm=True, tip="Yönü belirgin olan en çok üç etken yazılır; hesaba hepsi girer")],
                             rows, nosort=True, search=False, note=f"{min(T.yil)} yılından beri haftalık değişimlerden, {_para(B.ccy)} ile. “Onlarla birlikte” ile “yalnız bu” iki ayrı sorudur: birincisi gündelik “faiz artarsa ne olur”, ikincisi ötekiler yerinde dururken kalan etki. Soluk sayının yönünü geçmiş ayırt edemiyor. Gerçek krizlerde ilişkiler sertleşir; geçmiş dönemler sekmesine de bak."),
                     U.bars("Sonuç, %", cats, [{"name": "Onlarla birlikte", "v": b_, "color": 1}, {"name": "Yalnız bu etken", "v": a_, "color": 2}], f="n1", horiz=True), w=(2, 1)))
    if yok:
        out.append(U.note(f"{', '.join(x.code for x in yok)}: geçmişi ölçmeye yetmiyor, etkisi sıfır sayıldı (ağırlığı {tr.pct(math.fsum(abs(x.e) for x in yok) / B.base * 100, 1)}).", "warn"))
    out.append(_duyarlik(c, B, T, A))
    return out


def _duyarlik(c, B: Basket, T: etken.Taban, A: List) -> dict:
    """Kalem kalem duyarlık: etken bir birim artınca kalemin değeri yüzde kaç oynar."""
    tek = c.opt("o", "Dokunulmayan etkenler", [("k", "kendiliğinden oynar"), ("y", "yerinde durur")], "k") == "k"
    es = [e for e in T.es if e.k != "vix"]
    sir = {e.k: ({} if tek else {j.k: 0.0 for j in T.es}, 1.0) for e in es}
    M = {e.k: etken.hareket(T, dict(sir[e.k][0], **{e.k: 1.0})) for e in es}

    def cell(a, k: str):
        return tepki(etken.sonuc(T, a, dict(sir[k][0], **{k: 1.0}), M[k]) if a else None)
    rows = [dict({"code": coded(x), "name": _cut(x.name, 34), "w": x.e / B.base * 100, "h": "kendi geçmişi" if isinstance(a, etken.Olcu) else f"{(inst.get(a.ana) or {}).get('code') or ''} × {tr.fmt(a.b)} ve son bir yılı" if a else "ölçülemedi"}, **{e.k: cell(a, e.k) for e in es}) for x, a in zip(B.items, A) if x.kind != "NAKIT" or x.ccy != B.ccy]
    return U.table("Duyarlıklar" + (": dokunulmayan etkenler kendiliğinden oynarken" if tek else ": dokunulmayan etkenler yerinde dururken"), [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("w", "Ağırlık", "pc", dec=1)] + [U.col(e.k, e.ad + (", 1 puan" if e.puan else ", %1"), "n2", tip="Etken bu kadar artınca varlığın değeri yüzde kaç değişir") for e in es] + [U.col("h", "Neyle ölçüldü")], rows, limit=30, search=False,
                   note="Soluk sayının yönünü geçmiş ayırt edemiyor. Aynı ölçüm SEKT, BETA ve NEOLUR ekranlarında da kullanılır.")


# --- MC --------------------------------------------------------------------------------------------------------------------
@fn("MC", "Monte Carlo", "Kişisel", opt=KINDS, alias=("MONTECARLO", "BENZETIM"), topics=("user", "eod"), refresh=600, desc="Portföyün ya da bir varlığın önümüzdeki yıllardaki olası bandı: aylık ekleme ve çekme, hedefe ulaşma olasılığı, kötü durum", ex="MC")
@strict
def mc(c):
    B = basket(c)
    y = int(c.opt("y", "Ufuk", [("1", "1 yıl"), ("3", "3 yıl"), ("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl")], "5"))
    real = c.opt("b", "Birim", [("r", "Bugünkü TL"), ("n", "Cari TL")], "r") == "r"
    ys = int(c.opt("l", "Geçmiş", [("3", "3 yıl"), ("5", "5 yıl"), ("10", "10 yıl")], "5"))
    H = risk.history([x.sym for x in B.items] + [risk.BENCH], ago(years=ys), B.env, mkt=True)
    ox = [x for x in B.items if x.kind == "OPT"]
    if ox:
        c.warn(f"{', '.join(x.code for x in ox[:4])}{' ve ' + str(len(ox) - 4) + ' opsiyon daha' if len(ox) > 4 else ''}: vadesi ufuktan önce biter; bugünkü değeriyle nakit sayıldı.")
    r, m = risk.mix({s: w for s, w in B.w().items() if not s.startswith("OPT:")}, H), H.r[risk.BENCH]
    if len(r) < 126:
        raise NoData("Benzetim için en az altı aylık fiyat geçmişi gerekir")
    if real:
        rr, rm = risk.real(H.days, r), risk.real(H.days, m)
        if rr is None or rm is None:
            real = False
            c.warn("Enflasyon serisi eksik: hesap bugünkü TL yerine cari TL ile yapıldı.")
        else:
            r, m = rr, rm
    g = c.opt("g", "Büyüme varsayımı", [("ima", "Riskin ima ettiği"), ("tarih", "Geçmişteki gibi"), ("elle", "Kendim yazayım")], "ima", kind="select")
    erp = c.num("erp", "Hisse primi, %", 5.0, 0, 15, w=50) if g == "ima" else 0.0
    hand = c.num("gr", "Yıllık büyüme, %", 7.0 if real else 40.0, -50, 200, w=60) if g == "elle" else None
    mode = c.opt("m", "Yöntem", [("blok", "Geçmişten parçalar"), ("normal", "Normal dağılım")], "blok", kind="select")
    s0 = c.num("bas", "Başlangıç, TL", round(B.base), 1, 1e12, w=100)
    add = c.num("x", "Aylık ekleme (çekiş için eksi)", 0.0, -1e10, 1e10, w=90) or 0.0
    target = c.num("h", "Hedef, TL", None, 1, 1e13, w=100) or 0.0
    free, why = risk.free(y, real, rf())
    if free is None and g == "ima":
        why = "risksiz faiz bilinmediği için sıfır alındı"
        c.warn("Risksiz faiz okunamadı, sıfır alındı. Büyüme varsayımını kendin yazman daha doğru olur.")
    q_ = risk.pooled(r, B.win)
    vol = stats.std(q_) * math.sqrt(stats.DAYS)
    o = stats.ols(q_, risk.pooled(m, B.win))
    beta = o["b"] if o else 1.0
    if B.win > 1:
        beta = _own_beta(B, H)
    unit = "reel" if real else "cari TL ile"
    if g == "ima":
        grow = risk.compound(risk.simple(free or 0.0) + beta * erp / 100, vol)
        say = f"{why}, artı {tr.fmt(beta)} beta{' (yabancı hissede kendi borsasının endeksine göre)' if B.win > 1 else ''} × %{tr.fmt(erp, 1)} hisse primi, eksi oynaklığın aşındırdığı {tr.fmt(vol * vol * 50, 1)} puan"
    elif g == "tarih":
        span = (tr.to_date(H.days[-1]) - tr.to_date(H.days[0])).days
        grow = max(1e-6, risk.index(r, 1.0)[-1]) ** (365.25 / span) - 1
        say = f"bugünkü ağırlıkların son {ys} yıldaki getirisi"
    else:
        grow, say = hand / 100, "senin varsayımın"
    months = 12 * y
    key = ("mc", B.key(), y, real, mode, ys, s0, add, target, round(grow, 6))
    r = r if mode == "blok" else q_                                 # normal dağılımın sapması saat farkından arındırılmış getiriden; üç aylık parçada fark kapanır
    P = _once(key, lambda: risk.paths(r, months, s0, add, grow, mode, 4000 if y <= 10 else 3000, 7, target))
    paid = [max(0.0, s0 + add * i) for i in range(months + 1)]
    safe = [s0] if free is not None else []
    for _ in range(months if safe else 0):
        safe.append(max(0.0, safe[-1] * (1 + free) ** (1 / 12) + add) if safe[-1] > 0 else 0.0)
    end, q = P["end"], P["q"]
    pc = lambda x: tr.pct(x, 0) if 1 <= x <= 99 or x in (0, 100) else "%1'den az" if x < 1 else "%99'dan çok"
    out = [U.tiles([("Medyan sonuç", q[50][-1], "n0", f"{y} yıl sonra, {'bugünkü' if real else 'cari'} TL", "str", "Yolların yarısı bunun üstünde, yarısı altında biter"),
                    ("Kötü durum", q[5][-1], "n0", "yirmide birinden kötüsü", "str", "Yolların %5'i bunun altında biter"), ("En kötü %5'in ortalaması", P["es5"], "n0", tr.pct((P["es5"] / paid[-1] - 1) * 100, 0, True) + " yatırılana göre" if add >= 0 else None, "str"),
                    ("İyi durum", q[95][-1], "n0", "yirmide birinden iyisi", "str", "Yolların %5'i bunun üstünde biter"),
                    ("Yatırılanın altında kalma", pc(P["loss"][-1]), "str", f"yatırılan {tr.fmt(paid[-1], 0)}" if add else ("alım gücü kaybı" if real else "nominal kayıp"), "str") if add >= 0 else None,
                    ("Risksiz faizi geçme", pc(sum(1 for x in end if x > safe[-1]) / len(end) * 100), "str", f"orada {tr.fmt(safe[-1], 0)} olurdu", "str", why) if safe else None,
                    ("Hedefe ulaşma", pc(P["hit"]), "str", f"yolda bir kez değme {pc(P['ever'])}", "str", f"{y} yıl sonunda {tr.fmt(target, 0)} TL ve üstü") if target else None,
                    ("Yolda en sert düşüş", P["dd"], "pct", f"medyan; kötü durumda {tr.pct(P['dd95'], 0)}", "str", "Zirveden dibe, para giriş çıkışından arındırılmış, ay sonlarıyla"),
                    ("Paranın tükenmesi", pc(P["zero"]), "str", f"ayda {tr.fmt(-add, 0)} çekişle", "str") if add < 0 else None])]
    out.append(U.note(f"Varsayılan ortalama büyüme yılda {tr.pct(grow * 100, 1)} ({unit}): {say}. Sonuç en çok bu varsayıma bağlıdır; geçmişten yalnız iniş çıkışların biçimi ve sertliği alınır.", "info"))
    d0 = tr.to_date(cal.today())
    ds = [tr.ymd(stats.add_months(d0, i)) for i in range(months + 1)]
    rd = lambda v: [round(x) for x in v]
    out.append(U.custom("riskler", {"title": f"{B.name}: {y} yılın olası yolları, {'bugünkü TL' if real else 'cari TL'}", "d": ds, "q": {str(p): rd(v) for p, v in q.items()}, "paid": rd(paid) if add > 0 else None, "safe": rd(safe) or None, "loss": [round(x, 1) for x in P["loss"]] if add >= 0 else None, "gone": [round(x, 1) for x in P["gone"]] if add < 0 else None, "target": target or None,
                                    "note": f"{tr.fmt(P['n'], 0)} yol; " + ("her yol, son " + str(ys) + " yılın rastgele seçilmiş üçer aylık parçalarından kurulur: ardışık düşüşler korunur." if mode == "blok" else "aylık getiriler normal dağılımdan çekilir: uç düşüşler gerçekte olduğundan seyrek görünür.")
                                    + (f" Aylık {'ekleme' if add > 0 else 'çekiş'} de bugünün parasıyladır, enflasyonla büyür." if real and add else "") + " Rastgele sayıların tohumu sabittir; aynı girdiler aynı sonucu verir."}))
    step = 1 if y <= 10 else 2
    risky = U.col("l", "Zararda olma", "pc", dec=0, tip="Değerin, o güne dek yatırılanın altında olma olasılığı") if add >= 0 else U.col("l", "Tükenmiş olma", "pc", dec=0, tip="Paranın o güne dek bitmiş olma olasılığı")
    hurt = lambda x, i: x["loss" if add >= 0 else "gone"][i]
    rows = [{"n": f"{i // 12}. yıl" if y > 1 else f"{i}. ay", "p": paid[i], "s": safe[i] if safe else None, **{f"q{p}": q[p][i] for p in q}, "l": hurt(P, i)} for i in ([12 * k for k in range(step, y + 1, step)] if y > 1 else (1, 3, 6, 9, 12))]
    table = U.table("Zaman içinde", [U.col("n", "")] + ([U.col("p", "Yatırılan", "n0")] if add > 0 else []) + [U.col("q5", "Kötü (%5)", "n0"), U.col("q25", "Alt çeyrek", "n0"), U.col("q50", "Medyan", "n0"), U.col("q75", "Üst çeyrek", "n0"), U.col("q95", "İyi (%95)", "n0")] + ([U.col("s", "Risksiz faizde", "n0")] if safe else []) + [risky], rows, nosort=True, search=False)
    lo, hi = stats.quantile(end, 0.005), stats.quantile(end, 0.97)
    hist = None
    if hi > lo:
        w = 10 ** math.floor(math.log10((hi - lo) / 12))
        w *= next(k for k in (1, 2, 2.5, 5, 10) if (hi - lo) / (w * k) <= 24)
        i0 = math.floor(lo / w)
        n = [0] * (math.ceil(hi / w) - i0)
        for x in end:
            if 0 <= math.floor(x / w) - i0 < len(n):
                n[math.floor(x / w) - i0] += 1
        hist = U.bars(f"{y} yıl sonraki değerin dağılımı", [tr.big((i0 + i) * w) for i in range(len(n))], [{"name": "Yolların payı, %", "v": [x / len(end) * 100 for x in n]}], f="n1", h=220, note=f"Her sütun {tr.big(w)} TL genişliğinde bir dilimdir; altında dilimin başladığı değer yazar. Üstteki rakam, sonucu o dilime düşen yolların yüzdesi.")
    ds_ = [-4, -2, 0, 2, 4] if real else [-10, -5, 0, 5, 10]
    alt = _once(key + ("duyarlilik",), lambda: [P if not z else risk.paths(r, months, s0, add, grow + z / 100, mode, 1000, 7, target) if add else risk.regrow(P, ((1 + grow + z / 100) / (1 + grow)) ** y, s0, target) for z in ds_])
    sens = U.table("Varsayım yanlışsa", [U.col("n", "Yıllık büyüme"), U.col("m", "Medyan", "n0"), U.col("k", "Kötü (%5)", "n0"), risky] + ([U.col("h", "Hedef", "pc", dec=0, tip="Süre sonunda hedefin üstünde biten yolların payı")] if target else []),
                   [{"n": U.cell(tr.pct(grow * 100 + z, 1), "Kullanılan varsayım" if not z else f"{z:+d} puan".replace("-", "−")), "m": a["q"][50][-1], "k": a["q"][5][-1], "l": hurt(a, -1), "h": a["hit"], "_s": "b" if not z else ""} for z, a in zip(ds_, alt)], nosort=True, search=False, csv=False)
    out.append(U.row(table, sens, w=(1.8, 1)))
    out.append(hist)
    f = " ".join(x for x in (_filled(H, B.items), apart(B.items, "oynaklık ve beta") if B.win > 1 else "") if x)
    if f:
        out.append(U.note(f, "info"))
    return out


def _own_beta(B: Basket, H: risk.Hist) -> float:
    """Portföyün hisse riski: yabancı hisselerin kendi borsasının endeksine, ötekilerin XU100'e betası, ağırlıklarıyla."""
    m = risk.pooled(H.r[risk.BENCH], B.win)
    out = 0.0
    for x in B.items:
        if x.kind == "OPT":
            continue
        z = risk.home_beta(H, x.sym)
        o = None if z is not None else stats.ols(risk.pooled(H.r[x.sym], B.win), m)
        out += x.e / B.base * (z if z is not None else o["b"] if o else 0.0)
    return out


# --- OPT --------------------------------------------------------------------------------------------------------------------
WARN = {"ima": "Beklenen getiri geçmişten alınmaz: her varlıktan yalnız taşıdığı piyasa riskinin (beta) karşılığı beklenir. En az yanıltan varsayım budur. Borsayla birlikte oynamayan varlığa (döviz, altın) TL faizi kadar getiri yazılır; kur faizden yavaş artıyorsa bu onlar için yüksektir.",
        "kucuk": "Geçmiş ortalamalar gürültülüdür; hepsi ortak bir ortalamaya doğru çekilir. Yine de son dönemin kazananlarını öne çıkarır.",
        "tarih": "Geçmişte çok kazandıranın yine kazandıracağı varsayılır. En çok yanıltan varsayım budur: ağırlıkları son yılların kazananlarına yığar, dönem dışında çoğu zaman tutmaz."}
NAMES = dict(risk.AIMS, bugun="Bugünkü ağırlıklar")
COL = {"bugun": 1, "sharpe": 2, "minvar": 3, "riskpar": 4, "esit": 5}


def _iniyor(s: str) -> bool:
    """Yabancı hissenin on yıllık geçmişi şu an kaynaktan iniyor mu?"""
    from ..core import req
    from ..model import bars
    r = inst.get(s) if s.split(":")[0] in inst.FOREIGN else None
    return bool(r and bars.coming(r) and req.busy("hist:" + r["sym"]))


@fn("OPT", "Portföy optimizasyonu", "Kişisel", alias=("OPTIMIZASYON",), topics=("user", "eod"), refresh=600, desc="Etkin sınır; en yüksek Sharpe, en düşük risk ve risk eşitliği ağırlıkları, bugünküyle farkı ve dönem dışı sınama", ex="OPT")
@strict
def opt_(c):
    B = basket(c, one=False)
    a = c.opt("o", "Hedef", [(k, risk.AIMS[k]) for k in ("minvar", "riskpar", "sharpe", "esit")], "minvar", kind="select")
    mode = c.opt("g", "Beklenen getiri", list(risk.MODES), "ima", kind="select")
    erp = c.num("erp", "Hisse primi, %", 5.0, 0, 15, w=50) if mode == "ima" else 5.0
    cap = c.num("cap", "En çok, %", 25.0, 5, 100, w=50) / 100
    y = int(c.opt("y", "Geçmiş", [("1", "1 yıl"), ("2", "2 yıl"), ("3", "3 yıl"), ("5", "5 yıl")], "3"))
    out_: List[Tuple[str, str]] = []
    xs = []
    for x in B.items:
        if x.kind in ("NAKIT", "OZEL", "BOND", "FUT", "OPT", "EUB") or x.e <= 0:
            out_.append((x.code.replace("TRY", "TL"), "nakit" if x.kind == "NAKIT" else "fiyat geçmişi yok" if x.kind in ("OZEL", "BOND") else "tahvil" if x.kind == "EUB" else "kaldıraçlı"))
        else:
            xs.append(x)
    H = risk.history([x.sym for x in xs] + [risk.BENCH, "TLREF"] + ([risk.SPX] if B.win > 1 else []), ago(years=y), B.env, mkt=True) if xs else None
    n = len(H.days) - 1 if H else 0
    for x in xs[:]:
        k = H.fill.get(x.sym, (0, ""))[0]
        if k > n * 0.5 or not any(H.r[x.sym]):
            xs.remove(x)
            out_.append((x.code, "fiyatı hiç oynamamış" if k <= n * 0.5 else "geçmişi iniyor" if _iniyor(x.sym) else "geçmişi kısa"))
    if len(xs) > 25:
        out_ += [(x.code, "en büyük 25 dışında") for x in xs[25:]]
        xs = xs[:25]
    if len(xs) >= 2 and len(xs) * cap < 1.2:                          # 25 sınırıyla dört varlığın tek bir dağılımı vardır
        c.warn(f"Varlık başına en çok {tr.pct(cap * 100, 0)} sınırı {len(xs)} varlıkta seçim bırakmıyor; {tr.pct(min(1.0, 2 / len(xs)) * 100, 0)} kullanıldı.")
        cap = min(1.0, 2 / len(xs))
    gelen = [k for k, w in out_ if w == "geçmişi iniyor"]
    if len(xs) < 2 and gelen:
        raise NoData(f"Fiyat geçmişi iniyor: {', '.join(gelen[:8])}", "Bitince ekran kendiliğinden açılır.")
    if len(xs) < 2:
        raise NoData("Dağılım hesabı için geçmişi olan en az iki varlık gerekir", "Kutuya bir liste yaz (THYAO, GARAN, BIMAS, altın) ya da geçmişi kısalt." + (f" Dışarıda kalanlar: {', '.join(f'{k} ({w})' for k, w in out_[:8])}." if out_ else ""))
    tot = math.fsum(x.e for x in xs)
    now = [x.e / tot for x in xs]
    syms = [x.sym for x in xs]
    rate, why = rf()
    f = risk.simple(rate / 100)
    if not rate:
        c.warn(tr.upper(why[:1]) + why[1:] + "; Sharpe oranları ve beklenen getiri buna göre okunmalı.")
    known = H.fill.get("TLREF", (0, ""))[0] <= n * 0.2                  # faiz serisi yoksa bugünkü faiz geçmişe de uygulanır
    cash = H.r["TLREF"] if known else [f / stats.DAYS] * n

    win = risk.lag(syms)

    def calc():
        G = risk.steady(H, win)
        r = [G.r[s] for s in syms]
        mu, s = risk.expected(mode, r, G.r[risk.BENCH], f, erp / 100, [risk.home_beta(H, s) for s in syms]), risk.cov(r)
        return mu, s, {k: risk.suggest(k, mu, s, f, cap) for k in risk.AIMS}, risk.frontier(mu, s, cap), risk.walk(H, syms, dict(zip(syms, now)), mode, cash, erp / 100, cap, win=win)
    mu, s, W, curve, walk = _once(("opt", tuple(zip(syms, (round(v, 4) for v in now))), mode, erp, cap, y), calc)
    back = a
    if W[a] is None:
        c.warn(f"En yüksek Sharpe hesaplanamadı: bu varsayımla izinli hiçbir karışımın risksiz faizi ({tr.pct(rate, 1)}) geçmesi beklenmiyor. Yerine en düşük risk gösteriliyor.")
        back = "minvar"
    w = W[back]
    vol, ret = (lambda v: math.sqrt(stats.port_var(v, s))), (lambda v: math.fsum(p * q for p, q in zip(v, mu)))
    eff = lambda v: 1 / math.fsum(p * p for p in v)
    port = lambda v: risk.mix(dict(zip(syms, v)), H)
    dd = lambda v: stats.max_dd(H.days, risk.index(port(v)))["dd"]
    sh = lambda v: (ret(v) - f) / vol(v)
    was = "bugün" if B.own else "eşit ağırlıkta"
    pair = lambda nm, x, z, fm, tip="": (nm, z, fm, f"{was} {tr.pct(x, 1) if fm in ('pc', 'pct') else tr.fmt(x, int(fm[1]))}", "str", tip)
    turn = math.fsum(abs(p - q) for p, q in zip(w, now)) / 2 * 100
    out = [U.tiles([("Hedef", risk.AIMS[back], "str", f"{len(xs)} varlık, her biri en çok {tr.pct(cap * 100, 0)}", "str"), pair("Oynaklık", vol(now) * 100, vol(w) * 100, "pc", "Yıllık; ortak değişim matrisi köşegene doğru büzülmüş"), pair("Beklenen getiri", risk.compound(ret(now)) * 100, risk.compound(ret(w)) * 100, "pc", "Yıllık bileşik, seçili varsayıma göre. Tahmin değil, varsayımdır"),
                    pair("Sharpe", sh(now), sh(w), "n2", why), pair("Geçmişte en sert düşüş", dd(now), dd(w), "pct", f"Bu ağırlıklar son {y} yılda tutulsaydı"), pair("Etkin varlık sayısı", eff(now), eff(w), "n1"), ("Değişmesi gereken", turn, "pc", f"{tr.fmt(turn / 100 * tot, 0)} TL'lik alış ve satış", "str") if B.own else None]),
           U.note(WARN[mode] + (" Yabancı hissenin betası kendi borsasının ana endeksine göredir; kurun, iki paranın faiz farkı kadar artacağı varsayılmış olur." if mode == "ima" and win > 1 else ""), "warn" if mode == "tarih" else "info")]
    pts = [{"x": math.sqrt(s[i][i]) * 100, "y": risk.compound(mu[i]) * 100, "l": x.code, "sym": x.sym, "n": x.name, "g": 0, "c": "mute"} for i, x in enumerate(xs)]
    pts += [{"x": vol(v) * 100, "y": risk.compound(ret(v)) * 100, "l": NAMES[k], "g": 0, "c": COL[k], "r": 7} for k, v in ([("bugun", now)] if B.own else []) + [(k, v) for k, v in W.items() if v]]
    rows = []
    for i, x in enumerate(xs):
        rows.append({"code": U.cell(x.code, x.name, sym=x.sym), "now": now[i] * 100, **{k: (v[i] * 100 if v[i] > 5e-4 else None) for k, v in W.items() if v}, "mu": risk.compound(mu[i]) * 100, "vol": math.sqrt(s[i][i]) * 100})
    out.append(U.row(U.scatter("Etkin sınır", pts, ("Oynaklık, yıllık %", "n0"), ("Beklenen getiri, yıllık %", "n0"), curve=[(p * 100, risk.compound(q) * 100) for p, q in curve], h=360, note=f"Çizgi: her oynaklık düzeyinde bu varlıklarla ve {tr.pct(cap * 100, 0)} sınırıyla ulaşılabilen en yüksek beklenen getiri. Gri noktalar tek tek varlıklar."),
                     U.table("Ağırlıklar, %", [U.col("code", "Kod", "sym")] + ([U.col("now", "Bugün", "n1")] if B.own else []) + [U.col(k, {"sharpe": "Yüksek Sharpe", "minvar": "Düşük risk", "riskpar": "Risk eşitliği", "esit": "Eşit"}[k], "n1") for k in ("minvar", "riskpar", "sharpe", "esit") if W[k]] + [U.col("mu", "Beklenen", "pc", dec=1), U.col("vol", "Oynaklık", "pc", dec=1)], rows, sort=["now" if B.own else back, -1], search=False)))
    out.append(_trades(B, xs, now, w, tot, back) if B.own else _split(B, xs, w, back))
    out += _walk(walk, H, back, B.own, cash if known else None)
    ex = f"Dışarıda kalanlar: {', '.join(f'{k} ({z})' for k, z in out_[:10])}. " if out_ else ""
    fl = _filled(H, xs)
    how = apart(xs, "oynaklık ve birlikte hareket") if win > 1 else ""
    if ex or fl or how:
        out.append(U.note(" ".join(x.strip() for x in (ex, fl, how) if x), "info"))
    return out


def _unit(B: Basket, x: risk.Item) -> float:
    """Varlığın bir adedi kaç TL."""
    q = B.env.quote(x.sym)["px"]
    return q * pf.asset(x.sym)["mult"] * (B.env.rate(x.ccy, B.env.today) or 0) if q else 0.0


def _lots(n: float, x: risk.Item):
    """Hisse ve fonda tam adet; ötekilerde küsurat olur. ABD hissesini aracı kurumların çoğu küsuratlı da satar."""
    whole = x.kind in ("EQ", "ETF", "FON", "INT")
    n = float(int(n + math.copysign(1e-4, n))) if whole else n           # 999,9999… bin adettir
    return n, U.cell(abs(n), f="n0" if whole else "n4") if n else None


def _split(B: Basket, xs: Sequence[risk.Item], w: Sequence[float], aim: str) -> dict:
    rows = []
    for x, v in sorted(zip(xs, w), key=lambda z: -z[1]):
        u = _unit(B, x)
        if v >= 5e-4:
            rows.append({"code": U.link(x.code, x.sym), "name": x.name, "w": v * 100, "t": v * LOT, "n": _lots(v * LOT / u, x)[1] if u else None})
    return U.table(f"{tr.fmt(LOT, 0)} TL nasıl dağılır: “{risk.AIMS[aim]}”", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("w", "Ağırlık", "pc", dec=1), U.col("t", "Tutar, TL", "n0"), U.col("n", "Adet", "n0")], rows, nosort=True, search=False, note="Bu bir hesaptır, yatırım tavsiyesi değildir.")


def _trades(B: Basket, xs: Sequence[risk.Item], now: Sequence[float], w: Sequence[float], tot: float, aim: str) -> dict:
    """Seçilen hedefe göre her varlığın eksiği ya da fazlası; küçük farklar atlanır."""
    bps = settings.get("commission_bps") or 0
    rows, skip = [], 0
    for x, a, b in zip(xs, now, w):
        d = (b - a) * tot
        if abs(b - a) < 0.005:
            skip += 1
            continue
        u = _unit(B, x)
        n, cell = _lots(d / u, x) if u else (0.0, None)
        rows.append({"code": U.link(x.code, x.sym), "t": "eksik" if d > 0 else "fazla", "n": cell, "a": a * tot, "b": b * tot, "d": d, "w": (b - a) * 100, "x": U.cell("işlem ekle", cmd=f"{pf.label(x.sym)} ISL t={'AL' if d > 0 else 'SAT'} q={abs(n):.{0 if n == int(n) else 4}f}") if n else " ", "_k": -abs(d), "fee": abs(d) * bps / 10000 if x.kind in ("EQ", "ETF") else 0})
    rows.sort(key=lambda r: r["_k"])
    fee = math.fsum(r["fee"] for r in rows)
    return U.table(f"“{risk.AIMS[aim]}” hedefine göre fark", [U.col("code", "Kod", "sym"), U.col("t", "Hedefe göre"), U.col("n", "Adet", "n0"), U.col("a", "Bugün, TL", "n0"), U.col("b", "Hedef, TL", "n0"), U.col("d", "Fark, TL", "chg", dec=0, nt=True), U.col("w", "Ağırlık farkı", "pp", dec=1, nt=True), U.col("x", "")], rows, nosort=True, search=False, empty="Bugünkü ağırlıklar hedefe çok yakın",
                   note=(f"{'BIST hisselerinin' if B.win > 1 else 'Hisse'} komisyonu yaklaşık {tr.fmt(fee, 0)} TL. " if fee >= 1 else "") + (f"Farkı yarım puandan az olan {skip} varlık atlandı. " if skip else "") + "Bu bir hesaptır, yatırım tavsiyesi değildir.")


def _walk(k: Optional[risk.Walk], H: risk.Hist, aim: str, own: bool, cash: Optional[Sequence[float]]) -> List[dict]:
    """Dönem dışı sınama: her üç ayda bir, yalnız o güne dek bilinenle kurulan ağırlıkların sonucu."""
    if k is None:
        return [U.note("Dönem dışı sınama için geçmişi iki yıl ya da daha uzun seç: ilk yıl yalnız ölçüm için kullanılır.", "info")]
    i0 = H.days.index(k.days[0])
    cut = slice(i0, i0 + len(k.days) - 1)
    rs = {**{a: r for a, r in k.r.items() if own or a != "bugun"}, "XU100": H.r[risk.BENCH][cut]}
    if risk.SPX in H.r:
        rs["SPX"] = H.r[risk.SPX][cut]
    if cash:
        rs["TLREF"] = list(cash[cut])
    nm = dict(NAMES, XU100="XU100", SPX="S&P 500 (TL)", TLREF="TL faizi (TLREF)")
    span = (tr.to_date(k.days[-1]) - tr.to_date(k.days[0])).days
    rate = (risk.index(rs["TLREF"], 1.0)[-1] ** (365 / span) - 1) * 100 if cash else 0.0
    rows = []
    for a, r in rs.items():
        q = stats.risk(k.days, risk.index(r), rate)
        rows.append({"n": nm[a], "g": q["ret"], "c": q["cagr"], "v": q["vol"] if a != "TLREF" else None, "s": q["sharpe"] if a != "TLREF" else None, "d": q["maxdd"], "t": k.turn.get(a), "_s": "hl" if a == aim else ""})
    rows.sort(key=lambda r: -(r["g"] or 0))
    order = ("bugun", "sharpe", "minvar", "riskpar", "esit", "XU100", "SPX", "TLREF")
    ss = [U.series(nm[a], *U.thin(k.days, risk.index(rs[a]), 500), color=COL.get(a, {"XU100": 7, "SPX": 6}.get(a, "mute")), w=2, dash=a in ("TLREF",)) for a in order if a in rs]
    return [U.row(U.line("Dönem dışı sınama, başlangıç = 100", ss, f="n1", h=300, id="sinama"),
                  U.table("Sınamanın sonucu", [U.col("n", "Yöntem"), U.col("g", "Toplam", "pct", dec=1), U.col("c", "Yıllık", "pct", dec=1), U.col("v", "Oynaklık", "pc", dec=1), U.col("s", "Sharpe", "n2"), U.col("d", "Düşüş", "pct", dec=1, tip="Zirveden dibe en sert düşüş"), U.col("t", "Devir", "pc", dec=0, tip="Üç ayda bir yenilemede değişen ağırlıkların toplamı, alış ve satış birlikte")], rows, nosort=True, search=False),
                  w=(1.3, 1)),
            U.note(f"{since_(k.days[0])}: ağırlıklar {k.n} kez, her üç ayda bir, yalnız önceki bir yılın verisiyle yeniden kuruldu; devrin binde biri maliyet sayıldı. En çok kazandıran: {rows[0]['n']}. " + ("“Bugünkü ağırlıklar” o gün bilinemezdi; elinde kalan hisseler çoğu zaman sonradan kazananlardır, bu satır olduğundan iyi görünür. " if own else "Listeyi bugün seçtiysen sonuç olduğundan iyi görünür: o gün bilinen değil, bugün bilinen hisselerdir. ") + ("XU100 ve S&P 500 temettüsüzdür." if "SPX" in rs else "XU100 temettüsüzdür."), "info")]


def since_(d: int) -> str:
    return tr.day(d) + " sonrası"

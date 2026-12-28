"""Fiyat grafiğinde işaretlenen günler: bilanço açıklaması, temettü, sermaye işlemi, endeks değişikliği, sert gün.

GP ile özet ekranlarının grafiği aynı listeyi buradan alır; çizimi web/js/ui/olay.js'tedir. Olay: {d gün, k tür, t metin, cmd tıklayınca açılan ekran, y yön}.
"""
from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_left, bisect_right
from collections import deque
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..model import bars, ca, edgar, fin, inst, kapx, sirket
from . import REG, action
from ._ortak import UNIT

SERT = 4.0                       # kendi olağan günlük hareketinin bu katından büyük olan gün "sert"tir
PENCERE, EN_AZ = 60, 20          # olağan hareket önceki 60 işlem gününden ölçülür (model/gun.py stocks ile aynı)
TURLER = "BTSEXI"


def split_text(v: float) -> str:
    """Bölünme oranının okunur yazımı: 4 → 1 pay 4 pay oldu, 1,5 → 2 pay 3 pay oldu, 0,1 → 10 pay 1 pay oldu"""
    q = Fraction(v).limit_denominator(100)
    return f"{'Bölünme' if v > 1 else 'Birleştirme'}: {q.denominator} pay {q.numerator} pay oldu"


def world_events(r: dict, days: Sequence[int]) -> List[dict]:
    """Yabancı hissede temettü ve bölünme. Kaynak temettüyü sonraki bölünmelere göre düzeltir; o gün ödenen tutar da yazılır."""
    ev = mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=? AND d>=? AND (typ='T' OR v<=100) ORDER BY d,typ DESC", r["id"], days[0])
    n = lambda x: (lambda s: s.rstrip("0").rstrip(",") if "," in s else s)(tr.fmt(x, 4))
    out, k = [], 1.0
    for d, t, v in reversed(ev):
        if d <= days[-1]:
            out.append({"d": d, "k": "S", "t": split_text(v)} if t == "B" else {"d": d, "k": "T", "t": f"Temettü {n(v * k)} {UNIT.get(r['ccy'], r['ccy'])}" + (f" (bugünkü payla {n(v)})" if abs(k - 1) > 1e-9 else "")})
        k *= v if t == "B" else 1.0
    return out[::-1]


def sert(d: Sequence[int], c: Sequence[Optional[float]], kat: float = SERT) -> List[Tuple[int, float, float]]:
    """(gün, getiri %, olağan hareketin kaç katı). Olağan hareket, o gün hariç önceki 60 günlük getirinin standart sapmasıdır; 20 günden kısa geçmişte hesaplanmaz."""
    out: List[Tuple[int, float, float]] = []
    w: deque = deque(maxlen=PENCERE)
    for i in range(1, len(d)):
        a, b = c[i - 1], c[i]
        if not a or not b:
            continue
        r = b / a - 1
        if len(w) >= EN_AZ and (tr.to_date(d[i]) - tr.to_date(d[i - 1])).days <= 20:
            m = sum(w) / len(w)
            sd = math.sqrt(sum((x - m) ** 2 for x in w) / (len(w) - 1))
            if sd > 1e-6 and abs(r) > kat * sd:
                out.append((d[i], r * 100, r / sd))
        w.append(r)
    return out


def _tepki(d: Sequence[int], c: Sequence[Optional[float]], i: int) -> str:
    """Açıklamayı fiyatlayan ilk seansın getirisi"""
    return f"; ilk seans {tr.pct((c[i] / c[i - 1] - 1) * 100, 2, True)}" if 0 < i < len(d) and c[i] and c[i - 1] else ""


def _bilanco(r: dict, d: List[int], c: List[Optional[float]]) -> List[dict]:
    """Sonuçların açıklandığı günler. BIST'te KAP'taki finansal rapor, ABD'de SEC'e verilen sonuç bildirimi (8-K, madde 2.02); öteki borsalarda günü veren kaynak yok."""
    out = []
    if r["kind"] == "EQ":
        for p, x in sirket.reports(r["code"]).items():
            out.append({"d": x["d"], "k": "B", "t": f"{fin.label(p)} sonuçları açıklandı, saat {x['ts'][11:16]}" + _tepki(d, c, kapx.first_index(d, x["ts"]))})
        return out
    if not edgar.cik(r["sym"]):
        return out
    try:
        s = edgar.sirket(r["sym"], wait=0.6)          # ilk açılışta grafik beklemez; liste gelince ekran yenilenir
    except FetchError:
        return out
    for x in s.hepsi if s else ():
        if x.tur == "8-K" and x.var("2.02") and x.ts:
            t, aksam = edgar.yerel(x.ts), edgar.aksam(x.ts)
            g = tr.ymd(t)
            out.append({"d": g, "k": "B", "t": ("Sonuçlarını açıkladı, kapanıştan sonra" if aksam else "Sonuçlarını açıkladı, açılıştan önce" if (t.hour, t.minute) < (9, 30) else "Sonuçlarını açıkladı, seans içinde") + _tepki(d, c, (bisect_right if aksam else bisect_left)(d, g))})
    return out


def _endeks(code: str) -> List[dict]:
    """Borsa İstanbul'un, hissenin adını andığı endeks değişikliği duyuruları ve kaydın tutulduğu günden bu yana BIST 30, 50, 100'e giriş çıkış."""
    out = []
    for x in mdb.rows("SELECT k.idx,k.d,k.subject,k.summary FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.subject IN ('Endeks Şirketlerinde Değişiklik','BIST Pay Endeksleri')", code):
        s = x["summary"] or ""
        if "Geri Alım" in s:                                   # her ay değişir, geri alım yapan şirketlerin listesidir
            continue
        ne = "BIST Temettü endekslerinde" if "Temettü" in s else "BIST Katılım endekslerinde" if "Katılım" in s else "BIST pay endekslerinde" if x["subject"] == "BIST Pay Endeksleri" else "Bir endekste"
        out.append({"d": x["d"], "k": "E", "t": f"{ne} değişiklik duyurusu; bu hisse de geçiyor", "cmd": f"KAP {x['idx']}"})
    for i, d0, d1, ilk in mdb.tuples("SELECT m.idx,m.d0,m.d1,(SELECT MIN(d0) FROM members WHERE idx=m.idx) FROM members m WHERE m.code=? AND m.idx IN ('XU030','XU050','XU100')", code):
        ad = f"BIST {int(i[2:])}"
        if d0 > ilk:
            out.append({"d": d0, "k": "E", "t": f"{ad} endeksine girdi", "cmd": f"{i} DES"})
        if d1:
            out.append({"d": d1, "k": "E", "t": f"{ad} endeksinden çıktı", "cmd": f"{i} DES"})
    return out


def _neden(sym: str, g: int) -> Dict[str, str]:
    """Sert günde açılacak ekran. Yalnız NEDEN'in kabul ettiği türde; BIST endeksinde günün özeti."""
    f = REG.get("NEDEN")
    k = sym.partition(":")[0]
    if f and k in (*(f.kinds or ()), *(f.opt or ())):
        return dict(cmd=f"{sym} NEDEN d={g}")
    return dict(cmd=f"GUN {g % 100:02d}.{g // 100 % 100:02d}.{g // 10000}") if k == "IDX" and "GUN" in REG else {}


def hep(r: Optional[dict], a: int, z: int) -> List[dict]:
    """Grafiğin a–z günleri arasındaki olaylar, eskiden yeniye."""
    if not r or r["kind"] not in (*inst.STOCKS, "IDX", "ETF"):
        return []
    sym, hisse = r["sym"], r["kind"] in inst.STOCKS
    h = bars.hist(sym, tr.ymd(tr.to_date(a) - dt.timedelta(days=130)), adj="all", fresh=False)          # ölçünün geçmişi grafikten önce başlar
    q = [(d, x) for d, x in zip(h["d"], h["c"]) if x]
    d, c = [x for x, _ in q], [x for _, x in q]
    if len(d) < 2:
        return []
    out: List[dict] = []
    if r["kind"] in inst.FOREIGN:
        out += [dict(e, cmd=f"{sym} DVD") for e in world_events(r, [a, z])]
    elif r["kind"] == "EQ":
        out += [{"d": e["d"], "k": "T" if e["typ"] == "TEMETTU" else "S", "t": ca.text(e), "cmd": f"{sym} DVD"} for e in ca.events(r["code"])] + _endeks(r["code"])
    if hisse:
        out += [dict(e, cmd=f"{sym} ERN") for e in _bilanco(r, d, c)]
    for g, x, k in sert(d, c):
        out.append(dict({"d": g, "k": "X", "y": 1 if x > 0 else -1, "t": f"{tr.pct(x, 2, True)}, kendi olağan günlük hareketinin {tr.fmt(abs(k), 1)} katı"}, **_neden(sym, g)))
    return sorted((e for e in out if a <= e["d"] <= z), key=lambda e: (e["d"], TURLER.index(e["k"])))


def blok(r: Optional[dict], a: int, z: int) -> Optional[dict]:
    """U.line(olay=…) ve GP için: olaylar ve kullanıcının kapattığı türler. Hesap grafiği düşürmez."""
    try:
        v = hep(r, a, z)
    except (UserError, FetchError):
        return None
    return {"v": v, "kapali": settings.load("gr.olay", [])} if v else None


@action("olaytur")
def olaytur(b):
    """Grafikte hangi tür olayların kapalı olduğu; bütün grafiklerde geçer."""
    v = b.get("kapali")
    if not isinstance(v, list) or any(x not in TURLER for x in v):
        raise UserError("Olay türü tanınmadı")
    settings.put("gr.olay", sorted(set(v)))
    return {"ok": True}

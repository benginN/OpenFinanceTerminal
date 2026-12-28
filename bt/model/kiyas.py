"""Hissenin kıyası: BIST'te BIST 100, yabancı hissede kendi borsasının ana endeksi (config/borsalar.csv).

Endeksin geçmişi hiçbir kaynakta yoksa (Kuveyt, Şili, Arjantin, Endonezya) borsanın en büyük 150 şirketinin piyasa değeri ağırlıklı, bir yıllık
ortalaması kullanılır ve ekranda söylenir. Göreli güç, beta, oynaklık, getiri tablosu ve strateji testi aynı seriyi buradan alır.
"""
from __future__ import annotations

import datetime as dt
from typing import List, NamedTuple, Optional, Tuple

from ..core import cache, cal, saat as S
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.log import log
from . import bars, borsa, expr, inst, yurtdisi
from .borsa import Borsa

XU = "IDX:XU100"
EN_AZ = 175                       # son bir yılda bundan az kaydı olan endeks yok sayılır; yurtdisi.bench de aynı ölçüyle (günlerin %70'i) seçer


class Kiyas(NamedTuple):
    sym: str                      # W:DAX; kendi ortalamamızda boş
    name: str                     # DAX, Kuveyt ortalaması
    d: List[int]
    c: List[float]
    day0: int                     # günlük kaydın ilk günü; öncesi haftalıktır
    note: str                     # endeksin yerine ortalama kullanıldıysa ekrana yazılacak açıklama

    @property
    def own(self) -> bool:
        return not self.sym

    @property
    def tip(self) -> str:
        """Göreli getiri sütununun ipucu."""
        return self.note or (f"{self.name} temettüyü içeren bir endekstir; hissenin getirisi yalnız fiyattır" if inst.gross(self.sym) else "")

    @property
    def to(self) -> str:
        """XU100'e göre, DAX endeksine göre, Kuveyt ortalamasına göre"""
        return "XU100'e göre" if self.sym == XU else f"{self.name}na göre" if self.own else f"{self.name} endeksine göre"


def index(r: Optional[dict]) -> str:
    """Kıyas endeksi. Yabancı borsanın tanımlı endeksi yoksa boş."""
    if (r or {}).get("kind") not in inst.FOREIGN:
        return XU
    b = borsa.of(r)
    return b.idx if b else ""


def short(sym: str) -> str:
    """Endeksin ülkesiz adı: Almanya DAX → DAX, Japonya Nikkei 225 → Nikkei 225"""
    r = inst.get(sym) or {}
    n, b = r.get("name") or sym.partition(":")[2], borsa.by_index(sym)
    k = n[len(b.country):].strip() if b and n.startswith(b.country) else n
    return k if len(k) > 1 else f"{n} endeksi"


def name(r: Optional[dict]) -> str:
    """Seriyi okumadan kıyasın adı; tanımlı endeksi olmayan borsada ortalamanınki."""
    s = index(r)
    b = borsa.of(r)
    return short(s) if s else average_name(b) if b else ""


def average_name(b: Borsa) -> str:
    return f"{b.country} borsasının ortalaması"


def average_note(b: Borsa) -> str:
    return "Ölçüt, borsanın en büyük 150 şirketinin piyasa değeri ağırlıklı ortalamasıdır ve son bir yılı kapsar" + ("." if b.idx and _enough(bars.hist(b.idx, fresh=False)["d"]) else f": {b.country} ana endeksinin geçmişi kaynaklarda yok.")


def average(b: Borsa) -> Tuple[List[int], List[float]]:
    """Borsanın kendi ortalaması, bir yıl, 100'den başlar."""
    x = cache.read("wavg:" + b.id)
    v = (x[0]["d"], x[0]["v"]) if x and x[0].get("own") else None
    if not v:
        day = mdb.val("SELECT MAX(d) FROM wsnap WHERE m=?", b.id, default=0)
        try:
            v = cache.keep("kiyas:" + b.id, str(day), lambda: yurtdisi.average(b.id), 86400, "Hesaplandı", 6)
        except (FetchError, UserError) as e:
            log.info("%s ortalaması hesaplanamadı: %s", b.country, e)
            return [], []
    q = [(d, c) for d, c in zip(*v) if c is not None]
    return [d for d, _ in q], [c for _, c in q]


def _enough(d: List[int]) -> bool:
    return len(d) >= EN_AZ and d[-EN_AZ] >= d[-1] - 10000


def of(r: Optional[dict], start: int = 0, ccy: str = "", weekly: bool = False, fresh: bool = True) -> Optional[Kiyas]:
    """Hissenin kıyas serisi; hiçbiri yoksa None. weekly: günlük kayıttan eskisi haftalık kapanışlarla tamamlanır."""
    s, b = index(r), borsa.of(r)
    if s:
        try:
            h = bars.hist(s, 0, ccy=ccy, fresh=fresh)
        except (FetchError, UserError) as e:
            log.info("%s geçmişi okunamadı: %s", s, e)
            h = {"d": [], "c": []}
        if _enough(h["d"]) or s == XU:
            first = h["d"][0] if h["d"] else 0
            if weekly and not ccy and first > start:
                h = bars.long_hist(s, start)[0]
            q = [(d, c) for d, c in zip(h["d"], h["c"]) if c and d >= start]
            return Kiyas(s, short(s), [d for d, _ in q], [c for _, c in q], first, "") if q else None
    if not b or b.id == "TR":
        return None
    d, c = average(b)
    if len(d) < 60:
        return None
    try:
        d, c = bars.recast(d, c, b.ccy, ccy)
    except (FetchError, UserError):
        return None
    q = [(x, y) for x, y in zip(d, c) if x >= start]
    return Kiyas("", average_name(b), [x for x, _ in q], [y for _, y in q], d[0] if d else 0,
                 average_note(b)) if q else None


# --- kapanış saati --------------------------------------------------------------------------------------------------
LOCAL = ("EQ", "IDX", "ETF", "FON", "FUT", "OPT")            # İstanbul'da kapanan fiyatlar
_BOLGE = {"Avrupa": "DE", "Asya": "HK"}                      # tek borsaya bağlanmayan endeksler (Euro Stoxx, MSCI): bölgenin büyük borsası


def closing(sym: str) -> Tuple[str, float]:
    """Günlük kapanışın yeri ve İstanbul saati (24'ü aşan saat ertesi güne taşar). İki serinin aynı günkü getirisi ne kadar örtüşüyor, buradan bilinir."""
    if expr.is_expr(sym):
        ss = [closing(s) for s in (inst.find(x) for x in expr.symbols(expr.parse(sym))) for s in ([s["sym"]] if s else [])]
        return next((x for x in ss if x[0] == "Borsa İstanbul"), ss[0] if ss else ("Borsa İstanbul", 18.0))
    k, _, code = sym.partition(":")
    if k in LOCAL:
        return "Borsa İstanbul", 18.0
    r = inst.get(sym) or {}
    b = borsa.get(code) if k == "ORT" else borsa.of(r) or borsa.by_index(sym) or (borsa.get(_BOLGE.get(r.get("grp") or "", "US")) if k == "W" else borsa.get({"UK": "GB"}.get(code[:2], code[:2])) if k == "RT" else None)
    if b:
        t = cal.now()
        for i in range(7):
            ss_ = borsa.sessions(b, (t - dt.timedelta(days=i)).date())
            if ss_:
                x = ss_[-1][1].astimezone(cal.TZ)
                return b.country, x.hour + x.minute / 60 + (24 if x.hour < 6 else 0)
    return ("Kripto", 27.0) if k == "CRY" else ("New York döviz kapanışı", 25.0)


def late(*syms: str) -> bool:
    """Aynı günün getirileri örtüşmüyor mu: bir kısmı İstanbul'da ötekiler başka yerde kapanıyor ya da kapanışlar arasında iki buçuk saatten çok var."""
    q = [closing(s) for s in syms]
    ist, hs = {p == "Borsa İstanbul" for p, _ in q}, [h for _, h in q]
    return len(ist) > 1 or bool(hs) and max(hs) - min(hs) > 2.5


def late_text(*syms: str) -> str:
    q = {("Döviz, emtia" if k.startswith("New York") else k): h for k, h in (closing(s) for s in syms)}
    f = lambda h: S.bugun(h).replace(":", ".")
    return ("Kapanış saatleri farklı (" + S.yer() + " saatiyle " + ", ".join(f"{k} {f(h)}" for k, h in sorted(q.items(), key=lambda t: t[1])) + "): aynı günün getirileri tam örtüşmez ve günlük sıklıkta bağ olduğundan zayıf görünür. Haftalık sıklık daha doğrudur.")

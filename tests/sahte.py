"""Dünya borsaları testlerinin ortak parçaları: durdurulmuş saat, temiz tablolar, sahte CNBC ve Yahoo.

Sahte kaynaklar gerçeği gibi davranır: tanımadığı kodu yanıtta vermez, hiçbirini tanımıyorsa 404 verir. Neyin sorulduğu `soru`da birikir.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import unittest
from typing import Dict, List, Optional
from unittest import mock

from bt.core import cal, db, errors, kaynak, req, tr
from bt.core.db import mdb
from bt.core.errors import FetchError
from bt.model import borsa, inst, market, yurtdisi
from bt.sources import Vekil, cnbc, yahoo

db.init()
UTC = dt.timezone.utc


def an(s: str) -> float:
    """"2026-12-24 21:30" (UTC) → unix saniye"""
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC).timestamp()


def temiz() -> None:
    """Dünya katmanının bütün tabloları ve bellekteki kopyaları."""
    for t in ("quotes", "wser", "wsnap", "wprof", "wfin", "wca", "wbars"):
        mdb.ex(f"DELETE FROM {t}")
    mdb.ex("DELETE FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind IN ('US','INT','W','FX'))")
    mdb.ex("DELETE FROM inst WHERE kind IN ('US','INT')")
    mdb.ex("DELETE FROM kv WHERE k LIKE 'w%:%' OR k LIKE 'elle:%' OR k LIKE 'hist:%' OR k IN ('gics','dizin','wpay')")
    inst.load_world()
    yurtdisi._snap.clear()
    yurtdisi._ver.clear()
    yurtdisi._all = yurtdisi._true = None
    market.clear()
    req.forget()


def hisse(m: str, code: str, ad: str = "", sz: int = 4, **kw) -> dict:
    """Dizine bir hisse ekler. kw: sektor, grp, ccy; kalanı meta'ya (dup, ind, ctry)."""
    us = m == "US"
    r = {"kind": "US" if us else "INT", "code": code, "name": ad or code + " Şirketi", "ccy": kw.pop("ccy", borsa.need(m).ccy), "grp": kw.pop("grp", yurtdisi.US if us else m), "sector": kw.pop("sektor", None)}
    inst.upsert([dict(r, meta=dict({"sz": sz}, **kw))])
    return inst.need(f"{r['kind']}:{code}")


def kot(r: dict, px: Optional[float], prev: Optional[float] = None, ld: int = 20261224, src: str = "CNBC", fetched: Optional[float] = None, ts: Optional[float] = None, vol: Optional[float] = None, delay: int = 15, **ex) -> None:
    """Depoya kotasyon yazar; ex: mcap, pe, dy, y_high…"""
    ts = ts or an(f"{ld // 10000}-{ld // 100 % 100:02d}-{ld % 100:02d} 21:00")
    mdb.ex("INSERT OR REPLACE INTO quotes(sym,px,prev,vol,val,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,?,?,?)", r["sym"], px, prev, vol, vol * px if vol and px else None, ts, fetched or ts + 3600, src, delay, json.dumps(dict(ex, ld=ld)))


def oku(r: dict) -> Optional[dict]:
    q = mdb.row("SELECT * FROM quotes WHERE sym=?", r["sym"])
    return dict(q, extra=json.loads(q["extra"])) if q else None


def seri(r: dict, by: Dict[int, float], at: Optional[float] = 1.0, cn: Optional[int] = 1, yh: Optional[int] = None) -> None:
    """Hissenin bir yıllık kapanışlarını yazar: {gün: kapanış}"""
    d, c = yurtdisi._pack(sorted(by), [by[k] for k in sorted(by)]) if by else (None, None)
    mdb.ex("INSERT OR REPLACE INTO wser(inst,m,d,c,at,cn,yh) VALUES(?,?,?,?,?,?,?)", r["id"], borsa.of(r).id, d, c, at, cn, yh)


def gunler(son: int, n: int) -> List[int]:
    """son dahil geriye doğru n hafta içi gün, eskiden yeniye"""
    d, out = tr.to_date(son), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(tr.ymd(d))
        d -= dt.timedelta(days=1)
    return out[::-1]


class Saat:
    """Testin gördüğü an. Akmaz; yalnız `kur` ile değişir."""

    def __init__(self, s: str):
        self.kur(s)

    def kur(self, s: str) -> None:
        self.t = an(s)

    def yamalar(self) -> list:
        return [mock.patch("time.time", lambda: self.t), mock.patch.object(cal, "now", lambda: dt.datetime.fromtimestamp(self.t, cal.TZ))]


class Cnbc:
    ALAN = ("name", "prev", "o", "h", "l", "chg", "pct", "vol", "typ", "exch", "state", "y_high", "y_low", "expiry", "oi", "settle", "settle_d", "coupon", "maturity", "bond_px", "mcap", "pe", "fpe", "eps", "feps", "beta", "div", "dy", "rev", "roe", "margin", "gross",
            "de", "psr", "pb", "ev", "shares", "ebitda", "avg_vol", "ext")

    def __init__(self):
        self.q: Dict[str, dict] = {}
        self.mum: Dict[str, List[tuple]] = {}
        self.soru: List[List[str]] = []
        self.hata: Dict[str, Exception] = {}                 # bu kod sorulursa bütün parti hata verir
        self.bos: set = set()                                # bu kod sorulursa bütün partiye boş liste döner
        self._l = threading.Lock()

    def koy(self, cs: str, px: Optional[float], prev: Optional[float] = None, ccy: str = "EUR", ld: int = 20261224, **kw) -> None:
        self.q[cs] = dict({k: None for k in self.ALAN}, cs=cs, px=px, prev=prev, ccy=ccy, ld=ld, ts=kw.pop("ts", an(f"{ld // 10000}-{ld // 100 % 100:02d}-{ld % 100:02d} 16:30")), delay=15, **kw)

    def quotes(self, symbols: List[str]) -> List[dict]:
        with self._l:
            self.soru.append(list(symbols))
        for s in symbols:
            if s in self.hata:
                raise self.hata[s]
        return [] if self.bos & set(symbols) else [dict(self.q[s]) for s in symbols if s in self.q]

    def chart(self, symbol: str, rng: str) -> List[dict]:
        with self._l:
            self.soru.append([symbol, rng])
        if symbol in self.hata:
            raise self.hata[symbol]
        if symbol not in self.mum:
            raise FetchError(errors.NOTFOUND, symbol)
        return [{"t": int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} 12:00")), "d": d, "o": c, "h": c, "l": c, "c": c, "v": None} for d, c in self.mum[symbol]]

    def kodlar(self) -> List[str]:
        return sorted(x for p in self.soru for x in p)


class Yahoo:
    def __init__(self):
        self.s: Dict[str, dict] = {}
        self.g: Dict[str, dict] = {}
        self.m: Dict[str, dict] = {}
        self.soru: List[List[str]] = []
        self.aralik: List[str] = []
        self.hata: Dict[str, Exception] = {}

    def koy(self, kod: str, by: Dict[int, float], saat: str = "12:00", prev: Optional[float] = None) -> None:
        """Kapanışlar kaynağın biriminde (Londra'da peni) ve UTC saatiyle."""
        self.s[kod] = {"t": [int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} {saat}")) for d in sorted(by)], "c": [by[d] for d in sorted(by)], "prev": prev}

    def _sor(self, kodlar: List[str], rng: str = "") -> None:
        self.soru.append(list(kodlar))
        self.aralik.append(rng)
        for k in kodlar:
            if k in self.hata:
                raise self.hata[k]

    def spark(self, symbols: List[str], rng: str = "1y", iv: str = "1d") -> Dict[str, dict]:
        self._sor(symbols, rng)
        out = {y: {"t": list(self.s[y]["t"]), "c": list(self.s[y]["c"]), "prev": self.s[y]["prev"]} for y in symbols if y in self.s}
        if not out:
            raise FetchError(errors.NOTFOUND)
        return out

    def chart(self, symbol: str, rng: str = "5y", iv: str = "1d") -> dict:
        self._sor([symbol], rng)
        v = self.g.get((symbol, rng)) or self.g.get(symbol)                       # aralığa göre ayrı yanıt da konabilir
        if v is None:
            raise FetchError(errors.NOTFOUND, symbol)
        return v

    def mum(self, by: Dict[int, tuple], off: int = 3600, saat: str = "08:00", ccy: str = "EUR", px: Optional[float] = None, ts: str = "", prev: Optional[float] = None, div=(), split=(), **meta) -> dict:
        """chart yanıtı. by: {gün: kapanış ya da (a, y, d, k, hacim)}, ana parayla; div ve split: [(gün, değer)]. Mumun saati seans açılışıdır (UTC); olaylarınki yerel 09.00."""
        t = lambda d, saat=saat: int(an(f"{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d} {saat}"))
        olay = lambda d: t(d, "09:00") - off
        q = [(d, x if isinstance(x, tuple) else (x, x, x, x, None)) for d, x in sorted(by.items())]
        return {"meta": dict({"ccy": ccy, "px": px if px is not None else q[-1][1][3] if q else None, "ts": int(an(ts)) if ts else t(q[-1][0]) if q else None, "off": off, "prev": prev, "y_high": None, "y_low": None, "vol": None}, **meta),
                "bars": [dict(zip("ohlcv", x), t=t(d)) for d, x in q], "div": [(olay(d), v) for d, v in div], "split": [(olay(d), v) for d, v in split]}

    def statements(self, symbol: str, types: List[str]) -> Dict[str, List[tuple]]:
        self._sor([symbol])
        if symbol not in self.m:
            raise FetchError(errors.NOTFOUND, symbol)
        return self.m[symbol]

    def kodlar(self) -> List[str]:
        return sorted(x for p in self.soru for x in p)


def bagli(t: unittest.TestCase) -> None:
    """Testin kendi sahte kaynağı var: bağlantı dosyası bu pakette olmasa da (config/kaynaklar.csv, "ayri:") kaynak var sayılır."""
    p = mock.patch.object(kaynak, "_dosya_var", lambda ad: True)
    p.start()
    t.addCleanup(p.stop)


def gerek(*ad: str):
    """Kaynağın gerçek yanıtını çözen testler: bağlantı dosyası bu pakette yoksa atlanır."""
    return unittest.skipUnless(all(kaynak.var(a) for a in ad), "bu sitenin bağlantısı bu pakette yok")


class Dunya(unittest.TestCase):
    """Her test boş dünya tablolarıyla ve sahte kaynaklarla başlar. Saat: 24 Aralık 2026 perşembe, New York kapanışından bir saat sonra."""
    SAAT = "2026-12-24 22:00"

    def setUp(self):
        bagli(self)
        temiz()
        self.saat, self.cn, self.yh = Saat(self.SAAT), Cnbc(), Yahoo()
        for p in self.saat.yamalar() + [mock.patch.object(cnbc, "quotes", self.cn.quotes), mock.patch.object(cnbc, "chart", self.cn.chart), mock.patch.object(yahoo, "spark", self.yh.spark), mock.patch.object(yahoo, "chart", self.yh.chart),
                                        mock.patch.object(yahoo, "statements", self.yh.statements)] + ([mock.patch.object(yahoo, "restore", lambda v: v)] if isinstance(yahoo, Vekil) else []):
            p.start()
            self.addCleanup(p.stop)

    @classmethod
    def tearDownClass(cls):
        temiz()

    def yakin(self, a, b, msg=None):
        """Kapanışlar 32 bitlik sayıyla saklanır: altı basamak yeter."""
        if b is None or a is None:
            self.assertEqual(a, b, msg)
        else:
            self.assertAlmostEqual(a, b, delta=max(1e-9, abs(b) * 2e-6), msg=msg)

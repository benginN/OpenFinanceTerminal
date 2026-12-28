"""Mali tablolar. Kaynak yıl başından bugüne birikimli rakam verir; çeyrek ve son 12 ay burada kurulur.

Enflasyon muhasebesi (TMS 29) uygulayan şirkette her rakamın bir "para tarihi" vardır. Kaynak bir dönemi
en son hangi raporda görünüyorsa o raporun parasıyla verir:
  gelir ve nakit: ertesi yılın aynı dönemi yayımlandıysa onun parası; yıl sonu ise eldeki en yeni raporun parası
  bilanço: yıl sonu rakamı ertesi yılın en yeni raporunun parası; ara dönem kendi parası
Farklı paradaki iki rakam TÜFE oranıyla aynı paraya getirilmeden toplanmaz ve kıyaslanmaz.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

from ..core import bus, cache, cal, errors, tr
from ..core.db import background, mdb
from ..core.errors import FetchError, UserError
from ..core.log import log
from ..sources import isy
from . import bars, fin_tpl as tpl, inst, series

TMS = "kap:tms"         # KAP raporlarından okunan enflasyon muhasebesi durumu
FIRST = 202303          # enflasyon düzeltmeli ilk ara dönem (karşılaştırma sütunu olarak); yıl sonu 202212
VIEWS = {"q": "Çeyreklik", "ttm": "Son 12 ay", "y": "Yıllık", "ytd": "Birikimli"}
MODES = {"reel": "Bugünkü TL", "tl": "Raporlanan TL", "usd": "Dolar"}
_locks: Dict[str, threading.Lock] = {}
_g = threading.Lock()
_mem: Dict[str, tuple] = {}


def back(p: int, q: int = 1) -> int:
    """q çeyrek önceki dönem."""
    n = p // 100 * 4 + (p % 100) // 3 - 1 - q
    return n // 4 * 100 + (n % 4 + 1) * 3


def shift(ym: int, m: int) -> int:
    n = ym // 100 * 12 + ym % 100 - 1 + m
    return n // 12 * 100 + n % 12 + 1


def label(p: int) -> str:
    return f"{p // 100}/{p % 100:02d}"


def newest_quarter() -> int:
    """Bitmiş son çeyrek."""
    d = cal.date()
    m = (d.month - 1) // 3 * 3
    return d.year * 100 + m if m else (d.year - 1) * 100 + 12


# --- kaynaktan depoya ------------------------------------------------------------------------
def guess_group(code: str) -> List[str]:
    r = inst.get("EQ:" + code) or {}
    s, nm = r.get("sector") or "", tr.fold(f"{r.get('name') or ''} {(r.get('meta') or {}).get('title') or ''}")
    if "ankacılık" in s or re.search(r"\bbank(asi|a)?\b|bankasi", nm):
        first = "UFRS"
    elif "Sigorta" in s or "sigorta" in nm or "emeklilik" in nm:
        first = "UFRS_K"
    elif "kiralama" in s or re.search(r"faktoring|finansal kiralama|leasing|varlik yonetim|finansman a", nm):
        first = "XI_29K"
    else:
        first = "XI_29"
    ask = list(tpl.ASK.get(first, (first,)))
    return ask + [g for g in ("XI_29", "XI_29K", "UFRS", "UFRS_K") if g not in ask]


def refresh(code: str, quarters: int = 8) -> dict:
    """Son `quarters` çeyreği indirir. Bütün parçalar gelmeden hiçbir şey yazılmaz; yarım güncelleme para tarihlerini karıştırır."""
    st = mdb.row("SELECT * FROM fin_state WHERE code=?", code) or {}
    now = time.time()
    top = newest_quarter()
    ps = [back(top, i) for i in range(quarters)]
    parts = [[(p // 100, p % 100) for p in ps[i:i + 4]] for i in range(0, len(ps), 4)]
    groups = list(tpl.ASK.get(st["grp"], (st["grp"],))) if st.get("grp") else guess_group(code)
    try:
        first, items, ask = {}, [], ""
        for g in groups:
            first, items = isy.financials(code, g, parts[0])
            if first:
                ask = g
                break
        if not first and len(parts) > 1:              # yeni halka arz ya da uzun süredir rapor vermeyen
            for g in groups[:2]:
                first, items = isy.financials(code, g, parts[1])
                if first:
                    ask = g
                    break
        if not first:
            raise FetchError(errors.EMPTY, code, source="İş Yatırım")
        grp, fix = tpl.shape(ask, items)
        data = {p: fix(v) for p, v in first.items()}
        with ThreadPoolExecutor(2, thread_name_prefix="fin") as ex:
            for q, _ in ex.map(lambda p: isy.financials(code, ask, p), parts[1:]):
                data.update((p, fix(v)) for p, v in q.items())
    except errors.Offline:
        raise                                         # kaynağa hiç sorulmadı; deneme sayılmaz
    except FetchError as e:
        mdb.ex("""INSERT INTO fin_state(code,grp,last_try,err,stale) VALUES(?,?,?,?,1) ON CONFLICT(code) DO UPDATE SET last_try=excluded.last_try, err=excluded.err""", code, st.get("grp"), now, e.message())
        raise
    if not mdb.val("SELECT 1 FROM fin_items WHERE grp=? LIMIT 1", grp):
        mdb.many("INSERT OR REPLACE INTO fin_items(grp,item,ord,tr,en) VALUES(?,?,?,?,?)", [(grp, k, i, a, b) for i, (k, a, b) in enumerate(items)])
    with mdb.tx() as c:
        for p, v in data.items():
            v = {k: x for k, x in v.items() if x}
            c.execute("INSERT OR REPLACE INTO fin(code,period,grp,n,data,fetched) VALUES(?,?,?,?,?,?)", (code, p, grp, len(v), json.dumps(v, separators=(",", ":")), now))
        c.execute("""INSERT INTO fin_state(code,grp,last_try,last_ok,last_period,first_period,err,stale) VALUES(?,?,?,?,?,?,NULL,0) ON CONFLICT(code) DO UPDATE SET
                     grp=excluded.grp, last_try=excluded.last_try, last_ok=excluded.last_ok, last_period=excluded.last_period, first_period=MIN(COALESCE(first_period,999999),excluded.first_period), err=NULL, stale=0""",
                  (code, grp, now, now, max(data), ps[-1]))
    with _g:
        _mem.pop(code, None)
    return {"grp": grp, "periods": len(data), "last": max(data)}


_later: set = set()
_failed: Dict[str, float] = {}
_slots = threading.Semaphore(2)


def pending(code: str) -> bool:
    """Bu şirketin tabloları şu an arka planda indiriliyor mu?"""
    return inst.main_class(code) in _later


def _background(code: str, quarters: int) -> None:
    """Olmayan iş 150 saniye geçmeden yinelenmez: bitiş haberiyle yenilenen ekran onu hemen yeniden başlatır, kaynak yanıt vermedikçe döngü sürerdi."""
    with _g:
        if code in _later or time.time() - _failed.get(code, 0) < 150:
            return
        _later.add(code)
    last = lambda: mdb.val("SELECT last_ok FROM fin_state WHERE code=?", code)

    def go():
        background()
        ok = False
        try:
            was = last()
            with _slots:
                ensure(code, quarters, True)
            ok = last() != was
        except Exception as e:
            log.info("%s tabloları arka planda indirilemedi: %s", code, e)
        finally:
            with _g:
                _failed[code] = 0 if ok else time.time()
                _later.discard(code)
        for c in inst.classes(code):                     # iş bitti sayıldıktan sonra: ekran “indiriliyor” notunu kaldırabilsin
            bus.publish("fin", {"code": c})
    threading.Thread(target=go, daemon=True, name="mali-" + code).start()


def ensure(code: str, quarters: int = 8, wait: Optional[bool] = None) -> None:
    """Tablo yoksa, eskiyse ya da daha derin geçmiş isteniyorsa indirir.
    wait=None: eldeki tablo iş görüyorsa beklemez, eksiği arka planda indirir; bitince "fin" olayı yayımlanır ve açık ekran yenilenir."""
    code = inst.main_class(code)
    st = mdb.row("SELECT * FROM fin_state WHERE code=?", code)
    age = time.time() - ((st or {}).get("last_ok") or 0)
    want = back(newest_quarter(), quarters - 1)
    deep = bool(st and st["last_ok"] and (st["first_period"] or 999999) > want)
    if st and st["last_ok"] and not deep and not st["stale"] and age < 30 * 86400:
        return
    if st and not st["last_ok"] and time.time() - (st["last_try"] or 0) < 6 * 3600 and quarters <= 8:
        return
    if wait is None and st and st["last_ok"] and mdb.val("SELECT COUNT(*) FROM fin WHERE code=?", code, default=0) >= 4:
        return _background(code, quarters)
    with _g:
        lk = _locks.setdefault(code, threading.Lock())
    with lk:
        s2 = mdb.row("SELECT * FROM fin_state WHERE code=?", code)
        if s2 and s2["last_ok"] and s2["last_ok"] != (st or {}).get("last_ok") and (s2["first_period"] or 999999) <= want:
            return
        n = quarters
        if st and st["first_period"]:                    # var olan derinlik korunur: para tarihleri birlikte yenilenmeli
            top = newest_quarter()
            while n < 60 and back(top, n - 1) > st["first_period"]:
                n += 1
        try:
            refresh(code, n)
        except FetchError as e:
            if not (st and st["last_ok"]):
                raise
            log.info("%s mali tablosu yenilenemedi, eldeki kullanılıyor: %s", code, e)


# --- hesap ------------------------------------------------------------------------------------------
_TERM = re.compile(r"([+-]?)([A-Z0-9]+)")


def terms(e: str) -> List[Tuple[int, str]]:
    return [(-1 if s == "-" else 1, k) for s, k in _TERM.findall(e)]


PER_SHARE = {"XI_29": ("3ZD", "3ZE", "3ZF", "3ZG"), "UFRS": ("3ZC",), "XI_29K": ("A3ZA",)}
# Dönem kârının gelir tablosundaki ve bilançodaki yeri. İkisi aynı rapordan gelir; oranları gelir tablosunun hangi ayın parasıyla yazıldığını ele verir.
PROFIT = {"XI_29": ("3Z", "2OCF"), "UFRS": ("3ZA", "2OV"), "UFRS_K": ("3Z", "2MEZA"), "XI_29K": ("3Z", "A2ODB")}
NOMINAL = ("2OA", "2MEA")          # ödenmiş sermaye enflasyonla taşınmaz; düzeltme farkı ayrı kalemdir
OFFS = (0, 5, 3, 6, 9, 1, 2, 4, 7, 8, 10, 11)
_BS = re.compile(r"A?[12]")


def _whole(code: str) -> float:
    """Kaynak, birden çok pay grubu işlem gören şirketin tablosunu grupların sermaye payına böler: KRDMD'nin tablosu Kardemir'in %68'idir.
    Şirketin bütününe çevirmek için çarpılacak sayı."""
    cs = inst.classes(code)
    if len(cs) < 2:
        return 1.0
    cap = [x or 0 for x in mdb.col("SELECT json_extract(extra,'$.capital') FROM quotes WHERE sym IN (%s)" % ",".join("?" * len(cs)), *["EQ:" + c for c in cs])]
    own = mdb.val("SELECT json_extract(extra,'$.capital') FROM quotes WHERE sym=?", "EQ:" + code)
    return sum(cap) / own if own and own >= 1 else 1.0


class Fin:
    """Bir şirketin mali tabloları."""

    def __init__(self, code: str):
        self.code = code
        rs = mdb.tuples("SELECT period,grp,data,fetched FROM fin WHERE code=? ORDER BY period", code)
        if not rs:
            raise UserError(f"{code} için mali tablo yok", 404)
        self.grp = rs[-1][1]
        self.data: Dict[int, Dict[str, float]] = {r[0]: json.loads(r[2]) for r in rs if r[1] == self.grp}
        self.fetched = max(r[3] for r in rs)
        self.periods = sorted(self.data)
        self.last = self.periods[-1]
        self.F, self.S = tpl.FLOW[self.grp], tpl.STOCK[self.grp]
        self.name = tpl.NAMES[self.grp]
        self.odd: List[str] = []    # kaynağın bu şirketteki hataları ve ne yapıldığı
        self._units()
        k = _whole(code)
        if abs(k - 1) > 1e-9:
            skip = PER_SHARE.get(self.grp, ())
            self.data = {p: {i: x if i in skip else x * k for i, x in v.items()} for p, v in self.data.items()}
        self._cpi: Dict[int, Optional[float]] = {}
        self._fx: Dict[tuple, Optional[float]] = {}
        self.off = 0                # mali yılın takvim yılından kayması (ay)
        self.proof = self.grp != "XI_29"        # TMS 29 uygulanıp uygulanmadığı tablolardan kesin anlaşılıyor mu
        self.moved: Dict[int, int] = {}      # kaynağın başka bir ayın parasıyla verdiği, burada düzeltilen dönemler
        self.tms, self.tms_sure = self._detect()
        self.undone: Dict[int, float] = {}
        if self.grp == "XI_29" and not self.tms:
            self._year_ends()
        self._dates()
        self._profits()

    def _units(self) -> None:
        """Kaynağın bin TL olarak bıraktığı dönemler TL'ye çevrilir: yurt içi/dışı satış satırları ve bilançonun tamamı."""
        if self.grp == "XI_29":
            for v in self.data.values():
                x, y = v.get("4BC", 0) + v.get("4BD", 0), v.get("3C", 0)
                if x > 0 and y > 0 and 0.4 < x * 1000 / y < 1.3:
                    v.update({k: v[k] * 1000 for k in ("4BC", "4BD") if k in v})
        a = {p: sum(s * v.get(t, 0) for s, t in terms(self.S["tot_a"])) for p, v in self.data.items()}
        ps = [p for p in self.periods if a[p] > 0]
        for i, p in enumerate(ps):
            near = sorted(a[q] for q in ps[max(0, i - 2):i + 3] if q != p)
            if len(near) >= 2 and 0.0002 < a[p] / near[len(near) // 2] < 0.005:
                self.data[p] = {k: x * 1000 if _BS.match(k) else x for k, x in self.data[p].items()}

    # -- para tarihi --
    def real(self, p: int) -> int:
        """Dönemin bittiği ay."""
        return shift(p, self.off) if self.off else p

    def cpi(self, ym: int) -> Optional[float]:
        if ym not in self._cpi:
            self._cpi[ym] = series.cpi_at(ym)
        return self._cpi[ym]

    def _pw(self, p: int, stock: bool) -> int:
        """Rakamın para tarihi (dönem cinsinden)."""
        y, m = divmod(p, 100)
        if stock and m != 12:
            return p
        if p + 100 in self.data:
            return p + 100
        if m == 12:
            later = [q for q in self.periods if q // 100 == y + 1]
            if later:
                return later[-1]
        return p

    def adjusted(self, p: int) -> bool:
        return self.tms and p >= (202212 if p % 100 == 12 else FIRST)

    def power(self, p: int, stock: bool = False) -> int:
        """Rakamın hangi ayın parasıyla yazıldığı (takvim ayı)."""
        if not self.adjusted(p):
            return self.real(p)
        return self.real(self._pw(p, stock))

    def _profit(self, p: int) -> Optional[float]:
        """Bilançodaki dönem kârı ÷ gelir tablosundaki."""
        a, b = PROFIT[self.grp]
        x, y = self.data[p].get(a), self.data[p].get(b)
        return y / x if x and y and abs(x) > 1e4 else None

    def _dates(self) -> None:
        """Kaynak kimi dönemi beklenenden başka bir ayın parasıyla veriyor; o satırlar olağan aya çevrilir, hesaplar bunu bilmek zorunda kalmaz.
        - Yeni halka açılan şirkette geçen yılın gelir ve nakit tablosu ilk raporun parasında kalıyor. SSAAT 2025: bilançodaki kâr gelir
          tablosundakinin 1,1297 katı, Eylül ve Mart 2026 TÜFE'lerinin oranı kadar.
        - Kimi çeyreğin yalnız gelir tablosu sonraki raporun parasında. ARCLK 2026/03 satışı kaynakta 139,4 mr, KAP raporunda 130,3; nakit tablosu doğru."""
        for p in self.periods:
            r, d = self._profit(p) if self.adjusted(p) else None, self.power(p)
            s, c = self.cpi(self.power(p, True)), self.cpi(d)
            if not r or r < 0 or not s or not c or abs(s / c / r - 1) < 0.002:
                continue
            if p // 100 == 2023 and p % 100 != 12 and abs(r - 1) > 0.0006:
                continue                                   # 2023 ara bilançoları düzeltmesiz yayımlanmıştı, oran para tarihini göstermez
            ms = {q: self.cpi(q) for q in {self.real(x) for x in self.periods if p <= x <= p + 100} if self.cpi(q)}
            e, m = min((abs(s / x / r - 1), q) for q, x in ms.items())
            if e > 0.0012:
                continue
            v = self.data[p]
            t = v["4CA"] / v["3L"] if v.get("4CA") and v.get("3L") else 1.0
            e, n = min((abs(x / ms[m] / t - 1), q) for q, x in {**ms, d: c}.items())
            n = n if e < 0.0015 else m
            if n == m and self._opening(p, m, d) < 0:
                continue                                   # dönem başı nakit olağan ayı doğruluyor; kâr başka nedenle (yeniden düzenleme) farklı
            i, j = c / ms[m], c / (ms.get(n) or c)
            self.moved[p] = m
            self.data[p] = {k: x if _BS.match(k) or k in PER_SHARE["XI_29"] else x * (i if k[0] == "3" else j) for k, x in v.items()}

    def _opening(self, p: int, m: int, d: int) -> int:
        """Aynı yılın öteki raporlarındaki dönem başı nakde göre: artı m ayını, eksi d ayını doğrular."""
        n = 0
        for q in self.periods:
            x, y, a = self.data[p].get("4CBK"), self.data[q].get("4CBK"), self.cpi(self.power(q))
            if q // 100 != p // 100 or q == p or not x or not y or not a:
                continue
            hit = lambda z: abs(x / y / (self.cpi(z) / a) - 1) < 0.0015
            n += int(hit(m)) - int(hit(d))
        return n

    def _profits(self) -> None:
        """Son raporlarda iki kâr aynı olmalı. Tutmuyorsa kaynak gelir tablosundaki satırı eski dönemden bırakmıştır: AGESA 2026/09'da
        2025/09 kârı duruyordu, bilançodaki 6.567 mn KAP raporuyla aynı."""
        a, b = PROFIT[self.grp]
        for p in self.periods[-5:]:
            r = self._profit(p)
            if r is None or p + 100 in self.data:
                continue
            k = self.k(p, self.power(p), True) if self.adjusted(p) else 1.0
            x, y = self.data[p][a], self.data[p][b] * (k or 1.0)
            if abs(y / x - 1) > 0.02:
                self.data[p] = dict(self.data[p], **{a: y})
                self.odd.append(f"{label(p)} net kârı kaynağın gelir tablosunda {tr.big(x)}, bilançosunda {tr.big(y)} TL; bilançodaki kullanıldı.")

    def _detect(self) -> Tuple[bool, bool]:
        """(TMS 29 uyguluyor mu, kanıt var mı). İki bağımsız kanıta bakılır:
        - Ara dönemin gelir tablosu ertesi yılın, bilançosu kendi parasıyla yazılır; kâr satırlarının oranı uygulayanda TÜFE oranı, uygulamayanda 1'dir.
        - Aynı yılın raporlarındaki dönem başı nakit uygulayanda TÜFE oranı kadar değişir. Kimi uygulayan bunu yıl içinde sabit bildirir (EFOR), bu yüzden önce ilkine bakılır.
        İkisi de yetmiyorsa şirketin KAP raporundan okunan yanıt geçerlidir (kapx.job_tms)."""
        if self.grp != "XI_29" or self.last < FIRST:
            return False, True
        t = cal.today() // 100
        offs = [o for o in OFFS if shift(self.last, o) < t]          # dönem sonu geçmemiş bir ayın raporu yayımlanmış olamaz
        near = lambda r, q: bool(q) and abs(r / q - 1) < 0.0015 and abs(q - 1) > 0.002
        prof: Dict[int, int] = {}
        flat = 0
        for p in self.periods:
            r = self._profit(p) if p >= FIRST and p % 100 != 12 and p + 100 in self.data else None
            if r is None:
                continue
            if abs(r - 1) < 0.0005:
                flat += 1
            for o in offs:
                if near(r, self._ratio(shift(p + 100, o), shift(p, o))):
                    prof[o] = prof.get(o, 0) + 1
        cash: Dict[int, int] = {}
        no = 0
        for i, a in enumerate(self.periods):
            for b in self.periods[i + 1:]:
                if a // 100 != b // 100 or a < FIRST:
                    continue
                x, y = self.data[a].get("4CBK"), self.data[b].get("4CBK")
                if not x or not y:
                    continue
                r = y / x
                if abs(r - 1) < 0.0005:
                    no += 1
                    continue
                hit = [o for o in offs if near(r, self._ratio(shift(self._pw(a, False), o), shift(self._pw(b, False), o)))]
                for o in hit:
                    cash[o] = cash.get(o, 0) + 1
                if not hit and b % 100 != 12 and a + 100 in self.data and b + 100 in self.data:      # yalnız kaynağın yıllık taşıma katsayısı görünür
                    p, q = self._ratio(a, a + 100), self._ratio(b, b + 100)
                    if p and q and near(r, q / p):
                        cash[0] = cash.get(0, 0) + 1
        best = max(offs or [0], key=lambda o: (2 * prof.get(o, 0) + cash.get(o, 0), -OFFS.index(o)))
        yes, cy = prof.get(best, 0), cash.get(best, 0)
        self.proof = yes >= 2 and yes > flat or cy >= 2 and cy > no and flat < 3 or flat >= 3 and not yes and cy <= no
        v = None if self.proof else self._report()
        if v is not None:
            if v and (yes or cy):
                self.off = best
            return v, True
        if yes >= 2 and yes > flat:
            self.off = best
            return True, True
        if flat >= 3 and not yes:
            if cy > no:
                self.off = best
            return cy > no, True
        if yes or cy or no:
            if yes + cy >= no and yes + cy:
                self.off = best
            return yes + cy >= no, True
        return True, False

    def _report(self) -> Optional[bool]:
        """KAP raporuna göre TMS 29 uygulanıyor mu. Net parasal pozisyon satırı işlevsel parası dolar olup TL iştiraki bulunan şirkette de doludur
        (THYAO); ayırt eden, kaynağın yıl sonunu taşımış olmasıdır: yalnız uygulamayan şirketin yıl sonu raporundakinden büyük görünür."""
        v = verified().get(self.code)
        if not v:
            return None
        p = (v[1] // 10 - 1) * 100 + 12
        x, f = self.data.get(p, {}).get("1BL"), self._ratio(self.real(p), self.real(self._pw(p, True)))
        if v[2] and v[3] and x and x > 0 and f:
            far = abs(math.log(x / v[3] / f))          # raporda sonradan yapılan küçük düzeltmeler oranı biraz oynatır
            return not (far < 0.05 and far < abs(math.log(x / v[3])))
        return bool(v[2])

    def _ratio(self, a: int, b: int) -> Optional[float]:
        x, y = self.cpi(a), self.cpi(b)
        return y / x if x and y else None

    def _year_ends(self) -> None:
        """Kaynak 2024'ten beri yıl sonu rakamlarını, enflasyon muhasebesi uygulamayan şirkette de sonraki yılın son
        raporunun parasına taşıyor. Şirketin açıkladığı nominal rakama geri çevrilir. Sermaye (2OA) taşınmadığı için ayrı tutulur.
        THYAO 2024 satışı kaynakta 975,7 mr, şirket raporunda 745,4 mr; oran tam TÜFE katsayısıdır."""
        for p in self.periods:
            if p % 100 != 12 or p < 202412 or self._pw(p, True) == p:
                continue
            x, y = self.data.get(back(p), {}).get("4CBK"), self.data[p].get("4CBK")
            r = y / x if x and y else None
            f = self._ratio(self.real(p), self.real(self._pw(p, True)))
            x, y = self.data.get(p + 91, {}).get("4CBK"), self.data[p].get("1AA")
            if x and y and abs(y / x - 1) < 0.03:      # bilançodaki nakit, sonraki ilk raporun açılış nakdiyle aynı parada: taşınmamış
                continue
            if r is not None and f and abs(r / f - 1) > 0.002:
                if abs(r - 1) < 0.0005:
                    continue                       # bu şirkette taşınmamış
                for off in (3, 6, 9, 1, 2, 4, 5):    # mali yılı takvim yılından kayık olabilir
                    g = self._ratio(shift(p, off), shift(self._pw(p, True), off))
                    if g and abs(r / g - 1) < 0.0015:
                        self.off, f = off, g
                        break
            if f:
                self.undone[p] = f
        for p, f in self.undone.items():
            r = self._profit(p) or 1.0                 # yeni halka açılan şirkette gelir tablosu ilk raporun, bilanço son raporun parasına taşınmıştır
            g = f / r
            if abs(r - 1) < 0.002 or not any(abs(g / (self._ratio(self.real(p), self.real(q)) or 9) - 1) < 0.0012 for q in self.periods if p < q < p + 100):
                g = f
            self.data[p] = {k: v if k in NOMINAL else v / (f if _BS.match(k) else g) for k, v in self.data[p].items()}

    def k(self, p: int, to: int, stock: bool = False) -> Optional[float]:
        """p dönemi rakamını `to` ayının parasına çeviren çarpan."""
        a, b = self.cpi(self.power(p, stock)), self.cpi(to)
        return b / a if a and b else None

    # -- ham değerler --
    def has(self, p: int, stock: bool) -> bool:
        v = self.data.get(p)
        if not v:
            return False
        ks = ("tot_a",) if stock else ("net", "rev", "net_all")
        return any(v.get(t) for k in ks for _, t in terms((self.S if stock else self.F).get(k, "")))

    def raw(self, p: int, e: str, stock: bool) -> Optional[float]:
        if not self.has(p, stock):
            return None
        v = self.data[p]
        return sum(s * v.get(t, 0.0) for s, t in terms(e))

    # -- akım --
    def _flow(self, p: int, e: str, view: str) -> Tuple[Optional[float], int]:
        """(değer, hangi ayın parası). Birikimli rakamlardan çeyrek ya da son 12 ay."""
        B = self.power(p)
        a = self.raw(p, e, False)
        if a is None:
            return None, B
        m = p % 100
        if view == "ytd" or m == 12 and view in ("ttm", "y") or m == 3 and view == "q":
            return a, B
        if view == "q":
            q = back(p)
            b = self.raw(q, e, False)
            if b is None or self.adjusted(p) != self.adjusted(q):
                return None, B
            k = self.k(q, B) if self.adjusted(p) else 1.0
            return (a - b * k if k else None), B
        fy, py = (p // 100 - 1) * 100 + 12, p - 100
        b, c = self.raw(fy, e, False), self.raw(py, e, False)
        if b is None or c is None or not self.adjusted(p) == self.adjusted(fy) == self.adjusted(py):
            return None, B
        if not self.adjusted(p):
            return a + b - c, B
        k1, k2 = self.k(fy, B), self.k(py, B)
        return (a + b * k1 - c * k2 if k1 and k2 else None), B

    def usd(self, ym: int, months: int = 0) -> Optional[float]:
        """Ay sonu dolar kuru; months verilirse o kadar ayın ortalaması."""
        key = (ym, months)
        if key not in self._fx:
            d, c = _usdtry()
            hi = bisect_right(d, ym * 100 + 31)
            if months:
                lo = bisect_right(d, shift(ym, -months) * 100 + 31)
                self._fx[key] = sum(c[lo:hi]) / (hi - lo) if hi > lo else None
            else:
                self._fx[key] = c[hi - 1] if hi else None
        return self._fx[key]

    def value(self, p: int, e: str, view: str = "ttm", mode: str = "", stock: bool = False, to: int = 0) -> Optional[float]:
        """e: kalem ifadesi ('3C', '2AA+2BA-1AA'). mode: '' uygun olan | reel | tl | usd. to: reel için hedef dönem."""
        mode = mode or ("reel" if self.tms else "tl")
        if stock:
            v, B = self.raw(p, e, True), self.power(p, True)
        else:
            v, B = self._flow(p, e, view)
        if v is None or mode == "tl":
            return v
        adj = self.adjusted(p)
        if mode == "usd":
            r = self.usd(B) if adj or stock else self.usd(self.real(p), {"q": 3, "ytd": p % 100}.get(view, 12))
            return v / r if r else None
        if stock and e in NOMINAL:
            return v
        a = self.cpi(B)
        if not adj and not stock:                      # nominal akım dönemin ortalama fiyatıyla taşınır
            n = {"q": 3, "ytd": p % 100}.get(view, 12)
            xs = [self.cpi(shift(self.real(p), -i)) for i in range(n)]
            a = sum(xs) / n if all(xs) else None
        b = self.cpi(self.real(to or self.last))
        return v * b / a if a and b else None

    # -- ortak anahtarlar --
    def get(self, key: str, p: int = 0, view: str = "ttm", mode: str = "", to: int = 0) -> Optional[float]:
        p = p or self.last
        if key in self.F:
            return self.value(p, self.F[key], view, mode, False, to)
        if key in self.S:
            return self.value(p, self.S[key], view, mode, True, to)
        return None

    def avg(self, key: str, p: int = 0, mode: str = "") -> Optional[float]:
        """Dönem başı ve sonu ortalaması, p döneminin parasıyla."""
        p = p or self.last
        a, b = self.get(key, p, mode=mode, to=p), self.get(key, p - 100, mode=mode, to=p)
        if b is None:                    # kaynakta o çeyreğin bilançosu eksikse iki yanındaki çeyreklerin ortalaması
            x, y = (self.get(key, shift(p - 100, k), mode=mode, to=p) for k in (-3, 3))
            b = None if x is None or y is None else (x + y) / 2
        return None if a is None else a if b is None else (a + b) / 2

    def growth(self, key: str, p: int = 0, view: str = "ttm", mode: str = "", years: int = 1) -> Optional[float]:
        """Yıllık büyüme (%), iki dönem aynı paraya getirilerek."""
        p = p or self.last
        a, b = self.get(key, p, view, mode, p), self.get(key, p - 100 * years, view, mode, p)
        if a is None or b is None or b <= 0 or (years > 1 and a <= 0):
            return None
        return ((a / b) ** (1 / years) - 1) * 100

    def axis(self, view: str, n: int) -> List[int]:
        """Ekrandaki dönemler, eskiden yeniye."""
        ps = [p for p in self.periods if (p % 100 == 12 or view != "y") and (self.has(p, False) or self.has(p, True))]
        return ps[-n:]

    def note(self, mode: str = "reel") -> str:
        """Ekrandaki rakamların parası. mode: reel (aynı alım gücü) | tl (raporlandığı gibi) | usd"""
        at = tr.month(self.real(self.last))
        who = "Şirket enflasyon muhasebesi (TMS 29) uyguluyor" + ("" if self.tms_sure else " varsayıldı, kaynaktan doğrulanamadı") if self.tms else \
            "Şirket enflasyon muhasebesi uygulamıyor" if self.grp == "XI_29" else f"{self.name}: enflasyon muhasebesi uygulanmıyor"
        if mode == "usd":
            how = "Tutarlar paralarının ait olduğu ayın kuruyla dolara çevrildi" if self.tms else "Tutarlar dolara çevrildi: gelir dönem ortalaması, bilanço dönem sonu kuruyla"
        elif mode == "tl":
            how = "Her sütun kendi raporunun parasıyladır, sütunlar birbiriyle kıyaslanmaz" if self.tms else "Rakamlar açıklandığı gibi, nominaldir"
        else:
            how = f"Rakamlar {at} alım gücüyle; büyümeler reel" if self.tms else f"Rakamlar açıklanan nominal tutarların TÜFE ile {at} alım gücüne taşınmış halidir; büyümeler bu yüzden reeldir"
        return f"{who}. {how}."


_fxm: Tuple[float, tuple] = (0, ([], []))


def _usdtry() -> tuple:
    global _fxm
    if time.time() - _fxm[0] > 3600 or not _fxm[1][0]:
        h = bars.hist("FX:USDTRY")
        _fxm = (time.time(), (h["d"], h["c"]))
    return _fxm[1]


_kap: Tuple[float, dict] = (0, {})


def verified() -> Dict[str, list]:
    """KAP raporlarından okunanlar: {şirket: [bildirim, rapor dönemi, net parasal pozisyon satırı dolu mu, geçen yıl sonunun aktifi]}"""
    global _kap
    if time.time() - _kap[0] > 300:
        _kap = (time.time(), (cache.read(TMS) or ({},))[0])
    return _kap[1]


def forget() -> None:
    global _kap
    with _g:
        _mem.clear()
        _kap = (0, {})


def load(code: str, quarters: int = 8, fetch: bool = True) -> Fin:
    """Şirketin tabloları; bellekte tutulur, yeni veri yazılınca düşer. Bütün pay grupları aynı tabloyu kullanır."""
    code = inst.main_class(code)
    if fetch:
        ensure(code, quarters)
    at = mdb.val("SELECT MAX(fetched) FROM fin WHERE code=?", code, default=0)
    with _g:
        x = _mem.get(code)
    if x and x[0] == at:
        return x[1]
    f = Fin(code)
    with _g:
        if len(_mem) > 700:
            _mem.clear()
        _mem[code] = (at, f)
    return f

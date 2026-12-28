"""Fonların KAP'a yazdığı portföy raporlarının indirilip okunması: ayda bir, hissesi en çok olan fondan küçüğe, yarıda kalırsa kaldığı yerden.

Ayın listesi birkaç istekle gelir, her fonun raporu iki istektir (ek listesi ve PDF). En çok 225 fon okunur: rapor veren fonlardaki hissenin %96'sı.
Dosyalar saklanmaz; okunan rapor sınanır (model/tutan.py), tutmayanın nedeni karantinaya yazılır ve sayıları hiçbir hesaba girmez.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from ..core import bus, cache, cal, errors, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..model import fund, kapx, tutan
from ..sources import kapfon
from .ingest import quarantine

GAP = 3.6                 # KAP istekleri arasında en az bu kadar saniye
TURN = 60                 # bir turda en çok bu kadar rapor (yaklaşık 8 dakika); kalan için ara verilir, KAP'ın öteki işleri de sıra bulur
BACK = 2                  # ilk kurulumda okunan ay sayısı: son ay ve değişimin ölçüldüğü bir önceki
LATE = 12                 # raporlar ay bitiminden sonra bu kadar gün içinde gelir; liste o güne dek yenilenir
READER = 1                # okuyucu değişince artırılır: okunamamış raporlar yeniden denenir
SRC = "kap.fon"


def months(today: dt.date) -> List[int]:
    """Bitmiş son aylar, yeniden eskiye."""
    out, y, m = [], today.year, today.month
    for _ in range(BACK):
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
        out.append(y * 100 + m)
    return out


def month_end(ym: int) -> dt.date:
    y, m = divmod(ym, 100)
    return dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)


def last_trading(d: Any) -> int:
    return tr.ymd(d) if cal.is_trading_day(d) else cal.prev_trading_day(d)


# --- liste ---------------------------------------------------------------------------------------------------
def choose(rs: List[dict], ym: int, etf: Dict[str, str]) -> Dict[str, dict]:
    """Fon başına tek rapor: o ayın raporu; yoksa bitişi ay sonuna en yakın hafta. Düzeltme yayımlanmışsa sonuncusu geçerlidir."""
    end, out = tr.to_date(last_trading(month_end(ym))), {}
    for r in sorted(rs, key=lambda r: r["idx"]):
        if r["month"]:
            if r["year"] * 100 + r["month"] != ym:
                continue
            far = 0
        else:
            z = kapfon.week_end(r["year"], r["week"])
            far = 1 + 2 * abs((z - end).days) + (z > end)
            if far > 14:
                continue
        k = etf.get(r["code"], r["code"])
        old = out.get(k)
        if not old or far <= old["far"]:
            out[k] = {"idx": r["idx"], "ts": r["ts"], "week": r["week"], "year": r["year"], "far": far, "name": r["name"]}
    return out


def listing(ctx, ym: int, today: dt.date) -> Dict[str, dict]:
    """Ayın rapor listesi. Ay sonundan iki gün önce başlar (haftalık raporlar), on iki gün sonra biter; aradaki her çalışmada yalnız yeni günler istenir."""
    k, end = f"pdr:liste:{ym}", month_end(ym)
    x = (cache.read(k) or [{"to": 0, "rs": []}])[0]
    a, b = end - dt.timedelta(days=2), min(today, end + dt.timedelta(days=LATE))
    if x["to"]:
        a = max(a, tr.to_date(x["to"]))                          # son günün listesi o gün bitmeden alınmış olabilir
    if not x["to"] or x["to"] < tr.ymd(b) or x.get("at", 0) < time.time() - 6 * 3600 and x["to"] == tr.ymd(today):
        rs = {r["idx"]: r for r in x["rs"]}
        while a <= b:
            z = min(a + dt.timedelta(days=5), b)
            rs.update({r["idx"]: r for r in _ask(ctx, kapfon.reports, a, z)})
            a = z + dt.timedelta(days=1)
        x = {"to": tr.ymd(b), "rs": list(rs.values()), "at": time.time()}
        cache.write(k, x, "KAP", tr.iso(tr.ymd(b)))
    return choose(x["rs"], ym, tutan.exchange_codes())


def _ask(ctx, f, *a) -> Any:
    """KAP'a tek sıradan, aralıklı istek."""
    ctx.sleep(max(0.0, _next[0] - time.time()))
    try:
        with kapx._turn:
            return f(*a)
    finally:
        _next[0] = time.time() + GAP


_next = [0.0]


# --- tek rapor -----------------------------------------------------------------------------------------------
def closes(d: int) -> Dict[str, float]:
    if d not in _px:
        if len(_px) > 12:
            _px.clear()
        _px[d] = dict(mdb.tuples("SELECT i.code,b.c FROM bars b JOIN inst i ON i.id=b.inst WHERE i.kind='EQ' AND b.d=? AND b.c>0", d))
    return _px[d]


_px: Dict[int, Dict[str, float]] = {}


def days(ym: int, rec: dict, said: int) -> List[int]:
    """Olası değerleme günleri, olası olandan başlayarak: beklenen gün, raporda yazan gün, sonra bir haftalık komşuları."""
    want = last_trading(kapfon.week_end(rec["year"], rec["week"]) if rec["week"] else month_end(ym))
    out = [want]
    if said and abs((tr.to_date(said) - tr.to_date(want)).days) <= 8:
        out.append(last_trading(tr.to_date(said)))
    a = b = want
    for _ in range(5):
        a, b = cal.prev_trading_day(a), cal.next_trading_day(b)
        out += [a, b]
    return list(dict.fromkeys(out))


def shares(ctx, ym: int) -> None:
    """TEFAS dağılımı bir iş günü geriden gelir: ay sonu raporuyla aynı günü anlatan dağılım, ertesi iş gününün tarihini taşır. İki istek; alınamazsa sınama bir gün eskisiyle ve daha geniş payla yapılır."""
    d = cal.next_trading_day(last_trading(month_end(ym)))
    if cache.read(f"pdr:hs:{d}") or d > cal.today():
        return
    out: Dict[str, float] = {}
    try:
        for t in ("YAT", "BYF"):
            out.update({k: w.get("hs", 0.0) for k, _, w in fund.fetch_alloc(t, d, d)})
            ctx.sleep(fund.PACE)
    except FetchError as e:
        log.info("TEFAS dağılımı alınamadı %s: %s", d, e)
        return
    if len(out) > 300:
        cache.write(f"pdr:hs:{d}", out, "TEFAS", tr.iso(d))


def share(code: str, d: int) -> Tuple[Optional[float], bool]:
    """d gününün kapanışıyla hesaplanmış hisse yüzdesi: (yüzde, aynı gün mü)."""
    t = cal.next_trading_day(d)
    x = (cache.read(f"pdr:hs:{t}") or [{}])[0]
    if code in x:
        return x[code], True
    r = mdb.row("SELECT d,data FROM fund_a WHERE code=? AND d<=? AND d>=? ORDER BY d DESC LIMIT 1", code, t, tr.ymd(tr.to_date(t) - dt.timedelta(days=10)))
    return (json.loads(r["data"]).get("hs", 0.0), r["d"] == t) if r else (None, False)


def size(code: str, d: int) -> Optional[float]:
    """TEFAS'ın d gününün kapanışıyla hesapladığı büyüklük; ertesi iş gününün tarihini taşır."""
    r = mdb.row("SELECT px*shares x FROM fund_d WHERE code=? AND d=?", code, cal.next_trading_day(d))
    return r["x"] if r else None


def read(ctx, code: str, ym: int, rec: dict) -> Dict[str, Any]:
    """Raporu indirir, okur, sınar ve yazar. Birden çok ek varsa (bazı şirketler alım satımları ayrı dosyaya koyar) tablosu olan aranır."""
    fs = [f for f in _ask(ctx, kapfon.attachments, rec["idx"]) if f["ext"] == "pdf" or f["name"].lower().endswith(".pdf")]
    R: Dict[str, Any] = {"rows": [], "sums": [], "d": 0, "total": None, "whole": False, "code": ""}
    for f in sorted(fs, key=lambda f: (len(f["name"]), f["name"]))[:3]:
        x = kapfon.read(kapx.pdf_pages(_ask(ctx, kapfon.document, f["id"])))
        R = x if len(x["rows"]) >= len(R["rows"]) else R
        if x["rows"] and x["whole"]:
            break
    J = tutan.judge(R, days(ym, rec, R["d"]), closes, lambda d: size(code, d), lambda d: share(code, d))
    if not fs:
        J["why"] = "Bildirimde PDF eki yok"
    tutan.store(code, ym, rec, J)
    if J["state"] != "ok":
        quarantine(SRC, f"{code} {ym // 100}/{ym % 100:02d}", J["why"], {"idx": rec["idx"], "w": J["w"], "hs": J["hs"], "total": J["total"]})
    return J


# --- iş ------------------------------------------------------------------------------------------------------
def todo(ym: int, L: Dict[str, dict], w: Dict[str, float]) -> List[str]:
    """Okunacak raporlar, hissesi en çok olan fondan küçüğe. Yalnız ilk 225'e bakılır; okunmuş rapor ancak düzeltilmişse yeniden istenir."""
    have = dict(mdb.tuples("SELECT code,idx FROM pdr WHERE ym=?", ym))
    q = sorted((k for k in L if w.get(k, 0) > 0), key=lambda k: -w[k])[:tutan.MOST]
    return [k for k in q if have.get(k) != L[k]["idx"]]


def run(ctx, limit: int = TURN) -> str:
    """Bitmiş son iki ayın fon portföy raporları. Her turda en çok 60 rapor okunur, kalan için ara verilip kaldığı yerden sürülür."""
    tutan.tables()
    today, n, red, left, wait, why, out = cal.date(), 0, 0, 0, False, "", []
    if (cache.read("pdr:okuyucu") or [0])[0] != READER:
        mdb.ex("DELETE FROM pdr WHERE state!='ok'")
        cache.write("pdr:okuyucu", READER, "Hesap")
    try:
        for ym in months(today):
            w = tutan.worth(ym)
            if not w or len(closes(last_trading(month_end(ym)))) < 100 or not fund.board():      # ilk kurulum: rapor, fonun büyüklüğü ve o günün kapanışlarıyla sınanır
                _px.clear()
                wait = True
                out.append(f"{tr.month(ym)}: fon ve fiyat geçmişi bekleniyor")
                continue
            L = listing(ctx, ym, today)
            q = todo(ym, L, w)
            if q and n < limit:
                shares(ctx, ym)
            bad = 0
            for i, k in enumerate(q):
                if n >= limit:
                    left += len(q) - i
                    break
                ctx.step(n, min(limit, n + len(q) - i), f"{tr.month(ym)}: {k}, {len(q) - i} rapor kaldı")
                try:
                    J = read(ctx, k, ym, L[k])
                    red += J["state"] != "ok"
                    n, bad = n + 1, 0
                except FetchError as e:
                    if e.kind in (errors.RATE, errors.BLOCKED, errors.OPEN):
                        raise
                    if e.kind == errors.TRANSIENT:              # bir sonraki turda yeniden denenir; art arda üç kez olursa durulur
                        bad += 1
                        left += 1
                        if bad >= 3:
                            raise
                        continue
                    n += 1
                    red += 1
                    tutan.store(k, ym, L[k], {"state": "red", "why": e.message(), "d": 0, "total": None, "w": None, "hs": None, "H": {}})
            out.append(f"{tr.month(ym)}: {mdb.val('SELECT COUNT(*) FROM pdr WHERE ym=? AND state=?', ym, 'ok', default=0)} rapor")
    except FetchError as e:
        why, left = e.message(), max(left, 1)
        if not n and e.kind != errors.OPEN:
            raise
    if n:
        ym = tutan.shown()[0]
        cache.write("pdr:durum", {"ym": ym, "n": mdb.val("SELECT COUNT(*) FROM pdr WHERE ym=? AND state='ok'", ym, default=0)}, "KAP", str(ym))
        bus.publish("snap", {"key": "tutan"})
    if left or wait:
        ctx.again(3600 if why else 600 if left else 1800)
    prune()
    return "; ".join(out + ([f"bu tur {n} okundu" + (f", {red} tanesi tutmadı" if red else "")] if n else []) + ([f"{left} rapor sonraki tura kaldı"] if left else []) + ([f"durdu: {why}"] if why else [])) or "yeni rapor yok"


def prune(keep: int = 13) -> None:
    """On üç aydan eski dökümler silinir."""
    ms = sorted(mdb.col("SELECT DISTINCT ym FROM pdr"), reverse=True)[keep:]
    for m in ms:
        mdb.ex("DELETE FROM pdr_h WHERE ym=?", m)
        mdb.ex("DELETE FROM pdr WHERE ym=?", m)
        cache.drop(f"pdr:liste:{m}")

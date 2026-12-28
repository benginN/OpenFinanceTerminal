"""Dünya borsalarının işleri: ayda bir şirket dizini; her borsanın kapanışından sonra kotasyon ve hesap; bir yıllık geçmiş; mali oranlar."""
from __future__ import annotations

import functools
import sqlite3
import threading
import time
from typing import Callable, Optional

from ..core import bus, cache, errors
from ..core.db import mdb
from ..core.errors import DbBlocked, FetchError
from ..core.jobs import Stop
from ..core.log import log
from ..model import borsa, inst, surum, wfin, yurtdisi
from ..model.borsa import Borsa


_lane = threading.Lock()
PAY, ARA = 20.0, 30.0          # yeniden hesap bir turda en çok bu kadar sürer; kalanı bu kadar saniye sonraki turda


def lane(f: Callable) -> Callable:
    """Üç iş aynı kaynakları kullanır; aynı anda yalnız biri çalışır, Borsa İstanbul'un işlerine de yer kalır."""
    @functools.wraps(f)
    def g(ctx, *a, **kw):
        if not _lane.acquire(blocking=False):
            ctx.again(120)
            return "başka bir dünya borsası işi sürüyor, sırada"
        try:
            return f(ctx, *a, **kw)
        finally:
            _lane.release()
    return g


def due(b: Borsa) -> bool:
    """Son kapanıştan sonra kotasyonu alınmamış borsa."""
    at = mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + b.id, default=0)
    return at < borsa.last_close(b).timestamp() + 25 * 60 <= time.time()


def half(b: Borsa) -> bool:
    """Hesabı yarım ya da eski borsa: kotasyonu alınmış ama kapanışı serilere eklenip hesaplanmamış (program tam o arada kapanmış) ya da göstergelerin
    formülü o günden sonra değişmiş."""
    x = cache.read("wsum:" + b.id)
    return bool(x and (x[0].get("t", x[1]) < mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + b.id, default=0) or x[0].get("hesap") != surum.HESAP))


def _close(b: Borsa, ctx) -> Optional[bool]:
    """Tek borsanın kapanışı; eksik kaldıysa False, kaynağı ayarlardan kapatılmışsa None. Kaynaklardan biri dinleniyorsa ötekinin verdikleri
    yine de seriye eklenir: bir gün atlanan seri baştan iner, o da dinlenen kaynağa binlerce istek demektir."""
    ok = True
    try:
        if due(b):
            yurtdisi.refresh(b.id, ctx)
    except errors.Off:
        return None
    except FetchError as e:
        ok = False
        log.info("%s kotasyonları eksik kaldı: %s", b.country, e)
    if yurtdisi.append(b.id)[0] or ok:
        yurtdisi.compute(b.id, ctx)
    if ok:
        try:
            yurtdisi.volumes(b.id, ctx)
        except FetchError as e:
            log.info("%s hacimleri eksik kaldı: %s", b.country, e)
    bus.publish("quotes", {"g": "yurtdisi", "m": b.id})
    return ok


@lane
def close(ctx) -> str:
    """Kapanan borsaların bütün hisseleri. Bilgisayar kapalıyken kapananlar açılışta tamamlanır. Bir borsadaki hata ötekileri durdurmaz.
    Göstergelerin formülü değişince bütün borsalar yeniden hesaplanır: önce yeni kapananlar, sonra onlar, parça parça; öteki borsa işlerine sıra kalır."""
    done, bad, off = [], [], []
    bs = [b for b in yurtdisi.markets() if mdb.val("SELECT 1 FROM inst WHERE kind=? AND grp=? AND active=1 LIMIT 1", *yurtdisi._grp(b.id))]
    new = [b for b in bs if due(b)]
    old = [b for b in bs if b not in new and half(b)]
    t, n, left = 0.0, 0, 0
    for j, b in enumerate(new + old, -len(new)):                           # 0 ve sonrası: yeniden hesaplanacaklar
        if ctx.stopping:
            break
        t = time.time() if j <= 0 else t
        if n and time.time() - t > PAY:                                    # n: hesabı hep çöken bir borsa ötekilerin sırasını tutmasın
            left = len(old) - j
            ctx.again(ARA)
            break
        try:
            ok = _close(b, ctx)
            (done if ok else bad if ok is False else off).append(b.country)
            n += j >= 0 and ok is True
        except (Stop, DbBlocked, sqlite3.Error):
            raise
        except Exception:
            bad.append(b.country)
            log.exception("%s kapanışı işlenemedi", b.country)
    if bad and not done:
        raise FetchError(errors.TRANSIENT, "Alınamayan borsa: " + ", ".join(bad), source="CNBC, Yahoo")
    return (", ".join(done) or "yeni kapanış yok") + (f"; alınamayan: {', '.join(bad)}" if bad else "") + (f"; {len(off)} borsanın kaynağı kapalı" if off else "") + (f"; {left} borsa daha yeniden hesaplanacak" if left else "")


@lane
def history(ctx) -> str:
    return yurtdisi.backfill(ctx)


def _turn(r: dict, fav) -> tuple:
    """Mali tabloda sıra: izlenen borsaların büyükleri; CNBC'nin tanımadığı orta ve büyükler (piyasa değerleri de tablodan hesaplanır); öteki büyükler; kalanlar."""
    m = borsa.of(r)
    sz, own = r["meta"].get("sz") or (4 if m and any(e.startswith("td:") for e in m.dirs) else 0), ("US" if r["kind"] == "US" else r["grp"]) in fav          # Kuveyt, Romanya: dizinde büyüklük yok
    return 0 if sz >= 5 and own else 1 if sz >= 4 and not r["cn"] else 2 if sz >= 5 else 3 if own else 4 if not r["cn"] else 5, -sz, r["id"]


@lane
def ratios(ctx, limit: int = 300) -> str:
    """Yabancı şirketlerin mali tabloları ve oranları: üç ayda bir, yeni çeyreğini açıklayan şirkette hemen ardından (wfin.stale). Sıra: izlenen borsalar, büyük şirketler."""
    if wfin.renew():                                                   # oranların hesabı değişmiş: eldeki tablolardan yeniden çıkarıldı
        for b in borsa.every():
            yurtdisi.touch(b.id)
    fav, now = yurtdisi.followed(), time.time()
    rs = mdb.rows("""SELECT i.*, COALESCE(w.cn,0) cn, f.at fat, json_extract(f.ratios,'$.per') per, json_extract(f.ratios,'$.q_net') q_net, json_extract(q.extra,'$.er_d') er FROM inst i JOIN quotes q ON q.sym=i.sym LEFT JOIN wfin f ON f.inst=i.id LEFT JOIN wser w ON w.inst=i.id WHERE i.kind IN ('US','INT') AND i.active=1 AND json_extract(i.meta,'$.sz')>=3
                     AND (f.at IS NULL OR f.at<?) ORDER BY f.at IS NOT NULL, json_extract(i.meta,'$.sz') DESC""", now - 7 * 86400)
    rs = [inst._row(r) for r in rs if wfin.stale(r, r["er"], r["fat"], now)][:6000]
    rs = [r for r in rs if (borsa.of(r) or borsa.need("US")).served]
    rs.sort(key=lambda r: _turn(r, fav))
    n = miss = bad = row = 0
    try:
        for r in rs[:limit]:
            ctx.step(n, min(limit, len(rs)), r["code"])
            n += 1
            try:
                miss += wfin.fetch(r) is None
                row = 0
            except (DbBlocked, sqlite3.Error):
                raise
            except Exception as e:                                     # tek şirketin bozuk yanıtı sırayı tıkamasın: yarın yeniden denenir
                bad, row = bad + 1, row + 1
                if row > 4 or isinstance(e, FetchError) and e.kind not in (errors.CONTRACT, errors.EMPTY, errors.TRANSIENT):
                    raise
                log.warning("%s mali tablosu alınamadı: %s", r["sym"], e)
                mdb.ex("INSERT INTO wfin(inst,at,err) VALUES(?,?,'hata') ON CONFLICT(inst) DO UPDATE SET at=excluded.at, err=excluded.err", r["id"], time.time() - 84 * 86400)
    finally:
        for m in {(borsa.of(r) or borsa.need("US")).id for r in rs[:n]}:
            yurtdisi.touch(m)
            yurtdisi.brief(m)
    if len(rs) > limit:
        ctx.again(1800)
    return f"{n} şirket" + (f", {miss} tanesinin tablosu kaynakta yok" if miss else "") + (f", {bad} tanesi alınamadı" if bad else "") + (f", {len(rs) - n} kaldı" if len(rs) > n else "")

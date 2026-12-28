"""Depodaki veriden üretilenler ve bakım işleri."""
from __future__ import annotations

import datetime as dt
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple

from ..core import cache, cal, errors, paths, tr
from ..core.db import mdb, prune_backups, udb
from ..core.errors import FetchError, UserError
from ..core.jobs import scheduler
from ..core.log import log
from ..model import bars, ca, fin, inst, market, series
from ..sources import isy
from .ingest import quarantine


def world_history(ctx) -> str:
    """Dünya, döviz, emtia, faiz ve kripto geçmişi önceden indirilir; ekranlar beklemez."""
    rs = [r for r in inst.world(*inst.WORLD) if not (r["meta"].get("src") or "").startswith("=")]
    done = bad = 0

    def one(r):
        bars.ensure(r["sym"], 20 * 3600)
    with ThreadPoolExecutor(3, thread_name_prefix="dunya") as ex:
        fs = {ex.submit(one, r): r for r in rs}
        for f in as_completed(fs):
            done += 1
            try:
                f.result()
            except (FetchError, UserError) as e:
                bad += 1
                log.info("%s geçmişi alınamadı: %s", fs[f]["sym"], e)
            try:
                ctx.step(done, len(rs), fs[f]["code"])
            except Exception:
                for q in fs:
                    q.cancel()
                raise
    return f"{done - bad} seri" + (f", {bad} alınamadı" if bad else "")


def macro(ctx) -> str:
    ks = [k for k, s in series.CAT.items() if not s["src"].startswith("=")]
    bad = []
    for i, k in enumerate(ks):
        ctx.step(i, len(ks), series.CAT[k]["name"])
        try:
            series.ensure(k)
        except FetchError as e:
            bad.append(k)
            if e.kind == errors.OPEN:
                continue
    return f"{len(ks) - len(bad)} seri" + (f", alınamayan: {', '.join(bad[:8])}" if bad else "")


def fund_order() -> List[str]:
    """Mali tablosu eksik ya da eskimiş hisseler; büyükler önce."""
    m = dict(mdb.tuples("SELECT code, MIN(CASE idx WHEN 'XU030' THEN 0 WHEN 'XU100' THEN 1 WHEN 'XUTUM' THEN 2 ELSE 3 END) FROM members WHERE d1 IS NULL GROUP BY code"))
    st = {r["code"]: r for r in mdb.rows("SELECT * FROM fin_state")}
    now, top = time.time(), fin.newest_quarter()
    # Yeni çeyreğin tabloları dönem bitiminden 25 gün sonra aranmaya başlanır.
    y, q = divmod(top, 100)
    due = (dt.date(y + (q == 12), q % 12 + 1, 1) - cal.date()).days < -25
    out = []
    for r in inst.equities():
        if inst.main_class(r["code"]) != r["code"]:              # öteki pay grupları aynı tabloyu kullanır
            continue
        s = st.get(r["code"])
        if s and s["last_ok"]:
            age = now - s["last_ok"]
            if not (s["stale"] or age > 45 * 86400 or (due and (s["last_period"] or 0) < top and age > 5 * 86400)):
                continue
        elif s and s["err"] and now - (s["last_try"] or 0) < 3 * 86400:      # yalnız son deneme başarısızsa beklenir; şema geçişinin sildiği tablo hemen iner
            continue
        out.append((0 if s and s["stale"] else 1, m.get(r["code"], 4), r["code"]))
    return [c for _, _, c in sorted(out)]


def fundamentals(ctx) -> str:
    todo = fund_order()
    ok = bad = 0
    with ThreadPoolExecutor(2, thread_name_prefix="mali") as ex:
        it = iter(todo)
        live = {}
        for c, _ in zip(it, range(2)):
            live[ex.submit(fin.refresh, c, 12)] = c
        while live:
            f = next(as_completed(live))
            c = live.pop(f)
            try:
                f.result()
                ok += 1
            except FetchError as e:
                bad += 1
                if e.kind in (errors.OPEN, errors.BLOCKED, errors.RATE):
                    raise
            except Exception:
                bad += 1
                log.exception("Mali tablo %s", c)
            if ok and ok % 60 == 0:
                scheduler.soon("fotograf")
            ctx.step(ok + bad, len(todo), c)
            n = next(it, None)
            if n:
                live[ex.submit(fin.refresh, n, 12)] = n
    if ok:
        scheduler.soon("fotograf")
    if ok >= 100:                             # ilk yükleme: puan geçmişi tablo yokken hesaplanamamıştı
        scheduler.soon("karne")
    return f"{ok} şirket" + (f", {bad} şirkette tablo bulunamadı" if bad else "") if todo else "güncel"


def deepen(ctx) -> str:
    """Mali tablo geçmişini 10 yıla tamamlar: önce XU100, sonra kalanlar; her çalışmada en çok 60 şirket."""
    want = fin.back(fin.newest_quarter(), 39)
    cs = mdb.col("""SELECT s.code FROM fin_state s JOIN inst i ON i.kind='EQ' AND i.code=s.code AND i.active=1
                    LEFT JOIN members m ON m.idx='XU100' AND m.code=s.code AND m.d1 IS NULL
                    WHERE s.last_ok>0 AND COALESCE(s.first_period,999999)>? ORDER BY m.code IS NULL, s.code""", want)
    cs = [c for c in cs if inst.main_class(c) == c]
    left = len(cs) - 60
    cs = cs[:60]
    ok = 0
    with ThreadPoolExecutor(2, thread_name_prefix="derin") as ex:
        for i, f in enumerate(as_completed([ex.submit(fin.refresh, c, 40) for c in cs])):
            ctx.step(i + 1, len(cs))
            try:
                f.result()
                ok += 1
            except FetchError as e:
                if e.kind in (errors.OPEN, errors.BLOCKED, errors.RATE):
                    ex.shutdown(wait=False, cancel_futures=True) if sys.version_info >= (3, 9) else None
                    raise
    if left > 0 and ok:
        ctx.again(900)
    return f"{ok} şirketin geçmişi tamamlandı" + (f", {left} şirket kaldı" if left > 0 else "") if cs else "tamam"


def cards(ctx) -> str:
    """Analist tahminleri haftada bir: tavsiye listesindeki ve XU100'deki şirketler."""
    cs = mdb.col("SELECT code FROM target WHERE src='İş Yatırım' UNION SELECT code FROM members WHERE idx='XU100' AND d1 IS NULL ORDER BY code")
    n = 0
    for i, c in enumerate(cs):
        ctx.step(i, len(cs), c)
        x = cache.read("card:" + c)
        if x and x[0].get("v") == isy.CARD_V and time.time() - x[1] < 6 * 86400:
            continue
        try:
            cache.write("card:" + c, isy.card(c), "İş Yatırım", tr.iso(cal.today()))
            n += 1
        except FetchError as e:
            if e.kind in (errors.OPEN, errors.BLOCKED, errors.RATE):
                raise
    return f"{n} şirket"


def _suspects(d: int) -> Dict[Tuple[str, str], tuple]:
    """Günün kurala uymayan kayıtları: {(kural, "KOD@gün"): (neden, veri)}"""
    out = {}
    for code, c, prev, flags in mdb.tuples("SELECT i.code,b.c,t.prev,t.flags FROM bars b JOIN bist t ON t.inst=b.inst AND t.d=b.d JOIN inst i ON i.id=b.inst WHERE b.d=? AND i.kind='EQ'", d):
        if not prev or not c:
            continue
        k = ca.day_factor(code, d)
        ch = (c / (prev * k) - 1) * 100
        first = mdb.val("SELECT first_d FROM inst WHERE sym=?", "EQ:" + code)
        if abs(ch) > 21 and first and first < d:
            out["fiyat", f"{code}@{d}"] = f"Düzeltilmiş değişim %{ch:.1f}: günlük marjın dışında", {"kapanış": c, "önceki": prev, "katsayı": k}
        if "|" in (flags or "") and k == 1:
            out["sermaye", f"{code}@{d}"] = "Bültende sermaye işlemi işareti var, kayıtta yok", {"işaret": flags}
    return out


def quality(ctx) -> str:
    """Son günün verisini kurallarla sınar; uymayan karantinaya yazılır, silinmez. Karantinadaki günler de yeniden sınanır: temettü ya da bölünme kaydı bültenden
    sonra gelebiliyor, o gelince kurala uyan kayıt karantinadan çıkar."""
    d = mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'")
    if not d:
        return "veri yok"
    old = [(i, (s, k), int(k.split("@")[1])) for i, s, k in mdb.tuples("SELECT id,src,key FROM quarantine WHERE src IN ('fiyat','sermaye') AND key LIKE '%@%'")]
    bad = {g: _suspects(g) for g in {d, *(g for *_, g in old)}}
    for x in bad[d].keys() - {x for _, x, _ in old}:
        quarantine(*x, *bad[d][x])
    gone = [(i,) for i, x, g in old if x not in bad[g]]
    mdb.many("DELETE FROM quarantine WHERE id=?", gone)
    return (f"{len(bad[d])} şüpheli kayıt" if bad[d] else "temiz") + (f", düzelen {len(gone)} kayıt karantinadan çıktı" if gone else "")


def backup(ctx) -> str:
    """Kişisel veritabanının günlük kopyası; son 14 gün, her aydan bir ve en dolu yedek tutulur."""
    f = paths.BACKUP / f"user-{cal.today()}.db"
    udb.snapshot(f)
    prune_backups()
    mdb.check()
    mdb.ex("DELETE FROM quarantine WHERE at<?", time.time() - 120 * 86400)
    cache.prune()
    return f.name


def snapshot(ctx) -> str:
    if not mdb.val("SELECT COUNT(*) FROM files WHERE src='thb' AND status='ok'"):
        ctx.again(30)                         # yeni kurulum; bültenler inince ayrıca çağrılır
        return "ilk bülten bekleniyor"
    return market.snapshot(ctx)


def news(ctx) -> str:
    """Haber akışları yalnız son 5–20 saati tutar; arşiv burada birikir."""
    from ..model import dunya
    xs, st = dunya.news_pool()
    return f"{len(xs)} haber, yanıt vermeyen {sum(1 for x in st.values() if x['err'])} kaynak"


def cot(ctx) -> str:
    """CFTC vadeli pozisyonları; COT ekranı ilk açılışta beklemesin."""
    from ..model import dunya
    v = dunya.cot_all()
    cache.write("cot:all", v, "CFTC")
    return f"{len(v)} ürün, son rapor {tr.day(max(x['d'][-1] for x in v.values()))}"

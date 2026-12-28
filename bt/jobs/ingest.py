"""Kaynaktan depoya. Her iş yarıda kesilebilir, tekrar çalışınca kaldığı yerden sürer; aynı günü iki kez yazmak zararsızdır."""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set, Tuple

from ..core import bus, cache, cal, errors, health, paths, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.jobs import scheduler
from ..core.log import log
from ..model import bars, bonds, ca, fund, inst, opt, surum
from ..model.inst import GROUPS, SECTORS
from ..sources import bist, isy, kap, nasdaq, tefas, ziraat


def quarantine(src: str, key: str, reason: str, data) -> None:
    if "@" in key and mdb.val("SELECT 1 FROM quarantine WHERE src=? AND key=? AND reason=?", src, key, reason):
        return                                             # anahtarı günlü kayıt: aynı günün yeniden denetimi onu çoğaltmaz, ilk görüldüğü an kalır
    mdb.ex("INSERT INTO quarantine(at,src,key,reason,data) VALUES(?,?,?,?,?)", time.time(), src, key, reason, json.dumps(data, ensure_ascii=False, default=str)[:2000])


# --- kod değişiklikleri -----------------------------------------------------------------
_renames: Dict[str, List[tuple]] = {}


def renames(refresh: bool = False) -> Dict[str, List[tuple]]:
    """{eski kod: [(tarih, yeni kod)]}"""
    if not _renames or refresh:
        try:
            v, _ = cache.get("bist.renames", 7 * 86400, bist.code_changes, src="Borsa İstanbul")
        except FetchError as e:
            log.warning("Kod değişikliği listesi alınamadı: %s", e)
            v = []
        _renames.clear()
        for x in v:
            _renames.setdefault(x["old"], []).append((x["d"], x["new"]))
        for q in _renames.values():
            q.sort()
    return _renames


def current_code(code: str, d: int) -> str:
    """D günündeki kodun bugünkü karşılığı."""
    m = renames()
    for _ in range(6):
        n = next((x for x in m.get(code, ()) if x[0] > d), None)
        if not n or n[1] == code:
            return code
        d, code = n
    return code


# --- pay piyasası bülteni --------------------------------------------------------------------
def store_thb(x: dict) -> int:
    d, rights = x["d"], x.get("rights") or {}
    if not any(r["c"] and r["vol"] for r in x["rows"]):          # dosya var ama tek işlem yok: 8–14 Şubat 2023
        _no_session(d)
        return 0
    cal.learn([d])
    known = {(r[0], r[1]) for r in mdb.tuples("SELECT kind,code FROM inst WHERE kind IN ('EQ','ETF')")}
    new, rows, seen = [], [], set()
    for r in x["rows"]:
        kind = "EQ" if r["grp"] == bist.EQUITY else "ETF"
        code = current_code(r["code"], d)
        if (kind, code) in seen:
            continue
        seen.add((kind, code))
        r["_k"], r["_c"] = kind, code
        rows.append(r)
        if (kind, code) not in known:
            new.append({"kind": kind, "code": code, "name": tr.title(r["name"]), "ccy": "TRY", "grp": r["market"] if kind == "EQ" else bist.FUND_GROUPS.get(r["grp"], "Fon"), "first_d": d, "last_d": d, "active": False})
    if new:
        inst.upsert(new)
    ids = {(k, c): i for k, c, i in mdb.tuples("SELECT kind,code,id FROM inst WHERE kind IN ('EQ','ETF')")}
    b, q = [], []
    for r in rows:
        i = ids[(r["_k"], r["_c"])]
        c = r["c"] or r["ref"] or r["prev"]
        if not c:
            continue
        traded = bool(r["c"] and r["vol"])
        if traded:
            b.append((i, d, r["o"], r["h"], r["l"], r["c"], r["vol"], r["val"], 1))
        ref = r["ref"]
        if r["ca"] and r["prev"] and rights.get(r["code"], 0) and rights[r["code"]] < r["prev"]:
            ref = r["prev"] - rights[r["code"]]                  # rüçhan ayrıldıktan sonra kalan değer; aynı gün bedelsiz varsa ca.factors böler
        q.append((i, d, r["prev"], r["vwap"], r["trades"], r["ss_val"] or None, r["ss_vol"] or None, r["open_val"] or None, r["close_val"] or None, r["block_val"] or None, ref,
                  (r["flags"] + ("" if traded else "X") + (("|" + r["ca"]) if r["ca"] else "")) or None))
    with mdb.tx() as c:
        c.execute("DELETE FROM bars WHERE d=? AND src=1", (d,))        # yeniden okunan günde eski okumanın artığı kalmasın
        c.executemany("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", b)
        c.executemany("INSERT OR REPLACE INTO bist(inst,d,prev,vwap,trades,ss_val,ss_vol,open_val,close_val,block_val,ref,flags) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", q)
        c.execute("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'ok',?,?)", (d, len(b), time.time()))
    for r in x["bad"]:
        quarantine("bist.thb", f"{r['code']}@{d}", "Kapanış gün içi aralığın dışında", r)
    return len(b)


def _settled() -> int:
    """Bundan eski bir günün bülteni yoksa artık yayımlanmaz; borsa o gün kapalıydı."""
    return tr.ymd(cal.date() - dt.timedelta(days=45))


def refill(lost) -> int:
    """Depo onarılırken satırı kaybolan günlerin kaydını siler; o günlerin dosyaları olağan işlerle yeniden iner. Dönen: gün sayısı."""
    lost, n = set(lost), 0
    with mdb.tx() as c:
        run = lambda sql: c.execute(sql).rowcount
        if "inst" in lost:                                   # künyesi kaybolan hisse yeni numara alır; eski numaranın fiyatları sahipsiz kalır
            lost |= {"bars", "bist"}
            for t in ("bars", "bist", "wbars"):
                run(f"DELETE FROM {t} WHERE inst NOT IN (SELECT id FROM inst)")
        for t, w in (("bars", "WHERE src=1"), ("bist", "")):
            if t in lost:
                n += run(f"DELETE FROM files WHERE src='thb' AND status='ok' AND rows>COALESCE((SELECT n FROM (SELECT d,COUNT(*) n FROM {t} {w} GROUP BY d) b WHERE b.d=files.d),0)")
        if "ttb" in lost:
            n += run("DELETE FROM files WHERE src='ttb' AND rows>COALESCE((SELECT n FROM (SELECT d,COUNT(*) n FROM ttb GROUP BY d) b WHERE b.d=files.d),0)")
        if {"kap", "kap_sym"} & lost:
            n += run("DELETE FROM kap_days WHERE n>COALESCE((SELECT n FROM (SELECT d,COUNT(*) n FROM kap GROUP BY d) b WHERE b.d=kap_days.d),0)")
        for t, like in (("viop", "viop"), ("ca", "ca"), ("fund_d", "fon%"), ("fund_a", "fon%"), ("funds", "fon%")):
            if t in lost:
                n += run(f"DELETE FROM files WHERE src LIKE '{like}'")
        if {"fin", "fin_state", "fin_items"} & lost:
            run("UPDATE fin_state SET stale=1")
        # Endeks, dünya ve seri geçmişi “indi” işaretiyle durur. İşaret kalkınca kaynağın bütün geçmişi yeniden istenir; o gelene dek eldeki satırlar görünür.
        # Hangi sembolün eksildiği aranmaz: yarım kopyalanan dosyada satırlar hatasız da kaybolabiliyor.
        if {"bars", "wbars"} & lost:
            run("DELETE FROM kv WHERE k LIKE 'hist:%' OR k LIKE 'idxhist:%'")
            c.execute("UPDATE kv SET v=?,fetched=0 WHERE k LIKE 'uzun:%'", (cache.pack(False),))
        if "obs" in lost:
            run("UPDATE series SET updated=NULL")
        run("UPDATE jobs SET next_run=0")
    return n


CLOSED = 10          # borsanın olağanüstü nedenle art arda kapalı kaldığı en uzun süre 5 gündür (Şubat 2023)


def _no_session(d: int) -> None:
    """Bülteni olmayan ya da boş olan gün. Yakın tarihliyse yalnız gecikmiş olabilir, ertesi gün yeniden sorulur."""
    mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('thb',?,'yok',0,?)", d, time.time())
    if d < _settled():
        cal.learn(shut=[d])


def _shut_days(src: str, gone: List[int]) -> List[int]:
    """404 dönen günlerden gerçekten dosyası olmayanlar: iki yanında okunmuş gün bulunan kısa boşluklar. Kaynak adres değiştirirse
    bütün geçmiş 404 döner; o günler "kapalı" öğrenilirse veri bir daha hiç istenmezdi."""
    ok = sorted(mdb.col("SELECT d FROM files WHERE src=? AND status='ok'", src))
    out = []
    for d in gone:
        i = bisect.bisect(ok, d)
        if 0 < i < len(ok) and len(cal.trading_days(ok[i - 1], ok[i])) - 2 <= CLOSED:
            out.append(d)
    return out


def _all_gone(src: str, gone: List[int]) -> None:
    """Art arda bu kadar iş gününün dosyası yoksa sorun günlerde değil adrestedir; hiçbir gün yazılmaz."""
    if len(gone) > CLOSED:
        raise FetchError(errors.CONTRACT, f"{len(gone)} iş gününün dosyası bulunamadı; kaynağın adresi değişmiş olabilir", source=health.SOURCES.get("bist." + src, (src,))[0])


def learn_days() -> None:
    """Açılışta takvime kesin işlem günlerini ve olağanüstü kapanışları öğretir."""
    r, old = mdb.tuples("SELECT d,status FROM files WHERE src='thb'"), _settled()
    cal.learn([d for d, s in r if s == "ok"], [d for d, s in r if s == "yok" and d < old])


def missing_days(src: str, start: int, end: int) -> List[int]:
    have = set(mdb.col("SELECT d FROM files WHERE src=? AND (status='ok' OR status='yok' AND (d<? OR fetched>?))", src, _settled(), time.time() - 86400))
    return [d for d in cal.trading_days(start, end) if d not in have]


def eod(ctx) -> str:
    """Son günlerin resmi bülteni. Dünkü dosya bir kez daha okunur: borsa ertesi sabah düzeltme yayımlayabiliyor."""
    last = cal.last_expected_eod()
    start = tr.ymd(tr.to_date(last) - dt.timedelta(days=45))
    todo = missing_days("thb", max(start, 20151130), last)
    prev = mdb.row("SELECT d,fetched FROM files WHERE src='thb' AND status='ok' ORDER BY d DESC LIMIT 1")
    if prev and prev["d"] == last and dt.datetime.fromtimestamp(prev["fetched"], cal.TZ).date() == tr.to_date(last) and cal.date() > tr.to_date(last):
        todo.append(last)
    n, gone = 0, []
    for i, d in enumerate(sorted(todo, reverse=True)):
        ctx.step(i, len(todo), tr.day(d))
        try:
            n += store_thb(bist.thb(d))
            if not i and len(todo) > 5:
                _after_eod()                 # en yeni gün ana ekranı tek başına doldurur; gerisi inerken beklenmesin
        except FetchError as e:
            if e.kind != errors.NOTFOUND or d >= tr.ymd(cal.date() - dt.timedelta(days=5)):
                if n:
                    _after_eod()             # inenler hemen kullanılsın, kalanı sonraki denemede
                raise
            gone.append(d)
            _all_gone("thb", gone)
    for d in _shut_days("thb", gone):
        _no_session(d)
    if todo:
        _after_eod()
        health.ok("bist.thb", as_of=tr.iso(last))
    return f"{len(todo)} gün, {n} satır" if todo else "güncel"


def _after_eod() -> None:
    """Ad, etkinlik ve ilk/son gün bilgisini son bültene göre tazeler."""
    last = mdb.val("SELECT MAX(d) FROM files WHERE src='thb' AND status='ok'")
    if not last:
        return
    with mdb.tx() as c:
        c.execute("""UPDATE inst SET last_d=(SELECT MAX(d) FROM bars WHERE inst=inst.id), first_d=(SELECT MIN(d) FROM bars WHERE inst=inst.id) WHERE kind IN ('EQ','ETF')""")
        c.execute("UPDATE inst SET active=CASE WHEN id IN (SELECT inst FROM bist WHERE d=?) THEN 1 ELSE 0 END WHERE kind IN ('EQ','ETF')", (last,))
    _sectors()
    inst.clear()
    ca.clear()
    surum.refresh()
    bus.publish("eod", {"d": last})
    scheduler.soon("fotograf")               # ana ekran ve tarayıcı yeni günü olağan sırasını beklemeden görsün


def backfill(ctx) -> str:
    """Geçmiş bültenler, yeniden eskiye."""
    start = max(20151130, settings.get("history_from"))
    todo = sorted(missing_days("thb", start, cal.last_expected_eod()), reverse=True)
    if not todo:
        return "tamam"
    done, n, fail = 0, 0, 0
    gone: List[int] = []             # dosyası bulunamayan günler
    run: List[int] = []              # son başarılı günden beri art arda bulunamayanlar
    with ThreadPoolExecutor(3, thread_name_prefix="thb") as ex:
        it = iter(todo)
        live = {ex.submit(bist.thb, d): d for d, _ in zip(it, range(3))}
        while live:
            f = next(as_completed(live))
            d = live.pop(f)
            try:
                n += store_thb(f.result())
                run = []
            except FetchError as e:
                if e.kind == errors.NOTFOUND:
                    gone.append(d)
                    run.append(d)
                    _all_gone("thb", run)
                elif e.kind == errors.OPEN:
                    _after_eod()
                    raise
                else:
                    fail += 1
                    log.warning("Bülten alınamadı %s: %s", d, e)
                    if fail > 25:
                        _after_eod()
                        raise
            done += 1
            try:
                ctx.step(done, len(todo), tr.day(d))
            except Exception:
                for q in live:
                    q.cancel()
                raise
            x = next(it, None)
            if x:
                live[ex.submit(bist.thb, x)] = x
    for d in _shut_days("thb", gone):
        _no_session(d)
    _after_eod()
    if done >= 250:                          # ilk yükleme: puan geçmişi fiyatlar yokken hesaplanamamıştı
        scheduler.soon("karne")
    return f"{done} gün, {n} satır" + (f", {fail} gün alınamadı" if fail else "")


# --- endeksler ----------------------------------------------------------------------------------
def members(ctx) -> str:
    """Endeks üyelikleri tarihçeli tutulur: çıkan hissenin satırı silinmez, bitiş tarihi yazılır."""
    x = bist.members()
    d = x["date"]
    old: Dict[str, Set[str]] = {}
    for i, c in mdb.tuples("SELECT idx,code FROM members WHERE d1 IS NULL"):
        old.setdefault(i, set()).add(c)
    add, end = [], []
    for i, cs in x["members"].items():
        if len(cs) < 0.5 * len(old.get(i, ())):
            quarantine("bist.endeks", i, f"Üye sayısı {len(old[i])} iken {len(cs)} geldi", cs)
            continue
        add += [(i, c, d) for c in cs if c not in old.get(i, ())]
        end += [(d, i, c) for c in old.get(i, ()) if c not in cs]
    with mdb.tx() as c:
        c.executemany("INSERT OR IGNORE INTO members(idx,code,d0,d1) VALUES(?,?,?,NULL)", add)
        c.executemany("UPDATE members SET d1=? WHERE idx=? AND code=? AND d1 IS NULL", end)
    cat = _idx_cat()
    new = [(k, *cat.get(k, (_idx_name(v), "Diğer"))) for k, v in x["index"].items() if k in cat or not inst.get("IDX:" + k)]
    inst.upsert([{"kind": "IDX", "code": k, "name": n, "ccy": "TRY", "grp": g} for k, n, g in new])
    with open(paths.CONFIG / "sektor_ek.csv", encoding="utf-8") as f:
        sec: Dict[str, str] = dict(ln.strip().split(";") for ln in f if ";" in ln and not ln.startswith("#"))
    for k, nm in list(GROUPS.items()) + list(SECTORS.items()):       # özgül sektör geneli ezer
        for c in x["members"].get(k, ()):
            sec[c] = nm
    cache.write("sektorler", sec, "Borsa İstanbul", tr.iso(d))
    _sectors()
    inst.clear()
    return f"{len(x['index'])} endeks, {len(add)} giriş, {len(end)} çıkış"


def _sectors() -> None:
    """Üyelik listesi hisse kaydından önce inebilir (ilk kurulum, halka arz); sektör her bültenden sonra da yazılır."""
    sec = (cache.read("sektorler") or ({},))[0]
    mdb.many("UPDATE inst SET sector=? WHERE sym=? AND sector IS NOT ?", [(v, "EQ:" + k, v) for k, v in sec.items()])


def _idx_cat() -> Dict[str, tuple]:
    """Kaynak endeks adlarını aksansız verir; düzgün ad ve grup config/endeksler.csv içindedir."""
    with open(paths.CONFIG / "endeksler.csv", encoding="utf-8") as f:
        return {r["kod"]: (r["ad"], r["grup"]) for r in csv.DictReader(f, delimiter=";") if r["ad"]}


def _idx_name(s: str) -> str:
    """Katalogda olmayan endeksin adı: kaynağın büyük harfli adı düzgün yazıma çevrilir."""
    return "BIST " + tr.title(s[5:]) if s.upper().startswith("BIST ") else tr.title(s)


def index_eod(ctx) -> str:
    last = cal.last_expected_eod()
    if mdb.val("SELECT 1 FROM bars WHERE inst=? AND d=? AND src=8", inst.iid("IDX:XU100"), last):
        return "güncel"
    v, cat = bist.indices(), _idx_cat()
    rows = []
    for x in v:
        base, _, suf = x["code"].partition("_")
        if suf and not (x["tr"] and suf.endswith("TLTL")):       # avro ve dolar türevleri tutulmaz, kurdan hesaplanır
            continue
        nm, grp = cat.get(base, (_idx_name(x["name"]), "Diğer"))
        rows.append((x, nm + (" Getiri" if suf else ""), "Getiri endeksi" if suf else grp))
    inst.upsert([{"kind": "IDX", "code": x["code"], "name": n, "ccy": x["ccy"] or "TRY", "grp": g} for x, n, g in rows])
    for x, _, _ in rows:
        bars.put("IDX:" + x["code"], [(x["d"], x["o"], x["h"], x["l"], x["c"], None, None)], "bistidx")
    health.ok("bist.endeks", as_of=tr.iso(v[0]["d"]))
    return f"{len(rows)} endeks, {tr.day(v[0]['d'])}"


def _gaps(days: List[int], limit: int = 45) -> int:
    """Ardışık iki gün arasında limit günden uzun boşluk sayısı."""
    ds = [tr.to_date(d) for d in sorted(days)]
    return sum(1 for a, b in zip(ds, ds[1:]) if (b - a).days > limit)


def idx_clean(v: Dict[int, float]) -> Dict[int, float]:
    """Kaynağın üç hatası: borsanın kapalı olduğu bazı günlere önceki kapanış kopyalanmış; on endeks 2010'un ikinci yarısında 100'e bölünmüş yazılı;
    bir de tek günlük imkânsız değer var (XUTUM 03.01.2000: 142 → 33 → 163)."""
    ds, out, k, p = sorted(d for d in v if cal.is_trading_day(d)), {}, 1.0, None
    for i, d in enumerate(ds):
        x = v[d] * k
        r = x / p if p else 1.0
        if 1 / 140 < r < 1 / 70 or 70 < r < 140:
            k *= 100 if r < 1 else 0.01
            x = v[d] * k
        elif not 0.5 < r < 2 and i + 1 < len(ds) and 0.7 < v[ds[i + 1]] * k / p < 1.4:
            continue
        out[d] = p = x
    return out


def _idx_chart(c: str) -> Tuple[Dict[int, float], bool]:
    """Endeksin bütün geçmişi, (gün: kapanış) ve tamam mı. Kaynak ara sıra aynı isteğe yarım yanıt verir; boşluk varsa yeniden istenir."""
    out: Dict[int, float] = {}
    for turn in range(3):
        for a, b in ((1997, 2005), (2006, 2015), (2016, cal.date().year)):
            if turn and not _gaps([d for d in out if a * 10000 - 10000 < d]):
                continue
            try:
                q = isy.chart(c, 1440, dt.datetime(a, 1, 1), dt.datetime(b, 12, 31, 23, 59))
            except FetchError as e:
                if e.kind in (errors.EMPTY, errors.NOTFOUND):      # o yıllarda endeks yoktu
                    continue
                raise
            out.update((tr.ymd(dt.datetime.fromtimestamp(t, cal.TZ)), v) for t, v in q)
        if not _gaps(list(out)):
            return idx_clean(out), True
        time.sleep(2)
    return idx_clean(out), False


def index_history(ctx) -> str:
    """Endekslerin uzun geçmişi (kapanış). XU100 1997'den başlar. Boşluğu kapanmayan endeks sonraki çalışmada yeniden denenir."""
    codes = [c for c in _idx_cat() if inst.get("IDX:" + c)]        # listedeki sıra öncelik sırasıdır
    done = set(mdb.col("SELECT k FROM kv WHERE k LIKE 'idxhist:%'"))
    todo = [c for c in codes if "idxhist:" + c not in done or _gaps(mdb.col("SELECT d FROM bars WHERE inst=?", inst.iid("IDX:" + c)))]
    n, part = 0, []
    for i, c in enumerate(todo):
        ctx.step(i, len(todo), c)
        rows, full = _idx_chart(c)
        have = set(mdb.col("SELECT d FROM bars WHERE inst=? AND src=8", inst.iid("IDX:" + c)))
        n += bars.put("IDX:" + c, [(d, None, None, None, v, None, None) for d, v in sorted(rows.items()) if d not in have], "isyidx")
        if full:
            mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "idxhist:" + c, time.time())
        else:
            part.append(c)
    return (f"{len(todo)} endeks, {n} gün" if todo else "tamam") + (f"; boşluk kalanlar: {', '.join(part[:8])}" if part else "")


def index_recent(ctx) -> str:
    """Ana endekslerin son ayı: günlük dosya kaçırılmışsa boşluk kalmasın."""
    if not inst.iid("IDX:XU100"):
        ctx.again(15)                        # yeni kurulum: endeks listesi daha inmedi
        return "endeks listesi bekleniyor"
    start = cal.date() - dt.timedelta(days=40)
    n = 0
    for c in ("XU100", "XU030", "XUTUM", "XBANK", "XUSIN", "XUHIZ", "XUMAL", "XUTEK"):
        i = inst.iid("IDX:" + c)
        if not i:
            continue
        have = set(mdb.col("SELECT d FROM bars WHERE inst=? AND d>=?", i, tr.ymd(start)))
        last = cal.last_expected_eod()
        if all(d in have for d in cal.trading_days(tr.ymd(start), last)):
            continue
        q = isy.chart(c, 1440, dt.datetime.combine(start, dt.time()), dt.datetime.combine(tr.to_date(last), dt.time(23, 59)))
        rows = [(tr.ymd(dt.datetime.fromtimestamp(t, cal.TZ)), None, None, None, v, None, None) for t, v in q]
        n += bars.put("IDX:" + c, [r for r in rows if r[0] not in have and r[0] <= last], "isyidx")
    return f"{n} gün tamamlandı"


# --- sermaye işlemleri -----------------------------------------------------------------------------
def corporate(ctx) -> str:
    """Bu yıl ve gelecek yıl her gün, geçmiş yıllar bir kez."""
    y = cal.date().year
    done = set(mdb.col("SELECT d FROM files WHERE src='ca' AND status='ok'"))
    years = [y, y + 1] + [q for q in range(y - 1, 2000, -1) if q not in done]
    n = 0
    for i, q in enumerate(years):
        ctx.step(i, len(years), str(q))
        v = isy.corporate_actions(q)
        old = mdb.val("SELECT COUNT(*) FROM ca WHERE d BETWEEN ? AND ?", q * 10000, q * 10000 + 1231)
        if q < y and not v:                                          # her geçmiş yılda işlem var; boş liste kalıcı yazılırsa o yıl bir daha sorulmaz
            quarantine("isy.ca", str(q), "Geçmiş yıl için boş liste geldi", [])
            continue
        if q <= y and old and len(v) < old * 0.7:
            quarantine("isy.ca", str(q), f"{old} kayıt varken {len(v)} geldi", [])
            continue
        rows = [(x["code"], x["d"], x["typ"], x["paid"] or None, x["bonus"] or None, x["cash"] or None, x["cash_net"] or None, x["price"], x["cap0"], x["cap1"], x["factor"],
                 " · ".join(p for p in (x["descr"], x["note"]) if p), "İş Yatırım", None) for x in v]
        with mdb.tx() as c:
            c.execute("DELETE FROM ca WHERE d BETWEEN ? AND ? AND src='İş Yatırım'", (q * 10000, q * 10000 + 1231))
            c.executemany("INSERT OR REPLACE INTO ca(code,d,typ,paid,bonus,cash,cash_net,price,cap0,cap1,factor,descr,src,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            if q < y:
                c.execute("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES('ca',?,'ok',?,?)", (q, len(rows), time.time()))
            tg = {(x["code"], x["target_d"]): x for x in v if x["target"] and x["target_d"]}
            c.executemany("INSERT OR IGNORE INTO target(code,d,rec,px,upside,src) VALUES(?,?,?,?,?,'İş Yatırım')", [(k[0], k[1], x["rec"], x["target"], x["upside"]) for k, x in tg.items()])
        n += len(rows)
    ca.load_extra()
    if surum.refresh():
        bus.publish("eod", {"d": surum.last()})
        scheduler.soon("kalite")             # yeni gelen kayıt karantinadaki uyarıyı kaldırabilir
    return f"{len(years)} yıl, {n} kayıt"


def _repeated(rows: List[tuple]) -> Set[int]:
    """Kaynağın istenen gün yerine eski bir günün oranlarını verdiği günler; yeni gelenler ve onların komşusu olan kayıtlı günler.
    Gerçek komşu günlerde oranların en çok %6'sı aynı kalıyor."""
    new = {x[1] for x in rows}
    lo, hi = (tr.ymd(tr.to_date(d) + dt.timedelta(days=n)) for d, n in ((min(new), -60), (max(new), 10)))
    by: Dict[int, Dict[str, float]] = {}
    for c, d, r in mdb.tuples("SELECT code,d,ratio FROM yab WHERE d BETWEEN ? AND ?", lo, hi) + rows:
        if r:
            by.setdefault(d, {})[c] = r
    same = lambda p, q: len(q) > 100 and sum(p.get(c) == r for c, r in q.items()) > len(q) / 2
    return {max(d, k) for d in new for k in by if k != d and d in by and same(by[min(d, k)], by[max(d, k)])}


def foreign(ctx) -> str:
    """Yabancı payı. Kaynak bir çağrıda iki günü verir."""
    last = cal.last_expected_eod()
    have = set(mdb.col("SELECT DISTINCT d FROM yab"))
    days = cal.trading_days(tr.ymd(tr.to_date(last) - dt.timedelta(days=400)), last)
    recent, old = days[-15:], [d for i, d in enumerate(days[:-15]) if i % 5 == 0]        # son 3 hafta günlük, öncesi haftalık
    gone = set((cache.read("yab_yok") or ([],))[0])                                       # kaynağın kendisinde bozuk duran eski günler
    todo = [d for d in recent + old[::-1] if d not in have and d not in gone]
    todo.sort(reverse=True)
    pairs = [(todo[i + 1] if i + 1 < len(todo) else todo[i], todo[i]) for i in range(0, len(todo), 2)]
    n = 0
    for i, (a, b) in enumerate(pairs):
        ctx.step(i, len(pairs), tr.day(b))
        v = isy.foreign(a, b)
        rows = [(x["code"], d, r) for x in v for d, r in ((a, x["a"]), (b, x["b"])) if r is not None]
        if len(rows) < 300:
            continue
        bad = _repeated(rows)
        if bad:
            log.warning("Yabancı payı: kaynak %s için eski bir günün verisini verdi, atlandı", ", ".join(map(tr.iso, sorted(bad))))
            rows = [x for x in rows if x[1] not in bad]
            mdb.many("DELETE FROM yab WHERE d=?", [(d,) for d in bad])                    # geçmiş yeniden eskiye iner: kopya olduğu, asıl gün gelince anlaşılır
            if min(bad) < recent[0]:                                                      # üç haftada düzelmeyen gün bir daha sorulmaz
                gone |= {d for d in bad if d < recent[0]}
                cache.write("yab_yok", sorted(gone), src="İş Yatırım")
        n += mdb.many("INSERT OR REPLACE INTO yab(code,d,ratio) VALUES(?,?,?)", rows)
        if i == 0:
            inst.name_stocks({x["code"]: x["name"] for x in v if x["name"]})
    if pairs:
        health.ok("isy.yab", as_of=tr.iso(last))
    return f"{len(todo)} gün, {n} satır" if todo else "güncel"


def companies(ctx) -> str:
    """KAP şirket listesi: tam unvan, şehir, denetçi."""
    v = kap.companies()
    n = 0
    for x in v:
        for c in x["codes"]:
            r = inst.get("EQ:" + c)
            if r:
                m = dict(r["meta"], oid=x["oid"], title=x["title"], city=tr.title(x["city"]), auditor=x["auditor"], link=x["link"])
                mdb.ex("UPDATE inst SET meta=? WHERE id=?", json.dumps(m, ensure_ascii=False), r["id"])
                n += 1
    inst.clear()
    inst.name_stocks()
    if not n:
        ctx.again(300)                       # yeni kurulum: bülten daha inmedi, hisselerin kaydı yok
    return f"{len(v)} şirket, {n} hisse eşleşti"


# --- KAP bildirimleri ----------------------------------------------------------------------------------
def store_kap(rows: List[dict]) -> List[int]:
    """Yeni bildirimlerin numaralarını döndürür."""
    if not rows:
        return []
    old = set()
    ids = [r["idx"] for r in rows]
    for i in range(0, len(ids), 500):
        q = ids[i:i + 500]
        old |= set(mdb.col(f"SELECT idx FROM kap WHERE idx IN ({','.join('?' * len(q))})", *q))
    with mdb.tx() as c:
        c.executemany("""INSERT OR REPLACE INTO kap(idx,ts,d,title,subject,summary,cls,typ,cat,codes,related,late,attach,year,period,fold) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      [(r["idx"], r["ts"], r["d"], r["title"], r["subject"], r["summary"], r["cls"], r["typ"], r["cat"], ",".join(r["codes"]), ",".join(r["related"]), r["late"], r["attach"],
                        r["year"], str(r["period"]) if r["period"] is not None else None, tr.fold(f"{r['title']} {r['subject']} {r['summary']} {' '.join(r['codes'])}")) for r in rows])
        c.executemany("INSERT OR IGNORE INTO kap_sym(code,idx) VALUES(?,?)", [(k, r["idx"]) for r in rows for k in set(r["codes"] + r["related"])])
    return [i for i in ids if i not in old]


def kap_poll(ctx) -> str:
    """Bugünün bildirimleri. Önce hafif uç yoklanır, yenisi yoksa büyük liste istenmez."""
    top = kap.latest()
    last = mdb.val("SELECT MAX(idx) FROM kap", default=0)
    if top and last and max(x["idx"] for x in top) <= last:
        health.ok("kap", as_of=top[0]["ts"])
        return "yeni bildirim yok"
    t = cal.date()
    prev = mdb.val("SELECT MAX(d) FROM kap", default=tr.ymd(t))
    a = max(tr.to_date(prev), t - dt.timedelta(days=4))
    v = kap.disclosures(a, t)
    new = store_kap(v)
    by = {r["idx"]: r for r in v}
    if last and new:
        bus.publish("kap", {"items": [{k: by[i][k] for k in ("idx", "ts", "title", "subject", "summary", "cls", "codes")} for i in sorted(new)[-40:]]})
        _reports([by[i] for i in new])
    if v:
        health.ok("kap", as_of=max(x["ts"] for x in v))
    return f"{len(new)} yeni bildirim"


def _reports(rows: List[dict]) -> None:
    """Yeni bilanço gelen şirketin mali tabloları yeniden istenir."""
    cs = {c for r in rows if r["cls"] == "FR" and "Finansal Rapor" in (r["subject"] or "") for c in r["codes"]}
    mdb.many("UPDATE fin_state SET stale=1 WHERE code=?", [(c,) for c in cs])


def kap_backfill(ctx) -> str:
    """Geçmiş günlerin bildirimleri, parça parça. KAP art arda isteklerde sınır koyuyor; sınıra dayanılırsa canlı akış da durur,
    bu yüzden her turda en çok 60 gün istenir ve turlar arasında ara verilir."""
    n = settings.get("kap_days")
    end = cal.date() - dt.timedelta(days=1)
    have = set(mdb.col("SELECT d FROM kap_days"))
    todo = [d for d in (end - dt.timedelta(days=i) for i in range(n)) if tr.ymd(d) not in have]
    tot, left = 0, len(todo) - 60
    todo = todo[:60]
    for i, d in enumerate(todo):
        ctx.step(i, len(todo), d.isoformat())
        v = kap.disclosures(d, d)
        if not v and cal.is_trading_day(d):                          # iş gününde hiç bildirim olmaması mümkün değil; yazılırsa o gün bir daha sorulmaz
            raise FetchError(errors.EMPTY, f"{tr.day(tr.ymd(d))} günü", source="KAP")
        store_kap(v)
        tot += len(v)
        mdb.ex("INSERT OR REPLACE INTO kap_days(d,n,fetched) VALUES(?,?,?)", tr.ymd(d), len(v), time.time())
        if d.weekday() < 5:
            ctx.sleep(5)
    if left > 0:
        ctx.again(1500)
    return f"{len(todo)} gün, {tot} bildirim" + (f", {left} gün kaldı" if left > 0 else "") if todo else "tamam"


# --- ABD sembolleri ve fonlar --------------------------------------------------------------------------
def us_symbols(ctx) -> str:
    """ABD'de işlem gören pay ve fonların adları. Fiyatları ekran açılınca istenir."""
    v = nasdaq.symbols()
    was = {c: json.loads(m) if m else {} for c, m in mdb.tuples("SELECT code,meta FROM inst WHERE kind='US'")}         # sektör ve büyüklük şirket dizininden gelir, korunur
    n = inst.upsert([{"kind": "US", "code": x["code"], "name": x["name"], "ccy": "USD", "grp": "ABD fonu" if x["etf"] else "ABD borsa tahvili" if x.get("debt") else "ABD hissesi", "meta": {**was.get(x["code"], {}), "exch": x["exch"]}} for x in v if "ord" not in was.get(x["code"], {})])
    return f"{n} sembol"


FON_TUR = {"YAT": "Yatırım fonu", "EMK": "Emeklilik fonu", "BYF": "Borsa yatırım fonu"}


def funds(ctx) -> str:
    """TEFAS fonlarının dönem getirileri, tür başına tek çağrı."""
    n = 0
    for i, t in enumerate(FON_TUR):
        ctx.step(i, 3, FON_TUR[t])
        v = tefas.returns(t)
        if t != "BYF" and len(v) < 0.6 * mdb.val("SELECT COUNT(*) FROM funds WHERE typ=?", t, default=0):
            quarantine("tefas", t, f"Fon sayısı {len(v)} adede düştü", [])
            continue
        now = time.time()
        with mdb.tx() as c:
            c.executemany("""INSERT INTO funds(code,name,typ,cat,risk,r1m,r3m,r6m,ytd,r1y,r3y,r5y,fold,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(code) DO UPDATE SET name=excluded.name, typ=excluded.typ, cat=excluded.cat, risk=excluded.risk, r1m=excluded.r1m, r3m=excluded.r3m, r6m=excluded.r6m, ytd=excluded.ytd,
                r1y=excluded.r1y, r3y=excluded.r3y, r5y=excluded.r5y, fold=excluded.fold, updated=excluded.updated""",
                          [(x["code"], fund.nice(x["name"]), t, x["cat"], x["risk"], x["r1m"], x["r3m"], x["r6m"], x["ytd"], x["r1y"], x["r3y"], x["r5y"], tr.fold(f"{x['code']} {x['name']}"), now) for x in v])
        inst.upsert([{"kind": "FON", "code": x["code"], "name": fund.nice(x["name"]), "grp": x["cat"] or FON_TUR[t], "ccy": "TRY", "active": x["open"] or t != "YAT"} for x in v])
        n += len(v)
    return f"{n} fon"


# --- vadeli, tahvil, eurobond ----------------------------------------------------------------------------
def _daily(ctx, src: str, days: int, store, title: str) -> str:
    """Eksik günleri yeniden eskiye indirir; dosyası olmayan eski gün bir daha sorulmaz."""
    last = cal.last_expected_eod()
    todo = sorted(missing_days(src, tr.ymd(tr.to_date(last) - dt.timedelta(days=days)), last), reverse=True)
    n = k = 0
    gone, run = [], []
    for i, d in enumerate(todo):
        ctx.step(i, len(todo), tr.day(d))
        try:
            m = store(d)
            run = []
        except FetchError as e:
            if e.kind == errors.NOTFOUND and d < tr.ymd(cal.date() - dt.timedelta(days=5)):
                gone.append(d)
                run.append(d)
                _all_gone(src, run)
                continue
            if e.kind in (errors.NOTFOUND, errors.CONTRACT, errors.EMPTY):
                k += 1
                continue
            raise
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES(?,?,'ok',?,?)", src, d, m, time.time())
        n += m
    for d in _shut_days(src, gone):
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES(?,?,'yok',0,?)", src, d, time.time())
    if todo and n:
        health.ok("bist." + src, as_of=tr.iso(todo[0]))
        bus.publish("eod", {"src": src})
    return (f"{len(todo)} gün, {n} {title}" + (f", {k} gün henüz yok" if k else "")) if todo else "güncel"


def viop(ctx) -> str:
    cols = ("d", "code", "typ", "cls", "und", "expiry", "cp", "strike", "settle", "prev", "o", "l", "h", "c", "vwap", "val", "vol", "trades", "oi", "oi_chg")

    def store(d):
        v = bist.viop(d)
        mdb.many(f"INSERT OR REPLACE INTO viop({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [tuple(x[c] for c in cols) for x in v if x["typ"] == "F" or x["vol"] or x["oi"]])
        if d == cal.last_expected_eod():
            inst.upsert([{"kind": "FUT", "code": x["code"], "name": f"{opt.und(x['und'])['name']} vadeli {tr.day(x['expiry'])}", "grp": x["cls"], "ccy": "TRY", "last_d": x["expiry"], "meta": {"und": x["und"]}} for x in v if x["typ"] == "F"])
        return len(v)
    r = _daily(ctx, "viop", 380, store, "sözleşme")
    mdb.ex("UPDATE inst SET active=0 WHERE kind='FUT' AND last_d<?", cal.today())
    opt.iv_all()                        # örtük oynaklık geçmişi: yalnız yeni günler hesaplanır, ekran beklemez
    return r


def ttb(ctx) -> str:
    cols = ("d", "isin", "code", "market", "ccy", "dtm", "px", "yld", "cyld", "val", "trades", "s", "acc", "kup", "ratio")

    def store(d):
        v = bist.ttb(d)
        return mdb.many(f"INSERT OR REPLACE INTO ttb({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [tuple(x[c] for c in cols) for x in v if x["isin"]])
    r = _daily(ctx, "ttb", 380, store, "satır")
    bonds.register()                    # yeni ISIN'ler aramada ve DES'te çalışsın
    return r


def eurobonds(ctx) -> str:
    """Son iş günü, ardından karşılaştırma için eksik geçmiş günler (çalışma başına en çok dört)."""
    r = _eurobond_day()
    got = bonds.eb_backfill(ziraat.eurobonds)
    return r + (f"; {len(got)} geçmiş gün eklendi" if got else "")


def _eurobond_day() -> str:
    """Son iş gününün eurobond fiyatları; her gün bir satır birikir. Kaynak sabah fiyatlamadan önce bütün fiyatları 0 verir; o liste sayılmaz."""
    for d in (cal.today(), cal.prev_trading_day(cal.today())):
        if mdb.val("SELECT 1 FROM kv WHERE k=?", f"eurobond:{d}"):
            return "güncel"
        try:
            v = ziraat.eurobonds(d)
        except FetchError as e:
            if e.kind in (errors.EMPTY, errors.NOTFOUND):
                continue
            raise
        v = [x for x in v if (x["bid_yld"] or 0) > 0 or (x["ask_yld"] or 0) > 0]
        if len(v) >= 10:
            cache.write(f"eurobond:{d}", v, "Ziraat Bankası", tr.iso(d))
            inst.upsert([{"kind": "EUB", "code": x["isin"], "name": f"Hazine {x['ccy']} {tr.day(x['maturity'])}", "ccy": x["ccy"], "grp": "Eurobond", "last_d": x["maturity"]} for x in v])
            return f"{len(v)} tahvil, {tr.day(d)}"
    return "yayımlanmadı"

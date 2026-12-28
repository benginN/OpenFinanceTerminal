"""Türkiye'ye özgü işler: ödünç pay piyasası, halka arz başvuruları, şirketlerin aylık sayıları."""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Dict, List, Sequence

from ..core import bus, cache, cal, health, tr
from ..core.db import mdb
from ..core.errors import NOTFOUND, FetchError
from ..model import arz, hisse, kapx, nabiz as nb
from ..sources import spk, takasbank

log = logging.getLogger("bt.jobs.turkiye")
ODUNC_GUN = 260       # ödünç, açığa satışın açık olduğu kaç seans geriye alınır: bir yıl kadar
ODUNC_TUR = 45        # bir turda en çok bu kadar günün açık ödüncü sorulur
ODUNC_PARCA = 58      # oranlar bu kadar takvim günlük dosyalarla gelir; bir turda en çok üçü
NABIZ_GERI = 800      # gün; aylık bildirimler bu kadar geriye okunur: iki yıl ve geçen yılın aynı ayı
NABIZ_TUR = 40        # bir turda en çok bu kadar bildirim
NABIZ_ARA = 3.5       # sn; KAP istekleri arasında en az


def _eksik(src: str, gunler: Sequence[int]) -> List[int]:
    """Daha alınmamış günler, verilen sırada. Kendi gününde alınmış dosya ertesi gün bir kez daha okunur: akşamki düzeltmeler girsin."""
    var = {d for d, f in mdb.tuples("SELECT d,fetched FROM files WHERE src=?", src) if d == cal.today() or tr.ymd(dt.datetime.fromtimestamp(f, cal.TZ)) > d}
    return [d for d in gunler if d not in var]


def _dosya(src: str, d: int, n: int) -> None:
    """Gün alındı. Boş gelen yakın gün yazılmaz: daha yayımlanmamış olabilir, sonraki turda yeniden sorulur."""
    if n or d < tr.ymd(cal.date() - dt.timedelta(days=5)):
        mdb.ex("INSERT OR REPLACE INTO files(src,d,status,rows,fetched) VALUES(?,?,?,?,?)", src, d, "ok" if n else "yok", n, time.time())


def odunc(ctx) -> str:
    """Payı ödünç almanın oranı ve geri verilmemiş ödünç. Yalnız bültende açığa satış görülen günler sorulur: seans olmayan günün ve açığa satışın yasak olduğu dönemin
    isteğini kaynak yanıtsız bekletiyor. Önce son günler, sonra geçmiş."""
    gun = [r[0] for r in hisse.short_market() if r[4] >= 20][-ODUNC_GUN:][::-1]
    if not gun:
        return "açığa satış verisi yok"
    oran, acik = _eksik("odunc", gun), _eksik("acik", gun)
    bugun, n = acik[:ODUNC_TUR], 0
    top = len(bugun) + min(3, 1 + len(oran) // 40) if oran else len(bugun)
    kalan, tur = list(oran), 0

    def parca() -> None:
        """Eksik oranların en yeni parçası, tek dosyada."""
        nonlocal kalan, n, tur
        b = kalan[0]
        a = min(d for d in kalan if d > tr.ymd(tr.to_date(b) - dt.timedelta(days=ODUNC_PARCA)))
        ctx.step(tur + (len(bugun) if tur else 0), top, f"oranlar, {tr.day(a)} – {tr.day(b)}")
        v = takasbank.gunluk(a, b)
        mdb.many("""INSERT INTO odunc(code,d,oran,lo,hi,adet,tutar,n) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(code,d) DO UPDATE SET
                 oran=excluded.oran, lo=excluded.lo, hi=excluded.hi, adet=excluded.adet, tutar=excluded.tutar, n=excluded.n""", v)
        say: Dict[int, int] = {}
        for x in v:
            say[x[1]] = say.get(x[1], 0) + 1
        for d in [d for d in kalan if d >= a]:
            _dosya("odunc", d, say.get(d, 0))
        kalan, n, tur = [d for d in kalan if d < a], n + len(v), tur + 1
    if kalan:
        parca()
    for i, d in enumerate(bugun):
        ctx.step(tur + i, top, f"açık ödünç, {tr.day(d)}")
        v = takasbank.acik(d)
        with mdb.tx() as c:
            c.execute("UPDATE odunc SET acik=NULL,acik_tl=NULL WHERE d=?", (d,))                # yeniden okunan günde listeden düşen hissenin eski sayısı kalmasın
            c.executemany("INSERT INTO odunc(code,d,acik,acik_tl) VALUES(?,?,?,?) ON CONFLICT(code,d) DO UPDATE SET acik=excluded.acik, acik_tl=excluded.acik_tl", [(k, d, q, t) for k, q, t in v])
        _dosya("acik", d, len(v))
        n += len(v)
    while kalan and tur < 3:
        parca()
    left = len(kalan) + len(acik[ODUNC_TUR:])
    if left:
        ctx.again(1800)
    if n:
        health.ok("takasbank", as_of=tr.iso(mdb.val("SELECT MAX(d) FROM files WHERE src='acik' AND status='ok'") or gun[0]))
        bus.publish("eod", {"src": "odunc"})
    return (f"{n} satır" + (f", {left} gün kaldı" if left else "")) if oran or acik else "güncel"


def halka_arz(ctx) -> str:
    """SPK'da halka arz için sıra bekleyenler. Listeden çıkanın başvuru günü saklanır: borsaya geldiğinde kaç ay beklediği ondan bulunur."""
    r = cache.read(arz.LISTE)
    gun, v = spk.liste()
    y = arz.birlestir(r[0] if r else None, gun, v, cal.today())
    cache.write(arz.LISTE, y, "SPK")
    health.ok("spk", as_of=tr.iso(y["gun"]))
    if not r or r[0]["gun"] != y["gun"]:
        bus.publish("eod", {"src": "arz"})
    return f"{len(v)} şirket, liste {tr.day(y['gun'])}"


def _ek(oid: str) -> list:
    """Ekin satırları. Okunamayan tek bir PDF sıradaki bildirimleri durdurmasın."""
    b = kapx.attachment(oid)
    try:
        return kapx.pdf_lines(b, 8)
    except Exception:
        log.exception("KAP eki okunamadı: %s", oid)
        return []


def _oku(ctx, code: str, idx: int, d: int) -> tuple:
    """Bildirimin ayı ve sayıları; gövdesinde yoksa eklerinde aranır (en çok iki)."""
    x = kapx.notice(idx)
    ctx.sleep(NABIZ_ARA)
    metin = "\n".join([x["summary"] or ""] + [str(b["x"]) for b in x["body"] if b["t"] in ("h", "p")])
    ay, v = nb.coz(code, metin, [r for b in x["body"] if b["t"] == "tb" for r in b["x"]], d)
    for ek in nb.ekler(x["files"])[:2] if any(o.bicim == "tablo" for o in nb.SIRKET[code][1]) else ():
        if v:
            break
        ay, v = nb.coz(code, metin, _ek(ek["id"]), d)
        ctx.sleep(NABIZ_ARA)
    return ay, v


def nabiz(ctx) -> str:
    """Şirketlerin aylık sayıları: KAP arşivindeki bildirimlerden daha okunmamış olanlar, yeniden eskiye. Sayısı ekteyse ek de indirilir."""
    sira = nb.bekleyen(tr.ymd(cal.date() - dt.timedelta(days=NABIZ_GERI)))
    n = bos = 0
    neden = ""
    try:
        for d, idx, code in sira[:NABIZ_TUR]:
            ctx.step(n, min(len(sira), NABIZ_TUR), f"{code}, {tr.day(d)}")
            try:
                with kapx._turn:                              # KAP'tan aynı anda tek iş okur
                    ay, v = _oku(ctx, code, idx, d)
            except FetchError as e:
                if e.kind != NOTFOUND:
                    raise
                ay, v = None, {}                              # silinmiş bildirim: bir daha sorulmaz
            nb.sakla(code, idx, ay, v)
            n, bos = n + 1, bos + (not v)
    except FetchError as e:
        if not n:
            raise
        neden = e.message()
    left = len(sira) - n
    if left:
        ctx.again(3600 if neden else 1800)
    if n:
        bus.publish("eod", {"src": "nabiz"})
    return (f"{n} bildirim okundu" + (f", {bos} tanesinde sayı bulunamadı" if bos else "") + (f", {left} bildirim kaldı" if left else "") + (f". Durdu: {neden}" if neden else "")) if n else "yeni bildirim yok"

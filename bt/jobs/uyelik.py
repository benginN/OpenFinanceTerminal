"""Dünya endekslerinin üye listeleri: her liste ayda bir, Vikipedi'den. Ekranlar bu işi beklemez, eldeki listeyi gösterir."""
from __future__ import annotations

import time
from typing import Dict, List, Tuple

from ..core import cache, errors, health
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..model import uyelik
from ..model.uyelik import Endeks
from ..sources import vikipedi
from .ingest import quarantine

AY, HAFTA = 30 * 86400, 7 * 86400
SABIR = 600                          # saniye; sunucu bundan uzun beklememizi isterse iş sonraya kalır


def due(ix: Endeks, st: Dict[str, dict], now: float, dizin: float) -> bool:
    """Hiç okunmamış, ayı dolmuş, bozuk gelip haftası dolmuş; ya da eksik üyeleri olup şirket dizini sonradan yenilenmiş liste"""
    x = st.get(ix.id)
    return not x or now - x["at"] > (HAFTA if x.get("bad") else AY) or bool(x.get("miss")) and dizin > x["at"]


def lists(ctx) -> str:
    """Süresi gelen listeler. Sayfalar dile göre toplu istenir: hepsi birden yaklaşık 12 istek, aralarında en az 15 saniye. Sunucu beklememizi isterse söylediği
    süre ve 5 saniye daha beklenir, aralık iki katına çıkar. İkinci kez isterse, süreyi söylemezse ya da çok uzunsa kalanlar altı saat sonra kaldığı yerden sürer."""
    dizin = mdb.val("SELECT fetched FROM kv WHERE k='dizin'", default=0)
    if not dizin or not mdb.val("SELECT 1 FROM inst WHERE kind='US' AND grp='ABD hissesi' LIMIT 1"):
        ctx.again(1800)
        return "şirket dizini bekleniyor"
    v, now = cache.read(uyelik.TUR), time.time()
    st: Dict[str, dict] = v[0] if v else {}
    todo: Dict[str, List[Endeks]] = {}
    for ix in uyelik.every():
        if due(ix, st, now, dizin):
            todo.setdefault(ix.lang, []).append(ix)
    if not todo:
        return "güncel"
    parts: List[Tuple[str, List[Endeks]]] = [(k, xs[i:i + vikipedi.BATCH]) for k, xs in todo.items() for i in range(0, len(xs), vikipedi.BATCH)]
    left, n, slow, bad = sum(len(p) for _, p in parts), 0, False, []
    D: Dict[tuple, uyelik.Dizin] = {}
    try:
        for j, (lang, part) in enumerate(parts):
            ctx.step(j, len(parts), ", ".join(ix.name for ix in part[:3]))
            try:
                got = vikipedi.pages([ix.page for ix in part], lang)
            except FetchError as e:
                if e.kind != errors.RATE or slow or not 0 < e.retry_after <= SABIR:
                    raise
                slow = True
                vikipedi.pace(2 * vikipedi.GAP)
                ctx.sleep(e.retry_after + 5)
                got = vikipedi.pages([ix.page for ix in part], lang)
            for ix in part:
                left -= 1
                try:
                    p = got.get(ix.page)
                    if not p:
                        raise FetchError(errors.CONTRACT, f"{ix.name}: {lang}.wikipedia.org'da “{ix.page}” sayfası yok", source="Vikipedi")
                    if ix.ms not in D:
                        D[ix.ms] = uyelik.Dizin(ix.ms)
                    r = uyelik.read(ix, p, D[ix.ms])
                    log.info("%s: %s", ix.name, uyelik.put(ix, r))
                    st[ix.id] = {"at": now, "miss": len(r["miss"])}
                    n += 1
                except FetchError as e:
                    st[ix.id] = {"at": now, "miss": 1, "msg": e.detail, "bad": int(e.kind == errors.CONTRACT)}
                    log.info("%s üyeleri yazılmadı: %s", ix.name, e.detail)
                    if e.kind == errors.CONTRACT:
                        bad.append(e.detail)
                        quarantine("wiki", ix.id, e.detail, "")
            cache.write(uyelik.TUR, st, src="Vikipedi")
    except errors.Offline:                                       # çevrimdışı kip ya da kullanıcının kapattığı kaynak: bozukluk değil
        raise
    except FetchError as e:
        if e.kind not in (errors.RATE, errors.OPEN):
            health.fail("wiki", e)
            raise
        if e.kind == errors.RATE:
            health.fail("wiki", e)
        ctx.again(max(6 * 3600, e.retry_after + 5))
        return f"{n} liste; Vikipedi beklememizi istedi, {left} liste sonraya kaldı"
    finally:
        vikipedi.pace(vikipedi.GAP)
    if bad:
        health.fail("wiki", FetchError(errors.CONTRACT, "; ".join(bad) + ". Eldeki listeler korunuyor", source="Vikipedi"))
    else:
        health.ok("wiki")
    out = sum(1 for x in st.values() if x.get("msg") and not x.get("bad"))
    return f"{n} liste" + (f", {len(bad)} sayfa okunamadı" if bad else "") + (f", {out} endeksin sayfası eski ya da eksik" if out else "")

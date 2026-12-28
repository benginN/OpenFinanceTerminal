"""Ana ekranın tepesi: endeksin günü ve onu taşıyanlar, günün üç cümlesi, olağan dışı hareketler, keşif kartları.

Cümleler bt/model/bugun.py'de, kartlar _kesif.py'de arka planda hesaplanıp saklanır; burada yalnız okunur. Hazır olmayan parça beklenmez, hesap bitince ekran kendiliğinden yenilenir.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Tuple

from .. import dil
from ..core import cache, cal, tr
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..model import borsa, bugun, gun, inst, kiyas, quotes, yurtdisi
from . import ui as U
from ._pazar import Pazar, bist_snap, foreign

NOTR = ("faiz", "oynaklik")          # yeşil ve kırmızı yalnız fiyatın yönüdür: artan faiz iyi haber gibi okunmasın
PARCA = [("bugun", "Bugün: günün üç cümlesi"), ("sert", "Olağan dışı hareketler"), ("kesif", "Başka yerde kolay bulamayacağın")]


def _hal(b: borsa.Borsa, d: Optional[int]) -> Tuple[str, str]:
    """(acik | bugun | son, seansın sözü). Fiyat bugünün değilse saat ne derse desin gösterilen son seanstır: tatilleri program bilmez."""
    from .borsalar import _saat
    st, t = borsa.state(b)
    bugunku = bool(d) and d >= tr.ymd(borsa.local(b).date())          # type: ignore[operator]
    if st in (borsa.ACIK, borsa.ARA):
        if not bugunku:
            return "son", "Bugün işlem yok, tatil olabilir" if quotes.idle(b) else "Seans saati, ilk fiyatlar bekleniyor"
        return "acik", f"Seans açık, kapanış {_saat(t)}" if st == borsa.ACIK else f"Öğle arası, devamı {_saat(t)}"
    return "bugun" if bugunku else "son", f"Kapalı, açılış {_saat(t)}"


def _bas(b: borsa.Borsa, p: Pazar, v: Optional[dict]) -> dict:
    """Endeksin düzeyi, günün değişimi ve bu değişimi taşıyan hisseler. Endeksi kaynaklarda olmayan borsada en büyük şirketlerin ağırlıklı ortalaması."""
    q = quotes.get(b.idx) if b.idx else None
    if not q or q["px"] is None or q["pct"] is None:
        q = None
    d = q["d"] if q else p.day
    hal, soz = _hal(b, d)
    out = {"gun": f"{tr.day(d)} {gun.weekday(d)}" if d else "", "hal": hal, "seans": soz}
    if not q:
        return dict(out, ad=kiyas.average_name(b), pct=yurtdisi.grow(p.sn.values(), "pct"), cmd=f"MKT m={b.id}")
    s, cmd = "", ""
    if p.tr or p.day == d:
        try:
            s, cmd = bugun.tasi(b, d, q["pct"], p.label, v)
        except (FetchError, NoData, UserError) as e:
            log.info("%s katkıları hesaplanamadı: %s", b.id, e)
    return dict(out, ad=kiyas.short(b.idx), px=q["px"], dec=q["dec"], pct=q["pct"], cmd=f"{b.idx} GP", s=s, scmd=cmd)


def _neden(b: borsa.Borsa, rows: List[dict], d: int) -> Dict[str, Any]:
    """Hareketlerin kısa nedeni; arka planda hesaplanır, hazır değilse sütun o an görünmez."""
    try:
        from ..model import neden
    except ImportError:
        return {}
    try:
        return cache.keep("bugun:neden:" + b.id, f"{d}:" + ",".join(r["sym"] for r in rows), lambda: neden.kisa([inst.get(r["sym"]) for r in rows], d), src="Hesaplandı", wait=0) or {}
    except Exception:                                        # neden motorundaki bir hata ana ekranı kapatmasın
        log.exception("%s hareketlerinin nedeni hesaplanamadı", b.id)
        return {}


def _sert(b: borsa.Borsa, p: Pazar, v: dict) -> dict:
    rows = [{"code": dil.Ham(p.label(c)), "name": dil.Ham(p.name(c)), "sym": p.sym(c), "pct": r, "z": round(z, 1)} for c, r, z in bugun.hareketler(v, p.day, p.sn)]
    why = _neden(b, rows, p.day) if rows else {}
    for r in rows:
        if r["sym"] in why:
            r["ne"], r["cmd"] = why[r["sym"]]
    a = v.get("sert") if p.day == v["d"] else None
    return {"title": "Olağan dışı hareketler", "sub": "sıradan gününün kaç katı oynadı", "rows": rows, "why": bool(why), "cmd": f"MOST m={b.id}",
            "tip": "Hissenin sıradan bir gününün kaç katı oynadığı. Sıradan gün, önceki 60 gündeki günlük değişimlerin standart sapmasıdır (σ); listeye en az iki katı oynayanlar girer",
            "note": f"Üç katından sert oynayan şirket: {a[0]}. Son bir yılın ortalaması günde {tr.fmt(a[1], 1)}." if a else "",
            "empty": f"Bakılan {tr.fmt(len(v['sd']), 0)} şirketin hiçbiri sıradan gününün iki katından sert oynamadı." if v["sd"] else "Hisselerin geçmişi daha inmedi."}


def olaylar(c) -> List[dict]:
    """Yaklaşan önemli açıklamalar; aynı ekranda iki yerde kullanılır, bir kez okunur."""
    from .makro import siradaki                  # makro ekranları piyasa.py'yi içe aktarabilir; döngü olmasın
    if not hasattr(c, "olaylar"):
        c.olaylar = siradaki(c, 80)
    return c.olaylar


def _takvim(c, b: borsa.Borsa) -> List[Optional[dict]]:
    """Sıradaki seansın bitimine kadar açıklanacak yüksek önemli ilk veri. Yılda sekiz kez olan faiz kararı, her ay açıklanandan daha olağan dışıdır."""
    st, t = borsa.state(b)
    son = t.timestamp() + (0 if st == borsa.ACIK else 9 * 3600)
    xs = [x for x in olaylar(c) if x["onem"] == 3 and x["ccy"] == b.ccy and x["ts"] < son and (x["b"] or x["p"])]
    if not xs:
        return []
    karar = lambda x: "faiz karar" in tr.lower(x["ad"])
    x = min(xs, key=lambda x: (not karar(x), x["ts"]))
    w, bek, onc = dt.datetime.fromtimestamp(x["ts"], cal.TZ), x["b"], x["p"]
    n = (w.date() - cal.date()).days
    g = f"{'Bugün' if n == 0 else 'Yarın' if n == 1 else gun.weekday(tr.ymd(w))} {w:%H:%M}"
    s = f"{g}: {x['ad']} açıklanacak; beklenti {bek}, önceki {onc}." if bek and onc else f"{g}: {x['ad']} açıklanacak; önceki {onc}." if onc else f"{g}: {x['ad']} açıklanacak; beklenti {bek}."
    return [bugun.aday("takvim", "takvim", bugun.cek(100 * (1 - (8 if karar(x) else 12) / bugun.YIL), 8), s, "ECO", "Ölçü: bu verinin yılda kaç kez açıklandığı; seyrek olan daha olağan dışıdır", f"takvim:{x['ts']:.0f}")]


def blok(c, b: borsa.Borsa, var: set, p: Optional[Pazar] = None) -> Optional[dict]:
    """Ekranın en üstündeki bölüm. var: gizlenmemiş parçalar."""
    if not var & {k for k, _ in PARCA}:
        return None
    if p is None:
        try:
            d, sn = bist_snap() if b.id == "TR" else foreign(b)
        except NoData:
            return None
        p = Pazar(b, d, sn, "EQ:" if b.id == "TR" else "US:" if b.id == "US" else "INT:")
    v = bugun.oku(b)
    out: Dict[str, Any] = {}
    if "bugun" in var:
        out["bas"] = _bas(b, p, v)
        if v:
            xs = bugun.sec(v["aday"] + bugun.canli(b) + _takvim(c, b), once=[x for _, x in v.get("once") or []])
            out["cum"] = [{"s": x["s"], "cmd": x["cmd"], "tip": f"{x['tip']}. Olağan dışılık {tr.fmt(x['p'], 0)} / 100", "notr": x["k"] in NOTR} for x in xs]
            if not xs:
                out["not"] = "Sakin bir gün: bakılan ölçülerin hiçbiri kendi geçmişine göre uçta değil."
            elif out["bas"]["hal"] == "acik":
                out["not"] = f"Cümleler {tr.day(v['d'], False)} kapanışına göre."
        else:
            out["not"] = "Günün cümleleri hazırlanıyor; bitince ekran kendiliğinden yenilenir."
    if "sert" in var and v:
        out["sert"] = _sert(b, p, v)
    if "kesif" in var:
        from . import _kesif                     # strateji ekranını içe aktarıyor; döngü olmasın
        rows = _kesif.oku(b)
        if rows:
            out["kart"] = {"title": PARCA[2][1], "rows": rows}
    return U.custom("bugun", out) if out else None

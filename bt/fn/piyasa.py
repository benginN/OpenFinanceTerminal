"""Piyasa ekranları: TOP BIST IMAP MOST IMOV BRD RRG CACS HARZ"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from .. import dil
from ..core import cache, cal, settings, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, borsa, ca, dunya, ev, inst, kiyas, market, pf, quotes, ta, uyelik, yurtdisi
from ..sources import bist, news
from . import fn
from . import ui as U
from ._ortak import ago, kap_items, live_closes, med, rets
from . import _bugun, yenilik
from ._pazar import Pazar, artan, bist_snap, bist_src, cap, eksik, endeksler, kaynak, pazar, pick, usd, uye
from .yardim import invite

SETS = [("XU030", "BIST 30"), ("XU050", "BIST 50"), ("XU100", "BIST 100"), ("XU500", "BIST 500"), ("XYLDZ", "Yıldız Pazar"), ("", "Hepsi")]
BUGUN = "Geçmiş günler de endeksin bugünkü üyeleriyle hesaplanır."
PER = [("pct", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")]


def members(idx: str) -> Optional[set]:
    return set(mdb.col("SELECT code FROM members WHERE idx=? AND d1 IS NULL", idx)) if idx else None


def name(code: str) -> str:
    return (inst.get("EQ:" + code) or {}).get("name") or code


def universe(c, default: str = "XU100") -> Dict[str, dict]:
    """Borsa İstanbul evreni denetimi ve seçilen hisselerin canlı fiyatlı fotoğrafı."""
    ms = members(c.opt("u", "Evren", SETS, default))
    d, sn = bist_snap()
    bist_src(c, d)
    return {k: v for k, v in sn.items() if ms is None or k in ms}


def evren(c, default: str = "XU100", top: int = 0, b: Optional[borsa.Borsa] = None, lo: int = 0) -> Pazar:
    """Borsa ve evren denetimleri; seçilen hisselerin son fiyatlı fotoğrafı. Borsa İstanbul'da evren endekstir; ötekilerde top verilirse en değerli
    N şirket (piyasa değeri bilinmeyenler sona kalır), verilmezse şirket büyüklüğü, ya da o borsanın endeksleri (S&P 500, DAX). b: borsa denetimini ekran çizdiyse
    seçilen borsa. lo: bundan küçük şirketler seçenek olmaz."""
    p = pazar(c, world=True, ix=True, b=b)
    if p.tr:
        ms = members(c.opt("u", "Evren", SETS, default))
        return p._replace(sn={k: v for k, v in p.sn.items() if ms is None or k in ms})
    es = endeksler(p.b)
    if top:
        u = c.opt("u", "Evren", [(str(x), f"En değerli {x}") for x in (50, 100, 200, 500)] + es, str(top))
        return uye(c, p, u) if not u.isdigit() else p._replace(sn=dict(sorted(p.sn.items(), key=lambda t: (-(cap(p, t[1]) or 0), -(t[1].get("val") or 0)))[:int(u)]))
    n = lambda z: sum(1 for v in p.sn.values() if (v.get("sz") or 0) >= z)
    ops = [(z, a) for z, a in (("5", "Büyük"), ("4", "Orta ve büyük"), ("3", "Küçük dahil"), ("0", "Hepsi")) if int(z) >= max(lo, 4 if p.world else 0)]
    u = c.opt("u", "Evren" if es else "Şirketler", ops + es, next((str(z) for z in (4, 3) if z >= lo and n(z) >= 80), ops[-1][0]))
    if not u.isdigit():
        return uye(c, p, u)
    z = int(u)
    return p._replace(sn={k: v for k, v in p.sn.items() if z == 0 or (v.get("sz") or (4 if p.world else 0)) >= z})


# --- TOP ----------------------------------------------------------------------------------------------------
# AYAR ekranında tek tek gizlenebilen bölümler, ekrandaki sırayla
PARCA = _bugun.PARCA + [("kutu", "Üst kutular"), ("endeks", "BIST 100 grafiği"), ("harita", "BIST 100 haritası"), ("sektor", "Sektörler"), ("hareket", "Yükselenler, düşenler ve hacim"), ("genislik", "Piyasa genişliği"), ("kap", "KAP bildirimleri"), ("haber", "Haberler"),
         ("takvim", "Yaklaşan veriler"), ("izleme", "İzleme listen"), ("dunya", "Dünya borsaları")]


def _tiles(b: borsa.Borsa) -> Optional[dict]:
    """Üst kutular: kullanıcının seçtikleri, yoksa gösterilen borsanın ülkesininkiler (ev.kutular). Fiyatı gelmeyen sembol yalnız kullanıcının listesinde yer tutar."""
    own = settings.get("top_tiles")
    if own:
        pf.live(own)
    t = []
    for q in quotes.many(ev.kutular(ev.of(b.id)) if own is None else own):
        if q["px"] is None and own is None:
            continue
        rt, sub = q["kind"] == "RT", q["pct"]
        if rt or (inst.get(q["sym"]) or {}).get("grp") == "Oynaklık":          # yeşil ve kırmızı fiyatın yönüdür; artan faiz ve oynaklık iyi haber gibi görünmesin
            sub = f"{tr.fmt((q['chg'] or 0) * 100, 0, True)} bp" if rt else tr.pct(sub, 2, True) if sub is not None else None
        t.append((q["name"].replace(" (TL)", "") if 0 < len(q["name"]) < 16 else q["code"], tr.pct(q["px"], 2) if rt else q["px"], "str" if rt else "px", sub, "str" if isinstance(sub, str) else "pct", f"{q['name'] or q['code']} · {q['src']} {tr.day(q['d']) if q['d'] else ''}" if q["px"] is not None else q["note"] or "Fiyat daha gelmedi", f"{q['sym']} GP"))
    return U.tiles(t) if t else None


def _yan(*xs) -> Optional[dict]:
    """Yan yana (blok, ağırlık); gizlenen bölüm düşer, kalanlar satırı doldurur."""
    xs = [x for x in xs if x[0]]
    return U.row(*(b for b, _ in xs), w=[w for _, w in xs]) if len(xs) > 1 else xs[0][0] if xs else None


def _alt(*bs) -> Optional[dict]:
    bs = [b for b in bs if b]
    return {"t": "stack", "blocks": bs} if bs else None


@fn("TOP", "Piyasa özeti", "Piyasa", alias=("ANA", "HOME"), topics=("quotes", "eod", "kap", "snap", "user"), refresh=60, desc="Günün ana ekranı: endeksler, sektörler, hareketliler, bildirimler, haberler, takvim")
def top(c):
    """Üst kutuların sembolleri ve hangi bölümlerin görüneceği AYAR ana ekran bölümünden seçilir."""
    b = pick(c, default=ev.ev().id)
    var = {k for k, _ in PARCA} - set(settings.get("top_hide"))
    try:
        p, yorum = pazar(c, b=b) if b.id != "TR" else None, settings.get("yorum")
    except (NoData, FetchError) as e:
        if b.id != ev.ev().id:
            raise
        return _ilk(c, b, e, var)
    out = [invite(), U.note("Terminal yenilendi: şirketler, portföyün ve piyasa için yeni ekranlar var. `YENI|Neler eklendiğini gör`") if settings.eski() and yenilik.yeni() else None, _bugun.blok(c, b, var, p) if yorum else None, _tiles(b) if "kutu" in var else None]
    haber = lambda **k: _news(c, **k) if "haber" in var else None
    takvim = lambda: _calendar(c) if "takvim" in var else None
    own, dunya = _own() if "izleme" in var else None, _borsalar() if "dunya" in var else None
    if p:
        from .borsalar import genel
        c.title, c.sub = f"Piyasa özeti: {b.country}", b.name
        ozet, ust, *alt = genel(c, p)
        if "kutu" in var or "bugun" in var and yorum:         # endeks tepede yazıyor; kalan kutular iki kutu satırı üst üste gelmesin diye grafiğin altında
            ozet = dict(ozet, items=ozet["items"][1:])
        return out + [ust, ozet] + alt + [_yan((haber(), 3), (dunya, 2)), _yan((takvim(), 1), (own, 1))]
    d, sn = market.snap(True)
    if not sn:                           # yeni kurulum: endeksin kendisi de henüz yok
        out.append(U.note("Henüz veri yok ve program çevrimdışı açılmış. İlk yükleme için --offline olmadan başlat." if os.environ.get("BT_OFFLINE") == "1" else
                          "İlk veri yüklemesi sürüyor. Ekranlar doldukça kendiliğinden yenilenir; ilerlemeyi `SRC` ekranından izleyebilirsin.", "warn"))
        return out + [haber()]
    q = quotes.get("IDX:XU100")
    c.src(q["src"], q["d"], q["status"], q["note"])
    out.append(_yan((_alt(_index_chart("XU100") if "endeks" in var else None, _harita(sn) if "harita" in var else None), 3), (_sektor(q) if "sektor" in var else None, 2)))
    vk = "val20" if any(v.get("val20") for v in sn.values()) else "val"            # ilk dakikalarda 20 günlük bülten yok: günün hacmine bakılır
    liq = [(k, v) for k, v in sn.items() if v.get("pct") is not None and (v.get(vk) or 0) > 20e6]
    mv = lambda rs: [{"code": k, "name": name(k), "px": v["px"], "pct": v["pct"], "val": v.get("val")} for k, v in rs]
    cols = [U.col("code", "Kod", "sym"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct"), U.col("val", "Hacim", "big")]
    s = sorted(liq, key=lambda t: t[1]["pct"])
    ls = [U.table(t, cols, mv(rs), search=False, csv=False, nosort=True, cmd="{code} DES") for t, rs in (("Yükselenler", s[::-1][:9]), ("Düşenler", s[:9]), ("Hacim", sorted(liq, key=lambda t: -(t[1].get("val") or 0))[:9]))] if "hareket" in var else []
    out.append(_yan(*((x, 1) for x in ls), (_genislik(sn, 1 if ls else 3) if "genislik" in var else None, 1)))
    ks = mdb.rows("SELECT * FROM kap WHERE codes<>'' AND cls IN ('ODA','FR') ORDER BY idx DESC LIMIT 14") if "kap" in var else []
    out.append(_yan((U.items("KAP: özel durum ve finansal raporlar", kap_items(ks), days=True) if "kap" in var else None, 1), (haber(), 1)))
    out.append(_yan((takvim(), 1), (_alt(own, dunya), 1)))
    return out if any(out[1:]) else U.note("Bu ekranın bütün bölümlerini gizledin. Geri getirmek için `AYAR ana ekran` yaz ya da sağ üstteki Kişiselleştir düğmesine bas.")


def _ilk(c, b: borsa.Borsa, e: Exception, var: set) -> list:
    """Kullanıcının borsası daha inmemişken: önce kaynak seçimi, seçildiyse neyin beklendiği ve gelmiş olan bölümler"""
    from ..core import kaynak as kutuk
    c.title = f"Piyasa özeti: {b.country}"
    if kutuk.sor():
        return [invite()]

    def dene(f):
        try:
            return f()
        except (NoData, FetchError):
            return None
    son = f"{e.message() if isinstance(e, FetchError) else e}. {getattr(e, 'hint', '') or ''}".strip()
    return [invite() or U.note(son, "warn"), _yan((dene(lambda: _news(c)) if "haber" in var else None, 3), (dene(lambda: _calendar(c)) if "takvim" in var else None, 2))]


def _harita(sn: Dict[str, dict]) -> dict:
    return U.tree("BIST 100 haritası", [{"l": k, "sym": "EQ:" + k, "n": name(k), "g": v.get("sector") or "Diğer", "w": v.get("mcap_s"), "c": v.get("pct"), "s": f"{tr.fmt(v.get('px'), 2)} TL"} for k, v in sn.items() if k in (members("XU100") or ())], h=236, lo=-5, hi=5)


def _sektor(q: dict) -> dict:
    every = market.sectors()
    secs = [s for s in every if s["pct"] is not None]
    if len(secs) * 2 < len(every):
        return U.note("Hisselerin dolaşımdaki pay sayısı daha alınmadı; sektörlerin değişimi onunla ağırlıklandırılır.", title="Sektörler")
    secs.sort(key=lambda s: -s["pct"])
    return U.bars("Sektörler, " + ("bugün" if not q["d"] or q["d"] == cal.today() else tr.day(q["d"], False)), [s["sector"] for s in secs], [{"name": "Değişim", "v": [s["pct"] for s in secs]}], f="pct", horiz=True, sign=True, cmds=[f"SEKT {s['sector']}" for s in secs], note="Dolaşımdaki değerle ağırlıklı, bütün hisseler.")


def _genislik(sn: Dict[str, dict], cols: int) -> dict:
    mk = [x for x in quotes.market().values() if x["val"] and x["pct"] is not None and x["code"] in sn]      # o gün işlem görmeyen hisse sayılmaz
    up, dn = sum(1 for x in mk if x["pct"] > 0), sum(1 for x in mk if x["pct"] < 0)
    ups, tot = sum(x["val"] for x in mk if x["pct"] > 0), sum(x["val"] for x in mk)
    return U.kv("Piyasa genişliği", [("Yükselen", up, "int", "", "up", "BRD"), ("Düşen", dn, "int", "", "down", "BRD"), ("Değişmeyen", len(mk) - up - dn, "int"), ("Toplam hacim", tot, "big"), ("Yükselenlerin hacim payı", ups / tot * 100 if tot else None, "pc"),
                                     ("200 gün ort. üstünde", market.above(sn.values(), "sma200"), "pc", "Fiyatı 200 günlük ortalamasının üstünde olan hisselerin oranı"), ("50 gün ort. üstünde", market.above(sn.values(), "sma50"), "pc"), ("Medyan F/K", market.typical(sn, "fk"), "x"), ("Medyan PD/DD", market.typical(sn, "pddd"), "x")], cols=cols)


def _borsalar() -> Optional[dict]:
    """İzlenen ve büyük borsaların günü; hepsi BORS ekranında."""
    from .borsalar import kisa
    return kisa()


def _index_chart(code: str) -> dict:
    h = bars.hist("IDX:" + code, ago(years=5))
    d, v = list(h["d"]), list(h["c"])
    q = quotes.get("IDX:" + code)
    if d and q["px"] and q["d"] and q["d"] > d[-1]:
        d.append(q["d"])
        v.append(q["px"])
    s = [U.series(q["name"], d, v, color=1)]
    for n, col in ((50, 2), (200, 3)):
        s.append(U.series(f"{n} gün ort.", d, ta.sma(v, n), color=col, w=1.5))
    return U.line(q["name"], s, f="n2", range=366, h=300, log=True)


def _news(c, n: int = 14) -> dict:
    """Son haberler, arayüzün dilindeki akışlardan: N ekranındaki gibi ayıklanmış, aynı olay tek satırda"""
    from ..model import haber as H
    l, now = "tr" if dil.secili() == "tr" else "en", time.time()
    c.src("Haber akışları", None, "", "")
    K = H.kume([x for x in H.havuz(2.5)[0] if x["lang"] == l and not x["r"] and x["src"] not in news.KURUM and now - x["ts"] < 3 * 86400])
    return U.items("Haberler", [{"ts": x["ts"], "title": dil.Ham(x["t"]), "url": x["u"], "src": dil.Ham(" · ".join(a for a, _ in x["s"][:3]))} for x in K[:n]], empty="Son üç günde açık haber kaynaklarında yeni başlık yok", days=False)


def _calendar(c) -> Optional[dict]:
    from .makro import ONEM                        # makro ekranları bu dosyayı içe aktarabilir; döngü olmasın
    tr_, n = ev.ev().id == "TR", len(c.warns)
    xs = [x for x in _bugun.olaylar(c) if tr_ or x["yer"] != "Türkiye"]          # Türkiye dışında ana ekran Türkiye'nin takvimiyle dolmasın
    if not xs and not tr_:                                                      # dünya takvimi kendi isteğiyle kapalı: bölüm de uyarısı da görünmez
        del c.warns[n:]
        return None
    rows = [{"ts": x["ts"], "c": x["yer"], "t": U.cell(x["ad"], x["oz"], cmd=x["cmd"] or None), "imp": U.cell(ONEM[x["onem"]][0], c=ONEM[x["onem"]][1]), "f": x["b"] or None, "p": x["p"] or None} for x in xs[:12]]
    return U.table("Yaklaşan veriler", [U.col("ts", "Saat", "dt", al="l"), U.col("c", "Ülke", nm=True), U.col("t", "Veri", "str", w="wide"), U.col("imp", "Önem", nm=True), U.col("f", "Beklenti", "str", al="r"), U.col("p", "Önceki", "str", al="r", nm=True)], rows, search=False, csv=False, nosort=True, cmd="ECO", empty="Önümüzdeki iki haftada önemli veri yok")


def _own() -> Optional[dict]:
    ls = udb.rows("SELECT name,syms FROM watch ORDER BY ord LIMIT 1")
    if not ls:
        return None
    syms = [s for s in ls[0]["syms"].split(",") if s][:12]
    rows = [{"code": U.link(q["code"], q["sym"]), "name": q["name"], "px": q["px"], "pct": q["pct"], "sym": q["sym"]} for q in quotes.many(syms)]
    return U.table(f"İzleme: {ls[0]['name']}", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Son", "px"), U.col("pct", "Gün", "pct")], rows, search=False, csv=False, cmd="{sym} DES") if rows else None


# --- BIST ----------------------------------------------------------------------------------------------------
@fn("BIST", "Sektörler ve endeksler", "Piyasa", alias=("SEKTOR", "ENDEKS", "WEIT"), topics=("quotes", "eod", "snap"), refresh=60, desc="Sektörlerin değişimi, medyan çarpanları ve bütün BIST endeksleri", ex="BIST Bankacılık")
def bist_(c):
    names = {tr.fold(s): s for s in mdb.col("SELECT DISTINCT sector FROM inst WHERE kind='EQ' AND active=1 AND sector IS NOT NULL")}
    pick = tr.fold(c.p.get("sec") or " ".join(c.args))
    pick = names.get(pick) or next((v for k, v in names.items() if pick and k.startswith(pick)), "")
    view = c.opt("v", "", [("s", "Sektörler"), ("i", "Endeksler")], "s") if not pick else "s"
    sec = c.opt("sec", "Sektör", [("", "Hepsi")] + sorted((s, s) for s in names.values()), pick, kind="select")
    if view == "i":
        return _indices(c)
    d, sn = bist_snap()
    bist_src(c, d)
    if sec:
        rows = [dict(code=k, name=name(k), **{a: v.get(a) for a in ("px", "pct", "w1", "m1", "ytd", "y1", "mcap_s", "val", "fk", "pddd", "fd_favok", "roe", "g_rev", "dy", "yab", "score")}) for k, v in sn.items() if v.get("sector") == sec]
        c.sub = sec
        xs = [r for r in rows if r["mcap_s"]]
        return [U.row(U.tree(sec, [{"l": r["code"], "sym": "EQ:" + r["code"], "n": r["name"], "w": r["mcap_s"], "c": r["pct"]} for r in xs], h=260, lo=-5, hi=5),
                      U.scatter("Kârlılık ve defter değeri", [{"x": r["roe"], "y": r["pddd"], "l": r["code"], "sym": "EQ:" + r["code"], "n": r["name"]} for r in rows if r["roe"] is not None and r["pddd"] is not None and -40 < r["roe"] < 80 and r["pddd"] < 15], ("ROE", "pc"), ("PD/DD", "x"), h=260)),
                U.table("Şirketler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Fiyat", "px"), U.col("pct", "Gün", "pct", heat=True), U.col("w1", "1 hafta", "pct", heat=True), U.col("m1", "1 ay", "pct", heat=True), U.col("ytd", "Yılbaşı", "pct", heat=True), U.col("y1", "1 yıl", "pct", heat=True), U.col("mcap_s", "Piyasa değeri", "big"),
                                      U.col("fk", "F/K", "x"), U.col("pddd", "PD/DD", "x"), U.col("fd_favok", "FD/FAVÖK", "x"), U.col("roe", "ROE", "pc"), U.col("g_rev", "Satış büy.", "pct"), U.col("dy", "Temettü", "pc"), U.col("yab", "Yabancı", "pc"), U.col("score", "Puan", "n0")], rows, sort=["mcap_s", -1], cmd="{code} DES")]
    rows = market.sectors()
    hc = [(k, l) for k, l in PER]
    return [U.heat("Dönem getirisi, dolaşımdaki değerle ağırlıklı", [{"v": r["sector"], "cmd": f"SEKT {r['sector']}"} for r in rows], [l for _, l in hc], [[r.get(k) for k, _ in hc] for r in rows], f="pct", scale="dir", lo=-25, hi=25),
            U.table("Sektör özeti", [U.col("sector", "Sektör"), U.col("n", "Hisse", "int"), U.col("mcap", "Piyasa değeri", "big"), U.col("pct", "Gün", "pct"), U.col("up", "Yükselen", "int"), U.col("dn", "Düşen", "int"), U.col("val", "Hacim", "big"), U.col("fk", "F/K", "x", tip="Medyan"), U.col("pddd", "PD/DD", "x", tip="Medyan"),
                                     U.col("fd_favok", "FD/FAVÖK", "x", tip="Medyan"), U.col("roe", "ROE", "pc", tip="Medyan"), U.col("ebitdam", "FAVÖK marjı", "pc", tip="Medyan"), U.col("nde", "Net borç/FAVÖK", "x", tip="Medyan"), U.col("g_rev", "Satış büy.", "pct", tip="Medyan, reel"), U.col("beta", "Beta", "n2", tip="Medyan"), U.col("dy", "Temettü", "pc", tip="Dolaşımdaki değerle ağırlıklı verim"), U.col("yab", "Yabancı", "pc", tip="Dolaşımdaki değerle ağırlıklı yabancı payı")],
                    [dict(r, codes=None) for r in rows], sort=["mcap", -1], cmd="SEKT {sector}", limit=60, search=False, note="F/K ile Beta arasındaki sütunlar sektör medyanıdır, her şirket bir kez sayılır. Temettü ve yabancı payı dolaşımdaki değerle ağırlıklıdır. Bir sektörün toplam kârı ve toplam çarpanı `SEKT` ekranındadır.")]


def _indices(c):
    rows = []
    gs = ("Ana", "Sektör", "Pazar", "Strateji", "Katılım", "Şehir", "Sınırlı")
    for r in mdb.rows(f"SELECT * FROM inst WHERE kind='IDX' AND grp IN ({','.join('?' * len(gs))})", *gs):
        d, v = live_closes(r["sym"], ago(years=3) - 200)
        q = quotes.get(r["sym"])
        rows.append(dict({"code": U.link(r["code"], r["sym"]), "k": r["code"], "name": r["name"], "grp": r["grp"], "px": q["px"], "pct": q["pct"], "s": v[-60:]}, **rets(d, v)))
    rows.sort(key=lambda r: (gs.index(r["grp"]), r["k"]))
    bist_src(c, cal.last_expected_eod())
    return U.table("BIST endeksleri", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Son", "px"), U.col("pct", "Gün", "pct")] + [U.col(k, l, "pct", heat=True) for k, l in (("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"), ("y3", "3 yıl"))] + [U.col("s", "60 gün", "spark")], rows, group="grp", limit=200, cmd="IDX:{k} DES",
                   note="Endeksler temettü içermez; adında “Getiri” geçenler içerir. Yeni hesaplanmaya başlayan endekste geçmişin yetmediği dönemler boştur.")


# --- IMAP ----------------------------------------------------------------------------------------------------
@fn("IMAP", "Isı haritası", "Piyasa", alias=("HARITA", "HEAT"), topics=("quotes", "eod", "snap"), refresh=60, desc="Alan piyasa değeri, renk değişim; sektörlere bölünmüş", ex="IMAP XU030")
def imap(c):
    p = evren(c, top=200)
    sn = p.sn
    rs = "XU100'e göre" if p.tr else "Endekse göre"
    k = c.opt("k", "Renk", PER + [("rs3", rs), ("fk", "F/K")] + ([("score", "Puan")] if p.tr else [("roe", "ROE")]), "pct")
    w = c.opt("w", "Alan", ([("free", "Dolaşımdaki değer")] if p.tr else [("iw", "Endeksteki ağırlık")] if p.ix else []) + [("mcap_s", "Piyasa değeri"), ("val", "Hacim"), ("eq", "Eşit")], "free" if p.tr else "iw" if p.ix else "mcap_s")
    g = c.opt("g", "Gruplar", [("sector", "Sektör"), ("ctry", "Ülke")] if p.world else [("sector", "Sektör"), ("ind", "Sanayi kolu")], "sector") if not p.tr else "sector"
    artan(c)
    fl = market.float_caps(sn) if p.tr else {}
    L = p.labels(sorted(sn, key=lambda s: -(cap(p, sn[s]) or 0)))
    lim = {"pct": 5 if p.tr else 4, "w1": 10, "m1": 20, "m3": 30, "ytd": 60, "y1": 80, "rs3": 25}.get(k)
    xs = [{"l": L[s], "sym": p.sym(s), "n": p.name(s) + (f", {v['ctry']}" if p.world else ""), "g": v.get(g) or "Diğer", "w": 1 if w == "eq" else fl.get(s) if w == "free" else v.get(w), "c": v.get(k), "s": p.yaz(s)} for s, v in sn.items()]
    kw = dict(lo=-lim, hi=lim, scale="dir", f="pct") if lim else dict(lo=0, hi=30 if p.tr else 45, scale="seq", f="x") if k == "fk" else dict(lo=0, hi=40, scale="seq", f="pc") if k == "roe" else dict(lo=0, hi=100, scale="seq", f="n0")
    if not any(x["w"] for x in xs):
        return U.note(f"{p.b.country} hisselerinin {'hacmi' if w == 'val' else 'piyasa değeri'} kaynaklarda yok. Bütün hisseler için Alan'ı Eşit yap.")
    out = U.tree("", [x for x in xs if x["w"]], h=520, fill=True, wl={"free": "Dolaşımdaki değer", "iw": "Yaklaşık ağırlık, %", "mcap_s": f"Piyasa değeri, {p.ccy}", "val": f"Hacim, {p.ccy}", "eq": ""}[w], cl=dict(PER, rs3=rs + " 3 ay", fk="F/K", score="Puan", roe="ROE")[k], **kw)
    az = eksik(p) if w == "mcap_s" else ""
    return [U.note(az + " Bütün hisseler için Alan'ı Eşit yap."), out] if az else out


# --- MOST ----------------------------------------------------------------------------------------------------
@fn("MOST", "Hareketliler", "Piyasa", alias=("HAREKET", "ACTIVE"), topics=("quotes", "eod", "snap"), refresh=60, desc="Yükselen, düşen, hacimli, olağan dışı hacimli, zirve ve dip yapan hisseler")
def most(c):
    p = evren(c, "")
    per = c.opt("p", "Dönem", PER, "pct")
    mn = c.num("min", f"En az ort. hacim, mn {p.ccy}", 20 if p.tr else 0, 0)
    artan(c)
    if mn and not any(v.get("val20") for v in p.sn.values()):
        c.warn("Ortalama hacim daha hesaplanamıyor: 20 günün bülteni gerekir, geçmiş iniyor. Hacim süzgeci şimdilik uygulanmadı.")
        mn = 0
    rs = [dict(code=U.link(p.code(k), p.sym(k)), k=k, sym=p.sym(k), name=p.name(k), ctry=v.get("ctry"), sector=v.get("sector"), px=v.get("px"), _d=p.dec(k), chg=v.get(per), pct=v.get("pct"), val=v.get("val"), rvol=v.get("rvol"), rsi=v.get("rsi"))
          for k, v in p.sn.items() if (not mn or (v.get("val20") or 0) >= mn * 1e6) and v.get(per) is not None]
    has = lambda k: any(r[k] for r in rs)
    base = [U.col("code", "Kod", "sym"), p.ad(), U.col("ctry", "Ülke") if p.world else None, p.fiyat(), U.col("chg", dict(PER)[per], "pct"), U.col("val", "Hacim" + ("" if p.tr else f", {p.ccy}"), "big", nm=p.sayi) if has("val") else None, U.col("rvol", "Göreli" if p.world else "Göreli hacim", "x", tip="Bugünkü hacim ÷ ortalama hacim", nm=True) if has("rvol") else None]
    dar = [x for x in base if x and x["id"] not in ("val", "rvol")] + [U.col("rsi", "RSI", "n0", tip="Göreli güç endeksi, 14 gün, 0–100. 70'in üstü hızlı yükselmiş, 30'un altı hızlı düşmüş demektir")]
    kw = dict(search=False, limit=15, cmd="{sym} DES")
    s = sorted(rs, key=lambda r: r["chg"])
    # zirve ve dip kapanışa göre aranır; GUN ve BRD de öyle sayar
    hi = [r for r in rs if p.sn[r["k"]].get("hi_c") and r["px"] and r["px"] >= p.sn[r["k"]]["hi_c"]]
    lo = [r for r in rs if p.sn[r["k"]].get("lo_c") and r["px"] and r["px"] <= p.sn[r["k"]]["lo_c"]]
    kim = f"ortalama hacmi {tr.fmt(mn, 0)} mn {p.ccy}'yi aşan" if mn else "bu evrendeki"
    by = lambda k, en=0: sorted((r for r in rs if r[k] and r[k] > en), key=lambda r: -r[k])[:40]
    val, rv = by("val"), by("rvol", 1)
    yok = lambda a: f"{a} hisse yok ({kim} {len(rs)} hisse içinde)"
    return [U.row(U.table("Yükselenler", base, [r for r in s[::-1] if r["chg"] > 0][:40], empty=yok("Yükselen"), **kw), U.table("Düşenler", base, [r for r in s if r["chg"] < 0][:40], empty=yok("Düşen"), **kw)),
            U.row(U.table("En çok işlem gören", base, val, **kw), U.table("Hacmi olağanın üstünde", base, rv, **kw)) if val and rv else U.table("En çok işlem gören", base, val, **kw) if val else None,
            U.row(U.table(f"52 hafta zirvesinde ({len(hi)})", dar, sorted(hi, key=lambda r: -(r["val"] or 0)), empty=f"Zirve yapan yok ({kim} {len(rs)} hisse içinde)", note=f"Son bir yılın en yüksek kapanışı; {kim} hisseler.", **kw), U.table(f"52 hafta dibinde ({len(lo)})", dar, sorted(lo, key=lambda r: -(r["val"] or 0)), empty=f"Dip yapan yok ({kim} {len(rs)} hisse içinde)", note=f"Son bir yılın en düşük kapanışı; {kim} hisseler.", **kw))]


# --- IMOV ----------------------------------------------------------------------------------------------------
@fn("IMOV", "Endekse katkı", "Piyasa", kinds=("IDX", "W"), default="XU100", alias=("KATKI",), topics=("quotes", "eod", "snap"), refresh=60, desc="Endeksi hangi hisseler ve sektörler yukarı ya da aşağı çekti; BIST ve dünya endeksleri (IMOV SP500)", ex="XU030 IMOV")
def imov(c):
    if c.r["kind"] == "W":
        from .endeks import katki
        return katki(c)
    ms = mdb.col("SELECT code FROM members WHERE idx=? AND d1 IS NULL", c.code)
    if not ms:
        raise NoData(f"{c.code} için üye listesi yok")
    k = c.opt("k", "Dönem", PER, "pct")
    d, sn = market.snap(True)
    q = c.quote()
    fl = market.float_caps(ms)
    tot = sum(v for v in fl.values() if v)
    if k == "pct":
        xs = [(m, fl[m], sn[m]["pct"]) for m in ms if fl.get(m) and (sn.get(m) or {}).get("pct") is not None]
        base = sum(w / (1 + r / 100) for _, w, r in xs)                      # ağırlık bir önceki kapanışın değeriyle
        lv0 = (q["px"] or 0) / (1 + (q["pct"] or 0) / 100)
        rows = [{"code": m, "chg": r, "pp": (w - w / (1 + r / 100)) / base * 100} for m, w, r in xs]
        real, why = q["pct"], "Aradaki fark: resmî ağırlıkta üst sınır ve katsayı da var"
    else:
        a = market.attribution(c.code, market.period_starts(d)[k], {m: x["pct"] for m, x in sn.items() if x.get("pct") is not None} if q["d"] and q["d"] > d else None)
        if not a:
            raise NoData("Bu dönem için endeks ya da üye geçmişi yok")
        lv0 = a["lv0"]
        rows = [{"code": m, "chg": x["chg"], "pp": x["pt"] / lv0 * 100, "note": "" if x["n"] >= a["n"] else f"{x['n']} / {a['n']} gün üye"} for m, x in a["by"].items()]
        real = ((q["px"] or a["lv1"]) / lv0 - 1) * 100
        why = "Her günün katkısı o günün üyeleri ve bir önceki kapanışın dolaşım değeriyle hesaplanıp toplanır; temettü eklenmez, endeks de öyledir." + (" Üyelik geçmişi tutulmadığı için bugünkü üyeler kullanıldı." if not a["dated"] else "") + " Aradaki fark: resmî ağırlıkta üst sınır ve katsayı da var"
    now = set(ms)
    for r in rows:
        m = r["code"]
        r.update(name=name(m), sector=(sn.get(m) or {}).get("sector") or (inst.get("EQ:" + m) or {}).get("sector"), w=(fl.get(m) or 0) / tot * 100 if m in now and tot else None, pt=r["pp"] / 100 * lv0)
    est = sum(r["pp"] for r in rows)
    rows.sort(key=lambda r: -r["pp"])
    e = rows[:12] + rows[-12:] if len(rows) > 24 else rows
    sec: Dict[str, float] = {}
    for r in rows:
        sec[r["sector"] or "Diğer"] = sec.get(r["sector"] or "Diğer", 0) + r["pp"]
    ss = sorted(sec.items(), key=lambda t: -t[1])
    return [U.tiles([("Endeks değişimi", real, "pct"), ("Üyelerden hesaplanan", est, "pct", None, None, why), ("Yükselen", sum(1 for r in rows if r["chg"] is not None and r["chg"] > 0), "int"), ("Düşen", sum(1 for r in rows if r["chg"] is not None and r["chg"] < 0), "int"), ("İlk 5 hissenin payı", sum(sorted((r["w"] for r in rows if r["w"]), reverse=True)[:5]), "pc")]),
            U.row(U.bars("Puan katkısı, hisseler", [r["code"] for r in e], [{"name": "Puan", "v": [r["pt"] for r in e]}], f="n1", horiz=True, sign=True, cmds=[r["code"] + " DES" for r in e]), U.bars("Yüzde puan katkısı, sektörler", [a for a, _ in ss], [{"name": "Katkı", "v": [b for _, b in ss]}], f="n2", horiz=True, sign=True, cmds=[f"SEKT {a}" for a, _ in ss])),
            U.table("Bütün üyeler" if k == "pct" else "Dönemde üye olanlar", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("w", "Ağırlık", "pc", dec=2, nm=True, tip="Bugünkü ağırlık, fiili dolaşımdaki piyasa değerinden; endeksten çıkmışsa boş"), U.col("chg", "Değişim" if k == "pct" else dict(PER)[k], "pct", tip="Fiyat değişimi, temettü hariç"), U.col("pt", "Katkı, puan", "chg"), U.col("pp", "Katkı, yüzde puan", "chg", dec=3), U.col("note", "Üyelik") if any(r.get("note") for r in rows) else None], rows, sort=["pt", -1], cmd="{code} DES")]


# --- BRD ----------------------------------------------------------------------------------------------------
@fn("BRD", "Piyasa genişliği", "Piyasa", alias=("GENISLIK",), topics=("eod",), refresh=120, desc="Yükselen/düşen çizgisi, ortalama üstündeki hisse oranı, yeni zirve ve dipler, McClellan")
def brd(c):
    b = pick(c, world=True, ix=True)
    if b.id == "W":
        artan(c)
        return _brd_dunya(c)
    if b.id != "TR":
        es = endeksler(b)
        u = c.opt("u", "Evren", [("", "Bütün borsa")] + es, "") if es else ""
        artan(c)
        return _brd(c, b, u)
    u = c.opt("u", "Evren", [("", "Bütün borsa")] + [x for x in SETS if x[0][:2] == "XU"], "")
    n = int(c.opt("n", "Dönem", [("250", "1 yıl"), ("500", "2 yıl"), ("1000", "4 yıl")], "500"))
    artan(c)
    ms, idx = members(u), u or "XU100"
    if u and not ms:
        raise NoData(f"{dict(SETS)[u]} üye listesi daha inmedi", "Liste Borsa İstanbul'un gün sonu dosyasıyla gelir.")
    P = market.breadth(n, ms)
    c.src("Borsa İstanbul", P["d"][-1], "eod")
    h = bars.hist("IDX:" + idx, P["d"][0])
    last, nm = lambda k: P[k][-1], quotes.get("IDX:" + idx)["name"]
    d, sn = market.snap()
    ust = lambda p, s: market.above(sn.values(), s) if not u and d == P["d"][-1] else last(p)          # bütün borsada MKT ve BORS'taki sayı
    return [U.tiles([("Yükselen / düşen", f"{last('up')} / {last('dn')}", "str"), ("50 gün ort. üstünde", ust("p50", "sma50"), "pc"), ("200 gün ort. üstünde", ust("p200", "sma200"), "pc"), ("52 hafta zirvesi", last("hi"), "int"), ("52 hafta dibi", last("lo"), "int"), ("McClellan", last("mc"), "n1", None, None, "Yükselen−düşen farkının 19 ve 39 günlük üstel ortalamaları arasındaki fark"),
                     ("Yükselen hacim payı", 100 * last("upv") / (last("upv") + last("dnv")) if last("upv") + last("dnv") else None, "pc")]),
            U.line(nm, [U.series(nm, h["d"], h["c"], color=1)], f="n0", h=170, ranges=False),
            U.line("Ortalamasının üstündeki hisse oranı", [U.series("50 gün ort. üstünde", P["d"], P["p50"], color=1), U.series("200 gün ort. üstünde", P["d"], P["p200"], color=2)], f="pc", refs=[(50, "medyan")], h=190, ranges=False, note=BUGUN if u else ""),
            U.row(U.line("Yükselen − düşen, birikimli", [U.series("Birikimli fark", P["d"], P["ad"], kind="area", color=1)], f="n0", h=190, ranges=False), U.line("McClellan osilatörü", [U.series("McClellan", P["d"], P["mc"], kind="hist", color="sign")], f="n1", h=190, ranges=False, olc="ort")),
            U.row(U.line("Yeni 52 hafta zirvesi", [U.series("Zirve", P["d"], P["hi"], kind="hist", color="up")], f="n0", h=170, ranges=False, olc="ort"), U.line("Yeni 52 hafta dibi", [U.series("Dip", P["d"], P["lo"], kind="hist", color="down")], f="n0", h=170, ranges=False, olc="ort"))]


def _brd(c, b, u: str = "") -> list:
    """Yurt dışı borsanın genişliği: çizgiler bir yıllık kapanışlardan, çok küçük şirketler dışında; son günün sayıları BORS ve MKT'deki gibi bütün hisselerden. u: yalnız bu endeksin üyeleri."""
    ix, p = uyelik.get(u) if u else None, pazar(c, b=b)          # borsa hiç açılmadıysa indirmeyi başlatır
    if ix:
        uye(c, p, u)
        g = uyelik.breadth(u)
        x = (g,) if g else None
        if not x:
            raise NoData(f"{ix.name} üyelerinin bir yıllık geçmişi daha inmedi", "Geçmiş arka planda, büyük şirketlerden başlayarak iniyor.")
    else:
        x = cache.read("wbrd:" + b.id)
    if not x or len(x[0]["d"]) < 60:
        raise NoData(f"{b.country} için bir yıllık geçmiş daha inmedi", f"{len(p.sn)} hissenin fiyatı var; geçmiş arka planda iniyor.")
    P = x[0]
    d = P["d"]
    c.src(kaynak(b), d[-1], "", f"çizgiler {tr.fmt(P['n'], 0)} hisseden")
    last = lambda k: P[k][-1]
    main = ix.w if ix else b.idx
    q = quotes.get(main) if main else None
    h = bars.hist(main, d[0], fresh=False) if main else {"d": []}
    w = cache.read("wavg:" + b.id) if not ix else None
    nm, sd, sv = (q["name"], h["d"], h["c"]) if q and len(h["d"]) > 60 else (f"{b.country}, en büyük şirketlerin ortalaması", w[0]["d"], w[0]["v"]) if w else ("", [], [])
    if ix:
        up, dn = P["son"]
        ust = {k: last(k) for k in ("p50", "p200")}
    else:
        ust = yurtdisi.summary(b.id)
        up, dn = ust["up"], ust["dn"]
    dar = not ix and P["n"] < 0.98 * len(p.sn)
    return [U.tiles([("Yükselen / düşen", f"{tr.fmt(up, 0)} / {tr.fmt(dn, 0)}", "str", f"{tr.fmt(len(p.sn), 0)} hisse" if not ix else None), ("Yükselenlerin payı", 100 * up / (up + dn) if up + dn else None, "pc"), ("50 gün ort. üstünde", ust["p50"], "pc"), ("200 gün ort. üstünde", ust["p200"], "pc"), ("60 gün zirvesi", last("hi"), "int"), ("60 gün dibi", last("lo"), "int"),
                     ("McClellan", last("mc"), "n1", None, None, "Yükselen−düşen farkının 19 ve 39 günlük üstel ortalamaları arasındaki fark")],
                    note=f"Yükselen, düşen ve ortalama üstü oranları bütün hisselerden. Zirve, dip, McClellan ve aşağıdaki çizgiler, geçmişi olan ve çok küçük olmayan {tr.fmt(P['n'], 0)} hisseden; son noktaları bu yüzden kutulardan biraz ayrılır." if dar else ""),
            U.line(nm, [U.series(nm, sd, sv, color=1)], f="n0", h=170, ranges=False) if sv else None,
            U.line("Ortalamasının üstündeki hisse oranı", [U.series("50 gün ort. üstünde", d, P["p50"], color=1), U.series("200 gün ort. üstünde", d, P["p200"], color=2)], f="pc", refs=[(50, "medyan")], h=190, ranges=False, note="Hisselerin bir yıllık geçmişi saklandığı için 200 günlük ortalama yalnız son aylarda hesaplanabiliyor." + (" " + BUGUN if ix else "")),
            U.row(U.line("Yükselen − düşen, birikimli", [U.series("Birikimli fark", d, P["ad"], kind="area", color=1)], f="n0", h=190, ranges=False), U.line("McClellan osilatörü", [U.series("McClellan", d, P["mc"], kind="hist", color="sign")], f="n1", h=190, ranges=False, olc="ort")),
            U.row(U.line("Son 60 günün zirvesindeki hisseler", [U.series("Zirve", d, P["hi"], kind="hist", color="up")], f="n0", h=170, ranges=False), U.line("Son 60 günün dibindeki hisseler", [U.series("Dip", d, P["lo"], kind="hist", color="down")], f="n0", h=170, ranges=False))]


def _brd_dunya(c) -> list:
    """Bütün borsalar bir arada: her birinin genişliği ve hisse sayısıyla ağırlıklı dünya ortalaması. Kutular ve tablo BORS'taki gibi bütün hisselerden, çizgiler bir yıllık geçmişi olanlardan.
    Borsaların tatilleri ayrıdır; işlem olmayan günde son değer kullanılır."""
    from .borsalar import _ozet
    X = {b.id: (b, x) for b in borsa.every() if b.id != "TR" for x in ((cache.read("wbrd:" + b.id) or ({},))[0],) if len(x.get("d") or ()) >= 60}
    try:
        X["TR"] = borsa.need("TR"), market.breadth(260)
    except UserError:                               # Borsa İstanbul'un geçmişi daha inmedi; ötekiler onsuz da görülür
        pass
    if len(X) < 3:
        raise NoData("Dünya borsalarının bir yıllık geçmişi daha inmedi", "Geçmiş arka planda, büyük borsalardan başlayarak iniyor; durumu DURUM ekranında.")
    N = {m: x.get("n") or x["up"][-1] + x["dn"][-1] + x["eq"][-1] for m, (_, x) in X.items()}
    say: Dict[int, int] = {}
    for _, x in X.values():
        for d in x["d"]:
            say[d] = say.get(d, 0) + 1
    days = sorted(d for d, k in say.items() if k * 2 > len(X))
    P: Dict[str, List[Optional[float]]] = {"p50": [], "p200": []}
    at = {(m, k): bars.asof(*zip(*[(d, v) for d, v in zip(x["d"], x[k]) if v is not None] or [(0, None)])) for m, (_, x) in X.items() for k in P}
    for k, out in P.items():
        for d in days:
            q = [(N[m], at[m, k](d)) for m in X]
            q = [(w, v) for w, v in q if v is not None]
            out.append(sum(w * v for w, v in q) / sum(w for w, _ in q) if sum(w for w, _ in q) * 2 > sum(N.values()) else None)
    rows = []
    for m, (b, x) in X.items():
        s, z, n = _ozet(b), [v for v in x["p200"] if v is not None], N[m]
        if s.get("p200") is None:                    # özeti daha çıkmadı
            s = dict({k: x[k][-1] for k in ("up", "dn", "p50", "p200", "d")}, n=n)
        up, dn = s["up"], s["dn"]
        rows.append({"id": m, "u": U.cell(b.country, b.name), "rg": b.region, "_up": up, "_dn": dn, "yk": U.cell(100 * up / (up + dn), f"{up} yükselen, {dn} düşen") if up + dn else None, "p50": s.get("p50", x["p50"][-1]), "p200": s["p200"],
                     "dg": z[-1] - z[-22] if len(z) > 21 else None, "hi": 100 * x["hi"][-1] / n if n else None, "lo": 100 * x["lo"][-1] / n if n else None, "n": s["n"], "d": s.get("d") or x["d"][-1]})
    ok = sorted((r for r in rows if r["p200"] is not None), key=lambda r: -r["p200"])
    up, dn = sum(r["_up"] for r in rows), sum(r["_dn"] for r in rows)
    son, tum = [v for v in P["p200"] if v is not None], sum(r["n"] for r in rows)
    c.title, c.sub = "Dünya piyasa genişliği", f"{len(X)} borsa"
    c.src("CNBC, Yahoo, Borsa İstanbul", max(r["d"] for r in rows), "eod", f"{tr.fmt(tum, 0)} hisse")
    return [U.tiles([("Yükselen / düşen", f"{tr.fmt(up, 0)} / {tr.fmt(dn, 0)}", "str", "her borsanın kendi son gününde", "str"),
                     ("200 gün ort. üstünde", sum(r["p200"] * r["n"] for r in ok) / sum(r["n"] for r in ok) if ok else None, "pc", f"bir ayda {tr.fmt(son[-1] - son[-22], 0, sign=True)} puan" if len(son) > 21 else None, "str", "Bütün borsalardaki hisselerin oranı"),
                     ("Çoğunluğu ortalamanın üstünde", f"{sum(1 for r in ok if r['p200'] > 50)} / {len(ok)} borsa", "str", None, None, "Hisselerinin yarısından fazlası 200 günlük ortalamasının üstünde olan borsalar")]
                    + [(t, f"{r['u']['v']}", "str", f"%{tr.fmt(r['p200'], 0)}", "str", "Hisselerinin 200 günlük ortalamasının üstünde olma oranı", f"BRD m={r['id']}") for t, r in (("En yaygın yükseliş", ok[0]), ("En zayıf borsa", ok[-1])) if len(ok) > 1]),
            U.line("Ortalamasının üstündeki hisse oranı, bütün borsalar", [U.series("50 gün ort. üstünde", days, P["p50"], color=1), U.series("200 gün ort. üstünde", days, P["p200"], color=2)], f="pc", refs=[(50, "medyan")], h=220, ranges=False,
                   note=f"Borsalar hisse sayılarıyla ağırlıklıdır. Kutular ve tablodaki oranlar bütün hisselerden; çizgiler, bir aylık değişim, zirve ve dip, geçmişi olan ve çok küçük olmayan {tr.fmt(sum(N.values()), 0)} hisseden: son noktaları bu yüzden kutulardan ayrılır. Bir yıllık geçmiş saklandığı için 200 günlük ortalama yalnız son aylarda hesaplanabiliyor."),
            U.table("Borsalar", [U.col("u", "Borsa"), U.col("rg", "Bölge", nm=True), U.col("p200", "200 gün üstü, %", "bar", dec=0, tip="Kapanışı 200 günlük ortalamasının üstünde olan hisselerin oranı"), U.col("dg", "1 ayda", "pp", dec=0, tip="200 gün üstü oranının son 21 işlem gününde kaç puan değiştiği"),
                                 U.col("p50", "50 gün üstü, %", "bar", dec=0), U.col("yk", "Yükselen, %", "bar", dec=0, tip="Son günde yükselenlerin, değişen hisseler içindeki payı"), U.col("hi", "Zirvede", "pc", dec=1, nm=True, tip="Son 60 günün en yükseğinde kapanan hisselerin oranı (Borsa İstanbul'da 52 hafta)"),
                                 U.col("lo", "Dipte", "pc", dec=1, nm=True, tip="Son 60 günün en düşüğünde kapanan hisselerin oranı (Borsa İstanbul'da 52 hafta)"), U.col("n", "Hisse", "int", nm=True), U.col("d", "Tarih", "date", nm=True)],
                    ok + [r for r in rows if r["p200"] is None], sort=["p200", -1], limit=60, cmd="BRD m={id}", search=True)]


# --- RRG ----------------------------------------------------------------------------------------------------
BOLGE = (("Lider", "up"), ("Zayıflayan", ""), ("Geride", "down"), ("Toparlanan", ""))


def _donus(rs: List[Optional[float]], n: int, tail: int) -> List[Tuple[float, float]]:
    """Göreli güç serisinin (güç, ivme) izi, son `tail` hafta."""
    osc = lambda v, k: [None if a is None or not b else 100 * a / b for a, b in zip(ta.ema(v, 3), ta.ema(v, k))]
    r2 = [x for x in osc([x for x in rs if x is not None], n) if x is not None]
    return [(x, y) for x, y in zip(r2, osc(r2, max(4, n // 2))) if y is not None][-tail:]


def _haftalik(h: dict) -> Dict[int, float]:
    return dict(zip([bars.bucket(d, "W") for d in h["d"]], h["c"]))


def _oran(d: List[int], v: list, taban: Dict[int, float]) -> List[Optional[float]]:
    return [x / taban[w] if x and taban.get(w) else None for x, w in ((x, bars.bucket(k, "W")) for k, x in zip(d, v))]


def _degisim(v: list, k: int) -> Optional[float]:
    return (v[-1] / v[-1 - k] - 1) * 100 if len(v) > k and v[-1 - k] and v[-1] else None


@fn("RRG", "Göreli güç dönüşü", "Piyasa", alias=("ROTASYON",), topics=("eod",), refresh=300, desc="Hangi sektör ya da ülke güçleniyor: göreli güç ve ivme, haftalık iz; Borsa İstanbul, başka bir borsa ya da bütün dünya", ex="RRG ABD")
def rrg(c):
    """Yatay eksen: göreli gücün (seri ÷ ölçüt) 3 haftalık üstel ortalaması ÷ uzun üstel ortalaması × 100. Dikey eksen: yatay eksen değerinin 3 haftalık ortalaması ÷ pencerenin yarısı kadar ortalaması × 100.
    Ölçüt Borsa İstanbul'da XU100, başka bir borsada o borsanın bütün şirketlerinin, dünyada bütün borsaların piyasa değeri ağırlıklı ortalamasıdır. Yurt dışı sektörleri bugünkü şirketlerle ve bugünkü değerleriyle ağırlıklandırılır.
    Julius de Kempenaer'in yayımlanmamış RRG formülünün açık bir benzeridir; değerler ticari sürümle birebir aynı çıkmaz."""
    own = [r["code"] for r in (inst.find(a) for a in c.args) if r] if not c.p.get("t") else []
    if own and (len(own) == len(c.args) or len(own) > 1) and not c.p.get("m"):          # RRG AAPL MSFT NVDA
        c.p.update(t="sel", syms=", ".join(own))
        c.args.clear()
    b = pick(c, world=True) if c.p.get("t") != "sel" else None
    kind = c.opt("t", "Seri", [("sek", "Ülkeler" if b and b.id == "W" else "Sektörler")] + ([("kol", "Sanayi kolları")] if b and b.id not in ("TR", "W") else []) + [("sel", "Kendi seçimin")], "sek")
    if kind == "sel":
        c.controls[:] = [x for x in c.controls if x["id"] != "m"]
        syms = c.syms("syms", "Semboller", "THYAO, GARAN, ASELS, EREGL, BIMAS")
    n = int(c.num("w", "Pencere, hafta", 20, 8, 52 if kind == "sel" or b.id == "TR" else 30, w=50))
    tail = int(c.num("k", "İz, hafta", 5, 1, 20, w=50))
    if kind != "sel":
        artan(c)
    start = ago(days=(n * 2 + tail + 12) * 7 + 60)
    ser: List[dict] = []                        # {l: noktanın adı, name, sym, cmd, tr: iz, m1, m3, ek: şirket sayısı, w}
    if kind == "sel" or b.id == "TR":
        if kind != "sel":
            syms = ["IDX:" + x for x in ("XBANK", "XHOLD", "XGMYO", "XSGRT", "XGIDA", "XKMYA", "XTAST", "XMANA", "XMESY", "XELKT", "XINSA", "XTCRT", "XULAS", "XILTM", "XBLSM", "XMADN", "XTEKS", "XTRZM") if inst.get("IDX:" + x)]
        bir = "USD" if kind == "sel" and len({(inst.get(s) or {}).get("ccy") or "TRY" for s in syms}) > 1 else ""          # ayrı paralar aynı grafikte kıyaslanmaz
        K = kiyas.of(inst.get(syms[0]) if kind == "sel" and syms else None, start, ccy=bir) or kiyas.of(None, start, ccy=bir)
        if not K:
            raise NoData("Ölçüt endeksinin geçmişi yok", "Endeks verisi gelince ekran kendiliğinden dolar; durumu DURUM ekranında.")
        ref, gun = K.name if K.sym != kiyas.XU else "XU100", K.d[-1]
        taban = _haftalik({"d": K.d, "c": K.c})
        for s in syms:
            h = bars.hist(s, start, freq="W", adj="all", ccy=bir)
            r = inst.get(s) or {}
            nm = (r.get("name") or s).replace("BIST ", "")
            ser.append({"l": nm if kind == "sek" else r.get("code") or s, "name": nm, "sym": s, "cmd": f"{s} DES", "tr": _donus(_oran(h["d"], h["c"], taban), n, tail),
                        **{k: v for k, v in rets(*(bars.hist(s, ago(days=130), adj="all", ccy=bir)[z] for z in ("d", "c"))).items() if k in ("m1", "m3")}})
        yer = {s.split(":")[0] in kiyas.LOCAL for s in syms}
        c.src(", ".join(["CNBC, Yahoo"] * (False in yer) + ["Borsa İstanbul"] * (True in yer)), gun, "eod", "dolar cinsinden" if bir else "")
    elif b.id == "W":
        ref, gun, ser = _ulkeler(n, tail, start)
        c.src("CNBC, Yahoo, Borsa İstanbul", gun, "eod", "dolar cinsinden")
    else:
        x = cache.read("wrot:" + b.id)
        R = x[0] if x else {}
        if len(R.get("d") or ()) < n + max(4, n // 2) + 4:
            p = pazar(c, b=b)                               # borsa hiç açılmadıysa indirmeyi başlatır
            R = yurtdisi.rotation(b.id)
            if len(R["d"]) < n + max(4, n // 2) + 4:
                raise NoData(f"{b.country} için yeterli geçmiş daha inmedi", f"{len(p.sn)} hissenin fiyatı var; bir yıllık geçmişleri arka planda iniyor. Pencereyi kısaltmak da işe yarayabilir.")
            cache.write("wrot:" + b.id, R)
        t = "k" if kind == "kol" else "s"
        ref, gun, taban = f"{b.country} borsası", R["d"][-1], _haftalik({"d": R["d"], "c": R[""]})
        for nm in sorted(R[t], key=lambda k: -R["w"][t][k])[:24]:
            if R["n"][t][nm] < 2:
                continue
            v = R[t][nm]
            ser.append({"l": nm, "name": nm, "cmd": f"MKT m={b.id} sec={nm}" if t == "s" else f'EQS {tr.upper(b.country)} kol="{nm}"', "tr": _donus(_oran(R["d"], v, taban), n, tail), "m1": _degisim(v, 4), "m3": _degisim(v, 13), "ek": R["n"][t][nm]})
        c.src("CNBC, Yahoo", gun, "eod", "piyasa değeri ağırlıklı")
    c.sub = "" if kind == "sel" else {"TR": "", "W": "bütün borsalar"}.get(b.id, b.name)
    pts, trails, rows = [], [], []
    for x in ser:
        if not x["tr"]:
            continue
        u, v = x["tr"][-1]
        g = "Lider" if u >= 100 and v >= 100 else "Zayıflayan" if u >= 100 else "Toparlanan" if v >= 100 else "Geride"
        t = {"Lider": "up", "Geride": "down"}.get(g)
        if not x.get("az"):                         # küçük borsa yalnız tabloda; kalabalık grafik okunmaz
            pts.append({"x": u, "y": v, "l": x["l"], "cmd": x["cmd"], "n": g, "c": t or "mute"})
            trails.append({"p": x["tr"], "g": 0})
        rows.append({"name": x["name"], "g": U.cell(g, c=t or ""), "x": u, "y": v, "m1": x.get("m1"), "m3": x.get("m3"), "ek": x.get("ek"), "cmd": x["cmd"]})
    if not pts:
        raise NoData("Bu seçim için yeterli haftalık geçmiş yok")
    ad, ay = {"sel": "Sembol", "kol": "Sanayi kolu"}.get(kind, "Ülke" if b and b.id == "W" else "Sektör"), ("1 ay", "3 ay") if kind == "sel" or b.id == "TR" else ("4 hafta", "13 hafta")
    return U.row(U.scatter("Göreli güç ve ivme", pts, (f"Göreli güç, {ref} = 100", "n1", 100), ("İvme", "n1", 100), h=560, trails=trails, labels=True, quads=list(BOLGE),
                           note=f"Nokta bugünkü yeri, çizgi son {tail} haftanın izini gösterir. Lider: ölçütten güçlü ve güçleniyor. Zayıflayan: güçlü ama ivme kaybediyor. Geride: zayıf ve zayıflıyor. Toparlanan: zayıf ama güçleniyor. Olağan dönüş saat yönündedir."
                                + (" Getiriler dolar cinsinden; grafikte en büyük 20 borsa ile Türkiye ve izlediklerin var, hepsi tabloda." if b and b.id == "W" else " Semboller ayrı paralarda olduğu için hepsi ve ölçüt dolara çevrildi." if kind == "sel" and bir else "")),
                 U.table("Konum", [U.col("name", ad), U.col("g", "Bölge"), U.col("x", "Güç", "n1"), U.col("y", "İvme", "n1"), U.col("m1", ay[0], "pct"), U.col("m3", ay[1], "pct")] + ([U.col("ek", "Şirket", "int", nm=True)] if any(r["ek"] for r in rows) else []),
                         rows, sort=["x", -1], search=False, limit=60, cmd="{cmd}"), w=(5, 4) if kind == "kol" else (3, 2))


def _ulkeler(n: int, tail: int, start: int) -> Tuple[str, int, List[dict]]:
    """Ülke borsalarının dolar cinsinden haftalık düzeyi, piyasa değeri ağırlıklı dünya ortalamasına göre."""
    from .borsalar import _ozet
    X: Dict[str, dict] = {}
    for b in borsa.every():
        kur, k = dunya.usd(b.ccy, start - 100), usd(b.ccy)
        d, v = dunya.closes(kiyas.XU if b.id == "TR" else b.idx, start) if b.id == "TR" or b.idx else ([], [])
        if len(d) < kiyas.EN_AZ and b.id != "TR":
            d, v = kiyas.average(b)
        w = (_ozet(b).get("mcap") or 0) * (k or 0)
        if not kur or not w or len(d) < 60:
            continue
        q = {}
        for x, y in zip(d, v):
            z = kur(x)
            if y and z:
                q[bars.bucket(x, "W")] = (x, y * z)
        X[b.id] = {"b": b, "w": w, "q": q}
    ws = sorted({k for x in X.values() for k in x["q"]})
    ws = [k for k in ws if sum(k in x["q"] for x in X.values()) * 2 > len(X)]
    if len(ws) < n:
        raise NoData("Dünya endekslerinin haftalık geçmişi daha inmedi", "Geçmiş arka planda iniyor; durumu DURUM ekranında.")
    lv, taban = 100.0, {ws[0]: 100.0}
    for a, z in zip(ws, ws[1:]):                    # o haftanın iki ucunda da değeri bilinen borsalar, dönem başındaki değerleriyle
        s = t = 0.0
        for x in X.values():
            q = x["q"]
            if a in q and z in q:
                e = x["w"] * q[a][1] / q[max(q)][1]
                s += e
                t += e * q[z][1] / q[a][1]
        lv *= t / s if s else 1
        taban[z] = lv
    fav = {"TR", *yurtdisi.followed()}
    big = {k for k, _ in sorted(X.items(), key=lambda t: -t[1]["w"])[:20]} | fav
    out = []
    for m, x in X.items():
        ks = [k for k in ws if k in x["q"]]
        v = [x["q"][k][1] for k in ks]
        out.append({"l": x["b"].country, "name": x["b"].country, "cmd": f"MKT m={m}", "tr": _donus([y / taban[k] for k, y in zip(ks, v)], n, tail), "m1": _degisim(v, 4), "m3": _degisim(v, 13), "az": m not in big})
    return "dünya", max(x["q"][max(x["q"])][0] for x in X.values()), out


# --- CACS ----------------------------------------------------------------------------------------------------
@fn("CACS", "Sermaye işlemleri takvimi", "Piyasa", alias=("TAKVIM", "GENELKURUL"), topics=("eod",), refresh=600, desc="Temettü, bedelli, bedelsiz ve genel kurul takvimi")
def cacs(c):
    v = c.opt("v", "", [("n", "Yaklaşan"), ("p", "Son 90 gün"), ("g", "Genel kurullar")], "n")
    if v == "g":
        y = cal.date().year
        try:
            ms = c.cached(f"gk:{y}", 86400, lambda: bist.meetings(y), src="Borsa İstanbul")
        except FetchError as e:
            raise NoData("Genel kurul takvimi alınamadı", e.message())
        t = cal.today()
        rows = [{"code": m["code"], "d": m["d"], "t": (m["t"] or "")[:5], "typ": m["typ"], "ag": m["agenda"], "pl": m["place"], "st": "yapıldı" if m["done"] == "Evet" else "bekliyor" if m["d"] >= t else "–", "_o": abs(tr.to_date(m["d"]).toordinal() - tr.to_date(t).toordinal())} for m in ms if m["d"]]
        return U.table(f"{y} genel kurulları", [U.col("d", "Tarih", "date", al="l"), U.col("t", "Saat"), U.col("code", "Kod", "sym"), U.col("typ", "Tür"), U.col("ag", "Gündem", "str", w="wide", nm=True), U.col("st", "Durum"), U.col("pl", "Yer", "str", w="wide", nm=True)], sorted(rows, key=lambda r: -r["d"]), cmd="{code} DES", search=True)
    t = cal.today()
    a, b = (t, 99999999) if v == "n" else (ago(days=90), t)
    q = quotes.market()
    rows = []
    for e in mdb.rows("SELECT * FROM ca WHERE d BETWEEN ? AND ? ORDER BY d", a, b):
        px = (q.get(e["code"]) or {}).get("px")
        rows.append({"d": e["d"], "code": e["code"], "name": name(e["code"]), "typ": U.cell(ca.NAMES.get(e["typ"], "Sermaye işlemi"), tr.shorten(e["descr"] or "", 300)), "cash": e["cash"], "net": e["cash_net"], "dy": e["cash"] / px * 100 if e["cash"] and px else None, "paid": e["paid"] * 100 if e["paid"] else None, "bonus": e["bonus"] * 100 if e["bonus"] else None, "f": e["factor"], "in": (tr.to_date(e["d"]) - cal.date()).days})
    if not rows and not mdb.val("SELECT 1 FROM files WHERE src='ca' LIMIT 1"):
        raise NoData("Temettü ve sermaye işlemleri daha inmedi", "İlk yüklemeyle birlikte iner; gelince ekran kendiliğinden dolar.")
    c.src("İş Yatırım", t, "", "sermaye artırımları ve temettü")
    return U.table("Yaklaşan işlemler" if v == "n" else "Gerçekleşen işlemler", [U.col("d", "Tarih", "date", al="l"), U.col("in", "Gün", "int", tip="Bugüne uzaklık", nm=v == "p"), U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("typ", "İşlem"), U.col("cash", "Brüt temettü, TL", "n24", nm=True), U.col("net", "Net, TL", "n24"), U.col("dy", "Verim", "pc", dec=2, tip="Brüt temettü ÷ bugünkü fiyat"), U.col("paid", "Bedelli", "pc"), U.col("bonus", "Bedelsiz", "pc"), U.col("f", "Fiyat katsayısı", "n4", nm=True, tip="Düzeltilmiş fiyatta bu günden öncesine uygulanan çarpan")],
                   rows if v == "n" else rows[::-1], cmd="{code} DVD", empty="Açıklanmış yaklaşan işlem yok", search=True, note="Yalnız tarihi kesinleşmiş işlemler. Teklif aşamasındakiler `KAP` ekranındadır.")


# --- HARZ ----------------------------------------------------------------------------------------------------
@fn("HARZ", "Halka arzlar", "Piyasa", alias=("IPO", "HALKAARZ"), topics=("eod",), refresh=600, desc="Sırada bekleyen şirketler, son halka arzlar ve ilk işlem gününden bugüne getirileri")
def harz(c):
    """Getiri, ilk işlem gününün kapanışından hesaplanır. Kaynakta arz fiyatı yoktur; ilk gün çoğu hisse tavan olduğu için arzdan pay alanın getirisi genellikle yaklaşık %10 daha yüksektir."""
    v = c.cached("ipos", 86400, bist.ipos, src="Borsa İstanbul")
    bist_src(c, cal.last_expected_eod())
    q = quotes.market()
    b0 = bars.hist("IDX:XU100", ago(years=6))
    at = bars.asof(b0["d"], b0["c"])
    rows = []
    for x in v:
        r = inst.get("EQ:" + x["code"])
        if not r or not x["px"] or x["d"] < ago(years=5):
            continue
        h = bars.hist("EQ:" + x["code"], x["d"], adj="all")
        if not h["c"]:
            continue
        k = ca.cumulative(x["code"], [x["d"], cal.today()], "all")
        p0 = x["px"] * (k[0] if k else 1)
        px = (q.get(x["code"]) or {}).get("px") or h["c"][-1]
        bench = (b0["c"][-1] / at(x["d"]) - 1) * 100 if at(x["d"]) else None
        ret = (px / p0 - 1) * 100
        rows.append({"d": x["d"], "code": x["code"], "name": r["name"], "px0": x["px"], "p0": p0, "px": px, "ret": ret, "bench": bench, "ex": ((1 + ret / 100) / (1 + bench / 100) - 1) * 100 if bench is not None else None, "max": (max(h["c"]) / p0 - 1) * 100, "s": h["c"][::max(1, len(h["c"]) // 40)], "sector": r["sector"]})
    ys = sorted({r["d"] // 10000 for r in rows})
    m = lambda y, k: med(r[k] for r in rows if r["d"] // 10000 == y)
    y1 = [r for r in rows if r["d"] >= ago(years=1)]
    from . import _arz                             # _arz bu dosyadaki name'i kullanıyor
    return _arz.hat(c, v) + [U.tiles([("Son 1 yılda arz", len(y1), "int"), ("Medyan getiri, 1 yıl", med(r["ret"] for r in y1), "pct"), ("XU100'e göre medyan", med(r["ex"] for r in y1), "pct"), ("İlk gün kapanışının altında", 100 * sum(1 for r in y1 if r["ret"] < 0) / len(y1) if y1 else None, "pc")]),
            U.bars("Arz yılına göre medyan getiri, ilk günden bugüne", ys, [{"name": "Getiri", "v": [m(y, "ret") for y in ys], "color": 1}, {"name": "XU100'e göre", "v": [m(y, "ex") for y in ys], "color": 2}], f="pct", h=190),
            U.table("Halka arzlar", [U.col("d", "Arz", "date", al="l"), U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör"), U.col("px0", "İlk gün kapanışı", "px", nm=True), U.col("p0", "Düzeltilmiş", "px", nm=True, tip="İlk gün kapanışı, sonraki bölünme ve temettülere göre"), U.col("px", "Şimdi", "px", nm=True), U.col("ret", "Getiri", "pct"), U.col("bench", "XU100", "pct", nm=True), U.col("ex", "XU100'e göre", "pct"), U.col("max", "Zirvedeki getiri", "pct"), U.col("s", "Seyir", "spark")], rows, sort=["d", -1], cmd="{code} DES", limit=60, note="Getiri ilk işlem gününün kapanışına göredir; arz fiyatı kaynakta yer almaz. Borsadan çıkmış şirketler listede yoktur.")]

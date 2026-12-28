"""Şirket ekranları: SKOR ERN DVD ANR"""
from __future__ import annotations

import datetime as dt
import threading
import time
from bisect import bisect_right
from typing import Any, Dict, List, Optional, Tuple

from .. import dil
from ..core import bus, cache, cal, tr
from ..core.db import background, mdb
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..model import bars, ca, fin, inst, kapx, market, metrics, quotes, sirket as K, stats, temettu
from ..sources import isy
from . import _hukum, _listeler as liste, _yabanci as yb, fn
from . import ui as U
from ._ortak import ago, buyume, degisim, med, rf, temettu_payi
from .bildirim import stray
from ._pazar import pick
from .mali import SEKTOR, _load, yillar
from .piyasa import evren, name

PILLARS = tuple(market.SCORE)
_busy = threading.Event()
_tried = [0.0]


def _val(k: str, v: Optional[float], why: str = "") -> Any:
    """Alanın kendi biçimiyle hücre; boşsa nedeni üzerine gelince görünür."""
    return U.cell(v, why, f=market.fmt_of(k))


def _label(k: str) -> str:
    return market.field(k)[0]


# --- SKOR ----------------------------------------------------------------------------------------------------
@fn("SKOR", "Karne", "Hisse", opt=inst.STOCKS, uni=True, alias=("KARNE", "PUAN", "SCORE"), topics=("snap", "fin"), desc="Değer, kalite, büyüme, sağlamlık ve momentum puanı; bileşenleri, güçlü ve zayıf yanlar, Piotroski, Altman, sektördeki yeri ve puanın geçmişi", ex="THYAO SKOR")
def skor(c):
    """Her ölçü, aynı mali tablo türünü kullanan şirketler arasında yüzdeliğe çevrilir (100 en iyi). Başlığın puanı ölçülerinin ortalaması, toplam puan başlıkların ortalamasıdır. Zarar eden şirketin F/K puanı sıfırdır.
    Puan bir sıralamadır, tavsiye değildir. Ölçütlerin geçmişte işe yarayıp yaramadığını FKT ekranı sınar.
    ABD ve dünya hisselerinde aynı ölçüler yalnız kendi sanayi kolundaki şirketlerle kıyaslanır; o puan BIST puanıyla karşılaştırılmaz."""
    return stray(c, yb.skor(c) if yb.yabanci(c) else _skor_one(c)) if c.r else _skor_all(c)


def _history(c) -> Optional[dict]:
    """Geçmiş çeyreklerin puanları; yoksa arka planda hesaplanır (yaklaşık on saniye, ağ kullanmaz).
    Sonuç vermeyen hesap 150 saniye geçmeden yinelenmez: bitiş haberiyle yenilenen ekran onu hemen yeniden başlatırdı."""
    x = cache.read(K.HIST)
    if x is None and not _busy.is_set() and time.time() - _tried[0] > 150:
        _busy.set()

        def go():
            background()
            try:
                K.job_skor()
            except Exception:
                log.exception("puan geçmişi")
            finally:
                _tried[0] = time.time()
                _busy.clear()
            bus.publish("snap", {})
        threading.Thread(target=go, daemon=True, name="skor").start()
        c.warn("Puanın geçmişi arka planda hesaplanıyor; bitince ekran kendiliğinden yenilenir.")
    return x[0] if x else None


def _zone(z: float) -> Tuple[str, str]:
    return ("güvenli bölge", "good") if z > 5.85 else ("riskli bölge", "bad") if z < 4.35 else ("arada kalan bölge", "warn")


def _skor_one(c):
    d, sn = market.snap(True)
    x = sn.get(c.code)
    if not x:
        raise NoData(f"{c.code} için puan yok", "Puan yalnız işlem gören hisseler için hesaplanır." if not c.r["active"] else "İlk günlük hesap bu gece yapılacak.")
    c.src("Hesaplandı", d, "eod", "gün sonu fiyatı ve son mali tablo")
    ps = K.pillars(sn, c.code)
    if not x.get("grp"):
        c.warn("Mali tablosu kayıtlı değil; yalnız momentum puanı hesaplanabildi.")
    i, n = K.rank(sn, K.peers(sn, c.code, "grp"), c.code, "score")
    sec = K.peers(sn, c.code)
    j, m = K.rank(sn, sec, c.code, "score")
    kind = fin.tpl.NAMES.get(x.get("grp") or "", "")
    tiles: List[Any] = [("Toplam puan", x.get("score"), "n0", f"{n} şirkette {i}." if i else "en az dört başlık gerekir", "str", f"{kind} tablosu kullanan şirketler arasında", "SKOR u=")]
    tiles += [(p["name"], p["score"], "n0", f"sektör {tr.fmt(p['med'], 0)}" if p["med"] is not None else None, "str", market.TECH[p["id"]][3] + ". Altta sektör medyanı") if p["rows"] else (p["name"], None, "n0", "bu tablo türünde yok", "str") for p in ps]
    out: List[Any] = [y for y in (_hukum.karne(x.get("score"), ps, i, n, "", c.code), U.tiles(tiles)) if y]

    H = _history(c)
    own = (H or {}).get("codes", {}).get(c.code)
    hb = None
    if own:
        ks = [k for k in ("score", *PILLARS) if any(v is not None for v in own.get(k) or [])]
        i0 = min(next(i for i, v in enumerate(own[k]) if v is not None) for k in ks)      # yeni halka arzda ilk çeyrekler boştur
        cols = [fin.label(p) for p in H["periods"][i0:]] + ["Bugün"]
        hb = U.heat("Puanın geçmişi", ["Toplam" if k == "score" else market.SCORE[k][0] for k in ks], cols, [[*own[k][i0:], x.get(k)] for k in ks], "n0", lo=0, hi=100,
                    note="Sütun: o dönemin bilançosu açıklandığında bilinen tablo ve fiyatla puan (ara dönem 45, yıl sonu 75 gün sonra). Yalnız bugün işlem gören şirketler arasında; sonradan borsadan çıkanlar sıralamada yoktur.")
    bb = U.bars("Sektöre göre", [p["name"] for p in ps if p["rows"]], [{"name": c.code, "v": [p["score"] for p in ps if p["rows"]], "color": 1}, {"name": f"{x.get('sector') or 'Sektör'} medyanı", "v": [p["med"] for p in ps if p["rows"]], "color": "mute"}], f="n0", horiz=True, h=230)
    out.append(U.row(bb, hb, w=(2, 3)) if hb else bb)

    up, dn = K.edges(sn, c.code)
    edge = lambda t, rs: U.table(t, [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Sektör medyanı", "n2", tip=SEKTOR), U.col("p", "Yüzdelik", "n0", tip="Aynı tablo türündeki şirketler arasında; 100 en iyi")],
                                 [{"n": U.cell(_label(r["k"]), market.field(r["k"])[3]), "v": _val(r["k"], r["v"], r["why"]), "med": _val(r["k"], r["med"]), "p": r["p"]} for r in rs[:7]], nosort=True, search=False, csv=False, empty="Bu uçta ölçü yok")
    out.append(U.row(edge("Güçlü yanlar", up), edge("Zayıf yanlar", dn)))

    rows = []
    for p in ps:
        g = f"{p['name']}: {tr.fmt(p['score'], 0)} puan" if p["score"] is not None else f"{p['name']}: puan yok"
        for r in p["rows"]:
            rows.append({"g": g, "n": U.cell(_label(r["k"]), market.field(r["k"])[3]), "v": _val(r["k"], r["v"], r["why"]), "med": _val(r["k"], r["med"]), "ps": r["ps"], "p": U.cell(r["p"], r["why"]), "why": r["why"] or market.field(r["k"])[3]})
    out.append(U.table("Puanın bileşenleri", [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Sektör medyanı", "n2", tip=SEKTOR), U.col("ps", "Sektörde yüzdelik", "bar", dec=0, tip=f"{len(sec)} şirket; beşten az şirkette hesaplanmaz"), U.col("p", "Bütün şirketlerde", "bar", dec=0, tip="Puana giren yüzdelik: aynı tablo türündeki bütün şirketler arasında"), U.col("why", "Nasıl hesaplanır", w="wide")], rows, group="g", nosort=True, search=False))

    out += _tests(c, x, sn, sec)
    top = sorted((k for k in sec if sn[k].get("score") is not None), key=lambda k: -sn[k]["score"])
    if len(top) > 1:
        show = top[:12] + ([c.code] if c.code not in top[:12] else [])
        out.append(U.table(f"{x.get('sector')}: {m} şirkette {j}." if j else f"{x.get('sector')} sıralaması", [U.col("i", "Sıra", "int"), U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("score", "Toplam", "n0", heat="seq")] + [U.col(k, market.SCORE[k][0], "n0", heat="seq") for k in PILLARS] + [U.col("fk", "F/K", "x"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")],
                           [dict({a: sn[k].get(a) for a in ("score", *PILLARS, "fk", "y1", "mcap")}, i=top.index(k) + 1 if k in top else None, code=k, name=name(k), _s="hl" if k == c.code else "") for k in show], nosort=True, search=False, cmd="{code} SKOR", note=(f"Toplam puanı hesaplanabilen {len(top)} şirket; ötekilerde dört başlık dolmuyor. " if len(top) < len(sec) else "") + f"Bütün sektör: `SEKT {x.get('sector')}`. Çarpan kıyası: `{c.code} RV`."))
    return out


def _tests(c, x: dict, sn: Dict[str, dict], sec: List[str]) -> List[dict]:
    """Piotroski ve Altman; banka ve sigortada nedenle birlikte kendi ölçüleri."""
    grp = x.get("grp")
    if not grp:
        return []
    if grp != "XI_29":
        ks = [k for k, v in metrics.CAT.items() if v[1] in ("Banka", "Sigorta", "Finansman") and grp in v[5]]
        rows = [{"n": U.cell(_label(k), market.field(k)[3]), "v": _val(k, x.get(k), "" if x.get(k) is not None else "Tabloda kalem yok"), "med": _val(k, stats.median([sn[q][k] for q in sec if sn[q].get(k) is not None])), "ps": K.standing(sn, sec, c.code, k) if K.sign(k) else None, "why": market.field(k)[3]} for k in ks]
        what = {"UFRS": "bankada borçlanmak işin kendisidir", "UFRS_K": "sigortada yükümlülüğün çoğu teknik karşılıktır"}.get(grp, "finansman şirketinde borçlanmak işin kendisidir")
        return [U.note(f"Altman Z″ ve Piotroski F burada hesaplanmaz: {what}; dönen varlık, stok ve brüt kâr kalemleri de bu tabloda yoktur. Sağlamlık başlığı bu yüzden puana girmez, yerine aşağıdaki ölçülere bak."),
                U.table("Bu tablo türünün kendi ölçüleri", [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Sektör medyanı", "n2", tip=SEKTOR), U.col("ps", "Sektörde yüzdelik", "bar", dec=0, tip="100 en iyi"), U.col("why", "Nasıl hesaplanır", w="wide")], rows, nosort=True, search=False, csv=False)]
    try:
        f = fin.load(c.code, fetch=False)
    except UserError:
        return []
    n, ts = metrics.fscore(f, f.last)
    mark = {True: U.cell("Geçti", c="good"), False: U.cell("Geçmedi", c="bad"), None: U.cell("Hesaplanamadı", "Gerekli dönem kayıtta yok", "mute")}
    a = U.table(f"Piotroski: {n} / 9" if n is not None else "Piotroski", [U.col("n", "Sınama"), U.col("ok", "Sonuç"), U.col("t", "Bir yıl önce → şimdi", w="wide")], [{"n": t[0], "ok": mark[t[1]], "t": t[2]} for t in ts], nosort=True, search=False, csv=False,
                note=f"{fin.label(f.last)} bilançosuna göre, son 12 ay. 7 ve üstü güçlü, 3 ve altı zayıf sayılır." if ts else "", empty="Bir yıl önceki tablo kayıtta yok")
    z, zs = K.altman(f)
    if z is None:
        return [a]
    t, tone = _zone(z)
    b = U.table(f"Altman Z″: {tr.fmt(z, 2)}, {t}", [U.col("n", "Parça"), U.col("x", "Oran", "n3"), U.col("w", "Katsayı", "n2"), U.col("c", "Katkısı", "chg", dec=2)], zs, nosort=True, search=False, csv=False, foot={"n": "Toplam", "c": z},
                note="5,85 üstü güvenli, 4,35 altı riskli. Eşikler gelişen piyasalar için yayımlanmış genel eşiklerdir; iflas kestirimi değil, uyarı işaretidir.")
    return [U.row(a, b)]


def _skor_all(c):
    p = evren(c, "XU100", lo=4)
    if not p.tr:
        return liste.skor(c, p)
    every = market.snap(True)[1]
    sn = {k: x for k, x in p.sn.items() if x.get("score") is not None}
    stray(c)
    if not sn:
        return U.note("Bu evrende puanı hesaplanmış hisse yok. Puanlar gün sonu hesabıyla birlikte yazılır.", "warn")
    H = _history(c) or {}
    was = lambda k: ((H.get("codes") or {}).get(k, {}).get("score") or [None, None])[-2:][0]
    rows = []
    for i, (k, x) in enumerate(sorted(sn.items(), key=lambda q: -q[1]["score"])):
        w = was(k)
        rows.append(dict({a: x.get(a) for a in ("sector", "score", *PILLARS, "fk", "roe", "y1", "mcap")}, i=i + 1, code=k, name=name(k), dz=round(x["score"] - w) if w is not None else None))
    mv = [r for r in rows if r["dz"] is not None]
    hi, lo = (max(mv, key=lambda r: r["dz"]), min(mv, key=lambda r: r["dz"])) if mv else (None, None)
    c.title = "Karne"
    big = {r["code"] for r in sorted(rows, key=lambda r: -(r["mcap"] or 0))[:45]}
    pts = [{"x": x["s_deger"], "y": x["s_kalite"], "l": k if k in big else "", "sym": k, "n": dil.Ham(name(k) if k in big else f"{k} {name(k)}"), "t": [["Toplam puan", tr.fmt(x["score"], 0)]]} for k, x in sn.items() if x.get("s_deger") is not None and x.get("s_kalite") is not None]
    by: Dict[str, List[dict]] = {}
    for x in sn.values():
        by.setdefault(x.get("sector") or "Diğer", []).append(x)
    srow = [dict({k: med(x.get(k) for x in v) for k in ("score", *PILLARS)}, s=s, n=len(v), _cmd=f"SEKT {s}") for s, v in by.items() if len(v) >= 2]
    heat = [U.col(k, market.SCORE[k][0], "n0", heat="seq") for k in PILLARS]
    return [U.tiles([("Şirket", len(sn), "int", f"bütün borsada {sum(1 for x in every.values() if x.get('score') is not None)}", "str"), ("En yüksek puan", rows[0]["code"], "str", f"{tr.fmt(rows[0]['score'], 0)} puan", "str", rows[0]["name"], f"{rows[0]['code']} SKOR"),
                     ("En çok yükselen", hi["code"], "str", f"{tr.fmt(hi['dz'], 0, True)} puan, bir önceki çeyreğe göre", "str", hi["name"], f"{hi['code']} SKOR") if hi else None, ("En çok gerileyen", lo["code"], "str", f"{tr.fmt(lo['dz'], 0, True)} puan, bir önceki çeyreğe göre", "str", lo["name"], f"{lo['code']} SKOR") if lo else None,
                     ("Etkenler işe yarıyor mu?", "FKT", "str", "geçmişe dönük sınama", "str", "", "FKT")]),
            U.row(U.scatter("Ucuzluk ve kalite", pts, ("Değer puanı", "n0", 50), ("Kalite puanı", "n0", 50), h=360, labels=True, fn="SKOR", note="Sağ üst: hem ucuz hem kaliteli. Sol üst: kaliteli ama pahalı. Sağ alt: ucuz ama kalitesi düşük."),
                  U.table("Sektör medyanları", [U.col("s", "Sektör"), U.col("n", "Şirket", "int"), U.col("score", "Toplam", "n0", heat="seq")] + heat, srow, sort=["score", -1], search=False, limit=16), w=(1, 1)),
            U.table("Puan sıralaması", [U.col("i", "Sıra", "int"), U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("sector", "Sektör"), U.col("score", "Toplam", "n0", heat="seq"), U.col("dz", "Değişim", "chg", dec=0, tip="Bir önceki çeyreğin bilançosu açıklandığındaki puana göre")] + heat + [U.col("fk", "F/K", "x"), U.col("roe", "ROE", "pc"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")],
                    rows, sort=["score", -1], cmd="{code} SKOR", limit=100, search=True, note="Banka, sigorta ve finansman şirketleri kendi aralarında puanlanır; onlarda sağlamlık başlığı yoktur.")]


# --- ERN -----------------------------------------------------------------------------------------------------
@fn("ERN", "Bilanço etkisi", "Hisse", opt=inst.STOCKS, alias=("BILANCOLAR", "EARN", "KAZANC"), topics=("fin", "snap", "kap"), desc="Bilançonun açıklandığı gün ve ardından fiyatın yaptığı; reel ve nominal büyüme, marj, sıradaki bilançonun son günü; bütün şirketler için dönem panosu", ex="THYAO ERN")
def ern(c):
    """Tepki, bilançodan önceki son kapanışa göre ölçülür. Kapanıştan sonra gelen bilançoyu ertesi işlem günü fiyatlar. Düzeltilip yeniden yayımlanan raporda ilk bildirim esas alınır. Getiriler temettü dahildir; fark XU100'e göredir. ABD ve dünya hisselerinde çeyreklerin satışı, FAVÖK'ü ve kârı geçen yılın aynı dönemiyle kıyaslanır, değişimler nominaldir. Tepki ABD'ye bildirim veren şirkette hesaplanır: getiriler temettüsüzdür, fark şirketin kendi borsasının endeksine göredir."""
    return stray(c, yb.ern(c) if yb.yabanci(c) else _ern_one(c)) if c.r else _ern_all(c)


def _nominal(f: fin.Fin, k: str, p: int) -> Optional[float]:
    """Çeyreğin yıllık nominal büyümesi. TMS 29'da tablo iki dönemi aynı parayla verir; aradaki enflasyon geri eklenir."""
    if not f.tms:
        return f.growth(k, p, "q", "tl")
    g, a, b = f.growth(k, p, "q", "reel"), f.cpi(f.real(p)), f.cpi(f.real(p - 100))
    return ((1 + g / 100) * a / b - 1) * 100 if g is not None and a and b else None


def _lab(f: fin.Fin, p: int) -> str:
    """Dönem adı; hesap yılı takvim yılından farklıysa (spor kulüpleri gibi) dönemin gerçekten bittiği ay da yazılır."""
    return fin.label(p) + (f", {tr.month(f.real(p), True)}" if f.off else "")


REV = {"XI_29": ("rev", "Satış"), "UFRS": ("rev", "Faaliyet geliri"), "UFRS_K": ("prem", "Kazanılmış prim"), "XI_29K": ("rev", "Gelir")}


def _windows(c) -> List[dict]:
    """Önümüzdeki yasal bildirim süreleri, bütün şirketler; günde bir kez."""
    t = cal.date()
    try:
        return c.cached("ern:sure", 86400, lambda: kapx.expected(t - dt.timedelta(days=1), t + dt.timedelta(days=150)), src="KAP")
    except FetchError as e:
        c.warn(f"Yasal bildirim süreleri alınamadı: {e.message()}")
        return []


def _planned(code: str) -> Dict[Tuple[int, int], int]:
    """Şirketin Finansal Takvim bildiriminde yazdığı günler: (yıl, çeyrek) → gün. Okunmamışsa arka planda istenir."""
    r = mdb.row("SELECT k.idx FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.subject='Finansal Takvim' AND k.d>=? ORDER BY k.idx DESC LIMIT 1", code, ago(days=200))
    if not r:
        return {}
    key = f"kapn{kapx.VER}:{r['idx']}"
    x = cache.read(key)
    if x is None:
        kapx.later(f"takvim:{r['idx']}", lambda: cache.write(key, kapx.load(r["idx"]), "KAP"), code)
        return {}
    return kapx.calendar(x[0])


def _ern_one(c):
    f = _load(c, 17)
    code, now = c.code, cal.today()
    if kapx.archive(code, ago(years=3)):
        c.warn("Geçmiş bilançoların açıklanma günleri KAP'tan getiriliyor; bitince tepkiler tabloya eklenir.")
    rs = {p: r for p, r in K.reports(code).items() if p >= fin.back(f.last, 11)}
    first = min([r["d"] for r in rs.values()] or [now])
    d, px, bx = kapx.prices(code, tr.ymd(tr.to_date(first) - dt.timedelta(days=60)))
    q = c.quote()
    if d and quotes.newer(q, d[-1]):        # gün içinde son fiyat da sayılır
        b = quotes.get("IDX:XU100")
        d, px, bx = d + [q["d"]], px + [q["px"]], bx + [b["px"]]
    re = K.reactions(rs, d, px, bx)
    kr, nr = REV[f.grp]
    ps = [p for p in f.axis("q", 12) if f.get(kr, p, "q") is not None or f.get("net", p, "q") is not None][::-1]
    late = [p for p in rs if p > f.last]
    c.title = "Bilanço etkisi"
    x1 = K.summary(v["x1"] for v in re.values())
    last = max(rs) if rs else None
    # sıradaki bilanço
    nxt = fin.shift(max([f.last] + late), 3)
    title = ((inst.get("EQ:" + inst.main_class(code)) or {}).get("meta") or {}).get("title")
    win = next((w for w in sorted(_windows(c), key=lambda w: w["d1"]) if w["title"] == title and w["d1"] >= now), None)
    plan = _planned(code).get((nxt // 100, nxt % 100 // 3))
    lag = [(tr.to_date(r["d"]) - _end(f.real(p))).days for p, r in rs.items() if p % 100 == nxt % 100]
    guess = tr.ymd(_end(f.real(nxt)) + dt.timedelta(days=round(stats.median(lag)))) if lag else None
    when = plan or (win or {}).get("d1")
    left = (tr.to_date(when) - cal.date()).days if when else None
    yillik = lambda k, p=f.last: degisim(f.get(k, p, "q", "reel", p), f.get(k, p - 100, "q", "reel", p))
    own = "" if f.tms else "; aşağıdaki tablo bütün çeyrekleri aynı paraya getirdiği için orada biraz büyük görünür"
    tiles = [("Son bilanço", _lab(f, last or f.last), "str", tr.day(rs[last]["d"]) if last else "açıklanma günü kayıtta yok", "str", "Altta KAP'a gönderildiği gün", f"KAP {rs[last]['idx']}" if last else f"{code} FA"),
             (f"Açıklanan {tr.lower(nr)}, TL", f.get(kr, f.last, "q"), "big", yillik(kr), "pct", "Şirketin açıkladığı çeyrek tutarı" + own + ". Altta geçen yılın aynı çeyreğine göre reel değişim"), ("Açıklanan net kâr, TL", f.get("net", f.last, "q"), "big", yillik("net"), "pct", "Şirketin açıkladığı çeyrek tutarı" + own + ". Altta geçen yılın aynı çeyreğine göre reel değişim"),
             ("İlk gün tepkisi", re[last]["x1"], "pct", f"hisse {tr.pct(re[last]['r1'], 1, True)}, fark XU100'e göre", "str") if last and re[last]["x1"] is not None else None,
             ("Olağan ilk gün oynaması", x1["abs"], "pc", f"{x1['n']} bilançonun {round(x1['win'] * x1['n'] / 100)} tanesinde endeksi geçti", "str", "XU100'e göre ilk gün farkının mutlak ortalaması") if x1 and x1["n"] >= 3 else None,
             ("Sıradaki bilanço", when, "date", (f"{_lab(f, nxt)}: " + ("şirketin açıkladığı gün" if plan else "yasal son gün") + (f", {left} gün kaldı" if left and left > 0 else "")) if when else f"{_lab(f, nxt)}: süre bilinmiyor", "str")]
    out: List[Any] = [U.tiles(tiles)]

    qs = ps[::-1]
    lab = [_lab(f, p) for p in qs]
    unit = tr.month(f.real(f.last))
    a = U.bars(f"Net kâr, çeyreklik, {unit} parasıyla", lab, [{"name": "Net kâr", "v": [f.get("net", p, "q", "reel") for p in qs], "color": 1}], f="big", h=190)
    rp = [p for p in qs if p in re and re[p]["x1"] is not None]
    b = U.bars("Bilançodan sonra XU100'e göre fark", [_lab(f, p) for p in rp], [{"name": f"{n}. gün", "v": [re[p][f"x{n}"] for p in rp], "color": i + 1} for i, n in enumerate(K.STEPS)], f="pct", h=190) if len(rp) > 1 else None
    out.append(U.row(a, b) if b else a)

    rows = []
    for p in sorted(set(ps) | set(late), reverse=True):
        r, x = rs.get(p), re.get(p, {})
        has = p in f.data
        m = f.get("ebitda", p, "q", "", p) if f.grp == "XI_29" and has else None
        rv = f.get(kr, p, "q", "", p) if has else None
        row = {"p": _lab(f, p), "ts": _stamp(r["ts"]) if r else None, "rev": f.get(kr, p, "q", "reel") if has else None, "g": yillik(kr, p) if has else None, "gn": buyume(_nominal(f, kr, p)) if has else None, "m": metrics.div(m, rv, 100) if rv and rv > 0 else None,
               "net": f.get("net", p, "q", "reel") if has else None, "k": yillik("net", p) if has else None, "o": x.get("o"), "_cmd": f"KAP {r['idx']}" if r else None, "_s": "hl" if p == last else ""}
        for n in K.STEPS:
            row[f"r{n}"], row[f"x{n}"] = x.get(f"r{n}"), x.get(f"x{n}")
        rows.append(row)
    ebm = f.grp == "XI_29"
    out.append(U.table("Çeyrek çeyrek", [U.col("p", "Dönem"), U.col("ts", "Açıklandı", "dt", al="l"), U.col("rev", "TL", "big", top=nr), U.col("g", "Reel büyüme", "pct", top=nr, tip="Geçen yılın aynı çeyreğine göre, enflasyondan arındırılmış"), U.col("gn", "Nominal", "pct", top=nr, tip="Aynı karşılaştırma, enflasyon dahil" + ("; TMS 29 tablosundan TÜFE ile geri çevrildi" if f.tms else "")),
                                         U.col("m", "FAVÖK marjı", "pc") if ebm else None, U.col("net", "TL", "big", top="Net kâr"), U.col("k", "Reel büyüme", "pct", top="Net kâr", tip="Net kârın geçen yılın aynı çeyreğine göre reel değişimi"), U.col("o", "Önceki 5 gün", "pct", tip="Açıklamadan önceki beş işlem gününde XU100'e göre fark"),
                                         *(U.col(k + str(n), ad, "pct", top=f"{n}. gün", tip=tip) for n in (1, 5, 20) for k, ad, tip in (("r", "Getiri", "Açıklamadan önceki kapanıştan o günün kapanışına"), ("x", "XU100 farkı", "Aynı sürede XU100'ün getirisinden farkı")))],
                       rows, nosort=True, search=False, note=f"Tutarlar {unit} parasıyla. " + ("Şirket TMS 29 uyguluyor; nominal büyüme TÜFE ile geri hesaplanmıştır. " if f.tms else "Çeyreğin ortalama parasından dönem sonuna taşındığı için son çeyrek de açıklanan tutardan biraz büyük görünür. ") + "Satıra tıklayınca KAP bildirimi açılır."))
    srow = []
    for k, n in (("o", "Önceki 5 gün"), ("x1", "1. gün"), ("x5", "5. gün"), ("x20", "20. gün")):
        s = K.summary(v[k] for v in re.values())
        if s and s["n"] > 2:
            srow.append({"n": n, "c": s["n"], "avg": s["avg"], "med": s["med"], "win": s["win"], "hi": s["hi"], "lo": s["lo"]})
    t = U.table("Tepkinin özeti, XU100'e göre", [U.col("n", "Süre"), U.col("c", "Bilanço", "int"), U.col("avg", "Ortalama", "pct"), U.col("med", "Medyan", "pct"), U.col("win", "Endeksi geçen", "pc", dec=0), U.col("hi", "En iyi", "pct"), U.col("lo", "En kötü", "pct")], srow, nosort=True, search=False, csv=False,
                note="Az sayıda gözlem: tek bir bilanço ortalamayı çok değiştirir. Bütün şirketlerin ortalama seyri: `OLAY t=bilanco|OLAY bilanço`.") if srow else U.note("Tepkinin özeti için en az üç bilançonun açıklanma günü ve fiyatı gerekir." + ("" if len(rs) > 2 else f" KAP arşivinde {code} için {len(rs)} bilanço bildirimi var."))
    nx = U.kv("Sıradaki bilanço", [("Dönem", _lab(f, nxt), "str"), ("Şirketin açıkladığı gün", plan, "date", "KAP'taki Finansal Takvim bildirimi" if plan else "Şirket bu dönem için takvim bildirmemiş ya da bildirim henüz okunmadı"), ("Yasal son gün", (win or {}).get("d1"), "date", f"{(win or {}).get('term') or ''} raporu, KAP bildirim takvimi"),
                                      ("Geçmişe göre beklenen gün", guess, "date", "Kestirim: aynı çeyreğin raporu geçmişte dönem bitiminden medyan kaç gün sonra geldiyse"), ("Geçen yıl aynı dönem", rs[nxt - 100]["d"] if nxt - 100 in rs else None, "date"),
                                      ("Analist tahminleri", "EE", "str", "", "", f"{code} EE"), ("Mali tablolar", "FA", "str", "", "", f"{code} FA"), ("Bilanço bildirimleri", "KAP", "str", "", "", f"{code} KAP k=rapor")], cols=1)
    out.append(U.row(t, nx, w=(3, 2)))
    return out


def _end(ym: int) -> dt.date:
    """Ayın son günü."""
    y, m = divmod(ym, 100)
    return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)


def _stamp(ts: str) -> float:
    return dt.datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=cal.TZ).timestamp()


_season: Dict[str, tuple] = {}


def _board(sn: Dict[str, dict], p: int) -> List[dict]:
    """Dönemin raporunu açıklayan şirketler: büyümeler gün sonu fotoğrafından, tepki fiyat matrisinden."""
    key = (p, mdb.val("SELECT MAX(idx) FROM kap WHERE cls='FR'"), market.snap()[0], mdb.val("SELECT MAX(fetched) FROM fin", default=0))
    if _season.get("k") == key:
        return _season["v"]
    rs = K.season(p)
    P = market.panel(520)
    bx = market.bench_col(P)
    out = []
    for code, x in sn.items():
        if code != inst.main_class(code):
            continue
        r, have = rs.get(code), x.get("period") == p
        if not r and not have:
            continue
        row = {"code": code, "name": name(code), "sector": x.get("sector"), "grp": x.get("grp"), "ts": _stamp(r["ts"]) if r else None, "idx": r["idx"] if r else None, "late": r["late"] if r else 0, "mcap": x.get("mcap"), "y1": x.get("y1")}
        if have:
            row.update({k: x.get(k) for k in ("gq_rev", "gq_ebitda", "gq_net")})
        if r and P.T.get(code):
            for n in K.STEPS:
                row[f"r{n}"], row[f"x{n}"] = kapx.move(P.days, P.T[code], bx, r["ts"], n)
        out.append(row)
    _season.update(k=key, v=out)
    return out


def _ern_all(c):
    b = pick(c, world=True, ix=True)
    if b.id != "TR":
        return liste.ern(c, evren(c, b=b, lo=3))
    stray(c)
    d, sn = market.snap(True)
    cnt: Dict[int, int] = {}
    for k, x in sn.items():
        if x.get("period") and k == inst.main_class(k):
            cnt[x["period"]] = cnt.get(x["period"], 0) + 1
    p = max((q for q, n in cnt.items() if n >= max(5, 0.02 * sum(cnt.values()))), default=0)
    if not p:
        return U.note("Mali tablolar henüz yüklenmedi.", "warn")
    rows = _board(sn, p)
    c.title, c.sub = "Bilanço etkisi", f"{fin.label(p)} dönemi"
    c.src("İş Yatırım", d, "eod", "mali tablolar")
    c.src("KAP", int((mdb.val("SELECT MAX(ts) FROM kap") or "0")[:10].replace("-", "")) or None, "", "açıklanma günleri")
    tot = sum(1 for k, x in sn.items() if k == inst.main_class(k))
    _history(c)
    hist = {int(k): v for k, v in ((cache.read("ern:gecmis") or [{}])[0]).items()}
    g = lambda k, rs=rows: med(r.get(k) for r in rs)
    pv = hist.get(fin.back(p))
    was = lambda i: med(v[i] for v in pv.values()) if pv else None
    share = lambda v: 100 * sum(1 for a in v if a > 0) / len(v) if v else None
    up = share([r["gq_net"] for r in rows if r.get("gq_net") is not None])
    cur = hist.get(p) or {}
    turn = lambda a, b: sum(1 for v in cur.values() if v[3] == a and v[4] == b)
    prev = lambda v: f"önceki çeyrek {tr.pct(v, 1, True)}" if v is not None else None
    out: List[Any] = [U.tiles([("Açıklayan şirket", len(rows), "int", f"{tot} şirketin %{tr.suf(tr.fmt(100 * len(rows) / tot, 0))}", "str"), ("Satış, medyan reel", g("gq_rev"), "pct", prev(was(0)), "str", "Geçen yılın aynı çeyreğine göre, enflasyondan arındırılmış"),
                               ("FAVÖK, medyan reel", g("gq_ebitda"), "pct", prev(was(1)), "str"), ("Net kâr, medyan reel", g("gq_net"), "pct", prev(was(2)), "str", "Yalnız iki dönemde de kârda olan ya da geçen yıl kârda olan şirketlerde hesaplanabilir"), ("Kârını reel artıran", up, "pc", "geçen yıl kârda olanların içinde", "str"),
                               ("Zarardan kâra", turn(1, 0), "int", f"kârdan zarara {turn(0, 1)}", "str") if cur else None, ("İlk gün, medyan", g("x1"), "pct", "XU100'e göre", "str")])]
    if hist:
        qs = [q for q in sorted(hist) if q <= p]
        out.append(U.row(U.bars("Çeyrek büyümesinin medyanı, reel", [fin.label(q) for q in qs], [{"name": n, "v": [med(v[i] for v in hist[q].values()) for q in qs], "color": i + 1} for i, n in enumerate(("Satış", "FAVÖK", "Net kâr"))], f="pct", h=200, note="Geçen yılın aynı çeyreğine göre. Bugün işlem gören şirketler; geçmiş çeyreklerde yalnız tablosu kayıtlı olanlar."),
                          U.bars("Kâr eden şirketlerin payı", [fin.label(q) for q in qs], [{"name": "Kârda", "v": [share([v[3] for v in hist[q].values() if v[3] is not None]) for q in qs], "color": 1}], f="pc", h=200), w=(3, 2)))
    by: Dict[str, List[dict]] = {}
    for r in rows:
        by.setdefault(r["sector"] or "Diğer", []).append(r)
    srow = [{"s": s, "n": len(v), "rev": g("gq_rev", v), "eb": g("gq_ebitda", v), "net": g("gq_net", v), "up": share([r["gq_net"] for r in v if r.get("gq_net") is not None]), "x1": g("x1", v), "x20": g("x20", v), "_cmd": f"SEKT {s}"} for s, v in by.items()]
    out.append(U.table("Sektörler", [U.col("s", "Sektör"), U.col("n", "Açıklayan", "int"), U.col("rev", "Satış, reel", "pct"), U.col("eb", "FAVÖK, reel", "pct"), U.col("net", "Net kâr, reel", "pct"), U.col("up", "Kârını artıran", "pc", dec=0), U.col("x1", "İlk gün farkı", "pct", tip="XU100'e göre, medyan"), U.col("x20", "20. gün farkı", "pct", tip="XU100'e göre, medyan")], srow, sort=["net", -1], search=False, limit=40, note="Büyüme ve tepki sütunları medyandır. Net kârda −%100'ün altı, ortadaki şirketin kârdan zarara geçtiğini gösterir; bankada, sigortada ve finansman şirketinde FAVÖK yoktur."))
    G1, G2 = "Reel büyüme", "XU100'e göre fark"
    yaz = lambda r: dict(r, **{k: buyume(r.get(k)) for k in ("gq_rev", "gq_ebitda", "gq_net")})
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("gq_net", "Net kâr, reel", "pct"), U.col("r1", "İlk gün getirisi", "pct"), U.col("x1", "İlk gün", "pct", top=G2), U.col("x20", "20. gün", "pct", top=G2)]
    seen = [r for r in rows if r.get("x1") is not None]
    best = sorted(seen, key=lambda r: -r["x1"])
    kw = dict(nosort=True, search=False, csv=False, cmd="{code} ERN")
    if len(best) >= 16:
        out.append(U.row(U.table("Bilançoya en iyi tepki", cols, [yaz(r) for r in best[:8]], **kw), U.table("Bilançoya en kötü tepki", cols, [yaz(r) for r in best[::-1][:8]], **kw)))
    full = [U.col("ts", "Açıklandı", "dt", al="l"), U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("sector", "Sektör"), U.col("gq_rev", "Satış", "pct", top=G1), U.col("gq_ebitda", "FAVÖK", "pct", top=G1), U.col("gq_net", "Net kâr", "pct", top=G1, tip="Geçen yılın aynı çeyreğine göre; geçen yıl zarar edenlerde boş"), U.col("r1", "İlk gün getirisi", "pct"), U.col("x1", "İlk gün", "pct", top=G2), U.col("x5", "5. gün", "pct", top=G2), U.col("x20", "20. gün", "pct", top=G2), U.col("mcap", "Piyasa değeri", "big")]
    out.append(U.table("Son açıklayanlar", full, [yaz(r) for r in sorted(rows, key=lambda r: -(r["ts"] or 0))], sort=["ts", -1], cmd="{code} ERN", limit=30, search=True, note=f"Büyümeler geçen yılın aynı çeyreğine göredir. Açıklanma günü boş olanlar, KAP arşivinin başladığı {tr.day(mdb.val('SELECT MIN(d) FROM kap', default=0) or d)} gününden önce açıklamıştır." if any(not r["ts"] for r in rows) else "Büyümeler geçen yılın aynı çeyreğine göredir."))
    out += _deadlines(c, sn, p, {r["code"] for r in rows})
    return out


def _deadlines(c, sn: Dict[str, dict], p: int, done: set) -> List[dict]:
    """Yaklaşan yasal süreler ve henüz açıklamayanlar."""
    now = cal.today()
    of = {((inst.get("EQ:" + k) or {}).get("meta") or {}).get("title"): k for k in sn if k == inst.main_class(k)}
    ws = [dict(w, code=of[w["title"]]) for w in _windows(c) if w["title"] in of and w["d1"] >= now]
    if not ws:
        return []
    by: Dict[Tuple[int, str], List[str]] = {}
    for w in ws:
        by.setdefault((w["d1"], w["term"]), []).append(w["code"])
    rows = [{"d": d1, "left": (tr.to_date(d1) - cal.date()).days, "t": t, "n": len(v), "c": ", ".join(sorted(v)[:14]) + (f" ve {len(v) - 14} şirket" if len(v) > 14 else "")} for (d1, t), v in sorted(by.items())]
    return [U.table("Yasal son günler", [U.col("d", "Son gün", "date", al="l"), U.col("left", "Kalan gün", "int"), U.col("t", "Rapor"), U.col("n", "Şirket", "int"), U.col("c", "Şirketler", w="wide")], rows, nosort=True, search=False, limit=12, note="KAP'ın bildirim takvimi. Konsolide rapor verenlerin süresi daha uzundur; ek süre alanlar ve hesap dönemi farklı olanlar ayrı satırdadır.")]


# --- DVD -----------------------------------------------------------------------------------------------------
@fn("DVD", "Temettü", "Hisse", opt=inst.STOCKS, uni=True, alias=("TEMETTU", "DIVIDEND"), topics=("eod", "fin", "snap"), desc="Temettü geçmişi nominal, reel ve dolarla; verim, dağıtma oranı, fiyatın temettüyü geri kazanması, sermaye artırımları; bütün borsa için verim sıralaması", ex="TUPRS DVD")
def dvd(c):
    """Tutarlar brüttür ve bugünkü pay sayısına çevrilmiştir: sonradan bölünen hissede eski temettü küçülür. Reel tutar ödeme ayından bugüne TÜFE ile, dolar tutarı ödeme gününün kuruyla hesaplanır. Net tutar gerçek kişiye uygulanan stopajdan sonrasıdır.
    ABD ve dünya hisselerinde tutarlar hissenin kendi parasıyla ve brüttür; ödemenin tarihi yerine hak düşüm günü yazar."""
    return stray(c, yb.dvd(c) if yb.yabanci(c) else _dvd_one(c)) if c.r else _dvd_all(c)


def _usd():
    h = bars.hist("FX:USDTRY", fresh=False)
    return bars.asof(h["d"], h["c"], 15)


def _dvd_one(c):
    code, now = c.code, cal.today()
    m = c.opt("m", "Para", [("reel", "Bugünkü TL"), ("tl", "Ödendiği günkü TL"), ("usd", "Dolar")], "reel")
    q = c.quote()
    px = q["px"]
    ys, pays = K.dividend_years(code, _usd()), metrics.dividends(code, 0, now)
    fut = [e for e in ca.events(code) if e["d"] > now and e["cash"]]
    if ys and all(y["reel"] is None for y in ys):
        m = "tl" if m == "reel" else m
        c.warn("Enflasyon serisi henüz indirilmedi; reel tutarlar ve dağıtım oranları boş.")
    c.src("İş Yatırım", None, "", "temettü ve sermaye artırımları")
    c.title = "Temettü"
    h = bars.hist(c.sym, 0, adj="split", fresh=False)
    days = [d for d, v in zip(h["d"], h["c"]) if v]
    cl = [v for v in h["c"] if v]
    sn = market.snap(True)[1]
    x = sn.get(code) or {}
    if not pays and not fut:
        a = days[0] if days else 0
        return [U.note(f"{code} için kayıtlı temettü yok" + (f"; hisse {tr.day(a)} gününden beri izleniyor." if a else ".") + " Dağıtım kararları: " + f"`{code} KAP k=temettu`."), _capital(code), _total(c)]
    d12, n12 = K.dps(pays), round(K.dps([dict(p, gross=1) for p in pays]))
    dy = d12 / px * 100 if px else None
    n10 = bisect_right(days, ago(years=10))
    yh = K.yield_history(days[n10:], cl[n10:], pays)
    pool = [v for v in yh if v is not None and v > 0]
    peer = [y.get("dy") for k, y in sn.items() if y.get("sector") == x.get("sector") and k == inst.main_class(k)]
    pay = [v for v in peer if v]
    this = now // 10000
    st = K.streak([y["y"] for y in ys], this)
    pr = _payout(c, code, ys)
    lp = next((y for y in reversed(ys) if pr.get(y["y"], (None,))[0] is not None), None)
    nx = fut[0] if fut else None
    tiles = [("Son 12 ay, brüt TL", d12 or "Yok", ("n4" if d12 < 1 else "n2") if d12 else "str", f"{n12} ödeme" if n12 else f"son ödeme {tr.day(pays[-1]['d'])}" if pays else None, "str", "Bugünkü pay sayısına göre hisse başına. Aynı ödemenin iki yılı pencereye birlikte girerse yalnız yenisi sayılır"),
             ("Verim", dy, "pc", f"sektörde ödeyenlerin medyanı {tr.pct(stats.median(pay), 1)}" if pay else None, "str", "Son 12 ayın brüt temettüsü ÷ son fiyat"),
             ("Kendi 10 yılına göre", stats.rank_pct(dy, pool), "n0", "yüzdelik; 100 en yüksek verim", "str", "Bugünkü verimin, temettü ödenen günlerdeki verimler arasındaki yeri") if dy and len(pool) > 250 else None,
             ("Dağıtım oranı", pr[lp["y"]][0], "pc", f"{lp['y']} ödemesi ÷ {lp['y'] - 1} kârı", "str", "Yıl içinde ödenen toplam ÷ önceki yılın net kârı") if lp else None,
             ("Üst üste ödediği yıl", st, "int", f"{ys[0]['y']}-{this} arasında {len(ys)} yıl ödedi" if ys else None, "str", "Takvim yılı olarak; bu yıl henüz ödenmediyse geçen yıldan sayılır. Kayıt 2001'de başlar"),
             ("Sıradaki ödeme", nx["d"], "date", f"brüt {tr.fmt(nx['cash'], 4).removesuffix('00')} TL, verim {tr.pct(nx['cash'] / px * 100, 2)}" if px else None, "str") if nx else ("Sıradaki ödeme", "Yok", "str", "kesinleşmiş tarih yok", "str", "", f"{code} KAP k=temettu")]
    soz = temettu.hukum(_karsilik(code, lp or (ys[-1] if ys else None), pr, x.get("sector") or ""), st, temettu.kesinti({y["y"]: y["reel"] if y["reel"] is not None else y["tl"] for y in ys}, this - 1), stats.rank_pct(dy, pool) if dy and len(pool) > 250 else None, "TL")
    out: List[Any] = [x for x in (U.tiles(tiles), U.yorum(" ".join(soz), title="Bu temettü güvende mi?")) if x] if soz else [U.tiles(tiles)]
    full = list(range(max(ys[0]["y"], this - 19), this + 1)) if ys else []
    at = {y["y"]: y for y in ys}
    val = [at[y][m] if y in at else None for y in full]
    unit = {"reel": f"{tr.month(now // 100)} parasıyla TL", "tl": "ödendiği günkü TL", "usd": "dolar"}[m]
    a = U.bars(f"Yıllık temettü, hisse başına, {unit}", [str(y) for y in full], [{"name": "Brüt temettü", "v": val, "color": 1}], f="n4" if max([v or 0 for v in val] or [0]) < 1 else "n2", h=210, note=("Boş yıllarda ödeme yok. " if None in val else "") + f"{this} yılı henüz bitmedi.") if full else None
    dd, vv = U.thin(days[n10:], yh, 700)
    b = U.line("Temettü verimi, son 12 ay ÷ fiyat", [U.series("Verim", dd, vv, kind="area", color=1)], f="pc", h=210, refs=[(stats.median(pool), "Medyan")] if pool else [], range=3660, ranges=False, note="Medyan yalnız temettü ödenen dönemlerin verimidir.") if len(pool) > 20 else None
    out.append(U.row(a, b) if a and b else a or b)
    out.append(_total(c))
    rows = []
    for i, y in enumerate(ys):
        z = ys[i - 1] if i and ys[i - 1]["y"] == y["y"] - 1 else None
        ratio, total, net, why = pr.get(y["y"], (None, None, None, ""))
        rows.append({"y": str(y["y"]), "n": y["n"], "tl": y["tl"], "reel": y["reel"], "usd": y["usd"], "ch": (y["reel"] / z["reel"] - 1) * 100 if z and z["reel"] and y["reel"] else None, "tot": total, "net": net, "pr": U.cell(ratio, why)})
    if rows:
        out.append(U.table("Yıl yıl", [U.col("y", "Yıl"), U.col("n", "Ödeme", "int"), U.col("tl", "Hisse başı, TL", "n24", tip="Ödendiği günkü para, bugünkü pay sayısına göre"), U.col("reel", "Bugünkü parayla", "n4"), U.col("ch", "Reel değişim", "pct", tip="Önceki yıla göre"), U.col("usd", "Dolar", "n24"), U.col("tot", "Toplam ödeme, TL", "big", tip="Bütün pay gruplarına ödenen, ödendiği günün parasıyla"), U.col("net", "Önceki yılın kârı, TL", "big", tip="Ana ortaklık net kârı, o yılın sonundaki parayla"), U.col("pr", "Dağıtım oranı", "pc", tip="Toplam ödeme ÷ önceki yılın net kârı")],
                           rows[::-1], nosort=True, search=False, limit=15))
    prow = []
    for p in pays[::-1][:60]:
        base, back, gone = K.recovery(days, cl, p["d"])
        prow.append({"d": p["d"], "raw": p["raw"], "net": p["net"] / p["gross"] * p["raw"] if p["net"] and p["gross"] else None, "tax": (1 - p["net"] / p["gross"]) * 100 if p["net"] and p["gross"] else None, "adj": p["gross"], "base": base, "dy": p["gross"] / base * 100 if base else None,
                     "k": back if back is not None else U.cell(None, f"{gone} işlem günüdür kapanmadı" if gone else "Fiyat yok")})
    if prow:
        out.append(U.table("Ödemeler", [U.col("d", "Tarih", "date", al="l"), U.col("raw", "Brüt, TL", "n24", tip="Ödendiği günkü pay başına"), U.col("net", "Net, TL", "n24"), U.col("tax", "Stopaj", "pc"), U.col("adj", "Bugünkü paya göre", "n24", tip="Sonraki bölünmelere göre düzeltilmiş brüt tutar"), U.col("base", "Önceki kapanış", "px", tip="Bölünmeye göre düzeltilmiş"), U.col("dy", "O günkü verim", "pc", dec=2), U.col("k", "Kaç günde kapandı", "int", tip="Fiyatın temettü öncesi kapanışa yeniden ulaşması kaç işlem günü sürdü; boşsa henüz ulaşmadı")], prow, sort=["d", -1], search=False, limit=12))
    if fut:
        out.append(U.table("Açıklanan ödemeler", [U.col("d", "Tarih", "date", al="l"), U.col("g", "Brüt, TL", "n24"), U.col("n", "Net, TL", "n24"), U.col("dy", "Verim", "pc", dec=2)], [{"d": e["d"], "g": e["cash"], "n": e["cash_net"], "dy": e["cash"] / px * 100 if px else None} for e in fut], nosort=True, search=False, csv=False))
    out.append(_capital(code))
    return [b for b in out if b]


def _payout(c, code: str, ys: List[dict]) -> Dict[int, tuple]:
    """Yıl → (dağıtım oranı, toplam ödeme, önceki yılın kârı, neden boş)."""
    try:
        f = fin.load(code, 40)
    except (UserError, FetchError):
        return {}
    if not K.cpi()(cal.today() // 100):
        return {}
    if fin.pending(code):
        c.warn("Eski yılların mali tabloları arka planda indiriliyor; dağıtım oranları bitince tamamlanır.")
    tot, out = K.paid_total(code), {}
    for y in ys:
        p = (y["y"] - 1) * 100 + 12
        n = f.get("net", p, "y", "reel" if f.adjusted(p) else "tl", p) if p in f.data else None
        t = tot.get(y["y"])
        why = "" if n and n > 0 and t else "Önceki yıl zararla kapanmış; geçmiş yılların kârından ödenmiş" if n is not None and n <= 0 else "Önceki yılın tablosu kayıtta yok" if n is None else "Pay sayısı bilinmiyor"
        out[y["y"]] = (t / n * 100 if n and n > 0 and t else None, t, n, why)
    return out


def _karsilik(code: str, y: Optional[dict], pr: Dict[int, tuple], sektor: str) -> Optional[temettu.Odeme]:
    """Yılın ödemesi ve onu kazandıran bir önceki mali yılın kârı ile serbest nakdi. Aracı kurumda da nakde bakılmaz: müşteri parası nakit akışını oynatır."""
    t, n = (pr.get(y["y"]) or (None, None, None))[1:3] if y else (None, None)
    if not y or not t:
        return None
    f, p = fin.load(code, 0), (y["y"] - 1) * 100 + 12
    fc = f.get("fcf", p, "y", "reel" if f.adjusted(p) else "tl", p) if f.grp == "XI_29" and sektor != "Aracı kurum" and p in f.data else None
    return temettu.Odeme(str(y["y"] - 1), t, n, fc)


def _capital(code: str) -> Optional[dict]:
    es = [e for e in ca.events(code) if e["typ"] != "TEMETTU" and (e["paid"] or e["bonus"] or e["cap1"])]
    if not es:
        return None
    rows = [{"d": e["d"], "t": U.cell(ca.text(e), e["descr"] or ""), "k": ca.NAMES.get(e["typ"], "Sermaye işlemi"), "a": e["cap0"], "b": e["cap1"], "f": e["factor"] if e["factor"] and e["factor"] != 1 else None} for e in es[::-1]]
    return U.table("Sermaye işlemleri", [U.col("d", "Tarih", "date", al="l"), U.col("k", "Tür"), U.col("t", "İşlem", w="wide"), U.col("a", "Önceki sermaye, TL", "big"), U.col("b", "Yeni sermaye, TL", "big"), U.col("f", "Fiyat katsayısı", "n4", tip="Eski fiyatlar bu sayıyla çarpılarak düzeltilir")], rows, nosort=True, search=False, limit=10)


def _total(c) -> Optional[dict]:
    return temettu_payi(c, "Temettülerin ödendiği gün brüt tutarla aynı hisseye yatırıldığı varsayılır; komisyon ve stopaj düşülmemiştir.", bool(K.cpi()(cal.today() // 100)))


def _dvd_all(c):
    p = evren(c, "")
    if not p.tr:
        return liste.dvd(c, p)
    now, sn = cal.today(), p.sn
    stray(c)
    reg = c.cached("dvd:sicil:2", 6 * 3600, lambda: K.payers(), src="Hesap", as_of=tr.iso(now)) or {}
    fut = {}
    for e in mdb.rows("SELECT code,d,cash,cash_net FROM ca WHERE cash>0 AND d>? ORDER BY d", now):
        fut.setdefault(e["code"], e)
    rows = []
    for k, x in sn.items():
        r, e = reg.get(k) or {}, fut.get(k)
        dps = r.get("dps")
        if not dps and not e:
            continue
        rows.append({"code": k, "name": name(k), "sector": x.get("sector"), "dy": metrics.div(dps, x.get("px"), 100), "dps": dps, "pr": x["payout"] * dps / x["dps"] if x.get("payout") and x.get("dps") and dps else None, "st": r.get("streak"), "yrs": r.get("years"), "re": r.get("reel"), "nd": e["d"] if e else None, "roe": x.get("roe"), "y1": x.get("y1"), "mcap": x.get("mcap")})
    pay = [r for r in rows if r["dy"]]
    y = now // 10000
    tot = {int(a): b for a, b in (yearly(0) or {}).items()}
    long = max((r for r in pay if r["st"]), key=lambda r: (r["st"], r["mcap"] or 0), default=None)
    c.title = "Temettü"
    out: List[Any] = [U.tiles([("Son 12 ayda ödeyen", len(pay), "int", f"{len(sn)} hissenin %{tr.suf(tr.fmt(100 * len(pay) / len(sn), 0))}" if sn else None, "str"), ("Medyan verim", med(r["dy"] for r in pay), "pc", "ödeyenlerin", "str"), ("%5'in üstünde verim", sum(1 for r in pay if r["dy"] > 5), "int", "hisse", "str"),
                               ("En uzun seri", long["code"], "str", f"{'en az ' if y - long['st'] < 2001 else ''}{long['st']} yıl üst üste", "str", long["name"] + "; kayıt 2001'de başlar", f"{long['code']} DVD") if long else None, (f"{y} toplamı, TL", tot.get(y), "big", f"{y - 1} yılı bugünkü parayla {tr.big(tot[y - 1])}" if tot.get(y - 1) else None, "str", "Borsadaki şirketlerin ödediği toplam brüt temettü, bugünkü parayla"), ("Kesinleşen yaklaşan ödeme", len(fut), "int", "hisse", "str", "", "CACS")])]
    if tot:
        ks = [k for k in sorted(tot) if k > y - 15]
        out.append(U.bars(f"Borsadaki şirketlerin ödediği toplam temettü, {tr.month(now // 100)} parasıyla TL", [str(k) for k in ks], [{"name": "Toplam", "v": [tot[k] for k in ks], "color": 1}], f="big", h=190, note=f"Bugün işlem gören şirketler; {y} yılı henüz bitmedi."))
    un = [{"d": e["d"], "code": k, "name": name(k), "g": e["cash"], "n": e["cash_net"], "dy": metrics.div(e["cash"], (sn.get(k) or {}).get("px"), 100), "left": (tr.to_date(e["d"]) - cal.date()).days} for k, e in fut.items() if k in sn]
    a = U.table("Kesinleşen ödemeler", [U.col("d", "Tarih", "date", al="l"), U.col("left", "Gün", "int"), U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("g", "Brüt, TL", "n24"), U.col("n", "Net, TL", "n24"), U.col("dy", "Verim", "pc", dec=2)], un, sort=["d", 1], search=False, cmd="{code} DVD", limit=12, empty="Tarihi kesinleşmiş ödeme yok")
    ks = mdb.rows("SELECT k.idx,k.ts,k.subject,k.summary,k.codes,k.cls FROM kap k WHERE k.d>=? AND k.subject LIKE 'Kar Payı%' ORDER BY k.idx DESC LIMIT 200", ago(days=45))
    nt = []
    for r in ks:
        k = next((z for z in (r["codes"] or "").split(",") if z in sn), None)
        if k:
            nt.append({"ts": _stamp(r["ts"]), "code": U.cell(k, sym="EQ:" + k), "t": kapx.marks(r["summary"] or "") or r["subject"], "_cmd": f"KAP {r['idx']}"})
    b = U.table("Son dağıtım bildirimleri", [U.col("ts", "Zaman", "dt", al="l"), U.col("code", "Kod", "sym"), U.col("t", "Özet", w="wide")], nt, nosort=True, search=False, limit=12, empty="Son 45 günde bildirim yok", note="Yönetim kurulu teklifi genel kurulda değişebilir.")
    out.append(U.row(a, b))
    out.append(U.table("Verim sıralaması", [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("sector", "Sektör"), U.col("dy", "Verim", "pc", dec=2, tip="Son 12 ayın brüt temettüsü ÷ son fiyat"), U.col("dps", "Hisse başı, TL", "n24"), U.col("pr", "Dağıtım oranı", "pc", tip="Son 12 ay temettü ÷ son 12 ay hisse başı kâr"), U.col("st", "Üst üste yıl", "int"), U.col("yrs", "Ödediği yıl", "int", tip="2001'den beri"), U.col("re", "Reel değişim", "pct", tip="Son 12 ay ÷ önceki 12 ay, TÜFE'den arındırılmış"), U.col("nd", "Sıradaki", "date"), U.col("roe", "ROE", "pc"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")],
                       rows, sort=["dy", -1], cmd="{code} DVD", limit=60, search=True, note="Çok yüksek verim çoğu zaman bir kerelik ödemedir (varlık satışı kârı gibi) ya da fiyatın sert düştüğünü gösterir; dağıtım oranı ve üst üste yıla birlikte bak."))
    return out


def yearly(wait: float = 12.0) -> Optional[Dict[str, float]]:
    """Günde bir kez hesaplanır. wait=0: hazır değilse None; hesap arkada biter ve ekran yenilenir."""
    now = cal.today()
    return cache.keep("dvd:toplam", str(now), _yearly, src="Hesaplandı", wait=wait) if K.cpi()(now // 100) else {}


def _yearly() -> Dict[str, float]:
    """Yıl → işlem gören şirketlerin ödediği toplam brüt temettü, bugünkü parayla."""
    now = cal.today()
    cpi, out = K.cpi(), {}
    c1 = cpi(now // 100)
    codes = mdb.col("SELECT DISTINCT c.code FROM ca c JOIN inst i ON i.kind='EQ' AND i.code=c.code AND i.active=1 WHERE c.cash>0")
    for k in codes:
        cap = metrics.capital(k)
        for e in ca.events(k):
            if e["cash"] and e["d"] <= now:
                n, c0 = ca.shares_at(k, e["d"], cap), cpi(e["d"] // 100)
                if n and c0 and c1:
                    y = str(e["d"] // 10000)
                    out[y] = out.get(y, 0) + e["cash"] * n * c1 / c0
    return out


# --- ANR -----------------------------------------------------------------------------------------------------
@fn("ANR", "Hedef fiyat", "Hisse", opt=("EQ",), alias=("TARGET", "TAVSIYE"), topics=("quotes", "eod"), refresh=120, desc="İş Yatırım'ın hedef fiyatı ve tavsiyesi; potansiyel, hedefin yaşı, hedefin içerdiği çarpanlar, sektördeki öteki hedefler; bütün hedefler", ex="THYAO ANR",
    only=("Hedef fiyatlar İş Yatırım'dan gelir ve yalnız BIST hisselerini kapsar. Kendi varsayımınla değer hesabı DCF'te, benzerleriyle karşılaştırma RV'de.", "DCF RV DES"))
def anr(c):
    """Hedefler tek kurumundur (İş Yatırım), piyasa ortalaması değildir; 12 aylık bakışla verilir. Potansiyel nominaldir: aynı sürede paranın risksiz getirisiyle birlikte okunmalıdır."""
    return stray(c, _anr_one(c)) if c.r else _anr_all(c)


def _targets() -> List[dict]:
    """Her hissenin son hedefi, bugünkü fiyatla. Hedeften sonra bölünme olduysa potansiyel boş bırakılır; kaynağın hedefi düzeltip düzeltmediği bilinmez."""
    now, out = cal.today(), []
    q = quotes.market()
    for r in mdb.rows("SELECT t.* FROM target t JOIN (SELECT code,MAX(d) d FROM target GROUP BY code) m ON m.code=t.code AND m.d=t.d WHERE t.px>0"):
        i = inst.get("EQ:" + r["code"])
        if not i or not i["active"]:
            continue
        px = (q.get(r["code"]) or {}).get("px")
        out.append({"code": r["code"], "name": i["name"], "sector": i["sector"], "px": px, "t": r["px"], "d": r["d"], "rec": r["rec"], "up": (r["px"] / px - 1) * 100 if px and not ca.split(r["code"], r["d"]) else None, "age": (tr.to_date(now) - tr.to_date(r["d"])).days})
    return out


REC = {"AL": "up", "SAT": "down", "TUT": "warn"}
OLD = 180


def _since(code: str, d: int) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """(hedefin verildiği gün kapanış, o günden beri getiri, XU100'e göre)"""
    a, px, bx = kapx.prices(code, tr.ymd(tr.to_date(d) - dt.timedelta(days=15)))
    i = bisect_right(a, d) - 1
    if i < 0 or not px[i]:
        return None, None, None
    r = (px[-1] / px[i] - 1) * 100
    b = (bx[-1] / bx[i] - 1) * 100 if bx[i] and bx[-1] else None
    h = bars.hist("EQ:" + code, a[i], a[i], adj="split", fresh=False)
    return h["c"][0] if h["c"] else None, r, ((1 + r / 100) / (1 + b / 100) - 1) * 100 if b is not None else None


def _anr_one(c):
    code = c.code
    every = _targets()
    me = next((x for x in every if x["code"] == code), None)
    card = {}
    try:
        old = cache.read("card:" + code)
        card = c.cached("card:" + code, 3 * 86400 if old and old[0].get("v") == isy.CARD_V else 0, lambda: isy.card(code), src="İş Yatırım") or {}
    except FetchError as e:
        c.warn(f"Tahmin kartı alınamadı: {e.message()}")
    q = c.quote()
    px, rec = q["px"], card.get("rec") or {}
    t, d, tag = market.target(code, card)
    peers = sorted([x for x in every if x["sector"] == c.r["sector"] and x["code"] != code and x["up"] is not None], key=lambda x: -x["up"])
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("rec", "Tavsiye"), U.col("t", "Hedef", "px"), U.col("px", "Fiyat", "px"), U.col("up", "Potansiyel", "pct"), U.col("d", "Tarih", "date"), U.col("age", "Yaşı, gün", "int")]
    row = lambda x: dict(x, rec=U.cell(x["rec"], c=REC.get(x["rec"] or "", "")), age=U.cell(x["age"], "Altı aydan eski" if x["age"] > OLD else "", "warn" if x["age"] > OLD else ""))
    c.title = "Hedef fiyat"
    if not t or not px:
        out: List[Any] = [U.note(f"İş Yatırım {code} için hedef fiyat yayımlamıyor. Kurum yaklaşık {len(every)} şirketi izliyor.", "warn")]
        if peers and c.r["sector"]:
            out.append(U.table(f"{c.r['sector']} sektöründeki hedefler", cols, [row(x) for x in peers], nosort=True, search=False, cmd="{code} ANR", limit=15))
        return out + [U.note(f"Bütün hedefler: `ANR`. Çarpanlarla göreli değerleme: `{code} RV`. Kendi değerlemen: `{code} DCF`.")]
    cut = ca.split(code, d) if d else 0
    up = (t / px - 1) * 100 if not cut else None
    r0, rn = rf()
    age = (cal.date() - tr.to_date(d)).days if d else None
    p0, ret, ex = _since(code, d) if d else (None, None, None)
    rm = [x["up"] for x in every if x["sector"] == c.r["sector"] and x["up"] is not None]
    out = [U.tiles([("Hedef fiyat", t, "px", tr.day(d) if d else None, "str", "12 aylık hedef, İş Yatırım"), ("Potansiyel", up, "pct", f"sektörün medyanı {tr.pct(stats.median(rm), 0, True)}" if len(rm) > 1 else None, "str", "Hedef ÷ son fiyat − 1"),
                    ("Risksiz getiriye göre", ((1 + up / 100) / (1 + r0 / 100) - 1) * 100 if r0 and up is not None else None, "pct", f"risksiz yıllık {tr.pct(r0, 1)}", "str", f"Potansiyel ÷ risksiz faizin bir yıllık bileşik getirisi ({rn})"), ("Tavsiye", tag, "str", f"{age} günlük" if age is not None else None, "str", "Altı aydan eski hedef güncelliğini yitirmiş olabilir" if age and age > OLD else "Hedefin yaşı"),
                    ("Hedeften beri", ret, "pct", f"XU100'e göre {tr.pct(ex, 1, True)}" if ex is not None else None, "str", "Hedefin verildiği günden bugüne temettü dahil getiri") if ret is not None and age else None, ("Tahminler", "EE", "str", "satış, FAVÖK, kâr ve revizyonlar", "str", "", f"{code} EE")])]
    if age and age > OLD:
        c.warn(f"Hedef {tr.day(d)} tarihli; altı aydan eski.")
    after = [e for e in ca.events(code) if d and d < e["d"] <= cal.today() and (e["cash"] or e["bonus"] or e["paid"])]
    if after:
        c.warn("Hedeften sonra " + ", ".join(f"{tr.day(e['d'], False)} {ca.text(e)}" for e in after) + " gerçekleşti. " + (f"Kaynağın hedefi {tr.day(cut)} bölünmesine göre düzeltip düzeltmediği bilinmediği için potansiyel hesaplanmadı." if cut else "Kaynak hedefi temettü için düzeltmez; potansiyel ödenen temettü kadar düşük görünür."))
    # fiyat ve hedefin seyri
    h = bars.hist(c.sym, ago(years=2), adj="split", fresh=False)
    pts = {r["d"]: r["px"] for r in mdb.rows("SELECT d,px FROM target WHERE code=? AND px>0 ORDER BY d", code)}
    for k, n in (("m3", 91), ("m1", 30)):
        v = (rec.get(k) or {}).get("px")
        if v and not ca.split(code, ago(days=n)):
            pts.setdefault(ago(days=n), v)
    if d:
        pts[d] = t
    td = sorted(x for x in pts if not ca.split(code, x))                   # bölünmeden önceki hedef bugünkü fiyatla aynı grafiğe konmaz
    if h["d"]:
        dd, cc = U.thin(h["d"], h["c"], 900)
        ss, step = [U.series(code, dd, cc, kind="area", color=1)], bool(td) and (len(td) > 1 or td[-1] < cal.today())
        if step:
            ss.append(U.series("Hedef", td + ([cal.today()] if td[-1] < cal.today() else []), [pts[x] for x in td] + ([pts[td[-1]]] if td[-1] < cal.today() else []), kind="step", color=2))
        out.append(U.line("Fiyat ve hedef", ss, f="px", h=240, refs=[] if step else [(t, "Hedef")], range=366, note="Hedefin geçmişi: kaynağın verdiği bir ve üç ay önceki hedefler ile bu bilgisayarda biriken kayıtlar."))
    imp = _implied(c, code, t, px) if not cut else None
    est = _estimates(code, card) or U.note("Bu şirket için yıllık tahmin tablosu yok." if not card.get("est") or card.get("v") == isy.CARD_V else "Tahmin tablosu eski biçimde saklanmış, yenisi getiriliyor.")
    out.append(U.row(imp, est) if imp else est)
    if peers:
        mine = [dict(row(me), _s="hl")] if me else []
        out.append(U.table(f"{c.r['sector']}: öteki hedefler", cols, sorted(mine + [row(x) for x in peers], key=lambda x: -(x["up"] or 0)), nosort=True, search=False, cmd="{code} ANR", limit=15))
    return out


def _implied(c, code: str, t: float, px: float) -> Optional[dict]:
    """Hedef tutarsa çarpanlar ne olur; kendi geçmişi ve sektörle birlikte."""
    try:
        m = metrics.current(code, fetch=False, prices=quotes.market())
    except (UserError, FetchError):
        return None
    f, r = m["f"], m["r"]
    if not r.get("mcap"):
        return None
    z = metrics.ratios(f, f.last, r["mcap"] * t / px, m["n"])
    sn = market.snap(True)[1]
    rows = []
    for k in ("fk", "fd_favok", "pddd", "fs"):
        if r.get(k) is None or not metrics.applies(k, f.grp):
            continue
        _, v = metrics.multiple_history(code, k, ago(years=3), 5) if k in ("fk", "pddd", "fd_favok", "fs") else ([], [])
        rows.append({"n": metrics.CAT[k][0], "a": r[k], "b": z.get(k), "h": stats.median(v) if len(v) > 60 else None, "s": market.peer_med(sn, code, k)})
    if not rows:
        return None
    return U.table("Hedefin içerdiği çarpanlar", [U.col("n", "Çarpan"), U.col("a", "Bugün", "x"), U.col("b", "Hedefte", "x"), U.col("h", "Kendi 3 yıl medyanı", "x"), U.col("s", "Sektör medyanı", "x")], rows, nosort=True, search=False, csv=False,
                   note="Son 12 ayın açıklanan kârına göre; kâr yıl içinde büyürse hedefteki çarpan daha düşük çıkar. Hedef kendi geçmiş çarpanının çok üstündeyse kâr artışına dayanıyor demektir.")


def _estimates(code: str, card: dict) -> Optional[dict]:
    if card.get("v") != isy.CARD_V:       # eski biçimdeki kayıtta özkaynak FAVÖK sütununa yazılmıştı
        return None
    try:
        f = fin.load(code, 8, False)
    except (UserError, FetchError):
        f = None
    T = yillar(card, f)
    if not T:
        return None
    es, val = T["es"], T["val"]
    bank = not any(e.get("ebitda") for e in es)
    money = [(k, n) for k, n, _ in T["items"] if k != "deposits" and (bank or k != "equity")]
    rate = [("pe", "F/K", "x"), ("pb", "PD/DD", "x") if bank else ("ev_ebitda", "FD/FAVÖK", "x"), ("yield", "Temettü verimi", "pc")]
    cols = [U.col("y", "Yıl")] + [U.col(k, n + ", TL", "big") for k, n in money] + [U.col(k, n, u) for k, n, u in rate if any(e.get(k) is not None for e in es)]
    rows = [dict({"y": f"{e['year']}{'' if e.get('actual') else ' T'}"}, **{k: val[k, e["year"]] for k, _ in money}, **{k: e[k] for k, _, u in rate if e.get(k) is not None and (u != "x" or e[k] > 0)}) for e in es]
    return U.table("Kurumun tahminleri", cols, rows, nosort=True, search=False, csv=False,
                   note="T: tahmin. " + (f"{es[0]['year']} rakamları {tr.month(T['to'])} parasına getirildi." if T["mode"] == "reel" else "Tutarlar nominaldir, enflasyonu içerir.") + f" Değişimler, yılın gidişi ve revizyonlar: `{code} EE`.")


def _anr_all(c):
    stray(c)
    every = [x for x in _targets() if x["up"] is not None]
    if not every:
        return U.note("Hedef fiyat listesi henüz indirilmedi; günlük veri işi çalışınca gelir.", "warn")
    sn, fl = market.snap(True)[1], market.float_caps([x["code"] for x in every])
    r0, rn = rf()
    old = {}
    for k in mdb.col("SELECT k FROM kv WHERE k>='card:' AND k<'card;'"):
        x = cache.read(k)
        if x:
            old[k[5:]] = ((x[0] or {}).get("rec") or {}).get("m3", {}) or {}
    c.src("İş Yatırım", max(x["d"] for x in every), "", "hedef fiyat ve tavsiye")
    rows = []
    for x in every:
        s = sn.get(x["code"]) or {}
        o = (old.get(x["code"]) or {}).get("px")
        rows.append({"code": x["code"], "name": x["name"], "sector": x["sector"], "rec": U.cell(x["rec"], c=REC.get(x["rec"] or "", "")), "t": x["t"], "px": x["px"], "up": x["up"], "rf": ((1 + x["up"] / 100) / (1 + r0 / 100) - 1) * 100 if r0 else None, "ch": (x["t"] / o - 1) * 100 if o and not ca.split(x["code"], ago(days=91)) else None, 
                     "age": U.cell(x["age"], tr.day(x["d"]) + (": altı aydan eski, güncelliğini yitirmiş olabilir" if x["age"] > OLD else ""), "warn" if x["age"] > OLD else ""), "fk": s.get("fk"), "score": s.get("score"), "m3": s.get("m3"), "y1": s.get("y1"), "mcap": s.get("mcap")})
    w = [(fl.get(x["code"]) or 0, x["up"]) for x in every]
    tot = sum(a for a, _ in w)
    by: Dict[str, List[float]] = {}
    for x in every:
        by.setdefault(x["sector"] or "Diğer", []).append(x["up"])
    ss = sorted(((s, stats.median(v), len(v)) for s, v in by.items()), key=lambda q: -q[1])
    n = len(every)
    rc = lambda k: sum(1 for x in every if x["rec"] == k)
    pts = [{"x": r["m3"], "y": r["up"], "l": r["code"], "sym": r["code"], "n": r["name"]} for r in rows if r["m3"] is not None]
    c.title = "Hedef fiyat"
    return [U.tiles([("Hedefi olan hisse", n, "int", f"{rc('AL')} al, {rc('TUT')} tut, {rc('SAT')} sat", "str"), ("Medyan potansiyel", stats.median([x["up"] for x in every]), "pct", "bir yıllık bakış, nominal", "str"), ("Ağırlıklı potansiyel", sum(a * b for a, b in w) / tot if tot else None, "pct", "dolaşımdaki değere göre", "str"),
                     ("Risksiz getiri, yıllık", r0, "pc", f"{sum(1 for x in every if x['up'] > r0)} hissenin hedefi bunun üstünde", "str", rn), ("Hedefinin üstünde", sum(1 for x in every if x["up"] < 0), "int", "hisse", "str"), ("Altı aydan eski hedef", sum(1 for x in every if x["age"] > OLD), "int", "hisse", "str")]),
            U.row(U.bars("Sektöre göre medyan potansiyel", [f"{s} ({k})" for s, _, k in ss], [{"name": "Potansiyel", "v": [v for _, v, _ in ss], "color": 1}], f="pct", horiz=True, h=max(160, 21 * len(ss) + 30), refs=[(r0, "Risksiz")] if r0 else [], cmds=[f"SEKT {s}" for s, _, _ in ss]),
                  U.scatter("Son 3 ay getirisi ve kalan potansiyel", pts, ("Son 3 ay", "pct", 0), ("Potansiyel", "pct", r0 or None), h=max(300, 21 * len(ss) + 30), labels=True, fn="ANR", note="Yatay çizgi risksiz yıllık getiri. Sol üst: düşmüş ama hedefi yüksek kalmış; hedefin güncel olup olmadığına bak.")),
            U.table("Bütün hedefler", [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("sector", "Sektör"), U.col("rec", "Tavsiye"), U.col("t", "Hedef", "px"), U.col("px", "Fiyat", "px"), U.col("up", "Potansiyel", "pct"), U.col("rf", "Risksize göre", "pct", tip="Potansiyel ÷ bir yıllık risksiz getiri"), U.col("ch", "Hedef, 3 ay", "pct", tip="Hedefin üç ay önceki hedefe göre değişimi"), U.col("age", "Yaşı, gün", "int", tip="Hedefin verildiği günden beri; üzerine gelince tarih"), U.col("fk", "F/K", "x"), U.col("score", "Puan", "n0", tip="Karnedeki toplam puan"), U.col("m3", "3 ay", "pct"), U.col("y1", "1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")],
                    rows, sort=["up", -1], cmd="{code} ANR", limit=80, search=True, note="Tek kurumun hedefleridir. İş Yatırım çoğunlukla olumlu baktığı şirketleri izler; AL tavsiyelerinin çokluğu piyasanın genelini anlatmaz.")]

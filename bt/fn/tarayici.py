"""Hisse tarayıcı: EQS"""
from __future__ import annotations

import json
import re
import time

from .. import dil
from ..core import settings, tr
from ..core.db import udb
from ..core.errors import UserError
from ..model import evren, market, metrics, screen, uyelik, yurtdisi
from . import _olcut as O
from . import action, fn
from . import ui as U
from ._ortak import med
from ._pazar import endeksler, fields, pazar, usd, uye, yuvarla

# Tabloya bakan taramalarda günlük işlem 20 mn TL'den çok olsun: ucuz görünen hisselerin yarısı neredeyse hiç alınıp satılmıyor
READY = [
    ("Düşük F/K, yüksek ROE", "fk>0 & fk<8 & pddd<1,5 & roe>20 & y1>-50 & val20>20mn", "Düşük çarpan, yüksek özkaynak kârlılığı; bir yılda yarısından çoğunu kaybetmiş olanlar dışarıda"),
    ("F/K sektörünün altında", "fk>0 & fk<0,7*sek(fk) & fd_favok<0,7*sek(fd_favok) & y1>-50 & val20>20mn", "F/K ve FD/FAVÖK sektör medyanının en az %30 altında"),
    ("Temettü", "dy>4 & payout<80 & nde<3 & val20>20mn", "Ödenebilir düzeyde yüksek temettü"),
    ("Nakit üreten", "fcfy>8 & cfon>0,8 & val20>20mn", "Serbest nakit verimi yüksek, kârı nakde dönen"),
    ("Reel büyüyen", "g_rev>10 & g_ebitda>10 & ebitdam>10 & val20>20mn", "Enflasyondan arındırılmış satış ve FAVÖK büyümesi"),
    ("Borçsuz", "nd<0 & cr>1,5 & roe>10 & val20>20mn", "Net nakit pozisyonunda ve kârlı"),
    ("Piotroski 7 ve üstü", "f>=7 & z>5,85 & val20>20mn", "Piotroski 7 ve üstü, Altman güvenli bölge"),
    ("Kalite", "s_kalite>75 & s_saglam>60 & val20>20mn", "Kalite ve sağlamlık puanı yüksek"),
    ("Momentum", "rs3>10 & sma200>0 & hi52>-10 & val20>20mn", "Endeksten güçlü, uzun ortalamanın üstünde, zirveye yakın"),
    ("Aşırı satılmış", "rsi<30 & val20>50mn", "RSI 30 altı, işlem hacmi yeterli"),
    ("Yabancı girişi", "yab_m>1 & val20>50mn", "Yabancı payı bir ayda 1 puandan çok artan"),
    ("Hacim patlaması", "rvol>3 & pct>3 & val>20mn", "Hacmi 20 günlük ortalamanın 3 katı, fiyatı yükselen"),
    ("Hedefe uzak", "tp_up>40 & score>60", "Kurumun hedef fiyatı bugünkünün en az %40 üstünde, toplam puanı yüksek"),
    ("Defter altı banka", "sektor=Bankacılık & pddd<1", "Özkaynağının altında fiyatlanan bankalar"),
]
# Yurt dışı: {A} orta (2 mr $), {B} büyük (10 mr $) şirket eşiği, borsanın parasıyla yazılır
ABROAD = [
    ("Düşük F/K, yüksek ROE", "fk>0 & fk<12 & roe>15 & mcap>{A}", "Düşük çarpan, yüksek özkaynak kârlılığı"),
    ("F/K sektörünün altında", "fk>0 & fk<0,6*sek(fk) & roe>10 & mcap>{A}", "F/K sektör medyanının en az %40 altında, kârlı"),
    ("Temettü", "dy>4 & fk>0 & fk<25 & mcap>{A}", "Yüksek temettü verimi, kârlı"),
    ("Yüksek ROE ve marj", "roe>15 & nm>10 & de<100 & mcap>{B}", "Yüksek kârlılık ve marj, ölçülü borç"),
    ("Hızlı büyüyen", "g_rev>10 & g_net>10 & mcap>{A}", "Satışı ve kârı son mali yılda en az %10 büyüyen"),
    ("Borcu az", "de<10 & roe>12 & mcap>{A}", "Finansal borcu özkaynağının onda birinden az"),
    ("Momentum", "rs3>10 & sma200>0 & hi52>-5 & mcap>{A}", "Endeksten güçlü, uzun ortalamanın üstünde, zirveye yakın"),
    ("Aşırı satılmış", "rsi<35 & mcap>{A}", "RSI 35'in altında"),
    ("Dipten dönen", "lo52<10 & m1>5 & mcap>{A}", "52 hafta dibine yakın, son ayda yükselen"),
    ("Hacim patlaması", "rvol>3 & pct>3 & mcap>{A}", "Hacmi ortalamasının 3 katı, fiyatı yükselen"),
    ("Sakin ve temettülü", "vol250<25 & dy>3 & mcap>{A}", "Yıllık oynaklığı %25'in altında, temettü ödeyen"),
    ("Yarı iletken", "kol=\"Yarı iletken\" & mcap>{A}", "Çip üreticileri ve ekipmancıları"),
]
ESIK = 0.15                                                  # medyan F/K'nin piyasanınkinden %15'ten çok ayrılması "belirgin" sayılır
CORE = ["sector", "px", "pct", "mcap", "fk", "pddd", "fd_favok", "roe", "dy", "y1", "score"]


@fn("EQS", "Hisse tarayıcı", "Piyasa", alias=("TARA", "SCREEN"), topics=("quotes", "snap", "user"), refresh=120, desc="100'den çok ölçütle hisse süzme: Borsa İstanbul, ABD, seçtiğin ülke ya da bütün dünya; sektör medyanına göre karşılaştırma, kayıtlı taramalar", ex="EQS")
def eqs(c):
    """Süzgeç dili: fk<10 & roe>20 & sektor=Bankacılık. Bağlaçlar: & (ve), | (veya), ! (değil), parantez. Büyük sayılar: 10mr, 500mn.
    sek(x) aynı sektörün medyanıdır: fk < 0,7*sek(fk). sira(x) evren içindeki yüzdelik sıradır: sira(roe)>80. Aralık: 5 < fk < 10.
    1.000 bindir; 1,5 ve 1.5 bir buçuktur. Hesaplanamayan değer hiçbir ölçütü geçmez, ! ile çevrilince de. Alanların tanımı FLDS ekranındadır."""
    q = O.coz(c)
    z = re.search(r"\bendeks\s*=\s*([^\s&|()]+)", q or "", re.I) if not c.p.get("m") else None
    ix = uyelik.named(z.group(1)) if z else None
    if ix and uyelik.members(ix.id):                             # endeks=SP500 yazan borsayı da seçmiş olur
        c.p["m"] = ix.ms[0]
    p = pazar(c, world=True, ix=True)
    es = endeksler(p.b)
    u = c.opt("u", "Evren", [("", "Bütün şirketler")] + es, "") if es else ""
    p = uye(c, p, u) if u else p
    ready = READY
    if not p.tr:
        k = usd(p.b.ccy) or 1
        A, B = yuvarla(2e9 / k), yuvarla(10e9 / k)
        ready = [(a, t.replace("{A}", A).replace("{B}", B), x) for a, t, x in ABROAD]
    if q is None:
        q = " ".join(c.args) or ready[0][1]
    W = evren.bist() if p.tr else evren.yabanci(p.b.id, p.sn)
    keys = None if p.tr else fields(p)
    extra = [k for k in (c.p.get("cols") or "").split(",") if k in market.TECH or k in metrics.CAT]
    err, codes, used, ps = "", list(W.rows), [], []
    try:
        codes, used = W.run(q)
        left = set(W.rows)
        for t in screen.parts(q):
            hit = set(W.run(t)[0])
            left &= hit
            a, b = O.cumle(t, p.ccy, not p.tr)
            ps.append({"q": dil.olcut(t), "ad": a, "s": b, "n": len(hit), "left": len(left)})
    except UserError as e:
        err = str(e) + (f" {e.hint}" if e.hint else "")
    core = [k for k in CORE[3:] if p.tr or k != "score"]          # toplam puan yalnız Borsa İstanbul hisselerinde var; dünyada listenin başını onlara bırakmasın
    cols = CORE[:3] + [k for k in dict.fromkeys([k for k in used if k not in screen.TEXT] + extra + core) if k not in CORE[:3] and (keys is None or k in keys)]
    names = W.names
    rows, son, az = [], O.donem(W.rows) if p.tr else None, 5e6 if p.tr else 1e5 / (usd(p.b.ccy) or 1)          # az: günde 5 mn TL, yurt dışında 100 bin $
    neden = O.sebep(q) if not err else []
    for k in codes if not err else ():
        w = O.dikkat(W.rows[k], not p.tr, son, az)
        rows.append(dict({"code": U.link(p.code(k), p.sym(k)), "sym": p.sym(k), "name": names.get(k), "sector": W.rows[k].get("sector"), "ctry": W.rows[k].get("ctry"), "_d": p.dec(k), "w": U.cell(w[0][0] + (f" +{len(w) - 1}" if len(w) > 1 else ""), "\n".join(x for _, x in w), "warn") if w else None,
                          "why": O.neden(W, k, neden, not p.tr)}, **{f: W.rows[k].get(f) for f in cols if f != "sector"}))
    al = W.rows.values()
    pick = [W.rows[k] for k in codes]
    mkt = not p.tr and not u                                     # borsanın çarpanı MKT ve BORS'takiyle aynı kuraldan; endeksin üyelerinde hepsi sayılır
    m = lambda f: (med(x.get(f) for x in pick), market.typical(W.rows, f) if p.tr else yurtdisi.typical(al, f) if mkt and f in ("fk", "roe") else med(x.get(f) for x in al))
    out = [U.custom("eqs", {"q": q if err else dil.olcut(q), "err": err, "n": len(rows), "all": len(W.rows), "parts": ps, "fields": screen.fields(("sektor", "kol", "endeks", "kod", "ad")) if p.tr else screen.fields(("sektor", "kol") + (("ulke",) if p.world else ()) + (("endeks",) if es else ()) + ("kod", "ad"), keys),
                            "cols": extra, "m": p.b.id, "u": u, "ev": u or ("" if p.tr else tr.upper(p.b.country)), "ready": [{"n": a, "q": dil.olcut(b), "d": x} for a, b, x in ready],
                            "ccy": p.ccy, "saved": [{"id": r["id"], "n": dil.Ham(r["name"]), **z, "q": dil.olcut(str(z.get("q") or ""))} for r in udb.rows("SELECT * FROM screens ORDER BY name") for z in [json.loads(r["spec"])]]})]
    if err:
        return out
    out[:0] = _sonuc(rows, len(W.rows), pick, m)
    comp = [("Hisse sayısı", len(rows), "int", f"{tr.fmt(len(W.rows), 0)} hissenin içinden", "str")]
    for f, n in (("m1", "1 ay"), ("y1", "1 yıl"), ("fk", "F/K"), ("roe", "ROE")):
        (a, b), k = m(f), market.fmt_of(f)
        comp.append((f"Medyan {n}", a, k, f"{uyelik.get(u).name if u else 'piyasa'} {tr.fmt(b, 1) + 'x' if k == 'x' else tr.pct(b, 1, k == 'pct')}" if b is not None else None, "str"))
    out.append(U.tiles(comp, note="Piyasanın F/K ve ROE medyanında, `MKT` ekranındaki gibi, değeri 50 milyon doların altındaki şirketler sayılmaz." if mkt and not p.world else ""))
    tc = [U.col("code", "Kod", "sym"), p.ad()] + ([U.col("ctry", "Ülke")] if p.world else []) + ([U.col("why", "Neden burada", tip="Kullandığın ölçütlerden, hissenin bu evrende en uçta durduğu. Üstüne gelince hepsi yazar")] if settings.get("yorum") and any(r["why"] for r in rows) else [])
    for f in cols:
        if f == "sector":
            tc.append(U.col("sector", "Sektör", nm=True))
            continue
        if f == "px" and not p.tr:
            tc.append(p.fiyat())
            continue
        n, g, b_, t = market.field(f, not p.tr)
        tc.append(U.col(f, "Gün" if f == "pct" else n + (f", {p.ccy}" if b_ == "big" and not p.tr else ""), market.fmt_of(f), tip=t))
    tc += ([U.col("w", "Dikkat", tip="Hissenin listede aldatıcı görünebileceği bir yan: çakılmış fiyat, tek seferlik kâr, eski tablo, az işlem. Üstüne gelince ayrıntısı yazar")] if any(r["w"] for r in rows) else [])                              # sayılar önce, uyarı sonda
    first = next((k for k in used if k not in screen.TEXT and k not in ("px",)), "score")
    out.append(U.table("Sonuç", tc, rows, sort=["score" if "score" in cols else "mcap" if not p.tr else first, -1], cmd="{sym} DES", limit=100, search=True, empty="Bu ölçütlere uyan hisse yok",
                       sec={"mod": "eqs", "q": dil.olcut(q), "ev": u or ("" if p.tr else tr.upper(p.b.country)), "m": p.b.id, "u": u, "bist": p.tr, "ad": next((a for a, b, _ in ready if b == q), ""), "watch": [{"id": r["id"], "n": dil.Ham(r["name"])} for r in udb.rows("SELECT id,name FROM watch ORDER BY ord,id")]},
                       note="" if p.tr else "Getiriler temettüsüz fiyat getirisidir. Büyüme, marj ve borç alanları mali tablosu inmiş şirketlerde doludur; tablolar büyük şirketlerden başlayarak arka planda iner."))
    return out


def _sonuc(rows: list, n: int, pick: list, m) -> list:
    """Sonucun tek cümlesi: kaç hisse kaldı, piyasaya göre ucuz mu, kaçında dikkat edilecek bir yan var."""
    if not rows:
        return []
    a, b = m("fk")
    w = sum(1 for r in rows if r["w"])
    say = f"{tr.fmt(n, 0)} hisseden {tr.fmt(len(rows), 0)} tanesi bu ölçütlere uyuyor."
    if len(rows) >= 5 and a and b and sum(1 for x in pick if x.get("fk")) >= 5:
        k, x, y = a / b - 1, tr.fmt(a, 1), tr.fmt(b, 1)
        say += f" Ortadaki hissenin F/K'si {x}, piyasada {y}: liste piyasadan belirgin ucuz." if k < -ESIK else f" Ortadaki hissenin F/K'si {x}, piyasada {y}: liste piyasadan belirgin pahalı." if k > ESIK else f" Ortadaki hissenin F/K'si {x}, piyasada {y}: liste piyasayla aynı fiyatta."
    if w:
        say += f" {w} tanesinde dikkat edilecek bir yan var." if w < len(rows) else " Hepsinde dikkat edilecek bir yan var."
    y = U.yorum(say, "warn" if w * 2 > len(rows) else "info")
    return [y] if y else []


@action("screen_save")
def save(b):
    n, q, e = str(b.get("name") or "").strip()[:60], dil.oku(str(b.get("q") or "").strip()), {k: str(b.get(k) or "")[:20] for k in ("m", "u")}
    if not n:
        raise UserError("Taramaya bir ad ver")
    screen.parse(q)
    udb.ex("INSERT INTO screens(name,spec,created) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET spec=excluded.spec", n, json.dumps(dict({"q": q, "cols": str(b.get("cols") or "")}, **e), ensure_ascii=False), time.time())
    return {"msg": f"“{n}” kaydedildi"}


@action("screen_del")
def delete(b):
    udb.ex("DELETE FROM screens WHERE id=?", int(b.get("id") or 0))
    return {"msg": "Tarama silindi"}

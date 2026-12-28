"""N: haber akışı. Aynı olayı yazan kaynaklar birleştirilir, gürültü ayıklanır (kaçının neden elendiği görünür), günün konuları sayılır. Sembolle gelince o
şirketin haberleri fiyatıyla birlikte: hangi gün ne yazıldı, fiyat o gün ne yaptı. Ülke adıyla (N ALMANYA) yalnız o ülkeninkiler."""
from __future__ import annotations

import datetime as dt
import re
import time
from bisect import bisect_right
from typing import Any, Dict, List, Optional, Pattern, Sequence, Tuple

from .. import dil
from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..model import bars, borsa, dunya as D, edgar, ev, gun, haber as M, haberad, inst, kiyas, quotes, yurtdisi
from ..sources import news
from . import fn
from . import ui as U
from ._ortak import ago, kap_items, kap_of

GRUP = {"ajans": ("Ajans ve TV", ("aa", "trt", "ntv", "ht", "bbc", "bbct")), "gazete": ("Gazete", ("dunya", "ekonomim", "milliyet", "nyt", "nyte", "nytt", "guardian", "gus", "gec", "gte")), "piyasa": ("Piyasa ve finans", ("bht", "inv", "ft")), "mb": ("Resmî kurumlar", news.KURUM)}
KULUP = {"FENER", "GSRAY", "BJKAS", "TSPOR"}
SERT = M.SERT
ZGUN = "Olağan oynama, önceki 60 işlem gününde günlük değişimin standart sapmasıdır. Sert gün, fiyatın bunun en az 2 katı oynadığı gündür."


def _blok(title: str, xs: Sequence[dict], limit: int = 60, days: bool = True, note: str = "", empty: str = "", ek: Optional[str] = None, sub: str = "", cmd: str = "", gizli: Sequence[dict] = (), s: Optional[M.Seyir] = None, bol: bool = False) -> dict:
    """Olay listesi. s: verilirse haberler işlem gününe göre bölünür ve her günün başına fiyatın o gün ne yaptığı yazılır. gizli: elenen yazılar, düğmeyle açılır."""
    code, ham = (lambda k: k.partition(":")[2]), dil.Ham
    out, gunler = [], {}
    for x in xs:
        o: Dict[str, Any] = {"ts": round(x["ts"]), "t": ham(x["t"]), "u": x["u"], "s": [[ham(a), u] for a, u in x["s"][:12]], "y": [[ham(code(k)), k + " N"] for k in x["y"] if k != ek][:4]}
        if x["son"] - x["ts"] > 1800:
            o["son"] = round(x["son"])
        if x["st"]:
            o["st"] = 1
        if s:
            i = s.gun(x["ts"], x["st"], x["t"])
            o["g"] = s.d[i] if i else 0
            if i and s.d[i] not in gunler:
                gunler[s.d[i]] = {"p": s.p(i), "z": abs(s.z(i) or 0) or None, "bu": s.bu(i) if i < len(s.d) - 1 else None}
        out.append(o)
    if s:                                                   # önce daha işlem görmemiş gün, sonra yeniden eskiye
        out.sort(key=lambda o: (o["g"] or 99999999, o["ts"]), reverse=True)
    d = {"kind": "haber", "title": title, "sub": sub, "limit": limit, "days": days, "note": note, "empty": empty, "cmd": cmd, "items": out}
    if s:
        d.update(gun=gunler, f="bp" if s.faiz else "pct")
    if bol:
        d["bol"] = True
    if gizli:
        d["gizli"] = [{"ts": round(x["ts"]), "t": ham(x["title"]), "u": x["url"], "s": [[ham(M.yayin(x["name"])), x["url"]]], "r": M.TUR.get(x.get("r") or "", x.get("r"))} for x in sorted(gizli, key=lambda x: -x["ts"])[:300]]
        d["gizlin"] = len(gizli)
    return U.custom("dunya", d)


@fn("N", "Haberler", "Dünya", opt=("EQ", "IDX", "ETF", "FON", "FX", "CMD", "W", "US", "INT", "CRY", "RT"), alias=("HABER", "HABERLER", "NEWS", "TOPN"), topics=("kap",), refresh=300, desc="Günün haberleri, gürültüsüz: aynı olay tek satırda, en çok konuşulan konular sayısıyla; sembolle o şirketin haberleri ve fiyatın o gün ne yaptığı, ülke adıyla o ülkenin haberleri (N ALMANYA)", ex="AAPL N")
def n(c):
    """Yalnız başlık ve bağlantı gösterilir; haber kaynağın kendi sayfasında açılır. Aynı olayın haberleri başlıklarının benzerliğiyle birleştirilir, bu yüzden ara sıra yanlış birleşme ya da ayrılma olur."""
    if c.r:
        return _sembol(c)
    w = " ".join(c.args)
    b = borsa.named(w) if len(w) > 2 else None
    return _ulke(c, b) if b and b.id != "TR" else _akis(c)


def _dil() -> str:
    """İlk açılan akışın dili: arayüz Türkçeyse Türkçe, değilse İngilizce"""
    return "tr" if dil.secili() == "tr" else "en"


def _eksik(sirket: bool = False) -> Optional[dict]:
    """Ayarlardan kapatılmış haber kaynakları ve onlar yokken ekranda neyin eksik olduğu; hepsi açıksa None."""
    ad = news.kapali()
    if not ad:
        return None
    ks = ", ".join(dil.t(x) for x in ad)
    if sirket and "Google Haberler" in ad:
        s = f"Kapalı kaynak: {ks}. Şirketin haberi yalnız açık akışların başlıklarında aranıyor, bu yüzden liste kısa kalabilir."
    else:
        s = f"Kapalı kaynak: {ks}. Onların başlıkları burada yok."
    return U.note([s + " ", dict(cmd="AYAR b=kaynak", l="Ayarlardan açabilirsin"), "."])


def _yanitsiz(c, info: Dict[str, dict], keys: Sequence[str], var: bool) -> List[str]:
    """Son denemede yanıt vermeyen akışlar; varsa ekranın üstüne yazılır."""
    now = time.time()
    bad = [k for k in keys if info[k]["err"] or (info[k]["at"] and now - info[k]["at"] > 3 * 3600)]
    if bad and len(bad) == len(keys):
        c.warn("Haber kaynaklarının hiçbiri yanıt vermiyor. " + ("Daha önce biriken haberler gösteriliyor." if var else "Bilgisayarda birikmiş haber de yok."))
    elif bad:
        c.warn("Yanıt vermeyen haber kaynağı: " + ", ".join(news.FEEDS[k][0] for k in bad) + ". Varsa eldeki eski haberleri gösteriliyor.")
    return bad


def _kaynak_durumu(c, info: Dict[str, dict], keys: Sequence[str], var: bool, once: Sequence[str] = ()) -> dict:
    """once: tablonun başında duracaklar (ekranda okunan dilin akışları)"""
    now, bad = time.time(), _yanitsiz(c, info, keys, var)
    rows = []
    for k in keys:
        x, (ad, _, dl) = info[k], news.FEEDS[k]
        g = (now - x["ts"]) / 86400 if x["ts"] else None
        st = ("yanıt vermedi: " + x["err"], "bad") if x["err"] else ("son yanıt " + tr.day(tr.ymd(dt.datetime.fromtimestamp(x["at"], cal.TZ).date())), "warn") if k in bad else ("akış yenilenmiyor", "warn") if g is not None and g > 21 and k not in news.KURUM else ("çalışıyor", "")
        rows.append({"k": dil.Ham(ad), "d": "Türkçe" if dl == "tr" else "İngilizce", "n": x["n"], "ts": x["ts"] or None, "s": U.cell(st[0], c=st[1]), "o": k not in once})
    rows.sort(key=lambda r: (r.pop("o"), -(r["ts"] or 0)))
    a, g, t = M.arsiv()
    return U.table("Kaynaklar", [U.col("k", "Kaynak"), U.col("d", "Dil", nm=True), U.col("n", "Haber", "int"), U.col("ts", "Son haber", "dt"), U.col("s", "Durum")], rows, nosort=True, search=False, limit=8, csv=False,
                   note=f"Arşivde {tr.day(a)} gününden beri {tr.fmt(t, 0)} başlık var; yalnız başlık, saat, kaynak ve bağlantı saklanır, en çok iki yıl." if t else "")


def _ozet(G: Sequence[M.Gundem], K: Sequence[dict], now: float) -> Optional[dict]:
    """Ekranın ilk cümlesi: son bir günde en çok ne yazıldı, olağana göre ne kadar; en çok kaynağın yazdığı olay hangisi."""
    if not G:
        return None
    g = G[0]
    s: List[Any] = [f"Son 24 saatte en çok konuşulan: {g.ad}, {g.n} başlık." if g.saat == 24 else f"Son üç günde en çok konuşulan: {g.ad}, {g.n} başlık."]
    if g.kat and g.kat >= 1.5:
        s += [" ", f"Haberler içindeki payı önceki günlerin {tr.fmt(g.kat, 1)} katı."]
    b = max((x for x in K if now - x["son"] < g.saat * 3600), key=lambda x: (len(x["s"]), x["son"]), default=None)
    if b and len(b["s"]) > 1:
        s += [" ", f"En yaygın olay {len(b['s'])} kaynakta, ilk yazan {M.yayin(min(b['x'], key=lambda x: x['ts'])['name'])}: ", {"url": b["u"], "l": dil.Ham(b["t"])}]
    return U.note(s, "")


def _konu_satiri(G: Sequence[M.Gundem]) -> Optional[dict]:
    """Günün beş konusu, tek satır; basınca o konunun haberleri"""
    if not G:
        return None
    kat = any(g.kat and g.kat >= 1.5 for g in G)
    n_ = "Son 24 saatteki başlık sayısı; basınca o konunun haberleri açılır." if G[0].saat == 24 else "Son üç gündeki başlık sayısı; basınca o konunun haberleri açılır."
    return U.tiles([(g.ad, g.n, "int", f"olağanın {tr.fmt(g.kat, 1)} katı" if g.kat and g.kat >= 1.5 else f"{g.ks} kaynakta", "str", g.t, g.cmd) for g in G],
                   note=n_ + (" Olağanın katı: konunun bütün haberler içindeki payı, önceki günlerdeki payının kaç katı." if kat else ""))


def _akis(c):
    ana = _dil()
    kon = c.opt("k", "Konu", [("", "Hepsi")] + [(x.k, x.ad) for x in M.KONULAR], "")
    l = c.opt("l", "Dil", [("en", "İngilizce"), ("tr", "Türkçe"), ("", "Hepsi")] if ana == "en" else [("tr", "Türkçe"), ("en", "İngilizce"), ("", "Hepsi")], ana)
    g = c.opt("g", "Kaynak", [("", "Hepsi")] + [(k, a) for k, (a, _) in GRUP.items()], "")
    q = c.text("q", "Ara", " ".join(c.args), kind="text").strip()
    xs, info = M.havuz()
    acik = [k for k in news.FEEDS if k in info]
    keys = [k for k in acik if not g or k in GRUP[g][1]]
    secili = {k for k in keys if g == "mb" or not l or news.FEEDS[k][2] == l} or set(keys)
    durum = _kaynak_durumu(c, info, [k for k in acik if k in secili or not g], bool(xs), list(secili))
    c.src("Haber akışları", None, "", f"{sum(1 for k in secili if info[k]['n'])} kaynak")
    sec = [x for x in xs if x["src"] in secili]
    ust = [_eksik()]
    if q:
        return [b for b in ust if b] + _ara(c, q, l, sec, durum)
    now, e = time.time(), ev.ev()
    son = [x for x in sec if now - x["ts"] < 4 * 86400 and (g == "mb" or x["src"] not in news.KURUM)]
    if kon:
        son = [x for x in sec if M.KONU[kon].var(x)]
        c.sub = M.KONU[kon].ad
    iyi, el = [x for x in son if not x.get("r")], [x for x in son if x.get("r")]
    K = M.kume(iyi)
    ul = _ulke_deseni(e.b)
    puan = lambda x: M.agirlik(x, now) * (1.4 if _yerel(x, e, ul) else 1)          # kullanıcının ülkesini anlatan olay biraz öne geçer
    one = sorted((x for x in K if len(x["s"]) > 1 and (kon or now - x["son"] < 3 * 86400)), key=puan, reverse=True)[:12]
    G, dolgu = [] if kon or g else M.konular(5, l, xs), 0
    for o in G if len(one) < 5 else ():                    # birden çok kaynağın yazdığı olay azsa (hafta sonu, az akış) kalan yerlere konuşulan konuların öne çıkan haberi
        x = next((x for x in K if not any(x is y for y in one) and any(z["url"] == o.u for z in x["x"])), None)
        if x:
            one.append(x)
            dolgu += 1
    kalan = [x for x in K if not any(x is y for y in one)]
    if kon:
        n24 = sum(1 for x in iyi if now - x["ts"] < 86400)
        ust.append(U.note(f"{M.KONU[kon].ad}: son 24 saatte {n24} başlık, son on günde {len(iyi)} başlık ve {len(K)} ayrı olay." if iyi else "Son on günde bu konuda başlık yok.", ""))
    else:
        ust += [_ozet(G, K, now), _konu_satiri(G)]
    sol = [_blok("Öne çıkanlar", one, 12, days=False, empty="Son üç günde birden çok kaynağın yazdığı haber yok", note="Aynı olayı yazan kaynak sayısına göre; eskidikçe geriye düşer. Saat, olayın ilk yazıldığı andır." + (" Tek kaynaklılar, en çok konuşulan konuların öne çıkan haberidir." if dolgu else "")) if one or not (g or kon) else None,
           _blok("Akış", kalan, 50, gizli=el, note="Yukarıda birleştirilenler dışındaki haberler, yeniden eskiye." if one else "Yeniden eskiye.")]
    sag = [_sirket_tablosu(K, now, bool(kon))]
    if not (e.id in ("US", "TR") or kon or g):
        ye = [x for x in M.kume([x for x in xs if not x["r"] and (not l or x["lang"] == l) and x["src"] not in news.KURUM and _yerel(x, e, ul)])]
        sag.append(_blok(f"Ülkenden: {e.ad}", ye[:10], 8, cmd=f"N {tr.upper(e.ad)}", empty="Son on günde açık akışlarda ülkenin adı geçen haber yok"))
    if not kon and not g and (e.bist or l == "tr"):
        d2 = "en" if l == "tr" else "tr"
        ot = sorted(M.kume([x for x in xs if x["lang"] == d2 and not x["r"] and x["src"] not in news.KURUM and now - x["ts"] < 2 * 86400]), key=lambda x: -M.agirlik(x, now))
        sag.append(_blok("Dünya basınında", ot[:10], 10, days=False, note="İngilizce kaynaklar, aynı sıralama.") if d2 == "en" else _blok("Türk basınında", ot[:10], 10, days=False, note="Türkçe kaynaklar, aynı sıralama."))
    if g != "mb" and not kon:
        sira = {"US": ("fed", "bea"), "TR": ("tcmb", "fed", "ecb")}.get(e.id, ("ecb", "fed") if e.ccy == "EUR" else ("fed", "ecb", "bea"))
        rs = sorted((x for x in xs if x["src"] in sira), key=lambda x: -x["ts"])[:7]
        if rs:
            sag.append(_blok("Resmî duyurular", M.kume(rs, 1), 7, note="Merkez bankaları ve istatistik kurumlarının kendi duyuruları."))
    if e.bist or l == "tr":
        ks = mdb.rows("SELECT * FROM kap WHERE codes<>'' AND cls IN ('ODA','FR') ORDER BY idx DESC LIMIT 10")
        sag.append(U.items("KAP: özel durum ve finansal raporlar", _sikistir(kap_items(ks)), limit=10, days=True))
    return [b for b in ust if b] + [U.row({"t": "stack", "blocks": [b for b in sol if b]}, {"t": "stack", "blocks": sag + [durum]}, w=(3, 2))]


def _sirket_tablosu(K: Sequence[dict], now: float, konu: bool = False) -> dict:
    """Son üç günde haberlerde en çok geçen şirketler, son günkü fiyat değişimiyle. konu: tek konunun haberleri; az oldukları için on güne bakılır"""
    say: Dict[str, List[dict]] = {}
    for x in K:
        if now - x["son"] < (10 if konu else 3) * 86400:
            for k in x["y"]:
                if k.startswith(("EQ:", "US:", "INT:")):
                    say.setdefault(k, []).append(x)
    top = sorted(say, key=lambda k: (-sum(len(x["s"]) for x in say[k]), k))[:10]
    rs = {k: inst.find(k) for k in top}
    dis = [r for k, r in rs.items() if r and k.startswith("US:")]
    if dis:                                              # ABD hisseleri düzenli izlenmiyor; tek istekle alınır
        try:
            cache.get("news:abd:" + ",".join(r["code"] for r in dis), 1800, lambda: quotes.fetch_world(dis), src="CNBC", wait=2)
        except FetchError:
            pass
    qs = {q["sym"]: q["pct"] for q in quotes.many(top)}
    for k in top:
        r = rs[k]
        if qs.get(k) is None and r and k.startswith("INT:"):
            qs[k] = (yurtdisi.snap(r["grp"])[1].get(r["code"]) or {}).get("pct")
    ad = lambda k: (haberad.taniyan(rs[k]).adlar[0] if rs[k]["kind"] in inst.FOREIGN else haberad.kisa(rs[k]["name"] or "")) if rs[k] else ""
    rows = [{"k": U.cell(k.partition(":")[2], sym=k, cmd=k + " N"), "a": dil.Ham(ad(k)), "s": sum(len(x["s"]) for x in say[k]), "p": qs.get(k), "t": dil.Ham(max(say[k], key=lambda x: (len(x["s"]), x["son"]))["t"])} for k in top]
    return U.table("Bu haberlerde geçen şirketler, 10 gün" if konu else "Haberlerde geçen şirketler, 3 gün", [U.col("k", "Kod", "sym"), U.col("a", "Şirket", nm=True), U.col("s", "Haber", "int", tip="Şirketin geçtiği haberlerin sayısı; aynı olayı yazan her kaynak sayılır"), U.col("p", "Gün", "pct"), U.col("t", "Öne çıkan başlık", w="wide")], rows, nosort=True, search=False, csv=False, empty="Başlıklarda tanınan bir şirket geçmiyor",
                   note="Şirket, başlıktaki adından ya da borsa kodundan tanınır. Satıra basınca haberleri fiyatıyla birlikte açılır.")


def _sikistir(xs: List[dict]) -> List[dict]:
    """Aynı gün art arda gelen aynı başlıklı bildirimler (devre kesici gibi) tek satıra iner."""
    out: List[dict] = []
    for x in xs:
        g = dt.datetime.fromtimestamp(x["ts"], cal.TZ).date()
        y = next((y for y in out if y["_g"] == g and y["title"] == x["title"] and y.get("sym") == x.get("sym")), None)
        if y:
            y["_n"] += 1
        else:
            out.append(dict(x, _g=g, _n=1))
    for y in out:
        n_, _ = y.pop("_n"), y.pop("_g")
        if n_ > 1:
            y["tag"] = " · ".join(z for z in (y.get("tag"), f"o gün {n_} kez") if z)
    return out


def _eslesir(q: str, title: str) -> bool:
    t = tr.fold(title)
    return all(w in t for w in tr.fold(q).split())


def _google(c, key: str, q: str, lang: str, wait: float = 6) -> Optional[List[dict]]:
    """Google Haberler araması; kaynak kapalıysa ya da yanıt vermezse None"""
    if "Google Haberler" in news.kapali():
        return None
    try:
        return c.cached(key, 1800, lambda: news.search(q, lang), src="Google Haberler", max_age=3 * 86400, wait=wait)
    except FetchError as e:
        c.warn("Google Haberler araması alınamadı: " + e.message() + ". Yalnız biriken akışlarda arandı.")
        return None


def _ara(c, q: str, l: str, sec: Sequence[dict], durum: dict):
    c.sub = f"“{q}”"
    dl = l or _dil()
    dis = _google(c, f"news:q:{dl}:{tr.fold(q)[:80]}", f"{q} when:30d", dl)
    ic = [x for x in sec if _eslesir(q, x["title"])]
    K = M.kume(M.birlestir(ic, dis))
    now = time.time()
    one = sorted((x for x in K if len(x["s"]) > 1), key=lambda x: -M.agirlik(x, now))[:8]
    sag = [durum]
    if l != "en" or ev.ev().bist:
        ks = mdb.rows("SELECT * FROM kap WHERE d>=? AND fold LIKE ? ORDER BY idx DESC LIMIT 12", ago(days=30), "%" + "%".join(tr.fold(q).split()) + "%")
        sag.insert(0, U.items("KAP bildirimleri", _sikistir(kap_items(ks)), limit=12, days=True, empty="Son 30 günde bu sözcüklerle bildirim yok"))
    return [U.row({"t": "stack", "blocks": [b for b in (_blok("En çok işlenenler", one, 8, days=False) if one else None, _blok(f"“{q}” geçen haberler", [x for x in K if not any(x is y for y in one)], 80, empty="Son 30 günde bu sözcüklerle haber bulunamadı", note="Google Haberler araması ile terminalde son 10 günde biriken akışlar birlikte." if dis is not None else "Terminalde son 10 günde biriken akışlar.")) if b]},
                  {"t": "stack", "blocks": sag}, w=(3, 2))]


def _tani(r: dict, lang: str):
    """(başlık bu sembolü mü anlatıyor, Google sorgusu, sorguda kullanılan adlar)"""
    k = r["kind"]
    if k in inst.FOREIGN:
        t = haberad.taniyan(r)
        return (lambda x: t.uyar(x["title"], x.get("lang") == "tr")), haberad.sorgu(t, lang), t.adlar
    ad = haberad.kisa(r["name"] or r["code"])
    if k == "EQ":
        es = list(dict.fromkeys(([haberad.ING[r["code"]]] if r["code"] in haberad.ING else [inst.plain(ad)]) if lang == "en" else haberad.BIST.get(r["code"], []) + [ad]))[:3]
        fs = [tr.fold(x) for x in es] + [tr.fold(r["code"])]
        return (lambda x: r["sym"] in (x["y"] if "y" in x else haberad.semboller(x["title"], x.get("lang") or "tr")) or any(re.search(rf"(?<![a-z0-9]){re.escape(f)}(?![a-z0-9])", tr.fold(x["title"])) for f in fs if len(f) > 4)), haberad.bist_sorgu(r["code"], es, lang), es
    if k in ("ETF", "FON"):                               # fonun kendi haberi az; kurucusunun haberleri de gelir
        kur = re.match(r"(.{2,40}?\bPortföy)\b", r["name"] or "")
        es = [kur[1]] if kur else [" ".join(ad.split()[:4])]
        return (lambda x: r["sym"] in haberad.semboller(x["title"]) or tr.fold(es[0]) in tr.fold(x["title"]) or re.search(rf"(?<!\w){re.escape(r['code'])}(?!\w)", x["title"])), f'"{r["code"]} fonu" OR "{es[0]}"', es
    q2 = haberad.ARAMA.get(r["code"])
    q = (q2[0] if lang == "tr" else q2[1]) if q2 else f'"{ad if lang == "tr" else dil.t(ad, "en")}"'
    return None, q, []


def _ele(r: dict, xs: Sequence[dict], uy, yorumlu: bool) -> Tuple[List[dict], List[dict]]:
    """(haberler, elenenler): başlığında şirket geçmeyenler, fiyat sayfaları, spor ve kampanya haberleri, “alınır mı” yazıları nedeniyle birlikte ayrılır"""
    iyi, el = [], []
    yab, sirket = r["kind"] in inst.FOREIGN, r["kind"] in inst.FOREIGN or r["kind"] == "EQ"
    for x in xs:
        n_ = "ad" if uy and not uy(x) else M.sirket_disi(x["title"]) if sirket else "fiyat" if M.sirket_disi(x["title"]) == "fiyat" else ""
        if not n_ and r["kind"] == "EQ" and r["code"] not in KULUP and (M.sporu(x["title"]) or M.SPOR_YAYIN.search(tr.fold(x["name"]))):
            n_ = "yasam"                                  # THY, Halkbank ve VakıfBank'ın spor takımları şirket haberini boğuyor
        if not n_ and yab and haberad.sablon(r, x["title"]):
            n_ = "banka"
        if n_ == "yorum" and yorumlu:
            n_ = ""
        if not n_ and x.get("r") in ("reklam", "ilan", "ogut"):
            n_ = x["r"]
        if n_:
            el.append(dict(x, r=n_))
        else:
            iyi.append(x)
    return iyi, el


def _sembol(c):
    r, k, sym = c.r, c.r["kind"], c.r["sym"]
    ana = _dil()
    uyar = None
    b = borsa.of(r) if k in inst.FOREIGN else None
    if k in inst.FOREIGN and r["grp"] in inst.FUNDS:          # fonun ülkesi işlem gördüğü borsa değil, yatırım yaptığı yerdir: EWG Almanya
        f = r["meta"].get("fon") or {}
        b = borsa.named(f["a"]) if f.get("s") == "ulke" and f.get("a") else b if k == "US" else None
    lang = c.opt("l", "Dil", [("en", "İngilizce"), ("tr", "Türkçe")], "en" if k in inst.FOREIGN or k == "W" else "tr" if k in ("ETF", "FON") else ana)
    s = c.text("q", "Bu haberlerde ara", " ".join(c.args), kind="text").strip()
    yor = c.flag("hep", "“Alınır mı” yazıları da", False)
    uyar, q, es = _tani(r, lang)
    xs, info = M.havuz()
    _yanitsiz(c, info, list(info), bool(xs))
    c.src("Haber akışları", None, "", "")
    dis = _google(c, f"news:s:{sym}:{tr.fold(q)[:80]}", q + " when:30d", lang)
    cek = lambda dl: [x for x in xs if x["lang"] == dl and (sym in x["y"] or (uyar(x) if uyar else False))] + [x for x in M.sirketin(sym, ago(days=130)) if x["lang"] == dl]
    ic, ek_not = cek(lang), ""
    if lang != ana or lang == "en":                          # seçilen dilde az haber varsa öteki dildeki akışlar da gösterilir
        ot = cek("tr" if lang == "en" else "en")
        if ot and len(ic) + len(dis or []) < 5:
            ic += ot
            ek_not = "İngilizce kaynaklarda az haber var; Türkçe başlıklar da eklendi." if lang == "en" else "Türkçe kaynaklarda az haber var; İngilizce başlıklar da eklendi."
    hep, el = _ele(r, M.birlestir(ic, dis), uyar, yor)
    if s:
        hep, el = [x for x in hep if _eslesir(s, x["title"])], []
    K, now = M.kume(hep), time.time()
    S = _seyir(c, r, b)
    for x in K:
        x["i"] = S.gun(x["ts"], x["st"], x["t"]) if S else None
    sag: List[dict] = []
    olay: Dict[int, str] = {}
    if k in ("EQ", "ETF", "FON"):
        ks = kap_of(r["code"], 120)
        if s:
            ks = [x for x in ks if _eslesir(s, x["fold"])]
        it = kap_items(ks, False)
        def agir(y: dict) -> int:                             # GUN'daki ölçü: fiyata girebilecek bildirimler; genel konulu açıklama ancak iyi ya da kötü haber verdiği başlığından belliyse
            n_ = gun.SUBJECT.get(y["subject"], ("", 0))[1]
            return n_ if n_ >= 4 and (y["subject"] != "Özel Durum Açıklaması" or M.yonu(y["title"] or "") and not _FINANSMAN.search(tr.fold(y["title"] or ""))) else 0
        olay = _gunluk_olay(S, [(-agir(y), x["ts"], "KAP: " + dil.t(x["title"] or ""), M.yonu(f"{y['subject']} {x['title']}")) for x, y in zip(it, ks) if agir(y)])
        sag.append(U.items("KAP bildirimleri", _sikistir(it), limit=14, days=True, empty="Yerel kayıtta bildirim yok"))
    elif k in inst.FOREIGN and r["grp"] not in inst.FUNDS:
        ss = _sec(sym)
        if ss:
            olay = _gunluk_olay(S, [(x["o"], x["ts"], "SEC: " + dil.t(x["title"]), -1 if x["o"] < 3 else 0) for x in ss if x["o"]])
            sag.append(U.items("SEC bildirimleri", [{a: v for a, v in x.items() if a != "o"} for x in ss[:12]], limit=8, days=True, own=True, note="Şirketin ABD'deki resmî bildirimleri; basınca belgenin kendisi açılır."))
    if b:
        sag.append(_blok(f"Ülke haberleri: {b.country}", _ulke_haberleri(c, b, xs, ana, 4)[:12], 8, empty="Son 14 günde haber bulunamadı", cmd=f"N {tr.upper(b.country)}"))
    not_ = " ".join(x for x in (ek_not, "Google Haberler (son 30 gün) ve terminalin biriktirdiği akışlar." if dis is not None else "Terminalin biriktirdiği akışlar.", "Haber, fiyata yansıyabileceği ilk işlem gününün altında durur. Aynı gün olması fiyatın o haberden değiştiği anlamına gelmez." if S else "") if x)
    N, ig, ad = _nedenler(r, S, K, olay, b)
    ust = [_eksik(True), _fiyat_cumlesi(S, K, N, ig, ad)] + _grafik(r, S, K)
    sol = [_blok("Haberler", K, 60, ek=sym, note=not_, gizli=el, s=S, sub=", ".join(f"“{x}”" for x in es[:2]), empty="Son 30 günde haber bulunamadı" if not s else "Bu sözcükle haber yok")]
    st = _sert_gunler(S, N, ig, ad)
    if st:
        sag.insert(0, st)
    return [x for x in ust if x] + [U.row({"t": "stack", "blocks": sol}, {"t": "stack", "blocks": sag}, w=(3, 2)) if sag else sol[0]]


def _seyir(c, r: dict, b: Optional[borsa.Borsa] = None) -> Optional[M.Seyir]:
    if r["kind"] in inst.FOREIGN:
        try:
            bars.ensure(r["sym"], wait=0.2)
        except FetchError as e:
            c.warn(e.message())
    s = M.seyir(r, ago(days=130), b)
    return s if s and len(s.d) >= 25 else None


def _gunluk_olay(S: Optional[M.Seyir], xs: Sequence[Tuple[int, float, str, int]]) -> Dict[int, str]:
    """{işlem gününün sırası: o güne yansıyan en önemli resmî bildirim}. xs: (sıra, saat, başlık, yön); yönü fiyatınkine ters olan alınmaz"""
    out: Dict[int, str] = {}
    for _, ts, t, y in sorted(xs) if S else ():
        i = S.gun(ts)          # type: ignore[union-attr]
        if i and y * (S.p(i) or 0) >= 0:          # type: ignore[union-attr]
            out.setdefault(i, dil.Ham(t))
    return out


# 8-K maddesi: ABD şirketinin aniden duyurmak zorunda olduğu olayın türü
MADDE = {"1.01": "önemli bir sözleşme", "1.02": "önemli bir sözleşmenin sona ermesi", "1.03": "iflas başvurusu", "1.05": "siber saldırı", "2.01": "varlık alımı ya da satışı", "2.02": "dönem sonuçları", "2.03": "yeni borçlanma", "2.05": "yeniden yapılanma gideri", "2.06": "varlıkta değer düşüklüğü", "3.01": "borsa kuralı uyarısı", "3.02": "yeni hisse satışı",
         "4.01": "denetçi değişikliği", "4.02": "eski mali tablolarda düzeltme", "5.01": "kontrolün el değiştirmesi", "5.02": "yönetici değişikliği", "5.03": "ana sözleşme değişikliği", "5.07": "genel kurul sonuçları", "7.01": "yatırımcılara açıklama", "8.01": "öteki önemli olay"}
SOMUT = ["iflas başvurusu", "eski mali tablolarda düzeltme", "dönem sonuçları", "kontrolün el değiştirmesi", "siber saldırı", "varlık alımı ya da satışı", "önemli bir sözleşme", "yönetici değişikliği"]          # o gün tek başına fiyatı oynatabilecekler, önem sırasıyla; “öteki önemli olay” bir şey anlatmaz
FORM = {"10-K": "Yıllık rapor (10-K)", "10-Q": "Çeyrek raporu (10-Q)", "20-F": "Yıllık rapor (20-F)", "40-F": "Yıllık rapor (40-F)", "6-K": "Yurt dışında açıklanan bilgi (6-K)", "DEF 14A": "Genel kurul belgesi (DEF 14A)"}


def _sec(sym: str) -> List[dict]:
    """Şirketin SEC'e verdiği olay ve dönem bildirimleri; ABD'de kayıtlı değilse ya da liste daha gelmediyse boş. o: fiyatı oynatabilecek türse önem sırası, değilse 0"""
    try:
        s = edgar.sirket(sym, wait=1.5)
    except FetchError:
        return []
    out = []
    for x in s.hepsi if s else ():
        if x.tur == "8-K":
            m = [MADDE[a] for a in x.madde.split(",") if a in MADDE]
            out.append({"ts": x.ts, "title": m[0][0].upper() + m[0][1:] if m else "Olay bildirimi", "tag": "8-K", "url": edgar.adres(s.cik, x), "o": SOMUT.index(m[0]) + 1 if m and m[0] in SOMUT else 0})          # type: ignore[union-attr]
        elif x.tur in FORM:
            out.append({"ts": x.ts, "title": FORM[x.tur], "tag": "", "url": edgar.adres(s.cik, x), "o": 9 if x.tur in ("10-K", "10-Q", "20-F") else 0})          # type: ignore[union-attr]
        if len(out) >= 60:
            break
    return out


def _yaz(S: M.Seyir, x: Optional[float]) -> str:
    return "" if x is None else f"{tr.fmt(x, 0, sign=True)} bp" if S.faiz else tr.pct(x, 1, sign=True)


PIYASAYLA, COGU, YOK, KAYITSIZ = "Piyasayla birlikte", "Çoğu piyasadan", "Açık bir haber yok", "Kayıtlı başlık yok"


_FINANSMAN = re.compile(r"tahsili gecik|alacak|temlik|kupon|itfa|tahvil|bono|kira sertifika|derecelendirme")          # bankaların her ay yaptığı işler


def _nedenler(r: dict, S: Optional[M.Seyir], K: Sequence[dict], olay: Dict[int, str], b: Optional[borsa.Borsa]) -> Tuple[Dict[int, Tuple[str, Optional[dict]]], Dict[int, float], str]:
    """({sert günün sırası: (ne yazılacağı, haberse olayın kendisi)}, {gün: endeksin değişimi}, endeksin adı). Önce piyasaya bakılır, sonra şirketin kendisini anlatan habere, sonra resmî bildirime; hiçbiri yoksa öyle yazılır."""
    if not S:
        return {}, {}, ""
    k = r["kind"]
    ix, ad = ([], []), "BIST 100"          # type: Tuple[Sequence[int], Sequence[float]], str
    if k in ("EQ", "ETF", "FON"):
        ix = D.closes("IDX:XU100", ago(days=240))
    elif k in inst.FOREIGN:
        kiy = kiyas.of(r, ago(days=240), fresh=False)
        if kiy:
            ix, ad = (kiy.d, kiy.c), kiy.name
    ig = {g: (y / x - 1) * 100 for (x, y, g) in zip(ix[1], ix[1][1:], ix[0][1:]) if x}
    out: Dict[int, Tuple[str, Optional[dict]]] = {}
    for i in _sertler(S):
        p, v = S.p(i) or 0, [x for x in K if x["i"] == i]
        h, m = M.anlatan(r, v, p), M.piyasa_payi(S, i, ig)
        out[i] = (PIYASAYLA, None) if m == 2 else (h[0]["t"], h[0]) if h else (COGU if m else olay.get(i) or (YOK if v else KAYITSIZ), None)
    return out, ig, ad


def _fiyat_cumlesi(S: Optional[M.Seyir], K: Sequence[dict], N: Dict[int, Tuple[str, Optional[dict]]], ig: Dict[int, float], ad: str) -> Optional[dict]:
    """Ekranın ilk cümleleri: son sert gün ve o gün yazılan (piyasayla gittiyse o), sonra haberin en yoğun olduğu gün ve fiyatın o gün yaptığı."""
    if not S:
        return None
    o: List[Any] = []
    sert = [i for i in N if i >= len(S.d) - 63]
    if sert:
        i = max(sert)
        t, h = N[i]
        x = ig.get(S.d[i])
        o = [f"Son sert gün {tr.day(S.d[i], False)}: fiyat {_yaz(S, S.p(i))} değişti, olağan günlük oynamasının {tr.fmt(abs(S.z(i) or 0), 1)} katı.", " "]
        if t == PIYASAYLA:
            o += [f"{ad} de o gün {tr.pct(x or 0, 1, sign=True)} değişti: hisse piyasayla birlikte gitti."]
        elif t == COGU:
            o += [f"{ad} de o gün {tr.pct(x or 0, 1, sign=True)} değişti: hareketin en az yarısı piyasadan."]
        elif h:
            o += ["O gün yazılan: ", {"url": h["u"], "l": dil.Ham(t)}]
        else:
            o += ["O güne ait açık bir haber yok." if t == YOK else "O günün başlıkları kayıtta yok." if t == KAYITSIZ else f"O gün gelen bildirim: {t}"]
    elif len(S.d) > 80:
        o = ["Son üç ayda sert gün yok: fiyat hiçbir gün olağan oynamasının iki katı kadar oynamadı."]
    g: Dict[int, int] = {}
    for q in K:
        if q["i"]:
            g[q["i"]] = g.get(q["i"], 0) + len(q["s"])
    i = max(g, key=lambda i: (g[i], i), default=0)
    p, z = S.p(i) if i else None, S.z(i) if i else None
    if i and g[i] > 1 and p is not None and not (sert and i == max(sert)):
        dg, y = tr.day(S.d[i], False), _yaz(S, p)
        o += [" " if o else "", f"En çok haber {dg} günü çıktı ({g[i]} başlık); fiyat o gün {y} değişti." if z is None else f"En çok haber {dg} günü çıktı ({g[i]} başlık); fiyat o gün {y} ile olağan oynamasının içinde kaldı." if abs(z) < 1 else f"En çok haber {dg} günü çıktı ({g[i]} başlık); fiyat o gün {y} değişti, olağan oynamasının {tr.fmt(abs(z), 1)} katı."]
    return U.note(o, "") if o else None


def _sertler(S: M.Seyir) -> List[int]:
    return [i for i in range(1, len(S.d)) if abs(S.z(i) or 0) >= SERT and S.d[i] >= ago(days=130)]


def _grafik(r: dict, S: Optional[M.Seyir], K: Sequence[dict]) -> List[dict]:
    """Fiyat çizgisi, üstünde haberin yoğunlaştığı günler"""
    if not S:
        return []
    k = r["kind"]
    try:
        h = bars.hist(r["sym"], ago(days=130), adj="split" if k == "EQ" or k in inst.FOREIGN else "all", fresh=False) if k in ("EQ", "ETF", "FON") or k in inst.FOREIGN else None
    except (UserError, FetchError):
        return []
    d, v = (h["d"], h["c"]) if h else (S.d, S.c)
    j = max(0, len(d) - 90)
    g: Dict[int, int] = {}
    for x in K:
        if x["i"]:
            g[S.d[x["i"]]] = g.get(S.d[x["i"]], 0) + len(x["s"])
    ad = haberad.taniyan(r).adlar[0] if k in inst.FOREIGN else kiyas.short(r["sym"]) if k == "W" else r["code"]
    top = sorted(g, key=lambda i: (g[i], i), reverse=True)[:6]
    return [U.line("Fiyat ve haberin yoğunlaştığı günler", [U.series(dil.Ham(ad), d[j:], v[j:], kind="area", color=1)], f="px", dec=inst.decimals(r), h=170, id="haberfiyat", marks=[(x, f"{g[x]} haber", "mute") for x in sorted(top) if x >= d[j]])]


def _sert_gunler(S: Optional[M.Seyir], N: Dict[int, Tuple[str, Optional[dict]]], ig: Dict[int, float], ad: str) -> Optional[dict]:
    """Son dört ayın sert günleri: piyasayla mı gitti, o gün şirket üzerine ne yazıldı"""
    if not S or not N:
        return None
    rows = []
    for i in sorted({max(N), *sorted(N, key=lambda i: -abs(S.z(i) or 0))[:7]}, reverse=True):          # en sertler; cümlede geçen son sert gün hep içinde
        t, h = N[i]
        rows.append({"d": S.d[i], "p": S.p(i), "z": abs(S.z(i) or 0), "x": ig.get(S.d[i]), "t": U.cell(dil.Ham(t), url=h["u"]) if h else U.cell(t, c="mute" if t in (YOK, KAYITSIZ) else "")})
    return U.table("Sert günler ve o gün yazılanlar", [U.col("d", "Gün", "date", al="l"), U.col("p", "Fiyat", "bp" if S.faiz else "pct"), U.col("z", "Olağanın katı", "x", dec=1, tip=ZGUN)] + ([U.col("x", ad, "pct")] if ig else []) +
                   [U.col("t", "O gün yazılan", w="wide", tip="Yalnız şirketin kendisini anlatan ve yönü fiyata ters düşmeyen haber yazılır; yine de fiyatın nedeni olduğu kesin değildir.")], rows, nosort=True, search=False, csv=False,
                   note=ZGUN + (" Endeks aynı yönde, hareketin en az yarısı kadar oynadıysa “çoğu piyasadan”, kalan fark olağan oynamadan da küçükse “piyasayla birlikte” yazar; endeksten sert oynayan hissede bu fark hesaba katılır." if ig else "") + " Haber arşivi bu bilgisayarda biriktiği günden başlar.")


CEVIRI = {"vietnam.vn", "britannica", "wikipedia"}          # makine çevirisi ve ansiklopedi: haber değil
_EKO = re.compile(r"\b(?:is gucu|is dunyasi|nufus|ekonomik|otomotiv|fabrika|siparis|resesyon|durgunluk|toparlan|iflas|rekabet|yapay zeka|nukleer|dogalgaz|bundesbank|boj|wall street|perakende|havayolu|maden|tedarik|gida|celik\b|butce|borc|cari a|dis ticaret|yuan|yen\b|sterlin|rupi)")


def _ulke_deseni(b: borsa.Borsa) -> Dict[str, Pattern[str]]:
    adlar = haberad.ULKE.get(b.id, b.country).split(",")
    en = haberad.ULKEEN.get(b.id) or re.escape(dil.t(b.country, "en"))
    return {"tr": re.compile("|".join(rf"(?<![a-z0-9]){re.escape(tr.fold(a))}(?:'[a-z]+{'|[a-z]{1,6}' if len(a) > 5 else ''})?(?![a-z0-9])" for a in adlar)), "en": re.compile(rf"(?<!\w)(?:{en})(?!\w)")}


def _gecer(rx: Dict[str, Pattern[str]], x: dict) -> bool:
    t = x["title"].replace("’", "'")
    return bool(rx["tr"].search(tr.fold(t)) if x.get("lang") == "tr" else rx["en"].search(t))


def _yerel(x: dict, e: ev.Ev, rx: Dict[str, Pattern[str]]) -> bool:
    """Olay kullanıcının ülkesini ya da oradaki bir şirketi mi anlatıyor?"""
    on = {"TR": "EQ:", "US": "US:"}.get(e.id)
    y = x.get("y") or []
    return any(k.startswith(on) for k in y) if on and any(k.startswith(("EQ:", "US:", "INT:")) for k in y) else any(_gecer(rx, z) for z in x.get("x") or [x])


def _ulke_haberleri(c, b: borsa.Borsa, xs: Sequence[dict], l: str, wait: float = 6) -> List[dict]:
    """Ülkenin ekonomi haberleri, l dilinde: Google Haberler ve biriken akışlar"""
    dis = _google(c, "news:u:" + b.id + ("" if l == "tr" else ":" + l), haberad.ulke_sorgu(haberad.ULKE.get(b.id, b.country).split(",")[0] if l == "tr" else dil.t(b.country, "en"), l), l, wait)
    rx, now = _ulke_deseni(b), time.time()
    v = [x for x in M.birlestir([x for x in xs if x["lang"] == l and not x.get("r") and now - x["ts"] < 14 * 86400], dis)
         if _gecer(rx, x) and tr.fold(M.yayin(x["name"])) not in CEVIRI and (not x.get("r") if "r" in x else news.money(x["title"]) or _EKO.search(tr.fold(x["title"])) or l == "en") and not M._FIYAT.search(tr.fold(x["title"])) and not M._SPOR.search(tr.fold(x["title"])) and not haberad.BOS.search(tr.fold(x["title"]))]
    return M.kume(v)


def _ulke(c, b: borsa.Borsa):
    """N ALMANYA: ülkenin ekonomi haberleri, borsasının ana endeksi ve en büyük şirketleri."""
    c.title, c.sub = f"Haberler: {b.country}", b.name
    l = c.opt("l", "Dil", [("en", "İngilizce"), ("tr", "Türkçe")], _dil())
    s = c.text("q", "Bu haberlerde ara", "", kind="text").strip()
    xs, info = M.havuz()
    _yanitsiz(c, info, list(info), bool(xs))
    K = _ulke_haberleri(c, b, xs, l)
    if s:
        K = [x for x in K if _eslesir(s, x["t"])]
    now = time.time()
    one = sorted((x for x in K if len(x["s"]) > 1), key=lambda x: -M.agirlik(x, now))[:8]
    not_ = "Ülkenin adı geçen ekonomi haberleri, son 14 gün. " + ("Terminalin biriktirdiği akışlar." if "Google Haberler" in news.kapali() else "Google Haberler ve terminalin biriktirdiği akışlar.")
    sol = [_blok("Öne çıkanlar", one, 8, days=False, note="Aynı olayı yazan kaynak sayısına göre; eskidikçe geriye düşer. Saat, olayın ilk yazıldığı andır.") if one else None,
           _blok("Haberler", [x for x in K if not any(x is y for y in one)], 80, empty="Bu sözcükle haber yok" if s else "Son 14 günde haber bulunamadı", note=not_)]
    d, sn = yurtdisi.snap(b.id)
    top = sorted((k for k, x in sn.items() if x.get("mcap_s")), key=lambda k: -sn[k]["mcap_s"])[:12]
    pre = "US:" if b.id == "US" else "INT:"
    ix, S = inst.get(b.idx) if b.idx else None, None
    sag: List[dict] = []
    if ix:
        S = _seyir(c, ix, b)
        for x in K:
            x["i"] = S.gun(x["ts"], x["st"], x["t"]) if S else None
        N = _nedenler(ix, S, K, {}, b)
        st = _sert_gunler(S, *N) if any(h for _, h in N[0].values()) else None
        sag = _grafik(ix, S, K) + ([st] if st else [])
    if top:
        sag.append(U.table("Büyük şirketlerin haberleri", [U.col("k", "Kod", "sym"), U.col("n", "Şirket"), U.col("p", "Son gün", "pct")], [{"k": U.cell(k, sym=pre + k, cmd=f"{pre}{k} N"), "n": sn[k].get("name") or k, "p": sn[k].get("pct")} for k in top], nosort=True, search=False, csv=False,
                           note=f"Piyasa değerine göre ilk 12; satıra basınca şirketin haberleri açılır. Fiyatlar {tr.day(d)}."))
    ust = [x for x in (_eksik(), _ulke_cumlesi(b, K, ix, S) if ix and not s else None) if x]
    return ust + [U.row({"t": "stack", "blocks": [x for x in sol if x]}, {"t": "stack", "blocks": sag}, w=(3, 2)) if sag else {"t": "stack", "blocks": [x for x in sol if x]}]


def _ulke_cumlesi(b: borsa.Borsa, K: Sequence[dict], ix: dict, S: Optional[M.Seyir]) -> Optional[dict]:
    """Ekranın ilk cümlesi: ülke üzerine iki haftada kaç olay yazıldı, en yaygını hangisi, borsası bu sürede ne yaptı"""
    if not K:
        return None
    a = max(K, key=lambda x: (len(x["s"]), x["son"]))
    o: List[Any] = [f"{b.country}: son 14 günde {len(K)} ayrı olay."]
    if len(a["s"]) > 1:
        o += [" ", f"En yaygını {len(a['s'])} kaynakta: ", {"url": a["u"], "l": dil.Ham(a["t"])}, "."]
    i = bisect_right(S.d, ago(days=14)) - 1 if S else -1
    f = S.fark(i, len(S.d) - 1) if S and i >= 0 else None
    if f is not None:
        o += [" ", f"{kiyas.short(ix['sym'])} bu sürede {tr.pct(f, 1, sign=True)}."]
    return U.note(o, "")

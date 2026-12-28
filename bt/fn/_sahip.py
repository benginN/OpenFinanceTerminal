"""Kim alıyor, kim satıyor, kim düşeceğine oynuyor: ICR, ORT ve ACS'nin Borsa İstanbul dışındaki hâli. BIST'inkiler bildirim.py ve hisse.py'dedir."""
from __future__ import annotations

from bisect import bisect_right
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import cal, req, tr
from ..core.errors import FetchError, NoData, Slow, UserError
from ..model import aciga as K, avrupa as Y, bars, borsa, edgar, ev, f13, iceriden as I, inst, stats, unluler as M, yurtdisi
from . import ui as U
from ._ortak import ago, price_chart
from ._sec import kapi

d_ = I.dolar
DONEM = [("90", "3 ay"), ("180", "6 ay"), ("365", "1 yıl")]


def yabanci(c) -> bool:
    return bool(c.r) and c.r["kind"] in inst.FOREIGN


def aralik(a: int, b: int) -> str:
    return tr.day(a, False) if a == b else f"{tr.day(a, a // 10000 != b // 10000)} – {tr.day(b, False)}"


# --- ICR: yöneticilerin alış ve satışı ----------------------------------------------------------------------------------
def yogun(V: Sequence[I.Deger], gun: int = 45) -> Optional[Tuple[int, int, int, float]]:
    """En çok yöneticinin aldığı 45 gün: (ilk, son, kişi, tutar); en az üç kişi yoksa None"""
    q = sorted((v for v in V if v.x.k == "P" and v.x.yon), key=lambda v: v.x.d)
    best = None
    for i, a in enumerate(q):
        z = [v for v in q[i:] if (tr.to_date(v.x.d) - tr.to_date(a.x.d)).days <= gun]
        n, t = len({v.x.kc for v in z}), sum(v.t or 0 for v in z)
        if n >= 3 and (not best or (n, t) > (best[2], best[3])):
            best = (a.x.d, z[-1].x.d, n, t)
    return best


def _oklar(V: Sequence[I.Deger], birim: str = "$") -> List[tuple]:
    """Fiyatın üstünde ▲ alış, ▼ satış: aynı günün aynı yönlü işlemleri tek ok; en büyük 60'ı"""
    g: Dict[tuple, list] = {}
    for v in V:
        if v.x.k in ("P", "S") and v.kap:
            g.setdefault((v.x.d, v.x.k), []).append(v)
    if not g:
        return []
    top = max(sum(v.t or 0 for v in xs) for xs in g.values()) or 1
    out = []
    for (d, k), xs in sorted(g.items(), key=lambda q: -sum(v.t or 0 for v in q[1]))[:60]:
        t, n = sum(v.t or 0 for v in xs), len({v.x.kc for v in xs})
        kim = dil.Ham(xs[0].x.kim) if n == 1 else f"{n} kişi"
        out.append((d, xs[0].kap, "up" if k == "P" else "down", f"{kim}: {d_(t, birim)} alış" if k == "P" else f"{kim}: {d_(t, birim)} satış", round((t / top) ** 0.5, 2)))
    return sorted(out)


def icr_abd(c) -> list:
    """Kaynak, şirket yöneticilerinin ve %10'dan büyük ortakların iki iş günü içinde SEC'e verdiği bildirimlerdir. Alış, borsadan kendi parasıyla alıştır; şirketin verdiği hisse, opsiyon kullanımı ve vergi kesintisi alış ya da satış sayılmaz."""
    p = c.opt("p", "Dönem", DONEM, "90")
    c.title = "Yöneticiler alıyor mu, satıyor mu?"
    try:
        D = I.oku(c.sym)
    except Slow:
        raise
    except FetchError as e:
        return kapi(e, "Yöneticilerin alış ve satışları")
    if D is None:
        raise NoData(f"{c.code} için SEC'e verilmiş yönetici bildirimi yok", "Şirket ABD'nin sermaye piyasası kurumuna bildirim vermiyor.")
    out: List[Any] = []
    if D.hata and not D.okunan:
        return kapi(D.hata, "Yöneticilerin alış ve satışları")
    c.src("SEC", D.x[0].f if D.x else None, "", f"{D.okunan}/{D.n} bildirim okundu" if D.n else "")
    if 0 < D.okunan < D.n:
        c.warn(f"Son bir yılın {D.n} bildiriminden {D.okunan} tanesi okundu; gerisi arkada geliyor, sayılar o zamana kadar eksiktir." if req.busy(f"f4:{D.s.cik}") else f"Son bir yılın {D.n} bildiriminden {D.okunan} tanesi okundu; gerisi şu an alınamadı.")
    if D.hepsi > D.n:
        c.warn(f"Son bir yılda {D.hepsi} bildirim var; en yeni {D.n} tanesi okunur.")
    if not D.okunan and D.n:
        return [U.note(f"Son bir yılda yöneticilerden {D.n} bildirim var; şimdi okunuyor. İlk sonuçlar birkaç saniye içinde gelir.")]
    if not D.x:
        return [U.note("Son bir yılda bu şirketin yöneticilerinden bildirim yok. ABD'de bütün piyasa için: `ICR m=US`")]
    V = I.degerle(c.sym, D.x)
    gun = int(p)
    a = ago(days=gun)
    s, y, o = I.say(V, a), I.say(V, ago(days=365)), I.say(V, a, yon=False)
    soz, ton = I.cumle(V, gun, I.yer(D.s.cik))
    out.append(U.note(" ".join(soz), {"good": "good", "bad": "bad"}.get(ton, "info")))
    z = yogun(V)
    px = (c.quote() or {}).get("px")
    son = next((v for v in V if v.x.k == "P" and v.x.yon), None)
    tiles: List[Optional[tuple]] = [
        ("Alan yönetici", s.alan, "int", d_(s.al) if s.alan else "kimse almadı", "str", "Yönetici ya da kurul üyesi olup borsadan kendi parasıyla alanlar"),
        ("Satan yönetici", s.satan, "int", d_(s.sat) if s.satan else "kimse satmadı", "str", "Borsada satanlar; vergi için kesilen hisseler sayılmaz"),
        ("Önceden planlı satış", s.plan / s.sat * 100 if s.sat else None, "pc", "satışların içinde", "str", "Aylar önce verilen talimatla kendiliğinden yapılan satış (ABD kuralı 10b5-1). Yöneticinin bugünkü görüşünü göstermez") if s.sat else None,
        ("En yoğun alış", f"{z[2]} yönetici", "str", aralik(z[0], z[1]), "str", "Son bir yılda en çok yöneticinin aldığı 45 gün") if z else
        ("Son alış", tr.day(son.x.d), "str", dil.Ham(son.x.kim), "str", "Bir yöneticinin borsadan son alışı") if son else None]
    if z:
        d, k = zip(*[(v.x.d, v.simdi) for v in V if v.x.k == "P" and v.x.yon and z[0] <= v.x.d <= z[1] and v.simdi is not None]) if any(v.simdi is not None for v in V) else ((), ())
        if k:
            tiles.append(("O alışlardan beri", stats.median(list(k)), "pct", "hissenin getirisi", "str", "Alış günlerinin kapanışından son kapanışa; alışların ortancası, temettü hariç"))
    if o.alan or o.satan:
        tiles.append(("Büyük ortaklar", (o.al - o.sat), "big", "net alış, $", "str", "Hissenin %10'undan çoğuna sahip olup yönetici olmayanlar: fonlar, ana şirketler"))
    out.append(U.tiles(tiles))
    ok = _oklar(V)
    try:
        ch = price_chart(c.sym, "Fiyat ve yöneticilerin işlemleri", 5, 366, h=250, imler=ok, ek="Yeşil ok alış, kırmızı ok satış; büyük ok daha büyük tutar." if ok else "")
        if ch["series"]:
            out.append(ch)
    except (FetchError, UserError):
        pass
    g: Dict[int, List[I.Deger]] = {}
    for v in V:
        if v.x.k in ("P", "S"):
            g.setdefault(v.x.kc, []).append(v)
    if g:
        rows = []
        for xs in g.values():
            w, al, sat = xs[0].x, sum(v.t or 0 for v in xs if v.x.k == "P"), sum(v.t or 0 for v in xs if v.x.k == "S")
            q, kal = -sum(v.x.q for v in xs if v.x.k == "S"), next((v.x.kalan for v in xs if not v.x.dol and v.x.kalan is not None), None)
            rows.append({"who": U.cell(dil.Ham(w.kim), dil.Ham(w.unvan) if w.unvan else ""), "role": I.gorev(w.bag, w.unvan), "al": al or None, "sat": U.cell(sat or None, c="down" if sat else ""), "pl": sum(v.t or 0 for v in xs if v.x.k == "S" and v.x.plan) / sat * 100 if sat else None,
                         "kal": kal, "or": q / (q + kal) * 100 if q and kal is not None and q + kal > 0 else None, "n": len({(v.x.no, v.x.d) for v in xs}), "d": w.d, "net": al - sat})
        out.append(U.table("Kim ne yaptı, son bir yıl", [U.col("who", "Ad", w="wide"), U.col("role", "Görevi"), U.col("al", "Aldı, $", "big"), U.col("sat", "Sattı, $", "big"), U.col("pl", "Planlı satış", "pc", dec=0, tip="Satışlarının önceden verilmiş talimatla yapılan bölümü"), U.col("kal", "Elinde kalan hisse", "big", tip="Son bildirimde kendi adına görünen hisse; eşi ya da vakfı üzerinden daha fazlası olabilir"),
                                                          U.col("or", "Elindekinin satılanı", "pc", dec=0, tip="Bir yılda sattığı ÷ sattığı ve elinde kalan toplamı; yıl içinde şirketten aldıkları da paydadadır"), U.col("n", "İşlem", "int"), U.col("d", "Son işlem", "date")], sorted(rows, key=lambda q: (q["net"] <= 0, -abs(q["net"]))), nosort=True, search=False, limit=25, note="Üstte net alanlar, altta net satanlar."))
        out.append(U.table("Alış ve satışlar", _SUTUN, [_satir(D.s.cik, v) for v in V if v.x.k in ("P", "S")], sort=["d", -1], limit=30, search=False, note="Satırın sonundaki bağlantı bildirimin kendisini açar."))
    oteki = [v for v in V if v.x.k not in ("P", "S")]
    if oteki:
        out.append(U.table("Alış ya da satış sayılmayanlar", [U.col("d", "Gün", "date", al="l"), U.col("who", "Ad", w="wide"), U.col("role", "Görevi"), U.col("k", "Ne oldu"), U.col("q", "Hisse", "big"), U.col("p", "Fiyat", "n2"), U.col("kal", "Elinde kalan", "big"), U.col("b", "Bildirim")],
                           [{"d": v.x.d, "who": U.cell(dil.Ham(v.x.kim), dil.Ham(v.x.unvan) if v.x.unvan else ""), "role": I.gorev(v.x.bag, v.x.unvan), "k": I.KODLAR.get(v.x.k, "Başka işlem"), "q": v.x.q, "p": v.x.p, "kal": v.x.kalan, "b": U.cell("SEC", url=edgar.ozet_adres(D.s.cik, v.x.no))} for v in oteki], sort=["d", -1], limit=8, search=False, nosort=False,
                           note="Bunlar ücretin parçası ya da vergi işlemidir: yönetici borsaya gidip karar vermemiştir. Hak kullandı: şirketin verdiği opsiyon ya da pay hakkı hisseye döndü."))
    out.append(U.note("Yöneticinin kendi cebinden alması, satmasından daha çok şey söyler: satmanın vergi, ev, çeşitlendirme gibi çok nedeni olur. Yine de öngörü değildir; yönetici de yanılır. ABD'de birden çok yöneticinin aldığı şirketler: `ICR m=US`"))
    return out


_SUTUN = [U.col("d", "Gün", "date", al="l"), U.col("who", "Ad", w="wide"), U.col("role", "Görevi"), U.col("k", "İşlem"), U.col("q", "Hisse", "big"), U.col("p", "Fiyat", "n2", tip="Bildirimdeki fiyat; birkaç parçada yapıldıysa ortalaması"), U.col("t", "Tutar, $", "big"), U.col("or", "Elindekine oranı", "pc", tip="İşlem ÷ işlemden önce aynı hesapta duran hisse"),
          U.col("now", "O günden beri", "pct", tip="O günün kapanışından son kapanışa hissenin getirisi, temettü hariç"), U.col("pl", "Planlı mı", tip="Aylar önce verilmiş otomatik talimatla mı yapıldı"), U.col("b", "Bildirim")]


def _satir(cik: int, v: I.Deger) -> dict:
    x = v.x
    once = x.kalan - x.q if x.kalan is not None else None
    n = " ".join(q for q in (dil.Ham(x.unvan) if x.unvan else "", "Eşi, vakfı ya da şirketi üzerinden." if x.dol else "", f"Aynı bildirimi {x.ek} kişi daha verdi." if x.ek else "") if q)
    return {"d": x.d, "who": U.cell(dil.Ham(x.kim), n), "role": I.gorev(x.bag, x.unvan), "k": U.cell(I.KODLAR[x.k], c="up" if x.k == "P" else "down"), "q": abs(x.q), "p": x.p, "t": U.cell(v.t, "" if v.t is not None else "Bildirimdeki fiyat o günkü borsa fiyatıyla tutmuyor; toplama katılmadı"),
            "or": abs(x.q) / once * 100 if once and once > 0 and abs(x.q) / once <= 5 else None, "now": v.simdi, "pl": "evet" if x.plan else "", "b": U.cell("SEC", url=edgar.ozet_adres(cik, x.no))}


def icr_avrupa(c) -> list:
    """Almanya'da BaFin'e, İsveç'te Finansinspektionen'e üç iş günü içinde verilen yönetici bildirimleri. Alış ve satış yalnız borsadaki ya da o günün borsa fiyatına yakın işlemlerdir; ücret olarak verilen, hak kullanımı ve hediye sayılmaz."""
    p = c.opt("p", "Dönem", DONEM, "90")
    c.title = "Yöneticiler alıyor mu, satıyor mu?"
    try:
        k = Y.yonetici(c.r)
    except Slow:
        raise
    except FetchError as e:
        raise NoData("Yöneticilerin alış ve satışları şu an alınamadı", f"{e}. Biraz sonra yeniden dene.")
    assert k
    c.src(k.meta["source"], k.V[0].x.f if k.V else None, "", "", k.meta.get("fetched"))
    if not k.V:
        return [U.note(f"Son bir yılda bu şirketin yöneticilerinden {borsa.need(k.u).country} kurumuna bildirim yok.")]
    gun, br = int(p), k.birim
    s, y = I.say(k.V, ago(days=gun), yon=False), I.say(k.V, ago(days=365))
    s0 = I.say(k.V, ago(days=gun))
    soz, ton = I.cumle(k.V, gun, None, br)
    if s.al and s.sat:
        soz.append(f"Yakınları ve yönettikleri şirketler {d_(s.al, br)} aldı, {d_(s.sat, br)} sattı.")
    elif s.al:
        soz.append(f"Yakınları ve yönettikleri şirketler {d_(s.al, br)} değerinde hisse aldı.")
    elif s.sat:
        soz.append(f"Yakınları ve yönettikleri şirketler {d_(s.sat, br)} değerinde hisse sattı.")
    out: List[Any] = [U.note(" ".join(soz), {"good": "good", "bad": "bad"}.get(ton, "info"))]
    son = next((v for v in k.V if v.x.k == "P"), None)
    out.append(U.tiles([("Alan yönetici", s0.alan, "int", d_(s0.al, br) if s0.alan else "kimse almadı", "str", "Borsadan kendi parasıyla alan yönetim ve kurul üyeleri"), ("Satan yönetici", s0.satan, "int", d_(s0.sat, br) if s0.satan else "kimse satmadı", "str"), ("Bir yılda alan", y.alan, "int", d_(y.al, br) if y.alan else "kimse almadı", "str"),
                        ("Yakınları ve şirketleri", s.al - s.sat, "big", f"net alış, {br}", "str", "Yöneticilerin eşi, çocuğu ya da yönettiği şirketler") if s.al or s.sat else None, ("Son alış", tr.day(son.x.d), "str", dil.Ham(son.x.kim), "str") if son else None]))
    ok = _oklar(k.V, br)
    try:
        ch = price_chart(K.asil(c.r)["sym"], "Fiyat ve yöneticilerin işlemleri", 5, 366, h=250, imler=ok, ek="Yeşil ok alış, kırmızı ok satış; büyük ok daha büyük tutar." if ok else "")
        if ch["series"]:
            out.append(ch)
    except (FetchError, UserError):
        pass
    ad = {"P": "Alış", "S": "Satış"}
    satir = lambda v: {"d": v.x.d, "who": dil.Ham(v.x.kim), "role": v.x.unvan, "k": U.cell(ad.get(v.x.k, "Başka işlem"), c={"P": "up", "S": "down"}.get(v.x.k, "")), "q": abs(v.x.q) or None, "p": v.x.p, "t": v.t, "now": v.simdi if v.x.k != "D" else None}
    cols = [U.col("d", "Gün", "date", al="l"), U.col("who", "Ad", w="wide"), U.col("role", "Görevi"), U.col("k", "İşlem"), U.col("q", "Hisse", "big"), U.col("p", "Fiyat", "n2"), U.col("t", f"Tutar, {br}", "big"), U.col("now", "O günden beri", "pct", tip="O günün kapanışından son kapanışa hissenin getirisi, temettü hariç")]
    xs, oteki = [v for v in k.V if v.x.k in ad], [v for v in k.V if v.x.k not in ad]
    if xs:
        out.append(U.table("Alış ve satışlar", cols, [satir(v) for v in xs], sort=["d", -1], limit=30, search=False, note="Bir günün değişik piyasalardaki alışları tek satırda toplanır; fiyat onların ortalamasıdır."))
    if oteki:
        out.append(U.table("Alış ya da satış sayılmayanlar", [x for x in cols if x["id"] != "now"], [satir(v) for v in oteki], sort=["d", -1], limit=8, search=False, note="Şirketin verdiği hisse, pay planı, hak kullanımı, hediye ya da borsa dışı devir: yönetici borsaya gidip karar vermemiştir."))
    out.append(U.table("Resmî kayıt", [U.col("ad", "Ne", w="wide"), U.col("b", "Bağlantı")], [{"ad": "Yönetici işlemleri" if k.u == "SE" else "Yönetici işlemleri (Directors' Dealings)", "b": U.cell(k.meta["source"], url=Y.A.SITE[k.u])}], search=False, csv=False, nosort=True))
    out.append(U.note("Yöneticinin kendi cebinden alması, satmasından daha çok şey söyler: satmanın vergi, ev, çeşitlendirme gibi çok nedeni olur. Yine de öngörü değildir; yönetici de yanılır." + (" Almanya geneli: `ICR m=DE`" if k.u == "DE" else "")))
    return out


def icr_almanya(c) -> list:
    """Bütün Almanya: BaFin'in son birkaç haftalık yönetici bildirimleri, şirket şirket"""
    xs, m = Y.son_haftalar()
    c.title = "Almanya'da yöneticilerin aldığı hisseler"
    c.src("BaFin", max((x[1] for x in xs), default=0) or None, "", "", m.get("fetched"))
    g: Dict[str, List[list]] = {}
    for x in xs:
        if x[6] != "D" and x[11]:
            g.setdefault(x[2], []).append(x)
    H, (_, sn) = K.hisseler(list(g)), yurtdisi.snap("DE")
    rows = []
    for i, v in g.items():
        al, sat, r = [x for x in v if x[6] == "P"], [x for x in v if x[6] == "S"], H.get(i)
        t = {}
        for x in al:
            t[x[4]] = t.get(x[4], 0) + (x[9] or 0)
        en = max(t, key=lambda q: t[q]) if t else None
        s = sn.get(r["code"]) or {} if r else {}
        rows.append({"kod": U.cell(r["code"], sym=r["sym"]) if r else None, "ad": dil.Ham(r["name"] if r else v[0][3]), "n": len(t) or None, "al": sum(t.values()) or None, "sat": sum(x[9] or 0 for x in sat) or None, "ns": len({x[4] for x in sat}) or None, "en": dil.Ham(Y._ad(en)) if en else None, "d": max(x[0] for x in v), "m1": s.get("m1"), "mcap": s.get("mcap"), "_cmd": f"{r['sym'].partition(':')[2]} ICR" if r else None})
    rows.sort(key=lambda q: (-(q["n"] or 0), -(q["al"] or 0)))
    a, s = [q for q in rows if q["n"]], [q for q in rows if q["ns"]]
    out: List[Any] = []
    if a:
        out.append(U.note(f"{tr.day(min(x[0] for x in xs), False)} gününden beri Almanya'da {len(a)} şirketin yöneticileri ya da yakınları borsadan hisse aldı, {len(s)} şirketinkiler sattı. En kalabalık alış {a[0]['ad']}: {a[0]['n']} kişi, {d_(a[0]['al'], '€')}."))
    out.append(U.table("Yöneticileri alan ve satan şirketler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("n", "Alan", "int", tip="Alan yönetici, kurul üyesi ya da yakını"), U.col("al", "Aldıkları, €", "big"), U.col("en", "En çok alan", w="wide"), U.col("ns", "Satan", "int"), U.col("sat", "Sattıkları, €", "big"), U.col("m1", "Hisse, 1 ay", "pct"), U.col("mcap", "Piyasa değeri", "big"), U.col("d", "Son işlem", "date")], rows, nosort=True, limit=60, note="Satıra tıklayınca hissenin son bir yılı açılır. BaFin bu listede yalnız son birkaç haftayı verir; borsa dışı devirler sayılmaz."))
    return out


def icr_piyasa(c) -> list:
    """Bütün ABD: kurumun üç ayda bir yayımladığı toplu dosyadan. Yalnız borsadan alış ve satış; halka arzdan ve şirket planından toplu alımlar elenir."""
    g = c.opt("g", "Göster", [("k", "Birlikte alanlar"), ("a", "Büyük alışlar"), ("o", "Büyük ortaklar"), ("s", "Büyük satışlar")], "k")
    c.title = "Yöneticilerin aldığı hisseler"
    try:
        v, m = I.toplu()
    except Slow:
        raise
    except FetchError as e:
        return kapi(e, "ABD'deki yöneticilerin işlemleri")
    a, z = I.donem(v["q"])
    c.src("SEC", z, "", "üç aylık toplu dosya", m.get("fetched"))
    c.sub = I.ceyrek(v["q"])
    _, sn = yurtdisi.snap("US")
    link = lambda k: {"kod": k, "_cmd": f"US:{k} ICR"} if k else {"kod": ""}
    son = f"Yalnız ABD borsalarında işlem gören hisseler. SEC bu dosyayı üç ayda bir yayımlar; en yenisi {I.ceyrek(v['q'])}. Daha yeni işlemler için hisseye tıkla: tek hissenin ekranı günlük bildirimleri okur."
    if g != "k":
        k = {"a": ("P", False, 1e6), "o": ("P", True, 1e7), "s": ("S", False, 1e7)}[g]
        xs = I.buyukler(v["x"], *k)
        rows = [dict(link(x[0]), ad=dil.Ham((sn.get(x[0]) or {}).get("name") or K.fon_adi(x[1])), who=dil.Ham(x[3]), role=x[4], t=x[5], p=x[5] / x[6], now=I.sonra(x[0], x[7], x[8]), gun=aralik(x[7], x[8]), pl=x[9]) for x in xs]
        n = sum(1 for x in xs if x[9] < 50)
        bas = {"a": f"{I.ceyrek(v['q'])} döneminde {len(xs)} yönetici tek başına bir milyon dolardan çok hisse aldı.", "o": f"{I.ceyrek(v['q'])} döneminde {len(xs)} büyük ortak on milyon dolardan çok hisse aldı.", "s": f"{I.ceyrek(v['q'])} döneminde {len(xs)} yönetici on milyon dolardan çok hisse sattı; {n} tanesinin satışı çoğunlukla plansızdı."}[g]
        cols = [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("who", "Kim", w="wide"), U.col("role", "Görevi"), U.col("t", "Tutar, $", "big"), U.col("p", "Ort. fiyat", "n2"), U.col("now", "O günden beri", "pct", tip="İşlem günlerinin ortalama kapanışından son kapanışa, temettü hariç"), U.col("pl", "Planlı", "pc", dec=0, tip="Önceden verilmiş talimatla yapılan bölüm"), U.col("gun", "Günler", al="r")]
        return [U.note(bas), U.table({"a": "Büyük alışlar", "o": "Büyük ortakların alışları", "s": "Büyük satışlar"}[g], cols, rows, sort=["t", -1], limit=60, note=son)]
    ks, elenen = I.kumeler(v)
    rows = []
    for q in ks:
        x = sn.get(q.kod) or {}
        rows.append(dict(link(q.kod), ad=dil.Ham(x.get("name") or K.fon_adi(q.ad)), sector=x.get("sector"), n=q.kisi, t=q.tutar, kim=U.cell(dil.Ham(q.kim[0][0]), " · ".join(f"{dil.Ham(w[0])}, {w[1]}: {d_(w[2])}" for w in q.kim[:12])), role=q.kim[0][1], p=q.fiyat, now=I.sonra(q.kod, q.ilk, q.son), sat=q.sat or None, gun=aralik(q.ilk, q.son)))
    out: List[Any] = []
    r = [q["now"] for q in rows if q["now"] is not None]
    if ks:
        b = [f"{I.ceyrek(v['q'])} döneminde {len(ks)} şirkette en az üç yönetici borsaya gidip kendi parasıyla hisse aldı. En kalabalığı {ks[0].kod or dil.Ham(ks[0].ad)}: {ks[0].kisi} yönetici, {d_(ks[0].tutar)}."]
        orta = stats.median(r) if len(r) >= 10 else None
        e = _endeks(a, z)
        if orta is not None:
            b.append(f"Bu hisselerin ortancası o alışlardan bugüne {tr.pct(orta, 1, True)}; aynı sürede S&P 500 {tr.pct(e, 1, True)}." if e is not None else f"Bu hisselerin ortancası o alışlardan bugüne {tr.pct(orta, 1, True)}.")
        out.append(U.note(" ".join(b)))
    out.append(U.table("Birlikte alanlar", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("n", "Alan yönetici", "int"), U.col("t", "Aldıkları, $", "big"), U.col("kim", "En çok alan", w="wide"), U.col("role", "Görevi"), U.col("p", "Ort. alış fiyatı", "n2"),
                                            U.col("now", "O günden beri", "pct", tip="Alış günlerinin ortalama kapanışından son kapanışa, temettü hariç"), U.col("sat", "Satılan, $", "big", tip="Aynı şirketin yöneticilerinin bu dönemdeki satışları"), U.col("gun", "Günler", al="r")], rows, sort=["n", -1], limit=70,
                       note=f"Kişi başına en az 25 bin dolar. İşlemlerinin çoğu aynı gün aynı fiyattan olan {elenen} şirket elendi: halka arzdan, temettüyle ya da şirketin planından toplu alımda kimse borsaya gidip karar vermemiştir. {son}"))
    return out


def _endeks(a: int, z: int) -> Optional[float]:
    """S&P 500'ün dönem ortalamasından bugüne getirisi, %"""
    h = bars.hist("W:SPX", a, fresh=False) if inst.get("W:SPX") else None
    q = [c for d, c in zip(h["d"], h["c"]) if c and a <= d <= z] if h else []
    return (h["c"][-1] / (sum(q) / len(q)) - 1) * 100 if h and len(q) > 20 else None


def piyasa(c, ulkeler: Sequence[str] = ("TR", "US")) -> str:
    """Sembolsüz ekranda hangi ülke: seçilen ya da komutta yazılan (ICR ABD, ACS FRANSA), BIST evreni yazıldıysa Türkiye, yoksa kullanıcının ülkesi (listede yoksa ABD)."""
    bs = [borsa.need(u) for u in ulkeler]
    if not c.p.get("m"):
        w = c.args
        for n in (2, 1):
            i = next((i for i in range(len(w) - n + 1) if (borsa.named(" ".join(w[i:i + n])) or bs[0]).id in ulkeler and borsa.named(" ".join(w[i:i + n]))), None)
            if i is not None:
                c.p["m"] = borsa.named(" ".join(w[i:i + n])).id               # type: ignore[union-attr]
                del w[i:i + n]
                break
    e = "TR" if c.p.get("u") or any(tr.fold(x).startswith(("xu0", "xu1", "bist")) for x in c.args) else ev.ev().id
    return c.opt("m", "Ülke", [(b.id, b.country) for b in bs], e if e in ulkeler else "US")


def icr_var(r: dict) -> bool:
    """ICR bu hissede çalışır mı?"""
    return r["kind"] == "EQ" or r.get("grp") not in inst.FUNDS and bool(Y.ulkesi(r) or edgar.cik(r["sym"]))


ICR_ULKE = ("TR", "US", "DE")


def icr(c):
    """Yabancı hissede yönetici işlemleri"""
    if c.r.get("grp") in inst.FUNDS:
        raise NoData(f"{c.code} bir borsa fonu: hisse alıp satan yöneticisi yoktur", "Yönetici işlemleri şirketlerde olur. Fonu tanımak için: `" + c.code + " ETFS`, onu tutan ünlü yatırımcılar: `" + c.code + " ORT`")
    if Y.ulkesi(c.r):
        return icr_avrupa(c)
    if edgar.cik(c.sym):
        return icr_abd(c)
    b = borsa.of(c.r)
    raise NoData(f"{b.country if b else c.code}: yöneticilerin alış ve satışlarını açık veren bir kaynak yok", "Bu bilgi ABD, Almanya, İsveç ve Borsa İstanbul hisselerinde var: `ICR m=US`, `ICR m=DE`, `ICR`.")


# --- ORT: ünlü yatırımcıların portföyleri --------------------------------------------------------------------------------
GEC = "Kurumlar çeyrek sonundaki hisselerini 45 gün içinde bildirir: gördüğün en az birkaç haftalık bir fotoğraftır. Yalnız ABD'de işlem gören hisseler ve opsiyonlar vardır; nakit, yabancı borsalardaki hisse, tahvil ve düşüşe oynanan pozisyon görünmez."


def ne(x: M.Kalem) -> dict:
    """Son çeyrekte ne yaptı: hücre"""
    k = x.ne
    if k == "yeni":
        return U.cell("yeni aldı", "Önceki çeyreğin listesinde yoktu", "up")
    if k == "cikti":
        return U.cell("çıktı", "Önceki çeyreğin listesinde vardı, bu çeyrekte yok", "down")
    if k == "?":
        return U.cell("", "Önceki çeyreğin bildirimi elde yok")
    if k == "ayni":
        return U.cell("değişmedi")
    return U.cell(tr.pct(x.fark, 1 if abs(x.fark or 0) < 100 else 0, True), "Elindeki hisse sayısının değişimi", "up" if k == "artti" else "down")


def _kalan(n: int, N: int, hata: Optional[FetchError], c) -> None:
    if n < N:
        c.warn(f"{N} yatırımcıdan {n} tanesinin portföyü elde; gerisi arkada geliyor." if req.busy("unluler") else f"{N} yatırımcıdan {n} tanesinin portföyü elde; gerisi şu an alınamadı.")


def _bekle(hata: Optional[FetchError]) -> list:
    if hata:
        return kapi(hata, "Ünlü yatırımcıların portföyleri")
    return [U.note("Ünlü yatırımcıların portföyleri okunuyor. İlk sonuçlar birkaç saniye içinde gelir; hepsi bir dakika sürer ve üç ay elde kalır." if req.busy("unluler") else "Ünlü yatırımcıların portföyleri daha okunmadı.")]


def ort_abd(c, kod: str) -> list:
    """Kaynak, 100 milyon dolardan çok ABD hissesi yöneten kurumların üç ayda bir SEC'e verdiği listelerdir (13F). Burada adı bilinen yatırımcılar vardır."""
    c.title = "Bu hisseyi kim tutuyor?"
    n, N, hata = M.hazirla()
    ps = M.hepsi()
    if not ps:
        return _bekle(hata)
    _kalan(n, N, hata, c)
    d = max(p.d for p in ps)
    c.src("SEC", d, "", "13F")
    T = M.tutanlar(kod)
    pay = K.pay(kod)
    soz, ton = M.cumle(kod, T, len(ps), d)
    out: List[Any] = [U.note(" ".join(soz), {"good": "good", "bad": "bad"}.get(ton, "info"))]
    tut = [(p, x) for p, x in T if x.q and not x.ops]
    if tut:
        q = sum(M.bugunku(x, p.d) for p, x in tut)
        out.append(U.tiles([("Tutan ünlü yatırımcı", f"{len(tut)} / {len(ps)}", "str", f"{tr.day(d)}", "str"), ("Toplam değeri", sum(x.t for _, x in tut), "big", "çeyrek sonunda, $", "str"), ("Şirketteki payları", q / pay * 100 if pay else None, "pc", "hepsi birlikte", "str", "Tuttukları hisse ÷ şirketin bütün hisseleri (piyasa değeri ÷ fiyat)"),
                            ("Alan", sum(1 for _, x in T if not x.ops and x.ne in ("yeni", "artti")), "int", "yeni alan ya da artıran", "str", "Son çeyrekte elindeki hisse sayısı binde beşten çok artanlar"), ("Satan", sum(1 for _, x in T if not x.ops and x.ne in ("azaldi", "cikti")), "int", "azaltan ya da çıkan", "str", "Son çeyrekte elindeki hisse sayısı binde beşten çok azalanlar"),
                            ("Çeyrek sonundan beri", tut[0][1].now, "pct", "hissenin getirisi", "str", "Bildirimdeki günden son kapanışa, temettü hariç") if tut[0][1].now is not None else None]))
    if T:
        out.append(U.table("Ünlü yatırımcılar", [U.col("ad", "Yatırımcı", w="wide"), U.col("kisi", "Adıyla anıldığı kişi"), U.col("ne", "Son çeyrekte"), U.col("t", "Değeri, $", "big"), U.col("w", "Portföyündeki yeri", "pc", tip="Yatırımcının bildirdiği hisselerin toplamına oranı"), U.col("q", "Hisse", "big"), U.col("pay", "Şirketteki payı", "pc", dec=2), U.col("ops", "Tür"), U.col("g", "Bildirim", "date")],
                           [{"ad": U.cell(dil.Ham(p.k.ad), cmd=M.komut(p.k)), "kisi": dil.Ham(p.k.kisi), "ne": ne(x), "t": x.t if x.q else None, "w": x.w if x.q else None, "q": x.q or None, "pay": M.bugunku(x, p.d) / pay * 100 if pay and x.q else None, "ops": {"": "hisse", "P": "satım opsiyonu", "C": "alım opsiyonu"}[x.ops], "g": p.g} for p, x in T], nosort=True, search=False, limit=30,
                           note="Ada tıklayınca bütün portföyü açılır. Satım opsiyonu düşüşten kazandırır ama korunmak için de alınır."))
    out += kurumlar(kod, pay)
    out += icerdekiler(c.sym, pay)
    out.append(U.note(GEC + " Bütün yatırımcılar: `ORT m=US`"))
    return out


def kurumlar(kod: str, pay: Optional[float]) -> list:
    """Bütün kurumlar: SEC'in 100 MB'lık dosyasından elle çıkarılmış özet veri klasöründeyse (bt/arac/sec13f.py)"""
    t = f13.tutan(kod)
    if not t:
        return []
    px = M.ceyrek_sonu(kod, t.d)
    ort = lambda q: q / pay * 100 if pay else None
    b = f"{t.n} kurum {kod} hissesini tutuyordu ({tr.day(t.d)}); en büyüğü {dil.Ham(K.fon_adi(t.top[0][0]))}."
    if pay and t.q <= 1.2 * pay:
        b = f"{t.n} kurum birlikte {kod} hisselerinin {tr.pct(ort(t.q))} kadarını tutuyordu ({tr.day(t.d)}); en büyüğü {dil.Ham(K.fon_adi(t.top[0][0]))}, {tr.pct(ort(t.top[0][1]))}."
    if t.once_n and t.once_q:
        b += f" Bir çeyrek önce {t.once_n} kurumdu; toplam hisseleri {tr.pct((t.q / t.once_q - 1) * 100, 1, True)} değişti."
    return [U.note(b), U.table("En büyük kurumlar", [U.col("ad", "Kurum", w="wide"), U.col("q", "Hisse", "big"), U.col("pay", "Şirketteki payı", "pc", dec=2), U.col("t", "Değeri, $", "big", tip="Hisse sayısı × çeyrek sonu kapanışı")], [{"ad": dil.Ham(K.fon_adi(a)), "q": q, "pay": ort(q), "t": q * px if px else None} for a, q in t.top], nosort=True, limit=15, search=False, note="Endeks fonu yöneten kurumlar (BlackRock, Vanguard, State Street) hisseyi endekste olduğu için tutar; seçim göstermez.")]


def icerdekiler(sym: str, pay: Optional[float]) -> list:
    """Yöneticilerin elindeki hisse: yönetici bildirimleri elde varsa oradan"""
    D = I.elde(sym)
    g: Dict[int, I.Islem] = {}
    for x in D.x if D else ():
        if x.kalan is not None and not x.dol:
            g.setdefault(x.kc, x)
    if not g:
        return [U.note(f"Yöneticilerin elindeki hisse, alışları ve satışları: `{tr_kod(sym)} ICR`")]
    return [U.table("Yöneticilerin elindeki hisse", [U.col("who", "Ad", w="wide"), U.col("role", "Görevi"), U.col("q", "Hisse", "big"), U.col("pay", "Şirketteki payı", "pc", dec=3), U.col("d", "Son bildirim", "date")],
                    [{"who": U.cell(dil.Ham(x.kim), dil.Ham(x.unvan) if x.unvan else ""), "role": I.gorev(x.bag, x.unvan), "q": x.kalan, "pay": x.kalan / pay * 100 if pay else None, "d": x.d} for x in g.values()], sort=["q", -1], limit=12, search=False, note=f"Son bir yılda bildirim verenler, kendi adına tuttukları. Alışları ve satışları: `{tr_kod(sym)} ICR`")]


def tr_kod(sym: str) -> str:
    """Komutta yazılacak ad: US:AAPL → AAPL; başka borsanın koduyla karışan kısaysa sembolün tamamı"""
    k = sym.partition(":")[2]
    r = inst.find(k)
    return k if r and r["sym"] == sym else sym


def _kodlu(x: M.Kalem) -> dict:
    """Portföy satırının hisse hücreleri: bizde kodu varsa bağlantı, yoksa bildirimdeki ad"""
    r = inst.get("US:" + x.kod) if x.kod else None
    return {"kod": U.cell(x.kod, sym="US:" + x.kod) if x.kod else None, "ad": dil.Ham(r["name"] if r else K.fon_adi(x.ad))}


def unlu_ad(x: M.Kalem) -> str:
    return x.kod or dil.Ham(K.fon_adi(x.ad))


def unlu_cumle(P: M.Portfoy) -> List[str]:
    x = P.x
    out = [f"{dil.Ham(P.k.ad)} {tr.day(P.d)} günü {d_(P.t)} değerinde {len(x)} hisse tutuyordu. En büyüğü {unlu_ad(x[0])}, portföyün {tr.pct(x[0].w)} kadarı; ilk beşi birlikte {tr.pct(sum(q.w for q in x[:5]))}."] if len(x) > 5 else [f"{dil.Ham(P.k.ad)} {tr.day(P.d)} günü {d_(P.t)} değerinde {len(x)} hisse tutuyordu. En büyüğü {unlu_ad(x[0])}, portföyün {tr.pct(x[0].w)} kadarı."] if x else [f"{dil.Ham(P.k.ad)} {tr.day(P.d)} günü hisse bildirmedi."]
    if P.once is None:
        return out
    say = {k: sum(1 for q in (*x, *P.cikan) if q.ne == k) for k in ("yeni", "artti", "azaldi", "cikti")}
    if not any(say.values()):
        out.append("Son çeyrekte hiçbir hissede alış ya da satış yapmadı.")
        return out
    y, z = say["yeni"], say["cikti"]
    out.append(f"Son çeyrekte {y} hisseyi yeni aldı, {z} hisseden tamamen çıktı." if y and z else f"Son çeyrekte {y} hisseyi yeni aldı, hiçbirinden tamamen çıkmadı." if y else f"Son çeyrekte yeni hisse almadı, {z} hisseden tamamen çıktı." if z else "Son çeyrekte yeni hisse almadı, hiçbirinden de tamamen çıkmadı.")
    h = sorted(((M.hareket(q), q) for q in (*x, *P.cikan)), key=lambda q: q[0])
    al, sat = h[-1], h[0]
    if al[0] > 0 and sat[0] < 0:
        out.append(f"En büyük alışı {unlu_ad(al[1])} ({d_(al[0])}), en büyük satışı {unlu_ad(sat[1])} ({d_(-sat[0])}).")
    elif al[0] > 0:
        out.append(f"En büyük alışı {unlu_ad(al[1])} ({d_(al[0])}); hiç satmadı.")
    elif sat[0] < 0:
        out.append(f"En büyük satışı {unlu_ad(sat[1])} ({d_(-sat[0])}); hiç almadı.")
    return out


def ort_unlu(c, k: M.Kurum) -> list:
    """Bir yatırımcının SEC'e bildirdiği son portföy ve önceki çeyrekle farkı. Değer = hisse sayısı × çeyrek sonu kapanışı."""
    c.title = "Ünlü yatırımcının portföyü"
    c.sub = f"{dil.Ham(k.ad)} · {dil.Ham(k.kisi)}"
    try:
        P = M.getir(k)
    except Slow:
        raise
    except FetchError as e:
        return kapi(e, "Ünlü yatırımcıların portföyleri")
    if not P:
        raise NoData(f"{k.ad} son çeyrekte hisse bildirmedi", "Öteki yatırımcılar: `ORT m=US`")
    c.src("SEC", P.d, "", f"13F, {tr.day(P.g)} günü verildi")
    if (cal.date() - tr.to_date(P.d)).days > 150:
        c.warn(f"Bu portföy {tr.day(P.d)} gününden; kurum daha yenisini bildirmedi.")
    soz, now = unlu_cumle(P), P.now
    e = _beri(P.d)
    if now is not None:
        soz.append(f"Aynı hisseler o günden bugüne {tr.pct(now, 1, True)}; S&P 500 {tr.pct(e, 1, True)}." if e is not None else f"Aynı hisseler o günden bugüne {tr.pct(now, 1, True)}.")
    out: List[Any] = [U.note(" ".join(soz))]
    say = lambda *ks: sum(1 for q in (*P.x, *P.cikan) if q.ne in ks)
    out.append(U.tiles([("Portföyün değeri, $", P.t, "big", f"önceki çeyrek {d_(P.once)}" if P.once is not None else None, "str", "Hisselerin çeyrek sonundaki değeri; opsiyonlar hariç. Fiyat değişimi, alış ve satış birlikte"), ("Hisse sayısı", len(P.x), "int", f"{say('yeni')} yeni, {say('cikti')} çıkan", "str"),
                        ("İlk beşin payı", sum(q.w for q in P.x[:5]), "pc", "yarısından çoksa az sayıda hisseye yaslanır", "str"), ("Çeyrek sonundan beri", now, "pct", f"S&P 500 {tr.pct(e, 1, True)}" if e is not None else None, "str", "Hiç alıp satmadıysa: bildirilen hisselerin ağırlıklı getirisi, temettü hariç") if now is not None else None,
                        ("Opsiyonlar", sum(q.t for q in P.ops), "big", "bağlı olduğu hisselerin değeri, $", "str", "Ödenen para değil, opsiyonun temsil ettiği hisselerin tutarı") if P.ops else None]))
    h = sorted(((M.hareket(q), q) for q in (*P.x, *P.cikan) if q.ne not in ("?", "ayni")), key=lambda q: -abs(q[0]))[:14]
    ikili = [U.bars("Portföydeki yeri", [unlu_ad(q) for q in P.x[:14]], [{"name": "Portföyün yüzdesi", "v": [round(q.w, 2) for q in P.x[:14]]}], f="pc", horiz=True, labels=True, h=330, cmds=[f"US:{q.kod} DES" if q.kod else None for q in P.x[:14]])] if P.x else []
    if h:
        h.sort(key=lambda q: -q[0])
        ikili.append(U.bars("Son çeyrekte aldıkları ve sattıkları, $", [unlu_ad(q) for _, q in h], [{"name": "Net alış", "v": [round(v) for v, _ in h]}], f="big", horiz=True, sign=True, labels=True, h=330, cmds=[f"US:{q.kod} DES" if q.kod else None for _, q in h], note="Alınan ya da satılan hisse sayısı × çeyrek sonu fiyatı; asıl alış ve satış fiyatı bildirilmez."))
    if ikili:
        out.append(U.row(*ikili))
    _, sn = yurtdisi.snap("US")
    out.append(U.table("Hisseler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("w", "Portföydeki yeri", "pc"), U.col("t", "Değeri, $", "big"), U.col("ne", "Son çeyrekte"), U.col("hr", "Alış ya da satış, $", "big", nm=True), U.col("q", "Hisse", "big"), U.col("pay", "Şirketteki payı", "pc", dec=2), U.col("now", "O günden beri", "pct", tip="Çeyrek sonundan son kapanışa, temettü hariç")],
                       [dict(_kodlu(x), sector=(sn.get(x.kod) or {}).get("sector"), w=x.w, t=x.t, ne=ne(x), hr=M.hareket(x) or None, q=x.q, pay=M.bugunku(x, P.d) / py * 100 if py else None, now=x.now) for x in P.x for py in [K.pay(x.kod) if x.kod else None]], sort=["w", -1], limit=40, note="Satıra tıklayınca hisse açılır; o hisseyi başka hangi ünlünün tuttuğu hissenin ORT ekranında."))
    if P.cikan:
        out.append(U.table("Tamamen çıktıkları", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("t", "Önceki çeyrekteki değeri, $", "big"), U.col("now", "O günden beri", "pct", tip="Bu çeyreğin sonundan son kapanışa, temettü hariç")], [dict(_kodlu(x), t=x.t, now=x.now) for x in P.cikan], sort=["t", -1], limit=15, search=False))
    if P.ops:
        out.append(U.table("Opsiyonlar", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("tur", "Tür"), U.col("t", "Bağlı hisselerin değeri, $", "big"), U.col("ne", "Son çeyrekte")], [dict(_kodlu(x), tur=U.cell("satım: düşüşten kazanır", c="down") if x.ops == "P" else U.cell("alım: yükselişten kazanır", c="up"), t=x.t, ne=ne(x)) for x in P.ops], sort=["t", -1], limit=15, search=False,
                           note="Kurumun aldığı opsiyonlar; sattıkları ve ödediği para bildirilmez. Satım opsiyonu, elindeki hisseyi düşüşe karşı korumak için de alınır."))
    out.append(U.note(GEC))
    return out


def _beri(d: int) -> Optional[float]:
    """S&P 500'ün d gününden son kapanışa getirisi, %"""
    h = bars.hist("W:SPX", tr.ymd(tr.to_date(d) - tr.to_date(d).resolution * 10), fresh=False) if inst.get("W:SPX") else None
    q = [x for g, x in zip(h["d"], h["c"]) if x and g <= d] if h else []
    return (h["c"][-1] / q[-1] - 1) * 100 if h and q else None


def ort_piyasa(c) -> list:
    """Adı bilinen yatırımcıların son çeyrekte SEC'e bildirdiği portföyler (13F) yan yana. Yüzlerce hisse tutan kurumlar ortak listelere katılmaz: tek tek seçim yaptıkları söylenemez."""
    g = c.opt("g", "Göster", [("k", "Yatırımcılar"), ("h", "En çok tutulanlar"), ("a", "Son çeyrekte alınanlar"), ("s", "Son çeyrekte satılanlar")], "k")
    c.title = "Ünlü yatırımcılar ne tutuyor?"
    n, N, hata = M.hazirla()
    ps = M.hepsi()
    if not ps:
        return _bekle(hata)
    _kalan(n, N, hata, c)
    d = max(p.d for p in ps)
    c.src("SEC", d, "", "13F")
    c.sub = tr.day(d)
    _, sn = yurtdisi.snap("US")
    O = M.ortaklar()
    out: List[Any] = []
    cok = sorted((o for o in O if o.kim), key=lambda o: (-len(o.kim), -o.t))
    al, sat = sorted((o for o in O if o.al), key=lambda o: (-len(o.al), -o.net)), sorted((o for o in O if o.sat), key=lambda o: (-len(o.sat), o.net))
    sec = sum(1 for p in ps if not M.genis(p))
    if cok and len(cok[0].kim) > 1:
        b = [f"Hisse seçen {sec} ünlü yatırımcının en çok ortak tuttuğu hisse {cok[0].kod}: {len(cok[0].kim)} tanesinde var."]
        if al and sat and len(al[0].al) > 1 and len(sat[0].sat) > 1:
            b.append(f"Son çeyrekte en çok alınan {al[0].kod} ({len(al[0].al)} yatırımcı), en çok satılan {sat[0].kod} ({len(sat[0].sat)} yatırımcı).")
        out.append(U.note(" ".join(b)))
    if g == "k":
        rows = [{"ad": U.cell(dil.Ham(p.k.ad), cmd=M.komut(p.k)), "kisi": dil.Ham(p.k.kisi), "t": p.t, "n": len(p.x), "en": U.cell(unlu_ad(p.x[0]), sym="US:" + p.x[0].kod if p.x[0].kod else None) if p.x else None, "enw": p.x[0].w if p.x else None, "b5": sum(q.w for q in p.x[:5]), "yeni": sum(1 for q in p.x if q.ne == "yeni"), "cik": len(p.cikan) or None,
                 "al": next((U.cell(unlu_ad(q), d_(v), cmd=f"US:{q.kod} ORT" if q.kod else None) for v, q in sorted(((M.hareket(q), q) for q in p.x), key=lambda q: -q[0])[:1] if v > 0), None), "now": p.now, "_cmd": M.komut(p.k)} for p in ps]
        out.append(U.table("Ünlü yatırımcılar", [U.col("ad", "Yatırımcı", w="wide"), U.col("kisi", "Adıyla anıldığı kişi"), U.col("t", "Portföy, $", "big"), U.col("n", "Hisse", "int"), U.col("en", "En büyüğü", "sym"), U.col("enw", "Onun payı", "pc"), U.col("b5", "İlk beşin payı", "pc", nm=True), U.col("yeni", "Yeni aldığı", "int"), U.col("cik", "Çıktığı", "int"), U.col("al", "En büyük alışı"),
                                                 U.col("now", "O günden beri", "pct", tip="Çeyrek sonundan bugüne, hiç alıp satmadıysa: bildirilen hisselerin ağırlıklı getirisi")], rows, sort=["t", -1], limit=40, search=False, note="Satıra tıklayınca portföyün tamamı açılır. " + GEC))
        return out
    xs = {"h": cok, "a": al, "s": sat}[g]
    ad = lambda q: ", ".join(dil.Ham(p.k.ad) for p, _ in q[:4]) + (f" ve {len(q) - 4} kişi daha" if len(q) > 4 else "")
    rows = [{"kod": o.kod, "ad": dil.Ham((inst.get("US:" + o.kod) or {}).get("name") or o.ad), "sector": (sn.get(o.kod) or {}).get("sector"), "n": len(o.kim) or None, "t": o.t or None, "al": len(o.al) or None, "sat": len(o.sat) or None, "net": o.net or None, "kim": ad(sorted({"h": o.kim, "a": o.al, "s": o.sat}[g], key=lambda q: -q[1].t)), "now": (o.kim or o.sat)[0][1].now, "_cmd": f"US:{o.kod} ORT"} for o in xs[:300]]
    out.append(U.table({"h": "En çok tutulanlar", "a": "Son çeyrekte alınanlar", "s": "Son çeyrekte satılanlar"}[g], [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("n", "Tutan", "int", tip="Hisseyi tutan ünlü yatırımcı"), U.col("al", "Alan", "int", tip="Yeni alan ya da artıran"), U.col("sat", "Satan", "int", tip="Azaltan ya da çıkan"),
                                                                                                             U.col("net", "Net alış, $", "big", tip="Alınan ve satılan hisseler × çeyrek sonu fiyatı"), U.col("t", "Toplam değeri, $", "big"), U.col("now", "O günden beri", "pct", tip="Çeyrek sonundan son kapanışa, temettü hariç"), U.col("kim", "Kim", w="wide")], rows, nosort=True, limit=60, note="Satıra tıklayınca hisseyi tutanlar açılır. " + GEC))
    return out


def unlu(c) -> Optional[M.Kurum]:
    """Komuttaki söz bir yatırımcıysa kendisi: ORT Berkshire, ORT Buffett"""
    y = c.p.get("y")
    k = M.bul(y) if y else M.bul(" ".join(c.args)) if c.args and not c.r else None
    if k and not y:
        c.p["y"] = str(k.cik)
        c.args.clear()
    return k


def ort_almanya(c, xs: List[Y.Ortak], m) -> list:
    """BaFin'in tablosu: Almanya'da borsaya kayıtlı şirketlerde oy hakkının %3'ünü aşan ve her eşik geçişini bildirmek zorunda olan ortaklar"""
    c.title = "Bu hisseyi kim tutuyor?"
    c.src("BaFin", max(o.d for o in xs), "", "", m.get("fetched"))
    b = xs[0]
    eski = sum(1 for o in xs if o.d < ago(days=5 * 365))
    soz = [f"{dil.Ham(c.r['name'])} şirketinde oy hakkının %3'ünden çoğunu bildiren {len(xs)} ortak var. En büyüğü {dil.Ham(b.kim)}: {tr.pct(b.top)}, {tr.day(b.d)} bildirimi." if len(xs) > 1 else f"{dil.Ham(c.r['name'])} şirketinde oy hakkının %3'ünden çoğunu bildiren tek ortak {dil.Ham(b.kim)}: {tr.pct(b.top)}, {tr.day(b.d)} bildirimi."]
    if (b.top or 0) > 50:
        soz.append("Oyların yarısından çoğunu tek başına ya da birlikte davrandığı grupla elinde tutuyor.")
    if eski:
        soz.append(f"{eski} bildirim beş yıldan eski; o günden beri yeni eşik geçilmemiş demektir.")
    out = [U.note(" ".join(soz)),
           U.table("Bildirilen ortaklar", [U.col("kim", "Ortak", w="wide"), U.col("top", "Oy hakkı", "pc", dec=2), U.col("oran", "Hisseden", "pc", dec=2), U.col("arac", "Araçlardan", "pc", dec=2, tip="Opsiyon, ödünç gibi araçlarla elde edilebilecek oy"), U.col("d", "Bildirim", "date")],
                   [{"kim": U.cell(dil.Ham(o.kim), "Aynı payı bildirenler: " + ", ".join(dil.Ham(x) for x in o.ayni) if o.ayni else ""), "top": o.top, "oran": o.oran, "arac": o.arac or None, "d": U.cell(o.d, c="mute" if o.d < ago(days=5 * 365) else "")} for o in xs], nosort=True, search=False, limit=30,
                   note="Oranları toplama: aynı payı ana şirket ve yavrusu, vakıf ve kurucusu ayrı ayrı bildirebilir. Aynı günde aynı oranı bildirenler tek satırda; ötekilerin adı üzerine gelince görünür. Kaynak: © BaFin, www.bafin.de")]
    kod = K.abd_kodu(c.r)
    if kod:
        out.append(U.note(f"New York'taki hissesini tutan ünlü yatırımcılar: `US:{kod} ORT`"))
    return out


def ort_var(r: dict) -> bool:
    b = borsa.of(r)
    return r["kind"] == "EQ" or bool(K.abd_kodu(r) or b and b.id == "DE")


def ort(c):
    """Yabancı hissede ortaklar"""
    try:
        o = Y.ortaklar(c.r)
    except Slow:
        raise
    except FetchError:
        o = None
    if o:
        return ort_almanya(c, *o)
    kod = K.abd_kodu(c.r)
    if kod:
        return ort_abd(c, kod)
    b = borsa.of(c.r)
    if b and b.id == "DE":
        raise NoData(f"{c.r['name']}: BaFin'in ortaklar tablosunda bu adla bulunamadı", "Tabloda hisse kodu yok, yalnız şirket adı var. Ad birebir tutmayınca yanlış şirketi göstermemek için hiçbir şey gösterilmez.")
    raise NoData(f"{b.country if b else c.code}: ortakları açık veren bir kaynak yok", "Bu bilgi ABD'de işlem gören hisselerde, Almanya'da ve Borsa İstanbul'da var: `ORT m=US`, `ORT`.")


# --- ACS: kim düşeceğine oynuyor -----------------------------------------------------------------------------------------
ACIK_NOT = "Düşeceğine oynayan, hisseyi ödünç alıp satar; ucuzlayınca geri alıp kapatır. Bazısı yalnız elindeki başka bir yatırımı korumak için yapar. Avrupa'da sermayenin %0,5'ini aşan pozisyonun sahibi açıklanır; daha küçükleri görünmez, gerçek toplam bundan yüksektir. Son bildirimi iki yıldan eski olanlar sayılmaz: fon kapanmış ya da çıktığını bildirmemiş olabilir."
FINRA_NOT = "ABD'de fonların adı açıklanmaz. Kaç hissenin açığa satılı olduğunu FINRA iki haftada bir yayımlar; koşulu yalnız ticari olmayan kullanıma izin verdiği için bu kaynak kapalı gelir. Kendi kullanımın içinse aç: `AYAR veri kaynakları`"
TESLIM_NOT = "Satılan hisse iki tarafın anlaştığı günde teslim edilmezse burada birikir. Nedeni açığa satış da olabilir, sıradan bir aksama da; tek başına kötü niyet göstermez. SEC ayda iki kez, birkaç hafta gecikmeyle yayımlar."


def sirket(H: Dict[str, dict], isin: str, ad: str) -> str:
    """Şirketin adı: bizdeki, yoksa kayıttaki"""
    return dil.Ham(H[isin]["name"] if isin in H else K.fon_adi(ad))


def _fon_cmd(kim: str) -> str:
    return "ACS f=" + K.anahtar(kim).replace(" ", "_")


def acs_avrupa(c, D: K.Durum) -> list:
    """Kaynak, ülkenin sermaye piyasası kurumunun herkese açık kaydıdır: sermayenin %0,5'inden çoğunu açığa satan her fon adıyla yazılır."""
    c.title = "Düşeceğine kim oynuyor?"
    c.src(health_ad(D.u), D.gun, "")
    r = K.asil(c.r)
    soz, ton = K.cumle(D, dil.Ham(r["name"]))
    out: List[Any] = [U.note(" ".join(soz), {"bad": "bad"}.get(ton, "info"))]
    if D.k or len(D.s) > 1:
        fark = lambda g: None if K.once(D, g) is None else D.top - (K.once(D, g) or 0)
        puan = lambda x: None if x is None else f"{tr.fmt(x, 2, True)} puan"
        y = [(g, v) for g, v in D.s if g >= ago(days=366)]
        out.append(U.tiles([("Açıklanmış toplam", D.top, "pc", "sermayenin yüzdesi", "str", "%0,5'ten büyük pozisyonların toplamı; küçükler açıklanmaz"), ("Fon", len(D.k), "int", "pozisyonu açık", "str"), ("1 ayda", puan(fark(30)), "str", None, "str", "Toplamın değişimi"), ("3 ayda", puan(fark(91)), "str"), ("1 yılda", puan(fark(365)), "str"),
                            ("Son yılın en yükseği", max([v for _, v in y] + [D.top]), "pc", tr.day(max(y, key=lambda q: q[1])[0]) if y else None, "str") if len(D.s) > 1 else None]))
    if len(D.s) > 2:
        d = [g for g, _ in D.s] + ([D.gun] if D.gun > D.s[-1][0] else [])
        v = [q for _, q in D.s] + ([D.s[-1][1]] if D.gun > D.s[-1][0] else [])
        ikili = [U.line("Düşeceğine oynanan pay", [U.series("Açıklanmış toplam", d, v, kind="step", color="down")], f="pc", dec=1, h=230, range=366, zero=True, note="Sermayenin yüzdesi. Yalnız %0,5'i aşan pozisyonlar toplanır; çizgi, bir pozisyon bu sınırın altına inince de düşer.")]
        try:
            ikili.append(price_chart(r["sym"], "Fiyat", 3, 366, h=230))
        except (FetchError, UserError):
            pass
        out.append(U.row(*ikili))
    if D.k:
        F = K.fonlar()
        B = {p.kim: sorted((q for q in F.get(K.anahtar(p.kim), []) if q[1] != r.get("isin")), key=lambda q: -q[3]) for p in D.k}
        H = K.hisseler({q[1] for o in B.values() for q in o[:3]})
        rows = []
        for p in D.k:
            o = B[p.kim]
            rows.append({"kim": U.cell(dil.Ham(K.fon_adi(p.kim)), cmd=_fon_cmd(p.kim)), "o": p.oran, "w": p.oran / D.top * 100, "d": p.gun, "n": len(o) or None, "b": ", ".join(f"{sirket(H, q[1], q[2])} {tr.pct(q[3])}" for q in o[:3]) or None})
        out.append(U.table("Kim düşeceğine oynuyor", [U.col("kim", "Fon", w="wide"), U.col("o", "Açığa sattığı", "pc", dec=2, tip="Şirketin bütün hisselerine oranı"), U.col("w", "Toplamdaki payı", "pc", dec=0), U.col("d", "Bildirim", "date", tip="Pozisyonun bu düzeye geldiği gün; her %0,1'lik değişimde yeni bildirim verilir"), U.col("n", "Başka bahsi", "int", tip="Fransa, İsveç ve Norveç'te düşeceğine oynadığı başka hisse"), U.col("b", "En büyükleri", w="wide")], rows, sort=["o", -1], limit=30, search=False,
                           note="Fona tıklayınca bütün bahisleri açılır. Aynı grubun şirketleri ayrı satırda olabilir."))
    out.append(U.note(f"{ACIK_NOT} {borsa.need(D.u).country} geneli: `ACS m={D.u}`"))
    return out


def health_ad(u: str) -> str:
    return {"FR": "AMF", "SE": "Finansinspektionen", "NO": "Finanstilsynet"}[u]


def acs_abd(c, kod: str) -> list:
    """İki resmî kaynak: SEC'in vadesinde teslim edilemeyen paylar dosyası ve (açıldıysa) FINRA'nın iki haftalık açık pozisyonu."""
    c.title = "Düşeceğine ne kadar oynanıyor?"
    if c.r["kind"] != "US":
        c.sub = f"New York'taki hissesi: {kod}"
    out: List[Any] = []
    a = None
    if K.acik():
        try:
            a, g, m = K.acik_pozisyon(kod)
            c.src("FINRA", g, "", "iki haftada bir", m.get("fetched"))
        except Slow:
            out.append(U.note("Açığa satılı hisse sayısı alınıyor."))
        except FetchError as e:
            out.append(U.note(f"Açığa satılı hisse sayısı şu an alınamadı. {e}", "warn"))
    try:
        T: Optional[K.Teslim] = K.teslim_of(kod)
    except Slow:
        T = None
        out.append(U.note("Teslim edilemeyen hisselerin dosyası alınıyor; birkaç saniye sürer."))
    except FetchError as e:
        T = None
        out += kapi(e, "Teslim edilemeyen hisseler")
    soz, ton = K.acik_cumle(a, kod) if a else ([], "mid")
    if T:
        t, tt = K.teslim_cumle(T, kod)
        soz, ton = [*soz, t], "bad" if "bad" in (ton, tt) else ton
        c.src("SEC", T.d[-1] if T.d else None, "", "teslim edilemeyen paylar", T.m.get("fetched"))
    if soz:
        out.insert(0, U.note(" ".join(soz), {"bad": "bad"}.get(ton, "info")))
    x = yurtdisi.snap("US")[1].get(kod) or {}
    hac = x["val20"] / x["px"] if x.get("val20") and x.get("px") else None
    tiles: List[Optional[tuple]] = []
    if a:
        tiles += [("Açığa satılı hisse", a.n, "big", f"iki hafta önce {tr.big(a.once)}", "str"), ("Şirketteki payı", a.oran, "pc", f"benzer büyüklükte ortanca {tr.pct(a.orta)}" if a.orta is not None else None, "str", "Açığa satılı hisse ÷ şirketin bütün hisseleri"), ("Kapatma süresi", a.gun, "n1", "gün", "str", "Açığa satılı hisse ÷ günlük ortalama hacim: hepsi geri alınmak istense kaç gün sürerdi")]
    if T and T.q:
        i = T.tepe
        tiles += [("Teslim edilemeyen, en çok", T.q[i], "big", tr.day(T.d[i], False), "str", "Bir takas gününde teslim edilmemiş duran hisse"), ("Şirkete oranı", T.oran[i] if T.oran else None, "pc", "uyarı sınırı %0,5", "str"), ("Günlük hacme oranı", T.q[i] / hac * 100 if hac else None, "pc", "20 günün ortalama hacmine", "str"), ("Son gün", T.q[-1], "big", tr.day(T.d[-1], False), "str")]
    if tiles:
        out.append(U.tiles(tiles))
    if T and any(T.q):
        ikili = [U.line("Teslim edilemeyen hisse", [U.series("Hisse", T.d, T.q, kind="hist", color="down")], f="big", h=230, ranges=False, zero=True, note="Her takas gününde teslim edilmemiş duran hisse sayısı.")]
        try:
            ikili.append(price_chart(c.sym, "Fiyat", 1, 92, h=230))
        except (FetchError, UserError):
            pass
        out.append(U.row(*ikili))
    if not K.acik():
        out.append(U.note(FINRA_NOT))
    out.append(U.note(f"{TESLIM_NOT} ABD geneli: `ACS m=US`. Düşüşe opsiyonla oynayan ünlü yatırımcılar: `{tr_kod('US:' + kod)} ORT`"))
    return out


def acs_ingiltere(c, yalniz: bool = True) -> list:
    """İngiltere'nin kaydı programla okunmaz: kurum sitesinde her türlü otomatik erişimi yasaklar."""
    c.title = c.title or "Düşeceğine kim oynuyor?"
    return [U.note("İngiltere'de açığa satışın kaydını FCA tutar. Kurum, sitesinin programlarla okunmasını yasakladığı için bu bilgi burada gösterilmez; dosyayı tarayıcıda kendin açabilirsin.", "warn"),
            U.table("Resmî sayfalar", [U.col("ad", "Ne", w="wide"), U.col("b", "Bağlantı")], [{"ad": "Hisse başına açığa satış toplamı (fonların adı yazmaz)", "b": U.cell("FCA", url="https://www.fca.org.uk/markets/short-selling/notification-disclosure-net-short-positions")}], search=False, csv=False, nosort=True),
            U.note("Fonların adıyla açıklandığı ülkeler: `ACS m=FR`, `ACS m=SE`, `ACS m=NO`")][:3 if yalniz else 2]


ACS_ULKE = ("TR", "US", "FR", "SE", "NO")


def acs_ulke(c, u: str) -> list:
    """Ülkenin sermaye piyasası kurumuna bildirilmiş, sermayenin %0,5'ini aşan bütün açığa satışlar"""
    g = c.opt("g", "Göster", [("k", "Hisseler"), ("f", "Fonlar"), ("d", "Son bildirimler")], "k")
    v, m = K.ulke(u)
    b = borsa.need(u)
    c.title, c.sub = "Düşeceğine en çok oynanan hisseler", f"{b.country} · {tr.day(v['gun'])}"
    c.src(health_ad(u), v["gun"], "", "", m.get("fetched"))
    S = K.sira(u)
    if not S:
        raise NoData(f"{b.country}: açıklanmış pozisyon yok")
    H, (_, sn) = K.hisseler([i for i, _ in S]), yurtdisi.snap(b.id)
    ad = lambda i: sirket(H, i, v["x"][i]["ad"])
    kod = lambda i: U.cell(H[i]["code"], sym=H[i]["sym"]) if i in H else None
    F = {}
    for i, _ in S:
        for f, p, d in v["x"][i]["k"]:
            F.setdefault(K.anahtar(f), []).append((f, i, p, d))
    ilk, top = S[0]
    ay = [K.Durum(u, "", [], [tuple(q) for q in v["x"][i]["s"]], 0, None) for i, _ in S]
    out: List[Any] = [U.note(f"{b.country} kayıtlarında {len(S)} hissenin düşeceğine oynadığını açıklayan {len(F)} fon var. En çok bahis {ad(ilk)} hissesinde: {len(v['x'][ilk]['k'])} fon, şirketin {tr.pct(top)} kadarı. {sum(1 for _, t in S if t >= K.YUKSEK)} hissede toplam %5'i aşıyor.")]
    if g == "f":
        rows = [{"kim": U.cell(dil.Ham(K.fon_adi(xs[0][0])), cmd=_fon_cmd(k)), "n": len(xs), "o": sum(x[2] for x in xs), "b": ad(max(xs, key=lambda x: x[2])[1]), "bo": max(x[2] for x in xs), "d": max(x[3] for x in xs)} for k, xs in F.items()]
        out.append(U.table("Fonlar", [U.col("kim", "Fon", w="wide"), U.col("n", "Bahis", "int", tip="Düşeceğine oynadığını açıkladığı hisse"), U.col("o", "Oranların toplamı", "pc", dec=1, tip="Sermaye yüzdelerinin toplamı; tutar değildir"), U.col("b", "En büyük bahsi", w="wide"), U.col("bo", "Oranı", "pc", dec=2), U.col("d", "Son bildirim", "date")], rows, sort=["n", -1], limit=50, note="Fona tıklayınca bütün bahisleri açılır. " + ACIK_NOT))
        return out
    if g == "d":
        rows = [{"d": d, "kim": U.cell(dil.Ham(K.fon_adi(f)), cmd=_fon_cmd(f)), "kod": kod(i), "ad": ad(i), "o": p, "t": top} for i, top in S for f, p, d in v["x"][i]["k"]]
        out.append(U.table("Son bildirimler", [U.col("d", "Gün", "date", al="l"), U.col("kim", "Fon", w="wide"), U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("o", "Açığa sattığı", "pc", dec=2), U.col("t", "Hissedeki toplam", "pc", dec=1)], rows, sort=["d", -1], limit=60, note=ACIK_NOT))
        return out
    rows = []
    for (i, t), D in zip(S, ay):
        x = sn.get(H[i]["code"]) if i in H else None
        k, e1, e3 = v["x"][i]["k"], D.o_gun(ago(days=30)), D.o_gun(ago(days=91))
        rows.append({"kod": kod(i), "ad": ad(i), "sector": (x or {}).get("sector"), "t": t, "n": len(k), "m": t - e1 if e1 is not None else None, "m3": t - e3 if e3 is not None else None, "en": dil.Ham(K.fon_adi(k[0][0])), "eo": k[0][1], "g1": (x or {}).get("m1"), "gy": (x or {}).get("y1"), "_cmd": f"{H[i]['sym'].partition(':')[2]} ACS" if i in H else None})
    out.append(U.table("Hisseler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("t", "Açığa satılı", "pc", dec=1, tip="Açıklanmış pozisyonların toplamı, şirketin hisselerine oranı"), U.col("n", "Fon", "int"), U.col("m", "1 ayda", "pp", nt=True, tip="Toplamın değişimi, puan"), U.col("m3", "3 ayda", "pp", nt=True, tip="Toplamın değişimi, puan"), U.col("en", "En büyüğü", w="wide"), U.col("eo", "Onun payı", "pc", dec=2),
                                    U.col("g1", "Hisse, 1 ay", "pct"), U.col("gy", "Hisse, 1 yıl", "pct")], rows, sort=["t", -1], limit=60, note="Satıra tıklayınca kimlerin oynadığı açılır. " + ACIK_NOT))
    if u == "SE":
        c.warn("İsveç'in kurumu yalnız bugünkü pozisyonları yayımlar; değişim sütunları program her gün biriktirdikçe dolar.")
    return out


def acs_fon(c, f: str) -> list:
    """Bir fonun Fransa, İsveç ve Norveç'te açıkladığı bütün düşüş bahisleri"""
    for u in K.ULKE:
        try:
            K.ulke(u, 6)
        except (Slow, FetchError):
            c.warn(f"{borsa.need(u).country} kaydı şu an elde değil; liste eksik olabilir.")
    k = K.anahtar(f.replace("_", " "))
    F = K.fonlar()
    xs = F.get(k) or [x for a, q in F.items() if k and k in a for x in q]
    if not xs:
        raise NoData(f"“{f.replace('_', ' ')}” adında, düşüşe oynadığını açıklamış fon yok", "Fonların listesi: `ACS m=FR g=f`, `ACS m=SE g=f`, `ACS m=NO g=f`")
    ad = next((K.fon_adi(q[0]) for u in K.ULKE for x in [K.cache.read(f"sahip:aciga:{u}")] if x for r in x[0]["x"].values() for q in r["k"] if k in K.anahtar(q[0])), f)
    c.title, c.sub = "Bir fonun düşüş bahisleri", dil.Ham(ad)
    H = K.hisseler([x[1] for x in xs])
    rows = []
    for u, i, sad, p, d in xs:
        r = H.get(i)
        s = (yurtdisi.snap(u)[1].get(r["code"]) or {}) if r else {}
        rows.append({"u": borsa.need(u).country, "kod": U.cell(r["code"], sym=r["sym"]) if r else None, "ad": sirket(H, i, sad), "o": p, "d": d, "now": sonrasi(r["sym"], d) if r else None, "g1": s.get("m1"), "_cmd": f"{r['sym'].partition(':')[2]} ACS" if r else None})
    for u in dict.fromkeys(x[0] for x in xs):
        c.src(health_ad(u), max(x[4] for x in xs if x[0] == u), "")
    son = [q["now"] for q in rows if q["now"] is not None]
    b = max(xs, key=lambda x: x[3])
    soz = [f"{dil.Ham(ad)} {len(xs)} hissenin düşeceğine oynadığını açıkladı. En büyük bahsi {sirket(H, b[1], b[2])}: şirketin {tr.pct(b[3], 2)} kadarı."]
    if len(son) >= 5:
        soz.append(f"Son bildirimlerinden bu yana bu hisselerin {sum(1 for q in son if q < 0)} tanesi düştü, {sum(1 for q in son if q > 0)} tanesi yükseldi.")
    return [U.note(" ".join(soz)), U.table("Düşeceğine oynadığı hisseler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("u", "Ülke"), U.col("o", "Açığa sattığı", "pc", dec=2, tip="Şirketin bütün hisselerine oranı"), U.col("d", "Bildirim", "date"), U.col("now", "O günden beri", "pct", tip="Son bildirim gününden son kapanışa hissenin getirisi, temettü hariç"), U.col("g1", "Hisse, 1 ay", "pct")], rows, sort=["o", -1], limit=60, note="Bildirim günü pozisyonun açıldığı gün değildir: her %0,1'lik değişimde yenisi verilir. " + ACIK_NOT)]


def sonrasi(sym: str, d: int) -> Optional[float]:
    """Hissenin d gününün kapanışından son kapanışa getirisi, %; bir yıldan eskiyse None"""
    g, k = yurtdisi.closes(sym)
    i = bisect_right(g, d) - 1
    return (k[-1] / k[i] - 1) * 100 if i >= 0 and k[i] else None


def acs_abd_geneli(c) -> list:
    """Bütün ABD: SEC'in teslim edilemeyen paylar dosyası; FINRA açıldıysa açığa satılı hisseler de"""
    acik = K.acik()
    g = c.opt("g", "Göster", [("a", "Açığa satılı"), ("t", "Teslim edilemeyen")], "a") if acik else "t"
    c.title = "ABD'de açığa satış"
    _, sn = yurtdisi.snap("US")
    if g == "a":
        v, d, m = K.finra()
        c.src("FINRA", d, "", "iki haftada bir", m.get("fetched"))
        c.sub = tr.day(d)
        rows = []
        for k, x in sn.items():
            q = v.get(k) or v.get(K.ftd_kodu(k))
            n = K.pay(k)
            if q and q[0] and n and (x.get("mcap") or 0) >= 3e8 and q[0] <= n:
                rows.append({"kod": U.cell(k, sym="US:" + k), "ad": dil.Ham(x.get("name") or k), "sector": x.get("sector"), "o": q[0] / n * 100, "q": q[0], "f": (q[0] / q[1] - 1) * 100 if q[1] else None, "g": q[3], "m1": x.get("m1"), "y1": x.get("y1"), "mcap": x.get("mcap"), "_cmd": f"US:{k} ACS"})
        rows.sort(key=lambda q: -q["o"])
        out: List[Any] = []
        if rows:
            out.append(U.note(f"Değeri 300 milyon doları aşan {len(rows)} ABD hissesinde açığa satılı payın ortancası {tr.pct(stats.median([q['o'] for q in rows]))}. En yükseği {rows[0]['kod']['v']}: {tr.pct(rows[0]['o'])}. {sum(1 for q in rows if q['o'] >= 20)} hissede %20'yi aşıyor."))
        out.append(U.table("Açığa satılı hisseler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("o", "Şirketteki payı", "pc", tip="Açığa satılı hisse ÷ şirketin bütün hisseleri (piyasa değeri ÷ fiyat)"), U.col("q", "Hisse", "big"), U.col("f", "İki haftada", "pct", nt=True), U.col("g", "Kapatma süresi, gün", "n1", tip="Açığa satılı hisse ÷ günlük ortalama hacim"), U.col("m1", "Hisse, 1 ay", "pct"), U.col("y1", "Hisse, 1 yıl", "pct"), U.col("mcap", "Piyasa değeri", "big")], rows[:600], sort=["o", -1], limit=60,
                           note="FINRA'nın iki haftada bir yayımladığı sayım. Dönüştürülebilir tahvil ve birleşme işlemlerinde açığa satış korunma içindir; yüksek oran her zaman düşüş beklentisi demek değildir."))
        return out
    try:
        v, son, m = K.teslim()
    except Slow:
        raise
    except FetchError as e:
        return kapi(e, "Teslim edilemeyen hisseler")
    c.src("SEC", son, "", "teslim edilemeyen paylar", m.get("fetched"))
    c.sub = tr.day(son)
    ds = K._gunler(v)[-10:]
    if not ds:
        raise NoData("Kayıt yok", "SEC'in teslim edilemeyen paylar dosyasında gün bulunamadı.")
    rows = []
    for k, x in sn.items():
        q, n = v.get(K.ftd_kodu(k)), K.pay(k)
        if not q or not n or (x.get("mcap") or 0) < 5e7:
            continue
        a = [q.get(d, 0) for d in ds]
        o = [y / n * 100 for y in a]
        if max(o) >= 0.05:
            rows.append({"kod": U.cell(k, sym="US:" + k), "ad": dil.Ham(x.get("name") or k), "sector": x.get("sector"), "o": max(o), "q": max(a), "s": o[-1], "u": K._ust(a, o) or None, "h": max(a) * x["px"] / x["val20"] * 100 if x.get("val20") else None, "m1": x.get("m1"), "mcap": x.get("mcap"), "_cmd": f"US:{k} ACS"})
    rows.sort(key=lambda q: -q["o"])
    n = sum(1 for q in rows if (q["u"] or 0) >= K.UST)
    out = [U.note(f"Son on takas gününde teslim edilemeyen hisse, {len(rows)} şirkette binde yarımı aştı; {n} tanesinde ABD'nin uyarı listesi koşulu gerçekleşti (beş gün üst üste %0,5'in üstü).")]
    if not acik:
        out.append(U.note(FINRA_NOT))
    out.append(U.table("Teslim edilemeyen hisseler", [U.col("kod", "Kod", "sym"), U.col("ad", "Şirket", w="wide"), U.col("sector", "Sektör", nm=True), U.col("o", "En yüksek oran", "pc", dec=2, tip="Son on takas gününün en yükseği, şirketin hisselerine oranı"), U.col("s", "Son gün", "pc", dec=2), U.col("u", "Sınırın üstünde gün", "int", tip="Üst üste %0,5'i aştığı takas günü"), U.col("q", "Hisse", "big"), U.col("h", "Günlük hacme oranı", "pc", dec=0), U.col("m1", "Hisse, 1 ay", "pct"), U.col("mcap", "Piyasa değeri", "big")], rows[:400], sort=["o", -1], limit=60, note="Piyasa değeri 50 milyon doların üstündeki şirketler. " + TESLIM_NOT))
    return out


def acs_piyasa(c, m: str) -> list:
    return acs_abd_geneli(c) if m == "US" else acs_ulke(c, m)


def acs_var(r: dict) -> bool:
    b = borsa.of(r)
    return r["kind"] == "EQ" or bool(K.ulkesi(r) or K.abd_kodu(r) or b and b.id == "GB")


def acs(c):
    """Yabancı hissede açığa satış: önce adıyla açıklanan ülke, sonra ABD"""
    D = K.avrupa(c.r)
    if D:
        return acs_avrupa(c, D)
    kod, b = K.abd_kodu(c.r), borsa.of(c.r)
    if b and b.id == "GB":
        return acs_abd(c, kod) + acs_ingiltere(c, False) if kod else acs_ingiltere(c)
    if kod:
        return acs_abd(c, kod)
    if K.ulkesi(c.r):
        raise NoData(f"{c.r['name']}: {borsa.need(K.ulkesi(c.r)).country} kaydında yok", "Şirketin kuruluş yeri başka ülkede; açığa satışı o ülkenin kurumuna bildiriliyor olabilir ve burada okunmuyor. Ülke geneli: `ACS m=FR`, `ACS m=SE`, `ACS m=NO`")
    raise NoData(f"{b.country if b else c.code}: açığa satışı açıklayan, okunabilir bir kaynak yok", "Bu bilgi ABD, Fransa, İsveç, Norveç ve Borsa İstanbul hisselerinde var: `ACS m=US`, `ACS m=FR`, `ACS`.")

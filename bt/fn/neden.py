"""NEDEN: bir hisse neden oynadı? Hareketin nereden geldiği, tartılmış nedenler, sayılmayanlar, en sert günler ve böyle günlerden sonra ne olduğu.
Sembolsüz açılınca seçilen borsanın o günkü en olağan dışı hareketleri; ikinci görünümde hangi haberin fiyatı gerçekten oynattığı."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from .. import dil
from ..core import cache, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData
from ..model import bolusum as B, borsa, edgar, ev, gun, haberad, inst, kapx, neden as X, nedenolcu as O, strat as T
from . import _sec, fn, haber
from . import ui as U
from ._pazar import artan, foreign, pick

X.semboller = getattr(haber, "semboller", None) or X.semboller          # haber başlığında geçen BIST hisseleri
TON = {3: "good", 2: "warn", 1: "mute", 0: "mute"}
# Kanıtın türü → olay sınamasındaki (OLAY) karşılığı
OLAY = {"gerial": "gerialim", "is": "yeniis", "rapor": "bilanco", "sonuc": "bilanco", "temettu": "temettu"}
ACIK = {"piyasa": "Endeksin o günkü değişimi × hissenin endekse duyarlığı",
        "sektor": "Aynı koldaki büyük şirketlerin (bu hisse hariç) endeksten ayrışması × hissenin koluna duyarlığı",
        "kur": "Asıl hissesi başka parayla işlem görüyor; o paranın o günkü değişimi doğrudan fiyata girer",
        "kendi": "Değişimden ötekiler çıkınca kalan bölüm: yalnız bu şirketi ilgilendiren hareket"}


def _tarih(c) -> str:
    return c.p.get("d") or next((a for a in c.args if re.fullmatch(r"\d[\d.\-/]{5,9}", a)), "")


def _gun(c, days: Sequence[int]) -> Optional[int]:
    """Komuttaki ya da denetimdeki gün; işlem günü değilse önceki işlem günü. Yazılmadıysa None: son gün."""
    v = _tarih(c)
    c.args = [a for a in c.args if a != v]
    if not v:
        return None
    try:
        n = tr.ymd(v)
    except ValueError:
        c.warn(f"“{v}” tarih olarak okunamadı; son gün gösteriliyor. Örnek: 19.03.2026")
        return None
    if n < days[1]:
        c.warn(f"Bu ekran {tr.day(days[1])} gününe kadar geri gidebiliyor; o gün gösteriliyor.")
        return days[1]
    return next(d for d in reversed(days) if d <= n)


def _takvim(c, days: Sequence[int], d: int) -> None:
    """Gün denetimi, önceki ve sonraki işlem gününün oklarıyla."""
    i = days.index(d)
    go = lambda j: str(days[j]) if 1 <= j < len(days) else None
    c.controls.append({"id": "d", "label": "Gün", "type": "date", "value": str(d), "prev": go(i - 1), "next": go(i + 1), "min": tr.iso(days[1]), "max": tr.iso(days[-1])})


@fn("NEDEN", "Neden oynadı", "Hisse", opt=inst.STOCKS, alias=("WHY",), topics=("quotes", "eod", "kap", "snap", "fin"), refresh=300,
    desc="Hisse o gün neden oynadı: piyasanın, sektörün, kurun ve şirketin payı; tartılmış nedenler. Sembolsüz: günün en olağan dışı hareketleri", ex="NVDA NEDEN")
def ekran(c):
    """Hareket dörde ayrılır: piyasa, sektör, kur ve şirkete özgü bölüm. Duyarlıklar son bir yılın günlerinden hesaplanır, uç günler kırpılır. Şirkete özgü bölüm, hissenin olağan günlük dalgasıyla kıyaslanır.
    Bir nedenin gücü yorumla değil ölçümle verilir: o tür haberin geldiği seanslarda hisseler ne sıklıkta olağandışı oynamış? Hiçbir neden kesin değildir; bilinen bir neden yoksa öyle yazar."""
    return _tek(c) if c.r else _liste(c)


# === tek hisse ================================================================================================================
def _tek(c):
    r = c.r
    b = borsa.of(r)
    if b is None or r["grp"] in inst.FUNDS or r["grp"] == inst.NOTES:
        raise NoData("Fonun hareketi içindeki hisselerden gelir; tek bir şirketin nedeni aranamaz", f"İçindekiler: `{r['code']} DES`")
    if b.id != "TR":
        foreign(b)
    A = B.alan(b.id)
    uzun = B.alan(b.id, True) if b.id == "TR" and _tarih(c) else A
    if len(uzun.days) < 30:
        raise NoData("Bu borsanın fiyat geçmişi daha inmedi", "Geçmiş arkada iner; ilerleme `SRC` ekranında.")
    d = _gun(c, uzun.days)
    z = X.neden(r, d)
    if not z:
        raise NoData(f"{r['code']} için o güne ait iki kapanış yok", "Hisse o gün işlem görmemiş ya da borsada yeni olabilir. Son işlem günü için tarihi yazma.")
    d = z["d"]
    _takvim(c, uzun.days if d in uzun.pos else A.days, d)
    c.sub = f"{tr.day(d)} {gun.weekday(d)}"
    if z["onceki"] and z["ara"] > 1:
        c.warn(f"Hisse bir süre işlem görmedi; değişim {tr.day(z['onceki'])} kapanışına göredir.")
    if z["eksik"]:
        c.warn("Endeksin bugünkü değeri daha gelmedi; piyasanın payı hesaba katılamadı.")
    hata = _agdan(c, r, z)
    z = X.neden(r, d) or z
    son = c.r["code"] if r["kind"] != "INT" else r["code"]
    c.src("Borsa İstanbul" if b.id == "TR" else b.name, d, "eod" if d == A.days[-1] else "")
    if b.id == "TR":
        c.src("KAP", d)
    out: List[Any] = [U.note(z["cumle"], title="Neden?")]
    out.append(U.row(_cubuk(z, r, b), _hesap(z, r, b), w=(2, 3)))
    ol = O.olcu(0) if b.id == "TR" else None
    sol = [_nedenler(z, r, b, ol)]
    sag = [_elenen(z, ol), _eslik(z)]
    out.append(U.row(sol, [x for x in sag if x], w=(3, 2)) if any(sag) else sol[0])
    out += [x for x in (_sonrasi(r, z, b), _olaylar(z) if b.id == "TR" else None) if x]
    out.append(U.row(_sert(c, r, A, son), _basliklar(r, z, b), w=(3, 2)))
    if hata is not None:
        out += _sec.kapi(hata, "Şirketin resmî bildirimleri")
    return out


def _agdan(c, r: dict, z: dict) -> Optional[Exception]:
    """O günün başlıkları ve ABD'de resmî bildirimler. Ekranı tutmaz: gelince ekran kendiliğinden yenilenir. Dönen: SEC bizi geri çevirdiyse hata."""
    k = X.anahtar(r, z["d"])
    if not X.taze(k, z["d"]):
        try:
            c.cached(k, 60, lambda: X.basliklar(r, z["d"], z["onceki"]), src="Google Haberler", wait=0.05)
        except FetchError:
            pass
    elif X._gunun(r, z["d"]):
        c.src("Google Haberler")
    if r["kind"] == "US" and edgar.cik(r["sym"]):
        try:
            if edgar.sirket(r["sym"], wait=0.05):
                c.src("SEC")
        except FetchError as e:
            return e if _sec.red(e) else None
    elif b_tr(r) and not kapx.offline():
        X.hazirla([r["sym"]], z["d"])
    return None


def b_tr(r: dict) -> bool:
    return r["kind"] == "EQ"


def _cubuk(z: dict, r: dict, b: borsa.Borsa) -> dict:
    p, k = z["pay"], X.komut(r["sym"], z["d"])
    v = [("Piyasa", p["piyasa"], _endeks_cmd(b))]
    if z["s"] is not None:
        v.append(("Sektör", p["sektor"], X.sektor(b, z["kol"])))
    if z["kur"]:
        v.append(("Kur", p["kur"], _kur_cmd(*z["kur"][:2])))
    v += [("Şirkete özgü", p["kendi"], k), ("Toplam değişim", z["ret"], f"{X.komut(r['sym']).rpartition(' ')[0]} GP")]
    return U.bars("Hareket nereden geldi", [a for a, _, _ in v], [{"name": "Katkı", "v": [round(x, 2) for _, x, _ in v]}], f="pct", horiz=True, sign=True, cmds=[q for _, _, q in v], hot=len(v) - 1,
                  note="Çubukların toplamı hissenin o günkü değişimidir.")


def _kur_cmd(a: str, b: str) -> Optional[str]:
    """Çapraz kurun kendi sayfası yoksa (JPYUSD) tersi, o da yoksa bağlantısız"""
    return next((s + " GP" for s in (f"FX:{a}{b}", f"FX:{b}{a}") if inst.get(s)), None)


def _endeks_cmd(b: borsa.Borsa) -> str:
    return f"{b.idx.partition(':')[2]} GP" if b.idx else f"MKT {tr.upper(b.country)}"


def _hesap(z: dict, r: dict, b: borsa.Borsa) -> dict:
    K, p = z["k"], z["pay"]
    ad = X.endeks_adi(b)
    rows: List[dict] = [{"n": U.cell(f"Piyasa: {ad}", ACIK["piyasa"]), "x": z["mx"], "b": K.b, "y": p["piyasa"], "_cmd": _endeks_cmd(b)}]
    if z["s"] is not None:
        rows.append({"n": U.cell(f"Sektör: {z['kol']}", ACIK["sektor"]), "x": U.cell(z["s"] - K.bs * z["mx"], f"Kolun ortalama değişimi {tr.pct(z['s'], 2, True)}; endeksin etkisi ({tr.pct(K.bs * z['mx'], 2, True)}) çıkarıldı. {z['uye']} büyük şirketin ortalaması."), "b": K.g, "y": p["sektor"],
                     "_cmd": X.sektor(b, z["kol"])})
    if z["kur"]:
        own, ccy, f = z["kur"]
        rows.append({"n": U.cell(f"Kur: {own}/{ccy}", ACIK["kur"]), "x": f, "b": 1.0, "y": f, "_cmd": _kur_cmd(own, ccy)})
    rows.append({"n": U.cell("Şirkete özgü", ACIK["kendi"]), "x": None, "b": None, "y": p["kendi"]})
    rows.append({"n": "Toplam değişim", "x": None, "b": None, "y": z["ret"], "_s": "hot"})
    n = []
    if K.sd:
        n.append(f"Olağan dalga: bu hissede piyasa ve sektör ayıklanınca kalan günlük oynama tipik olarak ±%{tr.fmt(K.sd, 1)}. O günkü bunun {tr.fmt(z['kat'] or 0, 1)} katı; {tr.fmt(X.OLAGAN, 0)} katını geçen gün olağandışı sayılır. Bu hissede 100 günün {tr.fmt(K.uc * 100, 0)} tanesi öyle.")
    if K.r2 is not None:
        n.append(f"Bu hissenin günlük oynamalarında piyasanın ve sektörün payı %{tr.fmt(K.r2 * 100, 0)}.")
    if K.n < B.AZ:
        n.append(f"Hissenin geçmişi kısa ({K.n} gün); duyarlık 1 sayıldı.")
    if z["w"]:
        n.append(f"Endeksin yaklaşık %{tr.suf(tr.fmt(z['w'] * 100, 0))} bu hisse; kendi payı endeksten çıkarıldı.")
    return U.table("Hesabı", [U.col("n", "Pay"), U.col("x", "O günkü değişim", "pct", tip="Sektörde: kolun endeksten ayrışması"), U.col("b", "Duyarlık", "n2", tip="Bu %1 oynadığında hisse tipik olarak % kaç oynuyor. Son bir yılın günleriyle, uç günler kırpılarak hesaplanır"),
                              U.col("y", "Katkı", "pct", tip="Değişim × duyarlık")], rows, nosort=True, search=False, note=" ".join(n))


def _olcum(q: dict, ol: Optional[dict]) -> str:
    """Kanıtın yanına yazılan ölçüm cümlesi."""
    x = next((r for r in (ol or {}).get("rows", ()) if r["ad"] == q.get("olcu")), None)
    return f"Ölçüm: böyle bir haber gelen hisselerin %{tr.suf(tr.fmt(x['pay'], 0))} o seans olağandışı oynadı; sıradan bir günde bu oran %{tr.fmt(ol['taban']['pay'], 0)}." if x and ol else ""


def _oge(q: dict, ol: Optional[dict], etiket: str) -> dict:
    h = q["k"] == "haber" and q.get("baslik")
    s = "" if h else q["s"]
    if h and (q.get("kaynak") or 1) > 1:
        s = f"Hareketi aynı yönde yazan {q['kaynak']} kaynak var."
    o = _olcum(q, ol)
    return {"title": dil.Ham(q["baslik"]) if h else q["ad"], "text": " ".join(x for x in (s, o) if x), "tag": etiket, "src": "", "cmd": q["cmd"], "url": q.get("url") or "", "ts": q.get("ts")}


def _nedenler(z: dict, r: dict, b: borsa.Borsa, ol: Optional[dict]) -> dict:
    xs = [_oge(q, ol, X.GUC[q["guc"]] + (", önceki seansta geldi" if q.get("once") else "")) for q in z["kanit"]]
    if b.id == "TR":
        ne = "Bakılanlar: son üç seansın KAP bildirimleri, geri alımlar, ortak ve yönetici işlemleri, borsa tedbirleri, endeks değişiklikleri, haber başlıkları."
    elif b.id == "US":
        ne = "Bakılanlar: temettü ve bölünme günü, bilanço günü, SEC'e verilen bildirimler, haber başlıkları."
    else:
        ne = "Bakılanlar: temettü ve bölünme günü, bilanço günü, asıl hissesi, haber başlıkları."
    return U.items("Olası nedenler, güçlüden zayıfa", xs, days=False, own=True, limit=12, empty="Bilinen bir neden bulunamadı.", note=ne)


def _elenen(z: dict, ol: Optional[dict]) -> Optional[dict]:
    if not z["elenen"]:
        return None
    return U.items("Baktık, neden saymadık", [_oge(q, ol, q.get("neden") or "") for q in z["elenen"]], days=False, own=True, limit=8)


def _eslik(z: dict) -> Optional[dict]:
    if not z["bilgi"]:
        return None
    return U.items("Harekete eşlik edenler", [_oge(q, None, "") for q in z["bilgi"]], days=False, own=True, limit=8, note="Bunlar hareketin nedeni değil, sonucu ya da zemini.")


def _ek(n: int) -> str:
    return "ertesi seans" if n == 1 else f"{n} seans sonra"


def _sonrasi(r: dict, z: dict, b: borsa.Borsa) -> Optional[dict]:
    """O borsanın büyük hisselerinde bu büyüklükteki ayrışmalardan sonra ne oldu?"""
    q = O.gunu(r, z)
    S = O.sonra(b.id, 0) if q else None
    g = (S or {}).get("g", {}).get(f"{q[0]}:{q[1]}") if q else None
    if not q or not S or not g or not g["h"]:
        return None
    (lo, hi), yuk = O.SINIF[q[0]], q[1] > 0
    rows = [{"h": _ek(int(h)), "n": n, "m": med, "o": ort, "u": hit} for h, (n, ort, med, hit, t) in g["h"].items()]
    son = g["h"].get("5") or next(iter(g["h"].values()))
    x = tr.suf(tr.fmt(son[3], 0))
    if abs(son[3] - 50) < 5:
        s = f"Belirgin bir eğilim yok: beş seans sonra hisselerin %{x} endeksin önündeydi, yazı tura gibi."
    elif son[3] > 50:
        s = f"Yükseliş çoğu kez sürdü: beş seans sonra hisselerin %{x} endeksin önündeydi." if yuk else f"Düşüşün bir bölümü çoğu kez geri alındı: beş seans sonra hisselerin %{x} endeksin önündeydi."
    else:
        s = f"Yükselişin bir bölümü çoğu kez geri verildi: beş seans sonra hisselerin yalnız %{x} endeksin önündeydi." if yuk else f"Düşüş çoğu kez sürdü: beş seans sonra hisselerin yalnız %{x} endeksin önündeydi."
    ne = f"{lo} katından çok" if hi > 50 else f"{lo}–{hi} katı"
    ornek = f"Örnekler: {b.country} borsasının en büyük {S['say']} hissesinde, {tr.day(S['ilk'])} gününden beri, endeksin üstüne tipik ayrışmasının {ne} çıkılan {tr.fmt(g['n'], 0)} gün." if yuk else \
        f"Örnekler: {b.country} borsasının en büyük {S['say']} hissesinde, {tr.day(S['ilk'])} gününden beri, endeksin altına tipik ayrışmasının {ne} inilen {tr.fmt(g['n'], 0)} gün."
    return U.table("Böyle günlerden sonra ne oldu?", [U.col("h", "Ne zaman"), U.col("n", "Örnek", "int"), U.col("m", "Tipik fark", "pct", tip="Hissenin endeksten farkı, ortanca: örneklerin yarısı bunun üstünde, yarısı altında kaldı"), U.col("o", "Ortalama fark", "pct", tip="Hissenin endeksten farkı, ortalama; birkaç uç örnek çekebilir"),
                                                       U.col("u", "Endeksin önünde", "pc", dec=0, tip="Hissenin endeksten iyi gittiği örneklerin payı; 50 yazı tura demektir")], rows, nosort=True, search=False,
                   note=f"{s} {ornek} Geçmişin sıklığıdır, bu hisse için bir tahmin değildir.")


def _olaylar(z: dict) -> Optional[dict]:
    """BIST'te aynı tür olaylardan sonra ne oldu: olay sınamasının (OLAY) saklanan özeti."""
    ks = list(dict.fromkeys(k for q in z["kanit"] + z["bilgi"] for k in _olay_turu(q, z["ret"])))
    x = next((x for x in (cache.read(k) for k in mdb.col("SELECT k FROM kv WHERE k>='strat:olaylar:' AND k<'strat:olaylar;' ORDER BY fetched DESC LIMIT 3")) if x and "bilanco" in x[0].get("k", {}) and not x[0].get("last")), None)
    if not ks or not x:
        return None
    rows = []
    for k in ks:
        q = x[0]["k"].get(k) or {}
        g = lambda w, j: (q.get("r", {}).get(w) or [None] * 4)[j]
        if q.get("n"):
            rows.append({"k": T.EVENTS[k].name, "n": q["n"], "g": g("gun", 1), "s1": g("sonra1", 1), "s5": g("sonra5", 1), "s": g("sonra20", 1), "u": g("sonra20", 2), "_cmd": f"OLAY t={k}"})
    if not rows:
        return None
    return U.table("Benzer olaylardan sonra ne oldu?", [U.col("k", "Olay"), U.col("n", "Örnek", "int"), U.col("g", "O gün", "pct"), U.col("s1", "Ertesi gün", "pct"), U.col("s5", "5 gün", "pct"), U.col("s", "20 gün", "pct"), U.col("u", "Endeksin önünde", "pc", dec=0, tip="20 gün sonra endeksten iyi olan örneklerin payı; 50 yazı tura demektir")],
                   rows, nosort=True, search=False, note="Borsa İstanbul'da 2021'den beri. Hissenin endeksten farkı, ortanca. Ayrıntısı ve örnekleri `OLAY` ekranında.")


def _olay_turu(q: dict, ret: float) -> List[str]:
    if q["k"] in OLAY:
        return [OLAY[q["k"]]] if not (q["k"] == "gerial" and not q["guc"]) else []
    if q["k"] == "sermaye":
        return ["bedelsiz"] if q["ad"].startswith("Bedelsiz") else ["bedelli"] if q["ad"].startswith("Bedelli") else []
    if q["k"] == "sinir":
        return ["tavan" if ret > 0 else "taban"]
    if q["k"] == "endeks":
        return [("giris" if q["yon"] > 0 else "cikis") + ("30" if "BIST 30" in q["ad"] else "")]
    return []


def _sert(c, r: dict, A: B.Alan, kod: str) -> dict:
    """Son bir yılın en sert günleri ve olası nedenleri."""
    def f():
        out = []
        for d, _ in X.sert(r):
            q = X.neden(r, d)
            if q:
                out.append([q["d"], q["ret"], q["pay"]["kendi"], q["kat"], str(q["kisa"]), q["guc"], bool(q["kanit"] and q["kanit"][0]["k"] == "haber")])
        return out
    bas = mdb.val("SELECT MAX(fetched) FROM kv WHERE k>=? AND k<?", f"news:s:gun:{r['sym']}:", f"news:s:gun:{r['sym']};", default=0)          # başlık geldikçe neden de değişir
    xs = c.daily(f"sektor:neden:{r['sym']}", f"2:{A.days[-1]}:{int(bas)}", f)
    rows = [{"d": d, "ret": ret, "k": k, "kat": kat, "n": U.cell(dil.Ham(n) if h else n, "" if g else "Neden sayılacak bir kanıt bulunamadı", TON[g]), "_cmd": X.komut(r["sym"], d)} for d, ret, k, kat, n, g, h in xs]
    return U.table("Son bir yılın en sert günleri", [U.col("d", "Gün", "date"), U.col("ret", "Değişim", "pct"), U.col("k", "Şirkete özgü", "pct"), U.col("kat", "Olağanın katı", "x", dec=1, tip="Şirkete özgü bölüm ÷ hissenin olağan günlük dalgası"), U.col("n", "Olası neden")], rows,
                   nosort=True, search=False, limit=10, empty="Hissenin bir yıllık fiyatı yok", note="Bir güne tıklayınca o günün nedenleri açılır; haber başlıkları o gün açılınca aranır.")


def _basliklar(r: dict, z: dict, b: borsa.Borsa) -> dict:
    w = X.pencere(b, z["onceki"], z["d"])
    seen: Dict[str, dict] = {}
    for h in X._gunun(r, z["d"]) + X.gecenler(r, [h for h in X.arsiv() if w.onceki < h["ts"] <= w.sonraki]):
        seen.setdefault(tr.fold(h["title"])[:70], h)
    ad = X._adlari(r)
    xs = sorted(seen.values(), key=lambda h: (-X.anlatan(r, z, h, w, ad), -h["ts"]))
    return U.items("O günün başlıkları", [{"ts": h["ts"], "title": h["title"], "tag": h.get("name") or "", "url": h.get("url") or ""} for h in xs], days=False, limit=10,
                   empty="O güne ait başlık bulunamadı.", note="Önceki kapanıştan sonraki açılışa kadar çıkan, adında şirket geçen haberler; hareketi anlatanlar önce." if xs else "")


# === liste =====================================================================================================================
def _liste(c):
    g = c.opt("g", "Görünüm", [("hareket", "Olağan dışı hareketler"), ("olcu", "Hangi haber oynatıyor?")], "hareket")
    if g == "olcu":
        return _olcu(c)
    v = _tarih(c)
    c.args = [a for a in c.args if a != v]
    b = pick(c, ev.ev().id)
    artan(c)
    if v:
        c.p["d"] = v
    if b.id != "TR":
        foreign(b)
    A = B.alan(b.id)
    if len(A.days) < 30:
        raise NoData(f"{b.country} hisselerinin fiyat geçmişi daha inmedi", "Geçmiş arkada iner; ilerleme `SRC` ekranında.")
    d = _gun(c, A.days) or A.days[-1]
    _takvim(c, A.days, d)
    c.sub = f"{b.country} · {tr.day(d)} {gun.weekday(d)}"
    c.src("Borsa İstanbul" if b.id == "TR" else b.name, d, "eod" if d == A.days[-1] else "")
    T_ = O.tara(b.id, d)
    if not T_ or not T_["n"]:
        raise NoData(f"{b.country} için o günün fiyatları yok", "Önceki günü seç.")
    n, bek = T_["n"], T_["taban"]
    say = sum(1 for q in T_["rows"] if q[3] >= X.OLAGAN)
    Z = X.toplu([B._sym(b.id, q[0]) for q in T_["rows"][:max(25, min(say, 40))]], d)
    xs = sorted(Z.items(), key=lambda q: -(q[1]["kat"] or 0))
    rows = [satir(s, z, d if d != A.days[-1] else None) for s, z in xs]
    sert = [(s, z) for s, z in xs if (z["kat"] or 0) >= X.OLAGAN]
    bos = [s for s, z in sert if not z["guc"]]
    ara = X.hazirla(bos, d) if bos and d >= A.days[-10] else False
    s = f"İşlemi çok {n} hissenin {say} tanesi kendi olağan dalgasının iki katından çok oynadı; sıradan bir günde bu sayı {tr.fmt(bek, 0)} olurdu."
    s += " Hisse seçmenin önemli olduğu, hareketli bir gün." if say > 1.5 * bek else " Hisseler piyasayla birlikte gitti: sakin bir gün." if say < 0.6 * bek else " Olağan bir gün."
    if sert:
        s += f" Aşağıdaki {len(sert)} sert hareketin {len(sert) - len(bos)} tanesinin olası nedeni biliniyor." if len(bos) < len(sert) else f" Aşağıdaki {len(sert)} sert hareketin hiçbirine bir neden bulunamadı."
    return [U.note(s, title=f"{b.country}: hangi hisse, neden?"),
            U.table("En olağan dışı hareketler", kolonlar(), rows, sort=["kat", -1], limit=25, note=("Eksik nedenler için başlıklar aranıyor; gelince ekran kendiliğinden yenilenir. " if ara else "") + "Bir satıra tıklayınca hareketin hesabı ve bütün kanıtlar açılır. Olağan dalga: piyasa ve sektör ayıklanınca hissenin kendi başına tipik günlük oynaması.")]


def kolonlar() -> List[dict]:
    return [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("ret", "Değişim", "pct", heat=True), U.col("kendi", "Şirkete özgü", "pct", nm=True, tip="Piyasa, sektör ve kur çıkınca kalan bölüm"),
            U.col("kat", "Olağanın katı", "x", dec=1, tip="Şirkete özgü bölüm ÷ hissenin olağan günlük dalgası"), U.col("neden", "Olası neden"), U.col("guc", "Güç", tip="Güçlü, orta ya da zayıf: bu tür haberin fiyatı ne sıklıkta oynattığına göre. Boşsa bilinen bir neden yok", nm=True)]


def satir(sym: str, z: dict, d: Optional[int]) -> dict:
    r = inst.get(sym) or {"code": sym, "name": ""}
    return {"code": U.link(r["code"], sym), "name": haberad.kisa(r["name"] or "") if r["kind"] != "EQ" else r["name"], "ret": z["ret"], "kendi": z["pay"]["kendi"], "kat": z["kat"], "neden": hucre(z), "guc": U.cell(X.GUC.get(z["guc"]), "", TON[z["guc"]]) if z["guc"] else None, "_cmd": X.komut(sym, d)}


def hucre(z: dict) -> dict:
    """Tablolardaki neden hücresi: kısa neden, ipucunda tek cümlelik yanıt, tıklayınca o günün ekranı."""
    return U.cell(z["kisa"], "" if isinstance(z["kisa"], dil.Ham) else z["cumle"], "" if z["guc"] >= 2 else "mute")


# === ölçüm =====================================================================================================================
def _olcu(c):
    try:
        x = O.olcu(8)
    except FetchError as e:
        raise NoData("Ölçüm hesaplanamadı", e.message())
    if not x or not x["rows"]:
        raise NoData("Ölçüm hazırlanıyor", "Bir yılın bildirimleri fiyatlarla eşleniyor; birkaç saniye sürer ve ekran kendiliğinden dolar.")
    c.src("KAP", x["son"])
    c.src("Borsa İstanbul", x["son"], "eod")
    t = x["taban"]
    en, az = x["rows"][0], [r for r in x["rows"] if r["pay"] < t["pay"] + 2]
    s = f"Fiyatı en sık oynatan haber: “{en['ad']}”. Geldiği seansların %{tr.suf(tr.fmt(en['pay'], 0), 'nde')} hisse olağandışı oynadı; sıradan bir günde bu oran %{tr.fmt(t['pay'], 0)}."
    s += f" {len(az)} haber türü ise sıradan bir günden farksız."
    rows = [{"ad": r["ad"], "n": r["n"], "pay": r["pay"], "kat": r["pay"] / t["pay"], "ust": r["ust"], "alt": r["alt"], "orta": r["orta"], "guc": U.cell(X.GUC.get(g), "", TON[g]) if g else U.cell("sayılmaz", "", "mute"), **({"_cmd": f"OLAY t={q}"} if q else {})} for r in x["rows"] for q in [_olay_ad(r)] for g in [_guc(r["pay"])]]
    rows.append({"ad": t["ad"], "n": t["n"], "pay": t["pay"], "kat": 1.0, "ust": t["ust"], "alt": t["alt"], "orta": t["orta"], "guc": None, "_pin": True, "_s": "hot"})
    return [U.note(s, title="Hangi haber fiyatı gerçekten oynatıyor?"),
            U.table("Haber türleri, en çok oynatandan", [U.col("ad", "Haber"), U.col("n", "Örnek", "int"), U.col("pay", "Olağandışı oynayan", "pc", dec=0, tip="Haberin girdiği seansların yüzde kaçında hisse piyasadan iki olağan dalgadan çok ayrıştı", heat=True), U.col("kat", "Sıradan günün katı", "x", dec=1),
                                                          U.col("ust", "Yukarı", "pc", dec=0, nm=True), U.col("alt", "Aşağı", "pc", dec=0, nm=True), U.col("orta", "Tipik fark", "pct", tip="Hissenin o seans endeksten farkı, ortanca"), U.col("guc", "Güç")], rows, sort=["pay", -1], limit=50, search=False,
                    note=f"Borsa İstanbul, {tr.day(x['ilk'])} ile {tr.day(x['son'])} arası: orada her bildirimin saati ve konusu bilinir. Örneği 15 taneden az olan türler yazılmaz. Olağandışı: hissenin endeksten farkı, önceki 60 seanstaki tipik farkının iki katından çok. Öteki borsalarda güç aynı mantıkla, bildirimin türüne göre verilir. Haberin geldiği gün oynayan fiyat, haberin nedeni olduğunu kanıtlamaz; aradaki fark ne kadar büyükse o kadar güçlü bir ipucudur.")]


def _olay_ad(r: dict) -> str:
    """Haber türünün olay sınamasındaki karşılığı: tıklayınca sonraki günlerde ne olduğu açılır."""
    return OLAY.get(r["tur"], "") if r["tur"] != "gerial" or "program" in r["ad"] else ""


def _guc(pay: float) -> int:
    return 3 if pay >= 20 else 2 if pay >= 14 else 1 if pay >= 9 else 0

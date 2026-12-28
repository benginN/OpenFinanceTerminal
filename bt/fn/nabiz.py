"""NABIZ: bilanço gelmeden işler nasıl. Şirketlerin KAP'ta her ay bildirdiği sayılar ve sektörün kartlı harcaması."""
from __future__ import annotations

from typing import List, Optional

from ..core import tr
from ..core.db import mdb
from ..core.errors import NoData
from ..dil import Ham
from ..model import kart as K
from ..model import nabiz as N
from . import _banka, fn
from . import ui as U
from ._ortak import ago
from .piyasa import name

CEYREK = {3: "Birinci çeyrek", 6: "İkinci çeyrek", 9: "Üçüncü çeyrek", 12: "Dördüncü çeyrek"}
GECEN = {3: "birinci çeyrek", 6: "ikinci çeyrek", 9: "üçüncü çeyrek", 12: "dördüncü çeyrek"}
HIZ = 3.0                        # puan; iki çeyreğin büyümesi arasında bundan çok fark varsa hız değişmiştir
AYNI = 0.5                       # %; bundan küçük değişim “aynı kaldı” yazılır
GUC = {"guclu": "Güçlü", "orta": "Orta", "zayif": "Zayıf", "": "Sınanamadı"}
GUC_TIP = "Çeyreklik gerçek harcama büyümesi ile şirketin gerçek satış büyümesinin sıra korelasyonu: 1 hep birlikte, 0 ilgisiz. 0,6 ve üstü güçlü, 0,3'ten azı zayıf sayılır"
GERCEK = "Enflasyondan arındırılmış yıllık değişim"


def _p(x: float) -> str:
    return tr.fmt(abs(x), 1)


def _ay(ay: int) -> str:
    return tr.AYLAR[ay % 100 - 1]


def _mik(v: float, birim: str) -> str:
    b = tr.big(v)
    return tr.pct(v, 1) if birim == "%" else f"{b} TL" if birim == "TL" else f"{b} ton" if birim == "ton" else f"{b} km" if birim == "km" else b


def cumle(x: dict) -> str:
    """Ayın değişimi, TL ise enflasyondan arındırılmışı ve çeyreğin gidişi. Eşikler: %0,5'ten küçük değişim aynı sayılır; iki çeyreğin farkı 3 puansa hız değişmiştir."""
    o, a, s = x["olcu"], _ay(x["ay"]), []
    v, g, gercek, tl = x["v"], x["g"], x["gercek"], x["olcu"].birim == "TL"
    if o.birim == "%":
        return (f"{a} ayında {o.soz} {_mik(v, '%')}." if g is None else f"{a} ayında {o.soz} {_mik(v, '%')}; geçen yılın aynı ayıyla aynı." if abs(g) < AYNI else
                f"{a} ayında {o.soz} {_mik(v, '%')}; geçen yılın aynı ayından {_p(g)} puan yüksek." if g > 0 else f"{a} ayında {o.soz} {_mik(v, '%')}; geçen yılın aynı ayından {_p(g)} puan düşük.")
    if g is not None:
        b = _mik(v, o.birim)
        s.append(f"{a} ayında {o.soz} bir yıl öncesiyle aynı kaldı ({b})." if abs(g) < AYNI else
                 f"{a} ayında {o.soz} bir yıl öncesine göre %{_p(g)} arttı ({b})." if g > 0 else f"{a} ayında {o.soz} bir yıl öncesine göre %{_p(g)} azaldı ({b}).")
    elif x["tg"] is not None:
        g, gercek, b = x["tg"], x["tgercek"], _mik(x["t"], o.birim)
        s.append(f"Yılbaşından {a} ayının sonuna kadar {o.soz} bir yıl öncesine göre %{_p(g)} arttı ({b})." if g > 0 else f"Yılbaşından {a} ayının sonuna kadar {o.soz} bir yıl öncesine göre %{_p(g)} azaldı ({b}).")
    if not s:
        return f"{a} ayında {o.soz} {_mik(v, o.birim)}. Geçen yılın aynı ayı arşivde yok; yıllık değişim hesaplanamıyor."
    if gercek is not None:
        s.append("Enflasyon düşülünce geçen yılla aynı düzeyde." if abs(gercek) < AYNI else f"Enflasyon düşülünce bu %{_p(gercek)} artış demek." if gercek > 0 else f"Enflasyon düşülünce bu %{_p(gercek)} azalış demek.")
    q, q0 = x["qg"], x["q0g"]
    if q is None or (q0 is None and len(x["aylar"]) < 2):
        return " ".join(s)
    c, y = CEYREK[x["p"] % 100], tr.pct(q, 1, True)
    if q0 is None:
        s.append(f"{c} şimdiye dek enflasyon düşülünce geçen yıla göre {y}." if tl else f"{c} şimdiye dek geçen yıla göre {y}.")
        return " ".join(s)
    c0, y0, fark = GECEN[x["p0"] % 100], tr.pct(q0, 1, True), round(round(q, 1) - round(q0, 1), 1)          # okuyan ekrandaki iki sayıyı çıkarır; eşik de onlara bakar
    if tl:
        s.append(f"{c} şimdiye dek enflasyon düşülünce geçen yıla göre {y}; {c0} {y0} idi: hız kesiliyor." if fark <= -HIZ else f"{c} şimdiye dek enflasyon düşülünce geçen yıla göre {y}; {c0} {y0} idi: hızlanıyor." if fark >= HIZ else
                 f"{c} şimdiye dek enflasyon düşülünce geçen yıla göre {y}; {c0} {y0} idi: hız aynı.")
    else:
        s.append(f"{c} şimdiye dek geçen yıla göre {y}; {c0} {y0} idi: hız kesiliyor." if fark <= -HIZ else f"{c} şimdiye dek geçen yıla göre {y}; {c0} {y0} idi: hızlanıyor." if fark >= HIZ else
                 f"{c} şimdiye dek geçen yıla göre {y}; {c0} {y0} idi: hız aynı.")
    return " ".join(s)


def kart_cumle(code: str, r: dict, son: float) -> str:
    """Sektörün harcaması ve bunun şirketin satışını ne kadar anlattığı."""
    s = r["s"]
    a = (f"Türkiye'de {s.soz} son dört haftada enflasyondan arındırılmış %{_p(son)} arttı." if son >= AYNI else f"Türkiye'de {s.soz} son dört haftada enflasyondan arındırılmış %{_p(son)} azaldı." if son <= -AYNI else
         f"Türkiye'de {s.soz} son dört haftada enflasyondan arındırılmış olarak geçen yılla aynı.")
    k = tr.fmt(r["r"], 2)
    if not r["guc"]:
        b = f"{code} için yalnız {r['n']} çeyrek var; harcamanın satışı izleyip izlemediği sınanamıyor."
    elif r["koptu"]:
        b = f"Geçmişte {code} satışıyla birlikte hareket ediyordu (ilişki {k}), son üç yılda bu bağ görünmüyor ({tr.fmt(r['r3'], 2)}): bugünkü değişimi satışa taşıma."
    elif r["guc"] == "guclu":
        b = f"Geçmişte {code} satışıyla büyük ölçüde birlikte hareket etti (ilişki {k}; 1 tam uyum)."
    elif r["guc"] == "orta":
        b = f"{code} satışıyla ilişkisi orta ({k}; 1 tam uyum): yönü anlatır, büyüklüğü anlatmaz."
    else:
        b = f"{code} satışıyla ilişkisi zayıf ({k}; 1 tam uyum): bu şirkete gösterge sayılmaz."
    return " ".join((a, b))


def _dg(g: Optional[float], birim: str = "") -> str:
    return "" if g is None else f"{tr.fmt(g, 1, True)} puan" if birim == "%" else tr.pct(g, 1, True)


def _kart(c, code: str) -> List[dict]:
    r, s = K.iliski(code), K.SIRKET[code]
    b = K.buyume(s.sid)
    if not b:
        return []
    c.src("TCMB", b[-1][0], "")
    out: List[dict] = []
    if r:
        out.append(U.note(kart_cumle(code, r, b[-1][1])))
    g = [x for x in b if x[0] >= ago(years=3)]
    v = r["v"][-12:] if r else []
    h = r["h"] if r else {}
    son = max(h) if h else 0
    ps = [v[0][0]] if v else []
    while ps and ps[-1] < max(son, v[-1][0]):          # tablosu eksik çeyrek de yerinde durur, eksen atlamaz
        ps.append(N._once(ps[-1], -3))
    out.append(U.row(U.line(f"{s.ad} harcaması, gerçek yıllık değişim", [U.series("Son 4 hafta", [x[0] for x in g], [x[1] for x in g], color=1)], f="pct", h=220, zero=True, refs=[(0, "geçen yılla aynı")],
                            note="Banka ve kredi kartı harcaması, TCMB. Dört haftanın toplamı 52 hafta öncesiyle karşılaştırılır; bayram haftaları kaydığında çizgi oynar."),
                     U.bars("Harcama ve şirketin satışı, gerçek yıllık değişim", [tr.month(N._once(p, -r["kay"]), True) for p in ps], [{"name": "Sektörün harcaması", "v": [h.get(p) for p in ps], "color": 1}, {"name": Ham(code), "v": [{x[0]: x[2] for x in v}.get(p) for p in ps], "color": 2}], f="pct", h=220,
                            note=" ".join(["Her sütun, yazan ayda biten çeyrektir; sonuncusunun satışı bilanço gelince dolar."] + ([f"{code} hesap yılını {tr.AYLAR[(11 + r['kay']) % 12]} ayında kapatır: çeyrekleri takvimden {r['kay']} ay sonra biter, harcama da ona göre toplandı."] if r["kay"] else []))) if v else None))
    return out


def _cey(p: int) -> str:
    return f"{p // 100} {'I II III IV'.split()[p % 100 // 3 - 1]}. çeyrek"


def _sirket(c) -> List[dict]:
    code = c.code
    x = None
    if code in N.SIRKET:
        ol = N.SIRKET[code][1]
        k = c.opt("o", "Ölçü", [(o.k, o.ad) for o in ol], N.ANA[code]) if len(ol) > 1 else N.ANA[code]
        x = N.ozet(code, k) or N.ozet(code)
    if not x:
        kart = _kart(c, code) if code in K.SIRKET else _banka.haftalik(c) if c.r.get("sector") == _banka.B.SEKTOR else []
        if kart and code not in K.SIRKET:
            c.sub = "bütün bankaların toplamı"
        if not kart:
            raise NoData(f"{code} her ay düzenli sayı bildirmiyor", "Bildiren şirketler ve sektörlerin kartlı harcaması `NABIZ` ekranında; üç aylık satış ve kâr `FA` ekranında." if code not in N.SIRKET else "Aylık bildirimleri daha okunmadı; arka planda sırayla okunuyor. Durumu `SRC` ekranında.")
        return kart + [_cikis(code)]
    o, s, tl = x["olcu"], x["s"], x["olcu"].birim == "TL"
    c.sub = tr.month(x["ay"])
    c.src("KAP", mdb.val("SELECT d FROM kap WHERE idx=?", x["idx"]) or None, "")
    out: List[dict] = [U.note(cumle(x))]
    sat = N.satis(code, x["p0"])
    q = x["q"]
    out.append(U.tiles([(f"{o.ad}, {tr.month(x['ay'])}", x["v"], "pc" if o.birim == "%" else "big", f"geçen yıla göre {_dg(x['g'], o.birim)}" if x["g"] is not None else "", "str", "Şirketin KAP'ta bildirdiği sayı; dokununca bildirimi açılır", f"KAP {x['idx']}"),
                        ("Enflasyondan arındırılmış", x["gercek"], "pct", "ayın yıllık değişimi", "str", GERCEK) if x["gercek"] is not None else None,
                        (f"{CEYREK[x['p'] % 100]}, şimdiye dek", x["qg"], "pct", f"enflasyondan arındırılmış, {q['n']} ay" if tl else f"{q['n']} ay, bir yıl öncesine göre", "str", "Süren çeyreğin bildirilmiş aylarının toplamı, geçen yılın aynı aylarıyla") if x["qg"] is not None else None,
                        (f"{CEYREK[x['p0'] % 100]}", x["q0g"], "pct", f"satış {tr.pct(sat['reel'], 1, True)}, gerçek" if sat and sat["reel"] is not None else "", "str", "Geçen çeyreğin üç ayı, bir yıl öncesine göre; altında aynı çeyreğin satış büyümesi", f"{code} FA") if x["q0g"] is not None else None,
                        ("Yılbaşından bu yana", x["tg"], "pct", (f"{tr.big(x['t'])} TL; gerçek {tr.pct(x['tgercek'], 1, True)}" if x["tgercek"] is not None else tr.big(x["t"])) if x["t"] else "", "str", "Ocaktan bu ayın sonuna, geçen yılın aynı dönemine göre") if x["tg"] is not None else None]))
    son = s[-13:]
    out.append(U.bars(f"{o.ad}, ay ay", [tr.month(m.ay, True) for m in son], [{"name": "Geçen yılın aynı ayı", "v": [m.v0 for m in son], "color": "mute"}, {"name": "Bu yıl", "v": [m.v for m in son], "color": 1}], f="pc" if o.birim == "%" else "big", h=230,
                      note="Şirket yalnız yılbaşından bu yana toplamı bildirir; ay, art arda iki toplamın farkıdır." if N.SIRKET[code][1][0].bicim == "birikim" else None))
    if o.birim != "%":
        cy, prim = [z for z in N.ceyrekler(code, x) if z["d"] or z["s"]], tl and o.k == "prim"
        R = [{"p": _cey(z["p"]) + (f" ({z['n']} ay)" if z["n"] < 3 else ""), "v": (z["d"] or {}).get("v"), "g": (z["d"] or {}).get("g"), "r": N.gercek((z["d"] or {}).get("g"), N.ceyrek_aylari(z["p"], x["ay"])) if tl else None,
              "s": (z["s"] or {}).get("v"), "tl": (z["s"] or {}).get("tl"), "reel": (z["s"] or {}).get("reel")} for z in cy[::-1]]
        out.append(U.table("Çeyrek birikimi ve o çeyreğin satışı", [U.col("p", "Çeyrek"), U.col("v", o.ad, "big"), U.col("g", "Yıllık", "pct", nm=tl), U.col("r", "Yıllık, gerçek", "pct", tip=GERCEK) if tl else None] + (
            [U.col("s", "Kazanılmış prim, TL", "big"), U.col("tl", "Kazanılmış prim, yıllık", "pct", nm=True), U.col("reel", "Kazanılmış prim, gerçek", "pct", tip=GERCEK)] if prim else
            [U.col("s", "Satış, TL", "big"), U.col("tl", "Satış, yıllık", "pct", nm=True), U.col("reel", "Satış, gerçek", "pct", tip=GERCEK)]), R,
            note="Aylık bildirilen, yazılan primdir; poliçe süresine yayılarak gelire (kazanılmış prime) dönüşür. Bugünkü artış ya da azalış bilançoya aylar içinde yansır." if prim else
            f"Satış bilançodan gelir ve çeyrek bitince 5 – 10 hafta sonra açıklanır; {o.soz} o boşluğu doldurur. İkisi aynı şey değildir: satışta fiyat, kur ve öteki gelirler de vardır."))
    hep = [y for y in (N.ozet(code, z.k) for z in N.SIRKET[code][1]) if y]
    if len(hep) > 1:
        out.append(U.table(f"{tr.month(x['ay'])}: bildirilen bütün sayılar", [U.col("ad", "Ölçü"), U.col("v", "Ay"), U.col("v0", "Geçen yıl", nm=True), U.col("g", "Yıllık"), U.col("q", "Çeyrek şimdiye dek", "pct"), U.col("t", "Yılbaşından bu yana", "pct")],
                           [{"ad": y["olcu"].ad, "v": _deger(y, y["v"]), "v0": _deger(y, y["v0"]), "g": _dg(y["g"], y["olcu"].birim), "q": (y["q"] or {}).get("g"), "t": y["tg"]} for y in hep if y["ay"] == x["ay"]],
                           note="Şirket sayıları yuvarlayarak yazar; yıllık değişim, daha ince olduğu için onun bildirdiği yüzdedir." if any(y["g"] is not None and y["v0"] and y["olcu"].birim != "%" and abs((y["v"] / y["v0"] - 1) * 100 - y["g"]) >= 0.2 for y in hep) else None))
    if code in K.SIRKET:
        out += _kart(c, code)
    return out + [_cikis(code)]


def _cikis(code: str) -> dict:
    return U.note(f"Üç aylık satış ve kâr: `{code} FA` · bilanço günü ve beklenti: `{code} ERN` · bütün şirketler ve sektörler: `NABIZ`")


def _deger(y: dict, v: Optional[float]) -> str:
    return "" if v is None else _mik(v, y["olcu"].birim)


def _asil(x: dict) -> Optional[float]:
    """Konuşulacak yıllık değişim: TL ile bildirilende enflasyondan arındırılmış, adette kendisi."""
    return x["gercek"] if x["olcu"].birim == "TL" else x["g"]


def _genel_cumle(H: List[dict], k: list) -> str:
    """Şirketlerin kaçı geçen yılın üstünde, uçlar kim, kartlı harcama hangi sektörde büyüyor. Eşik: %0,5'ten küçük değişim ne artış ne azalış sayılır."""
    v, s = [(x, g) for x in H for g in [_asil(x)] if g is not None], []
    ay = max((x["ay"] for x, _ in v if sum(1 for y, _ in v if y["ay"] == x["ay"]) >= 4), default=0)          # ayın ilk günlerinde yeni ayı bir iki şirket bildirmiştir; ayları karıştırma
    if ay:
        v, a = [q for q in v if q[0]["ay"] == ay], tr.month(ay)
        n, m = sum(1 for _, g in v if g >= AYNI), sum(1 for _, g in v if g <= -AYNI)
        (u, gu), (z, gz) = max(v, key=lambda q: q[1]), min(v, key=lambda q: q[1])
        s.append(f"{a}: aylık sayısı geçen yılla karşılaştırılabilen {len(v)} şirketten {n} tanesi büyüyor, {m} tanesi küçülüyor. En çok büyüyen {u['code']} ({u['olcu'].soz} {tr.pct(gu, 1, True)}), en çok küçülen {z['code']} ({z['olcu'].soz} {tr.pct(gz, 1, True)})." if gz < 0 < gu else
                 f"{a}: aylık sayısı geçen yılla karşılaştırılabilen {len(v)} şirketten {n} tanesi büyüyor, {m} tanesi küçülüyor.")
    if len(k) >= 2:
        a, b = max(k, key=lambda q: q[1]), min(k, key=lambda q: q[1])
        s.append(f"Kartlı harcamada son dört haftanın en iyisi {a[0].ad} ({tr.pct(a[1], 1, True)}), en kötüsü {b[0].ad} ({tr.pct(b[1], 1, True)}).")
    if s:
        s.append("TL ile ölçülenlerin hepsi enflasyondan arındırılmıştır.")
    return " ".join(s)


def _genel(c) -> List[dict]:
    H = N.hepsi()
    k = [(s, b[-1][1], b) for s in K.SEKTOR for b in [K.buyume(s.sid)] if b]
    if not H and not k:
        raise NoData("Aylık sayılar daha okunmadı", "KAP bildirimleri arka planda sırayla okunuyor; durumu `SRC` ekranında.")
    out: List[dict] = []
    s = _genel_cumle(H, k)
    if s:
        out.append(U.note(s))
    if H:
        c.src("KAP", max(mdb.val("SELECT d FROM kap WHERE idx=?", x["idx"]) or 0 for x in H) or None, "")
        R = []
        for x in H:
            sat = N.satis(x["code"], x["p0"])
            R.append({"code": x["code"], "ad": Ham(name(x["code"])), "olcu": f"{x['olcu'].ad}, TL" if x["olcu"].birim == "TL" else x["olcu"].ad, "ay": x["ay"], "v": x["v"], "g": x["g"], "r": _asil(x), "q": x["qg"], "q0": x["q0g"], "t": x["tgercek"] if x["olcu"].birim == "TL" else x["tg"], "s": (sat or {}).get("reel"), "sp": [m.v for m in x["s"][-13:]]})
        out.append(U.table("Şirketlerin aylık sayıları", [U.col("code", "Kod", "sym"), U.col("ad", "Ad", nm=True), U.col("olcu", "Ne"), U.col("ay", "Ay", "ym", nm=True), U.col("v", "Değer", "big"), U.col("g", "Yıllık", "pct", nm=True), U.col("r", "Gerçek", "pct", tip="Ayın yıllık değişimi; TL ile bildirilenlerde enflasyondan arındırılmış. Sağındaki sütunlar da öyledir"),
                                                           U.col("q", "Çeyrek şimdiye dek", "pct", nm=True), U.col("q0", "Geçen çeyrek", "pct", nm=True), U.col("t", "Yılbaşından", "pct", nm=True), U.col("s", "Geçen çeyrek satış, gerçek", "pct", nm=True, tip="Son bilançodaki çeyrek satışının enflasyondan arındırılmış yıllık değişimi"), U.col("sp", "Seyir", "spark", nm=True)],
                           R, sort=["r", -1], cmd="{code} NABIZ", note="KAP'ta her ay sayı bildirip okunabilir biçimde yayımlayan şirketler. Geçen yılın aynı ayı ne bildirimde ne arşivde varsa değişim boş kalır."))
    if k:
        c.src("TCMB", max(q[2][-1][0] for q in k), "")
        out.append(U.line("Sektörlerin kartlı harcaması, gerçek yıllık değişim", [U.series(q[0].ad, [z[0] for z in q[2] if z[0] >= ago(years=2)], [z[1] for z in q[2] if z[0] >= ago(years=2)], color=i + 1) for i, q in enumerate(k)], f="pct", h=280, zero=True, refs=[(0, "geçen yılla aynı")],
                          note="Banka ve kredi kartı harcaması, TCMB, haftalık. Son dört haftanın toplamı 52 hafta öncesiyle karşılaştırılır, TÜFE ile arındırılır."))
        R = []
        for q in k:
            for code in q[0].kod:
                r = K.iliski(code)
                if r:
                    R.append({"code": code, "ad": Ham(name(code)), "sek": q[0].ad, "h": q[1], "hq": r["h"].get(max(r["h"])), "s": r["v"][-1][2], "r": r["r"], "r3": r["r3"], "g": GUC[r["guc"]] if not r["koptu"] else "Son 3 yılda yok"})
        if R:
            out.append(U.table("Sektörün harcaması şirketin satışını izliyor mu?", [U.col("code", "Kod", "sym"), U.col("ad", "Ad", nm=True), U.col("sek", "Sektör", nm=True), U.col("r", "İlişki", "n2", tip=GUC_TIP), U.col("r3", "Son 3 yıl", "n2", nm=True, tip="Aynı ölçü, yalnız son 12 çeyrekle. Bu kadar az gözlemde 0,3 – 0,5 oynaması olağandır"), U.col("g", "Güç"),
                                                                                    U.col("h", "Harcama, 4 hafta", "pct", tip=GERCEK), U.col("hq", "Harcama, çeyrek", "pct", nm=True, tip="Süren çeyrek, şimdiye dek"), U.col("s", "Satış, son bilanço", "pct", tip=GERCEK)], R, sort=["r", -1], cmd="{code} NABIZ",
                               note="Harcama ülkenin bütünüdür, şirketin payını göstermez. İlişkisi zayıf ya da son üç yılda görünmeyen şirkette harcamadan satış çıkarma."))
    b = _banka.B.ozet()
    if b:
        out.append(U.note(" ".join((_banka.cumle(b), "Grafikleri: `SEKT Bankacılık`")), title="Bankaların haftalık nabzı"))
    return out


@fn("NABIZ", "Aylık nabız", "Hisse", opt=("EQ",), alias=("PULSE", "AYLIK"), topics=("eod",), refresh=900, ex="THYAO NABIZ",
    desc="Bilanço gelmeden işler nasıl: şirketlerin KAP'ta her ay bildirdiği yolcu, prim ve satış adedi; sektörlerin kartlı harcaması",
    only=("Aylık sayıları Borsa İstanbul şirketleri KAP'ta bildirir; yabancı şirketlerin aylık verisi terminalde yok.", "ERN FA N"))
def nabiz(c):
    return _sirket(c) if c.r else _genel(c)

"""WIRP: piyasa merkez bankasından hangi toplantıda ne bekliyor. Hesap bt/model/faizyol.py'dedir; ekran yalnız yazar."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..core import cal, tr
from ..core.errors import NoData
from ..model import ev
from ..model import faizyol as F
from . import fn
from . import ui as U

ADIM_NOT = "Olasılık 0,25 puanlık adım varsayar: beklenen değişim ÷ 0,25 puan."
KAY = {"vadeli": "Fed fonları vadelileri", "takas": "Gecelik faiz takasları", "anket": "Anket", "egri": "Devlet tahvili eğrisi"}
KAY_NOT = {"vadeli": "Fed fonları vadelilerinden.", "takas": "Gecelik faiz takası eğrisinden.", "anket": "Anketten.", "egri": "Devlet tahvili eğrisinden, yaklaşık."}
ANKET = {"USA": "New York Fed anketi", "EURO": "ECB para analistleri anketi", "GBR": "İngiltere Merkez Bankası'nın piyasa katılımcıları anketi", "TUR": "TCMB Piyasa Katılımcıları Anketi"}
_f = lambda x: tr.pct(x, 2)


@fn("WIRP", "Faiz yolu", "Makro", alias=("FAIZYOL", "FAIZBEKLENTI", "FEDWATCH"), topics=("quotes", "snap"), refresh=600, ex="WIRP İngiltere",
    desc="Piyasa ABD, avro bölgesi, İngiltere ve Türkiye merkez bankalarının hangi toplantıda faizi kaç puan oynatmasını bekliyor; hesabı ve geçmişte ne kadar yanıldığı")
def wirp(c):
    """ABD: Fed fonları vadelileri; toplantı toplantı ayrıştırma F.ayristir'dedir. Vadeli fiyatı yoksa New York Fed'in anketi ve ABD Hazinesi eğrisi.
    İngiltere: aynı hesap, merkez bankasının yayımladığı gecelik faiz takası eğrisiyle.
    Avro bölgesi ve Türkiye: toplantı beklentisi ankettendir; tahvil eğrisi yalnız yaklaşık düzey verir."""
    u = c.opt("u", "Merkez bankası", [("USA", "ABD"), ("EURO", "Avro bölgesi"), ("GBR", "İngiltere"), ("TUR", "Türkiye")], F.ulke_of(ev.ev().ulke) or "USA")
    b = F.BANKA[u]
    F.tazele(u, 3)
    y = F.yol(u, 0)
    if not any(y.get(k) for k in ("ana", "anket", "egri")):
        raise NoData("Faiz beklentisi henüz alınmadı", " · ".join(F.sorunlar(u)) or "Arka planda iniyor; gelince ekran kendiliğinden açılır.")
    if F.iniyor(u):
        c.warn("Bir bölüm daha iniyor; gelince ekran kendiliğinden yenilenir.")
    c.sub = b.ad
    for s in F.sorunlar(u):
        c.warn(s)
    _kaynaklar(c, u, y)
    if (y["simdi"] or {}).get("bekleyen"):
        c.warn(f"{F.gun_adi(y['simdi']['bekleyen'])} kararı aylık resmî seriye henüz işlenmedi; bugünkü faiz karardan önceki değerdir.")
    gun = F.ppk(cal.today()) if u == "TUR" else [t.d for t in F.toplantilar(b.kod, cal.today())]
    if not gun or gun[-1] < F.ileri(cal.today(), 180):
        c.warn(f"Bankanın açıkladığı toplantı günleri {tr.day(gun[-1])} tarihinde bitiyor; sonrası programın yeni sürümüyle gelir." if gun else "Bankanın yeni toplantı günleri bu sürümde yok; yeni sürümle gelir.")
    soz = _soz(F.ilk_cumle(u, y), F.ufuk_cumlesi(y), F.zirve_cumlesi(y))
    out = [U.note(soz, "info") if soz else None, _karo(u, b, y), U.row(_grafik(u, b, y), [_toplantilar(u, y), _kararlar(u)], w=(1.15, 1)), _hesap(u, y), _dagilim(u, y), _degisti(u, y), _isabet(u, F.isabet(u, 0)), ozet_tablo(u, y), _baglar(u, y)]
    return [x for x in out if x]


def _kaynaklar(c, u: str, y: Dict[str, Optional[dict]]) -> None:
    ad = {"vadeli": "CNBC", "takas": "İngiltere Merkez Bankası", "anket": {"USA": "New York Fed", "EURO": "Avrupa Merkez Bankası", "GBR": "İngiltere Merkez Bankası", "TUR": "TCMB EVDS"}.get(u, ""), "egri": {"USA": "ABD Hazinesi", "TUR": "Borsa İstanbul"}.get(u, "Avrupa Merkez Bankası")}
    for k in ("ana", "anket", "egri"):
        x = y.get(k)
        if x:
            c.src(ad[x["k"]], x["d"], "eod", KAY[x["k"]].lower() if x["k"] != "vadeli" else "Fed fonları vadelileri")


def _karo(u: str, b: F.Banka, y: Dict[str, Optional[dict]]) -> dict:
    s, a, k = y["simdi"] or {}, y.get("ana"), y.get("anket")
    yon = F.uzak_yol(y) or {}
    ilk = ((a or k or {}).get("adim") or [None])[0]
    zir = F.zirve(a)
    ne = "" if not s else f"hedef {tr.fmt(s['alt'], 2)} – {tr.fmt(s['ust'], 2)}" if s.get("alt") is not None else f"son değişiklik {tr.day(s['degisti'])}"
    T = [("Bugünkü faiz", _f(s["v"]) if s else None, "str", ne, "str", b.faiz)]
    if ilk:
        n = (tr.to_date(ilk["d"]) - tr.to_date(cal.today())).days
        T.append(("Sıradaki toplantı", tr.day(ilk["d"]), "str", "bugün" if n == 0 else "yarın" if n == 1 else f"{n} gün sonra", "str", "Kararın açıklanacağı gün"))
        dag = _anket_ihtimal(ilk) if not a else []
        if a:
            T.append(("O toplantıda beklenen", _bp(ilk["bp"]), "str", _ihtimal(ilk), "str", ADIM_NOT))
        elif dag:
            T.append(("O toplantıda beklenen", dag[0], "str", dag[1] or None, "str", "Ankete katılanların o toplantı için verdiği olasılıkların ortalaması"))
        else:
            T.append(("O toplantıda beklenen faiz", _f(ilk["sonra"]), "str", "anket ortalaması" if u == "TUR" else "anketin orta yanıtı", "str", "Katılımcıların uygun ortalaması" if u == "TUR" else "Ankete katılanların yanıtlarının ortası (medyan)"))
    if yon.get("son") is not None:
        T.append(("12 ay sonrası", _f(yon["son"]), "str", _bp((yon["son"] - yon["bas"]) * 100), "str", f"{tr.day(yon['uf'])} için beklenen faiz ve bugünküne göre farkı. {KAY_NOT[yon['k']]}"))
    if zir:
        T.append(("Yolun en yüksek noktası" if zir[1] > a["bas"] else "Yolun en düşük noktası", _f(zir[1]), "str", tr.month(zir[0] // 100), "str", "Beklenen faizin yön değiştirdiği yer"))
    if k and k is not yon and k.get("son") is not None:
        T.append(("Ankette 12 ay sonrası", _f(k["son"]), "str", f"{tr.month(k['ay'])} anketi", "str", f"{ANKET[u]}: orta yanıt"))
    return U.tiles(T)


def _soz(*xs: str) -> str:
    """Tam cümleleri yan yana yazar; boş olan atlanır."""
    return " ".join(x for x in xs if x)


def _bp(x: float) -> str:
    return f"{tr.fmt(x, 1, True)} bp"


def _ihtimal(x: dict) -> str:
    """Hücre ve karo metni: artış %86 · indirim %22 · 0,50 artış %24"""
    k, p = F.olasilik(x["bp"])
    if k == 0:
        return "değişiklik beklenmiyor" if p < 2 else f"artış {tr.pct(p, 0)}" if x["bp"] > 0 else f"indirim {tr.pct(p, 0)}"
    m, ust = tr.fmt(k * .25, 2), tr.fmt((k + 1) * .25, 2)
    if p < 5:
        return f"{m} puan artış %100" if x["bp"] > 0 else f"{m} puan indirim %100"
    return f"{m} puan artış {tr.pct(100 - p, 0)}, {ust} puan {tr.pct(p, 0)}" if x["bp"] > 0 else f"{m} puan indirim {tr.pct(100 - p, 0)}, {ust} puan {tr.pct(p, 0)}"


def _grafik(u: str, b: F.Banka, y: Dict[str, Optional[dict]]) -> Optional[dict]:
    d, v = F.faiz_seri(u, 0)
    bugun = cal.today()
    bas = F.ileri(bugun, -330)
    i = next((k for k, x in enumerate(d) if x >= bas), len(d))
    gd, gv = list(d[max(0, i - 1):]), list(v[max(0, i - 1):])
    if u == "TUR":                                      # kaynak ay sonu düzeyini ayın ilk gününe yazar
        gd = [max(x, bas) for x in gd]
        if gd[1:2] == [bas]:                            # pencere tam bir ay sonuyla başlıyorsa önceki ay aynı güne düşer
            gd, gv = gd[1:], gv[1:]
    a, ay, k, e = y.get("ana"), y.get("ay"), y.get("anket"), y.get("egri")
    son = max([x["uf"] for x in (a, e) if x] + [F.ileri(bugun, 370)])
    ss = [U.series("Gerçekleşen", *U.thin(*_uzat(gd, gv, bugun), 400), kind="step", color=1)]
    if a:
        ss.append(U.series("Piyasanın beklediği", *F.basamak(bugun, a["bas"], a["adim"], son), kind="step", color=2, w=2, slack=900))
        if ay:
            ss.append(U.series(f"{tr.day(ay['d'], False)} günü beklenen", *F.basamak(bugun, F.duzey(ay["bas"], ay["adim"], bugun), ay["adim"], son), kind="step", color="mute", dash=True, slack=900))
    if e:
        n = [x for x in e["nokta"] if bugun < x[0] <= F.ileri(son, 200)]
        ss.append(U.series("Tahvil eğrisi, yaklaşık", [bugun] + [x[0] for x in n], [e["bas"]] + [x[1] for x in n], color=4, dash=True, slack=900))
    if k:
        kd, kv = F.basamak(bugun, k["bas"], k["adim"], son if u != "TUR" else k["adim"][-1]["d"] if k["adim"] else bugun)
        if u == "TUR":
            uzak = [x for x in k["uzak"] if x[0] > kd[-1]]
            kd, kv = kd + [x[0] for x in uzak], kv + [x[1] for x in uzak]
        ss.append(U.series("Anket", kd, kv, kind="line" if u == "TUR" else "step", color=3 if a else 2, dash=bool(a), w=0 if a else 2, slack=900))
        if not a and u != "TUR" and k["adim"] and "p25" in k["adim"][0]:
            for ad, z in (("Anketin alt çeyreği", "p25"), ("Anketin üst çeyreği", "p75")):
                ss.append(U.series(ad, *F.basamak(bugun, k["bas"], [{**x, "sonra": x[z]} for x in k["adim"]], son), kind="step", color="mute", dash=True, slack=900))
    ilk = ((a or k or {}).get("adim") or [None])[0]
    return U.line("Faiz: buradan nereye", ss, f="pc", dec=2, h=390, ranges=False, xf="ym", marks=[(bugun, "bugün", "mute")] + ([(ilk["d"], "sıradaki toplantı", "hot")] if ilk else []), note=_grafik_not(u, y))


def _uzat(d: List[int], v: List[float], son: int) -> Tuple[List[int], List[float]]:
    return (d + [son], v + [v[-1]]) if d and son > d[-1] else (d, v)


def _grafik_not(u: str, y: Dict[str, Optional[dict]]) -> str:
    if u == "USA":
        return "Basamak: her toplantıdan sonra beklenen gecelik faiz. Tahvil eğrisi yaklaşıktır, toplantıya ayrılmaz." if y.get("ana") else "Vadeli fiyatı bu kurulumda yok: toplantı beklentisi New York Fed'in anketinden, düzey ABD Hazinesi eğrisinden."
    if u == "EURO":
        return "Anket: sorulan ekonomistlerin orta yanıtı ve ortadaki yarısının aralığı. Tahvil eğrisi yaklaşıktır, içinde vade primi de vardır."
    if u == "GBR":
        return "Basamak: her toplantıdan sonra beklenen politika faizi. Anketin yanıtları takas eğrisinden eskidir; son karardan önce toplanmış olabilir."
    return _soz("Anket: sıradaki toplantılar, yıl sonu, 12 ve 24 ay sonrası için ortalama beklenti.", F.egri_anket_cumlesi(y))


def _toplantilar(u: str, y: Dict[str, Optional[dict]]) -> Optional[dict]:
    a, hf, ay, k, k1 = y.get("ana"), y.get("hafta"), y.get("ay"), y.get("anket"), y.get("anket1")
    es = lambda q, d: next((x for x in q["adim"] if x["d"] == d), None) if q else None
    bugun, R = cal.today(), []
    taslak = {t.d for t in F.toplantilar(F.BANKA[u].kod) if t.tur == "taslak"}
    xs = (a or k or {"adim": []})["adim"][:9]
    for x in xs:
        n = (tr.to_date(x["d"]) - tr.to_date(bugun)).days
        r = {"d": U.cell(tr.day(x["d"]), "Bankanın geçici dediği gün" if x["d"] in taslak else f"{n} gün sonra"), "v": x["sonra"], "bp": x["bp"]}
        if a:
            r.update(p=_ihtimal(x), h=(es(hf, x["d"]) or {}).get("bp"), a=(es(ay, x["d"]) or {}).get("bp"), k=(es(k, x["d"]) or {}).get("sonra"))
        else:
            r.update(a=(es(k1, x["d"]) or {}).get("sonra"), ara=tr.fmt(x["p25"], 2) if x.get("p25") == x.get("p75") and "p25" in x else f"{tr.fmt(x['p25'], 2)} – {tr.fmt(x['p75'], 2)}" if "p25" in x else None)
        R.append(r)
    if u == "TUR" and k:
        e = dict((g // 100, v) for g, v in (k1 or {}).get("uzak", []))
        R += [{"d": f"{tr.month(g // 100)} sonu", "v": v, "a": e.get(g // 100)} for g, v in k["uzak"]]
    if not R:
        return None
    gun, dg = U.col("d", "Toplantı", tip="Kararın açıklanacağı gün"), dict(dec=1, nt=True)          # nt: artış ve indirim kazanç ya da kayıp değildir, renklenmez
    if a:
        cols = [gun, U.col("p", "İhtimal", tip=ADIM_NOT), U.col("v", "Beklenen faiz", "pc", dec=2, tip="Toplantıdan sonra beklenen faiz"), U.col("bp", "Değişim, bp", "chg", tip="O toplantıda beklenen değişim, baz puan; 25 bp = 0,25 puan", **dg),
                U.col("h", tr.day(hf["d"], False), "chg", tip="Bir hafta önce aynı toplantı için beklenen değişim, bp", **dg) if hf else None, U.col("a", tr.day(ay["d"], False), "chg", tip="Bir ay önce aynı toplantı için beklenen değişim, bp", **dg) if ay else None,
                U.col("k", "Anket", "pc", dec=2, tip=f"{ANKET[u]}: orta yanıt. " + ("Hedef aralığının ortasıdır; gecelik faiz onun biraz üstünde ya da altında oluşur." if u == "USA" else "")) if k else None]
    else:
        cols = [gun, U.col("v", "Beklenen faiz", "pc", dec=2, tip="Ankette o toplantıdan sonrası için ortalama beklenti" if u == "TUR" else "Ankette o toplantıdan sonrası için orta yanıt"), U.col("bp", "Değişim, bp", "chg", tip="Bir önceki toplantıya göre, baz puan; 25 bp = 0,25 puan", **dg),
                U.col("ara", "Yanıtların yarısı", tip="Yanıtların ortadaki yarısı bu aralıkta: %25 ile %75 arası") if any(r.get("ara") for r in R) else None, U.col("a", f"{tr.month(k1['ay'], True)} anketi", "pc", dec=2, tip="Bir önceki ankette aynı toplantı için beklenti") if k1 else None]
    strateji = u == "USA" and any(20270915 <= x["d"] <= 20271117 for x in xs)
    return U.table("Toplantı toplantı", cols, R, dense=True, note=_soz(ADIM_NOT if a else "", "2027'de Fed'in Ekim toplantısı strateji içindir, faiz kararı yoktur; Aralık'ta toplantı yoktur." if strateji else ""))


def _kararlar(u: str) -> Optional[dict]:
    xs = F.son_kararlar(u, 0)
    if not xs:
        return None
    R = [{"d": tr.day(x["d"]), "o": x["o"], "b": U.cell(x["b"], f"{tr.day(x['a'])} tarihli beklenti"), "g": x["g"], "f": (x["g"] - x["b"]) * 100} for x in reversed(xs[-6:])]
    ne = "Hedef aralığının ortası" if u == "USA" else ""
    return U.table("Son kararlar: beklenen ve çıkan", [U.col("d", "Toplantı"), U.col("o", "Önceki faiz", "pc", dec=2, tip=ne), U.col("b", "Beklenen", "pc", dec=2, tip="Toplantıdan önceki son takas eğrisinden" if u == "GBR" else "Toplantıdan önceki son ankette ortalama yanıt" if u == "TUR" else "Toplantıdan önceki son ankette orta yanıt; anketin sonucu henüz çıkmadıysa vadelinin bir gün önceki fiyatından" if u == "USA" else "Toplantıdan önceki son ankette orta yanıt"),
                                                       U.col("g", "Çıkan", "pc", dec=2, tip=ne), U.col("f", "Fark, bp", "chg", dec=1, nt=True, tip="Çıkan − beklenen, baz puan. Tuttu saymak için fark 1 puanlık adımın yarısından küçük olmalı" if u == "TUR" else "Çıkan − beklenen, baz puan. Tuttu saymak için fark 0,25 puanlık adımın yarısından küçük olmalı")],
                   R, dense=True, note=F.karar_cumlesi(u, xs))


def _anket_ihtimal(x: dict) -> List[str]:
    """Ankette o toplantıya verilen olasılıklar, büyükten küçüğe: ["sabit %79", "artış %21"]"""
    q = {1: 0.0, 0: 0.0, -1: 0.0}
    for bp, p in x.get("dag") or []:
        q[0 if abs(bp) < 12 else 1 if bp > 0 else -1] += p
    if sum(q.values()) < 90:
        return []
    z = sorted(((p, k) for k, p in q.items() if p >= 1), reverse=True)
    return ([f"sabit {tr.pct(p, 0)}" if k == 0 else f"artış {tr.pct(p, 0)}" if k > 0 else f"indirim {tr.pct(p, 0)}" for p, k in z] + ["", ""])[:max(2, len(z))]


def _hesap(u: str, y: Dict[str, Optional[dict]]) -> Optional[dict]:
    a = y.get("ana")
    if not a:
        return None
    vad, R = a["k"] == "vadeli", []
    for x in a["adim"][:9]:
        do = f"{tr.month(x['a'] // 100, True)}" if vad else f"{tr.day(x['a'], False)} - {tr.day(x['z'], False)}"
        o, s = tr.fmt(x["ort"], 3), tr.fmt(x["once"], 3)
        if x["nasil"] == "bol":
            h = f"({o} × {x['n']} − {s} × {x['g']}) ÷ {x['n'] - x['g']} = {tr.fmt(x['sonra'], 3)}"
            n = "O dönemde toplantı var: toplantıya kadarki günler eski faizle, kalanı yeni faizle geçer"
        else:
            h = f"{o}"
            n = "Bu dönemde başka karar yok: ortalaması doğrudan yeni faizdir" if x["nasil"] == "sonraki" else "Toplantıdan sonra kalan gün çok az; ertesi dönemin ortalaması yaklaşık alındı"
        R.append({"d": tr.day(x["d"]), "do": do, "px": 100 - x["ort"] if vad else None, "o": x["ort"], "h": U.cell(h, n), "f": x["bp"], "p": F.olasilik(x["bp"])[0] * 100 + F.olasilik(x["bp"])[1]})
    alt = (_soz("Vadelinin fiyatı, 100'den o ay beklenen ortalama gecelik faizin çıkarılmış hâlidir. Toplantının ertesindeki ayda karar yoksa o ayın ortalaması yeni faizdir; varsa toplantı ayı gün sayısıyla bölünür.",
                f"Başlangıç: Fed'in {tr.day(a['d'], False)} itibarıyla son gecelik faizi {_f(a['bas'])}. Yeni faiz toplantının ertesi günü başlar.") if vad else
            f"Eğri gecelik faizi (SONIA) verir; politika faizi onun {tr.fmt(a['fark'] * 100, 1)} bp üstündedir ve bu fark ortalamalara eklenmiştir ({tr.day(a['temiz'])}). Eğri yumuşatılmıştır: komşu toplantılar birbirine biraz karışır.")
    return U.table("Hesabı göster", [U.col("d", "Toplantı"), U.col("do", "Kullanılan ay" if vad else "Kullanılan dönem", tip="Toplantının ertesindeki ayda karar yoksa o ay; varsa toplantının kendi ayı"), U.col("px", "Vadeli fiyatı", "n3", tip="O ayın Fed fonları vadelisi") if vad else None,
                                     U.col("o", "Ortalama faiz", "pc", dec=3, tip="100 − vadeli fiyatı: o ayın beklenen ortalama gecelik faizi" if vad else "Eğriden: o bir aylık dönemin beklenen ortalaması"), U.col("h", "Toplantıdan sonraki faiz"), U.col("f", "Değişim, bp", "chg", dec=1, nt=True), U.col("p", "÷ 0,25 puan", "pc", dec=0, tip=ADIM_NOT)], R, dense=True, note=alt)


def _dagilim(u: str, y: Dict[str, Optional[dict]]) -> Optional[dict]:
    a, s = y.get("ana"), y["simdi"]
    if not a or not s:
        return None
    P = F.dagilim(a["adim"][:8])
    ks = sorted({k for p in P for k, v in p.items() if v >= 0.5})
    ad = lambda k: f"{tr.fmt(s['alt'] + k * .25, 2)} – {tr.fmt(s['ust'] + k * .25, 2)}" if "alt" in s else tr.fmt(a["bas"] + k * .25, 2)
    return U.heat("Her toplantıdan sonra faiz nerede olabilir, %", [tr.day(x["d"]) for x in a["adim"][:8]], [U.cell(ad(k), "bugünkü" if k == 0 else f"bugünkünden {tr.fmt(abs(k) * .25, 2)} puan yukarıda" if k > 0 else f"bugünkünden {tr.fmt(abs(k) * .25, 2)} puan aşağıda") for k in ks],
                  [[round(p[k], 1) if p.get(k, 0) >= 0.5 else None for k in ks] for p in P], f="n0", scale="seq", lo=0, hi=100, note=_soz("Toplantıların sonucu birbirinden bağımsız sayılır; adım 0,25 puandır. Satırın toplamı 100'dür.", "Sütun: Fed'in hedef aralığı." if "alt" in s else ""))


def _degisti(u: str, y: Dict[str, Optional[dict]]) -> Optional[dict]:
    x = F.beklenti_gecmisi(u, 0)
    if not x:
        return None
    kd, kv = U.kopuk(x["d"], x["v"], 45 if u in ("TUR", "GBR") else 20)
    n = _soz(x["not"], "Çizginin koptuğu aralıkta kaynakta fiyat yok." if None in kv else "")
    return U.line(x["ad"], [U.series("Beklenen", kd, kv, color=2), U.series("O günkü faiz", x["d"], x["s"], color=1, kind="step")], f="pc", dec=2, h=220, note=n)


def _isabet(u: str, i: Optional[dict]) -> Optional[dict]:
    if not i or not i["satir"]:
        return None
    R = [{"u": s["ad"], "mae": s["mae"], "saf": s["saf"], "yan": s["yan"], "n": s["n"], "en": U.cell(f"{tr.fmt(s['en']['b'], 2)} / {tr.fmt(s['en']['g'], 2)}", f"{tr.day(s['en']['d'])} tarihli beklenti, {tr.day(s['en']['h'])} için")} for s in i["satir"]]
    y = F.bir_yil_once(0) if u == "USA" else None
    soz = _soz(F.isabet_cumlesi(i), f"Vadeliler {tr.day(y['d'])} günü {tr.month(y['ay'])} için {_f(y['b'])} gösteriyordu; ayın şimdiye kadarki ortalaması {_f(y['g'])}." if y else "")
    t = U.table("Ne kadar yanılıyor", [U.col("u", "Ne kadar sonrası"), U.col("mae", "Ortalama sapma", "n2", tip="Beklenen ile gerçekleşen arasındaki farkın ortalama büyüklüğü, puan"), U.col("saf", "Hiç değişmez deseydin", "n2", tip="Faiz bugünkü yerinde kalır diyen birinin ortalama sapması, puan. Beklenti bundan küçükse işe yarıyor demektir"),
                                       U.col("yan", "Yön", "chg", dec=2, nt=True, tip="Gerçekleşen − beklenen, ortalama. Artı: faiz çoğunlukla beklenenden yüksek çıktı"), U.col("n", "Örnek", "int", tip="Kaç beklenti ölçüldü"), U.col("en", "En büyük sapma", tip="Beklenen / gerçekleşen, %")], R, dense=True, note=soz)
    k = _kirpi(u, i)
    return U.row(t, k, w=(1, 1)) if k else t


def _kirpi(u: str, i: dict) -> Optional[dict]:
    """Geçmişte beklenen yollar kesik çizgi, gerçekleşen kalın"""
    d, v = F.faiz_seri(u, 0)
    q: Dict[int, List[dict]] = {}
    for x in i["q"]:
        q.setdefault(x["d"], []).append(x)
    ds = sorted(g for g, xs in q.items() if len(xs) > 1)
    if len(ds) < 6:
        return None
    ds = ds[-60 if u in ("GBR", "TUR") else 0:]
    sec = ds[::max(1, round(len(ds) / 6))][:7]
    k = max(0, next((j for j, x in enumerate(d) if x >= sec[0]), 0) - 1)
    ss = [U.series("Gerçekleşen", *U.thin(d[k:], v[k:], 400), kind="step", color=1)]
    for g in sec:
        xs = sorted(q[g], key=lambda x: x["h"])
        ss.append(U.series(tr.month(g // 100, True), [g] + [x["h"] for x in xs], [xs[0]["s"]] + [x["b"] for x in xs], color="mute", dash=True, slack=900))
    return U.line("Geçmişte beklenen yollar ve gerçekleşen", ss, f="pc", dec=2, h=210, ranges=False, xf="ym", note="Kesik çizgilerin her biri, adındaki ayda beklenen yoldur. Mavi çizgiye ne kadar yakınsa beklenti o kadar tutmuştur.")


def _beklenen(u: str, y: Dict[str, Optional[dict]]) -> Tuple[Optional[dict], str, int]:
    """(sıradaki toplantının adımı, tek sözle ne beklendiği, beklentinin günü): artış %86 · sabit %79, artış %21 · değişiklik beklenmiyor"""
    a = y.get("ana") or y.get("anket") or {}
    x = (a.get("adim") or [None])[0]
    if not x:
        return None, "", 0
    if y.get("ana"):
        return x, _ihtimal(x), a["d"]
    q = [s for s in _anket_ihtimal(x) if s]
    return x, ", ".join(q) if q else "değişiklik beklenmiyor" if abs(x["bp"]) < (25 if u == "TUR" else 12) else _bp(x["bp"]), a["d"]


def ozet_tablo(sec: str = "", hazir: Optional[dict] = None) -> Optional[dict]:
    """Dört merkez bankası yan yana; WB ekranı da kullanır. Ağ beklemez, verisi olmayan bankanın satırı çıkmaz."""
    R = []
    for u, b in F.BANKA.items():
        y = hazir if hazir and u == sec else F.yol(u, 0)
        s, (x, ne, g), z = y["simdi"], _beklenen(u, y), F.uzak_yol(y) or {}
        if s and (x or z):
            R.append({"b": U.cell(b.ad, b.yer, cmd=f"WIRP {b.yer}"), "s": s["v"], "d": tr.day(x["d"]) if x else None, "n": ne or None, "g": tr.day(g) if g else None, "v": z.get("son"), "f": (z["son"] - z["bas"]) * 100 if z.get("son") is not None else None, "k": KAY[z["k"]] if z else None, "_s": "hl" if u == sec else ""})
    return U.table("Merkez bankalarından ne bekleniyor", [U.col("b", "Merkez bankası"), U.col("d", "Sıradaki toplantı"), U.col("n", "O toplantıda beklenen", tip=ADIM_NOT), U.col("g", "Beklentinin günü", tip="Fiyatın ya da anket yanıtlarının tarihi. Anket her toplantıdan önce bir kez yapılır, piyasa fiyatı her gün değişir"), U.col("s", "Bugünkü faiz", "pc", dec=2), U.col("v", "12 ay sonrası", "pc", dec=2), U.col("f", "Fark, bp", "chg", dec=0, nt=True, tip="12 ay sonrası için beklenen faiz − bugünkü faiz"),
                                                   U.col("k", "Kaynak", tip="12 ay sonrası nereden okundu")], R, dense=True) if len(R) > 1 else None


def karo(u: str) -> Optional[tuple]:
    """GC'nin karosu: sıradaki toplantıda ne bekleniyor. Ağ beklemez; veri yoksa None."""
    y = F.yol(u, 0) if u in F.BANKA else {}
    x, ne, g = _beklenen(u, y) if y else (None, "", 0)
    return (f"{F.BANKA[u].ad}, sıradaki toplantı", ne, "str", tr.day(x["d"]), "str", f"Merkez bankasından beklenen, {tr.day(g)} itibarıyla. Toplantı toplantı yolu WIRP ekranında.", f"WIRP {F.BANKA[u].yer}") if x and ne else None


def _baglar(u: str, y: Dict[str, Optional[dict]]) -> dict:
    from . import REG
    gc = {"USA": "GC", "EURO": "GC DE", "GBR": "GC UK", "TUR": "GC TR"}[u]
    return U.kv("Buradan nereye", [("Getiri eğrisi", "Kısa ve uzun vade", "str", "", "", gc), ("Dünya faizleri", "Bütün ülkeler", "str", "", "", "WB"), ("Toplantı günleri", "Ekonomik takvim", "str", "", "", "ECO"),
                                   ("Faiz oynarsa portföyüm", "Senaryolar", "str", "", "", "NEOLUR") if "NEOLUR" in REG else None,
                                   ("Enflasyon ve kur beklentileri", "TCMB anketi", "str", "", "", "ECFC") if u == "TUR" else ("Faizin geçmişi", "Uzun grafik", "str", "", "", {"USA": "MAC FEDFUNDS", "EURO": "MAC ECBRATE", "GBR": "ECST GBR"}[u])], cols=4)

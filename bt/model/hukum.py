"""Altı soru: bir hisse hakkında altı kısa yanıt. DES'in tepesi buradan okur. Hiçbir cümle serbest yazılmaz: her biri eşikli bir kuraldır, eşik cümlenin açıklamasında yazar.

Yanıt; bir hüküm sözcüğü, sayısıyla ve kıyasıyla bir cümle (s), varsa onu tamamlayan bir iki sayı (ek), kanıtın olduğu ekran ve eşiktir. Eşikler S&P 500, DAX, Nikkei ve BIST 100 üyelerinde denendi: hüküm hepsine aynı çıkıyorsa ölçüt yanlıştır.
Verisi yetmeyen satır hiç yazılmaz. Cümledeki sayılar DES'teki kıyas tablosundan, o tablo da buradaki Veri'den gelir; aynı sayı iki yerde iki türlü çıkmaz.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from . import bars, borsa, ca, deger, emsal, inst, kapx, market, metrics, quotes, reg, sahip, stats, wfin, yurtdisi

SORU = {"kac": "Kaç ederdi?", "fark": "Daha mı iyi?", "toplam": "Karnesi nasıl?", "guclu": "En güçlü yanı", "zayif": "En zayıf halkası", "ucuz": "Ucuz mu?", "buyume": "Büyüyor mu?", "saglam": "Sağlam mı?", "kim": "Kim alıyor?", "risk": "Riski ne?", "sira": "Sırada ne var?"}
UCUZ, PAHALI = -0.12, 0.18            # çarpanın kıyas noktalarına göre logaritmik farkı: %11 ucuz, %20 pahalı
FK_UST = 60                            # bundan büyük F/K kârın neredeyse sıfır olduğunu söyler, pahalılığı değil
HIZLI, YAVAS = {False: 8.0, True: 5.0}, {False: 2.0, True: -2.0}          # yıllık satış büyümesi, %; True: enflasyondan arındırılmış (BIST)
SAKIN, OYNAK = 0.85, 1.2              # hissenin bir yıllık oynaklığı ÷ borsasının büyük hisselerinin medyanı
GECMIS = 5                             # kendi geçmişi, yıl
DEFTER = ("Gayrimenkul YO", "Holding ve yatırım", "Menkul kıymet YO", "Girişim sermayesi YO")          # BIST'te değeri elindeki varlıktan gelen sektörler: PD/DD esas


def yil(sym: str) -> Tuple[List[float], str]:
    """Oynaklığın ölçüldüğü son bir yılın kapanışları (BIST'te temettü dahil) ve etiketi. Geçmişi bir yıldan kısa olanda "1 yıl" yerine gün sayısı yazar;
    kaynağın yer yer gün atladığı seride (Tayland) yıl, takvimden anlaşılır."""
    n = 365 if sym.startswith("CRY:") else market.YEAR
    h = bars.hist(sym, _once(430), adj=bars.basis(sym.partition(":")[0]))
    q = [(d, x) for d, x in zip(h["d"], h["c"]) if x]
    q = q[market.year([d for d, _ in q], n + 1):]
    full = len(q) > 0.95 * n or len(q) > 0.8 * n and (tr.to_date(q[-1][0]) - tr.to_date(q[0][0])).days >= 360
    return [x for _, x in q], "1 yıl" if full else f"{max(0, len(q) - 1)} gün"


def _once(n: int) -> int:
    return tr.ymd(cal.date() - dt.timedelta(days=n))


def _pc(x: float, dec: int = 1) -> str:
    return tr.pct(abs(x), dec)


def _x(v: float) -> str:
    """Çarpan; ekrandaki tabloların yuvarladığı gibi"""
    return tr.fmt(v, 0 if abs(v) >= 100 else 1 if abs(v) >= 10 else 2) + "x"


class Veri:
    """Bir hissenin sayıları ve üç kıyas noktası: benzerleri (emsal), kendi geçmişi, borsasının medyanı"""

    def __init__(self, r: dict, f: Any = None, me: Optional[Dict[str, Any]] = None, px: Optional[float] = None) -> None:
        self.r, self.bist = r, r["kind"] == "EQ"
        self.kod = r["code"] if self.bist else r["sym"]                  # komutlarda yazılan hâli
        self.px = px or quotes.get(r["sym"])["px"]
        self.b = borsa.of(r)
        if self.bist:
            self.sn = market.snap(True)[1]
            me = dict(self.sn.get(r["code"]) or {}, **(me or {}))
            if f is None:
                try:
                    x = metrics.current(r["code"], fetch=False, prices=quotes.market())
                    f, me = x["f"], dict(me, **x["r"])
                except (UserError, FetchError):
                    pass
            self.tur = f.grp if f else me.get("grp") or "XI_29"
        else:
            f, me = f or wfin.load(r["id"]), me or wfin.own(r)
            self.tur = "UFRS" if f and f.bank() else "UFRS_K" if f and f.insurer() else wfin.form(r["meta"].get("ind"))
            self.sn = yurtdisi.snap(self.b.id)[1] if self.b else {}
        self.f, self.me = f, me
        self.E = emsal.of(r, me)
        self._gec: Dict[str, Tuple[Optional[float], int]] = {}
        self._yil: Optional[List[dict]] = None
        self._bek: Any = False

    def ulke(self) -> str:
        return "BIST" if self.bist else self.b.country if self.b else ""

    def ad(self, k: str) -> str:
        return market.field(k, not self.bist)[0].replace(" (reel)", "")

    def benzer(self, k: str) -> Optional[float]:
        return self.E.med(k)

    def pazar(self, k: str) -> Optional[float]:
        """Borsanın medyanı (BORS, MKT ve TOP'taki sayı)"""
        return market.typical(self.sn, k) if self.bist else yurtdisi.typical(self.sn.values(), k)

    def gecmis(self, k: str) -> Tuple[Optional[float], int]:
        """(kendi geçmişinin medyanı, kaç yılın olduğu). BIST'te son beş yılın her günü, yurt dışında mali yıl sonları."""
        if k not in self._gec:
            self._gec[k] = self._gecmis(k)
        return self._gec[k]

    def _gecmis(self, k: str) -> Tuple[Optional[float], int]:
        if not self.f:
            return None, 0
        if self.bist and k in metrics.PAYDA:
            d, v = metrics.multiple_history(self.r["code"], k, tr.ymd(stats.add_months(cal.date(), -12 * GECMIS)), 1)
            n = round((tr.to_date(d[-1]) - tr.to_date(d[0])).days / 365.25) if d else 0
            return (stats.median(v), n) if len(v) > 250 else (None, 0)
        if self._yil is None:
            self._yil = [metrics.ratios(self.f, p) for p in self.f.axis("y", GECMIS)] if self.bist else \
                [dict(wfin.of_year(self.f, y), **{a: b for a, b in m.items() if a != "d"}) for M in [{x["d"]: x for x in wfin.multiples(self.r, self.f)}] for y in self.f.years[-GECMIS:] for m in [M.get(y, {})]]
        v = [x[k] for x in self._yil if x.get(k) is not None]
        return (stats.median(v), len(v)) if len(v) >= 3 else (None, 0)

    def beklenti(self) -> Optional[deger.Beklenti]:
        if self._bek is False:
            self._bek = deger.bekle(self.r, self.f, self.me, self.px)
        return self._bek


def siklik(r: dict, x: float, roe: bool = False) -> Tuple[int, float]:
    """(kaç şirket, yüzde kaçı): satışını son 12 ayda en az yüzde x artıranlar; roe: özkaynak kârlılığı en az x olan finans şirketleri. Dünyada orta ve büyük şirketler (nominal), BIST'te bütün şirketler (reel)."""
    if r["kind"] == "EQ":
        xs = [q["g_rev"] for q in market.snap(True)[1].values() if q.get("g_rev") is not None]
    else:
        k = "roe" if roe else "g_rev"
        xs = [q[k] for q in yurtdisi.world()[1].values() if q.get(k) is not None and q.get("m") != "TR" and (not roe or wfin.form(q.get("ind")) != "XI_29")]
    return len(xs), sum(1 for v in xs if v >= x) / len(xs) * 100 if xs else 0.0


# --- Ucuz mu? ------------------------------------------------------------------------------------------------------------------------
def olcut(v: Veri) -> Tuple[str, ...]:
    """Hangi çarpanla bakılacağı, sırayla. Kârı olmayanda F/K'nın, bankada FAVÖK'ün, gayrimenkulde kârın anlamı yoktur."""
    fs = "fd_satis" if v.bist else "fs"
    if v.tur != "XI_29":
        return "fk", "pddd"
    if v.bist and v.me.get("sector") in DEFTER:
        return ("pddd",)
    if (v.r["meta"].get("ind") or "").endswith("GYO"):
        return "fd_favok", "pddd"
    return "fk", "fd_favok", fs, "pddd"


def puan(v: Veri, k: str) -> Optional[float]:
    """Çarpanın üç kıyas noktasına göre logaritmik farkı; benzerler ve kendi geçmişi ikişer, borsanın medyanı bir pay. Sıfır: tam ortada. Benzeri de geçmişi de olmayanda boş."""
    a, es, ge = v.me.get(k), v.benzer(k), v.gecmis(k)[0]
    if not a or a <= 0 or not (es or ge):
        return None
    q = [(math.log(a / x), w) for x, w in ((es, 2), (ge, 2), (v.pazar(k), 1)) if x and x > 0]
    return sum(x * w for x, w in q) / sum(w for _, w in q) if q else None


UCUZ_TIP = "Çarpan üç noktayla kıyaslanır: benzerleri, kendi geçmişi ve borsasının medyanı (ilk ikisi ikişer pay, sonuncusu bir). Ağırlıklı ortalamadan %20 yukarıdaysa pahalı, %11 aşağıdaysa ucuz, arası ortalama. F/K ucuz derken borcu da sayan FD/FAVÖK pahalı diyorsa (ya da tersi) hüküm “karışık”tır; zarar eden şirkete de ucuz denmez. Al ya da sat demek değildir."


def ucuz(v: Veri) -> Optional[dict]:
    fk = v.me.get("fk")
    ks = [k for k in olcut(v) if k != "fk" or fk and 0 < fk <= FK_UST] or ["fk"]
    k, z = next(((k, z) for k in ks for z in [puan(v, k)] if z is not None), ("", None))
    if z is None:
        return None
    a, es, (ge, n), pz, ad = v.me[k], v.benzer(k), v.gecmis(k), v.pazar(k), v.ad(k)
    huk, ton = ("Pahalı", "bad") if z > PAHALI else ("Ucuz", "good") if z < UCUZ else ("Ortalama", "mid")
    z2 = puan(v, "fd_favok") if k == "fk" and es and v.tur == "XI_29" and v.benzer("fd_favok") else None
    if es and z2 is not None and min(z, z2) < UCUZ and max(z, z2) > PAHALI:
        huk, ton, f2, e2 = "Karışık", "mid", _x(v.me["fd_favok"]), _x(v.benzer("fd_favok") or 0)
        s = f"F/K {_x(a)} ile benzerlerinden ({_x(es)}) ucuz, borcu da sayan FD/FAVÖK {f2} ile pahalı ({e2})." if z < z2 else f"F/K {_x(a)} ile benzerlerinden ({_x(es)}) pahalı, borcu ve nakdi de sayan FD/FAVÖK {f2} ile ucuz ({e2})."
    elif k != "fk" and k != olcut(v)[0]:
        s = (f"Son 12 ayda zarar etti, F/K yok; {ad} {_x(a)}, benzerlerinin medyanı {_x(es)}." if not fk or fk <= 0 else f"Kârı çok düşük, F/K {_x(fk)}; {ad} {_x(a)}, benzerlerinin medyanı {_x(es)}.") if es else f"{ad} {_x(a)}."
    else:
        s = f"{ad} {_x(a)}, benzerlerinin medyanı {_x(es)}." if es else f"{ad} {_x(a)}."
    if ton == "good" and v.tur == "XI_29" and (not fk or fk <= 0) and "fk" in olcut(v):
        huk, ton = "Karışık", "mid"                                        # zarar eden şirkete ucuz denmez
    ek = f"Kendi {n} yılının medyanı {_x(ge)}, {v.ulke()} medyanı {_x(pz)}." if ge and pz else f"Kendi {n} yılının medyanı {_x(ge)}." if ge else f"{v.ulke()} medyanı {_x(pz)}." if pz else ""
    b = v.beklenti()
    return dict(hukum=huk, ton=ton, s=s, ek=" ".join(x for x in (ek, b.kisa if b else "") if x), cmd=f"{v.kod} RV", cmd2=f"{v.kod} DCF" if b else "", tip=UCUZ_TIP + (f" Benzerleri: {v.E.tarif()} ({v.E.adlar()})." if v.E.syms else ""), z=z, z2=z2, key=k)


# --- RV: benzerleri gibi fiyatlansa -----------------------------------------------------------------------------------------------------
GENIS = 2.5                            # çarpanların verdiği en yüksek fiyat, en düşüğünün bu kadar katıysa aralık bir şey söylemez; nedeni yazılır
AGIR = 0.4                             # net borç ÷ piyasa değeri: bundan büyükse borcu sayan ve saymayan çarpanlar ayrı sonuç verir
ARALIK_TIP = "Her çarpan için: benzerlerinin medyanı × şirketin kendi rakamı. Bugünkü fiyat bulunan en düşük ve en yüksek değerin arasındaysa “aralığın içinde”. En yükseği en düşüğünün 2,5 katını aşıyorsa aralık çok geniştir ve nedeni yazar. Hedef fiyat değildir."
FARK_TIP = "Yüksek çarpan, şirket benzerlerinden hızlı büyüyorsa ya da daha kârlıysa anlaşılır. Büyüme ve kârlılık benzerlerinin medyanından 3 puandan çok ayrılıyorsa sayılır: en az biri iyi, hiçbiri kötü değilse evet; tersi hayır; biri iyi biri kötüyse karışık."
PAYDA = (("fk", "pddd", "roe"), ("fk", "fs", "nm"), ("fk", "fd_satis", "nm"), ("fk", "fd_favok", ""), ("fd_favok", "fs", "ebitdam"), ("fd_favok", "fd_satis", "ebitdam"), ("fs", "pddd", "roe"), ("fd_satis", "pddd", "roe"), ("fd_favok", "pddd", "roe"))          # (a, b, iki paydanın oranını taşıyan ölçü): ölçü benzerlerden yüksekse a, b'den yüksek fiyat verir


def ima(me: Dict[str, Any], md: Dict[str, Optional[float]], px: Optional[float], ks: Iterable[str]) -> List[Dict[str, Any]]:
    """Benzerlerin medyan çarpanıyla bir hissenin değeri: [{k, me, es, p}]. p boşsa o çarpanla firma değeri net borcu karşılamıyor."""
    out, cap = [], me.get("mcap")
    for k in ks:
        a, m = me.get(k), md.get(k)
        if not a or not m or not px or not cap or k.startswith("fd_") and me.get("ev") is None:
            continue
        p = (me["ev"] / a * m - (me["ev"] - cap)) / cap * px if k.startswith("fd_") else px * m / a
        out.append({"k": k, "me": a, "es": m, "p": p if p > 0 else None})
    return out


def _ayri(v: Veri, a: str, b: str) -> str:
    """a ile çok, b ile az ediyor: neden"""
    m, bir, A, B = v.me, inst.SIM.get(v.r["ccy"], v.r["ccy"]), v.ad(a), v.ad(b)
    nd, cap, f = m.get("nd"), m.get("mcap") or 0, lambda k: k.startswith("fd_")
    if f(a) != f(b) and nd and cap and abs(nd) / cap >= AGIR:
        x, y = (A, B) if f(a) else (B, A)
        return f"Farkın nedeni borç: net borç {tr.big(nd)} {bir}, piyasa değeri {tr.big(cap)} {bir}. {x} borcu da sayar, {y} saymaz." if nd > 0 else f"Farkın nedeni nakit: borcundan {tr.big(-nd)} {bir} fazla nakdi var, piyasa değeri {tr.big(cap)} {bir}. {x} nakdi düşer, {y} düşmez."
    for p, q, k in PAYDA:
        if {p, q} != {a, b}:
            continue
        kal = lambda y: y["nm"] / y["ebitdam"] * 100 if (y.get("nm") or 0) > 0 and (y.get("ebitdam") or 0) > 0 else None
        x, e = (m.get(k), v.benzer(k)) if k else (kal(m), stats.median([z for s in v.E.syms for z in [kal(v.E.W[s])] if z is not None]))
        if not x or not e or x < 0 or e < 0 or (x / e if p == a else e / x) < 1.3:
            break
        if k == "roe":
            return f"Farkın nedeni özkaynak kârlılığı: {_pc(x)}, benzerlerinde {_pc(e)}. PD/DD özkaynağı fiyatlar, onun ne kazandırdığını saymaz."
        if k:
            s = A if q == a else B
            return f"Farkın nedeni net kâr marjı: {_pc(x)}, benzerlerinde {_pc(e)}. {s} satışı fiyatlar, ondan ne kaldığını saymaz." if k == "nm" else f"Farkın nedeni FAVÖK marjı: {_pc(x)}, benzerlerinde {_pc(e)}. {s} satışı fiyatlar, ondan ne kaldığını saymaz."
        return f"Farkın nedeni FAVÖK'ten sonrası: faiz, vergi ve amortisman çıkınca FAVÖK'ün {_pc(x, 0)} kadarı net kâra kalıyor, benzerlerinde {_pc(e, 0)} kadarı."
    return "Çarpanların her biri başka bir şeyi fiyatlar; aralık bu kadar genişken hiçbiri tek başına ölçü olmaz."


def aralik(v: Veri, xs: List[Dict[str, Any]]) -> Optional[dict]:
    """Benzerleri gibi fiyatlansa kaç ederdi; xs: ima()"""
    q, yok = sorted((x for x in xs if x["p"]), key=lambda x: x["p"]), [x for x in xs if not x["p"]]
    if not q or len(xs) < 2 or not v.px:
        return None
    T, a, b = (lambda p: inst.tutar(v.r, p)), q[-1], q[0]
    lo, hi = b["p"], a["p"]
    if yok:
        huk, s, ek = "Çok geniş aralık", f"Benzerlerinin {v.ad(a['k'])} medyanıyla {T(hi)} ediyor, {v.ad(yok[0]['k'])} medyanıyla hisseye değer kalmıyor.", _ayri(v, a["k"], yok[0]["k"])
    elif hi >= GENIS * lo:
        huk, s, ek = "Çok geniş aralık", f"Benzerlerinin {v.ad(a['k'])} medyanıyla {T(hi)}, {v.ad(b['k'])} medyanıyla {T(lo)} ediyor.", _ayri(v, a["k"], b["k"])
    else:
        huk = "Aralığın üstünde" if v.px > hi else "Aralığın altında" if v.px < lo else "Aralığın içinde"
        s, ek = f"Benzerlerinin çarpanlarıyla {T(lo)} ile {T(hi)} arasında ediyor; bugünkü fiyat {T(v.px)}.", ""
    return dict(hukum=huk, ton="yok", s=s, ek=ek, cmd="", tip=ARALIK_TIP, z=hi / lo if not yok else None)


def fark(v: Veri) -> Optional[dict]:
    """Çarpan farkını açıklayabilecek iki şey: büyüme ve kârlılık"""
    ks = ("g_net" if v.bist and v.tur in ("UFRS", "XI_29K") else "g_rev", "ebitdam" if v.tur == "XI_29" else "roe")
    xs = [(k, v.me[k], e) for k in ks for e in [v.benzer(k)] if v.me.get(k) is not None and e is not None]
    if len(xs) < 2 or xs[0][1] < -100:
        return None
    (k, a, e), (l, c, d) = xs
    n = [(x > y + 3) - (x < y - 3) for _, x, y in xs]
    huk, ton = ("Karışık", "mid") if min(n) < 0 < max(n) else ("Evet", "good") if max(n) > 0 else ("Hayır", "bad") if min(n) < 0 else ("Benzer", "mid")
    return dict(hukum=huk, ton=ton, s=f"{market.field(k, not v.bist)[0]} {tr.pct(a, 1, True)}, benzerlerinde {tr.pct(e, 1, True)}; {v.ad(l)} {tr.pct(c, 1)}, benzerlerinde {tr.pct(d, 1)}.", ek="", cmd=f"{v.kod} FA", cmd2=f"{v.kod} SKOR", tip=FARK_TIP, z=sum(n))


# --- SKOR: en güçlü yanı, en zayıf halkası ------------------------------------------------------------------------------------------------
IYI, KOTU = 58, 42                     # toplam puan: ortanın üstü ve altı


def yaz(k: str, v: float) -> str:
    """Ölçünün cümledeki hâli"""
    f = market.fmt_of(k)
    return _x(v) if f == "x" else tr.pct(v, 1, f == "pct") if f in ("pc", "pct") else tr.big(v) if f == "big" else tr.fmt(v, 0 if f == "n0" else 2)


def karne(score: Optional[float], ps: List[Dict[str, Any]], i: Optional[int], n: int, kol: str = "", kod: str = "") -> List[dict]:
    """Puanın söylediği: toplam, en güçlü yan, en zayıf halka. ps: başlıklar (sirket.pillars ya da wfin.scores); kol: yurt dışında sanayi kolunun adı, BIST'te boş."""
    out, yab = [], bool(kol)
    ad = lambda k: market.field(k, yab)[0].replace(" (reel)", "")
    if score is not None and i:
        huk, ton = ("Ortanın üstünde", "good") if score >= IYI else ("Ortanın altında", "bad") if score <= KOTU else ("Ortalarda", "mid")
        out.append(dict(k="toplam", hukum=huk, ton=ton, s=f"Toplam {tr.fmt(score, 0)} puan; {kol} kolunda puanı hesaplanabilen {n} şirket içinde {i}. sırada." if yab else f"Toplam {tr.fmt(score, 0)} puan; aynı tabloyu kullanan {n} şirket içinde {i}. sırada.",
                        ek="", cmd="" if yab else "SKOR u=", tip="Beş başlığın ortalaması: 100 en iyi, 50 kıyaslanan şirketlerin ortası. 58 ve üstü ortanın üstünde, 42 ve altı ortanın altında."))
    dolu = [p for p in ps if p["score"] is not None]
    if len(dolu) < 2:
        return [dict(x, soru=SORU[x["k"]], z=score) for x in out]
    for k, p in (("guclu", max(dolu, key=lambda p: p["score"])), ("zayif", min(dolu, key=lambda p: p["score"]))):
        ust, t = k == "guclu", f"{tr.fmt(p['score'], 0)} puan." if p["med"] is None else f"{tr.fmt(p['score'], 0)} puan; kolun ortası {tr.fmt(p['med'], 0)}." if yab else f"{tr.fmt(p['score'], 0)} puan; sektör medyanı {tr.fmt(p['med'], 0)}."
        rs = [r for r in p["rows"] if r["p"] is not None and r["v"] is not None]
        r = (max if ust else min)(rs, key=lambda r: r["p"]) if rs else None
        ek = ""
        if r:
            a, v, m = ad(r["k"]), yaz(r["k"], r["v"]), yaz(r["k"], r["med"]) if r["med"] is not None else ""
            if ust:
                ek = f"En iyi ölçüsü {a}: {v}." if not m else f"En iyi ölçüsü {a}: {v}, kolun ortası {m}." if yab else f"En iyi ölçüsü {a}: {v}, sektör medyanı {m}."
            else:
                ek = f"En kötü ölçüsü {a}: {v}." if not m else f"En kötü ölçüsü {a}: {v}, kolun ortası {m}." if yab else f"En kötü ölçüsü {a}: {v}, sektör medyanı {m}."
        out.append(dict(k=k, hukum=p["name"], ton=("good" if p["score"] >= IYI else "mid") if ust else "bad" if p["score"] <= KOTU else "mid", s=t, ek=ek, cmd=f"{kod} RV" if kod and p["id"] == "s_deger" else f"{kod} FA" if kod and p["id"] != "s_momentum" else f"{kod} GP" if kod else "",
                        tip="Beş başlıktan puanı en yüksek olan ve o başlığı en çok yukarı çeken ölçü." if ust else "Beş başlıktan puanı en düşük olan ve o başlığı en çok aşağı çeken ölçü."))
    return [dict(x, soru=SORU[x["k"]], z=score) for x in out]


# --- Büyüyor mu? ---------------------------------------------------------------------------------------------------------------------
def buyume(v: Veri) -> Optional[dict]:
    k, q = ("g_net", "gq_net") if v.bist and v.tur in ("UFRS", "XI_29K") else ("g_rev", "gq_rev")
    g, gq, es = v.me.get(k), v.me.get(q), v.benzer(k)
    if g is None:
        return None
    reel, hiz, yav = v.bist, HIZLI[v.bist], YAVAS[v.bist]
    huk, ton = ("Evet", "good") if g >= hiz else ("Yavaş", "mid") if g >= yav else ("Yerinde sayıyor", "mid") if not reel and g > -1 else ("Küçülüyor", "bad")
    if g < -100:
        return dict(hukum="Küçülüyor", ton="bad", s="Bir yıl önce kâr eden şirket son 12 ayda zarar etti.", ek="", cmd=f"{v.kod} FA", tip=BUYUME_TIP[reel], z=g)
    e = "" if es is None else tr.pct(es, 1, True)
    if k == "g_net":
        s = (f"Net kâr son 12 ayda reel olarak {_pc(g)} arttı; benzerlerinin medyanı {e}." if e else f"Net kâr son 12 ayda reel olarak {_pc(g)} arttı.") if g >= 0 else f"Net kâr son 12 ayda reel olarak {_pc(g)} azaldı; benzerlerinin medyanı {e}." if e else f"Net kâr son 12 ayda reel olarak {_pc(g)} azaldı."
    elif reel:
        s = (f"Satış son 12 ayda enflasyonun {_pc(g)} üstünde arttı; benzerlerinin medyanı {e}." if e else f"Satış son 12 ayda enflasyonun {_pc(g)} üstünde arttı.") if g >= 0 else f"Satış son 12 ayda enflasyonun {_pc(g)} altında kaldı; benzerlerinin medyanı {e}." if e else f"Satış son 12 ayda enflasyonun {_pc(g)} altında kaldı."
    else:
        s = (f"Satış son 12 ayda {_pc(g)} arttı; benzerlerinin medyanı {e}." if e else f"Satış son 12 ayda {_pc(g)} arttı.") if g >= 0 else f"Satış son 12 ayda {_pc(g)} azaldı; benzerlerinin medyanı {e}." if e else f"Satış son 12 ayda {_pc(g)} azaldı."
    p = _onceki(v, k)
    gq = gq if gq is not None and -100 < gq < 1000 else None
    ek = f"Son çeyrekte {tr.pct(gq, 1, True)}, bir önceki yıl {tr.pct(p, 1, True)}." if gq is not None and p is not None else f"Son çeyrekte {tr.pct(gq, 1, True)}." if gq is not None else f"Bir önceki yıl {tr.pct(p, 1, True)}." if p is not None else ""
    return dict(hukum=huk, ton=ton, s=s, ek=ek, cmd=f"{v.kod} FA", tip=BUYUME_TIP[reel], z=g)


BUYUME_TIP = {False: "Satışın son 12 aydaki artışı, enflasyon dahil. %8 ve üstü evet, %2 ile %8 arası yavaş, −%1 ile %2 arası yerinde sayıyor, altı küçülüyor. Bankada toplam gelir, sigortada prim.",
              True: "Satışın son 12 aydaki değişimi, enflasyondan arındırılmış. %5 ve üstü evet, −%2 ile %5 arası yavaş, altı küçülüyor. Bankada net kâr, sigortada prim."}


def _onceki(v: Veri, k: str) -> Optional[float]:
    """Ondan önceki 12 ayın aynı ölçüsü"""
    if v.bist:
        x = v.f.growth("net" if k == "g_net" else "prem" if v.tur == "UFRS_K" else "rev", v.f.last - 100, "ttm", "reel") if v.f else None
        return x if x is not None and -100 < x < 1000 else None
    f = v.f
    if not f or len(f.years) < 3 or f.day() != f.years[-1]:            # son 12 ay mali yılın kendisi değilse önceki yıl onunla kesişir
        return None
    return wfin.growth(f.A, "rev", f.years[-2])


# --- Sağlam mı? -----------------------------------------------------------------------------------------------------------------------
SAGLAM_TIP = "Üç işaret sayılır. Net borç yıllık FAVÖK'ün 1 katından azsa artı; 3 katından ve benzerlerinden çoksa ya da FAVÖK eksiyse eksi. Dokuz bilanço sınamasından (Piotroski) en az 7'si geçiliyorsa artı, en çok 3'ü geçiliyorsa eksi. Altman Z″ 5,85'in üstündeyse artı, 4,35'in ve benzerlerinin altındaysa eksi. Toplam en az 2 ise sağlam, eksiyse zayıf, arası orta."
SAGLAM_FIN = "Bankada ve sigortada borç hammaddedir. Özkaynağın varlıklara oranı ve özkaynak kârlılığı benzerlerinin medyanıyla kıyaslanır: biri iyiyken öteki kötü değilse sağlam, ikisi de kötüyse zayıf, arası orta. Medyanın onda birinden az sapma sayılmaz."


def saglam(v: Veri) -> Optional[dict]:
    m = v.me
    if v.tur != "XI_29":
        a, r = m.get("eqa"), m.get("roe")
        ea, er = v.benzer("eqa"), v.benzer("roe")
        if a is None or r is None or ea is None or er is None:
            return None
        p = sum((x > 1.1 * y) - (x < 0.9 * y) for x, y in ((a, ea), (r, er)))
        huk, ton = ("Sağlam", "good") if p > 0 else ("Zayıf", "bad") if p < -1 else ("Orta", "mid")
        return dict(hukum=huk, ton=ton, s=f"Özkaynak, varlıkların {_pc(a)} kadarı; benzerlerinde {_pc(ea)}.", ek=f"Özkaynak kârlılığı {tr.pct(r, 1)}, benzerlerinde {tr.pct(er, 1)}.", cmd=f"{v.kod} SKOR", tip=SAGLAM_FIN, z=p)
    nd, k, f, z = m.get("nd"), m.get("nde"), m.get("f"), m.get("z")
    if nd is None or f is None and k is None:
        return None
    bir = inst.SIM.get(v.r["ccy"], v.r["ccy"])
    oto = v.r["meta"].get("ind") == "Otomobil" and nd > 0                 # taşıt kredisi veren finans kolunun borcu ve varlığı da bilançoda: borç ölçüleri başka sanayi şirketiyle kıyaslanmaz
    eksi, ek_, ez = k is None and nd > 0, v.benzer("nde"), v.benzer("z")
    p = 0 if f is None else (f >= 7) - (f <= 3)
    if not oto:
        p += (nd <= 0 or k is not None and k < 1) - (eksi or k is not None and nd > 0 and k > max(3, ek_ or 0))
        p += 0 if z is None else (z > 5.85) - (z < min(4.35, ez if ez is not None else 4.35))
    huk, ton = ("Sağlam", "good") if p >= 2 else ("Zayıf", "bad") if p < 0 else ("Orta", "mid")
    if nd <= 0:
        s = f"Net borcu yok: nakdi ve kısa vadeli yatırımları borcundan {tr.big(-nd)} {bir} fazla."
    elif eksi:
        s = f"Net borç {tr.big(nd)} {bir}; FAVÖK eksi, borcu ödeyecek kazanç yok."
    else:
        s = f"Net borç {tr.big(nd)} {bir}, yıllık FAVÖK'ün {tr.fmt(k or 0, 1)} katı; benzerlerinin medyanı {tr.fmt(ek_, 1)}." if ek_ is not None and ek_ > 0 else f"Net borç {tr.big(nd)} {bir}, yıllık FAVÖK'ün {tr.fmt(k or 0, 1)} katı; benzerlerinin çoğunda nakit borçtan fazla." if ek_ is not None else f"Net borç {tr.big(nd)} {bir}, yıllık FAVÖK'ün {tr.fmt(k or 0, 1)} katı."
    o = _once_borc(v) if nd > 0 else None
    ek = [f"Net borç bir yıl önce {tr.big(o)} {bir} idi." if o and o > 0 else "", "Bunun içinde taşıt kredisi veren finans kolunun borcu da var." if oto else "", f"Dokuz bilanço sınamasının {tr.fmt(f, 0)} tanesini geçiyor." if f is not None else ""]
    return dict(hukum=huk, ton=ton, s=s, ek=" ".join(x for x in ek if x), cmd=f"{v.kod} SKOR", tip=SAGLAM_TIP, z=p)


def _once_borc(v: Veri) -> Optional[float]:
    """Bir yıl önceki net borç: BIST'te bugünkü alım gücüyle, yurt dışında hissenin parasıyla son kurdan"""
    if not v.f:
        return None
    if v.bist:
        return v.f.get("netdebt", v.f.last - 100, "q", "reel")
    k, x = wfin.fx(v.f.ccy, v.r["ccy"]), v.f.last("netdebt", 1)
    return x * k if x is not None and k else None


# --- Kim alıyor? ----------------------------------------------------------------------------------------------------------------------
KIM_TIP = "Bilinen alıcı ve satıcılar sayılır: yönetici ve ortakların son 3 aydaki net işlemi, şirketin geri alımı, yabancıların payında bir ayda en az 1 puanlık değişim, açığa satışın piyasa ortalamasının iki katını geçmesi. Küçük tutarlar sayılmaz."
KIM_TIP_D = "Bilinen alıcı ve satıcılar sayılır: yöneticilerin borsadaki alış ve satışları (ABD, Almanya, İsveç), ünlü yatırımcıların son çeyrek listeleri, hissenin düşeceğine oynayan fonlar, şirketin geri alımı. Şirketin pay sayısı bir yılda en az %0,5 azaldıysa geri alıyor, en az %2 arttıysa yeni pay çıkarıyor sayılır; arası çalışanlara verilen paylardır."


def kim(v: Veri) -> Optional[dict]:
    xs = sahip.ozet(v.r)
    if not xs:
        return None
    a, s = [x for x in xs if x.get("yon", 0) > 0], [x for x in xs if x.get("yon", 0) < 0]
    huk, ton = ("Karışık", "mid") if a and s else ("Alıcı var", "good") if a else ("Satıcı var", "bad") if s else ("Belirsiz", "mid")
    if not v.bist and len(xs) == 1 and xs[0]["cmd"].endswith("FA t=bilanco"):
        huk = "Şirketin kendisi" if a else "Pay sayısı artıyor"
    return dict(hukum=huk, ton=ton, s=xs[0]["s"], ek=" ".join(x["s"] for x in xs[1:3]), cmd=xs[0]["cmd"], cmd2=xs[1]["cmd"] if len(xs) > 1 and xs[1]["cmd"] != xs[0]["cmd"] else "", tip=KIM_TIP if v.bist else KIM_TIP_D, z=len(a) - len(s))


# --- Riski ne? ------------------------------------------------------------------------------------------------------------------------
RISK_TIP = "Son bir yılın oynaklığı, aynı borsanın büyük hisselerinin medyanıyla kıyaslanır: 0,85 katından azsa düşük, 1,2 katından çoksa yüksek, arası orta. Olağan gün: son 20 günün oynaklığıyla bir standart sapma; günlerin kabaca üçte ikisi bu aralıkta kalır."


def olagan_gun(sym: str, kind: str) -> Optional[float]:
    """Olağan günlük hareket, %: son 20 günün oynaklığı (HVT ekranındaki kutu)"""
    h = bars.hist(sym, _once(430), adj=bars.basis(kind))
    c = [x for x in h["c"] if x]
    per = 365 if kind == "CRY" else stats.DAYS
    x = reg.vol_close(c, 20, per)[-1] if len(c) > 60 else None
    return x / math.sqrt(per) if x else None


def pazar_oynakligi(v: Veri) -> Optional[float]:
    """Borsanın büyük hisselerinin bir yıllık oynaklığının medyanı: değeri en yüksek 100 şirket"""
    xs = sorted((x for x in v.sn.values() if x.get("vol250") and x.get("mcap") and not x.get("dup")), key=lambda x: -x["mcap"])[:100]
    return stats.median([x["vol250"] for x in xs]) if len(xs) >= 10 else None


def risk(v: Veri) -> Optional[dict]:
    c, ad = yil(v.r["sym"])
    gun = olagan_gun(v.r["sym"], v.r["kind"])
    if len(c) < 60 or gun is None or not v.px:
        return None
    vol, dd, pz = stats.vol(c), stats.max_dd(range(len(c)), c), pazar_oynakligi(v)
    if vol is None or dd is None:
        return None
    o = vol / pz if pz else None
    huk, ton = ("Yüksek", "bad") if o and o > OYNAK else ("Düşük", "good") if o and o < SAKIN else ("Orta", "mid") if o else ("", "yok")
    s = f"Olağan bir günde {inst.tutar(v.r, v.px * gun / 100)} ({_pc(gun)}) iner ya da çıkar."
    ek = f"Son {ad} içindeki en sert düşüşü {_pc(dd['dd'])}." + (f" Yıllık oynaklığı {_pc(vol)}; {v.ulke()} büyüklerinin medyanı {_pc(pz)}." if pz else "")
    return dict(hukum=huk, ton=ton, s=s, ek=ek, cmd=f"{v.kod} HVT", tip=RISK_TIP, z=o)


# --- Sırada ne var? --------------------------------------------------------------------------------------------------------------------
SIRA_TIP = "Bilinen en yakın gün: bilanço, temettü, genel kurul, sermaye artırımı. Temettü hakkının düştüğü gün ya da sonra alan o temettüyü almaz."


def _kalan(d: int) -> int:
    return (tr.to_date(d) - cal.date()).days


def _bilanco(r: dict) -> Tuple[int, str]:
    """BIST: sıradaki bilançonun günü ve dayanağı ("plan" şirketin takvimi, "yasal" son gün); yalnız kayıttan"""
    now, code = cal.today(), r["code"]
    i = mdb.val("SELECT k.idx FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.subject='Finansal Takvim' AND k.d>=? ORDER BY k.idx DESC LIMIT 1", code, _once(200))
    y = cache.read(f"kapn{kapx.VER}:{i}") if i else None
    ds = sorted(d for d in kapx.calendar(y[0]).values() if d >= now) if y else []
    if ds:
        return ds[0], "plan"
    x, ad = cache.read("ern:sure"), ((inst.get("EQ:" + inst.main_class(code)) or {}).get("meta") or {}).get("title")
    ds = sorted(w["d1"] for w in (x[0] if x else ()) if w.get("title") == ad and (w.get("d1") or 0) >= now) if ad else []
    return (ds[0], "yasal") if ds else (0, "")


def olaylar(v: Veri) -> List[Tuple[int, str, str]]:
    """Bilinen sıradaki günler: (gün, cümle, komut), yakından uzağa"""
    r, now, out = v.r, cal.today(), []
    sym, g = v.kod, tr.day
    if v.bist:
        d, ne = _bilanco(r)
        if d:
            out.append((d, f"Bilançoyu {g(d)} günü açıklayacak." if ne == "plan" else f"Bilanço için yasal son gün {g(d)}.", f"{sym} ERN"))
        for e in ca.events(r["code"]):
            if e["d"] >= now:
                out.append((e["d"], f"{g(e['d'])} günü temettü hakkı düşüyor: hisse başına {tr.fmt(e['cash'], 2)} TL." if e.get("cash") else f"{g(e['d'])} günü sermaye işlemi var: {ca.text(e)}.", f"{sym} DVD"))
        x = cache.read(f"gk:{now // 10000}")
        out += [(m["d"], f"Genel kurul {g(m['d'])} günü.", "CACS genel kurullar") for m in (x[0] if x else ()) if m.get("code") == r["code"] and (m.get("d") or 0) >= now]
    else:
        x = quotes.get(r["sym"])["extra"]
        x = x if x.get("er_d") or x.get("ex_d") else v.me
        d, e = x.get("er_d") or 0, x.get("ex_d") or 0
        if d >= now:
            ne = x.get("er_when")
            if x.get("er_est"):
                t = f"Bilanço {g(d)} günü kapanıştan sonra bekleniyor (tahmini)." if ne == "A" else f"Bilanço {g(d)} günü açılıştan önce bekleniyor (tahmini)." if ne == "B" else f"Bilanço {g(d)} günü bekleniyor (tahmini)."
            else:
                t = f"Bilanço {g(d)} günü kapanıştan sonra açıklanacak." if ne == "A" else f"Bilanço {g(d)} günü açılıştan önce açıklanacak." if ne == "B" else f"Bilanço {g(d)} günü açıklanacak."
            out.append((d, t, f"{sym} ERN"))
        if e >= now:
            out.append((e, f"{g(e)} günü temettü hakkı düşüyor: hisse başına {tr.fmt(x['ex_a'], 2)} {inst.SIM.get(r['ccy'], r['ccy'])}." if x.get("ex_a") else f"{g(e)} günü temettü hakkı düşüyor.", f"{sym} DVD"))
    return sorted(out)


def sira(v: Veri) -> Optional[dict]:
    xs = olaylar(v)
    if not xs:
        return None
    n = _kalan(xs[0][0])
    huk = "Bugün" if n <= 0 else "Yarın" if n == 1 else f"{n} gün sonra"
    return dict(hukum=huk, ton="yok", s=xs[0][1], ek=xs[1][1] if len(xs) > 1 else "", cmd=xs[0][2], tip=SIRA_TIP, z=n)


KURAL = (("ucuz", ucuz), ("buyume", buyume), ("saglam", saglam), ("kim", kim), ("risk", risk), ("sira", sira))


def alti(r: dict, v: Optional[Veri] = None) -> List[dict]:
    """[{k, soru, hukum, ton: good | bad | mid | yok, s: cümle, ek: tamamlayan sayılar, cmd: kanıtın ekranı, tip: eşik}]; ikinci bir ekran varsa cmd2. Verisi yetmeyen soru listede olmaz."""
    v = v or Veri(r)
    return [dict(x, k=k, soru=SORU[k]) for k, f in KURAL for x in [f(v)] if x]

"""Seri ekranları: SERI EVDS"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import bus, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..model import inst, makro as M, series, stats
from ..sources import evds
from . import action, fn
from . import ui as U
from .makro import donem, kaynak

EN_COK = 8
SOZCUK = {"YILLIK": "y", "AYLIK": "a", "DUZEY": "d", "FARK": "f", "REEL": "r", "TOPLAM": "t", "ORTALAMA": "o"}
KUME = (("Enflasyon, politika faizi ve beklenti", "TUFE.Y, POLITIKA, BEK12"), ("Aylık enflasyon: manşet ve çekirdek", "TUFE.M, TUFEC.M"), ("Kredi büyümesi ve enflasyon", "KREDI13, TUFE.Y"), ("Dolar ve swap hariç rezerv", "USDTRY, REZSH"),
        ("Mevduat ve ticari kredi faizi", "MEVDUAT3A, KRTICARI, TLREF.B"), ("Borsa ve yabancının net alımı", "XU100, YAB.HISSE.N"), ("Cari denge ve enerji", "CARI12, ENERJINET"), ("Üretici fiyatı tüketiciye geçiyor mu", "TUFE.Y, UFE.Y"),
        ("ABD 10 yıllık ve altın", "FRED.DGS10, XAUUSD"), ("Gelişen ülke risk farkı ve dolar endeksi", "EMSPREAD, FRED.DTWEXBGS"))

_havuz = ThreadPoolExecutor(4, thread_name_prefix="seri")
_suren: Dict[str, Future] = {}


# --- serileri toplama -------------------------------------------------------------------------------------
def _al(k: str) -> dict:
    x = dict(M.coz(k))
    x["s"] = x["al"](0)
    return x


def _topla(c, ks: Sequence[str]) -> Dict[str, dict]:
    """Serileri aynı anda ister. Kaynaktan ilk kez gelen gecikirse ekran beklemez; gelince yenilenir."""
    isler = {}
    for k in dict.fromkeys(ks):
        f = _suren.get(k)
        if f is None:
            f = _suren[k] = _havuz.submit(_al, k)
        isler[k] = f
    wait(list(isler.values()), timeout=9)
    out, hata = {}, []
    for k, f in isler.items():
        if not f.done():
            c.warn(f"{k} kaynaktan alınıyor; gelince ekran yenilenir.")
            f.add_done_callback(lambda q, k=k: (_suren.pop(k, None), None if q.exception() else bus.publish("snap", {"key": "seri"})))
            continue
        _suren.pop(k, None)
        try:
            x = f.result()
            if x["s"][0]:
                out[k] = x
            else:
                hata.append(NoData(f"{k} için veri yok"))
        except (FetchError, UserError) as e:
            hata.append(e)
        except Exception as e:
            log.exception("Seri alınamadı: %s", k)
            hata.append(UserError(f"{k} okunamadı", hint=str(e)[:120]))
    if hata and not out and len(isler) == len(hata):
        raise hata[0]
    for e in hata:
        c.warn(" ".join(x for x in (e.message() if isinstance(e, FetchError) else str(e), getattr(e, "hint", "")) if x))
    return out


def _kodlar(t: str) -> List[Tuple[str, str]]:
    """'TUFE:y, POLITIKA' → [('TUFE', 'y'), ('POLITIKA', '')]"""
    out = []
    for x in re.split(r"[,;\s]+", t):
        if not x:
            continue
        m = re.match(r"^(.+):([dyakftor])$", x)
        out.append((m.group(1), m.group(2)) if m else (x, ""))
    return list(dict.fromkeys(out))


def _bicim(u: str, v: Sequence[float]) -> Tuple[float, str, str]:
    """Çarpan, birim adı, ekran biçimi"""
    k, a, f = M.birim(u, max((abs(x) for x in v), default=0) >= 1e5)
    return k, {"USD": "dolar", "": "endeks ya da kur"}.get(a, a), f


def _yay(x: float, u: str) -> str:
    return M.yaz(x, "" if u in ("ss", "endeks") else u)


# --- SERI -----------------------------------------------------------------------------------------------------------
@fn("SERI", "Seri çizici", "Makro", alias=("FRED", "GRAF"), topics=("snap", "eod"), ex="SERI TUFE.Y POLITIKA",
    desc="Makro göstergeleri, EVDS ve FRED kodlarını, kur ve fiyatları birlikte çizer: dönüşümler, 100 bazlı kıyas, korelasyon ve hangi serinin önden gittiği")
def seri(c):
    yaz, t0, r0, v0 = [], None, None, None
    for a in list(c.args):
        u = M._norm(a)
        if u in SOZCUK:
            t0 = SOZCUK[u]
        elif re.match(r"^(1|3|5|10|20)Y$", u):
            r0 = u[:-1]
        elif u == "100":
            v0 = "b"
        else:
            yaz.append(a.strip(",;"))
    ilk = ([c.r["code"] if c.r and c.r["kind"] == "MAC" else c.r["sym"]] if c.r else [c._s0] if c._s0 else []) + [x for x in yaz if x]
    met = c.text("k", "Seriler", ", ".join(ilk) or "TUFE.Y, POLITIKA, BEK12", w=360, tip="Virgülle ayır. Katalog kodu (TUFE), EVDS (TP.…), FRED.KOD, WB.TUR.KOD, IMF.TUR.KOD, piyasa sembolü (USDTRY) ya da ifade (TUFE.Y-POLITIKA). Tek seriye dönüşüm için sonuna :y ekle")
    t = c.opt("t", "Dönüşüm", M.DONUSUM[:8], t0 or "d", kind="select")
    v = c.opt("v", "Eksen", [("o", "Kendi birimi"), ("b", "100 bazlı"), ("z", "Standart puan")], v0 or "o")
    f = c.opt("f", "Dönem", [("", "Kendi"), ("H", "Haftalık"), ("A", "Aylık"), ("C", "Çeyreklik"), ("Y", "Yıllık")], "", kind="select")
    n = c.opt("n", "Dönem değeri", [("s", "Son"), ("o", "Ortalama"), ("t", "Toplam")], "s", kind="select") if f else "s"
    r = c.opt("r", "Aralık", [("1", "1 yıl"), ("3", "3 yıl"), ("5", "5 yıl"), ("10", "10 yıl"), ("20", "20 yıl"), ("0", "Tümü")], r0 or "10")
    ks = _kodlar(met)
    if not ks:
        raise UserError("Çizilecek seri yaz", hint="Örnek: SERI TUFE.Y POLITIKA")
    if len(ks) > EN_COK:
        c.warn(f"En çok {EN_COK} seri çizilir; ilk {EN_COK} seri alındı.")
        ks = ks[:EN_COK]
    ham = _topla(c, [k for k, _ in ks])
    bas = M._geri(cal.today(), int(r)) if r != "0" else 0
    xs = []
    for i, (k, tk) in enumerate(ks):
        if k in ham:
            x = _isle(c, dict(ham[k], yaz=M._norm(k)), tk or t, f, n, bas)
            if x:
                xs.append(dict(x, renk=len(xs) + 1))
    if not xs:
        raise NoData("Bu aralık ve dönüşümle çizilecek veri kalmadı", "Aralığı uzat ya da dönüşümü değiştir.")
    c.sub = ", ".join(x["ad"] for x in xs[:3]) + (f" ve {len(xs) - 3} seri daha" if len(xs) > 3 else "")
    for a in dict.fromkeys(_kaynak(x["kod"]) for x in xs):
        y = max((x for x in xs if _kaynak(x["kod"]) == a), key=lambda x: x["d"][-1])
        kaynak(c, a, y["d"][-1], y["f"])
    out = _grafikler(c, xs, v, bas) + [_tablo(xs)]
    if len(xs) > 1:
        out += _iliski(c, xs, t)
    return [b for b in out + _baslangic(c) if b]


KAYNAK = {"evds": "TCMB EVDS", "TP": "TCMB EVDS", "fred": "FRED", "FRED": "FRED", "wb": "Dünya Bankası", "WB": "Dünya Bankası", "imf": "IMF", "IMF": "IMF", "bist": "Borsa İstanbul", "EQ": "Borsa İstanbul", "IDX": "Borsa İstanbul", "CRY": "Binance", "FUND": "TEFAS"}


def _kaynak(k: str) -> str:
    if k in M.SANAL:
        return "TCMB EVDS"
    if k in series.CAT:
        t = (M.tabanlar(k) or [k])[0]
        k = (series.CAT.get(t) or {}).get("src") or t
    b = re.split(r"[:.]", k)[0]
    return KAYNAK.get(b) or ("CNBC" if ":" in k else "Hesap")


def _isle(c, x: dict, t: str, f: str, n: str, bas: int) -> Optional[dict]:
    """Dönem indirme, dönüşüm ve aralık."""
    d, v = x["s"]
    fr, u = x["f"], x["birim"]
    if f and M.SIKLIK[f] > M.SIKLIK.get(fr, 0):
        d, v = M.seyrelt(d, v, f, n)
        fr = f
    elif f and f != fr:
        c.warn(f"{x['ad']} zaten {M.DONEM.get(fr, 'daha seyrek')}; daha sık döneme çevrilemez.")
    if t == "r" and (u in ("USD", "EUR", "GBP") or u.endswith("USD")):
        c.warn(f"{x['ad']} TL değil; TÜFE'den arındırılmadı.")
        t = "d"
    try:
        d, v, u, ek = M.donustur(d, v, t, fr, u, series.cpi_daily() if t == "r" else None)
    except UserError as e:
        c.warn(f"{x['ad']}: {e}")
        return None
    i = next((j for j, q in enumerate(d) if q >= bas), len(d))
    d, v = d[i:], v[i:]
    if len(d) < 2:
        c.warn(f"{x['ad']}: bu aralıkta veri yok.")
        return None
    return dict(x, d=d, v=v, birim=u, f=fr, t=t, ek=ek, ad=x["ad"] + (f", {ek}" if ek else ""), kisa=x["yaz"].split(":")[-1] + (f":{t}" if t != "d" else ""), oran=u in ("%", "puan") or min(v) <= 0)


def _grafikler(c, xs: List[dict], v: str, bas: int) -> list:
    """Birimi ve ölçeği aynı olanlar tek eksende; ötekiler alt alta. İkinci eksen kullanılmaz: iki ayrı ölçek olmayan ilişkiyi var gösterir."""
    nk = max(400, 6000 // len(xs))
    kalin = {"C": 120, "A": 45, "H": 12, "Y": 400}
    ort = dict(range=0, ranges=False, xf="ym")
    if v in ("b", "z"):
        ss = []
        b0 = max(x["d"][0] for x in xs)
        for x in xs:
            q = [(a, b) for a, b in zip(x["d"], x["v"]) if a >= b0] if v == "b" else list(zip(x["d"], x["v"]))
            if v == "b":
                if x["oran"] or not q or q[0][1] <= 0:
                    c.warn(f"{x['ad']} oran ya da sıfırın altına inen bir seri; 100 bazlı çizilmez.")
                    continue
                w = [100 * b / q[0][1] for _, b in q]
            else:
                m, s = stats.mean([b for _, b in q]), stats.std([b for _, b in q])
                if not s:
                    continue
                w = [(b - m) / s for _, b in q]
            ss.append(U.series(x["ad"], *U.thin([a for a, _ in q], w, nk), color=x["renk"], slack=kalin.get(x["f"], 6)))
        if ss:
            log_ = v == "b" and max(max(q for q in s["v"] if q is not None) for s in ss) > 400
            return [U.line("Başlangıç 100" if v == "b" else "Standart puan", ss, f="n1" if v == "b" else "n2", h=400, log=v == "b", logon=log_, refs=[(100 if v == "b" else 0, "")],
                           note=(f"Hepsi {tr.day(b0)} gününde 100: çizgiler o günden bu yana değişimi gösterir." + (" Dikey eksen logaritmiktir." if log_ else "")) if v == "b" else "Her değerin aralık ortalamasından kaç standart sapma uzakta olduğu. Yön ve zamanlama kıyaslanır, büyüklük kıyaslanmaz.", **ort)]
        c.warn("Bu seçimle çizilecek seri kalmadı; kendi birimleriyle gösterildi.")
    gr: List[dict] = []
    for x in xs:
        k, a, f = _bicim(x["birim"], x["v"])
        buy = stats.quantile([abs(q) for q in x["v"]], 0.95) or 0
        anahtar = a if x["birim"] in ("%", "puan") or a in ("TL", "dolar", "adet", "kişi") else x["kod"]
        g = next((g for g in gr if g["k"] == anahtar and g["f"] == f and (not g["b"] or not buy or max(g["b"], buy) / min(g["b"], buy) < 25)), None)
        if g is None:
            g = {"k": anahtar, "a": a, "f": f, "b": buy, "xs": []}
            gr.append(g)
        g["xs"].append((x, k))
    out = []
    for g in gr:
        tek = len(g["xs"]) == 1
        ss = []
        for x, k in g["xs"]:
            hist = tek and x["t"] in ("a", "f") and x["f"] in ("A", "C", "Y") and len(x["d"]) <= 400
            d, w = (x["d"], x["v"]) if hist else U.thin(x["d"], x["v"], nk)
            ss.append(U.series(x["ad"], d, [q * k for q in w], color=x["renk"], slack=kalin.get(x["f"], 6), **({"kind": "hist"} if hist else {"kind": "step"} if x["kod"] in ("POLITIKA", "FEDFUNDS", "ECBRATE") and x["t"] == "d" else {})))
        eksi = any(min(x["v"]) < 0 < max(x["v"]) for x, _ in g["xs"])
        poz = all(min(x["v"]) > 0 for x, _ in g["xs"])
        ad = g["xs"][0][0]["ad"] if tek else "Seriler, " + {"%": "yüzde"}.get(g["a"], g["a"])
        out.append(U.line(ad + (f" · {g['a']}" if tek and g["a"] not in ("endeks ya da kur", "endeks") else ""), ss, f=g["f"], dec=2 if g["f"] != "big" else None, h=400 if len(gr) == 1 else 260, log=poz and g["a"] not in ("%", "puan"), refs=[(0, "")] if eksi else [], **ort))
    if len(gr) > 1:
        out[-1]["note"] = "Birimi ya da ölçeği farklı seriler ayrı çizilir. Aynı grafikte görmek için ekseni “100 bazlı” ya da “Standart puan” yap."
    return out


def _tablo(xs: List[dict]) -> dict:
    rs = []
    for x in xs:
        d, v, u, f = x["d"], x["v"], x["birim"], x["f"]
        n = series.PER_YEAR.get(f, 250)
        j = M.yil_once(d, len(d) - 1, n)
        lo, hi = min(range(len(v)), key=v.__getitem__), max(range(len(v)), key=v.__getitem__)
        rs.append({"kod": U.cell(x["kisa"], x["not"] or "", cmd=x["cmd"] or None), "ad": x["ad"], "son": _yay(v[-1], u), "d": donem(d[-1], f), "p": _yay(v[-2], u), "y": _yay(v[j], u) if j is not None else None, "ort": _yay(stats.mean(v), u), "ss": _yay(stats.std(v), "puan" if u == "%" else u),
                   "lo": U.cell(_yay(v[lo], u), donem(d[lo], f, True)), "hi": U.cell(_yay(v[hi], u), donem(d[hi], f, True)), "yz": stats.rank_pct(v[-1], v) if len(v) >= 8 else None, "n": len(v), "b": donem(d[0], f)})
    return U.table("Özet", [U.col("kod", "Kod"), U.col("ad", "Seri", w="wide"), U.col("son", "Son", al="r"), U.col("d", "Dönem"), U.col("p", "Önceki", al="r"), U.col("y", "1 yıl önce", al="r"), U.col("ort", "Ortalama", al="r"), U.col("ss", "Std. sapma", al="r"), U.col("lo", "En düşük", al="r"), U.col("hi", "En yüksek", al="r"),
                            U.col("yz", "Yeri", "bar", dec=0, tip="Son değerin seçilen aralıktaki sırası: 0 en düşük, 100 en yüksek"), U.col("n", "Gözlem", "int"), U.col("b", "Başlangıç")], rs, nosort=True, search=False, note="Seçilen aralık ve dönüşüm üzerinden. Grafiklerin CSV düğmesi çizilen noktaları indirir; uzun günlük serilerde noktalar seyreltilir.")


EKLI = {"hafta": "haftalık", "ay": "aylık", "çeyrek": "çeyreklik", "yıl": "yıllık"}
GEC = {"H": (26, 52, "hafta"), "A": (12, 36, "ay"), "C": (8, 16, "çeyrek"), "Y": (5, 10, "yıl")}


def _iliski(c, xs: List[dict], t: str) -> list:
    """Korelasyon, gecikmeli ilişki, saçılım. Trendli düzeyler rastlantıyla da birlikte gider; bu yüzden düzeyde dönemlik değişim kullanılır."""
    taban = c.opt("i", "İlişki", [("c", "Dönemlik değişimlerle"), ("s", "Çizilen değerlerle")], "c" if all(x["t"] in ("d", "r", "t", "o") for x in xs) else "s", kind="select")
    fr = M.ortak_frekans([x["f"] for x in xs])
    m, w, ad = GEC[fr]
    ds: Dict[int, int] = {}
    ms = []
    for x in xs:
        q = M.donemle(x["d"], x["v"], fr)
        ds.update({M.sira(a, fr): a for a in x["d"]})
        ms.append(M.degisim(q, x["oran"]) if taban == "c" else q)
    bir = lambda x: "puan" if taban == "c" and x["birim"] in ("%", "puan") else "%" if taban == "c" and not x["oran"] else x["birim"]
    b = c.opt("b", "Karşı seri", [(str(i), x["kisa"]) for i, x in enumerate(xs) if i], "1", kind="select") if len(xs) > 2 else "1"
    b = int(b)
    out, A = [], xs[0]
    rs = []
    for i in range(1, len(xs)):
        g = [q for q in M.gecikme(ms[0], ms[i], m) if q[1] is not None]
        o = next((q for q in g if q[0] == 0), None)
        if not o:
            continue
        e = max(g, key=lambda q: abs(q[1]))
        s = M.esik(e[2], len(g))
        rs.append({"ad": U.cell(xs[i]["kisa"], xs[i]["ad"]), "r0": o[1], "r": e[1], "k": "aynı dönem" if e[0] == 0 else f"{xs[i]['kisa'] if e[0] > 0 else A['kisa']} {abs(e[0])} {ad} önden", "s": s, "y": "eşiği aşıyor" if s is not None and abs(e[1]) > s else "rastlantıdan ayrılmıyor", "n": o[2], **({"_s": "hl"} if i == b and len(xs) > 2 else {})})
    if not rs:
        return [U.note("Serilerin ortak dönemi ilişki hesabı için kısa (en az 12 dönem gerekir).")]
    ne = "dönemlik değişimleri" if taban == "c" else "çizilen değerleri"
    kor = None
    if len(xs) > 2:
        mat = [[1.0 if i == j else _kor(ms[i], ms[j]) for j in range(len(xs))] for i in range(len(xs))]
        kor = U.heat(f"Korelasyon: serilerin {M.DONEM[fr]} {'değişimleri' if taban == 'c' else 'değerleri'}", [x["kisa"] for x in xs], [x["kisa"] for x in xs], mat, f="n2", lo=-1, hi=1, scale="div")
    tb = U.table(f"{A['kisa']} ile ilişki", [U.col("ad", "Seri"), U.col("r0", "Aynı dönem", "n2"), U.col("r", "En güçlü", "n2"), U.col("k", "Zamanlama"), U.col("s", "Eşik", "n2", tip="Birbirinden bağımsız iki seride, denenen gecikmelerin en büyüğünün %5 olasılıkla aşacağı korelasyon"), U.col("y", "Sonuç"), U.col("n", "Dönem", "int")], rs, nosort=True, search=False, csv=False,
                 note=f"İki serinin {ne} arasında, ±{m} {ad} gecikme denenerek. Eşiği aşmak nedensellik değildir; " + ("iç içe geçen dönemler (yıllık değişim, 12 aylık toplam) ve " if any(x["t"] in ("y", "t", "o", "k") or ".Y" in x["kod"] for x in xs) else "") + "ortak eğilim eşiği olduğundan düşük gösterir.")
    out.append(U.row(kor, tb, w=(2, 3)) if kor else tb)
    B = xs[b]
    g = [q for q in M.gecikme(ms[0], ms[b], m)]
    s = M.esik(max(q[2] for q in g))
    cb = U.bars(f"{B['kisa']} kaç {ad} önden gidiyor?", [f"{q[0]:+d}".replace("-", "−") if q[0] else "0" for q in g], [{"name": "Korelasyon", "v": [q[1] for q in g], "color": 1}], f="n2", h=250, refs=[(s, "eşik"), (-s, "")] if s else [], labels=False,
                note=f"Sağ taraf (+): {B['kisa']} önce hareket ediyor, {A['kisa']} arkadan geliyor. Kesikli çizgi tek bir gecikme için %5 rastlantı eşiği.")
    ts = sorted(k for k in ms[0] if k in ms[b])
    o = stats.ols([ms[0][k] for k in ts], [ms[b][k] for k in ts]) if len(ts) >= 12 else None
    sac = None
    if o:
        ka, _, fa = _bicim(bir(A), [ms[0][k] for k in ts])
        kb, _, fb = _bicim(bir(B), [ms[b][k] for k in ts])
        sn = ts[-1]
        kt = lambda x: ("aylık değişim" if fr == "A" else M.DONEM[fr] + " değişim") if taban == "c" else "değer"
        pts = [{"x": ms[b][k] * kb, "y": ms[0][k] * ka, "n": donem(ds.get(k), fr, True), "g": 1 if k == sn else 0} for k in ts[-500:]]
        sac = U.scatter(f"{A['kisa']} ve {B['kisa']}, aynı dönem", pts, (f"{B['kisa']}, {kt(B)}", fb), (f"{A['kisa']}, {kt(A)}", fa), line=(o["a"] * ka, o["b"] * ka / kb), groups=["Dönemler", f"Son: {donem(ds.get(sn), fr)}"], h=300,
                        note=f"Doğrunun açıkladığı pay: %{tr.fmt((o['r2'] or 0) * 100, 0)} ({len(ts)} dönem).")
    ky = M.kayan(ms[0], ms[b], w)
    kg = U.line(f"İlişki zamanla değişiyor mu: {w} {EKLI[ad]} korelasyon", [U.series(f"{A['kisa']} – {B['kisa']}", [ds[k] for k, _ in ky if k in ds], [q for k, q in ky if k in ds], color=1, slack=400)], f="n2", h=230, range=0, ranges=False, xf="ym", refs=[(0, "")], note="İşaret değiştiren ya da sıfıra yaklaşan ilişkiye güvenilmez.") if len(ky) > 12 else None
    out.append(U.row(cb, sac) if sac else cb)
    out.append(kg)
    return out


def _kor(a: Dict[int, float], b: Dict[int, float]) -> Optional[float]:
    q = M.gecikme(a, b, 0)[0]
    return q[1]


def _baslangic(c) -> list:
    """Hazır kümeler ve kayıtlı dış seriler."""
    dis = _kayitli()
    hz = U.table("Hazır kümeler", [U.col("a", "Konu"), U.col("k", "Seriler", w="wide")], [{"a": U.cell(a, cmd="SERI " + k.replace(",", "")), "k": k, "_cmd": "SERI " + k.replace(",", "")} for a, k in KUME], nosort=True, search=False, csv=False, note="Katalogdaki göstergeler `MAC`, EVDS serileri `EVDS` ekranında. FRED kodu, fred.stlouisfed.org'daki seri sayfasının adıdır: `SERI FRED.DGS10`")
    if not dis:
        return [hz]
    return [U.row(hz, U.table("Kaydettiğin seriler", [U.col("ad", "Seri", w="wide"), U.col("id", "Kod"), U.col("d", "Son"), U.col("x", "")], dis, nosort=True, search=len(dis) > 15, limit=12, csv=False, note="Çizdiğin EVDS ve FRED serileri de buraya eklenir."))]


def _kayitli() -> List[dict]:
    """Katalog dosyası dışında eklenen EVDS ve FRED serileri. Programın kendi tanıttıkları (M.EK) başka grupla yazılır; kodu sonradan değişenler de listede görünmez."""
    ek = {q[0] for q in M.EK.values()}
    kat = {(s.get("src") or "").split(":", 1)[-1] for s in series.CAT.values()}
    out = []
    for r in mdb.rows("SELECT s.id,s.name,s.freq,s.last_d FROM series s JOIN inst i ON i.sym='MAC:'||s.id WHERE i.active=1 AND s.grp IN ('EVDS','FRED') AND (s.id LIKE 'TP.%' OR s.id LIKE 'FRED.%') ORDER BY s.name"):
        if r["id"] in series.CAT or r["id"] in ek or r["id"] in kat or r["name"] in (None, "", r["id"]):      # adsızlar türetilmiş serilerin ara girdisi
            continue
        out.append({"ad": U.cell(r["name"] or r["id"], cmd=f"SERI {r['id']}"), "id": r["id"], "d": donem(r["last_d"], r["freq"] or "A") if r["last_d"] else None, "x": " ", "_act": [{"label": "Kaldır", "do": "seri_sil", "body": {"kod": r["id"]}, "ask": f"{r['name'] or r['id']} katalogdan kaldırılsın mı? İstediğinde yeniden eklenebilir."}]})
    return out


DIS_KOD = re.compile(r"^(TP|FRED)\.[A-Z0-9_.]{1,60}$")


@action("seri_ekle")
def seri_ekle(b: dict) -> dict:
    """EVDS ya da FRED serisini kataloğa ekler; geçmişi arkada iner."""
    k = str(b.get("kod") or "").strip().upper()
    if not DIS_KOD.match(k):
        raise UserError("Yalnız TP.… ve FRED.… kodları eklenir")
    ad, f = re.sub(r"\s+", " ", str(b.get("ad") or "")).strip()[:300], str(b.get("f") or "")
    if ad and f in M.SIKLIK:
        series.register(k, ad, f, M.birim_tahmin(ad), "EVDS" if k.startswith("TP.") else "FRED")
    else:
        ad = M.coz(k)["ad"]
    mdb.ex("UPDATE inst SET active=1 WHERE sym=?", "MAC:" + k)
    inst.clear()
    M.arkada("seri:" + k, lambda: series.ensure(k))
    return {"msg": f"Kataloğa eklendi: {ad}"}


@action("seri_sil")
def seri_sil(b: dict) -> dict:
    """Sonradan eklenen seriyi katalogdan kaldırır; katalog dosyasındakilere dokunmaz."""
    k = str(b.get("kod") or "").strip().upper()
    if not DIS_KOD.match(k) or k in series.CAT:
        raise UserError("Bu seri buradan kaldırılamaz")
    r = mdb.row("SELECT name FROM series WHERE id=?", k)
    if not r:
        raise UserError("Seri kayıtlı değil", 404)
    mdb.ex("UPDATE inst SET active=0 WHERE sym=?", "MAC:" + k)
    inst.clear()
    return {"msg": f"Kaldırıldı: {r['name'] or k}"}


# --- EVDS ------------------------------------------------------------------------------------------------------------
KISALTMA = {"TCMB", "TÜİK", "HMB", "İTO", "BDDK", "BIST", "IMF", "OECD", "BIS", "TÜFE", "ÜFE", "YD-ÜFE", "DİBS", "GSYH", "TOBB", "OSD", "UND", "MKK", "TL", "ABD", "EIA", "SEDDK", "TMSF", "KKTC", "NACE", "ISIC", "BEC", "SITC", "SPK", "KOBİ", "GSYİH", "EFT", "FAST", "YP", "TP", "AB", "TEİAŞ", "SAGP", "USD", "EUR", "KMH", "DTH", "ÖTV", "KDV", "BSMV", "POS", "ATM", "BKM", "ÖİB", "STB", "TÜSİAD"}
GUN_ = {"C": 800, "Y": 1900, "A": 430}


def _ad(s: str) -> str:
    """Kaynaktaki ad: fazla boşluk ve yinelenen “(Arşiv)” ekleri atılır; arşiv olduğu ayrıca söylenir."""
    return re.sub(r"(\s*\(Arşiv\))+\s*$", "", re.sub(r"\s+", " ", s or "").strip())


def _cumle(s: str) -> str:
    """BÜYÜK HARFLİ BAŞLIK (TCMB) → Büyük harfli başlık (TCMB)"""
    s = re.sub(r"\s+", " ", s or "").strip()
    h = [x for x in s if x.isalpha()]
    if not h or sum(1 for x in h if x == tr.upper(x) and x != tr.lower(x)) < 0.7 * len(h):
        return s
    w = [x if re.sub(r"[^\w-]", "", x) in KISALTMA else tr.lower(x) for x in s.split(" ")]
    t = " ".join(w)
    return tr.upper(t[:1]) + t[1:]


def _kes(s: str, n: int = 56) -> str:
    """Uzun metni virgül ya da boşlukta keser."""
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else re.sub(r"[,\s]+\S*$", "", s[:n]) + "…"


def _agac(c) -> List[dict]:
    v = c.cached("evds:katalog", 7 * 86400, evds.catalog, src="TCMB EVDS")
    return v or []


def _konular(v: List[dict]) -> Tuple[Dict[int, dict], Dict[int, int]]:
    by = {x["id"]: x for x in v}

    def kok(i: int) -> int:
        for _ in range(6):
            p = by[i]["parent"]
            if p is None or p == -1 or p not in by:
                return i
            i = p
        return i
    return by, {i: kok(i) for i in by}


@fn("EVDS", "TCMB veri gezgini", "Makro", topics=("snap",), ex="EVDS kredi kartı", desc="TCMB'nin veri dağıtım sistemindeki bütün konular, gruplar ve seriler: ara, çiz, kataloğa ekle")
def evds_(c):
    met = " ".join(([c._s0] if c._s0 else []) + c.args).strip()
    c.args = []
    grup = met if re.match(r"^bie_\w+$", met, re.I) else ""
    kod = met.upper() if re.match(r"^TP\.[\w.]+$", met, re.I) else ""
    q = c.text("q", "Ara", "" if grup or kod else met, w=240, tip="Seri ya da grup adında aranır: kredi kartı, konut, ihracat, turizm")
    g = c.p.get("g") or grup
    v = _agac(c)
    by, kok = _konular(v)
    ust = [x for x in v if kok[x["id"]] == x["id"]]
    ust.sort(key=lambda x: (x["id"] == 0, tr.fold(x["name"])))
    k = c.opt("k", "Konu", [("", "Bütün konular")] + [(str(x["id"]), _cumle(x["name"])) for x in ust], "", kind="select")
    if kod and not c.p.get("q"):
        s = next((x for x in M.evds_ara(kod)["seriler"] if x["code"] == kod), None)
        if s is None:
            raise UserError(f"EVDS'te “{kod}” kodlu seri yok", 404, "Kod yerine konusunu yaz: EVDS kredi kartı")
        g = g or s["grup"]
    if g:
        return _grup(c, v, by, kok, g, kod)
    if q:
        return _ara(c, v, by, kok, q)
    if k:
        return _konu(c, v, by, kok, int(k))
    return _ana(v, by, kok, ust)


def _ana(v, by, kok, ust) -> list:
    rs = []
    for x in ust:
        alt = [y for y in v if y["parent"] == x["id"]]
        n = sum(len(y["groups"]) for y in v if kok[y["id"]] == x["id"])
        rs.append({"ad": U.cell(_cumle(x["name"]), cmd=f"EVDS k={x['id']}"), "alt": " · ".join(re.sub(r"\s*\((TCMB|TÜİK|HMB|İTO)\)$", "", _cumle(y["name"])) for y in alt if x["id"] != 0) or "Güncellenmesi durmuş seriler", "n": n, "_cmd": f"EVDS k={x['id']}", **({"_s": "i1"} if x["id"] == 0 else {})})
    dis = _kayitli()
    return [U.tiles([("Konu", len(ust) - 1, "int", "ana başlık", "str"), ("Veri grubu", sum(len(x["groups"]) for x in v if kok[x["id"]] != 0), "int", "güncel", "str"), ("Arşiv grubu", sum(len(x["groups"]) for x in v if kok[x["id"]] == 0), "int", "güncellenmiyor", "str")]),
            U.table("Konular", [U.col("ad", "Konu", w="wide"), U.col("alt", "İçinde", w="wide"), U.col("n", "Grup", "int")], rs, nosort=True, search=False, csv=False, note="Konuya tıkla ya da yukarıdan ara: kredi kartı, konut, ihracat, turizm…"),
            U.table("Kaydettiğin seriler", [U.col("ad", "Seri", w="wide"), U.col("id", "Kod"), U.col("d", "Son"), U.col("x", "")], dis, nosort=True, limit=20, csv=False) if dis else U.note("Bir gruptaki “Kataloğa ekle” düğmesi seriyi burada toplar; sonra adıyla da aranır ve `MAC`, `SERI`, `GP` ekranlarında açılır.")]


def _konu(c, v, by, kok, k: int) -> list:
    if k not in by:
        raise UserError("Böyle bir konu yok", 404)
    c.sub = _cumle(by[k]["name"])
    rs = []
    for x in v:
        if kok[x["id"]] != k or not x["groups"]:
            continue
        yol = _cumle(x["name"]) if x["level"] != 3 or x["parent"] not in by else _cumle(by[x["parent"]]["name"]) + " · " + _cumle(x["name"])
        for g in x["groups"]:
            rs.append({"g": yol, "ad": U.cell(_ad(g["name"]), cmd=f"EVDS {g['code']}"), "f": M.DONEM.get(evds.freq_code(g["freq"]), tr.lower(g["freq"])), "src": _kes(g["src"]), "kod": g["code"], "_cmd": f"EVDS {g['code']}"})
    if not rs:
        raise NoData("Bu konuda veri grubu yok")
    rs.sort(key=lambda x: tr.fold(x["g"]))
    return [U.table(f"{_cumle(by[k]['name'])}: veri grupları", [U.col("ad", "Grup", w="wide"), U.col("f", "Dönem"), U.col("src", "Kaynak"), U.col("kod", "Kod")], rs, group="g", nosort=True, search=True, limit=400, csv=False)]


def _grup_bul(v, g: str) -> Tuple[Optional[dict], Optional[dict]]:
    for x in v:
        for y in x["groups"]:
            if y["code"].lower() == g.lower():
                return x, y
    return None, None


def _ekle_dugmesi(k: str, ad: str, f: str, var: set) -> dict:
    return {} if k in var else {"_act": [{"label": "Kataloğa ekle", "do": "seri_ekle", "body": {"kod": k, "ad": ad, "f": f}}]}


def _var() -> set:
    return {r["code"] for r in mdb.rows("SELECT code FROM inst WHERE kind='MAC' AND active=1")} | {(s.get("src") or "").split(":", 1)[-1] for s in series.CAT.values()}


def _grup(c, v, by, kok, g: str, kod: str) -> list:
    k, x = _grup_bul(v, g)
    ss = c.cached(f"evds:grup:{g.lower()}", 86400, lambda: evds.group(x["code"] if x else g), src="TCMB EVDS")
    if not ss:
        raise NoData("Bu grupta seri yok")
    ad = _ad(x["name"]) if x else g
    c.sub = ad
    if k is not None and kok[k["id"]] == 0:
        c.warn("Bu grup arşivde: güncellenmiyor.")
    fr = max({s["freq"] for s in ss}, key=[s["freq"] for s in ss].count)
    son = {}
    if len(ss) <= 120:
        b = M._geri(cal.today(), 1) if fr in ("G", "I", "H") else tr.ymd(cal.date() - dt.timedelta(days=GUN_.get(fr, 430)))
        q, neden = M._elde(f"evds:son:{g.lower()}", 6 * 3600, lambda: {a: [w[-1], w[-2] if len(w) > 1 else None, _yillik(w, fr)] for a, w in evds.series([s["code"] for s in ss], b, cal.today(), "I" if fr == "G" else fr).items() if w}, "TCMB EVDS", ilk=False)
        if q is None:
            c.warn("Son değerler alınıyor; gelince tabloya eklenir." if neden == M.ALINIYOR else f"Son değerler okunamadı: {neden}")
        son = q or {}
    var = _var()
    rs = []
    en = min(s["level"] for s in ss)
    for s in ss:
        w = son.get(s["code"])
        u = M.birim_tahmin(s["name"])
        rs.append({"ad": U.cell("\u2003" * min(4, s["level"] - en) + _ad(s["name"]), cmd=f"SERI {s['code']}"), "kod": s["code"], "v": _say(w[0][1]) if w else None, "d": donem(w[0][0], fr) if w else None, "p": _say(w[1][1]) if w and w[1] else None, "y": w[2] if w and u != "%" else None, "mac": U.cell("Ayrıntı", cmd=f"MAC {s['code']}"), "x": "katalogda" if s["code"] in var else " ", "_cmd": f"SERI {s['code']}", **({"_s": "hl"} if s["code"] == kod else {}), **_ekle_dugmesi(s["code"], s["name"], s["freq"], var)})
    ilk = [s["code"] for s in ss if s["level"] == en][:6]
    ust = [("Konu", _cumle(by[kok[k["id"]]]["name"]), "str", "", "", f"EVDS k={kok[k['id']]}"), ("Kaynak", re.sub(r"\s+", " ", x["src"]) or "–", "str"), ("Dönem", M.DONEM.get(fr, "–"), "str"), ("Seri sayısı", len(ss), "int"), ("Kod", x["code"], "str"), ("Birlikte çiz", f"İlk {len(ilk)} seri", "str", "", "", "SERI " + " ".join(ilk))] if x and k else []
    cols = [U.col("ad", "Seri", w="wide"), U.col("v", "Son", al="r"), U.col("d", "Dönem"), U.col("p", "Önceki", al="r"), U.col("y", "Yıllık", "pc", dec=1, tip="Bir yıl önceki aynı döneme göre değişim")] if son else [U.col("ad", "Seri", w="wide")]
    return [U.kv(ad, ust, cols=3) if ust else None, U.table("Seriler", cols + [U.col("kod", "Kod"), U.col("mac", ""), U.col("x", "")], rs, nosort=True, search=True, limit=150, note="Satıra tıklayınca seri çizilir. Birden çok seri için: SERI KOD1 KOD2" + (". 120'den çok serili grupta son değerler gösterilmez." if len(ss) > 120 else ""))] if ust else [U.table(ad, cols + [U.col("kod", "Kod"), U.col("mac", ""), U.col("x", "")], rs, nosort=True, search=True, limit=150)]


def _yillik(w: List[Tuple[int, float]], f: str) -> Optional[float]:
    d, v = [a for a, _ in w], [b for _, b in w]
    j = M.yil_once(d, len(d) - 1, series.PER_YEAR.get("I" if f == "G" else f, 250))
    return (v[-1] / v[j] - 1) * 100 if j is not None and v[j] > 0 and v[-1] > 0 else None


def _say(x: float) -> dict:
    return {"v": x, "f": "big" if abs(x) >= 1e6 else "n0" if abs(x) >= 1e4 else "n2"}


def _sirala(ss: List[dict], bul, kel: Sequence[str]) -> List[Tuple[dict, Optional[dict]]]:
    """Arama sonuçları veri grubuna göre toplanır: önce güncel olanlar, içinde adı sözcüğü en çok karşılayan seri olan grup üstte; grup içinde tablo sırası."""
    kok = [w[:max(4, len(w) - 2)] for w in kel]              # “kartı” → “kartları” da eşleşsin
    say = lambda t: sum(1 for w in kok if w in tr.fold(t))
    gr: Dict[str, list] = {}
    for s in ss:
        gr.setdefault(s["grup"], []).append(s)
    ad = {k: bul(k) for k in gr}
    sira = lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s["code"])]
    iyi = {k: (min(s["arsiv"] for s in x), -max(say(s["name"]) for s in x), -say((ad[k] or {}).get("name") or ""), k) for k, x in gr.items()}
    return [(s, ad[k]) for k in sorted(gr, key=iyi.get) for s in sorted(gr[k], key=lambda s: (-(say(s["name"]) == len(kok)), sira(s)))]


def _ara(c, v, by, kok, q: str) -> list:
    c.sub = f"“{q}”"
    kel = [x for x in tr.fold(q).split() if x]
    yerel = []
    for x in v:
        for g in x["groups"]:
            t = tr.fold(g["name"] + " " + x["name"])
            if all(w in t for w in kel):
                yerel.append((kok[x["id"]] == 0, {"ad": U.cell(_ad(g["name"]), cmd=f"EVDS {g['code']}"), "k": _cumle(by[kok[x["id"]]]["name"]) if kok[x["id"]] else "Arşiv", "f": M.DONEM.get(evds.freq_code(g["freq"]), tr.lower(g["freq"])), "_cmd": f"EVDS {g['code']}"}))
    yerel.sort(key=lambda z: z[0])
    ben = [s for s in series.CAT.values() if all(w in tr.fold(s["name"] + " " + s["id"]) for w in kel)]
    ss = []
    if len(tr.fold(q)) >= 3:
        try:
            r = c.cached("evds:ara:" + tr.fold(q), 86400, lambda: M.evds_ara(q), src="TCMB EVDS")
            ss = (r or {}).get("seriler") or []
        except FetchError as e:
            c.warn("EVDS araması yanıt vermedi: " + e.message())
    var = _var()
    out = []
    if ben:
        out.append(U.table("Kataloğundaki göstergeler", [U.col("ad", "Gösterge", w="wide"), U.col("kod", "Kod"), U.col("f", "Dönem")], [{"ad": U.cell(s["name"], cmd=f"MAC {s['id']}"), "kod": s["id"], "f": M.DONEM.get(s["freq"], ""), "_cmd": f"MAC {s['id']}"} for s in ben[:20]], nosort=True, search=False, csv=False))
    if yerel:
        out.append(U.table("Veri grupları", [U.col("ad", "Grup", w="wide"), U.col("k", "Konu"), U.col("f", "Dönem")], [r for _, r in yerel[:80]], nosort=True, search=False, limit=15, csv=False))
    if ss:
        rs = []
        for s, g in _sirala(ss, lambda k: _grup_bul(v, k)[1], kel)[:300]:
            rs.append({"ad": U.cell(_ad(s["name"]), cmd=f"SERI {s['code']}"), "g": (_ad(g["name"]) if g else s["grup"]) + (" · arşiv" if s["arsiv"] else ""), "f": M.DONEM.get(s["freq"], ""), "kod": s["code"], "x": "katalogda" if s["code"] in var else "arşiv" if s["arsiv"] else " ", "_cmd": f"SERI {s['code']}", **({"_s": "i1"} if s["arsiv"] else {}), **_ekle_dugmesi(s["code"], s["name"], s["freq"], var)})
        out.append(U.table(f"Seriler ({len(ss)})", [U.col("ad", "Seri", w="wide"), U.col("f", "Dönem"), U.col("kod", "Kod"), U.col("x", "")], rs, group="g", nosort=True, search=True, limit=60, csv=False, note="Adında aranan sözcük geçen seriler üstte, veri grubuna göre. Satıra tıklayınca seri çizilir." + (" İlk 300 sonuç gösterildi; aramayı daralt." if len(ss) > 300 else "")))
    if not out:
        raise NoData(f"“{q}” için sonuç yok", "Daha kısa ya da eş anlamlı bir sözcük dene: kredi, faiz, konut, ihracat.")
    return out

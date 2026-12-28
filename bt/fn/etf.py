"""Dünya borsa fonları: ETFS (ülke, sektör, tema, tahvil vadesi ve emtia bu dönem ne yaptı; liste; tek fon; Borsa İstanbul'daki fonlar)"""
from __future__ import annotations

import datetime as dt
import re
import zlib
from bisect import bisect_right
from typing import Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import health, kaynak, req, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..core.jobs import durgun
from ..model import bars, borsa, etf, fund, inst, quotes, yurtdisi
from . import _fonici, fn
from . import ui as U
from ._ortak import PERIODS, ago, live_closes, med, price_chart, rets

PER = (("d1", "Gün"), ("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"))
AD = {"d1": "son gün", "w1": "1 hafta", "m1": "1 ay", "m3": "3 ay", "ytd": "yılbaşından beri", "y1": "1 yıl"}
PARA = {"USD": "dolar", "TRY": "TL", "": "fonun kendi parası", "EUR": "avro", "GBP": "sterlin"}
SIRA = ("ulke", "sektor", "tema", "faktor", "tahvil", "emtia", "doviz", "kripto", "opsiyon", "karma")
PAZAR = {"US": "ABD'de işlem görenler", "EU": "Avrupa'dakiler (UCITS)"}
UCITS = "UCITS: Avrupa Birliği'nin fon kurallarına uyan fon. Avrupa borsalarında dolar, avro ya da sterlinle işlem görür."
CAPA = {"US": (("ABD hissesi", "US:SPY"), ("ABD dışı gelişmiş", "US:EFA"), ("Gelişen ülkeler", "US:EEM"), ("Türkiye", "US:TUR"), ("Uzun ABD tahvili", "US:TLT"), ("Yüksek getirili", "US:HYG"), ("Altın", "US:GLD"), ("Petrol", "US:USO"), ("Dolar endeksi", "US:UUP"), ("Bitcoin", "US:IBIT")),
        "EU": (("ABD hissesi", "INT:CSPX.L"), ("Avrupa hissesi", "INT:EUNK.DE"), ("Gelişen ülkeler", "INT:EIMI.L"), ("Türkiye", "INT:IDTK.L"), ("Uzun ABD tahvili", "INT:DTLA.L"), ("Yüksek getirili", "INT:IHYA.L"), ("Altın", "INT:IGLN.L"), ("Petrol", "INT:BRNT.L"), ("Bitcoin", "INT:IB1T.DE"))}
BENCH = {"US": ("US:SPY", "S&P 500"), "EU": ("INT:CSPX.L", "S&P 500")}
GETIRI = [("", "Temettü dahil"), ("fiyat", "Yalnız fiyat")]
EKSIK = "Dağıtım listesi daha inmedi; yalnız fiyat"
FIZIKI = ("Altın", "Gümüş", "Platin", "Paladyum", "Kıymetli metal sepeti")          # malın kendisini kasada tutan emtia fonları
TAHVIL = {"Devlet": "Devlet tahvili", "Şirket": "Şirket tahvili", "Belediye": "Belediye tahvili", "Gelişen ülke": "Gelişen ülke tahvili", "ABD dışı": "ABD dışı tahvil", "Yüksek getirili şirket": "Yüksek getirili tahvil",
          "Enflasyona endeksli": "Enflasyona endeksli tahvil", "Dönüştürülebilir": "Dönüştürülebilir tahvil"}         # karışık listede alt sınıf tek başına durur
ES = {"Devlet": "hazine", "Yarı iletken": "çip", "Gayrimenkul": "GYO emlak", "Kritik mineraller": "nadir toprak", "Batarya ve elektrikli araç": "lityum pil"}         # aramada tanınan öteki adlar
VADE = ("kısa", "kısa", "orta", "orta", "uzun", "uzun")   # etf.MAT dilimlerinin aramadaki adı
_yazi: tuple = (None, {})


@fn("ETFS", "Dünya borsa fonları", "Dünya", opt=("US", "INT", "ETF", "EQ"), alias=("ETF", "BYF", "UCITS"), topics=("quotes", "eod"), refresh=60, ex="ETFS p=ytd",
    desc="Borsada işlem gören fonlarla dünya: hangi ülke, sektör, tema, tahvil vadesi, emtia bu dönem ne yaptı; 6000 fonluk liste; tek fonun sayfası (SPY ETFS); Borsa İstanbul'daki fonlar")
def etfs(c):
    """Her kutu bir fondur ve izlediği piyasanın yerine geçer: TUR Türkiye'nin, TLT uzun vadeli ABD tahvilinin, GLD altının dönemde ne yaptığını gösterir. Rengin koyuluğu bütün sınıflarda aynı ölçektedir, bu yüzden tahviller soluk, kripto koyu görünür.
    Getiriler temettü dahildir: fon temettü ya da faiz dağıttığı gün fiyatı o kadar düşer, dağıtım o gün aynı fona yeniden yatırılmış sayılır. “Yalnız fiyat” bunu hesaba katmaz; tahvil fonlarında ve yılın dağıtımını aralıkta tek seferde yapan ülke fonlarında (Tayvan, Güney Kore, Türkiye) aradaki fark çok büyüktür. Fonun yıllık gideri fiyatının içindedir, ayrıca düşülmez.
    Petrol, gaz, tarım ve sanayi metali fonları malın kendisini değil vadeli sözleşmesini tutar; vade değiştirirken kazanıp kaybettikleri için getirileri malın fiyatından (EMT) çok ayrılabilir."""
    c.args = ["liste" if tr.fold(a) == "listesi" else a for a in c.args]
    if c.r and c.rest is not None and c.r["kind"] != "ETF" and not etf.is_fund(c.r):          # ETFS gold: GOLD kodlu hisse değil, aranan söz
        c.args.insert(0, c.code)
        c.r, c.sym, c.code = None, "", ""
    if c.r and c.r["kind"] != "ETF":
        if not etf.is_fund(c.r):                                    # AAPL ETFS: bu hisse hangi fonlarda
            return _fonici.tersi(c)
        c.title = "Borsa fonu"
        ile = _yanina(c)
        return _fonici.kiyas(c, [c.sym] + ile) if ile else fon(c)
    if c.args and _secenek(c.args):                                  # ETFS AVRUPA yılbaşı
        c.args = [_PAZ.get(tr.fold(a), a) for a in c.args]
        v0 = ""
    else:
        v0 = "tr" if c.r else "liste" if c.args else ""
    v = c.opt("g", "Görünüm", [("", "Genel bakış"), ("liste", "Liste"), ("tr", "Türkiye")], v0)
    return {"liste": _liste, "tr": _turkiye}.get(v, _genel)(c)


_PAZ = {"abd": "US", "amerika": "US", "avrupa": "EU", "ucits": "EU"}


def _yanina(c) -> List[str]:
    """ETFS VOO QQQ: fonun yanına yazılan öteki fonlar"""
    raw = c.text("ile", "Şununla karşılaştır", " ".join(c.args), "syms", w=130, hint="QQQ")
    out: List[str] = []
    for s in re.split(r"[,;\s]+", raw):
        r = (inst.get("US:" + tr.upper(s)) or inst.find(s)) if s else None
        if r and etf.is_fund(r):
            if r["sym"] != c.sym and r["sym"] not in out:
                out.append(r["sym"])
        elif s:
            c.warn(f"“{s}” kodlu bir borsa fonu yok; kıyaslamaya katılmadı.")
    return out[:7]


def _secenek(args: Sequence[str]) -> bool:
    """Komuttaki sözcükler genel bakışın seçenekleri mi (ETFS yılbaşı), yoksa aranan bir fon mu (ETFS yarı iletken)?"""
    t = {tr.fold(x) for k, l in PER for x in (k, l)} | {"dolar", "tl", "genel bakis", "liste", "turkiye", "us", "eu", *_PAZ}
    return tr.fold(" ".join(args)) in t or all(tr.fold(a) in t for a in args)


def _para(c, eu: bool, d: str = "USD") -> str:
    return c.opt("ccy", "Para", [("USD", "Dolar"), ("TRY", "TL")] + ([("yerel", "Kendi parası")] if eu else []), d).replace("yerel", "")


def _canli(m: str) -> None:
    """Seans sürerken açık ekranın fonlarını beş dakikada bir arkada tazeler; hiç fiyat yoksa ilk indirmeyi başlatır."""
    rs = [r for r in etf.members() if (r["kind"] == "US") == (m == "US")]
    if not rs:
        return
    tot, n, w = mdb.tuples("SELECT COUNT(*),COUNT(q.sym),COUNT(w.d) FROM wser w JOIN inst i ON i.id=w.inst LEFT JOIN quotes q ON q.sym=i.sym WHERE w.m=? AND i.active=1", etf.M)[0]
    if min(n, w) < 0.8 * tot:                                # ilk açılış, ya da ABD'nin sembol listesi yeni geldi
        req.run("etf:ilk", lambda: bool(etf.close()) | bool(etf.history()[0]), wait=0, again=900)
        return
    ac = [r for r in rs if borsa.state(borsa.of(r))[0] == borsa.ACIK]                                                                       # type: ignore[arg-type]
    if ac:
        at = mdb.val("SELECT fetched FROM quotes WHERE sym=?", ac[len(ac) // 2]["sym"], default=0)
        if dt.datetime.now().timestamp() - at > 300:
            req.run("etf:canli:" + m, lambda: etf.refresh(ac) > 0, wait=0, again=300)


def _v(x: dict, p: str, t: str) -> Tuple[Optional[float], bool]:
    """(dönem getirisi, temettü dahil istendi ama dağıtımı daha inmedi mi)"""
    if t:
        return x.get(p), False
    q = x.get("t")
    return (q.get(p), False) if q else (x.get(p), x.get(p) is not None)


def _g(x: dict, p: str, t: str = ""):
    """Tablo hücresi: dönem getirisi; temettüsü bilinmeyende soluk (anlamı tablonun altında yazar)."""
    v, eksik = _v(x, p, t)
    return U.cell(_r(v), "", "mute") if eksik else _r(v)


def _yon(x: Optional[float]) -> str:
    return "" if x is None else ("+" if x > 0 else "−" if x < 0 else "") + f"%{tr.fmt(abs(x), 1)}"


# --- genel bakış -------------------------------------------------------------------------------------------------------
def _genel(c) -> list:
    m = c.opt("m", "Pazar", list(PAZAR.items()), "US")
    p = c.opt("p", "Dönem", PER, "m1")
    t = c.opt("t", "Getiri", GETIRI, "")
    ccy = _para(c, m == "EU")
    _canli(m)
    last, X = etf.snap(ccy)
    xs = sorted((x for x in X.values() if (x["m"] == "US") == (m == "US") and x["s"] != "kaldirac"), key=lambda x: x["ord"])
    V = {x["sym"]: _v(x, p, t) for x in xs}
    val = lambda x: V[x["sym"]][0]
    on = [x for x in xs if x["short"]]
    c.src("CNBC, Yahoo", last or None, "", "")
    c.sub = f"{AD[p]}, {PARA[ccy]}, " + ("yalnız fiyat" if t else "temettü dahil")
    if not any(val(x) is not None for x in on):
        return [_bekle(), _aciklama()]
    out: List[Optional[dict]] = [U.tiles([(n, U.cell(val(X[s]), "~ dağıtım listesi daha inmedi, yalnız fiyat", yak=True) if V[s][1] and val(X[s]) is not None else val(X[s]), "pct", X[s]["code"], "str", f"{X[s]['name']}: {(etf.picks()[s].text)}", f"{s} ETFS") for n, s in CAPA[m] if s in X and s in V])]
    lim = _olcek([val(x) for x in on])
    G = []
    for s in SIRA:
        ys = [x for x in on if x["s"] == s]
        if ys:
            G.append({"id": s, "n": etf.CLASSES[s], "med": med(val(x) for x in ys), "x": [{"y": x["sym"], "c": x["code"], "l": x["short"], "v": _r(val(x)), "f": _r(x.get(p)), "t": _r((x.get("t") or {}).get(p)), "q": V[x["sym"]][1], "n": x["name"], "px": x["px"], "dc": x["dec"], "cc": x["ccy"], "d": x["pd"], "a": x.get("a") or ""} for x in ys]})
    eksik = sum(1 for x in on if V[x["sym"]][1])
    out.append(U.custom("etf", {"title": "Ne yükseldi, ne düştü", "sub": c.sub, "lim": lim, "p": AD[p], "last": last, "groups": G, "eksik": eksik,
                                "note": ("Dağıtılan temettü ve faiz içinde değildir; dağıtım günü fiyat o kadar düşer. " if t else f"~ işaretli {eksik} fonun dağıtım listesi daha inmedi, onlarda yalnız fiyat. " if eksik else "") + "Kutuya tıklayınca fonun sayfası açılır."}))
    by = lambda s: [x for x in on if x["s"] == s and val(x) is not None]
    tip = lambda xs: [[("Fon", x["code"]), ("Temettü dahil" if t else "Yalnız fiyat", _yon(((x.get("t") or {}) if t else x).get(p)) or "bilinmiyor")] for x in xs]
    bar = lambda ti, ys, note: U.bars(ti, [x["short"] for x in ys], [{"name": AD[p], "v": [_r(val(x)) for x in ys]}], f="pct", horiz=True, sign=True, cmds=[x["sym"] + " ETFS" for x in ys], tips=tip(ys), note=note) if len(ys) > 1 else None
    out.append(U.row(bar("Ülkeler: en iyi ve en kötü", *_uclar(by("ulke"), val)), bar("Temalar: en iyi ve en kötü", *_uclar(by("tema"), val))))
    out.append(U.row(_sektor(X, m, p, val), _vade(X, m, p, ccy)))
    out.append(_aciklama(UCITS if m == "EU" else ""))
    return out


def _bekle() -> dict:
    if health.closed("yahoo"):
        return U.note("Dönem getirileri Yahoo'dan inen bir yıllık kapanışlarla hesaplanır; bu sürümde o sitenin bağlantısı yok." if kaynak.yok("yahoo") else "Dönem getirileri Yahoo'dan inen bir yıllık kapanışlarla hesaplanır, o kaynak ayarlardan kapalı. Açılınca ekran kendiliğinden dolar.", "warn")
    return U.note(f"Fonların fiyatları ve bir yıllık geçmişi daha inmedi. {durgun()}" if durgun() else "Fonların fiyatları ve bir yıllık geçmişi ilk kez iniyor. Bir iki dakika sürer; gelince ekran kendiliğinden dolar.", "warn")


def _r(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 3)


def _olcek(vs: Sequence[Optional[float]]) -> float:
    """Rengin doyduğu değişim: kutuların onda dokuzu bunun altında kalır."""
    a = sorted(abs(v) for v in vs if v is not None)
    q = a[int(0.9 * (len(a) - 1))] if a else 1
    return next((s for s in (0.5, 1, 1.5, 2, 3, 4, 5, 8, 10, 15, 20, 25, 30, 40, 50, 75) if s >= q), 100)


def _uclar(xs: List[dict], val, n: int = 8) -> Tuple[List[dict], str]:
    ys = sorted(xs, key=lambda x: -val(x))
    return (ys[:n] + ys[-n:], f"{len(ys)} fondan en iyi {n} ve en kötü {n}.") if len(ys) > 2 * n + 4 else (ys, "")


def _sektor(X: Dict[str, dict], m: str, p: str, val) -> Optional[dict]:
    """S&P 500'ün sektör fonları, endeksin kendisine göre."""
    b = X.get(BENCH[m][0])
    P = etf.picks()
    xs = [x for x in X.values() if (x["m"] == "US") == (m == "US") and x["s"] == "sektor" and re.search(r"Select Sector$|^S&P 500 Capped", P[x["sym"]].index)]
    if not b or val(b) is None or len(xs) < 5:
        return None
    ys = sorted(((((1 + val(x) / 100) / (1 + val(b) / 100) - 1) * 100, x) for x in xs if val(x) is not None), key=lambda q: -q[0])
    return U.bars("Sektör dönüşü: S&P 500'e göre fark", [x["short"] for _, x in ys], [{"name": "S&P 500'e göre", "v": [_r(v) for v, _ in ys]}], f="pct", horiz=True, sign=True, cmds=[x["sym"] + " ETFS" for _, x in ys],
                  tips=[[("Fon", x["code"]), ("Kendi getirisi", _yon(val(x)))] for _, x in ys], note=f"S&P 500 {AD[p]}: {_yon(val(b))} ({b['code']}). Artı: sektör endeksten iyi. Para savunmacı sektörlere (temel tüketim, sağlık, kamu hizmetleri) kayıyorsa piyasa temkinlidir.")


def _vade(X: Dict[str, dict], m: str, p: str, ccy: str) -> Optional[dict]:
    """ABD hazine tahvilleri, kısa vadeden uzuna. Getiri seçeneğinden bağımsız: iki ölçü yan yana."""
    xs = sorted((x for x in X.values() if (x["m"] == "US") == (m == "US") and x["s"] == "tahvil" and x.get("a") == "Devlet" and re.match(r"\d", x["short"]) and x.get(p) is not None), key=lambda x: x["ord"])
    if len(xs) < 3:
        return None
    ss = [{"name": "Yalnız fiyat", "v": [_r(x[p]) for x in xs], "color": 1}]
    if any(x["dist"] == "D" for x in xs):
        ss.append({"name": "Faiz dahil", "v": [_r((x.get("t") or {}).get(p)) for x in xs], "color": 2})
    return U.bars("ABD hazine tahvilleri, vadeye göre", [x["short"].replace(", kuponsuz", "*") for x in xs], ss, f="pct", h=250, cmds=[x["sym"] + " ETFS" for x in xs], tips=[[("Fon", x["code"])] for x in xs],
                  note=("Bu fonlar faizi dağıtmaz, fonda biriktirir; fiyat getirisi toplam getiridir. " if len(ss) == 1 else "* kuponsuz tahvil, faize en duyarlı dilim. ") + "Faiz yükselince uzun vade kısadan çok düşer." + (" TL getirisine dolar kuru da girer." if ccy == "TRY" else ""))


def _aciklama(ek: str = "") -> dict:
    return U.note("\n".join(x for x in (U.doc(etfs), ek.strip(), "Seçilmiş fonların listesi config/etf.csv dosyasındadır; satır ekleyip çıkarabilirsin.") if x), title="Nasıl okunur?")


# --- liste -------------------------------------------------------------------------------------------------------------
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", tr.fold(s)).strip("-")


def _sozler(s: str) -> List[str]:
    return re.sub(r"[^a-z0-9&+.]+", " ", tr.fold(s)).split()


def _yazilar(pool: List[dict]) -> Dict[str, Tuple[str, str]]:
    """{sembol: (kodu, adı, sınıfı ve ihraççısı; bunlar ve listedeki açıklaması)}. Fonun metni, dizin değişmedikçe bir kez ve ilk arandığında hazırlanır: seçilmiş fonlarda arama bütün dizini beklemez."""
    global _yazi
    v = etf.surum()
    if _yazi[0] != v:
        _yazi = (v, {})
    T, P, new, ham = _yazi[1], etf.picks(), [], []                                                                                           # type: ignore[var-annotated]
    for x in pool:
        if x["sym"] not in T:
            k = P.get(x["sym"])
            s = (x["code"], x["name"], etf.CLASSES[x["s"]], _sinif(x), ES.get(x["a"]), x["i"], x["b"], f"{etf.MAT[x['v']]} {VADE[x['v']]} vadeli" if x["v"] is not None else "", k and k.short, k and k.index)
            new.append(x["sym"])
            ham += [" ".join(filter(None, s)).replace("|", " "), k.text.replace("|", " ") if k else ""]
    if new:                                                  # hepsi tek metin olarak sadeleşir: binlerce kısa metinde ayrı ayrı çağrı birkaç kat sürer
        q = [f" {s.strip()} " for s in re.sub(r"[^a-z0-9&+.|]+", " ", tr.fold("|".join(ham))).split("|")]
        T.update((sym, (a, a + b)) for sym, a, b in zip(new, q[::2], q[1::2]))
    return T


def _ara(pool: List[dict], word: str) -> List[dict]:
    """Aranan sözcüklerin her biri fonun kodunda, adında ya da sınıfında bir sözcüğün başı olmalı. Böyle fon yoksa “hisse, şirket” gibi dolgu sözcükler atılır, o da olmazsa listedeki açıklamaya bakılır.
    Çoğul ve iyelik eki atılarak da denenir: tahvilleri → tahvil."""
    ws = [w for w in _sozler(word) if w not in ("fon", "fonu", "fonlar", "fonlari", "etf", "etfler", "etfleri")] or _sozler(word)
    oz, T = [w for w in ws if w not in ("hisse", "hisseler", "hisseleri", "sirketler", "sirketleri")] or ws, _yazilar(pool)
    for xs, i in ((ws, 0), (oz, 0), (oz, 1)):
        need = [(f" {w} ",) if len(w) < 3 else (f" {w}", f" {k}" if len(k) > 3 else f" {w}") for w in xs for k in [re.sub(r"(?:l[ae]r)?(?:s?[iu])?$", "", w)]]
        out = [x for x in pool if all(any(w in T[x["sym"]][i] for w in ks) for ks in need)]
        if out:
            return out
    return []


def _sinif(x: dict) -> str:
    return (TAHVIL.get(x["a"], x["a"]) if x["s"] == "tahvil" else x["a"]) or etf.CLASSES[x["s"]]


def _liste(c) -> list:
    kap = c.opt("kap", "Kapsam", [("", "Seçilmiş fonlar"), ("hepsi", "Bütün dizin")], "")
    m = c.opt("m", "Pazar", [("", "Hepsi")] + list(PAZAR.items()), "")
    sn = c.opt("snf", "Sınıf", [("", "hepsi")] + list(etf.CLASSES.items()), "", kind="select")
    pool = [x for x in etf.everything(not kap) if (not m or (x["m"] == "US") == (m == "US")) and (not sn or x["s"] == sn)]
    say: Dict[str, int] = {}
    for x in pool:
        say[x["a"] or ""] = say.get(x["a"] or "", 0) + 1
    alt = c.opt("alt", "Alt sınıf", [("", "hepsi")] + [(_slug(a), a) for a in sorted(say, key=tr.fold) if a], "", kind="select") if sn else ""
    if alt:
        pool = [x for x in pool if _slug(x["a"] or "") == alt]
    ih: Dict[str, int] = {}
    for x in pool:
        ih[x["i"] or ""] = ih.get(x["i"] or "", 0) + 1
    kim = c.opt("ih", "İhraççı", [("", "hepsi")] + [(_slug(i), f"{i} ({n})") for i, n in sorted(ih.items(), key=lambda q: -q[1])[:60] if i], "", kind="select")
    lev = c.flag("kal", "Kaldıraçlı ve ters olanlar da")
    t = c.opt("t", "Getiri", GETIRI, "")
    ccy = _para(c, m != "US")
    word = " ".join(c.args).strip()
    pool = [x for x in pool if (lev or sn == "kaldirac" or not x["k"]) and (not kim or _slug(x["i"] or "") == kim)]
    if word:
        pool = _ara(pool, word)
    c.sub = ", ".join(filter(None, (f"“{word}”" if word else "", etf.CLASSES.get(sn, ""), PARA[ccy], "yalnız fiyat" if t else "temettü dahil")))
    _canli("US" if m != "EU" else "EU")
    last, X = etf.snap(ccy)
    c.src("CNBC, Yahoo", last or None, "", "")
    if not pool:
        return [U.note("Bu süzgeçlere uyan fon yok." + (" “Bütün dizin” ile daha geniş ara." if not kap else " Aranan sözcüğü kısalt ya da süzgeçlerden birini kaldır."), "warn")]
    pool.sort(key=lambda x: (not x["pick"], -((X.get(x["sym"]) or {}).get("val") or 0), x["code"]))
    n, pool = len(pool), pool[:400]
    rest = [x["sym"] for x in pool if not x["pick"]]
    Q = _sor(rest)
    rows = [_satir(x, X.get(x["sym"]), Q.get(x["sym"]), t) for x in pool]
    kat = any(x["k"] for x in pool)
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("sinif", "Sınıf"), U.col("k", "Kat", "str", tip="Günlük getirinin hedeflenen katı. Ters fon eksi katla gösterilir; uzun sürede sonuç kata eşit olmaz") if kat else None, U.col("i", "İhraççı", nm=True), U.col("px", "Fiyat", "px", tip="Fonun kendi parasıyla", nm=True), U.col("cc", "Para", nm=True) if any(x["ccy"] != "USD" for x in pool) else None] + [
        U.col(k, l, "pct", nm=k in ("w1", "m3")) for k, l in PER] + [U.col("dy", "Verim", "pc", tip="Dağıtım verimi: son 12 ayda dağıtılan temettü ya da faiz ÷ fiyat", nm=True) if not kap else None,
        U.col("vol", "Oynaklık", "pc", tip="Son 60 günün günlük getirilerinden, yıllık; fonun kendi parasıyla", dec=0), U.col("val", "İşlem, $", "big", tip="Son seansta el değiştiren tutar, dolar"), U.col("pos", "52 hafta", "bar", tip="Son fiyatın 52 haftalık aralıktaki yeri: 0 dip, 100 zirve", dec=0)]
    note = (f"{n} fondan ilk {len(pool)} tanesi; aramayı daraltınca kalanlar da görünür. " if n > len(pool) else "") + f"Getiriler {PARA[ccy]} ile, {'yalnız fiyat' if t else 'temettü dahil'}." + ("" if t or not any(isinstance(r.get("y1"), dict) for r in rows) else " Soluk yazılanlarda dağıtım listesi daha inmedi, yalnız fiyattır.") + (" Seçilmiş olmayan fonun getirileri burada boş kalır, kendi sayfasında (kodu ETFS) hesaplanır." if kap else "") + (" Kaldıraçlı fon günlük getirinin katını hedefler; dalgalı piyasada uzun sürede katından geri kalır." if kat else "")
    return [U.table("Fonlar", cols, rows, sort=None if kap else ["val", -1], limit=60, search=True, cmd="{sym} ETFS", note=note), _aciklama(UCITS if m == "EU" else "")]


def _sor(syms: List[str]) -> Dict[str, dict]:
    """Seçilmemiş fonların son kotasyonları. Dar listede olmayanlar arkada sorulur; 6000 fonun hepsi sorulmaz."""
    Q = {q["sym"]: q for q in quotes.many(syms)} if syms else {}
    miss = [s for s in syms if not (Q.get(s) or {}).get("px")]
    if miss and len(syms) <= 50:
        req.run(f"etf:liste:{zlib.crc32(' '.join(miss).encode()):x}", lambda: etf.refresh([r for r in map(inst.get, miss) if r]) > 0, wait=0, again=900)
    return Q


def _oteki(t: str) -> dict:
    """Seçilmeyen ölçünün bir yıllığı; ikisi yan yana dursun."""
    return U.col("o1", "1 yıl tam" if t else "1 yıl fiyat", "pct", tip=("Temettü dahil bir yıllık getiri. " if t else "Bir yıllık getiri, yalnız fiyat. ") + "Dağıtımlar hak düşüm gününde aynı fona yeniden yatırılmış sayılır. Temettüyü biriktiren fonda ikisi aynıdır")


def _satir(x: dict, s: Optional[dict], q: Optional[dict], t: str = "") -> dict:
    ks = etf.CLASSES[x["s"]].split(" ")[0]
    out = {"sym": x["sym"], "code": U.link(x["code"], x["sym"]), "name": U.cell(x["name"], "", "warn") if x["k"] else x["name"], "sinif": U.cell(_sinif(x), etf.CLASSES[x["s"]] + (f", {etf.MAT[x['v']]}" if x["v"] is not None else "") + (f", {x['b']}" if x["b"] else "")) if x["s"] != "kaldirac" else U.cell(f"{ks}: {x['a']}", etf.CLASSES["kaldirac"], "warn"),
           "k": _kat(x["k"]), "i": (x["i"] or "").split(" (")[0] or None, "cc": x["ccy"]}
    if s:
        out.update({k: _g(s, k, t) for k, _ in PER}, **{k: _r(s.get(k)) for k in ("dy", "vol", "pos")}, px=s["px"], val=s.get("val") and round(s["val"]), o1=_r((s.get("t") or {}).get("y1") if t else s.get("y1")), _d=s["dec"])
        if s["st"] == "stale" and s["px"] is not None:
            out["px"] = U.cell(s["px"], s["note"] or "Eski fiyat", "warn")
        if t and s.get("t") is None and s.get("y1") is not None:
            out["o1"] = U.cell(None, "Dağıtım listesi daha inmedi")
    elif q and q["px"]:
        e = q["extra"]
        hi, lo = e.get("y_high"), e.get("y_low")
        out.update(px=q["px"], d1=q["pct"], dy=e.get("dy"), val=q["val"] or (q["vol"] * q["px"] if q["vol"] and x["ccy"] == "USD" else None), pos=(q["px"] - lo) / (hi - lo) * 100 if hi and lo and hi > lo else None, _d=q["dec"])
    return out


def _kat(k: Optional[float]) -> Optional[dict]:
    return None if not k else U.cell(("−" if k < 0 else "") + tr.fmt(abs(k), 0 if abs(k) == int(abs(k)) else 1) + "×", "Ters: endeks düşünce kazanmayı hedefler" if k < 0 else "Kaldıraçlı", "warn")


# --- Türkiye -----------------------------------------------------------------------------------------------------------
DISARIDA = {"hisse": ("US:TUR", "INT:IDTK.L", "INT:TUR.PA"), "Altın": ("US:GLD", "INT:IGLN.L"), "Gümüş": ("US:SLV", "INT:ISLN.L")}


def _turkiye(c) -> list:
    """Borsa İstanbul'daki fonlar ve Türkiye'yi dışarıdan izleyenler, aynı parayla."""
    p = c.opt("p", "Dönem", PER, "m1")
    ccy = _para(c, False, "TRY")
    last, xs = etf.yerli(ccy)
    byf, oteki = [x for x in xs if x["grp"] in etf.BYF], [x for x in xs if x["grp"] not in etf.BYF and not str(x["grp"]).startswith("Sertifika")]
    var = [k for k in etf.KUME + ("Öteki",) if any(x["kume"] == k for x in byf)]
    kume = c.opt("kume", "Ne izler", [("", "hepsi")] + [(_slug(k), k) for k in var], next((_slug(x["kume"]) for x in byf if c.r and x["sym"] == c.sym), ""), kind="select")
    word = "" if _secenek(c.args) else tr.fold(" ".join(c.args))
    byf = [x for x in byf if (not kume or _slug(x["kume"]) == kume) and all(w in tr.fold(f"{x['code']} {x['name']} {x['kume']}") for w in word.split())]
    c.src("Borsa İstanbul", last or None, "eod")
    if any(x["prem"] is not None for x in byf):
        c.src("TEFAS", (fund.board() or {}).get("d"), "eod")
    c.sub = f"Borsa İstanbul, {AD[p]}, {PARA[ccy]}"
    if not byf:
        return [U.note("Bu süzgece uyan Borsa İstanbul fonu yok.", "warn")]
    out: List[Optional[dict]] = []
    if not kume and not word:
        G = [{"id": _slug(k), "n": k, "med": med(x.get(p) for x in byf if x["kume"] == k), "x": [{"y": x["sym"], "c": x["code"], "l": x["code"], "v": _r(x.get(p)), "f": _r(x.get(p)), "t": None, "q": False, "n": x["name"], "px": x["px"], "dc": x["dec"], "cc": "TRY", "d": x["pd"], "a": k} for x in sorted(byf, key=lambda x: -(x.get(p) if x.get(p) is not None else -1e9)) if x["kume"] == k]} for k in var]
        out.append(U.custom("etf", {"title": "Borsa İstanbul'daki fonlar", "sub": f"{AD[p]}, {PARA[ccy]}", "lim": _olcek([x.get(p) for x in byf]), "p": AD[p], "last": last, "groups": G, "cmd": "DES", "note": "Aynı şeyi izleyen fonlar arasındaki fark çoğunlukla fiyatın net değerden sapmasıdır (aşağıdaki Fark sütunu)."}))
    if not kume:
        out.append(_disarida(ccy))
    byf.sort(key=lambda x: -(x["val"] or 0))
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("kume", "Ne izler") if not kume else None, U.col("px", "Fiyat, TL", "px", nm=True)] + [U.col(k, l, "pct", nm=k in ("w1", "m3")) for k, l in PER] + [
        U.col("vol", "Oynaklık", "pc", tip="Son 60 günün günlük getirilerinden, yıllık", dec=0), U.col("val", "İşlem, TL", "big"), U.col("prem", "Fark", "pct", tip="Borsa kapanışının, pay başına net varlık değerinden farkı. Artı: borsada değerinden pahalı"), U.col("size", "Büyüklük, TL", "big"), U.col("pos", "52 hafta", "bar", tip="Son fiyatın 52 haftalık aralıktaki yeri: 0 dip, 100 zirve", dec=0), U.col("sp", "40 gün", "spark")]
    out.append(U.table("Borsa yatırım fonları" + (f": {next(k for k in var if _slug(k) == kume)}" if kume else ""), cols, [_yerli(x) for x in byf], sort=["val", -1], limit=60, search=True, cmd="{sym} DES", note=f"Getiriler {PARA[ccy]} ile fiyat getirisidir. Ücret, para girişi ve fonun içindekiler için kodun yanına FON yaz: `GLDTR FON`. Bütün liste `FON` ekranının Borsa yatırım bölümündedir."))
    if kume:
        out.append(_disarida(ccy, byf[0]["kume"]))
    if oteki and not kume and not word:
        oteki.sort(key=lambda x: -(x["pd"] or 0) * 1e15 - (x["val"] or 0))
        out.append(U.table("Gayrimenkul ve girişim sermayesi fonları", [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("grp", "Tür"), U.col("px", "Fiyat, TL", "px"), U.col("pd", "Son işlem", "date")] + [U.col(k, l, "pct") for k, l in PER[2:]] + [U.col("val", "İşlem, TL", "big")], [_yerli(x) for x in oteki], nosort=False, limit=10, search=True, cmd="{sym} DES",
                           note="Nitelikli yatırımcı fonları. Çoğu günlerce işlem görmez, tek bir işlem fiyatı çok oynatabilir; son işlem gününe bak."))
    return out


def _yerli(x: dict) -> dict:
    return {"sym": x["sym"], "code": U.link(x["code"], x["sym"]), "name": x["name"], "kume": x["kume"], "grp": x["grp"], "px": x["px"], "_d": x["dec"], "pd": x["pd"], "val": x["val"], "prem": x["prem"], "size": x["size"], "sp": _spark(x.get("sp")), **{k: _r(x.get(k)) for k in ("d1", "w1", "m1", "m3", "ytd", "y1", "vol", "pos")}}


def _spark(v: Optional[Sequence[float]]) -> Optional[List[float]]:
    return [float(f"{x:.5g}") for x in v] if v else None


def _disarida(ccy: str, kume: str = "Endeks hissesi") -> Optional[dict]:
    """Aynı şeyi yurt dışında izleyen fonlar: hissede BIST 100 ile Türkiye fonları, altın ve gümüşte büyük fonlar."""
    k = "hisse" if "hisse" in kume else kume
    if k not in DISARIDA:
        return None
    _, X = etf.snap(ccy)
    rows: List[dict] = []
    r = inst.get("IDX:XU100")
    if r and k == "hisse":
        h = bars.hist(r["sym"], ago(days=400), adj="none", fresh=False)
        q = quotes.get(r["sym"])
        x = etf.measure(dict(r, ccy="TRY"), q, list(h["d"]), list(h["c"]), ccy) if len(h["d"]) > 2 else {}
        rows.append({"sym": r["sym"], "n": U.cell("BIST 100 endeksi", sym=r["sym"], cmd="XU100 DES"), "yer": "İstanbul", "px": q["px"], "cc": "TRY", "pd": q["d"], "_d": q["dec"], **{k: _r(x.get(k)) for k, _ in PER}, "o1": _r(x.get("y1"))})
    for s in DISARIDA[k]:
        x = X.get(s)
        if x and x["px"]:
            rows.append({"sym": s, "n": U.cell(x["name"], sym=s, cmd=f"{s} ETFS"), "yer": {"US": "New York", "GB": "Londra", "FR": "Paris"}.get(x["m"], x["m"]), "px": x["px"], "cc": x["ccy"], "pd": x["pd"], "_d": x["dec"], **{k: _g(x, k) for k, _ in PER}, "o1": _r(x.get("y1")), "dy": _r(x.get("dy")), "val": x.get("val")})
    if len(rows) < (2 if k == "hisse" else 1):
        return None
    return U.table("Türkiye hissesi: içeriden ve dışarıdan" if k == "hisse" else f"{k}: yurt dışındaki büyük fonlar", [U.col("n", "Ne", w="wide"), U.col("yer", "Nerede", nm=True), U.col("px", "Fiyat", "px", nm=True), U.col("cc", "Para", nm=True), U.col("pd", "Tarih", "date", nm=True)] + [U.col(k, l, "pct") for k, l in PER] + [_oteki(""), U.col("dy", "Verim", "pc", tip="Dağıtım verimi: son 12 ayda dağıtılan ÷ fiyat"), U.col("val", "İşlem, $", "big", tip="Son seansta el değiştiren tutar, dolar")], rows, nosort=True, search=False, cmd="{sym} DES",
                   note=f"Hepsi {PARA[ccy]} ile. İçerideki fonlarla aradaki fark, Borsa İstanbul'daki fiyatın dünya fiyatından sapmasından ve kapanış saatlerinden gelir." if k != "hisse" else f"Hepsi {PARA[ccy]} ile. Yabancı fonlarda temettü dahil; BIST 100 fiyat endeksidir, temettü içinde değildir. Birebir aynı olmaları beklenmez: BIST 100 yüz hissedir, MSCI Turkey daha az ve büyük şirkettir, New York'taki TUR küçükleri de tutar; New York, İstanbul kapandıktan sonra da işlem görür.")


# --- tek fon -----------------------------------------------------------------------------------------------------------
def fon(c) -> list:
    """Fonun sayfası; SPY ETFS ve SPY DES aynı ekranı açar."""
    r = c.r
    f, k = etf.info(r), etf.picks().get(r["sym"])
    ad = k.name if k else f.get("n") or ""
    c.sub = ad if ad != r["name"] else ""                    # depodaki ad başlıkta zaten yazar; kesikse (Global X) uzunu
    q = c.quote()
    ccy = _para(c, r["kind"] == "INT", "USD" if r["ccy"] == "USD" else "yerel" if r["kind"] == "INT" else "USD")
    b = borsa.of(r)
    d, v, err = _kapanis(c)
    paid = bool(yurtdisi.dividends(r["id"]))
    known = True if paid else False if k and k.dist != "D" else None
    x = etf.measure(r, q, d, v, ccy, known) if len(d) > 1 else {}
    T = x.get("t") or {}
    e = q["extra"]
    dy = x.get("dy") if x.get("dy") is not None else e.get("dy")
    ana = lambda p, n: (n, T.get(p) if paid else x.get(p), "pct", f"yalnız fiyat {_yon(x[p])}" if paid and x.get(p) is not None else "yalnız fiyat" if known is None and x.get(p) is not None else None, "str", "Dağıtımlar hak düşüm gününde aynı fona yeniden yatırılmış sayılır" if paid else EKSIK if known is None else "Fon dağıtım yapmaz; fiyat getirisi toplam getiridir")
    val = q["val"] or (q["vol"] * q["px"] if q["vol"] and q["px"] else None)
    out: List[Optional[dict]] = [U.tiles([ana("m1", "1 ay"), ana("ytd", "Yılbaşından beri"), ana("y1", "1 yıl"), ("Dağıtım verimi", dy, "pc", "son 12 ay", "str", "Son 12 ayda dağıtılan temettü ya da faiz ÷ fiyat") if dy else None,
                                          ("Oynaklık, 60 gün", x.get("vol"), "pc", "yıllık", "str", "Günlük getirilerin yıllık standart sapması; fonun kendi parasıyla"), ("52 hafta zirvesine göre", x.get("dd"), "pct", None, None, "Son fiyatın, 52 haftanın en yükseğine uzaklığı"), ("Son seans işlem", val, "big", r["ccy"], "str", "İşlem gören pay × son fiyat")])]
    soz, ici = _fonici.bolum(c, f)
    if soz:
        out.insert(0, soz)
    if f.get("k"):
        n = f["k"]
        out.append(U.note(f"Bu fon izlediği varlığın {'ters yönde ' if n < 0 else ''}günlük getirisinin {tr.fmt(abs(n), 0 if abs(n) == int(abs(n)) else 1)} katını hedefler. Hedef yalnız bir gün içindir: dalgalı piyasada haftalar ve aylar sonraki sonuç, varlığın getirisinin katı olmaz, çoğu zaman ondan kötüdür.", "warn", "Kaldıraçlı fon." if n > 0 else "Ters fon."))
    if f["s"] == "emtia" and f.get("a") not in FIZIKI:
        out.append(U.note("Bu tür fonlar malın kendisini değil vadeli sözleşmesini tutar, vade doldukça bir sonrakine geçer. Uzak vade yakından ucuzsa her geçişte kazanır, pahalıysa kaybeder; getirisi malın kendi fiyatından (`EMT` ekranı) bu yüzden çok ayrılabilir.", title="Vadeli sözleşme."))
    g = None
    if not err:
        try:
            g = price_chart(c.sym, "Fiyat", years=10)
        except FetchError as z:
            err = z.message()
    if not g or not g["series"] or len(g["series"][0]["d"]) < len(d) - 5:
        g = U.line("Fiyat, son bir yıl", [U.series(r["code"], d, v, kind="area", color=1)], f="px", h=230, dec=inst.decimals(r)) if d else U.note("Fiyat geçmişi daha inmedi; kaynaktan gelince grafik dolar.")
    if err:
        c.warn(f"Uzun fiyat geçmişi şu an alınamadı: {err}")
    out.append(U.row(g, _kunye(r, f, k, b, q), w=(3, 2)))
    out += ici
    out.append(_getiri(c, known, d, v))
    ps, say = etf.peers(r)
    out.append(_kiyas(r, d, v, ps, ccy, known))
    out.append(_benzer(r, f, ps, say, ccy))
    out.append(_tanitim(r))
    return out


def _kapanis(c) -> Tuple[List[int], List[float], str]:
    """Son bir yılın kapanışları: fonun kendi geçmişi; kısa kalır ya da alınamazsa saklanan kapanışlar."""
    err, d, v = "", [], []                                   # type: Tuple[str, List[int], List[float]]
    try:
        h = bars.hist(c.sym, ago(days=400))
        d, v = [a for a, z in zip(h["d"], h["c"]) if z is not None], [z for z in h["c"] if z is not None]
    except (FetchError, UserError) as e:
        err = e.message() if isinstance(e, FetchError) else str(e)
    D, C = yurtdisi.closes(c.sym)
    return (D, C, err) if len(D) > len(d) + 5 else (d, v, err)


def _kunye(r: dict, f: dict, k: Optional[etf.Kart], b: Optional[borsa.Borsa], q: dict) -> dict:
    dag = {"D": "temettüyü ya da faizi dağıtır", "B": "dağıtmaz, fonda biriktirir", "": "dağıtım yok"}[k.dist] if k else None
    it: List[Optional[tuple]] = [("Ne izler", k.text, "str") if k else None, ("Endeks", k.index or "endeks izlemez ya da doğrulanamadı", "str") if k else None,
                                 ("Sınıf", U.cell(etf.CLASSES[f["s"]] + (f": {f['a']}" if f.get("a") else ""), cmd=f"ETFS g=liste kap=hepsi snf={f['s']} alt={_slug(f.get('a') or '')}"), "str"), ("Vade dilimi", etf.MAT[f["v"]], "str") if f.get("v") is not None else None, ("Bölge", f["b"], "str") if f.get("b") and f["s"] != "ulke" else None,
                                 ("Kat", _kat(f.get("k")), "str") if f.get("k") else None, ("İhraççı", U.cell(f["i"], cmd=f"ETFS g=liste kap=hepsi ih={_slug(f['i'])}"), "str") if f.get("i") else ("İhraççı", U.cell("bilinmiyor", "Dizinde yazılmamış", "mute"), "str"), ("Dağıtım", dag, "str") if dag else None,
                                 ("Borsa", f"{b.name}, {b.country}" if b else None, "str"), ("Para", r["ccy"], "str"), ("ISIN", r["isin"], "str") if r["isin"] else None, ("Öteki kotaları", " ".join(f["o"]), "str", "Aynı fonun başka borsa ya da paradaki kodları (isin aynı)") if f.get("o") else None]
    day = [("Önceki kapanış", q["prev"], "px"), ("En yüksek", q["h"], "px"), ("En düşük", q["l"], "px"), ("Pay adedi", q["vol"], "big")]
    return {"t": "stack", "blocks": [U.kv("Künye", it, cols=1), U.kv("Son seans", [t for t in day if t[1] is not None], cols=2)]}


def _getiri(c, known: Optional[bool], d: List[int], v: List[float]) -> dict:
    """Kendi parası (yalnız fiyat ve temettü dahil), dolar ve TL karşılığı. Uzun geçmiş alınamazsa saklanan bir yıldan."""
    own, start, rows = c.r["ccy"], ago(years=5) - 200, []
    son = max(d[-1] if d else 0, c.quote()["d"] or 0)

    def satir(n, sym: str, adj: str, ccy: str = "") -> None:
        x = {}
        try:
            a, z = live_closes(sym, start, adj, ccy)
            end = son if sym != c.sym else 0                 # S&P 500, fonun son gününe kadar ve o günden geriye
            i = bisect_right(a, end) if end else len(a)
            x = rets(a[:i], z[:i], end=end)
        except (UserError, FetchError):
            pass
        if sym == c.sym:                                     # bir yıla kadar üstteki kutularla ve listeyle aynı hesap; uzun geçmişin son fiyatı kotasyondan bir basamak ayrılabiliyor
            x = dict(x, **{k: w for k, w in _elden(c, d, v, adj, ccy).items() if w is not None and k in dict(PERIODS)})
        if x:
            rows.append(dict({"n": n}, **x))
    ad = PARA.get(own, own).capitalize() if own != "TRY" else "TL"
    satir(U.cell(f"{ad}, yalnız fiyat", "Fon listesindeki ve ısı haritasındaki getirilerle aynı"), c.sym, "split")
    if known:
        satir(U.cell(f"{ad}, temettü dahil", "Dağıtımlar hak düşüm gününde aynı fona yeniden yatırılmış sayılır"), c.sym, "all")
    for x, n in (("USD", "Dolar karşılığı"), ("TRY", "TL karşılığı")):
        if x != own:
            satir(n + (", temettü dahil" if known else ", yalnız fiyat"), c.sym, "all" if known else "split", x)
    s = "US:SPY"
    if c.sym != s:
        tam = known is not None and bool(yurtdisi.dividends(inst.iid(s) or 0))                     # temettüyü biriktiren fonun fiyatı toplam getiridir, karşısına da toplam getiri konur
        satir(U.cell("S&P 500 (SPY)" + (f", {PARA.get(own, own)} ile" if own != "USD" else ""), "Temettü dahil" if tam else "Yalnız fiyat", cmd=s + " ETFS"), s, "all" if tam else "split", own if own != "USD" else "")
    return U.table("Getiri", [U.col("n", "Birim", w="wide")] + [U.col(k, l, "pct") for k, l in PERIODS], rows, nosort=True, search=False, empty="Fiyat geçmişi daha inmedi",
                   note="Bu fonun dağıtım listesi daha inmedi; getiriler yalnız fiyattır." if known is None else "Fon dağıtım yapmaz; fiyat getirisi toplam getiridir." if known is False else None)


def _elden(c, d: List[int], v: List[float], adj: str, ccy: str) -> dict:
    if len(d) < 2:
        return {}
    x = etf.measure(c.r, c.quote(), d, v, ccy, adj == "all")
    return x.get("t", x) if adj == "all" else x


def _kiyas(r: dict, d: List[int], v: List[float], ps: List[dict], ccy: str, known: Optional[bool]) -> Optional[dict]:
    """Fon ile aynı sınıftaki en çok işlem görenler, son bir yıl. Hepsinin dağıtımı biliniyorsa temettü dahil: biriktiren ile dağıtan ancak öyle kıyaslanır."""
    if len(d) < 20:
        return None
    _, X = etf.snap("USD")
    eu = r["kind"] == "INT"
    sec = sorted((p for p in ps if p["pick"] and (X.get(p["sym"]) or {}).get("y1") is not None), key=lambda p: ((p["m"] != "US") != eu, -(X[p["sym"]].get("val") or 0)))[:4]
    ss, by = [], {r["sym"]: (d, v, r["ccy"])}                                                                                                # type: ignore[var-annotated]
    for p in sec:
        a, z = yurtdisi.closes(p["sym"])
        by[p["sym"]] = (a, z, p["ccy"])
    if len(by) < 2:
        s = "US:SPY"
        if s == r["sym"] or not X.get(s):
            return None
        a, z = yurtdisi.closes(s)
        by[s] = (a, z, "USD")
    tam = known is not None and all((X.get(s) or {}).get("t") for s in by if s != r["sym"])
    t0 = max([a[0] for a, _, _ in by.values() if a] + [ago(days=366)])
    for i, (s, (a, z, own)) in enumerate(by.items()):
        try:
            fx = etf.to(own, ccy or r["ccy"], t0)
        except KeyError:
            continue
        k = yurtdisi.factors((inst.get(s) or {}).get("id") or 0, a, z, "all") if tam else None
        w = [(p, y * (fx(p) if fx else 1)) for p, y in zip(a, [q * j for q, j in zip(z, k)] if k else z) if p >= t0 and (not fx or fx(p))]
        if len(w) > 5:
            ss.append(U.series((inst.get(s) or {}).get("code") or s, [p for p, _ in w], [y / w[0][1] * 100 for _, y in w], color=i + 1, f="n1"))
    return U.line("Aynı sınıftakilerle kıyas, başlangıç 100", ss, f="n1", h=230, base=True, note=f"Son bir yıl, {PARA.get(ccy or r['ccy'], ccy or r['ccy'])} ile, " + ("temettü dahil." if tam else "yalnız fiyat. Biriktiren fon dağıtanın önünde görünebilir: temettü birinde fiyatın içindedir, ötekinde ödenmiştir.")) if len(ss) > 1 else None


def _benzer(r: dict, f: dict, ps: List[dict], say: int, ccy: str) -> Optional[dict]:
    if not ps:
        return U.note(f"“{f.get('a') or etf.CLASSES[f['s']]}” sınıfında başka fon yok.")
    _, X = etf.snap(ccy)
    Q = _sor([p["sym"] for p in ps if not p["pick"]])
    me = next((x for x in etf.everything() if x["sym"] == r["sym"]), None)
    rows = [_satir(p, X.get(p["sym"]), Q.get(p["sym"])) for p in ([me] if me and me["pick"] else []) + ps]
    P = etf.picks()
    for x in rows:
        k = P.get(x["sym"])
        x["e"], x["dg"] = k.index if k else None, {"D": "dağıtır", "B": "biriktirir", "": "yok"}[k.dist] if k else None
    var = [x for x in rows if x["sym"] == r["sym"] or any(x.get(k) is not None for k in ("px", "m1", "ytd", "y1", "o1", "vol", "val"))]
    gelen, eksik = any(x["sym"] != r["sym"] for x in var), len(rows) - len(var)            # hiçbirinin sayısı inmemişse sayı sütunları, birkaçınınki inmemişse o satırlar yazılmaz
    para = U.col("cc", "Para", nm=True)
    return U.table("Aynı sınıftaki fonlar", [U.col("code", "Kod", "sym"), U.col("name", "Ad", w="wide"), U.col("i", "İhraççı", nm=True), U.col("e", "Endeks", nm=True), U.col("dg", "Dağıtım", tip="Temettüyü ya da faizi öder mi, fonda mı biriktirir", nm=True)] + ([U.col("px", "Fiyat", "px"), para] + [U.col(k, l, "pct") for k, l in (("m1", "1 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"))] + [
        _oteki(""), U.col("vol", "Oynaklık", "pc", dec=0), U.col("val", "İşlem, $", "big")] if gelen else [para]), var if gelen else rows, limit=14, search=False, nosort=True, cmd="{sym} ETFS",
        note=f"{etf.CLASSES[f['s']]}{': ' + f['a'] if f.get('a') else ''}. " + (f"Getiriler {PARA[ccy]} ile, temettü dahil. " if gelen else "Fiyat ve getirileri daha inmedi. ") + (f"Fiyatı daha inmemiş {eksik} fon yazılmadı. " if gelen and eksik else "") + (f"Dizinde bu sınıftan {say} fon daha var; hepsi için künyedeki Sınıf bağlantısına tıkla. " if say > len(ps) else "") + "Yıllık ücret kaynaklarda bulunmadığı için yazılmaz, ihraççının sayfasından bak.")


def _tanitim(r: dict) -> Optional[dict]:
    p = yurtdisi.profile(r)
    return U.text("Fon hakkında", dil.Ham(p["s"]), note="Kaynağın İngilizce tanıtımı (FinanceDatabase).", lang="en") if p.get("s") else None

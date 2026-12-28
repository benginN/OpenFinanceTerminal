"""Yabancı hissenin şirket ekranları. DES, FA, RV, DVD, ERN, SKOR ve DCF aynı komutla buraya gelir; Borsa İstanbul'unkiler kendi dosyalarındadır.

Kotasyon ve oranlar CNBC'den, mali tablo ve temettü Yahoo'dan. Büyümeler nominaldir; dönem getirileri, aksi yazmadıkça temettüsüz fiyat getirisidir.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from bisect import bisect_right
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, req, saat as S, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData, Slow, UserError
from ..model import bars, borsa, deger, emsal, etf, ev as evim, hukum, inst, market, metrics, quotes, sirket as K, stats, temettu, wfin, yurtdisi
from ..model.borsa import Borsa
from ..sources import cnbc
from . import _hukum, _olaydefteri, ui as U
from ._ortak import PERIODS, ago, buyume, carpan_notu, cizgiler, degisim, detail, kutu_alti, live_closes, price_chart, rets, stats_kv, temettu_payi, yon
from ._pazar import SIM

_PARA = {"DKK": "Danimarka kronu", "TWD": "Tayvan doları", "MYR": "Malezya ringgiti", "PHP": "Filipin pezosu", "CLP": "Şili pezosu", "ARS": "Arjantin pezosu", "RON": "Rumen leyi", "ISK": "İzlanda kronu", "QAR": "Katar riyali", "KWD": "Kuveyt dinarı", "COP": "Kolombiya pezosu", "PEN": "Peru solü"}
_ULKE = {"Turkey": "Türkiye", "Luxembourg": "Lüksemburg", "Cayman Islands": "Cayman Adaları", "British Virgin Islands": "Britanya Virjin Adaları", "Monaco": "Monako", "Macau": "Makao", "Cyprus": "Kıbrıs", "Liechtenstein": "Lihtenştayn", "Colombia": "Kolombiya", "Puerto Rico": "Porto Riko", "Kazakhstan": "Kazakistan",
         "Isle of Man": "Man Adası", "Faroe Islands": "Faroe Adaları", "Bulgaria": "Bulgaristan", "Mongolia": "Moğolistan", "Ukraine": "Ukrayna", "Russia": "Rusya", "Azerbaijan": "Azerbaycan", "Morocco": "Fas", "Georgia": "Gürcistan", "Jordan": "Ürdün", "Slovenia": "Slovenya", "Slovakia": "Slovakya", "Nigeria": "Nijerya", "Bahrain": "Bahreyn"}


def yabanci(c) -> bool:
    return bool(c.r) and c.r["kind"] in inst.FOREIGN


def para(ccy: str) -> str:
    """JPY → Japon yeni"""
    from .dunya import PARA
    return PARA.get(ccy) or _PARA.get(ccy, ccy)


def ulke(ad: str) -> str:
    return _ULKE.get(ad) or next((b.country for b in borsa.every() if b.home and b.home[0] == ad), ad)


def sim(ccy: str) -> str:
    return SIM.get(ccy, ccy)


def ad(r: dict) -> str:
    return " ".join((r["name"] or r["code"]).split())


def yil(d: int) -> str:
    """Mali yılın adı: 20251231 → 2025; yılı başka ayda biten şirkette 2025/09"""
    return str(d // 10000) if d // 100 % 100 == 12 else ceyrek(d)


def ceyrek(d: int) -> str:
    return f"{d // 10000}/{d // 100 % 100:02d}"


def tablo(c, wait: float = 2.5, need: bool = False, sus: bool = False) -> Optional[wfin.Fin]:
    """Şirketin mali tabloları. Yoksa nedeni uyarıya yazılır; need: ekran tablosuz olmuyorsa nedenini söyleyip boş kalır. sus: kaynakta hiç yoksa uyarı yazılmaz."""
    b, f, why, hint = borsa.of(c.r), None, "", ""
    try:
        f = wfin.ensure(c.r, wait)
    except Slow:
        why, hint = f"{c.code} için mali tablolar iniyor", "Birkaç saniye sürer; gelince ekran kendiliğinden dolar."
    except FetchError as e:
        why, hint = f"{c.code} için mali tablo şu an alınamadı", e.message()
    if f:
        c.src("Yahoo", None, "", f"mali tablo, son dönem {ceyrek(f.day())}")
        return f
    if not why:
        why, hint = f"{c.code} için kaynakta mali tablo yok", "Bu borsadaki şirketlerin tabloları kaynakta bulunmuyor." if b and not b.served else "Fonlarda, çok küçük şirketlerde ve yeni halka arzlarda tablo bulunmayabilir."
    if need:
        raise NoData(why, hint)
    if not sus or not why.endswith("yok"):
        c.warn(f"{why}. {hint}")
    return None


def tur(r: dict, f: Optional[wfin.Fin]) -> str:
    """Tablo türü: banka UFRS, sigorta UFRS_K, ötekiler XI_29 (metrics.CAT şablonları)"""
    return "UFRS" if f and f.bank() else "UFRS_K" if f and f.insurer() else wfin.form(r["meta"].get("ind"))


def birim(f: wfin.Fin, r: dict, ara: bool = False) -> str:
    """Tabloyu okurken bilinmesi gerekenler: rapor parası fiyatınkinden başka, mali yıl aralıkta bitmiyor, ara dönem eksik ya da tahmin.
    ara: çeyrekler gösteriliyor; kaynağın çeyreklerdeki tutarsızlıkları da yazılır."""
    out = []
    if f.ccy and f.ccy != r["ccy"]:
        out.append(f"Şirket {para(f.ccy)} ile raporluyor, hissenin fiyatı {para(r['ccy'])}; oranlar son kurla çevrilerek hesaplandı.")
    if f.years and f.years[-1] // 100 % 100 != 12:
        out.append(f"Mali yıl {tr.AYLAR[f.years[-1] // 100 % 100 - 1].lower()} ayında bitiyor.")
    if f.quarters and not f.Q.get("net"):
        out.append("Şirket altı ayda bir raporluyor; çeyreklik gelir kaynakta yok.")
    if f.est:
        out.append("Amortisman yalnız yıl sonunda açıklanıyor; ara dönemin ve son 12 ayın FAVÖK'ü faaliyet kârına son yılın amortismanı eklenerek tahmin edildi.")
    if ara and f.H.get("rev"):
        out.append(f"{ceyrek(max(f.H['rev']))} kaynakta altı aylık toplam olarak geliyor, çeyrek gibi gösterilmedi.")
    if ara and f.odd:
        out.append(f"{', '.join(ceyrek(d) for d in sorted(f.odd))} FAVÖK'ünü kaynak kendi faaliyet kârı ve amortismanıyla tutmayan bir sayı olarak veriyor; ikisinin toplamı yazıldı.")
    return " ".join(out)


def pay_notu(r: dict, f: wfin.Fin) -> str:
    """Bir kâğıt şirketin bir payına denk değilse (sertifika, B payı) hisse başı değerler fiyatla karşılaştırılamaz."""
    me, n = wfin.own(r), f.last("n")
    k = metrics.div((me.get("px") or 0) * (n or 0), me.get("mcap"))
    return "" if not k or 0.7 < k < 1.4 else f"Hisse başı değerler şirketin temel payı içindir. {r['code']} kodundaki bir kâğıt {'birden çok payı' if k > 1 else 'payın küçük bir parçasını'} temsil ediyor, bu yüzden onları fiyatla doğrudan karşılaştırma. "


def oran(k: str) -> Tuple[str, str, str]:
    """(ad, biçim, formül): yabancı hissede büyüme nominaldir, enflasyon düzeltmesi yoktur."""
    n, _, _, d = market.field(k, True)
    return n, market.fmt_of(k), d.replace(" (net parasal pozisyon dahil)", "")


def bicim(v: Optional[float], f: str) -> str:
    return "–" if v is None else tr.fmt(v, 1) + "x" if f == "x" else tr.pct(v, 1, f == "pct") if f in ("pc", "pct") else tr.fmt(v, 2 if f == "n2" else 0)


# --- DES ------------------------------------------------------------------------------------------------------------------------
KUTU = {"XI_29": ("fk", "fd_favok", "pddd", "fs", "dy", "roe", "nm", "nde", "g_rev", "beta"), "UFRS": ("fk", "pddd", "dy", "roe", "nm", "nim", "eqa", "ldr", "g_rev", "beta"), "UFRS_K": ("fk", "pddd", "dy", "roe", "nm", "loss", "eqa", "g_rev", "beta")}


@detail("US", "INT")
def des(c):
    from .gelir import kucuk
    r, b = c.r, borsa.of(c.r)
    q = c.quote()
    f = tablo(c, 2.5)
    me = wfin.own(r)
    _, kol, W = wfin.kin(r, True, me)
    t, d = tur(r, f), sim(r["ccy"])
    if wfin.doubt(me):
        c.warn(f"Kaynağın verdiği piyasa değeri ({tr.big(me['mcap'])} {d}) şirketin kendi kârı ve F/K'sıyla {tr.fmt(max(me['fs'] / me['nm'] * 100 / me['fk'], me['fk'] * me['nm'] / 100 / me['fs']), 1)} kat çelişiyor: birden çok pay sınıfı olan şirkette bir sınıfın fiyatı ötekinin pay sayısıyla çarpılmış olabilir. Piyasa değerine ve F/S'ye güvenme.")
    gr, gun = _gun(c, q, me, b, [("RSI 14", me.get("rsi"), "n0")])
    v = hukum.Veri(r, f, me, q["px"])
    ileri = q["extra"].get("fpe")
    g = getiri(c, b, me)
    out: List[Optional[dict]] = [_hukum.alti(v, q, g), U.row(gr, _hukum.kiyas(v, KUTU[t], q, None if not ileri or me.get("fk") and ileri > 2.2 * me["fk"] else ileri), w=(3, 2)), g]          # kaynak bazı şirkette (GSK, Berkshire) yıllık yerine çeyreklik beklentiye bölüyor
    out.append(U.row(_ozet(c, f, t) if f else None, gun, w=(3, 2) if f else None))
    out += kucuk(c)
    out.append(_yakin(c, v.E))
    out.append(U.row(_puan(c, W, kol), _yer(c, W, kol, me, b)))
    p = yurtdisi.profile(r)
    out.append(U.row(U.text("Ne iş yapar", p["s"], cut=620, lang="en", note="Tanıtım yazısının kaynağı FinanceDatabase; yalnız İngilizcesi var.") if p.get("s") else None, _sirket(c, p, b), w=(3, 2)))
    return out


def _ulkesi(r: dict, b: Optional[Borsa], p: dict) -> str:
    return ulke(p.get("u") or r["meta"].get("ctry") or "") or (b.country if b else "")


def baglanti(r: dict) -> dict:
    """INT:ASML.AS → "Euronext Amsterdam, ASML.AS" bağlantısı"""
    b = borsa.of(r)
    return U.cell(f"{b.name if b else r['grp']}, {r['code']}", ad(r), cmd=f"{r['sym']} DES")


def _sirket(c, p: dict, b: Optional[Borsa]) -> dict:
    r, m = c.r, c.r["meta"]
    ana, es = wfin.home(r), wfin.copies(r)
    q = yurtdisi.dividends(r["id"])
    t = [("Asıl işlem yeri", baglanti(ana), "str", "Bu kâğıt, yurdunda işlem gören hissenin başka borsadaki kopyasıdır; bir kâğıt birden çok hisseyi temsil edebilir") if ana else None,
         ("Sektör", U.cell(r["sector"], cmd=f"MKT m={b.id} sec={r['sector']}") if r["sector"] and b else r["sector"]), ("Sanayi kolu", U.cell(m["ind"], cmd=f"{c.sym} RV") if m.get("ind") else None), ("Ülke", _ulkesi(r, b, p) or None), ("Merkez", p.get("c")),
         ("Site", U.cell(re.sub("^https?://(www[.])?|/$", "", p["w"]), url=p["w"]) if p.get("w") else None), ("Fiyatın parası", f"{para(r['ccy'])}, {r['ccy']}"), ("ISIN", r.get("isin")),
         ("Son temettü", U.cell(f"{tr.fmt(q[-1][1], 4 if q[-1][1] < 0.1 else min(2, inst.decimals(r) * 2))} {sim(r['ccy'])}, {tr.day(q[-1][0])}", cmd=f"{c.sym} DVD"), "str", "Pay başına brüt; tarih hak düşüm günü") if q else None]
    t += [("Öteki borsada" if i == 0 else "", baglanti(x)) for i, x in enumerate(es[:3])]
    return U.kv("Şirket", [x for x in t if x and x[1]], cols=1)


def _saat(t: dt.datetime) -> str:
    from .borsalar import _saat as s
    return s(t)


def _borsa(b: Borsa, q: dict) -> List[tuple]:
    (st, t), yok = borsa.state(b), quotes.idle(b)
    y = borsa.local(b)
    d = next((x for x in (y.date() + dt.timedelta(days=i) for i in range(8)) if borsa.sessions(b, x)), None)
    ss = ", ".join(f"{S.hm(a)}\u2060–\u2060{S.hm(z)}" for a, z in borsa.sessions(b, d)) if d else None          # dar yerde satır aralığın ortasından değil virgülden bölünsün
    return [("Borsa", U.cell(b.name, cmd=f"MKT m={b.id}")), ("Orada saat", y.strftime("%H:%M"), "str", f"Borsanın kendi saati; öteki saatler {S.yer()} saatiyle"), ("Şu an", "işlem yok" if yok else {borsa.ACIK: "açık", borsa.ARA: "öğle arası"}.get(st, "kapalı"), "str", "Seans saati, ama bugünün fiyatı yok: tatil olabilir" if yok else None, "good" if st == borsa.ACIK and not yok else ""),
            ({borsa.ACIK: "Kapanış", borsa.ARA: "Devamı"}.get(st, "Açılış"), _saat(t), "str", f"{S.yer()} saatiyle"), ("Seans", ss, "str", f"{S.yer()} saatiyle"), ("Son işlem günü", q["d"], "date")]


def _gun(c, q: dict, me: dict, b: Optional[Borsa], more: Sequence[tuple] = ()) -> Tuple[Optional[dict], dict]:
    """Fiyat grafiği ile günün işlemleri. Geçmiş gelmiyorsa saklanan bir yıllık kapanışlar çizilir."""
    r, x, g, st = c.r, q["extra"], None, []
    val = q["val"] or (q["vol"] * q["px"] if q["vol"] and q["px"] else None)
    ev = [(d, f"Bölünme, 1 pay {tr.fmt(v, 0 if v == int(v) else 2)} oldu" if v >= 1 else f"Birleştirme, {tr.fmt(1 / v, 0)} pay 1 oldu", "mute") for d, v in mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B' AND v<=100 ORDER BY d", r["id"])]
    try:
        g = price_chart(c.sym, "Fiyat, bölünme düzeltilmiş", years=10, h=300, marks=ev, ek=cizgiler(ev, "bölünme", ago(days=366)))
        st = stats_kv(c.sym)
    except FetchError as e:
        c.warn(f"Fiyat geçmişi şu an alınamadı: {e.message()}")
    if g and len(g["series"][0]["d"] if g["series"] else ()) < 5:          # kaynak bazı küçük borsalarda yalnız son günü verir; tek nokta grafik değildir
        g = None
    if not g:
        d, v = yurtdisi.closes(c.sym)
        g = U.line("Fiyat, son bir yıl", [U.series(c.code, d, v, kind="area", color=1)], f="px", h=300, dec=inst.decimals(r)) if d else U.note(f"{c.code} için kaynakta fiyat geçmişi yok; yalnız son günün fiyatı geliyor.")
    if not st and x.get("y_high") and (x["y_high"], x.get("y_low")) != (q["h"], q["l"]):
        st = [("52 haftanın en yükseği", x["y_high"], "px"), ("52 haftanın en düşüğü", x.get("y_low"), "px")]
    day = [("Önceki kapanış", q["prev"], "px"), ("Açılış", q["o"], "px"), ("En yüksek", q["h"], "px"), ("En düşük", q["l"], "px"), ("İşlem hacmi", val, "big", f"{para(r['ccy'])}: işlem gören pay × son fiyat"), ("Pay adedi", q["vol"], "big"), ("Hacim / ortalama", me.get("rvol"), "x", "Günün işlem miktarı ÷ kaynağın bildirdiği ortalama miktar")]
    return g, {"t": "stack", "blocks": [U.kv("Günün işlemleri", [t for t in day if t[1] is not None] + st + [t for t in more if t[1] is not None], cols=2, dec=inst.decimals(r))] + ([U.kv("Borsa ve saat", _borsa(b, q), cols=2)] if b else [])}


def eksik(r: dict, me: dict) -> str:
    """Temettü dahil getirinin neden yazılamayacağı, yazılabiliyorsa boş. CNBC verim bildirdiği halde son bir yılda kayıtlı ödeme yoksa Yahoo'nun listesi yarımdır;
    hissenin günlük geçmişi hiç inmemişse liste de yoldadır."""
    q = yurtdisi.dividends(r["id"])
    if not me.get("dy") or q and q[-1][0] > ago(days=400):
        return ""
    return "Kaynaktaki temettü listesi eksik" if q or mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", r["id"]) else "Temettü kaydı daha inmedi"


def getiri(c, b: Optional[Borsa], me: Optional[dict] = None) -> dict:
    """Dönem getirileri: kendi parası (temettüsüz ve temettülü), dolar, TL; altında borsanın ana endeksi ve ona göre fark."""
    own, start, rows = c.r["ccy"], ago(years=5) - 200, []

    def satir(n, sym: str, adj: str, ccy: str = "") -> Tuple[Dict[str, float], int]:
        try:
            d, v = live_closes(sym, start, adj, ccy)
        except (UserError, FetchError):
            return {}, 0
        x = rets(d, v)
        if x:
            rows.append(dict({"n": n}, **x))
        return x, d[-1] if d else 0                                                       # type: ignore[return-value]
    p = para(own)
    fiyat, son = satir(U.cell(f"{p}, yalnız fiyat", "Temettü hariç; borsa ekranlarındaki getirilerle aynı"), c.sym, "split")
    if not fiyat and me:                                                                 # geçmiş inmemişse borsa fotoğrafındaki getiriler
        fiyat = {k: me[k] for k, _ in PERIODS if me.get(k) is not None}
        if fiyat:
            rows.append(dict({"n": f"{p}, yalnız fiyat"}, **fiyat))
    yarim = eksik(c.r, me or {})                                                          # ödemesi eksik hissede "temettü dahil" yazmak yanlış olur
    toplam, _ = satir(f"{p}, temettü dahil", c.sym, "all") if not yarim else ({}, 0)
    for x, n in (("USD", "Dolar karşılığı"), ("TRY", "TL karşılığı")):
        if x != own and (x != "TRY" or evim.ev().bist):                                    # TL karşılığı yalnız Türkiye'deki kullanıcıya
            satir(n + (", yalnız fiyat" if yarim else ", temettü dahil"), c.sym, "split" if yarim else "all", x)
    i = inst.get(b.idx) if b and b.idx else None
    if i and son:
        kendi = toplam if inst.gross(i["sym"]) else fiyat
        try:
            h, _ = bars.long_hist(i["sym"], start)
            d, v = list(h["d"]), list(h["c"])
            x = quotes.get(i["sym"])
            if d and x["px"] and x["d"] and x["d"] > d[-1]:
                d, v = d + [x["d"]], v + [x["px"]]
            j = bisect_right(d, son)
            e = rets(d[:j], v[:j])
        except (UserError, FetchError):
            e = {}
        if e and kendi:
            rows.append(dict({"n": U.cell(i["name"], "Temettüyü içeren endeks" if inst.gross(i["sym"]) else "Temettüsüz fiyat endeksi", cmd=f"{i['sym']} DES")}, **e))
            rows.append(dict({"n": U.cell("Endekse göre", "Hissenin " + ("temettü dahil" if inst.gross(i["sym"]) else "temettüsüz") + " getirisi ÷ endeksinki")}, **{k: ((1 + kendi[k] / 100) / (1 + e[k] / 100) - 1) * 100 for k in e if kendi.get(k) is not None}))
    return U.table("Getiri", [U.col("n", "Birim", w="wide")] + [U.col(k, l, "pct") for k, l in PERIODS], rows, nosort=True, search=False, empty="Fiyat geçmişi daha inmedi", note=yarim + "; temettü dahil getiri bu yüzden yazılmadı." if yarim else None)


OZET = {"XI_29": (("rev", "Satış"), ("ebitda", "FAVÖK"), ("net", "Net kâr"), ("fcf", "Serbest nakit akımı"), ("netdebt", "Net borç"), ("eq", "Özkaynak")), "UFRS": (("rev", "Toplam gelir"), ("nii", "Net faiz geliri"), ("net", "Net kâr"), ("loans", "Krediler"), ("deposits", "Mevduat"), ("eq", "Özkaynak")),
        "UFRS_K": (("prem", "Kazanılan prim"), ("net", "Net kâr"), ("assets", "Toplam varlıklar"), ("eq", "Özkaynak"))}
MARJ = {"XI_29": ("ebitdam", "nm"), "UFRS": ("nm", "roe"), "UFRS_K": ("roe",)}


Donem = Tuple[str, str, int, Callable[[str], Optional[float]]]          # (sütun, etiket, dönem sonu, kalemi okuyan)


def donemler(f: wfin.Fin, v: str = "y", stok: bool = False) -> List[Donem]:
    """Sütunlar, eskiden yeniye. v=y: son dört mali yıl, sonunda son 12 ay (stok: son dönem sonu); v=q: son 12 çeyrek (kaynak beş altı çeyrek veriyor, eskiler depoda birikiyor)."""
    if v == "q":
        return [(f"q{d}", ceyrek(d), d, (lambda k, d=d: f.Q.get(k, {}).get(d))) for d in f.quarters[-12:]]      # mali yıl sonu aynı gün biter: yılın sütunuyla karışmasın
    out: List[Donem] = [(str(y), yil(y), y, (lambda k, y=y: f.A.get(k, {}).get(y))) for y in f.years[-4:]]
    q = f.quarters[-1] if f.quarters else 0
    if q > (f.years[-1] if f.years else 0):
        son = lambda k: f.Q.get(k, {}).get(q) if stok else metrics.div(f.trail("net"), f.last("n")) if k == "eps" else f.trail(k) if k in wfin.FLOW else f.last(k)
        out.append(("ttm", ceyrek(q) if stok else "Son 12 ay", q, son))
    return out


def _ozet(c, f: wfin.Fin, t: str) -> dict:
    """Ana kalemler ve marjlar: dört yıl, son 12 ay, son çeyrek."""
    d = f.quarters[-1] if f.quarters and f.Q.get("net", {}).get(f.quarters[-1]) is not None else 0
    ds, q = donemler(f) + (donemler(f, "q")[-1:] if d else []), f"q{d}"
    Q = lambda k: f.Q.get(k, {}).get(d)
    rows: List[dict] = []
    for i, (k, n) in enumerate(OZET[t]):
        x = {a: g(k) for a, _, _, g in ds}
        if any(v is not None for v in x.values()):
            rows.append(dict({"n": n, "_f": "big", "s": yon(k, [x[str(y)] for y in f.years[-4:]])}, **x))
            if i == 0:
                rows.append(dict({"n": "Bir yıl öncesine göre", "_f": "pct", "_s": "i1 mute"}, **dict({str(y): wfin.growth(f.A, k, y) for y in f.years[-4:]}, **({q: wfin.growth(f.Q, k, d)} if d else {}))))
    orn = dict(oranlar(f), **{q: {"ebitdam": metrics.div(Q("ebitda"), Q("rev"), 100), "nm": metrics.div(Q("net"), Q("rev"), 100)}})
    rows += [dict({"n": oran(k)[0], "_f": "pc"}, **{a: orn.get(a, {}).get(k) for a, _, _, _ in ds}) for k in MARJ[t]]
    n = "Büyüme nominaldir: enflasyondan arındırılmamıştır. Marjlar bu tablodan hesaplanır; üstteki kutular CNBC'nin sayısıdır, azınlık payı ve bir defalık kalemler yüzünden küçük fark olabilir. " + birim(f, c.r)
    return U.table("Mali özet", [U.col("n", f"{sim(f.ccy)}, raporlandığı gibi", w="wide")] + [U.col(a, l + (" çeyreği" if a == q else ""), "big") for a, l, _, _ in ds] + [U.col("s", "Yıllar", "spark")], rows, nosort=True, search=False, note=n.strip(), cmd=f"{c.sym} FA")


def oranlar(f: wfin.Fin) -> Dict[str, Dict[str, Optional[float]]]:
    """Fiyata bağlı olmayan oranlar: {yıl: oranlar, "ttm": son 12 ay}"""
    return dict({str(y): wfin.of_year(f, y) for y in f.years[-4:]}, ttm=wfin.basics(f.trail, f.last, f.bank(), f.insurer()))


def _yer(c, W: Dict[str, dict], kol: str, me: dict, b: Optional[Borsa]) -> Optional[dict]:
    """Piyasa değerine göre sanayi kolunda ve bütün şirketler arasındaki yeri."""
    if not me.get("mcap") or not b:
        return None
    _, _, B = wfin.kin(c.r, False, me)
    usd = W[c.sym].get("mcap")
    D = [x["mcap_s"] for s, x in yurtdisi.world()[1].items() if s != c.sym and x.get("mcap_s") and not wfin.doubt(x)]
    H = [x["mcap_s"] for s, x in yurtdisi.snap(b.id)[1].items() if s != c.code and x.get("mcap_s") and not wfin.doubt(x)]
    N = sum(1 for x in yurtdisi.snap(b.id)[1].values() if not x.get("dup"))
    s = lambda v, n, hep: f"{tr.fmt(v, 0)}. / {tr.fmt(n, 0)}" if v and n >= 0.6 * hep else None          # çoğunun değeri bilinmiyorsa sıra yanıltır
    t = [(f"{kol}, dünya", s(*K.rank(W, W, c.sym, "mcap"), len(W)), "str", "Dünya borsalarındaki orta ve büyük şirketler arasında", "", f"{c.sym} RV"), (f"{kol}, {b.country}", s(*K.rank(B, B, c.sym, "mcap"), len(B)), "str", "Kendi borsasındaki bütün şirketler arasında", "", f"{c.sym} RV m=ulke"),
         ("Orta ve büyük şirketler, dünya", s(1 + sum(1 for v in D if v > usd), len(D) + 1, 0) if usd else None), (f"Bütün şirketler, {b.country}", s(1 + sum(1 for v in H if v > me["mcap"]), len(H) + 1, N))]
    n = "Dünya sırasına yalnız orta ve büyük şirketler girer, ülke sırasına borsanın bütün şirketleri." if t[3][1] else f"{b.country} sırası yazılmadı: piyasa değeri bilinen şirket az, mali tablolar indikçe tamamlanır. Dünya sırası orta ve büyük şirketler arasındadır."
    return U.kv("Piyasa değerine göre yeri", [x for x in t if x[1]], cols=1, note=n + " Birden çok kâğıdı olan şirket bir kez sayılır.") if any(x[1] for x in t) else None


def _puan(c, W: Dict[str, dict], kol: str) -> Optional[dict]:
    """Karnenin başlıkları; ölçüleri yeterli değilse çizilmez."""
    q = [(x["name"], x["score"]) for x in wfin.scores(W, c.sym)[1] if x["score"] is not None]
    return U.bars(f"Puan: {kol} kolunda yüzdelik", [a for a, _ in q], [{"name": "Puan", "v": [v for _, v in q]}], f="n0", horiz=True, lo=0, hi=100, refs=[(50, "medyan")], cmds=[f"{c.sym} SKOR"] * len(q)) if len(q) > 1 else None


def _yakin(c, E: emsal.Emsal, n: int = 8) -> Optional[dict]:
    """Altı sorunun kıyasladığı benzerlerden değeri en yakın olanlar"""
    W, ss = E.W, E.yakin(c.sym, n)
    if not ss:
        return None
    ks = ("fk", "pddd", "roe", "nm", "dy") if wfin.form(W[c.sym].get("ind")) != "XI_29" else ("fk", "fd_favok", "fs", "roe", "ebitdam", "nm")
    rows = [dict({"code": U.link(s.partition(":")[2], s), "sym": s, "name": tr.shorten(ad({"name": W[s]["name"], "code": s}), 34), "ctry": W[s].get("ctry"), "mcap": W[s].get("mcap"), "y1": W[s].get("y1"), "_s": "hl" if s == c.sym else None}, **{k: W[s].get(k) for k in ks}) for s in sorted(ss + [c.sym], key=lambda s: -(W[s].get("mcap") or 0))]
    return U.table(f"Değeri en yakın benzerleri: {E.ad}" if W[c.sym].get("mcap") else f"Aynı koldaki en büyük şirketler: {E.ad}", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("ctry", "Borsa", nm=True, tip="Hissenin işlem gördüğü ülke"), U.col("mcap", "Piyasa değeri, $", "big")] + [U.col(k, oran(k)[0], oran(k)[1], tip=oran(k)[2]) for k in ks] + [U.col("y1", "1 yıl", "pct", tip="Kendi parasıyla fiyat getirisi, temettü hariç")],
                   rows, id="yakin", search=False, nosort=True, cmd="{sym} DES", note=f"{E.tarif()}, bütün dünyada. Tamamı `{c.code} RV` ekranında.")


# --- FA -------------------------------------------------------------------------------------------------------------------------
GORUNUM = [("ozet", "Özet"), ("gelir", "Gelir tablosu"), ("bilanco", "Bilanço"), ("nakit", "Nakit akışı"), ("oran", "Oranlar")]
GOSTER = [("tutar", "Tutar"), ("dikey", "Pay %"), ("yatay", "Yıllık %")]
ANLAMSIZ = {"UFRS": ("ebitda", "netdebt"), "UFRS_K": ("ebitda", "netdebt"), "XI_29": ()}
GIZLI = {"UFRS": ("cogs", "gross", "opex", "op", "dep", "ca", "cl", "inv", "prem", "claims", "capex", "fcf", "wc"), "UFRS_K": ("cogs", "gross", "opex", "op", "dep", "ca", "cl", "inv", "nii", "nonii", "capex", "fcf"), "XI_29": ("nii", "nonii", "prem", "claims", "prov", "loans", "deposits")}
NEDEN = {"UFRS": "Bankada FAVÖK ve net borç hesaplanmaz: faiz bankanın ana gelir ve gideridir, borçlandığı mevduat da işinin hammaddesidir. Onların yerine net faiz geliri, krediler ve mevduat okunur.",
         "UFRS_K": "Sigortada FAVÖK ve net borç hesaplanmaz: prim peşin alınır, hasar sonra ödenir; aradaki para borç gibi görünür ama işin kendisidir. Onların yerine prim, hasar ve özkaynak okunur. Toplam gelir yatırımların değer değişimini de içerebilir, bu yüzden yıldan yıla sert oynar.", "XI_29": ""}
ALT = {"gross": ("gm", "Brüt marj"), "op": ("ebitm", "Faaliyet kâr marjı"), "ebitda": ("ebitdam", "FAVÖK marjı"), "net": ("nm", "Net marj")}
KISA = {"rev": "Satış", "ebitda": "FAVÖK", "net": "Net kâr", "fcf": "Serbest nakit", "netdebt": "Net borç", "eq": "Özkaynak", "nii": "Net faiz geliri", "loans": "Krediler", "deposits": "Mevduat", "prem": "Kazanılan prim", "assets": "Toplam varlıklar"}


def fa(c) -> list:
    r = c.r
    if etf.is_fund(r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur, mali tablosu yok", f"Fiyat ve getiriler: `{c.sym} DES`")
    c.quote()                                                            # fiyat ve piyasa değeri tazelensin
    from . import _fa_abd
    if (abd := _fa_abd.fa(c)) is not None:                               # ABD'de rapor veren şirket: SEC'ten yirmi yıl
        return abd
    f = tablo(c, 9, True)
    assert f is not None
    t = c.opt("t", "", GORUNUM, "ozet")
    k = tur(r, f)
    if t == "oran":
        c.sub = "son dört mali yıl ve bugün"
        return [_oranlar(c, f, k)]
    ceyrekli = bool(f.quarters and (t == "bilanco" or f.Q.get("cfo" if t == "nakit" else "net")))
    v = c.opt("v", "Dönem", [("y", "Yıl")] + ([("q", "Çeyrek")] if ceyrekli else []), "y")
    c.sub = f"{para(f.ccy)}, raporlandığı gibi"
    ds = donemler(f, v, t == "bilanco")
    if t == "ozet":
        return _tablo_ozeti(c, f, k, v, ds)
    s = c.opt("g", "Göster", GOSTER, "tutar")                                # "s" adı sembolündür
    return [_grafikler(f, t, k, ds), _kalemler(c, f, t, k, v, s, ds)]


def _kalemler(c, f: wfin.Fin, t: str, k: str, v: str, s: str, ds: List[Donem]) -> dict:
    """Tek tablo: tutar, satışa (bilançoda varlığa) oran ya da bir yıl öncesine göre değişim."""
    spec = {"gelir": wfin.GELIR, "bilanco": wfin.BILANCO, "nakit": wfin.NAKIT}[t]
    P, taban = f.Q if v == "q" else f.A, "assets" if t == "bilanco" else "prem" if k == "UFRS_K" else "rev"
    if s == "yatay":
        ds = [x for x in ds if x[0] != "ttm"] if t != "bilanco" else ds
    rows: List[dict] = []
    yay = {kk: (yy, nn) for kk, (yy, nn) in ALT.items()} if t == "gelir" and k == "XI_29" else {"net": ALT["net"]} if t == "gelir" and k == "UFRS" else {}
    for key, name, lvl in spec:
        if key in GIZLI[k]:
            continue
        if key in ANLAMSIZ[k]:
            rows.append(dict({"n": U.cell(name, NEDEN[k]), "_f": "big", "_s": "mute"}, **{a: U.cell(None, NEDEN[k]) for a, _, _, _ in ds}))
            continue
        x = {}
        for a, _, d, g in ds:
            y = g(key)
            if s == "dikey":
                y = None if key in ("n", "eps") else metrics.div(y, wfin._pos(g(taban)), 100)
            elif s == "yatay":
                b = wfin.before((f.Q if a == "ttm" else P).get(key, {}), d) if y is not None else None
                z = (f.Q if a == "ttm" else P)[key][b] if b else None
                y = yon(key, (y / z - 1) * 100 if y is not None and z and y * z > 0 else None)
            x[a] = y
        if all(y in (None, 0) for y in x.values()):
            continue
        vs = [y["v"] if isinstance(y, dict) else y for y in (x[a] for a, _, _, _ in ds)]
        rows.append(dict({"n": name, "_f": "pc" if s == "dikey" else "pct" if s == "yatay" else "n2" if key == "eps" else "big", "_s": "" if lvl else "b", "s": yon(key, vs if sum(y is not None for y in vs) > 2 else None)}, **x))
        if lvl:
            rows[-1]["_s"] = "i1"
        if s == "tutar" and key in yay:
            m, n = yay[key]
            pay = {"gm": "gross", "ebitm": "op", "ebitdam": "ebitda", "nm": "net"}[m]
            rows.append(dict({"n": n, "_f": "pc", "_s": "i1 mute"}, **{a: metrics.div(g(pay), wfin._pos(g("rev")), 100) for a, _, _, g in ds}))
        if s == "tutar" and t == "gelir" and key in ("rev", "prem", "net"):
            rows.append(dict({"n": "Bir yıl öncesine göre", "_f": "pct", "_s": "i1 mute"}, **{a: buyume(wfin.growth(P, key, d)) for a, _, d, _ in ds if a != "ttm"}))
    n = "Kalemler kaynağın ortak adlarıyla gelir; şirketin kendi raporundaki ayrım biraz farklı olabilir. " + ("Büyüme nominaldir: enflasyondan arındırılmamıştır. " if t == "gelir" or s == "yatay" else "") + (NEDEN[k] + " " if k != "XI_29" else "") + (pay_notu(c.r, f) if t == "gelir" and s != "dikey" else "") + birim(f, c.r, v == "q")
    head = {"tutar": f"{f.ccy}, raporlandığı gibi", "dikey": "Toplam varlığa oran" if t == "bilanco" else "Prime oran" if taban == "prem" else "Satışa oran", "yatay": "Bir yıl öncesine göre, nominal"}[s]
    return U.table(f"{dict(GORUNUM)[t]}, {'çeyrek' if v == 'q' else 'mali yıl'}", [U.col("n", head, w="wide")] + [U.col(a, l, "big") for a, l, _, _ in ds] + [U.col("s", "Eğilim", "spark")], rows, nosort=True, search=False, limit=200, note=n.strip())


def _cubuk(baslik: str, ds: List[Donem], ss: Sequence[Tuple[str, Callable]], f: str = "big", **kw) -> Optional[dict]:
    """Dönem başına çubuklar; hiç değeri olmayan seri çizilmez."""
    q = [(n, [g(x) for x in ds]) for n, g in ss]
    q = [(n, v) for n, v in q if any(y is not None for y in v)]
    return U.bars(baslik, [l for _, l, _, _ in ds], [{"name": n, "v": v, "color": i + 1} for i, (n, v) in enumerate(q)], f=f, h=190, **kw) if q else None


def _oranci(baslik: str, ds: List[Donem], ss: Sequence[Tuple[str, Callable]]) -> Optional[dict]:
    """Oranlar da çubukla: zaman ekseninde 31 Aralık'ta biten yıl bir sonraki yılın adının üstüne düşer."""
    return _cubuk(baslik, ds, ss, "pc")


def _kalem(k: str) -> Callable:
    return lambda x: x[3](k)


def _pay(k: str, b: str = "rev") -> Callable:
    return lambda x: metrics.div(x[3](k), wfin._pos(x[3](b)), 100)


def _eksi(k: str) -> Callable:
    """Nakit çıkışı kaynakta eksi yazılır; grafikte ödenen tutar olarak artı gösterilir."""
    return lambda x: None if x[3](k) is None else -x[3](k)


def _nakit(x: Donem) -> Optional[float]:
    return x[3]("cashst") if x[3]("cashst") is not None else x[3]("cash")


def _grafikler(f: wfin.Fin, t: str, k: str, ds: List[Donem]) -> Optional[dict]:
    if t == "gelir":
        a = _cubuk("Satış ve net kâr" if k != "UFRS_K" else "Prim ve net kâr", ds, [(KISA["prem" if k == "UFRS_K" else "rev"], _kalem("prem" if k == "UFRS_K" else "rev")), ("Net kâr", _kalem("net"))])
        b = _oranci("Marjlar", ds, [("Brüt", _pay("gross")), ("FAVÖK", _pay("ebitda")), ("Net", _pay("net"))]) if k == "XI_29" else _cubuk("Net faiz geliri ve kredi karşılığı", ds, [("Net faiz geliri", _kalem("nii")), ("Kredi karşılığı", _kalem("prov"))]) if k == "UFRS" else _oranci("Hasar ÷ prim", ds, [("Hasar oranı", _pay("claims", "prem"))])
    elif t == "bilanco":
        a = _cubuk("Varlık ve özkaynak", ds, [("Toplam varlıklar", _kalem("assets")), ("Özkaynak", _kalem("eq"))])
        b = _cubuk("Krediler ve mevduat", ds, [("Krediler", _kalem("loans")), ("Mevduat", _kalem("deposits"))]) if k == "UFRS" else _cubuk("Nakit ve finansal borç", ds, [("Nakit ve kısa vadeli yatırım", _nakit), ("Finansal borç", _kalem("debt"))])
    else:
        a = _cubuk("İşletme nakdi ve serbest nakit", ds, [("İşletme nakdi", _kalem("cfo"))] + ([("Serbest nakit", _kalem("fcf"))] if k == "XI_29" else []))
        b = _cubuk("Ortaklara giden para", ds, [("Temettü", _eksi("divp")), ("Hisse geri alımı", _eksi("buyback"))], stack=True)
    q = [x for x in (a, b) if x]
    return U.row(*q) if q else None


def _tablo_ozeti(c, f: wfin.Fin, k: str, v: str, ds: List[Donem]) -> list:
    """Öne çıkan sayılar, grafikler, ana kalemler ve oranlar."""
    P, tiles = f.Q if v == "q" else f.A, []
    son = ds[-1]
    for key, _ in OZET[k]:
        x = son[3](key)
        if son[0] == "ttm" and key in wfin.FLOW:                               # son 12 ayın bir yıl öncesi kaynakta yok; son mali yılla kıyaslanır
            eski, ne = f.A.get(key, {}).get(f.years[-1]), yil(f.years[-1])
            g = (x / eski - 1) * 100 if x is not None and eski and eski > 0 else None
        else:
            q = (f.Q if son[0] == "ttm" else P).get(key) or {}
            g, eski, ne = wfin.growth({key: q}, key, son[2]), q.get(wfin.before(q, son[2]) or 0), "geçen yıl"
        if x is not None:
            tiles.append(("Gelir" if key == "rev" and k != "XI_29" else KISA[key], x, "big", yon(key, kutu_alti(g, eski, ne)), "pct"))
    bil = any(wfin.growth(f.Q, key, son[2]) is not None for key, _ in OZET[k] if key not in wfin.FLOW)          # bir yıl önceki ara bilanço kaynakta olmayabilir
    out: List[Optional[dict]] = [U.tiles(tiles, note=f"{son[1]}, {sim(f.ccy)}. Altta nominal değişim: " + (f"gelir ve nakit kalemlerinde {yil(f.years[-1])} mali yılına{', bilanço kalemlerinde bir yıl öncesine' if bil else ''} göre." if son[0] == "ttm" else "bir yıl öncesine göre."))]
    orn, sn = oranlar(f), donemler(f, v, True)                              # sn: bilanço kalemlerinde son sütun dönem sonudur
    O = lambda a: lambda x: orn.get(x[0], {}).get(a)
    if k == "XI_29":
        out.append(U.row(_cubuk("Satış", ds, [("Satış", _kalem("rev"))]), _cubuk("FAVÖK ve net kâr", ds, [("FAVÖK", _kalem("ebitda")), ("Net kâr", _kalem("net"))])))
        out.append(U.row(_oranci("Marjlar", ds, [("Brüt", _pay("gross")), ("FAVÖK", _pay("ebitda")), ("Net", _pay("net"))]), _oranci("Kârlılık", ds, [("ROE", O("roe")), ("ROIC", O("roic"))]) if v == "y" else _cubuk("İşletme nakdi ve serbest nakit", ds, [("İşletme nakdi", _kalem("cfo")), ("Serbest nakit", _kalem("fcf"))])))
        out.append(U.row(_cubuk("İşletme nakdi ve serbest nakit", ds, [("İşletme nakdi", _kalem("cfo")), ("Serbest nakit", _kalem("fcf"))]) if v == "y" else None, _cubuk("Nakit ve finansal borç", sn, [("Nakit ve kısa vadeli yatırım", _nakit), ("Finansal borç", _kalem("debt"))])))
    elif k == "UFRS":
        out.append(U.row(_cubuk("Toplam gelir ve net faiz geliri", ds, [("Toplam gelir", _kalem("rev")), ("Net faiz geliri", _kalem("nii"))]), _cubuk("Net kâr", ds, [("Net kâr", _kalem("net"))])))
        out.append(U.row(_cubuk("Krediler ve mevduat", sn, [("Krediler", _kalem("loans")), ("Mevduat", _kalem("deposits"))]), _oranci("Kârlılık", ds, [("ROE", O("roe")), ("Net faiz marjı", O("nim"))]) if v == "y" else None))
    else:
        out.append(U.row(_cubuk("Prim ve hasar", ds, [("Kazanılan prim", _kalem("prem")), ("Hasar ve tazminat", _kalem("claims"))]), _cubuk("Net kâr", ds, [("Net kâr", _kalem("net"))])))
        out.append(U.row(_cubuk("Özkaynak", sn, [("Özkaynak", _kalem("eq"))]), _oranci("Kârlılık", ds, [("ROE", O("roe"))]) if v == "y" else None))
    rows = [dict({"n": n, "_f": "big"}, **{a: g(key) for a, _, _, g in ds}) for key, n in OZET[k] if any(g(key) is not None for _, _, _, g in ds)]
    if v == "y":
        rows += [dict({"n": U.cell(oran(a)[0], oran(a)[2]), "_f": oran(a)[1]}, **{x[0]: orn[x[0]].get(a) for x in ds if x[0] in orn}) for a in {"XI_29": ("gm", "ebitdam", "nm", "roe", "roic", "nde", "cr"), "UFRS": ("nm", "roe", "nim", "cor", "ldr", "eqa"), "UFRS_K": ("roe", "loss", "eqa")}[k] if any(orn[x[0]].get(a) is not None for x in ds if x[0] in orn)]
    n = ("ROE gibi bilançoya bölünen oranlarda payda dönem başı ile sonunun ortalamasıdır. " if v == "y" else "") + (NEDEN[k] + " " if k != "XI_29" else "") + birim(f, c.r, v == "q")
    return [x for x in out if x and x.get("blocks", 1)] + [U.table("Ana kalemler ve oranlar", [U.col("n", f"{f.ccy}, raporlandığı gibi", w="wide")] + [U.col(a, l, "big") for a, l, _, _ in ds], rows, nosort=True, search=False, note=n)]


def _oranlar(c, f: wfin.Fin, k: str) -> dict:
    """Yıl yıl oranlar, bugünkü değer ve sanayi kolunun medyanı. Çarpanların geçmişi mali yılın son günündeki fiyatla hesaplanır."""
    me = wfin.own(c.r)
    _, kol, W = wfin.kin(c.r, True, me)
    ys, orn = f.years[-4:], oranlar(f)
    ml = {str(x["d"]): x for x in wfin.multiples(c.r, f)}
    ps = lambda y, a: metrics.div({"eps": f.A.get("net", {}).get(y), "bvps": f.A.get("eq", {}).get(y), "sps": f.A.get("rev", {}).get(y), "dps": abs(f.A.get("divp", {}).get(y) or 0) or None}[a], f.A.get("n", {}).get(y))
    gr = {"g_rev": "rev", "g_ebitda": "ebitda", "g_net": "net", "g_eq": "eq"}

    def simdi(a: str) -> Optional[float]:
        """Hisse başı değerin bugünkü hali: son 12 ay ya da son bilanço ÷ son pay sayısı, yıllar gibi rapor parasıyla."""
        v = f.last("eq") if a == "bvps" else f.ttm({"eps": "net", "sps": "rev", "dps": "divp"}[a])
        return metrics.div(abs(v) if a == "dps" and v else v, f.last("n"))
    rows = []
    for a, (_, grp, _, iyi, _, _) in metrics.CAT.items():
        if not metrics.applies(a, k) or a in ("mcap", "ev", "nd", "expr", "payout") or a.startswith("gq_"):
            continue
        name, fm, how = oran(a)
        x: Dict[str, object] = {str(y): (ps(y, a) if a in ("eps", "bvps", "sps", "dps") else wfin.growth(f.A, gr[a], y) if a in gr else ml.get(str(y), {}).get(a) if grp == "Değerleme" else orn[str(y)].get(a)) for y in ys}
        now = me.get(a) if grp != "Hisse başı" else simdi(a)
        vs = [x[str(y)] for y in ys]
        if now is None and all(v is None for v in vs):
            continue
        if a in gr:
            x, now = {y: buyume(v) for y, v in x.items()}, buyume(now)          # type: ignore[arg-type]
        rows.append(dict({"n": U.cell(name, how), "g": grp, "_f": fm, "now": now, "med": wfin.med(W, a) if grp != "Hisse başı" else None, "s": yon("eq" if (iyi or 0) > 0 else "", vs if sum(v is not None for v in vs) > 2 else None)}, **x))
    n = "Yılların çarpanları o mali yılın son günündeki fiyatla ve o yılın tablosuyla. " + (pay_notu(c.r, f) or ("Hisse başı değerler rapor parasıyla. " if f.ccy != c.r["ccy"] else "")) + "“Bugün” sütunu son fiyat ve son 12 ay içindir, çoğu CNBC'nin sayısıdır; tablodan hesaplanan yıllarla arasında küçük tanım farkı olabilir. Büyümeler nominal. " + birim(f, c.r)
    return U.table("Oranlar", [U.col("n", "Oran", w="wide")] + [U.col(str(y), yil(y), "n2") for y in ys] + [U.col("s", "Eğilim", "spark"), U.col("now", "Bugün", "n2", tip="Son fiyat ve son 12 ay"), U.col("med", "Kol medyanı", "n2", tip=f"{kol}: dünyadaki orta ve büyük şirketler, kendisi dahil; en az beş şirkette biliniyorsa")], rows, group="g", nosort=True, search=False, limit=200, note=n.strip())


# --- RV -------------------------------------------------------------------------------------------------------------------------
SUTUN = {"XI_29": ("fk", "fd_favok", "fs", "pddd", "dy", "roe", "ebitdam", "nm"), "UFRS": ("fk", "pddd", "dy", "roe", "nm", "nim", "ldr"), "UFRS_K": ("fk", "pddd", "dy", "roe", "nm", "loss")}
CARPAN = {"XI_29": ("fk", "fd_favok", "fs", "pddd"), "UFRS": ("fk", "pddd"), "UFRS_K": ("fk", "pddd")}
KARSI = {"fk": "roe", "pddd": "roe", "fs": "nm", "fd_favok": "ebitdam"}                      # saçılımda çarpanın karşısındaki ölçü: yüksek çarpanı en çok bu açıklar


def rv(c, me: Optional[dict] = None) -> list:
    """me: BIST hissesinin kendi satırı (TL); yalnız bütün dünyayla kıyaslanır."""
    yerli = me is not None
    if not yerli and etf.is_fund(c.r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur; benzer şirket kıyası yapılmaz", f"Fiyat ve getiriler: `{c.sym} DES`")
    if not yerli:
        c.quote()
    b = borsa.of(c.r)
    dunya = yerli or c.opt("m", "Benzerler", [("dunya", "Bütün dünya"), ("ulke", "Aynı borsa")], "dunya") == "dunya"
    raw = c.text("p", "Kendi listen", "", "syms", w=240, hint="LHA.DE DAL RYA.IR")
    dunya = dunya or bool(raw)
    d, kol, W = wfin.kin(c.r, dunya, me)
    if not kol or c.sym not in W:
        raise NoData(f"{c.code} için sanayi kolu bilgisi yok; benzerleri bulunamıyor", "Kutuya kendi listeni yazabilirsin: SAP.DE ORCL MSFT")
    t = wfin.form(W[c.sym].get("ind"))
    if raw:
        rs = [inst.resolve(s, ("US", "INT", "EQ")) for s in raw.replace(";", ",").replace(" ", ",").split(",") if s]
        W = dict({r["sym"]: W.get(r["sym"]) or wfin.line(r, market.snap(True)[1].get(r["code"]) if r["kind"] == "EQ" else None) for r in rs}, **{c.sym: W[c.sym]})
        E = emsal.Emsal([s for s in W if s != c.sym], W, kol, False, False, True)
    else:
        sec = c.opt("b", "Seçim", [("is", "İşi benzer"), ("deger", "Değeri yakın")], "is")
        E = emsal.yabanci(c.r, me) if dunya and sec == "is" else emsal.Emsal(wfin.near(W, c.sym, 24, "" if sec != "is" else "ebitdam" if t == "XI_29" else "roe"), W, kol, False, True)          # ilki DES'in ve altı sorunun kümesidir
    ss = E.syms
    if not ss:
        yer = b.name if b and not dunya else "Dünya listesi"
        raise NoData(f"{yer}: {kol} kolundaki öteki {len(W) - 1} şirketin piyasa değeri kaynakta yok; mali tabloları inince hesaplanır" if len(W) > 1 else f"{yer}: {kol} kolunda başka şirket yok", None if dunya else f"Bütün dünyaya bak: `{c.sym} RV m=dunya`")
    q = c.quote()
    if yerli:
        c.src("CNBC", d or None, note="yabancı şirketler")
    L = dict(W, **E.W)                                                           # kolda aynı boyda yeterince şirket yoksa küme sektörden gelir
    v = hukum.Veri(c.r, None, me, q["px"])
    v.E = E
    c.sub = "kendi listen" if raw else f"{kol}, " + (f"bütün dünya, {len(W)} şirket" if dunya else f"{b.name if b else ''}, {len(W)} şirket")
    md = {k: E.med(k) for k in SUTUN[t]}
    asil = "fd_favok" if t == "XI_29" else "pddd"
    key = c.opt("k", "Çarpan", [(k, oran(k)[0]) for k in CARPAN[t]], asil if md.get(asil) is not None else "fk")
    satir = [c.sym] + ss
    rows = [dict({"code": U.link(s.partition(":")[2], s + " RV"), "l": s.partition(":")[2], "sym": s, "name": tr.shorten(ad({"name": L[s]["name"], "code": s.partition(":")[2]}), 30), "ctry": L[s].get("ctry"), "_s": "hl" if s == c.sym else None,
                  "mcap": L[s].get("mcap") if L[s].get("mcap") is not None or not L[s].get("doubt") else U.cell(L[s]["doubt"], "Kaynağın piyasa değeri şirketin kendi F/K'sı ve marjıyla çelişiyor; hesaba katılmadı", "warn"),
                  "y1": _yillik(s, L[s]) if dunya else L[s].get("y1"), "gn": None if s.startswith("EQ:") else L[s].get("g_rev"), "gr": L[s].get("g_rev") if s.startswith("EQ:") else None}, **{k: L[s].get(k) for k in SUTUN[t]}) for s in satir]
    xs = hukum.ima(L[c.sym], md, q["px"], CARPAN[t])
    notu = f"Aşağıdaki {len(ss)} şirketin medyanı. Tek başına hedef fiyat değildir: büyümesi, riski ve ülkesinin faizi farklı olan şirketin çarpanı da farklı olur." + (" Türkiye'nin faizi ve ülke riski yüksek olduğu için burada düşük çarpan tek başına ucuzluk anlamına gelmez." if yerli else "")
    out = [x for x in (_hukum.rv(v, xs), U.row(_gecmis(c, key, md.get(key), yerli, v), _hukum.ima(v, xs, notu))) if x]
    g = kiyas(rows, rows[0], key, KARSI[key], md, lambda k: oran(k)[0])
    out += [g] if g else []
    n = lambda k: sum(1 for x in rows if x.get(k) is not None)
    ks = [k for k in SUTUN[t] if n(k) > 2 or k in CARPAN[t] and rows[0].get(k) is not None]
    az = [oran(k)[0] for k in ks if md[k] is None]
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad")] + ([U.col("ctry", "Borsa", tip="Hissenin işlem gördüğü ülke")] if dunya else []) + [U.col("mcap", "Piyasa değeri, " + ("$" if dunya else sim(b.ccy if b else "")), "big")] + [U.col(k, oran(k)[0], oran(k)[1], tip=oran(k)[2]) for k in ks]
    cols += [U.col("gr", "Büyüme, reel", "pct", tip="BIST şirketinin satış büyümesi: enflasyondan arındırılmış, son 12 ay")] if n("gr") else []
    cols += [U.col("gn", "Büyüme, nominal", "pct", tip="Yabancı şirketin satış büyümesi: son mali yıl, rapor parasıyla, enflasyondan arındırılmamış")] if n("gn") > 2 or rows[0]["gn"] is not None else []
    cols += [U.col("y1", "1 yıl, $" if dunya else "1 yıl", "pct", tip="Fiyat getirisi, temettü hariç" + (", dolar karşılığı" if dunya else ""))]
    foot = dict({"code": "Medyan", "name": "benzerler, kendisi hariç", "y1": _orta(rows[1:], "y1"), "gn": _orta(rows[1:], "gn")}, **md)
    dis = [s.partition(":")[2] for s, x in W.items() if x.get("doubt") and x.get("mcap") is None and s != c.sym]
    bos = sum(1 for x in W.values() if x.get("mcap") is None and not x.get("doubt"))
    nt = "" if raw else f"Seçim: {E.tarif()}. " if dunya and sec == "is" else f"{kol} kolunun değeri bilinen bütün şirketleri. " if len(ss) + len(dis) + bos + 1 >= len(W) else "Seçim: aynı sanayi kolunda, piyasa değeri ve kârlılığı birlikte en yakın şirketler. " if sec == "is" else "Seçim: aynı sanayi kolunda piyasa değeri en yakın şirketler. "
    nt += "Dünya listesi yaklaşık 2 milyar doların üstündeki şirketleri kapsar. " if dunya and not raw else ""
    nt += "BIST şirketinin büyümesi reel, yabancınınki nominaldir; bu yüzden ayrı sütundalar ve birbiriyle kıyaslanmaz. BIST çarpanları enflasyon muhasebesi (TMS 29) uygulanmış tablodandır. " if n("gr") else ""
    nt += f"{', '.join(az)}: bilinen benzer sayısı üçün altında, medyan yazılmadı; yabancı tablolar geceleri sırayla iniyor. " if az else ""
    nt += f"Piyasa değeri kaynakta olmayan {bos} şirket, mali tablosu inince listeye girer. " if bos and not raw else ""
    nt += f"Piyasa değeri kaynakta çelişkili olduğu için dışarıda: {', '.join(dis[:6])}{' ve ' + str(len(dis) - 6) + ' şirket' if len(dis) > 6 else ''}." if dis and not raw else ""
    out.append(U.table("Benzer şirketler", cols, [rows[0]] + sorted(rows[1:], key=lambda x: -(L[x["sym"]].get("mcap") or 0)), foot=foot, cmd="{sym} RV", search=False, limit=60, note=nt.strip()))
    return out


def _orta(rows: Sequence[dict], k: str) -> Optional[float]:
    v = [x[k] for x in rows if x.get(k) is not None]
    return stats.median(v) if len(v) > 2 else None


def _yillik(s: str, x: dict) -> Optional[float]:
    """Bir yıllık fiyat getirisi, dolar karşılığı, temettü hariç; iki ucu da kendi gününün kuruyla."""
    if s.startswith("EQ:"):                                                  # BIST listesindeki getiri temettü dahildir; burada öteki satırlarla aynı tanım
        try:
            return rets(*live_closes(s, ago(years=2), "split", "USD")).get("y1")
        except (UserError, FetchError):
            return None
    y = x.get("y1")
    k = kur_yil(x.get("ccy") or "", quotes.get(s)["d"] or ago()) if y is not None else None
    return ((1 + y / 100) * k - 1) * 100 if k else None


def kur_yil(ccy: str, d: int) -> Optional[float]:
    """Paranın dolar karşılığının d gününde biten bir yıldaki katı; kur geçmişi inmemişse None."""
    p = bars.rate(ccy, "USD") if ccy != "USD" else None
    if not p:
        return 1.0 if ccy == "USD" else None
    h = bars.maybe(p[0], ago(years=2), fresh=False)
    a, b = map(bars.asof(h["d"], h["c"]), (tr.ymd(stats.add_months(tr.to_date(d), -12)), d))
    return (b / a) ** p[1] if a and b else None


def _gecmis(c, key: str, m: Optional[float], yerli: bool, hv: hukum.Veri) -> dict:
    """Çarpanın kendi geçmişi, benzerlerin bugünkü medyanıyla birlikte."""
    n = oran(key)[0]
    if yerli:
        d, v = metrics.multiple_history(c.code, key, ago(years=5), 1)
        if len(v) < 60:
            return U.note(f"{n} geçmişi için yeterli veri yok (zarar edilen dönemde çarpan hesaplanmaz).")
        g = c.quote()["d"] or d[-1]
        return U.line(f"{n}, kendi geçmişi", [U.series(n, *U.kopuk(d, v, son=g), color=1)], f="x", h=240, ranges=False, refs=[(stats.median(v), "5 yıllık medyanı")] + ([(m, "dünya medyanı")] if m else []), note=carpan_notu(c.code, key, d, v, g))
    f = tablo(c)
    me, (ge, n5) = wfin.own(c.r), hv.gecmis(key)
    x = [(yil(y["d"]), y.get(key)) for y in wfin.multiples(c.r, f)] if f else []
    x = [a for a in x if a[1] is not None] + ([("Bugün", me[key])] if me.get(key) is not None else [])
    if len(x) < 2:
        return U.note(f"{n} geçmişi hesaplanamıyor: " + ("kaynakta mali tablo ya da o günlerin fiyatı yok." if not f or not x else "o yıllarda kâr yok ya da fiyat geçmişi daha inmedi."))
    return U.bars(f"{n}, kendi geçmişi", [a for a, _ in x], [{"name": n, "v": [v for _, v in x], "color": 1}], f="x", h=240, refs=([(m, "benzer medyanı")] if m else []) + ([(ge, "kendi medyanı")] if ge else []),
                  note=f"Mali yılın son günündeki fiyat ve o yılın tablosuyla. Son {n5} mali yılın medyanı {hukum.yaz(key, ge)}." if ge else "Mali yılın son günündeki fiyat ve o yılın tablosuyla.")


def kiyas(rows: List[dict], mine: dict, b: str, a: str, md: Dict[str, Optional[float]], name: Callable[[str], str]) -> Optional[dict]:
    """Saçılım (çarpan ile onu açıklayan ölçü) ve çarpanın çubukları. Uç değer ölçeği bozmasın diye medyanın altı katını aşan çizilmez, adı yazılır."""
    pts = [{"x": r[a], "y": r[b], "l": r["l"], "sym": r["sym"], "n": r["name"], "c": "hot" if r is mine else None} for r in rows if r.get(a) is not None and r.get(b) is not None]
    if len(pts) < 6:
        return None
    top = lambda vs: 6 * max(1e-9, stats.median([abs(v) for v in vs]))
    mx, my = top([p["x"] for p in pts]), top([p["y"] for p in pts])
    keep = [p for p in pts if p["sym"] == mine["sym"] or abs(p["x"]) <= mx and abs(p["y"]) <= my]
    ln, nt = _hukum.egilim(keep)
    bs = [r for r in rows if r.get(b)]
    bt = 6 * (md.get(b) or stats.median([r[b] for r in bs]) or 1)
    cut = [r for r in bs if r[b] > bt and r is not mine]
    bs = sorted((r for r in bs if r not in cut), key=lambda r: -r[b])
    j = next((i for i, r in enumerate(bs) if r is mine), None)
    return U.row(U.scatter(f"{name(b)} ve {name(a)}", keep, (name(a), "pc"), (name(b), "x"), h=270, line=ln, note=nt),
                 U.bars(f"{name(b)}, benzerler", [r["l"] for r in bs], [{"name": name(b), "v": [r[b] for r in bs]}], f="x", h=270, refs=[(md[b], "medyan")] if md.get(b) else [], cmds=[r["sym"] + " RV" for r in bs], hot=j,
                        note="Ölçek dışında kalan: " + ", ".join(f"{r['l']} {tr.fmt(r[b], 0)}x" for r in cut) + "." if cut else None))


# --- DVD ------------------------------------------------------------------------------------------------------------------------
def dvd(c) -> list:
    c.title = "Temettü"
    q, now = c.quote(), cal.today()
    px, cc = q["px"], sim(c.r["ccy"])
    try:
        gun = bars.hist(c.sym, 0, adj="split")                                 # ödemeler ve bölünmeler fiyat geçmişiyle birlikte iner
    except Slow:
        raise
    except (UserError, FetchError):
        gun = bars.hist(c.sym, 0, adj="split", fresh=False)
    days, cl = [d for d, v in zip(gun["d"], gun["c"]) if v], [v for v in gun["c"] if v]
    hep = [{"d": d, "gross": v} for d, v in yurtdisi.dividends(c.r["id"])]
    pays, fut = [p for p in hep if p["d"] <= now], [p for p in hep if p["d"] > now]
    sirket = not etf.is_fund(c.r)
    me = wfin.own(c.r)
    f = tablo(c, sus=not pays) if sirket else None
    if days:
        c.src("Yahoo", pays[-1]["d"] if pays else days[-1], note="temettü ve bölünme kayıtları")
    bol = _bolunme(c)
    if not pays and bars.coming(c.r):                                         # on yıllık geçmiş gelmeden ödeme listesi de yoktur; "ödemiyor" denmez
        iner = req.busy("hist:" + c.sym)
        return [x for x in (U.note(f"{c.code} için temettü kaydı {'on yıllık fiyat geçmişiyle birlikte iniyor; gelince ekran kendiliğinden dolar.' if iner else 'daha inmedi; biraz sonra ekranı yenile.'}", "warn"), _dagitim(c, f), bol) if x]
    if not pays:
        dy = me.get("dy")
        yok = f and f.years and not any(f.A.get("divp", {}).values())
        return [x for x in (U.note(f"{c.code} için kaynakta temettü ödemesi kaydı yok." + (f" Yine de CNBC {tr.pct(dy, 1)} temettü verimi bildiriyor: şirket ödüyor, ödeme günleri kaynakta eksik." if dy else " Son yılların nakit akış tablolarında da ödenen temettü yok." if yok else " Şirket temettü ödemiyor olabilir."), "warn" if dy else "info"), _dagitim(c, f), bol) if x]
    par = [(p["d"], p["gross"]) for p in pays]
    d12, n12 = wfin.dps(par, now)
    dy = d12 / px * 100 if px else None
    yarim = eksik(c.r, me)
    if yarim:
        c.warn(f"Kaynağın ödeme listesi {tr.day(pays[-1]['d'])} gününde kalmış; CNBC bugünkü verimi {tr.pct(me['dy'], 1)} veriyor. Son 12 ay bu yüzden boş." + (f" Eksiksiz liste asıl işlem yerinde olabilir: `{wfin.home(c.r)['sym']} DVD`" if wfin.home(c.r) else ""))
        d12, dy = 0.0, None
    ys: Dict[int, List[float]] = {}
    for p in pays:
        ys.setdefault(p["d"] // 10000, []).append(p["gross"])
    this, ilk = now // 10000, min(ys)
    uc = max(ys) if yarim else this                                              # yarım listede sonraki yıllar ödenmemiş değil, bilinmiyor
    st = K.streak(ys, uc)
    try:
        h = bars.long_hist(c.sym, ago(years=10), "split", freq="W")[0]
    except (UserError, FetchError):
        h = {"d": [], "c": []}                                                                                  # type: ignore[typeddict-item]
    hd, hc = [d for d, v in zip(h["d"], h["c"]) if v], [v for v in h["c"] if v]
    yh = wfin.yields(hd, hc, par) if d12 else []
    pool = [v for v in yh if v]
    kol = [x["dy"] for s, x in wfin.kin(c.r, True, me)[2].items() if x.get("dy") and s != c.sym] if sirket else []
    pr = wfin.payout(f) if f else {}
    son = max((y for y in pr if pr[y][2] is not None), default=0)
    a5, b5 = (sum(ys.get(this - 1, [])), sum(ys.get(this - 6, []))) if not yarim else (0, 0)
    nf = "n4" if d12 and d12 < 1 else "n2"
    tiles = [(f"Son 12 ay, {cc}", d12 or None, nf, f"{n12} ödeme" if n12 else f"son ödeme {tr.day(pays[-1]['d'])}", "str", "Hisse başına brüt, bugünkü pay sayısına göre"),
             ("Verim", dy, "pc", f"ödeyen benzerlerinin medyanı {tr.pct(stats.median(kol), 1)}" if len(kol) > 4 else None, "str", "Son 12 ayın brüt temettüsü ÷ son fiyat"),
             ("Kendi 10 yılına göre", stats.rank_pct(dy, sorted(pool)), "n0", "yüzdelik; 100 en yüksek verim", "str", "Bugünkü verimin son on yılın haftalık verimleri arasındaki yeri") if dy and len(pool) > 150 else None,
             ("Dağıtım oranı", pr[son][2], "pc", f"{yil(son)} mali yılı", "str", "Mali yılda ödenen toplam temettü ÷ o yılın net kârı") if son else None,
             ("Üst üste ödediği yıl", st, "int", f"{ilk}-{uc} arasında {len(ys)} yıl ödedi", "str", "Takvim yılı olarak; bu yıl henüz ödenmediyse geçen yıldan sayılır"),
             ("Yıllık artış, 5 yıl", ((a5 / b5) ** 0.2 - 1) * 100, "pct", f"{this - 6} ile {this - 1} arası, nominal", "str", "Hisse başına yıllık temettünün bileşik artışı, kendi parasıyla") if a5 and b5 else None,
             ("Sıradaki hak düşümü", fut[0]["d"], "date", f"brüt {tr.fmt(fut[0]['gross'], 4)} {cc}", "str") if fut else ("Son hak düşümü", pays[-1]["d"], "date", f"brüt {tr.fmt(pays[-1]['gross'], 4)} {cc}", "str", "Bu günden önce alan temettüyü alır")]
    gy = "GYO" in str(c.r["meta"].get("ind") or "")
    o = f and pr and max(pr)
    od = temettu.Odeme(yil(o), pr[o][0], pr[o][1], f.A.get("cfo" if gy else "fcf", {}).get(o) if tur(c.r, f) == "XI_29" else None, gy) if f and o else None
    soz = temettu.hukum(od, st, temettu.kesinti({y: sum(v) for y, v in ys.items()}, this - 1, sayi={y: len(v) for y, v in ys.items()}), stats.rank_pct(dy, sorted(pool)) if dy and len(pool) > 150 else None, sim(f.ccy) if f else "") if not yarim else []
    out: List[Optional[dict]] = [U.tiles(tiles), U.yorum(" ".join(soz), title="Bu temettü güvende mi?") if soz else None]
    full = list(range(max(ilk, uc - 19), uc + 1))
    val = [sum(ys[y]) if y in ys else None for y in full]
    a = U.bars(f"Yıllık temettü, hisse başına, {cc}", [str(y) for y in full], [{"name": "Brüt temettü", "v": val, "color": 1}], f=nf, h=210, note=("Boş yıllarda ödeme yok. " if None in val[:-1] else "") + (f"Kaynağın listesi {tr.day(pays[-1]['d'])} gününde bitiyor; {uc} yılı eksik." if yarim else f"{this} yılı henüz bitmedi."))
    b = U.line("Temettü verimi, son 12 ay ÷ fiyat", [U.series("Verim", hd, yh, kind="area", color=1)], f="pc", h=210, refs=[(stats.median(pool), "Medyan")], range=3660, ranges=False) if len(pool) > 20 else None
    out += [U.row(a, b), temettu_payi(c, f"{para(c.r['ccy'])} ile, enflasyondan arındırılmamış; temettünün hak düşüm günü aynı hisseye yatırıldığı varsayılır.") if not yarim else None, _dagitim(c, f)]
    rows = []
    for i, y in enumerate(sorted(ys)):
        t, z = sum(ys[y]), sum(ys.get(y - 1, []))
        g = (t / z - 1) * 100 if z and y != uc else None
        fark = z and y != uc and len(ys[y]) != len(ys[y - 1])
        rows.append({"y": str(y), "n": len(ys[y]), "v": t, "g": U.cell(g, f"Ödeme sayısı farklı ({len(ys[y - 1])} yerine {len(ys[y])}): değişimin bir bölümü hak düşüm gününün yıl sınırını aşmasından olabilir", "warn") if fark else g})
    g = [{"d": p["d"], "v": p["gross"], "base": b0, "dy": p["gross"] / b0 * 100 if b0 else None, "k": k if k is not None else U.cell(None, f"{gone} işlem günüdür kapanmadı" if gone else "O günün günlük fiyatı kayıtta yok")}
         for p in pays[::-1][:40] for b0, k, gone in [K.recovery(days, cl, p["d"]) if days and p["d"] > days[0] else (None, None, None)]]
    out.append(U.row(U.table("Yıl yıl", [U.col("y", "Yıl"), U.col("n", "Ödeme", "int"), U.col("v", f"Hisse başı, {cc}", "n4"), U.col("g", "Değişim", "pct", tip="Önceki takvim yılına göre, nominal")], rows[::-1], nosort=True, search=False, limit=15, note="Eski ödemeler sonraki bölünmelere göre düzeltilmiştir."),
                     U.table("Ödemeler", [U.col("d", "Hak düşümü", "date", al="l"), U.col("v", f"Brüt, {cc}", "n4"), U.col("base", "Önceki kapanış", "px", dec=inst.decimals(c.r)), U.col("dy", "Verim", "pc", dec=2, tip="Bu ödeme ÷ önceki kapanış"), U.col("k", "Kaç günde kapandı", "int", tip="Fiyatın hak düşümünden önceki kapanışa yeniden ulaşması kaç işlem günü sürdü")], g, nosort=True, search=False, limit=15)))
    out += [bol, U.note("Tutarlar brüttür. Yurt dışı temettüsünden ülkesine göre kaynakta vergi kesilir; oranı hisseye ve hesaba göre değiştiği için burada hesaplanmadı." + (f" Öteki ekranlardaki verim ({tr.pct(me['dy'], 2)}) CNBC'nindir ve son ödemeyi bütün yıla yayar; buradaki {tr.pct(dy, 2)} son 12 ayda gerçekten ödenendir." if dy and me.get("dy") and abs(me["dy"] / dy - 1) > 0.03 else ""))]
    return [x for x in out if x]


def _dagitim(c, f: Optional[wfin.Fin]) -> Optional[dict]:
    """Kârın ne kadarı temettü ve geri alımla ortaklara gitti, mali yıl başına."""
    if not f:
        return None
    pr, rows, sanayi = wfin.payout(f), [], tur(c.r, f) == "XI_29"
    for y in f.years[::-1]:
        t, n, o = pr.get(y, (None, f.A.get("net", {}).get(y), None))
        g = f.A.get("buyback", {}).get(y)
        fc = f.A.get("fcf", {}).get(y)
        if t is None and g is None:
            continue
        top = (t or 0) + abs(min(g or 0, 0))
        rows.append({"y": yil(y), "t": t, "n": n, "o": U.cell(o, "" if o is not None else "Şirket o yıl zarar etti" if n is not None and n <= 0 else ""), "g": abs(min(g, 0)) if g is not None else None, "k": metrics.div(top, wfin._pos(n), 100), "s": metrics.div(top, wfin._pos(fc), 100)})
    return U.table("Kârdan ortaklara giden", [U.col("y", "Mali yıl"), U.col("t", f"Ödenen temettü, {sim(f.ccy)}", "big"), U.col("n", "Net kâr", "big"), U.col("o", "Dağıtım oranı", "pc", tip="Ödenen temettü ÷ aynı yılın net kârı"), U.col("g", "Geri alım", "big", tip="Şirketin kendi hisselerine ödediği para"),
                   U.col("k", "Toplam ÷ kâr", "pc", tip="Temettü ve geri alımın toplamı ÷ net kâr"), U.col("s", "Toplam ÷ serbest nakit", "pc", tip="%100'ün üstü: ortaklara giden para o yılın serbest nakdinden çok, fark borçla ya da kasadan karşılanmış") if sanayi else None], rows, nosort=True, search=False, note="Nakit akış tablosundan, o yıl fiilen ödenen tutarlar." + (" " + birim(f, c.r) if f.ccy != c.r["ccy"] else "")) if rows else None


def _bol(v: float) -> str:
    s = lambda x: tr.fmt(x, 0) if abs(x - round(x)) < 1e-3 else tr.fmt(x, 3).rstrip("0")
    return f"1 pay {s(v)} pay oldu" if v > 1 else f"{s(1 / v)} pay 1 pay oldu"


def _bolunme(c) -> Optional[dict]:
    q = [(d, v) for d, v in mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B' ORDER BY d DESC", c.r["id"]) if 0 < v <= 100 and v != 1]
    return U.table("Bölünmeler", [U.col("d", "Tarih", "date", al="l"), U.col("t", "İşlem"), U.col("f", "Fiyat katsayısı", "n4", tip="Eski fiyatlar bu sayıyla çarpılarak düzeltilir")], [{"d": d, "t": _bol(v), "f": 1 / v} for d, v in q], nosort=True, search=False, csv=False, limit=10) if q else None


# --- ERN ------------------------------------------------------------------------------------------------------------------------
SONUC = {"XI_29": ("rev", "ebitda", "net"), "UFRS": ("rev", "nii", "net"), "UFRS_K": ("prem", "net")}
CIKARIM = "Kaynak bu dönemi ayrıca vermiyor; yıl ve son 12 ay toplamlarından eldeki çeyrekler çıkarılarak bulundu"


SAAT = {"A": ", kapanıştan sonra", "B": ", açılıştan önce"}


def siradaki(c) -> Optional[dict]:
    """Sıradaki bilanço günü: {er_d, er_est, er_when}. Kotasyonla birlikte gelir; CNBC bunu ABD dışında yalnız birkaç hissede yazar. ABD'de fiyatı Yahoo'dan gelen hissede ayrıca sorulur, ulaşılamazsa ekran bekletilmez."""
    x = json.loads(mdb.val("SELECT extra FROM quotes WHERE sym=?", c.sym) or "{}")
    if (x.get("er_d") or 0) < cal.today() and c.r["kind"] == "US" and borsa.of(c.r):
        try:
            x = cache.get("cnbc:olay:" + c.code, 43200, lambda: {k: v for q in cnbc.quotes([yurtdisi.codes(c.r)[0]])[:1] for k, v in q.items() if k in yurtdisi.OLAY}, src="CNBC", wait=4)[0] or {}
        except (FetchError, UserError):
            return None
    return x if (x.get("er_d") or 0) >= cal.today() else None


def ern(c) -> list:
    r = c.r
    if etf.is_fund(r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur, bilanço açıklamaz", f"Fiyat ve getiriler: `{c.sym} DES`")
    c.quote()
    f = tablo(c, 9, True)
    assert f is not None
    c.title, k = f"{ad(r)} · Çeyrek sonuçları", tur(r, f)
    c.sub = f"{para(f.ccy)}, raporlandığı gibi"
    ks, B = SONUC[k], wfin.back
    kalem = lambda a: "Gelir" if a == "rev" and k != "XI_29" else KISA[a]
    son = f.quarters[-1] if f.quarters else f.years[-1]
    qs = [d for d in (B(son, 3 * i) for i in range(8)) if any(f.quarter(a, d) is not None for a in ("net", ks[0]))][::-1]
    nx = siradaki(c)
    kutu = ("Sıradaki bilanço", nx["er_d"], "date", ("tahmini gün" if nx.get("er_est") else "kesinleşmiş gün") + SAAT.get(nx.get("er_when") or "", ""), "str") if nx else None
    out: List[Optional[dict]] = []
    if qs and qs[-1] == son:
        alt = lambda x: x if not isinstance(x, dict) or x.get("t") else None
        t: List[Optional[tuple]] = [(kalem(a), f.quarter(a, son), "big", alt(degisim(f.quarter(a, son), f.quarter(a, B(son, 12)))), "pct") for a in ks if f.quarter(a, son) is not None]
        e = f.Q.get("eps", {}).get(son)
        t += [("Hisse başı kâr", e, "n2", alt(degisim(e, f.Q.get("eps", {}).get(B(son, 12)))), "pct")] if e is not None else []
        out.append(U.tiles(t + [kutu], note=f"{ceyrek(son)} çeyreği, {sim(f.ccy)}. Altta geçen yılın aynı çeyreğine göre nominal değişim."))
        hep = [d for d in (B(son, 3 * i) for i in range(7, -1, -1)) if d >= qs[0]]                                   # kaynağın atladığı çeyrek boş durur
        cz = lambda a, n: U.bars(f"{kalem(a)}, çeyreklik", [ceyrek(d) for d in hep], [{"name": kalem(a), "v": [f.quarter(a, d) for d in hep], "color": n}], f="big", h=190)
        out.append(U.row(cz(ks[0], 1), cz("net", 2)) if len(qs) > 1 else None)
        rows = []
        for d in qs[::-1]:
            v = {a: f.quarter(a, d) for a in ("rev", "ebitda", "net", "nii", "prov", "prem", "claims")}
            tur_ = v["net"] is not None and f.Q.get("net", {}).get(d) is None
            x = {"d": U.cell(ceyrek(d), CIKARIM, "warn") if tur_ else ceyrek(d), "m": metrics.div(v["ebitda"], wfin._pos(v["rev"]), 100), "nm": metrics.div(v["net"], wfin._pos(v["rev"]), 100), "h": metrics.div(v["claims"], wfin._pos(v["prem"]), 100), "prov": v["prov"], "eps": f.Q.get("eps", {}).get(d)}
            x.update({a: v[a] for a in ks}, **{"g_" + a: degisim(v[a], f.quarter(a, B(d, 12))) for a in ks})
            x["g_eps"] = degisim(x["eps"], f.Q.get("eps", {}).get(B(d, 12)))                                       # type: ignore[arg-type]
            x["q"] = degisim(v[ks[0]], f.quarter(ks[0], B(d, 3)), "Önceki çeyrek")
            rows.append(x)
        yil_ = lambda a: U.col("g_" + a, "Yıllık", "pct", tip="Geçen yılın aynı çeyreğine göre, nominal")
        cols = [U.col("d", "Dönem"), U.col(ks[0], kalem(ks[0]), "big"), yil_(ks[0]), U.col("q", "Çeyreklik", "pct", tip="Bir önceki çeyreğe göre; mevsimlik işlerde yanıltıcıdır, yıllık değişime bak", nm=True)]
        cols += [U.col("ebitda", "FAVÖK", "big"), yil_("ebitda"), U.col("m", "FAVÖK marjı", "pc")] if k == "XI_29" else [U.col("nii", "Net faiz geliri", "big"), yil_("nii"), U.col("prov", "Kredi karşılığı", "big")] if k == "UFRS" else [U.col("h", "Hasar ÷ prim", "pc")]
        cols += [U.col("net", "Net kâr", "big"), yil_("net")] + ([U.col("nm", "Net marj", "pc")] if k != "UFRS_K" else []) + [U.col("eps", "Hisse başı", "n2", tip="Net kâr ÷ dönemin pay sayısı, rapor parasıyla"), yil_("eps")]
        dolu = lambda a: any((x.get(a) if not isinstance(x.get(a), dict) else x[a]["v"]) is not None for x in rows)
        n = "Kaynak son beş altı çeyreği verir; eskiler indikçe birikir. " + birim(f, r, True) + " " + pay_notu(r, f)
        out.append(U.table("Çeyrekler", [x for x in cols if x["id"] == "d" or dolu(x["id"])], rows, nosort=True, search=False, note=n.strip()))
    else:
        out += [U.tiles([kutu]) if kutu else None, U.note(f"Kaynakta {c.code} için çeyreklik gelir tablosu yok" + (": şirket altı ayda bir raporluyor" if f.years and not f.Q.get("net") else "") + ". Aşağıda mali yıllar ve son 12 ay var.")]
        ds = donemler(f)
        out.append(U.row(_cubuk(kalem(ks[0]), ds, [(kalem(ks[0]), _kalem(ks[0]))]), _cubuk("Net kâr", ds, [("Net kâr", _kalem("net"))])))
    out.append(_ayni_donem(f, k, ks, kalem, son))
    bas, tepki, var = _olaydefteri.tepki_bolumu(c, nx)                  # geçmiş bilanço günlerinde fiyatın yaptığı: ABD'ye bildirim veren şirkette
    if not var and not tepki:
        out.append(U.note("Bu şirketin geçmiş bilanço günleri kaynakta yok; bilançodan sonraki fiyat hareketi bu yüzden hesaplanmıyor. ABD'ye bildirim veren şirketlerde hesaplanır: `AAPL ERN`."))
    return [x for x in [*bas, out[0], *tepki, *out[1:]] if x]


def _ayni_donem(f: wfin.Fin, k: str, ks: Sequence[str], ad: Callable[[str], str], son: int) -> dict:
    """Son çeyrek, mali yılın başından bu yana, son 12 ay, son mali yıl ve bulunabilen yarıyıllar; her biri bir yıl öncesiyle."""
    B, y = wfin.back, f.years[-1] if f.years else 0
    al = lambda a, d, m: f.quarter(a, d) if m == 3 else f.trail(a) if m == 12 and d == son and d != y else f.span(a, d, m)
    p = [("Son çeyrek", 3, son)] + [(f"Mali yılın ilk {m} ayı", m, son) for m in (6, 9) if B(son, m) == y] + ([("Son 12 ay", 12, son)] if son != y else []) + ([("Mali yıl", 12, y)] if y else [])
    ks = tuple(ks) + (("fcf",) if k == "XI_29" else ())
    var = [(i % 2, d) for i, d in enumerate(B(son, 3 * i) for i in range(7)) if None not in (f.span(ks[0], d, 6), f.span(ks[0], B(d, 12), 6))]
    p += [("Altı ay", 6, d) for d in max(([d for i, d in var if i == t] for t in (0, 1)), key=len) if ("Mali yılın ilk 6 ayı", 6, d) not in p]      # üst üste binmeyen yarıyıllar
    rows = []
    for n, m, d in p:
        x = {a: al(a, d, m) for a in ks}
        if x[ks[0]] is None and x["net"] is None:
            continue
        rows.append(dict({"n": n, "e": ceyrek(d)}, **x, **{"g_" + a: degisim(x[a], f.span(a, B(d, 12), m) if m > 3 else f.quarter(a, B(d, 12))) for a in ks}))
    cols = [U.col("n", "Süre"), U.col("e", "Dönem sonu")] + [q for a in ks for q in (U.col(a, "Serbest nakit" if a == "fcf" else ad(a), "big"), U.col("g_" + a, "Değişim", "pct", tip="Bir yıl önceki aynı süreye göre, nominal"))]
    return U.table("Geçen yılın aynı dönemine göre", cols, rows, nosort=True, search=False, note="Geçen yılın eksik dönemleri, yıl toplamından eldeki çeyrekler çıkarılarak bulunur: ilk dokuz ay = yıl eksi son çeyrek. “–” olan yerde bu da yapılamıyor; üstüne gelince nedeni yazar.")


# --- SKOR -----------------------------------------------------------------------------------------------------------------------
def _hucre(k: str, v: Optional[float], why: str = "") -> dict:
    """Ölçünün kendi biçimiyle hücre; boşsa nedeni üzerine gelince görünür."""
    return U.cell(v, why, f=oran(k)[1])


def _ve(xs: Sequence[str]) -> str:
    return " ve ".join(([", ".join(xs[:-1])] if len(xs) > 1 else []) + list(xs[-1:]))


ORTA = "Koldaki bütün şirketlerin medyanı. DES ve RV'deki benzer medyanı yalnız benzer büyüklüktekilerdendir, bu yüzden farklı olabilir"


def skor(c) -> list:
    r = c.r
    if etf.is_fund(r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur; karne şirketler içindir", f"Fiyat ve getiriler: `{c.sym} DES`")
    c.quote()
    dunya = c.opt("m", "Kıyas", [("dunya", "Bütün dünya"), ("ulke", "Aynı borsa")], "dunya") == "dunya"
    f = tablo(c)                                                                                             # inmemişse iner; ötekilerin tablosu geceleri gelir
    b = borsa.of(r)
    d, kol, W = wfin.kin(r, dunya)
    if not kol:
        raise NoData(f"{c.code} için sanayi kolu bilgisi yok; karne kendi kolundaki şirketlerle kıyaslayarak hesaplanır")
    if len(W) < K.LEAST:
        raise NoData(f"{kol} kolunda yalnız {len(W)} şirket var; karne için en az {K.LEAST} gerekir", None if dunya else f"Bütün dünyaya bak: `{c.sym} SKOR m=dunya`")
    P, ps = wfin.scores(W, c.sym)
    x, t = P[c.sym], tur(r, f)
    c.src("Hesaplandı", d or None, note=f"{kol} kolundaki {len(W)} şirketin son değerleri")
    c.sub = f"{kol}, " + ("bütün dünya" if dunya else b.name if b else "") + f", {len(W)} şirket içinde"
    i, n = K.rank(P, P, c.sym, "score")
    var = sum(1 for y in W.values() if y.get("g_rev") is not None or y.get("f") is not None)                    # mali tablosu inmiş olanlar
    tiles: List[tuple] = [("Toplam puan", x.get("score"), "n0", f"{n} şirkette {i}." if i else "en az dört başlık gerekir", "str", "Başlıkların ortalaması. 100 en iyi, 50 kolun ortası")]
    tiles += [(q["name"], q["score"], "n0", f"kolun ortası {tr.fmt(q['med'], 0)}" if q["med"] is not None else None, "str", market.TECH[q["id"]][3]) if q["score"] is not None else (q["name"], None, "n0", "bu tablo türünde yok" if not q["rows"] else "benzerlerin fiyat geçmişi bekleniyor" if q["id"] == "s_momentum" else "benzerlerin tablosu bekleniyor", "str") for q in ps]
    bekle, fiyat = [q["name"] for q in ps if q["rows"] and q["score"] is None and q["id"] != "s_momentum"], next((q for q in ps if q["id"] == "s_momentum" and q["score"] is None), None)
    out: List[Optional[dict]] = [_hukum.karne(x.get("score"), ps, i, n, kol, c.sym), U.tiles(tiles, note="Puan, kolundaki şirketler arasındaki yeri gösterir: 80, benzerlerinin beşte dördünden iyi demektir. BIST karnesi bütün şirketlere göre hesaplanır, bu puanla karşılaştırılmaz.")]
    if fiyat and not bekle:
        out.append(U.note("Momentum puanı henüz yok: koldaki şirketlerin fiyat geçmişi arka planda iniyor.", "warn"))
    if bekle:
        out.append(U.note(f"{_ve(bekle)} puanı henüz yok: kıyas için koldaki en az {wfin.quorum(len(W))} şirketin mali tablosu gerekir, şu an {var} tane var. Tablolar arka planda büyük şirketten küçüğe iniyor; geldikçe dolar. {c.code} için bilinen değerler aşağıda.", "warn"))
    dolu = [q for q in ps if q["score"] is not None]
    if len(dolu) > 1:
        out.append(U.bars("Koluna göre", [q["name"] for q in dolu], [{"name": c.code, "v": [q["score"] for q in dolu], "color": 1}, {"name": "Kolun ortası", "v": [q["med"] for q in dolu], "color": "mute"}], f="n0", horiz=True, h=60 + 42 * len(dolu), lo=0, hi=100))
    up, dn = K.edges(P, c.sym)
    kenar = lambda ad_, rs: U.table(ad_, [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Kolun ortası", "n2", tip=ORTA), U.col("p", "Yüzdelik", "n0", tip="Koldaki şirketler arasında; 100 en iyi")],
                                    [{"n": U.cell(oran(q["k"])[0], oran(q["k"])[2]), "v": _hucre(q["k"], q["v"], q["why"]), "med": _hucre(q["k"], q["med"]), "p": q["p"]} for q in rs[:7]], nosort=True, search=False, csv=False, empty="Bu uçta ölçü yok")
    out.append(U.row(kenar("Güçlü yanlar", up), kenar("Zayıf yanlar", dn)))
    rows = [{"g": f"{q['name']}: " + (f"{tr.fmt(q['score'], 0)} puan" if q["score"] is not None else "puan yok"), "n": U.cell(oran(y["k"])[0], oran(y["k"])[2]), "v": _hucre(y["k"], y["v"], y["why"]), "med": _hucre(y["k"], y["med"]), "p": U.cell(y["p"], y["why"]), "c": y["n"], "why": oran(y["k"])[2] if y["v"] is not None else y["why"]} for q in ps for y in q["rows"]]
    out.append(U.table("Puanın bileşenleri", [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Kolun ortası", "n2", tip=ORTA), U.col("p", "Kolda yüzdelik", "bar", dec=0, tip="100 en iyi; düşük olanın iyi sayıldığı ölçülerde (F/K, borç) yön çevrilmiştir"), U.col("c", "Bilinen", "int", tip="Kolda bu ölçüsü bilinen şirket sayısı"), U.col("why", "Nasıl hesaplanır", w="wide", nm=True)],
                       rows, group="g", nosort=True, search=False, note="Büyüme nominaldir. " + (pay_notu(r, f) if f else "")))
    out += _sinama(c, f, t, P, W[c.sym])
    out.append(_kol(c, P, kol, dunya, i, n))
    return [q for q in out if q]


def _sinama(c, f: Optional[wfin.Fin], t: str, P: Dict[str, dict], me: dict) -> List[Optional[dict]]:
    """Piotroski ve Altman; banka ve sigortada nedeniyle birlikte kendi ölçüleri."""
    if not f:
        return []
    if t != "XI_29":
        ks = [k for k, v in metrics.CAT.items() if v[1] in ("Banka", "Sigorta") and t in v[5] and me.get(k) is not None]
        rows = [{"n": U.cell(oran(k)[0], oran(k)[2]), "v": _hucre(k, me[k]), "med": _hucre(k, wfin.med(P, k)), "p": K.standing(P, list(P), c.sym, k) if K.sign(k) else None, "why": oran(k)[2]} for k in ks]
        return [U.note("Altman Z″ ve Piotroski F burada hesaplanmaz: " + ("bankada borçlanmak işin kendisidir" if t == "UFRS" else "sigortada yükümlülüğün çoğu teknik karşılıktır") + "; dönen varlık, stok ve brüt kâr kalemleri de bu tabloda yoktur. Sağlamlık başlığı bu yüzden puana girmez."),
                U.table("Bu tablo türünün kendi ölçüleri", [U.col("n", "Ölçü"), U.col("v", c.code, "n2"), U.col("med", "Kolun ortası", "n2", tip=ORTA), U.col("p", "Kolda yüzdelik", "bar", dec=0, tip="100 en iyi"), U.col("why", "Nasıl hesaplanır", w="wide")], rows, nosort=True, search=False, csv=False) if rows else None]
    from .sirket import _zone
    n, ts = wfin.fsteps(f)
    im = {True: U.cell("Geçti", c="good"), False: U.cell("Geçmedi", c="bad"), None: U.cell("Hesaplanamadı", "Gerekli kalem ya da yıl kaynakta yok", "mute")}
    a = U.table(f"Piotroski: {n} / 9" if n is not None else "Piotroski", [U.col("n", "Sınama"), U.col("ok", "Sonuç"), U.col("t", "Bir yıl önce → şimdi", w="wide")], [{"n": q[0], "ok": im[q[1]], "t": q[2]} for q in ts], nosort=True, search=False, csv=False,
                note=f"{yil(f.years[-1])} mali yılı ile bir öncesi. Dokuz sınamadan geçilen sayısı; 7 ve üstü güçlü, 3 ve altı zayıf sayılır." if ts else "", empty="Bir yıl önceki tablo kaynakta yok")
    z, zs = wfin.altman(f.ttm, f.last)
    if z is None:
        return [a]
    return [U.row(a, U.table(f"Altman Z″: {tr.fmt(z, 2)}, {_zone(z)[0]}", [U.col("n", "Parça"), U.col("x", "Oran", "n3"), U.col("w", "Katsayı", "n2"), U.col("c", "Katkısı", "chg", dec=2)], zs, nosort=True, search=False, csv=False, foot={"n": "Toplam", "c": z},
                             note="5,85 üstü güvenli, 4,35 altı riskli. Bilanço sağlamlığını tek sayıda toplar; iflas kestirimi değil, uyarı işaretidir."))]


def _kol(c, P: Dict[str, dict], kol: str, dunya: bool, i: Optional[int], n: int) -> Optional[dict]:
    """Koldaki sıralama: toplam puanı olanlar yeterliyse ona, değilse değeri en yakın şirketlere göre."""
    if n >= K.LEAST:
        ust = sorted((s for s in P if P[s].get("score") is not None), key=lambda s: -P[s]["score"])
        ss, ad_ = ust[:12] + ([c.sym] if c.sym not in ust[:12] else []), f"{kol}: {n} şirkette {i}." if i else f"{kol} sıralaması"
        nt = f"Toplam puanı hesaplanabilen {n} şirket; ötekilerde dört başlık dolmuyor."
    else:
        ust, ss = [], sorted(wfin.near(P, c.sym, 12) + [c.sym], key=lambda s: -(P[s].get("mcap") or 0))
        ad_, nt = "Değeri en yakın şirketlerin puanları", f"Toplam puan dört başlık ister; şu an {n} şirkette var."
    if len(ss) < 2:
        return None
    satir = [dict({a: P[s].get(a) for a in ("score", *market.SCORE, "fk", "y1", "mcap", "ctry")}, i=ust.index(s) + 1 if s in ust else None, code=U.link(s.partition(":")[2], s + " SKOR"), sym=s, name=tr.shorten(ad({"name": P[s]["name"], "code": s.partition(":")[2]}), 30), _s="hl" if s == c.sym else "") for s in ss]
    cols = ([U.col("i", "Sıra", "int")] if ust else []) + [U.col("code", "Kod", "sym"), U.col("name", "Şirket")] + ([U.col("ctry", "Borsa", nm=True, tip="Hissenin işlem gördüğü ülke")] if dunya else []) + ([U.col("score", "Toplam", "n0", heat="seq")] if n else [])
    cols += [U.col(k, market.SCORE[k][0], "n0", heat="seq") for k in market.SCORE if any(q.get(k) is not None for q in satir)] + [U.col("fk", "F/K", "x"), U.col("y1", "1 yıl", "pct", nm=True, tip="Kendi parasıyla, temettü hariç"), U.col("mcap", "Piyasa değeri" + (", $" if dunya else ""), "big", nm=True)]
    return U.table(ad_, cols, satir, id="kol", nosort=True, search=False, cmd="{sym} SKOR", note=nt)


# --- HP, COMP -------------------------------------------------------------------------------------------------------------------
def endeks(r: dict) -> Optional[Tuple[dict, str]]:
    """Hissenin borsasının ana endeksi ve kısa adı; geçmişi kaynakta yoksa S&P 500, o da yoksa None."""
    b = borsa.of(r)
    for s in dict.fromkeys((b.idx if b else "", "W:SPX")):
        i = inst.get(s) if s else None
        try:
            if i and len(bars.hist(s, ago(days=60))["d"]) > 5:
                return i, (i["name"].replace(b.country, "").strip() if b else "") or i["name"]
        except Slow:
            raise
        except (UserError, FetchError):
            continue
    return None


def ana(r: dict) -> Tuple[str, str]:
    """Kıyas endeksi: (sembol, kısa ad)."""
    e = endeks(r)
    return (e[0]["sym"], e[1]) if e else ("W:SPX", "S&P 500")


def kat(r: dict, h: Dict[str, list], adj: str) -> Dict[int, float]:
    """Gösterilen fiyatı temettü dahil seriye geçiren katsayılar, güne göre. adj: gösterilen fiyatın düzeltmesi (split | none | all)."""
    if adj == "all" or not h["d"]:
        return {}
    ham = yurtdisi.factors(r["id"], h["d"], h["c"], "none") if adj == "none" else None
    c = [x / k for x, k in zip(h["c"], ham)] if ham else h["c"]
    t = yurtdisi.factors(r["id"], h["d"], c, "all")
    return {d: (t[i] if t else 1.0) / (ham[i] if ham else 1.0) for i, d in enumerate(h["d"])} if t or ham else {}


def olaylar(r: dict, a: int, b: int) -> List[Tuple[int, str, str]]:
    """Dönemdeki temettü ve bölünmeler: (gün, tür harfi, metin)"""
    n = lambda x: (lambda s: s.rstrip("0").rstrip(",") if "," in s else s)(tr.fmt(x, 4))
    return [(d, "T", f"Temettü {n(v)} {sim(r['ccy'])}") if t == "T" else (d, "S", f"Bölünme: {_bol(v)}") for d, t, v in mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=? AND d BETWEEN ? AND ? ORDER BY d", r["id"], a, b) if t == "T" or 0 < v <= 100 and v != 1]


def kiyas_listesi(r: dict, n: int = 3) -> List[str]:
    """COMP'un hazır listesi: hisse, borsasının endeksi, S&P 500, işi ve değeri en yakın n şirket, kullanıcının ülkesinin endeksi, altın."""
    e = endeks(r)
    out = [r["sym"]] + ([e[0]["sym"]] if e else []) + ["W:SPX"]
    if not etf.is_fund(r):
        kol = wfin.kin(r, True)[2]
        t = wfin.form(r["meta"].get("ind"))
        out += [s for s in wfin.near(kol, r["sym"], n, "ebitdam" if t == "XI_29" else "roe")] if r["sym"] in kol else []
    u = evim.ev()
    return [s for s in dict.fromkeys(out + (["IDX:XU100", "CMD:GRAMALTIN"] if u.bist else [u.idx, "CMD:XAUUSD"])) if s and inst.get(s)]


# --- DCF ------------------------------------------------------------------------------------------------------------------------
SABIT = {"HKD": "dolara", "SAR": "dolara", "AED": "dolara", "QAR": "dolara", "DKK": "avroya"}          # kuru sabitlenmiş paralar, bağlı oldukları paranın faiziyle hesaplanır
YOK = "Boş hücre: o varsayımlarla özkaynağa değer kalmıyor."
paylar = deger.paylar


def _varsayim(rs: Sequence[Optional[Tuple[str, Optional[float], Optional[float], str]]]) -> dict:
    """rs: (ad, kullanılan, başlangıç değeri, nereden)"""
    return U.table("Varsayımlar ve nereden geldikleri", [U.col("n", "Varsayım"), U.col("v", "Kullanılan", "n2"), U.col("d", "Başlangıç", "n2", nm=True, tip="Ekranın kendiliğinden koyduğu değer"), U.col("w", "Başlangıç değeri nereden")],
                   [{"n": x[0], "v": x[1], "d": x[2], "w": x[3], "_s": "hl" if x[1] is not None and x[2] is not None and abs(x[1] - x[2]) > 0.0051 else ""} for x in rs if x], nosort=True, search=False, csv=False)


def _tahvil(c, ccy: str) -> Tuple[Optional[float], str]:
    """Risksiz faiz ve tahvilin adı; sabitlenmiş parada hangi paraya bağlı olduğu da yazar"""
    v, i = deger.faiz(c.r, ccy, c.quote)
    return (v, i["name"] + ("" if ccy not in SABIT else f" ({para(ccy)} avroya sabitlenmiş)" if SABIT[ccy] == "avroya" else f" ({para(ccy)} dolara sabitlenmiş)")) if i else (None, "")


def _ozdeger(m: deger.Model, ke: float, eq: float, a: int) -> list:
    """Köprünün son satırları: bilanço günündeki özkaynak değerinden bugüne"""
    k, n = m.kur, m.n
    ayni = abs(n * m.px / m.mcap - 1) < 0.02
    return [("Özkaynak değeri, bilanço günü", eq, "big", tr.day(a)), ("Bugüne taşıma", ((1 + ke / 100) ** m.yr - 1) * 100, "pct", "Bilanço gününden bugüne geçen sürenin özkaynak getirisi"), ("Sonradan ödenen temettü", -m.div * n / k, "big") if m.div else None,
            ("Özkaynak değeri, bugün", m.hisse(eq, ke) * n / k, "big"), ("Piyasa değeri", m.mcap / k, "big", "" if ayni else "DES'teki sayı: kaynağın verdiği piyasa değeri"),
            None if ayni else ("Fiyat × dolaşımdaki pay", n * m.px / k, "big", "Bir hissenin değeri bu pay sayısına bölünerek bulunur"), ("Pay sayısı", n, "big", "Bilançodaki dolaşımda olan pay" if m.own else "Piyasa değeri ÷ fiyat")]


def _payfarki(m: deger.Model, r: dict) -> str:
    """İki ekranda iki piyasa değeri görünen hissede (SAP) nedeni"""
    x = m.n * m.px
    if abs(x / m.mcap - 1) < 0.02:
        return ""
    s = sim(r["ccy"])
    return f"Piyasa değeri DES'te {tr.big(m.mcap)} {s}; burada dolaşımdaki paylarla {tr.big(x)} {s}. Kaynak, şirketin elinde tuttuğu payları da sayıyor." if x < m.mcap else f"Piyasa değeri DES'te {tr.big(m.mcap)} {s}; burada bilançodaki bütün paylarla {tr.big(x)} {s}. Kaynak, bir pay sınıfını saymıyor."


def _betafarki(b1: Optional[float], b: float, b0: Optional[float]) -> str:
    """DES'teki betayla buradaki aynı değilse nedeni"""
    return f"Beta burada {tr.fmt(b, 2)}, DES'te {tr.fmt(b1, 2)}: DES son bir yılın günlük hareketine bakar, bu hesap uzun dönemli betaya." if b1 is not None and b0 is not None and abs(b1 - b) >= 0.05 else ""


def dcf(c) -> list:
    r, q = c.r, c.quote()
    if etf.is_fund(r):
        raise NoData(f"{c.code} bir borsa yatırım fonudur; değerleme modeli şirketler içindir", f"Fiyat ve getiriler: `{c.sym} DES`")
    f = tablo(c, 9, True)
    assert f is not None
    me, px, ind = wfin.own(r), q["px"], r["meta"].get("ind") or ""
    k, cc = wfin.fx(f.ccy, r["ccy"]), para(f.ccy)
    if not px or not me.get("mcap") or not k:
        raise NoData("Fiyat, piyasa değeri ya da kur yok; hisse başı değer hesaplanamıyor")
    c.sub = f"{cc}, enflasyon dahil (nominal)"
    t, i0 = c.opt("t", "", _hukum.GORUNUM, "model"), len(c.controls)
    rf0, kim = _tahvil(c, f.ccy)
    b0, bs = deger.beta(r, me)
    d_beta = deger._beta(b0)
    beta = c.num("beta", "Beta", d_beta, 0.1, 3, w=56)
    erp = c.num("erp", "Hisse primi, %", deger.PRIM, 0, 15, w=50)
    base = c.num("rf", "Risksiz faiz, %", None if rf0 is None else round(rf0, 2), -2, 60, w=56)
    if base is None:
        raise NoData(f"{cc} için 10 yıllık devlet tahvili faizi kaynakta yok", "Yukarıdaki “Risksiz faiz” kutusuna bu paranın 10 yıllık devlet faizini yaz; gerisi hesaplanır.")
    v = {"beta": beta, "erp": erp, "rf": base}
    m = deger.yabanci(r, f, me, px, v)
    d, ke, a = m.d, m.ke(v), f.day()
    b1 = me.get("beta")
    ortak = [("Risksiz faiz, %", base, None if rf0 is None else round(rf0, 2), kim or "Senin yazdığın"),
             ("Beta", beta, d_beta, f"Kaynakta {tr.fmt(b0, 2)}{' (' + bs + ')' if bs and bs != r['sym'] else ''}; uç betalar kalıcı olmadığı için 1'e üçte bir yaklaştırıldı" if b0 is not None else "Kaynakta yok, 1 alındı"),
             ("Hisse primi, %", erp, deger.PRIM, "Hisseden, devlet tahviline göre beklenen yıllık ek getiri; yaygın kabul 4–6")]
    if m.artik:
        return _artik(c, f, me, m, v, ortak, t, i0)
    v["g1"] = c.num("g1", "Satış büyümesi, %", d["g1"], -30, 60, w=56)
    v["gt"] = gt = c.num("gt", "Sonsuz büyüme, %", d["gt"], -5, 8, w=50)
    v["mg"] = mg = c.num("mg", "FAVÖK marjı, %", d["mg"], -50, 90, w=56)
    v["cx"] = cx = c.num("cx", "Yatırım / satış, %", d["cx"], 0, 80, w=56)
    v["wc"] = c.num("wc", "İşl. sermayesi / satış, %", d["wc"], -80, 120, w=56)
    v["tx"] = c.num("tx", "Vergi, %", d["tx"], 0, 90, w=46)
    d_w = m.wacc(v)
    v["w"] = w = c.num("w", "WACC, %", d_w, 1, 60, w=50)
    if w <= gt + 0.5:
        raise UserError("İskonto oranı (WACC) sonsuz büyümeden en az 0,5 puan büyük olmalı")
    da, g1, nd, ebitda, simdi, kd, wd = cx if m.da is None else m.da, v["g1"], m.nd, m.ebitda, m.marj, base + 1.5, m.wd
    kendi = _hukum.kutular(c, t, i0)
    uyar, uyarilar = _hukum.uyarici(c, t)
    pos = lambda x: x if x > 0 else None
    (ev, rows), val = m.akim(v), pos(m.deger(v))
    root, im = m.ima(v), m.ima_marj(v)
    ws, gs = [w - 2, w - 1, w, w + 1, w + 2], [gt - 1, gt - 0.5, gt, gt + 0.5, gt + 1]
    ms, g1s = [mg - 4, mg - 2, mg, mg + 2, mg + 4], _hukum.sutunlar(m, v, root) if t == "bekle" else [g1 - 4, g1 - 2, g1, g1 + 2, g1 + 4]
    sens = [[pos(m.deger(v, w=x, gt=y)) if x >= y + 0.5 else None for y in gs] for x in ws]
    sens2 = [[pos(m.deger(v, g1=y, mg=x)) for y in g1s] for x in ms]
    tvp = rows[-1]["pv"] / ev * 100 if ev > 0 and rows[-1]["pv"] > 0 else None
    P = lambda x: tr.pct(x, 1)
    if val is None:
        uyar("Bu varsayımlarla özkaynağa değer kalmıyor: " + ("firma nakit üretmiyor." if ev <= 0 else f"firma değeri ({tr.big(ev)}) net borcun ve azınlık payının altında.") + " Marjı, büyümeyi ya da yatırımı değiştirip dene; zarardaki ya da büyük yatırım yapan şirkette bu model anlamlı sonuç vermeyebilir.")
    elif not 0.25 < val / px < 4:
        uyar(f"Hesaplanan değer fiyatın {'dörtte birinden az' if val < px else tr.fmt(val / px, 0) + ' katı'}. Bu büyüklükte fark çoğunlukla varsayımların şirkete uymadığını gösterir: kullanılan FAVÖK marjı {P(mg)}, son 12 ayınki {P(simdi)}. Fiyatın ima ettiği büyüme ve marj daha çok şey söyler.")
    if ind == "Otomobil" and nd > 0.25 * m.mcap / k:
        uyar("Otomobil üreticisinin borcu, taşıt kredisi veren finans kolunun borcunu da içerir. Bu hem net borcu büyütür hem WACC'yi düşürür; sonucu kaba bir gösterge say.")
    elif ind.endswith("GYO") or ind == "Gayrimenkul geliştirme":
        uyar("Gayrimenkulde değer, arsa ve binaların piyasa değerindedir; muhasebedeki aşınma gerçek bir gider değildir. PD/DD ve temettü verimi daha sağlam ölçüdür.")
    elif ind == "Holding":
        uyar("Holdingin değeri büyük ölçüde iştiraklerinden gelir; birleştirilmiş nakit akımı bunu iyi yansıtmaz.")
    c.src("Hesaplandı", None)
    lo, hi, s, nd_ = px * 0.4, px * 1.6, sim(r["ccy"]), inst.decimals(r)
    big = lambda i, l, **kw: U.col(i, l, "big", **kw)
    isi2 = U.heat(f"Hisse değeri, {s}: FAVÖK marjı ve satış büyümesi", [P(x) for x in ms], [P(x) for x in g1s], sens2, f="px", dec=nd_, scale="dir", lo=lo, hi=hi, mid=px, note="Satır: FAVÖK marjı. Sütun: ilk 5 yılın büyümesi. Renk bugünkü fiyata göre. " + YOK)
    vars_ = _varsayim(ortak + [("Satış büyümesi, ilk 5 yıl, %", g1, d["g1"], (f"Son {m.ucn} yılın hızı (yılda {tr.pct(m.uc, 1, True)}{', en çok %25 sayıldı' if m.uc > 25 else ', en az −%10 sayıldı' if m.uc < -10 else ''}) ile risksiz faizin ortası" if m.uc is not None else "Geçmiş yok, risksiz faiz alındı")),
                               ("Sonsuz büyüme, %", gt, d["gt"], "Risksiz faizin yarısı, 0,5–3 arası; 6. yıldan başlayarak buraya inilir"), ("FAVÖK marjı, %", mg, d["mg"], f"Son {m.ny} mali yılın medyanı; son 12 ay {P(simdi)}"),
                               ("Yatırım / satış, %", cx, d["cx"], f"Son {m.ny} mali yılın medyanı; 10. yılda {P(da + gt * m.kf / 100)} olur"), ("İşletme sermayesi / satış, %", v["wc"], d["wc"], "Stok + alacak − ticari borç; satış arttıkça artışın bu kadarı kasadan çıkar"),
                               ("Vergi, %", v["tx"], d["tx"], "Vergi ÷ vergi öncesi kâr, son yılların medyanı" if m.vergi else "Geçmişten hesaplanamadı, 25 alındı"), ("Borç maliyeti, %", kd, kd, "Risksiz faiz + 1,5 puan"), ("Borcun payı, %", wd * 100, wd * 100, "Borç ÷ (borç + piyasa değeri), en çok 50"),
                               ("WACC, %", w, d_w, "Özkaynak ve borç maliyetinin ağırlıklı ortalaması")])
    if t == "bekle":
        return [_hukum.bekle(m, v)] + uyarilar + [
                _hukum.tek(c, kendi, [("Hesaplanan değer, " + s, val, "px"), ("Fiyat, " + s, px, "px"), ("Fiyata göre fark", (val / px - 1) * 100 if val else None, "pct"), ("Fiyatın ima ettiği FAVÖK marjı", im, "pc", f"Büyüme {P(g1)} iken fiyatı haklı çıkaran kalıcı marj; son 12 ay {P(simdi)}"), ("WACC", w, "pc", f"özkaynak {P(ke)}, borç payı {P(wd * 100)}"),
                                      ("İma edilen FD/FAVÖK", ev / ebitda if ebitda > 0 and ev > 0 else None, "x", f"şu an {tr.fmt(me.get('fd_favok'), 1)}x" if me.get("fd_favok") else "")], nd_, " ".join(x for x in (_payfarki(m, r), _betafarki(b1, beta, b0)) if x)),
                isi2, vars_]
    return [U.tiles([(f"Hesaplanan değer, {s}", val, "px", (val / px - 1) * 100, "pct", f"Hisse başı, {para(r['ccy'])}. Altta: fiyata göre fark") if val else (f"Hesaplanan değer, {s}", None, "px", "bu varsayımlarla değer çıkmıyor", "str"), (f"Fiyat, {s}", px, "px"),
                     ("Fiyatın ima ettiği büyüme", root, "pc", "ilk 5 yıl, yıllık, nominal", "str", "Öteki varsayımlar sabitken fiyatı haklı çıkaran satış büyümesi"), ("Fiyatın ima ettiği FAVÖK marjı", im, "pc", f"son 12 ay {P(simdi)}", "str", "Öteki varsayımlar sabitken fiyatı haklı çıkaran kalıcı marj"),
                     ("WACC", w, "pc", f"özkaynak {P(ke)}, borç payı {P(wd * 100)}", "str", "Ağırlıklı sermaye maliyeti: gelecekteki nakdi bugüne indirgemek için kullanılan yıllık oran"), ("İma edilen FD/FAVÖK", ev / ebitda if ebitda > 0 and ev > 0 else None, "x", f"şu an {tr.fmt(me.get('fd_favok'), 1)}x" if me.get("fd_favok") else None, "str")], dec=nd_),
            U.row(U.table(f"Nakit akımı projeksiyonu, {cc}", [U.col("y", "Dönem"), U.col("g", "Büyüme", "pct"), big("s", "Satış"), big("eb", "FAVÖK"), big("tax", "Vergi"), big("cx", "Yatırım"), big("wc", "İşl. serm."), big("fc", "Serbest nakit"), big("pv", "Bugünkü değer")], rows, id="nakit", nosort=True, search=False),
                  U.kv(f"Firma değerinden hisse değerine, {cc}", [("Firma değeri", ev, "big"), ("Net borç", nd, "big", "Kiralama borcu dahil"), ("Azınlık payı", m.share or None, "big", "Defter değeriyle"),
                                                                 (("Uzun vadeli yatırımlar", m.ekle, "big", "Defter değeriyle; geliri FAVÖK'ün içinde değil") if m.ekle else ("Uzun vadeli yatırımlar", None, "big", f"{tr.big(m.iv)}; geliri FAVÖK'ün içinde olduğu için ayrıca eklenmedi")) if m.iv else None]
                       + _ozdeger(m, ke, ev - nd - m.share + m.ekle, a) + [("10. yıldan sonrasının payı", tvp, "pc", "Firma değerinin sonsuz değerden gelen kısmı; yüksekse sonuç varsayımlara çok duyarlıdır"), ("Amortisman / satış", da, "pc"), ("Yatırım / satış, 10. yıl", da + gt * m.kf / 100, "pc", "Aşınma ve kalıcı büyümenin gerektirdiği yatırım")], cols=1, note=_payfarki(m, r) or None), w=(3, 1.2)),
            U.row(U.heat(f"Hisse değeri, {s}: WACC ve sonsuz büyüme", [P(x) for x in ws], [P(x) for x in gs], sens, f="px", dec=nd_, scale="dir", lo=lo, hi=hi, mid=px, note="Satır: WACC. Sütun: sonsuz büyüme. Renk bugünkü fiyata göre. " + YOK), isi2),
            vars_,
            U.note(" ".join(x for x in (birim(f, r), "Varsayılan değerler şirketin kendi geçmişinden gelir; geleceği bilmez. Kutuları değiştirip sonucun ne kadar oynadığına bak. BIST hisselerindeki DCF enflasyondan arındırılmış sayılarla çalışır: iki ekranın büyüme ve iskonto oranları doğrudan karşılaştırılmaz, fiyata göre farkları karşılaştırılabilir. Yatırım tavsiyesi değildir.") if x))]


def _artik(c, f: wfin.Fin, me: Dict[str, Any], m: deger.Model, v: Dict[str, float], ortak: list, t: str, i0: int) -> list:
    """Banka, sigorta ve öteki finans şirketleri: nominal artık kazanç modeli."""
    r, px, d, ke, eq, x0, P = c.r, m.px, m.d, m.ke(v), m.eq, m.son or 0.0, lambda x: tr.pct(x, 1)
    v["roe"] = roe = c.num("roe", "Bugünkü ROE, %", d["roe"], -40, 80, w=56)
    v["rt"] = rt = c.num("rt", "Normal ROE, %", d["rt"], -10, 60, w=56)
    v["ny"] = ny = c.num("ny", "Normalleşme, yıl", 3, 1, 10, w=46)
    v["po"] = po = c.num("po", "Dağıtım oranı, %", d["po"], 0, 100, w=50)
    kendi = _hukum.kutular(c, t, i0)
    uyar, uyarilar = _hukum.uyarici(c, t)
    pos = lambda x: x if x > 0 else None
    (oz, rows), val = m.akim(v), pos(m.deger(v))
    if val is None:
        uyar("Bu varsayımlarla özkaynağa değer kalmıyor: kârlılık, özkaynak maliyetinin çok altında.")
    imp = m.ima(v)
    ks, rs = [ke - 2, ke - 1, ke, ke + 1, ke + 2], _hukum.sutunlar(m, v, imp) if t == "bekle" else [rt - 6, rt - 3, rt, rt + 3, rt + 6]
    c.src("Hesaplandı", None)
    cc, s, nd_ = para(f.ccy), sim(r["ccy"]), inst.decimals(r)
    isi = U.heat(f"Hisse değeri, {s}: özkaynak maliyeti ve normal ROE", [P(x) for x in ks], [P(x) for x in rs], [[pos(m.deger(dict(v, rf=v["rf"] + x - ke), rt=y)) for y in rs] for x in ks], f="px", dec=nd_, scale="dir", lo=px * 0.4, hi=px * 1.6, mid=px, note="Satır: özkaynak maliyeti. Sütun: normalleşmiş ROE. " + YOK)
    vars_ = _varsayim(ortak + [("Bugünkü ROE, %", roe, d["roe"], "Son 12 ayın kârı ÷ ortalama özkaynak" + ("; −15 ile 40 arasında tutuldu" if not -15 <= x0 <= 40 else "")), ("Normal ROE, %", rt, d["rt"], "Özkaynak maliyetine eşit: uzun vadede ek değer üretilmediği varsayılır"),
                               ("Normalleşme, yıl", ny, 3, "ROE'nin bugünkünden normale gelme süresi"), ("Dağıtım oranı, %", po, d["po"], "Son mali yılda ödenen temettü ÷ net kâr" if m.po0 is not None else "Kaynakta yok, 30 alındı")])
    neden = U.note(" ".join(x for x in (birim(f, r), "Finans şirketinde borç hammaddedir, bu yüzden nakit akımı yerine artık kazanç modeli kullanılır: değer = özkaynak + gelecekteki (ROE − özkaynak maliyeti) × özkaynak akımlarının bugünkü değeri. 10. yıldan sonra ek değer eklenmez. Sayılar enflasyonu içerir. Yatırım tavsiyesi değildir.") if x))
    if t == "bekle":
        return [_hukum.bekle(m, v)] + uyarilar + [
                _hukum.tek(c, kendi, [("Hesaplanan değer, " + s, val, "px"), ("Fiyat, " + s, px, "px"), ("Fiyata göre fark", (val / px - 1) * 100 if val else None, "pct"), ("Son 12 ay ROE", x0, "pc"), ("Özkaynak maliyeti", ke, "pc", "Risksiz faiz + beta × hisse primi"), ("İma edilen PD/DD", oz / eq, "x", f"şu an {tr.fmt(me.get('pddd'), 2)}x" if me.get("pddd") else "")], nd_, _payfarki(m, r)),
                isi, vars_, neden]
    return [U.tiles([(f"Hesaplanan değer, {s}", val, "px", (val / px - 1) * 100, "pct", f"Hisse başı, {para(r['ccy'])}. Altta: fiyata göre fark") if val else (f"Hesaplanan değer, {s}", None, "px", "bu varsayımlarla değer çıkmıyor", "str"), (f"Fiyat, {s}", px, "px"),
                     ("Fiyatın ima ettiği normal ROE", imp, "pc", f"{tr.fmt(ny, 0)}. yıldan 10. yıla", "str", "Öteki varsayımlar sabitken bugünkü fiyatı haklı çıkaran özkaynak kârlılığı"), ("Özkaynak maliyeti", ke, "pc", None, "str", "Risksiz faiz + beta × hisse primi"),
                     ("Son 12 ay ROE", x0, "pc"), ("İma edilen PD/DD", oz / eq, "x", f"şu an {tr.fmt(me.get('pddd'), 2)}x" if me.get("pddd") else None, "str")], dec=nd_),
            U.row(U.table(f"Artık kazanç, {cc}", [U.col("y", "Dönem"), U.col("b", "Özkaynak", "big"), U.col("roe", "ROE", "pc"), U.col("e", "Kâr", "big"), U.col("ex", "Artık kazanç", "big", tip="(ROE − özkaynak maliyeti) × özkaynak"), U.col("pv", "Bugünkü değer", "big")], rows, id="artik", nosort=True, search=False), isi, w=(1, 1)),
            U.kv(f"Özkaynaktan hisse değerine, {cc}", [("Defterdeki özkaynak", eq, "big")] + _ozdeger(m, ke, oz, f.day()), cols=3, note=_payfarki(m, r) or None),
            vars_, neden]

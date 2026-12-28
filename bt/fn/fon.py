"""FON: yatırım, emeklilik ve borsa yatırım fonları. Sembolsüz tarayıcı, küme özetleri ve para girişi; sembolle fonun sayfası (FON türünün DES ayrıntısı da budur)."""
from __future__ import annotations

import datetime as dt
import re
from bisect import bisect_left
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import cal, tr
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, fund, inst, opt, reg, series, stats
from . import fn
from . import ui as U
from ._ortak import PERIODS, ago, detail, med
from .tahvil import P2, duz

SRC = "TEFAS"
# Gerçek kişinin bugün aldığı payda stopaj. 10041 (09.07.2025) ve 11107 (27.03.2026) sayılı kararlar; İş Portföy ve Ziraat Bankası duyurularından 25.12.2026'da doğrulandı
TASFIYE = (20260917, "SPK'nın fon tasfiye kararı", "KAP 1665136")          # 2026/60 sayılı bülten; esasları KAP duyurusunda
STOPAJ, STOPAJ_GUN = 17.5, "25.12.2026"
BENCH = (("BIST 100", "IDX:XU100", 2), ("Gram altın", "CMD:GRAMALTIN", 4), ("Dolar/TL", "FX:USDTRY", 5))
# Birikimli giriş grafiğinde kümelerin değişmez renkleri
RENK = {"Para Piyasası": 1, "Hisse Senedi": 2, "Serbest, döviz": 3, "Kıymetli Madenler": 4, "Serbest, kişiye özel": 5, "Serbest, TL": 6, "Katılım, para piyasası": 7}
GIRIS = "Net para girişi, TL"
GECIKME = "TEFAS fiyatı bir iş günü geriden gelir: bugünün fiyatı, dünkü piyasa kapanışıyla hesaplanmıştır. Endeks, altın ve kur aynı değerleme günlerinden alındı."


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", tr.fold(s)).strip("-")


def _tl(v: Optional[float]) -> Optional[float]:
    """Özetlerde bin TL tutulan küme toplamları → TL."""
    return None if v is None else v * 1000


def _oran(f: Optional[float], s: Optional[float], ad: str) -> Optional[str]:
    """Para girişinin büyüklüğe oranı; işareti asıl sayıda olduğu için burada yazılmaz."""
    return None if f is None or not s else f"{ad} %{tr.suf(tr.fmt(abs(f / s * 100), 2 if abs(f / s) < 0.1 else 0))}"


def inflation(a: int, b: int) -> Optional[float]:
    """İki gün arasında TÜFE değişimi, %."""
    try:
        f = series.cpi_daily()
        x, y = f(a), f(b)
        return (y / x - 1) * 100 if x and y else None
    except (FetchError, UserError, ValueError):
        return None


def _inflation(st: Dict[str, int], d: int) -> Dict[str, Optional[float]]:
    """Dönem başlarından d'ye TÜFE. Fiyat bir önceki iş gününün kapanışını taşıdığı için enflasyon da değerleme günleri arasındadır."""
    ks = list(st)
    v = fund.value_dates([st[k] for k in ks] + [d])
    return {k: inflation(x, v[-1]) for k, x in zip(ks, v)}


def real(r: Optional[float], p: Optional[float]) -> Optional[float]:
    return None if r is None or p is None else ((1 + r / 100) / (1 + p / 100) - 1) * 100


def tlref_index() -> Tuple[List[int], List[float]]:
    """TLREF'in her gün yeniden yatırıldığı birikim, başlangıç 100."""
    d, v = opt.tlref()
    out, x = [], 100.0
    for i, q in enumerate(d):
        if i:
            x *= 1 + v[i - 1] / 100 * (tr.to_date(q) - tr.to_date(d[i - 1])).days / 365
        out.append(x)
    return d, out


# --- genel görünüm --------------------------------------------------------------------------------------------
@fn("FON", "Fonlar", "Fon", opt=("FON", "ETF"), alias=("FONLAR", "TEFAS", "FUND"), topics=("eod",), refresh=900, ex="AFT FON",
    desc="Yatırım ve emeklilik fonları: tarayıcı, küme getirileri, para girişi ve çıkışı; kod yazılırsa fonun getirisi, riski, portföyü, yatırımcısı ve benzerleri")
def fon(c):
    """Net para girişi, pay sayısındaki günlük değişimin o günün fiyatıyla çarpımıdır; fonun kazancı bu sayıya girmez. Listeden düşen fonun parası çıkış sayılmaz, ayrıca gösterilir.
    Reel getiri TÜFE'ye göredir, yayımlanmamış ay son üç ayın hızıyla uzatılır. Şemsiye türü “Serbest” para piyasasından hisseye her şeyi içerdiği için fonlar adlarındaki ibarelere göre daha dar kümelere ayrıldı; sıralama bu kümelerin içindedir.
    Medyanlar ve sıralama bugün alınabilen fonlarındır. Kapanan, birleşen ve alım satımı duran fonlar dışarıdadır; küme medyanı bu yüzden gerçekte yaşanandan iyidir."""
    if c.r and c.r["kind"] == "ETF":                                    # borsa fonunun TEFAS'taki kodu başkadır: GLDTR → FGA
        x, k = c.code, next((k for k, f in ((fund.board() or {}).get("f") or {}).items() if f.get("etf") == c.code), "")
        if not k:
            raise NoData(f"{x} TEFAS listesinde bulunamadı", f"Ücret, para girişi ve fonun içindekiler oradan gelir. Fiyatı ve getirisi: `{x} DES`")
        c.r = None
        return one(c, k)
    if c.r:
        return one(c, c.code)
    M = fund.meta()
    if not M:
        raise NoData("Fon listesi henüz inmedi", "SRC ekranında “fon” işinin durumuna bakabilirsin.")
    k = tr.upper(c.args[0]).split(":")[-1] if len(c.args) == 1 else ""
    if k in M:                                                           # TEFAS'a kapalı fonların sembolü ilk açılışta oluşur
        return one(c, k)
    return board(c, M)


def board(c, M: Dict[str, dict]):
    B = fund.board()
    typ = c.opt("tur", "Tür", [("YAT", "Yatırım"), ("EMK", "Emeklilik"), ("BYF", "Borsa yatırım")], "YAT")
    word = " ".join(c.args).strip()
    F = B["f"] if B else {}
    if B:
        c.src(SRC, B["d"], "eod")
    else:
        c.src(SRC, None, "eod")
        c.warn("Fonların günlük büyüklükleri henüz inmedi; para girişi, yatırımcı ve portföy sütunları boş. İlk indirme arka planda birkaç dakika sürer.")
    grp: Dict[str, List[str]] = {}
    for k, m in M.items():
        if m["typ"] == typ and (not B or k in F):
            grp.setdefault(m["g"], []).append(k)
    opened = c.flag("acik", "Yalnız TEFAS'ta alınabilenler", typ == "YAT") if typ == "YAT" else False
    kume = c.opt("kume", "Küme", [("", "Hepsi")] + [(slug(g), g) for g in sorted(grp, key=tr.fold)], "")
    risk = c.opt("risk", "Risk", [("", "Hepsi"), ("1-2", "1–2 düşük"), ("3-4", "3–4 orta"), ("5-7", "5–7 yüksek")], "")
    least = c.opt("enaz", "En az büyüklük", [("", "yok"), ("50", "50 mn"), ("250", "250 mn"), ("1000", "1 mr"), ("10000", "10 mr")], "")
    view = c.opt("sutun", "Sütunlar", [("getiri", "Getiri"), ("para", "Para girişi ve yatırımcı")], "getiri") if B else "getiri"
    if word:
        c.sub = f"“{word}”"

    d = B["d"] if B else cal.today()
    st = fund.starts(d, B["days"] if B else [])
    infl = _inflation(st, d)
    ref = _bench_rets(d, st)
    out: List[Optional[dict]] = []
    halt = {k for k, x in F.items() if x.get("halt")}
    ok = lambda k: k not in halt and (not opened or M[k].get("open"))
    rate = lambda k, a, b: F.get(k, {}).get(a) if B and F.get(k, {}).get(a) is not None else M[k].get(b)
    y1 = lambda k: rate(k, "y1", "r1y")
    rank: Dict[str, float] = {}
    for ks in grp.values():
        pool = [v for v in (y1(k) for k in ks if ok(k)) if v is not None]
        for k in ks:
            v = y1(k)
            if v is not None and len(pool) >= 8:
                rank[k] = stats.rank_pct(v, pool)
    if B:
        out += _overview(B, typ, grp, infl, ref, ok, rate)
    out.append(_groups(B, M, typ, grp, infl, ref, ok, rate))
    at = 0 if word or kume or risk or least else len(out)                # arayan ve süzen listeyi görmek ister; genel görünüm altına iner

    # tarayıcı
    lo, hi = (int(x) for x in risk.split("-")) if risk else (0, 9)
    need = tr.fold(word).split()
    tops = fund.tops() if B else {}
    rows = []
    for g, ks in grp.items():
        if kume and slug(g) != kume:
            continue
        for k in ks:
            m, f = M[k], F.get(k, {})
            if k in halt and not word or opened and not m.get("open") or risk and not lo <= (m.get("risk") or -1) <= hi or least and (f.get("size") or 0) < float(least) * 1e6 or need and not all(x in tr.fold(k + " " + m["name"]) for x in need):
                continue
            q = {"k": U.cell(k, sym="FON:" + k, cmd=f"FON:{k} FON"), "n": _name(m, 44 if view == "para" else 36 if typ == "BYF" else 46) if k not in halt else U.cell(tr.shorten(short(m["name"]), 40) + " · alım satımı durmuş", m["name"], "warn"), "g": g, "r": m.get("risk"), "s": f.get("size"), "y1": y1(k), "u": m.get("fee")}
            if typ == "BYF":
                q.update(e=U.cell(f["etf"], sym="ETF:" + f["etf"], cmd=f"ETF:{f['etf']} DES") if f.get("etf") else None, pr=duz(f.get("prem")))
            if view == "getiri":
                q.update(m1=rate(k, "m1", "r1m"), m3=rate(k, "m3", "r3m"), yb=rate(k, "ytd", "ytd"), re=real(y1(k), infl["y1"]), y3=_yearly(m.get("r3y"), 3), y5=_yearly(m.get("r5y"), 5), p=rank.get(k))
            else:
                a, i0 = tops.get(k), f.get("im1")
                q.update(a=U.cell(f"{tr.shorten(a[0], 24)} %{tr.fmt(a[1], 0)}", a[0]) if a else None, f5=f.get("f5"), f=f.get("f21"), f3=f.get("f63"), fy=f.get("fy"), fp=_share(f), i=f.get("inv"), ic=(f["inv"] / i0 - 1) * 100 if i0 and f.get("inv") is not None else None)
            rows.append(q)
    rows.sort(key=lambda r: -(r["s"] or 0) if B else -(r["y1"] if r["y1"] is not None else -999))
    if not rows:
        out.insert(at, U.note("Bu süzgeçlere uyan fon yok. Süzgeçlerden birini gevşet" + (" ya da aranan sözcüğü sil." if word else "."), "warn"))
    gt = "Getiri, TL"
    G = [U.col("m1", "1 ay", "pct", top=gt), U.col("m3", "3 ay", "pct", top=gt, nm=True), U.col("yb", "Yılbaşı", "pct", top=gt, nm=True, tip="Yılbaşından beri"), U.col("y1", "1 yıl", "pct", heat=True, top=gt), U.col("re", "Reel 1 yıl", "pct", top=gt, nm=True, tip="Enflasyondan arındırılmış"), U.col("y3", "3 yıl ort.", "pct", top=gt, nm=True, tip="Yıllık ortalama: üç yılın getirisi, yıllık bileşik orana çevrilmiş"), U.col("y5", "5 yıl ort.", "pct", top=gt, nm=True, tip="Yıllık ortalama: beş yılın getirisi, yıllık bileşik orana çevrilmiş"),
         U.col("p", "Kümede yeri", "bar", dec=0, nm=True, tip="Bir yıllık getiriyle kendi kümesindeki yüzdelik sırası; 100 en iyi")]
    P = [U.col("a", "En büyük kalem", nm=True, tip="Portföyde payı en yüksek varlık türü"), U.col("f5", "1 hafta", "big", top=GIRIS, nm=True), U.col("f", "1 ay", "big", top=GIRIS), U.col("f3", "3 ay", "big", top=GIRIS, nm=True), U.col("fy", "1 yıl", "big", top=GIRIS, nm=True), U.col("fp", "1 ay ÷ büyüklük", "pct", heat=True, top=GIRIS, nm=True, tip="Bir aylık net giriş ÷ bir ay önceki büyüklük"), U.col("i", "Sayısı", "int", top="Yatırımcı", nm=True), U.col("ic", "1 ay", "pct", tip="Yatırımcı sayısında bir aylık değişim", top="Yatırımcı", nm=True), U.col("y1", "Getiri, 1 yıl", "pct")]
    cols = [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("e", "Borsada", "sym", nm=True, tip="Borsa İstanbul'daki kodu; payı buradan alınıp satılır") if typ == "BYF" else None, None if kume or view == "para" else U.col("g", "Küme", nm=True), U.col("r", "Risk", "int", nm=True, tip="1 en düşük, 7 en yüksek; fonun kendi bildirdiği değer") if view == "getiri" else None, U.col("s", "Büyüklük", "big", nm=True, tip="TL") if B else None, U.col("pr", "Fark", "pct", nm=True, tip="Borsa kapanışının, pay başına net varlık değerinden farkı. Artı: borsada değerinden pahalı") if typ == "BYF" else None] + (G if view == "getiri" else P) + [U.col("u", "Ücret", "n2", nm=True, tip="Yıllık yönetim ücreti, %. Getiriler bu ücret düşüldükten sonradır")]
    if rows:
        cols = _full(cols, rows, "r i ic u")
        out.insert(at, U.table("Fonlar", cols, rows, search=True, limit=30, note=("Getiriler borsa kapanışıyladır; net değerden sapma Fark sütununda. " if typ == "BYF" else "") + "Bir yıllık getirisi yüksek fon, ertesi yıl da yüksek olacak demek değildir; kümedeki yerinin yıldan yıla sürüp sürmediğine fonun sayfasından bak."))
    if B:
        out += _movers(M, F, grp, ok, kume)
        out.append(_managers(M, F, grp, rank, ok))
        out += _trouble(B, M, typ)
    out.append(U.note(U.doc(fon), title="Hesap nasıl yapılıyor?"))
    return out


def _full(cols: Sequence[Optional[dict]], rows: Sequence[dict], ids: str) -> List[dict]:
    """ids içindeki sütunlardan bütün satırlarda boş olanları düşürür; borsa yatırım fonunda ücret ve yatırımcı sayısı bildirilmiyor."""
    drop = {x for x in ids.split() if all(r.get(x) is None for r in rows)}
    return [q for q in cols if q and q["id"] not in drop]


KALIP = re.compile(r"^(.{1,45}?) (?:(?:(?:Hayat|Emeklilik)(?: ve)? )*(?:Hayat|Emeklilik) A\.Ş\.|ve Emeklilik A\.Ş\.|Portföy) ")          # kurucu adının kalıp sözü


def _name(m: dict, n: int) -> Any:
    """Telefonda kurucunun kalıp sözü yazılmaz, kendisi kalır: yalnız kurucusu farklı, adı aynı çok fon var."""
    a = short(m["name"])
    s = tr.shorten(a, n)
    return dil.HamSoz(U.cell(s, m["name"] if s != m["name"] else "", tel=KALIP.sub(r"\1 ", a)))


def _yearly(r: Optional[float], n: int) -> Optional[float]:
    """n yıllık birikimli getirinin yıllık bileşiği, %."""
    return ((1 + r / 100) ** (1 / n) - 1) * 100 if r is not None and r > -100 else None


def _share(f: dict) -> Optional[float]:
    """Bir aylık net girişin bir ay önceki büyüklüğe oranı, %."""
    return f["f21"] / f["sm1"] * 100 if f.get("f21") is not None and f.get("sm1") else None


def short(name: str) -> str:
    """Tabloda yer açmak için fon adındaki değişmez ekleri atar."""
    return re.sub(r"\s+((Emeklilik|Borsa) )?Yatırım Fonu$", "", re.sub(r"\s*\((Hisse Senedi Yoğun Fon|HSYF)\)", "", name or ""))


def _bench_rets(d: int, st: Dict[str, int]) -> Dict[str, Dict[str, Optional[float]]]:
    """Endeks, altın, dolar ve TLREF'in, fonların değerleme günleriyle hizalanmış dönem getirileri, %."""
    out = {}
    for n, x, y in _bench(min(st.values()) - 100):
        z = fund.value_day(x, y, d)
        out[n] = {k: (z / b - 1) * 100 if z and b else None for k, s in st.items() for b in [fund.value_day(x, y, s)]}
    return out


def _bench(start: int) -> List[Tuple[str, List[int], List[float]]]:
    out = []
    for n, s, _ in BENCH:
        try:
            h = bars.hist(s, start, adj="none", fresh=False)
            if h["d"]:
                out.append((n, h["d"], h["c"]))
        except (FetchError, UserError):
            pass
    d, v = tlref_index()
    if d:
        out.append(("TLREF", d, v))
    return out


def _overview(B: dict, typ: str, grp: Dict[str, List[str]], infl: dict, ref: dict, ok, rate) -> List[Optional[dict]]:
    days, y1 = B["days"], lambda k: rate(k, "y1", "r1y")
    shut = [x for x in B["closed"] if x[4].startswith(typ + "|")]
    G = {k.split("|", 1)[1]: v for k, v in B["g"].items() if k.startswith(typ + "|")}
    n = len(days)
    tot = lambda k: [sum(g[k][i] for g in G.values()) for i in range(n)]
    size, flow = tot("size"), tot("flow")
    inv = tot("inv") if all(g["inv"][-1] is not None for g in G.values()) else None
    f5, f21 = _tl(sum(flow[-5:])), _tl(sum(flow[-21:]))
    m1 = max(0, n - 22)
    big = max(G, key=lambda k: sum(G[k]["flow"][-21:]))
    low = min(G, key=lambda k: sum(G[k]["flow"][-21:]))

    def lead(g: str, z: int) -> str:
        k = max((k for k in grp.get(g, []) if B["f"].get(k, {}).get("f21")), key=lambda k: z * B["f"][k]["f21"], default=None)
        return f" En büyük payı {k}: {_money(B['f'][k]['f21'] / 1000)} TL, {tr.fmt(B['f'][k]['inv'] or 0, 0)} yatırımcı" if k else ""
    ys = [v for v in (y1(k) for ks in grp.values() for k in ks if ok(k)) if v is not None]
    held = [x["size"] for k, x in B["f"].items() if x.get("halt") and k in {q for ks in grp.values() for q in ks}]
    beat = 100 * sum(1 for v in ys if v > infl["y1"]) / len(ys) if ys and infl["y1"] is not None else None
    mm = med([rate(k, "m1", "r1m") for k in grp.get("Para Piyasası", []) if ok(k)])
    span = (tr.to_date(B["d"]) - tr.to_date(fund.starts(B["d"], days)["m1"])).days
    yr = lambda r: None if r is None else ((1 + r / 100) ** (365 / span) - 1) * 100
    hs = med([y1(k) for k in grp.get("Hisse Senedi", []) + (grp.get("Hisse Senedi Yoğun", []) if typ == "BYF" else []) if ok(k)])
    xu = ref.get("BIST 100", {}).get("y1")
    out: List[Optional[dict]] = [U.tiles([
        ("Toplam büyüklük", _tl(size[-1]), "big", (size[-1] / size[m1] - 1) * 100 if size[m1] else None, "pct", f"{fund.TYPES[typ]}, TL; TEFAS'a kapalı fonlar dahil. Alttaki sayı bir aylık değişim"),
        ("Giriş, 1 hafta", f5, "big", _oran(f5, _tl(size[max(0, n - 6)]), "toplamın"), "str", "Net para girişi (giren eksi çıkan), son 5 iş günü, TL. Alttaki oran bir hafta önceki büyüklüğe göre"),
        ("Giriş, 1 ay", f21, "big", _oran(f21, _tl(size[m1]), "toplamın"), "str", "Net para girişi (giren eksi çıkan), son 21 iş günü, TL. Alttaki oran bir ay önceki büyüklüğe göre"),
        ("En çok giriş", _money(sum(G[big]["flow"][-21:])), "str", big, "str", "Son bir ayda en çok para giren küme, TL." + lead(big, 1), f"FON tur={typ} kume={slug(big)}"),
        ("En çok çıkış", _money(sum(G[low]["flow"][-21:])), "str", low, "str", "Son bir ayda en çok para çıkan küme, TL." + lead(low, -1), f"FON tur={typ} kume={slug(low)}") if sum(G[low]["flow"][-21:]) < 0 else None,
        ("Yatırımcı", inv[-1], "big", (inv[-1] / inv[m1] - 1) * 100 if inv[m1] else None, "pct", "Fon başına yatırımcıların toplamı; iki fonu olan kişi iki kez sayılır. Alttaki sayı bir aylık değişim") if inv else None,
        ("Para piyasası", P2(yr(mm), 1), "str", f"TLREF {P2(yr(ref['TLREF']['m1']), 1)}" if ref.get("TLREF", {}).get("m1") is not None else None, "str", "Medyan fonun son bir aylık getirisinin yıllık bileşiği, ücret sonrası, stopaj öncesi. TLREF: bankaların gecelik borçlanma faizi, aynı hesapla", f"FON tur={typ} kume={slug('Para Piyasası')}") if mm is not None else None,
        ("Hisse fonu, 1 yıl", hs, "pct", f"BIST 100 {tr.pct(xu, 1, True)}" if xu is not None else None, "str", "Medyan hisse fonunun bir yıllık getirisi. Endekste temettü yoktur, fonda vardır", f"FON tur={typ} kume={slug('Hisse Senedi Yoğun' if typ == 'BYF' else 'Hisse Senedi')}") if hs is not None else None,
        ("Enflasyonu geçen", P2(beat, 0), "str", f"1 yıl TÜFE %{tr.fmt(infl['y1'], 1)}", "str", "Bir yıllık getirisi TÜFE'nin üstünde kalan fonların oranı") if beat is not None else None,
        ("Durmuş fonlar", len(held), "int", tr.big(sum(held)) + " TL", "str", "Yüzden çok yatırımcısı olup pay sayısı 21 iş günüdür hiç değişmeyen fonlar; listesi aşağıda. Kutuya basınca SPK'nın tasfiye kararının esasları açılır", TASFIYE[2]) if held else None],
        note="Renkli küçük sayılar bir aylık değişimdir." + (" Yatırımcı, fonların yatırımcı sayılarının toplamıdır: iki fonu olan iki kez sayılır." if inv else ""))]
    # birikimli giriş
    keep = [g for g in RENK if g in G] if typ == "YAT" else sorted(G, key=lambda g: -G[g]["size"][-1])[:7]
    free = [i for i in range(1, 9) if i not in {RENK.get(g) for g in keep}]
    ss = [U.series(g, days, _cum(G[g]["flow"]), color=RENK.get(g) or free.pop(0)) for g in keep]
    rest = [sum(G[g]["flow"][i] for g in G if g not in keep) for i in range(n)]
    if len(G) > len(keep):
        ss.append(U.series("Ötekiler", days, _cum(rest), color="mute", dash=1))
    A = B["a"].get(typ)
    out.append(U.row(U.line("Birikimli net para girişi, milyar TL", ss, f="n0", h=300, range=0, zero=True, marks=[(TASFIYE[0], TASFIYE[1], "hot")] if typ == "YAT" and days[0] < TASFIYE[0] else [], note=f"{tr.day(days[0])} gününden beri; fonların kazancı dahil değildir." + (f" Kesikli dikey çizgi: {TASFIYE[1]}, {tr.day(TASFIYE[0])}." if typ == "YAT" and days[0] < TASFIYE[0] else "") + (f" Bu sürede listeden düşen {len(shut)} fonun {tr.big(sum(x[2] for x in shut))} TL'si çıkış sayılmadı" + (f"; en büyükleri {shut[0][0]} ve {shut[1][0]}." if len(shut) > 1 else ".") if shut else "")),
                     U.bars("Fonların parası nerede, %", [tr.month(x // 100, True) for x in A["days"]], [{"name": k, "v": A["w"][i], "color": i + 1} for i, k in enumerate(fund.KIND)], f="n1", stack=True, h=300, note="Büyüklükle ağırlıklı; ay sonları ve son gün. Fon payları başka fonlara yatan paradır, iki kez sayılır.") if A and len(A["days"]) > 1 else None))
    return out


def _cum(v: Sequence[float]) -> List[float]:
    out, s = [], 0.0
    for x in v:
        s += x / 1e6
        out.append(round(s, 3))
    return out


def _money(v: float) -> str:
    """Bin TL → işaretli kısa yazım."""
    return ("+" if v > 0 else "−") + tr.big(abs(v) * 1000)


def _groups(B: Optional[dict], M: Dict[str, dict], typ: str, grp: Dict[str, List[str]], infl: dict, ref: dict, ok, rate) -> dict:
    F, rows = (B["f"] if B else {}), []
    G = {k.split("|", 1)[1]: v for k, v in B["g"].items() if k.startswith(typ + "|")} if B else {}
    total = sum(v["size"][-1] for v in G.values()) or 1
    for g, ks in grp.items():
        ks = [k for k in ks if ok(k)] or ks
        x = G.get(g)
        if not ks and not x:
            continue
        y = med([rate(k, "y1", "r1y") for k in ks])
        s = lambda a, w: _tl(sum(x[a][-w:])) if x else None
        i0 = x["inv"][-22] if x and len(x["inv"]) > 22 else None
        rows.append({"g": U.cell(g, cmd=f"FON tur={typ} kume={slug(g)}"), "n": x["n"][-1] if x else len(ks), "s": _tl(x["size"][-1]) if x else None, "sh": x["size"][-1] / total * 100 if x else None, "w1": med([F.get(k, {}).get("w1") for k in ks]), "m1": med([rate(k, "m1", "r1m") for k in ks]), "m3": med([rate(k, "m3", "r3m") for k in ks]), "y1": y, "re": real(y, infl["y1"]),
                     "f5": s("flow", 5), "f21": s("flow", 21), "f63": s("flow", 63), "fy": s("flow", 250) if x and len(x["flow"]) >= 245 else None, "fp": sum(x["flow"][-21:]) / x["size"][-22] * 100 if x and len(x["size"]) > 22 and x["size"][-22] else None, "i": x["inv"][-1] if x else None, "ic": (x["inv"][-1] / i0 - 1) * 100 if i0 else None, "u": med([M[k].get("fee") for k in ks])})
    rows.sort(key=lambda r: -(r["s"] or 0))
    foot = {"g": "Toplam", "n": sum(r["n"] for r in rows), "s": sum(r["s"] or 0 for r in rows), "f5": sum(r["f5"] or 0 for r in rows), "f21": sum(r["f21"] or 0 for r in rows), "f63": sum(r["f63"] or 0 for r in rows), "fy": sum(r["fy"] or 0 for r in rows) if any(r["fy"] is not None for r in rows) else None, "i": sum(r["i"] or 0 for r in rows) or None} if B else None
    G1 = "Getiri, medyan fon"
    cols = [U.col("g", "Küme"), U.col("n", "Fon", "int", nm=True, tip="TEFAS'a kapalı olanlar dahil; getiri medyanları yalnız alınabilen fonlardandır"), U.col("s", "Büyüklük", "big", nm=True, tip="TL; TEFAS'a kapalı fonlar dahil"), U.col("sh", "Payı", "pc", dec=1, nm=True, tip="Bütün kümelerin toplam büyüklüğü içinde"), U.col("w1", "1 hafta", "pct", top=G1, nm=True), U.col("m1", "1 ay", "pct", top=G1, nm=True), U.col("m3", "3 ay", "pct", top=G1, nm=True), U.col("y1", "1 yıl", "pct", top=G1), U.col("re", "1 yıl, reel", "pct", heat=True, top=G1, nm=True, tip="Enflasyondan arındırılmış"),
            U.col("f5", "1 hafta", "big", top=GIRIS, nm=True), U.col("f21", "1 ay", "big", top=GIRIS), U.col("f63", "3 ay", "big", top=GIRIS, nm=True), U.col("fy", "1 yıl", "big", top=GIRIS, nm=True), U.col("fp", "1 ay ÷ büyüklük", "pct", tip="Bir aylık net giriş ÷ bir ay önceki büyüklük", heat=True, top=GIRIS, nm=True), U.col("i", "Sayısı", "int", top="Yatırımcı", nm=True), U.col("ic", "1 ay", "pct", tip="Yatırımcı sayısında bir aylık değişim", top="Yatırımcı", nm=True), U.col("u", "Ücret", "n2", nm=True, tip="Medyan yıllık yönetim ücreti, %")]
    if not B:
        cols = [x for x in cols if x["id"] in ("g", "n", "m1", "m3", "y1", "re", "u")]
    cols = _full(cols, rows, "i ic u")
    b = " · ".join(f"{k} {tr.pct(v, 1, True)}" for k, v in [(k, v.get("y1")) for k, v in ref.items()] + [("TÜFE", infl["y1"])] if v is not None)
    return U.table("Kümeler", cols, rows, foot=foot, search=False, limit=40, note=f"Kıyas için bir yılda: {b}.")


def _movers(M: Dict[str, dict], F: Dict[str, dict], grp: Dict[str, List[str]], ok, kume: str) -> List[Optional[dict]]:
    ks = [k for g, q in grp.items() if not kume or slug(g) == kume for k in q if ok(k) and F[k].get("f21")]
    ks.sort(key=lambda k: -F[k]["f21"])
    cols = [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("f", "Net giriş", "big", tip="Giren eksi çıkan, son 21 iş günü, TL"), U.col("p", "÷ büyüklük", "pct", nm=True, tip="Net girişin, bir ay önceki büyüklüğe oranı"), U.col("r", "Getiri", "pct", tip="Son bir ay")]
    mk = lambda q: [{"k": U.cell(k, sym="FON:" + k, cmd=f"FON:{k} FON"), "n": _name(M[k], 44), "f": F[k]["f21"], "p": _share(F[k]), "r": F[k].get("m1")} for k in q]
    up, dn = [k for k in ks if F[k]["f21"] > 0][:12], [k for k in ks[::-1] if F[k]["f21"] < 0][:12]
    if len(ks) < 10:
        return []
    return [U.row(U.table("Son bir ayda en çok para giren", cols, mk(up), nosort=True, search=False), U.table("Son bir ayda en çok para çıkan", cols, mk(dn), nosort=True, search=False))]


def _managers(M: Dict[str, dict], F: Dict[str, dict], grp: Dict[str, List[str]], rank: Dict[str, float], ok) -> dict:
    by: Dict[str, List[str]] = {}
    for ks in grp.values():
        for k in ks:
            by.setdefault(fund.manager(M[k]["name"]), []).append(k)
    total = sum(F[k]["size"] for ks in by.values() for k in ks) or 1
    rows = []
    for n, ks in by.items():
        s, f = sum(F[k]["size"] for k in ks), sum(F[k].get("f21") or 0 for k in ks)
        r = [rank[k] for k in ks if k in rank and ok(k)]
        rows.append({"n": U.cell(n, cmd="FON " + n), "k": len(ks), "s": s, "p": s / total * 100, "f": f, "fp": f / (s - f) * 100 if s > f else None, "fy": sum(F[k].get("fy") or 0 for k in ks) if any(F[k].get("fy") is not None for k in ks) else None, "r": med(r) if len(r) >= 5 else U.cell(None, "Sıralanabilen beşten az fonu var"), "u": med([M[k].get("fee") for k in ks if ok(k)])})
    rows.sort(key=lambda r: -r["s"])
    return U.table("Kurucular", _full([U.col("n", "Portföy yönetim şirketi"), U.col("k", "Fon", "int", nm=True), U.col("s", "Büyüklük", "big", tip="TL"), U.col("p", "Payı", "pc", dec=1, nm=True, tip="Bütün şirketlerin toplam büyüklüğü içinde"), U.col("f", "1 ay", "big", top=GIRIS), U.col("fp", "1 ay ÷ büyüklük", "pct", top=GIRIS, nm=True, tip="Bir aylık net giriş ÷ bir ay önceki büyüklük"), U.col("fy", "1 yıl", "big", top=GIRIS, nm=True), U.col("r", "Fonlarının yeri", "bar", dec=0, nm=True, tip="Şirketin fonlarının kendi kümelerindeki bir yıllık yüzdelik sıralarının medyanı; 50 olağan, 100 en iyi"), U.col("u", "Medyan ücret", "n2", nm=True, tip="Yıllık yönetim ücreti, %")], rows, "u"), rows, search=True, limit=15)


def _kap(name: str) -> str:
    """Kurucunun KAP bildirimleri; fonların kendi bildirimleri de kurucu adına yayımlanır."""
    return f"KAP {tr.lower(fund.manager(name))} p=400 w=0"


def _trouble(B: dict, M: Dict[str, dict], typ: str) -> List[Optional[dict]]:
    """Alım satımı durmuş görünen fonlar ve listeden düşen büyük fonlar: neden bir sıralamada yoklar, nerede duruyorlar?"""
    F = B["f"]
    hs = sorted((k for k, x in F.items() if x.get("halt") and M.get(k, {}).get("typ") == typ), key=lambda k: -F[k]["size"])
    who = Counter(fund.manager(M[k]["name"]) for k in hs)
    near = sum(1 for k in hs if TASFIYE[0] <= F[k]["halt"] <= 20260930)
    a = U.table("Alım satımı durmuş görünen fonlar", [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("d", "Duruş", "date", tip="Pay sayısı bu günden beri hiç değişmedi: fona para girip çıkmadı"), U.col("s", "Büyüklük", "big", tip="TL"), U.col("i", "Yatırımcı", "int", nm=True), U.col("m", "3 ay", "pct", nm=True, tip="Fiyatın üç aylık değişimi"), U.col("c", "En sert gün", "pct", nm=True, tip="Son 13 ayda bir günde en büyük düşüş; tarihi ipucunda"), U.col("b", "", nm=True)],
                [{"k": U.cell(k, sym="FON:" + k, cmd=f"FON:{k} FON"), "n": _name(M[k], 36), "d": F[k]["halt"], "s": F[k]["size"], "i": F[k]["inv"], "m": F[k].get("m3"), "c": U.cell(F[k]["crash"], tr.day(F[k]["cd"])) if F[k].get("crash") else None, "b": U.cell("KAP", cmd=_kap(M[k]["name"]))} for k in hs], search=False, limit=12,
                note=f"Yüzden çok yatırımcısı olup pay sayısı 21 iş günüdür hiç değişmeyen fonlar: {', '.join(f'{k} {v}' for k, v in who.most_common(7))}." + (f" SPK 17 Eylül 2026'da bazı portföy şirketlerinin fonlarını tasfiyeye aldı; {near} fonun pay sayısı o günle ay sonu arasında sabitlendi." if near else "") + " Fiyatın bir günde sıfıra yaklaşması, paranın dağıtıldığını da varlığın silindiğini de gösterebilir; veri ikisini ayırmaz.") if hs else None
    xs = [x for x in B["closed"] if x[4].startswith(typ + "|")]
    b = U.table("Listeden düşen fonlar", [U.col("k", "Kod"), U.col("n", "Fon", nm=False), U.col("d", "Son gün", "date", tip="Fiyat bildirilen son gün"), U.col("s", "Büyüklük", "big", tip="Son günkü, TL"), U.col("i", "Yatırımcı", "int", nm=True)],
                [{"k": U.cell(k, cmd=f"FON:{k} FON") if k in M else k, "n": _name(M[k], 36) if k in M else k, "d": d, "s": s, "i": i} for k, d, s, i, _ in xs], search=False, limit=12, note=f"{tr.day(B['days'][0])} gününden beri. Vadesi dolan, birleşen ve tasfiyeye giren fonlar birlikte.") if xs else None
    return [U.row(a, b, w=(1.35, 1)) if a and b else a or b]


# --- tek fon ----------------------------------------------------------------------------------------------------
@detail("FON")
def _des(c):
    return one(c, c.code)


def one(c, code: str):
    M = fund.meta()
    m = M.get(code) or {"code": code, "name": fund.nice((c.r or {}).get("name") or code), "typ": "YAT", "cat": "", "g": "", "open": True, "fee": None}
    if not c.r:
        c.r = inst.ensure("FON", code, m["name"], grp=m["cat"] or m["g"], ccy="TRY", active=bool(m.get("open")))
        c.sym, c.code = c.r["sym"], code
    c.r = dict(c.r, name=m["name"])
    B = fund.board()
    f = (B["f"].get(code) if B else None) or {}
    c.topics = ["eod", "fin"]
    busy, why = fund.fill(code, m["typ"])
    h, T = bars.hist(c.sym, ago(years=5) - 100, fresh=False), fund.track(code)
    if not h["d"] and not T:                                             # günlük listede de yok: gösterecek bir şey olması için bu kez beklenir
        h = bars.hist(c.sym, ago(years=5) - 100)
    D, C = list(h["d"]), list(h["c"])
    if busy and not D:
        c.warn("Beş yıllık geçmiş ve fon kartı TEFAS'tan getiriliyor; bitince ekran kendiliğinden tamamlanır.")
    elif why and not D:
        c.warn(f"Uzun fiyat geçmişi alınamadı ({why}); son 13 ay gösteriliyor.")
    X = fund.exchange_track(code) if m["typ"] == "BYF" else []           # TEFAS'ın uzun geçmişi bu türde net değer değil, borsa kapanışıdır
    # TEFAS uzun geçmişte son günü geç verebilir; depodaki günler eklenir
    for x in X or ([] if D and m["typ"] == "BYF" else T):
        if not D or x[0] > D[-1]:
            D.append(x[0])
            C.append(x[1])
    if not D:
        raise NoData(f"{code} için fiyat yok", "Fon yeni kurulmuş ya da kapanmış olabilir. Bütün fonlar için yalnız `FON` yaz.")
    d, px = D[-1], C[-1]
    c.src(SRC, d, "eod")
    if B and (tr.to_date(B["d"]) - tr.to_date(d)).days > 12:
        c.warn(f"Bu fonun fiyatı {tr.day(d)} gününden beri yenilenmiyor; kapanmış ya da birleşmiş olabilir.")
    st = fund.starts(d, D)
    infl = _inflation(st, d)
    own = _rets(D, C, st)
    bench = _bench(D[0] - 100)
    F = B["f"] if B else {}
    peers = [k for k, x in M.items() if x["typ"] == m["typ"] and x["g"] == m["g"] and (x.get("open") or not m.get("open")) and (k == code or not (F.get(k) or {}).get("halt"))] if m["g"] else []
    pool = [v for v in ((F.get(k) or {}).get("y1") if B else M[k].get("r1y") for k in peers) if v is not None]
    rk = stats.rank_pct(own["y1"], pool) if own.get("y1") is not None and len(pool) >= 8 else None
    A = fund.allocs(code)
    I = fund.card(code)
    son = T[-1] if T else (0, None, None, None)                          # listeden düşen fonun son günü
    size, inv = f.get("size") or (I or {}).get("size") or (son[1] or 0) * (son[2] or 0) or None, f.get("inv") or (I or {}).get("investors") or son[3] or None
    day = (C[-1] / C[-2] - 1) * 100 if len(C) > 1 else None
    s0, i0 = f.get("sm1"), f.get("im1")
    top = max(A[-1][1].items(), key=lambda q: q[1]) if A else None
    c.sub = m["g"]
    fee = m.get("fee")
    fm = med([M[k].get("fee") for k in peers])
    out: List[Optional[dict]] = [U.tiles([
        ("Fiyat", px, "n4", day, "pct", f"{tr.day(d)}. " + GECIKME) if not X else
        ("Borsa kapanışı", px, "n2", day, "pct", f"{f.get('etf') or 'Borsa İstanbul'}, {tr.day(fund.value_dates([d])[0])} kapanışı", f"ETF:{f['etf']} DES" if f.get("etf") else ""),
        ("Net değer", T[-1][1], "n2", f"borsada {tr.pct(X[-1][2], 2, True)}", "str", "Pay başına net varlık değeri, aynı günün kapanışıyla. Alttaki sayı borsa fiyatının bundan farkı; artı: borsada değerinden pahalı") if X else None,
        ("Büyüklük", size, "big", (size / s0 - 1) * 100 if size and s0 else None, "pct", "TL. Alttaki sayı bir aylık değişim; hem kazanç hem para girişi dahildir") if size else None,
        ("Net giriş, 1 ay", f.get("f21"), "big", _oran(f.get("f21"), s0, "fonun"), "str", "Son 21 iş gününde giren eksi çıkan para, TL. Alttaki oran bir ay önceki büyüklüğe göre") if f.get("f21") is not None else None,
        ("Yatırımcı", inv, "int", (inv / i0 - 1) * 100 if inv and i0 else None, "pct", "Alttaki sayı bir aylık değişim") if inv is not None else None,
        ("1 yıl", own["y1"], "pct", f"reel {tr.pct(real(own['y1'], infl['y1']), 1, True)}" if infl["y1"] is not None else None, "str", "Yönetim ücreti düşülmüş, stopaj düşülmemiş. Alttaki sayı enflasyondan arındırılmış") if own.get("y1") is not None else None,
        ("Kümede yeri", rk, "n0", "yüzdelik, 100 en iyi", "str", f"{m['g']} kümesindeki {len(pool)} fon içinde, bir yıllık getiriyle yüzdelik sıra. Kaçıncı olduğu aşağıda, Getiri tablosunda", f"FON tur={m['typ']} kume={slug(m['g'])}") if rk is not None else None,
        ("En büyük kalem", f"%{tr.fmt(top[1], 0)}", "str", fund.ASSETS.get(top[0], ("Tanımlanamayan kalem", 7))[0], "str", f"{tr.day(A[-1][0])} dağılımına göre") if top else None,
        ("Yönetim ücreti", P2(fee), "str", f"kümede %{tr.fmt(fm, 2)}" if fm is not None else None, "str", "Yıllık; fiyata her gün yansır, ayrıca kesilmez. Alttaki sayı kümenin medyanı") if fee else None,
        ("Risk", m.get("risk"), "int", "1 düşük, 7 yüksek", "str", "Fonun kendi bildirdiği değer") if m.get("risk") else None],
        note="Renkli küçük sayılar: fiyatta günlük, ötekilerde bir aylık değişim." if s0 else "")]
    if f.get("halt"):
        c.warn(f"Pay sayısı {tr.day(f['halt'])} gününden beri hiç değişmedi: alım satımı durmuş görünüyor. Tasfiye kararı olabilir; kurucunun KAP bildirimlerine bak.")
    if f.get("crash"):
        c.warn(f"Fiyat {tr.day(f['cd'])} gününde bir günde %{tr.fmt(-f['crash'], 1)} düştü." + (" Bu kadar sert düşüş çoğu kez piyasa kaybı değil, paranın dağıtılması ya da varlığın silinmesidir; getiriler buna göre okunmalı." if f["crash"] < -90 else ""))
    out.append(U.row(_chart(B, m, D, C, bench), _returns(code, m, D, C, st, infl, own, peers, M, F, B, bench, T if X else ()), w=(1, 1.15)))
    # Tablolar solda, grafikler sağda alt alta; grafiklerin boyu tablolara uyar, yoksa üç satırlık dağılımın altı boş kalıyor
    part, trend = _portfolio(A)
    left, right = [t for t in (_years(D, C, bench), part, _risk(D, C, bench), _style(D, C)) if t], [g for g in (_dd(D, C, bench), trend) if g]
    for g in right:
        g["h"] = min(420, max(230, (23 * sum(len(t["rows"]) for t in left) + 65 * len(left)) // len(right) - 90))
    out.append(U.row(left, right, w=(1.2, 1)))
    from .tutan import holdings, similar, why_not
    h, hs = holdings(code), A[-1][1].get("hs", 0) if A else 0
    if h:
        out.append(U.row(h, similar(code), w=(1.5, 1)))
    elif hs >= 20:                                                       # hissesi az olan fonda dökümün olmaması bir eksik değildir
        out.append(U.note(why_not(code, m["typ"]), title="İçindeki hisseler:"))
    out += _flows(T, X)
    out.append(_similar(code, m, M, F, own, peers))
    out.append(_card(m, I, f.get("etf") or ""))
    out.append(U.note(GECIKME + " Geçmiş getiri geleceği göstermez; ücret ise her yıl kesindir.", title="Okurken."))
    return out


def _rets(D: Sequence[int], C: Sequence[float], st: Dict[str, int]) -> Dict[str, float]:
    f = bars.asof(list(D), list(C), 12)
    return {k: (C[-1] / b - 1) * 100 for k, s in st.items() for b in [f(s)] if b}


def _chart(B: Optional[dict], m: dict, D: List[int], C: List[float], bench) -> dict:
    a = bars.asof(D, C, 12)
    ss = [U.series(m["code"], *U.thin(D, C, 700), color=1)]
    g = B["g"].get(m["typ"] + "|" + m["g"]) if B else None
    days = [d for d in D]
    if g:
        k = next((i for i, d in enumerate(B["days"]) if a(d) and g["idx"][i]), None)
        if k is not None:
            z = a(B["days"][k]) / g["idx"][k]
            ss.append(U.series("Küme medyanı", B["days"][k:], [round(v * z, 6) if v else None for v in g["idx"][k:]], color=3))
    for n, x, y in bench:
        v = [fund.value_day(x, y, d) for d in days]
        i = next((i for i, q in enumerate(v) if q), None)
        if i is not None:
            z = C[i] / v[i]
            ss.append(U.series(n, *U.thin(days[i:], [round(q * z, 6) if q else None for q in v[i:]], 500), color={"TLREF": 7}.get(n) or next(q for w, _, q in BENCH if w == n), dash=1 if n == "TLREF" else 0))
    return U.line("Fiyat ve kıyaslar", ss, f="px", h=330, range=366, base=True, note="Çizgiler, seçtiğin aralığın başında 100'e eşitlenir. " + (f"Küme medyanı {tr.day(B['days'][0])} gününden başlar; bugün alınabilen fonlarındır, kapananlar içinde yoktur." if any(x["name"] == "Küme medyanı" for x in ss) else ""))


def _returns(code: str, m: dict, D, C, st, infl, own, peers, M, F, B, bench, nav=()) -> dict:
    ks = [k for k, _ in PERIODS]
    rows = [dict({"n": U.cell(code + (", borsa fiyatıyla" if nav else ", TL"), "Borsada alıp satanın getirisi" if nav else ""), "_s": "b"}, **own)]
    rows.append(dict({"n": U.cell("Reel", "TÜFE'den arındırılmış; yayımlanmamış ay son üç ayın hızıyla uzatılır"), "_s": "i1"}, **{k: real(own.get(k), infl.get(k)) for k in ks}))
    if nav:
        rows.append(dict({"n": U.cell("Net değerle", "Fonun varlıklarının getirisi; borsa fiyatının net değerden farkı açılıp kapandıkça yukarıdakinden ayrılır"), "_s": "i1"}, **_rets([x[0] for x in nav], [x[1] for x in nav], st)))
    usd = next(((x, y) for n, x, y in bench if n == "Dolar/TL"), None)
    if usd:
        z = fund.value_day(*usd, D[-1])
        rows.append(dict({"n": "Dolar olarak", "_s": "i1"}, **{k: ((1 + own[k] / 100) / (z / b) - 1) * 100 for k in ks if k in own and z for b in [fund.value_day(*usd, st[k])] if b}))
    t = stopaj(m)
    if t:
        rows.append(dict({"n": U.cell(f"Stopaj sonrası, %{tr.fmt(t, 1)}", "Gerçek kişi için, bugünkü oranla ve kazancın tamamı dönem sonunda alınmış gibi"), "_s": "i1"}, **{k: own[k] * (1 - t / 100) if own[k] > 0 else own[k] for k in ks if k in own}))
    if len(peers) >= 5:
        old = {"m1": "r1m", "m3": "r3m", "m6": "r6m", "ytd": "ytd", "y1": "r1y", "y3": "r3y", "y5": "r5y"}
        pool = {k: {q: v for q in peers for v in [(F.get(q) or {}).get(k) if B and k not in ("y3", "y5") else M[q].get(old.get(k, ""))] if v is not None} for k in ks}
        rows.append(dict({"n": U.cell("Küme medyanı", f"{m['g']}, {len(peers)} fon"), "_s": "b"}, **{k: med(list(v.values())) if len(v) >= 5 else None for k, v in pool.items()}))
        rows.append(dict({"n": U.cell("Kümedeki sırası", "En iyi 1"), "_s": "i1"}, **{k: U.cell(f"{1 + sum(1 for q, x in v.items() if q != code and x > own[k] + 1e-9)}/{len(set(v) | {code})}", f="str") for k, v in pool.items() if k in own and len(v) >= 5}))
    for n, x, y in bench:
        z = fund.value_day(x, y, D[-1])
        rows.append(dict({"n": U.cell(n, cmd={"BIST 100": "XU100 DES", "Gram altın": "GRAMALTIN DES", "Dolar/TL": "USDTRY DES"}.get(n, ""))}, **{k: (z / b - 1) * 100 for k in ks for b in [fund.value_day(x, y, st[k])] if b and z}))
    rows.append(dict({"n": "TÜFE"}, **{k: infl.get(k) for k in ks}))
    return U.table("Getiri", [U.col("n", "")] + [U.col(k, l, "pct", al="r", nm=k not in ("m1", "ytd", "y1") or None) for k, l in PERIODS], rows, nosort=True, search=False, note="3 ve 5 yıl birikimlidir. Kıyaslar fonun değerleme günleriyle hizalandı.")


def stopaj(m: dict) -> Optional[float]:
    """Gerçek kişinin bugün alacağı payda stopaj, %; sıfırsa 0, bilinmiyorsa (emeklilik) None."""
    if m["typ"] == "EMK":
        return None
    n = tr.fold(m["name"])
    if "hisse senedi yogun" in n:
        return 0.0 if m.get("open") or m["typ"] == "BYF" or m["cat"] != "Serbest" else STOPAJ
    return STOPAJ


def _years(D: List[int], C: List[float], bench) -> Optional[dict]:
    """Yılın ilk fiyatı önceki yılın son kapanışını taşır; yıl iki ilk fiyatın arasıdır, bu yıl bugüne dektir."""
    def first(y: int) -> Optional[int]:
        i = bisect_left(D, y * 10000 + 101)
        return i if i < len(D) and D[i] <= y * 10000 + 115 else None
    now, rows = D[-1] // 10000, []
    for y in range(now, D[0] // 10000 - 1, -1):
        i, j = first(y), len(D) - 1 if y == now else first(y + 1)
        if i is None or j is None or i >= j:
            continue
        g, p = (C[j] / C[i] - 1) * 100, inflation((y - 1) * 10000 + 1231, fund.value_dates([D[j]])[0] if y == now else y * 10000 + 1231)
        r = {"y": U.cell(str(y) + (", bugüne dek" if y == now else "")), "f": g, "p": p, "r": real(g, p)}
        for n, d_, v_ in bench:
            u, w = fund.value_day(d_, v_, D[i]), fund.value_day(d_, v_, D[j])
            r[n] = (w / u - 1) * 100 if u and w else None
        rows.append(r)
    if not rows:
        return None
    return U.table("Takvim yılları", [U.col("y", "Yıl"), U.col("f", "Fon", "pct"), U.col("r", "Reel", "pct", heat=True, tip="Enflasyondan arındırılmış"), U.col("p", "TÜFE", "pct", nm=True)] + [U.col(n, n, "pct", nm=n != "BIST 100" or None) for n, _, _ in bench], rows, nosort=True, search=False)


def _dd(D: List[int], C: List[float], bench) -> dict:
    v = stats.drawdown(C)
    ss = [U.series("Fon", *U.thin(D, v, 700), kind="area", color=1)]
    x = next(((d, y) for n, d, y in bench if n == "BIST 100"), None)
    if x:
        p = [(d, q) for d in D for q in [fund.value_day(*x, d)] if q]
        if len(p) > 10:
            ss.append(U.series("BIST 100", *U.thin([d for d, _ in p], stats.drawdown([q for _, q in p]), 600), color=2))
    w = stats.max_dd(D, C)
    n = f"En sert düşüş %{tr.fmt(-w['dd'], 1)}: {tr.day(w['peak'])} – {tr.day(w['low'])}" + (f"; {tr.day(w['rec'])} gününde toparladı." if w["rec"] else "; henüz toparlamadı.") if w and w["dd"] < -0.05 else "Fiyat bu dönemde zirvesinin altına inmedi."
    return U.line("Zirveden uzaklık, %", ss, f="n1", h=230, range=0, note=n)


def _portfolio(A: List[Tuple[int, Dict[str, float]]]) -> Tuple[Optional[dict], Optional[dict]]:
    """(son dağılım, seyri)"""
    if not A:
        return None, None
    d, w = A[-1]
    find = lambda n: next(((x, q) for x, q in reversed(A[:-1]) if abs((tr.to_date(d) - tr.to_date(x)).days - n) <= max(16, n * 0.09)), None)
    m1, y1 = find(30), find(365)
    ks = sorted({k for _, x in [(d, w)] + [z for z in (m1, y1) if z] for k in x}, key=lambda k: -w.get(k, 0))
    nm = lambda k: U.cell(fund.ASSETS.get(k, (f"Tanımlanamayan kalem ({k})", 7))[0], f"Kaynak bu kalemi adlandırmıyor (kod {k}); ad, kalemi taşıyan fonların türünden çıkarıldı" if k in fund.GUESSED else "")
    rows = [{"n": nm(k), "c": fund.KIND[fund.ASSETS.get(k, ("", 7))[1]], "v": w.get(k, 0.0), "m": w.get(k, 0.0) - m1[1].get(k, 0.0) if m1 else None, "y": w.get(k, 0.0) - y1[1].get(k, 0.0) if y1 else None} for k in ks]
    rows = [r for r in rows if any(abs(r[k] or 0) >= 0.05 for k in ("v", "m", "y"))] or rows
    t = U.table(f"Portföy, {tr.day(d)}", [U.col("n", "Kalem"), U.col("c", "Sınıf", nm=True), U.col("v", "Payı, %", "bar", dec=1), U.col("m", tr.day(m1[0], False), "chg", dec=1, top="Fark, puan", tip=f"{tr.day(m1[0])} dağılımına göre değişim") if m1 else None, U.col("y", tr.month(y1[0] // 100, True), "chg", dec=1, top="Fark, puan", nm=True, tip=f"{tr.day(y1[0])} dağılımına göre değişim") if y1 else None], rows, nosort=True, search=False, limit=14, note="Eksi pay borçlanmadır (repo)." if any(v < 0 for v in w.values()) else None)
    if len(A) < 3:
        return t, None
    cl = [fund.classes(x) for _, x in A]
    used = [i for i in range(len(fund.KIND)) if any(abs(x[i]) > 0.5 for x in cl)]
    return t, U.bars("Portföyün seyri, %", [tr.month(x // 100, True) for x, _ in A], [{"name": fund.KIND[i], "v": [round(x[i], 1) for x in cl], "color": i + 1} for i in used], f="n0", stack=True, h=280, note="Ay sonları ve son gün.")


def _flows(T: Sequence[tuple], X: Sequence[tuple] = ()) -> List[Optional[dict]]:
    if len(T) < 15:
        return []
    ds = [x[0] for x in T]
    fl = [None] + [fund.step(a[1], a[2], b[1], b[2])[0] for a, b in zip(T, T[1:])]
    wk: Dict[Tuple[int, int], List] = {}
    for d, v in zip(ds[1:], fl[1:]):
        q = wk.setdefault(tr.to_date(d).isocalendar()[:2], [d, 0.0])
        q[0], q[1] = d, q[1] + v
    s = [x[1] * x[2] for x in T]
    gain = s[-1] - s[0] - sum(fl[1:])
    unit, u = (1e9, "milyar") if max(s) >= 5e9 else (1e6, "milyon")
    wu, wn = (1e9, "milyar") if max(abs(q[1]) for q in wk.values()) >= 3e9 else (1e6, "milyon")
    note = f"{tr.day(ds[0])} gününden beri büyüklük {tr.big(s[-1] - s[0])} TL değişti: {tr.big(sum(fl[1:]))} net para girişi, {tr.big(gain)} kazanç."
    return [U.row(U.line(f"Büyüklük, {u} TL", [U.series("Büyüklük", ds, [x / unit for x in s], kind="area", color=1)], f="n2", h=190, range=0, zero=True, note=note, olc="yuzde"),
                  U.line(f"Haftalık net para girişi, {wn} TL", [U.series("Net giriş", [q[0] for q in wk.values()], [q[1] / wu for q in wk.values()], kind="hist", color="sign")], f="n1", h=190, range=0),
                  U.line("Borsa fiyatının net değerden farkı, %", [U.series("Fark", *_holes([x[0] for x in X], [round(x[2], 3) for x in X]), color=3)], f="n2", h=190, range=0, zero=True, note=_gap(X)) if X else
                  U.line("Yatırımcı sayısı", [U.series("Yatırımcı", ds, [x[3] for x in T], color=3)], f="int", h=190, range=0))]


def _holes(ds: Sequence[int], vs: Sequence[float]) -> Tuple[List[int], List[Optional[float]]]:
    """İki haftadan uzun boşlukta çizgi kesilir; düz çizgi veri varmış gibi gösterirdi."""
    D, V = [], []
    for d, v in zip(ds, vs):
        if D and (tr.to_date(d) - tr.to_date(D[-1])).days > 14:
            D.append(tr.ymd(tr.to_date(D[-1]) + dt.timedelta(days=1)))
            V.append(None)
        D.append(d)
        V.append(v)
    return D, V


def _gap(X: Sequence[tuple]) -> str:
    v = sorted(x[2] for x in X)
    hi = max(X, key=lambda x: x[2])
    return f"Medyanı {tr.pct(stats.median(v), 2, True)}, en yükseği {tr.pct(hi[2], 1, True)} ({tr.day(hi[0])}). Fark yüksekken alan, fon hiç değer yitirmese de farkın kapanması kadar kaybeder."


def _risk(D: List[int], C: List[float], bench) -> Optional[dict]:
    td, tv = next(((d, v) for n, d, v in bench if n == "TLREF"), ([], []))
    xu = next(((d, v) for n, d, v in bench if n == "BIST 100"), ([], []))
    cols, R = [], {}
    for k, l, y in (("a", "1 yıl", 1), ("b", "3 yıl", 3)):
        s = tr.ymd(stats.add_months(tr.to_date(D[-1]), -12 * y))
        i = next((i for i, d in enumerate(D) if d >= s), None)
        if i is None or len(D) - i < 60 or y == 3 and (tr.to_date(D[i]) - tr.to_date(s)).days > 20:
            continue
        d, v = D[i:], C[i:]
        f0, f1 = (fund.value_day(td, tv, d[0]), fund.value_day(td, tv, d[-1])) if td else (None, None)
        rf = stats.cagr(f0, f1, (tr.to_date(d[-1]) - tr.to_date(d[0])).days) if f0 and f1 else 0.0
        b = [fund.value_day(*xu, q) for q in d] if xu[0] else []
        R[k] = stats.risk(d, v, rf or 0.0, b if b and all(b) else None)
        cols.append((k, l))
        if k == "a" and b and all(b):                        # endeksin kendi günleriyle: fiyat bildirmediği haftalar olan fonda endeks bir günde %15 düşmüş görünürdü
            u, w = fund.value_dates([d[0], d[-1]])
            z = [(x, y) for x, y in zip(*xu) if u <= x <= w]
            R["x"] = stats.risk([x for x, _ in z], [y for _, y in z], rf or 0.0)
    if not cols:
        return None
    L = [("cagr", "Yıllık getiri", "pct", "Bileşik"), ("vol", "Oynaklık", "pc", "Günlük getirilerin yıllık standart sapması"), ("sharpe", "Sharpe", "n2", "TLREF'in üstündeki getiri ÷ oynaklık. Eksi: risk alınmış ama gecelik faizin altında kalınmış"), ("sortino", "Sortino", "n2", "Sharpe gibi; yalnız düşüş oynaklığıyla"), ("maxdd", "En sert düşüş", "pct", "Zirveden dibe"),
         ("beta", "BIST 100'e duyarlılık", "n2", "Endeks %1 oynayınca fon yüzde kaç oynuyor; fiyat gecikmesi düzeltilmiştir"), ("corr", "BIST 100 ile korelasyon", "n2", "1 birebir, 0 ilgisiz"), ("upcap", "Yükselişi yakalama", "pc", "Endeksin arttığı günlerde fonun ortalaması ÷ endeksin ortalaması"), ("dncap", "Düşüşü yakalama", "pc", "Endeksin düştüğü günlerde. Yükselişten küçük olması iyidir"),
         ("worst", "En kötü gün", "pct", ""), ("best", "En iyi gün", "pct", ""), ("up", "Artıda kapanan gün", "pc", "")]
    rows = [dict({"n": U.cell(n, t)}, **{k: U.cell(R[k].get(a), f=f) for k in R}) for a, n, f, t in L if any(R[k].get(a) is not None for k, _ in cols)]
    return U.table("Risk", [U.col("n", "Ölçü")] + [U.col(k, l, "n2", nm=k == "b" or None) for k, l in cols] + ([U.col("x", "BIST 100, 1 yıl", "n2")] if "x" in R else []), rows, nosort=True, search=False)


FACTORS = (("BIST 100", "IDX:XU100", "TL"), ("Dolar/TL", "FX:USDTRY", "TL"), ("Altın", "CMD:XAUUSD", "dolar"), ("Nasdaq 100", "W:NDX", "dolar"))


def _style(D: List[int], C: List[float]) -> Optional[dict]:
    """Haftalık getirilerin dört piyasaya regresyonu: fonun adı değil davranışı."""
    wk: Dict[Tuple[int, int], int] = {}
    for i, d in enumerate(D):
        if d >= D[-1] - 20000:
            wk[tr.to_date(d).isocalendar()[:2]] = i
    ix = list(wk.values())
    if len(ix) < 40:
        return None
    X = []
    for _, s, _ in FACTORS:
        try:
            h = bars.hist(s, D[ix[0]] - 100, adj="none", fresh=False)
        except (FetchError, UserError):
            return None
        X.append([fund.value_day(h["d"], h["c"], D[i]) for i in ix])
    y, xs = [], [[] for _ in FACTORS]
    for a, b in zip(range(len(ix)), range(1, len(ix))):
        if all(x[a] and x[b] for x in X):
            y.append(C[ix[b]] / C[ix[a]] - 1)
            for q, x in zip(xs, X):
                q.append(x[b] / x[a] - 1)
    r = reg.mols(y, xs) if len(y) >= 40 else None
    if not r:
        return None
    rows = [{"n": U.cell(n, f"{u} cinsinden haftalık getiri"), "b": b, "t": t, "s": "belirgin" if abs(t or 0) >= 2 else "belirsiz", "_s": None if abs(t or 0) >= 2 else "mute"} for (n, _, u), b, t in zip(FACTORS, r["b"], r["t"])]
    a = ((1 + r["a"]) ** 52 - 1) * 100
    rows.append({"n": U.cell("Piyasalardan bağımsız getiri", "Dört piyasa hiç oynamasa fonun yıllık getirisi; faiz geliri buradadır"), "b": U.cell(a, f="pct", c="" if abs(r["ta"] or 0) >= 2 else "mute"), "t": r["ta"], "s": "belirgin" if abs(r["ta"] or 0) >= 2 else "belirsiz", "_s": None if abs(r["ta"] or 0) >= 2 else "mute"})
    seen = [n for t, n in sorted(((abs(t or 0), n) for (n, _, _), b, t in zip(FACTORS, r["b"], r["t"]) if abs(t or 0) >= 2 and abs(b) >= 0.1), reverse=True)]
    note = f"Haftalık oynamanın %{tr.suf(tr.fmt(r['r2'] * 100, 0))} bu dört piyasayla açıklanıyor" + (f"; en çok {' ve '.join(seen[:2])}." if seen else "; fon bunlardan neredeyse bağımsız.") + f" Son {len(y)} hafta."
    return U.table("Neye göre oynuyor?", [U.col("n", "Piyasa"), U.col("b", "Duyarlılık", "n2", tip="Piyasa %1 oynayınca fonun yüzde kaç oynadığı, ötekiler sabitken"), U.col("t", "t", "n1", nm=True, tip="t değeri: duyarlılık ÷ standart hatası. 2'nin üstü: rastlantı olması zor"), U.col("s", "Sonuç", tip="Belirsiz: sıfırdan ayırt edilemiyor, rastlantı olabilir")], rows, nosort=True, search=False, note=note)


def _similar(code: str, m: dict, M: Dict[str, dict], F: Dict[str, dict], own: Dict[str, float], peers: Sequence[str]) -> Optional[dict]:
    if not F:
        return None
    pool = [k for k, x in M.items() if x["typ"] == m["typ"] and x.get("open") and (F.get(k) or {}).get("size", 0) > 2e7 and not F[k].get("halt")]
    s, how = fund.similar(code, pool)
    if not s:
        return None
    row = lambda k, v: {"k": U.cell(k, sym="FON:" + k, cmd=f"FON:{k} FON"), "n": _name(M[k], 56), "g": M[k]["g"], "v": v, "m3": F[k].get("m3"), "y1": F[k].get("y1"), "y3": _yearly(M[k].get("r3y"), 3), "u": M[k].get("fee"), "s": F[k].get("size"), "r": M[k].get("risk")}
    rows = ([dict(row(code, None), _s="hl", **{k: own[k] for k in ("m3", "y1") if k in own}, **({"y3": _yearly(own["y3"], 3)} if "y3" in own else {}))] if code in F else []) + [row(k, v) for k, v in s]
    return U.table("Benzer fonlar", [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("g", "Küme", nm=True), U.col("v", "Benzerlik", "bar", dec=0, nm=True, tip="Son 120 iş gününün günlük getirileri arasındaki korelasyon × 100" if how == "kor" else "İki portföyün örtüşen payı, %"), U.col("m3", "3 ay", "pct", nm=True), U.col("y1", "1 yıl", "pct"), U.col("y3", "3 yıl ort.", "pct", nm=True, tip="Yıllık ortalama: üç yılın getirisi, yıllık bileşik orana çevrilmiş"), U.col("u", "Ücret", "n2", tip="Yıllık yönetim ücreti, %"), U.col("s", "Büyüklük", "big", nm=True, tip="TL"), U.col("r", "Risk", "int", nm=True, tip="1 en düşük, 7 en yüksek; fonun kendi bildirdiği değer")], rows, nosort=False, search=False,
                   note=" ".join(x for x in ("" if how == "kor" else "Fiyatı düz ilerleyen fonlarda korelasyon anlamsızdır; benzerlik portföylerin örtüşmesinden ölçüldü.", _fees(m["g"], M, peers)) if x))


def _fees(g: str, M: Dict[str, dict], peers: Sequence[str]) -> str:
    """Kümede ucuz fon gerçekten daha çok kazandırmış mı? Üç yılı dolduran fon yetmiyorsa bir yıla bakar."""
    for col, lab in (("r3y", "üç"), ("r1y", "bir")):
        q = [(M[k]["fee"], M[k][col]) for k in peers if M[k].get("fee") is not None and M[k].get(col) is not None]
        e = fund.fee_effect(q)
        if e:
            c = tr.fmt(e[0], 2)
            return (f"{g} kümesinde son {lab} yılda " + (("ucuz" if e[0] < 0 else "pahalı") + " fonlar daha çok kazandırdı" if e[1] else "ücretle getiri arasında belirgin bir ilişki yok")) + f" (sıra korelasyonu {c}, {len(q)} fon; kapananlar sayılmaz)."
    return ""


def _card(m: dict, I: dict, etf: str = "") -> dict:
    t = stopaj(m)
    # Satışta para, alışta pay beklenir: satış valörü alıştan kısa olmaz. Kaynak iki alanı fon açısından adlandırıyor (AFT ve TTE'de alış 1, satış 2 iş günü)
    vs = sorted(int(v) for v in (I.get("buy_days"), I.get("sell_days")) if str(v).isdigit())
    when = lambda v: "aynı gün" if v == 0 else f"{v} iş günü sonra"
    fold = tr.fold(m["name"])
    tax = None if t is None else ("%0" if t == 0 else f"%{tr.fmt(t, 1)}")
    why = f"Gerçek kişinin bugün aldığı paydaki kazançtan. {STOPAJ_GUN} itibarıyla: genel oran %17,5; TEFAS'ta işlem gören hisse senedi yoğun fonda %0; portföyünün en az %51'i BIST hissesi olan fon bir yıldan uzun tutulursa %0. Şirketlerde oran farklıdır."
    url = I.get("kap")
    return U.kv("Künye", [("Ad", m["name"], "str"), ("Kurucu", fund.manager(m["name"]), "str", "Şirketin bütün fonları", "", "FON " + fund.manager(m["name"])), ("Kurucunun bildirimleri", U.cell("KAP", cmd=_kap(m["name"])), "str"), ("Tür", fund.TYPES.get(m["typ"], ""), "str"), ("Borsa kodu", U.cell(etf, cmd=f"ETF:{etf} DES"), "str") if etf else None, ("Şemsiye fon", m["cat"], "str") if m["cat"] else None, ("ISIN", I.get("isin"), "str") if I.get("isin") else None,
                          ("TEFAS'ta", "alınabilir" if m.get("open") else "işlem görmüyor", "str"), ("Alışta pay gelir", when(vs[0]), "str", "Alış valörü: emirden payların hesaba geçmesine dek") if len(vs) == 2 else None, ("Satışta para gelir", when(vs[1]), "str", "Satış valörü: emirden paranın hesaba geçmesine dek") if len(vs) == 2 else None,
                          ("İşlem saatleri", f"{I['open']}–{I['close']}", "str") if I.get("open") and I.get("close") else None, ("En az alış", I.get("min_buy"), "n0", "Pay") if I.get("min_buy") else None, ("Giriş komisyonu", I.get("entry_fee"), "str") if I.get("entry_fee") else None, ("Çıkış komisyonu", I.get("exit_fee"), "str") if I.get("exit_fee") else None,
                          ("Pazar payı", P2(I.get("share")), "str", "Kendi türündeki fonların toplamına oranı") if I.get("share") else None, ("Stopaj", tax, "str", why) if tax else None,
                          ("Faiz içeriği", I.get("interest"), "str") if I.get("interest") else None, ("KAP sayfası", U.cell("aç", url=url), "str") if url and str(url).startswith("http") else None], cols=3, note="Hisse senedi yoğun fonda, TEFAS'ta işlem gördüğü sürece gerçek kişiye stopaj yoktur." if "hisse senedi yogun" in fold and t == 0 else None)

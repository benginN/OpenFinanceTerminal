"""Sembolsüz DVD, ERN, SKOR ve SEKT, Borsa İstanbul dışında: seçilen borsanın ya da bütün dünyanın listeleri. Tek hissenin ekranları _yabanci.py'dedir; ortak sayılar aynı yerden gelir."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core import cal, tr
from ..core.errors import NoData
from ..model import borsa, inst, market, stats, wfin, yurtdisi
from . import _olaydefteri, _yabanci as yb
from . import ui as U
from ._ortak import med
from ._pazar import Pazar, artan, cap


YOK = "Sınıflanmamış"


def _satir(p: Pazar, k: str, x: dict) -> Dict[str, Any]:
    return {"code": U.link(p.code(k), p.sym(k)), "sym": p.sym(k), "name": p.name(k), "kisa": U.cell(tr.shorten(p.name(k), 30), p.name(k)), "ctry": x.get("ctry"), "sector": x.get("sector"), "mcap": cap(p, x) or x.get("mcap")}


def _bas(p: Pazar, sec: bool = True) -> List[Optional[dict]]:
    return [U.col("code", "Kod", "sym"), p.ad(), U.col("ctry", "Ülke", nm=True) if p.world else None, U.col("sector", "Sektör", nm=True) if sec else None]


def _yer(p: Pazar) -> str:
    return "Bütün dünya" if p.world else p.b.country


def _sekt(p: Pazar, s: str) -> str:
    return f"SEKT m={p.b.id} sec={s}" if s != YOK else ""


def _etiketler(p: Pazar, rows: List[dict]) -> Dict[str, str]:
    """Grafikte görünen kısa adlar, sembole göre; büyük olan önce."""
    ks = {r["sym"]: r["sym"] if p.world else r["sym"].partition(":")[2] for r in rows}
    ad = p.labels(ks.values())
    return {a: ad[k] for a, k in ks.items()}


def _say(n: int) -> str:
    return tr.fmt(n, 0)


def _oran(a: int, b: int) -> str:
    """Yüzde ekiyle: 12, 40 → %30'u. Küçük ama sıfır olmayan pay sıfır görünmez."""
    return "" if not b else "%1'den azı" if 0 < a / b < 0.01 else f"%{tr.suf(tr.fmt(99 if 0.99 < a / b < 1 else 100 * a / b, 0))}"


FON = re.compile(r"\bfund\b|closed.end|\btrust\b(?!,? (co\b|corp|company|bank))", re.I)               # Northern Trust Corp. banka, Blackrock Income Trust fon
IMTIYAZ = re.compile(r"imtiyazlı|preference share|preferred", re.I)


def fon(x: dict) -> bool:
    """Borsada hisse gibi işlem gören kapalı uçlu yatırım fonu: dağıttığı şey kâr değil portföyünün geliri ya da anaparasıdır."""
    return x.get("ind") == "Sermaye piyasası" and bool(FON.search(str(x.get("name") or "")))


def sirketler(p: Pazar, fonlar: bool = False) -> Dict[str, dict]:
    """Her şirket bir kez: imtiyazlı ve ikinci paylar aynı bilançonun yinelemesidir, sıralamayı ve medyanı bozar. Fonların bilançosu şirketinkiyle kıyaslanmaz."""
    return {k: x for k, x in p.sn.items() if not x.get("pay") and not IMTIYAZ.search(str(x.get("name") or "")) and (fonlar or not fon(x))}


# --- DVD ------------------------------------------------------------------------------------------------------------------------
ASIRI = 30                    # bu verimin üstü ya bir kerelik ödemedir ya da kaynağın hatası


def odeme(x: dict) -> Tuple[Optional[float], bool, str, str]:
    """(temettünün kâra oranı %, oran ölçü sayılır mı, dikkat edilecek şey, açıklaması). GYO'da ve yatırım fonunda oran ölçü değildir: ilkinde
    binaların amortismanı kârı düşük gösterir ama nakdi azaltmaz, ikincisinin kârı portföyünün değer değişimidir."""
    pr, gyo = x["dy"] * x["fk"] if x.get("fk") else None, "GYO" in str(x.get("ind") or "") or fon(x)
    if x["dy"] > ASIRI:
        return pr, not gyo, "olağan dışı", f"Verim %{ASIRI}'u aşıyor: bir kerelik ödeme, çökmüş fiyat ya da kaynağın hatası olabilir"
    if not gyo and pr is None and ((x.get("ey") or 0) < 0 or (x.get("nm") or 0) < 0):
        return pr, True, "zararda", "Son 12 ayda zarar etti; temettü kârdan ödenmiyor"
    if not gyo and pr is not None and pr > 100:
        return pr, True, "kârını aşıyor", f"Yıllık temettü son 12 ayın kârının {tr.fmt(pr / 100, 1)} katı: bir kerelik ödeme olabilir ya da bu düzeyde sürmeyebilir"
    if (x.get("y1") or 0) < -40:
        return pr, not gyo, "fiyatı çöktü", f"Fiyat bir yılda {tr.pct(x['y1'], 0)} değişti; verim bu yüzden yüksek görünüyor, temettü henüz düşürülmemiş olabilir"
    return pr, not gyo, "", ""


def tutar(p: Pazar, k: str, x: dict) -> Optional[float]:
    """Açıklanan son ödeme, hissenin kendi parasıyla. Kaynak, Toronto'da ve New York'ta işlem gören şirketin tutarını iki yerde de aynı yazar (CIBC: 1,27).
    Hangi parayla olduğu yıllık temettüden anlaşılır: doğru parayla yılda 1, 2, 4 ya da 12 ödeme eder."""
    a, s = x.get("ex_a"), p.sym(k)
    abd = s.startswith("US:") and x.get("dup") and inst.need(s)["meta"].get("ctry") == "Canada"
    if not a or not (abd or s.rpartition(".")[2] in borsa.need("CA").yahoo):
        return a
    y, b = (x.get("dy") or 0) * (x.get("px") or 0) / 100, a * (wfin.fx(*(("CAD", "USD") if abd else ("USD", "CAD"))) or 0)
    uyar = lambda v: v and any(abs(y / v / n - 1) < 0.05 for n in (1, 2, 4, 12))
    return b if uyar(b) and not uyar(a) else a


def dvd(c, p: Pazar) -> list:
    """Verim kaynağındır: yıllık temettü ÷ son fiyat. CNBC'nin kapsamadığı borsada (Kore) yalnız ödeme geçmişi inmiş hisselerde vardır; oradaki öteki şirketlerin ödemediği söylenemez."""
    tek = sirketler(p, True)
    fs = {k for k, x in tek.items() if x.get("dy") and fon(x)}
    k = c.opt("k", "Göster", [("", "Şirketler"), ("kar", "Kârından ödeyenler")] + ([("fon", "Fonlar dahil")] if fs else []), "",
              tip="Kârından ödeyenler: temettüsü son 12 ay kârını aşmayan, zararda olmayan şirketler; GYO'larda bu oran ölçü olmadığından onlar girmez. Fonlar: borsada hisse gibi işlem gören kapalı uçlu yatırım fonları")
    kar, xs = k == "kar", {q: x for q, x in tek.items() if k == "fon" or q not in fs}
    artan(c)
    c.title, c.sub = "Temettü", c.sub or _yer(p)
    now, rows, kismi, yazan = cal.today(), [], not p.world and not p.b.cnbc, {b.id for b in borsa.every() if b.cnbc or b.id == "TR"}
    bilir = lambda x: x.get("dy") is not None or not kismi and x.get("m", p.b.id) in yazan
    for k, x in xs.items():
        if not x.get("dy") or x["dy"] <= 0:
            continue
        pr, ok, d, why = odeme(x)
        exa = tutar(p, k, x)
        rows.append(dict(_satir(p, k, x), dy=x["dy"], pr=U.cell(pr, "Yatırım fonunda ölçü değildir: kârı portföyünün değer değişimidir" if fon(x) else "Gayrimenkul ortaklığında ölçü değildir: binaların amortismanı kârı düşük gösterir, nakdi azaltmaz", "mute") if pr is not None and not ok else U.cell(pr, why, "warn") if pr is not None and pr > 100 else pr,
                         d=U.cell(d, why, "warn") if d else None, ex=x.get("ex_d"), exa=exa, exy=exa / x["px"] * 100 if exa and x.get("px") else None, fk=x.get("fk"), y1=x.get("y1"), _pr=pr, _ok=ok, _d=d))
    if not rows:
        return [U.note(f"{_yer(p)}: bu evrende temettü verimi bilinen hisse yok. " + ("" if p.world or p.b.cnbc else "Bu borsanın fiyatları Yahoo'dan geliyor, o da toplu listede temettüyü yazmıyor. ") + "Tek hissenin ödeme geçmişi kendi sayfasında: örnek `KO DVD`.", "warn")]
    nb, n5, asan = sum(map(bilir, xs.values())), sum(r["dy"] > 5 for r in rows), sum(1 for r in rows if r["_ok"] and (r["_pr"] or 0) > 100)
    top = sum(cap(p, x) * x["dy"] / 100 for x in xs.values() if x.get("dy") and x["dy"] <= ASIRI and cap(p, x))                # type: ignore[operator]
    out: List[Optional[dict]] = [U.tiles([
        ("Verimi bilinen", len(rows), "int", f"{_say(len(xs))} şirketten", "str") if kismi else ("Temettü veren", len(rows), "int", f"{_say(nb)} şirketin {_oran(len(rows), nb)}", "str", "Aynı şirketin imtiyazlı ve ikinci payları ayrıca sayılmaz"
                                                                                                 + (". Kaynağı verim yazmayan borsaların (Güney Kore, Endonezya, Suudi Arabistan…) şirketleri sayıma girmez" if nb < len(xs) else "")),
        ("Medyan verim", med(r["dy"] for r in rows), "pc", "ödeyenlerin", "str") if not kismi or len(rows) > 4 else None,
        *(() if kismi else (
            ("Toplu verim", yurtdisi.div_yield([x for x in p.sn.values() if bilir(x)], True), "pc", "ödemeyenler dahil", "str", "Bu evrendeki şirketlerin toplam temettüsü ÷ toplam değeri"), ("%5'in üstünde", n5, "int", "şirket", "str"),
            ("Kârını aşan", asan, "int", f"ödeyenlerin {_oran(asan, len(rows))}", "str", "Yıllık temettüsü son 12 ay kârından büyük olanlar; gayrimenkul ortaklıkları sayılmaz"), (f"Yıllık temettü, {p.ccy}", top or None, "big", "bu evrenin toplamı", "str")))])]
    by: Dict[str, List[float]] = {}
    for r in rows:
        by.setdefault(r["sector"] or YOK, []).append(r["dy"])
    ss = sorted(((s, med(v) or 0, len(v)) for s, v in by.items() if len(v) > 2), key=lambda t: -t[1])
    pts = sorted((r for r in rows if r["_ok"] and r["_pr"] is not None and r["_pr"] <= 200 and r["dy"] <= 20 and r["mcap"]), key=lambda r: -r["mcap"])
    kes, pts = "En değerli 150 şirket. " if len(pts) > 150 else "", pts[:150]
    ad = _etiketler(p, pts[:30])
    out.append(U.row(U.bars("Sektöre göre medyan verim", [f"{s} ({n})" for s, _, n in ss], [{"name": "Verim", "v": [v for _, v, _ in ss], "color": 1}], f="pc", horiz=True, h=max(200, 26 * len(ss)), cmds=[_sekt(p, s) for s, _, _ in ss], note="Ayraçta ödeyen şirket sayısı.") if ss else None,
                     U.scatter("Verim ve kâra oranı", [{"x": r["_pr"], "y": r["dy"], "sym": r["sym"], "l": ad.get(r["sym"], ""), "n": f"{r['name']} · {tr.pct(r['dy'], 1)}"} for r in pts],
                               ("Temettünün son 12 ay kârına oranı", "pc", 100), ("Verim", "pc", med(r["dy"] for r in rows)), h=320, labels=True, fn="DVD", note=kes + "Dik çizginin sağında kazanılandan çok dağıtılıyor.") if len(pts) > 4 else None))
    gel, gec = sorted((r for r in rows if (r["ex"] or 0) >= now), key=lambda r: (r["ex"], -(r["mcap"] or 0))), sorted((r for r in rows if r["ex"] and r["ex"] < now), key=lambda r: (-r["ex"], -(r["mcap"] or 0)))[:40]
    for r in gel[:60] + gec:                                          # dünya listesinde her satırın parası başka
        r["exs"] = f"{tr.fmt(r['exa'], 4)} {p.px_ccy(r['sym'])}" if p.world and r["exa"] else None
    ec = [U.col("ex", "Hak düşümü", "date", al="l"), U.col("code", "Kod", "sym"), U.col("kisa", "Ad"), U.col("exs", "Hisse başı", al="r", tip="Brüt") if p.world else U.col("exa", "Hisse başı", "n4", tip="Brüt, hissenin kendi parasıyla"), U.col("exy", "Bu ödeme", "pc", dec=2, tip="Bu ödeme ÷ son fiyat"), U.col("dy", "Yıllık", "pc", dec=2, tip="Kaynağın yıllık verimi", nm=True)]
    if gel or gec:
        kw = dict(nosort=True, search=False, csv=False, cmd="{sym} DVD", limit=10)
        out.append(U.row(U.table("Yaklaşan hak düşümleri", ec, gel[:60], empty="Açıklanmış yakın tarih yok", note="Temettüyü almak için hisse bu günden önce alınmış olmalı.", **kw), U.table("Son hak düşümleri", ec, gec, empty="Kayıt yok", **kw)))
    liste = [r for r in rows if r["_ok"] and r["_pr"] is not None and r["_pr"] <= 100 and r["_d"] not in ("olağan dışı", "zararda")] if kar else rows
    for r in rows:
        for a in ("_pr", "_ok", "_d"):
            del r[a]
    if not p.world and not p.b.cnbc:
        out.insert(1, U.note(f"{p.b.country} fiyatlarının kaynağı temettü verimini yazmıyor. Verim yalnız ödeme geçmişi inmiş {len(rows)} şirkette biliniyor; bir hissenin `DVD` ekranı açıldıkça liste uzar.", "warn"))
    has = lambda a: any(r[a] is not None for r in rows)
    out.append(U.table("Verim sıralaması" + (", kârından ödeyenler" if kar else ""), _bas(p) + [U.col("dy", "Verim", "pc", dec=2, tip="Kaynağın yıllık temettüsü ÷ son fiyat" if p.world or p.b.cnbc else "Son 12 ayda ödenen ÷ son fiyat"), U.col("pr", "Kâra oranı", "pc", dec=0, tip="Yıllık temettü ÷ son 12 ay hisse başı kâr. 100'ün üstü: kazandığından çok dağıtıyor"),
                       U.col("d", "Dikkat", nm=p.sayi, tip="Verimin neden sürmeyebileceği") if has("d") else None, U.col("ex", "Son hak düşümü", "date", nm=True) if has("ex") else None, U.col("exa", "Hisse başı" + (", yerel" if p.world else ""), "n4", nm=True, tip="Açıklanan son ödeme, brüt, hissenin kendi parasıyla") if has("exa") else None,
                       U.col("fk", "F/K", "x", nm=True), U.col("y1", "1 yıl", "pct", nm=True), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=True)],
                       liste, sort=["dy", -1], cmd="{sym} DVD", limit=60, search=True, empty="Bu evrende kârından ödeyen hisse yok",
                       note=("Verim CNBC'nindir ve açıklanan son temettüyü bütün yıla yayar: değişken ödeyen şirkette (gemi, maden) hissenin kendi DVD ekranındaki son 12 ay veriminden çok farklı olabilir. " if p.world or p.b.cnbc else "") + "Tutarlar brüttür, yurt dışında kaynakta vergi kesilir."
                       + (" Avrupa şirketlerinin New York'taki kâğıdında kaynak son ödemeyi bazen şirketin kendi parasıyla yazar." if p.b.id == "US" else "")))
    return [x for x in out if x]


# --- ERN ------------------------------------------------------------------------------------------------------------------------
def ceyrek_no(d: int) -> int:
    """Dönem sonuna en yakın takvim çeyreğinin sıra numarası: ekim sonunda biten mali çeyrek eylül çeyreğiyle, kasımdaki aralıkla birlikte sayılır."""
    t = tr.to_date(d) - dt.timedelta(days=10)                         # 52 haftalık yılda dönem ayın ilk günlerinde de bitebilir
    return (t.year * 12 + t.month + 1) // 3


def ern(c, p: Pazar) -> list:
    artan(c)
    c.title, now, kur, xs = "Bilançolar", cal.today(), {}, sirketler(p)
    rows: List[dict] = []
    for k, x in xs.items():
        if not x.get("per"):
            continue
        a, b = x.get("ccy") or p.b.ccy, "USD" if p.world else p.b.ccy
        z = kur[a] if a in kur else kur.setdefault(a, 1.0 if a == b else wfin.fx(a, b))
        d, q = int(x["per"]), x.get("gq_rev") is not None or x.get("q_net") is not None
        g = lambda a: x.get(("gq_" if q else "g_") + a)
        t = lambda a: x[a] * z if q and z and x.get(a) is not None else None
        rows.append(dict(_satir(p, k, x), per=d, d=U.cell(yb.ceyrek(d), "Son çeyrek") if q else U.cell(yb.ceyrek(d) + ", yıl", "Kaynakta çeyreklik tablo yok: son mali yıl, önceki yıla göre"), rev=t("q_rev"), net=t("q_net"), net0=t("q_net0"), g_rev=g("rev"), g_eb=g("ebitda"), _n=g("net"), _q=q,
                         g_net=U.cell(None, "Geçen yılın aynı döneminde zarardaydı, şimdi kârda", "good") if q and (x.get("q_net0") or 0) < 0 < (x.get("q_net") or 0) else g("net")))
    say = [ceyrek_no(r["per"]) for r in rows if r["_q"]]
    son = max((q for q in set(say) if say.count(q) >= max(3, 0.05 * len(say))), default=0)
    new = [r for r in rows if r["_q"] and ceyrek_no(r["per"]) >= son]
    c.sub = c.sub or _yer(p)
    if rows:
        c.src("Yahoo", max(r["per"] for r in rows), "", "mali tablolar; tarih en yeni dönemin sonu")
    m, az = lambda k, rs=new: med(r[k] for r in rs), len(new) < 5                       # üç beş şirketin medyanı borsa hakkında bir şey söylemez
    up = [r["_n"] for r in new if r["_n"] is not None and not az]
    don = [(r["net0"], r["net"]) for r in new if r["net0"] is not None and r["net"] is not None]
    gel = sorted(((x["er_d"], -(cap(p, x) or x.get("mcap") or 0), k, x) for k, x in xs.items() if now <= (x.get("er_d") or 0) <= tr.ymd(tr.to_date(now) + dt.timedelta(days=75))), key=lambda t: t[:3])
    out: List[Optional[dict]] = [U.tiles([
        ("Tablosu elde olan", len(rows), "int", f"{_say(len(xs))} şirketin {_oran(len(rows), len(xs))}", "str", "Tablolar büyük şirketten küçüğe arka planda iner, yeni çeyrek açıklanınca yenilenir"),
        ("Satış, medyan", m("g_rev"), "pct", f"{_say(len(new))} şirket, son çeyrek", "str", "Geçen yılın aynı çeyreğine göre, şirketin kendi parasıyla, nominal") if not az else None, ("FAVÖK, medyan", m("g_eb"), "pct", "bankalar hariç", "str") if not az else None,
        ("Net kâr, medyan", med(up), "pct", "geçen yıl kârda olanlar", "str") if up else None, ("Kârını artıran", 100 * sum(v > 0 for v in up) / len(up), "pc", "geçen yıl kârda olanların", "str") if up else None,
        ("Zarardan kâra", sum(a < 0 < b for a, b in don), "int", f"kârdan zarara {sum(b < 0 < a for a, b in don)}", "str") if don and not az else None,
        ("Bu hafta açıklayacak", sum(1 for t in gel if (tr.to_date(t[0]) - tr.to_date(now)).days < 7), "int", f"30 günde {sum(1 for t in gel if (tr.to_date(t[0]) - tr.to_date(now)).days < 30)}", "str", "Önümüzdeki 7 gün, bugün dahil") if len(gel) > 9 else None])]
    if len(gel) > 9:
        bu = _olaydefteri.hafta(c, p, gel, _satir)
        out = bu[:1] + out + bu[1:]
        cr = [dict(_satir(p, k, x), d=x["er_d"], left=(tr.to_date(x["er_d"]) - tr.to_date(now)).days, w=U.cell(yb.SAAT.get(x.get("er_when") or "", "").strip(", ") or None, "New York saatiyle açılış 9.30, kapanış 16.00"), e="tahmini" if x.get("er_est") else "kesin", g_rev=x.get("gq_rev"), g_net=x.get("gq_net")) for _, _, k, x in gel]
        n: Dict[int, int] = {}
        for t in gel:
            n[t[0]] = n.get(t[0], 0) + 1
        ds = sorted(n)[:30]
        cols = [U.col("d", "Gün", "date", al="l"), U.col("left", "Kalan", "int", tip="Gün"), U.col("code", "Kod", "sym"), U.col("kisa", "Ad"), U.col("w", "Saat", nm=True), U.col("e", "Tarih", tip="Tahmini: şirket günü daha duyurmadı, kaynak geçen yıllara bakarak yazıyor", nm=True), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big")]
        out.append(U.row(U.table("Sıradaki bilançolar", cols, cr, sort=["d", 1], limit=12, search=True, csv=False, cmd="{sym} ERN", note="Takvim yalnız ABD'de işlem gören şirketleri kapsıyor; ötekilerin açıklama günlerini kaynaklar toplu vermiyor." if p.world else ""), U.bars("Güne göre açıklayacak şirket", [tr.day(d, False) for d in ds], [{"name": "Şirket", "v": [n[d] for d in ds], "color": 1}], f="int", h=300), w=(3, 2)))
    else:
        out.append(U.note(f"Bilanço takvimi yok: kaynaklarımız sıradaki açıklama günlerini toplu olarak yalnız ABD şirketleri için veriyor (`ERN ABD`). Aşağıda {'dünyada' if p.world else 'bu borsada'} son açıklanan sonuçlar var."))
    if not rows:
        return [x for x in out if x] + [U.note(f"{_yer(p)}: bu evrendeki şirketlerin mali tabloları daha inmedi. Tablolar büyük şirketten küçüğe arka planda iner; tek şirketinki kendi sayfası açılınca hemen gelir.", "warn")]
    by: Dict[str, List[dict]] = {}
    for r in new:
        by.setdefault(r["sector"] or YOK, []).append(r)
    sr = [{"s": s, "n": len(v), "rev": m("g_rev", v), "eb": m("g_eb", v), "net": med(r["_n"] for r in v), "up": 100 * sum(1 for r in v if (r["_n"] or 0) > 0) / len([r for r in v if r["_n"] is not None]) if any(r["_n"] is not None for r in v) else None, "_cmd": _sekt(p, s)} for s, v in by.items() if len(v) > 2]
    if sr:
        out.append(U.table("Sektörler, son çeyrek", [U.col("s", "Sektör"), U.col("n", "Şirket", "int"), U.col("rev", "Satış", "pct", tip="Medyan"), U.col("eb", "FAVÖK", "pct", tip="Medyan"), U.col("net", "Net kâr", "pct", tip="Medyan"), U.col("up", "Kârını artıran", "pc", dec=0, nm=True)], sr, sort=["rev", -1], search=False, csv=False))
    kc = [U.col("code", "Kod", "sym"), U.col("kisa", "Ad"), U.col("g_rev", "Satış", "pct"), U.col("g_net", "Net kâr", "pct")]
    hiz = sorted((r for r in new if r["g_rev"] is not None), key=lambda r: -r["g_rev"])
    kw = dict(nosort=True, search=False, csv=False, cmd="{sym} ERN")
    if len(hiz) >= 16:
        out.append(U.row(U.table("Satışı en hızlı büyüyenler", kc, [r for r in hiz[:8] if r["g_rev"] > 0], empty="Satışı artan yok", **kw), U.table("Satışı en çok düşenler", kc, [r for r in hiz[::-1][:8] if r["g_rev"] < 0], empty="Satışı düşen yok", **kw)))
    rows.sort(key=lambda r: (-ceyrek_no(r["per"]), -(r["mcap"] or 0)))
    for r in rows:
        r["m"] = r["net"] / r["rev"] * 100 if r["net"] is not None and (r["rev"] or 0) > 0 else None
        for a in ("_n", "_q", "net0"):
            del r[a]
    G = "Geçen yıla göre"
    out.append(U.table("Son açıklanan sonuçlar", [U.col("d", "Dönem", nm=p.sayi, tip="Dönemin bittiği ay; mali yılı takvimden farklı şirketler var")] + _bas(p) + [U.col("rev", f"Satış, {p.ccy}", "big", nm=True), U.col("net", f"Net kâr, {p.ccy}", "big", nm=True), U.col("m", "Net marj", "pc", nm=True), U.col("g_rev", "Satış", "pct", top=G), U.col("g_eb", "FAVÖK", "pct", top=G, nm=True),
                       U.col("g_net", "Net kâr", "pct", top=G, tip="−%100'ün altı kârdan zarara geçiştir; geçen yıl zarar edenlerde boş"), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=True)], rows, nosort=False, cmd="{sym} ERN", limit=40, search=True,
                       note="En yeni dönem ve en büyük şirket üstte. Değişimler geçen yılın aynı çeyreğine göre, şirketin raporladığı parayla ve nominaldir. ABD'ye bildirim veren şirkette fiyatın bilançoya tepkisi kendi `ERN` ekranındadır."))
    return [x for x in out if x]


# --- SKOR -----------------------------------------------------------------------------------------------------------------------
HAZIR = (("Düşük F/K, yüksek ROE", "fk>0 & fk<12 & roe>15"), ("Yüksek marjlı", "roe>20 & nm>15 & de<80"), ("Momentum", "rs3>10 & sma200>0 & hi52>-5"))


def skor(c, p: Pazar) -> list:
    """Her şirket dünyada kendi sanayi kolundaki yerine göre puanlanır (wfin.board); liste o puanları borsaya göre dizer."""
    B = wfin.board("" if p.world else p.b.id)
    A = ("score", *market.SCORE)
    ad = dict({"score": "Toplam"}, **{k: v[0] for k, v in market.SCORE.items()})
    xs = sirketler(p)
    P = {k: B[p.sym(k)] for k in xs if p.sym(k) in B}
    n = {a: sum(1 for x in P.values() if x.get(a) is not None) for a in A}
    var = [a for a in A if n[a] >= 5]
    c.title, c.sub = "Karne", c.sub or _yer(p)
    if not var:
        artan(c)
        return [U.note(f"{_yer(p)}: puanı hesaplanmış şirket yok. Puan için şirketin F/K, kârlılık ve fiyat geçmişi gerekir; bu borsada bunlar daha inmedi ya da kaynakta yok.", "warn")]
    yeter = n["score"] >= max(5, 0.15 * len(P))
    a = c.opt("k", "Sıra", [(x, ad[x]) for x in var], "score" if yeter else max(var, key=lambda x: (n[x], -A.index(x))))
    artan(c)
    c.src("Hesap", yurtdisi.world()[0] or None, "", "her şirket dünyada kendi sanayi kolundaki yerine göre")
    rows = [dict(_satir(p, k, p.sn[k]), ind=p.sn[k].get("ind"), kol=U.cell(f"{x['i']} / {x['n']}", f"{p.sn[k].get('ind')} kolunda toplam puanı olan {x['n']} şirket içinde") if x.get("i") else None, **{q: x.get(q) for q in A}, **{q: p.sn[k].get(q) for q in ("fk", "roe", "y1")}) for k, x in P.items()]
    rows.sort(key=lambda r: (r[a] is None, -(r[a] or 0), -(r["mcap"] or 0)))
    i = 0
    for r in rows:
        i += r[a] is not None
        r["i"] = i if r[a] is not None else None
    ust, tot = rows[0], n["score"]
    out: List[Optional[dict]] = [U.tiles([
        ("Puanlanan şirket", len(P), "int", f"{_say(len(xs))} şirketin {_oran(len(P), len(xs))}", "str", "Orta ve büyük şirketler puanlanır; yatırım fonları ve ikinci paylar girmez"), ("Toplam puanı olan", tot, "int", "en az dört başlık dolmalı", "str", "Başlıklar: " + ", ".join(v[0] for v in market.SCORE.values())),
        (f"En yüksek, {ad[a].lower()}", _etiketler(p, [ust])[ust["sym"]], "str", f"{tr.fmt(ust[a], 0)} puan", "str", ust["name"], f"{ust['sym']} SKOR")], note="100 en iyi, 50 kolun ortası: 80 puan, dünyada aynı işi yapan şirketlerin beşte dördünden iyi demektir. Puan bir sıralamadır, tavsiye değildir; BIST puanıyla karşılaştırılmaz.")]
    if tot < len(P) / 2:
        ulke = "dünya" if p.world else p.b.country
        parca: List[Any] = [f"Toplam puan şu an {_say(tot)} şirkette var. Büyüme ve Sağlamlık için şirketin ve kolundaki benzerlerinin mali tablosu gerekir; tablolar büyük şirketten küçüğe arka planda iniyor, geldikçe dolar. O zamana kadar başlık puanlarına ya da hazır taramalara bakılabilir: "]
        for j, (t, q) in enumerate(HAZIR):
            parca += [", " if j else "", {"cmd": f"EQS {ulke} {q}", "l": t}]
        out.append(U.note(parca + ["."]))
    big = sorted((r for r in rows if r["s_deger"] is not None and r["s_kalite"] is not None and r["mcap"]), key=lambda r: -r["mcap"])
    kes, big = "En değerli 160 şirket. " if len(big) > 160 else "", big[:160]
    kisa = _etiketler(p, big[:40])
    pts = [{"x": r["s_deger"], "y": r["s_kalite"], "l": kisa.get(r["sym"], ""), "sym": r["sym"], "n": f"{r['name']} · {r['ind']}"} for r in big]
    by: Dict[str, List[dict]] = {}
    for r in rows:
        by.setdefault(r["sector"] or YOK, []).append(r)
    heat = [U.col(k, v[0], "n0", heat="seq", nm=k != a) for k, v in market.SCORE.items() if k in var]
    sr = [dict({k: med(r[k] for r in v) for k in A}, s=s, n=len(v), _cmd=_sekt(p, s)) for s, v in by.items() if len(v) > 2]
    tc = [U.col("score", "Toplam", "n0", heat="seq")] if yeter or a == "score" else []
    out.append(U.row(U.scatter("Ucuzluk ve kalite", pts, ("Değer puanı", "n0", 50), ("Kalite puanı", "n0", 50), h=360, labels=True, fn="SKOR", note=kes + "Sağ üst: kolunda hem ucuz hem kaliteli. Sol üst: kaliteli ama pahalı.") if len(pts) > 4 else None,
                     U.table("Sektör medyanları", [U.col("s", "Sektör"), U.col("n", "Şirket", "int")] + tc + heat, sr, sort=[a, -1], search=False, csv=False, limit=16)))
    out.append(U.table(f"{ad[a]} sıralaması" if a != "score" else "Puan sıralaması", [U.col("i", "Sıra", "int"), U.col("code", "Kod", "sym"), p.ad(), U.col("ctry", "Ülke", nm=True) if p.world else None, U.col("ind", "Sanayi kolu", nm=True, tip="Puan bu koldaki şirketlerle kıyaslanarak hesaplanır")] + tc
                       + ([U.col("kol", "Kolunda", al="r", nm=True, tip="Toplam puana göre dünyadaki yeri: sıra / puanı olan şirket")] if tc else []) + heat + [U.col("fk", "F/K", "x", nm=True), U.col("roe", "ROE", "pc", nm=True), U.col("y1", "1 yıl", "pct", nm=True), U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=p.sayi)],
                       rows, nosort=False, cmd="{sym} SKOR", limit=100, search=True, note="Boş başlık: şirketin o ölçüleri ya da kolundaki yeterince benzerin tablosu daha gelmedi. Bankada ve sigortada Sağlamlık başlığı yoktur."))
    return [x for x in out if x]


# --- SEKT -----------------------------------------------------------------------------------------------------------------------
OLCU = ("fk", "fd_favok", "fs", "pddd", "roe", "gm", "ebitdam", "nm", "de", "g_rev", "g_net", "dy", "beta", "vol60", "m1", "ytd", "y1")


def sektor_sec(c, p: Pazar, secs: List[dict]) -> str:
    """Sektör denetimi: yazılan söz, hissenin kendi sektörü, yoksa borsanın en değerlisi. Sanayi kolunun adı da yazılabilir: SEKT ABD yazılım"""
    ss = [str(s["sector"]) for s in secs if s["sector"] != YOK]
    if not ss:
        raise NoData(f"{_yer(p)}: şirketlerin sektör bilgisi yok", "Sektörler şirket dizininden gelir; bu borsada kaynak yazmıyor.")
    t = tr.fold(str(c.p.get("sec") or " ".join(c.args)))
    want = next((v for k, v in yurtdisi.BIST_SEKTOR.items() if tr.fold(k) == t), "")          # borsa Türkiye'den buraya değişince Bankacılık Finans olur
    if c.p.get("sec") is None:
        if c.r:
            want = yurtdisi.gics(c.r["code"], c.r["sector"])[0] if c.r["kind"] == "EQ" else c.r["sector"] or ""
            if want not in ss:
                c.warn(f"{c.r['code']}: sektörü bilinmiyor; {ss[0]} gösteriliyor.")
        elif want in ss:
            c.args.clear()
        elif t:
            kol = {tr.fold(str(x["ind"])): str(x["sector"]) for x in p.sn.values() if x.get("ind") and x.get("sector")}
            hit = [s for f in (str.startswith, str.__contains__) for s in ss if f(tr.fold(s), t)] or [kol[i] for f in (str.startswith, str.__contains__) for i in sorted(kol) if f(i, t)]
            want = hit[0] if hit else ""
            if want:
                c.args.clear()
            else:
                c.warn(f"“{tr.shorten(' '.join(c.args), 40)}” diye bir sektör ya da sanayi kolu yok; {ss[0]} gösteriliyor.")
    return c.opt("sec", "Sektör", sorted(ss, key=tr.fold), want if want in ss else ss[0], kind="select")


def sekt(c, p: Pazar) -> list:
    secs = yurtdisi.sectors(p.sn)                                     # kutular borsanın sektör tablosundaki satırdır: MKT ile aynı sayı
    tam = p.world or yurtdisi.summary(p.b.id)["mcap"] is not None     # MKT'nin "kaynakta eksik" dediği borsa: ağırlıklı ortalama değeri bilinen birkaç şirketin olurdu
    if not tam:
        secs.sort(key=lambda s: -s["n"])
    sec = sektor_sec(c, p, secs)
    row, xs = next(s for s in secs if s["sector"] == sec), {k: x for k, x in p.sn.items() if x.get("sector") == sec}
    c.title, c.sub = "Sektör sayfası", f"{sec}, {_yer(p).lower() if p.world else p.b.country}"
    top = sorted((kv for kv in xs.items() if cap(p, kv[1])), key=lambda kv: -(cap(p, kv[1]) or 0))
    tot, whole = (row["mcap"] or 0, sum(cap(p, x) or 0 for x in p.sn.values())) if tam else (0, 0)
    g = (lambda k: (row[k], yurtdisi.grow(p.sn.values(), k))) if tam else lambda k: (_orta(xs.values(), k), _orta(p.sn.values(), k))
    fark = lambda t: t[0] - t[1] if None not in t else None
    kaz = [(cap(p, x), x["ey"]) for _, x in top if x.get("ey") is not None]
    net, bil = sum(a * b / 100 for a, b in kaz), sum(a for a, _ in kaz)                                  # type: ignore[operator, misc]
    bilen = lambda k: f"{_say(len(_bilinen(xs.values(), k)))} şirketin"
    G = {k: g(k) for k in ("pct", "m1", "ytd", "y1")}
    kim = "dünyanın" if p.world else "borsanın"
    mt, nasil = ("", f"Piyasa değeriyle ağırlıklı. Altta: {kim} bütün hisselerine göre fark") if tam else (", medyan", f"Sektörün ortadaki hissesi. Altta: {kim} ortadaki hissesine göre fark")
    carpan = [(n, row[k], f, bilen(k), "str") for n, k, f in (("Medyan F/K", "fk", "x"), ("Medyan FD/FAVÖK", "fd_favok", "x"), ("Medyan ROE", "roe", "pc")) if tam or _orta(xs.values(), k) is not None]
    if tam and net > 0 and bil > 0.5 * tot:
        carpan[0] = ("Toplam F/K", bil / net, "x", f"medyan {tr.fmt(row['fk'], 1)}" if row["fk"] else None, "str", f"Şirketlerin toplam değeri ÷ toplam son 12 ay kârı, zarar edenler dahil. Kârı bilinen {_say(len(kaz))} şirket")
    out: List[Optional[dict]] = [U.tiles([
        (("Bugün" if p.day == cal.today() else tr.day(p.day, False)) + mt, G["pct"][0], "pct", fark(G["pct"]), "pp", nasil, f"MOST m={p.b.id}"),
        *((n + mt, G[k][0], "pct", fark(G[k]), "pp", "Fiyat getirisi, temettü hariç. " + nasil) for k, n in (("m1", "1 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")) if G[k][0] is not None),
        *carpan, (f"Piyasa değeri, {p.ccy}", tot or None, "big", (f"{'dünyanın' if p.world else 'borsanın'} {_oran(tot, whole)}" if whole else None) if tam else "kaynakta eksik", "str"),
        ("Hisse", len(xs), "int", f"{_say(row['up'])} yükselen", "str")])]
    if not tam:
        out.append(U.note(f"{p.b.country}: şirketlerin piyasa değeri kaynakta eksik. Bu yüzden getiriler ağırlıklı ortalama değil, ortadaki (medyan) hissenindir; toplam değer ve pay yazılmıyor."))
    if not p.world and tam:
        d, lv, bn, own = yurtdisi.basket(p.b.id, xs)
        if len(d) > 40:
            nm = "En büyük şirketlerin ortalaması" if own else str((inst.get(p.b.idx) or {}).get("name") or "Endeks")
            out.append(U.row(U.line("Fiyat getirisi", [U.series(sec, d, lv, color=1), U.series(nm, d, bn, color="mute")], f="n1", base=True, range=366, h=230, note="Sektörün bir yıldır işlem gören şirketleri, piyasa değeriyle ağırlıklı. Borsadan çıkanlar içinde olmadığından geçmiş biraz iyimserdir."),
                             U.line("Borsaya göre güç", [U.series(f"{sec} ÷ {nm}", d, [100 * a / b if a and b else None for a, b in zip(lv, bn)], color=2)], f="n1", base=True, range=366, h=230, note="Yükseliyorsa sektör borsadan iyi gidiyor.")))
    ad = p.labels(k for k, _ in top[:120])
    pts = [{"x": x["roe"], "y": x["fk"], "l": ad[k] if j < 30 else "", "sym": p.sym(k), "n": p.name(k)} for j, (k, x) in enumerate(top[:100]) if x.get("roe") is not None and x.get("fk") is not None and -20 < x["roe"] < 80 and x["fk"] < 80]
    if tam or len(top) > 4:
        out.append(U.row(U.tree("Şirketler ve sanayi kolları", [{"l": ad[k], "sym": p.sym(k), "n": p.name(k), "g": x.get("ind") or sec, "w": cap(p, x), "c": x.get("pct"), "s": f"{tr.fmt(x.get('px'), 2)} {p.px_ccy(k)}"} for k, x in top[:120]], h=320, lo=-4, hi=4),
                         U.scatter("Kârlılık ve fiyat", pts, ("ROE", "pc"), ("F/K", "x"), h=320, labels=True, note="Sağ alt: kârlı ama ucuz. Sol üst: pahalı ama az kârlı.") if len(pts) > 4 else None))
    ind = [s for s in yurtdisi.sectors(xs, "ind") if s["mcap"] or not tam]
    if not tam:
        for s in ind:
            s.update({k: _orta([x for x in xs.values() if (x.get("ind") or YOK) == s["sector"]], k) for k in (*G, "fk", "fd_favok", "roe", "nm")})
    if len(ind) > 1:
        for s in ind:
            s["w"], s["_cmd"] = s["mcap"] / tot * 100 if tot else None, f"EQS {'dünya' if p.world else p.b.country} kol=\"{s['sector']}\""
        oranlar = [U.col(k, l, "pct", heat=True, nm=k in ("m1", "y1")) for k, l in (("pct", "Gün"), ("m1", "1 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"))] + [U.col(k, l, f, tip="Medyan", nm=True) for k, l, f in (("fk", "F/K", "x"), ("fd_favok", "FD/FAVÖK", "x"), ("roe", "ROE", "pc"), ("nm", "Net marj", "pc"))]
        out.append(U.table("Sanayi kolları", [U.col("sector", "Kol"), U.col("n", "Hisse", "int", nm=tam)] + ([U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=True), U.col("w", "Payı", "pc", tip="Sektörün toplam değeri içinde")] if tam else []) + [k for k in oranlar if any(s.get(k["id"]) is not None for s in ind)],
                           ind, sort=["w" if tam else "n", -1], limit=20, search=False, note=("Getiriler piyasa değeriyle ağırlıklıdır." if tam else "Getiriler koldaki ortadaki (medyan) hissenindir.") + " Satıra tıklayınca o kolun şirketleri tarayıcıda açılır."))
    out.append(_fark(p, sec, xs))
    B = wfin.board("" if p.world else p.b.id)
    rows = []
    boy = lambda kv: -(kv[1].get("sz") or 0)                                                             # değeri bilinmeyen, dizindeki büyüklük sınıfıyla sıralanır
    for k, x in top + sorted((kv for kv in xs.items() if not cap(p, kv[1])), key=boy) if tam else sorted(top + [kv for kv in xs.items() if not cap(p, kv[1])], key=boy):
        w = cap(p, x)
        rows.append(dict(_satir(p, k, x), ind=x.get("ind"), wc=w / tot * 100 if w and tot else None, score=(B.get(p.sym(k)) or {}).get("score"), _s="hl" if c.r and p.sym(k) == c.sym else "", **{a: x.get(a) for a in ("px", "pct", "m1", "ytd", "y1", "fk", "fd_favok", "roe", "nm", "dy")}))
    has = lambda a, en=1: sum(r.get(a) is not None for r in rows) >= en
    cols = [U.col("code", "Kod", "sym"), p.ad(), U.col("ctry", "Ülke", nm=True) if p.world else None, U.col("ind", "Sanayi kolu", nm=True), dict(p.fiyat(), nm=True), U.col("pct", "Gün", "pct", heat=True)] + [U.col(k, l, "pct", heat=True, nm=k != "ytd") for k, l in (("m1", "1 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl")) if has(k)]
    cols += ([U.col("mcap", f"Piyasa değeri, {p.ccy}", "big", nm=True), U.col("wc", "Değer payı", "pc", nm=p.sayi, tip="Sektörün bu evrendeki toplam değeri içindeki pay")] if tam else []) + [U.col(k, l, f, nm=k != "fk" or p.world or p.sayi) for k, l, f in (("fk", "F/K", "x"), ("fd_favok", "FD/FAVÖK", "x"), ("roe", "ROE", "pc"), ("nm", "Net marj", "pc"), ("dy", "Temettü", "pc"), ("score", "Puan", "n0")) if has(k, 1 + len(rows) // 5 if k == "score" else 1)]
    uc = sum(cap(p, x) or 0 for _, x in top[:3])
    out.append(U.table("Şirketler", cols, rows, nosort=False, cmd="{sym} DES", limit=40, search=True, note=(f"Değerin %{tr.fmt(uc / tot * 100, 0)} kadarı ilk üç şirkette. " if tot else "") + "Getiriler temettüsüz fiyat getirisidir."))
    return [x for x in out if x]


def _bilinen(xs: Iterable[dict], k: str) -> List[float]:
    """Medyana giren değerler: her şirket bir kez, yurtdisi.sectors'taki gibi (ABD'deki kopya ve ikinci pay grubu sayılmaz)."""
    xs = list(xs)
    return [x[k] for x in [y for y in xs if not y.get("dup") and not y.get("pay")] or xs if x.get(k) is not None]


def _orta(xs: Iterable[dict], k: str) -> Optional[float]:
    """Medyan; beş şirketten ya da onda birden azı biliniyorsa boş, çünkü kalanını anlatmaz."""
    xs = list(xs)
    a = _bilinen(xs, k)
    return med(a) if len(a) >= max(5, 0.1 * len(xs)) else None


def _fark(p: Pazar, sec: str, xs: Dict[str, dict]) -> Optional[dict]:
    """Sektörün medyanı borsanın bütününe, öteki sektörlere ve dünyadaki aynı sektöre göre."""
    W = {} if p.world else {k: x for k, x in yurtdisi.world()[1].items() if x.get("sector") == sec}
    by: Dict[str, List[dict]] = {}
    for x in p.sn.values():
        by.setdefault(str(x.get("sector") or ""), []).append(x)
    v = lambda k, rs: _bilinen(rs, k)
    rows = []
    for k in OLCU:
        a = v(k, by.get(sec, []))
        if len(a) < max(5, 0.1 * len(xs)):                             # sektörün onda biri bile bilinmiyorsa medyan sektörü anlatmaz
            continue
        n, _, _, t = market.field(k, True)
        ot, m, w = sorted(med(q) for s, z in by.items() for q in [v(k, z)] if s and len(q) > 4), med(a), v(k, W.values())            # type: ignore[type-var]
        rows.append({"n": U.cell(n, t), "m": m, "all": med(v(k, p.sn.values())), "w": med(w) if len(w) > 9 else None, "q1": stats.quantile(a, 0.25), "q3": stats.quantile(a, 0.75), "r": f"{sum(1 for y in ot if y > m) + 1} / {len(ot)}", "c": str(len(a)), "_f": market.fmt_of(k)})        # type: ignore[operator]
    return U.table(("Borsadan farkı" if not p.world else "Bütün şirketlerden farkı") + ", medyan", [U.col("n", "Ölçü"), U.col("m", "Sektör", "n1", tip=f"{sec}: şirketlerin yarısı bunun üstünde, yarısı altında"), U.col("all", "Hepsi" if p.world else "Borsa", "n1", tip="Bütün sektörler birlikte"), U.col("w", "Dünyada aynı sektör", "n1", tip="Bütün borsaların orta ve büyük şirketleri", nm=True) if not p.world else None,
                                                U.col("q1", "Alt çeyrek", "n1", tip="Sektördeki şirketlerin dörtte biri bunun altında", nm=True), U.col("q3", "Üst çeyrek", "n1", nm=True), U.col("r", "Sıra", al="r", tip="Sektörler içinde; 1: medyanı en yüksek olan"), U.col("c", "Bilinen", al="r", nm=True, tip="Sektörde bu ölçüsü bilinen hisse sayısı")],
                   rows, nosort=True, search=False, csv=False, note="Büyüme nominaldir." if any(r["_f"] and "büy" in str(r["n"]).lower() for r in rows) else "") if rows else None

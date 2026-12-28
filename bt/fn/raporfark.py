"""FARK: ABD'ye rapor veren şirketin son yıllık raporunda, bir önceki yıla göre ne eklendi, ne çıkarıldı"""
from __future__ import annotations

import re
import statistics
from typing import List, Optional

from ..core import tr
from ..core.errors import FetchError, NoData, Slow
from ..dil import Ham
from ..model import edgar, raporfark as R
from . import _sec, fn, ui as U

BOLUM = {R.RISK: "Riskler bölümü", R.MDA: "Yönetim değerlendirmesi"}
SAYFA = 60                          # bir listeye konan en çok başlık


def _yil(r: R.Rapor) -> str:
    return str((r.donem or r.gun) // 10000)


def _uzunluk(ne: str, d: dict, yil: str) -> str:
    x = 100.0 * (d["soz"][1] / d["soz"][0] - 1)
    say = f"{d['yeni']} yeni cümle, {d['kalkan']} kalkan cümle"
    if ne == R.RISK:
        return f"{yil} raporunun riskler bölümü bir öncekiyle aynı uzunlukta: {say}." if abs(x) < 1 else f"{yil} raporunun riskler bölümü bir öncekinden {tr.pct(x, 0)} uzun: {say}." if x > 0 else f"{yil} raporunun riskler bölümü bir öncekinden {tr.pct(-x, 0)} kısa: {say}."
    return f"{yil} raporunun yönetim değerlendirmesi bir öncekiyle aynı uzunlukta: {say}." if abs(x) < 1 else f"{yil} raporunun yönetim değerlendirmesi bir öncekinden {tr.pct(x, 0)} uzun: {say}." if x > 0 else f"{yil} raporunun yönetim değerlendirmesi bir öncekinden {tr.pct(-x, 0)} kısa: {say}."


def _olcu(ne: str, d: dict) -> str:
    """Yeni cümlelerin payı örnekteki şirketlerle karşılaştırılır"""
    p = 100.0 * d["yeni"] / max(1, d["cumle"][1])
    k = f"Cümlelerin {tr.pct(p, 0)} kadarı yeni; ölçü aldığımız {len(R.OLCU[ne])} büyük şirkette ortanca {tr.pct(statistics.median(R.OLCU[ne]), 0)}."
    return k + " " + {"cok": "Alışılmıştan çok şey değişmiş.", "az": "Metin neredeyse aynı kalmış.", "olagan": "Bu kadar değişiklik olağan."}[R.cok(ne, p)]


def _konu_cumlesi(d: dict) -> str:
    """En çok büyüyen en çok üç konu: en az üç cümle ve yüzde 15 artış; önceki raporda hiç geçmeyen konu iki cümleyle de sayılır"""
    q = [x for x in d["konu"] if x[2] - x[1] >= 3 and x[2] >= 1.15 * x[1] or not x[1] and x[2] >= 2][:3]
    return "En çok büyüyen konular: " + ", ".join(f"{R._KONU[k][0]} ({a} → {b} cümle)" for k, a, b in q) + "." if q else ""


def _uyari(d: List[list], ye: str, yy: str) -> Optional[dict]:
    """Dikkat isteyen kalıplar iki raporun tamamında kaç kez geçiyor. Yalnız ilk kez geçen öne çıkar; aşağı yukarı aynı sayıda geçen, her yıl yinelenen kalıptır ve soluk durur."""
    rows = []
    for k, er, eg, yr, yg, c in d:
        e, y = er + eg, yr + yg
        if e + y:
            ayni = e > 0 and y > 0 and abs(y - e) <= max(1, 0.2 * e)
            ton = "mute" if ayni else ""
            durum = U.cell("ilk kez", c="warn") if not e else "artık yok" if not y else U.cell("önceki raporda da var", "İki raporda aşağı yukarı aynı sayıda geçiyor: çoğunlukla her yıl yinelenen kalıp cümledir.", "mute") if ayni else "artmış" if y > e else "azalmış"
            rows.append((e > 0, ayni, e - y, {"w": U.cell(Ham(k), c=ton), "e": U.cell(e, c=ton), "y": U.cell(y, c=ton), "h": durum, "s": U.cell(Ham(c), c=ton) if y else None}))
    if not rows:
        return None
    return U.table("Uyarı sözleri", [U.col("w", "Söz"), U.col("e", ye, "int", tip="Önceki raporun tamamında kaç kez geçiyor"), U.col("y", yy, "int", tip="Yeni raporun tamamında kaç kez geçiyor"), U.col("h", "Durum"), U.col("s", "Yeni raporda geçtiği ilk cümle", w="wide", nm=True)],
                   [x[3] for x in sorted(rows, key=lambda x: x[:3])], id="uyari", nosort=True,
                   note="Bu sözler raporun tamamında aranır. Riskler bölümünde çoğu kez “olursa” diye geçerler; başka bir bölümde ilk kez geçmeleri daha önemlidir.")


def _konular(c, d: dict, ye: str, yy: str) -> dict:
    return U.table("Konular", [U.col("ad", "Konu"), U.col("e", ye, "int", tip="Önceki raporda bu konunun geçtiği cümle sayısı"), U.col("y", yy, "int", tip="Yeni raporda bu konunun geçtiği cümle sayısı"), U.col("f", "Fark", "chg", dec=0, nt=True)],
                   [{"id": k, "ad": R._KONU[k][0], "e": a, "y": b, "f": b - a} for k, a, b in d["konu"]], id="konu", limit=8, cmd=f"{c.code} FARK konu={{id}}",
                   note="Her konunun sözleri önceden bellidir; o sözlerden biri geçen cümleler sayılır. Satıra tıkla: yalnız o konudaki cümleler kalır.")


def _sozler(c, d: dict) -> Optional[dict]:
    rows = [{"w": Ham(w), "id": w.replace(" ", "_"), "n": n, "h": "ilk kez"} for w, n in d["girdi"][:8]] + [{"w": Ham(w), "id": w.replace(" ", "_"), "n": n, "h": "artık yok"} for w, n in d["cikti"][:4]]
    return U.table("İlk kez geçen ve kalkan sözler", [U.col("w", "Söz"), U.col("n", "Cümle", "int", tip="Kaç cümlede geçiyor"), U.col("h", "Durum")], rows, id="soz", nosort=True, cmd=f"{c.code} FARK ara={{id}}",
                   note="Öteki yılın aynı bölümünde hiç geçmeyen, en az iki cümlede kullanılan sözler.") if rows else None


def _liste(baslik: str, alt: str, ks: List[dict], yon: int, bos: str) -> dict:
    n = len(ks)
    ks = sorted(ks, key=lambda k: (k["hy"] < 2 or not k["p"], -k["n"]))[:SAYFA]
    return U.custom("fark", {"t": "kart", "title": baslik, "sub": alt, "yon": yon, "bos": bos, "kart": [{"h": Ham(k["h"]), "hy": k["hy"], "c": k["c"], "p": [[[x[0], Ham(x[1]), *x[2:]] for x in p] for p in k["p"]]} for k in ks],
                             "not": f"En çok değişen {SAYFA} başlık gösteriliyor; hepsi {n}." if n > SAYFA else ""})


@fn("FARK", "Yıllık raporda ne değişti", "Hisse", kinds=("US", "INT"), alias=("DIFF", "RAPORFARK"), topics=("fin",),
    desc="ABD'ye bildirim veren şirketin son yıllık raporu bir öncekiyle cümle cümle karşılaştırılır: eklenen ve çıkarılan paragraflar, yeni konular, uyarı sözleri", ex="AAPL FARK")
def _fark(c):
    """Şirketler yıllık raporlarında başlarına gelebilecek her şeyi yazmak zorundadır; metin çoğunlukla bir önceki yıldan kopyalanır. Bu yüzden değişen yer, metnin kendisinden daha çok şey söyler."""
    ne = c.opt("b", "Bölüm", [(R.RISK, "Riskler"), (R.MDA, "Yönetim değerlendirmesi")], R.RISK)
    if not edgar.cik(c.sym):
        raise NoData(f"{c.r['name']} ABD'nin kurumuna (SEC) rapor vermiyor", "Bu karşılaştırma New York'ta kayıtlı şirketler içindir: `AAPL FARK`.")
    try:
        s = edgar.sirket(c.sym)
        rs = R.raporlar(s)
    except Slow:
        return [U.note("Raporların listesi SEC'ten alınıyor; gelince ekran kendiliğinden yenilenir.")]
    except FetchError as e:
        return _sec.kapi(e, "Yıllık raporlar")
    c.meta(s.meta)
    if len(rs) < 2:
        raise NoData("Karşılaştırılacak iki yıllık rapor yok", "Şirket borsaya yeni gelmiş ya da raporunu başka bir biçimde (40-F) veriyor olabilir." if not rs else f"Şirketin elde tek yıllık raporu var ({tr.day(rs[0].gun)}).")
    cift = [(str(i), f"{_yil(rs[i])} · {_yil(rs[i + 1])}") for i in range(min(6, len(rs) - 1))]
    i = int(c.opt("y", "Yıllar", cift, "0", "select"))
    konu = c.opt("konu", "Konu", [("", "hepsi")] + [(k, ad) for k, ad, _ in R.KONU], "", "select")
    if "_" in (c.p.get("ara") or ""):
        c.p["ara"] = c.p["ara"].replace("_", " ")
    ara = c.text("ara", "Sözcük", ph="tariff")
    y, e = rs[i], rs[i + 1]
    ye, yy = f"{_yil(e)} raporu", f"{_yil(y)} raporu"
    c.sub = f"{BOLUM[ne]}, {_yil(y)} ile {_yil(e)}"
    belge = lambda r: U.cell(f"{r.tur}, {tr.day(r.gun)}", url=R.adres(r))
    kimlik = U.kv("Belgeler", [(yy, belge(y), "str", "Şirketin verdiği asıl belge; sec.gov'da açılır"), (ye, belge(e), "str", "Şirketin verdiği asıl belge; sec.gov'da açılır")], cols=2)
    try:
        v = R.fark(y, e, ne)
    except Slow:
        return [U.note("İki yıllık rapor SEC'ten alınıyor ve karşılaştırılıyor. İlk açılışta yarım dakika kadar sürer, sonra saklanır; hazır olunca ekran kendiliğinden yenilenir."), kimlik]
    except FetchError as x:
        return _sec.kapi(x, "Yıllık raporların metni") + [kimlik]
    c.src("SEC", y.gun)
    if not v["d"]:
        return _yok(c, ne, v, yy, ye) + [kimlik]
    d, a, b = v["d"], R.al(y)[ne], R.al(e)[ne]
    rx = R._KONU[konu][1] if konu else re.compile(re.escape(ara), re.I) if len(ara) > 1 else None
    ky, ke = R.kartlar(a, d["dy"], d["by"], rx), R.kartlar(b, d["de"], d["be"], rx)
    if rx:
        ke = [dict(k, p=[p for p in k["p"] if any(x[0] == R.YENI and x[2] for x in p)]) for k in ke if any(x[0] == R.YENI and x[2] for p in k["p"] for x in p) or k["hy"]]
    say = lambda ps: sum(1 for _, q in ps for x in q if rx.search(x))
    ust = U.note(" ".join(x for x in (_uzunluk(ne, d, _yil(y)), _olcu(ne, d), _konu_cumlesi(d)) if x))
    suz = [U.note(f"“{Ham(ara) if not konu else R._KONU[konu][0]}” {_yil(e)} raporunun bu bölümünde {say(b)}, {_yil(y)} raporunda {say(a)} cümlede geçiyor. Aşağıda yalnız o cümleler var.")] if rx else []
    kutu = U.tiles([("Uzunluk", d["soz"][1], "int", f"sözcük; önceki raporda {tr.fmt(d['soz'][0], 0)}", "str"), ("Yeni cümle", d["yeni"], "int", f"yeni rapordaki cümlelerin {tr.pct(100.0 * d['yeni'] / max(1, d['cumle'][1]), 0)} kadarı", "str", "Anlam taşıyan sözcüklerinin yarısından azı önceki raporun tek bir cümlesinde bulunan cümle"),
                    ("Kalkan cümle", d["kalkan"], "int", f"önceki rapordaki cümlelerin {tr.pct(100.0 * d['kalkan'] / max(1, d['cumle'][0]), 0)} kadarı", "str", "Yeni raporun bu bölümünde karşılığı olmayan cümle; raporun başka bir yerine taşınmış olabilir"), ("Yeniden yazılan", d["degisen"], "int", "önceki raporda benzeri olan cümle", "str"),
                    ("Aynen duran", d["cumle"][1] - d["yeni"] - d["degisen"], "int", "yalnız sayısı değişenler içinde", "str")])
    out = [ust, kutu] + suz
    if not rx:
        out.append(U.row(*[x for x in (_konular(c, d, _yil(e), _yil(y)), _sozler(c, d)) if x]))
        out.append(_uyari(v["uyari"], _yil(e), _yil(y)))
    out.append(U.row(_liste("Eklenenler" if not rx else "Yeni raporda", yy, ky, 1, "Bu bölümde yeni cümle yok." if not rx else "Bu söz yeni raporun bu bölümünde geçmiyor."), _liste("Çıkarılanlar", ye, ke, -1, "Bu bölümden çıkarılan cümle yok." if not rx else "Bu sözün geçtiği hiçbir cümle çıkarılmamış."), w=(3, 2)))
    ds = R.degisenler(a, b, d, rx)
    if ds:
        out.append(U.custom("fark", {"t": "satir", "title": "Yeniden yazılan cümleler", "sub": "en çok değişen önce", "s": [[[q, Ham(s)] for q, s in x["p"]] for x in ds]}))
    out += [kimlik, U.note("Değişikliğin çokluğu hissenin ne yöne gideceğini söylemez, al ya da sat işareti değildir; neyin değiştiğini okumak için bir kestirmedir. Cümleler şirketin kendi sözleridir, İngilizce bırakılır.", "mute")]
    return [x for x in out if x]


def _yok(c, ne: str, v: dict, yy: str, ye: str) -> List[dict]:
    """Bölüm belgede bulunamadı: nedeni ve yapılabilecek olan"""
    k = v["kisa"][1] or v["kisa"][0]
    yil = ye if v["var"][1] else yy
    out = [U.note(f"Şirket bu bölümü raporun içine yazmamış, başka bir belgeye göndermiş: “{Ham(k)}”" if k else f"{BOLUM[ne]} belgede ayırt edilemedi ({yil}); raporun düzeni alışılmıştan farklı. Aşağıdaki bağlantıdan aslını okuyabilirsin.", "warn")]
    oteki = R.MDA if ne == R.RISK else R.RISK
    return out + [U.note(f"Öteki bölümü dene: `{c.code} FARK b={oteki}`")]

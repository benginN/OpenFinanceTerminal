"""Ekranın tablolarını dışarıya verir: hesap tablosuna CSV, programlara JSON.

Girdi, ekranın seçilen dile çevrilmiş yanıtıdır (dil.out): dışarıdaki başlıklar ekrandakilerle aynıdır. Kurallar tarayıcıdaki CSV düğmesinin
kurallarıdır (web/js/ui/blocks.js csvCell, saveCsv): mini çizgi sütunu gitmez, ortak üst başlık sütun adının önüne, birim arkasına yazılır, metin
hiçbir zaman formül olmaz. Farkı, tarihin her dilde 2026-12-24 yazılmasıdır: hesap tablosu da program da onu yanlış okumaz.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any, Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

from .. import dil, fn
from ..core import cal, req, tr
from ..core.errors import UserError
from ..fn import _komut, _ortak
from ..jobs import alerts as al
from ..model import expr, inst, market, pf, quotes, screen, yurtdisi


class Hucre(NamedTuple):
    v: Any
    f: str = "str"
    dec: Optional[int] = None
    t: Optional[str] = None                  # sayının yerine ekranda yazan söz ("eksiye geçti")


class Sutun(NamedTuple):
    id: str
    ad: str
    f: str = "str"
    birim: str = ""


class Tablo:
    """Ekrandaki bir parçanın tablo hâli. tur, parçanın türüdür: table line bars scatter tree heat kv tiles items defs custom"""
    __slots__ = ("n", "ad", "tur", "cols", "rows", "ref", "blok", "gor")

    def __init__(self, ad: str, tur: str, cols: Sequence[Sutun], rows: List[List[Hucre]], ref: str = ""):
        self.n, self.ad, self.tur, self.cols, self.rows, self.ref = 0, ad or "", tur, list(cols), rows, ref
        self.blok: Optional[dict] = None          # ekrandaki aslı
        self.gor = 0                              # çizimin ilk açılışta gösterdiği aralığın başı; 0: bütünü


TARIH = frozenset(("date", "ym", "y", "dt", "dg", "time"))
_BIRIM = {"pct": "%", "pc": "%", "pp": "yüzde puan", "bp": "baz puan", "days": "gün", "x": "kat"}


def duz_bloklar(bs: Iterable[dict]) -> Iterator[dict]:
    """Yan yana ve üst üste dizilmiş bloklar, ekrandaki sırayla"""
    for b in bs:
        if b.get("t") in ("row", "stack"):
            yield from duz_bloklar(b["blocks"])
        else:
            yield b


def _h(v: Any, f: str = "str", dec: Optional[int] = None, rf: str = "") -> Hucre:
    """rf: satırın kendi biçimi; metin sütununa uygulanmaz"""
    f = rf if rf and f not in ("str", "spark") else f
    return Hucre(v.get("v"), v.get("f") or f, dec, v.get("t")) if isinstance(v, dict) else Hucre(v, f, dec)


def _bos(v: Any) -> bool:
    return v is None or isinstance(v, str) and not v.strip()


class _Cevir:
    """Bloktan tabloya. T: tek sözü çıktının diline çevirir."""

    def __init__(self, T: Callable[[str], str]):
        self.T = T
        self.birim = {k: T(v) for k, v in _BIRIM.items()}

    def sutun(self, id: str, ad: str, f: str = "str") -> Sutun:
        return Sutun(id, ad, f, self.birim.get(f, ""))

    # -- bütün ekranların ortak blokları --
    def table(self, b: dict) -> List[Tablo]:
        g, cs = b.get("group"), [c for c in b["cols"] if c["f"] != "spark" and c.get("csv") is not False]
        dolu = lambda c: [x for x in (r.get(c["id"]) for r in b["rows"]) if not _bos(_h(x).v)]
        cs = [c for c in cs if c["label"] or any(not (isinstance(x, dict) and x.get("cmd")) for x in dolu(c))]          # yalnız düğme taşıyan adsız sütun
        ek = bool(g) and all(c["id"] != g for c in cs)
        cols = [Sutun(str(g), self.T("Grup"))] if ek else []
        cols += [self.sutun(c["id"], (c["top"] + ", " if c.get("top") else "") + c["label"], c["f"]) for c in cs]
        rows = [([_h(r.get(g))] if ek else []) + [_h(r.get(c["id"]), c["f"], r.get("_d", c.get("dec")) if c["f"] in ("px", "chg") else c.get("dec"), r.get("_f") or "") for c in cs] for r in b["rows"]]
        return [Tablo(b.get("title") or "", "table", *self.birimler(cols, rows), b.get("ref") or "")]

    def birimler(self, cols: List[Sutun], rows: List[List[Hucre]]) -> Tuple[List[Sutun], List[List[Hucre]]]:
        """Birim sütununsa başlığa, satırınsa satırın adına yazılır: mali tabloda bir satır dolar, altındaki yüzdedir; ekranda işareti görünür, yalın sayıda kaybolurdu."""
        u = [[self.birim.get(h.f, "") if isinstance(h.v, (int, float)) and h.f not in TARIH else None for h in r] for r in rows]
        by = [{x[j] for x in u if x[j] is not None} for j in range(len(cols))]
        karma = {j for j, x in enumerate(by) if len(x) > 1}
        cols = [c._replace(birim="" if j in karma else next(iter(by[j]), c.birim)) for j, c in enumerate(cols)]
        for r, x in zip(rows, u):
            k = {x[j] for j in karma if x[j] is not None}
            if len(k) == 1 and isinstance(r[0].v, str) and r[0].v:
                r[0] = r[0]._replace(v=baslik(Sutun("", r[0].v, "str", k.pop() or "")))
        return cols, rows

    def line(self, b: dict) -> List[Tablo]:
        ss = b["series"]
        son = max((q["d"][-1] for q in ss if q["d"]), default=0)
        gor = tr.ymd(tr.to_date(son) - dt.timedelta(days=b["range"])) if son and b.get("range") else 0
        # "=100" açık gelen çizimde ekrandaki sayı, görünen aralığın ilk değerine göredir (web/js/ui/charts.js)
        kok = [next((v for d, v in zip(q["d"], q["v"]) if d >= gor and v is not None and v > 0), None) for q in ss] if b.get("base") else []
        m: Dict[int, Dict[int, Any]] = {}
        for i, q in enumerate(ss):
            for d, v in zip(q["d"], q["v"]):
                m.setdefault(d, {})[i] = v if not kok or v is None or not kok[i] else v / kok[i] * 100
        fs = ["n1" if kok else q["f"] if q.get("f") not in (None, "", "m") else b.get("f") or "n2" for q in ss]
        xf = b.get("xf") or "date"
        if xf in ("date", "ym") and len(m) > 2 and all(d % 10000 == 101 for d in m):
            xf = "y"                            # yıllık seri: 1 Ocak, yılın kendisidir
        fc = [q.get("fc") for q in ss]          # gerçekleşen son gün; sonrası ekranda kesik çizgi, burada ayrı sütun
        cols = [self.sutun("d", self.T("Tarih"), xf)] + [self.sutun(f"s{i}", q["name"], fs[i]) for i, q in enumerate(ss)] + ([Sutun("fc", self.T("Öngörü"), "yn")] if any(fc) else [])
        rows = [[Hucre(d, xf)] + [Hucre(x.get(i), fs[i], None if kok else b.get("dec")) for i in range(len(ss))] + ([Hucre(any(k and d > k and x.get(i) is not None for i, k in enumerate(fc)), "yn")] if any(fc) else [])
                for d, x in sorted(m.items(), reverse=True)]
        t = Tablo(b.get("title") or "", "line", cols, rows)
        t.gor = gor
        return [t]

    def bars(self, b: dict) -> List[Tablo]:
        ss = b["series"]
        fs = [q.get("f") or b.get("f") or "n2" for q in ss]
        cols = [Sutun("c", b.get("catl") or "")] + [self.sutun(f"s{i}", q.get("name") or b.get("title") or "", fs[i]) for i, q in enumerate(ss)]
        return [Tablo(b.get("title") or "", "bars", cols, [[_h(c)] + [_h(q["v"][i] if i < len(q["v"]) else None, fs[j], b.get("dec")) for j, q in enumerate(ss)] for i, c in enumerate(b["cats"])])]

    def scatter(self, b: dict) -> List[Tablo]:
        gs, ps = b.get("groups") or [], b["pts"]
        ad = any(not _bos(p.get("n")) and p.get("n") != p.get("l") for p in ps)
        cols = [Sutun("l", self.T("Kod"))] + ([Sutun("n", self.T("Ad"))] if ad else []) + ([Sutun("g", self.T("Grup"))] if gs else []) + [self.sutun(k, b[k]["label"], b[k]["f"]) for k in ("x", "y")]
        g = lambda p: gs[p["g"]] if isinstance(p.get("g"), int) and 0 <= p["g"] < len(gs) else None
        return [Tablo(b.get("title") or "", "scatter", cols, [[Hucre(p.get("l"))] + ([Hucre(p.get("n"))] if ad else []) + ([Hucre(g(p))] if gs else []) + [_h(p.get(k), b[k]["f"]) for k in ("x", "y")] for p in ps])]

    def tree(self, b: dict) -> List[Tablo]:
        f = b.get("f") or "pct"
        cols = [Sutun("l", self.T("Kod")), Sutun("n", self.T("Ad")), Sutun("g", self.T("Grup")), self.sutun("w", b.get("wl") or self.T("Piyasa değeri"), "big"), self.sutun("c", b.get("cl") or self.T("Değişim"), f)]
        return [Tablo(b.get("title") or "", "tree", cols, [[_h(q.get("l")), _h(q.get("n")), _h(q.get("g")), _h(q.get("w"), "big"), _h(q.get("c"), f)] for q in sorted(b["items"], key=lambda q: -(q.get("w") or 0))])]

    def heat(self, b: dict) -> List[Tablo]:
        f = b.get("f") or "n2"
        cols = [Sutun("r", "")] + [self.sutun(f"c{i}", str(_h(c).v), f) for i, c in enumerate(b["cols"])]
        return [Tablo(b.get("title") or "", "heat", cols, [[_h(r)] + [_h(x, f, b.get("dec")) for x in b["v"][i]] for i, r in enumerate(b["rows"])])]

    def kv(self, b: dict) -> List[Tablo]:
        cols = [Sutun("k", self.T("Ad")), Sutun("v", self.T("Değer")), Sutun("u", self.T("Birim"))]
        rows = []
        for q in b["items"]:
            h = _h(q["v"], q.get("f") or "str", b.get("dec") if q.get("f") in ("px", "chg") else None)
            rows.append([Hucre(q["k"]), h, Hucre(self.birim.get(h.f) if isinstance(h.v, (int, float)) else None)])
        return [Tablo(b.get("title") or "", "kv", cols, rows)] if rows else []

    def tiles(self, b: dict) -> List[Tablo]:
        cols = [Sutun("k", self.T("Ad")), Sutun("v", self.T("Değer")), Sutun("u", self.T("Birim")), Sutun("s", self.T("Ayrıntı"))]
        rows = []
        for q in b["items"]:
            h = _h(q["v"], q.get("f") or "str", b.get("dec") if q.get("f") in ("px", "chg") else None)
            rows.append([Hucre(q["k"]), h, Hucre(self.birim.get(h.f) if isinstance(h.v, (int, float)) else None), _h(q.get("s"), q.get("sf") or "str")])
        return [Tablo(b.get("title") or "", "tiles", cols, rows)] if rows else []

    def items(self, b: dict) -> List[Tablo]:
        ts = any(q.get("ts") for q in b["items"])
        cols = [Sutun("d", self.T("Tarih"), "dt" if ts else "date"), Sutun("title", self.T("Başlık")), Sutun("sym", self.T("Sembol")), Sutun("src", self.T("Kaynak")), Sutun("text", self.T("Açıklama")), Sutun("url", self.T("Adres"))]
        s = lambda x: ", ".join(x) if isinstance(x, (list, tuple)) else x
        rows = [[Hucre(q.get("ts") or q.get("d"), "dt" if q.get("ts") else "date"), Hucre(q.get("title")), Hucre(s(q.get("sym"))), Hucre(" · ".join(x for x in (q.get("tag"), q.get("src")) if x)), Hucre(yazi(q.get("text"))), Hucre(q.get("url"))] for q in b["items"]]
        return [Tablo(b.get("title") or "", "items", cols, rows)] if rows else []

    def defs(self, b: dict) -> List[Tablo]:
        cols = [Sutun("k", self.T("Ad")), Sutun("cmd", self.T("Komut")), Sutun("v", self.T("Açıklama"))]
        return [Tablo(b.get("title") or "", "defs", cols, [[Hucre(q.get("k")), Hucre(q.get("cmd")), Hucre(yazi(q.get("v")))] for q in b["items"]])]

    # -- kendi çizimi olan ekranlar --
    def custom(self, b: dict) -> List[Tablo]:
        f = getattr(self, "c_" + b["mod"], None)
        return [t for t in f(b["data"]) if t.rows] if f else []

    def c_gp(self, d: dict) -> List[Tablo]:
        T, dec, ic = self.T, d.get("dec"), d.get("intra")
        px = [(k, ad) for k, ad in (("o", "Açılış"), ("h", "En yüksek"), ("l", "En düşük"), ("c", "Kapanış")) if d.get(k)]
        gos = [(s["n"], s["v"]) for x in d.get("ind") or () for s in x.get("s") or () if len(s.get("v") or ()) == len(d["d"])] + [(x["n"], x["v"]) for x in d.get("cmp") or ()]
        cols = [Sutun("d", T("Saat") if ic else T("Tarih"), "dt" if ic else "date")] + [Sutun(k, T(ad), "px") for k, ad in px] + [Sutun(f"i{i}", ad, "n4") for i, (ad, _) in enumerate(gos)]
        fark, tz = 0, list(d.get("tz") or ())
        rows = []
        for i, t in enumerate(d["d"]):
            while tz and t >= tz[0][0]:          # gün içi an, borsanın kendi saatiyle yazılır; yazan taraf İstanbul saatini (UTC+3) ekler
                fark = tz.pop(0)[1] - 10800
            if d["c"][i] is not None:
                rows.append([Hucre(t + fark if ic else t, "dt" if ic else "date")] + [Hucre(d[k][i], "px", dec) for k, _ in px] + [Hucre(v[i], "n4") for _, v in gos])
        return [Tablo(f"{d['code']} · {d['name']}", "custom", cols, rows[::-1])]

    def c_dunya(self, d: dict) -> List[Tablo]:
        T = self.T
        if d.get("kind") == "haber":
            cols = [Sutun("d", T("Zaman"), "dt"), Sutun("t", T("Başlık")), Sutun("n", T("Kaynak sayısı"), "int"), Sutun("s", T("Kaynaklar")), Sutun("u", T("Adres"))]
            return [Tablo(d["title"], "custom", cols, [[Hucre(q["ts"], "dt"), Hucre(q["t"]), Hucre(len(q["s"]), "int"), Hucre(", ".join(x[0] for x in q["s"])), Hucre(q["u"])] for q in d["items"]])]
        if not d.get("lines"):
            return []
        cols = [Sutun("t", T("Vade"))] + [Sutun(f"s{i}", q["n"], "n4") for i, q in enumerate(d["lines"])] + [Sutun(f"c{i}", f"{T('Fark')}, {q['n']}", "bp", self.birim["bp"]) for i, q in enumerate(d.get("chg") or ())]
        by = [(dict(map(tuple, q["p"])), f) for f, qs in (("n4", d["lines"]), ("bp", d.get("chg") or ())) for q in qs]
        return [Tablo(d["title"], "custom", cols, [[Hucre(ad)] + [Hucre(p.get(x), f) for p, f in by] for x, ad in d["ticks"]])]

    def c_tahvil(self, d: dict) -> List[Tablo]:
        x, y, out = d["x"], d["y"], []
        if d.get("pts"):
            ek = list(dict.fromkeys(k for p in d["pts"] for k, _ in p.get("t") or ()))
            cols = [Sutun("n", self.T("Kod")), self.sutun("x", x["label"], x["f"]), self.sutun("y", y["label"], y["f"])] + [Sutun(f"t{i}", k) for i, k in enumerate(ek)]
            out.append(Tablo(d.get("title") or "", "scatter", cols, [[Hucre(p.get("n") or p.get("l")), Hucre(p["x"], x["f"]), Hucre(p["y"], y["f"])] + [Hucre(dict(map(tuple, p.get("t") or ())).get(k)) for k in ek] for p in d["pts"]]))
        if d.get("lines"):
            ls = [dict(map(tuple, q["p"])) for q in d["lines"]]
            cols = [self.sutun("x", x["label"], x["f"])] + [self.sutun(f"s{i}", q["n"], y["f"]) for i, q in enumerate(d["lines"])]
            out.append(Tablo(f"{d.get('title') or ''} · {self.T('Çizgi')}" if out else d.get("title") or "", "line", cols, [[Hucre(k, x["f"])] + [Hucre(p.get(k), y["f"]) for p in ls] for k in sorted({k for p in ls for k in p})]))
        return out

    def c_opsiyon(self, d: dict) -> List[Tablo]:
        T = self.T
        ad = ["Kod", "Fiyat", "Değişim", "Örtük oynaklık", "Delta", "Gama", "Teta", "Vega", "Olasılık", "Adet", "Açık pozisyon"]
        fs = ["str", "n4", "pct", "n4", "n4", "str", "n4", "n4", "n4", "int", "int"]
        cols = [Sutun("e", T("Vade"), "date"), Sutun("y", T("Tür")), Sutun("k", T("Kullanım"), "n2")] + [self.sutun(f"v{i}", T(a), fs[i]) for i, a in enumerate(ad)]
        rows = [[Hucre(x["e"], "date"), Hucre(T(tur)), Hucre(r[0], "n2")] + [Hucre(v, f) for v, f in zip(r[i], fs)] for x in d["exp"] for r in x["rows"] for i, tur in ((1, "Alım"), (2, "Satım")) if r[i]]
        return [Tablo(f"{d['name']} ({d['code']})", "custom", cols, rows)]

    def c_etf(self, d: dict) -> List[Tablo]:
        T = self.T
        cols = [Sutun("g", T("Sınıf")), Sutun("a", T("Alt sınıf")), Sutun("c", T("Kod")), Sutun("l", T("Etiket")), Sutun("n", T("Ad")), self.sutun("v", d["p"], "pct"), Sutun("px", T("Son"), "px"), Sutun("cc", T("Para")), Sutun("d", T("Tarih"), "date")]
        return [Tablo(d["title"], "custom", cols, [[Hucre(g["n"]), Hucre(x["a"]), Hucre(x["c"]), Hucre(x["l"]), Hucre(x["n"]), Hucre(x["v"], "pct"), Hucre(x["px"], "px", x["dc"]), Hucre(x["cc"]), Hucre(x["d"], "date")] for g in d["groups"] for x in g["x"]])]

    def c_seans(self, d: dict) -> List[Tablo]:
        T = self.T
        cols = [Sutun("id", T("Kod")), Sutun("n", T("Ülke")), Sutun("g", T("Bölge")), Sutun("st", T("Durum")), Sutun("a", T("Açılış"), "dt"), Sutun("b", T("Kapanış"), "dt")]
        return [Tablo(d["title"], "bars", cols, [[Hucre(x["id"]), Hucre(x["n"]), Hucre(x["g"]), Hucre(x["st"]), Hucre(x["s"][0][0] + 86400 * x["off"] if x["s"] else None, "dt"), Hucre(x["s"][-1][1] + 86400 * x["off"] if x["s"] else None, "dt")] for x in d["rows"]])]

    def c_riskler(self, d: dict) -> List[Tablo]:
        qs = sorted(d["q"], key=int)
        ek = [(self.T(ad), d[k], f) for k, ad, f in (("paid", "Yatırılan", "n0"), ("safe", "Risksiz faizde", "n0"), ("loss", "Zararda olma", "pc")) if d.get(k)]
        cols = [Sutun("d", self.T("Tarih"), "date")] + [Sutun("q" + p, self.T(f"%{p}"), "n0") for p in qs] + [self.sutun(f"e{i}", ad, f) for i, (ad, _, f) in enumerate(ek)]
        return [Tablo(d["title"], "line", cols, [[Hucre(g, "date")] + [Hucre(d["q"][p][i], "n0") for p in qs] + [Hucre(v[i], f) for _, v, f in ek] for i, g in enumerate(d["d"])])]

    def c_durum(self, d: dict) -> List[Tablo]:
        T = self.T
        ad = {"yesil": "yeşil", "sari": "sarı", "kirmizi": "kırmızı", "gri": "gri", "kapali": "kapalı"}
        cols = [Sutun("g", T("Grup")), Sutun("n", T("Ad")), Sutun("r", T("Durum")), Sutun("s", T("Neden")), Sutun("t", T("Son"), "dt")]
        return [Tablo(d["hukum"]["baslik"], "custom", cols, [[Hucre(x["grup"]), Hucre(x["ad"]), Hucre(T(ad.get(x["renk"], x["renk"]))), Hucre(x.get("neden")), Hucre(x.get("son"), "dt")] for x in d["satir"]])]


def yazi(v: Any) -> str:
    """Komut taşıyan metnin düz hâli: `OLAY t=bilanco|bilanço takvimi` → bilanço takvimi"""
    if isinstance(v, (list, tuple)):
        return "".join(str(x.get("l") or x.get("cmd") or "") if isinstance(x, dict) else str(x) for x in v)
    return re.sub(r"`([^`|]*)\|?([^`]*)`", lambda m: m[2] or m[1], str(v)) if v else ""


def tablolar(out: dict, kod: str = "") -> List[Tablo]:
    """Ekranın tablo sayılabilecek bütün parçaları, ekrandaki sırayla; numaraları birden başlar. Adsız parça ekranın adını alır."""
    C = _Cevir(lambda s: dil.t(s, kod))
    ts: List[Tablo] = []
    for b in duz_bloklar(out.get("blocks") or ()):
        f = getattr(C, b["t"], None) if b["t"] in ("table", "line", "bars", "scatter", "tree", "heat", "kv", "tiles", "items", "defs", "custom") else None
        for t in f(b) if f else ():
            t.n, t.ad, t.blok = len(ts) + 1, t.ad or str(out.get("title") or out.get("fn") or ""), b
            ts.append(t)
    return ts


def ana(ts: Sequence[Tablo]) -> Tablo:
    """Numara verilmeyince: gerçek tablolar içinde en çok hücresi olan; tablo yoksa grafiğin verisi. Kendi çizimi olan ekranın listesi de tablodur."""
    b = lambda t: len(t.rows) * len(t.cols)
    return max(ts, key=lambda t: (b(t) > 0, t.tur in ("table", "custom"), b(t), -t.n))


def sec(ts: Sequence[Tablo], k: str = "") -> Tablo:
    """k: ekrandaki sıra numarası ya da başlığın bir parçası"""
    k = str(k or "").strip()
    if not ts:
        raise UserError("Bu ekranda tablo yok", 404)
    if not k:
        return ana(ts)
    if k.isdigit():
        t = next((t for t in ts if t.n == int(k)), None)
    else:
        q, ad = tr.fold(k), lambda t: (tr.fold(t.ad), tr.fold(t.ref))
        t = next((t for t in ts if q in ad(t)), None) or next((t for t in ts if any(q in a for a in ad(t))), None)
    if t is None:
        raise UserError(f"Bu ekranda “{k}” diye bir tablo yok", 404, "Olanlar: " + " · ".join(f"{t.n} {t.ad}" for t in ts[:12]))
    return t


# --- hücre ------------------------------------------------------------------------------------------------------------------
def _gun(v: Any) -> Optional[str]:
    """20261224 → 2026-12-24 · 202609 → 2026-09 · 2026 → 2026"""
    s = str(v)
    if not s.isdigit():
        return s or None
    n = int(s)
    if n > 9999999:
        y, m, d = n // 10000, n // 100 % 100, n % 100
    elif n > 99999:
        y, m, d = n // 100, n % 100, 0
    else:
        return s if n else None
    return f"{y:04d}-{m:02d}-{d:02d}" if m and d else f"{y:04d}-{m:02d}" if m else f"{y:04d}"


def duz(h: Hucre) -> Any:
    """Hücrenin dışarıya giden yalın değeri: sayı sayı kalır, gün 2026-12-24, ay 2026-09, an 2026-12-24 18:05 (İstanbul saati), evet ve hayır 1 ve 0 olur."""
    v, f = h.v, h.f
    if v is None or isinstance(v, (list, tuple, dict)):
        return None
    if f == "yn" or isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        if not math.isfinite(v):
            return None
        if f in TARIH:
            if not v:
                return None
            if f in ("date", "ym", "y"):
                g = _gun(int(v))
                return g if f == "date" or g is None else g[:7] if f == "ym" else int(g[:4])
            a = tr.utc(v + 10800)
            return f"{a:%H:%M}" if f == "time" else f"{a:%Y-%m-%d}" if f == "dg" else f"{a:%Y-%m-%d %H:%M}"
        if isinstance(v, int):
            return v
        x = float(f"{v:.12g}")          # bölmeden artan basamaklar gitmez
        return int(x) if x == int(x) and abs(x) < 1e15 else x
    s = str(v).replace("\u00a0", " ").replace("\u2060", "").strip()
    return (_gun(s) if f in ("date", "ym") else s) or None


# --- CSV --------------------------------------------------------------------------------------------------------------------
_FORMUL = re.compile(r"^[=+@\-\t\r＝＋－＠]")
_SAYISAL = re.compile(r"^[+-]?[\d.,% ]+$")


def csv_hucre(x: Any, ondalik: str, ayrac: str) -> str:
    if x is None:
        return ""
    if isinstance(x, (int, float)):
        return repr(x).replace(".", ondalik)
    s = str(x)
    if _FORMUL.match(s) and not _SAYISAL.match(s):          # hesap tablosu = + - @ ile başlayan metni formül sanıp çalıştırmasın
        s = "'" + s
    return '"' + s.replace('"', '""') + '"' if ayrac in s or any(c in s for c in '"\r\n') else s


def baslik(c: Sutun) -> str:
    return c.ad if not c.birim or tr.fold(c.birim) in tr.fold(c.ad) else f"{c.ad} ({c.birim})".strip()


def csv(t: Tablo, ondalik: str = ".", ayrac: str = "") -> bytes:
    """Ondalık virgülse sütunlar noktalı virgülle ayrılır; Türkçe Excel de öyle bekler. Baştaki im (BOM) Excel'in UTF-8'i tanıması içindir."""
    ayrac = ayrac or (";" if ondalik == "," else ",")
    rows = [[baslik(c) for c in t.cols], *([duz(h) for h in r] for r in t.rows)]
    return ("\ufeff" + "\r\n".join(ayrac.join(csv_hucre(x, ondalik, ayrac) for x in r) for r in rows) + "\r\n").encode("utf-8")


# --- JSON -------------------------------------------------------------------------------------------------------------------
_TIP = {"date": "date", "ym": "month", "y": "year", "dt": "datetime", "dg": "date", "time": "time", "yn": "bool", "str": "text", "sym": "text"}


def nesne(t: Tablo) -> Dict[str, Any]:
    return {"n": t.n, "title": t.ad, "kind": t.tur, "columns": [{"id": c.id, "name": c.ad, "type": _TIP.get(c.f, "number"), "unit": c.birim} for c in t.cols], "rows": [[duz(h) for h in r] for r in t.rows]}


def liste(ts: Sequence[Tablo]) -> List[Dict[str, Any]]:
    """Ekrandaki tabloların dizini"""
    return [{"n": t.n, "title": t.ad, "kind": t.tur, "rows": len(t.rows), "columns": len(t.cols), "main": t is ana(ts)} for t in ts]          # main: numara yazılmayınca gelen


def dizin(ts: Sequence[Tablo], kod: str = "") -> Tablo:
    """Aynı dizin tablo olarak"""
    T = lambda s: dil.t(s, kod)
    return Tablo(T("Tablolar"), "table", [Sutun("n", T("No"), "int"), Sutun("ad", T("Başlık")), Sutun("r", T("Satır sayısı"), "int"), Sutun("c", T("Sütun sayısı"), "int")], [[Hucre(t.n, "int"), Hucre(t.ad), Hucre(len(t.rows), "int"), Hucre(len(t.cols), "int")] for t in ts])


def dosya(*xs: Any) -> str:
    """İndirilecek dosyanın adı: aapl-hp-5y.csv"""
    return (re.sub(r"[^a-z0-9]+", "-", tr.fold(" ".join(str(x) for x in xs if x))).strip("-")[:80] or "tablo") + ".csv"


# --- komut ve alan ----------------------------------------------------------------------------------------------------------
_DURUM = {"kaynak": 502, "hata": 500}


def yazilis(q: dict) -> str:
    """Çözülmüş komutun kısa yazılışı: US:AAPL yerine AAPL. Kısa kod başka bir şeyi açıyorsa uzunu kalır (GOLD altındır, US:GOLD şirket)."""
    r = inst.get(q["s"]) if q["s"] else None
    uzun = " ".join(x for x in (q["s"], q["fn"], q["a"]) if x)
    if r:
        k = " ".join(x for x in (r["code"], q["fn"], q["a"]) if x)
        z = _komut.solve(k, net=False)
        if (z.get("s"), z.get("fn"), z.get("a")) == (q["s"], q["fn"], q["a"]):
            return k
    return uzun


def calistir(komut: str, sure: float = 20.0, q: Optional[dict] = None) -> dict:
    """Komut satırına yazılanı çalıştırır, ekranın yanıtını verir. Verisi arkada inen ekran bir kez beklenip yeniden okunur: burada ekranın yenilendiğini görecek kimse yok. q: çözülmüş komut"""
    q = q or _komut.solve(komut)
    if "fn" not in q:
        raise UserError(q.get("msg") or f"“{komut}” anlaşılamadı", 404, q.get("hint") or "")
    ac = lambda: fn.run(q["fn"], {"s": q["s"], "a": q["a"]})
    out = ac()
    if out.get("wait") and req.settle(out["wait"], sure):
        out = ac()
    e = out.get("error")
    if e:
        raise UserError(e["msg"], _DURUM.get(e["kind"], 404), e.get("hint") or "")
    return dict(out, komut=yazilis(q))


# Kotasyondan okunan, tarayıcıda olmayan alanlar
_KOT = {"ad": "name", "isim": "name", "name": "name", "company": "name", "kod": "code", "code": "code", "symbol": "code", "para": "ccy", "currency": "ccy", "ccy": "ccy", "tarih": "d", "date": "d", "d": "d", "onceki": "prev", "previous": "prev", "prev": "prev",
        "fark": "chg", "chg": "chg", "acilis": "o", "open": "o", "yuksek": "h", "high": "h", "dusuk": "l", "low": "l", "adet": "vol", "shares": "vol", "vol": "vol", "kaynak": "src", "source": "src"}
_KOT_AD = {"name": ("Ad", "str"), "code": ("Kod", "str"), "ccy": ("Para", "str"), "d": ("Tarih", "date"), "prev": ("Önceki kapanış", "px"), "chg": ("Fark", "chg"), "o": ("Açılış", "px"), "h": ("En yüksek", "px"), "l": ("En düşük", "px"), "vol": ("Adet", "n0"), "src": ("Kaynak", "str")}


def degerler(semboller: str, alanlar: str, kod: str = "") -> Tablo:
    """Sembollerin tek tek değerleri: satırda sembol, sütunda alan. Alan adları tarayıcınınkidir (FLDS), kotasyonun kendi alanları da olur. Bulunamayan sembolün satırı boş kalır."""
    T = lambda s: dil.t(s, kod)
    ss = [x for x in re.split(r"[,;\s]+", semboller) if x][:200]
    ks = [(x, _KOT.get(tr.fold(x)) or screen.alan(x)) for x in re.split(r"[,;\s]+", alanlar) if x][:40]
    bad = [x for x, k in ks if not k]
    if bad or not ks:
        raise UserError(f"“{bad[0]}” diye bir alan yok" if bad else "Hangi alanların istendiği yazılmamış", 404, "Bütün alanlar `FLDS` ekranında; örnek: px,pct,mcap,fk,y1")
    if not ss:
        raise UserError("Hangi sembolün istendiği yazılmamış", 404, "Örnek: s=AAPL,MSFT")
    rs = []
    for s in ss:
        try:
            rs.append((s, None if expr.is_expr(s) and not inst.find(s) else inst.resolve(s)))
        except UserError as e:
            if len(ss) == 1:
                raise
            rs.append((e, None))          # type: ignore[arg-type]
    pf.live([r["sym"] for _, r in rs if r])
    cols, rows, yab = [Sutun("s", T("Sembol"))], [], any(r and r["kind"] in inst.FOREIGN for _, r in rs)
    for _, k in ks:
        ad, f = _KOT_AD[k] if k in _KOT_AD else (market.field(k, yab)[0], market.fmt_of(k)) if k not in screen.TEXT else (screen.TEXT[k], "str")
        cols.append(Sutun(dil.alan(k), T(ad), f, T(_BIRIM.get(f, ""))))
    for s, r in rs:
        x = {} if isinstance(s, UserError) else _alanlar(s, r, {k for _, k in ks})
        rows.append([Hucre(r["code"] if r else (str(s) if not isinstance(s, UserError) else re.sub(r".*“(.+?)”.*", r"\1", str(s))))] + [Hucre(x.get(k), c.f) for (_, k), c in zip(ks, cols[1:])])
    return Tablo(T("Değerler"), "table", cols, rows)


def _alanlar(s: str, r: Optional[dict], ks: Set[str]) -> Dict[str, Any]:
    q = quotes.get(r["sym"] if r else s)
    x: Dict[str, Any] = {}
    if r and r["kind"] == "EQ":
        x = dict(market.snap(True)[1].get(r["code"]) or {})
    elif r and r["kind"] in inst.FOREIGN:
        x = dict(yurtdisi.fresh(r) or {})
    if any(k not in _KOT_AD and k not in ("px", "pct") and x.get(k) is None for k in ks):          # tarayıcının fotoğrafında olmayan: endeks, döviz, maden, fon
        d, c = _ortak.live_closes(r["sym"] if r else s, tr.ymd(cal.date() - dt.timedelta(days=400)), "split" if r and r["kind"] in inst.FOREIGN else "all")
        x = {**al.levels(r["sym"] if r else s), **_ortak.rets(d, c), **{k: v for k, v in x.items() if v is not None}}
    x.update({k: q.get(k) for k in _KOT_AD}, px=q["px"], pct=q["pct"])
    if r:
        x.update(sektor=r.get("sector"), kod=r["code"], ad=r["name"])
    return x

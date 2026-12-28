"""KAP tabanlı ekranlar: KAP ICR ORT"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from .. import dil
from ..core import cal, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, NoData, UserError
from ..model import bars, fin, inst, kapx, market, metrics, pf, quotes, stats
from ..model.sahip import _day, avg as _avg, enrich as _enrich, factor as _factor, price_of, raw as _raw          # noqa: F401
from ..sources import kap as kaps
from . import REG, _sahip, fn
from . import ui as U
from ._olaydefteri import defter
from ._ortak import ago, med
from .piyasa import members

CLS = {"FR": "Finansal rapor", "ODA": "Özel durum", "DG": "Diğer", "DKB": "Borsa ve MKK", "DUY": "Borsa ve MKK", "FON": "Fon"}


def _epoch(ts: str) -> float:
    return dt.datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=cal.TZ).timestamp()


def stray(c, blocks=None):
    """Tanınmayan sözcük sessizce geçilmez. Seçenekler okunduktan sonra çağrılır; onların tanıdıkları c.args'tan çıkmıştır. Blokları olduğu gibi döndürür."""
    if c.args and not inst.listesiz():                       # liste daha inmemişken “bir BIST payı değil” demek yanlış olur
        c.other(c.args[0])
        c.warn(f"“{' '.join(c.args)[:40]}” " + ("tanınmadı, yok sayıldı." if c.r else f"bir {'BIST payı' if c.fn.opt == ('EQ',) else 'hisse ya da borsa' if any(x['label'] == 'Borsa' for x in c.controls) else 'hisse'} değil, yok sayıldı."))
    return blocks


def _universe(c) -> Optional[set]:
    """Evren denetimi; bütün borsa seçiliyse None."""
    u = c.opt("u", "Evren", [("", "Bütün borsa"), ("XU030", "BIST 30"), ("XU100", "BIST 100"), ("benim", "Benimkiler")], "", tip="Benimkiler: portföyündeki ve izleme listelerindeki hisseler")
    if u != "benim":
        return members(u)
    xs = {x for r in udb.col("SELECT syms FROM watch") for x in r.split(",")}
    try:
        xs |= {h["sym"] for h in pf.holdings()}
    except (UserError, FetchError):
        pass
    out = {x[3:] for x in xs if x.startswith("EQ:")}
    if not out:
        c.warn("Portföyünde ve izleme listelerinde hisse yok. Eklemek için `PORT` ya da `MON`.")
    return out


def _listed() -> Dict[str, dict]:
    """İşlem gören hisselerin fotoğrafı."""
    return market.snap(True)[1]


def _sub(r: dict, rec: Optional[Dict[int, dict]] = None, code: str = "") -> str:
    """Listede konunun yanında gösterilecek özet: okunmuş işlem bildiriminde işlemin kendisi, değilse KAP'taki özet. Konuyu ya da yayımlayanı yineliyorsa boş."""
    x = (rec or {}).get(r["idx"])
    if x and x["rows"]:
        return (f"{x['code']} payında " if code and x["code"] not in ("", code) else "") + _brief(x)
    s = kapx.marks(re.sub(r"\s+", " ", r["summary"] or "").strip())
    return "" if tr.fold(s) in (tr.fold(r["subject"]), tr.fold(r["title"] or "")) else s


def _brief(x: dict) -> str:
    """Okunmuş işlem bildiriminin tek satırlık özeti."""
    z = x["rows"][-1]
    if x["k"] in ("geri", "satis"):
        return f"{tr.day(z['d'], False)}: {tr.big(z.get('b') or z.get('s'))} pay {'geri alındı' if x['k'] == 'geri' else 'geri satıldı'}" + (f", {tr.fmt(z['px'])} TL" if z.get("px") else "")
    b, s = sum(r["b"] or 0 for r in x["rows"]), sum(r["s"] or 0 for r in x["rows"])
    who = kapx.pretty(x["who"] or z.get("who") or "")
    al, sat = ("aldı", "sattı") if who else ("alındı", "satıldı")
    return (f"{who}: " if who else "") + ", ".join(t for t in (f"{tr.big(b)} pay {al}" if b else "", f"{tr.big(s)}{'' if b else ' pay'} {sat}" if s else "") if t) + (f"; kalan payı {tr.pct(z['zp'], 2)}" if z.get("zp") is not None and len(x["rows"]) == 1 else "")


def _since() -> str:
    """Bugünden önceki son işlem gününün kapanış anı: bu andan sonra gelen bildirim bugünün fiyatına girer."""
    d = cal.prev_trading_day(cal.today())
    return f"{tr.iso(d)} {cal.session(d)[1].strftime('%H:%M')}"


# --- KAP -----------------------------------------------------------------------------------------------------
@fn("KAP", "Bildirimler", "Hisse", opt=inst.STOCKS, uni=True, alias=("BILDIRIM", "CF"), topics=("kap", "fin"), refresh=60, desc="Resmî bildirimler: Türkiye'de KAP akışı, konu ve metin süzgeci; ABD'de SEC bildirimlerinden olay defteri ve kırmızı bayraklar. Bildirimden sonra fiyatın yaptığı; numarayla tek bildirim", ex="THYAO KAP")
def kap_(c):
    """Tepki, bildirimden önceki son kapanıştan bildirimi fiyatlayan ilk kapanışa kadar olan değişimin XU100'e göre farkıdır. Kapanıştan sonra gelen bildirimin tepkisi ertesi gündedir."""
    if c.r and c.r["kind"] != "EQ":
        a = c.p.get("a") or ""
        s, args = _find(a)
        if c._s0 or c.code in a.split() or not mdb.val(f"SELECT 1 FROM kap k WHERE 1=1{s} LIMIT 1", *args):
            return defter(c)
        c.r, c.sym, c.code, c.rest, c.args = None, "", "", None, [x for x in a.split() if "=" not in x]          # "KAP dava": KAP'ta geçen söz New York'taki bir kod (DAVA) sanılmasın
    n = next((a for a in c.args if re.match(r"^\d{5,9}$", a)), "")
    if n:
        return _notice(c, int(n))
    return _company(c) if c.r else _market(c)


def _filters(c, imp: str) -> Tuple[int, str, str, str]:
    c.args = [y for a in c.args for y in (("finansal", "rapor") if tr.fold(a) in ("bilanco", "bilancolar") else (a,))]          # KAP'ta bilançonun adı finansal rapordur
    w = c.opt("w", "Önem", [("2", "Önemliler"), ("1", "Rutinler hariç"), ("0", "Hepsi")], imp)
    k = c.opt("k", "Konu", [("", "Bütün konular")] + [(a, n) for a, (n, _) in kapx.TOPICS.items()], "", kind="select")
    t = c.opt("t", "Tür", [("", "Bütün türler"), ("FR", "Finansal rapor"), ("ODA", "Özel durum"), ("DG", "Diğer"), ("DKB", "Borsa ve MKK")], "", kind="select")
    q = c.text("q", "Ara", " ".join(c.args), w=190)
    return int(w) if not k else 0, k, t, q


def _find(q: str) -> Tuple[str, list]:
    ws = tr.fold(q).split()
    return "".join(" AND k.fold LIKE ? ESCAPE '\\'" for _ in ws), ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in ws]


COLS = "k.idx,k.ts,k.d,k.title,k.subject,k.summary,k.cls,k.codes,k.related,k.late,k.attach,k.year,k.period"


def _keep(rows: List[dict], w: int, k: str) -> List[dict]:
    return [r for r in rows if (kapx.topic(r["subject"]) == k if k else kapx.weight(r["subject"], r["cls"]) >= w)]


def _topic_bars(rows: List[dict], pre: str, title: str = "Konu dağılımı", post: str = "") -> Optional[dict]:
    n = Counter(kapx.topic(r["subject"]) for r in rows).most_common(12)
    if len(n) < 2:
        return None
    return U.bars(title, [kapx.TOPICS[k][0] for k, _ in n], [{"name": "Bildirim", "v": [v for _, v in n], "color": 1}], f="int", horiz=True, h=max(120, 18 * len(n) + 30), cmds=[f"{pre}KAP k={k}{post}" for k, _ in n])


def _company(c):
    code = c.code
    p = c.opt("p", "Dönem", [("90", "3 ay"), ("365", "1 yıl"), ("1095", "3 yıl"), ("A", "Aralık")], "A" if "d0" in c.p or "d1" in c.p else "365")
    a, b = (c.date("d0", "Başlangıç") or ago(years=1), c.date("d1", "Bitiş") or cal.today()) if p == "A" else (ago(days=int(p)), cal.today())
    w, k, t, q = _filters(c, "1")
    busy, why = kapx.archive(code, a), kapx.trouble(f"arsiv:{code}")
    if busy:
        c.warn("Şirketin arşivdeki eski bildirimleri KAP'tan getiriliyor; bitince liste kendiliğinden uzar.")
    elif why:
        c.warn(f"Şirketin eski bildirimleri şimdi getirilemedi: {why}. Birkaç dakika sonra kendiliğinden yeniden denenir.")
    s, args = _find(q)
    every = mdb.rows(f"SELECT {COLS} FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.d BETWEEN ? AND ?{' AND k.cls=?' if t else ''}{s} ORDER BY k.idx DESC", code, a, b, *([t] if t else []), *args)
    rows, rec = _keep(every, w, k), kapx.records()
    last = mdb.val("SELECT MAX(ts) FROM kap")
    c.src("KAP", last[:10] if last else None, "", "")
    c.title = "Bildirimler"
    if not every:
        return U.note(f"{code} için bu {'süzgece' if q or t else 'döneme'} uyan kayıtlı bildirim yok." + ("" if c.r["active"] or q else " Hisse artık işlem görmüyor."))
    d, px, bx = kapx.prices(code, min(r["d"] for r in every) - 200)
    out, by, hit = [], {}, []
    for r in rows:
        x, y = kapx.move(d, px, bx, r["ts"])
        own = code in (r["codes"] or "").split(",")
        by.setdefault(kapx.topic(r["subject"]), []).append((r["ts"], y))
        if y is not None:
            hit.append((abs(y), y, r))
        out.append({"ts": _epoch(r["ts"]), "subject": U.cell(r["subject"], "" if own else f"Bildirimi yapan: {r['title']}"), "sum": _sub(r, rec, code) or ("" if own or r["cls"] == "DKB" else r["title"]), "cls": CLS.get(r["cls"], r["cls"]), "x": x, "y": y,
                    "att": r["attach"] or None, "_cmd": f"KAP {r['idx']}", "_s": "b" if kapx.weight(r["subject"], r["cls"]) == 2 and w < 2 else ""})
    ts = lambda k: next((r for r in every if kapx.topic(r["subject"]) == k and r["cls"] != "DKB"), None)
    fr, dv, top = ts("rapor"), ts("temettu"), max(hit, key=lambda h: h[0], default=None)
    ms = _months(every, a, b)
    full = [n for _, n, _ in ms[1:-1]]
    tiles = U.tiles([("Bildirim", len(every), "int", f"ayda medyan {tr.fmt(stats.median(full), 0)}" if len(full) >= 3 else None, "str", "Dönemdeki bütün bildirimler; önem süzgecinden önce"),
                     ("Önemli bildirim", sum(1 for r in every if kapx.weight(r["subject"], r["cls"]) == 2), "int", None, "", "Finansal rapor, yeni iş, temettü, sermaye işlemi, birleşme, dava, tedbir, beklenti ve özel durum açıklamaları"),
                     ("En sert tepki", top[1], "pct", f"{tr.day(top[2]['d'])} · {tr.shorten(top[2]['subject'], 40)}", "str", "Bildirim sonrası ilk kapanışta XU100'e göre fark", f"KAP {top[2]['idx']}") if top else None,
                     ("Son finansal rapor", fr["d"] if fr else None, "date", f"{fin.label(kapx.donem(fr))} dönemi" if fr and kapx.donem(fr) else None, "str", "", f"{code} ERN"),
                     ("Son temettü bildirimi", dv["d"] if dv else None, "date", None, "str", "", f"{code} DVD")])
    share = lambda v: 100 * sum(1 for y in v if y > 0) / len(v) if len(v) >= 5 else None
    tab = [{"k": U.cell(kapx.TOPICS[t_][0], cmd=f"{code} KAP k={t_}"), "n": len(v), "ts": _epoch(v[0][0]), "m": med(y for _, y in v), "ab": med(abs(y) for _, y in v if y is not None), "up": share([y for _, y in v if y is not None])} for t_, v in by.items()]
    blocks = [tiles]
    if len(tab) > 1 and not k:
        x = U.table("Hangi konu fiyatı oynatıyor", [U.col("k", "Konu"), U.col("n", "Adet", "int"), U.col("ts", "Son", "dt"), U.col("m", "Medyan tepki", "pct", tip="Bildirim sonrası ilk kapanışta XU100'e göre fark"),
                                                    U.col("ab", "Medyan büyüklük", "pc", tip="Yönüne bakılmaksızın tepkinin büyüklüğü"), U.col("up", "Artıda", "pc", tip="Tepkisi artı olan bildirimlerin payı; en az 5 bildirimde", dec=0)],
                    tab, sort=["n", -1], search=False, limit=12, note="Aynı güne birden çok bildirim düşebilir; tepki tek başına nedenini göstermez.")
        blocks.append(U.row(x, _month_bars(ms), w=(3, 2)) if len(ms) >= 4 else x)
    out_ = len(every) - len(rows)
    blocks.append(U.table(f"{len(rows)} bildirim" + (f", {out_} tanesi süzgeç dışında" if out_ else ""), [U.col("ts", "Zaman", "dt", al="l"), U.col("subject", "Konu", w="wide"), U.col("sum", "Özet", w="wide"), U.col("cls", "Tür"), U.col("x", "Tepki", "pct", tip="Bildirimden önceki son kapanıştan sonraki ilk kapanışa"),
                                                    U.col("y", "XU100'e göre", "pct"), U.col("att", "Ek", "int")], out, limit=200, empty="Bu süzgece uyan bildirim yok", search=False,
                          note="Satıra tıklayınca bildirimin kendisi açılır. Kapanıştan sonra gelen bildirimin tepkisi sonraki kapanışta belli olur."))
    return blocks


def _months(rows: List[dict], a: int, b: int) -> List[Tuple[int, int, int]]:
    """[(ay, bütün bildirimler, önemliler)]"""
    n = Counter(r["d"] // 100 for r in rows)
    m = Counter(r["d"] // 100 for r in rows if kapx.weight(r["subject"], r["cls"]) == 2)
    out, x = [], a // 100
    while x <= b // 100:
        out.append((x, n[x], m[x]))
        x = x + 1 if x % 100 < 12 else x + 89
    return out


def _month_bars(ms: List[Tuple[int, int, int]]) -> dict:
    ms = ms[-36:]
    return U.bars("Aylık bildirim sayısı", [tr.month(m, True) for m, _, _ in ms], [{"name": "Önemli", "v": [y for _, _, y in ms], "color": 1}, {"name": "Öteki", "v": [x - y for _, x, y in ms], "color": 2}], f="int", stack=True, h=190)


def _market(c):
    ms = _universe(c)
    p = c.opt("p", "Dönem", [("0", "Bugün"), ("7", "1 hafta"), ("30", "1 ay"), ("400", "Bütün arşiv"), ("A", "Aralık")], "A" if "d0" in c.p or "d1" in c.p else "7" if c.args or any(c.p.get(x) for x in "qk") or c.p.get("u") == "benim" else "0")
    last = mdb.val("SELECT MAX(d) FROM kap")
    if not last:
        raise NoData("KAP arşivi henüz boş", "İlk bildirimler birkaç dakika içinde gelir; ilerlemeyi `SRC` ekranından izleyebilirsin.")
    at, b = "", cal.today()
    if p == "A":
        a, b = c.date("d0", "Başlangıç") or ago(days=30), c.date("d1", "Bitiş") or b
    elif p == "0":
        at = _since()
        a = tr.ymd(at[:10])
    else:
        a = ago(days=int(p))
    w, k, t, q = _filters(c, "2")
    only = c.flag("bist", "Yalnız işlem gören hisseler", True)
    s, args = _find(q)
    every = mdb.rows(f"SELECT {COLS} FROM kap k WHERE k.d BETWEEN ? AND ? AND k.ts>=?{' AND k.cls=?' if t else ''}{s} ORDER BY k.idx DESC", a, b, at, *([t] if t else []), *args)
    sn, rec = _listed(), kapx.records()
    for r in every:
        cs = [x for x in (r["codes"] or "").split(",") + (r["related"] or "").split(",") if x]
        r["cs"] = [x for x in dict.fromkeys(cs) if x in sn]
    if only:
        every = [r for r in every if r["cs"]]
    if ms is not None:
        every = [r for r in every if ms.intersection(r["cs"])]
    rows = _keep(every, w, k)
    c.src("KAP", last, "", "")
    first, P, bench = mdb.val("SELECT MIN(d) FROM kap"), None, None
    if rows and p != "0":
        try:
            P = market.panel(130)
            bench = market.bench_col(P)
        except UserError:
            pass
    out = []
    for r in rows[:600]:
        code = r["cs"][0] if r["cs"] else ""
        y = kapx.move(P.days, P.T[code], bench, r["ts"])[1] if P and code and P.C.get(code) else None
        out.append({"ts": _epoch(r["ts"]), "code": U.cell(code, sym="EQ:" + code, n=", ".join(r["cs"][:12]) if len(r["cs"]) > 1 else "") if code else None, "who": inst.get("EQ:" + code)["name"] if code else r["title"], "subject": r["subject"], "sum": _sub(r, rec, code),
                    "pct": sn[code].get("pct") if code else None, "y": y, "_cmd": f"KAP {r['idx']}"})
    n = Counter(kapx.topic(r["subject"]) for r in every)
    big = [r for r in every if kapx.weight(r["subject"], r["cls"]) == 2]
    who = Counter(x for r in big for x in r["cs"][:1]).most_common(1)
    span = "" if p in ("0", "A") else f" p={p}"
    tiles = U.tiles([("Bildirim", len(every), "int", f"{tr.fmt(len(big), 0)} önemli", "str", f"{tr.day(a)} – {tr.day(b)}"), ("Finansal rapor", n["rapor"], "int", None, "", "", "ERN"), ("Yeni iş ve ihale", n["is"], "int", None, "", "", "KAP k=is" + span), ("Temettü", n["temettu"], "int", None, "", "", "DVD"),
                     ("Geri alım ve pay işlemi", n["geri"] + n["islem"], "int", None, "", "", "ICR"), ("En çok bildirim", who[0][0], "str", f"{who[0][1]} önemli bildirim", "str", "", f"{who[0][0]} KAP") if who else None])
    if p != "0" and a < first:
        c.warn(f"Piyasa geneli arşiv {tr.day(first)} gününde başlıyor. Bir şirketin daha eski bildirimleri kendi listesinde yıl yıl getirilir: THYAO KAP")
    head = f"{len(rows)} bildirim" + (", son 600'ü" if len(rows) > 600 else "") + (f" · {tr.day(a, False)} {at[11:]} kapanışından beri" if at else "")
    cols = [U.col("ts", "Zaman", "dt", al="l"), U.col("code", "Kod", "sym"), U.col("who", "Şirket"), U.col("subject", "Konu", w="wide"), U.col("sum", "Özet", w="wide"), U.col("pct", "Son gün", "pct", tip="Hissenin son işlem günündeki değişimi")]
    if P:
        cols.append(U.col("y", "Tepki", "pct", tip="Bildirim sonrası ilk kapanışta XU100'e göre fark; kapanış henüz yoksa boş"))
    x = inst.find(q) if q and not rows else None
    x = x if x and x["kind"] in inst.FOREIGN and tr.fold(q) == tr.fold(x["code"]) else None
    tab = U.table(head, cols, out, limit=150, search=False, empty=f"{x['code']} ({x['name']}) yabancı hisse; KAP'a bildirim göndermez. Kendi bildirimleri: `{x['sym']} KAP` · Haberleri: `{x['code']} N`" if x else "Bu süzgece uyan bildirim yok; önem ya da dönem süzgecini genişletebilirsin",
                  note="Satıra tıklayınca bildirimin kendisi açılır. Önemliler: finansal rapor, yeni iş, temettü, sermaye işlemi, birleşme, dava, tedbir, beklenti ve özel durum açıklamaları.")
    side = _topic_bars(every, "", "Konu dağılımı", span)
    return [tiles, U.row(tab, side, w=(4, 1)) if side else tab]


# --- tek bildirim --------------------------------------------------------------------------------------------
_LONG = 400


def _flat(cols: List[str], rows: List[List[str]]) -> Tuple[List[str], List[List[str]]]:
    """Az satırlı geniş tabloyu yan yatırır: başlıklar satır olur."""
    if len(rows) > 2 or len(cols) < 5:
        return cols, rows
    g = lambda r, i: r[i] if i < len(r) else ""
    return ["Alan"] + [g(r, 0) if tr.fold(g(r, 0)).strip("- ") else "" for r in rows], [[c] + [g(r, i) for r in rows] for i, c in enumerate(cols) if i and any(tr.fold(g(r, i)) not in kapx._BLANK for r in rows)]


def _short(h: str) -> str:
    """Finansal tablo sütun başlığı: “Cari Dönem 01.01.2026 - 30.09.2026” → “01.01–30.09.2026”, “Önceki Dönem 31.12.2025 · TP” → “31.12.2025 TP”"""
    h = re.sub(r"\s+", " ", h).strip()
    x = re.sub(r"(\d\d\.\d\d)\.(\d{4}) ?- ?(\d\d\.\d\d)\.\2", r"\1–\3.\2", h)
    m = re.match(r"(?:Cari|Önceki) Dönem(?: 3 Aylık)? ?(\d\d\..*)$", x)
    return re.sub(r" ?· ?", " ", m.group(1)) if m else x


def _grid(title: str, head: List[str], rows: List[List[str]], limit: int) -> dict:
    n = max([len(head)] + [len(r) for r in rows])
    head = [_short(h) for h in head] + [""] * (n - len(head))
    head, rows = _flat(head, rows)
    n = max([len(head)] + [len(r) for r in rows])
    val = lambda i: [r[i] for r in rows if i < len(r) and tr.fold(r[i]) not in kapx._BLANK]
    long, cols = sum(map(len, head)) > 130, []
    for i in range(n):
        h, v = head[i] if i < len(head) else "", val(i)
        num = bool(v) and sum(1 for x in v if kapx.num(x) is not None) * 2 > len(v)
        cut = long and len(h) > 26
        cols.append(U.col(f"c{i}", (h[:24].rstrip(" -(/") + "…" if cut else h) or ("Kalem" if not i and any(head) else ""), al="r" if num and i else "l", w="wide" if not num and max(map(len, v), default=0) > 40 else "", tip=h if cut else ""))
    return U.table(title, cols, [{f"c{i}": x for i, x in enumerate(r)} for r in rows[:_LONG]], nosort=True, limit=limit, search=False)


def body_blocks(x: dict) -> List[dict]:
    """Bildirim gövdesini ekran bloklarına çevirir; başlık kendinden sonraki bloğun adı olur."""
    out: List[dict] = []
    title, ps, tabs, fr = "", [], 0, x["cls"] == "FR"

    def flush():
        nonlocal title, ps
        if ps:
            out.append(U.text(title, "\n\n".join(ps) if max(map(len, ps)) > 200 else "\n".join(ps)))
            title, ps = "", []
    for b in x["body"]:
        if b["t"] == "h":
            flush()
            title = b["x"]
        elif b["t"] == "p":
            ps.append(b["x"])
        elif fr and tabs >= 4:
            tabs += b["t"] == "tb"
        elif b["t"] == "kv":
            flush()
            xs = [(k.rstrip(" :"), v) for k, v in b["x"] if v and tr.fold(v) not in kapx._BLANK]
            if any(len(v) > 90 for _, v in xs):
                out.append(U.table(title, [U.col("k", "Alan"), U.col("v", "Açıklama", w="wide")], [{"k": k, "v": v} for k, v in xs], nosort=True, search=False, csv=False))
                title = ""
            elif xs:
                out.append(U.kv(title, [(k, v, "str") for k, v in xs], cols=2))
                title = ""
        elif b["t"] == "tb":
            flush()
            tabs += 1
            rows = [r for r in b["x"] if not fr or any(tr.fold(v) not in kapx._BLANK and kapx.num(v) != 0 for v in r[1:])]
            if len(rows) == 1 and len(b["h"]) >= 5:      # tek satırlık geniş tablo alan listesi olarak okunur
                r = rows[0]
                out.append(U.kv(" · ".join(x for x in (title, r[0]) if x.strip("- ")), [(h, v, "str") for h, v in zip(b["h"][1:], r[1:]) if tr.fold(v) not in kapx._BLANK], cols=2))
            elif rows:
                out.append(_grid(title, b["h"], rows, 25 if fr else 60))
            title = ""
    flush()
    if fr and tabs > 4:
        out.append(U.note(f"Raporun ilk 4 tablosu gösteriliyor ({tabs} tablo var), boş ve sıfır satırlar çıkarıldı. Bütün kalemler özgün sayfada."))
    return out


def _deal_block(rec: dict) -> Optional[dict]:
    """Okunan işlemlerin özeti."""
    rs = rec["rows"]
    if not rs:
        return None
    b, s = sum(r.get("b") or 0 for r in rs), sum(r.get("s") or 0 for r in rs)
    v = [((r.get("b") or 0) + (r.get("s") or 0), price_of(rec["code"], r)[0]) for r in rs]
    amt = sum(q * p for q, p in v) if all(p for _, p in v) else None
    z, own = rs[-1], rec["role"] == "sirket"
    return U.tiles([("Şirketin kendi payı" if own else "İşlemi yapan", {"geri": "Geri alım", "satis": "Geri satış"}.get(rec["k"], "Şirketin kendisi") if own else kapx.ROLES.get(rec["role"], ""), "str", kapx.pretty(rec["who"]) or "adı belirtilmemiş", "str"),
                    ("Alınan pay", b, "big", f"{len({r['d'] for r in rs})} işlem günü" if len({r["d"] for r in rs}) > 1 else tr.day(z["d"]), "str") if b else None, ("Satılan pay", s, "big", tr.day(z["d"]), "str") if s else None,
                    ("İşlem tutarı, TL", amt, "big", "ortalama " + tr.fmt(amt / (b + s), 2 if amt / (b + s) >= 1 else 4) + " TL" if amt and b + s else None, "str"),
                    ("Kalan pay oranı", U.cell(z["zp"]), "pc", None if z.get("ap") is None else f"önce {tr.pct(z['ap'], 2)}", "str") if z.get("zp") is not None else None,
                    ("Bütün işlemler", "ICR", "str", "geri alım ve ortak işlemleri", "str", "", f"{rec['code']} ICR" if rec["code"] else "ICR")])


def _notice(c, idx: int):
    c.topics, c.refresh = [], 0
    r = mdb.row(f"SELECT {COLS} FROM kap k WHERE k.idx=?", idx)
    url, x = f"{kaps.BASE}/Bildirim/{idx}", None
    try:
        x = c.cached(f"kapn{kapx.VER}:{idx}", 86400 * 3650, lambda: kapx.load(idx), src="KAP")
    except FetchError as e:
        if not r:
            raise NoData(f"{idx} numaralı bildirim açılamadı", e.message())
        c.warn(f"Bildirimin metni indirilemedi: {e.message()}. Listedeki kısa bilgiler gösteriliyor.")
    if x is None:
        x = {"idx": idx, "ts": r["ts"], "title": r["title"], "subject": r["subject"], "summary": r["summary"] or "", "cls": r["cls"], "codes": (r["codes"] or "").split(","), "related": (r["related"] or "").split(","), "flags": [], "body": [], "files": [],
             "year": r["year"], "period": r["period"], "funds": [], "late": r["late"], "cut": False}
    eq = lambda cs: [a for a in dict.fromkeys(cs) if a and inst.get("EQ:" + a)]
    own, rel = eq(x["codes"]), eq(x["related"])
    code = c.code or (x.get("rec") or {}).get("code") or (own + rel + [""])[0]
    c.title, c.sub = f"Bildirim {idx}", x["subject"]
    k = kapx.topic(x["subject"])
    head = [("Şirket" if own else "Yayımlayan", kapx.pretty(x["title"]), "str", "", "", f"{own[0]} DES" if own else None), ("Kod", ", ".join(own), "str", "", "", f"{own[0]} KAP") if own else None, ("Konu", x["subject"], "str", "", "", f"{own[0] if own else ''} KAP k={k}".strip()),
            ("Zaman", _epoch(x["ts"]), "dt"), ("Tür", CLS.get(x["cls"], x["cls"]), "str"), ("Dönem", f"{x['year']}/{x['period']}" if x.get("year") and x.get("period") and x["cls"] == "FR" else None, "str") if x["cls"] == "FR" else None,
            ("Kapsam", x.get("scope"), "str") if x.get("scope") else None, ("Denetçi", (x.get("audit") or {}).get("firm"), "str") if (x.get("audit") or {}).get("firm") else None,
            ("İlgili hisseler", ", ".join(rel), "str", "", "", f"{rel[0]} DES") if rel else None, ("İlgili fonlar", ", ".join(x["funds"][:20]) + (f" ve {len(x['funds']) - 20} fon" if len(x["funds"]) > 20 else ""), "str") if x["funds"] else None,
            ("Nitelik", ", ".join(x["flags"] + (["Geç bildirim"] if x["late"] else [])), "str", "", "warn") if x["flags"] or x["late"] else None, ("Özgün sayfa", U.cell("KAP'ta aç", url=url), "str")]
    out: List[Any] = [U.kv(x["summary"] if tr.fold(x["summary"]) != tr.fold(x["subject"]) else "", [h for h in head if h], cols=3)]
    rec = x.get("rec")
    if rec:
        b = _deal_block(rec)
        out.append(b or U.note(f"{rec['err'] or 'İşlem satırı yok'}. Ayrıntı aşağıdaki metinde ya da ekte." if rec["err"] or rec["k"] != "geri" else "Bildirimde henüz işlem yok; geri alım programının kararı açıklanmış.", "warn" if rec["err"] else "info"))
    if x["cls"] == "FR" and own:
        out.append(U.note(f"Raporun oranları ve dönem karşılaştırması: `{own[0]} FA` · açıklanma günündeki tepki ve önceki dönemler: `{own[0]} ERN`"))
    if code:
        out.append(_reaction(c, code, x["ts"]))
    out += body_blocks(x)
    if x.get("cut"):
        out.append(U.note("Bildirim çok uzun; tablolar kısaltıldı. Tamamı özgün sayfada.", "warn"))
    if (x.get("audit") or {}).get("text"):
        out.append(U.text("Denetçi görüşü", x["audit"]["text"][:6000]))
    if x["files"]:
        out.append(U.table("Ekler", [U.col("n", "Dosya", w="wide"), U.col("e", "Tür")], [{"n": U.cell(f["name"], url=kapx.file_url(f["id"])), "e": f["ext"].upper()} for f in x["files"]], nosort=True, search=False, csv=False))
    out.append(_neighbours(code, idx, x["subject"]))
    return [b for b in out if b]


def _reaction(c, code: str, ts: str) -> Optional[dict]:
    d, px, b = kapx.prices(code, tr.ymd(tr.to_date(kapx.day_of(ts)) - dt.timedelta(days=60)))
    if not d:
        return None
    i = kapx.first_index(d, ts)
    if i < 1:
        return None
    if i >= len(d):
        return U.note(f"{code} fiyatının tepkisi henüz belli değil: bildirim {tr.day(d[-1])} kapanışından sonra geldi, ilk kapanışla birlikte burada yazılır.")
    rel = lambda y: "" if y is None else f"XU100'e göre {tr.pct(y, 2, True)}"
    rows = [(f"{n} işlem günü sonra" if n > 1 else f"{code}, ilk kapanış", kapx.move(d, px, b, ts, n), d[min(i + n - 1, len(d) - 1)]) for n in (1, 5, 20)]
    pre, old = (px[i - 1] / px[max(0, i - 6)] - 1) * 100 if i >= 6 else None, b[max(0, i - 6)]
    prx = ((1 + pre / 100) / (b[i - 1] / old) - 1) * 100 if pre is not None and old and b[i - 1] else None
    return U.tiles([("Önceki 5 işlem günü", pre, "pct", rel(prx), "str", "Bildirimden önceki beş işlem gününün getirisi")] + [(a, v[0], "pct", rel(v[1]), "str", f"{tr.day(d[i - 1])} kapanışından {tr.day(z)} kapanışına", f"{code} GP") for a, v, z in rows if v[0] is not None])


def _neighbours(code: str, idx: int, subject: str) -> Optional[dict]:
    if not code:
        return None
    q = f"SELECT {COLS} FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND "
    a = mdb.rows(q + "k.idx>? ORDER BY k.idx LIMIT 5", code, idx)
    b = mdb.rows(q + "k.idx<? ORDER BY k.idx DESC LIMIT 5", code, idx)
    same = mdb.rows(q + "k.idx<>? AND k.subject=? ORDER BY k.idx DESC LIMIT 8", code, idx, subject)
    rec = kapx.records()
    row = lambda r, w: {"w": w, "ts": _epoch(r["ts"]), "s": r["subject"], "z": _sub(r, rec), "_cmd": f"KAP {r['idx']}"}
    cols = [U.col("w", ""), U.col("ts", "Zaman", "dt", al="l"), U.col("s", "Konu", w="wide"), U.col("z", "Özet", w="wide")]
    kw = dict(nosort=True, search=False, csv=False)
    x = U.table(f"{code}: sonraki ve önceki bildirimler", cols, [row(r, "Sonraki") for r in a[::-1]] + [row(r, "Önceki") for r in b], **kw) if a or b else None
    new = [r for r in same if r["idx"] not in {z["idx"] for z in a + b}]
    y = U.table("Aynı konudaki öteki bildirimleri", [cols[1], cols[3]], [dict(row(r, ""), z=_sub(r, rec) or r["subject"]) for r in same], **kw) if new else None
    return U.row(x, y) if x and y else x or y


# --- ICR -----------------------------------------------------------------------------------------------------
def _week(d: int) -> int:
    x = tr.to_date(d)
    return tr.ymd(x - dt.timedelta(days=x.weekday()))


GRP = (("sirket", "Şirketin kendisi", 1), ("yonetici", "Yöneticiler", 2), ("ortak", "Ortaklar", 3), ("yabanci", "Yabancı kurumlar", 4), ("kurum", "Fonlar", 5))


def _weekly(rows: List[dict], title: str, h: int = 170, cash: bool = True) -> Optional[dict]:
    """Haftalık net alış, işlemi yapana göre."""
    ws = sorted({_week(r["d"]) for r in rows if r["tl"]})
    if len(ws) < 2:
        return None
    a, z = tr.to_date(ws[0]), tr.to_date(ws[-1])
    ws = [tr.ymd(a + dt.timedelta(days=7 * i)) for i in range((z - a).days // 7 + 1)]
    cut, ws = len(ws) > 53, ws[-53:]
    pos, ss = {w: i for i, w in enumerate(ws)}, []
    for k, n, col in GRP:
        v = [0.0] * len(ws)
        for r in rows:
            if r["role"] == k and r["tl"] and _week(r["d"]) in pos:
                v[pos[_week(r["d"])]] += r["tl"]
        if any(v):
            ss.append({"name": n, "v": v, "color": col})
    if not ss:
        return None
    k = min(next(i for i in range(len(ws)) if any(s["v"][i] for s in ss)), max(0, len(ws) - 10))        # baştaki boş haftalar çizilmez
    return U.bars(title, [tr.day(w, False) for w in ws[k:]], [dict(s, v=s["v"][k:]) for s in ss], f="big", stack=True, h=h, note="Haftanın ilk günü yazılı. Artı net alış, eksi net satış, TL." + (" Son 53 hafta çizildi, eskileri tablolarda." if cut else ""))


def _who(r: dict) -> Any:
    return U.cell(kapx.pretty(r["who"]) or "Adı açıklamada geçmiyor", " · ".join(x for x in (kapx.pretty(r.get("post") or ""), r.get("note") or "") if x)[:500])


@fn("ICR", "İçeriden işlemler ve geri alım", "Hisse", opt=inst.STOCKS, uni=True, alias=("ICERIDEN", "INSIDER", "GERIALIM"), topics=("fin", "eod"), refresh=120,
    desc="Yöneticiler ve büyük ortaklar kendi hisselerini alıyor mu, satıyor mu; Borsa İstanbul'da şirketin geri alımları ve yabancı kurumlar da", ex="AAPL ICR")
def icr(c):
    """Sayılar KAP bildirimlerinin içindeki tablolardan okunur; büyük ortak ve yabancı kurum bildirimlerinde tablo PDF ekindedir. Tutar = pay × bildirimdeki fiyat; fiyat yoksa günün ağırlıklı ortalaması. Yalnız bildirim yükümlülüğü doğuran işlemler görünür."""
    if _sahip.yabanci(c):
        return stray(c, _sahip.icr(c))
    m = "TR" if c.r else _sahip.piyasa(c, _sahip.ICR_ULKE)
    if m != "TR":
        return stray(c, _sahip.icr_almanya(c) if m == "DE" else _sahip.icr_piyasa(c))
    return stray(c, _icr_one(c)) if c.r else _icr_all(c)


def _cover(c, code: str, since: int = 0) -> None:
    """Okunan bildirim oranı ve arkada süren iş."""
    busy = kapx.fill(code)
    a, n = kapx.coverage(code, since)
    c.src("KAP", (mdb.val("SELECT MAX(ts) FROM kap") or "")[:10] or None, "", f"{a}/{n} işlem bildirimi okundu" if n else "")
    if a < n:
        c.warn(f"{tr.fmt(n, 0)} işlem bildiriminin {tr.fmt(a, 0)} tanesi okundu" + (", kalanından birkaçı şimdi okunuyor." if busy else "; kalanı arka planda sırayla okunur, toplamlar o zamana kadar eksiktir."))


def _icr_one(c):
    code, q = c.code, quotes.get(c.sym)
    px, cap = q["px"], metrics.capital(code)
    g = c.opt("p", "Dönem", [("90", "3 ay"), ("365", "1 yıl"), ("0", "Tümü")], "0")
    a = ago(days=int(g)) if g != "0" else 0
    if kapx.archive(code, ago(years=2)):
        c.warn("Şirketin eski bildirimleri KAP'tan getiriliyor; önceki geri alım programları bitince eklenir.")
    _cover(c, code)
    bb = kapx.buybacks(code)
    buy = _enrich(code, [r for r in bb["rows"] if r["d"] >= a], px)
    sale = _enrich(code, [r for r in bb["sales"] if r["d"] >= a], px)
    ds = _enrich(code, kapx.deals(code, a), px)
    c.title = "İçeriden işlemler ve geri alım"
    first = mdb.val("SELECT MIN(d) FROM kap")
    if not buy and not sale and not ds:
        left, els = kapx.pending(code, 1), [k for k in inst.classes(code) if k != code and kapx.buybacks(k)["rows"]]
        if els:
            return U.note(f"{c.r['name']} geri alımlarını {els[0]} payında yapıyor: `{els[0]} ICR`")
        txt = f"{code} için okunmuş geri alım ya da ortak işlemi yok." + (" Bildirimleri şimdi okunuyor." if left else f" Arşiv {tr.day(first)} gününden başlıyor." if first else "")
        return [U.note(txt), _plans(bb, buy, px)] if bb["plans"] else U.note(txt)
    out: List[Any] = []
    net90 = lambda ks: sum(r["tl"] or 0 for r in ds if r["role"] in ks and r["d"] >= ago(days=90)) or None
    held, avg, hv = sum(r["q"] for r in buy + sale), _avg(buy), bb["held"]
    pc = sum(r["pc"] or 0 for r in buy) or None
    if hv:
        k = _factor(code, [hv["d"]])[hv["d"]] or 1
        own = ("Elindeki kendi payı", hv["n"] / k, "big", f"sermayenin {tr.pct(hv['n'] / k / cap * 100 if cap else hv['pc'], 2)}", "str", f"{tr.day(hv['d'])} bildiriminin metninde yazan toplam. Bazı şirketler yalnız son programı, bazıları öncekileri de yazar", f"KAP {hv['idx']}")
    else:
        own = ("Geri alınan pay", sum(r["qa"] for r in buy) or None, "big", f"sermayenin {tr.pct(pc, 2)}" if pc else None, "str", "Okunan programların toplamı; bölünme olduysa bugünkü pay sayısına çevrilmiş")
    n90 = [(t, net90(ks), tip) for t, ks, tip in (("Yönetici ve ortaklar", ("yonetici", "ortak"), "Artı net alış, eksi net satış"), ("Yabancı kurumlar", ("yabanci",), "%5 ve üstü pay ya da oy hakkı taşıyan, bildirim yükümlüsü kurumlar; çoğu Bank of America"), ("Fonlar", ("kurum",), "Portföy yönetim şirketleri ve emeklilik şirketleri"))]
    out.append(U.tiles([
        own if buy or hv else None,
        ("Geri alım tutarı, TL", sum(r["tl"] or 0 for r in buy), "big", f"{len({r['d'] for r in buy})} işlem günü, son {tr.day(buy[-1]['d'])}", "str", "Okunan programların toplamı") if buy else None,
        ("Ortalama geri alım fiyatı", avg, "px", (px / avg - 1) * 100 if avg and px else None, "pct", "Alttaki sayı: bugünkü fiyat ortalama maliyetin ne kadar üstünde ya da altında") if avg else None,
        ("Geri satılan pay", -sum(r["qa"] for r in sale), "big", f"son satış {tr.day(sale[-1]['d'])}", "str") if sale else None]
        + [(t + ", net", v, "big", "son 90 gün, TL", "str", tip) for t, v, tip in n90 if v is not None]))
    every = [dict(r, role="sirket") for r in buy + sale] + ds
    lo = min(r["d"] for r in every)
    h = bars.hist(c.sym, min(lo, ago(days=180)), adj="split", fresh=False)
    if h["d"]:
        ms = []
        for r in sorted(ds, key=lambda r: -abs(r["tl"] or 0))[:24]:
            ms.append((r["d"], f"{tr.shorten(kapx.pretty(r['who']) or 'Ortak', 40)}: {'alış' if r['q'] > 0 else 'satış'} {tr.fmt(abs(r['tl'] or 0) / 1e6, 1)} mn TL", "up" if r["q"] > 0 else "down"))
        dd, cc = U.thin(h["d"], h["c"], 900)
        out.append(U.line("Fiyat ve bildirilen işlemler", [U.series(code, dd, cc, kind="area", color=1)], f="px", h=210, refs=[(avg, "Ortalama geri alım")] if avg else [], marks=ms,
                          note="Dikey çizgiler ortak, yönetici ve kurum işlemleri: yeşil alış, kırmızı satış (en büyük 24 işlem)." if ms else ""))
    w = _weekly(every, "Haftalık net alış")
    if w:
        out.append(w)
    if bb["plans"]:
        out.append(_plans(bb, buy, px))
    by: Dict[str, List[dict]] = {}
    for r in ds:
        by.setdefault(kapx.key_of(r["who"]) or "?", []).append(r)
    if by:
        rows = []
        for v in by.values():
            z = max(v, key=lambda r: (r["d"], r["idx"]))
            rows.append({"who": _who(z), "role": kapx.ROLES.get(z["role"], ""), "n": len(v), "q": sum(r["q"] for r in v), "tl": sum(r["tl"] or 0 for r in v), "p": _avg(v), "now": (px / _avg(v) - 1) * 100 if _avg(v) and px else None, "zp": z.get("zp"), "d": z["d"], "_cmd": f"KAP {z['idx']}"})
        out.append(U.table("Kim ne yaptı", [U.col("who", "Ad", w="wide"), U.col("role", "Kim"), U.col("n", "İşlem", "int"), U.col("q", "Net pay", "big"), U.col("tl", "Net tutar, TL", "big"), U.col("p", "Ort. fiyat", "px"), U.col("now", "Bugüne", "pct", tip="Bugünkü fiyat ÷ ortalama işlem fiyatı − 1"),
                                            U.col("zp", "Son payı", "pc", dec=2, tip="Son bildirimdeki pay oranı"), U.col("d", "Son işlem", "date")], rows, sort=["tl", -1], search=False))
        out.append(U.table("Ortak, yönetici ve kurum işlemleri", _DEAL, [_deal_row(r) for r in ds], limit=60, search=False, note="Satıra tıklayınca bildirim açılır. Aynı işlemi hem şirket hem ortak bildirmişse bir kez yazılır."))
    if buy:
        rows = [{"d": r["d"], "q": r["q"], "p": U.cell(r["p"], r["why"]), "tl": r["tl"], "pc": r["pc"], "vs": r["vs"], "now": r["now"], "_cmd": f"KAP {r['idx']}"} for r in buy[::-1]]
        rows = [{"d": r["d"], "q": r["q"], "p": U.cell(r["p"], r["why"]), "tl": r["tl"], "pc": -(r["pc"] or 0) or None, "vs": r["vs"], "now": r["now"], "_cmd": f"KAP {r['idx']}", "_s": "down"} for r in sale[::-1]] + rows
        out.append(U.table("Geri alım işlemleri", [U.col("d", "Gün", "date", al="l"), U.col("q", "Pay", "big"), U.col("p", "Fiyat", "px"), U.col("tl", "Tutar, TL", "big"), U.col("pc", "Sermayeye oranı", "pc", dec=3), U.col("vs", "Günün hacmine oranı", "pc", tip="Alınan pay ÷ o gün borsada el değiştiren pay"),
                                                   U.col("now", "Bugüne", "pct", tip="Bugünkü fiyat ÷ işlem fiyatı − 1, bölünmeye göre düzeltilmiş")], rows, limit=60, sort=["d", -1], search=False, foot={"d": {"v": "Toplam", "f": "str"}, "q": held, "tl": sum(r["tl"] or 0 for r in buy + sale), "pc": pc}))
    if held and cap and abs(held) > cap * 0.1:
        c.warn("Şirketin elindeki kendi payı sermayenin %10'unu aşıyor görünüyor; yasal sınır %10'dur, programlar arasında çift sayım olabilir.")
    return out


_DEAL = [U.col("d", "Gün", "date", al="l"), U.col("who", "Ad", w="wide"), U.col("role", "Kim"), U.col("b", "Alış", "big"), U.col("s", "Satış", "big"), U.col("p", "Fiyat", "px"), U.col("tl", "Net tutar, TL", "big"), U.col("zp", "Kalan payı", "pc", dec=2, tip="Gün sonundaki pay oranı; fon bildirimlerinde fiili dolaşıma oran olabilir"),
         U.col("dz", "Değişim", "pp", tip="Pay oranındaki değişim, puan"), U.col("vs", "Hacme oranı", "pc", tip="Net pay ÷ o gün borsada el değiştiren pay"), U.col("now", "Bugüne", "pct", tip="Bugünkü fiyat ÷ işlem fiyatı − 1")]


def _deal_row(r: dict) -> dict:
    odd = "Bildirimdeki gün başı, gün sonu ve işlem sayıları birbirini tutmuyor" if r.get("odd") else "Tablo yok, açıklama metninden okundu" if r.get("txt") else ""
    return {"d": r["d"], "who": _who(r), "role": kapx.ROLES.get(r["role"], ""), "b": U.cell(r["b"] or None, odd, "warn" if odd else ""), "s": U.cell(r["s"] or None, odd, "warn" if odd else ""), "p": U.cell(r["p"], r["why"]), "tl": U.cell(r["tl"], c="up" if (r["tl"] or 0) > 0 else "down"),
            "zp": U.cell(r.get("zp"), "Fiili dolaşımdaki paylara oran" if r.get("float") else ""), "dz": r["zp"] - r["ap"] if r.get("zp") is not None and r.get("ap") is not None else None, "vs": r["vs"], "now": r["now"], "_cmd": f"KAP {r['idx']}"}


def _plans(bb: dict, buy: List[dict], px: Optional[float]) -> dict:
    rows = []
    for p in bb["plans"]:
        rs = [r for r in buy if r.get("pd") == p["d"]]
        tl, n, avg = sum(r["tl"] or 0 for r in rs), sum(r["q"] for r in rs), _avg(rs)
        rows.append({"d": p["d"], "type": U.cell(p.get("type") or "–", p.get("why") or ""), "span": p.get("span") or None, "bud": p.get("budget"), "max": p.get("max"), "n": n or None, "tl": tl or None, "ub": tl / p["budget"] * 100 if p.get("budget") and tl else None,
                     "un": n / p["max"] * 100 if p.get("max") and n else None, "avg": avg, "now": (px / avg - 1) * 100 if avg and px else None, "_cmd": f"KAP {p['idx']}"})
    return U.table("Geri alım programları", [U.col("d", "Karar", "date", al="l"), U.col("type", "Nitelik"), U.col("span", "Süre", w="wide"), U.col("bud", "Ayrılan fon, TL", "big"), U.col("max", "Azami pay", "big"), U.col("n", "Alınan pay", "big"), U.col("tl", "Harcanan, TL", "big"),
                                             U.col("ub", "Fonun kullanımı", "pc", dec=0, tip="Harcanan ÷ ayrılan fon"), U.col("un", "Payın kullanımı", "pc", dec=0, tip="Alınan ÷ azami pay"), U.col("avg", "Ort. fiyat", "px"), U.col("now", "Bugüne", "pct")], rows, sort=["d", -1], search=False)


def _icr_all(c):
    ms = _universe(c)
    p = c.opt("p", "Dönem", [("7", "1 hafta"), ("30", "1 ay"), ("90", "3 ay")], "30")
    g = c.opt("g", "Kim", [("", "Özet"), ("geri", "Geri alımlar"), ("ic", "Yönetici ve ortaklar"), ("yab", "Yabancı kurumlar"), ("fon", "Fonlar")], "")
    stray(c)
    a, sn, qs = ago(days=int(p)), _listed(), quotes.market()
    _cover(c, "", a)
    at = lambda k: (qs.get(k) or {}).get("px")
    bb, rows, evs = kapx.all_buybacks(), [], []
    for code, x in bb.items():
        if ms is not None and code not in ms:
            continue
        rs = _enrich(code, [r for r in x["rows"] + x["sales"] if r["d"] >= a], at(code))
        evs += [dict(r, role="sirket") for r in rs]
        b = [r for r in rs if r["q"] > 0]
        if not rs or code not in sn:
            continue
        tl, avg, raw = sum(r["tl"] or 0 for r in b), _avg(b), _raw(code)
        plan = x["plans"][0] if x["plans"] else {}
        used = sum(r["tl"] or 0 for r in _enrich(code, [r for r in x["rows"] if r.get("pd") == plan.get("d")], None)) if plan.get("budget") else 0
        vol = sum(v[2] or 0 for d, v in raw.items() if d >= a)
        rows.append({"code": code, "name": inst.get("EQ:" + code)["name"], "sector": sn[code].get("sector"), "n": len({r["d"] for r in b}), "tl": tl or None, "pc": sum(r["pc"] or 0 for r in b) or None, "vs": sum(r["q"] for r in b) / vol * 100 if vol and b else None, "avg": avg,
                     "now": (at(code) / avg - 1) * 100 if avg and at(code) else None, "ub": used / plan["budget"] * 100 if plan.get("budget") and used else None, "sold": sum(-(r["tl"] or 0) for r in rs if r["q"] < 0) or None, "d": max(r["d"] for r in rs), "m1": sn[code].get("m1")})
    ds = []
    by: Dict[str, List[dict]] = {}
    for r in kapx.deals("", a):
        if ms is None or r["code"] in ms:
            by.setdefault(r["code"], []).append(r)
    for code, rs in by.items():
        if code in sn:
            ds += _enrich(code, rs, at(code))
    ds.sort(key=lambda r: (r["d"], r["idx"]), reverse=True)
    evs += ds
    c.title = "İçeriden işlemler ve geri alım"
    if not evs:
        return U.note("Bu dönem için okunmuş işlem bildirimi yok. Bildirimler arka planda sırayla okunur; bir şirketi hemen görmek için: THYAO ICR", "warn")
    pick = {"ic": ("yonetici", "ortak"), "yab": ("yabanci",), "fon": ("kurum",)}
    net = lambda ks: sum(r["tl"] or 0 for r in ds if r["role"] in ks)
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("sector", "Sektör"), U.col("n", "Gün", "int", tip="Geri alım yapılan gün sayısı"), U.col("tl", "Tutar, TL", "big"), U.col("pc", "Sermayeye oranı", "pc", dec=3), U.col("vs", "Hacme oranı", "pc", tip="Alınan pay ÷ dönemdeki toplam işlem adedi"),
            U.col("avg", "Ort. fiyat", "px"), U.col("now", "Bugüne", "pct", tip="Bugünkü fiyat ÷ ortalama geri alım fiyatı − 1"), U.col("ub", "Fonun kullanımı", "pc", dec=0, tip="Son programda harcanan ÷ ayrılan fon"), U.col("sold", "Geri satılan, TL", "big"), U.col("m1", "Hisse, 1 ay", "pct"), U.col("d", "Son işlem", "date")]
    son = "son " + {"7": "1 hafta", "30": "1 ay", "90": "3 ay"}[p] + ", TL"
    tiles = U.tiles([("Geri alım tutarı, TL", sum(r["tl"] or 0 for r in rows) or None, "big", f"{sum(1 for r in rows if r['tl'])} şirket", "str", "Dönemde okunan geri alım bildirimlerinin toplamı"), ("Yönetici ve ortaklar, net", net(("yonetici", "ortak")) or None, "big", son, "str", "Artı net alış, eksi net satış"),
                     ("Yabancı kurumlar, net", net(("yabanci",)) or None, "big", son, "str", "%5 ve üstü pay taşıyan yabancı kurumların bildirdiği işlemler; çoğu Bank of America"), ("Fonlar, net", net(("kurum",)) or None, "big", son, "str", "Portföy yönetim şirketleri ve emeklilik şirketleri"),
                     ("Bildirilen işlem", len(ds), "int", f"{len(by)} hissede", "str")])
    if g == "geri":
        w = _weekly([r for r in evs if r["role"] == "sirket"], "Haftalık net geri alım, bütün piyasa")
        return [tiles, w, U.table("Payını geri alan şirketler", cols, rows, sort=["tl", -1], cmd="{code} ICR", limit=100)]
    if g:
        sel = [r for r in ds if r["role"] in pick[g]]
        return [tiles, _weekly(sel, "Haftalık net alış"), _net_table(sel, sn, "Hisse bazında net"), _last(sel, 120)]
    ic = [r for r in ds if r["role"] in pick["ic"]]
    kw = dict(limit=12, search=False)
    return [b for b in (tiles, _weekly(evs, "Haftalık net alış, bütün piyasa"),
                        U.table("Payını en çok geri alanlar", [x for x in cols if x["id"] in ("code", "name", "n", "tl", "pc", "vs", "avg", "now", "ub", "d")], rows, sort=["tl", -1], cmd="{code} ICR", **kw) if rows else None,
                        _net_table(ic, sn, "Yönetici ve ortakların net işlemleri", 12) if ic else None, _last(ds, 40)) if b]


def _net_table(ds: List[dict], sn: Dict[str, dict], title: str, limit: int = 60) -> dict:
    by: Dict[str, List[dict]] = {}
    for r in ds:
        by.setdefault(r["code"], []).append(r)
    rows = []
    for code, v in by.items():
        cap = metrics.capital(code)
        n = sum(r["qa"] for r in v)
        ppl = lambda s: len({kapx.key_of(r["who"]) for r in v if (r["q"] > 0) == s and r["q"]})
        rows.append({"code": code, "name": inst.get("EQ:" + code)["name"], "tl": sum(r["tl"] or 0 for r in v), "pc": n / cap * 100 if cap else None, "al": ppl(True), "sat": ppl(False), "who": kapx.pretty(max(v, key=lambda r: abs(r["tl"] or 0))["who"]) or None, "m1": sn[code].get("m1"), "d": max(r["d"] for r in v)})
    return U.table(title, [U.col("code", "Kod", "sym"), U.col("name", "Şirket"), U.col("tl", "Net tutar, TL", "big"), U.col("pc", "Sermayeye oranı", "pct", dec=3, tip="Net pay ÷ sermaye"), U.col("al", "Alan", "int"), U.col("sat", "Satan", "int"), U.col("who", "En büyük işlemi yapan", w="wide"), U.col("m1", "Hisse, 1 ay", "pct"), U.col("d", "Son işlem", "date")],
                   rows, sort=["tl", -1], cmd="{code} ICR", limit=limit, search=False, empty="Bu dönemde okunmuş işlem yok")


def _last(ds: List[dict], n: int) -> dict:
    return U.table("Son bildirilen işlemler", [U.col("d", "Gün", "date", al="l"), U.col("code", "Kod", "sym")] + _DEAL[1:], [dict(_deal_row(r), code=r["code"]) for r in ds[:400]], limit=n, search=False, note="Satıra tıklayınca bildirim açılır.")


# --- ORT -----------------------------------------------------------------------------------------------------
@fn("ORT", "Ortaklık ve yönetim", "Hisse", opt=inst.STOCKS, alias=("ORTAK", "HDS", "MGMT"), topics=("eod",), desc="Hisseyi kim tutuyor. ABD'de Buffett, Ackman gibi ünlü yatırımcıların portföyleri ve son çeyrekte ne aldıkları; BIST'te ortaklar, oy hakları, fiili dolaşım, yönetim kurulu ve iştirakler", ex="ORT Berkshire")
def ort(c):
    """Kaynak KAP şirket bilgi sayfalarıdır; bildirim yükümlülüğü yalnız %5 ve üstü paylar içindir, küçük ortaklar “Diğer” altındadır. Şirketler arası bağlar haftada bir taranan toplu tablolardan, ad eşleşmesiyle kurulur."""
    if _sahip.yabanci(c):
        return stray(c, _sahip.ort(c))
    k = None if c.r or c.p.get("q") else _sahip.unlu(c)
    if k or not c.r and not c.p.get("q") and _sahip.piyasa(c) != "TR":
        y = c.opt("y", "Yatırımcı", [("", "Hepsi")] + [(str(x.cik), dil.Ham(x.ad)) for x in _sahip.M.liste()], str(k.cik) if k else "")
        k = _sahip.M.bul(y) if y else None
        return _sahip.ort_unlu(c, k) if k else stray(c, _sahip.ort_piyasa(c))
    return stray(c, _ort_one(c)) if c.r else _ort_all(c)


REG["ICR"].uygun = _sahip.icr_var          # sekmeler ve öneriler verisi olmayan ülkenin hissesinde bu ekranları göstermesin
REG["ORT"].uygun = _sahip.ort_var

NET = "Adlar metin olarak eşleştirilir; aynı adı taşıyan farklı kişiler de aynı satırda görünebilir."


def _find_cmd(k: str) -> str:
    """Kişi ya da ortağın sayfası. Komut satırında boşluk sözcük ayırdığından ad alt çizgiyle yazılır."""
    return "ORT q=" + k.replace(" ", "_")


def _other(name: str) -> bool:
    return tr.fold(name).startswith("diger")


def _val(sn: Dict[str, dict], code: str, pc: Optional[float]) -> Optional[float]:
    m = (sn.get(code) or {}).get("mcap")
    return m * pc / 100 if m and pc else None


def _name(code: str) -> str:
    return (inst.get("EQ:" + code) or {}).get("name") or code


def _ort_one(c):
    main = inst.main_class(c.code)
    r = inst.get("EQ:" + main)
    link = (r["meta"] or {}).get("link")
    c.title, sn, W = "Ortaklık ve yönetim", _listed(), kapx.web()
    page, s = {}, {}
    if link:
        try:
            page = c.cached(f"kapg:{main}", 7 * 86400, lambda: kapx.company(link), src="KAP")
            s = kapx.sheet(page)
        except FetchError as e:
            c.warn(f"Şirket sayfası alınamadı: {e.message()}. Haftalık toplu tablodaki bilgiler gösteriliyor.")
    flo = [q for q in (s.get("dolasim") or [x for rs in kapx.table_of("dolasim")[0].values() for x in rs if x[0] in inst.classes(main)]) if q[7] is not None]
    own = s.get("ortak") or W["of"].get(main) or []
    board, subs = s.get("kurul") or W["board"].get(main) or [], s.get("istirak") or W["subs"].get(main) or []
    if not own and not board and not flo:
        raise NoData(f"{c.code} için KAP'ta ortaklık bilgisi yok", "Borsadan çıkmış şirketlerin sayfası kapatılır." if not r["active"] else "")
    px = quotes.get("EQ:" + main)["px"]
    mcap = (sn.get(main) or {}).get("mcap")
    big = sorted([o for o in own if not _other(o[0])], key=lambda o: -(o[2] or 0))
    out: List[Any] = []
    f0 = next((q for q in flo if q[0] == c.code), flo[0] if flo else None)
    ind = sum(1 for b in board if b[6])
    out.append(U.tiles([
        ("En büyük ortak", big[0][2], "pc", tr.shorten(kapx.pretty(big[0][0]), 60), "str", "Sermayedeki doğrudan payı") if big else ("En büyük ortak", "Yok", "str", "%5 ve üstü paya sahip ortak bildirilmemiş", "str"),
        ("Fiili dolaşım", f0[7], "pc", f"{tr.big(f0[6] * px)} TL değerinde" if f0[6] and px else None, "str", "MKK'nın günlük hesabı: borsada işlem gören paylardan kısıtlı olanlar düşülür") if f0 else None,
        ("Yönetim kurulu", len(board), "int", f"{ind} bağımsız, {sum(1 for b in board if b[5])} icrada görevli", "str") if board else None,
        ("Bildirilen iştirak", len(subs), "int", "bağlı ortaklık ve iştirakler", "str") if subs else None,
        ("Piyasa değeri", mcap, "big", None, "", "Bütün pay grupları", f"{c.code} DES"),
        ("İçeriden işlemler", "ICR", "str", "alım satımlar ve geri alım", "str", "", f"{c.code} ICR")]))
    out.append(_owners(own, W, sn, mcap, main))
    n = _stakes(main, r, subs, W, sn, mcap)
    if n:
        out.append(n)
    if board:
        rows = []
        for b in sorted(board, key=lambda b: (0 if tr.fold(b[2]).startswith("yonetim kurulu baskani") else 1 if "baskan" in tr.fold(b[2]) else 2, b[4] or 0)):
            k = kapx.key_of(b[0])
            els = [x for x in dict.fromkeys(q[0] for q in W["sits"].get(k, [])) if x != main]
            rows.append({"n": U.cell(kapx.pretty(b[0]), b[8], cmd=_find_cmd(k) if els else None), "t": kapx.pretty(b[2]) + (f" ({kapx.pretty(b[1])} adına)" if kapx.key_of(b[1]) not in ("", k) else ""), "p": b[3], "d": b[4], "y": round((cal.date() - tr.to_date(b[4])).days / 365.25, 1) if b[4] and b[4] <= cal.today() else None, "i": "Bağımsız" if b[6] else "İcrada görevli" if b[5] else "", "pc": b[7] or None, "k": b[9] if len(b) > 9 else "", "o": ", ".join(els)})
        out.append(U.table("Yönetim kurulu", [U.col("n", "Ad", w="wide", tip="Üzerine gelince şirket dışındaki görevleri"), U.col("t", "Görev", w="wide" if any(b[1] for b in board) else ""), U.col("p", "Meslek"), U.col("d", "İlk seçilme", "date"), U.col("y", "Yıl", "n1", tip="İlk seçilmeden bugüne"), U.col("i", "Nitelik"), U.col("pc", "Payı", "pc", dec=2) if any(x["pc"] for x in rows) else None, U.col("k", "Komiteler", w="wide"),
                                              U.col("o", "Öteki borsa şirketleri", w="wide", tip="Aynı adın yönetim kurulunda göründüğü öteki borsa şirketleri") if any(x["o"] for x in rows) else None], rows, nosort=True, search=False, limit=30, note=NET if any(x["o"] for x in rows) else ""))
    links = _links(main, own, board, W, sn, kapx.key_of((r["meta"] or {}).get("title") or r["name"]))
    if links:
        out.append(links)
    if s.get("yonetici"):
        out.append(U.table("Yönetimde söz sahibi olanlar", [U.col("n", "Ad"), U.col("t", "Görev", w="wide"), U.col("p", "Meslek"), U.col("o", "Şirket dışındaki görevleri", w="wide")],
                           [{"n": kapx.pretty(m[0]), "t": kapx.pretty(m[1]), "p": m[2], "o": m[3]} for m in s["yonetici"]], nosort=True, search=False, limit=12))
    out += _float(c.code, main, flo, px) + _groups(s) + _about(main, page, s, r)
    if not W["own"]:
        c.warn("Şirketler arası bağlar haftalık taramadan sonra eklenir.")
    return out


def _owners(own: List[list], W: dict, sn: Dict[str, dict], mcap: Optional[float], main: str) -> Any:
    if not own:
        return U.note("KAP'ta ortaklık tablosu boş.")
    rows = []
    for o in sorted(own, key=lambda o: (_other(o[0]), -(o[2] or 0))):
        k, d = kapx.key_of(o[0]), _other(o[0])
        code = "" if d else W["code"].get(k, "")
        els = [x for x in W["own"].get(k, []) if x[0] != main] if not d else []
        rows.append({"n": U.cell("Diğer ortaklar" if d else kapx.pretty(o[0]), cmd=f"{code} ORT" if code else _find_cmd(k) if els else None), "c": U.cell(code, sym="EQ:" + code) if code else None, "q": o[1], "pc": o[2], "v": o[3], "tl": mcap * o[2] / 100 if mcap and o[2] else None, "els": ", ".join(x[0] for x in sorted(els, key=lambda x: -(_val(sn, x[0], x[1]) or 0))[:8]), "_s": "i1" if d else ""})
    t = U.table("Ortaklar", [U.col("n", "Ortak", w="wide"), U.col("c", "Kod", "sym"), U.col("q", "Pay", "big"), U.col("pc", "Sermaye", "pc", dec=2), U.col("v", "Oy hakkı", "pc", dec=2), U.col("tl", "Değeri, TL", "big", tip="Pay oranı × piyasa değeri"), U.col("els", "Öteki borsa şirketleri", w="wide", tip="Aynı ortağın bildirildiği öteki borsa şirketleri, değeri büyük olan önce")], rows, nosort=True, search=False, limit=30)
    xs = [o for o in sorted(own, key=lambda o: (_other(o[0]), -(o[2] or 0))) if o[2]][:9]
    if len(xs) < 2:
        return t
    two = any(o[3] is not None and abs(o[3] - o[2]) > 0.5 for o in xs)
    ss = [{"name": "Sermaye", "v": [o[2] for o in xs], "color": 1}] + ([{"name": "Oy hakkı", "v": [o[3] for o in xs], "color": 2}] if two else [])
    return U.row(t, U.bars("Sermaye ve oy dağılımı, %" if two else "Sermaye dağılımı, %", ["Diğer" if _other(o[0]) else tr.shorten(kapx.pretty(o[0]), 27) for o in xs], ss, f="pc", horiz=True, h=max(130, (34 if two else 24) * len(xs) + 30)), w=(3, 2))


def _stakes(main: str, r: dict, subs: List[list], W: dict, sn: Dict[str, dict], mcap: Optional[float]) -> Optional[dict]:
    """Şirketin öteki borsa şirketlerindeki payları ve bütün iştirakleri."""
    me = kapx.key_of((r["meta"] or {}).get("title") or r["name"])
    st = {k: pc for k, pc, *_ in W["own"].get(me, []) if k != main}
    used = {}
    for x in subs:
        k = W["code"].get(kapx.key_of(x[0]))
        if k and k != main:
            used[x[0]] = k
            if x[5]:
                st.setdefault(k, x[5])
    blocks = []
    if st:
        rows = [{"code": U.cell(k, sym="EQ:" + k), "n": _name(k), "pc": pc, "tl": _val(sn, k, pc), "w": 100 * _val(sn, k, pc) / mcap if mcap and _val(sn, k, pc) else None, "pct": (sn.get(k) or {}).get("pct"), "m1": (sn.get(k) or {}).get("m1"), "y1": (sn.get(k) or {}).get("y1"), "_cmd": f"{k} ORT"} for k, pc in st.items()]
        tot = sum(x["tl"] or 0 for x in rows)
        blocks.append(U.table("Borsadaki iştirakleri", [U.col("code", "Kod", "sym"), U.col("n", "Şirket"), U.col("pc", "Payı", "pc", dec=2), U.col("tl", "Payın değeri, TL", "big"), U.col("w", "Kendi değerine oranı", "pc", tip="Payın piyasa değeri ÷ bu şirketin piyasa değeri"), U.col("pct", "Gün", "pct"), U.col("m1", "1 ay", "pct"), U.col("y1", "1 yıl", "pct")], rows, sort=["tl", -1], search=False, limit=20,
                              foot={"n": "Toplam", "tl": tot, "w": 100 * tot / mcap if mcap else None}, note="Yalnız doğrudan bildirilen paylar. Borsada olmayan iştirakler, nakit ve borç dahil değildir; oran tek başına ucuzluk ölçüsü olmaz."))
    if subs:
        rows = [{"n": U.cell(kapx.pretty(x[0]), x[1], cmd=f"{used[x[0]]} ORT" if x[0] in used else None), "a": kapx.pretty(x[1]), "pc": x[5], "cap": x[2], "ccy": x[4], "own": x[3], "rel": kapx.pretty(x[6])} for x in subs]
        blocks.append(U.table("Bağlı ortaklıklar ve iştirakler", [U.col("n", "Şirket", w="wide"), U.col("a", "Faaliyet", w="wide"), U.col("pc", "Payı", "pc", dec=2), U.col("cap", "Sermayesi", "big"), U.col("own", "Payın nominali", "big"), U.col("ccy", "Para"), U.col("rel", "İlişki")], rows, sort=["pc", -1], limit=15, search=len(rows) > 25))
    return {"t": "stack", "blocks": blocks} if len(blocks) > 1 else blocks[0] if blocks else None


def _links(main: str, own: List[list], board: List[list], W: dict, sn: Dict[str, dict], me: str) -> Optional[dict]:
    """Ortağı ya da yönetim kurulu üyesi ortak olan borsa şirketleri."""
    by: Dict[str, dict] = {}
    for o in own:
        if _other(o[0]) or not o[2]:
            continue
        k = kapx.key_of(o[0])
        for x in W["own"].get(k, []):
            if x[0] != main:
                by.setdefault(x[0], {"o": [], "b": []})["o"].append((x[1], f"{tr.shorten(kapx.pretty(o[0]), 48)} {tr.pct(x[1], 1)}"))
    for b in board:
        for x in W["sits"].get(kapx.key_of(b[0]), []):
            if x[0] != main:
                ns = by.setdefault(x[0], {"o": [], "b": []})["b"]
                if kapx.pretty(b[0]) not in ns:
                    ns.append(kapx.pretty(b[0]))
    for x in W["own"].get(me, []):
        if x[0] in by:
            by[x[0]]["o"].append((100 + x[1], f"kendi iştiraki {tr.pct(x[1], 1)}"))
    if not by:
        return None
    rows = [{"code": U.cell(k, sym="EQ:" + k), "n": _name(k), "sec": (sn.get(k) or {}).get("sector"), "o": ", ".join(t for _, t in sorted(v["o"], reverse=True)[:3]), "nb": len(v["b"]) or None, "b": ", ".join(v["b"][:6]) + (f" ve {len(v['b']) - 6} kişi" if len(v["b"]) > 6 else ""), "mcap": (sn.get(k) or {}).get("mcap"),
             "z": max([p for p, _ in v["o"]] or [0]) + 8 * len(v["b"]), "_cmd": f"{k} ORT"} for k, v in by.items()]
    rows.sort(key=lambda x: -x.pop("z"))
    return U.table("Bağlantılı borsa şirketleri", [U.col("code", "Kod", "sym"), U.col("n", "Şirket"), U.col("sec", "Sektör"), U.col("o", "Aynı ortak ve oradaki payı", w="wide"), U.col("nb", "Ortak üye", "int", tip="Her iki yönetim kurulunda da adı geçen kişi sayısı"), U.col("b", "Kimler", w="wide"), U.col("mcap", "Piyasa değeri", "big")],
                   rows, nosort=False, limit=15, search=False, note="Bağı en güçlü olan önce: ortağın payı ve paylaşılan yönetici sayısı. " + NET)


def _float(code: str, main: str, flo: List[list], px: Optional[float]) -> List[dict]:
    if not flo:
        return []
    rows = [{"c": U.cell(q[0], sym="EQ:" + q[0]), "all": q[1], "no": q[2], "yes": q[3], "x": (q[4] or 0) + (q[5] or 0) or None, "f": q[6], "pc": q[7], "tl": q[6] * px if q[6] and px and q[0] == main else None} for q in flo]
    t = U.table("Fiili dolaşım", [U.col("c", "Kod", "sym"), U.col("all", "Toplam pay", "big"), U.col("no", "Borsada işlem görmeyen", "big"), U.col("yes", "Borsada işlem gören", "big"), U.col("x", "Düşülen", "big", tip="İşlem gören paylardan düşülenler: %5'i aşan ortakların, yöneticilerin ve kısıtlı hesapların payları"), U.col("f", "Fiili dolaşımdaki", "big"), U.col("pc", "Oran", "pc", dec=2)], rows, nosort=True, search=False, csv=False)
    h = (kapx.cache.read("kapo:dolasim_gecmis") or [{}])[0].get(code) or []
    if len(h) < 3:
        return [t]
    return [U.row(t, U.line("Fiili dolaşım oranı, %", [U.series(code, [d for d, _ in h], [v for _, v in h], kind="step")], f="pc", h=150, note="Geçmiş, bu bilgisayarın tuttuğu haftalık kayıtlardır."), w=(3, 2))]


def _groups(s: dict) -> List[dict]:
    g = [x for x in s.get("grup") or [] if x[0] or x[3]]
    out, tot = [], sum(x[1] or 0 for x in g) if all(x[1] for x in g) else 0
    if len(g) > 1 or any(x[3] for x in g):
        out.append(U.table("Pay grupları ve imtiyazlar", [U.col("g", "Grup"), U.col("n", "Nominal, TL", "big"), U.col("pc", "Sermaye", "pc", dec=2), U.col("t", "Borsada"), U.col("p", "İmtiyaz", w="wide")], [{"g": x[0], "n": x[1], "pc": x[1] / tot * 100 if x[2] is None and tot else x[2], "t": x[4], "p": x[3]} for x in g], nosort=True, search=False, csv=False))
    if s.get("dolayli"):
        out.append(U.table("Dolaylı pay sahipleri", [U.col("n", "Ad", w="wide"), U.col("q", "Pay", "big"), U.col("pc", "Sermaye", "pc", dec=2)], [{"n": kapx.pretty(x[0]), "q": x[1], "pc": x[2]} for x in s["dolayli"]], sort=["pc", -1], search=False, csv=False))
    return [U.row(*out)] if len(out) > 1 else out


def _about(main: str, page: dict, s: dict, r: dict) -> List[dict]:
    """Künye, iletişim ve faaliyet konusu."""
    if not page:
        return []
    t = lambda k: page.get(k) if isinstance(page.get(k), str) and tr.fold(page.get(k)) not in kapx._BLANK else None
    ad = next((x for x in page.get("acc1_ilet_adres_tel_fax") or [] if isinstance(x, dict)), {})
    web = (t("acc1_int_addres") or "").strip()
    url = web if web.startswith("http") else "https://" + web if re.match(r"^[\w.-]+\.\w{2,}(/\S*)?$", web) else None
    m = re.match(r"(\d\d)/(\d\d)/(\d{4})", t("acc4_tescil_tarihi") or "")
    d = int(m.group(3) + m.group(2) + m.group(1)) if m else None
    out = [U.kv("Künye", [("Tam unvan", r["meta"].get("title"), "str"), ("Kuruluş (tescil)", d, "date"), ("Denetçi", kapx.pretty(t("acc2_bdk") or ""), "str"), ("KAP sektörü", kapx.pretty(t("acc2_sektor") or ""), "str"), ("Pazar", kapx.pretty(t("acc3_sermaye_arac_pazar") or ""), "str"),
                          ("Ödenmiş sermaye, TL", kapx.num(page.get("acc5_odenmis_sermaye")), "big"), ("Kayıtlı sermaye tavanı, TL", kapx.num(page.get("acc5_kayitli_sermaye_tavani")), "big"), ("Merkez", kapx.pretty(t("acc1_merkez_adresi") or ""), "str"), ("Telefon", ad.get("phone"), "str"),
                          ("İnternet", U.cell(web, url=url) if url else web or None, "str"), ("KAP sayfası", U.cell("aç", url=f"{kaps.BASE}/sirket-bilgileri/genel/{r['meta'].get('link')}"), "str")], cols=2)]
    if s.get("iletisim"):
        out.append(U.table("Yatırımcı ilişkileri", [U.col("n", "Ad"), U.col("t", "Görev", w="wide"), U.col("p", "Telefon"), U.col("e", "E-posta")], [{"n": kapx.pretty(x[0]), "t": x[1], "p": x[2], "e": x[3]} for x in s["iletisim"][:8]], nosort=True, search=False, csv=False))
    b = t("acc2_faaliyet_konu")
    if b:
        out.append(U.text("Faaliyet konusu", dil.Ham(b[:2500] + ("…" if len(b) > 2500 else ""))))
    return out


def _ort_all(c):
    W, sn = kapx.web(), _listed()
    day = kapx.table_of("ortak")[1]
    c.src("KAP", day or None, "", "haftalık tarama" if day else "")
    if not W["own"]:
        return U.note("Toplu ortaklık tablosu henüz indirilmedi; haftada bir kendiliğinden gelir. Tek şirket için: KCHOL ORT", "warn")
    if c.p.get("q"):
        c.p["q"] = c.p["q"].replace("_", " ")
    q = c.text("q", "Kişi ya da ortak ara", " ".join(c.args), w=220)
    if q:
        return _ort_find(c, W, sn, q)
    g = c.opt("g", "Görünüm", [("ortak", "Büyük ortaklar"), ("kisi", "Yöneticiler"), ("dolasim", "Fiili dolaşım")], "ortak")
    if g == "kisi":
        rows = []
        for k, xs in W["sits"].items():
            cs = list(dict.fromkeys(x[0] for x in xs))
            if len(cs) > 1:
                rows.append({"n": U.cell(kapx.pretty(xs[0][3]), cmd=_find_cmd(k)), "k": len(cs), "b": sum(1 for x in xs if x[2]) or None, "c": ", ".join(sorted(cs, key=lambda x: -((sn.get(x) or {}).get("mcap") or 0))), "v": sum((sn.get(x) or {}).get("mcap") or 0 for x in cs) or None})
        return [U.table("Birden çok borsa şirketinin yönetim kurulunda olanlar", [U.col("n", "Ad"), U.col("k", "Şirket", "int"), U.col("b", "Bağımsız", "int", tip="Bağımsız üye olduğu şirket sayısı"), U.col("c", "Kodlar", w="wide"), U.col("v", "Şirketlerin toplam değeri", "big")], rows, sort=["k", -1], limit=60, note=NET)]
    if g == "dolasim":
        hist, rows = (kapx.cache.read("kapo:dolasim_gecmis") or [{}])[0], []
        for rs in kapx.table_of("dolasim")[0].values():
            for x in rs:
                if x[0] in sn and x[7] is not None:
                    h, v = hist.get(x[0]) or [], sn[x[0]]
                    rows.append({"code": x[0], "n": _name(x[0]), "sec": v.get("sector"), "pc": x[7], "dz": x[7] - h[-2][1] if len(h) > 1 else None, "tl": x[6] * v["px"] if x[6] and v.get("px") else None, "dev": 100 * v["val20"] / (x[6] * v["px"]) if v.get("val20") and x[6] and v.get("px") else None, "yab": v.get("yab"), "m1": v.get("m1")})
        md = stats.median([x["pc"] for x in rows]) if rows else None
        return [U.tiles([("Medyan fiili dolaşım", md, "pc", f"{len(rows)} hisse", "str"), ("%10'un altında", sum(1 for x in rows if x["pc"] < 10), "int", "hisse", "str"), ("%50'nin üstünde", sum(1 for x in rows if x["pc"] > 50), "int", "hisse", "str"), ("Dolaşımdaki toplam değer, TL", sum(x["tl"] or 0 for x in rows), "big")]),
                U.table("Fiili dolaşım oranı", [U.col("code", "Kod", "sym"), U.col("n", "Şirket"), U.col("sec", "Sektör"), U.col("pc", "Oran", "pc", dec=2)] + ([U.col("dz", "Son değişim", "pp", tip="Bu bilgisayarın tuttuğu bir önceki farklı orana göre")] if any(x["dz"] is not None for x in rows) else []) + [U.col("tl", "Dolaşımdaki değer, TL", "big"), U.col("dev", "Günlük devir", "pc", dec=2, tip="Son 20 günün ortalama işlem tutarı ÷ dolaşımdaki değer"), U.col("yab", "Yabancı payı", "pc"), U.col("m1", "1 ay", "pct")], rows, sort=["pc", 1], cmd="{code} ORT", limit=60, note="Dolaşımı düşük hissede küçük bir emir fiyatı çok oynatır.")]
    rows = []
    for k, xs in W["own"].items():
        vs = sorted(((_val(sn, x[0], x[1]) or 0, x[0], x[1]) for x in xs), reverse=True)
        tot, code = sum(v for v, _, _ in vs), W["code"].get(k)
        m = [(v, sn[a].get("m1")) for v, a, _ in vs if a in sn and sn[a].get("m1") is not None and v]
        rows.append({"n": U.cell(kapx.pretty(xs[0][4]), cmd=_find_cmd(k)), "c": U.cell(code, sym="EQ:" + code) if code else None, "k": len(vs), "v": tot or None, "l": ", ".join(f"{a} {tr.pct(p, 0)}" for _, a, p in vs[:6]) + (f" ve {len(vs) - 6} hisse daha" if len(vs) > 6 else ""), "m1": sum(v * p for v, p in m) / sum(v for v, _ in m) if m else None})
    rows.sort(key=lambda x: -(x["v"] or 0))
    return [U.tiles([("Bildirilen ortak", len(W["own"]), "int", f"{len(W['of'])} şirkette", "str"), ("Birden çok hissede payı olan", sum(1 for x in rows if x["k"] > 1), "int"), ("İlk 10 ortağın payı, TL", sum(x["v"] or 0 for x in rows[:10]), "big"), ("Yönetim kurulu üyesi", len(W["sits"]), "int", f"{sum(1 for v in W['sits'].values() if len({x[0] for x in v}) > 1)} kişi birden çok şirkette", "str", "", "ORT g=kisi")]),
            U.table("Payının değerine göre ortaklar", [U.col("n", "Ortak", w="wide"), U.col("c", "Kod", "sym"), U.col("k", "Hisse", "int"), U.col("v", "Payların değeri, TL", "big"), U.col("m1", "1 ay", "pct", tip="Payların değerle ağırlıklı 1 aylık getirisi"), U.col("l", "En büyük payları", w="wide")], rows[:400], sort=["v", -1], limit=60, note="Değer = pay oranı × şirketin piyasa değeri. Yalnız doğrudan ve bildirilen (genellikle %5 ve üstü) paylar; dolaylı paylar dahil değildir. Fiili dolaşımı yüzde birin altındaki şirketlerin (QNBTR, KENT gibi) değeri az sayıda işlemle oluşur, kâğıt üzerindedir.")]


def _ort_find(c, W: dict, sn: Dict[str, dict], q: str):
    ws = tr.fold(q).split()
    hit = lambda k: all(w in k for w in ws)
    own, sit = {k: v for k, v in W["own"].items() if hit(k)}, {k: v for k, v in W["sits"].items() if hit(k)}
    ks = list(dict.fromkeys(list(own) + list(sit)))
    exact = kapx.key_of(q)
    if exact in ks:
        ks = [exact]
    if not ks:
        return U.note(f"“{q}” adında ortak ya da yönetim kurulu üyesi bulunamadı. Yalnız borsa şirketlerinin KAP'a bildirdiği adlar aranır.", "warn")
    if len(ks) > 1:
        rows = [{"n": U.cell(kapx.pretty((own.get(k) or sit.get(k))[0][4 if k in own else 3]), cmd=_find_cmd(k)), "o": ", ".join(f"{x[0]} {tr.pct(x[1], 1)}" for x in own.get(k, [])[:8]), "s": ", ".join(dict.fromkeys(x[0] for x in sit.get(k, [])[:12]))} for k in ks[:200]]
        return U.table(f"“{q}” için {len(ks)} ad", [U.col("n", "Ad", w="wide"), U.col("o", "Ortak olduğu hisseler", w="wide"), U.col("s", "Yönetim kurulunda olduğu şirketler", w="wide")], rows, limit=60, search=False)
    k = ks[0]
    xs, bs = own.get(k, []), sit.get(k, [])
    nm = kapx.pretty(xs[0][4] if xs else bs[0][3])
    code, vs = W["code"].get(k), [_val(sn, x[0], x[1]) or 0 for x in xs]
    c.title, c.sub = "Ortaklık ve yönetim", nm
    out = [U.tiles([("Ortak olduğu hisse", len(xs), "int"), ("Payların değeri, TL", sum(vs) or None, "big", "bildirilen doğrudan paylar", "str"), ("Yönetim kurulu üyeliği", len({x[0] for x in bs}), "int"), ("Borsadaki kodu", code, "str", None, "", "", f"{code} ORT") if code else None])]
    if xs:
        out.append(U.table(f"{nm}: ortak olduğu hisseler", [U.col("code", "Kod", "sym"), U.col("n", "Şirket"), U.col("sec", "Sektör"), U.col("pc", "Sermaye", "pc", dec=2), U.col("oy", "Oy hakkı", "pc", dec=2), U.col("tl", "Payın değeri, TL", "big"), U.col("pct", "Gün", "pct"), U.col("m1", "1 ay", "pct"), U.col("y1", "1 yıl", "pct")],
                           [dict({a: (sn.get(x[0]) or {}).get(a) for a in ("pct", "m1", "y1")}, code=x[0], n=_name(x[0]), sec=(sn.get(x[0]) or {}).get("sector"), pc=x[1], oy=x[2], tl=v or None) for x, v in zip(xs, vs)], sort=["tl", -1], cmd="{code} ORT", foot={"n": "Toplam", "tl": sum(vs)}, search=False))
    if bs:
        rows = {x[0]: x for x in bs}
        out.append(U.table(f"{nm}: yönetim kurulu üyelikleri", [U.col("code", "Kod", "sym"), U.col("n", "Şirket"), U.col("sec", "Sektör"), U.col("t", "Görev"), U.col("b", "Bağımsız", "yn"), U.col("mcap", "Piyasa değeri", "big")], [{"code": x[0], "n": _name(x[0]), "sec": (sn.get(x[0]) or {}).get("sector"), "t": x[1], "b": bool(x[2]), "mcap": (sn.get(x[0]) or {}).get("mcap")} for x in rows.values()], sort=["mcap", -1], cmd="{code} ORT", search=False, note=NET))
    return out

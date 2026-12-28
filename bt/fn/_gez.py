"""Ekran gezgini: her ekranı, her denetimin her seçeneğiyle çalıştırır ve ekrandaki bağlantıları sınar.

`python3 -m bt --denetle` eldeki veriyle, testler küçük bir örnek veriyle kullanır. Bir kaynak ya da kod değişince hangi ekranın bozulduğunu gösterir.
İnternete çıkmaz, kişisel kayda yazmaz.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from ..core import req
from ..core.db import mdb
from ..core.errors import UserError
from ..model import borsa, expr, inst
from . import REG, lookup, run
from ._komut import parse

GARIP = {"num": ["0", "-1", "0,5", "1000000000", "abc"], "date": ["20200102", "2020-01-02", "20260229", "99999999", "abc"],
         "text": ["'", "%", "ğ" * 300, "<b>x</b>"], "sym": ["YOKBOYLE", "'"], "syms": ["YOKBOYLE", "XU100, GARAN", ", ;"]}
BLOKLAR = {"table", "kv", "tiles", "line", "bars", "scatter", "heat", "tree", "note", "text", "items", "form", "defs", "row", "stack", "custom"}


def samples(n: int = 2) -> Dict[str, List[str]]:
    """Tür başına denenecek semboller. Hissede büyük bir sanayi şirketi ve banka, en yeni halka arz, artık işlem görmeyen ve hiç fiyatı olmayan pay."""
    out = {k: mdb.col("SELECT sym FROM inst WHERE kind=? AND active=1 ORDER BY last_d IS NULL, last_d DESC, id LIMIT ?", k, n) for k in inst.KINDS}
    big = mdb.col("SELECT i.sym FROM snap s JOIN inst i ON i.sym='EQ:'||s.code WHERE i.active=1 ORDER BY json_extract(s.data,'$.mcap') DESC LIMIT 1") if mdb.val("SELECT COUNT(*) FROM snap") else out.get("EQ", [])[:1]
    q = "SELECT sym FROM inst WHERE kind='EQ' AND "
    more = [mdb.col(q + w + " LIMIT 1") for w in ("active=1 AND sector LIKE '%BANKA%' ORDER BY id", "active=1 AND sector LIKE '%SİGORTA%' ORDER BY id", "active=1 AND first_d IS NOT NULL ORDER BY first_d DESC, id",
                                                  "active=0 AND last_d IS NOT NULL ORDER BY last_d DESC, id", "first_d IS NULL ORDER BY id")]
    out["EQ"] = list(dict.fromkeys(big + [x for m in more for x in m]))
    # yabancı hissede mali tablosu inmiş ilk şirket, banka, asıl hissesi başka borsada olan, işlemi durmuş, fiyatsız, borsadan çıkmış ve sektörü bilinmeyen; ABD'de bir de fon
    q, has = "SELECT i.sym FROM inst i {} WHERE i.kind=? AND {} LIMIT 1", "JOIN wfin f ON f.inst=i.id AND f.data IS NOT NULL"
    ys = [(has, "i.active=1 ORDER BY i.id"), (has, "i.active=1 AND json_extract(i.meta,'$.ind')='Banka' ORDER BY i.id"), (has, "json_extract(i.meta,'$.dup')=1 ORDER BY i.id"),
          ("JOIN wser w ON w.inst=i.id JOIN quotes q ON q.sym=i.sym", "i.active=1 ORDER BY json_extract(q.extra,'$.ld'), i.id"), ("JOIN wser w ON w.inst=i.id LEFT JOIN quotes q ON q.sym=i.sym", "i.active=1 AND q.sym IS NULL ORDER BY i.id"),
          ("", "i.active=0 ORDER BY i.id"), ("JOIN wser w ON w.inst=i.id", "i.active=1 AND i.sector IS NULL ORDER BY i.id"), ("JOIN bars b ON b.inst=i.id", "i.grp='ABD fonu' ORDER BY i.id")]
    for k in inst.FOREIGN:
        out[k] = list(dict.fromkeys(out[k][:1] + [x for a, b in ys for x in mdb.col(q.format(a, b), k)])) if mdb.val("SELECT 1 FROM wser LIMIT 1") else out[k]
    return out


def markets() -> List[str]:
    """Borsa seçilen ekranların deneneceği yabancı borsalar: ABD, şirketi en çok olan ikinci borsa, endeksi olmayan, verisi hiç inmemiş olan ve bütün dünya."""
    var = mdb.col("SELECT m FROM wsnap GROUP BY m ORDER BY m<>'US', COUNT(*) DESC")
    rest = [b.id for b in borsa.every() if b.id != "TR"]
    return list(dict.fromkeys(var[:2] + [m for m in rest if m in var and not borsa.need(m).idx][:1] + [m for m in rest if m not in var][:1] + ["W"]))


def tasks(codes: Optional[List[str]] = None, n: int = 2) -> List[Tuple[str, dict]]:
    """Her ekranın ilk açılışı: sembolsüz, her tür için örnek sembollerle ve olmayan bir sembolle."""
    sym = samples(n)
    out: List[Tuple[str, dict]] = []
    for f in REG.values():
        if codes and f.code not in codes:
            continue
        out.append((f.code, {}))
        for k in f.kinds or f.opt or ():
            out += [(f.code, {"s": s}) for s in sym.get(k, [])]
        if f.kinds:
            out.append((f.code, {"s": "YOKBOYLE"}))
        if f.code == "HELP":                     # her ekranın yardımındaki komutlar da sınansın
            out += [(f.code, {"a": k}) for k in REG]
        if f.ex:
            _, s, a = parse(f.ex)
            out.append((f.code, {k: v for k, v in (("s", s), ("a", a)) if v}))
    return out


def variants(out: dict, params: dict, cap: int = 8) -> List[dict]:
    """Ekrandaki her denetimin öteki değerleri. Uzun listeden eşit aralıklı örnek alınır."""
    res = []
    for c in out.get("controls") or []:
        if c["type"] == "check":
            vs = ["0" if c["value"] else "1"]
        elif c.get("options"):
            vs = [o[0] for o in c["options"] if o[0] != c["value"]]
            if len(vs) > cap:
                vs = [vs[round(i * (len(vs) - 1) / (cap - 1))] for i in range(cap)]
        else:
            vs = GARIP.get(c["type"], GARIP["text"])
        res += [dict(params, **{c["id"]: v}) for v in vs]
    return res


def _blocks(bs: Any) -> Iterator[dict]:
    for b in bs or []:
        yield b
        if b.get("t") in ("row", "stack"):
            yield from _blocks(b.get("blocks"))


def _find(x: Any) -> Iterator[str]:
    """Veri içindeki bütün komutlar."""
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("cmd", "_cmd") and isinstance(v, str):
                if v and "{" not in v:
                    yield v
            elif k in ("note", "text") and isinstance(v, str):
                yield from ticks(v)
            elif k == "cmds" and isinstance(v, list):
                yield from (z for z in v if isinstance(z, str))
            else:
                yield from _find(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _find(v)


def ticks(s: str) -> List[str]:
    """Metnin içinde ters tırnakla yazılmış komutlar (blocks.js rich)"""
    return [x.split("|")[0] for x in s.split("`")[1::2]]


def offered(out: dict) -> List[str]:
    """Sekmelerin ve sıradaki adımların komutları (bt/fn/_yol.py)"""
    y = out.get("yol") or {}
    return [x["cmd"] for x in y.get("sekme", ())]


def commands(out: dict) -> List[str]:
    """Ekrandaki tıklanabilir komutlar, tekrarsız."""
    raw = lambda v: v.get("v") if isinstance(v, dict) else v
    got = [*_find(out.get("blocks")), *offered(out), *_find((out.get("error") or {}).get("items"))]
    for x in (*(out.get("warn") or []), (out.get("error") or {}).get("hint") or ""):
        got += ticks(x)
    for b in _blocks(out.get("blocks")):
        if b["t"] == "table":
            syms = [c["id"] for c in b["cols"] if c.get("f") == "sym"]
            for r in b["rows"]:
                if b.get("cmd") and not r.get("_cmd"):
                    got.append(re.sub(r"\{(\w+)\}", lambda m: str(raw(r.get(m.group(1))) or ""), b["cmd"]))
                got += [f"{r[k].get('sym') or r[k].get('v') if isinstance(r[k], dict) else r[k]} DES" for k in syms if raw(r.get(k)) and not (isinstance(r[k], dict) and (r[k].get("cmd") or r[k].get("url")))]
        elif b["t"] == "heat" and b.get("cmd"):
            got += [b["cmd"].replace("{r}", str(raw(r))).replace("{c}", str(raw(c))) for r in b["rows"][:3] for c in b["cols"][:3]]
    return list(dict.fromkeys(got))


def dead(cmd: str) -> str:
    """Komut çalışır mı? Boş metin: evet; değilse nedeni."""
    if re.search(r"\bNone\b|\{\w+\}", cmd):
        return "eksik değerle kurulmuş"
    code, s, _ = parse(cmd)
    f = lookup(code or "DES")
    if f.kinds and s and not (f.expr_ok and expr.is_expr(s)):
        try:
            inst.resolve(s, f.kinds)
        except UserError as e:
            return str(e)
    return "" if code or s else "boş"


def problems(out: dict) -> List[str]:
    """Kullanıcının görmemesi gerekenler: çökme, sayı olmayan sonuç, uzunluğu tutmayan seri, ölü bağlantı."""
    e = out.get("error")
    if e and e["kind"] == "hata":
        return [e.get("detail") or e["msg"]]
    bad = []
    try:
        s = json.dumps(out, ensure_ascii=False, allow_nan=False)
        bad += [f"metinde {x}" for x in ('"None"', "None ", "nan%", "%nan", "%None", "[object") if x in s]
    except ValueError:
        bad.append("sonuçta NaN ya da sonsuz sayı var")
    except TypeError as x:
        bad.append(f"JSON'a çevrilemiyor: {x}")
    for c in out.get("controls") or []:
        if c["id"] in ("s", "a"):
            bad.append(f"“{c['label']}” denetiminin adı {c['id']}: basınca sembolün ya da ek sözcüklerin yerine geçer")
        if c.get("options") and c["value"] not in [o[0] for o in c["options"]]:
            bad.append(f"“{c['label']}” denetiminin değeri ({c['value']}) seçeneklerde yok")
    for b in _blocks(out.get("blocks")):
        t, name = b.get("t"), b.get("title") or b.get("t")
        if t not in BLOKLAR:
            bad.append(f"bilinmeyen blok {t}")
        elif t == "table":
            ids = [c["id"] for c in b["cols"]]
            if len(set(ids)) < len(ids):
                bad.append(f"“{name}” tablosunda aynı sütun iki kez")
            if b.get("group") and any(b["group"] not in r for r in b["rows"]):
                bad.append(f"“{name}” tablosunda kümesi olmayan satır")
        elif t == "line" and any(len(x["d"]) != len(x["v"]) for x in b["series"]):
            bad.append(f"“{name}” grafiğinde gün ve değer sayısı farklı")
        elif t == "line" and any(any(p >= q for p, q in zip(x["d"], x["d"][1:])) for x in b["series"]):
            bad.append(f"“{name}” grafiğinde günler sıralı değil")
        elif t == "bars" and any(len(x["v"]) != len(b["cats"]) for x in b["series"]):
            bad.append(f"“{name}” grafiğinde çubuk ve ad sayısı farklı")
        elif t == "heat" and (len(b["v"]) != len(b["rows"]) or any(len(r) != len(b["cols"]) for r in b["v"])):
            bad.append(f"“{name}” tablosunun boyutu tutmuyor")
    if not e and not out.get("blocks"):
        bad.append("ekran boş")
    for cmd in commands(out):
        why = dead(cmd)
        if why:
            bad.append(f"ölü bağlantı “{cmd}”: {why}")
    return bad


def one(code: str, params: dict) -> dict:
    t = time.time()
    out = run(code, dict(params))
    ms = (time.time() - t) * 1000
    bad = problems(out)
    if out.get("wait"):                      # arkadaki iş bitince kullanıcı ekranı yeniden görür; o hali de sınanır
        req.settle(out["wait"])
        out = run(code, dict(params))
        bad += [x for x in problems(out) if x not in bad]
    while req.crashed:
        bad.append("arka plan işi çöktü: " + req.crashed.pop())
    e = out.get("error") or {}
    lab = [c["label"] or [o[1] for o in c.get("options") or []] for c in out.get("controls") or []]
    ops = {o[0] for c in out.get("controls") or [] if c["id"] == "m" and not params for o in c.get("options") or []}
    return {"code": code, "p": params, "mkt": [{"m": m} for m in markets() if m in ops] if "US" in ops else [], "ms": ms, "err": e.get("msg", ""), "kind": e.get("kind", ""), "bad": bad, "next": variants(out, params), "cmds": commands(out), "yol": [] if e else offered(out), "lab": lab}


# -- komut satırı --

def _start(first: Optional[Callable] = None) -> None:
    """Her çalışan süreç bir kez açılır. first: ondan önce çalışacak iş (testler saati bununla kurar)."""
    import os
    os.environ["BT_OFFLINE"] = "1"
    if first:
        first()
    from ..core import db
    from ..model import series
    from . import load_all
    db.init()
    inst.load_world()
    series.load()
    load_all()


def _one(a: tuple) -> dict:
    return one(*a)


def _first(ex, todo: List[tuple], seen: set) -> Iterator[dict]:
    """İlk açılışlar. Borsa seçilen ekran yurt dışında ayrı bir ekran sayılır: orada da ilk turda açılır, seçenekleri o halinden çıkarılır."""
    more = []
    for r in ex.map(_one, todo, chunksize=4):
        more += [(r["code"], p) for p in r["mkt"]]
        yield r
    seen.update(json.dumps(x, sort_keys=True) for x in more)
    yield from ex.map(_one, more, chunksize=4)


ANLIK = ("GIP", "EVDS")          # verisi istendiği anda çekilen ekranlar: her sembolü, her TCMB serisi depoda durmaz


def scan(codes: Optional[List[str]] = None, deep: bool = True, workers: int = 4, slow: float = 2000, echo=print, start: Optional[Callable] = None, full: bool = False) -> int:
    """Bütün ekranları gezer, sorunları yazar. deep: denetimlerin her seçeneği ve ekranlardan çıkan komutlardan örnekler de denenir.
    full: depoda her ekranın verisi var; kaynağa gitmek isteyen, hiçbir biçimde açılmayan, yardımı ekrandakini tutmayan ya da sekmede önerildiği halde açılmayan ekran da sorundur."""
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    from . import BROKEN
    _start(start)
    t, bad, n, kapali = time.time(), 0, 0, {}
    for k, v in BROKEN.items():
        bad += 1
        echo(f"!! {k}.py yüklenemedi: {v}")
    name = lambda r: " ".join([str(r["p"].get("s") or ""), r["code"], str(r["p"].get("a") or "")] + [f"{k}={v}"[:40] for k, v in r["p"].items() if k not in ("s", "a")]).strip()
    with ProcessPoolExecutor(max(1, workers), get_context("spawn"), _start, (start,)) as ex:          # Linux'un varsayılanı (fork) açık veritabanı bağlantısını çocuğa taşır
        todo, seen, lab, guide, fail, yol = tasks(codes), set(), {}, set(), {}, {}
        key = lambda c: (lambda code, s, a: (code or "DES", {k: v for k, v in (("s", s), ("a", a)) if v}))(*parse(c))
        for tour in range(3 if deep else 1):
            todo = [x for x in todo if not (json.dumps(x, sort_keys=True) in seen or seen.add(json.dumps(x, sort_keys=True)))]
            nxt: List[Tuple[str, dict]] = []
            cmds: Dict[tuple, List[str]] = {}
            for r in ex.map(_one, todo, chunksize=4) if tour else _first(ex, todo, seen):
                n += 1
                if full and r["kind"] == "kaynak" and r["code"] not in ANLIK:
                    r["bad"].append("veri depoda olduğu halde kaynağa gidiyor: " + r["err"])
                fail[(r["code"], json.dumps(r["p"]))] = r["err"]
                if full and tour == 0:
                    kapali[r["code"]] = r["err"] if r["err"] and kapali.get(r["code"], "?") else ""
                if full and r["err"] and (r["code"], json.dumps(r["p"])) in guide:
                    r["bad"].append("yardımda önerilen komut açılmıyor: " + r["err"])
                for c in r["yol"]:
                    k = key(c)
                    yol.setdefault((k[0], json.dumps(k[1])), f"{c} ({name(r)} ekranından)")
                for x in r["lab"]:
                    lab.setdefault(r["code"], set()).update([x] if isinstance(x, str) else x)
                if r["bad"]:
                    bad += 1
                    echo(f"!! {name(r)}: " + "; ".join(r["bad"][:3]) + (f" (+{len(r['bad']) - 3})" if len(r["bad"]) > 3 else ""))
                elif r["ms"] > slow:
                    echo(f"   {name(r)}: {r['ms'] / 1000:.1f} sn sürdü")
                if tour == 0 and not r["kind"]:
                    nxt += [(r["code"], p) for p in r["next"]]
                for c in r["cmds"] if tour == 0 else ():
                    cmds.setdefault((r["code"], parse(c)[0]), []).append(c)
            if tour == 1:
                break
            for (src, _), q in cmds.items():
                for c in dict.fromkeys(q if src == "HELP" and full else (q[0], q[len(q) // 2], q[-1])):
                    nxt.append(key(c))
                    if src == "HELP":
                        k = (nxt[-1][0], json.dumps(nxt[-1][1]))
                        guide.add(k)
                        if full and fail.get(k):                 # ilk turda denendi, bir daha açılmaz
                            bad += 1
                            echo(f"!! {c}: yardımda önerilen komut açılmıyor: {fail[k]}")
            todo = nxt
    for k, v in yol.items():
        if full and fail.get(k) and k[0] not in ANLIK:
            bad += 1
            echo(f"!! {v}: önerilen ekran açılmıyor: {fail[k]}")
    for k, v in kapali.items():
        if v:
            bad += 1
            echo(f"!! {k}: hiçbir sembolle açılmadı: {v}")
    if full and deep and not codes:
        from .yardim import SCREENS
        for k, x in SCREENS.items():
            told = {z for ad, _ in x.get("opts", ()) for z in ad.split(" · ")}
            if told - lab.get(k, set()):
                bad += 1
                echo(f"!! HELP {k}: ekranda olmayan seçenek anlatılıyor: {', '.join(sorted(told - lab.get(k, set())))}")
    echo(f"{n} deneme, {bad} sorun, {time.time() - t:.0f} sn")
    return bad

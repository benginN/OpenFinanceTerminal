"""Tarama evreni: hangi hisseler, hangi alanlarla. EQS ekranı ve tarama alarmı aynı yerden okur; biri ötekinden başka sonuç vermez.

Evren ölçütün başına adıyla yazılır: “ALMANYA fk<10”, “SP500 roe>20”, “BIST 30 fk<8”, “DÜNYA dy>5”. Yazılmamışsa Borsa İstanbul'dur.
"""
from __future__ import annotations

import re
from typing import Dict, NamedTuple, Set, Tuple

from ..core import tr
from ..core.db import mdb
from ..core.errors import UserError
from . import borsa, inst, market, screen, uyelik, yurtdisi

DUNYA = ("dunya", "world", "global")


class Evren(NamedTuple):
    m: str                                           # borsa kimliği; "W" bütün dünya, "" yazılmamış
    ix: str                                          # dünya endeksi: yalnız üyeleri
    q: str                                           # kalan ölçüt
    ad: str                                          # nasıl yazıldığı


def _bist(t: str) -> str:
    """“XU030”, “bist 30” → XU030"""
    r = inst.find("IDX:" + tr.upper(re.sub(r"\s", "", t))) or next((x for x in inst.search(t, 4, ("IDX",)) if tr.fold(x["name"] or "") == tr.fold(t)), None) if re.match(r"(?i)x[a-z0-9]{4}$|bist ", t) else None
    return r["code"] if r and mdb.val("SELECT 1 FROM members WHERE idx=? AND d1 IS NULL LIMIT 1", r["code"]) else ""


def ayir(q: str) -> Evren:
    """Ölçütün başında ya da sonunda yazılan evreni ayırır. Ardından işleç gelen sözcük alan adıdır: “de < 80” Almanya değil, borç / özkaynaktır."""
    w = q.split()
    for n, son in [(n, False) for n in range(min(3, len(w)), 0, -1)] + [(n, True) for n in range(min(3, len(w) - 1), 0, -1)]:
        t, rest = (" ".join(w[-n:]), " ".join(w[:-n])) if son else (" ".join(w[:n]), " ".join(w[n:]))
        if re.search(r"[<>=()|!]|(?:^|\s)&(?:\s|$)", t) or (not re.search(r"[<>=].*(?:\d|mn|mr|[%\")”])$", rest) if son else re.match(r"[<>=!]", rest)):
            continue
        if tr.fold(t) in DUNYA:
            return Evren("W", "", rest, t)
        b = borsa.named(t)
        if b:
            return Evren(b.id, "", rest, t)
        ix = uyelik.named(t)
        if ix:
            return Evren(ix.ms[0], ix.id, rest, t)
        x = _bist(t)
        if x:
            return Evren("TR", "", f"endeks={x}" + (f" & ({rest})" if "|" in rest or re.search(r"\b(?:veya|or)\b", rest) else f" & {rest}" if rest else ""), t)
    return Evren("", "", q, "")


def bist() -> screen.Universe:
    """Borsa İstanbul: günlük fotoğraf, güncel endeks üyelikleri, dünya sınıflamasından sanayi kolu (kol="Hava yolu")"""
    ms: Dict[str, Set[str]] = {}
    for i, c in mdb.tuples("SELECT idx,code FROM members WHERE d1 IS NULL"):
        ms.setdefault(i, set()).add(c)
    _, sn = market.snap(True)
    sn = {k: dict(v, ind=yurtdisi.gics(k, v.get("sector"))[1] or None) for k, v in sn.items()}
    return screen.Universe(sn, dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ'")), ms)


def yabanci(m: str, sn: Dict[str, dict]) -> screen.Universe:
    """Eldeki satırlardan başka bir borsanın ya da bütün dünyanın evreni; endeks=SP500 o borsanın endekslerini tanır."""
    return screen.Universe(sn, {k: str(v.get("name") or k) for k, v in sn.items()},
                           {tr.upper(a): {x.partition(":")[2] for x in uyelik.members(ix.id)} for ix in uyelik.indexes(m) for a in (ix.id, *ix.alias)} if m != "W" else {})


def of(m: str = "", ix: str = "") -> screen.Universe:
    """Depodaki son hal; kaynağa gidilmez."""
    if m in ("", "TR"):
        return bist()
    sn = uyelik.weights(ix).sn if ix else (yurtdisi.world() if m == "W" else yurtdisi.snap(m))[1]
    if not sn:
        ad = getattr(uyelik.get(ix), "name", ix) if ix else "Dünya borsaları" if m == "W" else borsa.need(m).country
        raise UserError(f"{ad}: fiyatlar daha inmedi", 503, "Arka planda iniyor; ilerleme `DURUM` ekranında." if m == "W" else f"İlk indirme için `MKT {tr.upper(borsa.need(m).country)}` ekranını aç.")
    return yabanci(m, sn)


def surum(m: str = "") -> Tuple:
    """Evrenin verisi değişince değişir."""
    if m in ("", "TR"):
        return (mdb.val("SELECT MAX(d) FROM snap"), mdb.val("SELECT MAX(ts) FROM quotes WHERE src='İş Yatırım'"))
    return tuple(mdb.tuples("SELECT k,fetched FROM kv WHERE k LIKE 'wq:%'") if m == "W" else mdb.tuples("SELECT fetched FROM kv WHERE k=?", "wq:" + m))

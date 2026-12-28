"""Dünya hisseleri: şirket dizini, toplu kotasyon, bir yıllık kapanışlar ve her borsanın fotoğrafı. Borsa İstanbul'un kendi yolu ayrıdır (market.py).

Kod biçimi Yahoo'nunkidir: SAP.DE, 7203.T, 0700.HK. ABD hisseleri eksiz: AAPL. Fiyatlar ve tutarlar hep ana paradadır (peni değil sterlin).
"""
from __future__ import annotations

import csv
import datetime as dt
import functools
import json
import math
import re
import sys
import time
import unicodedata
import zlib
from array import array
from bisect import bisect_left, bisect_right
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cache, cal, errors, health, kaynak, paths, req, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import cnbc, findb, twelve, yahoo
from . import borsa, inst, market, quotes, stats, surum, ta, vade
from .borsa import Borsa

US = "ABD hissesi"                      # inst.grp; Nasdaq dizinindeki fonlar ayrı grupta
# Yurdunda işlem görmeyen şirket (örnek: Bermuda, Lüksemburg) önce ISIN'inin ülkesine, yoksa bu sırada ilk bulunduğu borsaya yazılır.
# Yabancı kâğıtları topluca listeleyen Viyana ile yabancı hisse sertifikası işlem gören Latin Amerika borsaları listede yok.
_FIRST = "HK GB SG AU CA FR DE NL CH SE NO DK FI ES BE IE PL PT GR JP KR TW IN TH MY ID NZ ZA IL SA AE QA KW HU CZ RO IS EE LV LT CN PH IT".split()
_MIN = {"VAN": 2, "CNQ": 3, "FRA": 3, "BSE": 3}         # ikincil pazardan alınacak en küçük şirket (findb.SIZE)


def markets() -> List[Borsa]:
    """Borsa İstanbul dışındaki borsalar: önce izlenenler, sonra kayıt sırasıyla."""
    fav = followed()
    return sorted((b for b in borsa.every() if b.id != "TR"), key=lambda b: (fav.index(b.id) if b.id in fav else 99, b.ord))


def followed() -> List[str]:
    """Ayarlarda izlenen yurt dışı borsalar"""
    return [m for m in re.split(r"[,;\s]+", (settings.get("borsalar") or "").upper()) if m != "TR" and borsa.get(m)]


def rows(m: str) -> List[dict]:
    """Borsanın etkin şirketleri."""
    return [inst._row(r) for r in mdb.rows("SELECT * FROM inst WHERE kind=? AND grp=? AND active=1", *_grp(m))]


def symbols(b: Borsa, code: str) -> Tuple[str, str]:
    """Hisse kodu → (CNBC kodu, Yahoo kodu); kapsam dışıysa boş."""
    if b.id == "US":
        return code, code.replace(".", "-")
    base, _, suf = code.rpartition(".")
    return borsa.cnbc_code(b, base, suf), code if b.served else ""


def alt(b: Borsa, code: str) -> str:
    """CNBC'nin alışılmış yazımla tanımadığı hissede sorulan ikinci yazım: Zürih'te LOGN.S, ötekilerde Yahoo'nunki (ABEV3.SA). Yoksa boş."""
    c = symbols(b, code)[0]
    x = code.rpartition(".")[0].replace("-", ".") + ".S" if b.id == "CH" else code
    return x if c and c != x else ""


def codes(r: dict) -> Tuple[str, str]:
    """Kayıtlı hissenin CNBC ve Yahoo kodu. İkinci yazımla tanınanlar wser.cn=2, CNBC'nin tanımadıkları cn=0 ile işaretlidir."""
    b = borsa.of(r)
    if b is None:
        return "", ""
    cn, yh = symbols(b, r["code"])
    k = mdb.row("SELECT cn,yh FROM wser WHERE inst=?", r["id"]) or {}
    return alt(b, r["code"]) if k.get("cn") == 2 else "" if k.get("cn") == 0 and yh and k.get("yh") != 0 else cn, yh


# --- şirket dizini ----------------------------------------------------------------------------------------------------
_LEGAL = re.compile(r"\b(?:aktiengesellschaft|kommanditgesellschaft auf aktien|aktiebolag(?:et)?|societe anonyme|sociedad anonima|societa per azioni|naamloze vennootschap|sponsored|unsponsored|sponsor|adr|ads|gdr|drn|bdr|reg s|registered|depositary|receipts?|shs|sab de cv|inc|incorporated|corp|corporation|co|company|ltd|limited|plc|ag|se|sa|nv|spa|ab|asa|as|oyj|kgaa|gmbh|holdings?|group|the|class [a-z]|berhad|bhd|tbk|pt|pcl|public|imtiyazli pay|pref|preferred|preference|pfd|ordinary|vz|jsc|pjsc|spa)\b")


# Adın sonunda payın türünü anlatan bölüm: Ayala Corp. Non-Voting Perpetual Preferred
_TUR = re.compile(r"(?<=\w)\W+(?:(?:non|series|class)\W?\w*\W+)*(?:cumulative|perpetual|convertible|redeemable|preferred|preference|imtiyazli)\b(?!.*\bfund\b).*$")


@functools.lru_cache(maxsize=60000)
def firm(name: str) -> str:
    """Aynı şirketin farklı borsalardaki adlarını eşleştiren anahtar."""
    s = "".join(ch for ch in unicodedata.normalize("NFKD", tr.fold(name)) if not unicodedata.combining(ch))          # Nestlé
    s = _TUR.sub("", s)
    s = re.sub(r"[^a-z0-9 ]", " ", re.sub(r"\([a-z]\)", " ", s).replace(".", ""))                    # Alphabet Inc. (A)
    return " ".join(_LEGAL.sub(" ", s).split()) or tr.fold(name)


# Aynı şirketin kopyaları: Bangkok'un yabancı ve oy hakkı bulunmayan payları, Brezilya, Milano ve Toronto'daki yabancı hisse sertifikaları;
# Tokyo'nun beş haneli kodları tahvil benzeri paylardır (94346: SoftBank), kaynak onlara da şirketin bütün paylarını yazar
_DR = re.compile(r"-[RF]\.BK$|^[A-Z0-9]{4}3[1-59]\.SA$|^1[A-Z0-9]+\.MI$|^\d{5}\.T$")
_CDR = re.compile(r"\bCDR\b|\bSponsored\b|\b[AG]DR\b")


# Yurdundaki borsada başka parayla yazılan ama ana kota olmayan satırlar: Londra'nın 0 ile başlayan uluslararası kodları, Toronto'nun dolarlı kâğıtları
_YAN = re.compile(r"^0\w{3}\.L$|-U\.TO$")


def _table(name: str, keys: Tuple[str, ...]) -> List[dict]:
    with open(paths.CONFIG / name, encoding="utf-8") as f:
        return [dict(zip(keys, r)) for r in csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";")]


def _twins() -> Dict[str, str]:
    """config/borsa_cift.csv: kopya kod → asıl kod"""
    return {c: x["home"] for x in _table("borsa_cift.csv", ("home", "copies")) for c in x["copies"].split()}


def _sym(m: str, code: str) -> str:
    return "EQ:" + code.partition(".")[0] if m == "TR" else "US:" + code.replace("-", ".") if m == "US" else "INT:" + code


def _asil(xs: List[tuple], r: dict) -> str:
    """Aynı ülkede aynı adla anılan hisselerden r'nin asıl hissesi. Sektörü tutmayan başka şirkettir (Nomura Holdings ile Nomura Corporation);
    aynı şirketin birden çok kâğıdı varsa boyu yakın, kodu kısa olan (tercihli paylar uzun kodludur), eşitse B grubu."""
    xs = [x for x in xs if x[1]["sector"] == r["sector"] or not x[1]["sector"]]
    size = findb.SIZE.get(r["market_cap"], 0)
    return min(xs, key=lambda x: (abs(findb.SIZE.get(x[1]["market_cap"], 0) - size), len(x[0]), "-A." in x[0], x[0]))[0] if xs else ""


def choose(it: Iterable[dict]) -> Dict[str, Tuple[str, dict]]:
    """Dizin satırlarından her borsanın kendi şirketleri: {kod: (borsa, satır)}. Bir şirket yurdundaki borsaya yazılır; başka borsalardaki
    kopyaları alınmaz. Yurdunda işlem görmüyorsa _FIRST sırasındaki ilk borsaya yazılır. ABD'deki kopyalar (ADR) ile borsa_cift.csv'dekiler kalır
    ama işaretlenir (dup, home: asıl hisse): toplamlara girmezler."""
    at: Dict[str, Tuple[Borsa, bool]] = {}
    for b in borsa.every():
        for e in b.dirs:
            if not e.startswith("td:") and e != "ek":
                at[e.lstrip("+")] = (b, e.startswith("+"))
    at["IST"] = (borsa.need("TR"), False)
    home: Dict[str, List[tuple]] = {}
    other: Dict[str, List[tuple]] = {}
    odd: List[tuple] = []
    seen: Dict[Tuple[str, str], int] = {}                       # (borsa, şirket) ana pazarda var
    isins: Dict[str, str] = {}                                  # yurdunda işlem gören şirketlerin asıl hissesi: ISIN ile
    names: Dict[Tuple[str, str], List[tuple]] = {}              # ve (ad anahtarı, ülke) ile; yalnız ad yetmez, kısa adlar çakışıyor (CSG: Çek, Çin ve Güney Afrika şirketi)
    twin = _twins()
    both, kept = set(twin) | set(twin.values()), {}
    for x in it:
        b, second = at.get(x["exchange"], (None, False))
        if b is None or _DR.search(x["symbol"]) or b.id == "CA" and " CDR" in x["name"]:
            continue
        mine = x["country"] in b.home if x["country"] else x["isin"][:2] == ("GB" if b.id == "GB" else b.id)
        ccy = yahoo.money(x["currency"])[0].upper()
        r = {q: x[q] for q in ("symbol", "name", "country", "isin", "sector", "industry", "market_cap", "exchange")}
        if x["symbol"] in both:
            kept[x["symbol"]] = (b.id, dict(r, ccy=ccy))
        k = firm(x["name"])
        if ccy != b.ccy:
            if mine and not second and not _YAN.search(x["symbol"]) and findb.SIZE.get(x["market_cap"], 0) >= 4:
                odd.append((b.id, k, dict(r, ccy=ccy)))
            continue
        if mine:
            home.setdefault(b.id, []).append((k, second, r))
            if not second:
                seen[(b.id, k)] = seen[(b.id, x["symbol"].rpartition(".")[0])] = 1
        elif not second and x["sector"] and x["country"] and (x["country"], x["isin"][:2]) != ("United States", "US") and (b.id == "US" or not _CDR.search(x["name"])):
            other.setdefault(k, []).append((b.id, r))
    for m, k, r in odd:
        if (m, k) not in seen:
            seen[(m, k)] = 1
            home.setdefault(m, []).append((k, False, r))
    out: Dict[str, Tuple[str, dict]] = {}
    for m, xs in home.items():
        for k, second, r in xs:
            if m not in ("TR", "US") and second and ((m, k) in seen or (m, r["symbol"].rpartition(".")[0]) in seen or findb.SIZE.get(r["market_cap"], 0) < _MIN.get(r["exchange"], 3)):
                continue
            s = _sym(m, r["symbol"])
            if r["isin"]:
                isins.setdefault(r["isin"], s)
            names.setdefault((k, r["country"]), []).append((s, r))
            if m != "TR":
                out[r["symbol"]] = (m, r)
    rank = {m: i for i, m in enumerate(_FIRST)}
    for k, ys in other.items():
        for land in {r["country"] for _, r in ys}:
            xs = [x for x in ys if x[1]["country"] == land]
            asil = next((isins[r["isin"]] for _, r in xs if r["isin"] in isins), "") or _asil(names.get((k, land), []), xs[0][1])
            us = [r for m, r in xs if m == "US"]
            out.update((r["symbol"], ("US", dict(r, dup=1, home=asil) if asil else r)) for r in us)
            if asil or us or not (xs := [x for x in xs if x[0] in rank]):
                continue
            best = min((m != r["isin"][:2], rank[m]) for m, r in xs)[1]
            out.update((r["symbol"], (m, r)) for m, r in xs if rank[m] == best and findb.SIZE.get(r["market_cap"], 0) >= 2)
    for c in [c for c, (m, r) in out.items() if m == "NO" and c.endswith("O.OL") and c[:-4] + ".OL" in out and firm(out[c[:-4] + ".OL"][1]["name"]) == firm(r["name"])]:
        del out[c]                                                                    # Oslo'da her büyük hissenin küsurat pazarındaki ikizi: EQNRO.OL
    for c, a in twin.items():
        if a in kept:
            m, r = kept[a]
            out[a] = (m, r)
            if c in kept:
                out[c] = (kept[c][0], dict(kept[c][1], dup=1, home=_sym(m, a)))
    return out


def _extra() -> List[dict]:
    """config/borsa_ek.csv"""
    return _table("borsa_ek.csv", ("m", "code", "name", "sector", "industry", "size"))


_KOPYA = re.compile(r"\s+(?:Ordinary Shares?|Common Stock|Registered Shares?|(?:Un)?sponsored|Inhaber[- ]?A\w*)\b.*$", re.I)
_UNVAN = [(re.compile(a, re.I), b) for a, b in (
    (r"\bKommanditgesellschaft auf Aktien\b", "KGaA"), (r"\bAktiengesellschaft(?: in M[uü]nchen)?", "AG"), (r"\bPublic Limited Company\b", "plc"), (r"\bPublic Company Limited\b", "PCL"), (r"\bPublic Joint Stock Company\b", "PJSC"), (r"\bJoint[ -]Stock Company\b", "JSC"),
    (r"\bSoci[eé]t[eé] Anonyme\b", "SA"), (r"\bSociedad An[oó]nima\b", "SA"), (r"\bSociet[aà] per Azioni\b|\bS\.p\.A\.?", "SpA"), (r"\bAktiebolag(?:et)?\b", "AB"), (r"\bS\.A\.B\. de C\.V\.", "SAB"), (r"\bS\.A\.(?=\s|,|$)", "SA"), (r"\bN\.V\.", "NV"), (r"\bIncorporated\b", "Inc."), (r"\bCorporation\b", "Corp."),
    (r",? Co(?:mpany|\.)?,? (?:Limited|Ltd\.?)(?=\s|$)", " Co."), (r"\bLimited\b", "Ltd."), (r"\bBerhad\b", "Bhd"), (r"\s*\(publ\)", ""), (r"\bGroup Holdings?\b", "Group"))]


def clean(name: str) -> str:
    """Kaynağın adındaki fazlalık: “ABC LTD ORDINARY SHARES” kısalır, şirket türü kısaltılır (Aktiengesellschaft → AG), BÜYÜK HARF adlar okunur yazılır."""
    s = " ".join(_KOPYA.sub("", name).split())
    if len(s) > 6 and s.upper() == s and re.search(r"[A-Z]{5}", s):
        s = " ".join(w if len(w) <= 3 and not re.search(r"[AEIOU]", w) or w in ("AG", "SE", "SA", "NV", "AB", "ASA", "PLC", "II", "III", "IV") else w.capitalize() for w in s.split())
    for a, b in _UNVAN:
        s = a.sub(b, s)
    return " ".join(s.split()).rstrip(" ,") or name


def directory(ctx=None, raw: Optional[bytes] = None) -> str:
    """Bütün borsaların şirket listesi. Ayda bir yenilenir; kaynaktan düşen şirket silinmez, pasif olur."""
    step = ctx.step if ctx else lambda *a: None
    step(0, 5, "dizin iniyor")
    b = raw or findb.download()
    step(1, 5, "şirketler borsalara dağıtılıyor")
    ist: Dict[str, Tuple[Optional[str], str]] = {}

    def through():
        for x in findb.rows(b):
            if x["exchange"] == "IST":
                ist[x["symbol"].partition(".")[0]] = (findb.SECTOR.get(x["sector"]), findb.INDUSTRY.get(x["industry"], x["industry"]))
            yield x
    pick = choose(through())
    meta = lambda x: {k: v for k, v in (("ind", findb.INDUSTRY.get(x["industry"], x["industry"])), ("sz", findb.SIZE.get(x["market_cap"], 0)), ("ctry", x["country"]), ("dup", x.get("dup")), ("home", x.get("home"))) if v}
    out: List[dict] = []
    for code, (m, x) in pick.items():
        if m != "US":
            out.append({"kind": "INT", "code": code, "name": clean(x["name"]), "ccy": x.get("ccy") or borsa.need(m).ccy, "grp": m, "sector": findb.SECTOR.get(x["sector"]), "isin": x["isin"] or None, "meta": meta(x), "alt": x["name"]})
    got = {r["code"] for r in out}
    names = {(r["grp"], firm(r["name"])) for r in out}
    step(2, 5, "küçük borsaların listeleri")
    lost = []
    for mk in markets():
        for e in mk.dirs:
            if e.startswith("td:"):
                try:
                    for x in twelve.stocks(e[3:]):
                        code = f"{x['code']}.{mk.yahoo[0]}"
                        if code not in got and x["ccy"] == mk.ccy and (mk.id, firm(x["name"])) not in names and x["typ"] in ("Common Stock", "REIT", "Preferred Stock"):
                            got.add(code)
                            out.append({"kind": "INT", "code": code, "name": clean(x["name"]), "ccy": mk.ccy, "grp": mk.id, "meta": {}})
                except FetchError as err:
                    log.info("%s listesi alınamadı: %s", mk.country, err)
                    lost.append(mk.id)
    for x in _extra():
        code = f"{x['code']}.{borsa.need(x['m']).yahoo[0]}"
        if code not in got:
            got.add(code)
            out.append({"kind": "INT", "code": code, "name": x["name"], "ccy": borsa.need(x["m"]).ccy, "grp": x["m"], "sector": findb.SECTOR.get(x["sector"]), "meta": {"ind": findb.INDUSTRY.get(x["industry"], x["industry"]), **({"sz": int(x["size"]), "ctry": borsa.need(x["m"]).home[0]} if x.get("size") else {})}})
    own = {c: json.loads(mt) for c, mt in mdb.tuples("SELECT code,meta FROM inst WHERE kind IN ('INT','US') AND json_extract(meta,'$.sh')=1")}           # piyasa değerinden bulunan sınıflar
    for r in out:
        if r["code"] in own and not r["meta"].get("sz"):
            r["meta"].update(sz=own[r["code"]]["sz"], sh=1)
    was = mdb.val("SELECT COUNT(*) FROM inst WHERE kind='INT' AND active=1", default=0)
    if len(out) < max(15000, 0.8 * was):
        raise FetchError(errors.CONTRACT, f"Dizinde beklenenden az şirket var: {len(out)}, eldeki {was}", source="FinanceDatabase")
    inst.upsert(out)
    gone = [(s,) for s, g, c in mdb.tuples("SELECT sym,grp,code FROM inst WHERE kind='INT' AND active=1") if c not in got and g not in lost]
    mdb.many("UPDATE inst SET active=0 WHERE sym=? AND NOT EXISTS (SELECT 1 FROM kv WHERE k='elle:'||inst.sym)", gone)
    step(3, 5, "ABD şirketlerinin sektörleri")
    us = {c.replace("-", "."): x for c, (m, x) in pick.items() if m == "US"}
    up = []
    for i, c, mt in mdb.tuples("SELECT id,code,meta FROM inst WHERE kind='US'"):
        x = us.get(c)
        if x:
            old = json.loads(mt) if mt else {}
            new = meta(x)
            old = {k: v for k, v in old.items() if k not in ("dup", "home") + (("sh",) if new.get("sz") else ())}
            up.append((findb.SECTOR.get(x["sector"]), x["isin"] or None, json.dumps({**old, **new}, ensure_ascii=False), i))
    mdb.many("UPDATE inst SET sector=?, isin=COALESCE(?,isin), meta=? WHERE id=?", up)
    inst.clear()
    step(4, 5, "tanıtım yazıları")
    ids = {c: i for i, c in mdb.tuples("SELECT id,code FROM inst WHERE kind='INT' AND active=1")}
    ids.update((c.replace(".", "-"), i) for i, c in mdb.tuples("SELECT id,code FROM inst WHERE kind='US'"))
    prof = []
    for x in findb.rows(b):
        i = ids.get(x["symbol"]) if x["symbol"] in pick else None
        if i and (x["summary"] or x["website"]):
            prof.append((i, zlib.compress(json.dumps({"s": x["summary"], "w": x["website"], "c": x["city"], "u": x["country"]}, ensure_ascii=False).encode("utf-8"), 9)))
    mdb.many("INSERT OR REPLACE INTO wprof(inst,data) VALUES(?,?)", prof)
    cache.write("gics", ist)
    cache.write("dizin", {"n": len(out), "us": len(up)})
    return f"{len(out)} şirket, {len(up)} ABD şirketi, {len(prof)} tanıtım" + (f"; alınamayan liste: {', '.join(lost)}" if lost else "")


# Borsa İstanbul'un sektörü → GICS; dizinde bulunmayan şirketler için
BIST_SEKTOR = {"Holding ve yatırım": "Sanayi", "Kimya, petrol ve plastik": "Malzeme", "Gayrimenkul YO": "Gayrimenkul", "Gıda ve içecek": "Temel tüketim", "Metal eşya ve makine": "Sanayi", "Elektrik": "Kamu hizmetleri", "Bilişim": "Teknoloji", "Metal ana": "Malzeme",
               "Ticaret": "Döngüsel tüketim", "Taş ve toprak": "Malzeme", "Tekstil ve deri": "Döngüsel tüketim", "Diğer hizmet": "Döngüsel tüketim", "Orman, kağıt ve basım": "Malzeme", "Bankacılık": "Finans", "İnşaat": "Sanayi", "Turizm": "Döngüsel tüketim",
               "Diğer mali": "Finans", "Ulaştırma": "Sanayi", "Finansal kiralama ve faktoring": "Finans", "Menkul kıymet YO": "Finans", "Aracı kurum": "Finans", "Sigorta": "Finans", "Madencilik": "Malzeme", "Diğer sınai": "Sanayi", "Teknoloji": "Teknoloji",
               "Spor": "İletişim", "İletişim": "İletişim"}


def gics(code: str, sector: Optional[str] = None) -> Tuple[str, str]:
    """BIST hissesinin dünya sınıflaması: (sektör, sanayi kolu). Dizinde yoksa borsanın kendi sektöründen, kol boş."""
    x = ((cache.read("gics") or ({},))[0]).get(code)
    return (x[0], x[1]) if x and x[0] else (BIST_SEKTOR.get(sector or "", "Sınıflanmamış"), "")


def gics_say(kol: str) -> int:
    """Borsa İstanbul'da o sanayi kolundaki şirket sayısı."""
    return sum(len(x) > 1 and x[1] == kol for x in ((cache.read("gics") or ({},))[0]).values())


def profile(r: dict) -> dict:
    """{"s": tanıtım (İngilizce), "w": site, "c": şehir, "u": ülke}"""
    b = mdb.val("SELECT data FROM wprof WHERE inst=?", r["id"])
    return json.loads(zlib.decompress(b)) if b else {}


# --- toplu kotasyon ----------------------------------------------------------------------------------------------------
def source(r: dict) -> str:
    """Tek hissenin kotasyon ve geçmiş kaynağı: CNBC kodu ya da "yh:" ile Yahoo kodu."""
    cn, yh = codes(r)
    return cn or ("yh:" + yh if yh else "")


def fits(r: dict, q: dict) -> bool:
    """CNBC'nin yanıtı bu hissenin mi? Aynı kod başka borsadaki başka kâğıdın olabilir, onu parası ele verir. Fiyatı ya da günü olmayan yanıt da alınmaz."""
    return (q["px"] or 0) > 0 and bool(q["ld"]) and (not q["ccy"] or q["ccy"] == (r["ccy"] or borsa.of(r).ccy))               # type: ignore[union-attr]


OLAY = ("er_d", "er_est", "er_when", "ex_d", "ex_a")           # hisseyi bekleyen günler: cnbc._events
KEEP = ("y_high", "y_low", "mcap", "pe", "fpe", "eps", "feps", "beta", "div", "dy", "rev", "roe", "margin", "gross", "de", "psr", "pb", "ev", "shares", "ebitda", "avg_vol", "state", "ld", *OLAY)


def refresh(m: str, ctx=None, rs: Optional[List[dict]] = None, full: bool = True) -> int:
    """Borsanın bütün hisselerinin kotasyonu: önce CNBC, orada olmayanlar Yahoo (20'lik). Hangi kaynağın hangi kodu tanıdığı saklanır;
    tanımayan kaynağa o kod ayda bir yeniden sorulur.
    CNBC ABD kodlarını tek tek topladığı için yavaştır (kod başına 0,2 sn): küçük şirketlerin fiyatı Yahoo'dan gelir, piyasa değeri ve oranları
    haftada bir CNBC'den yenilenir ve aradaki günlerde fiyatla ölçeklenir. full=False seans içi ara yenilemedir, kapanış sayılmaz.
    Ayarlardan kapatılmış kaynak hiç yokmuş gibidir: kalan kaynağın verdikleriyle yetinilir.
    CNBC'nin günü son seansın gerisindeyse ya tatildir ya da kaynak seansı atlamıştır; Yahoo o günü biliyorsa fiyatlar oradan gelir (_late).
    Yarıda kalan tur kaldığı yerden sürer: son kapanıştan sonra alınmış fiyat yeniden sorulmaz."""
    b = borsa.need(m)
    rs = rs if rs is not None else rows(m)
    now = time.time()
    off = [health.closed(k) for k in ("cnbc", "yahoo")]
    pair = lambda r: tuple("" if z else x for z, x in zip(off, symbols(b, r["code"])))
    if any(off) and rs and not any(any(pair(r)) for r in rs):
        raise kaynak.engel("yahoo" if off[1] else "cnbc")
    st = {i: (cn, yh, tried or 0) for i, cn, yh, tried in mdb.tuples("SELECT inst,cn,yh,tried FROM wser WHERE m=?", m)}
    if full:
        have = {i for i, in mdb.tuples("SELECT i.id FROM quotes q JOIN inst i ON i.sym=q.sym WHERE i.kind=? AND i.grp=? AND q.fetched BETWEEN ? AND ?", *_grp(m), borsa.last_close(b).timestamp() + 25 * 60, now)}
        rs = [r for r in rs if r["id"] not in have or not any(st.get(r["id"], ())[:2])]
    was = {s: x for s, *x in mdb.tuples("SELECT q.sym,q.px,q.extra,q.fetched FROM quotes q JOIN inst i ON i.sym=q.sym WHERE i.kind=? AND i.grp=?", *_grp(m))}
    turn = borsa.local(b).toordinal() % 7
    cn: Dict[str, dict] = {}
    yh: Dict[str, dict] = {}
    for r in rs:
        c, y = pair(r)
        k = st.get(r["id"], (None, None, 0))
        if c and k[0] == 2:
            c = alt(b, r["code"])
        again = now - k[2] > 30 * 86400
        slow = m == "US" and r["sym"] in was and (r["meta"].get("sz") or 0) < 4 and r["id"] % 7 != turn and k[1] != 0
        if c and not (slow and y) and (k[0] != 0 or again or not y):
            cn[c] = r
        elif y and (k[1] != 0 or again):
            yh[y] = r
    size = 25 if m == "US" else 50
    tot = len(cn) / size + len(yh) / yahoo.BATCH or 1
    done, n = [0], [0]
    mark: List[tuple] = []
    errs: List[FetchError] = []
    new: Dict[str, tuple] = {}                                                     # CNBC'den bu turda gelen: sembol → (satırı, günü, fiyatı, ek alanları)
    old = tr.ymd(borsa.local(b).date() - dt.timedelta(days=45))                    # aylardır işlem görmeyen kod dizinde kalmış olabilir

    def skip(e: FetchError) -> None:
        """Tek partinin bozuk yanıtı ötekileri bekletmez; borsa yine de tamamlanmış sayılmaz. Kaynak kapalıysa ya da üst üste veremiyorsa iş durur."""
        errs.append(e)
        if over():
            raise e

    def over() -> bool:
        return len(errs) > 4 or any(e.kind not in (errors.CONTRACT, errors.EMPTY, errors.TRANSIENT) for e in errs)

    def put(out: List[tuple]) -> None:
        quotes._put(out)
        n[0] += len(out)
        done[0] += 1
        if ctx:
            ctx.step(min(done[0], tot), tot, b.country)

    def gone(r: dict, j: int) -> Tuple[int, float]:
        """Kaynağın (0 CNBC, 1 Yahoo) vermediği kod: (tanıyor sayılsın mı, ne zamandır yok). Bildiği kodu bir gün boyunca vermeyen kaynak artık tanımıyordur;
        bir anlık boş yanıt bildiğini unutturmaz, yoksa o hisse bir ay sorulmazdı. Tek kaynaklı borsada düşenleri dizin ayıklar."""
        k = st.get(r["id"], (None, None, 0))
        t = k[2] if not j or r["sym"] in was and k[2] > was[r["sym"]][2] else 0          # sonradan fiyat geldiyse o boşluk Yahoo'nun değildir
        if k[j] and not (b.served and 20 * 3600 < now - t < 5 * 86400):
            return k[j], t if now - t <= 20 * 3600 else now
        return 0, now

    def ask(by: Dict[str, dict]) -> List[str]:
        """Kodları CNBC'ye sorar, gelenleri yazar; dönen: gelmeyenler."""
        def one(part: List[str]) -> List[str]:
            out, got = [], set()
            try:
                qs = [] if over() else cnbc.quotes(part)
            except FetchError as e:
                skip(e)
                return []
            for q in qs:
                r = by.get(q["cs"])
                if r is None or not fits(r, q) or q["ld"] < old:
                    continue
                got.add(q["cs"])
                w = row(r["sym"], sane(r, q), now)
                new[r["sym"]] = (r, q["ld"], w[1], w[-1])
                out.append(w)
            mark.extend([(by[c]["id"], m, 1 if c == symbols(b, by[c]["code"])[0] else 2, None, None) for c in got])
            put(out)
            return [c for c in part if c not in got]
        ks = list(by)
        return [c for x in req.each(one, [ks[i:i + size] for i in range(0, len(ks), size)], 3) for c in x]
    try:
        miss = ask(cn)
        lost = [(cn[c], *gone(cn[c], 0)) for c in miss]
        mark += [(r["id"], m, k, None, t) for r, k, t in lost]                            # ikinci yazımla gelenin işareti bunun üstüne yazılır
        if len(miss) == len(cn) and sum(k > 0 for _, k, _ in lost) >= 20:                 # bildiği yirmi kodun hiçbirini vermiyorsa kusur kodlarda değil
            raise FetchError(errors.EMPTY, source="CNBC")
        two = {x: r for r, _, _ in lost for x in [alt(b, r["code"])] if x and x not in cn}
        left = set(ask(two)) if two else set()
        kept = {r["id"] for r, k, _ in lost if k}
        for r, _, _ in lost:
            x, y = alt(b, r["code"]), pair(r)[1]
            if y and (x not in two or x in left):
                yh[y] = r
        if full and b.served and not off[1]:
            for r, d, px, ex in _late(b, list(new.values())):
                yh[pair(r)[1]] = r
                was[r["sym"]] = (px, json.dumps(dict(json.loads(ex), av_d=d)), now)          # değer, çarpan ve ortalama hacim CNBC'nin az önce verdiğinden taşınır
        ys = list(yh)
        for i in range(0, len(ys), yahoo.BATCH):
            part = ys[i:i + yahoo.BATCH]
            try:
                v = yahoo.restore(yahoo.spark(part, "5d"))
            except FetchError as e:
                if e.kind != errors.NOTFOUND:
                    skip(e)
                    continue
                v = {}
            out = []
            for y in part:
                r, x = yh[y], v.get(y)
                d = borsa.day_of(b, x["t"][-1]) if x and x["c"][-1] > 0 else 0
                if d < old:
                    k, t = gone(r, 1)
                    mark.append((r["id"], m, None, k, None if r["id"] in kept else t))             # tried CNBC'nin ilk boşluğunu tutuyor, üstüne yazılmaz
                    continue
                mark.append((r["id"], m, None, 1, None))
                px, prev = x["c"][-1], x["c"][-2] if len(x["c"]) > 1 else x["prev"]
                k = unit(r, b, px)
                px = tidy(px / k)
                out.append((r["sym"], px, tidy(prev / k) if prev else None, None, None, None, None, None, None, None, x["t"][-1], now, "Yahoo", 15, json.dumps(carry(was.get(r["sym"]), px, d))))
            put(out)
        if errs:
            raise errs[0]
    finally:
        mdb.many("""INSERT INTO wser(inst,m,cn,yh,tried) VALUES(?,?,?,?,?) ON CONFLICT(inst) DO UPDATE SET m=excluded.m, cn=COALESCE(excluded.cn,cn), yh=COALESCE(excluded.yh,yh),
                    tried=CASE WHEN excluded.cn>0 AND excluded.tried IS NULL THEN NULL ELSE COALESCE(excluded.tried,tried) END""", mark)
    out = [i for i, code, k, y in mdb.tuples("SELECT i.id,i.code,w.cn,w.yh FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=? AND i.active=1 AND w.tried IS NOT NULL AND COALESCE(w.cn,0)=0 AND COALESCE(w.yh,0)=0", m)
           for a, z in [symbols(b, code)] if (k == 0 or not a) and (y == 0 or not z)]
    if out:                                                                       # sorulan hiçbir kaynağın tanımadığı: borsadan çıkmış
        mdb.many("UPDATE inst SET active=0 WHERE id=?", [(i,) for i in out])
        inst.clear()
    if full:
        mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "wq:" + m, now)
    touch(m)
    return n[0]


def _late(b: Borsa, new: List[tuple], top: int = 1200) -> List[tuple]:
    """CNBC'nin son seansı atladığı borsada yeniden Yahoo'dan sorulacak hisseler, büyükten küçüğe. Tatil listesi tutulmaz: CNBC'nin en büyük yüz hissede
    verdiği gün son iş gününden eskiyse Yahoo'nun ilk yirmisine bakılır; orada da o gün yoksa borsa kapalıydı."""
    need = tr.ymd(borsa.local(b, borsa.last_close(b)).date())
    xs = sorted((x for x in new if symbols(b, x[0]["code"])[1]), key=lambda x: (-(x[0]["meta"].get("sz") or 0), x[0]["sym"]))
    if len(xs) < 20 or sum(x[1] < need for x in xs[:100]) < 0.8 * len(xs[:100]):
        return []
    try:
        v = yahoo.spark([symbols(b, x[0]["code"])[1] for x in xs[:yahoo.BATCH]], "5d")
    except FetchError:
        return []
    ds = [borsa.day_of(b, x["t"][-1]) for x in v.values() if x and x["t"]]
    return [x for x in xs[:top] if x[1] < need] if ds and sum(d >= need for d in ds) * 2 > len(ds) else []


def live(m: str) -> int:
    """Seans sürerken açık ekran için: çağrı sayısı 45'i geçmeyecek kadar şirket, büyükler önce."""
    b = borsa.need(m)
    rs = rows(m)
    miss = {i for (i,) in mdb.tuples("SELECT inst FROM wser WHERE m=? AND cn=0", m)}
    for sz in range(1, 6):
        yh = sum(1 for r in rs if r["id"] in miss or not symbols(b, r["code"])[0])
        if (len(rs) - yh) / (25 if m == "US" else 50) + yh / yahoo.BATCH <= 45:
            break
        rs = [r for r in rs if (r["meta"].get("sz") or 0) > sz]
    n = refresh(m, None, rs, full=False)
    brief(m)
    return n


def _grp(m: str) -> Tuple[str, str]:
    return ("US", US) if m == "US" else ("INT", m)


def row(sym: str, q: dict, now: float) -> tuple:
    """CNBC kotasyonu → quotes satırı."""
    return (sym, q["px"], q["prev"], q["o"], q["h"], q["l"], q["vol"] or None, (q["vol"] or 0) * q["px"] or None, None, None, min(q["ts"] or now, now), now, "CNBC", q["delay"],
            json.dumps({k: q[k] for k in KEEP if q.get(k) is not None}, ensure_ascii=False))


_STEP = (5e7, 3e8, 2e9, 1e10, 2e11)       # findb.SIZE sınıflarının dolar sınırları
_true: Optional[Tuple[float, Dict[str, float]]] = None


def _shares() -> Dict[str, float]:
    """{sembol: bilançodaki pay sayısı}, yalnız CNBC'ninki yanlış olan şirketler"""
    global _true
    at = mdb.val("SELECT fetched FROM kv WHERE k='wpay'", default=0)
    if _true is None or _true[0] != at:
        v = cache.read("wpay")
        _true = (at, v[0] if v else {})
    return _true[1]


def _cap(cap: float, px: float, sz: Optional[int], n: Optional[float], ccy: str) -> Optional[float]:
    """Akla uygun piyasa değeri; kuralı sane anlatır. n: bilançodaki pay sayısı, sz: dizindeki büyüklük sınıfı"""
    if n is not None:
        return n * px if n else None
    k = _fx(ccy, "USD") if sz and sz < 5 and ccy else None
    return None if k and cap * k >= 4e9 and bisect_right(_STEP, cap * k) + 1 - sz >= 2 else cap             # type: ignore[operator]


def sane(r: dict, q: dict) -> dict:
    """CNBC birkaç şirkette pay sayısını, dolayısıyla piyasa değerini yanlış veriyor (James Hardie'de beş kat). Bilançosu okunmuş şirkette pay sayısı
    oradan alınır; okunmamışsa dizindeki büyüklük sınıfını en az iki basamak aşan ve 4 milyar doları geçen değer yazılmaz. Kural kaydı okurken de uygulanır
    (_read): kuraldan önce yazılmış kayıt bir sonraki kotasyona kadar listenin başında kalmasın."""
    cap, px, sz = q.get("mcap"), q.get("px"), (r.get("meta") or {}).get("sz")
    if not cap or not px:
        return q
    new = _cap(cap, px, sz, _shares().get(r["sym"]), r.get("ccy") or "")
    if new != cap:
        q.update(mcap=new, psr=q["psr"] * new / cap if new and q.get("psr") else None)
    return q


def _wrong(e: dict, px: float, n: float, nd: Optional[float]) -> bool:
    """Kaynağın pay sayısı mı yanlış, bilançodaki (n) mi? İkisi iki kata yakın ya da fazla ayrılıyorsa piyasa değerine başka yoldan bakılır: önce firma değeri − net borç,
    o ikisine de uzaksa F/K × son 12 ayın kârı. Bilançodaki sayı bölünmeden önceki sayı da olabilir; hiçbiri onu doğrulamıyorsa kaynağa dokunulmaz."""
    old, own, ev = (e.get("shares") or 0) * px, n * px, e.get("ev") or 0
    if not own or not old or 0.55 < old / own < 1.8:
        return False
    far = lambda x, y: abs(math.log(x / y))
    a = ev - nd if nd is not None and ev > nd else ev
    if a > 0 and far(old, a) < 0.35:
        return False
    if a > 0 and far(own, a) + 0.3 < far(old, a):
        return True
    b = (e.get("pe") or 0) * (e.get("rev") or 0) * (e.get("margin") or 0) / 100
    return b > 0 and (e.get("pe") or 0) > 0 and far(own, b) + 0.3 < far(old, b)


def learn(r: dict, n: Optional[float], nd: Optional[float] = None) -> None:
    """Bilançodaki pay sayısı (n) ve net borçla (nd, hissenin parasıyla) kaynağın pay sayısı sınanır; yanlışsa bundan sonra n kullanılır.
    Şirketin bütün pay grupları birlikte bakılır; Brezilya'nın sepetlerine bakılmaz, onların değeri içindeki paylardan bulunur. ABD'deki kopyalara (ADR) da
    bakılmaz: orada bir pay birden çok hisseyi temsil edebilir."""
    m = "US" if r["kind"] == "US" else r["grp"]
    if not n or r["kind"] == "US" and r["meta"].get("dup"):
        return
    root, key = _root(m, r["code"]), firm(str(r["name"]))
    have, new = _shares(), {}
    cn = mdb.val("SELECT json_extract(extra,'$.shares') FROM quotes WHERE sym=? AND src='CNBC'", r["sym"])
    for sym, code, name, px, ex in mdb.tuples("""SELECT i.sym,i.code,i.name,q.px,q.extra FROM inst i JOIN quotes q ON q.sym=i.sym WHERE i.kind=? AND i.grp=? AND i.active=1
                                                 AND q.src='CNBC' AND (i.sym=? OR substr(i.code,1,?)=? OR json_extract(q.extra,'$.shares')=?)""", *_grp(m), r["sym"], len(root), root, cn):
        e = json.loads(ex or "{}")
        if _unit(m, code) or sym != r["sym"] and (firm(str(name)) != key or _root(m, code) != root and e.get("shares") != cn) or not px:
            continue
        bad = _wrong(e, px, n, nd)
        if bad == (sym in have) and (not bad or have[sym] == n):
            continue
        new[sym] = float(n) if bad else None
        if bad:
            own = n * px
            k = own / e["mcap"] if e.get("mcap") else None
            e.update(mcap=own, **({"psr": e["psr"] * k} if k and e.get("psr") else {}))
            mdb.ex("UPDATE quotes SET extra=? WHERE sym=?", json.dumps(e, ensure_ascii=False), sym)
            log.info("%s: pay sayısı kaynakta %.4g, bilançoda %.4g; bilanço kullanılıyor", sym, e["shares"], n)
    if new:
        cache.write("wpay", {s: v for s, v in dict(have, **new).items() if v}, src="CNBC, Yahoo")


def carry(was: Optional[tuple], px: float, d: int) -> dict:
    """Yalnız fiyat gelen günde önceki temel verileri yeni fiyata taşır: piyasa değeri ve çarpanlar fiyatla, temettü verimi tersiyle ölçeklenir."""
    out: dict = {"ld": d}
    if not was or not was[0]:
        return out
    k, e = px / was[0], json.loads(was[1] or "{}")
    if not 0.4 < k < 2.5:                                       # bölünme olabilir; pay sayısı bilinmeden taşınmaz
        return out
    if "mcap" not in e:                                         # hiç CNBC'den gelmemiş: volumes()'ın yazdığından başka veri yok
        e = {f: e[f] for f in ("avg_vol", "av_d") if f in e}
    out = dict(e, ld=d)
    cap = e.get("mcap")
    for f in ("mcap", "pe", "fpe", "psr", "pb"):
        if e.get(f) is not None:
            out[f] = e[f] * k
    if e.get("ev") is not None:
        out["ev"] = e["ev"] + cap * (k - 1)
    if e.get("dy"):
        out["dy"] = e["dy"] / k
    for f, g in (("y_high", max), ("y_low", min)):
        if e.get(f):
            out[f] = g(e[f], px)
    if not e.get("av_d") or (tr.to_date(d) - tr.to_date(e["av_d"])).days > 30:      # ortalama hacmi volumes() yazmadıysa bayattır
        out.pop("avg_vol", None)
    return out


def volumes(m: str, ctx=None, limit: int = 400) -> int:
    """CNBC'nin tanımadığı orta ve büyük şirketlerin hacmi. Yahoo'nun toplu fiyat yanıtında hacim yoktur; kapanıştan sonra hisse başına bir çağrıyla
    günün hacmi, aralığı ve on günlük ortalama yazılır."""
    b = borsa.need(m)
    rs = mdb.rows("""SELECT i.id,i.sym,i.code,i.ccy,q.extra FROM wser w JOIN inst i ON i.id=w.inst JOIN quotes q ON q.sym=i.sym
                     WHERE w.m=? AND i.active=1 AND w.yh=1 AND COALESCE(w.cn,0)=0 AND json_extract(i.meta,'$.sz')>=4 ORDER BY json_extract(i.meta,'$.sz') DESC, i.id LIMIT ?""", m, limit)
    rs = [(r, json.loads(r["extra"] or "{}")) for r in rs]
    rs = [(r, e) for r, e in rs if e.get("ld") and (e.get("av_d") or 0) < e["ld"]]
    n = 0
    for j, (r, e) in enumerate(rs):
        if ctx:
            ctx.step(j, len(rs), f"{b.country}, hacim")
        try:
            v = yahoo.chart(symbols(b, r["code"])[1], "1mo")
        except FetchError as x:
            if x.kind not in (errors.NOTFOUND, errors.CONTRACT, errors.EMPTY):
                raise
            continue
        h = [x for x in v["bars"] if x["v"]]
        if not h or v["meta"]["ccy"] != (r["ccy"] or b.ccy):
            continue
        d, x, q = borsa.day_of(b, h[-1]["t"]), h[-1], [y["v"] for y in h[-10:]]
        e.update(avg_vol=sum(q) / len(q), av_d=e["ld"])
        t = (x["o"], x["h"], x["l"], x["v"], x["v"] * x["c"]) if d == e["ld"] else (None,) * 5
        mdb.ex("UPDATE quotes SET o=?,h=?,l=?,vol=?,val=?,extra=? WHERE sym=?", *t, json.dumps(e), r["sym"])
        n += 1
    if n:
        touch(m)
    return n


def tidy(x: float) -> float:
    """Kaynağın 32 bitlik sayısındaki kuyruk: 345,6700134 → 345,67"""
    return float("%.7g" % x)


def unit(r: dict, b: Borsa, px: float) -> int:
    """Kaynağın fiyatını ana paraya bölen sayı. Londra'da birkaç kâğıt peniyle değil sterlinle yazılır; bilinen fiyatla karşılaştırılır."""
    if b.unit == 1 or r.get("ccy") and r["ccy"] != b.ccy:
        return 1
    q = mdb.val("SELECT px FROM quotes WHERE sym=?", r["sym"])
    return 1 if q and px / q < b.unit ** 0.5 / 2 else b.unit                 # 10'a 1 bölünen kâğıtta oran 100 değil 10 olur


def level(cs: Sequence[float], u: int, px: Optional[float] = None) -> List[float]:
    """Kapanışları aynı birime getiren çarpanlar, çoğu 1. Yahoo Londra ve Tel Aviv'de kimi günü peniyle, kimini sterlinle verir: u katının yarısı ile
    iki katı arasında bir sıçrama fiyat hareketi değildir. Sondan başa doğru her gün bir sonrakiyle karşılaştırılır. px: bilinen son fiyat; araya gün girebileceği için ona daha gevşek bakılır."""
    out, ref, t = [1.0] * len(cs), px or (cs[-1] if cs else 0.0), 3.0 if px else 2.0
    for j in range(len(cs) - 1, -1, -1):
        r = cs[j] / ref if ref else 1.0
        if r > 10 or r < 0.1:
            out[j] = next((f for f in (1 / u, u) if 1 / t < r * f < t), 1.0)
        ref, t = cs[j] * out[j], 2.0
    return out


# --- bir yıllık kapanışlar ------------------------------------------------------------------------------------------------
_ORG = dt.date(2000, 1, 1).toordinal()
KEEP_DAYS = 400                         # takvim günü


def _pack(ds: List[int], cs: List[float]) -> Tuple[bytes, bytes]:
    a, c = array("H", [tr.to_date(d).toordinal() - _ORG for d in ds]), array("f", cs)
    if sys.byteorder == "big":
        a.byteswap()
        c.byteswap()
    return a.tobytes(), c.tobytes()


@functools.lru_cache(maxsize=None)
def _day(k: int) -> int:
    """Saklanan gün sayısı → 20261224"""
    return tr.ymd(dt.date.fromordinal(k + _ORG))


def _unpack(d: bytes, c: bytes) -> Tuple[array, array]:
    a, x = array("H"), array("f")
    a.frombytes(d)
    x.frombytes(c)
    if sys.byteorder == "big":
        a.byteswap()
        x.byteswap()
    return a, x


def closes(sym: str) -> Tuple[List[int], List[float]]:
    """Hissenin saklanan bir yıllık kapanışları."""
    r = mdb.tuples("SELECT d,c FROM wser WHERE inst=? AND d IS NOT NULL", (inst.get(sym) or {}).get("id"))
    if not r:
        return [], []
    d, c = _unpack(*r[0])
    return [tr.ymd(dt.date.fromordinal(x + _ORG)) for x in d], [tidy(x) for x in c]


def before(i: int, ld: Optional[int]) -> Optional[float]:
    """ld gününden önceki kapanış, saklanan bir yıllık seriden; arada kaçırılmış gün olabilirse None."""
    r = mdb.tuples("SELECT d,c FROM wser WHERE inst=? AND d IS NOT NULL", i) if ld else None
    if not r:
        return None
    ds, cs = _unpack(*r[0])
    k = tr.to_date(ld).toordinal() - _ORG
    j = bisect_left(ds, k)
    return tidy(cs[j - 1]) if j and k - ds[j - 1] <= 5 else None


def _gaps(m: str, one: int = 0) -> List[int]:
    """Toplu kaynak yer yer gün atlıyor (Tayland'da onda bir). Hissenin kendi günlük geçmişi inmişse eksik günler oradan tamamlanır: oynaklığı ve betası
    tarayıcıda da kendi ekranında da aynı çıkar. one: yalnız o hisse. Dönen: tamamlanan hisseler."""
    out = []
    for i, d, c in mdb.tuples("SELECT inst,d,c FROM wser w WHERE m=? AND d IS NOT NULL AND " + ("inst=?" if one else "EXISTS(SELECT 1 FROM bars b WHERE b.inst=w.inst)"), m, *([one] if one else [])):
        by = dict(zip(*_unpack(d, c)))
        new = {tr.to_date(a).toordinal() - _ORG: v for a, v in mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d BETWEEN ? AND ? AND c>0", i, _day(min(by)), _day(max(by)))}
        if not set(new) - set(by) or any(abs(new[k] / v - 1) > 0.02 for k, v in by.items() if k in new and v):              # tutmayan kapanış: bölünme; seri zaten yeniden iner
            continue
        by = {**new, **by}
        mdb.ex("UPDATE wser SET d=?, c=? WHERE inst=?", *_pack([_day(k) for k in sorted(by)], [by[k] for k in sorted(by)]), i)
        out.append(i)
    return out


def patch(i: int) -> bool:
    """Hissenin günlük geçmişi yenilendi: bir yıllık serisindeki eksikler tamamlanır, göstergeleri yeniden hesaplanır."""
    m = mdb.val("SELECT m FROM wser WHERE inst=? AND d IS NOT NULL", i)
    w = (cache.read("wavg:" + m) or ({},))[0] if m and _gaps(m, i) else {}
    if not w.get("d"):
        return False
    d, c = _unpack(*mdb.tuples("SELECT d,c FROM wser WHERE inst=?", i)[0])
    q = {_day(k): x for k, x in zip(d, c)}
    b = dict(zip(w["d"], w["v"])) if w.get("own") else dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=?", inst.iid(borsa.need(m).idx), w["d"][0]))
    days = sorted(set(w["d"]) | set(q))
    G = _Grid(days, {i: [q.get(k) for k in days]})
    _write(m, {i: market.technicals(i, G, [b.get(k) for k in days])}, G)                                      # type: ignore[arg-type]
    return True


def backfill(ctx=None, limit: int = 400, only: str = "") -> str:
    """Geçmişi olmayan ya da bölünme yüzünden geçersizleşen hisselerin bir yılını indirir. İzlenen borsalar ve büyük şirketler önce. limit: çağrı sayısı."""
    n = calls = left = bad = 0
    for b in [borsa.need(only)] if only else markets():
        todo = mdb.rows("""SELECT i.id,i.sym,i.code,i.kind,i.grp,i.ccy,w.cn,w.yh FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=? AND i.active=1 AND (w.at IS NULL OR w.at<?) AND (w.cn>0 OR w.yh=1)
                           ORDER BY w.at IS NOT NULL, json_extract(i.meta,'$.sz') DESC""", b.id, time.time() - 75 * 86400)
        if not todo:
            continue
        if calls >= limit:
            left += len(todo)
            continue
        room = (limit - calls) * (yahoo.BATCH if b.served else 1)
        left += max(0, len(todo) - room)
        todo = todo[:room]
        step = yahoo.BATCH if b.served else 1
        for i in range(0, len(todo), step):
            if ctx:
                ctx.step(calls, limit, f"{b.country} {i} / {len(todo)}")
            calls += 1
            try:
                n += _year(b, todo[i:i + step])
                bad = 0
            except FetchError as e:                                  # bir partinin bozuk yanıtı ötekileri bekletmez; kaynak kapalıysa ya da üst üste veremiyorsa iş durur
                bad += 1
                log.info("%s geçmişi, bir parti alınamadı: %s", b.country, e)
                if bad > 4 or e.kind not in (errors.CONTRACT, errors.EMPTY, errors.TRANSIENT):
                    if i:
                        compute(b.id)
                    raise
        compute(b.id)
    if ctx and left:
        ctx.again(60)
    return f"{n} hisse" + (f", {left} kaldı" if left else "")


def _year(b: Borsa, part: List[dict]) -> int:
    now, out = time.time(), []
    since = tr.ymd(borsa.local(b).date() - dt.timedelta(days=KEEP_DAYS))
    if b.served:
        ys = {symbols(b, r["code"])[1]: r for r in part}
        try:
            v = yahoo.restore(yahoo.spark(list(ys), "2y"))         # "1y" tam bir yıl önceki kapanışı içermiyor
        except FetchError as e:
            if e.kind != errors.NOTFOUND:
                raise
            v = {}
        for y, r in ys.items():
            x = v.get(y)
            if x and len(x["c"]) > 1:
                k = unit(r, b, x["c"][-1])
                by = {borsa.day_of(b, t): c / k for t, c in zip(x["t"], x["c"])}
                ds = [d for d in sorted(by) if d >= since]
                out.append((*(_pack(ds, [by[d] for d in ds]) if ds else (None, None)), now, r["id"]))
            else:
                out.append((None, None, now, r["id"]))
    else:
        for r in part:
            try:
                h = [x for x in cnbc.chart(codes(r)[0], "3M") if x["d"] >= since]          # iki yıllık günlük
            except FetchError as e:
                if e.kind != errors.NOTFOUND:
                    raise
                h = []
            out.append((*(_pack([x["d"] for x in h], [x["c"] for x in h]) if h else (None, None)), now, r["id"]))
    mdb.many("UPDATE wser SET d=COALESCE(?,d), c=COALESCE(?,c), at=? WHERE inst=?", out)
    return sum(1 for x in out if x[0])


def append(m: str) -> Tuple[int, int]:
    """Son kotasyonları kapanış serilerine ekler. Kaynağın önceki kapanışı eldekiyle uyuşmuyorsa (bölünme ya da arada kaçan günler) seri yeniden iner.
    Seans sürerken alınmış fiyat kapanış sayılmaz."""
    out, bad, n, now = [], [], 0, time.time()
    end: Dict[tuple, float] = {}
    for i, d, c, at, px, prev, ld, seen, kind, grp, code in mdb.tuples("""SELECT w.inst,w.d,w.c,w.at,q.px,q.prev,json_extract(q.extra,'$.ld'),q.fetched,i.kind,i.grp,i.code FROM wser w
                                                                          JOIN inst i ON i.id=w.inst JOIN quotes q ON q.sym=i.sym WHERE w.m=? AND w.d IS NOT NULL AND w.at IS NOT NULL""", m):
        b = borsa.of({"kind": kind, "grp": grp, "code": code}) or borsa.need(m)                   # fonlar tek kümede durur (m=ETF), her biri kendi borsasının saatiyle
        if ld and (b.id, ld) not in end:
            ss = borsa.sessions(b, tr.to_date(ld))
            end[b.id, ld] = ss[-1][1].timestamp() + 900 if ss else 0
        if not px or not ld or (seen or 0) < end[b.id, ld]:
            continue
        ds, cs = _unpack(d, c)
        k = tr.to_date(ld).toordinal() - _ORG
        if k < ds[-1]:
            continue
        if k == ds[-1]:
            if abs(cs[-1] / px - 1) < 1e-6:
                continue
            cs[-1] = px
        else:
            # kaynak kapanıştan sonra "önceki kapanış" alanına o günün kapanışını yazabiliyor; o zaman yalnız aradaki gün sayısına bakılır
            r = prev / cs[-1] if prev and not vade.same(prev, px) else 0
            off = abs(r - 1) > 0.01 if r else k - ds[-1] > 5
            if off and (now - at > 4 * 86400 or r and not 0.7 < r < 1.43):         # daha dün inmişse küçük fark kaynaklar arasındadır, yine inmesi bir şey değiştirmez
                bad.append((i,))
                continue
            ds.append(k)
            cs.append(px)
        j = next((z for z, x in enumerate(ds) if x >= k - KEEP_DAYS), 0)
        n += 1
        out.append((ds[j:].tobytes(), cs[j:].tobytes(), i) if sys.byteorder == "little" else (*_pack([tr.ymd(dt.date.fromordinal(x + _ORG)) for x in ds[j:]], list(cs[j:])), i))
    mdb.many("UPDATE wser SET d=?, c=? WHERE inst=?", out)
    mdb.many("UPDATE wser SET at=NULL WHERE inst=?", bad)
    return n, len(bad)


# --- fotoğraf -------------------------------------------------------------------------------------------------------------
_ver: Dict[str, int] = {}
_snap: Dict[str, tuple] = {}


def touch(m: str) -> None:
    _ver[m] = _ver.get(m, 0) + 1


class _Grid:
    """market.technicals'ın beklediği biçimde, yalnız kapanışlardan oluşan piyasa."""

    def __init__(self, days: List[int], C: Dict[int, list]):
        self.days, self.C, self.T, self.H, self.L = days, C, C, C, C
        none = [None] * len(days)
        self.V = {k: none for k in C}

    def idx(self, d: int) -> int:
        return bisect_right(self.days, d) - 1


def grid(m: str) -> _Grid:
    """Borsanın bir yıllık kapanışları ortak takvimde. Takvim: hisselerin en az beşte birinin işlem gördüğü günler."""
    return align({i: _unpack(d, c) for i, d, c in mdb.tuples("SELECT w.inst,w.d,w.c FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=? AND w.d IS NOT NULL AND i.active=1", m)})


def align(raw: dict) -> _Grid:
    n: Dict[int, int] = {}
    for a, _ in raw.values():
        for x in a:
            n[x] = n.get(x, 0) + 1
    if not n:
        return _Grid([], {})
    lim = max(n.values()) / 5
    ks = sorted(k for k, v in n.items() if v >= lim)
    pos = {k: j for j, k in enumerate(ks)}
    C = {}
    for i, (a, c) in raw.items():
        v = [None] * len(ks)
        for k, x in zip(a, c):
            j = pos.get(k)
            if j is not None:
                v[j] = x
        C[i] = v
    return _Grid([tr.ymd(dt.date.fromordinal(k + _ORG)) for k in ks], C)


def average(m: str, G: Optional[_Grid] = None, top: int = 150) -> Tuple[List[int], List[float]]:
    """Borsanın en büyük şirketlerinin piyasa değeri ağırlıklı ortalaması, 100'den başlar. Kaynağı olmayan endeksin yerine geçer.
    Değerler ekrandakilerle aynıdır (bilançodan gelenler dahil, şirket başına bir kez); hiçbiri bilinmiyorsa ağırlık dizindeki büyüklük sınıfıdır."""
    G = G or grid(m)
    if len(G.C) < 10:                                                 # birkaç hisselik borsada tek kâğıt ortalamayı sürükler (Letonya)
        return [], []
    sn = snap(m)[1]
    ks = [(i, sn[c]) for i, c in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *_grp(m)) if i in G.C and c in sn]
    cap = {i: x["mcap_s"] for i, x in ks if x.get("mcap_s")}
    if len(cap) < 10:
        cap = {i: 10.0 ** (x.get("sz") or 1) for i, x in ks if not x.get("dup")}
    return G.days, _weighted(G, {i: cap[i] for i in sorted(cap, key=lambda i: -cap[i])[:top]})


def _weighted(G: _Grid, cap: Dict[int, float]) -> List[float]:
    """Hisselerin bugünkü değerleriyle (cap) ağırlıklı ortalaması, 100'den başlar."""
    F = {i: ta._fill(G.C[i])[0] for i in cap}
    lv, out = 100.0, []
    for j in range(len(G.days)):
        if j:
            a = b = 0.0
            for i in cap:
                x, y = F[i][j - 1], F[i][j]
                if x and y and 0.2 < y / x < 5:
                    w = cap[i] * x / F[i][-1]                       # o günkü değeriyle ağırlıklı
                    a += w
                    b += w * y / x
            lv *= b / a if a else 1
        out.append(lv)
    return out


def basket(m: str, codes: Iterable[str]) -> Tuple[List[int], List[float], List[Optional[float]], bool]:
    """Borsanın seçilen hisselerinin piyasa değeri ağırlıklı çizgisi ve yanında borsanın kıyas çizgisi: (günler, ortalama, kıyas, kıyas endeks değil bizim ortalamamız mı).
    Hisseler grow(…, "y1") ile aynıdır ki çizginin bir yıllık değişimi o sayıyı versin: yeni halka açılan girmez, payını yüzlerce kat sulandıran da (bugünkü pay sayısı geçmişini trilyonluk
    gösterir). Kalan küçük fark, bir günde beş katı aşan sıçramaların bölünme hatası sayılıp atlanmasındandır.
    En büyüklerle yetinilmez: bugünün en büyükleri geçen yılın kazananlarıdır. Kıyas gecelik hesaptakidir (wavg); onun bulunmadığı günler atılır."""
    sn, hit = snap(m)[1], cache.read("wavg:" + m)
    q = [c for c in codes for x in [sn.get(c) or {}] if x.get("mcap_s") and x.get("y1") is not None and x["y1"] > -99.9]
    if not hit or not hit[0]["d"] or not q:
        return [], [], [], True
    rs = mdb.tuples(f"SELECT i.id,i.code,w.d,w.c FROM inst i JOIN wser w ON w.inst=i.id WHERE i.kind=? AND i.grp=? AND i.code IN ({','.join('?' * len(q))}) AND w.d IS NOT NULL", *_grp(m), *q)
    G = align({i: _unpack(d, c) for i, _, d, c in rs})
    lv, by = _weighted(G, {i: sn[c]["mcap_s"] for i, c, _, _ in rs}), dict(zip(hit[0]["d"], hit[0]["v"]))
    k = [j for j, d in enumerate(G.days) if by.get(d)]
    return [G.days[j] for j in k], [lv[j] for j in k], [by[G.days[j]] for j in k], bool(hit[0]["own"])


def rotation(m: str, G: Optional[_Grid] = None) -> dict:
    """Hafta hafta sektörlerin ve sanayi kollarının düzeyi, 100'den başlar; göreli güç ekranı için. Ağırlık bugünkü piyasa değeridir (hiçbiri bilinmiyorsa dizindeki büyüklük sınıfı), "" borsanın tamamıdır.
    Bir haftanın değişimi iki ucunda da fiyatı olan şirketlerden hesaplanır: sonradan halka açılan düzeyi sıçratmaz."""
    G = G or grid(m)
    sn, wk = snap(m)[1], [tr.to_date(d).isocalendar()[:2] for d in G.days]
    js = [j for j in range(len(wk)) if j + 1 == len(wk) or wk[j] != wk[j + 1]]
    A: Dict[Tuple[str, str], List[float]] = {}
    B: Dict[Tuple[str, str], List[float]] = {}
    n: Dict[Tuple[str, str], int] = {}
    few = sum(1 for x in sn.values() if x.get("mcap_s")) < 10
    for i, c in mdb.tuples("SELECT id,code FROM inst WHERE kind=? AND grp=? AND active=1", *_grp(m)):
        x = sn.get(c) or {}
        w = (0 if x.get("dup") else 10.0 ** (x.get("sz") or 1)) if few else x.get("mcap_s")
        if not w or i not in G.C:
            continue
        f = ta._fill(G.C[i])[0]
        v, e = [f[j] for j in js], f[-1]
        for k in (("", ""), ("s", str(x.get("sector") or "")), ("k", str(x.get("ind") or ""))):
            if k[0] and not k[1]:
                continue
            a, b = A.setdefault(k, [0.0] * len(js)), B.setdefault(k, [0.0] * len(js))
            n[k] = n.get(k, 0) + 1
            for q in range(1, len(js)):
                p, z = v[q - 1], v[q]
                if p and z and 0.2 < z / p < 5:
                    a[q] += w * p / e                                   # type: ignore[operator]
                    b[q] += w * z / e                                   # type: ignore[operator]
    out: dict = {"d": [G.days[j] for j in js], "s": {}, "k": {}, "": [], "n": {"s": {}, "k": {}}, "w": {"s": {}, "k": {}}}
    for (t, name), a in A.items():
        lv, y = 100.0, []
        for q, (p, z) in enumerate(zip(a, B[t, name])):
            lv *= z / p if p else 1
            y.append(round(lv, 4))
        if t:
            out[t][name], out["n"][t][name], out["w"][t][name] = y, n[t, name], B[t, name][-1]
        else:
            out[""] = y
    return out


def bench(b: Borsa, G: _Grid) -> Tuple[List[Optional[float]], bool]:
    """(ana endeksin aynı takvimdeki kapanışları, False); endeksin geçmişi yoksa (kendi ortalamamız, True)."""
    i = inst.iid(b.idx) if b.idx else None
    if i and G.days:
        q = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=? ORDER BY d", i, G.days[0])
        by = dict(q)
        if sum(d in by for d in G.days) > 0.7 * len(G.days):
            return [by.get(d) for d in G.days], False
    return average(b.id, G)[1], True


DROP = ("atr", "val", "val20", "rvol", "macdx")          # yalnız kapanıştan hesaplanamayanlar


STRAY = 10                              # aynı gün bu kadar hissede birden görülen sapma kaynağın hatasıdır


def stray(raw: Dict[int, Tuple[Sequence[int], Sequence[float]]]) -> Dict[int, set]:
    """Kaynağın kapanış yerine başka bir sayı yazdığı günler: {hisse: {gün}}. 21 Aralık 2026'da Londra'daki yatırım ortaklıklarında net varlık değeri yazılmıştı:
    HGT 3,67 · 5,38 · 3,62. İmza, on ya da daha çok hissenin aynı gün %20'den çok oynayıp ertesi gün eski yerine dönmesidir; o gün, sapıp dönen hisselerde bilinmiyor sayılır.
    Tek hissede aynı biçim gerçek olabilir, ona dokunulmaz."""
    n: Dict[int, int] = {}
    for ds, cs in raw.values():
        for d, a, b, x in zip(ds[1:], cs, cs[1:], cs[2:]):
            if not 0.8 * a <= b <= 1.2 * a and 0.98 * a < x < 1.02 * a:
                n[d] = n.get(d, 0) + 1
    out: Dict[int, set] = {}
    for g in (d for d, k in n.items() if k >= STRAY):
        for i, (ds, cs) in raw.items():
            j = bisect_left(ds, g)
            if 0 < j < len(ds) - 1 and ds[j] == g and cs[j - 1]:
                r, q = abs(cs[j] / cs[j - 1] - 1), abs(cs[j + 1] / cs[j - 1] - 1)
                if r > 0.03 and q < r / 3:
                    out.setdefault(i, set()).add(g)
    return out


RATIO = (2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50, 60, 75, 80, 100, 120, 150, 200, 250, 300, 400, 500, 1000)          # şirketlerin böldüğü ve birleştirdiği oranlar
RARE = (7, 12, 35, 60, 75, 80, 120)     # bunlara ancak fiyat tam o oranda oynamışsa inanılır
JUMP, HUGE = 1.8, 4.5                   # JUMP: bir günde bu kattan çok oynayan kapanış sorgulanır. HUGE: elde ölçüt yoksa gerçek hareket sayılmayan kat


def seam(ds: Sequence[int], cs: Sequence[float], band: Sequence[float] = (), ev: Sequence[tuple] = (), was: Optional[Dict[int, float]] = None, bad: Iterable[int] = ()) -> Tuple[List[int], List[float], Dict[int, float]]:
    """Kaynağın geçmişe işlemediği bölünme ve birleştirmeler. band: 52 haftanın en yükseği, en düşüğü ve ölçüldüğü gün; ev: (gün, oran) bölünme kayıtları; was: önceki kararlar;
    bad: kaynağın birçok hissede birden hata yaptığı günler. Dönen: (günler, kapanışlar, {sıçrama günü: önceki fiyatların katsayısı; 0 bilinmiyor demektir}).
    Ölçüt 52 hafta aralığıdır, CNBC onu bölünmeye göre düzeltir: sıçramadan önceki fiyatlar aralığın içindeyse hareket gerçektir (bir günde onda bire inen hisse çoktur), dokunulmaz.
    Dışındaysa eski fiyatlar başka bir payın fiyatıdır. Katsayı bölünme kaydından, sık kullanılan bir orandan ya da aralığın ucunu tek başına açıklayan orandan bulunur; bulunamazsa o günden
    öncesi atılır, getiri ve beta daha eskiye uzanmaz. Aralığı bilinmeyen hissede yalnız çok büyük sıçramaya bakılır. Bir günde sapıp birkaç gün sonra bir günde dönen fiyat da böyle sınanır,
    hatalı günler atılır; yavaş yavaş inen fırlayış gerçektir."""
    hi, lo, day = band or (0.0, 0.0, 0)
    near = lambda x, k, t: 1 / t < x / k < t

    def fits(a: int, b: int, up: bool = False) -> Optional[bool]:
        """a..b arasındaki kapanışlar aralığa sığıyor mu? Son beş güne bakılır. Birleştirmede (up) bütün parçaya da: aralığın altında kalan eski fiyat, fiyatın sonradan oraya inmiş olmasıyla açıklanamaz."""
        q = [c for d, c in zip(ds[a:b], cs[a:b]) if d >= day - 364] if hi else []
        out = lambda x: not lo * 0.95 - 0.005 <= x <= hi * 1.05 + 0.005                             # yarım kuruş: ucuz hissede aralık iki haneye yuvarlanmıştır
        ok = 2 * sum(map(out, q[-5:])) <= len(q[-5:]) and not (up and sum(x < hi and out(x) for x in q) > 0.03 * len(q))
        return ok if q and (ok or len(q) >= min(3, b - a)) else None                                 # işlem görmeyen kâğıdın tek bayat fiyatı "sığmıyor" demeye yetmez

    def over(a: int, b: int, r: float) -> bool:
        """Düşüşten hemen önceki fiyatlar aralığa sığıyor ama daha eskileri üstünde kalıyor, aralığın tepesini de oranla küçültülmüş hâlleri daha iyi açıklıyor (Electrolux, 19 Mayıs 2026): uzun bir
        inişin ardından gelen bölünme ya da bedelli olabilir. Gerçek denemez, oranından da emin olunmaz."""
        q = [c for d, c in zip(ds[a:b], cs[a:b]) if d >= day - 364] if hi else []
        return sum(x > hi * 1.05 + 0.005 for x in q) > 0.03 * len(q) and abs(math.log(max(max(q) * r, max(cs[b:])) / hi)) < math.log(max(q) / hi)
    ds, cs, out, j = list(ds), list(cs), {}, 1
    while j < len(cs):
        if not near(cs[j], cs[j - 1], JUMP):
            e = next((z for z in range(j + 1, min(j + 11, len(cs))) if near(cs[z], cs[j - 1], JUMP)), 0)
            ok = fits(j, e)
            if e and not near(cs[e], cs[e - 1], 1.5) and (ok is False or ok is None and not near(cs[j], cs[j - 1], HUGE)):
                del ds[j:e], cs[j:e]
        j += 1
    for j in range(len(cs) - 1, 0, -1):
        r = cs[j] / cs[j - 1]
        if near(r, 1, JUMP):
            continue
        p = next((z for z in range(j - 1, 0, -1) if not near(cs[z], cs[z - 1], JUMP)), 0)
        ok = False if ds[j] in bad and not near(r, 1, HUGE) else fits(p, j, r > 1)
        k = (was or {}).get(ds[j]) or next((1 / v for d, v in ev if (abs(d - ds[j]) <= 15 and near(r, 1 / v, 1.3)) or (ok is False and d > ds[j] - 15 and near(r, 1 / v, 1.7))), 0.0)
        if not k:
            odd = bool(ok) and r < 1 and over(p, j, r)
            if not odd and (ok or ok is None and near(r, 1, HUGE)):
                continue
            ks = sorted((float(n) if r > 1 else 1 / n for n in RATIO), key=lambda x: abs(math.log(r / x)))
            old = [c for d, c in zip(ds[p:j], cs[p:j]) if d >= day - 364]
            if odd:
                k = 0.0
            elif ok is None or not hi or not old:
                k = ks[0] if near(r, ks[0], 1.0035) else 0.0
            else:
                h, l = max(cs[j:]), min(cs[j:])
                ks = [x for x in ks if near(r, x, 1.7) and hi / 1.25 <= max(max(old) * x, h) <= hi * 1.02 + 0.005 and lo * 0.98 - 0.005 <= min(min(old) * x, l) <= lo * 1.25 + 0.005]
                n, w = round(max(ks[0], 1 / ks[0])) if ks else 0, max(hi / h, l / lo)                       # w: aralığın ucu yeni fiyatlardan kaç kat uzakta; uzaksa onu eski fiyatlar yapmıştır
                sure = near(r, ks[0], 1.01 if n in RARE or n > 10 else 1.03) or n >= 10 and n not in RARE and len(ks) == 1 and w > 1.3 and near(r, ks[0], 1.7 if w > 2.5 else 1.3) if ks else False
                k = ks[0] if sure else 0.0
        out[ds[j]] = k
        if not k:
            return ds[j:], cs[j:], out
        cs[:j] = [c * k for c in cs[:j]]
    return ds, cs, out


def mend(m: str) -> int:
    """Bir yıllık serilerdeki kaynak hatalarını düzeltir: karışan birim (level), kapanış olmayan günler (stray), işlenmemiş bölünmeler (seam). Her hesaptan önce çalışır;
    eskiden inmiş kayıtlar da böyle düzelir. Bölünme kararları saklanır: seri yeniden inince aynısı uygulanır, piyasa değeri ve hissenin kendi geçmişi de onlara bakar (breaks)."""
    b, new = borsa.need(m), set()
    raw: Dict[int, Tuple[Sequence[int], Sequence[float]]] = {}
    for i, ccy, d, c, px in mdb.tuples("SELECT w.inst,i.ccy,w.d,w.c,q.px FROM wser w JOIN inst i ON i.id=w.inst LEFT JOIN quotes q ON q.sym=i.sym WHERE w.m=? AND w.d IS NOT NULL", m):
        ds, cs = _unpack(d, c)
        k = level(cs, b.unit, px) if b.unit != 1 and (not ccy or ccy == b.ccy) else []
        if any(x != 1 for x in k):
            cs = array("f", [x * y for x, y in zip(cs, k)])
            new.add(i)
        raw[i] = (ds, cs)
    for i, gs in stray(raw).items():
        q = [(d, c) for d, c in zip(*raw[i]) if d not in gs]
        raw[i] = (array("H", [d for d, _ in q]), array("f", [c for _, c in q]))
        new.add(i)
    big = {i: [(d, y / x) for d, x, y in zip(ds[1:], cs, cs[1:]) if x > 0 and not 1 / JUMP < y / x < JUMP] for i, (ds, cs) in raw.items()}
    n: Dict[int, int] = {}
    for d in (d for q in big.values() for d, r in q if not 1 / HUGE < r < HUGE):
        n[d] = n.get(d, 0) + 1
    num, old = lambda d: tr.to_date(int(d)).toordinal() - _ORG, breaks(m)
    for i in (i for i, q in big.items() if q):
        e = json.loads(mdb.val("SELECT q.extra FROM quotes q JOIN inst i ON i.sym=q.sym WHERE i.id=?", i) or "{}")
        band = (e["y_high"], e["y_low"], num(e["ld"])) if all(e.get(f) for f in ("y_high", "y_low", "ld", "mcap")) else ()             # piyasa değeri CNBC'nin işaretidir; Yahoo'nun aralığı düzeltilmemiştir
        ev = [(num(d), v) for d, v in mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B' AND v>0", i)]
        ds, cs, out = seam(*raw[i], band, ev, {num(d): k for d, k in old.get(i, ())}, {d for d, k in n.items() if k >= STRAY})
        if out or len(ds) < len(raw[i][0]):
            raw[i] = (array("H", ds), array("f", cs))
            new.add(i)
            old[i] = sorted({**dict(old.get(i, ())), **{_day(d): k for d, k in out.items()}}.items())
    since = tr.ymd(borsa.local(b).date() - dt.timedelta(days=KEEP_DAYS))
    cache.write("wbol:" + m, {str(i): q for i, q in ((i, [x for x in q if x[0] >= since]) for i, q in old.items()) if q})
    mdb.many("UPDATE wser SET d=?, c=? WHERE inst=?", [(*_pack([_day(d) for d in raw[i][0]], list(raw[i][1])), i) for i in new])
    return len(new)


def breaks(m: str) -> Dict[int, List[Tuple[int, float]]]:
    """Kaynağın işlemediği bölünmeler: {hisse: [(gün, önceki fiyatların katsayısı; 0 bilinmiyor)]}"""
    return {int(i): [(int(d), k) for d, k in q] for i, q in (cache.read("wbol:" + m) or ({},))[0].items()}


def aged(q: Sequence[Tuple[int, float]], z: dict) -> bool:
    """Saklanan oranlar (wfin.ratios) sıçramadan önceki payla mı hesaplanmış? Bilançonun pay sayısı o günden eskiyse bugünkü fiyatla çarpılamaz."""
    return any((z.get("per") or 0) < d and (bool(z.get("shares")) or not k and (z.get("r_d") or 0) < d) for d, k in q)


def compute(m: str, ctx=None) -> int:
    """Teknik göstergeler: getiriler, ortalamalar, oynaklık, beta. Günde bir, kapanıştan sonra."""
    b = borsa.need(m)
    mend(m)
    _gaps(m)
    G = grid(m)
    if len(G.days) < 30:
        return 0
    bn, own = bench(b, G)
    cache.write("wavg:" + m, {"d": G.days if bn else [], "v": [None if x is None else round(x, 4) for x in ta._fill(bn)[0]], "own": own})
    out = {}
    for n, i in enumerate(G.C):
        if ctx and n % 200 == 0:
            ctx.step(n, len(G.C), f"{b.country} hesaplanıyor")
        out[i] = market.technicals(i, G, bn)                                               # type: ignore[arg-type]
    n = _write(m, out, G, True)
    cache.write("wbrd:" + m, breadth(m, G))
    touch(m)
    sizes(m)
    brief(m, time.time())
    cache.write("wrot:" + m, rotation(m, G))
    return n


def _write(m: str, xs: Dict[int, dict], G: _Grid, whole: bool = False) -> int:
    """whole: borsanın bütün fotoğrafı; eskisi silinir."""
    out = []
    for i, x in xs.items():
        if x:
            last = next(d for d, v in zip(reversed(G.days), reversed(G.C[i])) if v is not None)
            out.append((i, m, last, json.dumps({k: round(v, 5) if isinstance(v, float) else v for k, v in x.items() if k not in DROP}, separators=(",", ":"))))
    with mdb.tx() as con:
        if whole:
            con.execute("DELETE FROM wsnap WHERE m=?", (m,))
        con.executemany("INSERT OR REPLACE INTO wsnap(inst,m,d,data) VALUES(?,?,?,?)", out)
    return len(out)


def sizes(m: str) -> int:
    """Dizinde büyüklük sınıfı olmayan şirketlere (yeni halka arzlar, Filipinler, Kuveyt, Mısır) sınıfı piyasa değerinden yazılır, sonra her gün yenilenir."""
    k, sn, up = _fx(borsa.need(m).ccy, "USD"), snap(m)[1], []
    for i, c, mt in mdb.tuples("SELECT id,code,meta FROM inst WHERE kind=? AND grp=? AND active=1 AND (json_extract(meta,'$.sz') IS NULL OR json_extract(meta,'$.sh')=1)", *_grp(m)):
        x, old = sn.get(c) or {}, json.loads(mt) if mt else {}
        sz = bisect_right(_STEP, float(x["mcap"]) * k) + 1 if k and x.get("mcap") else None
        if sz and sz != old.get("sz"):
            up.append((json.dumps(dict(old, sz=sz, sh=1), ensure_ascii=False), i))
    mdb.many("UPDATE inst SET meta=? WHERE id=?", up)
    if up:
        inst.clear()
        touch(m)
    return len(up)


def breadth(m: str, G: Optional[_Grid] = None) -> Dict[str, list]:
    """Gün gün yükselen, düşen, ortalama üstündeki hisselerin oranı, son 60 günün zirvesi ve dibi. Çok küçük şirketler sayılmaz (yeterince büyük şirket varsa)."""
    G = G or grid(m)
    big = {i for i, in mdb.tuples("SELECT id FROM inst WHERE kind=? AND grp=? AND json_extract(meta,'$.sz')>=3", *_grp(m))} & set(G.C)
    ids, n = big if len(big) >= 50 else set(G.C), len(G.days)
    k = {x: [0] * n for x in ("up", "dn", "eq", "hi", "lo", "a50", "n50", "a200", "n200")}
    up, dn, eq, hi, lo = k["up"], k["dn"], k["eq"], k["hi"], k["lo"]
    for i in ids:
        x = G.C[i]
        f, i0 = ta._fill(x)
        for j in range(max(1, i0 + 1), n):
            if x[j] is None:
                continue
            a, b = f[j], f[j - 1]
            if a > b * 1.000001:                                        # type: ignore[operator]
                up[j] += 1
                hi[j] += j - i0 >= 60 and a >= max(f[j - 59:j])         # type: ignore[type-var]
            elif a < b * 0.999999:                                      # type: ignore[operator]
                dn[j] += 1
                lo[j] += j - i0 >= 60 and a <= min(f[j - 59:j])         # type: ignore[type-var]
            else:
                eq[j] += 1
        for w, p, q in ((50, k["a50"], k["n50"]), (200, k["a200"], k["n200"])):
            for j, s in enumerate(ta.sma(f, w)):
                if s is not None and x[j] is not None:
                    q[j] += 1
                    p[j] += f[j] > s                                    # type: ignore[operator]
    pct = lambda a, b: [round(100 * x / y, 1) if y >= 20 or y and len(ids) < 50 else None for x, y in zip(a, b)]
    ad = [u - q for u, q in zip(up, dn)]
    line, s = [], 0
    for x in ad:
        s += x
        line.append(s)
    e19, e39 = ta.ema([float(x) for x in ad[1:]], 19), ta.ema([float(x) for x in ad[1:]], 39)
    mc = [None] + [None if a is None or b is None else round(a - b, 2) for a, b in zip(e19, e39)]
    return {"d": G.days, "n": len(ids), "up": up, "dn": dn, "eq": eq, "hi": hi, "lo": lo, "p50": pct(k["a50"], k["n50"]), "p200": pct(k["a200"], k["n200"]), "ad": line, "mc": mc}


LEVEL = ("w1", "m1", "m3", "m6", "ytd", "y1", "sma20", "sma50", "sma100", "sma200", "rs3", "c", "hi52", "lo52", "rng52", "hi52_px", "lo52_px", "hi_c", "lo_c")          # geçmiş fiyatın düzeyine bağlı olanlar
PRICE_UP, PRICE_DOWN, PER = ("mcap", "fk", "pddd", "pfcf", "fs"), ("fcfy", "ey"), ("eps", "bvps", "sps")


def snap(m: str) -> Tuple[int, Dict[str, dict]]:
    """Borsanın son hali: (gün, {kod: alanlar}). Alan adları BIST fotoğrafıyla aynıdır (market.TECH, metrics.CAT); tutarlar borsanın parasıyla.
    Getiriler fiyat getirisidir, temettü içermez."""
    ver = (_ver.get(m, 0), mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + m, default=0))
    hit = _snap.get(m)
    if hit and hit[0] == ver and time.time() - hit[1] < 120:
        return hit[2], hit[3]
    ref, out = _read(m)
    _snap[m] = (ver, time.time(), ref, out, {})
    while len(_snap) > 8:
        _snap.pop(next(iter(_snap)))
    return ref, out


def fresh(r: dict) -> Optional[dict]:
    """Hissenin fotoğraftaki satırı. Kotasyonu, mali tablosu ya da geçmişi fotoğraftan sonra gelmiş olabilir: ilk bakışta ve bunlardan biri değiştikçe satır (şirketin öteki
    kâğıtlarıyla) yeniden okunur, bellekteki fotoğrafa da yazılır. Açılan ekranla tarayıcı aynı sayıyı gösterir."""
    b = borsa.of(r)
    if b is None or b.id == "TR":
        return None
    ref, sn = snap(b.id)
    seen, new = (_snap.get(b.id) or ({},))[-1], {}                                # type: ignore[var-annotated]
    now = mdb.tuples("SELECT (SELECT fetched FROM quotes WHERE sym=?),(SELECT at FROM wfin WHERE inst=? AND ratios IS NOT NULL),(SELECT fetched FROM kv WHERE k=?)", r["sym"], r["id"], "hist:" + r["sym"])[0]
    if seen.get(r["code"]) != now:
        seen[r["code"]] = now
        k, a = firm(str(r["name"])), _root(b.id, r["code"])
        new = _read(b.id, codes=[c for c, x in sn.items() if _root(b.id, c) == a or firm(str(x["name"])) == k] or [r["code"]], ref=ref)[1]
        sn.update({c: x for c, x in new.items() if c in sn})                       # yeni kod eklenmez: sözlüğü o sırada başka ekran geziyor olabilir
    return new.get(r["code"]) or sn.get(r["code"])


_all: Optional[tuple] = None


def world(sz: int = 4) -> Tuple[int, Dict[str, dict]]:
    """Bütün borsaların orta ve büyük şirketleri tek evrende: {sembol: alanlar}. Fiyat kendi parasıyla, tutarlar dolarla; ctry ülke, m borsa.
    BIST hisseleri de içindedir; sektörleri dünya sınıflamasına çevrilir."""
    global _all
    ver = (sz, tuple(sorted(_ver.items())), mdb.tuples("SELECT k,fetched FROM kv WHERE k LIKE 'wq:%'"), surum.rev())
    if _all and _all[0] == ver and time.time() - _all[1] < 600:
        return _all[2], _all[3]
    from . import wfin
    out: Dict[str, dict] = {}
    for b in borsa.every():
        try:
            k = wfin.fx(b.ccy, "USD")
        except Exception as e:
            log.info("%s dolara çevrilemedi, dünya listesine girmiyor: %s", b.ccy, e)
            continue
        if not k:
            continue
        if b.id == "TR":
            _, sn = market.snap(True)
            names = dict(mdb.tuples("SELECT code,name FROM inst WHERE kind='EQ'"))
            rows = {}
            for c, x in sn.items():
                if (x.get("mcap") or 0) * k >= 2e9:                       # öteki borsalardaki "orta" eşiği: 2 milyar dolar
                    s, i = gics(c, x.get("sector"))
                    rows["EQ:" + c] = dict(x, name=names.get(c, c), sector=s, ind=i)
        else:
            _, sn = _read(b.id, sz)
            rows = {("US:" if b.id == "US" else "INT:") + c: x for c, x in sn.items()}
        for s, x in rows.items():
            if x.get("dup") or x.get("pay"):                         # ABD'deki kopya ya da şirketin öteki pay grubu
                continue
            for f in ("mcap", "mcap_s", "val", "val20", "ev", "nd"):
                if x.get(f) is not None:
                    x[f] *= k
            x.update(m=b.id, ctry=b.country, ccy=x.get("ccy") or b.ccy)
            out[s] = x
    g: Dict[str, List[str]] = {}
    for s, x in out.items():
        if x.get("mcap"):
            g.setdefault(firm(str(x["name"])), []).append(s)
    for ss in g.values():                                                             # iki borsada birden işlem gören şirket (Şanghay ve Hong Kong): en çok işlem gördüğü yer kalır
        ss.sort(key=lambda s: -(out[s].get("val20") or out[s].get("val") or 0))
        for s in ss[1:]:
            if abs(out[s]["mcap"] / out[ss[0]]["mcap"] - 1) < 0.35:
                del out[s]
    n: Dict[int, int] = {}
    for x in out.values():
        n[x.get("d") or 0] = n.get(x.get("d") or 0, 0) + 1
    last = max(n, key=lambda d: n[d]) if n else 0
    _all = (ver, time.time(), last, out)
    return last, out


def scaled(z: dict, px: Optional[float], d: Optional[bytes] = None, c: Optional[bytes] = None, cut: bool = False) -> Dict[str, Optional[float]]:
    """Tablo inerken hesaplanmış oranlar (wfin.ratios) bugünkü fiyatla. Hesaptan sonra bölünen hissede saklanan seri (d, c) o günü bölünmüş fiyatla verir: hesabın fiyatı,
    pay sayısı ve pay başına tutarlar ona çevrilir. cut: hisse bölünmüş ama serisi daha yeniden inmemiş; kaça bölündüğü bilinmediği için fiyata bağlı olanlar boş kalır."""
    x: Dict[str, Optional[float]] = {f: v for f, v in z.items() if v is not None and f not in ("r_px", "r_d")}
    p, n = z.get("r_px") or px, z.get("shares")
    if cut:
        return dict(x, **{f: None for f in (*PRICE_UP, *PRICE_DOWN, *PER, "ev", "fd_favok", "fd_satis") if f in x})
    if px and d and c and z.get("r_d") and not 0.7 < px / p < 1.43:
        (a, v), day = _unpack(d, c), tr.to_date(int(z["r_d"])).toordinal() - _ORG
        i = bisect_left(a, day)
        q = v[i] / p if i < len(a) and a[i] == day else 1
        if not 0.7 < q < 1.43:
            p, n = p * q, n / q if n else None
            x.update({f: x[f] * q for f in PER if f in x})
    k = px / p if px else 1.0
    ev = z["ev"] + z["mcap"] * (k - 1) if z.get("ev") and z.get("mcap") else None
    if ev:                                                           # firma değerinin yalnız piyasa değeri kısmı fiyatla yürür
        x.update({f: x[f] * ev / z["ev"] if ev > 0 else None for f in ("fd_favok", "fd_satis") if f in x}, ev=ev)
    x.update({f: x[f] * k for f in PRICE_UP if f in x})
    x.update({f: x[f] / k for f in PRICE_DOWN if f in x})
    if n and px:
        x.update(shares=n, mcap=n * px)
    return x


def _paid(m: str) -> Dict[str, float]:
    """Son bir yılın pay başına temettüsü, ödeme kaydı inmiş hisselerde: CNBC'nin kapsamadığı borsalarda (Kore) verim buradan çıkar. On yıllık geçmişi inmiş ve son bir
    yılda ödemesi olmayan hissede 0. Hiç ödemesi yoksa 0 yalnız CNBC'nin kapsadığı borsada yazılır: ötekilerde Yahoo'nun listesi eksik olabilir, bilinmiyor sayılır."""
    from . import bars, wfin
    t, yil = cal.today(), tr.ymd(cal.date() - dt.timedelta(days=365))
    by: Dict[str, List[Tuple[int, float]]] = {c: [] for c, n in mdb.tuples("SELECT i.code,EXISTS(SELECT 1 FROM wca WHERE inst=i.id AND typ='T') FROM inst i WHERE i.kind=? AND i.grp=? AND EXISTS(SELECT 1 FROM bars WHERE inst=i.id AND d<=? AND src=?)", *_grp(m), yil, bars.SRC["yahoo"]) if n or borsa.need(m).cnbc}
    for c, d, v in mdb.tuples("SELECT i.code,w.d,w.v FROM wca w JOIN inst i ON i.id=w.inst WHERE w.typ='T' AND w.d BETWEEN ? AND ? AND i.kind=? AND i.grp=? ORDER BY w.d", tr.ymd(cal.date() - dt.timedelta(days=400)), t, *_grp(m)):
        by.setdefault(c, []).append((d, v))
    return {c: wfin.dps(q, t)[0] for c, q in by.items()}


_nx: Dict[str, Dict[str, tuple]] = {}


def _coming(m: str, code: str, td: int, ld: int, d: Optional[bytes], c: Optional[bytes]) -> Optional[list]:
    """Son kapanışından (td) sonra işlem gören hissenin seans içi hazırlığı (market.ahead). Bir yıllık serisi o seans boyunca bir kez açılır."""
    mem = _nx.setdefault(m, {})
    if (mem.get(code) or (0, 0))[:2] != (td, ld):
        ds, cs = _unpack(d, c) if d and c else ((), ())
        n = bisect_right(ds, tr.to_date(td).toordinal() - _ORG)
        v = list(cs[:n])
        mem[code] = (td, ld, market.ahead([_day(k) for k in ds[:n]], v, v, ld) if n > 1 else None)
    return mem[code][2]


def _read(m: str, sz: int = 0, codes: Sequence[str] = (), ref: int = 0) -> Tuple[int, Dict[str, dict]]:
    """codes: yalnız bu hisseler; o zaman borsanın günü (ref) dışarıdan verilir."""
    from . import wfin
    out: Dict[str, dict] = {}
    rs = mdb.tuples("""SELECT i.code,i.name,i.ccy,i.sector,i.meta,q.px,q.prev,q.vol,q.val,q.extra,s.d,s.data,f.ratios,w.d,w.c,i.id FROM inst i JOIN quotes q ON q.sym=i.sym LEFT JOIN wsnap s ON s.inst=i.id
                       LEFT JOIN wser w ON w.inst=i.id LEFT JOIN wfin f ON f.inst=i.id WHERE i.kind=? AND i.grp=? AND i.active=1"""
                    + (f" AND json_extract(i.meta,'$.sz')>={sz}" if sz else "") + (f" AND i.code IN ({','.join('?' * len(codes))})" if codes else ""), *_grp(m), *codes)
    if not ref:
        day = [((json.loads(r[4]).get("sz") or 0) if r[4] else 0, json.loads(r[9] or "{}").get("ld") or 0) for r in rs]
        top = sum(1 for s, _ in day if s >= 5) >= 20                 # seans içinde yalnız büyükler yenilenir; borsanın günü onlardan okunur
        ds = sorted((d for s, d in day if not top or s >= 5), reverse=True)
        ref = ds[len(ds) // 5] if ds else 0
    own, paid, pay, pre, old = borsa.need(m).ccy, _paid(m), _shares(), "US:" if m == "US" else "INT:", breaks(m)
    yil = tr.ymd(cal.date() - dt.timedelta(days=365))
    kin = {_root(m, r[0]) for r in rs if not _unit(m, r[0])} & {_root(m, r[0]) for r in rs if _unit(m, r[0])}
    for code, name, ccy, sector, meta, px, prev, vol, val, ex, td, tech, rat, wd, wc, i in rs:
        if not px:
            continue
        e, mt = json.loads(ex or "{}"), json.loads(meta) if meta else {}
        if kin and _root(m, code) in kin:                           # sepeti olan şirkette kaynağın pay başına alanları karışık: kimi pay, kimi sepet için
            e = {k: v for k, v in e.items() if k not in _SHARE}
        if e.get("mcap"):
            cap = _cap(e["mcap"], px, mt.get("sz"), pay.get(pre + code), ccy or own)
            e.update(mcap=cap, psr=e["psr"] * cap / e["mcap"] if cap and e.get("psr") else None)
        x: Dict[str, object] = json.loads(tech) if tech else {}
        ld = e.get("ld") or 0
        live = ld >= ref
        c, d1 = x.get("c"), x.pop("d1", None)
        same = not prev or vade.same(px, prev)                      # kaynağın "önceki kapanış"ı o günün kapanışı olabilir; doğrusu saklanan seridedir
        cut = bool(c) and not (0.4 < px / c < 2.5 if same or td >= ld else 0.7 < prev / c < 1.43)
        if cut:                                                      # bölünme: seri yeniden inene kadar eski fiyatlarla kıyaslanamaz
            x, c = {f: v for f, v in x.items() if f not in LEVEL}, None
        if c and same:
            prev = c if td < ld else c / (1 + d1 / 100) if d1 is not None and td == ld else prev
        if c and (td < ld or abs(px / c - 1) > 1e-6):
            market.advance(x, _coming(m, code, td, ld, wd, wc) if td < ld else None, px / c, px / c)
        big = (mt.get("sz") or 0) >= 4 and val and e.get("mcap") and val > 0.5 * e["mcap"]          # büyük şirketin yarısı bir günde el değiştirmez: kaynağın hacmi bozuk
        val, vol = (None, None) if big else (val, vol)
        x.update(name=name, sector=sector, ind=mt.get("ind"), sz=mt.get("sz"), dup=mt.get("dup"), px=px, pct=(px / prev - 1) * 100 if prev and live else None, d=e.get("ld"), val=val if live else None)
        odd = any(not k and g > yil for g, k in old.get(i, ()))      # son bir yılda oranı bilinmeyen bölünme: serinin tepesi, dibi yalnız ondan sonrasınındır; bir yılın temettüsü de eski payın, bugünkü fiyata bölünmez
        if odd:
            for f in ("hi52", "lo52", "rng52", "hi52_px", "lo52_px", "hi_c", "lo_c"):
                x.pop(f, None)
        hi, lo = e.get("y_high") or x.get("hi52_px"), e.get("y_low") or x.get("lo52_px")
        if hi and lo:
            hi, lo = max(hi, px), min(lo, px)
            x.update(hi52=(px / hi - 1) * 100, lo52=(px / lo - 1) * 100, rng52=(px - lo) / (hi - lo) * 100 if hi > lo else None)
        if rat:
            z = json.loads(rat)
            x.update(scaled(z, px, wd, wc, cut or aged(old.get(i, ()), z)))
        rev, ebitda, ev, pe = e.get("rev"), e.get("ebitda"), e.get("ev"), e.get("pe")
        for f, v in (("mcap", e.get("mcap")), ("fk", pe if pe and pe > 0 else None), ("dy", None if odd else e.get("dy")), ("roe", e.get("roe")), ("nm", e.get("margin")), ("gm", e.get("gross")), ("de", e.get("de")),
                     ("fs", e.get("psr")), ("ev", ev), ("fd_favok", ev / ebitda if ev and ebitda and ebitda > 0 and ev > 0 else None), ("fd_satis", ev / rev if ev and rev and rev > 0 and ev > 0 else None),
                     ("ey", 100 / pe if pe else None), ("eps", e.get("eps")), ("rvol", vol / e["avg_vol"] if vol and e.get("avg_vol") and live else None), ("val20", e["avg_vol"] * px if e.get("avg_vol") else None),
                     ("ebitdam", ebitda / rev * 100 if ebitda and rev and rev > 0 else None)):
            if v is not None:
                x[f] = v
        if (pe or 0) < 0:                                            # kaynağa göre son 12 ay zarar: tablodan hesaplanan eski F/K gösterilmez
            x["fk"] = None
        if x.get("dy") is None and paid.get(code) is not None and not odd:
            x["dy"] = paid[code] / px * 100
        if x.get("beta") is None and e.get("beta") is not None:
            x["beta"] = e["beta"]
        if ccy and ccy != own:                                      # Londra'da dolarla yazılan hisse: fiyat kendi parasında kalır, tutarlar borsanın parasına çevrilir
            k = _fx(ccy, own)
            x.update({f: x[f] * k if k else None for f in ("mcap", "ev", "val", "val20") if x.get(f) is not None}, ccy=ccy, name=f"{name} ({ccy})")
        x.update({f: e[f] for f in OLAY if e.get(f) is not None})
        if mt.get("ind") in ("Banka", "Sigorta"):                    # kaynak onlara da firma değeri ve FAVÖK yazıyor
            for f in wfin.alien(mt["ind"]):
                x.pop(f, None)
        x["_id"] = (e.get("shares"), e.get("ev"), x.get("shares"), e.get("avg_vol"), pe)
        out[code] = x
    _once(m, out)
    return ref, out


def _fx(own: str, ccy: str) -> Optional[float]:
    from . import wfin
    try:
        return wfin.fx(own, ccy)
    except Exception as e:
        log.info("%s, %s cinsine çevrilemedi: %s", own, ccy, e)
        return None


_ROOT = {"US": 4, "BR": 4, "TW": 4, "KR": 5, "AU": 3}
_MIX = {"0019.HK": {"0019.HK": 0.215, "0087.HK": 0.785}}                 # Swire: B payı A payının beşte biri; iki grubun bütün paylar içindeki oranı
_SHARE = ("pe", "fpe", "eps", "feps", "psr", "pb", "dy", "div")          # CNBC'nin pay başına hesapladığı alanlar
_COPY = ("fk", "ey", "pddd", "fs", "fcfy", "ev", "fd_favok", "fd_satis")


def _root(m: str, code: str) -> str:
    """Aynı şirketin pay gruplarında ortak olan kod parçası: GOOG ve GOOGL, PETR3 ve PETR4, 005930 ve 005935, VOLV-A ve VOLV-B, VOW ve VOW3."""
    c = re.split(r"[.\-]", code)[0]
    return c.rstrip("0123456789") or c if m == "DE" else c[:_ROOT.get(m, 99)]


def _unit(m: str, code: str) -> bool:
    """Brezilya'da adi ve imtiyazlı payları birlikte taşıyan sepet (KLBN11: bir KLBN3 ile dört KLBN4)"""
    return m == "BR" and code.endswith("11.SA")


def _same(m: str, a: str, x: dict, b: str, y: dict) -> bool:
    """Aynı ada sahip iki satır aynı şirketin mi? Kod kökü, kaynağın pay sayısı, firma değeri ya da bilançodaki pay sayısı aynıysa evet; kaynağın yalnız birine
    değer yazdığı durumda da (META ile ona çevrilebilen METAM). Kaynağın ikisine de değer yazıp ayrı gösterdikleri ayrı şirkettir: Heineken ile Heineken Holding,
    SoftBank'in iki şirketi. Kaynakta hiç bilgi yoksa birbirine yakın piyasa değeri aynı şirket sayılır."""
    p, q = x["_id"][:3], y["_id"][:3]
    if _root(m, a) == _root(m, b) or bool(p[0]) != bool(q[0]) or any(u and v and abs(u / v - 1) < 0.005 for u, v in zip(p, q)):
        return True
    return not p[0] and bool(x.get("mcap") and y.get("mcap")) and abs(float(x["mcap"]) / float(y["mcap"]) - 1) < 0.35


def _once(m: str, sn: Dict[str, dict]) -> None:
    """mcap_s: toplamlarda kullanılan piyasa değeri, şirket başına bir kez; şirketin öteki satırlarında pay=asıl satırın kodu durur. Kaynak şirketin bütün paylarını
    her satırın kendi fiyatıyla çarpar; en çok işlem göreni sayılır. İsviçre'nin onda bir değerindeki katılma belgesi (Lindt) adi paydan çok işlem görebilir, orada
    firma değerine yakın olan sayılır. Yurdunda da işlem gören yabancı şirketin ABD'deki kopyası (TSM, ASML) toplamlara girmez."""
    g: Dict[str, List[str]] = {}
    for c, x in sn.items():
        if not x.get("dup"):
            g.setdefault(firm(str(x["name"] or c)), []).append(c)
    for cs in g.values():
        sets: List[List[str]] = []
        for c in cs:
            hit = [s for s in sets if any(_same(m, c, sn[c], o, sn[o]) for o in s)] if len(cs) > 1 else []
            sets = [s for s in sets if s not in hit] + [[o for s in hit for o in s] + [c]]
        for s in sets:
            cap = {c: float(sn[c]["mcap"]) for c in s if sn[c].get("mcap")}
            known = [c for c in cap if sn[c]["_id"][0]] or list(cap)                                    # kaynağın değer yazdığı satırlar; yoksa bilançodan hesaplananlar
            own = [c for c in known if not _unit(m, c)] or known
            if not own:
                continue
            avg = [sn[c]["_id"][3] for c in own if sn[c]["_id"][3]]
            key = "val" if len(set(avg)) < len(avg) else "val20"                   # kaynak ortalama hacmi bazen bütün satırlara aynı yazar: o günün hacmine bakılır
            own.sort(key=lambda c: -(sn[c].get(key) or sn[c].get("val") or 0))
            ev = sn[own[0]]["_id"][1] or 0
            if m == "CH" and ev > 0 and max(cap[c] for c in own) > 1.8 * min(cap[c] for c in own):
                own.sort(key=lambda c: abs(math.log(cap[c] / ev)))
            top = own[0]
            tot = sum(sn[c]["_id"][0] * sn[c]["px"] * w for c, w in _MIX[top].items() if c in cap) if top in _MIX else cap[top]
            sn[top].update(mcap=tot, mcap_s=tot)
            for c in s:
                if c == top:
                    continue
                x = sn[c]
                x.update(pay=top, mcap_s=None)
                k = cap[c] / tot if c in cap else None
                if k and not 0.65 < k < 1.35:
                    x["mcap"] = tot
                if _unit(m, c) or k and not 0.55 < k < 1.8 and m != "KR" and x["_id"][4] is None:                 # başka hakları olan pay: çarpanlar şirketindir
                    x.update({f: sn[top].get(f) for f in _COPY})
                    x["eps"] = x["px"] / x["fk"] if x.get("fk") else None
    for x in sn.values():
        x.pop("_id", None)


def grow(xs: Iterable[dict], k: str) -> Optional[float]:
    """Piyasa değeri ağırlıklı değişim."""
    return market.grow((x.get("mcap_s"), x.get(k)) for x in xs)


PERIODS = ("pct", "w1", "m1", "m3", "m6", "ytd", "y1")


def sectors(sn: Dict[str, dict], key: str = "sector") -> List[dict]:
    """Sektör (ya da key="ind" ile sanayi kolu) özeti; alanlar market.sectors ile aynı. Getiriler piyasa değeri ağırlıklı; çarpanlar medyan, birden çok kâğıdı olan
    şirket orada bir kez sayılır."""
    g: Dict[str, List[dict]] = {}
    for x in sn.values():
        g.setdefault(str(x.get(key) or "Sınıflanmamış"), []).append(x)
    out = []
    for s, xs in g.items():
        big = [x for x in xs if x.get("mcap_s")]
        w = [(x["mcap_s"], x["dy"]) for x in big if x.get("dy")]          # ödeyenler arasında: ödemeyenin kaydı her hissede bilinmez
        ys = [x for x in xs if not x.get("dup") and not x.get("pay")] or xs
        out.append(dict({"sector": s, "n": len(xs), "mcap": sum(x["mcap_s"] for x in big) or None, "up": sum(1 for x in xs if (x.get("pct") or 0) > 0), "dn": sum(1 for x in xs if (x.get("pct") or 0) < 0), "val": sum(x.get("val") or 0 for x in xs),
                         "dy": sum(a * b for a, b in w) / sum(a for a, _ in w) if w else None}, **{k: grow(xs, k) for k in PERIODS},
                        **{k: stats.median([x[k] for x in ys if x.get(k) is not None]) for k in ("fk", "pddd", "fd_favok", "roe", "ebitdam", "nm", "beta", "fs")}))
    return sorted(out, key=lambda r: -(r["mcap"] or 0))


def div_yield(xs: Iterable[dict], full: bool) -> Optional[float]:
    """Piyasa değeri ağırlıklı temettü verimi. full: kaynak bütün şirketleri biliyor, verimi yazmayan şirket temettü vermiyordur; değilse yalnız
    bilinenlerden, onlar toplam değerin yarısını tutuyorsa."""
    q = [(x["mcap_s"], x.get("dy")) for x in xs if x.get("mcap_s") and (x.get("dy") or 0) < 40]
    tot, known = sum(m for m, _ in q), sum(m for m, v in q if v is not None)
    return sum(m * v for m, v in q if v is not None) / (tot if full else known) if known and (full or known > tot / 2) else None


def typical(xs: Iterable[dict], k: str) -> Optional[float]:
    """Borsanın çarpan medyanı; BORS, MKT ve EQS buradan okur. Değeri 50 milyon doların altındaki şirketler sayılmaz. Değeri bilinen şirketler borsanın beşte ikisini tutmuyorsa boş (Tel Aviv'de kaynak yalnız dolarla raporlayanların F/K'sını veriyor)."""
    q = [(x["mcap_s"], x.get(k)) for x in xs if x.get("mcap_s") and (x.get("sz") or 0) >= 2]
    return stats.median([v for _, v in q if v is not None]) if sum(m for m, v in q if v is not None) >= 0.4 * sum(m for m, _ in q) else None


def summary(m: str) -> dict:
    """Borsanın özeti; bütün borsaların tek ekranda toplandığı yerde okunur."""
    d, sn = snap(m)
    xs = list(sn.values())
    day = [x["pct"] for x in xs if x.get("pct") is not None]
    big = [x for x in xs if (x.get("sz") or 0) >= 4]
    full = {k: sum(1 for x in big if x.get(k) is not None) >= 0.8 * len(big) for k in ("mcap", "val")}           # büyük şirketlerin çoğu eksikse toplam yanıltır
    return {"d": d, "n": len(xs), "up": sum(1 for v in day if v > 0), "dn": sum(1 for v in day if v < 0), "eq": sum(1 for v in day if v == 0), "mcap": sum(x["mcap_s"] for x in xs if x.get("mcap_s")) or None if full["mcap"] else None, "val": sum(x.get("val") or 0 for x in xs) or None if full["val"] else None,
            "med": stats.median(day), "p200": market.above(xs, "sma200"), "p50": market.above(xs, "sma50"), "fk": typical(xs, "fk"), "dy": div_yield(xs, bool(borsa.need(m).cnbc)), "pddd": typical(xs, "pddd"), "w": {k: grow(xs, k) for k in PERIODS},
            "hi": sum(1 for x in xs if x.get("hi_c") and x["px"] >= x["hi_c"]), "lo": sum(1 for x in xs if x.get("lo_c") and x["px"] <= x["lo_c"])}


def brief(m: str, done: float = 0.0) -> None:
    """Özeti saklar; BORS ve WECO oradan okur, bütün borsaların fotoğrafı açılmaz. done: kapanışın serilere eklenip hesaplandığı an. Yalnız fiyat ya da
    oran yenilendiyse verilmez; an da göstergelerin formül sürümü de eskisi kalır (jobs/borsalar.half onlara bakar)."""
    old = cache.read("wsum:" + m)
    if done or old:
        cache.write("wsum:" + m, dict(summary(m), hesap=surum.HESAP if done else old[0].get("hesap"), t=done or old[0].get("t") or old[1]))                # type: ignore[index]


# --- temettü ve bölünme ------------------------------------------------------------------------------------------------------
def put_events(i: int, v: dict, full: bool = False) -> None:
    """yahoo.chart yanıtındaki temettü (T, pay başına, ana parayla) ve bölünmeler (B, oran). Tutarlar sonraki bölünmelere göre düzeltilmiştir."""
    day = lambda t: tr.ymd(tr.utc(t + v["meta"]["off"]))
    with mdb.tx() as con:
        if full:
            con.execute("DELETE FROM wca WHERE inst=?", (i,))
        con.executemany("INSERT OR REPLACE INTO wca(inst,d,typ,v) VALUES(?,?,?,?)", [(i, day(t), k, x) for k, xs in (("T", v["div"]), ("B", v["split"])) for t, x in xs if x > 0])


def dividends(i: int) -> List[Tuple[int, float]]:
    """(hak düşüm günü, pay başına tutar), eskiden yeniye"""
    return mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='T' ORDER BY d", i)


def factors(i: int, days: List[int], c: List[float], adj: str, ev: Optional[List[tuple]] = None) -> Optional[List[float]]:
    """Bölünmeye göre düzeltilmiş kapanışları ham fiyata ("none") ya da temettü dahil seriye ("all") çeviren katsayılar; işlem yoksa None. ev: olaylar, çağıran topluca okuduysa."""
    ev = mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ=? ORDER BY d", i, "T" if adj == "all" else "B") if ev is None else ev
    if not ev or not days:
        return None
    out, k, j = [1.0] * len(days), 1.0, len(days)
    for d, v in reversed(ev):
        p = bisect_left(days, d)
        if p >= len(days):                                    # hak düşümü eldeki son günden sonra
            continue
        out[p:j] = [k] * (j - p)
        j = p
        if not p:
            break
        x = c[p - 1]
        k *= (v if v <= 100 else 1) if adj == "none" else 1 - v / x if x and v < 0.8 * x else 1          # 100'den büyük bölünme kaynağın yanlışıdır (Naspers 2023: 5000)
    out[:j] = [k] * j
    return out


def discover(code: str, b: Borsa) -> Optional[dict]:
    """Dizinde olmayan kod (yeni halka arz, başka ülkedeki ikinci kota): kaynaklardan biri tanıyorsa kaydedilir."""
    cn, yh = symbols(b, code)
    name = ccy = ""
    try:
        q = cnbc.quotes([cn]) if cn else []
        if q:
            name, ccy = q[0]["name"], q[0]["ccy"]
        elif yh:
            m = yahoo.chart(yh, "5d")["meta"]
            if m["typ"] in ("EQUITY", "ETF", "MUTUALFUND"):
                name, ccy = m["name"], m["ccy"]
    except FetchError:
        return None
    if not name:
        return None
    fon = re.search(r"\b(?:UCITS|ETF|ETC|ETP|ETN)s?\b", name)                  # fon, borsanın hisse listesine karışmasın
    r = inst.ensure("INT", code, name if fon else clean(name), ccy=ccy or b.ccy, grp="Dünya fonu" if fon else b.id)
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", "elle:" + r["sym"], time.time())
    return r

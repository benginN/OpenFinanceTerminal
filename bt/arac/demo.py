"""Tanıtım sitesi: gerçek arayüz, gerçek sunucunun uydurma piyasadan hesapladığı, önceden kaydedilmiş yanıtlarla. GitHub Pages yalnız dosya sunar.

    python3 -m bt.arac.demo <çıktı klasörü>
    python3 -m bt.arac.demo --og <hazır site>          # docs/og.png'yi yeniler (Playwright ister)

Sıra: örnek depo geçici klasöre kurulur (ornek_abd.py) → dört sunucu açılır, ekranlar paylaşılıp gezilir → yanıtlar temizlenip yazılır → web/ kopyalanır, adresleri göreli yapılır.
Tarayıcıda bu dosyaları okuyan web/js/core/demo.js'tir; anahtar() ile oradaki aynı kuralı işler (tests/test_demo.py ikisini karşılaştırır).
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

KOK = Path(__file__).resolve().parents[2]
DEPO = "https://github.com/benginN/OpenFinanceTerminal"
SITE = "https://benginn.github.io/OpenFinanceTerminal/"
BASLIK = "OpenFinanceTerminal: open-source market terminal"
OZET = "A keyboard-driven market terminal that runs on your own computer. Live demo with sample data: charts, financials, screeners, macro and portfolio."
SUNUCU = 4                          # aynı anda gezen sunucu; makineyi boğmasın
SAAT = "America/New_York"
SON = "2026-12-24"                  # örnek piyasanın son günü

# Her ekranı kaydedilen şirketler: yazılım, yarı iletken, banka, içecek, petrol, ilaç, perakende, elektrik, makine
SIRKET = ("NRVN", "QBLT", "BNKA", "FZNT", "PTRX", "MEDQ", "BZRA", "ELCV", "HVYM")
EK_SIRKET = 3                       # bunlara değerce en büyüklerden eklenir
HEP = ("DES", "GP", "FA")           # bütün şirketler için kaydedilen ekranlar
FIYATLI = ("DES", "GP", "HP")       # endeks, döviz, emtia, kripto için
# Türkiye'nin kendi verisiyle çalışan ya da uydurma piyasada karşılığı olmayan ekranlar; demo.js bunlarda nedenini söyler
YOK = {"MAC", "ECFC", "EVDS", "BIST", "CACS", "HARZ", "EE", "ANR", "BOND", "EUB", "FON", "GUN", "YAB", "LIKI", "TAVAN", "NABIZ", "EQBT", "TUTAN", "VIOP", "OMON", "TERM", "MACRO"}
GERCEK = {"AYAR", "HELP", "KAYNAK", "BAGLAN", "DURUM", "SRC"}      # programın kendisini anlatan ekranlar: kaynak adları orada bilgidir, sayının atfı değil
TAKMA = {("SERI", ""): "USCPI.Y FEDFUNDS"}

# Yazılı örneklerdeki gerçek şirketler uydurmalarıyla değişir. Uzun ad önce
ADLAR = {"AAPL": "NRVN", "MSFT": "QBLT", "NVDA": "QBLT", "GOOGL": "MEDQ", "AMZN": "BZRA", "TSLA": "ELCV", "JPM": "BNKA", "KO": "FZNT", "THYAO": "TELW", "GARAN": "BNKA", "AKBNK": "BNKA", "ASELS": "QBLT", "EREGL": "HVYM", "TUPRS": "PTRX",
         "KCHOL": "HVYM", "SISE": "ELCV", "BIMAS": "BZRA", "Berkshire": "Dunmarrow", "SAP.DE": "QBLT", "RNO.PA": "ELCV", "SAP": "QBLT", "LHA.DE": "TELW", "DAL": "LNTR", "RYA.IR": "FRNW", "PGSUS": "LNTR", "garanti": "bankora", "koç holding": "heavymoor", "thyao": "telw", "sap": "quobalt", "microsoft": "quobalt", "nvidia": "quobalt", "Apple": "Norvane", "apple": "norvane", "Microsoft": "Quobalt", "Nvidia": "Quobalt", "NVIDIA": "Quobalt"}
# Kutuda anlaşılan sözler: sunucuya örnek şirketle sorulur, demo.js yerine yazılan şirketi koyar
SOZ = ("{s} chart", "{s} price", "{s} graph", "why did {s} fall", "why did {s} drop", "why did {s} rise", "why is {s} up", "why is {s} down", "is {s} cheap", "is {s} expensive", "{s} financials", "{s} balance sheet", "{s} income statement",
       "{s} earnings", "{s} earnings date", "{s} dividend", "{s} dividends", "{s} news", "{s} risk", "{s} volatility", "{s} competitors", "{s} peers", "{s} valuation", "{s} debt", "{s} insiders", "{s} revenue", "{s} owners", "{s} short interest",
       "top gainers", "gainers", "losers", "movers", "gold price", "gold", "oil price", "oil", "bitcoin", "bitcoin price", "dollar", "euro", "eurusd", "vix", "s&p 500", "sp500", "nasdaq", "dow", "inflation", "us inflation", "fed rate", "interest rates",
       "yield curve", "heat map", "heatmap", "sectors", "screener", "calendar", "economic calendar", "news", "portfolio", "watchlist", "alerts", "notes", "settings", "help", "crypto", "commodities", "world markets", "earnings calendar", "dividend calendar",
       "what happens if rates rise", "test a strategy", "backtest", "gold real return", "biggest companies", "recession")

AC = """
import sys
from bt.arac import ornek_abd
from bt.core import paths
ornek_abd.yama(paths.DATA / "config")
from bt.server import main
main.main(["--no-browser", "--offline", "--port", sys.argv[1]])
"""


# -- anahtar: bir isteği dosyasına götüren ad. demo.js aynı kuralı işler --

def deger(v: Any) -> str:
    return "" if v is None else "1" if v is True else "0" if v is False else str(v)


def anahtar(p: Dict[str, Any], ilk: Dict[str, str]) -> str:
    """Denetimlerin ilk değerinden farklı olanlar, ada göre sıralı"""
    return "&".join(f"{k}={deger(v)}" for k, v in sorted(p.items()) if deger(v) != ilk.get(k, ""))


def ilkler(d: dict) -> Dict[str, str]:
    return {c["id"]: deger(c.get("value")) for c in d.get("controls") or []}


# -- sunucular --

def _bos_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Sunucu:
    def __init__(self, veri: Path):
        self.port = _bos_port()
        self.p = subprocess.Popen([sys.executable, "-W", "ignore", "-c", AC, str(self.port)], cwd=str(KOK), env=ortam(veri), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def bekle(self) -> "Sunucu":
        for _ in range(150):
            if self.p.poll() is not None:
                raise SystemExit("Örnek sunucu açılamadı")
            try:
                self.al("/api/ping")
                return self
            except OSError:
                time.sleep(0.2)
        raise SystemExit("Örnek sunucu yanıt vermiyor")

    def al(self, yol: str, veri: Optional[dict] = None) -> bytes:
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{yol}", None if veri is None else json.dumps(veri).encode(), {"X-BT": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=120) as y:
            return y.read()

    def json(self, yol: str, **p: Any) -> Any:
        return json.loads(self.al("/api/" + yol + ("?" + urllib.parse.urlencode(p) if p else "")))

    def kapat(self) -> None:
        self.p.terminate()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()


def ortam(veri: Path) -> Dict[str, str]:
    return dict(os.environ, BT_DATA_DIR=str(veri), BT_OFFLINE="1", BT_LANG="en", PYTHONPATH=str(KOK))


def cizelge(ad: str = SAAT) -> List[List[int]]:
    """web/js/core/saat.js'in gönderdiği çizelge: [andan başlayarak, UTC farkı]"""
    from zoneinfo import ZoneInfo
    z, son, out = ZoneInfo(ad), None, []
    for g in range(int(dt.datetime(2015, 1, 1, tzinfo=dt.timezone.utc).timestamp()), int(dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc).timestamp()), 3600):
        f = int(dt.datetime.fromtimestamp(g, z).utcoffset().total_seconds())
        if f != son:
            out.append([g if out else 0, f])
            son = f
    return out


# -- yanıtın temizliği --

_AD = re.compile(r"(?<![\w.])(" + "|".join(re.escape(k) for k in sorted(ADLAR, key=len, reverse=True)) + r")(?![\w])")
_KAYNAK = re.compile(r"\b(?:Yahoo(?: Finance)?|CNBC|Nasdaq\.com|Stooq|FRED|BIS|CoinGecko|Binance|Frankfurter|İş Yatırım)(?:, (?:Yahoo(?: Finance)?|CNBC|FRED|BIS))*\b(?![.:]\w)")          # FRED.DGS10 seri kodudur
_ADRES = re.compile(r"https?://[^\s\"'`|)<>]+")


def ad_degis(s: str) -> str:
    return _AD.sub(lambda m: ADLAR[m[1]], s)


def yuvarla(x: float) -> Any:
    """Altı anlamlı basamak ekranda görünenden fazladır; dosya yarıya iner."""
    if not math.isfinite(x):
        return None
    if x == int(x) and abs(x) < 1e15:
        return int(x)
    return round(x, max(0, 5 - math.floor(math.log10(abs(x))))) if abs(x) < 1e6 else round(x)


def _cevrimdisi_yok(bs: List[dict]) -> List[dict]:
    """Örnek sunucu internete çıkmadığı için yazılan "okunamadı" notları sitede bir şey anlatmaz"""
    return [dict(b, blocks=_cevrimdisi_yok(b["blocks"])) if b.get("blocks") else b for b in bs if not (b.get("t") == "note" and re.search(r"[Oo]ffline", json.dumps(b.get("text"))))]


class Temiz:
    def __init__(self, veri: Iterable[str]):
        self.yol = [x for x in sorted(veri, key=len, reverse=True) if x]

    def metin(self, s: str, gercek: bool) -> str:
        for y in self.yol:                              # depoyu kuran bilgisayarın klasörü siteye çıkmasın
            s = s.replace(y, "~/OpenFinanceTerminal/data")
        s = ad_degis(s)
        if "offline mode" in s:
            s = "This is a recorded demo; nothing is fetched"
        if not gercek:
            s = _ADRES.sub(lambda m: m[0] if m[0].startswith((DEPO, SITE)) else DEPO, s)
            s = _KAYNAK.sub("Sample data", s)
        return s

    def __call__(self, x: Any, gercek: bool = False) -> Any:
        if isinstance(x, str):
            return self.metin(x, gercek)
        if isinstance(x, float):
            return yuvarla(x)
        if isinstance(x, dict):
            return {k: self(v, gercek) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [self(v, gercek) for v in x]
        return x

    def ekran(self, d: dict) -> dict:
        d = self(d, d.get("fn") in GERCEK)
        for k in ("wait", "ms"):
            d.pop(k, None)
        if d.get("blocks"):
            d["blocks"] = _cevrimdisi_yok(d["blocks"])
        gun = min(max((q["as_of"] for q in d.get("src") or [] if q.get("as_of")), default=SON), SON)
        d.update(topics=[], refresh=86400, src=[{"src": "Sample data", "as_of": gun, "status": "eod", "note": "", "fetched": None}] if d.get("src") else [])
        d["warn"] = [w for w in d.get("warn") or [] if not re.search(r"downloading|being fetched|could not be fetched|[Oo]ffline", w)]
        return d


# -- gezi --

Is = Tuple[str, str, str, Tuple[Tuple[str, str], ...]]          # ekran, sembol, ek sözler, denetimler


class Gezi:
    """Önce ilk açılışlar, sonra her denetimin öteki seçenekleri, en son ekranlardaki bağlantılar."""

    def __init__(self, sunucular: List[Sunucu], temiz: Temiz, veri: Path, echo=print):
        self.s, self.temiz, self.echo = sunucular, temiz, echo
        self.ham: Dict[Is, bytes] = {}                 # sıkıştırılmış yanıt: binlercesi açık durursa gigabaytlar tutar
        self.kilit = threading.Lock()
        self.hata: List[str] = []

    def al(self, s: Sunucu, i: Is) -> None:
        code, sym, a, p = i
        q = {k: v for k, v in (("s", sym), ("a", a), *p) if v}
        try:
            for _ in range(6):
                b = s.al(f"/api/fn/{code}?" + urllib.parse.urlencode(q))
                d = json.loads(b)
                if not d.get("wait"):
                    break
                time.sleep(0.4)                        # ağır hesap arkada sürüyor
        except OSError as e:
            self.hata.append(f"{i}: {e}")
            return
        if (d.get("error") or {}).get("kind") == "hata":
            self.hata.append(f"{i}: {d['error'].get('detail') or d['error']['msg']}")
        with self.kilit:
            self.ham[i] = gzip.compress(b, 1)

    def bak(self, i: Is) -> dict:
        return json.loads(gzip.decompress(self.ham[i]))

    def gez(self, isler: Iterable[Is]) -> None:
        todo = [i for i in dict.fromkeys(isler) if i not in self.ham]
        # Aynı ekran aynı sunucuya gider: ortak hesap bir kez yapılır. Uzun kuyruk boş kalan sunucuya da açılır
        gr: Dict[str, List[Is]] = {}
        for i in todo:
            gr.setdefault(i[0], []).append(i)
        paket = sorted((g[k:k + 40] for g in gr.values() for k in range(0, len(g), 40)), key=len, reverse=True)

        def isci(s: Sunucu) -> None:
            while True:
                with self.kilit:
                    if not paket:
                        return
                    g = paket.pop(0)
                for i in g:
                    self.al(s, i)
        ts = [threading.Thread(target=isci, args=(s,)) for s in self.s]
        [t.start() for t in ts], [t.join() for t in ts]


def secenekler(d: dict, i: Is, borsalar: set) -> List[Is]:
    """Ekranın her denetiminin öteki değerleri, tek adım"""
    out = []
    for c in d.get("controls") or []:
        k, ilk = c["id"], deger(c.get("value"))
        if c["type"] == "check":
            vs = ["0" if ilk == "1" else "1"]
        elif c.get("options"):
            vs = [deger(o[0]) for o in c["options"] if deger(o[0]) != ilk]
            if len(vs) > 30 or k == "m" and any(v == "TR" for v in vs + [ilk]):          # ülke listesi: yalnız verisi olan borsalar
                vs = [v for v in vs if v in borsalar]
        else:
            continue
        out += [(i[0], i[1], i[2], i[3] + ((k, v),)) for v in vs if v or ilk]
    return out


def boz(v: str) -> str:
    return " ".join((v or "").split())


def topla(sunucular: List[Sunucu], temiz: Temiz, veri: Path, dar: bool = False, echo=print) -> Tuple[Gezi, dict]:
    """dar: testin küçük gezisi"""
    import sqlite3
    from bt import fn
    from bt.fn import _gez
    from bt.fn._komut import parse
    fn.load_all()
    db = sqlite3.connect(f"file:{veri / 'market.db'}?mode=ro", uri=True)
    sor = lambda q, *a: [r[0] for r in db.execute(q, a)]
    hisse = sor("SELECT i.sym FROM inst i JOIN wsnap w ON w.inst=i.id WHERE i.kind='US' AND i.active=1 ORDER BY json_extract(w.data,'$.mcap') DESC")
    borsalar = set(sor("SELECT DISTINCT m FROM wsnap")) | {"W"}
    oteki = [x for x in sor("SELECT DISTINCT i.sym FROM inst i JOIN bars b ON b.inst=i.id WHERE i.active=1 AND i.kind NOT IN ('US','EQ')")]
    sec = list(dict.fromkeys(["US:" + k for k in SIRKET] + hisse[:20]))[:len(SIRKET) + EK_SIRKET]
    if dar:
        sec, hisse, oteki = sec[:1], hisse[:3], ["W:SPX"]
    g, t = Gezi(sunucular, temiz, veri, echo), time.time()
    kodlar = [f for f in fn.REG.values() if f.code not in YOK and (not dar or f.code in ("TOP", "DES", "GP", "MOST", "HELP", "COMP"))]
    sembollu = lambda f: "US" in (f.kinds or ()) + (f.opt or ())

    ilk: List[Is] = [(f.code, "", "", ()) for f in kodlar if not f.kinds]
    ilk += [(f.code, s, "", ()) for f in kodlar if sembollu(f) for s in sec]
    ilk += [(k, s, "", ()) for k in HEP for s in hisse] + [(k, s, "", ()) for k in FIYATLI for s in oteki]
    ilk += [("HELP", "", f.code, ()) for f in fn.REG.values()] + [(k, "", b, ()) for (k, _), b in TAKMA.items()]
    g.gez(ilk)
    echo(f"ilk açılışlar: {len(g.ham)} ekran, {time.time() - t:.0f} sn")

    iki: List[Is] = []
    for i in list(g.ham):
        d = g.bak(i)
        if i[0] != "HELP" and (not i[1] or i[1] in sec or i[1] in ("W:SPX", "CMD:XAUUSD", "FX:EURUSD")):
            iki += secenekler(d, i, borsalar)
        if i[0] == "GP" and i[1] in sec:
            c = d["blocks"][0]["data"]
            iki.append(i[:3] + ((("cmp", c["bench"]["s"]),),) if c.get("bench") else i)
            if i[1] == sec[0]:                          # göstergeler: her biri eklenmiş, var olanlar tek tek kaldırılmış
                var = [x["id"] for x in c["ind"]]
                iki += [i[:3] + ((("ind", ",".join(var + [x["code"] + "".join(f":{y}" for y in x["p"])])),),) for x in c["cat"] if x["code"] not in {v["code"] for v in c["ind"]}]
                iki += [i[:3] + ((("ind", ",".join(v for v in var if v != x)),),) for x in var]
    g.gez(iki)
    echo(f"seçeneklerle: {len(g.ham)} ekran, {time.time() - t:.0f} sn")

    bag: List[Is] = []
    for i in list(g.ham):
        if i[3] or i[1] in hisse and i[1] != sec[0]:
            continue
        for c in _gez.commands(g.bak(i)):
            kod, s, a = parse(ad_degis(c))
            f = fn.lookup(kod or "DES")
            if not f or f.code in YOK or dar:
                continue
            s = boz(s or "")
            if s and (f.kinds or f.opt) and " " not in s and not re.search(r"[/*+()]", s):
                s = coz(s, hisse, oteki)
                if not s or s in hisse and s not in sec and f.code not in HEP:
                    continue
            bag.append((f.code, s, boz(a), ()))
    g.gez(bag)
    echo(f"bağlantılarla: {len(g.ham)} ekran, {time.time() - t:.0f} sn")

    # Kutudaki arama: sembol dizini ve anlaşılan sözler
    s0, semb, soz = sunucular[0], [], []
    for x in hisse + oteki:
        r = next((q for q in s0.json("search", q=x.split(":", 1)[1], n=12)["items"] if q["sym"] == x), None)
        if r:
            semb.append([x, r["code"], r["name"], r["tag"], r["kind"]])
    for x in SOZ:
        r = s0.json("komut", t=x.format(s="nrvn"), s="")
        if r.get("fn") and r["fn"] not in YOK:
            soz.append([x, r["fn"], (r["s"] or "").replace("US:NRVN", "{s}"), r["a"] or ""])
    v = {"boot": s0.json("boot"), "ribbon": s0.json("ribbon"), "semb": temiz(semb), "soz": soz, "dolu": [x.split(":")[1] for x in sec], "hep": list(HEP), "yok": sorted(YOK)}
    return g, v


def coz(s: str, hisse: List[str], oteki: List[str]) -> str:
    """Bağlantıdaki yazımdan sembol"""
    if ":" in s:
        return s if s in hisse or s in oteki else ""
    u = s.upper()
    return next((x for x in ["US:" + u] + [k + u for k in ("W:", "FX:", "CMD:", "CR:")] if x in hisse or x in oteki), "") or next((x for x in oteki if x.split(":", 1)[1] == u), "")


# -- yazma --

def sik(v: Any) -> bytes:
    """Sıkıştırılmış JSON; uzantısı .bin: hiçbir sunucu kendiliğinden açmaya ya da yeniden sıkıştırmaya kalkmasın. mtime sabit: aynı veri aynı dosya"""
    return gzip.compress(json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"), 9, mtime=0)


# Büyük diziler (günler, karşılaştırma endeksi, aynı şirketin fiyatları) onlarca ekranda aynıdır: üç kez geçen parça bir kez yazılır, yerine {"$": adı} konur
BUYUK, KEZ = 1500, 3


def _imza(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()[:12]


def _parcala(x: Any, bulunan: Dict[str, int], ortak: Optional[Dict[str, Path]] = None) -> Any:
    """ortak yokken büyük parçaları sayar; varken ortak olanları yazıp yerine adını koyar"""
    if not isinstance(x, (list, dict)):
        return x
    b = json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode()
    if len(b) < BUYUK:
        return x
    k = _imza(b)
    bulunan[k] = bulunan.get(k, 0) + 1
    if ortak is not None and k in ortak:
        if not ortak[k].exists():
            ortak[k].write_bytes(sik(x))
        return {"$": k}
    return {q: _parcala(v, bulunan, ortak) for q, v in x.items()} if isinstance(x, dict) else [_parcala(v, bulunan, ortak) for v in x]


def _say(a: tuple) -> tuple:
    """Bir ekranı temizler, içindeki büyük parçaları sayar"""
    i, b, temiz = a
    d = json.loads(gzip.decompress(b))
    e = d.get("error") or {}
    if e.get("kind") in ("hata", "kaynak") or re.search(r"[Oo]ffline", json.dumps(e)):
        return i, None, {}, None
    n: Dict[str, int] = {}
    t = temiz.ekran(d)
    if not e and not t.get("blocks"):
        return i, None, {}, None
    _parcala(t, n)
    return i, gzip.compress(json.dumps(t, ensure_ascii=False).encode(), 1), n, (ilkler(d), d.get("a"), d.get("p") or {})


def _koy(a: tuple) -> tuple:
    i, b, ortak, yer = a
    c = sik(_parcala(json.loads(gzip.decompress(b)), {}, ortak))
    ad = _imza(c)
    f = yer / (ad + ".bin")
    if not f.exists():
        f.write_bytes(c)
    return i, ad


def yaz(g: Gezi, v: dict, yer: Path, echo=print) -> None:
    from concurrent.futures import ProcessPoolExecutor
    (yer / "veri" / "d").mkdir(parents=True)
    (yer / "veri" / "p").mkdir()
    dizin: Dict[str, dict] = {}
    ilk: Dict[Tuple[str, str, str], Dict[str, str]] = {}
    sira = sorted(g.ham, key=lambda i: (len(i[3]), i))           # denetimsiz hali önce: ilk değerleri ondan okunur
    with ProcessPoolExecutor(SUNUCU) as ex:
        n: Dict[str, int] = {}
        ara, bilgi, icinde = {}, {}, {}
        for i, b, m, z in ex.map(_say, ((i, g.ham[i], g.temiz) for i in sira), chunksize=16):
            if b:
                ara[i], bilgi[i], icinde[i] = b, z, m
                for k, x in m.items():
                    n[k] = n.get(k, 0) + x
        ortak = {k for k, x in n.items() if x >= KEZ}
        adlar = dict(ex.map(_koy, ((i, b, {k: yer / "veri" / "p" / (k + ".bin") for k in ortak & set(icinde[i])}, yer / "veri" / "d") for i, b in ara.items()), chunksize=16))
    for i in sira:
        if i not in adlar:
            continue
        code, s, a, p = i
        x, da, dp = bilgi[i]
        f = dizin.setdefault(code, {"ilk": [], "b": {}, "v": {}})
        if not p:
            if x not in f["ilk"]:
                f["ilk"].append(x)
            ilk[code, s, a] = x
            f["b"][f"{s}|{ad_degis(a).lower()}"] = [adlar[i], f["ilk"].index(x)]
            # Sunucu sözleri denetime çevirip a'yı boşalttıysa panel ekranı artık denetimle ister
            if a and da is not None and da != a and (code, s, da) in ilk:
                k = anahtar(dict(ilk[code, s, da], **dict(x, **dp)), ilk[code, s, da])
                if k:
                    f["v"].setdefault(f"{s}|{ad_degis(da).lower()}", {}).setdefault(k, adlar[i])
        elif (code, s, a) in ilk:
            k = anahtar(dict(p), ilk[code, s, a])
            if k:
                f["v"].setdefault(f"{s}|{ad_degis(a).lower()}", {})[k] = adlar[i]
    for (kod, a), b in TAKMA.items():                      # ilk açılışı Türkiye verisi isteyen ekran, ABD'nin hazır haliyle açılır
        f = dizin.get(kod, {"b": {}, "v": {}})
        for h in ("b", "v"):
            if "|" + b.lower() in f[h]:
                f[h]["|" + a] = f[h]["|" + b.lower()]
    for k, f in dizin.items():
        (yer / "veri" / (k + ".bin")).write_bytes(sik(f))
    b = v["boot"]
    b["status"].update(jobs=[], bad=[], notice=[], ready=True)
    b["settings"]["zone"].update(dilim=SAAT, son=4102444800)          # tarayıcının dilimi sorulmaz: saatler New York'un
    for x in b["fns"]:
        x["ex"] = ad_degis(x.get("ex") or "")
    v["ekran"] = sorted(dizin)
    v["boot"], v["ribbon"] = dict(g.temiz(b, True), ws=None), g.temiz(v["ribbon"], True)
    (yer / "veri" / "boot.bin").write_bytes(sik(v))
    echo(f"yazılan: {len(list((yer / 'veri' / 'd').iterdir()))} dosya, {len(list((yer / 'veri' / 'p').iterdir()))} ortak parça, {len(dizin)} ekran türü")


# -- web/ --

_KOKLU = re.compile(r"""(["'`(=])/(js/|css/|fonts/|vendor/|icon\.svg|manifest\.webmanifest|dil\.js|\?yazdir=)""")


def goreli(s: str, derin: int, modul: bool = False) -> str:
    """Kökten başlayan adresler dosyanın bulunduğu yere göre yazılır: site bir alt klasörde durur. /api/ kalır, onu demo.js karşılar."""
    on = "../" * derin or "./"
    return _KOKLU.sub(lambda m: m[1] + ("./" if m[2][0] == "?" else on) + m[2], s)


def kabuk(yer: Path, sayfa: str, sozluk: bytes, an: float) -> None:
    """web/ ne varsa kopyalanır; giriş sayfası (ev ağı anahtarı) dışında"""
    for f in sorted((KOK / "web").rglob("*")):
        r = f.relative_to(KOK / "web")
        if not f.is_file() or f.name.startswith(".") or r.name in ("giris.html", "giris.js", "index.html"):
            continue
        h = yer / r
        h.parent.mkdir(parents=True, exist_ok=True)
        if f.suffix in (".js", ".css") and r.parts[0] != "vendor":
            h.write_text(goreli(f.read_text(encoding="utf-8"), len(r.parts) - 1), encoding="utf-8")
        elif f.suffix == ".webmanifest":
            m = json.loads(f.read_text(encoding="utf-8"))
            m.update(start_url="./", scope="./", icons=[dict(i, src=i["src"].lstrip("/")) for i in m.get("icons", [])])
            m.pop("id", None)
            h.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        else:
            shutil.copyfile(f, h)
    (yer / "dil.js").write_text(ad_degis(sozluk.decode("utf-8")), encoding="utf-8")
    kac = lambda x: x.replace("&", "&amp;").replace('"', "&quot;")
    ust = "\n".join([f'<meta name="description" content="{kac(OZET)}">', f'<link rel="canonical" href="{SITE}">',
                     *(f'<meta property="og:{k}" content="{kac(x)}">' for k, x in (("type", "website"), ("title", BASLIK), ("description", OZET), ("url", SITE), ("image", SITE + "og.png"), ("image:width", "1200"), ("image:height", "630"))),
                     '<meta name="twitter:card" content="summary_large_image">', '<link rel="stylesheet" href="./css/demo.css">',
                     f"<script>window.BT_DEMO={json.dumps({'an': round(an * 1000), 'depo': DEPO})}</script>", '<script src="./js/core/demo.js"></script>'])
    s = re.sub(r"<title>.*?</title>", f"<title>{BASLIK}</title>", goreli(sayfa, 0))
    s = s.replace("</head>", ust + "\n</head>", 1)
    s = s.replace("</body>", f'<div id="demo" role="note"><span>Demo with invented companies and prices<i>, because most data sites do not allow their prices to be republished</i>.</span> <a href="{DEPO}#start-in-three-steps" target="_blank" rel="noopener">Get the real one, free<i>: about 5 minutes, step by step in the README</i></a></div>\n</body>', 1)
    (yer / "index.html").write_text(s, encoding="utf-8")
    (yer / ".nojekyll").write_text("", encoding="utf-8")


def og(yer: Path, echo=print) -> None:
    """Paylaşım görüntüsü depoda durur (docs/og.png); ekran değişince --og ile yenilenir"""
    eski = KOK / "docs" / "og.png"
    if eski.is_file():
        shutil.copyfile(eski, yer / "og.png")
    else:
        echo("docs/og.png yok: paylaşım görüntüsü konmadı (python3 -m bt.arac.demo --og <site klasörü>)")


def og_cek(site: Path) -> int:
    """Hazır siteden 1200x630 görüntü. Yalnız geliştirenin bilgisayarında: Playwright ister, sitenin kendisi istemez."""
    import functools
    import http.server
    from playwright.sync_api import sync_playwright

    class Sessiz(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Sessiz, directory=str(site)))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        t = p.chromium.launch()
        w = t.new_page(viewport={"width": 1200, "height": 630})
        w.add_init_script("localStorage.setItem('oft.demo.tur','1')")
        w.goto(f"http://127.0.0.1:{s.server_port}/")
        w.wait_for_function("()=>window.bt?.ws?.active?.doc&&!document.querySelector('.busy')")
        w.evaluate("()=>document.fonts.ready")
        w.wait_for_timeout(800)
        w.screenshot(path=str(KOK / "docs" / "og.png"))
        t.close()
    s.shutdown()
    shutil.copyfile(KOK / "docs" / "og.png", site / "og.png")
    return 0


def main(argv: List[str]) -> int:
    if len(argv) == 2 and argv[0] == "--og":
        return og_cek(Path(argv[1]).resolve())
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__)
        return 2
    yer = Path(argv[0]).resolve()
    if yer.exists() and any(yer.iterdir()) and not (yer / ".nojekyll").is_file():
        print(f"{yer} boş değil ve eski bir çıktı da değil; başka bir klasör ver", file=sys.stderr)
        return 1
    return kur(yer)


def soyle(s: str) -> None:
    print(s, flush=True)


def kur(yer: Path, dar: bool = False, echo=soyle) -> int:
    t = time.time()
    with tempfile.TemporaryDirectory(prefix="oft-demo-") as gecici:
        ana = Path(gecici).resolve() / "bt-test-0"          # adı test klasörü gibi: bt/core/paths.py unittest yüklüyken başkasına yazmaz
        ana.mkdir()
        subprocess.run([sys.executable, "-W", "ignore", "-m", "bt.arac.ornek_abd"], cwd=str(KOK), env=ortam(ana), check=True, stdout=subprocess.DEVNULL)
        echo(f"örnek depo: {time.time() - t:.0f} sn")
        os.environ.update(ortam(ana))                       # bu sürecin okuduğu ekran kütüğü de örnek klasörden: gerçek data/ hiç açılmaz
        ss: List[Sunucu] = []
        try:
            for k in range(1 if dar else SUNUCU):
                v = ana.parent / f"bt-test-{k + 1}"
                shutil.copytree(ana, v)
                ss.append(Sunucu(v))
            [s.bekle() for s in ss]
            for s in ss:
                s.al("/api/do/saat", {"ad": SAAT, "g": cizelge()})
            temiz = Temiz([str(ana.parent / f"bt-test-{k}") for k in range(SUNUCU + 1)] + [str(KOK), str(Path.home())])
            g, v = topla(ss, temiz, ana, dar, echo)
            sayfa, sozluk = ss[0].al("/").decode("utf-8"), ss[0].al("/dil.js")
        finally:
            [s.kapat() for s in ss]
    if yer.exists():
        shutil.rmtree(yer)
    yer.mkdir(parents=True)
    yaz(g, v, yer, echo)
    kabuk(yer, sayfa, sozluk, v["boot"]["status"]["now"])
    og(yer, echo)
    n = [f.stat().st_size for f in yer.rglob("*") if f.is_file()]
    echo(f"{yer}: {len(n)} dosya, {sum(n) / 1e6:.1f} MB, {time.time() - t:.0f} sn")
    for x in g.hata[:20]:
        echo("!! " + x)
    eksik = {"TOP", "DES", "GP", "FA", "MOST"} - set(v["ekran"])
    if eksik:
        echo(f"Ana ekranlar kaydedilemedi: {eksik}")
    return 1 if eksik else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Enstrüman kaydı: sembol çözümleme ve arama. Kimlik biçimi TÜR:KOD (EQ:THYAO)."""
from __future__ import annotations

import csv
import difflib
import json
import re
import threading
import time
import unicodedata
from bisect import bisect_right
from operator import itemgetter
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import paths, tr
from ..core.db import mdb
from ..core.errors import NoData, UserError
from . import borsa

KINDS = {"EQ": "Hisse", "IDX": "BIST endeksi", "FX": "Döviz", "W": "Endeks", "CMD": "Emtia", "RT": "Faiz", "CRY": "Kripto", "ETF": "Borsa fonu", "FON": "Fon", "US": "ABD", "INT": "Dünya hissesi",
         "FUT": "Vadeli", "OPT": "Opsiyon", "BOND": "Tahvil", "EUB": "Eurobond", "MAC": "Seri"}
RANK = {k: i for i, k in enumerate(KINDS)}
CEVRILEN = ("IDX", "FX", "W", "CMD", "RT", "CRY", "MAC")          # adı programın kendi sözü olan türler; şirket ve fon adı çevrilmez
WORLD = ("W", "FX", "CMD", "RT", "CRY", "US", "INT")
STOCKS, FOREIGN = ("EQ", "US", "INT"), ("US", "INT")
FUNDS = ("ABD fonu", "ETF", "ABD sektörleri", "Dünya fonu")          # yabancı türlerde hisse değil borsa fonu olanların grupları (etf.ABD ve etf.GRP)
NOTES = "ABD borsa tahvili"                                          # şirketin borsada yazılan tahvili; adı şirketinkiyle başlar
ALIAS = {"DOLAR": "FX:USDTRY", "EURO": "FX:EURTRY", "AVRO": "FX:EURTRY", "STERLIN": "FX:GBPTRY", "USD": "FX:USDTRY", "EUR": "FX:EURTRY", "GBP": "FX:GBPTRY", "ALTIN": "CMD:GRAMALTIN", "GRAM": "CMD:GRAMALTIN", "ONS": "CMD:XAUUSD",
         "GUMUS": "CMD:XAGUSD", "PETROL": "CMD:BRENT", "BIST": "IDX:XU100", "BIST100": "IDX:XU100", "BIST30": "IDX:XU030", "BITCOIN": "CRY:BTCUSD", "BTC": "CRY:BTCUSD",
         "ETH": "CRY:ETHUSD", "ALTINS1": "ETF:ALTIN", "THY": "EQ:THYAO", "FORD": "EQ:FROTO", "KOC": "EQ:KCHOL", "BIM": "EQ:BIMAS", "SABANCI": "EQ:SAHOL", "TLREF": "MAC:TLREF", "ENFLASYON": "MAC:TUFE", "TUFE": "MAC:TUFE", "SP500": "W:SPX", "NASDAQ": "W:NDX",
         "GOOGLE": "US:GOOGL", "FACEBOOK": "US:META", "JPMORGAN": "US:JPM", "TSMC": "INT:2330.TW", "ARAMCO": "INT:2222.SR", "BAKIR": "CMD:HG1", "ETHEREUM": "CRY:ETHUSD", "SHANGHAI": "W:SHCOMP",
         "GENERAL ELECTRIC": "US:GE", "P&G": "US:PG", "J&J": "US:JNJ", "VW": "INT:VOW3.DE", "TOTAL": "INT:TTE.PA", "S&P": "W:SPX", "MSCI WORLD": "US:URTH", "EMERGING MARKETS": "US:EEM"}          # adında geçmeyen yaygın adlar
# İngilizce Bloomberg alışkanlığı: "THYAO TI Equity", "AAPL US"
SUFFIX = {"TI": "EQ", "IS": "EQ", "US": "US", "FON": "FON", "CURNCY": "FX", "INDEX": None, "EQUITY": None, "COMDTY": None, "HISSE": "EQ"}

# Sektör, endeks üyeliğinden çıkarılır: endeks → sektör adı
SECTORS = {"XBANK": "Bankacılık", "XHOLD": "Holding ve yatırım", "XGMYO": "Gayrimenkul YO", "XSGRT": "Sigorta", "XFINK": "Finansal kiralama ve faktoring", "XAKUR": "Aracı kurum",
           "XYORT": "Menkul kıymet YO", "XGIDA": "Gıda ve içecek", "XTEKS": "Tekstil ve deri", "XKAGT": "Orman, kağıt ve basım", "XKMYA": "Kimya, petrol ve plastik",
           "XTAST": "Taş ve toprak", "XMANA": "Metal ana", "XMESY": "Metal eşya ve makine", "XMADN": "Madencilik", "XELKT": "Elektrik", "XINSA": "İnşaat", "XTCRT": "Ticaret",
           "XTRZM": "Turizm", "XULAS": "Ulaştırma", "XILTM": "İletişim", "XBLSM": "Bilişim", "XSPOR": "Spor"}
# Hiçbir alt sektör endeksine girmeyenler: genel endeksten kalanlar. Adı endeksle karışmasın diye “Diğer” ile başlar.
GROUPS = {"XUMAL": "Diğer mali", "XUTEK": "Teknoloji", "XUSIN": "Diğer sınai", "XUHIZ": "Diğer hizmet"}

_cache: Dict[str, dict] = {}
_ver = 0                                # kayıt her değiştiğinde artar; arama dizini buna bakar
_firms: Dict[str, List[str]] = {}       # KAP şirket kimliği → borsadaki pay grupları
_lock = threading.Lock()


def _row(r: Optional[dict]) -> Optional[dict]:
    if r and isinstance(r.get("meta"), str):
        r["meta"] = json.loads(r["meta"]) if r["meta"] else {}
    elif r and r.get("meta") is None:
        r["meta"] = {}
    return r


def sector_index(sector: Optional[str], group: bool = True) -> Optional[str]:
    """Sektörün borsa endeksi; depoda yoksa None. group: “Diğer mali” gibi artık gruplar için genel endeks de olur."""
    c = next((k for q in ((SECTORS, GROUPS) if group else (SECTORS,)) for k, v in q.items() if v == sector), None)
    return c if c and get("IDX:" + c) else None


def clear() -> None:
    global _firms, _ver
    with _lock:
        _cache.clear()
        _firms = {}
        _ver += 1


def classes(code: str) -> List[str]:
    """Aynı şirketin borsadaki pay grupları, sermayesi büyük olan önce: ISCTR, ISBTR, ISATR."""
    global _firms
    oid = ((get("EQ:" + code) or {}).get("meta") or {}).get("oid")
    if not oid:
        return [code]
    if not _firms:
        g: Dict[str, List[str]] = {}
        for c, m in mdb.tuples("SELECT code,meta FROM inst WHERE kind='EQ' AND active=1 AND meta LIKE '%\"oid\"%' ORDER BY code"):
            g.setdefault(json.loads(m)["oid"], []).append(c)
        _firms = g
    cs = _firms.get(oid) or []
    cs = cs if code in cs else cs + [code]
    if len(cs) < 2:
        return cs
    cap = dict(mdb.tuples("SELECT sym,json_extract(extra,'$.capital') FROM quotes WHERE sym IN (%s)" % ",".join("?" * len(cs)), *["EQ:" + c for c in cs]))
    return sorted(cs, key=lambda c: (-(cap.get("EQ:" + c) or 0), c))


def main_class(code: str) -> str:
    """Mali tablosu okunan pay grubu. Şirket tek paylıysa kodun kendisi."""
    return classes(code)[0]


def get(sym: str) -> Optional[dict]:
    r = _cache.get(sym)
    if r is None:
        r = _row(mdb.row("SELECT * FROM inst WHERE sym=?", sym))
        if r:
            with _lock:
                _cache[sym] = r
    return r


def need(sym: str) -> dict:
    r = get(sym)
    if r is None:
        raise UserError(f"{sym} tanınmıyor", 404)
    return r


def iid(sym: str) -> Optional[int]:
    r = get(sym)
    return r["id"] if r else None


def ensure(kind: str, code: str, name: str = "", **kw) -> dict:
    """Kayıt yoksa oluşturur."""
    sym = f"{kind}:{code}"
    r = get(sym)
    if r is None:
        upsert([dict(kind=kind, code=code, name=name, **kw)])
        r = get(sym)
    return r


def upsert(rows: List[dict]) -> int:
    """Var olan alanı boş değerle ezmez."""
    out = []
    for x in rows:
        nm = x.get("name") or ""
        out.append((f"{x['kind']}:{x['code']}", x["kind"], x["code"], nm or None, x.get("ccy"), x.get("grp"), x.get("sector"), x.get("isin"), x.get("first_d"), x.get("last_d"),
                    1 if x.get("active", True) else 0, json.dumps(x["meta"], ensure_ascii=False) if x.get("meta") else None, tr.fold(f"{x['code']} {nm} {x.get('alt') or ''}") if nm else None))
    n = mdb.many("""INSERT INTO inst(sym,kind,code,name,ccy,grp,sector,isin,first_d,last_d,active,meta,fold) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(sym) DO UPDATE SET name=COALESCE(excluded.name,name), ccy=COALESCE(excluded.ccy,ccy), grp=COALESCE(excluded.grp,grp), sector=COALESCE(excluded.sector,sector),
        isin=COALESCE(excluded.isin,isin), first_d=MIN(COALESCE(first_d,excluded.first_d),COALESCE(excluded.first_d,first_d)), last_d=MAX(COALESCE(last_d,excluded.last_d),COALESCE(excluded.last_d,last_d)),
        active=excluded.active, meta=COALESCE(excluded.meta,meta), fold=COALESCE(excluded.fold,fold)""", out)
    clear()
    return n


# --- hisse adları --------------------------------------------------------------------------------------------------
_UNVAN = re.compile(r"(?:^|[\s.,])(?:A\.\s?[ŞS]\.?|AŞ\.?|T\.A\.Ş\.?)$")
_HARF = {"cç", "gğ", "oö", "sş", "uü", "ıi"}         # kaynağın yanlış yazdığı harf + doğrusu


def _by_hand() -> Dict[str, str]:
    with open(paths.CONFIG / "adlar.csv", encoding="utf-8") as f:
        return dict(r[:2] for r in csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";"))


def tidy(name: str, title: str = "") -> str:
    """Kaynağın kısa adını düzeltir: sondaki “A.Ş.” atılır, eksik Türkçe harfler KAP'taki resmî unvandan tamamlanır
    (Bastas Baskent Cımento → Baştaş Başkent Çimento). Unvanda da ASCII yazılmış ya da İngilizce sözcüğe dokunulmaz."""
    s = _UNVAN.sub("", " ".join(name.split())).rstrip(" ,")
    by = {tr.fold(t): t for t in re.findall(r"[^\W\d_]+", title)}

    def fix(m):
        x = m.group(0)
        t = by.get(tr.fold(x))
        if not t or len(t) != len(x):
            return x
        if len(t) <= 4 and t.isupper() and not re.search(r"[AEIİOÖUÜ]", t):          # sesli harfi olmayan kısaltma: CVK
            return t
        ys = [b if a + b in _HARF else a for a, b in zip(tr.lower(x), tr.lower(t))]
        return "".join(tr.upper(y) if a.isupper() else y for a, y in zip(x, ys))
    return re.sub(r"[^\W\d_]+", fix, s)


# Bülten borsa fonlarının adını Türkçe harfsiz ve kısaltarak yazar (Zıraat Portfoy Bıst Lıkıt Banka HY Byf)
_FON = {tr.fold(k): v for k, v in (x.split("=") for x in """portfoy=Portföy py=Portföy p=Portföy ziraat=Ziraat is=İş qnb=QNB aktif=Aktif abd=ABD bist=BIST tlref=TLREF tlrefk=TLREFK gyo=GYO gsyf=GSYF gmyf=GMYF gms=Gayrimenkul|sertifikası
    byf= hsy=Hisse hy=Hisse end=Endeks endeksi=Endeksi likit=Likit disi=Dışı kira=Kira ser=Sertifikası kat=Katılım sertifikasi=Sertifikası gumus=Gümüş temettu=Temettü dukkan=Dükkan nesil=Nesil y=Yeni tek=Teknoloji teknoloji=Teknoloji
    iletisim=İletişim birinci=Birinci ikinci=İkinci dorduncu=Dördüncü qinvest=Qinvest medila=Medila mobilite=Mobilite enerji=Enerji temiz=Temiz risk=Risk esit=Eşit surd=Sürdürülebilirlik kaldiracli=Kaldıraçlı deger=Değer temali=Temalı
    odeyen=Ödeyen dolari=Doları gayrimenkul=Gayrimenkul ea=Eşit|Ağırlıklı pie=Pie katilim=Katılım altin=Altın payi=Payı kar=Kâr ak=Ak artinvest=Artinvest climatetech=Climatetech solaris=Solaris suninvest=Suninvest""".split())}
_SERTIFIKA = {"IYF": "İnfo Yatırım", "IYM": "İş Yatırım", "AKM": "Ak Yatırım"}


def tidy_fund(name: str) -> str:
    """Borsa fonunun bültendeki adı → okunur ad: Ziraat Portföy BIST Likit Banka Hisse"""
    m = re.match(r"(IYF|IYM|AKM)(ALT|GMS)SPT", name)              # aracı kurum sertifikasının adı kodlardan ibaret: IYFALTSPTXTRCINFM00011NAI
    if m:
        return f"{_SERTIFIKA[m.group(1)]} {'Altın' if m.group(2) == 'ALT' else 'Gümüş'} Sertifikası"
    s = re.sub(r"\bB\. K\.", "B.K.", re.sub(r"\((?:tl|TL)\)", " ", name))
    s = re.sub(r"[^\W\d_]+\.?", lambda m: _FON.get(tr.fold(m.group(0).rstrip(".")), m.group(0)) if m.group(0) not in ("B.", "K.") else m.group(0), s)
    s = " ".join(s.replace("|", " ").split())
    return tr.harmony(re.sub(r"\bBIST(?=\d)", "BIST ", s))


def name_stocks(raw: Optional[Dict[str, str]] = None) -> int:
    """Hisse ve borsa fonlarının ekranda görünen adını ve arama metnini yazar. raw: kod → kaynağın kısa adı; verilmeyende eldeki ad gözden geçirilir."""
    raw, hand, out = raw or {}, _by_hand(), []
    for i, kind, code, old, fold, meta in mdb.tuples("SELECT id,kind,code,name,fold,meta FROM inst WHERE kind IN ('EQ','ETF')"):
        t = (json.loads(meta) if meta else {}).get("title") or ""
        nm = hand.get(code) or tidy(raw.get(code) or old or "", t) if kind == "EQ" else tidy_fund(old or "")
        f = tr.fold(f"{code} {nm} {t}")
        if nm and (nm != old or f != fold):
            out.append((nm, f, i))
    if out:
        mdb.many("UPDATE inst SET name=?, fold=? WHERE id=?", out)
        clear()
    return len(out)


def load_world() -> int:
    """config/dunya.csv → enstrüman kaydı. Dosyadan silinen satır pasif olur."""
    rows, seen = [], set()
    with open(paths.CONFIG / "dunya.csv", encoding="utf-8") as f:
        for i, r in enumerate(csv.reader((ln for ln in f if ln.strip() and not ln.startswith("#")), delimiter=";")):
            if len(r) < 7 or r[2] not in WORLD:
                raise ValueError(f"config/dunya.csv satırı okunamadı: {r}")
            r += [""] * (9 - len(r))
            rows.append({"kind": r[2], "code": r[0], "name": r[1], "alt": r[1].replace("Avro", "Euro") if "Avro/" in r[1] else "", "grp": r[3], "ccy": r[5], "meta": dict({"src": r[4], "dec": int(r[6]), "fb": r[7], "ord": i}, **({"tr": 1} if r[8] == "T" else {}))})
            seen.add(f"{r[2]}:{r[0]}")
    upsert(rows)
    old = [s for s, m in mdb.tuples("SELECT sym,meta FROM inst WHERE active=1 AND kind IN ('W','FX','CMD','RT','CRY','US')") if s not in seen and m and '"ord"' in m]
    mdb.many("UPDATE inst SET active=0 WHERE sym=?", [(s,) for s in old])
    clear()
    return len(rows)


def world(*kinds: str, grp: str = "") -> List[dict]:
    rs = [_row(r) for r in mdb.rows(f"SELECT * FROM inst WHERE active=1 AND kind IN ({','.join('?' * len(kinds))}) AND meta LIKE '%\"ord\"%'", *kinds)]
    return sorted((r for r in rs if not grp or r["grp"] == grp), key=lambda r: r["meta"].get("ord", 999))


def gross(sym: str) -> bool:
    """Endeks dağıtılan temettüyü de sayıyor mu (DAX, Bovespa gibi)?"""
    return bool(((get(sym) or {}).get("meta") or {}).get("tr"))


def equities(active: bool = True) -> List[dict]:
    return [_row(r) for r in mdb.rows("SELECT * FROM inst WHERE kind='EQ' AND active>=? ORDER BY code", 1 if active else 0)]


def _norm(t: str) -> str:
    return tr.upper(t.strip()).replace("İ", "I").replace("Ş", "S").replace("Ğ", "G").replace("Ü", "U").replace("Ö", "O").replace("Ç", "C")


_KURUM = re.compile(r"^([A-Z0-9]{3,6})(?:\.(?:E|IS|F|S1)| E)$")
_HANE = {"HK": 4, "KL": 4, "KS": 6, "KQ": 6, "SS": 6, "SZ": 6}              # sayısal kodun hane sayısı; baştaki sıfırlar çoğu yerde yazılmaz: 700.HK
_TUR = ",".join("?" * len(KINDS))


def find(text: str) -> Optional[dict]:
    """Tam eşleşme: 'EQ:THYAO', 'thyao', 'AAPL US', 'THYAO TI Equity', 'dolar'"""
    t = (text or "").strip()
    if not t:
        return None
    if ":" in t:
        k, c = t.split(":", 1)
        return get(f"{k.upper()}:{c}") or get(f"{k.upper()}:{_norm(c)}")
    w = _norm(t).split()
    if len(w) > 1:
        r = _bloomberg(w)
        if r:
            return r
    want = None
    while len(w) > 1 and w[-1] in SUFFIX:
        want = SUFFIX[w.pop()] or want
    code = " ".join(w)
    if want:
        return get(f"{want}:{code}")
    m = _KURUM.match(code)                                        # aracı kurum ekranındaki yazım: THYAO.E, ZGOLD.F, ALTIN.S1
    if m:
        r = get("EQ:" + m.group(1)) or get("ETF:" + m.group(1))
        if r:
            return r
    r = get(_takma(code)) if code in ALIAS else None
    if r:
        return r
    rs = [_row(r) for r in mdb.rows(f"SELECT * FROM inst WHERE kind IN ({_TUR}) AND code=? ORDER BY active DESC", *KINDS, code)]          # tür yazılınca dizinden okunur
    if rs:
        from . import ev
        return ev.kendi(rs) or min(rs, key=lambda r: (not r["active"], RANK.get(r["kind"], 99)))
    m = re.match(r"^(\d{1,5})\.([A-Z]{2})$", code)
    if m and m.group(2) in _HANE:
        return get(f"INT:{m.group(1).zfill(_HANE[m.group(2)])}.{m.group(2)}")
    if re.match(r"^[A-Z]{1,5}[/-][A-Z]$", code):                  # BRK/B, BRK-B
        return get("US:" + re.sub(r"[/-]", ".", code))
    from . import uyelik
    ix = uyelik.named(code)                                       # NIKKEI, HANG SENG, S&P 500, EURO STOXX 50
    return get(ix.w) if ix and ix.w else None


def _takma(code: str) -> str:
    """Takma adın sembolü. “ford” yalnız Türkiye'de Ford Otosan'dır."""
    from . import ev
    return "" if code == "FORD" and not ev.ev().bist else ALIAS.get(code, "")


def _bloomberg(w: List[str]) -> Optional[dict]:
    """“SAP GY Equity”, “700 HK”, “7203 JP”: Bloomberg'in ülke koduyla yazılan yabancı hisse."""
    w = w[:-1] if w[-1] == "EQUITY" else w
    m = borsa.by_bloomberg(w[-1]) if len(w) == 2 and re.match(r"^[A-Z0-9]+(?:[./\-][A-Z0-9]{0,3})?$", w[0]) else None
    if not m or m == "TR":
        return None
    if m == "US":
        return get("US:" + w[0].replace("/", ".").replace("-", "."))
    base = w[0].replace("/", "-").replace(".", "-").strip("-")
    if m == "HK":
        base = base.zfill(4)
    ex = [base] + ([re.sub(r"^([A-Z]+)([A-E])$", r"\1-\2", base)] if m in ("SE", "DK") else [])              # VOLVB SS → VOLV-B
    return next((r for r in (get(f"INT:{x}.{s}") for x in ex for s in borsa.need(m).yahoo) if r), None)


def discover(text: str) -> Optional[dict]:
    """Listede olmayan ABD ya da dünya kodu: kotasyon veriyorsa kaydedilir."""
    from ..core.errors import FetchError
    from ..sources import cnbc
    w = _norm(text).split()
    if len(w) == 1 and (m := re.match(r"^([A-Z0-9]+(?:-[A-Z0-9]{1,3})?)\.([A-Z]{1,3})$", w[0])) and borsa.by_suffix(m.group(2)) not in (None, "TR"):
        from . import yurtdisi
        return yurtdisi.discover(w[0], borsa.need(borsa.by_suffix(m.group(2)) or ""))
    if not w or len(w) > 2 or (len(w) == 2 and w[1] != "US") or not re.match(r"^[A-Z]{1,5}(\.[A-Z])?$", w[0]):
        return None
    try:
        q = [x for x in cnbc.quotes([w[0]]) if x["ccy"] == "USD"]
    except FetchError:
        return None
    return ensure("US", w[0], q[0]["name"], ccy="USD", grp="ABD") if q else None


def resolve(text: str, kinds: Optional[tuple] = None) -> dict:
    r = find(text)
    if r is None and (not kinds or "US" in kinds or "INT" in kinds):
        r = discover(text)
    if r and kinds and r["kind"] not in kinds:
        for k in kinds:                       # aynı kod başka türde olabilir (AFT: fon ve ABD hissesi)
            x = get(f"{k}:{r['code']}")
            if x:
                return x
        raise UserError(f"{r['code']} bu ekranda açılamıyor: {kind_name(r)}. Ekran şunlarla çalışır: {', '.join(kind_names(kinds))}.")
    if r is None:
        if listesiz(text):
            raise NoData(*listesiz(text))
        s = list(dict.fromkeys(x["code"] for x in search(text, 6, kinds)))[:4] or [x.split(":", 1)[1] for x in near(text, kinds)]
        raise UserError(f"“{text}” bulunamadı", 404, "Şunlar olabilir: " + ", ".join(s) if s else "Kodu ya da adı yaz; HELP komutu örnekleri gösterir.")
    return r


def listesiz(text: str = "") -> Tuple[str, ...]:
    """Sembolün aranacağı liste daha inmemişse ileti ve ipucu; inmişse boş. Yeni kurulumun ilk dakikasında “böyle bir sembol yok” demek yanlıştır."""
    k = text.partition(":")[0]
    if k in FOREIGN:                                         # programla gelen birkaç fon liste sayılmaz
        var = mdb.val("SELECT 1 FROM kv WHERE k='dizin'") or mdb.val("SELECT COUNT(*) FROM inst WHERE kind=?", k) > 500
    else:
        var = mdb.val("SELECT 1 FROM inst WHERE kind=? LIMIT 1", k if k in KINDS else "EQ")
    if var:
        return ()
    return f"“{tr.shorten(text, 40)}” daha açılamıyor: sembol listesi inmedi", "İlk açılışta birkaç dakika içinde iner; gelince ekran kendiliğinden açılır."


def near(text: str, kinds: Optional[tuple] = None, n: int = 4) -> List[str]:
    """Yazım yanlışına en yakın semboller: TYHAO → EQ:THYAO, garnti → EQ:GARAN, bitcon → CRY:BTCUSD. Aynı sözcüğü taşıyan adlardan çok işlem göreni öne geçer."""
    c: Dict[str, str] = {}
    for sym, code, name, _ in mdb.tuples("SELECT i.sym,i.code,i.name,json_extract(s.data,'$.val20') w FROM inst i LEFT JOIN snap s ON s.code=i.code AND i.kind='EQ' AND s.d=(SELECT MAX(d) FROM snap) "
                                         "WHERE i.active=1 AND (i.kind IN ('EQ','ETF','IDX') OR i.meta LIKE '%\"ord\"%') ORDER BY i.kind<>'EQ', w DESC"):
        if kinds and sym.split(":")[0] not in kinds:
            continue
        c.setdefault(tr.fold(code), sym)
        if not sym.startswith(("ETF", "IDX")):
            f = tr.fold(name or "")
            for w in [f] + [x for x in f.split() if len(x) > 3]:
                c.setdefault(w, sym)
    for k, sym in ALIAS.items():
        if not kinds or sym.split(":")[0] in kinds:
            c[tr.fold(k)] = sym
    if not kinds or set(kinds) & set(FOREIGN):                    # yabancıda yalnız büyük şirketler: 45 bin adın içinde her yazım bir şeye benzer
        ix, first = _index(), tr.fold(text)[:1]                   # ilk harf nadiren yanlış yazılır
        for i in range(bisect_right(ix.start, ix.cut) - 1, len(ix.row)):
            if ix.row[i][3] < 5 or not ix.row[i][2]:
                break
            if not kinds or ix.row[i][1] in kinds:
                code, _, name = ix.text[ix.start[i] + 1:ix.text.index("\n", ix.start[i] + 1)].partition("\t")
                for w in (code, name.split(" ")[0]):
                    if len(w) > 3 and w[0] == first:
                        c.setdefault(w, str(ix.row[i][0]))
    hit = [c[x] for x in difflib.get_close_matches(plain(tr.fold(text)), c, n + 4, 0.75)]
    return list(dict.fromkeys(x if ":" in x else (_by_id(int(x)) or {}).get("sym", "") for x in hit))[:n]


def dropped(text: str) -> List[str]:
    """Adının bir harfi eksik yazılmış şirketler, yabancıda yalnız büyükler: aple → US:AAPL, nvida → US:NVDA. Yazılan başka bir şirketin gerçek kodu ya da adının parçası da olabilir."""
    f, ix, out = plain(tr.fold(text)), _index(), []
    if len(f) < 4 or not f.isalpha():
        return []
    for i, (_, kind, act, sz, _, _) in enumerate(ix.row):
        if kind in FOREIGN and (sz < 5 or not act):          # sıra büyükten küçüğe, işlem görmeyenler en sonda
            break
        if act and (kind == "EQ" or kind in FOREIGN):
            a = ix.text.index("\t", ix.start[i] + 1) + 1
            w = ix.text[a:a + len(f) + 2]
            if w[:1] == f[0] and w[-1:] in " \n" and any(w[:j] + w[j + 1:-1] == f for j in range(1, len(f))):
                out.append(i)
                if len(out) == 2:
                    break
    return [r["sym"] for r in (_by_id(ix.row[i][0]) for i in out) if r]


# --- arama dizini ---------------------------------------------------------------------------------------------------
class _Index(NamedTuple):
    path: str
    sig: tuple
    at: float
    text: str                 # her satır: \n + kod + \t + ad; iki bölüm, önce yerli türler
    start: List[int]          # satırların başladığı yer
    row: List[tuple]          # (id, tür, etkin, büyüklük, asıl kayıt mı, fon mu)
    cut: int                  # yabancı hisselerin başladığı yer
    memo: Dict[Tuple[str, str], Dict[int, float]]          # aynı söz bir öneri listesinde birkaç kez aranır
    dil: str                  # adların hangi dildeki karşılığı da eklendi


_ix: Optional[_Index] = None
_ixver = -1
_ixl = threading.Lock()
_SZ = re.compile(r'"sz": (\d)')
_OZEL = (("ø", "o"), ("æ", "ae"), ("œ", "oe"), ("ß", "ss"), ("ł", "l"), ("đ", "d"), ("ð", "d"), ("þ", "th"), ("’", "'"))


def plain(s: str) -> str:
    """Aksanlar da önemsizdir: hermes → Hermès, nestle → Nestlé"""
    if s.isascii():
        return s
    s = re.sub("[\u0300-\u036f]+", "", unicodedata.normalize("NFKD", s))
    for a, b in _OZEL:
        s = s.replace(a, b)
    return s


def _words(s: str) -> str:
    """Adın aranan hali: kesme işareti düşer, öteki noktalama boşluk sayılır (Coca-Cola → coca cola, L'Oréal → loreal). Satır satır ad da verilebilir."""
    s = re.sub(r"[^\w\n ]+", " ", s.replace("'", ""))
    return re.sub(r" *\n *", "\n", re.sub(r" {2,}", " ", s)).strip(" ")


def _index() -> _Index:
    """Bütün kodların ve adların bellekteki hali. 48 bin satırı her tuşta depoda taramak yavaştır; burada bir arama birkaç milisaniyedir.
    Kayıt değişince (clear) yeniden kurulur; değişen yalnız fiyatsa eldeki dizin geçerli kalır."""
    global _ix, _ixver
    from .. import dil
    p, lg = str(mdb.path), dil.secili()
    x = _ix
    if x and x.path == p and _ixver == _ver and x.dil == lg:
        return x
    with _ixl:
        x, ver = _ix, _ver
        if x and x.path == p and _ixver == ver and x.dil == lg:
            return x
        sig = (*mdb.tuples("SELECT COUNT(*),SUM(active),MAX(id),SUM(LENGTH(fold)) FROM inst")[0], mdb.val("SELECT MAX(d) FROM snap"))
        if x and x.path == p and x.sig == sig and x.dil == lg and time.time() - x.at < 6 * 3600:
            _ixver = ver
            return x
        from . import wfin
        vol = dict(mdb.tuples("SELECT code,json_extract(data,'$.val20') FROM snap"))
        q, big = [], {}
        ad = {i: tr.fold(dil.t(n, lg)) for i, n in mdb.tuples(f"SELECT id,name FROM inst WHERE name IS NOT NULL AND kind IN ({','.join('?' * len(CEVRILEN))})", *CEVRILEN)} if lg != dil.KAYNAK else {}
        for i, sym, kind, code, act, fold, ccy, grp, meta in mdb.tuples("SELECT id,sym,kind,code,active,fold,ccy,grp,meta FROM inst"):
            c, _, name = fold.partition(" ") if fold else (tr.fold(code), "", "")
            if i in ad:                                       # “retail sales”, “10-year”: seçili dildeki adı da aranır, Türkçesi de
                name = f"{ad[i]} {name}"
            if kind not in FOREIGN:
                q.append([(False, not act, RANK.get(kind, 99), -(vol.get(code) or 0) if kind == "EQ" else 0, len(code), code), c, name, (i, kind, bool(act), 0, True, False)])
                continue
            z = _SZ.search(meta or "")
            sz, dup, fund = int(z[1]) if z else 0, '"dup"' in (meta or ""), grp in FUNDS or grp == NOTES
            if sz >= 5:
                big[sym] = (len(q), ccy)
            q.append([(True, not act, fund, dup, -sz, 0, len(code), code), c, name, (i, kind, bool(act), sz, not dup, fund)])
        k = {c: wfin.fx(c, "USD") or 0.0 for c in {c for _, c in big.values()}}
        ss = list(big)                                       # büyük şirketin birkaç pay grubu olabilir: en çok işlem göreni öne geçer
        for n in range(0, len(ss), 500):
            for sym, v in mdb.tuples(f"SELECT sym,COALESCE(val,vol*px) FROM quotes WHERE sym IN ({','.join('?' * len(ss[n:n + 500]))})", *ss[n:n + 500]):
                a, c = big[sym]
                q[a][0] = q[a][0][:5] + (-(v or 0) * k[c],) + q[a][0][6:]
        q.sort(key=itemgetter(0))
        codes, names = plain("\n".join(x[1] for x in q)).split("\n"), _words(plain("\n".join(x[2] for x in q))).split("\n")
        text = "\n" + "\n".join(map("\t".join, zip(codes, names))) + "\n" if q else "\n"
        start = [m.start() for m in re.finditer("\n", text)][:-1]
        cut = next((a for a, z in zip(start, q) if z[3][1] in FOREIGN), len(text) - 1)
        _ix, _ixver = _Index(p, sig, time.time(), text, start, [z[3] for z in q], cut, {}, lg), ver
        return _ix


def _hits(ix: _Index, f: str, g: str) -> Dict[int, float]:
    """Sözün geçtiği satırlar → eşleşmenin düzeyi: 0 tam kod, 0.5 eksiz tam kod (SAP → SAP.DE), 1 kod başı, 2 ad başı (2.5 yarım sözcük), 3 adda sözcük başı, 4 içinde.
    f kodda, g adda aranan yazım. Satırlar önem sırasında olduğundan sık geçen sözde ilk birkaç bin eşleşme yeter."""
    best = ix.memo.get((f, g))
    if best is not None:
        return best
    best, t, start = {}, ix.text, ix.start

    def put(p: int, v: float) -> int:
        i = bisect_right(start, p) - 1
        if v < best.get(i, 9):
            best[i] = v
        return start[i + 1] if i + 1 < len(start) else len(t)

    def code(a: int, z: int, most: int) -> None:
        p = t.find("\n" + f, a, z)
        while p >= 0 and most:
            e = t[p + len(f) + 1]
            p, most = t.find("\n" + f, put(p, 0 if e == "\t" else 0.5 if e == "." and a else 1), z), most - 1

    def name(sep: str, v: float, a: int, z: int, most: int) -> None:
        p = t.find(sep + g, a, z)
        while p >= 0 and most:
            p, most = t.find(sep + g, put(p, v if v == 3 or t[p + len(g) + 1] in " \n" else 2.5), z), most - 1
    for a, z in ((0, ix.cut), (ix.cut, len(t))):
        full = False
        if len(g) > 2:                                       # tek geçiş: önündeki harf düzeyi söyler
            p, n = t.find(g, a, z), 0
            while p >= 0 and n < 3000:
                c, e = t[p - 1], t[p + len(g)]
                q = put(p, 2 if c == "\t" and e in " \n" else 2.5 if c == "\t" else 3 if c == " " else 4 if c != "\n" or f != g else 0 if e == "\t" else 0.5 if e == "." and a else 1)
                p, n = t.find(g, q if c in "\t\n" else p + 1, z), n + 1
            full = n == 3000
        if len(g) < 3 or full or f != g:
            code(a, z, 300 if a else 5000)
            if g and (len(g) > 1 or not a):
                name("\t", 2, a, z, 300 if a else 5000)
                if not a:
                    name(" ", 3, a, z, 5000)
        if a and f.isdigit() and len(f) < 6:                 # 700 → 0700.HK, 5930 → 005930.KS
            for n in (4, 6):
                p = t.find(f"\n{f.zfill(n)}.", a, z)
                while p >= 0:
                    p = t.find(f"\n{f.zfill(n)}.", put(p, 0.5), z)
    if len(ix.memo) > 300:
        ix.memo.clear()
    ix.memo[(f, g)] = best
    return best


def _scan(q: str, kinds: Optional[Sequence[str]] = None, limit: int = 12) -> List[Tuple[float, tuple]]:
    """Arama sonucu: [(düzey, satır)], iyisi başta. Düzey: 0 tam kod, 1 kod başı, 2 ad başı, 3 adda sözcük başı, 4 içinde geçen. Yabancı hisse bunların arasına
    şirketin büyüklüğüyle girer: tam kod BIST'ten sonra, büyük şirket bütün BIST eşleşmelerinden sonra, küçük şirket, ikinci kotasyon ve fon en sonda.
    Aynı düzeyde sıra dizinin sırasıdır: tür önceliği ve işlem hacmi, yabancıda büyüklük ve işlem değeri.
    Türkiye dışındaki kullanıcıda BIST öne geçmez: “coca cola” KO'dur; aynı kodda kendi ülkesinin hissesi başa gelir."""
    f = plain(tr.fold(q))
    g = _words(f)
    if not f:
        return []
    from . import ev
    ix, ks, out, e = _index(), set(kinds or KINDS), [], ev.ev()
    t = ix.text
    kendi = tuple("." + x.lower() + "\t" for x in e.b.yahoo) if e.id not in ("TR", "US") else ()
    for i, v in _hits(ix, f, g).items():
        _, kind, act, sz, main, fund = ix.row[i]
        if kind not in ks:
            continue
        if kind in FOREIGN:
            if v == 0.5 and len(f) > 3 and not f.isdigit() and t.startswith("\t" + g, t.find("\t", ix.start[i])):         # "siemens": kodu SIEMENS olan Hint şirketi değil, adı böyle başlayanların büyüğü
                v = 2
            if v < 1:
                v = 0.5 + v / 5
            elif sz >= 5 and not fund:
                v = {2: 3.1, 2.5: 3.2, 1: 3.3, 3: 3.4}.get(v, 5) + (0 if main else 0.05)
            else:
                v = {2: 3.6, 2.5: 4.2, 1: 4.3, 3: 4.4}.get(v, 5.2) + (0.4 if fund else 0 if main else 0.2)
            if v < 1 and (kind == "US" == e.id or kendi and t[ix.start[i]:t.find("\t", ix.start[i]) + 1].endswith(kendi)):
                v -= 0.15
        elif not e.bist and kind in ("EQ", "IDX", "ETF", "FON", "BOND", "EUB", "FUT", "OPT"):
            v = {0: 0 if kind == "EQ" else 0.7, 2: 3.25, 1: 3.5, 3: 3.55}.get(int(v), 5.1) + (0 if kind == "EQ" or not v else 1.3)
            out.append((v, not act, i))
            continue
        out.append((int(v) if kind not in FOREIGN else v, not act, i))
    out = [(v + 10 * no, i) for v, no, i in out]
    out.sort()
    al = get(_takma(_norm(q))) if _norm(q) in ALIAS else None            # "altın" yazan önce gram altını görsün
    if al and al["kind"] in ks:
        out = [(-1.0, -1)] + [x for x in out if ix.row[x[1]][0] != al["id"]]
    return [(v, ix.row[i] if i >= 0 else (al["id"], al["kind"], True, 0, True, False)) for v, i in out[:limit]]


def version() -> int:
    """Kayıt değişince değişir."""
    return _ver


def _abroad(sep: str, word: str, most: int) -> List[int]:
    """Adında bu sözcük geçen yabancı şirketlerin sıraları, büyükten küçüğe; fonlar sayılmaz."""
    ix = _index()
    t, out, p = ix.text, [], ix.text.find(sep + word, ix.cut)
    while p >= 0 and len(out) < most:
        i = bisect_right(ix.start, p) - 1
        if t[p + 1 + len(word)] in " \n" and not ix.row[i][5]:
            out.append(i)
        p = t.find(sep + word, p + 1)
    return out


def namesakes(word: str) -> List[str]:
    """Adı bu sözcükle başlayan yabancı şirketlerin adları, büyükten küçüğe."""
    ids = [_index().row[i][0] for i in _abroad("\t", word, 400)]
    got = dict(mdb.tuples(f"SELECT id,name FROM inst WHERE id IN ({','.join('?' * len(ids))})", *ids)) if ids else {}
    return [got[i] for i in ids if got.get(i)]


def spread(word: str) -> int:
    """Kaç yabancı şirketin adında, başta değil içeride geçiyor: çoksa gündelik bir sözcüktür (energy, vision)."""
    return len(_abroad(" ", word, 60))


def guess(text: str, kinds: Optional[tuple] = None) -> Optional[dict]:
    """Kod yerine yazılan ad: “garanti”, “türk hava”, “toyota”. Adında bir sözcüğü böyle başlayanların en çok işlem göreni. 45 bin yabancı ad arasında her söz
    bir şeye benzeyeceği için orada ad tam sözcükle başlamalı; yalnız büyük şirkette yarım sözcük (volksw) ve eksiz kod (bmw) da olur."""
    f = tr.fold(text)
    if len(f) < 3:
        return None
    from . import ev
    yab = FOREIGN if ev.ev().bist else STOCKS
    for v, (i, kind, act, sz, *_) in _scan(text, kinds, 12):
        if act and (v < 4 if kind not in yab else (sz >= 5 or f.isdigit() or v == 0.5) if v < 1 else v < (3.85 if len(f) > 3 else 3.17)):
            return _by_id(i)
    return None


def _by_id(i: int) -> Optional[dict]:
    s = mdb.val("SELECT sym FROM inst WHERE id=?", i)
    return get(s) if s else None


def search(q: str, limit: int = 12, kinds: Optional[tuple] = None) -> List[dict]:
    """Kod ve ad araması; sıra _scan'deki gibi."""
    hit = _scan(q, kinds, limit)
    rs = {r["id"]: _row(r) for r in mdb.rows(f"SELECT * FROM inst WHERE id IN ({','.join('?' * len(hit))})", *[x[0] for _, x in hit])} if hit else {}
    return [{"sym": r["sym"], "kind": r["kind"], "code": r["code"], "name": r["name"], "tag": tag(r), "sector": r["sector"], "active": bool(r["active"]), "lvl": v} for v, x in hit for r in [rs.get(x[0])] if r]


def _low(k: str) -> str:
    """Türün cümle içindeki adı; özel adlar küçülmez."""
    return {"IDX": "BIST endeksi", "EUB": "Eurobond", "MAC": "ekonomi serisi"}.get(k) or tr.lower(KINDS.get(k, ""))


def kind_name(r: dict) -> str:
    """İletilerde enstrümanın türü: döviz, hisse, ABD hissesi, ABD fonu, yabancı fon"""
    if r["kind"] not in FOREIGN:
        return _low(r["kind"])
    if r["grp"] == NOTES:
        return NOTES
    return ("ABD " if r["kind"] == "US" else "yabancı ") + (("fonu" if r["kind"] == "US" else "fon") if r["grp"] in FUNDS else "hissesi" if r["kind"] == "US" else "hisse")


def kind_names(kinds) -> List[str]:
    """Bir ekranın kabul ettiği türler. Hissenin üç türü tek addır; yalnız BIST hissesiyle çalışan ekranda öyle yazılır."""
    st = [k for k in kinds if k in STOCKS]
    out = {"EQ": "BIST hissesi", "US": "ABD hissesi", "INT": "yabancı hisse"}
    return (["hisse"] if len(st) == 3 else [out[k] for k in st]) + [_low(k) for k in kinds if k not in STOCKS]


def tag(r: dict) -> str:
    """Arama sonucunda türün kısa adı; yabancı hissede ülke ve borsa: Almanya · Xetra, ABD · Nasdaq; fonunda Almanya · fon."""
    if r["kind"] == "US":
        ex = {"NASDAQ": "Nasdaq", "NYSE": "NYSE"}.get((r["meta"] or {}).get("exch") or "")
        return "ABD fonu" if r["grp"] in FUNDS else NOTES if r["grp"] == NOTES else f"ABD · {ex}" if ex else "ABD"
    b = borsa.of(r) if r["kind"] == "INT" else None
    if not b:
        return KINDS.get(r["kind"], r["kind"])
    if r["grp"] in FUNDS:
        return b.country + " · fon"
    n = b.name.split(",")[0]
    return b.country if b.country in n or n in b.country else f"{b.country} · {n}"


def label(sym: str) -> str:
    r = get(sym)
    return f"{r['code']} {r['name'] or ''}".strip() if r else sym


KURUSSUZ = {"KRW": 0, "IDR": 0, "HUF": 0, "JPY": 1}                  # kuruşu olmayan paralar; Tokyo'da en küçük adım 0,1 yen


def kurus(ccy: Optional[str], px: Optional[float] = None) -> Optional[int]:
    """Kuruşu olmayan paralarda (won, yen) fiyatın basamağı; ötekilerde boş. Ucuz hissede ondalık gerçekse atılmaz: Budapeşte'de 28,4 forint."""
    d = KURUSSUZ.get(ccy or "")
    return None if d is not None and px and abs(px - round(px, d)) > px * 0.005 else d


SIM = {"TRY": "TL", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥"}


def tutar(r: dict, v: float) -> str:
    """Fiyatın büyüklüğünde bir sayı, parasıyla: 345,67 $"""
    return f"{tr.fmt(v, decimals(r))} {SIM.get(r['ccy'], r['ccy'])}"


def decimals(r: dict) -> int:
    d = (r.get("meta") or {}).get("dec")
    if d is not None:
        return d
    if r["kind"] == "FON":
        return 2 if "Borsa Yatırım" in (r.get("name") or "") else 6      # TEFAS bu türde borsa kapanışını verir
    if r["kind"] not in FOREIGN or r["ccy"] not in KURUSSUZ:
        return 2
    k = kurus(r["ccy"], mdb.val("SELECT px FROM quotes WHERE sym=?", r["sym"]))
    return 2 if k is None else k

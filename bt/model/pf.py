"""Portföy muhasebesi: işlemlerden pozisyon, maliyet, kâr, nakit, günlük değer ve getiri.

- Adet ve fiyat o günkü haliyle girilir. Bedelsiz, bölünme ve sermaye azaltımını motor bülten kaydından kendisi uygular.
- Her tutar işlem gününün kuruyla TL'ye, TL'den o günün oranıyla rapor birimine çevrilir. Dolar, gram altın ya da reel
  maliyet böylece bugünkü kurla değil, paranın çıktığı günün kuruyla hesaplanır. Doğrudan TL kuru olmayan para (Hong Kong
  doları, won) dolar üzerinden çevrilir.
- Yabancı hissenin bölünme ve temettüsü kaynağın kaydından (wca) gelir, kendi parasıyla ve brüt işlenir; stopajı kullanıcı yazar.
- Motor (build, timeline) dış dünyayı yalnız Env üzerinden görür; testte sahte Env verilir.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time
from bisect import bisect_left, bisect_right
from fractions import Fraction
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import bus, cache, cal, req, settings, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..core.log import log
from . import bars, borsa, ca, expr, inst, kupon, opt, quotes, series, stats, surum, yurtdisi

TYPES = {"AL": "Alış", "SAT": "Satış", "TEMETTU": "Temettü", "PARA_GIR": "Para girişi", "PARA_CIK": "Para çıkışı", "FAIZ": "Faiz geliri", "MASRAF": "Masraf",
         "VIRMAN_GIR": "Virman girişi", "VIRMAN_CIK": "Virman çıkışı", "BEDELLI": "Bedelli kullanımı", "RUCHAN": "Rüçhan satışı", "BOLUNME": "Bölünme (elle)", "KUR_GIR": "Döviz çevirme, alınan", "KUR_CIK": "Döviz çevirme, verilen"}
SYM_T = {"AL", "SAT", "TEMETTU", "VIRMAN_GIR", "VIRMAN_CIK", "BEDELLI", "RUCHAN", "BOLUNME"}
QTY_T = {"AL", "SAT", "VIRMAN_GIR", "VIRMAN_CIK", "BEDELLI", "BOLUNME"}
PX_T = {"AL", "SAT", "VIRMAN_GIR", "BEDELLI"}
CASH_T = {"PARA_GIR", "PARA_CIK", "KUR_GIR", "KUR_CIK"}                # yalnız hesaptaki parayı değiştirir, varlığı yoktur
AMT_T = CASH_T | {"FAIZ", "MASRAF", "RUCHAN"}
FUT_T = {"AL", "SAT", "FAIZ", "MASRAF"}                             # vadelide anapara ödenmez: virman, temettü ve bedelli anlamsızdır
UNITS = {"TRY": "TL", "USD": "Dolar", "EUR": "Avro", "ALTIN": "Gram altın", "REEL": "Reel TL"}
HOLD = ("EQ", "ETF", "FON", "US", "INT", "CMD", "FX", "CRY", "FUT", "OPT", "BOND", "EUB", "OZEL")
KIND = {"EQ": "Hisse", "ETF": "Borsa fonu", "FON": "Yatırım fonu", "US": "ABD hissesi", "INT": "Dünya hissesi", "CMD": "Altın ve emtia", "FX": "Döviz", "CRY": "Kripto", "FUT": "Vadeli", "OPT": "Opsiyon", "BOND": "Tahvil", "EUB": "Eurobond", "OZEL": "Özel varlık", "NAKIT": "Nakit"}
PAPER = ("BOND", "EUB")                                              # faiz işleyen kâğıt: fiyat, işlemiş faizi de içeren tam tutardır
ABROAD = inst.FOREIGN                                               # ABD ve öteki dünya borsaları: kendi parası, kendi seansı, olayları wca'da
MINOR = {"GBX": ("GBP", 100), "GBp": ("GBP", 100), "ILA": ("ILS", 100), "ZAc": ("ZAR", 100), "ZAC": ("ZAR", 100), "KWF": ("KWD", 1000)}      # fiyatın yazıldığı küçük birim: peni, agorot, sent, fils
EPS = 1e-6


num = tr.num_in


def money(ccy: Optional[str]) -> str:
    """Paranın ekrandaki kısa adı."""
    return "TL" if ccy in (None, "", "TRY") else ccy


def is_fund(a: dict) -> bool:
    """Yabancı bir borsada işlem gören fon mu? Fonun grubu borsa kimliği değildir; borsası mkt alanındadır."""
    return a["kind"] in ABROAD and a.get("grp") in inst.FUNDS


def is_firm(a: dict) -> bool:
    """Şirket payı mı? Yabancı listede hisse, borsa fonu ve borsada yazılan tahvil aynı türdedir."""
    return a["kind"] == "EQ" or a["kind"] in ABROAD and a.get("grp") not in (*inst.FUNDS, inst.NOTES)


def kind_of(a: dict) -> str:
    """Türün ekrandaki adı."""
    if is_fund(a):
        return "ABD borsa fonu" if a["kind"] == "US" else "Dünya borsa fonu"
    return KIND[a["kind"]] if a["kind"] not in ABROAD or is_firm(a) else inst.NOTES


def pair(ccy: str) -> Optional[Tuple[str, float]]:
    """Paranın TL karşılığı: (kur sembolü ya da ifadesi, çarpan). Doğrudan TL kuru yoksa dolar üzerinden; para tanınmıyorsa None."""
    if inst.get(f"FX:{ccy}TRY"):
        return f"FX:{ccy}TRY", 0.01 if ccy == "JPY" else 1.0          # yen kuru 100 yen içindir
    x = bars.rate(ccy, "TRY")
    return (x[0], 1.0) if x and x[1] == 1 else None


def _saved(k: str) -> dict:
    """Kayıtlı ayar sözlüğü. Okunamayan ayar yok sayılır, ekranı götürmez."""
    try:
        v = settings.load(k)
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


# --- varlık ---------------------------------------------------------------------------------------------------
def contract(code: str) -> Optional[Tuple[float, str]]:
    """Vadeli ve opsiyonda (çarpan, para): dayanak tablosundaki büyüklük; hak kullanımıyla uyarlanmış pay sözleşmesinde bültendeki tutardan. Tanınmayan dayanak desteklenmez."""
    u = mdb.val("SELECT und FROM viop WHERE code=? ORDER BY d DESC LIMIT 1", code)
    q = opt.und(u) if u else None
    if q is None or q["spot"].startswith("EQ:") and inst.get(q["spot"]) is None:
        return None
    if not q["spot"] and not mdb.val("SELECT 1 FROM viop WHERE und=? AND vol>0 LIMIT 1", u):
        return None                                                  # hiç işlem görmemiş yabancı endeks ve elektrik: büyüklük sınanamıyor
    n = opt.size(u, code)
    return (n / q["scale"], "USD" if q["usd"] else "TRY") if n else None


def asset(sym: str) -> dict:
    """Portföyde tutulabilen varlığın kimliği. Tutulamayan türde (endeks, faiz, seri) UserError."""
    k, _, code = sym.partition(":")
    if k == "OZEL":
        c = _saved("ozel." + sym)
        n = c.get("name") or code
        return {"sym": sym, "code": n, "name": n, "kind": "OZEL", "ccy": c.get("ccy") or "TRY", "mult": 1.0, "sector": None, "dec": 2, "grp": "", "ctry": None, "mkt": "", "tax": ""}
    r = inst.get(sym)
    if r is None and k in ("FUT", "OPT") and deriv(code) == sym:
        r = {"sym": sym, "code": code, "name": code, "kind": k, "ccy": "TRY", "meta": {}, "sector": None, "grp": "VİOP"}
    if r is None:
        raise UserError(f"“{sym}” bulunamadı", 404)
    if r["kind"] not in HOLD:
        raise UserError(f"{r['code']} portföye eklenemez, alınıp satılamaz: {inst.KINDS[r['kind']]}", hint="Endeks için borsa fonunu ya da vadeli sözleşmesini ekleyebilirsin.")
    ccy, mult = r["ccy"] or "TRY", 1.0
    if r["kind"] == "FX":
        if ccy != "TRY" or r["code"] == "SEPET":
            raise UserError(f"{r['code']} portföye eklenemez", hint="Döviz için TL karşılığını kullan: USDTRY, EURTRY, GBPTRY.")
        mult = 0.01 if r["code"] == "JPYTRY" else 1.0            # yen kuru 100 yen içindir
    elif r["kind"] in PAPER:
        p = kupon.paper(r["sym"])
        mult = p.mult if p else 0.01                              # fiyat 100 nominal içindir; altına dayalıda 1 gram
    elif ccy == "USc":
        ccy, mult = "USD", 0.01
    elif r["kind"] in ("FUT", "OPT"):
        c = contract(r["code"])
        if c is None:
            raise UserError(f"{r['code']} sözleşmesinin büyüklüğü bilinmiyor; portföyde desteklenmiyor", 400 if deriv(r["code"]) else 404)      # 404: bülteni henüz inmemiş
        mult, ccy = c
    b = borsa.of(r) if r["kind"] in ABROAD else None
    mkt = tax = b.id if b else ""
    if b and r["kind"] == "INT" and r.get("grp") in inst.FUNDS:
        tax = (r.get("isin") or "")[:2] or ("IE" if b.region == "Avrupa" else mkt)      # fonun kurulduğu ülke; Avrupa'da işlem görenlerin çoğu İrlanda'dadır
    return {"sym": r["sym"], "code": r["code"], "name": " ".join((r["name"] or r["code"]).split()), "kind": r["kind"], "ccy": ccy, "mult": mult, "sector": r.get("sector"), "dec": inst.decimals(r) if r.get("id") else 2, "grp": r.get("grp") or "", "ctry": (r.get("meta") or {}).get("ctry"),
            "mkt": mkt, "tax": tax}                                  # borsa, temettüyü kesen ülke


def deriv(code: str) -> Optional[str]:
    """Vadeli ya da opsiyon kodunun sembolü; bültende hiç geçmediyse None. Sembol listesinde yalnız vadesi dolmamış vadeliler durur."""
    x = mdb.val("SELECT typ FROM viop WHERE code=? LIMIT 1", code)
    return ("OPT:" if x == "O" else "FUT:") + code if x else None


def expiry(sym: str) -> int:
    """Vadeli, opsiyon ya da tahvilin son günü; vadesi olmayanda 0."""
    k, _, code = sym.partition(":")
    if k in ("FUT", "OPT"):
        return mdb.val("SELECT MAX(expiry) FROM viop WHERE code=?", code) or 0
    return (inst.get(sym) or {}).get("last_d") or 0 if k in ("BOND", "EUB") else 0


def renames() -> List[dict]:
    x = cache.read("bist.renames")
    return sorted(x[0], key=lambda r: r["d"]) if x else []


def day_at(ts) -> int:
    """Zaman damgasının İstanbul günü; okunamıyorsa 0."""
    return tr.ymd(dt.datetime.fromtimestamp(ts, cal.TZ)) if isinstance(ts, (int, float)) and 0 < ts < 4e9 else 0


def renamed(sym: str, d: int = 0, rs: Optional[Sequence[dict]] = None) -> str:
    """Kodu değişen hissenin bugünkü sembolü; d kodun yazıldığı gün. Eski kod değişiklikten beri işlem görmüyorsa güne bakılmaz
    (boşalan kod yıllar sonra başka şirkete verilebilir, gün yalnız o zaman gerekir)."""
    if not sym.startswith("EQ:"):
        return sym
    code = sym[3:]
    for r in renames() if rs is None else rs:
        if r["old"] == code and (r["d"] > d > 0 or r["d"] > mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", inst.iid("EQ:" + code) or 0, default=0)):
            code, d = r["new"], r["d"]
    return "EQ:" + code if code != sym[3:] and inst.get("EQ:" + code) else sym


def _alias(code: str, d: int, px: Optional[float]) -> str:
    """“altın” gram altın da olabilir, borsadaki darphane sertifikası da (ALTIN). Fiyat verilmişse hangisi olduğu ondan anlaşılır."""
    xs = [inst.ALIAS[code]] + [s for s in (f"{k}:{code}" for k in ("EQ", "ETF")) if inst.get(s)]
    if px and px > 0 and len(xs) > 1:
        e = Env()
        c = {s: e.close(s, d or e.today) for s in xs}
        xs.sort(key=lambda s: abs(math.log(px / c[s])) if c[s] else 99)
    return xs[0]


def resolve(text: str, d: int = 0, px: Optional[float] = None, ccy: str = "", elle: bool = False) -> dict:
    """Kullanıcının yazdığı sembol → varlık. Eski hisse kodu o günden sonraki kod değişiklikleriyle bugünküne çevrilir. ccy, aynı ISIN ya da ad birkaç borsada varsa hangisi olduğunu söyler.
    elle: tek tek doldurulan form; kod yerine adın başı da yeter (typed)."""
    t = (text or "").strip()
    if not t:
        raise UserError("Sembol boş", hint="Örnek: THYAO, AAPL, SAP.DE, altın, USDTRY, AFT ya da kendi varlığın için ÖZEL:ev")
    m = re.match(r"^(?:ö|o|Ö|O)zel\s*[:\-]\s*(.+)$", t, re.I)
    if m or tr.upper(t).startswith("ÖZEL:") or t.startswith("OZEL:"):
        nm = re.sub(r"\s+", " ", t.split(":", 1)[1] if ":" in t else m.group(1)).strip()[:40]
        code = re.sub(r"[^A-Z0-9]+", "_", tr.fold(nm).upper()).strip("_")
        if not code:
            raise UserError("Özel varlığın adı boş")
        s = "OZEL:" + code
        if not settings.load("ozel." + s):
            settings.put("ozel." + s, {"name": nm, "ccy": "TRY"})
        return asset(s)
    code = tr.upper(t.split(":", 1)[-1])
    if ":" not in t and inst._norm(t) in inst.ALIAS:              # ALTIN 2017'ye dek bir hissenin koduydu: takma ad eski koddan önce gelir
        return asset(_alias(inst._norm(t), d, px))
    if ":" not in t or t.upper().startswith("EQ:"):
        new = renamed("EQ:" + code, d)
        if new != "EQ:" + code:
            return dict(asset(new), was=code)
    if deriv(code):
        return asset(deriv(code))
    r = inst.find(t) or local(t, ccy) or (typed(t) if elle else None) or inst.discover(t)
    if r is None:
        near = list(dict.fromkeys(x["code"] for x in inst.search(t, 6, tuple(k for k in HOLD if k in inst.KINDS))))[:4]
        base = inst.get("EQ:" + code.rstrip("R").rstrip(".")) if code.endswith("R") else None
        raise UserError(f"“{t}” bulunamadı", 404, f"Rüçhan hakkıysa {base['code']} için “Rüçhan satışı” ekle." if base else "Şunlar olabilir: " + ", ".join(near) if near else "Listede olmayan varlık için ÖZEL:ad yaz.")
    if r["kind"] not in HOLD:                                     # aynı kod başka türde olabilir
        for k in HOLD:
            x = inst.get(f"{k}:{r['code']}") if k in inst.KINDS else None
            if x:
                return asset(x["sym"])
    return asset(r["sym"])


_SEAT = {"as", "ao", "tas", "tao", "anonim", "sirketi", "ortakligi", "sti", "inc", "corp", "ltd", "plc"}


def _firm(s: str) -> str:
    """Şirket adının karşılaştırılan hâli: küçük harf, noktalama ve “A.Ş.” gibi ekler atılmış."""
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]+", " ", tr.fold(s).replace(".", "")).split() if w not in _SEAT)


_FORM = {"ag", "se", "sa", "nv", "spa", "ab", "asa", "oyj", "co", "kgaa", "bhd", "berhad", "tbk", "pjsc", "publ", "adr", "limited", "corporation", "incorporated", "company"}      # yabancı şirket türleri


def _company(t: str, ccy: str) -> Optional[dict]:
    """Yalnız adı yazılmış yabancı şirket: “Siemens AG”, “nestle”. Adı birebir tutan birkaç şirket varsa hangisi olduğu sorulur (Siemens: Almanya'da ana şirket, Hindistan'da bağlı ortaklık)."""
    corp = lambda s: " ".join(w for w in _firm(s).split() if w not in _FORM)
    f = corp(t)
    if len(f) < 4:
        return None
    xs = [x for x in inst.search(f, 40, ABROAD) if x["active"] and corp(x["name"]) == f]
    xs = [x for x in xs if _firm(x["name"]) == _firm(t) != f] or xs        # türüyle yazılmışsa (AG) yalnız o
    rs = [inst.get(x["sym"]) for x in xs] + [r for r in _same(inst._norm(t)) if xs]      # “reliance”: ABD'de bir şirketin adı, Hindistan'da başkasının kodu
    rs = list({r["sym"]: r for r in rs if r and (not ccy or r["ccy"] == ccy)}.values())
    rs = [r for r in rs if not r["meta"].get("dup")] or rs
    if len(rs) > 1:
        raise UserError(f"“{t}” adında birkaç şirket var", hint="Hangisiyse kodunu yaz: " + ", ".join(where(asset(r["sym"])) for r in rs[:4]) + ".")
    return rs[0] if rs else None


def local(t: str, ccy: str = "") -> Optional[dict]:
    """Kodu birebir tutmayan yazım, yalnız depodaki listeden: “nestle”, “7203”, ISIN. Aynı adda birkaç şirket varsa UserError."""
    return guess(t, ccy) or _company(t, ccy) or next((x for x in _same(inst._norm(t)) if not ccy or x["ccy"] == ccy), None)


def typed(t: str) -> Optional[dict]:
    """Elle doldurulan kutuya yazılan: kod, ISIN, şirketin adı ya da adının başı (“garanti”, “aselsan”, “toyota”); komut satırı da böyle anlar.
    Dosyadan ve yapıştırılan tablodan okunan satırda kullanılmaz: orada tahmin gözden kaçar."""
    return inst.find(t) or local(t) or inst.guess(t, inst.STOCKS)


def guess(t: str, ccy: str = "") -> Optional[dict]:
    """Ekstrelerde kodun öteki yazımları: ISIN, “BTC/USDT”, “BRK B”, “THYAO - Türk Hava Yolları”, yalnız şirket adı. Tek karşılığı yoksa None."""
    u = inst._norm(t)
    if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", u):
        rs = mdb.col("SELECT sym FROM inst WHERE isin=? ORDER BY active DESC", u) or [f"{k}:{u}" for k in PAPER if inst.get(f"{k}:{u}")]
        if len(rs) > 1:                                              # aynı ISIN New York'ta dolarla, Frankfurt'ta avroyla işlem görebilir
            qs = [r for r in map(inst.get, rs) if r]
            rs = [r["sym"] for r in sorted(qs, key=lambda r: (not r["active"], bool(ccy) and r["ccy"] != ccy, bool(r["meta"].get("dup")), -(r["meta"].get("sz") or 0)))]
        return inst.get(rs[0]) if rs else inst.get("EQ:" + u[3:8]) if u.startswith("TRA") else None      # TRATHYAO91M5: eski ISIN'lerde kod içindedir
    m = re.match(r"^([A-Z]{2,6})(?:USDT|USDC|(USD|TRY|EUR)|TL)$", re.sub(r"[/_\-\s]", "", u))
    if m:
        r = inst.get(f"CRY:{m[1]}{m[2] or ('TRY' if u.endswith('TL') else 'USD')}")
        if r:
            return r
    m = re.match(r"^([A-Z]{1,5}) ([A-Z])$", u)
    if m:
        return inst.get(f"US:{m[1]}.{m[2]}")
    m = re.match(r"^([A-Z0-9]{3,6})(?:\.(?:IST|E|IS))?\s*(?:[-–(:/]|\s)\s*(.{3,})$", u)
    if m:
        r = inst.get("EQ:" + m[1]) or inst.get("FON:" + m[1]) or inst.get("ETF:" + m[1])
        if r and set(_firm(m[2]).split()) & set(_firm(r["name"]).split()):      # koddan sonra gelen ad da aynı varlığı söylemeli
            return r
    m = re.match(r"^([A-Z]{3,6})\.IST$", u)
    if m:
        return inst.get("EQ:" + m[1])
    f = _firm(t)
    if len(f) < 6 or " " not in f and len(f) < 8:
        return None
    rs = {r["code"]: r for r in inst.search(t, 40, ("EQ",)) + inst.search(f, 40, ("EQ",)) if r["active"]}
    rs = [c for c, r in rs.items() if _firm(r["name"]) == f] or [c for c, r in rs.items() if _firm(r["name"]).startswith(f + " ") or f.startswith(_firm(r["name"]) + " ")]
    return inst.get("EQ:" + rs[0]) if len(rs) == 1 else None


def where(a: dict) -> str:
    """“SAP.DE (Almanya, EUR)”"""
    b = borsa.of(inst.get(a["sym"]))
    return f"{a['code']} ({b.country if b else kind_of(a)}, {money(a['ccy'])})"


def _same(code: str) -> List[dict]:
    """Bu kodu taşıyan hisse ve fonlar: SAP → New York'ta SAP, Frankfurt'ta SAP.DE, Toronto'da SAP.TO. Şirketin kendi yurdundaki, sonra büyük olan önce."""
    if not re.match(r"^[A-Z0-9]{1,12}$", code):
        return []
    rs = [inst.get(f"{k}:{code}") for k in ("EQ", "ETF", "FON", "US")]
    for x in {code, code.zfill(4)} if code.isdigit() else {code}:                                  # Hong Kong kodunun baştaki sıfırı yazılmayabilir
        rs += [inst.get(s) for s in mdb.col("SELECT sym FROM inst WHERE kind='INT' AND code GLOB ?", x + ".*")]
    return sorted((r for r in rs if r and r["active"]), key=lambda r: (r["meta"].get("dup") or 0, -(r["meta"].get("sz") or 0)))


def fits(sym: str, d: int, px: float) -> Optional[bool]:
    """Fiyat o günün aralığında mı; o günün fiyatı bilinmiyorsa None."""
    lo, hi = span(sym, d)
    return None if not lo or not hi else lo * 0.97 <= px <= hi * 1.03


def elsewhere(text: str, a: dict, ccy: str, d: int, px: Optional[float]) -> Tuple[dict, str, str]:
    """Aynı kod birkaç borsada olabilir (SAN: Paris'te Sanofi, Madrid'de Santander). Yazılan para ya da fiyat başka borsayı gösteriyorsa o alınır.
    Dönen: (varlık, bilgi, uyarı). Tek başına belirleyen para birimi bilgi, fiyattan yapılan seçim onay isteyen uyarıdır."""
    code = inst._norm(text)
    part = a["kind"] == "INT" and a["code"].split(".")[0].lstrip("0") == code.lstrip("0")          # kodun yalnız gövdesi yazılmış: 7203, SAN
    if a["kind"] not in ("EQ", "ETF", "FON", "US", "INT") or not re.match(r"^[A-Z0-9]{1,12}$", code) or ccy == a["ccy"] and not part:
        return a, "", ""
    if ccy or part:
        rs = [r for r in _same(code) if not ccy or r["ccy"] == ccy]
        ok = [r for r in rs if px and fits(r["sym"], d, px)]
        if not rs:
            return a, "", ""
        if px and not ok:                                           # o günü bilinmiyor: bugünkü fiyatı en yakın olan; yine onay istenir
            now = {r["sym"]: quotes.get(r["sym"])["px"] for r in rs}
            rs.sort(key=lambda r: abs(math.log(px / now[r["sym"]])) if now[r["sym"]] else 99.0)
        b = asset((ok or rs)[0]["sym"])
        if ccy and (len(rs) == 1 or len(ok) == 1):
            return b, f"“{code}” {money(ccy)} ile yazıldığı için {where(b)} sayıldı", ""
        if len(rs) == 1:
            return b, "", f"“{code}” {where(b)} sayıldı"
        return b, "", f"“{code}” {money(ccy) + ' ile ' if ccy else ''}birkaç borsada var: {', '.join(where(asset(r['sym'])) for r in rs[:4])}. {b['code']} sayıldı; öteki ise kodu ekiyle yaz"
    if not px or fits(a["sym"], d, px) is not False:
        return a, "", ""
    ok = [r for r in _same(code) if r["sym"] != a["sym"] and fits(r["sym"], d, px)]
    if not ok:
        return a, "", ""
    b = asset(ok[0]["sym"])
    return b, "", f"“{code}” {where(b)} sayıldı: fiyat, {where(a)} fiyatına değil buna uyuyor" + (f". Uyan öteki borsalar: {', '.join(r['code'] for r in ok[1:4])}" if len(ok) > 1 else "")


def fx_dec(r: float) -> int:
    """Kurun basamağı: won ve rupi gibi kuruşun altındaki paralar dört basamakta anlamını yitirir."""
    return 4 if r >= 1 else 6 if r >= 0.001 else 8


def about(text: str, d: int, px: Optional[float] = None) -> dict:
    """İşlem formunda yazılan sembolün kimliği ve o günü: {a varlık, b borsa, fx kur, bar mum, day mumun günü, same aynı kodun öteki borsaları}. Tanınmıyorsa UserError."""
    a, env = resolve(text, d, px, elle=True), Env()
    r = inst.get(a["sym"])
    bar, day = _bar(a["sym"], d), d
    if (not bar or not bar["c"]) and a["kind"] != "OZEL":
        (ds, cs), q = env.series(a["sym"]), quotes.get(a["sym"])
        i = bisect_right(ds, d) - 1
        bar, day = ({"h": None, "l": None, "c": cs[i]}, ds[i]) if i >= 0 else ({"h": q["h"], "l": q["l"], "c": q["px"]}, q["d"]) if q["px"] and q["d"] and q["d"] <= d else (None, 0)      # geçmişi inmemiş hisse
    code = inst._norm(text)
    bare = a["kind"] in ("EQ", "ETF", "US", "INT") and re.match(r"^[A-Z0-9]{1,6}$", code)
    return {"a": a, "b": borsa.get("TR") if a["kind"] in ("EQ", "ETF") else borsa.of(r), "fx": env.market(a["ccy"], d) if a["ccy"] != "TRY" else None, "bar": bar, "day": day,
            "same": [asset(x["sym"]) for x in _same(code) if x["sym"] != a["sym"]][:4] if bare else []}


def _minor(a: dict, raw: str, v: Dict[str, Optional[float]], d: int) -> str:
    """Londra, Tel Aviv ve Johannesburg'da fiyat peni, agorot ve sentle, Kuveyt'te filsle yazılır; depoda ana paradır. Küçük birimle yazılmışsa çevirir, ne yaptığını söyler."""
    b = borsa.get(a["mkt"]) if a["kind"] == "INT" else None
    n, px = b.unit if b else 1, v["px"]
    if n == 1 or not px or not (raw in MINOR or raw.upper() in MINOR or fits(a["sym"], d, px) is False and fits(a["sym"], d, px / n)):
        return ""
    if v["amt"] and v["qty"] and abs(v["amt"] / (px * v["qty"]) - 1) < 0.03:                        # tutar da küçük birimle
        for k in ("amt", "fee", "tax"):
            v[k] = v[k] / n if v[k] else v[k]
    v["px"] = px / n
    return f"Fiyat küçük birimle yazılmış: {tr.fmt(px)} → {tr.fmt(v['px'], 4)} {a['ccy']}"


# --- elle fiyat -----------------------------------------------------------------------------------------------
def manual(sym: str) -> List[Tuple[int, float]]:
    return sorted((int(a), float(b)) for a, b in _saved("fiyat." + sym).items() if re.match(r"^(19|20)\d{6}$", a) and tr.num(b))


def set_manual(sym: str, d: int, px: Optional[float]) -> None:
    v = _saved("fiyat." + sym)
    v.pop(str(d), None)
    if px is not None:
        v[str(d)] = px
    settings.put("fiyat." + sym, v)
    clear()


# --- dış dünya --------------------------------------------------------------------------------------------------
def _carry(ex: Sequence[Tuple[int, float]], d0: int, d: int) -> float:
    """d0'da oluşmuş fiyatı d gününün pay sayısına taşıyan katsayı. Hak kullanımından sonra yeni fiyat henüz oluşmadıysa (o sabah, ya da işlem durdurulmuşken)
    eski fiyat yeni adetle çarpılıp olmayan bir kâr göstermesin."""
    k = 1.0
    for x, f in ex:
        if d0 < x <= d:
            k *= f
    return k


def splits(i: Optional[int]) -> List[Tuple[int, float]]:
    """Yabancı hissenin kaynaktaki bölünmeleri: (gün, oran). 100'den büyük oran kaynağın yanlışıdır (Naspers 2023: 5000)."""
    return mdb.tuples("SELECT d,v FROM wca WHERE inst=? AND typ='B' AND v<=100 ORDER BY d", i) if i else []


def grown(sp: Sequence[Tuple[int, float]], d: int) -> float:
    """Kaynağın bugünkü pay sayısına göre yazdığı fiyatı ve temettüyü d günündeki ham değerine çeviren çarpan."""
    return math.prod(v for x, v in sp if x > d)


def _whole(v: float) -> bool:
    """Oran gerçekten bölünme mi? 4, 1,5, 0,1 gibi küçük tamsayıların oranı ya da yüzde olarak bedelsiz pay (1,02). Kaynak, bir bölümün ayrı şirket
    olarak ortaklara dağıtılmasını da 1,281 gibi bir “bölünme” yazar: orada fiyat düşer ama pay sayısı değişmez. Birden küçük oran hep pay birleştirmedir."""
    return v < 1 or abs(float(Fraction(v).limit_denominator(20)) / v - 1) < 1e-4 or abs(v * 100 - round(v * 100)) < 1e-4


def _parts(sym: str) -> List[dict]:
    """Kurun hesaplandığı kotasyonlar: HKD/TL için USDTRY ve USDHKD."""
    src = "" if expr.is_expr(sym) else inst.need(sym)["meta"].get("src") or ""
    s = src[1:] if src.startswith("=") else sym
    return [r for r in (map(inst.find, expr.symbols(expr.parse(s))) if expr.is_expr(s) else [inst.find(s)]) if r]


_crosses: Dict[str, tuple] = {}


def _cross(sym: str) -> bars.Hist:
    """Kurun bütün geçmişi. Bileşenlerine yeni gün gelmedikçe yeniden hesaplanmaz: otuz yıllık iki seriyi her ekran açılışında bölmek saniyeler alır."""
    seal = lambda ids: mdb.tuples(f"SELECT COUNT(*),MAX(d),TOTAL(c) FROM bars WHERE inst IN ({','.join('?' * len(ids))})", *ids)[0]
    x = _crosses.get(sym)
    if x is None or seal(x[0]) != x[1]:
        ids = [r["id"] for r in _parts(sym)]
        x = _crosses[sym] = (ids, seal(ids), bars.hist(sym, 0, adj="none", fresh=False))
    return x[2]


class Env:
    """Motorun fiyat, kur ve kurumsal olay kaynağı. Yalnız depoyu okur; eksik geçmiş arka planda indirilir (warm)."""

    def __init__(self):
        self.today = cal.today()
        self._e: Dict[str, List[dict]] = {}
        self._fx: Dict[str, Optional[Tuple[str, float]]] = {}
        self.typed: Dict[str, List[Tuple[int, float]]] = {}            # kullanıcının işlemlere yazdığı kurlar: kaynağı olmayan para ve gün için
        self.lent: Dict[str, List[int]] = {}                           # bunlardan yararlanılan para → [ilk, son gün]
        self._a: Dict[str, dict] = {}
        self._s: Dict[str, tuple] = {}
        self._q: Dict[str, dict] = {}
        self._x: Dict[str, list] = {}
        self._p: Dict[str, int] = {}                                 # tahvilin fiyatının görüldüğü son gün
        self._cpi = None

    def asset(self, sym: str) -> dict:
        if sym not in self._a:
            self._a[sym] = asset(sym)
        return self._a[sym]

    def actions(self, sym: str) -> List[dict]:
        """BIST hissesinin olayları: k adet çarpanı, cash/net hisse başı brüt/net temettü, paid bedelli oranı."""
        if sym.split(":")[0] in ABROAD:
            return self._abroad(sym)
        if not sym.startswith("EQ:"):
            return []
        code, out = sym[3:], []
        for e in ca.events(code):
            if e["typ"] not in ca.KINDS:
                continue                                           # tahsisli, birleşme, halka arz: mevcut ortağın pay sayısı değişmez
            cut = e["typ"] in ("AZALTIM", "KISMI BOLUNME")
            k = _kept(code, e) if cut else 1.0 + (e["bonus"] or 0)
            paid, cash = 0.0 if cut else max(0.0, e["paid"] or 0), e["cash"] or 0
            if k != 1 or paid or cash:
                out.append({"d": e["d"], "typ": e["typ"], "k": k, "paid": paid, "price": ca.issue_price(e), "cash": cash, "net": e["cash_net"] if e["cash_net"] else cash * 0.85, "guess": bool(cash and not e["cash_net"])})
        return sorted(out, key=lambda e: (e["d"], e["typ"] != "AZALTIM"))      # aynı gün önce azaltım: bedelli hakkı azalan paya göredir

    def _abroad(self, sym: str) -> List[dict]:
        """Yabancı hissenin temettü ve bölünmeleri, o günün pay sayısıyla ve kendi parasıyla. k eldeki adedin, f fiyatın çarpanı: ayrılan şirket dağıtımında k 1'dir.
        net yok: stopaj ülkeye ve anlaşmaya göre değişir, oranını kullanıcı yazar. odd: fiyata göre olmayacak büyüklükte temettü.
        Temettü ile bölünme aynı güne geldiyse (Japonya'da sık) kaynak temettüyü yeni paya göre yazar, ödeme eski adede yapılır: Toyota 2021'de 24 yen, ödenen 120."""
        if sym not in self._e:
            i, by = inst.iid(sym), {}
            sp = splits(i)
            ds, cs = self.series(sym)
            for d, typ, v in mdb.tuples("SELECT d,typ,v FROM wca WHERE inst=? ORDER BY d", i) if i else []:
                if typ == "B" and v > 100:
                    continue
                e = by.setdefault(d, {"d": d, "typ": "TEMETTU", "k": 1.0, "f": 1.0, "paid": 0.0, "price": None, "cash": 0.0, "net": None, "guess": False, "odd": 0.0})
                if typ == "B":
                    e.update(f=v, k=v if _whole(v) else 1.0, typ="BOLUNME" if _whole(v) else "AYRILMA")
                elif typ == "T":
                    j = bisect_left(ds, d) - 1
                    x = v * grown(sp, d - 1)
                    e["odd" if j >= 0 and x >= 0.8 * cs[j] else "cash"] = x
            self._e[sym] = [by[d] for d in sorted(by)]
        return self._e[sym]

    def pays(self, sym: str) -> List[dict]:
        """Tahvilin bugüne kadarki kuponları ve itfası."""
        p = kupon.paper(sym) if sym.split(":")[0] in PAPER else None
        return p.events(0, self.today) if p else []

    def exdays(self, sym: str) -> List[Tuple[int, float]]:
        """[(hak kullanım günü, önceki fiyatın o güne taşınma katsayısı)], bugün dahil."""
        if sym.split(":")[0] in ABROAD:
            if sym not in self._x:
                (ds, cs), out = self.series(sym), []
                for e in self._abroad(sym):
                    j = bisect_left(ds, e["d"]) - 1
                    if e["d"] <= self.today:
                        out.append((e["d"], (1 - e["cash"] / cs[j] if j >= 0 and cs[j] else 1.0) / e["f"]))
                self._x[sym] = out
            return self._x[sym]
        if not sym.startswith("EQ:"):
            return []
        if sym not in self._x:
            self._x[sym] = [(d, a * b) for d, a, b in ca.steps(sym[3:], 0, self.today)]
        return self._x[sym]

    def series(self, sym: str) -> Tuple[List[int], List[float]]:
        """Ham kapanışlar: o gün ekranda görünen fiyat. Yabancı hissede on yıldan eskisi haftalıktır; hiç indirilmemişse saklanan bir yıllık kapanış kullanılır.
        Kaynağın bilmediği, elle yazılmış bölünme (kripto da) motorda geri alınır.
        Tahvilde her takvim gününün tam değeri: fiyat görülmeyen günde de faiz işler, kupon günü kupon kadar düşer."""
        if sym not in self._s:
            k = sym.split(":")[0]
            p = kupon.marked(sym, manual(sym)) if k in PAPER else None
            if p:
                self._s[sym] = p.daily(self.today)
                self._p[sym] = p.last()
                return self._s[sym]
            pts: Dict[int, float] = {}
            try:
                if k in ("FUT", "OPT"):                               # borsa kârı ve teminatı uzlaşma fiyatıyla hesaplar; son işlem ondan uzak olabilir
                    pts = dict(mdb.tuples("SELECT d,COALESCE(settle,c) FROM viop WHERE code=? AND COALESCE(settle,c) IS NOT NULL ORDER BY d", sym[4:]))
                elif k not in ("OZEL", *PAPER):
                    h = _cross(sym) if k == "FX" or expr.is_expr(sym) else bars.hist(sym, 0, adj="none", fresh=False)
                    pts = {d: c for d, c in zip(h["d"], h["c"]) if c is not None}
                    if k in ABROAD:
                        i = inst.iid(sym)
                        old = mdb.tuples("SELECT d,c FROM wbars WHERE inst=? AND d<? ORDER BY d", i, min(pts)) if pts else list(zip(*yurtdisi.closes(sym)))
                        sp = splits(i) if old else []
                        pts.update({d: c * grown(sp, d) for d, c in old})
            except (UserError, FetchError):
                pts = {}
            pts.update(manual(sym))
            ds = sorted(pts)
            self._s[sym] = (ds, [pts[d] for d in ds])
        return self._s[sym]

    def seen(self, sym: str, d: int) -> int:
        """d gününde ya da öncesinde fiyatın gerçekten görüldüğü son gün; tahvil arada yalnız faiz işler."""
        if sym.split(":")[0] in PAPER and self.series(sym)[0]:
            p = kupon.marked(sym, manual(sym))
            ds = p._days if p else []
        else:
            ds = self.series(sym)[0]
        i = bisect_right(ds, d) - 1
        return ds[i] if i >= 0 else 0

    def close(self, sym: str, d: int) -> Optional[float]:
        ds, cs = self.series(sym)
        i = bisect_right(ds, d) - 1
        return cs[i] * _carry(self.exdays(sym), ds[i], d) if i >= 0 else None

    def quote(self, sym: str) -> dict:
        """Son fiyat; kotasyonu olmayan varlıkta serinin son değeri. Fiyattan sonra hak kullanımı olduysa bugünkü pay sayısına çevrilir (k)."""
        if sym not in self._q:
            q = None
            viop = sym.split(":")[0] in ("FUT", "OPT")
            if not viop and sym.split(":")[0] not in ("OZEL", *PAPER):
                try:
                    q = quotes.get(sym)
                except (UserError, FetchError):
                    q = None
            ds, cs = self.series(sym)
            if sym in self._p and ds:
                self._q[sym] = self._paper(sym, ds, cs)
                return self._q[sym]
            if not q or q.get("px") is None or (ds and manual(sym) and ds[-1] > (q.get("d") or 0)):
                if ds:
                    old = (tr.to_date(self.today) - tr.to_date(ds[-1])).days
                    q = {"px": cs[-1], "prev": cs[-2] if len(cs) > 1 else None, "d": ds[-1], "pct": (cs[-1] / cs[-2] - 1) * 100 if len(cs) > 1 and cs[-2] else None, "status": "stale" if old > 7 else "eod", "note": f"{'Uzlaşma fiyatı' if viop else 'Son fiyat'} {tr.day(ds[-1])}", "src": "elle" if manual(sym) else "Borsa İstanbul" if viop else ""}
                else:
                    q = {"px": None, "prev": None, "d": None, "pct": None, "status": "stale", "note": "Fiyat yok", "src": ""}
            k = _carry(self.exdays(sym), q["d"], self.today) if q["px"] and q["d"] else 1.0
            if k != 1:
                was = f"{tr.fmt(q['px'])} TL'ydi" if sym.startswith("EQ:") else f"{tr.fmt(q['px'], self.asset(sym)['dec'])} {self.asset(sym)['ccy']} idi"
                q = dict(q, px=q["px"] * k, prev=q["prev"] and q["prev"] * k, k=k, note=f"kapanış {was}; sonraki hak kullanımına göre düzeltildi")
            self._q[sym] = q
        return self._q[sym]

    def _paper(self, sym: str, ds: List[int], cs: List[float]) -> dict:
        """Tahvilin tam değeri, son iş gününe taşınmış; note fiyatın hangi günden olduğunu söyler."""
        seen = self._p[sym]
        d = max(seen, min(ds[-1], self.quote("IDX:XU100")["d"] or ds[-1]))
        i = bisect_right(ds, d) - 1
        j = max(0, bisect_right(ds, cal.prev_trading_day(ds[i])) - 1)
        old = (tr.to_date(self.today) - tr.to_date(seen)).days
        return {"px": cs[i], "prev": cs[j] if j < i else None, "d": ds[i], "pct": (cs[i] / cs[j] - 1) * 100 if j < i and cs[j] else None, "status": "stale" if old > 15 else "eod",
                "note": ("" if kupon.paper(sym).mult == 1 else "işlemiş faiz dahil; ") + f"son işlem fiyatı {tr.day(seen)} gününden", "src": "elle" if manual(sym) else "Borsa İstanbul" if sym.startswith("BOND:") else "Ziraat Bankası"}

    def rate(self, ccy: str, d: int) -> Optional[float]:
        """1 birim paranın TL karşılığı. Kaynağı olmayan para ya da günde kullanıcının işleme yazdığı son kur; bu, ekranda söylenir (lent)."""
        if ccy in ("TRY", "TL", ""):
            return 1.0
        v = self.market(ccy, d)
        if v is None:
            xs = [x for x in self.typed.get(ccy, ()) if x[0] <= d]
            if xs:
                v, z = xs[-1][1], self.lent.setdefault(ccy, [d, d])
                z[:] = min(z[0], d), max(z[1], d)
        return v

    def rates(self, ccy: str, days: Sequence[int]) -> List[Optional[float]]:
        """rate, artan günler için bir geçişte: uzun portföyde her gün için ayrı aramak saniyeyi bulur."""
        if ccy not in self._fx:
            self._fx[ccy] = pair(ccy)
        ds, cs = self.series(self._fx[ccy][0]) if self._fx[ccy] else ([], [])
        out: List[Optional[float]] = []
        i = 0
        for d in days:
            while i < len(ds) and ds[i] <= d:
                i += 1
            out.append(cs[i - 1] * self._fx[ccy][1] if i and d < self.today else self.rate(ccy, d))      # type: ignore[index]
        return out

    def market(self, ccy: str, d: int) -> Optional[float]:
        """Paranın piyasadaki TL kuru. Bugün için son kotasyon, geçmiş için o gün ya da öncesinin kapanışı."""
        if ccy not in self._fx:
            self._fx[ccy] = pair(ccy)
        if not self._fx[ccy]:
            return None
        s, k = self._fx[ccy]
        if d >= self.today:
            q = self.quote(s)
            if q["px"]:
                return q["px"] * k
        v = self.close(s, d)
        return None if v is None else v * k

    def unit(self, u: str, d: int) -> Optional[float]:
        """1 TL'nin rapor birimindeki karşılığı."""
        if u == "TRY":
            return 1.0
        if u == "REEL":                                              # ülkenin parasının bugünkü alım gücü
            if self._cpi is None:
                from . import ev, olcut
                e = ev.ev()
                f = olcut.enflasyon(e) or (lambda d: None)
                self._cpi = (f, f(self.today), e.ccy)
            f, last, ccy = self._cpi
            v, r = f(min(d, self.today)), self.rate(ccy, d)
            return last / v / r if v and last and r else None
        if u == "ALTIN":
            if d >= self.today and self.quote("CMD:GRAMALTIN")["px"]:
                return 1 / self.quote("CMD:GRAMALTIN")["px"]
            v = self.close("CMD:GRAMALTIN", d)
            if v is None:
                ds, vs = self._old_gold()
                i = bisect_right(ds, d) - 1
                v = vs[i] if i >= 0 and (tr.to_date(d) - tr.to_date(ds[i])).days < 15 else None
            return 1 / v if v else None
        v = self.rate(u, d)
        return 1 / v if v else None

    def _old_gold(self) -> Tuple[List[int], List[float]]:
        """Ons serisinden eski günlerin gram altını: BIST altın kapanışı; ondan da eskisi, ilk ortak güne oranlanmış altın fonu GLDTR (Kasım 2015'ten beri)."""
        if "altin" not in self._s:
            q = [(d, v / 1000) for d, v in mdb.tuples("SELECT d,v FROM obs WHERE id='ALTINTL' ORDER BY d")]
            ds, cs = self.series("CMD:GRAMALTIN")
            q = [x for x in q if not ds or x[0] < ds[0]] + ([(ds[0], cs[0])] if ds else [])
            g = self.close("ETF:GLDTR", q[0][0]) if q else None
            if g:
                k = q[0][1] / g
                q = [(d, c * k) for d, c in zip(*self.series("ETF:GLDTR")) if d < q[0][0]] + q
            self._s["altin"] = ([d for d, _ in q], [v for _, v in q])
        return self._s["altin"]

    def days(self, a: int, b: int) -> List[int]:
        i = inst.iid("IDX:XU100")
        return mdb.col("SELECT d FROM bars WHERE inst=? AND d BETWEEN ? AND ? ORDER BY d", i, a, b) if i else []


def _kept(code: str, e: dict) -> float:
    """Sermaye azaltımında ya da kısmi bölünmede ortağın elinde kalan pay oranı. Çoğu azaltım geri alınmış payların iptalidir, ortağın payı değişmez; hangisi olduğunu fiyat grafiğinin düzeltmesi belirler."""
    r = (e["cap1"] / e["cap0"] - 1 if e["cap0"] and e["cap1"] else 0.0) if e["typ"] == "KISMI BOLUNME" else e["paid"] or 0.0
    if not -1 < r < 0:
        return 1.0
    i, d = inst.iid("EQ:" + code), e["d"]
    p = mdb.val("SELECT c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", i, d) if i else None
    es = [x for x in ca.events(code) if x["d"] == d and x["typ"] in ca.KINDS]
    cut, same = (math.log(a * b) for a, b in (ca._day(p, es), ca._day(p, [x for x in es if x["typ"] != e["typ"]])))      # pay azaldıysa ve azalmadıysa beklenen katsayı
    if d > (mdb.val("SELECT MAX(d) FROM bars WHERE inst=?", i, default=0) if i else 0):
        return 1.0 + r if cut > same else 1.0                         # fiyat henüz yok: yalnız oranına bakılır
    f = math.log(next((a * b for x, a, b in ca.factors(code) if x == d), 1.0))
    return 1.0 + r if abs(f - cut) < abs(f - same) else 1.0


# --- defter ---------------------------------------------------------------------------------------------------------
class Pos:
    """Bir varlığın açık ve kapanmış hesabı. lots: [gün, adet, maliyet (kendi parası), maliyet (TL), maliyet (rapor)]
    real satışlardan kâr (rapor), real_own aynısı kendi parasıyla, real_px onun satış günündeki kurla karşılığı: real − real_px kurdan gelendir."""
    __slots__ = ("a", "lots", "real", "real_own", "real_px", "div", "fee", "bought", "bought_own", "sold", "first", "last", "pre", "flows", "inn", "out")

    def __init__(self, a: dict):
        self.a = a
        self.lots: List[list] = []
        self.real = self.real_own = self.real_px = self.div = self.fee = self.bought = self.bought_own = self.sold = self.pre = 0.0
        self.first = self.last = 0
        self.flows: List[Tuple[int, float]] = []                    # rapor birimiyle: − yatırılan, + geri alınan
        self.inn: Dict[int, float] = {}
        self.out: Dict[int, float] = {}

    @property
    def qty(self) -> float:
        return sum(x[1] for x in self.lots)

    def cost(self, i: int = 4) -> float:
        return sum(x[i] for x in self.lots)

    def gain(self, x: float, k: float) -> Tuple[float, float]:
        """Bugünkü değeri x olan pozisyonun açık kârı: (fiyattan, kurdan). Fiyattan gelen, kendi parasıyla kârın bugünkü kurla karşılığıdır;
        kurdan gelen, yatırılan paranın değer kazancıdır. k: 1 birim kendi parasının rapor birimindeki karşılığı."""
        px = x - self.cost(2) * k
        return (x, 0.0) if self.a["kind"] == "FUT" else (px, x - self.cost(4) - px)


class Book:
    def __init__(self, unit: str, method: str):
        self.unit, self.method = unit, method
        self.pos: Dict[str, Pos] = {}
        self.cash: Dict[str, float] = {}
        self.cash_on = False
        self.inn: Dict[int, float] = {}
        self.out: Dict[int, float] = {}
        self.qsteps: Dict[str, List[Tuple[int, float]]] = {}
        self.csteps: Dict[str, List[Tuple[int, float]]] = {}
        self.fsteps: Dict[str, List[Tuple[int, float, float]]] = {}    # vadeli: (gün, adet, giriş tutarı)
        self.hint: Dict[str, List[Tuple[int, float]]] = {}             # işlem fiyatları: fiyat geçmişi olmayan günler için
        self.splits: Dict[str, List[Tuple[int, float]]] = {}
        self.trades: Dict[str, Dict[int, List[float]]] = {}            # alım satım: gün → [net adet, net ödenen]; günün getirisini eldekiyle yeni alınana ayırır
        self.rights: Dict[str, List[Tuple[int, int, float, float]]] = {}   # bedellide kullanılana dek bekleyen hak: (gün, kullanım günü, adet, bedel)
        self.sales: List[dict] = []
        self.divs: List[dict] = []
        self.acts: List[dict] = []
        self.issues: List[dict] = []
        self.bad: List[dict] = []                                      # hesaba girmeyen satırlar, nedeniyle
        self.other = 0.0                                               # faiz − masraf (rapor)
        self.fee = 0.0
        self.first = 0
        self.tx_n = 0


class _Engine:
    def __init__(self, txs: Sequence[dict], env, method: str, auto: bool, cash: str, unit: str, wht: Optional[Dict[str, float]] = None):
        self.env, self.method, self.auto, self.unit, self.wht = env, method, auto, unit, wht or {}
        self.b = b = Book(unit, method)
        self.txs = sorted(txs, key=lambda t: (t["d"], t.get("id") or 10 ** 12))
        b.cash_on = cash == "acik" or (cash == "oto" and any(t["typ"] in ("PARA_GIR", "PARA_CIK") for t in self.txs))
        b.tx_n = len(self.txs)
        b.first = self.txs[0]["d"] if self.txs else 0
        self.due: Dict[str, Tuple[dict, float]] = {}                      # o gün para çıkaran son işlem ve kuru
        self.user_div: Dict[str, List[list]] = {}
        self.user_right: Dict[str, List[dict]] = {}
        self.paid: set = set()                                            # yabancı hissede (sembol, hak düşüm günü): ödemesini kullanıcı yazmış
        self.ratio: Dict[Tuple[str, int], dict] = {}                      # yabancı hissede kaynağın bildiği bölünme → kullanıcının aynı bölünme için kaydı
        self.user_out: Dict[str, int] = {}                                # tahvilde kullanıcının yazdığı son çıkış: itfayı kendisi girmiş olabilir
        for t in self.txs:
            paper = (t["sym"] or "").split(":")[0] in PAPER
            if t["sym"] and (t["typ"] == "TEMETTU" or paper and t["typ"] == "FAIZ"):
                self.user_div.setdefault(t["sym"], []).append([t["d"], False])
            if paper and t["typ"] in ("SAT", "VIRMAN_CIK"):
                self.user_out[t["sym"]] = max(t["d"], self.user_out.get(t["sym"], 0))
            if t["typ"] in ("BEDELLI", "RUCHAN") and t["sym"]:
                self.user_right.setdefault(t["sym"], []).append(t)

    # -- yardımcılar --
    def note(self, t: Optional[dict], lvl: str, msg: str) -> None:
        self.b.issues.append({"tx": t.get("id") if t else None, "lvl": lvl, "msg": msg, "d": t["d"] if t else None, "sym": t.get("sym") if t else None})

    def rates(self, t: dict, ccy: str) -> Tuple[float, float]:
        d = t["d"]
        r = t.get("fx") if ccy not in ("TRY", "TL") and t.get("fx") else self.env.rate(ccy, d)
        u = self.env.unit(self.unit, d)
        if r is None:
            raise UserError(f"{tr.day(d)} için {ccy} kuru yok", hint="İşleme kuru elle yazabilirsin.")
        if u is None:
            raise UserError(f"{UNITS[self.unit]} birimiyle rapor {tr.day(d)} gününü kapsamıyor", hint="Başka bir birim seç.")
        return r, u

    def pos(self, sym: str) -> Pos:
        if sym not in self.b.pos:
            self.b.pos[sym] = Pos(self.env.asset(sym))
        return self.b.pos[sym]

    def flow(self, d: int, x: float, p: Optional[Pos]) -> None:
        """x > 0: portföye giren para (yatırılan); x < 0: çıkan. Yalnız varlığın hesabına yazar."""
        if p is not None and x:
            q = p.inn if x > 0 else p.out
            q[d] = q.get(d, 0.0) + abs(x)
            p.flows.append((d, -x))

    def trade(self, t: dict, a: dict, q: float, paid: float) -> None:
        z = self.b.trades.setdefault(a["sym"], {}).setdefault(t["d"], [0.0, 0.0])
        z[0] += q
        z[1] += paid

    def ext(self, d: int, x: float) -> None:
        if x:
            q = self.b.inn if x > 0 else self.b.out
            q[d] = q.get(d, 0.0) + abs(x)

    def money(self, t: dict, ccy: str, x: float, r: float, u: float, p: Optional[Pos]) -> None:
        """x (kendi parası) > 0 ödeme, < 0 tahsilat. Nakit izleniyorsa hesaptan, izlenmiyorsa dışarıdan sayılır."""
        self.flow(t["d"], x * r * u, p)
        if self.b.cash_on:
            self.pay(t, ccy, x, r)
        else:
            self.ext(t["d"], x * r * u)

    def pay(self, t: dict, ccy: str, x: float, r: float) -> None:
        self.bal(t["d"], ccy, -x)
        if x > 0:
            self.due[ccy] = (t, r)

    def settle(self, d: int) -> None:
        """Gün sonunda eksi kalan para: döviz TL'den çevrilmiş, TL de yetmiyorsa dışarıdan gelmiş sayılır. Gün içinde bakılmaz:
        aynı günün satışı alışı karşılar, ekstrede hangisi önce yazılmış olursa olsun."""
        b, due = self.b, self.due
        for c in [c for c, v in b.cash.items() if c != "TRY" and v < -0.005 and c in due]:
            (t, r), v = due[c], -b.cash[c]
            self.bal(d, c, v)
            self.pay(dict(t, d=d), "TRY", v * r, 1.0)
            b.acts.append({"d": d, "sym": t.get("sym"), "k": "kur", "t": f"{tr.fmt(v)} {c} için TL'den kur çevrimi, kur {tr.fmt(r, 4)}", "tx": t.get("id")})
        v = -b.cash.get("TRY", 0.0)
        if v > 0.5 and "TRY" in due:                                  # eksik para girişi: getiri bozulmasın
            self.bal(d, "TRY", v)
            self.ext(d, v * (self.env.unit(self.unit, d) or 0.0))
            b.acts.append({"d": d, "sym": None, "k": "para", "t": f"Hesapta para yetmediği için {tr.fmt(v)} TL para girişi varsayıldı", "tx": due["TRY"][0].get("id")})
        due.clear()

    def bal(self, d: int, ccy: str, x: float) -> None:
        v = self.b.cash[ccy] = self.b.cash.get(ccy, 0.0) + x
        self.b.csteps.setdefault(ccy, []).append((d, v))

    def step(self, d: int, p: Pos) -> None:
        s = p.a["sym"]
        if p.a["kind"] == "FUT":
            self.b.fsteps.setdefault(s, []).append((d, p.qty, p.cost(2)))
        self.b.qsteps.setdefault(s, []).append((d, p.qty))
        p.first, p.last = p.first or d, d

    def take(self, p: Pos, q: float) -> Tuple[float, float, float, float]:
        """q adedin maliyetini düşer: (kendi, TL, rapor, ortalama elde tutma günü için ağırlıklı gün toplamı)"""
        own = tl = rep = dq = 0.0
        if self.method == "fifo":
            left = q
            while left > EPS and p.lots:
                x = p.lots[0]
                k = min(1.0, left / x[1])
                own, tl, rep, dq = own + x[2] * k, tl + x[3] * k, rep + x[4] * k, dq + stats.to_date(x[0]).toordinal() * x[1] * k
                left -= x[1] * k
                if k >= 1 - 1e-12:
                    p.lots.pop(0)
                else:
                    for i in (1, 2, 3, 4):
                        x[i] *= 1 - k
        else:
            k = min(1.0, q / (p.qty or q))
            for x in p.lots:
                own, tl, rep, dq = own + x[2] * k, tl + x[3] * k, rep + x[4] * k, dq + stats.to_date(x[0]).toordinal() * x[1] * k
                for i in (1, 2, 3, 4):
                    x[i] *= 1 - k
            p.lots = [x for x in p.lots if x[1] > EPS]
        return own, tl, rep, dq

    def match(self, s: str, es: Sequence[dict]) -> None:
        """Yabancı hissede kullanıcının kaydı hangi olayın: ödeme, hak düşümünden Kore ve Japonya'da üç dört ay sonra yapılır, ABD'de ise üç ayda bir yeni temettü vardır.
        Kayıttan önceki en yakın hak düşümü alınır; Kore'de yıl sonu temettüsü bir sonraki hak düşümünden sonra yattığı için ilk otuz gün atlanır."""
        gap = lambda a, b: (tr.to_date(a) - tr.to_date(b)).days
        lo = 30 if self.env.asset(s)["mkt"] == "KR" else -3
        for x in self.user_div.get(s, []):
            n = [(gap(x[0], e["d"]), e["d"]) for e in es if e["cash"]]
            hit = [d for g, d in n if -3 <= g <= 3] or [d for g, d in n if lo <= g <= 130]
            self.paid |= {(s, d) for d in hit[-1:]}
        for t in self.txs:
            if t["sym"] == s and t["typ"] == "BOLUNME":
                near = sorted((abs(gap(t["d"], e["d"])), e["d"]) for e in es if e.get("f", e["k"]) != 1 and abs(gap(t["d"], e["d"])) <= 10 and (s, e["d"]) not in self.ratio)
                if near:
                    self.ratio[(s, near[0][1])] = t

    # -- işlemler --
    def run(self) -> Book:
        b, env = self.b, self.env
        first: Dict[str, int] = {}
        for t in self.txs:
            if t["sym"]:
                first.setdefault(t["sym"], t["d"])
        ev: List[tuple] = []
        for s, d0 in first.items():
            es = [e for e in (env.pays(s) if s.split(":")[0] in PAPER else env.actions(s)) if d0 <= e["d"] <= env.today]
            if es and env.asset(s)["kind"] in ABROAD:
                self.match(s, es)
            ev += [(e["d"], s, e) for e in es]
        ev.sort(key=lambda x: (x[0], x[1]))
        i = j = 0
        while i < len(ev) or j < len(self.txs):
            d = min(ev[i][0] if i < len(ev) else 99999999, self.txs[j]["d"] if j < len(self.txs) else 99999999)
            while i < len(ev) and ev[i][0] == d:                      # olay sabah uygulanır: günün işlemleri yeni adet ve fiyatladır
                self.event(ev[i][1], ev[i][2])
                i += 1
            day = []
            while j < len(self.txs) and self.txs[j]["d"] == d:
                day.append(self.txs[j])
                j += 1
            late = []
            for t in day:                                             # aynı gün önce satış girilmiş olabilir; alıştan sonra yeniden denenir
                if not self.apply(t, final=False):
                    late.append(t)
            for t in late:
                self.apply(t, final=True)
            self.settle(d)
        for p in b.pos.values():
            b.fee += p.fee
        return b

    def apply(self, t: dict, final: bool) -> bool:
        b, typ, d = self.b, t["typ"], t["d"]
        fee, tax = t.get("fee") or 0.0, t.get("tax") or 0.0
        if typ in CASH_T:
            if b.cash_on:
                r, u = self.rates(t, t["ccy"] or "TRY")
                x = abs(t["amt"] or 0) * (1 if typ.endswith("_GIR") else -1)
                self.pay(t, t["ccy"] or "TRY", -x, r)
                if typ.startswith("PARA"):                              # hesabın içinde çevrilen döviz portföye para girişi değildir; arada kaybolan masraftır
                    self.ext(d, x * r * u)
            return True
        if typ in ("FAIZ", "MASRAF") and not t["sym"]:
            r, u = self.rates(t, t["ccy"] or "TRY")
            x = abs(t["amt"] or 0) - (tax if typ == "FAIZ" else 0)
            x = x if typ == "MASRAF" else -x
            self.money(t, t["ccy"] or "TRY", x, r, u, None)
            b.other -= x * r * u
            return True
        p = self.pos(t["sym"])
        a = p.a
        if typ in ("FAIZ", "MASRAF") and (t["ccy"] or a["ccy"]) != a["ccy"]:      # dolarlık varlığın masrafı TL yazılmış olabilir
            r, u = self.rates(t, t["ccy"])
            own = self.env.rate(a["ccy"], d)
            x = (abs(t["amt"] or 0) - (fee + tax if typ == "FAIZ" else 0)) * (1 if typ == "FAIZ" else -1)
            p.real += x * r * u
            p.real_px += x * r * u
            p.real_own += x * r / own if own else 0.0
            p.fee += -x * r * u if typ == "MASRAF" else 0.0
            self.money(t, t["ccy"], -x, r, u, p)
            return True
        r, u = self.rates(t, a["ccy"])
        k = r * u
        q, px = t.get("qty") or 0.0, t.get("px")
        if a["kind"] == "FUT" and typ in ("AL", "SAT"):
            self.trade(t, a, q if typ == "AL" else -q, ((q if typ == "AL" else -q) * px * a["mult"] + fee + tax) * k)
            self.future(t, p, q if typ == "AL" else -q, px, fee + tax, r, u)
            return True
        if typ in ("AL", "BEDELLI"):
            c = q * px * a["mult"] + fee + tax
            if typ == "AL":
                self.trade(t, a, q, c * k)
            if a["kind"] == "OPT" and p.qty < -EPS:                    # açık pozisyonu kapatan alış
                n = min(q, -p.qty)
                w = n / -p.qty
                own, rep = p.cost(2) * w, p.cost(4) * w
                for x in p.lots:
                    for z in (1, 2, 3, 4):
                        x[z] *= 1 - w
                p.lots = [x for x in p.lots if abs(x[1]) > EPS]
                pay = c * n / q
                self.sale(t, p, n, px, -own * k, rep, -pay * k - rep, -pay - own, d, k)
                p.fee += (fee + tax) * n / q * k
                self.money(t, a["ccy"], pay, r, u, p)
                q, c = q - n, c - pay
                if q <= EPS:
                    self.step(d, p)
                    return True
            p.lots.append([d, q, c, c * r, c * k])
            p.bought += c * k
            p.bought_own += c
            p.fee += (fee + tax) * k
            if px and typ == "AL":
                b.hint.setdefault(t["sym"], []).append((d, px))
            self.money(t, a["ccy"], c, r, u, p)
            self.step(d, p)
        elif typ in ("SAT", "VIRMAN_CIK"):
            have = p.qty
            if q > have + EPS * max(1.0, have):
                if a["kind"] == "OPT" and typ == "SAT":
                    if have > EPS:
                        self.apply(dict(t, qty=have, fee=fee * have / q, tax=tax * have / q), True)
                        q, fee, tax = q - have, fee * (1 - have / q), tax * (1 - have / q)
                    c = q * px * a["mult"] - fee - tax                  # açığa satış: prim peşin alınır
                    self.trade(t, a, -q, -c * k)
                    p.lots.append([d, -q, -c, -c * r, -c * k])
                    p.fee += (fee + tax) * k
                    self.money(t, a["ccy"], -c, r, u, p)
                    self.step(d, p)
                    return True
                if not final:
                    return False
                self.note(t, "err", f"{a['code']}: {tr.day(d)} günü elde {_q(have)} adet varken {_q(q)} adet {'satılmış' if typ == 'SAT' else 'çıkarılmış'}; yalnız eldeki kadarı işlendi")
                if have <= EPS:
                    return True
                fee, tax, q = fee * have / q, tax * have / q, have
            own, tl, rep, dq = self.take(p, q)
            if typ == "SAT":
                net = q * px * a["mult"] - fee - tax
                self.trade(t, a, -q, -net * k)
                b.hint.setdefault(t["sym"], []).append((d, px))
                p.fee += (fee + tax) * k
                self.sale(t, p, q, px, net * k, rep, net * k - rep, net - own, dq / q, k)
                self.money(t, a["ccy"], -net, r, u, p)
            else:
                m = (self.env.close(t["sym"], d) or px or own / q / a["mult"]) * q * a["mult"] * k
                self.flow(d, -m, p)
                self.ext(d, -m)
                b.acts.append({"d": d, "sym": t["sym"], "k": "virman", "t": f"{_q(q)} adet çıktı; piyasa değeri {tr.fmt(m)}, maliyeti {tr.fmt(rep)}", "tx": t.get("id")})
            self.step(d, p)
        elif typ == "VIRMAN_GIR":
            c = q * px * a["mult"] + fee + tax
            m = (self.env.close(t["sym"], d) or px) * q * a["mult"] * k
            p.lots.append([d, q, c, c * r, c * k])
            p.bought += c * k
            p.bought_own += c
            p.pre += m - c * k                                         # virmandan önce birikmiş kâr: maliyete göre kârda var, portföy getirisinde yok
            self.flow(d, m, p)
            self.ext(d, m)
            self.step(d, p)
        elif typ == "FAIZ" and a["kind"] in PAPER:                      # tahvilin kuponu, kullanıcının yazdığı
            x = abs(t["amt"] or 0) - (fee + tax)
            self.dividend(d, p, x, x + fee + tax, r, u, t, False)
        elif typ == "TEMETTU":
            x = t["amt"] if t.get("amt") else q * (px or 0) - tax
            self.dividend(d, p, x, x + tax if t.get("amt") else q * (px or 0), r, u, t, False)
        elif typ in ("RUCHAN", "FAIZ"):
            x = abs(t["amt"] or 0) - (fee + tax)
            p.real += x * k
            p.real_px += x * k
            p.real_own += x
            if typ == "RUCHAN":
                b.sales.append({"d": d, "sym": t["sym"], "qty": None, "px": None, "net": x * k, "cost": 0.0, "pnl": x * k, "fx": 0.0, "ret": None, "days": None, "tx": t.get("id"), "what": "Rüçhan satışı"})
            self.money(t, a["ccy"], -x, r, u, p)
        elif typ == "MASRAF":
            x = abs(t["amt"] or 0)
            p.real -= x * k
            p.real_px -= x * k
            p.real_own -= x
            p.fee += x * k
            self.money(t, a["ccy"], x, r, u, p)
        elif typ == "BOLUNME" and not any(x is t for x in self.ratio.values()):      # kaynağın bildiği bölünme kendi gününde, event içinde uygulanır
            if q > 0 and p.qty > EPS:
                b.splits.setdefault(t["sym"], []).append((d, q))
                for x in p.lots:
                    x[1] *= q
                self.step(d, p)
        return True

    def sale(self, t, p, q, px, net, cost, pnl, pnl_own, ord_, k) -> None:
        p.real += pnl
        p.real_own += pnl_own
        p.real_px += pnl_own * k
        p.sold += net
        days = None
        if isinstance(ord_, float) and ord_ > 100000:
            days = round(stats.to_date(t["d"]).toordinal() - ord_)
        self.b.sales.append({"d": t["d"], "sym": t["sym"], "qty": q, "px": px, "net": net, "cost": cost, "pnl": pnl, "fx": pnl - pnl_own * k, "ret": pnl / cost * 100 if cost > 0 else None, "days": days, "tx": t.get("id"), "what": "Satış"})

    def future(self, t: dict, p: Pos, q: float, px: float, fee: float, r: float, u: float) -> None:
        """Vadelide anapara ödenmez: yalnız kapanan kısmın kâr-zararı ve komisyon paraya dönüşür. Açık kısım değer olarak kâr-zararıyla durur."""
        m, k, d = p.a["mult"], r * u, t["d"]
        have, gain = p.qty, 0.0
        if have * q < 0:
            n = min(abs(q), abs(have))
            w = n / abs(have)
            entry = p.cost(2) * w                                       # işaretli giriş tutarı
            gain = (n if have > 0 else -n) * px * m - entry
            for x in p.lots:
                for z in (1, 2, 3, 4):
                    x[z] *= 1 - w
            p.lots = [x for x in p.lots if abs(x[1]) > EPS]
            self.sale(t, p, n, px, gain * k, 0.0, gain * k, gain, d, k)
            q += n if q < 0 else -n
        if abs(q) > EPS:
            c = q * px * m
            p.lots.append([d, q, c, c * r, c * k])
        self.b.hint.setdefault(t["sym"], []).append((d, px))
        p.fee += fee * k
        p.real -= fee * k
        p.real_px -= fee * k
        p.real_own -= fee
        self.money(t, p.a["ccy"], fee - gain, r, u, p)
        self.step(d, p)

    def dividend(self, d: int, p: Pos, net: float, gross: float, r: float, u: float, t: Optional[dict], auto: bool, per: float = 0.0, q: float = 0.0) -> None:
        k = r * u
        p.div += net * k
        self.b.divs.append({"d": d, "sym": p.a["sym"], "net": net * k, "gross": gross * k, "own": net, "auto": auto, "per": per, "qty": q or p.qty, "tx": t.get("id") if t else None})
        self.money({"d": d, "sym": p.a["sym"], "id": t.get("id") if t else None}, p.a["ccy"], -net, r, u, p)

    def paper(self, sym: str, e: dict, p: Pos, q: float) -> None:
        """Tahvilin kuponu ya da itfası. Kullanıcının yazdığı faiz ve çıkış kaydı bunun yerine geçer."""
        b, d, a = self.b, e["d"], p.a
        per = "1 gram için" if a["mult"] == 1 else "100 nominal için"
        say = money(a["ccy"])
        if e["typ"] == "ITFA":
            if self.user_out.get(sym, 0) >= d:
                return
            if not self.auto:
                b.acts.append({"d": d, "sym": sym, "k": "atlandi", "t": f"Vadesi doldu; {per} {tr.fmt(e['x'])} {say} ödenir. Kaydın yok ve kendiliğinden ekleme kapalı"})
                return
            self.apply({"id": None, "d": d, "typ": "SAT", "sym": sym, "qty": q, "px": e["x"], "ccy": a["ccy"], "fx": None, "fee": 0.0, "tax": 0.0, "amt": None}, True)
            b.sales[-1]["what"] = "İtfa"
            b.acts.append({"d": d, "sym": sym, "k": "itfa", "t": f"Vadesi doldu: {_q(q)} nominal, {per} {tr.fmt(e['x'])} {say} ile geri ödendi"})
            return
        mine = next((x for x in self.user_div.get(sym, []) if not x[1] and -5 <= (tr.to_date(x[0]) - tr.to_date(d)).days <= 15), None)
        if mine:
            mine[1] = True
            b.acts.append({"d": d, "sym": sym, "k": "kupon", "t": "Kupon günü: senin kaydın kullanıldı", "own": True})
        elif e["x"] is None:
            b.acts.append({"d": d, "sym": sym, "k": "kupon?", "t": "Kupon günü; tutarı bültende yok. Hesabına yatanı “Faiz” olarak ekle"})
        elif not self.auto:
            b.acts.append({"d": d, "sym": sym, "k": "atlandi", "t": f"Kupon {per} {tr.fmt(e['x'], 4)} {say}; kaydın yok ve kendiliğinden ekleme kapalı"})
        else:
            r, u = self.env.rate(a["ccy"], d), self.env.unit(self.unit, d)
            if r is None or u is None:
                return
            cut = settings.get("bond_tax") if a["kind"] == "BOND" else 0.0
            gross = q * a["mult"] * e["x"]
            net = gross * (1 - (cut or 0) / 100)
            self.dividend(d, p, net, gross, r, u, None, True, e["x"], q)
            b.acts.append({"d": d, "sym": sym, "k": "kupon", "t": f"Kupon: {_q(q)} nominal, {per} {tr.fmt(e['x'], 4)} {say} = {tr.fmt(net)} {say}" + (f" (%{tr.fmt(cut, 1)} stopaj düşüldü)" if cut else "") + ("" if e["sure"] else "; tutar bültendeki son orandan hesaplandı")})

    def event(self, sym: str, e: dict) -> None:
        p = self.b.pos.get(sym)
        q = p.qty if p else 0.0
        if q <= EPS:
            return
        if e["typ"] in ("KUPON", "ITFA"):
            return self.paper(sym, e, p, q)
        b, d, far = self.b, e["d"], p.a["kind"] in ABROAD
        if far:
            self.abroad(sym, e, p, q)
        elif e["cash"]:                                                 # temettü, aynı gün bedelsiz varsa eski adede ödenir
            mine = next((x for x in self.user_div.get(sym, []) if not x[1] and -3 <= (tr.to_date(x[0]) - tr.to_date(d)).days <= 60), None)
            if mine:
                mine[1] = True
                b.acts.append({"d": d, "sym": sym, "k": "temettu", "t": f"Hisse başı brüt {tr.fmt(e['cash'], 4)} TL: senin kaydın kullanıldı", "own": True})
            elif self.auto:
                r, u = 1.0, self.env.unit(self.unit, d)
                if u is not None:
                    self.dividend(d, p, q * e["net"], q * e["cash"], r, u, None, True, e["net"], q)
                    b.acts.append({"d": d, "sym": sym, "k": "temettu", "t": f"{_q(q)} adet × net {tr.fmt(e['net'], 4)} TL = {tr.fmt(q * e['net'])} TL" + (" (stopaj %15 varsayıldı)" if e["guess"] else "")})
            else:
                b.acts.append({"d": d, "sym": sym, "k": "atlandi", "t": f"Hisse başı net {tr.fmt(e['net'], 4)} TL temettü dağıtıldı; kaydın yok ve kendiliğinden ekleme kapalı"})
        if e["paid"]:
            have = left = math.floor(q * e["paid"] + 1e-6)                # küsuratlı hak kullanılamaz
            for x in self.user_right.get(sym, []):
                if -10 <= (tr.to_date(x["d"]) - tr.to_date(d)).days <= 75 and left > 0:
                    n = min(left, x.get("qty") or left)                   # adedi yazılmayan rüçhan satışı kalan hakkın hepsidir
                    left -= n
                    if x["d"] > d:                                       # hak, kullanılana ya da satılana dek değerdir; yoksa getiri önce düşüp sonra sıçrar
                        b.rights.setdefault(sym, []).append((d, x["d"], n, x.get("px") or e.get("price") or 1.0))
            b.acts.append({"d": d, "sym": sym, "k": "bedelli" if left >= 1 or not have else "bedelli_ok", "paid": e["paid"], "q": left, "x": e.get("price") or 1.0,
                           "t": f"{_pc(e['paid'])} bedelli: {tr.fmt(have, 0)} adet hak, pay başına {tr.fmt(e.get('price') or 1.0)} TL. "
                           + ("Kaydın var." if left < 1 <= have else (f"Kaydında {tr.fmt(have - left, 0)} hak var; kalan {tr.fmt(left, 0)} hakkı kullandıysan" if left < have else "Kullandıysan") + " “Bedelli kullanımı”, hakkı sattıysan “Rüçhan satışı” işlemi ekle; eklemezsen fiyat düşüşü zarar görünür.")})
        if e["k"] != 1 and not far:
            for x in p.lots:
                x[1] *= e["k"]
            split = e.get("typ") == "KISMI BOLUNME"
            b.acts.append({"d": d, "sym": sym, "k": "adet", "t": (f"{_pc(e['k'] - 1)} bedelsiz: " if e["k"] > 1 else f"{'Kısmi bölünme' if split else 'Sermaye azaltımı'}, {_pc(1 - e['k'])}: ") + f"{_q(q)} → {_q(q * e['k'])} adet"
                           + (". Ayrılan şirketin paylarını “Virman girişi” ile ekle" if split else "")})
            self.step(d, p)


    def abroad(self, sym: str, e: dict, p: Pos, q: float) -> None:
        """Yabancı hissenin temettüsü (kendi parasıyla, brüt; stopaj oranı portföyün ayarındaysa düşülür) ve bölünmesi."""
        b, d, ccy = self.b, e["d"], p.a["ccy"]
        act = lambda k, t, **z: b.acts.append(dict({"d": d, "sym": sym, "k": k, "t": t}, **z))
        if e.get("odd"):
            act("atlandi", f"Kaynakta pay başına {tr.fmt(e['odd'], 4)} {ccy} temettü yazıyor, fiyatın yüzde 80'inden çok; eklenmedi. Doğruysa “Temettü” işlemi ekle")
        if e["cash"]:
            cut = min(100.0, max(0.0, self.wht.get(p.a["tax"], 0.0)))
            r, u, per = self.env.rate(ccy, d), self.env.unit(self.unit, d), e["cash"] * (1 - cut / 100)
            say = f"brüt {tr.fmt(e['cash'], 4)} {ccy}"
            if (sym, d) in self.paid:
                act("temettu", f"Hisse başı {say}: senin kaydın kullanıldı", own=True)
            elif not self.auto:
                act("atlandi", f"Hisse başı {say} temettü dağıtıldı; kaydın yok ve kendiliğinden ekleme kapalı")
            elif r is None or u is None:
                act("atlandi", f"Hisse başı {say} temettü dağıtıldı; o günün {ccy} kuru bilinmediği için eklenmedi")
            else:
                self.dividend(d, p, q * per, q * e["cash"], r, u, None, True, per, q)
                act("temettu", f"{_q(q)} adet × {say} = {tr.fmt(q * e['cash'])} {ccy}" + (f"; %{_short(cut)} stopajla net {tr.fmt(q * per)} {ccy}" if cut else ". Stopaj düşülmedi"))
        t = self.ratio.get((sym, d))
        k = t["qty"] if t else e["k"]
        if k != 1:
            for x in p.lots:
                x[1] *= k
            act("adet", (f"Bölünme, 1 pay {_short(k)} pay oldu: " if k > 1 else f"Pay birleştirme, {_short(1 / k)} pay 1 pay oldu: ") + f"{_q(q)} → {_q(q * k)} adet"
                + (f". Senin yazdığın oran kullanıldı; kaynakta {_short(e['k'])}" if t and abs(k / e["k"] - 1) > 0.001 else ""), **({"tx": t.get("id")} if t else {}))
            self.step(d, p)
        elif e.get("f", 1.0) != 1 and not t:
            act("ayrilma", f"Kaynak bu güne {tr.fmt(e['f'], 4)} katsayılı bir düzeltme yazmış; çoğunlukla bir bölümün ayrı şirket olarak ortaklara dağıtılmasıdır. Pay sayın değiştirilmedi. "
                "Yeni şirketin paylarını “Virman girişi” ile ekle; gerçekten bedelsiz ya da bölünmeyse oranı “Bölünme (elle)” ile yaz")


def _pc(x: float) -> str:
    """Oranın yüzdesi, gereksiz sıfır olmadan: %100 · %12,5 · %566,67"""
    return "%" + re.sub(r",?0+$", "", tr.fmt(x * 100, 2)) if abs(x * 100 - round(x * 100)) >= 0.005 else "%" + tr.fmt(x * 100, 0)


def _short(x: float) -> str:
    """Gereksiz sıfırı atılmış sayı: 4 · 1,1 · 26,375"""
    t = tr.fmt(x, 4)
    return re.sub(r",?0+$", "", t) if "," in t else t


def _q(x: float) -> str:
    return tr.fmt(x, 0 if abs(x - round(x)) < 5e-7 * max(1, abs(x)) else 3 if abs(x) >= 1 else 6)


def effect(t: dict, a: Optional[dict] = None) -> Optional[float]:
    """İşlemin hesaptaki paraya etkisi, kendi parasıyla: eksi ödeme, artı tahsilat. Para hareketi yoksa ya da tek işlemden bilinemiyorsa (vadeli, virman) None."""
    typ, cost, amt = t["typ"], (t.get("fee") or 0.0) + (t.get("tax") or 0.0), abs(t.get("amt") or 0.0)
    m = (t.get("qty") or 0.0) * (t.get("px") or 0.0) * ((a or {}).get("mult") or 1.0)
    if typ in ("AL", "SAT", "BEDELLI"):
        return None if (a or {}).get("kind") == "FUT" else m - cost if typ == "SAT" else -m - cost
    if typ == "TEMETTU":
        return amt or m - (t.get("tax") or 0.0)
    return {"PARA_GIR": amt, "PARA_CIK": -amt, "KUR_GIR": amt, "KUR_CIK": -amt, "MASRAF": -amt, "FAIZ": amt - cost, "RUCHAN": amt - cost}.get(typ)


def build(txs: Sequence[dict], env=None, method: str = "ort", auto: bool = True, cash: str = "oto", unit: str = "TRY", wht: Optional[Dict[str, float]] = None) -> Book:
    return _Engine(txs, env or Env(), method, auto, cash, unit, wht).run()


def merge(books: Sequence[Book]) -> Book:
    """Birden çok portföyün toplamı. Her portföyün kendi maliyet yöntemi ve nakit seçimi korunur."""
    if len(books) == 1:
        return books[0]
    o = Book(books[0].unit if books else "TRY", books[0].method if books else "ort")
    o.first = min((b.first for b in books if b.first), default=0)
    sq: Dict[str, List[List[tuple]]] = {}
    fq: Dict[str, List[List[tuple]]] = {}
    cq: Dict[str, List[List[tuple]]] = {}
    for b in books:
        o.cash_on = o.cash_on or b.cash_on
        o.tx_n += b.tx_n
        o.other += b.other
        o.fee += b.fee
        for f in ("sales", "divs", "acts", "issues"):
            getattr(o, f).extend(getattr(b, f))
        for f in ("inn", "out"):
            x = getattr(o, f)
            for d, v in getattr(b, f).items():
                x[d] = x.get(d, 0.0) + v
        for c, v in b.cash.items():
            o.cash[c] = o.cash.get(c, 0.0) + v
        for f in ("hint", "splits", "rights"):
            for s, v in getattr(b, f).items():
                z = getattr(o, f).setdefault(s, [])
                z.extend(x for x in v if f != "splits" or x not in z)     # aynı bölünme iki portföyde de yazılı olabilir
        for s, m in b.trades.items():
            z = o.trades.setdefault(s, {})
            for d, (q, paid) in m.items():
                y = z.setdefault(d, [0.0, 0.0])
                y[0] += q
                y[1] += paid
        for s, v in b.qsteps.items():
            sq.setdefault(s, []).append(v)
        for s, v in b.fsteps.items():
            fq.setdefault(s, []).append(v)
        for c, v in b.csteps.items():
            cq.setdefault(c, []).append(v)
        for s, p in b.pos.items():
            q = o.pos.get(s)
            if q is None:
                q = o.pos[s] = Pos(p.a)
            q.lots += [x[:] for x in p.lots]
            for f in ("real", "real_own", "real_px", "div", "fee", "bought", "bought_own", "sold", "pre"):
                setattr(q, f, getattr(q, f) + getattr(p, f))
            q.first, q.last = min(x for x in (q.first, p.first) if x) if q.first or p.first else 0, max(q.last, p.last)
            q.flows += p.flows
            for f in ("inn", "out"):
                x = getattr(q, f)
                for d, v in getattr(p, f).items():
                    x[d] = x.get(d, 0.0) + v
    for src, dst in ((sq, o.qsteps), (fq, o.fsteps), (cq, o.csteps)):
        for s, ls in src.items():
            dst[s] = _sum_steps(ls)
    for f in ("sales", "divs", "acts"):
        getattr(o, f).sort(key=lambda x: x["d"])
    return o


def _sum_steps(ls: List[List[tuple]]) -> List[tuple]:
    if len(ls) == 1:
        return ls[0]
    n = len(ls[0][0]) - 1
    days = sorted({x[0] for l in ls for x in l})
    cur = [[0.0] * n for _ in ls]
    ptr = [0] * len(ls)
    out = []
    for d in days:
        for i, l in enumerate(ls):
            while ptr[i] < len(l) and l[ptr[i]][0] <= d:
                cur[i] = list(l[ptr[i]][1:])
                ptr[i] += 1
        out.append((d, *[sum(c[z] for c in cur) for z in range(n)]))
    return out


# --- günlük değer -------------------------------------------------------------------------------------------------------
def timeline(b: Book, env=None) -> dict:
    """Günlük değer ve getiri: {d, v değer, net kümülatif net yatırılan, f günlük giriş − çıkış, r günlük getiri, i endeks (100), sym {sembol: değerler}, w uyarılar, end son gün, now son değeri çeviren kurun günü}

    Günün getirisi iki adımdır: eldekiler günü tam taşır, o gün alınan ve satılanlar yalnız işlem fiyatından kapanışa kadar sayılır.
    Böylece para girişi ne getiriyi seyreltir ne de şişirir."""
    env = env or Env()
    if not b.first:
        return {"d": [], "v": [], "net": [], "f": [], "r": [], "i": [], "sym": {}, "w": [], "end": 0, "now": 0}
    held = [s for s, p in b.pos.items() if abs(p.qty) > EPS]
    moves = {d for z in (b.inn, b.out, *b.trades.values()) for d in z}
    last = max([max([env.quote(s)["d"] or 0] + [d for d, _ in env.exdays(s)[-1:]]) for s in held] + [max(moves | {b.first})] + ([env.quote("IDX:XU100")["d"] or 0] if b.cash_on else []))
    last = min(max(last, b.first), env.today)
    far = {d for s, st in b.qsteps.items() if b.pos[s].a["kind"] in ABROAD for d in env.series(s)[0] if st[0][0] <= d <= (last if s in held else st[-1][0])}
    days = sorted(set(env.days(b.first, last)) | far | {d for d in moves if d <= last} | {b.first, last})      # BIST tatildeyken yabancı borsa açıktır
    n = len(days)
    at = {d: i for i, d in enumerate(days)}
    un = [env.unit(b.unit, d) for d in days]
    away = any(b.pos[s].a["ccy"] not in ("TRY", "TL", "") for s in held) or any(c != "TRY" and abs(v) > 0.005 for c, v in b.cash.items())
    now = env.today if away else days[-1]                               # yabancı paranın bugünkü değeri, borsalar kapalıyken de son kurladır
    un[-1] = env.unit(b.unit, now)
    fx: Dict[str, List[Optional[float]]] = {}

    def rate(ccy):
        if ccy not in fx:
            many = getattr(env, "rates", None) or (lambda c, ds: [env.rate(c, d) for d in ds])
            fx[ccy] = [1.0] * n if ccy in ("TRY", "TL", "") else many(ccy, days[:-1] + [now])
        return fx[ccy]

    val: Dict[str, List[float]] = {}
    fresh, tied = [0.0] * n, [0.0] * n                                    # o gün yapılan işlemlerin kapanışa kadarki kârı; teminatı bilinmeyen vadelinin büyüklüğü
    warn: List[str] = []
    for s, st in b.qsteps.items():
        a = b.pos[s].a
        ds, cs = env.series(s)
        adj = sorted(b.splits.get(s, [])) if a["kind"] in (*ABROAD, "CRY") else []   # kaynağın bilmediği bölünme elle yazılmış: geçmişi zaten düzeltilmiştir, ham fiyata geri çevrilir
        hint = sorted(b.hint.get(s, []))
        pts = [(d, c, True) for d, c in zip(ds, cs)]
        if not ds or (hint and hint[0][0] < ds[0]):
            pts = sorted(pts + [(d, c, False) for d, c in hint if not ds or d < ds[0]])
            if ds:
                warn.append(f"{a['code']}: {tr.day(ds[0])} öncesinin fiyat geçmişi yok; o güne kadar işlem fiyatı kullanıldı")
            elif a["kind"] != "OZEL":
                warn.append(f"{a['code']}: fiyat geçmişi yok; işlem fiyatı kullanıldı")
        q, ex = env.quote(s), env.exdays(s)
        fsteps, rights, deals = b.fsteps.get(s), b.rights.get(s, []), b.trades.get(s, {})
        r, out = rate(a["ccy"]), [0.0] * n
        i = j = pd = 0
        qty = ent = 0.0
        px: Optional[float] = None
        real = False
        for x, d in enumerate(days):
            while i < len(st) and st[i][0] <= d:
                qty = st[i][1]
                if fsteps:
                    ent = fsteps[i][2]
                i += 1
            while j < len(pts) and pts[j][0] <= d:
                pd, px, real = pts[j]
                j += 1
            deal = deals.get(d)
            if abs(qty) <= EPS and not deal:
                continue
            live = x == n - 1 and q["px"] and a["kind"] not in PAPER
            z, zd = (q["px"] / q.get("k", 1.0), q["d"] or d) if live else (px, pd)
            if z is not None and ex and zd < d:
                z *= _carry(ex, zd, d)
            if z is None:
                z = next((c for dd, c, _ in pts if dd > d), None)
            if z is None or r[x] is None or not un[x]:
                continue
            if real or live:
                for dd, k in adj:
                    if d < dd:
                        z *= k
            k = a["mult"] * r[x] * un[x]
            if deal:
                fresh[x] += deal[0] * z * k - deal[1]
            if abs(qty) <= EPS:
                continue
            out[x] = qty * z * k
            if a["kind"] == "FUT":
                tied[x] += 0.0 if b.cash_on else abs(out[x])
                out[x] -= ent * r[x] * un[x]
            for d0, d1, rq, rp in rights:
                if d0 <= d < d1:
                    out[x] += rq * max(0.0, z - rp) * k
        val[s] = out
    for c, st in b.csteps.items():
        r, out, i, x0 = rate(c), [0.0] * n, 0, 0.0
        for x, d in enumerate(days):
            while i < len(st) and st[i][0] <= d:
                x0 = st[i][1]
                i += 1
            out[x] = x0 * (r[x] or 0) * (un[x] or 0)
        val["NAKIT:" + c] = out
    for c, (d0, d1) in getattr(env, "lent", {}).items():
        warn.append(f"{c} kuru {'kaynaklarda yok' if d1 >= last else tr.day(d1) + ' gününe dek kaynaklarda yok'}; işleme yazdığın son kur kullanıldı")
    if any(tied):
        warn.append("Nakit izlenmediği için vadeli pozisyonda, sözleşme büyüklüğü kadar para bağlanmış sayıldı. Teminatı “Para girişi” olarak eklersen getiri gerçek paraya göre hesaplanır.")
    tot = [sum(v[x] for v in val.values()) for x in range(n)]
    f, rs, ix, net, k, acc = [], [], [], [], 100.0, 0.0
    for x, d in enumerate(days):
        gi, go = b.inn.get(d, 0.0), b.out.get(d, 0.0)
        p, t0 = (tot[x - 1], tied[x - 1]) if x else (0.0, 0.0)
        new = fresh[x]
        old = tot[x] - p - gi + go - new
        if p + t0 <= 0:                                                    # günün başında elde bir şey yok
            old, new = 0.0, old + new
        g = 1 + old / (p + t0) if old else 1.0
        base = max(p + old + max(0.0, gi - go), gi) + tied[x]
        g *= 1 + new / base if base > 0 else 1.0
        g = max(0.0, g)
        k = max(1e-9, k * g)                                               # her şeyi kaybeden portföye yeniden para konabilir; sıfıra inen endeks bir daha kıpırdamaz
        acc += gi - go
        f.append(gi - go)
        rs.append(g - 1)
        ix.append(k)
        net.append(acc)
    return {"d": days, "v": tot, "net": net, "f": f, "r": rs, "i": ix, "sym": val, "w": warn, "end": last, "now": now, "at": at}


# --- ölçüler --------------------------------------------------------------------------------------------------------------
def irr(b: Book, v: float, end: int, start: int = 0, v0: float = 0.0) -> Optional[float]:
    """Para ağırlıklı yıllık getiri (%). start verilirse o günkü değer yatırılmış sayılır."""
    fl = [(tr.to_date(d), -x) for d, x in b.inn.items() if d > start or not start] + [(tr.to_date(d), x) for d, x in b.out.items() if d > start or not start]
    if start and v0:
        fl.append((tr.to_date(start), -v0))
    if v:
        fl.append((tr.to_date(end), v))
    return stats.xirr(sorted(fl, key=lambda x: x[0])) if fl else None


def pos_irr(p: Pos, v: float, end: int) -> Optional[float]:
    fl = [(tr.to_date(d), x) for d, x in p.flows]
    if v:
        fl.append((tr.to_date(end), v))
    if not fl or (tr.to_date(end) - min(t for t, _ in fl)).days < 30:
        return None                                                      # bir aydan kısa sürede yıllık oran anlamsız büyür
    return stats.xirr(sorted(fl, key=lambda x: x[0]))


def period(b: Book, t: dict, start: int) -> dict:
    """start gününün kapanışından bugüne: {twr, pnl, base, v0, v1, days, contrib {sembol: (kâr, katkı %)}}
    Katkı = varlığın kârı ÷ (dönem başı değer + dönem içi girişlerin süreyle ağırlıklı toplamı)."""
    ds = t["d"]
    i = bisect_right(ds, start) - 1
    n = len(ds)
    a, z = tr.to_date(ds[i]) if i >= 0 else tr.to_date(ds[0]) - dt.timedelta(days=1), tr.to_date(ds[-1])
    span = max(1, (z - a).days)
    v0 = t["v"][i] if i >= 0 else 0.0
    base = v0
    for x in range(i + 1, n):
        base += t["f"][x] * (z - tr.to_date(ds[x])).days / span if t["f"][x] < 0 else t["f"][x] * max(1, (z - tr.to_date(ds[x])).days) / span
    con: Dict[str, Tuple[float, Optional[float]]] = {}
    for s, v in t["sym"].items():
        p = b.pos.get(s)
        if p is None:
            continue
        g = v[-1] - (v[i] if i >= 0 else 0.0) - sum(x for d, x in p.inn.items() if d > ds[i] or i < 0) + sum(x for d, x in p.out.items() if d > ds[i] or i < 0) if i >= 0 else v[-1] - sum(p.inn.values()) + sum(p.out.values())
        if g or v[-1] or (i >= 0 and v[i]):
            con[s] = (g, g / base * 100 if base > 0 else None)
    g0 = t["i"][i] if i >= 0 else 100.0
    pnl = t["v"][-1] - v0 - sum(t["f"][i + 1:])
    return {"twr": (t["i"][-1] / g0 - 1) * 100 if g0 else None, "pnl": pnl, "base": base, "v0": v0, "v1": t["v"][-1], "days": span, "contrib": con, "start": ds[i] if i >= 0 else ds[0], "i": i}


def today_gain(b: Book, t: dict, env) -> dict:
    """Son seansın kazancı: {sym varlık → kâr, pnl toplam, pct getiri %, i ve base önceki kapanışın sırası ve günü, day seans günü,
    late önceki seansta fiyatı olmayan varlık → değişimin başladığı eski fiyatın günü, own yabancı hisse → (kendi son seansı, ondan önceki kapanışın günü)}

    Ölçü BIST'in son seansıdır. Sabah borsa açılmadan yalnız kripto ve döviz oynamışken "bugün" denirse dünkü seans kaybolur. Yabancı hisse kendi borsasının
    son seansından ölçülür: Frankfurt iki gün kapalıyken İstanbul'un son günüyle ölçülse yalnız kur görünürdü. Beş günden eski seans sayılmaz."""
    out = {"sym": {}, "pnl": 0.0, "pct": None, "i": 0, "base": None, "day": None, "late": {}, "own": {}}
    ds = t["d"]
    if len(ds) < 2:
        return out
    home = any(abs(p.qty) > EPS and p.a["kind"] in ("EQ", "ETF", "FON", "FUT", "OPT") for p in b.pos.values())
    day = (env.quote("IDX:XU100")["d"] if home else 0) or ds[-1]
    at = lambda d: min(max(0, bisect_right(ds, d - 1) - 1), len(ds) - 2)
    i0, moved = at(day), 0.0
    for s, v in t["sym"].items():
        p, i = b.pos.get(s), i0
        if p is not None:
            made = lambda i: v[-1] - v[i] - sum(x for d, x in p.inn.items() if d > ds[i]) + sum(x for d, x in p.out.items() if d > ds[i])
            if p.a["kind"] in ABROAD and abs(p.qty) > EPS:
                own = env.quote(s)["d"]
                if own and (tr.to_date(day) - tr.to_date(own)).days <= 5:
                    i = at(own)
                    out["own"][s] = (own, ds[i])
                    moved += made(i) - made(i0)
            g = made(i)
            if g or v[-1] or v[i]:
                out["sym"][s] = g
            if abs(g) > 0.005 and p.a["kind"] != "OZEL" and not any(d > ds[i] for d in b.trades.get(s, {})):
                a = env.seen(s, ds[i])
                if a and len(cal.trading_days(cal.next_trading_day(a), ds[i])) > 1:      # yurt dışında bir günlük tatil olağandır
                    out["late"][s] = a
    pnl, pct = t["v"][-1] - t["v"][i0] - sum(t["f"][i0 + 1:]) + moved, (t["i"][-1] / t["i"][i0] - 1) * 100 if t["i"][i0] else None
    if any(b1 != ds[i0] for _, b1 in out["own"].values()):               # günleri ayrı olan kazançların toplamı: seans başındaki değere oranı
        was = t["v"][-1] - pnl
        pct = pnl / was * 100 if was > 0 else None
    out.update(pnl=pnl, pct=pct, i=i0, base=ds[i0], day=day)
    return out


def monthly(t: dict) -> Tuple[List[int], List[List[Optional[float]]]]:
    """(yıllar, yıl başına 12 ay + yıl toplamı) zaman ağırlıklı getiri, %"""
    out: Dict[int, List[Optional[float]]] = {}
    k: Dict[Tuple[int, int], float] = {}
    for d, r in zip(t["d"], t["r"]):
        q = (d // 10000, d // 100 % 100)
        k[q] = k.get(q, 1.0) * (1 + r)
    for (y, m), v in k.items():
        out.setdefault(y, [None] * 13)[m - 1] = (v - 1) * 100
    for y, row in out.items():
        g = 1.0
        for v in row[:12]:
            g *= 1 + (v or 0) / 100
        row[12] = (g - 1) * 100
    ys = sorted(out, reverse=True)
    return ys, [out[y] for y in ys]


def bench(name: str, days: Sequence[int], unit: str, env) -> List[Optional[float]]:
    """Ölçütün rapor birimindeki seviyesi. name: XU100 | TLREF | TUFE | ALTIN | USD | FAIZ | ENF ya da sembol (model/olcut.py)"""
    if name not in ("XU100", "TLREF", "TUFE", "ALTIN", "USD") and not name.startswith("IDX:"):
        from . import olcut
        out = olcut.seri(name, days, unit, env)
        if not any(out) and name not in ("FAIZ", "ENF"):
            req.gap(name.split(":")[-1])
        return out
    if name == "TLREF":
        ds, vs = _tlref()
    elif name == "TUFE":
        f = series.cpi_daily()
        ds, vs = list(days), [f(d) for d in days]
    else:
        s = {"XU100": "IDX:XU100", "ALTIN": "CMD:GRAMALTIN", "USD": "FX:USDTRY"}.get(name, name)
        ds, vs = env.series(s)
    if not ds:                                                     # ölçüt yoksa yalnız onun satırı boş kalır; nedeni ekranda yazar
        req.gap({"ALTIN": "gram altın", "USD": "dolar kuru"}.get(name, name.split(":")[-1]))
        return [None] * len(days)
    out = []
    for d in days:
        i = bisect_right(ds, d) - 1
        u = env.unit(unit, d)
        out.append(vs[i] * u if i >= 0 and vs[i] is not None and u else None)
    if name not in ("TLREF", "TUFE") and days and days[-1] >= ds[-1]:
        q = env.quote({"XU100": "IDX:XU100", "ALTIN": "CMD:GRAMALTIN", "USD": "FX:USDTRY"}.get(name, name))
        u = env.unit(unit, days[-1])
        if q["px"] and u:
            out[-1] = q["px"] * u
    return out


_tl: Tuple[int, tuple] = (0, ([], []))


def _tlref() -> Tuple[List[int], List[float]]:
    """Gecelik faizin birikimi: her gün o günün oranıyla, tatilde son oranla."""
    global _tl
    last = mdb.val("SELECT MAX(d) FROM obs WHERE id='TLREF'", default=0)
    if _tl[0] != last:
        rs = mdb.tuples("SELECT d,v FROM obs WHERE id='TLREF' ORDER BY d")
        ds, out, k = [], [], 100.0
        for i, (d, v) in enumerate(rs):
            ds.append(d)
            out.append(k)
            g = (tr.to_date(rs[i + 1][0]) - tr.to_date(d)).days if i + 1 < len(rs) else 1
            k *= 1 + v / 100 * g / 365
        _tl = (last, (ds, out))
    return _tl[1]


def same_money(b: Book, t: dict, ix: Sequence[Optional[float]]) -> Optional[float]:
    """Aynı giriş ve çıkışlar aynı günlerde ölçüte yapılsaydı bugünkü değer."""
    u = 0.0
    for f, x in zip(t["f"], ix):
        if f:
            if not x:
                return None
            u += f / x
    return u * ix[-1] if ix and ix[-1] else None


# --- depo ------------------------------------------------------------------------------------------------------------------
CONF = {"m": "ort", "div": True, "cash": "oto", "wht": {}, "b": ""}  # wht: borsa → yurt dışı temettü stopajı, %; b: kıyas (model/olcut.py), boşsa ülkenin ana endeksi


def cuts(text: str) -> Dict[str, float]:
    """Yurt dışı temettü stopajı: “ABD 20, Almanya 26,375” → {"US": 20.0, "DE": 26.375}. Okunamayan parça UserError."""
    out: Dict[str, float] = {}
    for m in re.finditer(r"([^\d%,;]+?)\s*[:=]?\s*%?\s*(\d{1,2}(?:[.,]\d{1,3})?|100)\s*%?\s*(?:[,;]\s*|\s+|$)", (text or "").strip()):
        k = dil.komutlar()
        b = borsa.named(m[1].strip()) or borsa.get(tr.upper(m[1].strip())) or (borsa.named(k.turkcesi(m[1])) if k and k.turkcesi(m[1]) else None)
        if b is None or b.id == "TR":
            raise UserError(f"“{m[1].strip()}” tanınmadı", hint="Ülke adı ya da kısaltması ve oran yaz: ABD 20, Almanya 26,375.")
        out[b.id] = float(m[2].replace(",", "."))
    if (text or "").strip() and not out:
        raise UserError("Stopaj oranları okunamadı", hint="Ülke adı ya da kısaltması ve oran yaz: ABD 20, Almanya 26,375.")
    return out


def cuts_text(q: Dict[str, float]) -> str:
    return ", ".join(f"{(borsa.get(k).country if borsa.get(k) else k)} {_short(v)}" for k, v in q.items())


def portfolios() -> List[dict]:
    return udb.rows("SELECT p.*, (SELECT COUNT(*) FROM tx WHERE pf=p.id) n FROM pf p ORDER BY p.id")


def conf(pid: int) -> dict:
    q = _saved(f"pf.{pid}")
    return {"b": q["b"] if isinstance(q.get("b"), str) else "", "m": q["m"] if q.get("m") in ("ort", "fifo") else CONF["m"], "div": bool(q.get("div", CONF["div"])), "cash": q["cash"] if q.get("cash") in ("oto", "acik", "kapali") else CONF["cash"],
            "wht": {k: float(v) for k, v in q["wht"].items() if borsa.get(k) and isinstance(v, (int, float)) and 0 <= v <= 100} if isinstance(q.get("wht"), dict) else {}}


def is_day(d) -> bool:
    try:
        return isinstance(d, int) and 19860101 <= d <= 99991231 and bool(tr.to_date(d))
    except ValueError:
        return False


def fault(t: dict, env: Env) -> Tuple[str, bool]:
    """(satır neden hesaba katılamıyor, kayıt sağlam da verisi mi eksik); sağlamsa ("", False). Yarım yazılmış, elle kurcalanmış ya da
    daha yeni bir sürümün yazdığı tek satır bütün portföyü götürmesin: hesaba girmez, ekranda nedeniyle görünür."""
    w = _flaw(t, env)
    if w:
        return w, False
    a = None
    if t["sym"]:
        try:
            a = env.asset(t["sym"])
        except UserError as e:                                        # hisse listesi eldedir; öteki türlerin listesi ya da bülteni sonradan inebilir
            k = t["sym"].split(":")[0]
            return str(e), e.status == 404 and k in HOLD and k != "EQ"
        if a["kind"] == "FUT" and t["typ"] not in FUT_T:
            return f"Vadelide {tr.lower(TYPES[t['typ']])} olmaz", False
    ccy = a["ccy"] if a else t["ccy"] or "TRY"
    if ccy != "TRY" and env.rate(ccy, env.today) is None:
        ok = pair(ccy) is not None
        return f"{ccy} kuru okunamadı; işleme kuru elle yazabilirsin" if ok else f"“{ccy}” para birimi tanınmıyor", ok
    if ccy != "TRY" and not t["fx"] and env.market(ccy, t["d"]) is None:
        return f"{tr.day(t['d'])} için {ccy} kuru yok; işleme kuru elle yazabilirsin", True
    return "", False


def _flaw(t: dict, env: Env) -> str:
    """Satırın kendisindeki bozukluk."""
    typ, d, s = t["typ"], t["d"], t["sym"]
    if typ not in TYPES:
        return f"“{typ}” bu sürümün tanıdığı bir işlem türü değil"
    if not is_day(d):
        return f"Tarih geçersiz: “{d}”"
    if d > env.today:
        return f"Tarih gelecekte: {tr.day(d)}"
    for k, n in (("qty", "Adet"), ("px", "Fiyat"), ("amt", "Tutar"), ("fee", "Komisyon"), ("tax", "Vergi"), ("fx", "Kur")):
        if t[k] is not None and (not isinstance(t[k], (int, float)) or not abs(t[k]) < 1e15):
            return f"{n} okunamıyor: “{t[k]}”"
    q, px, amt = t["qty"] or 0, t["px"], t["amt"]
    if typ in QTY_T and q <= 0:
        return "Adet yok" if typ != "BOLUNME" else "Bölünme oranı yok"
    if typ in PX_T and (px is None or px < 0):
        return "Fiyat yok"
    if (typ in AMT_T and not amt) or (typ == "TEMETTU" and not amt and not (q > 0 and px)):
        return "Tutar yok"
    if typ in SYM_T and not s:
        return "Sembol yok"
    return "Sembol okunamıyor" if s and not isinstance(s, str) else ""


def _split(rows: Sequence[dict], env: Env) -> Tuple[List[dict], List[dict]]:
    """(hesaba giren satırlar, girmeyenler). Girmeyenin nedeni why alanındadır; wait: kayıt sağlam, verisi eksik. Kodu sonradan değişen hisse bugünkü koduyla okunur."""
    if rows and not mdb.val("SELECT 1 FROM inst WHERE kind='EQ' LIMIT 1"):      # yoksa her satır "bulunamadı" görünür, kullanıcı sağlam kaydı siler
        raise UserError("Hisse listesi henüz inmedi", hint="İlk yükleme sürüyor; bitince portföy kendiliğinden hesaplanır. İşlemlerin duruyor.")
    typed: Dict[str, List[Tuple[int, float]]] = {}
    for t in rows:
        if tr.num(t["fx"]) and is_day(t["d"]) and isinstance(t["ccy"], str):
            typed.setdefault(t["ccy"], []).append((t["d"], t["fx"]))
    env.typed = {c: sorted(xs) for c, xs in typed.items()}
    rn, good, bad = renames(), [], []
    olds = {"EQ:" + r["old"] for r in rn}
    for t in rows:
        if t["sym"] in olds:
            t = dict(t, sym=renamed(t["sym"], day_at(t["created"]), rn))
        if t["ccy"] not in ("TRY", None):
            c = str(t["ccy"]).strip().upper()
            t = dict(t, ccy="TRY" if c in ("TL", "") else c)
        if t["sym"] and t["typ"] in CASH_T:
            t = dict(t, sym=None)
        w, wait = fault(t, env)
        (bad if w else good).append(dict(t, why=w, wait=wait) if w else t)
    return good, bad


def _raw(pid: int = 0) -> List[dict]:
    if pid < 0:                                                      # örnek portföy: işlemleri depoda değil, model/ornekpf.py kurar
        from . import ornekpf
        return ornekpf.islemler(pid)
    return udb.rows("SELECT * FROM tx WHERE pf=? ORDER BY d,id", pid) if pid else udb.rows("SELECT * FROM tx ORDER BY d,id")


def txs(pid: int = 0) -> List[dict]:
    """Hesaba giren işlemler."""
    return _split(_raw(pid), Env())[0]


def broken(pid: int = 0) -> List[dict]:
    """Hesaba girmeyen satırlar, nedeniyle (why)."""
    return _split(_raw(pid), Env())[1]


_mem: Dict[tuple, tuple] = {}
_lock = threading.Lock()


def clear() -> None:
    with _lock:
        _mem.clear()


def _sig(pid: int) -> tuple:
    if pid < 0:
        from . import ev
        return pid, ev.ev().id, settings.get("bond_tax"), str(conf(pid))
    r = udb.tuples("SELECT COUNT(*),MAX(id),TOTAL(qty),TOTAL(px),TOTAL(amt),TOTAL(d),TOTAL(fee),TOTAL(fx) FROM tx WHERE ?=0 OR pf=?", pid, pid)[0]
    return (pid, *r, settings.get("bond_tax"), tuple(sorted((p["id"], str(conf(p["id"]))) for p in portfolios() if not pid or p["id"] == pid)))


def view(pid: int = 0, unit: str = "TRY", method: str = "") -> Tuple[Book, dict, Env]:
    """Portföyün defteri ve günlük serisi. Kotasyon değiştikçe tazelenir; en çok 20 saniye bellekte durur."""
    sig, day = _sig(pid), (surum.rev(), cal.today())
    key = (sig, unit, method, *day)
    with _lock:
        x = _mem.get(key)
        same = next((v[2] for k, (ts, v) in _mem.items() if k[0] == sig and k[3:] == day and time.time() - ts < 20), None)
    if x and time.time() - x[0] < 20:
        return x[1]
    env = same or Env()                                              # aynı portföy başka birimle istenince fiyat ve kurlar yeniden okunmaz
    good, bad = _split(_raw(pid), env)
    bs = []
    for i in [p["id"] for p in portfolios()] if pid >= 0 else [pid]:
        ts = [t for t in good if t["pf"] == i]
        if ts:
            c = conf(i)
            q = build(ts, env, method or c["m"], c["div"], c["cash"], unit, c["wht"])
            for x in q.acts + q.issues:
                x["pf"] = i
            bs.append(q)
    b = merge(bs) if bs else Book(unit, method or "ort")
    b.bad = bad
    v = (b, timeline(b, env), env)
    with _lock:
        if len(_mem) > 24:
            _mem.clear()
        _mem[key] = (time.time(), v)
    return v


def holdings(pid: int = 0, unit: str = "TRY") -> List[dict]:
    """Açık pozisyonlar, değere göre büyükten küçüğe: [{sym, code, name, kind, ccy, sector, grp, qty, v, w}]. Nakit de satırdır."""
    b, t, env = view(pid, unit)
    out = []
    for s, v in t["sym"].items():
        x = v[-1] if v else 0.0
        if s.startswith("NAKIT:"):
            if abs(x) > 0.005:
                out.append({"sym": s, "code": s[6:], "name": f"Nakit {s[6:]}", "kind": "NAKIT", "ccy": s[6:], "sector": None, "grp": "", "qty": b.cash.get(s[6:], 0.0), "v": x})
        elif abs(b.pos[s].qty) > EPS:
            a = b.pos[s].a
            out.append({"sym": s, "code": a["code"], "name": a["name"], "kind": a["kind"], "ccy": a["ccy"], "sector": a["sector"], "grp": a["grp"], "qty": b.pos[s].qty, "v": x})
    tot = sum(x["v"] for x in out)
    for x in out:
        x["w"] = x["v"] / tot * 100 if tot > 0 else None
    return sorted(out, key=lambda x: -x["v"])


# --- eksik fiyat geçmişi -----------------------------------------------------------------------------------------------------
_warm: set = set()
_asked: Dict[str, float] = {}


def legs(ccy: str) -> List[str]:
    """Paranın TL karşılığını veren kurların kendileri: HKD → USDTRY, USDHKD"""
    s = (pair(ccy) or ("",))[0]
    return [r["sym"] for r in _parts(s)] if s else []


def jumped(r: dict) -> bool:
    """Kotasyonun önceki kapanışı depoda o günden önceki kapanıştan bir bölünme kadar ayrı: geçmiş, bölünmeden önce inmiş."""
    q = mdb.row("SELECT prev,json_extract(extra,'$.ld') ld FROM quotes WHERE sym=?", r["sym"])
    x = mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d<? ORDER BY d DESC LIMIT 1", r["id"], q["ld"] or 99999999) if q and q["prev"] else None
    k = q["prev"] / x[0][1] if q and x and x[0][1] and x[0][0] >= tr.ymd(cal.date() - dt.timedelta(days=12)) else 1.0
    return not 0.77 < k < 1.3


def warm(syms: Sequence[str]) -> List[str]:
    """Geçmişi istek üzerine gelen varlıkları (fon, yabancı hisse, kripto, altın…) ve yabancı paranın kurlarını arka planda tazeler; bitince ekranlar yenilenir. Dönen: indirilmekte olanlar."""
    todo, soon = [], set()
    for s in syms:
        r = inst.get(s)
        if r is None and s.split(":")[0] in ABROAD and time.time() - _asked.get(s, 0) > 3600:
            todo.append(s)                                         # piyasa deposu yeniden kurulmuş: elle eklenmiş yabancı kod listede yoktur, sorulunca tanınır
        if not r or r["kind"] in ("EQ", "ETF", "IDX", "FUT", "OPT", "MAC", "BOND", "EUB"):
            continue
        src = r["meta"].get("src") or ""
        if r["kind"] in ABROAD and jumped(r) and time.time() - bars._state(s) > 1800:
            soon.add(s)
        for x in (["CMD:XAUUSD", "FX:USDTRY"] if r["code"] in ("GRAMALTIN",) else [s] + (legs(r["ccy"] or "USD") if r["kind"] in ABROAD else [])):
            if x == s and src.startswith("="):
                continue
            if x in soon or time.time() - bars._state(x) > 12 * 3600:
                todo.append(x)
    with _lock:
        new = [s for s in dict.fromkeys(todo) if s not in _warm]
        _warm.update(new)
    if new:
        def go():
            n = 0
            for s in new:
                try:
                    if inst.get(s) is None:
                        _asked[s] = time.time()
                        if not inst.discover(s.split(":", 1)[1]):
                            continue
                    was = bars._state(s)
                    bars.ensure(s, 1800 if s in soon else 12 * 3600)
                    n += bars._state(s) > was                      # kaynak yanıt vermediyse haber verilmez: yenilenen ekran bu işi baştan başlatır, döngü sürerdi
                except (FetchError, UserError) as e:
                    log.info("Portföy fiyat geçmişi alınamadı %s: %s", s, e)
                finally:
                    with _lock:
                        _warm.discard(s)
            if n:
                clear()
                bus.publish("user", {"action": "fiyat"})
        threading.Thread(target=go, daemon=True, name="pf-fiyat").start()
    return [s for s in dict.fromkeys(todo) if not mdb.val("SELECT 1 FROM bars WHERE inst=? LIMIT 1", inst.iid(s) or 0)]


_seen: Dict[str, float] = {}


def settled(r: dict) -> bool:
    """Yabancı hissenin borsası kapalı ve kotasyonu son kapanıştan sonra alınmış: yeni seansa dek değişmez."""
    b = borsa.of(r) if r["kind"] in ABROAD else None
    if b is None or borsa.state(b)[0] in (borsa.ACIK, borsa.ARA):
        return False
    return mdb.val("SELECT fetched FROM quotes WHERE sym=?", r["sym"], default=0) >= borsa.last_close(b, late=0).timestamp() + 900


def oldest(rs: Sequence[dict]) -> List[dict]:
    """Fiyatı en eski alınan önde: her seferinde sınırlı sayıda soran iş sırayla hepsine yetişir."""
    at = dict(mdb.tuples(f"SELECT sym,fetched FROM quotes WHERE sym IN ({','.join('?' * len(rs))})", *[r["sym"] for r in rs])) if rs else {}
    return sorted(rs, key=lambda r: at.get(r["sym"]) or 0)


def live(syms: Sequence[str]) -> None:
    """Düzenli işin çekmediği kotasyonları (yabancı hisseler gibi) arka planda tazeler; ekran beklemez. Kapalı borsanın kapanıştan sonra alınmış fiyatı yeniden sorulmaz."""
    known = {r["sym"] for r in inst.world(*inst.WORLD)}
    now = time.time()
    rs = oldest([r for r in map(inst.get, syms) if r and r["kind"] in inst.WORLD and r["sym"] not in known and not (r["meta"].get("src") or "").startswith("=") and now - _seen.get(r["sym"], 0) > 120 and not settled(r)])[:50]
    if not rs:
        return
    _seen.update({r["sym"]: now for r in rs})

    def go():
        try:
            quotes.fetch_world(rs)
            clear()
            bus.publish("quotes", {})
        except FetchError as e:
            log.info("Kotasyon tazelenemedi: %s", e)
    threading.Thread(target=go, daemon=True, name="pf-kotasyon").start()


# --- işlem denetimi -----------------------------------------------------------------------------------------------------------
TYP_WORDS = {"AL": ("al", "alis", "alim", "buy", "b", "a", "satin alma", "alis islemi"), "SAT": ("sat", "satis", "satim", "sell", "s", "satis islemi"), "TEMETTU": ("temettu", "kar payi", "dividend", "div", "nakit temettu"),
             "PARA_GIR": ("para girisi", "para giris", "para yatirma", "yatirma", "deposit", "giris", "nakit giris", "gelen eft", "gelen havale"), "PARA_CIK": ("para cikisi", "para cikis", "para cekme", "cekme", "withdraw", "withdrawal", "cikis", "nakit cikis", "giden eft", "giden havale"),
             "FAIZ": ("faiz", "faiz geliri", "nema", "interest"), "MASRAF": ("masraf", "ucret", "komisyon", "fee", "saklama"), "VIRMAN_GIR": ("virman giris", "virman girisi", "transfer in", "virman gelen"), "VIRMAN_CIK": ("virman cikis", "virman cikisi", "transfer out", "virman giden"),
             "BEDELLI": ("bedelli", "bedelli kullanimi", "ruchan kullanimi", "ruchan kullanma"), "RUCHAN": ("ruchan", "ruchan satisi", "ruchan hakki satisi"), "BOLUNME": ("bolunme", "bolunme (elle)", "split"),
             "KUR_GIR": ("doviz cevirme, alinan",), "KUR_CIK": ("doviz cevirme, verilen",)}
_WORD = {w: k for k, ws in TYP_WORDS.items() for w in ws}
_HINT = (("TEMETTU", {"temettu"}), ("SAT", {"satis", "satim", "sat", "sell"}), ("AL", {"alis", "alim", "al", "alma", "buy"}))      # “Hisse Alış”, “Alış - Normal Emir”
_COST = {"komisyon", "komisyonu", "masraf", "masrafi", "ucret", "ucreti", "bsmv", "stopaj", "stopaji", "vergi", "vergisi"}


def day_of(x) -> int:
    """24.12.2026 · 24.12.26 · 2026-12-24 · 24 Ara 2026 → 20261224"""
    try:
        return tr.ymd(x)
    except ValueError:
        s = str(x).strip()
        m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2})(?:\s|$)", s)
        if m:
            return tr.ymd(f"{m[1]}.{m[2]}.20{m[3]}")
        m = re.match(r"^(\d{1,2})\s+([^\W\d]{3,})\.?\s+(\d{4})", s)
        i = next((i for i, a in enumerate(tr.AY) if m and tr.fold(m[2]).startswith(tr.fold(a))), None)
        if i is None:
            raise
        return tr.ymd(f"{m[1]}.{i + 1}.{m[3]}")


def label(sym: Optional[str]) -> str:
    """Dışa aktarılan tabloda sembolün yazımı: kod tek başına aynı varlığı bulmuyorsa TÜR:KOD."""
    if not sym or ":" not in sym:
        return sym or ""
    if sym.startswith("OZEL:"):
        return "ÖZEL:" + asset(sym)["name"]
    code = sym.split(":", 1)[1]
    try:
        return code if resolve(code)["sym"] == sym else sym
    except UserError:
        return sym


def typ_of(s: str) -> Optional[str]:
    """İşlem türü: tam ad, bilinen karşılıkları ya da içinde yalnız bir yönün sözcüğü geçen ad. İki yön birden ya da açığa satış → None."""
    t = tr.fold(s or "").strip()
    u = t.upper().replace(" ", "_")
    if u in TYPES or t in _WORD:
        return u if u in TYPES else _WORD[t]
    ws = set(re.findall(r"[a-z]+", t))
    if ws & {"aciga", "short", "odunc", "bedelli", "ruchan", "virman", "repo", "iptal", "iade", "iadesi", "kredi"}:
        return None
    if ws & _COST:
        return "MASRAF"
    if ws & {"eft", "havale", "fast"} and ws & {"gelen", "giden"}:
        return "PARA_GIR" if "gelen" in ws else "PARA_CIK"
    got = [k for k, h in _HINT if ws & h]
    return got[0] if len(got) == 1 or got[:1] == ["TEMETTU"] else None


def _minus(typ: str, v: Dict[str, Optional[float]], table: bool) -> Tuple[List[str], List[str]]:
    """(hatalar, uyarılar): eksi yazılmış sayılar. Ekstre çıkışı eksiyle yazar, yönü tür belirler; formda eksi bir yazım yanlışıdır."""
    err, warn = [], []
    for k, n in (("qty", "Adet"), ("px", "Fiyat"), ("fee", "Komisyon"), ("tax", "Vergi"), ("amt", "Tutar"), ("fx", "Kur")):
        if v[k] is None or v[k] >= 0:
            continue
        if not table or k in ("px", "fx"):
            err.append(f"{n} eksi olamaz" + ("; yönü işlem türü belirler" if k in ("qty", "amt") else ""))
        elif k == "qty" and typ in ("AL", "VIRMAN_GIR", "BEDELLI", "TEMETTU"):
            warn.append(f"Adet eksi yazılmış ama işlem türü {TYPES[typ]}")
        v[k] = abs(v[k])
    return err, warn


def _amount(t: dict, a: dict, amt: Optional[float], env) -> Tuple[List[str], List[str]]:
    """(hatalar, uyarılar): adet × fiyat, ekstredeki tutarı tutuyor mu? Yanlış okunan binlik ayırıcı ancak böyle görünür."""
    if not amt or t["typ"] not in ("AL", "SAT") or a["kind"] in ("FUT", "OPT") or not t["qty"] or not t["px"]:
        return [], []
    x, cost = t["qty"] * t["px"] * a["mult"], t["fee"] + t["tax"]
    fx = 1.0 if a["ccy"] == "TRY" else t.get("fx") or env.rate(a["ccy"], t["d"])
    k = min((amt / z for z in (x, x + cost, x - cost, *((x * fx,) if fx and fx != 1 else ())) if z > 0), key=lambda q: abs(math.log(q)), default=1.0)
    if abs(k - 1) <= 0.01 + 0.006 / t["px"] or abs(k - 1) < 0.2 and abs(amt - x) <= (30 if a["ccy"] == "TRY" else 3):      # iki haneye yuvarlanmış fiyat ve küçük işlemde asgari komisyon
        return [], []
    m = f"Adet × fiyat {tr.fmt(x)}, tabloda tutar {tr.fmt(amt)}"
    if a["kind"] in PAPER and abs(k - 1) < 0.35:
        return [], [m + "; fiyat işlemiş faiz hariç yazılmış olabilir"]
    if abs(k - 1) <= 0.03:
        return [], [m]
    big = next((z for z in (1000, 100, 10) if abs(k / z - 1) < 0.011 or abs(k * z - 1) < 0.011), None)
    return [m + (f": {tr.fmt(big, 0)} kat fark var, binlik ya da ondalık ayırıcı yanlış okunmuş" if big else "; ikisi birbirini tutmuyor")], []


def draft(x: Dict[str, Any], comm: Optional[float] = None, table: bool = False) -> Tuple[Optional[dict], List[str], List[str], List[str]]:
    """Formdan ya da tablodan gelen alanlar → (işlem, hatalar, uyarılar, bilgiler). Uyarı bir yanlışlık olasılığıdır, onay ister;
    bilgi yalnız yapılan varsayımı söyler. cevir: Env; satırın parası varlığınkinden farklıysa o günün kuruyla çevrilir. Kaydetmez."""
    err: List[str] = []
    warn: List[str] = []
    info: List[str] = []
    typ = x.get("typ") if x.get("typ") in TYPES else typ_of(str(x.get("typ") or ""))
    if not typ:
        return None, [f"İşlem türü anlaşılmadı: “{x.get('typ') or ''}”"], [], []
    try:
        d = day_of(x.get("d") or "")
    except ValueError:
        return None, [f"Tarih okunamadı: “{x.get('d') or ''}”" if x.get("d") else "Tarih gerekli"], [], []
    if d > cal.today():
        err.append(f"Tarih gelecekte: {tr.day(d)}")
    if d < 19860101:
        err.append(f"Tarih çok eski: {tr.day(d)}")
    v: Dict[str, Optional[float]] = {}
    bad = set()                                                       # okunamayan alana bir de "gerekli" denmesin
    for k, n in (("qty", "Adet"), ("px", "Fiyat"), ("fee", "Komisyon"), ("tax", "Vergi"), ("amt", "Tutar"), ("fx", "Kur")):
        raw = x.get(k)
        v[k] = num(raw)
        if v[k] is None and raw not in (None, "") and str(raw).strip() not in ("-", "–"):
            err.append(f"{n} okunamadı: “{raw}”")
            bad.add(k)
    e, w = _minus(typ, v, table)
    err += e
    warn += w
    raw = str(x.get("ccy") or "").strip()
    ccy = (MINOR.get(raw) or MINOR.get(raw.upper()) or ("",))[0] or tr.upper(raw)
    ccy = {"TL": "TRY", "₺": "TRY", "$": "USD", "€": "EUR", "£": "GBP", "HK$": "HKD", "RMB": "CNY", "YTL": "TRY"}.get(ccy, ccy)
    a = None
    if typ in SYM_T or (x.get("sym") and typ in ("FAIZ", "MASRAF")):
        try:
            a = resolve(str(x.get("sym") or ""), d, v["px"], ccy, elle=not table)
            a, i, w = elsewhere(str(x.get("sym") or ""), a, ccy, d, v["px"])
            i, warn = [i, _minor(a, raw, v, d)], warn + [w] * bool(w)
            info += [z for z in i if z]
            if a["sym"].endswith("ALTIN"):
                info.append(f"“{str(x['sym']).strip()}” {a['name']} sayıldı")
            code = inst._norm(str(x["sym"])).split(":")[-1]
            if a["code"] not in (code, code.split(".")[0].split(" ")[0]) and not a.get("was") and not a["sym"].endswith("ALTIN") and a["kind"] != "OZEL" and not i[0] and not w:
                info.append(f"“{str(x['sym']).strip()}” {where(a) if a['kind'] in ABROAD else a['code']} sayıldı")
            if a.get("was"):
                info.append(f"{a['was']} artık {a['code']}; kayıt yeni kodla yapılır")
        except UserError as e:
            err.append(str(e).rstrip(".") + (f". {e.hint}".rstrip(".") if e.hint else ""))
    if a and a["kind"] == "FUT" and typ not in FUT_T:
        err.append(f"Vadeli sözleşmede {tr.lower(TYPES[typ])} olmaz; alış ve satış gir")
    if typ in QTY_T and not v["qty"] and "qty" not in bad:
        err.append("Adet gerekli" if typ != "BOLUNME" else "Oran gerekli: 1 pay 10 pay olduysa 10 yaz")
    if typ in ("AL", "SAT", "VIRMAN_GIR") and v["px"] is None:
        if v["amt"] and v["qty"] and a:
            v["px"] = (v["amt"] + (-1 if typ != "SAT" else 1) * ((v["fee"] or 0) + (v["tax"] or 0))) / v["qty"] / a["mult"]
            info.append(f"Fiyat tutardan hesaplandı: {tr.fmt(v['px'], 4)}")
        elif "px" not in bad:
            err.append("Fiyat gerekli")
    elif typ in ("AL", "SAT", "BEDELLI") and v["px"] == 0:
        err.append("Fiyat sıfır olamaz" + ("; bedelsiz payı yazman gerekmez, program kendisi ekler" if typ == "AL" else ""))
    if typ == "BEDELLI" and v["px"] is None:
        e = _right(a["sym"], d) if a and d else None
        v["px"] = ca.issue_price(e) if e else 1.0
        info.append(f"Bedelli fiyatı {tr.fmt(v['px'])} TL alındı")
    if typ == "TEMETTU" and not v["amt"] and not (v["qty"] and v["px"]):
        err.append("Net tutarı ya da adet ile hisse başı temettüyü yaz")
    if typ in AMT_T and not v["amt"] and "amt" not in bad:
        err.append("Tutar gerekli")
    ccy = ccy or (a["ccy"] if a else "TRY")
    kat = _kat(ccy, a["ccy"], d, x["cevir"]) if a and x.get("cevir") and typ in SYM_T and ccy != a["ccy"] and a["kind"] in (*ABROAD, "CRY") else None
    if kat:                                                             # dosya parayı açıkça yazıyor: Frankfurt'ta avroyla alınan ABD hissesi
        v.update({k: v[k] * kat for k in ("px", "fee", "tax", "amt") if v[k]})
        info.append(f"Tutarlar {money(ccy)} yazılmış; o günün kuruyla çevrildi: 1 {money(ccy)} = {tr.fmt(kat, 4)} {money(a['ccy'])}")
        ccy = a["ccy"]
    if a and typ in SYM_T and ccy != a["ccy"]:
        r = (v["fx"] or Env().rate(a["ccy"], d)) if ccy == "TRY" and a["kind"] in ABROAD and v["px"] else None
        if r and fits(a["sym"], d, v["px"] / r) and not fits(a["sym"], d, v["px"]):      # Türk aracı kurumun ekstresi: yabancı hisse TL karşılığıyla
            v.update({k: v[k] / r for k in ("px", "fee", "tax", "amt") if v[k]}, fx=r)
            warn.append(f"{a['code']} {a['ccy']} ile fiyatlanır, satırdaki tutarlar TL görünüyor; {tr.fmt(r, 4)} kuruyla {a['ccy']} karşılığına çevrildi")
        else:
            warn.append(f"{a['code']} {a['ccy']} ile fiyatlanır; tutarlar {a['ccy']} sayıldı")
        ccy = a["ccy"]
    if ccy != "TRY" and pair(ccy) is None:
        err.append(f"{ccy} para birimi tanınmıyor")
    if typ in ("AL", "SAT") and v["fee"] is None and a and v["qty"] and v["px"]:
        bps = settings.get("commission_bps") if comm is None else comm
        if a["kind"] in ("EQ", "ETF") and bps:
            v["fee"] = round(v["qty"] * v["px"] * a["mult"] * bps / 10000, 2)
    t = {"d": d, "typ": typ, "sym": a["sym"] if a else None, "qty": v["qty"] if typ in QTY_T | {"TEMETTU"} else None, "px": v["px"] if typ in PX_T | {"TEMETTU"} else None, "ccy": ccy, "fx": v["fx"] if ccy != "TRY" else None,
         "fee": v["fee"] or 0.0, "tax": v["tax"] or 0.0, "amt": v["amt"] if typ in AMT_T | {"TEMETTU"} else None, "note": str(x.get("note") or "").strip()[:300]}
    if not err:
        env = Env()
        warn += _odd(t, a, env)
        r = env.market(ccy, d) if t["fx"] and t["fx"] == num(x.get("fx")) else None
        if r and round(t["fx"], fx_dec(r)) == round(r, fx_dec(r)):          # kutuya kendiliğinden gelen kur: boş saklanır ki kaynak düzelince kayıt da düzelsin
            t["fx"] = None
        if a:
            e, w = _amount(t, a, v["amt"], env)
            err += e
            warn += w
            w, i = price_check(t, a)
            lo, hi = span(a["sym"], d) if w and kat and t["px"] else (None, None)
            warn += [] if lo and hi and lo * 0.94 <= t["px"] <= hi * 1.06 else w      # Frankfurt, New York kapalıyken de işlem yapar; kur da günün ortasında oynar
            info += i
    return (None if err else t), err, warn, info


def _kat(a: str, b: str, d: int, env) -> Optional[float]:
    """O gün 1 birim a parası kaç b eder; kuru bilinmiyorsa None."""
    p, q = env.market(a, d) if a != "TRY" else 1.0, env.market(b, d) if b != "TRY" else 1.0
    return p / q if p and q else None


def _odd(t: dict, a: Optional[dict], env) -> List[str]:
    """Günün kurundan uzak ya da bilinmeyen kur ve olağandışı komisyon."""
    out = []
    r = env.market(t["ccy"], t["d"]) if t["fx"] else None
    if t["ccy"] != "TRY" and not t["fx"] and a and a["kind"] in ABROAD and env.market(t["ccy"], t["d"]) is None:
        out.append(f"{tr.day(t['d'])} için {t['ccy']} kuru bilinmiyor; “Kur” kutusuna 1 {t['ccy']} karşılığı TL'yi yaz, yoksa işlem hesaba girmeyebilir")
    if r and not 0.95 <= t["fx"] / r <= 1.05:
        out.append(f"Kur o günün kurundan uzak; {tr.day(t['d'])} {t['ccy']} {tr.fmt(r, 4)} TL'ydi")
    x = (t.get("qty") or 0) * (t.get("px") or 0) * (a["mult"] if a else 0)
    if t["typ"] in ("AL", "SAT") and x > 0 and t["fee"] > max(0.03 * x, 50 if t["ccy"] == "TRY" else 5):
        out.append(f"Komisyon, tutarın {tr.pct(t['fee'] / x * 100, 1)} kadarı")
    return out


def _right(sym: str, d: int) -> Optional[dict]:
    """Bu tarihte kullanılabilecek bedelli: hak günü en çok 75 gün önce ya da 10 gün sonra."""
    es = [e for e in (ca.events(sym[3:]) if sym.startswith("EQ:") else ()) if e["typ"] in ca.KINDS and (e["paid"] or 0) > 0 and -10 <= (tr.to_date(d) - tr.to_date(e["d"])).days <= 75]
    return es[-1] if es else None


def _bar(sym: str, d: int) -> Optional[dict]:
    """O günün ham mumu; vadeli ve opsiyonda VİOP bülteninden, geçmişi inmemiş yabancı hissede son kotasyon ya da saklanan kapanış."""
    if sym[:4] in ("FUT:", "OPT:"):
        return mdb.row("SELECT o,NULLIF(h,0) h,NULLIF(l,0) l,COALESCE(NULLIF(c,0),settle) c FROM viop WHERE code=? AND d=?", sym[4:], d)
    i = inst.iid(sym)
    r = mdb.row("SELECT o,h,l,c FROM bars WHERE inst=? AND d=?", i, d) if i else None
    if not i or sym.split(":")[0] not in ABROAD:
        return r
    if r is None:
        q = quotes.get(sym)
        if q["d"] == d and q["px"]:
            return {"o": q["o"], "h": q["h"], "l": q["l"], "c": q["px"]}
        ds, cs = yurtdisi.closes(sym)
        j = bisect_left(ds, d)
        r = {"o": None, "h": None, "l": None, "c": cs[j]} if j < len(ds) and ds[j] == d else None
    k = grown(splits(i), d) if r else 1.0
    return {f: x and x * k for f, x in r.items()} if r else None


def span(sym: str, d: int) -> Tuple[Optional[float], Optional[float]]:
    """O günün en düşük ve en yüksek fiyatı; mumu olmayan varlıkta kapanışın %10 çevresi, fiyat hiç yoksa (None, None)."""
    r = _bar(sym, d)
    if r and r["c"] and (r["h"] or sym.split(":")[0] not in ABROAD):
        return r["l"] or r["c"], r["h"] or r["c"]
    c = Env().close(sym, d)
    return (c * 0.9, c * 1.1) if c else (None, None)


def price_check(t: dict, a: dict) -> Tuple[List[str], List[str]]:
    """(uyarılar, bilgiler): fiyat o günün aralığında mı? Bölünmeye göre düzeltilmiş fiyatla giriş ayrıca tanınır."""
    out: List[str] = []
    d, px = t["d"], t.get("px")
    if t["typ"] in ("AL", "SAT") and px and a["kind"] in PAPER:
        return _paper_check(px, d, a)
    if t["typ"] not in ("AL", "SAT") or not px or a["kind"] == "OZEL":
        return out, []
    i = inst.iid(a["sym"])
    r = _bar(a["sym"], d)
    if a["kind"] in ("EQ", "ETF") and t["qty"] and abs(t["qty"] - round(t["qty"])) > EPS and a["kind"] == "EQ":
        out.append("Adet küsuratlı; BIST'te alım satım tam paydır")
    if r is None:
        if a["kind"] in ("EQ", "ETF", "FUT"):
            if not cal.is_trading_day(d):
                out.append(f"{tr.day(d)} borsa kapalıydı")
            elif d == cal.today() and a["kind"] != "FUT":
                p = Env().close(a["sym"], d)                           # önceki kapanış, bugün hak kullanımı varsa ona göre
                if p and not 0.78 <= px / p <= 1.22:                   # günlük sınır %10; ilk günler ve bazı pazarlar için payı geniş
                    out.append(f"Fiyat bugünkü sınırların dışında görünüyor; önceki kapanış {tr.fmt(p)}")
            elif d < cal.today() and i:
                lo = mdb.val("SELECT MIN(d) FROM bars WHERE inst=?", i)
                if not lo or lo > d:
                    return out, ["O günün fiyatı depoda yok; fiyat denetlenemedi"]
                out.append(f"{a['code']} o gün işlem görmemiş")
            return out, []
        if a["kind"] in ABROAD and i:
            ends, b = mdb.tuples("SELECT MIN(d),MAX(d) FROM bars WHERE inst=?", i)[0], borsa.of(inst.get(a["sym"]))
            if ends[0] and ends[0] < d < ends[1] or b and tr.to_date(d).weekday() not in b.days:
                return out + [f"{a['code']} {tr.day(d)} günü işlem görmemiş; {b.country + ' borsası' if b else 'borsa'} o gün kapalı olabilir"], []
        ds, cs = Env().series(a["sym"])                              # hesaplanan fiyat (gram altın gibi): kapanışın çevresi
        j = bisect_right(ds, d) - 1
        if j < 0 or (tr.to_date(d) - tr.to_date(ds[j])).days > 7:
            return out, ["O günün fiyatı depoda yok; fiyat denetlenemedi"]
        r = {"o": None, "h": None, "l": None, "c": cs[j]}
    if a["kind"] == "OPT" and not r["h"]:                             # o gün işlem görmemiş opsiyonun uzlaşması kuramsaldır, piyasa fiyatı ondan uzak olabilir
        return out, []
    lo, hi = (r["l"] or r["c"]), (r["h"] or r["c"])
    slack = 0.005 if r["h"] and a["kind"] in ("EQ", "ETF") else 0.1 if a["kind"] in ABROAD and not r["h"] else 0.03      # aralığı bilinmeyen yabancı hissede yalnız kapanışın çevresi
    if lo * (1 - slack) <= px <= hi * (1 + slack):
        return out, []
    dec = a["dec"] if a["kind"] in ABROAD else 2                      # yende bir, wonda sıfır basamak
    rng = f"{tr.fmt(lo, dec)}–{tr.fmt(hi, dec)}" if lo != hi else tr.fmt(lo, dec)
    if a["kind"] == "EQ":
        for adj, why in (("split", "bölünme sonrasına"), ("all", "bölünme ve temettüye")):
            k = (ca.cumulative(a["code"], [d, cal.today()], adj) or [1.0])[0]
            if k < 0.999 and lo * k * (1 - 0.01) <= px <= hi * k * (1 + 0.01):
                return out + [f"Fiyat {why} göre düzeltilmiş görünüyor. O günkü ham fiyat {rng} TL'ydi. O günkü adet ve fiyatı gir; bedelsizi program kendisi uygular."], []
    own = f"{rng} {a['ccy']}" if a["kind"] in ABROAD else rng
    k = grown(splits(i), d) if a["kind"] in ABROAD else 1.0
    if abs(k - 1) > 1e-6 and lo / k * (1 - slack) <= px <= hi / k * (1 + slack):
        return out + [f"Fiyat sonraki bölünmeye göre düzeltilmiş görünüyor; o günkü ham fiyat {own}. O günkü adet ve fiyatı gir, bölünmeyi program kendisi uygular"], []
    if a["kind"] in ABROAD and k == 1:
        k = px / r["c"]
        n = next((m for m in (1.5, 2, 3, 4, 5, 7, 8, 10, 15, 20, 25, 30, 40, 50) if abs(k / m - 1) < 0.04), None)
        if n:
            return out + [f"Bu hisse sonradan 1'e {tr.fmt(n, 1 if n % 1 else 0)} bölünmüş görünüyor; geçmiş fiyatı {own}. Ya bugünkü adet ve fiyatla gir (adet × {tr.fmt(n, 1 if n % 1 else 0)}) ya da böyle bırakıp bölünme günü “Bölünme (elle)” ekle."], []
    return out + [f"Fiyat o günün aralığı dışında: {own}"], []


def _paper_check(px: float, d: int, a: dict) -> Tuple[List[str], List[str]]:
    """Tahvilde fiyat, işlemiş faiz dahil ödenen tutardır; temiz fiyat ya da enflasyon katsayısı eklenmemiş fiyat ayrıca tanınır."""
    p = kupon.paper(a["sym"])
    x, c = (p.full(d), p.clean(d)) if p else (None, None)
    if not x or not c:
        return [], ["O günün fiyatı depoda yok; fiyat denetlenemedi. Fiyat, işlemiş faiz dahil ödediğin tutardır"]
    far = lambda z: abs(math.log(px / z))
    per = "1 gram" if a["mult"] == 1 else "100 nominal"
    bare = min(far(z) for z in (c, c * p.ratio(d), c + p.accrued(d)))
    if far(x) <= 0.012 or far(x) <= 0.05 and far(x) <= bare:
        return [], []
    if bare < 0.02:
        return [f"Fiyat, işlemiş faiz{' ve enflasyon farkı' if p.k else ''} hariç yazılmış görünüyor. O gün {per} için ödenen tam tutar {tr.fmt(x, 3)} dolayındaydı; ödediğin toplam ÷ nominal × 100 yaz"], []
    return [f"Fiyat o günün tam değerinden uzak: {per} için {tr.fmt(x, 3)}"], []


def shortage(pid: int, new: Sequence[dict], drop: Sequence[int] = ()) -> List[str]:
    """Bu işlemler eklenirse (ya da silinirse) elde olmayanın satıldığı yerler."""
    ts = [t for t in txs(pid) if t["id"] not in drop] + [dict(t, id=t.get("id") or 10 ** 9 + i) for i, t in enumerate(new)]
    c = conf(pid)
    return [i["msg"] for i in build(ts, Env(), c["m"], False, c["cash"]).issues if i["lvl"] == "err"]


COLS = ("d", "typ", "sym", "qty", "px", "ccy", "fx", "fee", "tax", "amt", "note")


def put(pid: int, ts: Sequence[dict], batch: str = "") -> int:
    """Yalnız yazar; denetimle aynı kilit altında çağrılabilir. Bittiğinde add ya da çağıran warm() ile fiyatları ister."""
    if not udb.val("SELECT 1 FROM pf WHERE id=?", pid):
        raise UserError("Portföy bulunamadı", 404)
    now = time.time()
    udb.many(f"INSERT INTO tx(pf,{','.join(COLS)},batch,created) VALUES(?,{','.join('?' * len(COLS))},?,?)", [(pid, *[t.get(k) for k in COLS], batch or None, now) for t in ts])
    clear()
    return len(ts)


def add(pid: int, ts: Sequence[dict], batch: str = "") -> int:
    n = put(pid, ts, batch)
    warm([t["sym"] for t in ts if t.get("sym")])
    return n

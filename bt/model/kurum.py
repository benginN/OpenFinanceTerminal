"""Aracı kurumların ve portföy programlarının dışa aktarım dosyası → işlem satırı.

Biçim, sütun adlarından tanınır; satırın ne olduğu kurumun kendi sözcüğünden (“Reinvest Shares”, “CDIV”, “TRADING/BUY”) bulunur. Anlaşılmayan satır atlanmaz,
kendi adıyla listelenir. Kesilen vergi aynı günün temettüsüne eklenir, döviz çevirme iki nakit satırı olur, komisyon fiyatın parasına çevrilir.
Sembol önce ISIN'den, yoksa koddan ve paradan, yalnız depodaki listeyle bulunur; ağa çıkmaz. Bulunamayan sorulur (sor), yanıt esle ile geri gelir.

Yeni biçim eklemek: BICIM'e bir satır, tests/kurum/ altına uydurma verili bir örnek dosya. Sütun adlarının nereden alındığı “kaynak” alanındadır.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import unicodedata
from collections import Counter
from fractions import Fraction
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from . import inst, pf

MOST = 20000                                 # dosyada en çok satır
NAKIT_FON = {"SPAXX", "FDRXX", "FZFXX", "SPRXX", "FZDXX", "FDLXX", "FCASH", "SWVXX", "SNSXX", "SNAXX", "SWGXX", "SNOXX", "SNVXX", "SWTXX", "VMFXX", "VMRXX", "VUSXX"}      # payı hep 1 dolar olan para piyasası fonları
MADEN = {"NASDAQ": "", "NYSE": "", "NYSEARCA": "", "NYSEAMERICAN": "", "BATS": "", "AMEX": "", "OTCMKTS": "", "LON": "L", "ETR": "DE", "FRA": "DE", "EPA": "PA", "AMS": "AS", "BIT": "MI", "BME": "MC", "SWX": "SW", "VTX": "SW", "STO": "ST", "CPH": "CO",
         "HEL": "HE", "TYO": "T", "HKG": "HK", "KRX": "KS", "KOSDAQ": "KQ", "TSE": "TO", "ASX": "AX", "NSE": "NS", "BOM": "NS", "SGX": "SI", "BVMF": "SA", "IST": "IS", "TPE": "TW", "WSE": "WA", "VIE": "VI", "EBR": "BR", "ELI": "LS", "JSE": "JO"}      # Google Finance'in borsa adı → kod eki
KRIPTO = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL", "ripple": "XRP", "cardano": "ADA", "dogecoin": "DOGE", "avalanche-2": "AVAX", "binancecoin": "BNB"}      # CoinGecko'nun adları (Ghostfolio)


def norm(s: str) -> str:
    """Sütun ve tür adı: küçük harf, aksansız, noktalamasız. “Fees & Comm” → fees comm, “Gebühren” → gebuhren"""
    s = "".join(c for c in unicodedata.normalize("NFKD", tr.fold(str(s or ""))) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def say(s: Any, virgul: bool = False) -> Optional[float]:
    """Hücredeki sayı: “$1,234.56”, “(1,234.56)”, “-€30.93”, “USD 222.54”, “26,45”. virgul: dosyada ondalık ayırıcı virgüldür."""
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s or "").strip()
    if re.match(r"^[-+]?\d+(\.\d+)?[eE][-+]?\d+$", s):
        return float(s)
    t = re.sub(r"[^\d.,()\-−]", "", s)
    if not re.search(r"\d", t):
        return None
    eksi, t = bool(re.search(r"[(\-−]", t)), re.sub(r"[()\-−]", "", t)
    c, p = t.rfind(","), t.rfind(".")
    if c >= 0 and p >= 0:
        t = t.replace(",", "") if p > c else t.replace(".", "").replace(",", ".")
    elif c >= 0:
        t = t.replace(",", "") if t.count(",") > 1 or not virgul and re.match(r"^[1-9]\d{0,2},\d{3}$", t) else t.replace(",", ".")
    elif t.count(".") > 1 or virgul and re.match(r"^[1-9]\d{0,2}\.\d{3}$", t):
        t = t.replace(".", "")
    try:
        return -float(t) if eksi else float(t)
    except ValueError:
        return None


_AY = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def gun(s: str, ay_once: bool = False) -> int:
    """Tarih → 20261224; okunamıyorsa 0. “06/10/2024 as of 06/07/2024”: ikincisi işlemin kendi günüdür."""
    s = re.split(r"\s+as of\s+", str(s or "").strip())[-1]
    m = re.match(r"^(\d{4})[-/.]?(\d{2})[-/.]?(\d{2})(?!\d)", s)
    y, a, g = (int(m[1]), int(m[2]), int(m[3])) if m else (0, 0, 0)
    if not m:
        m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)", s)
        if m:
            y, a, g = int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[1 if ay_once else 2]), int(m[2 if ay_once else 1])
        else:
            m = re.match(r"^([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})", s)
            k = re.match(r"^(\d{1,2})[ -]([A-Za-z]{3})[a-z]*[ -](\d{4}|\d{2})(?!\d)", s)
            if m:
                y, a, g = int(m[3]), _AY.get(m[1].lower(), 0), int(m[2])
            elif k:
                y, a, g = int(k[3]) + (2000 if len(k[3]) == 2 else 0), _AY.get(k[2].lower(), 0), int(k[1])
    try:
        return tr.ymd(dt.date(y, a, g))
    except ValueError:
        return 0


class Satir:
    """Tablonun bir satırı; hücreye sütunun normalleştirilmiş adıyla erişilir. Aynı ada uyan ilk sütun alınır, olmayan sütun boş metindir."""
    __slots__ = ("ad", "n", "c")

    def __init__(self, ad: Sequence[str], n: int, c: Sequence[str]):
        self.ad, self.n, self.c = ad, n, c

    def __getitem__(self, k: str) -> str:
        i = next((i for i, a in enumerate(self.ad) if a == k), -1)
        return self.c[i].strip() if 0 <= i < len(self.c) else ""

    def one(self, *ks: str) -> str:
        """Verilen sütunlardan ilk dolu olanı"""
        return next((v for v in map(self.__getitem__, ks) if v), "")

    def bas(self, k: str, yan: int = 0) -> str:
        """Adı k ile başlayan ilk sütunun hücresi; yan=1: hemen sağındaki adsız sütun (DEGIRO tutarın parasını oraya yazar)."""
        i = next((i for i, a in enumerate(self.ad) if a.startswith(k)), -1)
        return "" if i < 0 or i + yan >= len(self.c) or yan and i + yan < len(self.ad) and self.ad[i + yan] else self.c[i + yan].strip()


class Defter:
    """Biçimin yazdığı satırlar. Tutar, komisyon ve vergi fiyatın parasıyladır (ccy)."""

    def __init__(self, esle: Dict[str, str], virgul: bool = False):
        self.xs: List[dict] = []
        self.esle, self.virgul, self.env = esle, virgul, pf.Env()
        self.sor: Dict[str, dict] = {}                                # bulunamayan sembol → {ad, ccy, n}
        self.elde: Dict[str, float] = {}                              # dosyanın kendi yazdığı bugünkü adetler
        self.hesap: set = set()
        self.notlar: List[str] = []
        self._b: Dict[tuple, Optional[str]] = {}

    def say(self, s: Any) -> float:
        return say(s, self.virgul) or 0.0

    # -- sembol --
    def bul(self, kod: str = "", isin: str = "", ccy: str = "", ad: str = "", tur: str = "") -> str:
        """Programdaki sembol; bulunamadıysa kullanıcıya sorulacak ad. tur: “us” ABD kurumunun kodu, “y” Yahoo yazımı, “k” kripto."""
        kod, isin = kod.strip().upper(), isin.strip().upper()
        k = isin or kod
        q = (kod, isin, ccy, tur)
        if q not in self._b:
            self._b[q] = self.esle.get(k) or _ara(kod, isin, ccy, tur)
        if self._b[q]:
            return self._b[q] or ""
        if k:
            z = self.sor.setdefault(k, {"ad": "", "ccy": ccy, "n": 0})
            z["ad"], z["n"] = z["ad"] or ad or (kod if isin else ""), z["n"] + 1
        return k

    def kur(self, x: float, a: str, b: str, d: int, oran: float = 0.0) -> float:
        """x tutarını a parasından b parasına çevirir. oran: dosyanın yazdığı kur, 1 a = oran b."""
        if not x or a == b or not a or not b:
            return x
        if oran:
            return x * oran
        p, q = self.env.rate(a, d), self.env.rate(b, d)
        return x * p / q if p and q else x

    # -- satır --
    def koy(self, r: Satir, typ: str, d: int, sym: str = "", qty: float = 0.0, px: Optional[float] = None, ccy: str = "", amt: Optional[float] = None, fee: float = 0.0, tax: float = 0.0, note: str = "", **ek) -> None:
        self.xs.append(dict({"n": r.n, "typ": typ, "d": d, "sym": sym, "qty": abs(qty) or None, "px": px, "ccy": ccy, "amt": abs(amt) if amt else None, "fee": abs(fee), "tax": abs(tax), "note": note[:120]}, **ek))

    def para(self, r: Satir, d: int, x: float, ccy: str, note: str = "") -> None:
        if x:
            self.koy(r, "PARA_GIR" if x > 0 else "PARA_CIK", d, ccy=ccy, amt=x, note=note)

    def gelir(self, r: Satir, d: int, x: float, ccy: str, note: str = "", sym: str = "") -> None:
        """Faiz, ücret, iade: artıysa gelir, eksiyse masraf."""
        if x:
            self.koy(r, "FAIZ" if x > 0 else "MASRAF", d, sym, ccy=ccy, amt=x, note=note)

    def cevir(self, r: Satir, d: int, x: float, ccy: str, note: str = "") -> None:
        """Döviz çevirmenin bir bacağı."""
        if x:
            self.koy(r, "KUR_GIR" if x > 0 else "KUR_CIK", d, ccy=ccy, amt=x, note=note)

    def temettu(self, r: Satir, d: int, sym: str, x: float, ccy: str, tax: float = 0.0, note: str = "") -> None:
        """x hesaba geçen net tutar. Eksi satır önceki ödemenin geri alınmasıdır."""
        if x > 0:
            self.koy(r, "TEMETTU", d, sym, ccy=ccy, amt=x, tax=tax, note=note)
        elif x < 0:
            self.koy(r, "_IADE", d, sym, ccy=ccy, amt=x, note=note)

    def vergi(self, r: Satir, d: int, sym: str, x: float, ccy: str) -> None:
        """Ayrı satırda yazılan stopaj: eksi kesinti, artı iade. Aynı günün temettüsüne eklenir (_stopaj)."""
        if x:
            self.koy(r, "_VERGI", d, sym, ccy=ccy, x=x, amt=x)

    def pay(self, r: Satir, d: int, sym: str, q: float, note: str = "", px: Optional[float] = None, ccy: str = "") -> None:
        """Para ödenmeden gelen ya da giden pay. Maliyeti dosyada yoksa o günün kapanışı yazılır, onay ister."""
        warn = []
        if q > 0 and px is None:
            px = self.env.close(sym, d) if ":" in sym else None
            ccy, warn = (pf.asset(sym)["ccy"], ["Payın maliyeti dosyada yok; o günün kapanışı yazıldı. Gerçek maliyetini biliyorsan kaydettikten sonra düzelt"]) if px else (ccy, [])
        self.koy(r, "VIRMAN_GIR" if q > 0 else "VIRMAN_CIK", d, sym, q, px if q > 0 else None, ccy, note=note, warn=warn)

    def ek(self, r: Satir, d: int, sym: str, q: float) -> None:
        """Bölünmeyle gelen (eksiyse birleşmeyle giden) pay; oran, dosyadaki adetten bulunur (_bol)."""
        self.koy(r, "_EK", d, sym, x=q, qty=q)

    def bol(self, r: Satir, d: int, sym: str, oran: float) -> None:
        self.koy(r, "BOLUNME", d, sym, oran)

    def gec(self, r: Satir, neden: str) -> None:
        self.xs.append({"n": r.n, "skip": neden, "ham": r})

    def yok(self, r: Satir, neden: str) -> None:
        """Hesaba katılamayan satır: önizlemede hata olarak durur."""
        self.xs.append({"n": r.n, "err": [neden], "ham": r})


_TOPLAM, _PARASI = "total ", "currency "                              # “Total (EUR)”, “Currency (Total)”
ACIGA = "Açığa satış izlenmiyor; bu satır eklenmez"
OPSIYON = "Yurt dışı opsiyonu ve vadelisi izlenmiyor; bu satır eklenmez"
FON = "Hesaptaki paranın durduğu para piyasası fonu; nakit sayılır"
IC = "Hesap içi aktarım; parayı ve payı değiştirmez"
BOLUNDU = "Bölünmeyi program kaynağın kaydından kendisi uygular"


def _elle(ne: str) -> str:
    return f"“{ne}” kendiliğinden işlenemiyor; sonucunu elle gir"


def _bilinmiyor(ne: str) -> str:
    return f"Bu satır türü tanınmıyor: “{ne}”"


def _ara(kod: str, isin: str, ccy: str, tur: str) -> Optional[str]:
    """Kod ya da ISIN → programdaki sembol. Yalnız depodaki liste."""
    if tur == "k":
        c = re.sub(r"[-/]?(USD|USDT|EUR|GBP)$", "", kod) or kod
        return next((s for s in (f"CRY:{c}USD", f"CRY:{c}TRY") if inst.get(s)), None)
    if isin and re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", isin):
        r = pf.guess(isin, ccy)
        if r:
            return r["sym"]
    if not kod:
        return None
    us = "US:" + re.sub(r"[ /\-]([A-Z])$", r".\1", kod)
    if tur == "us":
        return us if inst.get(us) else None
    if tur == "y":
        if kod.endswith(".IS"):
            return next((s for s in (f"{k}:{kod[:-3]}" for k in ("EQ", "ETF")) if inst.get(s)), None)
        if re.match(r"^[A-Z0-9]{2,6}-(USD|EUR|GBP)$", kod):
            return _ara(kod, "", ccy, "k")
        s = "INT:" + (kod.zfill(7) if kod.endswith(".HK") else kod)
        if "." in kod or ccy in ("", "USD"):
            return s if "." in kod and inst.get(s) else us if inst.get(us) else None
    if isin.startswith("US") and inst.get(us):
        return us
    rs = [r for r in pf._same(re.sub(r"[ /\-]", "", kod)) if not ccy or r["ccy"] == ccy]
    return rs[0]["sym"] if rs else us if inst.get(us) and (not isin or isin.startswith("US")) else None


# --- Interactive Brokers -----------------------------------------------------------------------------------------------
_IBB = {"ana": ("Account Information", "Summary"), "temettu": ("Dividends", "Payment In Lieu Of Dividends", "Withholding Tax"), "gelir": ("Interest", "Fees", "Other Fees", "Broker Fees", "Transaction Fees"),
        "is": ("Trades", "Transaction History", "Dividends", "Deposits & Withdrawals")}      # dökümün bölüm adları
_IBSYM = re.compile(r"^\s*([A-Z0-9][A-Z0-9 .\-]*?)\s?\(([A-Z0-9]+)\)\s")


def _ib(D: Defter, xs: Sequence[Tuple[int, List[str]]]) -> None:
    """Hesap özeti (Activity Statement) ve işlem geçmişi: ilk hücre bölümün adı, ikincisi Header ya da Data. Bölümün başlığı değişebilir."""
    head: Dict[str, List[str]] = {}
    bol: Dict[str, List[Satir]] = {}
    for n, c in xs:
        if len(c) > 2 and c[1] == "Header":
            head[c[0]] = [norm(h) for h in c[2:]]
        elif len(c) > 2 and c[1] == "Data" and c[0] in head and not any(z.startswith("Total") for z in c[2:4]):
            bol.setdefault(c[0], []).append(Satir(head[c[0]], n, c[2:]))
    ana = next((r["field value"] for k in _IBB["ana"] for r in bol.get(k, ()) if r["field name"] == "Base Currency"), "USD")
    kim = {z.strip(): r["security id"] for r in bol.get("Financial Instrument Information", ()) for z in r["symbol"].split(",")}
    bak = lambda s, ccy: D.bul(s, kim.get(s, ""), ccy)

    def olay(r: Satir) -> Tuple[str, str]:
        m = _IBSYM.match(r["description"])
        return (m[1], m[2] if len(m[2]) == 12 else kim.get(m[1], "")) if m else ("", "")
    for r in bol.get("Trades", ()):
        if r["datadiscriminator"] not in ("Order", ""):               # aynı emrin dolumları ve kapattığı paylar yinelenir
            continue
        d, q, tur, ccy = gun(r["date time"]), D.say(r["quantity"]), norm(r["asset category"]), r["currency"]
        if tur in ("stocks", "crypto", "warrants", "mutual funds"):
            D.koy(r, "AL" if q > 0 else "SAT", d, bak(r["symbol"], ccy) if tur != "crypto" else D.bul(r["symbol"], tur="k"), q, D.say(r["t price"]), ccy, D.say(r["proceeds"]), D.say(r["comm fee"]))
        elif tur == "forex":
            a = r["symbol"].split(".")[0]
            D.cevir(r, d, q, a, r["symbol"])
            D.cevir(r, d, D.say(r["proceeds"]), ccy, r["symbol"])
            z = next((h for h in r.ad if h.startswith("comm in ")), "")
            D.gelir(r, d, D.say(r[z]) if z else D.say(r["comm fee"]), z[-3:].upper() or ccy, "Komisyon")
        else:
            D.yok(r, OPSIYON if "option" in tur or "future" in tur else _elle(r["asset category"]))
    for k in _IBB["temettu"]:
        for r in bol.get(k, ()):
            s, i = olay(r)
            d, x = gun(r["date"]), D.say(r["amount"])
            sym = D.bul(s, i, r["currency"]) if s else ""
            if k == "Withholding Tax" and sym:
                D.vergi(r, d, sym, x, r["currency"])
            elif sym:
                D.temettu(r, d, sym, x, r["currency"], note="Hisse ödünç: temettü yerine ödeme" if "lieu" in r["description"].lower() else "")
            else:
                D.gelir(r, d, x, r["currency"], r["description"])
    for r in bol.get("Deposits & Withdrawals", ()):
        D.para(r, gun(r["settle date"]), D.say(r["amount"]), r["currency"], r["description"])
    for k in _IBB["gelir"]:
        for r in bol.get(k, ()):
            D.gelir(r, gun(r.one("date", "date time")), D.say(r["amount"]), r["currency"], r["description"])
    gordu = set()
    for r in bol.get("Corporate Actions", ()):
        s, i = olay(r)
        d, q, m = gun(r["date time"]), D.say(r["quantity"]), re.search(r"\) (Split|Stock Dividend|Spinoff)\s+(?:[A-Z]{2}[A-Z0-9]{9}\d )?(\d+) for (\d+) \(([A-Z0-9 .\-]+), [^,)]+, ([A-Z0-9]+)\)", r["description"])
        if not m:
            D.yok(r, _elle(r["description"][:80]))
        elif m[1] == "Spinoff":
            D.pay(r, d, D.bul(m[4], m[5], r["currency"]), q, "Ayrılan şirketin payı", 0.0, r["currency"])
        elif (s, d) not in gordu:                                     # birleşmede eski ve yeni pay iki satırdır
            gordu.add((s, d))
            D.bol(r, d, D.bul(s, i, r["currency"]), int(m[2]) / int(m[3]) + (m[1] != "Split"))
    for r in bol.get("Open Positions", ()):
        if r["datadiscriminator"] in ("Summary", "") and norm(r["asset category"]) == "stocks":
            s = bak(r["symbol"], r["currency"])
            D.elde[s] = D.elde.get(s, 0.0) + D.say(r["quantity"])
    for r in bol.get("Transaction History", ()):
        D.hesap.add(r["account"])
        d, tur, q, net = gun(r["date"]), norm(r["transaction type"]), D.say(r["quantity"]), D.say(r["net amount"])
        s, i = olay(r)
        ccy = r.one("price currency", "currency") or ana
        kod = r["symbol"].strip("-") or s
        if tur in ("buy", "sell") and re.search(r" \d{6}[CP]\d{8}$|\d{1,2}[A-Z]{3}\d{2} ", r["symbol"]):
            D.yok(r, OPSIYON)
        elif tur in ("buy", "sell"):
            p, g = D.say(r["price"]), abs(D.say(r["gross amount"]))
            o = p * abs(q) / g if p and g else 1.0                     # tutar hesabın parasıyla, fiyat hissenin parasıyla yazılır
            sym = D.bul(kod, i, "" if abs(o - 1) > 0.01 and ccy == ana else ccy)
            if abs(o - 1) > 0.01 and ccy == ana and ":" in sym:
                ccy = pf.asset(sym)["ccy"]
            D.koy(r, "AL" if tur == "buy" else "SAT", d, sym, q, p, ccy, p * q, abs(D.say(r["commission"])) * o)
        elif tur in ("dividend", "payment in lieu"):
            D.temettu(r, d, D.bul(kod, i), net, ana)
        elif tur == "foreign tax withholding":
            D.vergi(r, d, D.bul(kod, i), net, ana) if kod else D.gelir(r, d, net, ana, r["description"])
        elif tur in ("deposit", "withdrawal", "electronic fund transfer"):
            D.para(r, d, net, ana, r["description"])
        elif tur == "forex trade component":
            D.gec(r, "Döviz çevirme; tutarlar hesabın kendi parasıyla yazıldığı için ayrıca eklenmez")
        elif "interest" in tur or "fee" in tur or tur in ("adjustment", "sales tax", "commission adjustment", "other"):
            D.gec(r, "Kur farkı; fiyattan kendiliğinden hesaplanır") if "FX Translations" in r["description"] else D.gelir(r, d, net, ana, r["description"])
        else:
            D.yok(r, _bilinmiyor(r["transaction type"]))
    if not D.xs and xs and not any(k in bol for k in _IBB["is"]):
        D.notlar.append("Dökümde işlem bölümü bulunamadı. Interactive Brokers'ta rapor dilini İngilizce seçip dökümü yeniden al.")


def _flex(D: Defter, r: Satir) -> None:
    D.hesap.add(r["clientaccountid"])
    ccy, isin, kod, yon, tur = r.one("currencyprimary", "currency"), r["isin"], r["symbol"], norm(r["buy sell"]), norm(r.one("assetclass", "asset class"))
    if r["buy sell"] or r["tradedate"] or r["trade date"]:
        if norm(r["levelofdetail"]) in ("closed lot", "symbol summary", "wash sale", "asset summary"):
            return
        d, q, p = gun(r.one("tradedate", "trade date", "datetime")), D.say(r["quantity"]), D.say(r.one("tradeprice", "price"))
        fee, fc, tax = D.say(r["ibcommission"]), r["ibcommissioncurrency"] or ccy, D.say(r["taxes"])
        if "ca" in yon.split():
            D.yok(r, "Aracı kurumun iptal ettiği işlem; asıl satırı da silinmeli")
        elif tur == "cash" or not isin and re.match(r"^[A-Z]{3}\.[A-Z]{3}$", kod) or not isin and not kod and p < 20 and abs(q) >= 1:
            z = kod.split(".")[0] if kod else ""
            if not z:                                                 # sorguda sembol sütunu yok: hangi para olduğu bilinemez
                return D.yok(r, "Döviz çevirme; dosyada Symbol sütunu olmadığı için hangi para olduğu bilinmiyor")
            D.cevir(r, d, q, z, kod)
            D.cevir(r, d, -q * p, ccy, kod)
            D.gelir(r, d, fee, fc, "Komisyon")
        elif tur in ("opt", "fop", "fut", "fsfop"):
            D.yok(r, OPSIYON)
        else:
            D.koy(r, "AL" if yon.startswith("buy") else "SAT", d, D.bul(kod, isin, ccy, r["description"]), q, p, ccy, D.say(r.one("trademoney", "proceeds")) or None, D.kur(fee, fc, ccy, d), D.kur(tax, ccy, ccy, d))
        return
    d, x, t = gun(r.one("settledate", "settle date", "datetime", "date time", "reportdate", "report date")), D.say(r["amount"]), norm(r["type"])
    s = D.bul(kod, isin, ccy, r["description"]) if isin or kod else ""
    if t in ("dividends", "payment in lieu of dividends") and s:
        D.temettu(r, d, s, x, ccy)
    elif t == "withholding tax" and s:
        D.vergi(r, d, s, x, ccy)
    elif t in ("deposits withdrawals", "deposits and withdrawals"):
        D.para(r, d, x, ccy, r["description"])
    elif "interest" in t or "fee" in t or t in ("commission adjustments", "withholding tax", "dividends", "price adjustments"):
        D.gelir(r, d, x, ccy, r["description"])
    else:
        D.yok(r, _bilinmiyor(r["type"]))


# --- ABD kurumları --------------------------------------------------------------------------------------------------------
def _hisse(D: Defter, r: Satir, d: int, kod: str, ad: str) -> Optional[str]:
    """ABD kodunun sembolü. Opsiyon ve para piyasası fonu satırını kendisi yazar, None döner."""
    if re.search(r"\d{2}/\d{2}/\d{4} [\d.]+ [CP]$|^-?[A-Z.]+\d{6}[CP][\d.]+$", kod):
        D.yok(r, OPSIYON)
        return None
    if kod in NAKIT_FON:
        D.gec(r, FON)
        return None
    return D.bul(kod, ad=ad, tur="us")


def _schwab(D: Defter, r: Satir) -> None:
    t, d, kod = norm(r["action"]), gun(r["date"], True), r["symbol"]
    q, p, x, fee = D.say(r["quantity"]), D.say(r["price"]), D.say(r["amount"]), D.say(r["fees comm"])
    if not t:
        return
    if t in ("sell short", "buy to cover"):
        D.yok(r, ACIGA)
    elif t in ("buy to open", "sell to open", "buy to close", "sell to close", "expired", "assigned", "exchange or exercise"):
        D.yok(r, OPSIYON)
    elif t in ("buy", "sell", "reinvest shares"):
        s = _hisse(D, r, d, kod, r["description"])
        if s:
            D.koy(r, "SAT" if t == "sell" else "AL", d, s, q, p or (abs(x) - fee) / q if q else p, "USD", x, fee, note="Temettüyle alındı" if t == "reinvest shares" else "")
    elif "tax" in t and "reclaim" not in t or t == "nra withholding":
        D.vergi(r, d, D.bul(kod, ad=r["description"], tur="us"), x, "USD") if kod and kod not in NAKIT_FON else D.gelir(r, d, x, "USD", r["action"])
    elif kod and re.search(r"\bdiv(idend)?\b|cap gain", t) and not q:
        D.gelir(r, d, x, "USD", "Para piyasası fonu geliri") if kod in NAKIT_FON else D.temettu(r, d, D.bul(kod, ad=r["description"], tur="us"), x, "USD")
    elif t in ("stock split", "reverse split", "forward split", "stock div dist"):
        D.ek(r, d, D.bul(kod, ad=r["description"], tur="us"), q)
    elif t in ("stock plan activity", "spin off", "journaled shares", "security transfer", "internal transfer", "transfer of security or option in", "journal") and kod and q:
        s = _hisse(D, r, d, kod, r["description"])
        if s:
            D.pay(r, d, s, q, r["action"], 0.0 if t == "spin off" else None, "USD")
    elif "interest" in t:
        D.gelir(r, d, x, "USD", r["action"])
    elif re.search(r"transfer|wire|journal|deposit|withdrawal|funds|\bach\b|purchase|check|bill pay", t) and x:
        D.para(r, d, x, "USD", r["description"] or r["action"])
    elif x and re.search(r"fee|cash in lieu|misc|adj|credit|reclaim|bonus|promotional", t):
        D.gelir(r, d, x, "USD", r["action"], D.bul(kod, ad=r["description"], tur="us") if kod else "")
    else:
        D.yok(r, _elle(r["action"]) if re.search(r"merger|name change|conversion|tender|redemption|exchange", t) else _bilinmiyor(r["action"]))


def _fidelity(D: Defter, r: Satir) -> None:
    D.hesap.add(r.one("account number", "account"))
    d, kod, t = gun(r["run date"], True), r["symbol"].strip(" *"), norm(r["action"])
    if not d:
        return
    q, p, x, fee = D.say(r["quantity"]), D.say(r["price"]), D.say(r["amount"]), D.say(r["commission"]) + D.say(r["fees"])
    ad, ccy = r.one("description", "security description"), r["currency"] or "USD"
    usd = lambda: D.bul(kod, ad=ad, tur="us")
    if "short sale" in t or t.startswith("you bought short cover"):
        D.yok(r, ACIGA)
    elif re.search(r"(opening|closing) transaction|^(expired|assigned|exercised) ", t):
        D.yok(r, OPSIYON)
    elif re.match(r"you (bought|sold)|reinvestment|purchase into|redemption from", t):
        s = _hisse(D, r, d, kod, ad)
        if s:
            D.koy(r, "SAT" if t.startswith("you sold") or q < 0 else "AL", d, s, q, p, ccy, x, fee, note="Temettüyle alındı" if t.startswith("reinvestment") else "")
    elif "foreign tax" in t or "non resident tax" in t:
        D.vergi(r, d, usd(), x, ccy)
    elif kod and re.match(r"dividend|(long|short) term cap gain|return of capital|royalty", t):
        D.gelir(r, d, x, ccy, "Para piyasası fonu geliri") if kod in NAKIT_FON else D.temettu(r, d, usd(), x, ccy)
    elif t.startswith("distribution") and q:
        D.ek(r, d, usd(), q)
    elif "interest" in t or " int " in f" {t} ":
        D.gelir(r, d, x, ccy, r["action"])
    elif re.match(r"transfer of assets|transferred|journaled", t) and kod and q:
        s = _hisse(D, r, d, kod, ad)
        if s:
            D.pay(r, d, s, q, r["action"], ccy=ccy)
    elif x and re.search(r"fee|adjustment|in lieu", t):
        D.gelir(r, d, x, ccy, r["action"], usd() if kod else "")
    elif x and (not kod or re.search(r"deposit|debit|transfer|wire|check|contribution|contrib|withdrawal|distribution|payment|purchase", t)):
        D.para(r, d, x, ccy, r["action"])
    else:
        D.yok(r, _elle(r["action"][:60]))


def _robinhood(D: Defter, r: Satir) -> None:
    t, d, kod, ad = r["trans code"].upper(), gun(r["activity date"], True), r["instrument"], " ".join(r["description"].split())
    if not d or not t:
        return
    q, p, x = D.say(r["quantity"]), D.say(r["price"]), D.say(r["amount"])
    if "S" in r["quantity"].upper():                                   # “100S”: hesaptan çıkan pay
        q = -abs(q)
    if t in ("BTO", "STO", "BTC", "STC", "OEXP", "OASGN", "OEXCS", "OCA"):
        D.yok(r, OPSIYON)
    elif t in ("BUY", "SELL"):
        s = _hisse(D, r, d, kod, ad)
        if s:
            D.koy(r, "AL" if t == "BUY" else "SAT", d, s, q, p, "USD", x, max(0.0, abs(abs(x) - abs(q) * p) - 0.005 * abs(q)) if t == "SELL" and x and abs(abs(x) - abs(q) * p) < 0.01 * abs(x) else 0.0)
    elif t in ("CDIV", "MDIV"):
        D.temettu(r, d, D.bul(kod, ad=ad, tur="us"), x, "USD")
    elif t in ("DTAX", "NRAT"):
        D.vergi(r, d, D.bul(kod, ad=ad, tur="us"), x, "USD") if kod else D.gelir(r, d, x, "USD", ad)
    elif t in ("SPL", "SPR"):
        D.ek(r, d, D.bul(kod, ad=ad, tur="us"), -abs(q) if t == "SPR" else q)
    elif t in ("REC", "ACATI", "ACATO", "SOFF", "ITRF") and kod and q:
        D.pay(r, d, D.bul(kod, ad=ad, tur="us"), -abs(q) if t == "ACATO" else q, ad, 0.0 if t == "SOFF" else None, "USD")
    elif t in ("ACH", "RTP", "WIRE", "DCF", "ACATI", "ACATO", "ITRF", "CFIR", "XENT", "XENT_CC", "DEP", "WTH"):
        D.para(r, d, x, "USD", ad)
    elif t in ("INT", "SLIP", "GDBP", "MINT", "GOLD", "DFEE", "AFEE", "MFEE", "FEE", "MISC", "CIL", "REG", "T/A", "GMPC", "BONUS"):
        D.gelir(r, d, x, "USD", ad, D.bul(kod, ad=ad, tur="us") if kod and t in ("CIL", "DFEE", "AFEE") else "")
    else:
        D.yok(r, _elle(f"{t} {ad[:50]}") if t in ("MRGS", "MRGC", "SXCH", "NC", "CONV") else _bilinmiyor(f"{t} {ad[:50]}"))


def _vanguard(D: Defter, r: Satir) -> None:
    D.hesap.add(r["account number"])
    if not r["transaction type"]:                                      # dosyanın başındaki tablo: bugünkü adetler
        if r["total value"] and r["symbol"] not in NAKIT_FON | {""}:
            s = D.bul(r["symbol"], ad=r["investment name"], tur="us")
            D.elde[s] = D.elde.get(s, 0.0) + D.say(r["shares"])
        return
    t, d, kod, ad = norm(r["transaction type"]), gun(r["trade date"], True), r["symbol"], r["investment name"]
    q, p, x, fee = D.say(r["shares"]), D.say(r["share price"]), D.say(r["net amount"]), D.say(r.one("commissions and fees", "commission fees", "commission"))
    if t.startswith("sweep"):
        D.gec(r, FON)
    elif t in ("buy", "sell") or t.startswith("reinvestment"):
        s = _hisse(D, r, d, kod, ad)
        if s:
            g = abs(D.say(r["principal amount"]) or x)
            D.koy(r, "SAT" if t == "sell" else "AL", d, s, q, p or (g / abs(q) if q else None), "USD", x, fee or abs(abs(x) - g), note="Temettüyle alındı" if t.startswith("reinvestment") else "")
    elif re.match(r"dividend|capital gain", t):
        D.gelir(r, d, x, "USD", "Para piyasası fonu geliri") if kod in NAKIT_FON or not kod else D.temettu(r, d, D.bul(kod, ad=ad, tur="us"), x, "USD")
    elif "tax" in t and kod:
        D.vergi(r, d, D.bul(kod, ad=ad, tur="us"), x, "USD")
    elif "split" in t:
        D.ek(r, d, D.bul(kod, ad=ad, tur="us"), q)
    elif t.startswith("transfer") and kod and q:
        s = _hisse(D, r, d, kod, ad)
        if s:
            D.pay(r, d, s, q, r["transaction type"], ccy="USD")
    elif "interest" in t or "fee" in t:
        D.gelir(r, d, x, "USD", r["transaction type"])
    elif x and re.search(r"funds|contribution|rollover|withdrawal|deposit|transfer|distribution|conversion|payment", t) and not q:
        D.para(r, d, x, "USD", r["transaction type"])
    else:
        D.yok(r, _elle(r["transaction type"]))


# --- Avrupa kurumları ---------------------------------------------------------------------------------------------------------
def _t212(D: Defter, r: Satir) -> None:
    t, d, isin, kod, ad = norm(r["action"]), gun(r.one("time", "time utc")), r["isin"], r["ticker"], r["name"]
    q, p, c0 = D.say(r["no of shares"]), D.say(r["price share"]), r["currency price share"]
    ccy, birim = pf.MINOR.get(c0, (c0, 1))
    p /= birim
    hes = r["currency total"] or next((h[-3:].upper() for h in r.ad if re.match(r"^total [a-z]{3}$", h)), "")      # eski dosyada para sütunun adındadır: “Total (EUR)”
    top = D.say(r["total"] or r[_TOPLAM + hes.lower()])
    kur = say(r["exchange rate"]) or 0.0                               # 1 hesap parası = kur × fiyatın yazıldığı birim
    kur = kur / birim if hes != ccy else 0.0
    s = D.bul(kod, isin, ccy, ad) if isin or kod else ""
    kes = 0.0
    for i, h in enumerate(r.ad):
        if re.search(r"fee|levy|duty|\btax\b", h) and not h.startswith("withholding") and h[9:] not in r.ad and i < len(r.c):      # h[9:]: “Currency (Stamp duty)” tutar değil, tutarın parasıdır
            x, c = abs(D.say(r.c[i])), r[_PARASI + h] or hes
            kes += D.kur(x, c, ccy or hes, d, kur if c == hes and ccy else 0.0)
    if re.search(r"\b(buy|sell)\b", t) and q:
        D.koy(r, "SAT" if "sell" in t.split() else "AL", d, s, q, p, ccy, p * q, kes)
    elif t.startswith("dividend"):
        tax, tc = D.say(r["withholding tax"]), r["currency withholding tax"] or hes
        tc, b = pf.MINOR.get(tc, (tc, 1))
        c = pf.asset(s)["ccy"] if ":" in s else hes
        D.temettu(r, d, s, D.kur(top, hes, c, d), c, D.kur(tax / b, tc, c, d))
    elif t.startswith("stock split"):
        D.koy(r, "_AC" if "open" in t else "_KAPA", d, s, q)
    elif t in ("stock distribution", "custom stock distribution", "spin off") or t.startswith("transfer in") and q:
        D.pay(r, d, s, q, r["action"], p if p or "distribution" in t or t == "spin off" else None, ccy)
    elif t.startswith("transfer out") and q:
        D.pay(r, d, s, -q, r["action"])
    elif t.startswith("currency conversion"):
        a, b = r["currency currency conversion from amount"], r["currency currency conversion to amount"]
        D.cevir(r, d, -abs(D.say(r["currency conversion from amount"])), a)
        D.cevir(r, d, abs(D.say(r["currency conversion to amount"])), b)
    elif "interest" in t or t in ("spending cashback", "result adjustment", "free shares promotion", "new card cost", "fee"):
        D.gelir(r, d, top, hes, r["action"])
    elif t in ("deposit", "withdrawal", "card debit", "card credit"):
        D.para(r, d, -abs(top) if t in ("withdrawal", "card debit") else top, hes, r["action"])
    else:
        D.yok(r, _elle(r["action"]) if isin else _bilinmiyor(r["action"]))


# DEGIRO dosyayı hesabın diliyle yazar: alan → sütun adının başı
DEGIRO = {"d": ("date", "datum", "fecha", "data"), "isin": ("isin", "code isin", "codigo isin", "codice isin"), "ad": ("product", "produkt", "produit", "producto", "prodotto", "produto"),
          "qty": ("quantity", "aantal", "anzahl", "quantite", "numero", "quantita", "quantidade", "antal"), "px": ("price", "koers", "kurs", "cours", "precio", "quotazione", "preco", "cena"),
          "fx": ("exchange rate", "wisselkoers", "wechselkurs", "taux de change", "tipo de cambio", "tasso di cambio", "taxa de cambio"),
          "fee": ("transaction", "transactiekosten", "transaktions", "frais", "costes de transaccion", "commissione", "custos de transacao"), "auto": ("autofx", "auto fx"),
          "not": ("description", "omschrijving", "beschreibung", "descripcion", "descrizione", "descricao"), "deg": ("change", "mutatie", "anderung", "mouvement", "variacion", "variazion", "movimento", "mudanca")}


def _dg(r: Satir, k: str, yan: int = 0) -> str:
    return next((v for v in (r.bas(b, yan) for b in DEGIRO[k]) if v), "")


def _degiro(D: Defter, r: Satir) -> None:
    d, q, p = gun(_dg(r, "d")), D.say(_dg(r, "qty")), D.say(_dg(r, "px"))
    if not d or not q:
        return
    c0 = _dg(r, "px", 1) or "EUR"
    ccy, b = pf.MINOR.get(c0, (c0, 1))
    fee = abs(D.say(_dg(r, "fee"))) + abs(D.say(_dg(r, "auto")))
    kur = (say(_dg(r, "fx"), D.virgul) or 0.0) / b                    # 1 avro = kur × fiyatın birimi
    D.koy(r, "AL" if q > 0 else "SAT", d, D.bul(isin=_dg(r, "isin"), ccy=ccy, ad=_dg(r, "ad")), q, p / b, ccy, p / b * q, D.kur(fee, "EUR", ccy, d, kur if ccy != "EUR" else 0.0))


_ALSAT = re.compile(r"^(buy|sell|koop|verkoop|kauf|verkauf|achat|vente|compra|venta|acquisto|vendita|venda) ([\d.,]+) .*?@ ?([\d.,]+) ([A-Za-z]{3})", re.I)


def _degirohesap(D: Defter, r: Satir) -> None:
    d, metin, isin, ccy = gun(_dg(r, "d")), _dg(r, "not"), _dg(r, "isin"), _dg(r, "deg")
    x = D.say(_dg(r, "deg", 1))
    if not re.match(r"^[A-Z]{3}$", ccy):                               # kimi dilde tutar önce, para sonra yazılır
        ccy, x = _dg(r, "deg", 1), D.say(ccy)
    t = norm(metin)
    if not d or not metin:
        return
    m = _ALSAT.match(metin)
    if m:
        n, y = D.say(m[2]), re.match(r"^(sell|verk|vent|vend)", m[1], re.I)
        c, b = pf.MINOR.get(m[4], (m[4].upper(), 1))
        D.koy(r, "SAT" if y else "AL", d, D.bul(isin=isin, ccy=c, ad=_dg(r, "ad")), n, D.say(m[3]) / b, c)
    elif re.search(r"cash sweep|geldrekening|geldkonto|cash account transfer|reservation|reservering|flatexdegiro bank|compte especes|cuenta de efectivo|conto corrente", t) or not x:
        D.gec(r, IC)
    elif "divid" in t and isin.strip():
        s = D.bul(isin=isin, ccy=ccy, ad=_dg(r, "ad"))
        D.vergi(r, d, s, x, ccy) if re.search(r"tax|belasting|steuer|impot|taxe|retencion|impuesto|ritenuta|imposta|imposto", t) else D.temettu(r, d, s, x, ccy)
    elif re.search(r"fx (credit|debit|withdrawal)|valuta (credit|debit)|wahrungswechsel|cambio de divisa|operation de change|(credit|debit) (de )?divis", t):
        D.cevir(r, d, x, ccy, metin)
    elif re.search(r"deposit|storting|einzahlung|versement|ingreso|bonifico|sofort|ideal|withdrawal|terugstorting|opname|auszahlung|retrait|retirada|prelievo|levantamento|transferencia", t):
        D.para(r, d, x, ccy, metin)
    elif re.search(r"fee|kosten|gebuhr|frais|comision|costo|costi|commission|connection|custo|interest|rente|zins|interet|interes|juros|tax|belasting|steuer|taxe|stamp", t):
        D.gelir(r, d, x, ccy, metin, D.bul(isin=isin, ccy=ccy, ad=_dg(r, "ad")) if isin.startswith(("US", "IE", "NL", "DE", "FR", "GB", "LU")) and len(isin) == 12 and "FLATEX" not in isin else "")
    else:
        D.yok(r, _bilinmiyor(metin[:80]))


def _traderepublic(D: Defter, r: Satir) -> None:
    k, t, tur, ccy, d = r["category"], r["type"], r["asset class"], r["currency"] or "EUR", gun(r.one("date", "datetime"))
    q, p, x, fee, tax = (D.say(r[z]) for z in ("shares", "price", "amount", "fee", "tax"))
    s = "" if not r["symbol"] or tur == "DERIVATIVE" else D.bul(r["symbol"], ad=r["name"], tur="k") if tur == "CRYPTO" else D.bul(isin=r["symbol"], ccy=ccy, ad=r["name"])
    if tur == "DERIVATIVE":
        D.yok(r, OPSIYON)
    elif t in ("BUY", "SELL", "PRIVATE_MARKET_BUY") and q:
        D.koy(r, "SAT" if t == "SELL" else "AL", d, s, q, p or abs(x / q), ccy, x, fee, tax)
    elif t in ("DIVIDEND", "DISTRIBUTION", "DIVIDEND_EQUIVALENT_PAYMENT") and s:
        o, c = D.say(r["original amount"]), r["original currency"]
        o, c = (o / x, c) if o and c and x else (1.0, ccy)             # ödemenin kendi parası yazılıysa kur onunla bulunur
        D.temettu(r, d, s, (x + tax) * o, c, tax * o) if x > 0 else D.koy(r, "_IADE", d, s, ccy=c, amt=(x + tax) * o)
    elif t == "SPLIT":
        D.ek(r, d, s, q)
    elif k == "DELIVERY" and q:
        D.pay(r, d, s, q, t, p or None, ccy)
    elif k == "CASH" and re.search(r"INPAYMENT|INBOUND|OUTBOUND|TRANSFER|CARD_TRANSACTION|GIFT|SAVEBACK|DEPOSIT|WITHDRAWAL", t):
        D.para(r, d, x + fee, ccy, r.one("counterparty name", "description"))
    elif k == "CASH" and re.search(r"INTEREST|FEE|TAX|EARNINGS|SEC_ACCOUNT|PRE_DETERMINED|BONUS|KICKBACK", t):
        D.gelir(r, d, x + fee + tax, ccy, t.replace("_", " ").lower(), s if s and x == 0 else "")
    else:
        D.yok(r, _elle(f"{t} {r['name']}".strip()))


def _revolut(D: Defter, r: Satir) -> None:
    t, d, kod, ccy = r["type"].upper(), gun(r["date"]), r["ticker"], r["currency"]
    q, p, x = D.say(r["quantity"]), D.say(r["price per share"]), D.say(r["total amount"])
    s = D.bul(kod, ccy=ccy) if kod else ""
    if t.startswith(("BUY", "SELL")):
        D.koy(r, t[:3].strip() == "BUY" and "AL" or "SAT", d, s, q, p, ccy, x, max(0.0, abs(abs(x) - q * p)) if 0.01 < abs(abs(x) - q * p) < 0.02 * abs(x) else 0.0)
    elif t == "DIVIDEND":
        D.temettu(r, d, s, x, ccy)
    elif t.startswith("DIVIDEND TAX"):
        D.vergi(r, d, s, x, ccy)
    elif t == "STOCK SPLIT":
        D.ek(r, d, s, q)
    elif t.startswith("TRANSFER FROM REVOLUT"):
        D.gec(r, IC) if kod or not x else D.gelir(r, d, x, ccy, r["type"]) if abs(x) < 1 else D.para(r, d, x, ccy, r["type"])
    elif t in ("CASH TOP-UP", "CASH WITHDRAWAL"):
        D.para(r, d, x, ccy, r["type"])
    elif "FEE" in t or "INTEREST" in t:
        D.gelir(r, d, x, ccy, r["type"])
    else:
        D.yok(r, _elle(r["type"]))


def _etoro(D: Defter, r: Satir) -> None:
    t, d, ne, tur = norm(r["type"]), gun(r["date"]), r["details"], norm(r["asset type"])
    x, q = D.say(r["amount"]), D.say(r["units"])
    kod = re.sub(r"\.(RTH|24-7|US)$", "", ne.rsplit("/", 1)[0].strip()) if "/" in ne else ""
    kod = re.sub(r"\.NV$", ".AS", re.sub(r"\.ZU$", ".SW", kod))
    c0 = ne.rsplit("/", 1)[-1].strip()                                 # “KER/EUR”: hissenin kendi parası; tutarlar hep dolardır
    s = lambda: D.bul(kod, tur="k" if tur == "crypto" else "y", ccy=pf.MINOR.get(c0, (c0,))[0])
    if tur in ("cfd", "indices", "commodities", "currencies"):
        D.yok(r, "Fark sözleşmesi (CFD) izlenmiyor; bu satır eklenmez")
    elif t in ("open position", "position closed") and q:
        D.koy(r, "AL" if t == "open position" else "SAT", d, s(), q, abs(x) / q, "USD", x)      # “Amount” kapanışta kâr dahil eline geçen tutardır
    elif t == "dividend" and kod:
        D.temettu(r, d, s(), x, "USD")
    elif "split" in t:
        D.gec(r, BOLUNDU)
    elif t in ("deposit", "withdraw request", "cashout request"):
        D.para(r, d, x, "USD", r["type"])
    elif x and re.search(r"fee|interest|sdrt|tax|adjustment|refund|commission", t):
        D.gelir(r, d, x, "USD", r["type"])
    elif not x:
        D.gec(r, "Tutarı sıfır olan satır")
    else:
        D.yok(r, _bilinmiyor(r["type"]))


def _zerodha(D: Defter, r: Satir) -> None:
    if r["segment"] and r["segment"].upper() not in ("EQ", "MF"):
        D.yok(r, OPSIYON)
    elif r["trade type"]:
        kod = r["symbol"].upper()
        D.koy(r, "AL" if r["trade type"].lower().startswith("b") else "SAT", gun(r["trade date"]), D.bul(kod + ".NS", r["isin"], "INR", tur="y"), D.say(r["quantity"]), D.say(r["price"]), "INR")


# --- portföy programları -----------------------------------------------------------------------------------------------------------
# Portfolio Performance ve onun biçimini yazan pytr: sütun ve tür adları programın diliyle
PP = {"d": ("date", "datum", "fecha", "data"), "typ": ("type", "typ", "transactietype", "tipo"), "val": ("value", "wert", "waarde", "waarde netto", "valeur", "valor", "valore", "amount"),
      "ccy": ("transaction currency", "buchungswahrung"), "gross": ("gross amount", "bruttobetrag"), "gccy": ("currency gross amount", "wahrung bruttobetrag"), "fee": ("fees", "gebuhren", "kosten", "frais", "comisiones", "commissioni"),
      "tax": ("taxes", "steuern", "belasting", "belastingen", "impots", "impuestos", "tasse"), "qty": ("shares", "stuck", "aantal", "parts", "actions", "acciones", "cantidad", "azioni"), "isin": ("isin",),
      "kod": ("ticker symbol", "ticker", "symbol", "ticker symbole", "simbolo"), "ad": ("security name", "wertpapiername", "naam effect", "note", "notiz", "opmerking", "nota"), "not": ("note", "notiz", "opmerking", "nota")}
_PPTUR = {"AL": "buy kauf aankoop achat compra acquisto", "SAT": "sell verkauf verkoop vente venta vendita", "PARA_GIR": "deposit einlage storting depot deposito ingreso", "PARA_CIK": "removal withdrawal entnahme onttrekking retrait retirada prelievo",
          "TEMETTU": "dividend dividende dividendo", "FAIZ": "interest zinsen rente interets intereses interessi", "VIRMAN_GIR": "delivery inbound,einlieferung", "VIRMAN_CIK": "delivery outbound,auslieferung",
          "MASRAF": "fees gebuhren kosten frais taxes steuern belasting,interest charge,zinsbelastung", "_ARTI": "fees refund,gebuhrenerstattung,tax refund,steuerruckerstattung", "_IC": "transfer inbound,transfer outbound,umbuchung eingang,umbuchung ausgang"}
PPTUR = {w: k for k, s in _PPTUR.items() for w in (s.split(",")[0].split(" ") if k not in ("VIRMAN_GIR", "VIRMAN_CIK", "_ARTI", "_IC") else s.split(",")) + s.split(",")[1:]}


def _pp(D: Defter, r: Satir) -> None:
    g = lambda k: r.one(*PP[k])
    k, d, q = PPTUR.get(norm(g("typ"))), gun(g("d")), D.say(g("qty"))
    x, fee, tax, ccy = D.say(g("val")), abs(D.say(g("fee"))), abs(D.say(g("tax"))), g("ccy") or "EUR"
    s = D.bul(g("kod"), g("isin"), g("gccy") or ccy, g("ad"), "y" if g("kod") and not g("isin") else "") if g("isin") or g("kod") else ""
    gross, gc = D.say(g("gross")), g("gccy")
    if not k:
        D.yok(r, _bilinmiyor(g("typ")))
    elif k in ("AL", "SAT", "VIRMAN_GIR", "VIRMAN_CIK"):
        net = abs(x) - (fee + tax if k in ("AL", "VIRMAN_GIR") else -fee - tax)
        c, p = (gc, abs(gross) / q) if gross and gc and q else (ccy, net / q if q else 0.0)
        o = abs(gross) / net if gross and gc and gc != ccy and net else 1.0
        D.koy(r, k, d, s, q, p, c, fee=fee * o, tax=tax * o, note=g("not") if g("not") != g("ad") else "")
    elif k == "TEMETTU":
        o, c = (abs(gross) / (abs(x) + fee + tax), gc) if gross and gc and x else (1.0, ccy)
        D.temettu(r, d, s, abs(x) * o, c, tax * o) if x >= 0 else D.koy(r, "_IADE", d, s, ccy=c, amt=x * o)
    elif k == "_IC":
        D.gec(r, IC)
    elif k in ("PARA_GIR", "PARA_CIK"):
        D.para(r, d, abs(x) if k == "PARA_GIR" else -abs(x), ccy, g("not"))
    else:
        D.gelir(r, d, -abs(x) if k == "MASRAF" else abs(x) if k == "_ARTI" else x, ccy, g("not"), s)


def _ghost(D: Defter, r: Satir) -> None:
    t, d, kod, kay = norm(r.one("action", "type")), gun(r["date"]), r.one("code", "symbol", "ticker"), r["datasource"].upper()
    q, p, ccy, fee = D.say(r["quantity"]), D.say(r.one("price", "unitprice")), r["currency"], D.say(r["fee"])
    c, b = pf.MINOR.get(ccy, (ccy, 1))
    s = lambda: D.bul(r["name"] or kod) if kay == "MANUAL" else D.bul(KRIPTO.get(kod.lower(), kod), tur="k") if kay == "COINGECKO" else D.bul(kod, kod if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", kod.upper()) else "", c, r["name"], "y")
    if t in ("buy", "sell"):
        D.koy(r, "AL" if t == "buy" else "SAT", d, s(), q, p / b, c, fee=fee / b, note=r.one("note", "comment"))
    elif t == "dividend":
        D.temettu(r, d, s(), q * p / b, c)
        D.gelir(r, d, -fee / b, c, "Ücret")
    elif t in ("fee", "interest"):
        D.gelir(r, d, -(fee or q * p) if t == "fee" else q * p, c, r.one("name", "note", "comment") or kod)
    else:
        D.gec(r, "Alım satım değil; Ghostfolio'nun elle tutulan varlık ya da borç kaydı")


def _yahoo(D: Defter, r: Satir) -> None:
    kod, d, q, p = r["symbol"], gun(r["trade date"], True), D.say(r["quantity"]), D.say(r["purchase price"])
    t = norm(r["transaction type"])
    if kod.startswith("$$CASH"):
        D.para(r, d, -abs(q * (p or 1)) if t in ("withdrawal", "sell") else q * (p or 1), "USD", r["comment"]) if d else D.gec(r, "Günü yazılmamış nakit satırı")
    elif not q or not p:
        D.gec(r, "Yalnız izlenen sembol; alış adedi ve fiyatı yok")
    elif not d:
        D.yok(r, "Alış günü yok; Yahoo'da “Trade Date” sütununu doldur ya da satırı elle ekle")
    else:
        s = D.bul(kod, tur="y")
        D.koy(r, "SAT" if q < 0 or t.startswith("sell") else "AL", d, s, q, p, pf.asset(s)["ccy"] if ":" in s else "USD", fee=D.say(r["commission"]), note=r["comment"], birim=1)


def _google(D: Defter, r: Satir) -> None:
    m, k = r["symbol"].upper().rpartition(":")[::2]
    t, d, q, p = norm(r["type"]), gun(r["date"], True), D.say(r["shares"]), D.say(r["price"])
    ek = MADEN.get(m, "")
    if t in ("deposit cash", "withdraw cash"):
        D.para(r, d, abs(D.say(r["cash value"])) * (1 if t[0] == "d" else -1), "USD", r["notes"])
    elif t in ("sell short", "buy to cover"):
        D.yok(r, ACIGA)
    elif t in ("buy", "sell"):
        s = D.bul(k + ("." + ek if ek else ""), ad=r["name"], tur="y")
        D.koy(r, "AL" if t == "buy" else "SAT", d, s, q, p, pf.asset(s)["ccy"] if ":" in s else "USD", fee=D.say(r["commission"]), note=r["notes"])
    else:
        D.gec(r, "Yalnız izlenen sembol; işlem değil") if not t else D.yok(r, _bilinmiyor(r["type"]))


class Bicim(NamedTuple):
    id: str
    ad: str                                  # ekranda yazan kurum ya da program
    gerek: Tuple[str, ...]                   # bir satırda hepsi varsa bu biçimdir
    oku: Callable[[Defter, Satir], None]
    kaynak: str                              # sütun adları nereden alındı


_GH = "https://github.com/"
IB = "Interactive Brokers"
BICIM = (
    Bicim("ibkr-flex", IB, ("buy sell", "currencyprimary", "quantity"), _flex, "guides.interactivebrokers.com Activity Flex Query Reference; " + _GH + "dickwolff/Export-To-Ghostfolio"),
    Bicim("ibkr-flex-nakit", IB, ("type", "amount", "currencyprimary", "description"), _flex, _GH + "dickwolff/Export-To-Ghostfolio"),
    Bicim("schwab", "Charles Schwab", ("date", "action", "symbol", "quantity", "price", "fees comm", "amount"), _schwab, _GH + "KapJI/capital-gains-calculator; " + _GH + "rlan/convert-csv-schwab2pp"),
    Bicim("fidelity", "Fidelity", ("run date", "action", "symbol", "amount"), _fidelity, _GH + "redstreet/beancount_reds_importers"),
    Bicim("robinhood", "Robinhood", ("activity date", "trans code", "instrument", "amount"), _robinhood, "robinhood.com/us/en/support/articles/reports-and-statements"),
    Bicim("vanguard", "Vanguard", ("trade date", "transaction type", "investment name", "shares", "net amount"), _vanguard, _GH + "mbrukman/csv2txf"),
    Bicim("t212", "Trading 212", ("action", "isin", "ticker", "no of shares", "price share"), _t212, _GH + "KapJI/capital-gains-calculator; " + _GH + "dickwolff/Export-To-Ghostfolio"),
    Bicim("traderepublic", "Trade Republic", ("datetime", "category", "type", "asset class", "symbol", "amount"), _traderepublic, _GH + "portfolio-performance/portfolio"),
    Bicim("revolut", "Revolut", ("date", "ticker", "type", "quantity", "price per share", "total amount"), _revolut, _GH + "KapJI/capital-gains-calculator"),
    Bicim("etoro", "eToro", ("date", "type", "details", "amount", "units", "position id"), _etoro, _GH + "dickwolff/Export-To-Ghostfolio"),
    Bicim("zerodha", "Zerodha", ("symbol", "isin", "trade date", "trade type", "quantity", "price"), _zerodha, "support.zerodha.com tradebook; vestai.io/learn/zerodha-trading-journal"),
    Bicim("ghostfolio", "Ghostfolio", ("date", "code", "datasource", "currency", "price", "quantity", "action"), _ghost, _GH + "ghostfolio/ghostfolio"),
    Bicim("ghostfolio-json", "Ghostfolio", ("date", "symbol", "datasource", "currency", "unitprice", "quantity", "type"), _ghost, _GH + "ghostfolio/ghostfolio"),
    Bicim("yahoo", "Yahoo Finance", ("symbol", "trade date", "purchase price", "quantity", "commission"), _yahoo, "help.yahoo.com/kb/SLN15034.html"),
    Bicim("google", "Google Finance", ("symbol", "name", "type", "date", "shares", "price", "cash value"), _google, "gist.github.com/ereli/d3936691c49345131f7a"),
)
DG = Bicim("degiro", "DEGIRO", (), _degiro, _GH + "dickwolff/Export-To-Ghostfolio; allinvestview.com/how-to-import/degiro")
DGH = DG._replace(id="degiro-hesap", oku=_degirohesap)
PPB = Bicim("pp", "Portfolio Performance", (), _pp, _GH + "portfolio-performance/portfolio CSVExporter.java; help.portfolio-performance.info")
IBH = Bicim("ibkr", IB, (), lambda D, r: None, _GH + "KonishchevDmitry/investments; " + _GH + "KapJI/capital-gains-calculator")
ADLAR = (IB, "Charles Schwab", "Fidelity", "Robinhood", "Vanguard", "Trading 212", "DEGIRO", "Trade Republic", "Revolut", "eToro", "Zerodha", "Portfolio Performance", "Ghostfolio", "Yahoo Finance", "Google Finance")


NOT = {"degiro": "Bu dosyada yalnız alım satım var. Temettü, vergi ve para girişi için DEGIRO'nun “Account” dökümünü kullan; ikisini birden ekleme, komisyon iki kez sayılır.",
       "ibkr-flex": "Flex sorgusunda yalnız seçtiğin bölümler gelir; temettü ve para girişi için nakit hareketlerini de ekle.",
       "zerodha": "Zerodha'nın bu dökümünde komisyon ve vergi yazmaz; maliyetin biraz düşük görünür."}


def _baslik(c: Sequence[str]) -> Optional[Bicim]:
    ad = [norm(h) for h in c]
    var = set(ad)
    b = next((b for b in BICIM if var.issuperset(b.gerek)), None)
    if b or len(c) < 6:
        return b
    has = lambda t, k: any(a.startswith(w) for a in ad for w in t[k])
    if all(has(DEGIRO, k) for k in ("d", "isin", "ad")) and "" in ad[:-1]:
        return DG if has(DEGIRO, "qty") and has(DEGIRO, "px") else DGH if has(DEGIRO, "not") and has(DEGIRO, "deg") else None
    return PPB if all(var & set(PP[k]) for k in ("d", "typ", "val", "qty", "isin", "fee", "tax")) else None


def _parcala(text: str, sep: str) -> List[Tuple[int, List[str]]]:
    """[(metindeki satır sırası, hücreler)]; tırnak içindeki satır sonu hücrenin parçasıdır."""
    r = csv.reader(io.StringIO(text), delimiter=sep)
    out, n = [], 0
    try:
        for c in r:
            if any(z.strip() for z in c):
                out.append((n + 1, c))
            n = r.line_num
    except csv.Error:
        pass
    return out


def tani(text: str) -> Optional[Tuple[Bicim, List[Tuple[int, List[str]]], int]]:
    """(biçim, satırlar, başlığın yeri). Tanınmıyorsa None."""
    text = (text or "").lstrip("\ufeff")
    if text.lstrip()[:1] == "{" and '"activities"' in text:
        try:
            z = json.loads(text)
        except ValueError:
            return None
        ad = {x.get("id"): x for x in z.get("assetProfiles") or [] if isinstance(x, dict)}
        col = ("date", "symbol", "dataSource", "currency", "unitPrice", "quantity", "type", "fee", "comment", "name")
        xs = [(1, list(col))] + [(i + 2, [str(a.get(k) if a.get(k) is not None else (ad.get(a.get("symbol")) or {}).get(k) or "") for k in col]) for i, a in enumerate(z["activities"]) if isinstance(a, dict)]
        return next(b for b in BICIM if b.id == "ghostfolio-json"), xs, 0
    bas = text[:20000]
    for sep in ",;\t|":
        if sep not in bas:
            continue
        xs = _parcala(bas, sep)[:60]
        if sum(len(c) > 2 and c[1] in ("Header", "Data") for _, c in xs) >= min(3, len(xs)) and any(c[1:2] == ["Header"] for _, c in xs):
            return IBH, _parcala(text, sep), 0
        for i, (_, c) in enumerate(xs):
            b = _baslik(c)
            if b:
                return b, _parcala(text, sep), i
    return None


def _stopaj(xs: List[dict]) -> List[dict]:
    """Ayrı satırdaki kesintiyi temettüsüne, geri alınan temettüyü aslına bağlar. Bağlanamayan kesinti masraf, iade gelir satırı olur."""
    td = lambda d: tr.to_date(d)
    dv = [x for x in xs if x.get("typ") == "TEMETTU"]
    out = []
    for x in xs:
        if x.get("typ") not in ("_VERGI", "_IADE") or not x["d"]:
            out.append(x)
            continue
        ys = sorted((y for y in dv if y["sym"] == x["sym"] and y["ccy"] == x["ccy"] and y["d"] and y["amt"] and abs((td(y["d"]) - td(x["d"])).days) <= (7 if x["typ"] == "_VERGI" else 400)), key=lambda y: (abs((td(y["d"]) - td(x["d"])).days), abs(y["amt"] - x["amt"])))
        if x["typ"] == "_IADE":                                        # “Dividend reversal”: aynı tutarlı ödeme yok sayılır
            y = next((y for y in ys if abs(y["amt"] - x["amt"]) < 0.011), None)
            if y:
                y["skip"] = x["skip"] = "Kurumun geri aldığı temettü; ikisi birbirini götürür"
                dv.remove(y)
            else:
                x["typ"] = "MASRAF"
        elif x["x"] < 0 and ys and ys[0]["amt"] > x["amt"]:
            ys[0]["amt"], ys[0]["tax"], x["skip"] = ys[0]["amt"] - x["amt"], ys[0]["tax"] + x["amt"], "Kesinti, aynı günün temettü satırına eklendi"
        else:
            x["typ"], x["note"] = ("MASRAF", "Stopaj") if x["x"] < 0 else ("FAIZ", "Stopaj iadesi")
        out.append(x)
    return out


def _arasi(xs: List[dict]) -> None:
    """Dosyada birkaç hesap varsa, aynı gün birinden çıkıp ötekine giren para portföye girmiş sayılmaz."""
    cik: Dict[tuple, List[dict]] = {}
    for x in xs:
        if x.get("typ") == "PARA_CIK":
            cik.setdefault((x["d"], x["ccy"], round(x["amt"] or 0, 2)), []).append(x)
    for x in xs:
        ys = cik.get((x["d"], x["ccy"], round(x["amt"] or 0, 2))) if x.get("typ") == "PARA_GIR" else None
        if ys:
            x["skip"] = ys.pop()["skip"] = "Kendi hesapların arasında aktarım"


def _bol(xs: List[dict]) -> None:
    """“Bölünmeyle 90 pay geldi” satırının oranı: kaynak bölünmeyi biliyorsa satır gerekmez, yoksa dosyadaki adetten bulunur."""
    q: Dict[str, float] = {}
    kapa: Dict[Tuple[str, int], float] = {}
    for x in sorted((x for x in xs if x.get("typ") and x["d"] and x.get("sym")), key=lambda x: (x["d"], x["typ"] not in ("_EK", "_KAPA", "_AC", "BOLUNME"), x["typ"] == "_AC", x["typ"] in ("SAT", "VIRMAN_CIK"))):
        s, t = x["sym"], x["typ"]
        if t in ("AL", "VIRMAN_GIR"):
            q[s] = q.get(s, 0.0) + (x["qty"] or 0)
        elif t in ("SAT", "VIRMAN_CIK"):
            q[s] = q.get(s, 0.0) - (x["qty"] or 0)
        elif t == "_KAPA":                                             # Trading 212: eski pay kapanır, yenisi açılır
            kapa[(s, x["d"])], x["skip"] = x["qty"] or 0.0, "Bölünmeden önceki adet"
        elif t in ("_EK", "_AC"):
            var = kapa.get((s, x["d"]), 0.0) if t == "_AC" else q.get(s, 0.0)
            k = (x["qty"] or 0) / var if t == "_AC" and var else 1 + x["x"] / var if t == "_EK" and var > 0 else 0.0
            i = inst.iid(s) if ":" in s else None
            bil = [o for g, o in pf.splits(i) if abs((tr.to_date(g) - tr.to_date(x["d"])).days) <= 10] if i else []
            f = Fraction(k).limit_denominator(100) if k > 0 else Fraction(0)
            if bil:
                x["skip"], k = BOLUNDU, bil[0]
            elif f and abs(float(f) - k) < 0.002 * k:
                x["typ"], x["qty"], k = "BOLUNME", float(f), float(f)
            else:
                x["err"] = ["Bölünmenin oranı dosyadan bulunamadı; önceki alışlar eksik olabilir. “Bölünme (elle)” ile yaz"]
            if s in q and k > 0:
                q[s] *= k


_RAKAM = re.compile(r"\d")
TUR = dict(pf.TYPES, _VERGI="Stopaj", _IADE="Temettü", _EK="Bölünme", _AC="Bölünme", _KAPA="Bölünme", BOLUNME="Bölünme")      # önizlemede satırın türü
HAM = {"d": ("date", "run date", "activity date", "trade date", "tradedate", "datetime", "time", "time utc", "date time", "settle date"), "typ": ("action", "type", "transaction type", "trans code", "buy sell", "description"), "sym": ("symbol", "isin", "ticker", "instrument", "code", "details", "name"),
       "qty": ("quantity", "shares", "no of shares", "units"), "px": ("price", "t price", "tradeprice", "price share", "share price", "price per share"), "ccy": ("currency", "currencyprimary", "currency total"), "amt": ("amount", "net amount", "total", "total amount", "proceeds", "gross amount")}


def oku(text: str, esle: Optional[Dict[str, str]] = None) -> Optional[dict]:
    """ekstre.read ile aynı biçimde {rows, unused, notes}; ayrıca kurum: tanınan ad, sor: sembolü bulunamayanlar, elde: dosyanın yazdığı adetler. Tanınmıyorsa None."""
    z = tani(text)
    if z is None:
        return None
    b, xs, i0 = z
    if b.id == "vanguard":                                             # işlemlerden önce, bugünkü adetlerin ayrı tablosu vardır
        i0 = next((i for i, (_, c) in enumerate(xs[:i0]) if norm(c[0]) == "account number"), i0)
    kes = len(xs) > MOST
    xs = xs[:MOST]
    ondalik = Counter(m[1] for _, c in xs[i0 + 1:i0 + 400] for h in c for m in [re.match(r"^[-−(]?[^\d]{0,4}\d+([.,])(?:\d{1,2}|\d{4,})\)?$", h.strip())] if m)
    D = Defter(esle or {}, virgul=ondalik[","] > ondalik["."])
    if b.id == "ibkr":
        _ib(D, xs)
    else:
        ad = [norm(h) for h in xs[i0][1]]
        for n, c in xs[i0 + 1:]:
            yeni = None if _RAKAM.search("".join(c)) else _baslik(c)
            if yeni or b.id == "vanguard" and norm(c[0]) == "account number":      # dosyada ikinci tablo: yeni başlık
                ad = [norm(h) for h in c]
                b = yeni or b
                continue
            if sum(bool(h.strip()) for h in c) > 1:                                # tek hücre: dosyanın sonundaki açıklama
                b.oku(D, Satir(ad, n, c))
    ys = _stopaj(D.xs)
    _bol(ys)
    if len(D.hesap - {""}) > 1:
        _arasi(ys)
    rows, neden = [], Counter()
    for x in sorted(ys, key=lambda x: x["n"]):
        h = x.get("ham")
        if h is not None:
            x.update({k: h.one(*v)[:60] for k, v in HAM.items()})
        bas = {k: x.get(k) for k in ("d", "typ", "sym", "qty", "px", "ccy", "fee", "amt")}
        if x.get("skip") or x.get("err"):
            neden[(x.get("err") or [""])[0]] += 1
            rows.append({"n": x["n"], "raw": dict(bas, typ=TUR.get(x.get("typ"), x.get("typ"))), "t": None, "err": x.get("err") or [], "warn": [], "info": [], "skip": x.get("skip") or ""})
            continue
        if x["sym"] and ":" not in x["sym"]:
            rows.append({"n": x["n"], "raw": dict(bas, typ=TUR.get(x["typ"])), "t": None, "err": [f"“{x['sym']}” hangi varlık, bilinmiyor; yukarıda kodunu yaz"], "warn": [], "info": [], "skip": ""})
            continue
        t, e, w, i = pf.draft(dict(x, d=tr.iso(x["d"]) if x["d"] else "", cevir=D.env), comm=0, table=True)
        rows.append({"n": x["n"], "raw": bas, "t": t, "err": e, "warn": x.get("warn", []) + w, "info": i, "skip": ""})
    notes = [NOT[b.id]] if b.id in NOT else []
    notes += D.notlar
    if kes:
        notes.append(f"Dosya çok uzun; ilk {tr.fmt(MOST, 0)} satırı okundu. Kalanını daha kısa bir tarih aralığıyla yeniden dışa aktar.")
    if len(D.hesap - {""}) > 1:
        notes.append(f"Dosyada {len(D.hesap - {''})} hesap var; hepsi aynı portföye eklenir.")
    if neden[OPSIYON]:
        notes.append(f"{neden[OPSIYON]} opsiyon ya da vadeli satırı eklenmeyecek: program yurt dışındakileri izlemiyor.")
    if neden[ACIGA]:
        notes.append(f"{neden[ACIGA]} açığa satış satırı eklenmeyecek: program açığa satışı izlemiyor.")
    return {"rows": rows, "unused": [], "notes": notes, "kurum": b.ad, "sor": D.sor, "elde": {s: v for s, v in D.elde.items() if ":" in s}}

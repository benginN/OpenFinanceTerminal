"""Yabancı şirketlerin mali tabloları ve oranları. Kaynak Yahoo; tablolar ortak kalem adlarıyla gelir: dört yıl, beş altı çeyrek, son 12 ay.

Oranların formülleri BIST'tekiyle aynıdır (metrics.CAT); tek fark büyümenin enflasyondan arındırılmamış olmasıdır.
Kaynağın hiç doldurmadığı kalemler (toplam gelir, FAVÖK, seyreltilmiş hisse başı kâr) eldekilerden hesaplanır.
"""
from __future__ import annotations

import calendar
import datetime as dt
import functools
import json
import math
import time
import zlib
from bisect import bisect_left
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import cache, cal, errors, req, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import yahoo
from . import bars, borsa, expr, inst, market, metrics, quotes, sirket, stats
from .metrics import TAX, div

# kalem: (Türkçe adı, grup). Sıra ekrandaki sıradır; girintili satırlar bir üsttekinin parçasıdır
GELIR = [("rev", "Satış gelirleri", 0), ("cogs", "Satışların maliyeti", 1), ("gross", "Brüt kâr", 0), ("rd", "Araştırma ve geliştirme", 1), ("sga", "Pazarlama ve genel yönetim", 1), ("opex", "Faaliyet giderleri", 1), ("op", "Faaliyet kârı", 0),
         ("dep", "Amortisman", 1), ("ebitda", "FAVÖK", 0), ("nii", "Net faiz geliri", 0), ("nonii", "Faiz dışı gelir", 0), ("prem", "Kazanılan prim", 0), ("claims", "Hasar ve tazminat", 1), ("prov", "Kredi karşılığı", 1), ("intexp", "Faiz gideri", 1), ("intinc", "Faiz geliri", 1),
         ("pbt", "Vergi öncesi kâr", 0), ("tax", "Vergi", 1), ("net", "Net kâr (ana ortaklık)", 0), ("norm", "Bir defalıklar hariç net kâr", 0), ("eps", "Hisse başı kâr", 0)]
BILANCO = [("assets", "Toplam varlıklar", 0), ("ca", "Dönen varlıklar", 0), ("cash", "Nakit ve benzerleri", 1), ("cashst", "Nakit ve kısa vadeli yatırım", 1), ("rec", "Ticari alacaklar", 1), ("inv", "Stoklar", 1), ("loans", "Krediler, net", 1), ("ppe", "Maddi duran varlıklar", 1),
           ("goodwill", "Şerefiye", 1), ("intang", "Diğer maddi olmayan varlıklar", 1), ("invest", "Uzun vadeli yatırımlar", 1), ("liab", "Toplam yükümlülükler", 0), ("cl", "Kısa vadeli yükümlülükler", 0), ("pay", "Ticari borçlar", 1), ("deposits", "Mevduat", 1), ("debtst", "Kısa vadeli finansal borç", 1),
           ("debtlt", "Uzun vadeli finansal borç", 1), ("debt", "Toplam finansal borç", 0), ("netdebt", "Net borç", 0), ("eq", "Özkaynak (ana ortaklık)", 0), ("minor", "Azınlık payları", 1), ("re", "Birikmiş kârlar", 1), ("tbv", "Maddi defter değeri", 0), ("n", "Pay sayısı", 0)]
NAKIT = [("cfo", "İşletme nakdi", 0), ("sbc", "Hisse bazlı ödemeler", 1), ("wc", "İşletme sermayesi değişimi", 1), ("cfi", "Yatırım nakdi", 0), ("capex", "Yatırım harcaması", 1), ("acq", "Satın almalar", 1), ("fcf", "Serbest nakit akımı", 0), ("cff", "Finansman nakdi", 0), ("divp", "Ödenen temettü", 1),
         ("buyback", "Hisse geri alımı", 1), ("debtin", "Alınan borç", 1), ("debtout", "Ödenen borç", 1)]
FLOW = {k for k, _, _ in GELIR + NAKIT}
# kalem → kaynağın adları; ilk dolu olan alınır
SRC = {"rev": ("OperatingRevenue",), "cogs": ("CostOfRevenue",), "gross": ("GrossProfit",), "rd": ("ResearchAndDevelopment",), "sga": ("SellingGeneralAndAdministration",), "opex": ("OperatingExpense",), "op": ("OperatingIncome",), "ebit": ("EBIT",), "dep": ("ReconciledDepreciation", "DepreciationAndAmortization"),
       "ebitda": ("NormalizedEBITDA",), "nii": ("NetInterestIncome",), "nonii": ("NonInterestIncome",), "prem": ("TotalPremiumsEarned",), "claims": ("NetPolicyholderBenefitsAndClaims",), "prov": ("CreditLossesProvision",), "intexp": ("InterestExpense",), "intinc": ("InterestIncome",), "pbt": ("PretaxIncome",), "tax": ("TaxProvision",),
       "net": ("NetIncomeCommonStockholders", "NetIncome"), "norm": ("NormalizedIncome",),
       "assets": ("TotalAssets",), "ca": ("CurrentAssets",), "cash": ("CashAndCashEquivalents",), "cashst": ("CashCashEquivalentsAndShortTermInvestments",), "rec": ("AccountsReceivable", "Receivables"), "inv": ("Inventory",), "loans": ("NetLoan",), "ppe": ("NetPPE",), "goodwill": ("Goodwill",), "intang": ("OtherIntangibleAssets",),
       "invest": ("InvestmentsAndAdvances",), "liab": ("TotalLiabilitiesNetMinorityInterest",), "cl": ("CurrentLiabilities",), "pay": ("AccountsPayable", "Payables"), "deposits": ("TotalDeposits",), "debtst": ("CurrentDebtAndCapitalLeaseObligation", "CurrentDebt"), "debtlt": ("LongTermDebtAndCapitalLeaseObligation", "LongTermDebt"), "debt": ("TotalDebt",),
       "eq": ("CommonStockEquity", "StockholdersEquity"), "minor": ("MinorityInterest",), "re": ("RetainedEarnings",), "tbv": ("TangibleBookValue",), "n": ("OrdinarySharesNumber", "ShareIssued"),
       "cfo": ("OperatingCashFlow",), "sbc": ("StockBasedCompensation",), "wc": ("ChangeInWorkingCapital",), "cfi": ("InvestingCashFlow",), "capex": ("CapitalExpenditure",), "acq": ("NetBusinessPurchaseAndSale",), "fcf": ("FreeCashFlow",), "cff": ("FinancingCashFlow",), "divp": ("CashDividendsPaid",), "buyback": ("RepurchaseOfCapitalStock",),
       "debtin": ("IssuanceOfDebt",), "debtout": ("RepaymentOfDebt",)}
PAYLI = ("BRL",)                        # imtiyazlı pay kâra ortaktır (Bradesco, Santander Brasil): kaynağın "adi pay sahiplerine düşen" kârı şirketin yarısıdır, piyasa değeri ise iki grubu da kapsar
AGE = 7 * 86400                         # açılan şirketin tablosu bu kadar eskiyse arkada yenilenir


def _types() -> List[str]:
    flow = FLOW | {"ebit"}
    return [p + s for p, ks in (("annual", SRC), ("quarterly", SRC), ("trailing", [k for k in SRC if k in flow])) for k in ks for s in SRC[k]]


def back(d: int, m: int) -> int:
    """m ay önceki ay sonu: 20260930, 3 → 20260630"""
    y, a = divmod(d // 10000 * 12 + d // 100 % 100 - 1 - m, 12)
    return y * 10000 + (a + 1) * 100 + calendar.monthrange(y, a + 1)[1]


def _fits(v: float, dep: Optional[float], ops: Iterable[Optional[float]], rev: float) -> bool:
    """FAVÖK, faaliyet kârı (diğer gelirler dahil ya da hariç) + amortismandan satışın %4'ünden çok ayrılmıyor mu? Denetlenemiyorsa evet."""
    k = [x + dep for x in ops if x is not None and dep]
    return not k or rev <= 0 or min(k) - 0.04 * rev <= v <= max(k) + 0.04 * rev


class Fin:
    """Bir şirketin tabloları. A yıllık, Q çeyreklik, T son 12 ay: {kalem: {dönem sonu: değer}}."""

    def __init__(self, v: dict):
        self.ccy: str = v.get("ccy") or ""
        self.A, self.Q, self.T = ({k: {int(d): x for d, x in q.items()} for k, q in (v.get(p) or {}).items()} for p in "AQT")
        for q in (self.A, self.Q, self.T):                    # kaynağın "faaliyet geliri" her şirkette toplam satış değildir: Delta'da yalnız bilet, Valero'da özel tüketim vergisi de içinde
            c, g = q.get("cogs") or {}, q.get("gross") or {}
            if c and g:
                q["rev"] = {**q.get("rev", {}), **{d: c[d] + g[d] for d in c if d in g}}
        self.H: Dict[str, Dict[int, float]] = {}               # altı aylık toplamlar
        self._halves()
        self._sound()
        self.years = sorted(self.A.get("assets") or self.A.get("net") or self.A.get("rev") or {})
        self.quarters = sorted(self.Q.get("assets") or self.Q.get("net") or self.Q.get("rev") or {})

    def _halves(self) -> None:
        """Bir çeyreği atlayan kaynak sonraki "çeyreği" altı aylık toplam olarak verebiliyor (Repsol 2025/12). Satışı komşu çeyreklerin bir buçuk katını aşan böyle dönem çeyrek sayılmaz."""
        q = self.Q.get("rev") or {}
        ds = sorted(q)
        for i, d in enumerate(ds):
            if not i or back(d, 3) in q or back(d, 6) != ds[i - 1]:
                continue
            near = [q[x] for x in (ds[i - 1], *ds[i + 1:i + 2])]
            if sum(near) > 0 and q[d] > 1.5 * sum(near) / len(near):
                for k in FLOW:
                    if d in self.Q.get(k, {}):
                        self.H.setdefault(k, {})[d] = self.Q[k].pop(d)

    def flow(self, k: str, a: int, b: int) -> Optional[float]:
        """a dönem sonundan sonra başlayıp b'de biten sürenin toplamı: yıl, son 12 ay ve çeyrek toplamlarının farkından. Kaynak beş altı çeyrek verdiği için
        geçen yılın eksik dönemleri böyle bulunur: ilk dokuz ay = yıl eksi son çeyrek. Eldekiler yetmiyorsa None."""
        g: Dict[int, List[Tuple[int, float]]] = {}
        for q, m in ((self.Q, 3), (self.H, 6), (self.A, 12), (self.T, 12)):
            for d, v in q.get(k, {}).items():
                p, v = back(d, m), self.odd.get(d, v) if m == 3 and k == "ebitda" else v              # toplamlar kaynağın kendi sayısıyla kapanır
                g.setdefault(p, []).append((d, v))
                g.setdefault(d, []).append((p, -v))
        seen, line = {a}, [(a, 0.0)]
        while line:                                                                 # en az toplamla ulaşılan yol
            d, x = line.pop(0)
            if d == b:
                return x
            for e, v in g.get(d, []):
                if e not in seen:
                    seen.add(e)
                    line.append((e, x + v))
        return None

    def quarter(self, k: str, d: int) -> Optional[float]:
        """Çeyreğin değeri: kaynağın verdiği, yoksa toplamların farkından. Satış sıfırın altına düşüyorsa eldeki toplamlar birbirini tutmuyordur."""
        v = self.Q.get(k, {}).get(d)
        return v if v is not None or k == "eps" else self.span(k, d, 3)

    def span(self, k: str, d: int, m: int) -> Optional[float]:
        """d'de biten m aylık toplam. Kaynağın yıllık ve çeyreklik FAVÖK tanımı farklıysa farkları anlamsızdır, o zaman boş kalır."""
        x = lambda n: self.flow(n, back(d, m), d)
        v = x(k)
        s = v if k == "rev" else x("rev") if "rev" in self.A else 1.0
        return None if v is None or s is None or s <= 0 or k == "ebitda" and not _fits(v, x("dep"), (x("ebit"), x("op")), s) else v

    def _sound(self) -> None:
        """Amortismanını ara dönemde açıklamayan şirkette (Delta, Neste, Tencent) kaynağın ara dönem FAVÖK'ü amortismansızdır.
        Yerine faaliyet kârı + son yılın amortismanı konur; tahmin olduğu est ile bildirilir."""
        dep = self.A.get("dep") or {}
        self.est = False
        self.odd: Dict[int, float] = {}                         # kaynağın kendi kalemleriyle tutmayan çeyrek FAVÖK'ü: {dönem: kaynağın yazdığı}
        for d, v in list(self.Q.get("ebitda", {}).items()):
            x, e, o, r = (self.Q.get(n, {}).get(d) for n in ("dep", "ebit", "op", "rev"))
            if x and not _fits(v, x, (e, o), r or 0):                              # SAP 2025/12: yıl ile ara dönemlerin tanım farkı son çeyreğe yığılmış
                self.Q["ebitda"][d], self.odd[d] = (e if e is not None else o) + x, v
        if not dep:
            return
        y = dep[max(dep)]
        for q, n in ((self.Q, 4), (self.T, 1)):
            for d in [d for d in q.get("ebitda", {}) if d not in q.get("dep", {})]:
                op = q.get("op", {}).get(d)
                if op is None:
                    del q["ebitda"][d]
                elif q["ebitda"][d] - op < 0.6 * y / n:
                    q["ebitda"][d], self.est = op + y / n, True

    def trail(self, k: str) -> Optional[float]:
        """Son 12 ay: kaynağın kendi toplamı, yoksa ardışık son dört çeyrek. Son yıl biter bitmez yılın kendisidir."""
        t, q, a = self.T.get(k), self.Q.get(k) or {}, self.A.get(k) or {}
        last = max(self.quarters[-1:] + self.years[-1:], default=0)
        if t and max(t) >= last - 200:                                  # kaynak toplamı bir çeyrek geriden yazabiliyor
            return t[max(t)]
        ds = sorted(q)[-4:]
        if len(ds) == 4 and (tr.to_date(ds[-1]) - tr.to_date(ds[0])).days < 290 and ds[-1] >= max(a, default=0):
            return sum(q[d] for d in ds)
        return a[last] if last in a else None

    def ttm(self, k: str) -> Optional[float]:
        """Oranların paydası: son 12 ay, o yoksa son yıl (altı ayda bir raporlayanlar)."""
        v, a = self.trail(k), self.A.get(k)
        return v if v is not None else a[max(a)] if a else None

    def last(self, k: str, back: int = 0) -> Optional[float]:
        """Bilanço kaleminin son değeri; back=1 bir yıl öncesi."""
        q, a = self.Q.get(k) or {}, self.A.get(k) or {}
        both = {**a, **q}
        if not both:
            return None
        d = max(both)
        if not back:
            return both[d]
        goal = tr.to_date(d).toordinal() - 365 * back
        near = min(both, key=lambda x: abs(tr.to_date(x).toordinal() - goal))
        return both[near] if abs(tr.to_date(near).toordinal() - goal) < 50 else None

    def prior(self) -> Optional[int]:
        """Son yıldan bir önceki hesap yılı; aradaki yıl eksikse ya da şirket dönemini değiştirmişse (altı aylık “yıl”) None."""
        y = self.years[-2:]
        return y[0] if len(y) > 1 and 330 < (tr.to_date(y[1]) - tr.to_date(y[0])).days < 400 else None

    def day(self) -> int:
        """Son bilançonun dönem sonu."""
        return max(self.quarters[-1:] + self.years[-1:], default=0)

    def bank(self) -> bool:
        return bool(self.A.get("nii") and self.A.get("deposits"))

    def insurer(self) -> bool:
        return bool(self.A.get("prem")) and not self.bank()


def parse(raw: Dict[str, List[tuple]]) -> dict:
    """yahoo.statements yanıtı → saklanan biçim. Eksik kalemler eldekilerden tamamlanır. Tablo parasını değiştiren şirkette (Compass: 2022 sterlin, sonrası dolar)
    son dönemin parası geçerlidir; öteki parayla yazılmış dönemler çevrilmeden yan yana durmasın diye alınmaz."""
    out: dict = {"ccy": ""}
    n: Dict[str, int] = {}
    para = [(d, c) for s, q in raw.items() if not s.endswith(SRC["n"]) for d, _, c in q if c]
    son = max(para)[0] if para else 0
    for d, c in para:
        if d == son:
            n[c] = n.get(c, 0) + 1
    ccy, k = yahoo.money(max(n, key=lambda c: n[c]) if n else "")
    out["ccy"] = ccy
    for p, pre in (("A", "annual"), ("Q", "quarterly"), ("T", "trailing")):
        g: Dict[str, Dict[int, float]] = {}
        for key, names in SRC.items():
            for s in names[::-1] if key == "net" and ccy in PAYLI else names:
                q = raw.get(pre + s)
                if q:
                    g[key] = {d: v / (1 if key == "n" else yahoo.money(c)[1] if c else k) for d, v, c in q if key == "n" or not c or yahoo.money(c)[0] == ccy}
                    break
        for d in {d for q in g.values() for d in q}:
            x = lambda key: g.get(key, {}).get(d)
            put = lambda key, v: g.setdefault(key, {}).update({d: v}) if v is not None and x(key) is None else None
            if x("cogs") is not None and x("gross") is not None:
                put("rev", x("cogs") + x("gross"))
            if x("nii") is not None and x("nonii") is not None and x("rev") is None:
                put("rev", x("nii") + x("nonii"))
            put("op", x("ebit"))
            base = x("ebit") if x("ebit") is not None else x("op")
            if base is not None and x("dep") is not None:
                put("ebitda", base + x("dep"))
            if x("cfo") is not None and x("capex") is not None:
                put("fcf", x("cfo") + x("capex"))
            if x("debt") is None and (x("debtst") is not None or x("debtlt") is not None):
                put("debt", (x("debtst") or 0) + (x("debtlt") or 0))
            if x("debt") is not None and (x("cashst") is not None or x("cash") is not None):
                put("netdebt", x("debt") - (x("cashst") if x("cashst") is not None else x("cash")))
            if x("net") is not None and x("n"):
                put("eps", x("net") / x("n"))
        out[p] = g
    return out


# --- saklama --------------------------------------------------------------------------------------------------------------------
def load(i: int) -> Optional[Fin]:
    b = mdb.val("SELECT data FROM wfin WHERE inst=?", i)
    return Fin(json.loads(zlib.decompress(b))) if b else None


def _dump(x: Dict[str, float]) -> str:
    return json.dumps({k: int(v) if k in ("r_d", "per") else float("%.6g" % v) for k, v in x.items()}, separators=(",", ":"))          # tarihler yuvarlanmaz


def _bolunme(old: dict, new: dict) -> Optional[float]:
    """Aradaki bölünmenin katsayısı, tabloların kendisinden: bölünmeden sonra kaynak aynı dönemin pay sayısını yeniden yazar. Ortak dönem yoksa None."""
    xs = [y / x for p in "AQ" for d, x in ((old.get(p) or {}).get("n") or {}).items() for y in [((new.get(p) or {}).get("n") or {}).get(int(d))] if x and y]
    m = stats.median(xs) if xs else None
    return None if m is None else 1.0 if 0.8 < m < 1.25 else m


def merge(old: dict, new: dict, k: float = 1.0) -> dict:
    """Kaynak yalnız son dört yılı ve beş altı çeyreği verir: daha önce inmiş dönemler atılmaz, geçmiş zamanla uzar. Aynı dönemde yeni sayı geçerlidir.
    Arada bölünme olduysa eski pay sayısı katsayısıyla çarpılır, hisse başı kâr bölünür; katsayı ortak dönemlerden, yoksa k'dan (bilinen bölünmeler). Rapor parası değiştiyse eskiler karışmaz."""
    if not old or not new or old.get("ccy") != new.get("ccy"):
        return new
    k = _bolunme(old, new) or k
    for p in "AQT":
        for key, q in (old.get(p) or {}).items():
            g = new.setdefault(p, {}).setdefault(key, {})
            for d, v in q.items():
                g.setdefault(int(d), v * k if key == "n" else v / k if key == "eps" else v)
    return new


def fetch(r: dict) -> Optional[Fin]:
    """Tabloları indirir, eldeki eski dönemlerle birleştirir, oranları hesaplayıp yazar."""
    from . import yurtdisi
    b = borsa.of(r)
    y = yurtdisi.symbols(b, r["code"])[1] if b else ""
    if not y:
        return None
    try:
        v = parse(yahoo.statements(y, _types()))
        err = "" if v["A"] or v["Q"] else "yok"
    except FetchError as e:
        if e.kind != errors.NOTFOUND:
            raise
        v, err = {}, "yok"
    e = mdb.row("SELECT data,at FROM wfin WHERE inst=? AND data IS NOT NULL", r["id"])
    if e and not err:
        son = tr.ymd(dt.datetime.fromtimestamp(e["at"], cal.TZ).date())
        v = merge(json.loads(zlib.decompress(e["data"])), v, math.prod(x for x, in mdb.tuples("SELECT v FROM wca WHERE inst=? AND typ='B' AND d>? AND v BETWEEN 0.001 AND 100", r["id"], son)))
    f = Fin(v) if v and not err else None
    if f:
        k, nd = fx(f.ccy, r["ccy"] or f.ccy), f.last("netdebt")
        yurtdisi.learn(r, f.last("n"), nd * k if k and nd is not None else None)
    rat = ratios(r, f) if f else {}
    mdb.ex("""INSERT INTO wfin(inst,data,ratios,at,err) VALUES(?,?,?,?,?) ON CONFLICT(inst) DO UPDATE SET data=COALESCE(excluded.data,data), ratios=COALESCE(excluded.ratios,ratios), at=excluded.at, err=excluded.err""",
           r["id"], zlib.compress(json.dumps(v, separators=(",", ":")).encode(), 9) if f else None, _dump(rat) if rat else None, time.time(), err)
    return f


def ensure(r: dict, wait: float = 9) -> Optional[Fin]:
    """Ekranın tablosu: eldeki hemen, yoksa kaynaktan; bayatsa arkada yenilenir. Kaynakta yoksa None."""
    f = load(r["id"])
    st = mdb.row("SELECT at,err FROM wfin WHERE inst=?", r["id"]) or {}
    age = time.time() - (st.get("at") or 0)
    if f and age < AGE or not f and st.get("err") == "yok" and age < 14 * 86400:
        return f
    try:
        req.run("wfin:" + r["sym"], lambda: bool(fetch(r)), wait=0 if f else wait, again=1800)
    except FetchError as e:
        if not f:
            raise
        log.info("%s mali tablosu yenilenemedi: %s", r["sym"], e)
    return load(r["id"])


def fx(own: str, ccy: str) -> Optional[float]:
    """own cinsinden 1 birimin ccy değeri, son kurla."""
    if own == ccy or not own or not ccy:
        return 1.0 if own == ccy else None
    p = bars.rate(own, ccy)
    if not p:
        return None

    def px(s: str) -> Optional[float]:                        # parite dizine daha eklenmemişse kur bilinmiyor demektir, hata değil
        r = inst.find(s)
        return (quotes.get(r["sym"]) or {}).get("px") if r else None
    v = expr.value(expr.parse(p[0]), px)
    return v ** p[1] if v else None


# --- oranlar --------------------------------------------------------------------------------------------------------------------
def fscore(f: Fin) -> Tuple[Optional[int], List[Tuple[str, Optional[bool]]]]:
    """Piotroski F: son mali yıl ile bir önceki. (puan, [(sınama, sonuç)]); üçten az sınama eksikse puan verilir."""
    n, T = fsteps(f)
    return n, [(a, ok) for a, ok, _ in T]


def fsteps(f: Fin) -> Tuple[Optional[int], List[Tuple[str, Optional[bool], str]]]:
    """fscore'un sınamaları, dayandıkları sayılarla: (puan, [(sınama, sonuç, "bir yıl önce → şimdi")])"""
    ys = f.years[-3:]
    if not f.prior():
        return None, []
    a, b = ys[-1], ys[-2]
    c = ys[-3] if len(ys) > 2 else None
    g = lambda k, d: f.A.get(k, {}).get(d) if d else None
    avg = lambda d, e: ((g("assets", d) or 0) + (g("assets", e) or g("assets", d) or 0)) / 2 or None
    cmp = lambda x, y: None if x is None or y is None else x > y
    pc, n2 = (lambda x: "–" if x is None else tr.pct(x * 100)), (lambda x: "–" if x is None else tr.fmt(x))
    big = lambda x: "–" if x is None else tr.big(x)
    was = lambda q, x, y: "" if x is None and y is None else f"{q(x)} → {q(y)}"
    roa, roa0 = div(g("net", a), avg(a, b)), div(g("net", b), avg(b, c))
    lt, cr, gm = ((lambda d: div(g("debtlt", d) or 0, g("assets", d))), (lambda d: div(g("ca", d), g("cl", d))), (lambda d: div(g("gross", d), g("rev", d))))
    at, at0 = div(g("rev", a), avg(a, b)), div(g("rev", b), avg(b, c))
    T: List[Tuple[str, Optional[bool], str]] = [
        ("Net kâr artıda", None if g("net", a) is None else g("net", a) > 0, was(big, g("net", b), g("net", a))), ("İşletme nakdi artıda", None if g("cfo", a) is None else g("cfo", a) > 0, was(big, g("cfo", b), g("cfo", a))),
        ("Aktif kârlılığı arttı", cmp(roa, roa0), was(pc, roa0, roa)), ("İşletme nakdi net kârdan büyük", cmp(g("cfo", a), g("net", a)), "" if g("cfo", a) is None or g("net", a) is None else f"{big(g('cfo', a))} nakit, {big(g('net', a))} kâr"),
        ("Uzun vadeli borcun aktife oranı azaldı", cmp(lt(b), lt(a)), was(pc, lt(b), lt(a))), ("Cari oran arttı", cmp(cr(a), cr(b)), was(n2, cr(b), cr(a))),
        ("Yeni pay çıkarılmadı", None if not g("n", a) or not g("n", b) else g("n", a) <= g("n", b) * 1.005, was(lambda x: "–" if x is None else tr.big(x) + " pay", g("n", b), g("n", a))),
        ("Brüt marj arttı", cmp(gm(a), gm(b)), was(pc, gm(b), gm(a))), ("Aktif devir hızı arttı", cmp(at, at0), was(n2, at0, at))]
    ok = [x for _, x, _ in T if x is not None]
    return (sum(ok) if len(ok) >= 7 else None), T


def _pos(x: Optional[float]) -> Optional[float]:
    return x if x is not None and x > 0 else None


def basics(T: Callable, L: Callable, bank: bool, ins: bool, strict: bool = False) -> Dict[str, Optional[float]]:
    """Fiyata bağlı olmayan oranlar. T(kalem): dönemin akımı; L(kalem, geri): dönem sonu bilançosu, geri=1 bir yıl öncesi.
    strict: bir yıl önceki bilanço yoksa ortalama isteyen oranlar boş kalır, dönem sonu değeriyle geçiştirilmez."""
    A = lambda key: None if L(key) is None else (L(key) + L(key, 1)) / 2 if L(key, 1) is not None else None if strict else L(key)
    rev, net, ebitda, ebit, fcf, eq = T("rev"), T("net"), T("ebitda"), T("op"), T("fcf"), L("eq")
    out: Dict[str, Optional[float]] = {"roe": div(net, _pos(A("eq")), 100), "roa": div(net, A("assets"), 100), "nm": div(net, _pos(rev), 100)}
    if bank:
        prov = T("prov")
        out.update(nim=div(T("nii"), A("assets"), 100), ldr=div(L("loans"), _pos(L("deposits")), 100), eqa=div(eq, L("assets"), 100), cor=div(abs(prov), A("loans"), 100) if prov is not None else None)
        return out
    if ins:
        out.update(eqa=div(eq, L("assets"), 100), loss=div(abs(T("claims")), _pos(T("prem")), 100) if T("claims") is not None else None)
        return out
    cogs, assets, cl, ca, nd = T("cogs"), L("assets"), L("cl"), L("ca"), L("netdebt")
    ic = lambda b_: None if L("eq", b_) is None or L("netdebt", b_) is None else L("eq", b_) + (L("minor", b_) or 0) + L("netdebt", b_)
    icm = None if ic(0) is None else (ic(0) + ic(1)) / 2 if ic(1) is not None else None if strict else ic(0)
    out.update(roic=div(ebit * (1 - TAX) if ebit is not None else None, _pos(icm), 100), gm=div(T("gross"), _pos(rev), 100), ebitm=div(ebit, _pos(rev), 100), ebitdam=div(ebitda, _pos(rev), 100), fcfm=div(fcf, _pos(rev), 100), cr=div(ca, _pos(cl)),
               qr=div(ca - (L("inv") or 0) if ca is not None else None, _pos(cl)), lev=div(L("liab"), assets, 100), de=div(L("debt"), _pos(eq), 100), nde=div(nd, _pos(ebitda)), icr=div(ebit, abs(T("intexp"))) if T("intexp") else None, at=div(rev, A("assets")), dio=div(A("inv"), _pos(cogs), 365),
               dso=div(A("rec"), _pos(rev), 365), dpo=div(A("pay"), _pos(cogs), 365), capexs=div(abs(T("capex")), _pos(rev), 100) if T("capex") is not None else None, cfon=div(T("cfo"), _pos(net)))
    if None not in (out["dio"], out["dso"], out["dpo"]):
        out["ccc"] = out["dio"] + out["dso"] - out["dpo"]                                 # type: ignore[operator]
    z, _ = altman(T, L)
    out["z"] = z
    return out


def altman(T: Callable, L: Callable) -> Tuple[Optional[float], List[dict]]:
    """Altman Z″ ve parçaları; BIST'tekiyle aynı formül."""
    ca, cl, re_, ebit, liab, eq, assets = L("ca"), L("cl"), L("re"), T("op"), L("liab"), L("eq"), L("assets")
    if None in (ca, cl, re_, ebit, liab, eq) or not assets or not liab:
        return None, []
    rows = [{"n": n, "x": None if i == 0 else v, "w": w, "c": w * v} for i, ((w, n), v) in enumerate(zip(sirket.ALTMAN, (1.0, (ca - cl) / assets, re_ / assets, ebit / assets, eq / liab)))]
    return sum(r["c"] for r in rows), rows


def of_year(f: Fin, y: int) -> Dict[str, Optional[float]]:
    """O mali yılın oranları. Kaynağın verdiği ilk yılda, bir önceki yılın bilançosu bulunmadığı için ortalama isteyenler boştur."""
    i = f.years.index(y)
    return basics(lambda k: f.A.get(k, {}).get(y), lambda k, b=0: f.A.get(k, {}).get(f.years[i - b]) if i >= b else None, f.bank(), f.insurer(), True)


def before(ds: Iterable[int], d: int) -> Optional[int]:
    """Dönemler içinde bir yıl önceki aynı dönem"""
    goal = tr.to_date(d).toordinal() - 365
    x = min(ds, key=lambda y: abs(tr.to_date(y).toordinal() - goal), default=None)
    return x if x is not None and abs(tr.to_date(x).toordinal() - goal) < 20 else None


def growth(P: Dict[str, Dict[int, float]], k: str, d: int) -> Optional[float]:
    """Kalemin bir yıl önceki aynı döneme göre değişimi, %. Önceki dönem sıfır ya da zararsa boş."""
    q = P.get(k) or {}
    b = before(q, d)
    x = div(q.get(d), _pos(q[b])) if b else None
    return (x - 1) * 100 if x is not None else None


def ratios(r: dict, f: Fin) -> Dict[str, float]:
    """Son fiyatla oranlar. Anahtarlar metrics.CAT ile aynıdır; r_px hesapta kullanılan fiyat, r_d o fiyatın günü (market.snap'teki gibi)."""
    q = mdb.row("SELECT px,extra FROM quotes WHERE sym=?", r["sym"]) or {}
    px, ex = q.get("px"), json.loads(q.get("extra") or "{}")
    k = fx(f.ccy, r["ccy"]) if f.ccy else None                      # tablo parası → fiyat parası
    n = f.last("n")
    cap = ex.get("mcap") or (px * n if px and n else None)         # ABD'deki yabancı şirketin payı birden çok hisseyi temsil edebilir; kaynağın piyasa değeri esas
    cap = cap / k if cap and k else None                                 # tablo parasıyla
    ns = cap / (px / k) if cap and px and k else n                       # fiyatı px olan pay sayısı
    T, L = f.ttm, f.last
    bank, ins = f.bank(), f.insurer()
    rev, net, eq = T("rev"), T("net"), L("eq")
    out: Dict[str, Optional[float]] = {"fk": div(cap, _pos(net)), "pddd": div(cap, _pos(eq)), "ey": div(net, cap, 100)}
    out.update(basics(T, L, bank, ins))
    y = f.years
    if len(y) > 1:
        t0 = lambda key: sum(f.Q[key][d] for d in sorted(f.Q[key])[-8:-4]) if len(f.Q.get(key, {})) >= 8 else None
        for name, key in (("g_rev", "rev"), ("g_ebitda", "ebitda"), ("g_net", "net")):
            if bank and key == "ebitda":
                continue
            cur, old = (T(key), t0(key)) if t0(key) else (f.A.get(key, {}).get(y[-1]), f.A.get(key, {}).get(f.prior()))
            x = div(cur, _pos(old))
            out[name] = (x - 1) * 100 if x is not None else None
    if L("eq", 1):
        x = div(eq, _pos(L("eq", 1)))
        out["g_eq"] = (x - 1) * 100 if x is not None else None
    qs = f.quarters
    if len(qs) >= 5 and before(qs, qs[-1]):
        for name, key in (("gq_rev", "rev"), ("gq_net", "net")) + (() if bank else (("gq_ebitda", "ebitda"),)):
            out[name] = growth(f.Q, key, qs[-1])
    if qs and k:                                                     # son çeyreğin tutarları, fiyatın parasıyla; q_net0 bir yıl önceki aynı çeyrek
        b0 = before(qs, qs[-1])
        out.update({a: x * k for a, x in (("q_rev", f.Q.get("rev", {}).get(qs[-1])), ("q_net", f.Q.get("net", {}).get(qs[-1])), ("q_net0", f.Q.get("net", {}).get(b0 or 0))) if x is not None})
    out["per"] = f.day() or None                                     # son tablonun dönem sonu
    out.update(eps=div(net, ns), bvps=div(eq, ns), sps=div(rev, ns))
    if k:
        out.update({a: out[a] * k for a in ("eps", "bvps", "sps") if out.get(a) is not None})       # type: ignore[operator]
    if not bank and not ins:
        nd, ebitda, fcf = L("netdebt"), T("ebitda"), T("fcf")
        ev = cap + (nd or 0) + (L("minor") or 0) if cap else None
        out.update(ev=ev * k if ev and k else None, fd_favok=div(_pos(ev), _pos(ebitda)), fd_satis=div(_pos(ev), _pos(rev)), fs=div(cap, _pos(rev)), pfcf=div(cap, _pos(fcf)), fcfy=div(fcf, cap, 100), nd=nd * k if nd is not None and k else None, f=fscore(f)[0])
    if cap and n and not ex.get("mcap"):
        out["shares"] = n
    if cap and k:
        out["mcap"] = cap * k
    out["r_px"], out["r_d"] = px, ex.get("ld")
    return {a: float(b_) for a, b_ in out.items() if b_ is not None}


def stale(x: dict, er: Optional[int], at: Optional[float], now: float) -> bool:
    """Tablo yeniden alınmalı mı? x: saklanan oranlar, er: sıradaki bilanço günü. Üç ayda bir mutlaka; yeni çeyrek açıklanmış ama eldeki tabloda yoksa haftada bir.
    Açıklandığı, sıradaki bilançonun eldeki dönemden iki çeyrek ötede olmasından anlaşılır; o gün bilinmiyorsa çeyrek bitiminden 50 gün sonrası beklenir. Kaynak çok geride kaldıysa ısrar edilmez."""
    if at is None or now - at > 85 * 86400:
        return True
    if not x.get("per") or x.get("q_net") is None or now - at < 7 * 86400:
        return False
    d = tr.to_date(int(x["per"]))
    return 190 < (tr.to_date(er) - d).days < 300 if er else 141 < (dt.datetime.fromtimestamp(now, cal.TZ).date() - d).days < 240


def periods(f: Fin, kind: str) -> Sequence[int]:
    return f.years if kind == "A" else f.quarters


VER = 5                                 # saklanan oranların hesabı değişince artar


def renew() -> int:
    """Hesap değiştiyse depodaki bütün oranları eldeki tablolardan yeniden çıkarır; ağ kullanmaz."""
    old = (cache.read("wfin:ver") or (0,))[0]
    if old == VER:
        return 0
    n = 0
    for i in mdb.col("SELECT inst FROM wfin WHERE data IS NOT NULL"):
        r, f = inst._row(mdb.row("SELECT * FROM inst WHERE id=?", i)), load(i)
        if r and f:
            mdb.ex("UPDATE wfin SET ratios=?, at=CASE WHEN ? THEN 0 ELSE at END WHERE inst=?", _dump(ratios(r, f)), int(old < 5 and f.ccy in PAYLI), i)          # beşinci sürüme kadar yarım kâr saklanmıştı: tablo sırası gelince yeniden iner
            n += 1
    cache.write("wfin:ver", VER)
    return n


def multiples(r: dict, f: Fin) -> List[dict]:
    """Her mali yılın son günündeki fiyatla çarpanlar, eskiden yeniye: [{d, px, mcap, fk, pddd, ey, dy, fd_favok, fd_satis, fs, pfcf, fcfy}]. mcap fiyatın parasıyladır.
    Kaynak eski pay sayılarını sonraki bölünmelere göre düzeltir; fiyat da bölünmeye göre düzeltilmiş olduğu için ikisi çarpılabilir."""
    q = mdb.row("SELECT px,extra FROM quotes WHERE sym=?", r["sym"]) or {}
    px, n0, k0 = q.get("px"), f.last("n"), fx(f.ccy, r["ccy"])
    if not px or not n0 or not k0 or not f.years:
        return []
    cap = json.loads(q.get("extra") or "{}").get("mcap")
    a = cap / px / n0 if cap else 1.0                                  # hisse sertifikası birden çok payı temsil edebilir; oran bugünkü değerden
    h = bars.hist(r["sym"], f.years[0] - 200, fresh=False)
    at = bars.asof(h["d"], h["c"])
    from . import yurtdisi
    pay = yurtdisi.dividends(r["id"])
    pair = bars.rate(f.ccy, r["ccy"]) if f.ccy != r["ccy"] else None
    if pair:
        z = bars.hist(pair[0], f.years[0] - 200, fresh=False)
        kur, us = bars.asof(z["d"], z["c"]), pair[1]
    out = []
    for y in f.years:
        g = lambda k: f.A.get(k, {}).get(y)
        c, n = at(y), g("n")
        k = 1.0 if not pair else (kur(y) ** us if kur(y) else None)
        if not c or not n or not k:
            continue
        m = c * n * a / k                                              # tablo parasıyla
        ev = m + (g("netdebt") or 0) + (g("minor") or 0)
        x = {"d": y, "px": c, "mcap": m * k, "fk": div(m, _pos(g("net"))), "pddd": div(m, _pos(g("eq"))), "ey": div(g("net"), m, 100), "dy": 100 * dps(pay, y)[0] / c if pay and pay[0][0] <= y else None}
        if not f.bank() and not f.insurer():
            x.update(fd_favok=div(_pos(ev), _pos(g("ebitda"))), fd_satis=div(_pos(ev), _pos(g("rev"))), fs=div(m, _pos(g("rev"))), pfcf=div(m, _pos(g("fcf"))), fcfy=div(g("fcf"), m, 100))
        out.append(x)
    return out


# --- aynı şirketin öteki işlem yerleri ----------------------------------------------------------------------------------------------
def _same(r: dict, xs: Iterable[dict]) -> List[dict]:
    """Aynı şirket: önce ISIN, sonra ad ve sanayi kolu."""
    from . import yurtdisi
    k, xs = yurtdisi.firm(r["name"]), list(xs)
    q = [x for x in xs if r.get("isin") and x.get("isin") == r["isin"]]
    return q or [x for x in xs if yurtdisi.firm(x["name"]) == k and (x["meta"].get("ind") or "") == (r["meta"].get("ind") or "")]


def home(r: dict) -> Optional[dict]:
    """Aynı şirketin yurdundaki asıl hissesi (meta.home); dizin henüz yazmadıysa ISIN ve adla aranır. Kopya değilse None."""
    from . import yurtdisi
    m = r["meta"]
    if not m.get("dup"):
        return None
    if m.get("home") and inst.get(m["home"]):
        return inst.get(m["home"])
    w = (yurtdisi.firm(r["name"]).split() or [""])[0]
    xs = [inst._row(x) for x in mdb.rows("SELECT * FROM inst WHERE kind='INT' AND active=1 AND (isin!='' AND isin=? OR fold LIKE ?)", r.get("isin") or "-", f"%{w}%")] if w else []
    q = _same(r, [x for x in xs if x and not x["meta"].get("dup")])
    return max(q, key=lambda x: (x["meta"].get("ctry") == m.get("ctry"), x["meta"].get("sz") or 0, x["sym"]), default=None)


def copies(r: dict) -> List[dict]:
    """Bu hissenin başka borsalarda işlem gören kopyaları (Amsterdam'daki ASML için New York'taki)"""
    if r["meta"].get("dup"):
        return []
    xs = [x for x in map(inst._row, mdb.rows("SELECT * FROM inst WHERE kind IN ('US','INT') AND active=1 AND json_extract(meta,'$.dup')=1")) if x]
    q = [x for x in xs if x["meta"].get("home") == r["sym"]]
    return q or (_same(r, [x for x in xs if not x["meta"].get("home")]) if r["kind"] == "INT" else [])


# --- sanayi kolu --------------------------------------------------------------------------------------------------------------------
TUTAR = ("mcap", "mcap_s", "val", "val20", "ev", "nd")
EXTRA = (("mcap", "mcap"), ("dy", "dy"), ("roe", "roe"), ("nm", "margin"), ("gm", "gross"), ("de", "de"), ("fs", "psr"), ("ev", "ev"), ("eps", "eps"), ("beta", "beta"))


def doubt(x: Dict[str, Any]) -> bool:
    """Piyasa değeri şirketin kendi kârı ve F/K'sıyla çelişiyor mu? Kaynak, birden çok pay sınıfı olan şirkette bir sınıfın fiyatını ötekinin pay sayısıyla çarpabiliyor (Lindt: 5 kat)."""
    a, b, c = x.get("fs"), x.get("nm"), x.get("fk")
    return bool(a and b and c and a > 0 and b > 0 and c > 0 and not 0.4 < a / b * 100 / c < 2.5)


def form(ind: Optional[str]) -> str:
    """Sanayi kolunun tablo türü (metrics.CAT şablonu): bankada ve sigortada FAVÖK, net borç gibi ölçülerin anlamı yoktur."""
    return {"Banka": "UFRS", "Sigorta": "UFRS_K"}.get(ind or "", "XI_29")


@functools.lru_cache(maxsize=None)
def alien(ind: str) -> Tuple[str, ...]:
    """Sanayi kolunda anlamı olmayan ölçüler: bankada FD/FAVÖK, net borç. BIST bankasında da hesaplanmaz."""
    return tuple(k for k in metrics.CAT if not metrics.applies(k, form(ind)))


def recent(r: dict, px: Optional[float]) -> Dict[str, float]:
    """Dönem getirileri ve ortalamalara uzaklık, eldeki fiyat geçmişinden; tanımlar borsa fotoğrafınınkidir (market.technicals, advance). Ağ kullanmaz."""
    from . import yurtdisi
    t0 = tr.to_date(cal.today())
    h = bars.hist(r["sym"], tr.ymd(t0 - dt.timedelta(days=420)), adj="split", fresh=False)
    if len(h["d"]) < 30 or (t0 - tr.to_date(h["d"][-1])).days > 12:
        return {}
    ld = json.loads(mdb.val("SELECT extra FROM quotes WHERE sym=?", r["sym"]) or "{}").get("ld") or 0
    t = market.technicals(r["id"], yurtdisi._Grid(h["d"], {r["id"]: h["c"]}), nxt=ld if ld > h["d"][-1] else 0)              # type: ignore[arg-type, dict-item]
    k = px / t["c"] if px and t.get("c") else 1.0
    market.advance(t, t.pop("nx", None), k, k)
    return {a: t[a] for a in (*market.RETS, *(f"sma{n}" for n in market.SMAS)) if t.get(a) is not None}


def own(r: dict) -> Dict[str, Any]:
    """Hissenin borsa fotoğrafındaki satırı (yurtdisi.fresh), kendi parasıyla: tarayıcı ve listelerdeki sayıların aynısı. Fotoğrafta boş bırakılan alan burada da
    boştur; kaynağın çelişkili sayısı geri getirilmez. Fotoğrafta yer almayan kodda (fon, dizinden düşmüş hisse) kotasyonun ve tablonun kendi oranlarıyla."""
    from . import yurtdisi
    b = borsa.of(r)
    x: Dict[str, Any] = dict(yurtdisi.fresh(r) or {})
    if b and x and r["ccy"] != b.ccy:                                  # Londra'da dolarla yazılan hisse: fotoğraftaki tutarlar borsanın parasındadır
        k = fx(b.ccy, r["ccy"])
        x.update({a: x[a] * k if k else None for a in ("mcap", "mcap_s", "ev", "val", "val20") if x.get(a) is not None})
    q = mdb.row("SELECT px,extra FROM quotes WHERE sym=?", r["sym"]) or {}
    px = x.get("px") or q.get("px")
    if not x:
        e, z = json.loads(q.get("extra") or "{}"), json.loads(mdb.val("SELECT ratios FROM wfin WHERE inst=?", r["id"]) or "{}")
        d, c = (mdb.tuples("SELECT d,c FROM wser WHERE inst=?", r["id"]) or [(None, None)])[0]
        x.update({a: e[k] for a, k in EXTRA if e.get(k) is not None}, **({"fk": e["pe"]} if (e.get("pe") or 0) > 0 else {}))
        for a, v in yurtdisi.scaled(z, px, d, c).items():
            x.setdefault(a, v)
        if x.get("dy") is None and px:
            q = yurtdisi.dividends(r["id"])
            x["dy"] = dps(q, cal.today())[0] / px * 100 if q else None
    if x.get("y1") is None and not (b and any(not k for _, k in yurtdisi.breaks(b.id).get(r["id"], ()))):          # borsanın toplu fiyat geçmişi inmemiş ama hissenin kendisininki elde; bilinmeyen bölünmenin öncesiyle kıyaslanmaz
        x.update({a: v for a, v in recent(r, px).items() if x.get(a) is None})
    x.update(px=px, name=r["name"], sector=r["sector"], ind=r["meta"].get("ind"))
    return x


def kin(r: dict, wide: bool = True, me: Optional[dict] = None) -> Tuple[int, str, Dict[str, dict]]:
    """Aynı sanayi kolundaki şirketler, kendisi dahil: (gün, kolun adı, {tam sembol: alanlar}).
    wide: bütün dünyanın orta ve büyük şirketleri, tutarlar dolar; değilse kendi borsasının bütün şirketleri, borsanın parasıyla.
    Kolu bilinmeyen hissede sektörü kullanılır. Piyasa değeri kendi rakamlarıyla çelişen şirketin değeri "doubt" alanına alınır, sıralamaya girmez.
    me: hissenin kendi satırı, kendi parasıyla; verilmezse own(r)."""
    from . import yurtdisi
    b = borsa.of(r)
    if b is None:
        return 0, "", {}
    sec, ind = yurtdisi.gics(r["code"], r["sector"]) if r["kind"] == "EQ" else (r["sector"], r["meta"].get("ind") or "")
    key, ad = ("ind", ind) if ind else ("sector", sec or "")
    if wide:
        d, sn = yurtdisi.world()
    else:
        d, sn = yurtdisi.snap(b.id)
        sn = {r["sym"].partition(":")[0] + ":" + c: x for c, x in sn.items() if not x.get("dup")}
    out = {s: dict(x, mcap=None, mcap_s=None, doubt=x.get("mcap")) if s != r["sym"] and doubt(x) else x for s, x in sn.items() if ad and x.get(key) == ad}
    ana = home(r)
    if ana:
        out.pop(ana["sym"], None)
    out[r["sym"]] = dict(out.get(r["sym"]) or {}, **line(r, me, wide))
    for s in _twice(out, r["sym"]):                                    # aynı şirket kendine benzer sayılmasın: Hong Kong payının havuzunda Şanghay'daki durmaz
        del out[s]
    return d, ad, out


def line(r: dict, me: Optional[dict] = None, usd: bool = True) -> Dict[str, Any]:
    """Tek hissenin kıyas satırı; usd: tutarlar dolara çevrilir. me: kendi parasıyla hazır satır, verilmezse own(r)."""
    from . import yurtdisi
    b = borsa.of(r)
    sec, ind = yurtdisi.gics(r["code"], r["sector"]) if r["kind"] == "EQ" else (r["sector"], r["meta"].get("ind") or "")
    x = {a: v for a, v in (me or own(r)).items() if v is not None}
    x.update(sector=sec, ind=ind, name=r["name"], ccy=r["ccy"], m=b.id if b else "", ctry=b.country if b else "")
    if usd:
        k = fx(r["ccy"], "USD")
        for a in TUTAR:
            if x.get(a) is not None:
                x[a] = x[a] * k if k else None
    return x


def _twice(pool: Dict[str, dict], keep: str) -> List[str]:
    """Aynı şirketin listedeki öteki kâğıtları (Şanghay ve Hong Kong payı, tercihli pay): en çok işlem gören kalır.
    Yalnız ad yetmez: Merck KGaA ile Merck & Co., Siemens ile Hindistan'daki Siemens ayrı şirkettir; onların değeri birbirine yakın değildir.
    Değeri tutmayanda şirketin ülkesine ve boyuna bakılır: kaynak Toronto'daki Exxon sertifikasına ve Şanghay ile Hong Kong payına ayrı değer yazabiliyor."""
    from . import yurtdisi
    yurt = lambda s: ((inst.get(s) or {}).get("meta") or {}).get("ctry")
    bir = lambda s, o: bool(pool[s].get("sz") and pool[s]["sz"] == pool[o].get("sz") and yurt(s) and yurt(s) == yurt(o))
    seen: Dict[str, List[str]] = {}
    out = []
    for s in sorted(pool, key=lambda s: (s != keep, -(pool[s].get("val") or 0), -(pool[s].get("val20") or 0), s)):          # günün hacmi önce: kaynak ortalama hacmi şirketin öteki kâğıdından alabiliyor
        x = pool[s]
        q = seen.setdefault(" ".join(w for w in yurtdisi.firm(str(x["name"])).split() if w != "and"), [])          # Şanghay'da "&", Hong Kong'da "and" ile yazılan banka
        cap = x.get("mcap") or x.get("doubt")
        if any(y.get("m") == x.get("m") or not cap or not y.get("mcap") or 1 / 3 < cap / y["mcap"] < 3 or bir(s, o) for o in q for y in [pool[o]]):
            out.append(s)
        else:
            q.append(s)
    return out


def near(pool: Dict[str, dict], sym: str, n: int = 24, k: str = "") -> List[str]:
    """Piyasa değeri en yakın n şirket, büyükten küçüğe. Kendi değeri bilinmiyorsa kolun en büyükleri. k verilirse (ebitdam, roe) o ölçü de hesaba katılır: 10 puanlık fark, değerin on katı olması kadar uzaktır.
    Sanayi kolu geniştir: rafineri ile petrol üreticisi aynı koldadır, onları marjları ayırır."""
    m, v = pool[sym].get("mcap") or 0, pool[sym].get(k) if k else None
    q = [s for s, x in pool.items() if s != sym and x.get("mcap") and x.get("mcap_s", 1) is not None]
    if not m:                                                         # değeri bilinmeyen şirketin yakını olmaz: kolun büyükleri
        q.sort(key=lambda s: -pool[s]["mcap"])
    elif v is None:
        q.sort(key=lambda s: abs(pool[s]["mcap"] - m))
    else:
        q.sort(key=lambda s: abs(math.log10(pool[s]["mcap"] / m)) + (99 if pool[s].get(k) is None else abs(pool[s][k] - v) / 10))
    return sorted(q[:n], key=lambda s: -pool[s]["mcap"])


# BIST şirketinin büyümesi enflasyondan arındırılmış, getirisi TL ve temettü dahildir; yabancıların nominal ve temettüsüz değerleriyle aynı sıraya konmaz
YERLI = tuple(k for k in metrics.CAT if metrics.CAT[k][1] == "Büyüme") + tuple(market.SCORE["s_momentum"][1])


def quorum(n: int) -> int:
    """Bir ölçünün kolu temsil etmesi için değeri bilinmesi gereken şirket sayısı: en az beş ve kolun onda biri. İlk inen birkaç tablo bütün kol sayılmasın."""
    return max(sirket.LEAST, -(-n // 10))


def med(pool: Dict[str, dict], k: str, least: int = 0) -> Optional[float]:
    """Kolun medyanı, şirketin kendisi dahil; değeri bilinen şirket azsa (quorum) boş. Temettü verimi yalnız ödeyenler arasında kıyaslanır (_ready)."""
    v = [x[k] for x in pool.values() if x.get(k) is not None and (x[k] or k != "dy")]
    return stats.median(v) if len(v) >= (least or quorum(len(pool))) else None


def _ready(pool: Dict[str, dict], t: str, ks: Optional[Iterable[str]] = None) -> Dict[str, dict]:
    """Havuzun puana girebilecek alanları. t: tablo türü; ks verilirse yalnız o alanlar. Ödemeyen şirkette verim puana girmez: sıfır olduğu yalnız ödeme listesi
    inmiş hissede bilinir, puan da ekranı açılmış diye değişmemeli."""
    drop, ok = set(market.SCORE) | {"score"}, set(ks) if ks else None
    ok_ = lambda s, k, v: (v or k != "dy") and k not in drop and (ok is None or k in ok) and not (s.startswith("EQ:") and k in YERLI) and (k not in metrics.CAT or metrics.applies(k, t))
    return {s: dict({k: v for k, v in x.items() if ok_(s, k, v)}, grp=t) for s, x in pool.items()}


def _prune(P: Dict[str, dict]) -> Dict[str, int]:
    """Yeterince şirkette bilinmeyen ölçü kıyasa girmez (quorum). Dönen: ölçüyü bilen şirket sayıları."""
    need, N = quorum(len(P)), {}
    for k in set(metrics.CAT) | {k for _, ks in market.SCORE.values() for k in ks}:
        N[k] = sum(1 for y in P.values() if y.get(k) is not None)
        if N[k] < need:
            for y in P.values():
                y.pop(k, None)
    return N


_board: Optional[tuple] = None


def board(m: str = "") -> Dict[str, dict]:
    """Orta ve büyük şirketlerin karne puanları, her biri dünyada kendi sanayi kolunda: {tam sembol: {score, s_deger…, i (koldaki sırası), n (koldaki puanlı şirket)}}. Sayılar hissenin kendi SKOR ekranındakidir.
    m: yalnız o borsa. Dünya evreninde şirketin öteki kâğıdı duruyorsa (Hong Kong payının yerine Şanghay'daki) bu kâğıt onun yerine konup puanlanır."""
    global _board
    from . import yurtdisi
    W = yurtdisi.world()[1]
    if _board is None or _board[0] is not W:
        g: Dict[str, Dict[str, dict]] = {}
        for s, x in W.items():
            if x.get("ind"):
                g.setdefault(str(x["ind"]), {})[s] = dict(x, mcap=None, doubt=x.get("mcap")) if doubt(x) else x
        ks = {k for _, q in market.SCORE.values() for k in q} | {"ey"}
        P, names, pts = {}, {}, {}
        for ind, pool in g.items():
            for s in _twice(pool, ""):
                del pool[s]
            P[ind], names[ind] = _ready(pool, form(ind), ks), {}
            for s, x in pool.items():
                names[ind].setdefault(yurtdisi.firm(str(x["name"])).split(" ")[0], {})[s] = {k: x.get(k) for k in ("name", "m", "mcap", "doubt", "val", "val20")}
            _prune(P[ind])
            market._scores(P[ind])
            v = sorted(-x["score"] for x in P[ind].values() if x.get("score") is not None)
            pts.update({s: dict({k: x[k] for k in ("score", *market.SCORE) if x.get(k) is not None}, m=pool[s].get("m"), **({"i": bisect_left(v, -x["score"]) + 1, "n": len(v)} if x.get("score") is not None else {})) for s, x in P[ind].items()})
        _board = (W, P, names, pts, {})
    _, P, names, pts, more = _board
    if not m:
        return pts
    d, sn = yurtdisi.snap(m)
    if m not in more or more[m][0] is not sn:
        k, pre, add = fx(borsa.need(m).ccy, "USD"), "US:" if m == "US" else "INT:", {}
        ev = dict(mdb.tuples("SELECT sym,json_extract(meta,'$.home') FROM inst WHERE kind='US' AND active=1 AND json_extract(meta,'$.home') IS NOT NULL")) if m == "US" else {}
        for c, x in sn.items():
            s, ind = pre + c, str(x.get("ind") or "")
            if s in pts or (x.get("sz") or 0) < 4 or ind not in P:
                continue
            y = dict(x, m=m, **{a: x[a] * k if k else None for a in ("mcap", "val", "val20") if x.get(a) is not None})
            gone = _twice(dict(names[ind].get(yurtdisi.firm(str(x["name"])).split(" ")[0]) or {}, **{s: y}), s)
            gone += [ev[s]] if s in ev else []
            Q = {o: z for o, z in P[ind].items() if o not in gone}
            known = {a for z in Q.values() for a in z}
            Q[s] = {a: v for a, v in _ready({s: y}, form(ind))[s].items() if a in known}
            add[s] = _own_points(Q, s)
        more[m] = (sn, add)
    return dict({s: x for s, x in pts.items() if x["m"] == m}, **more[m][1])


def _own_points(P: Dict[str, dict], s: str) -> Dict[str, Any]:
    """Tek şirketin puanları; hesap market._scores'unkidir."""
    out: Dict[str, Any] = {}
    for sid, (_, ks) in market.SCORE.items():
        v = [p for p in (sirket.standing(P, list(P), s, k) for k in ks) if p is not None]
        if len(v) >= max(2, len(ks) // 2):
            out[sid] = sum(v) / len(v)
    if len(out) >= 4:
        out["score"] = sum(out.values()) / len(out)
        out["i"], out["n"] = sirket.rank(dict(P, **{s: dict(P[s], score=out["score"])}), P, s, "score")
    return out


def scores(pool: Dict[str, dict], sym: str) -> Tuple[Dict[str, dict], List[dict]]:
    """Sanayi kolunda puan: başlıklar, ölçüler ve yüzdelik yöntemi BIST karnesiyle aynıdır (market.SCORE); tek fark yalnız aynı koldaki şirketlerle kıyaslanmasıdır.
    Yeterince şirkette bilinmeyen ölçü kıyasa girmez (quorum). Dönen: (puanlı satırlar, başlıklar [{id, name, score, med, rows: [{k, v, p, med, n, why}]}])."""
    t = form(pool[sym].get("ind"))
    P = _ready(pool, t)
    me, need = dict(P[sym]), quorum(len(P))
    N = _prune(P)
    market._scores(P)
    x, out = P[sym], []
    for sid, (name, ks) in market.SCORE.items():
        rows = []
        for k in ks:
            if k in metrics.CAT and not metrics.applies(k, t):
                continue
            v = me.get(k)
            zarar = k in ("fk", "cfon") and (me.get("ey") or 0) < 0
            if k == "dy" and pool[sym].get(k) == 0:
                v, why = 0.0, "Son bir yılda temettü ödemedi; verim yalnız ödeyen şirketler arasında sıralanır, puana girmez"
            else:
                why = "" if v is not None and N[k] >= need else f"Koldaki {len(P)} şirketten {N[k]} tanesinde biliniyor; kıyas için {need} gerekir" if v is not None else sirket.missing(me, k) if zarar or k in ("m3", "m6", "y1", "sma200", "hi52") else "Temettü ödemiyor ya da kaynakta kaydı yok" if k == "dy" else "Kaynağın tablosunda bu ölçünün kalemleri yok ya da değer anlamsız"
            rows.append({"k": k, "v": v, "p": sirket.standing(P, list(P), sym, k), "med": med(P, k), "n": N[k], "why": why})
        out.append({"id": sid, "name": name, "score": x.get(sid), "med": med(P, sid), "rows": rows})
    return P, out


# --- temettü ------------------------------------------------------------------------------------------------------------------------
def last_year(ev: Sequence[Tuple[int, float]], d: int) -> Tuple[float, int]:
    """Son bir yılın temettüsü ve ödeme sayısı. ev: (gün sırası, tutar). Yabancıda ödeme çoğunlukla üç ayda birdir ve günü yıldan yıla birkaç gün kayar:
    geçen yılki ödeme, bu yılki karşılığı gelene dek (en çok 21 gün gecikmeyle) sayılır; yoksa verim o birkaç gün boyunca dörtte bir düşük görünür."""
    w = [(t, g) for t, g in ev if d - 386 < t <= d]
    if sum(1 for t, _ in w if t > d - 365) > 13:                                 # haftalık ödeyen fon: karşılık aramak gereksiz
        w = [x for x in w if x[0] > d - 365]
    else:
        w = [(t, g) for t, g in w if not any(344 <= u - t <= 386 for u, _ in w)]
    return sum(g for _, g in w), len(w)


def dps(pays: Sequence[Tuple[int, float]], d: int) -> Tuple[float, int]:
    """(son bir yılın hisse başına brüt temettüsü, ödeme sayısı). pays: [(gün, tutar)]"""
    return last_year([(tr.to_date(t).toordinal(), g) for t, g in pays], tr.to_date(d).toordinal())


def yields(days: Sequence[int], closes: Sequence[Optional[float]], pays: Sequence[Tuple[int, float]]) -> List[Optional[float]]:
    """Her gün için son bir yılın temettüsü ÷ o günkü fiyat, %."""
    ev = [(tr.to_date(t).toordinal(), g) for t, g in pays]
    return [100 * last_year(ev, tr.to_date(d).toordinal())[0] / c if c else None for d, c in zip(days, closes)]


def payout(f: Fin) -> Dict[int, Tuple[float, Optional[float], Optional[float]]]:
    """Mali yıl sonu → (ödenen toplam temettü, net kâr, dağıtım oranı %). Nakit akım tablosundan; zararda oran boştur."""
    out = {}
    for y in f.years:
        p, n = f.A.get("divp", {}).get(y), f.A.get("net", {}).get(y)
        if p is not None:
            out[y] = (abs(p), n, div(abs(p), _pos(n), 100))
    return out

"""Keşif kartları: programın kendi hesaplarından günde üç sonuç. Ana ekranın "Başka yerde kolay bulamayacağın" bölümü.

Kart, açtığı ekran arka planda çalıştırılıp oradaki kutulardan ve tablolardan okunarak kurulur: karttaki sayı ekrandaki sayının kendisidir. Ekran o sayıyı vermiyorsa
(verisi yok, kutunun adı değişmiş) kart kurulmaz ve hiç görünmez. Türler günden güne döner; aynı tür yeniden geldiğinde kuralı ya da şirketi değişmiştir.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional

from .. import dil
from ..core import cache, cal, tr
from ..core.log import log
from ..model import borsa, bugun, haberad, inst, kiyas, market, yurtdisi
from .strateji import READY

SURUM = 1
KART = 3
AZ_HISSE = 60                    # bundan az hissesi olan borsanın F/K medyanı kıyaslanmaz
SINAMA = 8                       # kural en az bu kadar yıllık geçmişte sınanır
BEKLE = 240.0                    # bir ekranın arka plan hesabı en çok bu kadar beklenir, sn


# --- ekrandan okuma ------------------------------------------------------------------------------------------------------------
class Ekran:
    """Çalıştırılmış bir ekranın kutuları, tabloları ve denetimleri."""

    def __init__(self, kod: str, **p: str):
        from . import run
        son = time.time() + BEKLE
        while True:
            self.x = run(kod, {k: str(v) for k, v in p.items()})
            if time.time() > son or not (self.x.get("wait") or "Hesaplan" in str((self.x.get("error") or {}).get("msg")) or any("taranıyor" in str(b.get("text")) for b in self._gez(self.x.get("blocks")))):
                break
            time.sleep(1.5)

    @classmethod
    def _gez(cls, bs) -> Iterator[dict]:
        for b in bs or []:
            if b.get("t") in ("row", "stack"):
                yield from cls._gez(b["blocks"])
            else:
                yield b

    def kutu(self, ad: Any) -> Optional[dict]:
        """Adı bu desenle başlayan ilk kutu ya da satır; değeri boşsa None."""
        for b in self._gez(self.x.get("blocks")):
            for q in b.get("items") or [] if b.get("t") in ("tiles", "kv") else []:
                if re.match(ad, str(q.get("k"))) and q.get("v") is not None:
                    return q
        return None

    def tablo(self, ad: Any) -> List[Dict[str, Any]]:
        """Başlığı bu desenle başlayan tablonun satırları, sütun adıyla."""
        for b in self._gez(self.x.get("blocks")):
            if b.get("t") == "table" and re.match(ad, str(b.get("title") or "")):
                return [{str(c["label"]): _v(r.get(c["id"])) for c in b["cols"]} for r in b["rows"]]
        return []

    def metin(self, soz: Any) -> str:
        """İçinde bu desen geçen ilk not."""
        return next((str(b.get("text")) for b in self._gez(self.x.get("blocks")) if re.search(soz, str(b.get("text") or ""))), "")

    def denetim(self, ad: str) -> Any:
        return next((c.get("value") for c in self.x.get("controls") or [] if c["id"] == ad), None)


def _v(x: Any) -> Any:
    return x["v"] if isinstance(x, dict) and "v" in x else x.get("t") if isinstance(x, dict) else x


def _sayi(s: Any) -> Optional[float]:
    """'al-tut −%33,9' → −33,9"""
    m = re.search(r"([−-]?)%?([\d.]+(?:,\d+)?)", str(s or "").replace("−%", "−"))
    return float(m[2].replace(".", "").replace(",", ".")) * (-1 if m[1] else 1) if m else None


def _kart(soru: str, v: str, s: str, cmd: str, c: str = "") -> dict:
    return {"title": soru, "v": v, "s": s, "cmd": cmd, "c": c}


# --- kartlar: (borsa, kaçıncı gün) → kart ---------------------------------------------------------------------------------------
KURAL = [r for r in READY if r.code not in ("al-tut", "gore", "hacim")]          # endeksin kendisinde sınanabilen kurallar


def _kural(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Herkesin bildiği bir alım satım kuralı, ülkenin ana endeksinde al-tut'u geçti mi?"""
    if not b.idx:
        return None
    r, ad = KURAL[n % len(KURAL)], kiyas.short(b.idx)
    x = Ekran("BTST", s=b.idx, a=r.code)
    y, d = x.kutu("Yıllık"), x.kutu("En sert düşüş")
    al, dd = _sayi(y and y["s"]), _sayi(d and d["s"])
    note = x.metin(re.compile("kural yılda"))
    m, g = re.search(r"(\d{4}) – ", note), re.search(r"(\d+) güvenilirlik sınamasından (\d+)", note)
    if not y or not d or al is None or dd is None or not m or cal.date().year - int(m[1]) < SINAMA:
        return None
    s = [f"{ad}, {m[1]} yılından beri: kural yılda {tr.pct(y['v'], 1)}, alıp hiç satmayan {tr.pct(al, 1)} kazandı."]
    if d["v"] - dd > 10:
        s.append(f"En sert düşüşü {tr.pct(dd, 1)} yerine {tr.pct(d['v'], 1)} oldu.")
    if g:
        s.append(f"Güvenilirlik sınaması: {g[1]} içinde {g[2]} geçti.")
    return _kart(f"Ünlü kural işe yarıyor mu? {r.name}", "Evet, bekleyeni geçti" if y["v"] > al else "Hayır, bekleyen kazandı", " ".join(s), f"{b.idx} BTST {r.code}")


MALI = frozenset(["Finans", "Gayrimenkul", "Bankacılık", "Sigorta", "Holding ve yatırım", "Finansal kiralama ve faktoring", "Diğer mali", "Aracı kurum", "Menkul kıymet YO", "Gayrimenkul YO", "Spor"])          # satış büyümesiyle değerlenmeyenler


def _bekle(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Büyük bir şirketin bugünkü fiyatını haklı çıkaracak satış büyümesi."""
    if b.id == "TR":
        sn, pre = market.snap()[1], "EQ:"
    else:
        sn, pre = yurtdisi.snap(b.id)[1], "US:" if b.id == "US" else "INT:"
    ks = [k for k, x in sorted(sn.items(), key=lambda t: -(t[1].get("mcap") or 0)) if not x.get("dup") and not x.get("pay") and x.get("sector") not in MALI][:12]
    for i in range(3 if ks else 0):                       # değerlemesi çıkmayan şirketin yerine sıradaki
        k = ks[(n + i) % len(ks)]
        x = Ekran("DCF", s=pre + k, t="model")
        y, g = x.kutu("Fiyatın ima ettiği büyüme"), x.denetim("g1")
        if not y or g is None or not 0 < y["v"] < 40:          # daha yükseği kârın geçici olarak dibe indiği yıldan gelir
            continue
        ad = dil.Ham(haberad.kisa((inst.get(pre + k) or {}).get("name") or k))
        reel = "reel" in str(y["s"])
        s = f"{ad} satışlarını 5 yıl boyunca yılda bu kadar artırırsa bugünkü fiyat haklı çıkar. Bizim varsayımımız yılda {tr.pct(g, 1)}."
        return _kart(f"Bu fiyat ne bekliyor? {ad}", f"Enflasyonun üstünde yılda {tr.pct(y['v'], 1)} büyüme" if reel else f"Yılda {tr.pct(y['v'], 1)} büyüme", s, f"{pre + k} DCF")
    return None


def _stres(b: borsa.Borsa, n: int) -> Optional[dict]:
    """2020 salgını yeniden yaşansa: eşit bölünmüş hisse, altın ve dolar. Stres testi TL ile hesaplar, bu yüzden yalnız Türkiye'de."""
    if b.id != "TR":
        return None
    xs = "XU100,GRAMALTIN,USDTRY"
    r = next((r for r in Ekran("STRS", syms=xs).tablo(re.compile("Liste: geçmiş dönemler")) if "2020" in str(r.get("Dönem"))), None)
    if not r or r.get("Liste") is None or r.get("XU100") is None:
        return None
    return _kart("2020 çöküşü yeniden yaşansa? Üçte bir hisse, altın, dolar", tr.pct(r["Liste"], 1, True), f"{r['Günler']} arasında BIST 100 {tr.pct(r['XU100'], 1, True)} iken üçe bölünmüş portföy bu kadar değişirdi.", f"STRS syms={xs}", _ton(r["Liste"]))


def _alim(b: borsa.Borsa, n: int) -> Optional[dict]:
    """On yıl nakitte bekleyen paranın bugünkü alım gücü."""
    if b.id not in ("TR", "US"):
        return None
    e = "TRY" if b.id == "TR" else "USD"
    x = Ekran("REEL", e=e)
    y, en = x.kutu(re.compile("10 yıl önceki 100")), x.kutu(re.compile("10 yılda en iyi"))
    if not y or not en:
        return None
    p, w = "TL" if e == "TRY" else "dolar", str(en["s"])
    return _kart(f"10 yıl önceki 100 {p} bugün ne eder?", f"{tr.fmt(y['v'], 2)} {p}", f"Yastık altında bekleyen paranın alım gücü bu kaldı. Aynı on yılda enflasyonu en çok yenen: {en['v']}, {w}.", "REEL" if e == "TRY" else "REEL e=USD")


def _ucuz(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Toplam F/K'sı kendi geçmişine göre en düşük BIST sektörü."""
    if b.id != "TR":
        return None
    en = None
    for s in market.sectors():
        if s["n"] < 5 or s["sector"] in ("Diğer", "") or not s["mcap"]:
            continue
        y = Ekran("SEKT", sec=s["sector"], m="TR").kutu("Toplam F/K")
        p = _sayi(y and y["s"])
        if y and p is not None and (en is None or (p, y["v"]) < (en[0], en[1])):
            en = p, y["v"], s["sector"]
    if not en or en[0] > 40:
        return None
    return _kart("Kendi geçmişine göre en ucuz sektör", en[2], f"Sektörün toplam F/K'sı {tr.fmt(en[1], 1)}: kendi geçmişinin %{tr.fmt(en[0], 0)} diliminde. Ucuz kalmasının bir nedeni olabilir; kâr çizgisi aynı ekranda.", f"SEKT {en[2]}")


EGRI = {"US": "US", "DE": "DE", "GB": "UK", "JP": "JP", "TR": "TR"}


def _egri(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Uzun vadeli faiz kısa vadeliden ne kadar yüksek ve bu ne demek. Kendi eğrisi olmayan ülkede avro bölgesinde Almanya, ötekilerde ABD."""
    u = EGRI.get(b.id) or ("DE" if b.ccy == "EUR" else "US")
    x = Ekran("GC", u=u)
    y = x.kutu(re.compile("(10y|8 yıl) − 2"))
    if not y:
        return None
    v, p, ad = y["v"], _sayi(str(y["s"]).partition("yılın")[2]) if "dilim" in str(y["s"]) else None, x.x.get("sub")
    uzun, bp, yil = "10" if str(y["k"]).startswith("10") else "8", tr.fmt(abs(v), 0), str(y["s"]).partition(" ")[0]
    s = [f"{ad}: {uzun} yıllık faiz 2 yıllıktan {bp} baz puan düşük." if v < 0 else f"{ad}: {uzun} yıllık faiz 2 yıllıktan {bp} baz puan yüksek."]
    if p is not None:
        s.append(f"Bu fark son {yil} yılın %{tr.fmt(p, 0)} diliminde.")
    s.append("Piyasa faizin ineceğini bekliyor." if v < 0 else "Piyasa belirgin bir faiz değişimi beklemiyor." if v < 50 else "Uzun süre beklemenin karşılığı yüksek.")
    return _kart("Getiri eğrisi ne diyor?", "Ters: faizde iniş bekleniyor" if v < 0 else "Yatık: büyük değişim beklenmiyor" if v < 50 else "Dik: uzun vade çok ödüyor", " ".join(s), f"GC u={u}")


def _sinyal(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Geçmişte endeksi en belirgin geçen teknik sinyal ve şu an kaç hissede olduğu. Sinyallerin karnesi yalnız BIST'te hesaplanıyor."""
    if b.id != "TR":
        return None
    xs = [r for r in Ekran("SINY", m="TR", u="XU100", g="20").tablo("Sinyal karnesi") if r.get("t, 20 gün") is not None and r.get("20 gün") is not None and (r.get("Örnek") or 0) >= 30 and r.get("Şimdi")]
    if not xs:
        return None
    r = max(xs, key=lambda r: abs(r["t, 20 gün"]))
    k, guc = r["20 gün"], abs(r["t, 20 gün"]) >= 3
    ad = str(r["Sinyal"]).lstrip("▲▼ ")
    s = f"Son yıllarda BIST 100 hisselerinde {tr.fmt(r['Örnek'], 0)} kez oldu; 20 gün sonra hisse endeksin ortalama {tr.fmt(abs(k), 1)} puan üstündeydi." if k > 0 else f"Son yıllarda BIST 100 hisselerinde {tr.fmt(r['Örnek'], 0)} kez oldu; 20 gün sonra hisse endeksin ortalama {tr.fmt(abs(k), 1)} puan altındaydı."
    return _kart("Bu ayın en belirgin teknik sinyali", ad, " ".join([s, "Rastlantıyla açıklanması zor." if guc else "Fark rastlantı olabilir."]), "SINY g=20")


def _cift(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Aynı sektörde fiyatları birbirinden en çok ayrılan çift; aynı eleğin geçen yıl ne kazandırdığıyla birlikte."""
    if b.id != "TR":
        return None
    x = Ekran("SPRD")
    xs, y = [r for r in x.tablo("Makası açılmış çiftler") if r.get("z") is not None], x.kutu("Geçen yılın eleği")
    if not xs or not y:
        return None
    r = max(xs, key=lambda r: abs(r["z"]))
    p, _, u = str(r["Görece pahalı → ucuz"]).partition(" → ")
    k = re.search(r"\d+", str(y["s"]))
    if not u or not k:
        return None
    s = f"{p}, {u} hissesine göre olağandan pahalı: makas {tr.fmt(abs(r['z']), 1)}σ açık. Bir yıl önce aynı elekten geçen {k[0]} çift, sonraki bir yılda ortalama {tr.pct(y['v'], 1, True)} getirdi."
    return _kart(f"Aynı sektörde makası en açık çift: {r['Sektör']}", dil.Ham(f"{p} ↔ {u}"), s, f"{p} SPRD {u}")


def _mevsim(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Yaklaşan (ayın ilk yirmi gününde içinde bulunulan) ayın endeksteki geçmişi ve bunun rastlantıdan ayrılıp ayrılmadığı."""
    if not b.idx:
        return None
    t = cal.date()
    ay = tr.AYLAR[(t.month if t.day > 20 else t.month - 1) % 12]
    x = Ekran("SEAG", s=b.idx)
    r = next((r for r in x.tablo("Aylar") if r.get("Ay") == ay), None)
    if not r or (r.get("Örnek") or 0) < 10 or r.get("Ortalama") is None or r.get("Artı oranı") is None:
        return None
    ad, k = kiyas.short(b.idx), round(r["Örnek"] * r["Artı oranı"] / 100)
    sans = "Rastlantı" in str(r.get("Sonuç"))
    s = [f"{ad} son {r['Örnek']} yılda bu ay ortalama {tr.pct(r['Ortalama'], 1, True)} değişti.", "Öteki aylardan farkı rastlantı olabilir." if sans else "Öteki aylardan farkı rastlantıyla zor açıklanır."]
    return _kart(f"{ay} ayı borsaya iyi gelir mi?", f"{r['Örnek']} yılın {tr.suf(str(k), 'nde')} yükseldi", " ".join(s), f"{b.idx} SEAG")


def _dunya(b: borsa.Borsa, n: int) -> Optional[dict]:
    """Ülkenin borsası dünyanın öteki borsaları arasında ne kadar pahalı."""
    xs = [r for r in Ekran("BORS").tablo("Borsalar") if r.get("F/K") and (r.get("Hisse") or 0) >= AZ_HISSE]
    xs.sort(key=lambda r: r["F/K"])
    ad = lambda r: str(r["Borsa"]).lstrip("★ ")
    i = next((i for i, r in enumerate(xs) if ad(r) == b.country), None)
    if i is None or len(xs) < 20:
        return None
    s = f"Ortadaki şirketin fiyatı bir yıllık kârının {tr.fmt(xs[i]['F/K'], 1)} katı. En ucuz {ad(xs[0])} ({tr.fmt(xs[0]['F/K'], 1)}), en pahalı {ad(xs[-1])} ({tr.fmt(xs[-1]['F/K'], 1)})."
    return _kart(f"{b.country} borsası dünyaya göre pahalı mı?", f"{len(xs)} borsada en ucuz {i + 1}. sırada" if i < len(xs) / 2 else f"{len(xs)} borsada en pahalı {len(xs) - i}. sırada", s, "BORS")


def _ton(v: float) -> str:
    return "up" if v > 0 else "down" if v < 0 else ""


class Tur(NamedTuple):
    ad: str
    fn: Callable[[borsa.Borsa, int], Optional[dict]]


TUR = [Tur("kural", _kural), Tur("bekle", _bekle), Tur("mevsim", _mevsim), Tur("stres", _stres), Tur("dunya", _dunya), Tur("alim", _alim), Tur("ucuz", _ucuz), Tur("egri", _egri), Tur("sinyal", _sinyal), Tur("cift", _cift)]


# --- günün üçü -------------------------------------------------------------------------------------------------------------------
def _sira(n: int) -> List[Tur]:
    """n. günün deneme sırası: her gün KART tür ilerler, kurulamayan kartın yerine sıradaki geçer."""
    i = n * KART % len(TUR)
    return TUR[i:] + TUR[:i]


def uret(b: borsa.Borsa, n: int = 0) -> List[dict]:
    """Günün kartları; n verilmezse bugünün."""
    n, out = n or cal.date().toordinal(), []
    for t in _sira(n):
        try:
            k = t.fn(b, n)
        except Exception:                                    # bir ekranın hatası ötekileri düşürmesin
            log.exception("Keşif kartı kurulamadı: %s %s", b.id, t.ad)
            k = None
        if k:
            out.append(dict(k, id=t.ad))
        if len(out) == KART:
            break
    return out


def damga(b: borsa.Borsa) -> str:
    return f"{SURUM}.{cal.today()}.{bugun.damga(b)}"


def oku(b: borsa.Borsa) -> List[dict]:
    """Hazır kartlar. Yenisi arkada hesaplanırken öncekiler görünür; hiç yoksa boş."""
    k = "kesif:" + b.id
    v = cache.keep(k, damga(b), lambda: uret(b), src="Hesaplandı", wait=0)
    if v is None:
        x = cache.read(k)
        v = x[0] if x else None
    return v or []


def hazirla(ctx, b: borsa.Borsa) -> int:
    """Arka plan işi: kullanıcının borsasının kartları, günde bir ve kapanıştan sonra."""
    k, d = "kesif:" + b.id, damga(b)
    if (cache.read(k) or (0, 0, ""))[2] == d or ctx.stopping:
        return 0
    xs = uret(b)
    cache.write(k, xs, "Hesaplandı", d)
    return len(xs)

"""Kaynak seçimi: ilk açılıştaki "Veriler nereden gelsin?" adımı ve AYAR'daki liste aynı satırları kullanır. Çizen web/js/ui/kaynaksec.js; kütük config/kaynaklar.csv."""
from __future__ import annotations

from typing import List, Optional

from ..core import bus, health, kaynak, settings
from ..core.errors import UserError
from ..core.jobs import scheduler
from . import action
from . import ui as U


def satirlar() -> List[dict]:
    """Kütükteki her kaynak: ne verir, koşulu ne diyor, bu pakette bağlantısı var mı, kapanırsa yerini ne tutar."""
    yedek = lambda k: ", ".join(dict.fromkeys(v[2] for x, v in health.SOURCES.items() if x.split(".")[0] == k and v[2]))
    ks, v = kaynak.hepsi(), []
    for g, ad, ne in health.groups():
        k = ks.get(g)
        v.append({"k": g, "n": ad, "ne": ne, "y": yedek(g), "renk": k.renk if k else kaynak.SARI, "oz": k.ozet if k else "", "url": k.kosul if k else "", "gun": k.gun if k else None, "acik": k.acik if k else True, "yok": not kaynak.var(g)})
    return v


def kart() -> Optional[dict]:
    """Seçim yapılana kadar ana ekranın başında durur. Kaydı olan eski kullanıcıya sorulmaz."""
    if not kaynak.sor():
        return None
    return U.custom("kaynaksec", {"kaynak": satirlar(), "yeni": kaynak.bekler(), "sec": not settings.get("sec_ad"), "kapali": [k for k in kaynak.hepsi() if kaynak.kapali(k)]})


FIYAT = ("cnbc", "yahoo")              # ABD ve dünya hisselerinin fiyatı yalnız bu ikisinden gelir


def fiyat_siteleri() -> List[dict]:
    """Fiyat penceresinin (web/js/ui/fiyat.js) saydığı siteler ve koşul sayfaları"""
    ks = kaynak.hepsi()
    return [{"k": x["k"], "n": x["n"], "url": x["url"]} for x in satirlar() if x["k"] in FIYAT + ("nasdaq",) and x["k"] in ks and not x["yok"]]


def fiyat_yok() -> Optional[dict]:
    """Fiyat kaynaklarının ikisi de kapalıyken hisse ekranları boştur; nedeni ve açılacağı yer söylenir."""
    if kaynak.sor() or not all(kaynak.kapali(k) for k in FIYAT):
        return None
    return U.note("ABD ve dünya hisse fiyatları kapalı, bu yüzden hisse ekranlarının çoğu boş. `AYAR veri kaynakları|Fiyatları aç`", "warn")


@action("kaynaksec")
def sec(b):
    """kapat: kapalı kalacak kaynakların kodları. Seçim saklanır, bekleyen işler hemen başlar."""
    if not isinstance(b.get("kapat"), list):
        raise UserError("Kaynak seçimi okunamadı")
    ilk, ad = kaynak.bekler(), str(b.get("sec_ad") or "").strip()
    if ad:
        from ._sec import adres
        adres(ad)
    kaynak.onayla([str(k) for k in b["kapat"]])
    bus.publish("user", {"action": "settings"})
    scheduler.wake.set()
    return {"ilk": ilk}

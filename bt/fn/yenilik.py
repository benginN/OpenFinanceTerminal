"""YENI: son sürümde ne eklendi. Her satır bir soru ve onu yanıtlayan komuttur; komutu olmayan (daha eklenmemiş) ekranın satırı görünmez."""
from __future__ import annotations

from typing import Dict, List, Tuple

from ..core import settings, tr
from . import REG, action, fn
from . import ui as U

# Sürüm günü → bölümler: (soru, komut, ne gösterir). _: kullanıcının ülkesinden bir hisse.
LISTE: List[Tuple[int, List[Tuple[str, List[Tuple[str, str, str]]]]]] = [
    (20261227, [
        ("Bir şirkete bakarken", [
            ("İyi mi, pahalı mı?", "AAPL DES", "Altı soruya altı cümle: ucuz mu, büyüyor mu, sağlam mı, kim alıyor, riski ne, sırada ne var. Kanıtı altında durur."),
            ("Bu fiyat ne bekliyor?", "AAPL DCF", "Hesap tersinden de yapılır: bugünkü fiyatın haklı çıkması için kârın yılda ne kadar büyümesi gerekiyor, geçmişte ne kadar büyümüş."),
            ("Neden oynadı?", "_ NEDEN", "Hareketi piyasa, sektör, kur ve şirketin kendi haberi diye böler; açıklanamayan payı da söyler."),
            ("Parayı nereden kazanıyor?", "AAPL GELIR", "Satışın ürünlere, ülkelere ve büyük müşterilere dağılımı, yıl yıl."),
            ("Borcunu ödeyebilir mi?", "AAPL BORC", "Hangi yıl ne kadar borç dolacak, kasası ve nakit akımı buna yetiyor mu."),
            ("Yirmi yılda ne değişti?", "AAPL FA", "ABD şirketlerinin yirmi yıllık tabloları. Sonradan düzeltilen rakam işaretlidir, her sayı çıktığı belgeye bağlıdır."),
            ("Bu yılki raporda ne farklı?", "AAPL FARK", "İki yılın yıllık raporu yan yana: eklenen ve çıkarılan cümleler, büyüyen konular."),
            ("İçeriden kim alıyor?", "AAPL ICR", "Yöneticilerin kendi paralarıyla alış ve satışları, şirketin geri alımları."),
            ("Hangi fonlar tutuyor?", "AKBNK TUTAN", "Türkiye'deki fonların elindeki pay, ortalama maliyetleri, bu ay alanlar ve satanlar."),
            ("Bilanço gelmeden işler nasıl gidiyor?", "THYAO NABIZ", "Şirketin her ay açıkladığı yolcu, üretim, mağaza sayısı ve sektörün kart harcaması."),
            ("Temettüsü güvende mi?", "JNJ DVD", "Kâr ve nakit temettüye yetiyor mu, geçmişte kaç kez kesilmiş."),
        ]),
        ("Kendi paran", [
            ("Enflasyondan sonra gerçekte ne kazandım?", "AAPL REEL", "Fiyat, temettü, kur ve enflasyon adım adım; aynı para başka yerde ne olurdu."),
            ("Portföyüm ne durumda?", "PORT", "Tepede hüküm cümleleri. Hiç işlem girmediysen örnek bir portföyle açılır; aracı kurumundan aldığın dosyayı içeri alabilirsin."),
            ("Faiz ya da kur oynarsa ne olur?", "NEOLUR", "Seçtiğin değişikliğin portföyüne, hisselere ve sektörlere geçmişte nasıl yansıdığı."),
            ("Fonumun içinde aslında ne var?", "SPY ETFS", "Fonun tuttuğu bütün şirketler, paranın kaç şirkette toplandığı, son dönemde kimin taşıdığı."),
        ]),
        ("Fikrini sına", [
            ("Taradığım fikir geçmişte işe yarar mıydı?", "EQBT", "Tarayıcıdaki ölçütü geçmişe uygular: her dönem listeyi yeniden kurar, komisyonu düşer, endeksle karşılaştırır."),
            ("Bugünkü listem ileride ne yapacak?", "DON", "Listeyi bugünkü fiyatlarla dondurur; sonucu geleceğe bakarak değil, yaşayarak görürsün."),
            ("Teknik sinyaller işe yarıyor mu?", "_ TA", "Bu hissede al ve sat sinyallerinden sonra fiyatın gerçekte ne yaptığı."),
        ]),
        ("Piyasa", [
            ("Bugün ne oldu?", "TOP", "Gün üç cümleyle başlar; olağan dışı hareketler altındadır."),
            ("Merkez bankası ne yapacak?", "WIRP", "Piyasanın gelecek toplantılardan beklediği faiz yolu."),
        ]),
        ("Kullanım", [
            ("Grafikte iki gün arası ne oldu?", "_ GP", "Fareyle sürükle: arada geçen süre, değişim ve o aralıktaki olaylar yazar. Grafiği resim olarak da kaydedebilirsin."),
            ("Verimi başka programda kullanabilir miyim?", "API", "Excel'e, Python'a ve kendi yapay zekâ programına bağlama yolları."),
            ("Arayüzü İngilizce yapabilir miyim?", "AYAR", "Dil, ülke ve ekrandaki saatler tek yerden değişir. Üst çubuktaki TR düğmesi de dili değiştirir."),
        ]),
    ]),
]


def son() -> int:
    return LISTE[0][0]


def _hisse() -> str:
    from ..model import ev
    f = getattr(ev, "hisse", None)
    r = None if ev.ev().bist else f() if f else None
    return r["code"] if r else "THYAO"


def var(cmd: str) -> bool:
    """Komuttaki ekran bu sürümde var mı?"""
    return any(w in REG for w in cmd.split())


def yeni() -> bool:
    """Kullanıcı son sürümün listesini daha açmadı mı?"""
    return int(settings.load("yenilik") or 0) < son()


@action("yenilik_kapat")
def kapat(d: Dict) -> Dict:
    settings.put("yenilik", son())
    return {"ok": True}


@fn("YENI", "Yenilikler", "Sistem", alias=("YENILIK", "YENILIKLER", "WHATSNEW", "NEW"), desc="Son sürümde eklenenler; her biri bir soru ve yanıtını açan komut")
def ekran(c):
    kapat({})
    h, out = _hisse(), []
    for gun, bol in LISTE:
        for ad, xs in bol:
            it = [{"k": k, "cmd": q.replace("_", h), "v": v} for k, q, v in xs if var(q.replace("_", h))]
            if it:
                out.append(U.defs(ad, it, look="ask"))
    c.sub = tr.day(son())
    return out

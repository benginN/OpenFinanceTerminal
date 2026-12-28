"""Komut satırını anlama: "THYAO GP", "altın fiyatı", "garanti grafiği", "TYHAO". Yazılan ya bir ekrana çevrilir ya da en yakın seçenekler döner.

parse'ın kuralları web/js/ui/cmd.js ile aynıdır (testle karşılaştırılır). Tek ekranı açan tek sözcükler ekranın kendi alias'ında durur;
birden çok sözcüklü ya da ekranın bir bölümünü açan günlük sözler SOZ sözlüğündedir. Ekler önemsizdir: "alarmlarım" da "alarm"dır.
"""
from __future__ import annotations

import difflib
import re
from functools import lru_cache
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from .. import dil
from ..core import tr
from ..core.errors import UserError
from ..core.jobs import durgun
from ..dil.komut import sade
from ..model import borsa, ev, evren, expr, inst, screen, ulke, uyelik, yurtdisi
from . import ALIAS, REG, Fn, lookup
from . import _niyet as niyet
from ._niyet import gundelik
from ._pazar import DUNYA
from . import _yol

SOZ = {
    "TOP": "piyasa, piyasalar, borsa, piyasa özeti, ana sayfa, ana ekran, borsa düştü mü, borsa yükseldi mi",
    "GUN": "bugün, bugün ne oldu, dün ne oldu, günün özeti, piyasa yorumu, borsa neden düştü, borsa neden yükseldi",
    "MOST": "yükselenler, düşenler, en çok yükselenler, en çok düşenler, en çok kazandıranlar, en çok kaybettirenler, en çok işlem görenler, zirve yapanlar, dip yapanlar, hacimli hisseler, en hacimli hisseler, hacmi artanlar",
    "EQS g_rev>20 & g_net>20": "büyüyen şirketler, büyüyen hisseler, hızlı büyüyen şirketler, hızlı büyüyen hisseler, büyüme hisseleri",
    "EQS fk>0 & fk<15 & roe>20": "ucuz ve kaliteli hisseler, kaliteli ve ucuz hisseler, ucuz kaliteli hisseler, kaliteli ucuz hisseler, ucuz ve kârlı hisseler",
    "EQS de<10 & roe>12": "borçsuz şirketler, borcu olmayan şirketler, borçsuz hisseler",
    "PORT ornek": "örnek portföy, deneme portföyü",
    "EQS": "hisse, hisseler, hisse senedi, hisse senetleri, hisse fiyatları, tarayıcı, hisse tarayıcı, hisse tarama, hisse bul, hisse seç, ucuz hisse, ucuz hisseler, en ucuz hisseler, filtre",
    "IMAP": "ısı haritası, hisse haritası, borsa haritası",
    "BIST": "sektörler, bist endeksleri, sektör performansı",
    "IMOV": "endekse katkı, endeksi kim taşıdı, endeksi ne düşürdü, endeksi ne yükseltti, endeksi ne oynattı, ne oynattı, oynattı",
    "BRD": "piyasa genişliği",
    "RRG": "sektör rotasyonu, göreli güç, hangi sektör güçlü, güçlü sektörler, en güçlü sektör, güçlenen sektörler",
    "RRG DÜNYA": "hangi ülke güçlü, güçlü ülkeler, en güçlü ülke, güçlenen ülkeler, ülke rotasyonu",
    "CACS": "temettü takvimi, sermaye artırımı, sermaye artırımları, bedelsiz, bedelli, bedelsiz verenler",
    "CACS genel kurullar": "genel kurul, genel kurul takvimi",
    "HARZ": "halka arz, halka arzlar, yeni halka arzlar, halka arz takvimi, halka arz sırası, halka arz başvuruları, sıradaki halka arzlar, halka açılacak şirketler",
    "ERN": "bilanço takvimi, bilanço açıklayanlar, bilanço dönemi, şirket bilançoları, bilanço ne zaman, yaklaşan bilançolar, bilançosu yaklaşanlar",
    "DVD": "temettü verenler, temettü hisseleri, temettü verimi, en çok temettü veren, en yüksek temettü",
    "ANR": "hedef fiyat, analist tavsiyeleri, al tavsiyesi, aracı kurum tavsiyesi",
    "YAB": "yabancı payı, yabancı oranı, yabancı takası, takas",
    "NABIZ": "nabız, aylık nabız, aylık veriler, aylık sayılar, yolcu sayısı, yolcu sayıları, prim üretimi, kart harcaması, kart harcamaları, kartlı harcama, kartlı harcamalar",
    "ACS": "açığa satış, ödünç oranı, ödünç maliyeti, ödünç pay, pay ödünç, en pahalı ödünç, açık ödünç",
    "TUTAN": "hangi fonlar tutuyor, fonlar ne aldı, fonların aldığı hisseler, fonların sattığı hisseler, fonların en çok aldığı hisseler, fon portföyleri, fonların hisseleri, fonun içindekiler",
    "ICR": "geri alım, hisse geri alımı, içeriden alım, yönetici alımları, patron alımı",
    "ORT": "ortaklık yapısı, yönetim kurulu",
    "TAVAN": "tavan yapanlar, taban yapanlar, tavan taban",
    "KAP": "kap haberleri, şirket haberleri",
    "KAP derecelendirme": "kredi notu, kredi notları, şirket kredi notları",
    "SKOR": "hisse puanı, en iyi hisseler, şirket karnesi, hangi hisse, hangi hisse alınır, hangi hisseyi alayım, ne alayım, hisse önerisi",
    "COMP": "karşılaştır, kıyasla, getiri karşılaştırma, hangisi daha çok kazandırdı, altın mı borsa mı",
    "N": "ekonomi haberleri, piyasa haberleri, dünya haberleri, son dakika, gündem",
    "FX": "döviz kurları",
    "FX hesap": "döviz çevirici, döviz hesaplama, kur hesaplama, döviz çevir",
    "USDTRY DES": "dolar kuru, dolar tl",
    "USDTRY GP": "dolar grafiği, döviz grafiği, kur grafiği",
    "EURTRY DES": "euro, euro kuru, avro kuru, euro tl",
    "EMT": "emtia fiyatları, emtia grafiği",
    "EMT altın": "altın, gram altın, çeyrek altın, çeyrek, yarım altın, tam altın, cumhuriyet altını, ata altın, altın fiyatı",
    "XAUUSD DES": "ons altın",
    "GBPTRY DES": "sterlin kuru, pound",
    "JPYTRY DES": "yen, japon yeni",
    "NG1 DES": "doğalgaz, doğal gaz",
    "ISCTR DES": "işbank, işbankası",
    "KRP": "kripto para, kripto paralar",
    "BORS": "dünya borsaları, bütün borsalar, borsa listesi, yabancı borsalar, yabancı hisse, dünya hisseleri, yurt dışı hisseler, hangi borsa açık, hangi borsalar açık, borsa saatleri, seans saatleri, hangi ülke yükseliyor, en çok yükselen borsa, en çok kazandıran borsa, en çok düşen borsa",
    "BORS Avrupa": "avrupa borsaları",
    "BORS Asya ve Pasifik": "asya borsaları, uzak doğu borsaları, uzakdoğu borsaları",
    "BORS Orta Doğu ve Afrika": "arap borsaları, körfez borsaları, orta doğu borsaları, ortadoğu borsaları, afrika borsaları",
    "BORS Amerika": "latin amerika borsaları, güney amerika borsaları",
    "MKT": "en değerli şirketler, en büyük şirketler",
    "MKT m=IN": "sensex",
    "IMAP DÜNYA": "dünya haritası, dünya ısı haritası",
    'EQS ABD kol="Yarı iletken"': "çip hisseleri, çip, yarı iletken hisseleri",
    "WEI": "dünya endeksleri",
    "WB": "dünya faizleri, dünya tahvil faizleri",
    "TR10Y DES": "10 yıllık, on yıllık, 10 yıllık faiz, on yıllık faiz, 10 yıllık tahvil, 10 yıllık tahvil faizi",
    "US10Y DES": "abd 10 yıllık, abd 10 yıl, abd 10 yıllık tahvil, abd tahvil faizi, amerikan tahvili",
    "VIX DES": "korku endeksi, oynaklık endeksi",
    "GC": "getiri eğrisi, verim eğrisi",
    "MAC faiz": "faiz, faizler, faiz oranı, politika faizi, mevduat faizi, kredi faizi, konut kredisi, ihtiyaç kredisi, merkez bankası, merkez bankası faizi, tcmb, tcmb faizi, faiz kararı, tcmb faiz kararı, merkez bankası faiz kararı, ppk, ppk kararı",
    "MAC enflasyon": "enflasyon, enflasyon oranı, yıllık enflasyon",
    "MAC rezerv": "rezerv, merkez bankası rezervi",
    "MAC büyüme": "büyüme, işsizlik, milli gelir",
    "MAC dis": "cari açık, cari denge, dış ticaret",
    "MAC bütçe": "bütçe, bütçe açığı",
    "MAC kredi": "konut fiyatı, ev fiyatı, ev fiyatları, konut piyasası, kredi büyümesi",
    "MAC KIRA.Y": "kira artışı, kira artış oranı, kira zammı",
    "MAC avrupa": "fed, fed faizi, fed faiz oranı, abd faizi, amerikan merkez bankası, ecb faizi, avrupa faizi, avrupa enflasyonu, euro bölgesi enflasyonu, avro bölgesi enflasyonu",
    "ECO": "ekonomik takvim, ekonomi takvimi, veri takvimi, faiz kararı ne zaman, fed faiz kararı, fed toplantısı, ppk toplantısı, ppk ne zaman, fed ne zaman",
    "ECFC": "tahminler, enflasyon beklentisi, dolar tahmini, dolar kaç olur, dolar ne olur, faiz tahmini, yıl sonu dolar",
    "ECST": "ülke verileri",
    "WECO enflasyon": "en yüksek enflasyon, dünya enflasyonu, ülkelere göre enflasyon",
    "WECO politika faizi": "en yüksek faiz, ülkelerin faizi",
    "WECO kişi başı gelir": "en zengin ülkeler, kişi başı gelir, ülkelere göre gelir",
    "WECO borsa": "borsa gsyh oranı, borsa ekonomi oranı, buffett göstergesi, buffett oranı",
    "WECO benzeyenler": "türkiye'ye benzeyen ülkeler, türkiye ye benzeyen ülkeler, bize benzeyen ülkeler, benzer ülkeler",
    "REEL": "reel getiri, enflasyona karşı, alım gücü, paranın değeri, enflasyon hesaplama, en çok kazandıran yatırım, ne kazandırdı, en çok ne kazandırdı, hangi yatırım kazandırdı",
    "BOND": "tahviller, devlet tahvili, hazine bonosu, bono",
    "EUB": "dolar tahvili",
    "VIOP": "vadeli işlemler, vadeli kur, vadeli dolar, forward, dolar forward",
    "FON": "yatırım fonları, en iyi fonlar, en çok kazandıran fon, fon getirileri",
    "FON altın": "altın fonu",
    "FON gümüş": "gümüş fonu",
    "FON teknoloji": "teknoloji fonu",
    "FON emeklilik": "emeklilik fonları, bes, bes fonları",
    "ETFS": "dünya fonları, borsa fonları, dünya borsa fonları, yabancı borsa fonları, yabancı fonlar, abd fonları, amerikan fonları, abd borsa fonları, ülke fonları, sektör fonları",
    "ETFS s&p 500": "s&p 500 fonu, sp500 fonu, s&p fonu",
    "ETFS yapay zeka": "yapay zeka, yapay zeka hisseleri, yapay zeka fonu",
    "SINY": "al sinyali, al sinyali verenler, teknik sinyaller",
    "TA": "teknik analiz, destek direnç, destek ve direnç",
    "BTST": "strateji testi, geçmiş testi, geriye dönük test",
    "PORT": "hisselerim, varlıklarım, kar zarar",
    "ISL": "işlem ekle, alış ekle, satış ekle, hisse ekle, portföy ekle, portföye ekle, portföye hisse ekle, ekstre",
    "MON": "izleme listesi, takip listesi, izlemeye ekle, takibe al",
    "ALRT": "alarm kur, fiyat alarmı, uyarı",
    "NOT": "not ekle, not al, not yaz",
    "MC": "birikim hesabı, emeklilik hesabı",
    "STRS": "stres testi, ne kadar kaybederim",
    "NEOLUR": "faiz artarsa ne olur, faiz artarsa, faiz düşerse ne olur, faiz düşerse, faizler artarsa, faizler düşerse, senaryo, senaryo analizi, ne olursa ne olur",
    "NEOLUR s=kur": "dolar artarsa ne olur, dolar artarsa, dolar yükselirse, dolar düşerse",
    "NEOLUR s=petrol": "petrol artarsa ne olur, petrol artarsa, petrol yükselirse",
    "NEOLUR s=altin": "altın düşerse",
    "NEOLUR s=borsa": "borsa düşerse ne olur, borsa düşerse",
    "OPT": "portföy optimizasyonu, portföy dağılımı, ağırlık önerisi",
    "AYAR": "tema, yazı boyu, yazı boyutu, yazı tipi, yazıları büyüt, yazıyı büyüt, renkler, renk değiştir, renkleri değiştir, arka plan, kişisel ayarlar, görünümü değiştir, koyu tema, açık tema, karanlık mod, gece modu, vurgu rengi",
    "AYAR ana ekran": "açılış ekranı, ana ekranı düzenle, ana ekranı değiştir",
    "AYAR üst şerit": "üst şerit, kayan yazı, fiyat şeridi",
    "AYAR borsalar": "izlenen borsalar, izlediğim borsalar, varsayılan borsa",
    "AYAR veri kaynakları": "kaynağı kapat, veri kaynağını kapat, kaynak kapat, kaynak aç",
    "AYAR favoriler": "favoriler, favorilerim, favori ekle, favorilere ekle, sık kullanılanlar, sık kullandıklarım",
    "AYAR kısayollar": "kısayollarım, kendi kısayollarım, kısayol ekle, kısayol tanımla",
    "AYAR düzenler": "düzen, düzenler, kayıtlı düzenler, düzeni kaydet, panel düzeni, ekran düzeni",
    "AYAR taşıma ve erişim": "yedek, yedekler, yedek al, yedekle, yedek yükle, yedeği yükle, yedeği geri yükle, yedekten geri yükle, yedekten dön, verilerimi yedekle, ayarları sıfırla, ayarları aktar, telefondan bağlan, ağdan bağlan, başka bilgisayara taşı",
    "DURUM": "sorun var mı, bir sorun var mı, çalışıyor mu, her şey çalışıyor mu, her şey yolunda mı, sistem durumu, program durumu, veriler güncel mi, güncelle, yenile, verileri güncelle, verileri yenile",
    "SRC": "veri kaynakları, kaynaklar",
    "HELP": "nasıl kullanılır, nasıl kullanırım, kılavuz, kullanım kılavuzu, rehber, komutlar, ne yazabilirim, başlangıç, nereden başlamalıyım, nereden başlayayım",
    "HELP terimler": "terimler, sözlük, terimler sözlüğü, finans terimleri",
    "HELP sorunlar": "sorun giderme, sorunlar, programı kapat, nasıl kapatırım, veri gelmiyor, ekran boş, çalışmıyor",
    "HELP ekranlar": "bütün ekranlar, ekran listesi, komut listesi",
    "HELP kısayollar": "kısayollar, klavye kısayolları, tuşlar, geri, geri dön, önceki ekran, kapat, paneli kapat, ekranı kapat",
    "HELP csv": "excel, excele aktar, excel indir, tabloyu indir, csv indir, veri indir",
    "SEKT Gıda ve içecek": "gıda",
    "SEKT Elektrik": "enerji",
    "SEKT Taş ve toprak": "çimento",
    "SEKT Holding ve yatırım": "holdingler",
    "SEKT Gayrimenkul YO": "gyo, gayrimenkul",
    "SEKT Bankacılık": "bankalar, banka, takipteki krediler, batık krediler, takibe düşen krediler, takipteki kredi oranı, banka kredileri",
    "SEKT Bilişim": "teknoloji, yazılım",
    "SEKT Ulaştırma": "havayolu, havayolları, hava yolu",
}
# Sembol isteyen ekran sembolsüz yazılınca önerilen, bütün piyasaya bakan ekran
GENEL = {"FA": "ERN", "EE": "ANR", "TA": "SINY", "RV": "EQS", "DCF": "SKOR", "BETA": "CORR", "GIP": "TOP", "HP": "MOST", "DES": "TOP"}
SIK = "DES GP FA KAP SKOR TA RV DVD ANR N GIP HP COMP YAB ERN".split()          # sembolden sonra ilk önerilenler
DOLGU = set(tr.fold("fiyat fiyatı fiyatları kur kuru kaç kaça lira tl ne kadar nedir nasıl oldu olmuş bugün şimdi güncel son göster aç bak getir hisse hissesi hisseleri hisseler hissenin senedi senetleri ekranı sayfası listesi durumu yorum yorumu yorumlar yorumları puan puanda").split())
METIN = {"SEKT", "KAP", "N", "ORT", "MAC", "OLAY", "COMP", "CORR", "SPRD", "EMT", "FX", "FON", "GC", "NOT", "REEL", "FKT", "ETFS", "ETF", "BYF"}          # sembol olmayan sözcüğü de kendisi anlayan ekranlar
LISTELI = {"COMP", "CORR", "SPRD", "REEL", "FKT"}          # bunlardan yazısı sembol listesi olanlar
LISTE = {"MC", "NEOLUR", "STRS"}                           # sembol yerine liste de alır: "THYAO GARAN MC"
SECENEK = {tr.fold(x) for x in "gün günlük hafta haftalık ay aylık yıl yıllık çeyrek çeyreklik yılbaşı tümü aralık özet gelir bilanço nakit oranlar raporlanan sabit işlemler duyarlılık öteki kural mum çizgi alan heikin bölünme temettü ham reel f/k pd/dd fd/favök fd/satış".split()}          # "GP hafta": açık sembolün haftalık grafiği, adında hafta geçen bir seri değil
KONU = set("fed ecb boj boe imf opec tcmb spk bddk nato ab brics secim savas ambargo gumruk vergi zam".split())          # haberde aranan konular; “fed haberleri” Federal-Mogul'ü açmaz
PARA = {"dolar": "USD", "usd": "USD", "euro": "EUR", "avro": "EUR", "eur": "EUR", "sterlin": "GBP", "gbp": "GBP", "yen": "JPY", "frank": "CHF", "tl": "TRY", "lira": "TRY", "try": "TRY"}
ADLI = ("EQ", "IDX", "FX", "W", "CMD", "RT", "CRY", "US", "INT", "ETF", "MAC")          # adıyla aranınca doğrudan açılan türler: binlerce tahvil, vadeli ve fonun adı birbirine benzer
YERLI = ("MKT", "MOST", "IMAP", "EQS", "SINY", "BRD", "RRG", "TOP", "DVD", "ERN", "SKOR", "SEKT")          # borsa seçilen ekranlar: MOST ALMANYA
SIFAT = {"amerikan": "US", "alman": "DE", "ingiliz": "GB", "fransiz": "FR", "italyan": "IT", "ispanyol": "ES", "yunan": "GR", "japon": "JP", "hint": "IN"}          # “alman hisseleri”
_BORSA = {"borsa", "hisse", "piyasa", "sirket", "senet", "endeks"}                # ülke adının yanında yeni bir şey söylemeyen sözler
_EK = "lar ler dan den tan ten nin nun nda nde si su yi yu ye ya da de ta te in un im um i u e a m".split()


# -- yazımın ayrıştırılması --
def _help(x: str) -> bool:
    f = lookup(x)
    return bool(f) and f.code == "HELP"


def parse(text: str) -> Tuple[Optional[str], Optional[str], str]:
    """Komut metni → (fonksiyon, sembol, ek). Sembol None ise panelde açık olan sembol geçerlidir."""
    t = text.split()
    if not t:
        return None, None, ""
    if _help(t[0]) or _help(t[-1]):                # "HELP GP", "GP HELP", "yardım grafik": hepsi o ekranın yardımıdır
        return "HELP", "", " ".join(t[1:] if _help(t[0]) else t[:-1])
    k = -1
    if len(t) == 1:
        k = 0 if lookup(t[0]) else -1
    elif lookup(t[0]) and (not (lookup(t[1]) and lookup(t[1]).kinds) or lookup(t[0]).code in METIN and tr.fold(t[1]).upper() not in REG):          # "KAP bilanço": bilanço aranan söz, FA'nın takma adı değil
        k = 0
    else:
        k = next((j for j in range(1, len(t)) if tr.fold(t[j]).upper() in REG), next((j for j in range(1, len(t)) if lookup(t[j])), -1))          # kod takma addan öncedir: "THYAO altın COMP"
    if k < 0:
        return None, " ".join(t), ""
    f, pre, post = lookup(t[k]), t[:k], t[k + 1:]
    if not f.kinds and not (f.opt and pre):
        return f.code, "", " ".join(pre + post)
    if pre:
        return f.code, " ".join(pre), " ".join(post)
    if post and not re.match(r"^\d+[^\W\d_]?$", post[0]):
        return f.code, post[0], " ".join(post[1:])
    return f.code, None, " ".join(post)


# -- günlük sözler --
def _stems(w: str) -> Set[str]:
    """Sözcüğün olası gövdeleri: alarmlarım → alarmlarim, alarmlar, alarm; grafiği → grafig, grafik. İki sözcük ortak gövdesi varsa aynı sayılır."""
    out, todo = {w}, [w]
    while todo:
        x = todo.pop()
        for y in [x[:-len(e)] for e in (*_EK, *_ek_dil) if x.endswith(e) and len(x) - len(e) >= 3] + ([x[:-1] + {"g": "k", "b": "p", "d": "t"}[x[-1]]] if len(x) > 3 and x[-1] in "gbd" else []):
            if y not in out:
                out.add(y)
                todo.append(y)
    return out


_soz: Dict[str, str] = {}                         # yalın yazım → komut
_yazi: Dict[str, str] = {}                        # yalın yazım → sözlükteki yazım; seçili dilde önerilen sözler yalnız bunlardır
_kok: List[Tuple[List[Tuple[str, Set[str]]], str]] = []
_ek_dil: Tuple[str, ...] = ()                     # seçili dilin çoğul ve hal ekleri
_ekranlar: Dict[str, str] = {}                    # seçili dilde ekranın adı olan söz → kodu: chart → GP
_kuran: Any = None                                # sözlüğün kurulduğu dil


def _yalin(t: str) -> str:
    """Büyük küçük harf, Türkçe harf ve noktalama farkı atılmış yazım."""
    return " ".join(sade(re.sub(r"[:;?!]|[.,](?=\s|$)", " ", tr.fold(t))).split())


def _load() -> None:
    """Sözlük ekran dosyaları yüklendikten sonra, ilk kullanımda ve dil değişince kurulur. Ekranların ve sektörlerin adı da sözdür. Türkçe sözler her dilde anlaşılır."""
    global _kuran, _ek_dil
    k = dil.komutlar()
    for x in (_soz, _yazi, _kok, _yerler, _ekranlar):
        x.clear()                                 # type: ignore[attr-defined]
    _kuran, _ek_dil, s = k, k.ek if k else (), {}
    if k:
        s = {_yalin(x): c for c, v in k.soz.items() for x in v}
        _yazi.update((_yalin(x), x) for v in k.soz.values() for x in v)
        for f in REG.values():
            s.setdefault(_yalin(dil.t(f.title)), f.code)
        _ekranlar.update((x, c) for x, c in s.items() if c in REG and (REG[c].kinds or REG[c].opt and c not in METIN) and x not in k.tablo)
    else:
        _yazi.update((_yalin(x), x.strip()) for v in SOZ.values() for x in v.split(","))
    for c, v in SOZ.items():
        for x in v.split(","):
            s.setdefault(_yalin(x), c)
    for n in inst.SECTORS.values():
        s.setdefault(_yalin(n), "SEKT " + n)
    for f in REG.values():
        s.setdefault(_yalin(f.title), f.code)
    _kok.extend(([(w, _stems(w)) for w in p.split()], c) for p, c in [*s.items(), *((tr.fold(a), c) for a, c in ALIAS.items() if len(a) > 3)])
    _soz.update(s)


# Sözlükteki karşılıklar Türkiye içindir. Başka ülkedeki kullanıcıda “enflasyon” MAC'ı değil kendi ülkesinin sayfasını, “dolar” TL kurunu değil kendi parasının kurunu açar. {u}: ülkenin adı
_ULKEDE = {"BIST": "MKT m={id}", "FON": "ETFS", "FON altın": "ETFS altın", "FON gümüş": "ETFS gümüş", "FON teknoloji": "ETFS teknoloji", "BOND": "WB", "GC": "GC {u}", "HARZ": "N IPO", "SEKT Bankacılık": "SEKT {u} Banka", "SEKT Bilişim": "SEKT {u} Teknoloji", "SEKT Elektrik": "SEKT {u} Enerji",
           "SEKT Gayrimenkul YO": "SEKT {u} Gayrimenkul", "SEKT Taş ve toprak": "SEKT {u} Malzeme", "SEKT Holding ve yatırım": "SEKT {u} Finans", "SEKT Gıda ve içecek": 'EQS {u} kol="Gıda"', "SEKT Ulaştırma": 'EQS {u} kol="Hava yolu"',
           **{f"MAC {k}": "WECO {ad}" for k in ("faiz", "enflasyon", "büyüme", "dis", "bütçe", "rezerv", "kredi", "KIRA.Y")}}


def _ulkede(c: str) -> str:
    e = ev.ev()
    if not c or e.bist:
        return c
    if c == "TR10Y DES":
        return ev.on_yil(e) + " DES"
    if c in _ULKEDE:
        return _ULKEDE[c].format(u=tr.upper(e.ad), id=e.id, ad=e.ad)
    m = re.fullmatch(r"(USD|EUR|GBP|JPY)TRY (DES|GP)", c)
    if not m:
        return c
    k = "FX:DXY" if m[1] == e.ccy == "USD" else next((f"FX:{x}{y}" for x, y in ((m[1], e.ccy), (e.ccy, m[1]), (m[1], "USD"), ("USD", m[1])) if x != y and inst.get(f"FX:{x}{y}")), "")          # avro ülkesinde “euro” EUR/USD'dir
    return f"{k} {m[2]}" if k else c


_soz_en: Dict[str, str] = {}
_ING = set("is are was what whats what's why who when where how which does did do can could will would should the if my i and vs versus compare back backtest test show best cheap stocks stock price of for after in portfolio risk earnings dividend dividends insider insiders "
           "short interest rate rates inflation meeting companies company shares market markets growth growing competitors peers owners shareholders gainers losers movers screener heatmap news calendar futures funds yield bonds".split())


def _ingilizce(t: str, soru: bool = True) -> str:
    """Arayüz Türkçeyken yazılan İngilizce soru: “is apple cheap” → “apple ucuz mu”. Sözlüğün yüklenmesi bir saniye sürer; yazı İngilizceye benzemiyorsa hiç bakılmaz. soru: yalnız bütün cümle; değilse sözcük sözcük."""
    w = _yalin(t).split()
    if dil.secili() != dil.KAYNAK or not t.isascii() or not _ING & set(w):
        return ""
    k = dil.komutlar("en")
    if not k:
        return ""
    if not _soz_en:
        _soz_en.update((_yalin(x), c) for c, v in k.soz.items() for x in v)
    if not soru:
        return k.cevir(t, _kodmu, lambda x: bool(lookup(x)), k.sembol)
    q = k.soru(t, _adkod)
    return _soz_en.get(" ".join(w)) or _soz_en.get(_yalin(q)) or (k.cevir(q, _kodmu, lambda x: bool(lookup(x)), k.sembol) if q else "")


def _hazir() -> None:
    if not _soz or _kuran is not dil.komutlar():
        _load()


def _cevir(t: str) -> str:
    """Seçili dilde yazılan söz → Türkçesi: "german gainers this week" → "Almanya yükselenler bu hafta". Türkçede, günlük sözde ve bir şirketin adında dokunulmaz."""
    k = dil.komutlar()
    if not k or not any(c.isalpha() for c in t) or phrase(t, False):
        return t
    t = dil.sayilar(t)
    w = t.split()
    if len(w) == 1 and (lookup(t) or inst.find(t)) and _yalin(t) not in k.tablo:
        return t
    if _yalin(t) in k.tablo:
        return k.tablo[_yalin(t)]
    q = k.soru(t, _adkod)
    for x in (q, " ".join(x for x in w if _yalin(x) not in k.dolgu)):
        if x and phrase(x, False):
            return x
    if not q and len(w) > 1 and _adli(t):         # “bank of america”, “american airlines”
        return t
    f = lookup(w[0])
    c = f.code if f else ""
    return k.cevir(q or t, _kodmu, lambda x: bool(lookup(x)), {**(k.adlar if c in ("SEKT", "BIST") else {} if c in METIN - LISTELI else {**k.sembol, **_ekranlar}), **k.ekranda.get(c, {})})


def yardim(a: str) -> str:
    """HELP'in yanına seçili dilde yazılan söz: "chart" → GP, "shortcuts" → kısayollar. Yalnız ekranı ya da bölümü bulmak içindir; arama yazılanla yapılır."""
    k = dil.komutlar()
    if not k or not a:
        return a
    _hazir()
    return k.cevir(a, _kodmu, lambda x: bool(lookup(x)), _ekranlar, dolgu=False)


def ekler(f: Fn, a: str) -> str:
    """Ekranın yanına yazılan sözler seçili dilde olabilir (yardımdaki `MOST GERMANY`); ekran Türkçesini bilir. Kullanıcının notu ile tarama ölçütüne dokunulmaz."""
    k = dil.komutlar()
    if not k or not a or f.code in ("NOT", "EQS", "HELP"):
        return a
    _hazir()
    ozel = k.ekranda.get(f.code, {})
    if f.code in METIN - LISTELI and f.code not in ("SEKT", "MAC"):          # yazısı serbest olan ekranda yalnız bütün söz: "FON gold" altın fonlarıdır, "N gold mine" haber araması
        return ozel.get(_yalin(a)) or k.tablo.get(_yalin(a), a)
    ps = re.split(r"(\s*(?<!\S)[a-z][a-z0-9_]{0,11}=\S*\s*)", a)               # "m=US sec=Teknoloji": denetim değeri olduğu gibi
    once = k.adlar if f.code in ("SEKT", "BIST") else k.sembol if f.code in LISTELI or not f.kinds and not f.opt else {}
    return "".join(x if i % 2 or not x.strip() else k.cevir(x, _kodmu, lambda z: bool(lookup(z)), {**once, **ozel}, dolgu=False) for i, x in enumerate(ps))


def _adli(t: str) -> Optional[dict]:
    """Adı bu sözcüklerle başlayan şirket ya da endeks"""
    if re.search(r"[<>=]", t):
        return None
    r = inst.find(t)
    if r:
        return r
    r = inst.guess(t, ADLI)
    return r if r and re.match(re.escape(_yalin(t)) + r"(?!\w)", _yalin(r["name"] or "")) else None


def _adkod(x: str) -> str:
    """Birden çok sözcüklü şirket adı, komuttaki koduyla: “bank of america” → BAC"""
    r = _adli(x) if " " in x else None
    return _kisa(r) if r else x


def _kodmu(x: str) -> bool:
    r = inst.find(x)
    return bool(r and r["active"] and tr.upper(r["code"]).partition(".")[0] == tr.upper(x))


def _ad(f: Fn) -> Tuple[str, str]:
    """Ekranın aranan adı ve tanıtımı, seçili dilde"""
    return _yalin(dil.t(f.title)), _yalin(dil.t(f.desc))


def goster(c: str) -> str:
    """Programın komutu, kullanıcının dilinde: "MOST ALMANYA" → "MOST GERMANY". Sembol ve ekran kodu değişmez."""
    k = dil.komutlar()
    if not k:
        return c
    f, s, a = parse(c)
    if not a or f in LISTELI or f in LISTE or f == "NOT":
        return c
    return " ".join(x for x in (s, f, dil.olcut(a) if f == "EQS" else k.yaz(a)) if x)


def phrase(t: str, stem: bool = True) -> str:
    """Günlük sözün açtığı komut; yoksa boş."""
    _hazir()
    f = _yalin(t)
    if f in _soz or not stem:
        return _soz.get(f, "")
    w = [(x, _stems(x)) for x in f.split()]
    ayni = lambda a, b: any(len(z) > 3 or z in (a[0], b[0]) for z in a[1] & b[1])          # “germ” ile “geri”nin üç harfli ortak gövdesi (ger) yetmez
    return next((c for k, c in _kok if len(k) == len(w) and all(ayni(a, b) for a, b in zip(k, w))), "")


def _bare(t: str) -> str:
    """Kesme işaretli ekler ve “kaç lira”, “göster” gibi ekran seçmeyen sözcükler atılır."""
    return " ".join(x for x in re.sub(r"['’]\w+", "", t).split() if tr.fold(x).strip("?!.,") not in DOLGU)


# -- sembol --
@lru_cache(maxsize=64)
def gundelik_ad(sym: str, name: str, code: str) -> str:
    """Kutudaki örneklerde geçen ad: “Apple Inc.” → Apple. Yazılınca o şirketi açmayan ad verilmez, yerine kodu gelir."""
    return next((x for x in ev.adlar(sym, name) if re.fullmatch(r"[\w&' ]+", x) and (_coz(tr.lower(x) + " neden düştü", "", False)[0] or {}).get("s") == sym), code)


def _sym(t: str, kinds: Optional[Sequence[str]] = None, net: bool = True) -> Optional[dict]:
    """Kod, takma ad ya da ad. Türü uymayan ama kodu bilinen kayıt da döner; çağıran bakar."""
    r = inst.find(t)
    if r is None:
        return inst.guess(t, tuple(k for k in (kinds or ADLI) if k in ADLI)) or (inst.discover(t) if net and (not kinds or set(kinds) & set(inst.FOREIGN)) else None) or (inst.guess(t, ADLI) if kinds else None)
    if kinds and r["kind"] not in kinds:
        return next((x for x in (inst.get(f"{k}:{r['code']}") for k in kinds) if x), r)
    return r


def _q(fn: str, s: str = "", a: str = "") -> dict:
    return {"fn": fn, "s": s, "a": a}


def _codes(t: str) -> str:
    """Sözün içindeki ekran adı koda çevrilir: "altın grafiği" → "altın GP", "sasa bilançosu ne zaman" → "sasa ERN". Serbest metin alan ekranın kodu başta yazılıysa söze dokunulmaz: "KAP bilançosu"."""
    w = t.split()
    if tr.fold(w[0]).upper() in METIN:
        return t
    for n in range(min(3, len(w) - 1), 1, -1):
        for i in range(len(w) - n + 1):
            f = REG.get(phrase(" ".join(w[i:i + n])))
            if f and (f.kinds or f.opt):
                return " ".join(w[:i] + w[i + n:] + [f.code])
    for i, x in enumerate(w):
        f = None if lookup(x) or inst.find(x) else REG.get(phrase(x))
        if f and f.kinds:
            w[i] = f.code
    return " ".join(w)


# -- ülke, şehir, borsa --
_yerler: Dict[str, "borsa.Borsa"] = {}


def _sik(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", tr.fold(s))


def _borsa(w: str) -> Optional["borsa.Borsa"]:
    """Sözün anlattığı borsa: “almanya”, “tokyo”, “new york”, “almanyadaki”, “alman”."""
    if not _yerler or _kuran is not dil.komutlar():
        _hazir()
        for b in borsa.every():
            for x in (_sik(b.country), *b.alias):
                _yerler.setdefault(x, b)
        _yerler.update((k, borsa.need(m)) for k, m in SIFAT.items() if borsa.get(m))
    k = _sik(w)
    if len(k) < 3:                                  # iki harflik borsa kodları gündelik ek ve sözcüktür: de, in, at
        return None
    return _yerler.get(k) or next((_yerler[x] for x in sorted(_stems(k), key=len, reverse=True) if len(x) > 3 and x in _yerler), None)


_degil = re.compile(r"[<>=](?!\S*[\d\"”])")          # “ulke = Almanya”: işlecin sağındaki ad ölçütün parçasıdır; “fk<10 almanya” ise borsanın adı


def _yer(t: str) -> Optional[dict]:
    """“almanya”, “japonya borsası” o borsanın ana ekranını açar; “yükselenler almanya”, “harita japonya” ekranı o borsayla."""
    w = [x for x in (re.sub(r"['’]\w+", "", x).strip("?!.,") for x in t.split()) if x]
    at = next(((n, i, b) for n in (3, 2, 1) for i in range(len(w) - n + 1) if not _degil.search(" ".join(w[max(0, i - 1):i + n])) for b in [_borsa(" ".join(w[i:i + n]))] if b), None)
    if not at:
        return None
    n, i, b = at
    if len(w) == n:                                  # aynı yazılan kod: “cin” bir fondur ama “çin” ülkedir; “kospi” endekstir, “usa” küçük bir ABD fonunun kodu olsa da ülkedir
        r = inst.find(t) or inst.guess(t, ("CMD",))
        if lookup(t) or r and r["kind"] not in inst.FOREIGN and (tr.lower(t) != tr.lower(b.country) or tr.fold(r["name"] or "") == tr.fold(t)):
            return None
    left = " ".join(x for x in _bare(" ".join(w[:i] + w[i + n:])).split() if not _stems(tr.fold(x)) & _BORSA)
    if not left:
        return _q("TOP") if b.id == "TR" else _q("MKT", "", "m=" + b.id)
    q, _ = _exact(left, "", False, False)
    f = q and not q["s"] and (q["fn"] if b.id == "TR" else {"BIST": "MKT", "TOP": "MKT"}.get(q["fn"], q["fn"]))
    if f == "N" and not q["a"]:                      # N ALMANYA o ülkenin haberleri; Türkiye'ninki zaten haber ekranının kendisi
        return _q("N", "", "" if b.id == "TR" else tr.upper(b.country))
    if not q or f not in YERLI:
        return None
    return _q("MKT", "", "m=" + b.id) if f == "MKT" else _q(f, "", " ".join(x for x in (tr.upper(b.country), q["a"]) if x))


# -- endeksin üyeleri --
_BIST = re.compile(r"(?<!\S)b[iıİ]st[ -]?(30|50|100|500)(?![\w.])", re.I)
_UYE = {"uye", "hisse", "sirket", "endeks", "icindeki", "icinde", "arasinda"}
_NEDEN = re.compile(r"\b(?:neden|niye|nicin|ne oldu)\b")
_SAYFA = re.compile(r"\b(?:en (?:buyuk|degerli)(?: \d+)?(?: (?:hisse|sirket|uye)\w*)?$|agirlik|bilesen|sektor)")          # “dax en büyük düşüşler” değil
_KOSUL = re.compile(r"(.+?) %?(\d[\d.,]*) (alt|ust|uzer)\w*")
_ORAN = {"fk", "pddd", "fd_favok", "fs", "roe", "dy"}
_alan: Dict[str, str] = {}


def _alanlar() -> Dict[str, str]:
    """Oran ve ölçülerin yazılışı → tarayıcıdaki alan: “F/K”, “piyasa değeri”, “roe”"""
    if not _alan:
        _alan.update(screen.ALIAS)
        _alan.update((_sik(x[k]), x["id"]) for k in ("n", "id") for x in screen.fields())
    return _alan


def _kosul(t: str) -> str:
    """“F/K 20 altındakiler” → fk<20"""
    m = _KOSUL.fullmatch(tr.fold(t))
    k = _alanlar().get(_sik(m.group(1))) if m else None
    return f"{k}{'<' if m.group(3) == 'alt' else '>'}{m.group(2)}" if m and k else ""


def _kod(t: str) -> str:
    """“bist 30 yükselenler” → XU030 yükselenler. Serbest metin alan ekrana ve yardıma yazılan söz olduğu gibi kalır: FON bist 30"""
    w = t.split()
    f = lookup(w[0]) if w else None
    return t if not w or f and f.code in METIN - LISTELI or _help(w[0]) or _help(w[-1]) else _BIST.sub(lambda m: f"XU{int(m[1]):03d}", t)


def _endeks(s: str) -> Optional[Tuple[str, str]]:
    """Üyeleri bilinen endeks: (kimlik, sembol)"""
    if re.fullmatch(r"xu(030|050|100|500)", s, re.I):
        return s.upper(), "IDX:" + s.upper()
    ix = uyelik.named(s)
    return (ix.id, ix.w) if ix else None


def _uyeli(t: str) -> Optional[dict]:
    """“s&p 500 yükselenler”, “dax'ı bugün ne oynattı”, “nasdaq-100 içinde F/K'sı 20'nin altındakiler”, “bist 30 haritası”: ekran o endeksin üyeleriyle."""
    w = [x for x in (re.sub(r"['’]\w+", "", x).strip("?!.,") for x in t.split()) if x]
    at = next(((n, i, e) for n in (3, 2, 1) for i in range(len(w) - n + 1) for e in [_endeks(" ".join(w[i:i + n]))] if e), None)
    if not at or len(w) == at[0]:                    # yalnız endeksin adı: kendi sayfası
        return None
    n, i, (ix, sym) = at
    bist, sayfa, oynatan = sym.startswith("IDX:"), _q("DES", sym) if sym else _q("IMAP", "", ix), lambda a="": _q("IMOV", sym, a) if sym else _q("IMAP", "", ix)
    rest = w[:i] + w[i + n:]
    left = " ".join(x for x in rest if not _stems(tr.fold(x)) & _UYE)
    if not left:                                     # “nikkei üyeleri”
        return sayfa
    k = _kosul(left) or (left if re.search(r"[<>]", left) and not lookup(w[0]) else "")
    if k:
        return _q("EQS", "", f"endeks={ix} & {k}" if bist else f"{ix} {k}")
    z = tr.fold(left)
    kol = "" if bist else f'kol="{KOL[z]}"' if z in KOL else f'sektor="{SEKTOR[z]}"' if z in SEKTOR else ""
    if kol or _alanlar().get(_sik(z)) in _ORAN and not (bist and lookup(left)):          # “s&p 500 teknoloji hisseleri”; “nikkei f/k”: üyelerin oranları ve endeksin medyanı. “bist 100 temettü” DVD'nindir
        return _q("EQS", "", f"endeks={ix}" if bist else f"{ix} {kol}".strip())
    if sym and set(z.split()) <= TEKNIK:             # “dax rsi”: RSI aynı zamanda bir ABD hissesinin kodudur
        return _q("TA", sym)
    if _SAAT & set(z.split()):                       # “nasdaq açık mı”
        return _q("TOP") if bist else _q("MKT", "", "m=" + uyelik.get(ix).ms[0])
    q = next((q for x in dict.fromkeys((" ".join(rest), left)) for q, _ in [_exact(x, "", False, False)] if q and not q["s"] and q["fn"] in ("MOST", "IMAP", "BRD", "EQS", "IMOV")), None)
    if not q:
        s = tr.fold(" ".join(rest))                  # “nikkei neden düştü”, “dax sektör haritası”, “s&p 500 en değerli şirketler”
        return oynatan() if _NEDEN.search(s) else None if not _SAYFA.search(s) else _q("IMAP", "", ix) if "harita" in s else _q("BIST") if bist and "sektor" in s else sayfa
    if q["fn"] == "IMOV":
        return oynatan(q["a"])
    if bist and q["fn"] == "EQS":
        return _q("EQS", "", " & ".join(x for x in ("endeks=" + ix, q["a"]) if x))
    return _q(q["fn"], "", f"{ix} {q['a']}".strip())


def _olcut(t: str) -> Optional[dict]:
    """Tarama ölçütü yazılmışsa tarayıcı: “fk<10”, “fk < 10 & ulke = Almanya”, “almanya fk<10”, “fk<10 & roe>10 güney kore”"""
    if not re.search(r"[<>=]", t):
        return None
    e = evren.ayir(t)
    try:
        if not e.q or not screen.parse(e.q)[1]:
            return None
    except UserError:
        return None
    ad = e.ix or ("DÜNYA" if e.m == "W" else tr.upper(borsa.need(e.m).country) if e.m not in ("", "TR") else "")
    return _q("EQS", "", f"{ad} {e.q}".strip())


def _exact(t: str, cur: str, net: bool, yer: bool = True) -> Tuple[Optional[dict], tuple]:
    """(komut, neden). Çözülemezse komut None, neden: (tür, ekran, sembol ya da sözcük)."""
    q = _olcut(t)
    if q:
        return q, ()
    w = [PARA.get(tr.fold(x).strip("?"), x) for x in t.split()]
    if len(w) > 1 and w[1] in PARA.values() and tr.num_in(w[0]) is not None:               # "100 dolar kaç tl"
        return _q("FX", "", " ".join([w[0], w[1], next((x for x in w[2:] if x in PARA.values() and x != w[1]), "USD" if w[1] == "TRY" else "TRY")])), ()
    many, bare = " " in t, _bare(t)
    x = inst.find(t) if many else None
    if x and x["kind"] == "W":                      # "EURO STOXX 50": sözcükleri tek tek başka şey demek olan endeks adı
        return _q("DES", x["sym"]), ()
    c = phrase(t, many) or bare and bare != t and phrase(bare, " " in bare) or ""
    if not c and not many and not lookup(t) and not inst.find(t):
        c = phrase(t)                               # tek sözcükte kod ve sembol öncedir
    c = _ulkede(c)
    if not c and yer:
        q = _uyeli(t) or _yer(t)
        if q:
            return q, ()
    x = _adli(t) if many and not c and lookup(w[0]) and tr.fold(w[0]).upper() not in REG else None
    if x and x["kind"] in inst.STOCKS:              # “home depot”: HOME ana ekranın takma adıdır
        return _q("DES", x["sym"]), ()
    w0 = lookup(w[0]) if many and not c and tr.fold(w[1]) in SECENEK else None
    f, s, a = (w0.code, None, " ".join(t.split()[1:])) if w0 and w0.kinds else parse(c or (_codes(t) if many else t))
    if c and s:                                     # sözlükteki "USDTRY DES" gibi karşılık
        return _q(f, (inst.find(s) or {}).get("sym") or s, a), ()
    if many and not c and s and f and f not in METIN and all(gundelik(x, t) for x in s.split()):          # “strateji test et”: ET bir hisse değil, “backtest a strategy”: A da
        s, a = None, " ".join(x for x in a.split() if not gundelik(x, t) and lookup(x) is not REG[f])
    if f is None:
        if expr.is_expr(t) and not inst.find(t):          # BRK/B bir koddur, THYAO/XU100 oran
            return _q("DES", t), ()
        if re.search(r"[<>]", t):
            return _q("EQS", "", t), ()
        r = _sym(t, None, net)
        return (_q("DES", r["sym"]), ()) if r else (_q("FON", "", t), ()) if many and inst.guess(t, ("FON",)) else (None, ("yok", None, t))
    k = lookup(w[1]) if many and not c and (f in METIN or f == "EUB") and lookup(t.split()[0]) is REG[f] and inst.find(w[0]) else None
    if k and (k.kinds or k.code not in METIN and inst.find(w[0])["kind"] in (k.opt or ())):          # "MAC grafik", "altın VIOP", "euro VIOP": ekranın adı aynı zamanda bir sembol
        f, s, a = k.code, w[0], " ".join(t.split()[2:])
    elif not c and s and tr.fold(s).upper() in METIN and tr.fold(s) in (tr.fold(w[0]), tr.fold(w[-1])) and not inst.find(s):          # "bilanço KAP", "KAP FA"
        f, s, a = lookup(s).code, "", " ".join(x for x in t.split() if tr.fold(x) != tr.fold(s))
    F = REG[f]
    if s and not a and not c and (F.kinds or F.opt) and f not in METIN and not inst.find(s) and _borsa(s):          # “abd açığa satış”: ABD bir sembol değil ülkedir, ekran o ülke için yok
        return None, ("yok", None, t)
    if not c and a and not s and lookup(a) and lookup(a).code in METIN and tr.fold(t.split()[0]).upper() not in METIN | {f}:          # "temettü KAP": konu + ekran
        return _q(lookup(a).code, "", " ".join(t.split()[:-1])), ()
    if F.kinds:
        if not s:
            r = inst.find(cur) if cur else None
            if cur and (r and r["kind"] in F.kinds or F.expr_ok and expr.is_expr(cur)):
                return _q(f, cur, a), ()
            return (_q(f, "", a), ()) if F.default else (None, ("acik" if r else "gerek", F, r))
        if a and all(tr.fold(x) in DOLGU or tr.fold(x) in ("zaman", "analiz", "analizi") for x in a.split()):          # “thyao temettü ne zaman”
            a = ""
        if F.expr_ok and expr.is_expr(s) and not inst.find(s):          # "BRK/B GP"
            return _q(f, s, a), ()
        r = inst.find(f"{s} {a}") if a and "W" in F.kinds else None                        # "IMOV EURO STOXX 50": adı birden çok sözcük olan endeks
        if r and r["kind"] == "W":
            return _q(f, r["sym"]), ()
        r = inst.guess(f"{s} {a}", ADLI) if a and not inst.find(s) else None               # "GP türk hava yolları": ad birden çok sözcük
        r, a = (r, "") if r and r["kind"] in F.kinds else (_sym(s, F.kinds, net), a)
        return (None, ("sembol", F, s)) if r is None else (None, ("tur", F, r)) if r["kind"] not in F.kinds else (_q(f, r["sym"], a), ())
    r = F.other(s or ("" if f in METIN else a))
    if r:
        return None, ("tur", F, r)
    if s and a and f not in METIN and all(tr.fold(x) in DOLGU or tr.fold(x) == "zaman" for x in a.split()):
        a = ""
    if F.opt and s and f not in METIN and not (f in LISTE and " " in s and all(inst.find(x) for x in s.split())):
        r = _sym(s, F.opt, net)
        if r and F.uni and r["sym"] in ("IDX:XU030", "IDX:XU100"):
            return _q(f, "", f"{r['code']} {a}".strip()), ()
        return (None, ("sembol", F, s)) if r is None else (None, ("tur", F, r)) if r["kind"] not in F.opt else (_q(f, r["sym"], a), ())
    if F.opt and (s or a) and not (f in METIN and " " in (s or a)):          # serbest metin alan ekranda yalnız tek sözcük şirket adı sayılır
        x = s or a
        r = None if inst.find(x.split()[0]) or f in YERLI and tr.fold(x) in DUNYA.alias or f == "N" and tr.fold(x) in KONU or re.search(r"[\d=]", x) or f in METIN and (phrase(x) or not s and f not in ("KAP", "N", "COMP", "CORR")) else inst.guess(x, tuple(k for k in F.opt if k in inst.STOCKS))
        if r:
            return _q(f, r["sym"], a if s else ""), ()
    if not F.opt and many and not c and not lookup(t.split()[0]) and inst.guess(t, ("FON",)):          # "ak portföy" bir fon şirketidir
        return _q("FON", "", t), ()
    return _q(f, s or "", a), ()


def _spans(t: str) -> Iterator[str]:
    """Sözün içindeki ekran adı koda çevrilir: "garanti hedef fiyat" → "garanti ANR", "thyao grafiği" → "thyao GP"."""
    w = t.split()
    for n in range(len(w) - 1, 0, -1):
        for i in range(len(w) - n + 1):
            f = REG.get(phrase(" ".join(w[i:i + n])))
            if f and (f.kinds or f.opt):
                yield " ".join(w[:i] + w[i + n:]) + " " + f.code


def solve(text: str, cur: str = "", net: bool = True) -> dict:
    """Yazılan → {"fn","s","a"}; anlaşılmazsa {"msg","hint","items"}. cur: paneldeki sembol. net: listede olmayan yabancı kod ağdan sorulsun mu."""
    t = " ".join((text or "").split())
    q, why, x = _coz(t, cur, net)
    return q or refuse(why, x, cur, t)


def _coz(t: str, cur: str, net: bool) -> Tuple[Optional[dict], tuple, str]:
    """(komut, neden, çözülen yazı). Seçili dilden çevrilmiş hali önce denenir; olmazsa yazıldığı gibi."""
    x = _cevir(t)
    if x != t and " " not in x and gundelik(x, t):          # “is it on”: geriye kalan “it” bir hisse kodu değil
        x = t
    e = _ingilizce(t) if x == t else ""
    if e:
        q, why = _solve(e, cur, False)
        if q or why[0] in ("secenek", "tur"):
            return q, why, e
    q, why = _solve(x, cur, net and x == t)
    e = _ingilizce(t, False) if x == t and not q and why[0] in ("yok", "sembol") else ""
    if e and e != t:                                      # “cheap german stocks”: Türkçe okunuşu bir şey söylemedi
        z = _solve(e, cur, False)[0]
        if z:
            return z, (), e
    if q or x == t or why[0] in ("secenek", "tur"):          # soru anlaşıldı: ekranı yok ya da birden çok
        return q, why, x
    q, w = _solve(t, cur, net)
    return (q, w, t) if q or why[0] == "yok" else (None, why, x)


def _solve(t: str, cur: str, net: bool) -> Tuple[Optional[dict], tuple]:
    if t.endswith("?") and len(t) > 1 and lookup(t[:-1].split()[-1] if t[:-1].split() else ""):          # "GP?"
        return _q("HELP", "", t[:-1].strip()), ()
    t = _kod(t)
    w = tr.fold(t).split()
    if len(w) == 2 and w[1] in DUNYA.alias and lookup(w[0]) in (REG["MKT"], REG["TOP"], REG["BORS"]):          # tek borsanın ekranı; bütün dünyanın özeti BORS'tadır
        return _q("BORS", "", ""), ()
    q = _soru(t, net)
    if q:
        return (q, ()) if "fn" in q else (None, q["neden"])
    q, why = _exact(t, cur, net)
    if q:
        return q, ()
    if why[0] in ("yok", "sembol"):
        kes, left, sade_ = " ".join(re.sub(r"['’]\w+", "", t).split()), _bare(t), niyet.cumlesiz(_bare(t))
        for u in dict.fromkeys(x for x in (kes, *_spans(kes), left, *_spans(left), sade_, *_spans(sade_)) if x and x != t):
            q, _ = _exact(u, cur, False)
            if q and (q["fn"] not in METIN or phrase(u) or inst.find(q["s"])):          # serbest metin alan ekran, yazılanı anladığını göstermez
                return q, ()
        w = t.split()
        i = next((i for i in (len(w) - 1, 0) if len(w) > 1 and phrase(w[i]) == "N"), None)
        if i is not None:                           # “abd enflasyon haberleri”: konu bir sembol değil, haberlerde aranır
            return _q("N", "", " ".join(w[:i] + w[i + 1:])), ()
        rs = _yanyana(w) if 1 < len(w) < 5 and not any(tr.fold(x) in DOLGU or lookup(x) or gundelik(x, t) for x in w) else []
        if len({r["sym"] for r in rs}) > 1:           # “garanti akbank”: yan yana iki ad
            return _q("COMP", "", " ".join(dict.fromkeys(_kisa(r) for r in rs))), ()
    return None, why


# -- soru ve karşılaştırma kalıpları --
_NEDIR = re.compile(r"(.+?) (?:nedir|ne demek|ne ise yarar|ne anlama gelir|nasil hesaplanir|nasil okunur)")
_KACA = re.compile(r"(.+?) (?:kac|ne kadar) (dolar|usd|euro|avro|eur|sterlin|gbp|tl|lira|para)(?: eder| ediyor| oldu| yapar)?")
_NIYE = re.compile(r"(.+?) (?:neden|niye|nicin)(?: .+)?")
_SONRA = re.compile(r"(.+?) (?:yukselir|duser|artar|cikar|iner|alinir|satilir|alayim|satayim|alinmali|satilmali|al|sat|ne olur|kac olur)(?: mi| mu)?(?: (?:sat|al|yoksa duser|yoksa yukselir) (?:mi|mu))?")
_SURE = re.compile(r"(.+?) (?:son |bu |gecen )?(?:\d+ )?(gun|hafta|ay|yil)(?:luk|lik|da|de|dan|den|ki|i|in)*(?: .*)?")
_ARA = re.compile(r"\b(?:(?:bu|son|gecen) )?(?:(\d+) )?(gun|hafta|ay|yilbasi|yil)\w*(?: beri)?")
_HAREKET = re.compile(r"\b(?:en|cok|fazla|az|hisse\w*|yuksel\w*|dusen\w*|dusus\w*|kazand\w*|kaybet\w*|artan\w*|gerile\w*)\b")
_SAAT = {"acik", "kapali", "acildi", "kapandi", "aciliyor", "kapaniyor", "acilir", "kapanir", "acilacak", "kapanacak", "tatil", "tatiller", "tatilleri"}
_SORU = _SAAT | set("kacta ne zaman saat saati saatleri su an bugun yarin simdi hafta sonu resmi hangi gun gunler mi mu".split())
_KIYAS = set("vs vs. versus ve ile veya ya da yoksa mi mu hangisi daha iyi karli karsi".split())
KIYAS = {"borsa": "IDX:XU100", "mevduat": "MAC:MEVDUAT", "faiz": "MAC:MEVDUAT", "enflasyon": "MAC:TUFE", "konut": "MAC:KONUT", "ev": "MAC:KONUT"}          # sembol adı olmayan yatırım adları
EKO = {"enflasyon": "enflasyon", "faiz": "politika faizi", "buyume": "büyüme", "issizlik": "işsizlik", "borc": "borç", "gsyh": "GSYH", "gelir": "kişi başı gelir", "nufus": "nüfus", "cari": "cari denge", "butce": "bütçe", "ekonomi": "", "makro": ""}          # ülke adının yanında ülke sayfasını açan sözler
TEKNIK = {"rsi", "macd", "bollinger", "destek", "direnc", "trend", "stokastik", "ortalama", "ortalamasi", "ortalamalar", "gostergeler", "gosterge", "hareketli"}
MALI = {"kar", "kari", "net kar", "net kari", "karliligi", "ciro", "cirosu", "satis", "satislari", "gelir", "geliri", "gelirleri", "borc", "borcu", "borclari", "nakit akisi", "ozkaynak", "ozkaynagi"}          # şirket adından sonra mali tabloyu açan sözler
KOL = {"banka": "Banka", "bankacilik": "Banka", "yazilim": "Yazılım", "cip": "Yarı iletken", "yari iletken": "Yarı iletken", "otomotiv": "Otomobil", "otomobil": "Otomobil", "araba": "Otomobil", "ilac": "İlaç", "savunma": "Havacılık ve savunma", "savunma sanayi": "Havacılık ve savunma",
       "havacilik": "Havacılık ve savunma", "havayolu": "Hava yolu", "hava yolu": "Hava yolu", "petrol": "Petrol, gaz ve yakıt", "sigorta": "Sigorta", "maden": "Maden ve metal", "madencilik": "Maden ve metal", "celik": "Maden ve metal", "gida": "Gıda", "telekom": "Telekom",
       "kimya": "Kimya", "biyoteknoloji": "Biyoteknoloji", "internet": "İnternet hizmetleri", "elektrik": "Elektrik üretimi", "insaat": "İnşaat ve mühendislik", "luks": "Giyim ve lüks ürünler"}
SEKTOR = {"teknoloji": "Teknoloji", "enerji": "Enerji", "saglik": "Sağlık", "finans": "Finans", "sanayi": "Sanayi", "gayrimenkul": "Gayrimenkul", "gyo": "Gayrimenkul", "iletisim": "İletişim", "malzeme": "Malzeme", "tuketim": "Temel tüketim"}


def _kisa(r: dict) -> str:
    """Komutta görünecek kod; aynı kod başka bir şeyi açıyorsa türüyle: SAP ABD'dekidir, US:SISE."""
    return r["code"] if (inst.find(r["code"]) or {}).get("sym") == r["sym"] else r["sym"]


def _yanyana(w: List[str]) -> List[dict]:
    """Yan yana yazılan adların sembolleri: “apple microsoft”, “türk hava yolları pegasus”. Biri bile tanınmazsa boş; ad baştan yazılmış olmalı, “asels kar”daki kâr bir şirket değildir."""
    def bul(x: str) -> Optional[dict]:
        r = inst.guess(x, ADLI) if len(x) > 3 else None
        return r if r and tr.fold(r["name"] or "").startswith(tr.fold(x)) else None
    out, i = [], 0
    while i < len(w):
        for n in range(min(4, len(w) - i), 0, -1):
            x = " ".join(w[i:i + n])
            r = inst.get(KIYAS.get(tr.fold(x), "")) or (inst.find(x) if len(x) > 1 else None) or bul(x)
            if r:
                out.append(r)
                i += n
                break
        else:
            return []
    return out


def _kur(a: str, b: str) -> Optional[dict]:
    """İki para: “euro dolar”, “dolar yen” → parite. Listede ters yazılanı varsa o."""
    return next((_q("DES", f"FX:{x}{y}") for x, y in ((a, b), (b, a)) if a != b and inst.get(f"FX:{x}{y}")), None)


def _terim(t: str) -> bool:
    """Yardımdaki terimler sözlüğünde var mı: F/K, RSI, beta."""
    from . import yardim          # yardım da bu dosyayı kullanır
    k = _sik(t)
    return any(k == _sik(x) for _, ts in yardim.TERMS for ad, _, _, es in ts for x in (ad, re.sub(r"\(.*", "", ad), *(y for y in ad.split() if len(y) > 4), *es.split(), es))


def _bist(t: str) -> Optional[dict]:
    """Borsa İstanbul endeksinin tam adı: “bist banka”, “bist sınai”"""
    s = tr.fold(t)
    return next((x for x in inst.search(t, 8, ("IDX",)) if tr.fold(x["name"] or "") == s), None) if s.startswith("bist ") else None


def _soru(t: str, net: bool = False) -> Optional[dict]:
    """Gündelik soru ve karşılaştırmalar: “beta nedir”, “apple kaç dolar”, “sasa neden düşüyor”, “thyao mu pgsus mu”, “londra açık mı”, “almanya enflasyonu”, “abd teknoloji hisseleri”, “apple f/k”."""
    m = re.fullmatch(r"(\w{2,8}) ?/ ?(\w{2,8})", t)
    if m:                                            # “eur/usd”, “dolar/yen”; “THYAO/XU100” orandır
        return _kur(*(PARA.get(tr.fold(x)) or tr.upper(x) for x in m.groups()))
    w = [x for x in (re.sub(r"['’]\w+", "", x).strip("?!.,") for x in t.split()) if x]
    if len(w) == 1 and len(t) > 3 and not lookup(t) and not phrase(t) and not inst.find(t) and _terim(t):
        return _q("HELP", "", t)
    if len(w) < 2 or re.search(r"[<>=]", t) or w[-1] in REG or phrase(t, False):
        return None
    f = [tr.fold(x) for x in w]
    s, sol = " ".join(f), lambda m: " ".join(w[:len(m[1].split())])
    m = _NEDIR.fullmatch(s)
    if m:
        x = sol(m)
        r = None if _terim(x) or lookup(x) or phrase(x) and tr.fold(x).upper() not in inst.ALIAS else inst.find(x) or inst.guess(x, ("EQ", "US", "INT", "CRY", "CMD"))
        return _q("DES", r["sym"]) if r else _q("HELP", "", x)
    r = _bist(t)
    if r:                                            # “bist banka”
        return _q("DES", r["sym"])
    if f[0].upper() in REG:                          # “KAP geri alım”, “NOT thyao neden aldım”: ekranı kendisi seçmiş
        return None
    y = None if _uyeli(t) else niyet.bak(w, f, lambda x: None if _borsa(x) else _bist(x) or _sym(x, None, net))
    if y:                                            # “apple ucuz mu”, “faiz artarsa ne olur”
        q, why = _exact(y.komut, "", net) if y.komut else (None, ("secenek", None, y.secenek))
        return q or {"neden": why}
    b = _bare(t)
    if b != t and phrase(b, False):                  # “altın yorumları”
        return _exact(b, "", False)[0]
    p = [PARA.get(x) for x in f if not x.startswith(("parite", "kur"))]
    if len(p) == 2 and all(p):
        return _kur(p[0], p[1])                      # type: ignore[arg-type]
    m = _ARA.search(s)
    if m and re.search(r"\b(?:yuksel|dusen|dusus|kazand|kaybet|artan|gerile)", s):          # “bu hafta en çok yükselenler”, “abd yılbaşından beri kazandıranlar”
        k = " ".join(x for x in _HAREKET.sub("", s[:m.start()] + s[m.end():]).split() if x not in DOLGU)
        if k in ("fon", "fonlar", "fonu"):
            return _q("FON")
        e = _endeks(k) if k else None
        y = DUNYA if k in ("dunya", "dunyada", "dunyanin") else _borsa(k) if k else borsa.need("TR")
        if e or y:
            z = {"gun": "", "hafta": "hafta", "ay": "3 ay" if m[1] == "3" else "ay", "yilbasi": "yılbaşı"}.get(m[2], "yılbaşı" if "bu yil" in s else "1 yıl")
            return _q("MOST", "", " ".join(x for x in (e[0] if e else "" if y.id == "TR" else "DÜNYA" if y == DUNYA else tr.upper(y.country), z) if x))
    m = _KACA.fullmatch(s)
    if m:
        x = PARA.get(m[1])
        r = inst.find(f"{(_sym(sol(m), ('IDX',), False) or {}).get('code')}USD") if m[2] in ("dolar", "usd") else None          # “bist 100 kaç dolar”
        y, p = _sym(sol(m), ("CMD", "CRY"), False) if not x and not ev.ev().bist else None, PARA.get(m[2])
        if y and y["kind"] in ("CMD", "CRY") and y["code"].endswith("USD") and p and p != "USD":          # Almanya'dan “altın kaç euro”: ons dolarladır, kura bölünür
            z = next((z for z in (f"/{p}USD", f"*USD{p}") if inst.get("FX:" + z[1:])), "")
            return _q("GP", y["code"] + z)
        return _kur(x, PARA[m[2]]) if x and m[2] in PARA else _q("GP", r["sym"]) if r else None if re.search(r"\d", m[1]) else _exact(sol(m), "", False)[0]
    k = [x for x, y in zip(w, f) if y not in _KIYAS and not y.startswith(("karsilastir", "kiyasla"))]
    if len(k) > 1 and (any(y in ("vs", "vs.", "versus") or y.startswith(("karsilastir", "kiyasla")) for y in f) or sum(y in ("mi", "mu") for y in f) > 1 or "yoksa" in f):
        rs = _yanyana(k)
        if len(rs) > 1:
            return _q("COMP", "", " ".join(dict.fromkeys(_kisa(r) for r in rs)))
    m = _NIYE.fullmatch(s)
    y = _borsa(" ".join(x for x in sol(m).split() if not _stems(tr.fold(x)) & _BORSA)) if m and not _uyeli(t) else None
    if y:                                            # “japonya borsası neden düştü”: ana endeksinin üyeleri
        return _q("GUN") if y.id == "TR" else _q("IMOV" if any(ix.w == y.idx for ix in uyelik.indexes(y.id)) else "N", y.idx) if y.idx else _q("MKT", "", "m=" + y.id)
    r = (_bist(sol(m)) or _sym(sol(m), None, net)) if m else None
    if r:                                            # endekste üyelerin katkısı, ötekilerde haberler
        return r["kind"] in ("IDX", "W") and _uyeli(t) or _q("N" if r["kind"] in (REG["N"].opt or ()) else "DES", r["sym"])
    m = _SONRA.fullmatch(s)
    r = _sym(sol(m), None, net) if m else None
    if r:                                            # program tahmin yürütmez: beklentileri ve analist görüşlerini gösteren ekran açılır
        return _q("ANR", r["sym"]) if r["kind"] == "EQ" else _q("ECFC") if r["sym"] in ("FX:USDTRY", "FX:EURTRY") else _exact(sol(m), "", False)[0]
    if _SAAT & set(f):
        k = [x for x, y in zip(w, f) if y not in _SORU and not _stems(y) & _BORSA]
        y = _borsa(" ".join(k)) if k else None
        return _q("BORS") if not k else (_q("TOP") if y.id == "TR" else _q("MKT", "", "m=" + y.id)) if y else None
    e = next((x for x in f for x in [next((y for y in _stems(x) if y in EKO), "")] if x), "")
    if e:
        k = [x for x, y in zip(w, f) if not _stems(y) & (EKO.keys() | {"reel", "oran", "acik", "denge", "veri", "milli", "kisi", "basi", "politika", "yillik"}) and y not in DOLGU]
        if k and all(_stems(tr.fold(x)) & {"hangi", "ulke", "dunya", "en", "yuksek", "dusuk", "cok", "az", "gore", "sirala", "siralama"} for x in k):
            return _q("WECO", "", "reel faiz" if e == "faiz" and "reel" in f else EKO[e]) if any(_stems(tr.fold(x)) & {"ulke", "dunya"} for x in k) else None
        z = list(k)
        us = ulke.ayikla(z) if k else []
        if us and not z:
            ad = [ulke.hepsi()[u].ad for u in us]
            return (_exact(" ".join(x for x in w if x not in k), "", False)[0] or _q("MAC")) if us == ["TUR"] else _q("WECO", "", " ".join(ad))
    at = next(((n, i, y) for n in (3, 2, 1) for i in range(len(w) - n + 1) if not _degil.search(" ".join(w[max(0, i - 1):i + n])) for y in [DUNYA if " ".join(f[i:i + n]) in ("dunya", "dunyanin", "dunyada", "dunyadaki") else _borsa(" ".join(w[i:i + n]))] if y), None)
    if re.fullmatch(r"en (?:buyuk|degerli)(?: \d+)?(?: (?:hisse|sirket)\w*)?", s):          # “en büyük 10 şirket”
        return _q("MKT")
    if at:                                           # “abd teknoloji hisseleri”, “dünyanın en değerli şirketleri”
        n, i, y = at
        left = " ".join(f[:i] + f[i + n:])
        if _SAYFA.search(left) and "sektor" not in left:
            return _q("EQS", "", "DÜNYA mcap>100mr") if y == DUNYA else _q("TOP") if y.id == "TR" else _q("MKT", "", "m=" + y.id)
        q = _exact(left, "", False, False)[0] if y == DUNYA and left else None
        if q and not q["s"] and q["fn"] in ("RRG", "BRD", "MOST", "IMAP"):          # “dünya piyasa genişliği”
            return _q(q["fn"], "", f"DÜNYA {q['a']}".strip())
        left = " ".join(x for x in left.split() if not _stems(x) & _BORSA and x != "sektoru")
        q = _kosul(left)
        if q:                                     # “abd hisseleri F/K 10 altındakiler”
            return _q("EQS", "", f"{'DÜNYA' if y == DUNYA else '' if y.id == 'TR' else tr.upper(y.country)} {q}".strip())
        q = f'kol="{KOL[left]}"' if left in KOL else f'sektor="{SEKTOR[left]}"' if left in SEKTOR else "dy>4 & fk>0" if "temettu" in left else ""
        if (q or "ucuz" in left.split()) and (y == DUNYA or y.id != "TR"):          # EQS'in kendi başlangıcı ucuz ve kârlı şirketlerdir
            return _q("EQS", "", f"{'DÜNYA' if y == DUNYA else tr.upper(y.country)} {q}".strip())
    elif f[-1].startswith(("hisse", "sirket")) and " ".join(f[:-1]) in KOL and not phrase(" ".join(w[:-1])):          # Borsa İstanbul'da sektörü olmayan kol: “petrol şirketleri”
        k = KOL[" ".join(f[:-1])]
        return _q("EQS", "", ("" if yurtdisi.gics_say(k) > 2 else "DÜNYA ") + f'kol="{k}"')
    for n in range(min(4, len(w) - 1), 0, -1):       # “apple piyasa değeri”, “thyao rsi”, “garanti f/k”
        son = " ".join(f[-n:])
        if not (set(son.split()) <= TEKNIK or son in MALI or _alanlar().get(_sik(son))) or phrase(" ".join(w[-n:])) or lookup(" ".join(w[-n:])):
            continue
        r = _sym(" ".join(w[:-n]), None, net)
        if r and r["kind"] in inst.STOCKS + ("ETF",):
            return _q("TA" if set(son.split()) <= TEKNIK else "FA" if son in MALI and r["kind"] != "ETF" else "DES", r["sym"])
    m = _SURE.fullmatch(s)
    r = _sym(sol(m), None, net) if m else None
    if r and r["kind"] in (REG["GP"].kinds or ()):          # “thyao bu yıl”, “dolar son 5 yıl”, “apple haftalık”
        return _q("GP", r["sym"], {"haftalik": "hafta", "aylik": "ay"}.get(f[-1], ""))
    m = re.fullmatch(r"(.+?) (?:19|20)\d\d", s)
    if m:                                            # “halka arz 2027”, “dolar 2020”
        q = _exact(sol(m), "", False)[0]
        return _q("GP", q["s"]) if q and q["fn"] == "DES" and q["s"] else q if q and phrase(sol(m)) else None
    return None


# -- anlaşılmayınca --
def _near_fn(word: str, r: Optional[dict] = None, n: int = 3) -> List[Fn]:
    """Yazımı en yakın ekranlar: GPP → GP, grafk → GP, temetü → DVD"""
    w = tr.fold(word).upper()
    c = {k: f for f in REG.values() if not r or _yol.calisir(f, r) for k in (f.code, *(tr.fold(a).upper() for a in f.alias), *(_ad(f)[0].upper().split() if dil.komutlar() else ()))}
    xs = {k for k in c if len(k) > 1 and (w.startswith(k) or len(w) > 1 and k.startswith(w))} | set(difflib.get_close_matches(w, c, 8, 0.6 if len(w) < 5 else 0.72))
    return list(dict.fromkeys(c[k] for k in sorted(xs, key=lambda k: (-difflib.SequenceMatcher(None, w, k).ratio(), k))))[:n]


def row(cmd: str, tag: str = "", name: str = "") -> dict:
    """Komut satırının altındaki liste satırı. cmd çalıştırılan, code gösterilen."""
    f, s, a = parse(cmd)
    F, r = REG[f or "DES"], inst.find(s) if s else None
    b = borsa.get(a[2:]) if F.code == "MKT" and a.startswith("m=") else None
    if b:
        return {"cmd": cmd, "code": F.code, "name": f"{b.country} borsası", "tag": tag or b.name}
    s = (r or {}).get("code") or s or ""
    code = s if r and F.code == "DES" else goster(" ".join(x for x in (s, F.code, a) if x))
    return {"cmd": cmd, "code": code, "name": name or " · ".join(x for x in ((r or {}).get("name"), None if r and F.code == "DES" else F.title) if x), "tag": tag or (inst.tag(r) if r and F.code == "DES" else "")}


def _ornekler(F: Any) -> List[str]:
    """Sembol isteyen ekranın tıklanabilir örnekleri: kullanıcının ülkesinin hissesi, endeksi ve kuru; ekran yalnız BIST'le çalışıyorsa oradan."""
    e, h = ev.ev(), ev.hisse()
    xs = ["EQ:THYAO", "IDX:XU100", "FX:USDTRY", "EQ:GARAN"] if e.bist else [h["sym"], ev.endeks(), "FX:EURUSD", "US:AAPL" if h["code"] != "AAPL" else "US:MSFT", "EQ:THYAO", "EQ:GARAN"]
    rs = [r for r in map(inst.get, xs) if r and r["kind"] in F.kinds]
    rs = rs if e.bist else [r for r in rs if r["kind"] != "EQ"] or rs
    ex = [F.ex] if F.ex.split()[-1:] == [F.code] and (e.bist or not rs) else []
    return list(dict.fromkeys(ex + [f"{r['code']} {F.code}" for r in rs]))[:3]


def refuse(why: tuple, t: str, cur: str = "", yazi: str = "") -> dict:
    """Neden açılmadığı ve tıklanabilir yakın seçenekler. yazi: kullanıcının yazdığı; t onun Türkçeye çevrilmiş hali olabilir."""
    k, F, x = why
    out: List[str] = []
    yazi = yazi or t
    if k not in ("gerek", "acik", "tur") and inst.listesiz(x if k == "sembol" else ""):
        msg, hint = inst.listesiz(x if k == "sembol" else yazi)
        return {"msg": msg, "hint": durgun() or hint, "items": []}
    h = {"code": "THYAO", "ad": "garanti"} if ev.ev().bist else ev.hisse()
    kod, ad = h["code"], tr.lower(h.get("ad") or gundelik_ad(h["sym"], h["name"] or "", h["code"]))
    msg, hint = f"“{tr.shorten(yazi, 40)}” anlaşılamadı", f"Şirketin kodunu ya da adını, istersen ardından ekranı yaz: {kod}, {ad} grafik, dolar."
    if k == "secenek":                              # anlaşıldı ama tek bir ekranın konusu değil
        msg, hint, out = f"“{tr.shorten(yazi, 40)}” tek bir ekranın konusu değil", "Hangisine bakmak istersin?", list(x)
    elif k in ("gerek", "acik"):
        ks = inst.kind_names(F.kinds)
        msg, hint = f"{F.code} ({F.title}) bir {' ya da '.join(ks) if len(ks) < 3 else 'sembol'} ister", f"Bu panelde {x['code']} açık; o {inst.kind_name(x)}." if k == "acik" else "Önce sembolü, sonra ekranın kodunu yaz."
        out = _ornekler(F) + ([GENEL[F.code]] if F.code in GENEL else [])
    elif k == "tur":
        ks = inst.kind_names(F.kinds or F.opt or ())
        msg = f"{F.code} ({F.title}) yalnız {' ve '.join(ks)} ile çalışır; {x['code']} {inst.kind_name(x)}" if len(ks) < 3 else f"{F.code} ({F.title}) {x['code']} ile açılmaz ({inst.kind_name(x)})"
        why, alt = F.only if F.only and x["kind"] in inst.FOREIGN else _yol.KAPSAM.get(F.code) or ("", "")
        hint = f"{why} {x['code']} için açabileceklerin:".strip()
        out = [f"{x['sym']} {f}" for f in dict.fromkeys((*alt.split(), *SIK)) if _yol.calisir(REG.get(f), x)][:5]
    elif k == "sembol":
        ks = F.kinds or F.opt
        near = inst.near(x, ks)
        msg, hint = f"“{tr.shorten(x, 40)}” diye bir sembol yok", "Bunu mu demek istedin?" if near else f"Kodunu ya da adını yaz: {kod}, {ad}, dolar."
        out = [f"{s} {F.code}" for s in near]
    else:
        w = t.split()
        for i in range(len(w) - 1, 0, -1):          # "THYAO GPP": sembol tanındı, ekran tanınmadı
            r = inst.find(" ".join(w[:i])) or inst.guess(" ".join(w[:i]), ("EQ",))
            if r and tr.fold(w[0]) not in DOLGU and not gundelik(w[0], t) and (r["kind"] not in inst.FOREIGN or w[0] == tr.upper(w[0])):
                near = _near_fn(w[i], r)
                msg, hint = f"“{tr.shorten(' '.join(w[i:]), 30)}” diye bir ekran yok", "Bunu mu demek istedin?" if near else f"{r['code']} için sık kullanılanlar:"
                out = [f"{r['sym']} {f.code}" for f in near] or [f"{r['sym']} {f}" for f in SIK if _yol.calisir(REG[f], r)][:4]
                break
        else:
            _hazir()
            out = [_soz[z] for z in difflib.get_close_matches(_yalin(yazi), _yazi, 2, 0.75)] + [f"{s} DES" for s in inst.near(t)]
            for f in _near_fn(t) if len(w) == 1 and len(t) > 2 else ():
                out.append(f"{cur} {f.code}" if f.kinds and (inst.find(cur) or {}).get("kind") in f.kinds else (_ornekler(f) or [f.code])[0] if f.kinds else f.code)
            out += [f"{s['sym']} DES" for s in inst.search(t, 4)] if len(t) > 2 else []
            b = next((b for z in w for b in [_borsa(z)] if b and b.id != "TR"), None) if len(w) > 1 else None
            if b:                                   # ülke tanındı, yanındaki ekran o ülke için yok
                hint = f"{b.country} için açabileceklerin:"
                out = [f"MKT m={b.id}"] + [f"{f} {tr.upper(b.country)}" for f in ("MOST", "IMAP", "EQS", "N")]
            if len(w) > 1 and not out:              # sözcüklerden biri tanıdık mı
                z0 = [z for z in w if tr.fold(z) not in DOLGU and not gundelik(z, t)]
                r = next((r for r in (_sym(z, None, False) for z in z0 if len(z) > 2 and not phrase(z)) if r), None)
                out = ([f"{r['sym']} {f}" for f in ("DES", "NEDEN" if "NEDEN" in REG else "N", "FA", "HVT", "RV") if r["kind"] in (REG[f].kinds or REG[f].opt or ())] if r else []) + [c for c in (phrase(z) for z in z0) if c][:3]
            if out and not b:
                hint = "Bunu mu demek istedin?"
    rows = {z["code"]: z for z in (row(c) for c in dict.fromkeys(out)) if z["name"]}
    if k == "tur" and F.opt:                        # sembolsüz hali BIST'in genelini gösterir; serbest metin alan ekranda yazılan sözcük de aranabilir
        rows[F.code] = row(f"{F.code} {x['code']}", name=f"“{x['code']}” geçen kayıtlar") if F.code in METIN else row(F.code, name=f"{F.title}, BIST geneli")
    return {"msg": msg, "hint": hint, "items": list(rows.values())[:6] + [{"cmd": "HELP " + yazi, "code": "HELP", "name": "Yardımda ara: " + tr.shorten(yazi, 30), "tag": ""}]}


def offers(F: Fn, s: str) -> dict:
    """Bağlantıdan ya da saklanan düzenden gelip açılamayan sembol için ekranda gösterilen açıklama ve seçenekler."""
    r = inst.find(s) if s else None
    x = refuse(("gerek", F, None) if not s else ("tur", F, r) if r else ("sembol", F, s), s)
    if r:                                           # sekmeler ve menü elin altında: ekranda en yakın iki seçenek, bir de sembolsüz hali yeter
        return dict(x, items=[{"cmd": z["cmd"], "code": z["code"], "name": z["label"]} for z in _yol.secenek(F.code, r)] + [z for z in x["items"] if z["cmd"].split()[0] == F.code])
    return dict(x, items=[z for z in x["items"] if z["code"] != "HELP"])


# -- yazarken --
def _rank(q: str, f: Fn) -> float:
    """Yazılan parça ekrana ne kadar yakın: 0 tam kod … 9 ilgisiz."""
    u, al, (ti, ta) = q.upper(), [tr.fold(a) for a in f.alias], _ad(f)
    return 0 if f.code == u else 0.5 if q in al else 2 if f.code.startswith(u) else 2.5 if any(a.startswith(q) for a in al) else 3 if any(x.startswith(q) for x in ti.split()) else 8 if len(q) > 2 and q in f"{ti} {ta}" else 9


def _fns(q: str, r: Optional[dict] = None) -> List[Tuple[float, Fn]]:
    fs = [(_rank(q, f) if q else 1, f) for f in REG.values() if not r or _yol.calisir(f, r)]
    return sorted((x for x in fs if x[0] < 9), key=lambda x: (x[0], SIK.index(x[1].code) if x[1].code in SIK else 99, x[1].code))


def _places(q: str) -> List["borsa.Borsa"]:
    """Ülkesinin, şehrinin ya da borsasının adı böyle başlayanlar."""
    ad = lambda b: _yalin(dil.t(b.country))
    return [b for b in borsa.every() if any(x.startswith(q) for x in (ad(b), *ad(b).split(), *b.alias, *(y.strip() for y in tr.fold(b.name).split(","))))]


def suggest(text: str, cur: str = "") -> dict:
    """Yazarken çıkan öneriler. İlk satır (tag “Enter”) seçim yapmadan Enter'a basınca açılacak olandır."""
    t, bit = " ".join((text or "").split()), (text or "").endswith(" ")
    if not t:
        return {"items": []}
    (go, why, ceviri), w, xs = _coz(t, cur, False), _kod(t).split(), []
    if go:
        c = " ".join(z for z in (go["s"], go["fn"], go["a"]) if z)
        x = row(c if go["fn"] == "MKT" else f"{go['s']} {go['fn']}".strip())
        xs.append((-1, {"cmd": c, "code": x["code"] if go["fn"] == "DES" else go["fn"], "name": " · ".join(z for z in (x["name"], "" if go["fn"] == "MKT" else goster(f"{go['fn']} {go['a']}")[len(go["fn"]) + 1:]) if z), "tag": "Enter", "run": t}))
        if go["fn"] == "MKT" and go["a"][2:]:          # ülke yazıldı: o borsanın öteki ekranları
            b = borsa.need(go["a"][2:])
            xs += [(1.1, {"cmd": f"{f} {tr.upper(b.country)}", "code": f, "name": REG[f].title, "tag": b.country}) for f in ("MOST", "IMAP", "EQS", "N")]
    head, last = (w, "") if bit else (w[:-1], _yalin(w[-1]))
    F, r = lookup(w[0]), None
    line = lambda sym, code, f: {"cmd": f"{sym} {f.code}", "code": f.code, "name": f.title, "tag": code}
    if head and not (F and len(head) == 1 and tr.fold(w[0]).upper() not in inst.ALIAS):          # "altın" hem ekranın hem sembolün adıdır
        r = inst.find(" ".join(head)) or inst.guess(" ".join(head), ADLI)
    if F and F.code == "HELP" and (len(w) > 1 or bit):
        xs += [(n, {"cmd": "HELP " + f.code, "code": f.code, "name": f.title, "tag": "yardım"}) for n, f in _fns(_yalin(" ".join(w[1:])))[:10]]
    elif r:
        xs += [(n, line(r["sym"], r["code"], f)) for n, f in _fns(last, r)[:12]]
    elif F and (len(w) > 1 or bit) and (F.kinds or F.opt):
        q = " ".join(w[1:])
        xs += [(1, {"cmd": f"{s['sym']} {F.code}", "code": s["code"], "name": s["name"], "tag": s["tag"]}) for s in (inst.search(q, 10, F.kinds or F.opt) if q else ())]
    elif F and F.code in YERLI and (len(w) > 1 or bit) and not _coz(" ".join(w[1:]), "", False)[0]:
        xs += [(1, {"cmd": f"{F.code} {tr.upper(b.country)}", "code": F.code, "name": b.country, "tag": b.name}) for b in _places(_yalin(" ".join(w[1:])))[:10]]
    else:
        q, now = _yalin(t), (inst.find(cur) or {}) if cur else {}
        if len(w) == 1:
            xs += [(n, line(now["sym"], now["code"], f) if now.get("kind") in (f.kinds or ()) else {"cmd": f.code, "code": f.code, "name": f.title, "tag": "ekran"}) for n, f in _fns(q)[:8]]
        _hazir()
        for p in sorted(_yazi, key=len) if len(q) > 1 else ():
            c = _ulkede(_soz[p])
            if p.startswith(q) or len(q) > 2 and " " + q in p:
                f, s, a = parse(c)
                k = inst.find(s) if s else None
                xs.append((2.6 if p.startswith(q) else 5, {"cmd": c, "code": k["code"] if k and f == "DES" else f, "name": (k or {}).get("name") or REG[f].title, "tag": _yazi[p]}))
        for b in _places(q)[:4] if len(q) > 1 else ():
            xs.append((2.4, row(f"MKT m={b.id}") if b.id != "TR" else dict(row("TOP"), name="Türkiye borsası")))
        deep = {"EQ": 1.5, "IDX": 4, "FX": 4, "W": 4, "CMD": 4, "RT": 4, "CRY": 4, "MAC": 4.5, "ETF": 6, "FON": 7}
        yurt = ev.ev().bist
        for s in inst.search(t, 12, tuple(k for k in inst.KINDS if k not in inst.FOREIGN)) + inst.search(t, 8 if yurt else 12, inst.FOREIGN):          # binlerce yabancı ad ile yerli sonuçlar birbirini listeden atmasın
            v = s["lvl"]
            if s["kind"] in inst.FOREIGN or not yurt and s["kind"] == "EQ":
                n = (1 if v < 1 else 3.8 if v < 3.5 else 6.2 if v < 4.45 else 7.5) + (0 if yurt else v / 100)                   # büyük şirket, adı böyle başlayan küçükler, içinde geçenler
            else:
                n = 1 if v < 1 else deep.get(s["kind"], 9) + (0 if v < 2 or s["kind"] != "EQ" else 0.8 if v < 4 else 3.5)
            xs.append((n, {"cmd": s["sym"] + " DES", "code": s["code"], "name": s["name"], "tag": s["tag"] if s["active"] else "işlem görmüyor"}))
        xs += [(1.3, row(s + " DES")) for s in (inst.dropped(t) if len(w) == 1 else ())]          # “aple” gerçek bir kod; ama bir harfi eksik Apple da olabilir
    if not xs and len(t) > 2:
        x = refuse(why, ceviri, cur, t)
        return {"msg": x["hint"] if len(x["items"]) > 1 else x["msg"], "items": x["items"]}
    out: Dict[str, dict] = {}
    for _, x in sorted(xs, key=lambda z: z[0]):
        f, s, a = parse(x["cmd"])
        k = f"{(inst.find(s) or {}).get('sym') or s if s else ''} {f} {tr.fold(a)}"
        if k not in out and len(out) < 14:
            out[k] = dict(x, cmd=x.pop("run", x["cmd"]))
    return {"items": list(out.values())}

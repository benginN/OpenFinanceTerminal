"""Yardım. HELP rehberi, her ekranın kendi yardımı ve arama buradan çıkar; bütün metinler bu dosyadadır.

Yeni ekran ekleyen SCREENS'e bir kayıt yazar:
    "GP": dict(what="Ne gösterir, bir iki cümle.", read=[("Ekrandaki ad", "nasıl okunur"), …], opts=[("Denetimin ekrandaki adı", "ne yapar"), …],
               yab="ABD ve dünya hisselerinde ne değişir.", care="Yanıltabilecek şey.", see="TA HP", demo=[("THYAO GP hafta", "ne göreceksin"), …])
Adı olmayan denetim (sekme satırı) seçenekleriyle yazılır: "Özet · Gelir tablosu". Aynı açıklamayı paylaşan denetimler de " · " ile birleştirilir.
Ters tırnak içindeki komut ekranda tıklanır: `THYAO GP`. yab, hem BIST hem yabancı hisse kabul eden ekranlarda yazılır. Kaydı olmayan ekranı, çalışmayan komutu tests/test_yardim.py; ekranda olmayan denetim adını _gez.py yakalar.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .. import AD, DESTEK, SAYFA, VERSION, dil
from ..core import kaynak, settings, tr
from ..model import ev, inst
from . import GROUPS, REG, Fn, action, fn, lookup
from . import _karsila as G
from . import _kaynaksec
from . import _komut as K
from . import ui as U

ORNEK = "THYAO"                                    # metinlerdeki örnek hisse; ekran bir hisseyle açıkken onun, yoksa kullanıcının ülkesinin hissesi (ev.hisse) yazılır
SCREENS: Dict[str, dict] = {
    # -- hisse --
    "DES": dict(
        what="Bir sembolün kimliği ve bugünkü hâli: fiyat, değerleme, bilanço özeti, puan, son bildirimler. Kodu ya da adı yazıp Enter'a basınca bu ekran açılır.",
        read=[("F/K", "Fiyat/kazanç oranı: piyasa değeri, son 12 ayın net kârının kaç katı. Alttaki sayı sektörün medyanıdır, yani ortadaki şirketin değeri."),
              ("PD/DD", "Piyasa değeri ÷ defter değeri (özkaynak). 1'in altındaysa borsa şirkete muhasebedeki değerinden az biçiyor."),
              ("ROE", "Özkaynak kârlılığı: net kâr ÷ ortalama özkaynak. PD/DD ile birlikte bak; kârlı şirketin pahalı görünmesi olağandır."),
              ("Getiri", "Aynı süreyi TL, dolar, gram altın, enflasyon ve XU100 karşısında gösterir. TL'de artıda olan hisse “Reel” satırında ekside olabilir."),
              ("Fiyat grafiği", "Başlığında görünen aralığın değişimi, yanında endeksin aynı aradaki değişimi yazar. İki gün arasını sürükleyince arası ölçülür. Alttaki işaretler olaylardır: T temettü, S sermaye işlemi ya da bölünme, B bilanço günü, E endeks değişikliği, ▲▼ sert gün."),
              ("En büyük 10 üyenin payı", "Bir dünya endeksini açınca gelir (`SPX`, `DAX`): endeksin yüzde kaçı on şirkete bağlı. “Medyan 1 yıl” endeksin kendi getirisinin çok altındaysa yükselişi birkaç büyük hisse taşımıştır.")],
        care="Çeyreklik özet enflasyondan arındırılmıştır; haberlerde geçen rakamdan farklı olması bundandır. Endekste bilanço yerine üyeler, kurda aynı gruptaki paralar gelir.",
        opts=[("Gösterim", "Yalnız ekonomi serisi açıkken: düzey, yıllık değişim, reel değer."), ("Para", "Yalnız yabancı borsa fonu açıkken: getirinin dolar, TL ya da fonun kendi parasıyla gösterilmesi.")],
        yab="Kutulardaki “benzerleri” sayısı, dünyada aynı işi yapan şirketlerin medyanıdır. Büyüme nominaldir. “Borsa ve saat” o borsanın kendi saatinle ne zaman açıldığını yazar. KAP, ortaklık ve yabancı payı yalnız BIST'te vardır; tanıtım yazısı İngilizcedir.",
        see="GP FA RV SKOR KAP", demo=[("THYAO", "hisse özeti"), ("XU100", "endeks: üyeler ve puan katkıları"), ("DAX", "dünya endeksi ve üyeleri"), ("dolar", "dolar/TL kuru")]),
    "GP": dict(
        what="Fiyat grafiği. Her mum bir günü anlatır: kalın gövde açılış ile kapanış arasıdır, ince çizgiler günün en yükseği ile en düşüğüdür.",
        read=[("Göstergeler", "Açılışta hacim, 50 ve 200 günlük ortalama gelir. Fiyatın 200 günlük ortalamanın üstünde kalması uzun vadeli yükseliş eğilimi sayılır. Çipe tıklayınca gün sayısı değişir, × kaldırır."),
              ("Karşılaştır", "Kutuya sembol yazıp Enter'a bas (XU100, GARAN): hepsi aynı noktadan başlayan yüzde çizgisine döner."),
              ("+ BIST 100", "Hissenin kendi borsasının endeksini tek tıkla aynı eksene koyar; Apple'da S&P 500, Toyota'da Nikkei 225 yazar."),
              ("Olaylar", "Grafiğin altındaki işaretler: T temettü, S sermaye işlemi ya da bölünme, B bilançonun açıklandığı gün, E endeks değişikliği. ▲▼ sert gündür: fiyat o gün, önceki 60 günün olağan hareketinin dört katından çok oynamış. Üzerine gelince ne olduğu yazar, tıklayınca ilgili ekran açılır; “Olaylar” düğmesi türleri açıp kapatır. Kendi alış ve satışların mumun yanında ok olarak durur."),
              ("Ölç", "Cetvel simgesini seç ya da Shift'e basılı tut, sonra iki gün arasını sürükle: değişim, seans sayısı ve endeksin aynı aradaki değişimi yazar. Uçlar kapanışa oturur; imleç mumun tepesine ya da dibine yakınsa oraya. Tıklayınca silinir."),
              ("1 yıl, 3 ay…", "Sol üstte, görünen aralığın değişimi ve yanında endeksinki. Grafiği kaydırınca aralığın iki ucu yazar."),
              ("Resim", "Grafiği adı, dönemi, kaynağı ve tarihiyle paylaşılacak bir resim yapar. Kendi işlemlerin ve alarmların resme girmez."),
              ("Çizim araçları", "Üstteki simgeler: Eğilim çizgisi, Yatay çizgi, Fibonacci, Ölç. Çizdiğin sembolle birlikte saklanır; seçip Delete'e basınca silinir.")],
        opts=[("Sıklık", "Bir mumun süresi: gün, hafta, ay."),
              ("Tür", "Mum, çizgi ya da alan. Heikin Ashi mumları ortalayarak eğilimi düzleştirir; gösterdiği açılış ve kapanış gerçek fiyat değildir. BIST endekslerinin eski günlerinde açılış kaynakta olmadığı için yalnız çizgi ve alan vardır."),
              ("Düzeltme", "Bölünme: bedelsiz ve bölünmelerin yarattığı düşüş geçmişten ayıklanır. Temettü dahil: ödenen temettü de kazanca katılır. Ham: o gün ekranda yazan fiyat."),
              ("Birim", "Fiyatı dolara, avroya, gram altına ya da bugünün parasına (Reel) çevirir.")],
        yab="Fiyat şirketin kendi parasıyla gelir, Birim ile TL'ye çevrilir. On yıldan eskisi haftalıktır ve ilk açılışta iner; gelince ekran kendiliğinden yenilenir. Bilanço günü ABD şirketlerinde SEC'e verilen bildirimlerden gelir; öteki borsalarda bu günü veren kaynak yoktur, B işareti çıkmaz.",
        care="Kapanışlarla çizilir; seansın içi için `THYAO GIP`. Çizim araçları yalnız günlük grafikte ve sembolün kendi para birimindedir.",
        see="GIP TA HP SINY BTST", demo=[("THYAO GP hafta", "haftalık mumlarla uzun dönem"), ("THYAO/USDTRY GP", "hissenin dolarla fiyatı"), ("AAPL GP temettü dahil", "temettüler kazanca katılmış fiyat")]),
    "GIP": dict(
        what="Son günlerin seans içi grafiği, 1 dakikalıktan 1 saatliğe kadar mumlarla.",
        read=[("Önceki", "Kesik çizgi önceki günün kapanışıdır; üstündeyse hisse günü artıda geçiriyor."),
              ("Göstergeler", "Fiyat grafiğindeki (`THYAO GP`) göstergeler burada seçtiğin adım üzerinden hesaplanır.")],
        opts=[("Dönem", "Kaç işlem günü geriye gidileceği."), ("Adım", "Bir mumun süresi."), ("Saatler", "Yalnız ABD hisse ve fonlarında: seans öncesini ve kapanış sonrasını gösterir ya da gizler. O saatlerde işlem azdır, fiyat küçük işlemlerle oynar; kaynak hacim vermez.")],
        yab="Eksen kendi saatinledir; imlecin yanında oranın saati de yazar. Tokyo, Hong Kong ve Çin borsaları öğle arası verir, grafik orada boş kalır. ABD hisse ve fonlarında seans öncesi (New York saatiyle 4.00–9.30) ve kapanış sonrası (16.00–20.00) işlemler de çizilir, zemini gölgelidir.",
        care="BIST fiyatı 15 dakika gecikmelidir. Seans içi veri saklanmaz, istediğin an çekilir; bu yüzden açılması bir iki saniye sürebilir.",
        see="GP HP LIKI", demo=[("THYAO GIP", "bugünün seansı"), ("THYAO GIP 5 gün", "son beş gün"), ("AAPL GIP", "seans öncesi ve kapanış sonrasıyla")]),
    "HP": dict(
        what="Geçmiş fiyatların tablosu: her günün açılışı, en yükseği, en düşüğü, kapanışı, hacmi ve XU100'e göre farkı.",
        read=[("Dönem getirisi", "Temettü dahil kazanç; altında XU100'e göre fark."),
              ("Dönem AOF'si", "Ağırlıklı ortalama fiyat: dönemde yapılan bütün işlemlerin ortalaması. Bugünkü fiyat üstündeyse dönemde alanlar ortalamada kârdadır."),
              ("Günlük değişimlerin dağılımı", "Olağan bir günün nerede bittiğini, sert günlerin ne kadar seyrek olduğunu gösterir.")],
        opts=[("Dönem", "Hazır süreler; “Aralık” seçilince iki tarih kutusu açılır."), ("Sıklık", "Satırlar gün, hafta, ay, çeyrek ya da yıl olur."),
              ("Fiyat", "Bölünme düzeltilmiş, temettü dahil ya da o gün görülen ham fiyat."), ("Birim", "TL, dolar, avro, gram altın ya da bugünün parası.")],
        yab="Fark o borsanın kendi endeksine göredir. İşlem tutarı, ortalama fiyat (AOF) ve işlem sayısı kaynakta olmadığı için yoktur.",
        care="BIST endekslerinin eski günlerinde açılış, en yüksek ve en düşük kaynakta yoktur; o dönemde tabloda yalnız kapanış gelir. Tabloyu Excel'e almak için başlığın sağındaki CSV düğmesini kullan.",
        see="GP SEAG HVT LIKI", demo=[("THYAO HP ay", "ay ay kapanışlar"), ("XU100 HP", "endeksin günleri")]),
    "FA": dict(
        what="Şirketin gelir tablosu, bilançosu ve nakit akışı, çeyrek çeyrek. Bütün sütunlar son raporun parasıyla yazılır ki dönemler kıyaslanabilsin.",
        read=[("FAVÖK", "Faiz, amortisman ve vergi öncesi kâr: işin kendisinin ürettiği para. Altındaki yüzde, geçen yılın aynı dönemine göre enflasyondan arındırılmış değişimdir."),
              ("Serbest nakit", "İşin ürettiği nakitten yatırım harcaması çıkınca kalan. Kâr varken bu hep eksiyse kâr paraya dönmüyor demektir."),
              ("Net borç", "Finansal borç eksi nakit. Eksiyse şirketin nakdi borcundan çoktur."),
              ("Marjlar", "Her 100 liralık satıştan ne kaldığı. Satış büyürken marjın düşmesi, büyümenin pahalıya geldiğini gösterir.")],
        opts=[("Özet · Gelir tablosu · Bilanço · Nakit akışı · Oranlar", "Hangi tablonun açılacağı. Oranlar'da F/K gibi çarpanlar her dönemin son günündeki fiyatladır; son fiyatla olanı “Bugün” sütunundadır."),
              ("Dönem", "Çeyrek yalnız o üç aydır; Son 12 ay mevsim etkisini giderir; Yıl, mali yılın tamamıdır."),
              ("Para", "Sabit alım gücü kıyas içindir. Raporlanan, şirketin açıkladığı rakamdır. Dolar, dönemin kuruyla çevrilmiştir."),
              ("Sütun", "Kaç dönem görüneceği."), ("Göster", "Tutar; satışa ya da toplam varlığa oranı (Pay %); bir yıl öncesine göre değişim (Yıllık %).")],
        yab="Rakamlar açıklandığı gibi, şirketin kendi parasıyla ve nominaldir; büyümenin içinde enflasyon da vardır. Yalnız yıl ve çeyrek seçilir. Tablo ilk açılışta iner, birkaç saniye sürer.",
        care="“Raporlanan” seçiliyken sütunları birbiriyle kıyaslama: enflasyon muhasebesi (TMS 29) uygulayan şirkette her rapor kendi gününün parasıyladır. Bankalarda satış ve FAVÖK yerine faiz geliri, kredi ve mevduat gelir.",
        see="ERN DCF RV SKOR EE", demo=[("THYAO FA bilanço", "bilanço kalemleri"), ("GARAN FA", "banka tablosu")]),
    "GELIR": dict(
        what="Şirket parayı nereden kazanıyor: satışın hangi üründen, hangi ülkeden ve hangi müşteriden geldiği, üç yıl yan yana. Sayılar şirketin son yıllık raporundandır; satış tutarına tıklayınca rapor açılır.",
        read=[("Pay, %", "Satışın yüzde kaçı o parçadan geliyor. İçeriden başlayan satır, üstündekinin bir parçasıdır; ikisini toplama."),
              ("Büyümeye katkı", "Şirketin büyümesinin kaç puanı o parçadan geldi. Küçük bir parça hızlı büyüse de katkısı az olur; bütün katkıların toplamı şirketin büyümesidir."),
              ("Bölümler ne kazandırıyor", "Satışta küçük duran bir bölüm kârın çoğunu getiriyor olabilir: Amazon'da bulut (AWS) böyledir. Marj, bölümün her 100 dolarlık satışından ne kaldığıdır."),
              ("Büyük müşteriler", "Satışın %10'undan çoğunu tek başına alanlar. Payı büyük bir müşteri giderse satış da gider.")],
        opts=[],
        yab="BIST şirketinde ürün ve ülke dağılımı yoktur; satışın ne kadarının yurt dışından geldiği, sektördekilerle yan yana gelir. Bankada ve sigortada gelirin parçaları gösterilir. Ürün ve ülke, New York'ta kaydı olan şirketlerde vardır: ABD şirketleri, SAP, Toyota, TSMC, Turkcell.",
        care="Parçaları şirket kendi seçer: kimi ülke ülke yazar, kimi yalnız “ABD ve ABD dışı” der. Bu yüzden iki şirketin parçaları birebir kıyaslanmaz. Bazı şirketler satışı müşterinin merkezine göre yazar; ürünün kullanıldığı ülke başka olabilir. Rapor yılda bir çıkar.",
        see="FA DES RV", demo=[("AAPL GELIR", "iPhone'un payı ve Çin"), ("MSFT GELIR", "satışı küçük, kârı büyük bölüm"), ("THYAO GELIR", "yurt dışının payı"), ("GARAN GELIR", "bankanın gelir kalemleri")]),
    "RV": dict(
        what="Hisse pahalı mı ucuz mu, iki açıdan: kendi geçmişine göre ve benzer şirketlere göre.",
        read=[("FD/FAVÖK", "Firma değeri (piyasa değeri + net borç) ÷ FAVÖK. Borcu farklı şirketleri kıyaslamak için F/K'dan uygundur."),
              ("Benzerlerin medyanının ima ettiği fiyat", "Hisse, benzerlerinin ortadaki çarpanıyla değerlense fiyatı ne olurdu. Hedef fiyat değildir."),
              ("Benzer şirketler", "Çarpanların yanında ROE, büyüme ve borç da var: ucuz görünen şirketin çoğu kez bir nedeni olur.")],
        opts=[("Benzerler", "BIST'teki sektörü ya da dünyada aynı işi yapanlar."), ("Benzerler (boşsa sektörden)", "Kıyaslanacak kodları kendin yaz: PGSUS, TAVHL."), ("Geçmiş çarpan", "Üstteki geçmiş grafiğinde hangi oranın çizileceği."), ("Süre", "Geçmişin uzunluğu."),
              ("Kendi listen · Seçim · Çarpan", "Dünya benzerleriyle kıyasta: kodları kendin yazman, işi ya da değeri en yakın olanların seçilmesi, grafiklerdeki oran.")],
        yab="Benzerler aynı sanayi kolundan, bütün dünyadan ya da yalnız o borsadan seçilir. Üçten az benzerde bilinen çarpanın medyanı yazılmaz; yabancı tablolar geceleri sırayla iner.",
        care="Zarar eden şirketin F/K'sı, FAVÖK'ü eksi olanın FD/FAVÖK'ü hesaplanmaz; hücre boş kalır, geçmiş grafiği o dönemde kesilir ve altında son hesaplanabilen değerin günü yazar.",
        see="DCF SKOR FA SEKT EQS", demo=[("THYAO RV", "geçmişine ve sektörüne göre"), ("GARAN RV", "banka: PD/DD ağırlıklı")]),
    "DCF": dict(
        what="İndirgenmiş nakit akımı: şirketin on yıl boyunca üreteceği nakdi tahmin edip bugünkü değerine çevirir. BIST hissesinde bütün hesap reeldir, enflasyon ayıklanmıştır.",
        read=[("Hesaplanan değer", "Kutulardaki varsayımlarla bir payın değeri; yanında bugünkü fiyata göre fark."),
              ("Fiyatın ima ettiği büyüme", "Bugünkü fiyatı haklı çıkaran satış büyümesi. Şirketin geçmişte yapabildiğinden çok yüksekse fiyat iyimserdir."),
              ("10. yıldan sonrasının payı", "Değerin ne kadarı uzak geleceğe dayanıyor. Yüksekse sonuç varsayımlara çok duyarlıdır."),
              ("Hisse değeri", "Isı tabloları, iki varsayım birlikte değişince değerin ne olduğunu gösterir.")],
        opts=[("Beta", "Hissenin piyasaya duyarlılığı; yükseldikçe istenen getiri artar, değer düşer."), ("Hisse primi, %", "Hisse taşımak için risksiz faizin üstünde istenen getiri."),
              ("Reel risksiz, %", "Enflasyonun üstünde kesin sayılan getiri: TÜFE'ye endeksli devlet tahvilinden gelir."),
              ("Reel satış büyümesi, % · Sonsuz büyüme, %", "İlk beş yılın büyümesi ve onuncu yıldan sonra süreceği varsayılan büyüme."),
              ("FAVÖK marjı, % · Yatırım / satış, % · İşl. sermayesi / satış, % · Vergi, %", "Satıştan ne kadar kâr kaldığı, ne kadarının yatırıma, stok ve alacağa, vergiye gittiği."),
              ("Reel WACC, %", "Sermaye maliyeti: ortakların ve borç verenlerin istediği getirinin ortalaması. Boş bırakırsan yukarıdakilerden hesaplanır."),
              ("Bugünkü reel ROE, % · Normal reel ROE, % · Normalleşme, yıl · Dağıtım oranı, %", "Bankalarda kullanılan yöntem: özkaynak kârlılığının bugünden normale kaç yılda geleceği ve kârın ne kadarının dağıtılacağı.")],
        yab="Hesap şirketin kendi parasıyla ve nominaldir: kutularda “reel” sözü geçmez, oranların içinde o ülkenin enflasyonu da vardır. BIST hissesinin oranlarıyla yan yana koyma; fiyata göre farkları karşılaştırabilirsin.",
        care="Varsayılanlar şirketin son yıllarının medyanıdır, geleceği bilmez. Kutuları değiştirip sonucun ne kadar oynadığına bak; tek bir sayıya güvenme.",
        see="RV FA SKOR EE", demo=[("TUPRS DCF", "sanayi şirketi"), ("GARAN DCF", "banka: özkaynak ve ROE üzerinden")]),
    "SKOR": dict(
        what="Şirketin karnesi: 25 ölçü beş başlıkta toplanır, her biri öteki şirketler arasındaki sıraya göre 0 ile 100 arası puan alır. Sembolsüz yazınca bütün piyasanın sıralaması gelir.",
        read=[("Toplam puan", "Değer, Kalite, Büyüme, Sağlamlık ve Momentum puanlarının ortalaması. 50 ortadır; her puanın altında sektörün medyanı yazar."),
              ("Zayıf yanlar", "Puanı aşağı çeken ölçüler; nedenini aramaya buradan başla."),
              ("Piotroski", "Kârlılık, borç ve verimlilikte 9 sınama. 7 ve üstü güçlü, 3 ve altı zayıf sayılır."),
              ("Altman Z″", "Mali sıkıntı uyarısı: 5,85 üstü güvenli, 4,35 altı riskli bölge.")],
        opts=[("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `SKOR ABD`, `SKOR dünya`."), ("Evren", "Sıralamaya hangi hisselerin gireceği (sembolsüz görünümde)."), ("Şirketler", "Üye listesi olmayan borsada Evren'in yerine gelir: yalnız büyükler ya da küçükler de."), ("Sıra", "Başka ülkelerde: toplam puana ya da tek bir başlığa göre."), ("Kıyas", "Yabancı hissede: puan bütün dünyadaki ya da yalnız o borsadaki benzerlerine göre.")],
        yab="Puan, dünyada aynı işi yapan şirketler arasındaki yerdir; BIST puanıyla karşılaştırılmaz. Kolundaki şirketlerin tabloları sırayla indiği için bazı başlıklar bir süre boş kalabilir. Temettü ödemeyen şirkette verim puana girmez.",
        care="Puan bir sıradır, tavsiye değildir. Banka, sigorta ve finansman şirketleri kendi aralarında sıralanır; onlarda Sağlamlık yoktur.",
        see="RV FA FKT EQS SEKT", demo=[("SKOR", "bütün piyasanın sıralaması"), ("THYAO SKOR", "tek şirketin karnesi"), ("SKOR ABD", "ABD şirketlerinin sıralaması")]),
    "BORC": dict(
        what="Şirketin borcu hangi yıl doluyor, kasası ve bir yılda elinde kalan nakit bunu ödemeye yetiyor mu, borç bugünkü faizle yenilenirse kârı ne olur. Sembolsüz yazınca borsada kasası bir yıllık borcuna yetmeyen şirketler sıralanır.",
        read=[("Dolan borcu ödeme gücü", "Kasa 12 ay içinde dolan borcu karşılıyor mu? “Yeni borç gerekir”, kasa ile bir yılda kalan nakdin toplamı da yetmiyor demektir: şirket borcunu yenilemek zorunda."),
              ("Borç hangi yıl doluyor?", "Her çubuk o yıl ödenecek tutar, kesik çizgi bugünkü kasa. Çizgiyi aşan ilk çubuk, şirketin parayı nereden bulacağının sorulacağı yıldır."),
              ("Borç kaç yılda kapanır", "Toplam borç ÷ bir yılda elinde kalan nakit. 3 rahattır, 10 uzundur."),
              ("Yıllık kâra etkisi", "Borç yenilendikçe faiz farkının kârı yüzde kaç azaltacağı. Etki bir günde değil, borç vadesi geldikçe gelir.")],
        opts=[("Yenileme faizi, %", "Borcun bugün hangi faizle yenileneceği. Kutudaki sayı devlet tahvilinin faizine şirketlerin ödediği fark eklenerek bulunan tahmindir; bildiğin bir oran varsa onu yaz."),
              ("Faiz kaç puan artarsa", "Tablonun son sütunları için artış."),
              ("Borsa", "Sembolsüz görünümde ülke: `BORC ABD`, `BORC JAPONYA`."),
              ("Şirketler", "Gayrimenkul ve kiralama şirketleri ayrı durur, çünkü borçla iş yaparlar. Bankalar ve sigortalar listede yoktur."),
              ("Göster", "Kasası yetmeyenler, yeni borç gerekenler ya da hepsi.")],
        yab="Yıl yıl takvim yalnız ABD'ye bildirim veren şirketlerde vardır. Ötekilerde bilanço borcu ikiye ayırır: 12 ay içinde dolan ve sonra dolan.",
        care="Kullanılmamış kredi limitleri hesapta yoktur; limiti olan şirket kasası yetmese de borcunu öder. Elektrik ve su şirketlerinin borcunu yenileyerek taşıması olağandır. Otomobil üreticilerinde borcun çoğu müşteri kredilerinin kaynağıdır.",
        see="FA SKOR DCF GC", demo=[("US:AAPL BORC", "Apple'ın borç takvimi"), ("THYAO BORC", "BIST şirketi: iki dilim ve döviz açığı"), ("BORC ABD", "kasası yetmeyen ABD şirketleri")]),
    "EE": dict(
        what="Analistin şirketin satışı, FAVÖK'ü ve kârı için bu yıl ve sonrası tahminleri. Kaynak tek kurumdur: İş Yatırım.",
        read=[("Yılın gidişi", "Tahminin tutması için kalan aylarda ne gerektiği. “Gereken değişim” geçen yılın aynı aylarına göredir; çok yüksekse tahmin zorda."),
              ("F/K, 2026 tahminiyle", "Bugünkü fiyat ÷ beklenen kâr. Alttaki sayı hissenin geçmiş ortalamasıdır."),
              ("Hedef fiyatın seyri", "Hedefin zamanla yükseltilip düşürüldüğü, o günkü fiyatla birlikte.")],
        opts=[], care="Yıllık tahminler nominaldir, içinde enflasyon vardır: %30'luk artış büyüme olmayabilir. Adının yanında T olan yıllar tahmindir.",
        see="ANR FA ERN DCF", demo=[("THYAO EE", "tahminler ve yılın gidişi")]),
    "ANR": dict(
        what="Hedef fiyat: analistin 12 ay sonrası için hesapladığı fiyat ve önerisi. Sembolsüz yazınca hedefi olan bütün hisseler sıralanır.",
        read=[("Potansiyel", "Hedefin bugünkü fiyata göre farkı."),
              ("Risksiz getiriye göre", "Aynı parayı bir yıl gecelik faizde tutsan ne kazanacağın çıkarılınca kalan. Eksiyse hedef, faizin getirisine yetişmiyor."),
              ("Hedeften beri", "Hedefin verildiği günden bugüne hissenin getirisi ve XU100'e göre farkı.")],
        opts=[], care="Hedefler tek kurumundur (İş Yatırım) ve önerilerin çoğu AL'dır; altı aydan eski hedefi tarihine bakarak oku. Hedeften sonra hisse bölünmüşse potansiyel boş kalır.",
        see="EE RV SKOR", demo=[("ANR", "hedefi olan bütün hisseler"), ("THYAO ANR", "hedefin dayandığı çarpanlar")]),
    "ERN": dict(
        what="Bilanço açıklanınca ne oldu: çeyreğin satışı, kârı ve hissenin tepkisi. Sembolsüz yazınca son dönemin bütün açıklayanları ve yasal son günler gelir.",
        read=[("İlk gün tepkisi", "Bilançodan sonraki ilk seansta XU100'e göre fark."),
              ("Olağan ilk gün oynaması", "Geçmiş bilançolarda bu farkın ortalama büyüklüğü. Tepki bunun çok üstündeyse sonuç beklenmedikti."),
              ("Sıradaki bilanço", "Raporun yasal son günü. Şirket kendi gününü duyurduysa aşağıdaki tabloda yazar."),
              ("Bilançoda ortalama hareketi", "ABD hissesinde: son yirmi açıklamanın ilk gününde fiyatın, yönüne bakmadan, ortalama değişimi. Altındaki “olağan günü” hissenin sıradan bir günde ne kadar oynadığıdır; ikisinin oranı bilançonun bu hisse için ne kadar önemli olduğunu söyler."),
              ("Ön duyuru", "Asıl bilançodan önce yapılan açıklama. Çoğu kez beklentinin değiştiğini haber verir, bu yüzden tepkisi bilançonunkinden sert olabilir.")],
        opts=[("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `ERN ABD`, `ERN JAPONYA`."), ("Şirketler", "Başka ülkelerde hangi hisseler: yalnız büyükler ya da küçükler de. Üye listesi olan borsada adı Evren olur, bir endeks de seçilir.")],
        yab="Son beş altı çeyreğin satışı ve kârı gelir, değişimler nominaldir. Geçmiş bilançoların günü ve saati şirketin ABD'deki resmî bildirimlerinden bulunur; açılıştan önce gelen aynı gün, kapanıştan sonra gelen ertesi gün fiyatlanır. ABD'ye bildirim vermeyen ya da yabancı şirket formuyla (6-K) bildirim veren şirkette bilanço günü bilinmediği için tepki hesaplanmaz. Sıradaki günlerin takvimi yalnız ABD'de vardır; `ERN ABD` hafta içinde açıklayacakları kendi geçmişindeki harekete göre sıralar.",
        care="Büyümeler geçen yılın aynı çeyreğine göre ve enflasyondan arındırılmıştır. Az sayıda bilanço olduğundan ortalama tepkiyi tek bir gün çok değiştirir.",
        see="FA EE KAP OLAY", demo=[("ERN", "açıklayanlar ve yaklaşanlar"), ("THYAO ERN", "bilanço günleri ve tepki"), ("AAPL ERN", "Apple'ın son yirmi bilançosunun tepkisi"), ("ERN ABD", "ABD'de sıradaki bilançolar")]),
    "DVD": dict(
        what="Temettü: şirketin kârından ortaklara dağıttığı nakit. Hisseyle geçmiş ödemeler, sembolsüz bütün piyasanın verim sıralaması gelir.",
        read=[("Verim", "Son 12 ayın brüt temettüsü ÷ fiyat. Fiyat sert düştüğü için de yükselebilir."),
              ("Dağıtım oranı", "Kârın yüzde kaçı dağıtıldı. 100'ün üstü, kazanılandan çok dağıtıldığını gösterir; uzun sürmez."),
              ("Kaç günde kapandı", "Temettü günü fiyat dağıtılan kadar düşer; hissenin eski fiyatına kaç işlem gününde döndüğü.")],
        opts=[("Para", "Geçmiş ödemeler bugünkü parayla, ödendiği günkü tutarla ya da dolarla."), ("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `DVD ABD`, `DVD dünya`."), ("Evren", "Sıralamaya giren hisseler (sembolsüz görünümde)."), ("Şirketler", "Üye listesi olmayan borsada Evren'in yerine gelir: yalnız büyükler ya da küçükler de."), ("Göster", "Başka ülkelerde: ödeyen bütün şirketler, yalnız kârından ödeyenler ya da borsadaki yatırım fonlarıyla birlikte.")],
        yab="Tutarlar şirketin kendi parasıyla ve brüttür; yurt dışında kesilen vergi düşülmez. “Kendi 10 yılına göre”, bugünkü verimin hissenin geçmişindeki yeridir. Ülke sıralamasındaki verim son ödemeyi bütün yıla yayar; “Dikkat” sütunu verimin neden sürmeyebileceğini yazar.",
        care="Geçmiş verim gelecek yılın sözü değildir. Yalnız “Sıradaki ödeme” kesinleşmiş tarihtir.",
        see="CACS EQS FA PORT", demo=[("DVD", "en yüksek verimliler ve yaklaşan ödemeler"), ("TUPRS DVD", "bir şirketin ödeme geçmişi"), ("DVD ABD", "ABD'nin en yüksek verimlileri")]),
    "KAP": dict(
        what="Resmî bildirimler. BIST hissesinde şirketin Kamuyu Aydınlatma Platformu'ndaki arşivi, ABD'ye bildirim veren şirkette olay defteri, sembolsüz BIST'in son bildirimleri gelir.",
        read=[("Tepki", "Bildirimden sonraki ilk kapanışa kadar hissenin değişimi; yanında XU100'e göre farkı."),
              ("Hangi konu fiyatı oynatıyor", "Bu şirkette hangi tür haberin fiyatı ne kadar oynattığı, geçmiş bildirimlerden."),
              ("Bildirim satırı", "Tıklayınca metnin tamamı ve ekleri açılır."),
              ("Kırmızı bayraklar", "Olay defterinde: geciken rapor, denetçi değişikliği, geri çekilen tablolar, borsadan çıkarma uyarısı, iflas başvurusu. Kutunun üzerine gelince hangi bildirimden okunduğu yazar. Bayrak sorunun kanıtı değil, belgeyi açıp okuman gerektiğinin işaretidir."),
              ("Ertesi gün fiyat", "Olay defterinde: bildirimden önceki son kapanıştan, bildirimi fiyatlayan ilk kapanışa değişim. Kapanıştan sonra gelen bildirimi ertesi gün fiyatlar.")],
        opts=[("Dönem", "Bugün, son hafta, son ay ya da eldeki bütün arşiv."), ("Göster", "Olay defterinde: önemliler, tek bir konu (bilanço, yönetim, sözleşme, sermaye) ya da hepsi. Önemlilere, ardından fiyatın sert oynadığı bildirimler de girer."), ("Başlangıç · Bitiş", "Dönemde Aralık seçilince gelen iki tarih."),
              ("Önem", "Önemliler: rapor, yeni iş, temettü, sermaye işlemi, dava gibi fiyatı ilgilendirenler. Hepsi rutinleri de gösterir."),
              ("Konu · Tür", "Konu programın ayırdığı başlıktır (temettü, geri alım…), Tür KAP'ın kendi sınıfı."), ("Ara", "Başlıkta ve özette geçen sözcük."),
              ("Evren", "Bütün borsa, BIST 30, BIST 100 ya da Benimkiler: portföyündeki ve listelerindeki hisseler."), ("Yalnız işlem gören hisseler", "Borsada payı olmayan bildirimcileri gizler.")],
        yab="Olay defteri, ABD'nin sermaye piyasası kurumuna (SEC) bildirim veren şirketlerde açılır: ABD şirketleri ve New York'ta da işlem gören yabancılar (`7203.T KAP`). Başlıklar bildirimin konu kodundan yazılır, satıra tıklayınca belgenin İngilizce aslı açılır. Yabancı şirket formunda (6-K) konu yazılmaz; orada denetçi ya da borsa uyarısı görülemez.",
        care="Aynı güne birkaç bildirim düşebilir; tepki tek başına nedenini göstermez.",
        see="N ERN OLAY ICR", demo=[("THYAO KAP", "şirketin bildirimleri"), ("AAPL KAP", "Apple'ın olay defteri"), ("AAPL KAP yönetim", "yalnız yönetim değişiklikleri"), ("KAP geri alım", "borsadaki son geri alımlar"), ("KAP bilanço", "son açıklanan finansal raporlar")]),
    "FARK": dict(
        what="ABD'ye bildirim veren şirketin son yıllık raporunda bir öncekine göre ne değiştiği. Şirketler başlarına gelebilecek her şeyi yazmak zorundadır ve metni çoğunlukla geçen yıldan kopyalar; bu yüzden asıl haber eklenen ve silinen cümlelerdedir.",
        read=[("Yeni cümle", "Anlam taşıyan sözcüklerinin yarısından azı geçen yılki bölümün tek bir cümlesinde bulunan cümle. Yalnız yazımı ya da sayısı değişen cümle yeni sayılmaz."),
              ("Ortanca", "28 büyük şirketin son iki raporunda aynı yöntemle bulunan yeni cümle payının ortasındaki değer. Üst çeyrekteyse alışılmıştan çok, alt çeyrekteyse neredeyse aynı denir."),
              ("Konular", "Her konunun İngilizce sözleri önceden bellidir (yapay zekâ için artificial intelligence, AI, machine learning gibi). O sözlerden biri geçen cümleler iki yılda sayılır."),
              ("İlk kez geçen ve kalkan sözler", "Bir yılın bölümünde hiç olmayan, ötekinde en az iki cümlede geçen adlar ve seyrek sözcükler."),
              ("Uyarı sözleri", "going concern (şirketin ayakta kalması kuşkulu), substantial doubt (ciddi kuşku), material weakness (iç denetimde önemli zayıflık), restatement (eski tabloların düzeltilmesi), investigation (soruşturma) gibi kalıplar; raporun tamamında aranır."),
              ("Eklenenler · Çıkarılanlar", "Cümleler, altında durdukları başlıkla birlikte. Yeni başlıklar önce, sonra en çok değişenler gelir. Üç nokta aynı kalan cümleleri açar.")],
        opts=[("Bölüm", "Riskler (raporun 1A maddesi) ya da Yönetim değerlendirmesi (7. madde: yılın sonuçlarının anlatımı)."), ("Yıllar", "Hangi raporun bir öncekiyle karşılaştırılacağı."),
              ("Konu", "Yalnız o konudaki cümleler; değişmeyenler de görünür."), ("Sözcük", "Kendi aradığın söz, raporun diliyle: tariff, China, layoff.")],
        care="Değişikliğin çokluğu hissenin yönünü göstermez. Bölümler yeniden düzenlendiğinde metin aynı olsa bile çok cümle yeni görünebilir. Bölümden kalkan cümle raporun başka bir yerine taşınmış olabilir. Düzeltme raporları (10-K/A) sayılmaz. Şirket bölümü başka bir belgeye göndermişse ekran bunu yazar.",
        see="FA ERN DES N", demo=[("AAPL FARK", "Apple'ın riskler bölümünde ne değişti"), ("MSFT FARK b=mda", "yönetimin yılı anlatışı"), ("NVDA FARK ara=China", "Çin geçen cümleler")]),
    "ICR": dict(
        what="Şirketi içeriden bilenler kendi hissesini alıyor mu, satıyor mu? ABD, Almanya ve İsveç'te yöneticilerin bildirdiği işlemler; Borsa İstanbul'da şirketin geri alımları ve payı %5'i geçen yabancı kurumlar da. Sembolsüz yazınca bütün ülke gelir.",
        read=[("Alan yönetici", "Borsaya gidip kendi parasıyla alanlar. Şirketin ücret olarak verdiği hisse, opsiyon kullanımı ve vergi için kesilen pay alış ya da satış sayılmaz."),
              ("Önceden planlı satış", "Aylar önce verilmiş otomatik talimatla satılan bölüm. Yöneticinin bugünkü görüşünü göstermez."),
              ("Birlikte alanlar", "ABD'de kırk beş gün içinde en az üç yöneticisinin aldığı şirketler. Birkaç kişinin birden alması, tek kişinin alışından daha çok şey söyler."),
              ("Geri alım tutarı", "Borsa İstanbul şirketinin kendi hissesine harcadığı para. Fiyatın düşük bulunduğunu düşündürür ama programın tamamlanacağı kesin değildir."),
              ("Ortalama geri alım fiyatı", "Altındaki yüzde, bugünkü fiyatın bu maliyete göre yeri."),
              ("Yönetici ve ortaklar, net", "Alışlardan satışlar düşülmüş tutar. Artı, içeridekilerin alıcı olduğunu gösterir.")],
        opts=[("Dönem", "Ne kadar geriye bakılacağı."), ("Ülke", "Sembolsüz görünümde hangi ülke."), ("Göster", "ABD genelinde: birlikte alanlar, bir milyon doları aşan alışlar, büyük ortaklar ya da on milyon doları aşan satışlar."),
              ("Evren", "Hangi hisseler (sembolsüz görünümde)."), ("Kim", "Özet ya da yalnız geri alımlar, yöneticiler ve ortaklar, yabancı kurumlar, fonlar.")],
        yab="ABD'de bildirimler iki iş günü içinde gelir ve hissenin ekranı açılınca okunur; ABD geneli üç ayda bir yayımlanan toplu dosyadandır, bu yüzden birkaç hafta geriden gelir. Almanya'da ve İsveç'te üç iş günü içinde bildirilir. Öteki ülkelerde açık bir kaynak yoktur.",
        care="Satışın vergi, ev almak, parayı dağıtmak gibi çok nedeni olur; alış daha çok şey söyler ama öngörü değildir. BIST'te bildirim metinleri serbest yazıldığından okunamayan işlem tabloya girmez.",
        see="KAP ORT YAB ACS", demo=[("AAPL ICR", "Apple'ın yöneticileri"), ("ICR m=US", "ABD'de birden çok yöneticinin aldığı hisseler"), ("ICR", "bütün piyasa"), ("THYAO ICR", "tek şirket")]),
    "ORT": dict(
        what="Hisseyi kim tutuyor? ABD'de Buffett, Ackman, Dalio gibi ünlü yatırımcıların portföyleri ve son çeyrekte ne alıp sattıkları; Almanya'da oy hakkının %3'ünü aşan ortaklar; Borsa İstanbul'da ortaklar, yönetim kurulu, iştirakler ve bağlı şirketler.",
        read=[("Son çeyrekte", "Yatırımcının elindeki hisse sayısının önceki çeyreğe göre değişimi. “yeni aldı” önceki listede olmadığını, “çıktı” artık olmadığını söyler."),
              ("Portföyündeki yeri", "O hissenin, yatırımcının bildirdiği bütün hisselere oranı. Büyükse inancı da büyüktür."),
              ("Opsiyonlar", "Satım opsiyonu düşüşten kazandırır ama elindeki hisseyi korumak için de alınır. Tutar, ödenen para değil bağlı olduğu hisselerin değeridir."),
              ("Fiili dolaşım", "Borsada gerçekten alınıp satılabilen payların oranı. Küçükse fiyat daha kolay oynar."),
              ("Oy hakkı", "İmtiyazlı pay varsa sermaye payından farklıdır; yönetimi oy hakkı belirler."),
              ("Bağlantılı borsa şirketleri", "Aynı ortağı ya da aynı yönetim kurulu üyesini paylaşan şirketler.")],
        opts=[("Yatırımcı", "Tek bir yatırımcının portföyü. Adını komuta da yazabilirsin: `ORT Berkshire`, `ORT Buffett`."), ("Göster", "Yatırımcıların listesi, en çok tuttukları, son çeyrekte aldıkları ya da sattıkları."), ("Ülke", "Sembolsüz görünümde Türkiye ya da ABD."),
              ("Kişi ya da ortak ara", "Adın bir parçası yeter: Koç, Sabancı."), ("Görünüm", "Payının değerine göre ortaklar, birden çok kurulda oturanlar ya da dolaşım oranları.")],
        yab="ABD'deki listeler çeyrek sonundaki fotoğraftır ve 45 gün sonra açıklanır; yatırımcı o günden beri satmış olabilir. Nakit, tahvil, yabancı borsadaki hisse ve düşüşe oynanan pozisyon bu listede görünmez.",
        care="Ünlü birinin tutması alman için neden değildir: senin göremediğin bir korunma ya da başka bir yatırımın parçası olabilir. BIST'te adlar şirketlerin yazdığı gibi karşılaştırılır; adaşlar karışabilir.",
        see="DES ICR ACS KAP YAB", demo=[("AAPL ORT", "Apple'ı tutan ünlü yatırımcılar"), ("ORT Berkshire", "Buffett'ın portföyü"), ("ORT m=US", "ünlü yatırımcılar yan yana"), ("THYAO ORT", "ortaklar ve yönetim"), ("ORT koç", "adında Koç geçen ortaklar")]),
    "YAB": dict(
        what="Yabancı payı: halka açık payların yüzde kaçının yurt dışındaki yatırımcıda olduğu ve bunun nasıl değiştiği.",
        read=[("Ay", "Payın bir ayda kaç puan değiştiği. Altındaki tutar kestirimdir: değişim × dolaşımdaki pay × ortalama fiyat."),
              ("Piyasadaki sırası", "Bütün hisseler arasında yabancı payı kaçıncı."),
              ("Yabancı alınca ne olmuş?", "Oranın arttığı ve azaldığı haftalardan sonra hissenin XU100'e göre getirisi.")],
        opts=[("Evren", "Hangi hisseler (sembolsüz görünümde)."), ("Dönem", "Değişimin ölçüldüğü süre."), ("En az ort. hacim, mn TL", "Az işlem gören hisseleri listeden çıkarır.")],
        care="Oran geçmişi 19 Kasım 2025'te başlıyor; bir yıllık örnekten kesin sonuç çıkmaz.", see="ACS ICR LIKI SKOR", demo=[("YAB", "en çok alınanlar ve satılanlar"), ("THYAO YAB", "tek hisse")]),
    "TUTAN": dict(
        what="Bir hisseyi hangi fonlar tutuyor, kaçtan almışlar ve bu ay almışlar mı satmışlar mı. Fonların KAP'a verdiği aylık portföy raporlarından okunur. Sembolsüz: fonların en çok aldığı ve sattığı hisseler. Fon koduyla: fonun içindeki hisseler.",
        read=[("Net değişim", "Fonların ay içinde aldığı lottan sattığı düşülmüş hâli. Yalnız iki ayın raporu da okunmuş fonlarla hesaplanır."),
              ("Ortalama maliyet", "Fonların raporda yazdığı alış fiyatlarının lotla ağırlıklı ortalaması. Fiyat bunun altındaysa ortalama fon zararda demektir."),
              ("Dolaşımdaki payı", "Borsada gerçekten alınıp satılabilen payların yüzde kaçının bu fonlarda olduğu."),
              ("Örtüşme", "İki fonun hisselerinin ne kadar aynı olduğu: 100 aynı portföy, 0 ortak hisse yok.")],
        opts=[("Fonlar", "Hepsi, yöneticinin hisse seçtiği fonlar ya da endeksi izleyenler. Endeks fonu para girdikçe endeksteki her hisseyi alır; alımı görüş değildir.")],
        care="Rapor ay sonunun fotoğrafıdır ve izleyen ayın ilk haftasında gelir; fonlar o günden sonra satmış olabilir. Emeklilik fonlarının ve bazı serbest fonların dökümü yayımlanmaz.",
        see="YAB ICR ORT FON", demo=[("AKBNK TUTAN", "tek hisse"), ("TUTAN", "en çok alınan ve satılan"), ("AK3 TUTAN", "fonun içindekiler"), ("AK3 TUTAN GHS", "iki fonun örtüşmesi")]),
    "ACS": dict(
        what="Hissenin düşeceğine kim oynuyor? Açığa satan, hisseyi ödünç alıp satar; fiyat düşerse ucuza geri alıp fark kazanır. Fransa, İsveç ve Norveç'te bunu yapan fonların adı yazar; ABD'de toplam, Borsa İstanbul'da günün hacmindeki payı ve payı ödünç almanın kaça geldiği görünür.",
        read=[("Açıklanmış toplam", "Avrupa'da sermayenin %0,5'ini aşan pozisyonların toplamı. Daha küçükleri açıklanmaz; gerçek toplam bundan yüksektir. %5'in üstü seyrek görülür."),
              ("Başka bahsi", "Aynı fonun düşeceğine oynadığı başka hisseler. Fona tıklayınca hepsi açılır."),
              ("Teslim edilemeyen hisse", "ABD'de satılıp anlaşılan günde karşı tarafa verilemeyen paylar. Beş gün üst üste şirketin %0,5'ini aşarsa kurum hisseyi uyarı listesine alır."),
              ("Açığa satış payı", "Borsa İstanbul'da açığa satılan tutar ÷ o günün işlem hacmi."),
              ("Ödünç oranı, yıllık", "Borsa İstanbul'da açığa satanın ödünç aldığı pay için ödediği yıllık oran. Olağanın en az iki katıysa ödünç verilecek pay az ya da açığa satmak isteyen çoktur."),
              ("Geri verilmemiş ödünç", "Ertesi güne kalan ödünç. Dolaşımın %5'ini ya da üç günlük hacmi geçerse, fiyat yükselince geri almak isteyenler birbirini sıkıştırabilir."),
              ("Geçmişteki yeri", "Son 250 günün en düşüğü 0, en yükseği 100. 90'ın üstü bu hisse için olağan dışıdır."),
              ("Piyasaya göre", "Hissenin payı, açığa satılabilen hisselerin ortalamasının kaç katı.")],
        opts=[("Ülke", "Sembolsüz görünümde hangi ülke."), ("Göster", "Hisseler, fonlar ya da son bildirimler; ABD'de açığa satılı ya da teslim edilemeyen hisseler."), ("Dönem · Grafik", "Grafiklerin uzunluğu."), ("Sıralama", "Tablonun hangi sürenin payına göre dizileceği (sembolsüz görünümde).")],
        yab="ABD'de açığa satılı hisse sayısını FINRA yayımlar; koşulu yalnız ticari olmayan kullanıma izin verdiği için kapalı gelir, `AYAR veri kaynakları` bölümünden açarsın. İngiltere'nin kurumu programla okunmayı yasaklar; ekran resmî sayfanın bağlantısını verir.",
        care="Açığa satış her zaman düşüş beklentisi değildir; başka bir yatırımı korumak için de yapılır. Borsa İstanbul'daki sayı açık pozisyon değildir: gün içinde kapatılan satışlar da sayılır, açığa satışa kapalı günlerde veri yoktur. Ödünç yalnız Takasbank piyasasındakidir; kurumların kendi aralarındaki görünmez.",
        see="ORT YAB LIKI VIOP", demo=[("ACS m=FR", "Fransa'da düşeceğine en çok oynanan hisseler"), ("RNO.PA ACS", "Renault'nun düşeceğine kimler oynuyor"), ("GME ACS", "ABD'de tek hisse"), ("ACS", "bütün piyasa ve sıçrayanlar"), ("THYAO ACS", "tek hisse")]),
    "NABIZ": dict(
        what="Aylık nabız: bilanço çıkmadan işlerin nasıl gittiği. Şirketin KAP'ta her ay bildirdiği yolcu, prim ya da satış adedi ile sektöründe kartla yapılan harcama.",
        read=[("Çeyrek, şimdiye dek", "Süren çeyreğin bildirilmiş ayları, geçen yılın aynı aylarına göre. Bilançodaki satışın habercisidir, kendisi değildir."),
              ("Gerçek", "Enflasyondan arındırılmış yıllık değişim. Prim %20 artmış, fiyatlar %30 artmışsa iş küçülmüştür."),
              ("Harcama, 4 hafta", "Türkiye'de o sektörde banka ve kredi kartıyla yapılan harcamanın son dört haftası, 52 hafta öncesine göre ve enflasyondan arındırılmış."),
              ("İlişki", "Harcama ile şirketin satışı geçmişte ne kadar birlikte hareket etti: 1 hep birlikte, 0 ilgisiz. “Son 3 yılda yok” yazıyorsa bağ eskiden vardı, artık görünmüyor."),
              ("Takibe düşen kredi", "Banka hissesinde açılan haftalık görünüm: ödemesi 90 günden çok geciken kredinin payı. Bütün bankaların toplamıdır; tek banka için veri yoktur.")],
        opts=[("Ölçü", "Şirket birden çok sayı bildiriyorsa hangisi çizilsin: yolcu, doluluk, kargo.")],
        care="Bildirilen sayılar denetimden geçmemiştir. Yolcu artarken bilet fiyatı düşebilir: adet tek başına satış ya da kâr demek değildir. Kart harcaması ülkenin bütünüdür; nakit ödemeyi ve yurt dışındaki satışı göstermez.",
        see="ERN FA KAP SEKT", demo=[("NABIZ", "bütün şirketler ve sektörler"), ("THYAO NABIZ", "aylık yolcu"), ("MAVI NABIZ", "giyim harcaması ve satış"), ("AKBNK NABIZ", "bankaların haftalık kredisi ve takibi")]),
    "LIKI": dict(
        what="Likidite: hisseyi fiyatını oynatmadan ne kadar çabuk alıp satabileceğin.",
        read=[("Hacim, 20 gün", "Günde ortalama kaç TL'lik işlem yapıldığı."),
              ("Son makas", "Alış ile satış fiyatı arasındaki fark. Hemen alıp hemen satmanın maliyetidir."),
              ("Pozisyonu kapatma hesabı", "Yazdığın tutarı satmanın kaç gün süreceği ve fiyatı yaklaşık ne kadar oynatacağı."),
              ("Fiyat etkisi", "1 milyon TL'lik işlemin fiyatı ortalama kaç baz puan (yüzde birin yüzde biri) oynattığı.")],
        opts=[("Pozisyon, mn TL", "Hesabın yapılacağı tutar."), ("Günlük hacmin yüzdesi", "Bir günde hacmin en çok ne kadarını satacağın; %10 temkinli bir seçimdir."), ("Grafik", "Grafiklerin uzunluğu."), ("Evren", "Hangi hisseler (sembolsüz görünümde).")],
        care="Fiyat etkisi kaba bir kestirimdir. Sert düşüşte hacim ve makas bugünküne benzemez.", see="ACS YAB HVT HP", demo=[("THYAO LIKI", "tek hisse ve pozisyon hesabı"), ("LIKI", "piyasanın hacmi ve sıralama")]),
    "TAVAN": dict(
        what="Tavan ve taban: bir seansta fiyatın çıkabileceği ve inebileceği sınır, çoğu hissede baz fiyatın %10'u. Kimlerin sınıra dayandığını ve sonrasını gösterir.",
        read=[("Sıradaki seansın tavanı", "Fiyat adımına yuvarlanmış sınır; %10'dan biraz az çıkabilir."),
              ("Tavanı tutma oranı", "Tavana değdiği günlerin yüzde kaçını tavanda kapattığı."),
              ("Sonra ne olmuş?", "Tavandan ya da tabandan sonraki ortalama getiri. “Açılıştan 5 gün” daha gerçekçidir: tavanda kapanan hisseyi almak çoğu kez mümkün olmaz.")],
        opts=[("Evren", "Hangi hisseler (sembolsüz görünümde). Geçmişle kıyas bütün borsanındır, yalnız Hepsi seçiliyken yazar."), ("Dönem · Grafik", "Grafiklerin uzunluğu.")],
        care="Ortalamayı birkaç uzun seri yukarı çeker; medyana ve örnek sayısına da bak.", see="MOST LIKI OLAY", demo=[("TAVAN", "bugünün tavanları ve tabanları"), ("THYAO TAVAN", "sıradaki tavan fiyatı")]),
    "SEAG": dict(
        what="Mevsimsellik: hisse geçmişte hangi ayda, haftanın hangi gününde ne yapmış.",
        read=[("Aylık getiriler", "Her satır bir yıl, her sütun bir ay."),
              ("Sonuç", "“Belirgin” yazanlar rastlantıdan ayrışır; “Rastlantı olabilir” yazan aya bel bağlama."),
              ("Bu yılın gidişi ve ortalama yıl", "Bu yılın yolu, geçmiş yılların ortalamasıyla üst üste.")],
        opts=[("Birim", "TL, dolar, bugünün parası ya da XU100'e göre fark. TL'de enflasyon yüzünden bütün aylar artıda görünür."), ("Geçmiş", "Kaç yıla bakılacağı.")],
        yab="Birim kutusunda hissenin kendi parası, dolar, TL ve bugünün parasıyla TL vardır; XU100'e göre fark yoktur.", care="On yılda her aydan yalnız on örnek vardır. Günlük küçük farklar alım satım masrafını karşılamaz.", see="GP HP OLAY", demo=[("THYAO SEAG", "hisse"), ("XU100 SEAG", "endeks")]),
    "COMP": dict(
        what="Aynı gün aynı parayı farklı yerlere yatırsan ne olurdu: hisse, endeks, döviz, altın ve faiz yan yana.",
        read=[("yatırılan 100 TL", "Çizgiler, dönem başında konan 100 TL'nin bugünkü değeri."),
              ("Risk ve getiri", "Sola yakın az dalgalanan, yukarıdaki çok kazandıran. Yatay çizgi gecelik faizin getirisidir."),
              ("Sharpe", "(Getiri − risksiz faiz) ÷ oynaklık: alınan riskin karşılığı. Eksiyse faiz daha iyiydi."),
              ("Enflasyona göre", "Getiriden, birimin ülkesindeki fiyat artışı çıkınca kalan: dolarda ABD'nin, avroda avro ülkesiysen kendi ülkenin, değilsen Avro Bölgesi'nin enflasyonu.")],
        opts=[("Küme", "Hazır listeler: varlık sınıfları, hissenin sektörü ya da sanayi kolu, BIST sektörleri, dünya borsaları."), ("Semboller", "Kendi listen, virgülle ayır: THYAO, GARAN, altın."), ("Dönem", "Yatırımın başladığı gün; “Aralık” iki tarih sorar."), ("Birim", "Sonuçların hangi parayla gösterileceği. “Reel”: kendi paran, kendi ülkenin enflasyonundan sonra.")],
        yab="Başlangıçta konan 100, hissenin kendi parasıyladır; Birim ile TL'ye çevrilir. Kapalı borsada son kapanış taşınır.",
        care="Hissede temettü içeridedir, XU100 fiyat endeksidir. Seçtiğin dönem sonucu değiştirir; “Takvim yılları” tablosuna da bak.",
        see="REEL CORR GP", demo=[("COMP THYAO PGSUS altın", "iki hisse ve altın"), ("COMP", "varlık sınıfları")]),
    # -- piyasa --
    "TOP": dict(
        what="Ana ekran: endeksler, kurlar, altın, petrol ve dünya borsaları tek bakışta. Sol üstteki BT düğmesi buraya döner.",
        read=[("BIST 100 haritası", "Kutunun büyüklüğü şirketin dolaşımdaki değeri, rengi günlük değişimi."),
              ("Piyasa genişliği", "Yükselen ve düşen hisse sayısı. Endeks artıyken çoğu hisse düşüyorsa yükselişi birkaç büyük hisse taşıyordur."),
              ("KAP", "Son özel durum açıklamaları ve bilançolar; tıklayınca metni açılır.")],
        opts=[("Borsa", "Ana ekranı başka bir ülkenin borsasıyla açar; ülkeyi komuta da yazabilirsin: `TOP ALMANYA`.")], care="BIST fiyatları 15 dakika gecikmelidir. Hangi fiyatın ne zamana ait olduğu üzerine gelince yazar.",
        see="GUN IMAP MOST WEI ECO", demo=[("TOP", "ana ekran"), ("GUN", "aynı günün yazılı özeti")]),
    "GUN": dict(
        what="Bir günün yazılı özeti: ne oldu, endeksi kim taşıdı, hangi hisse olağan dışı oynadı, KAP'ta ne vardı.",
        read=[("Ne oldu", "Sayılardan kurulan kısa metin; yorum içermez."),
              ("İşlem hacmi", "Altındaki yüzde önceki 20 günün ortalamasına göredir. Yarım gün tam günle kıyaslanmaz, yalnız ortalaması yazar."),
              ("Olağan dışı hareketler", "σ (sigma), hareketin hissenin kendi günlük oynaklığının kaç katı olduğudur. 3'ün üstü seyrektir; yanında o gün KAP'a düşen haber yazar."),
              ("XU100'e puan katkısı", "Endeksi yukarı ve aşağı çeken hisseler, puan olarak.")],
        opts=[("Gün", "Geçmiş bir günü açar; oklar bir önceki ve bir sonraki işlem gününe gider.")],
        care="Bülten akşam yayımlandığında dolar; seans sürerken son kapanmış gün görünür.", see="TOP IMOV MOST KAP", demo=[("GUN", "son işlem günü"), ("GUN 02.10.2026", "seçtiğin gün")]),
    "BIST": dict(
        what="Sektörlerin ve BIST endekslerinin getirileri, çarpanları ve yükselen–düşen sayıları.",
        read=[("Dönem getirisi", "Renkli tablo: hangi sektör günde, ayda, yılda önde. Bir gün parlayıp bir yıl gerileyen ile ikisinde de güçlü olanı ayırır."),
              ("Sektör özeti", "Her sektörün ortadaki şirketinin F/K'sı, kârlılığı, borcu, büyümesi.")],
        opts=[("Sektörler · Endeksler", "Sektör özeti ya da borsanın yayımladığı bütün endeksler."), ("Sektör", "Seçince o sektörün şirketleri listelenir.")],
        care="Çarpanlar medyandır, her şirket bir kez sayılır. Sektörün toplam kârı ve toplam çarpanı `SEKT` ekranındadır.",
        see="SEKT RRG IMAP IMOV", demo=[("BIST", "sektörler"), ("BIST endeksler", "bütün endeksler")]),
    "SEKT": dict(
        what="Tek sektörün sayfası: piyasaya göre gücü, toplam çarpanları, kârın kimde toplandığı ve neye duyarlı olduğu.",
        read=[("Piyasaya göre güç", "Çizgi yükseliyorsa sektör piyasadan iyi gidiyor."),
              ("Toplam F/K", "Sektörün toplam değeri ÷ toplam kârı. Alttaki dilim kendi geçmişindeki yeridir: 0 en ucuz, 100 en pahalı."),
              ("Şirketler ve kâr havuzu", "Kâr payı değer payından yüksek olan şirket, sektörün kârına göre ucuz kalmış demektir."),
              ("Neye duyarlı", "Dolar, faiz ya da petrol oynayınca sektörün ortalama tepkisi ve olası aralığı. `NEOLUR` ekranıyla aynı ölçümdür.")],
        opts=[("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `SEKT ABD teknoloji`, `SEKT dünya enerji`."), ("Sektör", "Hangi sektör. Şirket kodu yazarsan onun sektörü açılır: `THYAO SEKT`, `AAPL SEKT`.")],
        yab="Sektörler dünya sınıflamasına göredir. Toplam kâr ve “Neye duyarlı” yerine sektörün borsanın bütününden ve dünyadaki aynı sektörden farkı ile sanayi kolları gelir.",
        care="“Neye duyarlı” tablosu birlikte hareketi ölçer, nedeni göstermez.", see="BIST RV SKOR IMAP", demo=[("SEKT bankacılık", "bankalar"), ("THYAO SEKT", "hissenin sektörü"), ("SEKT ABD teknoloji", "başka bir borsanın sektörü")]),
    "IMAP": dict(
        what="Borsanın haritası: her kutu bir hisse, büyük kutu büyük şirket, renk seçtiğin ölçü.",
        read=[("Kutu", "Renk ne kadar doluysa hareket o kadar sert, griyse hisse pek oynamamış; ölçeği haritanın altında yazar. Tıklayınca hisse açılır."), ("Sektör başlığı", "Kutular sektörlerine göre kümelenir.")],
        opts=[("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `IMAP ABD`, `IMAP dünya`."), ("Evren", "Hangi hisseler. Dünya endekslerinin üyeleri de seçilir: `IMAP DAX`."), ("Renk", "Günlük değişimden 1 yıla, endekse göre fark, F/K; Türkiye'de puan, başka ülkelerde ROE."), ("Alan", "Kutunun büyüklüğünü ne belirlesin: dolaşımdaki değer, piyasa değeri, endeksteki ağırlık, hacim ya da hepsi eşit. Güney Kore gibi piyasa değeri kaynakta eksik olan borsada bütün hisseleri görmek için Eşit'i seç."),
              ("Gruplar", "Türkiye dışında: kutular sektöre mi, sanayi koluna mı, dünya haritasında ülkeye mi göre kümelensin.")],
        care="Dolaşımdaki değer, borsada gerçekten el değiştirebilen payların değeridir; piyasa değerinden küçüktür.", see="BIST MOST IMOV", demo=[("IMAP", "BIST 100, günlük değişim"), ("IMAP BIST 30", "yalnız 30 büyük hisse")]),
    "IMOV": dict(
        what="Endeksi hangi hisse kaç puan yukarı ya da aşağı çekti. S&P 500, DAX, Nikkei gibi dünya endekslerinde de çalışır.",
        read=[("Puan katkısı, hisseler", "Hissenin değişimi × endeksteki ağırlığı. Büyük hissenin küçük hareketi, küçük hissenin tavanından çok iz bırakır."),
              ("İlk 5 hissenin payı", "Endeksin yüzde kaçı beş hisseye bağlı."), ("Hesabın isabeti", "Dünya endekslerinde: üyelerden hesaplanan günlük değişimin gerçeğe ne kadar uyduğu. %95'in altındaysa katkılar kabaca doğrudur.")],
        opts=[("Dönem", "Günden bir yıla kadar. Dünya endekslerinde hesap bugünkü üyelerle yapılır; dönem uzadıkça sonuç kabalaşır.")], care="Ağırlıklar yaklaşıktır. BIST'te bugünkü dolaşımdaki değerden hesaplanır, resmî ağırlıkta üst sınır da vardır; dünya endekslerinde nereden geldiği tablonun altında yazar. Dow ve Nikkei'de payı şirketin büyüklüğü değil, hissenin fiyatı belirler.",
        see="IMAP BRD BIST WEI", demo=[("IMOV", "BIST 100, bugün"), ("XU030 IMOV", "BIST 30"), ("SPX IMOV", "Amerika'nın S&P 500 endeksi")]),
    "MOST": dict(
        what="Günün hareketlileri: yükselenler, düşenler, en çok işlem görenler, hacmi olağanın üstüne çıkanlar, bir yılın zirvesinde ya da dibinde olanlar.",
        read=[("Göreli hacim", "Bugünkü hacim ÷ önceki 20 günün ortalaması. 3 ise olağanın üç katı işlem var; hareketin arkasında ilgi olduğunu gösterir."),
              ("52 hafta zirvesinde", "Son bir yılın en yüksek kapanışını yapanlar.")],
        opts=[("Borsa", "Türkiye, başka bir ülke ya da bütün dünya: `MOST ALMANYA`, `MOST dünya`."), ("Evren", "Hangi hisseler: BIST endeksleri, başka ülkelerde şirketlerin büyüklüğü ya da bir endeksin üyeleri. `MOST S&P 500`"), ("Şirketler", "Üye listesi olmayan borsada Evren'in yerine gelir: yalnız büyükler ya da küçükler de."), ("Dönem", "Yükselen ve düşenlerin ölçüldüğü süre."), ("En az ort. hacim, mn TL", "Az işlem gören, kolay oynayan hisseleri dışarıda bırakır. 0 yazarsan hepsi gelir.")],
        care="Boş bir liste piyasada hiç yok demek olmayabilir: hacim sınırını düşürüp yeniden bak. “Bütün dünya”da fiyat hissenin kendi parasıyla, hacim dolarladır.", see="TAVAN IMAP GUN SINY", demo=[("MOST", "bugün"), ("MOST ay", "son bir ay")]),
    "BRD": dict(
        what="Piyasa genişliği: harekete kaç hissenin katıldığı. Endeks birkaç büyük hisseyle yükselebilir, genişlik bunu ortaya çıkarır.",
        read=[("Ortalamasının üstündeki hisse oranı", "Fiyatı 200 günlük ortalamasının üstünde olan hisselerin payı. 50'nin altı, hisselerin çoğunun uzun vadede düşüşte olduğunu gösterir."),
              ("McClellan", "Yükselen eksi düşen sayısının kısa ve uzun ortalaması arasındaki fark. Sıfırın üstü genişliğin düzeldiğini gösterir."),
              ("Yükselen − düşen, birikimli", "Endeks yeni zirve yaparken bu çizgi yapmıyorsa yükseliş daralıyor demektir.")],
        opts=[("Borsa", "Başka bir ülkenin genişliği. Orada kutular bütün hisselerden, çizgiler bir yıllık geçmişi olanlardan hesaplanır, ikisi biraz ayrılabilir; zirve ve dip son 60 güne göredir. “Bütün dünya” borsaları yan yana koyar."), ("Evren", "Bütün hisseler ya da bir endeksin üyeleri: `BRD BIST 30`, `BRD S&P 500`."), ("Dönem", "Grafiklerin uzunluğu.")], care="Genişlik zamanlama aracı değildir; daralma aylarca sürebilir.", see="TOP IMOV RRG", demo=[("BRD", "Borsa İstanbul"), ("BRD ABD", "Amerikan borsası"), ("BRD DÜNYA", "bütün borsalar yan yana"), ("BRD 4 yıl", "uzun dönem")]),
    "RRG": dict(
        what="Göreli güç dönüşü: hangi sektör ya da ülke ötekilerden iyi gidiyor (yatay) ve bu üstünlük artıyor mu azalıyor mu (dikey), tek grafikte.",
        read=[("Bölge", "Lider (sağ üst) güçlü ve güçleniyor; Zayıflayan (sağ alt) güçlü ama hız kesiyor; Geride (sol alt) zayıf; Toparlanan (sol üst) zayıf ama güçleniyor. Olağan dönüş saat yönündedir."),
              ("Güç", "100'ün üstü, ölçütten iyi giden demektir: Borsa İstanbul'da XU100, başka bir borsada o borsanın tamamı, dünyada bütün borsaların ortalaması."), ("İvme", "100'ün üstü, gücün artmakta olduğunu gösterir."),
              ("İz", "Noktanın arkasındaki çizgi, oraya hangi yoldan geldiğini gösterir.")],
        opts=[("Borsa", "Türkiye'nin sektör endeksleri, başka bir borsanın sektörleri ya da “Bütün dünya” ile ülkeler."), ("Seri", "Sektörler, daha ayrıntılı sanayi kolları (yurt dışında) ya da kendi yazdığın semboller."), ("Semboller", "“Kendi seçimin” açıkken kodlar; yabancı hisse de olur. Ölçüt, ilk yazdığının borsa endeksidir. Paraları farklıysa hepsi dolara çevrilir."),
              ("Pencere, hafta", "Hesabın uzunluğu; kısaldıkça noktalar daha hızlı döner."), ("İz, hafta", "Her noktanın arkasında kaç haftalık yol görüneceği.")],
        yab="Yabancı borsaların bir yıllık geçmişi saklandığı için pencere en çok 30 haftadır. Sektörler bugünkü şirketlerle ve bugünkü değerleriyle hesaplanır.",
        care="Ölçütten güçlü olan sektör, piyasa düşerken para kaybettirebilir.", see="BIST SEKT BRD BORS", demo=[("RRG", "Borsa İstanbul'un sektörleri"), ("RRG ABD", "ABD'nin sektörleri"), ("RRG DÜNYA", "ülkeler, dolar cinsinden"), ("RRG AAPL MSFT NVDA", "yazdığın hisseler")]),
    "HARZ": dict(
        what="Halka arzlar, başından sonuna: SPK'da sıra bekleyen şirketler, fiyatı açıklananlar ve borsaya gelen hisselerin ilk günden bugüne getirisi.",
        read=[("Sırada bekleyen", "SPK'ya başvurmuş, borsada daha işlem görmeyen şirketler. Başvuru onay demek değildir."),
              ("Fiyattan ilk işleme", "Arz fiyatının açıklanmasından borsadaki ilk güne kadar geçen gün. Bu süreyi çok aşan arz ertelenmiş ya da geri çekilmiş olabilir."),
              ("XU100'e göre medyan", "Arzların ortadakinin endekse göre getirisi. Eksiyse arz alıp tutan çoğunluk endeksin gerisinde kalmış."),
              ("İlk gün kapanışının altında", "Son bir yılın arzlarından ilk gün kapanışının altında olanların payı.")],
        opts=[], care="SPK listeyi seyrek yeniler; listenin günü ekranda yazar. Getiri arz fiyatından değil ilk işlem gününün kapanışından ölçülür; arz fiyatı kaynakta yoktur.", see="CACS TAVAN OLAY", demo=[("HARZ", "sıradakiler ve bütün arzlar"), ("OLAY halka arz", "arzdan sonraki günlerin ortalaması")]),
    "CACS": dict(
        what="Sermaye işlemleri takvimi: kesinleşmiş temettü, bedelsiz ve bedelli tarihleri; ayrı sekmede genel kurullar.",
        read=[("Bedelsiz", "Şirketin parasız pay dağıtması: pay sayısı artar, fiyat aynı oranda düşer, elindekinin değeri değişmez."),
              ("Bedelli", "Ortaklardan para karşılığı yeni pay çıkarılması."), ("Verim", "Brüt temettü ÷ bugünkü fiyat.")],
        opts=[("Yaklaşan · Son 90 gün · Genel kurullar", "Tarihi belli işlemler, yeni yapılanlar ya da genel kurul günleri.")],
        care="Yalnız tarihi kesinleşenler buradadır; teklif aşamasındakiler `KAP` ekranında görünür.", see="DVD KAP HARZ", demo=[("CACS", "yaklaşanlar"), ("CACS genel kurullar", "genel kurul takvimi")]),
    "EQS": dict(
        what="Hisse tarayıcı: ölçüt yazarsın, uyan hisseler listelenir. “fk < 10 & roe > 20” hem ucuz hem kârlı şirketleri getirir.",
        read=[("Ölçüt yazımı", "& ve, | veya, ! değil. 10mr on milyar, 500mn beş yüz milyon. sek(fk) sektörün medyanı, sira(fk) 0–100 arası sıradır."),
              ("Hazır taramalar", "Ucuz ve kârlı, temettü, borçsuz, momentum… Tıklayıp içindeki sayıları değiştirebilirsin."),
              ("Yeni hisse girince haber ver", "Taramayı alarma çevirir: ölçüte yeni bir hisse girince bildirim gelir. Hangi borsayı tarıyorsan onda çalışır."),
              ("Medyan F/K", "Bulunanların ortadakinin değeri; altında bütün piyasanınki yazar.")],
        opts=[("Borsa", "Hangi borsanın hisseleri taransın. “Bütün dünya” orta ve büyük şirketleri tarar: `EQS dünya`."), ("Evren", "Tek bir yabancı borsada: bütün şirketler ya da bir endeksin üyeleri (`EQS DAX`). Borsa İstanbul'da endeksi komuta yaz: `EQS BIST 30 fk<8`.")],
        care="Bir ölçüsü hesaplanamayan hisse (zarar edenin F/K'sı gibi) o ölçütü geçemez. Yabancı şirketlerde büyüme, marj ve borç yalnız mali tablosu inmişlerde doludur, toplam puan yoktur. Bütün alanların listesi `FLDS` ekranında.",
        see="FLDS SKOR ALRT MOST", demo=[("EQS fk<10 & roe>20", "ucuz ve kârlı"), ("EQS dy>5 & nd<0", "yüksek temettü, borcundan çok nakit"), ("EQS ALMANYA fk<10", "Almanya'nın ucuz hisseleri"), ("EQS SP500 dy>4", "S&P 500'ün yüksek temettü verenleri")]),
    # -- dünya --
    "BORS": dict(
        what="Dünyanın borsaları tek tabloda: hangisi açık, endeksi ne yaptı, kaç hissesi yükseldi, şirketleri toplam ne ediyor. Satıra tıklayınca o borsanın içine girersin.",
        read=[("Yükselen", "Son günde yükselenlerin, fiyatı değişen hisseler içindeki payı."), ("200 gün üstü", "Kapanışı 200 günlük ortalamasının üstünde olan hisselerin oranı; borsanın uzun vadeli yönünü gösterir."),
              ("Seans saatleri", "Hangi borsanın kendi saatinle ne zaman açıldığı. Dikey çizgi şu andır; üzerine gelince oranın yerel saati de yazar."),
              ("~", "Endeks adının yanındaysa o endeksin geçmişi kaynakta yoktur: 1 hafta ve daha uzun getiriler borsanın en büyük şirketlerinin ağırlıklı ortalamasıdır."), ("★", "`AYAR borsalar` bölümünde izlemeye aldığın borsa.")],
        opts=[("Getiri", "Yerel para, dolar ya da TL. Ülkeleri birbiriyle kıyaslamak için dolar seç."), ("Bölge", "Yalnız o bölgenin borsaları.")],
        care="Kapalı günler hafta sonuna göre bilinir. Ülkenin resmî tatili, seans saatinde yeni fiyat gelmemesinden anlaşılır: Durum sütununda “işlem yok” yazar. “temettülü” yazan endeksler dağıtılan temettüyü de sayar; ötekilerden yılda birkaç puan yüksek çıkar.",
        see="MKT WEI MOST FX", demo=[("BORS", "bütün borsalar"), ("BORS dolar", "dolar bazında"), ("BORS avrupa", "yalnız Avrupa")]),
    "MKT": dict(
        what="Tek borsanın ana ekranı: endeksi, sektörleri, ısı haritası, hareketlileri, en değerli şirketleri ve çarpanları. Ülke, şehir ya da borsa adıyla açılır.",
        read=[("Yükselen / düşen", "Son günde kaç hissenin yükselip kaçının düştüğü."), ("Medyan F/K", "Şirketler F/K'sına göre dizildiğinde ortada kalan değer; ülkelerin ne kadar ucuz olduğunu kıyaslamak için."),
              ("En değerli şirketler", "Getiriler ve çarpanlar yan yana; sütun başlığına tıklayınca ona göre sıralanır.")],
        opts=[("Borsa", "Listeden seç ya da komuta yaz: `MKT JAPONYA`, `MKT TOKYO`."), ("Sektör", "O sektörün bütün şirketleri, sanayi kolları ve kârlılık ile F/K'yı yan yana koyan grafik gelir.")],
        care="Fiyat ve tutarlar o ülkenin parasıyladır. Türkiye dışında getiriler temettü içermez.", see="BORS IMAP EQS MOST", demo=[("MKT ALMANYA", "Almanya borsası"), ("MKT ABD Teknoloji", "ABD'nin teknoloji şirketleri"), ("MKT", "Borsa İstanbul")]),
    "WEI": dict(
        what="Dünya endeksleri: her ülkeden bir endeksin getirisi ve BIST'in aralarındaki yeri.",
        read=[("BIST 100, dolar", "Yabancı yatırımcının gözüyle BIST; altında kaçıncı sırada olduğu yazar."),
              ("Dünya medyanı", "Ülkelerin ortadaki getirisi. BIST'in hareketi dünyadan mı, kendinden mi, bununla ayrılır."),
              ("VIX", "ABD borsasının önümüzdeki 30 gün için beklediği oynaklık. 20'nin üstü tedirginlik sayılır.")],
        opts=[("Getiri", "Yerel para ya da dolar. Ülkeleri kıyaslamak için dolar seç."), ("Dönem", "Gün ile bir yıl arası.")],
        care="Borsalar farklı saatlerde kapanır; “Gün” sütunu her ülkenin kendi son seansıdır. DAX ve Bovespa gibi endeksler temettüyü de sayar, bu yüzden yüksek çıkar; hangileri olduğu tablonun altında yazar.", see="BORS IMOV ETFS WB FX", demo=[("WEI", "bugün"), ("WEI dolar", "dolar bazında"), ("SPX", "tek endeks: üyeleri ve ağırlıkları")]),
    "FX": dict(
        what="Kurlar: dolar, avro, sterlin ve gelişen ülke paraları; vadeli kur, reel kur ve hesap makinesi.",
        read=[("TL tutmak mı, dolar tutmak mı?", "“TL faizi, dolarla” sütunu “Dolar faizi”ni geçtiyse o sürede TL'de faizde kalmak daha çok kazandırmış."),
              ("Dolar/TL, 1 yıl", "Kurdaki artış; altında enflasyon. Kur enflasyondan az arttıysa TL reel olarak değerlenmiştir."),
              ("52 hafta", "Kurun son bir yıllık aralıktaki yeri: 0 dip, 100 zirve.")],
        opts=[("Özet · Çapraz · Gelişen paralar · TCMB · Reel kur · Vadeli · Hesaplayıcı", "Vadeli: piyasanın ileri tarih için fiyatladığı kur. Reel kur: enflasyon farkından arındırılmış kur. TCMB: resmî döviz ve efektif kurları."),
              ("Paralar · Göster · Dönem · Ortalama", "Açık sekmenin para kümesi, gösterilen değer ve süre."), ("Tutar · Şu paradan · Şuna · Tarih", "Hesaplayıcı: tutarı istediğin günün kuruyla çevirir.")],
        care="Vadeli kur tahmin değildir: bugünkü kura iki paranın faiz farkı eklenerek bulunur. TL faizi yüksek olduğu için ileri tarih hep daha yüksektir.",
        see="ECFC VIOP REEL EUB", demo=[("FX vadeli", "ileri tarihli dolar"), ("FX 100 USD TRY", "çevirme"), ("FX reel kur", "TL pahalı mı")]),
    "EMT": dict(
        what="Emtia ve altın: petrol, metal, tarım fiyatları; gram altının hesabı ve ürünlerin has altın değeri.",
        read=[("Ons ve kur ayrıştırması", "Gram altındaki değişimin ne kadarı ons fiyatından, ne kadarı dolar/TL'den geldi."),
              ("Yurt içi primi", "Borsa İstanbul'daki altının dünya fiyatından farkı. Yükselmesi içeride talebin ya da ithalat kısıtının arttığını gösterir."),
              ("Altın / gümüş", "Bir ons altın kaç ons gümüş eder.")],
        opts=[("Emtia · Altın · Oranlar", "Fiyat listesi, altın sayfası ya da iki emtianın birbirine oranı."), ("Getiri", "Dolar ya da TL ile."), ("Dönem", "Getiri çubuklarının süresi."), ("Oran", "Grafiği çizilecek oran.")],
        care="Çeyrek ve cumhuriyet altınının karşısındaki sayı içindeki has altının değeridir; kuyumcu fiyatında prim ve işçilik de vardır.", see="FX COT ETFS SPRD REEL", demo=[("EMT altın", "gram, çeyrek, ons"), ("EMT oranlar", "altın/gümüş ve ötekiler")]),
    "KRP": dict(
        what="Kripto paralar: ilk 50, Bitcoin'in durumu ve Türkiye'deki fiyat farkı.",
        read=[("Bitcoin baskınlığı", "Bitcoin'in toplam kripto değerindeki payı."),
              ("Dolara sabit paralar", "USDT, USDC gibi 1 dolara bağlı paraların payı. Yükselmesi paranın kenarda beklediğini gösterir."),
              ("Türkiye primi", "Kripto dolar Türkiye'de bankalar arası dolardan ne kadar pahalı. Döviz talebi artınca açılır.")],
        opts=[], care="Kripto hafta sonu da işlem görür; oynaklığı 365 güne göre hesaplanır.", see="FX CORR COMP", demo=[("KRP", "piyasa"), ("bitcoin", "tek para")]),
    "ETFS": dict(
        what="Borsa fonları (ETF): bir endeksi, sektörü, tahvili ya da emtiayı izleyen ve hisse gibi alınıp satılan fonlar. Her kutu bir fondur ve izlediği piyasanın yerine geçer; böylece bütün dünyanın dönemini tek ekranda görürsün.",
        read=[("Ne yükseldi, ne düştü", "Kutunun rengi seçili dönemin getirisidir; ölçek her sınıfta aynı, o yüzden tahviller soluk, kripto koyu durur."), ("Sektör dönüşü: S&P 500'e göre fark", "Artıdaki sektör ABD endeksinden iyi gitmiş."),
              ("Fonun kendi sayfası", "Kutuya tıklayınca: ne izlediği, dolar ve TL getirisi, dağıtımı, aynı sınıftaki fonlarla kıyası.")],
        opts=[("Görünüm", "Genel bakış harita, Liste süzülebilen tablo, Türkiye Borsa İstanbul'daki borsa fonları."), ("Pazar", "ABD'de ya da Avrupa'da işlem görenler. UCITS, Avrupa Birliği kurallarına uyan fon demektir."), ("Dönem", "Bir gün ile bir yıl arası."),
              ("Getiri", "Temettü dahil: dağıtılan para o gün aynı fona yeniden yatırılmış sayılır. ~ işaretli (listede soluk) sayı yalnız fiyat getirisidir: o fonun dağıtımları daha inmemiştir."), ("Para", "Aynı getirinin dolar ya da TL karşılığı."),
              ("Kapsam · Sınıf · Alt sınıf · İhraççı · Ne izler", "Listenin süzgeçleri. Bütün dizin 6000 kadar fondur; varsayılan, her piyasadan seçilmiş olanlar."), ("Kaldıraçlı ve ters olanlar da", "Endeksin günlük hareketini iki üç katına çıkaran ya da ters çeviren fonları da gösterir. Kat bir gün içindir; haftalar sonra getirinin katı çıkmaz.")],
        care="Petrol, doğal gaz ve tarım fonları malı değil vadeli sözleşmesini tutar; getirileri malın fiyatından çok ayrılabilir. Fonun yıllık ücreti kaynaklarda yoktur, ihraççının sayfasından bak.",
        see="WEI EMT FON BORS", demo=[("ETFS", "dünya haritası"), ("ETFS altın", "altını izleyen fonlar"), ("SPY ETFS", "tek fonun sayfası")]),
    "COT": dict(
        what="ABD vadeli piyasalarında büyük oyuncuların pozisyonu. CFTC'nin resmî raporundan; fonların altında, petrolde, avroda alıcı mı satıcı mı olduğunu gösterir.",
        read=[("Net", "Fonların alım eksi satım sözleşmeleri."), ("Yüzdelik, 3 yıl", "0 üç yılın en çok satılmış, 100 en çok alınmış hâli."),
              ("Aşırı uzun", "Net pozisyonu üç yılın en yüksek %5'inde olanlar: kalabalık alım. Haber ters gelirse satış hızlı olur.")],
        opts=[("Küme", "Metal, enerji, döviz… hangi ürünler."), ("Ürün", "Tek ürünün geçmişi: `COT altın`.")],
        care="Rapor birkaç gün geriden gelir; sonrasındaki fiyat hareketi bu sayılarda yoktur.", see="EMT FX WEI", demo=[("COT", "bütün ürünler"), ("COT altın", "altında fonların yeri")]),
    "GC": dict(
        what="Getiri eğrisi: aynı devletin 1 aylıktan 30 yıllığa kadar borçlanma faizleri tek çizgide.",
        read=[("10y − 2y", "Eğim. Eksiyse kısa faiz uzundan yüksektir (ters eğri): piyasa faiz indirimi bekliyor."),
              ("2 yıl − Fed faizi", "Piyasanın önümüzdeki iki yıl için indirim mi artırım mı beklediği."), ("Ne oldu?", "Kısa ve uzun ucun ayrı ayrı kaç baz puan oynadığı. 100 baz puan 1 puandır.")],
        opts=[("Eğri", "Ülke; Türkiye için TL ve dolar ayrı.")], care="Ters eğri ABD durgunluklarından önce görülmüştür ama her ters dönüş durgunluk getirmemiştir.",
        see="WB BOND ECFC", demo=[("GC", "ABD"), ("GC türkiye", "TL eğrisi")]),
    "WB": dict(
        what="Dünya devlet tahvili faizleri, ülke ülke ve vade vade.",
        read=[("Türkiye dolar primi", "Türkiye'nin dolarla borçlanırken ABD'den ne kadar fazla ödediği, baz puan."), ("İtalya − Almanya", "Avro bölgesinde risk algısı; açılması kaygının arttığını gösterir."),
              ("Reel, 10y", "10 yıllık faizden son yıllık enflasyon çıkınca kalan.")],
        opts=[("Vade", "2, 5, 10 ya da 30 yıl."), ("Değişim", "Çubukların süresi.")], care="Faiz yükselince tahvilin fiyatı düşer. Değişimler yüzde değil baz puandır (bp).", see="GC EUB BOND WEI", demo=[("WB", "10 yıllıklar"), ("WB 2 yıl", "kısa vade")]),
    "N": dict(
        what="Haberler: yerli ve yabancı 19 kaynağın başlıkları, birleştirilmiş ve konusuna göre ayrılmış. Sembolle yazınca o şirketin haberleri ve KAP bildirimleri gelir.",
        read=[("Haberlerde geçen şirketler", "Son üç günde adı en çok geçen hisseler."), ("Kaynaklar", "Hangi kaynağın çalıştığı ve son haberin saati.")],
        opts=[("Kaynak · Dil · Ara", "Başlıkları süzer."), ("Ekonomi dışı da · Fiyat ve spor haberleri de · Fiyat sayfaları ve şablon haberler de", "Varsayılan olarak gizlenen başlıkları da gösterir."), ("Bu haberlerde ara", "Şirketin haberleri içinde sözcük arar.")],
        yab="KAP bildirimi yoktur; İngilizce ya da Türkçe haberler gelir. Ülke adıyla o borsanın büyük şirketlerinin haberleri açılır: `N ALMANYA`.",
        care="Başlıklar kaynağın yazdığıdır; şirket eşlemesi ada göre yapılır, karışabilir. Adı geçmediği için gösterilmeyenlerin sayısı listenin altında yazar. Haberin tamamı kaynağın sitesinde açılır.", see="KAP GUN ECO", demo=[("N", "gündem"), ("THYAO N", "şirket haberleri")]),
    # -- makro --
    "MAC": dict(
        what="Türkiye ekonomisinin göstergeleri: enflasyon, faiz, rezerv, dış denge, büyüme, kredi, bütçe. Her sayının geçmişi bir tık ötededir.",
        read=[("Reel faiz", "Politika faizinden 12 ay sonrası için beklenen enflasyon çıkınca kalan. Artıysa para politikası sıkı sayılır."),
              ("Ana eğilim", "Son üç ayın hızının yıllığa çevrilmişi (Enflasyon bölümünde). Yıllık enflasyondan önce döner."),
              ("Swap hariç net rezerv", "Merkez bankasının dövizinden bankalardan ödünç aldığı çıkınca kalan."),
              ("5 yıldaki yeri", "Değerin son beş yıl içindeki sırası, 0–100. Yalnız sıradır, iyi ya da kötü demek değildir.")],
        opts=[("Bölüm", "Hangi konu: `MAC enflasyon`, `MAC faiz`, `MAC rezerv`."), ("Gösterim", "Tek seri açıkken düzey, yıllık değişim, reel değer gibi dönüşümler.")],
        care="Veriler farklı gecikmelerle gelir; her satırın yanında hangi aya ait olduğu yazar.", see="ECO ECFC REEL SERI EVDS", demo=[("MAC", "özet"), ("MAC enflasyon", "kalemler ve ana eğilim"), ("TUFE MAC", "tek serinin geçmişi")]),
    "ECFC": dict(
        what="Tahminler: enflasyon, faiz, dolar ve büyüme için kim ne bekliyor. TCMB anketi, IMF ve piyasa fiyatları yan yana.",
        read=[("Dolar/TL, 12 ay sonra", "Ankete katılanların beklediği kur; yanında vadeli piyasanın fiyatı. Vadeli kur faiz farkını taşır, tahmin değildir."),
              ("Kim ne bekliyor", "Aynı konuda üç kaynağın sayısı."), ("Anketler geçmişte ne kadar tuttu", "Beklentinin ortalama hatası; “Aynen sürer” sütunu, bugünkü değeri tahmin saymanın hatasıdır.")],
        opts=[("Görünüm", "Özet, anketin tamamı, geçmiş isabet, piyasanın ima ettiği ya da IMF."), ("Soru", "İsabeti ölçülecek anket sorusu."), ("Gösterge · Ülkeler", "IMF görünümünde karşılaştırılan veri ve ülke kümesi.")],
        care="Yüksek enflasyon yıllarında anketler gerçekleşeni hep düşük tahmin etti; İsabet görünümüne bakmadan sayıya güvenme.", see="FX MAC ECO GC", demo=[("ECFC", "özet"), ("ECFC isabet", "anket ne kadar tuttu")]),
    "ECO": dict(
        what="Ekonomik takvim: hangi veri ne zaman açıklanacak, ne bekleniyordu, ne geldi. Günler ve saatler kendi saatinledir.",
        read=[("Türkiye'de sıradaki", "En yakın TÜİK ya da TCMB açıklaması. Ülken başkaysa kutuda oranın verisi durur."), ("Sürpriz", "Gerçekleşen eksi beklenti. Piyasayı oynatan çoğu kez verinin kendisi değil bu farktır.")],
        opts=[("Ülke", "Bir ülke ya da hepsi."), ("Önem", "Düşük önemli olaylar varsayılan olarak gizlidir."), ("Hafta", "Geçmiş ve gelecek haftalar. Bir tarih de yazabilirsin: `ECO 15.01.2024`.")],
        care="Gerçekleşen değer ABD ve Türkiye için hesaplanır, öteki ülkelerde kaynak vermediği için boş kalır.", see="MAC ECFC CACS", demo=[("ECO", "bu hafta"), ("ECO 15.01.2024", "o tarihin haftası")]),
    "ECST": dict(
        what="Ülke karşılaştırması: büyüme, enflasyon, borç, cari denge ve gelir; geçmiş yıllar ve IMF'nin öngörüsü.",
        read=[("Cari denge", "Ülkenin dışarıyla alışverişinin sonucu, millî gelire oranı. Eksi, dışarıdan borç ya da yatırım gerektirir."),
              ("Kamu borcu", "Devletin borcu ÷ millî gelir."), ("göstergeler ve öngörüler", "Yanında ö olan yıllar öngörüdür.")],
        opts=[("Görünüm", "Tek ülke, tablo hâlinde kıyas ya da iki göstergeli saçılım."), ("Ülke", "Bakılacak ülke."), ("Ülkeler · Yıl · Sıralama grafiği", "Kıyasta hangi küme, hangi yıl, çubuklarda hangi gösterge."),
              ("Yatay · Dikey · Yatay eksen logaritmik", "Saçılımın eksenleri.")],
        care="IMF verisi yılda iki kez, nisan ve ekimde yenilenir.", see="WECO MAC ECFC WB", demo=[("ECST", "Türkiye"), ("ECST kıyas", "G20 ve gelişen ülkeler")]),
    "WIRP": dict(
        what="Faiz yolu: Fed, Avrupa, İngiltere ve Türkiye merkez bankalarından hangi toplantıda ne bekleniyor. Hesabı ve beklentinin geçmişte ne kadar tuttuğu da burada.",
        read=[("Beklenen faiz", "O toplantıdan sonrası için beklenen düzey."), ("İhtimal", "Beklenen değişimin 0,25 puana oranı. 21,5 baz puanlık beklenti, 0,25 puanlık artışa %86 ihtimal demektir."),
              ("Hesabı göster", "Ayın ortalama faizinden toplantı sonrası faize nasıl gidildiği, sayılarıyla."), ("Her toplantıdan sonra faiz nerede olabilir", "Toplantı toplantı bütün ihtimaller; koyu mavi az, açık mavi çok olası."),
              ("Ne kadar yanılıyor", "Geçmişteki beklentilerin ortalama sapması. Yanındaki sütun, “faiz hiç değişmez” diyenin sapmasıdır; beklenti ondan küçükse işe yarıyordur.")],
        opts=[("Merkez bankası", "ABD, avro bölgesi, İngiltere ya da Türkiye. Komuta yazman da yeter: `WIRP İngiltere`.")],
        care="Olasılık, bankanın 0,25 puanlık adımlarla gittiğini varsayar. Beklenti tahmin değildir: yeni veri geldikçe değişir. Tahvil eğrisinden okunan düzey yaklaşıktır, içinde vade primi de vardır.", see="GC WB ECO ECFC", demo=[("WIRP ABD", "Fed'den beklenen"), ("WIRP avro bölgesi", "Avrupa Merkez Bankası'ndan beklenen"), ("WIRP Türkiye", "TCMB'den beklenen")]),
    "WECO": dict(
        what="197 ülkenin ekonomisi yan yana: büyüme, enflasyon, faiz, borç, dış denge ve gelir; Türkiye her tabloda işaretlidir.",
        read=[("Reel faiz", "Politika faizi eksi son yıllık enflasyon. Artıdaysa faiz enflasyonun üstündedir."), ("Kamu borcu", "Devletin borcunun ülkenin bir yıllık üretimine (GSYH) oranı."), ("Cari denge", "Eksiyse ülke dışarıya sattığından çok harcıyor, farkı borç ya da yatırımla kapatıyor."),
              ("Soluk sayı", "O dönemin gerçekleşmesi değil: IMF tahmini ya da eski bir yıl. Üzerine gelince dönemi ve kaynağı yazar.")],
        opts=[("Görünüm", "Sıralama tek göstergeyi dizer; Saçılım iki göstergeyi karşılaştırır; Borsa ÷ ekonomi borsadaki şirketlerin değerini GSYH'ye böler; Benzeyenler seçtiğin ülkeye sayıca en yakın on ülkeyi bulur."),
              ("Ülkeler", "Borsası olanlar, G20, gelişenler, Avrupa Birliği ya da hepsi."), ("Konu", "Tablonun sütunları."), ("Yıl", "İçinde bulunduğun yıl ve sonrası IMF tahminidir."),
              ("Gösterge · Yatay · Dikey", "Sıralanan ya da saçılımın eksenlerine konan sayı."), ("Türkiye'siz yakınlaştır", "Türkiye uçta kaldığında öteki ülkelerin arası açılsın diye."), ("Ölçüt", "Benzeyenler görünümünde benzerliğin hangi sayılarla ölçüleceği."), ("Ülke · Kıyas", "Sayfası açılan ülke ve yanına konan ikinci, üçüncü ülke. Ülkenin adını komuta yazman da yeter: `WECO Çin`.")],
        care="Tanımlar ülkeden ülkeye biraz değişir; işsizlik ve bütçede küçük farkı büyütme. Enflasyonun son ay, yıl sonu ve yıl ortalaması ayrı sayılardır; ülkeleri aynı sütunda kıyasla.", see="ECST ECO BORS REEL", demo=[("WECO", "ülkeler tablosu"), ("WECO Brezilya", "Brezilya, Türkiye ile yan yana"), ("WECO cari denge", "cari dengeye göre sıralama")]),
    "REEL": dict(
        what="Gerçekte ne kazandın? Bir hissenin, endeksin, altının, dövizin, faizin ya da Bitcoin'in temettülerle, kendi paranla ve enflasyondan sonra bıraktığı; her ülke için.",
        read=[("Enflasyondan sonra", "Paranın, başlangıç günündeki alım gücüyle değeri. %40 kazandıran şey, enflasyon %30 ise gerçekte %7,7 kazandırmıştır."), ("Adım adım", "Kazancın nereden geldiği: fiyat, temettüler, kur; sonra enflasyonun götürdüğü."),
              ("Enflasyonla başa baş", "Alım gücünü korumak için gereken tutar. Tabloda bunun altında kalan, para olarak artsa da alım gücü kaybettirmiştir."),
              ("En kötü ve en iyi başlangıç", "Aynı varlığa başka aylarda başlasaydın ne olurdu. “Kazandırdı” sütunu, başlangıç aylarının yüzde kaçında alım gücünün arttığıdır.")],
        opts=[("Ülke · Ölçü", "Hangi ülkenin parası ve enflasyonu. Açılışta kendi ülken gelir; “Dolar” ABD enflasyonuyla ölçer. Komuta da yazılır: `AAPL REEL almanya`."), ("Görünüm", "Özet ya da takvim yıllarıyla yıl yıl."), ("Süre · Başlangıç", "Kaç yıl önce başladığın; “Tarih seç” gün sorar."),
              ("Tutar · Her ay eklenen", "Baştaki para ve düzenli yatırım. Aylık ekleme varsa yıllık oran para ağırlıklıdır."), ("Mevduat stopajı, %", "Yalnız Türkiye'de ve sembolsüz: faizden kesilen vergi. Sıfırda bırakırsan getiri vergisizdir."), ("Getiri", "Toplam ya da yıllık; Yıl yıl görünümünde gerçek ya da nominal.")],
        care="Fiyat endekslerinde temettü, konutta kira hesapta yoktur; adının yanında yazar. Türkiye dışında faiz satırı merkez bankasının politika faizidir, bankanın verdiği genelde biraz altındadır. Vergi ve komisyon düşülmez.",
        see="COMP MAC WECO EMT", demo=[("REEL", "ülkendeki seçenekler yan yana"), ("AAPL REEL", "Apple, kendi paranla"), ("7203.T REEL japonya", "Toyota, Japonya'daki yatırımcıya"), ("REEL 10000 01.01.2020", "o gün 10.000 koysaydın")]),
    "SERI": dict(
        what="Seri çizici: istediğin ekonomi ve fiyat serilerini üst üste çizer, aralarındaki ilişkiyi ölçer.",
        read=[("Zamanlama", "Bir serinin ötekinden kaç ay önce hareket ettiği."), ("Sonuç", "İlişkinin rastlantıdan ayrışıp ayrışmadığı."), ("Hazır kümeler", "Denenmiş seri takımları; tıklayınca çizilir.")],
        opts=[("Seriler", "Kodlar ya da adlar, virgülle: TUFE.Y, POLITIKA. FRED ve EVDS kodu da yazılır."), ("Dönüşüm", "Düzey, yıllık değişim, fark, ortalama, reel."), ("Eksen", "Kendi birimleriyle, ortak 100'den ya da standart puanla."),
              ("Dönem · Dönem değeri · Aralık", "Verinin sıklığı, dönemin hangi değeriyle çizileceği (son, ortalama, toplam) ve grafiğin uzunluğu."), ("İlişki · Karşı seri", "Korelasyonun değişimlerle mi düzeylerle mi, hangi seriyle hesaplanacağı.")],
        care="Birlikte yükselen iki seri birbirine bağlı olmayabilir; “Dönemlik değişimlerle” seçeneği bu yanılgıyı azaltır.", see="MAC EVDS CORR", demo=[("SERI", "enflasyon, faiz, beklenti"), ("SERI FRED.DGS10", "FRED'den ABD 10 yıllık faizi")]),
    "EVDS": dict(
        what="Merkez Bankası'nın veri arşivinde gezinti: konudan gruba, gruptan seriye inersin; seçtiğin seriyi programa katarsın.",
        read=[("Kataloğa ekle", "Seriyi kendi listene alır; artık adıyla aranır, `MAC`, `SERI` ve `GP` ekranlarında açılır.")],
        opts=[("Ara", "Grup ya da seri adında geçen sözcük."), ("Konu", "TCMB'nin ana başlıkları.")],
        care="Yüzlerce grup vardır; çoğu uzman içindir. Sık bakılanlar zaten `MAC` ekranındadır.", see="SERI MAC", demo=[("EVDS", "konular"), ("EVDS kredi", "adında kredi geçenler")]),
    # -- tahvil --
    "BOND": dict(
        what="Türk lirası devlet tahvilleri: her vadenin getirisi, TÜFE'ye endeksliler, değişken faizliler ve özel sektör kâğıtları.",
        read=[("2 yıllık", "Bugün alıp vadeye kadar tutunca yılda ne kazandıracağı, bileşik."),
              ("Eğim, 8 yıl − 2 yıl", "Eksiyse uzun vade kısadan düşük: piyasa faizin ve enflasyonun gerilemesini bekliyor."),
              ("Başabaş enflasyon", "Enflasyon bunun üstünde olursa TÜFE'ye endeksli, altında olursa sabit kuponlu tahvil daha çok kazandırır."),
              ("TLREF, bileşik", "Gecelik faizin yıllık karşılığı. Tahvilin getirisi bunun altındaysa piyasa indirim bekliyor.")],
        opts=[("Getiri", "Bileşik, faizin faizini de sayar; Basit saymaz. Mevduatla kıyaslarken ikisini de aynı türden al."), ("30 gündür işlem görmeyenler de", "Fiyatı eskimiş kâğıtları da listeler.")],
        care="Tahvilin fiyatı faiz yükselince düşer; vadeden önce satarsan zarar edebilirsin. Fiyatlar gün sonu bülteninden gelir.", see="YAS GC EUB REEL", demo=[("BOND", "bütün kâğıtlar"), ("YAS", "tek tahvilin hesabı")]),
    "EUB": dict(
        what="Türkiye'nin yurt dışında dolar ve avro ile çıkardığı tahviller (Eurobond) ve ülke primi.",
        read=[("Türkiye ülke primi", "Türkiye'nin dolarla borçlanırken ABD'den kaç baz puan fazla ödediği. Yükselmesi riskin arttığının işaretidir."),
              ("Alış satış makası", "Bankanın alış ve satış fiyatı arasındaki fark; hemen geri satarsan kaybedeceğin."),
              ("Dolar tahvili mi TL tahvil mi?", "Vade sonunda kur başabaş kurun üstünde kalırsa dolar tahvili, altında kalırsa TL tahvil daha çok kazandırmış olur.")],
        opts=[("Para birimi", "Dolar ya da avro tahvilleri."), ("Getiri", "Ortadan, alırken ya da satarken geçerli fiyattan.")],
        care="Fiyatlar tek bankanın (Ziraat) gösterge fiyatıdır; başka kurumda fark edebilir. Vergi ve kur kazancı hesapta yoktur.", see="YAS WB GC FX", demo=[("EUB", "dolar tahvilleri"), ("EUB avro", "avro tahvilleri")]),
    "YAS": dict(
        what="Tahvil hesap makinesi: getiriden fiyatı, fiyattan getiriyi bulur; faiz değişirse ne kazanıp kaybedeceğini gösterir.",
        read=[("Ödenecek fiyat", "Temiz fiyat + işlemiş faiz (son kupondan beri biriken): cebinden çıkacak olan."),
              ("Düzeltilmiş süre", "Faize duyarlılık. 2 ise getiri 1 puan artınca fiyat yaklaşık %2 düşer."),
              ("DV01", "Getiri 1 baz puan (0,01 puan) değişince elindeki tutarın kaç lira oynayacağı."),
              ("TLREF ile kıyas", "Aynı süre gecelik faizde kalsan ne kazanırdın.")],
        opts=[("Hesapla", "Getiriyi yazıp fiyatı ya da fiyatı yazıp getiriyi bul."), ("Valör · Vade · Yıllık kupon, % · Yılda kupon · Yöntem", "Kâğıdın özellikleri. Koduyla açarsan kendiliğinden dolar; valör paranın ve kâğıdın el değiştirdiği gündür."),
              ("Getiri, % · Temiz fiyat", "Hesabın başladığı sayı."), ("Nominal", "Kaç liralık kâğıt.")],
        care="Vergi hesapta yoktur. Kuponların aynı getiriyle yeniden yatırıldığı varsayılır.", see="BOND EUB GC", demo=[("YAS", "gösterge tahvil"), ("BOND", "listeden bir kâğıda tıkla")]),
    # -- vadeli, fon --
    "VIOP": dict(
        what="Vadeli piyasa: ileri bir tarihte bugünden belli fiyatla alım satım sözleşmeleri. Endeks, döviz, altın ve pay vadelileri ile fiyatların söylediği faiz.",
        read=[("Dolar/TL vadelisi", "Üç ay sonrası için bugün anlaşılan kur. Kur tahmini değildir, TL ile dolar faizi arasındaki farkı taşır."),
              ("Açık pozisyon", "Kapatılmamış sözleşmeler. Fiyat yükselirken artıyorsa harekete yeni para giriyor demektir."),
              ("BIST 30'un faizi", "Vadeliyle endeks arasındaki farkın yıllık karşılığı. Tahvil faizinin altındaysa vadeli ucuzdur."),
              ("Okunuşu", "Fiyat ile açık pozisyonun birlikte ne söylediği, kısa sözle.")],
        opts=[], care="Sözleşmenin küçük bir kısmı teminat olarak yatırılır; kazanç da kayıp da katlanır. Teminat tutarı burada yoktur.", see="FX OMON ACS", demo=[("VIOP", "bütün dayanaklar"), ("THYAO VIOP", "pay vadelisi")]),
    "OMON": dict(
        what="Opsiyonlar: belli fiyattan alma (alım) ya da satma (satım) hakkı. Zincir, ima edilen oynaklık ve strateji kurucu.",
        read=[("Oynaklık, 30 gün", "Opsiyon fiyatının içindeki beklenen oynaklık (örtük, zımni). Gerçekleşenden yüksekse opsiyonlar pahalıdır."),
              ("Beklenen oynama", "Fiyatların biçtiği aralık: yaklaşık üçte iki olasılıkla vade sonunda bunun içinde kalır."),
              ("Satım/alım", "1'in üstü, düşüşe karşı korunmanın ağır bastığını gösterir."),
              ("Hazır strateji", "Bir kalıp seç ya da zincirde fiyata tıklayıp opsiyon ekle: emir gönderilmez, yalnız hesaba girer. Vade sonunda hangi fiyatta ne kazanıp kaybedeceğin çizilir.")],
        opts=[("Vade", "Sözleşmelerin bitiş günü.")], care="Az işlem gören sözleşmede fiyat borsanın hesabıdır. Opsiyon satanın kaybı ödediğinden çok büyük olabilir.", see="VIOP HVT", demo=[("OMON", "BIST 30 opsiyonları"), ("THYAO OMON", "pay opsiyonları")]),
    "FON": dict(
        what="Yatırım, emeklilik ve borsa yatırım fonları: getiri, ücret, büyüklük ve paranın hangi fona girdiği. Fon koduyla tek fonun sayfası açılır.",
        read=[("Kümede yeri", "Fonun bir yıllık getirisinin benzer fonlar arasındaki sırası: 100 en iyi."),
              ("Reel 1 yıl", "Enflasyondan arındırılmış getiri."), ("Ücret", "Fonun her gün kendi varlığından kestiği yıllık ücret; açıklanan getiri bu düşülmüş hâlidir."),
              ("Giriş", "Yeni alınan paylardan satılanlar çıkınca kalan para; fonun kazancı buna girmez.")],
        opts=[("Tür", "Yatırım, emeklilik (BES) ya da borsa yatırım fonu."), ("Yalnız TEFAS'ta alınabilenler", "Herkese açık platformda satılmayan fonları gizler."), ("Küme · Risk · En az büyüklük", "Listeyi daraltır; risk 1 (düşük) ile 7 (yüksek) arasındadır."),
              ("Sütunlar", "Getiriler ya da para girişi ve yatırımcı sayısı.")],
        care="TEFAS fiyatı bir iş günü geriden gelir. Stopaj getiriden düşülmemiştir; oranı fonun Künye tablosunda yazar.", see="ETFS REEL COMP PORT", demo=[("FON", "bütün fonlar"), ("FON emeklilik", "BES fonları"), ("FON para piyasası", "kümeye göre süz"), ("GLDTR FON", "borsa yatırım fonu, borsadaki koduyla")]),
    # -- analiz --
    "TA": dict(
        what="Teknik görünüm: grafikteki göstergeler hazır okunmuş hâlde, destek ve dirençlerle birlikte.",
        read=[("Gösterge dengesi", "Kaç gösterge olumlu, kaçı olumsuz. Sayımdır, öngörü değildir."),
              ("Yakın direnç", "Fiyatın üstünde, geçmişte sık döndüğü ilk seviye; Yakın destek bunun alttaki karşılığıdır."),
              ("Bu sinyallerden sonra ne oldu?", "Aynı sinyal geçmişte bu hissede ne getirmiş; BIST hissesinde XU100 üyelerindeki sonucu da yazar.")],
        opts=[("Gösterge sıklığı", "Göstergeler günlük, haftalık ya da aylık mumlarla."), ("Hacim profili", "Hangi fiyatlarda çok işlem yapıldığının ölçüldüğü süre; hacmi olmayan sembolde (endeks, döviz) çıkmaz.")],
        yab="Sinyallerin geçmiş sonucu o borsanın ana endeksine göre ölçülür: ABD'de S&P 500, Almanya'da DAX.",
        care="Göstergelerin çoğu aynı fiyattan hesaplandığı için birbirini doğrulaması yeni bilgi sayılmaz.", see="GP SINY BTST LIKI", demo=[("THYAO TA", "hisse"), ("XU100 TA", "endeks"), ("SAP.DE TA", "Alman hissesi")]),
    "SINY": dict(
        what="Bugün hangi hissede hangi teknik sinyal oluştu ve o sinyal geçmişte işe yaramış mı.",
        read=[("Oluşan sinyaller", "Hisse, sinyal ve günü."),
              ("Karnesi, 20 gün", "Aynı sinyalden sonraki 20 günde endekse göre ortalama fark. Soluk yazılmışsa rastlantıdan ayrışmıyor."),
              ("Sinyal karnesi", "Bütün sinyallerin geçmiş sonucu; “t, 20 gün” 3'ün altındaysa fark şansla da çıkmış olabilir.")],
        opts=[("Borsa", "Başka bir ülkenin hisseleri: `SINY ABD`. İlk açılışta hisseler taranır; yüzde kaçının bittiği ekranda yazar."), ("Evren", "Hangi hisseler. Başka bir ülkenin büyük borsasında yerine “Şirketler” gelir: yalnız büyükler ya da küçükler de."), ("Süre", "Son gün ya da son birkaç günde oluşanlar."), ("Yön", "Yalnız olumlu ya da olumsuz sinyaller."), ("Sinyal", "Tek tür sinyal.")],
        yab="Sinyaller son bir yılın kapanışlarından bulunur; gün içi aralık ve hacim isteyenler aranmaz. Sinyal karnesi yalnız BIST içindir.",
        care="Sinyallerin çoğunun geçmişteki üstünlüğü yoktur ya da alım satım masrafını karşılamaz; karneye bakmadan kullanma.", see="TA BTST EQS MOST", demo=[("SINY", "bugün"), ("SINY olumlu 5 gün", "son beş günün olumlu sinyalleri"), ("SINY ALMANYA", "Almanya'nın orta ve büyük şirketleri")]),
    "BTST": dict(
        what="Bir al-sat kuralını geçmiş fiyatlarda dener: işe yarar mıydı, alıp beklemekten iyi miydi?",
        read=[("Yıllık", "Kuralın yıllık getirisi; altında “al-tut”, yani hisseyi alıp hiç satmamak."),
              ("En sert düşüş", "Yolda zirveden dibe en büyük kayıp: kuralı sürdürürken dayanman gereken."),
              ("Sonuca ne kadar güvenilir?", "Rastlantı ve ezber sınamaları. Çoğunu geçemeyen kural geçmişe uydurulmuş demektir.")],
        opts=[("Görünüm", "Özet, tek tek işlemler, ayar değişince sonuç, öteki hisselerde aynı kural, kural yazım kılavuzu."), ("Dönem", "Sınamanın uzunluğu."), ("Komisyon % · Kayma %", "Her alışta ve satışta düşülen masraf; kayma, emrin beklediğinden kötü fiyattan gerçekleşmesidir."),
              ("Zarar kes % · Kâr al % · İz süren % · En çok gün", "Kuraldan bağımsız çıkış koşulları; iz süren, ulaşılan en yüksek fiyattan geri çekilmeye bakar."), ("Nakit faizi", "Hissede değilken para gecelik faizde beklesin mi."),
              ("Satır · Sütun · Ölçü", "Duyarlılık görünümünde denenecek iki ayar ve bakılacak sonuç."), ("Evren", "Öteki hisseler görünümünde kuralın deneneceği küme.")],
        yab="Karşılaştırma kendi borsasının endeksiyledir, reel getiri hesaplanmaz. Bekleyen paranın faizi yalnız dolar ve avroda bilinir; ötekilerde nakit kazanmıyor sayılır. Tavan ve taban kilidi uygulanmaz; Londra, Paris ve Hong Kong'daki işlem vergisini Komisyon kutusuna sen eklersin.",
        care="Çok kural denersen biri şansla iyi çıkar. Karar kapanışta verilir, işlem ertesi günün açılışında yapılmış sayılır.", see="SINY FKT TA", demo=[("THYAO BTST", "50 günlük ortalama 200 günlüğün üstündeyken elde tutan kural"), ("XU100 BTST kural dili", "kural nasıl yazılır"), ("AAPL BTST", "ABD hissesinde aynı sınama")]),
    "BETA": dict(
        what="Endeks %1 oynadığında hissenin ne kadar oynadığı ve hareketin nereden geldiği.",
        read=[("Beta", "1,3 ise endeksten sert, 0,7 ise yumuşak oynar."), ("Açıklama gücü (R²)", "Hissenin hareketinin yüzde kaçı endeksten geliyor; kalanı kendine özgü."),
              ("Alfa, yıllık", "Endeks hareketi çıkınca kalan getiri. Yanında “belirsiz” yazıyorsa sıfırdan ayırt edilemiyor."), ("Çok etkenli model, haftalık", "Endeksin yanında dolar, faiz, petrol gibi etkenlerin payı. Etken oynarken ötekiler de geçmişteki gibi oynarsa ve hiç oynamazsa: iki sayı, `NEOLUR` ekranıyla aynı.")],
        opts=[("Ölçüt", "Neye göre: XU100 yerine XBANK ya da SPX yaz."), ("Sıklık · Pencere", "Günlük, haftalık, aylık getirilerle; ne kadar geriye."), ("Para birimi", "Getiriler TL ya da dolarla."), ("Modelde BIST 100", "Kaldırırsan öteki etkenlerin tek başına payı görünür.")],
        yab="Ölçüt kendi borsasının endeksidir (ABD'de S&P 500, Almanya'da DAX); sondaki kutunun adı da ona göre değişir. Ölçüte XU100 yazarsan BIST'e göre bakarsın; o zaman haftalık sıklığı seç, borsalar aynı saatte kapanmaz.",
        care="Beta sabit değildir; “Yuvarlanan beta” grafiği ne kadar değiştiğini gösterir.", see="HVT CORR FKT", demo=[("THYAO BETA", "BIST 100'e göre"), ("AAPL BETA", "ABD hissesi")]),
    "HVT": dict(
        what="Oynaklık: hissenin olağan bir günde ne kadar oynadığı, bugün sakin mi gergin mi olduğu ve kötü bir günde ne kaybettirebileceği.",
        read=[("Oynaklık, 20 gün", "Günlük getirilerin yıllığa çevrilmiş standart sapması. Yanındaki yüzdelik son beş yıldaki yeridir."),
              ("Olağan günlük hareket", "Günlerin kabaca üçte ikisi bu aralıkta kalır."), ("VaR %95, 1 gün", "Yüz günün 95'inde kayıp bundan küçük kalmış. Kalan beş günde ortalama kayıp da yanında yazar.")],
        opts=[("Pencere", "Oynaklığın ölçüldüğü gün sayısı."), ("Geçmiş", "Bugünün kıyaslandığı dönem.")],
        yab="Örtük oynaklık (opsiyon fiyatlarının beklediği) yalnız VIOP'ta opsiyonu olan hisselerde görünür.",
        care="Oynaklık yön söylemez. Günlük fiyat sınırı büyük düşüşü birkaç güne yaydığı için tek günlük ölçü riski küçük gösterebilir.", see="BETA OMON STRS", demo=[("THYAO HVT", "hisse"), ("dolar HVT", "dolar/TL")]),
    "CORR": dict(
        what="Hangi varlıklar birlikte, hangileri ters hareket ediyor. Çeşitlendirme gerçekten çeşitlendiriyor mu, bununla görülür.",
        read=[("Korelasyon haritası", "+1 aynı yönde, 0 ilişkisiz, −1 ters yönde. Hücreye tıklayınca iki varlığın bağının zamanla değişimi açılır."),
              ("Bağımsız varlık karşılığı", "Elindeki listenin gerçekte kaç ayrı varlığa denk olduğu. 12 hisse 3'e denk çıkabilir."), ("En çok değişen", "Bağı son dönemde en çok değişen çift.")],
        opts=[("Semboller", "Hazır kümede onun sembolleri yazar; değiştirip kendi listeni kurarsın: THYAO, GARAN, altın, dolar."), ("Küme", "Hazır listeler: varlıklar, BIST sektörleri, BIST 30, dünya borsaları, döviz ve emtia."), ("Sıklık · Pencere", "Getirilerin süresi ve ne kadar geriye bakılacağı."), ("Para birimi", "Kendi paralarıyla, TL ya da dolar bazında."), ("Çift", "Alttaki grafikte bağı izlenecek iki varlık.")],
        yab="Tek hisseyle açınca eşler aynı borsanın en değerli şirketleri arasından aranır, en çok bir yıl geriye gidilir. Farklı saatte kapanan borsaların günlük bağı olduğundan zayıf çıkar; haftalık seç: Apple ile Toyota'da günlük 0,09, haftalık 0,28.",
        care="Krizde bağlar güçlenir: sakin dönemde ilişkisiz görünen varlıklar birlikte düşebilir.", see="OPT BETA SPRD COMP", demo=[("CORR", "varlık sınıfları"), ("CORR THYAO GARAN altın dolar", "kendi listen"), ("CORR AAPL 7203.T", "iki ülkenin hissesi")]),
    "SPRD": dict(
        what="Makas: iki varlığın birbirine oranı. Biri ötekine göre pahalandı mı, oran eski yerine dönüyor mu?",
        read=[("z-skoru", "Oranın ortalamasından kaç standart sapma uzakta olduğu. 2'nin üstü olağan dışı."),
              ("Ortalamaya dönüş", "p değeri. 0,05'in altındaysa oranın ortalamasına döndüğüne dair kanıt var; büyükse makas daha da açılabilir."),
              ("Yarı ömür", "Sapmanın yarısının kapanması için geçen ortalama gün.")],
        opts=[("A · B", "İki sembol."), ("Yöntem", "Basit oran ya da iki hissenin geçmiş ilişkisine göre ağırlıklandırılmış fark."), ("Dönem · z penceresi", "Ortalamanın hesaplandığı süre."), ("Para birimi", "TL ya da dolar bazında."),
              ("Giriş z · Çıkış z", "Geçmiş testinde makasın ne kadar açılınca girilip ne kadar kapanınca çıkılacağı."), ("En çok p · En az |z|", "Çift taramasının süzgeci (sembolsüz görünümde).")],
        yab="Tek hisseyle açınca eş adayları aynı borsada, aynı sektörün en değerli şirketleri ve onunla en çok birlikte oynayanlardır. Paraları farklı iki hissede oran kur hareketini de içerir; Para birimi ile ikisini de dolara çevir.",
        care="Bir hisseyi alıp ötekini açığa satmayı gerektirir; açığa satış kısıtlanabilir ve ödünç pay bulunmayabilir.", see="CORR COMP ACS", demo=[("THYAO SPRD GARAN", "iki hisse"), ("SPRD", "sık izlenen oranlar ve çift taraması")]),
    "FKT": dict(
        what="Faktör testi: ucuz, küçük, sakin ya da yükselmekte olan hisseler geçmişte ötekilerden çok kazandırdı mı?",
        read=[("Üst dilim − evren", "Ölçütün seçtiği beşte birlik hisse grubunun, bütün gruba göre yıllık farkı."), ("t", "2,5'in altındaysa fark rastlantı olabilir."),
              ("Maliyet sonrası", "Alım satım masrafı düşünce kalan fark. Sık yenilenen ölçütlerde kazancın çoğu burada erir.")],
        opts=[("Görünüm", "Bütün ölçütlerin karnesi, tek ölçütün ayrıntısı ya da bugün seçtiği hisseler. Sembolle yazınca hissenin yeri de eklenir."), ("Evren", "Hangi hisseler arasında."), ("Faktör · Birlikte", "İncelenen ölçüt ve istersen yanına ikincisi."),
              ("Yenileme", "Listenin ne sıklıkla yeniden kurulduğu."), ("Dönem", "Sınamanın uzunluğu."), ("Maliyet %", "Her alım satımda düşülen masraf.")],
        care="On dört ölçüt denendiğinde biri şansla da iyi görünür. Geçmişteki üstünlük sürmeyebilir.", see="SKOR EQS BTST", demo=[("FKT", "karne"), ("THYAO FKT", "hisse hangi ölçütte önde")]),
    "OLAY": dict(
        what="Bir olaydan sonra hisse ortalama ne yapıyor: temettü, bedelsiz, halka arz, bilanço, tavan, endekse giriş ve kendi yazdığın kural.",
        read=[("+20", "Olaydan sonraki 20 işlem gününde XU100'e göre ortalama fark."), ("+20 medyan", "Ortadaki olayın sonucu. Ortalamadan çok düşükse sonucu birkaç uç örnek yaratıyordur."),
              ("Endeksi geçen", "Olayların yüzde kaçında hisse endeksten iyi gitmiş."), ("t", "2'nin altındaysa fark rastlantı olabilir."),
              ("Olağandan çok oynadığı", "ABD hissesinde: olaydan sonraki ilk günde fiyatın, hissenin olağan gününden çok değiştiği kez. Rastgele günlerin de yarısı böyledir; sayı yarıyı belirgin aşmıyorsa o tür bildirim fiyatı oynatmıyor demektir.")],
        opts=[("Olay", "Hangi olay; “Kendi kuralın” bir koşul yazdırır."), ("Evren", "Bütün paylar ya da endeks üyeleri."), ("Sonrası", "Kaç güne bakılacağı."), ("En az verim %", "Bundan küçük temettüler sayılmaz. Bedelsizde oran, sert yükseliş ve düşüşte günlük değişim için aynı eşik.")],
        yab="Olaylar şirketin ABD'deki resmî bildirimlerinin konusundan sayılır: bilanço, yönetici değişikliği, büyük sözleşme, yeni borç. Ölçüm bildirimden önceki kapanıştan başlar. “Eldeki şirketler” bu bilgisayarda sayfasını açtığın ABD şirketleridir; piyasanın bütününü temsil etmez.",
        care="Ölçüm olay gününün kapanışından başlar; tavanda kapanan hisseyi o fiyattan almak çoğu kez mümkün değildir. ABD hissesinde ondan az örnekte sonuç yazılmaz, yalnız aralık yazılır.", see="ERN KAP TAVAN SINY", demo=[("OLAY", "bütün olaylar"), ("OLAY temettü", "tek olay"), ("THYAO OLAY", "tek hisse"), ("AAPL OLAY", "Apple'da hangi bildirim fiyatı oynatıyor")]),
    # -- kişisel --
    "PORT": dict(
        what="Portföyün: neyin var, ne kazandın, endeksi ve enflasyonu geçtin mi, riskin nerede. İşlemleri `ISL` ekranından girersin.",
        read=[("Para ağırlıklı getiri, yıllık", "Paranın ne zaman girip çıktığını hesaba katar: senin kazancın bu."),
              ("Zaman ağırlıklı getiri", "Para giriş çıkışından arındırılmış; seçimlerinin başarısı. Endeksle bunu kıyasla."),
              ("Aynı para XU100'de", "Aynı günlerde aynı tutarı endekse koysaydın bugün ne olurdu."),
              ("Bakman gerekenler", "Yaklaşan temettü, eksik alış, eski fiyat gibi ilgilenmen gerekenler.")],
        opts=[("Portföy", "Birden çok portföyün varsa biri ya da hepsi."), ("Özet · Getiri · Risk · Temettü · Satışlar · Ayarlar", "Portföyün altı sayfası: `PORT risk`, `PORT temettü`…"), ("Birim", "TL, dolar, avro, gram altın ya da enflasyondan arındırılmış TL."),
              ("Katkı dönemi · Dönem", "Hangi varlığın ne kadar kazandırdığının ölçüldüğü süre."), ("Grupla", "Yabancı hissen varsa tabloyu ülkeye, para birimine ya da sektöre göre böler."), ("Geçmiş", "Risk sayfasında kaç yılın fiyatlarının kullanılacağı.")],
        yab="Maliyet ve fiyat sütunları hissenin kendi parasıyla, değer ve kâr TL iledir. “Kur etkisi”, toplam kârın ne kadarının kurdan geldiğidir. “Seans” sütunu fiyatın hangi günden kaldığını yazar. Borsalar farklı saatte kapandığı için risk beş günlük getirilerden ölçülür. Temettüden yurt dışında kesilen vergiyi Ayarlar sayfasındaki “Yurt dışı temettü kesintisi, %” kutusuna yaz; boşsa temettü brüt sayılır.",
        care="Maliyet ağırlıklı ortalama yöntemiyle hesaplanır; vergi dairesinin istediği yöntemden farklı olabilir. Endeks temettüyü içermez, portföyün içerir.",
        see="ISL STRS OPT MC MON", demo=[("PORT", "özet"), ("PORT risk", "risk nereden geliyor"), ("PORT temettü", "gelirin")]),
    "ISL": dict(
        what="Alım satım kayıtların. Tek tek girebilir ya da aracı kurumun tablosunu yapıştırabilirsin; portföyün bunlardan hesaplanır.",
        read=[("Alış ekle", "Sembol, adet, fiyat ve tarih yeter; komisyon boş kalırsa ayardaki oranla hesaplanır."),
              ("Uyarıya rağmen kaydet", "Fiyat o günün fiyatından çok uzaksa ya da kayıt tutmuyorsa program durur ve nedenini yazar. Doğruysa bu kutuyu işaretle."), ("Hesaba katılmayan satırlar", "Elinde olmayan payın satışı gibi tutmayan kayıtlar; nedeni yanında yazar."), ("İşlemler", "Satırdaki düğmelerle düzeltir ya da silersin.")],
        opts=[("Portföy", "Hangi portföyün işlemleri."), ("İşlemler · Toplu ekle · Kendiliğinden", "Toplu ekle: tablo yapıştırılır, önce önizleme gelir. Kendiliğinden: temettü ve bedelsiz gibi programın uyguladıkları."),
              ("Yeni işlem", "Alıştan satışa, temettüden para yatırmaya on iki tür."), ("Hepsi · Temettü ve kupon · Bedelsiz ve bölünme · Nakit", "Kendiliğinden sayfasında hangi olayların listeleneceği.")],
        yab="Fiyatı hissenin kendi parasıyla yaz: SAP.DE avro, 7203.T yen, SHEL.L sterlin (peni değil). TL karşılığı o günün kuruyla bulunur; kendi kurunu yazmak istersen sembolü yazınca çıkan “1 EUR kaç TL” kutusunu doldur. Aynı kod başka borsada da varsa kutunun altında öteki borsalar çıkar: SAN Paris'te Sanofi, Madrid'de Santander'dir.",
        care="Kayıtların yalnız bu bilgisayardadır. Toplu eklemeden önce kişisel verinin yedeği alınır.", see="PORT AYAR MON", demo=[("ISL", "işlem gir"), ("ISL toplu ekle", "ekstre yapıştır"), ("THYAO ISL", "bir hissenin işlemleri")]),
    "MON": dict(
        what="İzleme listelerin: istediğin sembollerin fiyatı, getirisi ve sıradaki olayı tek tabloda.",
        read=[("Sonraki olay", "Yaklaşan temettü ya da bilanço günü."), ("Hedefe", "Analist hedef fiyatına kalan yüzde."), ("52 hafta", "Fiyatın son bir yılın dibi ile zirvesi arasındaki yeri: 0 dip, 100 zirve.")],
        opts=[("Liste", "Birden çok listen varsa hangisi."), ("Fiyat · Teknik ve değerleme", "Getiri sütunları ya da RSI, ortalamalar, F/K ve puan."), ("Grupla", "Kendi sıran yerine türe ya da sektöre, yabancı hissen varsa ülkeye, borsaya ve para birimine göre dizer.")],
        yab="“Seans”, fiyatın o borsanın hangi gününden kaldığını yazar; ülkeler farklı günlerde kapalı olabilir. Dönem getirileri hissenin kendi parasıyladır ve temettüsünü içermez; BIST hissesinde içerir.", care="En üstteki liste ana ekranda da görünür. Satırın sonundaki düğmelerle sırayı değiştirir ya da çıkarırsın.", see="ALRT PORT COMP", demo=[("MON", "listelerin")]),
    "ALRT": dict(
        what="Alarmlar: fiyat bir seviyeye gelince, bilanço açıklanınca ya da yazdığın koşul sağlanınca haber verir.",
        read=[("Kurulu alarmlar", "Şu anki değer ve alarma ne kadar kaldığı."), ("Yön", "“Kendiliğinden” bırakırsan yazdığın sayı bugünkünün üstündeyse oraya çıkınca, altındaysa inince çalar."), ("Tek tıkla kur", "Sembolle açınca hazır seçenekler: 52 hafta zirvesi, ortalamaların kesişmesi, bildirim gelmesi. “1 yılda”, alarm kurulu olsaydı son bir yılda kaç kez çalacağıdır."), ("Tarama alarmı", "Tarayıcıda (`EQS`) “Yeni hisse girince haber ver” ile kurulur; ölçüte yeni giren hisseyi bildirir, her borsada çalışır."), ("Bildirim geçmişi", "Çalan alarmlar.")],
        opts=[("Ne olunca", "Fiyat, günlük değişim, hacim, RSI, F/K, yabancı payı, KAP bildirimi, SEC'e önemli bildirim, bilanço ya da serbest koşul.")],
        yab="Fiyat eşiğini hissenin kendi parasıyla yaz: Apple için dolar. Fiyat kendi borsası açıkken üç dakikada bir yenilenir; borsası kapalıyken alarm çalmaz. KAP bildirimi, bilanço ve yabancı payı alarmı yalnız BIST'tedir. ABD'ye bildirim veren şirkette “SEC'e önemli bildirim” seçilir; sembolü boş bırakırsan portföyündeki ve izleme listelerindeki en çok 30 şirkete birden bakar. Kuruma şirket başına birkaç saatte bir sorulur, haber anında gelmez.",
        care="Program açıkken yarım dakikada bir denetlenir; BIST fiyatı 15 dakika gecikmelidir. Kapalıyken değen seviye, program açılınca bildirilir. Bilgisayarın bildirim göstermesi için tarayıcının iznini vermen gerekir.",
        see="MON EQS NOT", demo=[("THYAO ALRT 340", "340 TL için fiyat alarmı formu"), ("THYAO/XU100 ALRT", "hissenin endekse oranı için alarm"), ("ALRT", "bütün alarmların")]),
    "NOT": dict(
        what="Notların: neyi neden aldığını ya da beklediğini yaz; o günkü fiyat yanına kaydedilir.",
        read=[("O günden beri", "Notu yazdığın günden bugüne fiyatın değişimi. Kararını sonradan böyle sınarsın.")],
        opts=[("Ara", "Notların içinde geçen sözcük."), ("Etiket", "Aynı etiketi verdiğin notlar.")], care="Notlar kişisel veri yedeğine girer, dışarı gönderilmez.", see="PORT MON ALRT", demo=[("NOT", "bütün notlar"), ("THYAO NOT", "hisseye not")]),
    "MC": dict(
        what="Monte Carlo: portföyün önümüzdeki yıllarını binlerce kez rastgele yürütüp nerelerde bitebileceğini gösterir.",
        read=[("Medyan sonuç", "Yolların yarısı bunun üstünde biter."), ("Kötü durum", "Yirmi yoldan biri bundan da kötü biter."), ("Yatırılanın altında kalma", "Koyduğundan az parayla bitirme olasılığı."), ("Varsayım yanlışsa", "Büyüme beklenenden az ya da çok olursa sonucun ne olacağı.")],
        opts=[("Portföy · Portföy yerine liste", "Kendi portföyün ya da buraya yazdığın semboller."), ("Ufuk", "Kaç yıl."), ("Birim", "Bugünün alım gücüyle ya da o günün parasıyla."), ("Geçmiş", "İniş çıkışların hangi yıllardan öğrenileceği."),
              ("Büyüme varsayımı · Hisse primi, % · Yıllık büyüme, %", "Ortalama getiri nereden gelsin; hisse primi, hissenin risksiz faizin üstünde kazandırdığı varsayılan pay."), ("Yöntem", "Yolların nasıl üretildiği."), ("Başlangıç, TL · Aylık ekleme (çekiş için eksi) · Hedef, TL", "Ne kadarla başladığın, her ay ne eklediğin, neye ulaşmak istediğin.")],
        yab="Portföydeki yabancı hissenin betası kendi borsasının endeksine göre ölçülür; sonuçlar yine TL iledir.",
        care="Sonuç en çok büyüme varsayımına bağlıdır. Tahmin değil, olabileceklerin aralığıdır.", see="STRS OPT PORT", demo=[("MC", "portföyün"), ("MC THYAO GARAN altın", "yazdığın liste, eşit ağırlıkla")]),
    "OPT": dict(
        what="Aynı varlıklarla daha düşük risk mümkün mü? Seçtiğin hedefe göre ağırlıkları hesaplar, bugünkü portföyünle arasındaki farkı yazar.",
        read=[("Değişmesi gereken", "Portföyün yüzde kaçı hedeften farklı duruyor."), ("Etkin sınır", "Çizgi, bu varlıklarla her oynaklık düzeyinde ulaşılabilen en yüksek beklenen getiri. Bugünkü yerin çizginin altındaysa daha iyi bir dağılım var."),
              ("Dönem dışı sınama", "Ağırlıklar geçmişte yalnız o güne kadarki bilgiyle kurulsaydı ne yapardı.")],
        opts=[("Portföy · Portföy yerine liste", "Kendi portföyün ya da yazdığın semboller."), ("Hedef", "En düşük risk, riskin eşit bölüşülmesi, en yüksek Sharpe ya da eşit ağırlık."), ("Beklenen getiri · Hisse primi, %", "Getirinin neye göre varsayılacağı."), ("En çok, %", "Tek varlığa verilebilecek üst sınır."), ("Geçmiş", "Risk hesabında kullanılan yıllar.")],
        yab="Yabancı hissenin betası kendi borsasının endeksine göredir; kurun, iki paranın faiz farkı kadar artacağı varsayılır.",
        care="Komisyon ve vergi, farkı kapatmayı değersiz kılabilir. Hesaptır, yatırım tavsiyesi değildir.", see="PORT CORR STRS", demo=[("OPT", "portföyün"), ("OPT THYAO GARAN altın TUPRS", "yazdığın liste")]),
    "STRS": dict(
        what="Stres testi: 2008, 2020 ya da 2022 bugünkü portföyünle yeniden yaşansa ne kaybederdin? Borsa, faiz, kur ya da petrol sert oynasa ne olur?",
        read=[("Geçmiş dönemler", "Dönemler portföyün ülkesine göre seçilir: ABD ve Avrupa'da 2000–2002'den 2025 gümrük vergilerine dokuz dönem, Türkiye'de 2016'dan bugüne kur şokları, salgın, deprem ve seçim. Sonuçlar portföyün parasıyladır."),
              ("Kestirilen", "Portföyün ne kadarının o günlerde fiyatı yoktu da sektörünün ya da borsasının endeksiyle dolduruldu. Yüksekse sonuç kabadır."), ("Portföyün kendi en kötü dönemleri", "Bugünkü ağırlıklarla geçmişin en sert düşüşleri ve toparlanmanın kaç gün sürdüğü."),
              ("Onlarla birlikte · Yalnız bu", "Varsayımsal şoklarda iki ayrı soru: öteki etkenler geçmişteki gibi eşlik ederse ne olur, hiç oynamazsa ne olur. Birincisi `NEOLUR` ekranının sayısıdır."), ("Olası aralık", "Geçmişte dört yılın üçünde etki bu aralıkta kaldı. Soluk sayının yönünü geçmiş ayırt edemiyor.")],
        opts=[("Portföy · Portföy yerine liste", "Kendi portföyün ya da yazdığın semboller."), ("Geçmiş dönemler · Varsayımsal şoklar", "Yaşanmış krizler ya da tek tek etkenlerin sert oynaması."), ("Ayrıntı", "Varlık varlık dökümü gösterilecek dönem."),
              ("Etken kutuları", "Kendi senaryon: örneğin BIST 100 −15, dolar 25, faiz 5 puan. Yazmadığın etkenler kendiliğinden oynar."), ("Dokunulmayan etkenler", "Alttaki duyarlık tablosunda ötekiler kendiliğinden oynasın mı, yerinde mi dursun.")],
        yab="Dönemler, kıyas ve para, ağırlığın en çok olduğu borsadan gelir: Apple ağırlıklı portföyde S&P 500 ve dolar, SAP ağırlıklıda DAX ve avro.",
        care="Her kriz ötekinden farklıdır; geçmişte olmayan bir şey burada görünmez.", see="NEOLUR PORT MC HVT", demo=[("STRS", "geçmiş krizler"), ("AAPL STRS", "tek hisse"), ("STRS THYAO GARAN altın", "yazdığın liste")]),
    "NEOLUR": dict(
        what="Faiz artarsa, dolar yükselirse, petrol fırlarsa ya da borsa düşerse ne olur? Kaydırıcıyı oynat: portföyüne, sektörlere, hisselere, tahvile ve altına etkisi o anda hesaplanır, altında geçmişte gerçekten ne olduğu yazar.",
        read=[("Etki · Olası aralık", "Beklenen değişim ve geçmişte dört yılın üçünde içinde kaldığı aralık. Soluk satırda geçmiş yönü ayırt edemiyor; o sayıya güvenme."), ("Kaydırıcılar", "Oynattığın etken dediğin kadar değişir. Dokunmadıkların, geçmişte ona nasıl eşlik ettiyse öyle oynar ve “kendiliğinden” yazar. Kutuya yeni düzeyi de yazabilirsin."),
              ("Geçmişte benzer dönemler", "Etkenin yarım yılda en az o kadar oynadığı dönemler ve o sırada yaşananlar. Ölçüm ile yaşanan uyuşmuyorsa ikisi de yazar."), ("Kalem kalem", "Portföyünde etkinin hangi varlıktan geldiği.")],
        opts=[("Ülke", "Etkenler, sektörler ve hisseler o ülkeninkidir; portföyün de onun parasıyla ölçülür."), ("Portföy · Portföy yerine liste", "Kendi portföyün ya da yazdığın semboller."), ("Hazır senaryolar", "Faiz, petrol, dolar ve borsa için tek tıkla açılan hareketler."), ("Dokunmadığın etkenler", "Kendiliğinden oynasın ya da yerinde dursun. İki ayrı sorudur, sayıları da ayrı çıkar.")],
        yab="Uzun geçmişi olmayan yabancı hissenin duyarlığı sektörünün fonundan ya da borsasının endeksinden beta ile bulunur; kendi son yılı buna eklenir.",
        care="Geçmişteki ortalama tepkidir, tahmin değildir. Faizin neden arttığı sonucu değiştirir: büyüme yüzünden artan faiz ile enflasyon korkusundan artan aynı şeyi yapmaz.", see="STRS BETA SEKT GC", demo=[("NEOLUR", "faiz artarsa ne olur"), ("AAPL NEOLUR", "tek hisse"), ("NEOLUR THYAO GARAN altın", "yazdığın liste")]),
    # -- sistem --
    "HELP": dict(
        what="Bu rehber. Bölümler yukarıdaki düğmelerdedir; “Ara” kutusu ekranlarda, terimlerde ve sorularda birlikte arar.",
        read=[("Ekran yardımı", "Herhangi bir ekranda ? tuşuna ya da başlıktaki ? düğmesine bas: o ekranın yardımı yanda açılır, yeniden basınca kapanır.")],
        opts=[("Bölüm", "Rehberin bölümleri."), ("Ara", "Yazdıkça bulur: temettü, F/K, yazdır.")], care="", see="DURUM AYAR FLDS", demo=[("HELP GP", "bir ekranın yardımı"), ("HELP terimler", "sözlük"), ("HELP stopaj", "yardımda arama")]),
    "FLDS": dict(
        what="Hisse tarayıcısında (`EQS`) ve alarmlarda kullanılan bütün alanların listesi: kodu, birimi ve formülü.",
        read=[("Kod", "Ölçüt yazarken kullanılan kısa ad: fk, roe, dy."), ("Formül", "Sayının tam olarak nasıl hesaplandığı.")], opts=[], care="Bazı alanlar yalnız bankalarda ya da sigortacılarda vardır; son sütunda yazar.", see="EQS ALRT SKOR", demo=[("FLDS", "alanlar"), ("EQS dy>5 & nd<0", "kodlarla tarama")]),
    "NEDEN": dict(
        what="Hisse o gün neden oynadı. Hareketi piyasanın, sektörün, kurun ve şirketin kendi payına böler; şirketin payı için bulduğu nedenleri kanıtıyla sıralar.",
        read=[("Paylar", "Piyasanın payı, hissenin geçmişte endeksle birlikte ne kadar oynadığından hesaplanır. Kalan, şirketin kendi hareketidir."),
              ("Olası nedenler", "Bildirim, bilanço ve haberler gücüne göre sıralanır. Yanındaki işaret kanıtın ne kadar sağlam olduğunu gösterir."), ("Sert günler", "Hissenin son dönemde en çok oynadığı günler; güne tıklayınca o günün nedeni açılır.")],
        opts=[], care="Neden kesin değildir: aynı gün çıkan haberin fiyatı oynattığı kanıtlanamaz. Açık bir neden bulunamazsa ekran bunu söyler.", see="N KAP GP GUN", demo=[("NVDA NEDEN", "son işlem günü"), ("THYAO NEDEN", "Borsa İstanbul'da")]),
    "EQBT": dict(
        what="Tarama testi: hisse taramanda kullandığın ölçüt geçmişte işe yarar mıydı? Her çeyrekte yalnız o gün bilinen verilerle listeyi yeniden kurar, komisyonu düşer ve endeksle karşılaştırır.",
        read=[("Endeksi geçme payı", "Listenin kaç dönemde endeksten iyi olduğu. Yarıya yakınsa ölçütün etkisi rastlantıdan ayrılamaz."), ("Rastgele seçim", "Aynı sayıda hisse kurayla seçilseydi ne olurdu; ölçütün gerçekten bir şey kattığını bu gösterir.")],
        opts=[], care="Geçmişte işe yarayan ölçüt gelecekte yaramayabilir. Çok sayıda ölçüt deneyip en iyisini seçmek yanıltır.", see="EQS DON FKT BTST", demo=[("EQBT BIST fk<8 & roe>20", "ucuz ve kârlı şirketler")]),
    "DON": dict(
        what="Bugünkü listeni bugünkü fiyatlarla saklar. Haftalar sonra açtığında listenin endeksi geçip geçmediğini görürsün.",
        read=[("Endekse göre", "Saklandığı günden beri listenin getirisi ile endeksinki arasındaki fark.")],
        opts=[], care="Birkaç haftalık sonuç az şey söyler.", see="EQBT EQS MON", demo=[("DON", "saklanan listeler")]),
    "DURUM": dict(
        what="Program, veri kaynakları ve 51 borsa için ışıklar: hangisi çalışıyor, hangisi gecikti, bu neyi etkiliyor ve ne yapabilirsin. Üst çubuktaki ışık buranın özetidir.",
        read=[("En üstteki cümle", "Sonuç tek satırda. ● işaretliyse yapman gereken bir şey yok."), ("● ▲ ■ ○", "Çalışıyor, gecikti, çalışmıyor, bekliyor. ▲ yanında “uyarı” yazıyorsa gecikme değil, bakman gereken bir şeydir: diskte yer azalması gibi. ○ sırası gelmemiş ya da senin kapattığın kaynaktır, sorun sayılmaz."),
              ("Neden, Neyi etkiliyor, Ne yapmalı", "Yalnız yeşil olmayanlar için yazar. Etkilenen ekranların kodu tıklanır."), ("Şimdi hepsini dene", "Yeşil olmayanları sırayla dener, en sık beş dakikada bir. Satırdaki “şimdi dene” yalnız onu dener."),
              ("Eldeki veri", "Verinin ait olduğu gün. Tatilde ve hafta sonu son işlem günüdür, ışık yine yeşildir."), ("Son 48 saat", "Her çubuk bir saat. Boyu uzadıkça sorun büyüktür: kısa alındı, orta aksadı, tam boy alınamadı."),
              ("Dünya borsaları", "Her kutu bir borsa: son kapanış günü ve hisselerinin yüzde kaçının fiyatı o kapanıştan sonra alındı.")],
        opts=[("Görünüm", "Özet ışıkları, Ayrıntı kaynakların yanıt süresini ve arka plan işlerini gösterir; ikincisi `SRC` yazınca da açılır.")],
        care="Bir kaynağın birkaç dakika yanıt vermemesi olağandır; program kendiliğinden yeniden dener. Yeşil, verinin anlık olduğunu söylemez: BIST fiyatı yine 15 dakika gecikmelidir.", see="SRC AYAR HELP", demo=[("DURUM", "her şey çalışıyor mu"), ("DURUM ayrıntı", "kaynaklar ve işler")]),
    "YENI": dict(
        what="Son sürümde eklenenler. Her satır bir soru; yanındaki komut yanıtını açar.",
        read=[("Sorular", "Bir şirkete bakarken, kendi paran, fikrini sınamak ve piyasa diye bölünmüştür. Komuta tıklayınca örnek bir sembolle açılır; kendi sembolünü yazarak yineleyebilirsin.")], opts=[],
        care="Bütün ekranların listesi yardımın kendisindedir.", see="HELP AYAR TOP", demo=[("YENI", "neler eklendi")]),
    "SRC": dict(
        what="`DURUM` ekranının ayrıntılı görünümü: her kaynağın yanıt süresi ve hata oranı, arka plan işleri, eldeki verinin kapsamı.",
        read=[("Durum", "● yanıt veriyor, ▲ son deneme başarısız, ■ üst üste başarısız, ○ hiç denenmedi. Eldeki son veri durur; yerine geçen kaynak varsa oraya geçilir."), ("Hata oranı", "İlk günden beri boşa çıkan isteklerin payı. Birkaç puan olağandır, istek yeniden denenir."), ("Beslediği ekranlar", "O kaynak susunca hangi ekranların eski kalacağı."),
              ("Arka plan işleri", "Bir veriyi hemen yeniletmek için satırındaki “çalıştır” düğmesine bas. “Dünya borsaları, bir yıllık geçmiş” gibi uzun işler saatler sürer."), ("Karantina", "Kurala uymadığı için ekrana alınmayan kayıtlar ve nedeni. Boş olması iyidir.")],
        opts=[("Görünüm", "Özet, ışıkları ve ne yapılacağını gösterir.")], care="İstemediğin kaynak `AYAR veri kaynakları` bölümünden kapatılır; kapalı kaynak hata sayılmaz.", see="DURUM AYAR HELP", demo=[("SRC", "kaynaklar ve işler")]),
    "AYAR": dict(
        what="Terminalin sana göre değişebilen her şeyi. Bölüm üstteki düğmelerden seçilir ya da komuta yazılır: `AYAR favoriler`. Hiçbir şeye dokunmazsan terminal ilk günkü gibi kalır.",
        read=[("Kaydet düğmesi yok", "Seçtiğin anda uygulanır ve saklanır."), ("Son değişikliği geri al", "Bir adım geri götürür. Yanındaki düğme yalnız açık olan bölümü ilk hâline döndürür; o da geri alınabilir.")],
        opts=[("Görünüm", "Tema, vurgu rengi, artış ve azalış renkleri (renk körlüğüne uygun olanı da var), yazı boyu, satır sıklığı; dil ve ekrandaki saatler: bilgisayarının saati, borsanın saati ya da seçeceğin bir şehir."), ("Ana ekran", "Program açılınca ne geleceği; `TOP` ekranının kutuları ve hangi bölümlerinin görüneceği."),
              ("Üst şerit", "Üst çubukta hangi fiyatların, hangi sırayla duracağı; sabit mi, akar mı."), ("Borsalar", "Ülken: ana ekran, üst şerit, para birimi, enflasyon, risksiz faiz ve kıyas endeksi ondan gelir; ayrıca seçtiğin bir ayar değişmez. Borsa seçilen ekranların hangi ülkeyle açılacağı ve izlediğin borsalar da buradadır."), ("Veri kaynakları", "İşaretini kaldırdığın kaynağa hiç istek gitmez; oradan gelen veri son hâliyle kalır."),
              ("Varsayılanlar", "Grafiğin dönemi ve türü, portföyün para birimi, komisyon, risksiz faiz, fiyatların ne sıklıkla sorulacağı."), ("Favoriler", "Üst çubuğun altında duran komutların. Panel başlığındaki yıldız da ekler."),
              ("Kısayollar", "Bir ada ya da tuşa birkaç komut bağlar: “sabah” yazınca dört ekran yan yana açılır."), ("Düzenler", "Bir sekmenin panellerini adıyla saklar; “düzen sabah turu” yazınca yeniden açılır."),
              ("Taşıma ve erişim", "Yedekler, başka bilgisayara kopya, telefondan bağlanma, isteğe bağlı anahtarlar.")],
        care="Ayar dosyasına portföy, notlar, alarmlar ve anahtarlar girmez; onları “Başka bilgisayara taşı” götürür. Ağdan erişim ve kapı numarası programı yeniden başlatınca geçerli olur.",
        see="DURUM HELP TOP", demo=[("AYAR üst şerit", "üst çubuktaki fiyatlar"), ("AYAR favoriler", "favorilerini düzenle"), ("AYAR düzenler", "kayıtlı düzenler"), ("AYAR taşıma ve erişim", "yedek, kopya, telefon")]),
    "API": dict(
        what="Kendi programından terminalin verisine ulaşmak için adresler ve bir Python örneği.",
        read=[("Adresler", "Terminalin adresinin sonuna ekleyip tarayıcıda açınca ne döndüğünü görürsün.")], opts=[], care="Yalnız program açıkken ve bu bilgisayardan çalışır.", see="FLDS SRC", demo=[("API", "adresler")]),
}

# -- rehberin bölümleri: (küme, [(ad, metin ya da komut, …)]) --
def _baslangic() -> tuple:
    """“Bir ekran nasıl açılır”: Türkiye dışında örnekler Amerikan hissesiyle, İngilizcede sözler İngilizce"""
    ad, xs = START[0]
    if ev.ev().id == "TR":
        return START[0]
    en = {"THYAO GP hafta": "AAPL GP week", "temettü verenler": "dividend stocks"} if dil.secili() == "en" else {}
    oran = ("İki sembolün oranı", "Hissenin endeks fonuna göre gidişi. Araya / koyarak herhangi iki sembolü bölebilirsin.", "AAPL/SPY GP")
    return ad, [oran if k.startswith("THYAO/") else (a, m, en.get(k, k.replace("THYAO", "AAPL"))) for a, m, k in xs]


START = [
    ("Bir ekran nasıl açılır", [
        ("Yalnız sembol", "Şirketin özeti gelir. Kodu bilmiyorsan adını yaz: garanti, koç holding, apple, altın, bitcoin.", "THYAO"),
        ("Sembol + ekran", "Fiyat grafiği. GP ekranın kodudur; “thyao grafik” de aynı yeri açar.", "THYAO GP"),
        ("Sembol + ekran + seçenek", "Haftalık grafik. Seçenek, ekranın üstündeki düğmelerden birinin adıdır. Bir ekran açıkken yalnız “GP hafta” da yeter: açık olan sembol kullanılır.", "THYAO GP hafta"),
        ("Yalnız ekran", "Bütün piyasaya bakan ekranlar sembol istemez. Bu, günün yükselenleri ve düşenleri.", "MOST"),
        ("Günlük söz", "Kod ezberlemen gerekmez: dolar, altın fiyatı, faiz, enflasyon, yükselenler, ayarlar da çalışır.", "temettü verenler"),
        ("Soru", "Konuşur gibi de yazabilirsin: apple neden düştü, sap ucuz mu, thyao mu pgsus mu, portföyüm ne kadar riskli, faiz artarsa ne olur, altın enflasyondan sonra, almanya enflasyonu, beta nedir. Birden çok ekrana düşen soruda seçenekler sıralanır; anlamadığını da söyler, yanlış ekran açmaz.", ""),
        ("İki sembolün oranı", "Hissenin dolarla fiyatı. Araya / koyarak herhangi iki sembolü bölebilirsin.", "THYAO/USDTRY GP"),
    ]),
    ("Ekranda ne nerede", [
        ("Başlıktaki renkli kod", "Açık ekranın kodu. Tıklayınca bu sembolde çalışan bütün ekranlar gelir: en çok işe yarayanlar üstte, altında gruplar. Aradığını yazarak da bulursun.", ""),
        ("Başlığın altındaki sekmeler", "Aynı sembolün öteki ekranları: grafik, tablolar, değer, temettü, risk. Sekme değişince sembol ve seçtiğin borsa aynı kalır.", ""),
        ("Sekmelerin altındaki satır", "Ekranın seçenekleri: dönem, para birimi, süzgeç.", ""),
        ("Alt çubukta “Sıradaki”", "Bu ekrandan sonra bakmaya değer üç dört yer. Ekran değişince onlar da değişir.", ""),
        ("Başlıktaki ? düğmesi", "O ekranın ne gösterdiğini ve nasıl okunduğunu yanda açar. ? tuşu da aynı işi görür.", ""),
        ("Başlıktaki yıldız", "Ekranı favorilere ekler; favoriler üst çubuğun altında durur.", ""),
        ("Üzerine gel", "Sayıların, sütun başlıklarının ve düğmelerin çoğu, fare üzerine gelince kendini açıklar.", ""),
        ("Kodlar ve renkli yazılar", "Tıklayınca ilgili ekran açılır. Ctrl ya da ⌘ ile tıklarsan yeni panelde açılır, eskisi yerinde kalır.", ""),
        ("En alttaki Kaynak satırı", "Verinin nereden ve hangi günden geldiği.", ""),
        ("Üst çubuktaki ışık", "● her şey yolunda, ▲ bir şey gecikti, ■ bir şey çalışmıyor. Tıklayınca nedeni ve ne yapacağın yazar.", "DURUM"),
        ("Sağ üstteki sürgü simgesi", "Renkler, yazı boyu, açılış ekranı, üst çubuktaki fiyatlar, kendi kısayolların. Telefonda simge yerine alttaki satırın sonundaki AYAR düğmesine bas.", "AYAR"),
    ]),
    ("Kaybolursan", [
        ("Alt+←", "Önceki ekrana döner. Panel başlığının solundaki ok da aynı işi yapar.", "", "kb"),
        ("Sol üstteki BT", "Ana ekranı açar.", "TOP"),
        ("Ne yapacağını biliyorsan", "Aradığın işi soru olarak bul, karşısındaki komuta tıkla.", "HELP görevler"),
    ]),
]

TASKS = [
    ("Şirket", [
        ("Bir hisse ucuz mu, pahalı mı?", "THYAO RV", "Çarpanlarını kendi geçmişiyle ve benzer şirketlerle kıyaslar."),
        ("Bugünkü fiyat nasıl bir gelecek varsayıyor?", "TUPRS DCF", "Fiyatı haklı çıkarmak için satışların ne kadar büyümesi gerektiğini hesaplar."),
        ("Şirket sağlam mı, zayıf yanı ne?", "THYAO SKOR", "Beş başlıkta puan; puanı düşüren ölçüler ayrıca yazar."),
        ("Kâr ediyor mu, borcu ne kadar?", "THYAO FA", "Gelir tablosu, bilanço ve nakit akışı, enflasyondan arındırılmış."),
        ("Bilançosu nasıldı, hisse ne tepki verdi?", "THYAO ERN", "Son çeyreğin değişimi ve bilanço gününden sonraki hareket."),
        ("Bu hisse bilançolarda genelde ne kadar oynuyor?", "AAPL ERN", "Son yirmi bilançonun ilk günü, endeksten farkı ve olağan gününe oranı. ABD şirketlerinde."),
        ("Şirkette bir sorun işareti var mı?", "AAPL KAP", "Geciken rapor, denetçi değişikliği, geri çekilen tablolar, borsadan çıkarma uyarısı. ABD'ye bildirim veren şirketlerde."),
        ("Kim bilanço açıkladı, sırada kim var?", "ERN", "Dönemin açıklayanları, en iyi ve en kötü tepkiler, yasal son günler."),
        ("Temettü verenler hangileri?", "DVD", "Verime göre sıralı liste ve kesinleşen ödemeler."),
        ("Yaklaşan temettü, bedelsiz ve bedelliler?", "CACS", "Tarihi kesinleşen işlemlerin takvimi."),
        ("Hedef fiyatlar kaç?", "ANR", "Analist hedefinin bugünkü fiyata ve faizin getirisine göre farkı."),
        ("Şirketin sahibi kim?", "THYAO ORT", "Ortaklar, yönetim kurulu, iştirakler."),
        ("Yabancı bu hisseyi alıyor mu?", "THYAO YAB", "Yabancı payının seyri ve son dönemdeki değişimi."),
        ("Yöneticiler kendi hissesini alıyor mu?", "ICR", "ABD, Almanya, İsveç ve Türkiye'de yönetici ve ortakların işlemleri, şirketlerin geri alımları."),
        ("Buffett ne alıyor, ne satıyor?", "ORT Berkshire", "Ünlü yatırımcıların ABD'ye bildirdiği son portföyler ve önceki çeyrekten farkı."),
        ("Şirketten son haber ne?", "THYAO KAP", "KAP bildirimleri ve her birinden sonra fiyatın hareketi."),
        ("Ucuz ve kârlı hisseleri nasıl bulurum?", "EQS fk<10 & roe>20", "Ölçütü kendin yazarsın; hazır taramalar da var."),
        ("İki hisseyi ve altını nasıl kıyaslarım?", "COMP THYAO PGSUS altın", "Aynı gün yatırılan 100 TL'nin nereye vardığı."),
    ]),
    ("Piyasa", [
        ("Bugün piyasayı ne oynattı?", "GUN", "Günün yazılı özeti: endeks, sektörler, olağan dışı hareketler, KAP."),
        ("Endeksi kim taşıdı, kim düşürdü?", "IMOV", "Hisselerin endekse puan katkısı."),
        ("En çok yükselen ve düşenler?", "MOST", "Hacmi olağanın üstüne çıkanlar ve bir yılın zirvesindekiler de burada."),
        ("Hangi sektör önde?", "BIST", "Sektörlerin günlük, aylık, yıllık getirileri."),
        ("Hangi sektör güç kazanıyor?", "RRG", "Endekse göre güç ve bu gücün yönü tek grafikte."),
        ("Piyasaya tek bakışta nasıl bakarım?", "IMAP", "Her kutu bir hisse: büyüklüğü değeri, rengi değişimi."),
        ("Yükselişe bütün hisseler katılıyor mu?", "BRD", "Uzun dönem ortalamasının üstündeki hisselerin oranı."),
        ("Tavan yapan hisse sonra ne yapıyor?", "TAVAN", "Tavan ve taban günlerinden sonraki ortalama getiri."),
        ("Hangi hisselerin düşeceğine oynanıyor?", "ACS m=FR", "Avrupa'da fonların adıyla, ABD'de toplam, Borsa İstanbul'da günün hacmindeki payı."),
        ("Bilanço gelmeden işler nasıl?", "NABIZ", "Şirketlerin her ay bildirdiği yolcu, prim ve satış adedi; sektörlerin kartlı harcaması."),
        ("Halka arzlar kazandırdı mı?", "HARZ", "Sırada bekleyen şirketler ve yeni gelen hisselerin ilk günden bugüne getirisi."),
    ]),
    ("Döviz, altın, dünya", [
        ("Dolar kaç olur, forward ne diyor?", "FX vadeli", "Piyasanın bir yıl sonrasına kadar fiyatladığı kur. Tahmin değildir, iki paranın faiz farkını taşır."),
        ("Anket dolar, enflasyon ve faiz için ne bekliyor?", "ECFC", "TCMB anketi, IMF ve piyasa fiyatı yan yana."),
        ("Fed ne zaman, kaç puan oynatır?", "WIRP ABD", "Piyasanın toplantı toplantı beklediği faiz ve geçmişte ne kadar yanıldığı."),
        ("100 dolar kaç TL?", "FX 100 USD TRY", "Hesaplayıcı; geçmiş bir günün kuruyla da çevirir."),
        ("TL faizi mi, dolar mı kazandırdı?", "FX", "“TL tutmak mı, dolar tutmak mı?” tablosu."),
        ("Gram altın neden oynadı: ons mu, kur mu?", "EMT altın", "Değişimi ikiye ayırır; çeyrek ve cumhuriyet altınının has değeri de burada."),
        ("Dünya borsaları ne yaptı, BIST kaçıncı?", "WEI", "Yerel para ya da dolarla getiriler."),
        ("Bir Amerikan hissesine nasıl bakarım?", "AAPL", "Kodunu ya da adını yaz. Grafik, mali tablolar, karne ve değerleme ekranları dünya hisselerinde de açılır."),
        ("S&P 500'ü hangi şirketler oynattı?", "SPX IMOV", "Üyelerin endekse puan katkısı; DAX, Nikkei ve ötekilerde de çalışır."),
        ("Dünyada hangi sektör, hangi ülke kazandırdı?", "ETFS", "Borsa fonlarının haritası: endeks, sektör, ülke, tahvil ve emtia yan yana."),
        ("Hangi borsalar şu an açık?", "BORS", "Bütün borsalar ve kendi saatinle seansları."),
        ("Almanya borsasında neler oluyor?", "MKT ALMANYA", "Endeks, sektörler, hareketliler ve en değerli şirketler; her ülke için aynı."),
        ("Yabancı hisselerde ucuz olanı nasıl bulurum?", "EQS dünya", "Aynı tarayıcı, bütün dünyanın orta ve büyük şirketlerinde."),
        ("Büyük fonlar altında alıcı mı?", "COT altın", "ABD vadeli piyasasında fonların pozisyonu ve üç yıldaki yeri."),
        ("Kripto piyasası ne durumda?", "KRP", "İlk 50 para, Bitcoin'in payı, Türkiye'deki fiyat farkı."),
        ("Dünyada faizler nereye gidiyor?", "WB", "Ülkelerin 10 yıllık tahvil faizleri ve değişimleri."),
    ]),
    ("Enflasyon, faiz, tahvil, fon", [
        ("Enflasyon kaç, hangi kalem yükseltiyor?", "MAC enflasyon", "Yıllık ve aylık oran, ana eğilim, kalemlerin katkısı."),
        ("Mevduat ve kredi faizi kaç?", "MAC faiz", "Politika faizi, mevduat, ihtiyaç ve konut kredisi."),
        ("Param enflasyonu yendi mi?", "REEL", "Borsa, altın, döviz, faiz ve Bitcoin; kendi paranla, temettülerle ve enflasyondan sonra."),
        ("Bu hisse gerçekte ne kazandırdı?", "AAPL REEL", "Fiyat, temettü, kur ve enflasyon adım adım; en kötü ne zaman başlasaydın, en iyi ne zaman."),
        ("2020'de 10.000 TL yatırsaydım?", "REEL 10000 01.01.2020", "Aynı tutarın her varlıkta bugün ne ettiği."),
        ("Bu hafta hangi veriler açıklanacak?", "ECO", "Gün, saat, beklenti ve gelen sonuç."),
        ("Devlet tahvili ne getiriyor?", "BOND", "Vade vade getiri; TÜFE'ye endeksliler ayrı."),
        ("Tahvili vadesinden önce satarsam ne olur?", "YAS", "Faiz değişirse elde tutma getirisinin ne olacağı."),
        ("Türkiye'nin dolar tahvili ne veriyor?", "EUB", "Getiriler, ülke primi, TL tahville başa baş kur."),
        ("Hangi fon iyi gitti, ücreti ne?", "FON", "Getiri, ücret, reel getiri ve kümesindeki sırası."),
        ("Türkiye benzer ülkelere göre nerede?", "WECO", "Büyüme, enflasyon, faiz, borç ve cari denge; 197 ülke yan yana."),
    ]),
    ("Teknik ve strateji", [
        ("Grafiğe ortalama ya da RSI nasıl eklerim?", "THYAO GP", "Üstteki “Göstergeler” düğmesi; eklediğine tıklayınca gün sayısı değişir."),
        ("Destek ve direnç nerede?", "THYAO TA", "Fiyatın geçmişte sık döndüğü seviyeler."),
        ("Bugün hangi hisseler sinyal verdi?", "SINY", "Sinyalin geçmişte işe yarayıp yaramadığı da yanında."),
        ("Bir al-sat kuralı geçmişte işe yarar mıydı?", "THYAO BTST", "Kuralı yaz; al-tut ile kıyas ve güvenilirlik sınamaları gelir."),
        ("Hisse hangi aylarda iyi gidiyor?", "THYAO SEAG", "Ay ay geçmiş getiriler ve bunun rastlantı olup olmadığı."),
        ("Endeks %1 oynarsa hisse ne yapar?", "THYAO BETA", "Beta: hissenin endekse duyarlılığı."),
        ("Bir günde ne kadar düşebilir?", "THYAO HVT", "Olağan günlük hareket ve kötü bir günün kaybı."),
        ("Hangi varlıklar birlikte hareket ediyor?", "CORR", "İkişer ikişer korelasyon haritası."),
        ("Büyük bir pozisyonu kaç günde satabilirim?", "THYAO LIKI", "Tutarı yaz; süreyi ve fiyata etkisini hesaplar."),
        ("Opsiyon piyasası ne kadar oynama bekliyor?", "OMON", "Vade sonuna kadar beklenen aralık."),
    ]),
    ("Portföy", [
        ("Aldığım hisseleri nasıl girerim?", "ISL", "Tek tek form ile."),
        ("Aracı kurum ekstremi yapıştırabilir miyim?", "ISL toplu ekle", "Tabloyu yapıştır, önizlemede denetle, ekle."),
        ("Kârım ne, endeksi geçtim mi?", "PORT", "Senin getirin, aynı paranın endeksteki sonucu ve enflasyon."),
        ("Portföyüm ne kadar riskli?", "PORT risk", "Oynaklık, kötü bir günün kaybı, riskin hangi varlıktan geldiği."),
        ("Eski bir kriz tekrarlansa ne kaybederim?", "STRS", "Ülkene göre 2008, 2020, 2022 ya da 2018 kur şoku bugünkü portföyünle yeniden."),
        ("Faiz artarsa portföyüm ne olur?", "NEOLUR", "Kaydırıcıyı oynat; etkisi, olası aralığı ve geçmişteki benzer dönemler."),
        ("Beş yıl sonra param ne olabilir?", "MC", "Binlerce olası yol; kötü, orta ve iyi sonuç."),
        ("Ağırlıkları nasıl dağıtmalıyım?", "OPT", "Aynı varlıklarla daha düşük riskli dağılım."),
        ("Takip listesi nasıl kurarım?", "MON", "Birden çok liste tutabilirsin."),
        ("Fiyat bir seviyeye gelince haber versin", "THYAO ALRT", "Fiyat, hacim, RSI, bilanço, KAP bildirimi ya da kendi koşulun."),
        ("Neden aldığımı not edeyim", "NOT", "O günkü fiyat notun yanına yazılır."),
    ]),
    ("Program", [
        ("Rengi, yazı boyunu, temayı değiştirmek", "AYAR", "Üç tema ve renk körlüğüne uygun renkler var."),
        ("Program açılınca hangi ekran gelsin?", "AYAR ana ekran", "Açılış komutu ve ana ekrandaki kutular."),
        ("Üst çubuktaki fiyatları ben seçeyim", "AYAR üst şerit", "Hangi semboller, hangi sırayla; istersen şerit durağan kalır."),
        ("Sık baktığım ekranlar elimin altında dursun", "AYAR favoriler", "Panel başlığındaki yıldıza bas; ekran üst çubuğun altına eklenir."),
        ("Birkaç ekranı tek seferde açmak istiyorum", "AYAR kısayollar", "Bir ada birkaç komut bağla ya da panel düzenini adıyla sakla."),
        ("Her şey çalışıyor mu, bir veri eski mi?", "DURUM", "Hangi kaynağın çalıştığı, neyin geciktiği ve ne zaman yenileneceği."),
        ("Tabloyu Excel'e, ekranı PDF'e nasıl alırım?", "HELP kısayollar", "Tablonun CSV düğmesi ve yazdırma."),
        ("Başka bilgisayara nasıl taşırım?", "AYAR taşıma ve erişim", "Tek dosya hazırlatırsın; klasörü olduğu gibi kopyalamak da olur."),
    ]),
]

# (terim, açıklama, onu gösteren ekran, aramada tutulacak öteki yazımlar)
TERMS = [
    ("Değerleme ve bilanço", [
        ("Piyasa değeri", "Şirketin bütün paylarının bugünkü fiyatla toplamı.", "THYAO", "market cap"),
        ("Firma değeri (FD)", "Piyasa değerine net borcun eklenmişi: şirketi borcuyla birlikte satın almanın bedeli.", "TUPRS DCF", "enterprise value ev"),
        ("F/K", "Fiyat/kazanç: piyasa değeri ÷ son 12 ayın net kârı. 8 ise şirket, kârı hiç değişmezse değerini 8 yılda kazanır. Düşük olması ucuzluktan da olabilir, kârın düşeceği beklentisinden de.", "THYAO RV", "fiyat kazanç p/e pe"),
        ("PD/DD", "Piyasa değeri ÷ defter değeri (özkaynak). 1'in altı, borsanın şirkete muhasebedeki değerinden az biçtiğini gösterir. Bankalarda en çok buna bakılır.", "GARAN RV", "defter değeri p/b pb"),
        ("FD/FAVÖK", "Firma değeri ÷ FAVÖK. Borcu farklı şirketleri kıyaslamak için F/K'dan uygundur; bankalarda kullanılmaz.", "THYAO RV", "ev/ebitda"),
        ("FD/Satış", "Firma değeri ÷ satış. Zarar eden şirkette F/K hesaplanamadığı için buna bakılır.", "THYAO RV", "ev/sales"),
        ("FAVÖK", "Faiz, amortisman ve vergi öncesi kâr: işin kendisinin ürettiği para.", "THYAO FA", "ebitda"),
        ("Kâr marjı", "Her 100 liralık satıştan kalan kâr. Brüt, FAVÖK ve net marj aynı satışın farklı aşamalarıdır.", "THYAO FA oranlar", "brüt marj net marj"),
        ("Özkaynak", "Varlıklardan bütün borçlar çıkınca ortaklara kalan.", "THYAO FA bilanço", "defter değeri"),
        ("ROE", "Özkaynak kârlılığı: net kâr ÷ ortalama özkaynak. Ortakların 100 lirasının bir yılda kaç lira kazandırdığı.", "THYAO SKOR", "özkaynak kârlılığı"),
        ("ROIC", "Yatırılan sermayenin getirisi: vergi sonrası faaliyet kârı ÷ (özkaynak + borç − nakit). Borçla şişmiş ROE'yi ayırt etmeye yarar.", "THYAO SKOR", "yatırılan sermaye getirisi"),
        ("Net borç", "Finansal borç eksi nakit ve kısa vadeli yatırımlar. Eksiyse şirketin nakdi borcundan çoktur.", "THYAO FA", "net nakit"),
        ("Net borç/FAVÖK", "Borcun kaç yıllık FAVÖK'e denk olduğu. 3'ün üstü çoğu sektörde yüksek sayılır.", "THYAO SKOR", "borçluluk kaldıraç"),
        ("Cari oran", "Bir yıl içinde paraya dönecek varlıklar ÷ bir yıl içinde ödenecek borçlar. 1'in altı, ödeme sıkışıklığı ihtimalidir.", "THYAO FA oranlar", "likidite oranı"),
        ("İşletme sermayesi", "Stok ve müşteriden alacaklar eksi satıcılara borç: işi döndürmek için bağlanan para.", "THYAO FA nakit akışı", "stok alacak"),
        ("Serbest nakit akımı", "İşin ürettiği nakitten yatırım harcaması çıkınca kalan. Temettü, borç ödeme ve geri alım bundan yapılır.", "THYAO FA nakit akışı", "serbest nakit free cash flow fcf sna"),
        ("TMS 29", "Enflasyon muhasebesi: tablolar, bilanço günündeki paranın alım gücüyle yazılır. Uygulayan şirketin farklı tarihli iki raporu doğrudan kıyaslanamaz; `THYAO FA` hepsini aynı paraya çevirir ve şirketin uygulayıp uygulamadığını yazar.", "THYAO FA", "enflasyon muhasebesi"),
        ("Reel büyüme", "Enflasyon çıkınca kalan büyüme. Enflasyon %30 iken satışı %30 artan şirket büyümemiştir.", "THYAO ERN", ""),
        ("Piotroski puanı", "Kârlılık, borç ve verimlilikte dokuz sınama. 7 ve üstü güçlü, 3 ve altı zayıf sayılır.", "THYAO SKOR", "f skor"),
        ("Altman Z″", "Mali sıkıntı uyarısı. 5,85'in üstü güvenli, 4,35'in altı riskli bölge sayılır.", "THYAO SKOR", "iflas"),
        ("İndirgenmiş nakit akımı (DCF)", "Şirketin gelecekte üreteceği nakdi tahmin edip bugünkü değerine çevirme yöntemi.", "TUPRS DCF", "inden dcf değerleme"),
        ("Sermaye maliyeti (WACC)", "Ortakların ve borç verenlerin şirketten istediği getirinin ortalaması. Yükseldikçe gelecekteki kazancın bugünkü değeri düşer.", "TUPRS DCF", "iskonto oranı"),
        ("Hisse primi", "Hisse taşımanın riski için, risksiz faizin üstünde beklenen getiri.", "TUPRS DCF", "risk primi"),
        ("Medyan", "Sıralanınca tam ortada kalan değer. Ortalamadan farkı: birkaç uç sayı onu bozmaz.", "BIST", "ortanca ortalama"),
        ("Yüzdelik", "0 ile 100 arasında sıradaki yer. 90 ise onda dokuzundan yüksek demektir.", "THYAO SKOR", "sıra"),
        ("Hedef fiyat", "Analistin 12 ay sonrası için hesapladığı fiyat. Hedefe kalan yüzdeyi risksiz faizle kıyasla: faizin altındaysa hedef, faizin getirisine yetişmiyordur.", "ANR", "analist potansiyel"),
        ("Fiili dolaşım", "Şirketin borsada gerçekten alınıp satılabilen paylarının oranı. Küçükse fiyat daha kolay oynar.", "THYAO ORT", "halka açıklık"),
    ]),
    ("Getiri, faiz ve tahvil", [
        ("Nominal getiri", "Enflasyon hesaba katılmadan, paranın kaç lira arttığı.", "REEL", ""),
        ("Reel getiri", "Enflasyondan arındırılmış getiri: alım gücünün ne kadar arttığı. %40 kazanç, enflasyon %30 iken reel olarak %7,7'dir.", "REEL", "enflasyondan arındırılmış"),
        ("Basit ve bileşik faiz", "Basit faiz yalnız anaparaya işler. Bileşikte kazanılan faiz de faiz kazanır: yıllık %40 basit faiz, her ay yeniden yatırılırsa %48 eder.", "BOND", "bileşik getiri"),
        ("Baz puan", "Yüzde birin yüzde biri. Faiz %36,00'dan %36,50'ye çıkınca 50 baz puan artmıştır. Kısaltması bp.", "GC", "bp bps"),
        ("Yüzde puan", "İki yüzdenin farkı. Enflasyon %20'den %25'e çıkarsa 5 puan artmıştır; yüzde olarak artış ise %25'tir.", "MAC enflasyon", "puan"),
        ("Politika faizi", "Merkez Bankası'nın bankalara bir hafta vadeyle borç verdiği faiz. Mevduat ve kredi faizlerinin çıkış noktasıdır.", "MAC faiz", "tcmb faizi repo"),
        ("TLREF", "Bankaların borsada, tahvil karşılığı birbirine gecelik borç verdiği faizin günlük ortalaması. Programda “risksiz TL faizi” denince bu kullanılır.", "BOND", "gecelik referans faiz risksiz faiz"),
        ("Stopaj", "Faiz, temettü ya da fon kazancından ödeme sırasında kesilen vergi.", "REEL", "vergi"),
        ("Kupon", "Tahvilin belirli aralıklarla ödediği faiz.", "BOND", ""),
        ("Temiz fiyat", "Tahvilin, son kupondan beri biriken faiz eklenmemiş fiyatı. Alırken ikisinin toplamını ödersin.", "YAS", "işlemiş faiz kirli fiyat"),
        ("Tahvil getirisi", "Bugünkü fiyattan alıp vadeye kadar tutunca yılda kazandıracağı oran. Fiyat düşünce getiri yükselir.", "BOND", "yield verim"),
        ("Getiri eğrisi", "Aynı ülkenin kısa ve uzun vadeli borçlanma faizlerini birleştiren çizgi. Kısa faiz uzundan yüksekse “ters eğri” denir; piyasa faizin düşmesini bekliyordur.", "GC", "verim eğrisi ters eğri eğim"),
        ("Süre", "Tahvilin faize duyarlılığı. Düzeltilmiş süresi 2 olan tahvilin fiyatı, faiz 1 puan artınca yaklaşık %2 düşer.", "YAS", "durasyon duration düzeltilmiş süre"),
        ("DV01", "Faiz 1 baz puan değişince elindeki tahvilin kaç lira oynayacağı.", "YAS", "pvbp"),
        ("Eurobond", "Devletin ya da şirketin yurt dışında dolar veya avro ile çıkardığı tahvil.", "EUB", "dolar tahvili"),
        ("Ülke primi", "Türkiye'nin dolarla borçlanırken ABD'den kaç baz puan fazla faiz ödediği. Risk algısı bozulunca yükselir.", "EUB", "cds risk primi"),
        ("TÜFE'ye endeksli tahvil", "Anaparası enflasyon kadar artan devlet tahvili. Getirisi enflasyonun üstünde ne verdiğiyle söylenir.", "BOND", "tüfex"),
        ("Başabaş enflasyon", "Sabit faizli tahvil ile TÜFE'ye endekslinin aynı getiriyi vereceği enflasyon. Gerçekleşen bunun üstünde olursa endeksli kazandırır.", "BOND", "breakeven"),
        ("Spread (makas)", "İki faizin, iki fiyatın ya da alış ile satışın farkı.", "SPRD", "fark makas"),
    ]),
    ("Risk ve istatistik", [
        ("Oynaklık", "Fiyatın ne kadar dalgalandığı: günlük getirilerin standart sapmasının yıllığa çevrilmişi. %40 olan hissede olağan bir gün yaklaşık %2,5 oynar.", "THYAO HVT", "volatilite standart sapma"),
        ("Sigma (σ)", "Standart sapma: olağan oynamanın ölçüsü. 3σ'lık bir gün, hissenin olağan gününün üç katıdır ve seyrek görülür.", "GUN", "standart sapma"),
        ("Beta", "Endeks %1 oynayınca hissenin ortalama yüzde kaç oynadığı. 1'in üstü endeksten sert, altı yumuşak.", "THYAO BETA", ""),
        ("Alfa", "Endeksin hareketi hesaptan çıkınca geriye kalan getiri.", "THYAO BETA", ""),
        ("Sharpe oranı", "(Getiri − risksiz faiz) ÷ oynaklık. Alınan her birim riskin karşılığı; eksiyse parayı faizde tutmak daha iyiydi.", "COMP", ""),
        ("Sortino oranı", "Sharpe'ın yalnız düşüşleri risk sayan hâli.", "COMP", ""),
        ("En sert düşüş", "Bir zirveden sonraki dibe kadar en büyük kayıp. %50 düşen varlığın eski yerine gelmesi için %100 yükselmesi gerekir.", "COMP", "drawdown maksimum düşüş"),
        ("Riskteki değer (VaR)", "%95 güvenle günlük VaR %4 ise, 20 günün yaklaşık birinde kayıp %4'ü aşar.", "THYAO HVT", "var kötü gün"),
        ("Korelasyon", "İki varlığın birlikte hareketi: +1 hep aynı yönde, 0 ilişkisiz, −1 hep ters yönde.", "CORR", "ilişki"),
        ("Etkin varlık sayısı", "Portföyün gerçekte kaç eşit parçaya denk olduğu. On varlığın birine paranın %70'ini koyduysan sonuç yaklaşık 2'dir.", "PORT risk", "çeşitlendirme"),
        ("t değeri", "Bir farkın rastlantıdan ne kadar ayrıştığı. 2'nin altındaki sonuç şansla da çıkmış olabilir.", "SINY", "istatistik anlamlılık"),
        ("p değeri", "Gerçekte hiçbir etki yokken böyle bir sonucun şansla çıkma olasılığı. 0,05'in altı belirgin sayılır.", "SPRD", "anlamlılık"),
        ("z-skoru", "Değerin ortalamasından kaç standart sapma uzakta olduğu.", "SPRD", "standart puan"),
        ("R²", "Bir hareketin yüzde kaçının başka bir şeyle açıklandığı.", "THYAO BETA", "açıklama gücü"),
        ("Stres testi", "Geçmişteki bir kriz ya da senin yazdığın bir senaryo bugün yaşansa portföyün ne kaybedeceği.", "STRS", "senaryo"),
        ("Monte Carlo", "Geleceğin binlerce olası yolunu rastgele üretip sonuçların dağılımına bakma yöntemi.", "MC", "benzetim simülasyon"),
        ("Geçmiş testi", "Bir al-sat kuralını geçmiş fiyatlarda, masrafıyla birlikte deneme. Geçmişte işe yaraması yarın da yarayacağı anlamına gelmez.", "THYAO BTST", "backtest strateji"),
        ("Faktör", "Hisseleri ayıran ölçü: ucuzluk, büyüklük, momentum gibi. Aynı ölçüde önde olanların birlikte daha iyi gidip gitmediğine bakılır.", "FKT", ""),
        ("Momentum", "Son aylarda çok yükselen hissenin bir süre daha yükselme eğilimi.", "FKT", "ivme"),
    ]),
    ("Teknik ve işlem", [
        ("Mum", "Bir dönemin fiyatı tek şekilde: gövde açılıştan kapanışa, ince çizgiler en yükseğe ve en düşüğe uzanır.", "THYAO GP", "candlestick"),
        ("Hareketli ortalama", "Son 50 ya da 200 günün ortalama fiyatı. SMA günlere eşit, EMA yeni günlere daha çok ağırlık verir. Fiyatın 200 günlük ortalamanın üstünde olması uzun vadeli yükseliş eğilimi sayılır.", "THYAO GP", "sma ema ortalama"),
        ("RSI", "Son 14 günün yükselişlerini düşüşleriyle kıyaslar, 0–100. 70'in üstü aşırı alım, 30'un altı aşırı satım sayılır.", "THYAO TA", "göreli güç endeksi aşırı alım aşırı satım"),
        ("MACD", "12 ve 26 günlük ortalamaların farkı. Kendi 9 günlük ortalamasını yukarı kesmesi ivmenin arttığı sinyalidir.", "THYAO TA", ""),
        ("Bollinger bandı", "20 günlük ortalamanın iki yanında, iki standart sapma uzaktaki çizgiler. Daralması oynaklığın azaldığını gösterir.", "THYAO TA", ""),
        ("ATR", "Bir günün ortalama oynama aralığı: en yüksekle en düşüğün farkı, önceki kapanıştan boşluk da sayılır. `TA` ekranında fiyatın yüzdesi olarak yazar. Zarar kes uzaklığı seçerken kullanılır.", "THYAO TA", "ortalama gerçek aralık"),
        ("Destek ve direnç", "Fiyatın geçmişte sık döndüğü seviyeler: alttaki destek, üstteki direnç.", "THYAO TA", ""),
        ("Göreli hacim", "Bugünkü hacim ÷ önceki 20 günün ortalaması. 3 ise olağanın üç katı işlem var.", "MOST", "rvol hacim patlaması"),
        ("AOF", "Ağırlıklı ortalama fiyat: gün boyunca yapılan işlemlerin ortalaması. Yabancı kaynaklarda VWAP denir.", "THYAO HP", "vwap ortalama fiyat"),
        ("Tavan ve taban", "Bir seansta fiyatın çıkabileceği ve inebileceği sınır; çoğu hissede baz fiyatın %10'u.", "TAVAN", "fiyat limiti marj"),
        ("Devre kesici", "Bir hisse kısa sürede sert oynayınca işlemlerin geçici durdurulması. Ardından emirler toplanır ve tek fiyattan eşleştirilir.", "KAP devre kesici", ""),
        ("Açığa satış", "Elinde olmayan payı ödünç alıp satmak; fiyat düşerse ucuza geri alıp fark kazanılır.", "ACS", "short"),
        ("Alış satış makası", "En yüksek alış ile en düşük satış fiyatı arasındaki fark. Hemen alıp hemen satmanın maliyetidir.", "THYAO LIKI", "spread bid ask"),
        ("Likidite", "Bir varlığı fiyatını oynatmadan alıp satabilme kolaylığı.", "THYAO LIKI", ""),
        ("Lot", "İşlem birimi. Borsa İstanbul'da 1 lot 1 paydır.", "ISL", "adet"),
        ("Piyasa genişliği", "Yükselişe kaç hissenin katıldığı. Endeks yükselirken genişlik daralıyorsa yükselişi birkaç büyük hisse taşıyordur.", "BRD", "breadth"),
        ("Göreli güç", "Bir hissenin ya da sektörün endekse göre performansı.", "RRG", "relative strength"),
    ]),
    ("Vadeli ve opsiyon", [
        ("Vadeli sözleşme", "İleri bir tarihte, bugünden belirlenen fiyatla alma ya da satma anlaşması.", "VIOP", "futures"),
        ("Forward (vadeli kur)", "Bugünkü kura iki paranın faiz farkı eklenerek bulunan ileri tarihli kur. Dolar tahmini değildir.", "FX vadeli", "forward kur"),
        ("Açık pozisyon", "Henüz kapatılmamış sözleşmelerin sayısı.", "VIOP", "open interest"),
        ("Baz", "Vadeli fiyat ile bugünkü (spot) fiyatın farkı. Yıllığa çevrilince piyasanın içindeki faizi verir.", "THYAO VIOP", "taşıma maliyeti spot"),
        ("Kaldıraç ve teminat", "Sözleşmenin yalnız bir kısmını teminat olarak yatırıp tamamı kadar kazanmak ya da kaybetmek. 10 TL teminatla 100 TL'lik pozisyon taşıyorsan, fiyatın %5 oynaması yatırdığının yarısı eder.", "VIOP", "margin"),
        ("Alım ve satım opsiyonu", "Belli bir fiyattan alma (alım) ya da satma (satım) hakkı. Alan yalnız ödediği primi kaybedebilir; satanın kaybı çok daha büyük olabilir.", "OMON", "call put"),
        ("Kullanım fiyatı", "Opsiyonun alma ya da satma hakkını verdiği fiyat.", "OMON", "strike"),
        ("Prim", "Opsiyonu almak için ödenen bedel.", "OMON", ""),
        ("Örtük (zımni) oynaklık", "Opsiyon fiyatının içinde saklı olan, piyasanın beklediği oynaklık. Gerçekleşenden yüksekse opsiyonlar pahalıdır.", "OMON", "implied volatility iv zımni oynaklık"),
        ("Delta", "Dayanak 1 TL oynayınca opsiyonun kaç kuruş oynayacağı; 0,50 ise yarısı kadar.", "OMON", "yunanlar greeks"),
        ("Gama", "Dayanak oynadıkça deltanın ne hızla değiştiği.", "OMON", "gamma yunanlar"),
        ("Teta", "Opsiyonun yalnız bir gün geçtiği için kaybettiği değer.", "OMON", "theta zaman değeri yunanlar"),
        ("Vega", "Oynaklık 1 puan artınca opsiyon fiyatının ne kadar değiştiği.", "OMON", "yunanlar"),
        ("Satım/alım oranı", "Satım opsiyonlarının alım opsiyonlarına oranı. 1'in üstü, düşüşe karşı korunmanın ağır bastığını gösterir.", "OMON", "put call ratio"),
        ("Azami sızı", "Vade sonunda opsiyon alanların toplamda en çok kaybedeceği fiyat. Fiyatı kendine çektiği kanıtlanmış değildir.", "OMON", "max pain"),
    ]),
    ("Fon", [
        ("TEFAS", "Bütün yatırım fonlarının herkese açık alınıp satıldığı platform. Fiyatı bir iş günü geriden gelir.", "FON", ""),
        ("Yönetim ücreti", "Fonun kendi varlığından her gün kestiği yıllık ücret. Açıklanan getiri bu düşülmüş hâlidir.", "FON", "fon ücreti gider"),
        ("Para piyasası fonu", "Parayı kısa vadeli mevduat ve repoda tutan, dalgalanması çok az fon.", "FON para piyasası", "likit fon"),
        ("Serbest fon", "Yatırım sınırları gevşek, çoğu yalnız nitelikli yatırımcıya satılan fon.", "FON", "hedge fon"),
        ("BES", "Bireysel emeklilik: devlet katkılı, uzun vadeli birikim. Paran emeklilik fonlarında değerlenir.", "FON emeklilik", "emeklilik"),
        ("Net para girişi", "Fona giren paradan çıkan para düşülünce kalan; fonun kazancı buna girmez.", "FON", "fon akımı"),
        ("Borsa yatırım fonu", "Bir endeksi ya da altını izleyen, hisse gibi borsada alınıp satılan fon.", "FON borsa yatırım", "byf etf"),
        ("Fon risk değeri", "1 (düşük) ile 7 (yüksek) arasında, fonun geçmiş dalgalanmasından hesaplanan resmî değer.", "FON", ""),
    ]),
    ("Makro", [
        ("TÜFE", "Tüketici fiyat endeksi; “enflasyon” denince onun yıllık artışı anlaşılır.", "TUFE MAC", "enflasyon cpi"),
        ("ÜFE", "Üretici fiyat endeksi: fabrikadan çıkış fiyatları. Yükselmesi çoğu kez tüketici fiyatına gecikmeyle yansır.", "MAC enflasyon", "ppi"),
        ("Çekirdek enflasyon", "Gıda ve enerji gibi oynak kalemler çıkarılmış enflasyon; eğilimi daha iyi gösterir.", "MAC enflasyon", "c endeksi"),
        ("Reel faiz", "Faizden beklenen ya da gerçekleşen enflasyon çıkınca kalan. Eksiyse mevduatta duran para alım gücü kaybediyordur.", "MAC faiz", ""),
        ("GSYH", "Gayrisafi yurt içi hasıla: ülkede bir dönemde üretilen her şeyin toplam değeri. Büyüme, bunun enflasyondan arındırılmış artışıdır.", "MAC büyüme", "büyüme milli gelir gdp"),
        ("Cari denge", "Ülkenin dışarıyla mal, hizmet ve gelir alışverişinin sonucu. Açık, döviz ihtiyacı demektir.", "MAC dış denge", "cari açık"),
        ("Bütçe dengesi", "Devletin geliri eksi gideri. Faiz dışı denge, borcun faizi sayılmadan hesaplanır.", "MAC bütçe", "bütçe açığı"),
        ("TCMB rezervleri", "Merkez Bankası'nın döviz ve altını. Swap hariç net rezerv, bankalardan ve başka ülkelerden ödünç alınanın düşülmüş hâlidir.", "MAC rezerv", "brüt rezerv net rezerv swap"),
        ("Reel kur", "Kurun enflasyon farkından arındırılmış hâli. Yükselmesi TL'nin yabancı paralara göre pahalandığını gösterir.", "FX reel kur", "reel efektif kur"),
        ("Faiz yolu", "Merkez bankasının sıradaki toplantılarında beklenen faiz düzeyleri. Vadeli faiz sözleşmelerinden, gecelik faiz takaslarından ya da anketlerden okunur.", "WIRP", "wirp fedwatch ois faiz beklentisi fed toplantı"),
        ("Beklenti anketi", "TCMB'nin her ay banka, şirket ve uzmanlara sorduğu enflasyon, faiz ve kur tahminleri.", "ECFC", "piyasa katılımcıları anketi"),
    ]),
    ("Sermaye işlemleri", [
        ("Temettü verimi", "Son 12 ayda dağıtılan brüt temettü ÷ bugünkü fiyat.", "DVD", "kâr payı"),
        ("Dağıtım oranı", "Kârın yüzde kaçının ortaklara dağıtıldığı.", "THYAO DVD", "payout"),
        ("Bedelsiz", "Şirketin para almadan pay dağıtması. Pay sayısı artar, fiyat aynı oranda düşer; elindekinin değeri değişmez.", "CACS", "bölünme sermaye artırımı"),
        ("Bedelli ve rüçhan hakkı", "Şirketin ortaklarından para toplayarak pay çıkarması. Rüçhan, eski ortağın yeni payı öncelikle alma hakkıdır.", "CACS", "sermaye artırımı"),
        ("Geri alım", "Şirketin kendi payını borsadan alması.", "ICR", "buyback"),
        ("Halka arz", "Şirket paylarının ilk kez halka satılıp borsada işlem görmeye başlaması.", "HARZ", "ipo"),
        ("Bölünme düzeltmesi", "Bedelsiz ve bölünme günlerindeki yapay düşüşün geçmiş fiyatlardan ayıklanması. Grafikte 5 yıl önceki fiyatın düşük görünmesi bundandır.", "THYAO GP", "düzeltilmiş fiyat"),
        ("KAP", "Kamuyu Aydınlatma Platformu: şirketlerin fiyatı etkileyebilecek her şeyi duyurmak zorunda olduğu resmî yer.", "KAP", "bildirim"),
        ("SEC", "ABD'nin sermaye piyasası kurumu. Şirketler önemli bir gelişmeyi dört iş günü içinde oraya bildirmek zorundadır; belgeler herkese açıktır.", "AAPL KAP", "edgar 8-K 10-K"),
        ("Endeks ağırlığı", "Hissenin endeksteki payı; dolaşımdaki değeri büyük olan endeksi daha çok oynatır.", "IMOV", "ağırlık"),
    ]),
]

KEYS = [
    ("Komut satırı", [
        ("harf · / · Ctrl+K", "Komut satırına geçer. Boş bir yerdeyken yazmaya başlaman yeter.", "", "kb"),
        ("Enter", "Komutu çalıştırır. Önerilerde “Enter” yazan satır neyin açılacağını gösterir.", "", "kb"),
        ("Ctrl+Enter", "Komutu yeni panelde açar, eski ekran yanında kalır.", "", "kb"),
        ("↑ · ↓", "Önerilerde gezinir. Kutu boşken son komutların listelenir.", "", "kb"),
        ("Tab", "Seçili öneriyi kutuya yazar; ardına seçenek ekleyebilirsin.", "", "kb"),
        ("Esc", "Yazılanı siler; bir daha basınca kapatır.", "", "kb"),
    ]),
    ("Yardım ve gezinme", [
        ("?", "Açık ekranın yardımını yanda gösterir. Yeniden ? ya da Esc kapatır.", "", "kb"),
        ("F1", "Bu rehberi açar.", "", "kb"),
        ("Alt+← · →", "Panelin önceki ve sonraki ekranı.", "", "kb"),
        ("Ctrl+P", "Ekranı kâğıda uygun biçimde yeni sekmede açar; yazdırabilir ya da PDF olarak kaydedebilirsin.", "", "kb"),
        ("Tarayıcının geri düğmesi", "Bir önceki panel düzenine döner.", ""),
    ]),
    ("Fare", [
        ("Tıkla", "Renkli yazı, hisse kodu ve tablo satırı ilgili ekranı aynı panelde açar.", ""),
        ("Ctrl+tıkla", "Yeni panelde açar.", "", "kb"),
        ("Orta düğme", "Yeni tarayıcı sekmesinde açar.", ""),
        ("Üzerine gel", "Sayının, sütun başlığının ya da düğmenin açıklaması çıkar.", ""),
    ]),
    ("Tablo ve grafik", [
        ("Sütun başlığına tıkla", "Sıralar; ikinci tıklama ters çevirir, üçüncüsü ilk sıraya döndürür.", ""),
        ("Süz", "Uzun tabloların başlığındaki kutu: yazdıkça uymayan satırlar gizlenir.", ""),
        ("CSV", "Tabloyu ya da grafiğin sayılarını indirir; Excel doğrudan açar.", ""),
        ("Tablo", "Grafiğin sayılarını tablo olarak gösterir; Grafik düğmesi geri döndürür.", ""),
        ("Bütün sütunlar", "Dar ekranda gizlenen sütunları açar.", ""),
        ("Sütunlar", "Tablo başlığındaki düğme: sütun gizler, sırasını değiştirir. Seçimin o tabloda kalır, “Varsayılana dön” geri alır.", ""),
        ("↑ · ↓ · Enter", "Tabloda satırlar arasında gezinir, satırı açar.", "", "kb"),
        ("Grafikte sürükle", "İki gün arasını ölçer: ne kadar değişti, kaç seans sürdü; birden çok çizgi varsa her biri. Tıklayınca silinir. Telefonda parmağını yana kaydır.", "THYAO"),
        ("← · → · Shift", "Seçili grafikte imleci gün gün gezdirir; Shift'e basılıyken o günden ölçer, Esc ölçüyü siler.", "", "kb"),
        ("Resim", "Grafiği paylaşılacak bir resim olarak kaydeder ya da kopyalar. Portföyünde tutar yerine yüzde yazar.", ""),
        ("Tekerlek ve sürükleme", "`THYAO GP` ekranını yaklaştırır ve geçmişe kaydırır; orada ölçmek için Shift'e basılı tut.", "THYAO GP"),
        ("Delete", "Grafikte seçili çizimi siler; Esc çizim aracını bırakır.", "", "kb"),
    ]),
    ("Paneller ve sekmeler", [
        ("Yana böl, Alta böl", "Başlığın sağındaki düğmeler; bir sekmede en çok 12 panel durur.", ""),
        ("Alt+N", "Sonraki panele geçer.", "", "kb"),
        ("Aradaki çizgi", "Sürükleyince panellerin boyu değişir, çift tıklayınca eşitlenir.", ""),
        ("Büyüt", "Paneli bütün alana yayar; yeniden basınca eski yerine döner.", ""),
        ("Renkli daire", "Aynı renkteki paneller sembolü birlikte değiştirir: birinde GARAN açınca grafiği ve bilançosu da GARAN olur.", ""),
        ("← · → · Enter", "Ekran sekmelerinin üstündeyken: gezinir, açar. Küçük panelde sekmeler gizlenir; ekran kodu aynı listeyi açar.", "", "kb"),
        ("Alt+1 … 9", "Alt çubuktaki sekmelere geçer.", "", "kb"),
        ("Sekme adına çift tıkla", "Adını değiştirir; klavyede F2. + yeni sekme açar, × ya da Delete kapatır.", ""),
        ("Düzen", "Alt çubuktaki düğme: sekmenin panellerini adıyla saklar, sonra tek tıkla yeniden açar.", "AYAR düzenler"),
        ("Yıldız", "Panel başlığındaki düğme: ekranı favorilere ekler. Favoriler üst çubuğun altında durur.", "AYAR favoriler"),
        ("Kendi kısayolun", "Bir ada ya da tuşa istediğin komutları bağlarsın: “sabah” yazınca dört ekran yan yana açılır.", "AYAR kısayollar"),
    ]),
]

DATA = [
    ("Ne kadar taze", [
        ("BIST hisse ve endeksleri", "Seansta 15 dakika gecikmelidir ve beş dakikada bir yenilenir; sıklığı `AYAR varsayılanlar` bölümünden değişir. Kapanıştan sonra borsanın resmî bülteni esas alınır.", ""),
        ("Döviz, altın, petrol, dünya endeksleri", "İki üç dakikada bir.", ""),
        ("Başka ülkelerin hisseleri", "En az 15 dakika gecikmelidir. O borsanın ekranı açıkken 15 dakikada bir, alarm kurduğun hisse üç dakikada bir, ayrıca hepsi kapanıştan yaklaşık yarım saat sonra yenilenir.", ""),
        ("Kripto", "Dakikada bir, hafta sonu da.", ""),
        ("KAP bildirimleri", "Seansta dakikada bir, seans dışında dört dakikada bir.", ""),
        ("Vadeli, opsiyon, TL tahvil", "Gün sonu bülteninden; akşam yayımlanınca gelir.", ""),
        ("Fonlar", "TEFAS fiyatı bir iş günü geriden gelir.", ""),
        ("Bilançolar", "Şirket KAP'a gönderdikten sonra; iki saatte bir aranır.", ""),
        ("Haberler", "Yarım saatte bir; ekonomik takvim altı saatte bir.", ""),
        ("Enflasyon, faiz, rezerv", "Açıklandıktan sonra gelir; altı saatte bir bakılır.", ""),
    ]),
    ("Nereden geliyor", [
        ("Borsa İstanbul", "Gün sonu fiyat ve hacim, endeksler, VİOP, tahvil, TLREF.", ""),
        ("İş Yatırım", "Gecikmeli seans fiyatı, mali tablolar, temettü ve sermaye işlemleri, hedef fiyat, yabancı payı.", ""),
        ("KAP, TEFAS", "Şirket bildirimleri ve yatırım fonları.", ""),
        ("TCMB", "Enflasyon, faiz, rezerv, kredi, kur geçmişi ve beklenti anketi (EVDS arşivi).", ""),
        ("CNBC, Yahoo", "Dünya endeksleri, döviz, emtia, ülke faizleri; başka ülkelerin hisseleri, bilançoları ve temettüleri.", ""),
        ("FinanceDatabase, Nasdaq, Twelve Data", "Hangi borsada hangi şirketlerin olduğu, sektörleri ve tanıtımları.", ""),
        ("Vikipedi", "Dünya endekslerinin üye listeleri; ağırlıklar bundan ve piyasa değerlerinden hesaplanır.", ""),
        ("FRED, Avrupa Merkez Bankası", "ABD ekonomisi ve faizlerin uzun geçmişi; büyük paraların 1999'a uzanan kurları.", ""),
        ("IMF, Dünya Bankası, CFTC", "Ülke öngörüleri ve istatistikleri; fonların vadeli pozisyonları.", ""),
        ("Binance, CoinGecko, Ziraat Bankası", "Kripto paralar; Türkiye'nin dolar ve avro tahvilleri.", ""),
        ("Hangisi şu an çalışıyor", "Her kaynağın ışığı, son alımı ve yedeği.", "DURUM"),
    ]),
    ("Renkler ve işaretler", [
        ("+%1,20", "Artış. Renk körlüğü için yeşil ve kırmızı yerine mavi ve turuncu `AYAR` ekranından seçilir.", "", "up"),
        ("−%1,20", "Azalış.", "", "down"),
        ("Bu renk", "Başlık ya da o an seçili olan.", "", "hot"),
        ("Bu renk", "Tıklayınca başka ekran açar.", "", "lnk"),
        ("Kenarı renkli kutu", "Uyarı: veri eski, eksik ya da dikkat isteyen bir durum var. Kenarı griyse yalnız nottur.", ""),
        ("Soluk", "Rastlantıdan ayrışmayan ya da çok az örneğe dayanan sonuç; nedeni ekranın notunda yazar.", "", "mute"),
        ("–", "Değer yok ya da hesaplanamıyor: zarar eden şirketin F/K'sı gibi. Sıfır demek değildir.", ""),
        ("canlı · gecikmeli · kapanış · eski", "Panel başlığının sağında, fiyatın durumu ve günü.", ""),
        ("↻", "Yeni veri arkada iniyor; gelince ekran kendiliğinden yenilenir.", ""),
        ("bin · mn · mr · tn", "Bin, milyon, milyar, trilyon.", ""),
        ("puan · bp", "Puan iki yüzdenin farkıdır; bp (baz puan) puanın yüzde biridir.", ""),
    ]),
    ("Burada olmayanlar", [
        ("Gecikmesiz BIST fiyatı", "Ücretli lisans ister. Emir vermeden önce aracı kurumunun ekranına bak.", ""),
        ("Emir defteri, aracı kurum dağılımı, takas", "Bunlar da lisanslı veridir; program tahmin edip yazmaz.", ""),
        ("Başka kurumların hedef fiyatları", "Analist verisi tek kurumdan, İş Yatırım'dan gelir.", "ANR"),
        ("Emir gönderme", "Buradan alım satım yapılmaz. `ISL` ekranı yalnız kayıt tutar.", ""),
        ("Yatırım tavsiyesi", "Puan, sinyal ve hesaplar geçmiş veriden çıkar; karar senindir.", ""),
    ]),
]

TROUBLE = [
    ("Ekranda", [
        ("Ekran boş ya da kayıt yok diyor", "Süzgeç çok dar olabilir: üstteki seçenekleri gevşet. Başlıkta ↻ varsa veri iniyordur, birkaç saniye bekle.", ""),
        ("Sayı eski görünüyor", "Başlığın sağında verinin günü yazar; hafta sonu ve tatilde son işlem günü görünür. Seans içindeyse Yenile düğmesine bas, düzelmezse kaynağın durumuna bak.", "DURUM"),
        ("⚠ yenilenemedi yazıyor", "Son deneme başarısız olmuş, ekrandaki son doğru veridir. Program kendiliğinden yeniden dener.", ""),
        ("Üstteki ışık ▲ ya da ■ oldu", "▲ bir şey gecikti ama eldeki veri kullanılabilir, ■ bir şey çalışmıyor; yanındaki sayı kaç konu olduğudur. Tıklayınca nedeni ve ne yapman gerektiği yazar.", "DURUM"),
        ("Komut açılmıyor", "Kutunun altında yakın seçenekler çıkar, birine tıkla. Kodu bilmiyorsan adını ya da yapmak istediğini yaz.", "HELP görevler"),
        ("Bir hisse hiç bulunamıyor", "Yeni halka arz, ilk işlem gününün akşamı bülten yayımlanınca listeye girer. Kodu değişmiş şirketi adıyla ara.", ""),
        ("Beklenmeyen hata diyor", "Yalnız o ekran etkilenir. Ayrıntısı data/log/terminal.log dosyasındadır; “Yeniden dene” çoğu kez yeter.", ""),
        ("Yazılar küçük ya da büyük", "Yazı boyu, satır sıklığı ve tema Görünüm bölümündedir.", "AYAR"),
        ("Tabloda bir sütun yok", "Başlıktaki Sütunlar düğmesinde “gizli” yazıyorsa sen gizlemişsindir: düğmeye basıp “Varsayılana dön” de.", ""),
        ("Bir ayarı bozdum", "Ayarların üstündeki “Son değişikliği geri al” bir adım geri götürür; her bölüm ayrı ayrı ilk hâline dönebilir.", "AYAR"),
    ]),
    ("Programı açarken", [
        ("Nasıl açılır", "Klasördeki start.command (Mac), start.bat (Windows) ya da start.sh (Linux) dosyasını çalıştır. Tarayıcıda 127.0.0.1:8787 adresi açılır.", ""),
        ("Mac “açılamıyor” diyor", "Sistem Ayarları → Gizlilik ve Güvenlik → Yine de Aç. Sonra dosyaya yeniden çift tıkla.", ""),
        ("Python isteniyor", "Bilgisayarda Python yoksa başlatıcı sorar ve yalnız bu klasöre taşınabilir bir kopya indirir.", ""),
        ("⚠ sunucuya bağlanılıyor yazıyor", "Programın penceresi kapanmış. Başlatma dosyasını yeniden aç; sayfa kendiliğinden bağlanır.", ""),
        ("İlk açılışta veriler eksik", "Geçmiş fiyatlar arkada iner; ilerlemesi alt çubuğun sağında yazar.", "SRC"),
    ]),
    ("Taşıma ve yedek", [
        ("Başka bilgisayara taşımak", "Programı kapat, klasörün tamamını kopyala. Tek dosya istersen “Başka bilgisayara taşı” bölümündeki “Kopya hazırla” düğmesi var. İki kopya birbirinden bağımsızdır, portföy aralarında eşitlenmez.", "AYAR taşıma"),
        ("Portföyüm nerede duruyor", "Yalnız bu bilgisayarda, klasörün içindeki data/user.db dosyasında. Hiçbir yere gönderilmez.", ""),
        ("Yanlışlıkla sildim", "Kişisel kayıtların her gün, ayrıca silmeden ve toplu eklemeden önce yedeklenir. “Kişisel veri yedekleri” bölümünden geri yükle.", "AYAR yedek"),
        ("Klasör iCloud ya da Google Drive'da", "Veri dosyaları da buluta gider ve sürekli yeniden yüklenir. Klasörü eşitlenmeyen bir yere taşıman ya da data klasörünü eşitleme dışında bırakman daha iyi olur. İki bilgisayarda aynı anda açma.", ""),
        ("Telefondan bakmak", "“Ağdan erişim” başlığında izni aç, programı yeniden başlat, telefonda aynı yerde yazan adresi gir. Yalnız güvendiğin ağda kullan.", "AYAR erişim"),
    ]),
]


# -- metinden bloğa --
def _t(s: str, r: Optional[dict] = None) -> Any:
    """`komut` parçaları tıklanır olur. r verilirse örnek hisse yerine o yazılır."""
    xs = re.split(r"`([^`]+)`", s)
    lone = lambda x: x in REG and REG[x].kinds and not REG[x].default                 # sembol isteyen ekran tek başına açılmaz: yardımı açılır
    return s if len(xs) == 1 else U.Parca.of([{"cmd": "HELP " + x if lone(x) else _mine(x, r), "l": _mine(x, r, "code")} if i % 2 else x for i, x in enumerate(xs) if x], s)


def _yerli() -> Optional[dict]:
    """Türkiye dışında örnek, ülkenin kendi hissesidir."""
    return None if ev.ev().bist else ev.hisse()


def _mine(cmd: str, r: Optional[dict], k: str = "sym") -> str:
    """Örnek hisse yerine açık olan hisse. Yabancı hissede ekran onu kabul etmiyorsa ya da komutta ikinci bir hisse varsa örnek kalır."""
    r = r or (_yerli() if ORNEK in cmd else None)
    if not r or r["kind"] not in inst.STOCKS or r["code"] in re.split(r"[\s/]", cmd):
        return cmd
    if r["kind"] == "EQ":
        return re.sub(rf"\b{ORNEK}\b", r["code"], cmd)
    w, f = cmd.split(), REG[K.parse(cmd)[0] or "DES"]
    if r["kind"] not in (*(f.kinds or ()), *(f.opt or ())) or any(x.isupper() and x not in (ORNEK, f.code) and inst.find(x) for x in w):
        return cmd
    return " ".join(r[k] if x == ORNEK else x for x in w)


def _open(cmd: str) -> dict:
    """Günlük söz ("temettü verenler") düğmede yazıldığı gibi durur, tıklayınca karşılığı olan ekran açılır."""
    if not cmd or K.parse(cmd)[0] or inst.find(cmd):
        return {"cmd": cmd}
    q = K.solve(cmd, net=False)
    return {"cmd": " ".join(x for x in (q.get("s"), q.get("fn"), q.get("a")) if x) or cmd, "l": cmd}


def _defs(part: List[tuple], **kw) -> List[dict]:
    """Dördüncü alan: "kb" ad bir tuştur, başkası adın renk sınıfıdır."""
    return [U.defs(g, [dict(_open(x[2]), k=x[0], v=_t(x[1]), kb="kb" in x[3:], c="".join(x[3:]).replace("kb", "")) for x in xs], **kw) for g, xs in part]


def _tasks(part: List[tuple]) -> List[dict]:
    return [U.defs(g, [{"k": k, "cmd": cmd, "v": v} for k, cmd, v in xs], look="ask") for g, xs in part]


def _terms(part: List[tuple]) -> List[dict]:
    return [U.defs(g, [{"k": x[0], "v": _t(x[1]), "cmd": x[2]} for x in xs]) for g, xs in part]


def _cmd(f: Fn, r: Optional[dict] = None) -> dict:
    """Ekranı açan komut: açık olan sembolle, o uymuyorsa ekranın örneğiyle."""
    ks = f.kinds or f.opt or ()
    r = r or (_yerli() if f.kinds and not f.default else None)
    if r and r["kind"] in ks:
        return {"cmd": f"{r['code'] if r['kind'] == 'EQ' else r['sym']} {f.code}", "l": f"{r['code']} {f.code}"}
    c = f.code if not f.kinds or f.default else f"{ORNEK} {f.code}" if "EQ" in f.kinds else f.ex or f.code
    return {"cmd": c, "l": c}


def _names(f: Fn) -> List[str]:
    """Ekranı açan öteki yazımlar: günlük sözler, yoksa takma adlar. Başka dilde o dilin sözleri."""
    k = dil.komutlar()
    if k:
        return [dil.Ham(x) for x in k.soz.get(f.code, [])[:4]]
    return [x.strip() for x in K.SOZ.get(f.code, "").split(",") if x][:4] or [a.lower() for a in f.alias if len(a) > 1][:3]


def _screens() -> List[dict]:
    out = [U.note("Koda tıklayınca ekran, ada tıklayınca o ekranın yardımı açılır.")]
    for g in GROUPS:
        xs = sorted((f for f in REG.values() if f.grp == g), key=lambda f: f.code)
        if xs:
            out.append(U.defs(g, [dict(_cmd(f), l=f.code, k=f.title, to="HELP " + f.code, v=f.desc) for f in xs], look="kod"))
    return out


def _screen(f: Fn, r: Optional[dict]) -> List[dict]:
    x = SCREENS.get(f.code) or {}
    rows = lambda xs: [{"k": k, "v": _t(v, r)} for k, v in xs]
    ex = x.get("demo") or [(_cmd(f)["cmd"], f.desc)]
    demo = [dict({"cmd": c} if m != c and m in [y for y, _ in ex] else {"cmd": m, "l": _mine(c, r, "code")}, v=v) for c, v in ex for m in [_mine(c, r)]]
    ks = inst.kind_names(f.kinds or f.opt or ())
    kinds = ", ".join(ks[:5]) + (" ve benzeri" if len(ks) > 5 else "")
    bos = "kendi kayıtların gelir" if f.grp == "Kişisel" else "bütün piyasa gelir" if f.grp == "Hisse" and f.code != "COMP" else "ekranın geneli açılır"
    how = [("Kodu", f.code + (f"; {', '.join(_names(f))} yazmak da olur" if _names(f) else "")),
           ("Sembol", f"Gerekir: {kinds}." + (f" Yazmazsan {f.default.split(':')[-1]} açılır." if f.default else "") if f.kinds else f"İsteğe bağlı: {kinds}. Yazmazsan {bos}." if f.opt else "Gerekmez.")]
    yab = U.defs("ABD ve dünya hisselerinde", [{"v": _t(x["yab"], r)}]) if x.get("yab") else None
    far = bool(r) and r["kind"] in inst.FOREIGN                         # yabancı hisse açıkken onu ilgilendiren satır önce gelir
    left = [U.defs("Ne gösterir", [{"v": _t(x.get("what") or f.desc or f.title, r)}]), yab if far else None,
            U.defs("Nasıl okunur", rows(x["read"])) if x.get("read") else None,
            U.defs("Seçenekler", rows(x["opts"])) if x.get("opts") else None, None if far else yab]
    right = [U.note(_t(x["care"], r), "warn", "Dikkat:") if x.get("care") else None,
             U.defs("Dene", demo, look="cmd"),
             U.defs("İlgili ekranlar", [dict(_cmd(REG[k], r), v=REG[k].title) for k in (x.get("see") or "").split() if k in REG], look="cmd") if x.get("see") else None,
             U.defs("Nasıl yazılır", [{"k": k, "v": v} for k, v in how])]
    return [U.row(left, right, w=[3, 2])]


# -- arama --
SORU = {tr.fold(x) for x in "nedir ne demek nasıl neden niye kaç bir ve ile için mi mı mu mü var yok olur yapılır yaparım istiyorum bul göster hangi hangisi".split()}
_docs: Dict[str, List[tuple]] = {}          # dil:ülke → belgeler


def _words(t: str) -> Set[str]:
    """Aranacak sözcükler. "F/K" hem f/k hem fk olarak bulunur."""
    s = tr.fold(re.sub(r"['’]\w+", "", t))
    return set(re.findall(r"\w+", s)) | {re.sub(r"\W", "", x) for x in re.findall(r"\w+(?:/\w+)+", s)}


def _index() -> List[tuple]:
    """Aranan belgeler: (küme, satır, ad, adın sözcükleri, anahtar sözcükler, metnin sözcükleri). Seçili dildeki yazılar da aranır; Türkçesi her dilde bulunur."""
    kod = f"{dil.secili()}:{ev.ev().id}"
    if kod not in _docs:
        docs: List[tuple] = []
        d = dil.yukle(dil.secili())
        plain = lambda v: getattr(v, "src", "") or "".join(z if isinstance(z, str) else z["l"] for z in v) if isinstance(v, list) else v or ""
        w = lambda *xs: set().union(*(_words(x) | (_words(d.metin(x)) if d else set()) for x in xs if x)) if any(xs) else set()

        def add(kind: str, it: dict, name: str, key: Sequence[str] = (), text: Sequence[str] = ()) -> None:
            docs.append((kind, it, {tr.fold(name), tr.fold(d.metin(name))} if d else {tr.fold(name)}, w(name), w(*key), w(plain(it.get("v")), *text)))

        soz = [*K.SOZ.items(), *((c, ", ".join(v)) for c, v in (dil.komutlar().soz.items() if d else ()))]
        for f in REG.values():
            x = SCREENS.get(f.code) or {}
            say = " ".join(v for c, v in soz if K.parse(c)[0] == f.code)
            add("Ekranlar", dict(_cmd(f), l=f.code, k=f.title, to="HELP " + f.code, v=_t(x.get("what") or f.desc)), f.title, [f.code, " ".join(f.alias), say, f.desc, *(k for k, _ in x.get("read", ()))],
                [*(v for _, v in x.get("read", ())), *(z for q in x.get("opts", ()) for z in q), x.get("yab", ""), x.get("care", "")])
        for b in _terms(TERMS):
            other = {t[0]: t[3] for _, xs in TERMS for t in xs}
            for it in b["items"]:
                add("Terimler", it, it["k"], [other[it["k"]]])
        for b in _tasks(TASKS):
            for it in b["items"]:
                add("Sorular", it, it["k"], [it["cmd"]])
        for b in _defs([*KEYS, *DATA, *TROUBLE, *START[1:]]):
            for it in b["items"]:
                add("Kullanım ve veriler", it, it["k"], [b["title"]])
        _docs[kod] = docs
    return _docs[kod]


def _score(w: str, st: Set[str], d: tuple) -> int:
    """Sözcüğün belgedeki yeri: ad 10, anahtar 6, metin 2; başı tutuyorsa biraz azı."""
    for ws, n in zip(d[3:], (10, 6, 2)):
        if st & ws:
            return n
        if len(w) > 2 and any(x.startswith(w) or len(x) > 4 and w.startswith(x[:max(5, len(x) - 1)]) for x in ws):
            return n - 1 - (n > 5)
    return 0


def search(q: str, low: int = 0) -> Tuple[Dict[str, List[dict]], bool]:
    """(küme → satırlar, bütün sözcükler birlikte bulundu mu). Kümeler en iyi sonuca göre sıralanır."""
    ws = _words(q)
    ws = {re.sub(r"\W", "", x) for x in tr.fold(q).split() if "/" in x} | {w for w in ws if "/" not in q or len(w) > 2}
    ws = {w for w in ws if w not in SORU and w not in K.DOLGU} or ws
    st, f = {w: {z for z in K._stems(w) if len(z) > 2 or z == w} for w in ws}, tr.fold(q)
    got = []
    for d in _index():
        s = [_score(w, st[w], d) for w in ws]
        if any(s):
            got.append((all(s), sum(s) + 12 * any(x == f or x.split(" (")[0] == f for x in d[2]) + 12 * (d[1].get("l") == q.upper()), d))
    full = any(a for a, _, _ in got)
    got = sorted((x for x in got if x[1] >= low and (x[0] or not full and x[1] >= 5)), key=lambda x: -x[1])
    out: Dict[str, List[dict]] = {}
    for _, _, d in got:
        out.setdefault(d[0], []).append(d[1])
    return out, full


def _found(q: str, skip: str = "", n: int = 8, low: int = 0) -> List[dict]:
    """low: bundan düşük puanlı sonuç (sözcük yalnız metnin içinde geçiyor) alınmaz."""
    out, full = search(q, low)
    look = {"Ekranlar": "kod", "Sorular": "ask"}
    bs = [U.defs(k, xs[:n], look=look.get(k, ""), sub=f"{len(xs)} sonuç, en yakın {n} tanesi" if len(xs) > n else "") for k, xs in ((k, [x for x in xs if x.get("to") != skip]) for k, xs in out.items()) if xs]
    if bs and not full and not skip:
        bs.insert(0, U.note(f"“{tr.shorten(q, 40)}” sözcüklerinin hepsi bir arada geçmiyor; en yakın sonuçlar:"))
    return bs


# -- ekran --
SECTIONS = {"başlangıç": "Başlangıç", "görevler": "Ne yapmak istiyorsun?", "ekranlar": "Bütün ekranlar", "terimler": "Terimler", "kısayollar": "Kısayollar", "veriler": "Veriler", "sorunlar": "Sorun giderme"}
SAY = {"başlangıç": "başlangıç başlamak giriş", "görevler": "görev soru", "ekranlar": "bütün ekran fonksiyon komut liste", "terimler": "terim sözlük", "kısayollar": "kısayol tuş klavye fare", "veriler": "veri kaynak renk işaret", "sorunlar": "sorun giderme hata arıza bozuk"}


def _section(t: str) -> str:
    """"HELP sözlük", "HELP kısayollar" gibi yazımda bölüm; değilse boş. Bölümün seçili dildeki adı da olur."""
    if dil.secili() != dil.KAYNAK:
        k = next((k for k, v in SECTIONS.items() if tr.fold(dil.t(v)) == tr.fold(t)), "")
        if k:
            return k
    w = [tr.fold(x) for x in t.split()]
    for near in (lambda a, b: a == b, lambda a, b: K._stems(a) & K._stems(b)):          # önce tam yazım: "sorunlar" kökünden "soru"ya da benzer
        k = next((k for k, v in SAY.items() if w and all(any(near(a, tr.fold(b)) for b in f"{k} {v}".split()) for a in w)), "")
        if k:
            return k
    return ""


def _about(args: Sequence[str]) -> Tuple[Optional[Fn], Optional[dict]]:
    """"HELP GP", "HELP THYAO GP", "HELP grafik": sorulan ekran ve varsa sembol. Bölüm adı takma addan öncedir: "HELP sözlük"."""
    f = next((REG[x] for x in (tr.fold(a).upper() for a in args) if x in REG), None) or (lookup(" ".join(args)) if args and not _section(" ".join(args)) else None)
    if f and len(args) > 2 or f and len(args) == 2 and not any(inst.find(a) for a in args if lookup(a) is not f):
        return None, None
    return f, next((r for r in (inst.find(a) for a in args if lookup(a) is not f) if r), None) if f else None


@fn("HELP", "Yardım", "Sistem", alias=("YARDIM", "?"), refresh=3600, desc="Rehber: nereden başlanır, ne nerede bulunur, terimler, kısayollar ve her ekranın nasıl okunduğu", ex="HELP GP")
def help_(c):
    said = " ".join(c.args)
    f, r = _about(K.yardim(said).split())
    sec = c.p.get("b") if c.p.get("b") in SECTIONS else "" if f else _section(said) or _section(K.yardim(said))
    q = (c.p["q"] if "q" in c.p else "" if f or sec else said).strip()[:80]
    c.p.update(b="ara" if q else "ekranlar" if f else sec or "başlangıç", q=q)
    b = c.opt("b", "Bölüm", [*SECTIONS.items()] + ([("ara", "Arama sonucu")] if q else []), cmd="HELP {v}")
    c.text("q", "Ara", hint="temettü, F/K", w=190, live=True)
    if q:
        c.sub = f"“{tr.shorten(q, 40)}”"
        s = inst.find(q)
        return ([U.defs("Sembol", [{"cmd": f"{s['sym']} DES", "l": s["code"], "v": f"{s['name']}: özetini açar."}], look="cmd")] if s else []) + _found(q) or [
            U.note([f"“{tr.shorten(q, 40)}” rehberde geçmiyor. Daha kısa bir sözcük dene ya da ", {"cmd": "HELP ekranlar", "l": "bütün ekranlara"}, " bak."])]
    if f:
        c.title, c.sub = f.title if tr.fold(f.title.split(":")[0]) == tr.fold(f.code) else f"{f.code}: {f.title}", "ekran yardımı"          # “DURUM: Durum: …” olmasın
        return _screen(f, r or c.r) + ([] if tr.fold(said).upper() == f.code else _found(said, "HELP " + f.code, 5, 5))
    c.sub = SECTIONS[b]
    if b == "başlangıç":
        return _defs([("Altı adımda tur", G.tur()), _baslangic()], look="step") + _defs(START[1:2]) + _defs(START[2:], look="step") + [_program()]
    if b == "görevler":
        return _tasks(TASKS)
    if b == "ekranlar":
        return _screens()
    if b == "terimler":
        return _terms(TERMS)
    return _defs({"kısayollar": KEYS, "veriler": DATA, "sorunlar": TROUBLE}[b]) + ([_credits()] if b == "veriler" else [])


def _program() -> dict:
    """Programın kendisi: sürüm, lisans, kaynak kodu, destek. Yalnız rehberde durur; veri ekranında bağış sözü edilmez ve bağış hiçbir şeyi açmaz."""
    adres = lambda u: u.partition("://")[2]
    return U.kv("Bu program", [("Sürüm", dil.Ham(f"{AD} {VERSION}"), "str"), ("Lisans", U.cell("GNU AGPL-3.0", url=SAYFA and "/".join((SAYFA, "blob", "main", "LICENSE"))), "str", "Açık kaynak: kullanmak, değiştirmek ve paylaşmak serbest"),
                               ("Kaynak kodu", U.cell(dil.Ham(adres(SAYFA)), url=SAYFA), "str") if SAYFA else None, ("Destek ol", U.cell(dil.Ham(adres(DESTEK)), url=DESTEK), "str", "Bağış hiçbir özelliği açmaz; her şey herkese ücretsizdir")],
                cols=2, note="Bu program yatırım tavsiyesi vermez; hesaplar ve gösterir. Kararın ve sonucu sana aittir.")


def _credits() -> dict:
    """İlk satır lisansın istediği atıftır: ad, telif ve bağlantı görünür kalmalı."""
    return U.kv("Açık kaynak parçalar", [(k, U.cell(ad, url=u), "str", n) for k, ad, u, n in (
        ("Grafikler", "TradingView Lightweight Charts™, © 2026 TradingView, Inc.", "https://www.tradingview.com/", "Apache License 2.0"), ("Yazı tipi", "IBM Plex Mono, © 2017 IBM Corp.", "https://github.com/IBM/plex", "SIL Open Font License 1.1"),
        ("Sertifika listesi", "Mozilla kök sertifikaları", "https://curl.se/docs/caextract.html", "Mozilla Public License 2.0"), ("Şirket dizini", "FinanceDatabase", "https://github.com/JerBouma/FinanceDatabase", "MIT License"))],
        cols=2, note="Lisanslar ve veri kaynakları klasördeki NOTICE dosyasında, kurulum ve taşıma README.md içinde.")


# -- ilk açılış daveti --
def invite() -> Optional[dict]:
    """Ana ekranın en üstünde yalnız ilk açılışta durur: verilerin nereden geleceği. Seçilince tur başlar (web/js/ui/tur.js)."""
    return _kaynaksec.kart() or _kaynaksec.fiyat_yok()


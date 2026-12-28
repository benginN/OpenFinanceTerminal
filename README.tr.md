# OpenFinanceTerminal

[English](README.md) · [**Tarayıcında dene**](https://benginn.github.io/OpenFinanceTerminal/) (İngilizce, örnek veriyle)

Kendi bilgisayarında çalışan, ücretsiz ve açık kaynaklı piyasa terminali. Bir kod yaz, Enter'a bas, veriyi oku: fiyat, grafik, mali tablo, tarama, makro, portföyün.

![Ana ekran: endeksler, grafik, sektörler ve ısı haritası](docs/goruntu/ana-ekran.png)

*Görüntülerdeki ve denemedeki şirketler ve fiyatlar uydurmadır.*

- **Kurulum yok.** Python 3.9 ya da yenisi yeter; paket, hesap, anahtar gerekmez.
- **Sana özel.** Sunucusu ve izleyicisi yok. Portföyün bilgisayarındaki bir dosyada durur.
- **Klavyeyle çalışır.** `THYAO GP` grafiği, `EQS` tarayıcıyı açar. `altın fiyatı`, `yükselenler` gibi sözler de olur.
- **Yorum değil veri gösterir.** Öneri vermez, aracı kuruma bağlanmaz.

## Üç adımda başla

GitHub'ı ilk kez kullanıyorsan bu kadarı yeter; yazılım bilmek gerekmez.

1. **İndir.** Bu sayfanın üstündeki yeşil **Code** düğmesine, sonra **Download ZIP**'e bas. Zip'i kalıcı bir klasöre aç.
2. **Aç.** O klasörde:

   | Bilgisayar | Ne yapılır |
   | --- | --- |
   | Windows | `start.bat` dosyasına çift tıkla |
   | macOS | `start.command` dosyasına çift tıkla |
   | Linux | Terminalde `sh start.sh` yaz |

3. **Veriyi seç.** Tarayıcında `http://127.0.0.1:8787` açılır ve verinin nereden geleceğini sorar. **Start**'a bas; altı adımlık tur programı gezdirir.

Program İngilizce ve ABD piyasasıyla açılır. Türkçe için `SETTINGS` yaz, dili Türkçe seç; ülkeni de oradan değiştirirsin.

Kapatmak için programın penceresini kapat. Python yoksa başlatıcı sorar ve yalnız bu klasöre bir kopya (20–30 MB) indirir; bilgisayarında başka bir şey değişmez.

<details>
<summary><b>macOS “doğrulayamadı” diyor</b></summary>

Program Apple'a kayıtlı bir geliştiriciden gelmediği için bir kez sorar. **Bitti**'ye bas, Sistem Ayarları → Gizlilik ve Güvenlik sayfasında `start.command` için **Yine de Aç**'ı seç.

Ya da Terminal'i aç, `sh` ve bir boşluk yaz, `start.sh` dosyasını pencereye sürükleyip Enter'a bas.
</details>

<details>
<summary><b>git ve terminal kullanıyorum</b></summary>

```
git clone https://github.com/benginN/OpenFinanceTerminal.git
cd OpenFinanceTerminal
python3 -m bt
```
</details>

<details>
<summary><b>Ev sunucumda Docker ile çalıştıracağım</b></summary>

```
git clone https://github.com/benginN/OpenFinanceTerminal.git
cd OpenFinanceTerminal
docker compose up -d
docker compose logs
```

Sunucunun IP adresiyle `http://sunucun:8787` sayfasını aç, günlükte yazan bağlantı anahtarını gir. Alan adı, HTTPS, güncelleme ve yedek: [Docker rehberi](docs/docker.md) (İngilizce).
</details>

## Hisse fiyatlarını aç

Yeni kopya yalnız resmî ve açık kaynaklarla başlar: SEC, merkez bankaları, istatistik kurumları, Borsa İstanbul, KAP, kripto, haber başlıkları. **ABD ve dünya hisse fiyatları kapalı gelir**, çünkü geldikleri siteler (Yahoo Finance, CNBC) koşullarında programla okumayı kısıtlıyor.

Açmak için ilk ekrandaki **“ABD ve dünya hisse fiyatları”** kutusunu işaretle ya da sonradan `AYAR veri kaynakları` yaz. Bilgisayarın o sitelere doğrudan bağlanır; koşullarını oku, uymak senin sorumluluğundadır. BIST mali tabloları için aynı listede İş Yatırım'ı ayrıca açman gerekir.

**SEC belgeleri** ücretsizdir, ama kurum programlardan bir iletişim adresi ister ve vermeyeni geri çevirebilir. E-postanı ilk ekrandaki isteğe bağlı kutuya ya da sonradan `AYAR` ekranına yaz; bilgisayarında durur, yalnız sec.gov'a gider.

Fiyatlar gerçek zamanlı değildir: **gün sonu ya da gecikmeli**. İlk indirme sürer: ana ekranlar dakikalar, dünyanın bütün borsaları günler. O sırada programı kullanabilirsin.

## Kullan

Yazmaya başlaman yeter; komut satırı hep dinler.

| Yaz | Ne açılır |
| --- | --- |
| `THYAO` | Şirket özeti |
| `THYAO GP` | Fiyat grafiği, göstergeler, çizim araçları |
| `THYAO FA` | Mali tablolar |
| `THYAO RV` | Benzerleriyle yan yana |
| `EQS` | Hisse tarayıcı |
| `TOP` | Ana ekran: piyasa tek sayfada |
| `IMAP` | Isı haritası |
| `ECO` | Ekonomik takvim |
| `PORT` | Portföyün; işlemler `ISL` ekranından girilir |
| `AYAR` | Veri kaynakları, ülke, dil, renkler |
| `DURUM` | Ne çalışıyor, ne çalışmıyor, neden |
| `YARDIM` | Rehber, terimler, kısayollar |

`Ctrl+Enter` (Mac'te `⌘+Enter`) komutu açık ekranın yanına açar. `?` bulunduğun ekranı anlatır. Tabloların çoğunda CSV düğmesi vardır.

| | |
| --- | --- |
| ![Şirket özeti](docs/goruntu/sirket.png) Şirket özeti | ![Fiyat grafiği](docs/goruntu/grafik.png) Fiyat grafiği |
| ![Mali tablolar](docs/goruntu/mali-tablo.png) Mali tablolar | ![Hisse tarayıcı](docs/goruntu/tarayici.png) Hisse tarayıcı |
| ![Portföy](docs/goruntu/portfoy.png) Portföy | ![Yan yana üç panel](docs/goruntu/paneller.png) Birkaç ekran birden |

90 kadar ekran var: hisseler, endeksler, vadeli ve opsiyon, tahvil ve getiri eğrileri, kur, emtia, kripto, fonlar, 197 ülkenin makro verisi, strateji testi, alarmlar, notlar. Hepsi **Daha fazla** menüsündedir. Türkiye, ABD ve 49 borsa daha; kapsam en çok ilk ikisinde derindir.

## Önce bil

- **Yatırım tavsiyesi değildir.** Program hesaplar ve gösterir; öneri vermez, aracılık yapmaz. Veri yanlış, eksik ya da gecikmeli olabilir. Kararın ve sonucu sana aittir.
- **Bağımsız bir projedir.** Adı geçen hiçbir şirket, borsa ya da siteyle bağlantısı yoktur; hiçbiri onaylamış değildir. Adlar ve markalar sahiplerinindir.

## Veri kimin?

Bu depoda yalnız kod var, piyasa verisi yok. Veriyi her kaynaktan senin bilgisayarın indirir ve kendinde tutar. Veri kaynağınındır, onun kuralları geçerlidir; bu kodun lisansı veri üzerinde hak vermez. İndirdiğini yayımlama, satma, başkasına verme.

Bir kaynağın sahibiysen ve bağlantısının kaldırılmasını istiyorsan konu (issue) aç; hemen kaldırılır.

<details>
<summary>Programın bağlanabildiği bütün adresler ve koşulları</summary>

<!-- kaynaklar: config/kaynaklar.csv dosyasından yazılır; değişince python3 -m bt.core.kaynak -->

**Açık gelenler**

| Kaynak | Ne için | Adres | Koşulu |
| --- | --- | --- | --- |
| Borsa İstanbul | Gün sonu bülteni, endeksler, VİOP, tahvil, açığa satış, genel kurul, halka arz | `www.borsaistanbul.com` | Bilgi edinmek için kullanmaya izin veriyor; kopyalayıp dağıtmayı yasaklıyor. [↗](https://www.borsaistanbul.com/telif-hakki-ve-cekince-ihbari) |
| KAP | Bildirimler, ortaklar, yönetim, şirket künyeleri | `www.kap.org.tr` | Bildirimlere erişim ücretsiz; yoğun istek yapanı sözleşmeli servise yönlendiriyor. [↗](https://kap.org.tr/tr/about/genel-bilgi) |
| TCMB EVDS | Türkiye makro serileri, resmî kurlar, ülke faizleri | `evds3.tcmb.gov.tr` | Kaynak göstererek kullanmak ve yayımlamak serbest. [↗](https://evds3.tcmb.gov.tr/igmevdsms-dis/documents/showDocument?docId=18) |
| TCMB | Günlük kur bülteni, faiz kararı toplantı takvimi | `www.tcmb.gov.tr` | Kaynak göstererek yayımlamak serbest; ticari kullanım yazılı izin istiyor. [↗](https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Bottom+Menu/Diger/Kullanim+Sartlari) |
| Ulusal Veri Yayımlama Takvimi | Türkiye resmî istatistik takvimi | `www.resmiistatistik.gov.tr` | Kendi koşul sayfası bulunamadı; TÜİK, verisinin kaynak göstererek yeniden kullanılmasına izin veriyor. [↗](https://www.tuik.gov.tr/Kurumsal/Yasal_Uyari) |
| TEFAS | Yatırım fonlarının fiyatı, büyüklüğü, dağılımı | `www.tefas.gov.tr` | Koşul sayfası okunamadı; Takasbank'ın notu verinin yeniden yayımlanmasını yasaklıyor. [↗](https://www.fonbul.com/FonBulPlus/EmeklilikFonlari/FonVeri/PortfoyDegerleriFiyatlari) |
| Avrupa Merkez Bankası | 1999'dan beri referans kurlar, duyurular | `www.ecb.europa.eu` `data-api.ecb.europa.eu` | Kaynak göstererek serbest; değişiklik yapıldıysa yazılmalı. [↗](https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html) |
| Fed | ABD merkez bankasının duyuruları | `www.federalreserve.gov` | Kamu malı; izinsiz kopyalanıp dağıtılabilir. [↗](https://www.federalreserve.gov/disclaimer.htm) |
| SEC | ABD şirketlerinin bildirimleri, mali tabloları ve ortakları | `data.sec.gov` `www.sec.gov` | Kamu malı; izinsiz kopyalanıp dağıtılabilir. Saniyede en çok 10 istek kabul ediyor. [↗](https://www.sec.gov/privacy) |
| CFTC | Vadeli işlem pozisyonları (COT) | `publicreporting.cftc.gov` | ABD kamu verisi, serbest. [↗](https://www.cftc.gov/WebPolicy/index.htm) |
| Dünya Bankası | Ülke istatistikleri | `api.worldbank.org` | CC BY 4.0 lisansı: kaynağı ve lisansı yazarak serbest. [↗](https://datacatalog.worldbank.org/public-licenses) |
| IMF | Ülke tahminleri (WEO), aylık tüketici fiyat endeksleri | `www.imf.org` `api.imf.org` | Kaynak göstererek serbest; izinsiz toplu indirme yasak. [↗](https://www.imf.org/en/About/copyright-and-terms) |
| Binance | Kripto fiyatı ve geçmişi | `data-api.binance.vision` | CC BY-NC-SA 4.0 lisansı: ticari olmayan kullanım için. [↗](https://data.binance.vision/Binance_Vision-Terms_of_Use.pdf) |
| CoinGecko | Kripto piyasa değeri | `api.coingecko.com` | Anahtarsız kullanımı açık kaynak projelere öneriyor; atıf şart. [↗](https://www.coingecko.com/en/api_terms) |
| Vikipedi | Dünya endekslerinin üye listeleri | `wikipedia.org` | CC BY-SA 4.0 lisansı: yazarları anarak ve aynı lisansla paylaşılır. [↗](https://creativecommons.org/licenses/by-sa/4.0/) |
| FinanceDatabase | Dünya şirketlerinin ve fonlarının adı, sektörü, tanıtımı | `raw.githubusercontent.com` | MIT lisansı: serbest. [↗](https://github.com/JerBouma/FinanceDatabase) |
| New York Fed | Gecelik dolar faizleri, piyasa beklenti anketi | `markets.newyorkfed.org` `www.newyorkfed.org` | Kaynak göstererek serbest. [↗](https://www.newyorkfed.org/privacy/termsofuse) |
| ABD Hazinesi | Devlet tahvili eğrisi | `home.treasury.gov` | ABD kamu verisi, serbest. [↗](https://home.treasury.gov/subfooter/site-policies-and-notices) |
| İngiltere Merkez Bankası | Gecelik faiz takası eğrisi | `www.bankofengland.co.uk` | Kaynak göstererek serbest. [↗](https://www.bankofengland.co.uk/legal) |
| BaFin | Almanya'da yöneticilerin kendi hisselerindeki işlemleri ve büyük ortaklar | `portal.mvp.bafin.de` | Kaynak göstererek serbest. [↗](https://www.bafin.de/EN/service/nutzungsbedingungen/nutzungsbedingungen_node_en.html) |
| Finansinspektionen | İsveç'te hisselerin düşeceğine oynayan fonlar ve yöneticilerin kendi hisselerindeki işlemleri | `www.fi.se` `marknadssok.fi.se` | Ücretsiz ve izinsiz kullanılır; kaynak ve tarih yazılır. [↗](https://fi.se/en/about-fi/about-fi.se/open-data/) |
| AMF | Fransa'da hisselerin düşeceğine oynayan fonlar | `www.data.gouv.fr` `static.data.gouv.fr` | Açık lisans (Licence Ouverte 2.0): kaynak ve tarih yazarak serbest. [↗](https://www.etalab.gouv.fr/licence-ouverte-open-licence/) |
| Finanstilsynet | Norveç'te hisselerin düşeceğine oynayan fonlar | `ssr.finanstilsynet.no` | Kurumun kendi açık veri arayüzü. [↗](https://ssr.finanstilsynet.no/Home/About) |
| Takasbank | Ödünç pay oranları ve açık ödünç | `www.takasbank.com.tr` | Verinin yeniden yayımlanmasını yasaklıyor. [↗](https://www.takasbank.com.tr/tr) |
| Sermaye Piyasası Kurulu | Halka arz için başvuran şirketler | `spk.gov.tr` | Kendi koşul sayfası bulunamadı; kamu kurumunun açık listesi. [↗](https://spk.gov.tr/) |
| AA Ekonomi | Haber başlıkları | `www.aa.com.tr` | Koşul metni okunmadı; yalnız başlık, saat ve bağlantı alınır. |
| Bloomberg HT | Haber başlıkları | `www.bloomberght.com` | Koşul sayfası bulunamadı; yalnız başlık, saat ve bağlantı alınır. |
| NTV Ekonomi | Haber başlıkları | `www.ntv.com.tr` | RSS akışını okuyuculara öneriyor; içeriğini kullanmak yazılı izin istiyor. [↗](https://www.ntv.com.tr/kurumsal/izinli-veri) |
| Habertürk Ekonomi | Haber başlıkları | `www.haberturk.com` | Etkin bağlantıyla kısa alıntı serbest; içeriği topluca çekmek yasak. [↗](https://www.haberturk.com/kullanim-kosullari) |
| Dünya gazetesi | Haber başlıkları | `www.dunya.com` | Koşul sayfası bulunamadı; yalnız başlık, saat ve bağlantı alınır. |
| Ekonomim | Haber başlıkları | `www.ekonomim.com` | İçeriğin izinsiz kopyalanması yasak; yalnız başlık, saat ve bağlantı alınır. [↗](https://www.ekonomim.com/p/kullanim-kosullari) |
| Milliyet Ekonomi | Haber başlıkları | `www.milliyet.com.tr` | Haberin alıntılanmasına izin vermiyor; yalnız başlık, saat ve bağlantı alınır. |
| TRT Haber Ekonomi | Haber başlıkları | `www.trthaber.com` | Koşul sayfası bulunamadı; yalnız başlık, saat ve bağlantı alınır. |
| BBC Business | Haber başlıkları | `feeds.bbci.co.uk` | Akışlarının kullanılmasını öneriyor; atıf istiyor. [↗](https://www.bbc.co.uk/news/10628494) |
| New York Times | Haber başlıkları | `rss.nytimes.com` | Haber okuyucusunda kişisel kullanıma açık; atıf istiyor. [↗](https://www.nytimes.com/rss) |
| BEA | ABD Ekonomik Analiz Bürosunun duyuruları | `apps.bea.gov` | ABD kamu verisi, serbest. [↗](https://www.bea.gov/open-data) |
| Guardian Business | Haber başlıkları | `www.theguardian.com` | Kişisel ve ticari olmayan kullanıma açık. [↗](https://www.theguardian.com/help/feeds) |

**Kapalı gelenler**

| Kaynak | Ne için | Adres | Koşulu |
| --- | --- | --- | --- |
| Google Haberler | Şirkete ve konuya göre haber araması | `news.google.com` | Akış yalnız kişisel haber okuyucusu için; başka her kullanımı yasaklıyor. [↗](https://news.google.com/robots.txt) |
| Investing.com | Haber başlıkları | `tr.investing.com` | Akışı okuyucu programlara sunuyor; veriyi saklamayı ve çoğaltmayı yasaklıyor. [↗](https://www.investing.com/webmaster-tools/rss) |
| Financial Times | Haber başlıkları | `www.ft.com` | Koşul sayfası okunamadı. |
| Ziraat Bankası | Türkiye Eurobond fiyatları | `www.ziraatbank.com.tr` | Açık bir yasağı yok, ama robots.txt dosyası kullanılan yolu programlara kapatıyor. [↗](https://www.ziraatbank.com.tr/tr/bankamiz/gizlilik-ve-cerez-politikalari/gizlilik-politikasi) |
| ForexFactory | Haftalık ekonomik takvim: beklenti ve açıklanan | `nfs.faireconomy.media` | Koşul sayfası okunamadı; arama özetinde izin şartı geçiyor. [↗](https://www.forexfactory.com/notices) |
| Nasdaq dizini | ABD sembol listesi | `www.nasdaqtrader.com` | Yalnız kişisel ve ticari olmayan kullanım için tek kopyaya izin veriyor. [↗](https://www.nasdaqtrader.com/Trader.aspx?id=CopyDisclaimMain) |
| Twelve Data | Küçük borsaların kod listesi | `api.twelvedata.com` | Yalnız iç kullanıma izin veriyor; anahtarsız kullanım belgelerinde geçmiyor. [↗](https://twelvedata.com/terms) |
| FINRA | ABD hisselerinde açığa satılmış pay sayısı, iki haftada bir | `cdn.finra.org` | Yalnız ticari olmayan kullanıma izin veriyor ve veritabanı kurmayı yasaklıyor. [↗](https://www.finra.org/terms-of-use) |
| FRED | ABD ve dünya makro serileri | `fred.stlouisfed.org` | Sitesinden programla veri çekmeyi ve veriyi saklamayı yasaklıyor. [↗](https://fred.stlouisfed.org/legal/terms/) |

**Koşulu yasaklayanlar; kapalı gelir ve ayrı dosyada durur, istenirse pakete hiç konmaz**

| Kaynak | Ne için | Adres | Koşulu |
| --- | --- | --- | --- |
| İş Yatırım | BIST'in gecikmeli fiyatı, mali tabloları, sermaye işlemleri, yabancı payı, analist beklentisi | `www.isyatirim.com.tr` | Robotla ve benzeri araçlarla erişimi yasaklıyor. [↗](https://www.isyatirim.com.tr/SiteAssets/pdf/Terms_Of_Use.pdf) |
| Yahoo Finance | Dünya hisselerinin kapanışları, temettü, mali tablo | `query1.finance.yahoo.com` `query2.finance.yahoo.com` | İzinsiz otomatik araçla veri toplamayı ve buna yardım etmeyi yasaklıyor. [↗](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) |
| CNBC | Dünya endeksleri, döviz, emtia, faiz, yabancı hisse fiyatları | `quote.cnbc.com` `ts-api.cnbc.com` | Otomatik araçla veri çekmeyi ve içeriği başka bir programa koymayı yasaklıyor. [↗](https://www.versantmedia.com/terms) |

<!-- /kaynaklar -->

Python yoksa ve indirmeyi kabul edersen başlatıcı `github.com` adresine bağlanır.

Bu özetler hukuki görüş değildir; bağlayıcı olan sitenin kendi metnidir.
</details>

## Gizlilik

- Portföy, işlemler, notlar ve alarmlar `data/user.db` dosyasında durur, hiçbir yere gitmez.
- Veri aldığın site IP adresini ve sorduğun sembolü görür; adedi ve maliyeti görmez.
- Terminali yalnız kendi bilgisayarın açabilir. Ev ağına açmak ayrı bir seçimdir ve anahtar ister.

## Veri nerede

| Yer | İçinde ne var | Kaybolursa |
| --- | --- | --- |
| `data/market.db` | Piyasa verisi; birkaç yüz MB'a çıkar | Kendiliğinden yeniden iner |
| `data/user.db` | Portföy, işlemler, alarmlar, notlar, ayarlar | Yalnız yedekten döner |
| `data/yedek/` | `user.db` dosyasının günlük yedekleri | – |

Klasör iCloud, Google Drive ya da OneDrive ile eşitleniyorsa (masaüstü çoğu zaman öyledir) `data/` da eşitlenir. İstemiyorsan klasörü başka yere taşı; eşitlenen aynı klasörü iki bilgisayarda birden çalıştırma.

**Güncelleme:** yeni sürümü indir, eski `data` klasörünü içine kopyala; ya da `git pull`.

## Sık sorulan sorular

**Terminal verilerimi nasıl saklıyor?**
Yalnız kendi bilgisayarında, `data` klasöründe: bir dosyada portföyün, işlemlerin, notların ve ayarların, ötekinde inen piyasa verisi durur. Programın arkasında bir sunucu yoktur; yazarı dahil hiç kimse verilerini göremez. Çevrimiçi denemede portföy kaydedilmez, yalnız görünüm ayarları kendi tarayıcında hatırlanır.

**Denemedeki şirketler neden uydurma? Gerçek veri bir kez indirilip gösterilemez mi?**
Hisse fiyatları için hayır. Sorun ne sıklıkta yenilendiği değil, yayımlanması: fiyat kaynaklarının çoğu verisinin yeniden yayımlanmasına izin vermiyor, tek bir eski kopya bile koşullarına aykırı olur. SEC belgeleri gibi bazı resmî veriler yayımlanabilir, ama gerçek şirketin yanında uydurma fiyat yanıltıcı olurdu. Kurulan program gerçek veriyi doğrudan bilgisayarına indirir.

**Gerçekten ücretsiz mi?**
Evet. Abonelik, hesap, reklam ya da ücretli sürüm yok; kaynak kodu açık. Beğenirsen [bir kahve ısmarlayabilirsin](https://ko-fi.com/bengin).

**Programlama bilmem gerekiyor mu?**
Hayır. İndir, aç, çift tıkla: [Üç adımda başla](#üç-adımda-başla).

**Hisse ekranları neden boş?**
Yeni kopyada ABD ve dünya hisse fiyatları kapalıdır. Nedeni ve nasıl açılacağı: [Hisse fiyatlarını aç](#hisse-fiyatlarını-aç). İlk indirme birkaç dakika sürer.

**Fiyatlar gerçek zamanlı mı?**
Hayır, gün sonu ya da gecikmeli. Hızlı alım satım için kullanma.

**Buradan alım satım yapabilir miyim?**
Hayır, aracı kurum bağlantısı yok. Portföyünü izlemek için işlemlerini kaydedebilirsin.

**Yapay zekâ kullanıyor mu? “Ne olur” sonuçları tahmin mi?**
Hiçbir yapay zekâ servisi çağrılmaz, sayıları bir dil modeli üretmez. “Ne olur”, varlıkların 2012'den beri faiz, dolar, petrol, altın ve borsayla nasıl oynadığını ölçer ve olası aralığı gösterir. Geçmişteki ilişki değişebilir, yani bu bir öngörü değildir. İstersen `API` ekranından kendi yapay zekâ programını bağlayabilirsin; izin vermedikçe portföyünü göremez.

**Telefonda kullanabilir miyim?**
Deneme telefon tarayıcısında açılır. Programın kendisi bilgisayar ister; `--lan` ile başlatırsan ev ağındaki cihazlar bir anahtarla bağlanır.

**Kendi sunucumda barındırabilir miyim?**
Evet, Docker ile: [Docker rehberi](docs/docker.md). Her zaman bağlantı anahtarı ister. Bir kopya bir kişi içindir, çünkü anahtarı bilen herkes aynı portföyü görür. Herkese açma: fiyat kaynaklarının çoğu yalnız kişisel kullanıma izin veriyor.

**Güncelleyince portföyüm silinir mi?**
`data` klasörünü korursan hayır: [Veri nerede](#veri-nerede).

**Kodu kendi projemde kullanabilir miyim?**
Evet, [AGPL-3.0](#lisans) koşullarıyla. Lisans kodu kapsar, programla indirdiğin veriyi değil.

## Bir şey yanlış görünürse

1. `DURUM` yaz. Yeşil olmayan her şeyin yanında nedeni ve ne yapılacağı yazar.
2. Hisse ekranları boşsa fiyatlar kapalıdır: [Hisse fiyatlarını aç](#hisse-fiyatlarını-aç).
3. `python3 -m bt --denetle` bütün ekranları denetler. Ayrıntılı günlük `data/log/terminal.log` dosyasındadır.
4. Olmadıysa [konu aç](https://github.com/benginN/OpenFinanceTerminal/issues).

<details>
<summary>Komut satırı seçenekleri</summary>

```
python3 -m bt [--port 8787] [--no-browser] [--offline] [--no-jobs] [--lan] [--verbose]
```

| Seçenek | Ne yapar |
| --- | --- |
| `--port` | Kapı numarası; 8787 doluysa sonraki dokuzu denenir |
| `--no-browser` | Tarayıcıyı açmaz |
| `--offline` | İnternete çıkmaz, eldeki veriyle çalışır |
| `--no-jobs` | Arka planda veri toplamaz |
| `--lan` | Aynı ağdaki cihazlar anahtarla bağlanır |
| `--verbose` | Günlüğü pencereye de yazar |
| `--denetle` | Bütün ekranları eldeki veriyle denetler |
| `--paketle` | Programı ve veriyi öteki bilgisayarın için tek dosyada toplar. İçinde kayıtların vardır, paylaşma. `--kisisel-yok` kişisel kayıtları koymaz |
| `--paketle --verisiz` | Yalnız program, veri yok. `--acik` notları ve kısıtlı bağlantıları da çıkarır |

`BT_DATA_DIR` veriyi başka klasörde tutar; `BT_PYTHON` hangi Python'un kullanılacağını seçer.
</details>

## Katkı

[CONTRIBUTING.md](CONTRIBUTING.md) · [kendi diline çevir](docs/translating.md) · [SECURITY.md](SECURITY.md) · [mimari](docs/mimari.md)

```
python3 -m tests.hepsi     # internete çıkmaz, gerçek verine dokunmaz
```

Kodun çoğu bir yapay zekâ yardımcısıyla (Claude) yazıldı; bir insan yönlendirdi ve denetledi. Yanlış bir sayı bulursan lütfen bildir.

Program işine yarıyorsa [bir kahve ısmarlayabilirsin](https://ko-fi.com/bengin). Her özellik herkese ücretsizdir.

## Lisans

[GNU Affero Genel Kamu Lisansı v3.0](LICENSE). Kullanabilir, değiştirebilir, paylaşabilirsin; değiştirilmiş sürümü dağıtır ya da ağ üzerinden sunarsan kaynağını da paylaşman gerekir. Paketteki bileşenler ve veri atıfları [NOTICE](NOTICE) dosyasındadır.

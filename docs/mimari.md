# Mimari

Kodu ilk kez açan için: parçalar nerede, veri nasıl akıyor, yeni borsa nasıl eklenir. Ekran yazma kuralları [arayuz.md](arayuz.md), katkı adımları [CONTRIBUTING.md](../CONTRIBUTING.md) dosyasında.

```
kaynak  →  doğrulama  →  depo  →  hesap  →  ekran (blok listesi)  →  tarayıcı
bt/sources  bt/core/http   data/*.db   bt/model   bt/fn                     web/js
```

Akış tek yönlüdür. Tarayıcı yalnız yerel sunucuyla konuşur, dış dünyaya hiç gitmez.

## Katmanlar

| Klasör | Görevi | Bilmediği |
| --- | --- | --- |
| `bt/core/` | Ağ kapısı, veritabanı, önbellek, takvim, zamanlayıcı, sağlık kaydı, ayarlar, yedek | Piyasa hesabı |
| `bt/sources/` | Kaynak başına bir dosya: indir, denetle, düz Python değerine çevir | Depo ve ekran |
| `bt/model/` | Enstrüman, fiyat, kur, mali tablo, tahvil, opsiyon, fon, portföy ve risk hesapları | Ekranın görünüşü |
| `bt/jobs/` | Arka planda düzenli çalışan işler; listesi `registry.py` | – |
| `bt/fn/` | Ekranlar. Her biri bir `Ctx` alır, blok listesi döndürür | HTML |
| `bt/arac/` | Elle çalıştırılan araçlar; program bunları çağırmaz | – |
| `bt/dil/` | Arayüz dili: sunucudan çıkan yanıtı seçili dile çevirir. Kurallar [translating.md](translating.md) dosyasında | Ekranın ne hesapladığı |
| `bt/server/` | Yerel HTTP sunucusu, `/api/` uçları, açılış ve kapanış | – |
| `web/js/` | Komut satırı, paneller, blokları çizen tek çizici (`ui/blocks.js`), etkileşimli ekranlar (`panels/`) | Hesap (`panels/neolur.js` dışında) |
| `config/` | Elle tutulan listeler: borsalar, dünya enstrümanları, borsa fonları, ülkeler, seriler, takvim | – |
| `tests/` | Ağsız testler, uydurma piyasa (`ornek.py`), sahte kaynaklar | – |

Ortak hesap tek yerdedir: fiyat ve günlük değişim `model/quotes.py`, fiyat geçmişi `model/bars.py`, oranlar `model/metrics.py`, faize, kura ve borsaya duyarlık `model/etken.py` (kaydırıcılı `NEOLUR` ekranı aynı hesabı tarayıcıda yineler; `tests/test_etken.py` ikisini karşılaştırır), sembol çözümleme `model/inst.py`. Aynı sayı bu yüzden her ekranda aynıdır.

## Bir ekran nasıl açılır

1. Tarayıcı yazılan komutu `/api/fn/GP?s=THYAO` gibi bir isteğe çevirir. Serbest yazımı (`altın fiyatı`) sunucuda `fn/_komut.py` anlar.
2. `bt/fn/__init__.py` ekranın işlevini bulur, sembolü çözer ve çalıştırır. Ekranın hatası kendi panelinde kalır.
3. Ekran veriyi `model` katmanından okur. Elde veri varsa beklemez; yenisi arkada iner (`core/req.py`). Hiç yoksa en çok 25 saniye bekler.
4. Dönen bloklar (`tiles`, `table`, `line`, …) tarayıcıda çizilir.
5. Yeni veri gelince sunucu `/api/events` (Server-Sent Events) üzerinden haber verir, yalnız o veriyi kullanan açık paneller yenilenir. Ekranın arkada başlattığı iş sonuç vermediyse haber verilmez ya da bir süre yinelenmez; yoksa yenilenen ekran işi yeniden başlatır ve döngü bitmez. Not, işlem, alarm gibi kişisel kaydı değiştiren her `/api/do/…` isteğinin ardından sunucu `user` olayını yayar; öteki pencerede açık portföy ve listeler de böyle tazelenir.

## Ağ

Dışarı çıkan her istek `bt/core/http.py` içindeki `fetch` işlevinden geçer:

- Sunucu başına istek aralığı ve eşzamanlılık (`HOSTS`). Üst üste hatada ya da "yavaşla" yanıtında devre kesici açılır ve o sunucuya bir süre gidilmez.
- HTTP 200 yetmez: içerik türü ve biçimi denetlenir. Sonuç veri, boş ya da türü belli bir hatadır (`errors.py`).
- Başarı ve hata kaynak bazında kaydedilir (`health.py`). `DURUM` sayfasındaki ve üst çubuktaki ışığın rengine `model/durum.py` karar verir; ayrıntı `SRC` ekranındadır.
- Ayarlardan kapatılan kaynağa hiç gidilmez. `--offline` bütün istekleri keser.

### Kaynak kütüğü

`config/kaynaklar.csv` programın gidebildiği her siteyi sayar: ne için, hangi adresler, koşulu ne diyor, ne zaman okundu, yeni kurulumda açık mı, hangi atfı istiyor. `core/kaynak.py` onu okur; `AYAR veri kaynakları`, ilk açılıştaki seçim, `DURUM`, README'lerdeki liste ve NOTICE'taki atıflar oradan gelir. Satır değişince belgeler `python3 -m bt.core.kaynak` ile yenilenir, `tests/test_kaynaklar.py` karşılaştırır.

- **Önce izin.** Hiç kaydı olmayan kullanıcı kaynakları seçene kadar `fetch` hiçbir isteği dışarı bırakmaz ve zamanlayıcı bekler (`kaynak.izin`, `kaynak.bekler`).
- **Ayrılabilir bağlantılar.** Koşulu programla okumayı yasaklayan sitelerin dosyaları (`sources/isy.py`, `sources/yahoo.py`, `sources/cnbc.py`) silinse de program çalışır: `bt/sources/__init__.py` yerlerine her çağrıda "bu sürümde yok" diyen bir vekil koyar, `kaynak.kapali(ad)` True döner. Öteki dosyalar bunlardan biçim ya da sabit almaz; ortak olanlar `sources/birim.py` içindedir.
- **Yayımlanan paket.** `python3 -m bt --paketle --acik` bu üç dosyayı koymaz; `--acik kapali` koyar ama yeni kurulumda kapalı gelirler. Varsayılanı `kaynak.YAYIN` belirler. README ve NOTICE'taki listeler pakete girenlere göre yeniden yazılır.

### Örnek veri kipi

`python3 -m bt --ornek` ya da ilk ekrandaki “Önce örnek veriyle gez” düğmesi, `data/ornek` içinde uydurma şirketlerle dolu ayrı bir piyasa kurup onu ayrı bir süreçte, ağa kapalı açar (`bt/ornek.py`). Kendi kayıtlarına dokunmaz; ekranın başında sürekli “ÖRNEK VERİ” yazar.

## Depo

İki SQLite dosyası var, ikisi de WAL kipinde.

**`data/market.db`**: yeniden indirilebilir.

| Tablo | İçindeki |
| --- | --- |
| `inst` | Bütün enstrümanlar. Kimlik `TÜR:KOD` biçimindedir: `EQ:THYAO`, `US:AAPL`, `INT:SAP.DE`, `FX:USDTRY` |
| `bars` `wbars` | Günlük ve haftalık fiyat, ham |
| `bist` | BIST bülteninin ek alanları: ağırlıklı ortalama, işlem sayısı, açığa satış, işaretler |
| `ca` `members` | Sermaye işlemleri; endeks üyeliğinin tarihli geçmişi |
| `fin` `fin_items` `fin_state` | BIST mali tabloları, kalem adları, hangi şirketin ne zaman okunduğu |
| `kap` `kap_sym` `kap_days` | KAP bildirimleri |
| `odunc` | Takasbank: hissenin günlük ödünç oranı ve geri verilmemiş ödünç |
| `nabiz` | Şirketlerin KAP'ta her ay kendi bildirdiği sayılar: yolcu, prim, mağaza |
| `haber` `haber_sym` | Haber başlıklarının iki yıllık arşivi, gün başına sıkıştırılmış bir satır (yalnız başlık, saat, kaynak, bağlantı); şirkete göre dizini |
| `series` `obs` | Makro seriler ve gözlemleri |
| `quotes` | Son kotasyonlar |
| `viop` `ttb` `funds` `fund_d` `fund_a` `yab` `target` `roll` | VİOP, tahvil bülteni, fonlar, yabancı payı, hedef fiyat, vadeli geçişleri |
| `pdr` `pdr_h` | Fonların aylık portföy raporları: raporun künyesi ve sınama sonucu; fon, hisse, adet, maliyet |
| `snap` | Borsa İstanbul'un gün sonu fotoğrafı: tarayıcının okuduğu hazır alanlar |
| `wser` `wsnap` `wprof` `wfin` `wca` | Dünya hisseleri: bir yıllık kapanış, fotoğraf, tanıtım, mali tablo, temettü ve bölünme |
| `kv` | Önbellek ve küçük durum kayıtları |
| `files` `health` `health_h` `breaker` `jobs` `quarantine` | İnen günler, kaynak sağlığı ve saatlik özeti, devre kesici, işlerin durumu, kurala uymayan kayıtlar |

**`data/user.db`**: kişisel ve yeri doldurulamaz: `pf` `tx` (portföy, işlem) `watch` `alerts` `alert_log` `notes` `screens` `donuk` (dondurulmuş listeler: hisseler o günkü fiyatlarıyla) `kv` (ayarlar).

- Şema `bt/core/schema.py` içinde bir adım listesidir. Yeni sürüm listenin sonuna eklenir; yayımlanmış adım değiştirilmez. Yalnız fon geçmişinin iki tablosunu `model/fund.py`, fon raporlarının iki tablosunu `model/tutan.py` ilk kullanımda kurar.
- Yazma tek kilit altındadır, aynı anda en çok iki okuma yapılır.
- `bars` ham fiyat tutar. Bölünme ve temettü düzeltmesi okurken uygulanır (`model/ca.py`).
- Fiyattan hesaplanıp saklanan her sonuç fiyat geçmişinin sürümüne (`model/surum.py`) bağlanır.
- `market.db` bozulursa okunabilen satırlar kurtarılır (`core/salvage.py`), `user.db` son sağlam yedekten döner.

## Zamanlayıcı

`bt/jobs/registry.py` işleri şöyle tanımlar:

```python
Job("kap", "KAP bildirimleri", ingest.kap_poll, open_every=60, every=240, prio=3, retry=300)
```

| Alan | Anlamı |
| --- | --- |
| `every`, `open_every` | Kapalıyken ve seans açıkken kaç saniyede bir |
| `at` | Günde bir, İstanbul saatiyle |
| `retry` | Hatadan sonra kaç saniye beklenir |
| `prio` | Küçük olan önce; ilk kurulumda ekranların dolma sırasını belirler |
| `heavy` | Uzun işler ayrı sırada yürür: 4 hafif, 3 ağır iş aynı anda |
| `needs` | Bu `kv` kaydı yoksa iş açılışta beklemeden çalışır |

Sıradaki çalışma zamanı diskte durur; bilgisayar uyusa da kaçan iş açılışta tamamlanır. İş işlevi bir `ctx` alır: `ctx.step` ilerlemeyi yazar ve kapanış isteğini görür, `ctx.again(saniye)` işi kaldığı yerden sürdürür. Her iş yarıda kesilebilir ve yeniden çalışabilir olmalı.

Yeni kurulumda önce en yeni bülten iner ve ana ekran onunla dolar (`ingest.eod`), geçmiş arkadan gelir (`ingest.backfill`).

## Dünya borsaları

Borsa İstanbul'un yolu ayrıdır (`model/market.py`): resmî bülten, tarihli endeks üyeliği, KAP. Öteki 50 borsa `model/yurtdisi.py` üzerinden tek yoldan geçer:

1. **Dizin**, ayda bir: şirket listesi FinanceDatabase'den, eksik borsalarda Twelve Data listesinden ve `config/borsa_ek.csv` dosyasından. `choose` her şirkete tek bir ana borsa seçer; başka ülkedeki kopyası `dup` işareti alır ve toplamlara girmez.
2. **Kapanış** (`jobs/borsalar.py`): borsa kapandıktan 25 dakika sonra bütün hisselerin kotasyonu tek turda iner, fotoğraf yeniden hesaplanır (`compute` → `wsnap`).
3. **Geçmiş**: bir yıllık günlük kapanış, `wser` içinde sıkıştırılmış durur. Uzun geçmiş, temettü ve mali tablo bir şirketin ekranı açılınca ya da arkada büyükten küçüğe iner. Kaynağın hatası bir sonraki hesaptan önce onarılır: `mend` peni ile sterlini karıştıran seriyi tek birime çevirir, `stray`'in bulduğu günleri (on ya da daha çok hissenin aynı gün sıçrayıp ertesi gün eski yerine döndüğü) siler.
4. **Endeks üyeleri**, ayda bir (`jobs/uyelik.py`): `config/dunya_endeks.csv` içindeki endekslerin listesi Vikipedi'den okunur, adlar şirket dizinindeki kodlara çevrilir. Eksik ya da bozuk gelen liste eldekini ezmez.

Ekranlar borsa farkını bilmez: `fn/_pazar.py`, seçilen borsa hangisi olursa olsun aynı alan adlarıyla bir fotoğraf verir. Taramanın hangi hisselerde yapılacağını (`ALMANYA fk<10`, `BIST 30 fk<8`) `model/evren.py` çözer; `EQS` ekranı ve tarama alarmı aynı işlevi kullandığı için biri ötekinden başka sonuç vermez.

Bir ekranın hangi sembolde çalıştığını, üstündeki sekmeleri ve ondan sonra nereye bakılacağını `fn/_yol.py` bilir ([ekran kuralları](arayuz.md)).

New York'ta kaydı olan şirketin son yıllık raporunu (10-K, 20-F, 40-F) `model/kirilim.py` SEC'ten okur ve satışı ürüne, bölgeye, bölüme ve büyük müşteriye ayırır (`GELIR`). Parçaların toplamı şirketin satışını %1 içinde tutmuyorsa o dağılım gösterilmez.

`model/borsa.py` hangi ülkenin borsasının ne zaman açık olduğunu bilir. Windows'ta saat dilimi verisi bulunmadığı için yaz saati kuralları orada hesaplanır. Yabancı resmî tatiller listelenmez.

### Yeni borsa eklemek

1. `config/borsalar.csv` dosyasına bir satır ekle. Sütunların anlamı dosyanın başında yazar.
2. Endeksi `config/dunya.csv` içinde `W` türüyle tanımla ve kodunu `endeks` sütununa yaz. Endeksin geçmişi hiçbir kaynakta yoksa sütunu boş bırak; en büyük şirketlerin ağırlıklı ortalaması kullanılır.
3. Parasının dolar ve TL kuru bulunabilmeli: gerekirse `config/dunya.csv` dosyasına `FX` satırı ekle.
4. Kaynak fiyatı paranın kuruşuyla veriyorsa (Londra peni gibi) `kuruş` sütununu 100 yap ve para kodunu `bt/sources/birim.py` içindeki `MINOR` listesine ekle.
5. Yaz saati kuralı var olanlardan (`US EU AU NZ CL EG IL`) biri değilse `borsa._span` içine ekle.
6. Şirket dizininde kodları yoksa `dizin` sütununa Twelve Data'nın borsa kodunu (`td:XXXX`) ya da `ek` yaz ve hisseleri `config/borsa_ek.csv` dosyasına ekle.
7. Kodu `config/ulkeler.csv` dosyasında o ülkenin `borsa` sütununa yaz; `WECO` borsanın ekonomiye oranını bununla bulur.
8. `python3 -m unittest tests.test_borsa tests.test_yurtdisi tests.test_ulke`. Satır sayısı ve istisna listeleri bu testlerde yazılıdır, onları da güncelle.
9. Programı başlat, `MKT m=KOD` ekranını aç. README, README.tr ve bu belgedeki borsa sayısını değiştir; `tests.test_depo` karşılaştırır.

## Sınama

- `tests/__init__.py` veri klasörünü geçici klasöre alır ve ağı kapatır. Testler gerçek veriye dokunamaz.
- `tests/ornek.py` 40 hisselik uydurma bir piyasa kurar ve saati sabitler. `tests/test_ekranlar.py` onunla bütün ekranları her seçeneğiyle, beş ayrı anda ve boş depoda dener.
- `python3 -m bt --denetle` aynı geziyi eldeki gerçek veriyle yapar.
- `tests/test_dongu.py` bütün ekranları birlikte açar, kaynaklar kapalıyken kendini durmadan yenileyen ekran arar.
- `tests/test_dil.py` İngilizcesi yazılmamış metin, bozuk yer tutucu ve çeviride kaybolmuş komut arar.
- `tests/test_arayuz.py` arayüzü gerçek bir tarayıcıda sürer.

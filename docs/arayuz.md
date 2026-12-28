# Ekran ve arayüz kuralları

Bu belge, terminale ekran ekleyen ya da görünümünü değiştiren içindir. Genel tanıtım [README](../README.md) dosyasında.

## Bir ekran nasıl oluşur

Her ekran `bt/fn/` altında bir Python işlevidir. Bir `Ctx` alır, **blok listesi** döndürür. Tarayıcıdaki tek çizici (`web/js/ui/blocks.js`) bütün ekranları bu listeden çizer; ekran başına JavaScript yazılmaz.

```python
@fn("ORNEK", "Örnek ekran", "Hisse", kinds=("EQ",), topics=("eod",), desc="HELP'te görünen açıklama")
def ornek(c):
    n = int(c.opt("n", "Dönem", [("20", "20 gün"), ("60", "60 gün")], "20"))     # üstteki düğmeler
    h = bars.hist(c.sym)                                                          # düzeltilmiş fiyat geçmişi
    if len(h["d"]) < n:
        raise NoData(f"{c.code} için {n} günlük geçmiş yok")
    c.src("Borsa İstanbul", h["d"][-1])                                           # ekranın altındaki kaynak satırı
    return [U.tiles([("Son", h["c"][-1], "px"), ("En yüksek", max(h["h"][-n:]), "px")]),
            U.line("Fiyat", [U.series(c.code, h["d"], h["c"])], "px")]
```

| Seçenek | Anlamı |
| --- | --- |
| `kinds` | Ekran sembol ister, yalnız bu türleri kabul eder |
| `opt` | Sembol isteğe bağlıdır (`YAB` ve `THYAO YAB` ikisi de açılır) |
| `topics` | Hangi olay ekranı tazeler: `quotes` (yeni fiyat) `eod` (gün sonu) `snap` (hazır alanlar yenilendi) `fin` (mali tablo) `kap` `user` (kendi kayıtların) `alert` `health` |
| `refresh` | En sık kaç saniyede bir tazelensin |
| `desc` | HELP'in ekran listesindeki tek satır; neyi içerdiğini yazar |
| `ex` | Örnek komut; ekran gezgini de bunu dener |
| `only` | Yalnız Borsa İstanbul'u kapsayan ekranda: neden öteki hisselerde çalışmadığı ve yerine açılabilecek ekranlar |
| `uygun` | Türü uyan sembolde de açılamayabilen ekranda `uygun(enstrüman)`; `False` dönerse ekran o sembolde hiçbir yerde önerilmez |

Bloklar: `tiles` `kv` `table` `line` `bars` `scatter` `heat` `tree` `items` `defs` `note` `text` `form` `row` `custom`. Seçenekleri `bt/fn/ui.py` içinde yazar.

Gerçekten etkileşim isteyen ekran (fiyat grafiği, opsiyon stratejisi) `custom` bloğuyla `web/js/panels/<ad>.js` modülünü çağırır. Modül `mount(el, veri, bk)` işlevini verir ve `{update, destroy, still}` döndürebilir. Yeni veri geldiğinde panel, basılı düğme bırakılana kadar çizmeyi bekletir, yoksa tıklama boşa gider; kendi zamanlayıcısıyla yeniden çizen modül aynı şeyi `await calm()` (`web/js/ui/bas.js`) ile yapar.

## Ekranlar arasındaki yol

Her ekranın üstünde bağlı ekranların sekmeleri, alt çubukta sıradaki adımlar, ekran kodunun altında bütün ekranların menüsü durur. Üçünü de tarayıcıda `web/js/ui/yol.js` çizer, ne önerileceğini `bt/fn/_yol.py` bilir ve yanıtın `yol` alanıyla gönderir.

- **`SEKME`**: sembolün türüne, sembolsüz ekranda konuya göre satırlar. Ad kullanıcının sorusudur ve kısadır: "Fiyat ne bekliyor", "DCF" değil.
- **`SIRA`**: ekrandan sonra bakılacak yerler, `(ad, komut kalıbı)`. `{s}` açık sembol, `{c}` onun kodu, `{m}` seçili borsa, `{x}` o borsanın ana endeksi. İlk dördü görünür; o sembolde çalışmayan atlanır, yerine sonraki gelir.
- **Yeni ekran** adını birine ya da ötekine ekler; satırı olmayan ekranı test yakalar. Kaydı olmayan kod sessizce atlandığı için satır, ekrandan önce de yazılabilir.
- **Çalışmayan ekran önerilmez.** Türü `kinds` ve `opt` söyler, geri kalanını `uygun` ya da `UYGUN` tablosu. Yalnız çalışmayacağı kesin bilinen elenir: verisi daha inmemiş ekran açık kalır. Sekmeler, menü, komut önerileri ve alt çubuk aynı işleve, `calisir`'a sorar.
- **Zorlanan ekran** (`AAPL OMON`) başka bir şeyin verisini göstermez: nedenini ve o sembolde çalışan iki ekranı yazar. Neden, ekranın `only` seçeneğinde ya da `KAPSAM` tablosundadır.
- Yalnız Borsa İstanbul'u gösterenler `YEREL`, Türkiye'nin verisini gösterenler `TURKIYE` kümesindedir; yabancı borsaya ya da hisseye bakana önerilmezler. Ekran öteki borsalara açılınca kümeden kendiliğinden çıkar.
- Aynı söz sekmede başka çevrilecekse sözlükte `"Bilanço@YOL"` diye yazılır.
- Satır en çok 28 pikseldir; alçak ya da dar panelde küçülür, çok küçük panelde gizlenir, yazdırılmaz. `AYAR görünüm` bütünüyle kapatır.

## Yardım kaydı

Başlıktaki `?` düğmesinin ve `HELP ORNEK` komutunun gösterdiği metin `bt/fn/yardim.py` içindeki `SCREENS` sözlüğündedir. Yeni ekran ekleyen oraya bir kayıt yazar; kaydı olmayan ekran testte hata verir.

```python
"ORNEK": dict(
    what="Ekranın ne gösterdiği, bir iki cümle. Terim ilk geçtiği yerde açıklanır.",
    read=[("En yüksek", "Ekranda yazan ad ve ne anlama geldiği. En önemli iki üç sayı yeter.")],
    opts=[("Dönem", "Düğmenin ekrandaki adı ve ne yaptığı. Adsız düğme takımında seçenekler “A · B” diye yazılır.")],
    yab="ABD ve dünya hisselerinde ekranda ne değişir. Değişen yoksa yazılmaz.",
    care="Yanlış okunmaya açık yer. Yoksa boş bırakılır.",
    see="GP HP", demo=[("THYAO ORNEK", "bu komutun ne getirdiği")]),
```

Örnek komutlarda THYAO yazılır; o sırada başka bir hisse açıksa yardım örnekleri onun koduyla gösterir.

`` `GP` `` gibi ters tırnak içindeki komut tıklanır; bu, ekranların kendi notlarında, uyarılarında ve hata ipuçlarında da geçerlidir (ipucu balonunda değil). Bağlantı, klavyeden yazılanın bağışlayıcı yolundan geçmez: kodu, sembolü ve seçeneği tam yaz. Ekran gezgini kayıtlardaki bütün komutları çalıştırır ve anlatılan seçeneklerin ekranda gerçekten bulunduğunu denetler. Kullanıcı ekranı günlük bir sözle arayacaksa (“yükselenler”) o söz `bt/fn/_komut.py` içindeki `SOZ` sözlüğüne eklenir.

## Sayı biçimleri

Biçim kodu sütunda ya da blokta verilir, metne çevirme yalnız `web/js/core/fmt.js` içinde yapılır. Python tarafındaki eşi `bt/core/tr.py`; ikisinin aynı sonucu verdiği testle denetlenir.

| Kod | Örnek | Kullanım |
| --- | --- | --- |
| `px` | 312,25 | Fiyat; basamak sayısı büyüklüğe göre |
| `pct` | +%1,32 | Değişim: işaretli ve renkli |
| `pc` | %38,6 | Düzey: işaretsiz (verim, pay, faiz) |
| `bp` `pp` | −23 bp, +0,62 puan | Faiz ve oran farkı |
| `big` | 7,55 mr | Tutar: bin, mn, mr, tn |
| `x` | 8,4x | Çarpan |
| `date` `dt` `ym` | 24.12.2026 | Gün, an, ay |

Tarih her yerde tam sayıdır (`20261224`), an saniyedir. Boş değer `None` olarak gönderilir ve "–" görünür. **Boş değer hiçbir zaman sıfır yazılmaz.**

## Renk

Renk anlam taşır, süs değildir.

- **Amber:** başlık, seçili düğme, tıklanabilir komut satırı.
- **Yeşil / kırmızı:** yalnız işaretli değişim. İşaret her zaman yazılıdır, yani renk tek başına bilgi taşımaz. Ayarlardan mavi / turuncu seçilebilir.
- **Mavi yazı:** bağlantı.
- **Sarı:** uyarı, bayat veri.

Seri renkleri `--s1` … `--s8` sırasıyla verilir, sıra değişmez, dokuzuncu renk üretilmez. Bir varlığın rengi süzgeç değişince değişmez. Sekiz renk üç temada da denetlendi; komşu renklerin ayrımı şöyle:

| Tema | Renk körlüğünde en küçük fark | Normal görüşte en küçük fark | Zemine karşıtlık |
| --- | --- | --- | --- |
| Siyah, gece | 10,1 | 21,1 | hepsi 3:1 üstünde |
| Açık | 11,8 | 20,5 | dört renk 3:1 altında: çizgi ucunda değer ve tablo görünümü bu yüzden zorunlu |

Hedef: renk körlüğünde en az 8, normal görüşte en az 15 (OKLab farkı ×100). Renk değiştirilirse ölçüm yinelenmeli.

## Grafik

- Tek eksen. Ölçeği farklı iki ölçü iki ayrı grafiktir ya da ortak tabana (100) çekilir.
- İki ve daha çok seride açıklama satırı vardır; son değer adın yanında yazar.
- Başvuru çizgisi kesik çizgidir ve adı üzerinde yazar.
- Her grafikte ipucu, tablo görünümü, CSV ve "Resim" bulunur.
- Zaman ekseni olan her grafik sürükleyerek ölçülür (`web/js/ui/olcer.js`). Yazılan sayının türünü serinin biçimi belirler: fiyat ve tutarda yüzde, faiz ve oranda puan, sütunda toplam ya da ortalama. Biçimin yetmediği yerde ekran söyler: `U.line(…, olc="puan")`. Yatay parmak hareketi ölçer, dikey olan sayfanındır.
- Seans sayısı yalnız her günün noktası olan bölümde yazılır. Eskisi seyreltilmiş ya da haftalık olan seriye `tam=` (kesintisiz günlük bölümün ilk günü) verilir; öncesinde süre ay ve yılla yazar.
- Tek serili fiyat grafiğinin başlığında görünen aralığın değişimi yazar. Aralık takvim ayıyla sayılır ve kıyas endeksi (`kiyas=`) getiri tablosunun kullandığı seridir; aynı süre iki yerde ayrı sayı göstermez.
- Olay işaretleri `bt/fn/_olay.py` içinde kurulur, `olay=` ile verilir: temettü, sermaye işlemi, bilanço günü, endeks değişikliği, sert gün. Harf, türün seçili dildeki adının ilk harfidir. Yeni tür ekleyen `TURLER` ve `web/js/ui/olay.js` `AD` içine yazar.
- Resim 1200×675'tir, iki kat çözünürlükte kaydedilir; başlık, dönem, kaynak, tarih ve programın adı (`bt/core/ad.py`) üzerindedir. Kullanıcının tutarları resme girmez: kişisel ekranlarda para biçimindeki grafik kendiliğinden yüzdeye çevrilir, başka yerde `gizli=True` verilir.
- Eksik gün çizgide boşluk olarak kalır, sıfıra inmez.

## Metin

- Türkçe, "sen" diliyle, kısa. Kısaltma ve yabancı terim ancak piyasada yerleşikse kullanılır.
- Hata iletisi iki parçadır: ne oldu, ne yapılabilir. `UserError(ileti, hint=…)`, `NoData(ileti, ipucu)`.
- Hesabın varsayımı ekranda yazar: hangi dönem, hangi paranın alım gücü, neyin dışarıda bırakıldığı.
- Tablo notu, tabloda görülmeyen bir şey söylüyorsa konur.

## Kesintiye dayanıklılık

1. Ekran kaynağı doğrudan çağırmaz; `cache.get`, `cache.keep`, `series.*` ve `bars.*` kullanır.
2. Elde veri varsa ekran beklemez. Yenisi arkada iner (`bt/core/req.py`) ve gelince yalnız onu bekleyen panel yenilenir. O sırada başlıkta "↻" görünür.
3. Elde hiç veri yoksa bekleme sınırlıdır.
4. Ekranın asıl konusu olmayan veri eksikse ekran kapanmaz: `series.maybe` ve `bars.maybe` boş döner, sayı boş kalır, neyin eksik olduğu ekranda yazar.
5. BIST fiyatından hesaplanan ve saklanan her sonuç fiyat geçmişinin sürümüne (`surum.rev()`) bağlanır. Yeni bülten ya da sermaye işlemi gelince kendiliğinden yenilenir.

## Kişisel ayarlar

Kullanıcının seçtiği her şey `user.db` içinde durur, tarayıcıda değil; klasörle birlikte taşınır.

- **Yeni ayar:** anahtarı ve varsayılanı `bt/core/settings.py` `DEFAULTS` içine, sınırı ya da seçenekleri `RANGE`, `CHOICE` ya da `SHAPE` içine, bölümü `bt/fn/ayar.py` `ALAN` içine yazılır. Bozuk ya da tanınmayan değer okunurken varsayılana döner. Bölümü olmayan ayarı test yakalar.
- **Arayüzde** değer `app.settings` içindedir. `save(app, {…})` (`web/js/ui/tercih.js`) önce ekranda uygular, sonra saklar; kabul edilmezse eskisine döner. Her değişiklikte, başka pencereden gelse de, `on('ayar', ({v, old}) => …)` çalışır.
- **Artış ile iyi aynı renk değildir.** Artış ve azalış `--up` `--down`, iyi ve kötü `--good` `--bad`: Doğu Asya düzeninde artış kırmızıdır ama hata da kırmızı kalır. Bir hücre "tamam" ya da "sorunlu" diyorsa tonu `good` ya da `bad` olur, `up` ya da `down` değil.
- **Tablo:** kullanıcının sütun seçimi ekran koduna ve tablonun başlığına bağlıdır; başlığı değişen tabloya `id=` verilir. Sütunun kimliği (`U.col` ilk değeri) sonradan değişirse o sütunun seçimi unutulur.
- Görünüm kuralları `web/css/kisisel.css` içindedir; hiçbiri varsayılan seçimlerle ekranı değiştirmez.

## Bir değişiklikten sonra

```
python3 -m bt --denetle              # her ekranı, her düğmesiyle, eldeki veriyle dener
python3 -m unittest                  # hesaplar, kesinti ve tarayıcı testleri
```

`--denetle` çöken ekranı, "NaN" yazan sayıyı, boyu tutmayan seriyi, hiçbir yere gitmeyen bağlantıyı ve yardımda önerilip açılmayan komutu bulur. Görünümü ise bakmadan geçme: geniş ekranda (1500), telefonda (390) ve yazdırma görünümünde aç.

"""Ekranlar arasındaki yol: sekme satırı, sıradaki adımlar, bir ekranın açık sembolde çalışıp çalışmadığı.

SEKME  sembolün türüne (sembolsüz ekranda konuya) göre sekmeler: (ekran, sorunun dilinde ad).
SIRA   ekrandan sonra bakılacaklar: (cümle gibi ad, komut kalıbı). Sembolün ailesine özel liste "DES/endeks" diye yazılır.
       Kalıpta {s} açık sembol, {c} kodu, {m} seçili borsa, {x} o borsanın ana endeksi. {s} isteyen satır sembolsüz ekranda düşer.
UYGUN  ekran o sembolde çalışır mı. Yalnız çalışmayacağı kesin bilinen elenir; verisi daha inmemiş olan çalışır sayılır.

Kaydı olmayan ekran bütün tablolarda kendiliğinden atlanır: yeni ekranın satırı önceden yazılabilir. Yeni ekran açan, adını SEKME'ye, sonraki
adımlarını SIRA'ya ekler; türü uyduğu halde açılamadığı sembol varsa kaydına uygun=... verir. Adların İngilizcesi sözlükte "Bilanço@YOL" diye yazılır.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import dil
from ..core import settings, tr
from ..core.db import mdb
from ..core.log import log
from ..model import bars, borsa, inst, opt, uyelik
from . import REG, Fn

EN_COK = 4          # açılamayan ekranın yerine önerilecek adım sayısı

# --- sekmeler ---------------------------------------------------------------------------------------------------------------
SEKME: Dict[str, List[Tuple[str, str]]] = {
    # sembolün ailesi
    "hisse": [("DES", "Özet"), ("GP", "Grafik"), ("FA", "Mali tablolar"), ("RV", "Değerleme"), ("ERN", "Bilanço"), ("DVD", "Temettü"), ("N", "Haber"), ("ICR", "İçeriden işlemler"), ("TUTAN", "Fonlar"), ("HVT", "Oynaklık"), ("DCF", "DCF"), ("GELIR", "Gelir dağılımı"), ("NEDEN", "Hareket"), ("BTST", "Strateji testi")],
    "fon": [("DES", "Özet"), ("GP", "Grafik"), ("TUTAN", "İçindekiler"), ("ETFS", "Künye"), ("COMP", "Kıyasla"), ("DVD", "Temettü"), ("HVT", "Oynaklık"), ("REEL", "Enflasyona karşı"), ("SEAG", "Aylara göre"), ("MC", "Benzetim"), ("BTST", "Strateji testi")],
    "endeks": [("DES", "Özet"), ("GP", "Grafik"), ("IMOV", "Katkılar"), ("N", "Haber"), ("COMP", "Kıyasla"), ("TA", "Teknik"), ("HVT", "Oynaklık"), ("SEAG", "Aylara göre"), ("NEDEN", "Hareket"), ("VIOP", "Vadeli"), ("OMON", "Opsiyon"), ("COT", "Pozisyonlar"), ("BTST", "Strateji testi")],
    "doviz": [("DES", "Özet"), ("GP", "Grafik"), ("FX", "Kurlar"), ("N", "Haber"), ("COT", "Pozisyonlar"), ("HVT", "Oynaklık"), ("SEAG", "Aylara göre"), ("REEL", "Enflasyona karşı"), ("NEDEN", "Hareket"), ("VIOP", "Vadeli"), ("OMON", "Opsiyon"), ("BTST", "Strateji testi")],
    "emtia": [("DES", "Özet"), ("GP", "Grafik"), ("EMT", "Emtia tablosu"), ("N", "Haber"), ("COT", "Pozisyonlar"), ("HVT", "Oynaklık"), ("SEAG", "Aylara göre"), ("REEL", "Enflasyona karşı"), ("NEDEN", "Hareket"), ("VIOP", "Vadeli"), ("BTST", "Strateji testi")],
    "kripto": [("DES", "Özet"), ("GP", "Grafik"), ("KRP", "Kripto piyasası"), ("N", "Haber"), ("COMP", "Kıyasla"), ("HVT", "Oynaklık"), ("SEAG", "Aylara göre"), ("REEL", "Enflasyona karşı"), ("COT", "Pozisyonlar"), ("NEDEN", "Hareket"), ("BTST", "Strateji testi")],
    "faiz": [("DES", "Özet"), ("GP", "Grafik"), ("GC", "Getiri eğrisi"), ("WB", "Öteki ülkeler"), ("HP", "Gün gün"), ("N", "Haber"), ("COT", "Pozisyonlar"), ("TA", "Teknik")],
    "tahvil": [("DES", "Özet"), ("GP", "Grafik"), ("YAS", "Getiri hesabı"), ("GC", "Getiri eğrisi"), ("ISL", "Portföye ekle"), ("NOT", "Notların")],
    "vadeli": [("DES", "Özet"), ("GP", "Grafik"), ("VIOP", "Sözleşme"), ("OMON", "Opsiyon"), ("HP", "Gün gün"), ("HVT", "Oynaklık"), ("STRS", "Stres testi")],
    "seri": [("DES", "Seri"), ("GP", "Grafik"), ("COMP", "Kıyasla"), ("NOT", "Notların")],
    "oran": [("DES", "Özet"), ("GP", "Grafik")],
    # sembolsüz ekranların konusu
    "piyasa": [("TOP", "Ana ekran"), ("MOST", "Hareketliler"), ("SEKT", "Sektörler"), ("IMAP", "Isı haritası"), ("EQS", "Tarayıcı"), ("ERN", "Bilançolar"), ("DVD", "Temettüler"), ("MKT", "Büyük şirketler"), ("BORS", "Dünya"), ("BRD", "Genişlik"), ("BIST", "Endeksler"), ("RRG", "Göreli güç"), ("GUN", "Günün özeti"), ("NEDEN", "Hareket"), ("SKOR", "Puanlar"), ("SINY", "Teknik sinyaller")],
    "olay": [("N", "Haberler"), ("KAP", "Bildirimler"), ("FARK", "Raporda ne değişti"), ("CACS", "Hak kullanımı"), ("HARZ", "Halka arzlar"), ("ICR", "Kim geri alıyor"), ("YAB", "Yabancılar"), ("ACS", "Açığa satış"), ("ANR", "Hedef fiyatlar"), ("ORT", "Ortaklar"), ("TAVAN", "Tavan ve taban"), ("LIKI", "Likidite")],
    "dunya": [("BORS", "Borsalar"), ("WEI", "Endeksler"), ("FX", "Kurlar"), ("EMT", "Altın ve emtia"), ("KRP", "Kripto"), ("WB", "Faizler"), ("ETFS", "Borsa fonları"), ("N", "Haberler"), ("COT", "Pozisyonlar"), ("WECO", "Ülke ekonomileri")],
    "makro": [("ECO", "Takvim"), ("MAC", "Türkiye"), ("NABIZ", "Bu ay"), ("ECFC", "Tahminler"), ("WIRP", "Faiz yolu"), ("NEOLUR", "Ne olursa ne olur"), ("WECO", "Ülkeler"), ("ECST", "Tek ülke"), ("REEL", "Enflasyona karşı"), ("GC", "Getiri eğrisi"), ("SERI", "Seri çiz"), ("EVDS", "Bütün seriler")],
    "tahviller": [("BOND", "TL tahvil"), ("EUB", "Dolar tahvili"), ("YAS", "Getiri hesabı"), ("GC", "Getiri eğrisi"), ("WB", "Dünya faizleri"), ("ECFC", "Tahminler")],
    "vadeliler": [("VIOP", "Vadeli"), ("OMON", "Opsiyon"), ("COT", "Yabancı vadeliler"), ("ACS", "Açığa satış")],
    "fonlar": [("FON", "Türkiye fonları"), ("ETFS", "Dünya fonları"), ("COMP", "Kıyasla"), ("REEL", "Enflasyona karşı")],
    "sinama": [("COMP", "Kıyasla"), ("CORR", "Korelasyon"), ("SPRD", "Makas"), ("BTST", "Strateji testi"), ("EQBT", "Tarama testi"), ("FKT", "Faktörler"), ("OLAY", "Olay etkisi"), ("DON", "Dondurulmuş listeler"), ("REEL", "Enflasyona karşı"), ("SINY", "Teknik sinyaller")],
    "portfoy": [("PORT", "Portföy"), ("ISL", "İşlemler"), ("MON", "İzleme"), ("ALRT", "Alarmlar"), ("NOT", "Notlar"), ("STRS", "Stres testi"), ("MC", "Benzetim"), ("SABAH", "Sen yokken"), ("OPT", "Dağılım")],
    "program": [("HELP", "Yardım"), ("AYAR", "Kişiselleştir"), ("DURUM", "Durum"), ("SRC", "Kaynaklar"), ("FLDS", "Alan adları"), ("API", "Dışarı aktar")],
}
AILE = {"EQ": "hisse", "US": "hisse", "INT": "hisse", "IDX": "endeks", "W": "endeks", "FX": "doviz", "CMD": "emtia", "CRY": "kripto", "RT": "faiz", "ETF": "fon", "FON": "fon", "FUT": "vadeli", "OPT": "vadeli", "BOND": "tahvil", "EUB": "tahvil", "MAC": "seri", "X": "oran"}
KONU = tuple(k for k in SEKME if k not in set(AILE.values()))
GRUP = {"Hisse": "olay", "Piyasa": "piyasa", "Dünya": "dunya", "Makro": "makro", "Tahvil": "tahviller", "Vadeli": "vadeliler", "Fon": "fonlar", "Analiz": "sinama", "Kişisel": "portfoy", "Sistem": "program"}          # tabloda olmayan ekranın satırı
# Menünün başındaki on iki ekran: sekmelerden sonra sırayla bunlar
ONDE = "TA COMP HP KAP SKOR STRS ALRT GIP SEAG REEL".split()
ONDE0 = "TOP GUN MOST IMAP EQS BORS WEI FX EMT ECO N PORT".split()

# --- sıradaki adımlar -------------------------------------------------------------------------------------------------------
SIRA: Dict[str, List[Tuple[str, str]]] = {
    # sembol
    "DES": [("Benzerleriyle kıyasla", "{s} RV"), ("Geçmişte sına", "{s} BTST"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Enflasyonu yendi mi", "{s} REEL"), ("Grafikte gör", "{s} GP")],
    "DES/fon": [("Benzer fonlarla kıyasla", "{s} COMP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Geçmişte sına", "{s} BTST")],
    "DES/endeks": [("Kim taşıdı", "{s} IMOV"), ("Üyelerini haritada gör", "IMAP {c}"), ("Geçmişte sına", "{s} BTST"), ("Alarm kur", "{s} ALRT"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Öteki yatırımlarla kıyasla", "{s} COMP")],
    "DES/doviz": [("Vadelisinde ne kadar", "{s} VIOP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Fonlar hangi tarafta", "{s} COT"), ("Geçmişte sına", "{s} BTST"), ("Alarm kur", "{s} ALRT"), ("Öteki kurlar", "{s} FX")],
    "DES/emtia": [("Fonlar hangi tarafta", "{s} COT"), ("Enflasyonu yendi mi", "{s} REEL"), ("Geçmişte sına", "{s} BTST"), ("Alarm kur", "{s} ALRT"), ("Öteki emtialar", "{s} EMT")],
    "DES/kripto": [("Öteki yatırımlarla kıyasla", "{s} COMP"), ("Geçmişte sına", "{s} BTST"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT")],
    "DES/faiz": [("Getiri eğrisindeki yeri", "{s} GC"), ("Öteki ülkelerle kıyasla", "{s} WB"), ("Fonlar hangi tarafta", "{s} COT"), ("Alarm kur", "{s} ALRT"), ("Kim ne bekliyor", "ECFC")],
    "DES/tahvil": [("Getirisini hesapla", "{s} YAS"), ("Getiri eğrisindeki yeri", "{s} GC"), ("Portföye ekle", "{s} ISL"), ("Enflasyonu yeniyor mu", "REEL"), ("Öteki tahviller", "BOND")],
    "DES/vadeli": [("Opsiyonuna bak", "{s} OMON"), ("Ne kadar oynak", "{s} HVT"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Bütün vadeliler", "VIOP")],
    "DES/seri": [("Başka serilerle çiz", "SERI {c}"), ("Yatırımlarla kıyasla", "{s} COMP"), ("Yeni verisi ne zaman", "ECO"), ("Kim ne bekliyor", "ECFC")],
    "GP": [("Hareketin nedeni", "{s} NEDEN"), ("Destek ve direnç", "{s} TA"), ("Geçmişte sına", "{s} BTST"), ("Alarm kur", "{s} ALRT"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Haberine bak", "{s} N"), ("Özetine dön", "{s} DES")],
    "GIP": [("Günlük grafiği", "{s} GP"), ("Haberine bak", "{s} N"), ("Kolay alınıp satılıyor mu", "{s} LIKI"), ("Alarm kur", "{s} ALRT"), ("Gün gün fiyatları", "{s} HP")],
    "HP": [("Grafikte gör", "{s} GP"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Enflasyonu yendi mi", "{s} REEL"), ("Ne kadar oynak", "{s} HVT"), ("Özetine dön", "{s} DES")],
    "FA": [("Benzerleriyle kıyasla", "{s} RV"), ("Fiyat ne bekliyor", "{s} DCF"), ("Borcu ne zaman ödenecek", "{s} BORC"), ("Kârı gerçek mi", "{s} KALITE"), ("Karnesi", "{s} SKOR"), ("Kârını ortağa veriyor mu", "{s} DVD"), ("Çeyrek sonuçları", "{s} ERN")],
    "GELIR": [("Tabloların tamamı", "{s} FA"), ("Benzerleriyle kıyasla", "{s} RV"), ("Kime bağımlı", "{s} ZINCIR"), ("Fiyat ne bekliyor", "{s} DCF"), ("Çeyrek sonuçları", "{s} ERN")],
    "BORC": [("Kâr buna yetiyor mu", "{s} FA"), ("Kötü günde ne olur", "{s} STRS"), ("Kârı gerçek mi", "{s} KALITE"), ("Karnesi", "{s} SKOR"), ("Benzerleriyle kıyasla", "{s} RV")],
    "KALITE": [("Tabloların tamamı", "{s} FA"), ("Borcu ne zaman ödenecek", "{s} BORC"), ("Benzerleriyle kıyasla", "{s} RV"), ("Karnesi", "{s} SKOR"), ("Kendi ölçütünle tara", "EQS{m}")],
    "ZINCIR": [("Geliri nereden", "{s} GELIR"), ("Birlikte mi oynuyorlar", "{s} CORR"), ("Raporda ne değişti", "{s} FARK"), ("Haberine bak", "{s} N"), ("Benzerleriyle kıyasla", "{s} RV")],
    "FARK": [("Bildirimleri", "{s} KAP"), ("Haberine bak", "{s} N"), ("Tabloların tamamı", "{s} FA"), ("Fiyat ne yaptı", "{s} GP"), ("Bilanço açıklayanlar", "ERN{m}"), ("Haberlere bak", "N")],
    "RAPOR": [("Özetine dön", "{s} DES"), ("Portföye ekle", "{s} ISL"), ("Alarm kur", "{s} ALRT"), ("Notunu yaz", "{s} NOT")],
    "RV": [("Farkın nedeni tablolarda", "{s} FA"), ("Fiyat ne bekliyor", "{s} DCF"), ("Sektörün bütünü", "{s} SEKT"), ("Daha ucuzunu tara", "EQS{m}"), ("Karnesi", "{s} SKOR")],
    "DCF": [("Benzerleriyle kıyasla", "{s} RV"), ("Büyüme gerçekten var mı", "{s} FA"), ("Analistler ne diyor", "{s} ANR"), ("Kötü günde ne olur", "{s} STRS"), ("Karnesi", "{s} SKOR")],
    "SKOR": [("Puanın nedeni tablolarda", "{s} FA"), ("Benzerleriyle kıyasla", "{s} RV"), ("Sektörün bütünü", "{s} SEKT"), ("Fiyat ne bekliyor", "{s} DCF"), ("Kendi ölçütünle tara", "EQS{m}"), ("Karne işe yaramış mı", "FKT"), ("Bilanço açıklayanlar", "ERN{m}"), ("Sektörlere bak", "SEKT{m}")],
    "EE": [("Hedef fiyatlar", "{s} ANR"), ("Beklenti tutmuş mu", "{s} ERN"), ("Fiyat ne bekliyor", "{s} DCF"), ("Tabloların tamamı", "{s} FA")],
    "ANR": [("Kâr beklentileri", "{s} EE"), ("Kendi hesabını yap", "{s} DCF"), ("Benzerleriyle kıyasla", "{s} RV"), ("Alarm kur", "{s} ALRT"), ("Karneye göre sırala", "SKOR"), ("Kendi ölçütünle tara", "EQS"), ("Bilanço açıklayanlar", "ERN")],
    "ERN": [("Tabloların tamamı", "{s} FA"), ("Kâr beklentileri", "{s} EE"), ("Fiyat ne bekliyor", "{s} DCF"), ("Benzerleriyle kıyasla", "{s} RV"), ("Kendi ölçütünle tara", "EQS{m}"), ("Bilançodan sonra fiyat", "OLAY t=bilanco"), ("Karneye göre sırala", "SKOR{m}"), ("Temettü verenler", "DVD{m}")],
    "DVD": [("Kâr buna yetiyor mu", "{s} FA"), ("Enflasyonu yendi mi", "{s} REEL"), ("Benzerleriyle kıyasla", "{s} RV"), ("Portföye ekle", "{s} ISL"), ("Hak kullanım takvimi", "CACS"), ("Yüksek verimlileri tara", "EQS{m} dy>4 & fk>0"), ("Temettüden sonra fiyat", "OLAY t=temettu"), ("Karneye göre sırala", "SKOR{m}")],
    "KAP": [("Fiyat o gün ne yaptı", "{s} GP"), ("Haberine bak", "{s} N"), ("Olaylardan sonra fiyat", "{s} OLAY"), ("Şirket pay alıyor mu", "{s} ICR"), ("Bugün ne oldu", "GUN"), ("Raporda ne değişti", "{s} FARK"), ("Hak kullanım takvimi", "CACS"), ("Geri alım yapanlar", "ICR"), ("Haberlere bak", "N")],
    "ICR": [("Hangi fonlarda var", "{s} TUTAN"), ("Yabancılar ne yapıyor", "{s} YAB"), ("Kimler ortak", "{s} ORT"), ("Olaylardan sonra fiyat", "{s} OLAY"), ("Bildirimleri", "{s} KAP"), ("Geri alımdan sonra fiyat", "OLAY t=gerialim"), ("Yabancılar ne yapıyor", "YAB"), ("Ortakları ara", "ORT"), ("Bildirimler", "KAP")],
    "TUTAN/fon": [("Benzer fonlarla kıyasla", "{s} COMP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Kötü günde ne olur", "{s} STRS"), ("Portföye ekle", "{s} ISL"), ("Öteki fonlar", "FON")],
    "TUTAN": [("Şirket pay alıyor mu", "{s} ICR"), ("Yabancılar ne yapıyor", "{s} YAB"), ("Kimler ortak", "{s} ORT"), ("Benzerleriyle kıyasla", "{s} RV"), ("Fonlara bak", "FON")],
    "ORT": [("Pay alıp satıyorlar mı", "{s} ICR"), ("Yabancılar ne yapıyor", "{s} YAB"), ("Hangi fonlarda var", "{s} TUTAN"), ("Bildirimleri", "{s} KAP"), ("Geri alım yapanlar", "ICR"), ("Yabancılar ne yapıyor", "YAB"), ("Bildirimler", "KAP")],
    "YAB": [("Açığa satan var mı", "{s} ACS"), ("Şirket pay alıyor mu", "{s} ICR"), ("Kolay alınıp satılıyor mu", "{s} LIKI"), ("Grafikte gör", "{s} GP"), ("Açığa satılanlar", "ACS"), ("Geri alım yapanlar", "ICR"), ("Hareketliler", "MOST"), ("Karneye göre sırala", "SKOR")],
    "ACS": [("Yabancılar ne yapıyor", "{s} YAB"), ("Vadelisine bak", "{s} VIOP"), ("Kolay alınıp satılıyor mu", "{s} LIKI"), ("Alarm kur", "{s} ALRT"), ("Yabancılar ne yapıyor", "YAB"), ("Hareketliler", "MOST"), ("Teknik sinyal verenler", "SINY"), ("Vadeli piyasa", "VIOP")],
    "LIKI": [("Açığa satan var mı", "{s} ACS"), ("Ne kadar oynak", "{s} HVT"), ("Yabancılar ne yapıyor", "{s} YAB"), ("Gün içine in", "{s} GIP"), ("Tavan ve taban yapanlar", "TAVAN"), ("Hareketliler", "MOST"), ("Kendi ölçütünle tara", "EQS")],
    "TAVAN": [("Kolay alınıp satılıyor mu", "{s} LIKI"), ("Haberine bak", "{s} N"), ("Olaylardan sonra fiyat", "{s} OLAY"), ("Alarm kur", "{s} ALRT"), ("Tavandan sonra fiyat", "OLAY t=tavan"), ("Hareketliler", "MOST"), ("Yeni halka arzlar", "HARZ"), ("Bugün ne oldu", "GUN")],
    "SEAG": [("Geçmişte sına", "{s} BTST"), ("Ne kadar oynak", "{s} HVT"), ("Enflasyonu yendi mi", "{s} REEL"), ("Grafikte gör", "{s} GP")],
    "NEDEN": [("Haberine bak", "{s} N"), ("Grafikte gör", "{s} GP"), ("Ne kadar oynak", "{s} HVT"), ("Alarm kur", "{s} ALRT"), ("Hareketliler", "MOST{m}"), ("Haritada gör", "IMAP{m}"), ("Haberlere bak", "N"), ("Yaklaşan veriler", "ECO")],
    "N": [("Hareketin nedeni", "{s} NEDEN"), ("Fiyat ne yaptı", "{s} GP"), ("Bildirimleri", "{s} KAP"), ("Çeyrek sonuçları", "{s} ERN"), ("Alarm kur", "{s} ALRT"), ("Bugün ne oldu", "GUN"), ("Yaklaşan veriler", "ECO"), ("Dünya ne yapıyor", "BORS"), ("Hareketliler", "MOST")],
    # kıyas, risk, sınama
    "COMP": [("Birlikte mi oynuyorlar", "{s} CORR"), ("Enflasyonu yendi mi", "{s} REEL"), ("Kötü günde ne olur", "{s} STRS"), ("Önündeki yıl nasıl olabilir", "{s} MC"), ("Enflasyonu yendi mi", "REEL"), ("Birlikte mi oynuyorlar", "CORR"), ("Dağılımını iyileştir", "OPT"), ("Dünya endeksleri", "WEI")],
    "REEL": [("Öteki yatırımlarla kıyasla", "{s} COMP"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Önündeki yıl nasıl olabilir", "{s} MC"), ("Grafikte gör", "{s} GP"), ("Getirileri kıyasla", "COMP"), ("Enflasyon nereye gidiyor", "ECFC"), ("Fonlara bak", "FON"), ("Birikim hesabı yap", "MC")],
    "TA": [("Geçmişte sına", "{s} BTST"), ("Hareketin nedeni", "{s} NEDEN"), ("Gün içine in", "{s} GIP"), ("Alarm kur", "{s} ALRT"), ("Ne kadar oynak", "{s} HVT"), ("Teknik sinyal verenler", "SINY")],
    "BTST": [("Bugün ne diyor", "{s} TA"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Taramanı sına", "EQBT"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Faktörleri sına", "FKT")],
    "HVT": [("Kötü günde ne olur", "{s} STRS"), ("Endekse ne kadar bağlı", "{s} BETA"), ("Faiz, dolar oynarsa", "{s} NEOLUR"), ("Önündeki yıl nasıl olabilir", "{s} MC"), ("Alarm kur", "{s} ALRT"), ("Opsiyonu ne fiyatlıyor", "{s} OMON"), ("Nelerle birlikte oynuyor", "{s} CORR")],
    "BETA": [("Faiz, dolar oynarsa", "{s} NEOLUR"), ("Kötü günde ne olur", "{s} STRS"), ("Ne kadar oynak", "{s} HVT"), ("Nelerle birlikte oynuyor", "{s} CORR"), ("Eşiyle makası", "{s} SPRD")],
    "CORR": [("Eşiyle makası", "{s} SPRD"), ("Endekse ne kadar bağlı", "{s} BETA"), ("Getirileri kıyasla", "{s} COMP"), ("Kötü günde ne olur", "{s} STRS"), ("Dağılımını iyileştir", "OPT"), ("Makasını izle", "SPRD"), ("Getirileri kıyasla", "COMP"), ("Kötü günde ne olur", "STRS")],
    "SPRD": [("Nelerle birlikte oynuyor", "{s} CORR"), ("Açığa satan var mı", "{s} ACS"), ("Getirileri kıyasla", "{s} COMP"), ("Alarm kur", "{s} ALRT"), ("Birlikte mi oynuyorlar", "CORR"), ("Getirileri kıyasla", "COMP"), ("Altın ve emtia", "EMT")],
    "MC": [("Kötü günde ne olur", "{s} STRS"), ("Ne kadar oynak", "{s} HVT"), ("Enflasyonu yendi mi", "{s} REEL"), ("Alarm kur", "{s} ALRT"), ("Kötü günde ne olur", "STRS"), ("Dağılımını iyileştir", "OPT"), ("Portföyüne dön", "PORT"), ("Enflasyon nereye gidiyor", "ECFC")],
    "STRS": [("Faiz, dolar oynarsa", "{s} NEOLUR"), ("Önündeki yıl nasıl olabilir", "{s} MC"), ("Nelerle birlikte oynuyor", "{s} CORR"), ("Ne kadar oynak", "{s} HVT"), ("Alarm kur", "{s} ALRT"), ("Ne olursa ne olur", "NEOLUR"), ("Önündeki yıl nasıl olabilir", "MC"), ("Dağılımını iyileştir", "OPT"), ("Birlikte mi oynuyorlar", "CORR"), ("Portföyüne dön", "PORT")],
    "OPT": [("Kötü günde ne olur", "STRS"), ("Önündeki yıl nasıl olabilir", "MC"), ("Birlikte mi oynuyorlar", "CORR"), ("Portföyüne dön", "PORT")],
    "NEOLUR": [("Kötü günde ne olur", "{s} STRS"), ("Endekse ne kadar bağlı", "{s} BETA"), ("Alarm kur", "{s} ALRT"), ("Portföyün kötü günde", "STRS"), ("Kim ne bekliyor", "ECFC"), ("Yaklaşan veriler", "ECO"), ("Getiri eğrisini aç", "GC")],
    "FKT": [("Karnesi", "{s} SKOR"), ("Benzerleriyle kıyasla", "{s} RV"), ("Geçmişte sına", "{s} BTST"), ("Bugün kim önde", "SKOR"), ("Taramanı sına", "EQBT"), ("Kendi ölçütünle tara", "EQS"), ("Olaydan sonra fiyat", "OLAY")],
    "OLAY": [("Çeyrek sonuçları", "{s} ERN"), ("Bildirimleri", "{s} KAP"), ("Hangi aylar iyi geçmiş", "{s} SEAG"), ("Geçmişte sına", "{s} BTST"), ("Yaklaşan olaylar", "CACS"), ("Bilanço açıklayanlar", "ERN"), ("Faktörleri sına", "FKT"), ("Kuralını sına", "BTST")],
    "EQBT": [("Ölçütünü değiştir", "EQS{m}"), ("Listeyi dondur, izle", "DON"), ("Faktörleri sına", "FKT"), ("Tarama alarmı kur", "ALRT f=tarama"), ("Karneye göre sırala", "SKOR{m}")],
    "DON": [("Yeni liste tara", "EQS{m}"), ("Geçmişte sına", "EQBT"), ("Karneye göre sırala", "SKOR{m}"), ("İzleme listen", "MON"), ("Faktörleri sına", "FKT")],
    # piyasa
    "TOP": [("Bugün ne oldu", "GUN"), ("Endeksi kim taşıdı", "{x} IMOV"), ("Hareketliler", "MOST{m}"), ("Yaklaşan veriler", "ECO"), ("Dünya ne yapıyor", "BORS"), ("Haritada gör", "IMAP{m}")],
    "GUN": [("Endeksi kim taşıdı", "{x} IMOV"), ("Hareketliler", "MOST{m}"), ("Bildirimlerin tamamı", "KAP"), ("Dünya ne yapıyor", "BORS"), ("Yaklaşan veriler", "ECO")],
    "MOST": [("Haritada gör", "IMAP{m}"), ("Teknik sinyal verenler", "SINY{m}"), ("Kendi ölçütünle tara", "EQS{m}"), ("Bugün ne oldu", "GUN"), ("Sektörlere bak", "SEKT{m}")],
    "IMAP": [("Endeksi kim taşıdı", "{x} IMOV"), ("Hareketliler", "MOST{m}"), ("Kim güçleniyor", "RRG{m}"), ("Yükseliş genele yayılmış mı", "BRD{m}"), ("Sektörlere bak", "SEKT{m}")],
    "IMOV": [("Haberine bak", "{s} N"), ("Endeksin grafiği", "{s} GP"), ("Üyelerini haritada gör", "IMAP {c}"), ("Yükseliş genele yayılmış mı", "BRD{m}"), ("Hareketliler", "MOST{m}")],
    "BIST": [("Kim güçleniyor", "RRG"), ("Sektöre gir", "SEKT"), ("Haritada gör", "IMAP"), ("Endeksi kim taşıdı", "{x} IMOV")],
    "SEKT": [("Kim güçleniyor", "RRG{m}"), ("Karneye göre sırala", "SKOR{m}"), ("Kendi ölçütünle tara", "EQS{m}"), ("Haritada gör", "IMAP{m}")],
    "BRD": [("Kim güçleniyor", "RRG{m}"), ("Hareketliler", "MOST{m}"), ("Haritada gör", "IMAP{m}"), ("Endeksi kim taşıdı", "{x} IMOV")],
    "RRG": [("Sektöre gir", "SEKT{m}"), ("Kendi ölçütünle tara", "EQS{m}"), ("Yükseliş genele yayılmış mı", "BRD{m}"), ("Haritada gör", "IMAP{m}")],
    "SINY": [("Kuralını sına", "BTST"), ("Kendi ölçütünle tara", "EQS{m}"), ("Hareketliler", "MOST{m}"), ("Tarama alarmı kur", "ALRT f=tarama")],
    "EQS": [("Geçmişte sına", "EQBT{m}"), ("Listeyi dondur, izle", "DON"), ("Karneye göre sırala", "SKOR{m}"), ("Tarama alarmı kur", "ALRT f=tarama"), ("Faktörleri sına", "FKT"), ("Alan adları", "FLDS"), ("Haritada gör", "IMAP{m}")],
    "CACS": [("Temettü verenler", "DVD"), ("Bedelsizden sonra fiyat", "OLAY t=bedelsiz"), ("Halka arzlar", "HARZ"), ("Bildirimler", "KAP")],
    "HARZ": [("Halka arzdan sonra fiyat", "OLAY t=halkaarz"), ("Hak kullanım takvimi", "CACS"), ("Tavan ve taban yapanlar", "TAVAN"), ("Bildirimler", "KAP")],
    # dünya
    "BORS": [("Endeksleri kıyasla", "WEI"), ("Dünya haritası", "IMAP m=W"), ("Dünyada tara", "EQS DÜNYA"), ("Ülke ekonomileri", "WECO"), ("Kurlar ne yapıyor", "FX")],
    "MKT": [("Hareketliler", "MOST{m}"), ("Haritada gör", "IMAP{m}"), ("Kendi ölçütünle tara", "EQS{m}"), ("Kim güçleniyor", "RRG{m}"), ("Öteki borsalar", "BORS")],
    "WEI": [("Borsaların içine gir", "BORS"), ("Faizler ne yapıyor", "WB"), ("Kurlar ne yapıyor", "FX"), ("Yaklaşan veriler", "ECO")],
    "FX": [("Kim ne bekliyor", "ECFC"), ("Vadelisinde ne kadar", "{s} VIOP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Alarm kur", "{s} ALRT"), ("Vadelisinde ne kadar", "VIOP"), ("Enflasyonu yendi mi", "REEL"), ("Faizler ne yapıyor", "WB")],
    "EMT": [("Fonlar hangi tarafta", "{s} COT"), ("Grafikte gör", "{s} GP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Alarm kur", "{s} ALRT"), ("Fonlar hangi tarafta", "COT"), ("Enflasyonu yendi mi", "REEL"), ("Emtia fonları", "ETFS"), ("Kurlar ne yapıyor", "FX")],
    "KRP": [("Grafikte gör", "{s} GP"), ("Nelerle birlikte oynuyor", "{s} CORR"), ("Geçmişte sına", "{s} BTST"), ("Alarm kur", "{s} ALRT"), ("Öteki yatırımlarla kıyasla", "COMP"), ("Birlikte mi oynuyorlar", "CORR"), ("Dünya endeksleri", "WEI")],
    "ETFS": [("Benzer fonlarla kıyasla", "{s} COMP"), ("Dağıttığı temettü", "{s} DVD"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Getirileri kıyasla", "COMP"), ("Endeksler ne yapıyor", "WEI"), ("Türkiye fonları", "FON"), ("Enflasyonu yendi mi", "REEL")],
    "COT": [("Grafikte gör", "{s} GP"), ("Geçmişte sına", "{s} BTST"), ("Haberine bak", "{s} N"), ("Alarm kur", "{s} ALRT"), ("Emtia fiyatları", "EMT"), ("Kurlar ne yapıyor", "FX"), ("Dünya endeksleri", "WEI"), ("Yaklaşan veriler", "ECO")],
    "WB": [("Merkez bankası ne yapacak", "WIRP"), ("Getiri eğrisini aç", "GC"), ("Ülke ekonomileri", "WECO"), ("Kurlar ne yapıyor", "FX"), ("Faiz kararları ne zaman", "ECO")],
    "GC": [("Merkez bankası ne yapacak", "WIRP"), ("Öteki ülkelerle kıyasla", "WB"), ("Faiz kararları ne zaman", "ECO"), ("Kim ne bekliyor", "ECFC"), ("Tahvillere bak", "BOND")],
    # makro
    "MAC": [("Başka serilerle çiz", "SERI {c}"), ("Yatırımlarla kıyasla", "{s} COMP"), ("Grafikte gör", "{s} GP"), ("Kim ne bekliyor", "ECFC"), ("Yeni veriler ne zaman", "ECO"), ("Öteki ülkelerle kıyasla", "WECO"), ("Paran eridi mi", "REEL")],
    "ECO": [("Merkez bankası ne yapacak", "WIRP"), ("Ne olursa ne olur", "NEOLUR"), ("Kim ne bekliyor", "ECFC"), ("Türkiye'nin son verileri", "MAC"), ("Faizler ne yapıyor", "WB"), ("Haberlere bak", "N")],
    "WIRP": [("Faiz kararları ne zaman", "ECO"), ("Ne olursa ne olur", "NEOLUR"), ("Getiri eğrisini aç", "GC"), ("Faizler ne yapıyor", "WB"), ("Kurlar ne yapıyor", "FX")],
    "NABIZ": [("Yaklaşan veriler", "ECO"), ("Kim ne bekliyor", "ECFC"), ("Ne olursa ne olur", "NEOLUR"), ("Öteki ülkelerle kıyasla", "WECO")],
    "ECFC": [("Ne olursa ne olur", "NEOLUR"), ("Vadeli kur ne diyor", "VIOP"), ("Tahviller ne fiyatlıyor", "BOND"), ("Yaklaşan veriler", "ECO"), ("Türkiye'nin son verileri", "MAC")],
    "ECST": [("Öteki ülkelerle kıyasla", "WECO"), ("Faizine bak", "WB"), ("Borsasına bak", "BORS"), ("Yaklaşan veriler", "ECO")],
    "WECO": [("Tek ülkeye in", "ECST"), ("Faizlerini kıyasla", "WB"), ("Borsalarını kıyasla", "BORS"), ("Yaklaşan veriler", "ECO")],
    "SERI": [("Başka seri ara", "EVDS"), ("Birlikte mi oynuyorlar", "CORR"), ("Türkiye'nin son verileri", "MAC"), ("Ülkeleri kıyasla", "WECO")],
    "EVDS": [("Seriyi çiz", "SERI"), ("Türkiye'nin son verileri", "MAC"), ("Yaklaşan veriler", "ECO"), ("Kim ne bekliyor", "ECFC")],
    # tahvil, vadeli, fon
    "BOND": [("Getirisini hesapla", "{s} YAS"), ("Getiri eğrisindeki yeri", "{s} GC"), ("Portföye ekle", "{s} ISL"), ("Getirisini hesapla", "YAS"), ("Getiri eğrisini aç", "GC"), ("Enflasyonu yeniyor mu", "REEL"), ("Dolar tahvillerine bak", "EUB")],
    "EUB": [("Getirisini hesapla", "{s} YAS"), ("Getiri eğrisindeki yeri", "{s} GC"), ("Portföye ekle", "{s} ISL"), ("Getirisini hesapla", "YAS"), ("Getiri eğrisini aç", "GC"), ("Dünya faizleri", "WB"), ("Kurlar ne yapıyor", "FX")],
    "YAS": [("Getiri eğrisindeki yeri", "{s} GC"), ("Portföye ekle", "{s} ISL"), ("TL tahvil seç", "BOND"), ("Dolar tahvili seç", "EUB"), ("Getiri eğrisini aç", "GC"), ("Enflasyonu yeniyor mu", "REEL")],
    "VIOP": [("Opsiyonuna bak", "{s} OMON"), ("Ne kadar oynak", "{s} HVT"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Opsiyonlara bak", "OMON"), ("Kurlar ne yapıyor", "FX"), ("Kim ne bekliyor", "ECFC"), ("Yabancı vadeliler", "COT")],
    "OMON": [("Ne kadar oynak", "{s} HVT"), ("Vadelisine bak", "{s} VIOP"), ("Kötü günde ne olur", "{s} STRS"), ("Alarm kur", "{s} ALRT"), ("Vadeli piyasa", "VIOP"), ("Endeksi kim taşıdı", "{x} IMOV"), ("Yabancı vadeliler", "COT")],
    "FON": [("Benzer fonlarla kıyasla", "{s} COMP"), ("Enflasyonu yendi mi", "{s} REEL"), ("Kötü günde ne olur", "{s} STRS"), ("Portföye ekle", "{s} ISL"), ("Getirileri kıyasla", "COMP"), ("Enflasyonu yendi mi", "REEL"), ("Dünya fonları", "ETFS"), ("Birikim hesabı yap", "MC")],
    # kişisel
    "PORT": [("Kötü günde ne olur", "STRS"), ("Dağılımını iyileştir", "OPT"), ("Önündeki yıl nasıl olabilir", "MC"), ("İşlem ekle", "ISL"), ("Alarm kur", "ALRT")],
    "SABAH": [("Portföyüne geç", "PORT"), ("Bugün ne oldu", "GUN"), ("Hareketliler", "MOST"), ("Alarmların", "ALRT"), ("Yaklaşan veriler", "ECO")],
    "ISL": [("Portföyüne dön", "PORT"), ("Alarm kur", "{s} ALRT"), ("Notunu yaz", "{s} NOT"), ("Kötü günde ne olur", "STRS"), ("Dağılımını iyileştir", "OPT"), ("Notunu yaz", "NOT")],
    "MON": [("Alarm kur", "ALRT"), ("Getirileri kıyasla", "COMP"), ("Kendi ölçütünle tara", "EQS"), ("Portföyüne geç", "PORT")],
    "ALRT": [("Destek ve direnç", "{s} TA"), ("Grafikte gör", "{s} GP"), ("Haberine bak", "{s} N"), ("Notunu yaz", "{s} NOT"), ("İzleme listen", "MON"), ("Portföyüne geç", "PORT"), ("Yaklaşan veriler", "ECO"), ("Kendi ölçütünle tara", "EQS")],
    "NOT": [("Özetine dön", "{s} DES"), ("Alarm kur", "{s} ALRT"), ("Portföye ekle", "{s} ISL"), ("Portföyüne geç", "PORT"), ("İzleme listen", "MON"), ("Alarmların", "ALRT")],
    # program
    "YENI": [("Piyasaya dön", "TOP"), ("Portföyünü kur", "PORT"), ("Kendi ölçütünle tara", "EQS"), ("Kişiselleştir", "AYAR")],
    "HELP": [("Piyasaya dön", "TOP"), ("Dünya borsaları", "BORS"), ("Kendi ölçütünle tara", "EQS"), ("Portföyünü kur", "PORT"), ("Kişiselleştir", "AYAR")],
    "AYAR": [("Ana ekrana dön", "TOP"), ("Her şey yolunda mı", "DURUM"), ("Nasıl kullanılır", "HELP")],
    "DURUM": [("Kaynakların ayrıntısı", "SRC"), ("Kaynak aç, kapat", "AYAR veri kaynakları"), ("Sorun giderme", "HELP sorunlar"), ("Piyasaya dön", "TOP")],
    "SRC": [("Her şey yolunda mı", "DURUM"), ("Kaynak aç, kapat", "AYAR veri kaynakları"), ("Sorun giderme", "HELP sorunlar"), ("Piyasaya dön", "TOP")],
    "FLDS": [("Taramada kullan", "EQS"), ("Alarmda kullan", "ALRT f=kosul"), ("Dışarı aktar", "API"), ("Nasıl kullanılır", "HELP")],
    "API": [("Alan adları", "FLDS"), ("Kaynakların ayrıntısı", "SRC"), ("Nasıl kullanılır", "HELP")],
}
YEREL = frozenset("GUN BIST TAVAN ACS YAB LIKI KAP ICR HARZ CACS ANR ORT FKT OLAY".split())          # yalnız Borsa İstanbul'u gösterenler: başka borsaya bakılırken önerilmez
TURKIYE = frozenset("MAC EVDS NABIZ VIOP OMON BOND FON".split())          # Türkiye'nin verisi: yabancı hisseden sonra önerilmez, yabancı borsaya bakanın satırında sona geçer


# --- çalışır mı -------------------------------------------------------------------------------------------------------------
def _sirket(r: dict) -> bool:
    return r.get("grp") not in inst.FUNDS


def _uyeli(r: dict) -> bool:
    """Üye listesi elde olan endeks. Dünya endekslerinin listesi ilk yüklemeyle iner; gelene kadar çıkmaz yola çağrılmaz."""
    return bool(mdb.val("SELECT 1 FROM members WHERE idx=? AND d1 IS NULL LIMIT 1", r["code"])) if r["kind"] == "IDX" else any(x.w == r["sym"] for x in uyelik.indexes())


def _son() -> int:
    return (opt.days() or [0])[-1]


def _vadeli(r: dict) -> bool:
    u, d = opt.und_of(r["sym"]), _son()
    return r["kind"] in ("FUT", "OPT") or not d or bool(u and opt.futs(u, d, True))


def _opsiyon(r: dict) -> bool:
    d = _son()
    u = (opt.contract(r["code"]) or {}).get("und") if r["kind"] in ("FUT", "OPT") else opt.und_of(r["sym"])
    return not d or bool(u) and opt.OPT_OF.get(u, u) in opt.option_unds(d)


def _cot(r: dict) -> bool:
    from .dunya import COT_SEM, URUN
    return r["code"] in COT_SEM or any(r["code"] == x[3] for x in URUN.values())


def _gun_ici(r: dict) -> bool:
    return r["kind"] in ("EQ", "IDX", *inst.FOREIGN) or bars.source(r)[:1] not in ("", "=")


def _tutulur(r: dict) -> bool:
    """Riski geçmiş fiyatından ölçülebilen: çapraz kur, opsiyon ve tahvil değil."""
    if r["kind"] in ("OPT", "BOND"):
        return False
    if r["kind"] == "FUT":
        from ..model import pf
        return pf.contract(r["code"]) is not None and not r["code"].startswith("F_TR")
    return r["kind"] != "FX" or r["ccy"] == "TRY" and r["code"] != "SEPET"


def _tefas(r: dict) -> bool:
    from ..model import fund
    return r["kind"] == "FON" or any(x.get("etf") == r["code"] for x in ((fund.board() or {}).get("f") or {}).values())


def _gecmis(n: int) -> Callable[[dict], bool]:
    """En az n günlük fiyat. Geçmişi istek üzerine inen türde hiç inmemişse çalışır sayılır."""
    def f(r: dict) -> bool:
        if r["kind"] == "FUT":
            return len(mdb.col("SELECT 1 FROM viop WHERE code=? LIMIT ?", r["code"], n)) >= n
        k = len(mdb.col("SELECT 1 FROM bars WHERE inst=? LIMIT ?", r["id"], n))
        return k >= n or r["kind"] not in ("EQ", "IDX", "ETF", "BOND", "EUB") and (not k or bars.coming(r))
    return f


def _ikisi(*fs: Callable[[dict], bool]) -> Callable[[dict], bool]:
    return lambda r: all(f(r) for f in fs)


UYGUN: Dict[str, Callable[[dict], bool]] = {
    "FA": _sirket, "RV": _sirket, "DCF": _sirket, "SKOR": _sirket, "ERN": _sirket, "SEKT": _sirket,
    "FON": _tefas, "IMOV": _uyeli, "VIOP": _vadeli, "OMON": _opsiyon, "COT": _cot, "GIP": _gun_ici,
    "STRS": _tutulur, "MC": _tutulur, "GP": lambda r: r["kind"] not in ("BOND", "EUB") or _gecmis(2)(r),
    "NEDEN": _sirket, "KAP": lambda r: r["kind"] in ("EQ", "US") and _sirket(r),
    "ACS": lambda r: bool(mdb.val("SELECT 1 FROM bist WHERE inst=? AND ss_val>0 LIMIT 1", r["id"])) if r["kind"] == "EQ" else _sirket(r) and getattr(borsa.of(r), "id", "") in ("US", "FR", "SE", "NO"),
    "YAB": lambda r: bool(mdb.val("SELECT 1 FROM yab WHERE code=? LIMIT 1", r["code"])),
    "FKT": lambda r: _sirket(r) and (r["kind"] != "EQ" or bool(mdb.val("SELECT 1 FROM members WHERE idx='XU100' AND code=? AND d1 IS NULL", r["code"]))),
    "REEL": lambda r: r["ccy"] != "USc", "SPRD": _ikisi(lambda r: r["kind"] != "RT", _gecmis(250)),
    "TA": _gecmis(30), "HVT": _gecmis(60), "BETA": _gecmis(31), "SEAG": _gecmis(25), "BTST": _gecmis(60), "CORR": _gecmis(21), "COMP": _gecmis(3),
}
# Kaydında `only` olmayan ekranın kapsamı: neden o sembolde açılmadığı ve yerine ne açılabileceği
KAPSAM = {
    "FON": ("Bu ekranda Türkiye'deki yatırım fonları var (TEFAS).", "COMP REEL"),
    "ETFS": ("Bu ekranda borsada işlem gören dünya fonları var.", "COMP REEL"),
    "OMON": ("Bu ekrandaki opsiyonlar Borsa İstanbul'un vadeli piyasasındandır (VİOP); başka borsaların opsiyon verisi terminalde yok.", "HVT STRS"),
    "VIOP": ("Bu ekrandaki sözleşmeler Borsa İstanbul'un vadeli piyasasındandır (VİOP); başka borsaların vadelileri terminalde yok.", "HVT STRS"),
}
METIN = ("FON", "ETFS")          # bunlarda sembolün yerine aranan söz de yazılır (ETFS altın): ancak tam yazılmış sembol (US:AAPL) geri çevrilir
ENDEKS = ("XU030", "XU050", "XU100", "XU500", "XYLDZ")          # `uni` ekranlarının sembol değil evren olarak okuduğu endeksler: XU030 YAB
EVREN = ("SEKT", "SKOR", "ERN", "DVD")                             # dünya endeksini de evren olarak okuyan ekranlar: SPX SKOR


def evren(f: Fn, r: dict) -> bool:
    """Ekran bu endeksi sembol değil evren olarak okur: XU030 YAB, SPX SKOR"""
    return f.uni and r["code"] in ENDEKS if r["kind"] == "IDX" else r["kind"] == "W" and f.code in EVREN and uyelik.named(r["code"]) is not None


def calisir(f: Optional[Fn], r: Optional[dict]) -> bool:
    """Ekran bu sembolde bir şey gösterir mi? Sekmeler, menü, komut önerileri ve alt çubuk bunu sorar."""
    if not f or not r:
        return False
    if r["kind"] == "X":
        return f.expr_ok
    u = f.uygun or UYGUN.get(f.code)
    if r["kind"] not in (f.kinds or f.opt or ()):
        return False
    try:
        return not u or u(r) is not False
    except Exception as e:          # denetim ekranı gizlemesin
        log.warning("%s için %s denetlenemedi: %s", r.get("sym"), f.code, e)
        return True


_yok: Dict[str, Tuple[float, tuple]] = {}


def yok(r: dict) -> tuple:
    """Türü uyduğu halde bu sembolde çalışmayan ekranlar. Beş dakika bellekte kalır."""
    k = f"{mdb.path}|{r['sym']}"
    v = _yok.get(k)
    if not v or time.time() - v[0] > 300:
        if len(_yok) > 400:
            _yok.clear()
        v = _yok[k] = (time.time(), tuple(f.code for f in REG.values() if r["kind"] in (f.kinds or f.opt or ()) and not calisir(f, r)))
    return v[1]


def _olur(kod: str, r: Optional[dict]) -> bool:
    f = REG.get(kod)
    return bool(f and r) and (calisir(f, r) if r["kind"] == "X" else r["kind"] in (f.kinds or f.opt or ()) and kod not in yok(r))


# --- yanıta eklenen ---------------------------------------------------------------------------------------------------------
def aile(r: dict) -> str:
    return "fon" if r.get("grp") in inst.FUNDS else AILE.get(r["kind"], "oran")


def _ad(s: str) -> str:
    """Sekme ve adım adlarının kendi karşılığı vardır (sözlükte "Bilanço@YOL"): tabloda "Balance sheet" olan söz sekmede "Earnings"tir."""
    d = dil.yukle(dil.secili())
    return dil.Ham(d.ekran("YOL").metin(s)) if d else s


def _borsa() -> str:
    """Borsa seçilmeyen ekranda bakılan borsa: ekranların kendi açılışındaki."""
    return settings.get("pazar") or "TR"


def _yer(kod: str, m: str) -> str:
    """Komutta borsa: “ m=US”; ölçüt yazılan tarayıcıda ülkenin adı. Ekran zaten o borsayla açılacaksa boş."""
    from ._komut import YERLI
    if m in ("", _borsa()) or kod not in YERLI or m == "W" and kod in ("TOP", "MKT", "SINY"):
        return ""
    return f" m={m}" if kod != "EQS" else " DÜNYA" if m == "W" else " " + tr.upper(borsa.need(m).country)


def _yerel(kod: str) -> bool:
    """Yalnız Borsa İstanbul'u gösteriyor mu; öteki borsalara açılan ekran kaydından anlaşılır."""
    from ._komut import YERLI
    return kod in YEREL and kod not in YERLI and "US" not in (REG[kod].opt or ())


def _bist(kod: str, m: str) -> bool:
    """Borsa İstanbul'a mı bakılıyor?"""
    return (m or _borsa()) == "TR" or not m and _yerel(kod)


def _satir(ad: str, kalip: str, r: Optional[dict], m: str, bist: bool) -> Optional[dict]:
    kod = next((k for k in (x.partition("{")[0] for x in kalip.split()) if k in REG), "")
    if not kod or "{s}" not in kalip and not bist and (_yerel(kod) or r and kod in TURKIYE):
        return None
    if "{s}" in kalip and not _olur(kod, r) or "{c}" in kalip and not (r and (r["kind"] == "MAC" or _uyeli(r))):
        return None
    x = kalip.replace("{m}", _yer(kod, m))
    if "{x}" in x:
        b = borsa.need(m or _borsa()) if m != "W" else None
        e = inst.get("IDX:XU100" if b and b.id == "TR" else b.idx if b and b.idx else "")
        if not e or not _olur(kod, e):
            return None
        x = x.replace("{x}", e["sym"])
    return {"code": kod, "label": _ad(ad), "cmd": x.replace("{s}", r["sym"] if r else "").replace("{c}", r["code"] if r else "").strip()}


def adimlar(kod: str, r: Optional[dict], m: str = "", n: int = EN_COK) -> List[dict]:
    """Bu ekrandan sonra bakılacaklar. Aynı ekran iki kez önerilmez, bulunduğun ekran hiç önerilmez."""
    out: Dict[str, dict] = {}
    bist = _bist(kod, m)
    ks = (SIRA.get(f"{kod}/{aile(r)}") if r else None) or SIRA.get(kod, [])
    for ad, kalip in ks + ([q for q in SIRA.get("DES/" + aile(r), SIRA["DES"]) if "{s}" in q[1]] if r else []):          # o sembolde hiçbiri çalışmıyorsa özetin adımları
        x = _satir(ad, kalip, r, m, bist)
        if x and x["code"] not in out and x["code"] != kod:
            out[x["code"]] = x
            if len(out) == n:
                break
    return list(out.values())


def konu(kod: str, bist: bool = True) -> str:
    """Sembolsüz ekranın bulunduğu satır. "olay" satırı Borsa İstanbul'undur: haberler başka borsada dünyanın satırında durur."""
    ks = [k for k in KONU if any(c == kod for c, _ in SEKME[k])] or [GRUP[REG[kod].grp]] * (kod in REG and REG[kod].grp in GRUP)
    return next((k for k in ks if bist or k != "olay"), ks[0] if ks else "")


def sekmeler(kod: str, r: Optional[dict], m: str = "", baslik: str = "") -> List[dict]:
    """Ekranın üstündeki satır. Bulunduğun ekran sekmelerden biri değilse sonuna eklenir: nerede olduğun hep görünür."""
    if r:
        out = [{"code": c, "label": _ad(a), "cmd": f"{r['sym']} {c}"} for c, a in SEKME[aile(r)] if _olur(c, r)]
        ek = f"{r['sym']} {kod}"
    else:
        bist = _bist(kod, m)
        out = [{"code": c, "label": _ad(a), "cmd": c + _yer(c, m)} for c, a in SEKME.get(konu(kod, bist), ()) if c in REG and not REG[c].kinds and (bist or not _yerel(c))]
        if not bist:
            out.sort(key=lambda x: x["code"] in TURKIYE)
        ek = kod + _yer(kod, m)
    if not out:
        return []
    if not any(x["code"] == kod for x in out):
        out.append({"code": kod, "label": baslik or REG[kod].title, "cmd": ek})
    return [dict(x, on=1) if x["code"] == kod else x for x in out]


def one_cikan(ss: List[dict], r: Optional[dict]) -> List[str]:
    """Menünün başındaki on iki ekran."""
    if not r:
        return [c for c in ONDE0 if c in REG][:12]
    return [c for c in dict.fromkeys([x["code"] for x in ss] + ONDE) if _olur(c, r)][:12]


def yol(c: Any) -> Optional[dict]:
    """Yanıttaki yol: sekme satırı, menüde gizlenecekler. c: ekranın Ctx'i."""
    r = c.r or c.odd
    if not r and c.fn.kinds:          # tanınmayan sembol: gidilecek yer belli değil, seçenekleri hata kutusu gösterir
        return None
    kod = c.fn.code
    m = next((str(x["value"]) for x in c.controls if x["id"] == "m" and kod != "ETFS"), "")          # ETFS'teki "m" borsa değil fon pazarıdır
    m = m if m == "W" or borsa.get(m) else ""
    b = borsa.of(r) or borsa.of_index(r) if r else None
    m = (b.id if b else "") if r else m
    ss = sekmeler(kod, r, m, "" if c.odd else c.fn.title)
    if c.odd:
        ss = [x for x in ss if x["code"] != kod]
    return {"sekme": ss, "ilk": one_cikan(ss, r), "yok": list(yok(r)) if r and r["kind"] != "X" else []}


def secenek(kod: str, r: dict, n: int = 2) -> List[dict]:
    """Ekran bu sembolde açılamayınca yerine önerilenler: kapsam notundaki ekranlar, yoksa sıradaki adımlar, o da yoksa ilk sekmeler."""
    f = REG[kod]
    alt = (f.only or KAPSAM.get(kod) or ("", ""))[1].split()
    ad = {c: a for k in (aile(r),) for c, a in SEKME[k]}
    out = [{"code": c, "label": _ad(ad.get(c) or REG[c].title), "cmd": f"{r['sym']} {c}"} for c in alt if _olur(c, r)]
    out += [x for x in adimlar(kod, r, n=8) if x["cmd"].startswith(r["sym"])] + sekmeler(kod, r)
    return list({x["code"]: x for x in out if x["code"] != kod}.values())[:n]

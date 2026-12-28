"""Mali tablo şablonları: kaynağın kalem kodları → okunur satırlar ve bütün şirketlerde ortak anahtarlar.

Satır: (ifade, ad, düzey, biçim). Biçim: '' olağan, 'b' ara toplam, '%' oran satırı (pay/payda).
"""
from __future__ import annotations

from typing import Callable, Dict, Iterable, Tuple

from ..core import tr

NAMES = {"XI_29": "Sanayi ve hizmet", "UFRS": "Banka", "UFRS_K": "Sigorta", "XI_29K": "Kiralama ve faktoring"}

# Kaynakta UFRS konsolide olmayan, UFRS_K konsolide tablodur; kalemlerin anlamı ise kurumun türüne göre değişir. Buradaki
# kalıp adı (UFRS = banka, UFRS_K = sigorta) kaynağın verdiği kalem adlarından bulunur. Bankada konsolide olmayan, sigortada
# varsa konsolide tablo kullanılır.
ASK = {"UFRS": ("UFRS", "UFRS_K"), "UFRS_K": ("UFRS_K", "UFRS")}

# Katılım bankasının kalemleri bankanınkilerle aynı, kodları farklıdır.
KATILIM = {
    "1A": "1A", "1AA": "1AA", "1AB": "1AC", "1ABA": "1AD", "1ABB": "1AE", "1ABF": "1AF", "1ABG": "1AFA", "1ABJ": "1AFD", "1ABK": "1AFE", "1ABL": "1AH", "1ABM": "1AI", "1ABS": "1AJ", "1AC": "1AK", "1ACE": "1AL", "1ACJ": "1AM",
    "1ACN": "1AN", "1ACO": "1AO", "1ACS": "1AP", "1ACT": "1AR", "1ACY": "1AS", "1ADB": "1AT", "1Z": "1Z",
    "2A": "2A", "2AAB": "2B", "2AAC": "2C", "2AAD": "2D", "2AAE": "2E", "2AAF": "2G", "2AAG": "2H", "2AAH": "2J", "2AAM": "2K", "2AAR": "2L", "2AAS": "2LA", "2ABA": "2LC", "2ABC": "2LE", "2ABD": "2M", "2ABG": "2N", "2ABJ": "2NBA",
    "2O": "2O", "2NA": "2OA", "2NAA": "2OB", "2NAB": "2OC", "2NAL": "2OM", "2NAM": "2ON", "2NAO": "2OP", "2NAP": "2OR", "2NAR": "2OT", "2NAS": "2OU", "2NAT": "2OV", "2Z": "2Z",
    "3A": "3A", "3AA": "3AA", "3AAA": "3AB", "3AAB": "3AC", "3AAC": "3AD", "3AAD": "3AE", "3AAI": "3AK", "3AAJ": "3AL", "3AAK": "3B", "3AAL": "3BA", "3AAM": "3BB", "3AAN": "3BC", "3AAO": "3BD", "3AAP": "3BE", "3AAR": "3C",
    "3AAS": "3CA", "3ABB": "3CB", "3ABC": "3CC", "3ABD": "3CCA", "3ABE": "3CCB", "3ABF": "3CCC", "3ABG": "3CD", "3ABH": "3CE", "3ABI": "3CF", "3ABJ": "3CG", "3ABK": "3CH", "3ABL": "3CI", "3ABM": "3CJ", "3ABN": "3CK", "3ABO": "3CL",
    "3ABP": "3CM", "3ABT": "3CN", "3Z": "3Z", "3ZA": "3ZA", "3ZAA": "3ZB", "3ZAB": "3ZC"}


def shape(group: str, items: Iterable[tuple]) -> Tuple[str, Callable[[Dict[str, float]], Dict[str, float]]]:
    """Gelen tablonun kalıbı ve kalemlerini o kalıbın kodlarına çeviren işlev. items: (kod, türkçe ad, …)"""
    same = lambda v: v
    if group not in ASK:
        return group, same
    nm = {x[0]: tr.fold(x[1]) for x in items}
    if "teknik" in nm.get("3A", ""):
        if "azinlik" in nm.get("3ZA", ""):
            return "UFRS_K", same
        return "UFRS_K", lambda v: {k: x for k, x in v.items() if k not in ("3ZA", "3ZB", "3ZC", "3ZD")}      # konsolide olmayanda bunlar azınlık payı değil, vergi öncesi kâr ve vergidir
    if "kar pay" in nm.get("3A", ""):
        return "UFRS", lambda v: {KATILIM[k]: x for k, x in v.items() if k in KATILIM}
    return "UFRS", same

# Ortak anahtarlar. Akım (gelir, nakit) ve stok (bilanço) ayrıdır.
FLOW = {
    "XI_29": dict(rev="3C", cogs="3CA", gross="3D", mkt="3DA", gna="3DB", rnd="3DC", opex="3DA+3DB+3DC", ebit="3D+3DA+3DB+3DC", ebitda="3D+3DA+3DB+3DC+4B", dep="4B", oth="3DD+3DE", op="3DF",
                  inv="3HA+3HAA", assoc="3HAC", fin_inc="3HB", fin_exp="3HC", pretax="3I", tax="3IA", net_all="3L", minority="3LB", net="3Z", cfo="4C", capex="4CAI", fcf="4C+4CAI", cfi="4CAK", cff="4CBE",
                  divp="4CBB", wc="4CAF", issue="4CBC", debt_ch="4CBA", dom="4BC", exp="4BD"),
    "UFRS": dict(rev="3CE", int_inc="3A", int_exp="3B", nii="3C", fee="3CA", trading="3CC", divi="3CB", oth="3CD", prov="3CF", opex="3CG", ebit="3CH", assoc="3CJ", pretax="3CL", tax="3CM", net="3ZA", net_all="3Z"),
    "UFRS_K": dict(rev="3A+3D+3FA", prem="3AA+3DAA", claims="3BA+3EA", opex="3BD+3EBC+3FJC", prem_nl="3AA", claims_nl="3BA", opex_nl="3BD", tech="3K", inv="3L", inv_exp="3M", net="3Z", net_all="3Z+3ZA"),
    "XI_29K": dict(rev="A3A", fin_exp="A3AE", prov="A3AF", opex="A3AG", ebit="A3AH", pretax="A3AK", tax="A3AL", net="3Z", net_all="3Z"),
}
STOCK = {
    "XI_29": dict(cash="1AA", st_inv="1AB", rec="1AC", stock="1AF", cur_a="1A", noncur_a="1AK", ppe="1BG", rou="1BFAA", intang="1BH", gw="1BGA", invprop="1BF", assoc_bs="1BD", lt_inv="1BC", tot_a="1BL",
                  st_debt="2AA+2AAG", pay="2AAGAA", cur_l="2A", lt_debt="2BA+2BB", lt_l="2B", tot_l="2A+2B", debt="2AA+2AAG+2BA+2BB", netdebt="2AA+2AAG+2BA+2BB-1AA-1AB", eq="2O", eq_all="2N", min_bs="2ODA",
                  cap="2OA", retained="2OCE", fxpos="4BE"),
    "UFRS": dict(cash="1A", loans="1AF", npl="1AFD", sec="1AA+1AE+1AH", tot_a="1Z", deposits="2A", borrow="2C+2D+2E", eq="2O", eq_all="2O", cap="2OA", tot_l="1Z-2O"),
    "UFRS_K": dict(cash="1A", sec="1B", tot_a="1Z", reserves="2E", eq="2O", eq_all="2O", cap="2MEA", tot_l="1Z-2O"),
    "XI_29K": dict(cash="1A+A1AB", loans="A1AE+A1AF+A1AG", npl="A1AH", tot_a="A1AK", eq="2O", eq_all="2N", cap="2OA", tot_l="A1AK-2N"),
}

INCOME = {
    "XI_29": [("3C", "Satış gelirleri", 0, "b"), ("3CA", "Satışların maliyeti", 1, ""), ("3CAF", "Finans sektörü faaliyetleri brüt kârı", 1, ""), ("3D", "Brüt kâr", 0, "b"), ("3D/3C", "Brüt marj", 1, "%"),
              ("3DA", "Pazarlama, satış, dağıtım", 1, ""), ("3DB", "Genel yönetim", 1, ""), ("3DC", "Araştırma ve geliştirme", 1, ""), ("3D+3DA+3DB+3DC", "Esas faaliyet kârı (FVÖK)", 0, "b"),
              ("4B", "Amortisman ve itfa", 1, ""), ("3D+3DA+3DB+3DC+4B", "FAVÖK", 0, "b"), ("3D+3DA+3DB+3DC+4B/3C", "FAVÖK marjı", 1, "%"), ("3DD", "Diğer faaliyet gelirleri", 1, ""),
              ("3DE", "Diğer faaliyet giderleri", 1, ""), ("3DF", "Faaliyet kârı", 0, "b"), ("3HA", "Yatırım faaliyeti gelirleri", 1, ""), ("3HAA", "Yatırım faaliyeti giderleri", 1, ""),
              ("3HAC", "İştiraklerin kâr payı", 1, ""), ("3HACA", "Finansman öncesi kâr", 0, "b"), ("3HB", "Finansman gelirleri", 1, ""), ("3HC", "Finansman giderleri (net parasal pozisyon dahil)", 1, ""),
              ("3I", "Vergi öncesi kâr", 0, "b"), ("3IA", "Vergi", 1, ""), ("3KA", "Durdurulan faaliyetler", 1, ""), ("3L", "Dönem kârı", 0, "b"), ("3LB", "Azınlık payı", 1, ""),
              ("3Z", "Ana ortaklık net kârı", 0, "b"), ("3Z/3C", "Net kâr marjı", 1, "%"), ("4BC", "Yurt içi satışlar", 1, ""), ("4BD", "Yurt dışı satışlar", 1, "")],
    "UFRS": [("3A", "Faiz gelirleri", 0, "b"), ("3AA", "Kredilerden", 1, ""), ("3AE", "Menkul kıymetlerden", 1, ""), ("3AB", "Zorunlu karşılıklardan", 1, ""), ("3B", "Faiz giderleri (−)", 0, "b"),
             ("3BA", "Mevduata", 1, ""), ("3BB", "Alınan kredilere", 1, ""), ("3BC", "Para piyasası işlemlerine", 1, ""), ("3BD", "İhraç edilen menkul kıymetlere", 1, ""), ("3C", "Net faiz geliri", 0, "b"),
             ("3CA", "Net ücret ve komisyon", 1, ""), ("3CB", "Temettü gelirleri", 1, ""), ("3CC", "Ticari kâr/zarar", 1, ""), ("3CCB", "Türev işlemler", 2, ""), ("3CCC", "Kambiyo", 2, ""),
             ("3CD", "Diğer faaliyet gelirleri", 1, ""), ("3CE", "Toplam faaliyet geliri", 0, "b"), ("3CF", "Kredi karşılıkları (−)", 1, ""), ("3CG", "Faaliyet giderleri (−)", 1, ""), ("3CH", "Net faaliyet kârı", 0, "b"),
             ("3CJ", "İştiraklerin kâr payı", 1, ""), ("3CL", "Vergi öncesi kâr", 0, "b"), ("3CM", "Vergi (−)", 1, ""), ("3Z", "Dönem net kârı", 0, "b"), ("3ZB", "Azınlık payı", 1, ""), ("3ZA", "Ana ortaklık net kârı", 0, "b")],
    "UFRS_K": [("3A", "Hayat dışı teknik gelir", 0, "b"), ("3AA", "Kazanılmış primler (net)", 1, ""), ("3AB", "Aktarılan yatırım geliri", 1, ""), ("3AC", "Diğer teknik gelir", 1, ""), ("3B", "Hayat dışı teknik gider", 0, "b"),
               ("3BA", "Gerçekleşen hasarlar", 1, ""), ("3BC", "Diğer teknik karşılık değişimi", 1, ""), ("3BD", "Faaliyet giderleri", 1, ""), ("3C", "Hayat dışı teknik denge", 0, "b"), ("3D", "Hayat teknik gelir", 1, ""),
               ("3E", "Hayat teknik gider", 1, ""), ("3F", "Hayat teknik denge", 0, "b"), ("3FA", "Emeklilik teknik gelir", 1, ""), ("3FJ", "Emeklilik teknik gider", 1, ""), ("3FK", "Emeklilik teknik denge", 0, "b"),
               ("3K", "Genel teknik denge", 0, "b"), ("3L", "Yatırım gelirleri", 1, ""), ("3M", "Yatırım giderleri", 1, ""), ("3N", "Diğer gelir ve giderler", 1, ""), ("3Z", "Ana ortaklık net kârı", 0, "b")],
    "XI_29K": [("A3A", "Esas faaliyet gelirleri", 0, "b"), ("A3AA", "Faktoring gelirleri", 1, ""), ("A3AB", "Finansman kredisi gelirleri", 1, ""), ("A3AC", "Kiralama gelirleri", 1, ""), ("A3AE", "Finansman giderleri", 1, ""),
               ("A3AF", "Takipteki alacak karşılıkları", 1, ""), ("A3AG", "Diğer faaliyet giderleri", 1, ""), ("A3AH", "Net faaliyet kârı", 0, "b"), ("A3AJ", "Net parasal pozisyon", 1, ""), ("A3AK", "Vergi öncesi kâr", 0, "b"),
               ("A3AL", "Vergi", 1, ""), ("A3C", "Ana ortaklık dışı", 1, ""), ("3Z", "Net dönem kârı", 0, "b"), ("3Z/A3A", "Net kâr marjı", 1, "%")],
}
BALANCE = {
    "XI_29": [("1A", "Dönen varlıklar", 0, "b"), ("1AA", "Nakit ve benzerleri", 1, ""), ("1AB", "Finansal yatırımlar", 1, ""), ("1AC", "Ticari alacaklar", 1, ""), ("1AD", "Finans sektörü alacakları", 1, ""),
              ("1AE", "Diğer alacaklar", 1, ""), ("1AEA", "Müşteri sözleşmelerinden varlıklar", 1, ""), ("1AF", "Stoklar", 1, ""), ("1AG", "Canlı varlıklar", 1, ""), ("1AH", "Diğer dönen varlıklar", 1, ""),
              ("1AJ", "Satış amaçlı duran varlıklar", 1, ""), ("1AK", "Duran varlıklar", 0, "b"), ("1B", "Ticari alacaklar", 1, ""), ("1BA", "Finans sektörü alacakları", 1, ""), ("1BB", "Diğer alacaklar", 1, ""),
              ("1BC", "Finansal yatırımlar", 1, ""), ("1BD", "Özkaynak yöntemiyle değerlenenler", 1, ""), ("1BE", "Canlı varlıklar", 1, ""), ("1BF", "Yatırım amaçlı gayrimenkuller", 1, ""), ("1BFA", "Stoklar", 1, ""),
              ("1BFAA", "Kullanım hakkı varlıkları", 1, ""), ("1BG", "Maddi duran varlıklar", 1, ""), ("1BGA", "Şerefiye", 1, ""), ("1BH", "Maddi olmayan duran varlıklar", 1, ""), ("1BJ", "Ertelenmiş vergi varlığı", 1, ""),
              ("1BK", "Diğer duran varlıklar", 1, ""), ("1BL", "Toplam varlıklar", 0, "b"), ("2A", "Kısa vadeli yükümlülükler", 0, "b"), ("2AA", "Finansal borçlar", 1, ""), ("2AAG", "Diğer finansal yükümlülükler", 1, ""),
              ("2AAGAA", "Ticari borçlar", 1, ""), ("2AAGAB", "Diğer borçlar", 1, ""), ("2AAGAC", "Müşteri sözleşmelerinden yükümlülükler", 1, ""), ("2AAGB", "Finans sektörü borçları", 1, ""),
              ("2AAGCA", "Ertelenmiş gelirler", 1, ""), ("2AAGD", "Dönem kârı vergi yükümlülüğü", 1, ""), ("2AAGE", "Karşılıklar", 1, ""), ("2AAGF", "Diğer kısa vadeli", 1, ""), ("2B", "Uzun vadeli yükümlülükler", 0, "b"),
              ("2BA", "Finansal borçlar", 1, ""), ("2BB", "Diğer finansal yükümlülükler", 1, ""), ("2BBA", "Ticari borçlar", 1, ""), ("2BBB", "Diğer borçlar", 1, ""), ("2BDA", "Ertelenmiş gelirler", 1, ""),
              ("2BE", "Uzun vadeli karşılıklar", 1, ""), ("2BG", "Ertelenmiş vergi yükümlülüğü", 1, ""), ("2BH", "Diğer uzun vadeli", 1, ""), ("2N", "Özkaynaklar", 0, "b"), ("2O", "Ana ortaklığa ait özkaynaklar", 0, "b"),
              ("2OA", "Ödenmiş sermaye", 1, ""), ("2OCA", "Pay ihraç primleri", 1, ""), ("2OCB", "Değer artış fonları", 1, ""), ("2OCC", "Yabancı para çevrim farkları", 1, ""), ("2OCD", "Kısıtlanmış yedekler", 1, ""),
              ("2OCE", "Geçmiş yıl kârları", 1, ""), ("2OCF", "Dönem net kârı", 1, ""), ("2OD", "Diğer özkaynak kalemleri", 1, ""), ("2ODA", "Azınlık payları", 1, ""), ("2ODB", "Toplam kaynaklar", 0, "b"),
              ("2AA+2AAG+2BA+2BB", "Toplam finansal borç", 0, "b"), ("2AA+2AAG+2BA+2BB-1AA-1AB", "Net borç", 0, "b"), ("4BE", "Net yabancı para pozisyonu", 1, "")],
    "UFRS": [("1A", "Nakit ve Merkez Bankası", 1, ""), ("1AA", "Gerçeğe uygun değeri kâr/zarara yansıtılan", 1, ""), ("1AC", "Bankalar", 1, ""), ("1AD", "Para piyasası alacakları", 1, ""), ("1AE", "Satılmaya hazır / diğer kapsamlı gelire yansıtılan", 1, ""),
             ("1AF", "Krediler", 0, "b"), ("1AFD", "Takipteki krediler", 1, ""), ("1AH", "İtfa edilmiş maliyetli menkul kıymetler", 1, ""), ("1AI", "İştirakler", 1, ""), ("1AJ", "Bağlı ortaklıklar", 1, ""),
             ("1AN", "Maddi duran varlıklar", 1, ""), ("1AO", "Maddi olmayan duran varlıklar", 1, ""), ("1AT", "Diğer aktifler", 1, ""), ("1Z", "Toplam aktif", 0, "b"), ("2A", "Mevduat", 0, "b"), ("2C", "Alınan krediler", 1, ""),
             ("2D", "Para piyasasına borçlar", 1, ""), ("2E", "İhraç edilen menkul kıymetler", 1, ""), ("2J", "Kiralama borçları", 1, ""), ("2L", "Karşılıklar", 1, ""), ("2M", "Vergi borcu", 1, ""), ("2O", "Özkaynaklar", 0, "b"),
             ("2OA", "Ödenmiş sermaye", 1, ""), ("2OM", "Kâr yedekleri", 1, ""), ("2OT", "Kâr veya zarar", 1, ""), ("2Z", "Toplam pasif", 0, "b"), ("1AF/2A", "Kredi / mevduat", 1, "%"), ("2O/1Z", "Özkaynak / aktif", 1, "%")],
    "UFRS_K": [("1A", "Nakit ve benzerleri", 1, ""), ("1B", "Finansal varlıklar", 1, ""), ("1C", "Esas faaliyet alacakları", 1, ""), ("1F", "Gelecek aylara ait giderler", 1, ""), ("1H", "Cari varlıklar", 0, "b"), ("1M", "Finansal varlıklar (cari olmayan)", 1, ""),
               ("1N", "Maddi varlıklar", 1, ""), ("1S", "Cari olmayan varlıklar", 0, "b"), ("1Z", "Toplam aktif", 0, "b"), ("2A", "Finansal borçlar", 1, ""), ("2B", "Esas faaliyet borçları", 1, ""),
               ("2E", "Teknik karşılıklar", 1, ""), ("2I", "Kısa vadeli yükümlülükler", 0, "b"), ("2O", "Özkaynaklar", 0, "b"), ("2MEA", "Ödenmiş sermaye", 1, ""), ("2Z", "Toplam pasif", 0, "b")],
    "XI_29K": [("1A", "Nakit değerler", 1, ""), ("A1AB", "Bankalar", 1, ""), ("A1AE", "Faktoring alacakları", 1, ""), ("A1AF", "Finansman kredileri", 1, ""), ("A1AG", "Kiralama işlemleri", 1, ""), ("A1AH", "Takipteki alacaklar", 1, ""),
               ("A1AK", "Toplam aktif", 0, "b"), ("2N", "Özkaynaklar", 0, "b"), ("2OA", "Ödenmiş sermaye", 1, ""), ("A2OC", "Kâr yedekleri", 1, ""), ("A2OD", "Kâr veya zarar", 1, ""), ("A2OF", "Toplam pasif", 0, "b")],
}
CASH = {
    "XI_29": [("4CA", "Dönem kârı", 1, ""), ("4CAB", "Amortisman ve itfa", 1, ""), ("4CAC", "Karşılıklardaki değişim", 1, ""), ("4CAD", "Diğer düzeltmeler", 1, ""), ("4CAF", "İşletme sermayesi değişimi", 1, ""),
              ("4CAH", "Diğer işletme nakdi", 1, ""), ("4C", "İşletme faaliyetleri", 0, "b"), ("4CAI", "Yatırım harcaması", 1, ""), ("4CAJ", "Diğer yatırım nakdi", 1, ""), ("4CAK", "Yatırım faaliyetleri", 0, "b"),
              ("4C+4CAI", "Serbest nakit akımı", 0, "b"), ("4C+4CAI/3C", "Serbest nakit / satış", 1, "%"), ("4CBA", "Finansal borç değişimi", 1, ""), ("4CBB", "Ödenen temettü", 1, ""), ("4CBC", "Sermaye artırımı", 1, ""),
              ("4CBD", "Diğer finansman nakdi", 1, ""), ("4CBE", "Finansman faaliyetleri", 0, "b"), ("4CBG", "Yabancı para çevrim etkisi", 1, ""), ("4CBI", "Nakitteki değişim", 0, "b"), ("4CBK", "Dönem başı nakit", 1, "s"),
              ("4CBL", "Dönem sonu nakit", 1, "s")],
}
SHEETS = {"gelir": ("Gelir tablosu", INCOME), "bilanco": ("Bilanço", BALANCE), "nakit": ("Nakit akışı", CASH)}

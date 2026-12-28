"""Haberin işlenmesi: piyasa haberi mi, hangi şirketi anlatıyor, kaç kaynak yazdı, fiyat o gün ne yaptı, bugün ne konuşuluyor. Başlıkların iki yıllık arşivi.

Ayıklama. Yayınların “ekonomi” akışında öğüt yazısı, market kataloğu, hava durumu, siyaset ve köşe yazısı da gelir. Kural üç şeye bakar: yazının
yayındaki bölümü (adresinden), başlıktaki ekonomi sözcükleri ve o türlere özgü kalıplar. Elenen yazı silinmez; nedeni yazılır ve ekranda istenince görünür.
Arşiv. Yalnız başlık, saat, kaynak ve bağlantı saklanır; yazının kendisi hiç alınmaz.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics as stats
import threading
import time
import zlib
from bisect import bisect_left
from typing import Dict, Iterable, List, NamedTuple, Optional, Pattern, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb
from ..core.errors import FetchError, UserError
from ..sources import news
from . import bars, borsa, dunya as D, haberad, inst

# Elenen yazının türü → ekranda yazan adı
TUR = {"gundem": "ekonomi dışı gündem", "yasam": "yaşam, spor, kültür", "ogut": "kişisel para öğüdü", "gorus": "köşe yazısı", "fiyat": "fiyat sayfası", "reklam": "reklam ve katalog", "ilan": "iş ilanı", "yorum": "alınır mı yazısı", "ad": "adı başlıkta geçmiyor", "banka": "başka hisse için görüş"}

_GUC = {"en": re.compile(r"\b(?:stocks?|shares|equit(?:y|ies)|shareholders?|bonds?|gilts?|treasur(?:y|ies)|yields?|futures|ipos?|invest(?:s|ed|ing|or|ors|ment|ments)?|hedge funds?|private equity|econom(?:y|ies|ic|ics|ist|ists)|inflation|deflation|interest rates?|"
                         r"rate (?:cut|hike|rise|decision)s?|federal reserve|fed|ecb|central bank(?:s|er|ers)?|bank of (?:england|japan|canada|korea|china)|gdp|recession|downturn|tariffs?|trade (?:truce|war|deal|deficit|surplus|blacklist|talks)|export(?:s|ers)?|import(?:s|ers)?|"
                         r"sanctions?|oil|crude|brent|natural gas|diesel|opec|gold|silver|copper|lithium|uranium|commodit(?:y|ies)|bitcoin|crypto\w*|stablecoins?|dollar|sterling|euro|yen|yuan|renminbi|currenc(?:y|ies)|earnings|profits?|profitab\w+|revenues?|margins?|"
                         r"takeover|mergers?|acqui(?:re|res|red|ring|sition|sitions)|buyouts?|bailout|bankrupt\w*|insolven\w*|layoffs?|unemployment|wages?|payrolls?|hiring|productivity|manufactur\w+|semiconductors?|chip(?:s|maker|makers)?|antitrust|debt|deficit|borrow(?:s|ed|ing)?|"
                         r"budget|fiscal|tax(?:es)?|mortgages?|house prices|property market|retailers?|consumer (?:spending|confidence|prices|stocks?)|markets?|wall street|ftse|nasdaq|dow jones|s&p|nikkei|dax|stoxx|valuations?|(?:santa|market|year-end|stock) rall(?:y|ies)|trillion|billionaires?)\b|[$£€]\d+(?:\.\d+)?\s?(?:bn|tn|billion|trillion)|\b\d+(?:bn|tn)\b"),
        "tr": re.compile(r"\b(?:ekonomi|(?:dez)?enflasyon|tufe\b|ufe\b|faiz|dolar|euro|avro|sterlin|yuan|altin(?!a\b|da kal|dan (?:gec|cik|kalk)|i ciz| kiz| portakal)|gumus|bakir|borsa|bist\b|hisse(?!di|t)|tahvil|bono\b|merkez bankasi|vergi|stopaj|otv\b|kdv\b|ihracat|ithalat|dis ticaret|cari a|buyume|issizlik|istihdam|asgari ucret|"
                         r"butce|harcama plan|kredi|banka|mevduat|yatirim|sirket|ticaret|petrol|dogal ?gaz|elektrik|enerji|akaryakit|benzin|motorin|konut|kira|otomotiv|sanayi|uretim|uretici|tarim|piyasa|kripto|bitcoin|halka arz|gumruk|tarife|yaptirim|milyar|trilyon|fiyat|zam\b|zammi|cip\b|cipl|"
                         r"ciro|bilanco|iflas|konkordato|temerru|fabrika|tedarik|turizm|perakende|insaat|celik|maden|veri merkezi|resesyon|(?:tcmb|fed|ecb|imf|opec|bddk|spk|tusiad|tobb|deik|tuik)\b)")}
# Tek başına yeten sözcükler: ekonomi dışı bölümde de yazının konusunu belli eder
_OZ = {"en": re.compile(r"\b(?:econom(?:y|ies|ist|ists)|inflation|recession|interest rates?|rate (?:cut|hike|rise)s?|stock market|stocks|tariffs?|gdp|central banks?|federal reserve|trade (?:truce|war|deal)|living standards|real wages|house prices|energy prices?|oil price|earnings|profits?|layoffs)\b"),
       "tr": re.compile(r"\b(?:enflasyon|faiz|merkez bankasi|borsa(?! yatirimcisi)|ihracat|ithalat|asgari ucret|butce|gumruk vergi|halka arz|issizlik|buyume (?:rakam|veri|oran|tahmin)|petrol|dogal ?gaz|dolar\b|altin fiyat)")}
_ZAYIF = {"en": re.compile(r"\b(?:compan(?:y|ies)|firms?|business(?:es)?|industr(?:y|ies)|ceos?|chief executive|boss(?:es)?|factor(?:y|ies)|supply chain|sales?|sells?|sold|buys?|buying|deals?|bids?|lawsuits?|sue[sd]?|settle\w*|regulat\w+|fine[ds]?|criminal charges|ban(?:s|ned)?|launch\w*|airlines?|"
                           r"airports?|carmakers?|automakers?|cars?|evs?|drugs?|drugmakers?|pharma\w*|biotech|energy|power|grid|data ?cent(?:er|re)s?|ai|tech|start-?ups?|cloud|software|banks?|bankers?|lenders?|insur\w+|credit|cards?|cash|costs?|prices?|pric(?:ed|ing)|pay|salar\w+|pensions?|"
                           r"workers?|workforce|jobs?|strikes?|unions?|shoppers?|shopping|spend\w*|splurged?|consumers?|brands?|luxury|hotels?|tourism|farm\w*|winemakers|shipping|tankers?|freight|rail|eurostar|steel|min(?:ing|ers?)|construction|builders?|homes|rents?|utilities|telecoms?|media empire|"
                           r"advertis\w+|streaming|trad(?:e|ers?|ing)|growth|demand|supply|shortages?|hack(?:ed|ers)?|cyber-?\s?attacks?|chinese|china|billion\w*|malls?|satellites?|internet|money|rich|fortune|funds?|loans?|worth|stakes?|owners?(?:hip)?|electric vehicles?|solar|nuclear|batter(?:y|ies)|rare earths?|subsid\w+|"
                           r"watchdog|probe|inquiry|recalls?|patents?|contracts?|orders?|expan(?:ds?|sion)|warehouses?|logistics|parcels?|deliver(?:y|ies)|supermarkets?|grocer\w*|high street|boxing day|black friday|flights?|jets?|aircraft|aerospace|defen[cs]e|emissions|moratorium|musk|buffett|powell|lagarde|bessent|"
                           r"altman|jensen huang|bezos|zuckerberg|dimon|google|apple|amazon|microsoft|meta|openai|anthropic|nvidia|tesla|spacex|boeing|tiktok|uber|netflix|disney|intel|samsung|toyota|volkswagen|byd|huawei)\b"),
          "tr": re.compile(r"\b(?:gelir|gider|ucret|maas|odeme|destek|hibe|tesvik|proje|anlasma|mutabakat|kalkinma|rekabet|sektor|marka|pazar|satis|satin al|musteri|tuketici|isci|emekli|sendika|grev|teknoloji|otomobil|havayolu|gida|sut|bugday|cay\b|findik|zeytin|ihale|imar|liman|gemi|lojistik|"
                           r"patron|ceo|holding|market|magaza|yapay zeka|lng\b|tanker|kriz|fonlar|ticari|tugiad|musiad|siber|kobi|esnaf|abone|fatura|sigorta|leasing|finans|fon\b|fonu|milyon|ortaklik|kamulastirma|hizmet ihrac|arz\b|talep|stok)")}
# Ekonomi dışı gündemin ve yaşam yazılarının sözcükleri: ağırlığı düşürür
_DIS = {"en": re.compile(r"\b(?:wedding|council|library|libraries|cultural|archives|passengers|christmas presents?|without a job|voice actors|movies?|films?|album|singers?|actors?|actress|novels?|romances?|bookshops?|museum|theatre|theater|recipes?|horoscope|zodiac|pickleball|parkour|hot tub|dating|parenting|puppy|christmas (?:message|dinner|tree|day)|cartoon|crossword|quiz|obituary|has died|dies at|football|soccer|nfl|nba|"
                         r"olympics?|world cup|tennis|cricket|rugby|warship|missiles?|troops|soldiers?|murder|killed|police|earthquake|floods?|storm|vegan|influencers?|car boot|cassette|village|stick shift|people pleaser|farrowing|astronauts?)\b"),
        "tr": re.compile(r"\b(?:esya\b|otobus|gonullu|atolye|cocuk|kaza(?!n)|yarali|yaralan|olu\b|hayatini kaybet|tutuklan|gozalti|operasyon|cinayet|suc orgutu|deprem|sel (?:felaket|facia|bask)|yagis|kar yagisi|meteoroloji|hava durumu|sicaklik|firtina|okul|ogretmen|egitime|universite|sinav|ambulans|asker|fuze|bombali|ordu\b|savas gemi|nukleer|secim\b|"
                         r"ak parti|chp|mhp|dem parti|imamoglu|bahceli|milletvekili|kaymakam|vali yard|papa\b|noel mesaji|kermes|restoran|pilaki|salep|corba|tarifi\b|burc|fal\b|dizi\b|oyuncu|sarkici|konser|film|magazin|virus|vaka\b|gocmen|sampiyona|belediye baskan|biliskin|bilirkisi|afet|arama kurtarma|diploma|kizil geyik|"
                         r"kitap (?:fuar|almaya)|atesk|gerilim|mustesar|mevkidas)")}
_SPOR = re.compile(r"\b(voleybol|basketbol|futbol|sultanlar|efeler|mac|maci|macin|maca|macta|deplasman\w*|maglup|maglubiyet\w*|galibiyet\w*|yendi|super kupa\w*|turkiye kupasi\w*|dortlu final\w*|set verme\w*|konuk ed\w*|konuk ol\w*|fenerbahce|galatasaray|besiktas|\w+spor|filenin|peron istanbul|daikin|spor kulubu|sampiyonlar ligi|euroleague|play-off)\b")
SPOR_YAYIN = re.compile(r"spor|voleybol|futbol|basket|fanatik|fotomac|fenerbahce|galatasaray|besiktas")       # kaynağın adında

# Her gün yeniden yazılan fiyat soruları, sabit veri sayfaları: yeni bilgi taşımaz
_FIYAT = re.compile(r"ne kadar\b.*\?|ne kadar\W*$|ne kadar (?:oldu|eder|etti)\b|emekli\w* .{0,60}hesapla|\bkac (?:tl|lira|para)\b|son durum ne\b|fiyatlari\W+(?:\d+ \w+ )?20\d\d|\b20\d\d\b.*\bfiyatlari\W*$|hisse yorumlari|mali tablolar[ı]? -|kap haberleri -|\bfor bist:|canli borsa|futures (?:- quotes|margins|settlements|contract specs)|^[\w.&-]+$|canli endeks|hisse verileri|al-sat sinyal|canli kripto|"
                    r"mevduat getirisi|hangi bankada|iste (?:guncel|son) (?:fiyat|altin|doviz|kur)|(?:altin|doviz|akaryakit|benzin|motorin) (?:fiyatlari|kurlari|kuru) (?:bugun|son dakika|canli|guncel)|bugunku altin")
_REKLAM = re.compile(r"\binvestingpro\b|\baktuel\b|\bkatalog|indirimli urun|neler gelecek|\bsatista!|\b(?:sok|bim|a101|migros|hakmar|file market)\b.{0,40}(?:geliyor|satista|indirim|aktuel)|yapay zeka\w*.{0,60}(?:sampiyonlari|hisse secimleri|karnesi)|^%\d+, %\d+|yeni yil indirimi|emekli promosyon|promosyon (?:tutar|kampanya|veren)|\bsponsored\b|\bpaid (?:post|program)\b|promo codes?|"
                     r"\bcoupons?\b|\bbest (?:credit cards|savings accounts|cd rates|balance transfer|mattress)|\b(?:sale|deals?) (?:ends|of the day)|sign up for dealbook|play connections")
_ILAN = re.compile(r"\b(?:isci|personel|memuru?|uzman|muhendis|kontroloru?|bekci|guvenlik gorevlisi|isgoren)\b.{0,40}\balacak\b|\bpersonel al(?:im|ac)|\bmemur al|\bisci al|\bkpss\b|is ilan")
_CEKILIS = re.compile(r"\b(?:cekilis sonuc|milli piyango|sayisal loto|super loto|sans topu|on numara sonuc|iddaa|at yarisi|\bburc|astroloji|ruya tabiri)\b")
_OGUT = {"en": re.compile(r"^(?:should|can|could) (?:i|you|we)\b|\bhow are you\b|^what's your\b|\bmaking the most of\b|\btell us\b|^(?:do|am|are|is) (?:i|my|we|you)\b|^my \w+|^how (?:do|can|should|did|much should) (?:i|you|we)\b|^i (?!.*\b(?:says?|said|warns|tells)\b)|^i(?:'m|'ve|'d) (?!.*\b(?:says?|said|warns|tells)\b)|\bhow i (?!.*says)|"
                          r"\b(?:my|our) (?:\w+ )?(?:husband|wife|mother|mom|mum|father|dad|son|daughter|kids?|children|brother|sister|nephew|niece|friends?|partner|boyfriend|girlfriend|parents|spouse|in-laws|colleagues|coworkers?|boss|landlord|neighbou?r)\b|"
                          r"\bmoneyist\b|\b529 plan|\b401\(?k\)?|\broth\b|\bira\b|retirement question|\bretire(?:d|ment)? (?:savings|at \d|early|to become)|charitable|tax deduction|savings account|credit score|side hustle|frugal|budgeting|"
                          r"\b(?:how|where|when) to (?:save|retire|avoid|spot|pick|switch|open|claim|apply|check|handle|beat|get|make|pay|buy|choose|negotiate|talk|cut|stop|protect|find|spend|use|clean|cook|prepare|donate|give|ask|quit|survive)\b|^(?:\d+|three|four|five|six|seven|eight|nine|ten) (?:\w+ )?(?:ways|tips|signs|mistakes|habits|rules|steps|hotels|books|tasks|gifts|things you)\b|"
                          r"\btry these\b|what (?:to|you need to) know before|record your customer|decide this for me|helping others with money"),
         "tr": re.compile(r"\bev almak mi\b|kirada oturmak mi|puf nokta|\bnasil (?:biriktir|tasarruf ed|hesaplanir|yapilir|alinir|basvurulur)|\b(?:dikkat etmeniz|yapmaniz) gereken|ustalarindan|unlu yatirimcinin tavsiyesi|tasarruf (?:onerileri|yontemleri)|emekli olmak icin (?:kac|ne)|kac gun prim|"
                          r"tavsiyeler(?:i)?\W*$|(?:onu|bunu|bunlari) yapmayin")}
# Hisse alınır mı, ne kadar olur diye soran yazılar: olayı değil yazarın tahminini anlatır. Aracı kurumun hedefi ya da notu haberdir, kalır.
YORUM = re.compile(r"\b(?:is|are) .{2,60}\b(?:a )?(?:(?:good|smart|top|screaming|strong|better|great|no-brainer) )?(?:buy|sell|bargain|overvalued|undervalued|worth buying)\b(?! rating)|\bis (?:it|the stock) (?:a|the new)\b|buy, sell,? or hold|should (?:you|investors|i) (?:buy|sell|invest|own)|\b(?:stocks?|etfs?) to (?:buy|own|sell|watch|avoid)|"
                   r"\b(?:better|smart|single best|top) (?:buy|ai stock|artificial intelligence stock)\b|^if |^can |^could |\bif you(?:'d| had)? invested|here's (?:why(?! .{2,60}\b(?:crash|plung|soar|jump|surg|fell|drop|rall|sank|sink|tumbl|slid|ros|ris|climb|gain)\w*)|how|what|my|the (?:better|price))|\ba buy\W*$|still overvalued|where will .{2,60} be in|history says|\bhint:|\bstock (?:price )?(?:prediction|forecast)|\bprediction:|\bprice prediction|\bmillionaire|\bforget (?:nvidia|tesla|apple|palantir)|"
                   r"\bstocks?\b.{0,80}\b(?:by|in) 20[3-9]\d|\b(?:reach|hit|worth|grow to|turn into|stock price)\b.{0,60}\b(?:by|in|of) (?:the end of )?20[2-9]\d|\bcould (?:soar|double|triple|make you|turn|catch|surprise|be in serious|it (?:do|be|happen|reach|go))|\bwill do this\b|more likely to hit|\bin (?:\d+|five|ten) years\b|\d-year math|which could be worth|"
                   r"\$[\d,.]+k? (?:a month )?(?:in|investment in|stake)\b.{0,60}\b(?:vs|could|would|worth|grow)|\b\d{2}-year-old\b.{0,80}\b(?:stock|shares)|\b(?:stock|shares)\b.{0,80}\b\d{2}-year-old\b|(?:unstoppable|magnificent|monster|incredible|brilliant) (?!seven|7).{0,30}\bstocks?\b|own more than you think|\bred flags?\b.{0,20}investors|"
                   r"investors asking|(?:drawing|attracting) .{0,12}attention|\bbuy (?:the dip|now|before|hand over fist|and hold|1 and avoid)|\bstill (?:a )?(?:buy|worth)|\bno-brainer|\b(?:3|2|5|three|two|five) (?:reasons|stocks|top|great|growth|dividend|ai)\b|what (?:investors|you) (?:should|need to) know|how to play|what could send|\breasons? to (?:buy|sell|own)|to buy .{2,40} (?:stock|shares) now|worth a closer look|take profits\?|why i (?:would|wouldn't|am|bought|sold)|\byour \d options|"
                   r"alinir mi\b|hedef fiyat(?:i|lar)? (?:ne|kac)|yukselir mi\b|duser mi\b|ne kadar olacak|hisse(?:si|leri)? (?:alinir|tavan)|hisse onerileri|bu fiyati? gor(?:ebilir|ur mu)")
# Şirketin sayfasında çıkan ama şirketi anlatmayanlar: adını verdiği turnuva, mil ve kart kampanyası, dolandırıcı telefon numarası, etiket yığını
_SPONSOR = re.compile(r"\b(?:golf|leaderboard|prize money|(?:half )?marathon|grand prix|super cup|supercopa|euroleague|rankings race|tee times|winning set-up|volleyball|basketball|champions league|cup final|formula 1|(?:airlines|classic|ladies) open\b)|\b(?:day|round) (?:one|two|three|four|\d) recap|star-studded|\b\d+ things (?:to|you)|^(?:the )?\d+ .{0,40}\b(?:best|closest|worst|coolest|cheapest)\b")
_KAMPANYA = re.compile(r"miles ?(?:&|and) ?smiles|\bmiles offer|transfer bonus|\baward (?:tickets?|space|flights?|and earning|to )|\bearn \d+x|\[(?:expired|targeted)\]|\bnew (?:chase|amex) offer|\b(?:save|get) \$\d+|\b\d+% (?:off|discount)\b|\bbest ways to\b|\bwith points\b|\breview: |\bguide \(20\d\d\)|"
                       r"\+?1?[\s-]\(?\d{3}\)?[\s-]\d{3}[\s-]\d{4}\b|#\w+.*#\w+|\bcase studies$|\bbilet (?:kampanya|kazan)")


def sirket_disi(title: str) -> str:
    """Şirketin adı geçtiği hâlde şirket haberi olmayan yazının türü; haberse boş"""
    f = _duz(title)
    return "fiyat" if _FIYAT.search(f) or haberad.BOS.search(f) else "reklam" if _KAMPANYA.search(f) or _REKLAM.search(f) else "yasam" if _SPONSOR.search(f) else "yorum" if YORUM.search(f) else ""


_IMZA = re.compile(r"\|\s+(?:Editorial|Letters?|Opinion|[A-Z][\w'’.-]+(?: (?:and |de |van )?[A-Z][\w'’.-]+){1,3})$|^Opinion \|")          # Guardian: “… | Nils Pratley”


def bolum(x: dict) -> Tuple[str, str]:
    """Yazının yayındaki bölümü ve alt bölümü, adresinden. New York Times'ta başta tarih, Guardian'da ondan sonra tarih gelir."""
    p = [s for s in x["url"].split("?")[0].split("/")[3:-1] if s]
    s = x["src"]
    if s.startswith("nyt"):
        p = p[3:] if len(p) > 3 and p[0].isdigit() else p
    elif s in ("aa", "trt"):
        p = p[1:]
    return (p[0] if p else ""), (p[1] if len(p) > 1 and not p[1].isdigit() else "")


def _on(x: dict) -> object:
    """Bölümün ağırlığı ya da eleme nedeni"""
    s, (a, b) = x["src"], bolum(x)
    if s in ("inv", "tcmb", "ecb", "fed", "bea"):
        return 2
    if s in ("bht", "ft", "bbc", "bbct"):
        return "yasam" if a == "sport" else 0 if s == "bbct" else 1
    if s in ("aa", "trt", "ht", "ntv"):
        return 2 if "ekonomi" in (a, b) else haberad.BOLUM_TR.get(a, 0) if s != "aa" else -1
    if s == "milliyet":                           # “ekonomi” akışı bütün siteyi verir
        return 2 if a == "ekonomi" else haberad.BOLUM_TR[a] if isinstance(haberad.BOLUM_TR.get(a), str) else -2
    if x.get("lang") == "tr":
        if a == "foto-galeri":
            return "reklam" if b == "aktuel" else 1 if haberad.BOLUM_TR.get(b) == 2 else "yasam"
        return haberad.BOLUM_TR.get(a, -1)
    if b in ("picture", "gallery", "video", "audio", "cartoon"):
        return "yasam"
    if s.startswith("nyt") and a == "business" and b in ("economy", "dealbook", "energy-environment"):
        return 2
    return haberad.BOLUM_EN.get(a, -1)


_NOKTA = re.compile(r"\b(?:[a-z]\.){2,}")


def _duz(t: str) -> str:
    """Küçük harf, aksansız; A.I., U.S., I.P.O. noktasız"""
    return _NOKTA.sub(lambda m: m[0].replace(".", ""), tr.fold(t.replace("’", "'").replace("‘", "'"))).strip(" '\"“”")


def neden(x: dict, sirket: bool = False) -> str:
    """Yazı piyasa haberi değilse türü (TUR), haberse boş. x: {title, url, src, lang}; sirket: başlıkta borsada işlem gören bir şirket geçiyor"""
    f, l = _duz(x["title"]), "tr" if x.get("lang") == "tr" else "en"
    o = _on(x) if x["src"] != "gn" else 1
    for k, p in (("reklam", _REKLAM), ("ilan", _ILAN), ("yasam", _CEKILIS), ("fiyat", _FIYAT)):
        if p.search(f):
            return k
    if haberad.BOS.search(f):
        return "fiyat"
    if isinstance(o, str):
        return o
    if x["src"] in ("tcmb", "ecb", "fed", "bea"):
        return ""
    if _IMZA.search(x["title"]) and bolum(x)[0] != "business":
        return "gorus"
    if _OGUT[l].search(f):
        return "ogut"
    if l == "tr" and _SPOR.search(f):
        return "yasam"
    g, z, d = len(set(_GUC[l].findall(f))), len(set(_ZAYIF[l].findall(f))), len(set(_DIS[l].findall(f)))
    return "" if o + 2 * min(2, g) + min(2, z) + bool(_OZ[l].search(f)) + bool(sirket) - 2 * min(2, d) >= 2 else "gundem" if o < 1 or l == "tr" else "yasam"


def sporu(title: str) -> bool:
    """Türkçe başlık bir maçı mı anlatıyor?"""
    return bool(_SPOR.search(tr.fold(title)))


SURUM = 4                  # süzgeç ya da ad kuralı değişince artar; eldeki haberler yeniden etiketlenir


def etiketle(xs: Iterable[dict]) -> bool:
    """Her habere türünü (r: TUR, piyasa haberiyse boş) ve başlığındaki sembolleri (y) yazar. Bir kez hesaplanır, haberle birlikte saklanır."""
    ch = False
    for x in xs:
        if x.get("v") != SURUM:
            x["y"] = haberad.semboller(x["title"], x.get("lang") or "tr")
            x["r"] = neden(x, any(k.startswith(("EQ:", "US:", "INT:")) for k in x["y"]))
            x["v"] = SURUM
            ch = True
    return ch


# --- aynı olay ----------------------------------------------------------------------------------------------------------------
# Aynı yayının akıştaki, öteki bölümlerindeki ve Google Haberler'deki adları
AYNI = {"bloomberght": "Bloomberg HT", "anadolu ajansi": "AA", "aa ekonomi": "AA", "trt haber ekonomi": "TRT Haber", "ntv ekonomi": "NTV", "ntv haber": "NTV", "haberturk ekonomi": "Habertürk", "milliyet ekonomi": "Milliyet", "dunya gazetesi": "Dünya", "bbc business": "BBC", "bbc technology": "BBC", "bbc news": "BBC",
        "guardian business": "Guardian", "guardian us business": "Guardian", "guardian economics": "Guardian", "guardian technology": "Guardian", "the guardian": "Guardian", "the new york times": "New York Times", "new york times economy": "New York Times", "new york times technology": "New York Times",
        "the wall street journal": "WSJ", "investing.com turkiye": "Investing.com", "investing.com borsa": "Investing.com", "ekonomim.com": "Ekonomim", "sozcu gazetesi": "Sözcü", "birgun gazetesi": "BirGün", "turkiye gazetesi": "Türkiye", "ihlas haber ajansi": "İHA", "iha.com.tr": "İHA", "demiroren haber ajansi": "DHA", "dha | demiroren haber ajansi": "DHA"}


def yayin(name: str) -> str:
    n = re.sub(r"^(https?://)?(www\.)?|/$", "", name or "").strip()
    return AYNI.get(tr.fold(n), n)


def saatsiz(x: dict) -> bool:
    """Google Haberler eski yazıların yalnız gününü bilir ve saatini 08.00 (GMT; yazın 07.00) yazar"""
    return x.get("src") not in news.FEEDS and int(x["ts"]) % 86400 in (25200, 28800)


def _y(x: dict) -> List[str]:
    return x["y"] if "y" in x else haberad.semboller(x["title"], x.get("lang") or "tr")


def kume(xs: Sequence[dict], hours: float = 48) -> List[dict]:
    """Haberleri olaylara toplar: {"ts" ilk yazıldığı an, "st" o anın yalnız günü biliniyor, "son" en yenisi, "t", "u", "s": [[kaynak, adres]], "y": semboller, "x": haberler}, yeniden eskiye"""
    out = []
    for g in D.cluster(xs, hours, ortak=[frozenset(k for k in _y(x) if k.startswith(("EQ:", "US:", "INT:"))) for x in xs]):
        v = [xs[i] for i in g]
        b = v[D.headline([x["title"] for x in v])] if len(v) > 1 else v[0]
        s: Dict[str, str] = {}
        for x in sorted(v, key=lambda x: x is not b):
            s.setdefault(yayin(x["name"]), x["url"])
        ilk = min(v, key=lambda x: x["ts"])
        out.append({"ts": ilk["ts"], "st": saatsiz(ilk), "son": v[0]["ts"], "t": b["title"], "u": b["url"], "s": [[a, u] for a, u in s.items()], "y": list(dict.fromkeys(k for x in v for k in _y(x))), "x": v, "l": b.get("lang") or ""})
    return sorted(out, key=lambda x: -x["ts"])


def agirlik(x: dict, now: float) -> float:
    """Öne çıkma puanı: kaynak sayısı, her 24 saatte yarıya iner."""
    return len(x["s"]) * 0.5 ** ((now - x["son"]) / 86400)


# --- arşiv --------------------------------------------------------------------------------------------------------------------
GUN = 800                          # saklanan gün; sert bir günün nedenine iki yıl sonra da bakılabilsin
SAKLANMAZ = ("inv", "ft")          # koşulu saklamaya izin vermeyen ya da belirsiz olanlar yalnız on günlük havuzda durur
_say: Dict[int, int] = {}
_ars = threading.Lock()


def _gun(ts: float) -> int:
    return tr.ymd(dt.datetime.fromtimestamp(ts, cal.TZ).date())


def gunluk(d: int) -> List[dict]:
    """O takvim gününün saklanan başlıkları"""
    b = mdb.val("SELECT data FROM haber WHERE d=?", d)
    return [{"ts": t, "src": k, "name": news.FEEDS[k][0] if k in news.FEEDS else k, "lang": news.FEEDS[k][2] if k in news.FEEDS else "", "title": a, "url": u, "r": r, "y": y, "v": SURUM} for t, k, a, u, r, y in json.loads(zlib.decompress(b))] if b else []


def sakla(xs: Iterable[dict]) -> int:
    """Havuzdaki yeni başlıkları günlük arşive ekler; eklenen sayısını döndürür. Bir gün tek satırdır (sıkıştırılmış), şirketler ayrı dizinde aranır."""
    g: Dict[int, List[dict]] = {}
    for x in xs:
        if x["src"] in news.FEEDS and x["src"] not in SAKLANMAZ:
            g.setdefault(_gun(x["ts"]), []).append(x)
    n = 0
    with _ars:
        for d, v in g.items():
            if _say.get(d) == len(v):                      # bu günde yeni bir şey yok
                continue
            old = gunluk(d)
            var = {x["url"] for x in old}
            yeni = [x for x in v if x["url"] not in var]
            if yeni:
                etiketle(yeni)
                hep = sorted(old + yeni, key=lambda x: x["ts"])
                say: Dict[str, int] = {}
                for x in hep:
                    for k in x["y"]:
                        say[k] = say.get(k, 0) + 1
                with mdb.tx() as c:
                    c.execute("INSERT OR REPLACE INTO haber(d,n,data) VALUES(?,?,?)", (d, len(hep), zlib.compress(json.dumps([[round(x["ts"]), x["src"], x["title"], x["url"], x["r"], x["y"]] for x in hep], ensure_ascii=False, separators=(",", ":")).encode(), 9)))
                    c.executemany("INSERT OR REPLACE INTO haber_sym(sym,d,n) VALUES(?,?,?)", [(k, d, a) for k, a in say.items()])
                n += len(yeni)
            _say[d] = len(v)
        if n:
            lim = tr.ymd(dt.date.today() - dt.timedelta(days=GUN))
            if mdb.val("SELECT 1 FROM haber WHERE d<? LIMIT 1", lim):
                with mdb.tx() as c:
                    c.execute("DELETE FROM haber WHERE d<?", (lim,))
                    c.execute("DELETE FROM haber_sym WHERE d<?", (lim,))
    return n


def arsiv() -> Tuple[int, int, int]:
    """(ilk gün, gün sayısı, başlık sayısı)"""
    a, n, t = mdb.tuples("SELECT MIN(d),COUNT(*),SUM(n) FROM haber")[0]
    return a or 0, n, t or 0


def havuz(wait: float = 5) -> Tuple[List[dict], Dict[str, dict]]:
    """Son günlerin haberleri, etiketli (dunya.news_pool); kapatılmış kaynaklar görünmez."""
    xs, info = D.news_pool(wait)
    etiketle(xs)
    return xs, info


def sirketin(sym: str, d0: int, d1: int = 99999999) -> List[dict]:
    """Arşivde şirketin adı geçen başlıklar, yeniden eskiye"""
    return sorted((x for (d,) in mdb.tuples("SELECT d FROM haber_sym WHERE sym=? AND d BETWEEN ? AND ?", sym, d0, d1) for x in gunluk(d) if sym in x["y"]), key=lambda x: -x["ts"])


def aranmis(r: dict) -> List[dict]:
    """Şirketin haber ekranı açıldığında yapılmış aramanın saklanan sonucu; yeni istek yapılmaz."""
    uy = haberad.taniyan(r) if r["kind"] in inst.FOREIGN else None
    out = []
    for (k,) in mdb.tuples("SELECT k FROM kv WHERE k LIKE ? ESCAPE '!'", ":".join(("news:s", r["sym"].replace("_", "!_"), "%"))):
        for x in (cache.read(k) or ([],))[0] or []:
            if x.get("ts") and (uy.uyar(x["title"], x.get("lang") == "tr") and not haberad.sablon(r, x["title"]) if uy else r["sym"] in haberad.semboller(x["title"])):
                out.append(x)
    return out


# --- fiyata bağlama -----------------------------------------------------------------------------------------------------------
def tepki_gunu(ts: float, ds: Sequence[int], kapanis: int = 18, b: Optional[borsa.Borsa] = None) -> Optional[int]:
    """Haberin fiyata yansıyabileceği ilk işlem gününün sırası. Borsa İstanbul'da kapanıştan (18.00) sonra çıkan haber ertesi işlem gününe yazılır;
    döviz ve emtia durmadığı için onlarda gün kaymaz (24). b: yabancı borsada gün ve kapanış oranın saatiyledir; Tokyo İstanbul'da sabah kapanır."""
    t = dt.datetime.fromtimestamp(ts, cal.TZ)
    if b:
        t = borsa.local(b, t)
        ss = borsa.sessions(b, t.date())
        gec = bool(ss) and t >= ss[-1][1]
    else:
        gec = t.hour >= kapanis
    d = tr.ymd(t.date() + dt.timedelta(days=1 if gec else 0))
    i = bisect_left(ds, d)
    return i if i < len(ds) else None


SERT = 2.0          # olağan günlük oynamanın bu kadar katı: sert gün


class Seyir(NamedTuple):
    """Haberin fiyatla karşılaştırılacağı kapanışlar. Hissede getiri, GUN ekranındaki gibi temettü katılarak hesaplanır."""
    d: List[int]
    c: List[float]
    kapanis: int
    b: Optional[borsa.Borsa]
    faiz: bool

    def gun(self, ts: float, st: bool = False, t: str = "") -> Optional[int]:
        """Haberin yansıyabileceği işlem gününün sırası. st: saati bilinmiyor, o gün (tatilse ertesi işlem günü) sayılır. t: başlık.
        Kapanıştan sonra çıkıp fiyatın yaptığını anlatan yazı (“Why Tesla stock plunged today”), biten gün aynı yönde sert oynadıysa o günündür, ertesi günün nedeni değildir."""
        i = bisect_left(self.d, _gun(ts)) if st else tepki_gunu(ts, self.d, self.kapanis, self.b)
        i = len(self.d) if i is None else i
        if t and not st and i > 1 and self._bitti(ts, i - 1) and _yaptigi(t) * (self.z(i - 1) or 0) >= SERT:
            i -= 1
        return i if 0 < i < len(self.d) else None          # ilk günün öncesi bilinmez

    def _bitti(self, ts: float, i: int) -> bool:
        """An, i. günün kapanışıyla sonraki açılış arasında mı? Durmayan piyasada (döviz, emtia) böyle bir aralık yoktur."""
        t = dt.datetime.fromtimestamp(ts, cal.TZ)
        if not self.b and self.kapanis == 24:
            return False
        ss = (lambda g: [cal.session(g)] if cal.is_trading_day(g) else []) if not self.b else lambda g: [(a.time(), k.time()) for a, k in borsa.sessions(self.b, g)]          # type: ignore[arg-type]
        t = borsa.local(self.b, t) if self.b else t
        g = t.date()
        v = ss(g)
        if not v or t.time() < v[0][0]:          # bugünün seansı açılmadı: son biten seans
            g = next((x for x in (g - dt.timedelta(days=k) for k in range(1, 11)) if ss(x)), g)
        return tr.ymd(g) == self.d[i]

    def fark(self, a: int, i: int) -> Optional[float]:
        x, y = self.c[a], self.c[i]
        return None if x is None or y is None or not self.faiz and not x else (y - x) * 100 if self.faiz else (y / x - 1) * 100

    def p(self, i: int) -> Optional[float]:
        """O günün getirisi, %; faizde baz puan"""
        return self.fark(i - 1, i) if i else None

    def olagan(self, i: int) -> Optional[float]:
        """Önceki 60 işlem gününde günlük değişimin standart sapması: fiyatın olağan günlük oynaması. En az 20 gün ister (GUN ile aynı kural)."""
        v = [x for x in (self.p(k) for k in range(max(1, i - 61), i)) if x is not None]
        return stats.stdev(v) if len(v) >= 20 else None

    def z(self, i: int) -> Optional[float]:
        p, s = self.p(i), self.olagan(i)
        return p / s if p is not None and s else None

    def bu(self, i: int) -> Optional[float]:
        """Haberden önceki kapanıştan son kapanışa"""
        return self.fark(i - 1, len(self.d) - 1)


_CANLI = re.compile(r"\b(?:as it happened|business live|markets? wrap|today|this week|bugun|gunu .{0,20}kapat)")
_ONCEDEN = re.compile(r"\b(?:pre-?market|after.?hours|futures|extended trading|vadeli|seans oncesi)")


def _yaptigi(title: str) -> int:
    """Başlık fiyatın yaptığını anlatıyorsa yönü (1, −1), değilse 0. Açılıştan önceki ve kapanıştan sonraki işlemi anlatan (“slides premarket”) sayılmaz."""
    f = _duz(title)
    return yonu(title) if (_PAY.search(f) or _CANLI.search(f)) and not _ONCEDEN.search(f) else 0


def seyir(r: dict, d0: int, b: Optional[borsa.Borsa] = None) -> Optional[Seyir]:
    """d0'dan bu yana kapanışlar, olağan oynama için ondan önceki üç ayla; elde fiyat yoksa None. İndirme başlatmaz. b: yabancı endekste borsası"""
    k = r["kind"]
    a = tr.ymd(tr.to_date(d0) - dt.timedelta(days=100))
    try:
        if k in ("EQ", "ETF", "FON") or k in inst.FOREIGN:
            h = bars.hist(r["sym"], a, adj="split" if k in inst.FOREIGN else "all", fresh=False)
            d, c = h["d"], h["c"]
        else:
            d, c = D.closes(r["sym"], a)
    except (UserError, FetchError):
        return None
    return Seyir(list(d), list(c), 18 if k in ("EQ", "IDX", "ETF", "FON") else 24, borsa.of(r) if k in inst.FOREIGN else b, k == "RT") if len(d) > 1 else None


def saat(ts: float, d: int) -> str:
    """Haberin saati; d'den başka bir gündeyse gün ve ay da yazılır"""
    t = dt.datetime.fromtimestamp(ts, cal.TZ)
    return f"{t:%H:%M}" if tr.ymd(t.date()) == d else f"{tr.day(tr.ymd(t.date()), False)} {t:%H:%M}"


# Sert günün haberi. Yanlış neden göstermek boş bırakmaktan kötüdür: “Tesla ortağı Apple hissesini sattı” Apple'ın düştüğü günün nedeni değildir.
_OLAY = {"en": re.compile(r"\b(?:results?|sales|deliver(?:y|ies)|guidance|outlook|forecasts?|merger|deals?|talks|bids?|offers?|stake|orders?|contracts?|approv\w+|recalls?|lawsuits?|sue[sd]?|settle\w*|probe|investigat\w+|fine[ds]?|ban(?:s|ned)?|strikes?|job cuts|cuts? .{0,12}jobs|ceo|chief executive|resign\w*|steps? down|"
                          r"appoint\w*|buybacks?|dividends?|downgrad\w+|upgraded|price target|rating|launch(?:es|ed)?|unveil\w*|plants?|factor(?:y|ies)|offering|split|default|prices?)\b"),
         "tr": re.compile(r"\b(?:bilanco|net kar|zarar|satis|siparis|sozlesme|ihale|anlasma|birlesme|satin al|devral|ortaklik|temettu|bedelsiz|bedelli|sermaye|geri alim|hedef fiyat|kredi not|onay|dava|ceza|sorusturma|grev|genel mudur|istifa|atand|trafik sonuc|yolcu sayisi|rekor|beklenti)")}
_PAY = re.compile(r"\b(?:shares?|stock|hisse(?:si|leri|nin|ler)?)\b")
# Başlığın anlattığı şey fiyatı yukarı mı iter, aşağı mı: yükselen hissenin yanına “dava açıldı” yazılmaz
_IYI = re.compile(D._UP.pattern + r"|\b(?:higher|highest|record|rebound\w*|upgraded|beats?|tops|up \d|wins?|won|approv\w+|buybacks?|(?:raises?|lifts?|hikes?) (?:\w+ )?(?:outlook|guidance|forecasts?|dividend|target)|target (?:raised|lifted|hiked)|"
                  r"zirve|tavan|rekor|sozlesme\w* imza|is iliskisi|siparis al|ihale|geri alim|onay|notunu yukselt|kari? art)")
_KOTU = re.compile(D._DN.pattern + r"|\b(?:lower|lowest|crash\w*|collaps\w*|loses?|lost|downgrad\w+|miss(?:es|ed)?|warn\w*|down \d|cuts? (?:\w+ )?(?:outlook|guidance|forecasts?|dividend|target)|target cut|sue[sd]?|lawsuits?|deaths?|killed|probe|investigat\w+|fine[ds]?|recalls?|fraud|"
                   r"scandal|charged|banned|strikes?|weak\w*|halts?|delay\w*|defects?|breach|hack\w*|dip\b|taban\b|dava|ceza|sorusturma|zarar|konkordato|iflas|kaza\b|geri cagir|grev|tedbir|uyari|notunu dusur)")


def yonu(title: str) -> int:
    """1 iyi haber, −1 kötü haber, 0 belli değil ya da ikisi birden"""
    f = _duz(title)
    return bool(_IYI.search(f)) - bool(_KOTU.search(f))


def beta(s: "Seyir", i: int, ig: Dict[int, float]) -> float:
    """Endeks %1 oynadığında hissenin ortalama yüzde kaç oynadığı: i'den önceki 60 işlem gününden. 40 ortak gün yoksa 1. ig: {gün: endeksin değişimi}"""
    v = [(ig[s.d[k]], x) for k in range(max(1, i - 60), i) for x in (s.p(k),) if x is not None and s.d[k] in ig]
    if len(v) < 40:
        return 1.0
    a, b = stats.mean(x for x, _ in v), stats.mean(y for _, y in v)
    u = math.fsum((x - a) ** 2 for x, _ in v)
    return min(3.0, max(0.0, math.fsum((x - a) * (y - b) for x, y in v) / u)) if u else 1.0


def piyasa_payi(s: "Seyir", i: int, ig: Dict[int, float]) -> int:
    """Sert günün hareketi piyasadan mı? 2: hisse piyasayla birlikte gitti, 1: hareketin en az yarısı piyasadan, 0: değil ya da endeks bilinmiyor.
    Piyasanın payı endeksin o günkü değişimidir; endeksten sert oynayan hissede betasıyla çarpılır. Payı en az yarısıysa ve kalan bölüm olağan oynamadan küçükse 2."""
    p, o, x = s.p(i), s.olagan(i), ig.get(s.d[i])
    if not p or not o or not x or p * x < 0:
        return 0
    v = [m for m in (x, beta(s, i, ig) * x) if abs(m) >= abs(p) / 2]
    return 0 if not v else 2 if any(abs(p - m) < o for m in v) else 1


def anlatan(r: dict, K: Sequence[dict], p: float) -> List[dict]:
    """Sert bir günün hareketini anlatabilecek olaylar, en uygunu başta; yoksa boş. Şirkette: başlığın öznesi şirketin kendisi (ya da üç ayrı kaynak yazmış), başlıkta fiyatı etkileyebilecek bir olay var ve
    başlığın yönü fiyatınkine ters değil. Endeks, kur ve emtiada: başlıkta kendisi geçiyor. p: o günkü değişim"""
    sirket = r["kind"] == "EQ" or r["kind"] in inst.FOREIGN
    out = []
    for x in K:
        l, f, y = "tr" if x["l"] == "tr" else "en", _duz(x["t"]), yonu(x["t"])
        if y * p < 0:
            continue
        olay = len({*_GUC[l].findall(f), *_OLAY[l].findall(f)})
        oz = haberad.ozne(x["t"], r["sym"], l) if sirket else r["sym"] in x["y"]
        if olay and (oz or sirket and len(x["s"]) > 2):
            out.append((-(3 * bool(y and _PAY.search(f)) + min(2, olay) + 2 * oz + min(3, len(x["s"]) - 1)), x["ts"], x["u"], x))
    return [x for *_, x in sorted(out, key=lambda x: x[:3])]


def gunun(r: dict, d: int, n: int = 6) -> List[Tuple[str, str, str, str]]:
    """O işlem gününün hareketini anlatabilecek başlıklar: önceki işlem gününün kapanışından o günün kapanışına kadar çıkanlardan şirketin kendisini anlatanlar (anlatan), en uygunu başta.
    [(saat, başlık, kaynak, adres)]; saati bilinmeyende saat boştur, uygunu yoksa liste boştur. Yalnız eldeki kayda bakar, ağa çıkmaz; başlıklar kaynağın sözüdür (çevrilmez)."""
    from ..dil import Ham
    s = seyir(r, d)
    if not s:
        return []
    i = bisect_left(s.d, d)
    p = s.p(i) if i and i < len(s.d) and s.d[i] == d else None
    if not p:
        return []
    son = s.d[i + 1] if i + 1 < len(s.d) else tr.ymd(tr.to_date(d) + dt.timedelta(days=4))          # kapanıştan sonra yazılan da o günü anlatabilir
    xs = [x for x in birlestir(sirketin(r["sym"], s.d[i - 1], son), aranmis(r)) if not x.get("r") and not sirket_disi(x["title"]) and s.gun(x["ts"], saatsiz(x), x["title"]) == i]
    return [("" if x["st"] else saat(x["ts"], d), Ham(x["t"]), Ham(x["s"][0][0]), x["u"]) for x in anlatan(r, kume(xs), p)[:n]]


def birlestir(*ls: Optional[Sequence[dict]]) -> List[dict]:
    """Aynı haberin iki yoldan gelen kaydını teke indirir: kaynak ve başlık aynıysa."""
    seen, out = set(), []
    for v in ls:
        for x in v or []:
            k = (tr.fold(yayin(x["name"])), tr.fold(x["title"])[:70])
            if x["ts"] and k not in seen:
                seen.add(k)
                out.append(x)
    return sorted(out, key=lambda x: -x["ts"])


# --- ne konuşuluyor -----------------------------------------------------------------------------------------------------------
class Konu(NamedTuple):
    k: str                         # N k=petrol
    ad: str
    tr: Pattern
    en: Pattern

    def var(self, x: dict) -> bool:
        return bool((self.tr if x.get("lang") == "tr" else self.en).search(_duz(x["title"])))


KONULAR = [Konu(k, ad, re.compile(rf"\b(?:{a})"), re.compile(rf"\b(?:{b})\b")) for k, ad, a, b in (
    ("faiz", "Faiz ve merkez bankaları", r"faiz|merkez bankas|para politikas|(?:fed|ecb|tcmb|boj)\b", r"interest rates?|rate (?:cut|hike|rise|decision)s?|central bank\w*|federal reserve|fed|ecb|bank of (?:england|japan)|monetary policy|powell|lagarde"),
    ("enflasyon", "Enflasyon ve zamlar", r"(?:dez)?enflasyon|tufe\b|fiyat artis|zam\b|zamm|hayat pahal", r"inflation\w*|consumer prices|price (?:increases|rises)|cost of living"),
    ("ticaret", "Ticaret ve gümrük", r"gumruk|ticaret (?:savas|ateskes|anlasma)|tarife\b|tarifeler|made (?:in|with) e|dis ticaret|ihracat|ithalat", r"tariffs?|trade (?:truce|war|deal|blacklist|talks|curbs)|exports?|export (?:controls?|bills?)|imports?"),
    ("cip", "Çip ve yapay zekâ", r"cip\b|cipl|cipi|yapay zek|veri merkez|openai|nvidia", r"chips?|chipmakers?|semiconductors?|ai|artificial intelligence|data cent(?:er|re)s?|openai|anthropic|nvidia"),
    ("petrol", "Petrol ve enerji", r"petrol|dogal ?gaz|benzin|motorin|akaryakit|elektrik (?:fiyat|fatura|uretim|piyasa)|opec|brent", r"oil|crude|opec|natural gas|diesel|petrol prices|tankers?|energy (?:firms|prices|bills)"),
    ("altin", "Altın ve değerli maden", r"altin(?!a\b|da kal| kiz)|gumus|ons\b|platin", r"gold|silver|platinum|precious metals?"),
    ("kripto", "Kripto para", r"kripto|bitcoin|ethereum|stabil", r"crypto\w*|bitcoin|ethereum|stablecoins?"),
    ("borsa", "Borsalar", r"borsa|bist\b|hisse(?!di)|wall street|nasdaq|halka arz", r"wall street|stock markets?|stocks|shares|ftse|nasdaq|s&p 500|dow|nikkei|ipos?"),
    ("doviz", "Döviz", r"dolar|doviz|euro(?!luk| bolgesi| bond)|sterlin|yuan|kur\b", r"dollar|sterling|euro|yen|yuan|renminbi|currenc(?:y|ies)"),
    ("konut", "Konut ve inşaat", r"konut|kira\b|kiral|ipotek|toki\b|insaat|kentsel donusum", r"house prices|housing|property market|mortgages?|rents?|homes|homebuilders?"),
    ("ucret", "Ücret ve istihdam", r"asgari ucret|issizlik|istihdam|maas|isci|emekli|ucretli", r"jobs?|wages?|unemployment|layoffs|workers|hiring|payrolls?|workforce"),
    ("tuketim", "Alışveriş ve tüketim", r"tuketici|perakende|magaza|alisveris|market (?:raf|fiyat)", r"shoppers?|shopping|retail\w*|consumers?|boxing day|spending"),
    ("butce", "Bütçe ve vergi", r"butce|vergi|kdv\b|otv\b|hazine|borclan", r"budget|tax(?:es)?|borrow(?:s|ed|ing)|deficit|public debt|fiscal"),
    ("birlesme", "Satın alma ve birleşme", r"satin al(?!ma gucu)|birlesm|devral|ortak girisim", r"takeover|mergers?|acqui\w+|buyout|stake|bid"),
    ("oto", "Otomotiv", r"otomotiv|otomobil|elektrikli arac|araclar?\b|ikinci el", r"cars?|carmakers?|automakers?|electric vehicles?|evs?"),
    ("tarim", "Tarım ve gıda", r"tarim|gida|bugday|ciftci|hasat|hayvancilik|findik|cay\b", r"farm\w*|food (?:prices|supply)|wheat|coffee|cocoa|supermarkets?"),
    ("siber", "Siber saldırı", r"siber|hack\w*", r"cyber\W?\s?attacks?|cyber\w*|hack\w*"),
    ("savas", "Savaş ve yaptırımlar", r"savas|yaptirim|iran\b|ukrayna|rusya|abluka", r"war|sanctions?|blockade|iran|iran's|ukraine|russian?|gulf|drones?"),
    ("turizm", "Turizm ve ulaşım", r"turizm|turist|havayolu|havaliman|ucak|otel|demiryol|hizli tren", r"airlines?|tourism|travel|airports?|flights?|rail|eurostar"))]
KONU = {x.k: x for x in KONULAR}


class Gundem(NamedTuple):
    k: str                         # konu ya da sembol
    ad: str
    n: int                         # son 24 saatte başlık
    ks: int                        # kaç ayrı kaynakta
    kat: Optional[float]           # bütün haberler içindeki payı, önceki günlerdeki payının kaç katı
    t: str                         # en çok kaynağın yazdığı başlık
    u: str                         # onun adresi
    cmd: str
    saat: int                      # kaç saate bakıldı: 24, haber azsa (hafta sonu, bayram) 72


def konular(n: int = 5, l: str = "", xs: Optional[Sequence[dict]] = None, now: Optional[float] = None) -> List[Gundem]:
    """Son 24 saatte (haber azsa üç günde) en çok yazılan konular ve şirketler. Sıra, başlık sayısı ile olağandan ne kadar çok yazıldığına bakar; aynı başlık iki konuyu birden öne çıkarmasın diye ikincisinde yarım sayılır.
    l: "tr" ya da "en", yalnız o dilin kaynakları."""
    from ..dil import Ham
    now = now or time.time()
    xs = [x for x in (havuz()[0] if xs is None else xs) if not x.get("r") and x["src"] not in news.KURUM and (not l or x["lang"] == l)]
    saat_ = 24 if sum(1 for x in xs if now - x["ts"] < 86400) >= 25 else 72
    yeni = [x for x in xs if now - x["ts"] < saat_ * 3600]
    eski = [x for x in xs if saat_ * 3600 <= now - x["ts"]]
    gun_ = (now - min((x["ts"] for x in eski), default=now) - saat_ * 3600) / 86400
    if len(yeni) < 10:
        return []
    aday: Dict[str, Tuple[str, str, List[dict], int]] = {}
    for o in KONULAR:
        v = [x for x in yeni if o.var(x)]
        if len(v) >= 3:
            aday[o.k] = (o.ad, "N k=" + o.k, v, sum(1 for x in eski if o.var(x)))
    sir: Dict[str, List[dict]] = {}
    for x in yeni:
        for k in _y(x):
            if k.startswith(("EQ:", "US:", "INT:")):
                sir.setdefault(k, []).append(x)
    for k, v in sir.items():
        r = inst.find(k) if len({yayin(x["name"]) for x in v}) >= 3 else None
        if r:
            aday[k] = (Ham(haberad.taniyan(r).adlar[0] if r["kind"] in inst.FOREIGN else haberad.kisa(r["name"] or r["code"])), k + " N", v, sum(1 for x in eski if k in _y(x)))
    out: List[Gundem] = []
    gorulen: set = set()
    while aday and len(out) < n:
        def puan(k: str) -> float:
            _, _, v, e = aday[k]
            a = math.fsum(0.5 if x["url"] in gorulen else 1 for x in v)
            kat = (len(v) / len(yeni)) / max(e / len(eski), 0.5 / len(eski)) if len(eski) >= 100 and gun_ >= 2 else 1
            return a * min(3.0, max(0.5, kat)) ** 0.7
        k = max(aday, key=lambda k: (puan(k), k))
        ad, cmd, v, e = aday.pop(k)
        kat = (len(v) / len(yeni)) / (e / len(eski)) if len(eski) >= 100 and gun_ >= 2 and e >= 3 else None
        gorulen.update(x["url"] for x in v)
        t = max(kume(v), key=lambda x: (len(x["s"]), len(set(_GUC["tr" if x["l"] == "tr" else "en"].findall(_duz(x["t"])))), x["ts"]))
        out.append(Gundem(k, ad, len(v), len({yayin(x["name"]) for x in v}), kat, Ham(t["t"]), t["u"], cmd, saat_))
    return out

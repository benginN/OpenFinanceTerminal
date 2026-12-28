"""Dünya borsa fonları: dizin ve Türkçe sınıflama, elle seçilmiş liste (config/etf.csv), toplu fiyat ve bir yıllık geçmiş, dönem getirileri.

Dizin FinanceDatabase'in fon dosyasıdır (MIT). ABD'dekiler var olan US satırlarına bağlanır; Avrupa'dakiler (UCITS) INT türünde, ayrı bir
grupta (inst.grp = GRP) durur. Hisse listeleri, borsa özetleri ve genişlik grubu borsa kimliği olan satırları okur, bu yüzden fonlar oralara girmez.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import re
import threading
import time
import zlib
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import bus, cache, cal, errors, health, paths, tr
from ..core.db import mdb
from ..core.errors import FetchError
from ..core.log import log
from ..sources import cnbc, findb_etf, yahoo
from . import bars, borsa, dunya as D, fund, inst, market, quotes, stats, yurtdisi

CLASSES = {"ulke": "Ülke ve bölge", "faktor": "Büyüklük ve faktör", "sektor": "Sektör", "tema": "Tema", "tahvil": "Tahvil", "emtia": "Emtia", "doviz": "Döviz", "kripto": "Kripto",
           "opsiyon": "Tamponlu ve prim gelirli", "karma": "Karma ve alternatif", "kaldirac": "Kaldıraçlı ve ters"}
MAT = ("0–1 yıl", "1–3 yıl", "3–7 yıl", "7–10 yıl", "10–20 yıl", "20+ yıl")
GRP = "Dünya fonu"                                   # inst.grp: ABD dışında işlem gören fon
ABD = ("ABD fonu", "ETF", "ABD sektörleri")          # ABD'de işlem gören fonların grupları: Nasdaq dizininden gelenler ve config/dunya.csv'dekiler
M = "ETF"                                            # wser.m: seçilmiş fonların kapanışları hisselerinkinden ayrı durur
Kural = List[Tuple[str, "re.Pattern[str]"]]


# --- sınıflama ---------------------------------------------------------------------------------------------------------
# Kaynağın kategorisi güvenilmez (VXX “Equities”, DXJ “Derivatives”); önce fonun adına bakılır, kategori son çaredir.
def _kural(s: str) -> Kural:
    """Satır başına “Türkçe ad = desen”; desen sözcük başında aranır, sıra önemlidir."""
    return [(a, re.compile(rf"\b(?:{b})", re.I)) for a, b in (x.strip().split(" = ", 1) for x in s.strip().splitlines())]


_TEMA = _kural(r"""
    Kripto şirketleri = blockchain|(?:bitcoin|crypto\w*|digital assets?)(?: &| and)? (?:min(?:er|ing)|industry|thematic|econom|ecosystem|equit|compan|innovat|treasury|infrastructure|adopt|stocks?|proxy)|stablecoin|tokeniz|digital transformation|bitcoin standard corp|on-?chain
    Yarı iletken = semiconductor|semis\b|chip(?:s|makers?)?\b|memory\b|power ?semi|mlcc\b
    Kuantum = quantum
    Siber güvenlik = cyber(?! hornet)|digital security
    Robotik = robot|automation|humanoid|physical ai
    Yapay zekâ = artificial intelligence|a\.?i\.?\b(?!-| (?:managed|powered|enhanced|driven|funds))|generative|machine learning|big data|agentic|openai|\w*ai lab\b
    Yazılım ve bulut = software|(?:neo)?cloud|saas\b
    Veri merkezi ve ağ = data cent|digital infrastructure|5g\b|connectivity|networking|cell tower|data & infrastructure|photonic|optical
    Finansal teknoloji = fintech|financial tech|pay later|(?:digital|mobile|electronic) pay|paytech|innovative transaction
    İnternet = internet|e-?commerce|online retail|social media|metaverse
    Oyun = video gam|e-?sports|(?:media and )?gaming (?!& leis)
    Şans oyunları = casino|(?:sports )?betting|i-?gaming|vice\b
    Güneş enerjisi = solar\b
    Nükleer ve uranyum = uranium|nuclear
    Temiz enerji = clean energy|renewable|wind energy|hydrogen|alternative energy|clean edge green|wilderhill|energy transition|green energy|clean ?tech|clean technology|hydro\b|low carbon energy|clean(?:er)? planet
    Elektrik şebekesi = (?:smart )?grid\b|power (?:equity|ecosystem)|electrification|electric(?:al)? (?:infrastructure|power)|power (?:grid|infrastructure)
    Batarya ve elektrikli araç = lithium|batter(?:y|ies)|electric vehicle|autonomous|self-driving|future mobility|smart mobility|ev\b|smart transport
    Kritik mineraller = rare earth|critical (?:material|mineral|metal)|strategic metals? (?:&|and|min|equit)|disruptive material|nickel min|energy transition material|green metal
    Altın madencileri = (?:junior )?gold (?:min(?:er|ing)|equit|produc|explor|& silver min|and silver min|bugs)|precious metals? (?:min|equit)|gold stock
    Gümüş madencileri = silver(?: &| and)?(?: \w+){0,2} min
    Bakır madencileri = copper (?:min|& metals|equit)|junior copper
    Maden ve metal = metals? (?:&|and) mining|mining|steel|miners|metal(?:s|)? (?:producers|equit)
    Savunma ve havacılık = aerospace|defen[sc]e\b|military|nato\b|drone|national security|battle|war(?:fare)?\b|future security
    Uzay = space\b|satellite
    Genetik = genom|gene(?:tic)?\b|crispr|immun
    Biyoteknoloji = bio-?tech
    İlaç = pharma|drug|obesity|glp-1|weight loss
    Tıbbi cihaz ve sağlık teknolojisi = medical (?:device|equip|tech|break)|medtech|telemedicine|digital health|health ?tech|longevity|aging|healthcare innovation|cancer|oncology|neuro|life sciences?
    Kenevir = cannabis|marijuana|psychedelic|alternative harvest|hemp
    Konut yapımı = home ?build|home construct|homes?\b|housing|building & construction
    Bankalar = bank(?:s|ing)?\b(?! loan)
    Sigorta = insurance|insurers
    Özel kredi ve BDC = bdc\b|business development|private credit(?! clo)
    Sermaye piyasaları = broker|capital markets|securities exchanges|pe/vc\b|private equity|alternative asset manag
    Petrol hizmetleri = oil (?:&|and) gas (?:equip|serv)|oil (?:equip|serv)|oilfield|drill
    Petrol ve gaz üretimi = oil (?:&|and) gas|exploration|natural gas (?:equit|produc|revere)|u\.s\. natural gas etf
    Enerji altyapısı = mlps?\b|midstream|pipeline|energy infrastructure|energy (?:&|and) infrastructure
    Su = water
    Altyapı = infrastructure|industrial renaissance|reshoring|supply chain|american manufactur|smart cities
    Tarım şirketleri = agri\w*|farm|food
    Kereste = timber|forest
    Havayolu ve seyahat = airlines?|travel|jets\b|hotel|cruise|leisure|vacation
    Taşımacılık = transport|shipping|logistics|freight|railroad
    Lüks = luxury
    Perakende = retail
    Medya ve eğlence = entertain|streaming|sports?\b|music|media
    Gerçek varlıklar = real assets?
    Halka arz = ipos?\b|spac\b|spin-?off|u\.s\. equity opportunit
    Yenilikçi şirketler = 3d printing|digitali[sz]ation|innovat(?!ion[- ]100|or )|disrupt|next[- ]?gen|moonshot|ark\b|exponential|future (?:tech|gen|innov|trend)|transformat|megatrend|thematic|tech(?:nology)? titans|magnificent|fang\b|big tech|mag ?7
    Sıra dışı stratejiler = congress|politic|democrat|republican|insider|buzz\b|meme|sentiment|guru|activist|founder|ceo|military spouse|billionaire
""")
_GENIS = ("Altyapı", "Yenilikçi şirketler", "Medya ve eğlence", "Sıra dışı stratejiler", "Gerçek varlıklar", "Sermaye piyasaları")          # adında ülke ya da sektör de geçiyorsa o öne geçer
_YAYGIN = ("Yenilikçi şirketler", "Sıra dışı stratejiler")          # kaynağın sektörü biliniyorsa o daha çok şey söyler
_SEKTOR = _kural(r"""
    Gayrimenkul = real estate|realty|reits?\b|propert(?:y|ies)
    Teknoloji = technolog|information tech|tech\b
    Finans = financials?\b|financial serv
    Sağlık = health|medicine
    Enerji = energy|oil\b|petroleum
    Sanayi = industrials?\b
    Malzeme = materials?\b|chemical|natural resources|resources\b
    Kamu hizmetleri = utilit
    İletişim = communicat|telecom
    Temel tüketim = consumer staples|staples
    Döngüsel tüketim = consumer discretionary|consumer cycl|consumer
""")
_GICS = {"Information Technology": "Teknoloji", "Financials": "Finans", "Health Care": "Sağlık", "Energy": "Enerji", "Industrials": "Sanayi", "Materials": "Malzeme", "Utilities": "Kamu hizmetleri", "Real Estate": "Gayrimenkul",
         "Communication Services": "İletişim", "Consumer Staples": "Temel tüketim", "Consumer Discretionary": "Döngüsel tüketim"}
_ULKE = _kural(r"""
    Çin dışı gelişen ülkeler = emerging markets? ex|em ex
    Japonya hariç Asya = (?:asia|pacific)[\w ]* ex
    Türkiye = turkey|türkiye|turkiye
    Çin = china|chinese|csi \d+|a-shares|dragons?\b
    Hong Kong = hong kong|hang seng
    Hindistan = india\b|nifty
    Japonya = japan\w*|nikkei|topix|jpx
    Güney Kore = (?:south )?korea|kospi|(?:samsung|hyundai|sk) group
    Tayvan = taiwan
    Almanya = germany|dax\b|german
    Fransa = france|cac 40
    İngiltere = united kingdom|u\.?k\.?\b|ftse 100\b|british
    İtalya = italy|ftse mib
    İspanya = spain|ibex
    Hollanda = netherlands|aex\b
    İsviçre = switzerland|swiss
    İsveç = sweden
    Norveç = norway
    Danimarka = denmark
    Finlandiya = finland
    Belçika = belgium
    Avusturya = austria\b
    İrlanda = ireland
    Polonya = poland
    Yunanistan = greece
    İsrail = israel
    Güney Afrika = south africa
    Suudi Arabistan = saudi
    BAE = uae\b|united arab|dubai
    Katar = qatar
    Kuveyt = kuwait
    Mısır = egypt
    Singapur = singapore
    Malezya = malaysia
    Tayland = thailand
    Endonezya = indonesia
    Filipinler = philippines
    Vietnam = vietnam
    Pakistan = pakistan
    Avustralya = australia
    Yeni Zelanda = new zealand
    Kanada = canada|canadian
    Meksika = mexico
    Brezilya = brazil
    Arjantin = argentina
    Şili = chile
    Kolombiya = colombia
    Peru = peru
    Latin Amerika = latin america
    Afrika = africa
    Orta Doğu = middle east|gulf|gcc\b
    Kuzey Avrupa = nordic|scandinav
    Avro bölgesi = euro ?zone|emu\b|euro stoxx
    Avrupa = europe\w*|stoxx(?! global)
    Öncü ülkeler = frontier
    Asya = asia\w*|asean|pacific
    Gelişen ülkeler = emerging|em\b|bric?\b|developing
    ABD dışı dünya = international|intl|foreign|ex[- ]?u\.?s\.?\w*|eafe|non-u\.?s|developed (?:markets|international|ex)|overseas|adrs?\b
    Dünya = global|world|acwi|all[- ]country|worldwide|kokusai
""")
_FAKTOR = _kural(r"""
    Değer temelli (ESG, inanç) = esg\w*|sustainab|sri\b|climate|carbon|catholic|sharia\w*|halal|faith|biblical|responsib|impact|gender|diversity|paris|fossil|vegan|human rights|freedom|net zero|environment|truth social|patriot|maga\b|conservative values
    Yüksek beta = high beta
    Temettü = (?:super)?dividend|div\b|aristocrat|equity income|yield equity|shareholder yield|high income equit|income equit|yield\b|income\b|sectors? dogs|high div
    Nakit akışı ve geri alım = cash (?:cow|flow)|free cash|fcf\b|buy-?back|repurchase
    Momentum = momentum|relative strength|trend(?:ing)?\b
    Kalite = quality|wide moat|moat|profitab|compounder|blue chip|fortress|achievers
    Düşük oynaklık = low[- ](?:vol|beta|risk)\w*|min(?:imum)?[- ]vol\w*|managed vol\w*|defensive|volatility (?:weighted|managed)
    Eşit ağırlık = equal[- ](?:sector )?weight
    Değer = value factor
    Çoklu faktör = multi-?factor|multi-?style|factor|fundamental|rafi\b|revenue|smart beta|enhanced|optimi[sz]ed|dynamic|strategic beta|alpha\b|quant|diversified (?:return|alpha)|alphadex
    Küçük şirket = small|russell 2000|bloomberg 2000|micro|s&p 600|smid\b|2500|extended market
    Orta boy şirket = mid[- ]?cap|midcap|s&p 400|mid\b
    Değer = value\b|undervalued|contrarian
    Büyüme = growth|growers|nasdaq[- ]?(?:100|next)|qqq|triple q|innovation[- ]100
    Büyük şirket = large|s&p 500|s&p 100|russell 1000|dow\b|djia|mega|top \d+|\d+ index|u\.s\. (?:core )?(?:equity|stock)|500\b|us equity|msci usa\b(?! \w*factor)|u\.s\. 100\b|u\.s\. 1000\b
    Toplam piyasa = total (?:u\.s\. )?(?:stock )?market|broad market|russell 3000|bloomberg 3000|s&p 1500|composite|total u\.s\.
""")
_TAHVIL = _kural(r"""
    Devlet = floating rate treas|treasury floating
    Belediye = municipal|muni\w*|tax[- ](?:exempt|free|aware)|california|new york
    Enflasyona endeksli = tips\b|inflation[- ](?:protected|linked|indexed)|real return|inflation
    Gelişen ülke = emerging|em (?:usd|local|debt|bond|corp|sovereign|hard)|em\b
    İmtiyazlı hisse = preferred|capital securities
    Dönüştürülebilir = convertible
    İpotek ve varlık teminatlı = mortgage|mbs\b|gnma\b|clos?\b|abs\b|cmbs|securiti[sz]ed|asset[- ]backed|collateralized|structured credit
    Kredi ve değişken faiz = senior loan|bank loan|loans?\b|floating[- ]rate|floater|private credit|variable rate|frn\b
    Yüksek getirili şirket = high[- ]yield|junk|fallen angel|bb\b|b-? rated|ccc\b|speculative|high income (?:bond|corp)
    ABD dışı = (?:international|foreign|ex-u\.?s\w*|non-u\.?s\w*) (?:[\w-]+ ){0,2}(?:treasur|gov|sovereign|corporate|bond|aggregate)
    Devlet = treasur(?:y|ies)|t-?bills?|government|sovereign|agency|govt\b|t-?notes?|zero coupon
    Şirket = corporate|credit|investment[- ]grade|bulletshares|ibonds|corp\b|bbb\b
    ABD dışı = international|ex-u\.?s|non-u\.?s
    Karma tahvil = .
""")
_EMTIA = _kural(r"""
    Kıymetli metal sepeti = gold (?:&|and) silver|precious metals (?:basket|fund|shares)|platinum and pal
    Altın = gold\b|goldmini
    Gümüş = silver
    Platin = platinum
    Paladyum = palladium
    Bakır = copper
    Karbon = carbon|emission|allowance
    Uranyum = uranium
    Doğal gaz = natural gas|nat ?gas
    Petrol = crude|oil\b|brent|wti\b|gasoline|petroleum
    Tarım ürünleri = agricultur\w*|corn|wheat|soybeans?|sugar|coffee|cocoa|grains?|livestock|farm|cotton
    Sanayi metalleri = base metals?|industrial metals?|nickel|alumin|zinc|lithium|(?:strategic|vehicle) metals
    Enerji sepeti = (?:db )?energy
    Geniş emtia sepeti = .
""")
_PARA = _kural(r"""
    Dolar = (?:u\.?s\.? )?dollar index|usd index|u\.s\. dollar|dollar (?:bull|bear)
    Avro = euro\b
    Yen = yen\b|japanese
    Sterlin = pound|sterling|british
    İsviçre frangı = franc|swiss
    Avustralya doları = australian
    Kanada doları = canadian
    Yuan = yuan|renminbi|chinese
    Gelişen ülke paraları = emerging
    Para sepeti = .
""")
_KRIPTO = _kural(r"""
    Kripto sepeti = bitcoin (?:&|and|plus) ether\w*|ether\w* (?:&|and) bitcoin|bitwise 10
    Bitcoin = bitcoin|btc\b
    Ether = ether(?:eum)?\b|eth\b
    Solana = solana|sol\b
    XRP = xrp\b|ripple
    Kripto sepeti = crypto|coindesk|digital
    Öteki kripto = .
""")
_COIN = re.compile(r"\b(?:bitcoin|btc\b|ether(?:eum)?\b|eth\b|solana|xrp\b|dogecoin|doge\b|litecoin|hedera|avalanche|avax\b|chainlink|polkadot|cardano|stellar|sui\b|hyperliquid|tron\b|aptos|zcash|canton network|bittensor|near protocol|bonk|bnb\b|sol \+|stak(?:ed|ing) \w{2,5}\b|hbar\b|bitwise near\b|crypto\w*|coindesk|digital large cap|digital assets?)", re.I)
_OPS = re.compile(r"\b(?:buffer|defined (?:outcome|protection|risk|wealth|income)|income boost|covered[- ]call|(?:equity )?premium (?:income|yield|strategy|generat)|option|buy-?write|put-?write|collar|accelerat|structured (?:outcome|alt)|autocall|0dte|yieldmax|yieldboost|managed floor|tail (?:risk|etf)|downside|barrier|"
                  r"target (?:income|1\d|2\d|30)\b|weekly distribution|enhanced (?:income|yield|dividend income)|dual directional|income blast|overwrite|derivative income|put spread|overlay|income advantage|hedged advantage|high income etf|income max|convexity|swan sos|protective|(?<!inflation-)(?<!inflation )protected|risk managed|call writ|uncapped|floor\d*\b|"
                  r"premium\+?|rex \w+ (?:& innovation )?growth & income|crypto income|structured gold|(?:nicholas (?!fixed)|xfunds |salient enhanced )[\w& ]*income|(?<!core )plus income|daily income|yield enhanced (?:equity|gold))", re.I)
_BUF = re.compile(r"\b(?:buffer|defined (?:outcome|protection|risk|wealth)|structured (?:outcome|alt)|floor|swan sos|downside|protect|tail|hedged equity|collar|uncapped|barrier|laddered overlay|accelerat|dual directional|convexity)", re.I)
_BOND = re.compile(r"\b(?:bonds?\b|treasur|t-?bills?\b|municipal|muni\w*\b|clos?\b|aggregate|high[- ]yield (?!equit|div|low|stock)|corporate|floating[- ]rate|senior loan|bank loan|mortgage|mbs\b|tips\b|inflation-protected|fixed[- ]income|ultra[- ]?short|short[- ](?:term|duration|maturity)|bulletshares|ibonds|convertible|"
                   r"preferred|securitized|credit\b|loans?\b|money market|zero coupon|cash management|sofr\b|month box\b|tax[- ](?:exempt|free)|debt\b|sukuk|investment grade|multisector|core plus|core income)", re.I)
_NOBOND = re.compile(r"\b(?:equit|stocks?\b|dividend|corporate (?:culture|leaders)|credit suisse|bank credit)", re.I)
_ALT = _kural(r"""
    Oynaklık (VIX) = vix\b|volatility futures|long vol\b
    Yönetilen vadeli işlemler = managed futures|trend[- ]following|cta\b|systematic macro|global macro
    Varlık dağılımı = return stacked|efficient (?:core|gold|tips)
    Uzun-kısa ve nötr = long[/\- ]short|market neutral|anti-beta|absolute return|hedge (?:fund|replic|multi)|merger|arbitrage|event[- ]driven|multi-?strategy|uncorrelated|130/30
    Taktik ve rotasyon = tactical|rotation|trendpilot|adaptive|dynamic allocation|ned davis
    Varlık dağılımı = (?<!capital )(?<!factor )allocation|target (?:date|risk|retirement|\d{4})|multi-?asset|balanced|\d0/\d0\b|risk parity|retirement|lifecycle|diversified (?:income|portfolio|asset)|all[- ]weather|permanent|stacked|handl\b|blackswan
    Uzun-kısa ve nötr = alternatives?\b
    Tek hisse, kur korumalı = [\w. ]*adrhedged
""")
_LEV = re.compile(r"(?<![\w.])([-–]?\d(?:\.\d{1,2})?)\s?x\b", re.I)
_SHORT = re.compile(r"\b(?:ultrapro short|ultrashort|inverse|bear\b(?! hedge)|short(?![- ](?:term|dur|mat|dat|treas|hor|int|bond|muni|corp|gov|inc)))", re.I)
_LS = re.compile(r"long[/\- ]+short|ultra[- ]short|enhanced short|short (?:treasury|investment|term)", re.I)
_METAL = re.compile(r"\b(?:gold|silver|platinum|palladium|copper|crude|oil|natural gas|commodity|uranium)\b", re.I)
_NOMETAL = re.compile(r"\bmin(?:er|ing)|equit|explor|&|\bandb", re.I)
_ENDEKS = re.compile(r"\b(?:s&p|qqqs?\b|triple q|nasdaq|dow\b|russell|(?:mid|small|large|mega)[- ]?cap|msci|innovation[- ]100|spy\b|iwm\b|high beta|total market|top \d+|fang|magnificent|momentum|dividend|value|growth|quality|equity)", re.I)
_GURULTU = re.compile(r"\bglobal x\b|\binfrastructure capital\b|\bdow jones(?= industrial average)|(?<=dow jones )industrial average|\bu\.s\. global (?=jets|go |sea|tech|investors)|\b(?:applied|change) finance\b|\bex[- ](?!u\.?s|china|japan|state|north|em\b)[\w\- ]{2,12}?(?=\s+(?:etf|fund)\b|$)", re.I)


def leverage(name: str, issuer: str = "", group: str = "") -> Optional[float]:
    """Günlük hedefin katı: 3, −1, 1,5; olağan fonda None. ProShares katı adında rakamla yazmaz."""
    n = name.replace("−", "-")
    m = _LEV.search(re.sub(r"\b(?:daily leveraged|double (?=long|short))", "2x ", n, flags=re.I))
    neg = bool(_SHORT.search(_LS.sub(" ", n)))
    if not m and re.search(r"\bvix\b", n, re.I) and re.search(r"proshares|ultra", n, re.I):                      # oynaklık fonlarının katı 2018'den beri düşüktür
        return 1.5 if re.search(r"\bultra\b", n, re.I) else -0.5 if neg else None
    if m:
        k = abs(float(m.group(1).replace("–", "-")))
        if 0 < k <= 5 and (k != 1 or neg):
            return -k if neg or m.group(1)[0] in "-–" else k
    if re.search(r"\bultrapro\b", n, re.I):
        return -3.0 if neg else 3.0
    if "ProShares" in n and re.search(r"\bultra(?:short)?\b(?! short)", n, re.I):
        return -2.0 if neg else 2.0
    if re.search(r"\bweeklypay\b", n, re.I):
        return 1.2
    if neg and (re.search(r"\bproshares short\b|\binverse\b|\bbear\b(?! (?:market|hedge))", n, re.I) or group == "Derivatives" and re.search(r"\bshort\b", n, re.I) and not _OPS.search(n)):
        return -1.0
    return None


def _first(rules: Kural, s: str) -> str:
    return next((a for a, p in rules if p.search(s)), "")


_YEAR = re.compile(r"(?<!\d)(20[2-5]\d)(?!\d)")
_SAYI = {w: str(i) for i, w in ((1, "one"), (2, "two"), (3, "three"), (5, "five"), (6, "six"), (7, "seven"), (10, "ten"), (12, "twelve"), (20, "twenty"), (30, "thirty"))}


def maturity(name: str, year: float = 0) -> Optional[int]:
    """Fonun adındaki vadeden MAT sırası; adından anlaşılmıyorsa None. Vadesi belli yıl olan fonda (iBonds 2030) kalan süre esastır."""
    n = re.sub(r"\b(%s)(?=[- ](?:month|year))" % "|".join(_SAYI), lambda m: _SAYI[m.group(1)], name.lower().replace("–", "-").replace("  ", "+ "))
    m = re.search(r"(\d+)\s?(?:-|to)\s?(\d+)[- +]*(month|mo\b|year|yr|y\b)", n)
    if m:
        a, b = (float(x) / (12 if m.group(3).startswith("mo") else 1) for x in m.group(1, 2))
        k = (a + b) / 2
        return 0 if b <= 1 else 1 if k <= 3 else 2 if k <= 6.5 else 3 if k <= 10 else 4 if k < 20 else 5
    m = re.search(r"(\d+)\s?(\+?)[- ]*(month|mo\b|year|yr|y\b)", n)
    if m and float(m.group(1)) <= 40:
        a = float(m.group(1)) / (12 if m.group(3).startswith("mo") else 1)
        return 0 if a <= 1 else 1 if a <= 3 else 2 if a <= 6 else 3 if a <= 10 and not m.group(2) else 4 if a <= 12 and not m.group(2) else 5
    m = _YEAR.search(n)
    if m:
        d = dt.date.today()
        k = int(m.group(1)) + 0.9 - (year or d.year + d.timetuple().tm_yday / 366)
        return None if k < -1 else 0 if k <= 1 else 1 if k <= 3 else 2 if k <= 7 else 3 if k <= 10 else 4 if k <= 20 else 5
    for p, i in ((r"ultra[- ]?short|money market|t-?bills?\b|overnight|cash\b|enhanced short|floating[- ]rate treas|treasury floating", 0), (r"short[- ](?:term|dur|mat|inter)|limited duration|low duration|short\b", 1), (r"intermediate", 2), (r"extended duration|zero coupon|long[- ](?:term|dur)|long\b", 5)):
        if re.search(p, n):
            return i
    return None


def classify(name: str, group: str = "", category: str = "", issuer: str = "") -> dict:
    """{"s": sınıf, "a": alt sınıf, "v": vade sırası, "k": kaldıraç katı, "b": bölge}; olmayan alan yer almaz."""
    n = " ".join(_GURULTU.sub(" ", name).split())
    k = leverage(name, issuer, group)
    if k is None:
        return _base(n, group, category, issuer)
    if _OPS.search(n) and not _LEV.search(n) and not re.search(r"\bbear\b", n, re.I):                       # YieldMax Short TSLA Option Income
        return dict(_base(n, group, category, issuer), k=k)
    u = _LEV.sub(" ", re.sub(r"\b(?:t-rex|proshares|direxion|ultrapro|ultrashort|ultra|daily|bull|bear|inverse|leveraged|short|long|target|shares|etfs?|etns?)\b", " ", n, flags=re.I))
    x = _base(u, "", "", "")
    a = {"sektor": "Sektör ve tema", "tema": "Sektör ve tema", "ulke": "Ülke endeksi", "tahvil": "Tahvil", "doviz": "Döviz", "kripto": "Kripto"}.get(x["s"])
    a = "Oynaklık" if re.search(r"\bvix\b", n, re.I) else "Emtia" if _METAL.search(u) and not _NOMETAL.search(u) else "Endeks" if _ENDEKS.search(u) and a != "Ülke endeksi" and x.get("a") not in _HARD else a or "Tek hisse"
    return {"s": "kaldirac", "a": a, "k": k}


def _base(n: str, group: str, category: str, issuer: str) -> dict:
    """Kaldıraçtan bağımsız sınıf."""
    tema, g = _first(_TEMA, n), group in _GICS
    if (_OPS.search(n) or re.search(r"\bhedged equity\b", n, re.I) and not _first(_ULKE, n)) and not (group == "Fixed Income" and re.search(r"\bpreferred|option-adjusted", n, re.I)):
        return {"s": "opsiyon", "a": "Tamponlu ve korumalı" if _BUF.search(n) else "Prim geliri"}
    if (_COIN.search(n) or issuer in ("21Shares", "Grayscale Investments") and not group) and tema != "Kripto şirketleri" and not re.search(r"\bdebt\b", n, re.I):
        if re.search(r"\b(?:s&p 500|equity|stocks|gold|treasuries|carbon)\b", n, re.I):
            return {"s": "karma", "a": "Varlık dağılımı"}
        return {"s": "kripto", "a": _first(_KRIPTO, n)}
    if group == "Currencies" or re.search(r"currencyshares|dollar (?:index|bull|bear)|\bcurrency (?:strategy|fund|income)|usd index", n, re.I):
        return {"s": "doviz", "a": _first(_PARA, n)}
    alt = _first(_ALT, n)
    if alt and re.search(r"\bstacked|\befficient|\bblackswan|\brisk parity|\bvix\b", n, re.I):
        return {"s": "karma", "a": alt}
    if group == "Commodities" or re.search(r"\b(?:db (?:energy|base metals|gold|silver|oil|agriculture)|physical (?:gold|silver|platinum|palladium|copper)|gold (?:mini)?(?:shares|trust|fund|strategy)|silver (?:trust|shares)|commodit(?:y|ies)|(?:oil|gasoline|copper|natural gas|wheat|corn|soybeans?|sugar|coffee|cocoa) (?:index )?(?:fund|strategy))", n, re.I):
        firma = tema in ("Altyapı", "Gerçek varlıklar", "Altın madencileri", "Gümüş madencileri", "Bakır madencileri", "Maden ve metal", "Nükleer ve uranyum") or tema == "Tarım şirketleri" and not re.search(r"\bdb\b|teucrium|commodit", n, re.I)
        if not firma or re.search(r"\bcommodit", n, re.I) and tema != "Altyapı":
            return {"s": "emtia", "a": _first(_EMTIA, n)}
    bond = group in ("Fixed Income", "Cash") or bool(_BOND.search(n)) and not _NOBOND.search(n) and (not g or "referred" in n)
    if alt and not (bond and (alt in ("Varlık dağılımı", "Taktik ve rotasyon") or not re.search(r"merger|managed fut|long[/ -]short|neutral|multi-?strat", n, re.I))):
        return {"s": "karma", "a": alt}
    if bond:
        v = maturity(n) if group != "Cash" else 0
        a = _first(_TAHVIL, n)
        return dict({"s": "tahvil", "a": "Para piyasası" if group == "Cash" and a != "Devlet" else a}, **({"v": v} if v is not None else {}))
    reg = _first(_ULKE, n)
    b = {"b": reg} if reg else {}
    sec, f = _first(_SEKTOR, n), _first(_FAKTOR, n)
    far = reg and reg not in ("Dünya", "ABD dışı dünya")
    if tema and not (tema in _GENIS and (sec or far) or tema in _YAYGIN and g):
        return dict({"s": "tema", "a": tema}, **b)
    sec = sec or ("" if f or far else _GICS.get(group, ""))
    if sec:
        return dict({"s": "sektor", "a": sec}, **b)
    if reg and reg != "Dünya":
        return {"s": "ulke", "a": reg}
    if tema:
        return {"s": "tema", "a": tema}
    if category == "Emerging Markets":
        return {"s": "ulke", "a": "Gelişen ülkeler"}
    if reg and f in ("", "Büyük şirket", "Toplam piyasa"):
        return {"s": "ulke", "a": "Dünya"}
    if not f and (category == "Allocation" or group == "Alternatives"):
        return {"s": "karma", "a": "Varlık dağılımı" if category == "Allocation" else "Uzun-kısa ve nötr"}
    return dict({"s": "faktor", "a": f or {"Large Cap": "Büyük şirket", "Mid Cap": "Orta boy şirket", "Small Cap": "Küçük şirket", "Micro Cap": "Küçük şirket", "Growth": "Büyüme", "Value": "Değer", "Factors": "Çoklu faktör"}.get(category, "Aktif ve genel hisse")}, **b)


_HARD = {a for a, _ in _TEMA} - set(_GENIS)
_IHRAC = _kural(r"""
    iShares (BlackRock) = blackrock|ishares
    SPDR (State Street) = state street|spdr|ssga
    Vanguard = vanguard
    Invesco = invesco
    JPMorgan = jp ?morgan
    Xtrackers (DWS) = xtrackers|dws\b
    Amundi = amundi|lyxor
    Deutsche Börse Commodities = xetra-gold|deutsche b(?:ö|oe)rse
    L&G = legal & general|l&g\b|lgim
    abrdn = aberdeen|abrdn
    Avantis = avantis
    GraniteShares = graniteshares
    HANetf = hanetf
    First Trust = first trust
    Northern Trust = northern trust
    Hartford = hartford
    ARK = ark\b
    USCF = uscf
    SP Funds = sp funds
    Main Management = main management
    ETF Managers = etf manag
    Western Asset = western asset
    Performance Trust = performance trust
""")
_BOS = set("etf etfs fund funds trust shares share index the etn inc daily class and portfolio strategy active common units of beneficial interest exchange traded us usa new".split())


def _words(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{2,}", s.lower().replace("&", "")) if w not in _BOS}


def better(a: str, b: str, issuer: str = "") -> str:
    """Depodaki ad kesikse ("Global X", "State Street SPDR", "Common units") dizindeki uzunu."""
    cut = b.lower().startswith(a.lower()) and len(b) > len(a) + 4 and not re.search(r"\b(?:etf|etn|fund|trust|shares)$", a, re.I)
    return b if b and (cut or not _words(a) - _words(issuer) - {"state", "street", "spdr"}) else a


def issuer(family: str, name: str = "") -> str:
    """İhraççının kısa adı: “Global X Funds” → Global X. Dizinde aile boşsa fonun adındaki marka."""
    s = _first(_IHRAC, family or name)
    return s or re.sub(r"(?:\s+(?:asset|investments?|management|(?:global |fund )?advis[eo]rs|partners|funds?|etfs?(?: trust)?|corporation))+$", "", family.strip(), flags=re.I)


def same(a: str, b: str) -> bool:
    """İki ad aynı fonu mu anlatıyor? Kapanan fonun kodu başka fona verilebiliyor (SLVY, FLYT); o zaman dizindeki kategori ve tanıtım kullanılmaz."""
    x, y = _words(a), _words(b)
    return not x or not y or bool(x & y)


# --- elle seçilmiş liste -----------------------------------------------------------------------------------------------
class Kart(NamedTuple):
    """config/etf.csv satırı"""
    sym: str
    code: str
    name: str
    s: str
    a: str
    short: str
    index: str
    ccy: str
    m: str
    issuer: str
    dist: str
    isin: str
    text: str
    ord: int


_picks: Tuple[float, Dict[str, Kart]] = (0.0, {})
_done: tuple = ()
_kok: Dict[str, str] = {}                            # eksiz yazılan Avrupa kodu → sembol


def picks() -> Dict[str, Kart]:
    """{sembol: Kart}. Dosya değişince yeniden okunur; okunamayan satır atlanır, geri kalanı çalışır."""
    global _picks
    p = paths.CONFIG / "etf.csv"
    at = p.stat().st_mtime if p.exists() else 0.0
    if at != _picks[0]:
        out: Dict[str, Kart] = {}
        for ln in p.read_text(encoding="utf-8").splitlines() if at else ():
            if not ln.strip() or ln.startswith("#"):
                continue
            x = [y.strip() for y in ln.split(";", 11)]
            if len(x) != 12 or not x[0] or x[2] not in CLASSES or x[7] != "US" and borsa.by_suffix(x[0].rpartition(".")[2]) != x[7]:
                log.warning("config/etf.csv satırı okunamadı, atlandı: %s", ln[:90])
                continue
            sym = ("US:" if x[7] == "US" else "INT:") + x[0]
            out[sym] = Kart(sym, *x, len(out))                                      # type: ignore[arg-type]
        _picks = (at, out)
    return _picks[1]


def is_fund(r: Optional[dict]) -> bool:
    """Yabancı bir borsada işlem gören fon mu?"""
    return bool(r) and (r["kind"] == "INT" and r["grp"] == GRP or r["kind"] == "US" and (r["grp"] in ABD or "fon" in r["meta"]))     # type: ignore[index]


def info(r: dict, P: Optional[Dict[str, Kart]] = None) -> dict:
    """Fonun sınıfı: s sınıf, a alt sınıf, v vade sırası, k günlük hedefin katı, b bölge, i ihraççı; o öteki borsalardaki kodları, n depodaki kesik adın uzunu.
    Seçilmiş fonda dosyadaki sınıf, ötekilerde dizinden gelen; dizin daha inmemişse yalnız adından çıkan.
    P: picks(); binlerce fon art arda sorulurken dosya her birinde yeniden yoklanmasın."""
    k = (picks() if P is None else P).get(r["sym"])
    x = dict(r["meta"].get("fon") or dict(classify(k.name if k else r["name"] or r["code"]), i=issuer("", r["name"] or "")))
    if k:
        v = maturity(k.short.replace("yıl", "year").replace("ay", "month")) if k.s == "tahvil" else None
        x.update(s=k.s, a=k.a, i=k.issuer, **({"v": v} if v is not None else {}))
        if k.s == "kaldirac":
            x["k"] = x.get("k") or leverage(k.name)
    return x


def register() -> int:
    """Listedeki Avrupa fonlarını enstrüman, listenin tamamını kapanış tablosunda satır yapar. Değişen bir şey yoksa yalnız bakar."""
    global _done
    P = picks()
    us = mdb.val("SELECT COUNT(*) FROM inst WHERE kind='US' AND active=1", default=0)
    if _done == (str(mdb.path), _picks[0], us):
        return 0
    have = {s: (i, g, a, n) for s, i, g, a, n in _in("SELECT sym,id,grp,active,name FROM inst WHERE sym IN (%s)", list(P))}
    new = []
    for k in P.values():
        if k.m == "US":
            continue
        h = have.get(k.sym)
        if h and h[1] != GRP and h[2] and not mdb.val("SELECT 1 FROM kv WHERE k=?", "elle:" + k.sym):
            log.warning("%s şirket dizininde de var, fon olarak kaydedilmedi", k.code)
            continue
        if not h or h[1:] != (GRP, 1, k.name):
            old = (inst.get(k.sym) or {}).get("meta") or {}
            new.append({"kind": "INT", "code": k.code, "name": k.name, "ccy": k.ccy, "grp": GRP, "isin": k.isin or None, "meta": {**old, "fon": {**(old.get("fon") or {}), **classify(k.name), "i": k.issuer}}, "alt": f"{k.short} {k.a} fonu etf"})
    if new:
        inst.upsert(new)
        mdb.many("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", [("elle:INT:" + x["code"], time.time()) for x in new])          # şirket dizini yenilenirken kapatılmasın
    ids = {i for s, i, g in _in("SELECT sym,id,grp FROM inst WHERE sym IN (%s)", list(P)) if g == GRP or g in ABD}
    was = {i for i, in mdb.tuples("SELECT inst FROM wser WHERE m=?", M)}
    mdb.many("INSERT INTO wser(inst,m,yh) VALUES(?,?,1) ON CONFLICT(inst) DO UPDATE SET m=excluded.m", [(i, M) for i in ids - was])
    mdb.many("DELETE FROM wser WHERE inst=?", [(i,) for i in was - ids])
    _aliases()
    _done = (str(mdb.path), _picks[0], us)
    return len(new)


def _aliases() -> None:
    """Avrupa fonu eksiz de yazılır: VWCE → VWCE.DE. O kod başka bir enstrümanınsa (SMH, JEDI) yazılan odur."""
    global _kok
    by = {k.code.partition(".")[0]: k.sym for k in picks().values() if k.m != "US"}
    al = {k: s for k, s in inst.ALIAS.items() if _kok.get(k) != s}
    var = {c for c, in _in("SELECT code FROM inst WHERE code IN (%s)", list(by))}
    _kok = {c: s for c, s in by.items() if c not in var and c not in al}
    inst.ALIAS = {**al, **_kok}                              # yerinde değiştirmek, o sırada sözlüğü gezen aramayı bozardı


def _in(sql: str, xs: Sequence, *more) -> List[tuple]:
    """Uzun IN listesi parça parça."""
    return [r for i in range(0, len(xs), 500) for r in mdb.tuples(sql % ",".join("?" * len(xs[i:i + 500])), *xs[i:i + 500], *more)]


def members() -> List[dict]:
    """Seçilmiş fonların enstrüman satırları."""
    register()
    v = inst._ver
    rs: List[dict] = [inst._row(r) for r in mdb.rows("SELECT i.* FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=? AND i.active=1", M)]          # type: ignore[misc]
    with inst._lock:                                         # ardından tek tek sorulacaklar: arkada bir iş işlemciyi tutarken yüzlerce küçük sorgu saniyeler sürer
        if inst._ver == v:                                   # okurken kayıt değiştiyse eskisi belleğe konmaz
            for r in rs:
                inst._cache.setdefault(r["sym"], r)
    return rs


# --- dizin -------------------------------------------------------------------------------------------------------------
ANA = {"DE": "DE", "L": "L", "AS": "AS", "PA": "PA", "MI": "MI", "SW": "SW"}          # aynı fonun gösterilecek öteki kotaları; Almanya'nın bölge borsaları yok sayılır


def directory(ctx=None, raw: Optional[bytes] = None) -> str:
    """Ayda bir: ABD'de işlem gören fonlara sınıf, ihraççı ve tanıtım; seçilmiş Avrupa fonlarına öteki borsalardaki kodları. Yeni enstrüman açmaz."""
    register()
    if ctx:
        ctx.step(0, 2, "fon dizini iniyor")
    b = raw or findb_etf.download()
    by: Dict[str, dict] = {}
    isin: Dict[str, List[str]] = {}
    for x in findb_etf.rows(b):
        by.setdefault(x["symbol"], x)
        if x["isin"]:
            isin.setdefault(x["isin"], []).append(x["symbol"])
    us = mdb.tuples("SELECT id,sym,code,name,grp,meta FROM inst WHERE kind='US' AND active=1")
    if raw is None and sum(1 for r in us if r[4] in ABD and r[2].replace(".", "-") in by) < 0.5 * sum(1 for r in us if r[4] in ABD):
        raise FetchError(errors.CONTRACT, "Fon dizininde ABD fonlarının yarısı bile yok", source="FinanceDatabase")
    mark = _brands((n or "", issuer(x["family"])) for _, _, c, n, g, _ in us for x in (by.get(c.replace(".", "-")),) if x and x["family"] and g in ABD)
    if ctx:
        ctx.step(1, 2, "fonlar sınıflanıyor")
    up, prof, n = [], [], 0
    for i, sym, code, name, g, mt in us:
        x = by.get(code.replace(".", "-"))
        if g not in ABD and not (x and len(_words(name or "") & _words(x["name"])) > 1):                      # hisse listesindeki borsa tahvilleri (VXX, DJP)
            continue
        nm = better(name or "", x["name"], x["family"]) if x else name or code
        if x and not same(nm, x["name"]):
            x = None
        f = classify(nm, x["category_group"], x["category"], x["family"]) if x else classify(nm)
        f["i"] = issuer(x["family"]) if x and x["family"] else issuer("", nm) or mark.get(nm.split(" ")[0].lower(), "")
        if nm != name:
            f["n"] = nm
        old = json.loads(mt) if mt else {}
        n += 1
        if old.get("fon") != f:
            up.append((json.dumps({**old, "fon": f}, ensure_ascii=False), i))
        if x and x["summary"]:
            prof.append((i, _pack(x["summary"])))
    for k in picks().values():
        r = inst.get(k.sym) if k.m != "US" else None
        if not r:
            continue
        x = by.get(k.code) or next((by[c] for c in isin.get(k.isin, ()) if by[c]["summary"]), None)
        o = [c for c in isin.get(k.isin, ()) if c != k.code and c.rpartition(".")[2] in ANA]
        f = {**(r["meta"].get("fon") or {}), **({"o": sorted(o)} if o else {})}
        if f != r["meta"].get("fon"):
            up.append((json.dumps({**r["meta"], "fon": f}, ensure_ascii=False), r["id"]))
        if x and x["summary"]:
            prof.append((r["id"], _pack(x["summary"])))
    mdb.many("UPDATE inst SET meta=? WHERE id=?", up)
    mdb.many("INSERT OR REPLACE INTO wprof(inst,data) VALUES(?,?)", prof)
    inst.clear()
    cache.write("etf:dizin", {"n": n, "at": cal.today()}, "FinanceDatabase")
    return f"{n} ABD fonu sınıflandı, {len(prof)} tanıtım"


def _pack(s: str) -> bytes:
    return zlib.compress(json.dumps({"s": s, "w": "", "c": "", "u": ""}, ensure_ascii=False).encode("utf-8"), 9)


def _brands(xs: Iterable[Tuple[str, str]]) -> Dict[str, str]:
    """Adın ilk sözcüğü → ihraççı: dizinde ailesi yazılmamış fonlar için, en az üç fonda ve onda dokuz tutarlı olan markalar."""
    n: Dict[str, Dict[str, int]] = {}
    for name, iss in xs:
        w = name.split(" ")[0].lower()
        if iss and w:
            q = n.setdefault(w, {})
            q[iss] = q.get(iss, 0) + 1
    return {w: max(q, key=q.get) for w, q in n.items() if sum(q.values()) > 2 and max(q.values()) >= 0.9 * sum(q.values())}                 # type: ignore[arg-type]


# --- kotasyon ve geçmiş ------------------------------------------------------------------------------------------------
_tek = threading.Lock()


def _sirayla(f):
    """Zamanlanmış iş ile açık ekran aynı fonları iki kez indirmesin: bekleyen, sırası gelince yapılmış bulur."""
    @functools.wraps(f)
    def g(*a, **kw):
        with _tek:
            return f(*a, **kw)
    return g


def refresh(rs: List[dict], ctx=None) -> int:
    """Verilen fonların kotasyonu: CNBC, tanımadıkları Yahoo. Biri ayarlardan kapalıysa öteki. Parası kayıttakinden başka gelen satır alınmaz."""
    by: Dict[str, dict] = {}
    for r in rs:
        b = borsa.of(r)
        if b:
            by[yurtdisi.symbols(b, r["code"])[0] or "yh:" + r["code"]] = r
    out, got, now, ks, off = [], set(), time.time(), [k for k in by if not k.startswith("yh:")], False                                      # type: ignore[var-annotated]
    for i in range(0, len(ks), 25):                          # ABD kodlarında kaynak 25'ten uzun listede yavaş
        if ctx:
            ctx.step(i, len(ks), "fon kotasyonları")
        try:
            qs = cnbc.quotes(ks[i:i + 25])
        except errors.Off:
            off = True
            break
        for q in qs:
            r = by.get(q["cs"])
            if r and q["px"] and (not q["ccy"] or q["ccy"] == r["ccy"]):
                got.add(r["id"])
                out.append(yurtdisi.row(r["sym"], q, now))
    quotes._put(out)
    rest = {yurtdisi.symbols(borsa.of(r), r["code"])[1]: [r["sym"]] for r in by.values() if r["id"] not in got}                              # type: ignore[arg-type]
    if ks and not off and len(rest) > max(5, 0.3 * len(by)):             # kaynağın geçici eksiği, Yahoo'ya yığılmasın
        log.info("CNBC %d fonun %d tanesini tanımadı, Yahoo'ya sorulmadı", len(by), len(rest))
        rest = {}
    n = _yahoo({y: s for y, s in rest.items() if y})
    if rest and not (off and health.closed("yahoo")):       # açık olan kaynakların hiçbiri tanımadı: close() günde bir yeniden sorar
        new = {s for s, in _in("SELECT sym FROM quotes WHERE sym IN (%s) AND fetched>=?", [r["sym"] for r in by.values()], now)}
        mdb.many("UPDATE wser SET tried=? WHERE inst=?", [(now, r["id"]) for r in by.values() if r["sym"] not in new])
    if not off:
        mdb.many("UPDATE wser SET cn=? WHERE inst=?", [(1 if r["id"] in got else 0, r["id"]) for r in by.values() if r["id"] in got or rest])
    return len(out) + n


def _yahoo(by: Dict[str, List[str]]) -> int:
    """Az sayıda kod tek tek sorulur: kapanmış ya da kodu değişmiş bir fon ötekilerin fiyatını engellemesin."""
    n, ys = 0, list(by.items())
    for part in (ys[i:i + yahoo.BATCH] for i in range(0, len(ys), yahoo.BATCH)):
        for xs in ([x] for x in part) if len(part) <= 3 else (part,):
            try:
                n += quotes.fetch_yahoo(dict(xs))
            except errors.Off:
                return n
            except FetchError as e:
                if e.kind != errors.NOTFOUND:
                    raise
    return n


def late() -> Dict[str, List[dict]]:
    """Fiyatı kendi borsasının son kapanışından eski olan seçilmiş fonlar, borsa borsa. Kaynakların tanımadığı fon bir gün boyunca sayılmaz."""
    rs, out = members(), {}                                  # type: Tuple[List[dict], Dict[str, List[dict]]]
    seen = dict(_in("SELECT sym,fetched FROM quotes WHERE sym IN (%s)", [r["sym"] for r in rs]))
    skip = {i for i, in mdb.tuples("SELECT inst FROM wser WHERE m=? AND tried>?", M, time.time() - 86400)}
    end = {b: borsa.last_close(borsa.need(b)).timestamp() + 25 * 60 for b in {borsa.of(r).id for r in rs}}                                   # type: ignore[union-attr]
    for r in rs:
        b = borsa.of(r).id                                                                                                                  # type: ignore[union-attr]
        if (seen.get(r["sym"]) or 0) < end[b] and r["id"] not in skip:
            out.setdefault(b, []).append(r)
    return out


@_sirayla
def close(ctx=None) -> str:
    """Son kapanışı alınmamış fonların kotasyonu; ardından kapanışlar seriye eklenir."""
    said = [f"{borsa.need(b).country} {refresh(rs, ctx)}" for b, rs in late().items() if not (ctx and ctx.stopping)]
    if said:
        yurtdisi.append(M)
        bus.publish("quotes", {"g": "etf"})
    return ", ".join(said)


@_sirayla
def history(ctx=None, limit: int = 160) -> Tuple[int, int]:
    """Kapanışı olmayan ya da bölünmeyle geçersizleşen fonların bir yılı; (inen, kalan). limit: çağrı sayısı.
    ABD'dekiler Yahoo'dan yirmişer yirmişer, Avrupa'dakiler fiyatlarıyla aynı kaynaktan, CNBC'den tek tek: Yahoo Avrupa fonlarında borsanın açık olduğu bazı günleri hiç vermiyor
    (18 ve 21 Aralık 2026 hepsinde boş), arada hatalı kapanış da yazıyor. CNBC'nin tanımadığı, kısa verdiği ya da o an veremediği fon Yahoo'dan alınır."""
    if not cache.read("etf:seri"):                           # Avrupa fonlarının serisi önceden Yahoo'dan indiyse bir kez yenilenir
        mdb.ex("UPDATE wser SET at=NULL WHERE m=? AND inst IN (SELECT id FROM inst WHERE kind='INT')", M)
        cache.write("etf:seri", 1)
    todo: Dict[str, List[dict]] = {}
    for r in mdb.rows("SELECT i.*,w.at FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=? AND i.active=1 AND (w.at IS NULL OR w.at<?)", M, time.time() - _TAZE):
        todo.setdefault(borsa.of(r).id, []).append(inst._row(r))                                                                              # type: ignore[union-attr,arg-type]
    parts = [(borsa.need(m), xs[i:i + k]) for m, xs in todo.items() for k in [yahoo.BATCH if m == "US" else 1] for i in range(0, len(xs), k)]
    n, bad, rest = 0, 0, {}                                  # type: Tuple[int, int, Dict[str, List[tuple]]]
    for j, (b, part) in enumerate(parts[:limit]):
        if ctx:
            ctx.step(j, len(parts), f"bir yıllık geçmiş, {b.country}")
            if ctx.stopping:
                break
        if b.id == "US":
            n += _toplu(b, part) + sum(_longer(b, r) for r in part)
            continue
        r, s, err = part[0], ([], []), bad > 2               # type: ignore[var-annotated]
        if not err:                                          # üst üste üç hata: kaynak o an yanıt vermiyor
            try:
                s, bad = _seri(b, r), 0
            except FetchError as e:
                bad, err = bad + 1, True
                log.info("%s geçmişi CNBC'den alınamadı: %s", r["code"], e)
        if s[0] and s[0][0] <= _yil():
            _yaz(r, *s)
            n += 1
        else:
            rest.setdefault(b.id, []).append((r, s, err))
    for m, xs in rest.items():
        if ctx and ctx.stopping:
            break
        for i in range(0, len(xs), yahoo.BATCH):
            n += _toplu(borsa.need(m), [r for r, _, _ in xs[i:i + yahoo.BATCH]])
        for r, s, err in xs:
            d = yurtdisi.closes(r["sym"])[0]
            if len(s[0]) > len(d) + 5:
                _yaz(r, *s)
                n += not d
            elif err:
                _erken([r])
    if n:
        yurtdisi.append(M)                                   # serinin son günü kotasyondakinden eski olabilir
        bus.publish("quotes", {"g": "etf"})
    return n, sum(len(p) for _, p in parts[limit:])


_TAZE = 75 * 86400                                           # bu süreden eski seri baştan iner


def _toplu(b: borsa.Borsa, part: List[dict]) -> int:
    """Yahoo'nun toplu serileri. Kullanıcı Yahoo'yu ayarlardan kapattıysa hiçbiri."""
    try:
        return yurtdisi._year(b, part)
    except errors.Off:
        _erken(part)
        return 0


def _erken(rs: List[dict]) -> None:
    """Seri bu kez gelmedi: 75 gün değil, beş gün sonra yeniden sorulur."""
    mdb.many("UPDATE wser SET at=? WHERE inst=?", [(time.time() - _TAZE + 5 * 86400, r["id"]) for r in rs])


def _yil() -> int:
    """Bir yıllık getiriye yeten serinin en geç başlayacağı gün."""
    return tr.ymd(cal.date() - dt.timedelta(days=380))


def _seri(b: borsa.Borsa, r: dict) -> Tuple[List[int], List[float]]:
    """CNBC'nin günlük kapanışları, ana parayla. Kaynak tanımıyorsa ya da ayarlardan kapalıysa boş."""
    cn = yurtdisi.symbols(b, r["code"])[0]
    lim = tr.ymd(cal.date() - dt.timedelta(days=yurtdisi.KEEP_DAYS))
    try:
        h = [x for x in cnbc.chart(cn, "3M") if x["c"] and x["d"] >= lim] if cn else []
    except FetchError as e:
        if isinstance(e, errors.Off) or e.kind == errors.NOTFOUND:
            return [], []
        raise
    k = yurtdisi.unit(r, b, h[-1]["c"]) if h else 1
    return [x["d"] for x in h], [x["c"] / k for x in h]


def _yaz(r: dict, ds: List[int], cs: List[float]) -> None:
    mdb.many("UPDATE wser SET d=?, c=?, at=? WHERE inst=?", [(*yurtdisi._pack(ds, cs), time.time(), r["id"])])
    onar(r)


def onar(r: dict) -> int:
    """Fonun uzun geçmişinde (bars, Yahoo) atlanmış ya da açıkça hatalı günlere saklanan serinin (CNBC) kapanışı yazılır; yazılan gün sayısı.
    Ortak günlerin yirmide birinden çoğu tutmuyorsa hiçbirine dokunulmaz: serilerden biri yeni bir bölünmeye göre düzeltilmiş, öteki daha düzeltilmemiştir."""
    ds, cs = yurtdisi.closes(r["sym"])
    y = dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=? AND d>=?", r["id"], ds[0])) if ds else {}
    both = [i for i, g in enumerate(ds) if g in y]
    bad = [i for i in both if abs(y[ds[i]] / cs[i] - 1) > 0.03]
    if len(both) < 20 or len(bad) * 20 > len(both):
        return 0
    fix = [i for i, g in enumerate(ds) if i > both[0] and g not in y]
    for i in bad:                                            # hangisi yanlış? iki yanındaki günlerin ortasından uzak olan
        m = (cs[i - 1] + cs[i + 1]) / 2 if 0 < i < len(cs) - 1 else 0
        if m and abs(cs[i] / m - 1) < abs(y[ds[i]] / m - 1):
            fix.append(i)
    return bars.put(r["sym"], [(ds[i], cs[i], cs[i], cs[i], cs[i], None, None) for i in fix], "cnbc") if fix else 0


def _longer(b: borsa.Borsa, r: dict) -> int:
    """Yahoo'da geçmişi olmayan ya da birkaç hafta önce başlayan fonda CNBC'nin serisi."""
    d, _ = yurtdisi.closes(r["sym"])
    if d and d[0] <= _yil():
        return 0
    try:
        ds, cs = _seri(b, r)
    except FetchError as e:
        log.info("%s geçmişi CNBC'den alınamadı: %s", r["code"], e)
        return 0
    if len(ds) <= len(d) + 5:
        return 0
    _yaz(r, ds, cs)
    return 0 if d else 1


def _next(ds: Sequence[int]) -> int:
    """Geçmiş hak düşüm günlerinin aralığından sıradakinin beklendiği gün."""
    t = [tr.to_date(d).toordinal() for d in ds[-7:]]
    gap = stats.median([b - a for a, b in zip(t, t[1:])]) if len(t) > 1 else 91
    return tr.ymd(dt.date.fromordinal(int(t[-1] + min(gap or 91, 370))))


def _ask(a: Optional[int], ds: Sequence[int], today: int) -> bool:
    """Dağıtımlar yeniden sorulsun mu? a: son sorulan gün, ds: bilinen hak düşüm günleri. Beklenen gün geçince sorulur; yenisi çıkmadıysa haftada, uzun süre çıkmadıysa ayda bir."""
    if not a:
        return True
    age = lambda d: (tr.to_date(today) - tr.to_date(d)).days
    nx = _next(ds) if ds else today
    return age(a) > 100 or nx < today and (a <= nx or age(a) > (6 if age(nx) < 30 else 30))


def payouts(ctx=None, limit: int = 40) -> Tuple[int, int]:
    """Dağıtım yapan fonların iki yıllık temettüsü, fon başına bir istek; (inen, kalan). Yeniden sorma zamanı geçmiş günlerin aralığından çıkar: aylık dağıtan ayda bir, yıllık dağıtan yılda bir.
    Verimi yüksek olandan başlar: fiyat ile gerçek getiri en çok onlarda ayrışır."""
    at = dict((cache.read("etf:dagitim") or ({},))[0])
    P, today, due = picks(), cal.today(), []
    dy = {q["sym"]: q["extra"].get("dy") or 0 for q in quotes.many([s for s, k in P.items() if k.dist == "D"])}
    for r in members():
        k, a = P.get(r["sym"]), at.get(r["sym"])
        if not k or k.dist != "D":
            continue
        if _ask(a, [d for d, _ in yurtdisi.dividends(r["id"])] if a else [], today):
            due.append((a or 0, -dy.get(k.sym, 0), k.ord, r))
    due.sort(key=lambda q: q[:3])
    n = 0
    for *_, r in due[:limit]:
        if ctx:
            ctx.step(n, len(due), f"dağıtımlar, {r['code']}")
            if ctx.stopping:
                break
        try:
            yurtdisi.put_events(r["id"], yahoo.chart(yurtdisi.symbols(borsa.of(r), r["code"])[1], "2y", "1wk"))                                  # type: ignore[arg-type]
        except FetchError as e:
            if e.kind != errors.NOTFOUND:
                cache.write("etf:dagitim", at, "Yahoo")
                raise
        at[r["sym"]] = today
        n += 1
    if n:
        cache.write("etf:dagitim", at, "Yahoo")
        bus.publish("quotes", {"g": "etf"})
    return n, len(due) - n


# --- fotoğraf ----------------------------------------------------------------------------------------------------------
CCY = ("USD", "TRY", "")                             # gösterim parası; "" fonun kendi parası
_snap: Dict[str, tuple] = {}


def to(own: str, ccy: str, start: int):
    """Gün → 1 birim own kaç ccy eder; çevrim gerekmiyorsa None, kur yoksa KeyError."""
    if not ccy or ccy == own:
        return None
    a, b = D.usd(own, start), D.usd(ccy, start)
    if not a or not b:
        raise KeyError(own)
    return lambda d: x / y if (x := a(d)) and (y := b(d)) else None


def joined(q: dict, d: List[int], c: List[float]) -> Tuple[List[int], List[float]]:
    """Kapanışlara son kotasyonu ekler; aynı günse yerine koyar."""
    if q["px"] and q["d"] and d and q["d"] >= d[-1]:
        return (d[:-1] + [q["d"]], c[:-1] + [q["px"]]) if q["d"] == d[-1] else (d + [q["d"]], c + [q["px"]])
    return d, c


def measure(r: dict, q: dict, d: List[int], c: List[float], ccy: str = "", total: Optional[bool] = None, h: Sequence[Optional[float]] = (), l: Sequence[Optional[float]] = (),
            ev: Optional[List[tuple]] = None, cevir=None) -> dict:
    """Bir fonun dönem getirileri (d1 … y1; temettü dahil olanlar t altında), oynaklığı, 52 haftalık yeri ve dağıtım verimi. total: dağıtımları biliniyor mu.
    h, l: gün içi uçlar, varsa; 52 hafta öteki ekranlardaki gibi (market.band, yabancı fonda kaynağın uçları) ölçülür.
    ev, cevir: çok fon art arda ölçülürken dağıtımları ve kur çeviricisi (to) her biri için yeniden okunmasın."""
    e, w = q.get("extra") or {}, market.band(d, c, h, l)
    if r["kind"] in inst.FOREIGN and e.get("y_high") and e.get("y_low"):
        w = e["y_high"], e["y_low"]
    d, c = joined(q, d, c)
    if len(d) < 2:
        return {}
    try:
        fx = (cevir or to)(r["ccy"], ccy, d[0])
    except KeyError:
        return {}
    out: dict = dict(D.periods(d, c, fx), d=d[-1])
    if q["px"] and (q["d"] or 0) >= d[-1]:                   # kaynağın kotasyonu serinin gerisinde kalmışsa değişim de seriden
        out["d1"] = D.daily(q, fx, d, c) if fx else q["pct"]
    ev = yurtdisi.dividends(r["id"]) if total and ev is None else ev or []
    k = yurtdisi.factors(r["id"], d, c, "all", ev) if total else None
    t = [x * y for x, y in zip(c, k)] if k else c
    if total is not None:
        out["t"] = D.periods(d, t, fx) if k else dict(out)
        if k and out.get("d1") is not None:
            out["t"]["d1"] = ((1 + out["d1"] / 100) * k[-1] / k[-2] - 1) * 100
    hi, lo = (max(w[0], c[-1]), min(w[1], c[-1])) if w else (c[-1], c[-1])
    out.update(vol=stats.vol(t[-61:]) if len(t) > 60 else None, pos=(c[-1] - lo) / (hi - lo) * 100 if hi > lo else None, dd=(c[-1] / hi - 1) * 100, sp=c[-40:])
    if total:
        a = tr.ymd(stats.add_months(tr.to_date(d[-1]), -12))
        out["dy"] = sum(v for e, v in ev if a < e <= d[-1]) / c[-1] * 100 if d[0] <= a else None
    return out


def snap(ccy: str = "USD") -> Tuple[int, Dict[str, dict]]:
    """Seçilmiş fonların hepsi: (son gün, {sembol: künye, fiyat ve measure()}). Fiyatı ya da geçmişi daha inmemiş fon da yer alır, sayıları boştur."""
    rs = members()
    v = mdb.tuples("SELECT MAX(fetched),COUNT(*) FROM quotes WHERE sym IN (SELECT i.sym FROM wser w JOIN inst i ON i.id=w.inst WHERE w.m=?)", M)[0]
    w = mdb.tuples("SELECT MAX(at),COUNT(d) FROM wser WHERE m=?", M)[0]
    kur = mdb.tuples("SELECT MAX(d) FROM bars WHERE inst=(SELECT id FROM inst WHERE sym='FX:USDTRY') UNION ALL SELECT COUNT(*) FROM wca")
    key = (str(mdb.path), _picks[0], len(rs), v, w, kur, mdb.val("SELECT fetched FROM kv WHERE k='etf:dagitim'", default=0), mdb.val("SELECT fetched FROM kv WHERE k='etf:dizin'", default=0), cal.today())
    hit = _snap.get(ccy)
    if hit and hit[0] == key and time.time() < hit[3]:
        return hit[1], hit[2]
    P, out, son = picks(), {}, float("inf")                  # type: Tuple[Dict[str, Kart], Dict[str, dict], float]
    asked = (cache.read("etf:dagitim") or ({},))[0]
    paid: Dict[int, List[tuple]] = {}
    for i, g, v in mdb.tuples("SELECT inst,d,v FROM wca WHERE typ='T' AND inst IN (SELECT inst FROM wser WHERE m=?) ORDER BY inst,d", M):
        paid.setdefault(i, []).append((g, v))
    C = {i: yurtdisi._unpack(d, c) for i, d, c in mdb.tuples("SELECT inst,d,c FROM wser WHERE m=? AND d IS NOT NULL", M)}
    day = lambda x: tr.ymd(dt.date.fromordinal(x + yurtdisi._ORG))
    days: Dict[int, int] = {}
    cevir = functools.lru_cache(None)(to)
    for q in quotes.many([r["sym"] for r in rs]):
        r = inst.get(q["sym"])
        k = P.get(q["sym"])
        if not r or not k:
            continue
        x = {"sym": k.sym, "code": k.code, "name": k.name, "short": k.short, "ccy": r["ccy"], "m": k.m, "ord": k.ord, "dist": k.dist, "px": q["px"], "pd": q["d"], "st": q["status"], "note": q["note"], "dec": q["dec"], **info(r, P)}
        d, c = C.get(r["id"], ((), ()))
        y = measure(r, q, [days.get(z) or days.setdefault(z, day(z)) for z in d], [yurtdisi.tidy(z) for z in c], ccy, False if k.dist != "D" else True if k.sym in asked or r["id"] in paid else None, ev=paid.get(r["id"], []), cevir=cevir)
        if ccy and len(d) > 1 and not y:                     # kuru daha inmemiş
            son = time.time() + 60
        x.update(y)
        if x["px"] and d and x.get("d", 0) > (x["pd"] or 0):
            x.update(px=yurtdisi.tidy(c[-1]), pd=x["d"])
        if q["px"] and q["vol"]:
            a = D.usd(r["ccy"], tr.ymd(cal.date() - dt.timedelta(days=30)))
            f = a(q["d"] or cal.today()) if a else None
            x["val"] = q["vol"] * q["px"] * f if f else None
        if x.get("dy") is None and q["extra"].get("dy") and k.dist == "D":
            x["dy"] = q["extra"]["dy"]
        out[k.sym] = x
    last = max((x["pd"] for x in out.values() if x["pd"]), default=0)
    _snap[ccy] = (key, last, out, son)
    return last, out


_all: Dict[bool, tuple] = {}


def surum() -> tuple:
    """Seçilmiş liste ya da dizin değişince değişen anahtar."""
    register()
    return (str(mdb.path), _picks[0], mdb.val("SELECT fetched FROM kv WHERE k='etf:dizin'", default=0), mdb.tuples("SELECT COUNT(*),SUM(active) FROM inst WHERE kind='US'"))


def everything(pick: bool = False) -> List[dict]:
    """ABD'de işlem gören bütün fonlar ve seçilmiş Avrupa fonları, sınıflarıyla: {sym, code, name, m, s, a, v, k, b, i, pick}. pick: yalnız seçilmişler; binlerce satırlık dizin okunmaz."""
    key, hit = surum(), _all.get(pick)
    if not hit or hit[0] != key:
        P, out = picks(), []
        rs = members() if pick else map(inst._row, mdb.rows(f"SELECT id,sym,kind,code,name,ccy,grp,meta FROM inst WHERE active=1 AND (kind='US' AND (grp IN ({','.join('?' * len(ABD))}) OR meta LIKE '%\"fon\"%') OR kind='INT' AND grp=?)", *ABD, GRP))
        for r in rs:
            f, k = info(r, P), P.get(r["sym"])                                                                                                # type: ignore[arg-type,index]
            if k or not pick:
                out.append({"id": r["id"], "sym": r["sym"], "code": r["code"], "name": k.name if k else f.get("n") or r["name"] or r["code"], "ccy": r["ccy"], "m": "US" if r["kind"] == "US" else "EU", "pick": bool(k), **{x: f.get(x) for x in "savkbi"}})      # type: ignore[index]
        hit = _all[pick] = (key, out)
    return hit[1]


def peers(r: dict, n: int = 24) -> Tuple[List[dict], int]:
    """Aynı sınıf, alt sınıf ve (tahvilde) vade dilimindeki öteki fonlar: seçilmişler, aynı pazardakiler önce; seçilmişi az olan sınıf dizindekilerle tamamlanır. İkinci değer dizindeki toplam."""
    f, eu = info(r), r["kind"] == "INT"
    xs = [x for x in everything() if x["sym"] != r["sym"] and x["s"] == f["s"] and x["a"] == f.get("a") and (f["s"] != "tahvil" or x["v"] == f.get("v")) and (f["s"] != "kaldirac" or x["k"] == f.get("k"))]
    P = picks()
    xs.sort(key=lambda x: (not x["pick"], (x["m"] != "US") != eu, x["b"] != f.get("b"), P[x["sym"]].ord if x["pick"] else 0, x["code"]))
    k = sum(1 for x in xs if x["pick"])
    return xs[:min(n, max(k, 8))], len(xs)


# --- Borsa İstanbul ----------------------------------------------------------------------------------------------------
_KUME = _kural(r"""
    Altın = altin|gold
    Gümüş = gumus
    TL gecelik faiz = tlref
    Döviz = abd dolari|avro|euro|doviz
    Kaldıraçlı hisse = kaldirac
    Banka dışı hisse = banka disi|bd20
    Banka hissesi = (?:likit )?banka
    Katılım hissesi = katilim
    Temettü hissesi = temettu
    Tema ve sektör = teknoloji|temiz|surdurulebilir|gyo|deger|risk
    Endeks hissesi = bist (?:30|50|100)
""")
KUME = ("Endeks hissesi", "Banka hissesi", "Banka dışı hisse", "Katılım hissesi", "Temettü hissesi", "Tema ve sektör", "Kaldıraçlı hisse", "Altın", "Gümüş", "Döviz", "TL gecelik faiz")
BYF = ("Borsa yatırım fonu", "Emtia sertifikası")    # inst.grp; gayrimenkul ve girişim fonları günlerce işlem görmeyebilir, ayrı durur


def kume(name: str) -> str:
    """Borsa İstanbul'daki fonun ne izlediği, adından. TEFAS'ın kümeleri burada ayırt etmez: hisse fonlarının çoğu orada tek kümededir."""
    return _first(_KUME, tr.fold(name)) or "Öteki"


def yerli(ccy: str = "TRY") -> Tuple[int, List[dict]]:
    """Borsa İstanbul'daki fon ve sertifikalar: (son gün, [{sym code name grp kume px dec val prem size ve measure()}]). Kapanışlar deponun kendi geçmişindendir."""
    rs = {r["id"]: r for r in map(inst._row, mdb.rows("SELECT * FROM inst WHERE kind='ETF' AND active=1")) if r}
    C: Dict[int, List[list]] = {}
    for i, *x in _in("SELECT inst,d,c,h,l FROM bars WHERE inst IN (%s) AND d>=? AND c IS NOT NULL ORDER BY inst,d", list(rs), tr.ymd(cal.date() - dt.timedelta(days=800))):
        for q, v in zip(C.setdefault(i, [[], [], [], []]), x):
            q.append(v)
    F = {f["etf"]: f for f in ((fund.board() or {}).get("f") or {}).values() if f.get("etf")}
    out = []
    for q in quotes.many([rs[i]["sym"] for i in C]):
        r = inst.get(q["sym"])
        if r and q["px"]:
            f = F.get(r["code"], {})
            out.append({"sym": r["sym"], "code": r["code"], "name": r["name"], "grp": r["grp"], "kume": kume(r["name"]), "px": q["px"], "dec": q["dec"], "pd": q["d"], "val": q["val"], "prem": f.get("prem"), "size": f.get("size"), **measure(r, q, *C[r["id"]][:2], ccy, None, *C[r["id"]][2:])})
    return max((x["pd"] or 0 for x in out), default=0), out

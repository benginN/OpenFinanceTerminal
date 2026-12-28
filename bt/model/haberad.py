"""Yabancı şirketin haberlerde geçen adı ve bir başlığın gerçekten o şirketi anlatıp anlatmadığı.

Kod çoğu yerde işe yaramaz: 7203 bir sayıdır, NOW ve CAT birer sözcüktür. Ölçü addır: “Toyota Motor Corp.” başlıklarda “Toyota” diye geçer.
Üç tuzak ayıklanır: aynı sözcükle başlayan öteki şirketler (Toyota Boshoku, Siemens Energy), adı gündelik sözcük olanlar (Target, Shell) ve
her gün kendiliğinden üretilen fiyat sayfaları.
"""
from __future__ import annotations

import math
import re
import time
from typing import Dict, List, Match, NamedTuple, Optional, Pattern, Tuple

from ..core import cache, tr
from ..core.db import mdb
from . import inst, yurtdisi

# Başlıklarda kütükteki adından başka türlü anılanlar: şirket anahtarı ya da sembol → adlar. İlki aramada kullanılır.
ADLAR = {k: v.split(",") for k, v in (x.split("=") for x in """
jp morgan chase=JPMorgan,JP Morgan|walt disney=Disney|eli lilly=Eli Lilly,Lilly|international business machines=IBM|advanced micro devices=AMD|taiwan semiconductor manufacturing=TSMC,Taiwan Semiconductor|lvmh moet hennessy louis vuitton=LVMH,Louis Vuitton|meta platforms=Meta,Facebook
alphabet=Google,Alphabet|amazoncom=Amazon|procter gamble=Procter & Gamble,P&G|johnson johnson=Johnson & Johnson,J&J|exxonmobil=ExxonMobil,Exxon|exxon mobil=ExxonMobil,Exxon|saudi arabian oil=Aramco|bayerische motoren werke=BMW|volkswagen=Volkswagen,VW|mercedes benz=Mercedes-Benz,Mercedes|mitsubishi ufj=MUFG,Mitsubishi UFJ
space exploration technologies=SpaceX|bank of america=Bank of America,BofA|citigroup=Citigroup,Citi|contemporary amperex technology=CATL,Contemporary Amperex|industrial and commercial bank of china=ICBC|industrial commercial bank of china=ICBC|hon hai precision=Foxconn,Hon Hai|l oreal=L'Oreal,L’Oreal,Loreal|loreal=L'Oreal,Loreal
anheuser busch inbev=AB InBev,Anheuser-Busch,Budweiser|ap moller maersk=Maersk|compagnie financiere richemont=Richemont|at t=AT&T|3m=3M|general motors=General Motors,GM|general electric=GE|verizon communications=Verizon|philip morris international=Philip Morris|rtx=RTX,Raytheon|warner bros discovery=Warner Bros
goldman sachs=Goldman Sachs,Goldman|coca cola=Coca-Cola,Coke|pdd=PDD,Temu|jdcom=JD.com|tripcom=Trip.com|booking=Booking Holdings,Booking.com|fast retailing=Fast Retailing,Uniqlo|industria de diseno textil=Inditex,Zara|inditex=Inditex,Zara|hermes international=Hermes|ericsson=Ericsson|telefonaktiebolaget lm ericsson=Ericsson
h m hennes mauritz=H&M|hennes mauritz=H&M|estee lauder=Estee Lauder|nippon telegraph and telephone=NTT|ntt=NTT|seven i=Seven & i,7-Eleven|samsung electronics=Samsung|hyundai motor=Hyundai|petroleo brasileiro petrobras=Petrobras|banco bilbao vizcaya argentaria=BBVA|banco santander=Santander|international consolidated airlines=IAG,British Airways
compagnie generale des etablissements michelin=Michelin|lair liquide=Air Liquide|air liquide=Air Liquide|societe generale=Societe Generale,SocGen|compagnie de saint gobain=Saint-Gobain|dr ing hc f porsche=Porsche|super micro computer=Super Micro,Supermicro|novo nordisk=Novo Nordisk,Novo|paramount skydance=Paramount Skydance,Paramount|deutsche borse=Deutsche Boerse,Deutsche Borse|INT:LLOY.L=Lloyds Banking Group,Lloyds|deutsche lufthansa=Lufthansa|heidelbergcement=Heidelberg Materials
semiconductor manufacturing international=SMIC|canadian imperial bank of commerce=CIBC|royal bank of canada=Royal Bank of Canada,RBC|toronto dominion bank=TD Bank,Toronto-Dominion|bank of nova scotia=Scotiabank|bank of montreal=BMO,Bank of Montreal|canadian national railway=CN Rail,Canadian National|canadian pacific=CPKC,Canadian Pacific
commonwealth bank of australia=Commonwealth Bank,CommBank|munchener ruckversicherungs gesellschaft=Munich Re|hannover ruck=Hannover Re|julius bar=Julius Baer|chocoladefabriken lindt spruengli=Lindt|chocoladefabriken lindt spruengli partizipsch=Lindt|kuehne nagel=Kuehne+Nagel,Kuehne + Nagel|partners=Partners Group|vat=VAT Group|zurich insurance=Zurich Insurance|christian dior=Dior
aluminum corporation of china=Chalco|china petroleum chemical corporation=Sinopec|china petroleum chemical=Sinopec|cnooc=CNOOC|petrochina=PetroChina|ping an insurance=Ping An|alimentation couche tard=Couche-Tard|schneider electric=Schneider Electric|lam research=Lam Research|intesa sanpaolo=Intesa Sanpaolo,Intesa|assicurazioni generali=Generali
leonardo=Leonardo SpA,Leonardo DRS|ferrari=Ferrari|stmicroelectronics=STMicroelectronics,STMicro|ing groep=ING|koninklijke philips=Philips|koninklijke ahold delhaize=Ahold Delhaize|koninklijke kpn=KPN|abn amro=ABN Amro|bae systems=BAE Systems|rolls royce=Rolls-Royce|marks and spencer=Marks & Spencer,M&S|j sainsbury=Sainsbury
wm morrison=Morrisons|legal general=Legal & General|smith nephew=Smith & Nephew|glaxosmithkline=GSK|reckitt benckiser=Reckitt|british american tobacco=British American Tobacco,BAT|london stock exchange=London Stock Exchange Group,LSEG|international paper=International Paper|rio tinto=Rio Tinto|takeda pharmaceutical=Takeda
nippon steel=Nippon Steel|sumitomo mitsui financial=SMFG,Sumitomo Mitsui|mizuho financial=Mizuho|tokio marine=Tokio Marine|daiichi sankyo=Daiichi Sankyo|dai ichi life=Dai-ichi Life|east japan railway=JR East|central japan railway=JR Central|oriental land=Oriental Land,Tokyo Disney|kddi=KDDI|tata consultancy services=TCS,Tata Consultancy
reliance industries=Reliance|state bank of india=SBI,State Bank of India|hdfc bank=HDFC Bank|life insurance corporation of india=LIC|life insurance of india=LIC|larsen toubro=Larsen & Toubro,L&T|mahindra mahindra=Mahindra|hindustan unilever=Hindustan Unilever,HUL|bharti airtel=Airtel|oil natural gas=ONGC|kia=Kia|lg energy solution=LG Energy
ch robinson worldwide=C.H. Robinson|bristol myers squibb=Bristol Myers,Bristol-Myers|charles schwab=Schwab|american international=AIG|american express=American Express,Amex|united parcel service=UPS|deere=Deere|lockheed martin=Lockheed|freeport mcmoran=Freeport|occidental petroleum=Occidental|estee=Estee Lauder|kraft heinz=Kraft Heinz
blackrock=BlackRock|berkshire hathaway=Berkshire Hathaway,Berkshire|thermo fisher scientific=Thermo Fisher|intuitive surgical=Intuitive Surgical|palo alto networks=Palo Alto Networks|servicenow=ServiceNow|mcdonalds=McDonald's|mcdonald s=McDonald's|lowes=Lowe's|lowe s=Lowe's|moodys=Moody's|moody s=Moody's|kohls=Kohl's|macys=Macy's|wendys=Wendy's|dominos pizza=Domino's
new oriental education=New Oriental|bilibili=Bilibili|gree electric=Gree Electric|great wall motor=Great Wall Motor|bank of nova=Scotiabank|aeroports de paris=Aeroports de Paris,Groupe ADP|bureau veritas=Bureau Veritas|pernod ricard=Pernod|kweichow moutai=Moutai|wuliangye yibin=Wuliangye|sociedad quimica y minera=SQM|emirates integrated telecommunications=du Telecom
turkcell=Turkcell|INT:MRK.DE=Merck KGaA|INT:PRU.L=Prudential plc|US:T=AT&T|US:GE=GE Aerospace,GE|US:C=Citigroup,Citi|INT:BP.L=BP|US:BP=BP|US:HPQ=HP|INT:SHEL.L=Shell|INT:AI.PA=Air Liquide|INT:EN.PA=Bouygues|INT:ELISA.HE=Elisa Oyj|INT:NXT.L=Next plc,Next
""".replace("\n", "|").strip("|").split("|"))}
# Adı gündelik İngilizce sözcük olanlar: harfi harfine ve cümlenin öznesi olabilecek yerdeyse sayılır
SIRADAN = set("""target visa gap shell block snap match unity square sea key orange next total compass coach carnival crown discover discovery express zoom toast affirm root figure circle ally guess align ball trade paramount fox news hub sage boss vinci
    continental progressive southern chase travelers sun moon star core mirror peak summit atlas apex titan phoenix eagle falcon tiger lion bear bull dragon arrow anchor bridge gate harbor island river lake ocean forest valley stone rock iron steel silver gold copper
    diamond crystal pearl amber coral ivory ruby spark flash bolt pulse wave signal beacon vector matrix nexus vertex zenith alpha beta delta gamma omega sigma prime first best good great grand royal noble regal imperial premier select choice value quality trust safe secure
    smart bright clear pure simple easy fast quick rapid swift direct open free true real life health care home house garden kitchen table chair door window light power energy force motion action active dynamic genesis origin legacy heritage tradition vision focus insight perspective horizon
    frontier pioneer explorer voyager navigator pilot captain guardian sentinel shield fortress castle tower column pillar capital credit equity asset fund reserve bank union alliance league global world universal international national regional local central eastern western northern pacific atlantic
    aim arm on ice cable wise monday tuesday friday aura vital encompass enact assured wolf fortune penguin celsius monster harmony ambition arch analog bloom cardinal carrier constellation citizens charter chime carpenter expand host invitation jazz marathon principal regions republic tenet tractor viper essential zebra sunny polar metro range lens grace intact postal delivery equinox evolution fortress lucid nice pool toll orion pan metropolitan emerald""".split())
# Çok sayıda şirketin adının başındaki sözcükler, yer ve kişi adları: tek başına kimseyi anlatmaz, ad bütünüyle aranır
GENEL = set("""general american united national first bank royal china chinese korea korean japan japanese nippon india indian taiwan hong shanghai beijing shenzhen guangzhou singapore malaysia thai saudi canadian australian british german french italian spanish swiss swedish texas new south north east west
    mitsubishi mitsui sumitomo tata adani hyundai lotte hanwha doosan industrial agricultural commercial construction contemporary advanced applied international space palo morgan wells philip eli walt home air standard credit credito banco banca banque caisse compagnie societe deutsche dutch dai daiwa
    dubai emirates abu qatar kuwait riyadh jeddah doha oman bahrain cairo zurich geneva basel munich berlin hamburg hannover frankfurt london paris madrid milan rome vienna prague warsaw oslo stockholm copenhagen helsinki dublin lisbon athens istanbul moscow washington york california florida virginia carolina georgia ohio michigan
    toronto montreal vancouver quebec ontario alberta sydney melbourne queensland auckland tokyo osaka kyoto nagoya kobe yokohama hokkaido kyushu chiba shizuoka hiroshima seoul busan taipei manila jakarta bangkok hanoi delhi mumbai bombay madras bengal gujarat kerala commonwealth europe european asia asian africa african america
    city state peoples public consolidated allied associated us u s san santa saint st el la le los las der die das den al the bin sri siam big old blue red green black white golden master mega micro macro digital data info tele electro bio med pharma
    johnson smith williams brown jones martin lee kim park wang zhang chen liu li yang jackson anderson robinson campbell henry charles george william robert james john thomas lam rogers christian julius schneider boston burlington cincinnati cms duke devon edison emerson essex ferguson liberty huntington hartford jacobs lincoln southwest madison ross simon tyson tyler watts henderson vanguard cathay""".split())
# Adın ikinci sözcüğünden sonrası yalnız bunlardansa ilk sözcük markadır: Toyota Motor, Infineon Technologies, Zijin Mining
SEKTOR = set("""motor motors automobile automobiles automotive auto wholesale system systems technology technologies tech network networks energy energies banking bank bancorp financial finance gold mining mines minerals resources oil gas petroleum telecom telecoms telecommunications communications communication brands international
    industry industries industrial chemical chemicals pharma pharmaceutical pharmaceuticals biotech biotechnology therapeutics biosciences biologics medical medicine healthcare health care lithium securities insurance assurance life semiconductor semiconductors microelectronics electronics electric electrical power property properties realty estate real
    development developments food foods foodstuff beverage beverages breweries brewery brewing steel iron cement materials material paper shipping marine airlines airline air airways logistics transport transportation railway railways railroad construction engineering heavy machinery platform platforms software interactive entertainment media games gaming
    studios stores store retail hotel hotels resorts leisure travel solutions services service global worldwide groupe gruppe grupo sistemas investment investments capital asset management partners aerospace defense defence aviation instruments devices optical display battery green renewable renewables water utilities infrastructure infrastructures scientific
    laboratories laboratory labs research robotics automation digital cloud data payments cosmetics fashion textile apparel footwear tobacco sugar rubber tire tyre tires glass precision metal metals aluminium aluminum copper nickel zinc nonferrous wind solar equipment products product manufacturing works mobile online information brothers sons commerce consumer
    environmental companies equity generation it supply chain housing homes land commerciale smart new tools components vehicles vehicle truck trucks buses aero engines trust reit exploration pipeline pipelines midstream royalty streaming express bancshares savings holdings enterprise enterprises ventures and""".split())
_ONCE = {"vs", "versus", "and", "or", "of", "for", "is", "are", "does", "did", "will", "can", "could", "should", "has", "had", "was", "why", "how", "what", "when", "if", "with", "at", "by", "from", "after", "as", "than", "like", "that", "but", "buy", "sell", "says", "retailer", "giant", "major", "rival", "while", "own", "sells", "boosts", "lifts", "sends", "about", "between"}
_SONRA = {"companies", "company", "app", "price", "prices", "date", "dates", "range", "rate", "rates", "market", "audience"}          # adı değil sözcüğü gösteren devam: Shell companies, Target price
_LEGAL = yurtdisi._LEGAL


_EK = re.compile(r"\s*(?:\b(?:Class|Cl|Series|Sr|Ser)\.? [A-Z0-9]{1,2}\b.*|\b(?:Cum|Non-?Cum|Pref|Preferred|Preference|Pfd|Perp)\b.*|\bimtiyazlı pay|\bShares?|\b(?:Reg|Registered) S|Kommanditgesellschaft.*|Societe Europeenne|Societe [Aa]nonyme|Societe en commandite.*|[ ,]PBC|(?<= )[A-C])\s*$")
_HUKUK = {"a s", "s a", "n v", "s p a", "k k", "sa nv", "s a b", "de c v", "s e", "s c a", "p j s c", "q p s c", "q s c", "k s c", "k s c p", "k s c c", "a s a", "co ltd", "co ltd a", "l p", "p l c", "abp", "oyj abp", "publ", "p t", "s m e", "jsc", "psc", "pjsc", "kscc", "qpsc", "hf", "nyrt", "sab", "sas", "sca", "nl", "ltd a", "co", "reit"}


def yalin(s: str) -> str:
    """Küçük harf, aksansız, noktalama boşluk."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", inst.plain(tr.fold(s))).split())


def kisa(name: str) -> str:
    """Adın sonundaki hukuki ekler atılmış hali, kendi yazımıyla: “Banco Santander, SA” → Banco Santander. Ortadakiler kalır: Power Corporation of Canada."""
    n = re.sub(r"\([^)]*\)", " ", name)
    for _ in range(3):
        n = _EK.sub("", n)
    w = re.sub(r",(?=\S)", ", ", n).split()
    while len(w) > 1 and (yalin(w[-1]) in _HUKUK or _LEGAL.fullmatch(yalin(w[-1]) or "co") or yalin(w[-1]) == "and"):
        w.pop()
    while len(w) > 1 and yalin(w[0]) in ("the", "pt", "p t"):
        w.pop(0)
    return " ".join(w).strip(" ,.-&") or name


def anahtar(name: str) -> str:
    return yalin(kisa(name).replace("'", "").replace("’", ""))


class Taniyan(NamedTuple):
    adlar: List[str]                        # aramada kullanılacak adlar, en bilineni başta
    siradan: bool                           # ad gündelik bir sözcük
    baska: Optional[Pattern]                # aynı sözcükle başlayan öteki şirketler
    ad: Optional[Pattern]                   # yalın başlıkta aranan adlar
    oz: Optional[Pattern]                   # harfi harfine aranan adlar
    kod: Optional[Pattern]                  # borsa kodu, yalnız kod olduğu belli yazımlarda

    def uyar(self, title: str, tr_: bool = False) -> bool:
        """Başlık bu şirketi mi anlatıyor? tr_: Türkçe başlık; İngilizce sözcükle karışma derdi yoktur."""
        o = inst.plain(title.replace("’", "'"))
        if self.kod and self.kod.search(o):
            return True
        if self.baska:
            o = self.baska.sub(" ¤ ", o)
        if self.ad and self.ad.search(yalin(o)):
            return True
        return any(tr_ or yalin(m[0]) not in SIRADAN or _ozne(o, m) for m in (self.oz.finditer(o) if self.oz else ()))


def _ozne(o: str, m: Match) -> bool:
    """Gündelik sözcük burada şirketin adı mı: cümlenin başında, noktalamadan ya da “vs, of, why” gibi bir sözcükten sonra. “Price Target”, “Empty Shell” değil."""
    b, a = o[:m.start()].rstrip(), yalin(o[m.end():m.end() + 14]).split(" ")[0]
    return a not in _SONRA and (not b or b[-1] in ":;,|–—-(\"'.?!“" or yalin(b.split()[-1]) in _ONCE)


def sorgu(t: Taniyan, lang: str) -> str:
    """Google Haberler sorgusu. Adı gündelik sözcük olan şirkette ad tek başına aranmaz: “Target stock”."""
    ek = ("hisse", "bilanço", "satış", "üretim", "yatırım") if lang == "tr" else ("stock", "shares", "earnings", "profit", "sales")
    if t.siradan and lang != "tr":
        return " OR ".join(f'"{a} {x}"' for a in t.adlar[:1] for x in ek)
    return " OR ".join(f'"{x}"' for x in t.adlar[:2]) + f" ({' OR '.join(ek)})"


_mem: Dict[str, Tuple[int, Taniyan]] = {}


def taniyan(r: dict) -> Taniyan:
    x = _mem.get(r["sym"])
    if x and x[0] == inst.version():
        return x[1]
    v = _kur(r)
    if len(_mem) > 200:
        _mem.clear()
    _mem[r["sym"]] = (inst.version(), v)
    return v


def _kur(r: dict) -> Taniyan:
    ad_ = r["name"] or r["code"]
    if r["grp"] == inst.NOTES:                              # “AT&T Inc. 5.35% Global Notes due 2066”: haber şirketindir
        ad_ = re.split(r"\s+\d", ad_)[0]
    full, key = kisa(ad_), anahtar(ad_)
    if r["grp"] in inst.FUNDS:                                      # fonun adı başlıkta geçmez, kodu geçer: SPY
        k = r["code"].partition(".")[0] if r["kind"] == "INT" else r["code"]
        return Taniyan([k + " ETF"], False, None, None, re.compile(rf"(?<![\w.&:-]){re.escape(k)}(?![\w&])") if len(k) > 2 else None, None)
    w, dar = key.split(), key.replace(" ", "")
    es = ADLAR.get(r["sym"]) or next((v for k, v in ADLAR.items() if dar == k.replace(" ", "") or key.startswith(k + " ") and (set(key[len(k):].split()) <= SEKTOR or k.count(" ") > 1)), [])
    keys = list(dict.fromkeys(anahtar(n) for n in inst.namesakes(w[0]))) if w else []          # aynı sözcükle başlayan şirketler, büyükten küçüğe
    ad, oz, siradan = [key] if len(w) > 1 else [], list(es), any(yalin(x) in SIRADAN for x in es)
    if not es and w:
        ilk = full.split()[0].strip(",.")
        if len(w) == 1:                                     # tek sözcüklü ad: Nestle, SAP, Target
            siradan = w[0] in SIRADAN
            if siradan or ilk.isupper() or len(w[0]) < 5 or inst.spread(w[0]) >= 8:
                oz = [ilk]
            else:
                ad = [w[0]]
            es = [ilk]
        else:
            es = [full]
            if (not keys or keys[0] == key) and len(w[0]) > 2 and set(w[1:]) <= SEKTOR and w[0] not in GENEL | SIRADAN and inst.spread(w[0]) < 8:
                es = [ilk]
                if ilk.isupper() or len(w[0]) < 5:
                    oz = [ilk]
                else:
                    ad.append(w[0])
            elif len(w) > 3 and full.split()[-1].isupper() and len(w[-1]) > 3 and w[-1] not in SEKTOR and not full.isupper():              # Companhia de Saneamento Basico … SABESP
                ad.append(w[-1])
                es = [full.split()[-1].title()]
    ilkler = {yalin(x).split(" ")[0] for x in es} | set(w[:1])
    baska = [k for k in keys if k != key and k.split()[0] in ilkler and " " in k and not key.startswith(k + " ")]
    baska += [yalin(v[0]) for k, v in ADLAR.items() if ":" in k and k != r["sym"] and yalin(v[0]).startswith(key + " ")]          # Merck & Co. için “Merck KGaA”
    e = re.escape
    code, kod = r["code"], []
    if r["kind"] != "US":                                   # yabancı kod yalnız harfse ve ABD'de ya da başka ülkede en az bu kadar büyük bir şirketin kodu değilse işe yarar: (SAP), XTRA:SAP
        code = code.partition(".")[0]
        if not re.fullmatch(r"[A-Z]{3,5}", code) or any(anahtar(n or "") != key if k == "US" else (sz or 0) >= (r["meta"].get("sz") or 0) and anahtar(n or "").split(" ")[0] != key.split(" ")[0] for k, n, sz in mdb.tuples(
                "SELECT kind,name,json_extract(meta,'$.sz') FROM inst WHERE kind='US' AND code=? OR kind='INT' AND code>? AND code<?", code, code + ".", code + "/")):
            code = ""
    if code:
        kod = [rf"(?:\b[A-Z][A-Za-z]{{2,9}}\s?:\s?|\$){e(code)}\b(?!\.)", rf"\({e(code)}:[A-Z]"]
        if len(code) > 1:
            kod += [rf"\({e(code)}[):,]", rf"(?:^|[^\w.]){e(code)} (?:[Ss]tock|[Ss]hares|[Ee]arnings)\b"]
    orta = r"(?: (?:corporation|corp|company|co|group|holdings?|the))* "
    return Taniyan(es, siradan, re.compile(r"(?<!\w)(?:" + "|".join(r"\W+".join(map(e, k.split())) for k in sorted(baska, key=len, reverse=True)[:300]) + r")(?!\w)", re.I) if baska else None,
                   re.compile(r"\b(?:" + "|".join(orta.join(map(e, x.split())) for x in sorted(ad, key=len, reverse=True)) + r")\b") if ad else None,
                   re.compile(r"(?<![\w.&-])(?:" + "|".join(e(inst.plain(x.replace("’", "'"))) for x in sorted(oz, key=len, reverse=True)) + r")(?![\w&]|\.[A-Z])") if oz else None,
                   re.compile("|".join(kod)) if kod else None)


# Her gün kendiliğinden yazılan sayfalar: fiyat ekranı, opsiyon kodu, fonların alım satım bildirimi, şablon yorum
BOS = re.compile(r"stock price, news|stock price and (?:data|chart)|stock forecasts?(?: & analyst predictions)?$|guru trades|for nasdaq:|for nyse:|(?:interactive )?stock chart\b|historical prices|price forecast\W+should you buy|\bmarket cap\b\W+\w+:|company profile|share price (?:today|live)|stock (?:price )?quote|quote (?:price|&|and) (?:history|forecast)|\b(?:put|call) \([a-z]+\d{6}|"
                 r"short interest|\bsec filing\b|\bform (?:144|4|8-k|6-k)\b|transactions? in own shares|futures - quotes|factsheet|options chain|etf overview|dividend history|stock price, quote|\(0p0\w+\)|\([a-z0-9]+\.[a-z]{1,2}\) stock|dividend settlement for|"
                 r"shares (?:sold|bought|acquired|purchased) by|(?:stake|position|holdings?|shares) (?:in|of) .{2,70} (?:lifted|raised|cut|trimmed|boosted|lowered|increased|decreased|reduced|lessened|sold|acquired|purchased) by|\b(?:buys|sells|acquires|purchases|has) [\d,]{4,} shares|"
                 r"information for investors|what you should know|is a trending stock|attracting investor attention|(?:advances|declines|sinks|gains|rises|falls) (?:while|as) market|shares? (?:gap|gaps) (?:up|down)|cross(?:es)? (?:above|below) .*moving average|, (?:outperforms|underperforms) (?:competitors|market)|"
                 r"betting|\bodds\b|obituary|\bfiyat listesi|satis fiyati\b.*(?:belli|ne kadar)|\bfiyatlari ve paketleri")
# Aracı kurumun başka bir hisse için yazdığı görüş: “Citi raises Nvidia price target”
GORUS = re.compile(r"\b(?:price targets?|target price|stock target|upgrades?|downgrades?|according to|analysts?|top (?:stock |internet )?(?:stock )?picks?|initiates?|overweight|underweight|outperform|resets?|sees|names?|calls?|says|bullish|bearish|s&p 500)\b", re.I)


def sablon(r: dict, title: str) -> bool:
    """Kendiliğinden üretilen sayfa mı, ya da bankanın başka bir hisse için yazdığı görüş mü? Bankanın kendi hissesi için yazılan kalır."""
    f = tr.fold(title)
    if BOS.search(f):
        return True
    if r.get("sector") != "Finans" or not GORUS.search(f):
        return False
    ad = "|".join(re.escape(yalin(x)) for x in taniyan(r).adlar)
    return not re.search(rf"\b(?:{ad})(?: s)?(?: \w+)? (?:stock|shares?|earnings|profits?|results|q[1-4])\b", yalin(title))


# --- bir başlıktaki bütün şirketler ------------------------------------------------------------------------------------------
# taniyan() tek şirketin sayfası içindir. Akışta sorun terstir: başlık belli, hangi şirketi anlattığı belli değil. Kütükteki bütün adlar tek sözlüğe girer;
# en uzun ad önce denenir (Apple Hospitality ≠ Apple, Ford Otosan ≠ Ford). Adı gündelik sözcük ya da kişi adı olan, küçük ya da kısa adlı şirket yalnız yanında
# “hisse, stock, CEO” gibi bir kanıt varsa sayılır.
_SOZCUK = set("""admiral aeon crane diploma dover dow elm ensign equitable eternal flex freedom goodman grab hexagon icon investor kerry kingdom marsh recruit santos screen strategy trent viking woodward aberdeen accelerant acuity amp amplitude ana anima astral banner bid bill braze brunswick bullish cabot
    cactus calumet canal car catena cava central challenger chorus cochlear comet copa cupid dave do elastic electra empire erg exponent fleury fuji gem geo graham grail greenland griffon hayward imi investment jumbo kingfisher lear legend lemonade leo lily lineage lion maire man mandatum max maximus mosaic
    newmarket nib olam outdoor pandora parkin pattern people perimeter persimmon plaza plexus poco popular porch post quilter radian ratch rational regional reply rum seaboard seek sharp siegfried signify skylark sol spire steadfast stepstone stride strive super tanger tenable thule tidewater tim toda toto trial
    unite urban valiant venture visional weir wharf workman yamato samara janus one two three seven time times money open new east west north south big little high low top master house world planet earth space air water fire food gold energy power solar oil gas bank media digital data cloud cyber tech ai app web net
    job jobs work works labor labour union state city town park street road way life health care medical drug doctor hospital school college university student teacher child children woman women man men mother father son daughter brother sister boy girl king queen prince princess duke lord lady sir president minister
    peace war army navy police law court judge justice trump biden harris musk powell congress senate house white iran israel china japan korea india russia ukraine europe britain england france germany italy spain turkey mexico canada brazil argentina australia africa asia america london paris dubai texas alaska
    sonic echo magic mint opal otter owl oxygen paradigm paragon patriot pioneer pluto polar prestige prism probe pulse quantum quest radiant raven relay reach rise river robin rocket root rover sable salem saga scout serve shift sierra silk slate solo sound source spirit sprout stem stream summit sun surge swift
    table tag tango tempo terra thrive tide tilt token tonic torch track trail travel tribe trinity trio triumph tron tulip turn unity urban vantage vast velocity venus verge verse vibe victory view villa vine virgin vista vivid volt voyage wag wave way wing wish wonder yield youth zeal zen zero zone
    acadia acadian acme aegis agility agree allegiant also als apar apt ardent ares argo aristocrat array arrowhead artemis artisan ase asker ati atmos auras axis axon baldwin bat beam benefit betta bird bloomage boardwalk boxer boyd brambles bread bure caledonia capri capricorn capstone carlisle catcher century ces champion chesapeake
    chord cig cipher clicks coats cogent coherent columbia community contact cooper copt cosmos cousins craftsman credo crescent customers dawning deme diamondback diodes disc dominion double dream dyne eagers eclat edgewise egypt element elia elis elite empyrean encore endurance enlight enliven escorts establishment ethos eugene eva eve extreme
    federal figs firefly flat flutter fortis founder gail galaxy gates gen giant gibson gland glacier globe granite guardant gulf hacksaw haitian hal hercules hinge ies independence independent indra invincible ionic iss ithaca kinetic knowledge lattice laurus link lotes lumen magnolia malayan mankind matador mechanics mercantile mercury meridian merit miami
    mineral minor mobility momenta monks montage murray neptune nordic northeast northland offshore option orient oriental oscar otis outfront pacs page paladin pantheon parkway parsons partner patrick penumbra performance permian persistent pine poly premium press primary prosperity protagonist provident puya rainbow rea redefine reliance renew restaurant
    reynolds rhythm riot rit roper rubicon russel sabra sai satellite sats selective shannon shree sia silicon sims sinfonia slide sma smiths sphere spring stag steris sterling stoke sugi sunrise sunway supreme surgery swire synchrony tapestry telephone tes test tetra thunder tic toho topaz toro torrent transcend tripod uranium uss vail vat vera versant via
    viridian virtu viva vulcan wafer waste watermark waters whitecap win winner winning yes zeta csi msci spx bse asx sse osb sei api tbc ltc nov rec cna cdw bbb dic digi efg ero evn hana hera igo isc itc kao lic mpi oci oem otp paz pls prio relo scor sfs srf ssr tcc tko upl wec xtc abb aia als asm bok cgn cie ckd cvb cvr dbg dgb dof dpc
    eqt fwd gcc gds gea hbl hci hms hni icu idt iti itt jio kcc kei kion klcc lci lepu lisi lpp ltm mda mff mls mmg mtr mtu myr nbt nfi nmi nof nov nrw nsk ono opc osi pbf penn pjt pnb ppb ppl psk ptc ptt qilu rli rpm sba sgh skc slm smc spic sps sto tdg tfi tgs thk thor tomy torm trex ttm txc ube ucb udr ufp ugi umb uol uwc vgp vse wex wha wnc wpg wsp yto""".split())
# Tek başına bir kişi, ülke, kurum ya da sıradan sözcük: “Trump says…” Trump Media değildir. Yalnız “X stock, X hissesi” ya da (KOD) sayılır.
_YALNIZ_KOD = GENEL | _SOZCUK
_SIFAT = set("next best first good great open real local global national total prime express value choice quality general light power energy motion active select premier simple easy fast quick free true safe secure".split())          # “Apple's Next Earnings”: büyük şirketin adı da olsa sıfattır
# Türkçe başlıkta İngilizce sözcük ancak ad olabilir (Orange, Target, Shell); Türkçede de sözcük olanlar dışında
_TR_DE = set("metro star beta delta gamma atlas titan alpha matrix genesis grand royal polar origin lens focus amber smart jazz marathon phoenix vital zenith nexus omega sigma orion vektor league crown sage toll ball sun sea ace total next express global on us it".split())
_BILINEN = set("""grab santos strategy marsh recruit cava lemonade braze sharp fuji kingfisher persimmon morrisons lear polaris otis tapestry axon flutter reliance swire waters vulcan lumen synchrony coherent lattice samsara smiths roper ups abb aia als asm ucb itt mtu bat halma sika vat via indra""".split())          # yine de öznesi olabilecek kadar bilinenler: “Grab cuts jobs”
_YUTAN = [tuple(x.split()) for x in ("dow jones", "s p", "wall street", "white house", "fox news", "bank of england", "bank of japan", "bank of canada", "bank of korea", "bank of russia", "bank of israel", "bank of italy", "bank of france", "bank of spain", "world bank", "central bank", "people s bank of china", "peoples bank of china",
                                     "reserve bank of india", "reserve bank of australia", "reserve bank of new zealand", "swiss national bank", "united states", "united kingdom", "united nations", "european union", "general election", "dow futures", "american people", "new york", "hong kong", "south korea", "north korea", "santa claus",
                                     "santa rally", "new zealand", "ar ge", "michelin rehberi", "michelin guide", "michelin star", "michelin yildizi", "silicon valley", "world cup", "first lady", "prime minister", "supreme court", "home office", "big tech", "elon musk", "boxing day", "black friday", "is bankasi genel", "turkiye bankalar birligi")]          # içinde şirket adı geçen ama şirket olmayan kalıplar
_KANIT = {"stock", "stocks", "shares", "share", "earnings", "profit", "profits", "revenue", "ceo", "cfo", "boss", "chief", "inc", "corp", "corporation", "plc", "ltd", "holdings", "ag", "se", "sa", "nv", "results", "shareholders", "shareholder", "investors",
          "hisse", "hissesi", "hisseleri", "hisselerinde", "hissesinde", "hisselerini", "hissesini", "ceo'su", "bilancosu", "hedef"}
_HISSE = {"stock", "shares", "inc", "corp", "plc", "ltd", "hisse", "hissesi", "hisseleri", "hisselerinde", "hissesinde", "hisselerini", "hissesini"}
_KANITO = {"retailer", "chipmaker", "automaker", "carmaker", "drugmaker", "insurer", "miner", "airline", "brewer", "lender", "company", "firm", "startup", "developer", "operator", "group", "sirketi", "devi", "uretici", "ureticisi", "perakendeci"}
_FIIL = {"says", "said", "cuts", "raises", "sues", "sued", "warns", "unveils", "posts", "reports", "beats", "misses", "agrees", "faces", "names", "acquires", "recalls", "halts", "lifts", "slashes", "axes"}
_AD_PARCA = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_BITISIK = re.compile(r"[\s&.\-+/]*")
_KENDI = re.compile(r"\b(?:own|its|kendi|profits?|earnings|results|quarter|layoffs|job cuts|cuts jobs|ceo|bilanco|kar acikladi|net kar|hisse geri|shares (?:rise|fall|jump|drop)|fined?|sued|settle|merger|acqui|deal|branches|subeler)\b")
_KAYNAKCA = re.compile(r"\b(?:forecasts?|expects?|predicts?|sees|says|warns|raises|cuts|lifts|lowers|upgrades?|downgrades?|initiates?|price targets?|target price|strategists?|analysts?|economists?|according to|calls?|recommends?|outlook|picks?|tahmin\w*|bekliyor|bekliyo\w*|hedef fiyat\w*|fiyat hedef\w*|ongor\w*|ongoruyor|uyar\w*|"
                       r"tavsiye\w*|analist\w*|stratejist\w*|not(?:unu|u) (?:dusur|yukselt|teyit)\w*|yukseltti|dusurdu|degerlendir\w*)\b")
PIYASA = {"tr": {"bitcoin": "CRY:BTCUSD", "ethereum": "CRY:ETHUSD", "brent": "CMD:BRENT", "petrol fiyatlari": "CMD:BRENT", "gram altin": "CMD:GRAMALTIN", "ons altin": "CMD:XAUUSD", "altinin onsu": "CMD:XAUUSD", "gumus": "CMD:XAGUSD", "bakir": "CMD:HG1", "bist 100": "IDX:XU100", "borsa istanbul": "IDX:XU100",
                 "borsa gune": "IDX:XU100", "borsa gunu": "IDX:XU100", "borsa haftayi": "IDX:XU100", "dolar/tl": "FX:USDTRY", "dolar kuru": "FX:USDTRY", "euro/tl": "FX:EURTRY", "s&p 500": "W:SPX", "nasdaq": "W:IXIC", "nikkei": "W:NKY", "dax": "W:DAX", "kospi": "W:KOSPI"},
          "en": {"bitcoin": "CRY:BTCUSD", "ethereum": "CRY:ETHUSD", "brent": "CMD:BRENT", "crude": "CMD:BRENT", "oil price": "CMD:BRENT", "oil prices": "CMD:BRENT", "gold": "CMD:XAUUSD", "copper": "CMD:HG1", "natural gas": "CMD:NG1", "s&p 500": "W:SPX", "nasdaq": "W:IXIC", "dow jones": "W:DJI", "ftse 100": "W:UKX",
                 "dax": "W:DAX", "nikkei": "W:NKY", "hang seng": "W:HSI", "kospi": "W:KOSPI", "stoxx 600": "W:SXXP", "bist 100": "IDX:XU100", "borsa istanbul": "IDX:XU100"}}
_PIYASA_RX = {l: re.compile(r"(?<![a-z0-9])(" + "|".join(sorted(map(re.escape, m), key=len, reverse=True)) + r")(?![a-z0-9])(?! (?:medal|standard|coast|star|kemer|madalya))") for l, m in PIYASA.items()}
# Borsa İstanbul şirketlerinin haberlerde geçen adları. Kütükteki kısa adlar kendiliğinden eklenir; burada yalnız onlardan farklı olanlar var.
BIST = {a: b.split(",") for a, _, b in (p.partition(":") for p in """ASTOR:Astor;THYAO:Türk Hava Yolları,Turkish Airlines;PGSUS:Pegasus Hava Yolları,Pegasus;GARAN:Garanti BBVA,Garanti Bankası;ISCTR:İş Bankası,İşbank;YKBNK:Yapı Kredi;KCHOL:Koç Holding,Koç Topluluğu;SAHOL:Sabancı Holding,Sabancı Topluluğu;EREGL:Erdemir,Ereğli Demir;KRDMD:Kardemir;
ISDMR:İsdemir;TOASO:Tofaş;TTRAK:TürkTraktör,Türk Traktör;TAVHL:TAV Havalimanları;EKGYO:Emlak Konut;SOKM:Şok Market;ENKAI:Enka İnşaat;TKFEN:Tekfen;CCOLA:Coca-Cola İçecek;AEFES:Anadolu Efes;ULKER:Ülker;VESTL:Vestel;KONTR:Kontrolmatik;SMRTG:Smart Güneş;GESAN:Girişim Elektrik;
ENJSA:Enerjisa;AKSEN:Aksa Enerji;ALARK:Alarko;BRSAN:Borusan Boru;GUBRF:Gübretaş;MPARK:MLP Care,Medical Park;TRALT:Koza Altın,Türk Altın İşletmeleri;RYSAS:Reysaş;ALBRK:Albaraka;QNBTR:QNB Türkiye;LMKDC:Limak Çimento;GLRMK:Gülermak;EUPWR:Europower;SASA:Sasa Polyester;
BIMAS:BİM Birleşik Mağazalar;KLRHO:Kiler Holding;MAVI:Mavi Giyim;KARSN:Karsan;ISMEN:İş Yatırım;KORDS:Kordsa;TUKAS:Tukaş;CANTE:Çan2 Termik;DOHOL:Doğan Holding;TRMET:Koza Anadolu Metal;SELEC:Selçuk Ecza;FROTO:Ford Otosan;TUPRS:Tüpraş;ASELS:Aselsan;SISE:Şişecam;TCELL:Turkcell;
TTKOM:Türk Telekom;HALKB:Halkbank;VAKBN:VakıfBank;AKBNK:Akbank;PETKM:Petkim;OYAKC:Oyak Çimento;MGROS:Migros;ARCLK:Arçelik""".replace("\n", "").split(";"))}
BUYUK_TR = {"THY": "THYAO", "TAV": "TAVHL", "BİM": "BIMAS", "ENKA": "ENKAI", "SASA": "SASA", "TSKB": "TSKB"}          # küçük harfli hâli başka sözcük olanlar
ATLA = {"HURGZ", "CLEBI", "BJKAS", "MRSHL", "AKSA", "DERIM", "MARMR", "FENER", "GSRAY", "TSPOR", "METRO", "ISKUR", "ISATR", "ISBTR", "KRDMA", "KRDMB", "TERA", "SMART"}    # adı gündelik sözcük, yer ya da kulüp olanlar

SERBEST, KANITLI, KODLU = 0, 1, 2          # adı yeter · yanında kanıt ister · yalnız hisse sözcüğü ya da borsa koduyla
_Ad = Tuple[Tuple[str, ...], str, int, int, str]          # (sözcükler, sembol, koşul, büyük harfle mi, sektör)


def _adlar(name: str, sym: str, sz: int) -> Tuple[List[str], List[str]]:
    """(öteki adları, anahtarının sözcükleri)"""
    w = anahtar(name).split()
    es = ADLAR.get(sym)
    if es is None:
        for n in range(len(w), 0, -1):
            v = _ADK.get("".join(w[:n]))
            if v and (n == len(w) or set(w[n:]) <= SEKTOR or v[1] > 2):
                es = v[0]
                break
    return es or [], w


_ADK = {k.replace(" ", ""): (v, k.count(" ") + 1) for k, v in ADLAR.items() if ":" not in k}


def _sozluk_kur() -> List[_Ad]:
    rs = mdb.tuples("SELECT i.sym,i.kind,i.code,i.name,i.grp,i.sector,json_extract(i.meta,'$.sz'),COALESCE(q.val,q.vol*q.px) FROM inst i LEFT JOIN quotes q ON q.sym=i.sym WHERE i.kind IN ('US','INT','EQ') AND i.active=1 AND i.name IS NOT NULL AND json_extract(i.meta,'$.dup') IS NULL")
    xs = [r for r in rs if r[1] == "EQ" or r[4] not in inst.FUNDS and r[4] != inst.NOTES and (r[1] == "US" or (r[6] or 0) >= 4)]
    xs.sort(key=lambda r: (r[1] != "EQ", -(r[6] or 0), -(r[7] or 0) if (r[6] or 0) >= 4 else 0, len(r[2]), r[2]))
    out: Dict[Tuple[str, ...], _Ad] = {}

    def ekle(ad: str, sym: str, kosul: int, sek: str) -> None:
        t = tuple(yalin(ad.replace("'", "").replace("’", "")).split())
        if t and t not in out and (len(t) > 1 or len(t[0]) > 1) and not all(x.isdigit() for x in t):
            out[t] = (t, sym, kosul, int(len(t) == 1 and len(t[0]) < 5 and ad.isupper()), sek or "")
    say: Dict[str, set] = {}
    v = []
    for sym, kind, code, name, grp, sek, sz, _ in xs:
        if kind == "EQ":
            es = BIST.get(code, [])
            for x in es:
                ekle(x, sym, SERBEST, sek)
            if code not in ATLA:
                h = re.sub(r"\s*\([^)]*\)\s*$", "", name)
                k = h if h.endswith(" Holding") else kisa(h)                  # “Pasifik Holding” → Pasifik bir okyanus
                if " " in k or len(k) >= 6:
                    ekle(k, sym, SERBEST, sek)
            continue
        es, w = _adlar(name, sym, sz or 0)
        if w:
            say.setdefault(w[0], set()).add(" ".join(w[:2]))
            v.append((sym, name, sek, sz or 0, es, w))
    gundelik = SIRADAN | _SOZCUK | GENEL

    def kosul(y: str, sz: int) -> int:
        if y in _SIFAT:
            return KODLU
        if y in SIRADAN | _BILINEN:
            return KANITLI if sz >= 4 else KODLU
        if y in _YALNIZ_KOD or y in SEKTOR:
            return KODLU
        return KANITLI if sz < 4 or len(y) < 3 or len(y) < 5 and sz < 5 else SERBEST
    ilk: Dict[str, str] = {}
    for sym, name, sek, sz, es, w in v:
        for x in es:                                        # elle yazılmış ad: bilinen bir şirket
            y = yalin(x)
            ekle(x, sym, KODLU if y in _SIFAT else KANITLI if y in SIRADAN or y in _SOZCUK else SERBEST, sek)
        if len(w) > 1:
            ekle(" ".join(w), sym, KANITLI if set(w) <= gundelik | SEKTOR and sz < 5 else SERBEST, sek)
        kok = kisa(name).split()[0].strip(",.")
        if len(w) == 1 or w[0] not in ilk and set(w[1:]) <= SEKTOR and w[0] not in GENEL and len(say[w[0]]) < 8:
            ekle(kok if yalin(kok) == w[0] else w[0], sym, kosul(w[0], sz), sek)
        ilk.setdefault(w[0], sym)
    return sorted(out.values())


_soz: dict = {"v": -1, "son": 0.0}


def sozluk() -> Dict[str, List[_Ad]]:
    """İlk sözcük → o sözcükle başlayan adlar, uzundan kısaya. Kurulması birkaç saniye sürer; depoda saklanır, kütük değişince arkada yenilenir, o arada eskisi iş görür."""
    if _soz["v"] == inst.version() and time.time() < _soz["son"]:
        return _soz["d"]
    n, m, a = mdb.tuples("SELECT COUNT(*),MAX(id),SUM(active) FROM inst WHERE kind IN ('US','INT','EQ')")[0]
    k, tag, son = "haber:adlar", f"5:{n}:{m}:{a}", math.inf
    xs = cache.keep(k, tag, _sozluk_kur, wait=0)
    if xs is None:
        eski = cache.read(k)
        xs, son = (eski[0], time.time() + 30) if eski else (cache.keep(k, tag, _sozluk_kur), son)
    d: Dict[str, List[_Ad]] = {}
    for x in xs:
        d.setdefault(x[0][0], []).append((tuple(x[0]), x[1], x[2], x[3], x[4]))
    for t in _YUTAN:
        d.setdefault(t[0], []).append((t, "", SERBEST, 0, ""))
    for v in d.values():
        v.sort(key=lambda x: -len(x[0]))
    _soz.update(v=inst.version(), son=son, d=d, kod={c for (c,) in mdb.tuples("SELECT code FROM inst WHERE kind='EQ' AND active=1")} - ATLA)
    return d


def bul(title: str, lang: str = "en") -> List[str]:
    """Başlığın anlattığı şirketler, geçiş sırasıyla. Hisse için görüş bildiren banka sayılmaz: “Citi raises Nvidia target” Nvidia haberidir."""
    return list(_bul(title, lang))


# Özneden önce gelebilenler: soru sözcüğü, “chipmaker, iPhone maker, teknoloji devi” gibi tanım, “shares of”, sayılan öteki şirket (“Nvidia and Apple”)
_ONEK = re.compile(r"(?:(?:why|how|what|when|as|after|while|is|are|did|does|will|the|a|an|breaking|update|exclusive|watch|here's|son dakika|(?:shares?|stock|sales?|boss|head|chief|ceo) (?:of|at|in)|(?:[\w-]+ ){0,2}[\w-]*(?:maker|giant|group|firm|company|retailer|airline|lender|insurer|devi|ureticisi|sirketi)|(?:\w+ )?\w+'s|[\w.&'-]+(?: [\w.&'-]+)? (?:and|&|ve|ile))\W+)*", re.I)
# Şirketin başına geleni anlatan yüklemler: “France fines Apple”, “Citi downgrades Ford”, “Citi raises Nvidia target”
_HEDEF = re.compile(r"(?:[\w.&'-]+ ){1,5}(?:fine[sd]?|sue[sd]?|upgrade[sd]?|downgrade[sd]?|probe[sd]?|investigate[sd]?|ban(?:s|ned)?|block(?:s|ed)?|approve[sd]?|clear(?:s|ed)?|charge[sd]?|accuse[sd]?|order(?:s|ed)?|(?:to|will|agrees to|offers to) (?:buy|acquire)|acquire[sd]?|bids? for)\W+(?:(?:the )?(?:sales?|use|imports?|exports?) of )?", re.I)
_HEDEFF = re.compile(r"(?:[\w.&'-]+ ){1,5}(?:cuts?|raise[sd]?|lift(?:s|ed)?|slash(?:es|ed)?|hike[sd]?)\W+", re.I)
_HEDEFTR = re.compile(r".*(?:dan|den|tan|ten)\W+")
_YERDE = re.compile(r"(?:[\w.&-]+ )?[\w.&-]+'n?[dt][ae]\W+", re.I)                                        # “Hollanda'da Meta'nın gözlüğü yasaklandı”
# Adın ardından gelene göre başkasının haberi: “Apple supplier Foxconn…”, “Nvidia'yı geride bıraktı”
_BASKASI = re.compile(r"(?:'s)?[ -](?:suppliers?|rivals?|partner|backed|investor|shareholder|bulls?|bears?|customer|vendor|contractor|seller|competitors?|challenger|copycat|clone)\b|"
                      r"(?:'\w+)? (?:tedarikci|rakibi|rakipleri|destekli|ortagi|yatirimcisi|bayisi)|'y?[iu] (?:\w+ )?(?:geride|solla|gec(?:ti|iyor|ecek|erek))")
_YAZILAN = re.compile(r"(?:'s)? (?:stock |share |price |credit |debt )*(?:targets?|rating|outlook|forecasts?|estimates?)\b")
_YAZILANTR = re.compile(r"'?(?:y?[ae]|n[ae]) (?:[\w.,%-]+ ){0,5}(?:ceza|onay|dava|sorusturma|izin|not|uyari|siparis|teklif)")
_YANTUMCE = re.compile(r"[:;,|?!–—]\s*|\.\s+|\s-\s")


def ozne(title: str, sym: str, lang: str = "en") -> bool:
    """Başlık şirketi mi anlatıyor, yoksa adı başka birinin haberinde mi geçiyor? Şirket cümlenin ya da virgülden sonraki tümcenin başındaysa öznedir:
    “Stocks Decline, Tesla Shares Slide” Tesla'nın, “Musk's Brother Cashed Out $375,000 in Apple Stock” Apple'ın haberi değildir."""
    v = _bul(title, lang)
    b = v.get(sym)
    if not b or len(v) > 3:          # dört şirket sayan başlık (“63 hisse için hedef fiyat: Aselsan, Astor, THY…”) hiçbirini anlatmaz
        return False
    t = inst.plain(title.replace("’", "'").replace("‘", "'")).replace("ı", "i").lower()
    on, art = _YANTUMCE.split(t[:b[0]])[-1].lstrip(" '\"“”(["), t[b[1]:]
    if _BASKASI.match(art):
        return False
    if lang == "tr":          # “Rekabet Kurulu'ndan THY'ye ceza”
        return bool(_ONEK.fullmatch(on) or _YERDE.fullmatch(on) or _HEDEFTR.fullmatch(on) and _YAZILANTR.match(art))
    return bool(_ONEK.fullmatch(on) or _HEDEF.fullmatch(on) or _HEDEFF.fullmatch(on) and _YAZILAN.match(art))


def _bul(title: str, lang: str) -> Dict[str, Tuple[int, int]]:
    """{sembol: (adının başladığı, bittiği yer)}; ek (“'nin”, “'s”) ada girmez"""
    d = sozluk()
    o = inst.plain(title.replace("’", "'").replace("‘", "'"))
    ps = [(m.start(), m.end(), m[0], yalin(m[0].replace("'", "")), yalin(m[0].partition("'")[0])) for m in _AD_PARCA.finditer(o)]
    hepsi_buyuk = title.upper() == title
    out: Dict[str, Tuple[int, str, int]] = {}
    i = 0
    while i < len(ps):
        ilerle = 1
        for t, sym, kosul, buyuk, sek in [*d.get(ps[i][3], ()), *(d.get(ps[i][4], ()) if ps[i][4] != ps[i][3] else ())]:
            n = len(t)
            if i + n > len(ps) or any(ps[i + j][3] != t[j] and (j < n - 1 or ps[i + j][4] != t[j]) for j in range(1, n)) or n > 1 and ps[i][3] != t[0]:
                continue
            if any(not _BITISIK.fullmatch(o[ps[i + j][1]:ps[i + j + 1][0]]) for j in range(n - 1)):
                continue
            if sym and not all(ps[i + j][2][0].isupper() or ps[i + j][2][0].isdigit() or t[j] in ("of", "and", "de", "in", "for", "the", "ve") for j in range(n)):
                continue
            if buyuk and not ps[i][2].partition("'")[0].isupper() and not hepsi_buyuk:
                continue
            if kosul and not (kosul == KANITLI and lang == "tr" and n == 1 and len(t[0]) > 3 and t[0] in SIRADAN and t[0] not in _TR_DE) and not _kanit(ps, o, i, n, sym, kosul):
                continue
            ilerle = n
            if sym:
                out.setdefault(sym, (i, sek, n))
            break
        i += ilerle
    if lang == "tr" and not hepsi_buyuk:
        for i, p in enumerate(ps):
            k = p[2].partition("'")[0]
            if k in _BUYUK_YALIN:
                out.setdefault("EQ:" + _BUYUK_YALIN[k], (i, "", 1))
            elif 4 <= len(k) <= 6 and k in _soz["kod"] and not k.isdigit():
                out.setdefault("EQ:" + k, (i, "", 1))
    if any(v[1] == "Finans" for v in out.values()):
        f = tr.fold(title)
        if _KAYNAKCA.search(f) and not _KENDI.search(f):
            out = {k: v for k, v in out.items() if v[1] != "Finans"}
        elif re.match(r"[^:]{3,40}:\s", title):                         # “Morgan Stanley: Hedge fonlar …”: sözü söyleyen
            out = {k: v for k, v in out.items() if v[1] != "Finans" or v[0] > 2}
    son = lambda p: p[0] + len(p[2].partition("'")[0])
    return {k: (ps[i][0], son(ps[i + n - 1])) for k, (i, _, n) in sorted(out.items(), key=lambda x: x[1][0])}


_BUYUK_YALIN = {inst.plain(k): v for k, v in BUYUK_TR.items()}


def _kanit(ps: list, o: str, i: int, n: int, sym: str, kosul: int) -> bool:
    """Gündelik sözcük burada şirketin adı mı: ardından “stock, CEO, hissesi” ya da önünde “chipmaker, devi” geliyor, kodu parantez içinde yazıyor ya da cümlenin öznesi olarak bir şirket fiili alıyor."""
    son = tr.fold(ps[i + n][2]).partition("'")[0] if i + n < len(ps) and _BITISIK.fullmatch(o[ps[i + n - 1][1]:ps[i + n][0]].replace("'", "")) else ""
    once = tr.fold(ps[i - 1][2]).partition("'")[0] if i else ""
    if son == "fiyat" and i + n + 1 < len(ps) and tr.fold(ps[i + n + 1][2]).startswith("hedef"):
        return True
    if kosul == KODLU:
        return son in _HISSE and ps[i + n - 1][2][0].isupper() and (not i or once in ("why", "is", "of", "buy", "sell") or "'" not in ps[i - 1][2] and not ps[i - 1][2][0].isupper()) or _kodu(o, sym)
    if son in _KANIT or once in _KANITO or once == "of" and i > 1 and tr.fold(ps[i - 2][2]) in ("shares", "ceo", "boss"):
        return True
    if n == 1 and "'" in ps[i][2] and son in ("ceo", "stock", "shares", "chief", "boss", "earnings", "profit", "sales"):
        return True
    if son in _FIIL and (not i or o[:ps[i][0]].rstrip()[-1:] in ":;,|–—-"):
        return True
    return _kodu(o, sym)


def _kodu(o: str, sym: str) -> bool:
    k = sym.partition(":")[2].partition(".")[0]
    return f"({k})" in o or f":{k})" in o.replace(" ", "")


def piyasa(title: str, lang: str = "en") -> List[str]:
    """Başlıkta geçen endeks, emtia, kur ve kripto paralar"""
    l = "tr" if lang == "tr" else "en"
    return list(dict.fromkeys(PIYASA[l][m[1]] for m in _PIYASA_RX[l].finditer(tr.fold(title.replace("’", "'")))))


def semboller(title: str, lang: str = "tr") -> List[str]:
    """Başlıkta geçen bütün semboller: önce şirketler, sonra piyasalar"""
    x = bul(title, lang)
    p = piyasa(title, lang)
    return x + [k for k in p if k not in x and not (k == "IDX:XU100" and any(y.startswith("EQ:") for y in x))]          # "Borsa İstanbul'dan X hissesine tedbir" endeks haberi değil


# --- aramalar ve yer adları --------------------------------------------------------------------------------------------------------
# Şirket dışı sembollerin arama sözcükleri: Türkçesi ve İngilizcesi
ARAMA = {"USDTRY": ('"dolar/TL" OR "dolar kuru"', '"Turkish lira"'), "EURTRY": ('"euro/TL" OR "euro kuru"', '"Turkish lira" euro'), "EURUSD": ('"euro/dolar" OR "EUR/USD"', '"EUR/USD"'), "DXY": ('"dolar endeksi"', '"dollar index"'), "XAUUSD": ('"ons altın" OR "altın fiyatları"', '"gold price" OR "gold prices"'), "GRAMALTIN": ('"gram altın"', '"gold price" Turkey'),
        "XAGUSD": ('"gümüş fiyatları" OR "ons gümüş"', '"silver price" OR "silver prices"'), "GRAMGUMUS": ('"gram gümüş"', '"silver price"'), "BRENT": ('"Brent petrol" OR "petrol fiyatları"', '"Brent crude" OR "oil prices"'), "WTI": ('"petrol fiyatları"', '"oil prices"'), "NG1": ('"doğal gaz fiyatları"', '"natural gas prices"'), "HG1": ('"bakır fiyatları"', '"copper prices"'),
        "W1": ('"buğday fiyatları"', '"wheat prices"'), "XU100": ('"BIST 100" OR "Borsa İstanbul"', '"Borsa Istanbul" OR "BIST 100"'), "XU030": ('"BIST 30"', '"BIST 30" OR "Borsa Istanbul"'), "XBANK": ('"banka hisseleri" OR "bankacılık endeksi"', '"Turkish banks"'), "BTCUSD": ("Bitcoin", "Bitcoin"), "BTCTRY": ("Bitcoin", "Bitcoin"), "ETHUSD": ("Ethereum", "Ethereum"),
        "SPX": ('"S&P 500"', '"S&P 500"'), "ES1": ('"S&P 500"', '"S&P 500"'), "NDX": ('"Nasdaq"', "Nasdaq stocks"), "IXIC": ('"Nasdaq"', "Nasdaq stocks"), "DJI": ('"Dow Jones"', '"Dow Jones"'), "VIX": ("VIX endeksi", "VIX volatility"), "US10Y": ('"ABD tahvil faizi"', '"Treasury yields"'), "US2Y": ('"ABD tahvil faizi"', '"Treasury yields"'),
        "US30Y": ('"ABD tahvil faizi"', '"Treasury yields"'), "TR2Y": ('"tahvil faizi"', '"Turkish bond yields" OR "Turkey bonds"'), "TR10Y": ('"tahvil faizi"', '"Turkish bond yields" OR "Turkey bonds"'), "DE10Y": ('"Almanya tahvil faizi"', '"Bund yields"')}
# Borsa İstanbul şirketlerinin İngilizce basındaki adı, Türkçesinden farklıysa
ING = {"THYAO": "Turkish Airlines", "PGSUS": "Pegasus Airlines", "ISCTR": "Isbank", "KCHOL": "Koc Holding", "SAHOL": "Sabanci Holding", "EREGL": "Erdemir", "SISE": "Sisecam", "ARCLK": "Beko", "TTKOM": "Turk Telekom", "TAVHL": "TAV Airports", "BIMAS": "BIM Birlesik Magazalar", "SOKM": "Sok Marketler", "AEFES": "Anadolu Efes", "TRALT": "Koza Altin",
       "TOASO": "Tofas", "ULKER": "Ulker", "CCOLA": "Coca-Cola Icecek", "KRDMD": "Kardemir", "TTRAK": "Turk Traktor", "VAKBN": "VakifBank", "GARAN": "Garanti BBVA", "YKBNK": "Yapi Kredi", "SASA": "Sasa Polyester", "EKGYO": "Emlak Konut", "TUPRS": "Tupras"}
# Başlıkta ülkenin adı, kütükteki adından başka türlü de anılanlar. Türkçe: ad; İngilizce: arama sözcüğü ve sıfatları
ULKE = {"US": "ABD,Amerika", "GB": "İngiltere,Britanya,Birleşik Krallık", "AE": "BAE,Birleşik Arap Emirlikleri", "KR": "Güney Kore"}
ULKEEN = {"US": r"U\.?S\.?|America|Americans?|Wall Street|Federal Reserve", "GB": r"U\.?K\.?|Britain|Britain's|British|England|Labour", "DE": "Germany|German|Germans|Bundesbank", "FR": "France|French", "JP": "Japan|Japanese|Tokyo", "CN": "China|Chinese|Beijing", "HK": "Hong Kong", "KR": "South Korea|Korean", "TW": "Taiwan|Taiwanese",
          "IN": "India|Indian", "CA": "Canada|Canadian", "AU": "Australia|Australian", "IT": "Italy|Italian", "ES": "Spain|Spanish", "NL": "Netherlands|Dutch", "CH": "Switzerland|Swiss", "SE": "Sweden|Swedish", "NO": "Norway|Norwegian", "DK": "Denmark|Danish", "FI": "Finland|Finnish", "PL": "Poland|Polish", "GR": "Greece|Greek", "IE": "Ireland|Irish",
          "BR": "Brazil|Brazilian", "MX": "Mexico|Mexican", "TR": "Turkey|Türkiye|Turkish", "SA": "Saudi Arabia|Saudi", "AE": r"U\.?A\.?E\.?|Emirati|Dubai|Abu Dhabi", "IL": "Israel|Israeli", "RU": "Russia|Russian", "ZA": "South Africa|South African", "SG": "Singapore", "ID": "Indonesia|Indonesian", "TH": "Thailand|Thai", "AR": "Argentina|Argentine"}


def bist_sorgu(code: str, adlar: List[str], lang: str) -> str:
    return " OR ".join(f'"{x}"' for x in adlar) + (f' OR "{code}"' if lang == "en" else f' OR "{code} hisse"')


def ulke_sorgu(ad: str, lang: str) -> str:
    """Bir ülkenin son iki haftalık ekonomi haberleri"""
    return (f'"{ad}"' if " " in ad else ad) + (" (ekonomi OR borsa OR enflasyon OR faiz OR sanayi)" if lang == "tr" else ' (economy OR stocks OR inflation OR "interest rates" OR exports)') + " when:14d"


# Yayındaki bölüm → ağırlığı. 2: her yazısı ekonomi sayılır, 1: tek bir ekonomi sözcüğü yeter, 0 ve altı: başlık kendini anlatmalı; harfli olan doğrudan elenir.
BOLUM_TR = dict({k: 2 for k in "ekonomi finans sirketler sektorler enerji emtia kuresel-ekonomi borsa doviz altin kripto para mevzuat".split()}, **{"is-dunyasi": 1, "gundem": 0, "dunya": 0, "sehirler": 0, "havacilik": 0, "teknoloji": 0, "haberler": 1},
           **{k: "yasam" for k in "yasam yasam-keyfi saglik egitim spor magazin kultur-sanat astroloji video-galeri astroloji-burclar otomobil-spor seyahat gastronomi".split()}, **{"yazarlar": "gorus", "kose-yazisi": "gorus", "resmi-ilan": "ilan"})
BOLUM_EN = dict({"business": 1, "technology": 0, "money": 0, "your-money": "ogut", "opinion": "gorus", "commentisfree": "gorus", "make-it": "ogut", "crosswords": "yasam", "interactive": 0},
           **{k: -1 for k in "world us us-news uk-news politics society environment australia-news global-development science climate magazine upshot nyregion media law education style inequality news".split()},
           **{k: "yasam" for k in "arts movies theater books dining travel well podcasts sports sport football fashion t-magazine television music film tv-and-radio stage culture artanddesign food lifeandstyle games realestate weather obituaries".split()})

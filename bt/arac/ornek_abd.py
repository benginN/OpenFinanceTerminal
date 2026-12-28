"""Yayımlanan tanıtım sitesinin piyasası: ABD borsasında 150 uydurma şirket, uydurma endeksler, kurlar, faizler ve küçük bir portföy.

Adların, kodların ve sayıların hiçbiri gerçek değildir; kodlar config/sec_cik.csv'deki gerçek kodlarla çakışmaz (tests/test_demo.py bakar). Sayılar birbirini tutar:
şirketin fiyatı, çarpanı, mali tablosu, temettüsü ve SEC biçimindeki kayıtları aynı şirketi anlatır; S&P 500 ile Nasdaq 100 üyelerinin değeriyle, Dow fiyatıyla ağırlıklanır.
Zar tohumludur, her çalıştırmada aynı depo çıkar. Program bu dosyayı kendisi hiç çağırmaz; bt/arac/demo.py kullanır.

    BT_OFFLINE=1 BT_DATA_DIR=/tmp/bt-test-abd python3 -m bt.arac.ornek_abd          # depoyu kurar
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import random
import shutil
import sys
import time
import zlib
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

SON = dt.date(2026, 12, 24)
AN = "2026-12-25T01:30"                    # İstanbul saatiyle: New York'ta 24 Aralık 17.30, seans kapanmış
ORNEK = "NRVN"                             # ekranlarda, kutuda ve turda örnek verilen şirket
SITE = "https://github.com/benginN/OpenFinanceTerminal"
CIK0 = 9900000                             # gerçek numaraların çok üstünde
# kod:ad:iş kolu:piyasa değeri (milyar dolar)[:Z zarar eden | :B dev]
SIRKET = """
# Teknoloji
GRPH:Graphenna Design Software Inc.:Yazılım:5.6
CLDV:Cloudvane Hosting Inc.:Bilişim hizmetleri:21
NRVN:Norvane Systems Inc.:Yazılım:3050:B
QBLT:Quobalt Semiconductor Corp.:Yarı iletken:2420:B
TELW:Telwyn Devices Inc.:Bilgisayar ve donanım:1880:B
VXLO:Vexalo Chips Inc.:Yarı iletken:412
ORBN:Orbenna Software Inc.:Yazılım:268
LUMQ:Lumaquist Networks Inc.:Ağ ve iletişim ekipmanı:187
KDRA:Kaidera Cloud Corp.:Yazılım:142
SYVN:Syvanta Data Inc.:Yazılım:96
PLXR:Pelluxor Instruments Inc.:Elektronik bileşen:71
ZENQ:Zenquary Consulting Inc.:Bilişim hizmetleri:64
MCRV:Micravelle Analog Corp.:Yarı iletken:52
FYNT:Fyntrix Security Inc.:Yazılım:38
HXLD:Hexalode Storage Corp.:Bilgisayar ve donanım:29
OPTV:Optavelle Photonics Inc.:Elektronik bileşen:17
CDXA:Codexara Tools Inc.:Yazılım:11.5
TRNQ:Tronquil Payments Software Inc.:Yazılım:7.8
WVLT:Wavelorne Radio Corp.:Ağ ve iletişim ekipmanı:4.6
BYTR:Byterrow Services Inc.:Bilişim hizmetleri:2.9
SKLX:Sklarix Sensors Inc.:Elektronik bileşen:1.7
QNTV:Quintavo Automation Inc.:Yazılım:0.85:Z
# İletişim
LNTR:Lanternelle Search Inc.:İnternet hizmetleri:2110:B
FRNW:Friendwell Platforms Inc.:İnternet hizmetleri:1240:B
STRV:Streamvale Entertainment Inc.:Eğlence:318
CMTE:Comentra Wireless Corp.:Mobil telekom:221
TLNR:Telonora Fiber Corp.:Telekom:134
PLYW:Playwick Games Inc.:Eğlence:46
BRDX:Broadexa Cable Corp.:Medya:33
NWSV:Newsvale Publishing Co.:Medya:8.4
PDCS:Podcastor Audio Inc.:Medya:3.1
AIRV:Airvanta Towers Media Inc.:Medya:1.4
# Döngüsel tüketim
EVMX:Evomarque Trucks Inc.:Otomobil:12.4:Z
COFV:Coffeevane Roasters Inc.:Otel, restoran ve eğlence:72
BZRA:Bazarra Commerce Inc.:Genel ve internet perakendesi:1960:B
VOLQ:Voltquest Motors Inc.:Otomobil:640
HMSD:Homestride Stores Inc.:Uzman perakende:356
BRGL:Burgella Restaurants Corp.:Otel, restoran ve eğlence:204
STWL:Stridewell Apparel Inc.:Giyim ve lüks ürünler:118
TRVY:Travayo Bookings Inc.:Otel, restoran ve eğlence:97
LDGX:Lodgexa Hotels Inc.:Otel, restoran ve eğlence:61
OTTO:Ottomere Parts Inc.:Uzman perakende:47
FURN:Furnella Home Corp.:Dayanıklı ev eşyası:18
RVLT:Rivelto Motorcycles Inc.:Otomobil:9.6
GLDW:Goldwick Jewelry Inc.:Giyim ve lüks ürünler:6.2
CMPQ:Camperra Outdoors Inc.:Hobi ve spor ürünleri:3.4
TOYV:Toyvane Brands Inc.:Hobi ve spor ürünleri:1.9
SOFQ:Sofaquil Interiors Inc.:Dayanıklı ev eşyası:0.7
# Temel tüketim
GRNM:Grainmoor Wholesale Corp.:Market ve eczane zinciri:432
MRTL:Martella Supermarkets Inc.:Market ve eczane zinciri:688
CLNW:Cleanwick Home Products Co.:Ev bakım ürünleri:352
FZNT:Fizzanta Beverage Co.:İçecek:288
SNKV:Snackvale Foods Inc.:Gıda:206
BRWL:Brewlond Drinks Corp.:İçecek:78
DRYM:Dairymoor Foods Inc.:Gıda:44
SKNV:Skinvara Beauty Inc.:Kişisel bakım:31
PANT:Pantrello Brands Inc.:Gıda:19
BKRY:Bakerlyn Foods Inc.:Gıda:7.1
FRMQ:Farmquist Organics Inc.:Gıda:2.2
# Sağlık
IMNV:Immunovale Therapeutics Inc.:Biyoteknoloji:34
HSPQ:Hospiquil Supply Corp.:Tıbbi cihaz ve malzeme:9.4
MEDQ:Medaquil Pharma Inc.:İlaç:742
HVQS:Havenquist Health Plans Inc.:Sağlık hizmeti:478
JNVA:Janovera Labs Inc.:İlaç:371
BXLL:Bioxelle Therapeutics Inc.:Biyoteknoloji:226
SRGC:Surgecore Devices Inc.:Tıbbi cihaz ve malzeme:174
THRP:Therapelle Instruments Inc.:Yaşam bilimleri araçları:152
CARV:Carevanta Hospitals Corp.:Sağlık hizmeti:83
GENQ:Genquora Bio Inc.:Biyoteknoloji:69
DNTV:Dentavelle Corp.:Tıbbi cihaz ve malzeme:24
RXLO:Rexalo Pharmacy Services Inc.:Sağlık hizmeti:41
DIAG:Diagnora Imaging Inc.:Tıbbi cihaz ve malzeme:13.5
NURX:Neurexa Biosciences Inc.:Biyoteknoloji:5.2:Z
VTLS:Vitalisse Digital Health Inc.:Sağlık teknolojisi:3.7
ONCV:Oncovane Medicines Inc.:Biyoteknoloji:1.6:Z
CELQ:Cellaquin Therapies Inc.:Biyoteknoloji:0.42:Z
# Finans
WLMR:Wealthmoor Advisors Inc.:Sermaye piyasası:16.5
STLH:Sterlinghall Bancorp:Banka:33
BNKA:Bankora Financial Corp.:Banka:742
MRDW:Meridwell Bancorp:Banka:318
CPTL:Capitalis Markets Group Inc.:Sermaye piyasası:246
TNDL:Tendrelle Pay Networks Inc.:Ödeme ve özel finans:566
CDVN:Cardovane Payments Inc.:Ödeme ve özel finans:421
INWL:Inswell Insurance Group Inc.:Sigorta:138
ASVN:Assurvane Life Corp.:Sigorta:72
BLKW:Blackwick Asset Management Inc.:Sermaye piyasası:127
FTHB:Fourth Harbor Bancorp:Banka:58
CDLN:Credilane Consumer Finance Inc.:Tüketici kredisi:49
EXCQ:Exchequora Exchange Group Inc.:Sermaye piyasası:88
RGNB:Regionelle Bancshares Inc.:Banka:21
PRVB:Prairievale Bank Corp.:Banka:9.2
LFMR:Lifemoor Insurance Inc.:Sigorta:12.6
MRTG:Mortgella Home Finance Inc.:Konut finansmanı:4.1
CMBK:Commonbrook Bancorp:Banka:2.4
TNYB:Tinybrook Savings Bank:Banka:0.6
# Sanayi
HMCL:Homeclima Systems Corp.:Yapı ürünleri:54
SIGQ:Signalquist Controls Inc.:Elektrikli ekipman:7.3
AERV:Aerovanta Corp.:Havacılık ve savunma:214
DFSR:Defensora Systems Inc.:Havacılık ve savunma:131
HVYM:Heavymoor Machinery Inc.:Makine:247
RLVN:Railvane Transport Corp.:Demir ve kara yolu:139
PRCL:Parcelle Logistics Inc.:Kargo ve lojistik:104
ELQT:Electrane Equipment Inc.:Elektrikli ekipman:158
FLWK:Flywick Airlines Inc.:Hava yolu:36
WSTV:Wastevale Services Inc.:Ticari hizmetler:87
TOOLX:Toolmere Industrial Corp.:Makine:63
BLDQ:Buildquist Products Inc.:Yapı ürünleri:42
PYRL:Payrollis Services Inc.:Profesyonel hizmetler:101
CNST:Constrella Engineering Corp.:İnşaat ve mühendislik:27
SHPM:Shipmoor Lines Inc.:Deniz taşımacılığı:5.8
CRLN:Cargolane Freight Inc.:Kargo ve lojistik:14.2
UNFM:Uniformelle Supply Inc.:Ticari hizmetler:8.8
DRNE:Droneva Aerospace Inc.:Havacılık ve savunma:3.3
FSTN:Fastenelle Fixings Inc.:Sanayi dağıtımı ve kiralama:74
ELVQ:Elevaquin Lifts Corp.:Makine:31
PMPS:Pumpsworth Flow Corp.:Makine:1.3
# Enerji
PTRX:Petroxane Corp.:Petrol, gaz ve yakıt:486
CRMQ:Cormoran Energy Corp.:Petrol, gaz ve yakıt:271
SHLB:Shalebrook Resources Inc.:Petrol, gaz ve yakıt:92
DRLX:Drillexa Services Inc.:Petrol hizmetleri ve ekipmanı:56
PIPV:Pipevale Midstream Inc.:Petrol, gaz ve yakıt:68
RFNQ:Refinquist Fuels Corp.:Petrol, gaz ve yakıt:37
GASB:Gasbourne Exploration Inc.:Petrol, gaz ve yakıt:15.5
WLLH:Wellhurst Oil Co.:Petrol, gaz ve yakıt:4.4
SOLQ:Solquara Renewables Inc.:Petrol hizmetleri ve ekipmanı:2.1
# Kamu hizmetleri
ELCV:Electravale Power Corp.:Elektrik dağıtımı:148
GRDW:Gridwell Utilities Inc.:Elektrik dağıtımı:89
SUNH:Sunharrow Energy Holdings Inc.:Elektrik üretimi:66
WTRV:Watervane Utilities Co.:Su:25
GSLN:Gaslorne Distribution Inc.:Doğal gaz dağıtımı:19
MLTU:Multivale Utilities Corp.:Çok hizmetli şebeke:47
WNDM:Windmoor Power Inc.:Elektrik üretimi:3.9
# Malzeme
CHMV:Chemovar Industries Inc.:Kimya:203
GLDN:Goldenreach Mining Corp.:Maden ve metal:57
STLM:Steelmarch Corp.:Maden ve metal:34
PKGV:Packavelle Inc.:Ambalaj:22
CMNT:Cementara Materials Inc.:Yapı malzemesi:61
PNTS:Paintsworth Coatings Co.:Kimya:86
LTHQ:Lithiquor Metals Inc.:Maden ve metal:6.7
PAPR:Paperwick Mills Inc.:Kağıt ve orman ürünleri:2.6
FRTL:Fertillane Corp.:Kimya:10.3
# Gayrimenkul
LGSP:Logispace Properties Trust:Sanayi ve depo GYO:112
TWRX:Towerexa Communications Trust:Özel amaçlı GYO:98
DTCV:Datacove Centers Trust:Özel amaçlı GYO:84
MLLR:Mallorne Retail Trust:Perakende GYO:59
APTH:Aparthaven Residential Trust:Konut GYO:27
STRG:Storagelle Trust:Özel amaçlı GYO:48
OFCQ:Officquarter Trust:Ofis GYO:4.8
SNRC:Seniorcrest Healthcare Trust:Sağlık GYO:39
HTLV:Hotelvane Trust:Otel GYO:2.7
"""

# sektör: net marj, F/K, piyasaya duyarlılık, yıllık büyüme, temettü verimi (%), hissenin kendi oynaklığı (günlük)
SEKTOR = {"Teknoloji": (0.27, 31, 1.25, 0.12, 0.6, 0.013), "İletişim": (0.2, 23, 1.05, 0.08, 1.0, 0.012), "Döngüsel tüketim": (0.09, 25, 1.15, 0.08, 1.1, 0.013), "Temel tüketim": (0.08, 23, 0.6, 0.04, 2.6, 0.008),
          "Sağlık": (0.16, 22, 0.75, 0.07, 1.6, 0.011), "Finans": (0.24, 14, 1.05, 0.06, 2.4, 0.010), "Sanayi": (0.12, 23, 1.0, 0.06, 1.5, 0.010), "Enerji": (0.1, 13, 0.85, 0.02, 3.5, 0.013),
          "Kamu hizmetleri": (0.13, 18, 0.5, 0.04, 3.4, 0.008), "Malzeme": (0.11, 19, 0.95, 0.03, 2.0, 0.011), "Gayrimenkul": (0.24, 32, 0.8, 0.05, 3.7, 0.010)}
IS = {"Teknoloji": ("Subscriptions", "Hardware", "Services"), "İletişim": ("Advertising", "Subscriptions", "Licensing"), "Döngüsel tüketim": ("Stores", "Online", "Membership"), "Temel tüketim": ("Packaged goods", "Fresh products", "Private label"),
      "Sağlık": ("Prescription products", "Devices", "Care services"), "Finans": ("Consumer", "Commercial", "Wealth management"), "Sanayi": ("Equipment", "Aftermarket parts", "Services"), "Enerji": ("Upstream", "Refining", "Marketing"),
      "Kamu hizmetleri": ("Regulated networks", "Generation", "Customer solutions"), "Malzeme": ("Specialty products", "Basic products", "Recycling"), "Gayrimenkul": ("Rental income", "Property services", "Development")}
NE = {"Teknoloji": "develops products and services for business and consumer technology", "İletişim": "runs communication, media and online services", "Döngüsel tüketim": "sells goods and services to consumers", "Temel tüketim": "makes and sells everyday household and food products",
      "Sağlık": "supplies products and services to patients, clinics and hospitals", "Finans": "provides financial services to households and businesses", "Sanayi": "makes equipment and provides services for industrial customers", "Enerji": "produces, moves or services energy products",
      "Kamu hizmetleri": "supplies energy or water to homes and businesses", "Malzeme": "produces materials for manufacturers and builders", "Gayrimenkul": "owns and leases property to tenants"}
SEHIR = ("Eastmere", "Port Caldry", "Lakemont Falls", "Norhaven", "Silverbrook Park", "West Harrowgate", "Pinecrest Bay", "Marlow Heights")
AD = "Averil Brannic Corvin Delphine Elowen Fenwick Gideon Hesper Isolde Jorah Kestrel Leocadia Merrit Nerys Oswin Perpetua Quillon Rosalba Sorrel Thaddeus Ursa Verity Wendeline Yorick Zinnia".split()
SOYAD = "Ashgrove-Lune Brackenvale Cindermoor Dovecrane Elmswright Fallowmere Greyloch Hollinquist Ivorsby Juniperlane Kettlewick Larkhollow Mossbrandt Nightingrove Oakenshire Pellowick Quarrymane Ravensholt Stillwaterby Thistledown Umberfield Vantongrel Wrenlocke Yarrowby".split()
KURUM = "Amberline Capital|Birchhaven Partners|Cobalt Ridge Advisors|Dunmarrow Investments|Eastlight Management|Foxglove Capital|Granite Cove Partners|Hawksmoor Lane Advisors|Ironbridge Meadow Capital|Juniper Quay Partners|Kingsfold Asset Management|Lantern Hill Trust"
YONETEN = [(9800001 + i, a, k) for i, (a, k) in enumerate(zip(KURUM.split("|"), [f"{AD[i * 2]} {SOYAD[i * 2 - 1]}" for i in range(12)]))]
# dünya endekslerinin uydurma düzeyi; yazmayan için zar atılır
DUZEY = {"SPX": 6420, "NDX": 23150, "IXIC": 21280, "DJI": 45260, "RUT": 2390, "SPXEW": 7480, "SOX": 5920, "BKX": 146, "DJT": 16240, "MID": 3260, "SML": 1420, "SPTSX": 27400, "TSX60": 1640, "IBOV": 141000, "MEXBOL": 58300, "SX5E": 5390, "SXXP": 552, "DAX": 23600, "UKX": 9150, "UKM": 21800, "CAC": 7820,
         "FTSEMIB": 41800, "IBEX": 14900, "AEX": 912, "SMI": 12150, "NKY": 41900, "TPX": 2940, "HSI": 24800, "SHCOMP": 3610, "KOSPI": 3180, "TWSE": 23400, "NIFTY": 24900, "AS51": 8740, "STI": 4180, "VIX": 15.4, "VXN": 19.2, "VVIX": 92, "MOVE": 84, "GVZ": 17.5, "OVX": 33,
         "XAUUSD": 3240, "GC1": 3252, "XAGUSD": 37.4, "SI1": 37.6, "XPTUSD": 1290, "PL1": 1296, "XPDUSD": 1120, "BRENT": 68.4, "WTI": 64.7, "NG1": 3.45, "RB1": 2.02, "HO1": 2.31, "HG1": 4.62, "TIO1": 98, "W1": 548, "C1": 432, "S1": 1035, "KC1": 312, "SB1": 16.4, "CT1": 67.5, "CC1": 7650, "OJ1": 268,
         "BTCUSD": 98400, "ETHUSD": 3620, "BNBUSD": 742, "XRPUSD": 2.41, "SOLUSD": 178, "ADAUSD": 0.71, "DOGEUSD": 0.192, "TRXUSD": 0.31, "AVAXUSD": 24.6, "LINKUSD": 17.9, "DOTUSD": 4.1, "LTCUSD": 104}
KUR = {a: float(b) for a, _, b in (x.partition("=") for x in """EURUSD=1.14 GBPUSD=1.32 AUDUSD=0.66 NZDUSD=0.6 USDJPY=147.5 USDCHF=0.82 USDCAD=1.37 USDCNY=7.14 USDCNH=7.14 USDINR=86.4 USDBRL=5.48 USDMXN=18.7 USDZAR=17.8 USDRUB=81 USDPLN=3.72 USDHUF=348
    USDRON=4.45 USDCZK=21.6 USDKRW=1382 USDIDR=16240 USDTHB=32.6 USDSGD=1.29 USDHKD=7.82 USDILS=3.41 USDEGP=48.9 USDUAH=41.6 USDKZT=521 USDAZN=1.7 USDGEL=2.71 USDSAR=3.75 USDAED=3.67 USDQAR=3.64 USDKWD=0.31 USDSEK=9.62 USDNOK=10.1 USDDKK=6.55 USDISK=123
    USDMYR=4.24 USDPHP=56.8 USDTWD=30.1 USDVND=26100 USDCOP=4050 USDCLP=948 USDARS=1320 DXY=98.6 USDTRY=42""".split())}
FAIZ = {"US1M": 3.72, "US3M": 3.68, "US6M": 3.62, "US1Y": 3.55, "US2Y": 3.52, "US3Y": 3.55, "US5Y": 3.71, "US7Y": 3.92, "US10Y": 4.14, "US20Y": 4.68, "US30Y": 4.74, "US10YTIP": 1.86, "DE1Y": 1.95, "DE2Y": 1.98, "DE3Y": 2.04, "DE5Y": 2.24, "DE7Y": 2.41, "DE10Y": 2.63, "DE15Y": 2.92, "DE20Y": 3.08, "DE30Y": 3.16,
        "UK2Y": 3.78, "UK5Y": 3.94, "UK10Y": 4.52, "UK30Y": 5.31, "FR2Y": 2.16, "FR5Y": 2.71, "FR10Y": 3.38, "FR30Y": 4.12, "IT2Y": 2.18, "IT5Y": 2.74, "IT10Y": 3.49, "IT30Y": 4.35, "ES2Y": 2.05, "ES10Y": 3.21, "GR2Y": 2.02, "GR10Y": 3.34, "PT10Y": 3.06, "NL10Y": 2.79, "CH2Y": 0.05, "CH10Y": 0.34, "SE10Y": 2.51, "HU10Y": 6.92,
        "JP2Y": 0.84, "JP3Y": 0.9, "JP5Y": 1.08, "JP10Y": 1.58, "JP20Y": 2.44, "JP30Y": 2.96, "JP40Y": 3.18, "CN2Y": 1.42, "CN10Y": 1.72, "KR10Y": 2.81, "IN10Y": 6.38, "ID10Y": 6.52, "AU2Y": 3.36, "AU3Y": 3.4, "AU5Y": 3.68, "AU10Y": 4.28, "NZ10Y": 4.41, "CA2Y": 2.71, "CA5Y": 2.94, "CA10Y": 3.42, "CA30Y": 3.74, "MX10Y": 9.2,
        "BR2Y": 13.4, "BR10Y": 13.9, "ZA10Y": 9.6, "TR2Y": 36.5, "TR10Y": 29.8}
# programın kıyas diye kullandığı borsa fonları: yalnız kodu ve neyi izlediği kalır, ihraççısı ve sayıları uydurmadır → (izlediği, fiyatı, yıllık dağıtımı %)
FON = {"SPY": "S&P 500", "QQQ": "Nasdaq 100", "IWM": "Russell 2000", "EEM": "Emerging markets", "EFA": "Developed markets ex US", "TLT": "Long-term US Treasury", "HYG": "High-yield bond", "LQD": "Investment-grade bond", "EMB": "Emerging market bond", "GLD": "Gold", "SLV": "Silver", "GDX": "Gold miners", "TUR": "Turkey",
       "EWZ": "Brazil", "EZA": "South Africa", "EWW": "Mexico", "INDA": "India", "EPOL": "Poland", "EWY": "South Korea", "FXI": "China", "XLK": "US technology", "XLF": "US financials", "XLV": "US health care", "XLY": "US consumer cyclical", "XLP": "US consumer staples", "XLE": "US energy", "XLI": "US industrials", "XLB": "US materials",
       "XLU": "US utilities", "XLRE": "US real estate", "XLC": "US communication", "VT": "World stocks"}
FON_IZ = {"SPY": ("SPX", 0.1, 1.2), "QQQ": ("NDX", 0.024, 0.6), "IWM": ("RUT", 0.1, 1.2), "GLD": ("XAUUSD", 0.092, 0), "SLV": ("XAGUSD", 0.92, 0), "TLT": (-16.0, 88, 4.3), "HYG": (-3.5, 80, 6.2), "LQD": (-8.0, 109, 4.6), "EMB": (-6.5, 93, 5.2)}
FON_SEK = dict(zip("XLK XLF XLV XLY XLP XLE XLI XLB XLU XLRE XLC".split(), ("Teknoloji", "Finans", "Sağlık", "Döngüsel tüketim", "Temel tüketim", "Enerji", "Sanayi", "Malzeme", "Kamu hizmetleri", "Gayrimenkul", "İletişim")))
# makro seriler: bugünkü değer, yıllık artış (%) ya da None: düzey etrafında salınır; oynaklık
SERI = {"USCPI": (326.4, 2.7, 0.0008), "USCORE": (333.1, 3.0, 0.0006), "USPCE": (128.9, 2.8, 0.0005), "USUNEMP": (4.3, None, 0.07), "USNFP": (159800, 1.0, 0.0006), "USCLAIMS": (226000, None, 6500), "USGDP": (23950, 2.1, 0.003), "USM2": (22400, 4.2, 0.002), "USBS": (6540000, -3.0, 0.002),
        "USBE10": (2.31, None, 0.02), "HYSPREAD": (3.05, None, 0.05), "IGSPREAD": (0.86, None, 0.01), "EMSPREAD": (1.62, None, 0.02), "NFCI": (-0.52, None, 0.02), "USSENT": (58.4, None, 2.4), "EZCPI": (129.6, 2.1, 0.0012), "ECBRATE": (2.0, None, 0), "TLREF": (37.0, None, 0.05)}


def sirketler() -> List[dict]:
    out, sk = [], ""
    for s in SIRKET.strip().splitlines():
        if s.startswith("#"):
            sk = s[2:]
            continue
        k, ad, kol, mc, *z = s.split(":")
        out.append({"k": k, "ad": ad, "sk": sk, "kol": kol, "mc": float(mc) * 1e9, "zarar": "Z" in z, "cik": CIK0 + len(out) + 1, "cusip": f"9X{zlib.crc32(k.encode()) % 10 ** 7:07d}"})
    return out


# --- ortam ------------------------------------------------------------------------------------------------------------------
def saat(an: str = AN) -> None:
    """Programın gördüğü zamanı kurar; oradan akmaya devam eder."""
    from bt.core import cal
    asil, bas = time.time, time.time()
    t0 = dt.datetime.strptime(an, "%Y-%m-%dT%H:%M").replace(tzinfo=cal.TZ).timestamp()
    time.time = lambda: t0 + asil() - bas
    cal.now = lambda: dt.datetime.fromtimestamp(time.time(), cal.TZ)


def yapilandir(yer: Path) -> None:
    """config/ klasörünün kopyası: gerçek şirket numaraları, ünlü yatırımcılar, borsa fonları ve merkez bankası anketleri yerine uydurmaları."""
    from bt.core import paths
    shutil.rmtree(yer, ignore_errors=True)
    shutil.copytree(paths.CONFIG, yer)
    (yer / "sec_cik.csv").write_text("kod,cik\n" + "".join(f"{x['k']},{x['cik']}\n" for x in sirketler()), encoding="utf-8")
    (yer / "sec_onceki.csv").write_text("cik,onceki,not\n", encoding="utf-8")
    (yer / "unluler.csv").write_text("cik;ad;kisi\n" + "".join(f"{c};{a};{k}\n" for c, a, k in YONETEN), encoding="utf-8")
    (yer / "faizanket.csv").write_text("", encoding="utf-8")
    oku = lambda ad: [x.rstrip("\n").split(";") for x in (yer / ad).read_text(encoding="utf-8").splitlines() if x.strip()]
    yaz = lambda ad, xs: (yer / ad).write_text("".join(";".join(x) + "\n" for x in xs), encoding="utf-8")
    dunya = oku("dunya.csv")
    dunya += [["VT", "VT", "US", "ETF", "VT", *x[5:]] for x in dunya if x[0] == "SPY"]
    yaz("dunya.csv", [[x[0], FON[x[0]] + " fund", *x[2:]] if len(x) > 2 and x[2] == "US" and x[0] in FON else x for x in dunya])
    yaz("etf.csv", [x if x[0].startswith("#") else [x[0], FON[x[0]] + " fund", *x[2:8], "Sample funds", x[9], "", ""] for x in oku("etf.csv") if x[0].startswith("#") or x[0] in FON])


def yama(config: Path) -> None:
    """Hem depoyu kuran hem siteyi çeken sunucu süreci bununla açılır. Program dosyaları değişmez."""
    from bt.core import paths
    from bt.fn import grafik, seri
    from bt.model import ev, sina
    from bt.sources import news
    saat()
    paths.CONFIG = config
    ev.HISSE["US"] = ORNEK
    news.FEEDS.clear()
    news.FEEDS["ornek"] = ("Sample News", SITE, "en")
    grafik.intraday = _gunici
    sina._indir = _kapanislar
    seri.KUME = (("US inflation and the Fed rate", "USCPI.Y, FEDFUNDS"), ("Core inflation, two measures", "USCORE.Y, USPCE.Y"), ("Growth and unemployment", "USGDP.Y, USUNEMP"), ("Yield curve", "US10Y2Y, US10Y3M"), ("Credit spreads", "HYSPREAD, IGSPREAD"))


def _kapanislar(rs: Dict[str, dict], tick: Any) -> Dict[str, Dict[int, float]]:
    """Strateji sınamasının uzun geçmişi depodan gelir."""
    from bt.core.db import mdb
    return {c: dict(mdb.tuples("SELECT d,c FROM bars WHERE inst=?", r["id"])) for c, r in rs.items()}


def _gunici(r: dict, n: int, adim: int, ext: bool = False) -> Tuple[List[dict], str]:
    """Son n günün dakikaları, günün mumundan üretilir: ilk nokta açılış, son nokta kapanış. ext: önünde ve ardında seans dışının seyrek noktaları."""
    from bt.core import tr
    from bt.core.db import mdb
    from bt.model import borsa
    b = borsa.of(r) or (borsa.by_index(r["sym"]) if r["kind"] == "W" else None)
    out = []
    for d, o, h, l, c in mdb.tuples("SELECT d,o,h,l,c FROM bars WHERE inst=? ORDER BY d DESC LIMIT ?", r["id"], n)[::-1]:
        g = tr.to_date(d)
        ss = borsa.sessions(b, g) if b else [tuple(dt.datetime.combine(g, dt.time(s), dt.timezone.utc) for s in (0, 23))]
        if not ss:
            continue
        ts = [t for s in ss for t in range(int(s[0].timestamp()), int(s[1].timestamp()) + 1, 60)]
        z, y = random.Random(f"{r['sym']}{d}"), [0.0]
        for _ in ts[1:]:
            y.append(y[-1] + z.gauss(0, 1))
        m = len(ts) - 1
        y = [a - y[-1] * i / m for i, a in enumerate(y)]                     # başı ve sonu sıfır olan yürüyüş
        k = 0.8 * (h - l) / ((max(y) - min(y)) or 1)
        gun = [{"t": t, "c": round(min(h, max(l, o + (c - o) * i / m + a * k)), 4)} for i, (t, a) in enumerate(zip(ts, y)) if i % adim == 0 or i == m]
        w = borsa.extended(b, g) if ext else None
        if w:
            sn = max(adim, 5) * 60
            on, son = range(int(w[0].timestamp()), ts[0], sn), range(ts[-1] + sn, int(w[1].timestamp()), sn)
            gun = ([{"t": t, "c": round(o + (h - l) * 0.12 * z.gauss(0, 1), 4), "s": 1} for t in on] + gun
                   + [{"t": t, "c": round(c + (h - l) * 0.06 * z.gauss(0, 1), 4), "s": 2} for t in son])
        out += gun
    return out, "Yahoo Finance"


# --- takvim -----------------------------------------------------------------------------------------------------------------
def _tatil(y: int) -> set:
    n = lambda ay, wd, k: next(d for d in (dt.date(y, ay, 1) + dt.timedelta(i) for i in range(31)) if d.weekday() == wd and (d.day - 1) // 7 == k - 1)
    a, b, c = y % 19, y // 100, y % 100                                      # paskalya
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    l = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    q = h + l - 7 * ((a + 11 * h + 22 * l) // 451) + 114
    pas = dt.date(y, q // 31, q % 31 + 1)
    son_pzt = max(d for d in (dt.date(y, 5, 31) - dt.timedelta(i) for i in range(7)) if d.weekday() == 0)
    kay = lambda d: d - dt.timedelta(1) if d.weekday() == 5 else d + dt.timedelta(1) if d.weekday() == 6 else d
    return {kay(dt.date(y, 1, 1)), n(1, 0, 3), n(2, 0, 3), pas - dt.timedelta(2), son_pzt, kay(dt.date(y, 6, 19)), kay(dt.date(y, 7, 4)), n(9, 0, 1), n(11, 3, 4), kay(dt.date(y, 12, 25))}


def gunler(yil: int = 5) -> List[dt.date]:
    t = {d for y in range(SON.year - yil - 1, SON.year + 1) for d in _tatil(y)}
    d, out = SON.replace(year=SON.year - yil), []
    while d <= SON:
        if d.weekday() < 5 and d not in t:
            out.append(d)
        d += dt.timedelta(1)
    return out


_ymd = lambda d: d.year * 10000 + d.month * 100 + d.day
_iso = lambda d: f"{d:%Y-%m-%d}"
CEYREK = [dt.date(y, m, 31 if m in (3, 12) else 30) for y in range(2021, 2027) for m in (3, 6, 9, 12)][:23]          # 2021/1 – 2026/3


# --- fiyat ------------------------------------------------------------------------------------------------------------------
def _mum(r: random.Random, c: List[float], oyn: float, kesir: int = 2) -> List[tuple]:
    out, e = [], c[0]
    for x in c:
        o = e * math.exp(r.gauss(0, oyn / 3))
        out.append(tuple(round(v, kesir) for v in (o, max(o, x) * (1 + abs(r.gauss(0, oyn / 3))), min(o, x) * (1 - abs(r.gauss(0, oyn / 3))), x)))
        e = x
    return out


def _yol(r: random.Random, son: float, ret: List[float]) -> List[float]:
    """Getirilerden, son değeri `son` olan yol"""
    x, out = 0.0, []
    for y in ret:
        x += y
        out.append(x)
    return [son * math.exp(y - out[-1]) for y in out]


def _salin(r: random.Random, n: int, son: float, oyn: float, geri: float = 0.01) -> List[float]:
    """Kendi düzeyine dönen dizi (faiz, oynaklık, işsizlik); sonu `son`dur."""
    x, out = 0.0, []
    for _ in range(n):
        x += -geri * x + r.gauss(0, oyn)
        out.append(x)
    return [son + y - out[-1] * (i + 1) / n for i, y in enumerate(out)]


TUZ: Dict[str, str] = {"NRVN": "c"}                 # yolu beğenilmeyen şirketin tohumuna eklenir


class Piyasa:
    """Günler, ortak etkenler ve şirketlerin yolu"""

    def __init__(self) -> None:
        self.r = r = random.Random(20261224)
        self.G = gunler()
        self.g = [_ymd(d) for d in self.G]
        n = len(self.G)
        # ortak hareket: oynaklığı kümelenir, iki düzeltme dönemi vardır
        s, self.m = 0.007, []
        for i in range(n):
            s = max(0.0045, min(0.016, s * math.exp(r.gauss(0, 0.06)) * (0.007 / s) ** 0.03))
            kay = -0.0021 if 60 <= i < 190 else -0.003 if 800 <= i < 845 else 0.0009
            self.m.append(r.gauss(kay, s))
        self.m[-1] = 0.0024                         # son gün: hafif artı, sektörler ve hisseler karışık
        self.sek = {k: [r.gauss(0.0, 0.0042) for _ in range(n)] for k in SEKTOR}
        self.S = sirketler()
        self.ds: Dict[str, List[dt.date]] = {}
        self.c: Dict[str, List[float]] = {}
        for x in self.S:
            self._sirket(x)

    def _sirket(self, x: dict) -> None:
        r = random.Random("p" + TUZ.get(x["k"], "") + x["k"])
        nm, fk, be, bu, tv, oy = SEKTOR[x["sk"]]
        kucuk = max(0.0, math.log10(2e10 / x["mc"])) if x["mc"] < 2e10 else 0.0
        x["beta"] = round(be * r.uniform(0.75, 1.25), 2)
        x["oy"] = oy * r.uniform(0.85, 1.25) * (1 + 0.35 * kucuk) * (1.5 if x["zarar"] else 1)
        x["buyume"] = bu * r.uniform(0.3, 1.9) + (0.05 if x["mc"] > 1e12 else 0)
        # bilanço günleri: çeyrek bitiminden 17–40 gün sonra, büyük şirket önce
        x["erg"] = 17 + int(r.uniform(0, 10)) + (0 if x["mc"] > 1e11 else 9)
        x["er"] = []
        for q in CEYREK:
            d = q + dt.timedelta(x["erg"] + (9 if q.month == 12 else 0) + r.randint(-1, 1))
            while d not in self._acik():
                d += dt.timedelta(1)
            x["er"].append(d)
        x["ssz"] = [r.gauss(0.02, 0.05) for _ in CEYREK]                      # beklentiye göre sapma: sıçramanın yönü de bundan
        jump = {_ymd(d): max(-0.12, min(0.12, s * 0.75 + r.gauss(0, 0.018))) for d, s in zip(x["er"], x["ssz"])}
        kay = (x["buyume"] - 0.07) / 252
        ret = [max(-0.11, min(0.11, x["beta"] * m + s + r.gauss(kay, x["oy"]) + jump.get(g, 0))) for m, s, g in zip(self.m, self.sek[x["sk"]], self.g)]
        x["jump"] = jump
        px = round(math.exp(r.uniform(math.log(28), math.log(420))) * (0.35 if x["mc"] < 3e9 else 1), 2)
        self.c[x["k"]] = [round(v, 2) for v in _yol(r, px, ret)]
        x["px"], x["n"] = px, float(round(x["mc"] / px / 1e5) * 1e5)

    HAFTA = [dt.date(2006, 1, 6) + dt.timedelta(7 * i) for i in range(833)]               # 2021 sonuna dek cumalar: eski yılların haftalık mumları
    _hm: List[float] = []

    def hafta(self) -> List[float]:
        """Eski yılların ortak haftalık hareketi: 2008 ile 2020 başındaki çöküşler yerinde, büyüklükleri uydurma"""
        if not self._hm:
            r = random.Random(2006)
            for d in self.HAFTA:
                g = _ymd(d)
                k, o = (-0.0125, 0.034) if 20071012 <= g <= 20090306 else (-0.075, 0.03) if 20200221 <= g <= 20200320 else (0.018, 0.022) if 20200321 <= g <= 20200901 else (0.0035, 0.018)
                self._hm.append(r.gauss(k, o))
        return self._hm

    def eski(self, tohum: str, ilk: float, beta: float, oy: float, kay: float = 0.0, bas: int = 0) -> List[tuple]:
        """[(cuma, açılış, yüksek, düşük, kapanış)]: günlük geçmişin ilk fiyatına bağlanır"""
        r = random.Random("w" + tohum)
        ds, ms = self.HAFTA, self.hafta()
        ys = _yol(r, ilk, [beta * m + r.gauss(kay, oy) for m in ms])
        return [(_ymd(d), *m) for d, m in zip(ds, _mum(r, ys, max(0.004, oy + 0.01 * abs(beta)), 5 if ilk < 5 else 2)) if _ymd(d) >= bas]

    _set: set = set()

    def _acik(self) -> set:
        if not self._set:
            self._set = set(gunler(6))
        return self._set


def _uyeler(S: List[dict]) -> Dict[str, List[str]]:
    by = sorted(S, key=lambda x: -x["mc"])
    nas = [x["k"] for x in by if x["sk"] in ("Teknoloji", "İletişim", "Döngüsel tüketim", "Sağlık") or x["k"] in ("CLNW", "BRWL", "SUNH", "PYRL")]
    return {"SP500": [x["k"] for x in by if x["mc"] >= 1.6e10], "NASDAQ100": nas[:40], "DOW30": [x["k"] for x in by if x["mc"] > 1.4e11 and x["k"] not in ("LNTR", "FRNW", "VOLQ")][:30],
            "SP400": [x["k"] for x in by if 4e9 <= x["mc"] < 1.6e10], "SP600": [x["k"] for x in by if x["mc"] < 4e9]}


# --- mali tablo ---------------------------------------------------------------------------------------------------------------
def tablo(x: dict) -> List[Dict[str, float]]:
    """23 çeyreğin kalemleri (wfin adlarıyla). Son 12 ayın kârı, bugünkü değerin F/K'sına denk gelir; bilanço denktir, nakdin değişimi üç akımın toplamıdır."""
    r = random.Random("t" + x["k"])
    marj, fk = SEKTOR[x["sk"]][:2]
    marj *= r.uniform(0.65, 1.35) * (1.25 if x["mc"] > 1e12 else 1)
    fk *= r.uniform(0.7, 1.3) * (1 + 1.5 * (x["buyume"] - SEKTOR[x["sk"]][3]))
    if x["zarar"]:
        marj, yil = -r.uniform(0.08, 0.35), x["mc"] / r.uniform(3, 7)
    else:
        yil = x["mc"] / fk / marj                                             # son 12 ayın geliri
    banka, sigorta = x["kol"] == "Banka", x["kol"] == "Sigorta"
    n = len(CEYREK)
    mev = {3: r.uniform(-0.04, 0.0), 6: 0.0, 9: r.uniform(-0.01, 0.02), 12: 0.0}
    mev[12] = -sum(mev.values()) + (0.12 if x["kol"] in ("Uzman perakende", "Genel ve internet perakendesi", "Bilgisayar ve donanım") else 0)
    g, y = [], 0.0
    for i, q in enumerate(CEYREK):
        y += math.log(1 + x["buyume"]) / 4 + r.gauss(0, 0.009) + x["ssz"][i] * 0.12
        g.append(math.exp(y) * (1 + mev[q.month]))
    top = sum(g[-4:])
    brut = max(0.1, min(0.88, {"Teknoloji": 0.62, "İletişim": 0.52, "Sağlık": 0.55, "Temel tüketim": 0.32, "Döngüsel tüketim": 0.36, "Enerji": 0.3, "Gayrimenkul": 0.62, "Kamu hizmetleri": 0.42}.get(x["sk"], 0.36) * r.uniform(0.8, 1.2)))
    brut = max(brut, marj / 0.79 + 0.09)
    arge = {"Teknoloji": 0.13, "Sağlık": 0.12, "İletişim": 0.09, "Sanayi": 0.03, "Malzeme": 0.02}.get(x["sk"], 0.0) * r.uniform(0.6, 1.4)
    arge = min(arge, max(0.0, (brut - max(marj, 0) / 0.79) * 0.6))
    cap, dep = {"Kamu hizmetleri": (0.24, 0.14), "Enerji": (0.12, 0.08), "Gayrimenkul": (0.2, 0.22), "Teknoloji": (0.07, 0.045), "İletişim": (0.1, 0.07)}.get(x["sk"], (0.05, 0.035))
    k = r.uniform(0.7, 1.35)
    # yıllık gelire oranla bilanço
    B = {"rec": 0.13 * k, "inv": 0.0 if x["sk"] in ("İletişim", "Finans", "Gayrimenkul") else 0.09 * k, "ppe": cap * 6, "goodwill": 0.22 * k, "intang": 0.09 * k, "oth": 0.12, "pay": 0.09 * k, "ocl": 0.13, "oll": 0.09,
         "borc": {"Kamu hizmetleri": 1.9, "Gayrimenkul": 2.6, "Teknoloji": 0.24}.get(x["sk"], 0.42) * k, "kasa": 0.24 * k * (1.7 if x["sk"] == "Teknoloji" else 1) * (4 if x["zarar"] else 1)}
    tem = 0.0 if x["zarar"] or x["buyume"] > 0.16 and x["k"] != ORNEK or r.random() < 0.2 else min(0.75 if x["sk"] != "Gayrimenkul" else 1.3, SEKTOR[x["sk"]][4] / 100 * r.uniform(0.7, 1.3) * fk)          # kârın dağıtılan payı
    x["tem"] = tem
    out: List[Dict[str, float]] = []
    re, kasa0 = None, None
    for i, q in enumerate(CEYREK):
        v = g[i] / top * yil
        a = 4 * v if i < 3 else sum(g[i - 3:i + 1]) / top * yil
        mj = marj * (1 - 0.012 * (n - 1 - i) * r.uniform(0, 1)) + abs(marj) * (0.6 * x["ssz"][i] + r.gauss(0, 0.03))
        net = v * mj
        pay = x["n"] * (1 + (0.0022 if not x["zarar"] else -0.012) * (n - 1 - i))
        s: Dict[str, float] = {"rev": v}
        if banka:
            pbt = net / 0.8
            s.update(nii=0.62 * v, nonii=0.38 * v, prov=0.07 * v)
            s["nie"] = v - s["prov"] - pbt
            s.update(intinc=1.35 * v, intexp=0.73 * v, pbt=pbt)
            st = {"cash": 2.1 * a, "loans": 12.5 * a, "ppe": 0.25 * a, "goodwill": 0.4 * a, "assets": 24 * a, "deposits": 17.5 * a, "debtst": 0.5 * a, "debtlt": 1.5 * a}
            st["liab"] = (24 - 2.35) * a
        elif sigorta:
            pbt = net / 0.8
            s.update(prem=0.86 * v, claims=0.62 * v, intexp=0.008 * v, pbt=pbt)
            st = {"cash": 0.15 * a, "invest": 3.1 * a, "goodwill": 0.15 * a, "assets": 4.6 * a, "debtst": 0.02 * a, "debtlt": 0.25 * a, "liab": 3.75 * a}
        else:
            faiz = B["borc"] * a * 0.0105
            pbt = net / 0.79 if net > 0 else net
            fgel = B["kasa"] * a * 0.007
            op = pbt + faiz - fgel
            gr = max(brut, (op / v if v else 0) + arge + 0.04) * v
            s.update(cogs=v - gr, gross=gr, rd=arge * v, sga=gr - arge * v - op, opex=gr - op, op=op, ebit=pbt + faiz, intexp=faiz, intinc=fgel, pbt=pbt, dep=dep * v)
            if not arge:
                s.pop("rd")
            st = {k_: B[k_] * a for k_ in ("rec", "inv", "ppe", "goodwill", "intang", "pay")}
            st.update(cashst=B["kasa"] * a, cash=B["kasa"] * a * 0.62, debtst=B["borc"] * a * 0.1, debtlt=B["borc"] * a * 0.9)
            st["ca"] = st["cashst"] + st["rec"] + st["inv"] + B["oth"] * a * 0.4
            st["assets"] = st["ca"] + st["ppe"] + st["goodwill"] + st["intang"] + B["oth"] * a * 0.6
            st["cl"] = st["pay"] + st["debtst"] + B["ocl"] * a
            st["liab"] = st["cl"] + st["debtlt"] + B["oll"] * a
            if st["liab"] > 0.86 * st["assets"]:
                st["ppe"] += st["liab"] / 0.8 - st["assets"]
                st["assets"] = st["liab"] / 0.8
        st["debt"] = st["debtst"] + st["debtlt"]
        st["eq"] = st["assets"] - st["liab"]
        st["tbv"] = st["eq"] - st.get("goodwill", 0) - st.get("intang", 0)
        re = st["eq"] * 0.7 if re is None else re + net * (1 - tem)
        st["re"] = min(re, st["eq"] * 0.95) if not x["zarar"] else -abs(st["eq"]) * (0.5 + 0.04 * i)
        s.update(tax=pbt - net, net=net, norm=net, sbc=(0.07 if x["sk"] == "Teknoloji" else 0.012) * v)
        s["cfo"] = net + s.get("dep", 0.03 * v) + s["sbc"] * 0.8 + r.gauss(0, 0.012) * v
        s["capex"] = -(cap if not (banka or sigorta) else 0.02) * v * r.uniform(0.88, 1.12)
        s["acq"] = -0.02 * v if r.random() < 0.15 else 0.0
        s["cfi"] = s["capex"] + s["acq"] - 0.01 * v
        s["divp"] = -tem * max(net, sum(o["net"] for o in out[-3:] + [s]) / min(4, len(out) + 1) if out else net, 0)
        dn = st["cash"] - (kasa0 if kasa0 is not None else st["cash"] * 0.98)
        kasa0 = st["cash"]
        s["cff"] = dn - s["cfo"] - s["cfi"]
        art = s["cff"] - s["divp"]
        s["debtin"], s["debtout"] = 0.05 * v + max(0.0, art), -0.05 * v
        s["buyback"] = min(0.0, art)
        out.append({**s, **st, "n": pay})
    return out


AKIS = {"rev", "nii", "nonii", "prov", "nie", "intinc", "intexp", "pbt", "prem", "claims", "cogs", "gross", "rd", "sga", "opex", "op", "ebit", "dep", "tax", "net", "norm", "sbc", "cfo", "capex", "acq", "cfi", "divp", "cff", "debtin", "debtout", "buyback"}
# SEC'in kalem adları; eksi işaretli çıkışlar belgede artı yazılır
_SEC = {"rev": "Revenues", "cogs": "CostOfRevenue", "gross": "GrossProfit", "rd": "ResearchAndDevelopmentExpense", "sga": "SellingGeneralAndAdministrativeExpense", "opex": "OperatingExpenses", "op": "OperatingIncomeLoss", "intexp": "InterestExpense",
        "nii": "InterestIncomeExpenseNet", "nonii": "NoninterestIncome", "nie": "NoninterestExpense", "prov": "ProvisionForLoanLeaseAndOtherLosses", "prem": "PremiumsEarnedNet", "claims": "PolicyholderBenefitsAndClaimsIncurredNet",
        "pbt": "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "tax": "IncomeTaxExpenseBenefit", "net": "NetIncomeLoss", "cfo": "NetCashProvidedByUsedInOperatingActivities", "dep": "DepreciationDepletionAndAmortization",
        "sbc": "ShareBasedCompensation", "capex": "PaymentsToAcquirePropertyPlantAndEquipment", "acq": "PaymentsToAcquireBusinessesNetOfCashAcquired", "cfi": "NetCashProvidedByUsedInInvestingActivities", "divp": "PaymentsOfDividends",
        "buyback": "PaymentsForRepurchaseOfCommonStock", "debtin": "ProceedsFromIssuanceOfLongTermDebt", "debtout": "RepaymentsOfLongTermDebt", "cff": "NetCashProvidedByUsedInFinancingActivities",
        "assets": "Assets", "ca": "AssetsCurrent", "cash": "CashAndCashEquivalentsAtCarryingValue", "rec": "AccountsReceivableNetCurrent", "inv": "InventoryNet", "loans": "FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss",
        "ppe": "PropertyPlantAndEquipmentNet", "goodwill": "Goodwill", "intang": "IntangibleAssetsNetExcludingGoodwill", "liab": "Liabilities", "cl": "LiabilitiesCurrent", "pay": "AccountsPayableCurrent", "deposits": "Deposits",
        "debtst": "LongTermDebtCurrent", "debtlt": "LongTermDebtNoncurrent", "eq": "StockholdersEquity", "re": "RetainedEarningsAccumulatedDeficit", "sti": "ShortTermInvestments"}


def _yuvar(v: float, b: float) -> float:
    return float(round(v / b) * b)


class Sec:
    """Bir şirketin SEC kayıtları: bildirim listesi, mali kalemler, satış dağılımı, yönetici işlemleri. Biçimler kurumun verdiğinin aynısıdır."""

    def __init__(self, P: Piyasa, x: dict, T: List[Dict[str, float]]):
        self.P, self.x, self.T, self.r = P, x, T, random.Random("s" + x["k"])
        self.no = 0
        self.d: List[list] = []
        self.rapor: List[Tuple[str, str, dt.date]] = []                       # çeyreğin raporu: (no, tür, gün)

    def bildir(self, tur: str, gun: dt.date, donem: dt.date, madde: str = "", ad: str = "", saat_: int = 21, dk: int = 5, uz: str = "htm") -> str:
        self.no += 1
        no = f"{self.x['cik']:010d}-{gun.year % 100:02d}-{self.no:06d}"
        ts = int(dt.datetime(gun.year, gun.month, gun.day, saat_, dk, tzinfo=dt.timezone.utc).timestamp())
        self.d.append([no, tur, _ymd(gun), _ymd(donem), ts, madde, f"{self.x['k'].lower()}-{_ymd(donem)}-{self.no}.{uz}", ad or tur, tur in ("10-K", "10-Q"), 900 + self.no])
        return no

    def raporlar(self) -> None:
        r, x = self.r, self.x
        for i, q in enumerate(CEYREK):
            e = x["er"][i]
            once = x["erg"] % 2 == 0                                         # bilançoyu sabah açıklayanlar ve akşam açıklayanlar
            self.bildir("8-K", e if once else max(d for d in self.P._acik() if d < e), q, "2.02,9.01", "Quarterly results", 12 if once else 21, 0 if once else 10)
            g = e + dt.timedelta(r.randint(1, 6))
            while g.weekday() > 4:
                g += dt.timedelta(1)
            t = "10-K" if q.month == 12 else "10-Q"
            self.rapor.append((self.bildir(t, g, q), t, g))
            if q.month == 12:
                self.bildir("DEF 14A", g + dt.timedelta(38), g + dt.timedelta(75))
                self.bildir("8-K", g + dt.timedelta(78), g + dt.timedelta(76), "5.07", "Annual meeting")
                self.bildir("SCHEDULE 13G/A", dt.date(g.year, 2, 12), dt.date(g.year - 1, 12, 31))
        for _ in range(9):
            d = self.P.G[r.randrange(40, len(self.P.G) - 3)]
            self.bildir("8-K", d, d, r.choice(("1.01,9.01", "5.02", "7.01,9.01", "8.01", "8.01,9.01", "2.03", "5.02,9.01")), "Current report")

    def kalemler(self) -> dict:
        """companyfacts yanıtı"""
        f: Dict[str, Any] = {}
        x, T, R = self.x, self.T, self.rapor
        bir = 1e6 if x["mc"] > 5e9 else 1e5

        def koy(ad: str, i: int, v: float, bas: dt.date = None, birim: str = "USD") -> None:
            no, tur, g = R[i]
            z = {"end": _iso(CEYREK[i]), "val": v, "accn": no, "fy": CEYREK[i].year, "fp": "FY" if tur == "10-K" else f"Q{CEYREK[i].month // 3}", "form": tur, "filed": _iso(g)}
            f.setdefault(ad, {"units": {}})["units"].setdefault(birim, []).append(dict({"start": _iso(bas)}, **z) if bas else z)
        for i, q in enumerate(CEYREK):
            t = dict(T[i], sti=T[i]["cashst"] - T[i]["cash"]) if "cashst" in T[i] else T[i]
            c = q.month // 3
            for k, ad in _SEC.items():
                if k not in t:
                    continue
                if k not in AKIS:
                    koy(ad, i, _yuvar(t[k], bir))
                    continue
                s = -1 if k in ("capex", "acq", "divp", "buyback", "debtout") else 1
                ytd = sum(_yuvar(T[j][k], bir) for j in range(i - c + 1, i + 1)) * s
                if (c == 1 or c < 4 and k not in ("cfo", "capex", "acq", "cfi", "divp", "buyback", "debtin", "debtout", "cff", "dep", "sbc")):
                    koy(ad, i, _yuvar(t[k], bir) * s, dt.date(q.year, q.month - 2, 1))
                if c > 1:
                    koy(ad, i, ytd, dt.date(q.year, 1, 1))
            for ad, kat in (("WeightedAverageNumberOfDilutedSharesOutstanding", 1.006), ("WeightedAverageNumberOfSharesOutstandingBasic", 1.0)):
                e = "EarningsPerShareDiluted" if kat > 1 else "EarningsPerShareBasic"
                if c < 4:
                    koy(ad, i, round(t["n"] * kat), dt.date(q.year, q.month - 2, 1), "shares")
                    koy(e, i, round(t["net"] / t["n"] / kat, 2), dt.date(q.year, q.month - 2, 1), "USD/shares")
                if c > 1:
                    koy(ad, i, round(sum(T[j]["n"] for j in range(i - c + 1, i + 1)) / c * kat), dt.date(q.year, 1, 1), "shares")
                    koy(e, i, round(sum(round(T[j]["net"] / T[j]["n"] / kat, 2) for j in range(i - c + 1, i + 1)), 2), dt.date(q.year, 1, 1), "USD/shares")
            koy("CommonStockSharesOutstanding", i, round(t["n"]), None, "shares")
            if x["tem"]:
                hb = lambda j: x["hbt"][j]
                if c < 4:
                    koy("CommonStockDividendsPerShareDeclared", i, hb(i), dt.date(q.year, q.month - 2, 1), "USD/shares")
                if c > 1:
                    koy("CommonStockDividendsPerShareDeclared", i, round(sum(hb(j) for j in range(i - c + 1, i + 1)), 4), dt.date(q.year, 1, 1), "USD/shares")
            if c == 4:                                                        # borcun yıllara göre vadesi yalnız yıllık raporda
                b = t["debt"]
                p = [0.1] + [self.r.uniform(0.06, 0.15) for _ in range(4)]
                for ad, y in zip(("InNextTwelveMonths", "InYearTwo", "InYearThree", "InYearFour", "InYearFive", "AfterYearFive"), p + [1 - sum(p)]):
                    koy("LongTermDebtMaturitiesRepaymentsOfPrincipal" + ad, i, _yuvar(b * y, bir))
        return {"facts": {"us-gaap": f}}

    def dagilim(self) -> dict:
        """Son yıllık raporda satışın ürüne ve ülkeye dağılımı"""
        r, x = self.r, self.x
        U, B, S = "ProductOrService", "StatementGeographical", "StatementBusinessSegments"
        A = "RevenueFromContractWithCustomerExcludingAssessedTax"
        adlar = IS[x["sk"]]
        ys = [i for i, q in enumerate(CEYREK) if q.month == 12][-3:]
        top = [round(sum(_yuvar(self.T[j]["rev"], 1e6 if x["mc"] > 5e9 else 1e5) for j in range(i - 3, i + 1))) for i in ys]
        ic = r.uniform(0.45, 0.95) if x["sk"] not in ("Kamu hizmetleri", "Gayrimenkul") else 1.0
        p = [r.uniform(0.4, 0.6), r.uniform(0.2, 0.3)]
        f = [[A, {}, i, t, -6] for i, t in enumerate(top)]

        def bol(eksen: str, uye: List[str], pay: List[float], kay: float) -> None:
            for i, t in enumerate(top):
                q = [pay[0] + kay * (i - 2), *pay[1:]]
                q.append(1 - sum(q))
                kalan = t
                for u, z in zip(uye, q):
                    v = kalan if u == uye[-1] else round(t * z)
                    kalan -= v
                    f.append([A, {eksen: u}, i, v, -6])
        bol(U, [f"or:P{k}" for k in range(3)], p, r.uniform(-0.03, 0.03))
        if ic < 1:
            bol(B, ["country:US", "srt:Europe", "srt:AsiaPacific", "or:OtherCountries"], [ic, (1 - ic) * 0.45, (1 - ic) * 0.35], -0.012)
        bol(S, ["or:S0", "or:S1"], [r.uniform(0.6, 0.8)], 0.01)
        for i, t in enumerate(top):
            nt = sum(self.T[j].get("op", self.T[j]["pbt"]) for j in range(ys[i] - 3, ys[i] + 1))
            f += [["OperatingIncomeLoss", {S: s, "ConsolidationItems": "us-gaap:OperatingSegments"}, i, round(nt * z), -6] for s, z in (("or:S0", 0.78), ("or:S1", 0.22))]
        ad = {**{f"or:P{k}": v for k, v in enumerate(adlar)}, "or:OtherCountries": "Other countries", "or:S0": f"{adlar[0]} segment", "or:S1": "Other operations"}
        return {"y": [_ymd(CEYREK[i]) for i in ys], "ccy": "USD", "xsd": "", "f": f, "ad": ad, "no": self.rapor[ys[-1]][0]}

    def yoneticiler(self) -> Tuple[Dict[str, list], List[list]]:
        """(son bir yılın bildirimleri, üçüncü çeyreğin toplu dosyasındaki satırlar)"""
        r, x, P = self.r, self.x, self.P
        gorev = ((1, "Chief Executive Officer"), (1, "Chief Financial Officer"), (1, "General Counsel"), (2, ""), (2, ""), (2, ""))
        kim = [[x["cik"] * 10 + j, f"{r.choice(SOYAD).upper()} {r.choice(AD).upper()}", b, u] for j, (b, u) in enumerate(gorev)]
        v, xs, c = {}, [], P.c[x["k"]]
        kal = {k[0]: round(min(6e7, x["mc"] * 4e-4) * r.uniform(0.1, 1) / x["px"]) + 1500 for k in kim}
        alici = r.random() < 0.3
        for i in sorted(r.sample(range(len(P.G) - 250, len(P.G) - 3), 22)):
            k = r.choice(kim)
            t = r.choices(("S", "A", "M", "F", "P"), (9, 4, 3, 4, 5 if alici else 0.4))[0]
            q = max(100, round(kal[k[0]] * r.uniform(0.02, 0.12)))
            plan = int(t == "S" and r.random() < 0.7)
            kal[k[0]] += q if t in ("A", "M", "P") else -q
            p = 0.0 if t in ("A",) else round(c[i] * r.uniform(0.992, 1.008), 2)
            g = P.G[i + r.randint(1, 2)]
            no = self.bildir("4", g, P.G[i], ad="4", uz="xml")
            v[no] = [_ymd(g), x["cik"], plan, [k], [[P.g[i], t, "A" if t in ("A", "M", "P") else "D", float(q), p, float(kal[k[0]]), 0, 0]], 0]
            if t in "SP" and 20260701 <= P.g[i] <= 20260930:
                xs.append([x["k"], x["cik"], x["ad"], P.g[i], t, *k, float(q), q * p, p, p, plan, no])
        return v, xs


# Yıllık raporun risk bölümü: başlık ve cümleler. "+" yalnız bu yılın, "-" yalnız geçen yılın raporunda; "a|b" geçen yıl a, bu yıl b
RISKLER = (("Demand for our products can change quickly.", "Our customers may reduce or delay their orders when the economy slows.", "In the past we have seen demand fall within a single quarter.|In the past two years we have seen demand fall within a single quarter and recover slowly.", "+Customers have recently asked for shorter contracts, which makes our future revenue harder to predict."),
           ("We depend on a small number of suppliers.", "Some of the parts and services we buy come from only one or two suppliers.", "If a supplier could not deliver, we might need many months to qualify another one.", "+New import tariffs have raised the cost of several parts, and we may not be able to pass the increase on to customers."),
           ("Competition could reduce our prices and margins.", "We compete with larger companies and with new entrants.", "Some competitors offer similar products at lower prices.|Several competitors now offer similar products at much lower prices."),
           ("A breach of our systems could harm our business.", "We store information about customers and employees on our own systems and with service providers.", "We have been the target of attempted attacks, none of which has been material.", "+Attackers increasingly use artificial intelligence tools to imitate employees and suppliers."),
           ("Changes in laws may increase our costs.", "We operate under rules on privacy, competition, employment and the environment.", "-Temporary measures introduced during the previous period may end without notice.", "The cost of following these rules has increased every year."),
           ("Our debt limits our flexibility.", "Part of our borrowing must be refinanced in the next three years.", "Higher interest rates would increase our interest expense.|Interest rates higher than those on our existing debt would increase our interest expense when it is refinanced."),
           ("We may not be able to hire and keep skilled people.", "Our success depends on experienced engineers, managers and sales staff.", "Competition for these people is strong in the cities where we operate."),
           ("+Artificial intelligence may change our market.", "+New tools allow customers to do some of the work for which they pay us today.", "+We are investing in these tools ourselves, but the investment may not produce revenue."))
YONETIM = (("Overview", "Revenue increased compared with the previous year because of higher volumes and prices.|Revenue increased compared with the previous year mainly because of higher prices, while volumes were almost unchanged.", "Operating expenses grew more slowly than revenue."),
           ("Liquidity and capital resources", "We believe that our cash and the cash we generate are sufficient for the next twelve months.", "We returned cash to shareholders through dividends and share repurchases.", "+We also signed a new credit facility that we have not used."),
           ("Critical accounting estimates", "The value of goodwill depends on our estimates of future cash flows.", "A lower estimate could lead to an impairment charge.", "+For one reporting unit the estimated value was only slightly above its carrying amount."))


def _rapor(bolum: tuple, yeni: bool) -> List[list]:
    """raporfark.coz'un bir bölüm için sakladığı biçim: [[başlık mı, [cümle…]]…]"""
    out = []
    for bas, *cs in bolum:
        sec = lambda c: None if c[0] == ("-" if yeni else "+") else c.lstrip("+-").split("|")[-1 if yeni else 0]
        if sec(bas):
            out += [[1, [sec(bas)]], [0, [sec(c) for c in cs if sec(c)]]]
    return out


# --- yazma ------------------------------------------------------------------------------------------------------------------
def _iz(k: str, at: float) -> None:
    from bt.core.db import mdb
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,x'',?,'','')", k, at)


def _eski_yaz(i: int, xs: List[tuple]) -> None:
    from bt.core.db import mdb
    from bt.model import bars
    mdb.many("INSERT OR REPLACE INTO wbars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,NULL,NULL,?)", [(i, *x, bars.SRC["yahoo"]) for x in xs if x[4] > 0])


def _hisseler(P: Piyasa, simdi: float) -> None:
    from bt.core import cache
    from bt.core.db import mdb
    from bt.model import bars, borc, inst, kirilim, raporfark, sectablo, wfin, yurtdisi
    from bt.sources import yahoo
    grp, boy = yurtdisi._grp("US")[1], lambda mc: next((i + 1 for i, s in enumerate(yurtdisi._STEP) if mc < s), 6)
    inst.upsert([{"kind": "US", "code": x["k"], "name": x["ad"], "ccy": "USD", "grp": grp, "sector": x["sk"], "isin": f"US{x['cusip']}0", "active": True,
                  "meta": {"exch": "NASDAQ" if x["sk"] in ("Teknoloji", "İletişim") else "NYSE", "ind": x["kol"], "sz": boy(x["mc"]), "ctry": "United States"}} for x in P.S])
    ham: Dict[str, dict] = {}
    toplu: List[list] = []
    for x in P.S:
        i, c, r = inst.iid("US:" + x["k"]), P.c[x["k"]], random.Random("h" + x["k"])
        T = x["T"] = tablo(x)
        ort, once = x["n"] * r.uniform(0.0025, 0.008), c[0]
        sat = []
        for g, m in zip(P.g, _mum(r, c, x["oy"] * 0.9)):
            v = round(ort * math.exp(r.gauss(0, 0.28)) * (1 + 14 * abs(m[3] / once - 1) * (2 if g in x["jump"] else 1)))
            once = m[3]
            sat.append((i, g, *m, v, v * m[3], bars.SRC["yahoo"]))
        mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", sat)
        halka = 0 if r.random() < 0.7 else 20100101 + 10000 * r.randint(0, 9)          # bir bölümü sonradan borsaya gelmiş
        _eski_yaz(i, P.eski(x["k"], c[0], x["beta"], x["oy"] * 1.6, (x["buyume"] - 0.07) / 52, halka))
        _iz("hist:US:" + x["k"], simdi)
        mdb.ex("INSERT INTO wser(inst,m,d,c,at,cn,yh) VALUES(?,?,?,?,?,1,1)", i, "US", *yurtdisi._pack(P.g[-270:], c[-270:]), simdi)
        # temettü: her çeyrek, bilançodan üç hafta sonra; yılda bir artar
        y = lambda k: sum(t[k] for t in T[-4:])
        hb = round(x["tem"] * y("net") / x["n"] / 4, 2)
        x["hbt"] = [round(hb * (1 + min(0.12, max(0.02, x["buyume"]))) ** (q.year - 2026), 2) for q in CEYREK]
        x["tem"] = x["tem"] if hb >= 0.01 else 0.0
        if x["tem"]:
            bos = [next(g for g in P.G if g >= e + dt.timedelta(20)) for e in x["er"] if P.G[0] < e and e + dt.timedelta(26) < SON]
            mdb.many("INSERT OR REPLACE INTO wca(inst,d,typ,v) VALUES(?,?,'T',?)", [(i, _ymd(d), v) for d, v in zip(bos, x["hbt"][-len(bos):]) if v > 0])
        # tabloların Yahoo biçimi: beş yıl, sekiz çeyrek, son 12 ay
        z = ham[x["k"]] = {}
        for k, ad in wfin.SRC.items():
            if k not in T[0]:
                continue
            ak, p, n = k in AKIS, "" if k == "n" else "USD", len(CEYREK)
            yil = lambda j: sum(T[m][k] for m in range(j - 3, j + 1)) if ak else T[j][k]
            z["annual" + ad[0]] = [(_ymd(CEYREK[j]), yil(j), p) for j in range(3, n, 4)]
            z["quarterly" + ad[0]] = [(_ymd(CEYREK[j]), T[j][k], p) for j in range(n - 8, n)]
            if ak:
                z["trailing" + ad[0]] = [(_ymd(CEYREK[-1]), yil(n - 1), p)]
        with mock.patch.object(yahoo, "statements", lambda s, t: ham[s]):
            wfin.fetch(inst.need("US:" + x["k"]))
        # kotasyon
        son, eps, ae = T[-1], y("net") / x["n"], [q for q in P.G if q > x["er"][-1]]
        s = sat[-1]
        ern = dt.date(2027, 1, 1) + dt.timedelta(x["erg"] + 9 + (dt.date(2027, 1, 1) + dt.timedelta(x["erg"] + 9)).weekday() // 5 * 2)
        q = dict.fromkeys(yurtdisi.KEEP + ("vol",))
        q.update(px=c[-1], prev=c[-2], o=s[2], h=s[3], l=s[4], ts=dt.datetime(2026, 12, 24, 21, 0, tzinfo=dt.timezone.utc).timestamp(), delay=0, ld=P.g[-1], vol=s[6], avg_vol=round(sum(b[6] for b in sat[-30:]) / 30), y_high=max(b[3] for b in sat[-252:]), y_low=min(b[4] for b in sat[-252:]),
                 mcap=c[-1] * x["n"], shares=x["n"], eps=eps, beta=x["beta"], rev=y("rev"), margin=y("net") / y("rev") * 100, roe=y("net") / son["eq"] * 100, de=son["debt"] / son["eq"] * 100, psr=c[-1] * x["n"] / y("rev"), pb=c[-1] * x["n"] / son["eq"],
                 ev=c[-1] * x["n"] + son["debt"] - son.get("cashst", son["cash"]), er_d=_ymd(ern), er_est=x["erg"] % 3 == 0, er_when="B" if x["erg"] % 2 == 0 else "A")
        if eps > 0:
            f = eps * (1 + max(0.02, x["buyume"]) + r.gauss(0.01, 0.02))
            q.update(pe=c[-1] / eps, feps=f, fpe=c[-1] / f)
        if x["tem"]:
            q.update(div=hb * 4, dy=hb * 400 / c[-1])
            if x["erg"] > 26 or x["erg"] % 4 == 0:
                q.update(ex_d=20270100 + 4 + x["erg"] % 22, ex_a=hb)
        if "gross" in son:
            q.update(gross=y("gross") / y("rev") * 100, ebitda=y("op") + y("dep"))
        from bt.model import quotes
        quotes._put([yurtdisi.row("US:" + x["k"], q, simdi)])
        tanit = {"s": f"{x['ad'].rstrip('.')} {NE[x['sk']]}. The company, its name and all of its figures are invented for this demo.", "w": "", "c": r.choice(SEHIR), "u": "United States"}
        mdb.ex("INSERT INTO wprof(inst,data) VALUES(?,?)", i, zlib.compress(json.dumps(tanit).encode(), 9))
        # SEC
        S = Sec(P, x, T)
        S.raporlar()
        f4, xs = S.yoneticiler()
        toplu += xs
        f = S.kalemler()
        no = x["cik"]
        cache.write(f"sec:dos:{no}", {"ad": x["ad"], "sic": "6020" if x["kol"] == "Banka" else "6331" if x["kol"] == "Sigorta" else "7370", "ye": "1231", "sinif": "Large accelerated filer", "d": sorted(S.d, key=lambda b: -b[4]), "eski": []}, "SEC")
        cache.write(f"sec:tab{sectablo.SURUM}:{no}", sectablo.coz([(no, f)]), "SEC", _iso(S.rapor[-1][2]))
        cache.write(borc.anahtar(no), dict(borc.ozet(f), son=S.rapor[-1][0]), "SEC", str(_ymd(CEYREK[-1])))
        k = S.dagilim()
        cache.write(f"sec:kir:{no}", k, "SEC", f"{k['no']}:{kirilim.SUR}")
        cache.write(f"sahip:f4:{no}", f4, "SEC")
        z = random.Random("k" + x["k"])
        rs, ys = z.sample(RISKLER[:-1], 6) + [RISKLER[-1]] * (z.random() < 0.6), [q for q in S.rapor if q[1] == "10-K"][-2:]
        for j, (b, _, _) in enumerate(ys):
            belge = next(q[6] for q in S.d if q[0] == b)
            cache.write(f"sec:rapor:{no}:{b}", {"uyari": {k: [0, 0, ""] for k, _ in raporfark.UYARI}, "kisa": {}, raporfark.RISK: _rapor(tuple(rs), bool(j)), raporfark.MDA: _rapor(YONETIM, bool(j)), "belge": belge}, "SEC", raporfark.VER)
        x["borc"] = [_ymd(CEYREK[-1]), son["cash"], son.get("cashst", son["cash"]) - son["cash"], son["debtst"], son["debtlt"], 0.0, y("cfo"), -y("capex"), [20251231, [T[-4]["debt"] * p for p in (0.1, 0.11, 0.1, 0.12, 0.09, 0.48)]]]
    cache.write("sahip:345", {"q": "2026q3", "x": toplu}, "SEC", "2026q3")
    cache.write(borc.DUVAR, {"q": "CY2026Q3I", "s": {str(x["cik"]): x["borc"] for x in P.S}}, "SEC", str(_ymd(CEYREK[-1])))
    _iz("wq:US", simdi)
    at = 20261201
    for ix, ks in _uyeler(P.S).items():
        cache.write("uye:" + ix, {"s": ["US:" + k for k in ks], "w": {}, "won": 0, "on": at, "miss": [], "n": len(ks), "lang": "en", "title": ix, "rev": 1, "at": at}, src="Sample", as_of=str(at))


def _sahipler(P: Piyasa) -> None:
    """Uydurma fonların 13F portföyleri, bütün kurumların özeti ve açığa satış"""
    import sqlite3
    from bt.core import cache, paths, settings
    r = random.Random(13)
    D = [dt.date(2026, 9, 30), dt.date(2026, 6, 30)]
    kap = lambda x, d: P.c[x["k"]][max(i for i, g in enumerate(P.G) if g <= d)]
    for n, (cik, ad, _) in enumerate(YONETEN):
        sec = r.sample(P.S[:: 1 + n % 2], 14 + 2 * n)
        q, tut = [], {x["k"]: r.uniform(0.3, 3) * 10 ** (9 - n % 3 * 0.5) / kap(x, D[0]) for x in sec}
        for j, d in enumerate(D):
            v = {}
            for m, x in enumerate(sec):
                if j and m < 3 or not j and m > len(sec) - 3:                  # üçü yeni alınmış, ikisi satılmış
                    continue
                a = round(tut[x["k"]] * (r.choice((1, 1, 0.8, 1.25, 1.6)) if j else 1))
                v[x["cusip"] + "|"] = [x["ad"].upper(), "COM", float(a), round(a * kap(x, d))]
            q.append({"d": _ymd(d), "g": _ymd(d + dt.timedelta(44)), "no": f"{cik:010d}-26-00000{2 - j}", "v": v})
        cache.write(f"sahip:13f:{cik}", {"q": q}, "SEC")
        cache.write(f"sec:dos:{cik}", {"ad": ad, "sic": "", "ye": "1231", "sinif": "", "eski": [], "d": [[c["no"], "13F-HR", c["g"], c["d"], int(dt.datetime(c["g"] // 10000, c["g"] // 100 % 100, c["g"] % 100, 20, tzinfo=dt.timezone.utc).timestamp()), "", "primary_doc.xml", "13F", False, 1] for c in q]}, "SEC")
    ek = [f"{a} {b}" for a in ("Alderbrook", "Bramblewood", "Copperfield Lane", "Driftwood Bay", "Elderglen", "Fernhollow", "Glasswater", "Highmeadow", "Inkwell Harbor", "Jasperstone") for b in ("Index Funds", "Asset Management", "Pension Fund", "Insurance Portfolio")]
    ad = {**{c: a for c, a, _ in YONETEN}, **{9700001 + i: a for i, a in enumerate(ek)}}
    yer = paths.DATA / "sec13f.sqlite"
    yer.unlink(missing_ok=True)
    db = sqlite3.connect(yer)
    db.executescript("CREATE TABLE bilgi(k TEXT PRIMARY KEY, v); CREATE TABLE ad(cik INTEGER PRIMARY KEY, ad TEXT); CREATE TABLE h(c TEXT PRIMARY KEY, ad TEXT, n INTEGER, q REAL, on_ INTEGER, oq REAL, top BLOB) WITHOUT ROWID")
    db.executemany("INSERT INTO bilgi VALUES(?,?)", [("bicim", 1), ("donem", _ymd(D[0])), ("kurum", 2400)])
    db.executemany("INSERT INTO ad VALUES(?,?)", ad.items())
    for x in P.S:
        n = int(180 + 420 * max(0.1, math.log10(x["mc"] / 1e8)))
        top = sorted(([m, int(x["n"] * 0.085 * math.exp(-0.35 * i) * r.uniform(0.8, 1.2))] for i, m in enumerate(r.sample(list(ad)[12:], 18))), key=lambda z: -z[1])
        q = x["n"] * r.uniform(0.55, 0.82)
        for ops, k in (("", 1), ("P", 0.012), ("C", 0.016)):
            db.execute("INSERT INTO h VALUES(?,?,?,?,?,?,?)", (f"{x['cusip']}|{ops}", x["ad"], int(n * (1 if k == 1 else 0.08)), q * k, int(n * (0.97 if k == 1 else 0.08)), q * k * r.uniform(0.95, 1.04), zlib.compress(json.dumps([[m, int(a * k)] for m, a in top]).encode(), 9)))
    db.commit()
    db.close()
    settings.put("finra.geldi", 1)
    v = {}
    for x in P.S:
        o, ort = x["n"] * r.uniform(0.008, 0.03) * (1 + 3 * (x["mc"] < 5e9)), x["n"] * 0.005
        v[x["k"]] = [round(o), round(o * r.uniform(0.9, 1.1)), round(ort), round(o / ort, 2)]
    cache.write("sahip:finra", {"v": v, "gun": 20261130}, "FINRA", "2026-11-30")
    tak = [_ymd(d) for d in P.G[-42:]]
    cache.write("sahip:ftd", {"f": {"202612a": {x["k"]: [[d, int(x["n"] * 1e-5 * r.random())] for d in tak if r.random() < 0.7] or [[tak[-1], 100]] for x in P.S}}}, "SEC")


def _dunya(P: Piyasa, simdi: float) -> None:
    """Endeksler, kurlar, faizler, emtia, kripto. ABD endeksleri üyelerinden; pariteler dolar ayağından hesaplanır."""
    from bt.core.db import mdb
    from bt.model import bars
    r = random.Random(7)
    D = [SON - dt.timedelta(k) for k in range(1826, -1, -1)]
    U, by = _uyeler(P.S), {x["k"]: x for x in P.S}
    n = len(P.G)
    agirlik = lambda ks: [sum(P.c[k][i] * by[k]["n"] for k in ks) for i in range(n)]
    ozel: Dict[str, List[float]] = {}

    def koy(code: str, w: List[float]) -> None:
        ozel[code] = [v * DUZEY[code] / w[-1] for v in w]
    koy("SPX", agirlik(U["SP500"]))
    koy("NDX", agirlik(U["NASDAQ100"]))
    koy("DJI", [sum(P.c[k][i] for k in U["DOW30"]) for i in range(n)])
    koy("MID", agirlik(U["SP400"]))
    koy("SML", agirlik(U["SP600"]))
    koy("IXIC", agirlik([x["k"] for x in P.S if x["sk"] in ("Teknoloji", "İletişim", "Döngüsel tüketim", "Sağlık")]))
    koy("RUT", [sum(P.c[k][i] / P.c[k][-1] for k in U["SP600"] + U["SP400"]) for i in range(n)])
    koy("SPXEW", [sum(P.c[k][i] / P.c[k][-1] for k in U["SP500"]) for i in range(n)])
    koy("SOX", agirlik([x["k"] for x in P.S if x["kol"] == "Yarı iletken"]))
    koy("BKX", agirlik([x["k"] for x in P.S if x["kol"] == "Banka"]))
    koy("DJT", agirlik(["RLVN", "PRCL", "FLWK", "CRLN", "SHPM"]))
    spr = [0.0] + [math.log(b / a) for a, b in zip(ozel["SPX"], ozel["SPX"][1:])]
    vix, v = [], 17.0
    for x in spr:
        v = max(10.5, min(48, v + 0.06 * (16.5 - v) - 95 * x * (1.4 if x < 0 else 0.8) + r.gauss(0, 0.45)))
        vix.append(v)
    for k, kat in (("VIX", 1), ("VXN", 1.05), ("VVIX", 0.45), ("MOVE", 0.5)):
        koy(k, [math.exp(kat * math.log(a) + r.gauss(0, 0.012)) for a in vix])
    ortak = dict(zip(P.g, spr))
    dolar = {_ymd(d): r.gauss(0, 0.0026) for d in D}                          # doların bütün paralara karşı ortak hareketi
    ham: Dict[str, List[float]] = {}
    satir = mdb.tuples("SELECT id,sym,kind,code,ccy,meta FROM inst WHERE kind IN ('W','CMD','FX','RT','CRY') AND active=1")
    hafta = [d for d in D if d.weekday() < 5]
    kisa, uzun = _salin(r, len(hafta), 0, 0.022), _salin(r, len(hafta), 0, 0.045)
    for _, _, kind, code, _, _ in satir:
        gs = D if kind == "CRY" else hafta
        if code in ozel:
            continue
        if kind == "RT":
            yil = 0.08 if code[2:] == "1M" else 0.25 if code[2:] in ("3M", "6M") else float("".join(c for c in code[2:].replace("TIP", "") if c.isdigit()) or 10)
            w = min(1.0, math.log1p(yil) / math.log1p(30))
            b = 1.0 if code[:2] == "US" else 0.35 if code[:2] in ("JP", "CN", "CH", "TR") else 0.75
            kendi = _salin(r, len(gs), 0, 0.012 if code[:2] == "US" else 0.022)
            ham[code] = [max(0.04, FAIZ[code] + b * ((1 - w) * a + w * c) + k * 0.5) for a, c, k in zip(kisa, uzun, kendi)]
        elif kind == "FX":
            if code not in KUR:
                continue
            yon = -1 if code[:3] != "USD" and code != "DXY" else 1
            sabit = code in ("USDSAR", "USDAED", "USDQAR", "USDHKD", "USDAZN", "USDKWD")
            kay = {"USDTRY": 0.18, "USDARS": 0.25, "USDEGP": 0.12}.get(code, 0.0) / 260
            ham[code] = _yol(r, KUR[code], [0.0001 * r.gauss(0, 1) if sabit else yon * dolar[_ymd(d)] + r.gauss(kay, 0.0033 if code != "DXY" else 0.0004) for d in gs])
        else:
            oy = {"CMD": 0.013, "CRY": 0.03}.get(kind, 0.007)
            b = {"CMD": 0.15, "CRY": 0.9}.get(kind, 0.55 if code not in ("GVZ", "OVX") else -3)
            ham[code] = _yol(r, DUZEY.get(code) or r.uniform(1200, 9000), [b * ortak.get(_ymd(d), 0) + r.gauss(0.0002 if kind != "CMD" else 0.0001, oy) for d in gs])
    for a, b, k in (("GC1", "XAUUSD", 1.0035), ("SI1", "XAGUSD", 1.004), ("PL1", "XPTUSD", 1.003), ("ES1", "SPX", 1.004), ("NQ1", "NDX", 1.005), ("YM1", "DJI", 1.004), ("HSCEI", "HSI", 0.355), ("KS200", "KOSPI", 0.135)):
        if b in ozel:
            e = dict(zip(P.g, ozel[b]))
            son, ys = ozel[b][0], []
            for d in hafta:
                son = e.get(_ymd(d), son)
                ys.append(son * k * math.exp(r.gauss(0, 0.0006)))
            ham[a] = ys
        else:
            ham[a] = [v * k * math.exp(r.gauss(0, 0.0008)) for v in ham[b]]
    bir = [1.0] * len(hafta)
    usd = lambda k: bir if k == "USD" else ham[k + "USD"] if k + "USD" in ham else [1 / x for x in ham["USD" + k]]
    ham["GRAMALTIN"] = [a * b / 31.1034768 for a, b in zip(ham["XAUUSD"], ham["USDTRY"])]
    ham["GRAMGUMUS"] = [a * b / 31.1034768 for a, b in zip(ham["XAGUSD"], ham["USDTRY"])]
    ku = dict(zip((_ymd(d) for d in hafta), ham["USDTRY"]))
    for a, b in (("BTCTRY", "BTCUSD"), ("ETHTRY", "ETHUSD"), ("USDTTRY", "")):
        son, ys = ham["USDTRY"][0], []
        for i, d in enumerate(D):
            son = ku.get(_ymd(d), son)
            ys.append(son * (ham[b][i] if b else 1.004 + 0.003 * math.sin(i / 17) + 0.0015 * math.sin(i / 3.1)))          # dolar jetonu bankadakinden biraz pahalıdır
        ham[a] = ys
    mum, q = [], []
    for i, sym, kind, code, _, meta in satir:
        if code == "SEPET":
            ys = [(a + a * b) / 2 for a, b in zip(ham["USDTRY"], ham["EURUSD"])]
        elif kind == "FX" and code not in ham:
            ys = [a / b * (100 if code == "JPYTRY" else 1) for a, b in zip(usd(code[:3]), usd(code[3:]))]
        else:
            ys = ozel.get(code) or ham[code]
        gs = P.G if code in ozel else D if kind == "CRY" else hafta
        kesir = 5 if kind == "FX" and ys[-1] < 20 else 3 if kind == "RT" or ys[-1] < 20 else 2
        oy = {"FX": 0.003, "RT": 0.006, "CRY": 0.02, "CMD": 0.011}.get(kind, 0.007)
        m = _mum(r, ys, oy, kesir)
        if kind == "RT":
            z = random.Random("w" + code)
            _eski_yaz(i, [(_ymd(d), v, v + 0.03, v - 0.03, v) for d, v in zip(P.HAFTA, (round(ys[0] + a, 3) for a in _salin(z, len(P.HAFTA), 0, 0.05 if ys[0] > 1 else 0.015)[::-1])) if v > -1])
        else:
            b, oy = {"FX": (-0.05 if code[:3] == "USD" else 0.05, 0.011), "CMD": (0.25 if code not in ("XAUUSD", "GC1", "GRAMALTIN") else -0.05, 0.026), "CRY": (0.6, 0.075)}.get(kind, (-3.2, 0.05) if code in ("VIX", "VXN", "VVIX", "MOVE", "GVZ", "OVX") else (1.0, 0.0015) if code in ozel else (0.85, 0.013))
            _eski_yaz(i, P.eski("SPX" if code in ("ES1", "SPX") else code, ys[0], b, oy, 0.02 if code == "BTCUSD" else 0.009 if kind == "CRY" else 0.0032 if code.endswith("TRY") else 0.0 if kind in ("FX",) or b < 0 else -0.001, 20140103 if kind == "CRY" else 0))
        mum += [(i, _ymd(d), *x, None, None, bars.SRC["cnbc"]) for d, x in zip(gs, m)]
        ts = simdi - 60 if kind == "CRY" else dt.datetime(2026, 12, 24, 21, 0, tzinfo=dt.timezone.utc).timestamp()
        q.append((sym, m[-1][3], m[-2][3], m[-1][0], m[-1][1], m[-1][2], ts, simdi, (json.loads(meta or "{}").get("src") or "CNBC").split(":")[0], 0, json.dumps({"ld": _ymd(gs[-1])})))
        _iz("hist:" + sym, simdi)
    # borsa fonları izledikleri endeksten, sektör fonları sektörün şirketlerinden; ülke fonları dünya hareketinden
    from bt.model import inst, quotes, yurtdisi
    faz = dict(zip((_ymd(d) for d in hafta), ham["US10Y"]))
    tum = {**{k: dict(zip(P.g, v)) for k, v in ozel.items()}, **{k: dict(zip((_ymd(d) for d in hafta), ham[k])) for k in ("XAUUSD", "XAGUSD")}}
    for sym, i in mdb.tuples("SELECT sym,id FROM inst WHERE kind='US' AND active=1"):
        k = sym[3:]
        iz, px, dag = FON_IZ.get(k, (None, r.uniform(28, 160), 1.6))
        if isinstance(iz, str):
            ys = [tum[iz][g] * px for g in P.g]
        elif iz:
            ys = [px * math.exp(iz * (faz[g] - faz[P.g[-1]]) / 100 + 0.25 * (math.log(ozel["SPX"][j] / ozel["SPX"][-1]) if k in ("HYG", "EMB") else 0) - dag / 100 / 252 * 0) for j, g in enumerate(P.g)]
        elif k in FON_SEK:
            w = agirlik([x["k"] for x in P.S if x["sk"] == FON_SEK[k]])
            ys = [v * px / w[-1] for v in w]
        else:
            ys = _yol(r, px, [0.75 * a + r.gauss(0, 0.007) for a in spr])
        ys = [round(y, 2) for y in ys]
        m, ort = _mum(r, ys, 0.007), r.uniform(4e6, 6e7)
        mum += [(i, g, *x, v := round(ort * math.exp(r.gauss(0, 0.3))), v * x[3], bars.SRC["yahoo"]) for g, x in zip(P.g, m)]
        _eski_yaz(i, P.eski({"SPY": "SPX"}.get(k, k), ys[0], -0.15 if k == "TLT" else 0.02 if k == "GLD" else 0.4 if k in ("HYG", "LQD", "EMB") else 1.0, 0.0015 if k == "SPY" else 0.009, 0.0))
        if dag:
            mdb.many("INSERT OR REPLACE INTO wca(inst,d,typ,v) VALUES(?,?,'T',?)", [(i, P.g[j], round(ys[j] * dag / 400, 3)) for j in range(45, n, 63)])
        qf = dict.fromkeys(yurtdisi.KEEP + ("vol",))
        qf.update(px=ys[-1], prev=ys[-2], o=m[-1][0], h=m[-1][1], l=m[-1][2], ts=dt.datetime(2026, 12, 24, 21, 0, tzinfo=dt.timezone.utc).timestamp(), delay=0, ld=P.g[-1], vol=ort, avg_vol=ort, y_high=max(b[1] for b in m[-252:]), y_low=min(b[2] for b in m[-252:]), dy=dag or None)
        quotes._put([yurtdisi.row(sym, qf, simdi)])
        _iz("hist:" + sym, simdi)
    # Borsa İstanbul'dan yalnız endeks: dünya ekranlarında öteki ülkelerin yanında durur. Kapalı "hisse" kaydı, programın "liste inmedi" uyarısını susturur
    inst.upsert([{"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY", "grp": "Ana"}, {"kind": "EQ", "code": "ORNKH", "name": "Sample share", "ccy": "TRY", "active": False}])
    i, ys = inst.iid("IDX:XU100"), _yol(r, 11200, [0.35 * a + r.gauss(0.0008, 0.013) for a in spr])
    m = _mum(r, ys, 0.01)
    mum += [(i, g, *x, 0, 1.1e11, bars.SRC["bistidx"]) for g, x in zip(P.g, m)]
    _eski_yaz(i, P.eski("XU100", ys[0], 0.8, 0.022, 0.0))
    q.append(("IDX:XU100", m[-1][3], m[-2][3], *m[-1][:3], dt.datetime(2026, 12, 24, 15, 10, tzinfo=dt.timezone.utc).timestamp(), simdi, "Borsa İstanbul", 15, json.dumps({"ld": P.g[-1]})))
    mdb.many("INSERT OR REPLACE INTO bars(inst,d,o,h,l,c,v,val,src) VALUES(?,?,?,?,?,?,?,?,?)", mum)
    mdb.many("INSERT OR REPLACE INTO quotes(sym,px,prev,o,h,l,ts,fetched,src,delay,extra) VALUES(?,?,?,?,?,?,?,?,?,?,?)", q)


def _makro(P: Piyasa, simdi: float) -> None:
    """ABD ve avro bölgesi serileri, faiz beklentisi eğrileri. Merkez bankasının toplantı günleri config/toplanti.csv'dendir, faiz kararları uydurmadır."""
    from bt.core import cache
    from bt.core.db import mdb
    from bt.model import faizyol, series
    r = random.Random(5)
    fed = [x.d for x in faizyol.toplantilar("FED")]
    faiz = lambda d: 3.63 + 0.25 * sum(d <= t for t in (20261210, 20260917, 20251211, 20250918, 20241219)) - 0.5 * sum(d <= t for t in (20230201, 20230323))
    obs, kunye = [], []
    us = lambda k: [(d, v) for d, v in mdb.tuples("SELECT b.d,b.c FROM bars b JOIN inst i ON i.id=b.inst WHERE i.sym=? ORDER BY b.d", "RT:" + k)]
    faizler = {k: dict(us(k)) for k in ("US10Y", "US2Y", "US3M")}
    for s in series.CAT.values():
        k, sik, src = s["id"], s["freq"], s["src"]
        if src.startswith("=") or s["grp"] not in ("ABD", "Avrupa") and s["id"] != "TLREF":
            continue
        if sik in ("G", "I"):
            ds = [d for d in (SON - dt.timedelta(i) for i in range(1826, 0, -1)) if sik == "G" or d.weekday() < 5]
        elif sik == "H":
            ds = [SON - dt.timedelta(5 + 7 * i) for i in range(260, -1, -1)]
        else:
            adim, son = (3, 6) if sik == "C" else (1, 10)
            ds = [dt.date((2026 * 12 + son - i * adim) // 12, (2026 * 12 + son - i * adim) % 12 + 1, 1) for i in range(60 if sik == "C" else 180, -1, -1)]
        if k in ("FEDFUNDS", "SOFR"):
            v = [faiz(_ymd(d)) + (0.03 if k == "SOFR" else 0) + (r.gauss(0, 0.012) if k == "SOFR" else 0) for d in ds]
        elif k in ("US10Y2Y", "US10Y3M"):
            b = "US2Y" if k == "US10Y2Y" else "US3M"
            ds = [d for d in ds if _ymd(d) in faizler["US10Y"]]
            v = [faizler["US10Y"][_ymd(d)] - faizler[b][_ymd(d)] for d in ds]
        elif k == "ECBRATE":
            v = [2.0 + 0.25 * sum(_ymd(d) < t for t in (20250611, 20250423, 20250312, 20250205, 20241218, 20241023, 20240918, 20240612)) - (4.0 if _ymd(d) < 20220727 else 1.5 if _ymd(d) < 20230208 else 0) for d in ds]
        else:
            x, art, oy = SERI.get(k, (100.0, 2.0, 0.002))
            v = _salin(r, len(ds), x, oy, 0.05) if art is None else _yol(r, x, [math.log(1 + art / 100) / {"A": 12, "C": 4, "H": 52}.get(sik, 260) + r.gauss(0, oy) for _ in ds])
        kes = 0 if abs(v[-1]) > 5000 else 1 if k == "USUNEMP" else 3
        obs += [(k, _ymd(d), round(y, kes)) for d, y in zip(ds, v)]
        kunye.append((k, s["name"], s["unit"], sik, src, s["grp"], _ymd(ds[-1]), simdi))
    mdb.many("INSERT OR REPLACE INTO obs(id,d,v) VALUES(?,?,?)", obs)
    mdb.many("INSERT OR REPLACE INTO series(id,name,unit,freq,src,grp,last_d,updated) VALUES(?,?,?,?,?,?,?,?)", kunye)
    ef = [[_ymd(d), faiz(_ymd(d)), round(faiz(_ymd(d)) - 0.13, 2), round(faiz(_ymd(d)) + 0.12, 2)] for d in P.G if _ymd(d) >= 20230101]
    cache.write("faizyol:effr", ef, "New York Fed")
    # beklenen yol: önümüzdeki toplantılarda toplam 60 baz puan indirim; vadeli sözleşmeler ay ortalamasını verir
    ileri = [d for d in fed if d > 20261224]

    def bek(g: int, kay: float = 0.0) -> float:
        i = sum(d < g for d in ileri)
        return ef[-1][1] - sum((0.06, 0.12, 0.10, 0.09, 0.07, 0.06, 0.04, 0.03, 0.02)[:i]) + kay * i
    aylar = [(2026 * 12 + 11 + i) for i in range(15)]
    ay = lambda a, kay=0.0: round(sum(bek(a // 12 * 10000 + (a % 12 + 1) * 100 + g, kay) for g in range(1, 29)) / 28, 4)
    ff: Dict[str, List[list]] = {}
    y = _salin(r, 64, 0, 0.004)
    for a in aylar:
        ff[str(a // 12 * 100 + a % 12 + 1)] = [[g, ay(a, k)] for g, k in zip(P.g[-64:], y)]
    cache.write("faizyol:ff", ff, "CNBC")
    cache.write("faizyol:ffson", {"d": 20261224, "v": {k: v[-1][1] for k, v in ff.items()}}, "CNBC")
    kes = {"1": "US1M", "3": "US3M", "6": "US6M", "12": "US1Y", "24": "US2Y"}
    seri = {k: dict(us(v)) for k, v in kes.items()}
    cache.write("faizyol:hazine", [[g, {k: round(v[g], 2) for k, v in seri.items() if g in v}] for g in P.g[-500:]], "ABD Hazinesi")
    cache.write("faizyol:avroegri", [[g, [2.9, -0.9 + z, -1.2, 0.8, 1.6, 9.0]] for g, z in zip(P.g[-500:], _salin(r, 500, 0, 0.02))], "Avrupa Merkez Bankası")
    for k in ("FED", "ECB", "BOE"):
        cache.write("faizyol:anket:" + k, {}, "Sample")
    cache.write("faizyol:estr", [[g, 1.93] for g in P.g[-20:]], "Avrupa Merkez Bankası")
    cache.write("faizyol:sterlin", [[g, [round(3.72 - 0.012 * m + z, 4) for m in range(36)]] for g, z in zip(P.g[-250:], _salin(r, 250, 0, 0.02))], "İngiltere Merkez Bankası")
    cache.write("faizyol:sterlinarsiv", [], "İngiltere Merkez Bankası")
    cache.write("faizyol:bankrate", {"d": 20261224, "v": 3.75}, "İngiltere Merkez Bankası")


# --- haber, takvim, ülkeler, kişisel ---------------------------------------------------------------------------------------------
SIRKET_HABER = ("{a} opens a new distribution centre", "{a} signs a five-year supply agreement", "{a} announces new share buyback programme", "{a} plans to expand production capacity next year", "{a} names new head of operations", "{a} to cut costs after review of business units",
                "{a} raises prices on selected products", "{a} wins large contract from industrial customer", "{a} launches updated product line", "{a} completes sale of a small business unit", "{a} says demand remains stable", "{a} increases quarterly dividend")
PIYASA_HABER = ("Stocks end the day higher as bond yields ease", "Stocks slip as investors weigh inflation data", "Oil prices steady ahead of inventory report", "Gold holds near recent high as dollar weakens", "Treasury yields edge lower before jobs data", "Small companies lead gains on Wall Street",
                "Investors look ahead to the next Fed interest rate decision", "Consumer spending rose modestly last month", "Factory orders beat expectations", "Home prices rise at slowest pace in a year", "Technology shares lift the Nasdaq", "Dollar falls against the euro after inflation report")


def _haber(P: Piyasa) -> None:
    from bt.core import cache
    from bt.model import haber
    r, xs = random.Random(3), []

    def koy(d: dt.date, sa: float, t: str) -> None:
        ts = dt.datetime.combine(d, dt.time(0), dt.timezone.utc).timestamp() + sa * 3600
        xs.append({"title": t, "url": f"{SITE}#sample-news-{len(xs) + 1}", "ts": ts, "src": "ornek", "name": "Sample News", "lang": "en"})
    kisa = lambda x: " ".join(x["ad"].replace(".", "").split()[:-1])
    for x in P.S:
        z = random.Random("n" + x["k"])
        for e, s in list(zip(x["er"], x["ssz"]))[-6:]:
            if e >= P.G[0]:
                ay = ("fourth", "first", "second", "third")[(e.month - 1) // 3]
                koy(e, 12.5 if x["erg"] % 2 == 0 else 13.2, f"{kisa(x)} {ay}-quarter profit {'beats' if s > 0.01 else 'misses' if s < -0.01 else 'meets'} estimates")
                j = x["jump"][_ymd(e)]
                if abs(j) > 0.04:
                    koy(e, 15 + z.random(), f"{kisa(x)} shares {'jump' if j > 0 else 'fall'} after quarterly results")
        for _ in range(3 + 5 * (x["mc"] > 1e11) + 8 * (x["mc"] > 1e12)):
            koy(P.G[-1 - int(z.random() ** 2 * 250)], z.uniform(12, 20.5), z.choice(SIRKET_HABER).format(a=kisa(x)))
    for i, d in enumerate(P.G[-250:]):
        for _ in range(3 if i > 245 else 1):
            koy(d, r.uniform(12, 21), r.choice(PIYASA_HABER))
    haber.etiketle(xs)
    haber.sakla(xs)
    son = [x for x in sorted(xs, key=lambda x: -x["ts"]) if x["ts"] > dt.datetime(2026, 12, 14).timestamp()]
    cache.write("news:ornek", son[:80], "Haber akışları")
    cache.write("news:arsiv", son, "Haber akışları")


def _onbellek(P: Piyasa) -> None:
    from bt.core import cache
    from bt.model import makro, ulke
    r = random.Random(9)
    # haftanın ekonomik takvimi, bu hafta ve gelecek hafta: (gün, UTC saat, dakika, para, ülke, ad, önem, gerçekleşen, beklenti, önceki). New York 08.30 = 13.30 UTC
    US, EA, UK, JP = ("USD", "ABD"), ("EUR", "Avro Bölgesi"), ("GBP", "İngiltere"), ("JPY", "Japonya")
    takvim = ((21, 7, 0, UK, "GDP q/q", "High", "0.3%", "0.2%", "0.2%"), (21, 15, 0, EA, "Consumer Confidence", "Low", "-13", "-14", "-14"), (21, 15, 0, US, "Existing Home Sales", "Medium", "4.12M", "4.15M", "4.10M"),
              (22, 3, 0, JP, "BOJ Policy Rate", "High", "0.75%", "0.75%", "0.75%"), (22, 13, 30, US, "Durable Goods Orders m/m", "Medium", "0.6%", "0.3%", "-0.4%"), (22, 15, 0, US, "CB Consumer Confidence", "High", "99.1", "98.2", "97.4"), (22, 15, 0, US, "New Home Sales", "Medium", "674K", "682K", "690K"),
              (23, 9, 0, EA, "Flash Manufacturing PMI", "High", "49.2", "49.6", "49.4"), (23, 13, 30, US, "Core CPI m/m", "High", "0.2%", "0.3%", "0.3%"), (23, 15, 30, US, "Crude Oil Inventories", "Low", "-2.1M", "-1.2M", "0.8M"),
              (24, 13, 30, US, "Unemployment Claims", "Medium", "221K", "226K", "229K"),
              (28, 9, 0, EA, "Consumer Confidence", "Low", "", "-13", "-13"), (28, 15, 0, US, "Pending Home Sales m/m", "Medium", "", "0.5%", "1.1%"), (29, 15, 0, US, "CB Consumer Confidence", "High", "", "99.4", "99.1"),
              (30, 13, 30, US, "Unemployment Claims", "Medium", "", "224K", "221K"), (30, 15, 30, US, "Crude Oil Inventories", "Low", "", "-0.9M", "-2.1M"), (31, 7, 0, UK, "GDP q/q", "High", "", "0.3%", "0.3%"))
    for bas in (21, 28):
        xs = [{"ts": dt.datetime(2026, 12, g, s, dk, tzinfo=dt.timezone.utc).timestamp(), "ccy": u[0], "country": u[1], "title": t, "impact": e, "forecast": b, "previous": o, "actual": v} for g, s, dk, u, t, e, v, b, o in takvim if bas <= g < bas + 7]
        cache.write(f"takvim:202612{bas}", xs, "ForexFactory")
        if bas == 21:
            cache.write("takvim", xs, "ForexFactory")
    for u in ("USA", "DEU", "JPN", "GBR", "CHN", "FRA", "TUR"):
        cache.write("wb:" + u, {g: [[y, round(t * (1 + 0.01 * (y - 2025)) * r.uniform(0.97, 1.03), 2)] for y in range(1995, 2026)] for g in makro.WB for t in (r.uniform(10, 45),)}, "Dünya Bankası")
    cache.write("rip:2026", [["2026-01-05T10:00", "TÜİK", "Tüketici Fiyat Endeksi", "Aralık", ""]], "Resmî İstatistik Programı")
    cache.write("rip:2027", [], "Resmî İstatistik Programı")
    # vadeli işlem pozisyonları
    ad = ["EURO FX", "BRITISH POUND", "JAPANESE YEN", "SWISS FRANC", "USD INDEX", "MEXICAN PESO", "GOLD", "SILVER", "COPPER", "PLATINUM", "WTI", "NATGAS", "WHEAT", "CORN", "SOYBEANS", "COFFEE", "SUGAR", "COTTON", "SP500", "NASDAQ", "VIX", "UST10", "UST2", "BITCOIN"]
    sali = [_ymd(dt.date(2026, 12, 15) - dt.timedelta(7 * k)) for k in range(155, -1, -1)]
    v = {}
    for a in ad:
        net, buyuk, z = r.uniform(-0.15, 0.15), r.uniform(9e4, 9e5), {"d": sali, **{k: [] for k in ("oi", "nc_long", "nc_short", "c_long", "c_short", "nr_long", "nr_short")}}
        for _ in sali:
            net = max(-0.32, min(0.32, net * 0.985 + r.gauss(0, 0.025)))
            for k, y in (("oi", 1), ("nc_long", 0.3 + net / 2), ("nc_short", 0.3 - net / 2), ("c_long", 0.55 - net / 2), ("c_short", 0.55 + net / 2), ("nr_long", 0.15), ("nr_short", 0.15)):
                z[k].append(int(buyuk * y))
        v[a] = z
    cache.write("cot:all", v, "CFTC")
    # kripto
    from bt.core.db import mdb
    px = dict(mdb.tuples("SELECT sym,px FROM quotes WHERE sym LIKE 'CRY:%'"))
    arz = {"BTC": 19.95e6, "ETH": 120.7e6, "XRP": 60e9, "BNB": 138e6, "SOL": 560e6, "DOGE": 151e9, "TRX": 94e9, "ADA": 35.8e9, "LINK": 696e6, "AVAX": 427e6, "LTC": 76.5e6, "DOT": 1.6e9}
    adi = {"BTC": "Bitcoin", "ETH": "Ethereum", "XRP": "XRP", "BNB": "BNB", "SOL": "Solana", "DOGE": "Dogecoin", "TRX": "Tron", "ADA": "Cardano", "LINK": "Chainlink", "AVAX": "Avalanche", "LTC": "Litecoin", "DOT": "Polkadot"}
    ps = sorted(((k, px[f"CRY:{k}USD"] * n, px[f"CRY:{k}USD"], n) for k, n in arz.items()), key=lambda x: -x[1])
    ps += [(f"SMPL{i}", ps[-1][1] / (i + 1.5), 0.8 + i * 1.7, ps[-1][1] / (i + 1.5) / (0.8 + i * 1.7)) for i in range(1, 19)]
    top = sum(p[1] for p in ps) * 1.12
    cache.write("crypto:global", {"mcap": top, "vol": top * 0.04, "dom": {"btc": ps[0][1] / top * 100, "eth": ps[1][1] / top * 100, "usdt": 4.8}, "chg": 0.6, "coins": 9800}, "CoinGecko")
    cache.write("crypto:top50", [{"id": f"p{i}", "sym": k, "name": adi.get(k, f"Sample Coin {i - 11}"), "px": p, "mcap": m, "rank": i + 1, "vol": m * r.uniform(0.02, 0.08), "h24": p * 1.02, "l24": p * 0.98, "supply": n, "max": 21e6 if k == "BTC" else None, "ath": p * r.uniform(1.1, 3), "ath_pct": -r.uniform(10, 65),
                                  "p1h": r.gauss(0, 0.4), "p24h": r.gauss(0, 2.4), "p7d": r.gauss(1, 5), "p30d": r.gauss(2, 11), "p1y": r.gauss(20, 40)} for i, (k, m, p, n) in enumerate(ps)], "CoinGecko")
    # ülkeler: IMF ve Dünya Bankası göstergelerinin uydurma karşılığı; büyüklükler akla yatkın olsun diye en büyükler elle
    ks = [u for u, x in ulke.hepsi().items() if x.borsa] + ["EURO"]
    ks += [k for k in makro.BOLGE if k not in ks]
    gsyh = {"USA": 30600, "CHN": 19400, "DEU": 5000, "JPN": 4300, "IND": 4150, "GBR": 3950, "FRA": 3350, "ITA": 2550, "CAN": 2280, "BRA": 2250, "ESP": 1890, "KOR": 1860, "AUS": 1830, "MEX": 1870, "RUS": 2500, "TUR": 1560, "IDN": 1440, "NLD": 1320, "SAU": 1260, "CHE": 1000, "EURO": 17800}
    nuf = {"USA": 342, "CHN": 1405, "DEU": 84, "JPN": 123, "IND": 1465, "GBR": 69, "FRA": 69, "ITA": 59, "CAN": 41, "BRA": 213, "ESP": 49, "KOR": 52, "AUS": 27, "MEX": 133, "RUS": 146, "TUR": 86, "IDN": 285, "NLD": 18, "SAU": 35, "CHE": 9, "EURO": 351}
    gd, nu = {u: float(gsyh.get(u, r.uniform(120, 900))) for u in ks}, {u: float(nuf.get(u, r.uniform(5, 60))) for u in ks}
    gelis = {u for u in ks if gd[u] / nu[u] * 1000 > 28000}
    for g in makro.IMF:
        q = {}
        for u in ks:
            duz = {"NGDPD": gd[u], "LP": nu[u], "NGDPDPC": gd[u] / nu[u] * 1000, "PPPPC": gd[u] / nu[u] * 1000 * (1.1 if u in gelis else 2.2)}.get(g)
            taban = {"NGDP_RPCH": 1.8 if u in gelis else 4.2, "PCPIPCH": 2.3 if u in gelis else 4.6, "LUR": 5.2, "GGXWDG_NGDP": 82 if u in gelis else 52, "GGXCNL_NGDP": -3.2, "BCA_NGDPD": 0.5}.get(g, 3.0) + r.gauss(0, {"GGXWDG_NGDP": 18}.get(g, 0.7))
            q[u] = {str(y): round(duz * (1.012 if g == "LP" else 1.045) ** (y - 2026) if duz else taban + r.gauss(0, 0.5), 1) for y in range(2005, 2032)}
        cache.write("imf:" + g, q, "IMF WEO")
    cache.write("ulke:weo", {"d": 20261013, "n": len(ks), "son": {g: {u: 2025 for u in ks} for g in makro.IMF if g != "PPPPC"}}, "IMF WEO")
    aylar = [k // 12 * 100 + k % 12 + 1 for k in range(2018 * 12, 2026 * 12 + 11)]
    ozel = {"USA": (3.63, 2.7), "EURO": (2.0, 2.1), "JPN": (0.75, 1.9), "CHE": (0.0, 0.4), "CHN": (1.4, 0.6), "GBR": (3.75, 3.1)}
    fz, tu, ix = {}, {}, {}
    for u in ks:
        f, t = ozel.get(u, (r.uniform(1.8, 3.5), r.uniform(1.5, 3.2)) if u in gelis else (r.uniform(4, 9), r.uniform(3, 6)))
        fz[u] = [(m, round(max(0.0, round((f + (1.2 if 202301 <= m <= 202412 else 0.0 if m > 202506 else -1.0 if m < 202201 else 0.5)) * 4) / 4), 2)) for m in aylar]
        tu[u] = [(m, round(v + (2.6 * max(0, 1 - abs(i - 55) / 16)), 1)) for i, (m, v) in enumerate(zip(aylar, _salin(r, len(aylar), t, 0.16, 0.08)))]
        w = [100 * (1 + tu[u][0][1] / 1200) ** (i - 12) for i in range(12)]
        for _, x in tu[u]:
            w.append(w[-12] * (1 + x / 100))
        ix[u] = [((m // 100 - (i < 12)) * 100 + m % 100, round(x, 4)) for i, (m, x) in enumerate(zip(aylar[:12] + aylar, w))]
    cache.write("ulke:faiz", {"n": len(ks), "v": fz}, "BIS")
    cache.write("ulke:tufe", {"n": len(ks), "v": tu}, "BIS")
    cache.write("ulke:endeks", {"n": len(ix), "v": ix}, "BIS")
    for g, (_, f, _d) in ulke.DB.items():
        cache.write("ulke:db:" + g, {"d": 20260701, "n": len(ks), "v": {u: {str(y): round(t * r.uniform(0.96, 1.04), 2) for y in range(2004, 2025)} for u in ks for t in (gd[u] * 1e9 * r.uniform(0.1, 0.5) if f == "big" else r.uniform(20, 75),)}}, "Dünya Bankası")


def _kisisel(P: Piyasa, simdi: float) -> None:
    from bt.core import settings
    from bt.core.db import udb
    for k, v in (("ilk.eski", 0),):
        settings.put(k, v)
    for k, v in (("ulke", "US"), ("lang", "en"), ("kaynak_onay", "20261227/1"), ("kapali", ""), ("saat", "America/New_York")):
        settings.set(k, v)
    g = lambda gun: next(i for i, d in enumerate(P.G) if d >= gun)

    def al(gun: Tuple[int, int, int], typ: str, k: str = "", q: float = None, amt: float = None) -> tuple:
        i = g(dt.date(*gun))
        return 1, P.g[i], typ, "US:" + k if k else None, q, P.c[k][i] if k and amt is None else None, "USD", 1.0 if typ in ("AL", "SAT") else 0, amt, simdi
    udb.ex("INSERT INTO pf(id,name,ccy,created) VALUES(1,'Sample portfolio','USD',?)", simdi)
    udb.many("INSERT INTO tx(pf,d,typ,sym,qty,px,ccy,fee,amt,created) VALUES(?,?,?,?,?,?,?,?,?,?)", [
        al((2025, 1, 6), "PARA_GIR", amt=70000.0), al((2025, 1, 8), "AL", "NRVN", 110), al((2025, 1, 8), "AL", "MEDQ", 140), al((2025, 2, 12), "AL", "PTRX", 35), al((2025, 3, 18), "AL", "BNKA", 150), al((2025, 5, 20), "AL", "QBLT", 150),
        al((2025, 9, 9), "AL", "BZRA", 220), al((2025, 11, 4), "SAT", "PTRX", 10), al((2026, 2, 17), "AL", "HVYM", 35), al((2026, 6, 10), "AL", "CLNW", 130), al((2026, 9, 22), "SAT", "NRVN", 25)])
    udb.many("INSERT INTO watch(name,ord,syms) VALUES(?,?,?)", [("Large companies", 0, ",".join("US:" + k for k in ("NRVN", "QBLT", "TELW", "LNTR", "BZRA", "FRNW", "MEDQ", "BNKA"))), ("Markets", 1, "W:SPX,W:NDX,W:VIX,RT:US10Y,FX:EURUSD,CMD:XAUUSD,CMD:WTI,CRY:BTCUSD")])
    udb.many("INSERT INTO notes(sym,title,body,tags,created,updated) VALUES(?,?,?,?,?,?)", [
        ("US:NRVN", "Why I bought it", "Revenue keeps growing and margins are stable. Check again after the next quarterly results.", "idea", simdi - 86400 * 20, simdi - 86400 * 20), (None, "Plan for January", "1. Read the new annual reports\n2. Compare the banks\n3. Rebalance if one position is above 25%", "plan", simdi - 86400 * 2, simdi - 86400 * 2)])
    udb.many("INSERT INTO alerts(sym,field,op,value,note,active,repeat,created) VALUES(?,?,?,?,'',1,0,?)", [("US:NRVN", "px", ">", json.dumps(round(P.c["NRVN"][-1] * 1.1)), simdi), ("US:QBLT", "pct", "<", "-5.0", simdi), ("W:VIX", "px", ">", "25.0", simdi)])


def kur() -> Piyasa:
    """Depoyu baştan doldurur; yama() çağrılmış olmalı."""
    from bt.core import db, settings
    from bt.core.db import mdb
    from bt.model import borc, inst, market, series, surum, yurtdisi
    simdi = time.time()
    db.init()
    inst.load_world()
    series.load()
    P = Piyasa()
    _dunya(P, simdi)
    _makro(P, simdi)
    _hisseler(P, simdi)
    _sahipler(P)
    _onbellek(P)
    _kisisel(P, simdi)
    yurtdisi.touch("US")
    yurtdisi.compute("US")
    inst.clear(), market.clear()
    _haber(P)
    surum.refresh()
    mdb.ex("UPDATE kv SET fetched=?", simdi)
    borc.job(None)
    return P


if __name__ == "__main__":
    from bt.core import paths
    yama(paths.DATA / "config") if (paths.DATA / "config").is_dir() else (yapilandir(paths.DATA / "config"), yama(paths.DATA / "config"))
    kur()
    print(paths.DATA)

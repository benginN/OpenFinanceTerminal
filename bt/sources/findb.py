"""FinanceDatabase: dünyadaki halka açık şirketlerin adı, ülkesi, sektörü ve kısa tanıtımı. MIT lisanslı açık bir derleme (NOTICE).

Dosya 20 MB, 120 bin satır; bellekte tutulmaz, satır satır okunur.
"""
from __future__ import annotations

import bz2
import csv
import io
from typing import Dict, Iterator

from ..core import errors
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://raw.githubusercontent.com/JerBouma/FinanceDatabase/main/compression/equities.bz2"
NEED = ("symbol", "name", "summary", "currency", "sector", "industry", "exchange", "country", "city", "website", "market_cap", "isin", "delisted")

SECTOR = {"Industrials": "Sanayi", "Materials": "Malzeme", "Financials": "Finans", "Information Technology": "Teknoloji", "Consumer Discretionary": "Döngüsel tüketim", "Health Care": "Sağlık",
          "Consumer Staples": "Temel tüketim", "Real Estate": "Gayrimenkul", "Communication Services": "İletişim", "Energy": "Enerji", "Utilities": "Kamu hizmetleri"}
INDUSTRY = {a.strip(): b.strip() for a, b in (x.split("=") for x in """Media=Medya|Internet Media & Services=İnternet hizmetleri|Entertainment=Eğlence|Fixed & Integrated Telecom=Telekom|Wireless Telecom=Mobil telekom
|Automobiles=Otomobil|Auto Parts=Otomotiv yan sanayi|Leisure Products=Hobi ve spor ürünleri|Apparel & Luxury Goods=Giyim ve lüks ürünler|Household Durables=Dayanıklı ev eşyası|Hospitality & Leisure=Otel, restoran ve eğlence
|Consumer Services=Tüketici hizmetleri|General & Online Retail=Genel ve internet perakendesi|Specialty Retail=Uzman perakende|Wholesale Distributors=Toptan dağıtım|Food Products=Gıda|Beverages=İçecek|Tobacco=Tütün
|Household Products=Ev bakım ürünleri|Personal Care=Kişisel bakım|Grocery & Drug Retail=Market ve eczane zinciri|Oil, Gas & Fuels=Petrol, gaz ve yakıt|Oilfield Services & Equipment=Petrol hizmetleri ve ekipmanı|Banks=Banka
|Insurance=Sigorta|Capital Markets=Sermaye piyasası|Payments & Specialty Finance=Ödeme ve özel finans|Consumer Lending=Tüketici kredisi|Mortgage Finance=Konut finansmanı|Mortgage REITs=İpotek GYO
|Health Care Providers=Sağlık hizmeti|Medical Devices & Supplies=Tıbbi cihaz ve malzeme|Health Care Technology=Sağlık teknolojisi|Pharmaceuticals=İlaç|Biotechnology=Biyoteknoloji|Life Science Tools=Yaşam bilimleri araçları
|Commercial Services=Ticari hizmetler|Professional Services=Profesyonel hizmetler|Conglomerates=Holding|Construction & Engineering=İnşaat ve mühendislik|Machinery=Makine|Building Products=Yapı ürünleri
|Industrial Distribution & Rental=Sanayi dağıtımı ve kiralama|Electrical Equipment=Elektrikli ekipman|Aerospace & Defense=Havacılık ve savunma|Rail & Road Transport=Demir ve kara yolu|Transport Infrastructure=Ulaştırma altyapısı
|Freight & Logistics=Kargo ve lojistik|Shipping=Deniz taşımacılığı|Airlines=Hava yolu|Electronic Components & Instruments=Elektronik bileşen|Computers & Hardware=Bilgisayar ve donanım
|Networking & Communications Equipment=Ağ ve iletişim ekipmanı|Semiconductors & Chip Equipment=Yarı iletken|IT Services=Bilişim hizmetleri|Software=Yazılım|Building Materials=Yapı malzemesi|Mining & Metals=Maden ve metal
|Chemicals=Kimya|Paper & Wood Products=Kağıt ve orman ürünleri|Packaging=Ambalaj|Diversified REITs=Karma GYO|Retail REITs=Perakende GYO|Specialty REITs=Özel amaçlı GYO|Office REITs=Ofis GYO|Industrial REITs=Sanayi ve depo GYO
|Residential REITs=Konut GYO|Hotel REITs=Otel GYO|Health Care REITs=Sağlık GYO|Real Estate Development & Services=Gayrimenkul geliştirme|Electric Utilities=Elektrik dağıtımı|Gas Utilities=Doğal gaz dağıtımı
|Power Producers & Renewables=Elektrik üretimi|Water Utilities=Su|Multi-Utilities=Çok hizmetli şebeke""".replace("\n", "").split("|"))}
SIZE = {"Nano Cap": 1, "Micro Cap": 2, "Small Cap": 3, "Mid Cap": 4, "Large Cap": 5, "Mega Cap": 6}


def download() -> bytes:
    b = fetch("findb", URL, timeout=90).body
    if b[:3] != b"BZh" or len(b) < 5_000_000:
        raise FetchError(errors.CONTRACT, "Şirket dizini beklenen biçimde değil")
    return b


def rows(b: bytes) -> Iterator[Dict[str, str]]:
    """Kapanmamış şirketlerin satırları."""
    try:
        yield from _rows(b)
    except (EOFError, OSError, UnicodeDecodeError) as e:          # sonu kesik ya da bozuk dosya; iş sonra yeniden dener
        raise FetchError(errors.CONTRACT, f"Şirket dizini yarım ya da bozuk indi: {e}")


def _rows(b: bytes) -> Iterator[Dict[str, str]]:
    with bz2.open(io.BytesIO(b), "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        head = next(r, [])
        miss = [c for c in NEED if c not in head]
        if miss:
            raise FetchError(errors.CONTRACT, f"Şirket dizininde sütun eksik: {', '.join(miss)}")
        at = [(c, head.index(c)) for c in NEED]
        gone, n = head.index("delisted"), len(head)
        for x in r:
            if len(x) == n and x[gone] != "True":
                yield {c: x[i] for c, i in at}

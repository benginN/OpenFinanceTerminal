"""Haber manşetleri (RSS) ve haftalık ekonomik takvim. Yalnız başlık, saat ve bağlantı saklanır, metin kopyalanmaz.

Akışların hepsi yayıncının kendi RSS adresidir. Koşulu programla okumayı yasaklayan yayın eklenmez (CNBC, Dow Jones bu yüzden yok); koşulu belirsiz olanlar
kendi adıyla durur ki ayarlardan tek tek kapatılabilsin.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Optional

from ..core import errors, health, kaynak as registry, tr
from ..core.errors import FetchError
from ..core.http import fetch

FEEDS = {
    "aa": ("AA Ekonomi", "https://www.aa.com.tr/tr/rss/default?cat=ekonomi", "tr"),
    "bht": ("Bloomberg HT", "https://www.bloomberght.com/rss/tum-haberler.xml", "tr"),
    "ntv": ("NTV Ekonomi", "https://www.ntv.com.tr/ekonomi.rss", "tr"),
    "ht": ("Habertürk Ekonomi", "https://www.haberturk.com/rss/ekonomi.xml", "tr"),
    "dunya": ("Dünya", "https://www.dunya.com/rss", "tr"),
    "ekonomim": ("Ekonomim", "https://www.ekonomim.com/rss", "tr"),
    "milliyet": ("Milliyet Ekonomi", "https://www.milliyet.com.tr/rss/rssnew/ekonomirss.xml", "tr"),
    "inv": ("Investing.com Borsa", "https://tr.investing.com/rss/news_25.rss", "tr"),
    "trt": ("TRT Haber Ekonomi", "https://www.trthaber.com/ekonomi_articles.rss", "tr"),
    "tcmb": ("TCMB", "https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Bottom+Menu/Diger/RSS/Basin+Duyurulari", "tr"),
    "bbc": ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "en"),
    "bbct": ("BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml", "en"),
    "nyt": ("New York Times", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", "en"),
    "nyte": ("New York Times Economy", "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml", "en"),
    "nytt": ("New York Times Technology", "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml", "en"),
    "guardian": ("Guardian Business", "https://www.theguardian.com/uk/business/rss", "en"),
    "gus": ("Guardian US Business", "https://www.theguardian.com/us/business/rss", "en"),
    "gec": ("Guardian Economics", "https://www.theguardian.com/business/economics/rss", "en"),
    "gte": ("Guardian Technology", "https://www.theguardian.com/technology/rss", "en"),
    "ft": ("Financial Times", "https://www.ft.com/rss/home", "en"),
    "ecb": ("ECB", "https://www.ecb.europa.eu/rss/press.html", "en"),
    "fed": ("Fed", "https://www.federalreserve.gov/feeds/press_all.xml", "en"),
    "bea": ("BEA", "https://apps.bea.gov/rss/rss.xml", "en"),
}
KAYNAK = {"inv": "hinvesting", "ft": "hft", "tcmb": "tcmb", "ecb": "ecb", "fed": "fed", "bbct": "haber.bbc", "nyte": "haber.nyt", "nytt": "haber.nyt", "gus": "haber.guardian", "gec": "haber.guardian", "gte": "haber.guardian"}          # akış → kütükteki kaynağı (config/kaynaklar.csv); yazmayan "haber.<akış>"
KURUM = ("tcmb", "ecb", "fed", "bea")                             # yayın değil, duyurusunu yayımlayan resmî kurum
GOOGLE = "hgoogle"


def kaynak(k: str) -> str:
    return KAYNAK.get(k, "haber." + k)


def acik() -> List[str]:
    """Ayarlardan kapatılmamış akışlar"""
    return [k for k in FEEDS if not health.closed(kaynak(k))]


def kapali() -> List[str]:
    """Ayarlardan kapatılmış haber kaynaklarının adları; ekran neyin eksik olduğunu bununla söyler."""
    return [k.ad for k in registry.hepsi().values() if (k.kod.startswith("haber.") or k.kod in (GOOGLE, "hinvesting", "hft")) and health.closed(k.kod)]


_SOZ = re.compile(r"\b(?:ekonomi|enflasyon|faiz|dolar|euro|avro|altin(?!a\b|da|i ciz)|gumus|borsa|bist|hisse(?!di|t)|tahvil|merkez bankasi|vergi|stopaj|ihracat|ithalat|buyume|issizlik|istihdam|asgari ucret|maas|emekli|butce|harcama plan|kredi|banka|yatirim|sirket|"
                  r"ticaret|petrol|dogal ?gaz|elektrik|enerji|akaryakit|konut|kira|otomotiv|sanayi|uretim|tarim|piyasa|kripto|bitcoin|halka arz|gumruk|tarife|yaptirim|milyar|trilyon|fiyat|cip |cipl|(?:tcmb|fed|ecb|imf|opec|bddk|spk|zam|zammi)\b)")


def money(title: str) -> bool:
    """Başlıkta ekonomiyi anlatan bir sözcük var mı?"""
    return bool(_SOZ.search(tr.fold(title)))


_AYLAR = [tr.fold(a)[:3] for a in tr.AYLAR]
_AY = re.compile(rf"(\d{{1,2}}) ({'|'.join(_AYLAR)})\w* (\d{{4}}) (\d\d):(\d\d)")


def _when(s: str) -> Optional[float]:
    s = (s or "").strip()
    if not s:
        return None
    m = _AY.match(tr.fold(s))                    # TCMB: 17 Ara 2026 14:00:00
    if m:
        return dt.datetime(int(m[3]), _AYLAR.index(m[2]) + 1, int(m[1]), int(m[4]), int(m[5]), tzinfo=dt.timezone(dt.timedelta(hours=3))).timestamp()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone(dt.timedelta(hours=3)))
    return d.timestamp()


def _items(b: bytes, src: str, name: str, lang: str) -> List[dict]:
    b = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", b.lstrip(b"\xef\xbb\xbf \r\n\t"))
    try:
        x = ET.fromstring(b)
    except ET.ParseError as e:
        raise FetchError(errors.CONTRACT, f"RSS okunamadı: {e}")
    out = []
    for it in x.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        g = {}
        for c in it:
            k = c.tag.split("}")[-1]
            g.setdefault(k, c.get("href") if k == "link" and not (c.text or "").strip() else (c.text or "").strip())
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", html.unescape(g.get("title") or "")))).strip()
        u = g.get("link") or ""
        if t and re.match(r"https?://", u):
            out.append({"title": t[:300], "url": u, "ts": _when(g.get("pubDate") or g.get("published") or g.get("updated") or g.get("date")), "src": src,
                        "name": g.get("source") or name, "lang": lang})
    return out


def feed(k: str) -> List[dict]:
    name, u, lang = FEEDS[k]
    if k == "inv":
        r = fetch("hinvesting", u, expect="xml", retries=1, timeout=15)
    elif k == "ft":
        r = fetch("hft", u, expect="xml", retries=1, timeout=15)
    else:
        r = fetch("haber", u, expect="xml", retries=1, timeout=15)
    return _items(r.body, k, name, lang)


def search(q: str, lang: str = "tr") -> List[dict]:
    """Google Haberler araması: şirket ya da konu başına manşetler."""
    p = {"q": q, "hl": "tr", "gl": "TR", "ceid": "TR:tr"} if lang == "tr" else {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    v = _items(fetch("hgoogle", "https://news.google.com/rss/search?" + urllib.parse.urlencode(p), expect="xml", retries=1, timeout=15).body, "gn", "Google Haberler", lang)
    for x in v:
        if x["name"] and x["title"].endswith(" - " + x["name"]):
            x["title"] = x["title"][: -len(x["name"]) - 3]
    return sorted(v, key=lambda x: -(x["ts"] or 0))


CCY = {"USD": "ABD", "EUR": "Avro Bölgesi", "GBP": "İngiltere", "JPY": "Japonya", "CNY": "Çin", "AUD": "Avustralya", "CAD": "Kanada", "CHF": "İsviçre", "NZD": "Yeni Zelanda", "TRY": "Türkiye"}


def calendar_week() -> List[dict]:
    """Bu haftanın ekonomik takvimi."""
    v = fetch("takvim", "https://nfs.faireconomy.media/ff_calendar_thisweek.json", expect="json", retries=0).json()
    out = []
    for x in v:
        try:
            t = dt.datetime.fromisoformat(x["date"]).timestamp()
        except (KeyError, ValueError):
            continue
        out.append({"ts": t, "ccy": x.get("country"), "country": CCY.get(x.get("country"), x.get("country")), "title": x.get("title") or "", "impact": x.get("impact") or "",
                    "forecast": x.get("forecast") or "", "previous": x.get("previous") or "", "actual": x.get("actual") or ""})
    return out

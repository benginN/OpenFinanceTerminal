"""Kaynak sağlığı. Yeşil ışık yalnız gerçekten başarılı bir çağrıdan sonra yanar.

Son durum `health` tablosunda, saat başına kaç alımın başarılı ve başarısız olduğu `health_h` tablosunda durur (DURUM ekranındaki şerit).
"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Set, Tuple

from . import bus, kaynak
from .db import mdb
from .errors import NET, TRANSIENT, FetchError

# Kaynak adı → (ekranda görünen ad, ne sağlar, yanıt vermezse yerine geçen). Kodda istek atılan her ad burada olmalı (tests/test_durum.py denetler).
SOURCES = {
    "bist.thb": ("Borsa İstanbul bülteni", "Gün sonu fiyat, hacim, açığa satış", "İş Yatırım"),
    "bist.endeks": ("Borsa İstanbul endeksleri", "Endeks seviyesi ve üyelik", "İş Yatırım"),
    "bist.viop": ("Borsa İstanbul VİOP", "Vadeli ve opsiyon", ""),
    "bist.ttb": ("Borsa İstanbul tahvil", "Tahvil fiyat ve getirisi", ""),
    "bist.ref": ("Borsa İstanbul referans", "TLREF, genel kurul, halka arz, kod değişikliği", ""),
    "isy.quote": ("İş Yatırım kotasyon", "Gecikmeli fiyat, sermaye, halka açıklık, analist tahmini", "Gün sonu bülteni"),
    "isy.chart": ("İş Yatırım grafik", "Gün içi fiyat, endekslerin uzun geçmişi", ""),
    "isy.fin": ("İş Yatırım mali tablo", "Bilanço, gelir, nakit akışı", ""),
    "isy.ca": ("İş Yatırım sermaye işlemleri", "Temettü, bedelli, bedelsiz, hedef fiyat", ""),
    "isy.yab": ("İş Yatırım yabancı oranı", "Yabancı payı", ""),
    "takasbank": ("Takasbank", "Ödünç pay oranları ve açık ödünç", ""),
    "spk": ("Sermaye Piyasası Kurulu", "Halka arz için başvuran şirketler", ""),
    "kap": ("KAP", "Bildirimler, ortaklar, künyeler", ""),
    "tcmb.kur": ("TCMB günlük kur bülteni", "Resmî kur, EVDS yanıt vermezse", ""),
    "tcmb.makro": ("TCMB sayfaları", "Faiz kararı toplantı takvimi", ""),
    "evds": ("TCMB EVDS", "Türkiye makro serileri, resmî kurlar, ülke faizleri", "TCMB günlük kur bülteni"),
    "tefas": ("TEFAS", "Yatırım fonları", ""),
    "cnbc.quote": ("CNBC kotasyon", "Dünya endeksi, döviz, emtia, faiz, yabancı hisse", ""),
    "cnbc.chart": ("CNBC grafik", "Dünya fiyat geçmişi", ""),
    "ecb": ("Avrupa Merkez Bankası", "1999'dan beri referans kurlar", ""),
    "ecb.veri": ("Avrupa Merkez Bankası, faiz", "Avro bölgesi tahvil eğrisi, para analistleri anketi", ""),
    "nyfed": ("New York Fed", "Gecelik dolar faizleri, piyasa beklenti anketi", ""),
    "hazine": ("ABD Hazinesi", "Devlet tahvili eğrisi", ""),
    "boe": ("İngiltere Merkez Bankası", "Gecelik faiz takası eğrisi", ""),
    "fred": ("FRED", "ABD ve dünya makro serileri", ""),
    "binance": ("Binance", "Kripto fiyat ve geçmiş", ""),
    "coingecko": ("CoinGecko", "Kripto piyasa değeri", ""),
    "cftc": ("CFTC", "Vadeli pozisyonlar (COT)", ""),
    "worldbank": ("Dünya Bankası", "Ülke istatistikleri", ""),
    "imf": ("IMF", "Tahminler (WEO)", ""),
    "ziraat": ("Ziraat Bankası", "Türkiye eurobondları", ""),
    "takvim": ("ForexFactory", "Haftalık ekonomik takvim", ""),
    "rip": ("Ulusal Veri Yayımlama Takvimi", "Türkiye resmî istatistik takvimi", ""),
    "haber": ("Haber akışları", "Türk siteleri, BBC, New York Times, Guardian, Fed, ECB, TCMB ve BEA manşetleri", ""),
    "hgoogle": ("Google Haberler", "Şirket, ülke ve sözcük araması", ""),
    "hinvesting": ("Investing.com haberleri", "Türkçe borsa manşetleri", ""),
    "hft": ("Financial Times manşetleri", "İngilizce manşetler", ""),
    "nasdaq.sym": ("Nasdaq dizini", "ABD sembol listesi", ""),
    "findb": ("FinanceDatabase", "Dünya şirketlerinin adı, sektörü, tanıtımı", ""),
    "yahoo": ("Yahoo Finance", "Dünya hisselerinin kapanışları, temettü, mali tablo", "CNBC"),
    "wiki": ("Vikipedi", "Dünya endekslerinin üye listeleri", ""),
    "sec": ("SEC", "ABD şirketlerinin resmî bildirimleri, mali tabloları ve ortakları", ""),
    "amf": ("AMF", "Fransa'da hisselerin düşeceğine oynayan fonlar", ""),
    "fi": ("Finansinspektionen", "İsveç'te hisselerin düşeceğine oynayan fonlar ve yöneticilerin kendi hisselerindeki işlemleri", ""),
    "bafin": ("BaFin", "Almanya'da yöneticilerin kendi hisselerindeki işlemleri ve büyük ortaklar", ""),
    "ssr": ("Finanstilsynet", "Norveç'te hisselerin düşeceğine oynayan fonlar", ""),
    "finra": ("FINRA", "ABD hisselerinde açığa satılmış pay sayısı, iki haftada bir; yalnız ticari olmayan kullanım için, kapalı gelir", ""),
    "twelve": ("Twelve Data", "Küçük borsaların kod listesi", ""),
}
HOSTS: Dict[str, Set[str]] = {}      # kaynak → istek attığı sunucular; açık devrenin hangi kaynağı beklettiği buradan bilinir
NEAR = 150                           # son bu kadar saniyede başka bir kaynak yanıt verdiyse bilgisayarın bağlantısı vardır
KEEP = 30 * 24                       # saatlik özet kaç saat saklanır

_down: Dict[str, float] = {}         # bağlantı yokken başarısız olan kaynaklar ve ilk anları
_lock = threading.Lock()
back = 0.0                           # bağlantının son geri gelişi
changed = 0.0                        # bir kaynağın durumunun son değiştiği an; ışıkları önce hesaplanmışsa yeniden hesaplatır


def _tell(v: dict) -> None:
    global changed
    changed = time.time()
    bus.publish("health", v)


def _hour(c, src: str, t: float, ok: int, err: int) -> None:
    c.execute("INSERT INTO health_h(src,h,ok,err) VALUES(?,?,?,?) ON CONFLICT(src,h) DO UPDATE SET ok=ok+excluded.ok, err=err+excluded.err", (src, int(t // 3600), ok, err))


def groups() -> List[Tuple[str, str, str]]:
    """Ayarlardan tek tek kapatılabilen kaynaklar: (kod, ad, oradan gelen veri). Kütüğe (config/kaynaklar.csv) daha yazılmamış kaynak da listede durur."""
    out = [(k.kod, k.ad, k.ne) for k in kaynak.hepsi().values()]
    var = {g.split(".")[0] for g, _, _ in out}
    return out + [(g, SOURCES[k][0], SOURCES[k][1]) for g, k in {k.split(".")[0]: k for k in reversed(list(SOURCES))}.items() if g not in var]


def closed(src: str) -> bool:
    """Bu kaynağa gidilmiyor mu: kullanıcı kapattı ya da bağlantısı bu pakette yok"""
    return kaynak.kapali(src)


def ok(src: str, ms: float = 0, as_of: Optional[str] = None) -> None:
    t = time.time()
    with mdb.tx() as c:
        was = c.execute("SELECT fails FROM health WHERE src=?", (src,)).fetchone()
        c.execute("""INSERT INTO health(src,last_try,last_ok,fails,oks,ms,as_of) VALUES(?,?,?,0,1,?,?)
              ON CONFLICT(src) DO UPDATE SET last_try=excluded.last_try, last_ok=excluded.last_ok, fails=0, oks=oks+1,
              ms=CASE WHEN excluded.ms>0 THEN ROUND(COALESCE(ms,excluded.ms)*0.7+excluded.ms*0.3) ELSE ms END,
              as_of=COALESCE(excluded.as_of, as_of)""", (src, t, t, ms, as_of))
        _hour(c, src, t, 1, 0)
    if was and was[0]:
        _tell({"src": src, "ok": True})
    if _down:
        _returned(t)


def fail(src: str, e: Exception) -> None:
    kind = e.kind if isinstance(e, FetchError) else "ERROR"
    msg = (e.detail or e.message()) if isinstance(e, FetchError) else f"{type(e).__name__}: {e}"
    t = time.time()
    with mdb.tx() as c:
        if getattr(e, "net", False):
            if c.execute("SELECT 1 FROM health WHERE src<>? AND last_ok BETWEEN ? AND ? LIMIT 1", (src, t - NEAR, t + 5)).fetchone():
                e.detail = msg = "Sunucunun adresi bulunamadı"          # type: ignore[attr-defined]      # başka kaynak yanıt veriyor: bağlantı var, sorun bu adreste
                kind = TRANSIENT
            else:
                kind = NET
        n = 0 if kind == NET else 1                                       # bağlantı yokken kaynağın başarısızlık sayacı işlemez
        c.execute("""INSERT INTO health(src,last_try,last_err,kind,msg,fails,errs) VALUES(?,?,?,?,?,?,?)
              ON CONFLICT(src) DO UPDATE SET last_try=excluded.last_try, last_err=excluded.last_err, kind=excluded.kind,
              msg=excluded.msg, fails=fails+excluded.fails, errs=errs+excluded.errs""", (src, t, t, kind, msg[:300], n, n))
        _hour(c, src if n else "", t, 0, 1)
        fails = c.execute("SELECT fails FROM health WHERE src=?", (src,)).fetchone()[0]
    if not n:
        with _lock:
            _down.setdefault(src, t)
            fails = 1 if len(_down) == 2 else 0
    if 0 < fails <= 3:                                                    # ışığın rengi en geç üçüncü başarısızlıkta oturur; sonrası yalnız sayaçtır
        _tell({"src": src, "ok": False, "kind": kind})


def _returned(t: float) -> None:
    """Bağlantı geri geldi: yokluğunda başarısız olan işler sıralarını beklemeden yeniden denenir. Tek kaynak düşmüşse sorun o adrestedir; beş dakikada bir sınırı,
    bağlantı gidip gelirken aynı işlerin durmadan yeniden başlamasını önler."""
    global back
    with _lock:
        n, a = len(_down), min(_down.values(), default=t)
        _down.clear()
        if n < 2 or 0 <= t - back < 300:
            return
        back = t
    mdb.ex("UPDATE jobs SET next_run=0 WHERE status='hata' AND last_end>=?", a)
    _tell({"net": True})


def alive(c, t: float) -> None:
    """Programın açık kaldığı dakika; zamanlayıcı dakikada bir çağırır. Eski saatler saat başında silinir."""
    _hour(c, "", t, 1, 0)
    if t % 3600 < 60:
        c.execute("DELETE FROM health_h WHERE h<?", (int(t // 3600) - KEEP,))

"""Bütün işlerin listesi ve sıklığı. İlk kurulumda öncelik sırası (prio) ekranların ne kadar çabuk dolacağını belirler."""
from __future__ import annotations

from ..core import settings
from ..core.jobs import Job, scheduler
from ..model import borc, bugun, durum, ev, faizyol, fin, fund, iceriden, kapx, makro, market, quotes, sirket, ulke, yurtdisi
from . import alerts, borsalar, denetim, derived, etf, fonrapor, ingest, turkiye, uyelik

H, D = 3600.0, 86400.0


def _strateji(ctx) -> str:
    from ..fn import analiz, sinama, sirket, strateji      # ekran katmanı işleri de içe aktarıyor; döngü olmasın
    r = strateji.prepare(ctx)
    for f in (analiz.prepare, sirket.yearly, lambda: sinama.prepare(ctx)):
        if not ctx.stopping:
            f()
    return r


def _bugun(ctx) -> str:
    """Önce bütün borsaların cümleleri, sonra kullanıcının borsasının keşif kartları; öteki borsaların kartları TOP'ta açılınca hesaplanır."""
    from ..fn import _kesif
    r = bugun.hazirla(ctx)
    n = _kesif.hazirla(ctx, ev.ev().b)
    return r + (f", {n} kart hazırlandı" if n else "")


def register() -> None:
    q = max(60, settings.get("quote_seconds"))
    scheduler.add(
        # canlı
        Job("kotasyon", "BIST kotasyonları", quotes.job_bist, open_every=q, every=H, prio=2, retry=180),
        Job("dunya", "Dünya kotasyonları", quotes.job_world, every=150, prio=2, retry=240),
        Job("kripto", "Kripto kotasyonları", quotes.job_crypto, every=60, prio=3, retry=180),
        Job("kap", "KAP bildirimleri", ingest.kap_poll, open_every=60, every=240, prio=3, retry=300),
        Job("alarm", "Alarm denetimi", alerts.run, every=30, prio=4, retry=60),
        # gün sonu
        Job("uyelik", "Endeks üyelikleri", ingest.members, at="08:40", prio=0, retry=900),
        Job("bulten", "Borsa bülteni", ingest.eod, every=900, prio=1, retry=900, heavy=True),
        Job("endeks", "Endeks kapanışları", ingest.index_eod, every=1200, prio=1, retry=900),
        Job("endeks_yakin", "Endeks boşluk tamamlama", ingest.index_recent, every=6 * H, prio=5),
        Job("sermaye", "Temettü ve sermaye artırımı", ingest.corporate, every=12 * H, prio=2, retry=H),
        Job("yabanci", "Yabancı payı", ingest.foreign, every=4 * H, prio=5, retry=H),
        Job("odunc", "Ödünç oranları ve açık ödünç", turkiye.odunc, every=2 * H, prio=6, retry=H),
        Job("nabiz", "Şirketlerin aylık sayıları", turkiye.nabiz, every=4 * H, prio=8, retry=2 * H),
        Job("arz", "Halka arz başvuruları", turkiye.halka_arz, every=12 * H, prio=6, retry=2 * H, needs=("spk:arz",)),
        Job("viop", "VİOP bülteni", ingest.viop, every=H, prio=5, retry=H),
        Job("tahvil", "Tahvil bülteni", ingest.ttb, every=H, prio=6, retry=H),
        Job("eurobond", "Eurobond fiyatları", ingest.eurobonds, every=4 * H, prio=6, retry=H),
        Job("fon", "TEFAS fonları", ingest.funds, every=8 * H, prio=5, retry=H),
        Job("fon_gunluk", "Fon büyüklükleri ve para girişi", fund.daily_job, every=4 * H, prio=6, retry=H, heavy=True),
        # hesap
        Job("fotograf", "Tarayıcı verisi", derived.snapshot, every=3 * H, prio=4, retry=600, needs=(market.VER,)),
        Job("strateji", "Ağır hesaplar", _strateji, every=1800, prio=7, retry=H, heavy=True),
        Job("bugun", "Ana ekranın cümleleri ve kartları", _bugun, every=600, prio=5, retry=1800, heavy=True),
        Job("kalite", "Veri denetimi", derived.quality, at="19:40", prio=8),
        Job("yedek", "Kişisel veri yedeği", derived.backup, at="13:00", prio=8, retry=H),
        Job("ekran", "Ekran denetimi", denetim.run, every=D, prio=9, retry=6 * H, heavy=True, needs=(durum.EKRAN,)),
        # yavaş ve uzun
        Job("sirket", "Şirket künyeleri", ingest.companies, every=7 * D, prio=3, retry=900),
        Job("makro", "Makro seriler", derived.macro, every=6 * H, prio=6, retry=H, heavy=True),
        Job("dunya_gecmis", "Dünya fiyat geçmişi", derived.world_history, every=12 * H, prio=6, retry=H, heavy=True),
        Job("haber", "Haber akışları", derived.news, every=1800, prio=6, retry=1800),
        Job("takvim", "Ekonomik takvim", makro.takvim_isi, every=6 * H, prio=6, retry=H),
        Job("ulke", "Ülke verileri (IMF, Dünya Bankası, TCMB)", ulke.job, every=7 * D, prio=8, retry=6 * H, needs=("ulke:weo", "ulke:faiz", "ulke:endeks")),
        Job("faizyol", "Merkez bankalarından beklenen faiz", faizyol.isi, every=6 * H, prio=7, retry=H, needs=("faizyol:effr", "faizyol:avroegri")),
        Job("cot", "CFTC pozisyonları", derived.cot, every=12 * H, prio=8, retry=2 * H),
        Job("mali", "Mali tablolar", derived.fundamentals, every=2 * H, prio=6, retry=1800, heavy=True),
        Job("mali_derin", "Mali tablo geçmişi (10 yıl)", derived.deepen, every=3 * H, prio=8, retry=2 * H, heavy=True),
        Job("endeks_gecmis", "Endeks geçmişi", ingest.index_history, every=7 * D, prio=7, retry=H),
        Job("gecmis", "Bülten geçmişi", ingest.backfill, every=12 * H, prio=7, retry=1800, heavy=True),
        Job("kap_gecmis", "KAP geçmişi", ingest.kap_backfill, every=D, prio=8, retry=1800),
        Job("kap_islem", "KAP işlem bildirimleri", kapx.job_kapx, every=2 * H, prio=8, retry=2 * H),
        Job("kap_ortak", "Ortaklar ve yönetim kurulları", kapx.job_ortak, every=7 * D, prio=8, retry=6 * H, heavy=True, needs=tuple(f"kapo:{k}" for k in kapx.ALL)),
        Job("kap_tms", "Enflasyon muhasebesi denetimi", kapx.job_tms, every=12 * H, prio=8, retry=6 * H, needs=(fin.TMS,)),
        Job("fon_rapor", "Fonların portföy raporları", fonrapor.run, every=12 * H, prio=8, retry=2 * H),
        Job("karne", "Puan geçmişi ve bilanço panosu", sirket.job_skor, every=12 * H, prio=7, retry=2 * H, heavy=True, needs=(market.VER,)),
        Job("abd", "ABD sembol listesi", ingest.us_symbols, every=7 * D, prio=6, retry=H),
        # dünya borsaları
        Job("dizin", "Dünya şirket dizini", yurtdisi.directory, every=30 * D, prio=6, retry=6 * H, needs=("dizin",)),
        Job("borsalar", "Dünya borsaları, kapanış", borsalar.close, every=600, prio=6, retry=1800, heavy=True),
        Job("borsa_gecmis", "Dünya borsaları, bir yıllık geçmiş", borsalar.history, every=6 * H, prio=7, retry=H, heavy=True),
        Job("etf", "Dünya borsa fonları", etf.run, every=1200, prio=6, retry=H, heavy=True, needs=("etf:dizin",)),
        Job("borsa_oran", "Yabancı şirketlerin mali tabloları", borsalar.ratios, every=2 * H, prio=9, retry=2 * H, heavy=True),
        Job("borc", "Borç takvimleri", borc.job, every=D, prio=9, retry=6 * H, heavy=True, needs=(borc.DUVAR,)),
        Job("dunya_uyelik", "Dünya endekslerinin üyeleri", uyelik.lists, every=D, prio=6, retry=H),
        Job("yonetici", "ABD'de yöneticilerin alış ve satışları", iceriden.job_yonetici, every=2 * D, prio=9, retry=12 * H),
        Job("tahmin", "Analist tahminleri", derived.cards, every=2 * D, prio=9, retry=2 * H),
    )

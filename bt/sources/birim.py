"""Kaynakların ortak birimleri: kuruşla yazılan fiyatlar, dövizin işlem günü, saati verilmeyen kapanış. İstek atmaz; bağlantı dosyası olmayan pakette de kalır."""
from __future__ import annotations

import datetime as dt
from typing import Optional, Tuple

from ..core import tr

MINOR = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ILA": ("ILS", 100), "ZAc": ("ZAR", 100), "ZAC": ("ZAR", 100), "KWF": ("KWD", 1000)}


def money(ccy: Optional[str]) -> Tuple[str, int]:
    """Kaynağın para kodu → (ana para, bölen). Londra peniyle, Tel Aviv agorayla, Johannesburg sentle, Kuveyt filsle yazar."""
    return MINOR.get(ccy or "", (ccy or "", 1))


def dated(ts: Optional[float]) -> bool:
    """Kaynak yalnız günü vermiş: `cnbc._ts`in koyduğu 16.30 işlem saati değildir, ekrana yazılmaz."""
    return bool(ts) and ts % 86400 == 59400


def ny(t: dt.datetime) -> int:
    """New York'un UTC'den farkı, saat."""
    sunday = lambda m, n: dt.datetime(t.year, m, 1 + (6 - dt.date(t.year, m, 1).weekday()) % 7 + 7 * (n - 1), 7, tzinfo=dt.timezone.utc)
    return -4 if sunday(3, 2) <= t < sunday(11, 1) else -5


def fx_day(ts: float) -> int:
    """Dövizin ve spot metalin işlem günü New York'ta 17.00'de döner: perşembe gecesi cumanın, pazar akşamı pazartesinin günüdür.
    Piyasa cuma 17.00'den pazar 17.00'ye kapalıdır; o arada gelen fiyat cumanındır."""
    t = dt.datetime.fromtimestamp(ts - 1, dt.timezone.utc)                  # 17.00'nin kendisi biten seansın kapanışıdır
    return friday((t + dt.timedelta(hours=ny(t) + 7)).date())


def fx_last(ts: float) -> float:
    """Son işlem anı. Kaynak spot metalde saati hafta sonu da yeniliyor; kapalı piyasada cuma 17.00 yazılır."""
    t = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
    u = t + dt.timedelta(hours=ny(t) + 7)
    if u.weekday() < 5:
        return ts
    f = u.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=u.weekday() - 5, hours=7)
    return (f - dt.timedelta(hours=ny(f))).timestamp()


def friday(d: dt.date) -> int:
    """Hafta sonu günü cumaya çekilir."""
    return tr.ymd(d - dt.timedelta(days=max(0, d.weekday() - 4)))

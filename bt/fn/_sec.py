"""SEC'ten beslenen bölümlerin ortak parçası: kurum isteği geri çevirince ne yazılacağı ve kullanıcının adresini yazacağı kutu."""
from __future__ import annotations

from typing import List, Optional

from ..core import bus, errors, settings
from ..core.errors import FetchError, UserError
from ..sources import sec
from . import action, ui as U


def red(e: Optional[Exception]) -> bool:
    """Kurum bizi tanımadığı için mi vermedi? (403 ya da onun ardından gelen bekleme)"""
    return isinstance(e, FetchError) and e.kind in (errors.BLOCKED, errors.OPEN) and not isinstance(e, (errors.Offline, errors.Off))


def kapi(e: Exception, ne: str) -> List[dict]:
    """Veri gelmeyince bölümün yerine geçen bloklar. ne: cümlenin öznesi, "Satışın ürünlere dağılımı" gibi."""
    if not red(e) or settings.get("sec_ad"):
        return [U.note(f"{ne} şu an alınamadı. {e.message() if isinstance(e, FetchError) else ''}".strip(), "warn")]
    return [U.note(f"{ne} ABD'nin sermaye piyasası kurumundan (SEC) gelir. Kurum, belgelerini okuyan programların bir e-posta adresi bildirmesini istiyor ve bildirmeyeni zaman zaman geri çeviriyor. "
                   "Adresini yazarsan yalnız sec.gov'a gider; başka hiçbir yere gönderilmez, bu bilgisayarda durur."),
            U.form("sec_ad", [{"id": "ad", "label": "E-posta adresin", "w": 240}], "Kaydet ve yeniden dene")]


def adres(a: str) -> None:
    """Adresi saklar ve SEC'e hemen yeniden sorulmasını sağlar."""
    try:
        settings.set("sec_ad", a)
    except ValueError:
        raise UserError("Bu bir e-posta adresine benzemiyor", hint="ornek@ornek.com biçiminde yaz.")
    sec.serbest()
    bus.publish("user", {"action": "settings"})


@action("sec_ad")
def yaz(b):
    a = str(b.get("ad") or "").strip()
    adres(a)
    return {"msg": "Adresin saklandı; SEC'e yeniden soruluyor" if a else "Adresin silindi"}

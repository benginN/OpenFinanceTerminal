"""Hata türleri. Her tür, tekrar deneme ve devre kesici davranışını belirler."""
from __future__ import annotations

from typing import Tuple

TRANSIENT = "TRANSIENT"   # zaman aşımı, kopma, 5xx: tekrar denenir
RATE = "RATE"             # 429: beklenir
BLOCKED = "BLOCKED"       # 403, güvenlik duvarı sayfası: uzun beklenir
AUTH = "AUTH"             # anahtar yok ya da geçersiz
NOTFOUND = "NOTFOUND"     # 404: kaynak sağlam, kayıt yok
CONTRACT = "CONTRACT"     # yanıt beklenen biçimde değil
EMPTY = "EMPTY"           # veri beklenirken boş geldi
OPEN = "OPEN"             # devre kesici açık, istek atılmadı
NET = "NET"               # yalnız sağlık kaydında: bilgisayarın internet bağlantısı yoktu, suç kaynakta değil

MESSAGES = {
    TRANSIENT: "Kaynağa ulaşılamadı",
    RATE: "Kaynak istek sınırı koydu",
    BLOCKED: "Kaynak erişimi reddetti",
    AUTH: "Erişim anahtarı gerekli",
    NOTFOUND: "Kayıt bulunamadı",
    CONTRACT: "Kaynağın biçimi değişmiş",
    EMPTY: "Kaynak boş yanıt verdi",
    OPEN: "Kaynak geçici olarak dinlendiriliyor",
}


class FetchError(Exception):
    """Dış kaynaktan veri alınamadı."""
    net = False               # adres çözülemedi ya da ağ yok: sorun büyük olasılıkla bilgisayarın bağlantısında

    def __init__(self, kind: str, detail: str = "", *, source: str = "", status: int = 0, retry_after: float = 0):
        self.kind = kind
        self.detail = detail
        self.source = source
        self.status = status
        self.retry_after = retry_after
        super().__init__(self.message())

    def message(self) -> str:
        m = MESSAGES.get(self.kind, "Bilinmeyen hata")
        if self.source:
            m = f"{self.source}: {m}"
        if self.status:
            m += f" (HTTP {self.status})"
        if self.detail:
            m += f". {self.detail}"
        return m


class Offline(FetchError):
    """Çevrimdışı kip: istek hiç atılmadı. Toplu işler açık devre gibi görüp durur."""

    def __init__(self):
        super().__init__(OPEN)

    def message(self) -> str:
        return "Çevrimdışı kip açık; bu veri bilgisayarda kayıtlı değil"


class Off(Offline):
    """Kullanıcının ayarlardan kapattığı kaynak: hiç gidilmez. Yedeği olan veri yedekten gelir, olmayan son haliyle kalır."""

    def __init__(self, name: str):
        super().__init__()
        self.source = name
        self.args = (self.message(),)

    def message(self) -> str:
        return f"{self.source} ayarlardan kapalı; buradan gelen veri yenilenmiyor"


class Yok(Off):
    """Bağlantısı bu pakette bulunmayan kaynak: koşulu programla okumayı yasaklıyor (config/kaynaklar.csv)."""

    def message(self) -> str:
        return f"Bu veri {self.source} sitesinden gelir; bu sürümde yok"


class Onaysiz(Off):
    """İlk açılış: kullanıcı verilerin nereden geleceğini daha seçmedi, dışarı hiç istek çıkmaz."""

    def __init__(self):
        super().__init__("")

    def message(self) -> str:
        return "Veri kaynaklarını daha seçmedin; seçene kadar hiçbir siteye istek gitmez"


class Slow(FetchError):
    """Kaynak ya da uzun bir hesap süresinde bitmedi; iş arkada sürüyor."""

    def __init__(self, detail: str = "Hazır olunca ekran kendiliğinden yenilenir."):
        super().__init__(TRANSIENT, detail)

    def message(self) -> str:
        return "Veri hazırlanıyor" + (f". {self.detail}" if self.detail else "")


class DbBlocked(Exception):
    """Veritabanı dosyasına şu an erişilemiyor (izin, dolu disk, kilit). Dosya bozuk sayılmaz ve ona dokunulmaz."""


class NewerData(RuntimeError):
    """Veritabanı bu programdan daha yeni bir sürümle yazılmış."""


_DB = (("full", "Diskte yer kalmamış"), ("readonly", "Dosya salt okunur"), ("unable to open", "Dosya açılamadı; izinler ya da bağlı olmayan bir disk olabilir"), ("i/o error", "Diskten okunamadı"), ("locked", "Dosya başka bir program tarafından kullanılıyor"))


def db_text(e: Exception) -> str:
    """SQLite'ın İngilizce iletisinin okunur karşılığı."""
    s = str(e).lower()
    return next((t for k, t in _DB if k in s), str(e))


def db_why(e: Exception) -> Tuple[str, str]:
    """Çalışırken çıkan veri dosyası hatasının iletisi ve çaresi; nedeni programın kendisiyse (yanlış sorgu) boş."""
    s = str(e).lower()
    if "malformed" in s or "not a database" in s:
        return "Piyasa verisinin okunamayan bir bölümü var", "Programı kapatıp yeniden aç; kendiliğinden onarılır."
    return (f"Veri dosyasına erişilemiyor: {db_text(e)}", "Son yaptığın değişiklik kaydedilmemiş olabilir.") if any(k in s for k, _ in _DB) else ("", "")


class UserError(Exception):
    """İsteğin kendisi hatalı. Mesaj kullanıcıya aynen gösterilir."""

    def __init__(self, message: str, status: int = 400, hint: str = ""):
        super().__init__(message)
        self.status = status
        self.hint = hint


class NoData(UserError):
    """Kaynak sağlam ama istenen veri yok."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message, 404, hint)

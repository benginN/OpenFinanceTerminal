"""Altı adımlık tur: yardım sayfasında liste olarak, ilk açılışta ekranın üstünde adım adım (web/js/ui/tur.js)."""
from __future__ import annotations

from typing import List

from .. import dil
from ..model import ev


def tur() -> List[tuple]:
    """(ad, metin, komut), kullanıcının ülkesinin hissesiyle. Programı kullanmayı öğretir; neye bakılacağını söylemez."""
    k = ev.hisse()["code"]
    return [
        ("1. Bir şirket aç", f"Kodunu ya da adını yaz, Enter'a bas. Dene: {k}", k),
        ("2. Sekmeler arasında gez", "Özet, grafik, mali tablolar, haberler: sekmeler hep açık olan şirketindir. Bütün ekranlar “Daha fazla” menüsünde.", f"{k} FA"),
        ("3. Grafiği kullan", "Aralığı değiştir, gösterge ekle, başka bir kodla kıyasla. Fare tekerleği yaklaştırır, sürükleyince geçmişe gidersin.", f"{k} GP"),
        ("4. Piyasayı süz", "Bütün hisseleri fiyata, büyümeye ya da herhangi bir orana göre süz. Sütun başlığına tıklayınca sıralanır.", "EQS"),
        ("5. İki ekranı yan yana koy", "Komutu Enter yerine Ctrl+Enter ile aç: yeni ekran bunun yanına gelir. Mac'te ⌘+Enter.", f"{k} N"),
        ("6. Kendine göre ayarla", "Hisse fiyatlarını, ülkeyi, dili ve renkleri buradan açar ya da değiştirirsin. Bir ekranı anlamadıysan ? tuşuna bas.", "SETTINGS data sources" if dil.secili() == "en" else "AYAR veri kaynakları"),
    ]

"""HARZ ekranının üst yarısı: borsaya gelmek için sırada bekleyenler, fiyatı açıklananlar, bekleme süreleri."""
from __future__ import annotations

from typing import List, Optional

from ..core import tr
from ..dil import Ham, HamSoz
from ..model import arz as A
from . import ui as U
from ._ortak import kap_items
from .piyasa import name

DILIM = ((0, "6 aydan az"), (6, "6 – 12 ay"), (12, "12 – 18 ay"), (18, "18 – 24 ay"), (24, "2 yıldan çok"))
GUN = 30.4                       # bir ayın ortalama günü


def _ay(gun: float) -> int:
    return int(gun // GUN)


def cumle(H: dict) -> str:
    """Sıra, hız ve onaydan sonrası. Eşik: 45 gündür yeni hisse gelmediyse durgun."""
    s, n = [], len(H["sira"])
    yil = len(H["gelen"])
    if n >= 5:
        s.append(f"Halka arz için {n} şirket SPK'da sıra bekliyor; yarısı {_ay(H['bekleme'])} ay ya da daha uzun süredir bekliyor.")
        if yil >= 6:
            s.append(f"Son bir yılda borsaya {yil} hisse geldi; bu hızla sıranın erimesi {round(n / yil * 12)} ay sürer.")
    if H["ara"] is not None and H["ara"] > A.DURGUN and H["hiz"]:
        s.append(f"Üstelik {H['ara']} gündür yeni hisse gelmiyor; ondan önceki bir yılda ayda ortalama {tr.fmt(H['hiz'], 0)} hisse gelmişti.")
    return " ".join(s)


def _ad(ad: str) -> dict:
    """Şirketin tam unvanı; telefonda ilk iki sözü."""
    return HamSoz(U.cell(ad, tel=" ".join(ad.split()[:2])))


def _belge(x: dict, *asama: str) -> Optional[dict]:
    """Aşamanın KAP bildirimi, tıklanır hücre."""
    q = next((x[a] for a in asama if x.get(a)), None)
    return U.cell(q[0], "Bildirimi aç", cmd=f"KAP {q[1]}") if q else None


def hat(c, ilkler) -> List[dict]:
    H = A.hat(ilkler)
    if not H:
        return []
    c.src("SPK", H["gun"], "eod")
    out: List[dict] = []
    s = cumle(H)
    if s:
        out.append(U.note(s))
    sira, son = H["sira"], H["son"]
    out.append(U.tiles([("Sırada bekleyen", len(sira), "int", f"SPK listesi {tr.day(H['gun'])}", "str", "SPK'ya ilk halka arz için başvurmuş, borsada henüz işlem görmeyen şirketler. Listeyi SPK seyrek yeniler; o günden sonraki başvurular aşağıda ayrıca yazılır."),
                        ("Ortanca bekleme", f"{_ay(H['bekleme'])} ay", "str", f"en uzunu {_ay(sira[0]['bekleme'])} ay", "str", "Başvuru gününden bugüne geçen süre, sıradakilerin ortasındaki") if sira else None,
                        ("Son gelen hisse", son["kod"], "str", f"{tr.day(son['ilk'])}, {H['ara']} gün önce", "str", "Borsada işlem görmeye başlayan son şirket", f"{son['kod']} DES") if son else None,
                        ("Fiyattan ilk işleme", f"{tr.fmt(H['sure'], 0)} gün", "str", f"son {H['sure_n']} arzın ortancası", "str", "Arz fiyatının KAP'ta açıklanmasından borsadaki ilk güne kadar geçen takvim günü") if H["sure_n"] >= 5 else None]))
    ay = H["ay"]
    kac = [sum(1 for x in sira if a <= x["bekleme"] / GUN < (DILIM[i + 1][0] if i + 1 < len(DILIM) else 1e9)) for i, (a, _) in enumerate(DILIM)]
    out.append(U.row(U.bars("Borsaya gelen yeni hisse, ay ay", [tr.month(a, True) for a, _ in ay], [{"name": "Yeni hisse", "v": [n for _, n in ay], "color": 1}], f="int", h=180),
                     U.bars("Sıradakiler ne kadar süredir bekliyor", [ad for _, ad in DILIM], [{"name": "Şirket", "v": kac, "color": 2}], f="int", h=180, labels=True) if sira else None, w=[3, 2]))
    if H["yolda"]:
        out.append(U.table("Fiyatı açıklanan, işlemi başlamayan", [U.col("ad", "Şirket"), U.col("d", "Fiyat açıklandı", "date"), U.col("sonuc", "Satış sonucu", "date", nm=True), U.col("gun", "Geçen gün", "int"), U.col("asama", "Durum")],
                           [{"ad": _ad(x["ad"]), "d": _belge(x, "onay"), "sonuc": _belge(x, "sonuc"), "gun": x["gecen"], "asama": A.ASAMA[x["asama"]]} for x in H["yolda"]], sort=["d", -1],
                           note=f"Olağan arzda ilk işlem iki hafta içinde gelir. {A.TAKILDI} günü geçen ve sonucu görünmeyen arz “takıldı” sayılır: ertelenmiş ya da geri çekilmiş olabilir."))
    if sira:
        out.append(U.table("SPK'da sıra bekleyenler", [U.col("ad", "Şirket"), U.col("bas", "Başvuru", "date"), U.col("ay", "Bekleme, ay", "n1"), U.col("asama", "Aşama"), U.col("belge", "Taslak izahname", "date", nm=True, tip="Şirketin SPK onayına sunduğu izahnamenin KAP'ta yayımlandığı gün. Çoğu şirket taslağı yalnız kendi sitesinde yayımlar")],
                           [{"ad": _ad(x["ad"]), "bas": x["bas"], "ay": x["bekleme"] / GUN, "asama": A.ASAMA[x["asama"]], "belge": _belge(x, "taslak")} for x in sira], sort=["bas", 1], limit=12,
                           note="Başvuru onay demek değildir; geri çekilenler SPK listeyi yenileyene kadar burada görünür."))
    y = A.duyuru(H["gun"])
    if y:
        out.append(U.items("Listeden sonra KAP'ta duyurulan başvurular", kap_items(y[:8])))
    g = [x for x in H["gelen"] if x.get("onay") or x.get("sonuc")]
    if g:
        out.append(U.table("Son bir yılın arzları, adım adım", [U.col("kod", "Kod", "sym"), U.col("ad", "Ad"), U.col("bas", "Başvuru", "date", nm=True, tip="Yalnız SPK'nın listesinde adı görülmüş şirketlerde bilinir; onaylanan şirket listeden çıkar"), U.col("onay", "Fiyat açıklandı", "date"), U.col("sonuc", "Satış sonucu", "date", nm=True),
                                                               U.col("ilk", "İlk işlem", "date"), U.col("sure", "Fiyattan ilk işleme, gün", "int"), U.col("top", "Başvurudan ilk işleme, ay", "int", nm=True)],
                           [{"kod": x["kod"], "ad": Ham(name(x["kod"])), "bas": x.get("bas"), "onay": _belge(x, "onay"), "sonuc": _belge(x, "sonuc"), "ilk": x["ilk"], "sure": x["sure"], "top": _ay(x["top"]) if x["top"] else None} for x in g], sort=["ilk", -1], limit=8,
                           cmd="{kod} DES"))
    return out

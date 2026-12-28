"""Halka arz hattı: SPK'ya başvuru → izahname → fiyat → satış → borsada ilk işlem.

Başvuranlar SPK'nın listesinden gelir; liste seyrek yenilenir, günü ekranda yazar. Sonraki aşamalar KAP'taki belgelerden okunur: aracı kurum belgeyi kendi adıyla yayımladığı
için şirket, bildirimin özetindeki adından bulunur. İlk işlem günü borsanın kendi dosyasındandır.
"""
from __future__ import annotations

import re
import statistics
from typing import Dict, List, Optional, Sequence, Tuple

from ..core import cache, cal, tr
from ..core.db import mdb

LISTE = "spk:arz"                       # {"gun": listenin tarihi, "v": [[ad, başvuru, ilk görüldüğü gün, son görüldüğü gün]]}
YIL = 365
ARSIV = 400                             # gün; bundan eski belge aranmaz
ONAY = 120                              # fiyatın açıklanmasıyla ilk işlem arasında bundan çok gün varsa belge bu arzın değildir
TAKILDI = 30                            # fiyat açıklandıktan sonra bu kadar gündür işlem başlamadıysa arz takılmış sayılır; olağanı iki haftadır
DURGUN = 45                             # bu kadar gündür yeni hisse gelmediyse durgun
KONU = {"İzahname (SPK Onayına Sunulan)": "taslak", "Fiyat Tespit Raporu": "onay", "Tasarruf Sahiplerine Satış Duyurusu": "onay", "Halka Arz Sonuçları": "sonuc"}
ASAMA = {"basvuru": "Başvurdu", "taslak": "Taslak izahname", "onay": "Fiyat açıklandı", "sonuc": "Satış bitti", "takildi": "Takıldı"}
_BOS = {"a", "s", "as", "anonim", "sirketi", "sirket", "sanayi", "sanayii", "san", "ticaret", "tic", "ve", "dis", "ic", "ltd", "sti", "nin", "nin", "in"}
_AD = re.compile(r"^\s*(.{3,120}?(?:\bA\.? ?Ş\.?|\bAnonim Şirketi))(?=\W|$)")
_BASVURU = re.compile(r"halka arz\S*\b.{0,60}basvuru|basvuru.{0,40}halka arz")
_DEGIL = re.compile(r"\bfon\w*\b|izni|izin |tamamlan|kira sertifika|tahvil|borclanma|bono|esas sozlesme")


def kelimeler(ad: str) -> List[str]:
    """Adın ayırt edici sözleri; hukuki ekler ve “sanayi ve ticaret” gibi herkeste olanlar atılır."""
    return [w for w in re.findall(r"[a-z0-9]+", tr.fold(ad)) if w not in _BOS]


def anahtar(ad: str) -> Tuple[str, ...]:
    """Aynı şirketi iki kaynakta tanımaya yeten ilk iki söz: “Türker Yenilenebilir” ile “Türker Vangölü” ayrı kalır."""
    return tuple(kelimeler(ad)[:2])


def birlestir(eski: Optional[dict], gun: Optional[int], v: Sequence[Tuple[str, int]], bugun: int) -> dict:
    """Listenin yeni hâli eskisine eklenir: listeden çıkan şirket silinmez, başvuru günü ilk işleme kadar geçen süre için gerekir."""
    var = {(x[0], x[1]): list(x) for x in (eski or {}).get("v", [])}
    for ad, d in v:
        x = var.setdefault((ad, d), [ad, d, bugun, bugun])
        x[3] = bugun
    return {"gun": gun or max(d for _, d in v), "okundu": bugun, "v": sorted(var.values(), key=lambda x: (x[1], x[0]))}


def _gun(a: int, b: int) -> int:
    return (tr.to_date(b) - tr.to_date(a)).days


def belgeler(d0: int) -> List[tuple]:
    """[(gün, bildirim, aşama, özet, başlık)] eskiden yeniye. Sonuçları özel durum açıklaması olarak duyuranlar da var."""
    out = []
    for d, idx, k, oz, bas in mdb.tuples(f"SELECT d,idx,subject,summary,title FROM kap WHERE d>=? AND (subject IN ({','.join('?' * len(KONU))}) OR (subject='Özel Durum Açıklaması' AND summary LIKE '%Halka Arz%Sonuç%')) ORDER BY ts,idx", d0, *KONU):
        out.append((d, idx, KONU.get(k, "sonuc"), oz or "", bas or ""))
    return out


def esle(sirket: Dict[Tuple[str, ...], dict], kod: Dict[str, dict], b: Sequence[tuple]) -> None:
    """Belgeleri şirketlere dağıtır; her aşamanın ilk belgesi alınır. Şirketin adı özette aranır; aracı olmayan yayımcının kendi adı da sayılır."""
    for d, idx, k, oz, bas in b:
        w = kelimeler(oz)
        x = next((sirket[q] for q in zip(w, w[1:]) if q in sirket), None) or next((kod[q] for q in w if q in kod), None)
        if x is None and "menkul" not in tr.fold(bas):
            x = sirket.get(anahtar(bas))
        if x is not None and (not x.get("ilk") or 0 <= _gun(d, x["ilk"]) <= (ARSIV if k == "taslak" else ONAY)):
            x.setdefault(k, (d, idx))


def hat(ilkler: Sequence[dict], bugun: int = 0) -> Optional[dict]:
    """ilkler: borsanın ilk işlem listesi (bist.ipos). Liste daha alınmadıysa None."""
    r = cache.read(LISTE)
    if not r:
        return None
    L, bugun = r[0], bugun or cal.today()
    d0 = tr.ymd(tr.to_date(bugun) - tr.dt.timedelta(days=ARSIV))
    gelen = sorted(({"ad": x["name"], "kod": x["code"], "ilk": x["d"]} for x in ilkler if x["raw"].endswith(".E") and x["d"]), key=lambda x: x["ilk"])
    S: Dict[Tuple[str, ...], dict] = {}
    for x in gelen:
        if x["ilk"] >= d0:
            S[anahtar(x["ad"])] = x
    for ad, d, _, son in L["v"]:
        k = anahtar(ad)
        x = S.setdefault(k, {"ad": ad})
        x["ad"], x["bas"], x["listede"] = ad, d, son >= L["okundu"]
    b = belgeler(d0)
    for d, idx, k, oz, bas in b:                       # ne listede ne borsada olan: onaylanmış ama işlem görmemiş arz
        m = _AD.match(oz) if k == "onay" and re.search("menkul|bankasi", tr.fold(bas)) else None
        if m and anahtar(m.group(1)) not in S and len(anahtar(m.group(1))) == 2:
            S[anahtar(m.group(1))] = {"ad": m.group(1).strip()}
    esle(S, {x["kod"].lower(): x for x in S.values() if x.get("kod")}, b)
    sira, yolda, gelen1 = [], [], []
    for x in S.values():
        if x.get("ilk"):
            if _gun(x["ilk"], bugun) <= YIL:
                gelen1.append(x)
        elif x.get("onay") or x.get("sonuc"):
            g = _gun((x.get("onay") or x["sonuc"])[0], bugun)
            x["asama"], x["gecen"] = "takildi" if g > TAKILDI else "sonuc" if x.get("sonuc") else "onay", g
            yolda.append(x)
        elif x.get("listede"):
            x["asama"] = "taslak" if x.get("taslak") else "basvuru"
            x["bekleme"] = _gun(x["bas"], bugun)
            sira.append(x)
    for x in gelen1:
        a = x.get("onay") or x.get("sonuc")
        x["sure"] = _gun(x["onay"][0], x["ilk"]) if x.get("onay") else None
        x["top"] = _gun(x["bas"], x["ilk"]) if x.get("bas") and a else None
    med = lambda v: statistics.median(v) if v else None
    son = gelen[-1] if gelen else None
    onceki = [x for x in gelen if son and 0 <= _gun(x["ilk"], son["ilk"]) < YIL]
    return {"gun": L["gun"], "bugun": bugun, "sira": sorted(sira, key=lambda x: x["bas"]), "yolda": sorted(yolda, key=lambda x: -(x.get("onay") or x["sonuc"])[0]), "gelen": sorted(gelen1, key=lambda x: -x["ilk"]),
            "bekleme": med([x["bekleme"] for x in sira]), "sure": med([x["sure"] for x in gelen1 if x["sure"] is not None]), "sure_n": sum(1 for x in gelen1 if x["sure"] is not None),
            "top": [x for x in gelen1 if x["top"]], "son": son, "ara": _gun(son["ilk"], bugun) if son else None, "hiz": len(onceki) / 12 if len(onceki) >= 6 else None, "ay": aylar(gelen, bugun)}


def aylar(gelen: Sequence[dict], bugun: int, n: int = 24) -> List[Tuple[int, int]]:
    """[(202611, o ay borsaya gelen hisse sayısı)], son n ay; arz olmayan ay sıfırdır."""
    y, m = bugun // 10000, bugun // 100 % 100
    ay = [(y * 12 + m - 1 - i) for i in range(n)][::-1]
    v: Dict[int, int] = {}
    for x in gelen:
        v[x["ilk"] // 100] = v.get(x["ilk"] // 100, 0) + 1
    return [(a // 12 * 100 + a % 12 + 1, v.get(a // 12 * 100 + a % 12 + 1, 0)) for a in ay]


def duyuru(gun: int) -> List[dict]:
    """Listenin gününden sonra KAP'ta duyurulan başvuruların bildirimleri. Bağlı ortaklığının başvurusunu borsadaki ana ortak duyurur."""
    out = []
    for r in mdb.rows("SELECT * FROM kap WHERE d>? AND subject='Özel Durum Açıklaması' AND fold LIKE '%halka arz%' AND fold LIKE '%basvuru%' ORDER BY ts DESC", gun):
        f = tr.fold(r["summary"] or "")
        if _BASVURU.search(f) and not _DEGIL.search(f):
            out.append(r)
    return out

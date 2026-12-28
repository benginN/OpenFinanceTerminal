"""Kaynak kütüğü: program hangi siteye gidiyor, sitenin koşulu ne diyor, bağlantısı bu pakette var mı, kullanıcı izin verdi mi.

Liste config/kaynaklar.csv'dedir; AYAR, ilk açılıştaki seçim, DURUM, README'deki liste ve NOTICE'taki atıflar oradan beslenir. Dışarı açılan tek kapı (http.fetch)
her istekten önce `izin` sorar. Satır değişince belgelerdeki listeleri yenilemek için: python3 -m bt.core.kaynak
"""
from __future__ import annotations

import datetime as dt
import functools
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

from . import errors, paths

YESIL, SARI, KIRMIZI = "yesil", "sari", "kirmizi"
# Yayımlanan pakette bağlantısı ayrı dosyada duranlar ne olsun: "yok" dosyası pakete girmez, "kapali" girer ama kullanıcı koşulu okuyup açana kadar istek atmaz.
# Tek seferlik değiştirmek için: python3 -m bt --paketle --acik kapali
YAYIN = "kapali"
METIN = 1                            # ilk açılıştaki metnin sürümü; metin değişirse artır, seçim yeniden sorulur
BEKLIYOR, ESKI = "bekliyor", "eski"  # onay ayarının tarih taşımayan iki değeri: yanıt bekleniyor · seçim ekranından önce de kullanan kişi, sorulmaz


class Kaynak(NamedTuple):
    kod: str
    ad: str
    ne: str
    adres: Tuple[str, ...]
    renk: str
    gelir: str                       # acik | kapali | ayri:<dosya>
    gun: int                         # koşulun son okunduğu gün
    kosul: str                       # koşul sayfası; bulunamadıysa boş
    ozet: str
    atif: str                        # NOTICE'a yazılan atıf; istenmiyorsa boş

    @property
    def dosya(self) -> str:
        """Bağlantısı ayrı dosyadaysa modülün adı"""
        return self.gelir.partition(":")[2]

    @property
    def acik(self) -> bool:
        """Yeni kurulumda açık mı gelir?"""
        return self.gelir == "acik"


@functools.lru_cache(maxsize=1)
def hepsi() -> Dict[str, Kaynak]:
    out = {}
    for x in (paths.CONFIG / "kaynaklar.csv").read_text(encoding="utf-8").splitlines():
        r = [q.strip() for q in x.split("|")]
        if x.startswith("#") or len(r) < 9:
            continue
        out[r[0]] = Kaynak(r[0], r[1], r[2], tuple(r[3].split()), r[4], r[5], int(r[6] or 0), r[7], r[8], r[9] if len(r) > 9 else "")
    return out


@functools.lru_cache(maxsize=None)
def _dosya_var(ad: str) -> bool:
    return (Path(__file__).resolve().parent.parent / "sources" / f"{ad}.py").is_file()


def var(kod: str, cikan: Iterable[str] = ()) -> bool:
    """Bağlantısı bu pakette var mı? Yalnız kütükte "ayri" yazan kaynağın dosyası bulunmayabilir. cikan: hazırlanan pakete girmeyecek dosyalar."""
    k = hepsi().get(kod)
    return not k or not k.dosya or k.dosya not in cikan and _dosya_var(k.dosya)


def cikanlar(yol: str) -> Tuple[str, ...]:
    """Yayımlanan pakete girmeyen bağlantı dosyaları. yol: "yok" ya da "kapali" (YAYIN)"""
    return () if yol == "kapali" else tuple(sorted({k.dosya for k in hepsi().values() if k.dosya}))


def _kodlar(src: str) -> List[str]:
    """"isy.quote" → ["isy"]; "haber" → bütün haber siteleri; kütükte olmayan → []"""
    v, g = hepsi(), src.split(".")[0]
    return [src] if src in v else [g] if g in v else [k for k in v if k.startswith(g + ".")]


def ad(src: str) -> str:
    ks = _kodlar(src)
    return hepsi()[ks[0]].ad if len(ks) == 1 else "Haber siteleri" if ks else src


def yok(src: str) -> bool:
    """Bu verinin bağlantısı bu pakette hiç yok mu?"""
    ks = _kodlar(src)
    return bool(ks) and not any(var(k) for k in ks)


def kapali(src: str) -> bool:
    """Kullanıcı kapattı ya da bu pakette yok: ona hiç gidilmez. Haber sitelerinin hepsi kapalıysa "haber" de kapalıdır."""
    from . import settings
    off, ks = set((settings.get("kapali") or "").split()), _kodlar(src)
    return all(k in off or not var(k) for k in ks) if ks else src.split(".")[0] in off


def engel(src: str) -> errors.Off:
    """Gidilmeyen kaynağın hatası: bağlantısı pakette yok ya da kapalı"""
    return (errors.Yok if yok(src) else errors.Off)(ad(src))


def sahibi(host: str) -> Optional[Kaynak]:
    """Adresin sahibi. Vikipedi'nin dil sürümleri gibi alt adlar da sayılır."""
    return next((k for k in hepsi().values() for a in k.adres if host == a or host.endswith("." + a)), None)


def izin(src: str, host: str) -> None:
    """Dışarı istek çıkmadan önce: seçim daha yapılmadıysa, kaynak kapalıysa ya da bağlantısı bu pakette yoksa istek hiç atılmaz."""
    if bekler():
        raise errors.Onaysiz()
    k = sahibi(host)
    kod = k.kod if k else src
    if kapali(kod) or kapali(src):
        raise engel(kod)


# --- seçim --------------------------------------------------------------------------------------------------------------------
def basla() -> None:
    """Program açılırken, işler başlamadan: hiç kaydı olmayan kullanıcıya kaynaklar sorulur ve yanıt gelene kadar dışarı istek çıkmaz. Kaydı olana sorulmaz."""
    from . import settings
    from .db import udb
    if settings.get("kaynak_onay"):
        return
    dolu = udb.val("SELECT 1 FROM kv WHERE k NOT LIKE 'ilk.%' LIMIT 1") or any(udb.val(f"SELECT 1 FROM {t} LIMIT 1") for t in ("tx", "pf", "watch", "notes", "alerts", "screens"))
    settings.set("kaynak_onay", ESKI if dolu else BEKLIYOR)


def bekler() -> bool:
    """İlk seçim daha yapılmadı"""
    from . import settings
    return settings.get("kaynak_onay") == BEKLIYOR


def sor() -> bool:
    """Seçim ekranı gösterilsin mi? Metni değiştiyse yeniden sorulur; o sırada eski seçim geçerlidir."""
    from . import settings
    v = settings.get("kaynak_onay")
    return v == BEKLIYOR or "/" in v and v.partition("/")[2] != str(METIN)


def onayla(kapat: List[str]) -> None:
    """Kullanıcının seçimi: kapalı kalacak kaynakların kodları. Günü ve metnin sürümü saklanır."""
    from . import settings
    settings.set("kapali", " ".join(k for k in hepsi() if k in set(kapat)))
    settings.set("kaynak_onay", f"{dt.date.today():%Y%m%d}/{METIN}")


def varsayilan() -> str:
    """Ayarın varsayılanı: yeni kurulumda koşulu kısıtlı kaynaklar kapalı gelir. Seçim ekranından önceki kullanıcıda hiçbir şey kendiliğinden kapanmaz."""
    from . import settings
    return "finra" if settings.get("kaynak_onay") in ("", ESKI) else " ".join(k.kod for k in hepsi().values() if not k.acik)


# --- belgeler -----------------------------------------------------------------------------------------------------------------
BASLIK = ("Kaynak", "Ne için", "Adres", "Koşulu")
EKSIK = "Yabancı hisselerin, dünya endekslerinin ve emtianın fiyatı ile Borsa İstanbul'un gün içi fiyatı için bu pakette hazır bağlantı yok: bunları ücretsiz gösteren sitelerin koşulu programla okumayı yasaklıyor. O ekranlar boş kalır ya da yalnız gün sonunu gösterir ve nedenini yazar."
BOLUM = ("Açık gelenler", "Kapalı gelenler", "Koşulu yasaklayanlar; kapalı gelir ve ayrı dosyada durur, istenirse pakete hiç konmaz")


def _cevir(dil_: str):
    if dil_ == "tr":
        return lambda s: s
    from .. import dil
    return dil.yukle(dil_).metin


def tablo(dil_: str, cikan: Iterable[str] = ()) -> str:
    """README'deki kaynak listesi (Markdown). Bağlantısı bu ağaçta olmayan kaynak yazılmaz: liste, programın gidebildiği adreslerin tamamıdır."""
    t, ks, out = _cevir(dil_), [k for k in hepsi().values() if var(k.kod, cikan)], []
    for b, xs in zip(BOLUM, ([k for k in ks if k.acik], [k for k in ks if k.gelir == "kapali"], [k for k in ks if k.dosya])):
        if xs:
            out += ["**" + t(b) + "**", "", "| " + " | ".join(t(x) for x in BASLIK) + " |", "| --- | --- | --- | --- |"]
            out += [f"| {t(k.ad)} | {t(k.ne)} | {' '.join(f'`{a}`' for a in k.adres)} | {t(k.ozet)}{f' [↗]({k.kosul})' if k.kosul else ''} |" for k in xs] + [""]
    if not any(k.dosya for k in ks):
        out.append(t(EKSIK))
    return "\n".join(out).strip()


def atiflar(cikan: Iterable[str] = ()) -> str:
    """NOTICE'taki zorunlu atıflar: yalnız bağlantısı bu ağaçta olan kaynaklar."""
    import textwrap
    return "\n".join(textwrap.fill(k.atif, 78, subsequent_indent="  ", break_long_words=False, break_on_hyphens=False) for k in hepsi().values() if k.atif and var(k.kod, cikan))


BELGE = {"README.md": lambda c: tablo("en", c), "README.tr.md": lambda c: tablo("tr", c), "NOTICE": atiflar}
_ARA = {"": re.compile(r"(?s)(<!-- kaynaklar[^\n]*-->\n)(.*?)(<!-- /kaynaklar -->)"), "NOTICE": re.compile(r"(?s)(DATA SOURCES: REQUIRED CREDITS\n)(.*?)(All product and company names)")}


def belge(ad_: str, s: str, cikan: Iterable[str] = ()) -> str:
    """Belgenin, iki işaret arasındaki listesi yenilenmiş hâli"""
    ic = BELGE[ad_](cikan)
    return _ARA.get(ad_, _ARA[""]).sub(lambda m: f"{m[1]}\n{ic}\n\n{m[3]}", s)


def main() -> int:
    n = 0
    for ad_ in BELGE:
        p = paths.ROOT / ad_
        a = p.read_text(encoding="utf-8")
        b = belge(ad_, a)
        if a != b:
            p.write_text(b, encoding="utf-8")
            n += 1
            print(f"{ad_} yenilendi")
    print(f"{len(hepsi())} kaynak, {n} belge değişti")
    return 0


if __name__ == "__main__":
    sys.exit(main())

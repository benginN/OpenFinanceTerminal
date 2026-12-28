"""Bu temettü güvende mi? Kâr, serbest nakit, ödeme geçmişi ve verimin kendi geçmişindeki yeri birkaç cümleye indirilir.

Sınırlar uygulamada yaygın olanlardır: ödenen, kazanılanın %75'ini geçince pay dar, %100'ünü geçince karşılıksız sayılır. Hüküm geçmiş rakamlara dayanır,
yönetimin yarın ne yapacağını bilmez; ekranda da böyle yazar."""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core import tr

DAR, YOK = 75.0, 100.0          # ödenen ÷ kazanılan, %
DUSUS = 0.95                    # yıllık toplam bir öncekinin bu katının altına inerse kesinti sayılır


class Odeme(NamedTuple):
    """Bir mali yılda ödenen ve karşılığı."""
    yil: str
    toplam: Optional[float]                 # ödenen toplam temettü
    kar: Optional[float]                    # karşılaştırılan net kâr
    nakit: Optional[float]                  # serbest nakit; bankada ve sigortada None
    gyo: bool = False                       # gayrimenkul ortaklığı: nakit, işletme nakdidir ve kâra bakılmaz


def pay(odenen: Optional[float], kazanilan: Optional[float]) -> Optional[int]:
    """0 rahat, 1 dar, 2 karşılıksız; bilinmiyorsa None"""
    if not odenen or kazanilan is None:
        return None
    if kazanilan <= 0:
        return 2
    o = 100 * odenen / kazanilan
    return 0 if o <= DAR else 1 if o <= YOK else 2


def kesinti(yillar: Dict[int, float], son: int, n: int = 10, sayi: Optional[Dict[int, int]] = None) -> Tuple[int, int]:
    """(kesilen yıl, bakılan yıl): son `n` tam yılda yıllık toplamın bir önceki yıla göre düştüğü yıllar. `son` bitmiş son yıldır.
    sayi: yıl → ödeme sayısı. Ödeme günü yıl sınırını aşınca bir yıla fazla, ötekine eksik ödeme düşer; ödeme sayısı değişen yılda ödeme başına tutara bakılır."""
    kes = bak = 0
    for y in range(son - n + 1, son + 1):
        a, b = yillar.get(y - 1), yillar.get(y, 0.0)
        if not a:
            continue
        bak += 1
        if sayi and b and sayi.get(y) and sayi.get(y - 1) and sayi[y] != sayi[y - 1]:
            a, b = a / sayi[y - 1], b / sayi[y]
        kes += b < a * DUSUS
    return kes, bak


def hukum(o: Optional[Odeme], seri: int, kes: Tuple[int, int], yer: Optional[float], para: str = "") -> List[str]:
    """Ekranın cümleleri; ilki hüküm. Söylenecek bir şey yoksa boş liste."""
    k = None if not o or o.gyo else pay(o.toplam, o.kar)
    f = None if not o else pay(o.toplam, o.nakit)
    out: List[str] = []
    if o and (k is not None or f is not None):
        ne = "işletme nakdi" if o.gyo else "serbest nakit"
        if k is None or f is None:
            t, ad = (f, ne) if k is None else (k, "kâr")
            out.append([f"Karşılığı var: temettüyü {ad} rahat karşılıyor.", f"Karşılığı var ama pay dar: {ad} ancak yetiyor.", f"Karşılığı yok: ödenen, yılın kazandırdığından çok ({ad})."][t or 0])
        elif max(k, f) == 0:
            out.append("Karşılığı var: temettüyü hem kâr hem serbest nakit rahat karşılıyor.")
        elif min(k, f) == 2:
            out.append("Karşılığı yok: ödenen, hem kârdan hem serbest nakitten çok.")
        elif f == 2:
            out.append("Kâr yetiyor, nakit yetmiyor: ödenen, kasaya giren serbest nakitten çok.")
        elif k == 2:
            out.append("Nakit yetiyor, kâr yetmiyor: ödenen, yılın kârından çok.")
        elif k == f:
            out.append("Karşılığı var ama pay dar: kazanılanın çoğu dağıtılıyor.")
        else:
            out.append("Karşılığı var ama kârda pay dar." if k else "Karşılığı var ama nakitte pay dar.")
        if k is not None and o.kar is not None:
            out.append(f"{o.yil} yılı zararla kapandı; temettü o yılın kazancından ödenmedi." if o.kar <= 0 else f"{o.yil} kârının %{tr.suf(tr.fmt(100 * (o.toplam or 0) / o.kar, 0))} temettüye gitti.")
        if f is not None and o.nakit is not None:
            b = f" {para}" if para else ""
            if o.gyo:
                out.append(f"Gayrimenkul ortaklığında kâr, bina amortismanı yüzünden küçük görünür; bu yüzden işletme nakdine bakıldı: {tr.big(o.nakit)}{b} girdi, {tr.big(o.toplam)}{b} ödendi.")
            else:
                out.append(f"Aynı yılın serbest nakdi {tr.big(o.nakit)}{b}, ödenen temettü {tr.big(o.toplam)}{b}.")
                if f == 2 and k == 0:
                    out.append("Tek yıl yanıltabilir: büyük bir yatırım ya da otomotivde olduğu gibi müşteriye açılan kredi, o yılın nakdini küçültür.")
    n, bak = kes
    if seri >= 2 and bak >= 3:
        out.append(f"{seri} yıldır üst üste ödüyor; " + (f"son {bak} yılda hiç düşürmedi." if not n else f"son {bak} yılın {n} tanesinde düşürdü."))
    elif bak >= 3 and seri < 2:
        out.append(f"Düzenli ödemiyor: son {bak} yılın {n} tanesinde düşürdü ya da hiç ödemedi.")
    if yer is not None and yer >= 90 and out:
        out.append("Verim kendi 10 yılının en yüksek onda birinde. Bu çoğu zaman fiyatın düştüğünü gösterir: piyasa temettünün kesileceğinden kuşkulanıyor olabilir.")
    return out

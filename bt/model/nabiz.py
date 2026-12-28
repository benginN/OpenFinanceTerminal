"""Şirketlerin KAP'ta her ay kendi bildirdiği sayılar: yolcu, prim, satılan ürün. Bilanço üç ayda bir gelir; bunlar aradaki ayları gösterir.

Ayrıştırıcı şirkete değil biçime göredir. Dört biçim var:
  tablo   satırında önceki yıl, bu yıl ve yıllık değişim olan çizelge (KAP eki). Sağlaması kendindedir: üç sayı birbirini tutmuyorsa satır alınmaz.
  birikim yılbaşından bu yana toplamı ve yıllık artışı söyleyen cümle (sigorta primi). Ayın kendisi iki bildirimin farkından bulunur.
  cift    aynı cümlede bu yılın ve geçen yılın sayısı.
  tek     yalnız bu ayın sayısı; geçen yılınki kendi arşivimizden gelir.
"""
from __future__ import annotations

import re
import time
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..core.db import mdb
from ..core.errors import UserError
from . import fin, series

OKUNDU = "-"                     # okunan her bildirim bu ölçüyle iz bırakır (v: bulunan sayı); yeniden istenmez


class Olcu(NamedTuple):
    k: str
    ad: str                      # başlıkta: Yolcu
    soz: str                     # cümlede: yolcu sayısı
    birim: str                   # kişi | TL | adet | % | …
    bicim: str                   # tablo | birikim | cift | tek
    bul: str = ""                # KALIP'tan gelir
    kat: float = 1.0             # kaynağın birimi: milyon, bin


# Bildirimin konusu ve her ölçünün satırı ya da cümlesi. Metin sadeleştirilip (küçük harf, i ve ı bir) öyle aranır; tabloda “>” önce başlık, sonra onun altındaki satır demektir.
KALIP: Dict[str, Tuple[str, Dict[str, str]]] = {
    "THYAO": ("trafik sonuc", {"yolcu": "^yolcu sayisi", "dis": "^yurt disi$>^yolcu sayisi", "koltuk": "^arz ?edilen koltuk", "doluluk": "^yolcu doluluk", "kargo": "^kargo"}),
    "PGSUS": ("trafik veri", {"yolcu": "^misafir sayisi", "koltuk": "^ask", "doluluk": "^doluluk orani"}),
    "TAVHL": ("yatirimci bulteni", {"yolcu": "^tav toplam", "dis": "^tav toplam>^dis hat"}),
    "GLYHO": ("yolcu istatistik", {"yolcu": r"toplam yolcu hareketleri ([\d.]+)"}),
    "TURSG": ("prim uretim", {}),
    "ANSGR": ("prim uretim", {}),
    "AKGRT": ("brut yazilan prim|prim uretim", {"prim": "^genel toplam"}),
    "RAYSG": ("prim uretim|yazilan prim", {}),
    "AGESA": ("prim uretim", {}),
    "ANHYT": ("prim uretim", {}),
    "EBEBK": ("operasyonel veri|ziyaretci sayisi|satis adet", {"adet": "satilan toplam urun adedi", "ziyaret": "magazalarini ziyaret eden", "web": "internet sitesi ziyaret sayisi"}),
    "KZBGY": ("satis bilgi", {"satis": r"toplam bedeli ([\d.]+) ?tl", "adet": r"toplam ([\d.]+) adet"}),
}
_YOLCU, _PRIM = Olcu("yolcu", "Yolcu", "yolcu sayısı", "kişi", "tablo"), Olcu("prim", "Prim", "prim üretimi", "TL", "birikim")
_OLCU: Dict[str, Tuple[Olcu, ...]] = {
    "THYAO": (_YOLCU._replace(kat=1e6), Olcu("dis", "Dış hat yolcusu", "dış hat yolcusu", "kişi", "tablo", kat=1e6), Olcu("koltuk", "Koltuk kapasitesi", "koltuk kapasitesi", "km", "tablo", kat=1e9),
              Olcu("doluluk", "Doluluk", "doluluk oranı", "%", "tablo"), Olcu("kargo", "Kargo", "taşınan kargo", "ton", "tablo", kat=1e3)),
    "PGSUS": (_YOLCU._replace(kat=1e6), Olcu("koltuk", "Koltuk kapasitesi", "koltuk kapasitesi", "km", "tablo", kat=1e6), Olcu("doluluk", "Doluluk", "doluluk oranı", "%", "tablo")),
    "TAVHL": (_YOLCU, Olcu("dis", "Dış hat yolcusu", "dış hat yolcusu", "kişi", "tablo")),
    "GLYHO": (Olcu("yolcu", "Kruvaziyer yolcusu", "kruvaziyer yolcusu", "kişi", "tek"),),
    "TURSG": (_PRIM,), "ANSGR": (_PRIM,), "AKGRT": (_PRIM._replace(bicim="tablo", kat=1e3),), "RAYSG": (_PRIM,), "AGESA": (_PRIM,), "ANHYT": (_PRIM,),
    "EBEBK": (Olcu("adet", "Satılan ürün", "satılan ürün sayısı", "adet", "cift"), Olcu("ziyaret", "Mağaza ziyaretçisi", "mağaza ziyaretçisi", "kişi", "cift"), Olcu("web", "Site ziyareti", "site ziyareti", "adet", "cift")),
    "KZBGY": (Olcu("satis", "Devre mülk satışı", "devre mülk satışı", "TL", "tek"), Olcu("adet", "Satılan devre mülk", "satılan devre mülk", "adet", "tek")),
}
SIRKET: Dict[str, Tuple[str, Tuple[Olcu, ...]]] = {c: (KALIP[c][0], tuple(o._replace(bul=KALIP[c][1].get(o.k, "")) for o in v)) for c, v in _OLCU.items()}
ANA = {c: v[1][0].k for c, v in SIRKET.items()}                  # çeyrek satışıyla yan yana konan ölçü
_AYLAR = [tr.fold(a) for a in tr.AYLAR]
_AY = "|".join(_AYLAR)


class Deger(NamedTuple):
    """Bir ölçünün bir aydaki sayıları; bilinmeyen None. v ay, v0 geçen yılın aynı ayı, g bildirilen yıllık değişim; t, t0, tg yılbaşından bu yana toplamda aynıları."""
    v: Optional[float] = None
    v0: Optional[float] = None
    g: Optional[float] = None
    t: Optional[float] = None
    t0: Optional[float] = None
    tg: Optional[float] = None


# --- ay ------------------------------------------------------------------------------------------------------
def ay_bul(metin: str, d: int) -> Optional[int]:
    """Bildirimin anlattığı ay. Metinde adı geçen aylardan bildirim gününden önceki üç ay içinde kalanların en yenisi; ay daha bitmeden bildirilmez."""
    f = tr.fold(metin)
    v = [(int(y), _AYLAR.index(a) + 1) for a, y in re.findall(rf"\b({_AY})\w*\s+(20\d\d)\b", f)]
    v += [(int(y), _AYLAR.index(a) + 1) for y, a in re.findall(rf"\b(20\d\d)\s+(?:yili\s+)?(?:ocak\s*-\s*)?({_AY})\b", f)]
    v += [(int(y), int(m)) for m, y in re.findall(r"\b(?:\d{1,2}[./])?(\d{1,2})[./](20\d\d)\b", f) if 1 <= int(m) <= 12]
    v += [(int(y), int(m)) for y, m in re.findall(r"\b(20\d\d) yili (\d{1,2}) aylik", f) if 1 <= int(m) <= 12]
    n = d // 10000 * 12 + d // 100 % 100
    v = [y * 100 + m for y, m in v if 1 <= n - (y * 12 + m) <= 3]
    return max(v) if v else None


# --- sayı ----------------------------------------------------------------------------------------------------
_SAYI = re.compile(r"^\(?([-−–+]?)(%?)([-−–+]?)(\d[\d.,]*)(%?)(pt|puan|p)?\)?$")
_TR, _EN = re.compile(r"^\d{1,3}(\.\d{3})+(,\d+)?$|^\d+(,\d+)?$"), re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$|^\d+(\.\d+)?$")


class _Say(NamedTuple):
    v: float
    tur: str                     # "" sayı | "%" yüzde | "p" yüzde puan
    pay: float                   # yuvarlama payı: son basamağın yarısı


def _bol(hucre: str) -> List[str]:
    """Birleşik yazılmış sayılar ayrılır (“106.002.863 108.144.554”), birimi ayrı duran birleştirilir (“1,3 pt”)."""
    p = re.sub(r"(\d) (pt|puan|p)\b", r"\1\2", re.sub(r"([-−–+%]) +(?=[\d%])", r"\1", hucre.strip())).split()
    return p if p and all(_SAYI.match(x) for x in p) else [hucre.strip()]


def _stil(satir: Sequence[Sequence[str]]) -> re.Pattern:
    """Belgenin sayı yazımı: 1.234,5 mi 1,234.5 mi? Hangisine uymayan daha azsa."""
    v = [m.group(4) for r in satir for x in r for m in [_SAYI.match(x)] if m]
    return _TR if sum(not _TR.match(x) for x in v) <= sum(not _EN.match(x) for x in v) else _EN


def _oku(x: str, stil: re.Pattern) -> Optional[_Say]:
    m = _SAYI.match(x)
    if not m or not stil.match(m.group(4)):
        return None
    s = m.group(4).replace(".", "").replace(",", ".") if stil is _TR else m.group(4).replace(",", "")
    eksi = (m.group(1) or m.group(3)) in ("-", "−", "–") and (m.group(1) or m.group(3)) != "" or x.startswith("(")
    return _Say(float(s) * (-1 if eksi else 1), "p" if m.group(6) else "%" if m.group(2) or m.group(5) else "", 0.5 * 10 ** -(len(s.partition(".")[2])))


def _tutar(a: _Say, b: _Say, p: _Say) -> bool:
    """a'dan b'ye değişim, yazılan p'yi yuvarlama payları içinde tutuyor mu?"""
    if p.tur == "p":
        return abs(b.v - a.v - p.v) <= a.pay + b.pay + p.pay + 1e-9
    if a.v - a.pay <= 0:
        return False
    lo, hi = ((b.v - b.pay) / (a.v + a.pay) - 1) * 100, ((b.v + b.pay) / (a.v - a.pay) - 1) * 100
    return lo - p.pay - 1e-9 <= p.v <= hi + p.pay + 1e-9


def _ucluler(v: Sequence[_Say]) -> List[Tuple[_Say, _Say, _Say, int]]:
    """Satırdaki (sayı, sayı, değişim) üçlüleri; son: +1 önce geçen yıl yazılmış, −1 önce bu yıl, 0 ikisi de olur."""
    out, i = [], 0
    while i + 2 < len(v):
        a, b, p = v[i:i + 3]
        if p.tur and a.tur == b.tur and a.tur != "p" and (p.tur == "p" or not a.tur):
            x, y = _tutar(a, b, p), _tutar(b, a, p)
            if x or y:
                out.append((a, b, p, 1 if x and not y else -1 if y and not x else 0))
                i += 3
                continue
        i += 1
    return out


# --- biçimler ------------------------------------------------------------------------------------------------
def tablo(satir: Sequence[Sequence[str]], olcu: Sequence[Olcu], ay: int) -> Dict[str, Deger]:
    """Çizelgeden ölçüler. Satırda iki üçlü varsa ilki ay, ikincisi yılbaşından bu yana; tek üçlü varsa üstteki başlık söyler (“OCAK - KASIM 2026”).
    Bu yılın sütunu önde mi arkada mı, satırların çoğunun sağlamasından anlaşılır; başlığa güvenilmez."""
    R = [[y for x in r for y in _bol(x)] for r in satir]
    stil = _stil(R)
    y, ad = str(ay // 100), _AYLAR[ay % 100 - 1]
    birikimli = False
    S: List[Tuple[str, bool, list]] = []
    for r in R:
        say = [_oku(x, stil) for x in r]
        et = tr.fold(" ".join(x for x, q in zip(r, say) if q is None)).strip()
        f = tr.fold(" ".join(r))
        if re.search(rf"\b{ad} {y}\b", f) and len(r) <= 3:
            birikimli = bool(re.search(rf"\bocak ?[-–] ?{ad}\b", f)) and ad != "ocak"
        S.append((et, birikimli, _ucluler([q for q in say if q])))
    yon = sum(u[3] for _, _, us in S for u in us)
    out: Dict[str, Deger] = {}
    for o in olcu:
        if o.bicim != "tablo":
            continue
        ust, _, alt = o.bul.rpartition(">")
        acik, bul = not ust, {}
        for et, top, us in S:
            if ust and re.search(ust, et):
                acik = True
                if us:
                    continue
            elif acik and us and re.search(alt, et):
                for n, u in enumerate(us[:2]):
                    k = "t" if (n == 1 or (len(us) == 1 and top)) else "v"
                    if k not in bul:
                        a, b = (u[0], u[1]) if yon >= 0 else (u[1], u[0])
                        bul[k] = (b.v * o.kat, a.v * o.kat, u[2].v)
                acik = not ust
                if "v" in bul and "t" in bul:
                    break
        if bul:
            out[o.k] = Deger(*(bul.get("v") or (None,) * 3), *(bul.get("t") or (None,) * 3))
    return out


_TL = re.compile(r"(\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?)[.,\-]*\s*(?:tl|try)\b")
_ONCE = re.compile(r"(?:gecen|onceki) yil\w*\s+ayni donem\w*\s*:?\s*(\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?)")
_ORAN = re.compile(r"%\s*(\d+(?:[.,]\d+)?)\s*(?:oran\w*|duzey\w*)?\s*(artis|artarak|artti|azalis|azalarak|azaldi|dusus|gerile|kucul)")


def _num(s: str) -> float:
    return float(s.replace(".", "").replace(",", "."))


def birikim(metin: str) -> Optional[Deger]:
    """“01.01.2026 - 30.11.2026 dönemi brüt prim üretimi 163.711.485.341 TL … %27 artış (geçen yıl aynı dönem 129.240.066.949 TL)”. Dallar ayrı yazıldıysa toplam en büyüğüdür.
    Geçen yılın sayısı da yazılıysa üçü birbirini tutmalıdır; tutmuyorsa okunmamış sayılır."""
    f = " ".join(tr.fold(metin).split())
    o = _ONCE.search(f)
    t0 = _num(o.group(1)) if o else None
    v = [_num(x.group(1)) for x in _TL.finditer(f) if not o or x.start() != o.start(1)]
    if not v:
        return None
    m, t = _ORAN.search(f), max(v)
    tg = float(m.group(1).replace(",", ".")) * (1 if m.group(2).startswith("art") else -1) if m else None
    if t0 and tg is not None and abs((t / t0 - 1) * 100 - tg) > (0.06 if "," in m.group(1) or "." in m.group(1) else 0.51):
        return None
    return Deger(t=t, t0=t0, tg=tg)


def cift(metin: str, bul: str) -> Optional[Deger]:
    """Cümlede iki büyük sayı: ilki bu yılın, ikincisi geçen yılın. “11 aylık dönemde” diyen cümle yılbaşından bu yana toplamdır."""
    ay = top = None
    for s in re.split(r"\n+|(?<=[a-z])\.\s", tr.fold(metin)):
        if re.search(bul, s):
            v = [_num(x) for x in re.findall(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+(?![\d.,]*\d)", s)]
            if len(v) == 2 and v[1] and 0.2 < v[0] / v[1] < 5:
                if re.search(r"\b\d{1,2} aylik", s):
                    top = top or v
                else:
                    ay = ay or v
    return Deger(*(ay or (None, None)), None, *(top or (None, None)), None) if ay or top else None


def tek(metin: str, bul: str) -> Optional[Deger]:
    m = re.search(bul, " ".join(tr.fold(metin).split()))
    return Deger(v=_num(m.group(1).rstrip("."))) if m else None


def coz(code: str, metin: str, satir: Sequence[Sequence[str]], d: int) -> Tuple[Optional[int], Dict[str, Deger]]:
    """(ay, {ölçü: sayıları}). metin: bildirimin özeti ve gövdesi; satir: gövdedeki tablolar ve ekin satırları; d: bildirim günü."""
    ay, olcu = ay_bul(metin, d), SIRKET[code][1]
    if not ay:
        return None, {}
    out = tablo(satir, olcu, ay) if satir else {}
    for o in olcu:
        x = birikim(metin) if o.bicim == "birikim" else cift(metin, o.bul) if o.bicim == "cift" else tek(metin, o.bul) if o.bicim == "tek" else None
        if x:
            out[o.k] = x._replace(**{q: getattr(x, q) * o.kat for q in ("v", "v0", "t", "t0") if getattr(x, q) is not None}) if o.kat != 1 else x
    if ay % 100 == 1:                              # ocakta yılbaşından bu yana toplam ayın kendisidir
        out = {k: x if x.t is not None and x.v is not None else Deger(x.v, x.v0, x.g, x.v, x.v0, x.g) if x.v is not None else Deger(x.t, x.t0, x.tg, x.t, x.t0, x.tg) for k, x in out.items()}
    return ay, out


_YABANCI = re.compile(r"bulletin|traffic|english|gross|premiums?\b|_eng?\b|january|february|march|april|\bmay\b|june|july|august|september|october|november|december", re.I)


def ekler(files: Sequence[dict]) -> List[dict]:
    """Bildirimin PDF ekleri, Türkçe olan önde: aynı raporun İngilizcesi de ekleniyor ve sırası değişebiliyor."""
    return sorted((x for x in files if x["ext"] == "pdf"), key=lambda x: bool(_YABANCI.search(x["name"])))


def sakla(code: str, idx: int, ay: Optional[int], x: Dict[str, Deger]) -> None:
    """Aynı ayın düzeltmesi eskisinin yerine geçer; sırası ne olursa olsun yeni bildirim kazanır."""
    v = [(code, k, ay, *q, idx) for k, q in x.items() if ay] + [(code, OKUNDU, idx, *Deger(v=len(x) if ay else 0), idx)]
    mdb.many("""INSERT INTO nabiz(code,k,ay,v,v0,g,t,t0,tg,idx) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(code,k,ay) DO UPDATE SET
             v=excluded.v, v0=excluded.v0, g=excluded.g, t=excluded.t, t0=excluded.t0, tg=excluded.tg, idx=excluded.idx WHERE excluded.idx>=nabiz.idx""", v)


def bekleyen(d0: int) -> List[Tuple[int, int, str]]:
    """Daha okunmamış aylık bildirimler, yeniden eskiye: [(gün, bildirim, şirket)]"""
    var, out = set(mdb.col("SELECT idx FROM nabiz WHERE k=?", OKUNDU)), []
    for code, (desen, _) in SIRKET.items():
        for d, idx, s in mdb.tuples("SELECT k.d,k.idx,COALESCE(k.summary,'')||' '||COALESCE(k.subject,'') FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code=? AND k.d>=?", code, d0):
            if idx not in var and re.search(desen, tr.fold(s)):
                out.append((d, idx, code))
    return sorted(out, reverse=True)


# --- hesap ---------------------------------------------------------------------------------------------------
class Ay(NamedTuple):
    ay: int
    v: Optional[float]           # ayın sayısı
    v0: Optional[float]          # geçen yılın aynı ayı
    g: Optional[float]           # yıllık değişim: %; ölçü zaten yüzdeyse puan
    pay: float                   # g'nin belirsizliği, puan
    idx: int


def _once(ay: int, n: int = 1) -> int:
    x = ay // 100 * 12 + ay % 100 - 1 - n
    return x // 12 * 100 + x % 12 + 1


def _ince(x: float) -> float:
    """Yuvarlanmış yazılmış sayının göreli payı: 7.200.000 (7,2 milyon) → 0,007; 7.206.012 → 0,00000007."""
    s = f"{abs(x):.2f}".replace(".", "").rstrip("0")
    return 0.5 / int(s) if s else 0.0


def _oran(v: float, v0: float, g: Optional[float], e0: float = 0.0) -> Tuple[Optional[float], float]:
    """Yıllık değişim ve belirsizliği. Şirketin yazdığı yüzde, yuvarlanmış iki sayının oranından inceyse o alınır: 7,4 → 7,2 milyon −%2,7 görünür, gerçeği −%3,1."""
    if v0 <= 0:
        return g, 0.05
    r = (v / v0 - 1) * 100
    pr = 100 * v / v0 * (_ince(v) + max(_ince(v0), e0))
    pg = 1e9 if g is None else 0.05 if abs(g - round(g)) > 1e-9 else 0.5
    return (g, pg) if pg < pr else (r, pr)


def seri(code: str, k: str) -> List[Ay]:
    """Ölçünün ayları, eskiden yeniye. Yalnız yılbaşından bu yana toplamı bildirilen ölçüde ay, art arda iki toplamın farkıdır."""
    R = {r[0]: r[1:] for r in mdb.tuples("SELECT ay,v,v0,g,t,t0,tg,idx FROM nabiz WHERE code=? AND k=? ORDER BY ay", code, k)}
    puan = any(o.k == k and o.birim == "%" for o in SIRKET[code][1])

    def onceki_yil(ay: int) -> Tuple[Optional[float], float]:
        """Geçen yılın aynı döneminde yılbaşından bu yana toplam ve göreli payı: bildirilen, arşivdeki, yoksa yazılan yüzdeden geri hesaplanan."""
        v, v0, g, t, t0, tg, _ = R[ay]
        if t0 is not None:
            return t0, _ince(t0)
        if ay - 100 in R and R[ay - 100][3] is not None:
            return R[ay - 100][3], _ince(R[ay - 100][3])
        return (t / (1 + tg / 100), (0.0005 if abs(tg - round(tg)) > 1e-9 else 0.005) / (1 + tg / 100)) if t and tg is not None else (None, 0.0)
    ayin: Dict[int, float] = {}
    out = []
    for ay, (v, v0, g, t, t0, tg, idx) in R.items():
        e0, p = 0.0, _once(ay)
        if v is None and t is not None:
            v = t if ay % 100 == 1 else t - R[p][3] if p in R and R[p][3] is not None else None
        if v is not None:
            ayin[ay] = v
        if v0 is None:
            v0 = ayin.get(ay - 100)
        if v0 is None and t is not None and v is not None:
            a, ea = onceki_yil(ay)
            b, eb = (0.0, 0.0) if ay % 100 == 1 else onceki_yil(p)
            if a is not None and b is not None and a > b:
                v0 = a - b
                e0 = (a * ea + b * eb) / v0
        if v is None:
            continue
        x, pay = (g if g is not None else v - v0 if v0 is not None else None, 0.05) if puan else _oran(v, v0, g, e0) if v0 is not None else (g, 0.5)
        out.append(Ay(ay, v, v0, x, pay, idx))
    return out


KESIN = 2.0                      # puan; belirsizliği bundan büyük değişim yazılmaz


def donem(s: Sequence[Ay], aylar: Sequence[int]) -> Optional[dict]:
    """Verilen ayların toplamı ve yıllık değişimi; ayların hepsi gerekli. Ayların kendi değişimi geçen yılın payıyla ağırlıklanır: yuvarlanmış sayıları toplamaktan daha incedir."""
    m = {x.ay: x for x in s}
    if not aylar or any(a not in m for a in aylar):
        return None
    v = [m[a] for a in aylar]
    top = sum(x.v for x in v)
    if any(x.v0 is None or x.g is None for x in v) or sum(x.v0 for x in v) <= 0:
        return {"v": top, "v0": None, "g": None, "n": len(v)}
    t0 = sum(x.v0 for x in v)
    g, pay = sum(x.v0 * x.g for x in v) / t0, sum(x.v0 * x.pay for x in v) / t0
    return {"v": top, "v0": t0, "g": g if pay <= KESIN else None, "n": len(v)}


def ceyrek_aylari(p: int, son: int = 999999) -> List[int]:
    """202612 → [202610, 202611, 202612]; son'dan sonraki aylar girmez."""
    return [a for a in (p - 2, p - 1, p) if a <= son]


def ceyrek(ay: int) -> int:
    """Ayın içinde bulunduğu çeyreğin son ayı."""
    return ay // 100 * 100 + (ay % 100 + 2) // 3 * 3


_tufe: Dict[int, Tuple[float, Optional[float]]] = {}      # ay → (okunduğu an, endeks); tek ekran aynı ayı binlerce kez sorar, on dakika yeniden okunmaz


def _fiyat(ay: int) -> Optional[float]:
    x = _tufe.get(ay)
    if not x or time.monotonic() - x[0] > 600:
        x = _tufe[ay] = (time.monotonic(), series.cpi_at(ay))
    return x[1]


def enflasyon(aylar: Sequence[int]) -> Optional[float]:
    """Bu ayların ortalama fiyat düzeyi geçen yılın aynı aylarına göre, %."""
    a, b = [_fiyat(x) for x in aylar], [_fiyat(x - 100) for x in aylar]
    return (sum(a) / sum(b) - 1) * 100 if a and all(a) and all(b) else None


def gercek(g: Optional[float], aylar: Sequence[int]) -> Optional[float]:
    e = enflasyon(aylar) if g is not None else None
    return ((1 + g / 100) / (1 + e / 100) - 1) * 100 if e is not None else None


def satis(code: str, p: int) -> Optional[dict]:
    """Çeyreğin satışı (sigortada kazanılmış primi): TL ve yıllık değişimi, bildirildiği gibi ve enflasyondan arındırılmış. Tablo gelmediyse None."""
    try:
        f = fin.load(code, 8, fetch=False)
    except UserError:
        return None
    k = "prem" if f.grp == "UFRS_K" else "rev"
    v = f.get(k, p, "q", "tl") if p in f.periods else None
    return {"v": v, "tl": f.growth(k, p, "q", "tl"), "reel": f.growth(k, p, "q", "reel")} if v else None


def ozet(code: str, k: str = "") -> Optional[dict]:
    """Ölçünün son ayı, çeyrek şimdiye dek, geçen çeyrek ve yılbaşından bu yana; hiç veri yoksa None."""
    o = next(x for x in SIRKET[code][1] if x.k == (k or ANA[code]))
    s = seri(code, o.k)
    if not s:
        return None
    x, p = s[-1], ceyrek(s[-1].ay)
    ay = ceyrek_aylari(p, x.ay)
    q0 = _once(p, 3)
    r = mdb.tuples("SELECT t,t0,tg FROM nabiz WHERE code=? AND k=? AND ay=?", code, o.k, x.ay)[0]
    yil = donem(s, [x.ay // 100 * 100 + i for i in range(1, x.ay % 100 + 1)])
    yg = None if o.birim == "%" else _oran(r[0], r[1], r[2])[0] if r[0] and r[1] else r[2] if r[2] is not None else (yil or {}).get("g")
    g = x.g if x.pay <= KESIN else None
    tl = o.birim == "TL"
    q, qq = (donem(s, ay), donem(s, ceyrek_aylari(q0))) if o.birim != "%" else (None, None)
    asil = lambda z, m: None if not z else gercek(z["g"], m) if tl else z["g"]          # konuşulacak büyüme: TL ile ölçülende enflasyondan arındırılmış
    return {"code": code, "olcu": o, "s": s, "ay": x.ay, "v": x.v, "v0": x.v0, "g": g, "idx": x.idx, "gercek": gercek(g, [x.ay]) if tl else None, "aylar": ay, "p": p, "q": q, "qg": asil(q, ay),
            "p0": q0, "q0": qq, "q0g": asil(qq, ceyrek_aylari(q0)), "t": r[0] if r[0] is not None else (yil or {}).get("v"), "tg": yg, "tgercek": gercek(yg, [x.ay // 100 * 100 + i for i in range(1, x.ay % 100 + 1)]) if tl else None}


def ceyrekler(code: str, x: dict, n: int = 6) -> List[dict]:
    """Çeyrek çeyrek ölçü ve satış, eskiden yeniye. Bütün ayları bildirilmiş çeyreklerle süren çeyrek."""
    out, p = [], x["p"]
    for _ in range(n):
        d, s = donem(x["s"], ceyrek_aylari(p, x["ay"])), satis(code, p)
        if d or s:
            out.append({"p": p, "d": d, "s": s, "n": len(ceyrek_aylari(p, x["ay"]))})
        p = _once(p, 3)
    return out[::-1]


def hepsi() -> List[dict]:
    """Aylık sayısı olan bütün şirketlerin özeti."""
    return [x for x in (ozet(c) for c in SIRKET) if x]

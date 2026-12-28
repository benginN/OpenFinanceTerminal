"""Gündelik sorular: "apple ucuz mu", "faiz artarsa ne olur", "portföyüm ne kadar riskli", "strateji test et".

Kalıplar sadeleştirilmiş Türkçe yazımla (küçük harf, ı→i, ş→s) karşılaştırılır. Öteki dillerin soruları önce bt/dil/soz/<dil>.json kalıplarıyla bu cümlelere
çevrilir; yeni bir dil yalnız o dosyayı yazar. Dönen, _komut'un çalıştıracağı komuttur. Sorunun ekranı bu sürümde yoksa ya da birden çok ekranın konusuysa
yanlış ekran açılmaz, seçenekler sıralanır.
"""
from __future__ import annotations

import importlib.util
import re
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

from ..core import tr
from ..model import ev, inst
from . import REG

# Cümle içinde küçük harfle yazılınca sembol sayılmayan sözcükler. Tek başına ya da büyük harfle yazılırsa semboldür: ET, A, IT, ON, ALL
GUNDELIK = frozenset("""
a an the and or of in on at to for from by with it its is are am be been was were do does did done has have had can could will would should may might must i me my you your we our they them he she his her him this that these those there here
what when where why who whom which how so if then than as but not no yes now new all any some more many much few up down out off over under into about after before again ever never always good bad best better worst well low lower high higher big small
fast run go goes going gone get gets got give gives see look looks real really true safe love life live play open close key next one two too very just only even still last first old long short right left back buy buys sell sells hold holds own owns pay pays paid
make makes made take takes work works use need want know think say says tell help show find read test data time year years month months week weeks day days today tomorrow yesterday car cars home cost costs cash loan gain gains loss rise rises fall falls drop drops
hit hits beat beats mean means money worth rich poor free end near move moves moved happen happens happened growing risky cut cuts raise plan idea ideas strategy rule rules question answer quality stay stop start wait keep nice fine sure try
et ne mi mu ve ile de da ki bu su o ben sen biz siz onlar bir iki uc cok az en var yok iyi kotu ol olur olsa olsun al alir alsa alim sat satar satim ver verir gel gelir git gider yap yapar yapsa yapsam kal koy bak ac kapa son ilk yeni eski kac kim nasil neden niye nicin hangi
nerede nereden daha gibi icin kadar sonra once simdi bugun yarin dun eder etti etsem edilir edeyim edelim her hic hep kar zarar para is gun ay yil hafta ya ama cunku diye gore kendi bana bize sana bunu sunu onu
""".split())


def gundelik(x: str, t: str = "") -> bool:
    """x, cümle (t) içinde küçük harfle yazılmış gündelik bir sözcük mü. Bütünü büyük harfle yazılan cümlede harf bir şey söylemez; "a GP" gibi iki sözcüklü komutta yazılan semboldür."""
    w = t.split()
    if tr.fold(x).strip("?!.,") not in GUNDELIK or len(w) == 2 and any(tr.fold(y).upper() in REG for y in w):
        return False
    return x == tr.lower(x) or t == tr.upper(t) and len(w) > 2


def cumlesiz(t: str) -> str:
    """Gündelik sözcükleri atılmış yazı."""
    return " ".join(x for x in t.split() if not gundelik(x, t))


class Cevap(NamedTuple):
    komut: str                            # açılacak komut; boşsa seçenekler gösterilir
    secenek: Tuple[str, ...] = ()


def ilk(*ks: str, r: Optional[dict] = None) -> str:
    """Sıradaki ekranlardan bu sürümde olan ve sembolü kabul eden ilki. Hiçbiri kabul etmiyorsa var olan ilki: neden açılmadığını o söyler. Şirket olmayanın (endeks, altın) yanıtı kendi sayfasıdır;
    şirkette sayfanın kendisi yalnız "+DES" yazılmışsa yanıt sayılır."""
    ks = tuple("DES" if k in ("+DES", "DES") else k for k in ks if k != "DES" or r is None or len(ks) == 1 or r["kind"] not in inst.STOCKS)
    var = [k for k in ks if k.split()[0] in REG]
    uyan = lambda f: f.kinds or f.opt or ()
    return next((k for k in var if r is None or r["kind"] in uyan(REG[k.split()[0]])), var[0] if var else "")


def _alti() -> bool:
    """Şirket sayfası altı sorunun yanıtıyla mı başlıyor (bt/model/hukum.py)"""
    return importlib.util.find_spec("bt.model.hukum") is not None


# Şirketin adından sonra gelen soru → sırayla denenecek ekranlar
SIRKET: List[Tuple["re.Pattern", Tuple[str, ...]]] = [(re.compile(p), ks) for p, ks in (
    (r"(?:(?:cok|fazla|asiri|hala|su an|simdi|gercekten) )*(?:ucuz|pahali|iskontolu)(?: m[iu](?: .*)?)?|degerinin (?:altinda|ustunde) mi", ("*ucuz", "RV", "DES")),
    (r"(?:gercek|adil|ic|makul) degeri(?: (?:ne|nedir|kac|ne kadar))?|kac (?:para )?etmeli|ne kadar etmeli", ("DCF", "RV", "DES")),
    (r"buyuyor mu|kar ediyor mu|karli mi|para kazaniyor mu|zarar(?:da)? (?:mi|ediyor mu|mi ediyor)|(?:satislari|karlari|kari) (?:artiyor|buyuyor) mu", ("FA", "DES")),
    (r"borclu mu|(?:ne kadar |cok )?borcu (?:ne kadar|cok mu|var mi|ne zaman (?:bitiyor|doluyor))|ne kadar borcu var|borcunu (?:ne zaman )?(?:oder|odeyebilir|odeyecek)(?: mi)?|borclari", ("BORC", "FA", "DES")),
    (r"saglam mi|guvenli mi|guvenilir mi|bat(?:ar|iyor) m[iu]|iflas eder mi|mali durumu(?: nasil)?|ne kadar saglam", ("*saglam", "SKOR", "DES")),
    (r"hangi fonlar(?: tutuyor| aldi| satti|da var)?|fonlar tutuyor mu", ("TUTAN", "ORT", "DES")),
    (r"kimin|sahibi(?: kim)?|sahipleri(?: kim(?:ler)?)?|(?:buyuk )?ortaklari(?: kim(?:ler)?)?|kimde|kim(?:ler)? (?:tutuyor|aliyor|satiyor|aldi|satti)", ("ORT", "DES")),
    (r"(?:yoneticileri|yonetimi|patronu|iceridekiler)(?: (?:aliyor|satiyor|aldi|satti|ne yapiyor)(?: mu| mi)?| alimlari| satislari| islemleri)?|iceriden (?:alim|satis|islem)\w*", ("ICR", "DES")),
    (r"aciga (?:satis\w*|satiliyor mu|satan var mi)(?: .*)?", ("ACS", "DES")),
    (r"(?:cok |ne kadar )?(?:riskli|oynak|tehlikeli)(?: mi)?|riski(?: (?:ne|nedir|ne kadar|kac))?|(?:en fazla |en cok )?ne kadar duser", ("HVT", "DES")),
    (r"(?:bilancosu|bilancosunu|bilanco|bilancoyu|bilancolar|karini|sonuclarini)(?: .*)? (?:ne zaman|hangi gun)(?: .*)?|bilanco (?:tarihi|gunu)|ne zaman (?:bilanco )?aciklayacak|bilancodan sonra(?: .*)?", ("ERN", "DES")),
    (r"ne is yap(?:ar|iyor)|ne yap(?:ar|iyor)|ne (?:satar|satiyor|uretir|uretiyor)|hangi sektorde", ("DES",)),
    (r"(?:parayi |parasini )?nereden (?:para )?kazaniyor|gelir(?:i|leri) nereden(?: geliyor)?|geliri? dagilimi", ("GELIR", "FA", "DES")),
    (r"rakipleri(?: kim(?:ler)?)?|rakibi(?: kim)?|benzerleri|benzer (?:sirketler|sirketleri|hisseler|hisseleri)|gibi (?:hisseler|sirketler)", ("RV", "DES")),
    (r"temettu (?:veriyor mu|verir mi|oder mi|oduyor mu|ne kadar|kac)", ("DVD", "DES")),
)]
# Her türlü yatırımın adından sonra gelen soru
VARLIK: List[Tuple["re.Pattern", Tuple[str, ...]]] = [(re.compile(p), ks) for p, ks in (
    (r"enflasyon(?:dan (?:sonra|arindirilmis|korur mu|korudu mu)|a gore|a karsi|u (?:yendi|gecti|yener|gecer|yeniyor)(?: mi)?)(?: .*)?|reel(?: getirisi| getiri| olarak)?", ("REEL",)),
    (r"(?:al|sat)(?:mak|mali|maya|sam|inir|inmali|ayim)(?: (?:mi|icin|miyim))?(?: (?:cok |hala )?(?:mantikli|dogru|iyi|karli|uygun|erken|gec|degmez|deger)\w*(?: .*)?)?|(?:almanin|satmanin) (?:tam )?zamani(?: mi)?", ("ANR", "+DES")),
    (r"(?:(?:19|20)\d\d (?:yilinda |da |de |den beri )?)?(?:alsaydim|almis olsaydim|yatirsaydim|yatirim yapsaydim|alsam)(?: .*)?|(?:19|20)\d\d (?:den|dan) beri(?: .*)?", ("REEL", "GP")),
)]
_NIYE = r"(?:neden|niye|nicin)(?: .+)?|(?:ya |ye |a |e )?ne (?:oldu|oluyor)(?: .+)?"
_ZAMAN = {"bugun", "dun", "su", "an", "simdi", "bu", "hafta", "ay", "son", "gunlerde", "birden", "aniden", "hissesi", "hisseleri", "hisse", "fiyati", "hissesinin", "hissesine", "sirketi", "sirketinin"}

_PORT = re.compile(r"\bportfoy\w*")
PORTFOY: List[Tuple["re.Pattern", Tuple[str, ...]]] = [(re.compile(p), ks) for p, ks in (
    (r"\b(?:risk\w*|tehlike\w*|oynak\w*|guvenli|cesit\w*)\b", ("PORT Risk",)),
    (r"\b(?:getirisi|getirim|getiri)\b", ("PORT Getiri",)),
    (r"\b(?:ice|iceri) aktar\w*|\b(?:yukle|getir|yapistir|aktar|gir)(?:\w{0,4})\b|\bdosya\w*", ("ISL",)),
    (r"\b(?:kriz\w*|coker\w*|cokse\w*|cokus\w*|duser\w*|kayb\w*)\b", ("STRS",)),
    (r"\b(?:denge\w*|dagit\w*|agirlik\w*|cesitlendir\w*)\b", ("OPT",)),
    (r"\b(?:kazan\w*|kar\w*|endeks\w*|enflasyon\w*|gecti|yendi)\b", ("PORT Getiri",)),
    (r"\b(?:nasil|ne durumda|durumu|ne kadar|kac)\b", ("PORT",)),
)]
BENIM: List[Tuple["re.Pattern", Tuple[str, ...]]] = [(re.compile(p), ks) for p, ks in (          # "portföy" demeden sorulanlar
    (r"(?:gercekte |bugune kadar |toplam )?ne(?: kadar)? (?:kazandim|kaybettim|kar ettim|zarar ettim)|(?:kar|zarar)da miyim|(?:endeksi|borsayi|piyasayi|enflasyonu) (?:gectim|yendim) mi", ("PORT Getiri",)),
    (r"(?:kotu (?:bir )?gunde |krizde |cokuste )?ne(?: kadar)? kaybederim(?: .*)?", ("STRS",)),
    (r"(?:cok mu risk aliyorum|riskim ne(?: kadar)?|yeterince cesitlendirdim mi)", ("PORT Risk",)),
)]
_KRIZ = re.compile(r"(?:(?:19|20)\d\d|kriz|salgin|pandemi|resesyon|durgunluk|buyuk (?:kriz|cokus))\w*(?: krizi\w*| cokusu\w*)?(?: .*)? ?(?:tekrar\w*|yeniden|olursa|yasanirsa|cikarsa|gelirse)(?: .*)?")
_EGER = re.compile(r"(.+?) (?:(?:%|yuzde )?\d[\d.,]*\w* ?(?:puan|baz puan|dolar|lira|tl|usd|euro)?\w* )?(?:cok |daha da |birden |biraz )?(art|yuksel|cik|pahalan|guclen|deger kazan|gec|dus|in|ucuzla|azal|cok|zayifla|deger kaybed|deger kaybet|ol|patla)\w*(?:sa|se)(?: .*)?")
_ETKEN = {"faiz": "faiz", "faizler": "faiz", "faizleri": "faiz", "dolar": "dolar", "doviz": "dolar", "kur": "dolar", "euro": "euro", "avro": "euro", "petrol": "petrol", "altin": "altın", "borsa": "borsa", "borsalar": "borsa", "piyasa": "borsa", "piyasalar": "borsa", "hisseler": "borsa",
          "endeks": "borsa", "enflasyon": "enflasyon"}
_SENARYO = {"dolar": "kur", "petrol": "petrol", "altın": "altin", "borsa": "borsa"}          # NEOLUR'da baştan seçili gelecek etken; söylenmezse faiz
_ETKEN_SEM = {"CMD:BRENT": "petrol", "CMD:WTI": "petrol", "CMD:XAUUSD": "altın", "CMD:GRAMALTIN": "altın", "FX:USDTRY": "dolar", "FX:DXY": "dolar", "FX:EURTRY": "euro", "FX:EURUSD": "euro"}
_PAHALI = re.compile(r"(?:borsa|piyasa|hisseler|hisse senetleri|borsalar)(?: .*)? ?(?:pahali|ucuz|sisti|sismis|balon)(?: m[iu])?(?: .*)?")
_DURGUN = re.compile(r"(?:.* )?(?:resesyon|durgunluk)(?: (?:olacak|gelecek|gelir|geliyor|cikacak|riski|ihtimali|olasiligi|var|yakin)\w*(?: m[iu])?(?: .*)?)?")
_BANKA = re.compile(r"(?:fed|fomc|tcmb|ecb|boe|boj|ppk|merkez bankasi)\w*(?: .*)? (?:indir|artir|degistir|yapacak|yukselt|dusur)\w*(?: .*)?|faiz\w* (?:indirimi|artirimi|artisi) (?:ne zaman|bekleniyor mu|olacak mi|beklentisi)|faiz\w* (?:nereye gidiyor|ne olacak|ne olur|yolu|beklentisi|beklentileri)")
_SINA = re.compile(r"(?:.* )?(?:strateji|taktik|al sat kurali|kural|yontem|fikr|fikir)\w*(?: .*)? (?:test|dene|sina)\w*(?: .*)?|(?:.* )?(?:test|dene|sina)\w* (?:et\w* )?(?:strateji|taktik|kural)\w*")
_ISEYARA = r"(?: .*)? (?:ise yar|kazandir|karli mi|mantikli mi|para kazandir|endeksi gec|endeksi yen|calis)\w*(?: .*)?"
_DIPTEN = re.compile(r"(?:dususte|dusunce|dustukce|dipten|dipte) al\w*" + _ISEYARA)
_KESISIM = re.compile(r"(?:altin kesisim|olum kesisimi|ortalama kesisimi|hareketli ortalama)\w*" + _ISEYARA)
_ETMEN = re.compile(r"(?:ucuz|kaliteli|momentum|temettu|kucuk|buyuyen|deger|sakin)\w*(?: hisse\w*| sirket\w*| yatirimi)?(?: al\w*)?" + _ISEYARA)


def _eger(s: str, sym: Callable[[str], Optional[dict]]) -> Optional[Cevap]:
    """Koşullu soru: “faiz artarsa ne olur”, “petrol 120 dolar olursa”, “2008 tekrar olursa”."""
    if _KRIZ.fullmatch(s):
        return Cevap(ilk("STRS"))
    m = _EGER.fullmatch(s)
    if not m:
        return None
    x = next((_ETKEN[y] for y in m[1].split() if y in _ETKEN), "")
    r = None if x else sym(m[1])
    x = x or (_ETKEN_SEM.get(r["sym"], "borsa" if r["kind"] in ("IDX", "W") else "") if r else "")
    if not x and not r:
        return None
    if "NEOLUR" in REG:
        return Cevap(f"NEOLUR s={_SENARYO[x]}" if x in _SENARYO else "NEOLUR" if x else f"{r['sym']} NEOLUR" if r["kind"] in (REG["NEOLUR"].kinds or REG["NEOLUR"].opt or ()) else "NEOLUR")          # type: ignore[index]
    if x == "borsa":
        return Cevap(ilk("STRS"))
    return Cevap("", (*(("STRS", "GC", "ECFC") if x == "faiz" else ("STRS", "ECFC") if x else (f"{r['sym']} HVT", f"{r['sym']} STRS")),))          # type: ignore[index]


def bak(w: Sequence[str], f: Sequence[str], sym: Callable[[str], Optional[dict]]) -> Optional[Cevap]:
    """w: yazılan sözcükler, f: sadeleştirilmişleri. sym: adı ya da kodu enstrümana çevirir; pahalıdır, yalnız kalıp uyunca çağrılır."""
    s = " ".join(f)
    if _PORT.search(s):
        for p, ks in PORTFOY:
            if p.search(_PORT.sub("", s)):
                return Cevap(ilk(*ks))
        return Cevap("PORT") if len(w) < 3 else None
    for p, ks in BENIM:
        if p.fullmatch(s):
            return Cevap(ilk(*ks))
    if _PAHALI.fullmatch(s):
        return Cevap(ilk("WECO borsa"))
    if _BANKA.fullmatch(s):
        return Cevap(ilk("WIRP", "ECO"))
    q = _eger(s, sym)
    if q:
        return q
    if _DURGUN.fullmatch(s):
        return Cevap(ilk("GC"))
    if _DIPTEN.fullmatch(s) or _KESISIM.fullmatch(s):          # ülkenin ana endeksinde sınanır
        return Cevap(f"{ev.endeks()} BTST {'rsi2' if _DIPTEN.fullmatch(s) else 'sma'}")
    if _ETMEN.fullmatch(s):
        return Cevap(ilk("EQBT", "FKT"))
    if _SINA.fullmatch(s):
        return Cevap("BTST")
    m = re.fullmatch(r"(?:19|20)\d\d (?:yilinda |da |de |den beri )?(.+?) (?:alsaydim|almis olsaydim|yatirsaydim|yatirim yapsaydim|alsam)(?: .*)?", s)          # “2015'te apple alsaydım”
    if m:
        a = s[:m.start(1)].count(" ")
        r = sym(" ".join(w[a:a + len(m[1].split())]))
        return Cevap(f"{r['sym']} {ilk('REEL', 'GP', r=r)}") if r else None
    for n in range(min(5, len(w) - 1), 0, -1):
        son = " ".join(f[n:])
        ks = next((ks for p, ks in (*SIRKET, *VARLIK) if p.fullmatch(son)), None)
        neden = not ks and re.fullmatch(_NIYE, son)
        if not ks and not neden:
            continue
        ad = [x for x, y in zip(w[:n], f) if y not in _ZAMAN]
        r = sym(" ".join(ad)) if ad else None
        if not r:
            continue
        if neden:                                          # endeksin hareketini _komut kendi kalıbıyla çözer: üyelerinin katkısı
            return None if r["kind"] in ("IDX", "W") else Cevap(f"{r['sym']} {ilk('NEDEN', 'N', r=r)}")
        if ks[0].startswith("*"):
            ks = (("+DES",) if _alti() else ()) + ks[1:]
        return Cevap(f"{r['sym']} {ilk(*ks, r=r)}")
    return None

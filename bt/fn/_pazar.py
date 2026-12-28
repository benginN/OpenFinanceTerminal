"""Borsa seçimi. Hangi borsa seçilirse seçilsin ekran aynı biçimde bir fotoğraf alır: {kod: alanlar}. Borsa İstanbul'unki kendi bülteninden, ötekilerinki yurtdisi.snap'ten."""
from __future__ import annotations

import re
import time
from functools import lru_cache
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

from ..core import req, settings, tr
from ..core.db import mdb
from ..core.errors import FetchError, NoData
from ..core.log import log
from ..model import borsa, evren, haberad, inst, market, metrics, quotes, uyelik, wfin, yurtdisi
from ..model.borsa import Borsa
from . import ui as U

SIM = inst.SIM
DUNYA = Borsa("W", "Dünya", "Bütün borsalar, orta ve büyük şirketler", "", "USD", 1, 0, "", ((), ()), (), "W:SPX", "", (), False, (), (), (), evren.DUNYA, 0)


class Pazar(NamedTuple):
    b: Borsa
    day: int
    sn: Dict[str, dict]
    pre: str                     # sembol öneki: "EQ:", "US:", "INT:"
    ix: str = ""                 # evren bir dünya endeksiyse kimliği (uyelik.Endeks.id)

    @property
    def tr(self) -> bool:
        return self.b.id == "TR"

    @property
    def world(self) -> bool:
        return self.b.id == "W"

    @property
    def ccy(self) -> str:
        return SIM.get(self.b.ccy, self.b.ccy)

    def px_ccy(self, code: str) -> str:
        """Fiyatın parası; bütün dünyada tutarlar dolar, fiyatlar kendi parasıyladır."""
        k = self.sn.get(code, {}).get("ccy") or self.b.ccy
        return SIM.get(k, k)

    def dec(self, code: str) -> Optional[int]:
        x = self.sn.get(code, {})
        return inst.kurus(x.get("ccy") or self.b.ccy, x.get("px"))

    def yaz(self, code: str) -> str:
        """Fiyat, parasıyla: 183.700 KRW"""
        d = self.dec(code)
        return f"{tr.fmt(self.sn[code].get('px'), 2 if d is None else d)} {self.px_ccy(code)}"

    def sym(self, code: str) -> str:
        return self.pre + code

    def _ad(self, code: str) -> str:
        return str(self.sn.get(code, {}).get("name") or (inst.get(self.pre + code) or {}).get("name") or code)

    def name(self, code: str) -> str:
        return self._ad(code) + (" (imtiyazlı)" if _KR_IMT.search(code) else "")

    def label(self, code: str, n: int = 13) -> str:
        """Dar yerde görünen kısa ad: SAP.DE → SAP; kodu sayı olan şirketin (7203.T, 285A.T) adı, n harf dolayında."""
        return next(self._adlar(code, n))

    def labels(self, codes: Iterable[str], n: int = 13) -> Dict[str, str]:
        """Bir haritanın ya da grafiğin kısa adları. İlk gelen (büyük olan) en kısa adı alır; aynı ada düşen ötekinin adı ayrılana kadar uzar: Mitsubishi, Mitsubishi Heavy, Mitsubishi Electric."""
        out: Dict[str, str] = {}
        seen: Dict[str, str] = {}
        for k in codes:
            xs, m = list(self._adlar(k, n)), k.rpartition(".")[2]
            if self.world and len(xs) > 2 and seen.get(tr.fold(xs[0]), m) != m:          # aynı şirketin iki borsadaki payı: BYD, BYD HK
                xs.insert(1, f"{xs[0]} {m}")
            out[k] = next((x for x in xs if tr.fold(x) not in seen), xs[0])
            seen.setdefault(tr.fold(out[k]), m)
        return out

    def _adlar(self, code: str, n: int) -> Iterator[str]:
        kind, _, c = (self.pre + code).partition(":")
        base = c.rpartition(".")[0] if kind == "INT" else c
        yield from (x + " imt." * bool(_KR_IMT.search(c)) for x in short(self._ad(code), n, self.pre + code)) if _SAYI.fullmatch(base) else (base, c)

    def code(self, code: str) -> str:
        return code.partition(":")[2] if self.world else code

    @property
    def sayi(self) -> bool:
        """Hisse kodları yalnız sayı olan borsa (7203.T): adı görünmeyen hisse tanınmaz."""
        return not self.tr and sum(k.partition(".")[0].isdigit() for k in self.sn) * 2 > len(self.sn)

    def ad(self) -> dict:
        """Ad sütunu; telefonda yalnız kodu sayı olan borsalarda görünür, ötekilerde yer sayılara kalır."""
        return U.col("name", "Ad", w="wide", **({"nm": False} if self.sayi else {}))

    def fiyat(self) -> dict:
        """Fiyat sütunu, para birimi başlığında; bütün dünyada her hisse kendi parasıyladır."""
        return U.col("px", "Fiyat", "px") if self.tr else U.col("px", "Fiyat, yerel", "px", tip="Her hisse kendi borsasının parasıyla; hacim ve piyasa değeri dolardır") if self.world else U.col("px", f"Fiyat, {self.ccy}", "px")


_SAYI = re.compile(r"\d{3,}[0-9A-Z]{0,3}")                    # 7203, 285A, 0126Z0; 1U1 ve 22UA Almanya'da tanınan kodlardır
_KR_IMT = re.compile(r"[^0]\.K[SQ]$")                         # Kore'de adi payın kodu 0 ile biter; 005935 Samsung'un imtiyazlı payıdır, adı kaynakta aynı
_BOS = {"the", "co", "corp", "corporation", "inc", "ltd", "limited", "group", "holdings", "holding", "company", "plc"}
_BAG = {"of", "and", "&", "de", "for", "the"}
_AD = dict({k.replace(" ", ""): v[0] for k, v in haberad.ADLAR.items()}, hongkongexchangesandclearing="HKEX", companyforcooperativeinsurance="Tawuniya")


@lru_cache(maxsize=4096)
def short(name: str, n: int = 13, sym: str = "") -> Tuple[str, ...]:
    """Haritada yer tutan kısa adlar, kısadan uzuna: önce bilinen adı (TSMC, ICBC, Aramco), sonra adın n harfe sığan başı, sonra daha uzunları."""
    ad = _AD.get(sym) or _AD.get(haberad.anahtar(name).replace(" ", ""), "")
    m = re.search(r"\(([A-Z][^()]{3,13})\)\s*$", name)                     # Saudi Arabian Mining Company (Ma'aden)
    full = haberad.kisa(re.sub(r"(?i)(?: co\.?)?(?:,? ltd)?-h$", "", name)).replace(",", " ").split()
    w = [x for x in full if x.lower().strip(".") not in _BOS] or full
    out = [ad if len(ad) <= n + 3 else "", m[1] if m and m[1].lower() not in _BOS else ""] + [_kes(q, k) for k in (n, n + 4, n + 12) for q in (w, full)] + [name]
    return tuple(x for x in out if x)


def _kes(w: List[str], n: int) -> str:
    """Sığan sözcükler; bir iki harf taşan sözcük kesilmez, ikinci sözcük hiç sığmıyorsa kısaltılır: Rainbow Robo."""
    out, k = w[0], 1
    for x in w[1:]:
        left = n - len(out) - 1
        if len(x) > max(left + 2, 4 if k == 1 else 0):
            if k == 1 and "-" in x and len(x.split("-")[0]) <= left + 2:
                out += " " + x.split("-")[0]
            elif k == 1 and left > 3:
                out += f" {x[:left - 1]}."
            break
        out += " " + x
        k += x.lower() not in _BAG
    q = out.split()
    while len(q) > 1 and q[-1].lower() in _BAG:
        q.pop()
    return " ".join(q)


def options() -> List[Tuple[str, str]]:
    """Borsa listesi: Türkiye, izlenenler, sonra ülke adına göre."""
    fav = yurtdisi.followed()
    rest = sorted((b for b in borsa.every() if b.id != "TR" and b.id not in fav), key=lambda b: tr.fold(b.country))
    return [("TR", "Türkiye")] + [(m, borsa.need(m).country) for m in fav] + [(b.id, b.country) for b in rest]


def _endeks(c, evren: bool) -> None:
    """Komutta yazılan dünya endeksi borsayı, evren ise üyelerini de seçer: MOST SP500, IMAP HANG SENG, EQS NASDAQ-100 fk<20, MKT DAX"""
    w = c.args
    for n in (3, 2, 1):
        for i in range(len(w) - n + 1):
            ix = uyelik.named(" ".join(w[i:i + n]))
            if ix:
                if evren and not uyelik.members(ix.id):
                    raise NoData(f"{ix.name} üye listesi elde yok", uyelik.why_not(ix))
                own = settings.get("pazar")
                c.p["m"] = own if own in ix.ms else ix.ms[0]
                if evren:
                    c.p.setdefault("u", ix.id)
                del w[i:i + n]
                return


def endeksler(b: Borsa) -> List[Tuple[str, str]]:
    """Evren denetiminin endeks seçenekleri"""
    return [(ix.id, ix.name) for ix in uyelik.indexes(b.id)] if b.id not in ("TR", "W") else []


def uye(c, p: Pazar, id: str) -> Pazar:
    """Evreni endeksin üyelerine indirir. iw endeksteki yaklaşık ağırlık; mcap_s kopya satırlarda da doludur ve şirketin değerini pay gruplarına böler."""
    ix, z = uyelik.get(id), uyelik.info(id)
    canli(ix)
    a = uyelik.weights(id)
    cap = uyelik.caps(id, a.sn)
    c.src("Vikipedi, CC BY-SA 4.0", z["on"] or z["at"], "", f"{ix.name} üye listesi" + ("" if z["on"] else ", sayfanın tarihi"))
    c.warn(uyelik.caution(id))
    c.sub = ix.name
    return p._replace(day=a.d, sn={k: dict(v, mcap=v.get("mcap") or cap.get(k), mcap_s=cap.get(k), iw=a.w.get(k)) for k, v in a.sn.items()}, ix=id)


def canli(ix: uyelik.Endeks) -> None:
    """Üyelerin borsası açıksa fiyatlar arkada tazelenir; hiç inmemiş borsa beklenmez."""
    for m in ix.ms:
        if mdb.val("SELECT 1 FROM kv WHERE k=?", "wq:" + m):
            foreign(borsa.need(m))


def pick(c, default: str = "", world: bool = False, ix: bool = False) -> Borsa:
    """Borsa denetimi. Komutta ülke, şehir ya da borsa adı da yazılabilir: MOST ALMANYA, IMAP TOKYO, MKT GÜNEY KORE. world: "Bütün dünya" da seçilebilir.
    ix: ekran dünya endekslerini evren olarak tanır. Denetimde seçilen borsa komutta yazılandan önce gelir; yazılan ad yine de okunur ki tanınmayan söz sayılmasın."""
    own = c.p.pop("m", "")
    _endeks(c, ix and not own)
    if world and not c.p.get("m"):
        w = next((a for a in c.args if tr.fold(a) in DUNYA.alias), None)
        if w:
            c.p["m"] = "W"
            c.args.remove(w)
    elif not world:
        w = next((a for a in c.args if tr.fold(a) in DUNYA.alias), None)
        if w:
            c.args.remove(w)
            c.warn(f"{c.fn.code} tek bir borsayı gösterir; bütün borsalar yan yana `BORS` ekranında.")
    if not c.p.get("m"):
        w = c.args
        for n in (3, 2, 1):
            i = next((i for i in range(len(w) - n + 1) if borsa.named(" ".join(w[i:i + n])) and not (n == 1 and w[i + 1:] and w[i + 1].isdigit())), None)          # "BIST 30" evrenin adıdır
            if i is not None:
                c.p["m"] = borsa.need(borsa.named(" ".join(w[i:i + n])).id).id               # type: ignore[union-attr]
                del w[i:i + n]
                break
    if own:
        c.p["m"] = own
    bist = any(inst.get("IDX:" + tr.upper(a)) for a in c.args)          # "MOST XU100": açılış borsası başka bile olsa Borsa İstanbul
    ops, d = options(), default or ("TR" if bist else str(settings.get("pazar") or "").upper())
    m = c.opt("m", "Borsa", ops[:1] + [("W", "Bütün dünya")] + ops[1:] if world else ops, d if borsa.get(d) else "TR", kind="select")
    return DUNYA if m == "W" else borsa.need(m)


def artan(c) -> None:
    """Hiçbir borsaya, endekse ya da seçeneğe uymayan söz sessizce yutulmaz: MOST RUSSELL"""
    xs = [a for a in c.args if re.search(r"[^\W\d]{3}", a)]
    if any(re.fullmatch(r"[A-Z]{3,5}|[A-Z]+:.+", a) for a in xs) and mdb.val("SELECT COUNT(*) FROM inst WHERE kind IN ('EQ','US')") < 500:
        xs = [a for a in xs if not re.fullmatch(r"[A-Z]{3,5}|[A-Z]+:.+", a)]                        # hisse listesi inmeden yazılan kod yanlış sayılmaz
    w = " ".join(xs)
    if w:
        c.warn(f"“{tr.shorten(w, 40)}” bir borsa ya da üyeleri bilinen bir endeks değil, yok sayıldı.")


def pazar(c, default: str = "", world: bool = False, b: Optional[Borsa] = None, ix: bool = False) -> Pazar:
    """Seçilen borsanın son hali; verisi hiç inmemişse iner, açıksa arkada tazelenir. b: denetimi ekran kendi çizdiyse seçilen borsa."""
    b = b or pick(c, default, world, ix)
    if b.id == "W":
        d, sn = yurtdisi.world()
        if not sn:
            raise NoData("Dünya borsalarının fiyatları daha inmedi", "İlk açılıştan sonra birkaç saat içinde bütün borsalar dolar; ilerleme `SRC` ekranında.")
        c.src("CNBC, Yahoo, Borsa İstanbul", d, "eod", f"{len({x['m'] for x in sn.values()})} borsa; tutarlar dolar")
        return Pazar(b, d, sn, "")
    if b.id == "TR":
        d, sn = bist_snap()
        return Pazar(b, bist_src(c, d), sn, "EQ:")
    d, sn = foreign(b)
    now = borsa.state(b)[0] == borsa.ACIK and d >= tr.ymd(borsa.local(b).date())               # tatilde seans saati gelse de eldeki, son kapanıştır
    at = mdb.val("SELECT fetched FROM kv WHERE k=?", "wq:" + b.id, default=0)
    c.src(kaynak(b), d, "delayed" if now else "eod" if time.time() - at < 5 * 86400 else "stale", "Fiyatlar en az 15 dakika gecikmeli" if now else "")
    return Pazar(b, d, sn, "US:" if b.id == "US" else "INT:")


def kaynak(b: Borsa) -> str:
    return "CNBC, Yahoo" if b.cnbc and b.served else "CNBC" if b.cnbc else "Yahoo"


def bist_snap() -> Tuple[int, Dict[str, dict]]:
    """Borsa İstanbul'un son hali. İlk yüklemede hiç hisse yokken “yükselen yok” gibi olmamış bir sonuç yazılmasın."""
    d, sn = market.snap(True)
    if not sn:
        raise NoData("Borsa İstanbul fiyatları daha inmedi", "İlk yükleme birkaç dakika sürer; gelince ekran kendiliğinden dolar.")
    return d, sn


def bist_src(c, d: int = 0) -> int:
    """Borsa İstanbul fiyatlarının kaynağını, gününü ve gecikmesini yazar; birkaç büyük hisseden okunur. d: kotasyon yoksa bültenin günü. Dönen: fiyatların günü"""
    q = next((x for x in (quotes.market().get(k) for k in ("THYAO", "GARAN", "AKBNK")) if x), None) or {"src": "Borsa İstanbul", "d": d, "status": "eod", "note": ""}
    c.src(q["src"], q["d"], q["status"], q["note"])
    return q["d"]


def foreign(b: Borsa) -> Tuple[int, Dict[str, dict]]:
    d, sn = yurtdisi.snap(b.id)
    try:
        if not sn or not mdb.val("SELECT 1 FROM wsnap WHERE m=? LIMIT 1", b.id):
            if not mdb.val("SELECT 1 FROM inst WHERE kind=? AND grp=? AND active=1 LIMIT 1", *yurtdisi._grp(b.id)):
                raise NoData(f"{b.country} şirket listesi daha inmedi", "Bütün borsaların şirket listesi ilk açılıştan birkaç dakika sonra iner; `SRC` ekranında “Dünya şirket dizini” işine bakabilirsin.")
            req.run("yd0:" + b.id, lambda: _first(b), wait=0 if sn else 3, again=600, thread=True)
            d, sn = yurtdisi.snap(b.id)
        elif borsa.state(b)[0] == borsa.ACIK:
            req.run("yd:" + b.id, lambda: yurtdisi.live(b.id) > 0, wait=0, again=900)
    except FetchError as e:
        log.info("%s kotasyonları alınamadı: %s", b.country, e)
    if not sn:
        raise NoData(f"{b.country} fiyatları ilk kez iniyor", "Büyük borsada birkaç dakika sürer; gelince ekran kendiliğinden dolar.")
    return d, sn


def _first(b: Borsa) -> bool:
    """Hiç açılmamış borsa: fiyatlar, sonra sırası beklenmeden büyük şirketlerin bir yılı."""
    n = yurtdisi.refresh(b.id)
    yurtdisi.backfill(None, 40, only=b.id)
    return n > 0


def eksik(p: Pazar) -> str:
    """Kaynaklar borsadaki şirketlerin çoğunun piyasa değerini vermiyorsa bunu söyleyen cümle; harita ve sıralama o zaman yalnız ötekilerden kurulur."""
    xs = [] if p.tr or p.world or p.ix else yurtdisi.snap(p.b.id)[1].values()
    n = sum(1 for x in xs if x.get("mcap_s"))
    return f"{p.b.country} borsasındaki {tr.fmt(len(xs), 0)} hisseden yalnız {tr.fmt(n, 0)} tanesinin piyasa değeri kaynaklarda var; piyasa değerine göre çizilen ve sıralanan her şey onlardan oluşur." if n * 2 < len(xs) else ""


def cap(p: Pazar, x: dict) -> Optional[float]:
    return x.get("mcap_s") if not p.tr else x.get("mcap_s") or x.get("mcap")


def usd(ccy: str) -> Optional[float]:
    """1 birimin dolar değeri, son kurla."""
    try:
        return wfin.fx(ccy, "USD")
    except Exception as e:
        log.info("%s dolara çevrilemedi: %s", ccy, e)
        return None


def big_enough(p: Pazar, want: int = 60) -> Dict[str, dict]:
    """Hareketli listelerinde gürültü yapan çok küçük şirketler dışarıda: en az `want` şirket kalacak en yüksek büyüklük eşiği."""
    if p.tr:
        return {k: v for k, v in p.sn.items() if (v.get("val20") or 0) > 20e6}
    for sz in (4, 3, 2):
        q = {k: v for k, v in p.sn.items() if (v.get("sz") or 0) >= sz}
        if len(q) >= want:
            return q
    return p.sn


def fields(p: Pazar) -> Set[str]:
    """Bu borsada değeri bulunan alanlar."""
    return {k for k in list(market.TECH) + list(metrics.CAT) if any(x.get(k) is not None for x in p.sn.values())}


def yuvarla(x: float) -> str:
    """Tarama diline yazılacak yuvarlak tutar: 151234567890 → 150mr"""
    for k, s in ((1e12, "tn"), (1e9, "mr"), (1e6, "mn")):
        if x >= k:
            v = x / k
            n = 100 if v >= 100 else 10 if v >= 10 else 1
            return f"{round(v / n * 2) * n / 2:g}".replace(".", ",") + s
    return f"{x:.0f}"

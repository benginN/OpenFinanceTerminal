"""DURUM ve SRC: her şey çalışıyor mu? Işıkların kuralı model/durum.py içindedir; burada ekran ve “şimdi dene” vardır."""
from __future__ import annotations

import platform
import re
import threading
import time
from typing import Callable, Dict, List, Tuple

from .. import VERSION
from ..core import bus, cache, health, kaynak, paths, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..core.http import breaker
from ..core.jobs import scheduler
from ..core.log import log
from ..model import durum as D
from . import BROKEN, action, fn
from . import ui as U

ARA, TEK, TAZE = 300.0, 60.0, 300.0            # “hepsini dene” en sık, tek satır en sık; bundan yeni alınmış kaynak yeniden sorulmaz
SIMGE = {D.YESIL: "●", D.SARI: "▲", D.KIRMIZI: "■", D.GRI: "○"}


def _kayit() -> None:
    """Komut satırındaki gezgin ve testler zamanlayıcıyı kurmaz; ışıklar iş listesini yine de tanımalı."""
    if not scheduler.jobs:
        from ..jobs import registry
        registry.register()


@fn("DURUM", "Durum: ne çalışıyor, ne çalışmıyor", "Sistem", alias=("SAGLIK", "STATUS"), refresh=10, desc="Bütün veri kaynakları, 51 borsa ve programın kendisi için yeşil, sarı, kırmızı ışık; sorun varsa nedeni ve ne yapılacağı", ex="DURUM")
def durum(c):
    return _sayfa(c, "ozet")


@fn("SRC", "Veri kaynakları ve işler", "Sistem", alias=("JOBS",), topics=("health", "eod", "snap"), refresh=8, desc="Kaynakların yanıt süresi ve hata oranı, arka plan işleri, eldeki verinin kapsamı ve karantina: DURUM ekranının ayrıntılı görünümü", ex="SRC")
def src(c):
    return _sayfa(c, "ayrinti")


def _sayfa(c, ilk: str):
    g = c.opt("g", "Görünüm", [("ozet", "Özet"), ("ayrinti", "Ayrıntı")], ilk)
    _kayit()
    if g == "ozet":
        v = D.bak(1.0)
        return U.custom("durum", dict(v, simdi=time.time(), serit=D.seritler(), dene=_ilerleme(), adlar={k: x[0] for k, x in health.SOURCES.items()}))
    return _ayrinti()


def _binlik(s: str) -> str:
    """İşin sonuç metnindeki büyük sayılar ekranın yazımıyla: 12029 sembol → 12.029 sembol. Yıl, tarih ve dosya adı olduğu gibi kalır."""
    return re.sub(r"(?<![\w.,:/-])\d{4,}(?![\w.,:/-])", lambda m: m[0] if 1900 <= int(m[0]) < 2100 else tr.fmt(int(m[0]), 0), s)


def _ayrinti() -> List[dict]:
    b = D.Depo()
    D.ortam(b)                                                     # öteki pencerede süren işleri de işaretler
    hs = []
    for k, (name, desc, alt) in dict({x: (x, "", "") for x in b.saglik}, **health.SOURCES).items():
        r = b.saglik.get(k) or {}
        n, a = (r.get("oks") or 0) + (r.get("errs") or 0), 0 if k in b.kapali else D.ariza(r)
        st = D.GRI if k in b.kapali or not r.get("last_try") else (D.YESIL, D.SARI, D.KIRMIZI)[a]
        soz = ("bu sürümde yok" if kaynak.yok(k) else "ayarlardan kapalı") if k in b.kapali else "denenmedi" if st == D.GRI else ("çalışıyor", "son deneme başarısız", D.SORUN.get(r.get("kind"), "yanıt vermiyor"))[a]
        hs.append({"src": U.cell(name, desc), "st": U.cell(f"{SIMGE[st]} {soz}", c="d-" + st), "ok": r.get("last_ok"), "ms": r.get("ms"), "n": n or None, "err": (r.get("errs") or 0) / n * 100 if n else None, "alt": alt,
                   "job": " · ".join(b.i(j)["title"] for j in D.ALAN.get(k, ())) or "ekran açılınca", "fn": " ".join(D.besler(k)), "msg": r.get("msg") if a else "", "_o": (-a, tr.fold(name))})
    hs.sort(key=lambda x: x["_o"])
    js = []
    for j in sorted(b.isler.values(), key=lambda j: (not j["running"], j["status"] != "hata", -(j["last_end"] or 0))):
        kotu, yari = j["status"] == "hata", j["status"] == "çalışıyor" and not j["running"]
        js.append({"t": j["title"], "st": U.cell("○ sürüyor" if j["running"] else f"▲ hata, {j['fails']} kez" if kotu else "● tamam" if j["status"] == "tamam" else "○ yarıda kaldı" if yari else "○ " + j["status"], c="d-gri" if j["running"] else "d-sari" if kotu else "d-yesil" if j["status"] == "tamam" else "d-gri"),
                   "p": f"%{j['progress'] * 100:.0f} {j['note'] or ''}" if j["running"] and j["progress"] is not None else _binlik((j["msg"] or "")[:160]), "every": D.sure(j["every"]), "last": j["last_ok"], "next": j["next_run"], "_": " ",
                   "_act": [{"label": "çalıştır", "do": "job", "body": {"name": j["name"]}}] if not j["running"] else []})
    t = mdb.tuples("SELECT COUNT(*),MIN(d),MAX(d) FROM files WHERE src='thb' AND status='ok'")[0]
    fz, eq = mdb.val("SELECT COUNT(*) FROM fin_state WHERE last_ok>0", default=0), mdb.val("SELECT COUNT(*) FROM inst WHERE kind='EQ' AND active=1", default=0)
    kp = mdb.tuples("SELECT COUNT(*),MIN(d) FROM kap")[0]
    out = [U.tiles([("Borsa bülteni", t[2], "date", f"{tr.fmt(t[0], 0)} gün, {tr.day(t[1]) if t[1] else '–'} tarihinden beri", "str"), ("Mali tablo", fz, "int", f"{tr.fmt(eq, 0)} hisseden", "str"), ("KAP bildirimi", kp[0], "int", f"{tr.day(kp[1])} tarihinden beri" if kp[1] else None, "str"),
                    ("Veri boyutu", sum(f.stat().st_size for f in paths.DATA.glob("*.db*")) / 1048576, "n0", "MB, data/ klasöründe", "str"), ("Dünya enstrümanı", mdb.val("SELECT COUNT(*) FROM inst WHERE kind IN ('W','FX','CMD','RT','CRY','US','INT') AND active=1"), "int"), ("Sürüm", VERSION, "str", f"Python {platform.python_version()}", "str")]),
           U.table("Kaynaklar", [U.col("src", "Kaynak"), U.col("st", "Durum", tip="● yanıt veriyor, ▲ son deneme başarısız, ■ üst üste başarısız ya da reddediyor, ○ hiç denenmedi"), U.col("ok", "Son başarılı", "dt"), U.col("ms", "Yanıt, ms", "int", tip="Yanıtın gelmesine kadar geçen süre, son isteklerin ortalaması"), U.col("n", "İstek", "int"), U.col("err", "Hata oranı", "pc"),
                                 U.col("msg", "Son hata", "str", w="wide") if any(x["msg"] for x in hs) else None, U.col("job", "Hangi işle alınır", "str", w="wide", nm=True), U.col("fn", "Beslediği ekranlar", "str", w="wide", nm=True), U.col("alt", "Yerine geçen", nm=True, tip="Kaynak yanıt vermezse kullanılan ikinci kaynak")], hs, search=False, limit=80),
           U.table("Arka plan işleri", [U.col("t", "İş"), U.col("st", "Durum"), U.col("p", "Son sonuç", "str", w="wide"), U.col("every", "Sıklık", tip="Piyasa kapalıyken iki çalışma arasındaki süre"), U.col("last", "Son başarılı", "dt"), U.col("next", "Sıradaki", "dt"), U.col("_", "", "str")], js, search=False, limit=80, csv=False)]
    for d in (mdb, udb):
        if d.recovered:
            out.insert(0, U.note(d.recovered, "bad"))
    if BROKEN:
        out.insert(0, U.note("Şu ekran dosyaları yüklenemedi, içlerindeki fonksiyonlar listede yok: " + "; ".join(f"{k}.py ({v})" for k, v in BROKEN.items()), "bad"))
    ks = mdb.rows("SELECT at,src,key,reason FROM quarantine ORDER BY at DESC LIMIT 100")
    out.append(U.table("Karantina: kurala uymayan kayıtlar", [U.col("at", "Zaman", "dt"), U.col("src", "Kaynak"), U.col("key", "Kayıt"), U.col("reason", "Neden", "str", w="wide")], ks, limit=15, search=False, empty="Karantinada kayıt yok"))
    return out


# --- şimdi dene --------------------------------------------------------------------------------------------------------------
def _sakla(k: str, f: Callable, src: str) -> Callable:
    """Sınama isteğinin yanıtı ekranın önbelleğine yazılır; boşa istek olmaz."""
    return lambda: cache.write(k, f(), src)


def _doldur() -> Dict[str, Tuple[Callable, bool]]:
    from ..model import makro
    from ..sources import crypto, world
    return {"imf": (_sakla("imf:NGDP_RPCH", lambda: world.imf("NGDP_RPCH"), "IMF WEO"), False), "wb": (lambda: world.worldbank("TUR", "NY.GDP.MKTP.CD", 5), False),
            "ppk": (_sakla("tcmb:takvim", makro.ppk_takvim, "TCMB"), True), "kripto_deger": (_sakla("crypto:global", crypto.global_stats, "CoinGecko"), True)}


D.DENE.update(_doldur())
_kilit = threading.Lock()
_tur = {"surer": False, "i": 0, "n": 0, "ad": "", "not": "", "son": 0.0}
_tek: Dict[str, float] = {}


def _ilerleme() -> dict:
    x = _tur["son"] + ARA - time.time()
    return dict(_tur, bekle=x if 0 < x <= ARA else 0)


def _bitti(ad: str, t: float, sure: float) -> bool:
    """İş t anından sonra tamamlandı mı? Öteki pencerede çalışan iş de depodaki kaydından görülür."""
    son = time.time() + sure
    while time.time() < son and not scheduler.stop.is_set():
        r = mdb.row("SELECT last_end,status FROM jobs WHERE name=?", ad)
        if r and (r["last_end"] or 0) >= t:
            return r["status"] == "tamam"
        time.sleep(0.3)
    return False


def _baslat(ads: List[str]) -> List[str]:
    """İşleri başlatır. Veriyi öteki pencere topluyorsa sırası öne alınır."""
    from ..jobs import denetim
    out, baska = [], D.ortam(D.Depo()).mod == "baska"
    for a in ads:
        if a == "ekran":
            denetim.elle.set()
        if baska:
            scheduler.soon(a)
            out.append(a)
        elif scheduler.trigger(a):
            out.append(a)
    return out


def _isler(r: dict) -> List[str]:
    """Satırı yenileyecek işler: gecikenler; hiçbiri gecikmediyse ilki."""
    return r["gecen"] or r["isler"][:1]


def _engel(r: dict) -> str:
    """Kaynak açıkça beklememizi istediyse nedeni. Yalnız yanıtsızlıktan dinlendirilen sunucu, kullanıcı isteyince hemen yeniden denenir."""
    src = r["kaynak"][0] if r["kaynak"] else ""
    k = mdb.row("SELECT kind,fails FROM health WHERE src=?", src) if src else None
    if not k or not k["fails"]:
        return ""
    acik = {x["host"]: x["left"] for x in breaker.open_hosts()}
    left = max((acik.get(x, 0) for x in health.HOSTS.get(src, ())), default=0)
    if left and k["kind"] in D.RET:
        return f"{health.SOURCES.get(src, (src,))[0]} {D.SORUN[k['kind']]}; {D.sure(left)} sonra yeniden denenebilir. Daha erken denemek bekleme süresini uzatır."
    for x in health.HOSTS.get(src, ()):
        if x in acik:
            breaker.reset(x)
    return ""


def _sinanir(r: dict) -> bool:
    """Küçük sınama isteği mi, işin kendisi mi? Veri gecikmişse ve istek onun yalnız bir parçasını yeniliyorsa iş çalışır."""
    return r["id"] in D.DENE and (D.DENE[r["id"]][1] or not r["eski"])


def _sina(r: dict) -> bool:
    bus.publish("job", {"name": "durum:" + r["id"], "title": r["ad"], "p": None, "note": ""})
    ok = False
    try:
        D.DENE[r["id"]][0]()
        ok = True
    except FetchError as e:
        log.info("Durum sınaması %s: %s", r["id"], e.message())
    except Exception:
        log.exception("Durum sınaması %s", r["id"])
    finally:
        bus.publish("job", {"name": "durum:" + r["id"], "title": r["ad"], "done": True, "ok": ok, "note": ""})
    return ok


def _gerekli(v: dict) -> List[dict]:
    """Hepsini dene: yeşil olmayanlar ve bir iki küçük istekle sınanabilenler; az önce alınanlar ve beklemesi istenenler dışarıda."""
    out, isler = [], set()
    for r in sorted(v["satir"], key=lambda r: (r["id"] in ("ekran", "yedek", "kalite"), D.SIRA[r["renk"]])):
        s, ads = D.BY.get(r["id"]), _isler(r)
        if not r["dene"] or r["surer"] or r["id"] != "internet" and ads and set(ads) <= isler:
            continue
        if r["renk"] == D.YESIL and (not (s and s.hafif) or time.time() - (r["son"] or 0) < TAZE):
            continue
        if r["renk"] == D.GRI and r["id"] != "ekran" and any(scheduler.jobs[a].heavy for a in ads if a in scheduler.jobs):         # toplu indirme sırası gelince kendiliğinden başlar
            continue
        if r["grup"] != "Program" and _engel(r):
            continue
        isler.update(ads)
        out.append(r)
    return out


def _sirayla(rs: List[dict]) -> None:
    iyi = 0
    try:
        for i, r in enumerate(rs):
            if scheduler.stop.is_set():
                return
            _tur.update(i=i, ad=r["ad"])
            bus.publish("job", {"name": "durum", "title": "Durum denetimi", "p": i / len(rs), "note": r["ad"]})
            t, ads = time.time(), _isler(r)
            if _sinanir(r):
                iyi += _sina(r)
            else:
                agir = any(scheduler.jobs[a].heavy for a in ads if a in scheduler.jobs)
                ads = _baslat(ads)
                iyi += all([_bitti(a, t, 8 if agir else 25) or scheduler.jobs[a].running for a in ads]) if ads else 1          # uzun süren iş arkada sürer, sıra onu beklemez
            time.sleep(0.5)
        _tur["not"] = f"{len(rs)} denemenin hepsi yanıt verdi" if iyi == len(rs) else f"{len(rs)} denemeden {iyi} tanesi yanıt verdi"
    finally:
        _tur.update(surer=False, son=time.time(), i=len(rs))
        D.unut()
        bus.publish("job", {"name": "durum", "title": "Durum denetimi", "done": True, "ok": True, "note": _tur["not"]})


@action("durum")
def dene(b):
    """Şimdi dene. k: satırın kimliği ya da "hepsi"."""
    k, now = str(b.get("k") or ""), time.time()
    _kayit()
    v = D.bak(1.0)
    r = next((x for x in v["satir"] if x["id"] == k), None)
    if v["mod"] == "cevrimdisi" and (k == "hepsi" or not r or r["grup"] != "Program" or k == "internet"):
        raise UserError("Program çevrimdışı kipte açıldı; kaynaklara istek atılmaz.", hint="Programı olağan biçimde yeniden aç.")
    if k == "hepsi":
        rs = _gerekli(v)
        with _kilit:
            if _tur["surer"]:
                return {"msg": "Denetim zaten sürüyor"}
            x = _tur["son"] + ARA - now
            if 0 < x <= ARA:
                raise UserError(f"Az önce denendi. Kaynakları yormamak için {D.sure(x)} sonra yeniden başlatılabilir.")
            if not rs:
                return {"msg": "Denenecek bir şey yok: kaynakların hepsi son beş dakikada yanıt verdi"}
            _tur.update(surer=True, i=0, n=len(rs), ad=rs[0]["ad"], **{"not": ""})
        threading.Thread(target=_sirayla, args=(rs,), name="durum-dene", daemon=True).start()
        return {"msg": f"{len(rs)} denetim sırayla deneniyor"}
    if not r or not r["dene"]:
        raise UserError(r["neden"] if r and r.get("kapali") else "Bu satır elle denenemez", hint=r["yap"] if r and r.get("kapali") else "")
    x = _tek.get(k, 0) + TEK - now
    if 0 < x <= TEK:
        raise UserError(f"Az önce denendi; {round(x) + 1} saniye sonra yeniden deneyebilirsin.")
    neden = _engel(r) if r["grup"] != "Program" else ""
    if neden:
        raise UserError(neden)
    _tek[k] = now
    if _sinanir(r):
        threading.Thread(target=_sina, args=(r,), name="durum-dene", daemon=True).start()
    elif not _baslat(_isler(r)):
        return {"msg": f"{r['ad']}: zaten sürüyor"}
    return {"msg": f"{r['ad']}: deneniyor"}


@action("job")
def run_job(b):
    if not scheduler.trigger(str(b.get("name"))):
        raise UserError("Bu iş şu an başlatılamadı; zaten sürüyor olabilir")
    return {"msg": "İş sıraya alındı"}

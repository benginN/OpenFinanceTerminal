"""AYAR: görünüm, dil ve saat, açılış, üst şerit, ülke ve borsalar, veri kaynakları, varsayılanlar, favoriler, kısayollar, düzenler, taşıma. Ekranı web/js/panels/ayar.js çizer.

Kaydet düğmesi yoktur: her değişiklik tek başına save()'e gelir, burada denetlenir, saklanır ve açık bütün pencerelere duyurulur.
Biçim denetimi bt/core/settings.py'de; burada sembolün, komutun, borsanın gerçekten var olduğuna bakılır.
"""
from __future__ import annotations

import functools
import os
import threading
from typing import Any, Dict, List, Tuple

from .. import dil
from ..core import bus, cal, health, net, pack, paths, saat, settings, tr
from ..core.db import mdb, udb
from ..core.errors import UserError
from ..core.jobs import scheduler
from ..core.log import log
from ..model import borsa, donuk, ev, expr, inst, quotes
from ..sources import sec
from . import _kaynaksec, _komut, action, fn, lookup
from . import ui as U

BOLUM = [("gorunum", "Görünüm"), ("ana", "Ana ekran"), ("serit", "Üst şerit"), ("borsa", "Ülke ve borsalar"), ("kaynak", "Veri kaynakları"), ("varsayilan", "Varsayılanlar"), ("favori", "Favoriler"), ("kisayol", "Kısayollar"), ("duzen", "Düzenler"), ("tasi", "Taşıma ve erişim")]
# Bölümün "varsayılana dön" düğmesinin sıfırladığı ayarlar
ALAN = {"gorunum": ("saat", "theme", "accent", "font", "density", "colors", "tabs", "yorum", "cols"), "ana": ("start", "start_cmds", "start_layout", "home", "top_tiles", "top_hide"), "serit": ("ribbon", "ribbon_on", "ribbon_speed"), "borsa": ("ulke", "pazar", "borsalar"), "kaynak": ("kapali",),
        "varsayilan": ("currency", "gp_range", "gp_type", "risk_free", "commission_bps", "bond_tax", "quote_seconds", "notify"), "favori": ("favs",), "kisayol": ("keys",), "duzen": ("layouts",)}
# Adında geçmeyen ama o bölümde duran şeyler: "AYAR yedek", "AYAR açılış"
SOZCUK = {"gorunum": "dil saat dilim tema renk", "ana": "acilis kutu", "serit": "fiyat akis", "borsa": "memleket", "varsayilan": "para faiz komisyon stopaj bildirim gosterge", "tasi": "yedek aktar kopya telefon agdan anahtar kapi sifirla yapay zeka mcp"}
SECENEK = {"theme": [("klasik", "Klasik siyah"), ("gece", "Gece mavisi"), ("acik", "Açık")], "density": [("rahat", "Rahat"), ("normal", "Normal"), ("siki", "Sıkı")],
           "colors": [("yesil-kirmizi", "Yeşil artış, kırmızı azalış"), ("mavi-turuncu", "Mavi artış, turuncu azalış (renk körlüğüne uygun)"), ("kirmizi-yesil", "Kırmızı artış, yeşil azalış (Doğu Asya düzeni)")],
           "font": [(str(n), f"{n}" + (" (varsayılan)" if n == settings.DEFAULTS["font"] else "")) for n in range(11, 19)],
           "start": [("son", "Son bıraktığım gibi"), ("ekran", "Seçtiğim ekranlar"), ("duzen", "Kayıtlı düzen")], "ribbon_speed": [("0", "Sabit"), ("1", "Yavaş"), ("2", "Orta"), ("3", "Hızlı")],
           "currency": [("TRY", "TL"), ("USD", "Dolar"), ("EUR", "Avro"), ("ALTIN", "Gram altın"), ("REEL", "Reel TL")], "gp_range": [("1A", "1 ay"), ("3A", "3 ay"), ("6A", "6 ay"), ("1Y", "1 yıl"), ("3Y", "3 yıl"), ("5Y", "5 yıl"), ("Tümü", "Tümü")],
           "gp_type": [("mum", "Mum"), ("cizgi", "Çizgi"), ("alan", "Alan"), ("ha", "Heikin Ashi")], "risk_free": [("ULKE", "Ülkenin kısa vadeli faizi"), ("TLREF", "TLREF (Türkiye, gecelik)"), ("POLITIKA", "TCMB politika faizi")]}
SINIR = {"sec_ad": "Bu bir e-posta adresine benzemiyor", "bond_tax": "Stopaj yüzde 0 ile 50 arasında olmalı", "commission_bps": "Komisyon 0 ile 500 baz puan arasında olmalı", "port": "Kapı numarası 1024 ile 65535 arasında olmalı", "font": "Yazı boyu 10 ile 20 arasında olmalı",
         "quote_seconds": "Kotasyon aralığı en az 60 saniye olmalı"}


def _p(fn_: str, s: str = "", l: int = 0) -> dict:
    return {"st": {"fn": fn_, "s": s, "a": "", "l": l, "p": {}}}


def _yan(*c: dict, k: str = "h", w: tuple = ()) -> dict:
    return {"k": k, "w": list(w) or [1] * len(c), "c": list(c)}


def ornek() -> List[dict]:
    """Örnek düzenler: kullanıcının ülkesinin hissesiyle. Kullanıcınınkiler gibi değiştirilir ve silinir."""
    e, s = ev.ev(), ev.hisse()["sym"]
    haber = "KAP" if e.bist else "N"                       # KAP yalnız Borsa İstanbul'dadır
    return [{"n": "Sabah turu", "t": _yan(_yan(_p("GUN"), _p("MON"), k="v", w=(3, 2)), _yan(_p("ECO"), _p(haber), k="v"))},
            {"n": "Tek hisse", "t": _yan(_p("DES", s, 1), _yan(_p("GP", s, 1), _yan(_p(haber, s, 1), _p("FA", s, 1)), k="v", w=(3, 2)))},
            {"n": "Dünya", "t": _yan(_p("WEI"), _yan(_p("BORS"), _yan(_p("FX"), _p("EMT")), k="v"))},
            {"n": "Portföy", "t": _yan(_p("PORT"), _yan(_p("MON"), _p("ALRT"), k="v"), w=(3, 2))}]


def layouts() -> List[dict]:
    v = settings.get("layouts")
    return [dict(x, n=dil.t(x["n"])) for x in ornek()] if v is None else v


def ribbon() -> List[str]:
    """Üst şeritte gösterilecek semboller: kullanıcının seçtikleri, yoksa ülkesininkiler; gizliyse hiç kotasyon istenmez."""
    v = settings.get("ribbon")
    return [] if not settings.get("ribbon_on") else ev.serit() if v is None else v


def view() -> dict:
    """Arayüzün kullandığı ayarlar: gizliler maskeli, örnek düzenler, hazır renkler, yazılan saatin çizelgesi ve ülke dahil."""
    e, h = ev.ev(), ev.hisse()
    return dil.HamSoz(settings.public(), layouts=layouts(), accents={k: (dil.t(a), *b) for k, (a, *b) in settings.ACCENTS.items()}, zone=saat.gorunum(),
                      ev={"id": e.id, "ad": dil.t(e.ad), "secildi": ev.secildi(), "sym": h["sym"], "hisse": h["code"], "sirket": dil.Ham(_komut.gundelik_ad(h["sym"], h["name"] or "", h["code"]))})


# --- denetim ----------------------------------------------------------------------------------------------------------------
def _short(t: str) -> str:
    """Gösterilen yazım: tür öneki atılır, EQ:THYAO GP → THYAO GP"""
    f, s, a = _komut.parse(t)
    s = s if expr.is_expr(s or "") else (s or "").rpartition(":")[2]
    return " ".join(x for x in (s, "" if f == "DES" and s else f, a) if x) or t


def command(t: Any) -> str:
    """Yazılan komutun açık hali: "garanti grafiği" → EQ:GARAN GP. Açılamayan komut kaydedilmez."""
    t = " ".join(str(t or "").split())
    if not t:
        raise UserError("Komut boş olamaz", hint="Örnek: THYAO GP, MOST, garanti grafiği")
    q = _komut.solve(t)
    if "msg" in q:
        near = [x["code"] for x in q["items"] if x["code"] != "HELP"][:3]
        raise UserError(q["msg"], hint="Bunu mu demek istedin? " + ", ".join(near) if near else q["hint"])
    out = " ".join(x for x in (q["s"], q["fn"], q["a"]) if x)
    p = _komut.parse(out)
    return out if (p[0], p[1] or "", p[2]) == (q["fn"], q["s"], q["a"]) else t


def symbol(t: Any) -> str:
    t = str(t or "").strip()
    if expr.is_expr(t):
        expr.parse(t)
        return t
    return inst.resolve(t)["sym"]


def _each(k: str, v: Any, f) -> list:
    """Yalnız yeni eklenen öğe denetlenir: sonradan işlemden kalkan bir sembol listenin geri kalanını değiştirmeye engel olmasın."""
    old = set(settings.get(k) or ())
    if not isinstance(v, (list, tuple)):
        raise UserError("Liste bekleniyordu")
    return list(dict.fromkeys(x if x in old else f(x) for x in v))


def _clash(n: str) -> Tuple[str, str]:
    """(engel, uyarı): kısayol adı bir ekranın koduysa kullanılamaz; komut satırında başka bir şey açıyorsa (sembol, söz) kullanılır ama uyarılır."""
    f = lookup(n)
    if f:
        return f"“{n}” zaten {f.code} ({f.title}) ekranını açıyor. Başka bir ad seç.", ""
    if tr.fold(n).split()[0] == "duzen" and " " in n.strip():
        return "“düzen …” kayıtlı düzenleri açar. Başka bir ad seç.", ""
    q = _komut.solve(n)
    return "", "" if "msg" in q else f"“{n}” yazınca {_short(' '.join(x for x in (q['s'], q['fn'], q['a']) if x))} açılıyordu; artık senin kısayolun açılır."


def _favs(v: Any) -> list:
    old = {f["c"] for f in settings.get("favs")}
    return [dict(f, c=f["c"] if f["c"] in old else command(f["c"])) for f in settings.shape("favs", v)] if v else []


def _keys(v: Any) -> list:
    was = settings.get("keys")
    old, names, out = {c for x in was for c in x["c"]}, {tr.fold(x["n"]) for x in was}, []
    for x in v if isinstance(v, list) else ():
        n, k = " ".join(str(x.get("n") or "").split()), str(x.get("k") or "")
        c = [q if q in old else command(q) for q in x.get("c") or ()]
        if not c:
            raise UserError("Kısayolun en az bir komutu olmalı", hint="Örnek: TOP; GUN; MON; PORT")
        if len(c) > settings.PANELS:
            raise UserError(f"Bir kısayol en çok {settings.PANELS} ekran açabilir")
        if not (n or k):
            raise UserError("Kısayola bir ad ya da tuş ver", hint="Örnek: sabah")
        if n and tr.fold(n) not in names and _clash(n)[0]:
            raise UserError(_clash(n)[0])
        if k and k not in settings.KEYS:
            raise UserError("Bu tuş kullanılamaz", hint="Tarayıcının ya da programın kendi kısayolu.")
        for y in out:
            if n and tr.fold(y["n"]) == tr.fold(n):
                raise UserError(f"“{n}” adında bir kısayol zaten var")
            if k and y["k"] == k:
                raise UserError(f"Bu tuş “{y['n'] or _short(y['c'][0])}” kısayolunda kullanılıyor")
        out.append({"n": n, "k": k, "c": c})
    return out


def _layouts(v: Any) -> Any:
    if v is None:
        return None
    out = settings.shape("layouts", v)
    if len(out) < len(v):
        raise UserError("Bu adda bir düzen zaten var" if len({tr.fold(str(x.get("n"))) for x in v}) < len(v) else "Düzen kaydedilemedi: adı ya da panelleri eksik")
    return out


def prep(k: str, v: Any) -> Any:
    """Arayüzden gelen değerin saklanacak hali; geçersizse nedenini söyleyen UserError."""
    d = settings.DEFAULTS[k]
    if isinstance(v, list) and len(v) > settings.MAX.get(k, len(v)):
        raise UserError(f"Burada en çok {settings.MAX[k]} öğe olabilir")
    if k in ("top_tiles", "ribbon"):
        return None if v is None else _each(k, v, symbol)
    if k == "start_cmds":
        return _each(k, v, command)
    if k in ("favs", "keys", "layouts"):
        return {"favs": _favs, "keys": _keys, "layouts": _layouts}[k](v)
    if k == "cols":                                    # yalnız değişen tablolar gelir; None: o tablonun seçimi silinir
        return {a: b for a, b in dict(settings.get("cols"), **(v if isinstance(v, dict) else {})).items() if b}
    if k == "home":
        return command(v)
    if k == "ulke" and v and not ev.of(str(v)):
        raise UserError("Bu ülke listede yok", hint="BORS ekranındaki ülkelerden biri olmalı.")
    if k in ("pazar", "borsalar"):
        return ",".join(borsa.need(str(x)).id for x in (v if isinstance(v, list) else [v] if v else ()) if k == "pazar" or x != "TR")
    if isinstance(d, (int, float)) and not isinstance(d, bool):
        v = tr.num_in(v)
        if v is None:
            raise UserError("Sayı bekleniyordu")
    return v


def store(b: Dict[str, Any]) -> Dict[str, Any]:
    """Önce hepsi denetlenir, sonra yazılır: biri geçersizse hiçbiri değişmez. Dönen: eski değerler."""
    new = {}
    for k, v in b.items():
        if k not in settings.DEFAULTS or k in settings.SECRET and v == "•••":
            continue
        try:
            new[k] = settings.shape(k, prep(k, v))
        except ValueError:
            raise UserError(SINIR.get(k, "Bu değer kaydedilemedi"), hint="Daha sık istek kaynağı gereksiz yorar; veri zaten 15 dakika gecikmeli." if k == "quote_seconds" else "")
    names = [x["n"] for x in (layouts() if new.get("layouts") is None else new["layouts"])] + [""]
    if new.get("start_layout", "") not in names:
        raise UserError(f"“{new['start_layout']}” adında bir düzen yok")
    old = {k: settings.get(k) for k in new}
    for k, v in new.items():
        settings.set(k, v)
    if new.get("sec_ad", old.get("sec_ad")) != old.get("sec_ad"):
        sec.serbest()
    if settings.get("start_layout") not in names:              # açılışta seçili düzen silindi
        settings.set("start_layout", "")
    return {k: v for k, v in old.items() if k not in settings.SECRET}


def _done(old: dict, **kw) -> dict:
    bus.publish("user", {"action": "settings"})
    return dict({"s": view(), "old": old}, **kw)


def _writes(f):
    """Ayar yazan işlem. Kullanıcının yeniden açtığı kaynağın "kapalı" diye geçilmiş işleri sıradaki saatlerini beklemez."""
    @functools.wraps(f)
    def g(b):
        was = settings.get("kapali").split()
        r = f(b)
        if not set(was) <= set(settings.get("kapali").split()):
            for n in mdb.col("SELECT name FROM jobs WHERE status='kapalı'"):
                scheduler.soon(n)
        return r
    return g


# --- işlemler ---------------------------------------------------------------------------------------------------------------
@action("settings")
@_writes
def save(b):
    warn = ""
    if "keys" in b:
        was = {tr.fold(x["n"]) for x in settings.get("keys")}
        warn = " ".join(w for w in (_clash(x["n"])[1] for x in b["keys"] or () if x.get("n") and tr.fold(x["n"]) not in was) if w)
    return _done(store(b), warn=warn)


@action("ayar_sifirla")
@_writes
def reset(b):
    """b: bölüm. Verilmezse bütün kişisel ayarlar; dile, anahtarlara, ağ ayarlarına ve açık sekmelere dokunmaz. Dönen old ile geri alınır."""
    k = b.get("b")
    ks = list(ALAN[k]) if k in ALAN else [x for x in settings.DEFAULTS if x not in settings.MACHINE and x != "lang"]
    old = {x: settings.get(x) for x in ks}
    if k in (None, "", "varsayilan"):
        old["gp.ind"] = settings.load("gp.ind") or ""
        settings.put("gp.ind", "")
    settings.reset(ks)
    return _done(old, msg=(dict(BOLUM)[k] + " bölümü" if k in ALAN else "Bütün kişisel ayarlar") + " varsayılana döndü")


@action("ayar_geri")
@_writes
def undo(b):
    """Sıfırlamadan ya da içe almadan önceki değerler; daha önce denetlenip saklanmış oldukları için yalnız biçimlerine bakılır."""
    apply(b.get("old") or {})
    return _done({}, msg="Geri alındı")


def apply(v: Dict[str, Any]) -> List[str]:
    """Biçimi geçerli olanları yazar; atlananları döndürür."""
    bad = []
    for k, x in v.items():
        if k == "gp.ind":
            settings.put(k, str(x or "")[:500])
            continue
        try:
            if k in settings.MACHINE:
                raise KeyError(k)
            settings.set(k, x)
        except settings.BAD:
            bad.append(str(k)[:40])
    return bad


@action("ayar_aktar")
def export(b):
    """Tek dosyalık kişisel ayarlar ve dondurulmuş listeler. Portföy, notlar, alarmlar, izleme listeleri, anahtarlar ve ağ ayarları girmez."""
    s = {k: settings.get(k) for k in settings.DEFAULTS if k not in settings.MACHINE}
    return {"name": f"terminal-ayarlari-{cal.now().date().isoformat()}.json", "file": {"bt": "ayarlar", "v": 1, "at": cal.now().isoformat(timespec="seconds"), "set": dict(s, **{"gp.ind": settings.load("gp.ind") or ""}), "donuk": donuk.disari()}}


@action("ayar_al")
@_writes
def import_(b):
    f = b.get("file")
    v = f.get("set") if isinstance(f, dict) and f.get("bt") == "ayarlar" else None
    if not isinstance(v, dict):
        raise UserError("Bu dosya bir ayar dosyası değil", hint="“Dosyaya aktar” düğmesinin verdiği terminal-ayarlari-….json dosyasını seç.")
    old = dict({k: settings.get(k) for k in v if k in settings.DEFAULTS and k not in settings.MACHINE}, **({"gp.ind": settings.load("gp.ind") or ""} if "gp.ind" in v else {}))
    bad, n = apply(v), donuk.iceri(f.get("donuk"))
    return _done(old, msg=f"{len(v) - len(bad)} ayar alındı" + (f"; tanınmayan {len(bad)} ayar atlandı: {', '.join(bad[:5])}" if bad else "") + (f" · {n} dondurulmuş liste eklendi" if n else ""))


@action("saat")
def dilim(b):
    """Tarayıcının saat dilimi ve o dilimin saat değişiklikleri."""
    try:
        saat.kur(b.get("ad"), b.get("g"))
    except (ValueError, TypeError):
        raise UserError("Saat dilimi okunamadı")
    return {"zone": saat.gorunum()}


@action("lankey")
def lan_key(b):
    net.key(new=True)
    return {"msg": "Yeni bağlantı anahtarı üretildi. Bağlı cihazlar yeniden anahtar isteyecek."}


_packing = threading.Lock()


@action("pack")
def do_pack(b):
    if not _packing.acquire(blocking=False):
        raise UserError("Kopya zaten hazırlanıyor")

    def go():
        try:
            p = pack.build(bool(b.get("personal")), bool(b.get("market")))
            bus.publish("toast", {"msg": f"Kopya hazır: {p}", "tone": "good"})
            bus.publish("user", {"action": "pack"})
        except Exception as e:
            log.exception("Kopya hazırlanamadı")
            bus.publish("toast", {"msg": f"Kopya hazırlanamadı: {e}", "tone": "bad"})
        finally:
            _packing.release()
    threading.Thread(target=go, daemon=True, name="kopya").start()
    return {"msg": "Kopya hazırlanıyor; bitince haber verilecek"}


@action("restore")
def restore(b):
    f = paths.BACKUP / os.path.basename(str(b.get("file") or ""))
    if not f.is_file() or not f.name.startswith("user-"):
        raise UserError("Yedek dosyası bulunamadı")
    old = udb.restore(f)
    inst.clear()
    bus.publish("user", {"action": "restore"})
    return {"msg": f"{f.name} geri yüklendi. Önceki hâlin {old.name} adıyla duruyor, istersen ona dönebilirsin."}


# --- ekran ------------------------------------------------------------------------------------------------------------------
def _sym_row(s: str) -> dict:
    r = None if expr.is_expr(s) else inst.find(s)
    return {"c": s, "n": r["code"] if r else s, "d": f"{r['name']} · {inst.KINDS.get(r['kind'], '')}" if r else "İfade" if expr.is_expr(s) else "Artık bulunamıyor"}


def _cmd_row(t: str) -> dict:
    x = _komut.row(t)
    return {"c": t, "n": _short(t), "d": x["name"]}


def _tasi(s: dict) -> dict:
    last = max(pack.OUT.glob("*.zip"), key=lambda p: p.stat().st_mtime, default=None)
    yedek = [(x.name, x.name) for x in sorted(paths.BACKUP.glob("user-*.db"), reverse=True)]
    forms = [U.form("pack", [{"id": "personal", "label": "Kişisel kayıtlarım da girsin (portföy, notlar, alarmlar, ayarlar, anahtarlar)", "type": "check", "value": True}, {"id": "market", "label": "Piyasa verisi de girsin (girmezse öteki bilgisayar baştan indirir)", "type": "check", "value": True}],
                    "Kopya hazırla", title="Başka bilgisayara taşı",
                    note=f"Tek zip dosyası hazırlanır: {pack.OUT}. Öteki bilgisayarda aç ve start dosyasını çalıştır. Program açıkken klasörü elle kopyalama; önce kapat ya da bu düğmeyi kullan. Kopya kendi öteki bilgisayarın içindir: internete koyma, başkasına verme. Birine programı vermek için iki kutuyu da boşalt." + (f" Son kopya: {last.name}, {last.stat().st_size / 1048576:.0f} MB." if last else "")),
             U.form("restore", [{"id": "file", "label": "Yedek dosyası", "type": "select", "options": yedek or [("", "henüz yedek yok")]}], "Geri yükle", title="Kişisel veri yedekleri", off=not yedek,
                    note=f"Portföy, notlar, alarmlar ve ayarlar her gün data/yedek altına kopyalanır. Son 14 günün, son 12 ayın her birinin ilk yedeği ve en dolu yedek saklanır. Konum: {paths.BACKUP}")]
    lan = U.form("lankey", [], "Yeni anahtar üret", title="Ağdan bağlan",
                 note=(f"Başka cihazda bu sayfanın adresini aç ve anahtarı gir: {net.key()}." if net.sunucu() else f"Telefonda ya da öteki bilgisayarda bir kez şu adresi aç: {net.url(s['port'])}  Elle girmek istersen anahtar: {net.key()}.") + " Yeni anahtar üretirsen bağlı bütün cihazlar yeniden anahtar ister.") if s["lan"] or net.sunucu() else None
    return {"forms": forms, "lan": lan}


def _bolum(ws: List[str]) -> str:
    """Komutun yanına yazılan sözcüklerin gösterdiği bölüm: bölüm adından bir sözcük ya da SOZCUK'tan biri yeter."""
    w = [_komut._stems(tr.fold(x)) for x in ws]
    return next((k for k, ad in BOLUM if any(a & _komut._stems(x) for x in f"{tr.fold(ad)} {SOZCUK.get(k, '')}".split() if x != "ve" for a in w)), BOLUM[0][0])


@fn("AYAR", "Ayarlar", "Sistem", alias=("SETTINGS", "SET", "KISISELLESTIR", "OZELLESTIR", "TERCIHLER"), topics=("user",), desc="Kişiselleştirme: tema ve renkler, açılış, üst şerit, izlenen borsalar, favoriler, kısayollar, kayıtlı düzenler, taşıma ve erişim", ex="AYAR favoriler")
def ayar(c):
    """Her değişiklik hemen uygulanır ve saklanır. Bölümün başındaki düğme yalnız o bölümü varsayılana döndürür; sonra geri alınabilir."""
    from .piyasa import PARCA
    b = c.opt("b", "", BOLUM, _bolum(c.args), type="seg")          # ondan fazla seçenek açılır listeye döner; burada bölümler hep görünsün
    s = view()
    d: Dict[str, Any] = {"b": b, "s": s, "ops": dict(SECENEK, lang=[(k, dil.Ham(dil.BICIM[k]["ad"])) for k in dil.diller()]), "def": {k: settings.default(k) for k in ALAN.get(b, ())}, "changed": [k for k in ALAN.get(b, ()) if settings.get(k) != settings.default(k)]}
    if b == "gorunum":
        d["ornek"] = [{"n": q["name"], "px": q["px"], "pct": q["pct"], "dec": q["dec"]} for q in quotes.many(["IDX:XU100", "IDX:XBANK", "EQ:THYAO", "EQ:GARAN", "FX:USDTRY"])]
        d["cols"] = [{"k": k, "t": v["t"], "fn": k.partition("|")[0], "f": getattr(lookup(k.partition("|")[0]), "title", ""), "h": len(v["h"])} for k, v in sorted(s["cols"].items())]
    elif b == "ana":
        d.update(tiles=[_sym_row(x) for x in (ev.kutular() if s["top_tiles"] is None else s["top_tiles"])], cmds=[_cmd_row(x) for x in s["start_cmds"]], home=_cmd_row(s["home"]), parts=PARCA)
    elif b == "serit":
        d["syms"] = [_sym_row(x) for x in (ev.serit() if s["ribbon"] is None else s["ribbon"])]
    elif b == "borsa":
        d["borsa"] = [{"id": x.id, "u": x.country, "n": x.name, "r": x.region, "ev": ev.of(x.id) is not None} for x in borsa.every()]
    elif b == "kaynak":
        d["kaynak"] = _kaynaksec.satirlar()
    elif b == "varsayilan":
        from .grafik import catalog
        ind = settings.load("gp.ind") or ""
        ad = {x["code"]: x["name"] for x in catalog()}
        d["ind"] = ", ".join(ad.get(x.partition(":")[0], x.partition(":")[0]) + (" " + x.partition(":")[2].replace(":", ", ") if ":" in x else "") for x in ind.split(",") if x)
        d["changed"] += ["gp.ind"] if ind else []
    elif b == "favori":
        d["rows"] = [_cmd_row(f["c"]) for f in s["favs"]]
    elif b == "kisayol":
        d.update(rows=[{"c": [_cmd_row(x) for x in k["c"]], "w": next(filter(None, _clash(k["n"])), "") if k["n"] else ""} for k in s["keys"]], tus=settings.KEYS)
    elif b == "tasi":
        d.update(_tasi(s))
    c.sub = dict(BOLUM)[b]
    return U.custom("ayar", d)

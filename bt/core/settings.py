"""Kullanıcı ayarları. Anahtarlar user.db içinde durur, arayüze ve günlüğe açık yazılmaz.

Saklanan değer bozulmuş ya da başka bir sürümden kalmış olabilir. get() yalnız geçerli değeri verir, ötekinde varsayılana döner;
listede tanınmayan öğe atılır, kalanı durur. Böylece tek bozuk kayıt programı açılmaz hale getirmez. Burada yalnız biçim denetlenir;
sembolün, ekranın, borsanın gerçekten var olduğuna kaydeden ekran (bt/fn/ayar.py) bakar.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import sqlite3
import time
from typing import Any, Callable, Dict, Iterable, List

from . import tr
from .db import udb

DEFAULTS: Dict[str, Any] = {
    "port": 8787,
    "lang": "en",              # arayüz dili: bt/dil içindeki dosyalardan biri. BT_LANG ortam değişkeni varsayılanı değiştirir
    "ulke": "",                # kullanıcının ülkesi (config/borsalar.csv kodu); boş: daha seçilmedi. Para, endeks, enflasyon ve saat buradan gelir: bt/model/ev.py
    "saat": "",                # ekranda yazan saatler: boş tarayıcının saat dilimi, "borsa" ülkenin borsasının saati ya da bir dilim adı (Asia/Tokyo): bt/core/saat.py
    "lan": False,              # True: ev ağından erişim
    "theme": "klasik",
    "accent": "",              # vurgu rengi: boş = temanın kendi rengi, hazır rengin adı ya da #rrggbb
    "font": 13,
    "density": "normal",       # tabloda satır sıklığı
    "tabs": True,              # her ekranın üstünde bağlı ekranların satırı: web/js/ui/yol.js
    "colors": "yesil-kirmizi",
    "currency": "TRY",         # bu, pazar, borsalar ve risk_free seçilmemişse ülkeden gelir (ULKEDEN); buradakiler Türkiye'ninkidir
    "home": "TOP",
    "start": "son",            # açılışta: son bırakılan | ekran (start_cmds) | duzen (start_layout)
    "start_cmds": ["TOP"],
    "start_layout": "",
    "top_tiles": None,         # TOP'un üst kutuları; None: programın kendi listesi, boş liste: hiç kutu yok
    "top_hide": [],            # TOP'ta gizlenen bölümler
    "ribbon": None,            # üst şeritteki semboller; None: programın kendi listesi
    "ribbon_on": False,        # üst çubukta akan fiyatlar
    "yorum": False,            # True: "ucuz mu, sağlam mı" gibi kurala bağlı yanıtlar ve günün cümleleri de yazılır; program normalde yalnız veriyi gösterir
    "ribbon_speed": 0,         # 0 sabit durur, 1–3 giderek hızlanan akış
    "pazar": "TR",             # borsa seçilebilen ekranların açılıştaki borsası
    "borsalar": "US",          # izlenen yurt dışı borsalar: verileri önce iner, listelerde üstte durur
    "gp_range": "1Y",
    "gp_type": "mum",
    "quote_seconds": 300,      # seans içinde kotasyon yenileme
    "history_from": 20151130,  # BIST geçmişi nereye kadar insin
    "kap_days": 365,
    "commission_bps": 10.0,    # portföy ve strateji testi varsayılanı
    "bond_tax": 0.0,           # tahvil kuponunda stopaj, %: 22.12.2021–31.12.2026 arasında alınan devlet tahvilinde sıfır; Eurobond'da hiç yok
    "risk_free": "TLREF",
    "evds_key": "",
    "sec_ad": "",              # kullanıcının sec.gov'a bildirdiği iletişim adresi; yalnız o kuruma gider (bt/sources/sec.py)
    "kapali": "",              # kapalı duran veri kaynakları, config/kaynaklar.csv kodlarıyla: "yahoo isy". Yeni kurulumda varsayılanı kaynak.varsayilan() verir
    "kaynak_onay": "",         # ilk açılıştaki kaynak seçimi: "bekliyor", "eski" (seçimden önceki kullanıcı) ya da günü ve metnin sürümü: "20261227/1"
    "ai_portfoy": False,       # True: yapay zekâ araçları (bt/yz.py) portföyü, işlemleri, notları, alarmları ve izleme listelerini de okur
    "notify": True,
    "favs": [],                # [{c: komut, n: görünen ad, p: denetimlerin değerleri}]
    "keys": [],                # [{n: ad, k: tuş, c: [komut…]}]
    "layouts": None,           # [{n: ad, t: panel ağacı}]; None: programın örnek düzenleri
    "cols": {},                # {"EKRAN|tablo": {h: gizli sütunlar, o: sıra, t: tablonun adı}}
}
SECRET = {"evds_key"}
MACHINE = {"port", "lan", "history_from", "kap_days", "sec_ad", "ai_portfoy", "kaynak_onay"} | SECRET          # bu bilgisayara ait: dışa aktarılmaz, "hepsini sıfırla" dokunmaz; alınan ayar dosyası da açamaz
ULKEDEN = ("pazar", "currency", "borsalar", "risk_free")                # kullanıcı seçmediyse ülkesinin değeri geçerlidir: bt/model/ev.py varsayilan()
# Hazır vurgu renkleri: ad, koyu temalardaki ton, açık temadaki ton. Hepsinin bütün zeminlerde yazı olarak kontrastı en az 4,5:1 (tests/test_kisisel.py hesaplar).
ACCENTS = {"turuncu": ("Turuncu", "#ff9f1a", "#9c4e00"), "sari": ("Sarı", "#f0d043", "#735b00"), "camgobegi": ("Camgöbeği", "#38d1c4", "#006b64"), "mavi": ("Mavi", "#7fb4ff", "#0b57b5"),
           "mor": ("Mor", "#bca4ff", "#6a3bd1"), "pembe": ("Pembe", "#ff93c9", "#ad1f6b"), "gumus": ("Gümüş", "#d6d6d6", "#404040")}
# Tarayıcıların ve programın kendi kullandıkları dışında kalan tuşlar: Alt+D E F adres ve menü, Alt+B H S T V Firefox menüleri, Alt+N sonraki panel; F1 F3 F5–F7 F9–F12 tarayıcının
KEYS = tuple("alt+" + x for x in "acgijklmopqruwxyz") + ("f2", "f8")
PANELS = 12                    # bir sekmede en çok panel (web/js/ui/ws.js)
MAX = {"favs": 60, "keys": 60, "layouts": 40, "top_tiles": 40, "ribbon": 40, "start_cmds": PANELS, "top_hide": 40}
CHOICE = {"theme": ("klasik", "gece", "acik"), "density": ("rahat", "normal", "siki"), "colors": ("yesil-kirmizi", "mavi-turuncu", "kirmizi-yesil"), "currency": ("TRY", "USD", "EUR", "ALTIN", "REEL"), "start": ("son", "ekran", "duzen"),
          "ribbon_speed": (0, 1, 2, 3), "gp_range": ("1A", "3A", "6A", "1Y", "3Y", "5Y", "Tümü"), "gp_type": ("mum", "cizgi", "alan", "ha"), "risk_free": ("TLREF", "POLITIKA", "ULKE")}
RANGE = {"port": (1024, 65535), "font": (10, 20), "quote_seconds": (60, 86400), "history_from": (19880101, 20991231), "kap_days": (1, 3660), "commission_bps": (0, 500), "bond_tax": (0, 50)}


# --- biçim denetimi: geçerli değeri döndürür, düzeltilemeyende ValueError ---------------------------------------------------
def _text(v: Any, n: int, empty: bool = False) -> str:
    if not isinstance(v, str) or not (v.strip() or empty):
        raise ValueError("metin değil")
    return " ".join(v.split())[:n]


def _list(v: Any, one: Callable[[Any], Any], n: int, key: Callable[[Any], Any] = lambda x: x) -> list:
    """Tanınmayan ve yinelenen öğe atılır; değer liste değilse hepsi geçersizdir."""
    if not isinstance(v, (list, tuple)):
        raise ValueError("liste değil")
    out: Dict[Any, Any] = {}
    for x in v:
        try:
            y = one(x)
            out.setdefault(key(y), y)
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
    if v and not out:
        raise ValueError("tanınan öğe yok")          # boş liste kullanıcının seçimidir, hepsi bozuk olan liste değildir
    return list(out.values())[:n]


def _params(v: Any) -> Dict[str, str]:
    """Ekran denetimlerinin değerleri; adres çubuğundaki gibi hep metindir."""
    return {str(k)[:24]: ("1" if x is True else "0" if x is False else str(x))[:2000] for k, x in list((v if isinstance(v, dict) else {}).items())[:40] if isinstance(x, (str, int, float))}


def _state(v: dict) -> dict:
    return {"fn": _text(v["fn"], 12), "s": _text(v.get("s") or "", 200, True), "a": _text(v.get("a") or "", 400, True), "l": v["l"] if v.get("l") in (1, 2, 3, 4) else 0, "p": _params(v.get("p"))}


def node(v: Any, left: List[int]) -> dict:
    """Panel ağacı: yaprakta bir ekran, dalda yan yana (h) ya da alt alta (v) panel grupları. left: daha kaç panel sığar."""
    if isinstance(v.get("st"), dict):
        left[0] -= 1
        if left[0] < 0:
            raise ValueError("çok panel")
        return {"st": _state(v["st"])}
    c, w = v["c"], v.get("w")
    if not isinstance(c, list) or not 1 <= len(c) <= PANELS:
        raise ValueError("boş dal")
    if len(c) == 1:
        return node(c[0], left)
    ok = isinstance(w, list) and len(w) == len(c) and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0 for x in w)
    return {"k": "v" if v.get("k") == "v" else "h", "w": [max(0.001, round(float(x), 3)) for x in w] if ok else [1] * len(c), "c": [node(x, left) for x in c]}       # type: ignore[union-attr]


def _layout(v: dict) -> dict:
    return {"n": _text(v["n"], 24), "t": node(v["t"], [PANELS])}


def _fav(v: dict) -> dict:
    return {"c": _text(v["c"], 300), "n": _text(v.get("n") or "", 32, True), "p": _params(v.get("p"))}


def _key(v: dict) -> dict:
    x = {"n": _text(v.get("n") or "", 24, True), "k": v["k"] if v.get("k") in KEYS else "", "c": _list(v["c"], lambda c: _text(c, 300), PANELS, id)}
    if not x["c"] or not (x["n"] or x["k"]):
        raise ValueError("eksik kısayol")
    return x


def _keys(v: Any) -> List[dict]:
    """Aynı ad ya da tuş ikinci kez geçiyorsa ilki kalır."""
    out, seen = [], {None}                 # set() burada bu dosyanın kendi işlevidir
    for x in _list(v, _key, MAX["keys"], id):
        n = tr.fold(x["n"])
        x["k"] = "" if x["k"] in seen else x["k"]
        if n in seen or not (n or x["k"]):
            continue
        seen |= {n, x["k"]} - {""}
        out.append(x)
    return out


def _cols(v: Any) -> Dict[str, dict]:
    if not isinstance(v, dict):
        raise ValueError("sözlük değil")
    ids = lambda q: _list(q or [], lambda c: _text(c, 60), 120)
    out = {}
    for k, x in list(v.items())[:500]:
        try:
            y = {"h": ids(x.get("h")), "o": ids(x.get("o")), "t": _text(x.get("t") or "", 80, True)}
        except (ValueError, AttributeError):
            continue
        if isinstance(k, str) and len(k) <= 160 and (y["h"] or y["o"]):
            out[k] = y
    return out


def _tab(t: dict) -> dict:
    d = t.get("d")                         # sekmenin açıldığı kayıtlı düzenin adı
    return dict({"n": _text(t["n"], 24), "root": node(t["root"], [PANELS])}, **({"d": _text(d, 24)} if isinstance(d, str) and d.strip() else {}))


def workspace(v: Any) -> Any:
    """Saklanan sekmeler ve paneller; yapısı bozuksa None. Tek sekmesi bozuk olan düzenin ötekileri durur."""
    if not isinstance(v, dict) or not isinstance(v.get("tabs"), list):
        return None
    try:
        xs = _list(v["tabs"], _tab, 40, id)
    except (ValueError, RecursionError):
        return None
    cur, t = v.get("cur"), v.get("t")
    return {"cur": cur if isinstance(cur, int) and 0 <= cur < len(xs) == len(v["tabs"]) else 0, "tabs": xs, "t": t if isinstance(t, (int, float)) else 0} if xs else None


def _accent(v: Any) -> str:
    v = _text(v, 12, True).lower()
    if v and v not in ACCENTS and not re.match(r"#[0-9a-f]{6}$", v):
        raise ValueError("renk değil")
    return v


def _lang(v: Any) -> str:
    from .. import dil                 # dil ayarı okur; döngü olmasın
    v = _text(v, 8).lower()
    if v not in dil.diller():
        raise ValueError("bu dilin çevirisi yok")
    return v


def _syms(v: Any):
    return None if v is None else _list(v, lambda s: _text(s, 80), MAX["ribbon"])


def _markets(v: Any) -> str:
    """Virgüllü borsa kimlikleri; config/borsalar.csv'de olmayan atılır."""
    from ..model import borsa          # borsa core'u içe aktarır; döngü olmasın
    return ",".join(dict.fromkeys(x for x in re.split(r"[,;\s]+", _text(v, 400, True).upper()) if x and borsa.get(x)))


def _market(v: Any) -> str:
    v = _markets(v)
    if not v or "," in v:
        raise ValueError("borsa değil")
    return v


def _saat(v: Any) -> str:
    v = _text(v, 64, True)
    if v and v != "borsa" and not re.match(r"[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+)*$", v):
        raise ValueError("saat dilimi değil")
    return v


def _mail(v: Any) -> str:
    """E-posta adresi ya da boş. İstek başlığına girer; satır sonu ve boşluk taşıyamaz."""
    v = _text(v, 120, True)
    if v and not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", v):
        raise ValueError("e-posta adresi değil")
    return v


def _sources(v: Any) -> str:
    """Kapalı kaynakların kodları; health.groups()'ta olmayan atılır. Haber sitelerinin tek tek kapanmadığı günlerin "haber" kaydı hepsini kapatır."""
    from . import health               # health ayarları okur; döngü olmasın
    v = re.split(r"[,;\s]+", _text(v, 1000, True).lower())
    v += ["hgoogle", "hinvesting", "hft"] if "haber" in v else []
    return " ".join(g for g, _, _ in health.groups() if g in v or g.split(".")[0] in v)


SHAPE: Dict[str, Callable[[Any], Any]] = {
    "lang": _lang, "accent": _accent, "top_tiles": _syms, "ribbon": _syms, "top_hide": lambda v: _list(v, lambda s: _text(s, 20), MAX["top_hide"]), "start_cmds": lambda v: _list(v, lambda c: _text(c, 300), PANELS, id) or ["TOP"],
    "favs": lambda v: _list(v, _fav, MAX["favs"], lambda f: (f["c"], tuple(sorted(f["p"].items())))), "keys": _keys, "layouts": lambda v: None if v is None else _list(v, _layout, MAX["layouts"], lambda x: tr.fold(x["n"])), "cols": _cols,
    "ulke": lambda v: _market(v) if v else "", "saat": _saat, "pazar": _market, "borsalar": _markets, "kapali": _sources, "sec_ad": _mail}


def shape(k: str, v: Any) -> Any:
    """Değerin geçerli biçimi; geçersizse ValueError, tanınmayan ayarda KeyError."""
    d = DEFAULTS[k]
    if k in SHAPE:
        return SHAPE[k](v)
    if isinstance(d, bool):
        if not isinstance(v, (bool, int)):
            raise ValueError("evet ya da hayır değil")
        return bool(v)
    if isinstance(d, (int, float)):
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise ValueError("sayı değil")
        v = float(v)
        if not math.isfinite(v):
            raise ValueError("sayı değil")
        v = int(v) if isinstance(d, int) else v
        if k in RANGE and not RANGE[k][0] <= v <= RANGE[k][1]:
            raise ValueError("sınırın dışında")
    else:
        if not isinstance(v, str):
            raise ValueError("metin değil")
        v = v.strip()
    if k in CHOICE and v not in CHOICE[k]:
        raise ValueError("tanınmayan seçenek")
    return v


# --- okuma ve yazma ---------------------------------------------------------------------------------------------------------
BAD = (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError)          # bozuk kaydı okurken çıkabilecekler


def eski() -> bool:
    """Program ülke sormaya başlamadan önce de kullanan biri mi? Onun için hiçbir varsayılan sessizce değişmez: Türkiye ve Türkçe kalır.
    Bir kez, bu sürüm ilk çalıştığında kişisel kayıtlara bakılır; yanıt saklanır ki yeni kullanıcı sonradan ayar değiştirince eski sanılmasın."""
    v = load("ilk.eski")
    if v is None:
        v = int(bool(udb.val("SELECT 1 FROM kv WHERE k LIKE 'set.%' OR k IN ('ui.ws','gp.ind') LIMIT 1") or any(udb.val(f"SELECT 1 FROM {t} LIMIT 1") for t in ("tx", "notes", "alerts", "screens", "watch"))))
        try:
            put("ilk.eski", v)
        except sqlite3.Error:                  # yazılamayan depo: yanıt yine doğru, bir dahaki sefere yeniden bakılır
            pass
    return bool(v)


def default(k: str) -> Any:
    if k == "lang":
        return os.environ.get("BT_LANG") or load("ilk.dil") or ("tr" if eski() else DEFAULTS[k])          # ilk.dil: eski sürümün ilk açılışta tarayıcıdan okuduğu dil
    if k in ULKEDEN:
        from ..model import ev             # ev ayarı okur; döngü olmasın
        return ev.varsayilan()[k]
    if k == "kapali":
        from . import kaynak           # kaynak ayarları okur; döngü olmasın
        return kaynak.varsayilan()
    return copy.deepcopy(DEFAULTS.get(k))


_bakildi = False


def get(k: str):
    global _bakildi
    if not _bakildi:                           # hiçbir şey yazılmadan önce
        _bakildi = True
        eski()
    r = udb.val("SELECT v FROM kv WHERE k=?", "set." + k)
    if r is None or k not in DEFAULTS:
        return default(k)
    try:
        return shape(k, json.loads(r))
    except BAD:
        return default(k)


def set(k: str, v) -> None:
    if k not in DEFAULTS:
        raise KeyError(k)
    put("set." + k, shape(k, v))


def reset(ks: Iterable[str]) -> None:
    udb.many("DELETE FROM kv WHERE k=?", [("set." + k,) for k in ks])


def public() -> dict:
    out = {}
    for k in DEFAULTS:
        v = get(k)
        out[k] = ("•••" if v else "") if k in SECRET else v
    return out


def html(dil: str = "tr", yon: str = "") -> str:
    """Sayfa kabuğunun <html> etiketi: seçili görünüm ilk karede gelsin, açık temada siyah parlama olmasın. Aynı değerleri sonra web/js/ui/tercih.js look() yazar."""
    t, a, d = get("theme"), get("accent"), get("density")
    c = a if a[:1] == "#" else ACCENTS[a][2 if t == "acik" else 1] if a else ""
    v = {"dir": yon, "data-theme": "" if t == "klasik" else t, "data-yon": get("colors"), "data-sik": "" if d == "normal" else d, "style": f"--fs:{get('font')}px" + (f";--accent:{c}" if c else "")}
    return f'<html lang="{dil}"' + "".join(f' {k}="{x}"' for k, x in v.items() if x) + ">"


def load(k: str, default=None):
    r = udb.val("SELECT v FROM kv WHERE k=?", k)
    try:
        return default if r is None else json.loads(r)
    except BAD:
        return default


def put(k: str, v) -> None:
    udb.ex("INSERT INTO kv(k,v,at) VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, at=excluded.at",
           k, json.dumps(v, ensure_ascii=False), time.time())

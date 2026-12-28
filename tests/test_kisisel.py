"""Kişiselleştirme: bozuk ayar programı durdurmaz, tanınmayan değer varsayılana döner; favori, kısayol, düzen, sütun, dışa aktarma ve içe alma."""
import json
import math
import re
import unittest

from bt import fn
from bt.core import bus, db, kaynak, paths, settings
from bt.core.db import mdb, udb
from bt.core.errors import UserError
from bt.model import inst
from tests.sahte import bagli

db.init()
fn.load_all()


def ham(k, metin):
    """Ayarı denetimden geçirmeden, saklandığı gibi yazar."""
    udb.ex("INSERT INTO kv(k,v,at) VALUES(?,?,0) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, metin)


def panel(fn, s="", **k):
    return {"st": dict({"fn": fn, "s": s, "a": "", "l": 0, "p": {}}, **k)}


class Temel(unittest.TestCase):
    def setUp(self):
        bagli(self)
        udb.ex("DELETE FROM kv WHERE k LIKE 'set.%' OR k IN ('ui.ws','gp.ind')")
        self.addCleanup(udb.ex, "DELETE FROM kv WHERE k LIKE 'set.%' OR k IN ('ui.ws','gp.ind')")


class BozukAyar(Temel):
    def test_varsayilanlar_kendi_denetiminden_gecer(self):
        for k, v in settings.DEFAULTS.items():
            self.assertEqual(settings.shape(k, v), v, k)
            if k not in ("lang", "kapali"):                                  # testler Türkçe çalışır (BT_LANG)
                self.assertEqual(settings.get(k), v, k)

    def test_taninmayan_deger_varsayilana_doner(self):
        for k, bad in (("theme", '"mor"'), ("theme", "3"), ("theme", "{bozuk"), ("theme", ""), ("font", '"abc"'), ("font", "900"), ("font", "null"), ("port", "99999999"), ("lan", '"evet"'), ("accent", '"#zzz"'), ("accent", '"red;}"'),
                       ("density", '"cok"'), ("colors", "[]"), ("bond_tax", "NaN"), ("commission_bps", "Infinity"), ("quote_seconds", "5"), ("cols", "[1]"), ("favs", '{"a":1}'), ("favs", '[1,"x",{"n":"adsız"}]'), ("keys", '"x"'),
                       ("layouts", '[{"n":"a","t":{"k":"h","c":[]}}]'), ("layouts", "[" * 4000 + "]" * 4000), ("top_tiles", '"XU100"'), ("top_tiles", "[1,2]"), ("start_cmds", "[]"), ("start", '"dün"'), ("ribbon_speed", "7"), ("gp_range", '"2Y"')):
            ham("set." + k, bad)
            self.assertEqual(settings.get(k), settings.DEFAULTS[k], f"{k} = {bad[:40]}")
            udb.ex("DELETE FROM kv WHERE k=?", "set." + k)

    def test_hepsi_bozukken_arayuz_acilir(self):
        from bt.server import api
        for cop in ('"\\u0000çöp"', "[[[]]]", '{"a":{"b":[1,2]}}', "-1e308", "{", "true"):
            for k in settings.DEFAULTS:
                ham("set." + k, cop)
            ham("ui.ws", cop)
            b = api.boot({})
            self.assertEqual(set(b["settings"]) & set(settings.DEFAULTS), set(settings.DEFAULTS))
            self.assertIsNone(b["ws"])
            json.dumps(b, allow_nan=False)

    def test_listede_yalniz_bozuk_oge_atilir(self):
        ham("set.favs", json.dumps([{"c": "BORS", "n": "Borsalar"}, {"c": 5}, "x", {"c": "  "}, {"c": "BORS"}, {"c": "MOST", "p": {"m": "DE", "k": None, "z": [1]}}]))
        self.assertEqual(settings.get("favs"), [{"c": "BORS", "n": "Borsalar", "p": {}}, {"c": "MOST", "n": "", "p": {"m": "DE"}}])
        ham("set.layouts", json.dumps([{"n": "bozuk", "t": {"k": "h", "c": [{"st": {}}]}}, {"n": "sağlam", "t": panel("TOP")}]))
        self.assertEqual([x["n"] for x in settings.get("layouts")], ["sağlam"])
        ham("set.cols", json.dumps({"MOST|x": {"h": ["a"], "o": []}, "bos": {"h": [], "o": []}, "bozuk": 3, "y": {"h": "abc"}}))
        self.assertEqual(settings.get("cols"), {"MOST|x": {"h": ["a"], "o": [], "t": ""}})

    def test_bilerek_bosaltilan_liste_bos_kalir(self):
        settings.set("top_tiles", [])
        settings.set("ribbon", [])
        self.assertEqual((settings.get("top_tiles"), settings.get("ribbon")), ([], []))
        settings.set("top_tiles", None)
        self.assertIsNone(settings.get("top_tiles"))

    def test_kisayolda_ayni_ad_ve_tus_bir_kez(self):
        settings.set("keys", [{"n": "sabah", "k": "alt+g", "c": ["TOP", "GUN"]}, {"n": "SABAH", "k": "f2", "c": ["X"]}, {"n": "", "k": "alt+g", "c": ["Y"]}, {"n": "iki", "k": "ctrl+w", "c": ["Y"]}])
        self.assertEqual(settings.get("keys"), [{"n": "sabah", "k": "alt+g", "c": ["TOP", "GUN"]}, {"n": "iki", "k": "", "c": ["Y"]}])

    def test_sayfa_ilk_karede_secili_gorunumde(self):
        self.assertEqual(settings.html(), '<html lang="tr" data-yon="yesil-kirmizi" style="--fs:13px">')
        for k, v in (("theme", "acik"), ("accent", "mor"), ("density", "siki"), ("font", 15), ("colors", "mavi-turuncu")):
            settings.set(k, v)
        self.assertEqual(settings.html(), '<html lang="tr" data-theme="acik" data-yon="mavi-turuncu" data-sik="siki" style="--fs:15px;--accent:#6a3bd1">')
        ham("set.accent", json.dumps('#fff"><script>'))
        ham("set.theme", json.dumps('x" onload="y'))
        self.assertEqual(settings.html(), '<html lang="tr" data-yon="mavi-turuncu" data-sik="siki" style="--fs:15px">')          # bozuk değer sayfaya sızmaz

    def test_calisma_alani(self):
        v = {"cur": 1, "t": 5, "tabs": [{"n": "A", "root": panel("TOP")}, {"n": "B", "root": {"k": "v", "w": [1, 2], "c": [panel("GP", "EQ:THYAO", p={"f": "W", "x": True}), panel("KAP")]}}]}
        w = settings.workspace(v)
        self.assertEqual((w["cur"], w["t"], len(w["tabs"])), (1, 5, 2))
        self.assertEqual(w["tabs"][1]["root"]["c"][0]["st"], {"fn": "GP", "s": "EQ:THYAO", "a": "", "l": 0, "p": {"f": "W", "x": "1"}})
        for bad in (None, "x", 3, [], {}, {"tabs": "abc"}, {"tabs": []}, {"tabs": [1, None, {"n": "x"}]}, {"tabs": [{"n": "a", "root": {"k": "h", "c": [panel("TOP")] * 13}}]}):
            self.assertIsNone(settings.workspace(bad), bad)
        self.assertEqual(settings.workspace(dict(v, tabs=[{"n": "A", "root": 5}, v["tabs"][1]])), dict(w, cur=0, tabs=w["tabs"][1:]))          # tek sekme bozuksa ötekiler durur
        self.assertEqual([t.get("d") for t in settings.workspace(dict(v, tabs=[dict(v["tabs"][0], d="Dünya"), dict(v["tabs"][1], d=7)]))["tabs"]], ["Dünya", None])          # hangi düzenden açıldığı da saklanır

    def test_bilinmeyen_ve_gecersiz_yazilamaz(self):
        self.assertRaises(KeyError, settings.set, "olmayan", 1)
        for k, v in (("theme", "mor"), ("font", 90), ("favs", "x"), ("accent", "javascript:1")):
            self.assertRaises(ValueError, settings.set, k, v)
            self.assertEqual(settings.get(k), settings.DEFAULTS[k])

    def test_varsayilan_kopyadir(self):
        settings.get("favs").append(1)
        settings.default("cols")["x"] = 1
        self.assertEqual((settings.DEFAULTS["favs"], settings.DEFAULTS["cols"]), ([], {}))


# --- renk --------------------------------------------------------------------------------------------------------------------
def _parlaklik(h):
    f = lambda v: v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(int(h[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def kontrast(a, b):
    x, y = sorted((_parlaklik(a), _parlaklik(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _oklab(h):
    f = lambda v: v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(int(h[i:i + 2], 16) / 255) for i in (1, 3, 5))
    p, q, s = (x ** (1 / 3) for x in (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b, 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b, 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    return 0.2104542553 * p + 0.7936177850 * q - 0.0040720468 * s, 1.9779984951 * p - 2.4285922050 * q + 0.4505937099 * s, 0.0259040371 * p + 0.7827717662 * q - 0.8086757660 * s


def uzaklik(a, b):
    """İki rengin göze uzaklığı (OKLab × 100); 15'in altında yan yana ayırt etmek zorlaşır."""
    return 100 * math.dist(_oklab(a), _oklab(b))


def temalar(yon=""):
    """app.css'teki tema değişkenleri: {tema: {ad: #rrggbb}}. yon: artış azalış paleti seçilmiş hali."""
    css = (paths.ROOT / "web/css/app.css").read_text(encoding="utf-8")
    uzun = lambda v: "#" + "".join(x * 2 for x in v[1:]) if len(v) == 4 else v
    oku = lambda sec: {k: uzun(v) for k, v in re.findall(r"--([\w-]+):(#[0-9a-f]{3,6})\b", re.search(re.escape(sec) + r"\{(.*?)\}", css, re.S).group(1))}
    kok = oku(":root")
    ek, ek_acik = (oku(f":root[data-yon={yon}]{t}") if yon else {} for t in ("", "[data-theme=acik]"))
    return {"klasik": {**kok, **ek}, "gece": {**kok, **oku(":root[data-theme=gece]"), **ek}, "acik": {**kok, **oku(":root[data-theme=acik]"), **ek, **ek_acik}}


class Renk(unittest.TestCase):
    def test_hazir_vurgu_renkleri_her_zeminde_okunur(self):
        for t, v in temalar().items():
            for ad, (_, koyu, acik) in settings.ACCENTS.items():
                a = acik if t == "acik" else koyu
                for z in ("bg", "panel", "raise", "raise2"):
                    self.assertGreaterEqual(kontrast(a, v[z]), 4.5, f"{t}: {ad} {a}, zemin {z}")
                self.assertGreaterEqual(max(kontrast(a, "#0a0a0a"), kontrast(a, "#ffffff")), 4.5, f"{t}: {ad} üstündeki yazı")

    def test_renk_koru_paletinde_ortalama_mumla_karismaz(self):
        """Fiyat grafiğinin ilk ortalaması (--s2) iki mum renginden, fiyat çizgisinden (--s1) ve ikinci ortalamadan (--s3) ayırt edilir."""
        for t, v in temalar("mavi-turuncu").items():
            for ad in ("up", "down", "s1", "s3"):
                self.assertGreaterEqual(uzaklik(v["s2"], v[ad]), 15, f"{t}: --s2 {v['s2']}, --{ad} {v[ad]}")

    def test_yazi_renkleri_panel_zemininde_okunur(self):
        for t, v in temalar().items():
            for ad in ("ink", "ink2", "ink3", "link", "up", "down", "warn"):
                self.assertGreaterEqual(kontrast(v[ad], v["panel"]), 4.5, f"{t}: {ad}")
            for ad in ("ink", "ink2", "ink3"):                                # kart, form ve üst çubuk zemini
                for z in ("bg", "raise", "raise2"):
                    self.assertGreaterEqual(kontrast(v[ad], v[z]), 4.5, f"{t}: {ad}, zemin {z}")


# --- işlemler ve ekran -------------------------------------------------------------------------------------------------------
class Islem(Temel):
    @classmethod
    def setUpClass(cls):
        inst.upsert([{"kind": "EQ", "code": "THYAO", "name": "Türk Hava Yolları", "ccy": "TRY"}, {"kind": "EQ", "code": "GARAN", "name": "Garanti Bankası", "ccy": "TRY"}, {"kind": "IDX", "code": "XU100", "name": "BIST 100", "ccy": "TRY"}, {"kind": "FX", "code": "USDTRY", "name": "Dolar/TL", "ccy": "TRY"}])
        inst.clear()

    @classmethod
    def tearDownClass(cls):
        mdb.ex("DELETE FROM inst WHERE code IN ('THYAO','GARAN','XU100','USDTRY')")
        inst.clear()

    def yap(self, ad, **b):
        return fn.ACTIONS[ad](b)

    def hata(self, ad, icinde, **b):
        with self.assertRaises(UserError) as e:
            self.yap(ad, **b)
        self.assertIn(icinde, f"{e.exception} {e.exception.hint}")

    def ekran(self, b):
        r = fn.run("AYAR", {"b": b})
        self.assertNotIn("error", r)
        self.assertEqual([x["t"] for x in r["blocks"]], ["custom"])           # tek özel blok: yenilenince odak ve yazılan yitmez
        json.dumps(r, allow_nan=False)
        return r["blocks"][0]["data"]

    def test_kaydet_ve_duyur(self):
        q = bus.subscribe()
        self.addCleanup(bus.unsubscribe, q)
        r = self.yap("settings", theme="acik", font="14", commission_bps="12,5", olmayan=1, evds_key="•••")
        self.assertEqual((r["s"]["theme"], r["s"]["font"], r["s"]["commission_bps"], r["s"]["evds_key"]), ("acik", 14, 12.5, ""))
        self.assertEqual(r["old"], {"theme": "klasik", "font": 13, "commission_bps": 10.0})
        self.assertEqual(q.get_nowait(), ("user", {"action": "settings"}))          # öteki pencereler de değişir
        self.assertNotIn("evds_key", self.yap("settings", evds_key="gizli")["old"])

    def test_gecersiz_deger_hicbirini_degistirmez(self):
        self.hata("settings", "yüzde 0 ile 50", theme="acik", bond_tax="60")
        self.hata("settings", "60 saniye", quote_seconds="5")
        self.hata("settings", "Sayı", font="büyük")
        self.hata("settings", "kaydedilemedi", theme="mor")
        self.hata("settings", "Kapı numarası", port="80")
        self.assertEqual(settings.get("theme"), "klasik")

    def test_favori_komutu_aciklasir(self):
        self.yap("settings", favs=[{"c": "garanti grafiği"}, {"c": "MOST ALMANYA"}, {"c": "BORS", "n": "Borsalar"}, {"c": "EQ:GARAN GP"}])
        self.assertEqual([f["c"] for f in settings.get("favs")], ["EQ:GARAN GP", "MOST ALMANYA", "BORS"])
        self.hata("settings", "TYHAO", favs=[{"c": "BORS"}, {"c": "TYHAO"}])
        self.assertEqual(len(settings.get("favs")), 3)
        self.assertEqual([(x["n"], x["d"]) for x in self.ekran("favori")["rows"]][0], ("GARAN GP", "Garanti Bankası · Fiyat grafiği"))
        self.hata("settings", "en çok 60", favs=[{"c": f"NOT {i}"} for i in range(61)])

    def test_kaybolan_sembol_listeyi_kilitlemez(self):
        """Listedeki sembol sonradan bulunamaz olsa da kalanı değiştirilebilir; yeni eklenen her zaman denetlenir."""
        ham("set.favs", json.dumps([{"c": "EQ:YOKOL GP"}, {"c": "BORS"}]))
        ham("set.ribbon", json.dumps(["EQ:YOKOL", "FX:USDTRY"]))
        self.yap("settings", favs=[{"c": "BORS"}, {"c": "EQ:YOKOL GP"}], ribbon=["FX:USDTRY", "EQ:YOKOL", "thyao"])
        self.assertEqual(settings.get("ribbon"), ["FX:USDTRY", "EQ:YOKOL", "EQ:THYAO"])
        self.assertEqual([x["d"] for x in self.ekran("serit")["syms"]][1], "Artık bulunamıyor")
        self.hata("settings", "YOKOL2", ribbon=["YOKOL2"])

    def test_kisayol_cakismasi(self):
        self.hata("settings", "MOST", keys=[{"n": "most", "c": ["TOP"]}])                       # ekran kodu
        self.hata("settings", "GP", keys=[{"n": "Grafik", "c": ["TOP"]}])                       # ekranın öteki adı
        self.hata("settings", "düzen", keys=[{"n": "düzen sabah", "c": ["TOP"]}])
        self.hata("settings", "en az bir komut", keys=[{"n": "sabah", "c": []}])
        self.hata("settings", "Bu tuş kullanılamaz", keys=[{"n": "sabah", "k": "alt+d", "c": ["TOP"]}])          # adres çubuğu
        self.hata("settings", "ad ya da tuş", keys=[{"n": "", "k": "", "c": ["TOP"]}])
        r = self.yap("settings", keys=[{"n": "sabah", "k": "alt+g", "c": ["TOP", "GUN", "MON", "PORT"]}, {"n": "garan", "c": ["garanti grafiği"]}])
        self.assertIn("GARAN açılıyordu", r["warn"])                                            # sembol: uyarır ama izin verir
        self.assertEqual(settings.get("keys")[1], {"n": "garan", "k": "", "c": ["EQ:GARAN GP"]})
        self.assertEqual([bool(x["w"]) for x in self.ekran("kisayol")["rows"]], [False, True])
        self.hata("settings", "zaten var", keys=settings.get("keys") + [{"n": "SABAH", "c": ["TOP"]}])
        self.assertIn("GARAN açılıyordu", self.yap("settings", keys=settings.get("keys") + [{"n": "garanti", "c": ["TOP"]}])["warn"])          # adıyla bulunan sembol de
        self.hata("settings", "“sabah” kısayolunda", keys=settings.get("keys") + [{"n": "aksam", "k": "alt+g", "c": ["TOP"]}])

    def test_ornek_duzenler_acilabilir(self):
        from bt.fn import ayar
        self.assertEqual([x["n"] for x in ayar.view()["layouts"]], ["Sabah turu", "Tek hisse", "Dünya", "Portföy"])
        orn = ayar.ornek()
        self.assertEqual(settings.shape("layouts", orn), [dict(x, t=settings.node(x["t"], [12])) for x in orn])
        kod = lambda n: [n["st"]["fn"]] if "st" in n else [k for x in n["c"] for k in kod(x)]
        for x in orn:
            self.assertEqual([k for k in kod(x["t"]) if k not in fn.REG], [], x["n"])

    def test_duzen_sakla_sil(self):
        from bt.fn import ayar
        yeni = {"n": "Benim", "t": {"k": "h", "w": [1, 2], "c": [panel("TOP"), panel("GP", "EQ:THYAO")]}}
        self.yap("settings", layouts=ayar.layouts() + [yeni], start="duzen", start_layout="Benim")
        self.assertEqual(settings.get("start_layout"), "Benim")
        self.hata("settings", "zaten var", layouts=settings.get("layouts") + [dict(yeni, n="BENİM")])
        self.hata("settings", "adında bir düzen yok", start_layout="Olmayan")
        self.yap("settings", layouts=[])                                                        # hepsi silinince örnekler geri gelmez
        self.assertEqual((ayar.layouts(), settings.get("start_layout")), ([], ""))

    def test_sutun_secimi_tablo_tablo_birlesir(self):
        self.yap("settings", cols={"MOST|a": {"h": ["val"], "o": [], "t": "A"}})
        self.yap("settings", cols={"FA|b": {"h": [], "o": ["x", "y"], "t": "B"}})
        self.assertEqual(sorted(settings.get("cols")), ["FA|b", "MOST|a"])
        self.assertEqual([(x["fn"], x["t"], x["h"]) for x in self.ekran("gorunum")["cols"]], [("FA", "B", 0), ("MOST", "A", 1)])
        self.yap("settings", cols={"FA|b": None})
        self.assertEqual(sorted(settings.get("cols")), ["MOST|a"])

    def test_borsa(self):
        self.yap("settings", pazar="DE", borsalar=["JP", "US", "TR", "JP"])
        self.assertEqual((settings.get("pazar"), settings.get("borsalar")), ("DE", "JP,US"))
        self.hata("settings", "borsa yok", borsalar=["ZZ"])
        ham("set.pazar", '"ZZ"')
        ham("set.borsalar", '"JP,ZZ"')
        self.assertEqual((settings.get("pazar"), settings.get("borsalar")), ("TR", "JP"))       # tanınmayan borsa ekranları kilitlemez
        self.assertEqual(len(self.ekran("borsa")["borsa"]), 51)

    def test_kaynak_kapat_ve_ac(self):
        from bt.core import health
        from bt.server import api
        for t in ("health", "jobs"):
            mdb.ex(f"DELETE FROM {t}")
            self.addCleanup(mdb.ex, f"DELETE FROM {t}")
        mdb.ex("INSERT INTO health(src,last_try,fails) VALUES('yahoo',1,5)")
        mdb.many("INSERT INTO jobs(name,status,next_run) VALUES(?,?,?)", [("a", "kapalı", 9e9), ("b", "tamam", 9e9)])
        sira = lambda: dict(mdb.tuples("SELECT name,next_run FROM jobs"))
        self.assertEqual(api.status({})["bad"], ["yahoo"])
        settings.set("kapali", "")
        self.yap("settings", kapali="yahoo olmayan isy")
        self.assertEqual((settings.get("kapali"), health.closed("isy.fin"), health.closed("kap")), ("isy yahoo", True, False))
        self.assertEqual((api.status({})["bad"], sira()), ([], {"a": 9e9, "b": 9e9}))         # kullanıcının kapattığı kaynak uyarı vermez
        self.yap("settings", theme="gece")
        self.assertEqual(sira()["a"], 9e9)
        d = self.ekran("kaynak")
        self.assertEqual((d["changed"], {x["k"] for x in d["kaynak"]}), (["kapali"], {g for g, _, _ in health.groups()}))
        r = self.yap("ayar_sifirla", b="kaynak")
        self.assertEqual((settings.get("kapali"), sira()), (kaynak.varsayilan(), {"a": 0, "b": 9e9}))          # yeniden açılınca bekleyen iş hemen sıraya girer
        self.yap("ayar_geri", old=r["old"])
        self.assertEqual(settings.get("kapali"), "isy yahoo")

    def test_sifirla_ve_geri_al(self):
        self.yap("settings", theme="gece", accent="mor", ribbon=["FX:USDTRY"], evds_key="gizli", port="9000")
        r = self.yap("ayar_sifirla", b="gorunum")
        self.assertEqual((settings.get("theme"), settings.get("accent"), settings.get("ribbon")), ("klasik", "", ["FX:USDTRY"]))
        self.yap("ayar_geri", old=r["old"])
        self.assertEqual((settings.get("theme"), settings.get("accent")), ("gece", "mor"))
        settings.put("gp.ind", "sma:20")
        r = self.yap("ayar_sifirla")
        self.assertEqual((settings.get("theme"), settings.get("ribbon"), settings.load("gp.ind")), ("klasik", None, ""))
        self.assertEqual((settings.get("evds_key"), settings.get("port")), ("gizli", 9000))     # bu bilgisayara ait ayarlar durur
        self.yap("ayar_geri", old=json.loads(json.dumps(r["old"])))
        self.assertEqual((settings.get("ribbon"), settings.load("gp.ind")), (["FX:USDTRY"], "sma:20"))

    def test_disa_aktar_ice_al(self):
        udb.ex("INSERT INTO watch(name,syms,ord) VALUES('Gizli liste','EQ:THYAO',1)")
        self.addCleanup(udb.ex, "DELETE FROM watch WHERE name='Gizli liste'")
        self.yap("settings", theme="gece", accent="#12ab34", favs=[{"c": "THYAO GP", "n": "THY"}], keys=[{"n": "sabah", "k": "alt+g", "c": ["TOP", "GUN"]}], top_hide=["kap"], evds_key="cokgizli", lan=True)
        d = self.yap("ayar_aktar")
        t = json.dumps(d["file"], ensure_ascii=False)
        self.assertRegex(d["name"], r"^terminal-ayarlari-\d{4}-\d\d-\d\d\.json$")
        for gizli in ("cokgizli", "evds", "Gizli liste", '"lan"', '"port"'):
            self.assertNotIn(gizli, t)
        once = {k: settings.get(k) for k in settings.DEFAULTS if k not in settings.MACHINE}
        self.yap("ayar_sifirla")
        r = self.yap("ayar_al", file=json.loads(t))
        self.assertEqual({k: settings.get(k) for k in once}, once)
        self.assertNotIn("atlandı", r["msg"])
        self.yap("ayar_geri", old=r["old"])
        self.assertEqual(settings.get("theme"), "klasik")

    def test_yabanci_ve_yeni_surum_dosyasi(self):
        for f in (None, [], "x", {"bt": "başka", "set": {}}, {"bt": "ayarlar"}, {"bt": "ayarlar", "set": [1]}):
            self.hata("ayar_al", "ayar dosyası değil", file=f)
        r = self.yap("ayar_al", file={"bt": "ayarlar", "v": 9, "set": {"theme": "gece", "font": "devasa", "uçan": 1, "port": 1, "evds_key": "sahte"}})
        self.assertEqual((settings.get("theme"), settings.get("font"), settings.get("port"), settings.get("evds_key")), ("gece", 13, 8787, ""))
        self.assertIn("4 ayar atlandı", r["msg"])

    def test_butun_bolumler_cizilir(self):
        from bt.fn import ayar
        self.assertEqual(set(ayar.ALAN) | {"tasi"}, {k for k, _ in ayar.BOLUM})
        ait = [x for v in ayar.ALAN.values() for x in v]
        self.assertEqual(sorted(ait), sorted(k for k in settings.DEFAULTS if k not in settings.MACHINE and k != "lang"))          # her ayar tam bir bölümdedir; dil bölüm sıfırlanınca değişmez
        for k, secenek in ayar.SECENEK.items():
            for v, _ in secenek:
                settings.shape(k, v)
        for b, _ in ayar.BOLUM:
            d = self.ekran(b)
            self.assertEqual((d["b"], d["changed"]), (b, []))
        for soz, b in (("", "gorunum"), ("tema", "gorunum"), ("favoriler", "favori"), ("taşıma ve erişim", "tasi"), ("yedek", "tasi"), ("şerit", "serit"), ("düzen", "duzen"), ("kısayol", "kisayol"), ("kaynaklar", "kaynak"), ("açılış", "ana")):
            self.assertEqual(fn.run("AYAR", {"a": soz})["blocks"][0]["data"]["b"], b, soz)
        q = fn.run("AYAR", {})["controls"][0]
        self.assertEqual((q["type"], len(q["options"])), ("seg", len(ayar.BOLUM)), "bölümler açılır listeye saklanmasın")

    def test_serit_ucu(self):
        from bt.server import api
        self.yap("settings", ribbon_on=True, ribbon=["FX:USDTRY", "THYAO/USDTRY"])
        self.assertEqual([q["sym"] for q in api.ribbon({})["q"]], ["FX:USDTRY", "THYAO/USDTRY"])
        self.yap("settings", ribbon_on=False)
        self.assertEqual(api.ribbon({})["q"], [])


if __name__ == "__main__":
    unittest.main()

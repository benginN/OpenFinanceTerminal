"""Başlatıcılar, öteki işletim sistemlerinde takılan yerler ve belgelerin kodla uyumu."""
import hashlib
import datetime as dt
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bt import dil, fn
from bt.core import db, errors, kaynak, paths
from bt.fn import _gez, piyasa, ui as U
from bt.jobs import ingest
from bt.model import bars, borsa, inst, market
from bt.server import http as shttp, main

db.init()
fn.load_all()
KOK = paths.ROOT


@unittest.skipIf(os.name == "nt", "kabuk betiği")
class Baslatici(unittest.TestCase):
    """start.sh, start.command ve eski adları, programın yerine geçen küçük bir betikle: hangi Python seçiliyor, seçenekler gidiyor mu, engelde ne yazıyor."""
    HEPSI = ("start.sh", "start.command", "baslat.sh", "baslat.command")

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="bt-test-")
        self.addCleanup(t.cleanup)
        self.t = Path(t.name).resolve()
        self.k = self.t / "Deneme klasörü ĞİŞ (1)"
        (self.k / "bt").mkdir(parents=True)
        (self.k / "bt" / "__main__.py").write_text("import os, sys; print('PROGRAM', os.path.realpath(sys.executable), os.getcwd(), sys.argv[1:])", encoding="utf-8")
        for f in self.HEPSI:
            if (KOK / f).exists():                           # yayımlanan pakette eski adlar yok
                shutil.copy2(KOK / f, self.k / f)
        self.var = [f for f in self.HEPSI if (self.k / f).exists()]

    def bos(self, **degis):
        """Hiç Python'u olmayan bilgisayar: aranan yollar bozulur, PATH'te yalnız temel araçlar kalır."""
        s = (self.k / "start.sh").read_text(encoding="utf-8")
        s = re.sub(r" /(?:opt|usr|Library)/\S*python3\b", " /yok/python3", s)
        for a, b in degis.items():
            s = re.sub(rf"(?m)^{a}=.*$", f"{a}={b}", s)
            s = re.sub(rf"\b{a}=[0-9a-f]{{64}};;", f"{a}={b};;", s)
        (self.k / "start.sh").write_text(s, encoding="utf-8")
        arac = self.t / "arac"
        arac.mkdir()
        for a in ("dirname", "uname", "mkdir", "rm", "tar", "gzip", "curl", "wget", "shasum", "sha256sum"):
            p = shutil.which(a)
            if p:
                (arac / a).symlink_to(p)
        return {"PATH": str(arac)}

    def calistir(self, *a, f="start.sh", yanit="", **e):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BT_", "LC_"))}
        r = subprocess.run(["/bin/sh", str(self.k / f), *a], cwd="/", env=dict(env, **dict({"LANG": "tr_TR.UTF-8", "PYTHONIOENCODING": "utf-8"}, **e)), input=yanit, capture_output=True, encoding="utf-8", timeout=60)
        return r.returncode, r.stdout + r.stderr

    def python(self, ad, icerik):
        p = self.t / ad / "python3"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("#!/bin/sh\n" + icerik + "\n", encoding="utf-8")
        p.chmod(0o755)
        return p

    def test_bosluklu_ve_turkce_yol(self):
        for f in self.var:
            with self.subTest(f):
                k, s = self.calistir("--offline", "iki kelime", f=f)
                self.assertEqual(k, 0, s)
                self.assertIn(f"{self.k} ['--offline', 'iki kelime']", s)

    def test_iletiler_bilgisayarin_dilinde(self):
        """Türkçe bilgisayarda Türkçe, ötekilerde İngilizce; terminalde dil seçilmişse (BT_LANG) o."""
        e = self.bos()
        for ortam, metin in ((dict(LANG="tr_TR.UTF-8"), "uygun bir Python bulunamadı"), (dict(LANG="de_DE.UTF-8"), "No suitable Python was found"), (dict(LANG="C"), "No suitable Python was found"),
                             (dict(LANG="en_US.UTF-8", LC_ALL="tr_TR.UTF-8"), "uygun bir Python bulunamadı"), (dict(LANG="tr_TR.UTF-8", BT_LANG="en"), "No suitable Python was found")):
            with self.subTest(ortam):
                k, s = self.calistir(yanit="n\n", **dict(e, **ortam))
                self.assertEqual((k, metin in s), (1, True), s)

    def test_gercek_program_acilir_ve_kapanir(self):
        """GitHub'daki sınamanın üç sistemde yaptığı: gerçek program, boş veri klasörü, ağ kapalı."""
        from tests import baslatici
        r = baslatici.dene("start.sh")
        self.assertEqual((r["kod"], "Terminal ready" in r["yazi"]), (0, True), r)

    def test_eski_python_atlanir_secilen_kullanilir(self):
        eski, iyi = self.python("eski", "exit 1"), self.python("pi ton", f'exec "{sys.executable}" "$@"')
        k, s = self.calistir(PATH=f"{eski.parent}:{Path(sys.executable).parent}:{os.environ['PATH']}")
        self.assertEqual((k, "PROGRAM" in s), (0, True), s)
        self.assertEqual(self.calistir(BT_PYTHON=str(iyi), BT_DENEME="1"), (0, f"{iyi}\n"))                 # yolunda boşluk var
        k, s = self.calistir(BT_PYTHON=str(eski), PATH=f"{iyi.parent}:{os.environ['PATH']}")
        self.assertEqual((k, "BT_PYTHON kullanılamıyor" in s, "PROGRAM" in s), (0, True, True), s)

    def test_python_yoksa(self):
        e = self.bos()
        k, s = self.calistir(yanit="h\n", **e)
        self.assertEqual((k, "uygun bir Python bulunamadı" in s, "İndirilmedi" in s), (1, True, True), s)
        self.assertFalse((self.k / "runtime").exists())
        self.assertEqual(self.calistir(**e)[0], 1)                                                           # yanıt verecek kimse yok: indirmez, beklemez

    @unittest.skipUnless(shutil.which("curl"), "curl yok")
    def test_python_indirilir_ve_ozeti_denetlenir(self):
        p = self.python("paket/python/bin", f'exec "{sys.executable}" "$@"')
        s = (KOK / "start.sh").read_text(encoding="utf-8")
        al = lambda ad: re.search(rf"(?m)^{ad}=(.*)$", s).group(1)
        turler = re.findall(r"TUR=([\w-]+);", s)
        self.assertEqual(len(turler), 4)
        d = self.t / al("TARIH")
        d.mkdir()
        with tarfile.open(d / "p.tar.gz", "w:gz") as z:
            z.add(p.parent.parent, "python")
        b = (d / "p.tar.gz").read_bytes()
        for tur in turler:
            for artı in ("+", "%2B"):                                                                        # curl sürümüne göre file:// adresinde çözülür ya da çözülmez
                (d / f"cpython-{al('SURUM')}{artı}{al('TARIH')}-{tur}-install_only_stripped.tar.gz").write_bytes(b)
        e = self.bos(KAYNAK=f"file://{self.t}")
        k, s = self.calistir(yanit="e\n", **e)
        self.assertEqual((k, "özeti beklenenle uyuşmadı" in s), (1, True), s)
        self.assertEqual([x for x in (self.k / "runtime").rglob("*") if x.is_file()], [])
        shutil.rmtree(self.t / "arac")
        e = self.bos(OZET=hashlib.sha256(b).hexdigest())
        k, s = self.calistir(yanit="\n", **e)
        self.assertEqual((k, "PROGRAM" in s), (0, True), s)

    def test_tek_basina_tasinan_dosya(self):
        shutil.rmtree(self.k / "bt")
        for f in self.var:
            k, s = self.calistir(f=f)
            self.assertEqual((k, "Program dosyaları bu klasörde yok" in s), (1, True), s)
        (self.k / "start.sh").unlink()
        for f in self.var[1:]:
            k, s = self.calistir(f=f)
            self.assertEqual((k, ("Extract the whole folder" if f == "start.command" else "Klasörün tamamını çıkar") in s), (1, True), s)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "yönetici her yere yazar")
    def test_salt_okunur_klasor(self):
        e = self.bos()
        self.k.chmod(0o555)
        self.addCleanup(self.k.chmod, 0o755)
        k, s = self.calistir(yanit="e\n", **e)
        self.assertEqual((k, "Bu klasöre yazılamıyor" in s), (1, True), s)


class OtekiSistemler(unittest.TestCase):
    """Windows'ta ayrı davranan yerler; Mac'te ve Linux'ta da aynı sonucu vermeli."""

    def test_1970_oncesi(self):
        """Yahoo eski ABD hisselerinin geçmişini 1962'den verir; Windows'un kendi çevirisi eksi zamanı kabul etmez."""
        v = {"bars": [{"t": -252322200 + g * 604800, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1} for g in range(2)]}
        with mock.patch.object(bars.dt, "datetime", mock.Mock(wraps=bars.dt.datetime, fromtimestamp=mock.Mock(side_effect=OSError(22, "Invalid argument")))):
            self.assertEqual([x[0] for x in bars._candles(v, -18000)], [19620102, 19620109])

    def test_1970_oncesi_an(self):
        """Hiç alınmamış verinin anı 0'dır; ondan pay düşülünce çıkan eksi sayıyı Windows'un kendi işlevi reddeder."""
        from bt.core import tr
        self.assertEqual(tr.an(-86400.0, dt.timezone.utc), dt.datetime(1969, 12, 31, tzinfo=dt.timezone.utc))
        self.assertEqual(tr.an(1.7e9, dt.timezone.utc), dt.datetime.fromtimestamp(1.7e9, dt.timezone.utc))

    def test_dosya_yalniz_web_altindan(self):
        s = shttp.Server("127.0.0.1", 0, False)
        self.addCleanup(s.server_close)
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(s.shutdown)

        def al(yol):
            c = http.client.HTTPConnection("127.0.0.1", s.server_address[1], timeout=10)
            c.request("GET", yol, headers={"Host": "127.0.0.1"})
            r = c.getresponse()
            r.read()
            c.close()
            return r.status, r.getheader("Content-Type")
        asil, bakilan = Path.resolve, []

        def bak(p, *a, **k):
            bakilan.append(str(p))
            return asil(p, *a, **k)
        with mock.patch.object(shttp.paths.Path, "resolve", bak):
            for yol in ("/%5C%5Csunucu%5Cpaylasim%5Cx", "/js/..%5C..%5Cdata%5Cuser.db", "/C:/Windows/win.ini", "/index.html::$DATA", "/../README.md", "/%2e%2e/data/user.db"):
                with self.subTest(yol):
                    self.assertEqual(al(yol)[0], 404)
        web = str(shttp.paths.WEB)                                                                          # Windows'ta klasörün kendi yolunda da "\" ve ":" var
        self.assertFalse([x for x in bakilan if not x.startswith(web) or ":" in x[len(web):] or os.sep == "/" and "\\" in x])                                      # ağ paylaşımına bakılmadı bile
        self.assertEqual({y: al("/" + y) for y in ("", "js/app.js", "css/app.css", "manifest.webmanifest", "icon.svg")},
                         {"": (200, "text/html; charset=utf-8"), "js/app.js": (200, "text/javascript; charset=utf-8"), "css/app.css": (200, "text/css; charset=utf-8"),
                          "manifest.webmanifest": (200, "application/manifest+json; charset=utf-8"), "icon.svg": (200, "image/svg+xml")})

    def test_kapali_kapilar_birlikte_yoklanir(self):
        """Windows kapalı kapıya bağlanmayı birkaç kez dener; on kapı sırayla yoklanırsa açılış saniyelerce bekler."""
        def yavas(p):
            time.sleep(0.2)
            return False
        with mock.patch.object(main, "_taken", yavas):
            t = time.monotonic()
            self.assertEqual(main._running(), 0)
        self.assertLess(time.monotonic() - t, 1)


class IlkAcilis(unittest.TestCase):
    """Yeni kurulumun ilk dakikaları: ekranlar hata değil, ne olduğunu söyler; veri geldikçe beklemeden dolar."""
    maxDiff = None

    def test_bos_depoda_ana_ekran(self):
        for cevrimdisi, not_ in (("1", "çevrimdışı açılmış"), ("", "İlk veri yüklemesi sürüyor")):
            with self.subTest(cevrimdisi=cevrimdisi), mock.patch.object(market, "snap", return_value=(0, {})), mock.patch.object(piyasa, "_news", return_value=U.items("Haberler", [])), \
                    mock.patch.object(piyasa.quotes, "get", side_effect=errors.UserError("“IDX:XU100” bulunamadı", 404)), mock.patch.dict(os.environ, BT_OFFLINE=cevrimdisi):
                r = fn.run("TOP", {})
                self.assertIsNone(r.get("error"), r.get("error"))
                self.assertIn(not_, " ".join(str(b.get("text", "")) for b in r["blocks"] if b["t"] == "note"))

    def test_bos_depoda_butun_ekranlar(self):
        """Hiç veri yokken: ham hata çıkmaz; hisse listesi inmeden “böyle bir sembol yok” ya da “yükselen hisse yok” denmez; çevrimdışıyken veri inecekmiş gibi yazılmaz."""
        kod = """
            import json, os
            from bt.core import db, errors, http
            def yok(*a, **k):
                raise errors.Offline() if os.environ["BT_OFFLINE"] == "1" else errors.FetchError(errors.TRANSIENT, "yanıt gelmedi")
            http.fetch = yok
            db.init()
            from bt import fn
            from bt.core.jobs import scheduler
            from bt.model import inst, series
            inst.load_world(); series.load(); fn.load_all()
            scheduler.mode = "cevrimdisi" if os.environ["BT_OFFLINE"] == "1" else "acik"
            SEM = {"EQ": "THYAO", "US": "US:AAPL", "INT": "INT:SAP.DE", "IDX": "XU100"}
            for f in fn.catalog():
                for s in [""] + [SEM[k] for k in f["kinds"] or f["opt"] or () if k in SEM]:
                    r = fn.run(f["code"], {"s": s} if s else {})
                    e = r.get("error") or {}
                    print(json.dumps([f["code"], s, e.get("kind"), " ".join([e.get("msg", ""), e.get("hint") or "", *r["warn"]])], ensure_ascii=False))
        """
        for cevrimdisi in ("1", "0"):
            with self.subTest(cevrimdisi=cevrimdisi), tempfile.TemporaryDirectory(prefix="bt-test-") as d:
                r = subprocess.run([sys.executable, "-W", "ignore", "-c", textwrap.dedent(kod)], cwd=str(KOK), env=dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE=cevrimdisi, PYTHONIOENCODING="utf-8"), capture_output=True, encoding="utf-8", timeout=600)
                xs = [json.loads(x) for x in r.stdout.splitlines()]
                self.assertGreater(len(xs), 150, r.stderr[-3000:])
                self.assertEqual([x for x in xs if x[2] == "hata"], [])
                self.assertEqual([x for x in xs if x[1] and re.search(r"diye bir sembol yok|bulunamadı|yok sayıldı|Şunlar olabilir", x[3])], [])
                self.assertIn("sembol listesi inmedi", next(x[3] for x in xs if x[:2] == ["DES", "THYAO"]))
                self.assertIn("fiyatları daha inmedi", next(x[3] for x in xs if x[:2] == ["MOST", ""]))
                if cevrimdisi == "1":
                    self.assertEqual([x for x in xs if re.search(r"iniyor|indiriliyor|birazdan|sürüyor|birkaç dakika", x[3])], [])
                    self.assertIn("--offline olmadan başlat", next(x[3] for x in xs if x[:2] == ["DES", "THYAO"]))

    def test_ilk_isler_birbirini_bekletmez(self):
        """Üyelik, şirket listesi ve fotoğraf işleri ilk bültenden önce biter; olağan sıraları ertesi sabah, bir hafta ve üç saat sonradır. Bülten gelince hepsi yerine oturur."""
        kod = """
            from unittest import mock
            from bt.core import cal, db
            db.init()
            from bt.core.db import mdb
            from bt.core.jobs import Context, scheduler
            from bt.jobs import derived, ingest, registry
            from bt.model import quotes
            from bt.sources import bist
            registry.register()
            bekle = {}
            def yap(ad, f):
                c = Context(scheduler.jobs[ad], scheduler.stop)
                try: f(c)
                except Exception as e: print(ad, type(e).__name__, e)
                bekle[ad] = c.later
                mdb.ex("INSERT OR REPLACE INTO jobs(name,status,next_run) VALUES(?,'tamam',9e9)", ad)
            son = cal.last_expected_eod()
            ingest.bist.members = lambda: {"date": son, "members": {"XBANK": ["AAAA"], "XU100": ["AAAA", "BBBB"]}, "index": {"XBANK": "BIST BANKA", "XU100": "BIST 100"}}
            ingest.kap.companies = lambda: [{"codes": ["AAAA"], "oid": "1", "title": "A BANKASI A.Ş.", "city": "İSTANBUL", "auditor": "", "link": ""}]
            satir = dict(raw="", grp=bist.EQUITY, market="Z", o=1.0, h=1.0, l=1.0, c=1.0, prev=1.0, vwap=1.0, val=1.0, vol=1.0, trades=1, ref=1.0, ss_val=0, ss_vol=0, open_val=0, close_val=0, block_val=0, flags="", ca="")
            ingest.bist.thb = lambda d: {"d": d, "bad": [], "rights": {}, "rows": [dict(satir, code=k, name=k) for k in ("AAAA", "BBBB")]}
            ingest.missing_days = lambda *a: [son]
            for ad, f in (("kotasyon", quotes.job_bist), ("endeks_yakin", ingest.index_recent), ("uyelik", ingest.members), ("sirket", ingest.companies), ("fotograf", derived.snapshot), ("bulten", ingest.eod)):
                yap(ad, f)
            print(bekle, mdb.tuples("SELECT code,sector FROM inst WHERE kind='EQ' ORDER BY code"), mdb.val("SELECT next_run FROM jobs WHERE name='fotograf'"))
        """
        with tempfile.TemporaryDirectory(prefix="bt-test-") as d:
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", textwrap.dedent(kod)], cwd=str(KOK), env=dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8"), capture_output=True, encoding="utf-8", timeout=300)
        self.assertEqual(r.stdout.strip(), "{'kotasyon': 20, 'endeks_yakin': 15, 'uyelik': None, 'sirket': 300, 'fotograf': 30, 'bulten': None} [('AAAA', 'Bankacılık'), ('BBBB', None)] 0.0", r.stderr[-3000:])

    def test_en_yeni_bulten_ekranlari_hemen_acar(self):
        gun, sira = list(range(20261201, 20261211)), []
        with mock.patch.object(ingest, "missing_days", return_value=gun), mock.patch.object(ingest.bist, "thb", side_effect=lambda d: d), mock.patch.object(ingest, "store_thb", side_effect=lambda d: sira.append(d) or 1), \
                mock.patch.object(ingest, "_after_eod", side_effect=lambda: sira.append("ekran")), mock.patch.object(ingest.health, "ok"):
            ingest.eod(mock.Mock())
        self.assertEqual(sira, [20261210, "ekran"] + gun[-2::-1] + ["ekran"])

    def test_ilk_dakikalar(self):
        """Yarı dolu depo: yalnız 24 bülten, sonra yalnız bir bülten ve üç şirketin tablosu var; dünya geçmişi, makro ve KAP daha yok. Ekran eksiğini söyler, çökmez."""
        son = lambda n: f"(SELECT MIN(d) FROM (SELECT DISTINCT d FROM bist ORDER BY d DESC LIMIT {n}))"
        tur = lambda x: f"inst IN (SELECT id FROM inst WHERE kind {x})"
        sil = ["DELETE FROM bars WHERE " + tur("NOT IN ('EQ','ETF','IDX')"), "DELETE FROM bars WHERE " + tur("='IDX'") + " AND d<(SELECT MAX(d) FROM bist)", "DELETE FROM quotes WHERE sym LIKE 'EQ:%'", "UPDATE inst SET sector=NULL WHERE kind='EQ'"]
        sil += [f"DELETE FROM {x} WHERE code NOT IN ('THYAO','GARAN','ASELS')" for x in ("fin", "fin_state")] + [f"DELETE FROM {x}" for x in "wbars kap kap_sym kap_days obs series yab ca viop ttb funds fund_d wser wsnap wprof wfin wca".split()]
        kod = f"""
            from tests import ornek
            A = "2026-12-24T19:30"
            ornek.main(["kur", A])
            from bt.core.db import mdb
            from bt.model import inst, market
            ornek.saat(A)
            for sql in ({sil!r}, {[f"DELETE FROM {x} WHERE d<{son(1)}" for x in ("bars", "files", "bist")]!r}):
                for q in sql + {[f"DELETE FROM {x} WHERE d<{son(24)}" for x in ("bars", "files", "bist")] + ["DELETE FROM snap", "DELETE FROM kv"]!r}:
                    mdb.ex(q)
                inst.clear(); market.clear()
                print(mdb.val("SELECT COUNT(DISTINCT d) FROM bist"), "gün:", market.snapshot())
                ornek.main(["gez", A, "--sig"])
        """
        with tempfile.TemporaryDirectory(prefix="bt-test-") as d:
            r = subprocess.run([sys.executable, "-W", "ignore", "-c", "if __name__ == '__main__':\n" + textwrap.indent(textwrap.dedent(kod), " ")], cwd=str(KOK),
                               env=dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8"), capture_output=True, encoding="utf-8", timeout=300)
        self.assertEqual(re.findall(r"(\d+) gün: (?!0 )\d+ hisse", r.stdout), ["24", "1"], r.stdout[-2000:] + r.stderr[-3000:])
        self.assertTrue(all(int(n) > 300 for n in re.findall(r"(\d+) deneme", r.stdout)), r.stdout[-2000:])
        self.assertEqual([s for s in r.stdout.splitlines() if s.startswith("!!") and not re.match(r"!! HELP.*: ölü bağlantı", s)], [])


class TarayiciModulleri(unittest.TestCase):
    """Derleme adımı yok: bir dosyanın ötekinden istediği ad kalkmışsa bunu ancak o ekran açılınca tarayıcı söyler."""

    def test_istenen_adlar_disa_veriliyor(self):
        W = KOK / "web" / "js"
        yol = [p for p in W.rglob("*.js") if "vendor" not in p.parts]
        met = {p: re.sub(r"(?m)^\s*//.*$", "", p.read_text(encoding="utf-8")) for p in yol}

        def verilen(p):
            s = met[p]
            o = set(re.findall(r"\bexport\s+(?:async\s+)?(?:function\*?|class)\s+([\w$]+)", s)) | set(re.findall(r"\bexport\s+(?:const|let|var)\s+([\w$]+)", s))
            for x in re.findall(r"\bexport\s+(?:const|let|var)\s+[\w$]+\s*=\s*[^;\n]*", s):                 # export const a = …, b = …
                o |= set(re.findall(r",\s*([\w$]+)\s*=(?!=)", x))
            for x in re.findall(r"\bexport\s*\{([^}]*)\}", s):
                o |= {q.split(" as ")[-1].strip() for q in x.split(",")}
            return o
        n = 0
        for p, s in met.items():
            for adlar, kim in re.findall(r"\bimport\s*\{([^}]*)\}\s*from\s*'(\.[^']+)'", s) + re.findall(r"\{([^{}]*)\}\s*=\s*await\s+import\('(\.[^']+)'\)", s):
                h = (p.parent / kim).resolve()
                self.assertIn(h, met, f"{p.name}: {kim} yok")
                v = verilen(h)
                for q in adlar.split(","):
                    ad = re.split(r"\s+as\s+|:", q.strip())[0].strip()
                    if ad:
                        n += 1
                        self.assertIn(ad, v, f"{p.relative_to(W)} · {kim} böyle bir ad vermiyor")
        self.assertGreater(n, 60)


class Belgeler(unittest.TestCase):
    """Belgede yazan bağlantı, ekran, seçenek, adres ve sayı gerçekten var."""
    BAGLANTI = {"benginn.github.io", "www.w3.org", "schemas.openxmlformats.org", "www.tradingview.com", "curl.se", "github.com", "ko-fi.com", "www.fca.org.uk", "xbrl.org", "www.xbrl.org"}      # yalnız tıklanan bağlantı ya da ad alanı; program istek atmaz

    @classmethod
    def setUpClass(cls):
        oku = lambda p: p.read_text(encoding="utf-8")
        cls.gizli = tuple(s.split()[0].lstrip("/") for s in oku(KOK / ".gitattributes").splitlines() if s.endswith(" export-ignore"))
        cls.md = {ad: oku(p) for p in [*KOK.glob("*.md"), *(KOK / "docs").glob("*.md")] for ad in [p.relative_to(KOK).as_posix()] if not ad.startswith(cls.gizli)}

    def test_baglantilar(self):
        """Dosya ve görüntüler yerinde; dışa verilmeyen nota bağlantı yok."""
        self.assertLessEqual({"README.md", "README.tr.md", "CONTRIBUTING.md", "SECURITY.md", "docs/arayuz.md", "docs/mimari.md", "docs/translating.md"}, set(self.md))
        baslik = lambda s: re.sub(r"[^\w\- ]", "", s.strip().lower().replace("i̇", "i")).replace(" ", "-")
        for ad, s in self.md.items():
            for x in re.findall(r"\]\(([^)\s]+)\)", s):
                if "://" in x:
                    continue
                yol, _, yer = x.partition("#")
                h = ((KOK / ad).parent / yol).resolve() if yol else KOK / ad
                self.assertTrue(h.is_file(), f"{ad}: {x}")
                self.assertFalse(h.relative_to(KOK).as_posix().startswith(self.gizli), f"{ad}: {x}")
                if yer:
                    self.assertIn(yer, [baslik(b) for b in re.findall(r"(?m)^#+ (.+)$", h.read_text(encoding="utf-8"))], f"{ad}: {x}")

    def test_ekran_kodlari(self):
        var = set(fn.REG) | {a for f in fn.REG.values() for a in f.alias}
        for ad in ("README.md", "README.tr.md", "CONTRIBUTING.md", "docs/mimari.md"):
            for x in set(re.findall(r"`([^`\n]+)`", self.md[ad])):
                if re.fullmatch(r"[A-Z]{1,5}", x) and x not in ("THYAO", "AAPL", "FX", "W", "HOSTS", "MINOR", "ALAN"):          # sembol, tür ve koddaki liste adları
                    self.assertIn(x, var, f"{ad}: {x}")
                elif re.fullmatch(r"\S+ [A-Z]{2,5}|[A-Z]{2,5} (m=\S+|[A-Z]+)", x) and x.split()[0] not in ("US", "KOD"):
                    self.assertIn(_gez.parse(x)[0], fn.REG, f"{ad}: {x}")

    def test_tablolar(self):
        """Mimari belgesi iki veritabanının bütün tablolarını sayıyor, olmayanı saymıyor."""
        s = self.md["docs/mimari.md"]
        b = s[s.index("**`data/market.db`**"):s.index("**`data/user.db`**")], s[s.index("**`data/user.db`**"):s.index("## Zamanlayıcı")].split("\n\n")[0]
        gec = {t for f in ("fund.py", "tutan.py") for t in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", (KOK / "bt" / "model" / f).read_text(encoding="utf-8"))}          # ilk kullanımda kurulanlar
        for x, d, var in zip(b, (db.mdb, db.udb), (gec, set())):
            var = var | {r[0] for r in d.tuples("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            yazan = {w for sat in x.splitlines() for w in re.findall(r"`([a-z_]+)`", sat.split("|")[1] if sat.startswith("|") else sat)}
            self.assertEqual(yazan, var)

    def test_ornek_ekran(self):
        """Arayüz belgesindeki örnek kopyalanınca çalışır; anlattığı olayların hepsi gerçekten yayımlanır."""
        s = self.md["docs/arayuz.md"]
        kod = re.search(r"```python\n(@fn\(\"(\w+)\".+?)```", s, re.S)
        h = {"d": [20260101 + i for i in range(20)], "c": [100.0 + i for i in range(20)], "h": [101.0 + i for i in range(20)]}
        inst.upsert([{"kind": "EQ", "code": "ZZZD", "name": "Deneme", "ccy": "TRY"}])
        inst.clear()
        self.addCleanup(inst.clear)
        self.addCleanup(db.mdb.ex, "DELETE FROM inst WHERE code='ZZZD'")
        self.addCleanup(fn.REG.pop, kod[2], None)
        exec(kod[1], {"fn": fn.fn, "bars": bars, "U": U, "NoData": errors.NoData})
        with mock.patch.object(bars, "hist", return_value=h):
            self.assertEqual([b["t"] for b in fn.run(kod[2], {"s": "ZZZD"})["blocks"]], ["tiles", "line"])
            self.assertEqual(fn.run(kod[2], {"s": "ZZZD", "n": "60"})["error"]["msg"], "ZZZD için 60 günlük geçmiş yok")
        olay = set(re.findall(r"`([a-z]+)`", re.search(r"(?m)^\| `topics` \|(.+)$", s)[1]))
        kaynak = "".join(p.read_text(encoding="utf-8") for p in (KOK / "bt").rglob("*.py"))
        self.assertEqual(olay, {x for f in fn.REG.values() for x in f.topics})
        self.assertLessEqual(olay, set(re.findall(r'publish\("([a-z]+)"', kaynak)))

    def test_secenekler(self):
        """README'deki seçenek listesi programın kendi listesiyle aynı."""
        r = subprocess.run([sys.executable, "-W", "ignore", "-m", "bt", "--help"], cwd=str(KOK), capture_output=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        prog = set(re.findall(r"--[a-z][a-z-]+", r.stdout)) - {"--help"}
        self.assertIn("--paketle", prog)
        for ad in ("README.md", "README.tr.md"):
            self.assertEqual(set(re.findall(r"--[a-z][a-z-]+", re.sub(r"<!--.*?-->", "", self.md[ad]))), prog, ad)

    def test_ayar_ekranindan_alintilar(self):
        """README'nin AYAR ekranından adıyla andığı kutu ve bölümler orada; kopya düğmesi de komutun uyarısını taşıyor."""
        s = (KOK / "bt" / "fn" / "ayar.py").read_text(encoding="utf-8")
        for x in ("Piyasa verisi de girsin", "Kişisel kayıtlarım da girsin", "Veri kaynakları"):
            self.assertIn(x, s)
        self.assertIn("internete koyma, başkasına verme", s)
        s = (KOK / "web" / "js" / "ui" / "kaynaksec.js").read_text(encoding="utf-8")
        x = "ABD ve dünya hisse fiyatları"                                              # README'nin gösterdiği anahtar, iki dilde
        self.assertIn(f"“{x}”", self.md["README.tr.md"])
        self.assertIn(f"'{x}'", s)
        self.assertIn(f"“{dil.yukle('en').metin(x)}”", self.md["README.md"])

    def test_istek_giden_adresler(self):
        """README “istek giden adreslerin tamamı” diyor: kodda adresi geçen her sunucu orada, orada yazan her sunucu kodda."""
        kod, kapi = set(), set()
        for p in [*(KOK / "bt").rglob("*.py"), *(KOK / "config").glob("*.csv")]:
            s = p.read_text(encoding="utf-8")
            kod |= set(re.findall(r"https?://([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-z]+)", s))
            kod |= {"wikipedia.org"} if ".wikipedia.org" in s else set()                  # dilin kodu adrese çalışırken eklenir
            if re.search(r"urlopen\(|HTTPS?Connection\(|create_connection\(", s):
                kapi.add(p.relative_to(KOK / "bt").as_posix())
        self.assertEqual(kapi, {"core/http.py", "server/main.py", "mcp.py", "arac/demo.py"})          # tek çıkış kapısı http.py; ötekiler yalnız kendi 127.0.0.1 adresine sorar
        kod -= {a for k in kaynak.hepsi().values() for u in [k.kosul] if u for a in [u.split("/")[2]] if not any(a == x or a.endswith("." + x) for q in kaynak.hepsi().values() for x in q.adres)}          # koşul sayfası tıklanan bağlantıdır
        for ad in ("README.md", "README.tr.md"):
            liste = next(x for x in self.md[ad].split("<details>") if "<!-- kaynaklar" in x).split("</details>")[0]
            self.assertEqual(set(re.findall(r"`([a-z0-9-]+(?:\.[a-z0-9-]+)+)`", liste)) - {"github.com"}, kod - self.BAGLANTI, ad)

    def test_borsa_sayisi(self):
        n = len(borsa.every())
        for ad, kalip, x in (("README.tr.md", r"(\d+) borsa daha", n - 2), ("README.md", r"(\d+) more exchanges", n - 2), ("docs/mimari.md", r"Öteki (\d+) borsa", n - 1)):
            self.assertEqual(set(re.findall(kalip, self.md[ad])), {str(x)}, f"{ad}: {kalip}")

    def test_bildirim(self):
        """NOTICE: her hazır liste sayılmış, her parçanın yeri doğru; pakete giren her lisanslı parça yazılı."""
        s = (KOK / "NOTICE").read_text(encoding="utf-8")
        for p in (KOK / "config").glob("*.csv"):
            self.assertRegex(s, rf"\b{p.stem}\b")
        for x in set(re.findall(r"(?:Location|Text): (\S+?/\S*)", s)) - {"runtime/"}:
            self.assertTrue((KOK / x).exists(), x)
        for d in ("web/vendor", "web/fonts", "bt/vendor"):
            for p in (KOK / d).iterdir():
                self.assertTrue(p.relative_to(KOK).as_posix() in s or f"{d}/" in s, p.name)

    def test_goruntuler(self):
        """Hepsi kullanılıyor, toplamı 2 MB'yi aşmıyor, içlerinde bilgisayardan kalma etiket yok."""
        fs = list((KOK / "docs" / "goruntu").iterdir())
        self.assertLessEqual(sum(f.stat().st_size for f in fs), 2 << 20)
        for f in fs:
            self.assertIn("docs/goruntu/" + f.name, self.md["README.md"] + self.md["README.tr.md"])
            b, i, tur = f.read_bytes(), 8, set()
            while i < len(b):
                tur.add(b[i + 4:i + 8])
                i += 12 + int.from_bytes(b[i:i + 4], "big")
            self.assertEqual(tur, {b"IHDR", b"IDAT", b"IEND"}, f.name)


if __name__ == "__main__":
    unittest.main()

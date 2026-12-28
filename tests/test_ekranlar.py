"""Bütün ekranlar iki depoda gezilir: bomboş (yeni kurulum, internet yok) ve uydurma küçük bir piyasa (tests/ornek.py).

Her gezi kendi sürecinde ve kendi geçici klasöründe çalışır; öteki testlerle hiçbir şey paylaşmaz. Bir sorun çıkarsa çıktıdaki komut aynen denenebilir.
"""
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from bt import fn
from bt.core import db, paths, tr
from bt.fn import _gez
from bt.model import inst

db.init()
fn.load_all()
inst.load_world()

# an, depo dolu mu, denetimlerin her seçeneği denensin mi
GEZILER = [("2026-12-24T19:30", True, True),        # bülten yeni gelmiş
           ("2026-12-28T11:00", True, False),       # seans açık, günün bülteni yok
           ("2026-12-27T12:00", True, False),       # pazar
           ("2027-01-01T00:30", True, False),       # yılın ilk günü: yılbaşından beri 0 gün
           ("2029-06-15T10:00", True, False),       # aylardır açılmamış program
           ("2026-12-24T19:30", False, True)]


# Örnek piyasada verisi olmayanlar. Ekran çökmez, nedenini yazar; örnek veri büyüyünce buradan silinir.
EKSIK = re.compile(r"!! (?:"
                   r"[^:]*\b(?:FARK|NEOLUR)\b.*(?:açılmıyor|açılmadı): |"                                        # tek yıllık rapor var; endekslerin uzun geçmişi yok
                   r"(?:EQ:FIYSZ|EQ:ESKIH|INT:9999\.T|INT:OLD\.L|INT:KUC\.DE) .*(?:önerilen ekran açılmıyor|kaynağa gidiyor): |"     # bilerek eksik kurulmuş hisseler
                   r"(?:FON|ETF):\w+ (?:TUTAN|NEOLUR) .*önerilen ekran açılmıyor: |EUB:\w+ NEOLUR |AAPL OLAY: yardımda|"
                   r"(?:RNO\.PA )?(?:ACS|ICR) +m=(?:SE|NO|FR|DE): veri depoda olduğu halde|"                       # öteki ülkelerin açığa satış ve yönetici bildirimleri
                   r"(?:[\w:.]+ )?(?:FKT|EQBT)[^:]*: veri depoda olduğu halde|WIRP İngiltere: yardımda|"            # yabancı borsaların toplu geçmişi ve İngiltere'nin faiz eğrisi örnekte yok
                   r"HELP (?:STRS|REEL|NEOLUR|N|FARK|ETFS|AYAR): ekranda olmayan seçenek)")


def sorunlar(metin: str) -> list:
    return [s for s in metin.splitlines() if s.startswith("!!") and not EKSIK.match(s)]


class Ekranlar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kok = tempfile.mkdtemp(prefix="bt-test-")
        cls.is_ = []
        for i, (an, dolu, hepsi) in enumerate(GEZILER):
            d = os.path.join(cls.kok, f"bt-test-{i}")
            os.mkdir(d)
            env = dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8")
            ek = [an] + ([] if hepsi else ["--sig"]) + (["--tam"] if dolu and hepsi else [])          # --tam: depo doluyken veri isteyen ekran da sorundur
            kod = "import sys; from tests import ornek; " + ("ornek.main(['kur', '2026-12-24T19:30']); " if dolu else "") + f"sys.exit(ornek.main({['gez'] + ek!r}))"
            cls.is_.append(subprocess.Popen([sys.executable, "-W", "ignore", "-c", kod], cwd=str(paths.ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8"))
        cls.cikti = [(p.communicate(timeout=1800)[0], p.returncode) for p in cls.is_]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kok, True)

    def test_dolu_depo(self):
        for (an, dolu, hepsi), (metin, kod) in zip(GEZILER, self.cikti):
            if dolu:
                with self.subTest(an=an):
                    self.assertIn(kod, (0, 1), metin[-5000:])
                    self.assertEqual(sorunlar(metin), [])
                    self.assertGreater(int(re.search(r"(\d+) deneme", metin).group(1)), 3000 if hepsi else 500)

    def test_bos_depo(self):
        """Yeni kurulumda veri yokken hiçbir ekran çökmez. Yardımdaki örnek hisseler henüz tanınmadığı için yalnız ölü bağlantılar sayılmaz."""
        metin = next(m for (_, dolu, _), (m, _) in zip(GEZILER, self.cikti) if not dolu)
        kotu = [s for s in metin.splitlines() if not re.match(r"(!! HELP.*: ölü bağlantı|!! .*ölü bağlantı .*sembol listesi inmedi|\d+ deneme)", s)]
        self.assertEqual(kotu, [])


class Komut(unittest.TestCase):
    def test_coz(self):
        for metin, x in (("THYAO GP", ("GP", "THYAO", "")), ("GP THYAO", ("GP", "THYAO", "")), ("gp", ("GP", None, "")), ("TOP", ("TOP", "", "")), ("türk hava yolları", (None, "türk hava yolları", "")), ("THYAO GP 5Y", ("GP", "THYAO", "5Y")),
                         ("GP 5y", ("GP", None, "5y")), ("SEKT Gıda ve içecek", ("SEKT", "", "Gıda ve içecek")), ("altın GP", ("GP", "altın", "")), ("", (None, None, "")), ("FA GARAN bilanco", ("FA", "GARAN", "bilanco")),
                         ("HELP GP", ("HELP", "", "GP")), ("GP HELP", ("HELP", "", "GP")), ("yardım grafik", ("HELP", "", "grafik")), ("GP ?", ("HELP", "", "GP")), ("grafik", ("GP", None, "")), ("GRAFİK thyao", ("GP", "thyao", "")),
                         ("THYAO altın COMP", ("COMP", "THYAO altın", ""))):
            self.assertEqual(_gez.parse(metin), x, metin)

    def test_sorun_yakalar(self):
        """Gezgin susuyorsa ekran sağlam demektir; susmaması gerektiği yerde susmadığı burada sınanır."""
        from bt.fn import ui as U
        t = lambda *b, **k: _gez.problems(dict({"blocks": list(b), "controls": []}, **k))
        self.assertEqual(t(U.note("Tamam")), [])
        self.assertIn("NaN", t(U.tiles([("a", float("nan"), "n2")]))[0])
        self.assertIn("sayısı farklı", t({"t": "line", "title": "G", "series": [{"d": [1, 2], "v": [1]}]})[0])
        self.assertIn("sıralı değil", t({"t": "line", "title": "G", "series": [{"d": [2, 1], "v": [1, 1]}]})[0])
        self.assertIn("ölü bağlantı", t(U.table("T", [U.col("a", "A")], [{"a": 1, "_cmd": "YOKBOYLE GP"}]))[0])
        self.assertEqual(t(), ["ekran boş"])
        self.assertIn("sembolün", t(U.note("Tamam"), controls=[{"id": "s", "label": "Adım", "type": "seg", "options": [["1", "1 dk"]], "value": "1"}])[0])
        self.assertIn("ZeroDivisionError", t(error={"kind": "hata", "msg": "x", "detail": "ZeroDivisionError: y"})[0])


@unittest.skipUnless(shutil.which("node"), "node yok: tarayıcı kodu sunucuyla karşılaştırılamadı")
class Tarayici(unittest.TestCase):
    """Aynı kuralı iki dilde yazan yerler: komut çözümü ve sayı biçimi."""

    def _node(self, kod, veri):
        with tempfile.TemporaryDirectory() as d:
            yol = os.path.join(d, "t.mjs")
            with open(yol, "w", encoding="utf-8") as f:
                f.write("globalThis.document={querySelector(){return null},createElement(){return {}},addEventListener(){}};globalThis.addEventListener=()=>{};globalThis.localStorage={getItem(){return null},setItem(){}};\n"
                        "import { readFileSync } from 'node:fs';const V=JSON.parse(readFileSync(0,'utf8'));\n" + kod)
            r = subprocess.run(["node", "--no-warnings", yol], input=json.dumps(veri), capture_output=True, encoding="utf-8", timeout=60)
        if r.returncode and ("Unexpected token 'export'" in r.stderr or "Cannot use import statement" in r.stderr):
            self.skipTest("node sürümü eski")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout)

    def _yol(self, *p):
        return (paths.WEB.joinpath("js", *p)).as_uri()

    def test_komut(self):
        adlar = list(fn.REG)
        kom = ["", "THYAO", "gp", "THYAO GP", "GP THYAO", "thyao gp 5y", "GP 5y", "GP 200g", "HELP GP", "GP help", "yardım grafik", "THYAO ?", "GRAFİK thyao", "İSL", "THYAO altın COMP", "SEKT Gıda ve içecek", "altın", "altın GP", "BTST THYAO sma(50) > sma(200)", "TOP HP", "HP TOP", "XU100/XU030 GP", "FA GARAN bilanco", "  FX  100 USD TRY ", "KAP", "KAP THYAO", "ISL 3", "KAP bilanço", "haber bilanço", "bilanço KAP", "MAC grafik", "HP grafik"]
        r = random.Random(5)
        kom += [" ".join(r.choice(adlar + ["THYAO", "garan", "5Y", "12", "ğüş", "USD"]) for _ in range(r.randint(1, 4))) for _ in range(400)]
        kom += [" ".join(r.choice([a for f in fn.REG.values() for a in (f.code, *f.alias)] + ["THYAO", "5Y"]) for _ in range(r.randint(2, 3))) for _ in range(400)]
        kom += [f.ex for f in fn.REG.values() if f.ex]
        fns = [{"code": f["code"], "alias": list(f["alias"]), "kinds": f["kinds"] or None, "opt": f["opt"] or None, "text": f["text"]} for f in fn.catalog()]
        js = self._node(f"""const {{ Cmd }} = await import('{self._yol('ui', 'cmd.js')}');
            const c = Object.create(Cmd.prototype), m = new Map(); for (const f of V.fns) for (const k of [f.code, ...f.alias]) m.set(k, f); c.app = {{ fns: m }};
            process.stdout.write(JSON.stringify(V.kom.map(t => {{ const r = c.parse(t); return r ? [r.fn, r.s, r.a] : [null, null, '']; }})));""", {"fns": fns, "kom": kom})
        for k, a in zip(kom, js):
            self.assertEqual(tuple(a), _gez.parse(k), k)

    def test_harita_adi(self):
        """Haritada bir satıra sığmayan ad ikiye bölünür, o da sığmazsa ilk sözcüğü kalır; 8 pikselin altı yazılmaz."""
        js = self._node(f"""globalThis.ResizeObserver = class {{ observe() {{}} }}; const {{ fitName }} = await import('{self._yol('ui', 'charts.js')}');
            process.stdout.write(JSON.stringify(V.map(x => fitName(...x))));""", [["Samsung", 200, 100], ["Samsung Biologics", 200, 100], ["Samsung Biologics", 60, 60], ["Samsung Biologics", 42, 60], ["Samsung Biologics", 60, 20], ["SOFTBANK", 30, 60], ["BOC Hong Kong", 52, 90]])
        self.assertEqual([x for x, _ in js], [["Samsung"], ["Samsung Biologics"], ["Samsung", "Biologics"], ["Samsung…"], ["Samsung…"], ["SOFTBANK"], ["BOC Hong", "Kong"]])
        self.assertEqual([f >= 8 for _, f in js], [True] * 5 + [False, True])

    def test_sayi(self):
        r = random.Random(3)
        xs = [0, -0.0, 0.5, 1.5, 2.5, 12.5, -12.5, 0.125, 1.005, 2.675, -0.004, 0.005, -0.005, 340.525, 999.5, 999.95, 1000, 999499, 999500, 999999, 1e6, 99.95e6, 1.2345e9, 999.6e9, 1e12, 7.5e15, 1e-9, -1234567.895]
        xs += [round(r.uniform(-1, 1) * 10 ** r.randint(-3, 14), r.randint(0, 6)) for _ in range(3000)]
        js = self._node(f"""const F = await import('{self._yol('core', 'fmt.js')}');
            process.stdout.write(JSON.stringify(V.map(x => [F.num(x, 0), F.num(x, 2), F.sgn(x, 1), F.pct(x, 0), F.pct(x, 1, true), F.pct(x, 2), F.big(x), F.big(x, 1)])));""", xs)
        for x, a in zip(xs, js):
            self.assertEqual(a, [tr.fmt(x, 0), tr.fmt(x, 2), tr.fmt(x, 1, True), tr.pct(x, 0), tr.pct(x, 1, True), tr.pct(x, 2), tr.big(x), tr.big(x, 1)], x)

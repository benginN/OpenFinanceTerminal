"""Tanıtım sitesi: uydurma adlar gerçekleriyle çakışmaz, tarayıcı katmanı kayıtları dışa aktarıcının yazdığı adla bulur, sayfada kökten adres kalmaz."""
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bt.arac import demo, ornek_abd

KOK = Path(__file__).resolve().parents[1]


def kodlar(ad: str, sutun: str) -> set:
    with open(KOK / "config" / ad, encoding="utf-8") as f:
        return {r[sutun].upper() for r in csv.DictReader(x for x in f if not x.startswith("#")) if r.get(sutun)}


class OrnekPiyasa(unittest.TestCase):
    def test_kodlar_gercek_degil(self):
        k = [x["k"] for x in ornek_abd.sirketler()]
        self.assertGreaterEqual(len(k), 140)
        self.assertEqual(len(k), len(set(k)))
        self.assertEqual(set(k) & kodlar("sec_cik.csv", "kod"), set())
        self.assertLessEqual(set(demo.SIRKET) | set(demo.ADLAR[x] for x in demo.ADLAR if x.isupper()), set(k) | {"Quobalt"})

    def test_on_bir_sektor(self):
        self.assertEqual(len({x["sk"] for x in ornek_abd.sirketler()}), 11)


class Disari(unittest.TestCase):
    def test_kokten_adres_kalmaz(self):
        with tempfile.TemporaryDirectory(prefix="bt-test-") as t:
            yer = Path(t)
            demo.kabuk(yer, (KOK / "web" / "index.html").read_text(encoding="utf-8"), b"globalThis.BT_DIL={};", 1798158600)
            for f in yer.rglob("*"):
                if f.suffix in (".js", ".css", ".html", ".webmanifest") and "vendor" not in f.parts:
                    kalan = [x for x in re.findall(r"""(?:src|href)=["']/[^"']*|url\(["']?/[^)]*|from ["']/[^"']*|import\([`"']/[^)]*|["'`]/(?:js|css|fonts|vendor)/[^"'`]*""", f.read_text(encoding="utf-8"))]
                    self.assertEqual(kalan, [], f.name)
            s = (yer / "index.html").read_text(encoding="utf-8")
            self.assertLess(s.index("BT_DEMO"), s.index("js/app.js"))
            for x in ("og:image", 'name="description"', demo.DEPO, "invented companies and prices"):
                self.assertIn(x, s)
            self.assertTrue((yer / ".nojekyll").exists())
            self.assertFalse((yer / "giris.html").exists())

    def test_program_demo_katmanini_yuklemez(self):
        self.assertNotIn("demo", (KOK / "web" / "index.html").read_text(encoding="utf-8"))

    def test_temizlik(self):
        t = demo.Temiz(["/tmp/x/bt-test-0"])
        d = t.ekran({"fn": "GP", "wait": ["a"], "src": [{"src": "Yahoo Finance", "as_of": "2026-12-24"}], "warn": ["Prices are downloading in the background", "kalan"], "blocks": [{"t": "note", "text": "CNBC, see https://www.sec.gov/x and AAPL in /tmp/x/bt-test-0/log", "v": 1.23456789}]})
        self.assertEqual(d["src"][0]["src"], "Sample data")
        self.assertEqual(d["warn"], ["kalan"])
        self.assertNotIn("wait", d)
        b = json.dumps(d["blocks"])
        for x in ("sec.gov", "CNBC", "AAPL", "/tmp/"):
            self.assertNotIn(x, b)
        self.assertEqual(d["blocks"][0]["v"], 1.23457)
        self.assertEqual(demo.yuvarla(float("nan")), None)
        self.assertEqual(demo.yuvarla(1798146000.0), 1798146000)

    @unittest.skipUnless(shutil.which("node"), "node yok")
    def test_tarayici_ayni_adi_bulur(self):
        ilk, p = {"f": "D", "log": "0", "n": "5"}, {"n": 10, "f": "D", "log": True, "ind": "sma:20", "cmp": ""}
        semb = [["US:NRVN", "NRVN", "Norvane Systems Inc.", "US", "US"], ["CMD:XAUUSD", "XAUUSD", "Gold, ounce", "Commodity", "CMD"]]
        js = "globalThis.BT_DEMO={};" + (KOK / "web/js/core/demo.js").read_text(encoding="utf-8") + f"""
          const i=BT_DEMO.ic, s={json.dumps(semb)}, z=[["why did {{s}} fall","NEDEN","{{s}}",""],["gold","DES","CMD:XAUUSD",""]];
          console.log(JSON.stringify([i.anahtar({json.dumps(p)},{json.dumps(ilk)}), i.bul(s,'norvane')[0], i.soz(z,s,'Why did NRVN fall?'), i.soz(z,s,'gold'), i.ara(s,'ounce').length, i.bul(s,'zzzz')]))"""
        r = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(r, [demo.anahtar(p, ilk), "US:NRVN", {"fn": "NEDEN", "s": "US:NRVN", "a": ""}, {"fn": "DES", "s": "CMD:XAUUSD", "a": ""}, 1, None])


if __name__ == "__main__":
    unittest.main()

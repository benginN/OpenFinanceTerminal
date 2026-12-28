"""Bütün ekranlar aynı anda açıkken arka plan işleri bitince her şey durulmalı.

Açık panel sunucudan gelen haberle yenilenir. Arkadaki iş, olmadığında da haber verirse yenilenen ekran onu yeniden başlatır ve döngü hiç bitmez.
Kaynaklar burada kapalıdır: bütün indirmeler başarısız olur, haberler yine de kesilmelidir. Tarayıcı istemez; panelin kuralı web/js/ui/panel.js ile aynıdır.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from tests.test_arayuz import Sunucu

SEMBOL = ("THYAO", "AAPL", "USDTRY")
HEMEN = ("user", "eod", "snap", "fin")          # bu haberlerde panel sırasını beklemeden yenilenir
SAKIN, EN_COK = 8.0, 90.0                       # saniye: bu kadar süre kimse yenilenmezse durulmuştur; bu kadar sürede durulmazsa döngü vardır


class Panel:
    def __init__(self, yol: str):
        self.yol, self.doc, self.vakit, self.mesgul = yol, {}, 0.0, False

    def haber(self, konu: str, v: dict) -> None:
        d = self.doc
        if konu == "fresh":
            ilgili = v.get("new") and v.get("key") in (d.get("wait") or ())
        else:
            ilgili = konu in HEMEN and konu in (d.get("topics") or ()) and (konu != "fin" or v.get("code") in (None, (d.get("sym") or {}).get("code")))
        if ilgili and not self.vakit:
            self.vakit = time.time() + 0.25


class Dongu(unittest.TestCase):
    def test_acik_ekranlar_durulur(self):
        s = Sunucu()
        self.addCleanup(s.sil)
        ps = [Panel(f"fn/{f['code']}" + (f"?s={x}" if x else "")) for f in s.get("boot")["fns"]
              for x in (() if f.get("kinds") else ("",)) + (SEMBOL if f.get("kinds") or f.get("opt") else ())]
        olay, yenilenen = Counter(), Counter()
        akis = urllib.request.urlopen(s.url + "api/events", timeout=300)
        self.addCleanup(akis.close)

        def dinle():
            konu = ""
            try:
                for ln in akis:
                    a, _, b = ln.decode().strip().partition(":")
                    if a == "event":
                        konu = b.strip()
                    elif a == "data":
                        olay[konu] += 1
                        v = json.loads(b)
                        for p in ps:
                            p.haber(konu, v if isinstance(v, dict) else {})
            except (OSError, ValueError, AttributeError, http.client.HTTPException):
                pass                                         # deneme bitti, sunucu kapandı

        def sor(p):
            try:
                with urllib.request.urlopen(s.url + "api/" + p.yol, timeout=90) as r:
                    p.doc = json.loads(r.read())
            except urllib.error.HTTPError as e:              # sembolü tanımayan ekran; açık kalır
                with e:
                    p.doc = json.loads(e.read())
            finally:
                p.mesgul = False
        threading.Thread(target=dinle, daemon=True).start()
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(sor, ps))
            t0 = son = time.time()
            while time.time() - son < SAKIN:
                now = time.time()
                if now - t0 > EN_COK:
                    self.fail(f"{EN_COK:.0f} saniyede durulmadı. Gelen haberler: {dict(olay)}; en çok yenilenenler: {yenilenen.most_common(6)}")
                for p in ps:
                    if p.vakit and now >= p.vakit and not p.mesgul:
                        p.vakit, p.mesgul = 0.0, True
                        yenilenen[p.yol] += 1
                        ex.submit(sor, p)
                    if p.mesgul:
                        son = now
                time.sleep(0.05)
        self.assertGreater(len(ps), 150)
        self.assertGreater(olay["fresh"], 0, "haber akışı dinlenmemiş")


if __name__ == "__main__":
    unittest.main()

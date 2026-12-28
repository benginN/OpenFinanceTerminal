"""README'deki görüntüler: tanıtım sitesinin uydurma piyasasından çekilir. Ekranlar değişince yenilenir; Chrome ister.

    python3 -m tests.goruntu                       # siteyi geçici klasöre üretir (iki dakika), hepsini çeker
    python3 -m tests.goruntu /tmp/site portfoy     # daha önce üretilmiş siteden, yalnız biri
"""
from __future__ import annotations

import functools
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

from bt.arac import demo
from tests.tarayici import Tarayici, chrome

KOK = Path(__file__).resolve().parents[1]
YER = KOK / "docs" / "goruntu"
HAZIR = "window.bt?.ws?.active?.doc && !document.querySelector('.busy,.sk0')"
# dosya adı: komutlar; birden çoksa yan yana paneller
EKRAN = {"paneller": ("NRVN GP", "NRVN FA", "IMAP"), "ana-ekran": ("TOP",), "grafik": ("NRVN GP",), "mali-tablo": ("NRVN FA",), "tarayici": ("EQS",), "sirket": ("NRVN",), "portfoy": ("PORT",)}


class Sessiz(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a) -> None:
        pass


def main(ad) -> int:
    if not chrome():
        print("Chrome, Chromium ya da Edge bulunamadı", file=sys.stderr)
        return 1
    yer = Path(ad.pop(0)) if ad and Path(ad[0]).is_dir() else None
    bozuk = 0
    with tempfile.TemporaryDirectory(prefix="bt-goruntu-") as d:
        if not yer:
            yer = Path(d) / "site"
            demo.main([str(yer)])
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Sessiz, directory=str(yer)))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        with Tarayici() as t:
            for k in ad or EKRAN:
                p = t.sayfa(f"http://127.0.0.1:{s.server_port}/", 1280, 800)
                w, h, kat = (1500, 950, 1.2) if len(EKRAN[k]) > 1 else (1280, 800, 1.25)      # hepsi birlikte 2 MB'ı geçmesin (test_depo)
                p.cmd("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": kat, "mobile": False})
                p.bekle(HAZIR, 20)
                time.sleep(1)
                p.js("document.querySelector('.tur .trx')?.click()")                         # ilk gelişte açılan tur
                for i, c in enumerate(EKRAN[k]):
                    p.bekle(HAZIR, 20)
                    p.js(f"bt.exec({json.dumps(c)}, {{split: {json.dumps(i > 0)}}})")
                    time.sleep(0.5)
                p.bekle(HAZIR, 20)
                time.sleep(1.5)                              # grafikler çizilsin
                p.js("document.activeElement?.blur()")
                p.resim(str(YER / f"{k}.png"))
                n = p.js("bt.ws.count()")
                hata = p.hata or n != len(EKRAN[k]) and f"{n} panel görünüyor"
                bozuk += bool(hata)
                print(f"{k}.png {(YER / (k + '.png')).stat().st_size // 1024} KB" + (f"  HATA: {hata}" if hata else ""))
                p.kapat()
        s.shutdown()
    return bool(bozuk)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

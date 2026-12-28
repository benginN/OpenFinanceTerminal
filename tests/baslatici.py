"""Başlatıcının kendisini sınar: program boş bir veri klasörüyle, ağa çıkmadan açılıyor, yanıt veriyor ve düzgün kapanıyor mu?

    python3 -m tests.baslatici               bu bilgisayarın başlatıcısı: Mac'te start.command, Linux'ta start.sh, Windows'ta start.bat
    python3 -m tests.baslatici baslat.sh     başka bir dosya

Gerçek dosya, gerçek süreç, gerçek kapı. GitHub'daki sınama (.github/workflows/sinama.yml) bunu üç işletim sisteminde de çalıştırır.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Dict, List

KOK = Path(__file__).resolve().parent.parent
WIN = os.name == "nt"
SURE = 90                                  # saniye; ilk açılışta depo da kurulur


def _al(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.read()


def dene(dosya: str = "", dil: str = "en") -> Dict[str, object]:
    """Başlatıcıyı çalıştırır, yanıt bekler, kapatır. Dönen: kaç saniyede açıldı, çıkış kodu, penceredeki yazı. Bir adım olmazsa AssertionError."""
    dosya = dosya or ("start.bat" if WIN else "start.command" if sys.platform == "darwin" else "start.sh")
    komut: List[str] = (["cmd", "/c"] if WIN else ["/bin/sh"]) + [str(KOK / dosya)]
    d = Path(tempfile.mkdtemp(prefix="bt-test-"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        kapi = s.getsockname()[1]
    ortam = dict({k: v for k, v in os.environ.items() if not k.startswith("BT_")}, BT_DATA_DIR=str(d / "bt-test-veri"), BT_PYTHON=sys.executable, BT_LANG=dil, PYTHONIOENCODING="utf-8")
    yazi = d / "pencere.txt"
    p, t0 = None, time.monotonic()
    try:
        with open(yazi, "wb") as f:
            # Windows'ta kapatma işareti yalnız ayrı süreç grubuna gider; girdi boş: "toplu iş sonlandırılsın mı" sorusu beklemez
            p = subprocess.Popen(komut + ["--offline", "--no-browser", "--port", str(kapi)], cwd=str(d), env=ortam, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WIN else 0)
        oku = lambda: yazi.read_text(encoding="utf-8", errors="replace")
        while True:
            assert p.poll() is None, f"{dosya} açılmadan kapandı (kod {p.returncode}):\n{oku()}"
            assert time.monotonic() - t0 < SURE, f"{dosya} {SURE} saniyede yanıt vermedi:\n{oku()}"
            try:
                v = json.loads(_al(f"http://127.0.0.1:{kapi}/api/ping"))
                break
            except OSError:
                time.sleep(0.25)
        sure = time.monotonic() - t0
        assert v.get("app") == "bt", v
        assert b"<html" in _al(f"http://127.0.0.1:{kapi}/"), "ana sayfa gelmedi"
        p.send_signal(signal.CTRL_BREAK_EVENT if WIN else signal.SIGTERM)
        kod = p.wait(30)
        assert WIN or kod == 0, f"çıkış kodu {kod}:\n{oku()}"          # Windows'ta kodu cmd.exe verir, programın kendisi değil
        with socket.socket() as s:
            s.settimeout(2)
            assert s.connect_ex(("127.0.0.1", kapi)) != 0, "program kapanmadı, kapı hâlâ yanıt veriyor"
        assert ("Shutting down" if dil == "en" else "Kapatılıyor") in oku(), f"düzgün kapanmadı:\n{oku()}"
        return {"dosya": dosya, "sn": round(sure, 1), "kod": kod, "yazi": oku()}
    finally:
        if p and p.poll() is None:
            p.kill()
            p.wait(10)
        shutil.rmtree(d, ignore_errors=True)


def main(a: List[str]) -> int:
    for x in a or [""]:
        r = dene(x)
        print(f"{r['dosya']}: {r['sn']} saniyede açıldı, yanıt verdi, kapandı (kod {r['kod']})\n{r['yazi']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

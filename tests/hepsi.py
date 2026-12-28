"""Bütün test modülleri, her biri kendi sürecinde: birinin deposu ötekini etkilemez, birkaçı aynı anda koşar.

    python3 -m tests.hepsi                 # test_arayuz (Chrome ister) ile test_ekranlar dışında hepsi
    python3 -m tests.hepsi dil komut       # yalnız adı yazılanlar
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

YER = Path(__file__).resolve().parent
AYRI = {"test_arayuz", "test_ekranlar"}


def kos(ad: str) -> tuple:
    t = time.time()
    try:
        r = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "tests." + ad], cwd=str(YER.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900,
                           env={**{k: v for k, v in os.environ.items() if k != "BT_DATA_DIR"}, "PYTHONIOENCODING": "utf-8"})          # her süreç kendi geçici deposunu açar (tests/__init__.py)
        return ad, r.returncode, r.stdout.decode("utf-8", "replace"), time.time() - t
    except subprocess.TimeoutExpired as e:
        return ad, 1, (e.stdout or b"").decode("utf-8", "replace") + "\n15 dakikada bitmedi", time.time() - t


def main(adlar) -> int:
    xs = ["test_" + a.replace("test_", "") for a in adlar] or [p.stem for p in sorted(YER.glob("test_*.py")) if p.stem not in AYRI]
    bozuk = []
    with ThreadPoolExecutor(max(2, min(4, os.cpu_count() or 2))) as h:
        for ad, kod, yazi, sn in h.map(kos, xs):
            print(f"{'OK   ' if not kod else 'HATA '} {ad} {sn:.0f} sn", flush=True)
            if kod:
                bozuk.append(ad)
                print(yazi[-12000:], flush=True)
    print(f"{len(xs)} modül, {len(bozuk)} hatalı" + (": " + " ".join(bozuk) if bozuk else ""))
    return bool(bozuk)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))

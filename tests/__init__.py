"""Testler gerçek veriye ve internete dokunmaz: geçici klasör, çevrimdışı kip.  Çalıştır: python3 -m unittest"""
import atexit
import os
import shutil
import sys
import tempfile

if not os.path.basename(os.environ.get("BT_DATA_DIR", "").rstrip("/\\")).startswith("bt-test-"):      # test klasörü verilmişse o kullanılır (testlerin açtığı süreçler)
    os.environ["BT_DATA_DIR"] = tempfile.mkdtemp(prefix="bt-test-")
    atexit.register(shutil.rmtree, os.environ["BT_DATA_DIR"], True)
os.environ["BT_OFFLINE"] = "1"
os.environ.setdefault("BT_LANG", "tr")       # ekranlar kaynak diliyle sınanır; çeviriyi tests/test_dil.py sınar
for _s in (sys.stdout, sys.stderr):          # Windows konsolu ve boru hattı bazı harfleri basamaz; test bu yüzden düşmesin
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(errors="replace")

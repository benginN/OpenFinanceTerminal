"""Kendi bilgisayarında çalışan piyasa terminali. Yalnız Python standart kütüphanesi (3.9+)."""
import re

VERSION = "1.0.0"
AD = "OpenFinanceTerminal"      # programın adı. Değişince README.md, README.tr.md ve NOTICE da değişmeli (tests/test_depo.py karşılaştırır)
SAYFA = "https://github.com/benginN/OpenFinanceTerminal"          # programın herkese açık sayfası; istemci adında ve HELP'te görünür
DESTEK = "https://ko-fi.com/bengin"
KISA = re.sub(r"[^a-z0-9]+", "", AD.translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")).lower())          # dosya, klasör ve bağlantı adlarında

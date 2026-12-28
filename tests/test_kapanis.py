"""Okuma sürerken kapanış: süreç çökmemeli."""
import subprocess
import sys
import unittest

from bt.core import paths

KOD = """
import threading, time
from bt.core import db
db.init()
def oku():
    try:
        while True:
            db.mdb.val("WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM t WHERE x < ?) SELECT SUM(x) FROM t", 5000)
    except Exception:
        pass
for _ in range(3):
    threading.Thread(target=oku, daemon=True).start()
time.sleep(0.2)
db.close()
"""


class Kapanis(unittest.TestCase):
    def test_okuma_surerken(self):
        for _ in range(3):
            r = subprocess.run([sys.executable, "-c", KOD], cwd=str(paths.ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])

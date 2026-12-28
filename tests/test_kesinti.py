"""Kaynaklar yokken ve hiç yanıt vermezken ekranlar.

1. Uydurma piyasadan her seferinde bir kaynağın bütün verisi silinir. O kaynağı asıl konu edinmeyen hiçbir ekran kapanmamalı.
2. Depo dolu ama her şey bayatken kaynaklar yanıt vermeden bekletir. Ekranlar eldeki veriyle birkaç saniyede açılmalı.

Her ölçüm kendi sürecinde ve kendi geçici klasöründe yürür: python3 -m tests.test_kesinti <ad>
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

AN = "2026-12-24T19:30"
_kv = lambda *k: "DELETE FROM kv WHERE " + " OR ".join(f"k LIKE '{x}%'" for x in k)
DIS = "('W','CMD','FX','RT','CRY','US')"
# kaynak → (silinenler, asıl konusu o kaynak olan ekranlar ya da EKRAN|SEMBOL|EK, bütün verisi o kaynaktan gelen sembol türleri)
KAYNAK = {
    "tam": ([], "", ""),
    "makro": (["DELETE FROM obs", "DELETE FROM series", _kv("imf:", "evds", "rip:", "tcmb", "wb", "fx:resmi", "ulke:")], "MAC SERI EVDS ECFC ECST WECO WIRP NABIZ", "MAC"),
    "tufe": (["DELETE FROM obs WHERE id LIKE 'TUFE%'", "DELETE FROM series WHERE id LIKE 'TUFE%'"], "MAC||TUFE.Y", "MAC"),
    "tlref": (["DELETE FROM obs WHERE id='TLREF'", "DELETE FROM series WHERE id='TLREF'"], "", ""),
    "dunya": ([f"DELETE FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind IN {DIS})", f"DELETE FROM wbars WHERE inst IN (SELECT id FROM inst WHERE kind IN {DIS})",
               "DELETE FROM quotes WHERE sym NOT LIKE 'EQ:%' AND sym NOT LIKE 'IDX:%'", _kv("cot", "crypto", "news", "takvim", "hist:")], "WEI FX EMT KRP WB GC COT CORR SPRD MKT BETA|IDX:XU100| NEDEN|NVDA|", "W CMD FX RT CRY US INT"),
    "isyatirim": (["DELETE FROM fin", "DELETE FROM fin_state", "DELETE FROM quotes WHERE sym LIKE 'EQ:%' OR sym LIKE 'IDX:%'", "DELETE FROM target", "DELETE FROM yab", "DELETE FROM ca", _kv("card", "gip")],
                  "FA RV DCF ERN SKOR EE GIP YAB ANR OLAY CACS BORC GELIR EQBT", ""),
    "kap": (["DELETE FROM kap", "DELETE FROM kap_sym", "DELETE FROM kap_days", _kv("kap", "ern")], "KAP ICR ORT", ""),
    "bist": (["DELETE FROM viop", "DELETE FROM ttb", "DELETE FROM bist", "DELETE FROM members", "DELETE FROM obs WHERE id='TLREF'", "DELETE FROM series WHERE id='TLREF'", _kv("ipos", "bist", "eurobond", "viop", "gk:")],
             "ACS VIOP OMON BOND EUB YAS HARZ IMOV LIKI TAVAN FKT GC|RT:TR2Y|", "FUT OPT BOND EUB"),
    "fon": (["DELETE FROM funds", "DELETE FROM fund_d", "DELETE FROM fund_a", "DELETE FROM bars WHERE inst IN (SELECT id FROM inst WHERE kind='FON')", _kv("fon:")], "FON", "FON"),
}


def olc(ad: str) -> None:
    """Silme ve gezinti; sonuç son satırda JSON."""
    from tests import ornek
    ornek.saat(AN)
    from bt.core import db
    from bt.core.db import mdb
    db.init()
    for q in KAYNAK[ad][0]:
        mdb.ex(q)
    from bt import fn
    from bt.fn import _gez, strateji
    strateji.SABIR = 60                    # yavaş makinede de hesabın sonucu görülsün
    _gez._start(None)
    out = {}
    for kod, p in _gez.tasks(None, 1):
        r = fn.run(kod, dict(p))
        e = r.get("error")
        out[f"{kod}|{p.get('s') or ''}|{p.get('a') or ''}"] = [e["kind"], e["msg"], e.get("detail") or ""] if e else ["", " ".join(r.get("warn") or []), ""]
    print("\n" + json.dumps(out, ensure_ascii=False))


def zincir(xs) -> float:
    """Birbirinin ardından gelen beklemelerin en uzun toplamı. xs: [(başı, sonu, izin verilen süre)]. Aynı anda beklenenler toplanmaz: yüklü makinede
    yirmi iş parçacığının geç geç başlaması ekranın beklemesi değildir."""
    son = []
    for a, b, sn in sorted(xs, key=lambda x: x[1]):
        son.append((b, sn + max((y for z, y in son if z <= a + 0.01), default=0.0)))
    return max((y for _, y in son), default=0.0)


def beklet() -> None:
    """Kaynaklar 30 saniye susar; her ekranın susan kaynak başında geçirdiği süre. Hesap süresi sayılmaz, sonuç makinenin yüküne bağlı olmasın."""
    from tests import ornek
    ornek.saat(AN)
    from bt.core import db, errors, req
    from bt.core.db import mdb
    db.init()
    from bt import fn
    from bt.fn import _gez
    _gez._start(None)
    for q in ("UPDATE kv SET fetched=fetched-30*86400", "UPDATE series SET updated=updated-30*86400", "UPDATE quotes SET fetched=fetched-86400", "UPDATE fin_state SET last_ok=last_ok-90*86400"):
        mdb.ex(q)
    sayac, susan, ara = [], set(), {}

    def sus(src, url, **kw):
        left = req.left()
        if left is not None:                   # ekranın kendi iş parçacığı kaynağı doğrudan bekliyor
            sayac.append(src)
        susan.add(threading.current_thread().name)
        time.sleep(30 if left is None else max(0.0, min(30.0, left)))
        raise errors.FetchError(errors.TRANSIENT, "yanıt yok")
    for m in list(sys.modules.values()):
        if getattr(m, "__name__", "").startswith("bt.") and callable(getattr(m, "fetch", None)):
            m.fetch = sus
    os.environ.pop("BT_OFFLINE", None)
    asil = req.run

    def olcen(key, *a, **k):
        t, r = time.monotonic(), req._req.get()
        try:
            return asil(key, *a, **k)
        except errors.Slow:
            if "arka " + key in susan:
                izin = k.get("wait", a[1] if len(a) > 1 else 0.0)
                ara.setdefault(id(r), []).append((t, time.monotonic(), izin if r is None else min(izin, max(0.0, r.until - t))))
            raise
    req.run = olcen

    def bir(kod):
        f = fn.REG[kod]
        with req.screen() as q:
            r = fn.run(kod, {"s": "EQ:THYAO" if "EQ" in (f.kinds or ()) else ""})
            sn = zincir(ara.pop(id(q), []))
        return kod, round(sn, 1), (r.get("error") or {}).get("msg") or ""
    with ThreadPoolExecutor(12) as ex:
        out = list(ex.map(bir, sorted(fn.REG)))
    print("\n" + json.dumps({"sure": out, "dogrudan": sorted(set(sayac))}, ensure_ascii=False), flush=True)
    os._exit(0)


class Kesinti(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        from bt.core import paths
        cls.kok = tempfile.mkdtemp(prefix="bt-test-")
        ilk = os.path.join(cls.kok, "bt-test-ilk")
        os.mkdir(ilk)
        ortam = lambda d: dict(os.environ, BT_DATA_DIR=d, BT_OFFLINE="1", PYTHONIOENCODING="utf-8")
        subprocess.run([sys.executable, "-W", "ignore", "-m", "tests.ornek", "kur", AN], cwd=str(paths.ROOT), env=ortam(ilk), check=True, stdout=subprocess.DEVNULL)

        def kos(ad):
            d = os.path.join(cls.kok, "bt-test-" + ad)
            shutil.copytree(ilk, d)
            p = subprocess.run([sys.executable, "-W", "ignore", "-m", "tests.test_kesinti", ad], cwd=str(paths.ROOT), env=ortam(d), stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", timeout=600)
            shutil.rmtree(d, True)
            try:
                return json.loads(p.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                raise AssertionError(f"{ad} ölçümü çalışmadı: {p.stderr[-3000:]}")
        with ThreadPoolExecutor(5) as ex:
            adlar = list(KAYNAK) + ["beklet"]
            cls.r = dict(zip(adlar, ex.map(kos, adlar)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kok, True)

    def test_bir_kaynak_yokken(self):
        tam = self.r["tam"]
        for ad, (_, ekran, tur) in KAYNAK.items():
            with self.subTest(kaynak=ad):
                self.assertGreater(len(self.r[ad]), 200)
                olagan = lambda k: k in ekran.split() or k.split("|")[0] in ekran.split() or k.split("|")[1].split(":")[0] in tur.split()
                kotu = [f"{k}: {x[1]} {x[2]}" for k, x in self.r[ad].items() if x[0] == "hata" or x[0] and not tam[k][0] and not olagan(k)]
                self.assertEqual(kotu, [], f"{ad} kaynağı yokken kapanan ekranlar")

    def test_eksik_veri_ekranda_yazar(self):
        """Boş kalan sayının nedeni ekranda görünür."""
        self.assertIn("TLREF", self.r["tlref"]["COMP|EQ:GARAN|"][1])
        self.assertNotIn("okunamayan", self.r["tam"]["COMP|EQ:GARAN|"][1])

    def test_zincir(self):
        yan = [(i * 0.13, i * 0.13 + 5.1, 5.0) for i in range(23)]                      # 23 kaynak yan yana, sonuncusu üç saniye geç başlamış
        self.assertEqual(zincir(yan), 5.0)
        self.assertEqual(zincir(yan + [(8.0, 10.6, 2.5)]), 7.5)                          # ardından gelen gerçek bekleme sayılır
        self.assertEqual(zincir([(0, 5, 5.0), (0, 2.5, 2.5), (2.5, 5, 2.5), (5, 7.5, 2.5)]), 7.5)
        self.assertEqual(zincir([]), 0.0)

    def test_kaynak_yanit_vermezse(self):
        r = self.r["beklet"]
        self.assertGreater(len(r["sure"]), 70)
        self.assertEqual(r["dogrudan"], [], "Bu kaynaklar ekranın kendi iş parçacığında bekleniyor")
        self.assertGreater(max(x[1] for x in r["sure"]), 2, "ölçüm hiçbir beklemeyi görmedi")
        self.assertEqual([x for x in r["sure"] if x[1] > (12 if x[0] == "GIP" else 7)], [], "Kaynak susunca geç açılan ekranlar")


if __name__ == "__main__":
    beklet() if sys.argv[1] == "beklet" else olc(sys.argv[1])

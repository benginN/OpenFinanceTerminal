"""Dışarıya verilen veri: yapay zekâ araçları (bt/mcp.py, bt/yz.py), CSV ve JSON adresleri (bt/server/disa.py), Python istemcisi (istemci/terminal.py).

MCP sunucusu gerçek bir istemcinin yaptığı gibi alt süreç olarak başlatılır ve standart girdi çıktıdan konuşulur. Piyasa uydurmadır (tests/ornek.py).
"""
import csv
import hashlib
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from urllib.parse import quote

from bt import KISA, mcp, yz
from bt.core.errors import UserError
from bt.fn import ui as U
from bt.server import disa

KOK = Path(__file__).resolve().parent.parent
AN = "2026-12-24T19:30"
YENI = {mcp.ON + "protocolVersion": mcp.YENI, mcp.ON + "clientCapabilities": {}, mcp.ON + "clientInfo": {"name": "deneme", "version": "1"}}
GIZLI = """
    from bt.core import db, settings
    from bt.core.db import udb
    import time
    db.init()
    t = time.time()
    udb.ex("UPDATE pf SET name='GIZLIPF' WHERE id=1")
    udb.ex("INSERT INTO notes(sym,title,body,tags,created,updated) VALUES('EQ:THYAO','GIZLINOT','GIZLIMETIN','',?,?)", t, t)
    udb.ex("INSERT INTO watch(name,ord,syms) VALUES('GIZLILISTE',-1,'EQ:SISE,EQ:TUPRS')")
    udb.ex("INSERT INTO screens(name,spec,created) VALUES('GIZLITARAMA','{}',?)", t)
    udb.ex("INSERT INTO alerts(sym,field,op,value,note,active,repeat,created) VALUES('EQ:THYAO','px','>','7654.321','GIZLIALARM',1,0,?)", t)
    settings.put("btst.saved", [{"n": "GIZLISTRATEJI", "g": "px>sma50", "c": "px<sma50"}])
    settings.put("lan.key", "GIZLIANAHTAR")
"""


def calistir(kod: str, klasor: str, **env) -> str:
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", textwrap.dedent(kod)], cwd=str(KOK), capture_output=True, encoding="utf-8", timeout=300,
                       env=dict(os.environ, BT_DATA_DIR=klasor, BT_OFFLINE="1", BT_LANG="en", PYTHONIOENCODING="utf-8", **env))
    if r.returncode:
        raise AssertionError(r.stdout[-1500:] + r.stderr[-3000:])
    return r.stdout


class Istemci:
    """MCP istemcisi: satır yazar, satır okur."""

    def __init__(self, klasor: str):
        env = {k: v for k, v in os.environ.items() if k != "BT_OFFLINE"}          # çevrimdışı kipi sunucu kendisi seçmeli
        self.p = subprocess.Popen([sys.executable, "-W", "ignore", str(KOK / "bt"), "mcp"], cwd=tempfile.gettempdir(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(env, BT_DATA_DIR=klasor, BT_LANG="en"))
        self.n = 0

    def ham(self, s: bytes) -> dict:
        self.p.stdin.write(s + b"\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def sor(self, ad: str, **p) -> dict:
        self.n += 1
        r = self.ham(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": ad, "params": p}).encode())
        assert r["jsonrpc"] == "2.0" and r["id"] == self.n, r
        return r

    def bildir(self, ad: str, **p) -> None:
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": ad, "params": p}).encode() + b"\n")
        self.p.stdin.flush()

    def arac(self, ad: str, _meta=None, **a) -> dict:
        r = self.sor("tools/call", name=ad, arguments=a, **({"_meta": _meta} if _meta else {}))
        return r["result"]

    def metin(self, ad: str, **a) -> str:
        r = self.arac(ad, **a)
        assert not r["isError"], r
        return r["content"][0]["text"]

    def kapat(self) -> tuple:
        self.p.stdin.close()
        kod = self.p.wait(20)
        x = kod, self.p.stdout.read(), self.p.stderr.read().decode()
        self.p.stdout.close()
        self.p.stderr.close()
        return x


def uyar(v, s, yol="$"):
    """JSON Schema'nın araçların kullandığı kadarı"""
    t = s.get("type")
    t = [t] if isinstance(t, str) else t or []
    ok = {"string": isinstance(v, str), "integer": isinstance(v, int) and not isinstance(v, bool), "number": isinstance(v, (int, float)) and not isinstance(v, bool), "boolean": isinstance(v, bool), "null": v is None, "array": isinstance(v, list), "object": isinstance(v, dict)}
    if t and not any(ok[x] for x in t):
        return [f"{yol}: {type(v).__name__}, beklenen {t}"]
    out = [f"{yol}.{k} yok" for k in s.get("required", ()) if k not in v]
    if isinstance(v, dict):
        out += [x for k, a in s.get("properties", {}).items() if k in v for x in uyar(v[k], a, f"{yol}.{k}")]
    if isinstance(v, list) and "items" in s:
        out += [x for i, y in enumerate(v) for x in uyar(y, s["items"], f"{yol}[{i}]")]
    return out


class Mcp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kok = tempfile.mkdtemp(prefix="bt-test-")
        cls.k = os.path.join(cls.kok, "bt-test-veri")
        os.mkdir(cls.k)
        calistir(f"from tests import ornek; ornek.main(['kur', '{AN}'])", cls.k)
        calistir(GIZLI, cls.k)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.kok, True)

    def ac(self, klasor="") -> Istemci:
        c = Istemci(klasor or self.k)
        self.addCleanup(lambda: c.p.poll() is None and (c.p.kill(), c.p.wait(), c.p.stdin.close(), c.p.stdout.close(), c.p.stderr.close()))
        return c

    def paylas(self, on: bool) -> None:
        calistir(f"from bt.core import db, settings; db.init(); settings.set('ai_portfoy', {on})", self.k)

    def test_eski_surum_konusmasi(self):
        c = self.ac()
        r = c.sor("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "deneme", "version": "1"})["result"]
        self.assertEqual((r["protocolVersion"], r["capabilities"], r["serverInfo"]["name"]), ("2025-06-18", {"tools": {}}, KISA))
        self.assertIn("list_screens", r["instructions"])
        self.assertNotIn("resultType", r)
        c.bildir("notifications/initialized")
        self.assertEqual(c.sor("ping")["result"], {})
        ts = c.sor("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in ts], ["find_symbol", "run_screen", "price_history", "financials", "screen_stocks", "economic_data", "list_screens"])
        for t in ts:
            self.assertRegex(t["name"], r"^[A-Za-z0-9_.-]{1,64}$")
            self.assertEqual((t["annotations"]["readOnlyHint"], t["annotations"]["destructiveHint"], t["inputSchema"]["type"]), (True, False, "object"))
            self.assertLess(len(t["description"]), 2048, t["name"])          # Claude Code'un eski sürümleri bundan sonrasını keser
        s = {t["name"]: t.get("outputSchema") for t in ts}
        for ad, a, icinde in (("find_symbol", {"query": "Toyota"}, "7203.T"), ("price_history", {"symbol": "THYAO", "start": "2026-01-01", "rows": 5}, "THYAO"), ("financials", {"symbol": "THYAO", "statement": "income"}, "Amounts are in millions"),
                              ("screen_stocks", {"criteria": "pe<50 & roe>1", "market": "Turkey", "limit": 3}, "companies match"), ("economic_data", {"series": "POLITIKA", "rows": 2}, "POLITIKA"), ("economic_data", {"search": "inflation"}, "TUFE")):
            with self.subTest(ad=ad, a=a):
                r = c.arac(ad, **a)
                self.assertFalse(r["isError"], r)
                self.assertIn(icinde, r["content"][0]["text"])
                self.assertEqual(uyar(r["structuredContent"], s[ad]), [])
                self.assertIn("the terminal is not running", r["content"][0]["text"])
        x = c.metin("run_screen", command="THYAO")
        self.assertIn("(THYAO) [THYAO DES]", x)
        self.assertRegex(x, r"Last price [\d,.]+ TRY.*2026-12-24")
        self.assertIn("Sources: ", x)
        self.assertIn("`THYAO KAP`", c.metin("list_screens"))
        kod, kalan, hata = c.kapat()
        self.assertEqual((kod, kalan, hata), (0, b"", ""))

    def test_yeni_surum_konusmasi(self):
        """2026-07-28: el sıkışma yok, her istek sürümünü ve yeteneklerini taşır"""
        c = self.ac()
        r = c.sor("server/discover", _meta=YENI)["result"]
        self.assertEqual((r["resultType"], r["supportedVersions"], r["capabilities"]), ("complete", ["2026-07-28"], {"tools": {}}))
        self.assertEqual(r["_meta"][mcp.ON + "serverInfo"]["name"], KISA)
        r = c.sor("tools/list", _meta=YENI)["result"]
        self.assertEqual((r["resultType"], r["cacheScope"], r["ttlMs"] >= 0, len(r["tools"])), ("complete", "public", True, 7))
        r = c.arac("price_history", _meta=YENI, symbol="THYAO", start="2026-12-01")
        self.assertEqual((r["resultType"], r["isError"], r["structuredContent"]["symbol"]), ("complete", False, "THYAO"))
        e = c.sor("tools/list", _meta=dict(YENI, **{mcp.ON + "protocolVersion": "2031-01-01"}))["error"]
        self.assertEqual((e["code"], e["data"]["requested"]), (-32022, "2031-01-01"))
        self.assertIn("2026-07-28", e["data"]["supported"])
        for eksik in ("protocolVersion", "clientCapabilities"):
            self.assertEqual(c.sor("tools/list", _meta={k: v for k, v in YENI.items() if k != mcp.ON + eksik})["error"]["code"], -32602)
        self.assertEqual(c.sor("server/discover")["error"]["code"], -32602)
        self.assertEqual(c.sor("initialize", protocolVersion="2030-01-01", capabilities={}, clientInfo={})["result"]["protocolVersion"], "2025-11-25")

    def test_bozuk_iletiler(self):
        c = self.ac()
        for ham, kod in ((b'{"jsonrpc":"2.0","id":1,"method":', -32700), (b"\xff\xfe{}", -32700), (b"[]", -32600), (b"5", -32600), (b'{"id":1,"method":"ping"}', -32600), (b'{"jsonrpc":"2.0","id":null,"method":"ping"}', -32600),
                         (b'{"jsonrpc":"2.0","id":1}', -32600), (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', -32602), (b'{"jsonrpc":"2.0","id":1,"method":"resources/list"}', -32601)):
            with self.subTest(ham=ham):
                self.assertEqual(c.ham(ham)["error"]["code"], kod)
        self.assertIsNone(c.ham(b"{")["id"])
        e = c.sor("tools/call", name="sil", arguments={})["error"]
        self.assertEqual((e["code"], e["message"]), (-32602, "Unknown tool: sil"))
        c.p.stdin.write(b"\n\n")                     # boş satır atlanır
        c.bildir("notifications/bilinmeyen")
        c.bildir("notifications/cancelled", requestId=99)
        self.assertEqual(c.sor("ping")["result"], {})          # hiçbiri konuşmayı bitirmedi
        c.p.stdin.write(b'{"jsonrpc":"2.0","id":"son","method":"tools/call","params":{"name":"find_symbol","arguments":{"query":"Aselsan"}}}\n')          # girdi istekle birlikte biter: yanıt yine gelir
        kod, kalan, _ = c.kapat()
        self.assertEqual((kod, json.loads(kalan)["id"]), (0, "son"))

    def test_girdi_denetimi(self):
        """Yanlış girdi protokol hatası değildir: model metni okuyup düzeltir."""
        c = self.ac()
        for ad, a, soz in (("find_symbol", {}, "`query` is required"), ("run_screen", {"komut": "AAPL"}, "no argument `komut`"), ("price_history", {"symbol": "THYAO", "frequency": "hourly"}, "daily, weekly"), ("find_symbol", {"query": 5}, "must be of type string"),
                           ("price_history", {"symbol": "YOKBOYLE"}, "find_symbol"), ("price_history", {"symbol": "THYAO", "start": "dün"}, "not a date"), ("screen_stocks", {"criteria": "bozuk>5"}, "Fields: "), ("screen_stocks", {"criteria": "pe<5", "market": "Atlantis"}, "not a market"),
                           ("run_screen", {"command": "THYAO YOKK"}, ""), ("financials", {"symbol": "XU100"}, "companies only"), ("economic_data", {}, "Give one of"), ("economic_data", {"country": "Atlantis"}, "not a country"), ("run_screen", {"command": "THYAO", "table": 99}, "")):
            with self.subTest(ad=ad, a=a):
                r = c.arac(ad, **a)
                self.assertTrue(r["isError"], r)
                self.assertIn(soz, r["content"][0]["text"])
                self.assertNotIn("structuredContent", r)
        self.assertEqual(len(c.arac("price_history", symbol="THYAO", rows="3")["structuredContent"]["rows"]), 3)          # sayı yerine metin yazan model
        self.assertEqual(c.arac("find_symbol", query="a", limit=9999)["isError"], False)

    def test_portfoy_kapali_ve_acik(self):
        c = self.ac()
        for k in ("PORT", "ISL", "NOT", "ALRT", "MON", "portföy", "THYAO NOT", "MC", "STRS", "OPT"):
            with self.subTest(k=k):
                r = c.arac("run_screen", command=k)
                self.assertTrue(r["isError"])
                self.assertIn("has not shared", r["content"][0]["text"])
                self.assertIn("API", r["content"][0]["text"])
        self.assertNotIn("`PORT`", c.metin("list_screens"))
        self.assertIn("AAPL", c.metin("run_screen", command="MC AAPL THYAO"))          # sembolle çalışan hesap açıktır
        c.kapat()
        self.paylas(True)
        try:
            c = self.ac()
            for k, soz in (("PORT", "GIZLIPF"), ("NOT", "GIZLINOT"), ("MON", "GIZLILISTE"), ("ALRT", "GIZLIALARM"), ("MC", "GIZLIPF")):
                with self.subTest(k=k):
                    self.assertIn(soz, c.metin("run_screen", command=k))
            for k in ("AYAR", "API", "AYAR tasi"):          # ağ anahtarı ve bu bilgisayarın yolları açıkken de verilmez
                self.assertTrue(c.arac("run_screen", command=k)["isError"])
            self.assertIn("`PORT`", c.metin("list_screens"))
        finally:
            self.paylas(False)

    def test_kapaliyken_yanit_kisisel_kaydi_olmayaninkiyle_ayni(self):
        """Kullanıcı bütün ekranlarını gezmiş, bellek onun sayılarıyla dolmuşken: aracın verdiği hiçbir metin kişisel kaydın varlığını bile göstermez."""
        kod = f"""
            import json, os, sys
            from tests import ornek
            ornek.saat("{AN}")
            from bt import fn, yz
            from bt.core import db
            from bt.core.db import udb
            from bt.fn import _komut
            from bt.jobs import ingest
            from bt.model import inst, series
            db.init(); ingest.learn_days(); inst.load_world(); series.load(); fn.load_all()
            if sys.argv[1] == "bos":
                for t in udb.col("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    udb.ex(f'DELETE FROM "{{t}}"')
            ks = [k for f in fn.REG.values() for k in dict.fromkeys([f.code] + ([f"THYAO {{f.code}}"] if "EQ" in (*(f.kinds or ()), *(f.opt or ())) else []))]
            for k in ks:          # iki kullanıcı da ekranlarını gezer: aradaki tek fark kişisel kayıttır
                q = _komut.solve(k)
                q.get("fn") and fn.run(q["fn"], dict({{"a": q.get("a") or ""}}, **({{"s": q["s"]}} if q.get("s") else {{}})))
            print(json.dumps({{k: yz.calistir("run_screen", {{"command": k}})["text"] for k in ks}}))
        """
        out = {}
        for hal in ("dolu", "bos"):
            d = os.path.join(self.kok, f"bt-test-{hal}")
            shutil.copytree(self.k, d)
            out[hal] = json.loads(calistir(kod.replace("sys.argv[1]", repr(hal)), d).splitlines()[-1])
        self.assertGreater(len(out["dolu"]), 100)
        for k, v in out["dolu"].items():
            with self.subTest(k=k):
                self.assertNotRegex(v, "GIZLI|7,?654")
                a, b = ([x for x in s.splitlines() if not x.startswith("- Data size")] for s in (v, out["bos"][k]))          # deponun boyu: hesaplananlar da orada durur
                self.assertEqual(a, b)

    def test_terminal_kapaliyken_hicbir_dosya_degismez(self):
        def iz():
            return {f: hashlib.sha1(Path(self.k, f).read_bytes()).hexdigest() for f in ("market.db", "user.db")}, sorted(f for f in os.listdir(self.k) if not f.endswith(("-shm", "-wal")))
        for f in ("market.db", "user.db"):
            c = sqlite3.connect(os.path.join(self.k, f))
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            c.close()
        once = iz()
        c = self.ac()
        for k in ("THYAO", "THYAO FA", "EQS", "AAPL RV", "XU100", "GC", "TOP"):
            c.arac("run_screen", command=k)
        c.metin("screen_stocks", criteria="pe<100", market="Turkey")
        c.kapat()
        self.assertEqual(iz(), once)

    def test_veri_yokken(self):
        d = os.path.join(self.kok, "bt-test-yok")
        c = self.ac(d)
        self.assertEqual(len(c.sor("tools/list")["result"]["tools"]), 7)          # liste veriye bakmaz
        r = c.arac("run_screen", command="AAPL")
        self.assertTrue(r["isError"])
        self.assertIn("start the terminal once", r["content"][0]["text"])
        c.kapat()
        self.assertFalse(os.path.exists(d))          # klasör bile açılmaz

    def test_acik_terminale_baglanir(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            kapi = s.getsockname()[1]
        p = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "tests.ornek", "sun", AN, "--port", str(kapi)], cwd=str(KOK), env=dict(os.environ, BT_DATA_DIR=self.k, BT_OFFLINE="1", BT_LANG="en"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        kapat = lambda: p.poll() is None and (p.terminate(), p.wait(30))
        self.addCleanup(kapat)

        def al(yol, **h):
            c = http.client.HTTPConnection("127.0.0.1", kapi, timeout=30)
            try:
                c.request("GET", yol, headers=h)
                r = c.getresponse()
                return r.status, r.getheader("Content-Type"), r.read()
            finally:
                c.close()
        for _ in range(200):
            try:
                if al("/api/ping")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        f = Path(self.k, "kapi")
        self.addCleanup(lambda: f.exists() and f.unlink())
        f.write_text(str(kapi))
        c = self.ac()
        x = c.metin("run_screen", command="THYAO")
        self.assertNotIn("not running", x)
        self.assertIn("Last price", x)
        self.assertTrue(c.arac("run_screen", command="PORT")["isError"])

        # aynı sunucunun CSV adresleri
        kod, tip, b = al("/api/csv?t=" + quote("THYAO HP 1Y"))
        self.assertEqual((kod, tip, b[:3]), (200, "text/csv; charset=utf-8", b"\xef\xbb\xbf"))
        rs = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
        self.assertEqual(rs[1][0], "2026-12-24")
        self.assertGreater(len(rs), 200)
        float(rs[1][4])
        kod, _, b = al("/api/csv?t=" + quote("THYAO HP 1Y") + "&decimal=,")
        x = list(csv.reader(io.StringIO(b.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual((x[1][0], x[1][4].replace(",", ".")), (rs[1][0], rs[1][4]))
        self.assertEqual(al("/api/csv?s=THYAO&alan=px")[2].decode(), rs[1][4])          # tek değer: başlıksız, WEBSERVICE için
        v = json.loads(al("/api/csv?t=" + quote("THYAO HP 1Y") + "&format=json")[2])
        self.assertEqual((v["table"]["rows"][0][0], len(v["table"]["rows"])), ("2026-12-24", len(rs) - 1))
        self.assertEqual(al("/api/csv?t=YOKBOYLEBIRSEY")[0], 404)
        self.assertEqual(al("/api/csv?t=THYAO", Host="kotu.example")[0], 403)          # başka bir sitenin adı bu bilgisayara yönlendirilmişse
        self.assertEqual(al("/api/arac/run_screen?a=%7B%7D", Host="kotu.example:80")[0], 403)
        self.assertEqual(al("/api/arac/yok")[0], 404)
        self.assertEqual(al("/api/arac/find_symbol?a=5")[0], 400)

        kapat()                                      # kullanıcı terminali konuşmanın ortasında kapattı
        self.assertIn("the terminal is not running", c.metin("run_screen", command="THYAO"))


class Disa(unittest.TestCase):
    def tablo(self, b, kod="tr"):
        return disa.tablolar({"fn": "X", "title": "X", "blocks": [b]}, kod)[0]

    def test_formul_baslatan_hucre(self):
        """Excel bu harflerle başlayan hücreyi formül sayar; metin olarak kalmalı, sayı bozulmamalı"""
        b = U.table("X", [U.col("a", "Ad"), U.col("v", "Değer", "n2")], [{"a": x, "v": -1.5} for x in ("=HYPERLINK(\"http://x\")", "+1+1", "-2+3", "@SUM(1)", "\t=1", "＝1", "Türk \"A.Ş.\", yeni\nsatır")])
        rs = list(csv.reader(io.StringIO(disa.csv(self.tablo(b), ".", ",").decode("utf-8-sig"), newline="")))
        self.assertEqual([r[0][0] for r in rs[1:7]], ["'"] * 6)
        self.assertEqual({r[1] for r in rs[1:]}, {"-1.5"})
        self.assertIn("Türk \"A.Ş.\", yeni", rs[7][0])

    def test_sayi_ve_tarih(self):
        b = U.table("X", [U.col("d", "Tarih", "date"), U.col("p", "Fiyat", "px"), U.col("c", "Değişim", "pct"), U.col("e", "Var mı", "yn")], [{"d": 20261224, "p": 1234.5, "c": 0.1 + 0.2, "e": True}, {"d": None, "p": None, "c": None, "e": False}])
        t = self.tablo(b)
        self.assertEqual(disa.csv(t, ",", ";").decode("utf-8-sig").split("\r\n"), ["Tarih;Fiyat;Değişim (%);Var mı", "2026-12-24;1234,5;0,3;1", ";;;0", ""])
        self.assertEqual(disa.nesne(t)["rows"], [["2026-12-24", 1234.5, 0.3, 1], [None, None, None, 0]])

    def test_yuze_esitlenen_cizim(self):
        """Ekran çizgileri görünen aralığın ilk değerine bölüp 100'le çarpar; dosyadaki sayı da odur"""
        b = U.line("X", [U.series("A", [20260101, 20261220, 20261221], [5.0, 10.0, 15.0]), U.series("B", [20260101, 20261221], [1.0, 4.0])], f="n1", base=True, range=5)
        t = self.tablo(b)
        self.assertEqual([[h.v for h in r] for r in t.rows], [[20261221, 150.0, 100.0], [20261220, 100.0, None], [20260101, 50.0, 25.0]])
        self.assertEqual(t.gor, 20261216)
        self.assertEqual([r[1].v for r in self.tablo(dict(b, base=False)).rows], [15.0, 10.0, 5.0])

    def test_yillik_seri(self):
        t = self.tablo(U.line("X", [U.series("A", [20240101, 20250101, 20260101], [1, 2, 3])], xf="ym"))
        self.assertEqual([disa.duz(r[0]) for r in t.rows], [2026, 2025, 2024])

    def test_ayni_adli_kisa_kod(self):
        """Araç yanıtında yazan komut, yazılınca aynı ekranı açar"""
        self.assertEqual(disa.yazilis({"s": "", "fn": "TOP", "a": "m=US"}), "TOP m=US")

    def test_bilinmeyen_arac(self):
        with self.assertRaises(UserError) as e:
            yz.calistir("sil", {})
        self.assertEqual(e.exception.status, 404)


if __name__ == "__main__":
    unittest.main()

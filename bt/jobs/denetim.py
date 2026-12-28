"""Ekran denetimi: programın bütün ekranlarını örnek komutlarıyla bir kez açar, açılmayanı DURUM ekranına yazar. Kaynağa istek atılmaz.

Ayrı ve en düşük öncelikli bir süreçte çalışır: sunucu yavaşlamaz, çevrimdışı kip yalnız o süreci etkiler, takılan ekran süreçle birlikte kapatılır.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import List, Tuple

from ..core import paths
from ..core.db import mdb, udb
from ..core.jobs import Stop, scheduler
from ..core.log import log

HESAP, SURE, BOS, UZUN = 90.0, 150.0, 60.0, 900.0        # ekran bu kadar işlemci süresi harcarsa ya da SURE geçtiği halde BOS saniyedir hiç ilerlemiyorsa açılmıyordur; UZUN: bilgisayar yetişemiyor
SONRA = 300.0            # açılıştan sonra veri işleri önce bitsin
elle = threading.Event()        # kullanıcı istedi: açılış beklemesi uygulanmaz


def ornekler() -> List[Tuple[str, dict]]:
    """Her ekran için tek komut: HELP'teki örnek; yoksa kabul ettiği ilk türden bir sembol."""
    from ..fn import REG, _gez
    from ..fn._komut import parse
    sym, out = _gez.samples(1), []
    for f in REG.values():
        _, s, a = parse(f.ex) if f.ex else ("", "", "")
        if f.kinds and not s and not f.default:
            s = next((sym[k][0] for k in f.kinds if sym.get(k)), "")
        out.append((f.code, {k: v for k, v in (("s", s), ("a", a)) if v}))
    return out


def _cocuk(ilk: int) -> None:
    """Ayrı süreçte çalışan bölüm. Her ekrandan önce ve sonra tek satır JSON yazar."""
    if hasattr(os, "nice"):
        os.nice(19)
    out, sys.stdout, kilit = sys.stdout, sys.stderr, threading.Lock()          # ekran kodunun yazdığı hiçbir şey akışa karışmasın

    def yaz(**x):
        with kilit:
            out.write(json.dumps(dict(x, cpu=round(time.process_time(), 2)), ensure_ascii=False) + "\n")
            out.flush()

    def nabiz():
        while True:
            time.sleep(5)
            yaz()
    if any(q._mark().exists() or q._state() != "saglam" for q in (mdb, udb)):                # onarımı yalnız asıl program yapar; ikinci süreç dosyaya dokunmamalı
        return yaz(dur="veritabanı onarım bekliyor")
    threading.Thread(target=nabiz, daemon=True).start()
    from ..fn import _gez
    from . import registry
    _gez._start()
    registry.register()
    hazir, q = bool(mdb.val("SELECT 1 FROM snap LIMIT 1")), ornekler()
    for i in range(ilk, len(q)):
        code, p = q[i]
        yaz(i=i, n=len(q), code=code)
        r = _gez.one(code, p)
        bad = r["bad"]
        if r["kind"] == "kullanici" and hazir and not bad:       # kendi örneği açılmıyor; ilk kurulumda ise semboller henüz inmemiştir
            bad = [r["err"]]
        yaz(i=i, n=len(q), code=code, ms=round(r["ms"]), bos=r["kind"] in ("kaynak", "bos"), cok=r["kind"] == "hata", bad=[str(x)[:160] for x in bad[:2]])
    yaz(bitti=True)


def _oku(p: subprocess.Popen, q: "queue.Queue") -> None:
    for s in p.stdout:
        try:
            q.put(json.loads(s))
        except ValueError:
            pass
    q.put(None)


def _komut(ilk: int) -> subprocess.Popen:
    env = dict(os.environ, BT_DATA_DIR=str(paths.DATA), BT_OFFLINE="1", PYTHONIOENCODING="utf-8")
    kw = {"creationflags": 0x4000 | 0x08000000} if os.name == "nt" else {}                   # düşük öncelik, pencere açılmaz
    return subprocess.Popen([sys.executable, "-W", "ignore", "-m", "bt.jobs.denetim", str(ilk)], cwd=str(paths.ROOT), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", **kw)


def _yogun() -> bool:
    """Bilgisayar başka işlerle dolu: çekirdek başına üçten çok iş bekliyor."""
    return hasattr(os, "getloadavg") and os.getloadavg()[0] > 3 * (os.cpu_count() or 1)


def _izle(ctx, p: subprocess.Popen, d: dict) -> str:
    """Sürecin satırlarını okur, sonuçları d'ye işler. Bittiyse boş; değilse nedeni."""
    q: "queue.Queue" = queue.Queue()
    threading.Thread(target=_oku, args=(p, q), name="denetim-oku", daemon=True).start()
    son = ilerle = time.time()
    c0 = c1 = 0.0                                                # işlemci süresi: ekranın başında, son satırda
    d["acik"] = None
    while True:
        if ctx.stopping:
            raise Stop()
        try:
            x = q.get(timeout=1)
        except queue.Empty:
            x = {}
        now = time.time()
        if x is None:
            return "kapandi"
        if x.get("cpu", 0) > c1 + 0.05:
            c1, ilerle = x["cpu"], now
        if "bitti" in x or "dur" in x:
            return x.get("dur") or ""
        if "code" in x and "ms" not in x:
            d.update(acik=x, n=x["n"])
            son, ilerle, c0 = now, now, c1
            ctx.step(x["i"], x["n"], x["code"])
        elif "code" in x:
            d.update(acik=None, ilk=x["i"] + 1, bos=d["bos"] + bool(x["bos"]))
            son = ilerle = now
            if x["bad"]:
                d["bad"].append({"code": x["code"], "why": "; ".join(x["bad"]), "cok": bool(x["cok"])})
                log.warning("Ekran denetimi %s: %s", x["code"], "; ".join(x["bad"]))
        elif d["acik"] and (c1 - c0 > HESAP or now - son > SURE and now - ilerle > BOS):
            return "takildi"
        elif now - son > UZUN:
            return "yogun"


def run(ctx) -> str:
    istek = elle.is_set()
    if not istek and scheduler.up and 0 <= time.time() - scheduler.up < SONRA:
        ctx.again(SONRA)
        return "açılış işleri bitince yapılacak"
    if not istek and _yogun():
        ctx.again(1800)
        return "bilgisayar yoğun; yarım saat sonra denenecek"
    x = scheduler.jobs.get("strateji")
    if not istek and x and (x.running or not mdb.val("SELECT last_ok FROM jobs WHERE name='strateji'")):          # yoksa strateji ekranları aynı uzun hesabı ikinci kez başlatır
        ctx.again(900)
        return "ağır hesaplar bitince yapılacak"
    elle.clear()
    t, d, yarim = time.time(), {"n": 0, "ilk": 0, "bos": 0, "bad": [], "acik": None}, ""
    for _ in range(6):                                           # süreç bir ekranda düşer ya da takılırsa bir sonrakinden sürer
        p = _komut(d["ilk"])
        try:
            x = _izle(ctx, p, d)
        finally:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()
        if not x:
            break
        if x == "yogun":
            ctx.again(3600)
            return "bilgisayar yoğun; bir saat sonra denenecek"
        if x not in ("kapandi", "takildi"):
            return x
        a = d["acik"]
        if a is None:
            yarim = "denetim süreci açılmadı"
            break
        d["bad"].append({"code": a["code"], "why": "açılması bitmedi, durduruldu" if x == "takildi" else "açılırken süreç kapandı", "cok": True})
        d["ilk"] = a["i"] + 1
    else:
        yarim = "denetim süreci art arda kapandı"
    v = {"n": d["n"], "bos": d["bos"], "bad": d["bad"], "yarim": yarim, "sn": round(time.time() - t)}
    from ..model import durum
    mdb.ex("DELETE FROM kv WHERE k>='durum:ekran:' AND k<'durum:ekran;'")
    mdb.ex("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES(?,?,?,'','')", durum.EKRAN, json.dumps(v, ensure_ascii=False), time.time())
    return f"{v['n']} ekran, {len(v['bad'])} sorun" + (f"; {yarim}" if yarim else "")


if __name__ == "__main__":
    _cocuk(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
    sys.stderr.flush()
    os._exit(0)                                                  # arkada kalan iş parçacıkları beklenmez

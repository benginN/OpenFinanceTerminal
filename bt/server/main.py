"""Programı başlatır: depo, işler, sunucu, tarayıcı."""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import logging
import os
import signal
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor

from .. import KISA, VERSION, dil
from ..core import db, kaynak, log as logmod, net, paths, settings
from ..core.db import mdb
from ..core.errors import DbBlocked, NewerData, db_why
from ..core.jobs import scheduler
from ..core.log import log


KAPI = paths.DATA / "kapi"          # çalışan kopyanın kapı numarası


def _ours(port: int) -> bool:
    """O kapıda zaten bu klasörün terminali mi çalışıyor?"""
    if not 0 < port < 65536 or not _taken(port):
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return json.loads(r.read()).get("data") == paths.ident()
    except Exception:
        return False


def _running(port: int = 0) -> int:
    """Bu klasörün terminali zaten açıksa kapı numarası, değilse 0. port verilmişse yalnız ona bakılır."""
    ps = [port] if port else []
    if not port:
        try:
            ps.append(int(KAPI.read_text()))
        except (OSError, ValueError):
            pass
        ps += [p for p in range(8787, 8797) if p not in ps]
    with ThreadPoolExecutor(len(ps)) as ex:          # Windows kapalı kapıya bağlanmayı birkaç kez dener; tek tek bakılsa açılış saniyelerce beklerdi
        return next((p for p, on in zip(ps, ex.map(_ours, ps)) if on), 0)


def _taken(port: int) -> bool:
    """Kapıda başka bir program dinliyor mu? Bütün adreslere bağlanmak, yalnız 127.0.0.1'de dinleyen programı fark etmez."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _dili() -> str:
    """Pencereye yazılanların dili. Depo açılmadan önce de sorulur: kayıt dosyası yalnız okunmak için açılır, yoksa kurulmaz."""
    k = None
    if paths.USER_DB.exists():
        try:
            with contextlib.closing(sqlite3.connect(paths.USER_DB.as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
                k = json.loads(c.execute("SELECT v FROM kv WHERE k='set.lang'").fetchone()[0])
        except (sqlite3.Error, TypeError, ValueError):
            pass
    k = k or os.environ.get("BT_LANG")
    return k if k == dil.KAYNAK or k in dil.diller() else dil.VARSAYILAN


def _say(s: str, hata: bool = False) -> None:
    """Seçili dilde yazar. Pencere kapatılmışsa yazacak yer yoktur; kapanış bu yüzden yarıda kalmasın."""
    try:
        print(dil.t(s, _dili()) if s.strip() else s, file=sys.stderr if hata else sys.stdout, flush=True)
    except (OSError, ValueError):
        try:
            sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            pass


def _pack(dest: str, personal: bool, market: bool, acik: str = "") -> int:
    from ..core import pack
    from ..core.errors import UserError
    last = [""]

    def step(p, s):
        if s != last[0]:
            last[0] = s
            _say(f"  {s}…")
    try:
        f = pack.build(personal, market, dest or None, step, acik)
    except UserError as e:
        _say(str(e), True)
        return 1
    if acik:
        cikan = kaynak.cikanlar(acik)
        _say(f"Hazır: {f} ({f.stat().st_size / 1048576:.0f} MB). Yalnız program var; piyasa verisi, kişisel kayıt ve çalışma notları yok.")
        _say(f"Pakete girmeyen bağlantılar: {', '.join(cikan) or 'yok'}. Yeni kurulumda kapalı gelen kaynaklar: {', '.join(k.ad for k in kaynak.hepsi().values() if not k.acik and kaynak.var(k.kod, cikan))}.")
        _say("Yayımlamadan önce boş bir klasöre açıp testleri orada da çalıştır: python3 -m unittest discover -s tests")
        return 0
    _say(f"Hazır: {f} ({f.stat().st_size / 1048576:.0f} MB)\nÖteki bilgisayarda zip dosyasını aç, start.command (Mac), start.bat (Windows) ya da start.sh (Linux) dosyasını çalıştır.")
    _say(("Bu kopyada piyasa verisi" + (" ve kişisel kayıtların" if personal else "") + " var: yalnız kendi öteki bilgisayarın içindir. İnternete koyma, başkasına verme. Paylaşılacak kopya: --paketle --verisiz")
          if market else "Bu kopyada yalnız program var; piyasa verisi ve kişisel kayıt yok. Açıldığı bilgisayar veriyi kaynaklardan kendisi indirir.")
    return 0


def main(argv=None) -> int:
    T = (lambda s: dil.t(s, _dili())) if {"-h", "--help"} & set(sys.argv[1:] if argv is None else argv) else str          # sözlük yalnız yardım istenince yüklenir; açılış beklemesin
    a = argparse.ArgumentParser(prog=KISA, description=T("Kendi bilgisayarında çalışan piyasa terminali"))
    a.add_argument("--port", type=int, help=T("kapı numarası (varsayılan 8787)"))
    a.add_argument("--lan", action="store_true", help=T("aynı ağdaki cihazlardan erişime aç"))
    a.add_argument("--no-browser", action="store_true", help=T("tarayıcıyı açma"))
    a.add_argument("--no-jobs", action="store_true", help=T("veri toplama işlerini başlatma"))
    a.add_argument("--offline", action="store_true", help=T("internete hiç çıkma, eldeki veriyle çalış"))
    a.add_argument("--verbose", action="store_true", help=T("ayrıntılı günlük"))
    a.add_argument("--paketle", nargs="?", const="", metavar="KLASÖR", help=T("başka bilgisayara taşınacak tek dosyalık kopya hazırla ve çık"))
    a.add_argument("--kisisel-yok", action="store_true", help=T("--paketle ile: portföy, notlar, alarmlar ve anahtarlar kopyaya girmesin"))
    a.add_argument("--denetle", nargs="*", metavar="KOD", help=T("bütün ekranları (ya da yazılanları) eldeki veriyle sına, bozuk olanları yaz ve çık"))
    a.add_argument("--verisiz", action="store_true", help=T("--paketle ile: yalnız program; piyasa verisi ve kişisel kayıtlar girmesin, açıldığı bilgisayar veriyi kendisi indirsin"))
    a.add_argument("--acik", nargs="?", const=kaynak.YAYIN, choices=("yok", "kapali"), help=T("--paketle ile: herkese açık yayımlanacak paket. Koşulu programla okumayı yasaklayan sitelerin bağlantıları pakete girmesin (yok) ya da girsin ama kapalı gelsin (kapali); yazılmazsa bt/core/kaynak.py YAYIN"))
    o = a.parse_args(argv)
    if o.paketle is None and (o.kisisel_yok or o.verisiz or o.acik):
        a.error(dil.t("--kisisel-yok, --verisiz ve --acik yalnız --paketle ile kullanılır", _dili()))
    if o.offline:
        os.environ["BT_OFFLINE"] = "1"
    for s in (sys.stdout, sys.stderr):          # eski Windows pencereleri bazı harfleri basamıyor
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    try:
        paths.ensure()
        logmod.setup(o.verbose)
    except OSError as e:
        ne = {errno.EACCES: "yazma izni yok", errno.EPERM: "yazma izni yok", errno.EROFS: "salt okunur disk", errno.ENOSPC: "diskte yer yok"}.get(e.errno, e.strerror or e)
        _say(f"Veri klasörüne yazılamıyor: {paths.DATA} ({ne}).\nKlasörün izinlerini ve diskteki boş yeri denetleyip yeniden dene.", True)
        return 1
    try:
        return _start(o)
    except (DbBlocked, NewerData) as e:
        log.error("Açılamadı: %s", e)
        _say(f"\nTerminal açılamadı. {e}" + ("\nDosyaya dokunulmadı; kayıtların yerinde. İzinleri, diskteki boş yeri ve dosyayı kullanan başka bir program olup olmadığını denetleyip yeniden dene." if isinstance(e, DbBlocked) else ""), True)
        return 1
    except sqlite3.DatabaseError as e:               # dosya açıldı ama yazılamadı: dolan disk, kopan ağ klasörü
        why, fix = db_why(e)
        if not why:
            raise
        log.error("Açılamadı: %s", e)
        log.info("Ayrıntı", exc_info=True)          # iz dökümü yalnız günlüğe; pencerede okunur ileti kalsın
        _say(f"\nTerminal açılamadı. {why} ({paths.DATA}).\n" + (fix if "onarılır" in fix else "Kayıtların yerinde. Diskteki boş yeri ve klasörün izinlerini denetleyip yeniden dene."), True)
        return 1


def _start(o) -> int:
    if o.paketle is not None:
        return _pack(o.paketle, not (o.kisisel_yok or o.verisiz), not o.verisiz, o.acik or "")
    if o.denetle is not None:
        from ..fn import _gez
        return 1 if _gez.scan([x.upper() for x in o.denetle] or None, workers=min(6, max(2, (os.cpu_count() or 4) - 2))) else 0
    p = _running(o.port or 0)
    if p:
        url = f"http://127.0.0.1:{p}/"
        _say(f"Terminal zaten çalışıyor: {url}")
        if not o.no_browser:
            webbrowser.open(url)
        return 0
    db.init()
    kaynak.basla()                               # yeni kullanıcı kaynakları seçene kadar dışarı hiç istek çıkmaz
    from .. import fn
    from ..jobs import ingest, registry
    from ..model import ca, inst, series, surum
    from . import api  # noqa: F401  (uçları kaydeder)
    from .http import Server
    if mdb.lost:
        log.info("Onarımda eksilen %s gün yeniden indirilecek", ingest.refill(mdb.lost))
    ingest.learn_days()
    ca.load_extra()
    surum.refresh()
    inst.load_world()
    series.load()
    fn.load_all()
    lan = o.lan or net.sunucu() or settings.get("lan")
    srv = None
    for p in ([o.port] if o.port else range(settings.get("port"), settings.get("port") + 10)):
        if _taken(p):
            log.info("%s numaralı kapıyı başka bir program kullanıyor", p)
            continue
        try:
            srv = Server("0.0.0.0" if lan else "127.0.0.1", p, lan)
            break
        except OSError as e:
            log.info("%s numaralı kapı kullanılamıyor: %s", p, e)
    if srv is None:
        _say(f"{o.port} numaralı kapı kullanılamıyor. --port ile başka bir numara ver." if o.port else "Boş kapı bulunamadı. --port ile başka bir numara ver.", True)
        return 1
    port = srv.server_address[1]
    registry.register()
    dur = []                                     # Event değil: işaret, Event.wait kilidi tutarken gelirse set() o kilidi sonsuza dek bekler

    def topla() -> bool:
        if not paths.claim():
            return False
        try:
            KAPI.write_text(str(port))
        except OSError:
            pass
        scheduler.start()
        return True

    def devral():
        """Kapanan pencere süren indirmeyi bitirene dek kilidi bırakmaz: hemen yeniden açılan program da birkaç saniye sonra işleri üstlenir."""
        while not dur:
            time.sleep(2)
            if not dur and topla():
                log.info("Öteki pencere kapandı, veriyi artık bu pencere topluyor")
                _say("  Öteki pencere kapandı; veriyi artık bu pencere topluyor.")
                return
    if o.no_jobs or o.offline:
        scheduler.mode = "cevrimdisi" if o.offline else "kapali"
    elif not topla():
        scheduler.mode = "baska"
        _say("Bu klasörün verisini başka bir terminal penceresi topluyor; bu pencere yalnız gösterir. O pencere kapanınca veriyi bu pencere toplar.")
        threading.Thread(target=devral, name="devral", daemon=True).start()

    def stop(*_):
        dur.append(1)
    signal.signal(signal.SIGINT, stop)           # “hazır” denmeden önce kurulur: pencere hemen kapatılırsa da düzgün kapanır
    signal.signal(signal.SIGTERM, stop)
    for s in ("SIGHUP", "SIGBREAK"):             # pencere kapatıldı: Mac ve Linux'ta SIGHUP, Windows'ta SIGBREAK
        if hasattr(signal, s):
            signal.signal(getattr(signal, s), stop)
    url = f"http://127.0.0.1:{port}/"
    log.info("Terminal %s hazır: %s", VERSION, url)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.3}, name="sunucu", daemon=True)
    t.start()
    if net.sunucu():
        _say(f"\n  Terminal hazır, kapı {port}. Tarayıcıda bu sunucunun adresini aç ve anahtarı bir kez gir: {net.key()}\n")
    else:
        _say(f"\n  Terminal hazır: {url}" + (f"\n  Ağdaki cihazlardan: {net.url(port)}" if lan else "") + "\n  Kapatmak için Ctrl+C\n")
    threading.Thread(target=inst.search, args=("a", 1), name="arama", daemon=True).start()          # arama dizini şimdiden kurulsun, ilk tuş beklemesin
    if not o.no_browser and not net.sunucu():
        threading.Timer(0.4, webbrowser.open, (url,)).start()
    try:
        while not dur:
            time.sleep(0.3)
    except KeyboardInterrupt:
        pass
    _say("Kapatılıyor…")
    srv.closing = True
    srv.shutdown()
    scheduler.shutdown()
    db.close()
    _say("")
    logging.shutdown()
    os._exit(0)          # arkada kalan iş parçacıkları, yorumlayıcı kapanırken Python'u çökertmesin

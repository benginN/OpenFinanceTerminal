"""Başsız Chrome'u süren küçük araç. Ek paket istemez: komutlar DevTools'un boru hattından gider (fd 3 yazılır, fd 4 okunur).

    with Tarayici() as t:
        s = t.sayfa("http://127.0.0.1:8787/")
        s.tikla("#brand"); s.bekle("document.title")
"""
from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

YERLER = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
          "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]
KEYS = {"Enter": (13, "\r"), "Escape": (27, ""), "Tab": (9, ""), "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""), "ArrowDown": (40, ""), "Delete": (46, ""), "Backspace": (8, ""), "Home": (36, ""), "End": (35, ""), "F1": (112, "")}
MODS = {"Alt": 1, "Ctrl": 2, "Meta": 4, "Shift": 8}


def chrome() -> Optional[str]:
    """Kullanılabilecek tarayıcı; BT_CHROME ile gösterilebilir. Boru hattı yalnız Mac ve Linux'ta var."""
    if os.name == "nt":
        return None
    for x in ([os.environ["BT_CHROME"]] if os.environ.get("BT_CHROME") else YERLER):
        p = x if os.path.isfile(x) else shutil.which(x)
        if p:
            return p
    return None


def yuk() -> float:
    """Boş makinede 1. Çekirdek başına ikiden çok iş bekliyorsa bekleme sınırları o oranda uzar; koşul sağlanınca yine hemen geçilir."""
    try:
        return max(1.0, os.getloadavg()[0] / (os.cpu_count() or 1) / 2)
    except (AttributeError, OSError):
        return 1.0


class Tarayici:
    def __init__(self):
        import fcntl
        self.dir = tempfile.mkdtemp(prefix="bt-test-chrome-")
        a, w = os.pipe()
        r, b = os.pipe()
        # çocukta 3 ve 4 olacak uçlar, birbirini ezmesin diye önce yukarı taşınır
        ha, hb = fcntl.fcntl(a, fcntl.F_DUPFD, 60), fcntl.fcntl(b, fcntl.F_DUPFD, 60)

        def bagla():
            os.dup2(ha, 3)
            os.dup2(hb, 4)
        arg = ["--headless=new", "--remote-debugging-pipe", f"--user-data-dir={self.dir}", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-component-update",
               "--disable-sync", "--disable-gpu", "--hide-scrollbars", "--mute-audio", "--disable-background-timer-throttling", "--disable-renderer-backgrounding"] + (["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else [])
        self.p = subprocess.Popen([chrome()] + arg + ["about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=bagla, pass_fds=(3, 4),
                                  env=dict(os.environ, TZ="Europe/Istanbul"))                    # ilk açılış ülkeyi ve saati tarayıcıdan okur; test her bilgisayarda aynı yerde açılsın
        for f in (a, b, ha, hb):
            os.close(f)
        self.w, self.r = os.fdopen(w, "wb", 0), os.fdopen(r, "rb", 0)
        self.n, self.bek, self.say, self.kilit = 0, {}, {}, threading.Lock()          # type: ignore[var-annotated]
        threading.Thread(target=self._oku, daemon=True).start()
        self.cmd("Target.setDiscoverTargets", {"discover": True})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.kapat()

    def _oku(self):
        buf = b""
        while True:
            try:
                x = os.read(self.r.fileno(), 1 << 16)
            except (OSError, ValueError):
                x = b""
            if not x:
                break
            buf += x
            *ms, buf = buf.split(b"\0")
            for m in ms:
                v = json.loads(m.decode("utf-8", "replace"))
                if "id" in v:
                    q = self.bek.pop(v["id"], None)
                    if q:
                        q.put(v)
                elif v.get("sessionId") in self.say:
                    self.say[v["sessionId"]]._olay(v["method"], v.get("params") or {})
        for q in list(self.bek.values()):
            q.put({"error": {"message": "tarayıcı kapandı"}})

    def cmd(self, method: str, params: Optional[dict] = None, session: str = "", sure: float = 30) -> dict:
        q: "queue.Queue" = queue.Queue()
        with self.kilit:
            self.n += 1
            n = self.n
            self.bek[n] = q
            v: Dict[str, Any] = {"id": n, "method": method, "params": params or {}}
            if session:
                v["sessionId"] = session
            self.w.write(json.dumps(v).encode("utf-8") + b"\0")
        try:
            r = q.get(timeout=sure * yuk())
        except queue.Empty:
            self.bek.pop(n, None)
            raise TimeoutError(f"{method}: {sure:.0f} saniyede yanıt gelmedi")
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error'].get('message')}")
        return r["result"]

    def sayfa(self, url: str = "about:blank", w: int = 1500, h: int = 1000, ortak: Optional["Sayfa"] = None) -> "Sayfa":
        """Yeni sayfa. Her biri kendi deposuyla açılır; `ortak` verilirse onunla aynı depoyu ve bağlantı havuzunu paylaşır."""
        ctx = ortak.ctx if ortak else self.cmd("Target.createBrowserContext")["browserContextId"]
        t = self.cmd("Target.createTarget", dict({"url": "about:blank", "browserContextId": ctx}, **({} if ortak else {"width": w, "height": h})))["targetId"]
        s = Sayfa(self, t, self.cmd("Target.attachToTarget", {"targetId": t, "flatten": True})["sessionId"], ctx)
        s.boyut(w, h)
        if url != "about:blank":
            s.git(url)
        return s

    def kapat(self):
        try:
            self.cmd("Browser.close", sure=3)
            self.p.wait(5)
        except Exception:
            self.p.kill()
            self.p.wait(5)
        for f in (self.w, self.r):
            try:
                f.close()
            except OSError:
                pass
        shutil.rmtree(self.dir, True)


class Sayfa:
    def __init__(self, t: Tarayici, target: str, session: str, ctx: str):
        self.t, self.target, self.session, self.ctx = t, target, session, ctx
        self.hata: List[str] = []                   # konsola düşen her hata
        self.yut: List[str] = []                    # beklenen hatalar (ağ kesme denemesi gibi)
        t.say[session] = self
        for d in ("Runtime", "Page", "Log", "Network"):
            self.cmd(d + ".enable")

    def _olay(self, m: str, p: dict) -> None:
        x = ""
        if m == "Runtime.exceptionThrown":
            e = p["exceptionDetails"]
            x = "istisna: " + ((e.get("exception") or {}).get("description") or e.get("text") or "")
        elif m == "Runtime.consoleAPICalled" and p["type"] in ("error", "assert"):
            x = "konsol: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"])
        elif m == "Log.entryAdded" and p["entry"]["level"] == "error":
            x = f"günlük: {p['entry']['text']} {p['entry'].get('url') or ''}"
        if x and not any(k in x for k in self.yut):
            self.hata.append(x[:600])

    def cmd(self, method: str, params: Optional[dict] = None, sure: float = 30) -> dict:
        return self.t.cmd(method, params, self.session, sure)

    def boyut(self, w: int, h: int) -> None:
        self.cmd("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})

    def js(self, kod: str) -> Any:
        r = self.cmd("Runtime.evaluate", {"expression": kod, "awaitPromise": True, "returnByValue": True, "userGesture": True})
        if r.get("exceptionDetails"):
            e = r["exceptionDetails"]
            raise RuntimeError((e.get("exception") or {}).get("description") or e.get("text"))
        return r["result"].get("value")

    def bekle(self, kod: str, sure: float = 10, ne: str = "") -> Any:
        """İfade doğru olana kadar bekler ve değerini verir. Sınır, makine başka işlerle doluysa uzar."""
        sure *= yuk()
        son = time.monotonic() + sure
        while True:
            try:
                v = self.js(f"(async () => {{ const v = await ({kod}); return v instanceof Node ? true : v; }})()")
            except RuntimeError as e:           # sayfa değişirken bağlam yok olabilir
                v = None
                if time.monotonic() > son:
                    raise
                if "context" not in str(e) and "undefined" not in str(e) and "null" not in str(e):
                    raise
            if v:
                return v
            if time.monotonic() > son:
                raise AssertionError(f"{ne or kod}: {sure:.0f} saniyede olmadı")
            time.sleep(0.03)

    def git(self, url: str) -> None:
        self.cmd("Page.navigate", {"url": url})
        self.bekle("document.readyState === 'complete' && location.href !== 'about:blank'", 15, "sayfa açılmadı")

    # -- fare ve klavye: gerçek olaylar, tarayıcının kendisinden --
    def yer(self, sec: str) -> List[float]:
        """Seçiciye uyan ilk görünür öğenin ortası. `metin=` ile başlayan seçici, yazısı o olan düğmeyi bulur; menüde açıklaması altında yazan satırı da."""
        if sec.startswith("metin="):
            ad = json.dumps(sec[6:])
            bul = f"[...document.querySelectorAll('button,a,[role=button],[role=menuitem],[role=option],th,label')].filter(e=>e.getClientRects().length).find(e=>e.textContent.trim()==={ad}||e.matches('[role=menuitem]')&&e.querySelector('small')?.previousSibling.textContent==={ad})"
        else:
            bul = f"[...document.querySelectorAll({json.dumps(sec)})].find(e=>e.getClientRects().length)"
        return self.bekle(f"(()=>{{const e={bul}; if(!e) return null; e.scrollIntoView({{block:'nearest',inline:'nearest'}}); const r=e.getBoundingClientRect(); return [r.left+r.width/2, r.top+r.height/2];}})()", 8, f"bulunamadı: {sec}")

    def fare(self, tip: str, x: float, y: float, mod: int = 0, n: int = 1) -> None:
        self.cmd("Input.dispatchMouseEvent", {"type": tip, "x": x, "y": y, "button": "none" if tip == "mouseMoved" and not getattr(self, "_basili", False) else "left", "buttons": 1 if getattr(self, "_basili", False) or tip == "mousePressed" else 0, "clickCount": n, "modifiers": mod})
        self._basili = tip == "mousePressed" or tip == "mouseMoved" and getattr(self, "_basili", False)

    def tikla(self, sec, mod: str = "", n: int = 1) -> None:
        x, y = self.yer(sec) if isinstance(sec, str) else sec
        self.fare("mouseMoved", x, y)
        for i in range(1, n + 1):
            self.fare("mousePressed", x, y, MODS.get(mod, 0), i)
            self.fare("mouseReleased", x, y, MODS.get(mod, 0), i)

    def surukle(self, a, b) -> None:
        self.fare("mouseMoved", *a)
        self.fare("mousePressed", *a)
        for k in (0.3, 0.7, 1):
            self.fare("mouseMoved", a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
        self.fare("mouseReleased", *b)

    def tus(self, ad: str, mod: str = "") -> None:
        m = MODS.get(mod, 0)
        kod, metin = KEYS.get(ad, (ord(ad.upper()[0]), ad))
        code = ad if ad in KEYS else ("Digit" + ad if ad.isdigit() else "Key" + ad.upper() if ad.isalpha() else {"/": "Slash"}.get(ad, ""))
        v = {"key": ad, "code": code, "windowsVirtualKeyCode": kod, "modifiers": m}
        self.cmd("Input.dispatchKeyEvent", dict(v, type="keyDown" if metin and not m & 7 else "rawKeyDown", **({"text": metin} if metin and not m & 7 else {})))
        self.cmd("Input.dispatchKeyEvent", dict(v, type="keyUp"))

    def yaz(self, metin: str, sec: str = "") -> None:
        """Metni odaktaki kutuya (ya da `sec` kutusuna, içindekini silerek) yazar."""
        if sec:
            self.tikla(sec)
            self.js(f"(()=>{{const e=document.activeElement; e.select?.();}})()")
        self.cmd("Input.insertText", {"text": metin})

    def resim(self, yol: str) -> None:
        with open(yol, "wb") as f:
            f.write(base64.b64decode(self.cmd("Page.captureScreenshot", {"format": "png"})["data"]))

    def kapat(self) -> None:
        self.t.say.pop(self.session, None)
        self.t.cmd("Target.closeTarget", {"targetId": self.target})


if __name__ == "__main__":
    print(chrome() or "Tarayıcı bulunamadı", file=sys.stderr)

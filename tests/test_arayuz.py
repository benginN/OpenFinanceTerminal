"""Arayüz gerçek tarayıcıda, uydurma piyasayla: her ekran çizilir, düğmelere ve tuşlara gerçekten basılır. Chrome yoksa atlanır."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from bt.core import tr
from bt import KISA
from tests.tarayici import Tarayici, chrome

KOK = Path(__file__).resolve().parent.parent
AN = "2026-12-24T19:30"
HAZIR = "window.bt?.ws?.active?.doc && !document.querySelector('.busy,.sk0')"


class Sunucu:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="bt-test-")
        self.env = dict(os.environ, BT_DATA_DIR=self.dir, PYTHONWARNINGS="ignore")
        r = subprocess.run([sys.executable, "-m", "tests.ornek", "kur", AN], cwd=str(KOK), env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr[-2000:])
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        self.p = None
        self.ac()

    def ac(self):
        self.p = subprocess.Popen([sys.executable, "-m", "tests.ornek", "sun", AN, "--port", str(self.port)], cwd=str(KOK), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(600):                                 # yüklü bilgisayarda açılış on saniyeyi geçebilir
            try:
                return urllib.request.urlopen(self.url + "api/ping", timeout=2).read()
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("sunucu açılmadı")

    def dur(self):
        self.p.kill()
        self.p.wait(5)

    def get(self, yol: str):
        with urllib.request.urlopen(self.url + "api/" + yol, timeout=30) as r:
            return json.loads(r.read())

    def post(self, yol: str, v: dict):
        q = urllib.request.Request(self.url + "api/" + yol, json.dumps(v).encode(), {"Content-Type": "application/json", "X-BT": "1"})
        with urllib.request.urlopen(q, timeout=30) as r:
            return json.loads(r.read())

    def sil(self):
        self.dur()
        shutil.rmtree(self.dir, True)


@unittest.skipUnless(chrome(), "Chrome, Chromium ya da Edge yok")
class Arayuz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Sunucu()
        cls.addClassCleanup(cls.s.sil)
        cls.t = Tarayici()
        cls.addClassCleanup(cls.t.kapat)

    def setUp(self):
        self.s.post("ws", {"ws": None})
        self.acik = []

    def tearDown(self):
        for p in self.acik:
            p.kapat()

    def ac(self, komut: str = "", **k):
        p = self.t.sayfa(self.s.url + ("#" + komut.replace(" ", "+") if komut else ""), **k)
        self.acik.append(p)
        p.bekle(HAZIR, 15, "ekran açılmadı")
        return p

    def komut(self, p, metin: str, mod: str = ""):
        p.tus("/")
        p.yaz(metin)
        p.tus("Enter", mod)
        p.bekle("!document.querySelector('#cmd-i').value", 5, "komut çalışmadı")
        p.bekle(HAZIR, 10, "ekran gelmedi")

    def secenek(self, p, ad: str, panel: str = ".pn.on"):
        """Panelin ⋯ menüsünden bir satır"""
        p.tikla(panel + " [aria-label='Panel seçenekleri']")
        p.bekle("document.querySelector('.mn')")
        p.tikla("metin=" + ad)

    def temiz(self, p):
        self.assertEqual(p.hata, [])

    # -- kabuk --
    def test_acilis_ve_komut_satiri(self):
        self.s.post("do/settings", {"ribbon_on": True})
        self.addCleanup(self.s.post, "do/settings", {"ribbon_on": False})
        p = self.ac()
        self.assertEqual(p.js("bt.ws.active.st.fn"), "TOP")
        p.bekle("document.querySelectorAll('#ribbon .rb').length > 3")
        self.assertIn("kapandı", p.js("document.querySelector('#stat').textContent"))
        self.komut(p, "thyao gp")
        self.assertEqual(p.js("document.title"), "THYAO GP · Terminal")
        self.assertEqual(p.js("location.hash"), "#EQ:THYAO+GP")
        # boşta yazmaya başlayınca harf komut satırına gider, öneri listesi klavyeyle gezilir
        p.tus("g")
        p.yaz("aran")
        p.bekle("[...document.querySelectorAll('.ac b')].some(e => e.textContent === 'GARAN')")
        n = p.js("[...document.querySelectorAll('.ac b')].findIndex(e => e.textContent === 'GARAN')")
        for _ in range(n + 1):
            p.tus("ArrowDown")
        p.tus("Enter")
        p.bekle("bt.ws.active.doc.sym?.code === 'GARAN' && bt.ws.active.st.fn === 'DES'")
        # geri: hem panelin kendi düğmesi hem tarayıcının geri tuşu
        p.tus("ArrowLeft", "Alt")
        p.bekle("bt.ws.active.st.fn === 'GP' && bt.ws.active.doc.sym.code === 'THYAO'")
        p.js("history.back()")
        p.bekle("bt.ws.active.st.fn === 'DES'")
        p.tus("/")
        p.tus("/")
        self.assertEqual(p.js("document.querySelector('#cmd-i').value"), "", "kutu açıkken basılan / metne girdi")
        p.tus("Escape")
        self.assertEqual(p.js("document.activeElement.id"), "")
        self.temiz(p)

    def test_komut_anlasilmazsa(self):
        """Açılamayan komut eski ekrana dokunmaz; seçenekler tıklanır ya da okla seçilir, sonraki komut yanlış yazılan sembolü devralmaz."""
        p = self.ac("GARAN GP")
        p.tus("/")
        p.yaz("TYHAO")
        p.tus("Enter")
        self.assertIn("“TYHAO”", p.bekle("document.querySelector('.ac-m')?.textContent"))
        self.assertEqual(p.js("[bt.ws.active.st.fn, bt.ws.active.st.s, document.querySelector('#cmd-i').value].join()"), "GP,EQ:GARAN,TYHAO")
        p.tikla(".ac")
        p.bekle("bt.ws.active.doc.sym?.code === 'THYAO' && bt.ws.active.st.fn === 'DES'")
        p.tus("/")
        p.yaz("thyao gpp")
        p.tus("Enter")
        self.assertIn("“gpp” diye bir ekran yok", p.bekle("document.querySelector('.ac-m')?.textContent"))
        p.tus("ArrowDown")
        self.assertEqual(p.js("document.querySelector('#cmd-i').getAttribute('aria-activedescendant')"), "ac0")
        p.tus("Enter")
        p.bekle("bt.ws.active.st.fn === 'GP' && bt.ws.active.doc.sym.code === 'THYAO'")
        for metin, neden in (("olmayanbirsembol", "anlaşılamadı"), ("USDTRY FA", "yalnız hisse ile çalışır")):
            p.tus("/")
            p.yaz(metin)
            p.tus("Enter")
            p.bekle(f"document.querySelector('.ac-m')?.textContent.includes({json.dumps(neden)})", 5, metin)
            p.tus("Escape")
            p.tus("Escape")
        self.assertEqual(p.js("bt.ws.active.st.fn"), "GP")
        # bağlantıdan gelen yanlış sembol panelde açıklanır; ardından yazılan "FA" ondan önceki sembolle açılır
        p.js("bt.exec('TYHAO GP')")
        p.bekle("document.querySelector('.pb .er .op button')")
        self.komut(p, "fa")
        self.assertEqual(p.js("bt.ws.active.st.s + ' ' + bt.ws.active.st.fn"), "EQ:THYAO FA")
        p.js("bt.exec('TYHAO GP')")
        p.tikla(".pb .er .op button")
        p.bekle("bt.ws.active.st.s === 'EQ:THYAO' && !bt.ws.active.doc.error")
        self.temiz(p)

    def test_komut_gunluk_soz(self):
        p = self.ac("THYAO DES")
        for metin, x in (("altın fiyatı", "EMT"), ("faiz", "MAC"), ("yükselenler", "MOST"), ("garanti grafiği", "GP EQ:GARAN"), ("ayarlar", "AYAR"), ("dolar", "DES FX:USDTRY"), ("grafik", "GP FX:USDTRY")):
            self.komut(p, metin)
            self.assertEqual(p.js("bt.ws.active.st.fn + ' ' + bt.ws.active.st.s").split(" ")[:len(x.split())], x.split(), metin)
        # yazarken: ilk satır Enter'ın açacağı ekran, Tab tamamlar, boş kutuda son komutlar ve yardım
        p.tus("/")
        p.yaz("thyao fiyat")
        p.bekle("document.querySelector('.ac .en') && [...document.querySelectorAll('.ac b')].some(e => e.textContent === 'HP')")
        while p.js("document.querySelector('.ac[aria-selected=true] b')?.textContent") != "HP":
            p.tus("ArrowDown")
        p.tus("Tab")
        self.assertEqual(p.js("document.querySelector('#cmd-i').value"), "THYAO HP ")
        p.tus("Escape")
        self.assertEqual(p.js("[document.querySelector('.ac-h').textContent, [...document.querySelectorAll('.ac b')].at(-1).textContent].join()"), "Son komutlar,HELP")
        self.temiz(p)

    def test_paneller(self):
        p = self.ac("THYAO DES")
        self.secenek(p, "Yana böl")
        p.bekle("bt.ws.count() === 2 && " + HAZIR)
        for q in (".sp > .pn:first-child", ".sp > .pn:last-child"):
            self.secenek(p, "Öteki panellerle bağla", q)
        self.komut(p, "GARAN GP")
        p.bekle("bt.ws.panels().every(x => x.st.s === 'EQ:GARAN')", 5, "bağlı panel izlemedi")
        self.assertEqual(p.js("bt.ws.panels().map(x => x.st.fn).sort().join()"), "DES,GP")
        a = p.js("bt.ws.panels()[0].el.getBoundingClientRect().width")
        g = p.yer(".gut")
        p.surukle(g, [g[0] + 200, g[1]])
        self.assertGreater(p.js("bt.ws.panels()[0].el.getBoundingClientRect().width"), a + 150)
        time.sleep(0.8)         # düzen yarım saniye sonra saklanır
        sira = "bt.ws.panels().map(x => (x === bt.ws.active ? '*' : '') + x.st.fn + x.st.s).join()"
        eski = p.js(sira)
        p.cmd("Page.reload")
        p.bekle("window.bt?.ws?.count?.() === 2 && " + HAZIR, 15, "düzen geri gelmedi")
        self.assertEqual(p.js(sira), eski, "sayfa yenilenince panellerin ekranı ya da etkin panel değişti")
        self.assertGreater(p.js("bt.ws.panels()[0].el.getBoundingClientRect().width"), a + 150)
        p.tikla("[aria-label='Büyüt']")
        self.assertEqual(p.js("document.querySelectorAll('.pn').length"), 1)
        p.tikla("[aria-label='Eski boyut']")
        self.assertEqual(p.js("document.querySelectorAll('.pn').length"), 2)
        self.secenek(p, "Alta böl")
        p.bekle("bt.ws.count() === 3")
        while p.js("bt.ws.count()") > 1:
            n = p.js("bt.ws.count()")
            p.tikla("[aria-label='Paneli kapat']")
            p.bekle(f"bt.ws.count() === {n - 1}")
        p.bekle(HAZIR)
        self.temiz(p)

    def test_odak_kaybolmaz(self):
        """Klavyeyle çalışanın yeri: panel açılıp kapanınca, form gönderilince ve ekran kendiliğinden yenilenince odak sayfanın başına düşmez."""
        p = self.ac("ISL")
        burada = "bt.ws.active.el.contains(document.activeElement)"
        self.secenek(p, "Yana böl")
        p.bekle("bt.ws.count() === 2 && " + HAZIR)
        self.assertTrue(p.js(burada), "yeni panel odağı almadı")
        p.tikla("[aria-label='Paneli kapat']")
        p.bekle("bt.ws.count() === 1 && " + HAZIR)
        self.assertTrue(p.js(burada), "panel kapanınca odak düştü")
        p.yut.append("status of 400")
        p.js("document.querySelector('form.fm [type=submit]').focus()")
        p.tus("Enter")                             # boş form: sunucu geri çevirir
        p.bekle("document.querySelector('.fe:not([hidden])')?.textContent.length > 5", 5, "boş form için ileti gelmedi")
        self.assertEqual(p.js("document.activeElement.type"), "submit")
        ad = p.js("(() => { const b = [...document.querySelectorAll('.pc button')].find(b => b.textContent === 'Kendiliğinden'); b.focus(); b.eski = 1; return b.textContent; })()")
        p.js("bt.ws.active.load({ auto: true })")
        time.sleep(0.4)
        p.bekle(HAZIR)
        self.assertEqual(p.js("document.activeElement.textContent"), ad, "ekran yenilenince odak düştü")
        b = p.js("(() => { const b = [...document.querySelectorAll('.pb button')].find(b => b.textContent === 'Sil'); b.focus(); b.eski = 1; return b.textContent; })()")
        p.js("bt.ws.active.load({ auto: true })")
        p.bekle("!document.activeElement.eski && " + HAZIR, 8, "ekran yeniden çizilmedi")
        self.assertEqual(p.js("document.activeElement.textContent"), b, "tablo yenilenince odak düştü")
        self.temiz(p)

    def test_telefon(self):
        """390 piksel: dokunulan düğmeler parmağa göre, yazılar kesilmeden: üzerine gelip tamamını okumak yok."""
        p = self.ac("MOST", w=390, h=844)
        self.assertEqual(p.js("document.documentElement.scrollWidth"), 390)
        self.assertEqual(p.js("[...document.querySelectorAll('#stat button,#help,#brand,.ph .ib')].filter(e => e.offsetWidth && e.offsetHeight < 30).map(e => e.textContent)"), [])
        self.assertTrue(p.js("(e => !e || e.scrollWidth <= e.clientWidth)(document.querySelector('.ph .fr'))"), "başlıktaki tarih kesiliyor")
        p.tus("/")
        p.yaz("gar")
        p.bekle("document.querySelectorAll('.ac').length > 2")
        self.assertEqual(p.js("new Set([...document.querySelectorAll('.ac span')].map(e => Math.round(e.getBoundingClientRect().left))).size"), 1, "önerilerde adlar aynı hizada başlamıyor")
        p.tus("Escape")
        self.komut(p, "FLDS")
        self.assertEqual(p.js("bt.ws.active.st.fn"), "FLDS")
        p.bekle("document.querySelector('.tb.wide')", 5, "tablo yana kaymıyor")
        self.assertEqual(p.js("[...document.querySelectorAll('.tb.wide td:first-child:not([colspan])')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)"), [], "yerinde duran sütunda ad kesiliyor")
        self.komut(p, "ISL")
        # kutunun eni yazıyla büyür; örnek metin sığar
        self.assertEqual(p.js("(() => { const c = document.createElement('canvas').getContext('2d'); return [...document.querySelectorAll('.fm .in[placeholder]')].filter(e => e.getClientRects().length).filter(e => { c.font = getComputedStyle(e).font; return c.measureText(e.placeholder).width > e.clientWidth - 10; }).map(e => e.placeholder); })()"), [])
        self.temiz(p)

    def test_sekmeler(self):
        p = self.ac()
        n = p.js("bt.ws.tabs.length")
        p.tikla("[aria-label='Yeni sekme']")
        p.bekle(f"bt.ws.tabs.length === {n + 1} && " + HAZIR)
        p.tikla("#foot button.hot", n=2)
        p.bekle("document.activeElement === document.querySelector('#foot input')")
        p.js("bt.drawTabs()")                      # durum güncellemesi yazılan adı silmemeli
        self.assertTrue(p.js("document.activeElement === document.querySelector('#foot input')"))
        p.yaz("Bankalar")
        p.tus("Enter")
        p.bekle("document.querySelector('#foot button.hot')?.textContent.startsWith('Bankalar')")
        self.komut(p, "AKBNK DES")
        p.tus("1", "Alt")
        p.bekle("bt.ws.cur === 0 && bt.ws.active.st.fn === 'TOP'")
        time.sleep(0.8)
        p.cmd("Page.reload")
        p.bekle(f"window.bt?.ws?.tabs?.length === {n + 1} && " + HAZIR, 15, "sekmeler geri gelmedi")
        p.tus(str(n + 1), "Alt")
        p.bekle("bt.ws.active.doc?.sym?.code === 'AKBNK'")
        p.tikla("[aria-label='Sekmeyi kapat']")
        p.bekle(f"bt.ws.tabs.length === {n}")
        self.temiz(p)

    # -- ekran sekmeleri, sıradaki adımlar, bütün ekranların menüsü --
    SEK = "[...document.querySelectorAll('.pn.on .sks button')].map(b => b.dataset.c).join(' ')"
    SECILI = "document.querySelector('.pn.on .sks [aria-selected=true]')?.dataset.c"

    def test_ekran_sekmeleri(self):
        """Sekmeler sembolü ve borsayı taşır, klavyeyle gezilir, tek satırdır; o sembolde çalışmayan ekran satırda yoktur, zorlanınca neden ve seçenek yazar."""
        p = self.ac("AAPL DES")
        self.assertRegex(p.js(self.SEK), r"^DES GP FA RV ERN DVD N$")
        self.assertEqual(p.js("[...document.querySelectorAll('.sks button')].filter(b => /OMON|VIOP|KAP|YAB/.test(b.dataset.c)).length"), 0)
        self.assertLessEqual(p.js("document.querySelector('.sek').offsetHeight"), 36)
        p.tikla(".sks [data-c=DVD]")
        self.assertEqual(p.js(self.SECILI), "DVD", "seçilen sekme yanıt beklenmeden işaretlenmeli")
        p.bekle("bt.ws.active.doc.fn === 'DVD' && " + HAZIR)
        self.assertEqual(p.js("bt.ws.active.st.s"), "US:AAPL")
        # tek Tab durağı; oklar gezdirir ama ekranı değiştirmez, Enter açar, odak satırda kalır
        self.assertEqual(p.js("[...document.querySelectorAll('.sks button')].filter(b => b.tabIndex === 0).map(b => b.dataset.c).join()"), "DVD")
        p.js("document.querySelector('.sks [data-c=DVD]').focus()")
        for t in ("Home", "ArrowRight"):
            p.tus(t)
        self.assertEqual(p.js("document.activeElement.dataset.c + bt.ws.active.st.fn"), "GPDVD")
        p.tus("Enter")
        p.bekle("bt.ws.active.doc.fn === 'GP' && " + HAZIR)
        self.assertEqual(p.js("document.activeElement.dataset.c"), "GP", "ekran açılınca odak sekmeden düştü")
        # borsa sekmeden sekmeye taşınır
        self.komut(p, "MOST ABD")
        self.assertNotIn("BIST", p.js(self.SEK).split())
        p.tikla(".sks [data-c=IMAP]")
        p.bekle("bt.ws.active.doc.fn === 'IMAP' && " + HAZIR)
        self.assertEqual(p.js("bt.ws.active.doc.controls.find(c => c.id === 'm').value"), "US")
        # bağlantıdan zorlanan ekran başka bir şeyin verisini göstermez
        p.js("bt.ws.active.go({ fn: 'OMON', s: 'US:AAPL' })")
        p.bekle("bt.ws.active.doc?.fn === 'OMON' && document.querySelectorAll('.pb .er .op button').length >= 2")
        self.assertIn("Borsa İstanbul", p.js("document.querySelector('.pb .er').textContent"))
        self.assertIn("DES", p.js(self.SEK).split())
        self.assertNotIn("OMON", p.js(self.SEK).split())
        p.tikla(".pb .er .op button")
        p.bekle("bt.ws.active.doc.fn !== 'OMON' && !bt.ws.active.doc.error && " + HAZIR)
        self.assertEqual(p.js("bt.ws.active.st.s"), "US:AAPL")
        self.temiz(p)

    def test_ekran_menusu(self):
        """Ekran kodundaki ▾: önce o sembolde en çok işe yarayanlar, sonra gruplar, en altta yönetim; arama, Esc ve oklar."""
        p = self.ac("AAPL DES")
        kod = "[...document.querySelectorAll('.ek .el button')].filter(b => b.getClientRects().length).map(b => b.querySelector('b').textContent).join(' ')"
        p.tikla(".ph .fc")
        p.bekle("document.querySelector('.ek')")
        self.assertEqual(p.js("document.activeElement.type"), "search")
        self.assertEqual(p.js("document.querySelectorAll('.ek .ilk button').length"), 12)
        xs = p.js(kod).split()
        self.assertEqual(xs[:2] + [x for x in ("OMON", "VIOP", "TOP", "PORT") if x in xs], ["DES", "GP"], "çalışmayan ya da sembolsüz ekran menüde")
        self.assertEqual(len(xs), len(set(xs)))
        self.assertEqual(p.js("[...document.querySelectorAll('.ek .ey button')].map(b => b.firstChild.textContent).join('|')"), "Favorilere ekle|Kişiselleştir|Bu sekmeyi düzen olarak sakla…")
        self.assertTrue(p.js("(m => m.lastElementChild.matches('.ey') && m.getBoundingClientRect().bottom <= innerHeight)(document.querySelector('.ek'))"), "yönetim satırları menünün sonunda ve görünür olmalı")
        p.yaz("temettü")
        self.assertEqual(p.bekle(f"{kod}.split(' ').length < 9 && {kod}").split()[0], "DVD")
        p.tus("Enter")
        p.bekle("!document.querySelector('.ek') && bt.ws.active.doc.fn === 'DVD' && " + HAZIR)
        self.assertEqual(p.js("bt.ws.active.st.s"), "US:AAPL")
        p.tikla(".ph .fc")
        p.bekle("document.querySelector('.ek')")
        p.tus("Escape")
        self.assertFalse(p.js("!!document.querySelector('.ek')"))
        self.assertTrue(p.js("document.activeElement.matches('.ph .fc')"), "Esc odağı düğmeye geri vermeli")
        # satırın sonundaki Hepsi aynı menüyü açar; sembolsüz ekran aranınca da bulunur
        p.tikla(".skh")
        p.bekle("document.querySelector('.ek')")
        p.yaz("portföy")
        p.bekle(f"{kod}.split(' ').includes('PORT')")
        p.tus("Escape")
        self.temiz(p)

    def test_sekmeler_dar_yerde(self):
        """Kalabalık düzende satır küçülür, çok küçük panelde gizlenir; telefonda tek satırda yana kayar."""
        p = self.ac("THYAO DES", w=1000, h=800)
        boy = "document.querySelector('.sek').offsetHeight"
        tam = p.js(boy)
        p.boyut(1000, 460)
        p.bekle(f"{boy} > 0 && {boy} < {tam}", 3, "alçak panelde satır küçülmedi")
        p.boyut(1000, 320)
        p.bekle(f"{boy} === 0", 3, "çok küçük panelde satır gizlenmedi")
        p.boyut(390, 844)
        p.bekle(f"{boy} >= 26", 3, "telefonda satır görünmüyor")
        self.assertLessEqual(p.js(boy), 36)
        self.assertEqual(p.js("document.documentElement.scrollWidth"), 390)
        self.assertGreater(p.js("(e => e.scrollWidth - e.clientWidth)(document.querySelector('.sks'))"), 100)
        self.komut(p, "THYAO BTST")
        self.assertTrue(p.js("(b => { const r = b.getBoundingClientRect(), k = b.parentElement.getBoundingClientRect(); return r.left >= k.left - 1 && r.right <= k.right + 1; })(document.querySelector('.sks [aria-selected=true]'))"), "seçili sekme görünür yere kaymadı")
        p.tikla(".ph .fc")
        p.bekle("document.querySelector('.ek')")
        self.assertTrue(p.js("(r => r.left >= 0 && r.right <= 390 && r.bottom <= 844)(document.querySelector('.ek').getBoundingClientRect())"), "menü telefona sığmıyor")
        self.temiz(p)

    def test_sekmeler_kapatilir(self):
        p = self.ac("AYAR görünüm")
        self.addCleanup(self.s.post, "do/settings", {"tabs": True})
        boy = "document.querySelector('.sek').offsetHeight"
        self.assertGreater(p.js(boy), 0)
        p.tikla("[data-k=tabs]")
        p.bekle(f"{boy} === 0", 5, "ayar hemen uygulanmadı")
        self.komut(p, "THYAO DES")
        self.assertEqual(p.js(boy), 0)
        time.sleep(0.8)
        p.cmd("Page.reload")
        p.bekle(HAZIR, 15)
        self.assertEqual(p.js(boy), 0, "yenileyince sekmeler geri geldi")
        self.s.post("do/settings", {"tabs": True})
        p.bekle(f"{boy} > 0", 5, "başka pencereden açılan ayar gelmedi")
        p.cmd("Emulation.setEmulatedMedia", {"media": "print"})
        self.assertEqual(p.js(boy), 0, "kâğıda sekme basılıyor")
        p.cmd("Emulation.setEmulatedMedia", {"media": ""})
        self.temiz(p)

    # -- yardım --
    def test_yardim_yanda(self):
        """Başlıktaki ? ve ? tuşu bulunulan ekranın yardımını yanda açar; Esc kapatır, odak yerine döner."""
        p = self.ac("THYAO GP")
        en = "document.querySelector('.pb canvas').getBoundingClientRect().width"
        w = p.bekle(en)
        p.tus("?")
        self.assertIn("GP: Fiyat grafiği", p.bekle("document.querySelector('.hp .df') && document.querySelector('.hp').textContent", 5, "? yardımı açmadı"))
        p.bekle(f"{en} < {w} - 300", 3, "grafik yardımın altında kaldı")
        self.assertTrue(p.js("document.querySelector('.hp').contains(document.activeElement)"))
        p.tus("Escape")
        p.bekle(f"!document.querySelector('.hp') && Math.abs({en} - {w}) < 2", 3)
        p.tikla(".ph .qm")
        p.bekle("document.querySelector('.hp .df.cmd a')")
        p.tikla(".hp .df.cmd a")                       # aynı ekranı açan örnek yardımı kapatmaz, başka ekran kapatır
        p.bekle("bt.ws.active.st.a === 'hafta' && document.querySelector('.hp') && " + HAZIR)
        self.komut(p, "GARAN GP")                      # açık yardım yeni sembole göre yenilenir
        p.bekle("[...document.querySelectorAll('.hp .df.cmd a')].some(a => a.textContent.startsWith('GARAN GP'))", 5, "yardımdaki örnekler eski sembolde kaldı")
        self.komut(p, "THYAO FA")
        self.assertFalse(p.js("!!document.querySelector('.hp')"))
        p.boyut(390, 844)                              # telefonda yardım ekranı örter; açılan komutun sonucu görünsün diye kapanır
        p.tikla(".ph .qm")
        p.bekle("document.querySelector('.hp .df.cmd a')")
        self.assertEqual(p.js("document.querySelector('.hp').offsetWidth"), p.js("document.querySelector('.pn').clientWidth"))
        p.tikla(".hp .df.cmd a")
        p.bekle("!document.querySelector('.hp') && " + HAZIR)
        self.temiz(p)

    def test_rehber(self):
        p = self.ac("THYAO DES")
        bolum = "document.querySelector('.pc [aria-pressed=true]').textContent"
        p.tikla("#help")
        p.bekle(f"bt.ws.active.st.fn === 'HELP' && {bolum} === 'Başlangıç'")
        self.komut(p, "THYAO GP")
        p.tus("/")
        p.yaz("THYAO GP")
        p.tus("?")
        self.assertEqual(p.js("document.querySelector('#cmd-i').value"), "THYAO GP?", "kutuya yazarken ? harf olarak kalmalı")
        p.tus("Enter")
        self.assertIn("GP: Fiyat grafiği", p.bekle("bt.ws.active.st.fn === 'HELP' && " + HAZIR + " && document.querySelector('.ph').textContent"))
        self.komut(p, "THYAO GP")
        p.tus("/")
        p.yaz("yarım kalan")
        p.tus("F1")
        p.bekle(f"bt.ws.active.st.fn === 'HELP' && document.querySelector('#cmd-i').value === '' && {bolum} === 'Başlangıç'")
        # bölüm düğmesi yeni bir sayfadır: baştan okunur, geri tuşu öncekine döner
        p.tikla("metin=Terimler")
        p.bekle(f"{bolum} === 'Terimler' && {HAZIR}")
        p.js("document.querySelector('.pb').scrollTop = 900")
        p.tikla("metin=Kısayollar")
        p.bekle(f"{bolum} === 'Kısayollar' && {HAZIR}")
        self.assertEqual(p.js("[document.querySelector('.pb').scrollTop, !!document.querySelector('.pb kbd'), location.hash].join()"), "0,true,#HELP+" + p.js("encodeURIComponent('kısayollar')"))
        p.tus("ArrowLeft", "Alt")
        p.bekle(f"{bolum} === 'Terimler'")
        # yazdıkça arar, odak ve yazılan kaybolmaz
        p.tikla(".pc input[name=q]")
        for parca in ("te", "met", "tü"):
            p.yaz(parca)
            time.sleep(0.3)
        p.bekle("document.querySelector('.pb').textContent.includes('Temettü verenler hangileri?')", 5, "arama sonucu gelmedi")
        self.assertEqual(p.js("document.activeElement.name + document.activeElement.value + document.activeElement.selectionStart"), "qtemettü7")
        self.temiz(p)

    def test_saat_dilimi(self):
        """Ekrandaki saatler tarayıcının saat dilimiyle yazılır ve nerenin saati olduğu yanında durur; ayardan borsanın saatine çevrilir."""
        self.addCleanup(self.s.post, "do/ayar_sifirla", {})
        p = self.ac("BORS")
        yer, saat = "document.querySelector('#stat .clk .yer')?.textContent", "document.querySelector('#stat .clk').firstChild.textContent"
        self.assertEqual(p.js(yer), "İstanbul")
        dk = lambda x: int(x[:2]) * 60 + int(x[3:5])
        ist = dk(p.js(saat))
        tr = "[...document.querySelectorAll('.sea .ser')].find(e => e.textContent.includes('Türkiye'))"
        self.assertIn("İstanbul saatiyle 09:40", p.js(f"{tr}.dataset.tip"))
        p.cmd("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Tokyo"})          # yaz saati uygulamaz: farkı hep altı saat
        p.cmd("Page.reload")
        p.bekle(f"{yer} === 'Tokyo' && " + HAZIR, 20, "saat tarayıcının saat dilimiyle yazılmadı")
        self.assertIn((dk(p.js(saat)) - ist) % 1440, (360, 361, 362))
        p.bekle(f"{tr}?.dataset.tip.includes('Tokyo saatiyle 15:40') && {tr}.dataset.tip.includes('orada 09:40')", 8, "seans çizelgesi eski saatle kaldı")
        self.s.post("do/settings", {"saat": "borsa"})
        p.cmd("Page.reload")
        p.bekle(f"{yer} === 'İstanbul' && " + HAZIR, 20, "“borsanın saati” ayarı uygulanmadı")
        self.temiz(p)

    def test_tur(self):
        """Altı adımlık tur: her adım kendi ekranını açar; bitince ya da Esc ile kapanınca turdan önceki ekran geri gelir."""
        p = self.ac("THYAO GP")
        for bitir in ("son", "esc"):
            p.js("bt.tur.basla()")
            p.bekle("document.querySelector('.tur')")
            n = 0
            while p.js("!!document.querySelector('.tur')"):
                n += 1
                self.assertTrue(p.js("document.querySelector('.trn').textContent").startswith(f"{n} / 6"))
                self.assertNotIn("null", p.js("document.querySelector('.tur').textContent"))
                if bitir == "esc" and n == 3:
                    p.tus("Escape")
                    break
                p.tikla(".tur .trd button:last-child")
                p.bekle(f"!document.querySelector('.tur') || document.querySelector('.trn').textContent.startsWith('{n + 1} / 6')", 5)
            p.bekle("!document.querySelector('.tur') && bt.ws.count() === 1 && bt.ws.active.st.fn === 'GP' && bt.ws.active.st.s === 'EQ:THYAO' && " + HAZIR, 10, "turdan önceki ekran geri gelmedi")
            self.assertEqual(n, 6 if bitir == "son" else 3)
        self.temiz(p)

    def test_fiyat_penceresi(self):
        """Fiyat siteleri kapalıysa bir kez sorulur: “Şimdi değil” hiçbir şeyi değiştirmez ve yeniden sorulmaz, “Fiyatları aç” yalnız o siteleri açar."""
        self.addCleanup(self.s.post, "do/settings", {"kapali": ""})
        self.s.post("do/settings", {"kapali": "cnbc yahoo nasdaq isy"})
        p = self.ac("THYAO GP")
        p.js("localStorage.removeItem('bt.fiyat'); location.reload()")
        p.bekle("document.querySelector('.fya[open]')", 10, "fiyatlar kapalıyken pencere çıkmadı")
        self.assertEqual(p.js("document.querySelectorAll('.fya a[href^=http]').length"), 3)
        p.tikla(".fya .bt:not(.go)")
        p.bekle("!document.querySelector('.fya')")
        self.assertEqual(set(p.js("fetch('/api/ayar').then(r => r.json()).then(s => s.kapali)").split()), {"cnbc", "yahoo", "nasdaq", "isy"})
        p.js("location.reload()")
        p.bekle("window.bt?.ws?.active?.doc")
        time.sleep(2)
        self.assertFalse(p.js("!!document.querySelector('.fya')"), "ikinci kez soruldu")
        p.js("localStorage.removeItem('bt.fiyat'); location.reload()")
        p.bekle("document.querySelector('.fya[open]')", 10)
        p.tikla(".fya .go")
        p.bekle("!document.querySelector('.fya')")
        self.assertEqual(p.js("fetch('/api/ayar').then(r => r.json()).then(s => s.kapali)"), "isy")

    def test_serit_yarim_oge_cizmez(self):
        """Üst şeritte sığmayan öğe hiç görünmez; görünenler seçilen sıranın başından gelir ve genişlik değişince yeniden hesaplanır."""
        self.s.post("do/settings", {"ribbon_on": True})
        self.addCleanup(self.s.post, "do/settings", {"ribbon_on": False})
        p = self.ac("HELP")
        p.bekle("document.querySelectorAll('#ribbon .rb').length > 3")
        olc = """(() => { const w = document.querySelector('#ribbon').getBoundingClientRect(), xs = [...document.querySelectorAll('#ribbon .rb')], g = xs.map(x => getComputedStyle(x).visibility === 'visible'), n = g.indexOf(false) < 0 ? xs.length : g.indexOf(false);
                 return {n, bas: g.slice(n).every(x => !x), yarim: xs.slice(0, n).filter(x => { const r = x.getBoundingClientRect(); return r.right > w.right + 1 || r.bottom > w.bottom + 1; }).length}; })()"""
        n = []
        for w in (1900, 1280, 1024, 1900):
            p.boyut(w, 900)
            time.sleep(0.3)
            r = p.js(olc)
            self.assertEqual((r["yarim"], r["bas"]), (0, True), f"{w} px: {r}")
            n.append(r["n"])
        self.assertTrue(n[0] > n[1] >= n[2] and n[0] == n[3], n)
        self.temiz(p)

    # -- bileşenler --
    def test_tablo(self):
        p = self.ac("FLDS")
        tb = "[...document.querySelectorAll('.bk')].find(b => b.querySelector('h3')?.textContent.startsWith('Alanlar'))"
        kod = lambda: p.js(f"[...{tb}.querySelectorAll('tbody tr')].map(r => r.cells[0]?.textContent).filter(Boolean).slice(0, 5).join()")
        self.assertGreater(p.js(f"{tb}.querySelectorAll('tbody tr').length"), 40)
        ilk = kod()
        x = p.js(f"(()=>{{const r={tb}.querySelector('th').getBoundingClientRect(); return [r.left+12, r.top+r.height/2];}})()")
        p.js(f"{tb}.querySelector('th').scrollIntoView({{block:'center'}})")
        x = p.js(f"(()=>{{const r={tb}.querySelector('th').getBoundingClientRect(); return [r.left+12, r.top+r.height/2];}})()")
        p.tikla(x)
        bir = kod()
        p.tikla(x)
        self.assertNotEqual(bir, kod(), "ikinci tıklama sırayı çevirmedi")
        self.assertTrue(ilk and bir)
        p.js(f"{tb}.querySelector('h3 input').focus()")
        p.yaz("temettü")
        p.bekle(f"{tb}.querySelectorAll('tbody tr').length < 20", 4, "arama süzmedi")
        self.assertTrue(p.js(f"[...{tb}.querySelectorAll('tbody tr')].length > 0"))
        p.yut.append("blob:x")
        p.js("window.__csv = 0; URL.createObjectURL = b => { window.__csv = b.size; return 'blob:x'; }")
        p.js("[...document.querySelectorAll('.bk h3 button')].find(b => b.textContent === 'CSV').click()")
        p.bekle("window.__csv > 50", 3, "CSV üretilmedi")
        self.temiz(p)

    def test_telefonda_adlar(self):
        """390 pikselde ad sütunu okunur: sinyal adı en çok iki satır, fonun adı kurucusunun kalıp sözü olmadan iki satır, zincirin üst başlığı kesilmeden."""
        satir = "(e => { const r = document.createRange(); r.selectNodeContents(e); return new Set([...r.getClientRects()].map(q => Math.round(q.top))).size; })"
        p = self.ac("THYAO TA", w=390, h=844)
        self.assertEqual(p.js(f"[...document.querySelectorAll('td.w:first-child')].filter(e => {satir}(e) > 2).map(e => e.textContent)"), [])
        self.assertGreater(p.js("document.querySelectorAll('td.w:first-child').length"), 3)
        p = self.ac("FON", w=390, h=844)
        self.assertGreater(p.js("[...document.querySelectorAll('.iki')].filter(e => e.offsetWidth).length"), 3)
        self.assertEqual(p.js("[...document.querySelectorAll('.iki')].filter(e => e.previousSibling.offsetWidth).length"), 0, "uzun ad telefonda da duruyor")
        self.assertEqual(p.js("[...document.querySelectorAll('.iki')].filter(e => e.offsetHeight > 2.2 * parseFloat(getComputedStyle(e).lineHeight)).length"), 0)
        p = self.ac("XU030 OMON", w=390, h=844)
        p.bekle("document.querySelector('.tb.mid.wide')?.scrollLeft > 0", 5, "zincir ortadan başlamadı")
        self.assertEqual(p.js("""(() => { const b = document.querySelector('.tb.mid').getBoundingClientRect(); return [...document.querySelectorAll('.mid .ust')].map(e => { const r = document.createRange(); r.selectNodeContents(e); const q = r.getBoundingClientRect(); return q.left >= b.left && q.right <= b.right; }); })()"""), [True, True], "alım ve satım başlığı ilk bakışta kesiliyor")
        self.temiz(p)

    def test_adlar_yer_kadar_kisalir(self):
        """Az taşan tabloda adlar yerin elverdiği kadar kısalır: yer varken 26 harfe inmez, tablo kutuyu taşmaz."""
        p = self.ac("FLDS", w=1300, h=844)
        p.js("""(async () => { const { all } = await import('/js/ui/blocks.js'), q = bt.ws.active.body, ad = 'Uzun Adlı Deneme Şirketi Anonim Ortaklığı ve İştirakleri';
                q.replaceChildren(...all([{ t: 'table', title: 'Deneme', search: false, cols: [{ id: 'n', label: 'Ad', f: 'str', nm: true }, { id: 'x', label: 'Söz', f: 'str' }], rows: [1, 2, 3].map(i => ({ n: ad + i, x: 'x'.repeat(112) })) }], { states: {}, open() {} })); window.__cizildi = 1; })()""")
        p.bekle("window.__cizildi && document.querySelector('.tb')?.style.getPropertyValue('--ad')", 5, "adlar kısalmadı")
        self.assertGreater(p.js("parseInt(document.querySelector('.tb').style.getPropertyValue('--ad'))"), 30)
        self.assertTrue(p.js("(e => e.querySelector('table').offsetWidth <= e.clientWidth + 2 && !e.classList.contains('wide'))(document.querySelector('.tb'))"))
        self.assertIn("Anonim", p.js("document.querySelector('td.nm').dataset.tip"), "kısalan adın tamı ipucunda yok")

    def test_ust_baslik(self):
        """Yan yana sütunların ortak başlığı kendi sütunlarının üstünde durur; telefonda bazı sütunlar gizlenince de."""
        tb = "[...document.querySelectorAll('.bk .tb table')].find(t => t.querySelector('.hg'))"
        kayan = f"""(() => {{ const v = e => getComputedStyle(e).display !== 'none', t = {tb}, alt = [...t.querySelectorAll('thead tr:last-child th')].filter(v), g = [...t.querySelectorAll('.hg')].filter(v), out = [];
                    if (g.length !== 1) return ['üst başlık satırı: ' + g.length];
                    let i = 0; for (const c of g[0].cells) {{ const q = c.getBoundingClientRect(), a = alt[i].getBoundingClientRect(), z = alt[i + c.colSpan - 1].getBoundingClientRect(); if (Math.abs(q.left - a.left) > 1 || Math.abs(q.right - z.right) > 1) out.push(c.textContent); i += c.colSpan; }}
                    return i === alt.length ? out : out.concat('sütun sayısı ' + i + ' / ' + alt.length); }})()"""
        for en in (1500, 390):
            for k in ("FAA FON", "FON"):
                p = self.ac(k, w=en, h=844)
                self.assertEqual(p.js(kayan), [], f"{k}, {en} px")
        p = self.ac("FON")
        th = f"[...{tb}.querySelectorAll('thead tr:last-child th')].find(x => x.dataset.c === 'm3')"
        ilk = p.js(f"[...{tb}.querySelectorAll('tbody tr')].map(r => r.cells[6].textContent).join()")
        p.js(f"{th}.scrollIntoView({{block: 'center'}})")
        yer = p.js(f"(()=>{{const r={th}.getBoundingClientRect(); return [r.left + 12, r.top + r.height / 2];}})()")
        p.tikla(yer)
        p.bekle(f"{th}.getAttribute('aria-sort') === 'descending'", 3, "alt başlık sıralamadı")
        p.tikla(yer)
        p.bekle(f"{th}.getAttribute('aria-sort') === 'ascending'", 3)
        self.assertTrue(ilk)
        self.temiz(p)

    def test_metindeki_komut(self):
        """Notta, hata ipucunda ve yardımda adı geçen ekran tıklanınca açılır. “KAP bilanço” KAP'ta arar, Kaplamin'in bilançosunu açmaz."""
        p = self.ac("WECO yokböyle")
        self.assertIn("“yokböyle” adlı ülke ya da gösterge bulunamadı", p.js("document.querySelector('.pb').textContent"))
        p.js("[...document.querySelectorAll('.pb .er a, .pb .er button')].find(a => a.textContent === 'WECO Brezilya').click()")
        p.bekle("bt.ws.active.doc.title === 'Brezilya' && " + HAZIR, 5, "ipucundaki komut açılmadı")
        p = self.ac("KAP bilanço")
        self.assertEqual(p.js("[bt.ws.active.st.fn, bt.ws.active.st.s || '', bt.ws.active.st.a].join()"), "KAP,,bilanço")
        self.komut(p, "KAP")
        p.tikla(".ph .qm")
        p.bekle("[...document.querySelectorAll('.hp .df.cmd a')].some(a => a.textContent === 'KAP bilanço')")
        p.js("[...document.querySelectorAll('.hp .df.cmd a')].find(a => a.textContent === 'KAP bilanço').click()")
        p.bekle("bt.ws.active.st.fn === 'KAP' && !bt.ws.active.st.s && bt.ws.active.st.a === 'bilanço' && " + HAZIR, 5, "yardımdaki örnek başka ekran açtı")
        self.temiz(p)

    def test_telefonda_baslik(self):
        """Panel başlığındaki gün dar ekranda kesilmez: yalnız gün yazar, durum sözü ipucunda durur; o da sığmazsa hiç görünmez."""
        p = self.ac("GARAN DES", w=390, h=844)
        self.komut(p, "THYAO DES")                     # geri düğmesi de yer kaplar
        olc = """(() => { const f = document.querySelector('.ph .fr:not(.wt)'), b = f.getBoundingClientRect(), h = document.querySelector('.ph'), r = document.createRange(); r.selectNodeContents(f);
                 const t = [...r.getClientRects()].filter(q => q.width > 1).pop(); return [f.innerText.trim(), t.top < b.bottom - 4, t.right - b.right, h.scrollWidth - h.clientWidth, f.dataset.tip || '']; })()"""
        q = p.js(olc)
        self.assertRegex(q[0], r"^\d\d\.\d\d")
        self.assertTrue(not q[1] or q[2] <= 1, q)      # ya bütünüyle görünür ya hiç
        self.assertLessEqual(q[3], 0, q)
        self.assertGreater(len(q[4]), 8)
        self.komut(p, "XU100 DES")
        q = p.js(olc)
        self.assertTrue(not q[1] or q[2] <= 1, q)      # ya bütünüyle görünür ya hiç
        self.temiz(p)

    def test_ulke_karsilastirma(self):
        """Türkiye süzgeçte kaybolmaz; IMF tahmini kesik çizilir ve gösterge değeri son gerçekleşmedir; ülke değişince sayfa düzeni korunur."""
        p = self.ac("WECO")
        p.js("[...document.querySelectorAll('.bk')].find(b => b.querySelector('h3')?.textContent.startsWith('Ülkeler')).querySelector('h3 input').focus()")
        p.yaz("brezil")
        p.bekle("[...document.querySelector('.bk table').querySelectorAll('tbody tr')].map(r => r.cells[0].textContent).join() === 'Brezilya,Türkiye'", 4, "süzgeç Türkiye'yi de sildi")
        p.js("document.activeElement.blur()")
        self.komut(p, "WECO Brezilya")
        p.bekle("document.querySelectorAll('svg path[stroke-dasharray]').length > 5", 5, "tahmin kesik çizilmedi")
        g = p.js("(()=>{const f=(x,o=[])=>{if(Array.isArray(x)) x.forEach(y=>f(y,o)); else if(x&&typeof x==='object'){if(x.t==='line'&&x.title==='Reel büyüme') o.push(x); Object.values(x).forEach(y=>f(y,o));} return o;}; const s=f(bt.ws.active.doc.blocks)[0].series[0];"
                 " const v=s.v[s.d.indexOf(s.fc)], b=[...document.querySelectorAll('.bk')].find(b => b.querySelector('h3')?.textContent.startsWith('Reel büyüme')); return [v.toFixed(1).replace('.', ',').replace('-', ''), b.textContent];})()")
        self.assertIn("%" + g[0], g[1])
        p.js("(()=>{const e=[...document.querySelectorAll('select')].find(x => x.value === 'BRA'); e.value = 'MEX'; e.dispatchEvent(new Event('change', {bubbles: true}));})()")
        p.bekle("bt.ws.active.doc.title === 'Meksika' && " + HAZIR, 8, "ülke değişmedi")
        self.temiz(p)

    def test_baglanti_yeni_panelde(self):
        p = self.ac("MOST")
        p.tikla("tbody a, tbody button", mod="Meta" if sys.platform == "darwin" else "Ctrl")
        p.bekle("bt.ws.count() === 2 && " + HAZIR, 8, "Ctrl ile tıklama yeni panel açmadı")
        p.tikla(".sp > .pn:first-child tbody a, .sp > .pn:first-child tbody button")
        p.bekle("bt.ws.panels()[0].st.fn !== 'MOST'")
        self.temiz(p)

    def test_fiyat_grafigi(self):
        p = self.ac("THYAO GP")
        p.bekle("document.querySelector('.pb canvas')")
        for ad in ("3Y", "3A", "1Y"):
            p.tikla("metin=" + ad)
        self.assertEqual(p.js("[...document.querySelectorAll('.pb button')].filter(b => b.getAttribute('aria-pressed') === 'true').some(b => b.textContent.trim() === '1Y')"), True)
        n = lambda: len(p.js("bt.ws.active.doc.blocks[0].data.draw") or [])
        self.assertEqual(n(), 0)
        k = p.js("(()=>{const r=document.querySelector('.pb canvas').getBoundingClientRect(); return [r.left, r.top, r.width, r.height];})()")
        p.tikla("[data-tip^='Yatay'],[aria-label^='Yatay']")
        p.tikla([k[0] + k[2] * 0.5, k[1] + k[3] * 0.4])
        p.bekle("fetch('/api/fn/GP?s=EQ:THYAO').then(r => r.json()).then(d => d.blocks[0].data.draw?.length === 1)", 6, "çizgi saklanmadı")
        p.cmd("Page.reload")
        p.bekle(HAZIR + " && document.querySelector('.pb canvas')", 15)
        self.assertEqual(n(), 1)
        y = p.js("(()=>{const r=document.querySelector('.pb canvas').getBoundingClientRect(); return [r.left, r.top, r.width, r.height];})()")
        self.assertEqual(y, k, "çizim eklenince araç çubuğu grafiği kaydırdı")
        p.tikla([k[0] + k[2] * 0.7, k[1] + k[3] * 0.4])
        p.tus("Delete")
        p.bekle("fetch('/api/fn/GP?s=EQ:THYAO').then(r => r.json()).then(d => !d.blocks[0].data.draw?.length)", 6, "çizgi silinmedi")
        for k in ("GIP", "GP"):                        # günlükten dakikalığa ve geri: aynı panelde zamanın yazılışı değişir
            self.komut(p, "THYAO " + k)
            p.bekle(f"bt.ws.active.doc.fn === '{k}' && document.querySelector('.pb canvas') && " + HAZIR)
        self.temiz(p)

    # -- grafikler: ölçme, dönem, olaylar, resim --
    AD = "document.querySelector('.ch.zs svg').getAttribute('aria-label')"

    def cizim(self, p, i: int = 0):
        """i'inci zaman grafiğinin yeri: sol, üst, en, boy"""
        return p.js("(()=>{const e=[...document.querySelectorAll('.ch.zs svg')][%d]; e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); return [r.left,r.top,r.width,r.height];})()" % i)

    def parmak(self, p, a, b):
        """Dokunup sürükleme; tarayıcı kaydırmayı gerçek telefondaki gibi kendi yapar"""
        d = lambda tip, n: p.cmd("Input.dispatchTouchEvent", {"type": tip, "touchPoints": n})
        d("touchStart", [{"x": a[0], "y": a[1]}])
        for k in range(1, 11):
            d("touchMove", [{"x": a[0] + (b[0] - a[0]) * k / 10, "y": a[1] + (b[1] - a[1]) * k / 10}])
            time.sleep(0.016)
        d("touchEnd", [])
        time.sleep(0.3)

    def test_surukleyerek_olcme(self):
        """Yazan iki günün kapanışları grafiğin verisinden bulunur; yüzde ve seans sayısı onlardan hesaplananla aynı olmalı."""
        p = self.ac("THYAO DES")
        v = p.js("(()=>{const f=x=>x.flatMap(b=>[b,...f(b.blocks||[])]), q=f(bt.ws.active.doc.blocks).find(b=>b.t==='line').series[0]; return {d:q.d, v:q.v};})()")
        ad = p.js(self.AD)
        x, y, w, h = self.cizim(p)
        p.surukle([x + w * 0.3, y + h * 0.4], [x + w * 0.6, y + h * 0.5])
        t = p.js(self.AD)
        m = re.match(re.escape(ad) + r": (\d+) (\w+) → (\d+) (\w+) · ([+−])%([\d.,]+) · (\d+) seans, BIST 100 [+−]?%[\d.,]+$", t)
        self.assertTrue(m, t)
        gun = lambda g, a: v["d"].index(20260000 + (tr.AY.index(a) + 1) * 100 + int(g))
        i, j = gun(m[1], m[2]), gun(m[3], m[4])
        self.assertEqual(j - i, int(m[7]))
        self.assertEqual(tr.fmt(abs(v["v"][j] / v["v"][i] - 1) * 100, 2), m[6])
        self.assertEqual(m[5] == "+", v["v"][j] > v["v"][i])
        self.assertEqual(p.js("getSelection().toString()"), "", "sürüklerken yazı seçildi")
        p.fare("mouseMoved", 5, 5)
        self.assertEqual(p.js(self.AD), t, "bırakınca ölçü kalmalı")
        p.tikla([x + w * 0.8, y + h * 0.4])
        self.assertEqual(p.js(self.AD), ad, "tıklayınca ölçü gitmeli")
        # klavye: oklar imleci, Shift ile ölçer; Esc yalnız ölçüyü siler
        p.js("document.querySelector('.ch.zs svg').focus()")
        for mod in ("", "", "Shift", "Shift", "Shift"):
            p.tus("ArrowLeft", mod)
        self.assertRegex(p.js(self.AD), r" · 3 seans, BIST 100")
        p.tus("Escape")
        self.assertEqual(p.js(self.AD), ad)
        self.assertEqual(p.js("bt.ws.active.st.fn"), "DES")
        self.temiz(p)

    def test_olcunun_turu(self):
        """Faizde yüzde değil puan; birden çok seride her birinin kendi değişimi; sütunda toplam."""
        def olc(komut, bas):
            p = self.ac(komut)
            bul = f"[...document.querySelectorAll('.ch.zs svg')].findIndex(e => (e.getAttribute('aria-label') || '').startsWith({json.dumps(bas)}))"
            p.bekle(bul + " >= 0", 10, bas)                  # veri gelmiştir, çizim bir an sonra biter
            i = p.js(bul)
            x, y, w, h = self.cizim(p, i)
            p.surukle([x + w * 0.35, y + h * 0.4], [x + w * 0.7, y + h * 0.4])
            t = p.js("[...document.querySelectorAll('.ch.zs svg')][%d].getAttribute('aria-label')" % i)
            self.temiz(p)
            return t
        t = olc("MAC", "Enflasyon ve politika faizi")
        self.assertRegex(t, r" ay, .+ [+−]?[\d,]+ puan")
        self.assertNotIn("%", t)
        t = olc("COMP THYAO GARAN", "24 Ara 2025")
        self.assertRegex(t, r"\d+ seans, THYAO [+−]?%[\d,]+, GARAN [+−]?%[\d,]+")
        self.assertRegex(olc("YAB", "Haftalık net alım"), r"toplam ")

    def test_parmakla_olcme(self):
        """390 piksellik ekranda yatay sürükleme ölçer ve sayfayı kaydırmaz, dikey sürükleme sayfayı kaydırır ve ölçmez."""
        p = self.ac("THYAO DES", w=390, h=844)
        p.cmd("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        p.cmd("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1})
        p.bekle(HAZIR)
        ad, kay = p.js(self.AD), "document.querySelector('.pb').scrollTop"
        x, y, w, h = self.cizim(p)
        s0 = p.js(kay)
        self.parmak(p, [x + w * 0.5, y + h * 0.6], [x + w * 0.5, y + h * 0.6 - 150])
        self.assertGreater(p.js(kay), s0 + 60, "dikey sürükleme sayfayı kaydırmadı")
        self.assertEqual(p.js(self.AD), ad, "dikey sürükleme ölçtü")
        x, y, w, h = self.cizim(p)
        s0 = p.js(kay)
        self.parmak(p, [x + w * 0.25, y + h * 0.5], [x + w * 0.6, y + h * 0.5 + 6])
        self.assertIn(" → ", p.js(self.AD), "yatay sürükleme ölçmedi")
        self.assertLessEqual(abs(p.js(kay) - s0), 1, "ölçerken sayfa kaydı")          # yarım piksel yuvarlanır
        self.assertLessEqual(p.js("document.documentElement.scrollWidth"), 390)
        self.temiz(p)

    def test_donem_yuzdesi(self):
        """Başlıktaki yüzde görünen aralığındır; GP ile DES aynı sayıyı yazar, kaydırınca iki uç yazar."""
        p = self.ac("THYAO DES")
        yaz = "document.querySelector('.gdn').textContent"
        self.assertRegex(p.js(yaz), r"^1 yıl [+−]?%[\d,]+ · BIST 100 [+−]?%[\d,]+$")
        d = {}
        for ad, k in (("1Y", "1 yıl"), ("3A", "3 ay")):
            p.tikla("metin=" + ad)
            p.bekle(f"{yaz}.startsWith({json.dumps(k)})")
            d[ad] = p.js(yaz)
        self.assertNotEqual(d["1Y"].split(" · ")[0][5:], d["3A"].split(" · ")[0][4:])
        q = self.ac("THYAO GP")
        q.bekle("document.querySelector('.gpl .gdn')")
        for ad in d:
            q.tikla("metin=" + ad)
            q.bekle(f"{yaz} === {json.dumps(d[ad])}", 5, f"GP ile DES ayrı sayı yazıyor: {d[ad]}")
        k = q.js("(()=>{const r=document.querySelector('.pb canvas').getBoundingClientRect(); return [r.left, r.top, r.width, r.height];})()")
        q.surukle([k[0] + k[2] * 0.4, k[1] + k[3] * 0.4], [k[0] + k[2] * 0.6, k[1] + k[3] * 0.4])
        q.bekle(f"/→/.test({yaz})", 5, "kaydırınca dönemin iki ucu yazmalı")
        # Cetvel ölçer, grafiği kaydırmaz; Esc siler
        t, et = q.js(yaz), "document.querySelector('.pb [role=img]').getAttribute('aria-label')"
        q.tikla("[aria-label^='Ölç:']")
        q.surukle([k[0] + k[2] * 0.3, k[1] + k[3] * 0.4], [k[0] + k[2] * 0.5, k[1] + k[3] * 0.4])
        self.assertRegex(q.js(et), r"→ .+ · [+−]?%[\d,]+ · \d+ seans, .+ → .+ · BIST 100 ")
        self.assertEqual(q.js(yaz), t, "ölçerken grafik kaydı")
        q.js("document.querySelector('.pb').focus()")
        q.tus("Escape")
        self.assertNotIn("→", q.js(et))
        self.temiz(p)
        self.temiz(q)

    def test_olay_isaretleri(self):
        """İpucu ne olduğunu söyler, tıklayınca ekranı açılır; kapatılan tür öteki fiyat grafiğinde de kapalı kalır."""
        p = self.ac("THYAO DES")
        self.addCleanup(self.s.post, "do/olaytur", {"kapali": []})
        im = "[...document.querySelectorAll('.oi')]"
        p.tikla("metin=Tümü")
        p.bekle(im + ".length === 3")
        x, y = p.yer(".oi")
        p.fare("mouseMoved", x, y)
        p.bekle("/Temettü [\\d,]+ TL/.test(document.querySelector('#tip').textContent)", 5, "ipucu olayı yazmadı")
        p.tikla(".oi")
        p.bekle("bt.ws.active.st.fn === 'DVD' && " + HAZIR, 8, "işarete tıklayınca temettü ekranı açılmadı")
        p.tus("ArrowLeft", "Alt")
        p.bekle("bt.ws.active.st.fn === 'DES' && " + HAZIR)
        p.tikla("metin=Olaylar")
        p.tikla(".mn button")
        p.bekle(im + ".length === 0", 5, "tür kapanmadı")
        q = self.ac("THYAO GP")
        q.bekle("document.querySelector('.gpl .gdn')")
        q.tikla("metin=Tümü")
        self.assertEqual(q.js(im + ".length"), 0, "kapatılan tür GP'de açık")
        q.tikla("metin=Olaylar")
        q.tikla(".mn button")
        q.bekle(im + ".length > 0", 5, "tür açılmadı")
        self.temiz(p)
        self.temiz(q)

    def test_resim(self):
        """Resim 1200×675'in iki katıdır, programın yazı tipiyle çizilir; tutar içeren grafikte sayı yerine yüzde yazar."""
        dinle = """(() => { window.R = []; window.Y = []; const o = URL.createObjectURL; URL.createObjectURL = b => { R.push(b); return o.call(URL, b); };
            HTMLAnchorElement.prototype.click = function () { window.A = this.download; }; const f = CanvasRenderingContext2D.prototype.fillText;
            CanvasRenderingContext2D.prototype.fillText = function (t, ...a) { Y.push([t, this.font]); return f.call(this, t, ...a); }; })()"""
        def al(p):
            p.js("R.length = Y.length = 0")
            p.tikla("metin=Resim")
            p.tikla("metin=Resmi kaydet")
            p.bekle("R.length", 10, "resim hazırlanmadı")
            boy = p.js("createImageBitmap(R[0]).then(i => [R[0].type, i.width, i.height])")
            self.assertEqual(p.js("document.querySelectorAll('.rsm,.rsk').length"), 0, "ekran dışı kopya kaldı")
            self.assertEqual(p.js("Y.filter(y => !/Plex/.test(y[1])).length"), 0, "başka yazı tipi")
            return boy, " ".join(y[0] for y in p.js("Y"))
        p = self.ac("THYAO DES")
        p.js(dinle)
        boy, yazi = al(p)
        self.assertEqual(boy, ["image/png", 2400, 1350])
        for k in ("THYAO", "Kaynak: ", "24 Aralık 2026", "1 yıl", "BIST 100", p.js("bt.ad")):
            self.assertIn(k, yazi)
        self.assertRegex(p.js("A"), r"^thyao-[a-z-]+-\d{8}\.png$")
        self.temiz(p)
        self.komut(p, "THYAO GP")
        p.bekle("document.querySelector('.gpl .gdn')")
        boy, yazi = al(p)
        self.assertEqual(boy, ["image/png", 2400, 1350])
        self.assertIn("THYAO", yazi)
        self.temiz(p)
        self.komut(p, "PF")
        p.bekle("document.querySelector('.ch.zs svg')")
        boy, yazi = al(p)
        self.assertRegex(yazi, r"yatırılan para %100 .*Net yatırılan %100 ")
        self.assertNotRegex(yazi, r"\d\.\d{3}|\d (?:mn|mr|bin)\b", "resimde tutar yazıyor")
        self.temiz(p)

    def test_es_imlec(self):
        """Aynı satırdaki zaman grafiklerinde imleç birlikte gezer."""
        p = self.ac("BRD")
        i = p.js("(() => { const x = [...document.querySelectorAll('.ch.zs svg')]; return x.findIndex((e, n) => x[n + 1] && e.closest('.rw') && e.closest('.rw') === x[n + 1].closest('.rw')); })()")
        self.assertGreaterEqual(i, 0, "yan yana zaman grafiği yok")
        x, y, w, h = self.cizim(p, i)
        gor = "[...document.querySelectorAll('.ch.zs svg')][%d].querySelectorAll('g[visibility=visible]').length" % (i + 1)
        nokta = "[...[...document.querySelectorAll('.ch.zs svg')][%d].querySelectorAll('circle')].filter(e => getComputedStyle(e).visibility === 'visible').length" % i
        n = p.js(nokta)
        self.assertEqual(p.js(gor), 0)
        p.fare("mouseMoved", x + w * 0.5, y + h * 0.4)
        p.bekle(gor + " === 1", 5, "yandaki grafiğin imleci gelmedi")
        self.assertEqual(p.js(nokta), n + 1)
        p.fare("mouseMoved", 5, 5)
        p.bekle(gor + " === 0", 5, "yandaki grafiğin imleci kaldı")
        self.assertEqual(p.js(nokta), n, "imleç gidince noktası kaldı")
        self.temiz(p)

    # -- dünya borsaları --
    def test_borsa_ozeti(self):
        """MKT ALMANYA: harita kutusu şirketi, sektör satırı sektörü açar; geri tuşu borsaya döner."""
        p = self.ac("MKT ALMANYA")
        self.assertIn("Almanya: borsa özeti", p.js("document.querySelector('.ph').textContent"))
        kutu = "[...document.querySelectorAll('.tr div[role=button]')]"
        ad = p.bekle(f"{kutu}[0]?.querySelector('b')?.textContent", 5, "harita çizilmedi")
        self.assertEqual(p.js("(() => { const x = bt.ws.active.doc.blocks.flatMap(b => b.blocks || [b]).find(b => b.t === 'tree').items, t = x.reduce((a, q) => a + (q.w || 0), 0), k = new Set(" + kutu + ".map(e => e.getAttribute('aria-label').split(' · ')[0]));"
                              "return x.filter(q => q.w > t / 1000 && !k.has(q.l)).map(q => q.l); })()"), [], "haritada kutusu olmayan şirket var")
        p.tikla(".tr div[role=button]")
        p.bekle("bt.ws.active.st.fn === 'DES' && " + HAZIR, 8, "kutuya tıklayınca şirket açılmadı")
        self.assertEqual(p.js("[bt.ws.active.st.s, bt.ws.active.doc.error?.msg || ''].join()"), f"INT:{ad}.DE,")
        p.tus("ArrowLeft", "Alt")
        p.bekle("bt.ws.active.st.fn === 'MKT' && " + HAZIR)
        self.assertIn("Almanya", p.js("document.querySelector('.ph').textContent"))
        sektor = "[...document.querySelectorAll('.bk')].find(b => b.querySelector('h3')?.textContent.startsWith('Sektörler') && b.querySelector('tbody'))"
        s = p.js(f"(() => {{ const a = {sektor}.querySelector('tbody tr td'); a.scrollIntoView({{block: 'center'}}); return a.textContent; }})()")
        p.tikla(p.js(f"(() => {{ const r = {sektor}.querySelector('tbody tr td').getBoundingClientRect(); return [r.left + 20, r.top + r.height / 2]; }})()"))
        p.bekle(f"bt.ws.active.doc.controls.find(c => c.id === 'sec').value === {json.dumps(s)} && {HAZIR}", 8, "sektör satırı süzmedi")
        self.temiz(p)

    def test_seans_cizelgesi(self):
        p = self.ac("BORS")
        p.bekle("document.querySelectorAll('.sea .ser').length === bt.ws.active.doc.blocks.find(b => b.mod === 'seans').data.rows.length", 8, "çizelgede eksik borsa var")
        dar = "[...document.querySelectorAll('.sea .ser')].filter(e => ![...e.querySelectorAll('u')].length || [...e.querySelectorAll('u')].some(u => u.getBoundingClientRect().width < 1)).map(e => e.textContent)"
        self.assertEqual(p.js(dar), [], "seansı çizilmeyen borsa var")
        jp = "[...document.querySelectorAll('.sea .ser')].find(e => e.textContent.includes('Japonya'))"
        self.assertEqual(p.js(f"{jp}.querySelectorAll('u').length"), 2, "Tokyo'nun öğle arası görünmeli")
        p.js(f"{jp}.scrollIntoView({{block: 'center'}})")
        p.tikla(p.js(f"(() => {{ const r = {jp}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()"))
        p.bekle("bt.ws.active.st.fn === 'MKT' && " + HAZIR, 8, "satıra tıklayınca borsa açılmadı")
        self.assertIn("Japonya: borsa özeti", p.js("document.querySelector('.ph').textContent"))
        self.temiz(p)

    def test_borsa_kutusu(self):
        """MOST: borsa değişince tablo değişir, öteki seçenek yerinde kalır, yenilenen sayfa aynı borsayla açılır; bir başka ülkenin adı komuttan da yazılır."""
        p = self.ac("MOST")
        kod = "[...document.querySelectorAll('.pb tbody tr')].map(r => r.cells[0].textContent).filter(Boolean).slice(0, 8).join()"
        sec = lambda k, v: p.js(f"(() => {{ const e = [...document.querySelectorAll('.pc label')].find(l => l.textContent.trim().startsWith({json.dumps(k)})).querySelector('select'); e.value = [...e.options].find(o => o.textContent === {json.dumps(v)}).value; e.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")
        tr = p.js(kod)
        sec("Borsa", "Almanya")
        p.bekle(f"bt.ws.active.doc.controls.find(c => c.id === 'm').value === 'DE' && {HAZIR} && {kod} !== {json.dumps(tr)}", 8, "borsa değişince tablo değişmedi")
        de = p.js(kod)
        self.assertTrue(all(x.endswith(".DE") for x in de.split(",")), de)
        p.tikla("metin=1 hafta")
        p.bekle(f"bt.ws.active.doc.controls.find(c => c.id === 'p').value === 'w1' && {HAZIR}")
        self.assertEqual(p.js("bt.ws.active.doc.controls.find(c => c.id === 'm').value"), "DE", "dönem değişince borsa sıfırlandı")
        p.cmd("Page.reload")
        p.bekle(HAZIR, 15)
        self.assertEqual(p.js("['m', 'p'].map(k => bt.ws.active.doc.controls.find(c => c.id === k).value).join()"), "DE,w1")
        self.komut(p, "MOST GÜNEY KORE")
        self.assertRegex(p.js(kod), r"^\d{6}\.K[SQ]")
        self.temiz(p)

    # -- kullanıcının kaydettikleri: gerçekten yazılır, tıklanır, sonra sunucudan okunur --
    def doldur(self, p, dugme: str, alanlar: dict) -> None:
        """Düğmesi `dugme` olan formun kutularını adlarıyla doldurup gönderir."""
        for ad, v in alanlar.items():
            k = p.js(f"""(() => {{
                const f = [...document.querySelectorAll('form.fm')].find(f => [...f.querySelectorAll('button')].some(b => b.textContent.trim() === {json.dumps(dugme)}));
                const l = [...f.querySelectorAll('label')].find(l => l.textContent.trim().startsWith({json.dumps(ad)})), e = l.querySelector('input,select,textarea');
                if (e.tagName === 'SELECT') {{ e.value = [...e.options].find(o => o.textContent === {json.dumps(v)}).value; e.dispatchEvent(new Event('change', {{bubbles: true}})); return 0; }}
                e.focus(); e.select?.(); return 1; }})()""")
            if k:
                p.cmd("Input.insertText", {"text": v})
        p.tikla("metin=" + dugme)

    def satir(self, p, metin: str, sure: float = 8) -> None:
        p.bekle(f"[...document.querySelectorAll('.pb tbody tr')].some(r => r.textContent.includes({json.dumps(metin)}))", sure, f"“{metin}” satırı gelmedi")

    def sil(self, p, metin: str, dugme: str = "Sil") -> None:
        """Satırdaki düğmeye basar; geri dönüşü olmayan işlem ikinci tıklamayı ister."""
        yer = f"""(() => {{ const r = [...document.querySelectorAll('.pb tbody tr')].find(r => r.textContent.includes({json.dumps(metin)})), b = [...r.querySelectorAll('button')].find(b => b.textContent.trim() === {json.dumps(dugme)});
                 b.scrollIntoView({{block: 'nearest'}}); const q = b.getBoundingClientRect(); return [q.left + q.width / 2, q.top + q.height / 2]; }})()"""
        x = p.js(yer)
        p.tikla(x)
        self.assertTrue(p.js(f"[...document.querySelectorAll('.pb tbody tr')].some(r => r.textContent.includes({json.dumps(metin)}))"), "tek tıklamayla silinmemeli")
        p.tikla(x)
        p.bekle(f"![...document.querySelectorAll('.pb tbody tr')].some(r => r.textContent.includes({json.dumps(metin)}))", 8, f"“{metin}” silinmedi")

    def test_alarm_kurulur_silinir(self):
        p = self.ac("ALRT")
        self.doldur(p, "Alarm kur", {"Sembol": "THYAO", "Fiyat": "1.234,5", "Not": "deneme alarmı"})
        self.satir(p, "deneme alarmı")
        self.assertIn("1.234,50", p.js("document.querySelector('.pb').innerText"))
        self.sil(p, "deneme alarmı")
        self.temiz(p)

    def test_fiyat_onerisi_yazilana_karismaz(self):
        """Sembolün son fiyatı kutuya imleç oradayken de gelebilir. Yazılan sayı önerinin yanına eklenirse alarm yanlış fiyata kurulur."""
        p = self.ac("ALRT")
        p.js("(() => { const f = window.fetch; window.fetch = (u, o) => String(u).includes('tx_info') ? new Promise(r => setTimeout(r, 700)).then(() => f(u, o)) : f(u, o); return 1; })()")
        kutu = "[...document.querySelectorAll('form.fm')].find(f => f.elements.sym).elements.value"
        p.yaz("THYAO", "form.fm [name=sym]")
        p.js(kutu + ".focus()")
        p.bekle(kutu + ".value", 8, "son fiyat önerilmedi")
        p.yaz("1.234,5")
        self.assertEqual(p.js(kutu + ".value"), "1.234,5")
        p.js(f"(() => {{ const e = {kutu}; e.value = ''; e.focus(); return 1; }})()")
        p.yaz("7")                                           # öneri gelmeden yazılmaya başlandı
        p.js("(() => { const e = [...document.querySelectorAll('form.fm')].find(f => f.elements.sym).elements.sym; e.dispatchEvent(new Event('change', {bubbles: true})); return 1; })()")
        time.sleep(1.5)
        self.assertEqual(p.js(kutu + ".value"), "7")
        self.temiz(p)

    def test_islem_eklenir_silinir(self):
        p = self.ac("ISL")
        say = "fetch('/api/fn/ISL').then(r => r.json()).then(d => d.blocks.find(b => b.title === 'İşlemler').rows.length)"
        n = p.js(say)
        px = p.js("fetch('/api/fn/DES?s=BIMAS').then(r => r.json()).then(d => JSON.stringify(d).match(/Önceki kapanış[^}]*?\"v\": ?([0-9.]+)/)?.[1])")
        self.assertTrue(px)
        alan = {"Sembol": "BIMAS", "Adet": "7", "Not": "denemelik"}
        p.yut.append("status of 400")                        # reddedilen kayıt tarayıcı günlüğüne düşer
        self.doldur(p, "Ekle", dict(alan, Fiyat="0,01"))
        p.bekle("document.querySelector('.fe:not([hidden])')?.textContent.length > 20", 5, "o günkü fiyattan çok uzak işlem için uyarı gelmedi")
        self.assertEqual(p.js(say), n, "uyarılı işlem onaysız yazılmamalı")
        self.assertEqual(p.js("document.querySelector('form.fm').elements.qty.value"), "7", "uyarı gelince yazılanlar silinmemeli")
        self.doldur(p, "Ekle", {"Fiyat": px.replace(".", ",")})
        self.satir(p, "denemelik")
        self.assertEqual(p.js(say), n + 1)
        self.sil(p, "denemelik")
        self.assertEqual(p.js(say), n)
        self.temiz(p)

    def test_ekstre_onizlemesi(self):
        """Yapıştırılan tablo önce gösterilir; asıl düğme kaydetmektir, vazgeçmek ikincil durur ve önizlemeyi siler."""
        p = self.ac("ISL v=c")
        dug = "[...document.querySelectorAll('form.fm button')].filter(b => /kaydet|Vazgeç/i.test(b.textContent)).map(b => [b.textContent.trim(), b.classList.contains('go')])"
        self.assertEqual(p.js(dug), [])
        self.doldur(p, "Önizle", {"Tablo": "Tarih;İşlem;Sembol;Adet;Fiyat;Komisyon\n10.12.2026;Alış;BIMAS;1;yüz;1\n10.12.2026;Bedelsiz;BIMAS;1;;"})
        p.bekle(dug + ".length === 2", 8, "önizleme gelmedi")
        p.bekle(HAZIR)
        self.assertEqual([x[1] for x in p.js(dug)], [True, False], p.js(dug))
        p.tikla("metin=Vazgeç")
        p.bekle(dug + ".length === 0", 8, "önizleme silinmedi")
        self.temiz(p)

    def test_not_yazilir(self):
        p = self.ac("NOT")
        d = next(b["submit"] for b in _bloklar(self.s.get("fn/NOT")["blocks"]) if b["t"] == "form" and b["action"] == "note_save")
        self.doldur(p, d, {"Başlık": "Tarayıcıdan not", "Not": "<b>etiket</b> metin kalır"})
        p.bekle("document.querySelector('.pb').innerText.includes('Tarayıcıdan not')", 8, "not görünmedi")
        self.assertEqual(p.js("[...document.querySelectorAll('.pb b')].filter(b => b.textContent === 'etiket').length"), 0, "notun içindeki HTML işlenmemeli")
        self.temiz(p)

    def test_not_oteki_pencerede_de_gorunur(self):
        a, b = self.ac("NOT"), self.ac("NOT")
        d = next(x["submit"] for x in _bloklar(self.s.get("fn/NOT")["blocks"]) if x["t"] == "form" and x["action"] == "note_save")
        self.doldur(b, d, {"Başlık": "İki pencere", "Not": "ötekinde de görünür"})
        a.bekle("document.querySelector('.pb').innerText.includes('İki pencere')", 6, "açık duran pencere yeni notu göstermedi")
        self.temiz(a)

    def test_izleme_listesi(self):
        p = self.ac("MON")
        self.doldur(p, "Aç", {"Yeni listenin adı": "Deneme listesi", "Semboller": "GARAN AKBNK"})
        p.bekle("document.querySelector('.pb').innerText.includes('Garanti') && [...document.querySelectorAll('.pc button')].some(b => b.textContent === 'Deneme listesi')", 8, "liste açılmadı")
        self.doldur(p, "Ekle", {"Sembol ekle": "THYAO"})
        self.satir(p, "THYAO")
        self.temiz(p)

    def test_tarama_saklanir(self):
        p = self.ac("EQS fk<50")
        p.yaz("Ucuzlar", "[aria-label='Tarama adı']")
        p.tikla("metin=Taramayı kaydet")
        p.bekle("bt.ws.active.doc.blocks.some(b => JSON.stringify(b.data?.saved || '').includes('Ucuzlar'))", 6, "tarama saklanmadı")
        self.komut(p, "EQS roe>5")
        p.tikla("metin=Taramalar ▾")
        p.tikla("metin=Ucuzlar")
        p.bekle("bt.ws.active.doc?.blocks.some(b => b.data?.q === 'fk<50')", 6, "kayıtlı tarama açılmadı")
        p.tikla("metin=Sil…")
        p.tikla("metin=Ucuzlar")
        p.bekle("!bt.ws.active.doc.blocks.some(b => JSON.stringify(b.data?.saved || '').includes('Ucuzlar'))", 6, "tarama silinmedi")
        self.temiz(p)

    def test_tema(self):
        p = self.ac("AYAR")
        zemin = "getComputedStyle(document.body).backgroundColor"
        ilk = p.js(zemin)
        sec = "[...document.querySelectorAll('select')].find(s => [...s.options].some(o => /açık/i.test(o.textContent)))"
        p.bekle(f"!!{sec}", 10, "tema seçeneği çizilmedi")
        p.js(sec + ".focus()")
        self.assertTrue(p.js("""(() => { const s = document.activeElement, o = [...s.options].find(o => /açık/i.test(o.textContent)); s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); return true; })()"""))
        if p.js("[...document.querySelectorAll('form.fm button')].some(b => b.textContent.trim() === 'Kaydet')"):
            p.tikla("metin=Kaydet")
        p.bekle(f"{zemin} !== {json.dumps(ilk)}", 6, "tema değişmedi")
        p.cmd("Page.reload")
        p.bekle(HAZIR, 15)
        self.assertNotEqual(p.js(zemin), ilk, "tema yenilenince unutuldu")
        self.temiz(p)

    # -- kişiselleştirme --
    def ayarsiz(self):
        """Her deneme varsayılan ayarlarla başlar ve öyle bırakır."""
        self.s.post("do/ayar_sifirla", {})
        self.addCleanup(self.s.post, "do/ayar_sifirla", {})

    def yenile(self, p):
        p.cmd("Page.reload")
        p.bekle(HAZIR, 15, "yenilenince açılmadı")

    def ayar(self, k: str):
        return self.s.get("ayar")[k]

    def test_favori(self):
        self.ayarsiz()
        p = self.ac("THYAO GP")
        serit = "[...document.querySelectorAll('#fav .fv')].map(x => x.textContent).join()"
        ust = "document.querySelector('#ws').getBoundingClientRect().top"
        bos = p.js(ust)
        self.assertFalse(p.js("!!document.querySelector('#fav')"), "favori yokken şerit yer kaplıyor")
        self.secenek(p, "Favorilere ekle")
        p.bekle(f"{serit} === 'THYAO GP'")
        self.assertGreater(p.js(ust), bos + 15)
        self.assertGreaterEqual(p.js("bt.fav.index(bt.ws.active)"), 0)
        # aynı ekranın başka seçimi ayrı favoridir, adını seçimden alır; ilk seçime dönünce ilk favori sayılır
        self.komut(p, "MOST")
        self.secenek(p, "Favorilere ekle")
        p.bekle(f"{serit} === 'THYAO GP,MOST'")
        p.tikla("metin=1 hafta")
        p.bekle(HAZIR + " && bt.fav.index(bt.ws.active) < 0", 8, "başka seçim aynı favori sayıldı")
        self.secenek(p, "Favorilere ekle")
        p.bekle(f"{serit} === 'THYAO GP,MOST,MOST 1 hafta'")
        p.tikla("metin=Gün")
        p.bekle(HAZIR + " && bt.fav.index(bt.ws.active) >= 0", 8, "varsayılan seçim ayrı favori sayıldı")
        p.tikla("#fav .fv:nth-of-type(3)")
        p.bekle(HAZIR + " && document.querySelector('.pc .seg [aria-pressed=true][name=p]').textContent === '1 hafta'", 8, "favori seçimiyle açılmadı")
        # verisi inmemiş ekran da eklenir, aynı yıldızla çıkar
        self.komut(p, "MOST ALMANYA")
        self.secenek(p, "Favorilere ekle")
        p.bekle(f"{serit} === 'THYAO GP,MOST,MOST 1 hafta,MOST ALMANYA'")
        self.secenek(p, "Favorilerden çıkar")
        p.bekle(f"{serit} === 'THYAO GP,MOST,MOST 1 hafta'")
        # klavye: oklarla gez, Shift ile taşı, Enter ile aç, Delete ile çıkar, Ctrl+Z ile geri al
        p.js("document.querySelector('#fav .fv').focus()")
        p.tus("ArrowRight", "Shift")
        p.bekle(f"{serit} === 'MOST,THYAO GP,MOST 1 hafta' && document.activeElement.textContent === 'THYAO GP'", 5, "Shift+→ taşımadı")
        p.tus("Enter")
        p.bekle("bt.ws.active.st.fn === 'GP' && " + HAZIR)
        p.js("document.querySelectorAll('#fav .fv')[2].focus()")
        p.tus("Delete")
        p.bekle(f"{serit} === 'MOST,THYAO GP' && document.activeElement.textContent === 'THYAO GP'", 5, "Delete çıkarmadı ya da odak yitti")
        p.tus("z", "Ctrl")
        p.bekle(f"{serit} === 'MOST,THYAO GP,MOST 1 hafta'", 5, "Ctrl+Z geri almadı")
        # fareyle: ilk öğe sona sürüklenir, bırakınca ekran açılmaz
        a, b = p.yer("#fav .fv"), p.yer("#fav .fv:nth-of-type(3)")
        p.surukle(a, [b[0] + 30, b[1]])
        p.bekle(f"{serit} === 'THYAO GP,MOST 1 hafta,MOST'", 5, "sürükleme sıralamadı")
        self.assertEqual(p.js("bt.ws.active.st.fn"), "GP")
        time.sleep(0.3)
        self.yenile(p)
        self.assertEqual(p.js(serit), "THYAO GP,MOST 1 hafta,MOST")
        # ad verilir; hepsi çıkınca şerit de gider
        self.komut(p, "AYAR favoriler")
        p.yaz("Haftalık", "[data-k^='favs:MOST|{\"'][data-k$=':ad']")
        p.tus("Tab")
        p.bekle(f"{serit} === 'THYAO GP,Haftalık,MOST' && /:ac$/.test(document.activeElement.dataset.k)", 5, "ad değişmedi ya da Tab sonraki düğmeye geçmedi")
        for _ in range(3):
            p.tikla("[data-k^='favs:'][data-k$=':cikar']")
            time.sleep(0.2)
        p.bekle(f"!document.querySelector('#fav') && {ust} === {bos}", 5, "boş şerit kaldı")
        self.assertEqual(self.ayar("favs"), [])
        self.temiz(p)

    def test_sutun_secimi(self):
        self.ayarsiz()
        p = self.ac("MOST")
        bas = "[...document.querySelector('.bk .tb thead').querySelectorAll('th')].map(x => x.textContent).join()"
        ilk = p.js(bas).split(",")
        self.assertGreaterEqual(len(ilk), 5)
        # yalnız klavye: düğme, ikinci sütunu gizle, üçüncüyü aşağı taşı, Esc
        p.js("document.querySelector('.bk .stb').focus()")
        p.tus("Enter")
        p.bekle("document.activeElement.matches('.stp .str input')", 5, "pencere klavyeyle açılmadı")
        self.assertTrue(p.js("document.querySelector('.stp .stk input').disabled"), "ilk sütun gizlenebiliyor")
        p.tus(" ")
        p.bekle(f"{bas} === {json.dumps(','.join(ilk[:1] + ilk[2:]))}", 5, "sütun gizlenmedi")
        p.tus("ArrowDown")
        p.tus("ArrowDown", "Alt")
        beklenen = ilk[:1] + [ilk[3], ilk[2]] + ilk[4:]
        p.bekle(f"{bas} === {json.dumps(','.join(beklenen))}", 5, "sıra değişmedi")
        p.tus("Escape")
        p.bekle("!document.querySelector('.stp') && document.activeElement.matches('.stb')", 5, "odak düğmeye dönmedi")
        self.assertIn("1 gizli", p.js("document.querySelector('.stb').textContent"))
        self.yenile(p)
        self.assertEqual(p.js(bas).split(","), beklenen, "seçim yenilenince unutuldu")
        self.assertEqual(p.js("document.querySelectorAll('.bk .tb thead')[1].querySelectorAll('th').length"), len(ilk), "öteki tablo da değişti")
        # ekranın başka seçimi aynı tablodur; gizli sütun varken CSV hangisini vereceğini sorar
        p.tikla("metin=BIST 100")
        p.bekle(HAZIR)
        self.assertEqual(p.js(bas).split(","), beklenen)
        p.yut.append("blob:x")
        p.js("window.__csv = ''; URL.createObjectURL = b => { b.text().then(t => window.__csv = t.split('\\n')[0]); return 'blob:x'; }")
        for ad, n in ((f"Görünen {len(beklenen)} sütun", len(beklenen)), (f"Bütün {len(ilk)} sütun", len(ilk))):
            p.js("window.__csv = ''; [...document.querySelectorAll('.bk h3 button')].find(b => b.textContent === 'CSV').click()")
            p.js(f"[...document.querySelectorAll('[role=menuitem]')].find(b => b.textContent.includes({json.dumps(ad)})).click()")
            self.assertEqual(len(p.bekle("window.__csv", 3, "CSV üretilmedi").split(";")), n)
        p.tikla(".bk .stb")
        p.tikla("metin=Varsayılana dön")
        p.bekle(f"{bas} === {json.dumps(','.join(ilk))}", 5, "varsayılana dönmedi")
        p.bekle("Object.keys(bt.settings.cols).length === 0")
        # üst başlıklı tabloda satır sütunun kendi adıyla başlar; geri dönünce pencere öteki ekranın üstünde kalmaz
        self.komut(p, "FON")
        p.js("[...document.querySelectorAll('.bk')].find(b => b.querySelector('.hg')).querySelector('.stb').click()")
        p.bekle("document.querySelector('.stp')")
        self.assertIn(["1 hafta", "Net para girişi, TL"], p.js("[...document.querySelectorAll('.stp .str label span')].map(s => [s.firstChild.textContent, s.querySelector('i')?.textContent || ''])"))
        p.js("history.back()")
        p.bekle("bt.ws.active.st.fn === 'MOST' && !document.querySelector('.stp')", 5, "sütun penceresi açık kaldı")
        self.temiz(p)

    def test_sutun_secimi_yeni_sutunla_bozulmaz(self):
        """Ekran sonradan sütun ekler, çıkarır ya da başlığına başka sembol yazarsa kullanıcının seçimi durur."""
        p = self.ac("HELP")
        sec = lambda cols, c: p.js("import('/js/ui/sutun.js').then(m => { const q = m.choose(%s.map(id => ({ id, label: id.startsWith('_') ? '' : id })), %s); return [q.cols.map(x => x.id).join(), q.hidden]; })" % (json.dumps(cols), json.dumps(c)))
        self.assertEqual(sec(["ad", "a", "b", "c", "_sil"], None), ["ad,a,b,c,_sil", 0])
        self.assertEqual(sec(["ad", "a", "b", "c", "_sil"], {"h": ["b"], "o": ["c", "b", "a"]}), ["ad,c,a,_sil", 1])
        self.assertEqual(sec(["ad", "a", "yeni", "b", "c"], {"h": ["b"], "o": ["c", "b", "a"]}), ["ad,c,a,yeni", 1])          # yeni sütun görünür, önündekinin yanına girer
        self.assertEqual(sec(["ad", "yeni", "a", "b"], {"h": [], "o": ["b", "a"]}), ["ad,yeni,b,a", 0])
        self.assertEqual(sec(["ad", "a", "c"], {"h": ["b", "yok"], "o": ["c", "b", "a"]}), ["ad,c,a", 0])                        # kalkan sütun sayılmaz
        self.assertEqual(sec(["ad", "a"], {"h": ["ad", "a"], "o": []}), ["ad", 1])                                                 # ilk sütun gizlenemez
        ad = lambda b, d: p.js("import('/js/ui/sutun.js').then(m => m.key(%s, %s))" % (json.dumps(b), json.dumps(d)))
        thy, gar = {"fn": "PV", "sym": {"code": "THYAO", "name": "Türk Hava Yolları", "sector": "Ulaştırma"}}, {"fn": "PV", "sym": {"code": "GARAN", "name": "Garanti Bankası", "sector": "Bankacılık"}}
        self.assertEqual(ad({"title": "THYAO: geçmiş dönemler"}, thy), ad({"title": "GARAN: geçmiş dönemler"}, gar))
        self.assertNotEqual(ad({"title": "THYAO: geçmiş dönemler"}, thy), ad({"title": "THYAO: kendi en kötü dönemleri"}, thy))
        self.assertEqual(ad({"title": "Portföy, 25 Ara 2026"}, {"fn": "PORT"}), ad({"title": "Portföy, 3 Oca 2027"}, {"fn": "PORT"}))
        self.assertEqual(ad({"title": "Ulaştırma: 11 şirkette 4."}, thy), ad({"title": "Bankacılık: 9 şirkette 2."}, gar))
        self.temiz(p)

    def test_gorunum_hemen_uygulanir_ve_kalir(self):
        self.ayarsiz()
        p = self.ac("AYAR")
        renk = "(k => getComputedStyle(document.documentElement).getPropertyValue(k).trim())"
        ilk = p.js(f"[{renk}('--accent'), {renk}('--up'), {renk}('--row')]")
        p.tikla("[data-k='accent:mor']")
        p.bekle(f"{renk}('--accent') === '#bca4ff'", 5, "vurgu rengi uygulanmadı")
        p.js("(() => { const s = document.querySelector('[data-k=colors]'); s.focus(); s.value = 'mavi-turuncu'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        p.bekle(f"{renk}('--up') !== {json.dumps(ilk[1])} && document.activeElement.dataset.k === 'colors'", 5, "artış rengi değişmedi ya da odak yitti")
        p.tikla("[data-k='density:siki']")
        p.bekle(f"{renk}('--row') === '1.34'", 5, "sıklık değişmedi")
        sonra = p.js(f"[{renk}('--accent'), {renk}('--up'), {renk}('--row')]")
        p.bekle("document.querySelector('.ayd')?.textContent === 'Kaydedildi'")
        self.yenile(p)
        self.assertEqual(p.js(f"[{renk}('--accent'), {renk}('--up'), {renk}('--row')]"), sonra, "yenilenince unutuldu")
        with urllib.request.urlopen(self.s.url) as r:                 # sayfa daha betik çalışmadan seçili görünümde gelir
            self.assertIn('data-yon="mavi-turuncu" data-sik="siki" style="--fs:13px;--accent:#bca4ff"', r.read().decode())
        # okunmayan renk seçilebilir ama uyarılır; önerilen ton okunur
        p.js("(() => { const i = document.querySelector('[data-k=\"accent:own\"]'); i.value = '#223344'; i.dispatchEvent(new Event('change', {bubbles: true})); })()")
        p.bekle("/kontrast veriyor/.test(document.querySelector('.ay .warn')?.textContent)", 5, "kontrast uyarısı yok")
        p.tikla("[data-k='accent:okunur']")
        p.bekle("!document.querySelector('.ay .warn') && bt.settings.accent[0] === '#'")
        self.assertGreaterEqual(p.js("import('/js/ui/tercih.js').then(m => m.worst(bt.settings.accent))"), 4.5)
        p.bekle(f"bt.settings.accent === {json.dumps(self.ayar('accent'))}")
        # bölüm varsayılana döner, dönüş geri alınabilir
        p.tikla("[data-k=varsayilan]")
        p.bekle(f"JSON.stringify([{renk}('--accent'), {renk}('--up'), {renk}('--row')]) === {json.dumps(json.dumps(ilk, separators=(',', ':')))}", 5, "varsayılana dönmedi")
        p.tikla("[data-k=geri]")
        p.bekle(f"{renk}('--row') === '1.34' && {renk}('--up') === {json.dumps(sonra[1])}", 5, "geri alınmadı")
        self.temiz(p)

    def test_basarken_gelen_veri_tiklamayi_yutmaz(self):
        """Düğme basılıyken yeni veri gelirse çizim, düğme bırakılana kadar bekler."""
        self.ayarsiz()
        p = self.ac("AYAR")
        geldi = lambda f: p.bekle(f"performance.getEntriesByType('resource').some(x => x.name.includes('fn/{f}'))", 8, "ekran yenilenmedi") and time.sleep(0.15)
        x, y = p.yer("[data-k='density:siki']")
        p.js("document.querySelector('[data-k=colors]').focus()")          # basınca odağı kaçan kutu da olsun
        p.js("performance.clearResourceTimings()")
        p.fare("mouseMoved", x, y)
        p.fare("mousePressed", x, y)
        self.s.post("do/settings", {"gp_range": "3A"})                    # öteki pencerede değişen ayar
        geldi("AYAR")
        p.fare("mouseReleased", x, y)
        p.bekle("bt.settings.density === 'siki' && bt.settings.gp_range === '3A'", 5, "AYAR'da tıklama yitti")
        self.komut(p, "MOST")
        x, y = p.yer("metin=1 ay")
        p.js("performance.clearResourceTimings()")
        p.fare("mouseMoved", x, y)
        p.fare("mousePressed", x, y)
        p.js("(bt.ws.active.load({auto: true}), 0)")
        geldi("MOST")
        p.fare("mouseReleased", x, y)
        p.bekle("bt.ws.active.st.p.p === 'm1'", 5, "ekran denetiminde tıklama yitti")
        self.temiz(p)

    def test_iki_pencere_ayni_ayari_gosterir(self):
        self.ayarsiz()
        a, b = self.ac("AYAR"), self.ac("TOP")
        a.tikla("[data-k='accent:pembe']")
        b.bekle("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() === '#ff93c9'", 6, "öteki pencere değişmedi")
        self.temiz(a)
        self.temiz(b)

    def test_ayar_disa_aktar_ice_al(self):
        self.ayarsiz()
        self.s.post("do/settings", {"accent": "camgobegi", "density": "rahat", "favs": [{"c": "BORS", "n": "Dünya"}], "keys": [{"n": "sabah", "c": ["TOP", "MON"]}], "top_hide": ["kap"]})
        p = self.ac("AYAR taşıma ve erişim")
        p.yut.append("blob:x")
        p.js("window.__f = ''; URL.createObjectURL = b => { b.text().then(t => window.__f = t); return 'blob:x'; }")
        p.tikla("metin=Dosyaya aktar")
        dosya = p.bekle("window.__f", 5, "dosya inmedi")
        self.assertEqual(json.loads(dosya)["set"]["favs"][0]["n"], "Dünya")
        p.tikla("metin=Hepsini sıfırla…")
        p.bekle("document.querySelector('dialog.sor[open]')")
        p.tus("Escape")
        p.bekle("!document.querySelector('dialog.sor')")
        self.assertEqual(self.ayar("accent"), "camgobegi", "vazgeçince de sıfırlandı")
        p.tikla("metin=Hepsini sıfırla…")
        p.tikla("dialog.sor .go")
        p.bekle("!document.querySelector('#fav') && bt.settings.accent === ''", 5, "sıfırlanmadı")
        al = "(t => { const d = new DataTransfer(), i = document.querySelector('.ay input[type=file]'); d.items.add(new File([t], 'a.json')); i.files = d.files; i.dispatchEvent(new Event('change', {bubbles: true})); })"
        p.js(f"{al}('bu ayar dosyası değil')")
        p.bekle("/okunamadı/.test(document.querySelector('#toasts').textContent)", 5, "bozuk dosya için ileti yok")
        p.js(f"{al}({json.dumps(dosya)})")
        p.bekle("document.querySelector('#fav .fv')?.textContent === 'Dünya' && bt.settings.accent === 'camgobegi' && document.documentElement.dataset.sik === 'rahat'", 5, "dosyadan gelmedi")
        self.assertEqual((self.ayar("top_hide"), self.ayar("keys")[0]["n"]), (["kap"], "sabah"))
        self.temiz(p)

    def test_kisayol_ve_duzen(self):
        self.ayarsiz()
        p = self.ac("AYAR kısayollar")
        sekme = "bt.ws.tab.n + ':' + bt.ws.visible().map(x => x.st.fn).join()"
        p.yut.append("400 (Bad Request)")                          # sunucu çakışan adı geri çevirir
        p.yaz("most", "[data-k='yeni:ad']")
        p.yaz("TOP; GUN; MON; PORT", "[data-k='yeni:komut']")
        p.tikla("[data-k='yeni:ekle']")
        self.assertIn("MOST", p.bekle("document.querySelector('.ay .fe')?.textContent", 5, "çakışma söylenmedi"))
        self.assertEqual(p.js("document.querySelector('[data-k=\"yeni:komut\"]').value"), "TOP; GUN; MON; PORT", "hata olunca yazılan silindi")
        p.yaz("sabah", "[data-k='yeni:ad']")
        p.js("document.querySelector('[data-k=\"yeni:tus\"]').value = 'alt+g'")
        p.tikla("[data-k='yeni:ekle']")
        p.bekle("document.querySelector('[data-k=\"keys:0:ad\"]')?.value === 'sabah'", 5, "kısayol eklenmedi")
        self.komut(p, "sabah")
        self.assertEqual(p.js(sekme), "sabah:TOP,GUN,MON,PORT")
        n = p.js("bt.ws.tabs.length")
        p.tus("1", "Alt")
        p.bekle("bt.ws.cur === 0 && " + HAZIR)
        p.tus("g", "Alt")
        p.bekle(f"{sekme} === 'sabah:TOP,GUN,MON,PORT' && {HAZIR}", 8, "Alt+G açmadı")
        self.assertEqual(p.js("bt.ws.tabs.length"), n, "aynı kısayol ikinci sekme açtı")
        # düzen: alt çubuktan sakla, sonra komutla aç
        self.komut(p, "THYAO GP")
        p.tikla(".dzb")
        p.tikla("metin=Bu sekmeyi düzen olarak sakla…")
        p.bekle("document.activeElement.matches('dialog.sor input')")
        p.yaz("Benim")
        p.tus("Enter")
        p.bekle("bt.settings.layouts.some(x => x.n === 'Benim') && bt.ws.tab.n === 'Benim'", 5, "düzen saklanmadı")
        p.tikla("[aria-label='Sekmeyi kapat']")
        p.bekle("bt.ws.tab.n !== 'Benim'")
        self.komut(p, "düzen benim")
        self.assertEqual(p.js(sekme), "Benim:GP,GUN,MON,PORT")
        # açılışta seçili düzen gelir; sayfa yenilenince eldeki düzen durur
        self.s.post("do/settings", {"start": "duzen", "start_layout": "Dünya"})
        time.sleep(0.8)
        q = self.ac()
        q.bekle("bt.ws.tab.n === 'Dünya' && bt.ws.visible().map(x => x.st.fn).join() === 'WEI,BORS,FX,EMT'", 8, "açılış düzeni gelmedi")
        self.komut(q, "GARAN DES")
        time.sleep(0.8)
        self.yenile(q)
        self.assertEqual(q.js("bt.ws.visible()[0].st.fn"), "DES", "yenileyince açılış düzeni eldekini sildi")
        # örnek düzenin adı var olan sekmeninkiyle aynı: kullanıcının sekmesine dokunulmaz, ikinci kez açılan düzen kendi sekmesine döner
        self.assertEqual(q.js("bt.ws.tabs.filter(t => t.n === 'Portföy').length"), 1)
        for _ in range(2):
            self.komut(q, "düzen portföy")
            self.assertEqual(q.js(sekme), "Portföy:PORT,MON,ALRT")
            self.assertEqual(q.js("bt.ws.tabs.map((t, i) => t.n === 'Portföy' ? (t.d || '-') + bt.ws.tree(i).c?.length : '').filter(Boolean).join()"), "-undefined,Portföy2", "kullanıcının sekmesi ezildi ya da ikinci sekme açıldı")
            q.tikla("[aria-label='Paneli kapat']")
        q.bekle("bt.duzen.changed('Portföy')", 5, "değişen düzen fark edilmedi")
        self.temiz(p)
        self.temiz(q)

    def test_acilis_ekranlari_ve_top(self):
        self.ayarsiz()
        p = self.ac("AYAR ana ekran")
        kutu = "[...document.querySelectorAll('.tl .k, .tl > * > :first-child')].map(x => x.textContent)"
        p.tikla("[data-k='start:ekran']")
        p.yaz("THYAO GP", "[data-k='start_cmds:yeni']")
        p.tus("Enter")
        p.bekle("bt.settings.start_cmds.join() === 'TOP,EQ:THYAO GP'", 5, "ekran eklenmedi")
        p.bekle("document.activeElement.dataset.k === 'start_cmds:yeni' && !document.activeElement.value", 5, "eklenince kutu boşalmadı ya da odak yitti")
        # yazılan komut açık haliyle görünür; anlaşılmayan komut nedenini yazar ve düzeltilsin diye kutuda durur
        p.yaz("garanti grafiği", "[data-k=home]")
        p.tus("Enter")
        p.bekle("document.querySelector('[data-k=home]').value === 'GARAN GP' && document.activeElement.dataset.k === 'home'", 5, "komut açık haliyle yazılmadı")
        p.yut.append("400 (Bad Request)")
        p.yaz("qwxzy", "[data-k=home]")
        p.tus("Enter")
        p.bekle("document.querySelector('.ay .fe') && document.querySelector('[data-k=home]').matches('[aria-invalid]') && document.querySelector('[data-k=home]').value === 'qwxzy'", 5, "hatalı komut kutudan silindi ya da neden yazılmadı")
        self.assertEqual(self.ayar("home"), "EQ:GARAN GP")
        p.tikla("[data-k='top_tiles:IDX:XU100:asagi']")
        p.bekle("bt.settings.top_tiles?.slice(0, 2).join() === 'IDX:XU030,IDX:XU100' && !document.querySelector('.ay .fe')", 5, "kutu sırası değişmedi")          # hata satırı kalkınca liste yukarı kayar
        p.tikla("[data-k='top_hide:harita']")
        p.bekle("bt.settings.top_hide.join() === 'harita'")
        time.sleep(0.3)
        q = self.ac()
        q.bekle("bt.ws.tab.n === 'Açılış' && bt.ws.visible().map(x => x.st.fn).join() === 'TOP,GP'", 8, "seçilen ekranlar açılmadı")
        q.bekle(HAZIR)
        self.assertEqual(q.js(kutu)[:2], ["BIST 30", "BIST 100"])
        self.assertFalse(q.js("[...document.querySelectorAll('.bk h3')].some(x => /haritası/.test(x.textContent))"), "gizlenen bölüm çizildi")
        self.temiz(p)
        self.temiz(q)

    def test_bozuk_ayar_acilisi_engellemez(self):
        """Elle kurcalanmış ya da başka sürümden kalmış kayıt: program açılır, bozuk olan varsayılana döner, sağlam olan durur."""
        import sqlite3
        self.ayarsiz()
        bozuk = {"theme": '"mor"', "accent": '{"a":1}', "font": '"kocaman"', "density": "7", "colors": "null", "start": '"duzen"', "start_layout": '"Yok"', "start_cmds": '[1, {}]', "ribbon": '"XU100"', "ribbon_speed": '"uçak"', "top_tiles": '[null, 5]', "top_hide": '{"a": [}',
                 "favs": '[{"c": "BORS"}, 5, {"x": 1}, null]', "keys": '{"n": "a"}', "layouts": '[{"n": "a", "t": {"k": "h", "c": []}}]', "cols": '[1, 2]', "pazar": '"ZZ"', "borsalar": "5", "gp_range": '"99Y"', "home": "[]"}
        yol = os.path.join(self.s.dir, "user.db")
        self.assertTrue(os.path.exists(yol))
        db = sqlite3.connect(yol, timeout=10)
        with db:
            db.executemany("INSERT OR REPLACE INTO kv(k,v,at) VALUES(?,?,0)", [("set." + k, v) for k, v in bozuk.items()] + [("ui.ws", '{"cur": "x", "tabs": [{"n": "A"}, {"n": "B", "root": {"st": {"fn": "BORS"}}}, 7]}')])
        db.close()
        p = self.ac()
        self.assertEqual(p.js("[bt.settings.theme, bt.settings.font, bt.settings.pazar, bt.settings.layouts.length]"), ["klasik", 13, "TR", 4])
        self.assertEqual(p.js("bt.ws.tabs.map(t => t.n).join()"), "B", "sağlam sekme durmalı")
        self.assertEqual(p.js("[...document.querySelectorAll('#fav .fv')].map(x => x.textContent).join()"), "BORS", "sağlam favori durmalı")
        for b in ("AYAR", "AYAR ana ekran", "AYAR düzenler", "THYAO GP", "TOP"):
            self.komut(p, b)
            self.assertFalse(p.js("!!document.querySelector('.pb > .er')"), b)
        self.temiz(p)

    def test_ayar_bolumleri_cizilir(self):
        self.ayarsiz()
        p = self.ac("AYAR")
        self.s.post("do/settings", {"favs": [{"c": "THYAO GP"}, {"c": "MOST ALMANYA", "n": "Almanya'da hareketliler"}], "keys": [{"n": "sabah", "k": "alt+g", "c": ["TOP", "GUN", "MON", "PORT"]}, {"n": "garanti", "c": ["GARAN DES"]}], "cols": {"MOST|yukselenler": {"h": ["name"], "o": [], "t": "Yükselenler"}}})
        for w in (1500, 390):
            p.boyut(w, 900)
            for b in ("görünüm", "ana ekran", "üst şerit", "borsalar", "veri kaynakları", "varsayılanlar", "favoriler", "kısayollar", "düzenler", "taşıma ve erişim"):
                self.komut(p, "AYAR " + b)
                time.sleep(0.12)
                self.assertEqual(p.js(BAK), [], f"{b} ({w} px)")
                # her denetimin bir adı ve klavyeyle erişilen bir yeri var
                adsiz = p.js("""[...document.querySelectorAll('.ay :is(button,input,select)')].filter(e => e.getClientRects().length && !(e.textContent.trim() || e.getAttribute('aria-label') || e.labels?.length || e.type === 'file')).map(e => e.outerHTML.slice(0, 120))""")
                self.assertEqual(adsiz, [], b)
        self.temiz(p)

    def test_bagla(self):
        """API ekranı: satırlar doğru yolla yazılı, sınama düğmesi istemcinin çalıştıracağı komutu gerçekten çalıştırır, kişisel kayıtlar yalnız onayla açılır"""
        p = self.ac("API")
        dugme = lambda ad: p.js(f"[...document.querySelectorAll('.bag button')].find(b => b.textContent === {json.dumps(ad)}).click()")
        kod = "[...document.querySelectorAll('.bag .kop code')].map(e => e.textContent)"
        self.assertIn(f"--scope user {KISA} -- {sys.executable}", p.js(kod)[0])
        p.bekle("document.querySelectorAll('.tb1').length > 1")
        for ad, soz in (("Claude Desktop", '{"mcpServers": {"%s": {"command": ' % KISA), ("Cursor", '{"mcpServers": '), ("Başka program", " mcp")):
            dugme(ad)
            self.assertIn(soz, p.js(kod)[0])
            self.assertEqual(p.js("document.querySelector('.bag .seg [aria-pressed=true]').textContent"), ad)
        for w in (1500, 390):
            p.boyut(w, 900)
            time.sleep(0.15)
            self.assertEqual(p.js(BAK), [], w)
        p.boyut(1500, 1000)
        dugme("Bağlantı komutunu sına")
        p.bekle("document.querySelector('.snc.good')", 40, "bağlantı sınaması yanıt vermedi")
        self.assertIn("7 araç", p.js("document.querySelector('.snc').textContent"))
        # başka bir ekranın tabloları; yazan adres gerçekten o tabloyu verir
        p.js("document.querySelector('.bag .ekl .in').value = 'THYAO FA'; document.querySelector('.bag .ekl').requestSubmit()")
        p.bekle("[...document.querySelectorAll('.tb1 code')].some(e => e.textContent.includes('t=THYAO+FA'))")
        dugme("345,67")
        p.bekle("[...document.querySelectorAll('.tb1 code')].every(e => e.textContent.endsWith('&ondalik=,'))")
        with urllib.request.urlopen(p.js("document.querySelector('.tb1.ana code').textContent"), timeout=20) as r:
            self.assertIn(";", r.read().decode("utf-8-sig").splitlines()[1])
        # kişisel kayıtlar: vazgeçince kapalı kalır, onaylayınca açılır, kapatmak sormaz
        ac = lambda: self.s.get("ayar")["ai_portfoy"]
        kutu = "document.querySelector('.pay input')"
        p.js(kutu + ".click()")
        p.bekle("document.querySelector('dialog.sor')")
        p.tus("Escape")
        p.bekle(f"!document.querySelector('dialog.sor') && !{kutu}.checked")
        self.assertFalse(ac())
        p.js(kutu + ".click()")
        p.bekle("document.querySelector('dialog.sor')")
        p.js("document.querySelector('dialog.sor .go').click()")
        p.bekle(f"!document.querySelector('dialog.sor') && {kutu}.checked && document.querySelector('.pay b').textContent === 'Paylaşılıyor'")
        self.assertTrue(ac())
        self.komut(p, "AYAR yapay zekâ")
        p.bekle("document.querySelector('[data-k=ai_portfoy]')?.checked")
        p.js("document.querySelector('[data-k=ai_portfoy]').click()")
        p.bekle("!document.querySelector('[data-k=ai_portfoy]').checked")
        for _ in range(30):                                      # kutu hemen, kayıt sunucuya varınca değişir
            if not ac():
                break
            time.sleep(0.1)
        self.assertFalse(ac())
        self.komut(p, "API THYAO RV")
        p.bekle("document.querySelector('.bag .ekl .in')?.value === 'THYAO RV'")
        self.temiz(p)

    # -- dayanıklılık --
    def test_sunucu_kapanip_acilinca(self):
        p = self.ac("THYAO DES")
        p.yut += ["Failed to load resource", "ERR_"]
        p.bekle("bt.link === true")
        self.s.dur()
        try:
            p.bekle("document.querySelector('#stat .bad')", 8, "kopukluk gösterilmedi")
            self.assertIn("THYAO", p.js("document.querySelector('.ph').textContent"))
            self.assertGreater(p.js("document.querySelector('.pb').textContent.length"), 500, "eldeki ekran silindi")
            p.js("bt.exec('GARAN DES')")
            p.bekle("document.querySelector('.pb .er')?.textContent.includes('ulaşılamıyor')", 8)
        finally:
            self.s.ac()
        p.bekle("bt.link === true && bt.ws.active.doc?.sym?.code === 'GARAN' && !document.querySelector('.pb .er')", 15, "kendiliğinden toparlamadı")
        self.temiz(p)

    def test_guncellenince_sayfa_yenilenir(self):
        p = self.ac("HELP")
        p.bekle("bt.link === true")
        p.js("window.__eski = 1")
        p.js("import('/js/core/net.js').then(m => m.emit('yeni', {}))")
        p.bekle("!window.__eski && " + HAZIR, 10, "sayfa yenilenmedi")
        self.assertEqual(p.js("bt.ws.active.st.fn"), "HELP")
        self.temiz(p)

    def test_gec_gelen_veri(self):
        """Sunucu eldekiyle hemen yanıt verir, yenisini arkada indirir. Veri gelince yalnız onu bekleyen panel yenilenir."""
        p = self.ac("THYAO DES")
        p.js("""(() => {
            const f = window.fetch; window.__n = 0; window.__bekle = ['t:a', 't:b']; window.__once = '';
            window.haber = (k, y = true) => import('/js/core/net.js').then(m => { m.emit('fresh', {key: k, new: y}); });
            window.fetch = async (u, o) => {
                const r = await f(u, o); if (!String(u).includes('api/fn/')) return r;
                __n++; const d = await r.json(); d.wait = __bekle; if (__once) await haber(__once);
                return new Response(JSON.stringify(d), {status: r.status, headers: {'Content-Type': 'application/json'}});
            };
        })()""")
        isaret = "document.querySelector('.ph .fr.wt')"
        self.komut(p, "GARAN DES")
        p.bekle(isaret, 5, "bekleme işareti yok")
        p.js("haber('t:baska')")
        p.js("__bekle = []; haber('t:a')")
        time.sleep(0.6)
        self.assertEqual(p.js("__n"), 1, "beklenen verinin yarısı gelince ekran hemen yenilenmemeli")
        p.js("haber('t:b')")
        p.bekle(f"__n === 2 && !{isaret}", 5, "veri gelince ekran yenilenmedi")
        # iş yeni bir şey getirmediyse yalnız işaret kalkar
        p.js("__bekle = ['t:c']")
        self.komut(p, "THYAO DES")
        p.bekle(isaret, 5)
        p.js("__bekle = []; haber('t:c', false)")
        p.bekle(f"!{isaret}", 3, "bekleme işareti kalkmadı")
        time.sleep(0.5)
        self.assertEqual(p.js("__n"), 3)
        # haber, ekranın yanıtından önce gelirse
        p.js("__bekle = ['t:d']; __once = 't:d'")
        self.komut(p, "GARAN DES")
        p.js("__once = ''; __bekle = []")
        p.bekle(f"__n >= 5 && !{isaret}", 5, "erken gelen haber kaçırıldı")
        self.temiz(p)

    def test_durum_isigi(self):
        """Üst çubuktaki tek ışık: rengi, simgesi ve sözü birlikte değişir; tıklayınca DURUM açılır; sayfa kendiliğinden yenilenir ve klavyeyle kullanılır."""
        t = self.s.get("status")["now"]
        db = sqlite3.connect(os.path.join(self.s.dir, "market.db"), timeout=20, isolation_level=None)
        self.addCleanup(db.close)
        self.addCleanup(lambda: [db.execute(x) for x in ("DELETE FROM health WHERE src='kap'", "DELETE FROM jobs WHERE name='kap'", "DELETE FROM kv WHERE k='durum:nabiz'")])

        def kap(yas, n):
            """KAP'tan son başarılı alım yas saniye önce, sonrasında n deneme reddedilmiş."""
            db.execute("INSERT OR REPLACE INTO health(src,last_try,last_ok,last_err,kind,msg,fails,oks,errs) VALUES('kap',?,?,?,?,'',?,9,?)", (t, t - yas, t - 30 if n else None, "RATE" if n else None, n, n))
            db.execute("INSERT OR REPLACE INTO jobs(name,last_start,last_end,last_ok,status,msg,runs,fails,next_run) VALUES('kap',?,?,?,?,'',1,?,?)", (t - 31, t - 30, t - yas, "hata" if n else "tamam", n, t + 840))

        db.execute("INSERT OR REPLACE INTO kv(k,v,fetched,as_of,src) VALUES('durum:nabiz','{}',?,'','')", (t,))
        kap(60, 0)
        p = self.ac("TOP")
        p.js("import('/js/core/net.js').then(m => { setInterval(() => m.emit('health', {}), 1000); })")          # depoyu dışarıdan değiştiriyoruz; sunucunun olayı yerine geçer
        isik = "[document.querySelector('#stat .ld .ik')?.dataset.r, document.querySelector('#stat .ld')?.textContent].join()"
        p.bekle(f"{isik} === 'gri,○' && document.querySelector('#stat .ld').dataset.tip.includes('denetim')", 15, "ışık gelmedi")
        kap(4 * 3600, 7)
        p.bekle(f"{isik} === 'kirmizi,■1'", 15, "ışık kırmızıya dönmedi")
        self.assertIn("KAP bildirimleri", p.js("document.querySelector('#stat .ld').dataset.tip"))
        p.boyut(390, 800)
        self.assertTrue(p.js("(()=>{const r=document.querySelector('#stat .ld').getBoundingClientRect(); return r.width >= 24 && r.height >= 24 && r.left >= 0 && r.right <= 390})()"))
        p.boyut(1500, 1000)
        p.tikla("#stat .ld")
        p.bekle("bt.ws.active.st.fn === 'DURUM' && document.querySelector('.dh[data-r=kirmizi] h2')?.textContent === '1 şey çalışmıyor: KAP bildirimleri'", 15, "DURUM açılmadı")
        self.assertIn("KAP istek sınırı koydu; son 7 deneme başarısız", p.js("document.querySelector('.dq').textContent"))
        self.assertEqual(p.js("[document.querySelectorAll('.bo').length, document.querySelectorAll('.dgr').length]"), [51, 8])
        # satır klavyeyle açılır; kutular ok tuşlarıyla gezilir
        p.js("[...document.querySelectorAll('.da')].find(e => e.textContent === 'KAP bildirimleri').focus()")
        p.tus("Enter")
        p.bekle("document.querySelector('.dd dl')?.textContent.includes('Işığın kuralı')")
        p.js("document.querySelector('.bo[data-b=US]').focus()")
        p.tus("ArrowRight")
        self.assertEqual(p.js("document.activeElement.dataset.b"), "CA")
        # kaynağa istek atılmayan kipte “şimdi dene” nedenini söyler
        p.yut.append("do/durum")
        p.tikla(".dq .bt")
        p.bekle("document.querySelector('#toasts').textContent.includes('çevrimdışı')", 8, "neden söylenmedi")
        kap(1800, 3)                                     # yarım saattir bildirim alınamıyor
        p.bekle(f"{isik} === 'sari,▲1' && document.querySelector('.dh').dataset.r === 'sari'", 15, "sayfa kendiliğinden sarıya dönmedi")
        self.assertTrue(p.js("!!document.querySelector('.dd')"))          # açık satır yenilenirken kapanmaz
        kap(30, 0)
        p.bekle(f"{isik} === 'gri,○' && !document.querySelector('.dq')", 15, "düzelen kaynak listeden çıkmadı")
        self.komut(p, "sorun var mı")
        self.assertEqual(p.js("bt.ws.active.st.fn"), "DURUM")
        self.komut(p, "SRC")
        p.bekle("document.querySelector('.pb').textContent.includes('Arka plan işleri')")
        self.temiz(p)

    def test_cok_sekme_donmaz(self):
        ilk = self.ac("THYAO DES")
        ilk.bekle("bt.link === true")
        obur = []
        for _ in range(8):
            q = self.t.sayfa(ortak=ilk)
            self.acik.append(q)
            # yalnız ilk sekme görünür: ötekiler arka planda açılmış gibi davranır
            q.cmd("Page.addScriptToEvaluateOnNewDocument", {"source": "Object.defineProperty(document, 'hidden', {get: () => !window.__gorunur, configurable: true})"})
            q.git(self.s.url + "#MOST")
            obur.append(q)
        for q in obur:
            q.bekle(HAZIR, 10, "arka plandaki sekme açılmadı")
        son = obur[-1]
        son.js("window.__gorunur = 1; document.dispatchEvent(new Event('visibilitychange'))")
        son.bekle("bt.link === true", 6, "görünen sekme bağlanmadı")
        self.temiz(son)

    def test_ekran_parcasi_yuklenemezse(self):
        p = self.t.sayfa()
        self.acik.append(p)
        p.yut += ["Failed to load resource", "ERR_", "dynamically imported", "Failed to fetch"]
        p.cmd("Network.setBlockedURLs", {"urls": ["*/js/panels/gp.js"]})
        p.git(self.s.url + "#THYAO+GP")
        p.bekle("document.querySelector('.pb .nt.bad')", 10, "hata gösterilmedi")
        self.komut(p, "THYAO DES")
        self.assertTrue(p.js("document.querySelector('.pb').textContent.includes('Piyasa değeri')"))
        self.temiz(p)

    def test_yazdirma(self):
        for st in ({"fn": "DES", "s": "EQ:THYAO"}, {"fn": "GP", "s": "EQ:THYAO"}):
            p = self.t.sayfa(self.s.url + "?yazdir=" + urllib.request.quote(json.dumps(st)) + "&bekle")
            self.acik.append(p)
            p.bekle("document.documentElement.dataset.print === 'hazir'", 15)
            self.assertFalse(p.js("[...document.querySelectorAll('#top,#foot,.ph .ib')].some(e => e.getClientRects().length)"))
            if st["fn"] == "GP":
                self.assertGreater(p.js("document.querySelector('.pb img').getBoundingClientRect().height"), 300)
            self.assertGreater(len(p.cmd("Page.printToPDF", {"preferCSSPageSize": True, "printBackground": True})["data"]), 20000)
            self.temiz(p)
        self.assertIsNone(self.s.get("boot")["ws"], "yazdırma sayfası düzeni değiştirdi")

    # -- bütün ekranlar --
    def test_butun_ekranlar_cizilir(self):
        fn = [x["cmd"] for b in _bloklar(self.s.get("fn/HELP?a=ekranlar")["blocks"]) for x in b.get("items", ())]
        self.assertGreater(len(fn), 60)
        fn += ["HELP " + v for v, _ in self.s.get("fn/HELP")["controls"][0]["options"]] + ["HELP GP", "HELP PORT", "HELP temettü"]
        sorun, sira, kilit = [], iter([(c, w) for w in (1500, 390) for c in fn]), threading.Lock()

        def isci():
            p = self.t.sayfa(self.s.url)
            try:
                p.bekle(HAZIR, 20)
                while True:
                    with kilit:
                        k = next(sira, None)
                    if not k:
                        return
                    c, w = k
                    p.boyut(w, 900)
                    p.hata.clear()
                    p.js("(()=>{bt.ws.active.doc = null; bt.exec(%s);})()" % json.dumps(c))
                    try:
                        p.bekle(HAZIR + " && document.querySelector('.pb').childElementCount", 15)
                        time.sleep(0.12)            # grafikler boyuta göre çizilir
                        r = p.js(BAK)
                    except (AssertionError, RuntimeError) as e:
                        r = [str(e)]
                    if r and c.split()[-1] in EKSIK:            # örnek piyasada verisi yok ya da geçmişi o an hazırlanıyor: nedeni yazması yeter
                        r = [x for x in r if not x.startswith("hata iletisi: ")]
                    if r or p.hata:
                        sorun.append(f"{c} ({w} px): " + " · ".join((r or []) + p.hata))
            except Exception as e:
                sorun.append(f"işçi durdu: {e}")
            finally:
                p.kapat()
        ts = [threading.Thread(target=isci) for _ in range(5)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertFalse(sorun, "\n" + "\n".join(sorted(sorun)))


EKSIK = ("FARK", "NEOLUR", "EQBT")

# Çizilmiş ekrana bakar: boş mu, hata mı, bozuk metin var mı, bir şey panelden taşıyor mu
BAK = """(async () => {
  for (let i = 0; i < 3; i++) await Promise.race([new Promise(requestAnimationFrame), new Promise(r => setTimeout(r, 400))]);      // tablolar genişliğini ilk karede ölçer
  const out = [], b = document.querySelector('.pb'), t = b.innerText, W = b.clientWidth;
  if (t.trim().length < 30 && !b.querySelector('canvas,svg')) out.push('boş ekran');
  const er = b.querySelector(':scope > .er, .nt.bad'); if (er) out.push('hata iletisi: ' + er.textContent.slice(0, 160));
  const m = t.match(/.{0,30}(\\bundefined\\b|\\bNaN\\b|\\[object|\\bInfinity\\b).{0,30}/); if (m) out.push('bozuk metin: ' + m[0]);
  if (b.scrollWidth > W + 1) { const r0 = b.getBoundingClientRect(), e = [...b.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > r0.right + 1 && !e.closest('.tb')).pop(); out.push(`taşıyor: ${b.scrollWidth} > ${W} ${e ? e.tagName + '.' + (e.className.baseVal ?? e.className) + ' ' + (e.textContent || '').slice(0, 40) : ''}`); }
  const h = document.querySelector('.ph'); if (h.scrollWidth > h.clientWidth + 1) out.push(`başlık taşıyor: ${h.scrollWidth} > ${h.clientWidth}`);
  const c = document.querySelector('.pc'); if (c && !c.hidden && c.scrollWidth > c.clientWidth + 1 && getComputedStyle(c).overflowX !== 'auto') out.push(`denetimler taşıyor: ${c.scrollWidth} > ${c.clientWidth}`);
  for (const e of b.querySelectorAll('.tb:not(.wide)')) if ((e.querySelector('table')?.offsetWidth || 0) > e.clientWidth + 2) out.push('tablo kesik: ' + e.textContent.slice(0, 40));
  for (const e of b.querySelectorAll('.tl > *')) if (e.scrollWidth > e.clientWidth + 1) { out.push('kutu taşıyor: ' + e.textContent.slice(0, 50)); break; }
  return out; })()"""


def _bloklar(bs):
    for b in bs or []:
        if b:
            yield b
            yield from _bloklar(b.get("blocks"))


if __name__ == "__main__":
    unittest.main()

"""Kişisel ekranlar: PORT portföy, ISL işlemler, MON izleme listeleri, ALRT alarmlar, NOT notlar. Muhasebe bt/model/pf.py, alarm motoru bt/jobs/alerts.py içindedir."""
from __future__ import annotations

import base64
import datetime as dt
import functools
import hashlib
import math
import re
import time
from bisect import bisect_right
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from .. import dil
from ..core import bus, cache, cal, saat as S, settings, tr
from ..core.db import before_delete, mdb, udb
from ..core.errors import FetchError, NoData, UserError
from ..core.log import log
from ..jobs import alerts as al
from ..model import bars, borsa, ca, durum, ekstre, etf, ev, expr, hisse, inst, kapx, kiyas, kupon, kurum, market, metrics, olcut, ornekpf, pf, pfhukum, quotes, reg, risk, series, stats, yurtdisi
from . import REG, _fonici, action, fn
from . import ui as U
from ._ortak import ANY, PERIODS, PRICED, ago, kap_items, listele, live_closes, quote_cols, quote_rows, rets
from .borsalar import _saat
from .dunya import PARA

HOLD = tuple(k for k in pf.HOLD if k in inst.KINDS)
_ONDE = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹", "KRW": "₩"}
SPAN = [("w1", "1 hafta"), ("m1", "1 ay"), ("m3", "3 ay"), ("m6", "6 ay"), ("ytd", "Yılbaşı"), ("y1", "1 yıl"), ("y3", "3 yıl"), ("all", "Baştan")]
UNIT = {"TRY": "TL", "USD": "dolar", "EUR": "avro", "ALTIN": "gram altın", "REEL": "bugünkü TL"}
SINCE = {"w1": "son 1 hafta", "m1": "son 1 ay", "m3": "son 3 ay", "m6": "son 6 ay", "ytd": "yılbaşından beri", "y1": "son 1 yıl", "y3": "son 3 yıl", "all": "baştan beri"}
SIGN = {"TRY": "TL", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹", "KRW": "₩", "ALTIN": "gr altın", "REEL": "TL (bugünkü)"}
CCY = {"TRY": "TL", "USD": "Dolar", "EUR": "Avro", "GBP": "Sterlin", "JPY": "Yen", "KRW": "Won", "CNY": "Yuan", "DKK": "Danimarka kronu", "TWD": "Tayvan doları", "MYR": "Malezya ringgiti", "PHP": "Filipin pezosu", "RON": "Rumen leyi", "ISK": "İzlanda kronu", "QAR": "Katar riyali", "KWD": "Kuveyt dinarı",
       "CLP": "Şili pezosu", "ARS": "Arjantin pezosu"}                 # kısa adlar; ötekiler FX ekranının listesinden
# Kendi borsası dizinde olmayan ülkelerin Türkçe adı; ötekiler config/borsalar.csv'den gelir
_ULKE = dict(x.split("=") for x in ("Luxembourg=Lüksemburg|Cayman Islands=Cayman Adaları|British Virgin Islands=Britanya Virjin Adaları|Isle of Man=Man Adası|Macau=Makao|Macao=Makao|Cyprus=Kıbrıs|Russia=Rusya|Monaco=Monako|Colombia=Kolombiya|"
                                    "Papua New Guinea=Papua Yeni Gine|Liechtenstein=Lihtenştayn|Kazakhstan=Kazakistan|Gibraltar=Cebelitarık|Bulgaria=Bulgaristan|Ukraine=Ukrayna|Turkey=Türkiye|Puerto Rico=Porto Riko|Mongolia=Moğolistan|Faroe Islands=Faroe Adaları|Cambodia=Kamboçya|"
                                    "Bahamas=Bahamalar|Zambia=Zambiya|Slovenia=Slovenya|Slovakia=Slovakya|Nigeria=Nijerya|Morocco=Fas|Macedonia=Kuzey Makedonya|Jordan=Ürdün|Ivory Coast=Fildişi Sahili|Greenland=Grönland|Georgia=Gürcistan|Costa Rica=Kosta Rika|Botswana=Botsvana|"
                                    "Bangladesh=Bangladeş|Bahrain=Bahreyn|Azerbaijan=Azerbaycan").split("|"))


# --- ortak -----------------------------------------------------------------------------------------------------
def pick(c, every: bool = True) -> Tuple[int, List[dict]]:
    """Portföy seçimi. 0: hepsi."""
    ps = pf.portfolios()
    if len(ps) < 2:
        return (ps[0]["id"] if ps else 0), ps
    ops = ([("0", "Hepsi")] if every else []) + [(str(p["id"]), p["name"]) for p in ps]
    return int(c.opt("pf", "Portföy", ops, ops[0][0], kind="select")), ps


def since(d: int) -> str:
    """'31 Ara 2025'ten beri': ek, yılın okunuşuna uyar."""
    y = d // 10000
    k = "den" if y % 10 in (1, 2, 7, 8) or y % 100 == 20 else "ten" if y % 10 in (3, 4, 5) else "dan"
    return f"{tr.day(d)}'{k} beri"


_ORNEK = ("ornek", "example", "sample", "demo")


def portfoy(c) -> Tuple[int, List[dict]]:
    """Ekranın baktığı portföy: kullanıcının kendisininki; hiç işlemi yoksa ya da komuta “örnek” yazıldıysa hazır örneklerden biri (numarası eksi, model/ornekpf.py).
    PORT, STRS, MC ve OPT aynı yoldan geçer; hiçbiri kayda yazmaz."""
    ps, w = pf.portfolios(), [a for a in c.args if tr.fold(a) in _ORNEK]
    k = str(c.p.get("pf") or "")
    if not (w or k.startswith("-")) and any(p["n"] for p in ps):
        return pick(c)
    for a in w:
        c.args.remove(a)
    if not w and k and not k.startswith("-") and k in [str(p["id"]) for p in ps]:
        return int(k), ps                                            # kendi açtığı, içi boş portföy
    ex = ornekpf.portfoyler()
    if not ex:
        return pick(c)
    ops = [(str(p["id"]), p["name"]) for p in ex]
    if k not in [i for i, _ in ops]:
        c.p.pop("pf", None)
    return int(c.opt("pf", "Örnek", ops, ops[0][0], kind="select")), ex


def kumesi(c) -> Tuple[str, str, str, List[str]]:
    """CORR'un “Portföyüm” kümesi: (ad, sıklık, pencere, semboller). Hiç işlem yoksa örnek portföy."""
    pid, ps = portfoy(c)
    xs = [x["sym"] for x in pf.holdings(pid) if x["kind"] in PRICED and x["v"] > 0 and inst.get(x["sym"])][:30]
    if len(xs) < 3:
        raise NoData("Portföyünde korelasyon için en az üç varlık olmalı", "Yukarıdaki kutuya kendi listeni yazabilirsin.")
    if pid < 0:
        c.warn("Bu bir örnek portföy; kendi işlemlerini `ISL` ekranından ekleyince seninki hesaplanır.")
    late = kiyas.late(*xs)
    return next((p["name"] for p in ps if p["id"] == pid), "Portföyüm"), "W" if late else "D", "2" if late else "1", xs


def birimler() -> Dict[str, str]:
    """Rapor birimleri; ilki ülkenin parası."""
    e = ev.ev()
    if e.bist:
        return dict(pf.UNITS)
    return {e.ccy: currency(e.ccy), "USD": currency("USD"), "EUR": currency("EUR"), "ALTIN": pf.UNITS["ALTIN"], "REEL": f"Reel {e.ccy}"}


def birim0() -> str:
    """Kullanıcının seçtiği rapor birimi; seçmediyse ülkesinin parası."""
    k, e = settings.get("currency"), ev.ev()
    return k if k in birimler() and (k != "TRY" or e.bist) and settings.load("set.currency") is not None else e.ccy


def im(u: str) -> str:
    """Birimin tutarın yanındaki işareti."""
    e = ev.ev()
    return f"{im(e.ccy)} (bugünkü)" if u == "REEL" and not e.bist else SIGN.get(u, u)


def soz(u: str) -> str:
    """Birimin cümledeki adı."""
    e = ev.ev()
    return f"bugünkü {e.ccy}" if u == "REEL" and not e.bist else UNIT.get(u, u)


def etki(u: str) -> Tuple[str, str]:
    """Rapor biriminin değişmesinden gelen kârın adı ve açıklaması."""
    return WORTH[u] if u in WORTH else (WORTH["USD"][0], f"Toplam kârın, varlıkların parasının {u} karşısında değişmesinden gelen kısmı." + _FIYATTAN)


def money(v: Optional[float], u: str, sign: bool = False) -> str:
    if v is None:
        return "–"
    t = tr.fmt(v, 2 if u == "ALTIN" else 0, sign)
    if u in _ONDE and dil.secili() == "en":                          # İngilizcede işaret öndedir: $6,602 ve −$948
        return t[0] + _ONDE[u] + t[1:] if t[:1] in "+−-" else _ONDE[u] + t
    return f"{t} {im(u)}"


def board(a: dict) -> Optional[borsa.Borsa]:
    """Varlığın işlem gördüğü borsa, endekste endeksin borsası; borsada işlem görmeyende None."""
    return borsa.get("TR") if a["kind"] in ("EQ", "ETF", "FUT", "OPT", "IDX") else borsa.by_index(a["sym"]) if a["kind"] == "W" else borsa.of(a)


_AMERIKAN = re.compile(r"S&P (?:500|High)|Nasdaq-100|Russell|\bU\.?S\.?\b|United States")          # Avrupa'daki fonun izlediği endeksin adında


def country(a: dict) -> Optional[str]:
    """Şirketin ülkesi: New York'ta işlem gören Alibaba Çin'dir. Kaynakta yazmıyorsa borsasının ülkesi. Fonda yatırım yaptığı yer; emtia, kripto ve yeri bilinmeyen fonda None."""
    if pf.is_fund(a):
        x, k = etf.info(inst.get(a["sym"])), etf.picks().get(a["sym"])
        if x.get("s") in ("emtia", "kripto", "doviz"):
            return None
        return x["a"] if x.get("s") == "ulke" else x.get("b") or ("ABD" if a["kind"] == "US" or k and _AMERIKAN.search(k.index) else None)
    b, n = board(a), a.get("ctry") if a["kind"] in pf.ABROAD else None
    return b and (n and (next((x.country for x in borsa.every() if x.home[:1] == (n,)), None) or _ULKE.get(n, n)) or b.country)


def currency(ccy: Optional[str]) -> str:
    return CCY.get(ccy or "TRY") or PARA.get(ccy, ccy)


def _hours(b: borsa.Borsa) -> str:
    """Borsa şimdi açık mı, ne zaman değişecek; kullanıcının saatiyle."""
    st, t = borsa.state(b)
    return {borsa.ACIK: "açık, kapanış ", borsa.ARA: "öğle arası, devamı "}.get(st, "kapalı, açılış ") + _saat(t)


def seans(a: dict, q: dict):
    """Fiyat hangi seansın: borsası açıksa “açık”, değilse son kapanışın günü."""
    b, d = board(a), min(q.get("d") or 0, cal.today())
    if not d or b is None:
        return None
    day = tr.day(d, d // 10000 != cal.today() // 10000)
    st = borsa.state(b)[0]
    now = st in (borsa.ACIK, borsa.ARA) and d >= tr.ymd(borsa.local(b).date())
    say = "seans saati, ama bugünün fiyatı yok (tatil olabilir)" if st == borsa.ACIK and not now else _hours(b)
    return U.cell(("açık" if st == borsa.ACIK else "ara") if now else day, f"{b.country}, {b.name}: {say}. Fiyat {tr.day(d)} {'gün içi' if now else 'kapanışı'}. Saatler {S.yer()} saatiyle", "good" if now else "mute")


def apart(xs, what: str) -> str:
    """Borsaların kapanış saatleri farklıyken neyin hangi pencereyle ölçüldüğü."""
    bs = {b.id: b for b in [borsa.get("TR")] + [board(dict(inst.get(x.sym) or {}, kind=x.kind, sym=x.sym)) for x in xs] if b}
    at = []
    for b in bs.values():
        t = next((s[-1][1] for s in (borsa.sessions(b, cal.now().date() - dt.timedelta(days=i)) for i in range(7)) if s), None)
        if t:
            t = t.astimezone(cal.TZ)
            at.append((t.hour + 24 * (t.hour < 6), t.minute, b.country))
    at.sort()
    at = at if len(at) < 6 else at[:3] + at[-2:]
    return f"Borsalar farklı saatlerde kapanır ({S.yer()} saatiyle {', '.join(f'{n} {S.bugun(h + m / 60)}' for h, m, n in at)}): aynı haber birinde bugün, ötekinde yarın fiyata girer ve günlük getiri birlikte hareketi küçük gösterir. Bu yüzden {what} beş günlük (haftalık) pencerelerden ölçülüp bir güne indirgendi."


def _cut(s: str, n: int = 26):
    return U.cell(s[:n - 1].rstrip() + "…", s) if len(s) > n else s


def _px(v: Optional[float], dec: int):
    return U.cell(v, f=f"n{dec}") if v is not None and dec in (3, 4) else v


def _start(k: str, t: dict) -> int:
    return 0 if k == "all" or not t["d"] else market.period_starts(t["d"][-1])[k]


def _sources(c, env, syms: Sequence[str]) -> None:
    for s in syms:
        q = env.quote(s) if not s.startswith("NAKIT:") else None
        if q and q.get("d"):
            c.src(q.get("src") or "elle girilen fiyat", q["d"], q.get("status") or "", "")


def coded(x) -> dict:
    """Kod hücresi: nakit işlemlere, elle fiyatlanan varlık ayarlara, ötekiler kendi ekranına açılır."""
    if x.kind in ("NAKIT", "OZEL"):
        return U.cell(x.code.replace("TRY", "TL"), cmd="ISL" if x.kind == "NAKIT" else "PORT v=a")
    return U.link(x.code, x.sym) if inst.get(x.sym) else U.cell(x.code, cmd=f"{x.sym} ISL")      # vadesi dolmuş sözleşmenin kendi ekranı yoktur


def _alive(sym: Optional[str]) -> bool:
    """Kayıttaki sembol hâlâ tanınıyor mu? Tanınmayan, ekranda ölü bağlantı vermez."""
    if not sym or not expr.is_expr(sym):
        return bool(sym) and inst.get(sym) is not None
    try:
        xs = expr.symbols(expr.parse(sym))
    except UserError:
        return False
    return bool(xs) and all(inst.find(x) for x in xs)


def _code(sym: str) -> str:
    """Formda sembolün yazımı: kod tek başına aynı varlığı buluyorsa yalnız kod."""
    k = sym.split(":")[-1]
    return k if (inst.find(k) or {}).get("sym") == sym else sym


def _known(sym: Optional[str], cmd: str):
    """Kayıttaki sembolün hücresi; tanınmıyorsa cmd'ye gider."""
    if not sym:
        return None
    code = sym if expr.is_expr(sym) else sym.split(":")[-1]
    return U.link(code, sym) if _alive(sym) else U.cell(code, f"“{sym}” bulunamadı", "mute", cmd=cmd)


def strict(f):
    """Komutta yazılıp hiçbir seçeneğe uymayan sözcük sessizce yutulmaz: yoksa kullanıcı yanlış portföye baktığını fark etmez."""
    @functools.wraps(f)
    def g(c):
        try:
            return f(c)
        finally:
            if c.args:
                c.warn(f"“{' '.join(c.args)}” tanınmadı, dikkate alınmadı.")
    return g


def skipped(c, bad: Sequence[dict]) -> None:
    """Hesaba girmeyen satır sessizce atılmaz: sayılar onsuz hesaplanmıştır. Yalnız verisi eksik olan sağlam kaydı silmesi istenmez."""
    for wait, a, z in ((False, "işlem satırı okunamadı ve hesaba katılmadı", "ISL ekranında düzelt ya da sil"), (True, "işlemin verisi eksik, şimdilik hesaba katılmadı", "Veri inince kendiliğinden girer")):
        xs = [x["why"] for x in bad if x["wait"] == wait]
        n = len(set(xs))
        if xs:
            geri = xs[0].startswith("Tarih gelecekte") and durum.saat_yanlis()             # kayıt sağlam, bilgisayarın saati geri: silinmesi istenmez
            c.warn(f"{len(xs)} {a}. {xs[0].rstrip('.')}" + (f"; {n - 1} neden daha" if n > 1 else "") + (f". {geri} İşlemler o zaman kendiliğinden hesaba girer." if geri else f". {z}."))


def _pid(b: dict) -> int:
    """Formdan gelen portföy; hiç portföy yoksa ilk işlemle birlikte açılır."""
    i = int(b.get("pf") or 0)
    ps = pf.portfolios()
    if i and any(p["id"] == i for p in ps):
        return i
    if len(ps) == 1:
        return ps[0]["id"]
    if ps:
        raise UserError("Hangi portföy? Listeden seç")
    return udb.ex("INSERT INTO pf(name,ccy,note,created) VALUES('Portföyüm','TRY','',?)", time.time())


def _home(sym: Optional[str], ps: Sequence[dict]) -> int:
    """“Hepsi” açıkken formun önerdiği portföy: varlığın işlem gördüğü tek portföy, yoksa son kullanılan."""
    if len(ps) < 2:
        return 0
    had = udb.rows("SELECT DISTINCT pf FROM tx WHERE sym=?", sym) if sym else []
    return had[0]["pf"] if len(had) == 1 else udb.val("SELECT pf FROM tx ORDER BY id DESC LIMIT 1") or 0


def _pf_field(pid: int, ps: Sequence[dict]) -> dict:
    if len(ps) > 1:
        return {"id": "pf", "label": "Portföy", "type": "select", "options": ([] if pid else [["", "Seç"]]) + [[p["id"], p["name"]] for p in ps], "value": pid or ""}
    return {"id": "pf", "type": "hidden", "value": pid}


# --- PORT ------------------------------------------------------------------------------------------------------------
# Rapor biriminin kendisi değişince oluşan kâr: başka parayla fiyatlanan varlığın, fiyatı hiç oynamasa da getireceği
_FIYATTAN = " Fiyattan gelen, varlığın kendi parasıyla kârının bugünkü kurla karşılığıdır; ikisi ve temettü toplam kârı verir"
WORTH = {k: (n, w + _FIYATTAN) for k, n, w in (
    ("TRY", "Kur etkisi", "Toplam kârın, yabancı paraların TL karşısında değişmesinden gelen kısmı."), ("USD", "Kur etkisi", "Toplam kârın, varlıkların parasının dolar karşısında değişmesinden gelen kısmı."), ("EUR", "Kur etkisi", "Toplam kârın, varlıkların parasının avro karşısında değişmesinden gelen kısmı."),
    ("ALTIN", "Altına karşı değişim", "Toplam kârın, varlıkların parasının altın karşısında değişmesinden gelen kısmı."), ("REEL", "Enflasyon ve kur etkisi", "Toplam kârın, paranın alım gücü ve kur değişmesinden gelen kısmı."))}


@fn("PORT", "Portföy", "Kişisel", alias=("PORTFOY", "PF"), topics=("user", "quotes", "eod"), refresh=30, desc="Pozisyonlar, getiri ve XU100 ile farkın kaynakları, risk, temettü geliri, satışlar", ex="PORT Risk")
@strict
def port(c):
    pid, ps = portfoy(c)
    v = c.opt("v", "", [("o", "Özet"), ("g", "Getiri"), ("r", "Risk"), ("i", "Fonların içi"), ("t", "Temettü"), ("s", "Satışlar")] + ([] if pid < 0 else [("a", "Ayarlar")]), "o")
    if v == "a" and ps:
        return _settings(pid, ps)
    if not any(p["n"] for p in ps if pid in (0, p["id"])):
        return _welcome(pid, ps)
    evi = ev.ev().ccy
    u = evi if v == "r" else c.opt("u", "Birim", list(birimler().items()), birim0())
    x = _kiyas(c, pid) if v in "ogr" else olcut.ana()
    wait = pf.warm(ornekpf.semboller(pid) + olcut.gerekli() + ([x.id] if ":" in x.id else []) + pf.legs(evi)) if pid < 0 or evi != "TRY" else []
    try:
        b, t, env = pf.view(pid, u)
    except UserError as e:                                             # enflasyon ya da kur serisi eksikse portföy kapanmaz
        if u == "TRY":
            raise
        u = "TRY" if u == evi else evi
        c.warn(f"{e}; sayılar {pf.money(u)} ile gösteriliyor.")
        b, t, env = pf.view(pid, u)
    skipped(c, b.bad)
    held = [s for s, p in b.pos.items() if abs(p.qty) > pf.EPS]
    wait = list(dict.fromkeys(wait + pf.warm(held + [x["sym"] for x in b.bad if isinstance(x["sym"], str)])))
    if not t["d"]:
        return _ornek_yok(pid, wait) if pid < 0 else _welcome(pid, ps)
    pf.live(held)
    if wait:
        c.warn(f"{', '.join(s.split(':')[-1] for s in wait[:6])}: fiyat geçmişi indiriliyor, bitince ekran kendiliğinden tazelenir. O zamana dek işlem fiyatı kullanılır.")
    _sources(c, env, held)
    c.sub = next((p["name"] for p in ps if p["id"] == pid), "hepsi") if len(ps) > 1 else ps[0]["name"]
    out = {"o": _summary, "g": _returns, "r": _risk, "i": lambda c, pid, b, t, env, u, x: _fonici.portfoy(c, pid, b, t, env, u), "t": _dividends, "s": _sales}[v](c, pid, b, t, env, u, x)
    return _ornekle(out, pid) if pid < 0 else out


_KIYAS = ("W", "IDX", "US", "INT", "ETF", "EQ", "FON", "CMD", "FX", "CRY")


def _kiyas(c, pid: int) -> olcut.Olcut:
    """Portföyün ölçüldüğü şey: bu ekranda seçilen, yoksa portföyün ayarında yazan, yoksa ülkenin ana endeksi."""
    own, k = pf.conf(pid)["b"] if pid > 0 else "", c.p.get("b") or ""
    if k and k != "ozel" and not olcut.olcut(k):
        r = inst.find(k, _KIYAS)
        c.p["b"] = k = olcut.olcut(r["sym"]).id if r else ""
        if not k:
            c.p.pop("b")
    qs = {x.id: x for x in [olcut.olcut(z) for z in (own,) if z] + olcut.secenekler() + [olcut.olcut(z) for z in (k,) if z and z != "ozel"] if x}
    k = c.opt("b", "Kıyas", [(i, x.ad) for i, x in qs.items()] + [("ozel", "Başka bir sembol")], next(iter(qs)), kind="select")
    if k != "ozel":
        return qs[k]
    w = c.text("bs", "Kıyas sembolü", "", "sym", hint="QQQ, DAX, altın", w=150)
    r = inst.resolve(w, _KIYAS) if w else None
    return (olcut.olcut(r["sym"]) if r else None) or next(iter(qs.values()))


def _ornekle(out: List[dict], pid: int) -> List[dict]:
    """Örnek portföyün satırlarındaki “işlemlerini göster” bağlantıları kullanıcının boş listesine değil fiyat grafiğine gider."""
    def cmd(k: str) -> str:
        w = k.split()
        return k if len(w) < 2 or w[1] != "ISL" else f"{w[0]} GP"

    def gez(x):
        if isinstance(x, dict):
            return {k: cmd(v) if k in ("cmd", "_cmd") and isinstance(v, str) else [cmd(z) if isinstance(z, str) else z for z in v] if k == "cmds" and isinstance(v, list) else gez(v) for k, v in x.items()}
        return [gez(z) for z in x] if isinstance(x, list) else x
    return gez([b for b in out if b])


def _bant(pid: int) -> dict:
    """Örnek portföyün üstündeki açıklama ve kendi verisine geçiş yolları."""
    return {"id": pid, "liste": [[i, n] for i, n in ornekpf.liste()], "s": f"Üç yıl önce alınmış gibi, gerçek günlerin gerçek fiyatlarıyla hesaplandı. {'Şirketler ülkenin en büyüklerinden, getirisine bakılmadan seçildi; öneri değildir.' if ornekpf.al(pid) and ornekpf.al(pid).hisse else 'Fonlar bilinen örneklerdir; öneri değildir.'}"}


def _ornek_yok(pid: int, wait: Sequence[str]) -> List[dict]:
    """Örneğin fiyat geçmişi daha yok."""
    return [U.custom("cuzdan", {"bant": _bant(pid)}), U.note(f"Örneğin fiyat geçmişi iniyor ({len(ornekpf.semboller(pid))} sembol); bitince ekran kendiliğinden dolar." if wait else "Örneğin fiyat geçmişi şu an alınamıyor. Bağlantı gelince ekran kendiliğinden dolar; beklemeden kendi işlemlerini ekleyebilirsin: `ISL`", "info")] + _welcome(0, [])


def _welcome(pid: int, ps: Sequence[dict]):
    steps = ("1. İşlem ekle: ISL ekranında tarih, sembol, adet ve fiyatı yaz. İlk işlemle birlikte portföy kendiliğinden açılır.\n"
             "2. Geçmişin uzunsa tabloyu yapıştır: aracı kurumun ekstresinden Tarih, İşlem, Sembol, Adet, Fiyat sütunları yeter. Kaydetmeden önce satır satır önizleme görürsün.\n"
             "3. Bedelsiz, bölünme, temettü ve tahvil kuponunu yazma: program kaynaktaki kaydı elindeki adede kendisi uygular ve ISL ekranında listeler.\n"
             "4. Hesabındaki parayı da izlemek istersen “Para girişi” ekle. Eklemezsen her alış dışarıdan gelen para sayılır; getiri yine doğru hesaplanır.\n\n"
             "BIST, ABD ve dünya borsalarındaki hisseler (SAP.DE, 7203.T, SHEL.L…), borsa fonu, yatırım fonu, altın, döviz, kripto, devlet tahvili, eurobond, vadeli ve opsiyon eklenebilir. Yabancı hisse kendi parasıyla yazılır, TL karşılığı o günün kuruyla hesaplanır. Fiyatı izlenmeyen bir varlık (ev, çeyrek altın, şirket tahvili) için sembole ÖZEL:ad yaz ve fiyatını Ayarlar'dan gir.")
    return [U.text("Portföyün boş" if ps else "Portföy nasıl kurulur", steps),
            U.tiles([("Tek tek", "İşlem ekle", "str", "tarih, sembol, adet, fiyat", "str", None, f"ISL pf={pid}"), ("Toplu", "Tablo yapıştır", "str", "Excel ya da ekstreden", "str", None, f"ISL v=c pf={pid}")]),
            U.form("pf_new", [{"id": "name", "label": "Yeni portföyün adı", "value": "" if ps else "Portföyüm"}], "Portföy aç", "Boş portföy aç")]


def _sector(a: dict) -> str:
    """Şirketin dünya sınıflamasındaki (GICS) sektörü; BIST hissesi de aynı sınıflamaya çevrilir. Şirket payı olmayan varlıkta türü."""
    if a["kind"] == "EQ":
        return yurtdisi.gics(a["code"], a["sector"])[0]
    return a["sector"] or "Sınıflanmamış" if pf.is_firm(a) else pf.kind_of(a)


def _place(a: dict) -> str:
    b = board(a)
    return f"{b.country} · {b.name}" if b else pf.kind_of(a)


GROUP = {"tur": ("Tür", pf.kind_of), "ulke": ("Ülke", lambda a: country(a) or pf.kind_of(a)), "borsa": ("Borsa", _place), "para": ("Para birimi", lambda a: currency(a["ccy"])), "sektor": ("Sektör", _sector)}


def _typed(far: bool):
    """Tür adını veren işlev. Yabancı hisse de varsa BIST'inki açık yazılır: “Dünya hissesi”nin yanında “Hisse” belirsiz kalır."""
    return (lambda a: {"EQ": "BIST hissesi", "ETF": "BIST borsa fonu"}.get(a["kind"]) or pf.kind_of(a)) if far else pf.kind_of


def _abroad(b) -> bool:
    """Elde yurt dışında işlem gören hisse var mı?"""
    return any(p.a["kind"] in pf.ABROAD and abs(p.qty) > pf.EPS for p in b.pos.values())


def _rows(c, b, t, env, u, g, con, by: str = "tur") -> List[dict]:
    """Pozisyon satırları; nakit en altta. by: GROUP anahtarı."""
    out, tot, wid = [], t["v"][-1], 19 if _abroad(b) else 26             # para, seans sütunları da sığsın
    name = _typed(_abroad(b)) if by == "tur" else GROUP[by][1]
    last = tr.to_date(t["end"])
    for s, v in t["sym"].items():
        x = v[-1]
        w = x / tot * 100 if tot > 0 else None
        if s.startswith("NAKIT:"):
            if abs(x) > 0.005:
                out.append({"g": currency(s[6:]) if by == "para" else "Nakit", "code": U.cell(pf.money(s[6:]), cmd="ISL"), "name": "Hesaptaki para", "v": x, "w": w, "_v": x, "_k": 1, "qty": U.cell(b.cash.get(s[6:]), f="n2"), "ccy": pf.money(s[6:]), "al": " "})
            continue
        p = b.pos[s]
        if abs(p.qty) <= pf.EPS:
            continue
        a, q, d0, far = p.a, env.quote(s), g["sym"].get(s), g["own"].get(s)
        base = far[1] if far else g["base"]                          # yabancı hisse kendi borsasının son seansından ölçülür
        own, cost, fut = p.cost(2), p.cost(4), a["kind"] == "FUT"
        gain = x if fut else x - cost
        pct, v0 = q["pct"], v[t["at"][base]] if far else v[g["i"]]
        if not fut and v0 > 0 and d0 is not None and not any(d > (base or 0) for d in b.trades.get(s, {})):
            k = [(env.unit(u, d) or 0) * (env.rate(a["ccy"], d) or 0) for d in (base, t["now"])]
            pct = ((1 + d0 / v0) * k[0] / k[1] - 1) * 100 if all(k) else pct      # yandaki tutarla aynı süre; hak kullanım günü temettü ve bedelsiz düşüş görünmez, kur farkı ayıklanır
        days = sum(z[1] * (last - tr.to_date(z[0])).days for z in p.lots) / p.qty
        if q["d"] and base and q["d"] <= base and a["kind"] != "OZEL":
            pct = None                                                # son seansta fiyatı oluşmamış: eski günün değişimi "Gün" diye yazılmaz
        k = con.get(s, (None, None))
        old = g["late"].get(s)
        out.append({"g": name(a), "code": coded(risk.Item(s, a["code"], a["name"], a["kind"], a["ccy"], None, p.qty, x, x)), "name": _cut(a["name"], wid) if a["kind"] != "OZEL" else "fiyatını sen giriyorsun", "qty": U.cell(p.qty, "İşlemlerini göster", f="n0" if abs(p.qty - round(p.qty)) < 1e-6 else "n2" if p.qty > 10 else "n4", cmd=f"{s} ISL"),
                    "avg": _px(own / p.qty / a["mult"], a["dec"]), "px": U.cell(q["px"], " · ".join(z for z in (pf.money(a["ccy"]), tr.day(q["d"]) if q["d"] else "", q.get("note") or "") if z), "warn" if q["status"] == "stale" else "", f=f"n{a['dec']}" if a["dec"] in (3, 4) else None), "ccy": pf.money(a["ccy"]), "st": seans(a, q), "v": x, "w": w, "pct": U.cell(pct, f"Önceki fiyatı {tr.day(old)} gününden: değişim o günden bu yana", "warn") if old and pct is not None else pct, "day": d0, "open": gain, "openp": gain / abs(cost) * 100 if cost and not fut else None, "tot": gain + p.real + p.div,
                    "irr": pf.pos_irr(p, x, t["end"]) if a["kind"] not in ("FUT", "OPT") else None, "con": k[1], "days": days, "al": U.cell("alarm", cmd=f"{s} ALRT") if a["kind"] in PRICED and inst.get(s) else " ", "_v": x, "_k": 0})
    kinds: Dict[str, float] = {}
    for r in out:
        kinds[r["g"]] = kinds.get(r["g"], 0.0) + r["_v"]
    out.sort(key=lambda r: (r["_k"], -kinds[r["g"]], -r["_v"]) if by == "tur" else (-kinds[r["g"]], r["g"], r["_k"], -r["_v"]))
    for r in out:                                                      # başlıkta grubun toplamı: “Japonya · 338.267 TL · %34,8”
        r["gr"] = " · ".join([r["g"], money(kinds[r["g"]], u)] + ([tr.pct(kinds[r["g"]] / tot * 100, 1)] if tot > 0 else []))
    return out


def _gains(b, t, env, u) -> List[tuple]:
    """Satılmışlar dahil her varlığın toplam kârı, kaynağına göre: (sembol, pozisyon, fiyattan, kurdan, temettüden, kendi parasıyla getirisi %)."""
    out = []
    for s, p in b.pos.items():
        x, held = t["sym"].get(s, [0.0])[-1], abs(p.qty) > pf.EPS
        k = (env.rate(p.a["ccy"], t["now"]) or 0) * (env.unit(u, t["now"]) or 0)
        a, f = p.gain(x, k) if held and k else (0.0, 0.0)
        out.append((s, p, a + p.real_px, f + p.real - p.real_px, p.div, (x / k / p.cost(2) - 1) * 100 if held and k and p.cost(2) > 0 and p.a["kind"] != "FUT" else None))
    return out


def _sessions(b, g) -> str:
    """Son seans kazancının hangi günlerden ölçüldüğü."""
    if not g["base"]:
        return ""
    by: Dict[Tuple[str, int, int], None] = {}
    for s, (d, d0) in g["own"].items():
        by[(board(b.pos[s].a).country, d, d0)] = None
    say = f"{tr.day(g['base'])} kapanışından bu yana"
    if by:
        say = "Her hisse kendi borsasının son seansından: " + ", ".join(([f"Türkiye {tr.day(g['day'], False)}"] if any(p.a["kind"] in ("EQ", "ETF") and abs(p.qty) > pf.EPS for p in b.pos.values()) else []) + [f"{k} {tr.day(d, False)}" for k, d, _ in sorted(by)][:8]) + f". Ötekiler {tr.day(g['base'], False)} kapanışından bu yana. Kur farkı dahil"
    return say


def _olc(xs, base: float, env, u: str, x: olcut.Olcut, y: int) -> dict:
    """Portföyün risk ölçüleri; hüküm cümleleri ile Risk görünümü aynı sayıyı göstersin diye tek yerde. Getiriler u parasıyladır."""
    mk = risk.BENCH if x.id == "XU100" else olcut.pazar(x.id)
    ss = [z.sym for z in xs]
    H = olcut.evde(risk.history(ss + ([mk] if mk not in ss else []), ago(years=y), env, mkt=True), u, env)
    n = olcut.pencere(ss + [mk], u)
    G = risk.steady(H, n)                                            # birlikte hareket bununla ölçülür
    w = {z.sym: z.e / base for z in xs}
    r, m = risk.mix(w, H), H.r[mk]
    rate, why = olcut.risksiz()
    return {"H": H, "n": n, "G": G, "w": w, "r": r, "m": m, "mk": mk, "rate": rate, "why": why, "k": risk.measure(H.days, r, m, rate, n), "kb": risk.measure(H.days, m, m, rate, n), "sh": risk.shares(w, G)}


def _ayri(xs) -> Tuple[float, int, str]:
    """(birlikte harekete göre bağımsız varlık sayısı, kaç varlıktan, aynı sayının durduğu korelasyon ekranının komutu). CORR ile aynı pencere ve aynı seriler."""
    from . import analiz
    ss = [z.sym for z in xs if z.kind in PRICED and inst.get(z.sym)][:30]
    if len(ss) < 3:
        return 0.0, 0, ""
    f, w = ("W", 2.0) if kiyas.late(*ss) else ("D", 1.0)
    p0, p1, p2 = analiz._span(w)
    data = analiz._load(ss, tr.ymd(tr.to_date(p0) - (tr.to_date(p2) - tr.to_date(p1)) * 0.02))
    days, mv = analiz.moves(data, p1, p2, f)
    if len(mv) < 3 or len(days) < 15:
        return 0.0, 0, ""
    v, n = pfhukum.ayri(analiz.corr_matrix(list(mv.values())))
    return v, n, "CORR l=" + listele(ss).replace(" ", "")


def _cokus(xs, base: float, env, u: str) -> Tuple[Optional[float], str]:
    """2020 düşüşünün günlerinde bugünkü portföyün getirisi, %; ve o günler. STRS ekranının “salgın” dönemi."""
    w = next((z for z in risk.WINDOWS if z.id == "salgin"), None)
    q = risk.span(w, env) if w else None
    if not q:
        return None, ""
    try:
        g, by = risk.replay([z.sym for z in xs], q[0], q[1], env)
    except NoData:
        return None, ""
    if sum(abs(z.e) for z in xs if z.sym in by) > 0.5 * base:         # yarıdan çoğu kestirimse söylenmez
        return None, ""
    k = [env.rate(u, d) for d in q] if u != "TRY" else [1.0, 1.0]
    if not all(k):
        return None, ""
    f = k[1] / k[0]
    p = math.fsum(risk.gain(z, ((1 + g[z.sym] / 100) / f - 1) * 100) for z in xs) / base * 100
    return p, f"{tr.day(q[0])} – {tr.day(q[1])}"


def _hukum(pid: int, b, t, env, u: str, x: olcut.Olcut, same: Optional[float], real: Optional[float], twr: Optional[float], irr: Optional[float], made) -> Optional[dict]:
    """Ekranın başındaki cümleler ve “kaç ayrı varlık” şeridi."""
    try:
        xs, base = risk.exposure(b, t, env)
        if base <= 0:
            return None
        risk.geared(xs, base)
        evi, v = ev.ev().ccy, t["v"][-1]
        q = _olc(xs, base, env, evi, x, 2)
    except (UserError, FetchError, NoData):
        return None
    span = (tr.to_date(t["end"]) - tr.to_date(t["d"][0])).days
    para = lambda z: money(z, u)
    P = f" pf={pid}" if pid else ""
    w, k, sh, n = q["w"], q["k"], q["sh"], sum(1 for z in xs if z.kind != "NAKIT")
    code = {z.sym: ("nakit" if z.kind == "NAKIT" else z.code) for z in xs}
    out: List[Tuple[Optional[pfhukum.Hukum], str]] = []
    big = max(sh, key=lambda s: sh[s]) if sh else None
    if big:
        out.append((pfhukum.yogunluk(n, code[big], abs(w[big]) * 100, sh[big]), "PORT v=r" + P))
    if k:
        out.append((pfhukum.kotu_gun(k["var95"], v * k["var95"] / 100, para), "PORT v=r" + P))
    out.append((pfhukum.kiyas(v, same, x.ad, x.id == "XU100", para), f"PORT v=g u={u}" + P))
    yil = olcut.yillik_enflasyon()
    out.append((pfhukum.gercek(real, span, tr.month(yil[1]) if yil else ""), "PORT v=g u=REEL" + P))
    ind, m, go = _ayri(xs)
    eff = pfhukum.etkin(list(w.values()))
    if m:
        out.append((pfhukum.bagimsiz(n, eff, ind) if m == n else None, go))        # biri geçmişi kısa diye dışarıda kaldıysa sayı portföyün değildir
    p, gun = _cokus(xs, base, env, evi)
    if p is not None:
        out.append((pfhukum.cokus(p, -p / 100 * v, gun, para), "STRS w=salgin" + P))
    dd = stats.max_dd(t["d"], t["i"])
    if dd and dd["dd"] < 0:
        top = max(range(len(t["i"])), key=lambda i: t["i"][i])
        out.append((pfhukum.dusus(dd["dd"], dd["peak"], dd["low"], (tr.to_date(dd["rec"]) - tr.to_date(dd["low"])).days if dd["rec"] else None, (t["i"][-1] / t["i"][top] - 1) * 100, t["d"][top]), "PORT v=r" + P))
    out.append((pfhukum.zamanlama(stats.cagr(100, t["i"][-1], span) if span > 365 else None, irr, span), "PORT v=g" + P))
    tot = v - t["net"][-1]
    best = max(made, key=lambda z: z[2] + z[3] + z[4], default=None)
    if best and tot > 0:
        out.append((pfhukum.tek_kazanan(sum(1 for z in made if abs(z[2]) + abs(z[3]) + abs(z[4]) > 0), best[1].a["code"], (best[2] + best[3] + best[4]) / tot * 100), "PORT v=g" + P))
    own = "TL" if evi == "TRY" else currency(evi)
    fx = sum(abs(z) for s, z in w.items() if _tied(s, b) not in (own, currency(evi))) * 100
    out.append((pfhukum.kur(fx, v * fx / 1000, pf.money(evi), para), "STRS v=s" + P))
    cash = sum(z.v for z in xs if z.kind == "NAKIT") / base * 100
    out.append((pfhukum.nakit(cash, v * cash / 100, para), "ISL"))
    firms = [z for z in xs if z.kind in ("EQ", *pf.ABROAD) and z.v > 0 and pf.is_firm(b.pos[z.sym].a)]
    if firms:
        sec: Dict[str, float] = {}
        for z in firms:
            g = _sector(b.pos[z.sym].a)
            sec[g] = sec.get(g, 0.0) + z.v
        g = max(sec, key=lambda s: sec[s])
        if g != "Sınıflanmamış":
            out.append((pfhukum.sektor(len(firms), g, sec[g] / sum(sec.values()) * 100), "PORT v=o gr=sektor" + P))
    out.append((pfhukum.masraf(b.fee, tot + b.fee, para), "ISL" + P))
    go_ = {h.id: g for h, g in out if h}
    yer = {"PORT v=r": "Risk", "PORT v=g": "Getiri", "PORT v=o": "Sektöre göre", "CORR": "Korelasyon", "STRS": "Stres testi", "ISL": "İşlemler"}
    hs = [{"id": h.id, "n": h.n, "tip": h.tip, "cmd": go_[h.id], "l": next(l for a, l in yer.items() if go_[h.id].startswith(a))} for h in pfhukum.sec([h for h, _ in out])]
    ayri = {"n": n, "e": eff, "b": ind if m == n else None, "cmd": go, "e_cmd": "PORT v=r" + P} if n > 2 else None
    return {"hukum": hs, "ayri": ayri} if hs else None


def _summary(c, pid, b, t, env, u, x):
    k = c.opt("p", "Katkı dönemi", SPAN, "ytd", kind="select")
    g, per = pf.today_gain(b, t, env), pf.period(b, t, _start(k, t))
    far = _abroad(b)
    by = c.opt("gr", "Grupla", [(x, n) for x, (n, _) in GROUP.items()], "tur", kind="select") if far else "tur"
    rows = _rows(c, b, t, env, u, g, per["contrib"], by)
    made = _gains(b, t, env, u)
    fxg = sum(x[3] for x in made)
    v, net = t["v"][-1], t["net"][-1]
    put = sum(b.inn.values())
    span = (tr.to_date(t["end"]) - tr.to_date(t["d"][0])).days
    twr, irr = t["i"][-1] - 100, pf.irr(b, v, t["end"])
    lv = _levels(b, t, env, u, x)
    same, xu, evi = next((pf.same_money(b, t, y) for k_, _, y, _ in lv if k_ == x.id), None), x.id == "XU100", ev.ev()
    real = None
    if u == evi.ccy and span > 60:
        try:
            br, tr_, _ = pf.view(pid, "REEL")
            real = pf.irr(br, tr_["v"][-1], tr_["end"])
        except (UserError, FetchError):
            real = None
    yr = stats.cagr(100, t["i"][-1], span) if span > 365 else None
    n = sum(1 for r in rows if not r["_k"])
    out = [U.tiles([("Değer", v, "n2" if u == "ALTIN" else "n0", f"{im(u)} · {n} varlık"), ("Son seans", g["pct"], "pct", money(g["pnl"], u, True), "str", (_sessions(b, g) + (f". {money(sum(g['sym'][s] for s in g['late']), u, True)} kadarı daha eski fiyattan başlar: " + ", ".join(f"{b.pos[s].a['code']} {tr.day(d, False)}" for s, d in list(g["late"].items())[:4]) if g["late"] else "")) if g["base"] else None),
                    ("Toplam kâr", (v - net) / put * 100 if put else None, "pct", money(v - net, u, True), "str", "Bugünkü değer − net yatırılan para. Oran, yatırılan toplam paraya göredir"),
                    (etki(u)[0], fxg / put * 100 if put else None, "pct", f"{money(fxg, u, True)}, fiyattan {money(sum(x[2] for x in made), u, True)}", "str", etki(u)[1] + ". Oran, yatırılan toplam paraya göredir", f"PORT v=g pf={pid} u={u}") if abs(fxg) > max(1, abs(v) / 1e4) else None,
                    ("Para ağırlıklı getiri, yıllık", irr, "pct", None, None, "Paranın ne zaman girip çıktığını hesaba katar: senin kazancın", f"PORT v=g pf={pid}"),
                    ("Zaman ağırlıklı getiri", twr, "pct", f"yılda {tr.pct(yr, 1)}" if yr is not None else f"{span} günde", "str", "Para giriş çıkışından arındırılmış: seçimlerinin başarısı. Endeksle bu kıyaslanır", f"PORT v=g pf={pid}"),
                    ("Enflasyondan arındırılmış, yıllık", real, "pct", None, None, ("Her giriş ve çıkış bugünkü alım gücüne çevrilip para ağırlıklı getiri yeniden hesaplanır. " + (series.cpi_note() if evi.bist else "")).strip()) if real is not None else None,
                    ("Aynı para XU100'de" if xu else f"Aynı para: {x.ad}", same, "n2" if u == "ALTIN" else "n0", f"sen {money(v - same, u, True)}" if same else None, "str", "Aynı günlerde aynı tutarlar endekse girip çıksaydı bugünkü değer. Endeks temettüyü içermez" if xu else
                     f"Aynı günlerde aynı tutarlarla {x.ad} alınıp satılsaydı bugünkü değer; temettüsü yeniden yatırılır" if x.tam else f"Aynı günlerde aynı tutarlarla {x.ad} alınıp satılsaydı bugünkü değer. Endeks temettüyü içermez", f"PORT v=g pf={pid}") if same else None])]
    top = {**(settings.get("yorum") and _hukum(pid, b, t, env, u, x, same, real, yr, irr, made) or {}), **({"bant": _bant(pid)} if pid < 0 else {})}
    if top:
        out.insert(0, U.custom("cuzdan", top))
    todo = [] if pid < 0 else _todo(pid, b, env)
    if todo:
        out.append(U.items("Bakman gerekenler", todo, days=False, own=True))
    un = im(u)
    foreign = any(r.get("ccy") not in (None, "TL") and not r["_k"] for r in rows)
    f0 = {"dec": 2 if u == "ALTIN" else 0}
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad", nm=True), U.col("qty", "Adet", "n0", nm=True), U.col("avg", "Maliyet", "px", nm=True, tip="Adet başına ortalama maliyet; komisyon dahil, varlığın kendi parasıyla"), U.col("px", "Fiyat", "px", nm=True, tip="Varlığın kendi parasıyla; tahvilde 100 nominal için, işlemiş faiz dahil")]
    if foreign:
        cols.append(U.col("ccy", "Para", nm=True, tip="Maliyetin ve fiyatın para birimi"))
    if far:
        cols.append(U.col("st", "Seans", nm=True, tip="Borsası açıksa “açık”; kapalıysa fiyatın ait olduğu son kapanışın günü. Üzerine gelince açılış saati kendi saatinle yazar. Altın, döviz ve fonun borsa saati yoktur, boş kalır"))
    cols += [U.col("v", f"Değer, {un}", "n2" if u == "ALTIN" else "n0"), U.col("w", "Ağırlık", "bar", dec=1, nm=True), U.col("pct", "Gün", "pct", tip="Varlığın kendi parasıyla son seanstaki değişimi, temettü dahil" + ("; yabancı hissede kendi borsasının son seansı" if far else "")), U.col("day", f"Gün, {un}", "chg", nm=True, tip="Son seansın bu portföydeki etkisi; döviz varlıkta kur farkı dahil", **f0),
             U.col("open", "Açık kâr", "chg", tip="Değer − eldekilerin maliyeti", **f0), U.col("openp", "Getiri", "pct", dec=1, tip="Açık kâr ÷ maliyet"), U.col("tot", "Toplam kâr", "chg", tip="Açık kâr + satışlardan gerçekleşen + temettü ve kupon", **f0), U.col("irr", "Yıllık", "pct", dec=1, tip="Bu varlığa koyduğun paranın para ağırlıklı yıllık getirisi; bir aydan kısaysa boş"),
             U.col("con", "Katkı", "chg", tip=f"Portföyün getirisine katkısı, yüzde puan; {SINCE[k]}"), U.col("days", "Elde", "days", nm=True, tip="Kaç gündür elde; birkaç alışta ağırlıklı ortalama"), U.col("al", "", "str")]
    add = lambda f: sum(r.get(f) or 0 for r in rows)
    ks = {r["g"] for r in rows}
    out.append(U.table("Pozisyonlar", cols, rows, group=("gr" if far else "g") if len(ks) > 1 else None, search=len(rows) > 25, id="poz",
                       foot={"code": "Toplam", "v": v, "w": None, "day": g["pnl"], "open": add("open"), "tot": v - net, "con": sum(x[1] or 0 for x in per["contrib"].values())},
                       note=f"Maliyet yöntemi: {'ilk giren ilk çıkar' if b.method == 'fifo' else 'ağırlıklı ortalama'}. Toplam kâr satırında satılmış varlıkların kârı, faiz ve masraf da vardır." + (" Maliyet ve fiyat sütunları varlığın kendi parasıyladır; açık kâr, alış günündeki kurla çevrilmiş maliyete göredir." if foreign else "") + (" Sektörler dünya sınıflamasına (GICS) göredir; BIST hisseleri de ona çevrilmiştir." if by == "sektor" else "")))
    d, vv = U.thin(t["d"], t["v"], 900)
    ss = [U.series("Portföy", *U.thin(t["d"], t["i"], 700), color=1, w=2)]
    for key, nm, y, col in lv[1:]:
        if key != "USD" and y[0]:
            ss.append(U.series(nm, *U.thin(t["d"], [z / y[0] * 100 if z else None for z in y], 700), color=col, dash=key != x.id))
    out.append(U.row(U.line(f"Değer ve yatırılan para, {un}", [U.series("Değer", d, vv, kind="area", color=1), U.series("Net yatırılan", t["d"], t["net"], kind="step", color="mute")], f="n0", h=240, zero=True, id="deger"),
                     U.line("Getiri kıyası", ss, f="n1", base=True, h=240, id="kiyas", note="Portföy, para giriş çıkışından arındırılmış ve temettü dahildir; XU100 temettüyü içermez." if xu else
                            f"Portföy, para giriş çıkışından arındırılmıştır; temettüler ikisinde de yeniden yatırılmıştır. Kıyası üstteki “Kıyas” kutusundan değiştirebilirsin." if x.tam else f"Portföy, para giriş çıkışından arındırılmış ve temettü dahildir; {x.ad} temettüyü içermez. Kıyası üstteki “Kıyas” kutusundan değiştirebilirsin.")))
    out += _spread(rows, b, t, far)
    out.append(U.row(_coming(b, t, env, u), _news(b) if any(s.startswith("EQ:") for s in b.pos) else None))
    if t["w"]:
        out.append(U.note(" · ".join(dict.fromkeys(t["w"])), "info"))
    return out


def _todo(pid: int, b, env) -> List[dict]:
    """Kullanıcının düzeltmesi gereken kayıtlar."""
    xs = [{"title": f"Hesaba katılmayan satır: {x['why']}", "tag": "okunamadı", "cmd": f"ISL id={x['id']}", "c": "down"} for x in b.bad if not x["wait"]][:4]
    xs += [{"title": i["msg"], "tag": "eksik kayıt", "cmd": f"ISL id={i['tx']}" if i["tx"] else "ISL", "c": "down"} for i in b.issues if i["lvl"] == "err"]
    for a in b.acts:
        if a["k"] == "bedelli" and a["d"] >= ago(years=3):
            xs.append({"title": f"{pf.asset(a['sym'])['code']} {tr.day(a['d'])}: {a['t']}", "tag": "bedelli", "cmd": _use(a)})
        elif a["k"] == "ayrilma" and a["d"] >= ago(years=1):
            xs.append({"title": f"{pf.asset(a['sym'])['code']} {tr.day(a['d'])}: ortaklara ayrı bir şirketin payı dağıtılmış olabilir; geldiyse “Virman girişi” ile ekle", "tag": "ayrılma", "cmd": f"{a['sym']} ISL v=o"})
        elif a["k"] == "kupon?" and a["d"] >= ago(years=1):
            xs.append({"title": f"{pf.asset(a['sym'])['code']} {tr.day(a['d'])}: {a['t']}", "tag": "kupon", "cmd": _paid(a)})
    for s, p in b.pos.items():
        e = pf.expiry(s) if abs(p.qty) > pf.EPS else 0
        if 0 < e < env.today:
            px = 100.0 if p.a["mult"] == 0.01 and p.a["kind"] in pf.PAPER else env.quote(s)["px"] or 0
            xs.append({"title": f"{p.a['code']}: vadesi {tr.day(e)} günü doldu, pozisyon hâlâ açık. Kapanışını ekle", "tag": "vade", "cmd": f"{s} ISL t={'SAT' if p.qty > 0 else 'AL'} d={e} q={abs(p.qty):g} x={px:g}" + (f" pf={pid}" if pid else "")})
    n = [a for a in b.acts if a["k"] == "para"]
    if n:
        xs.append({"title": f"{len(n)} kez hesapta para yetmedi, o kadar para girişi varsayıldı", "tag": "nakit", "cmd": f"ISL v=o pf={pid}"})
    return xs[:12]


def _spread(rows: List[dict], b, t, far: bool) -> List[dict]:
    """Dağılım: ağaç harita, tür, sektör ve para. Yurt dışı hisse varsa ülke ve borsa da; sektörler o zaman tek (dünya) sınıflamasındadır."""
    pos = [r for r in rows if not r["_k"] and r["_v"] > 0]
    tree = U.tree("Dağılım", [{"l": r["code"]["v"], "sym": r["code"].get("sym"), "n": r["name"], "g": r["g"], "w": r["_v"], "c": r["pct"], "s": tr.pct(r["w"], 1)} for r in pos], lo=-4, hi=4, f="pct", h=250, wl="Değer", cl="Gün")
    tot = sum(r["_v"] for r in rows) or 1

    def bar(title, key, note=""):
        q: Dict[str, float] = {}
        for s, v in t["sym"].items():
            if v[-1] > 0:
                k = key(s)
                if k:
                    q[k] = q.get(k, 0.0) + v[-1]
        xs = sorted(q.items(), key=lambda z: -z[1])
        if len(xs) < 2 and far:                                       # hepsi aynı ülkede, aynı parayla: tek çubukluk grafik bir şey söylemez
            return None
        if len(xs) > 9:
            xs = xs[:8] + [("Diğer", sum(z for _, z in xs[8:]))]
        return U.bars(title, [a for a, _ in xs], [{"name": "Ağırlık", "v": [z / tot * 100 for _, z in xs]}], f="pc", horiz=True, note=note)
    kind = lambda s: "Nakit" if s.startswith("NAKIT:") else _typed(far)(b.pos[s].a)

    def yan(xs, ws):
        """Boş kalan grafiğin yerini ötekiler doldurur."""
        q = [(x, w) for x, w in zip(xs, ws) if x]
        return U.row(*[x for x, _ in q], w=[w for _, w in q]) if q else None
    tied = bar("Neye bağlı", lambda s: _tied(s, b), "Değeri belirleyen para. Altın ve emtia fonu içeriğine, öteki yabancı fon işlem gördüğü paraya göre sayılır." if far else "")
    if not far:
        sector = lambda s: (b.pos[s].a["sector"] or "Diğer") if s.startswith("EQ:") else None
        return [U.row(tree, bar("Türe göre", kind), bar("Hisselerin sektörü", sector) if any(s.startswith("EQ:") for s in b.pos) else None, tied, w=(1.6, 1, 1, 1))]
    on = lambda f: lambda s: None if s.startswith("NAKIT:") else f(b.pos[s].a)
    firm = lambda a: _sector(a) if pf.is_firm(a) else None
    yer = [bar("Ülkeye göre", on(country), "Şirketin ülkesi. New York'ta işlem gören yabancı şirket kendi ülkesinde sayılır. Borsa fonunda yatırım yaptığı yer yazar; emtia fonu ve yeri bilinmeyen fon grafikte yoktur."), bar("Borsaya göre", on(lambda a: board(a) and board(a).name), "Nerede işlem gördüğü."),
                  bar("Hisselerin sektörü, dünya sınıflaması", on(firm), "BIST hisseleri de dünya sınıflamasına (GICS) çevrilmiştir; borsanın kendi sektör adları `SEKT` ekranındadır." if any(s.startswith("EQ:") for s in b.pos) else "")]
    xs = [tree, bar("Türe göre", kind), tied, *yer]
    if sum(1 for x in xs if x) <= 4:
        return [yan(xs, (1.6, 1, 1, 1, 1, 1))]
    return [yan(xs[:3], (1.6, 1, 1)), yan(yer, (1, 1, 1))]


def _tied(s: str, b) -> str:
    """Varlığın değerini belirleyen para: fonlar TL ile fiyatlansa da içeriği döviz ya da altın olabilir."""
    if s.startswith("NAKIT:"):
        return currency(s[6:])
    a = b.pos[s].a
    if a["kind"] in ("FUT", "OPT"):
        r = inst.get(risk.under(s)[0] or "") or {}
        return "Altın ve emtia" if r.get("kind") == "CMD" else currency(r["code"][:3]) if r.get("kind") == "FX" else "TL"
    t = tr.fold(f"{a['grp']} {a['name']}")
    if a["kind"] == "CMD" or pf.is_fund(a) and etf.info(inst.get(s)).get("s") == "emtia" or ("altin" in t or "kiymetli" in t) and a["kind"] in ("FON", "ETF", "BOND"):
        return "Altın ve emtia"
    if a["kind"] == "FX":
        return currency(a["code"][:3])
    if a["kind"] == "FON" and ("yabanci" in t or "doviz" in t or "eurobond" in t):
        return "Dolar"
    return currency(a["ccy"])


def _paid(a: dict) -> str:
    """Tutarı bilinmeyen kuponu dolu formla açan komut."""
    return f"{a['sym']} ISL t=FAIZ d={a['d']}"


def _use(a: dict) -> str:
    """Bekleyen bedelli hakkını dolu formla açan komut; küsuratlı hak kullanılamaz."""
    return f"{a['sym']} ISL t=BEDELLI d={a['d']} q={int(a['q'] + 1e-6)}" + (f" x={a['x']:g}" if a.get("x", 1) != 1 else "")


def _bekleyen(s: str) -> List[Tuple[int, str, str, bool, Optional[float], str]]:
    """Yabancı hisseyi bekleyen günler, borsasının günlük fotoğrafından: (gün, tür, açıklama, kesin mi, hisse başına temettü, komut)."""
    x = inst.get(s)
    b, out, now = borsa.of(x) if x else None, [], cal.today()
    m = b and yurtdisi.snap(b.id)[1].get(x["code"]) or {}
    if (m.get("er_d") or 0) >= now:
        saat = {"A": ", New York kapanışından sonra", "B": ", New York açılışından önce"}.get(m.get("er_when") or "", "")
        out.append((m["er_d"], "bilanco", ("bilanço, tahmini gün" if m.get("er_est") else "bilanço") + saat, not m.get("er_est"), None, f"{s} ERN"))
    if (m.get("ex_d") or 0) >= now:
        out.append((m["ex_d"], "temettu", "temettü hakkının düştüğü gün", True, m.get("ex_a"), f"{s} DVD"))
    return out


def _coming(b, t, env, u) -> dict:
    """Eldekilerin tarihi kesinleşmiş olayları, vadeleri ve sıradaki bilançoları."""
    today, rows, due = cal.today(), [], {}
    k0 = env.unit(u, today) or 0
    for k, (d, why) in _reports([p.a["code"] for s, p in b.pos.items() if s.startswith("EQ:") and abs(p.qty) > pf.EPS]).items():
        due.setdefault((d, "yasal" in why), []).append(k)
    for (d, law), ks in due.items():
        if law:
            rows.append({"d": d, "code": U.cell(ks[0] if len(ks) == 1 else f"{len(ks)} hisse", sym=f"EQ:{ks[0]}" if len(ks) == 1 else None, cmd="ERN" if len(ks) > 1 else f"EQ:{ks[0]} ERN"), "t": U.cell("bilanço için yasal son gün" + (": " + ", ".join(sorted(ks)[:3]) + (" …" if len(ks) > 3 else "") if len(ks) > 1 else ""), ", ".join(sorted(ks)) if len(ks) > 3 else ""), "x": None})
        else:
            rows += [{"d": d, "code": U.link(k, "EQ:" + k), "t": "bilanço, şirketin açıkladığı gün", "x": None, "_cmd": f"EQ:{k} ERN"} for k in ks]
    for s, p in b.pos.items():
        if abs(p.qty) <= pf.EPS:
            continue
        code = p.a["code"]
        if s.startswith("EQ:"):
            for e in ca.events(code):
                if e["d"] >= today and e["typ"] in ca.KINDS:
                    net = e["cash_net"] or (e["cash"] or 0) * 0.85
                    rows.append({"d": e["d"], "code": U.link(code, s), "t": ca.text(e), "x": U.cell(net * p.qty * k0, f"Hisse başı net {tr.fmt(net, 4)} TL") if net else None, "_cmd": f"{s} DVD"})
        elif p.a["kind"] in pf.ABROAD:
            for d, tur, n, sure, pay, go in _bekleyen(s):
                rows.append({"d": d, "code": U.link(code, s), "t": n, "x": U.cell(pay * p.qty * (env.rate(p.a["ccy"], today) or 0) * k0 or None, f"Hisse başına brüt {tr.fmt(pay, 4)} {p.a['ccy']}") if pay and p.qty > 0 else None, "_cmd": go})
        elif p.a["kind"] in ("FUT", "OPT", "EUB", "BOND"):
            d = pf.expiry(s)
            for e in kupon.ahead(s, 200)[:2] if p.a["kind"] in pf.PAPER else ():
                if e["typ"] == "KUPON" and e["x"]:
                    k = p.qty * p.a["mult"] * e["x"] * (env.rate(p.a["ccy"], today) or 0) * k0
                    rows.append({"d": e["d"], "code": U.link(code, s) if inst.get(s) else U.cell(code, cmd=f"{s} ISL"), "t": f"kupon, 100 nominal için {'' if e['sure'] else 'yaklaşık '}{tr.fmt(e['x'], 4 if e['sure'] else 2)}", "x": k or None, "_cmd": f"{s} ISL"})
            if d >= today:
                rows.append({"d": d, "code": U.link(code, s) if inst.get(s) else U.cell(code, cmd=f"{s} ISL"), "t": "vade sonu", "x": None, "_cmd": f"{s} {'DES' if inst.get(s) else 'ISL'}"})
    rows.sort(key=lambda r: r["d"])
    return U.table("Yaklaşan olaylar", [U.col("d", "Tarih", "date", al="l"), U.col("code", "Kod", "sym"), U.col("t", "Olay", w="wide"), U.col("x", "Sana net, TL" if u == "TRY" and not _abroad(b) else f"Sana, {im(u)}", "n2" if u == "ALTIN" else "n0", tip=None if u == "TRY" and not _abroad(b) else "Temettü ve kuponun bugünkü adetle karşılığı; yabancı hissede stopaj düşülmemiştir")], rows[:12], search=False, csv=False, nosort=True, empty="Eldekiler için tarihi kesinleşmiş temettü, kupon, sermaye işlemi ya da bilanço yok")


def _news(b) -> dict:
    cs = [p.a["code"] for s, p in b.pos.items() if s.startswith("EQ:") and p.qty > pf.EPS]
    of = lambda r: [k for k in cs if k in set((r["codes"] or "").split(",")) | set((r["related"] or "").split(","))]
    rs, n, most = [], Counter(), max(2, math.ceil(7 / max(1, len(cs))))
    for r in mdb.rows(f"SELECT DISTINCT k.* FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE s.code IN ({','.join('?' * len(cs))}) AND k.cls IN ('FR','ODA') ORDER BY k.idx DESC LIMIT 120", *cs) if cs else []:
        own = of(r)
        if len(rs) < 7 and not (own and all(n[k] >= most for k in own)):      # her gün bildirim yapan banka ötekileri listeden itmesin
            rs.append(r)
            n.update(own)
    xs = kap_items(rs)
    for x, r in zip(xs, rs):                                          # başkasının bildirimi eldekini ilgilendiriyorsa hangisini, yazılır
        own = of(r)
        if own:
            x["sym"] = own[:4]
        by = [k for k in (r["codes"] or "").split(",") if k and k not in own]
        if by or not r["codes"]:
            x["tag"] = " · ".join(z for z in (x["tag"], f"bildiren {', '.join(by[:2]) or tr.title(r['title'] or '')}") if z)
            x["text"] = ""
    return U.items("Eldekilerin son bildirimleri", xs, empty="BIST hissesi yok" if not cs else "Kayıtlı bildirim yok")


def _levels(b, t, env, u, x: olcut.Olcut) -> List[Tuple[str, str, List[Optional[float]], int]]:
    """(kimlik, ad, düzey, renk): portföy, seçilen kıyas, faiz, enflasyon, altın, dolar. Enflasyon yalnız kendi parasıyla anlamlıdır."""
    out = [("pf", "Portföy", list(t["i"]), 1)]
    for o in olcut.takim(x.id):
        if (o.id in ("TUFE", "ENF") and u != ev.ev().ccy) or (o.id, u) in (("ALTIN", "ALTIN"), ("CMD:XAUUSD", "ALTIN"), ("USD", "USD")):
            continue
        y = pf.bench(o.id, t["d"], u, env)
        if any(y):
            out.append((o.id, o.ad, y, o.renk))
    return out


def _returns(c, pid, b, t, env, u, o):
    k = c.opt("p", "Dönem", SPAN, "ytd", kind="select")
    lv = _levels(b, t, env, u, o)
    span = (tr.to_date(t["end"]) - tr.to_date(t["d"][0])).days
    rows, base = [], {}
    for key, nm, x, _ in lv:
        q = [(d, y) for d, y in zip(t["d"], x) if y]
        r = rets([d for d, _ in q], [y for _, y in q])
        r = {a: z for a, z in r.items() if market.period_starts(t["d"][-1])[a] >= t["d"][0]}      # portföyden eski dönem kıyaslanamaz
        x0 = 100.0 if key == "pf" else x[0]                          # portföyün ilk günü alış fiyatından başlar
        r["all"] = (q[-1][1] / x0 - 1) * 100 if x0 else None
        r["yr"] = stats.cagr(x0, q[-1][1], span) if x0 and span > 365 else None
        rows.append(dict({"n": nm}, **r))
        base = base or r
        if key == o.id:
            rows.append(dict({"n": "XU100'e göre" if key == "XU100" else f"{nm} ile fark", "_s": "b"}, **{a: ((1 + base[a] / 100) / (1 + r[a] / 100) - 1) * 100 for a in r if r.get(a) is not None and base.get(a) is not None and a != "yr"}))
    out = [U.table("Dönem getirileri", [U.col("n", "Zaman ağırlıklı")] + [U.col(a, l, "pct") for a, l in PERIODS] + [U.col("all", "Baştan", "pct", tip=since(t["d"][0])), U.col("yr", "Yıllık", "pct")], rows, nosort=True, search=False,
                   note=f"Para giriş çıkışından arındırılmış, {soz(u)} bazında. Para ağırlıklı yıllık getirin {tr.pct(pf.irr(b, t['v'][-1], t['end']), 1)}: ikisi ayrışıyorsa fark, paranın ne zaman girip çıktığından gelir.")]
    ss = [U.series(n, *U.thin(t["d"], [y / x[0] * 100 if y and x[0] else None for y in x], 700), color=col, w=2 if key == "pf" else 1, dash=key not in ("pf", o.id)) for key, n, x, col in lv if x[0]]
    ys, m = pf.monthly(t)
    lim = max(4.0, stats.quantile([abs(x) for r in m for x in r[:-1] if x is not None], 0.9) or 0.0)
    st = _start(k, t)
    per = pf.period(b, t, st)
    out.append(U.row(U.line("Getiri kıyası", ss, f="n1", base=True, h=280, id="kiyas"), U.heat("Aylık getiri, %", ys, list(tr.AY) + ["Yıl"], m, f="n1", scale="dir", lo=-lim, hi=lim, note="Portföyün açıldığı ay ile bu ay eksik aylardır.")))
    con = sorted(((s, *x) for s, x in per["contrib"].items() if x[1] is not None and abs(x[1]) > 0.004), key=lambda z: -z[2])
    top = con if len(con) <= 16 else con[:8] + con[-8:]
    nm = lambda s: pf.asset(s)["code"]
    bar = U.bars(f"Getiriye katkı, {SINCE[k]}, yüzde puan", [nm(s) for s, _, _ in top], [{"name": "Katkı", "v": [z for _, _, z in top]}], f="n2", horiz=True, sign=True, cmds=[f"{s} ISL" for s, _, _ in top], note=f"Toplam {tr.fmt(sum(z for _, _, z in con), 2, True)} puan. Satılmış varlıklar da dahildir. Zaman ağırlıklı getiriden farkı faiz, masraf ve paranın giriş günlerinden gelir.")
    if u == "TRY" and o.id == "XU100":
        a = risk.attribution(b, t, env, st)
        if a:
            out += _why(a, k)
    made = _made(b, t, env, u)
    if made:
        out.append(made)
    out.append(U.row(bar, _elsewhere(b, t, lv, u, o)))
    return out


def _made(b, t, env, u) -> Optional[dict]:
    """Toplam kârın kaynağı: fiyat, kur, temettü. Her şey rapor birimiyle fiyatlanıyorsa gösterilmez."""
    xs, un, f0 = _gains(b, t, env, u), im(u), {"dec": 2 if u == "ALTIN" else 0}
    if sum(abs(x[3]) for x in xs) < (0.01 if u == "ALTIN" else 1):
        return None
    px, fx, dv = (sum(x[i] for x in xs) for i in (2, 3, 4))
    rest = t["v"][-1] - t["net"][-1] - px - fx - dv
    parts = [("Fiyat", px), (etki(u)[0], fx), ("Temettü ve kupon", dv)] + ([("Faiz, masraf", rest)] if abs(rest) > max(1.0, abs(px + fx + dv)) / 1e4 else [])
    rows = []
    for s, p, a, f, d, own in xs:
        if abs(a) + abs(f) + abs(d) < 0.005:
            continue
        x, cost = t["sym"].get(s, [0.0])[-1], p.cost(4)
        rows.append({"code": coded(risk.Item(s, p.a["code"], p.a["name"], p.a["kind"], p.a["ccy"], None, p.qty, x, x)), "name": _cut(p.a["name"]), "ccy": pf.money(p.a["ccy"]), "px": a, "fx": f, "dv": d or None, "t": a + f + d, "own": own, "r": (x / cost - 1) * 100 if own is not None and cost > 0 else None})
    rows.sort(key=lambda r: -abs(r["t"]))
    return U.row(U.bars(f"Toplam kârın kaynağı, {un}", [n for n, _ in parts], [{"name": "Kâr", "v": [z for _, z in parts]}], f="n2" if u == "ALTIN" else "n0", horiz=True, sign=True, note=f"{etki(u)[0]}: {tr.lower(etki(u)[1][:1])}{etki(u)[1][1:]}."),
                 U.table("Hangi varlık nereden kazandı", [U.col("code", "Kod", "sym"), U.col("name", "Ad", nm=True), U.col("ccy", "Para", nm=True), U.col("px", "Fiyattan", "chg", tip="Kendi parasıyla kârı, bugünkü (satılanda satış günündeki) kurla", **f0), U.col("fx", "Enflasyon, kur" if u == "REEL" else "Altına karşı" if u == "ALTIN" else "Kurdan", "chg", tip=etki(u)[1], **f0),
                                                          U.col("dv", "Temettü", "chg", **f0), U.col("t", f"Toplam, {un}", "chg", tip="Satılmış payların kârı dahil", **f0), U.col("own", "Kendi parasıyla", "pct", dec=1, tip="Eldeki payların maliyete göre getirisi, hissenin kendi parasıyla ve temettüsüz"), U.col("r", {"TRY": "TL ile", "USD": "Dolarla", "EUR": "Avroyla", "ALTIN": "Altınla", "REEL": "Bugünkü TL ile" if ev.ev().bist else "Bugünkü alım gücüyle"}.get(u) or f"{u} ile", "pct", dec=1)],
                         rows, limit=16, search=False, foot={"code": "Toplam", "px": px, "fx": fx, "dv": dv, "t": px + fx + dv}, id="kaynak"), w=(1, 1.9))


def _why(a: dict, k: str) -> List[dict]:
    """XU100 ile farkın kaynakları."""
    src, tot = a["src"], a["tot"]
    al_, pk = sum(s.alloc for s in src), sum(s.pick for s in src)
    parts = [("Sektör dağılımı", al_), ("Hisse seçimi", pk), ("Endeks dışı varlıklar", a["off"]), ("Temettü", a["div"]), ("Ayrıştırılamayan", a["rest"])]
    best = max(parts[:4], key=lambda z: abs(z[1]))
    rows = [{"n": s.name, "w": s.w or None, "wb": s.wb or None, "r": s.r, "rb": s.rb, "alloc": s.alloc, "pick": s.pick if s.w else None, "t": s.alloc + s.pick, "_cmd": f"SEKT {s.name}"} for s in src]
    rows += [{"n": "Endeks dışı varlıklar", "w": a["woff"], "t": a["off"]}, {"n": "Temettü geliri", "t": a["div"]}, {"n": "Ayrıştırılamayan", "t": a["rest"], "_s": "i1"}]
    head = f"Portföy {tr.pct(a['rp'], 1, True)}, XU100 {tr.pct(a['rb'], 1, True)}: fark {tr.fmt(tot, 1, True)} puan. En büyük kaynak {tr.lower(best[0])}, {tr.fmt(best[1], 1, True)} puan."
    if abs(a["rest"]) > max(0.3, abs(best[1]) / 2):
        head += f" Ayrıştırılamayan kısım {tr.fmt(a['rest'], 1, True)} puan: dökümü yaklaşık oku."
    note = ("Dağılım: sektörü endeksten az ya da çok tutmanın etkisi. Seçim: tuttuğun hisselerin sektör ortalamasından farkı. Endeks dışı: altın, fon, döviz ve nakdin XU100'den farkı. "
            "Endeksin geçmiş üyeleri yayımlanmadığı için sektör ağırlıkları endeksin günlük getirisinden kestirilir; kestirim payı ve gün içi alım satım son satırdadır.")
    return [U.row(U.bars(f"XU100 ile fark nereden geliyor: {since(a['start'])}, yüzde puan", [n for n, _ in parts], [{"name": "Puan", "v": [z for _, z in parts]}], f="n1", horiz=True, sign=True, note=head + (" Yalnız son iki yıl hesaplanabildi." if a["cut"] else "")),
                  U.table("Sektör sektör", [U.col("n", "Sektör"), U.col("w", "Sende", "pc", tip="Dönemin ortalama ağırlığı"), U.col("wb", "XU100", "pc"), U.col("r", "Senin getirin", "pct", dec=1, tip="Yalnız elinde olduğu günlerde"), U.col("rb", "Endekste", "pct", dec=1, tip="Sektörün XU100'de yer aldığı kestirilen hisselerinin getirisi, yalnız endekste oldukları günlerde; sektör endeksinin aynı dönemdeki getirisinden çok farklı olabilir"), U.col("alloc", "Dağılım", "pp"), U.col("pick", "Seçim", "pp"), U.col("t", "Toplam", "pp")],
                          rows, limit=14, search=False, foot={"n": "Fark", "t": tot, "alloc": al_, "pick": pk}, note=note), w=(1, 1.7))]


def _elsewhere(b, t, lv, u, o) -> dict:
    v, rows = t["v"][-1], []
    for k, n, x, _ in lv[1:]:
        s = pf.same_money(b, t, x)
        if s:
            rows.append({"n": n, "v": s, "d": v - s, "p": (v / s - 1) * 100 if s > 0 else None})
    rows.sort(key=lambda r: -r["v"])
    f = "n2" if u == "ALTIN" else "n0"
    return U.table("Aynı para başka yerde olsaydı", [U.col("n", ""), U.col("v", f"Bugünkü değeri, {im(u)}", f), U.col("d", "Sen", "chg", dec=2 if u == "ALTIN" else 0), U.col("p", "Fark", "pct", dec=1)], rows, nosort=True, search=False,
                   foot={"n": "Senin portföyün", "v": v}, note="Aynı günlerde aynı tutarların o araca girip çıktığı varsayılır. Faizde stopaj ve hesap ücreti yoktur; XU100 temettüyü içermez." if o.id == "XU100" else
                   "Aynı günlerde aynı tutarların o araca girip çıktığı varsayılır. Faiz merkez bankasının oranıdır, vergi ve hesap ücreti düşülmez; fonun temettüsü yeniden yatırılır." if o.tam else f"Aynı günlerde aynı tutarların o araca girip çıktığı varsayılır. Faiz merkez bankasının oranıdır, vergi ve hesap ücreti düşülmez; {o.ad} temettüyü içermez.")


def _risk(c, pid, b, t, env, u, o):
    y = int(c.opt("y", "Geçmiş", [("1", "1 yıl"), ("2", "2 yıl"), ("3", "3 yıl"), ("5", "5 yıl")], "2"))
    xs, base = risk.exposure(b, t, env)
    if base <= 0:
        raise NoData("Açık pozisyon yok", "Risk, eldeki varlıkların bugünkü ağırlıklarından hesaplanır.")
    risk.geared(xs, base)
    q = _olc(xs, base, env, u, o, y)
    H, n, G, w, r, m, mk, k, kb, sh, rate, why = (q[z] for z in ("H", "n", "G", "w", "r", "m", "mk", "k", "kb", "sh", "rate", "why"))
    xu, bm = o.id == "XU100", o.ad
    bx = risk.index(m)
    if not k:
        raise NoData("Risk hesabı için en az on günlük fiyat geçmişi gerekir")
    home = {x.sym: risk.home_beta(H, x.sym) for x in xs}
    a = sorted((abs(v) for v in w.values()), reverse=True)
    eff, (ind, m_, go), n_ = pfhukum.etkin(a), _ayri(xs), sum(1 for x in xs if x.kind != "NAKIT")
    real = stats.max_dd(t["d"], t["i"]) if len(t["d"]) > 2 else None
    own, un = ("TL", "TL") if u == "TRY" else (currency(u), im(u))
    fx = sum(v for s, v in w.items() if _tied(s, b) != own) * 100
    lose = base * k["var95"] / 100
    span = "Beş günlük getirilerin" if n > 1 else "Günlük getirilerin"
    day = stats.risk(H.days, risk.index(r), rate)["var95"] if n > 1 else None
    own_ = math.fsum(w[x.sym] * home[x.sym] for x in xs if home[x.sym] is not None)
    out = [U.tiles([("Oynaklık, yıllık", k["vol"], "pc", f"{bm} {tr.pct(kb['vol'], 1)}", "str", span + " standart sapması, yıllığa çevrilmiş"), ("Beta", k["beta"], "n2", ("XU100'e göre" if xu else f"kıyas: {bm}") + (f"; yabancı borsalara göre {tr.fmt(own_)}" if n > 1 and xu else ""), "str",
                     ("XU100 yüzde 1 oynadığında portföyün ortalama kaç yüzde oynadığı" + (". İkinci sayı: yabancı borsaların hepsi yüzde 1 oynarsa, kurlar sabitken, portföy kaç yüzde oynar" if n > 1 else "")) if xu else f"{bm} yüzde 1 oynadığında portföyün ortalama kaç yüzde oynadığı"),
                    ("Kötü bir gün (%95)", -k["var95"], "pct", money(-lose, u), "str", "Yirmi günde bir, kayıp bundan büyük olur. Geçmiş getirilerin dağılımından; riskteki değer (VaR)" + (". Beş günlük kayıptan bir güne indirgenmiştir" if n > 1 else "")), ("Çok kötü günlerin ortalaması", -k["es95"], "pct", money(-base * k["es95"] / 100, u), "str", "En kötü yüzde 5'lik günlerin ortalama kaybı (beklenen kayıp)"),
                    ("En sert düşüş", real["dd"] if real else None, "pct", f"{tr.day(real['peak'], False)} – {tr.day(real['low'])}" if real and real["dd"] < 0 else None, "str", "Portföyünün gerçekleşen zirveden dibe en büyük kaybı, para giriş çıkışından arındırılmış"), ("Sharpe", k["sharpe"], "n2", f"{bm} {tr.fmt(kb['sharpe'])}", "str", f"Risksiz faizin üstündeki getiri ÷ oynaklık. {why}"),
                    ("Etkin varlık sayısı", eff, "n1", f"{n_} varlıktan, ağırlıklara göre", "str", "Ağırlıklar eşit olsaydı aynı yoğunluğu verecek varlık sayısı. Varlıkların birlikte hareket edip etmediğine bakmaz"),
                    ("Bağımsız varlık karşılığı", ind, "n1", f"{m_} varlıktan, birlikte harekete göre", "str", "Bağlar hesaba katılınca kaç bağımsız varlığa denk: n² ÷ korelasyonların kareleri toplamı. Etkin varlık sayısından küçükse varlıkların çoğu aynı anda düşüyor demektir", go) if m_ else None,
                    ("Döviz ve altına bağlı" if u == "TRY" else "Başka paralara ve altına bağlı", fx, "pc", None, None, "Değeri TL dışı bir birimle belirlenen payın oranı" if u == "TRY" else f"Değeri {u} dışındaki bir birimle belirlenen payın oranı")])]
    head = [f"En büyük pozisyon: {xs[0].name if xs[0].kind == 'NAKIT' else xs[0].code}, {tr.pct(abs(w[xs[0].sym]) * 100, 0)}"] + ([f"İlk üç pozisyonun payı: {tr.pct(sum(a[:3]) * 100, 0)}"] if len(a) > 3 else [])
    big = max(sh, key=lambda s: sh[s]) if sh else None
    if big:
        head.append(f"En çok risk taşıyan: {next(x.code for x in xs if x.sym == big)}, toplam riskin {tr.pct(sh[big], 0)} kadarı")
    out.append(U.note(". ".join(head) + ".", "info"))
    if n > 1:
        out.append(U.note(apart(xs, "oynaklık, beta, ilişki ve kötü gün") + f" Günlük getiriyle ölçülseydi kötü gün {tr.pct(-day, 2)} görünürdü.", "info"))
    dx, lost = [x for x in xs if x.kind in ("FUT", "OPT")], [x.code for x in xs if x.kind == "OPT" and not x.o or x.kind == "FUT" and not risk.under(x.sym)[0]]
    if lost:
        out.append(U.note(f"{', '.join(lost[:5])}: dayanağının fiyatı ya da oynaklığı bilinmediği için riski ölçülmedi, sıfır sayıldı.", "warn"))
    try:
        liq = hisse.liquidity() if any(x.kind == "EQ" for x in xs) else {}
    except (UserError, FetchError):                                    # fiyat geçmişi henüz iniyorsa yalnız çıkış süresi boş kalır
        liq = {}
    rows, gr, un_now = [], risk.mix(w, G), env.unit(u, env.today) or 0
    for x in xs:
        z = H.r[x.sym]
        q = risk.measure(H.days, z, m, rate, n) if any(z) else {}
        adv = (liq.get(x.code) or {}).get("v20") if x.kind == "EQ" else _turnover(x, env) if x.kind in pf.ABROAD else None
        d = hisse.exit_days(abs(x.e), adv * un_now if adv else None, 20)
        f, hb = H.fill.get(x.sym), home[x.sym]
        rows.append({"code": coded(x), "name": x.name, "w": w[x.sym] * 100, "sh": sh.get(x.sym), "vol": q.get("vol"), "beta": q.get("beta") if hb is None else U.cell(hb, f"{risk.home(x.sym)[1]} endeksine göre, ikisi de {x.ccy} ile"), "cor": stats.corr(G.r[x.sym], gr) if any(z) else None, "dd": q.get("maxdd"),
                     "worst": q.get("worst"), "liq": d, "f": U.cell(f"{f[0]} gün", f"Kendi fiyatı olmayan günler {f[1] or 'hareketsiz sayılarak'} {'ile ' if f[1] else ''}dolduruldu", "warn") if f else None})
    far = _abroad(b)
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("w", "Ağırlık", "pc"), U.col("sh", "Riskteki payı", "bar", dec=1, tip="Portföy oynaklığının bu varlıktan gelen yüzdesi. Ağırlığından büyükse payından fazla risk taşıyor, eksiyse riski azaltıyor"), U.col("vol", "Oynaklık", "pc"), U.col("beta", "Beta", "n2", tip="XU100'e göre; yabancı hissede kendi borsasının ana endeksine göre, kendi parasıyla" if far and xu else "Hissenin kendi borsasının ana endeksine göre, kendi parasıyla" if far else None),
            U.col("cor", "Portföyle ilişki", "n2", tip=span + " korelasyonu"), U.col("dd", "En sert düşüş", "pct", dec=1), U.col("worst", "En kötü gün", "pct", dec=1)]
    slow = max((r_["liq"] or 0 for r_ in rows), default=0)
    if slow >= 0.5:
        cols.append(U.col("liq", "Çıkış, gün", "n1", tip="Günlük ortalama hacmin yüzde 20'siyle satılırsa kaç günde biter"))
    out.append(U.table("Risk nereden geliyor", cols + ([U.col("f", "Doldurulan")] if H.fill else []), rows, sort=["sh", -1], search=False,
                       note=f"Son {y} yılın getirileri ve bugünkü ağırlıklarla" + (f", {own if u == 'TRY' else u} ile; temettü dahil." if far else ".") + (" Hisselerin hepsi, günlük hacmin beşte birini aşmadan aynı gün satılabilir." if slow < 0.5 and any(r_["liq"] for r_ in rows) else "")
                       + (" Vadelide ağırlık sözleşmenin büyüklüğü" + (", opsiyonda dayanağın delta karşılığıdır; büyük hareketlerde opsiyona ne olacağını STRS yeniden fiyatlayarak gösterir." if any(x.o for x in dx) else "dür.") + " Riskleri dayanağın geçmişinden ölçülür." if dx else "")))
    dd = [x for x in stats.drawdown(t["i"])]
    bb = pf.bench(o.id, t["d"], u, env)
    vs, vb = reg.vol_close(risk.index(gr), 60), reg.vol_close(risk.index(G.r[mk]), 60)
    out.append(U.row(U.line("Zirveden düşüş, %", [U.series("Portföy", *U.thin(t["d"], dd, 700), kind="area", color=1)] + ([U.series(bm, *U.thin(t["d"], stats.drawdown(bb), 700), color=2)] if all(bb) else []), f="n1", h=220, id="dusus", note="Portföyün gerçek geçmişi."),
                     U.line("60 günlük oynaklık, yıllık %", [U.series("Bugünkü ağırlıklarla portföy", G.days, vs, color=1), U.series(bm, G.days, vb, color=2)], f="n1", h=220, id="oynaklik")))
    big_ = [x for x in xs if any(H.r[x.sym])][:12]
    if len(big_) > 2:
        cm = [[stats.corr(G.r[p.sym], G.r[q.sym]) for q in big_] for p in big_]
        at = {d: i for i, d in enumerate(H.days)}
        bad = [{"n": nm, "a": s, "b": e, "g": g, "x": (bx[at[e]] / bx[at[s]] - 1) * 100} for nm, z in (("1 gün", 1), ("10 gün", 10), ("60 gün", 60)) for s, e, g in risk.worst(H.days, r, z)]
        out.append(U.row(U.heat("Birlikte hareket (korelasyon)", [x.code for x in big_], [x.code for x in big_], cm, f="n2", scale="div", lo=-1, hi=1, note="1: hep aynı yönde." + (f" Beş günlük getirilerden, {un if u == 'TRY' else u} ile." if n > 1 else " Kripto ve altın BIST'ten sonra da işlem gördüğü için ilişkileri olduğundan düşük görünür." if any(x.kind in ("CRY", "CMD") for x in big_) and u == "TRY" else "")),
                         U.table("Bugünkü ağırlıklarla en kötü dönemler", [U.col("n", "Süre"), U.col("a", "Başlangıç", "date"), U.col("b", "Bitiş", "date"), U.col("g", "Portföy", "pct"), U.col("x", bm, "pct")], bad, nosort=True, search=False, csv=False), w=(1.4, 1)))
    out.append(U.tiles([("Stres testi", "STRS", "str", "2018, 2020, 2021… yeniden yaşansa", "str", None, f"STRS pf={pid}"), ("Monte Carlo", "MC", "str", "önümüzdeki yılların olası bandı", "str", None, f"MC pf={pid}"), ("Ağırlık önerisi", "OPT", "str", "aynı varlıklarla daha düşük risk", "str", None, f"OPT pf={pid}")]
                       + ([("Korelasyon", "CORR", "str", "hangileri birlikte hareket ediyor", "str", None, go)] if go else [])))
    return out


def _turnover(x, env) -> Optional[float]:
    """Yabancı hissenin günlük ortalama işlem tutarı, TL."""
    r = inst.get(x.sym)
    b = borsa.of(r)
    v = (yurtdisi.snap(b.id)[1].get(r["code"]) or {}).get("val20") if b else None
    return v * (env.rate(x.ccy, env.today) or 0) if v else None


def _dividends(c, pid, b, t, env, u, o):
    today, f = cal.today(), "n2" if u == "ALTIN" else "n0"
    un = im(u)
    k12 = [x for x in b.divs if x["d"] > ago(days=365)]
    v = t["v"][-1]
    rows, est_all, ann_all = [], 0.0, 0.0
    un_now = env.unit(u, today) or 0
    for s, p in b.pos.items():
        mine = [x for x in b.divs if x["sym"] == s]
        est, ann = 0.0, 0.0
        if s.startswith("EQ:") and p.qty > pf.EPS:
            est = sum((x["net"] or x["gross"] * 0.85) for x in metrics.dividends(p.a["code"], ago(days=365) + 1, today)) * p.qty * un_now
            ann = sum((e["cash_net"] or (e["cash"] or 0) * 0.85) for e in ca.events(p.a["code"]) if e["d"] > today and e["cash"]) * p.qty * un_now
        elif p.a["kind"] in pf.ABROAD and p.qty > pf.EPS:
            ok, last = {e["d"] for e in env.actions(s) if e["cash"]}, [x for x in mine if x["auto"] and x["gross"] and x["d"] > ago(days=365)]
            cut = 1 - sum(x["net"] for x in last) / sum(x["gross"] for x in last) if last else pf.conf(pid or pf.portfolios()[0]["id"])["wht"].get(p.a["tax"], 0.0) / 100
            est = sum(v for d, v in yurtdisi.dividends(inst.iid(s) or 0) if d in ok and ago(days=365) < d <= today) * p.qty * (1 - cut) * (env.rate(p.a["ccy"], today) or 0) * un_now
        elif p.a["kind"] in pf.PAPER and p.qty > pf.EPS:
            es = [e for e in kupon.ahead(s) if e["typ"] == "KUPON" and e["x"]]
            k = p.qty * p.a["mult"] * (env.rate(p.a["ccy"], today) or 0) * un_now * (1 - (settings.get("bond_tax") if p.a["kind"] == "BOND" else 0) / 100)
            est, ann = sum(e["x"] for e in es) * k, sum(e["x"] for e in es[:1] if e["sure"]) * k
        if not mine and not est and not ann:
            continue
        x, cost = t["sym"].get(s, [0])[-1], p.cost(4)
        y1 = sum(z["net"] for z in mine if z["d"] > ago(days=365))
        est_all, ann_all = est_all + est, ann_all + ann
        rows.append({"code": U.cell(p.a["code"], sym=s, cmd=_income(s)), "name": _cut(p.a["name"], 34), "y1": y1 or None, "all": sum(z["net"] for z in mine) or None, "yc": y1 / cost * 100 if cost > 0 and p.qty > pf.EPS and y1 else None, "yv": est / x * 100 if x > 0 and est else None, "est": est or None, "ann": ann or None, "last": max((z["d"] for z in mine), default=None)})
    if not rows:
        return U.text("Temettü ve kupon yok", "Portföyündeki hisseler, tuttuğun süre içinde temettü dağıtmadı ve son 12 ayda dağıtılmış ya da açıklanmış temettüleri de yok. Kupon ödeyen tahvil de yok.")
    s12, allt, cost = sum(x["net"] for x in k12), sum(x["net"] for x in b.divs), sum(p.cost(4) for p in b.pos.values())
    rows.sort(key=lambda r: -(r["est"] or 0))
    cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("y1", f"Son 12 ay, {un}", f), U.col("all", "Toplam", f), U.col("yc", "Maliyete göre", "pc", tip="Son 12 ayda aldığın net temettü ve kupon ÷ bugünkü pozisyonun maliyeti"), U.col("yv", "Fiyata göre", "pc", tip="Hissede son 12 ayda dağıtılan, tahvilde önümüzdeki 12 ayda ödenecek net tutar ÷ bugünkü değer"),
            U.col("ann", "Tarihi belli", f, tip="Tarihi ve tutarı kesinleşmiş, henüz ödenmemiş temettü ya da sıradaki kupon"), U.col("est", "Önümüzdeki 12 ay", f, tip="Hissede: son 12 ayda hisse başına dağıtılan × bugünkü adet, geçen yılki gibi olursa. Tahvilde: sıradaki kuponlar"), U.col("last", "Son ödeme", "date")]
    out = [U.tiles([("Son 12 ay, net", s12, f, un), ("Toplam", allt, f, since(b.divs[0]["d"]) if b.divs else None, "str"), ("Maliyete göre verim", s12 / cost * 100 if cost > 0 else None, "pc", None, None, "Son 12 ayın net temettüsü ve kuponu ÷ eldekilerin maliyeti"), ("Portföy değerine göre", s12 / v * 100 if v > 0 else None, "pc"),
                    ("Açıklanmış, ödenmemiş", ann_all or None, f, "tarihi ve tutarı belli" if ann_all else "yaklaşan ödeme yok", "str"), ("Gelecek 12 ay, tahmin", est_all or None, f, "geçen yılki dağıtım yinelenirse", "str", "Şirketler dağıtımı değiştirebilir ya da hiç yapmayabilir. Tahvilde sıradaki kuponlar alınır")]),
           U.table("Varlık varlık", cols, rows, sort=["est", -1], search=False, foot={"code": "Toplam", "y1": s12, "all": allt, "ann": ann_all or None, "est": est_all or None})]
    ys = sorted({x["d"] // 10000 for x in b.divs})
    if ys:
        m = [[sum(x["net"] for x in b.divs if x["d"] // 100 == y * 100 + k + 1) or None for k in range(12)] for y in ys]
        out.append(U.row(U.bars(f"Yıllara göre net gelir, {un}", [str(y) for y in ys], [{"name": "Net temettü ve kupon", "v": [sum(z or 0 for z in r) for r in m]}], f=f), U.heat("Hangi ay ne geldi", ys[::-1], list(tr.AY), m[::-1], f=f, scale="seq")))
    pay: Dict[tuple, dict] = {}
    for x in b.divs[::-1]:                                             # aynı hisse iki portföyde olabilir
        q = pay.setdefault((x["d"], x["sym"], x["auto"]), {"d": x["d"], "code": U.cell(b.pos[x["sym"]].a["code"], sym=x["sym"], cmd=_income(x["sym"])), "qty": 0, "per": x["per"] or None, "ccy": pf.money(b.pos[x["sym"]].a["ccy"]), "g": 0.0, "n": 0.0, "o": 0.0, "src": U.cell("kendiliğinden", "Yahoo'nun temettü kaydından" if x["sym"].split(":")[0] in pf.ABROAD else "Bülten kaydından") if x["auto"] else U.cell("senin kaydın", cmd=f"ISL id={x['tx']}" if x["tx"] else "")})
        q["qty"], q["g"], q["n"], q["o"] = q["qty"] + (x["qty"] or 0), q["g"] + x["gross"], q["n"] + x["net"], q["o"] + (0 if x["sym"].startswith("BOND:") else x["own"])
    ls = [dict(q, qty=q["qty"] or None, per=q["per"] or (q["o"] / q["qty"] if q["o"] and q["qty"] else None)) for q in pay.values()]          # kendi kaydında yalnız tutar vardır
    far = any(x["sym"].split(":")[0] in pf.ABROAD for x in b.divs)
    out.append(U.table("Ödemeler", [U.col("d", "Tarih", "date", al="l"), U.col("code", "Kod", "sym"), U.col("qty", "Adet", "n0"), U.col("per", "Birim başına", "n24", tip="BIST hissesinde pay başına net, yabancı hissede brüt temettü; tahvilde 100 nominal için brüt kupon. Kendi yazdığın kayıtta tutar ÷ adet. Varlığın kendi parasıyla")] + ([U.col("ccy", "Para")] if any(q["ccy"] != "TL" for q in ls) else []) + [U.col("g", f"Brüt, {un}", f), U.col("n", f"Net, {un}", f), U.col("src", "Kaynak")], ls, limit=40,
                       note="Tarih, hak kullanım ya da kupon günüdür; temettü birkaç gün sonra, yabancı hissede birkaç hafta sonra yatar. BIST hissesinde net tutar stopaj düşülmüş hâlidir (gerçek kişi, tam mükellef)." + (" Yabancı hissede kesinti ülkeye göre değişir: Ayarlar'a oranını yazdığın ülkede o düşülür, yazmadığında tutar brüttür." if far else "") + (f" Tahvil kuponunda stopaj %{tr.fmt(settings.get('bond_tax'), 1)} sayılır; oranı `AYAR varsayılanlar` bölümünde değiştirebilirsin." if any(x["sym"].startswith("BOND:") for x in b.divs) else "")))
    return out


def _income(s: str) -> str:
    """Gelir satırının açtığı ekran: hissede temettü geçmişi, tahvilde işlemler."""
    f = REG.get("DVD")
    return f"{s} {'DVD' if f and s.split(':')[0] in (f.kinds or ()) + (f.opt or ()) else 'ISL'}"


def _kat(win: Sequence[float], lose: Sequence[float], un: str) -> tuple:
    """Ortalama kazanç ÷ ortalama kayıp kutusu: değer, biçim, alt yazı. Başa baş kapanan satışa bölünce çıkan “6.429x” yazılmaz."""
    if not win or not lose:
        return None, "x", "zararla kapanan yok" if win else "kârla kapanan yok"
    a, b = stats.mean(win), -stats.mean(lose)
    t = f"{tr.fmt(a, 0)} / {tr.fmt(-b, 0)} {un}"
    return (None, "x", ("kayıp" if a > b else "kazanç") + f" çok küçük: {t}") if not 0.01 <= a / b <= 100 else (a / b, "x", t)


def _sales(c, pid, b, t, env, u, o):
    if not b.sales:
        return U.text("Satış yok", "Bu portföyde henüz satış yapılmamış. Satış ekledikçe burada her birinin kârı, elde tutma süresi ve satıştan sonra fiyatın ne yaptığı görünür.")
    un, f0 = im(u), {"dec": 2 if u == "ALTIN" else 0}
    far = any(abs(x.get("fx") or 0) >= 1 for x in b.sales)
    rows = []
    for x in b.sales[::-1]:
        a = b.pos[x["sym"]].a
        q, after = env.quote(x["sym"]), None
        if x["px"] and q["px"] and x["what"] == "Satış" and a["kind"] not in ("FUT", "OPT"):
            k = math.prod(f for d, f in env.exdays(x["sym"]) if d > x["d"])
            for d, z in b.splits.get(x["sym"], []):
                k /= z if d > x["d"] else 1.0
            after = (q["px"] / (x["px"] * k) - 1) * 100
        rows.append({"d": x["d"], "code": U.cell(a["code"], sym=x["sym"], cmd=f"{x['sym']} ISL"), "w": x["what"], "qty": x["qty"], "px": _px(x["px"], a["dec"]), "net": x["net"], "cost": x["cost"] or None, "pnl": x["pnl"], "fx": x.get("fx") or None, "ret": x["ret"], "days": x["days"], "after": after})
    pn = [x["pnl"] for x in b.sales]
    win, lose = [x for x in pn if x > 0], [x for x in pn if x < 0]
    aft = [r["after"] for r in rows if r["after"] is not None]
    dw = [x["days"] for x in b.sales if x["days"] is not None and x["pnl"] > 0]
    dl = [x["days"] for x in b.sales if x["days"] is not None and x["pnl"] < 0]
    ys: Dict[int, float] = {}
    for x in b.sales:
        ys[x["d"] // 10000] = ys.get(x["d"] // 10000, 0.0) + x["pnl"]
    out = [U.tiles([("Gerçekleşen kâr", sum(pn), "chg", f"{un} · {len(pn)} satış"), ("Kârla kapanan", len(win) / len(pn) * 100, "pc", f"{len(win)} kârlı, {len(lose)} zararlı"), ("Ortalama kazanç ÷ kayıp", *_kat(win, lose, un), "str", "1'in altındaysa kazançlar küçük, kayıplar büyük"),
                    ("Elde tutma, kârlı / zararlı", f"{tr.fmt(stats.mean(dw), 0) if dw else '–'} / {tr.fmt(stats.mean(dl), 0) if dl else '–'} gün", "str", None, None, "Zararlılar daha uzun tutulmuşsa kaybı kabullenmek gecikiyor demektir"), ("Satıştan sonra, medyan", stats.median(aft) if aft else None, "pct", "fiyatın bugüne değişimi", "str", "Artı: sattıktan sonra yükselmiş. Bölünme ve temettü arındırılmış")]),
           U.table("Satışlar", [U.col("d", "Tarih", "date", al="l"), U.col("code", "Kod", "sym"), U.col("w", "İşlem"), U.col("qty", "Adet", "n0"), U.col("px", "Fiyat", "px"), U.col("net", f"Net tutar, {un}", "n2" if u == "ALTIN" else "n0"), U.col("cost", "Maliyet", "n2" if u == "ALTIN" else "n0"), U.col("pnl", "Kâr", "chg", **f0)] + ([U.col("fx", "Kurdan", "chg", tip="Kârın, varlığın parasının değer kazanıp kaybetmesinden gelen kısmı", **f0)] if far else []) + [U.col("ret", "Getiri", "pct", dec=1), U.col("days", "Elde", "days"), U.col("after", "Satıştan sonra", "pct", dec=1, tip="Satış fiyatından bugüne; bölünme ve temettü arındırılmış")],
                   rows, limit=60, foot={"d": None, "code": "Toplam", "net": sum(x["net"] for x in b.sales), "cost": sum(x["cost"] for x in b.sales), "pnl": sum(pn), "fx": sum(x.get("fx") or 0 for x in b.sales) if far else None}, note=f"Maliyet yöntemi: {'ilk giren ilk çıkar' if b.method == 'fifo' else 'ağırlıklı ortalama'}. Kâr, her tutarın kendi gününün kuruyla {soz(u)} bazında hesaplanmıştır.")]
    if len(ys) > 1:
        k = sorted(ys)
        out.append(U.bars(f"Yıllara göre gerçekleşen kâr, {un}", [str(y) for y in k], [{"name": "Kâr", "v": [ys[y] for y in k]}], f="n0", sign=True, h=170))
    return out


def _settings(pid: int, ps: Sequence[dict]):
    out, ts = [], pf.txs()
    for p in ps:
        if pid and p["id"] != pid:
            continue
        q = pf.conf(p["id"])
        out.append(U.form("pf_save", [{"id": "id", "type": "hidden", "value": p["id"]}, {"id": "name", "label": "Adı", "value": p["name"], "w": 180},
                                      {"id": "m", "label": "Maliyet yöntemi", "type": "select", "options": [["ort", "Ağırlıklı ortalama"], ["fifo", "İlk giren ilk çıkar"]], "value": q["m"]},
                                      {"id": "cash", "label": "Nakit", "type": "select", "options": [["oto", "Para girişi yazılmışsa izle"], ["acik", "Her zaman izle"], ["kapali", "İzleme"]], "value": q["cash"]},
                                      {"id": "div", "label": "Temettüyü kendiliğinden ekle", "type": "check", "value": q["div"]}, {"id": "wht", "label": "Yurt dışı temettü kesintisi, %", "value": pf.cuts_text(q["wht"]), "hint": "boşsa brüt; örnek: ABD 20, Almanya 26,375", "w": 270}, {"id": "note", "label": "Not", "value": p["note"] or "", "w": 260}], "Kaydet", p["name"], id=f"pf{p['id']}",
                          note="Kendi yazdığın temettü kaydı varsa o kullanılır, çift sayılmaz. Yurt dışı kesintisi, o ülkenin borsasındaki hisselerin temettüsünden senden kesilen orandır; aracı kurumunun ekstresinde yazar. Avrupa'daki fonda borsanın değil fonun kurulduğu ülkenin (çoğu İrlanda) oranı geçerlidir. Vergi hesabında aracı kurumlar ilk giren ilk çıkar yöntemini kullanır; ortalama ise ekstredeki “maliyet” ile aynıdır."))
    out.append(U.row(U.table("Portföyler", [U.col("n", "Ad"), U.col("c", "İşlem", "int"), U.col("d", "Açılış", "date"), U.col("x", "")], [{"n": U.cell(p["name"], cmd=f"PORT pf={p['id']}"), "c": p["n"], "d": min((t["d"] for t in ts if t["pf"] == p["id"]), default=None), "x": " ", "_act": [{"label": "Sil", "do": "pf_del", "body": {"id": p["id"]}, "ask": f"{p['n']} işlemle silinsin mi?"}]} for p in ps], search=False, csv=False, nosort=True),
                     U.form("pf_new", [{"id": "name", "label": "Adı", "w": 180}], "Aç", "Yeni portföy")))
    syms = sorted({t["sym"] for t in ts if t["sym"]})
    own = [s for s in syms if s.split(":")[0] in ("OZEL", "BOND", "EUB")] + [s for s in syms if s.split(":")[0] not in ("OZEL", "BOND", "EUB") and pf.manual(s)]
    if own:
        rows = []
        for s in own:
            a = pf.asset(s)
            rows += [{"code": a["code"], "n": a["name"], "d": d, "px": v, "x": " ", "_act": [{"label": "Sil", "do": "pf_price", "body": {"sym": s, "d": d, "px": ""}, "ask": "Silinsin mi?"}]} for d, v in pf.manual(s)[::-1]] or [{"code": a["code"], "n": a["name"], "d": None, "px": U.cell(None, "Fiyat girilmemiş; işlem fiyatı kullanılıyor"), "x": " "}]
        out.append(U.row(U.table("Elle girilen fiyatlar", [U.col("code", "Kod"), U.col("n", "Ad"), U.col("d", "Tarih", "date"), U.col("px", "Fiyat", "px"), U.col("x", "")], rows, search=False),
                         U.form("pf_price", [{"id": "sym", "label": "Varlık", "type": "select", "options": [[s, pf.asset(s)["name"]] for s in own]}, {"id": "d", "label": "Tarih", "type": "date", "value": cal.today()}, {"id": "px", "label": "Fiyat", "type": "num", "w": 100}], "Kaydet", "Fiyat gir", note="Fiyatı izlenmeyen varlıkların değeri son girdiğin fiyatla hesaplanır.")))
    return out


@action("pf_new")
def pf_new(b):
    nm = str(b.get("name") or "").strip()[:40]
    if not nm:
        raise UserError("Portföyün adını yaz")
    if udb.val("SELECT 1 FROM pf WHERE name=?", nm):
        raise UserError(f"“{nm}” adında bir portföy var", 409)
    i = udb.ex("INSERT INTO pf(name,ccy,note,created) VALUES(?,'TRY','',?)", nm, time.time())
    pf.clear()
    return {"msg": f"{nm} açıldı", "open": f"ISL pf={i}"}


@action("pf_save")
def pf_save(b):
    i, nm = int(b.get("id") or 0), str(b.get("name") or "").strip()[:40]
    if not udb.val("SELECT 1 FROM pf WHERE id=?", i):
        raise UserError("Portföy bulunamadı", 404)
    if not nm:
        raise UserError("Portföyün adı boş olamaz")
    if udb.val("SELECT 1 FROM pf WHERE name=? AND id<>?", nm, i):
        raise UserError(f"“{nm}” adında bir portföy var", 409)
    if b.get("m") not in ("ort", "fifo") or b.get("cash") not in ("oto", "acik", "kapali"):
        raise UserError("Ayar değeri tanınmıyor")
    wht = pf.cuts(str(b["wht"])) if "wht" in b else pf.conf(i)["wht"]
    udb.ex("UPDATE pf SET name=?, note=? WHERE id=?", nm, str(b.get("note") or "").strip()[:300], i)
    settings.put(f"pf.{i}", {"m": b["m"], "div": bool(b.get("div")), "cash": b["cash"], **({"wht": wht} if wht else {})})
    pf.clear()
    return {"msg": "Kaydedildi"}


@action("pf_del")
def pf_del(b):
    i = int(b.get("id") or 0)
    nm = udb.val("SELECT name FROM pf WHERE id=?", i)
    if nm is None:
        raise UserError("Portföy bulunamadı", 404)
    f = before_delete() if udb.val("SELECT 1 FROM tx WHERE pf=? LIMIT 1", i) else ""
    with udb.tx() as x:
        x.execute("DELETE FROM tx WHERE pf=?", (i,))
        x.execute("DELETE FROM pf WHERE id=?", (i,))
        x.execute("DELETE FROM kv WHERE k=?", (f"pf.{i}",))
    pf.clear()
    return {"msg": f"{nm} silindi." + (f" {_back(f)}" if f else ""), "open": "PORT"}


@action("pf_price")
def pf_price(b):
    s, v = str(b.get("sym") or ""), pf.num(b.get("px"))
    if not udb.val("SELECT 1 FROM tx WHERE sym=? LIMIT 1", s):
        raise UserError("Bu varlık portföyde yok", 404)
    try:
        d = pf.day_of(b.get("d") or "")
    except ValueError:
        raise UserError("Tarih gerekli")
    if d > cal.today():
        raise UserError("Tarih gelecekte")
    if b.get("px") not in (None, "") and (v is None or v <= 0):
        raise UserError("Fiyat sıfırdan büyük bir sayı olmalı")
    pf.set_manual(s, d, v)
    return {"msg": "Fiyat kaydedildi" if v else "Fiyat silindi"}


# --- ISL ------------------------------------------------------------------------------------------------------------------
SHORT = [("AL", "Alış"), ("SAT", "Satış"), ("TEMETTU", "Temettü"), ("PARA_GIR", "Para girişi"), ("PARA_CIK", "Para çıkışı"), ("FAIZ", "Faiz"), ("MASRAF", "Masraf"), ("BEDELLI", "Bedelli kullanımı"), ("RUCHAN", "Rüçhan satışı"), ("VIRMAN_GIR", "Virman girişi"), ("VIRMAN_CIK", "Virman çıkışı"), ("BOLUNME", "Bölünme (elle)"), ("KUR_GIR", "Döviz çevirme, alınan"), ("KUR_CIK", "Döviz çevirme, verilen")]
PAPER = {"AL": "Fiyat, 100 nominal için ödediğin toplam tutardır: işlemiş faiz ve varsa enflasyon farkı dahil. Örnek: 100.000 nominal için 108.500 TL ödediysen adet 100.000, fiyat 108,50. Kuponlar ve vade sonundaki geri ödeme kendiliğinden eklenir.", "SAT": "Fiyat, 100 nominal için eline geçen toplam tutardır (işlemiş faiz dahil). Vade sonunda geri ödeme kendiliğinden eklenir.",
         "FAIZ": "Kuponlar bülten kaydından kendiliğinden gelir. Hesabına yatan tutar farklıysa buraya net tutarı yaz; o kupon için seninki kullanılır."}
HELP = {"AL": "Fiyatı o günkü hâliyle ve hissenin kendi parasıyla yaz: SAP.DE avro, 7203.T yen, SHEL.L sterlin. Sonradan olan bedelsiz ve bölünmeyi program uygular.", "SAT": "", "TEMETTU": "Temettüler kendiliğinden gelir; yabancı hissede kesinti düşülmemiş (brüt) olarak. Hesabına yatan tutar farklıysa buraya net tutarı hissenin kendi parasıyla yaz; o temettü için seninki kullanılır.",
        "PARA_GIR": "İlk para girişiyle birlikte hesaptaki nakit izlenmeye başlar.", "PARA_CIK": "", "FAIZ": "Hesaptaki paranın getirisi. Vergi yazarsan düşülür.", "MASRAF": "Saklama ücreti, hesap işletim ücreti gibi.", "BEDELLI": "Rüçhan hakkını kullandıysan: aldığın yeni pay adedi ve pay başına ödediğin bedel (çoğunlukla 1 TL).",
        "RUCHAN": "Rüçhan hakkını borsada sattıysan eline geçen net tutar.", "VIRMAN_GIR": "Başka kurumdan gelen pay: fiyat olarak eski maliyetini yaz.", "VIRMAN_CIK": "Başka kuruma giden pay; satış sayılmaz.", "BOLUNME": "Kaynağın bilmediği bölünme için: 1 pay 10 pay olduysa 10 yaz. BIST, ABD ve dünya hisselerinde kendiliğinden uygulanır; yazarsan o bölünme için seninki kullanılır.",
        "KUR_GIR": "Hesabında döviz çevirdiysen eline geçen para. Verdiğin parayı “Döviz çevirme, verilen” ile ayrıca yaz; yatırdığın tutar değişmez.", "KUR_CIK": "Hesabında döviz çevirdiysen verdiğin para. Eline geçen parayı “Döviz çevirme, alınan” ile ayrıca yaz."}


@fn("ISL", "İşlemler", "Kişisel", opt=HOLD, alias=("ISLEM", "TX"), topics=("user", "eod"), refresh=60, desc="Alış, satış, temettü, para girişi; toplu yapıştırma ve kendiliğinden uygulanan bedelsizler", ex="THYAO ISL")
@strict
def isl(c):
    i = int(c.p.get("id") or 0) if str(c.p.get("id") or "").isdigit() else 0
    old = udb.row("SELECT * FROM tx WHERE id=?", i) if i else None
    if old:
        c.p["pf"] = str(old["pf"])
    s = None if c.r or not c.args else c.args[0] if c.args[0].split(":")[0] in ("FUT", "OPT", "BOND", "OZEL") else pf.deriv(c.args[0])
    if s:                                                              # sembol listesinde olmayan ama portföyde tutulabilenler
        c.args.pop(0)
        c.sym = s
        c.code = pf.asset(c.sym)["code"]
        c.title = f"{c.code} işlemleri"
    pid, ps = pick(c)
    v = c.opt("v", "", [("l", "İşlemler"), ("c", "Toplu ekle"), ("o", "Kendiliğinden")], "l")
    if v == "c":
        return _paste(c, pid, ps)
    if v == "o":
        return _auto(c, pid, ps)
    k = c.opt("t", "Yeni işlem", SHORT, old["typ"] if old and old["typ"] in pf.TYPES else "AL", kind="select")
    bad = pf.broken(pid)
    x = next((x for x in bad if old and x["id"] == i), None)
    say = "" if not x else "Veri inince kendiliğinden girer." if x["wait"] else ("" if old["typ"] in pf.TYPES else "Doğru işlem türünü yukarıdan seç. ") + "Düzeltip kaydet ya da aşağıdaki tablodan sil."
    out = [U.note(f"{x['why']}. {say}", "warn", "Bu satır hesaba katılmıyor")] if x else []
    out += [_tx_form(c, k, pid, ps, old), U.custom("kisisel", {"form": "tx", "k": ",".join(x for x in pf.HOLD if x in inst.KINDS)})]
    if c.sym and not old:
        out += _one(c, pid)
    bad = [x for x in bad if not c.sym or x["sym"] == c.sym]
    if bad:
        out.append(_unread(bad, ps))
    out.append(_tx_table(c, pid, ps))
    return out


def _unread(bad: Sequence[dict], ps: Sequence[dict]) -> dict:
    """Hesaba girmeyen satırlar, değerleri yazıldığı gibi."""
    nm = {p["id"]: p["name"] for p in ps}
    raw = lambda v, n=30: None if v is None else tr.fmt(v, 0 if v == int(v) else 4) if isinstance(v, (int, float)) and abs(v) < 1e15 else str(v)[:n]
    rows = [{"d": tr.day(x["d"]) if pf.is_day(x["d"]) else str(x["d"])[:20], "typ": pf.TYPES.get(x["typ"]) or raw(x["typ"]), "sym": raw(x["sym"]), "qty": raw(x["qty"]), "px": raw(x["px"]), "amt": raw(x["amt"]), "note": raw(x["note"], 60), "pf": nm.get(x["pf"]), "why": U.cell(x["why"] + ("; veri bekleniyor" if x["wait"] else ""), c="warn" if x["wait"] else "down"), "ed": U.cell("Düzelt", cmd=f"ISL id={x['id']}"),
             "_act": [{"label": "Sil", "do": "tx_del", "body": {"id": x["id"]}, "ask": "Silinsin mi?"}]} for x in bad]
    return U.table(f"Hesaba katılmayan satırlar · {len(bad)}", [U.col("d", "Tarih"), U.col("typ", "İşlem"), U.col("sym", "Sembol"), U.col("qty", "Adet"), U.col("px", "Fiyat"), U.col("amt", "Tutar"), U.col("note", "Not")] + ([U.col("pf", "Portföy")] if len(ps) > 1 else []) + [U.col("why", "Neden", w="wide"), U.col("ed", "", csv=False)],
                   rows, limit=50, search=False, csv=False, nosort=True, id="okunmayan", note="Yarım yazılmış ya da programın daha yeni bir sürümünün eklediği satırlar. Portföyün değeri, kârı ve riski bunlar yokmuş gibi hesaplanır." + (" “Veri bekleniyor” yazan kayıtlar sağlamdır, silme: fiyat, kur ya da sözleşme bilgisi inince kendiliğinden girer." if any(x["wait"] for x in bad) else ""))


def _per(bps: float) -> str:
    v, unit = (bps / 10, "binde") if bps >= 10 else (bps, "on binde")
    return f"{unit} {tr.fmt(v, 0 if v == int(v) else 1)}"


def _sane(t: dict) -> dict:
    """Okunamayan alanları boşaltılmış satır: bozuk kayıt da formda açılıp düzeltilebilsin."""
    o = dict(t)
    for k in ("qty", "px", "fx", "fee", "tax", "amt"):
        o[k] = tr.num(o[k]) if isinstance(o[k], (int, float)) else None
    if not pf.is_day(o["d"]):
        o["d"] = ""
    return o


def _tx_form(c, k: str, pid: int, ps, old: Optional[dict]) -> dict:
    o = _sane(old) if old else {}
    g = lambda f, d=None: o.get(f) if o.get(f) not in (None, 0.0) else d
    sym = pf.label(o.get("sym")) if old else pf.label(c.sym) if c.sym else ""
    of = o.get("sym") or c.sym or ""
    paper = of.split(":")[0] in pf.PAPER
    F = [{"id": "typ", "type": "hidden", "value": k}, {"id": "d", "label": "Tarih", "type": "date", "value": o["d"] if old else int(c.p["d"]) if str(c.p.get("d") or "").isdigit() else cal.today()}]
    F.append({"id": "pf", "type": "hidden", "value": o["pf"]} if old and len(ps) < 2 else _pf_field(o.get("pf") or pid or _home(c.sym, ps), ps))
    if k in pf.SYM_T or k in ("FAIZ", "MASRAF"):
        F.append({"id": "sym", "label": "Sembol" if k in pf.SYM_T else "Sembol (varsa)", "type": "sym", "value": sym, "hint": "THYAO, SAP.DE", "w": 130})
    num = lambda id, label, val=None, hint="", w=90: {"id": id, "label": label, "type": "num", "value": val if val is not None else "", "hint": hint, "w": w}
    if k in pf.QTY_T:
        F.append(num("qty", "Bir pay kaç pay oldu" if k == "BOLUNME" else "Nominal" if paper else "Adet", g("qty") or pf.num(c.p.get("q"))))
    if k in pf.PX_T:
        F.append(num("px", {"VIRMAN_GIR": "Eski maliyet", "BEDELLI": "Bedel"}.get(k, "Fiyat, faiz dahil" if paper else "Fiyat"), g("px") or pf.num(c.p.get("x")), "1" if k == "BEDELLI" else ""))
    if k in pf.AMT_T or k == "TEMETTU":
        F.append(num("amt", "Net tutar" if k in ("TEMETTU", "RUCHAN") else "Tutar", g("amt") or (o["qty"] * o["px"] - (o.get("tax") or 0) if k == "TEMETTU" and o.get("qty") and o.get("px") else None), w=110))
    if k in pf.CASH_T or k in ("FAIZ", "MASRAF"):
        own = o.get("ccy") or (pf.asset(of)["ccy"] if of and k in ("FAIZ", "MASRAF") else "TRY")
        F.append({"id": "ccy", "label": "Para", "type": "select", "options": _currencies(own), "value": own})
    if k in ("AL", "SAT") or g("fee"):
        bps = settings.get("commission_bps") or 0
        F.append(num("fee", "Komisyon", o.get("fee") if old else None, f"boşsa {_per(bps)}", 165))
    if k in ("SAT", "FAIZ", "TEMETTU") or g("tax"):
        F.append(num("tax", "Vergi", g("tax"), "yoksa boş", 80))
    F.append(num("fx", "Kur (yabancı paraysa)", g("fx"), "boşsa o günün", 120))      # kisisel.js yalnız yabancı paralı sembolde gösterir ve o günün kuruyla doldurur
    F += [{"id": "note", "label": "Not", "value": o.get("note") or "", "w": 180}, {"id": "ok", "label": "Uyarıya rağmen kaydet", "type": "check", "value": False}]
    if old:
        F += [{"id": "id", "type": "hidden", "value": old["id"]}, {"id": "rev", "type": "hidden", "value": _rev(old), "keep": True}]
    title = f"{pf.TYPES[k]} düzelt" if old else f"{pf.TYPES[k]} ekle"
    return U.form("tx_save", F, "Kaydet" if old else "Ekle", title, id=f"tx{old['id']}-{k}" if old else f"tx-{k}-{sym}-{c.p.get('d') or ''}", note=(PAPER.get(k) if paper else None) or HELP[k])


def _currencies(own: str) -> List[List[str]]:
    """Hesapta tutulabilecek paralar: önce en çok kullanılanlar, sonra öteki borsalarınki."""
    top = ("TRY", "USD", "EUR", "GBP", "CHF", "JPY")
    return [[x, currency(x)] for x in (*top, *sorted({b.ccy for b in borsa.every() if pf.pair(b.ccy)} - set(top) | ({own} - set(top)), key=lambda x: tr.fold(currency(x))))]


@action("tx_info")
def tx_info(b):
    """Formda yazılan sembolün hangi borsada ve hangi parayla olduğu, o günün fiyatı ve kuru. Kayıt yapmaz. ccy: tutarı başka parayla yazılan formda seçilen para."""
    try:
        d = min(pf.day_of(b.get("d") or ""), cal.today())
    except ValueError:
        d = cal.today()
    s, ccy = str(b.get("sym") or "").strip(), str(b.get("ccy") or "")
    box = lambda r: tr.fmt(r, pf.fx_dec(r)).replace(".", "") if r else ""
    rate = lambda r: f"1 {ccy} = {tr.fmt(r, pf.fx_dec(r))} TL ({tr.day(d)})" if r else f"{tr.day(d)} gününün {ccy} kuru kaynaklarda yok; kuru sen yaz"
    if not s:
        r = pf.Env().market(ccy, d) if ccy not in ("", "TRY") and pf.pair(ccy) else None
        return {"ccy": ccy or "TRY", "own": pf.money(ccy), "fx": box(r), "say": rate(r) if ccy not in ("", "TRY") else ""}
    try:
        x = pf.about(s, d, pf.num(b.get("px")))
    except UserError as e:
        return {"bad": f"{str(e).rstrip('.')}. {e.hint or ''}".strip()}
    a, m, w, dec = x["a"], x["b"], x["bar"], x["a"]["dec"]
    out = {"label": pf.label(a["sym"]), "same": [{"sym": z["sym"], "n": pf.where(z)} for z in x["same"]]}
    say = [a["name"] if a["name"] != a["code"] else "", f"{m.country}, {m.name}" if m else pf.kind_of(a), f"fiyatı {pf.money(a['ccy'])}" if a["kind"] not in pf.PAPER else ""]
    if b.get("form") == "alarm":
        q = quotes.get(a["sym"])
        say.append(f"son fiyat {tr.fmt(q['px'], dec)} ({tr.day(q['d'])})" if q["px"] and q["d"] else "fiyatı henüz gelmedi")
        return {**out, "ccy": a["ccy"], "own": pf.money(a["ccy"]), "last": tr.fmt(q["px"], dec).replace(".", "") if q["px"] else None, "say": " · ".join(z for z in say if z)}
    if w and w["c"]:
        say.append(f"{tr.day(x['day'])}" + (f" {tr.fmt(w['l'], dec)}–{tr.fmt(w['h'], dec)}," if w["l"] and w["h"] and w["l"] != w["h"] else "") + f" kapanış {tr.fmt(w['c'], dec)}" + ("" if x["day"] == d else " (o gün işlem yok)"))
    ccy = ccy or a["ccy"]
    r = pf.Env().market(ccy, d) if ccy != a["ccy"] and pf.pair(ccy) else x["fx"] if ccy == a["ccy"] else None
    if ccy != "TRY":
        say.append(rate(r))
    return {**out, "ccy": ccy, "own": pf.money(ccy), "fx": box(r), "say": " · ".join(z for z in say if z), "fee": f"boşsa {_per(settings.get('commission_bps') or 0)}" if a["kind"] in ("EQ", "ETF") else "yoksa boş"}


def _one(c, pid: int) -> List[dict]:
    """Tek varlığın hesabı: maliyet, kâr, partiler ve alış satış noktaları."""
    b, t, env = pf.view(pid)
    p = b.pos.get(c.sym)
    if p is None:
        return []
    a, q = p.a, env.quote(c.sym)
    x = t["sym"].get(c.sym, [0.0])[-1]
    held = abs(p.qty) > pf.EPS
    gain = x if a["kind"] == "FUT" else x - p.cost(4)
    k = p.qty * (q["px"] or 0) * a["mult"]                             # değeri, kendi parasıyla
    own = (k / p.cost(2) - 1) * 100 if held and a["ccy"] != "TRY" and k > 0 and p.cost(2) > 0 and a["kind"] != "FUT" else None
    dec = a["dec"] if a["dec"] in (0, 1, 3, 4) else None               # panel başlığındaki basamak: kur dört, yen bir, won sıfır
    fp = "px" if dec is None else f"n{dec}"
    out = [U.tiles([("Adet", p.qty, "n0" if abs(p.qty - round(p.qty)) < 1e-6 else "n4", "ilk alış " + tr.day(p.first)), ("Ortalama maliyet", p.cost(2) / p.qty / a["mult"] if held else None, fp, pf.money(a["ccy"])), ("Son fiyat", q["px"], fp, (f"{pf.money(a['ccy'])} · " if a["ccy"] != "TRY" else "") + tr.day(q["d"]) if q["d"] else None), ("Değer, TL", x if held else None, "n0"),
                    ("Açık kâr", gain / abs(p.cost(4)) * 100 if held and p.cost(4) else None, "pct", f"{tr.fmt(gain, 0, True)} TL" if held else None),
                    ("Kendi parasıyla", own, "pct", f"kur etkisi {tr.fmt(p.gain(x, x / k)[1], 0, True)} TL", "str", "Fiyatın alıştan bu yana hissenin kendi parasıyla değişimi. Kur etkisi, açık kârın yabancı paranın TL karşısında değişmesinden gelen kısmıdır") if own is not None else None, ("Gerçekleşen", p.real, "chg", "TL, satışlardan"), ("Kupon" if a["kind"] in pf.PAPER else "Temettü", p.div or None, "n0", "TL, net" if a["kind"] not in pf.ABROAD or any(z["gross"] - z["net"] > 1e-9 for z in b.divs if z["sym"] == c.sym) else "TL, kesintisiz"), ("Yıllık getiri", pf.pos_irr(p, x, t["end"]), "pct", "para ağırlıklı", "str", "Bu varlığa koyduğun ve aldığın paralardan")])]
    ds, cs = env.series(c.sym)
    i0 = max(0, bisect_right(ds, p.first) - 40)
    if len(ds) - i0 > 5 and a["kind"] not in ("OPT",):
        sp = pf.splits(inst.iid(c.sym)) if a["kind"] in pf.ABROAD else []
        h = bars.hist(c.sym, ds[i0], fresh=False) if a["kind"] in ("EQ", "ETF") else {"d": ds[i0:], "c": [z / pf.grown(sp, d) for d, z in zip(ds[i0:], cs[i0:])] if sp else cs[i0:]}
        k = math.prod(z for _, z, _ in ca.steps(a["code"], h["d"][-1], cal.today())) if a["kind"] == "EQ" else 1.0
        if k != 1:                                                     # bülteni gelmemiş hak kullanımı: çizgi, maliyetle aynı pay sayısına getirilir
            h["c"] = [None if z is None else z * k for z in h["c"]]
        mk = [(t_["d"], f"{pf.TYPES[t_['typ']]} {pf._q(t_['qty'] or 0)} · {tr.fmt(t_['px'])}", "up" if t_["typ"] in ("AL", "VIRMAN_GIR", "BEDELLI") else "down") for t_ in pf.txs(pid) if t_["sym"] == c.sym and t_["typ"] in pf.QTY_T and t_["typ"] != "BOLUNME" and t_["px"]]
        st = [(d, v) for d, v in b.qsteps.get(c.sym, [])]
        out.append(U.line("Fiyat ve işlemlerin", [U.series(a["code"], *U.thin(h["d"], h["c"], 900), kind="area", color=1)], f="px", dec=dec, h=210, marks=mk[-40:], refs=[(p.cost(2) / p.qty / a["mult"], "ort. maliyet")] if held and len(st) else [], id="fiyat", note=("Fiyat, 100 nominal için işlemiş faiz dahil tutardır; kupon günü kupon kadar düşer. " if a["kind"] in pf.PAPER else "Fiyat bugünkü pay sayısına göre düzeltilmiştir. ") + "Kesikli dikey çizgiler alış ve satış günlerin; üzerine gelince adedi ve fiyatı görünür."))
    if held and len(p.lots) > 1:
        rows = [{"d": z[0], "q": z[1], "c": z[2] / z[1] / a["mult"], "v": z[1] / p.qty * x, "g": z[1] / p.qty * x - z[4], "r": (z[1] / p.qty * x / z[4] - 1) * 100 if z[4] > 0 else None, "n": (tr.to_date(t["end"]) - tr.to_date(z[0])).days} for z in p.lots]
        out.append(U.table("Eldeki partiler", [U.col("d", "Alış", "date", al="l"), U.col("q", "Kalan adet", "n0"), U.col("c", "Maliyet", fp), U.col("v", "Değer, TL", "n0"), U.col("g", "Kâr", "chg", dec=0), U.col("r", "Getiri", "pct", dec=1), U.col("n", "Elde", "days")], rows, search=False, csv=False, note="" if b.method == "fifo" else "Ortalama maliyet yönteminde satış bütün partilerden oranla düşülür. İlk giren ilk çıkar için PORT, Ayarlar."))
    return out


def _fx_cell(t: dict, env):
    """İşlemin kuru: yazılmışsa o, yazılmamışsa hesapta kullanılan o günün kuru (soluk)."""
    r = None if t["ccy"] in (None, "TRY") else t["fx"] or env.market(t["ccy"], t["d"])
    return U.cell(r, "" if t["fx"] else "O günün kuru; işlemde kur yazılmamış", "" if t["fx"] else "mute", f="px" if r < 0.1 else None) if r else None


def _tx_table(c, pid: int, ps) -> dict:
    ts = pf.txs(pid)
    if c.sym:
        ts = [t for t in ts if t["sym"] == c.sym]
    qs, env = {}, pf.Env()
    for p in ps:
        if pid in (0, p["id"]) and p["n"]:
            b, _, env = pf.view(p["id"])
            qs[p["id"]] = (b.qsteps, {i["tx"]: i["msg"] for i in b.issues if i["lvl"] == "err"})
    lab, nm, rows = {}, {p["id"]: p["name"] for p in ps}, []
    for t in ts[::-1]:
        s = t["sym"]
        if s and s not in lab:
            try:
                lab[s] = (pf.label(s), pf.asset(s))
            except UserError:
                lab[s] = (s, None)
        a = lab[s][1] if s else None
        st, bad = qs.get(t["pf"], ({}, {}))
        w = st.get(s) or []
        j = bisect_right([d for d, *_ in w], t["d"]) - 1
        rows.append({"d": U.cell(t["d"], bad.get(t["id"], ""), "bad" if t["id"] in bad else ""), "typ": U.cell(pf.TYPES[t["typ"]], c={"AL": "up", "SAT": "down"}.get(t["typ"], "")), "sym": U.cell(lab[s][0], sym=s, cmd=f"{s} ISL") if s else None, "qty": U.cell(t["qty"], f="n0" if not t["qty"] or abs(t["qty"] - round(t["qty"])) < 1e-9 else "n4"), "px": _px(t["px"], (a or {}).get("dec") or 2),
                     "ccy": pf.money(t["ccy"]), "fx": _fx_cell(t, env), "fee": t["fee"] or None, "tax": t["tax"] or None, "amt": t["amt"], "note": t["note"] or " ", "net": pf.effect(t, a), "have": U.cell(w[j][1], f="n0" if abs(w[j][1] - round(w[j][1])) < 1e-6 else "n4") if j >= 0 else None,
                     "pf": nm.get(t["pf"]), "ed": U.cell("Düzelt", cmd=f"ISL id={t['id']}"), "_act": [{"label": "Sil", "do": "tx_del", "body": {"id": t["id"]}, "ask": "Silinsin mi?"}]})
    cols = [U.col("d", "Tarih", "date", al="l"), U.col("typ", "İşlem"), U.col("sym", "Sembol", "sym"), U.col("qty", "Adet", "n0"), U.col("px", "Fiyat", "px"), U.col("ccy", "Para"), U.col("fx", "Kur", "n4", tip="1 birim yabancı paranın TL karşılığı. Soluk olan o günün kurudur; işlemde kur yazılmamıştır"), U.col("fee", "Komisyon", "n2"), U.col("tax", "Vergi", "n2"), U.col("amt", "Tutar", "n2"), U.col("note", "Not", w="wide"),
            U.col("net", "Hesaba etkisi", "chg", nt=True, tip="İşlemin kendi parasıyla, komisyon ve vergi dahil; eksi ödeme, artı tahsilat. Vadelide anapara ödenmediği için boştur"), U.col("have", "Elde kalan", "n0", tip="Gün sonunda elde kalan adet; bölünme ve bedelsizler uygulanmış")] + ([U.col("pf", "Portföy")] if len(ps) > 1 and not pid else []) + [U.col("ed", "", csv=False)]
    empty = [k for k in ("fx", "tax", "amt", "note") if not any(r.get(k) not in (None, " ") for r in rows)] + ([] if any(r["ccy"] != "TL" for r in rows) else ["ccy"])
    for q in cols:
        if q["id"] in empty and q["id"] != "note":
            q["hide"] = True
    return U.table(f"{c.code} işlemleri" if c.sym else "İşlemler", cols, rows, limit=100, search=len(rows) > 12, id="tx", empty="Kayıtlı işlem yok. Yukarıdaki formla ekle ya da “Toplu ekle” ile tabloyu yapıştır.",
                   note="CSV düğmesiyle indirdiğin dosya “Toplu ekle” ekranına aynen yapıştırılabilir." if rows else "")


def _auto(c, pid: int, ps):
    b, t, env = pf.view(pid)
    K = {"kupon": "kupon", "kupon?": "kupon, tutarı bilinmiyor", "itfa": "vade sonu", "temettu": "temettü", "adet": "pay sayısı", "ayrilma": "ayrılan şirket", "bedelli": "bedelli, kaydın eksik", "bedelli_ok": "bedelli", "atlandi": "eklenmedi", "kur": "kur çevrimi", "para": "para girişi varsayıldı", "virman": "virman"}
    f = c.opt("k", "", [("", "Hepsi"), ("t", "Temettü ve kupon"), ("p", "Bedelsiz ve bölünme"), ("n", "Nakit")], "")
    want = {"t": ("temettu", "atlandi", "kupon", "kupon?", "itfa"), "p": ("adet", "ayrilma", "bedelli", "bedelli_ok"), "n": ("kur", "para")}.get(f)
    rows, nm = [], {p["id"]: p["name"] for p in ps}
    for a in b.acts[::-1]:
        if (want and a["k"] not in want) or (c.sym and a["sym"] != c.sym):
            continue
        code = pf.asset(a["sym"])["code"] if a["sym"] else None
        x = U.cell("kaydet", cmd=_use(a) if a["k"] == "bedelli" else _paid(a)) if a["k"] in ("bedelli", "kupon?") else U.cell("işlem", cmd=f"ISL id={a['tx']}") if a.get("tx") else " "
        rows.append({"d": a["d"], "code": U.cell(code, sym=a["sym"], cmd=_income(a["sym"])) if code else None, "k": U.cell(K.get(a["k"], a["k"]), c="warn" if a["k"] in ("bedelli", "atlandi", "kupon?", "ayrilma") else ""), "t": a["t"], "pf": nm.get(a.get("pf")), "x": x})
    return [U.text("Senin yazmadığın, programın uyguladığı olaylar", "Bedelsiz, bölünme, sermaye azaltımı ve temettü, tahvilde kupon ve vade sonu kaynaktaki kayıttan gelir ve o günkü adedine uygulanır: BIST'te bülten, ABD ve dünya hisselerinde Yahoo'nun temettü ve bölünme kaydı. Yabancı temettü, Ayarlar'a oran yazmadıysan kesinti düşülmeden eklenir. Bedelliyi kullanıp kullanmadığını program bilemez; kullandıysan ya da hakkı sattıysan kaydı sen eklersin."),
            U.table("Olaylar", [U.col("d", "Tarih", "date", al="l"), U.col("code", "Kod", "sym"), U.col("k", "Tür"), U.col("t", "Ne yapıldı", w="wide")] + ([U.col("pf", "Portföy")] if len(ps) > 1 and not pid else []) + [U.col("x", "")], rows, limit=100, empty="Kendiliğinden uygulanan olay yok")]


_parsed: Dict[tuple, dict] = {}


def _parse(text: str) -> dict:
    esle = pf._saved("pf.esle")
    k = (hashlib.sha1(text.encode()).hexdigest(), cal.today(), repr(sorted(esle.items())))
    if k not in _parsed:
        x = ekstre.read(text, esle)
        _parsed.clear()
        _parsed[k] = x
    return _parsed[k]


def _rev(r: dict) -> str:
    """Kaydın form açıldığındaki özeti; arada başka sekmede ya da cihazda değiştiyse üzerine yazılmaz."""
    return hashlib.sha1(repr([r.get(k) for k in ("pf", *pf.COLS)]).encode()).hexdigest()[:12]


def _fresh(xs: Sequence[dict], pid: int) -> List[bool]:
    """Satır portföyde yoksa True. Aynı gün aynı fiyattan iki dolum iki ayrı kayıttır: sayıları kadar eşleşir, fazlası yenidir."""
    have = Counter(_key(t) for t in pf.txs(pid)) if pid else Counter()
    out = []
    for x in xs:
        k = _key(x["t"]) if x["t"] else None
        out.append(bool(k) and not have[k])
        if k and have[k]:
            have[k] -= 1
    return out


def _key(t: dict) -> tuple:
    return (t["d"], t["typ"], t["sym"], round(t.get("qty") or 0, 6), round(t.get("px") or 0, 4), round(t.get("amt") or 0, 2))


def _paste(c, pid: int, ps):
    q = pf._saved("pf.draft")
    out = []
    if q.get("text"):
        try:
            tb = _parse(q["text"])
        except UserError as e:
            tb = {"rows": [], "notes": []}
            out.append(U.note(f"{e} {e.hint}", "bad"))
        xs, to = tb["rows"], q.get("pf") or pid
        new = _fresh(xs, to)
        rows, n = [], {"ok": 0, "warn": 0, "err": 0, "dup": 0, "skip": 0}
        for x, fresh in zip(xs, new):
            t, r = x["t"], x["raw"]
            st = "skip" if x["skip"] else "err" if x["err"] else "dup" if not fresh else "warn" if x["warn"] else "ok"
            n[st] += 1
            a = pf.asset(t["sym"]) if t and t["sym"] else None
            rows.append({"n": x["n"], "s": U.cell({"ok": "tamam", "warn": "uyarı", "err": "hata", "dup": "zaten var", "skip": "gerekmez"}[st], c={"err": "down", "warn": "warn", "dup": "mute", "skip": "mute"}.get(st, "up")), "d": t["d"] if t else r.get("d"), "typ": pf.TYPES[t["typ"]] if t else r.get("typ"), "sym": U.cell(a["code"], a["name"], sym=t["sym"]) if a else r.get("sym"), "ccy": pf.money(t["ccy"]) if t else r.get("ccy"),
                         "qty": t["qty"] if t else r.get("qty"), "px": t["px"] if t else r.get("px"), "fee": t["fee"] if t else r.get("fee"), "amt": t["amt"] if t else r.get("amt"), "m": x["skip"] or ". ".join(z.rstrip(".") for z in x["err"] + x["warn"] + x["info"]) or None, "_o": {"err": 0, "warn": 1, "dup": 2, "ok": 3, "skip": 4}[st]})
        if tb.get("kurum"):
            tb = dict(tb, notes=[f"{tb['kurum']} dökümü tanındı: {len(xs)} satır okundu.", *tb["notes"]])
        if tb["notes"]:
            out.append(U.note(" ".join(tb["notes"]), "info", "Dosya nasıl okundu" if q.get("ad") else "Tablo nasıl okundu"))
        if tb.get("sor"):
            out.append(_sor(tb["sor"]))
        if xs:
            good = [x["t"] for x, f in zip(xs, new) if f]
            low = pf.shortage(to, good) if to else [i["msg"] for i in pf.build(good, pf.Env(), auto=False).issues if i["lvl"] == "err"]
            rows.sort(key=lambda r: (r["_o"], r["n"]))
            fmt = lambda r, k, f: r[k] if isinstance(r[k], (int, float)) or r[k] is None else U.cell(r[k], f="str")
            for r in rows:
                for k, f in (("d", "date"), ("qty", "n0"), ("px", "px"), ("fee", "n2"), ("amt", "n2")):
                    r[k] = fmt(r, k, f)
            out.append(U.tiles([("Tamam", n["ok"], "int", "eklenir", "str"), ("Uyarılı", n["warn"], "int", "yalnız kutuyu işaretlersen eklenir", "str"), ("Hatalı", n["err"], "int", "eklenmez", "str"), ("Zaten kayıtlı", n["dup"], "int", "atlanır", "str"), ("Gerekmez", n["skip"], "int", "atlanır: iptal, toplam, bedelsiz", "str") if n["skip"] else None]))
            if low:
                out.append(U.note("Bu hâliyle elde olmayan pay satılmış oluyor: " + " · ".join(x.split(";")[0] for x in low[:4]) + (f" ve {len(low) - 4} satır daha" if len(low) > 4 else "") + ". Eksik alışları ya da “Virman girişi” kaydını tabloya ekle.", "warn"))
            out.append(U.row(U.form("tx_commit", [_pf_field(q.get("pf") or 0, ps), ] + ([{"id": "warn", "label": f"{n['warn']} uyarılı satırı da ekle", "type": "check", "value": False}] if n["warn"] else []) + ([{"id": "ok", "label": "Eksik alışa rağmen ekle", "type": "check", "value": False}] if low else []), f"{n['ok']} işlemi kaydet" if n["ok"] or not n["warn"] else "Uyarılıları kaydet", "Kaydet"), U.form("tx_discard", [], "Vazgeç", "Önizlemeyi sil", quiet=True)))
            out += _eklenmeyen(rows) + _elde(to, good, tb.get("elde") or {})
            out.append(U.table("Önizleme", [U.col("n", "Satır", "int", nm=True), U.col("s", "Durum"), U.col("d", "Tarih", "date", al="l", nm=True), U.col("typ", "İşlem", nm=True), U.col("sym", "Sembol", "sym"), U.col("qty", "Adet", "n2"), U.col("px", "Fiyat", "px", nm=True)] + ([U.col("ccy", "Para", nm=True)] if any(r["ccy"] not in (None, "", "TL") for r in rows) else []) + [U.col("fee", "Komisyon", "n2", nm=True), U.col("amt", "Tutar", "n2", nm=True), U.col("m", "Açıklama", w="wide")], rows, limit=200, csv=False, id="onizleme", note="Uyarılı ve hatalı satırlar en üsttedir. Fiyat, o günün en düşük ve en yüksek fiyatıyla; adet × fiyat, tablodaki tutarla karşılaştırılır."))
    out.insert(0, U.custom("cuzdan", {"dosya": {"pf": q.get("pf") or pid or "", "s": f"Tanınan dökümler: {', '.join(kurum.ADLAR)}. Başka kurumun tablosu da olur: tarih, işlem, sembol, adet ve fiyat sütunu yeter. Dosya bilgisayarından çıkmaz; kaydetmeden önce satır satır görürsün."}}))
    out.append(U.form("tx_paste", [_pf_field(q.get("pf") or pid or _home(None, ps), ps), {"id": "text", "label": "Tablo", "type": "area", "rows": 9 if not q.get("ad") else 4, "value": "" if q.get("ad") else q.get("text") or "", "hint": "Tarih;İşlem;Sembol;Adet;Fiyat;Komisyon\n15.03.2024;Alış;THYAO;100;285,50;28,55\n02.09.2024;Satış;THYAO;40;301,25;12,05\n10.06.2025;Alış;SAP.DE;10;264,00;4,90"}], "Önizle", "Tabloyu yapıştır",
                      note="Aracı kurumun ekstresini Excel'den olduğu gibi kopyalayıp yapıştırabilirsin; sütun sırası önemli değil, başlıktan önceki satırlar atlanır. Tanınan başlıklar: Tarih, İşlem, Sembol, Adet, Fiyat, Komisyon, Vergi, Tutar, Para, Kur, Durum, Not ve yaygın karşılıkları (“Gerçekleşen Adet”, “Ortalama Fiyat”, “Alış/Satış”…). PDF ekstreden kopyalanan satırlar da okunur. Fiyat yoksa tutardan hesaplanır, BIST'te komisyon yoksa ayarlardaki oran kullanılır. Bedelsiz ve temettü satırı gerekmez. "
                           "Yabancı hisse kodu ekiyle (SAP.DE, SHEL.L, 7203.T), Bloomberg yazımıyla (VOD LN, SAP GY) ya da ISIN'le tanınır; tutarlar hissenin kendi parasıyla okunur. Kod birkaç borsada varsa satır uyarılı gelir ve onayını bekler."))
    bs = udb.rows("SELECT t.batch, p.name, COUNT(*) n, MIN(t.d) a, MAX(CASE WHEN typeof(t.d)='integer' THEN t.d END) b, MIN(t.created) ts FROM tx t JOIN pf p ON p.id=t.pf WHERE t.batch IS NOT NULL GROUP BY t.batch, t.pf ORDER BY ts DESC LIMIT 20")
    if bs:
        out.append(U.table("Önceki toplu eklemeler", [U.col("ts", "Ne zaman", "dt", al="l"), U.col("name", "Portföy"), U.col("n", "İşlem", "int"), U.col("a", "İlk", "date"), U.col("b", "Son", "date"), U.col("x", "")], [dict(r, x=" ", _act=[{"label": "Geri al", "do": "tx_undo", "body": {"batch": r["batch"]}, "ask": f"{r['n']} işlem silinsin mi?"}]) for r in bs], search=False, csv=False))
    return out


def _sor(sor: Dict[str, dict]) -> dict:
    """Dosyada geçen ama hangi varlık olduğu bulunamayan kodlar. Yanıt saklanır; aynı kod bir daha sorulmaz."""
    xs = sorted(sor.items(), key=lambda x: -x[1]["n"])[:40]
    F = [z for i, (k, x) in enumerate(xs) for z in ({"id": f"k{i}", "type": "hidden", "value": k}, {"id": f"a{i}", "type": "hidden", "value": x["ad"]}, {"id": f"c{i}", "type": "hidden", "value": x["ccy"]},
         {"id": f"s{i}", "label": dil.Ham(f"{x['ad'] or k}" + (f" · {k}" if x["ad"] else "") + f" ({x['n']})"), "type": "text", "value": "" if re.match(r"^[A-Z]{2}[A-Z0-9]{9}\d$", k) else k, "hint": "ör. VUSA.L", "w": 250})]
    F.append({"id": "ozel", "label": "Bulunamayanları kendi varlığım olarak ekle; fiyatını ben yazarım", "type": "check", "value": False})
    return U.form("tx_esle", F, "Sembolleri tanıt", f"{len(sor)} varlık bulunamadı: kodunu yaz", id="esle", note="Borsadaki kodunu ülke ekiyle yaz: VUSA.L Londra, EUNL.DE Frankfurt, VTI ABD. Boş bıraktıklarının satırları eklenmez. Yanıtın hatırlanır.")


def _eklenmeyen(rows: Sequence[dict]) -> List[dict]:
    """Eklenmeyecek satırlar, nedenine göre sayılı: hiçbir satır sessizce atlanmaz."""
    z: Dict[tuple, List[int]] = {}
    for r in rows:
        if r["_o"] in (0, 4):
            z.setdefault((r["_o"], re.sub(r"“[^”]*”", "“…”", str(r["m"] or ""), 1) if "hangi varlık" in str(r["m"]) else str(r["m"] or "")), []).append(r["n"])
    if sum(len(x) for x in z.values()) < 4:
        return []
    ys = sorted(z.items(), key=lambda x: (x[0][0], -len(x[1])))
    return [U.table("Eklenmeyen satırlar ve nedeni", [U.col("k", "Satır sayısı", "int", al="l"), U.col("m", "Neden", w="wide"), U.col("n", "Dosyadaki yeri")], [{"k": len(x), "m": U.cell(k[1], c="down" if k[0] == 0 else "mute"), "n": dil.Ham(", ".join(map(str, x[:6])) + (" …" if len(x) > 6 else ""))} for k, x in ys], limit=12, search=False, csv=False, nosort=True, id="eklenmeyen")]


def _elde(pid: int, good: Sequence[dict], dosya: Dict[str, float]) -> List[dict]:
    """Sağlama: satırlar kaydedilince elde görünecek adetler. Dosya bugünkü adedi de yazıyorsa ikisi karşılaştırılır."""
    if not any(t["sym"] for t in good):
        return []
    c = pf.conf(pid) if pid else {"m": "ort", "cash": "oto"}
    b = pf.build((pf.txs(pid) if pid else []) + [dict(t, id=10 ** 9 + i) for i, t in enumerate(good)], pf.Env(), c["m"], True, c["cash"])
    syms = {t["sym"] for t in good if t["sym"]} | set(dosya)
    rows = []
    for s in syms:
        p, a = b.pos.get(s), pf.asset(s)
        q, x = p.qty if p and abs(p.qty) > pf.EPS else 0.0, dosya.get(s)
        if not q and x is None:
            continue
        ayni = x is None or abs(q - x) <= max(1e-4, abs(x) * 1e-4)
        rows.append({"sym": U.cell(a["code"], sym=s, cmd=f"{s} DES" if a["kind"] in inst.KINDS and a["kind"] != "OZEL" else None), "ad": dil.Ham(a["name"]), "q": q, "x": x, "m": None if x is None else "aynı" if ayni else U.cell(f"{tr.fmt(abs(q - x), 0 if abs(q - x) >= 100 else 2)} {'fazla' if q > x else 'eksik'}", c="down"), "_o": (ayni, a["code"])})
    if not rows:
        return [U.note("Kaydedince elinde hiç varlık görünmeyecek: dosyadaki alışların hepsi satılmış.", "info")]
    rows.sort(key=lambda r: r["_o"])
    ilk = " · ".join(f"{pf._q(r['q'])} {r['sym']['v']}" for r in rows[:3] if r["q"])
    return [U.table("Kaydedince elinde bunlar görünecek, doğru mu?", [U.col("sym", "Sembol", "sym"), U.col("ad", "Ad"), U.col("q", "Adet", "n0")] + ([U.col("x", "Dosyada yazan", "n0"), U.col("m", "Sağlama")] if dosya else []), rows, limit=20, search=False, csv=False, id="elde",
                    note=(f"Şu an {ilk} görünüyor. " if ilk else "") + "Kurumunun ekranındaki adetlerle karşılaştır. Fazlaysa dosyada bir satış, eksikse bir alış yok demektir: dökümü hesabı açtığın günden başlat. Bölünme ve bedelsiz hesaba katılmıştır.")]


@action("tx_save")
def tx_save(b):
    i = int(b.get("id") or 0)
    t, err, warn, info = pf.draft(b)
    if err:
        raise UserError(". ".join(err))
    if warn and not b.get("ok"):
        raise UserError(". ".join(w.rstrip(".") for w in warn) + ".", hint="Doğruysa “Uyarıya rağmen kaydet” kutusunu işaretleyip yeniden gönder.")
    with udb.tx():                                                    # denetim ile yazma arasına başka bir kayıt giremez; hata olursa hiçbiri yazılmaz
        old = udb.row("SELECT * FROM tx WHERE id=?", i) if i else None
        if i and old is None:
            raise UserError("İşlem bulunamadı; silinmiş olabilir", 404)
        if old and b.get("rev") and b["rev"] != _rev(old):
            raise UserError("Bu işlem sen formu açtıktan sonra değişti; üzerine yazılmadı", 409, "Güncel hâlini görmek için işlemi listeden yeniden aç.")
        pid = _pid(b)
        was = set(pf.shortage(pid, []))
        new = [m for m in pf.shortage(pid, [dict(t, id=i)] if i else [t], [i] if i else ()) if m not in was]
        if not new and old and old["pf"] != pid:                         # başka portföye taşınan alış, eskisindeki satışı dayanaksız bırakabilir
            was = set(pf.shortage(old["pf"], []))
            new = [m for m in pf.shortage(old["pf"], [], [i]) if m not in was]
        if new:
            raise UserError(new[0].split(";")[0] + ".", hint="Eksik alışı ekle. Payların başka kurumdan geldiyse “Virman girişi” ile eski maliyetini yaz.")
        if i:
            udb.ex(f"UPDATE tx SET pf=?,{','.join(k + '=?' for k in pf.COLS)} WHERE id=?", pid, *[t.get(k) for k in pf.COLS], i)
            pf.clear()
        else:
            pf.put(pid, [t])
    pf.warm([t["sym"]] if t["sym"] else [])
    a = pf.asset(t["sym"]) if t["sym"] else None
    q = f"{pf._q(t['qty'])} {a['code']} × {tr.fmt(t['px'], a['dec'])}" if a and t.get("qty") and t.get("px") else f"{(a['code'] + ' ') if a else ''}{tr.fmt(t.get('amt'))} {t['ccy'].replace('TRY', 'TL')}" if t.get("amt") else a["code"] if a else ""
    ps = pf.portfolios()
    at = f", {next(p['name'] for p in ps if p['id'] == pid)}" if len(ps) > 1 else ""
    return dict({"msg": f"{pf.TYPES[t['typ']]} {'düzeltildi' if i else 'eklendi'}: {q}{at}" + (f" ({'; '.join(info)})" if info else "")}, **({"open": f"ISL pf={pid}"} if i else {}))


@action("tx_del")
def tx_del(b):
    i = int(b.get("id") or 0)
    with udb.tx():
        t = udb.row("SELECT * FROM tx WHERE id=?", i)
        if t is None:
            raise UserError("İşlem bulunamadı", 404)
        bad = any(x["id"] == i for x in pf.broken(t["pf"]))              # hesaba girmeyen satır hiçbir satışı açıkta bırakmaz
        if not bad:
            _bare(t["pf"], [i], "Silinemez: ", "Önce bu paylara dayanan satışı sil ya da düzelt.")
        udb.ex("DELETE FROM tx WHERE id=?", i)
    pf.clear()
    return {"msg": "Satır silindi" if bad else f"{pf.TYPES[t['typ']]} silindi"}


def _bare(pid: int, ids: Sequence[int], say: str, hint: str) -> None:
    """Bu kayıtlar silinince dayanaksız kalacak satış varsa durur."""
    was = set(pf.shortage(pid, []))
    new = [m for m in pf.shortage(pid, [], ids) if m not in was]
    if new:
        raise UserError(say + new[0].split(";")[0] + (f" ({len(new)} satırda)" if len(new) > 1 else "") + ".", 409, hint)


@action("tx_paste")
def tx_paste(b):
    text = str(b.get("text") or "")
    if len(text) > 600000:
        raise UserError("Metin çok uzun; dosyayı parçalara böl")
    _parse(text)                                                      # sütunlar tanınmıyorsa kaydetmeden söyle
    pid = _pid(b) if pf.portfolios() else 0                            # kayıtlı satırları ayırmak için portföy şimdiden belli olmalı
    settings.put("pf.draft", {"text": text, "pf": pid})
    return {"msg": "Önizleme hazır, henüz kaydedilmedi", "open": f"ISL v=c pf={pid}"}


@action("tx_file")
def tx_file(b):
    """Bırakılan ya da seçilen dosya. Tarayıcıdan yalnız bu programa gelir, ağa çıkmaz; kaydetmez, önizleme açar."""
    try:
        text = ekstre.metin(base64.b64decode(str(b.get("b64") or ""), validate=True))
    except ValueError:
        raise UserError("Dosya okunamadı; yeniden seç")
    if not text.strip():
        raise UserError("Dosya boş")
    if len(text) > 8 << 20:
        raise UserError("Dosya çok uzun", hint="Dökümü daha kısa tarih aralıklarıyla, parça parça al.")
    x = _parse(text)
    pid = _pid(b) if b.get("pf") and pf.portfolios() else _home(None, pf.portfolios()) if pf.portfolios() else 0
    settings.put("pf.draft", {"text": text, "pf": pid, "ad": str(b.get("ad") or "dosya")[:80]})
    return {"msg": f"{x['kurum']} dökümü okundu, henüz kaydedilmedi" if x.get("kurum") else "Önizleme hazır, henüz kaydedilmedi", "open": f"ISL v=c pf={pid}"}


@action("tx_esle")
def tx_esle(b):
    """Dosyadaki koda kullanıcının verdiği karşılık. Kod başına hatırlanır."""
    e, yok, n = pf._saved("pf.esle"), [], 0
    for i in range(40):
        k, s = str(b.get(f"k{i}") or "")[:60], str(b.get(f"s{i}") or "").strip()[:60]
        if not k:
            break
        ad, ccy = str(b.get(f"a{i}") or k)[:40], str(b.get(f"c{i}") or "")[:3]
        try:
            a = pf.resolve(s, ccy=ccy) if s else None
        except UserError:
            a = None
            yok.append(s)
        if a is None and b.get("ozel"):
            a = pf.resolve(f"ÖZEL:{ad}")
            if ccy and pf.pair(ccy):
                settings.put("ozel." + a["sym"], {"name": a["name"], "ccy": ccy})
        if a:
            e[k], n = a["sym"], n + 1
    if not n:
        raise UserError(f"Bulunamadı: {', '.join(yok[:5])}" if yok else "Hiçbir kod yazılmadı", hint="Kodu ülke ekiyle yaz (VUSA.L, EUNL.DE) ya da “kendi varlığım olarak ekle” kutusunu işaretle.")
    settings.put("pf.esle", dict(list(e.items())[-500:]))
    return {"msg": f"{n} varlık tanıtıldı" + (f"; bulunamadı: {', '.join(yok[:5])}" if yok and not b.get("ozel") else ""), "open": f"ISL v=c pf={pf._saved('pf.draft').get('pf') or 0}"}


@action("tx_discard")
def tx_discard(b):
    settings.put("pf.draft", {})
    return {"msg": "Önizleme silindi"}


@action("tx_commit")
def tx_commit(b):
    q = pf._saved("pf.draft")
    if not q.get("text"):
        raise UserError("Önizleme bulunamadı; tabloyu yeniden yapıştır")
    xs = _parse(q["text"])["rows"]
    with udb.tx():
        pid = _pid(b)
        ts = [x["t"] for x, f in zip(xs, _fresh(xs, pid)) if f and (b.get("warn") or not x["warn"])]
        if not ts:
            raise UserError("Eklenecek geçerli satır yok", hint="Uyarılı satırlar ancak kutuyu işaretlersen eklenir." if any(x["warn"] for x in xs) and not b.get("warn") else "")
        was = set(pf.shortage(pid, []))
        new = [m for m in pf.shortage(pid, ts) if m not in was]
        if new and not b.get("ok"):
            raise UserError(new[0].split(";")[0] + (f" ({len(new)} satırda)" if len(new) > 1 else "") + ".", hint="Eksik alışları tabloya ekle ya da “Eksik alışa rağmen ekle” kutusunu işaretle.")
        n = pf.put(pid, ts, f"{dt.datetime.now(cal.TZ):%Y%m%d-%H%M%S-%f}")
        settings.put("pf.draft", {})
    pf.warm([t["sym"] for t in ts if t["sym"]])
    left = sum(1 for x in xs if not x["skip"]) - n
    skip = f", {left} satır eklenmedi (hatalı, uyarılı ya da zaten kayıtlı)" if left else ""
    return {"msg": f"{n} işlem eklendi{skip}. Vazgeçersen “Önceki toplu eklemeler” altından geri alabilirsin.", "open": f"ISL v=c pf={pid}"}


@action("tx_undo")
def tx_undo(b):
    k = str(b.get("batch") or "")
    if not k or not udb.val("SELECT 1 FROM tx WHERE batch=? LIMIT 1", k):
        raise UserError("Bu toplu ekleme bulunamadı", 404)
    f = before_delete()
    with udb.tx():
        by: Dict[int, List[int]] = {}
        for i, p in udb.tuples("SELECT id,pf FROM tx WHERE batch=?", k):
            by.setdefault(p, []).append(i)
        for p, ids in by.items():
            _bare(p, ids, "Geri alınamaz: ", "Bu eklemedeki paylara dayanan satışlar var; önce onları sil ya da düzelt.")
        udb.ex("DELETE FROM tx WHERE batch=?", k)
    pf.clear()
    return {"msg": f"{sum(map(len, by.values()))} işlem geri alındı. {_back(f)}"}


def _back(f: str) -> str:
    return f"Dönmek istersen AYAR ekranında “Kişisel veri yedekleri” altından {f} dosyasını geri yükle."


# --- MON -----------------------------------------------------------------------------------------------------------------------
READY = {"altin": ("Altın ve döviz", ["CMD:GRAMALTIN", "CMD:XAUUSD", "CMD:XAGUSD", "FX:USDTRY", "FX:EURTRY", "FX:EURUSD"]), "dunya": ("Dünya", ["W:SPX", "W:NDX", "W:DAX", "W:NKY", "CMD:BRENT", "RT:US10Y", "CRY:BTCUSD"]),
         "endeks": ("Endeksler", ["IDX:XU100", "IDX:XU030", "IDX:XBANK", "IDX:XUSIN", "IDX:XHOLD", "IDX:XUTEK"])}


def _list(i) -> dict:
    r = udb.row("SELECT * FROM watch WHERE id=?", int(i or 0))
    if r is None:
        raise UserError("İzleme listesi bulunamadı", 404)
    rs = pf.renames()
    return dict(r, xs=list(dict.fromkeys(pf.renamed(s.strip(), 0, rs) for s in str(r["syms"] or "").split(",") if s.strip())))


def _put(i: int, xs: Sequence[str]) -> None:
    udb.ex("UPDATE watch SET syms=? WHERE id=?", ",".join(xs), i)


@fn("MON", "İzleme listesi", "Kişisel", alias=("IZLEME", "WATCH"), topics=("quotes", "eod", "user", "snap"), refresh=20, desc="Kendi sembol listelerin: fiyat, dönem getirileri, hacim, RSI, F/K, hedefe uzaklık, sonraki olay", ex="MON")
@strict
def mon(c):
    ls = udb.rows("SELECT * FROM watch ORDER BY ord,id")
    if not ls:
        held = [x["sym"] for x in pf.holdings()] if pf.portfolios() else []
        ops = [["", "Yok, yalnız yazdıklarım"], ["xu030", "BIST 30 hisseleri"]] + ([["portfoy", "Portföyümdekiler"]] if held else []) + [[k, v[0]] for k, v in READY.items()]
        return [U.text("İzleme listesi yok", "Takip etmek istediğin sembolleri bir listede topla: BIST, ABD ve dünya hissesi (AAPL, SAP.DE, 7203.T), endeks, kur, altın, fon, kripto ya da THYAO/XU100 gibi bir oran. İlk liste `TOP` ekranında da görünür."),
                U.form("watch_new", [{"id": "name", "label": "Listenin adı", "value": dil.t("İzleme")}, {"id": "syms", "label": "Semboller", "hint": "THYAO, AAPL, SAP.DE, altın", "w": 260}, {"id": "from", "label": "Hazır liste ekle", "type": "select", "options": ops, "value": ""}], "Listeyi aç", "Yeni liste"), U.custom("kisisel", {"form": "liste", "k": ""})]
    i = int(c.opt("l", "Liste", [(str(r["id"]), r["name"]) for r in ls], str(ls[0]["id"]), kind="seg" if len(ls) <= 6 else "select"))
    cur = _list(i)
    xs = cur["xs"]
    v = c.opt("v", "", [("f", "Fiyat"), ("t", "Teknik ve değerleme")], "f")
    far = any(s.split(":")[0] in pf.ABROAD for s in xs)
    gr = c.opt("gr", "Grupla", [("", "Kendi sıram")] + ([("ulke", "Ülke"), ("borsa", "Borsa"), ("para", "Para birimi")] if far else []) + [("tur", "Tür"), ("sektor", "Sektör")], "", kind="select") if len(xs) > 1 else ""
    pf.live([s for s in xs if not expr.is_expr(s)])
    if pf.warm(_bare_syms(xs)):
        c.warn("Bazı yabancı hisselerin fiyat geçmişi indiriliyor; dönem getirileri gelince dolacak")
    add = U.form("watch_add", [{"id": "id", "type": "hidden", "value": i}, {"id": "syms", "label": "Sembol ekle", "hint": "THYAO, AAPL, altın, THYAO/PGSUS", "w": 300}], "Ekle", id=f"ekle{i}")
    out = [add, U.custom("kisisel", {"form": "liste", "k": ""})]
    if xs:
        out.append(_watch_table(c, i, xs, v, gr, far))
    else:
        out.append(U.text(cur["name"], "Liste boş. Yukarıya sembol yaz; virgülle birden çok sembol ekleyebilirsin."))
    n = len(ls)
    out.append(U.row(U.form("watch_ren", [{"id": "id", "type": "hidden", "value": i}, {"id": "name", "label": "Bu listenin adı", "value": cur["name"], "w": 150}], "Değiştir", id=f"ad{i}"), U.form("watch_new", [{"id": "name", "label": "Yeni listenin adı", "w": 150}, {"id": "syms", "label": "Semboller (istersen)", "w": 180}], "Aç"),
                     U.table("Listeler", [U.col("n", "Ad"), U.col("c", "Sembol", "int"), U.col("x", "")], [{"n": U.cell(r["name"], cmd=f"MON l={r['id']}"), "c": len([s for s in (r["syms"] or "").split(",") if s]), "x": " ", "_s": "b" if r["id"] == i else "",
                                                                                                          "_act": ([{"label": "↑", "do": "watch_up", "body": {"id": r["id"]}}] if j else []) + [{"label": "Sil", "do": "watch_del", "body": {"id": r["id"]}, "ask": "Silinsin mi?"}]} for j, r in enumerate(ls)], search=False, csv=False, nosort=True, note="En üstteki liste `TOP` ekranında görünür." if n > 1 else "")))
    return out


def _reports(codes: Sequence[str]) -> Dict[str, Tuple[int, str]]:
    """Sıradaki bilançonun günü ve dayanağı: şirketin kendi takvimi, yoksa yasal son gün. Yalnız kayıttan okunur; süreler ERN ekranıyla ortaktır, eskiyince arkada yenilenir."""
    t, x = cal.date(), cache.read("ern:sure")
    if codes and (x is None or time.time() - x[1] > 86400):
        kapx.later("ern:sure", lambda: cache.write("ern:sure", kapx.expected(t - dt.timedelta(days=1), t + dt.timedelta(days=150)), "KAP"))
    now, last, out = tr.ymd(t), {}, {}
    for w in x[0] if x else ():
        if w.get("title") and (w.get("d1") or 0) >= now:
            last[w["title"]] = min(w["d1"], last.get(w["title"], 99999999))
    own = {r["code"]: r["i"] for r in mdb.rows(f"SELECT s.code,MAX(k.idx) i FROM kap_sym s JOIN kap k ON k.idx=s.idx WHERE k.subject='Finansal Takvim' AND k.d>=? AND s.code IN ({','.join('?' * len(codes))}) GROUP BY s.code", ago(days=200), *codes)} if codes else {}
    for k in codes:
        y = cache.read(f"kapn{kapx.VER}:{own[k]}") if k in own else None
        ds = sorted(d for d in kapx.calendar(y[0]).values() if d >= now) if y else []
        end = last.get(((inst.get("EQ:" + inst.main_class(k)) or {}).get("meta") or {}).get("title"))
        if ds:
            out[k] = (ds[0], "bilanço, şirketin açıkladığı gün")
        elif end:
            out[k] = (end, "bilanço için yasal son gün; daha erken gelebilir")
    return out


def _bare_syms(xs: Sequence[str]) -> List[str]:
    """Listede tanınmayan ya da hiç geçmişi olmayan yabancı hisseler. Geçmiş istek başına iner: her açılışta en çok yirmisi."""
    fs = [s for s in xs if s.split(":")[0] in pf.ABROAD and not expr.is_expr(s)]
    if not fs:
        return []
    ok = set(mdb.col(f"SELECT i.sym FROM inst i WHERE i.sym IN ({','.join('?' * len(fs))}) AND (EXISTS (SELECT 1 FROM bars b WHERE b.inst=i.id) OR EXISTS (SELECT 1 FROM wser w WHERE w.inst=i.id AND w.d IS NOT NULL))", *fs))
    return [s for s in fs if s not in ok][:20]


def _abroad_row(s: str, r: dict) -> dict:
    """Yabancı hissenin borsasındaki fotoğrafından alanları; fotoğrafta teknik alan yoksa depodaki geçmişten. Satırda eksik kalan getiriler ve çizgi de bir yıllık kapanışlardan dolar."""
    x = inst.get(s)
    if not x:                                                          # kayıtlar başka bilgisayardan geldi, borsanın listesi daha inmedi
        return {}
    b = borsa.of(x)
    m = dict(b and yurtdisi.snap(b.id)[1].get(x["code"]) or {})
    if m.get("rsi") is None:
        m = dict(al.levels(s), **{k: z for k, z in m.items() if z is not None})
    if not r.get("s"):
        cs, px = yurtdisi.closes(s)[1], (r.get("px") or {}).get("v")
        r.update({k: m.get(k) for k in ("w1", "m1", "m3", "ytd", "y1")}, pos=m.get("rng52"), s=cs[-39:] + [px] if len(cs) > 5 and px else None)
    if m.get("beta") is not None and m.get("corr") is None:            # kendi hesabımızda ikisi birlikte çıkar
        m["beta"] = U.cell(m["beta"], "Kaynağın verdiği beta; ölçütü ve süresi belli değil. Borsanın bir yıllık kapanışları inince kendi endeksine göre hesaplanır", "mute")
    return m


def _kind(s: str) -> dict:
    """Listedeki sembolün kimliği (pf.asset); portföyde tutulamayan endeks, faiz ve oranlarda türü (t)."""
    r = None if expr.is_expr(s) else inst.get(s)
    if r and r["kind"] in pf.HOLD:
        return pf.asset(s)
    return {"sym": s, "kind": r["kind"] if r else "", "code": s, "grp": (r or {}).get("grp"), "ccy": None, "t": "Oran" if expr.is_expr(s) else inst.KINDS[r["kind"]] if r else "Bulunamadı"}


def _watch_group(a: dict, by: str, far: bool) -> str:
    b = board(a)
    if b and by in ("borsa", "ulke"):
        return f"{b.country} · {b.name} · {_hours(b)}" if by == "borsa" else country(a) or (pf.kind_of(a) if pf.is_fund(a) else b.country)
    return a.get("t") or (_typed(far) if by in ("tur", "borsa") else GROUP[by][1])(a)


def _watch_table(c, i: int, xs: Sequence[str], v: str, gr: str, far: bool) -> dict:
    today = cal.today()
    codes = [s[3:] for s in xs if s.startswith("EQ:")]
    fr = _reports(codes)
    nxt: Dict[str, dict] = {}
    for e in mdb.rows(f"SELECT * FROM ca WHERE d>=? AND code IN ({','.join('?' * len(codes))}) ORDER BY d", today, *codes) if codes else ():
        if e["typ"] in ca.KINDS:
            nxt.setdefault(e["code"], e)
    _, sn = market.snap(True)
    q = {r["sym"]: r for r in quote_rows([s for s in xs if not expr.is_expr(s)])}
    on = {a["sym"] for a in al.load(True) if not a["why"]}
    rows = []
    for j, s in enumerate(xs):
        r, ok = q.get(s), _alive(s)
        if not ok:
            r = {"sym": s, "code": U.cell(s.split(":")[-1], cmd="MON"), "name": U.cell("bulunamadı", f"“{s}” tanınmıyor; × ile çıkarabilirsin", "warn")}
        elif r is None:                                               # oran
            try:
                x = quotes.get(s)
                r = {"sym": s, "code": U.cell(s, cmd=f"{s} GP"), "name": "oran" if expr.is_expr(s) else x["name"], "px": x["px"], "pct": x["pct"], "_d": x.get("dec")}
                d, cs = live_closes(s, ago(days=385))
                w = [z for z in cs if z]
                r.update(rets(d, cs), s=w[-40:] if len(w) > 5 else None, pos=(w[-1] - min(w)) / (max(w) - min(w)) * 100 if len(w) > 200 and max(w) > min(w) else None)
            except (UserError, FetchError) as e:
                r = {"sym": s, "code": U.cell(s, cmd=f"{s} GP"), "name": U.cell("fiyatı yok", str(e), "warn")}
        m = sn.get(s[3:], {}) if s.startswith("EQ:") else _abroad_row(s, r) if ok and s.split(":")[0] in pf.ABROAD and not expr.is_expr(s) else {}
        a = _kind(s)
        ld = (r.get("extra") or {}).get("ld") or (tr.ymd(dt.datetime.fromtimestamp(r["ts"], cal.TZ)) if r.get("ts") else 0)
        more = {"g": _watch_group(a, gr, far) if gr else "", "ccy": pf.money(a["ccy"]) if "t" not in a else None, "st": seans(a, {"d": ld})}
        e = nxt.get(s[3:]) if s.startswith("EQ:") else None
        r = dict({k: r.get(k) for k in ("sym", "code", "name", "px", "pct", "w1", "m1", "m3", "ytd", "y1", "pos", "s", "_d", "ts")}, **more)
        r["name"] = _cut(r["name"], 22) if isinstance(r["name"], str) else r["name"]
        when, near, ev, go = (e["d"], tr.lower(ca.NAMES.get(e["typ"], "sermaye işlemi")), ca.text(e), "DVD") if e else (0, "", "", "")
        z = fr.get(s[3:]) if s.startswith("EQ:") else None
        if z and (not when or z[0] < when):
            when, near, ev, go = z[0], "bilanço", z[1], "ERN"
        r.update({"rvol": m.get("rvol"), "rsi": U.cell(m["rsi"], c="hot" if m["rsi"] >= 70 or m["rsi"] <= 30 else "") if m.get("rsi") is not None else None, "fk": m.get("fk"), "pddd": m.get("pddd"), "dy": m.get("dy"), "tp": m.get("tp_up"), "beta": m.get("beta"), "sma50": m.get("sma50"), "sma200": m.get("sma200"), "yab": m.get("yab_w"),
                  "ev": U.cell(("en geç " if "yasal" in ev else "") + f"{tr.day(when, False)} {tr.shorten(near, 14)}", f"{tr.day(when)}: {ev}", cmd=f"{s} {go}") if when else None, "al": U.cell("kurulu" if s in on else "alarm", cmd=f"{s} ALRT", c="hot" if s in on else "") if ok else " ",
                  "_act": ([{"label": "↑", "do": "watch_move", "body": {"id": i, "sym": s}}] if j and not gr else []) + [{"label": "×", "do": "watch_rm", "body": {"id": i, "sym": s}}]})
        rows.append(r)
    if gr:                                                             # gruplar ve içleri kendi sıranla
        first: Dict[str, int] = {}
        rows.sort(key=lambda r: first.setdefault(r["g"], len(first)))
    vol = "Bugünkü işlem tutarı ÷ önceki 20 günün ortalaması" + ("; yabancı hissede işlem adedi ÷ son 10 günün ortalaması" if far else "")
    if v == "f":
        cols = [k for k in quote_cols(ts=False)[:-2] if k["id"] != "chg"] + [U.col("rvol", "Hacim", "x", tip=vol), U.col("rsi", "RSI", "n0"), U.col("fk", "F/K", "x"), U.col("tp", "Hedefe", "pct", dec=0, tip="İş Yatırım'ın hedef fiyatına uzaklık"), U.col("ev", "Sonraki olay"), U.col("pos", "52 hafta", "bar", dec=0, tip="Son fiyatın 52 haftalık aralıktaki yeri: 0 dip, 100 zirve"), U.col("s", "40 gün", "spark"), U.col("al", "")]
    else:
        cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("px", "Son", "px"), U.col("pct", "Gün", "pct"), U.col("rsi", "RSI", "n0"), U.col("sma50", "50 gün ort.", "pct", dec=1, tip="Fiyatın 50 günlük ortalamasına uzaklığı"), U.col("sma200", "200 gün ort.", "pct", dec=1, tip="Fiyatın 200 günlük ortalamasına uzaklığı"), U.col("rvol", "Hacim", "x", tip=vol), U.col("beta", "Beta", "n2", tip="Endeksin %1 hareketinde hissenin ortalama hareketi; BIST'te XU100'e, yabancı hissede kendi borsasının ana endeksine göre" if far else None),
                U.col("fk", "F/K", "x"), U.col("pddd", "PD/DD", "x"), U.col("dy", "Temettü", "pc", tip="Son bir yılın temettüsü ÷ fiyat"), U.col("tp", "Hedefe", "pct", dec=0, tip="İş Yatırım'ın hedef fiyatına uzaklık"), U.col("yab", "Yabancı", "pp", tip="Yabancı payının bir haftalık değişimi"), U.col("pos", "52 hafta", "bar", dec=0), U.col("al", "")]
    if far:
        for k in cols:
            if k["id"] in ("w1", "m1", "m3", "ytd", "y1"):
                k["tip"] = "Son fiyata kadar değişim, her satır kendi parasıyla; bölünme ve bedelsiz düzeltilmiştir. Temettü BIST hissesinde dahildir, yabancı hissede değildir"
        at = next(n for n, k in enumerate(cols) if k["id"] == "pct")
        cols[at:at + 1] = [U.col("ccy", "Para", nm=True), cols[at], U.col("st", "Seans", nm=True, tip="Borsası açıksa “açık”; kapalıysa fiyatın ait olduğu son kapanışın günü. Üzerine gelince borsanın adı ve açılış saati yazar. Altın, döviz ve kriptonun borsa saati yoktur, boş kalır")]
        drop = (() if codes else ("tp", "ev", "yab")) + (("rvol", "rsi", "fk") if v == "f" else ())      # yalnız BIST'te dolanlar; para ve seansa yer açmak için ikinci sekmede de olanlar
        cols = [k for k in cols if k["id"] not in drop]
    c.src("Kotasyonlar", max((q_["ts"] or 0 for q_ in q.values()), default=0) and today, "", "")
    return U.table("", cols, rows, id=f"liste{i}{v}", search=len(rows) > 25, limit=200, group="g" if gr else None,
                   note="Sektörler dünya sınıflamasına (GICS) göredir; BIST hisseleri de ona çevrilmiştir." if gr == "sektor" else "Ülke, şirketin merkezinin bulunduğu yerdir; New York'ta işlem gören yabancı şirket kendi ülkesinde, borsa fonu yatırım yaptığı yerde görünür." if gr == "ulke" and far else "")


@action("watch_new")
def watch_new(b):
    nm = str(b.get("name") or "").strip()[:40]
    if not nm:
        raise UserError("Listenin adını yaz")
    if udb.val("SELECT 1 FROM watch WHERE name=?", nm):
        raise UserError(f"“{nm}” adında bir liste var", 409)
    k, xs = b.get("from") or "", []
    if k == "xu030":
        xs = ["EQ:" + x for x in mdb.col("SELECT code FROM members WHERE idx='XU030' AND d1 IS NULL ORDER BY code")]
    elif k == "portfoy":
        xs = [x["sym"] for x in pf.holdings() if x["kind"] in PRICED]
    elif k in READY:
        xs = [s for s in READY[k][1] if inst.get(s)]
    xs = list(dict.fromkeys(xs + _syms(str(b.get("syms") or ""))))
    if b.get("from") == "" and not xs:                                 # ilk liste: boş açılan liste ne yapılacağını söylemez
        raise UserError("Takip edeceğin sembolleri yaz ya da “Hazır liste ekle” kutusundan birini seç", hint="Örnek: THYAO, AAPL, SAP.DE, altın")
    i = udb.ex("INSERT INTO watch(name,ord,syms) VALUES(?,?,?)", nm, (udb.val("SELECT MAX(ord) FROM watch") or 0) + 1, ",".join(xs))
    return {"msg": f"{nm} açıldı", "open": f"MON l={i}"}


def _syms(text: str) -> List[str]:
    """Virgülle ayrılmış semboller. Ayraçsız yazılan “altın” gibi adlar da çözülür."""
    out = []
    for s in [x.strip() for x in text.replace(";", ",").replace("\n", ",").split(",")]:
        if not s:
            continue
        if expr.is_expr(s) and inst.find(s) is None:
            s = s.replace(" ", "")
            expr.parse(s)
            quotes.get(s)
            out.append(s)
        elif inst.find(s) is None and " " in s and all(inst.find(x) for x in s.split()):
            out += [inst.find(x)["sym"] for x in s.split()]
        else:
            out.append((pf.typed(s) or inst.resolve(s))["sym"])
    return out


@action("watch_add")
def watch_add(b):
    r = _list(b.get("id"))
    new = [s for s in dict.fromkeys(_syms(str(b.get("syms") or ""))) if s not in r["xs"]]
    if not new:
        raise UserError("Eklenecek yeni sembol yok" if b.get("syms") else "Sembol yaz")
    if len(r["xs"]) + len(new) > 300:
        raise UserError("Bir listede en çok 300 sembol olabilir")
    _put(r["id"], r["xs"] + new)
    pf.warm([s for s in new if not expr.is_expr(s)])
    return {"msg": ", ".join(s.split(":")[-1] for s in new[:6]) + (" eklendi" if len(new) <= 6 else f" ve {len(new) - 6} sembol daha eklendi")}


@action("watch_rm")
def watch_rm(b):
    r = _list(b.get("id"))
    if b.get("sym") not in r["xs"]:
        raise UserError("Sembol listede değil", 404)
    _put(r["id"], [s for s in r["xs"] if s != b["sym"]])
    return {"msg": f"{b['sym'].split(':')[-1]} listeden çıkarıldı"}


@action("watch_move")
def watch_move(b):
    r = _list(b.get("id"))
    xs = r["xs"]
    if b.get("sym") not in xs:
        raise UserError("Sembol listede değil", 404)
    j = xs.index(b["sym"])
    if j:
        xs[j - 1], xs[j] = xs[j], xs[j - 1]
        _put(r["id"], xs)
    return {}


@action("watch_ren")
def watch_ren(b):
    r, nm = _list(b.get("id")), str(b.get("name") or "").strip()[:40]
    if not nm:
        raise UserError("Listenin adı boş olamaz")
    if udb.val("SELECT 1 FROM watch WHERE name=? AND id<>?", nm, r["id"]):
        raise UserError(f"“{nm}” adında bir liste var", 409)
    udb.ex("UPDATE watch SET name=? WHERE id=?", nm, r["id"])
    return {"msg": "Ad değişti"}


@action("watch_up")
def watch_up(b):
    r = _list(b.get("id"))
    ids = udb.col("SELECT id FROM watch ORDER BY ord,id")
    j = ids.index(r["id"])
    if j:
        ids[j - 1], ids[j] = ids[j], ids[j - 1]
    udb.many("UPDATE watch SET ord=? WHERE id=?", [(k, x) for k, x in enumerate(ids)])
    return {}


@action("watch_del")
def watch_del(b):
    r = _list(b.get("id"))
    udb.ex("DELETE FROM watch WHERE id=?", r["id"])
    return {"msg": f"{r['name']} silindi", "open": "MON"}


# --- ALRT -----------------------------------------------------------------------------------------------------------------------
@fn("ALRT", "Alarmlar", "Kişisel", opt=PRICED, alias=("ALARM",), topics=("alert", "user", "quotes"), refresh=20, desc="Fiyat, günlük değişim, RSI, hacim, 52 hafta, ortalama kesişimi, KAP, bilanço ve serbest koşul alarmları", ex="THYAO ALRT")
@strict
def alrt(c):
    if c.r and c.args and pf.num(c.args[0]) is not None:              # "THYAO ALRT 340"
        c.p.setdefault("x", c.args.pop(0))
    f = c.opt("f", "Ne olunca", [(k, v[0]) for k, v in al.FIELDS.items() if not c.r or k != "tarama" and not al.fits(c.r, k)], "px", kind="select")
    if c.r and c.r["kind"] in pf.ABROAD:
        pf.live([c.sym])
        if pf.warm([c.sym]):
            c.warn(f"{c.code} fiyat geçmişi indiriliyor; RSI, ortalama ve zirve satırları gelince dolacak")
    oran = c.args.pop(0) if not c.r and c.args and expr.is_expr(c.args[0]) else ""          # "THYAO/XU100 ALRT": oran formda hazır gelir
    q = quotes.get(c.sym or oran) if c.r or oran else None
    out = [_alert_form(c, f, q, oran)] + ([U.custom("kisisel", {"form": "alarm", "k": ""})] if f != "tarama" else [])
    if c.r:
        out.append(_ideas(c, q))
    on, off = [], []
    for a in al.load()[::-1]:
        (on if a["active"] else off).append(a)
    bad = [a for a in on if a["why"]]
    if bad:
        c.warn(f"{len(bad)} alarm okunamadı, denetlenmiyor. Tabloda nedeni yazılı; silip yenisini kur.")
    if c.r:
        on.sort(key=lambda a: a["sym"] != c.sym)
    log_ = udb.rows("SELECT * FROM alert_log ORDER BY id DESC LIMIT 200")
    new = udb.val("SELECT COUNT(*) FROM alert_log WHERE seen=0")
    out.append(_active(c, on))
    if off:
        out.append(U.table("Çalmış ve durdurulmuş alarmlar", [U.col("t", "Alarm", w="wide"), U.col("f", "Son çalma", "dt"), U.col("n", "Not"), U.col("x", "")],
                           [{"t": U.cell(al.text(a), a["why"], cmd="EQS" if a["field"] == "tarama" else f"{a['sym']} GP" if _alive(a["sym"]) else ""), "f": _ts(a["fired"]), "n": a["note"] or None, "x": " ", "_act": ([] if a["why"] or (a["sym"] and not _alive(a["sym"])) else [{"label": "Yeniden kur", "do": "alert_on", "body": {"id": a["id"], "on": True}}]) + [{"label": "Sil", "do": "alert_del", "body": {"id": a["id"]}, "ask": "Silinsin mi?"}]} for a in off], limit=20, search=False, csv=False, nosort=True))
    sec = {a["id"] for a in on + off if a["field"] == "sec"}
    hist = [{"at": _ts(r["at"]), "sym": _known(r["sym"], "ALRT"), "m": U.cell(r["msg"] or "(boş)", cmd=f"{r['sym']} {'KAP' if r['alert'] in sec else 'GP'}" if _alive(r["sym"]) else ""), "s": U.cell("yeni", c="hot") if not r["seen"] else None, "_s": "hl" if not r["seen"] else "", "_act": [{"label": "Gördüm", "do": "alert_seen", "body": {"id": r["id"]}}] if not r["seen"] else None} for r in log_]
    for r in hist:
        if not r["_act"]:
            r.pop("_act")
    out.append(U.table("Bildirim geçmişi" + (f" · {new} yeni" if new else ""), [U.col("at", "Zaman", "dt", al="l"), U.col("sym", "Kod", "sym"), U.col("m", "Bildirim", w="wide"), U.col("s", "")], hist, limit=30, empty="Henüz çalan alarm yok", search=len(hist) > 30, id="gecmis"))
    out.append(U.row(U.form("alert_seen", [{"id": "all", "type": "hidden", "value": True}], "Hepsini gördüm") if new else None, U.form("alert_run", [], "Alarmları şimdi denetle"), U.form("alert_ping", [], "Deneme bildirimi gönder", quiet=True)))
    out.append(U.note("Alarmlar yarım dakikada bir denetlenir; BIST fiyatı yaklaşık 15 dakika gecikmelidir. Yabancı hissenin fiyatı kendi borsası açıkken üç dakikada bir yenilenir; borsası kapalıyken alarm çalmaz, açılıştan önce kurulan alarm o günün bütün hareketine bakar. Uygulama kapalıyken fiyatın değdiği seviye, açılınca gün içi en yüksek ve en düşükten yakalanır ve bir kez bildirilir.", "info"))
    return out


def _what(a: dict) -> str:
    """Alarm metni, sembol ayrı sütundayken: baştaki kod atılır."""
    t, k = al.text(a), al.code_of(a)
    t = t[len(k):].lstrip(": ") if k and t.startswith(k) else t
    return t if a["field"] == "kosul" else tr.upper(t[:1]) + t[1:]


def _gap(f: str, z: dict):
    """Eşiğe uzaklık: fiyat ve oranlarda yüzde, ötekilerde puan. Kazanç değildir, renksiz yazılır."""
    return U.cell(z["gap"], c=" ", f="pct" if f in ("px", "fk", "pddd", "rvol") + al.EVENT else "pp") if z["gap"] is not None else None


def _alert_form(c, f: str, q: Optional[dict], oran: str = "") -> dict:
    nm, unit, tip = al.FIELDS[f]
    abroad = c.r and c.r["kind"] in pf.ABROAD
    F = [{"id": "field", "type": "hidden", "value": f}]
    if f != "tarama":
        F.append({"id": "sym", "label": "Sembol", "type": "sym", "value": _code(c.sym or oran), "hint": "THYAO, SAP.DE" if f != "sec" else "boşsa izleme listem ve portföyüm", "w": 130 if f != "sec" else 260})
    if f in al.CROSS:
        F.append({"id": "op", "label": "Yön", "type": "select", "options": [["~", "Yukarı ya da aşağı"], [">", "Yalnız yukarı"], ["<", "Yalnız aşağı"]], "value": "~"})
    elif f in al.PATH + al.LEVEL + ("fk", "pddd", "dy", "yab_w"):
        F.append({"id": "op", "label": "Yön", "type": "select", "options": [["", "Kendiliğinden"], [">", "Üstüne çıkınca"], ["<", "Altına inince"]], "value": ""})
        v = pf.num(c.p.get("x"))
        dec = inst.decimals(c.r) if c.r else 4
        now = al.look({"sym": c.sym, "field": f, "op": ">", "value": "0"})["v"] if abroad and v is None and f in al.SNAP else None
        if now:
            v = round(now * (1.1 if f == "dy" else 0.9), 1)              # BIST'in hazır eşikleri (F/K 5) öteki borsalarda anlamsız
        if v is None:
            v = round(q["px"], dec) if f == "px" and q and q["px"] else {"pct": -5, "rvol": 3, "rsi": 30, "sma50": 0, "sma200": 0, "hi52": -20, "lo52": 10, "fk": 5, "pddd": 1, "dy": 8, "yab_w": 1}.get(f)
        F.append({"id": "value", "label": f"Eşik, {unit}" if unit != "px" else "Fiyat" + (f", {pf.money(c.r['ccy'])}" if abroad else ""), "type": "num", "value": v if v is not None else "", "w": 110})
    elif f == "kap":
        F.append({"id": "value", "label": "Yalnız şu sözcükler geçerse", "hint": "boşsa hepsi; örnek: geri alım, ihale", "w": 260})
    elif f in ("kosul", "tarama"):
        F.append({"id": "value", "label": "Koşul", "hint": "rsi<30 & fk<8" if f == "kosul" else "endeks=XU100 & rsi<30", "w": 340})
    F += [{"id": "repeat", "label": "Kaç kez", "type": "select", "options": [["0", "Bir kez çalsın"], ["1", "Her seferinde çalsın"]], "value": "1" if f in al.FEED + ("tarama", "sec") else "0"}, {"id": "note", "label": "Not", "hint": "bildirimde görünür", "w": 200}]
    now = f" {borsa.of(c.r).country} borsası {_hours(borsa.of(c.r))}." if abroad else ""      # son fiyat formun canlı satırında
    return U.form("alert_new", F, "Alarm kur", f"{nm} alarmı", id=f"al-{f}-{c.code}", note=tip + "." + now + (" Alan adları `FLDS` ekranında." if f in ("kosul", "tarama") else ""))


def _ideas(c, q: dict) -> dict:
    """Sembol için tek tıkla kurulabilen alarmlar ve geçen yıl kaç kez çalacağı."""
    k, px, d = c.r["kind"], q["px"], inst.decimals(c.r)
    xs = [("px", ">", round(px * 1.05, d)), ("px", "<", round(px * 0.95, d))] if px else []
    xs += [("pct", ">", 5.0), ("pct", "<", -5.0)] + ([("rvol", ">", 3.0)] if not al.fits(c.r, "rvol") else []) + [("rsi", "<", 30.0), ("rsi", ">", 70.0), ("zirve", ">", ""), ("dip", "<", ""), ("x50", "~", ""), ("x200", "~", ""), ("gc", "~", "")]
    if k == "EQ":
        xs += [("bilanco", "~", ""), ("kap", "~", "")]
    if not al.fits(c.r, "sec"):
        xs.append(("sec", "~", ""))
    rows = []
    for f, op, v in xs:
        a = {"id": None, "sym": c.sym, "field": f, "op": op, "value": v}
        try:
            z, p = al.look(a), al.past(c.sym, f, op, v)
        except (UserError, FetchError, NoData, ValueError):
            continue
        rows.append({"t": _what(a), "v": U.cell(al._f(f, z["v"], d), z["t"]) if z["v"] is not None and f not in al.EVENT + al.FEED else U.cell(z["t"] or None), "gap": _gap(f, z), "n": U.cell(len(p), f="n0") if p is not None else None, "last": p[-1] if p else None,
                     "x": U.cell("koşul şu an sağlanıyor", c="warn") if z["hit"] else " ", "_act": [{"label": "Kur", "do": "alert_new", "body": {"sym": c.sym, "field": f, "op": op, "value": v}}]})
    return U.table("Tek tıkla kur", [U.col("t", "Olay"), U.col("v", "Şu an", nm=True), U.col("gap", "Uzaklık", "pct", dec=1, tip="Eşiğe kalan yol: fiyat ve oranlarda yüzde, ötekilerde puan"), U.col("n", "1 yılda", "n0", tip="Tekrarlı kurulmuş olsaydı son bir yılda kaç kez çalardı"), U.col("last", "Sonuncusu", "date", nm=True), U.col("x", "")], rows, search=False, csv=False, nosort=True, note="Çok çalan alarm göz ardı edilir: yılda birkaç kez çalacak bir eşik seç.")


def _ts(x):
    """Kayıttaki zaman damgası; okunamıyorsa boş."""
    return x if pf.day_at(x) else None


def _active(c, on: Sequence[dict]) -> dict:
    rows = []
    for a in on:
        if a["why"]:
            rows.append({"sym": U.cell(al.code_of(a), cmd="ALRT") if a["sym"] else None, "t": al.text(a), "v": U.cell(a["why"], c="bad"), "gap": None, "r": None, "f": None, "c": None, "n": a["note"] or None, "s": U.cell("okunamadı", c="bad"), "_act": [{"label": "Sil", "do": "alert_del", "body": {"id": a["id"]}, "ask": "Silinsin mi?"}]})
            continue
        e = al.ERR.get(a["id"])
        z = {"v": None, "w": None, "gap": None, "hit": None, "t": ""}
        try:
            z = al.look(a)
        except (UserError, FetchError, NoData) as x:
            e = e or str(x)
        except Exception as x:                                         # tek alarm bütün tabloyu götürmesin
            log.exception("Alarm %s gösterilemedi", a["id"])
            e = e or f"Beklenmeyen hata: {type(x).__name__}"
        num = z["v"] is not None and a["field"] not in ("tarama", "kosul") + al.EVENT
        rows.append({"sym": _known(a["sym"], "ALRT") or (U.cell("listem", cmd="MON") if a["field"] == "sec" else U.cell("tarama", cmd=f"EQS {al._val(a)}")), "t": U.cell(_what(a), z["t"], cmd=f"{a['sym']} GP" if _alive(a["sym"]) else ""), "v": U.cell(e, c="bad") if e else al._f(a["field"], z["v"], al._dec(a["sym"])) if num else _cut(z["t"], 60) or None, "gap": _gap(a["field"], z), "r": "her seferinde" if a["repeat"] else "bir kez", "f": _ts(a["fired"]), "c": _ts(a["created"]), "n": a["note"] or None,
                     "s": U.cell("hata", "Denetlenemiyor; nedeni “Şu an” sütununda", "bad") if e else U.cell("koşulda", "Koşul kurulduğunda ya da son çalışında sağlanıyordu; bozulup yeniden sağlanınca çalar", "warn") if z["hit"] else "bekliyor", "_s": "hl" if c.r and a["sym"] == c.sym else "",
                     "_act": [{"label": "Durdur", "do": "alert_on", "body": {"id": a["id"], "on": False}}, {"label": "Sil", "do": "alert_del", "body": {"id": a["id"]}, "ask": "Silinsin mi?"}]})
    return U.table(f"Kurulu alarmlar · {len(on)}" if on else "Kurulu alarmlar", [U.col("sym", "Kod", "sym"), U.col("t", "Alarm", w="wide"), U.col("v", "Şu an"), U.col("gap", "Uzaklık", "pct", dec=1, tip="Eşiğe kalan yol: fiyat ve oranlarda yüzde, ötekilerde puan"), U.col("r", "Kaç kez", nm=True), U.col("f", "Son çalma", "dt", nm=True), U.col("c", "Kuruluş", "dt", nm=True), U.col("n", "Not", nm=True), U.col("s", "Durum")], rows, limit=60, search=len(rows) > 15, id="kurulu", empty="Kurulu alarm yok. Yukarıdaki formla kur; bir ekranda sembolü açıp “ALRT” yazarsan form dolu gelir.")


@action("alert_new")
def alert_new(b):
    rep = b.get("repeat")
    i = al.create(str(b.get("sym") or ""), str(b.get("field") or ""), str(b.get("op") or ""), b.get("value"), str(b.get("note") or ""), None if rep in (None, "") else str(rep) in ("1", "True", "true"))
    a = al.get(i)
    try:
        hit = al.look(a)["hit"]
    except (UserError, FetchError, NoData):
        hit = None
    t = al.text(a)
    return {"msg": "Alarm kuruldu: " + t + (". Koşul şu an zaten sağlanıyor; bozulup yeniden sağlanınca çalacak" if hit else "")}


@action("alert_on")
def alert_on(b):
    al.set_active(int(b.get("id") or 0), bool(b.get("on")))
    return {"msg": "Alarm yeniden kuruldu" if b.get("on") else "Alarm durduruldu"}


@action("alert_del")
def alert_del(b):
    a = al.get(int(b.get("id") or 0))
    udb.ex("DELETE FROM alerts WHERE id=?", a["id"])
    al.ERR.pop(a["id"], None)
    return {"msg": "Alarm silindi"}


@action("alert_seen")
def alert_seen(b):
    if b.get("all"):
        udb.ex("UPDATE alert_log SET seen=1 WHERE seen=0")
    else:
        udb.ex("UPDATE alert_log SET seen=1 WHERE id=?", int(b.get("id") or 0))
    return {}


@action("alert_run")
def alert_run(b):
    return {"msg": "Denetlendi: " + al.run(force=True)}


@action("alert_ping")
def alert_ping(b):
    bus.publish("alert", {"id": 0, "sym": "", "msg": "Deneme bildirimi: alarmlar böyle görünecek", "note": "", "at": time.time()})
    return {}


# --- NOT ------------------------------------------------------------------------------------------------------------------------
def _tags(s: str) -> List[str]:
    return list(dict.fromkeys(x.strip().lstrip("#").lower() for x in (s or "").replace(";", ",").split(",") if x.strip()))


@fn("NOT", "Notlar", "Kişisel", opt=ANY, alias=("NOTLAR", "NOTES"), topics=("user",), refresh=60, desc="Sembole bağlı ya da serbest notlar: etiket, arama, notu yazdığın günden bu yana fiyat", ex="THYAO NOT")
def not_(c):
    i = int(c.p.get("id") or 0) if str(c.p.get("id") or "").isdigit() else 0
    ns = _notes()
    cur = next((n for n in ns if n["id"] == i), None)
    if cur:
        return _note(c, cur)
    if c.args:                                                        # "NOT temettü"
        c.p.setdefault("q", " ".join(c.args))
    q = c.text("q", "Ara", "", w=150)
    al_ = [n for n in ns if not c.r or n["sym"] == c.sym]
    ts: Dict[str, int] = {}
    for n in al_:
        for t in _tags(n["tags"]):
            ts[t] = ts.get(t, 0) + 1
    tag = c.opt("e", "Etiket", [("", "Hepsi")] + [(t, f"{t} ({k})") for t, k in sorted(ts.items(), key=lambda z: (-z[1], z[0]))[:40]], "", kind="select") if ts else ""
    f = tr.fold(q)
    ns = [n for n in al_ if (not tag or tag in _tags(n["tags"])) and (not f or f in tr.fold(f"{n['title']} {n['body']} {n['tags']} {pf.label(n['sym']) if n['sym'] else ''}"))]
    out = [_note_form(c, None)]
    rows = [_note_row(n) for n in ns]
    out.append(U.table(f"{c.code} notları" if c.r else "Notlar", [U.col("d", "Tarih", "date", al="l"), U.col("sym", "Kod", "sym"), U.col("t", "Başlık"), U.col("b", "Not", w="wide"), U.col("g", "Etiket"), U.col("p0", "O günkü fiyat", "px"), U.col("p1", "Şimdi", "px"), U.col("r", "O günden beri", "pct", tip="Notu yazdığın günün kapanışından bugüne, bölünme ve temettü arındırılmış")],
                       rows, limit=60, search=False, empty="Aramaya uyan not yok" if al_ else "Henüz not yok. Bir hisseyi neden aldığını, hangi fiyatta satacağını ya da neyi beklediğini yaz; ekran o günden beri fiyatın ne yaptığını gösterir."))
    if c.r and rows and c.r["kind"] not in ("BOND", "EUB", "MAC"):
        try:
            h = bars.hist(c.sym, tr.ymd(tr.to_date(min(n["d"] or cal.today() for n in ns)) - dt.timedelta(days=180)), fresh=False)
            if len(h["d"]) > 5:
                out.append(U.line("Fiyat ve notların", [U.series(c.code, *U.thin(h["d"], h["c"], 900), kind="area", color=1)], f="px", h=200, marks=[(min(n["d"], h["d"][-1]), n["title"] or "not", "hot") for n in ns if n["d"]], id="fiyat"))
        except (UserError, FetchError):
            pass
    if ns:
        out.append(U.custom("kisisel", {"name": f"notlar-{c.code.lower()}" if c.r else "notlar", "text": _plain(ns), "label": f"{len(ns)} notu metin olarak indir" if len(ns) > 1 else "Notu metin olarak indir"}))
    return out


def _notes() -> List[dict]:
    """Notlar, son değişen önce. d: yazıldığı gün, okunamıyorsa 0. Kodu değişen hissenin notu yeni koda bağlanır."""
    rs, out = pf.renames(), udb.rows("SELECT * FROM notes ORDER BY updated DESC, id DESC")
    for n in out:
        n["d"] = pf.day_at(n["created"])
        n["created"], n["updated"] = n["created"] if n["d"] else None, n["updated"] if pf.day_at(n["updated"]) else None
        n["sym"] = pf.renamed(n["sym"], n["d"], rs) if n["sym"] else None
    return out


def _note_row(n: dict) -> dict:
    d = n["d"]
    r = {"d": d or None, "sym": _known(n["sym"], f"NOT id={n['id']}"), "t": U.cell(n["title"] or "(başlıksız)", cmd=f"NOT id={n['id']}"), "b": U.cell((n["body"] or "").replace("\n", " ")[:220] or None, cmd=f"NOT id={n['id']}"), "g": ", ".join(_tags(n["tags"])) or None,
         "_act": [{"label": "Sil", "do": "note_del", "body": {"id": n["id"]}, "ask": "Silinsin mi?"}]}
    if n["sym"] and d:
        try:
            h = bars.hist(n["sym"], tr.ymd(tr.to_date(d) - dt.timedelta(days=15)), adj="all", fresh=False)
            i, q = bisect_right(h["d"], d) - 1, quotes.get(n["sym"])
            if i >= 0 and h["c"][i] and q["px"]:
                r0 = bars.hist(n["sym"], h["d"][i], h["d"][i], adj="none", fresh=False)["c"][0]
                r.update(p0=r0, p1=q["px"], r=(q["px"] / h["c"][i] - 1) * 100 if n["sym"][:3] != "RT:" else None, _d=q.get("dec"))
        except (UserError, FetchError, IndexError):
            pass
    return r


def _note_form(c, n: Optional[dict]) -> dict:
    x = n or {}
    return U.form("note_save", ([{"id": "id", "type": "hidden", "value": n["id"]}, {"id": "rev", "type": "hidden", "value": _edited(n["id"]), "keep": True}] if n else []) + [{"id": "sym", "label": "Sembol (varsa)", "type": "sym", "value": _code(x.get("sym") or c.sym or ""), "w": 110}, {"id": "title", "label": "Başlık", "value": x.get("title") or "", "w": 260}, {"id": "tags", "label": "Etiketler", "value": x.get("tags") or "", "hint": "fikir, bilanço", "w": 160},
                                                {"id": "body", "label": "Not", "type": "area", "rows": 12 if n else 4, "value": x.get("body") or ""}], "Kaydet" if n else "Not ekle", "Notu düzenle" if n else "Yeni not", id=f"not{n['id']}" if n else f"not-{c.code}")


def _note(c, n: dict):
    r = _note_row(n)
    c.sub = n["title"] or ""
    info = [("Yazıldı", n["created"], "dt"), ("Değişti", n["updated"], "dt") if n["updated"] and n["updated"] - (n["created"] or 0) > 60 else None, ("Sembol", _known(n["sym"], "NOT"), "sym") if n["sym"] else None, ("O günkü fiyat", r.get("p0"), "px") if r.get("p0") else None, ("Şimdi", r.get("p1"), "px") if r.get("p1") else None, ("O günden beri", r.get("r"), "pct") if r.get("r") is not None else None,
            ("Etiket", r["g"], "str") if r["g"] else None, ("Bütün notlar", "listeye dön", "str", None, None, f"{n['sym']} NOT" if n["sym"] else "NOT")]
    return [U.text(n["title"] or "Not", n["body"] or ""), U.kv("", info, cols=4), _note_form(c, n), U.custom("kisisel", {"name": "not", "text": _plain([n]), "label": "Metin olarak indir"})]


def _plain(ns: Sequence[dict]) -> str:
    out = []
    for n in ns:
        out.append("\n".join(x for x in (f"{n['title'] or '(başlıksız)'}", (tr.day(n["d"]) if n["d"] else "tarihsiz") + (f" · {n['sym'].split(':')[-1]}" if n["sym"] else "") + (f" · {', '.join(_tags(n['tags']))}" if n["tags"] else ""), "", n["body"] or "") if x is not None))
    return ("\n\n" + "-" * 40 + "\n\n").join(out)


def _edited(i: int) -> str:
    """Notun son değiştiği an; form bununla açılır, kaydederken aynı değilse arada biri yazmıştır."""
    return repr(udb.val("SELECT updated FROM notes WHERE id=?", i))


@action("note_save")
def note_save(b):
    title, body = str(b.get("title") or "").strip()[:200], str(b.get("body") or "").strip()[:50000]
    if not title and not body:
        raise UserError("Not boş")
    s = str(b.get("sym") or "").strip()
    sym = (pf.typed(s) or inst.resolve(s))["sym"] if s else None
    i, now, tags = int(b.get("id") or 0), time.time(), ", ".join(_tags(str(b.get("tags") or "")))[:300]
    if i:
        with udb.tx():
            if not udb.val("SELECT 1 FROM notes WHERE id=?", i):
                raise UserError("Not bulunamadı; silinmiş olabilir", 404, "Yazdıkların formda duruyor; kopyalayıp yeni not olarak ekleyebilirsin.")
            if b.get("rev") and str(b["rev"]) != _edited(i):
                raise UserError("Bu not sen açtıktan sonra değişti; üzerine yazılmadı", 409, "Yazdığını kopyala, notu listeden yeniden aç ve ekle.")
            udb.ex("UPDATE notes SET sym=?,title=?,body=?,tags=?,updated=? WHERE id=?", sym, title, body, tags, now, i)
        return {"msg": "Not kaydedildi", "open": f"NOT id={i}"}
    udb.ex("INSERT INTO notes(sym,title,body,tags,created,updated) VALUES(?,?,?,?,?,?)", sym, title, body, tags, now, now)
    return {"msg": "Not eklendi"}


@action("note_del")
def note_del(b):
    i = int(b.get("id") or 0)
    if not udb.val("SELECT 1 FROM notes WHERE id=?", i):
        raise UserError("Not bulunamadı", 404)
    udb.ex("DELETE FROM notes WHERE id=?", i)
    return {"msg": "Not silindi", "open": "NOT"}

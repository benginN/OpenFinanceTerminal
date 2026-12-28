"""Taramayı sınayan ekranlar: EQBT (geçmişte), DON (bugünden ileriye)"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from .. import dil
from ..core import cal, settings, tr
from ..core.db import mdb, udb
from ..core.errors import FetchError, UserError
from ..core.log import log
from ..model import borsa, donuk, evren, inst, market, metrics, quotes, screen, sina, stats, surum, uyelik
from ..model import strat as T
from . import _olcut as O
from . import action, fn
from . import ui as U
from ._ortak import ago
from ._pazar import SIM, pick
from .strateji import _begin, _key, daily, dunya, hazir
from .tarayici import READY

# === EQBT =========================================================================================================
AYNI = 1.0                                                   # yıllık getiri farkı bundan küçükse "aynı" denir, puan
HESAP = hashlib.sha1(Path(__file__).read_bytes() + Path(sina.__file__).read_bytes() + Path(screen.__file__).read_bytes()).hexdigest()[:10]
# Yurt dışında yalnız fiyata bakan ölçütler geçmişte sınanabilir
DUNYA = [("Momentum", "rs3>5 & sma200>0 & hi52>-10", "Endeksten güçlü, uzun ortalamanın üstünde, zirveye yakın"), ("Zirvesinde", "hi52>-3", "52 hafta zirvesine en çok %3 uzak"), ("Sakin", "sira(vol250)<25", "Oynaklığı en düşük dörtte bir"),
         ("Endekse az duyarlı", "sira(beta)<25", "Betası en düşük dörtte bir"), ("Çok düşmüş", "hi52<-30", "52 hafta zirvesinin en az %30 altında"), ("Aşırı satılmış", "rsi<35", "RSI 35'in altında")]


class Yer(NamedTuple):
    """Sınamanın evreni ve kıyası"""
    b: borsa.Borsa
    u: str                                                   # BIST: "", XU100, XU030; dünya: sina.havuz kimliği
    ad: str
    kiyas: str                                               # grafikte ve tabloda endeksin adı
    komut: str                                               # EQBT ve EQS'nin başına yazılacak evren

    @property
    def tr(self) -> bool:
        return self.b.id == "TR"


def _gecmis(y: Yer) -> tuple:
    """Geçmiş tablo, fiyat serileri, dünyada evrenin bilgisi"""
    if not y.tr:
        return dunya(y.u, y.ad)
    return hazir("gecmis:TR", y.ad, sina.yukle, sina.kur), T.cross(), {}


def _hesap(y: Yer, q: str, per: str, en: int, sira: str, yil: str, fee: float, tick: Optional[Callable[[int, int], None]] = None) -> dict:
    """Sınamanın saklanan özeti; ekran yalnız bunu yazar."""
    g, x, z = _gecmis(y)
    s = sina.sina(g, x, sina.olcutler(q), per, en, sira, fee, ago(years=int(yil)) if yil != "0" else 0, y.b.ccy, tick)
    n, kod = len(s.d), g.kodlar
    ix = sorted({round(i * (n - 1) / min(n - 1, 520)) for i in range(min(n, 521))})
    al = lambda v, k=100.0: [round(v[i] * k, 3) for i in ix] if v else None
    don = []
    for m, (p, js) in enumerate(zip(s.ds, s.sec)):
        don.append({"d": x.days[p.i], "a": x.days[p.a], "z": x.days[p.z], "r": s.net[m] * 100, "m": s.m[m] * 100, "u": s.u[m] * 100, "k": s.t.kacan(m), "dolu": s.t.dolu[m], "tam": p.tam, "h": [[kod[p.k][j], round(p.r[j] * 100, 2)] for j in js]})
    kat = sina.katkilar(s)
    say = [len(js) for js, ok in zip(s.sec, s.t.dolu) if ok]
    return {"d": [s.d[i] for i in ix], "eq": al(s.eq), "ix": al(s.ix), "hep": al(s.hep), "nakit": al(s.nakit), "M": s.M, "fark": s.fark, "sinav": s.sinav, "yil": sina.yillar(s), "don": don, "kat": kat[:8], "eksi": [k for k in kat[::-1][:4] if k["k"] < 0], "kisi": len(kat),
            "turn": stats.mean(s.turn[1:]) if len(s.turn) > 1 else 0.0, "say": [min(say), stats.mean(say), max(say)], "bos": sum(1 for k in say if not k), "havuz": stats.mean([len(h) for h in s.t.kapsam()]), "tablosuz": len(g.tablosuz) if sina.tablo_ister(s.t.os) else 0,
            "temettu": bool(g.temettu), "uye": z.get("uye"), "var": len(x.C) if not y.tr else 0, "endeksli": y.tr or z["endeksli"], "temettulu": z.get("temettulu")}


def _hukum_eqbt(z: dict, y: Yer, per: str) -> Tuple[str, str]:
    """Sonucun cümlesi ve rengi: ne getirdi, kıyas ne getirdi, farkı ölçütler mi yaptı, rastlantı olabilir mi."""
    M, n, k = z["M"], len(z["sinav"]), sum(1 for q in z["sinav"] if q["ok"])
    a, i, h = M["liste"]["cagr"], M["endeks"]["cagr"], M["hep"]["cagr"]
    A, I, H = tr.pct(a, 1), tr.pct(i, 1), tr.pct(h, 1)
    if y.tr:
        say = f"Bu taramayı her çeyrek yenileseydin yılda {A} getirirdi; BIST 100 aynı dönemde yılda {I} getirdi." if per == "C" else f"Bu taramayı her ay yenileseydin yılda {A} getirirdi; BIST 100 aynı dönemde yılda {I} getirdi."
        f = a - i
        if f > AYNI and h >= a - AYNI:
            say += f" Ama aynı havuzdaki bütün hisseleri hiç seçmeden alsan da {H} olurdu: fark ölçütlerden gelmiyor."
        elif f <= -AYNI:
            say += " Ölçütler geçmişte işe yaramamış."
        elif f <= AYNI:
            say += " Arada fark yok denebilir."
    else:
        say = f"Bugünkü üyelerden her çeyrek bu ölçütlere uyanları alsaydın yılda {A} getirirdi; aynı üyelerin hepsi yılda {H} getirdi." if per == "C" else f"Bugünkü üyelerden her ay bu ölçütlere uyanları alsaydın yılda {A} getirirdi; aynı üyelerin hepsi yılda {H} getirdi."
        f = a - h
        say += " Seçmek geçmişte işe yaramamış." if f <= -AYNI else " Arada fark yok denebilir." if f <= AYNI else ""
    guc = k >= n - 1 and f > AYNI
    say += " " + (f"{n} güvenilirlik sınamasından {k} tanesini geçti; rastlantıya benzemiyor ama gelecek için söz de değil." if guc else f"{n} güvenilirlik sınamasından {k} tanesini geçti; sonuç rastlantı olabilir." if f > AYNI else f"{n} güvenilirlik sınamasından {k} tanesini geçti.")
    return say, "good" if guc and (not y.tr or a - h > AYNI) else "warn" if k * 2 < n else "info"


def _sinavlar(z: dict, y: Yer) -> List[dict]:
    """Güvenilirlik sınamaları, BTST'dekilerin tarama karşılığı"""
    out, kiyas = [], y.kiyas if y.tr else "bütün üyeler"

    def add(ok: bool, k: str, v: str, n: str) -> None:
        out.append({"k": k, "v": U.cell(("✓ " if ok else "! ") + v, c="good" if ok else "warn"), "n": n, "ok": ok})
    P = lambda v: tr.fmt(v, 1, True)
    for q in z["sinav"]:
        k, ok = q["k"], q["ok"]
        if k == "deneme":
            add(ok, "Yeterince deneme var mı?", f"{q['n']} dönem, her birinde ortalama {tr.fmt(q['ort'], 0)} hisse", "En az 20 dönem ve 5 hisse olmadan sonuç rastlantıdan ayırt edilemez")
        elif k == "fark":
            add(ok, "Fark dalgalanmadan büyük mü?", f"{q['n']} dönemin {q['isabet']} tanesinde önde · t {tr.fmt(q['t'], 1)}", "Dönem dönem farkların ortalaması; t 2'nin altındaysa fark şansla açıklanabilir")
        elif k == "son":
            add(ok, "Son yıllarda da çalışıyor mu?", f"son %30'da yılda {P(q['son'])} puan, öncesinde {P(q['ilk'])}", "Geçmişe uydurulmuş tarama ilk dönemde iyi, son dönemde kötü çıkar")
        elif k == "komsu":
            add(ok, "Eşikler biraz değişse?", f"{q['n']} denemenin {q['gecen']} tanesi de önde", "Her eşik %20 aşağı ve yukarı oynatıldı. Sonuç bozuluyorsa eşik şansa denk gelmiştir")
        elif k == "iki":
            add(ok, "Bir iki hisseye mi bağlı?", f"en iyi ikisi olmasa yılda {P(q['fark'])} puan", "En çok kazandıran iki alım: " + ", ".join(f"{a} ({tr.month(d // 100, True)}, {tr.pct(r, 0, True)})" for a, d, r in q["kim"]))
        elif k == "rast":
            add(ok, "Rastgele seçimden iyi mi?", f"{q['n']} rastgele listenin %{tr.fmt(q['gecilen'], 0)} kadarını geçti", f"Aynı havuzdan aynı sayıda hisse kurayla seçildi; ortadaki yılda {tr.pct(q['orta'], 1)}. %90'ı geçmeyen sonuç kurayla da çıkabilir")
    return out


def _yer(b: borsa.Borsa, u: str) -> Yer:
    if b.id == "TR":
        return Yer(b, u, {"XU100": "BIST 100", "XU030": "BIST 30"}.get(u, "Borsa İstanbul"), "BIST 100", {"XU100": "BIST 100", "XU030": "BIST 30"}.get(u, "BIST"))
    ix = uyelik.get(u)
    return Yer(b, u, ix.name if ix else f"{b.country}, en büyük {sina.BUYUK} şirket", (inst.get(b.idx) or {}).get("name") or "Endeks" if not ix else ix.name, tr.upper(b.country) if not ix else ix.name)


def _komut(y: Yer, q: str, /, **p) -> str:
    """Aynı sınamayı başka seçenekle açan komut"""
    return " ".join([f"EQBT {y.komut} {dil.olcut(q)}".strip()] + [f"{k}={v}" for k, v in p.items() if v not in ("", None)])


def _anahtar(y: Yer, tam: str, per: str, en: int, sira: str, yil: str, fee: float, tag: str) -> str:
    return f"eqbt:{y.b.id}:{y.u}:" + _key(tam, per, en, sira, yil, round(fee, 6), tag, HESAP)


def _maliyet() -> float:
    return settings.get("commission_bps") / 100 + 0.10


def prepare(ctx=None) -> str:
    """Geçmiş tabloyu ay dönünce yeniler, EQBT'nin açılıştaki sınamasını önceden hesaplar; ekran ilk açılışta beklemesin."""
    r = sina.job(ctx)
    for id in sina.dunyalar():
        if sina.dunya_bayat(id) and not (ctx and ctx.stopping):
            try:
                sina.dunya_kur(id)
            except (UserError, FetchError) as e:
                log.info("%s geçmişi yenilenemedi: %s", id, e)
    g = sina.yukle()
    if g:
        y, q, fee, day = _yer(borsa.need("TR"), ""), READY[0][1], _maliyet() / 100, surum.rev()
        k = "strat:" + _anahtar(y, q, "C", 0, "", "0", fee, g.tag)
        if not mdb.val("SELECT 1 FROM kv WHERE k=? AND as_of=?", k, day):
            _begin(k, day, lambda tick: _hesap(y, q, "C", 0, "", "0", fee, tick), True)["done"].wait(300)
    return r


@fn("EQBT", "Tarama testi", "Analiz", alias=("TARAMATESTI", "SCREENTEST"), topics=("snap", "eod"),
    desc="Bir hisse taramasını geçmişte her çeyrek o gün bilinen verilerle yeniden uygular: ne getirdi, endeksi geçti mi, sonuç rastlantı olabilir mi", ex="EQBT BIST fk<8 & roe>20")
def eqbt(c):
    """Her dönem sonunda ölçütler o gün bilinen verilerle uygulanır, uyan hisseler ertesi günün kapanışından eşit ağırlıkla alınır, dönem sonunda liste yenilenir.
    Borsa İstanbul'da sınama tamdır: o günkü şirketler (sonradan borsadan çıkanlar dahil), o güne kadar açıklanmış tablolar, o günkü endeks üyeleri.
    Yurt dışında geçmiş tablolar ve geçmiş üyelik elde olmadığı için yalnız fiyata bakan ölçütler, bugünkü üyelerle sınanır; sonuç olduğundan iyi görünür."""
    q = O.coz(c)
    b = pick(c, "TR", ix=True)                                   # tam sınama yalnız Borsa İstanbul'da; adı yazılmayan evren odur
    if q is None:
        q = " ".join(c.args) or (READY[0][1] if b.id == "TR" else DUNYA[0][1])
    es = [("", "Bütün hisseler"), ("XU100", "BIST 100"), ("XU030", "BIST 30")] if b.id == "TR" else sina.havuzlar(b)
    if b.id == "TR" and "u" not in c.p:                          # EQBT BIST 30 fk<8: endeks evren denetimine geçer
        m = re.match(r"(?i)endeks\s*=\s*(XU100|XU030)\s*(?:&\s*(?!$)|$)", q)
        if m and not re.search(r"\||\bveya\b", q):
            c.p["u"], q = tr.upper(m[1]), q[m.end():] or "fk>0"
            c.p["q"] = c.sakla["q"] = q
    y = _yer(b, c.opt("u", "Evren", es, es[0][0], "select" if len(es) > 5 else "seg"))
    c.sub = y.ad
    err, os = "", []
    try:
        os = sina.olcutler(q)
    except UserError as e:
        err = str(e) + (f" {e.hint}" if e.hint else "")
    no = dict(sina.engel(os, not y.tr))
    parts = [{"q": dil.olcut(o.q), "ad": a, "s": t, "no": no.get(o.q, "")} for o in os for a, t in [O.cumle(o.q, SIM.get(b.ccy, b.ccy), not y.tr)]]
    fields = screen.fields(("sektor", "kol", "endeks") if y.tr else ("sektor", "kol", "ulke"), None if y.tr else set(sina.FIYAT))
    ready = [r for r in READY if not sina.engel(sina.olcutler(r[1]))] if y.tr else DUNYA
    duzen = U.custom("eqs", {"sina": 1, "q": q if err else dil.olcut(q), "err": err, "parts": parts, "fields": [f for f in fields if f["id"] not in sina.YOK], "cols": [], "m": b.id, "u": y.u, "ready": [{"n": a, "q": dil.olcut(t), "d": x} for a, t, x in ready], "saved": [], "ccy": y.b.ccy})
    if err:
        return [duzen]
    if no:
        return _olmaz(c, y, q, os, no, duzen, ready)
    per = c.opt("per", "Yenileme", [("C", "Üç ayda bir"), ("A", "Her ay")], "C")
    yil = c.opt("y", "Dönem", [("0", "Tümü"), ("5", "5 yıl"), ("3", "3 yıl")])
    en = int(c.opt("n", "Kaç hisse", [("0", "Uyanların hepsi"), ("10", "10"), ("20", "20"), ("30", "30")], "0", tip="Uyanlar bundan çoksa aşağıdaki ölçüte göre en öndekiler alınır."))
    adlar = [f for f in dict.fromkeys([f for o in os for f in o.f if f not in screen.TEXT] + (["fk", "roe", "mcap"] if y.tr else []) + ["rs3", "vol250"]) if f in sina.alanlar()]
    sira = c.opt("sira", "Sıra", [(f, _siralar(f)) for f in adlar], adlar[0], "select") if en else ""
    fee = c.num("mal", "Maliyet %", _maliyet(), 0, 5, w=56, tip="Alınan ya da satılan tutar başına komisyon ve kayma.") / 100
    c.src("Borsa İstanbul" if y.tr else "Yahoo Finance", surum.last() if y.tr else borsa.last_day(b), "eod")
    tam = f"endeks={y.u} & {q}" if y.tr and y.u else q
    g = _gecmis(y)[0]
    z = daily(c, _anahtar(y, tam, per, en, sira, yil, fee, g.tag), lambda tick: _hesap(y, tam, per, en, sira, yil, fee, tick))
    ops = {"per": per if per != "C" else "", "y": yil if yil != "0" else "", "n": en or "", "sira": sira if en else ""}
    if str(c.p.get("d") or "").isdigit():
        return _gun(c, y, q, os, z, g, int(c.p["d"]), ops)
    return _tam(c, y, q, tam, os, z, per, fee, duzen, ops)


def _siralar(f: str) -> str:
    """Sıralama seçeneğinin adı: F/K, düşükten"""
    n = market.field(f)[0]
    return f"{n}, düşükten" if sina._yon(f) < 0 else f"{n}, yüksekten"


def _tam(c, y: Yer, q: str, tam: str, os: List[sina.Olcut], z: dict, per: str, fee: float, duzen: dict, ops: dict) -> List[dict]:
    M, ch = z["M"], _sinavlar(z, y)
    L, I, H = M["liste"], M["endeks"], M["hep"]
    say, ton = _hukum_eqbt(z, y, per)
    out: List[dict] = [U.note(say, ton)]
    if not y.tr:
        out.append(U.note("Bugün ayakta kalanlarla yapıldı, sonuç olduğundan iyi görünür. Arada batan, satılan ya da endeksten çıkarılan şirketler bu listede yok. Bu yüzden endeksle değil, aynı şirketlerin hepsiyle kıyasla.", "warn"))
    out.append(duzen)
    k = sum(1 for r in ch if r["ok"])
    kiyas, R = (y.kiyas, I) if y.tr else ("hepsi", H)
    pc = lambda v: tr.pct(v, 1, True)
    out.append(U.tiles([("Yıllık getiri", L["cagr"], "pct", f"{kiyas} {pc(R['cagr'])}"), ("Yıllık fark", z["fark"], "pp", "puan, maliyet sonrası", "str", "Listenin yıllık getirisi eksi kıyasınki"), ("Reel yıllık", L.get("real"), "pct", f"{kiyas} {pc(R.get('real'))}", "str", "TÜFE'den arındırılmış") if L.get("real") is not None else None,
                        ("En sert düşüş", L["dd"], "pct", f"{kiyas} {pc(R['dd'])}", "str", f"{tr.day(L['peak'])} tepesinden {tr.day(L['low'])} dibine. " + (f"{tr.day(L['rec'])} günü geri alındı." if L["rec"] else "Henüz geri alınmadı.")),
                        ("Listede", z["say"][1], "n0", f"hisse; en az {z['say'][0]}, en çok {z['say'][2]}"), ("Yenilenen pay", z["turn"] * 100, "pc", "her dönemde", "str", f"Her yenilemede listenin değişen payı. Alım satım maliyeti yılda yaklaşık {tr.fmt(z['turn'] * 2 * fee * 100 * sina.PER[per][1], 1)} puan."), ("Güvenilirlik", f"{k} / {len(ch)}", "str", "sınamayı geçti")]))
    son = next((r["gun"] for r in z["sinav"] if r["k"] == "son"), 0)
    ss = [U.series("Bu tarama", z["d"], z["eq"], color=1)] + ([U.series("BIST 100, temettü dahil" if z["temettu"] else "BIST 100", z["d"], z["ix"], color=2), U.series("Seçmeden, havuzun hepsi", z["d"], z["hep"], color=4)] if y.tr else [U.series("Aynı üyelerin hepsi", z["d"], z["hep"], color=2)] + ([U.series(y.kiyas, z["d"], z["ix"], color=4)] if z["endeksli"] else []))
    if z["nakit"]:
        ss.append(U.series("Gecelik faiz", z["d"], z["nakit"], color="mute", dash=True))
    out.append(U.line({"TRY": "100 liranın değeri", "USD": "100 doların değeri", "EUR": "100 avronun değeri", "GBP": "100 sterlinin değeri", "JPY": "100 yenin değeri"}.get(y.b.ccy, "100 birimin değeri"), ss, f="n0", h=300, log=True, logon=max(z["eq"]) > 400, marks=[(son, "Son %30'luk dönemin başı")] if son else []))
    out.append(U.table("Sonuca ne kadar güvenilir?", [U.col("k", "Sınama"), U.col("v", "Sonuç"), U.col("n", "Neden önemli", w="wide", nm=True)], ch, nosort=True, search=False))
    out.append(_simdi(c, y, q, len(z["don"][-1]["h"])))
    rows = [dict(r, y=str(r["y"]), f=r["r"] - r["m" if y.tr else "u"], _s="" if r["tam"] else "mute") for r in z["yil"][::-1]]
    out.append(U.table("Yıl yıl", [U.col("y", "Yıl"), U.col("r", "Bu tarama", "pct", dec=1)] + ([U.col("m", "BIST 100", "pct", dec=1), U.col("f", "Fark", "pp", dec=1, heat=True), U.col("u", "Seçmeden", "pct", dec=1, tip="Havuzdaki bütün hisseler eşit ağırlıkla")] if y.tr else [U.col("u", "Üyelerin hepsi", "pct", dec=1), U.col("f", "Fark", "pp", dec=1, heat=True)] + ([U.col("m", y.kiyas, "pct", dec=1)] if z["endeksli"] else [])) + [U.col("dd", "Yıl içi düşüş", "pct", dec=1), U.col("n", "Hisse", "n0")],
                       rows, nosort=True, search=False, note="Soluk yıllar eksiktir: sınama yıl ortasında başlar ya da yıl sürüyor."))
    rows = [{"d": U.cell(p["d"], cmd=_komut(y, q, d=p["d"], **ops), f="date"), "n": len(p["h"]), "r": p["r"], "m": p["m"] if y.tr else p["u"], "f": p["r"] - (p["m"] if y.tr else p["u"]), "i": _uc(p, max), "k": _uc(p, min), "_s": "mute" if not p["dolu"] else "", "_cmd": _komut(y, q, d=p["d"], **ops)} for p in z["don"]]
    out.append(U.table("Dönem dönem", [U.col("d", "Seçimin günü", "date"), U.col("n", "Hisse", "int"), U.col("r", "Bu tarama", "pct", dec=1), U.col("m", "BIST 100" if y.tr else "Üyelerin hepsi", "pct", dec=1), U.col("f", "Fark", "pp", dec=1, heat=True), U.col("i", "En iyi", nm=True), U.col("k", "En kötü", nm=True)], rows, sort=["d", -1], limit=8, search=False,
                       note="Satıra tıklarsan o gün hangi hisselerin seçildiği açılır." + (" En yeni dönem sürüyor." if not z["don"][-1]["tam"] else "") + (" Soluk dönemlerde ölçütlerin o günkü değeri elde yoktu; liste değiştirilmedi, güvenilirlik sınamalarına katılmadı." if any(not p["dolu"] for p in z["don"]) else "")))
    ad = lambda k: (inst.get(("EQ:" if y.tr else "US:" if "." not in k["c"] else "INT:") + k["c"]) or {}).get("name")
    pre = "EQ:" if y.tr else "US:" if y.b.id == "US" else "INT:"
    kat = [{"c": U.link(k["c"], pre + k["c"]), "ad": ad(k), "n": k["n"], "k": k["k"], "b": k["best"], "d": k["d"]} for k in z["kat"] + z["eksi"][::-1]]
    out.append(U.table("Sonucu kim taşıdı?", [U.col("c", "Kod", "sym"), U.col("ad", "Ad", nm=True), U.col("k", "Katkısı", "pp", dec=1, tip="Dönem getirisinin listedeki payı, dönemlerin toplamı"), U.col("n", "Kaç dönem", "int"), U.col("b", "En iyi dönemi", "pct", dec=0), U.col("d", "Alındığı gün", "date", nm=True)], kat, sort=["k", -1], search=False,
                       note=f"Sınama boyunca {z['kisi']} ayrı hisse seçildi. En çok kazandıranlar ve kaybettirenler."))
    out.append(_yontem(y, os, z, per, fee))
    return out


def _uc(p: dict, f: Callable) -> Optional[str]:
    if not p["h"]:
        return None
    k, r = f(p["h"], key=lambda h: h[1])
    return f"{k} {tr.pct(r, 0, True)}"


def _simdi(c, y: Yer, q: str, once: int) -> dict:
    """Aynı ölçütler bugün: kaç hisse uyuyor, dondurma düğmesi. Geçmişteki sonuç kanıt değildir; bugünden izlenen liste bir süre sonra kanıt olur."""
    try:
        W = evren.of(y.b.id, "" if y.tr or y.u.startswith("@") else y.u)
        cur = W.run(f"endeks={y.u} & {q}" if y.tr and y.u else q)[0]
    except UserError:
        cur = []
    pre = "EQ:" if y.tr else "US:" if y.b.id == "US" else "INT:"
    if not cur:
        return U.note(["Bugün bu ölçütlere uyan hisse yok. ", {"cmd": f"EQS {y.komut} {dil.olcut(q)}", "l": "Taramayı aç"}])
    f = [{"id": k, "type": "hidden", "value": v} for k, v in (("syms", ",".join(pre + k for k in cur[:donuk.EN_COK])), ("q", q), ("m", y.b.id), ("u", "" if y.u.startswith("@") else y.u))]
    return U.row(U.note([f"Bugün bu ölçütlere {len(cur)} hisse uyuyor. ", {"cmd": f"EQS {y.komut} {dil.olcut(q)}", "l": "Listeyi aç"}, ". Geçmişteki sonuç kanıt değildir: listeyi bugün dondurursan gerçek sonucunu birkaç ay sonra görürsün."]), U.form("donuk_new", f, "Dondur, bugünden izle", quiet=True), w=[2, 1])


def _yontem(y: Yer, os: List[sina.Olcut], z: dict, per: str, fee: float) -> dict:
    p = z["don"]
    x = [f"{tr.day(p[0]['a'])} – {tr.day(p[-1]['z'])}, {len(p)} dönem. Ölçütler dönemin son kapanışıyla uygulanır; uyanlar ertesi işlem gününün kapanışından, eşit ağırlıkla alınır. Her alımda ve satımda %{tr.fmt(fee * 100, 2)} maliyet düşülür. Kıyaslardan maliyet düşülmez."]
    if y.tr:
        x.append("Evren o gün borsada işlem gören bütün hisselerdir; sonradan borsadan çıkanlar dahildir ve son işlem fiyatından satılmış sayılır. Birden çok pay grubu olan şirketin (İş Bankası, Kardemir) yalnız ana grubu alınır. BIST 100 ve BIST 30 ölçütleri o günkü üyelere bakar." + (f" {z['tablosuz']} şirketin mali tablosu elde yok, çoğu borsadan çıkmış: bu ölçütlerle hiç seçilemezler, “seçmeden” ortalamasına da katılmazlar." if z["tablosuz"] else ""))
        if any(f in metrics.CAT or f in sina.PUAN for o in os for f in o.f):
            x.append("Mali tablo, KAP'ta yayımlandığı günden önce kullanılmaz; yayım günü bilinmeyen eski raporda yasal son gün alınır. Tablolar kaynağın bugünkü hâlidir: sonradan düzeltilmiş olabilir.")
        x.append("Getiriler temettü dahildir" + ("; BIST 100'e de üyelerinin temettüsü eklenmiştir" if z["temettu"] else "") + ". Ölçütlerdeki TL tutarlar bugünün parasıyladır: 20 mn TL eşiği geçmişte aynı alım gücündeki daha küçük tutara karşılık gelir.")
        x.append("Ertesi gün tavanda kilitli kalan ya da işlem görmeyen hisse alınmaz" + (f" ({sum(q['k'] for q in p)} kez oldu)" if sum(q["k"] for q in p) else "") + "; tabanda kilitli kalan satılamaz, elde kalır. Küçük hissede büyük emrin fiyatı oynatması hesaba katılmaz.")
        x.append("Sektörler bugünkü sınıflamadır. " + ("Uyan hisse çıkmayan dönemde para gecelik faizde bekler." if z["bos"] else "Her dönemde uyan hisse çıktı."))
    else:
        x.append(f"Evren bugünkü {z['uye']} şirkettir" + (f"; {z['var']} tanesinin fiyat geçmişi bulundu" if z["var"] < z["uye"] else "") + ". Geçmişte üye olup çıkarılanlar yoktur, bugünkü üyelerin bir bölümü de o yıllarda üye değildi. Getiriler temettüsüzdür.")
        x.append(f"{y.kiyas} çizgisi temettüyü içerir, hisselerin getirisi içermez: karşılaştırırken aklında olsun." if z["temettulu"] and z["endeksli"] else f"{y.kiyas} çizgisi de temettüsüzdür." if z["endeksli"] else "Endeksin uzun geçmişi elde yok, bu yüzden çizilmedi. Endekse bakan ölçütler (endeksten güçlü, beta) üyelerin ortalamasına göre hesaplandı.")
        x.append("Uyan hisse çıkmayan dönemde para gecelik faizde bekler." if z["bos"] else "Her dönemde uyan hisse çıktı.")
    if y.tr:
        x.append(f"“Seçmeden” çizgisi havuzun hepsidir: yalnız büyüklük, işlem tutarı, sektör ve endeks ölçütlerini geçen hisseler, eşit ağırlıkla; dönem başına ortalama {tr.fmt(z['havuz'], 0)} hisse. Küçük hisseler endeksten çok yükseldiğinde bu çizgi de endeksi geçer; o zaman endeksi geçmek ölçütlerin başarısı sayılmaz.")
    x.append("Birçok tarama dener, en iyisini seçersen onun geçmişi şansla da iyi görünür. Bir ölçütü önce nedenini düşünerek yaz, sonra sına.")
    return U.text("Nasıl hesaplandı?", "\n".join(x))


def _gun(c, y: Yer, q: str, os: List[sina.Olcut], z: dict, g, d: int, ops: dict) -> List[dict]:
    """Geçmişteki tek seçim: o gün hangi hisseler, hangi değerlerle, sonra ne oldu."""
    n = next((i for i, p in enumerate(z["don"]) if p["d"] == d), None)
    if n is None:
        raise UserError(f"{tr.day(d)} bu sınamanın seçim günlerinden biri değil", hint=f"`{_komut(y, q, **ops)}|Sınamanın tamamını aç`")
    p, bag = z["don"][n], []
    if n:
        bag += [{"cmd": _komut(y, q, d=z["don"][n - 1]["d"], **ops), "l": "Önceki seçim"}, " · "]
    if n + 1 < len(z["don"]):
        bag += [{"cmd": _komut(y, q, d=z["don"][n + 1]["d"], **ops), "l": "Sonraki seçim"}, " · "]
    bag.append({"cmd": _komut(y, q, **ops), "l": "Sınamanın tamamı"})
    m, kiyas = (p["m"], "BIST 100") if y.tr else (p["u"], "üyelerin hepsi")
    say = f"{tr.day(d)} günü {len(p['h'])} hisse seçilirdi. {tr.day(p['z'])} gününe kadar liste {tr.pct(p['r'], 1, True)}, {kiyas} {tr.pct(m, 1, True)}. " if p["h"] else f"{tr.day(d)} günü ölçütlere uyan hisse yoktu; para gecelik faizde beklerdi. "
    k = g.d.index(d) if d in g.d else -1
    fs = [f for f in dict.fromkeys(f for o in os for f in o.f) if f not in screen.TEXT][:8]
    pre, rows = "EQ:" if y.tr else "US:" if y.b.id == "US" else "INT:", []
    for kod, r in p["h"]:
        j = g.yer[k].get(kod) if k >= 0 else None
        rows.append(dict({"c": U.link(kod, pre + kod), "ad": (inst.get(pre + kod) or {}).get("name"), "sek": g.metin["sektor"][k][j] if j is not None else None, "r": r}, **{f: g.deger(f)[k][j] if j is not None else None for f in fs}))
    return [U.note([say] + bag, "info"), U.table(f"{tr.day(d)} günü seçilenler", [U.col("c", "Kod", "sym"), U.col("ad", "Ad"), U.col("r", "Sonraki getirisi", "pct", dec=1)] + [U.col(f, market.field(f, not y.tr)[0], market.fmt_of(f), tip=market.field(f, not y.tr)[3]) for f in fs] + [U.col("sek", "Sektör", nm=True)], rows, sort=["r", -1], search=len(rows) > 25,
                                                     note="Ölçütlerin değerleri o gün bilinenlerdir" + ("; TL tutarlar bugünün parasıyla." if any(market.field(f)[2] in ("big", "tl") for f in fs) else "."))]


def _olmaz(c, y: Yer, q: str, os: List[sina.Olcut], no: Dict[str, str], duzen: dict, ready: list) -> List[dict]:
    """Geçmişi bilinmeyen ölçütle sınama yapılmaz: hangi ölçüt, neden, yerine ne yapılabilir."""
    kal = " & ".join(f"({o.q})" if "|" in o.q else o.q for o in os if o.q not in no)
    say: List[Any] = ["Bu tarama geçmişte sınanamaz: ölçütlerden birinin o günkü değeri bilinmiyor. " if len(no) == 1 else f"Bu tarama geçmişte sınanamaz: ölçütlerden {len(no)} tanesinin o günkü değeri bilinmiyor. "]
    if kal:
        say.append({"cmd": _komut(y, kal), "l": "O ölçütü çıkarıp sına" if len(no) == 1 else "Onları çıkarıp sına"})
    rows = [{"q": U.cell(t, dil.olcut(o.q)), "v": U.cell("! sınanamaz", c="warn") if o.q in no else U.cell("✓ sınanır", c="good"), "n": no.get(o.q)} for o in os for _, t in [O.cumle(o.q, SIM.get(y.b.ccy, y.b.ccy), not y.tr)]]
    return [U.note(say, "warn"), duzen, U.table("Ölçütler", [U.col("q", "Ölçüt"), U.col("v", "Geçmişte"), U.col("n", "Neden", w="wide")], rows, nosort=True, search=False), _simdi(c, y, q, 0),
            U.table("Sınanabilen hazır taramalar", [U.col("n", "Tarama"), U.col("d", "Ne arar", w="wide")], [{"n": U.cell(a, cmd=_komut(y, t)), "d": x, "_cmd": _komut(y, t)} for a, t, x in ready], nosort=True, search=False)]


# === DON ==========================================================================================================
AZ_SEANS = 20                                                # bundan kısa sürede fark çoğunlukla gürültüdür
BELIRGIN = 2.0                                               # ortalama fark, standart hatasının bu kadar katıysa rastlantıyla açıklanması zordur


def _yas(x: dict) -> int:
    return (cal.now().date() - tr.to_date(x["d"])).days


def _hukum(x: dict, z: donuk.Iz) -> str:
    """Donmuş listenin tek cümlelik sonucu: getiri, endeks, kaçı geçti, farkın anlamı."""
    n, g = len([s for s in z.satir if s.r is not None]), _yas(x)
    if not z.seans or z.r is None:
        return "Listeyi bugün dondurdun. İlk sonuç bir sonraki seanstan sonra burada görünür." if g == 0 else "Dondurduğundan beri borsa açılmadı. İlk sonuç bir sonraki seanstan sonra burada görünür."
    r, m = tr.pct(z.r, 1, True), tr.pct(z.e, 1, True) if z.e is not None else ""
    if z.e is None:
        return f"{g} gün önce dondurdun: liste {r}. Kıyaslanacak endeksin geçmişi elde yok."
    say = f"{g} gün önce dondurdun: liste {r}, {z.idx} {m}. {n} hissenin {z.gecen} tanesi endeksi geçti." if z.idx else f"{g} gün önce dondurdun: liste {r}, hisselerin kendi endeksleri {m}. {n} hissenin {z.gecen} tanesi endeksini geçti."
    return say + " " + ("Bir ay dolmadan bu fark çoğunlukla gürültüdür." if z.seans < AZ_SEANS else "Hisselerin çoğu aynı yöne ayrıştığı için fark belirgin." if z.t is not None and abs(z.t) > BELIRGIN else "Hisseler birbirinden çok ayrıştığı için bu fark rastlantı olabilir.")


def _kaynak(x: dict) -> str:
    """Listenin geldiği tarama: EQS'nin başına yazılacak evren ve ölçütler"""
    s = x["spec"]
    m, u = s.get("m") or "", s.get("u") or ""
    ix = uyelik.get(u) if u and m != "TR" else None
    ad = u if m == "TR" and u else "BIST" if m in ("", "TR") else ix.name if ix else "dünya" if m == "W" else tr.upper(evren.borsa.need(m).country)
    return f"{ad} {dil.olcut(s.get('q') or '')}".strip()


@fn("DON", "Dondurulmuş listeler", "Piyasa", alias=("DONDUR", "DONUK", "FREEZE"), topics=("user", "eod", "quotes"), refresh=300,
    desc="Bir taramanın sonucunu ya da kendi seçtiğin hisseleri bugünkü fiyatlarla saklar, sonra endeksi geçip geçmediğini izler; listeler yan yana", ex="DON")
def don(c):
    """Liste dondurulduğu günün fiyatıyla saklanır ve bir daha değişmez: sonradan bilinenle seçilmiş olamaz, batan hisse de listede kalır.
    Her hisse eşit paylıdır, kendi parasıyla ve kendi borsasının endeksiyle ölçülür. Getiriler temettü ve bölünmeye göre düzeltilmiştir; alım satım maliyeti düşülmez."""
    no = c.p.get("id") or next((a for a in c.args if a.isdigit()), "")
    xs = donuk.hepsi()
    if no:
        return _tek(c, donuk.al(int(no)), xs)
    iz = [(x, donuk.izle(x)) for x in xs]
    out: List[dict] = []
    if iz:
        ok = [(x, z) for x, z in iz if z.seans and z.r is not None and z.e is not None]
        if ok:
            k, (bx, bz) = sum(1 for _, z in ok if z.r > z.e), max(ok, key=lambda q: q[1].r - q[1].e)
            out.append(U.note(f"Sonucu olan {len(ok)} listeden {k} tanesi endeksinin üstünde. En çok ayrışan “{dil.Ham(bx['name'])}”: {_yas(bx)} günde {tr.pct(bz.r, 1, True)}, endeksi {tr.pct(bz.e, 1, True)}."))
        else:
            out.append(U.note("Listelerin yeni donduruldu. İlk sonuç bir sonraki seanstan sonra burada görünür."))
        ss = [U.series(dil.Ham(x["name"]), z.d, [round(a - b, 3) for a, b in zip(z.v, z.m)], color=n + 1) for n, (x, z) in enumerate(ok[:8])]
        if ss:
            out.append(U.line("Endeksten fark, yüzde puan", ss, f="pp", h=230, zero=True, refs=[(0, "endeks")], note="Her çizgi listenin dondurulduğu gün sıfırdan başlar. Sıfırın üstü endeksi geçiyor demektir." + (" Son 8 liste çizildi." if len(ok) > 8 else "")))
        out.append(_liste(iz))
    else:
        out.append(U.note("Henüz donmuş listen yok. En kolayı bir taramadan başlamak: `EQS` ekranında sonucun üstündeki “Dondur, bugünden izle” düğmesine bas. Aşağıya kendi hisselerini de yazabilirsin."))
    ws = udb.rows("SELECT id,name FROM watch ORDER BY ord,id")
    out.append(U.form("donuk_new", [{"id": "name", "label": "Listenin adı", "hint": "Ucuz bankalar"}, {"id": "syms", "label": "Hisseler", "hint": "THYAO, AAPL, SAP.DE", "w": 320}] + ([{"id": "from", "label": "ya da izleme listen", "type": "select", "options": [["", "–"]] + [[str(r["id"]), dil.Ham(r["name"])] for r in ws], "value": ""}] if ws else []),
                      "Dondur", "Kendi listeni dondur", note="Bugünkü fiyatlar saklanır. Hisseler eşit paylı sayılır."))
    return out


def _liste(iz: List[Tuple[dict, donuk.Iz]], bu: int = 0) -> dict:
    rows = [{"n": U.cell(dil.Ham(x["name"]), cmd=f"DON id={x['id']}"), "d": x["d"], "g": _yas(x), "c": len(x["items"]), "r": z.r if z.seans else None, "e": z.e if z.seans else None, "f": z.r - z.e if z.seans and z.r is not None and z.e is not None else None,
             "k": f"{z.gecen} / {len(z.satir)}" if z.seans else None, "s": U.thin(range(len(z.v)), z.v, 60)[1] if len(z.v) > 2 else None, "q": U.cell(dil.olcut(x["spec"]["q"]), cmd="EQS " + _kaynak(x)) if x["spec"].get("q") else None,
             "_s": "b" if x["id"] == bu else "", "_cmd": f"DON id={x['id']}", "_act": [{"label": "Sil", "do": "donuk_del", "body": {"id": x["id"], "back": int(x["id"] == bu)}, "ask": "Silinsin mi?"}]} for x, z in iz]
    return U.table("Bütün listelerin" if bu else "Listelerin", [U.col("n", "Liste"), U.col("d", "Dondurulduğu gün", "date"), U.col("g", "Gün", "int", tip="Dondurulduğundan beri geçen gün"), U.col("c", "Hisse", "int"), U.col("r", "Getirisi", "pct", dec=1), U.col("e", "Endeks", "pct", dec=1, tip="Hisselerin kendi borsalarının endeksi; birden çok borsa varsa ortalaması"),
                                          U.col("f", "Fark", "pp", dec=1), U.col("k", "Endeksi geçen"), U.col("s", "Seyri", "spark"), U.col("q", "Nereden", nm=True)], rows, sort=["d", -1], search=False)


def _tek(c, x: dict, xs: List[dict]) -> List[dict]:
    z, n = donuk.izle(x), len(x["items"])
    c.title = dil.Ham(x["name"])
    ok = [s for s in z.satir if s.r is not None]
    f = lambda s: s.r - s.m if s.r is not None and s.m is not None else None
    out: List[dict] = [U.note(_hukum(x, z), "info")]
    if z.seans and ok:
        a, b = max(ok, key=lambda s: s.r), min(ok, key=lambda s: s.r)
        kod = lambda s: s.sym.partition(":")[2]
        out.append(U.tiles([("Liste", z.r, "pct", "eşit paylı"), (z.idx or "Endeksler", z.e, "pct", "aynı günlerde"), ("Fark", z.r - z.e if z.e is not None else None, "pp", "yüzde puan"), ("Endeksi geçen", f"{z.gecen} / {len(ok)}", "str", "hisse"),
                            ("En iyi", a.r, "pct", kod(a), "str", None, f"{a.sym} DES"), ("En kötü", b.r, "pct", kod(b), "str", None, f"{b.sym} DES")]))
        if len(z.d) > 2:
            out.append(U.line("Dondurduğun gün 100", [U.series(dil.Ham(x["name"]), z.d, z.v, color=1)] + ([U.series(z.idx or "Hisselerin endeksleri", z.d, z.m, color=2)] if z.e is not None else []), f="n1", h=260, refs=[(100, "")]))
    rows = []
    for s in z.satir:
        r = inst.get(s.sym) or {}
        q = quotes.get(s.sym) if r else {}
        kod = s.sym.partition(":")[2]
        rows.append({"code": U.link(kod, s.sym) if r else kod, "name": r.get("name"), "r": s.r if z.seans else None, "m": s.m if z.seans else None, "f": f(s) if z.seans else None, "p0": U.cell(s.px0, "Dondurulduğu günkü fiyat, o günkü pay sayısıyla. Sonradan bölünme olduysa bugünküyle doğrudan karşılaştırma."), "px": U.cell(q.get("px"), "" if s.son >= z.d[-1] else f"Son işlemi {tr.day(s.son)}", "" if s.son >= z.d[-1] else "warn"), "ccy": s.ccy,
                     "_d": q.get("dec"), "w": U.cell("yaklaşık", "Dondurulduğu günün fiyatı kaynakta artık yok. Getiri iki fiyattan hesaplandı, bölünme ve temettü hesaba katılmadı.", "warn") if s.yak else None})
    cc = {s.ccy for s in z.satir}
    out.append(U.table("Hisseler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("r", "Dondurulduğundan beri", "pct", dec=1), U.col("m", "Endeksi", "pct", dec=1), U.col("f", "Fark", "pp", dec=1), U.col("p0", "O günkü fiyat", "px", nm=True), U.col("px", "Şimdi", "px"), U.col("ccy", "Para", nm=True) if len(cc) > 1 else None, U.col("w", "", nm=True) if any(r["w"] for r in rows) else None],
                       rows, sort=["f" if z.seans else "code", -1 if z.seans else 1], search=len(rows) > 25))
    if x["spec"].get("q"):
        out.append(_bugun(x, n))
    out.append(U.form("donuk_name", [{"id": "id", "type": "hidden", "value": x["id"]}, {"id": "name", "label": "Listenin adı", "value": dil.Ham(x["name"])}], "Değiştir", quiet=True, id=f"ad{x['id']}"))
    out.append(_liste([(y, z if y["id"] == x["id"] else donuk.izle(y)) for y in xs], x["id"]))
    return out


def _bugun(x: dict, n: int) -> dict:
    """Aynı tarama bugün ne veriyor: listeden kaçı hâlâ uyuyor, kaç yeni hisse girdi."""
    s, q = x["spec"], _kaynak(x)
    son: List[Any] = [{"cmd": "EQS " + q, "l": "Taramayı bugün aç"}, " · ", {"cmd": "EQBT " + q, "l": "Geçmişte sına"}]
    try:
        W = evren.of(s.get("m") or "TR", s.get("u") or "")
        cur = set(W.run(s["q"])[0])
    except UserError:
        return U.note(son)
    old = {i[0].partition(":")[2] for i in x["items"]}
    left, new = len(old & cur), len(cur - old)
    return U.note([f"Aynı tarama bugün {len(cur)} hisse veriyor: listendeki {n} hisseden {left} tanesi hâlâ uyuyor, {new} yeni hisse girmiş.", " "] + son)


@action("donuk_new")
def donuk_new(b):
    syms = [s for s in str(b.get("syms") or "").replace(";", ",").split(",") if s.strip()]
    if b.get("from"):
        r = udb.row("SELECT name,syms FROM watch WHERE id=?", int(b["from"]))
        syms = [s for s in (r["syms"] if r else "").split(",") if s] + syms
        b = dict(b, name=b.get("name") or (r["name"] if r else ""))
    if not syms:
        raise UserError("Dondurulacak hisse yok", hint="Hisse kodlarını virgülle ayırarak yaz: THYAO, AAPL, SAP.DE")
    q = dil.oku(str(b.get("q") or "").strip())
    if q:
        screen.parse(q)
    i, bad = donuk.yeni(donuk.ad(b.get("name") or _isim(q)), syms, {k: v for k, v in (("q", q), ("m", str(b.get("m") or "")[:20]), ("u", str(b.get("u") or "")[:20])) if v})
    n = len(donuk.al(i)["items"])
    return {"msg": f"{n} hisse bugünkü fiyatlarla donduruldu" + (f"; fiyatı bulunamayan {len(bad)} tanesi alınmadı: {', '.join(bad[:5])}" if bad else ""), "open": f"DON id={i}"}


def _isim(q: str) -> str:
    """Adsız dondurulan taramanın adı ölçütlerin kısa adlarından: Ucuz, kârlı"""
    ads = list(dict.fromkeys(a for a, _ in (O.cumle(p) for p in screen.parts(q)) if a)) if q else []
    return ", ".join([dil.t(a) if not n else tr.lower(dil.t(a)) for n, a in enumerate(ads[:3])]) or dil.t("Liste")


@action("donuk_name")
def donuk_name(b):
    n = str(b.get("name") or "").strip()[:60]
    if not n:
        raise UserError("Listeye bir ad ver")
    if udb.val("SELECT 1 FROM donuk WHERE name=? AND id<>?", n, int(b.get("id") or 0)):
        raise UserError(f"“{n}” adında donmuş bir liste var", 409)
    udb.ex("UPDATE donuk SET name=? WHERE id=?", n, donuk.al(int(b.get("id") or 0))["id"])
    return {"msg": "Ad değişti"}


@action("donuk_del")
def donuk_del(b):
    donuk.sil(int(b.get("id") or 0))
    return dict({"msg": "Donmuş liste silindi"}, **({"open": "DON"} if b.get("back") else {}))

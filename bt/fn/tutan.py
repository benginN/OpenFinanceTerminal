"""TUTAN: hisseyi hangi fonlar tutuyor, kaçtan almış, bu ay almış mı satmış mı. Fon koduyla: fonun içindeki hisseler; iki fon koduyla: ne kadar örtüştükleri."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import dil
from ..core import tr
from ..core.errors import NoData, UserError
from ..model import fund, market, tutan as T
from . import fn
from . import ui as U
from .fon import _name
from .piyasa import name

KIM = [("h", "Hepsi"), ("y", "Yönetilen"), ("e", "Endeks fonu")]
KIM_TIP = "Endeks fonu, endeksteki hisseleri para girdikçe alır; alımı görüş değildir. Yönetilen fonda hisseyi yönetici seçer"
YOK = "Emeklilik fonlarının ve bazı serbest fonların hisse dökümü KAP'ta yayımlanmaz; onlar bu sayılara girmez."
FAZLA = "Fonların elindeki lot, fiili dolaşımdaki paydan çok: fonlardan biri, payı dolaşımda sayılmayan büyük ortak. Oran bu yüzden yazılmadı"
COK = 10                    # ortak gözde: hisseyi en az bu kadar fon tutuyorsa (az fon okunmuşsa okunanların beşte biri)


@fn("TUTAN", "Fonlar ne tutuyor", "Hisse", opt=("EQ", "FON", "ETF"), alias=("HOLDERS", "FONTUTAN"), topics=("snap", "eod"), refresh=1800, ex="AKBNK TUTAN",
    desc="Bir hisseyi hangi fonlar tutuyor, ortalama maliyetleri ve ay içinde alıp sattıkları; sembolsüz: fonların en çok aldığı ve sattığı hisseler; fon koduyla: fonun içindekiler",
    only=("Fonların hisse dökümü KAP'tan gelir ve yalnız Borsa İstanbul paylarını kapsar.", "TUTAN DES"))
def tutan(c):
    """Fonlar her ayın sonundaki portföyünü izleyen ayın ilk haftasında KAP'a yazar; herkese satılmayan serbest fonlarda ay sonuna en yakın haftanın raporu kullanılır. Ay içindeki alıp satmalar görünmez.
    Değişim, iki ayın raporu da okunmuş fonlarla hesaplanır; bedelsiz pay alım sayılmaz. Pay sayısı ay içinde iki katına çıkan ya da yarıya inen fon (devir, birleşme) değişime katılmaz.
    Ortalama maliyet, fonun raporda kendi yazdığı birim alış fiyatının adetle ağırlıklı ortalamasıdır; bazı kurucular maliyet yazmaz.
    Emeklilik fonlarının ve bazı serbest fonların hisse dökümü KAP'ta yayımlanmaz; onlar bu sayılara girmez."""
    V = T.view()
    if c.r and c.r["kind"] == "ETF":
        k = T.exchange_codes().get(c.code)
        if not k:
            raise NoData(f"{c.code} TEFAS listesinde bulunamadı", "Bu ekran Türkiye'de kurulu fonları kapsar.")
        return _fund(c, k, V)
    if c.r and c.r["kind"] == "FON":
        return _fund(c, c.code, V)
    if not V:
        raise NoData("Fonların portföy raporları henüz okunmadı", "KAP'tan arka planda iniyor: ilk kurulumda iki saat kadar sürer, okunan fonlar geldikçe ekran dolar. Durumu `DURUM` ekranında.")
    _src(c, V)
    return _stock(c, V) if c.r else _market(c, V)


def _src(c, V: T.View) -> None:
    ds = [r["d"] for r in V.a.F.values()]
    c.src("KAP fon portföy raporları", max(set(ds), key=ds.count), "", f"{tr.month(V.a.ym)}, {len(ds)} fon")
    c.sub = tr.month(V.a.ym)


def _fon(k: str, M: Dict[str, dict], n: int = 48) -> Dict[str, Any]:
    return {"k": U.cell(k, sym="FON:" + k, cmd=f"FON:{k} TUTAN"), "n": _name(M.get(k) or {"name": k}, n)}


def _adet(x: Optional[float]) -> Any:
    """Net değişim: işareti ve rengi olan büyük sayı."""
    return None if x is None else U.cell(x, c="up" if x > 0 else "down" if x < 0 else "")


def _yuzde(net: Optional[float], was: float) -> Optional[float]:
    return None if net is None or not was else 100 * net / was


def _artis(r: dict) -> Any:
    """Değişim sütunu, %: yeni giren ve bütünüyle satan sözle yazılır, on katını aşan artış yaklaşık."""
    net = r["chg"] if "chg" in r else r["net"]
    if net is None or r["was"] <= 0:
        return U.cell(None, "Bir ay önce elinde yoktu", "up", t="yeni girdi") if net and net > 0 else None
    if r.get("tag") == "cikti":
        return U.cell(-100.0, c="down", t="hepsini sattı")
    v = 100 * net / r["was"]
    return v if v <= 1000 else U.cell(v, "Bir ay önceki payı çok küçüktü", "up", t="10 kattan çok")


# --- tek hisse -----------------------------------------------------------------------------------------------
def _stock(c, V: T.View) -> list:
    kim = c.opt("k", "Fonlar", KIM, "h", tip=KIM_TIP)
    s, M, ay = c.code, fund.meta(), tr.AYLAR[V.a.ym % 100 - 1]
    al = T.holders(s)
    x = al if kim == "h" else T.holders(s, kim)
    out: List[Optional[dict]] = [U.note(" ".join(t for t, _ in T.say(al)))]
    if not x["n"] and not x["gone"]:
        if al["n"]:
            out.append(U.note("Bu hisseyi tutan endeks fonu yok; üstteki seçimi değiştir." if kim == "e" else "Bu hisseyi yalnız endeks fonları tutuyor; üstteki seçimi değiştir."))
        return out + [U.note(YOK + " Fonların en çok aldığı ve sattığı hisseler: `TUTAN`")]
    vol = (market.snap()[1].get(s) or {}).get("val20")
    y = al["y"]
    pay = _yuzde(x["net"], x["was"]) if x["seen"] >= T.SEEN else None
    out.append(U.tiles([
        ("Tutan fon", x["n"], "int", f"raporu okunan {x['read']} fondan", "str", "KAP'a hisse dökümünü yazan yatırım fonları ve borsa fonları. " + YOK),
        ("Dolaşımdaki payı", x["share"], "pc", f"{tr.big(x['lots'])} lot", "str", "Fonlardaki lot ÷ fiili dolaşımdaki pay (KAP)") if x["share"] is not None else
        ("Toplam lot", x["lots"], "big", "dolaşımdaki paydan çok" if x["free"] and x["n"] else None, "str", FAZLA if x["free"] and x["n"] else ""),
        ("Fonlardaki değer", x["val"], "big", f"{tr.fmt(x['val'] / vol, 1)} günlük hacim" if vol else None, "str", "TL, rapor günündeki fiyatla. Alttaki sayı: hepsi satılsa hissenin son 20 gündeki ortalama hacmiyle kaç gün eder"),
        (f"Net değişim, {ay}", _adet(x["net"]) if x["kn"] else None, "big", "bir önceki ay okunmadı" if not x["kn"] else "önceki ayı bilinen fonlarda" if x["seen"] < T.SEEN else f"ellerindekinin %{tr.fmt(abs(pay), 1)} kadarı" if pay else None, "str",
         f"Lot. İki ayın raporu da okunmuş {len(V.both)} fonla. Ellerindekinin %{tr.fmt(T.STILL, 1)} kadarından azsa cümlede değişmedi sayılır; hisseyi tutanların çoğunun önceki ayı bilinmiyorsa yüzde yazılmaz") if V.b else None,
        ("Artıran ve azaltan fon", f"{x['nb']} / {x['ns']}", "str", f"{x['new']} fon yeni girdi, {x['gone']} fon çıktı", "str", "Ay içinde lotu artan ve azalan fon sayısı") if V.b and x["kn"] else None,
        ("Ortalama maliyet", x["cost"], "px", f"yönetilen fonlarda {tr.fmt(y['cost'], 2)}" if kim == "h" and y["cost"] and al["e"]["cost"] else None, "str",
         f"TL. Raporunda maliyetini yazan {x['cn']} fonun lotla ağırlıklı ortalaması; bedelsiz sonrası düzeltilmiş") if x["cost"] else None,
        ("Ortalama kâr/zarar", x["pl"], "pct", f"fiyat {tr.fmt(x['px'], 2)}", "str", "Bugünkü fiyat ÷ ortalama maliyet. Fark %2'den azsa cümlede başa baş sayılır") if x["pl"] is not None else None]))

    R = sorted((r for r in x["rows"] if r["lots"]), key=lambda r: -r["val"])
    kz = lambda r: 100 * (x["px"] / r["cost"] - 1) if r["cost"] and x["px"] else None
    chg = lambda r: U.cell(None, "Önceki ayın raporu okunmadı" if r["f"] not in V.moved else "Fonun pay sayısı ay içinde çok değişti; hisseleri devirle gelmiş olabilir") if r["chg"] is None else _adet(r["chg"])
    rows = [dict(_fon(r["f"], M), lots=r["lots"], val=r["val"], w=round(r["w"], 2), cost=r["cost"], pl=kz(r), chg=chg(r), p=_artis(r), t="endeks" if r["ix"] else "yönetilen") for r in R]
    out.append(U.table("En büyük 25 fon" if len(rows) > 25 else "Tutan fonlar", [
        U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("lots", "Lot", "big"), U.col("val", "Değer", "big", tip="TL, rapor günündeki fiyatla", nm=True), U.col("w", "Ağırlık", "pc", dec=1, nm=True, tip="Hissenin, fonun toplam değerindeki payı"),
        U.col("cost", "Maliyet", "px", tip="Fonun raporda yazdığı ortalama alış fiyatı, TL; boşsa fon yazmamış"), U.col("pl", "Kâr/zarar", "pct", dec=1, tip="Bugünkü fiyat ÷ maliyet"),
        U.col("chg", "Net lot", "big", tip="Ay içindeki net değişim, lot"), U.col("p", "Değişim", "pct", dec=1, tip="Net değişim ÷ fonun bir ay önceki lotu", nm=True), U.col("t", "Tür", nm=True, tip=KIM_TIP)],
        rows, limit=25, sort=["val", -1], rowid="k", foot={"k": "Toplam", "lots": x["lots"], "val": x["val"], "cost": x["cost"], "pl": x["pl"], "chg": x["net"] if x["kn"] else None, "p": pay},
        note=f"Pay sayısı ay içinde katlanan ya da eriyen fon değişime katılmadı (devir ya da birleşme olabilir): {', '.join(x['moved'])}" if x["moved"] else ""))
    if x["kn"]:
        cols = [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("chg", "Lot", "big"), U.col("p", "Değişim", "pct", dec=1, tip="Net değişim ÷ fonun bir ay önceki lotu"), U.col("t", "Tür", nm=True, tip=KIM_TIP)]
        mk = lambda q: [dict(_fon(r["f"], M, 40), chg=_adet(r["chg"]), p=_artis(r), t="endeks" if r["ix"] else "yönetilen") for r in q]
        up, dn = sorted((r for r in x["rows"] if (r["chg"] or 0) > 0), key=lambda r: -r["chg"]), sorted((r for r in x["rows"] if (r["chg"] or 0) < 0), key=lambda r: r["chg"])
        out.append(U.row(U.table(f"{ay} ayında alanlar", cols, mk(up), limit=10, search=False, nosort=True, empty="Lotunu artıran fon yok."),
                         U.table(f"{ay} ayında satanlar", cols, mk(dn), limit=10, search=False, nosort=True, empty="Lotunu azaltan fon yok.")))
    P = [dict(x=round(r["cost"], 4), y=round(r["lots"]), l=r["f"], cmd=f"FON:{r['f']} TUTAN", n=dil.Ham(M.get(r["f"], {}).get("name") or r["f"]), g=1 if r["ix"] else 0) for r in R if r["cost"]]
    if len(P) >= 5 and x["px"]:
        out.append(U.scatter("Kim kaçtan almış", P, ("Ortalama maliyet, TL", "px", x["px"]), ("Lot", "big"), h=320, ly=True, groups=["Yönetilen", "Endeks fonu"],
                             note=f"Dikey çizgi bugünkü fiyat ({tr.fmt(x['px'], 2)} TL): sağındaki fonlar zararda, solundakiler kârda."))
    return out + [U.note(U.doc(tutan))]


# --- bütün hisseler ------------------------------------------------------------------------------------------
def _market(c, V: T.View) -> list:
    kim = c.opt("k", "Fonlar", KIM, "y", tip=KIM_TIP)
    M, ay, sn = fund.meta(), tr.AYLAR[V.a.ym % 100 - 1], market.snap(True)[1]
    R = T.ranking("" if kim == "h" else kim)
    F = [k for k in V.a.F if kim == "h" or (k in V.ix) == (kim == "e")]
    both = [k for k in F if k in V.both]
    held = [x for x in R if x["n"]]
    if not held:
        raise NoData("Bu türden raporu okunmuş fon yok", "Üstteki seçimi değiştir.")
    up = sorted((x for x in R if (x["flow"] or 0) > 0), key=lambda x: -x["flow"])
    dn = sorted((x for x in R if (x["flow"] or 0) < 0), key=lambda x: x["flow"])
    say = []
    if up and dn:
        a, b, p, q = up[0]["sym"], dn[0]["sym"], tr.big(up[0]["flow"]), tr.big(-dn[0]["flow"])
        say.append(f"{ay} ayında yönetilen fonların en çok aldığı hisse {a} (net {p} TL), en çok sattığı {b} (net {q} TL)." if kim == "y" else
                   f"{ay} ayında endeksi izleyen fonların en çok aldığı hisse {a} (net {p} TL), en çok sattığı {b} (net {q} TL)." if kim == "e" else
                   f"{ay} ayında fonların en çok aldığı hisse {a} (net {p} TL), en çok sattığı {b} (net {q} TL).")
    top = max(held, key=lambda x: (x["n"], x["val"]))
    say.append(f"En çok fonun elindeki hisse {top['sym']}: {len(F)} fondan {top['n']} tanesi tutuyor.")
    lim = min(COK, max(2, -(-len(F) // 5)))
    fav = [x for x in held if x["n"] >= lim and x["pl"] is not None]
    low = [x for x in fav if x["pl"] < 0]
    if len(fav) >= 5:
        say.append(f"En az {lim} fonun tuttuğu {len(fav)} hissenin {len(low)} tanesinde fiyat, fonların ortalama maliyetinin altında.")
    out: List[Optional[dict]] = [U.note(" ".join(say))]
    W = T.worth(V.a.ym)
    net, val, tum = sum(x["flow"] or 0 for x in R), sum(x["val"] for x in held), sum(W.values())
    out.append(U.tiles([
        ("Raporu okunan fon", len(F), "int", f"{len(both)} fonun iki ayı da biliniyor" if V.b else None, "str", "Değişim yalnız iki ayı da bilinen fonlarla hesaplanır"),
        ("Fonlardaki hisse", val, "big", f"bütün fonların hissesinin %{tr.suf(tr.fmt(100 * val / tum, 0))}" if tum else None, "str", "TL, rapor günündeki fiyatla. Bütün fonlar: TEFAS'taki yatırım, emeklilik ve borsa fonları. " + YOK),
        (f"Net alım, {ay}", _adet(net), "big", "aldıkları eksi sattıkları", "str", "TL, rapor günündeki fiyatla") if V.b else None,
        ("Alınan ve satılan hisse", f"{len(up)} / {len(dn)}", "str", "net alımı artı ve eksi olan", "str") if V.b else None,
        ("Maliyetin altında", f"{len(low)} / {len(fav)}", "str", f"en az {lim} fonun tuttuğu hisseler", "str", "Bugünkü fiyatı, fonların ortalama maliyetinden düşük olan hisse sayısı") if fav else None]))
    ret = lambda s, k: (sn.get(s) or {}).get(k)
    az = U.cell(None, "Hisseyi tutan fonların çoğunun önceki ayı bilinmiyor")
    oran = lambda x: _artis(x) if x["seen"] >= T.SEEN else az
    if V.b:
        cols = [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("flow", "Net", "big", tip="Ay içindeki net alım, TL"), U.col("p", "Değişim", "pct", dec=1, tip="Net alım ÷ fonların bir ay önceki lotu"), U.col("nb", "Alan fon", "int", tip="Lotunu artıran fon sayısı", nm=True), U.col("ns", "Satan fon", "int", tip="Lotunu azaltan fon sayısı", nm=True),
                U.col("m1", "Fiyat, 1 ay", "pct", dec=1, nt=True)]
        mk = lambda q: [{"code": x["sym"], "name": name(x["sym"]), "flow": _adet(x["flow"]), "p": oran(x), "nb": x["nb"], "ns": x["ns"], "m1": ret(x["sym"], "m1")} for x in q]
        kw = dict(limit=12, nosort=True, search=False, cmd="{code} TUTAN")
        out.append(U.row(U.table(f"{ay} ayında en çok alınan", cols, mk(up[:40]), **kw), U.table(f"{ay} ayında en çok satılan", cols, mk(dn[:40]), **kw)))
    if low:
        low.sort(key=lambda x: x["pl"])
        out.append(U.table("Ortak gözde, fiyatı maliyetin altında", [
            U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("n", "Kaç fon", "int", tip="Hisseyi tutan fon sayısı"), U.col("cost", "Maliyet", "px", tip="Fonların lotla ağırlıklı ortalama maliyeti, TL"), U.col("px", "Fiyat", "px"), U.col("pl", "Fark", "pct", dec=1),
            U.col("m3", "3 ay", "pct", dec=1, nm=True, tip="Hissenin getirisi"), U.col("flow", f"Net, {ay}", "big", tip="Ay içindeki net alım, TL. Artıysa düşerken almayı sürdürmüşler") if V.b else None],
            [{"code": x["sym"], "name": name(x["sym"]), "n": x["n"], "cost": x["cost"], "px": x["px"], "pl": x["pl"], "m3": ret(x["sym"], "m3"), "flow": _adet(x["flow"])} for x in low], limit=12, search=False, nosort=True, cmd="{code} TUTAN",
            note=f"En az {lim} fonun tuttuğu ve bugünkü fiyatı bu fonların ortalama maliyetinden düşük olan hisseler. Fonların zararda olması hissenin yükseleceğini göstermez."))
    fl, cok = T.frees(), U.cell(None, FAZLA)
    pay = lambda x: cok if x["lots"] > fl.get(x["sym"], float("inf")) else T.part(x["lots"], fl.get(x["sym"]))
    rows = [{"code": x["sym"], "name": name(x["sym"]), "sector": (sn.get(x["sym"]) or {}).get("sector"), "n": x["n"], "val": x["val"], "sh": pay(x), "flow": _adet(x["flow"]), "p": oran(x),
             "nb": x["nb"] if x["kn"] else None, "ns": x["ns"] if x["kn"] else None, "cost": x["cost"], "pl": x["pl"]} for x in sorted(held, key=lambda x: -x["val"])]
    out.append(U.table("Bütün hisseler", [
        U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("sector", "Sektör", nm=True), U.col("n", "Kaç fon", "int", tip="Hisseyi tutan fon sayısı"), U.col("val", "Değer", "big", tip="Fonların elindeki, TL"), U.col("sh", "Dolaşımdaki payı", "pc", dec=1, tip="Fonlardaki lot ÷ fiili dolaşımdaki pay"),
        U.col("flow", f"Net, {ay}", "big", tip="Ay içindeki net alım, TL") if V.b else None, U.col("p", "Değişim", "pct", dec=1, tip="Net alım ÷ fonların bir ay önceki lotu") if V.b else None, U.col("nb", "Alan fon", "int", nm=True) if V.b else None, U.col("ns", "Satan fon", "int", nm=True) if V.b else None,
        U.col("cost", "Maliyet", "px", tip="Lotla ağırlıklı ortalama, TL"), U.col("pl", "Kâr/zarar", "pct", dec=1, tip="Bugünkü fiyat ÷ ortalama maliyet")], rows, sort=["val", -1], limit=30, cmd="{code} TUTAN"))
    fr = [dict(_fon(k, M), v=(m["total"] or 0) * (m["w"] or 0) / 100, w=round(T.in_port(m), 1) if m["n"] else None, hs=m["hs"] if m["n"] else None, s=m["n"], d=m["d"], st="hissesi yok" if not m["n"] else "iki ayı da okundu" if k in V.both else "pay sayısı çok değişti" if k in V.moved else "yalnız son ay") for k, m in V.a.F.items() if k in set(F)]
    out.append(U.table("Raporu okunan fonlar", [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("v", "Hisselerinin değeri", "big", tip="Fonun elindeki hisse, TL"), U.col("s", "Hisse sayısı", "int", nm=True), U.col("w", "Hisse payı", "pc", dec=1, tip="Rapordan hesaplanan: hisseler ÷ fon portföy değeri"), U.col("hs", "TEFAS'a göre", "pc", dec=1, nm=True, tip="TEFAS'ın aynı günlerde yazdığı hisse payı; rapor bununla sınanır"),
                                                U.col("d", "Rapor günü", "date", nm=True), U.col("st", "Değişim hesabı", nm=True)], fr, sort=["v", -1], limit=10, rowid="k",
                       note=(f"Okunamayan ya da TEFAS'la tutmayan {len(V.a.bad)} rapor kullanılmadı: " + ", ".join(r["code"] for r in sorted(V.a.bad, key=lambda r: r["code"])[:12]) + ("…" if len(V.a.bad) > 12 else "") + ". Nedenleri `DURUM` ekranının karantina tablosunda.") if V.a.bad else ""))
    return out + [U.note(U.doc(tutan))]


# --- fon -----------------------------------------------------------------------------------------------------
def why_not(code: str, typ: str) -> str:
    """Fonun içindeki hisseler neden gösterilemiyor?"""
    r = T.missing(code)
    if typ == "EMK":
        return "Emeklilik fonlarının hisse dökümü KAP'ta yayımlanmıyor; TEFAS yalnız hissenin toplam payını verir."
    if r:
        return f"Fonun {tr.month(r['ym'])} raporu kullanılamadı: {r['why']}."
    k, n = T.unread(code)
    if k == "yok":
        return f"TEFAS'a göre bu fonun Borsa İstanbul hissesi yok denecek kadar az (%{tr.fmt(n, 1)})." if n else "TEFAS'a göre bu fonda Borsa İstanbul hissesi yok."
    if k == "kap":
        return "Bu fonun portföy raporu KAP'ta yok; kişiye özel fonların çoğu yayımlamıyor."
    return f"Program her ay hissesi en çok olan {T.MOST} fonun raporunu okur; bu fon {n}. sırada." if k == "uzak" else "Fonun raporu okunma sırasında bekliyor; program raporları KAP'tan ağır ağır indirir."


def holdings(code: str, limit: int = 25) -> Optional[dict]:
    """Fonun içindeki hisseler tablosu; FON ekranı da bunu gösterir."""
    x = T.inside(code)
    if not x or not x["rows"]:
        return None
    ay, both, P, rows = tr.AYLAR[x["ym"] % 100 - 1], bool(x["prev"]), T.prices(), []
    for r in x["rows"]:
        px = P.get(r["sym"])
        rows.append({"code": r["sym"], "name": name(r["sym"]), "w": round(r["w"], 2), "dw": round(r["w"] - r["w0"], 2) if r["w0"] is not None else None, "val": r["val"] or None, "lots": r["lots"] or None, "chg": _adet(r["chg"]),
                     "p": _artis(r), "cost": r["cost"], "pl": 100 * (px / r["cost"] - 1) if px and r["cost"] else None})
    note = f"{tr.day(x['d'])} günkü portföy, KAP'a verilen rapordan. " + ("Değişimler bir önceki ayın raporuna göre." if both else "Bir önceki ayın raporu okunmadığı için değişim yazılmıyor." if not x["moved"] else "Fonun pay sayısı ay içinde çok değişti (devir ya da birleşme olabilir); değişim yazılmıyor.")
    return U.table("İçindeki hisseler", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("w", "Ağırlık", "pc", dec=2, tip="Hissenin, fonun toplam değerindeki payı"), U.col("dw", "Ağırlık değişimi", "pp", dec=2, nt=True, nm=True, tip="Bir ay öncesine göre, puan. Fiyat değişimi de ağırlığı oynatır") if both else None,
                                         U.col("val", "Değer", "big", nm=True, tip="TL, rapor günündeki fiyatla"), U.col("lots", "Lot", "big", nm=True), U.col("chg", "Net lot", "big", nm=True, tip="Ay içindeki net değişim, lot") if both else None,
                                         U.col("p", "Değişim", "pct", dec=1, tip="Net değişim ÷ bir ay önceki lot") if both else None, U.col("cost", "Maliyet", "px", nm=True, tip="Fonun raporda yazdığı ortalama alış fiyatı, TL"), U.col("pl", "Kâr/zarar", "pct", dec=1, tip="Bugünkü fiyat ÷ maliyet")],
                   rows, limit=limit, cmd="{code} TUTAN", note=note, search=len(rows) > 40)


def similar(code: str, n: int = 8, dar: bool = True) -> Optional[dict]:
    """Hisseleri en çok örtüşen fonlar tablosu; FON ekranı da bunu gösterir (dar: yarım genişliğe sığan sütunlar)."""
    q, M = T.alike(code, n), fund.meta()
    return U.table("Hisseleri en çok örtüşen fonlar", [U.col("k", "Kod", "sym"), U.col("n", "Fon", nm=False), U.col("o", "Örtüşme", "bar", dec=0, tip="Her hissede iki fondaki payın küçüğü, toplamı. 100: hisseleri de ağırlıkları da aynı; 0: ortak hisse yok. Nakit ve tahvil sayılmaz"),
                                                       U.col("s", "Ortak hisse", "int"), None if dar else U.col("t", "En büyük ortaklar", nm=True)],
                   [{"k": U.cell(r["f"], sym="FON:" + r["f"], cmd=f"FON:{code} TUTAN {r['f']}"), "n": _name(M.get(r["f"]) or {"name": r["f"]}, 34 if dar else 48), "o": round(r["o"], 1), "s": r["same"], "t": " ".join(r["top"])} for r in q],
                   nosort=True, search=False, note="Yüksek örtüşen iki fonu birlikte almak dağıtmaz: aynı hisseleri iki kez almış olursun. Satıra tıklayınca iki fon yan yana açılır.") if q else None


def _fund(c, code: str, V: Optional[T.View]) -> list:
    M = fund.meta()
    m = M.get(code) or {"name": code, "typ": ""}
    x = T.inside(code)
    if not V or not x:
        raise NoData(why_not(code, m["typ"]) if V else "Fonların portföy raporları henüz okunmadı", f"Fonun getirisi ve varlık dağılımı: `{code} FON`")
    c.title = f"{code} fonunun içindekiler"
    c.src("KAP fon portföy raporları", x["d"], "", tr.month(x["ym"]))
    iki = next((tr.upper(a).split(":")[-1] for a in c.args if tr.upper(a).split(":")[-1] in M and tr.upper(a).split(":")[-1] != code), "")
    if c.args and not iki:
        raise UserError(f"“{' '.join(c.args)}” bir fon kodu değil", hint=f"Örnek: {code} TUTAN {(T.alike(code, 1) or [{'f': 'TI2'}])[0]['f']}")
    if iki:
        return _pair(c, code, iki, V, M)
    R = [r for r in x["rows"] if r["lots"]]
    if not R:
        return [U.note(f"{code} fonunun {tr.month(x['ym'])} raporunda Borsa İstanbul hissesi yok."), U.note(f"Fonun getirisi ve varlık dağılımı: `{code} FON`")]
    five, ay = sum(r["w"] for r in R[:5]) / x["w"] * 100 if x["w"] else 0, tr.AYLAR[x["ym"] % 100 - 1]
    P = T.prices()
    ch = [(r, r["chg"] * (r["val"] / r["lots"] if r["lots"] else P.get(r["sym"]) or 0)) for r in x["rows"] if r["chg"]]
    up, dn = max(ch, key=lambda q: q[1], default=(None, 0)), min(ch, key=lambda q: q[1], default=(None, 0))
    say = [f"{code} borçla hisse almış: hisseleri, fonun toplam değerinin %{tr.fmt(x['w'], 0)} kadarı; en büyük beş şirket hisselerinin %{tr.fmt(five, 0)} kadarı." if x["w"] > 100.5 else
           f"{code} fonunun %{tr.fmt(x['w'], 0)} kadarı hissede; hisselerinin %{tr.fmt(five, 0)} kadarı en büyük beş şirkette." if len(R) > 5 else f"{code} fonunun %{tr.fmt(x['w'], 0)} kadarı hissede; {len(R)} şirketi var."]
    if up[1] > 0 and dn[1] < 0:
        say.append(f"{ay} ayında en çok {up[0]['sym']} aldı (net {tr.big(up[1])} TL), en çok {dn[0]['sym']} sattı (net {tr.big(-dn[1])} TL).")
    elif x["prev"] and not ch:
        say.append(f"{ay} ayında hiçbir hissesinin lotu değişmedi.")
    pd = [(r["lots"] * r["cost"], r["lots"] * P[r["sym"]]) for r in R if r["cost"] and P.get(r["sym"])]
    kz = 100 * (sum(b for _, b in pd) / sum(a for a, _ in pd) - 1) if pd else None
    out = [U.note(" ".join(say)), U.tiles([
        ("Hissedeki payı", x["w"], "pc", f"{tr.big(x['w'] * x['total'] / 100)} TL" + (f"; TEFAS'ta %{tr.fmt(x['w1'], 1)}" if abs(x["w"] - x["w1"]) >= 1 else ""), "str",
         "Rapordaki hisse değeri ÷ fonun toplam değeri. TEFAS, borçları düşmeden önceki portföye böler; fonun borcu ya da alacağı varsa oradaki yüzde ayrılır"), ("Hisse sayısı", len(R), "int", f"{sum(r['tag'] == 'yeni' for r in R)} yeni, {sum(r['tag'] == 'cikti' for r in x['rows'])} çıkan" if x["prev"] else None, "str"),
        ("En büyük beşi", five, "pc", "hisselerinin içinde", "str"), ("En büyük hissesi", R[0]["sym"], "str", f"fonun %{tr.fmt(R[0]['w'], 1)} kadarı", "str", "", f"{R[0]['sym']} TUTAN"),
        ("Ortalama kâr/zarar", kz, "pct", "bugünkü fiyatlarla", "str", "Elindeki hisselerin bugünkü değeri ÷ raporda yazan maliyeti. Rapordan sonraki alım satımlar bilinmez") if kz is not None else None])]
    return out + [holdings(code, 40), similar(code, 12, False), U.note(f"İki fonu yan yana görmek için ikinci fonun kodunu ekle: `{code} TUTAN {(T.alike(code, 1) or [{'f': 'AK3'}])[0]['f']}`. Fonun getirisi, ücreti ve benzerleri: `{code} FON`")]


def _pair(c, a: str, b: str, V: T.View, M: Dict[str, dict]) -> list:
    if b not in V.a.F:
        raise NoData(why_not(b, (M.get(b) or {}).get("typ", "")), f"Yalnız ilk fon: `{a} TUTAN`")
    X, Y = V.a.P.get(a, {}), V.a.P.get(b, {})
    o, s = T.overlap(X, Y)
    c.title = f"{a} ve {b}: ne kadar aynılar"
    x, y = sum(v[4] for v in X.values()) or 1, sum(v[4] for v in Y.values()) or 1
    rows = [{"code": k, "name": name(k), "a": round(100 * X[k][4] / x, 2) if k in X else None, "b": round(100 * Y[k][4] / y, 2) if k in Y else None, "o": round(100 * min(X[k][4] / x, Y[k][4] / y), 2) if k in X and k in Y else None} for k in set(X) | set(Y)]
    rows.sort(key=lambda r: (-(r["o"] or 0), -max(r["a"] or 0, r["b"] or 0)))
    say = f"{a} ile {b} fonlarının hisseleri %{tr.fmt(o, 0)} örtüşüyor: büyük ölçüde aynı şirketlerdeler, ikisini birlikte almak riski dağıtmaz." if o >= 60 else \
          f"{a} ile {b} fonlarının hisseleri %{tr.fmt(o, 0)} örtüşüyor: bir kısmı ortak, bir kısmı farklı." if o >= 30 else f"{a} ile {b} fonlarının hisseleri yalnız %{tr.fmt(o, 0)} örtüşüyor: farklı şirketlerdeler."
    return [U.note(say),
            U.tiles([("Örtüşme", o, "pc", None, "str", "Her hissede iki fondaki payın küçüğü, toplamı. %60 ve üstü yüksek, %30'un altı düşük sayılır"), ("Ortak hisse", len(s), "int", f"{a} {len(X)}, {b} {len(Y)} hisse", "str"), ("En büyük ortak", s[0] if s else None, "str", None, "str", "", f"{s[0]} TUTAN" if s else "")]),
            U.table("Hisseler yan yana", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("a", a, "pc", dec=1, tip="Hissenin, fonun hisse kısmındaki payı"), U.col("b", b, "pc", dec=1, tip="Hissenin, fonun hisse kısmındaki payı"), U.col("o", "Ortak", "bar", dec=1, tip="İki paydan küçüğü; toplamı örtüşmedir")], rows, limit=40, cmd="{code} TUTAN"),
            U.note(f"Tek tek: `{a} TUTAN` · `{b} TUTAN` · getirileri yan yana: `COMP FON:{a} FON:{b}`")]

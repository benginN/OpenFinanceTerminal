"""ACS ekranının ödünç bölümü: payı ödünç almanın yıllık maliyeti ve geri verilmemiş ödünç."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from ..core import tr
from ..model import odunc as O
from . import ui as U
from .piyasa import name

SAAT = "Takasbank Ödünç Pay Piyasası. Kurumların kendi aralarındaki ödünç burada görünmez; gerçek açık pozisyon daha büyük olabilir."
ORAN = "O gün Takasbank'ta kurulan sözleşmelerin tutarla ağırlıklı ortalama yıllık oranı. Olağan oran: o gün ödünç verilen hisselerin ortasındaki oran. En az iki katıysa pahalı sayılır"
DOLASIM = "Geri verilmemiş ödünç pay ÷ fiili dolaşımdaki pay. %5'ten çoğu yüksek sayılır"
SURE = "Geri verilmemiş ödünç ÷ son 20 günün ortalama işlem hacmi: hepsi geri alınsa, günün bütün hacmiyle kaç gün sürer. 3 günden çoğu uzun sayılır"
BANT = {0: "%3,5'ten az", 3.5: "%3,5 – %5,5", 5.5: "%5,5 – %10", 10: "%10 – %30", 30: "%30'dan çok"}


def _o(x: Optional[float]) -> str:
    return tr.fmt(x, 1 if x is not None and x < 100 else 0)


def kucuk(x: float) -> str:
    """Küçük sayıda anlamlı iki basamak kalır: 0,42 · 0,073 · 12,3"""
    a = abs(x)
    return tr.fmt(x, 1 if a >= 10 else 2 if a >= 0.1 or not a else min(5, 1 - int(math.floor(math.log10(a)))))


def maliyet(x: dict) -> str:
    """Ödünç almanın maliyetini anlatan cümle; eşikler: olağan oranın iki katı ve 1,3 katı."""
    c, a, b = x["code"], _o(x["oran"]), _o(x["olagan"])
    if x["yer"] == "pahali":
        return f"{c} payını açığa satmak için ödünç almak yılda %{a} tutuyor; olağan oran %{b}. Ödünç verilecek pay az ya da açığa satmak isteyen çok."
    if x["yer"] == "ustu":
        return f"{c} payını açığa satmak için ödünç almak yılda %{a} tutuyor; olağan oran olan %{b} düzeyinin biraz üstünde."
    if x["yer"] == "olagan":
        return f"{c} payını açığa satmak için ödünç almak yılda %{a} tutuyor; olağan oran %{b}. Ödünç bulmakta darlık görünmüyor."
    if x["son"]:
        return f"{c} payında son 10 günde ödünç sözleşmesi yok; en son {tr.day(x['son'])} günü yılda %{_o(x['son_oran'])} idi."
    return ""


def buyukluk(x: dict) -> str:
    """Geri verilmemiş ödüncün büyüklüğünü anlatan cümle; eşikler: dolaşımın %5'i, üç günlük hacim."""
    if x["acik"] is None or x["dol"] is None or x["gun"] is None:
        return ""
    if not x["acik"]:
        return "Takasbank'ta geri verilmemiş ödünç payı yok."
    d, g = kucuk(x["dol"]), tr.fmt(x["gun"], 1)
    if x["dol"] >= O.YUKSEK or x["gun"] >= O.GUN:
        return f"Geri verilmemiş ödünç dolaşımdaki payların %{d} kadarı; hepsini geri almak {g} günlük işlem hacmi ister. Bu çok: fiyat yükselirse geri almak isteyenler birbirini sıkıştırabilir."
    if x["gun"] >= 1:
        return f"Geri verilmemiş ödünç dolaşımdaki payların %{d} kadarı; hepsini geri almak {g} günlük işlem hacmi ister."
    return f"Geri verilmemiş ödünç dolaşımdaki payların %{d} kadarı; hepsini geri almak bir günlük işlem hacminden azını ister."


def hisse(c, d0: int) -> Optional[Tuple[List[dict], Optional[dict]]]:
    """Tek hisse: (ekranın başına gelecek cümle ve kutular, grafik satırı); kaynakta hiç yoksa ya da veri inmemişse None."""
    P, code = O.piyasa(), c.code
    x = O.ozet(code, P)
    if not P or not x:
        return None
    c.src("Takasbank", max(P.gun[-1:] + P.agun[-1:]), "eod")
    s = [q for q in (maliyet(x), buyukluk(x)) if q]
    kutu = [("Ödünç oranı, yıllık", x["oran"], "pc", f"olağan oran %{_o(x['olagan'])}" if x["olagan"] else None, "str", ORAN) if x["oran"] is not None else
            ("Ödünç oranı, yıllık", None, "pc", "son 10 günde sözleşme yok", "str", ORAN),
            ("Geri verilmemiş ödünç", x["acik_tl"], "big", _hafta(x), "str", "Takasbank'ta gün sonunda hâlâ ödünçte olan payların değeri, TL") if x["acik"] is not None else None,
            ("Dolaşıma oranı", x["dol"], "pc", "ödünçteki pay ÷ fiili dolaşım", "str", DOLASIM) if x["dol"] else None,
            ("Kapatma süresi", "1 günden az" if x["gun"] < 1 else f"{tr.fmt(x['gun'], 1)} gün", "str", "ortalama hacmin tamamıyla", "str", SURE) if x["gun"] else None]
    bas = ([U.note(" ".join(s))] if s else []) + [U.tiles(kutu)]
    S = P.S[code]
    g = [d for d in P.gun if d >= d0]
    v = [S[d].oran if d in S else None for d in g]
    var = [q for q in v if q is not None]
    if not var:
        return bas, None
    ol = [P.olagan.get(d) for d in g]
    siv = max(var) > 12 * min(q for q in ol if q)
    tep = max(var)
    td = g[v.index(tep)]
    a = [d for d in P.agun if d >= d0]
    fs = x["acik"] / x["dol"] * 100 if x["acik"] and x["dol"] else None
    sol = U.line("Ödünç almanın yıllık oranı", [U.series(code, *U.kopuk(g, v), color=1), U.series("Olağan oran", *U.kopuk(g, ol), color="mute")], f="pc", dec=1, h=220, ranges=False, log=True, logon=siv,
                 note=f"Olağan oran, o gün ödünç verilen hisselerin ortasındaki orandır. Dönemin en yükseği %{_o(tep)}, {tr.day(td)}. {SAAT}")
    sag = U.line("Geri verilmemiş ödünç, fiili dolaşımın yüzdesi", [U.series("Dolaşıma oranı", *U.kopuk(a, [round((P.acik(code, d)[0] or 0) / fs * 100, 4) for d in a]), kind="area", color=3)], f="pc", dec=2, h=220, ranges=False, zero=True,
                 note="Bütün günler bugünkü fiili dolaşıma bölündü.") if fs and len(a) > 4 else None
    return bas, U.row(sol, sag) if sag else sol


def _hafta(x: dict) -> Optional[str]:
    if x["deg"] is None or not x["acik"]:
        return "bir hafta önce yoktu" if x["acik"] and x["acik0"] == 0 else None
    return f"bir haftada {tr.pct(x['deg'], 0)}" if abs(x["deg"]) < 1000 else f"bir haftada {tr.fmt(x['acik'] / x['acik0'], 0)} katı"


def piyasa(c) -> Optional[Tuple[List[dict], List[dict]]]:
    """Bütün hisseler: (ekranın başına gelecek cümle, bloklar); veri inmemişse None."""
    P = O.piyasa()
    T = O.tablo(P)
    if not P or not P.gun or not P.agun or not T:
        return None
    d, g = P.agun[-1], P.gun[-1]
    c.src("Takasbank", max(d, g), "eod")
    top, n, _ = P.top.get(d) or (0, 0, 0)
    e = P.once(P.agun)
    ilk = max((x for x in T if x["oran"] is not None and x["od"] == g), key=lambda x: x["oran"], default=None)
    s = []
    if ilk and ilk["olagan"]:
        s.append(f"Açığa satması en pahalı hisse {ilk['code']}: payı ödünç almak yılda %{_o(ilk['oran'])} tutuyor, olağan oran %{_o(ilk['olagan'])}." if ilk["yer"] != "olagan" else
                 f"Bugün ödüncü belirgin biçimde pahalı hisse yok; olağan oran yılda %{_o(ilk['olagan'])}.")
    if top and e and P.top.get(e, (0,))[0]:
        t0 = P.top[e][0]
        s.append(f"Takasbank'ta geri verilmemiş ödünç {tr.big(top)} TL, {n} hissede; bir hafta önce {tr.big(t0)} TL idi.")
    rows = [dict(x, name=name(x["code"]), s=[None if v is None else round(v, 2) for v in ((P.S[x["code"]][q].oran if q in P.S[x["code"]] else None) for q in P.gun[-30:])],
                 k=x["kat"], w=x["oran"] - x["oran0"] if x["oran"] is not None and x["oran0"] is not None else None, od=x["od"] or None) for x in T]
    pahali = U.table("En pahalı ödünç", [U.col("code", "Kod", "sym"), U.col("name", "Ad"), U.col("oran", "Yıllık oran", "pc", heat="seq", tip=ORAN), U.col("k", "Katı", "n1", tip="Hissenin oranı ÷ olağan oran"),
                     U.col("w", "1 hafta", "chg", dec=1, tip="Oranın bir haftalık değişimi, puan"), U.col("acik_tl", "Ödünçte", "big", tip="Gün sonunda hâlâ ödünçte olan payların değeri, TL"), U.col("dol", "Dolaşıma oranı", "pc", dec=2, tip=DOLASIM),
                     U.col("s", "30 gün", "spark", tip="Ödünç oranının son 30 seansı")],
                     rows, sort=["oran", -1], limit=12, search=False, cmd="{code} ACS", note=f"Oranlar {tr.day(g)}, geri verilmemiş ödünç {tr.day(d)} günündendir. {SAAT}")
    art = [x for x in rows if (x["fark"] or 0) >= 1e6]
    artan = U.table("Geri verilmemiş ödüncü bir haftada en çok artanlar", [U.col("code", "Kod", "sym"), U.col("fark", "Artış", "big", tip="Bir haftada eklenen payların bugünkü değeri, TL"), U.col("acik_tl", "Şimdi", "big"), U.col("dol", "Dolaşıma oranı", "pc", dec=2, tip=DOLASIM),
                    U.col("oran", "Yıllık oran", "pc")], sorted(art, key=lambda x: -x["fark"]), nosort=True, search=False, limit=8, cmd="{code} ACS", empty="Bir haftada 1 milyon TL'den çok artan hisse yok.", note="Yeni açığa satışların nerede toplandığını gösterir.")
    G = [q for q in O.sonra(P) if q["hisse"] >= 5]
    ne = U.table("Ödüncü pahalı hisse sonra ne yapmış?", [U.col("b", "Yıllık oran", tip="Hissenin o günkü ödünç oranı"), U.col("hisse", "Hisse", "int"), U.col("once", "Önceki 5 gün", "pct", tip="BIST 100'e göre getiri; hisselerin ortası"),
                 U.col("sonra", "Sonraki 5 gün", "pct", tip="BIST 100'e göre getiri; hisselerin ortası"), U.col("g", "Endeksin gerisinde", al="r", tip="Sonraki 5 günde ortalama getirisi BIST 100'ün altında kalan hisse sayısı")],
                 [{"b": BANT[q["lo"]], "hisse": q["hisse"], "once": q["once"], "sonra": q["sonra"], "g": f"{q['geri']} / {q['hisse']}"} for q in G], nosort=True, search=False, csv=False,
                 note=f"{tr.day(P.gun[0])} gününden beri. Her hisse, bandında geçirdiği günlerin ortalamasıyla bir kez sayıldı. Pahalı ödünç az sayıda hissede görülür; geçmişteki fark gelecekte sürmeyebilir.") if len(G) > 2 else None
    Z = O.zirve(P)
    tepe = U.table("Bir yılın ödünç sıkışmaları", [U.col("code", "Kod", "sym"), U.col("d", "En pahalı gün", "date"), U.col("oran", "Yıllık oran", "pc", heat="seq"), U.col("tutar", "O gün ödünç", "big", tip="O gün Takasbank'ta ödünç verilen, TL"),
                   U.col("once", "Önceki 5 gün", "pct", tip="BIST 100'e göre getiri"), U.col("sonra", "Sonraki 20 gün", "pct", tip="BIST 100'e göre getiri; 20 seans dolmamışsa boş")], Z, sort=["oran", -1], limit=8, search=False, cmd="{code} ACS",
                   note="Her hissenin ödüncünün en pahalı olduğu gün; olağan oranın en az altı katına çıkanlar.") if Z else None
    return [U.note(" ".join(s))] if s else [], [U.row(pahali, artan, w=(3, 2))] + ([U.row(tepe, ne)] if tepe and ne else [x for x in (tepe, ne) if x])

"""Bir şirketin benzerleri, tek tanımla: DES, RV ve altı soru aynı kümeyle kıyaslar, medyan her ekranda aynı sayıdır.

Önce aynı iş, sonra benzer büyüklük. Dünyada: aynı sanayi kolunda, piyasa değeri onda biriyle on katı arasında, büyüklüğü ve kârlılığı en yakın en çok 24 şirket. Kolda o boyda sekiz şirket yoksa
aynı sektörde o boyda olanlar: Apple'ın benzeri Dell ya da Xiaomi değil, Microsoft, Nvidia ve TSMC'dir. Borsa İstanbul'da kümeler küçüktür: sektörde o boyda sekiz şirket yoksa boya bakılmaz.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from . import inst, market, wfin, yurtdisi

KAT, AZ, COK = 10.0, 8, 24          # boy sınırı (kat), kümenin en az ve en çok üyesi


class Emsal(NamedTuple):
    syms: List[str]                 # tam semboller, kendisi hariç, büyükten küçüğe
    W: Dict[str, dict]              # onların ve kendisinin satırları; dünyada tutarlar dolar, BIST'te TL
    ad: str                         # sanayi kolu ya da sektör
    genis: bool                     # kolda o boyda yeterince şirket yoktu, sektöre bakıldı
    boy: bool                       # büyüklükleri de benzer
    elle: bool = False              # kullanıcının kendi listesi

    def med(self, k: str) -> Optional[float]:
        """Benzerlerin medyanı, şirketin kendisi hariç. En az üç değer ister; temettü verimi yalnız ödeyenler arasındadır."""
        return wfin.med({s: self.W[s] for s in self.syms}, k, min(3, max(1, len(self.syms))))

    def tarif(self) -> str:
        """Kümenin nasıl seçildiği, okura"""
        n = len(self.syms)
        if not n:
            return ""
        if self.elle:
            return f"yazdığın {n} şirket"
        if self.genis:
            return f"{self.ad} sektöründe benzer büyüklükte {n} şirket; kendi kolunda bu boyda yeterince şirket yok"
        if self.syms[0].startswith("EQ:"):
            return f"Borsa İstanbul'da {self.ad} sektöründe benzer büyüklükte {n} şirket" if self.boy else f"Borsa İstanbul'da {self.ad} sektöründen {n} şirket"
        return f"{self.ad} kolunda büyüklüğü ve kârlılığı en yakın {n} şirket" if self.boy else f"{self.ad} kolundan {n} şirket"

    def adlar(self, n: int = 6) -> str:
        """En büyük birkaçının kodu: MSFT, NVDA, AVGO"""
        return ", ".join(s.partition(":")[2] for s in self.syms[:n])

    def yakin(self, sym: str, n: int = 8) -> List[str]:
        """Kümenin piyasa değeri en yakın üyeleri, büyükten küçüğe"""
        return sorted(sorted(self.syms, key=lambda s: (abs(math.log10(self.W[s]["mcap"] / self.W[sym]["mcap"])) if self.W[sym].get("mcap") else -self.W[s]["mcap"], s))[:n], key=lambda s: -self.W[s]["mcap"])


def _yakin(W: Dict[str, dict], sym: str, ss: Iterable[str], k: str) -> List[str]:
    """Büyüklüğü (ve k verilirse kârlılığı) en yakın şirketler, büyükten küçüğe. Kârlılıkta 10 puanlık fark, değerin on katı olması kadar uzaktır (wfin.near)."""
    m, v = W[sym].get("mcap") or 0, W[sym].get(k) if k else None
    boy = lambda s: abs(math.log10(W[s]["mcap"] / m)) if m else -W[s]["mcap"]
    kar = lambda s: 0.0 if v is None else 9.0 if W[s].get(k) is None else abs(W[s][k] - v) / 10
    return sorted(sorted(ss, key=lambda s: (boy(s) + kar(s) if m else boy(s), s))[:COK], key=lambda s: -W[s]["mcap"])


def yabanci(r: dict, me: Optional[dict] = None) -> Emsal:
    """Bütün dünyanın orta ve büyük şirketleri arasında"""
    sym = r["sym"]
    _, ad, W = wfin.kin(r, True, me)
    if not ad or sym not in W:
        return Emsal([], {}, "", False, False)
    m, k = W[sym].get("mcap") or 0, "ebitdam" if wfin.form(W[sym].get("ind")) == "XI_29" else "roe"
    ic = lambda x: bool(x.get("mcap")) and (not m or 1 / KAT <= x["mcap"] / m <= KAT)
    kol = [s for s, x in W.items() if s != sym and ic(x)]
    if len(kol) >= AZ or not m:
        return Emsal(_yakin(W, sym, kol, k), W, ad, False, bool(m))
    sek, ana = W[sym].get("sector"), wfin.home(r)
    G = {s: x for s, x in yurtdisi.world()[1].items() if sek and x.get("sector") == sek and ic(x) and not wfin.doubt(x) and not (ana and s == ana["sym"])}
    G[sym] = W[sym]
    for s in wfin._twice(G, sym):
        del G[s]
    ss = [s for s in G if s != sym]
    if len(ss) >= max(5, len(kol) + 1):
        return Emsal(_yakin(G, sym, ss, ""), {**W, **G}, str(sek), True, True)
    return Emsal(_yakin(W, sym, [s for s, x in W.items() if s != sym and x.get("mcap")], k), W, ad, False, False)


def yerli(code: str, sn: Dict[str, dict]) -> Emsal:
    """Borsa İstanbul'da aynı sektörde"""
    sym, me = "EQ:" + code, sn.get(code) or {}
    W = {"EQ:" + c: sn[c] for c in market.peers(sn, code) if c != code and sn[c].get("mcap")}
    ss, m = list(W), me.get("mcap") or 0
    W[sym] = me
    boy = [s for s in ss if m and 1 / KAT <= W[s]["mcap"] / m <= KAT]
    return Emsal(_yakin(W, sym, boy if len(boy) >= AZ else ss, ""), W, me.get("sector") or (inst.get(sym) or {}).get("sector") or "", False, len(boy) >= AZ)


def of(r: dict, me: Optional[Dict[str, Any]] = None) -> Emsal:
    return yerli(r["code"], market.snap(True)[1]) if r["kind"] == "EQ" else yabanci(r, me)

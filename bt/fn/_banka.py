"""Bankaların haftalık nabzı: SEKT Bankacılık ile banka hisselerinin NABIZ ekranında aynı parça."""
from __future__ import annotations

from typing import List

from ..core import tr
from ..model import banka as B
from . import ui as U
from ._ortak import ago

TAKIP = "Ödemesi 90 günden çok geciken kredi ÷ (kredi + geciken kredi)"
AYNI = 0.5                       # %; bundan küçük gerçek değişim “yerinde sayıyor”


def _p(x: float) -> str:
    return tr.fmt(abs(x), 1)


def cumle(x: dict) -> str:
    """Kredinin gerçek büyümesi, takibe düşen oranın yönü ve en yüksek olduğu yer. Oran bir yılda 0,2 puandan az değiştiyse yatay sayılır."""
    r, o, o0 = x["reel"], tr.fmt(x["oran"], 1), tr.fmt(x["oran0"], 1)
    s = [f"Banka kredileri bir yılda %{_p(x['tl'])} arttı; enflasyon düşülünce yerinde sayıyor." if abs(r) < AYNI else f"Banka kredileri bir yılda %{_p(x['tl'])} arttı; enflasyon düşülünce %{_p(r)} büyüdü." if r > 0 else
         f"Banka kredileri bir yılda %{_p(x['tl'])} arttı; enflasyon düşülünce %{_p(r)} küçüldü."] if x["tl"] > 0 else [f"Banka kredileri bir yılda %{_p(x['tl'])} azaldı; enflasyon düşülünce %{_p(r)} küçüldü."]
    f = round(x["oran"] - x["oran0"], 1)
    s.append(f"Takibe düşen kredilerin oranı %{o}; bir yıl önce %{o0} idi: geciken borcun payı büyüyor." if f >= B.YATAY else f"Takibe düşen kredilerin oranı %{o}; bir yıl önce %{o0} idi: geciken borcun payı küçülüyor." if f <= -B.YATAY else
             f"Takibe düşen kredilerin oranı %{o}; bir yıl önce %{o0} idi: belirgin değişim yok.")
    if len(x["ic"]) == 2:
        u = max(x["ic"], key=lambda q: q[1])
        s.append(f"En yüksek olduğu yer: {u[0]} (%{tr.fmt(u[1], 1)}).")
    return " ".join(s)


def haftalik(c) -> List[dict]:
    """Cümle, dört kutu, iki grafik. Seriler gelmediyse boş liste."""
    x = B.ozet()
    if not x:
        return []
    c.src("TCMB", x["d"], "")
    bas = ago(years=2)
    ln = lambda sid, reel, ad, renk: U.series(ad, *(list(q) for q in zip(*B.cizgi(sid, reel, bas))), color=renk) if B.cizgi(sid, reel, bas) else None
    ss = lambda *v: [q for q in v if q]
    return [U.note(cumle(x), title="Bankaların haftalık nabzı"),
            U.tiles([("Krediler, gerçek", x["reel"], "pct", f"TL ile {tr.pct(x['tl'], 1, True)}", "str", "Yurt içi krediler, yıllık değişim; altında enflasyon düşülmeden", "MAC KREDI.Y"),
                     ("TL mevduat, gerçek", x["mevduat"], "pct", "yıllık", "str", "TL mevduatın enflasyondan arındırılmış yıllık değişimi", "MAC MEVTL") if x["mevduat"] is not None else None,
                     ("Takibe düşen kredi", x["oran"], "pc", f"bir yıl önce %{tr.fmt(x['oran0'], 1)}", "str", TAKIP, "MAC TAKIP.O")]
                    + [(ad, v, "pc", f"bir yıl önce %{tr.fmt(v0, 1)}", "str", TAKIP, f"MAC {sid}") for (ad, v, v0), (sid, _) in zip(x["ic"], B.ORAN[1:])]),
            U.row(U.line("Takibe düşen kredi oranı", ss(*(ln(s, False, ad, i + 1) for i, (s, ad) in enumerate(B.ORAN))), f="pc", h=220, note="Bankalar geciken krediyi varlık şirketine satınca ya da silince oran, borçlu ödemeden de düşer."),
                  U.line("Gerçek yıllık büyüme", ss(ln(B.KREDI, True, "Bütün krediler", 1), ln(B.TUKETICI, True, "Tüketici kredisi ve kart", 2), ln(B.MEVDUAT, True, "TL mevduat", 4)), f="pct", h=220, zero=True, note="Kredilerin bir bölümü dövizdir; kur artışı onları TL olarak büyütür."))]

"""Sistem ekranları: FLDS API"""
from __future__ import annotations

import subprocess
from typing import List

from .. import KISA, dil
from ..core import paths
from ..core.errors import UserError
from ..model import ev, market, metrics
from . import action, fn
from . import ui as U


BIRIM = {"x": "kat", "tl": "TL", "big": "TL", "pp": "yüzde puan"}
PUAN = {"f": "0–9 puan", "z": "puan", "beta": "", "corr": "", "gc": "", "rsi": "0–100 puan", "score": "0–100 puan"}          # sayı biçimi aynı, ölçeği ayrı; beta, korelasyon ve kesişim birimsizdir


def _birim(k: str, u: str) -> str:
    return PUAN.get(k, "0–100 puan" if k.startswith("s_") else u) if u == "puan" else BIRIM.get(u, u)


@fn("FLDS", "Alan sözlüğü", "Sistem", alias=("ALANLAR", "SOZLUK"), desc="Terminalde kullanılan bütün oran ve göstergelerin tanımı")
def flds(c):
    """Aynı formül her ekranda kullanılır: DES, RV, EQS, COMP ve alarmlar bu tablodaki hesabı okur."""
    dirs = {1: "yüksek iyi", -1: "düşük iyi", 0: ""}
    tpl = {"XI_29": "sanayi", "UFRS": "banka", "UFRS_K": "sigorta", "XI_29K": "finansal"}
    rows = [{"id": dil.alan(k), "n": v[0], "g": v[1], "u": _birim(k, v[2]), "dir": dirs[v[3]], "f": v[4], "t": "hepsi" if len(v[5]) == 4 else ", ".join(tpl[x] for x in v[5])} for k, v in metrics.CAT.items()]
    rows += [{"id": dil.alan(k), "n": v[0], "g": "Teknik" if v[1] != "Sahiplik" else "Sahiplik", "u": _birim(k, v[2]), "dir": "", "f": v[3], "t": "hepsi"} for k, v in market.TECH.items()]
    ilk: dict = {}
    rows.sort(key=lambda r: ilk.setdefault(r["g"], len(ilk)))              # grup başlığı bir kez yazılsın
    return U.table("Alanlar", [U.col("n", "Ad"), U.col("id", "Kod"), U.col("u", "Birim"), U.col("f", "Formül", "str", w="wide"), U.col("dir", "Yön"), U.col("t", "Uygulandığı şirketler")], rows, group="g", search=True, limit=200)


# --- Bağla ------------------------------------------------------------------------------------------------------------------
# Yapay zekânın kullandığı araçlar, kullanıcının diliyle; modelin okuduğu tanımlar bt/mcp.py ARACLAR'dadır
ARACLAR = (("run_screen", "Ekran okur", "Senin gördüğün ekranı sade metin olarak: özet, emsaller, temettü, haber, faiz eğrisi"), ("price_history", "Fiyat geçmişine bakar", "Dönemin getirisi, en yüksek ve en düşük kapanış, zirveden en büyük düşüş; başka para biriminde de"),
           ("financials", "Mali tablo okur", "Gelir tablosu, bilanço, nakit akışı ve oranlar, yıllık ya da çeyreklik"), ("screen_stocks", "Hisse tarar", "Yazdığın koşullara uyan şirketler; bir ülkede, bir endekste ya da bütün dünyada"),
           ("economic_data", "Ekonomi verisi okur", "Enflasyon, faiz, büyüme, işsizlik; ülkelerin yıllık verileri ve öngörüleri"), ("find_symbol", "Sembol bulur", "Adını yazdığın şirketin, endeksin, paranın, emtianın kodu"), ("list_screens", "Ekranları listeler", "Hangi soruya hangi ekranın yanıt verdiği"))


def _ornek(e: ev.Ev) -> str:
    """Örneklerdeki hisse: İngilizce arayüzde Apple, ötekilerde kullanıcının ülkesinin hissesi"""
    if dil.secili() == "en":
        return "AAPL"
    return ev.hisse(e)["code"] if hasattr(ev, "hisse") else "THYAO" if e.bist else "AAPL"


def _sorular(s: str, ulke: str) -> List[str]:
    return [f"{s} son beş yılda dolarla ne kazandırdı, S&P 500 ne kazandırdı?", "Apple ile Microsoft'un faaliyet kâr marjı son yıllarda nasıl değişti?",
            "Almanya'da F/K'sı 12'nin altında, özsermaye kârlılığı yüzde 15'in üstünde hangi şirketler var?", f"{ulke}: enflasyon ve politika faizi son iki yılda nasıl değişti?"]


@action("mcp_dene")
def mcp_dene(b):
    """Yapay zekâ programının çalıştıracağı komutu aynen çalıştırıp bir fiyat sorar: yol, Python ve veri yerindeyse yanıt gelir."""
    from .. import mcp
    try:
        return mcp.sina()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        raise UserError("Bağlantı komutu yanıt vermedi", hint=f"Programın klasörü taşındıysa terminali yeniden başlat; satır yeni yolla yazılır. Ayrıntı: {type(e).__name__}")


@fn("API", "Bağla", "Sistem", alias=("BAGLA", "CONNECT", "MCP", "PYTHON", "JUPYTER"), desc="Yapay zekâ programını, Excel'i ya da Python'u terminalin verisine bağlayan, kopyalamaya hazır satırlar", ex="API")
def api(c):
    """Üç kapı: yapay zekâ programı, hesap tablosu, Python. Ardına bir komut yazılırsa (API AAPL RV) o ekranın tablolarının adresleri gelir."""
    from .. import mcp, yz
    e = ev.ev()
    s = _ornek(e)
    yol = lambda ne, url: {"u": url, "n": ne}
    return [U.custom("baglan", {"komut": dil.Ham(" ".join(c.args or [s, "HP", "5Y"])), "ornek": dil.Ham(s), "ad": dil.Ham(KISA), "mcp": dil.HamSoz(mcp.ayar()), "son": dil.HamSoz(yz.SON), "istemci": dil.Ham(str(paths.ROOT / "istemci")),
                                "araclar": [{"k": k, "n": n, "d": d} for k, n, d in ARACLAR], "sorular": _sorular(s, e.ad), "ondalik": dil.BICIM[dil.secili()]["ondalik"]}),
            U.table("Bütün adresler", [U.col("u", "Adres"), U.col("n", "Ne döner", "str", w="wide")], [
                yol("Bir ekranın ana tablosu, CSV. Türkçe ve İngilizce adlarıyla seçenekler: tablo ya da table (sırası, başlığından bir parça, liste), ondalik ya da decimal, dil ya da lang, bicim=json", url=f"/api/csv?t={s}+HP+5Y"),
                yol("Sembol başına bir satır, istediğin alanlar; adları FLDS ekranında. Tek sembol ve tek alan yazarsan yalnız o değer döner", url=f"/api/csv?s={s},MSFT&alan=px,pct,fk"),
                yol("Günlük geçmiş, JSON. adj: none, split, all; ccy: USD, EUR, ALTIN, REEL", url=f"/api/hist?s={s}&start=20240101&adj=all"),
                yol("Bir ekranın bütün verisi, JSON. s: sembol, a: ek sözcükler, ötekiler denetimlerin adıdır", url=f"/api/fn/DES?s={s}"),
                yol("Fiyatlar", url=f"/api/quotes?s={s},{'SPX' if s == 'AAPL' or not e.idx else e.idx.split(':')[-1]},{'USDTRY' if s == 'THYAO' else 'EURUSD'}"),
                yol("Sembol arama", url="/api/search?q=toyota"), yol("Bütün hisselerin gün sonu göstergeleri", url="/api/snap"), yol("Piyasa durumu ve işler", url="/api/status")],
                note="Adresler yalnız terminal açıkken ve bu bilgisayardan yanıt verir. Veri değiştiren istek X-BT: 1 başlığı ister.")]

"""TEFAS: yatırım, emeklilik ve borsa yatırım fonları."""
from __future__ import annotations

from typing import List, Tuple

from ..core import errors, tr
from ..core.errors import FetchError
from ..core.http import fetch

BASE = "https://www.tefas.gov.tr/api/funds/"
TYPES = {"YAT": "Yatırım fonu", "EMK": "Emeklilik fonu", "BYF": "Borsa yatırım fonu"}


def _post(path: str, body: dict, timeout: float = 40) -> list:
    v = fetch("tefas", BASE + path, body=body, expect="json", timeout=timeout).json()
    if v.get("errorCode") or v.get("errorMessage"):
        raise FetchError(errors.CONTRACT, str(v.get("errorMessage") or v.get("errorCode"))[:120])
    return v.get("resultList") or []


def returns(typ: str = "YAT") -> List[dict]:
    """Bütün fonların dönem getirileri tek çağrıda."""
    b = {"dil": "TR", "fonTipi": typ, "kurucuKodu": None, "sfonTurKod": None, "fonTurAciklama": None, "islem": 1, "fonTurKod": None, "fonGrubu": None,
         "donemGetiri1a": "1", "donemGetiri3a": "1", "donemGetiri6a": "1", "donemGetiri1y": "1", "donemGetiriyb": "1", "donemGetiri3y": "1", "donemGetiri5y": "1",
         "basTarih": None, "bitTarih": None, "calismaTipi": "2", "getiriOrani": None}
    out = []
    for x in _post("fonGetiriBazliBilgiGetir", b, 60):
        if x.get("fonKodu"):
            out.append({"code": x["fonKodu"], "name": x.get("fonUnvan") or "", "cat": (x.get("fonTurAciklama") or "").replace(" Şemsiye Fonu", ""), "typ": typ,
                        "risk": int(x["riskDegeri"]) if str(x.get("riskDegeri") or "").isdigit() else None, "open": bool(x.get("tefasDurum")),
                        "r1m": x.get("getiri1a"), "r3m": x.get("getiri3a"), "r6m": x.get("getiri6a"), "ytd": x.get("getiriyb"), "r1y": x.get("getiri1y"),
                        "r3y": x.get("getiri3y"), "r5y": x.get("getiri5y")})
    return out


def prices(code: str, months: int = 60) -> List[Tuple[int, float]]:
    """Günlük pay fiyatı. months: 1, 3, 6, 12, 36 ya da 60."""
    out = {}
    for x in _post("fonFiyatBilgiGetir", {"fonKodu": code, "dil": "TR", "periyod": months}):
        if x.get("tarih") and x.get("fiyat"):
            out[tr.ymd(x["tarih"][:10])] = float(x["fiyat"])
    return sorted(out.items())


def info(code: str) -> dict:
    v = _post("fonBilgiGetir", {"fonKodu": code, "dil": "TR"})
    if not v:
        raise FetchError(errors.NOTFOUND, code)
    x = v[0]
    return {"code": code, "name": x.get("fonUnvan"), "px": x.get("sonFiyat"), "day": x.get("gunlukGetiri"), "shares": x.get("payAdet"), "size": x.get("portBuyukluk"),
            "cat": x.get("fonKategori"), "rank": x.get("kategoriDerece"), "rank_n": x.get("kategoriFonSay"), "investors": x.get("yatirimciSayi"), "share": x.get("pazarPayi")}


def profile(code: str) -> dict:
    v = _post("fonProfilBilgiGetir", {"fonKodu": code, "dil": "TR"})
    if not v:
        return {}
    x = v[0]
    return {"isin": x.get("isinKodu"), "open": x.get("basIsSaat"), "close": x.get("sonIsSaat"), "min_buy": x.get("minAlis"), "min_sell": x.get("minSatis"),
            "buy_days": x.get("fonGeriAlisValor"), "sell_days": x.get("fonSatisValor"), "entry_fee": x.get("girisKomisyonu"), "exit_fee": x.get("cikisKomisyonu"),
            "risk": x.get("riskDegeri"), "status": x.get("tefasDurum"), "kap": x.get("kapLink"), "interest": x.get("faizIcerigi")}

"""Twelve Data'nın anahtarsız sembol listesi. Yalnız şirket dizininin eksik bıraktığı küçük borsaların kodları için, ayda bir istek."""
from __future__ import annotations

from typing import List

from ..core import errors
from ..core.errors import FetchError
from ..core.http import fetch

URL = "https://api.twelvedata.com/stocks"


def stocks(mic: str) -> List[dict]:
    """[{code, name, ccy, typ}]"""
    v = fetch("twelve", URL, params={"mic_code": mic}, expect="json").json().get("data")
    if not v:
        raise FetchError(errors.EMPTY, mic)
    return [{"code": x["symbol"], "name": x.get("name") or x["symbol"], "ccy": x.get("currency") or "", "typ": x.get("type") or ""} for x in v if x.get("symbol")]

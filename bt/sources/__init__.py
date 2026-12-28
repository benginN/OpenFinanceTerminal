"""Kaynak bağlantıları: her site kendi dosyasında. İndirir, doğrular, çevirir; ağa yalnız bt.core.http.fetch ile çıkar.

Koşulu programla okumayı yasaklayan sitelerin dosyası yayımlanan pakette bulunmayabilir (config/kaynaklar.csv, "ayri:<dosya>"). Dosya yoksa yerine bir vekil geçer:
aynı adları taşır, istek atmaz, çağrılan her işlevi errors.Yok fırlatır. Onu içe aktaran hesap ve ekran böylece hiçbir yerde ayrıca denetim yapmadan çalışır.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Dict

from ..core import errors
from . import birim

# Bağlantının dışından da okunan değerler: dosya olmasa da eldeki veri bunlarla okunur
SABIT: Dict[str, Dict[str, Any]] = {
    "yahoo": {"AD": "Yahoo Finance", "BATCH": 20, "MINOR": birim.MINOR, "money": birim.money},
    "cnbc": {"AD": "CNBC", "dated": birim.dated, "fx_day": birim.fx_day, "fx_last": birim.fx_last},
    "isy": {"AD": "İş Yatırım", "BATCH": 20, "CARD_V": 4, "CARD_COLS": {}}}


class Vekil(ModuleType):
    def __getattr__(self, ad: str):
        if ad.startswith("__"):
            raise AttributeError(ad)

        def istek(*a, **k):
            raise errors.Yok(self.AD)
        return istek


def _tak() -> None:
    for ad, d in SABIT.items():
        if not Path(__file__).with_name(ad + ".py").is_file():
            m = Vekil(f"{__name__}.{ad}", "Bu sitenin bağlantısı bu pakette yok.")
            m.__dict__.update(d)
            sys.modules[m.__name__] = m
            setattr(sys.modules[__name__], ad, m)


_tak()

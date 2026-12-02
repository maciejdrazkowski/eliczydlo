"""Okres miesięczny (`RRRR-MM`) z zapytania albo pola formularza.

Dopełnienie `ekrany.rok_z_napisu` dla ekranów, które pytają o miesiąc
(zamknięcia, VAT/JPK, CIT). Tylko kształt napisu i zakres miesiąca; czy
miesiąc należy do księgi, rozstrzyga adapter. Brak wartości to odmowa
(reguła 5 AGENTS.md), nie miesiąc „bieżący".
"""

from __future__ import annotations

import re

from fastapi import HTTPException

_OKRES = re.compile(r"(\d{4})-(\d{2})")
_ROK_MIN = 2000
_ROK_MAX = 2100


def okres_z_napisu(tekst: str | None) -> str:
    """`RRRR-MM` albo 400 z komunikatem; nic nie jest zgadywane."""
    trafienie = _OKRES.fullmatch((tekst or "").strip())
    if trafienie is None or not (_ROK_MIN <= int(trafienie.group(1)) <= _ROK_MAX) or not (
        1 <= int(trafienie.group(2)) <= 12
    ):
        raise HTTPException(status_code=400, detail=f"Zły okres (oczekiwano RRRR-MM): {tekst!r}.")
    return trafienie.group(0)

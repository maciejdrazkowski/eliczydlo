"""Dane przelewu zapisywane w kodzie QR: rachunek odbiorcy, kwota, nazwa odbiorcy i tytuł."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DanePrzelewuQr:
    rachunek: str
    kwota: Decimal
    odbiorca: str
    tytul: str

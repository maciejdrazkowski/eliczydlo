"""Typ odczytu liczb faktur dla innych modułów."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LiczbaFaktur:
    """Liczby faktur jednego kontrahenta w okresie. `nabywca` i `dostawca` patrzą na wszystkie lata."""

    identyfikator: str
    sprzedaz: int
    zakup: int
    nabywca: bool
    dostawca: bool

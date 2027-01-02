"""Typy odczytów rachunków dla innych modułów. Wpisy dokumentów są w `rdzen.dane_dokumenty`."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.bank.dane_rachunek import ZrodloRachunku


@dataclass(frozen=True, slots=True)
class RachunekKontrahenta:
    """Czynny rachunek kontrahenta. `numer` to numer znormalizowany. `w_wykazie` i `sprawdzono` są puste, gdy rachunku nie sprawdzono."""

    id: int
    numer: str
    waluta: str | None
    nazwa: str
    zrodlo: ZrodloRachunku
    zrodlo_dzien: date | None
    w_wykazie: bool | None
    sprawdzono: date | None

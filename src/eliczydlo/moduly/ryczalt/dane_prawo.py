"""Dane prawa do ryczałtu: to, co formularz i usługa podają przed liczeniem reguły.

Kurs i jego dzień przychodzą gotowe z usługi kursów, bo reguła nie sięga do bazy ani do sieci.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DanePrawa:
    poczatek_roku: date
    rozpoczyna: bool
    karta_teraz: bool
    karta_rok_wczesniej: bool
    pierwszy_przychod: date | None
    przychod_samodzielny: Decimal | None
    przychod_spolki: Decimal | None
    kurs: Decimal | None
    dzien_kursu: date | None

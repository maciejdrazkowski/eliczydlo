"""Dane prawa do ryczałtu: to, co formularz i usługa podają przed liczeniem reguły.

Kurs i jego dzień przychodzą gotowe z usługi kursów, bo reguła nie sięga do bazy ani do sieci.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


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


class Przyczyna(Enum):
    KARTA = auto()
    ZWOLNIENIE_OKRESOWE = auto()
    APTEKA = auto()
    WARTOSCI_DEWIZOWE = auto()
    CZESCI_POJAZDOW = auto()
    AKCYZA = auto()
    MALZONEK = auto()
    PRACODAWCA = auto()
    NIESPELNIENIE_WARUNKOW_SPRZEDAZY = auto()


@dataclass(frozen=True, slots=True)
class DaneUtraty:
    przyczyna: Przyczyna
    # Przy MALZONEK to dzień podjęcia zmienionej działalności, przy pozostałych dzień uzyskania przychodu z tej przyczyny.
    # Przy NIESPELNIENIE_WARUNKOW_SPRZEDAZY dzień, w którym warunki przestały być spełnione.
    dzien: date
    byla_rok_wczesniej: bool | None
    tylko_energia_oze: bool | None
    malzonek_na_skali: bool | None
    czynnosci_ze_stosunku_pracy: bool | None

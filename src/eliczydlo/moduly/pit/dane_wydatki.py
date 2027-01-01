"""Dane wydatku: rodzaje wydatków z art. 23 ust. 1 PIT, wejście reguły `pit.wylaczenie_kosztu` i polecenie operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class RodzajWydatku(Enum):
    REPREZENTACJA = auto()
    GRZYWNA = auto()
    KARA_ZA_WADY_LUB_ZWLOKE = auto()
    # Kara umowna spoza wyliczenia w pkt 19, np. za odstąpienie od umowy.
    KARA_UMOWNA_INNA = auto()
    FINANSOWANIE_INWESTYCJI = auto()
    SKLADKI_OD_NAGROD_Z_ZYSKU = auto()
    PAPIERY_WARTOSCIOWE = auto()
    UBYTEK_AKCYZOWY = auto()
    # VAT nieodliczony liczy reguła KPiR dla każdej księgi, więc nie ma go w tym wyliczeniu.


@dataclass(frozen=True, slots=True)
class DaneWydatku:
    rodzaj: RodzajWydatku
    # Złote z dokumentu, bez przeliczenia na inną walutę.
    kwota: Decimal
    # Tylko przy finansowaniu inwestycji, na dzień naliczenia. None to brak odpowiedzi, a nie „nie”.
    inwestycja_trwa: bool | None
    # Tylko przy ubytku akcyzowym. None to brak odpowiedzi, a nie „nie”.
    ubytek_zwolniony_z_akcyzy: bool | None


@dataclass(frozen=True, slots=True)
class PytanieWydatku:
    # Dzień poniesienia wydatku wybiera wersję przepisu, więc go nie można pominąć.
    dzien: date
    wydatek: DaneWydatku


@dataclass(frozen=True, slots=True)
class SprawdzWydatek:
    dzien: date
    rodzaj: RodzajWydatku
    kwota: Decimal
    inwestycja_trwa: bool | None
    ubytek_zwolniony_z_akcyzy: bool | None


@dataclass(frozen=True, slots=True)
class WynikWydatku:
    zdanie: str
    koszt: Decimal

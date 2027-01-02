"""Dane informacji VAT-UE: pozycja wejściowa reguły, wiersz informacji i stan złożenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


class GrupaUe(Enum):
    # Wartości są zapisywane w bazie jako tekst. Grupa1 do Grupa3 to sekcje informacji, Grupa4 to call-off.
    WDT = "wdt"
    WNT = "wnt"
    USLUGA = "usluga"
    CALL_OFF = "call_off"


class InformacjaUe(Enum):
    PRZED_TERMINEM = "przed_terminem"
    POPRAWNA = "poprawna"
    UCHYBIENIE = "uchybienie"
    UCHYBIENIE_WYJASNIONE = "uchybienie_wyjasnione"


@dataclass(frozen=True, slots=True)
class DanePozycjiUe:
    grupa: GrupaUe
    zarejestrowany_ue: bool
    # None znaczy, że numer nie był sprawdzony, a to nie to samo co nieważny.
    numer_wazny: bool | None
    # Tylko WDT: czy dostawa jest w VAT-UE według reguły stawki 0 %.
    do_vat_ue: bool
    # Tylko usługa: nabywca ma zwolnienie albo stawkę 0 % w swoim kraju.
    zwolniona_lub_zero: bool
    # Tylko usługa: nabywca rozlicza VAT (art. 100 ust. 10).
    rozlicza_nabywca: bool
    # Tylko WDT i WNT: transakcja trójstronna.
    trojstronna: bool
    # Wpisy okresu dla jednego kontrahenta, ze znakiem.
    kwoty: tuple[Decimal, ...]


@dataclass(frozen=True, slots=True)
class WierszUe:
    grupa: GrupaUe
    kraj: str
    numer: str
    trojstronna: bool
    # Wartość w złotych, całkowita, bo tak przyjmuje wzór VAT-UE. Call-off nie ma wartości.
    wartosc: int | None
    nr_zastapionego: str | None
    # Tylko call-off: czy towar wraca z procedury.
    powrot: bool | None


@dataclass(frozen=True, slots=True)
class WyjasnijUe:
    miesiac: Okres
    dzien: date
    opis: str

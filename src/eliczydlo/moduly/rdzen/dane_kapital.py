"""Dane kapitału zakładowego, udziałów i wypłat wspólnikom: wejścia reguł, polecenia i wyniki. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


@dataclass(frozen=True, slots=True)
class PakietUdzialow:
    """Jeden rodzaj udziałów w umowie: liczba, nominał, cena objęcia i głosy na udział."""

    liczba: int
    wartosc_nominalna: Decimal
    cena_objecia: Decimal
    glosow_na_udzial: int


@dataclass(frozen=True, slots=True)
class DaneKapitalu:
    """Wejście reguły `struktura_kapitalu`. Kapitał i umorzenia składa usługa z zapisów."""

    kapital: Decimal
    pakiety: tuple[PakietUdzialow, ...]
    # Nominał udziałów umorzonych z czystego zysku. Kapitał nadal je obejmuje, więc wchodzą do sumy osobno.
    umorzone_z_zysku: Decimal
    # Umowa spółki, art. 153: wspólnik może mieć tylko jeden udział.
    jeden_udzial_na_wspolnika: bool


class TytulWyplatyZUdzialu(Enum):
    DYWIDENDA = auto()
    ZALICZKA = auto()
    ZWROT_DOPLAT = auto()
    ZA_UMORZENIE = auto()
    ZWROT_WKLADU = auto()
    ODSETKI_OD_WKLADU = auto()
    ODSETKI_OD_UDZIALU = auto()
    INNY_Z_UDZIALU = auto()


@dataclass(frozen=True, slots=True)
class DaneWyplaty:
    """Wejście reguły `wyplata_wspolnikowi`. Kapitał zakładowy na dzień wypłaty podaje usługa."""

    tytul: TytulWyplatyZUdzialu
    kwota: Decimal
    aktywa_netto: Decimal
    kapital_zakladowy: Decimal


@dataclass(frozen=True, slots=True)
class SprawdzWyplate:
    tytul: TytulWyplatyZUdzialu
    dzien: date
    kwota: Decimal
    aktywa_netto: Decimal
    # Odpowiedź z polecenia podziału. Ten krok jej tylko przyjmuje, warunek likwidacji dopisuje N10-4-3.
    zobowiazania_splacone: bool | None = None


class RodzajZmianyKapitalu(Enum):
    # Wartości to nazwy w kolumnie `rodzaj`, zgodne z CHECK migracji.
    PODWYZSZENIE = "podwyzszenie"
    OBNIZENIE = "obnizenie"
    UMORZENIE = "umorzenie"
    STAN_POCZATKOWY = "stan_poczatkowy"


@dataclass(frozen=True, slots=True)
class ZapiszKapitalPoczatkowy:
    dzien: date
    kapital: Decimal


@dataclass(frozen=True, slots=True)
class WycofajKapitalPoczatkowy:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanyKapital:
    """Wynik zapisu kapitału początkowego: numer wpisu i to, co zapisano."""

    id: int
    dzien: date
    kapital: Decimal


@dataclass(frozen=True, slots=True)
class PodgladKapitalu:
    """Podgląd zapisu albo cofnięcia kapitału: to, co się stanie po potwierdzeniu."""

    skutki: tuple[str, ...]

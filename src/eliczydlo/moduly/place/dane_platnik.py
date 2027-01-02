"""Dane płatnika przy zasiłkach: termin wpłaty podatku, kto wypłaca zasiłek i wynagrodzenie płatnika."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


@dataclass(frozen=True, slots=True)
class DaneTerminuPodatku:
    """Termin nie ma własnych danych: dzień wpłaty daje ostatni dzień miesiąca pobrania."""


class RodzajUbezpieczonego(Enum):
    PRACOWNIK_ALBO_ZLECENIOBIORCA = auto()
    PRZEDSIEBIORCA_ALBO_WSPOLPRACUJACY = auto()
    DUCHOWNY = auto()
    PRACODAWCA_ZAGRANICZNY = auto()


class Wyplacajacy(Enum):
    # Wartość trafia do ustalenia `wyplaca`, więc ślad i odczyt pokazują ją po polsku bez tłumaczenia.
    PLATNIK = "platnik"
    ZUS = "zus"


@dataclass(frozen=True, slots=True)
class DanePlatnikaZasilkow:
    rodzaj: RodzajUbezpieczonego
    liczba_ubezpieczonych: int
    po_ustaniu: bool
    zus_wyplaca_od_poprzedniego_roku: bool


@dataclass(frozen=True, slots=True)
class DaneWyplacajacego:
    """Część poleceń. `liczba_ubezpieczonych` równe `None` znaczy, że program policzy ją z umów i osób."""

    po_ustaniu: bool
    zus_od_poprzedniego_roku: bool
    liczba_ubezpieczonych: int | None


@dataclass(frozen=True, slots=True)
class DaneWynagrodzeniaPlatnika:
    """Kwoty świadczeń wypłaconych w miesiącu, z `zasilki_wyplacone` w N06-place-2-8."""

    wyplacone: tuple[Decimal, ...]


@dataclass(frozen=True, slots=True)
class PolecenieKtoWyplaca:
    """Polecenie operacji `place.kto_wyplaca_zasilki`: umowa, pierwszy dzień zasiłku i dane wypłacającego."""

    umowa_id: int
    dzien: date
    po_ustaniu: bool
    zus_od_poprzedniego_roku: bool
    liczba_ubezpieczonych: int | None

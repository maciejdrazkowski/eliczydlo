"""Dane przychodu, zwolnienia i kosztów umowy: wejście reguł samochodu, zwolnienia z art. 21 i kosztów uzyskania przychodów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_umowa import Kup, RodzajUmowy
from eliczydlo.moduly.place.dane_kadry import PunktArt21


class RodzajSamochodu(Enum):
    # Samochód wodorowy liczy się jak elektryczny, więc trafia do tego samego wiersza tabeli.
    DO_60_KW_ALBO_ELEKTRYCZNY = auto()
    POZOSTALE = auto()


@dataclass(frozen=True, slots=True)
class DaneSamochodu:
    rodzaj: RodzajSamochodu
    # None oznacza cały miesiąc, a liczba od 1 do 30 to część miesiąca, w której samochód służył do celów prywatnych.
    dni: int | None
    odplatnosc: Decimal


@dataclass(frozen=True, slots=True)
class DaneZwolnienia:
    # Wynagrodzenie zawiera także wpłatę pracodawcy do PPK, bo ta wpłata jest przychodem z tego samego stosunku.
    wynagrodzenie: Decimal
    zasilek_macierzynski: Decimal
    data_urodzenia: date
    plec: Plec
    rezygnacja_148: bool
    oswiadczenie: PunktArt21 | None
    rok_od: int | None
    rok_do: int | None
    # Suma zwolnień osoby w roku wypłaty, z dotychczasowych wypłat tego roku.
    wykorzystano: Decimal


@dataclass(frozen=True, slots=True)
class DaneKosztow:
    rodzaj: RodzajUmowy
    kup: Kup
    # Flaga działa tylko przy TWORCA: wtedy decyduje o podwyższonym koszcie reszty etatu. Przy innych kosztach decyduje rodzaj kup.
    podwyzszone: bool
    przychod: Decimal
    przychod_zwolniony: Decimal
    przychod_autorski: Decimal
    skladki_ubezpieczonego: Decimal
    wiele_stosunkow: bool
    # Koszt w miesiącu liczy się na stosunek, a koszt w roku na osobę u tego płatnika.
    kup_w_miesiacu: Decimal
    kup_w_roku: Decimal
    kup_autorskie_w_roku: Decimal
    zwolnione_etat_w_roku: Decimal

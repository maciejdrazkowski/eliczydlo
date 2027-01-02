"""Typy odczytów z list płac dla innych modułów: nieobecności 331, podstawa wymiaru i zatrudnienie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class NieobecnoscRsa:
    """Nieobecność 331 z zatwierdzonej listy: kwota to wynagrodzenie za `dni` dni."""

    id: int
    osoba_id: int
    umowa_placowa_id: int
    kod: str
    okres: Okres
    wyplaca: Wyplacajacy | None
    dni: int | None
    kwota: Decimal | None


@dataclass(frozen=True, slots=True)
class WynagrodzenieMiesiaca:
    """Wynagrodzenie umowy za miesiąc należności, sumowane po listach tego miesiąca."""

    miesiac: Okres
    stale: Decimal
    zmienne: Decimal | None
    skladki: Decimal
    godziny_obowiazujace: Decimal | None
    dni_obowiazujace: int | None


@dataclass(frozen=True, slots=True)
class WynagrodzeniaMiesiaca:
    """Wypłaty miesiąca według rodzaju umowy i liczby różnych osób."""

    pierwszy_dzien: date
    wynagrodzenia_praca: Decimal
    wynagrodzenia_inne: Decimal
    osoby_praca: int
    osoby_inne: int
    osoby_razem: int


@dataclass(frozen=True, slots=True)
class ZatrudnienieRoku:
    """Etaty z umów o pracę bez wspólników oraz wypłaty po miesiącach roku."""

    dni_z_3_etatami: int
    dni_z_1_etatem: int
    etaty_na_koniec: Decimal
    etaty_na_koniec_poprzedniego: Decimal
    miesiace: tuple[WynagrodzeniaMiesiaca, ...]

"""Typy ekwiwalentu za niewykorzystany urlop: dane rachunku, polecenia zapisu i podglądu, wybór listy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class SkladnikiZmienne:
    """Składniki wypłacone w okresie. Dni równe obowiązującym znaczą, że okres przepracowano w całości."""

    wyplacono: Decimal
    dni_pracy: int
    dni_obowiazujace: int


@dataclass(frozen=True, slots=True)
class DaneEkwiwalentu:
    stale: Decimal
    zmienne: SkladnikiZmienne
    dluzsze: SkladnikiZmienne
    dni_roku: int
    niedziele: int
    swieta: int
    dni_wolne_z_rozkladu: int
    etat_licznik: int
    etat_mianownik: int
    norma_dobowa: Decimal
    godziny: Decimal


@dataclass(frozen=True, slots=True)
class DaneTerminuEkwiwalentu:
    ustanie: date
    # Brak dnia wypłaty firmy, np. bez listy za miesiąc ustania, liczy się jak dzień przed ustaniem.
    dzien_wyplaty_firmy: date | None


@dataclass(frozen=True, slots=True)
class DaneTerminuWyplaty:
    """Brak danych: termin wypłaty wynagrodzenia zależy tylko od dnia końca miesiąca i przepisu."""


@dataclass(frozen=True, slots=True)
class PoliczEkwiwalent:
    umowa_id: int
    ustanie: date
    godziny: Decimal
    stale: Decimal
    zmienne: SkladnikiZmienne
    dluzsze: SkladnikiZmienne
    dni_wolne_z_rozkladu: int | None


@dataclass(frozen=True, slots=True)
class ZapiszEkwiwalent:
    polecenie: PoliczEkwiwalent
    lista_id: int | None
    data_wyplaty: date | None


@dataclass(frozen=True, slots=True)
class UsunEkwiwalent:
    lista_id: int
    umowa_id: int


@dataclass(frozen=True, slots=True)
class PodgladEkwiwalentu:
    obliczenie: Obliczenie
    kwota: Decimal
    lista_id: int | None
    nowa_lista: bool
    data_wyplaty: date
    termin: date
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ListaDlaZapisu:
    lista_id: int | None
    data_wyplaty: date
    nowa: bool

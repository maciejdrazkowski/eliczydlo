"""Typy wersji propozycji miesiąca: to, co trafia do zapisu, i to, co z niego wraca.

Pola zapisanej pozycji i kwoty odpowiadają kolumnom z `0006_doradca_wersja.sql`. Pole `podpowiedz`
w zapisie nie trafia do bazy, bo schemat go nie przewiduje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.propozycja import GrupaPozycji, ParaPozycji, PozycjaMiesiaca, SkutekPozycji


class PowodWersji(Enum):
    POLICZONA = "policzona"
    WYBOR = "wybor"
    NOTATKA = "notatka"
    POWROT = "powrot"
    PRZYJECIE = "przyjecie"


@dataclass(frozen=True, slots=True)
class PozycjaWersji:
    pozycja: PozycjaMiesiaca
    kod: str | None
    wybral_czlowiek: bool
    odlozona: bool
    zgoda: bool
    # Kod sprzed cofnięcia. Pusty tekst znaczy, że go nie ma.
    podpowiedz: str
    # Pusty tekst znaczy brak notatki.
    notatka: str
    # None znaczy, że pozycji nie wliczono.
    skutek: SkutekPozycji | None


@dataclass(frozen=True, slots=True)
class KwotaWersji:
    klucz: str
    nazwa: str
    # None znaczy nieznaną kwotę, a wtedy `powod` jest podany.
    kwota: Decimal | None
    # Powód braku kwoty. Przy znanej kwocie pusty.
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanaPozycja:
    zrodlo: str
    pozycja: str
    nazwa: str
    grupa: GrupaPozycji
    kod: str | None
    wybral_czlowiek: bool
    odlozona: bool
    zgoda: bool
    skrot_danych: str
    notatka: str
    koszt: Decimal | None
    vat: Decimal | None
    opis_skutku: str


@dataclass(frozen=True, slots=True)
class ZapisanaWersja:
    id: int
    miesiac: Okres
    numer: int
    skrot: str
    powod: PowodWersji
    pozycje: tuple[ZapisanaPozycja, ...]
    kwoty: tuple[KwotaWersji, ...]
    przyjeta: bool


@dataclass(frozen=True, slots=True)
class PrzyjetaPozycja:
    para: ParaPozycji
    nazwa: str
    kod: str
    numer: int
    przyjeto: datetime

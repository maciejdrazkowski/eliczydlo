"""Reszty ulg: rodzaje ulg, kwoty z rocznika, podatnik roku i polecenia wpisu, cofnięcia oraz odczytu reszt."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.okres import Okno


class Ulga(Enum):
    BR = "br"
    PROTOTYP = "prototyp"
    ZWIEKSZENIE_PRZYCHODOW = "zwiekszenie_przychodow"
    TERMOMODERNIZACJA = "termomodernizacja"
    ZABYTKI = "zabytki"
    TERMINAL = "terminal"
    WOT = "wot"
    ROBOTYZACJA = "robotyzacja"
    ASI = "asi"


class SposobUlgi(Enum):
    ODLICZENIE = "odliczenie"
    ZWROT = "zwrot"
    POMNIEJSZENIE_ZALICZEK = "pomniejszenie_zaliczek"


@dataclass(frozen=True, slots=True)
class ResztaUlgi:
    ulga_kwota_id: int
    rok_powstania: int
    rok_liczenia: int
    kwota: Decimal
    wykorzystano: Decimal
    reszta: Decimal
    # Część reszty z art. 26e ust. 3d, najwyżej tyle, ile zostało.
    dodatkowa: Decimal


@dataclass(frozen=True, slots=True)
class OknoUdzialu:
    # Okno przycięte do roku, z udziałem licznik/mianownik.
    okno: Okno
    licznik: int
    mianownik: int


@dataclass(frozen=True, slots=True)
class PodatnikRoku:
    osoba_id: int | None
    cechy: Cechy
    okna: tuple[OknoUdzialu, ...]


@dataclass(frozen=True, slots=True)
class WpiszReszte:
    ulga: Ulga
    rok_powstania: int
    rok_liczenia: int
    wspolnik_id: str | None
    # Kwota jeszcze nieodliczona.
    kwota: Decimal
    # Część kwoty z art. 26e ust. 3d, poza ulgą centrum B+R 0.
    dodatkowa: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class CofnijReszte:
    ulga_kwota_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazReszty:
    rok: int
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class WierszReszty:
    id: int
    ulga: Ulga
    rok_powstania: int
    # None: liczba lat odliczenia jeszcze nie jest ustalona.
    ostatni_rok: int | None
    kwota: Decimal
    wykorzystano: Decimal
    reszta: Decimal


@dataclass(frozen=True, slots=True)
class ListaReszt:
    wiersze: tuple[WierszReszty, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikReszty:
    id: int
    zdanie: str

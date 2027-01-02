"""Dane spraw rocznych: stany, grupy, sprawa, wiersz i wynik. Żadnych reguł, SQL ani zapisów."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.podstawa import Termin


class StanRoczny(Enum):
    ZABLOKOWANE = auto()
    GOTOWE = auto()
    PLIK_ZAPISANY = auto()
    ZROBIONE = auto()


class GrupaRoczna(Enum):
    # Kolejność członków to kolejność grup na liście, a wycena walut ma być przed zamknięciem roku.
    WYCENA = auto()
    ZAMKNIECIE = auto()
    ZEZNANIE = auto()
    JPK = auto()
    INFORMACJE = auto()
    SPRAWOZDANIE = auto()


@dataclass(frozen=True, slots=True)
class SprawaRoczna:
    klucz: str
    nazwa: str
    grupa: GrupaRoczna
    encja_id: str
    stan: StanRoczny
    # None: przepis nie podaje terminu.
    termin: Termin | None
    # Niepuste tylko przy ZABLOKOWANE.
    braki: tuple[OpisOdmowy, ...]
    # Klucz operacji, która posuwa sprawę dalej. Pusty przy ZROBIONE.
    operacja: str
    # Tej operacji nie da się cofnąć.
    nieodwracalna: bool
    zrobiono: date | None


@dataclass(frozen=True, slots=True)
class PokazSprawyRoczne:
    # Rok podatkowy albo rok, w którym kończy się okres obrotowy.
    rok: int


@dataclass(frozen=True, slots=True)
class WierszRoczny:
    id: int
    sprawa: SprawaRoczna
    nazwa: str
    stan: StanRoczny
    termin: date | None
    braki: str
    adres: str
    dopisek: str


@dataclass(frozen=True, slots=True)
class NieSprawdzonyModul:
    id: int
    modul: str
    powod: OpisOdmowy


@dataclass(frozen=True, slots=True)
class WynikSprawRocznych:
    wiersze: tuple[WierszRoczny, ...]
    niesprawdzone: tuple[NieSprawdzonyModul, ...]
    uwagi: tuple[str, ...]

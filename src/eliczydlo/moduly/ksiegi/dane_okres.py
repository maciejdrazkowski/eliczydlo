"""Dane roku obrotowego: rodzaje okresów, przyczyny zamknięcia ksiąg, polecenia i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajOkresu(Enum):
    ZWYKLY = auto()
    PIERWSZY = auto()
    PIERWSZY_POLACZONY = auto()
    PO_ZMIANIE = auto()
    KONIEC_KSIAG = auto()


class PodstawaZamkniecia(Enum):
    ZAKONCZENIE_DZIALALNOSCI = auto()
    PRZEKSZTALCENIE = auto()
    PRZEJECIE_JEDNOSTKI = auto()
    PODZIAL_LUB_POLACZENIE = auto()
    OGLOSZENIE_UPADLOSCI = auto()
    OTWARCIE_LIKWIDACJI = auto()


class Poczatek(Enum):
    DZIALALNOSC = auto()
    KSIEGI = auto()
    BRAK = auto()


@dataclass(frozen=True, slots=True)
class DaneRoku:
    """Rok obrotowy do sprawdzenia przez regułę. `koniec_przed_skroceniem` to koniec z tabeli przy zakończeniu, None dla nowego okresu."""

    okres: Okres
    rodzaj: RodzajOkresu
    przyjety_od: date | None
    podstawa_zamkniecia: PodstawaZamkniecia | None
    koniec_przed_skroceniem: date | None


@dataclass(frozen=True, slots=True)
class OtworzOkres:
    nazwa: str
    od: date
    do: date
    rodzaj: RodzajOkresu
    przyjety_od: date | None
    podstawa_zamkniecia: PodstawaZamkniecia | None


@dataclass(frozen=True, slots=True)
class ZakonczOkres:
    okres_obrotowy_id: int
    do: date
    podstawa_zamkniecia: PodstawaZamkniecia


@dataclass(frozen=True, slots=True)
class UsunOkres:
    okres_obrotowy_id: int


@dataclass(frozen=True, slots=True)
class OkresObrotowy:
    id: int
    nazwa: str
    okres: Okres
    rodzaj: RodzajOkresu
    zamkniety: bool

    # Ekran i lista biorą daty z tych pól, bo kolumna wyniku czyta atrybut wprost.
    @property
    def od(self) -> date:
        return self.okres.od

    @property
    def do(self) -> date:
        return self.okres.do


@dataclass(frozen=True, slots=True)
class PropozycjaOkresu:
    nazwa: str | None
    od: date
    do: date | None
    wymaga_dat: bool


@dataclass(frozen=True, slots=True)
class PokazOkresy:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class WynikOkresow:
    wiersze: tuple[OkresObrotowy, ...]
    uwagi: tuple[str, ...]

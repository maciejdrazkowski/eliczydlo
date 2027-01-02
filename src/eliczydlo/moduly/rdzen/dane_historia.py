"""Dane historii zdarzeń: filtry listy, wpis dziennika albo wykonania i strona listy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto

from eliczydlo.moduly.rdzen.opis_wpisu import ZmianaPola
from eliczydlo.silnik.okres import Okres


class StatusHistorii(Enum):
    """Filtr wyniku na liście. Wybór zawęża listę, liczniki na stronie zostają bez zmian."""

    UDANE = auto()
    NIEUDANE = auto()
    DO_SPRAWDZENIA = auto()


class ZakresHistorii(Enum):
    """Jak daleko od wybranego miesiąca sięga lista. Brak zakresu znaczy `OD_MIESIACA`."""

    OD_MIESIACA = auto()
    TEN_MIESIAC = auto()
    CALA_HISTORIA = auto()


class WynikZdarzenia(Enum):
    """Wynik jednego zdarzenia. Krok z niepewnym wynikiem nie jest porażką, tylko czeka na sprawdzenie."""

    UDANE = auto()
    NIEUDANE = auto()
    DO_SPRAWDZENIA = auto()


@dataclass(frozen=True, slots=True)
class PokazHistorie:
    """Filtry listy historii. `None` nic nie zawęża, a `strona=None` znaczy pierwszą stronę."""

    miesiac: Okres | None
    zakres: ZakresHistorii | None
    status: StatusHistorii | None
    operacja: str | None
    encja: str | None
    wejscie: str | None
    strona: int | None


@dataclass(frozen=True, slots=True)
class WpisHistorii:
    """Jeden wiersz listy i zarazem komplet panelu szczegółów.

    `id` wpisu dziennika jest dodatnie. Wpis wykonania ma id ujemne, żeby nie zderzył się z dziennikiem.
    `wiersz_id` i `osoba` są puste, gdy przeniesiony wpis nie ma wiersza albo osoby.
    `adres` wskazuje stronę wykonania, gdy program nie zna wyniku. Dla pozostałych wpisów jest pusty.
    """

    id: int
    czas: datetime
    nazwa: str
    zdanie: str
    encja: str
    wiersz_id: int | None
    wynik: WynikZdarzenia
    adres: str
    wejscie: str
    osoba: str | None
    powod: str | None
    id_polecenia: str
    zmiany: tuple[ZmianaPola, ...]
    opis_zmian: str
    przed: str
    po: str
    odmowa: str


@dataclass(frozen=True, slots=True)
class StronaHistorii:
    """Jedna strona listy wraz z licznikami. Liczniki liczą się przy wszystkich filtrach poza statusem."""

    wiersze: tuple[WpisHistorii, ...]
    uwagi: tuple[str, ...]
    strona: int
    stron: int
    razem: int
    wszystkich: int
    udanych: int
    nieudanych: int
    do_sprawdzenia: int

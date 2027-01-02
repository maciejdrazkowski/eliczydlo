"""Dane zawiązania spółki z o.o.: umowa, wpis do KRS, zgłoszenie i wkłady. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy
from eliczydlo.silnik.slad import Obliczenie


class StanSpolki(Enum):
    W_ORGANIZACJI = "w organizacji"
    WPISANA = "wpisana do KRS"
    ROZWIAZANA = "rozwiązana"


@dataclass(frozen=True, slots=True)
class ZapiszUmoweSpolki:
    dzien: date
    forma: FormaUmowy
    kapital: Decimal
    udzial: Decimal
    # Wymagane przy S24, przy akcie notarialnym może zostać puste.
    oplaty: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszWpisKrs:
    dzien: date


@dataclass(frozen=True, slots=True)
class CofnijZdarzenieSpolki:
    zdarzenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WynikZdarzenia:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class DaneZawiazania:
    """Wejście reguły `zawiazanie_spolki`. Składa je usługa z umowy, wpisu, siedziby i zapisanych pól."""

    umowa: date
    forma: FormaUmowy
    firma: str
    siedziba: str
    przedmiot: str
    czas_oznaczony: bool
    czas_trwania: str | None
    kapital: Decimal
    udzial: Decimal
    zgloszono: date | None
    podpisali_wszyscy: bool | None
    odmowa_prawomocna: date | None
    wpis: date | None
    wklady_wniesione: date | None
    oswiadczenie: date | None
    oswiadczenie_dolaczono: bool | None


@dataclass(frozen=True, slots=True)
class ZapiszZawiazanie:
    umowa_id: int
    siedziba: str
    przedmiot: str
    czas_oznaczony: bool
    czas_trwania: str | None
    zgloszono: date | None
    podpisali_wszyscy: bool | None
    odmowa_prawomocna: date | None
    wklady_wniesione: date | None
    oswiadczenie: date | None
    # Przy wzorcu z dniem wpisu wymagane: bez odpowiedzi reguła odmawia, bo od niej zależy termin oświadczenia.
    oswiadczenie_dolaczono: bool | None


@dataclass(frozen=True, slots=True)
class PokazZawiazanie:
    """Bez pól: pokazuje zawiązanie czynnej umowy spółki."""


@dataclass(frozen=True, slots=True)
class WynikZawiazania:
    id: int
    stan: StanSpolki
    obliczenie: Obliczenie
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WycofajZawiazanie:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WierszZawiazania:
    """Czynny wiersz `zawiazanie_spolki` tak, jak go czyta baza."""

    id: int
    umowa_id: int
    przedmiot: str
    czas_oznaczony: bool
    czas_trwania: str | None
    zgloszono: date | None
    podpisali_wszyscy: bool | None
    odmowa_prawomocna: date | None
    wklady_wniesione: date | None
    oswiadczenie: date | None
    oswiadczenie_dolaczono: bool | None


@dataclass(frozen=True, slots=True)
class DaneTerminuZgloszenia:
    forma: FormaUmowy
    umowa: date


@dataclass(frozen=True, slots=True)
class DaneTerminowWpisu:
    forma: FormaUmowy
    wpis: date

"""Dane roku podatkowego i ustawień CIT: odpowiedzi, profil, polecenia operacji i wyniki, oraz funkcje czyste liczące miesiące."""

from __future__ import annotations

import calendar
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.silnik.okres import Okres


class StatusCit(Enum):
    MALY = "maly"
    ROZPOCZYNAJACY = "rozpoczynajacy"
    POZOSTALY = "pozostaly"
    RYCZALT = "ryczalt"


class SposobZaliczek(Enum):
    MIESIECZNA = "miesieczna"
    KWARTALNA = "kwartalna"


class RodzajRoku(Enum):
    ZWYKLY = "zwykly"
    PIERWSZY = "pierwszy"
    PO_ZMIANIE = "po_zmianie"
    # Rok kończący się zamknięciem ksiąg rachunkowych (art. 8 ust. 6), krótszy niż 12 miesięcy.
    SKROCONY = "skrocony"


class RodzajPodatnika(Enum):
    ZWYKLY = "zwykly"
    BANK = "bank"
    BANK_SPOLDZIELCZY_ALBO_SKOK = "bank_spoldzielczy_albo_skok"
    GRUPA_KAPITALOWA = "grupa_kapitalowa"
    FUNDACJA_RODZINNA = "fundacja_rodzinna"


@dataclass(frozen=True, slots=True)
class OdpowiedziRok:
    rodzaj_roku: RodzajRoku
    rodzaj_podatnika: RodzajPodatnika
    dzien_rozpoczecia: date
    numer_roku: int


@dataclass(frozen=True, slots=True)
class DaneRokPodatkowy:
    okres: Okres
    rodzaj: RodzajRoku


@dataclass(frozen=True, slots=True)
class ProfilCit:
    id: int
    status: StatusCit
    zaliczki: SposobZaliczek
    podstawa: str
    od: date
    do: date | None


# Polecenia operacji. Odpowiedzi o roku są spłaszczone w `OpiszRok`, bo deklaracja operacji nie rozwija dataklasy w polu.
@dataclass(frozen=True, slots=True)
class PokazRok:
    dzien: date


@dataclass(frozen=True, slots=True)
class OpiszRok:
    rok: date
    rodzaj_roku: RodzajRoku
    rodzaj_podatnika: RodzajPodatnika
    dzien_rozpoczecia: date
    numer_roku: int


@dataclass(frozen=True, slots=True)
class ZapiszProfil:
    od: date
    status: StatusCit
    zaliczki: SposobZaliczek
    podstawa: str


@dataclass(frozen=True, slots=True)
class PoprawProfil:
    profil_id: int
    od: date
    status: StatusCit
    zaliczki: SposobZaliczek
    podstawa: str


@dataclass(frozen=True, slots=True)
class WynikRok:
    okres: Okres
    zdanie: str


@dataclass(frozen=True, slots=True)
class WynikZapisu:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class PodgladProfilu:
    od: date
    status: StatusCit
    zaliczki: SposobZaliczek
    podstawa: str


def rozpoczete_miesiace(okres: Okres) -> int:
    """Liczba miesięcy kalendarzowych, których choć jeden dzień leży w okresie."""
    return len(okres.miesiace())


def pelne_miesiace(okres: Okres) -> int:
    """Liczba miesięcy kalendarzowych objętych w całości.

    Gdy okres nie obejmuje żadnego pełnego miesiąca, wynik to 1 przy co najmniej 30 dniach, a inaczej 0.
    """
    liczba = sum(1 for czesc in okres.miesiace() if _caly_miesiac(czesc))
    if liczba > 0:
        return liczba
    return 1 if (okres.do - okres.od).days + 1 >= 30 else 0


def ostatni_dzien_miesiaca(dzien: date) -> date:
    return date(dzien.year, dzien.month, calendar.monthrange(dzien.year, dzien.month)[1])


def _caly_miesiac(czesc: Okres) -> bool:
    return czesc.od.day == 1 and czesc.do == ostatni_dzien_miesiaca(czesc.do)


@dataclass(frozen=True, slots=True)
class Temat[D]:
    """Formularz odpowiedzi jednego tematu. `kod` to część rodzaju `cit.<kod>`, `typ` to dataklasa odpowiedzi,
    a `kwoty` to pola trzymane jako kwoty wpisane. Pozostałe pola idą do oświadczeń.
    """

    kod: str
    # `Callable` zamiast `type`, bo tylko tak wywołanie konstruktora z nazwami pól przechodzi `mypy --strict` bez `Any`.
    typ: Callable[..., D]
    kwoty: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DaneTerminuZeznania:
    koniec_roku: date

"""Dane zgromadzenia wspólników spółki z o.o.: zawiadomienia, zgody, pełnomocnictwa, dokumenty, porządek obrad i strata. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly


class SposobZawiadomienia(Enum):
    LIST_POLECONY = auto()
    KURIER = auto()
    E_DORECZENIA = auto()
    EMAIL = auto()


class FormaZgody(Enum):
    BRAK = auto()
    DOKUMENTOWA = auto()
    PISEMNA = auto()


@dataclass(frozen=True, slots=True)
class ZawiadomienieWspolnika:
    """Wejście reguły zwołania: zawiadomienie jednego wspólnika. `zgoda_wazna` wylicza usługa regułą zgody."""

    udzialowiec_id: int
    sposob: SposobZawiadomienia
    wyslano: date
    zgoda_wazna: bool


@dataclass(frozen=True, slots=True)
class DaneZwolania:
    zawiadomienia: tuple[ZawiadomienieWspolnika, ...]


@dataclass(frozen=True, slots=True)
class WyslaneZawiadomienie:
    """Zawiadomienie z polecenia. `dzien_zgody` to None, gdy zgody nie ma."""

    udzialowiec_id: int
    sposob: SposobZawiadomienia
    wyslano: date
    forma_zgody: FormaZgody
    dzien_zgody: date | None


@dataclass(frozen=True, slots=True)
class SprawdzZwolanie:
    dzien: date
    umowa_wymaga_pisemnej: bool
    zawiadomienia: tuple[WyslaneZawiadomienie, ...]


@dataclass(frozen=True, slots=True)
class DaneZgody:
    forma: FormaZgody
    umowa_wymaga_pisemnej: bool


@dataclass(frozen=True, slots=True)
class DanePelnomocnika:
    forma: FormaZgody
    umowa_wymaga_pisemnej: bool
    czlonek_zarzadu_lub_pracownik: bool


@dataclass(frozen=True, slots=True)
class SprawdzPelnomocnika:
    dzien: date
    forma: FormaZgody
    umowa_wymaga_pisemnej: bool
    czlonek_zarzadu_lub_pracownik: bool


@dataclass(frozen=True, slots=True)
class DaneZadania:
    """Wejście reguły wydania dokumentów. Termin liczy się od dnia żądania, więc nie ma innych danych."""


@dataclass(frozen=True, slots=True)
class SprawdzTerminDokumentow:
    dzien: date


@dataclass(frozen=True, slots=True)
class DanePorzadku:
    rodzaje: tuple[RodzajUchwaly, ...]
    wynik_roku: Decimal
    podzial_poza_zgromadzeniem: bool


@dataclass(frozen=True, slots=True)
class PunktPorzadku:
    rodzaj: RodzajUchwaly


@dataclass(frozen=True, slots=True)
class SprawdzPorzadek:
    dzien: date
    punkty: tuple[PunktPorzadku, ...]
    wynik_roku: Decimal
    podzial_poza_zgromadzeniem: bool


@dataclass(frozen=True, slots=True)
class DaneStraty:
    """Kwoty straty i kapitałów są nieujemne. `strata_roku` to strata, a zero oznacza zysk albo brak straty."""

    strata_roku: Decimal
    straty_ubiegle: Decimal
    kapital_zapasowy: Decimal
    kapitaly_rezerwowe: Decimal
    kapital_zakladowy: Decimal


@dataclass(frozen=True, slots=True)
class SprawdzStrate:
    dzien: date
    strata_roku: Decimal
    straty_ubiegle: Decimal
    kapital_zapasowy: Decimal
    kapitaly_rezerwowe: Decimal

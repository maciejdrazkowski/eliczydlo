"""Dane reguł likwidacji i upadłości spółki z o.o.: polecenia, które trafiają do reguł. Nic tu nie zapisuje do bazy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class PrzyczynaRozwiazania(Enum):
    UCHWALA_NOTARIALNA = auto()
    UCHWALA_ELEKTRONICZNA = auto()
    UMOWA_SPOLKI = auto()
    WYROK = auto()
    INNA = auto()


@dataclass(frozen=True, slots=True)
class DaneLikwidacji:
    # Dzień uchwały, prawomocności wyroku albo innej przyczyny. Od niego liczy się otwarcie likwidacji.
    otwarcie: date
    przyczyna: PrzyczynaRozwiazania
    # Forma umowy spółki w S24. None znaczy, że program nie wie, czy umowa była w S24.
    umowa_z_wzorca: bool | None
    # Dzień ogłoszenia o likwidacji. None znaczy, że jeszcze nie ogłoszono, więc terminów nie ma.
    ogloszenie: date | None
    # Dzień podziału majątku. None znaczy samo planowanie bez podziału.
    podzial: date | None
    # Odpowiedź, czy długi są spłacone. None znaczy, że nikt jeszcze nie odpowiedział.
    zobowiazania_splacone: bool | None
    likwidatorzy_sadowi: bool


class StanUpadlosci(Enum):
    TRWA = auto()
    ZAKONCZONA = auto()
    ZASPOKOJENIE_WSZYSTKICH = auto()
    UKLAD = auto()
    UCHYLONA_ALBO_UMORZONA = auto()


@dataclass(frozen=True, slots=True)
class DaneUpadlosci:
    ogloszenie: date
    stan: StanUpadlosci

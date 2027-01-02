"""Dane dochodów zagranicznych ryczałtu: kraj, metoda opodatkowania i polecenia zapisu.

Kod wpisu to kraj, metoda i litera źródła, np. `DE.ODLICZENIE.D`. Po nim usługa znajduje wpis przy cofnięciu.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto
from typing import assert_never

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.silnik.okres import Okres


class MetodaZagraniczna(Enum):
    WYLACZENIE = auto()
    ODLICZENIE = auto()


@dataclass(frozen=True, slots=True)
class PrzychodZagraniczny:
    kraj: str
    metoda: MetodaZagraniczna
    zrodlo: ZrodloPrzychodu
    # Przy odliczeniu przychód jest też w ewidencji, przy wyłączeniu nie.
    przychod: Decimal
    # Część przychodu objęta art. 12 ust. 1 pkt 4.
    punkt4: Decimal
    # Przy wyłączeniu zero, bo tam podatek zagraniczny nie jest odliczany.
    podatek_zaplacony: Decimal
    # None znaczy brak odpowiedzi. Bez niej nie wiadomo, czy kraj jest na liście ze szkodliwą konkurencją podatkową.
    raj: bool | None
    # None znaczy brak odpowiedzi. Od niej zależy stawka nadwyżki punktu 4 od 2027 r.
    punkt4_powiazany: bool | None


@dataclass(frozen=True, slots=True)
class DaneZagranicy:
    rok: Okres
    # Suma ryczałtu przed doliczeniami.
    ryczalt: Decimal
    # Przychód razem przed odliczeniami, po zatorach. Od niego liczy się udział kraju, bo przychód kraju jest w ewidencji
    # przed odliczeniami. Przychodu po odliczeniach nie ma w tej regule.
    przychod_przed_odliczeniami: Decimal
    # Krajowy przychód punktu 4 roku, osobno z działalności i z najmu.
    punkt4_dzialalnosci: Decimal
    punkt4_najmu: Decimal
    # Oświadczenie małżonków z art. 12 ust. 6. Zmienia limit punktu 4 tylko przy najmie prywatnym.
    limit_malzonkow: bool
    kraje: tuple[PrzychodZagraniczny, ...]


@dataclass(frozen=True, slots=True)
class OdpowiedziZagranicy:
    # Odpowiedzi zapisuje się bez kwot, kwoty idą osobnymi wpisami.
    raj: bool | None
    punkt4_powiazany: bool | None


@dataclass(frozen=True, slots=True)
class ZapiszZagranice:
    rok: int
    wspolnik_id: str | None
    kraj: str
    metoda: MetodaZagraniczna
    zrodlo: ZrodloPrzychodu
    przychod: Decimal
    punkt4: Decimal
    podatek_zaplacony: Decimal
    raj: bool | None
    punkt4_powiazany: bool | None


@dataclass(frozen=True, slots=True)
class CofnijZagranice:
    rok: int
    wspolnik_id: str | None
    kod: str
    powod: str


@dataclass(frozen=True, slots=True)
class WynikZagranicy:
    rok: int
    wspolnik_id: str | None
    kod: str
    zdanie: str


def litera_zrodla(zrodlo: ZrodloPrzychodu) -> str:
    match zrodlo:
        case ZrodloPrzychodu.DZIALALNOSC:
            return "D"
        case ZrodloPrzychodu.NAJEM_PRYWATNY:
            return "N"
        case _:
            assert_never(zrodlo)


def kod_wpisu(kraj: str, metoda: MetodaZagraniczna, zrodlo: ZrodloPrzychodu) -> str:
    return f"{kraj}.{metoda.name}.{litera_zrodla(zrodlo)}"

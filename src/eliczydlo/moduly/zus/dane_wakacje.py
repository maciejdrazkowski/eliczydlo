"""Dane wakacji składkowych: wniosek, rozstrzygnięcie ZUS, cofnięcie i wynik zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class WynikWniosku(Enum):
    PRZYZNANE = "przyznane"
    ODMOWA = "odmowa"


@dataclass(frozen=True, slots=True)
class DaneWakacji:
    """Wejście reguły wakacji składkowych. Każde pole ma źródło w usłudze albo w wniosku."""

    zlozono: date
    miesiac: Okres
    # Zgłoszeni przez tego płatnika, z nim samym, w miesiącu przed miesiącem złożenia.
    ubezpieczeni: int
    # Przychód roku przed rokiem wniosku i wcześniejszego; 0 znaczy, że nie osiągnięto.
    przychod_rok_1: Decimal
    przychod_rok_2: Decimal
    # Kurs NBP z ostatniego dnia roboczego roku przed rokiem wniosku.
    kurs_euro: Decimal
    # None znaczy brak odpowiedzi.
    dla_bylego_pracodawcy: bool | None
    podlegal_w_poprzednim: bool
    skladki_nalezne_w_miesiacu: bool
    chorobowe_w_poprzednim: bool
    chorobowe_w_miesiacu_wniosku: bool
    # Czynne przyznanie zwolnienia w roku wskazanego miesiąca.
    wykorzystane_w_roku: bool
    # Składki E, R i W, a przy chorobowym zwolnionym także C.
    skladki: Decimal
    # Wolny limit w złotych; None znaczy brak odpowiedzi.
    de_minimis_wolne: Decimal | None


@dataclass(frozen=True, slots=True)
class WniosekWakacji:
    """Wniosek wpisany przez użytkownika. Przychody obejmują całą działalność, także poza programem."""

    osoba_id: int
    miesiac: Okres
    zlozono: date
    przychod_rok_1: Decimal
    przychod_rok_2: Decimal
    dla_bylego_pracodawcy: bool | None
    de_minimis_wolne: Decimal | None


@dataclass(frozen=True, slots=True)
class RozstrzygnijWakacje:
    osoba_id: int
    miesiac: Okres
    wynik: WynikWniosku
    data: date
    chorobowe_zwolnione: bool


@dataclass(frozen=True, slots=True)
class CofnijWakacje:
    osoba_id: int
    miesiac: Okres
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanyWniosek:
    oswiadczenie_id: int
    miesiac: Okres
    obliczenie: Obliczenie


@dataclass(frozen=True, slots=True)
class ZapisaneRozstrzygniecie:
    oswiadczenie_id: int
    miesiac: Okres
    wynik: WynikWniosku

"""Dane odliczeń od przychodu ryczałtu: tytuły osobiste, wejście reguły, polecenie zapisu i wynik zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu
from eliczydlo.silnik.okres import Okres


class TytulOsobisty(Enum):
    # Tytuły z art. 26 ust. 1 pkt 2a i pkt 5 ustawy o PIT. Ich wartości są nazwami kodów w tabeli rdzenia.
    SKLADKI_ZAGRANICZNE = auto()
    ZWROT_SWIADCZEN = auto()


@dataclass(frozen=True, slots=True)
class DaneOdliczen:
    okres: Okres
    # True w zeznaniu rocznym, False przy wpłacie zaliczki. Przy wpłacie część odliczeń czeka na zeznanie.
    roczne: bool
    # Wynik zwolnienia albo `czesci_z_przychodu`, przychód już po udziale wspólnika.
    czesci: tuple[CzescRyczaltu, ...]
    strata_dzialalnosci: Decimal
    strata_najmu: Decimal
    spoleczne: Decimal
    skladki_zagraniczne: Decimal
    zwrot_swiadczen: Decimal
    # Odliczenia osobiste z zeznania PIT bez IKZE i składek na związki zawodowe; kwota już po limitach PIT, których program nie liczy.
    osobiste_pit: Decimal
    # Wpłaty na IKZE w roku, kwota po limicie z przepisów o IKZE. Rozlicza je zeznanie roczne (art. 26 ust. 6g PIT), więc przy wpłacie odmowa.
    ikze: Decimal
    # Składki na związki zawodowe w roku, kwota po limicie z przepisów PIT. Rozlicza je zeznanie roczne (art. 26 ust. 6g PIT), więc przy wpłacie odmowa.
    zwiazki: Decimal
    zdrowotna_zaplacona: Decimal
    zdrowotna_odliczona: Decimal
    terminal: Decimal
    zabytki: Decimal
    termomodernizacja: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszOdliczenie:
    rok: int
    wspolnik_id: str | None
    tytul: TytulOsobisty
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WynikOdliczenia:
    # Numer i tabela są potrzebne do cofnięcia przez `rdzen.wpis_cofnij`.
    id: int
    tabela: TabelaWpisu
    zdanie: str

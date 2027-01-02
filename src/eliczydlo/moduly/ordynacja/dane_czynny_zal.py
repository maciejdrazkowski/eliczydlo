"""Czynny żal, korekta i widełki kary z Kodeksu karnego skarbowego: wejścia reguł i polecenia operacji. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class CzynZabroniony(Enum):
    # Korekta deklaracji albo księgi jest drogą czynnego żalu tylko dla tych czynów.
    DEKLARACJA_LUB_KSIEGA = auto()
    INNY = auto()


class FormaZawiadomienia(Enum):
    PISMO = auto()
    USTNIE_DO_PROTOKOLU = auto()
    # Przez konto w e-Urzędzie Skarbowym zawiadamia się tylko finansowy organ postępowania przygotowawczego.
    KONTO_E_US = auto()


@dataclass(frozen=True, slots=True)
class DaneCzynnegoZalu:
    # Dzień zawiadomienia albo korekty. Od niego zależy wersja reguły i wartości przepisów.
    dzien: date
    czyn: CzynZabroniony
    zlozono_korekte: bool
    # Korekta złożona w czasie kontroli albo postępowania nie jest prawnie skuteczna. Wołający podaje, czy spełnia ten warunek.
    korekta_prawnie_skuteczna: bool
    wszczeto_postepowanie: bool
    ujawniono_w_postepowaniu: bool
    organ_wiedzial: bool
    rozpoczeto_czynnosci: bool
    # Czynności organu, które nie dostarczyły podstaw do wszczęcia postępowania, nie przekreślają czynnego żalu.
    czynnosci_bez_podstaw: bool
    ujawnia_istotne_okolicznosci: bool
    # None znaczy, że zawiadomienia nie złożono.
    forma: FormaZawiadomienia | None
    organ_finansowy: bool
    uszczuplenie: Decimal
    zaplacono_w_terminie_organu: bool
    # Bez tego nie wiadomo, czy brak zapłaty da się jeszcze naprawić, więc pole jest zawsze wymagane.
    termin_organu_minal: bool
    # Sprawca, który kierował czynem albo nakłaniał do niego, nie korzysta z czynnego żalu.
    wylaczony_sprawca: bool


@dataclass(frozen=True, slots=True)
class DaneProguKks:
    # Kwota uszczuplenia albo wartość przedmiotu czynu, w złotych z groszami.
    kwota: Decimal
    dzien_czynu: date


@dataclass(frozen=True, slots=True)
class DaneWidelek:
    # Płaca minimalna i stawki kary według dnia czynu, nie dnia zawiadomienia.
    dzien_czynu: date

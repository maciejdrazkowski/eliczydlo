"""Dane ulgi abolicyjnej i przekazania 1,5 % na OPP: wejścia reguł, pytania usługi, polecenia i wyniki operacji."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class OdpowiedziAbolicji:
    # Dochód z pracy, usług, praw autorskich albo innego źródła z art. 27g ust. 1 pkt 1 i 2.
    zrodlo_objete: bool
    # Kraj z rozporządzenia o krajach wyłączonych. None znaczy, że nikt tego nie ustalił, więc reguła odmawia.
    kraj_wylaczony: bool | None
    # Etat, zlecenie od firmy i kontrakt menedżerski poza lądem wyłączają limit z art. 27g ust. 2 zdanie drugie (ust. 5). Działalność i prawa autorskie mają limit.
    praca_poza_ladem: bool


@dataclass(frozen=True, slots=True)
class DaneAbolicji:
    # Podatek od całego dochodu, według skali albo stawki liniowej, bez odliczeń z tej ulgi.
    podatek_proporcjonalny: Decimal
    # Ten sam podatek od dochodów z objętych źródeł liczony zgodnie z art. 27 ust. 8.
    podatek_z_wylaczeniem: Decimal
    zrodlo_objete: bool
    kraj_wylaczony: bool | None
    praca_poza_ladem: bool


@dataclass(frozen=True, slots=True)
class DaneOpp:
    # Podatek należny z zeznania, od którego liczy się 1,5 %.
    podatek_nalezny: Decimal
    # Numer KRS organizacji. Bez numeru nie ma komu przekazać kwoty, więc reguła odmawia.
    krs: str | None
    # Kwota wskazana przez podatnika. None znaczy najwyższą dozwoloną kwotę.
    wskazana_kwota: Decimal | None


@dataclass(frozen=True, slots=True)
class PytanieAbolicji:
    rok: int
    # None to właściciel jednoosobowej firmy, a przy spółce cywilnej numer wspólnika.
    wspolnik_id: str | None
    podatek_proporcjonalny: Decimal
    podatek_z_wylaczeniem: Decimal
    odpowiedzi: OdpowiedziAbolicji


@dataclass(frozen=True, slots=True)
class PytanieOpp:
    rok: int
    # None to właściciel jednoosobowej firmy, a przy spółce cywilnej numer wspólnika.
    wspolnik_id: str | None
    krs: str
    # None znaczy najwyższą dozwoloną kwotę.
    wskazana_kwota: Decimal | None
    podatek_nalezny: Decimal


@dataclass(frozen=True, slots=True)
class SprawdzAbolicje:
    # Formularz nie zagnieżdża odpowiedzi, więc polecenie jest płaskie. Usługa składa z niego PytanieAbolicji.
    rok: int
    wspolnik_id: str | None
    podatek_proporcjonalny: Decimal
    podatek_z_wylaczeniem: Decimal
    zrodlo_objete: bool
    kraj_wylaczony: bool | None
    praca_poza_ladem: bool


@dataclass(frozen=True, slots=True)
class WynikKwoty:
    # Kwota z reguły i zdanie, które pokazuje się pod nią.
    kwota: Decimal
    zdanie: str

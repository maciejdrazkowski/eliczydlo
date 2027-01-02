"""Dane utraty zwolnienia inwestycji: zapis i cofnięcie utraty, wpłaty na podatek po utracie i wynik."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_inwestycje import PodstawaZwolnienia
from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu


@dataclass(frozen=True, slots=True)
class ZapiszUtrate:
    inwestycja_id: int
    # None przy jednoosobowej firmie; przy spółce cywilnej wskazuje wspólnika.
    wspolnik_id: str | None
    dzien_utraty: date
    wplaty_kwartalne: bool
    # Tak, gdy jedna decyzja albo osobne księgi pozwalają ustalić podatek z dochodu, nie z pomocy.
    jedna_decyzja_albo_osobne_ksiegi: bool
    podatek_niezaplacony: Decimal


@dataclass(frozen=True, slots=True)
class CofnijUtrate:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanaUtrata:
    id: int
    do_zaplaty: Decimal
    termin: date
    zdanie: str


@dataclass(frozen=True, slots=True)
class WynikUtraty:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class DaneUtratyInwestycji:
    podstawa: PodstawaZwolnienia
    dzien_utraty: date
    wplaty_kwartalne: bool
    jedna_decyzja_albo_osobne_ksiegi: bool
    podatek_niezaplacony: Decimal
    # Pomoc dla całej firmy z decyzji, a nie dla udziału wspólnika.
    max_pomoc: Decimal
    # Udział wspólnika w dniu utraty; jednoosobowa firma ma 1/1.
    udzial_licznik: int
    udzial_mianownik: int


@dataclass(frozen=True, slots=True)
class PodgladUtraty:
    do_zaplaty: Decimal
    termin: date
    zdanie: str


@dataclass(frozen=True, slots=True)
class WpiszWplateUtraty:
    utrata_id: int
    data: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapisanaWplataUtraty:
    id: int
    tabela: TabelaWpisu
    zdanie: str


@dataclass(frozen=True, slots=True)
class PodatekPoUtracie:
    # Podatek z utraty grudniowej, który płaci się w zeznaniu za rok utraty.
    grudzien: Decimal
    # Niezapłacona część podatku z utrat w pozostałych miesiącach, która ma własny termin zaliczki.
    z_wlasnym_terminem: Decimal

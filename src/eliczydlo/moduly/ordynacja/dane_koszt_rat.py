"""Dane kosztu rat: plan rat, koszt do wniosku i bez decyzji, dzień bez odsetek i dzienny koszt odsetek."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_decyzja import NowaRata
from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class PlanRat:
    # Podatek albo zaległość bez odsetek, którą rozkłada się na raty.
    kwota: Decimal
    # Termin płatności po przesunięciu na dzień roboczy.
    termin: date
    # Dzień złożenia wniosku o raty.
    wniosek: date
    # Pierwsza rata ma być po terminie i po dniu wniosku.
    pierwsza_rata: date
    liczba_rat: int


@dataclass(frozen=True, slots=True)
class KosztRat:
    raty: tuple[NowaRata, ...]
    # Odsetki za dni od terminu do wniosku; wniosek przed terminem daje zero.
    odsetki_do_wniosku: Obliczenie
    # Suma opłat prolongacyjnych, każda liczona osobno od własnej raty.
    oplata: Decimal
    # Odsetki, gdyby nie było decyzji i wpłaty szły w dniach rat.
    bez_decyzji: Obliczenie


@dataclass(frozen=True, slots=True)
class DzienBezOdsetek:
    kwota: Decimal
    termin: date


@dataclass(frozen=True, slots=True)
class WynikDnia:
    dzien: date


@dataclass(frozen=True, slots=True)
class DaneDziennegoKosztu:
    kwota: Decimal
    dzien: date

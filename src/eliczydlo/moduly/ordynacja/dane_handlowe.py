"""Wspólne dane transakcji handlowych: rodzaj dłużnika, od którego zależy limit terminu zapłaty."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu, WplataDluznika
from eliczydlo.silnik.slad import Obliczenie


class RodzajDluznika(Enum):
    # Prywatna przychodnia albo prywatny szpital to zwykła firma, więc dostaje limit firmy.
    NIEPUBLICZNY = auto()
    PUBLICZNY = auto()
    # Publiczny podmiot leczniczy ma osobny limit, bo ustawa daje mu dłuższy termin niż pozostałym podmiotom publicznym.
    PUBLICZNY_LECZNICZY = auto()


@dataclass(frozen=True, slots=True)
class PoliczDlugHandlowy:
    """Polecenie: świadczenie z transakcji handlowej i wpłaty.

    `faktura_id` to tylko odsyłacz, `None` oznacza brak faktury.
    """

    faktura_id: int | None
    swiadczenie: Decimal
    wymagalne_od: date
    zaplacono: date
    dluznik: RodzajDluznika
    spelniono_swiadczenie: bool
    obie_strony_objete: bool
    upadlosc_lub_restrukturyzacja: bool
    wyzsza_stopa_umowna: bool
    # Wpłaty są nieobowiązkowe, więc mają wartość domyślną i stoją na końcu, po polach wymaganych.
    wplaty: tuple[WplataDluznika, ...] = ()


@dataclass(frozen=True, slots=True)
class DaneOdsetekHandlowych:
    """Wejścia reguły odsetek handlowych: odcinki długu po wpłatach i flagi z polecenia."""

    dluznik: RodzajDluznika
    odcinki: tuple[OdcinekDlugu, ...]
    spelniono_swiadczenie: bool
    obie_strony_objete: bool
    upadlosc_lub_restrukturyzacja: bool
    wyzsza_stopa_umowna: bool


@dataclass(frozen=True, slots=True)
class DaneRekompensaty:
    """Wejścia rekompensaty: świadczenie w złotych, dzień wymagalności i kurs euro z dnia kursu."""

    swiadczenie: Decimal
    wymagalne_od: date
    kurs_euro: Decimal


@dataclass(frozen=True, slots=True)
class DlugHandlowy:
    """Wynik polecenia: odsetki, rekompensata i dzień kursu euro, z którego przeliczono rekompensatę."""

    odsetki: Obliczenie
    rekompensata: Obliczenie
    dzien_kursu: date

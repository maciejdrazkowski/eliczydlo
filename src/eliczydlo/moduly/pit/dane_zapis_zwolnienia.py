"""Dane zapisu i odczytu zwolnienia z zaliczek: odpowiedzi roku, utrata prawa i stan po zapisie."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KOD_BRAK_ODPOWIEDZI = "pit.zwolnienie_brak_odpowiedzi"
KOD_UTRATA_BEZ_ZWOLNIENIA = "pit.utrata_bez_zwolnienia"
KOD_UTRATA_PRZED_ZWOLNIENIEM = "pit.utrata_przed_zwolnieniem"
KOD_ETATY_PRZED = "pit.zwolnienie_etaty_przed"

# Odmowy zapisu i odczytu zwolnienia z zaliczek, które dopisuje się do zbiorczego spisu reguł modułu.
KODY_ODMOW: tuple[str, ...] = (
    KOD_BRAK_ODPOWIEDZI,
    KOD_UTRATA_BEZ_ZWOLNIENIA,
    KOD_UTRATA_PRZED_ZWOLNIENIEM,
    KOD_ETATY_PRZED,
)


@dataclass(frozen=True, slots=True)
class EtatZaMiesiac:
    # Zatrudnienie w jednym miesiącu sprzed programu, przed zaokrągleniem do pełnych etatów.
    miesiac: Okres
    etaty: Decimal


@dataclass(frozen=True, slots=True)
class PokazZwolnienie:
    rok: int
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class ZapiszZwolnienie:
    rok: int
    wspolnik_id: str | None
    # Dzień złożenia oświadczenia; None zostawia zapisany dzień.
    oswiadczenie: date | None
    # None zostawia zapisaną odpowiedź, a brak odpowiedzi przy zgłoszonym zwolnieniu to odmowa.
    pierwszy_raz: bool | None
    maly_przedsiebiorca: bool | None
    # Wartość majątku rodziny w złotych; None zostawia zapisaną wartość.
    majatek_rodziny: Decimal | None
    # Przychód z czasu sprzed programu, bo tych ksiąg program nie ma.
    przychod_przed: Decimal | None
    # Zatrudnienie za każdy miesiąc sprzed programu; musi obejmować dokładnie te miesiące.
    etaty_przed: tuple[EtatZaMiesiac, ...] | None


@dataclass(frozen=True, slots=True)
class ZapiszUtrate:
    rok_zwolnienia: int
    dzien_utraty: date
    wspolnik_id: str | None
    likwidacja_lub_upadlosc: bool
    zaleglosc: bool
    # None zostawia zapisaną wartość; bez zapisanej wartości program bierze ją z ksiąg i umów.
    przychod_roku: Decimal | None
    etaty_najwyzsze: Decimal | None
    etaty: Decimal | None


@dataclass(frozen=True, slots=True)
class StanZwolnienia:
    rok: int
    zgloszone: bool
    obliczenie: Obliczenie | None
    utrata: Obliczenie | None

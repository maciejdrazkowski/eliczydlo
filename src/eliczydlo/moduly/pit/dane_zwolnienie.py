"""Dane zwolnienia z zaliczek dla rozpoczynających działalność, utraty tego prawa i doliczenia po zwolnieniu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class DaneZwolnieniaZZaliczek:
    # Rok, w którym zwolnienie miałoby działać.
    rok: int
    # Dzień rozpoczęcia działalności; od niego liczy się, który to rok zwolnienia.
    rozpoczecie: date
    # Bez działalności w roku rozpoczęcia i w trzech latach wstecz, także u małżonka przy wspólności majątkowej.
    pierwszy_raz: bool
    # Przychód za cały okres przed rokiem i liczba miesięcy tego okresu; średnia liczy się z nich.
    przychod: Decimal
    miesiace: int
    # Kurs euro z ostatniego dnia roku przed rokiem rozpoczęcia.
    kurs_przychodu: Decimal
    maly_przedsiebiorca: bool
    # Zatrudnienie w każdym miesiącu przed zaokrągleniem do pełnych etatów.
    etaty: tuple[Decimal, ...]
    # Wartość majątku w złotych i kurs euro z ostatniego dnia roku przed rokiem zwolnienia.
    majatek_rodziny: Decimal
    kurs_majatku: Decimal
    # Dzień złożenia oświadczenia; None, gdy go nie złożono.
    oswiadczenie: date | None


@dataclass(frozen=True, slots=True)
class DaneUtraty:
    # Dzień, w którym przestał obowiązywać jeden z warunków zwolnienia.
    dzien_utraty: date
    rok_zwolnienia: int
    # Terminy zeznań za rok zwolnienia i za pierwszy rok następny.
    termin_zeznania_roku: date
    termin_zeznania_nastepnego: date
    likwidacja_lub_upadlosc: bool
    # Przychód, miesiące i kurs znane dopiero po zamknięciu roku; None, gdy jeszcze ich nie ma.
    przychod: Decimal | None
    miesiace: int | None
    kurs: Decimal | None
    # Najwyższe zatrudnienie w poprzednim roku i bieżące zatrudnienie przed zaokrągleniem.
    etaty_najwyzsze: Decimal
    etaty: Decimal
    # Zaległość z podatków, ceł i składek, której nie uregulowano w 14 dni od doręczenia decyzji ostatecznej.
    zaleglosc: bool


@dataclass(frozen=True, slots=True)
class DaneDoliczenia:
    # Dochód z działalności za rok zwolnienia, do którego dolicza się 20 %.
    dochod_roku_zwolnienia: Decimal
    rok_zwolnienia: int
    # Rok, za który liczy się doliczenie.
    rok: int


class SkutekUtraty(StrEnum):
    ZALICZKI = "ZALICZKI"
    ZEZNANIE = "ZEZNANIE"
    KOREKTA = "KOREKTA"
    KOREKTY_LAT = "KOREKTY_LAT"
    BEZ_SKUTKU = "BEZ_SKUTKU"

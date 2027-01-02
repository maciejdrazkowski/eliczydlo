"""Dane metody kasowej PIT: wejście reguły, polecenia odczytu i zapisu oraz wynik usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.slad import Obliczenie


@dataclass(frozen=True, slots=True)
class DaneMetodyKasowej:
    # Przychód za poprzedni rok z działalności prowadzonej samodzielnie; `None`, gdy brak wpisu.
    przychod_poprzedni: Decimal | None
    # Dzień rozpoczęcia działalności, tylko gdy zaczęto ją w tym roku.
    rozpoczecie: date | None
    # Dzień złożenia oświadczenia na ten rok; `None`, gdy go nie złożono.
    data_oswiadczenia: date | None
    # Poprzedni rok miał wynik „stosuje”, więc wybór obowiązuje także w tym roku.
    wybor_z_lat: bool
    # Dzień złożenia rezygnacji; `None`, gdy nie zrezygnowano.
    data_rezygnacji: date | None


@dataclass(frozen=True, slots=True)
class OdczytMetodyKasowej:
    rok: int


@dataclass(frozen=True, slots=True)
class ZapiszMetodeKasowa:
    rok: int
    stosuje: bool
    data_pisma: date | None
    przychod_poprzedni: Decimal | None


@dataclass(frozen=True, slots=True)
class WynikMetodyKasowej:
    rok: int
    stosuje: bool
    # Rachunek, gdy wynik liczono; `None`, gdy odpowiedź zapisano bez liczenia albo odczytano z wpisu.
    obliczenie: Obliczenie | None


@dataclass(frozen=True, slots=True)
class DanePrzychoduKasowego:
    # Dzień zapłaty tej części faktury; `None`, gdy nie zapłacono. Częściową zapłatę wywołujący liczy osobno na każdą część.
    data_zaplaty: date | None
    # Dzień likwidacji podatnika; `None`, gdy jej nie było. Nie może być wcześniej niż wystawienie faktury.
    data_likwidacji: date | None
    # Nabywca musi być przedsiębiorcą, inaczej metoda kasowa nie obejmuje faktury.
    nabywca_przedsiebiorca: bool
    # Faktura wystawiona w terminie; poza terminem metoda kasowa nie obejmuje faktury.
    faktura_w_terminie: bool
    # Ułamek; `None` = nabywca nie jest powiązany.
    udzial_powiazanego: Decimal | None
    # Nabywca z kraju szkodliwej konkurencji wyłącza metodę kasową.
    kraj_szkodliwej_konkurencji: bool
    # Środek trwały wyłącza metodę kasową dla tej faktury.
    srodek_trwaly: bool


@dataclass(frozen=True, slots=True)
class DaneKosztuKasowego:
    # Dzień zapłaty tej części kosztu; `None`, gdy nie zapłacono.
    data_zaplaty: date | None
    # Sprzedawca musi być przedsiębiorcą, inaczej metoda kasowa nie obejmuje kosztu.
    sprzedawca_przedsiebiorca: bool
    # Amortyzacja nie podlega metodzie kasowej.
    amortyzacja: bool
    # Przed likwidacją albo zmianą formy; `None` = nie nastąpiły.
    koniec_ostatniego_okresu: date | None

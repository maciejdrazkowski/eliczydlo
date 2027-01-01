"""Dane aportu i udziałów po przekształceniu: przedmiot wkładu, wejścia reguł, polecenia operacji i wynik karty."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class PrzedmiotAportu(Enum):
    SRODEK_TRWALY = auto()
    INNY_SKLADNIK = auto()
    PRZEDSIEBIORSTWO = auto()
    WIERZYTELNOSC_ALBO_UDZIALY = auto()


@dataclass(frozen=True, slots=True)
class DaneAportu:
    przedmiot: PrzedmiotAportu
    # None znaczy, że umowa tej wartości nie podaje. Wtedy przychodem jest wartość rynkowa.
    wartosc_z_umowy: Decimal | None
    # Wartość na dzień przeniesienia własności przedmiotu wkładu.
    wartosc_rynkowa: Decimal
    # Wartość początkowa, wydatki niezaliczone do kosztów albo wartość z ksiąg podatkowych.
    podstawa_kosztu: Decimal
    # Odpisy dotyczą tylko środka trwałego, w innych przypadkach są zerem.
    odpisy: Decimal
    przejete_wartosci_z_ksiag: bool
    spolka_opodatkowana_w_ue: bool
    # None znaczy, że użytkownik nie odpowiedział na pytanie o uzasadnienie gospodarcze.
    uzasadnienie_ekonomiczne: bool | None


@dataclass(frozen=True, slots=True)
class DaneWyrownania:
    # Obie wartości na dzień zawarcia umowy spółki.
    wartosc_wkladu: Decimal
    wartosc_zbywcza: Decimal


@dataclass(frozen=True, slots=True)
class DaneZbycia:
    przychod: Decimal
    # Suma z wykazu majątku, czyli wartość, którą przyjęto dla celów podatkowych.
    wartosc_podatkowa_majatku: Decimal
    wartosc_z_objecia: Decimal
    udzialy_zbywane: int
    udzialy_razem: int


# Polecenia operacji mają pola wejścia reguły i dzień, na który liczy się wynik. Dzień nie wchodzi do reguły.
@dataclass(frozen=True, slots=True)
class AportDochodPolecenie(DaneAportu):
    # Dzień rejestracji spółki albo wpisu podwyższenia kapitału.
    dzien: date


@dataclass(frozen=True, slots=True)
class AportWyrownaniePolecenie(DaneWyrownania):
    # Dzień zawarcia umowy spółki.
    dzien: date


@dataclass(frozen=True, slots=True)
class ZbyciePolecenie(DaneZbycia):
    # Dzień przeniesienia na nabywcę własności udziałów.
    dzien: date


@dataclass(frozen=True, slots=True)
class WynikRozliczenia:
    # Ślad trzyma wszystkie kwoty, a zdanie jest krótkim wynikiem dla człowieka.
    obliczenie: Obliczenie
    zdanie: str

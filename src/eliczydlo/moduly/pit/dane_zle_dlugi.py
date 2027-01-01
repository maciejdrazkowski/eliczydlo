"""Dane złego długu w PIT: strona, warunki jednej pozycji i pozycja roku, z art. 26i ustawy o PIT."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class Strona(Enum):
    WIERZYCIEL = auto()
    DLUZNIK = auto()


@dataclass(frozen=True, slots=True)
class DaneWarunkow:
    strona: Strona
    # Przychód należny albo koszt całej faktury, bez udziału wspólnika.
    wartosc_w_ksiedze: Decimal
    # Cała faktura brutto.
    brutto: Decimal
    # Brutto nieuregulowane i niezbyte na dzień badania.
    nieuregulowane: Decimal
    # Udział wspólnika. Jednoosobowa działalność ma 1 i 1.
    udzial_licznik: int
    udzial_mianownik: int
    # Termin z faktury albo umowy. Przy naruszeniu ustawy o opóźnieniach to termin ustawowy (art. 26i ust. 15).
    termin_zaplaty: date
    data_faktury: date | None
    data_umowy: date | None
    # Dzień, na który liczy się dwa lata od faktury albo umowy (art. 26i ust. 10 pkt 2).
    dzien_badania: date
    transakcja_handlowa: bool | None
    powiazany: bool | None
    dluznik_w_postepowaniu: bool | None
    opodatkowane_w_polsce: bool | None
    # Wierzyciel zaliczył wierzytelność do kosztów albo rezerw, więc nie odlicza jej drugi raz (art. 26i ust. 13).
    w_kosztach_inaczej: bool
    metoda_kasowa: bool
    # Dzień ustalenia przychodu przy metodzie kasowej (art. 14c ust. 2 pkt 1 albo 2), gdy już jest znany.
    przychod_kasowy_ustalony: date | None


@dataclass(frozen=True, slots=True)
class DanePozycjiDlugu:
    warunki: DaneWarunkow
    dzien_zeznania: date
    # Rok likwidacji albo rok przed zmianą formy. Wtedy prawa powstałe później przechodzą do tego roku (art. 26i ust. 14).
    ostatni_rok_formy: bool


@dataclass(frozen=True, slots=True)
class PozycjaZaliczki:
    id: str
    strona: Strona
    kwota: Decimal
    termin_zaplaty: date
    uregulowano: date | None
    # Wynik reguły warunków dla tej pozycji, z którego zaliczka bierze kwotę.
    warunki: Obliczenie

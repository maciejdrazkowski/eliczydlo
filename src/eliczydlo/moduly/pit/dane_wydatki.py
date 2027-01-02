"""Dane wydatku: rodzaje wydatków z art. 23 ust. 1 PIT, wejście reguły `pit.wylaczenie_kosztu` i polecenie operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class RodzajWydatku(Enum):
    REPREZENTACJA = auto()
    GRZYWNA = auto()
    KARA_ZA_WADY_LUB_ZWLOKE = auto()
    # Kara umowna spoza wyliczenia w pkt 19, np. za odstąpienie od umowy.
    KARA_UMOWNA_INNA = auto()
    FINANSOWANIE_INWESTYCJI = auto()
    SKLADKI_OD_NAGROD_Z_ZYSKU = auto()
    PAPIERY_WARTOSCIOWE = auto()
    UBYTEK_AKCYZOWY = auto()
    # VAT nieodliczony liczy reguła KPiR dla każdej księgi, więc nie ma go w tym wyliczeniu.


@dataclass(frozen=True, slots=True)
class DaneWydatku:
    rodzaj: RodzajWydatku
    # Złote z dokumentu, bez przeliczenia na inną walutę.
    kwota: Decimal
    # Tylko przy finansowaniu inwestycji, na dzień naliczenia. None to brak odpowiedzi, a nie „nie”.
    inwestycja_trwa: bool | None
    # Tylko przy ubytku akcyzowym. None to brak odpowiedzi, a nie „nie”.
    ubytek_zwolniony_z_akcyzy: bool | None


@dataclass(frozen=True, slots=True)
class PytanieWydatku:
    # Dzień poniesienia wydatku wybiera wersję przepisu, więc go nie można pominąć.
    dzien: date
    wydatek: DaneWydatku


@dataclass(frozen=True, slots=True)
class SprawdzWydatek:
    dzien: date
    rodzaj: RodzajWydatku
    kwota: Decimal
    inwestycja_trwa: bool | None
    ubytek_zwolniony_z_akcyzy: bool | None


@dataclass(frozen=True, slots=True)
class WynikWydatku:
    zdanie: str
    koszt: Decimal


class Nabycie(Enum):
    PAKIET = auto()
    POJEDYNCZA = auto()


@dataclass(frozen=True, slots=True)
class DaneNabytejWierzytelnosci:
    nabycie: Nabycie
    # Wierzytelności w jednej transakcji. Przy pojedynczej wierzytelności pole nie wpływa na wynik.
    liczba: int
    # Cena pakietu albo jednej wierzytelności, w złotych z dokumentu.
    cena: Decimal
    # Spłaty i zbycie w okresie bez opłat, odsetek i kar, bo one nie są przychodem z wierzytelności.
    przychod_okresu: Decimal
    # Naliczone po dniu nabycia, więc ustawa wyłącza je z przychodu i liczy osobno.
    oplaty_i_odsetki: Decimal
    # Koszt z poprzednich okresów. Program nie prowadzi rejestru pakietów, więc podaje go użytkownik.
    potracone_wczesniej: Decimal


@dataclass(frozen=True, slots=True)
class PytanieWierzytelnosci:
    okres: Okres
    wierzytelnosc: DaneNabytejWierzytelnosci


@dataclass(frozen=True, slots=True)
class SprawdzWierzytelnosc:
    okres_od: date
    okres_do: date
    nabycie: Nabycie
    liczba: int
    cena: Decimal
    przychod_okresu: Decimal
    oplaty_i_odsetki: Decimal
    potracone_wczesniej: Decimal


@dataclass(frozen=True, slots=True)
class WynikWierzytelnosci:
    zdanie: str
    koszt: Decimal
    dochod: Decimal
    poza_rozliczeniem: Decimal

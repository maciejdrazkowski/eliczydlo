"""Dane zwolnienia nowych podatników ryczałtu (art. 21 ust. 6 do 13 ustawy o ryczałcie) i ich usługi.

Reguła dostaje kursy i odpowiedzi gotowe, a usługa składa je z ewidencji, kursów NBP i zapisanego oświadczenia.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DaneNowych:
    rok: Okres
    sposob: SposobWplat
    # Dzień rozpoczęcia działalności. Od niego liczy się pełne miesiące i średnia.
    rozpoczecie: date
    # Ustęp 7: podatnik i małżonek nie prowadzili działalności przez 3 lata. `None` oznacza brak odpowiedzi.
    pierwszy_raz: bool | None
    # Ustęp 8 pkt 2: mały przedsiębiorca. `None` oznacza brak odpowiedzi.
    maly_przedsiebiorca: bool | None
    # Przychód z działalności od rozpoczęcia do końca roku poprzedzającego `rok`, w złotych.
    przychod: Decimal
    # Kurs euro NBP z 31 grudnia roku przed rokiem rozpoczęcia. `None` oznacza brak kursu.
    kurs_przychodu: Decimal | None
    # Przeciętne zatrudnienie w kolejnych miesiącach, w etatach przed obcięciem.
    etaty: tuple[Decimal, ...]
    # Wartość rzeczy udostępnionych nieodpłatnie w złotych. Zero oznacza, że ich nie ma.
    majatek: Decimal
    # Kurs euro NBP z 31 grudnia roku poprzedzającego `rok`. `None` oznacza brak kursu.
    kurs_majatku: Decimal | None
    # Dzień złożenia oświadczenia. `None` oznacza, że go nie złożono.
    dzien_oswiadczenia: date | None


@dataclass(frozen=True, slots=True)
class DaneSplaty:
    rok: Okres
    # Rok korzystania ze zwolnienia, z którego liczy się pięć lat spłaty.
    rok_zwolnienia: int
    # Należny ryczałt z zatwierdzonego roku zwolnienia, bez najmu prywatnego.
    nalezny: Decimal
    # Odpowiedź podatnika o zdarzeniach z ust. 11. `True` oznacza utratę prawa do zwolnienia.
    utrata: bool


@dataclass(frozen=True, slots=True)
class OdpowiedziNowych:
    # Zapisywany jako JSON w oświadczeniu, więc pola idą w kolejności zapisu.
    pierwszy_raz: bool
    maly_przedsiebiorca: bool
    etaty: tuple[Decimal, ...]
    utrata: bool


@dataclass(frozen=True, slots=True)
class PokazNowych:
    rok: int
    # `None` dla właściciela JDG, w spółce cywilnej wymagany.
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class ZapiszNowych:
    rok: int
    # `None` dla właściciela JDG, w spółce cywilnej wymagany.
    wspolnik_id: str | None
    # Odpowiedzi na pytania o warunki zwolnienia. `None` zatrzymuje zapis, bo oświadczenie musi mieć odpowiedź.
    pierwszy_raz: bool | None
    maly_przedsiebiorca: bool | None
    etaty: tuple[Decimal, ...]
    majatek: Decimal
    dzien_oswiadczenia: date | None
    utrata: bool


@dataclass(frozen=True, slots=True)
class WynikNowych:
    prawo: bool
    zdanie: str


@dataclass(frozen=True, slots=True)
class WynikZapisuNowych:
    zdanie: str

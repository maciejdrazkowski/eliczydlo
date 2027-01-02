"""Dane podatków szczególnych CIT: przerzucone dochody, zaliczka spółki nieruchomościowej i wydatek poza celem.

Kwoty w złotych w `Decimal`, bez zaokrągleń. Zaokrąglenie robi reguła, a zapis w bazie idzie w groszach.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


# Podmiot liczy zaliczkę z art. 26aa CIT, osoba fizyczna z art. 41 ust. 4f do 4h PIT.
class RodzajZbywcy(Enum):
    PODMIOT = "podmiot"
    OSOBA_FIZYCZNA = "osoba_fizyczna"


@dataclass(frozen=True, slots=True)
class OdbiorcaKosztow:
    nazwa: str
    koszty: Decimal
    stawka_zagraniczna: Decimal
    zwolniony: bool
    # `None` znaczy, że udziału nie podano. Reguła żąda go tylko dla roku, w którym warunek jeszcze obowiązuje.
    udzial_przychodow_od_podatnika: Decimal | None
    udzial_przekazany: Decimal
    dzialalnosc_w_ue: bool
    raj_lub_bez_wymiany: bool


@dataclass(frozen=True, slots=True)
class DanePrzerzuconych:
    odbiorcy: tuple[OdbiorcaKosztow, ...]
    koszty_podatkowe_ogolem: Decimal
    podatek_u_zrodla: Decimal
    # Dzień rozpoczęcia roku podatkowego. Od niego zależy, czy warunek udziału przychodów jeszcze obowiązuje.
    rok_od: date


@dataclass(frozen=True, slots=True)
class DodajKosztPowiazany:
    rok: Okres
    odbiorca: OdbiorcaKosztow
    podatek_u_zrodla: Decimal


@dataclass(frozen=True, slots=True)
class CofnijKosztPowiazany:
    koszt_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZbycieUdzialow:
    dzien: date
    udzial: Decimal
    dochod: Decimal | None
    wartosc_rynkowa: Decimal | None


# Transakcje jednego zbywcy rosnąco po dniu. Ostatnia jest oceniana.
@dataclass(frozen=True, slots=True)
class DaneZbyciaUdzialow:
    rodzaj_zbywcy: RodzajZbywcy
    zbywca_zagraniczny: bool
    transakcje: tuple[ZbycieUdzialow, ...]


@dataclass(frozen=True, slots=True)
class DodajZbycieUdzialow:
    zbywca: str
    rodzaj_zbywcy: RodzajZbywcy
    zbywca_zagraniczny: bool
    transakcja: ZbycieUdzialow


@dataclass(frozen=True, slots=True)
class CofnijZbycieUdzialow:
    zbycie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszWydatekPozaCelem:
    opis: str
    podatek: Decimal
    dzien_wydatku: date


@dataclass(frozen=True, slots=True)
class ZapiszStatusNieruchomosciowy:
    rok: Okres
    spolka_nieruchomosciowa: bool


@dataclass(frozen=True, slots=True)
class OdnotujInformacjeNieruchomosciowa:
    rok: int
    dzien: date
    numer: str | None


@dataclass(frozen=True, slots=True)
class PokazPrzerzucone:
    dzien: date
    koszty_podatkowe_ogolem: Decimal


@dataclass(frozen=True, slots=True)
class KosztPowiazany:
    id: int
    rok: Okres
    odbiorca: OdbiorcaKosztow
    podatek_u_zrodla: Decimal


@dataclass(frozen=True, slots=True)
class ZbycieZapisane:
    id: int
    zbywca: str
    rodzaj_zbywcy: RodzajZbywcy
    zbywca_zagraniczny: bool
    transakcja: ZbycieUdzialow


@dataclass(frozen=True, slots=True)
class WynikPodatkuSzczegolnego:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class ZdaniePodatku:
    zdanie: str


@dataclass(frozen=True, slots=True)
class PokazZbycia:
    """Bez pól: lista pokazuje wszystkie czynne transakcje firmy."""

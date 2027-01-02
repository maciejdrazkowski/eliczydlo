"""Dane zagranicznych jednostek kontrolowanych CIT: państwo, udziały, przychody i podatek jednostki, polecenia i wyniki usługi.

Kwoty są w złotych, ułamki w zakresie 0 do 1. Przeliczenie walut leży poza tym modułem.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


class PanstwoCfc(Enum):
    # Państwo o szkodliwej konkurencji podatkowej, art. 24a ust. 3 pkt 1
    SZKODLIWE = "szkodliwe"
    # Państwo bez wymiany informacji podatkowych, art. 24a ust. 3 pkt 2
    BEZ_WYMIANY_INFORMACJI = "bez_wymiany_informacji"
    POZOSTALE = "pozostale"


@dataclass(frozen=True, slots=True)
class DaneStatusuCfc:
    panstwo: PanstwoCfc
    # Największy z udziałów w kapitale, głosach i zysku
    udzial: Decimal
    kontrola_faktyczna: bool
    przychody: Decimal
    przychody_pasywne: Decimal
    podatek_zaplacony: Decimal
    podatek_polski_hipotetyczny: Decimal
    aktywa: Decimal
    aktywa_pasywne: Decimal
    # Aktywa pasywne bez udziałów w spółkach spoza Polski, które nie mają tu siedziby ani zarządu
    aktywa_do_proporcji: Decimal
    dochod: Decimal
    koszty_zatrudnienia: Decimal
    umorzenie: Decimal
    przychody_od_niepowiazanych_w_panstwie: Decimal
    istotna_dzialalnosc_ue: bool


@dataclass(frozen=True, slots=True)
class KwotyPodatkuCfc:
    # Prawo do uczestnictwa w zysku, nie udział w kapitale
    udzial_w_zysku: Decimal
    dni_kontroli: int
    dni_roku: int
    liczba_podatnikow: int
    udzial_wykazany: bool
    udzial_dowiedziony: Decimal | None
    dywidenda: Decimal
    dochod_ze_zbycia: Decimal
    podatek_zagraniczny: Decimal
    podatek_jednostki_zaleznej: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszCfc:
    nazwa: str
    kraj: str
    # Rok podatkowy jednostki zagranicznej, na dzień jego końca liczy się status
    rok: Okres
    status: DaneStatusuCfc
    podatek: KwotyPodatkuCfc


@dataclass(frozen=True, slots=True)
class JednostkaCfc:
    id: int
    nazwa: str
    kraj: str
    rok: Okres
    status: DaneStatusuCfc
    podatek: KwotyPodatkuCfc


@dataclass(frozen=True, slots=True)
class StatusCfc:
    jest_cfc: bool
    # Punkt art. 24a ust. 3, który przesądza, albo „ust. 16”, gdy działalność w UE wyłącza przepisy
    punkt: str | None
    # Rejestr zagranicznych jednostek, art. 24a ust. 13
    rejestr_wymagany: bool


@dataclass(frozen=True, slots=True)
class ZapisanyCfc:
    id: int
    nazwa: str
    status: StatusCfc


@dataclass(frozen=True, slots=True)
class CofnijCfc:
    cfc_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnietyCfc:
    id: int
    nazwa: str


@dataclass(frozen=True, slots=True)
class PokazCfc:
    dzien: date


@dataclass(frozen=True, slots=True)
class WierszCfc:
    id: int
    nazwa: str
    kraj: str
    rok: str
    wynik: str


@dataclass(frozen=True, slots=True)
class ListaCfc:
    wiersze: tuple[WierszCfc, ...]


@dataclass(frozen=True, slots=True)
class DaneTerminuRejestrowCfc:
    otrzymano: date


# Polecenie z formularza jest płaskie, bo formularz nie przenosi zagnieżdżonych dataklas. Usługa dostaje ZapiszCfc.
@dataclass(frozen=True, slots=True)
class DodajCfc:
    nazwa: str
    kraj: str
    rok_od: date
    rok_do: date
    panstwo: PanstwoCfc
    udzial: Decimal
    kontrola_faktyczna: bool
    przychody: Decimal
    przychody_pasywne: Decimal
    podatek_zaplacony: Decimal
    podatek_polski_hipotetyczny: Decimal
    aktywa: Decimal
    aktywa_pasywne: Decimal
    aktywa_do_proporcji: Decimal
    dochod: Decimal
    koszty_zatrudnienia: Decimal
    umorzenie: Decimal
    przychody_od_niepowiazanych_w_panstwie: Decimal
    istotna_dzialalnosc_ue: bool
    udzial_w_zysku: Decimal
    dni_kontroli: int
    dni_roku: int
    liczba_podatnikow: int
    udzial_wykazany: bool
    udzial_dowiedziony: Decimal | None
    dywidenda: Decimal
    dochod_ze_zbycia: Decimal
    podatek_zagraniczny: Decimal
    podatek_jednostki_zaleznej: Decimal

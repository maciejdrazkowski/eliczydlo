"""Typy listy płac: składniki pozycji, dane dodania listy, ewidencji i odczyt pozycji zatwierdzonej."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.place.dane import RodzajPodatku
from eliczydlo.moduly.place.dane_kadry import PunktArt21
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.silnik.okres import Okres


class Skladnik(Enum):
    BRUTTO = auto()
    ZMIENNE = auto()
    EKWIWALENT = auto()
    NATURA = auto()
    PRZYCHOD_AUTORSKI = auto()
    PPK_PRZYCHOD = auto()
    WYNAGRODZENIE_CHOROBOWE = auto()
    ZASILKI = auto()
    PODSTAWA_SKLADEK = auto()
    PODSTAWA_ER = auto()
    PODSTAWA_CHOROBOWA = auto()
    PODSTAWA_WYPADKOWA = auto()
    PODSTAWA_ZDROWOTNA = auto()
    PODSTAWA_DO_PROGU = auto()
    PODSTAWA_INNEGO_TYTULU = auto()
    PODSTAWA_ER_INNI = auto()
    PODSTAWA_FP_INNI = auto()
    WYNAGRODZENIE_UCZNIA = auto()
    EMERYTALNA_UBEZPIECZONY = auto()
    RENTOWA_UBEZPIECZONY = auto()
    CHOROBOWA = auto()
    ZDROWOTNA = auto()
    EMERYTALNA_PLATNIK = auto()
    RENTOWA_PLATNIK = auto()
    WYPADKOWA = auto()
    FP_FS = auto()
    FGSP = auto()
    FEP = auto()
    KUP = auto()
    KUP_AUTORSKI = auto()
    SKLADKI_OPODATKOWANE = auto()
    SKLADKI_ZWOLNIONE = auto()
    ZWOLNIONE_WYNAGRODZENIE = auto()
    ZWOLNIONY_ZASILEK = auto()
    DOCHOD = auto()
    DOCHOD_BEZ_ZWOLNIENIA = auto()
    POMNIEJSZENIE = auto()
    PODATEK = auto()
    PPK_UCZESTNIK = auto()
    PPK_PRACODAWCA = auto()
    NETTO = auto()
    NALEZNOSC_OD_OSOBY = auto()
    KOSZT_PRACODAWCY = auto()


@dataclass(frozen=True, slots=True)
class PozycjaZatwierdzona:
    lista_id: int
    pozycja_id: int
    osoba_id: int
    umowa_id: int
    rodzaj_umowy: RodzajUmowy | None
    miesiac_naleznosci: Okres
    data_wyplaty: date
    data_przekazania_ppk: date | None
    kod_tytulu: str | None
    kod_prawa: str | None
    kod_niepelnosprawnosci: str | None
    wymiar_licznik: int | None
    wymiar_mianownik: int | None
    kraj_rezydencji: str | None
    rodzaj_podatku: RodzajPodatku | None
    punkt_zwolnienia: PunktArt21 | None
    przekroczono_limit: bool | None
    zwolniona_fp: bool | None
    brutto: Decimal
    wynagrodzenie_razem: Decimal
    zmienne: Decimal | None
    ekwiwalent: Decimal | None
    wynagrodzenie_chorobowe: Decimal | None
    natura: Decimal | None
    przychod_autorski: Decimal | None
    ppk_przychod: Decimal | None
    zasilki: Decimal | None
    podstawa_skladek: Decimal | None
    podstawa_er: Decimal | None
    podstawa_chorobowa: Decimal | None
    podstawa_wypadkowa: Decimal | None
    podstawa_zdrowotna: Decimal | None
    podstawa_do_progu: Decimal | None
    emerytalna_ubezpieczony: Decimal | None
    rentowa_ubezpieczony: Decimal | None
    chorobowa_ubezpieczony: Decimal | None
    skladki_ubezpieczonego: Decimal | None
    zdrowotna: Decimal | None
    emerytalna_platnik: Decimal | None
    rentowa_platnik: Decimal | None
    wypadkowa: Decimal | None
    fp_fs: Decimal | None
    fgsp: Decimal | None
    fep: Decimal | None
    kup: Decimal | None
    kup_autorski: Decimal | None
    skladki_opodatkowane: Decimal | None
    skladki_zwolnione: Decimal | None
    zwolnione_wynagrodzenie: Decimal | None
    zwolniony_zasilek: Decimal | None
    dochod: Decimal | None
    dochod_bez_zwolnienia: Decimal | None
    pomniejszenie: Decimal | None
    podatek: Decimal | None
    ppk_uczestnik: Decimal | None
    ppk_pracodawca: Decimal | None
    netto: Decimal | None
    naleznosc_od_osoby: Decimal | None
    koszt_pracodawcy: Decimal | None


@dataclass(frozen=True, slots=True)
class DodajListe:
    miesiac_naleznosci: Okres
    data_wyplaty: date
    numer: str | None
    nieobecnosci: bool
    dodatkowa: bool = False


@dataclass(frozen=True, slots=True)
class WynikListy:
    id: int
    opis: str


@dataclass(frozen=True, slots=True)
class ZapiszEwidencje:
    lista_id: int
    umowa_id: int
    godziny_przepracowane: Decimal
    godziny_wymiaru: Decimal
    dni_przepracowane: int | None = None
    dni_wymiaru: int | None = None

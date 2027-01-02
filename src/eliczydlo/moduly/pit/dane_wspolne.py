"""Dane wspólnego rozliczenia: małżonkowie, samotny rodzic i dzieci, wejścia reguł z art. 6 ustawy o PIT."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class Sposob(Enum):
    MALZONKOWIE = auto()
    PO_SMIERCI_MALZONKA = auto()
    SAMOTNY_RODZIC = auto()


class RodzajDziecka(Enum):
    MALOLETNIE = auto()
    # Dziecko z zasiłkiem albo rentą spełnia warunki bez względu na wiek i dochód.
    ZASILEK_LUB_RENTA = auto()
    # Uczące się spełnia warunki tylko do 25. urodzin i przy dochodzie w limicie.
    UCZACE_SIE = auto()


@dataclass(frozen=True, slots=True)
class Dziecko:
    rodzaj: RodzajDziecka
    urodzone: date
    # Dochód z art. 27, 30b oraz przychodów z art. 21 ust. 1 pkt 148 i 152, bez renty rodzinnej.
    dochody: Decimal


@dataclass(frozen=True, slots=True)
class Nierezydent:
    przychody_w_polsce: Decimal
    przychody_calkowite: Decimal
    certyfikat: bool
    wymiana_informacji: bool
    # Wspólne rozliczenie (art. 6 ust. 3a i 4g) wymaga zamieszkania w UE, EOG albo Szwajcarii.
    ue_eog_szwajcaria: bool


@dataclass(frozen=True, slots=True)
class DanePrawa:
    sposob: Sposob
    rok: int
    slub: date | None
    # Od ślubu albo od 1 stycznia do końca roku. Po śmierci małżonka: małżeństwo istniało w roku.
    wspolnosc: bool
    zgon: date | None
    # Dzień złożenia zeznania. Od niego zależy, czy zgon nastąpił przed zeznaniem.
    zeznanie: date | None
    stan_samotny: bool
    wychowuje_z_drugim_rodzicem: bool
    dzieci: tuple[Dziecko, ...]
    # Ktokolwiek stosuje art. 30c albo ustawę o ryczałcie w roku, poza najmem z art. 6 ust. 1a.
    liniowy_lub_ryczalt: bool
    # Podatek tonażowy albo przemysł okrętowy. Wyłączenie działa tak samo jak liniowy.
    tonazowy_lub_okretowy: bool
    nierezydent: Nierezydent | None


@dataclass(frozen=True, slots=True)
class DaneWspolne:
    sposob: Sposob
    dochod: Decimal
    odliczenia: Decimal
    # Przy samotnym rodzicu dane drugiego małżonka są zerem, bo drugiego rodzica w rozliczeniu nie ma.
    dochod_malzonka: Decimal
    odliczenia_malzonka: Decimal


@dataclass(frozen=True, slots=True)
class DaneDzieci:
    # Dochód dziecka bez pracy, rent, stypendiów i rzeczy do swobodnego użytku.
    dochod_dzieci: Decimal
    prawo_pobierania_pozytkow: bool
    rozliczenie_wspolne: bool
    separacja: bool
    # Jedyny rodzic w rozliczeniu dolicza dochód dziecka w całości (art. 7 ust. 1), bo drugiego rodzica nie ma.
    jedyny_rodzic: bool
    # Rodzice będący małżonkami, rozliczani osobno, dzielą dochód dziecka po połowie (art. 7 ust. 2).
    rodzice_sa_malzonkami: bool

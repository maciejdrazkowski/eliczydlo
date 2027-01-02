"""Dane niewypłacalności i odpowiedzialności zarządu: wejścia reguł, polecenia operacji i zakończenia ostrzeżenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class KoniecOstrzezenia(Enum):
    # Ostrzeżenie kończy się złożeniem wniosku albo ustaniem obowiązku, a każdy koniec zapisuje się w innej tabeli.
    WNIOSEK_ZLOZONY = "wniosek_zlozony"
    STAN_USTAL = "stan_ustal"


class RodzajDlugu(Enum):
    CYWILNY = "cywilny"
    PODATKOWY = "podatkowy"


@dataclass(frozen=True, slots=True)
class DaneNiewyplacalnosci:
    # Przewaga od dnia podaje się bez zobowiązań przyszłych i pożyczek od wspólników, bo przepis ich nie liczy do długów.
    najstarszy_termin: date | None
    utrata_zdolnosci: date | None
    dlugi: Decimal | None
    majatek: Decimal | None
    przewaga_od: date | None


@dataclass(frozen=True, slots=True)
class SprawdzNiewyplacalnosc:
    dzien: date
    najstarszy_termin: date | None
    utrata_zdolnosci: date | None
    dlugi: Decimal | None
    majatek: Decimal | None
    przewaga_od: date | None


@dataclass(frozen=True, slots=True)
class ZamknijOstrzezenie:
    obliczenie_id: int
    sposob: KoniecOstrzezenia
    dzien: date


@dataclass(frozen=True, slots=True)
class DaneOdpowiedzialnosci:
    rodzaj: RodzajDlugu
    kwota: Decimal
    egzekucja_bezskuteczna: bool
    w_kadencji: bool
    wniosek_albo_restrukturyzacja_w_czasie: bool
    bez_winy: bool
    bez_szkody: bool
    wskazano_mienie: bool
    egzekucja_przez_zarzad: bool
    # Zwolnienie z długu, którego nie ma, dotyczy tylko byłego członka, a proces musiał ruszyć po jego odejściu.
    byly_czlonek: bool
    postepowanie_po_odejsciu: bool
    dlug_nie_istnieje: bool


@dataclass(frozen=True, slots=True)
class SprawdzOdpowiedzialnosc:
    dzien: date
    rodzaj: RodzajDlugu
    kwota: Decimal
    egzekucja_bezskuteczna: bool
    w_kadencji: bool
    wniosek_albo_restrukturyzacja_w_czasie: bool
    bez_winy: bool
    bez_szkody: bool
    wskazano_mienie: bool
    egzekucja_przez_zarzad: bool
    byly_czlonek: bool
    postepowanie_po_odejsciu: bool
    dlug_nie_istnieje: bool


@dataclass(frozen=True, slots=True)
class DaneDecyzji:
    """Bez pól: koniec terminu na decyzję liczy się tylko od dnia płatności, który podaje reguła."""


@dataclass(frozen=True, slots=True)
class SprawdzTerminDecyzji:
    termin_platnosci: date

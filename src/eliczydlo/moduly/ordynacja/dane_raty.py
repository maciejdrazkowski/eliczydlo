"""Wpłaty na raty i stan raty: wejścia usług, wpisy wpłat, wyniki i stan. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescWplatyDra
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug


class StanRaty(Enum):
    ZAPLACONA = "ZAPLACONA"
    CZEKA = "CZEKA"
    PO_TERMINIE = "PO_TERMINIE"


@dataclass(frozen=True, slots=True)
class ZaplacRate:
    rata_id: int
    data: date
    kwota: Decimal
    # Wpłata jest już w rejestrze wpłat, a użytkownik potwierdził, że to druga taka wpłata.
    mimo_wplaty: bool
    # Tylko rata ZUS_DRA: podział wpłaty na składki z konta płatnika w ZUS.
    skladki: tuple[CzescWplatyDra, ...] = ()


@dataclass(frozen=True, slots=True)
class CofnijWplateRaty:
    wplata_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PoprawWplateRaty:
    wplata_id: int
    data: date
    kwota: Decimal
    powod: str
    # Tylko rata ZUS_DRA: podział poprawionej wpłaty na składki.
    skladki: tuple[CzescWplatyDra, ...] = ()


@dataclass(frozen=True, slots=True)
class WplataRaty:
    """Wpłata na ratę. Z `baza_raty.wplaty_czynne` kwota jest dodatnia; z surowego odczytu `baza_decyzja.wplaty_raty` wiersz storna ma kwotę ujemną."""

    id: int
    rata_id: int
    data: date
    kwota: Decimal
    # Uwaga przy zapisie z podziałem na składki, gdy jej suma różni się od części należności. Z odczytu zawsze `None`.
    uwaga: str | None = None


@dataclass(frozen=True, slots=True)
class OdsetkiRaty:
    nr: int
    w_tym_odsetki: Decimal


@dataclass(frozen=True, slots=True)
class UzupelnijDecyzje:
    decyzja_id: int
    # Brakujące pola; pole, które jest już wpisane, zostaje bez zmian.
    termin_pierwotny: date | None
    odsetki_rat: tuple[OdsetkiRaty, ...]


@dataclass(frozen=True, slots=True)
class KwotyRaty:
    # Kwoty raty, których nie liczy się z wpłat: składka z odczytu `zus` albo podatek po terminie z długu raty
    # (`usluga_raty_stan`). Nazwa obejmuje podatek i składkę.
    pozostalo: Decimal
    naleznosc_pozostala: Decimal


@dataclass(frozen=True, slots=True)
class DaneRaty:
    kwota: Decimal
    w_tym_odsetki: Decimal
    rodzaj: RodzajUlgi
    termin: date
    # `None`: decyzja przeniesiona i nieuzupełniona.
    termin_pierwotny: date | None
    # Czynne wpłaty raty, storna zsumowane z zapisem.
    wplaty: tuple[WplataNaDlug, ...]
    # Tylko składka: termin pierwszej raty niezapłaconej w całości w terminie; liczy usługa.
    zerwano: date | None
    na: date
    # Kwoty raty poza wpłatami: składka z `zus`, podatek po terminie z długu; `None` gdy nie dotyczy.
    kwoty: KwotyRaty | None = None


@dataclass(frozen=True, slots=True)
class UmowaRatZus:
    wniosek: date | None
    zerwana: bool


@dataclass(frozen=True, slots=True)
class PokazStanRaty:
    rata_id: int
    na: date

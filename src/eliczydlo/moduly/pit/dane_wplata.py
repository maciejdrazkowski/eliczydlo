"""Dane zaliczek PIT za okres: wpłaty do terminu i razem, tryb zaliczek i dane kwartalne roku."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class TrybZaliczek(Enum):
    MIESIECZNE = auto()
    KWARTALNE = auto()
    UPROSZCZONE = auto()


@dataclass(frozen=True, slots=True)
class DaneWplaty:
    tryb: TrybZaliczek
    # Należna zaliczka za okres, z wyniku zaliczki na skali albo liniowym albo z zaliczki uproszczonej.
    # Brak wartości jest tylko poza zaliczkami uproszczonymi.
    zaliczka: Decimal | None
    # Podatek od początku roku do końca okresu. Brak wartości jest tylko przy zaliczkach uproszczonych.
    podatek_od_poczatku_roku: Decimal | None
    wymagane_wczesniej: Decimal
    wplacone_do_terminu: Decimal
    wplacone_razem: Decimal
    bez_zaliczki: bool


@dataclass(frozen=True, slots=True)
class DaneKwartalnych:
    rok: int
    rozpoczecie: date
    # Brak odpowiedzi nie jest „nie”, więc reguła go odrzuca, gdy jest potrzebny.
    wczesniejsza_dzialalnosc: bool | None
    sprzedaz_brutto_poprzedni_rok: Decimal | None
    kurs_euro: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszDaneKwartalnych:
    rok: int
    wspolnik_id: str | None
    # Brak wartości zostawia zapisaną odpowiedź, a nie kasuje ją.
    wczesniejsza_dzialalnosc: bool | None
    sprzedaz_brutto: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneKwartalnychZapisane:
    rok: int
    wczesniejsza_dzialalnosc: bool | None
    sprzedaz_brutto: Decimal | None
    kurs_euro: Decimal | None
    dzien_kursu: date

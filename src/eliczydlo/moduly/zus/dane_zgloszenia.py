"""Dane zgłoszeń do ZUS: zgłoszenie płatnika, odnotowanie złożenia i plik zgłoszenia osoby."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.place.dane_kedu_zgloszenia import PrzyczynaWyrejestrowania
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia
from eliczydlo.moduly.zus.dane_terminy import DrogaZgloszenia, Platnik


class RodzajDokumentu(Enum):
    # Wartości są zapisem w kolumnie `okres_wspolnika_zgloszenie.rodzaj` i w `zlozenie.rodzaj`.
    ZUA = "ZUA"
    ZZA = "ZZA"
    ZWUA = "ZWUA"


class ZdarzeniePlatnika(Enum):
    NOWY_PLATNIK = auto()
    ZMIANA_DANYCH_PLATNIKA = auto()


@dataclass(frozen=True, slots=True)
class DaneZgloszeniaPlatnika:
    zdarzenie: ZdarzeniePlatnika
    dzien: date
    platnik: Platnik


@dataclass(frozen=True, slots=True)
class OdnotujZgloszenie:
    osoba_id: int
    rodzaj: RodzajDokumentu
    zdarzenie: date
    zlozono: date
    kanal: KanalZlozenia
    # Wiersz tabeli okresu wspólnika. Zgłoszenie właściciela i współpracującego go nie ma.
    okres_wspolnika_id: int | None


@dataclass(frozen=True, slots=True)
class PlikZgloszenia:
    osoba_id: int
    rodzaj: RodzajDokumentu
    zdarzenie: date
    przyczyna: PrzyczynaWyrejestrowania | None


@dataclass(frozen=True, slots=True)
class WynikZgloszeniaPlatnika:
    termin: date
    dokument: str
    droga: DrogaZgloszenia

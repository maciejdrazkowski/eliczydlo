"""Dane końca działalności: polecenia zakończenia, przywrócenia i sprzedaży po likwidacji, lista czynności."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class PowodKonca(Enum):
    ZAPRZESTANIE = "zaprzestanie"
    ROZWIAZANIE_SPOLKI_CYWILNEJ = "rozwiazanie_spolki_cywilnej"
    WYKRESLENIE_Z_KRS = "wykreslenie_z_krs"
    # Przekształcenie JDG zapisuje własna usługa przekształcenia, więc zwykłe zakończenie tego powodu nie przyjmuje.
    PRZEKSZTALCENIE = "przeksztalcenie"


class CzynnoscKoncowa(Enum):
    WNIOSEK_CEIDG = "wniosek_ceidg"
    SPIS_KPIR = "spis_kpir"
    WYKAZ_MAJATKU = "wykaz_majatku"
    VAT = "vat"
    ZUS = "zus"
    OSTATNIE_ROZLICZENIA = "ostatnie_rozliczenia"
    MIEJSCE_KSIAG = "miejsce_ksiag"


@dataclass(frozen=True, slots=True)
class Zakoncz:
    """Ostatni dzień działalności i powód zgodny z formą firmy."""

    dzien: date
    powod: PowodKonca


@dataclass(frozen=True, slots=True)
class Przywroc:
    powod: str


@dataclass(frozen=True, slots=True)
class PokazKoniec:
    """Bez pól: pokazuje koniec zapisany w firmie albo informację, że firma działa."""


@dataclass(frozen=True, slots=True)
class WierszKonca:
    id: int
    czynnosc: CzynnoscKoncowa
    opis: str
    # Pusta nazwa znaczy, że czynność nie ma operacji w programie.
    operacja: str


@dataclass(frozen=True, slots=True)
class Zakonczenie:
    """Lista czynności po końcu. `dzien` to `None`, gdy firma działa i końca nie zapisano."""

    dzien: date | None
    wiersze: tuple[WierszKonca, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DaneZbyciaPoLikwidacji:
    """Wejście reguły. Dzień sprzedaży to `na_dzien` wywołania, a `w_dzialalnosci` mówi, czy sprzedaż jest w działalności."""

    dzien_likwidacji: date
    w_dzialalnosci: bool


@dataclass(frozen=True, slots=True)
class SprawdzZbycie:
    dzien_likwidacji: date
    dzien_zbycia: date
    w_dzialalnosci: bool

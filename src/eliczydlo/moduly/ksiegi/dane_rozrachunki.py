"""Dane rozrachunków: polecenia, wiersze listy i wyniki usługi (krok N08-1-14).

Kwoty są w `Decimal` w złotych, daty jako `date`. Kwota rozrachunku i jego pozycji jest zawsze dodatnia,
a strona mówi, po której stronie konta leży. Tylko saldo konta i różnice mają znak: Wn dodatnio, Ma ujemnie.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_dekret import Strona


@dataclass(frozen=True, slots=True)
class OtworzRozrachunek:
    zapis_id: int
    kontrahent_id: int | None
    termin: date | None


@dataclass(frozen=True, slots=True)
class RozliczRozrachunek:
    rozrachunek_id: int
    zapis_id: int
    dzien: date
    kwota: Decimal
    # Tylko rozrachunek walutowy. Zero zdejmuje samą różnicę kursową.
    kwota_waluty: Decimal | None = None


@dataclass(frozen=True, slots=True)
class CofnijRozliczenie:
    rozliczenie_id: int
    dzien: date
    powod: str


@dataclass(frozen=True, slots=True)
class ZmienTermin:
    rozrachunek_id: int
    termin: date


@dataclass(frozen=True, slots=True)
class OtwartyRozrachunek:
    """Reszta rozrachunku na dzień. `kwota` i `kwota_waluty` są zawsze dodatnie."""

    id: int
    konto: str
    strona: Strona
    kontrahent_id: int | None
    dokument_id: int | None
    termin: date | None
    waluta: str
    kwota_waluty: Decimal | None
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WplataRozrachunku:
    """Rozliczenie albo jego storno. Storno ma kwotę ujemną."""

    id: int
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class RozrachunekZWplatami:
    id: int
    strona: Strona
    kontrahent_id: int | None
    numer_dokumentu: str | None
    data_dokumentu: date | None
    termin: date | None
    kwota: Decimal
    kwota_ujeta: Decimal | None
    wplaty: tuple[WplataRozrachunku, ...]


@dataclass(frozen=True, slots=True)
class KandydatRozliczenia:
    zapis_id: int
    numer_dekretu: int
    dzien: date
    opis: str
    wolna_kwota: Decimal


@dataclass(frozen=True, slots=True)
class RoznicaRozrachunkow:
    """Saldo konta różni się od sumy jego otwartych rozrachunków. Wn dodatnie, Ma ujemne."""

    konto: str
    saldo: Decimal
    otwarte: Decimal


@dataclass(frozen=True, slots=True)
class PokazRozrachunki:
    dzien: date


@dataclass(frozen=True, slots=True)
class WierszRozrachunku:
    id: int
    konto: str
    strona: Strona
    kontrahent: str | None
    numer_dowodu: str | None
    termin: date | None
    waluta: str
    kwota_waluty: Decimal | None
    # Dokładnie jedna z dwóch kwot jest wypełniona, zależnie od strony. Druga to NULL, a tabela pokazuje ją jako brak.
    naleznosc: Decimal | None
    zobowiazanie: Decimal | None
    # NULL = bez terminu; 0 = termin jeszcze nie minął albo mija dziś.
    dni_po_terminie: int | None


@dataclass(frozen=True, slots=True)
class ListaRozrachunkow:
    wiersze: tuple[WierszRozrachunku, ...]
    naleznosci: Decimal
    zobowiazania: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazKandydatow:
    rozrachunek_id: int


@dataclass(frozen=True, slots=True)
class ListaKandydatow:
    wiersze: tuple[KandydatRozliczenia, ...]

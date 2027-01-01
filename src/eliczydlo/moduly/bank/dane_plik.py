"""Dane wyciągu odczytanego z pliku banku: pozycje, wyciąg i profil kolumn CSV. Same wartości, bez bazy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class FormatWyciagu(Enum):
    MT940 = auto()
    CSV = auto()


@dataclass(frozen=True, slots=True)
class PozycjaPliku:
    kolejnosc: int
    rachunek: str | None
    waluta: str | None
    data_waluty: date
    data_ksiegowania: date | None
    kwota: Decimal
    saldo_po: Decimal | None
    opis: str
    kontrahent_nazwa: str | None
    kontrahent_rachunek: str | None
    referencja: str | None


@dataclass(frozen=True, slots=True)
class WyciagPliku:
    format: FormatWyciagu
    rachunek: str | None
    waluta: str | None
    numer: str | None
    saldo_otwarcia: Decimal | None
    data_otwarcia: date | None
    saldo_zamkniecia: Decimal | None
    data_zamkniecia: date | None
    pozycje: tuple[PozycjaPliku, ...]


# Wartości pól to nagłówki kolumn w pliku. Każdy bank nazywa je inaczej, więc profil trzyma nazwy, a nie indeksy.
@dataclass(frozen=True, slots=True)
class ProfilCsv:
    nazwa: str
    separator: str
    data_waluty: str
    opis: str
    kwota: str | None
    wplyw: str | None
    wyplyw: str | None
    data_ksiegowania: str | None
    saldo_po: str | None
    kontrahent_nazwa: str | None
    kontrahent_rachunek: str | None
    referencja: str | None
    rachunek: str | None
    waluta: str | None


# Układ eksportu, który program zna bez konfiguracji. Inne banki mają profil w konfiguracji firmy.
PROFIL_DOMYSLNY = ProfilCsv(
    nazwa="domyslny",
    separator=";",
    data_waluty="Data operacji",
    opis="Opis operacji",
    kwota="Kwota",
    wplyw=None,
    wyplyw=None,
    data_ksiegowania="Data księgowania",
    saldo_po="Saldo po operacji",
    kontrahent_nazwa="Nazwa kontrahenta",
    kontrahent_rachunek="Rachunek kontrahenta",
    referencja="Nr referencyjny",
    rachunek=None,
    waluta=None,
)

"""Dane ekranu „O programie”: polecenie bez pól, wynik z wymienionymi polami i miejsce bazy w bajtach."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class PokazOProgramie:
    """Odczyt nie ma pól: pokazuje, co program wie o sobie i o swoich folderach."""


@dataclass(frozen=True, slots=True)
class OProgramie:
    # Wynik niesie tylko te pola. Hasła, klucze i treść configu do niego nie trafiają.
    wersja: str
    katalog_danych: str
    plik_ustawien: str
    katalog_logow: str
    baza: str
    rozmiar_bazy: int
    mozna_otworzyc: bool


@dataclass(frozen=True, slots=True)
class MiejsceBazy:
    sciezka: Path
    # Bajty: plik bazy razem z `-wal`, gdy istnieje, oraz wolne miejsce na dysku przy katalogu bazy
    rozmiar: int
    wolne: int

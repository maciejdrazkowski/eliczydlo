"""Kształt wpisu rejestru opisów operacji.

Klasa stoi osobno od `__init__.py`, bo pliki dziedzin (`zakupy.py`, `bank.py`)
budują z niej swoje krotki, a `__init__.py` je importuje. W jednym pliku
powstałby import cykliczny.

`klucz` to ścieżka polecenia CLI. `zapis` to nazwa adaptera z `klienci/polecenia.py`,
który wykonuje operację. Argumenty podglądu i zapisu idą jako napisy, więc
adapter przyjmuje tylko napisy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OpisOperacji:
    klucz: str
    nazwa: str
    podglad: str | None
    zapis: str
    odwracalnosc: str
    podstawa: str
    etykiety: tuple[tuple[str, str], ...]
    pochodzenie: tuple[tuple[str, str], ...]

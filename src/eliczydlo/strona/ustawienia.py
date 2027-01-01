"""Ustawienia strony: tryb pracy, miejsca na pliki, adres i zegar. Fabryka `utworz` dostaje je od wejścia."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from fastapi import Request

from eliczydlo.silnik.zegar import Zegar


class Tryb(Enum):
    LOKALNY = auto()
    SERWER = auto()
    # Kopia tylko do odczytu: żaden zapis nie dochodzi do bazy
    KOPIA = auto()


@dataclass(frozen=True, slots=True)
class UstawieniaStrony:
    tryb: Tryb
    rejestr: Path
    config: Path | None
    origin: str
    stan: Path | None
    zegar: Zegar


def ustawienia_z_zadania(request: Request) -> UstawieniaStrony:
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony):
        raise ValueError("Aplikacja bez ustawień strony: fabryka nie zapisała UstawieniaStrony")
    return ust

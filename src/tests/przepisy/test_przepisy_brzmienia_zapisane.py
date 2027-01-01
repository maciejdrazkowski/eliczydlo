"""Zapisane brzmienia jednostek w `przepisy/jednostki/` czytają się przez `ZbiorPrzepisow` z sumą sha256.

Test czyta tylko pliki w repozytorium, nie `/root/akty-eli`, więc działa w CI. Pokrycia podstaw danych
nie sprawdza: lista spraw nie jest zapisana w repozytorium, a wynik daje `akty_eli.py brzmienia`.
"""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.podstawa import Podstawa

JEDNOSTKI = Path(__file__).resolve().parents[2] / "eliczydlo" / "przepisy" / "jednostki"


def _wersje() -> list[tuple[str, str, date]]:
    """Każda zapisana wersja jako (ELI, jednostka, `od`)."""
    wynik: list[tuple[str, str, date]] = []
    for plik in sorted(JEDNOSTKI.glob("*.toml")):
        eli = plik.stem.replace("-", "/")
        with plik.open("rb") as otwarty:
            dane = tomllib.load(otwarty)
        for wpis in dane.get("jednostka", []):
            for wersja in wpis.get("wersja", []):
                wynik.append((eli, wpis["jednostka"], wersja["od"]))
    return wynik


def test_zapisane_brzmienia_czytaja_sie_przez_zbior_z_suma() -> None:
    przepisy = wczytaj()
    wersje = _wersje()
    assert wersje, "brak zapisanych brzmień"
    for eli, jednostka, od in wersje:
        brzmienie = przepisy.brzmienie(Podstawa(eli=eli, jednostka=jednostka), od)
        assert brzmienie.jednostka == jednostka

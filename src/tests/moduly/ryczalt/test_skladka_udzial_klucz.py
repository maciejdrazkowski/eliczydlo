"""Udział składki zdrowotnej w ryczałcie: jeden fakt `ryczalt.skladka_zdrowotna_udzial` i mapa starego klucza na niego.

Wartość 0,5 i dzień 12.06.2025 są z opisu przepisu (art. 11 ust. 1a ustawy o zryczałtowanym podatku, DU/2025/843).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.przepisy.zbior import wczytaj

ZBIOR = wczytaj()
STARY = "ryczalt.zdrowotna_odliczenie_udzial"
NOWY = "ryczalt.skladka_zdrowotna_udzial"
ZESTAWIENIE = Path(__file__).resolve().parents[2] / "dane" / "przepisy" / "stare_klucze.tsv"


def test_jest_tylko_nowy_klucz_udzialu() -> None:
    assert NOWY in ZBIOR.klucze()
    assert STARY not in ZBIOR.klucze()


def test_udzial_wynosi_polowe_od_poczatku_obowiazywania() -> None:
    assert ZBIOR.wartosc(NOWY, date(2025, 6, 12)).wartosc == Decimal("0.5")
    assert ZBIOR.wartosc(NOWY, date(2026, 12, 31)).wartosc == Decimal("0.5")


def test_stary_klucz_w_mapie_wskazuje_nowy() -> None:
    wiersze = [
        linia.split("\t")
        for linia in ZESTAWIENIE.read_text(encoding="utf-8").splitlines()
        if linia.split("\t")[0] == "ryczalt_zdrowotna_odliczenie_udzial"
    ]
    assert len(wiersze) == 1
    assert wiersze[0][1] == NOWY

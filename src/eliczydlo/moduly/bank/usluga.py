"""Usługi modułu bank: czytanie wyciągów i pliku CSV. Kody odmów czytników składa ten plik."""

from __future__ import annotations

KODY_ODMOW: tuple[str, ...] = (
    "bank.mt940_linia",
    "bank.plik_pusty",
    "bank.csv_naglowek",
    "bank.csv_wiersz",
)

"""Operacje na plikach wynikowych, wspólne dla usług (deklaracje, KEDU)."""

from __future__ import annotations

import os
from pathlib import Path


def oznacz_plik_nieaktualny(sciezka: Path, *, nadpisz_poprzedni: bool = True) -> Path | None:
    """Zmienia nazwę istniejącego pliku na `<nazwa>.nieaktualny`. Zwraca
    nową ścieżkę albo `None`, gdy pliku nie było. Gdy `nazwa.nieaktualny`
    już jest: `nadpisz_poprzedni=True` nadpisuje go, a `False` wybiera
    pierwszą wolną nazwę `<nazwa>.nieaktualny.2`, `.3`, … i niczego nie
    gubi. Inne błędy systemu plików (np. plik otwarty w innym programie)
    wychodzą jako `OSError` — łapie je wołający."""
    nieaktualny = sciezka.with_name(sciezka.name + ".nieaktualny")
    if not nadpisz_poprzedni:
        numer = 2
        while nieaktualny.exists():
            nieaktualny = sciezka.with_name(f"{sciezka.name}.nieaktualny.{numer}")
            numer += 1
    try:
        os.replace(sciezka, nieaktualny)
    except FileNotFoundError:
        return None
    return nieaktualny

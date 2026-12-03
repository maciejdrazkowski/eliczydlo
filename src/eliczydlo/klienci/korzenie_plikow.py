"""Katalogi, z których program oddaje pliki: wspólne dla strony i wykonawcy
na serwerze (`klienci/wykonawca_zdalny.py`). Osobny moduł bez zależności
poza configiem, żeby strona nie ładowała wykonawcy ani warstwy poleceń."""

from __future__ import annotations

from pathlib import Path

from eliczydlo.core.config import Konfiguracja

__all__ = ["dozwolone_korzenie"]


def dozwolone_korzenie(cfg: Konfiguracja) -> tuple[Path, ...]:
    """Katalogi, z których oddaje się pliki (strona i operacja `plik`):
    eksporty audytowe (`dane/eksport`) i dokumenty bieżące (`20_BIEZACE`)."""
    return (cfg.sciezka("eksport"), cfg.sciezka("biezace"))

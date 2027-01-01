"""Komplet gotowych modułów dla testów, które zakładają firmę.

Produkcyjna lista `GOTOWE` jest pusta, więc zakładanie firmy bez tego pomocnika odmawia.
Wszystkie testy zakładające firmę usługą, konsolą albo stroną podmieniają listę tym samym pomocnikiem.
"""

from __future__ import annotations

import pytest

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.silnik.wybor import Gdy


def komplet() -> tuple[gotowosc.Gotowosc, ...]:
    """Każdy moduł z tabeli `WYMAGANIA` gotowy dla każdego układu."""
    moduly = dict.fromkeys(modul for _, potrzebne in gotowosc.WYMAGANIA for modul in potrzebne)
    return tuple(gotowosc.Gotowosc(modul=modul, gdy=Gdy()) for modul in moduly)


def podmien_gotowe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gotowosc, "GOTOWE", komplet())

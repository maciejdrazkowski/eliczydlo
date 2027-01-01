"""Odmiana liczebników w napisach strony."""

from __future__ import annotations

import pytest

from eliczydlo.strona.jezyk import odmiana


@pytest.mark.parametrize(
    ("liczba", "tekst"),
    [(1, "1 pozycja"), (3, "3 pozycje"), (12, "12 pozycji"), (22, "22 pozycje")],
)
def test_odmiana_pozycji(liczba: int, tekst: str) -> None:
    assert odmiana(liczba, "pozycja", "pozycje", "pozycji") == tekst

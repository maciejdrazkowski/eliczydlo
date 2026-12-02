"""Testy `podatki.stawki` — rozwiązywanie modułu stawek per rok.
"""

from __future__ import annotations

import pytest

from eliczydlo.podatki import stawki


def test_pobierz_modul_stawek_2026_istnieje():
    modul = stawki.pobierz_modul_stawek(2026)
    assert modul.PIT_LINIOWY_STAWKA is not None


def test_pobierz_modul_stawek_brak_dla_2027():
    with pytest.raises(stawki.BrakStawekDlaRokuError, match="2027"):
        stawki.pobierz_modul_stawek(2027)


def test_czy_dostepne_2026_true():
    assert stawki.czy_dostepne(2026) is True


def test_czy_dostepne_2027_false():
    assert stawki.czy_dostepne(2027) is False

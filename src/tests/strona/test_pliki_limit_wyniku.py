"""Limit operacji dla pliku wyniku: wynik o bajt za duży jest odmową, wynik równy limitowi przechodzi.

Dane są fikcyjne.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.strona import pliki

TEZ = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
LIMIT = 1024


def test_wynik_o_bajt_wiekszy_od_limitu_odmawia() -> None:
    plik = Plik(nazwa="wynik.csv", typ_mime="text/csv", tresc=b"x" * (LIMIT + 1))
    with pytest.raises(Odmowa) as blad:
        pliki.odpowiedz_wyniku(plik, LIMIT, TEZ)
    assert blad.value.kod == "strona.plik_za_duzy"
    assert str(LIMIT + 1) in blad.value.komunikat
    assert str(LIMIT) in blad.value.komunikat


def test_wynik_rowny_limitowi_idzie_jako_pobranie() -> None:
    plik = Plik(nazwa="wynik.csv", typ_mime="text/csv", tresc=b"x" * LIMIT)
    odpowiedz = pliki.odpowiedz_wyniku(plik, LIMIT, TEZ)
    assert odpowiedz.body == plik.tresc
    assert odpowiedz.headers["content-disposition"].startswith("attachment;")

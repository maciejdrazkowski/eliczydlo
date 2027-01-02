"""Każda lista z prawdziwego rejestru zwraca dataklasę z polem `wiersze`, którą strona czyta. Dane fikcyjne."""

from __future__ import annotations

import dataclasses
import typing

import pytest

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.strona.operacje import _klasa_wiersza

LISTY: list[str] = [op.klucz for op in REJESTR.wszystkie() if isinstance(op.wynik, WynikLista)]


def test_rejestr_ma_listy() -> None:
    # Bez tego parametryzacja niżej przeszłaby po pustej liście
    assert "vat.pojazdy" in LISTY
    assert "vat.prezenty" in LISTY


@pytest.mark.parametrize("klucz", LISTY)
def test_wynik_listy_ma_pole_wiersze(klucz: str) -> None:
    op = REJESTR.operacja(klucz)
    wynik = typing.get_type_hints(op.wykonaj).get("return")
    assert isinstance(wynik, type) and dataclasses.is_dataclass(wynik), f"{klucz} zwraca {wynik}, a nie dataklasę"
    assert "wiersze" in {pole.name for pole in dataclasses.fields(wynik)}, f"{klucz}: {wynik.__name__} nie ma wiersze"


@pytest.mark.parametrize("klucz", LISTY)
def test_strona_czyta_wiersze_listy(klucz: str) -> None:
    # Strona bierze klasę wiersza z adnotacji `wiersze`, więc tu wychodzi każdy błąd adnotacji zwrotu
    _klasa_wiersza(REJESTR.operacja(klucz))

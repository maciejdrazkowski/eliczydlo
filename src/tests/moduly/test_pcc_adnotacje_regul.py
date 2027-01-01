"""Adnotacje funkcji reguł PCC rozwiązują się do typów, więc zła nazwa typu nie chowa się do sprawdzania typów."""

from __future__ import annotations

import inspect
import typing

from eliczydlo.moduly.pcc import reguly


def test_adnotacje_funkcji_regul_rozwiazuja_sie_do_typow() -> None:
    funkcje = [
        funkcja
        for _, funkcja in inspect.getmembers(reguly, inspect.isfunction)
        if funkcja.__module__ == reguly.__name__
    ]
    assert funkcje
    for funkcja in funkcje:
        typing.get_type_hints(funkcja)

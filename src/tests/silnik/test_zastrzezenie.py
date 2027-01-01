"""Zdanie zastrzeżenia: trzy części z reguły 10 i podany dzień."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia


def test_tekst_zastrzezenia_ma_trzy_czesci_i_podany_dzien():
    assert tekst_zastrzezenia(date(2026, 12, 31)) == (
        "To nie jest porada podatkowa, prawna ani inwestycyjna. "
        "Stan prawny jest na 31.12.2026. "
        "Decyzję podejmuje użytkownik."
    )

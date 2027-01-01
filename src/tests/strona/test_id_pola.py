"""Filtr `id_pola`: klucz pola z kropkami staje się id elementu w HTML."""

from __future__ import annotations

from eliczydlo.strona.srodowisko import id_pola, zbuduj_srodowisko


def test_id_pola_zamienia_kropki_na_myslniki_z_przedrostkiem() -> None:
    assert id_pola("pozycje.0.cena") == "p-pozycje-0-cena"


def test_filtr_id_pola_jest_zarejestrowany_w_szablonach() -> None:
    szablon = zbuduj_srodowisko(lambda: "token-testowy").from_string("{{ 'pozycje.0.cena' | id_pola }}")
    assert szablon.render() == "p-pozycje-0-cena"

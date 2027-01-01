"""Suma kontrolna NIP w silniku: wagi, reszta z 11 i reszta 10, której żadna cyfra nie spełnia."""

from __future__ import annotations

import pytest

from eliczydlo.silnik.nip import suma_kontrolna_ok


@pytest.mark.parametrize("nip", ["1122004005", "1234563218"])
def test_dobra_suma_przechodzi(nip: str) -> None:
    assert suma_kontrolna_ok(nip)


@pytest.mark.parametrize("nip", ["1122004006", "1234563219", "1122004007"])
def test_zla_cyfra_kontrolna_odpada(nip: str) -> None:
    assert not suma_kontrolna_ok(nip)


def test_reszta_dziesiec_odpada_dla_kazdej_cyfry_kontrolnej() -> None:
    # Dziewięć pierwszych cyfr 100000080 daje resztę 10, więc żadna ostatnia cyfra nie przechodzi
    assert not any(suma_kontrolna_ok(f"100000080{cyfra}") for cyfra in range(10))


@pytest.mark.parametrize("nip", ["", "112200400", "11220040050", "11220040a5", "1122004005 "])
def test_zly_ksztalt_odpada(nip: str) -> None:
    assert not suma_kontrolna_ok(nip)


def test_samo_zero_odpada_mimo_zgodnej_sumy() -> None:
    # Suma zer daje resztę 0 i cyfrę kontrolną 0, więc bez tej reguły numer przeszedłby sumę kontrolną
    assert not suma_kontrolna_ok("0000000000")


def test_cyfry_spoza_ascii_odpadaja_mimo_isdigit() -> None:
    # Arabsko-indyjskie cyfry przechodzą `isdigit`, więc sprawdzam je osobno przez `isascii`
    assert not suma_kontrolna_ok("١١٢٢٠٠٤٠٠٥")

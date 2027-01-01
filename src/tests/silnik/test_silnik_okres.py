"""Okresy dat silnika. Oczekiwane przedziały są wpisane ręcznie, nie liczone kodem."""

from datetime import date

from eliczydlo.silnik.okres import Okres


def test_kwartal_pierwszy_2027_to_1_stycznia_do_31_marca() -> None:
    assert Okres.kwartal(2027, 1) == Okres(date(2027, 1, 1), date(2027, 3, 31))


def test_lata_dziela_okres_na_czesci_z_kazdego_roku() -> None:
    okres = Okres(date(2026, 12, 20), date(2027, 1, 10))
    assert okres.lata() == (
        Okres(date(2026, 12, 20), date(2026, 12, 31)),
        Okres(date(2027, 1, 1), date(2027, 1, 10)),
    )

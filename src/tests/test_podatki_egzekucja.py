"""Koszty egzekucji administracyjnej: opłata manipulacyjna i opłata egzekucyjna z limitami (art. 64 UPEA).

Rachunki ręczne, na dzień 28.12.2026. Podstawa: suma = należność + odsetki + koszty upomnienia.
Opłata manipulacyjna w egzekucji administracyjnej: 100 zł (art. 64 § 1).
Opłata dobrowolna: 5 % sumy, najwyżej 20 000 zł (art. 64 § 5).
Opłata przymusowa: 10 % sumy, najwyżej 40 000 zł (art. 64 § 4).
8 000 zł + 64 zł + 16 zł = 8 080 zł. Dobrowolnie: 5 % = 404 zł, 100 + 404 = 504 zł.
Przymusowo: 10 % = 808 zł, 100 + 808 = 908 zł.
500 000 zł. Dobrowolnie: 5 % = 25 000 zł, limit 20 000 zł, 100 + 20 000 = 20 100 zł.
Przymusowo: 10 % = 50 000 zł, limit 40 000 zł, 100 + 40 000 = 40 100 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import egzekucja

NA_DZIEN = date(2026, 12, 28)


def test_koszty_egzekucji_dla_8000_zl_dobrowolnie_i_przymusowo():
    dobrowolnie = egzekucja.koszty_egzekucji(
        Decimal("8000"), Decimal("64"), Decimal("16"), dobrowolnie=True, na_dzien=NA_DZIEN
    )
    przymusowo = egzekucja.koszty_egzekucji(
        Decimal("8000"), Decimal("64"), Decimal("16"), dobrowolnie=False, na_dzien=NA_DZIEN
    )

    assert dobrowolnie == Decimal("504.00")
    assert przymusowo == Decimal("908.00")


def test_koszty_egzekucji_obcinane_limitem_dla_500_000_zl():
    dobrowolnie = egzekucja.koszty_egzekucji(
        Decimal("500000"), Decimal("0"), Decimal("0"), dobrowolnie=True, na_dzien=NA_DZIEN
    )
    przymusowo = egzekucja.koszty_egzekucji(
        Decimal("500000"), Decimal("0"), Decimal("0"), dobrowolnie=False, na_dzien=NA_DZIEN
    )

    assert dobrowolnie == Decimal("20100.00")
    assert przymusowo == Decimal("40100.00")


def test_zero_naleznosci_i_odsetek_to_zero_zl():
    # Art. 64 § 3 pkt 1 UPEA: opłata nie powstaje, gdy zobowiązanie wygasło przed wszczęciem egzekucji.
    # Zapłacony podatek ma 0 zł należności i 0 zł odsetek, więc nie ma czego egzekwować.
    for dobrowolnie in (True, False):
        wynik = egzekucja.koszty_egzekucji(
            Decimal("0"), Decimal("0"), Decimal("0"), dobrowolnie=dobrowolnie, na_dzien=NA_DZIEN
        )
        assert wynik == Decimal("0")

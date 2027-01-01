"""Zapisy kwoty, które nie są kwotą, i ujemne zero w napisie. Dane wpisano ręcznie.

Kwotę wpisuje człowiek, więc zapis spoza liczby idzie odmową z kodem, a nie wyjątkiem programu.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.silnik.kwoty import kwota_tekst, kwota_z_tekstu, na_grosze
from eliczydlo.silnik.odmowa import Odmowa


@pytest.mark.parametrize(
    "tekst",
    ["", "   ", "abc", "12 zł", "1e5", "1E5", "1_000", "0x10", "1,5,5", "NaN", "sNaN", "Infinity", "-Infinity"],
)
def test_kwota_z_tekstu_odrzuca_zapis_spoza_kwoty(tekst: str) -> None:
    with pytest.raises(Odmowa) as blad:
        kwota_z_tekstu(tekst)
    assert blad.value.kod == "kwoty.nieprawidlowa_kwota"


def test_ujemne_zero_pokazuje_sie_bez_minusa() -> None:
    assert kwota_tekst(Decimal("-0.00")) == "0,00"
    # Zaokrąglenie do groszy daje minus zero, a człowiek ma zobaczyć zwykłe zero.
    assert kwota_tekst(Decimal("-0.004")) == "0,00"
    assert na_grosze(Decimal("-0.00")) == 0

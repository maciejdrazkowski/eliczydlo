"""Parser miesiąca ramy i parser pola miesiąca w operacjach przyjmują i odrzucają te same teksty.

Rok 0000 kiedyś przechodził w ramie i wywracał `date(0, 1, 1)`, więc zestaw tekstów jest wspólny dla obu miejsc.
Rama przyjmuje tylko lata od 2000 do 2100 (rok 0001 jest tylko w polu operacji), więc ten zestaw ich nie obejmuje.
Pusty tekst to brak parametru, a nie zły miesiąc, więc też go tu nie ma. Dane są fikcyjne.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.operacje import wejscie_danych
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.strona import okres


@pytest.mark.parametrize(
    ("tekst", "przyjety"),
    [
        ("2026-11", True),
        ("0000-01", False),
        ("2026-00", False),
        ("2026-13", False),
        ("26-11", False),
        ("ab-cd", False),
    ],
)
def test_parser_ramy_i_pola_operacji_przyjmuja_te_same_teksty(tekst: str, przyjety: bool) -> None:
    okres_operacji = wejscie_danych._okres(tekst)
    if przyjety:
        assert okres.miesiac_z_adresu(tekst, dzis=date(2027, 1, 10)) == okres_operacji == Okres.miesiac(*map(int, tekst.split("-")))
    else:
        assert okres_operacji is None
        with pytest.raises(Odmowa) as blad:
            okres.miesiac_z_adresu(tekst, dzis=date(2027, 1, 10))
        assert blad.value.kod == "strona.zly_miesiac"


def test_rok_zero_w_adresie_ramy_to_odmowa_a_nie_wyjatek() -> None:
    with pytest.raises(Odmowa) as blad:
        okres.miesiac_z_adresu("0000-01", dzis=date(2027, 1, 10))
    assert blad.value.kod == "strona.zly_miesiac"

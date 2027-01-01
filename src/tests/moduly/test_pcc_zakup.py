"""Przykłady reguły zakupu ruchomości od osoby prywatnej. Oczekiwane wartości są z przepisów PCC i ich przykładów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pcc.dane import DanePcc, Rodzaj
from eliczydlo.moduly.pcc.reguly import wybor_dla
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.pcc_przepisy import PrzepisyPcc

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = next(c for c in DOPUSZCZALNE if c.forma is Forma.SPOLKA_CYWILNA)


def _licz(cechy: Cechy, wartosc: str, dzien: date) -> Obliczenie:
    return policz(
        wybor_dla(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ),
        DanePcc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, Decimal(wartosc)),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=PrzepisyPcc(),
    )


# (nr przykładu, cechy, wartość, dzień, podstawa, podatek, termin ustawowy, termin po przesunięciu)
PRZYKLADY = [
    pytest.param(JDG, "3000.00", date(2026, 11, 10), "3000", "0", None, None, id="przyklad-1-zwolnione"),
    pytest.param(JDG, "3000.49", date(2026, 11, 10), "3000", "0", None, None, id="przyklad-2-prog-z-grosze"),
    pytest.param(
        JDG, "3000.50", date(2026, 11, 10), "3001", "60",
        date(2026, 11, 24), date(2026, 11, 24), id="przyklad-3-zaokraglenie-w-gore",
    ),
    pytest.param(
        JDG, "3000.00", date(2026, 11, 2), "3000", "60",
        date(2026, 11, 16), date(2026, 11, 16), id="przyklad-4-prog-1000-do-2-11",
    ),
    pytest.param(JDG, "3000.00", date(2026, 11, 3), "3000", "0", None, None, id="przyklad-5-prog-3000-od-3-11"),
    pytest.param(
        JDG, "2000.00", date(2026, 2, 16), "2000", "40",
        date(2026, 3, 2), date(2026, 3, 2), id="przyklad-6-pierwszy-dzien-od-16-02",
    ),
    pytest.param(
        SPOLKA_CYWILNA, "4000", date(2026, 11, 10), "4000", "80",
        date(2026, 11, 24), date(2026, 11, 24), id="przyklad-8-spolka-cywilna",
    ),
    pytest.param(
        SPOLKA_ZOO, "10000.00", date(2026, 12, 10), "10000", "200",
        date(2026, 12, 24), date(2026, 12, 28), id="przyklad-9-spolka-zoo-swieta",
    ),
]


@pytest.mark.parametrize(("cechy", "wartosc", "dzien", "podstawa", "podatek", "ustawowy", "po_przesunieciu"), PRZYKLADY)
def test_przyklad_reguly_zakupu(
    cechy: Cechy,
    wartosc: str,
    dzien: date,
    podstawa: str,
    podatek: str,
    ustawowy: date | None,
    po_przesunieciu: date | None,
) -> None:
    obliczenie = _licz(cechy, wartosc, dzien)
    assert obliczenie.kwota("podstawa").wartosc == Decimal(podstawa)
    assert obliczenie.kwota("podatek").wartosc == Decimal(podatek)
    termin = obliczenie.termin("pcc.termin_zaplaty")
    if po_przesunieciu is None:
        assert termin is None
    else:
        assert termin is not None
        assert termin.dzien_ustawowy == ustawowy
        assert termin.dzien == po_przesunieciu


def test_przyklad_7_brak_reguly_przed_16_02_2026() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(JDG, "2000.00", date(2026, 2, 15))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_zakup_liczy_wszystkie_20_zestawow_cech() -> None:
    assert len(DOPUSZCZALNE) == 20
    for cechy in DOPUSZCZALNE:
        obliczenie = _licz(cechy, "3000.50", date(2026, 11, 10))
        assert obliczenie.kwota("podatek").wartosc == Decimal("60")

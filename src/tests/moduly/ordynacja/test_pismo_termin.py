"""Zachowanie terminu przy piśmie. Oczekiwane wartości są z przykładów 6-01 do 6-10 w N11-1-6, nie z kodu."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma, DrogaPisma
from eliczydlo.moduly.ordynacja.operacje_pismo_termin import OPERACJE_PISMO_TERMIN
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import ZACHOWANIE_TERMINU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
# Termin z przykładów 6-01 do 6-09.
TERMIN = date(2026, 4, 27)


def _pismo(
    droga: DrogaPisma,
    *,
    termin: date = TERMIN,
    wyslano: date | None = None,
    dowod: bool | None = None,
    dotarlo: date | None = None,
) -> DanePisma:
    return DanePisma(droga=droga, termin=termin, wyslano=wyslano, dowod_otrzymania=dowod, dotarlo=dotarlo)


def _zachowany(dane: DanePisma) -> bool:
    obliczenie = policz(ZACHOWANIE_TERMINU, dane, cechy=JDG, na_dzien=dane.termin, przepisy=PRZEPISY)
    wartosc = obliczenie.ustalenie("zachowany").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


@pytest.mark.parametrize(
    ("dane", "oczekiwany"),
    [
        pytest.param(_pismo(DrogaPisma.E_DORECZENIA, wyslano=date(2026, 4, 27), dowod=True), True, id="6-01-dowod"),
        pytest.param(_pismo(DrogaPisma.E_DORECZENIA, wyslano=date(2026, 4, 27), dowod=False), False, id="6-01-brak"),
        pytest.param(_pismo(DrogaPisma.POCZTA_POLSKA, wyslano=date(2026, 4, 27)), True, id="6-02-tak"),
        pytest.param(_pismo(DrogaPisma.POCZTA_POLSKA, wyslano=date(2026, 4, 28)), False, id="6-02-nie"),
        pytest.param(_pismo(DrogaPisma.POCZTA_UE, wyslano=date(2026, 4, 27)), True, id="6-03"),
        pytest.param(
            _pismo(DrogaPisma.POCZTA_POZA_UE, wyslano=date(2026, 4, 20), dotarlo=date(2026, 4, 28)),
            False,
            id="6-04",
        ),
        pytest.param(_pismo(DrogaPisma.KONSULAT, wyslano=date(2026, 4, 27)), True, id="6-05"),
        pytest.param(
            _pismo(DrogaPisma.KURIER, wyslano=date(2026, 4, 27), dotarlo=date(2026, 4, 28)),
            False,
            id="6-06",
        ),
        pytest.param(_pismo(DrogaPisma.URZAD, dotarlo=date(2026, 4, 27)), True, id="6-07"),
        pytest.param(
            _pismo(DrogaPisma.POCZTA_POLSKA, termin=date(2025, 1, 27), wyslano=date(2025, 1, 27)),
            True,
            id="6-10",
        ),
    ],
)
def test_przyklady_zachowania_terminu(dane: DanePisma, oczekiwany: bool) -> None:
    assert _zachowany(dane) is oczekiwany


def test_przyklad_6_08_brak_dowodu_odmawia_z_kodem() -> None:
    with pytest.raises(Odmowa) as blad:
        _zachowany(_pismo(DrogaPisma.E_DORECZENIA, wyslano=TERMIN, dowod=None))
    assert blad.value.kod == "ordynacja.brak_dowodu_otrzymania"
    assert blad.value.pole == "dowod_otrzymania"


def test_przyklad_6_09_brak_daty_nadania_odmawia_z_kodem() -> None:
    with pytest.raises(Odmowa) as blad:
        _zachowany(_pismo(DrogaPisma.POCZTA_POLSKA, wyslano=None))
    assert blad.value.kod == "ordynacja.brak_daty_pisma"
    assert blad.value.pole == "wyslano"


def test_brak_daty_dotarcia_do_urzedu_odmawia_polem_dotarlo() -> None:
    with pytest.raises(Odmowa) as blad:
        _zachowany(_pismo(DrogaPisma.URZAD, dotarlo=None))
    assert blad.value.kod == "ordynacja.brak_daty_pisma"
    assert blad.value.pole == "dotarlo"


def test_e_doreczenia_bez_dowodu_nie_wymaga_daty_nadania() -> None:
    # Bez dowodu pismo nie wchodzi w termin, więc brak daty nadania nie jest odmową.
    assert _zachowany(_pismo(DrogaPisma.E_DORECZENIA, wyslano=None, dowod=False)) is False


def test_operacja_termin_zachowany_opisuje_wynik_zdaniem() -> None:
    operacja = OPERACJE_PISMO_TERMIN[0]
    assert operacja.klucz == "ordynacja.termin_zachowany"
    obliczenie = policz(
        ZACHOWANIE_TERMINU,
        _pismo(DrogaPisma.POCZTA_POLSKA, wyslano=date(2026, 4, 27)),
        cechy=JDG,
        na_dzien=TERMIN,
        przepisy=PRZEPISY,
    )
    assert operacja.wynik.zdanie(obliczenie) == "Termin zachowany."

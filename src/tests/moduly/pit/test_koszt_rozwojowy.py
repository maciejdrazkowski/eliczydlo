"""Koszt prac rozwojowych PIT: każdy sposób rozliczenia i każda odmowa, z wartościami z opisu przykładów.

Wartości oczekiwane są przepisane z opisu, a nie liczone tą samą funkcją, którą testujemy.
Poniesienie jest 10.03.2026, a dzień reguły to ostatni dzień miesiąca, o którego koszt pytamy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_rozwojowe import DaneKosztuRozwojowego, SposobRozwojowych
from eliczydlo.moduly.pit.reguly_koszt import KOD_BRAK_DANYCH
from eliczydlo.moduly.pit.reguly_rozwojowe import KOSZT_ROZWOJOWY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)

PONIESIENIE = date(2026, 3, 10)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    sposob: SposobRozwojowych,
    *,
    kwota: str = "12000",
    liczba: int | None = None,
    zakonczenie: date | None = None,
) -> DaneKosztuRozwojowego:
    return DaneKosztuRozwojowego(
        sposob=sposob,
        kwota=Decimal(kwota),
        data_poniesienia=PONIESIENIE,
        liczba_miesiecy=liczba,
        data_zakonczenia=zakonczenie,
    )


def _koszt(przepisy: Przepisy, dane: DaneKosztuRozwojowego, dzien: date, cechy: Cechy = JDG_KPIR) -> Decimal:
    return policz(KOSZT_ROZWOJOWY, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy).kwota("koszt").wartosc


@pytest.mark.parametrize(
    ("dzien", "oczekiwany"),
    [
        # Koszt w miesiącu poniesienia jest cały.
        (date(2026, 3, 31), Decimal("12000.00")),
        # W kolejnym miesiącu koszt jest zero.
        (date(2026, 4, 30), Decimal("0.00")),
    ],
)
def test_w_miesiacu_koszt_tylko_w_miesiacu_poniesienia(
    przepisy: Przepisy, dzien: date, oczekiwany: Decimal
) -> None:
    assert _koszt(przepisy, _dane(SposobRozwojowych.W_MIESIACU), dzien) == oczekiwany


@pytest.mark.parametrize(
    ("kwota", "liczba", "dzien", "oczekiwany"),
    [
        # 11 miesięcy, pierwszy miesiąc.
        ("11000", 11, date(2026, 3, 31), Decimal("1000.00")),
        # 12 miesięcy, ostatni miesiąc dostaje resztę.
        ("12000", 12, date(2027, 2, 28), Decimal("1000.00")),
        # 10000 na 3 miesiące, 10000 ÷ 3 zaokrąglone do grosza.
        ("10000", 3, date(2026, 3, 31), Decimal("3333.33")),
        # Ostatni z trzech miesięcy dostaje resztę 10000 − 6666,66.
        ("10000", 3, date(2026, 5, 31), Decimal("3333.34")),
        # 0,015 zaokrągla się od połowy w górę, a ostatni miesiąc dostaje resztę 0,01.
        ("0.03", 2, date(2026, 3, 31), Decimal("0.02")),
        ("0.03", 2, date(2026, 4, 30), Decimal("0.01")),
        # Poza okresem rozkładu, przed poniesieniem i po ostatnim miesiącu, koszt jest zero.
        ("12000", 12, date(2026, 2, 28), Decimal("0.00")),
        ("12000", 12, date(2027, 3, 31), Decimal("0.00")),
    ],
)
def test_rowne_czesci_kolejne_miesiace(
    przepisy: Przepisy, kwota: str, liczba: int, dzien: date, oczekiwany: Decimal
) -> None:
    assert _koszt(przepisy, _dane(SposobRozwojowych.ROWNE_CZESCI, kwota=kwota, liczba=liczba), dzien) == oczekiwany


def test_rowne_czesci_sumuja_sie_co_do_grosza(przepisy: Przepisy) -> None:
    # Części 3333,33 + 3333,33 + 3333,34 dają dokładnie 10000, bo ostatni miesiąc dostaje resztę.
    dane = _dane(SposobRozwojowych.ROWNE_CZESCI, kwota="10000", liczba=3)
    dni = (date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31))
    assert sum((_koszt(przepisy, dane, dzien) for dzien in dni), Decimal(0)) == Decimal("10000.00")


@pytest.mark.parametrize(
    ("dzien", "oczekiwany"),
    [
        # Koszt w miesiącu zakończenia jest cały.
        (date(2026, 11, 30), Decimal("12000.00")),
        # Miesiąc przed zakończeniem i miesiąc po nim mają zero.
        (date(2026, 10, 31), Decimal("0.00")),
        (date(2026, 12, 31), Decimal("0.00")),
    ],
)
def test_po_zakonczeniu_cala_kwota_w_miesiacu_zakonczenia(
    przepisy: Przepisy, dzien: date, oczekiwany: Decimal
) -> None:
    dane = _dane(SposobRozwojowych.PO_ZAKONCZENIU, zakonczenie=date(2026, 11, 20))
    assert _koszt(przepisy, dane, dzien) == oczekiwany


def test_po_zakonczeniu_bez_daty_zakonczenia_daje_zero(przepisy: Przepisy) -> None:
    # Prace jeszcze trwają, więc koszt nie wchodzi w żaden miesiąc.
    assert _koszt(przepisy, _dane(SposobRozwojowych.PO_ZAKONCZENIU), date(2026, 11, 30)) == Decimal("0.00")


@pytest.mark.parametrize("liczba", [13, 0, -1])
def test_rowne_czesci_ponad_dozwolony_okres_odmawia(przepisy: Przepisy, liczba: int) -> None:
    # 13 miesięcy, 0 miesięcy i liczba ujemna: odmowa, a nie podział przez zero.
    with pytest.raises(Odmowa) as blad:
        _koszt(przepisy, _dane(SposobRozwojowych.ROWNE_CZESCI, liczba=liczba), date(2026, 3, 31))
    assert blad.value.kod == "pit.rozwojowe_za_dlugo"
    assert blad.value.pole == "liczba_miesiecy"


def test_rowne_czesci_brak_liczby_miesiecy_odmawia(przepisy: Przepisy) -> None:
    # Brak odpowiedzi nie może stać się jednym miesiącem ani zerem.
    with pytest.raises(Odmowa) as blad:
        _koszt(przepisy, _dane(SposobRozwojowych.ROWNE_CZESCI, liczba=None), date(2026, 3, 31))
    assert blad.value.kod == KOD_BRAK_DANYCH
    assert blad.value.pole == "liczba_miesiecy"


def test_amortyzacja_odmawia_kodem(przepisy: Przepisy) -> None:
    # Ten sposób idzie przez odpisy amortyzacyjne, więc koszt miesiąca tu nie powstaje.
    with pytest.raises(Odmowa) as blad:
        _koszt(przepisy, _dane(SposobRozwojowych.AMORTYZACJA), date(2026, 3, 31))
    assert blad.value.kod == "pit.rozwojowe_amortyzacja"
    assert blad.value.pole == "sposob"


def test_spolka_zoo_odmawia_kodem_nie_osoby(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _koszt(przepisy, _dane(SposobRozwojowych.W_MIESIACU), date(2026, 3, 31), cechy=SPOLKA_ZOO)
    assert blad.value.kod == "pit.podatnik_nie_osoba"


def test_ryczalt_odmawia_kodem_bez_kosztow(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _koszt(przepisy, _dane(SposobRozwojowych.W_MIESIACU), date(2026, 3, 31), cechy=JDG_RYCZALT)
    assert blad.value.kod == "pit.ryczalt_bez_kosztow"

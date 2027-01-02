"""Ulga na prototyp w PIT: przykłady R1 do R23 z planu, liczone ręcznie z art. 26ga ustawy o PIT.

Oczekiwane wartości są przepisane z tabeli przykładów i nie są liczone funkcją testowaną.
Kolumny: odliczenie to `odliczenie`, dalej to `do_przeniesienia.0`, zapis to `do_zapisu.0`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_ulgi_firmy import DanePrototyp, ResztaUlgiZLat
from eliczydlo.moduly.pit.reguly_ulgi_firmy import ULGA_PROTOTYP
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

# Rachunki liczone na koniec 2026 roku, kiedy obowiązuje stan z DU/2026/592.
DZIEN = date(2026, 12, 31)

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
# Wspólnik spółki cywilnej ma ulgę przez swoje cechy, a sama spółka jej nie liczy.
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_CIT = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
SPOLKA_CIT_ESTONSKI = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT_ESTONSKI,
    vat=StatusVat.CZYNNY,
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    *,
    produkcja: str = "0",
    wprowadzenie: str = "0",
    zwrocone: str = "0",
    zwolnione: str = "0",
    produkt: bool = True,
    udzial: tuple[int, int] = (1, 1),
    dochod: str = "500000",
    dochod_z: str | None = None,
    reszty: tuple[ResztaUlgiZLat, ...] = (),
) -> DanePrototyp:
    # Domyślnie dochód z działalności równa się dochodowi dostępnemu, a udział w całości to 1/1.
    return DanePrototyp(
        koszty_produkcji=Decimal(produkcja),
        koszty_wprowadzenia=Decimal(wprowadzenie),
        zwrocone_lub_odliczone=Decimal(zwrocone),
        w_dochodzie_zwolnionym=Decimal(zwolnione),
        produkt_z_prac_br=produkt,
        udzial_licznik=udzial[0],
        udzial_mianownik=udzial[1],
        dochod_dostepny=Decimal(dochod),
        dochod_z_dzialalnosci=Decimal(dochod if dochod_z is None else dochod_z),
        reszty=reszty,
    )


def _reszta(koniec: date, kwota: str) -> ResztaUlgiZLat:
    return ResztaUlgiZLat(koniec_roku_liczenia=koniec, kwota=Decimal(kwota))


def _licz(
    przepisy: Przepisy, dane: DanePrototyp, *, cechy: Cechy = JDG_SKALA, dzien: date = DZIEN
) -> Obliczenie:
    return policz(ULGA_PROTOTYP, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# R1 do R13 i R18 do R23: odliczenie, to co przechodzi na kolejne lata i to, co zapisuje się w roku.
# Wartości z przykładów są w tabeli; `None` znaczy, że przykład tej kolumny nie podaje.
PRZYKLADY = [
    pytest.param(_dane(produkcja="80000", wprowadzenie="20000"), "30000", "0", "30000", id="R1"),
    pytest.param(_dane(produkcja="100000", dochod="29999"), "2999.90", "27000.10", "30000", id="R2"),
    pytest.param(_dane(produkcja="100000", dochod="30000"), "3000", "0", "3000", id="R3"),
    pytest.param(_dane(produkcja="100000", dochod="30001"), "3000.10", "0", None, id="R4"),
    pytest.param(_dane(produkcja="100000", dochod="0"), "0", "30000", "30000", id="R5"),
    pytest.param(
        _dane(reszty=(_reszta(date(2020, 12, 31), "20000"),)), "20000", "0", "0", id="R6"
    ),
    pytest.param(
        _dane(reszty=(_reszta(date(2019, 12, 31), "20000"),)), "0", None, None, id="R7"
    ),
    pytest.param(
        _dane(produkcja="100000", dochod="400000", reszty=(_reszta(date(2024, 12, 31), "25000"),)),
        "40000",
        "0",
        "30000",
        id="R8",
    ),
    pytest.param(_dane(produkcja="1000.05", udzial=(1, 3), dochod="100000"), "100.01", None, None, id="R9"),
    pytest.param(_dane(produkcja="1000.04", udzial=(1, 3), dochod="100000"), "100.00", None, None, id="R10"),
    pytest.param(_dane(produkcja="100000", produkt=False), "0", None, None, id="R11"),
    pytest.param(
        _dane(produkcja="100000", zwrocone="40000", zwolnione="10000", dochod="500000"), "15000", None, None,
        id="R12",
    ),
    pytest.param(_dane(produkcja="80000", wprowadzenie="20000"), "30000", None, None, id="R13-skala"),
    pytest.param(_dane(produkcja="100000", dochod="29999.99"), "3000.00", "27000.00", None, id="R19"),
    pytest.param(_dane(produkcja="100000", dochod="1000.04"), "100.00", "29900.00", None, id="R20"),
    pytest.param(_dane(produkcja="100000", dochod="1000.05"), "100.01", "29899.99", None, id="R21"),
    pytest.param(_dane(produkcja="100000", dochod="100000", dochod_z="0"), "0", "30000", None, id="R22"),
    pytest.param(
        _dane(produkcja="100000", dochod="29999", reszty=(_reszta(date(2024, 12, 31), "2000"),)),
        "2999.90",
        "29000.10",
        None,
        id="R23",
    ),
]


@pytest.mark.parametrize(("dane", "odliczenie", "dalej", "zapis"), PRZYKLADY)
def test_przyklady_odliczenia_prototyp(
    przepisy: Przepisy, dane: DanePrototyp, odliczenie: str, dalej: str | None, zapis: str | None
) -> None:
    wynik = _licz(przepisy, dane)
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)
    if dalej is not None:
        assert wynik.kwota("do_przeniesienia.0").wartosc == Decimal(dalej)
    if zapis is not None:
        assert wynik.kwota("do_zapisu.0").wartosc == Decimal(zapis)


# R13: skala i liniowy liczą tak samo, bo obie wiersze wybierają tę samą regułę.
def test_r13_liniowy_liczy_jak_skala(przepisy: Przepisy) -> None:
    dane = _dane(produkcja="80000", wprowadzenie="20000")
    assert _licz(przepisy, dane, cechy=JDG_LINIOWY).kwota("odliczenie").wartosc == Decimal("30000")


# R8: z 2024 r. zostaje 15 000 zł, bo z rocznika 25 000 zł odliczono 10 000 zł po bieżącym roku.
def test_r8_reszta_zostaje_15000(przepisy: Przepisy) -> None:
    dane = _dane(produkcja="100000", dochod="400000", reszty=(_reszta(date(2024, 12, 31), "25000"),))
    wynik = _licz(przepisy, dane)
    assert wynik.kwota("reszta.0").wartosc - wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("15000")


# R23: reszta z 2024 r. idzie pierwsza, bo dochód nie pokrywa kwoty roku, a bieżąca dostaje resztę limitu.
def test_r23_reszta_pierwsza_gdy_dochod_nizszy(przepisy: Przepisy) -> None:
    dane = _dane(produkcja="100000", dochod="29999", reszty=(_reszta(date(2024, 12, 31), "2000"),))
    wynik = _licz(przepisy, dane)
    assert wynik.kwota("odliczenie_reszty.0").wartosc == Decimal("2000")
    assert wynik.kwota("odliczenie_roku.0").wartosc == Decimal("999.90")


# R17: przed 1.04.2026 nie ma reguły, więc program odmawia i nie liczy.
def test_r17_przed_poczatkiem_przepisu_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane(produkcja="100000"), dzien=date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


# R14 do R16: formy, na których ulga nie przysługuje, odmawiają z kodem z tabeli wyboru.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(JDG_RYCZALT, "pit.ulga_nie_na_ryczalcie", id="R14-ryczalt"),
        pytest.param(SPOLKA_CYWILNA, "pit.ulga_u_wspolnika", id="R15-spolka-cywilna"),
        pytest.param(SPOLKA_CIT, "pit.ulga_nie_dla_spolki", id="R16-cit"),
        pytest.param(SPOLKA_CIT_ESTONSKI, "pit.ulga_nie_dla_spolki", id="R16-cit-estonski"),
    ],
)
def test_formy_bez_ulgi_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane(produkcja="100000"), cechy=cechy)
    assert blad.value.kod == kod


# R18: w 2027 r. wartości są te same, więc odliczenie 30 000 zł się nie zmienia.
def test_r18_wartosci_w_2027_bez_zmian(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(produkcja="80000", wprowadzenie="20000"), dzien=date(2027, 12, 31))
    assert wynik.kwota("odliczenie").wartosc == Decimal("30000")

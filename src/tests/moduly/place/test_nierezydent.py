"""Zryczałtowany podatek od wypłat dla osób z zagranicy: przykłady 3-01 do 3-07 i 3-11 do 3-20 z opisu kroku N06-place-3-3.

Wartości przepisane z przykładów. Reguły liczą na prawdziwym zbiorze przepisów, żeby stawki i progi szły z danych.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_nierezydent import DaneDywidendyNierezydenta, DaneRyczaltuNierezydenta
from eliczydlo.moduly.place.reguly_nierezydent import WYBOR_DYWIDENDY_NIEREZYDENTA, WYBOR_RYCZALTU_NIEREZYDENTA
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
WYPLATA_RYCZALTU = date(2027, 3, 15)
WYPLATA_DYWIDENDY = date(2027, 6, 15)


def _ryczalt(
    przychod: str,
    wyplata: date = WYPLATA_RYCZALTU,
    *,
    stawka_umowy: str | None = None,
    certyfikat: bool = True,
) -> Obliczenie:
    dane = DaneRyczaltuNierezydenta(
        przychod=Decimal(przychod),
        stawka_umowy=None if stawka_umowy is None else Decimal(stawka_umowy),
        certyfikat_uwzgledniany=certyfikat,
    )
    return policz(WYBOR_RYCZALTU_NIEREZYDENTA, dane, cechy=CECHY, na_dzien=wyplata, przepisy=PRZEPISY)


def _dywidenda(
    przychod: str,
    wyplata: date = WYPLATA_DYWIDENDY,
    *,
    stawka_umowy: str | None = None,
    certyfikat: bool = True,
    powiazany: bool | None = None,
    wyplacono_wczesniej: str = "0",
    opinia: bool = False,
) -> Obliczenie:
    dane = DaneDywidendyNierezydenta(
        przychod=Decimal(przychod),
        stawka_umowy=None if stawka_umowy is None else Decimal(stawka_umowy),
        certyfikat_uwzgledniany=certyfikat,
        powiazany=powiazany,
        wyplacono_wczesniej=Decimal(wyplacono_wczesniej),
        opinia_lub_oswiadczenie=opinia,
    )
    return policz(WYBOR_DYWIDENDY_NIEREZYDENTA, dane, cechy=CECHY, na_dzien=wyplata, przepisy=PRZEPISY)


def _odmowa(funkcja: Callable[[], Obliczenie]) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        funkcja()
    return blad.value


def test_3_01_podstawa_zaokraglona_w_dol_i_stawka_ustawowa() -> None:
    obliczenie = _ryczalt("4997.49")
    assert obliczenie.kwota("podstawa").wartosc == Decimal("4997")
    assert obliczenie.kwota("podatek").wartosc == Decimal("999")


def test_3_02_podstawa_polowa_grosza_zaokraglona_w_gore() -> None:
    obliczenie = _ryczalt("4996.50")
    assert obliczenie.kwota("podstawa").wartosc == Decimal("4997")
    assert obliczenie.kwota("podatek").wartosc == Decimal("999")


def test_3_03_stawka_z_umowy_nizsza_z_certyfikatem() -> None:
    obliczenie = _ryczalt("4970", stawka_umowy="0.05", certyfikat=True)
    assert obliczenie.kwota("stawka").wartosc == Decimal("0.05")
    assert obliczenie.kwota("podatek").wartosc == Decimal("249")


def test_3_04_stawka_z_umowy_wyzsza_od_ustawowej_daje_ustawowa() -> None:
    obliczenie = _ryczalt("1000", stawka_umowy="0.25", certyfikat=True)
    assert obliczenie.kwota("podatek").wartosc == Decimal("200")


def test_3_05_stawka_z_umowy_bez_certyfikatu_to_odmowa() -> None:
    blad = _odmowa(lambda: _ryczalt("1000", stawka_umowy="0.05", certyfikat=False))
    assert blad.kod == "place.brak_certyfikatu"
    assert blad.pole == "stawka_umowy"


def test_3_06_pierwszy_dzien_obowiazywania_stawki() -> None:
    obliczenie = _ryczalt("100", date(2025, 1, 9))
    assert obliczenie.kwota("podatek").wartosc == Decimal("20")


def test_3_06a_podstawa_z_groszami_w_2026_roku() -> None:
    obliczenie = _ryczalt("4997.49", date(2026, 2, 15))
    assert obliczenie.kwota("podatek").wartosc == Decimal("999")


def test_3_07_wyplata_przed_dniem_obowiazywania_to_brak_reguly() -> None:
    blad = _odmowa(lambda: _ryczalt("100", date(2025, 1, 8)))
    assert blad.kod == "przepisy.brak_reguly"


def test_3_11_dywidenda_bez_stawki_umowy_po_ustawowej_19_procent() -> None:
    obliczenie = _dywidenda("10000")
    assert obliczenie.kwota("podatek").wartosc == Decimal("1900")


def test_3_12_dywidenda_ze_stawka_umowy_5_procent() -> None:
    obliczenie = _dywidenda("10000", stawka_umowy="0.05")
    assert obliczenie.kwota("podatek").wartosc == Decimal("500")


def test_3_13_dywidenda_ze_stawka_bez_certyfikatu_to_odmowa() -> None:
    blad = _odmowa(lambda: _dywidenda("10000", stawka_umowy="0.05", certyfikat=False))
    assert blad.kod == "place.brak_certyfikatu"
    assert blad.pole == "stawka_umowy"


def test_3_14_nadwyzka_ponad_prog_powiazany_liczona_po_stawce_ustawowej() -> None:
    obliczenie = _dywidenda("300000", stawka_umowy="0.05", powiazany=True, wyplacono_wczesniej="1900000")
    assert obliczenie.kwota("nadwyzka").wartosc == Decimal("200000")
    assert obliczenie.kwota("podatek").wartosc == Decimal("43000")


def test_3_15_niepowiazany_albo_z_opinia_pomija_prog() -> None:
    niepowiazany = _dywidenda(
        "300000", stawka_umowy="0.05", powiazany=False, wyplacono_wczesniej="1900000",
    )
    z_opinia = _dywidenda(
        "300000", stawka_umowy="0.05", powiazany=True, wyplacono_wczesniej="1900000", opinia=True,
    )
    assert niepowiazany.kwota("podatek").wartosc == Decimal("15000")
    assert z_opinia.kwota("podatek").wartosc == Decimal("15000")


def test_3_16_przekroczony_prog_bez_odpowiedzi_o_powiazaniu_to_odmowa() -> None:
    blad = _odmowa(
        lambda: _dywidenda("300000", stawka_umowy="0.05", powiazany=None, wyplacono_wczesniej="1900000"),
    )
    assert blad.kod == "place.dywidenda_brak_powiazania"
    assert blad.pole == "powiazany"


def test_3_17_prog_rowny_granicy_nie_przekracza() -> None:
    obliczenie = _dywidenda("100000", stawka_umowy="0.05", powiazany=None, wyplacono_wczesniej="1900000")
    assert obliczenie.kwota("podatek").wartosc == Decimal("5000")


def test_3_18_stawka_umowy_zero_procent_daje_zero() -> None:
    obliczenie = _dywidenda("10000", stawka_umowy="0")
    assert obliczenie.kwota("podatek").wartosc == Decimal("0")


def test_3_19_wyplata_przed_1_kwietnia_2026_to_brak_reguly() -> None:
    blad = _odmowa(lambda: _dywidenda("10000", date(2026, 3, 31)))
    assert blad.kod == "przepisy.brak_reguly"


def test_3_20_dywidenda_z_umowy_5_procent_bez_pomniejszenia_liczy_2500() -> None:
    obliczenie = _dywidenda("50000", stawka_umowy="0.05")
    assert obliczenie.kwota("podatek").wartosc == Decimal("2500")

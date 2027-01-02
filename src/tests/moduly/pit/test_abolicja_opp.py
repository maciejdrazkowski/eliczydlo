"""Ulga abolicyjna i przekazanie 1,5 % na OPP: przykłady A01 do A12 i B01 do B10 z opisu kroku N01-4-13.

Kwoty są fikcyjne. Oczekiwane wartości są przepisane z przykładów planu, a nie wyliczone tym samym kodem.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zagranica_opp import DaneAbolicji, DaneOpp
from eliczydlo.moduly.pit.reguly_zagranica_opp import PRZEKAZANIE_OPP, ULGA_ABOLICYJNA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.wybor import Stan

DZIEN = date(2026, 12, 31)

SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
LINIOWY = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)
RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _ulga(
    przepisy: Przepisy,
    *,
    podatek: str,
    wylaczenie: str,
    zrodlo: bool = True,
    kraj: bool | None = False,
    praca: bool = False,
    cechy: Cechy = SKALA,
) -> Decimal:
    dane = DaneAbolicji(
        podatek_proporcjonalny=Decimal(podatek),
        podatek_z_wylaczeniem=Decimal(wylaczenie),
        zrodlo_objete=zrodlo,
        kraj_wylaczony=kraj,
        praca_poza_ladem=praca,
    )
    return policz(ULGA_ABOLICYJNA, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy).kwota("odliczenie").wartosc


def _opp(
    przepisy: Przepisy,
    *,
    podatek: str,
    wskazana: str | None = None,
    krs: str | None = "0000123456",
) -> Decimal:
    dane = DaneOpp(
        podatek_nalezny=Decimal(podatek),
        krs=krs,
        wskazana_kwota=None if wskazana is None else Decimal(wskazana),
    )
    return policz(PRZEKAZANIE_OPP, dane, cechy=SKALA, na_dzien=DZIEN, przepisy=przepisy).kwota("kwota").wartosc


def _odmowa(funkcja: Callable[[], object]) -> Odmowa:
    # Funkcja ma zgłosić odmowę, więc zwraca wyjątek do sprawdzenia kodu i pola.
    with pytest.raises(Odmowa) as wyjatek:
        funkcja()
    return wyjatek.value


# A01 do A03: odliczenie to różnica podatków, a limit 1360 zł działa tylko bez pracy poza lądem.
def test_a01_roznica_podatkow_1359(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="8641") == Decimal("1359.00")


def test_a02_roznica_rowna_limitowi_1360(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="8640") == Decimal("1360.00")


def test_a03_roznica_powyzej_limitu_jest_obcieta_do_1360(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="8639") == Decimal("1360.00")


def test_a04_praca_poza_ladem_bez_limitu(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="5000", praca=True) == Decimal("5000.00")


def test_a05_kraj_wylaczony_daje_zero(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="5000", kraj=True) == Decimal("0")


def test_a06_zrodlo_nieobjete_daje_zero(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="8000", zrodlo=False) == Decimal("0")


def test_a07_ujemna_roznica_daje_zero(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="8000", wylaczenie="9000") == Decimal("0")


def test_a08_podatek_liniowy_daje_1000(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000", wylaczenie="9000", cechy=LINIOWY) == Decimal("1000.00")


def test_a09_brak_odpowiedzi_o_kraju_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(lambda: _ulga(przepisy, podatek="10000", wylaczenie="9000", kraj=None))
    assert wyjatek.kod == "pit.abolicja_brak_kraju"
    assert wyjatek.pole == "kraj_wylaczony"


# A10 i A11: odliczenie nie jest zaokrąglane do groszy, art. 27g ust. 2 tego nie każe.
def test_a10_bez_zaokraglenia_1000_004(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000.004", wylaczenie="9000") == Decimal("1000.004")


def test_a11_bez_zaokraglenia_1000_005(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000.005", wylaczenie="9000") == Decimal("1000.005")


def test_a12_ryczalt_to_odmowa_i_dostepnosc_nieobslugiwana(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(lambda: _ulga(przepisy, podatek="10000", wylaczenie="9000", cechy=RYCZALT))
    assert wyjatek.kod == "pit.abolicja_ryczalt"
    assert ULGA_ABOLICYJNA.dostepnosc(RYCZALT, DZIEN).stan is Stan.NIEOBSLUGIWANE


# Dodatkowy przypadek poza planem: ułamkowa różnica ponad limit daje dokładnie limit, bez zaokrąglania.
def test_ulga_limit_obcina_ulamkowa_roznice_do_1360(przepisy: Przepisy) -> None:
    assert _ulga(przepisy, podatek="10000.005", wylaczenie="8639.01") == Decimal("1360")


def test_spolka_cywilna_bez_wspolnika_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(
        lambda: policz(
            ULGA_ABOLICYJNA,
            DaneAbolicji(Decimal("10000"), Decimal("9000"), True, False, False),
            cechy=SPOLKA_CYWILNA,
            na_dzien=DZIEN,
            przepisy=przepisy,
        )
    )
    assert wyjatek.kod == "pit.licz_dla_wspolnika"


# B01 do B03: 1,5 % podatku zaokrąglone w dół do dziesiątek groszy.
def test_b01_najwyzsza_kwota_150_00(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="10000") == Decimal("150.00")


def test_b02_w_dol_do_dziesiatek_groszy_49_90(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="3333") == Decimal("49.90")


def test_b03_zaokraglenie_50_01_do_50_00(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="3334") == Decimal("50.00")


def test_b04_wskazana_kwota_100(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="10000", wskazana="100") == Decimal("100.00")


@pytest.mark.parametrize(
    ("wskazana", "oczekiwana"),
    [("149", "149.00"), ("150", "150.00"), ("151", "150.00")],
)
def test_b05_wskazana_kwota_ograniczona_do_najwyzszej(przepisy: Przepisy, wskazana: str, oczekiwana: str) -> None:
    assert _opp(przepisy, podatek="10000", wskazana=wskazana) == Decimal(oczekiwana)


def test_b06_zerowy_podatek_daje_zero(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="0") == Decimal("0.00")


def test_b07_brak_krs_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(lambda: _opp(przepisy, podatek="10000", krs=None))
    assert wyjatek.kod == "pit.opp_brak_krs"
    assert wyjatek.pole == "krs"


def test_b08_wskazana_100_07_w_dol_do_100_00(przepisy: Przepisy) -> None:
    assert _opp(przepisy, podatek="10000", wskazana="100.07") == Decimal("100.00")


def test_b09_ryczalt_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(
        lambda: policz(
            PRZEKAZANIE_OPP,
            DaneOpp(Decimal("10000"), "0000123456", None),
            cechy=RYCZALT,
            na_dzien=DZIEN,
            przepisy=przepisy,
        )
    )
    assert wyjatek.kod == "pit.opp_ryczalt"


def test_b10_wskazana_ujemna_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(lambda: _opp(przepisy, podatek="10000", wskazana="-1"))
    assert wyjatek.kod == "pit.kwota_ujemna"
    assert wyjatek.pole == "wskazana_kwota"


def test_b11_ujemny_podatek_to_odmowa(przepisy: Przepisy) -> None:
    wyjatek = _odmowa(lambda: _opp(przepisy, podatek="-1", wskazana=None))
    assert wyjatek.kod == "pit.kwota_ujemna"
    assert wyjatek.pole == "podatek_nalezny"

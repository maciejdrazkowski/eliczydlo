"""Przykłady Y1 do Y9 zmniejszenia przychodu ryczałtu. Wartości są z opisu kroku N02-1-5 i liczone ręcznie z przepisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_przychod import DaneZmniejszenia
from eliczydlo.moduly.ryczalt.reguly_przychod import ZMNIEJSZENIE_PRZYCHODU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
DZIEN = date(2026, 12, 31)

JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
JDG_KPIR_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA_RYCZALT = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA_KPIR = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)


def _dane(
    zmniejszenie: str, przychod_punktu: str, przychod_innych: str, przychod_reszty: str | None = None
) -> DaneZmniejszenia:
    return DaneZmniejszenia(
        zmniejszenie=Decimal(zmniejszenie),
        przychod_punktu=Decimal(przychod_punktu),
        przychod_innych_punktow=Decimal(przychod_innych),
        przychod_punktu_reszty=None if przychod_reszty is None else Decimal(przychod_reszty),
    )


def _licz(dane: DaneZmniejszenia, cechy: Cechy = JDG_RYCZALT, dzien: date = DZIEN) -> Obliczenie:
    return policz(ZMNIEJSZENIE_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _wartosci(obliczenie: Obliczenie) -> tuple[Decimal, Decimal, Decimal]:
    return (
        obliczenie.kwota("z_punktu").wartosc,
        obliczenie.kwota("z_punktu_reszty").wartosc,
        obliczenie.kwota("do_przeniesienia").wartosc,
    )


@pytest.mark.parametrize(
    ("zmniejszenie", "z_punktu", "dalej"),
    [("999", "999", "0"), ("1000", "1000", "0"), ("1001", "1000", "1")],
)
def test_y1_zmniejszenie_mieści_się_w_punkcie_albo_przechodzi_reszta(
    zmniejszenie: str, z_punktu: str, dalej: str
) -> None:
    wynik = _licz(_dane(zmniejszenie, "1000", "0"))
    assert _wartosci(wynik) == (Decimal(z_punktu), Decimal("0"), Decimal(dalej))


def test_y2_bez_przychodu_w_punkcie_cala_kwota_przechodzi_dalej() -> None:
    wynik = _licz(_dane("300", "0", "0"))
    assert _wartosci(wynik) == (Decimal("0"), Decimal("0"), Decimal("300"))
    assert wynik.wyniki == ("z_punktu", "z_punktu_reszty", "do_przeniesienia")


def test_y3_inne_przychody_bez_punktu_reszty_odmawiaja() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane("300", "200", "800"))
    assert blad.value.kod == "ryczalt.zmniejszenie_inna_stawka"
    assert blad.value.pole == "przychod_punktu_reszty"


def test_y4_reszta_odejmowana_od_wskazanego_punktu() -> None:
    wynik = _licz(_dane("300", "200", "800", "800"))
    assert _wartosci(wynik) == (Decimal("200"), Decimal("100"), Decimal("0"))


def test_y5_reszta_wyczerpana_do_przychodu_punktu_reszty() -> None:
    wynik = _licz(_dane("300", "200", "50", "50"))
    assert _wartosci(wynik) == (Decimal("200"), Decimal("50"), Decimal("50"))


def test_y6_bez_innych_przychodow_reszta_przechodzi_dalej() -> None:
    wynik = _licz(_dane("300", "200", "0"))
    assert _wartosci(wynik) == (Decimal("200"), Decimal("0"), Decimal("100"))


# Reszta 100 wobec innych stawek: przy 1 zł cała spada do zera, a przy 101 zł brakuje wskazania stawki.
@pytest.mark.parametrize(
    ("przychod_innych", "przychod_reszty", "wynik"),
    [
        ("1", None, ("200", "1", "99")),
        ("100", None, ("200", "100", "0")),
        ("800", "100", ("200", "100", "0")),
    ],
)
def test_y10_reszta_pokryta_przez_inne_stawki(
    przychod_innych: str, przychod_reszty: str | None, wynik: tuple[str, str, str]
) -> None:
    obliczenie = _licz(_dane("300", "200", przychod_innych, przychod_reszty))
    assert _wartosci(obliczenie) == tuple(Decimal(x) for x in wynik)


@pytest.mark.parametrize(
    ("przychod_innych", "przychod_reszty"),
    [("101", None), ("800", "99")],
)
def test_y11_reszta_niepokryta_przez_wskazana_stawke_odmawia(przychod_innych: str, przychod_reszty: str | None) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane("300", "200", przychod_innych, przychod_reszty))
    assert blad.value.kod == "ryczalt.zmniejszenie_inna_stawka"
    assert blad.value.pole == "przychod_punktu_reszty"


def test_y7_zerowe_zmniejszenie_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane("0", "200", "0"))
    assert blad.value.kod == "ryczalt.kwota_niedodatnia"


def test_y8_ujemny_przychod_punktu_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane("300", "-1", "0"))
    assert blad.value.kod == "ryczalt.kwota_ujemna"


def test_y9_najstarszy_okres_31_01_2025_odejmuje_od_punktu() -> None:
    # Zmniejszenie 300 i przychód punktu 500, innych brak, więc odejmuje się od punktu cała kwota.
    wynik = _licz(_dane("300", "500", "0"), dzien=date(2025, 1, 31))
    assert _wartosci(wynik) == (Decimal("300"), Decimal("0"), Decimal("0"))


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (JDG_KPIR_SKALA, "ryczalt.inna_ksiega"),
        (SPOLKA_CYWILNA_RYCZALT, None),
        (SPOLKA_ZOO, "ryczalt.spolka_zoo"),
        (SPOLKA_CYWILNA_KPIR, "ryczalt.inna_ksiega"),
    ],
)
def test_wybor_zmniejszenia_wedlug_ksiegi_i_opodatkowania(cechy: Cechy, kod: str | None) -> None:
    dane = _dane("300", "500", "0")
    if kod is None:
        assert _wartosci(_licz(dane, cechy=cechy)) == (Decimal("300"), Decimal("0"), Decimal("0"))
        return
    with pytest.raises(Odmowa) as blad:
        _licz(dane, cechy=cechy)
    assert blad.value.kod == kod

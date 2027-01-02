"""Reguła utraty zwolnienia: przykłady U1 do U11 z opisu kroku, odmowy SSE od 2027 r. i ryczałtu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_inwestycje import PodstawaZwolnienia
from eliczydlo.moduly.pit.dane_inwestycje_utrata import DaneUtratyInwestycji
from eliczydlo.moduly.pit.reguly_inwestycje_utrata import KLUCZ_TERMINU, WYBOR_UTRATY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
WSPOLNIK_SKALA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    dzien: date,
    *,
    podstawa: PodstawaZwolnienia = PodstawaZwolnienia.PSI,
    kwartalne: bool = False,
    jedna: bool = True,
    podatek: str = "30000",
    pomoc: str = "80000",
    licznik: int = 1,
    mianownik: int = 1,
) -> DaneUtratyInwestycji:
    return DaneUtratyInwestycji(
        podstawa=podstawa,
        dzien_utraty=dzien,
        wplaty_kwartalne=kwartalne,
        jedna_decyzja_albo_osobne_ksiegi=jedna,
        podatek_niezaplacony=Decimal(podatek),
        max_pomoc=Decimal(pomoc),
        udzial_licznik=licznik,
        udzial_mianownik=mianownik,
    )


def _licz(dane: DaneUtratyInwestycji, cechy: Cechy, przepisy: Przepisy) -> Obliczenie:
    return policz(
        WYBOR_UTRATY,
        dane,
        cechy=cechy,
        na_dzien=date(dane.dzien_utraty.year, 12, 31),
        przepisy=przepisy,
    )


def _kwota_i_termin(obliczenie: Obliczenie) -> tuple[Decimal, date]:
    termin = obliczenie.termin(KLUCZ_TERMINU)
    assert termin is not None
    return obliczenie.kwota("do_zaplaty").wartosc, termin.dzien


# U1: utrata 10.05.2027, wpłaty miesięczne, okres czerwiec, termin 20.07.2027.
def test_u1_wplaty_miesieczne_dają_termin_20_lipca(przepisy: Przepisy) -> None:
    assert _kwota_i_termin(_licz(_dane(date(2027, 5, 10)), JDG_SKALA, przepisy)) == (
        Decimal("30000"),
        date(2027, 7, 20),
    )


# U2: ta sama utrata, wpłaty kwartalne; II kwartał zawiera czerwiec, więc termin ten sam.
def test_u2_wplaty_kwartalne_dają_ten_sam_termin(przepisy: Przepisy) -> None:
    assert _kwota_i_termin(_licz(_dane(date(2027, 5, 10), kwartalne=True), JDG_SKALA, przepisy)) == (
        Decimal("30000"),
        date(2027, 7, 20),
    )


# U3: więcej decyzji bez osobnych ksiąg, więc podatek liczy się z maksymalnej pomocy.
def test_u3_bez_osobnych_ksiag_liczy_sie_z_maksymalnej_pomocy(przepisy: Przepisy) -> None:
    dane = _dane(date(2027, 5, 10), jedna=False, pomoc="80000")
    assert _kwota_i_termin(_licz(dane, JDG_SKALA, przepisy)) == (Decimal("80000"), date(2027, 7, 20))


# U4: utrata 10.12.2027, zeznanie za 2027. Termin 30.04.2028 to niedziela, 1 i 3 maja wolne, 2 maja roboczy.
def test_u4_grudzien_liniowy_termin_zeznania(przepisy: Przepisy) -> None:
    assert _kwota_i_termin(_licz(_dane(date(2027, 12, 10)), JDG_LINIOWY, przepisy)) == (
        Decimal("30000"),
        date(2028, 5, 2),
    )


# U5: utrata 10.11.2027, w następnym miesiącu grudzień; zaliczka za grudzień płatna 20.01.2028.
def test_u5_listopad_zaliczka_na_grudzien(przepisy: Przepisy) -> None:
    assert _kwota_i_termin(_licz(_dane(date(2027, 11, 10)), JDG_SKALA, przepisy)) == (
        Decimal("30000"),
        date(2028, 1, 20),
    )


# U6: SSE utracone 31.12.2026, zeznanie za 2026 z terminem 30.04.2027 (piątek).
def test_u6_sse_utrata_31_grudnia_2026(przepisy: Przepisy) -> None:
    dane = _dane(date(2026, 12, 31), podstawa=PodstawaZwolnienia.SSE)
    assert _kwota_i_termin(_licz(dane, JDG_SKALA, przepisy)) == (Decimal("30000"), date(2027, 4, 30))


# U7: SSE utracone 1.01.2027; ust. 5b mówi już tylko o decyzji o wsparciu, więc odmowa.
def test_u7_sse_od_2027_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(date(2027, 1, 1), podstawa=PodstawaZwolnienia.SSE), JDG_SKALA, przepisy)
    assert blad.value.kod == "pit.sse_utrata_od_2027"
    assert blad.value.pole == "dzien_utraty"


# U8: ryczałt nie ma terminu zapłaty w ustawie, więc reguła odmawia.
def test_u8_ryczalt_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(date(2027, 5, 10)), JDG_RYCZALT, przepisy)
    assert blad.value.kod == "pit.inwestycja_utrata_ryczalt"


# U9: wspólnik 1/2, maksymalna pomoc 100,01 zł; 50,005 zł zaokrągla się w górę do 50,01 zł.
def test_u9_wspolnik_polowa_zaokragla_od_polowy(przepisy: Przepisy) -> None:
    dane = _dane(date(2027, 5, 10), jedna=False, pomoc="100.01", licznik=1, mianownik=2)
    assert _kwota_i_termin(_licz(dane, WSPOLNIK_SKALA, przepisy))[0] == Decimal("50.01")


# U10: wspólnik 2/5, maksymalna pomoc 100,01 zł; 40,004 zł zaokrągla się do 40,00 zł.
def test_u10_wspolnik_dwie_piąte_zaokragla_w_dol(przepisy: Przepisy) -> None:
    dane = _dane(date(2027, 5, 10), jedna=False, pomoc="100.01", licznik=2, mianownik=5)
    assert _kwota_i_termin(_licz(dane, WSPOLNIK_SKALA, przepisy))[0] == Decimal("40.00")


# U11: skala zamiast liniowego, ten sam termin zeznania co w U4.
def test_u11_grudzien_skala_termin_zeznania(przepisy: Przepisy) -> None:
    assert _kwota_i_termin(_licz(_dane(date(2027, 12, 10)), JDG_SKALA, przepisy)) == (
        Decimal("30000"),
        date(2028, 5, 2),
    )

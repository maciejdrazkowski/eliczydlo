"""Reguła roku podatkowego CIT na prawdziwych danych przepisu: granice art. 8, odmowy formy i funkcje czyste."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.cit.dane import DaneRokPodatkowy, RodzajRoku, pelne_miesiace, rozpoczete_miesiace
from eliczydlo.moduly.cit.reguly_rok import WYBOR_ROK_PODATKOWY
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_CIT_ZWOLNIONA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.ZWOLNIONY)
SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)


def _rok(cechy: Cechy, okres: Okres, rodzaj: RodzajRoku) -> None:
    policz(
        WYBOR_ROK_PODATKOWY,
        DaneRokPodatkowy(okres, rodzaj),
        cechy=cechy,
        na_dzien=okres.do,
        przepisy=wczytaj_przepisy(),
    )


# Wartości z art. 8 ustawy o CIT: rok zwykły to 12 miesięcy od 1. dnia do końca miesiąca.
@pytest.mark.parametrize(
    ("okres", "rozpoczete", "pelne"),
    [
        (Okres(date(2026, 3, 1), date(2026, 3, 31)), 1, 1),
        (Okres(date(2026, 3, 15), date(2026, 3, 20)), 1, 0),
        (Okres(date(2026, 3, 15), date(2026, 4, 14)), 2, 1),
        (Okres(date(2026, 3, 15), date(2027, 2, 28)), 12, 11),
        (Okres(date(2027, 1, 1), date(2027, 12, 31)), 12, 12),
    ],
)
def test_miesiace_rozpoczete_i_pelne(okres: Okres, rozpoczete: int, pelne: int) -> None:
    assert rozpoczete_miesiace(okres) == rozpoczete
    assert pelne_miesiace(okres) == pelne


def test_zwykly_rok_od_pierwszego_dnia_do_konca_miesiaca_przechodzi() -> None:
    _rok(SPOLKA_CIT, Okres(date(2027, 1, 1), date(2027, 12, 31)), RodzajRoku.ZWYKLY)


def test_zwykly_rok_nie_od_pierwszego_dnia_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CIT, Okres(date(2026, 3, 15), date(2027, 3, 14)), RodzajRoku.ZWYKLY)
    assert blad.value.kod == "cit.rok_podatkowy_niedozwolony"
    assert blad.value.pole == "okres"


def test_pierwszy_rok_do_dwunastu_miesiecy_przechodzi_do_konca_miesiaca() -> None:
    _rok(SPOLKA_CIT, Okres(date(2026, 3, 15), date(2027, 2, 28)), RodzajRoku.PIERWSZY)


def test_pierwszy_rok_bez_konca_miesiaca_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CIT, Okres(date(2026, 3, 15), date(2027, 3, 31)), RodzajRoku.PIERWSZY)
    assert blad.value.kod == "cit.rok_podatkowy_niedozwolony"


def test_pierwszy_dluzszy_niz_dwanascie_od_lipca_do_31_grudnia_przechodzi() -> None:
    _rok(SPOLKA_CIT, Okres(date(2026, 7, 1), date(2027, 12, 31)), RodzajRoku.PIERWSZY)


def test_pierwszy_dluzszy_niz_dwanascie_od_marca_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CIT, Okres(date(2026, 3, 1), date(2027, 12, 31)), RodzajRoku.PIERWSZY)
    assert blad.value.kod == "cit.rok_podatkowy_niedozwolony"


def test_skrocony_rok_do_dwunastu_miesiecy_przechodzi() -> None:
    _rok(SPOLKA_CIT, Okres(date(2026, 5, 1), date(2026, 12, 31)), RodzajRoku.SKROCONY)


def test_po_zmianie_dwanascie_miesiecy_przechodzi() -> None:
    _rok(SPOLKA_CIT, Okres(date(2026, 7, 1), date(2027, 6, 30)), RodzajRoku.PO_ZMIANIE)


def test_po_zmianie_mniej_niz_dwanascie_miesiecy_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CIT, Okres(date(2026, 7, 1), date(2027, 5, 31)), RodzajRoku.PO_ZMIANIE)
    assert blad.value.kod == "cit.rok_podatkowy_niedozwolony"


def test_po_zmianie_dwadziescia_cztery_miesiace_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CIT, Okres(date(2026, 7, 1), date(2028, 6, 30)), RodzajRoku.PO_ZMIANIE)
    assert blad.value.kod == "cit.rok_podatkowy_niedozwolony"


def test_jdg_dostaje_brak_formy_zamiast_roku() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(JDG, Okres(date(2027, 1, 1), date(2027, 12, 31)), RodzajRoku.ZWYKLY)
    assert blad.value.kod == "cit.nie_podatnik"


def test_spolka_cywilna_dostaje_brak_formy_zamiast_roku() -> None:
    with pytest.raises(Odmowa) as blad:
        _rok(SPOLKA_CYWILNA, Okres(date(2027, 1, 1), date(2027, 12, 31)), RodzajRoku.ZWYKLY)
    assert blad.value.kod == "cit.nie_podatnik"


def test_status_vat_nie_zmienia_wyniku_cit() -> None:
    _rok(SPOLKA_CIT_ZWOLNIONA, Okres(date(2027, 1, 1), date(2027, 12, 31)), RodzajRoku.ZWYKLY)


def test_spolka_na_estonskim_dostaje_regule_a_nie_brak() -> None:
    # Układ B: ryczałt od dochodów spółek liczy rok tak samo, a zeznanie wybiera profil w usłudze.
    _rok(SPOLKA_ESTONSKA, Okres(date(2027, 1, 1), date(2027, 12, 31)), RodzajRoku.ZWYKLY)

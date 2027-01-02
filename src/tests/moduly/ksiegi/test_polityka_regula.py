"""Przykłady 7.1 do 7.9 z opisu polityki rachunkowości: każdy punkt przyjęcia ma osobny test.

Wartości są przepisane z opisu kroku, a przepisy z tekstów w `przepisy/`. Wynik reguły sprawdzamy po ustaleniach.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.ksiegi.dane_polityka import DaneOstroznosci, DaneZmianyPolityki, KategoriaJednostki
from eliczydlo.moduly.ksiegi.reguly_polityka import WYBOR_OSTROZNOSC, WYBOR_ZMIANA_POLITYKI
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
ROK_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))

SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _zmiana(od: date, uchwala: date, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    dane = DaneZmianyPolityki(od=od, rok=ROK_2027, uchwala_data=uchwala)
    return policz(WYBOR_ZMIANA_POLITYKI, dane, cechy=cechy, na_dzien=od, przepisy=PRZEPISY)


def _ostroznosc(
    rezygnuje: bool,
    kategoria: KategoriaJednostki | None = None,
    cechy: Cechy = SPOLKA_ZOO,
) -> Obliczenie:
    dane = DaneOstroznosci(rezygnuje=rezygnuje, kategoria=kategoria)
    return policz(WYBOR_OSTROZNOSC, dane, cechy=cechy, na_dzien=date(2027, 1, 1), przepisy=PRZEPISY)


def test_7_1_zmiana_od_pierwszego_dnia_uchwala_przed_nim_nie_jest_po_poczatku() -> None:
    wynik = _zmiana(date(2027, 1, 1), date(2026, 12, 15))
    assert wynik.ustalenie("od_poczatku_roku").wartosc is True
    assert wynik.ustalenie("decyzja_po_poczatku").wartosc is False


def test_7_2_zmiana_od_pierwszego_dnia_uchwala_po_nim_dozwolona() -> None:
    wynik = _zmiana(date(2027, 1, 1), date(2027, 5, 20))
    assert wynik.ustalenie("decyzja_po_poczatku").wartosc is True


def test_7_3_zmiana_od_drugiego_stycznia_odmawia_polityka_od() -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(date(2027, 1, 2), date(2026, 12, 15))
    assert blad.value.kod == "ksiegi.polityka_od"
    assert blad.value.pole == "od"
    assert "01.01.2027" in blad.value.komunikat


def test_7_4_uchwala_w_pierwszym_dniu_roku_nie_jest_po_poczatku() -> None:
    wynik = _zmiana(date(2027, 1, 1), date(2027, 1, 1))
    assert wynik.ustalenie("decyzja_po_poczatku").wartosc is False


def test_7_5_zoo_rezygnuje_z_ostroznosci_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _ostroznosc(rezygnuje=True)
    assert blad.value.kod == "ksiegi.ostroznosc_wymagana"
    assert blad.value.pole == "rezygnuje"


def test_7_6_jdg_rezygnuje_bez_kategorii_jest_warunkowo() -> None:
    wynik = _ostroznosc(rezygnuje=True, cechy=JDG)
    assert wynik.ustalenie("warunkowo").wartosc is True


def test_7_7_spolka_cywilna_rezygnuje_mala_dozwolona_bez_warunku() -> None:
    wynik = _ostroznosc(rezygnuje=True, kategoria=KategoriaJednostki.MALA, cechy=SPOLKA_CYWILNA)
    assert wynik.ustalenie("warunkowo").wartosc is False


def test_7_8_jdg_rezygnuje_pozostala_jednostka_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _ostroznosc(rezygnuje=True, kategoria=KategoriaJednostki.POZOSTALA, cechy=JDG)
    assert blad.value.kod == "ksiegi.ostroznosc_wymagana"


def test_7_9_zoo_nie_rezygnuje_dozwolone() -> None:
    wynik = _ostroznosc(rezygnuje=False)
    assert wynik.ustalenie("warunkowo").wartosc is False


def test_zmiana_polityki_dla_firmy_z_kpir_nie_prowadzi_ksiag() -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(date(2027, 1, 1), date(2026, 12, 15), cechy=JDG_KPIR)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_ostroznosc_dla_firmy_z_kpir_nie_prowadzi_ksiag() -> None:
    with pytest.raises(Odmowa) as blad:
        _ostroznosc(rezygnuje=False, cechy=JDG_KPIR)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_zmiana_od_1_01_2026_dla_roku_przed_26_03_2026_przechodzi() -> None:
    # Przypadek z recenzji: rok 2026 zaczyna się przed 26.03.2026, więc reguła musi go znać od 2.11.2022.
    dane = DaneZmianyPolityki(
        od=date(2026, 1, 1), rok=Okres(date(2026, 1, 1), date(2026, 12, 31)), uchwala_data=date(2025, 12, 15),
    )
    wynik = policz(WYBOR_ZMIANA_POLITYKI, dane, cechy=SPOLKA_ZOO, na_dzien=date(2026, 1, 1), przepisy=PRZEPISY)
    assert wynik.ustalenie("od_poczatku_roku").wartosc is True
    assert wynik.ustalenie("decyzja_po_poczatku").wartosc is False

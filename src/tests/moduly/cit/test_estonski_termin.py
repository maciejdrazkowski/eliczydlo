"""Terminy ryczałtu od dochodów spółek: wartości z przykładów N09-4-1 wpisane na stałe, nie wyliczane tą samą funkcją."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_estonski import DaneTerminu, RodzajTerminu
from eliczydlo.moduly.cit.reguly_estonski_terminy import WYBOR_ESTONSKI_TERMIN
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)


def _termin(dane: DaneTerminu, cechy: Cechy = SPOLKA_ESTONSKA) -> date:
    obliczenie = policz(
        WYBOR_ESTONSKI_TERMIN,
        dane,
        cechy=cechy,
        na_dzien=dane.zdarzenie,
        przepisy=wczytaj_przepisy(),
    )
    for ustalenie in obliczenie.ustalenia:
        if ustalenie.klucz == "termin" and isinstance(ustalenie.wartosc, date):
            return ustalenie.wartosc
    raise AssertionError("Brak ustalenia termin.")


# Identyfikator to numer przykładu, a oczekiwany dzień jest wpisany na stałe, żeby test nie liczył sam siebie.
# Granica art. 28t ust. 3 dla rozdysponowania z 31.12.2027 (termin 31.03.2028): 012 dzień przed terminem skraca termin,
# 013 w dniu terminu go nie skraca, 014 dzień po terminie też nie.
@pytest.mark.parametrize(
    ("dane", "oczekiwany"),
    [
        pytest.param(DaneTerminu(RodzajTerminu.ZAWIADOMIENIE, date(2027, 1, 1), None), date(2027, 2, 1), id="001"),
        pytest.param(DaneTerminu(RodzajTerminu.ZAWIADOMIENIE, date(2028, 1, 1), None), date(2028, 1, 31), id="002"),
        pytest.param(DaneTerminu(RodzajTerminu.CIT8E, date(2027, 12, 31), None), date(2028, 3, 31), id="003"),
        pytest.param(DaneTerminu(RodzajTerminu.CIT8E, date(2027, 6, 30), None), date(2027, 9, 30), id="004"),
        pytest.param(DaneTerminu(RodzajTerminu.PODZIAL, date(2027, 12, 31), None), date(2028, 3, 31), id="005"),
        pytest.param(DaneTerminu(RodzajTerminu.NIEUJAWNIONE, date(2027, 12, 31), None), date(2028, 3, 31), id="006"),
        pytest.param(DaneTerminu(RodzajTerminu.JEDNORAZOWY, date(2027, 12, 31), None), date(2028, 3, 31), id="007"),
        pytest.param(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2027, 2, 10), None), date(2027, 3, 22), id="008"),
        pytest.param(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2027, 3, 31), None), date(2027, 4, 20), id="009"),
        pytest.param(DaneTerminu(RodzajTerminu.ZMIANA_WARTOSCI, date(2027, 3, 31), None), date(2027, 4, 20), id="010"),
        pytest.param(DaneTerminu(RodzajTerminu.ROZDYSPONOWANIE, date(2027, 12, 31), None), date(2028, 3, 31), id="011"),
        pytest.param(
            DaneTerminu(RodzajTerminu.ROZDYSPONOWANIE, date(2027, 12, 31), date(2028, 3, 30)),
            date(2028, 3, 29),
            id="012",
        ),
        pytest.param(
            DaneTerminu(RodzajTerminu.ROZDYSPONOWANIE, date(2027, 12, 31), date(2028, 3, 31)),
            date(2028, 3, 31),
            id="013",
        ),
        pytest.param(
            DaneTerminu(RodzajTerminu.ROZDYSPONOWANIE, date(2027, 12, 31), date(2028, 4, 1)),
            date(2028, 3, 31),
            id="014",
        ),
        pytest.param(DaneTerminu(RodzajTerminu.OSWIADCZENIE, date(2027, 1, 1), None), date(2027, 2, 1), id="015"),
        pytest.param(
            DaneTerminu(RodzajTerminu.ZMIANA_OSWIADCZENIA, date(2027, 5, 10), None), date(2027, 5, 24), id="016"
        ),
        pytest.param(
            DaneTerminu(RodzajTerminu.INFORMACJA_O_WSPOLNIKU, date(2027, 1, 31), None), date(2027, 3, 2), id="017"
        ),
        pytest.param(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2026, 3, 18), None), date(2026, 4, 20), id="018"),
        pytest.param(
            DaneTerminu(RodzajTerminu.ZMIANA_OSWIADCZENIA, date(2027, 5, 15), None), date(2027, 5, 31), id="020"
        ),
    ],
)
def test_termin_z_przykladu(dane: DaneTerminu, oczekiwany: date) -> None:
    assert _termin(dane) == oczekiwany


def test_dzien_przed_poczatkiem_przepisu_to_odmowa_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _termin(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2026, 3, 17), None))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_jdg_i_spolka_cywilna_nie_maja_terminu_ryczaltu() -> None:
    for cechy in (JDG, SPOLKA_CYWILNA):
        with pytest.raises(Odmowa) as blad:
            _termin(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2027, 3, 10), None), cechy)
        assert blad.value.kod == "cit.nie_podatnik"


def test_zdarzenie_przyspieszajace_przy_innym_rodzaju_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _termin(DaneTerminu(RodzajTerminu.MIESIECZNY, date(2027, 3, 1), date(2027, 3, 2)))


def test_wynagrodzenie_sektora_w_trzecim_kwartale_2026_i_2027() -> None:
    przepisy = wczytaj_przepisy()
    klucz = "cit.przecietne_wynagrodzenie_iii_kwartalu"
    assert przepisy.wartosc(klucz, date(2026, 6, 1)).wartosc == Decimal("8854.61")
    assert przepisy.wartosc(klucz, date(2027, 6, 1)).wartosc == Decimal("9386.28")


def test_sprawozdanie_przejsciowe_z_niedzieli_przechodzi_na_nastepny_dzien_roboczy() -> None:
    # 31.01.2027 to niedziela, więc termin upływa 1.02.2027. Dzień ustawowy zostaje widoczny obok.
    termin = wczytaj_przepisy().termin("cit.estonski_sprawozdanie_przejsciowe", date(2026, 12, 31))
    assert termin.dzien_ustawowy == date(2027, 1, 31)
    assert termin.dzien == date(2027, 2, 1)


def test_dzien_kursu_przy_wkladzie_to_pierwszy_dzien_roboczy_poprzedniego_miesiaca() -> None:
    # 1 lutego 2027 jest poniedziałkiem, a dzień kursu to pierwszy dzień roboczy miesiąca przed wniesieniem wkładu.
    termin = wczytaj_przepisy().termin("cit.estonski_wklad_dzien_kursu", date(2027, 3, 10))
    assert termin.dzien == date(2027, 2, 1)

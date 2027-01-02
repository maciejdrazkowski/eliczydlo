"""Tytuł ubezpieczeń i granica 26 lat: przykłady N-01 do N-05 i T-01 do T-25 z opisu kroku N06-place-1-4, T-26 do T-29 z recenzji r045.

Oczekiwane wartości są przepisane z opisu, a nie liczone kodem. Pola niewymienione w przykładzie mają wartości
zerowe, `False`, `BRAK` albo `None`.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane import TytulObcy
from eliczydlo.moduly.place.dane_tytul import DaneStudenta, DaneTytulu
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.reguly_student import WYBOR_STUDENTA
from eliczydlo.moduly.place.reguly_tytul import WYBOR_TYTULU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

BAZA = DaneTytulu(
    rodzaj=RodzajUmowy.UMOWA_ZLECENIA,
    wynagradzany=False,
    podstawa=Decimal("0"),
    wlasny_pracodawca=False,
    uczen_lub_student=False,
    umowa_uaktywniajaca=False,
    data_urodzenia=date(1990, 1, 1),
    prawo_do_emerytury=False,
    tytul_obcy=TytulObcy.BRAK,
    podstawa_innego_tytulu=None,
    dzialalnosc_ulgowa=False,
    dzialalnosc_wczesniejsza=None,
    dobrowolne_er=False,
    dobrowolne_chorobowe=False,
)

# Kolejność jak w opisie: emerytalne i rentowe, chorobowe, wypadkowe, zdrowotne, jak pracownik.
KLUCZE = ("emerytalne_rentowe", "chorobowe", "wypadkowe", "zdrowotne", "jak_pracownik")
OBOWIAZKOWE_JAK_PRACOWNIK = ("OBOWIAZKOWE", "OBOWIAZKOWE", True, True, True)
BRAK_ZDROWOTNE = ("BRAK", "BRAK", False, True, False)
OBOWIAZKOWE_ZDROWOTNE = ("OBOWIAZKOWE", "BRAK", True, True, False)
ZLECENIE_PRZED_DZIALALNOSCIA = replace(
    BAZA, podstawa=Decimal("5652"), tytul_obcy=TytulObcy.DZIALALNOSC, dzialalnosc_wczesniejsza=False,
)


def _tytul(dane: DaneTytulu, dzien: date, cechy: Cechy = JDG) -> tuple[object, ...]:
    obliczenie = policz(WYBOR_TYTULU, dane, cechy=cechy, na_dzien=dzien, przepisy=wczytaj())
    return tuple(obliczenie.ustalenie(klucz).wartosc for klucz in KLUCZE)


@pytest.mark.parametrize(
    ("dane", "dzien", "cechy", "oczekiwane"),
    [
        pytest.param(
            replace(BAZA, rodzaj=RodzajUmowy.UMOWA_O_PRACE, prawo_do_emerytury=True),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_JAK_PRACOWNIK, id="T-01",
        ),
        pytest.param(
            replace(
                BAZA, wlasny_pracodawca=True, uczen_lub_student=True, data_urodzenia=date(2003, 6, 1),
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_JAK_PRACOWNIK, id="T-02",
        ),
        pytest.param(
            replace(BAZA, rodzaj=RodzajUmowy.UMOWA_O_DZIELO),
            date(2026, 3, 31), JDG, ("BRAK", "BRAK", False, False, False), id="T-03",
        ),
        pytest.param(
            replace(BAZA, rodzaj=RodzajUmowy.UMOWA_O_DZIELO, wlasny_pracodawca=True),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_JAK_PRACOWNIK, id="T-04",
        ),
        pytest.param(
            replace(BAZA, rodzaj=RodzajUmowy.POWOLANIE, wynagradzany=True),
            date(2026, 3, 31), SPOLKA_ZOO, BRAK_ZDROWOTNE, id="T-05",
        ),
        pytest.param(
            replace(BAZA, dobrowolne_chorobowe=True),
            date(2026, 3, 31), JDG, ("OBOWIAZKOWE", "DOBROWOLNE", True, True, False), id="T-06",
        ),
        pytest.param(BAZA, date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-07"),
        pytest.param(
            replace(BAZA, uczen_lub_student=True, data_urodzenia=date(2000, 5, 20)),
            date(2026, 5, 19), JDG, ("BRAK", "BRAK", False, False, False), id="T-08",
        ),
        pytest.param(
            replace(BAZA, uczen_lub_student=True, data_urodzenia=date(2000, 5, 20)),
            date(2026, 5, 20), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-09",
        ),
        pytest.param(
            replace(BAZA, uczen_lub_student=True, data_urodzenia=date(2000, 5, 20)),
            date(2026, 5, 21), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-10",
        ),
        pytest.param(
            replace(
                BAZA, prawo_do_emerytury=True, tytul_obcy=TytulObcy.ETAT,
                podstawa_innego_tytulu=Decimal("4806"),
            ),
            date(2026, 3, 31), JDG, BRAK_ZDROWOTNE, id="T-11",
        ),
        pytest.param(
            replace(
                BAZA, prawo_do_emerytury=True, tytul_obcy=TytulObcy.ETAT,
                podstawa_innego_tytulu=Decimal("4805"),
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-12",
        ),
        pytest.param(
            replace(
                BAZA, prawo_do_emerytury=True, tytul_obcy=TytulObcy.ETAT,
                podstawa_innego_tytulu=Decimal("4807"), dobrowolne_er=True, dobrowolne_chorobowe=True,
            ),
            date(2026, 3, 31), JDG, ("DOBROWOLNE", "BRAK", True, True, False), id="T-13",
        ),
        pytest.param(
            replace(
                BAZA, tytul_obcy=TytulObcy.WCZESNIEJSZE_ZLECENIE, podstawa_innego_tytulu=Decimal("4900"),
            ),
            date(2026, 12, 31), JDG, BRAK_ZDROWOTNE, id="T-14",
        ),
        pytest.param(
            replace(
                BAZA, tytul_obcy=TytulObcy.WCZESNIEJSZE_ZLECENIE, podstawa_innego_tytulu=Decimal("4900"),
            ),
            date(2027, 1, 1), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-15",
        ),
        pytest.param(ZLECENIE_PRZED_DZIALALNOSCIA, date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-16"),
        pytest.param(
            replace(BAZA, tytul_obcy=TytulObcy.ZASILEK_MACIERZYNSKI),
            date(2026, 3, 31), JDG, BRAK_ZDROWOTNE, id="T-17",
        ),
        pytest.param(
            replace(ZLECENIE_PRZED_DZIALALNOSCIA, podstawa=Decimal("5651")),
            date(2026, 3, 31), JDG, BRAK_ZDROWOTNE, id="T-19",
        ),
        pytest.param(
            replace(ZLECENIE_PRZED_DZIALALNOSCIA, podstawa=Decimal("5653")),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-20",
        ),
        pytest.param(
            replace(ZLECENIE_PRZED_DZIALALNOSCIA, dzialalnosc_wczesniejsza=True),
            date(2026, 3, 31), JDG, BRAK_ZDROWOTNE, id="T-21",
        ),
        pytest.param(
            replace(
                BAZA, tytul_obcy=TytulObcy.DZIALALNOSC, dzialalnosc_ulgowa=True,
                podstawa_innego_tytulu=Decimal("1441.80"),
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-23",
        ),
        pytest.param(
            replace(
                BAZA, tytul_obcy=TytulObcy.DZIALALNOSC, dzialalnosc_ulgowa=True,
                podstawa_innego_tytulu=Decimal("4806"),
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-24",
        ),
        pytest.param(
            replace(
                BAZA, uczen_lub_student=True, umowa_uaktywniajaca=True, data_urodzenia=date(2000, 5, 20),
            ),
            date(2026, 5, 19), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-25",
        ),
        pytest.param(
            replace(
                BAZA, podstawa=Decimal("6000"), tytul_obcy=TytulObcy.DZIALALNOSC, dzialalnosc_ulgowa=True,
                podstawa_innego_tytulu=Decimal("5000"),
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-26",
        ),
        pytest.param(
            replace(
                BAZA, podstawa=Decimal("6000"), tytul_obcy=TytulObcy.DZIALALNOSC, dzialalnosc_ulgowa=True,
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-27",
        ),
        pytest.param(
            replace(BAZA, prawo_do_emerytury=True, tytul_obcy=TytulObcy.DZIALALNOSC, podstawa=Decimal("3000")),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-28",
        ),
        pytest.param(
            replace(
                BAZA, prawo_do_emerytury=True, tytul_obcy=TytulObcy.DZIALALNOSC, podstawa=Decimal("5652"),
                dzialalnosc_wczesniejsza=True,
            ),
            date(2026, 3, 31), JDG, OBOWIAZKOWE_ZDROWOTNE, id="T-29",
        ),
    ],
)
def test_tytul_ubezpieczen_przyklady(
    dane: DaneTytulu, dzien: date, cechy: Cechy, oczekiwane: tuple[object, ...],
) -> None:
    assert _tytul(dane, dzien, cechy) == oczekiwane


def test_t18_etat_bez_podstawy_innego_tytulu_odmawia() -> None:
    dane = replace(BAZA, tytul_obcy=TytulObcy.ETAT, podstawa_innego_tytulu=None)
    with pytest.raises(Odmowa) as blad:
        _tytul(dane, date(2026, 3, 31))
    assert blad.value.kod == "place.brak_podstawy_innego_tytulu"


def test_t22_dzialalnosc_bez_kolejnosci_tytulow_odmawia() -> None:
    dane = replace(ZLECENIE_PRZED_DZIALALNOSCIA, dzialalnosc_wczesniejsza=None)
    with pytest.raises(Odmowa) as blad:
        _tytul(dane, date(2026, 3, 31))
    assert blad.value.kod == "place.brak_kolejnosci_tytulow"


@pytest.mark.parametrize(
    ("urodzony", "dzien", "oczekiwany"),
    [
        pytest.param(date(2000, 5, 20), date(2026, 5, 19), True, id="N-01"),
        pytest.param(date(2000, 5, 20), date(2026, 5, 20), False, id="N-02"),
        pytest.param(date(2000, 5, 20), date(2026, 5, 21), False, id="N-03"),
        pytest.param(date(2000, 2, 29), date(2026, 2, 27), True, id="N-04"),
        pytest.param(date(2000, 2, 29), date(2026, 2, 28), False, id="N-05"),
    ],
)
def test_granica_26_lat_przyklady(urodzony: date, dzien: date, oczekiwany: bool) -> None:
    obliczenie = policz(
        WYBOR_STUDENTA,
        DaneStudenta(data_urodzenia=urodzony, dzien=dzien),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=wczytaj(),
    )
    assert obliczenie.ustalenie("student_do_26").wartosc is oczekiwany

"""Koszt podatkowy płac: przykłady z tabeli kosztu płac, PIT i CIT.

Oczekiwane wartości są przepisane z przykładów, a nie liczone usługą. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_koszt_plac import DaneKosztuPlac, RodzajKosztuPlac
from eliczydlo.moduly.place.reguly_koszt_plac import WYBOR_KOSZT_PLAC
from eliczydlo.moduly.place.usluga_koszt_plac import koszt_plac
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_LINIOWY_KSIEGI = Cechy(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY
)
SPOLKA_ZOO_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_ZOO_ESTONSKI = Cechy(
    Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY
)

MAJ_2027 = Okres.miesiac(2027, 5)
SZEST_TYSIECY = Decimal("6000")
KLUCZ_DZIEN = "dzien_kosztu"


def _dane(
    rodzaj: RodzajKosztuPlac,
    *,
    kwota: Decimal = SZEST_TYSIECY,
    termin: date | None = None,
    zaplacono: date | None = None,
    dowod: date | None = None,
) -> DaneKosztuPlac:
    return DaneKosztuPlac(rodzaj=rodzaj, kwota=kwota, termin=termin, zaplacono=zaplacono, dzien_dowodu=dowod)


def _licz(d: DaneKosztuPlac, cechy: Cechy = JDG_SKALA, miesiac: Okres = MAJ_2027) -> Obliczenie:
    return policz(WYBOR_KOSZT_PLAC, d, cechy=cechy, na_dzien=miesiac.do, przepisy=PrzepisyTestowe())


def _dzien(o: Obliczenie) -> date | None:
    wartosci = [u.wartosc for u in o.ustalenia if u.klucz == KLUCZ_DZIEN]
    if not wartosci:
        return None
    dzien = wartosci[0]
    assert isinstance(dzien, date)
    return dzien


NALEZNOSC = RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA
SKLADKI = RodzajKosztuPlac.SKLADKI_PLATNIKA_PRACOWNIK
PPK = RodzajKosztuPlac.PPK
ZLECENIE = RodzajKosztuPlac.ZLECENIE
ZARZAD = RodzajKosztuPlac.WYNAGRODZENIE_ZARZADU
SKLADKI_ZLECENIE = RodzajKosztuPlac.SKLADKI_PLATNIKA_ZLECENIE

# Kolejność jak w przykładach: numer, dane, cechy, miesiąc, dzień kosztu, koszt, poza kosztami.
PRZYKLADY = [
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 9)), JDG_SKALA, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="1-wynagrodzenie-przed-terminem",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)), JDG_SKALA, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="2-wynagrodzenie-w-terminie",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 11)), JDG_SKALA, MAJ_2027,
        date(2027, 6, 11), SZEST_TYSIECY, Decimal(0), id="3-wynagrodzenie-po-terminie",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=None), JDG_SKALA, MAJ_2027,
        None, Decimal(0), SZEST_TYSIECY, id="4-wynagrodzenie-niezaplacone",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 21), zaplacono=date(2027, 6, 21)), JDG_LINIOWY_KSIEGI, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="5-jdg-liniowy-skladki-w-terminie",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 21), zaplacono=date(2027, 6, 22)), JDG_LINIOWY_KSIEGI, MAJ_2027,
        date(2027, 6, 22), SZEST_TYSIECY, Decimal(0), id="6-jdg-liniowy-skladki-po-terminie",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 20), zaplacono=None), SPOLKA_CYWILNA_KPIR, MAJ_2027,
        None, Decimal(0), SZEST_TYSIECY, id="7-spolka-cywilna-skladki-niezaplacone",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 15), zaplacono=date(2027, 6, 15)), SPOLKA_ZOO_CIT, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="8a-spolka-zoo-cit-skladki-w-terminie",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 15), zaplacono=date(2027, 6, 16)), SPOLKA_ZOO_CIT, MAJ_2027,
        date(2027, 6, 16), SZEST_TYSIECY, Decimal(0), id="8b-spolka-zoo-cit-skladki-po-terminie",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 6, 15), zaplacono=None), SPOLKA_ZOO_CIT, MAJ_2027,
        None, Decimal(0), SZEST_TYSIECY, id="8c-spolka-zoo-cit-skladki-niezaplacone",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)), SPOLKA_ZOO_CIT, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="9a-spolka-zoo-cit-wynagrodzenie-w-terminie",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 11)), SPOLKA_ZOO_CIT, MAJ_2027,
        date(2027, 6, 11), SZEST_TYSIECY, Decimal(0), id="9b-spolka-zoo-cit-wynagrodzenie-po-terminie",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 5, 31), zaplacono=date(2027, 5, 28)), JDG_SKALA, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="10-zlecenie-zaplata-przed-rachunkiem",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 5, 31), zaplacono=date(2027, 6, 5)), JDG_SKALA, MAJ_2027,
        date(2027, 6, 5), SZEST_TYSIECY, Decimal(0), id="11-zlecenie-zaplata-po-rachunku",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 5, 31), zaplacono=None), JDG_SKALA, MAJ_2027,
        None, Decimal(0), SZEST_TYSIECY, id="12-zlecenie-niezaplacone",
    ),
    pytest.param(
        _dane(SKLADKI_ZLECENIE, zaplacono=date(2027, 6, 15)), JDG_SKALA, MAJ_2027,
        date(2027, 6, 15), SZEST_TYSIECY, Decimal(0), id="13-skladki-zlecenia-w-dniu-zaplaty",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 5, 31), zaplacono=date(2027, 5, 31)), SPOLKA_ZOO_CIT, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="14-cit-zlecenie-rachunek-i-zaplata-tego-samego-dnia",
    ),
    pytest.param(
        _dane(NALEZNOSC, kwota=Decimal("-6000"), termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)),
        JDG_SKALA, MAJ_2027, date(2027, 5, 31), Decimal("-6000"), Decimal(0), id="16-storno-wynagrodzenia",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=date(2027, 6, 14)), JDG_SKALA,
        MAJ_2027, date(2027, 5, 31), Decimal(300), Decimal(0), id="22a-ppk-przed-terminem",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=date(2027, 6, 15)), JDG_SKALA,
        MAJ_2027, date(2027, 5, 31), Decimal(300), Decimal(0), id="22b-ppk-w-terminie",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=date(2027, 6, 16)), JDG_SKALA,
        MAJ_2027, date(2027, 6, 16), Decimal(300), Decimal(0), id="22c-ppk-po-terminie",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=None), JDG_SKALA, MAJ_2027,
        None, Decimal(0), Decimal(300), id="22d-ppk-niezaplacone",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=date(2027, 6, 15)), SPOLKA_ZOO_CIT,
        MAJ_2027, date(2027, 5, 31), Decimal(300), Decimal(0), id="23a-spolka-zoo-cit-ppk-w-terminie",
    ),
    pytest.param(
        _dane(PPK, kwota=Decimal(300), termin=date(2027, 6, 15), zaplacono=date(2027, 6, 16)), SPOLKA_ZOO_CIT,
        MAJ_2027, date(2027, 6, 16), Decimal(300), Decimal(0), id="23b-spolka-zoo-cit-ppk-po-terminie",
    ),
    pytest.param(
        _dane(ZARZAD, kwota=Decimal(8000), dowod=date(2027, 5, 31), zaplacono=date(2027, 6, 10)),
        SPOLKA_ZOO_CIT, MAJ_2027, date(2027, 6, 10), Decimal(8000), Decimal(0), id="24a-zarzad-wyplata-pozniej",
    ),
    pytest.param(
        _dane(ZARZAD, kwota=Decimal(8000), dowod=date(2027, 5, 31), zaplacono=date(2027, 5, 28)),
        SPOLKA_ZOO_CIT, MAJ_2027, date(2027, 5, 31), Decimal(8000), Decimal(0),
        id="24b-zarzad-wyplata-przed-rachunkiem",
    ),
    pytest.param(
        _dane(ZARZAD, kwota=Decimal(8000), dowod=date(2027, 5, 31), zaplacono=None), SPOLKA_ZOO_CIT, MAJ_2027,
        None, Decimal(0), Decimal(8000), id="24c-zarzad-niezaplacone",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 2, 5), zaplacono=date(2027, 1, 31)), JDG_SKALA,
        Okres.miesiac(2027, 1), date(2027, 2, 5), SZEST_TYSIECY, Decimal(0),
        id="25-zlecenie-rachunek-po-zaplacie",
    ),
    pytest.param(
        _dane(ZLECENIE, dowod=date(2027, 6, 2), zaplacono=date(2027, 5, 31)), JDG_SKALA, MAJ_2027,
        date(2027, 6, 2), SZEST_TYSIECY, Decimal(0), id="26-zlecenie-rachunek-w-czerwcu",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 7, 20), zaplacono=date(2027, 7, 20)), JDG_SKALA, MAJ_2027,
        date(2027, 5, 31), SZEST_TYSIECY, Decimal(0), id="28a-skladki-za-maj-w-terminie",
    ),
    pytest.param(
        _dane(SKLADKI, termin=date(2027, 7, 20), zaplacono=date(2027, 7, 21)), JDG_SKALA, MAJ_2027,
        date(2027, 7, 21), SZEST_TYSIECY, Decimal(0), id="28b-skladki-za-maj-po-terminie",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2025, 2, 10), zaplacono=date(2025, 2, 10)), JDG_SKALA,
        Okres.miesiac(2025, 1), date(2025, 1, 31), SZEST_TYSIECY, Decimal(0), id="19-jdg-styczen-2025",
    ),
    pytest.param(
        _dane(NALEZNOSC, termin=date(2026, 4, 10), zaplacono=date(2026, 4, 10)), SPOLKA_ZOO_CIT,
        Okres.miesiac(2026, 3), date(2026, 3, 31), SZEST_TYSIECY, Decimal(0),
        id="21a-cit-marzec-2026",
    ),
]


@pytest.mark.parametrize(
    ("dane", "cechy", "miesiac", "dzien", "koszt", "poza"),
    PRZYKLADY,
)
def test_przyklad_dzien_kosztu_i_kwoty(
    dane: DaneKosztuPlac,
    cechy: Cechy,
    miesiac: Okres,
    dzien: date | None,
    koszt: Decimal,
    poza: Decimal,
) -> None:
    o = _licz(dane, cechy, miesiac)
    assert _dzien(o) == dzien
    assert o.kwota("koszt").wartosc == koszt
    assert o.kwota("poza_kosztami").wartosc == poza


def test_przyklad_21b_cit_przed_18_marca_2026_odmowa() -> None:
    # Luty 2026 jest przed przepisami CIT z 18 marca 2026 r., więc program odmawia przed wyliczeniem kosztu.
    dane = _dane(NALEZNOSC, termin=date(2026, 3, 10), zaplacono=date(2026, 3, 10))
    with pytest.raises(Odmowa) as blad:
        _licz(dane, SPOLKA_ZOO_CIT, Okres.miesiac(2026, 2))
    assert blad.value.kod == "place.koszt_plac_cit_dawny"


@pytest.mark.parametrize(
    ("numer", "dane", "cechy", "miesiac", "kod"),
    [
        pytest.param(
            15, _dane(ZLECENIE, dowod=None, zaplacono=date(2027, 5, 31)), JDG_SKALA, MAJ_2027,
            "place.brak_dnia_dowodu", id="15-zlecenie-bez-dnia-dowodu",
        ),
        pytest.param(
            17, _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)), JDG_RYCZALT, MAJ_2027,
            "place.koszt_nie_dotyczy_ryczaltu", id="17a-jdg-ryczalt",
        ),
        pytest.param(
            17, _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)), SPOLKA_CYWILNA_EWIDENCJA,
            MAJ_2027, "place.koszt_nie_dotyczy_ryczaltu", id="17b-spolka-cywilna-ewidencja",
        ),
        pytest.param(
            18, _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 10)), SPOLKA_ZOO_ESTONSKI,
            MAJ_2027, "place.koszt_nie_dotyczy_estonskiego", id="18-cit-estonski",
        ),
        pytest.param(
            20, _dane(NALEZNOSC, termin=date(2025, 1, 10), zaplacono=date(2025, 1, 10)), JDG_SKALA,
            Okres.miesiac(2024, 12), "przepisy.brak_reguly", id="20-grudzien-2024-przed-tabela",
        ),
        pytest.param(
            27, _dane(NALEZNOSC, termin=None, zaplacono=date(2027, 6, 10)), JDG_SKALA, MAJ_2027,
            "place.brak_terminu_kosztu", id="27-wynagrodzenie-bez-terminu",
        ),
    ],
)
def test_przyklad_odmowy(
    numer: int,
    dane: DaneKosztuPlac,
    cechy: Cechy,
    miesiac: Okres,
    kod: str,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(dane, cechy, miesiac)
    assert blad.value.kod == kod


def test_tabela_pokrywa_dwadziescia_zestawow_formy() -> None:
    dzien = date(2027, 5, 31)
    stany = [WYBOR_KOSZT_PLAC.dostepnosc(cechy, dzien).stan for cechy in DOPUSZCZALNE]
    assert len(stany) == 20
    assert stany.count(Stan.LICZY) == 14
    assert stany.count(Stan.NIE_DOTYCZY) == 6
    assert stany.count(Stan.NIEOBSLUGIWANE) == 0


@pytest.fixture
def k() -> Iterator[Kontekst]:
    polaczenie = sqlite3.connect(":memory:")
    yield kontekst_testowy(polaczenie)
    polaczenie.close()


def test_usluga_liczy_na_koniec_miesiaca_z_cechami_firmy(k: Kontekst) -> None:
    dane = _dane(NALEZNOSC, termin=date(2027, 6, 10), zaplacono=date(2027, 6, 9))
    o = koszt_plac(k, dane, MAJ_2027)
    assert _dzien(o) == date(2027, 5, 31)
    assert o.kwota("koszt").wartosc == SZEST_TYSIECY

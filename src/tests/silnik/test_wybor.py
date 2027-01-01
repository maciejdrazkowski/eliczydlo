"""Tabela wyboru: granice okien, odmowy z tabeli i dopasowanie cech."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Never

import pytest

from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.wybor import Brak, Dostepnosc, Gdy, Podmiot, Stan, Wiersz, Wybor

if TYPE_CHECKING:
    from eliczydlo.silnik.rachunek import Rachunek
    from eliczydlo.silnik.slad import Obliczenie

OD = date(2026, 1, 1)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


def _regula(r: Rachunek, d: Never) -> Obliczenie:
    raise AssertionError("testy tabeli nie liczą reguł")


def test_gdy_bez_wymiarow_pasuje_do_kazdego_z_20_zestawow():
    assert len(DOPUSZCZALNE) == 20
    assert all(Gdy().pasuje(cechy) for cechy in DOPUSZCZALNE)


def test_gdy_forma_jdg_pasuje_do_jdg_a_nie_do_spolki_zoo():
    gdy = Gdy(forma=(Forma.JDG,))

    assert gdy.pasuje(JDG_KPIR)
    assert not gdy.pasuje(SPOLKA_ZOO)


def test_dwa_pasujace_wiersze_daja_valueerror_z_cechami_i_dniem():
    with pytest.raises(ValueError, match=r"JDG.*01\.07\.2027"):
        Wybor(
            klucz="test.nakladanie",
            od=OD,
            wiersze=(
                Wiersz(Gdy(), _regula, Okno(OD, None)),
                Wiersz(Gdy(), _regula, Okno(date(2027, 7, 1), None)),
            ),
        )


def test_dziura_od_1_lipca_2027_daje_valueerror_z_cechami_i_dniem():
    with pytest.raises(ValueError, match=r"JDG.*01\.07\.2027"):
        Wybor(
            klucz="test.dziura",
            od=OD,
            wiersze=(Wiersz(Gdy(), _regula, Okno(OD, date(2027, 6, 30))),),
        )


def test_wiersz_sprzed_od_daje_valueerror_z_cechami_i_dniem():
    with pytest.raises(ValueError, match=r"JDG.*31\.12\.2025"):
        Wybor(
            klucz="test.sprzed_od",
            od=OD,
            wiersze=(Wiersz(Gdy(), _regula, Okno(date(2025, 12, 31), None)),),
        )


def test_dziura_na_dzien_od_daje_valueerror_z_cechami_i_dniem():
    with pytest.raises(ValueError, match=r"JDG.*01\.01\.2026"):
        Wybor(
            klucz="test.dziura_od",
            od=OD,
            wiersze=(Wiersz(Gdy(), _regula, Okno(date(2026, 2, 1), None)),),
        )


def test_granica_dzien_po_koncu_okna_i_poczatek_nastepnego_jest_poprawna():
    wybor = Wybor(
        klucz="test.granica",
        od=OD,
        wiersze=(
            Wiersz(Gdy(vat=(StatusVat.CZYNNY,)), _regula, Okno(OD, None)),
            Wiersz(Gdy(vat=(StatusVat.ZWOLNIONY,)), _regula, Okno(OD, date(2027, 6, 30))),
            Wiersz(Gdy(vat=(StatusVat.ZWOLNIONY,)), _regula, Okno(date(2027, 7, 1), None)),
        ),
    )
    zwolniona = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)

    assert wybor.dostepnosc(zwolniona, date(2027, 6, 30)) == Dostepnosc(Stan.LICZY, None)
    assert wybor.dostepnosc(zwolniona, date(2027, 7, 1)) == Dostepnosc(Stan.LICZY, None)


def test_brak_nie_dotyczy_oddaje_stan_i_opis_odmowy():
    przepis = Podstawa("test.eli/1", "art. 1")
    wybor = Wybor(
        klucz="test.brak",
        od=OD,
        wiersze=(
            Wiersz(Gdy(forma=(Forma.JDG,)), _regula, Okno(OD, None)),
            Brak(
                gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)),
                stan=Stan.NIE_DOTYCZY,
                kod="test.nie_dotyczy",
                komunikat="Ta forma nie ma tego wyboru.",
                co_dalej="Nic nie trzeba wpisywać.",
                okno=Okno(OD, None),
                przepisy=(przepis,),
            ),
        ),
    )

    wynik = wybor.dostepnosc(SPOLKA_ZOO, date(2026, 6, 1))

    assert wynik == Dostepnosc(
        Stan.NIE_DOTYCZY,
        OpisOdmowy(
            kod="test.nie_dotyczy",
            komunikat="Ta forma nie ma tego wyboru.",
            co_dalej="Nic nie trzeba wpisywać.",
            pole=None,
            przepisy=(przepis,),
        ),
    )


def test_dostepnosc_wiersza_liczy_bez_odmowy():
    wybor = Wybor(
        klucz="test.liczy",
        od=OD,
        wiersze=(Wiersz(Gdy(), _regula, Okno(OD, None)),),
    )

    assert wybor.dostepnosc(JDG_KPIR, date(2026, 6, 1)) == Dostepnosc(Stan.LICZY, None)


def test_dzien_przed_od_daje_odmowe_z_kodem_przepisy_brak_reguly():
    wybor = Wybor(
        klucz="test.przed_od",
        od=OD,
        wiersze=(Wiersz(Gdy(), _regula, Okno(OD, None)),),
    )

    with pytest.raises(Odmowa) as blad:
        wybor.dostepnosc(JDG_KPIR, date(2025, 12, 31))

    assert blad.value.kod == "przepisy.brak_reguly"


def test_wybor_dotyczy_wspolnika_sprawdza_zbior_wspolnika():
    # Tabela tylko dla wspólnika musi pokryć wspólnicze cechy, a nie cechy firmy.
    with pytest.raises(ValueError, match=r"SPOLKA_CYWILNA.*01\.07\.2027"):
        Wybor(
            klucz="test.wspolnik",
            od=OD,
            wiersze=(Wiersz(Gdy(), _regula, Okno(OD, date(2027, 6, 30))),),
            dotyczy=(Podmiot.WSPOLNIK,),
        )

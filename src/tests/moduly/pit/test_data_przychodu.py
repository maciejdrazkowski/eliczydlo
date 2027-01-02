"""Reguła `pit.data_przychodu` z art. 14 ust. 1c, 1e, 1h, 1i, 1j i ust. 3 pkt 1 PIT.

Każdy punkt kroku N01-1-10 ma test. Daty są policzone ręcznie z opisu, nie z kodu reguły.
"""

from __future__ import annotations

import dataclasses
from datetime import date

import pytest

from eliczydlo.moduly.pit.dane_data_przychodu import DanePrzychodu, RodzajPrzychodu
from eliczydlo.moduly.pit.podstawy import (
    PIT_14_1C,
    PIT_14_1E,
    PIT_14_1H,
    PIT_14_1I,
    PIT_14_1J,
    PIT_14_3A,
    PIT_14_3_1,
)
from eliczydlo.moduly.pit.reguly_data_przychodu import (
    DATA_PRZYCHODU,
    KOD_BRAK_DATY,
    KOD_BRAK_WYBORU,
    KOD_OKRES_DLUZSZY,
    dzien_przychodu,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, DOPUSZCZALNE_WSPOLNIKA, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

PRZEPISY = wczytaj()
DZIEN = date(2026, 6, 15)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
WSPOLNIK_SPOLKI_CYWILNEJ = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _dane(
    rodzaj: RodzajPrzychodu,
    *,
    wykonanie: date | None = None,
    faktura: date | None = None,
    zaplata: date | None = None,
    koniec: date | None = None,
    poprzedni: date | None = None,
    zaliczkowa: bool = False,
    kwartalny: bool = False,
    wybrano: bool | None = None,
) -> DanePrzychodu:
    return DanePrzychodu(
        rodzaj=rodzaj,
        data_wykonania=wykonanie,
        data_faktury=faktura,
        data_zaplaty=zaplata,
        koniec_okresu_rozliczeniowego=koniec,
        koniec_poprzedniego_okresu=poprzedni,
        faktura_zaliczkowa=zaliczkowa,
        okres_kwartalny=kwartalny,
        wybrano_date_wplaty=wybrano,
    )


def _licz(dane: DanePrzychodu, cechy: Cechy = JDG) -> Obliczenie:
    return policz(DATA_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien_przychodu(dane), przepisy=PRZEPISY)


def _odmowa(dane: DanePrzychodu) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    return blad.value


# Punkt 2: rodzaje i pola danych mają nazwy i kolejność z opisu kroku.
def test_rodzaje_przychodu_maja_nazwy_z_opisu() -> None:
    assert [rodzaj.name for rodzaj in RodzajPrzychodu] == [
        "RZECZ_PRAWO_USLUGA",
        "OKRES_ROZLICZENIOWY",
        "MEDIA",
        "INNY_PRZYCHOD",
        "WPLATA_NA_POCZET",
        "WPLATA_Z_KASY",
    ]


def test_dane_przychodu_maja_pola_w_kolejnosci_z_opisu() -> None:
    assert [pole.name for pole in dataclasses.fields(DanePrzychodu)] == [
        "rodzaj",
        "data_wykonania",
        "data_faktury",
        "data_zaplaty",
        "koniec_okresu_rozliczeniowego",
        "koniec_poprzedniego_okresu",
        "faktura_zaliczkowa",
        "okres_kwartalny",
        "wybrano_date_wplaty",
    ]


# Punkt 3: wybór obejmuje firmę i wspólnika spółki cywilnej, a spółka z o.o. dostaje brak podatnika.
@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_wybor_dla_firmy_odpowiada_na_kazdy_dopuszczalny_zestaw(cechy: Cechy) -> None:
    assert DATA_PRZYCHODU.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


@pytest.mark.parametrize("cechy", DOPUSZCZALNE_WSPOLNIKA)
def test_wybor_liczy_dla_wspolnika_spolki_cywilnej(cechy: Cechy) -> None:
    assert DATA_PRZYCHODU.dostepnosc(cechy, DZIEN).stan is Stan.LICZY


def test_wybor_liczy_dla_jdg_na_skali() -> None:
    assert DATA_PRZYCHODU.dostepnosc(JDG, DZIEN).stan is Stan.LICZY


def test_wybor_odmawia_spolce_zoo_brakiem_podatnika() -> None:
    dostepnosc = DATA_PRZYCHODU.dostepnosc(SPOLKA_ZOO, DZIEN)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "pit.podatnik_nie_osoba"


def test_regula_liczy_dla_wspolnika_bez_odmowy_dotyczy() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.INNY_PRZYCHOD, zaplata=date(2026, 5, 12)), WSPOLNIK_SPOLKI_CYWILNEJ)
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 5, 12)


# Punkt 4, art. 14 ust. 1c: najwcześniejsza z dat wykonania, faktury i zapłaty.
def test_1c_bierze_najwczesniejsza_z_dat() -> None:
    wynik = _licz(
        _dane(
            RodzajPrzychodu.RZECZ_PRAWO_USLUGA,
            wykonanie=date(2026, 3, 10),
            faktura=date(2026, 3, 5),
            zaplata=date(2026, 3, 20),
        )
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 3, 5)
    assert wynik.ustalenie("jest_przychodem").wartosc is True
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_1C,)


def test_1c_pomija_zaplate_z_wczesniejszego_miesiaca() -> None:
    # Zapłata 20 lutego jest wpłatą na poczet usługi z marca, więc przychód powstaje 10 marca.
    wynik = _licz(
        _dane(
            RodzajPrzychodu.RZECZ_PRAWO_USLUGA,
            wykonanie=date(2026, 3, 10),
            faktura=date(2026, 3, 12),
            zaplata=date(2026, 2, 20),
        )
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 3, 10)


def test_1c_pomija_fakture_zaliczkowa_z_wczesniejszego_okresu() -> None:
    wynik = _licz(
        _dane(
            RodzajPrzychodu.RZECZ_PRAWO_USLUGA,
            wykonanie=date(2026, 3, 10),
            faktura=date(2026, 2, 27),
            zaliczkowa=True,
        )
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 3, 10)


def test_1c_bierze_faktura_nie_zaliczkowa_z_wczesniejszego_okresu() -> None:
    wynik = _licz(
        _dane(
            RodzajPrzychodu.RZECZ_PRAWO_USLUGA,
            wykonanie=date(2026, 3, 10),
            faktura=date(2026, 2, 27),
            zaliczkowa=False,
        )
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 2, 27)


# Zapłata z lutego przy wykonaniu w marcu: okres miesięczny wyklucza ją, a kwartalny nie, bo oba w I kwartale.
@pytest.mark.parametrize(("kwartalny", "oczekiwana"), [(False, date(2026, 3, 10)), (True, date(2026, 2, 20))])
def test_1c_okres_kwartalny_zmienia_wykluczenie_zaplaty(kwartalny: bool, oczekiwana: date) -> None:
    wynik = _licz(
        _dane(
            RodzajPrzychodu.RZECZ_PRAWO_USLUGA,
            wykonanie=date(2026, 3, 10),
            zaplata=date(2026, 2, 20),
            kwartalny=kwartalny,
        )
    )
    assert wynik.ustalenie("data_przychodu").wartosc == oczekiwana


def test_1c_wykonanie_jest_wymagane() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.RZECZ_PRAWO_USLUGA, faktura=date(2026, 3, 5)))
    assert blad.kod == KOD_BRAK_DATY
    assert blad.pole == "data_wykonania"


# Punkt 4, art. 14 ust. 1e: ostatni dzień okresu, a odmowa, gdy od poprzedniego końca minął ponad rok.
def test_1e_przychod_w_ostatnim_dniu_okresu() -> None:
    wynik = _licz(
        _dane(RodzajPrzychodu.OKRES_ROZLICZENIOWY, koniec=date(2026, 3, 31), poprzedni=date(2026, 2, 28))
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 3, 31)
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_1E,)


def test_1e_dokladnie_rok_jest_dopuszczalny() -> None:
    wynik = _licz(
        _dane(RodzajPrzychodu.OKRES_ROZLICZENIOWY, koniec=date(2027, 3, 31), poprzedni=date(2026, 3, 31))
    )
    assert wynik.ustalenie("data_przychodu").wartosc == date(2027, 3, 31)


def test_1e_okres_dluzszy_niz_rok_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.OKRES_ROZLICZENIOWY, koniec=date(2027, 4, 1), poprzedni=date(2026, 3, 31)))
    assert blad.kod == KOD_OKRES_DLUZSZY
    assert blad.pole == "koniec_okresu_rozliczeniowego"
    assert blad.przepisy == (PIT_14_1E,)


def test_1e_koniec_okresu_jest_wymagany() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.OKRES_ROZLICZENIOWY))
    assert blad.kod == KOD_BRAK_DATY
    assert blad.pole == "koniec_okresu_rozliczeniowego"


# Punkt 4, art. 14 ust. 1h: ta sama reguła dla energii, cieplnej i gazu, z własną podstawą.
def test_1h_przychod_w_ostatnim_dniu_okresu_media() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.MEDIA, koniec=date(2026, 6, 30)))
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 6, 30)
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_1H,)


def test_1h_okres_dluzszy_niz_rok_odmawia_z_podstawa_1h() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.MEDIA, koniec=date(2027, 7, 1), poprzedni=date(2026, 6, 30)))
    assert blad.kod == KOD_OKRES_DLUZSZY
    assert blad.przepisy == (PIT_14_1H,)


# Punkt 4, art. 14 ust. 1i: dzień otrzymania zapłaty.
def test_1i_przychod_w_dniu_otrzymania_zaplaty() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.INNY_PRZYCHOD, zaplata=date(2026, 5, 12)))
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 5, 12)
    assert wynik.ustalenie("jest_przychodem").wartosc is True
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_1I,)


def test_1i_zaplata_jest_wymagana() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.INNY_PRZYCHOD))
    assert blad.kod == KOD_BRAK_DATY
    assert blad.pole == "data_zaplaty"


# Punkt 4, ust. 3 pkt 1: wpłata na poczet nie jest przychodem.
def test_wplata_na_poczet_nie_jest_przychodem() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.WPLATA_NA_POCZET, zaplata=date(2026, 5, 12)))
    assert wynik.ustalenie("jest_przychodem").wartosc is False
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 5, 12)
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_3_1,)


# Punkt 4, art. 14 ust. 1j: przy wyborze dzień wpłaty, bez wyboru jak wpłata na poczet.
def test_1j_z_wyborem_przychod_w_dniu_wplaty() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.WPLATA_Z_KASY, zaplata=date(2026, 5, 12), wybrano=True))
    assert wynik.ustalenie("jest_przychodem").wartosc is True
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 5, 12)
    assert wynik.ustalenie("wykazac_w_zeznaniu").wartosc is True
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_1J, PIT_14_3A)


def test_1j_bez_wyboru_jak_wplata_na_poczet() -> None:
    wynik = _licz(_dane(RodzajPrzychodu.WPLATA_Z_KASY, zaplata=date(2026, 5, 12), wybrano=False))
    assert wynik.ustalenie("jest_przychodem").wartosc is False
    assert wynik.ustalenie("data_przychodu").wartosc == date(2026, 5, 12)
    assert wynik.ustalenie("wykazac_w_zeznaniu").wartosc is False
    assert wynik.ustalenie("data_przychodu").przepisy == (PIT_14_3_1,)


def test_1j_brak_wyboru_odmawia() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.WPLATA_Z_KASY, zaplata=date(2026, 5, 12)))
    assert blad.kod == KOD_BRAK_WYBORU
    assert blad.pole == "wybrano_date_wplaty"


def test_1j_zaplata_jest_wymagana() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.WPLATA_Z_KASY, wybrano=True))
    assert blad.kod == KOD_BRAK_DATY
    assert blad.pole == "data_zaplaty"


# Punkt 9: komunikaty i „co dalej” są z tabeli kroku, słowo w słowo.
def test_komunikat_brak_daty_jest_z_tabeli() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.RZECZ_PRAWO_USLUGA))
    assert blad.komunikat == "Podaj datę potrzebną do ustalenia przychodu."
    assert blad.co_dalej == "Uzupełnij datę na dokumencie."


def test_komunikat_brak_wyboru_jest_z_tabeli() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.WPLATA_Z_KASY, zaplata=date(2026, 5, 12)))
    assert blad.komunikat == "Podaj, czy wpłaty z kasy są przychodem w dniu wpłaty."
    assert blad.co_dalej == "Uzupełnij wybór na ten rok."


def test_komunikat_okresu_dluzszego_niz_rok_jest_z_tabeli() -> None:
    blad = _odmowa(_dane(RodzajPrzychodu.OKRES_ROZLICZENIOWY, koniec=date(2027, 4, 1), poprzedni=date(2026, 3, 31)))
    assert blad.komunikat == "Okres rozliczeniowy nie może być dłuższy niż rok."
    assert blad.co_dalej == "Wpisz przychód na koniec pierwszego roku i osobno za resztę."

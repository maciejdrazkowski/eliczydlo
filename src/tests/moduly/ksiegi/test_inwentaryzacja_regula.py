"""Inwentaryzacja: metoda, częstotliwość, okno i odstąpienie, przykłady 1 do 21 z opisu kroku N08-2-2.

Wartości są przepisane z przykładów ręcznie, a nie liczone funkcją testowaną. Fakty LATA i termin czytamy z `przepisy/`.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import (
    DaneInwentaryzacji,
    DaneOdstapienia,
    Odstapienie,
    PowodInwentaryzacji,
    RodzajSkladnika,
)
from eliczydlo.moduly.ksiegi.podstawy import UOR_26_1, UOR_26_1_3, UOR_26_3_1, UOR_26_4
from eliczydlo.moduly.ksiegi.reguly_inwentaryzacja import WYBOR_INWENTARYZACJA, WYBOR_ODSTAPIENIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Domyślny dzień bilansowy i następny dzień bilansowy z przykładów.
KONIEC_2026 = date(2026, 12, 31)
NASTEPNY_2027 = date(2027, 12, 31)

# Cechy z przykładów: domyślna spółka z o.o. z księgami, JDG i s.c. z księgami oraz JDG na KPiR.
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.LINIOWY,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)
# Firma z KPiR nie prowadzi ksiąg rachunkowych, więc obie reguły odmawiają przez wiersz `Brak`.
JDG_KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _inwentaryzacja(
    rodzaj: RodzajSkladnika,
    powod: PowodInwentaryzacji,
    data_zdarzenia: date,
    *,
    nastepny: date = NASTEPNY_2027,
    poprzednia: date | None = None,
    niemozliwa: bool = False,
    cechy: Cechy = SPOLKA_ZOO,
) -> Obliczenie:
    dane = DaneInwentaryzacji(
        rodzaj=rodzaj,
        powod=powod,
        data_zdarzenia=data_zdarzenia,
        nastepny_dzien_bilansowy=nastepny,
        data_poprzedniej=poprzednia,
        metoda_podstawowa_niemozliwa=niemozliwa,
    )
    return policz(WYBOR_INWENTARYZACJA, dane, cechy=cechy, na_dzien=data_zdarzenia, przepisy=PRZEPISY)


def _odstapienie(
    powod: Odstapienie,
    *,
    umowa: bool = False,
    zawieszona: bool = False,
    odpisy: bool = False,
    cechy: Cechy = SPOLKA_ZOO,
) -> Obliczenie:
    dane = DaneOdstapienia(
        powod=powod,
        umowa_pisemna=umowa,
        zawieszona_caly_rok=zawieszona,
        odpisy_lub_inne_zdarzenia=odpisy,
    )
    return policz(WYBOR_ODSTAPIENIE, dane, cechy=cechy, na_dzien=KONIEC_2026, przepisy=PRZEPISY)


def test_przyklad_1_srodki_trwale_koniec_roku_spis_w_oknie() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.SRODKI_TRWALE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("metoda").wartosc == "SPIS"
    assert wynik.ustalenie("wymagana").wartosc is True
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2027, 1, 15)


def test_przyklad_2_gotowka_spis_na_dzien_bilansowy() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.GOTOWKA, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("metoda").wartosc == "SPIS"
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 12, 31)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 12, 31)
    # Dzień z art. 26 ust. 1, a brak okna z ust. 3 pkt 1, bo aktywa pieniężne są wyłączone z terminu.
    assert wynik.ustalenie("rozpocznij_od").przepisy == (UOR_26_1, UOR_26_3_1)
    assert wynik.ustalenie("zakoncz_do").przepisy == (UOR_26_1, UOR_26_3_1)


def test_przyklad_3_rachunek_bankowy_potwierdzenie_salda_bez_okna() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.RACHUNEK_BANKOWY, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("metoda").wartosc == "POTWIERDZENIE_SALDA"
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 12, 31)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 12, 31)
    # Dzień z art. 26 ust. 1, a brak okna z ust. 3 pkt 1, jak w przykładzie 002.
    assert wynik.ustalenie("rozpocznij_od").przepisy == (UOR_26_1, UOR_26_3_1)
    assert wynik.ustalenie("zakoncz_do").przepisy == (UOR_26_1, UOR_26_3_1)


def test_przyklad_4_naleznosc_potwierdzenie_salda_z_oknem() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.NALEZNOSC, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("metoda").wartosc == "POTWIERDZENIE_SALDA"
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2027, 1, 15)


def test_przyklad_5_publicznoprawne_weryfikacja_z_oknem() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.PUBLICZNOPRAWNE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("metoda").wartosc == "WERYFIKACJA"
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2027, 1, 15)


def test_przyklad_6_naleznosc_bez_mozliwosci_metody_podstawowej_weryfikacja() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.NALEZNOSC, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026, niemozliwa=True,
    )
    assert wynik.ustalenie("metoda").wartosc == "WERYFIKACJA"
    assert wynik.ustalenie("metoda").przepisy == (UOR_26_1_3,)
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2027, 1, 15)


def test_przyklad_7_zapasy_strzezone_granica_dwoch_lat_wymagana() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.ZAPASY_STRZEZONE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026,
        poprzednia=date(2025, 12, 30),
    )
    assert wynik.ustalenie("termin_kolejnej").wartosc == date(2027, 12, 30)
    assert wynik.ustalenie("wymagana").wartosc is True


def test_przyklad_8_zapasy_strzezone_spis_dokladnie_dwa_lata_temu_nie_wymagany() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.ZAPASY_STRZEZONE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026,
        poprzednia=date(2025, 12, 31),
    )
    assert wynik.ustalenie("termin_kolejnej").wartosc == date(2027, 12, 31)
    assert wynik.ustalenie("wymagana").wartosc is False


def test_przyklad_9_zapasy_strzezone_spis_na_poczatku_roku_nie_wymagany() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.ZAPASY_STRZEZONE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026,
        poprzednia=date(2026, 1, 1),
    )
    assert wynik.ustalenie("termin_kolejnej").wartosc == date(2028, 1, 1)
    assert wynik.ustalenie("wymagana").wartosc is False


def test_przyklad_10_zapasy_strzezone_bez_poprzedniej_wymagana() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.ZAPASY_STRZEZONE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026)
    assert wynik.ustalenie("wymagana").wartosc is True


def test_przyklad_11_nieruchomosc_cztery_lata_od_2022_wymagana() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.NIERUCHOMOSC, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026,
        poprzednia=date(2022, 12, 31),
    )
    assert wynik.ustalenie("termin_kolejnej").wartosc == date(2026, 12, 31)
    assert wynik.ustalenie("wymagana").wartosc is True


def test_przyklad_12_srodki_trwale_strzezone_cztery_lata_granica_nie_wymagana() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.SRODKI_TRWALE_STRZEZONE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026,
        poprzednia=date(2023, 12, 31),
    )
    assert wynik.ustalenie("termin_kolejnej").wartosc == date(2027, 12, 31)
    assert wynik.ustalenie("wymagana").wartosc is False


def test_przyklad_13_likwidacja_dzien_przed_bez_okna() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.ZAPASY, PowodInwentaryzacji.LIKWIDACJA, date(2026, 11, 15))
    assert wynik.ustalenie("dzien_inwentaryzacji").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("zakoncz_do").przepisy == (UOR_26_4,)


def test_przyklad_14_upadlosc_dzien_przed_bez_okna() -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.ZAPASY, PowodInwentaryzacji.UPADLOSC, date(2026, 11, 15))
    assert wynik.ustalenie("dzien_inwentaryzacji").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 11, 14)
    assert wynik.ustalenie("zakoncz_do").przepisy == (UOR_26_4,)


def test_przyklad_15_zakonczenie_dzialalnosci_dzien_zakonczenia() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.ZAPASY, PowodInwentaryzacji.ZAKONCZENIE_DZIALALNOSCI, date(2026, 11, 30),
    )
    assert wynik.ustalenie("dzien_inwentaryzacji").wartosc == date(2026, 11, 30)
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 11, 30)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 11, 30)
    # Bez okna przy zakończeniu działalności podstawa to art. 26 ust. 4, a nie ust. 3 pkt 1.
    assert wynik.ustalenie("rozpocznij_od").przepisy == (UOR_26_4,)
    assert wynik.ustalenie("zakoncz_do").przepisy == (UOR_26_4,)


def test_przyklad_16_srodki_trwale_koniec_polowy_roku_okno_od_kwietnia() -> None:
    wynik = _inwentaryzacja(
        RodzajSkladnika.SRODKI_TRWALE, PowodInwentaryzacji.KONIEC_ROKU, date(2026, 6, 30),
        nastepny=date(2027, 6, 30),
    )
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 4, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2026, 7, 15)


@pytest.mark.parametrize("cechy", [SPOLKA_ZOO, JDG, SPOLKA_CYWILNA])
def test_wszystkie_formy_z_ksiegami_dostaja_te_same_ustalenia(cechy: Cechy) -> None:
    wynik = _inwentaryzacja(RodzajSkladnika.SRODKI_TRWALE, PowodInwentaryzacji.KONIEC_ROKU, KONIEC_2026, cechy=cechy)
    assert wynik.ustalenie("metoda").wartosc == "SPIS"
    assert wynik.ustalenie("rozpocznij_od").wartosc == date(2026, 10, 1)
    assert wynik.ustalenie("zakoncz_do").wartosc == date(2027, 1, 15)


def test_przyklad_k_jdg_kpir_odmowa_nie_prowadzi_ksiag() -> None:
    dane = DaneInwentaryzacji(
        rodzaj=RodzajSkladnika.SRODKI_TRWALE,
        powod=PowodInwentaryzacji.KONIEC_ROKU,
        data_zdarzenia=KONIEC_2026,
        nastepny_dzien_bilansowy=NASTEPNY_2027,
        data_poprzedniej=None,
        metoda_podstawowa_niemozliwa=False,
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_INWENTARYZACJA, dane, cechy=JDG_KPIR, na_dzien=KONIEC_2026, przepisy=PRZEPISY)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_przyklad_d_dzien_przed_oknem_daje_brak_reguly() -> None:
    dane = DaneInwentaryzacji(
        rodzaj=RodzajSkladnika.SRODKI_TRWALE,
        powod=PowodInwentaryzacji.KONIEC_ROKU,
        data_zdarzenia=date(2026, 3, 25),
        nastepny_dzien_bilansowy=date(2027, 3, 25),
        data_poprzedniej=None,
        metoda_podstawowa_niemozliwa=False,
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_INWENTARYZACJA, dane, cechy=SPOLKA_ZOO, na_dzien=date(2026, 3, 25), przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_przyklad_17_spolka_polaczenie_przy_umowie_nie_wolno() -> None:
    wynik = _odstapienie(Odstapienie.POLACZENIE_LUB_PODZIAL, umowa=True, cechy=SPOLKA_ZOO)
    assert wynik.ustalenie("wolno_odstapic").wartosc is False


def test_przyklad_18_spolka_cywilna_polaczenie_przy_umowie_wolno() -> None:
    wynik = _odstapienie(Odstapienie.POLACZENIE_LUB_PODZIAL, umowa=True, cechy=SPOLKA_CYWILNA)
    assert wynik.ustalenie("wolno_odstapic").wartosc is True


def test_przyklad_19_spolka_cywilna_polaczenie_bez_umowy_nie_wolno() -> None:
    wynik = _odstapienie(Odstapienie.POLACZENIE_LUB_PODZIAL, umowa=False, cechy=SPOLKA_CYWILNA)
    assert wynik.ustalenie("wolno_odstapic").wartosc is False


def test_przyklad_20_spolka_zawieszona_caly_rok_bez_odpisow_wolno() -> None:
    wynik = _odstapienie(Odstapienie.ZAWIESZENIE, zawieszona=True, odpisy=False, cechy=SPOLKA_ZOO)
    assert wynik.ustalenie("wolno_odstapic").wartosc is True


def test_przyklad_21_spolka_zawieszona_z_odpisami_nie_wolno() -> None:
    wynik = _odstapienie(Odstapienie.ZAWIESZENIE, zawieszona=True, odpisy=True, cechy=SPOLKA_ZOO)
    assert wynik.ustalenie("wolno_odstapic").wartosc is False


def test_odstapienie_k_jdg_kpir_odmowa_nie_prowadzi_ksiag() -> None:
    dane = DaneOdstapienia(
        powod=Odstapienie.ZAWIESZENIE,
        umowa_pisemna=False,
        zawieszona_caly_rok=True,
        odpisy_lub_inne_zdarzenia=False,
    )
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ODSTAPIENIE, dane, cechy=JDG_KPIR, na_dzien=KONIEC_2026, przepisy=PRZEPISY)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"

"""Przypadki M1 do M18 utraty ryczałtu i wiersze wzoru A (BW1 do BW4). Daty i wyniki są z przykładów kroku.

Utrata nie liczy kwot, więc wynik to ustalenia: czy ryczałt przysługuje i od którego do którego dnia działa skala.
Przepisów reguła nie czyta, więc atrapa przepisów wystarcza.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.ryczalt.dane_prawo import DaneUtraty, Przyczyna
from eliczydlo.moduly.ryczalt.reguly_prawo import UTRATA_RYCZALTU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.ryczalt.przepisy_prawo import PrzepisyRyczaltu

CECHY_JDG = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)


def _dane(
    przyczyna: Przyczyna,
    dzien: date,
    *,
    byla_rok_wczesniej: bool | None = None,
    tylko_energia_oze: bool | None = None,
    malzonek_na_skali: bool | None = None,
    czynnosci_ze_stosunku_pracy: bool | None = None,
) -> DaneUtraty:
    return DaneUtraty(
        przyczyna=przyczyna,
        dzien=dzien,
        byla_rok_wczesniej=byla_rok_wczesniej,
        tylko_energia_oze=tylko_energia_oze,
        malzonek_na_skali=malzonek_na_skali,
        czynnosci_ze_stosunku_pracy=czynnosci_ze_stosunku_pracy,
    )


def _utrata(dane: DaneUtraty, cechy: Cechy = CECHY_JDG) -> Obliczenie:
    return policz(UTRATA_RYCZALTU, dane, cechy=cechy, na_dzien=dane.dzien, przepisy=PrzepisyRyczaltu())


def _wartosc(obliczenie: Obliczenie, klucz: str) -> object:
    return obliczenie.ustalenie(klucz).wartosc


def _sprawdz_utrate(obliczenie: Obliczenie, od: date, do: date) -> None:
    assert _wartosc(obliczenie, "przysluguje") is False
    assert _wartosc(obliczenie, "ogolne_od") == od
    assert _wartosc(obliczenie, "ogolne_do") == do


def _sprawdz_brak_odpowiedzi(dane: DaneUtraty, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _utrata(dane)
    assert blad.value.kod == "ryczalt.brak_odpowiedzi"
    assert blad.value.pole == pole


# M1: pracodawca wykonuje te same czynności, więc ryczałt przestaje przysługiwać od dnia przychodu do końca roku.
def test_m1_pracodawca_czynnosci_od_dnia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.PRACODAWCA, date(2027, 5, 15), czynnosci_ze_stosunku_pracy=True))

    _sprawdz_utrate(obliczenie, date(2027, 5, 15), date(2027, 12, 31))


# M2: bez takich czynności pracodawcy ryczałt nadal przysługuje.
def test_m2_pracodawca_bez_czynnosci_przysluguje() -> None:
    obliczenie = _utrata(_dane(Przyczyna.PRACODAWCA, date(2027, 5, 15), czynnosci_ze_stosunku_pracy=False))

    assert _wartosc(obliczenie, "przysluguje") is True


# M3: apteka bez przychodu w roku poprzednim traci ryczałt od dnia przychodu.
def test_m3_apteka_bez_roku_wczesniej_od_dnia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.APTEKA, date(2027, 3, 3), byla_rok_wczesniej=False))

    _sprawdz_utrate(obliczenie, date(2027, 3, 3), date(2027, 12, 31))


# M4: apteka z przychodem w roku poprzednim traci ryczałt od 1 stycznia tego roku.
def test_m4_apteka_z_rokiem_wczesniej_od_1_stycznia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.APTEKA, date(2027, 3, 3), byla_rok_wczesniej=True))

    _sprawdz_utrate(obliczenie, date(2027, 1, 1), date(2027, 12, 31))


# M5: wartości dewizowe bez przychodu w roku poprzednim traci ryczałt od dnia przychodu.
def test_m5_wartosci_dewizowe_bez_roku_wczesniej_od_dnia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.WARTOSCI_DEWIZOWE, date(2027, 3, 3), byla_rok_wczesniej=False))

    _sprawdz_utrate(obliczenie, date(2027, 3, 3), date(2027, 12, 31))


# M6: części pojazdów z przychodem w roku poprzednim traci ryczałt od 1 stycznia tego roku.
def test_m6_czesci_pojazdow_z_rokiem_wczesniej_od_1_stycznia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.CZESCI_POJAZDOW, date(2027, 3, 3), byla_rok_wczesniej=True))

    _sprawdz_utrate(obliczenie, date(2027, 1, 1), date(2027, 12, 31))


# M7: sama energia z odnawialnych źródeł nie wyłącza ryczałtu, więc ryczałt przysługuje.
def test_m7_akcyza_sama_energia_oze_przysluguje() -> None:
    obliczenie = _utrata(_dane(Przyczyna.AKCYZA, date(2027, 3, 3), tylko_energia_oze=True))

    assert _wartosc(obliczenie, "przysluguje") is True


# M8: akcyza poza energią z OZE bez przychodu w roku poprzednim traci ryczałt od dnia przychodu.
def test_m8_akcyza_inna_niz_oze_bez_roku_wczesniej_od_dnia() -> None:
    obliczenie = _utrata(
        _dane(Przyczyna.AKCYZA, date(2027, 3, 3), tylko_energia_oze=False, byla_rok_wczesniej=False)
    )

    _sprawdz_utrate(obliczenie, date(2027, 3, 3), date(2027, 12, 31))


# M9: małżonek płacący na skali traci ryczałt od dnia podjęcia zmienionej działalności.
def test_m9_malzonek_na_skali_od_dnia_zmiany() -> None:
    obliczenie = _utrata(_dane(Przyczyna.MALZONEK, date(2027, 4, 1), malzonek_na_skali=True))

    _sprawdz_utrate(obliczenie, date(2027, 4, 1), date(2027, 12, 31))


# M10: małżonek na podatku liniowym nie wyłącza ryczałtu, więc ryczałt przysługuje.
def test_m10_malzonek_na_liniowym_przysluguje() -> None:
    obliczenie = _utrata(_dane(Przyczyna.MALZONEK, date(2027, 4, 1), malzonek_na_skali=False))

    assert _wartosc(obliczenie, "przysluguje") is True


# M11: karta podatkowa w roku wyboru wyłącza ryczałt od 1 stycznia tego roku.
def test_m11_karta_od_1_stycznia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.KARTA, date(2027, 3, 3)))

    _sprawdz_utrate(obliczenie, date(2027, 1, 1), date(2027, 12, 31))


# M12: okresowe zwolnienie od podatku wyłącza ryczałt od 1 stycznia tego roku.
def test_m12_zwolnienie_okresowe_od_1_stycznia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.ZWOLNIENIE_OKRESOWE, date(2027, 3, 3)))

    _sprawdz_utrate(obliczenie, date(2027, 1, 1), date(2027, 12, 31))


# M13: niespełnienie warunków sprzedaży z art. 20 ust. 1c PIT wyłącza ryczałt od dnia, w którym warunki przestały być spełnione.
def test_m13_niespelnienie_warunkow_sprzedazy_od_dnia() -> None:
    obliczenie = _utrata(_dane(Przyczyna.NIESPELNIENIE_WARUNKOW_SPRZEDAZY, date(2027, 3, 3)))

    _sprawdz_utrate(obliczenie, date(2027, 3, 3), date(2027, 12, 31))


# M14: apteka bez odpowiedzi o przychodzie w roku poprzednim odmawia z polem tej odpowiedzi.
def test_m14_apteka_brak_odpowiedzi_o_roku_wczesniej() -> None:
    _sprawdz_brak_odpowiedzi(_dane(Przyczyna.APTEKA, date(2027, 3, 3)), "byla_rok_wczesniej")


# M15: akcyza bez odpowiedzi o energii z OZE odmawia z polem tej odpowiedzi.
def test_m15_akcyza_brak_odpowiedzi_o_oze() -> None:
    _sprawdz_brak_odpowiedzi(_dane(Przyczyna.AKCYZA, date(2027, 3, 3)), "tylko_energia_oze")


# M16: małżonek bez odpowiedzi o skali odmawia z polem tej odpowiedzi.
def test_m16_malzonek_brak_odpowiedzi_o_skali() -> None:
    _sprawdz_brak_odpowiedzi(_dane(Przyczyna.MALZONEK, date(2027, 4, 1)), "malzonek_na_skali")


# M17: pracodawca bez odpowiedzi o czynnościach odmawia z polem tej odpowiedzi.
def test_m17_pracodawca_brak_odpowiedzi_o_czynnosciach() -> None:
    _sprawdz_brak_odpowiedzi(_dane(Przyczyna.PRACODAWCA, date(2027, 5, 15)), "czynnosci_ze_stosunku_pracy")


# M18: karta w 2025 r. daje utratę od 1 stycznia do 31 grudnia tego roku, bo to najstarszy okres reguły.
def test_m18_karta_najstarszy_okres_2025() -> None:
    obliczenie = _utrata(_dane(Przyczyna.KARTA, date(2025, 1, 31)))

    _sprawdz_utrate(obliczenie, date(2025, 1, 1), date(2025, 12, 31))


# BW1: firma na skali nie dostaje ryczałtu, więc wiersz odmawia kodem formy.
def test_bw1_skala_odmawia_kodem_formy() -> None:
    cechy = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)

    with pytest.raises(Odmowa) as blad:
        _utrata(_dane(Przyczyna.KARTA, date(2027, 3, 3)), cechy)
    assert blad.value.kod == "ryczalt.inna_forma"


# BW2: wspólnik spółki cywilnej rozlicza się osobno, więc wiersz odmawia kodem wspólnika.
def test_bw2_spolka_cywilna_odmawia_kodem_wspolnika() -> None:
    cechy = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)

    with pytest.raises(Odmowa) as blad:
        _utrata(_dane(Przyczyna.KARTA, date(2027, 3, 3)), cechy)
    assert blad.value.kod == "ryczalt.u_wspolnika"


# BW3: spółka z o.o. na CIT nie płaci ryczałtu, więc wiersz odmawia kodem spółki.
def test_bw3_spolka_zoo_odmawia_kodem_spolki() -> None:
    cechy = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)

    with pytest.raises(Odmowa) as blad:
        _utrata(_dane(Przyczyna.KARTA, date(2027, 3, 3)), cechy)
    assert blad.value.kod == "ryczalt.spolka_zoo"


# BW4: wspólnik na ryczałcie dostaje wynik, a nie odmowę.
def test_bw4_wspolnik_na_ryczalcie_daje_wynik() -> None:
    cechy = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)

    obliczenie = _utrata(
        _dane(Przyczyna.PRACODAWCA, date(2027, 5, 15), czynnosci_ze_stosunku_pracy=False), cechy
    )

    assert _wartosc(obliczenie, "przysluguje") is True

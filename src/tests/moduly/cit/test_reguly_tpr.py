"""Reguły informacji o cenach transferowych: przykłady 001 do 012 z opisu kroku i odmowy.

Wartości oczekiwane są wpisane z opisu kroku i z ustawy, nie liczone funkcjami testowanymi.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.moduly.cit.dane_tpr import DaneTpr
from eliczydlo.moduly.cit.reguly_tpr import KLUCZ_WYNIKU_TERMINU, WYBOR_INFORMACJI_TPR
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj_przepisy()
SPOLKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_ESTONSKA = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
# Spółka cywilna ma opodatkowanie od wspólników, bo podatek płaci wspólnik, a nie spółka.
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
KONIEC_2026 = date(2026, 12, 31)
POCZATEK_2026 = date(2026, 1, 1)


def _dane(
    *,
    poczatek: date = POCZATEK_2026,
    koniec: date = KONIEC_2026,
    obowiazek: bool = True,
    zwolnione: bool = False,
    mikro: bool | None = False,
) -> DaneTpr:
    return DaneTpr(
        poczatek_roku=poczatek,
        koniec_roku=koniec,
        obowiazek_dokumentacji=obowiazek,
        transakcje_zwolnione=zwolnione,
        mikro_lub_maly=mikro,
    )


def _licz(dane: DaneTpr, cechy: Cechy = SPOLKA) -> Obliczenie:
    return policz(WYBOR_INFORMACJI_TPR, dane, cechy=cechy, na_dzien=dane.koniec_roku, przepisy=PRZEPISY)


def _wartosc(wynik: Obliczenie, klucz: str) -> object:
    # Brak ustalenia to brak warunku, np. zakres zwolnionych bez transakcji zwolnionych.
    for ustalenie in wynik.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    return None


def test_001_spolka_2026_dokumentacja_sredni_pelny_bez_oswiadczenia() -> None:
    wynik = _licz(_dane())
    assert _wartosc(wynik, "skladana") is True
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU).dzien == date(2027, 11, 30)
    assert _wartosc(wynik, "zakres_pozostalych") == "pelny"
    assert _wartosc(wynik, "oswiadczenie_o_cenach") is False


def test_002_mikro_2026_bez_informacji_finansowych() -> None:
    wynik = _licz(_dane(mikro=True))
    assert _wartosc(wynik, "zakres_pozostalych") == "bez_informacji_finansowych"
    assert _wartosc(wynik, "oswiadczenie_o_cenach") is False


def test_003_tylko_transakcje_zwolnione_daja_zakres_tylko_transakcje() -> None:
    wynik = _licz(_dane(obowiazek=False, zwolnione=True, mikro=None))
    assert _wartosc(wynik, "skladana") is True
    assert _wartosc(wynik, "zakres_zwolnionych") == "tylko_transakcje"
    assert _wartosc(wynik, "zakres_pozostalych") is None


def test_004_bez_obowiazku_i_zwolnien_informacji_nie_skladaja_sie_i_nie_ma_terminu() -> None:
    wynik = _licz(_dane(obowiazek=False, zwolnione=False, mikro=None))
    assert _wartosc(wynik, "skladana") is False
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU) is None


def test_005_jdg_2026_tylko_zwolnione_termin_30_listopada_2027() -> None:
    wynik = _licz(_dane(obowiazek=False, zwolnione=True, mikro=None), cechy=JDG)
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU).dzien == date(2027, 11, 30)
    assert _wartosc(wynik, "zakres_zwolnionych") == "tylko_transakcje"


def test_006_rok_od_1_grudnia_2025_pelny_z_oswiadczeniem_i_przesunietym_terminem() -> None:
    # Termin ustawowy 31.10.2027 przypada w niedzielę, a 1.11 jest świętem, więc składa się 2.11.2027.
    wynik = _licz(_dane(poczatek=date(2025, 12, 1), koniec=date(2026, 11, 30), mikro=True))
    termin = wynik.termin(KLUCZ_WYNIKU_TERMINU)
    assert termin.dzien_ustawowy == date(2027, 10, 31)
    assert termin.dzien == date(2027, 11, 2)
    assert _wartosc(wynik, "zakres_pozostalych") == "pelny"
    assert _wartosc(wynik, "oswiadczenie_o_cenach") is True


def test_007_rok_od_1_stycznia_2026_mikro_bez_informacji_finansowych() -> None:
    wynik = _licz(_dane(poczatek=POCZATEK_2026, koniec=KONIEC_2026, mikro=True))
    assert _wartosc(wynik, "zakres_pozostalych") == "bez_informacji_finansowych"


def test_008_dokumentacja_bez_wielkosci_firmy_od_2026_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(mikro=None))
    assert blad.value.kod == "cit.tpr_brak_wielkosci"


def test_009_spolka_cywilna_maly_bez_informacji_finansowych_z_terminem_pit() -> None:
    wynik = _licz(_dane(mikro=True), cechy=SPOLKA_CYWILNA)
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU).dzien == date(2027, 11, 30)
    assert _wartosc(wynik, "zakres_pozostalych") == "bez_informacji_finansowych"


def test_010_rok_od_1_grudnia_2025_tylko_zwolnione_bez_oswiadczenia() -> None:
    wynik = _licz(_dane(poczatek=date(2025, 12, 1), koniec=date(2026, 11, 30), obowiazek=False, zwolnione=True))
    assert _wartosc(wynik, "zakres_zwolnionych") == "tylko_transakcje"
    assert _wartosc(wynik, "oswiadczenie_o_cenach") is False


def test_011_jdg_rok_2025_nie_ma_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(poczatek=date(2025, 1, 1), koniec=date(2025, 12, 31)), cechy=JDG)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_012_cit_estonski_2026_dokumentacja_sredni_jak_001() -> None:
    wynik = _licz(_dane(), cechy=SPOLKA_ESTONSKA)
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU).dzien == date(2027, 11, 30)
    assert _wartosc(wynik, "zakres_pozostalych") == "pelny"


def test_mikro_bez_obowiazku_nie_odmawia_bo_zakres_pozostalych_nie_istnieje() -> None:
    wynik = _licz(_dane(obowiazek=False, zwolnione=True, mikro=None))
    assert wynik.termin(KLUCZ_WYNIKU_TERMINU) is not None

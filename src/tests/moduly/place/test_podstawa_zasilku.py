"""Podstawa wymiaru zasiłku: przykłady 1 do 28 z opisu kroku N06-place-2-3, wartości przepisane z opisu.

Reguła liczy na prawdziwym zbiorze przepisów, więc minimum i odliczenie idą z danych, a nie z atrapy.
Przykład 29 dotyczy usługi na bazie i stoi w osobnym pliku.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_podstawa_zasilku import (
    DanePodstawyZasilku,
    MiesiacPodstawy,
    PoprzedniZasilek,
    TytulZasilku,
)
from eliczydlo.moduly.place.reguly_podstawa_zasilku import WYBOR_PODSTAWY_ZASILKU
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
# Domyślnie niezdolność w maju 2027, gdy płaca minimalna wynosi 4950 zł.
DZIEN = date(2027, 5, 1)


def _miesiac(
    nr: int,
    *,
    rok: int = 2026,
    stale: str = "5000",
    zmienne: str = "0",
    umowne: str | None = None,
    godziny: str = "160",
    obowiazujace: str = "160",
    dni: int = 20,
    dni_obowiazujace: int = 20,
    podobni: str | None = None,
) -> MiesiacPodstawy:
    return MiesiacPodstawy(
        miesiac=Okres.miesiac(rok, nr),
        stale=Decimal(stale),
        zmienne=Decimal(zmienne),
        stale_umowne=Decimal(stale if umowne is None else umowne),
        godziny_przepracowane=Decimal(godziny),
        godziny_obowiazujace=Decimal(obowiazujace),
        dni_przepracowane=dni,
        dni_obowiazujace=dni_obowiazujace,
        zmienne_podobnych=None if podobni is None else Decimal(podobni),
    )


def _dwanascie(stale: str = "5000") -> tuple[MiesiacPodstawy, ...]:
    return tuple(_miesiac(nr, stale=stale) for nr in range(1, 13))


def _jedenascie() -> tuple[MiesiacPodstawy, ...]:
    return tuple(_miesiac(nr) for nr in range(1, 12))


def _dane(
    miesiace: tuple[MiesiacPodstawy, ...],
    *,
    tytul: TytulZasilku = TytulZasilku.PRACOWNIK,
    kwartalne: str = "0",
    roczne: str = "0",
    pelny_miesiac: str | None = None,
    pelny_etat: bool = True,
    minimalne: bool = True,
    poprzedni: PoprzedniZasilek | None = None,
) -> DanePodstawyZasilku:
    return DanePodstawyZasilku(
        tytul=tytul,
        miesiace=miesiace,
        kwartalne=Decimal(kwartalne),
        roczne=Decimal(roczne),
        wynagrodzenie_pelnego_miesiaca=None if pelny_miesiac is None else Decimal(pelny_miesiac),
        pelny_etat=pelny_etat,
        minimalne_ma_zastosowanie=minimalne,
        poprzedni=poprzedni,
    )


def _podstawa(dane: DanePodstawyZasilku, dzien: date = DZIEN) -> Decimal:
    obliczenie = policz(WYBOR_PODSTAWY_ZASILKU, dane, cechy=CECHY, na_dzien=dzien, przepisy=PRZEPISY)
    return obliczenie.kwota("podstawa_wymiaru").wartosc


# Przykład 1: 12 x 5000 zł, pełny etat, 160 z 160 godzin.
def test_przyklad_1_dwanascie_pelnych_miesiecy() -> None:
    assert _podstawa(_dane(_dwanascie())) == Decimal("5000")


# Przykład 2: 11 x 5000 zł i jeden miesiąc 79 godzin z 160 wypada, bo to poniżej połowy: 55 000 / 11.
def test_przyklad_2_miesiac_ponizej_polowy_wypada() -> None:
    miesiace = _jedenascie() + (_miesiac(12, stale="2500", godziny="79"),)
    assert _podstawa(_dane(miesiace)) == Decimal("5000")


# Przykład 3: miesiąc 80 godzin, 10 z 20 dni: 5000 + 800 / 10 x 20 = 6600; (55 000 + 6600) / 12 = 5133,3333...
def test_przyklad_3_co_najmniej_polowa_liczy_czesc_zmienna() -> None:
    miesiace = _jedenascie() + (
        _miesiac(12, stale="2500", zmienne="800", umowne="5000", godziny="80", dni=10),
    )
    assert _podstawa(_dane(miesiace)) == pytest.approx(Decimal("5133.3333333333"), abs=Decimal("0.000001"))


# Przykład 4: jak przykład 3, ale 81 godzin, nadal co najmniej połowa.
def test_przyklad_4_81_godzin_tez_co_najmniej_polowa() -> None:
    miesiace = _jedenascie() + (
        _miesiac(12, stale="2500", zmienne="800", umowne="5000", godziny="81", dni=10),
    )
    assert _podstawa(_dane(miesiace)) == pytest.approx(Decimal("5133.3333333333"), abs=Decimal("0.000001"))


# Przykład 5: trzy miesiące 4000, 5000 i 6000 dają średnią 5000.
def test_przyklad_5_trzy_miesiace_srednia() -> None:
    miesiace = (_miesiac(1, stale="4000"), _miesiac(2, stale="5000"), _miesiac(3, stale="6000"))
    assert _podstawa(_dane(miesiace)) == Decimal("5000")


# Przykład 6: bez miesięcy liczy się wynagrodzenie za pełny miesiąc.
def test_przyklad_6_bez_miesiecy_pelny_miesiac() -> None:
    assert _podstawa(_dane((), pelny_miesiac="5500")) == Decimal("5500")


# Przykład 7: bez miesięcy i bez pełnego miesiąca to odmowa, nie zero.
def test_przyklad_7_bez_pelnego_miesiaca_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane(()))
    assert blad.value.kod == "place.brak_pelnego_miesiaca"


# Przykład 8: dwa miesiące po 40 godzin są poniżej połowy, więc po uzupełnieniu liczą się oba: 5000.
def test_przyklad_8_wszystkie_ponizej_polowy_wchodza() -> None:
    miesiace = (_miesiac(1, godziny="40", umowne="5000"), _miesiac(2, godziny="40", umowne="5000"))
    assert _podstawa(_dane(miesiace)) == Decimal("5000")


# Przykład 9: miesiąc bez godzin i dni, podobni pracownicy 300 zł: 5000 + 300 = 5300.
def test_przyklad_9_zero_dni_bierze_zmienne_podobnych() -> None:
    miesiace = (_miesiac(1, godziny="0", dni=0, umowne="5000", podobni="300"),)
    assert _podstawa(_dane(miesiace)) == Decimal("5300")


# Przykład 10: zero dni bez zmiennych podobnych to odmowa z nazwą pola.
def test_przyklad_10_zero_dni_bez_zmiennych_podobnych_odmowa() -> None:
    miesiace = (_miesiac(1, godziny="0", dni=0, umowne="5000"),)
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane(miesiace))
    assert blad.value.kod == "place.brak_zmiennych_podobnych"
    assert blad.value.pole == "podstawa.miesiace.0.zmienne_podobnych"


# Przykład 11: jedenaście miesięcy po 5000 zł i miesiąc z zerem: dzielnik 11, wynik 5000.
def test_przyklad_11_miesiac_zerowy_nie_jest_dzielnikiem() -> None:
    miesiace = _jedenascie() + (_miesiac(12, stale="0"),)
    assert _podstawa(_dane(miesiace)) == Decimal("5000")


# Przykład 12: 12 x 4271,35 w 2027: 4950 x 0,8629 = 4271,355 podnosi wynik.
def test_przyklad_12_minimum_2027_podnosi_srednia() -> None:
    assert _podstawa(_dane(_dwanascie(stale="4271.35"))) == Decimal("4271.355")


# Przykład 13: 12 x 4271,36 jest o 0,005 zł wyżej niż minimum, więc zostaje.
def test_przyklad_13_srednia_powyzej_minimum() -> None:
    assert _podstawa(_dane(_dwanascie(stale="4271.36"))) == Decimal("4271.36")


# Przykład 14: bez miesięcy pełny miesiąc 4271,355 równa się minimum.
def test_przyklad_14_bez_miesiecy_rowne_minimum() -> None:
    assert _podstawa(_dane((), pelny_miesiac="4271.355")) == Decimal("4271.355")


# Przykład 15: niezdolność 31.12.2026, 12 x 4000: 4806 x 0,8629 = 4147,0974.
def test_przyklad_15_minimum_2026() -> None:
    assert _podstawa(_dane(_dwanascie(stale="4000")), date(2026, 12, 31)) == Decimal("4147.0974")


# Przykład 16: niezdolność 1.01.2027, 12 x 4000: nowa płaca minimalna 4950, wynik 4271,355.
def test_przyklad_16_nowa_placa_minimalna_od_1_stycznia() -> None:
    assert _podstawa(_dane(_dwanascie(stale="4000")), date(2027, 1, 1)) == Decimal("4271.355")


# Przykład 17: pół etatu, 12 x 2000: minimum z art. 45 ust. 1 nie działa.
def test_przyklad_17_pol_etatu_bez_minimum() -> None:
    assert _podstawa(_dane(_dwanascie(stale="2000"), pelny_etat=False)) == Decimal("2000")


# Przykład 18: pełny etat, ale minimum wyłączone, 12 x 4000 zostaje 4000.
def test_przyklad_18_minimum_nie_ma_zastosowania() -> None:
    assert _podstawa(_dane(_dwanascie(stale="4000"), minimalne=False)) == Decimal("4000")


# Przykład 19: 12 x 5000 plus kwartalne 1200 (100 miesięcznie) i roczne 2400 (200 miesięcznie): 5300.
def test_przyklad_19_skladniki_kwartalne_i_roczne() -> None:
    assert _podstawa(_dane(_dwanascie(stale="5000"), kwartalne="1200", roczne="2400")) == Decimal("5300")


# Przykład 20: zleceniobiorca 12 x 3000 zł: 3000 x 0,8629 = 2588,70.
def test_przyklad_20_zleceniobiorca_odliczenie() -> None:
    dane = _dane(_dwanascie(stale="3000"), tytul=TytulZasilku.NIEPRACOWNIK, pelny_etat=False, minimalne=False)
    assert _podstawa(dane) == Decimal("2588.70")


# Przykład 21: zleceniobiorca bez miesięcy to odmowa.
def test_przyklad_21_zleceniobiorca_bez_miesiecy_odmowa() -> None:
    dane = _dane((), tytul=TytulZasilku.NIEPRACOWNIK, pelny_etat=False, minimalne=False)
    with pytest.raises(Odmowa) as blad:
        _podstawa(dane)
    assert blad.value.kod == "place.brak_pelnego_miesiaca_zlecenie"


# Przykład 22: poprzedni zasiłek do 10.01.2027 z podstawą 5200, nowy od 28.02.2027: luty nie jest cały w przerwie.
def test_przyklad_22_przerwa_bez_calego_miesiaca_zostawia_poprzednia() -> None:
    poprzedni = PoprzedniZasilek(koniec=date(2027, 1, 10), podstawa=Decimal("5200"))
    assert _podstawa(_dane(_dwanascie(), poprzedni=poprzedni), date(2027, 2, 28)) == Decimal("5200")


# Przykład 23: jak 22, ale nowy zasiłek od 1.03.2027: przerwa zawiera cały luty, więc liczy się z miesięcy: 5000.
def test_przyklad_23_przerwa_z_calym_miesiacem_liczy_od_nowa() -> None:
    poprzedni = PoprzedniZasilek(koniec=date(2027, 1, 10), podstawa=Decimal("5200"))
    assert _podstawa(_dane(_dwanascie(), poprzedni=poprzedni), date(2027, 3, 1)) == Decimal("5000")


# Przykład 24: trzynaście miesięcy to odmowa, liczy się najwyżej dwanaście.
def test_przyklad_24_za_duzo_miesiecy_odmowa() -> None:
    miesiace = _dwanascie() + (_miesiac(1, rok=2027),)
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane(miesiace))
    assert blad.value.kod == "place.za_duzo_miesiecy"


# Przykład 25: 161 godzin przy 160 obowiązujących to nadgodziny, liczą się: 5000.
def test_przyklad_25_nadgodziny_sa_dozwolone() -> None:
    miesiace = _jedenascie() + (_miesiac(12, godziny="161"),)
    assert _podstawa(_dane(miesiace)) == Decimal("5000")


# Przykład 25: 21 dni przy 20 obowiązujących to czas pracy niezgodny.
def test_przyklad_25_dni_ponad_obowiazujace_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane((_miesiac(1, dni=21),)))
    assert blad.value.kod == "place.czas_pracy_niezgodny"


# Przykład 25: godziny -1 to czas pracy niezgodny.
def test_przyklad_25_godziny_ujemne_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane((_miesiac(1, godziny="-1"),)))
    assert blad.value.kod == "place.czas_pracy_niezgodny"


# Przykład 26: niezdolność 17.06.2026, pierwszy dzień przepisu: 12 x 5000 daje 5000.
def test_przyklad_26_pierwszy_dzien_przepisu() -> None:
    assert _podstawa(_dane(_dwanascie()), date(2026, 6, 17)) == Decimal("5000")


# Przykład 27: niezdolność 16.06.2026 jest przed przepisem, więc brak reguły.
def test_przyklad_27_przed_przepisem_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _podstawa(_dane(_dwanascie()), date(2026, 6, 16))
    assert blad.value.kod == "przepisy.brak_reguly"


# Przykład 28: poprzedni zasiłek do 15.12.2026 z podstawą 4147,0974, nowy od 10.01.2027: minimum daje 4271,355.
def test_przyklad_28_poprzedni_zasilek_podlega_minimum() -> None:
    poprzedni = PoprzedniZasilek(koniec=date(2026, 12, 15), podstawa=Decimal("4147.0974"))
    assert _podstawa(_dane(_dwanascie(stale="4000"), poprzedni=poprzedni), date(2027, 1, 10)) == Decimal("4271.355")

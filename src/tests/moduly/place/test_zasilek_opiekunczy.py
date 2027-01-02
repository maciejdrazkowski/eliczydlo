"""Zasiłek opiekuńczy: przykłady 1 do 23 i 25 z opisu N06-place-2-6, wartości przepisane z opisu.

Reguła liczy na prawdziwym zbiorze przepisów, więc limity, stawka i dzielnik idą z danych, a nie z atrapy.
Przykład 24 dotyczy usługi na bazie i stoi w osobnym pliku.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane_nieobecnosci import RodzajOpieki
from eliczydlo.moduly.place.dane_opieka import DaneOpieki, WykorzystaneDni
from eliczydlo.moduly.place.reguly_opieka import WYBOR_ZASILEK_OPIEKUNCZY
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = zbior.wczytaj()
# Podstawa z opisu: 5177,40 zł, a stawka 80 % daje dzień 138,064 zł.
PODSTAWA = Decimal("5177.40")
# Dziecko urodzone dawno, żeby wiek nie wchodził w rachunek, gdy przykład go nie dotyczy.
URODZONE_2020 = date(2020, 1, 1)
BEZ_WYKORZYSTANIA = WykorzystaneDni(0, 0, 0)
DWA_DNI = Okres(date(2027, 5, 1), date(2027, 5, 2))
JEDEN_DZIEN = Okres(date(2027, 5, 9), date(2027, 5, 9))


def _dane(
    okres: Okres = DWA_DNI,
    *,
    rodzaj: RodzajOpieki = RodzajOpieki.CHORE_DZIECKO_DO_14,
    urodzenie: date | None = URODZONE_2020,
    inni: bool = False,
    wykorzystane: WykorzystaneDni = BEZ_WYKORZYSTANIA,
) -> DaneOpieki:
    return DaneOpieki(
        rodzaj=rodzaj,
        okres=okres,
        podstawa=PODSTAWA,
        urodzenie_dziecka=urodzenie,
        inni_moga_zapewnic_opieke=inni,
        wykorzystane=wykorzystane,
    )


def _zasilek(dane: DaneOpieki) -> Decimal:
    obliczenie = policz(WYBOR_ZASILEK_OPIEKUNCZY, dane, cechy=CECHY, na_dzien=dane.okres.od, przepisy=PRZEPISY)
    return obliczenie.kwota("zasilek_opiekunczy").wartosc


# Przykład 1: dziecko do 8 lat, 10 dni: 4141,92 x 10 / 30 = 1380,64 zł.
def test_przyklad_1_dziecko_do_8_dziesiec_dni() -> None:
    dane = _dane(Okres(date(2027, 5, 1), date(2027, 5, 10)), rodzaj=RodzajOpieki.DZIECKO_DO_8)
    assert _zasilek(dane) == Decimal("1380.64")


# Przykład 2: chore dziecko, 58 dni wykorzystanych: dwa dni mieszczą się w limicie 60, 276,128 zł zaokrągla się do 276,13.
def test_przyklad_2_limit_rowno_60() -> None:
    assert _zasilek(_dane(wykorzystane=WykorzystaneDni(58, 0, 0))) == Decimal("276.13")


# Przykład 3: chore dziecko, 59 dni wykorzystanych: tylko jeden dzień się mieści, 138,06 zł.
def test_przyklad_3_dzien_ponad_limit_dzieci() -> None:
    assert _zasilek(_dane(wykorzystane=WykorzystaneDni(59, 0, 0))) == Decimal("138.06")


# Przykład 4: chore dziecko, 60 dni wykorzystanych: limit wyczerpany, 0 zł.
def test_przyklad_4_limit_wyczerpany() -> None:
    assert _zasilek(_dane(wykorzystane=WykorzystaneDni(60, 0, 0))) == Decimal("0")


# Przykład 5: dziecko niepełnosprawne 2A, 28 dni w grupie 30: dwa dni, 276,13 zł.
def test_przyklad_5_niepelnosprawne_2a_rowno_30() -> None:
    dane = _dane(
        rodzaj=RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A,
        urodzenie=date(2010, 1, 1),
        wykorzystane=WykorzystaneDni(0, 28, 0),
    )
    assert _zasilek(dane) == Decimal("276.13")


# Przykład 6: dziecko niepełnosprawne 2B, 29 dni w grupie 30: jeden dzień, 138,06 zł.
def test_przyklad_6_niepelnosprawne_2b_jeden_dzien() -> None:
    dane = _dane(
        rodzaj=RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2B,
        urodzenie=date(2010, 1, 1),
        wykorzystane=WykorzystaneDni(0, 29, 0),
    )
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 7: inny członek rodziny, 12 dni w grupie 14: dwa dni, 276,13 zł.
def test_przyklad_7_inny_czlonek_rowno_14() -> None:
    dane = _dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=None, wykorzystane=WykorzystaneDni(0, 0, 12))
    assert _zasilek(dane) == Decimal("276.13")


# Przykład 8: inny członek rodziny, 13 dni w grupie 14: jeden dzień, 138,06 zł.
def test_przyklad_8_inny_czlonek_jeden_dzien() -> None:
    dane = _dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=None, wykorzystane=WykorzystaneDni(0, 0, 13))
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 9: inny członek rodziny, 20 dni niepełnosprawnych i 9 innych: łącznie 30 bez dzieci, jeden dzień.
def test_przyklad_9_bez_dzieci_limit_lacznie_30() -> None:
    dane = _dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=None, wykorzystane=WykorzystaneDni(0, 20, 9))
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 10: z dziećmi (1 dzień) limit łączny to 60, więc zostaje pełne 2 dni: 276,13 zł.
def test_przyklad_10_z_dziecmi_limit_lacznie_60() -> None:
    dane = _dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=None, wykorzystane=WykorzystaneDni(1, 20, 9))
    assert _zasilek(dane) == Decimal("276.13")


# Przykład 11: inny członek rodziny przy 59 dniach dzieci: łącznie 60, więc jeden dzień, 138,06 zł.
def test_przyklad_11_dzieci_wyczerpuja_limit_lacznie() -> None:
    dane = _dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=None, wykorzystane=WykorzystaneDni(59, 0, 0))
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 12: chore dziecko urodzone 1.03.2026, inni mogą, dwa dni przed drugimi urodzinami: 276,13 zł.
def test_przyklad_12_chore_przed_drugimi_urodzinami_inni_moga() -> None:
    dane = _dane(
        Okres(date(2027, 6, 1), date(2027, 6, 2)),
        urodzenie=date(2026, 3, 1),
        inni=True,
    )
    assert _zasilek(dane) == Decimal("276.13")


# Przykład 13: chore dziecko urodzone 2.06.2025, inni mogą, dzień przed drugimi urodzinami: 138,06 zł.
def test_przyklad_13_chore_dzien_przed_drugimi_urodzinami() -> None:
    dane = _dane(Okres(date(2027, 6, 1), date(2027, 6, 1)), urodzenie=date(2025, 6, 2), inni=True)
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 14: chore dziecko w dniu drugich urodzin, inni mogą: art. 34 blokuje, 0 zł.
def test_przyklad_14_drugie_urodziny_blokuja_art_34() -> None:
    dane = _dane(Okres(date(2027, 6, 2), date(2027, 6, 2)), urodzenie=date(2025, 6, 2), inni=True)
    assert _zasilek(dane) == Decimal("0")


# Przykład 15: dziecko do 8 lat, inni mogą zapewnić opiekę: art. 34 bez wyjątku dla zdrowego dziecka, 0 zł.
def test_przyklad_15_dziecko_zdrowe_inni_moga_zero() -> None:
    dane = _dane(rodzaj=RodzajOpieki.DZIECKO_DO_8, urodzenie=URODZONE_2020, inni=True)
    assert _zasilek(dane) == Decimal("0")


# Przykład 16: dziecko do 8 lat z urodzin 10.05.2019, jeden dzień 9.05.2027: 138,06 zł.
def test_przyklad_16_dziecko_do_8_dzien_przed_osmymi_urodzinami() -> None:
    dane = _dane(JEDEN_DZIEN, rodzaj=RodzajOpieki.DZIECKO_DO_8, urodzenie=date(2019, 5, 10))
    assert _zasilek(dane) == Decimal("138.06")


# Przykład 17: dziecko do 8 lat w dniu ósmych urodzin, 10.05.2027: odmowa, bo dziecko jest za duże.
def test_przyklad_17_dziecko_za_duze_w_osme_urodziny() -> None:
    dane = _dane(Okres(date(2027, 5, 10), date(2027, 5, 10)), rodzaj=RodzajOpieki.DZIECKO_DO_8, urodzenie=date(2019, 5, 10))
    with pytest.raises(Odmowa) as blad:
        _zasilek(dane)
    assert blad.value.kod == "place.dziecko_za_duze"
    assert blad.value.pole == "okres"


# Przykład 18: chore dziecko z urodzin 10.05.2013 liczy się do 9.05.2027 (138,06 zł), a 10.05.2027 to odmowa.
def test_przyklad_18_chore_dzien_przed_czternastymi_urodzinami() -> None:
    dane = _dane(JEDEN_DZIEN, urodzenie=date(2013, 5, 10))
    assert _zasilek(dane) == Decimal("138.06")


def test_przyklad_18_chore_w_czternaste_urodziny_odmowa() -> None:
    dane = _dane(Okres(date(2027, 5, 10), date(2027, 5, 10)), urodzenie=date(2013, 5, 10))
    with pytest.raises(Odmowa) as blad:
        _zasilek(dane)
    assert blad.value.kod == "place.dziecko_za_duze"


# Przykład 19: dziecko niepełnosprawne 2A z urodzin 10.05.2009: do 9.05.2027 liczy się, 10.05.2027 to odmowa.
def test_przyklad_19_niepelnosprawne_dzien_przed_osiemnastymi_urodzinami() -> None:
    dane = _dane(
        JEDEN_DZIEN,
        rodzaj=RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A,
        urodzenie=date(2009, 5, 10),
    )
    assert _zasilek(dane) == Decimal("138.06")


def test_przyklad_19_niepelnosprawne_w_osiemnaste_urodziny_odmowa() -> None:
    dane = _dane(
        Okres(date(2027, 5, 10), date(2027, 5, 10)),
        rodzaj=RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A,
        urodzenie=date(2009, 5, 10),
    )
    with pytest.raises(Odmowa) as blad:
        _zasilek(dane)
    assert blad.value.kod == "place.dziecko_za_duze"


# Przykład 20: dziecko bez daty urodzenia to odmowa, nie zero.
def test_przyklad_20_dziecko_bez_daty_urodzenia_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(rodzaj=RodzajOpieki.DZIECKO_DO_8, urodzenie=None))
    assert blad.value.kod == "place.brak_urodzenia_dziecka"
    assert blad.value.pole == "urodzenie_dziecka"


# Przykład 21: inny członek rodziny z datą urodzenia to odmowa, bo data dotyczy tylko dziecka.
def test_przyklad_21_inny_czlonek_z_data_urodzenia_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(rodzaj=RodzajOpieki.INNY_CZLONEK, urodzenie=URODZONE_2020))
    assert blad.value.kod == "place.urodzenie_nie_dotyczy"
    assert blad.value.pole == "urodzenie_dziecka"


# Przykład 22: ujemne wykorzystane dni to odmowa z nazwą pola, bez liczenia.
def test_przyklad_22_wykorzystane_ujemne_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _zasilek(_dane(wykorzystane=WykorzystaneDni(-1, 0, 0)))
    assert blad.value.kod == "place.dni_ujemne"
    assert blad.value.pole == "dni_u_innych.dzieci"


# Przykład 23: okres 30.03 do 2.04 przez dwa miesiące, wprost do reguły: odmowa, bo reguła liczy jeden miesiąc.
def test_przyklad_23_okres_przez_dwa_miesiace_odmowa() -> None:
    dane = _dane(Okres(date(2027, 3, 30), date(2027, 4, 2)))
    with pytest.raises(Odmowa) as blad:
        _zasilek(dane)
    assert blad.value.kod == "place.okres_poza_miesiacem"


# Przykład 25: okres sprzed 17.06.2026 nie ma reguły. Dzień 17.06.2026 liczy się: 138,06 zł.
def test_przyklad_25_pierwszy_dzien_przepisu() -> None:
    dane = _dane(Okres(date(2026, 6, 17), date(2026, 6, 17)), rodzaj=RodzajOpieki.DZIECKO_DO_8)
    assert _zasilek(dane) == Decimal("138.06")


def test_przyklad_25_przed_przepisem_brak_reguly() -> None:
    dane = _dane(Okres(date(2026, 6, 16), date(2026, 6, 16)), rodzaj=RodzajOpieki.DZIECKO_DO_8)
    with pytest.raises(Odmowa) as blad:
        _zasilek(dane)
    assert blad.value.kod == "przepisy.brak_reguly"

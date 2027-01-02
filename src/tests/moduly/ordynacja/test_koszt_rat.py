"""Koszt rat i dzień bez odsetek: wiersze 10-01 do 10-20 przykładów N11-2-10, wartości przepisane z opisu."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_koszt_rat import PlanRat
from eliczydlo.moduly.ordynacja.usluga_koszt_rat import dzien_bez_odsetek, dzienny_koszt, koszt_rat, plan_rat
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import kontekst_testowy

PRZEPISY = wczytaj()
TERMIN_25_01 = date(2027, 1, 25)


def _k() -> Kontekst:
    return replace(kontekst_testowy(sqlite3.connect(":memory:")), przepisy=PRZEPISY)


def _plan(
    kwota: str = "12000",
    termin: date = TERMIN_25_01,
    wniosek: date = date(2027, 1, 20),
    pierwsza: date = date(2027, 2, 25),
    liczba: int = 3,
) -> PlanRat:
    return PlanRat(kwota=Decimal(kwota), termin=termin, wniosek=wniosek, pierwsza_rata=pierwsza, liczba_rat=liczba)


def _raty(p: PlanRat) -> tuple[tuple[date, Decimal], ...]:
    return tuple((rata.termin_podany, rata.kwota) for rata in koszt_rat(_k(), p).raty)


def _odsetki(p: PlanRat) -> Decimal:
    return koszt_rat(_k(), p).odsetki_do_wniosku.kwota("odsetki").wartosc


def _oplata(p: PlanRat) -> Decimal:
    return koszt_rat(_k(), p).oplata


def _bez_decyzji(p: PlanRat) -> Decimal:
    return koszt_rat(_k(), p).bez_decyzji.kwota("odsetki").wartosc


# 10-01: 12 000 zł w 3 ratach po 4 000 zł; 25.04.2027 to niedziela, więc rata przechodzi na 26.04.
def test_10_01_raty_rowne_z_przesunieciem_na_dzien_roboczy() -> None:
    assert _raty(_plan()) == (
        (date(2027, 2, 25), Decimal("4000")),
        (date(2027, 3, 25), Decimal("4000")),
        (date(2027, 4, 26), Decimal("4000")),
    )


# 10-02: wniosek przed terminem nie daje odsetek do wniosku.
def test_10_02_wniosek_przed_terminem_daje_zero() -> None:
    assert _odsetki(_plan()) == 0


# 10-03: opłata prolongacyjna z każdej raty, zaokrąglona do złotych: 18 + 34 + 52.
def test_10_03_oplata_prolongacyjna_suma_rat() -> None:
    assert _oplata(_plan()) == Decimal(104)


# 10-04: odsetki bez decyzji liczone w dniach rat: (1260 × 31 + 840 × 28 + 420 × 32) / 365 = 208,27.
def test_10_04_odsetki_bez_decyzji() -> None:
    assert _bez_decyzji(_plan()) == Decimal(208)


# 10-05: wniosek po terminie: 16 dni do wniosku, opłata od 11.02 przez 28 dni, bez decyzji 44 dni.
def test_10_05_wniosek_po_terminie() -> None:
    p = _plan(kwota="10000", wniosek=date(2027, 2, 10), pierwsza=date(2027, 3, 10), liczba=1)
    koszt = koszt_rat(_k(), p)
    assert koszt.odsetki_do_wniosku.kwota("odsetki").wartosc == Decimal(46)
    assert koszt.oplata == Decimal(40)
    assert koszt.bez_decyzji.kwota("odsetki").wartosc == Decimal(127)


# 10-06: 100 zł w 3 ratach: 33,33 i 33,33, reszta w ostatniej racie.
def test_10_06_reszta_w_ostatniej_racie() -> None:
    kwoty = tuple(kwota for _, kwota in _raty(_plan(kwota="100")))
    assert kwoty == (Decimal("33.33"), Decimal("33.33"), Decimal("33.34"))


# 10-07: 200 zł w 3 ratach: 66,67 zaokrąglone w górę, ostatnia 66,66.
def test_10_07_zaokraglenie_od_polowy_w_racie_rownej() -> None:
    kwoty = tuple(kwota for _, kwota in _raty(_plan(kwota="200")))
    assert kwoty == (Decimal("66.67"), Decimal("66.67"), Decimal("66.66"))


# 10-08: pierwsza rata 31.01 (niedziela) idzie na 1.02, druga z 28.02 (niedziela) na 1.03, trzecia 31.03.
def test_10_08_koniec_miesiaca_i_niedziele() -> None:
    daty = tuple(termin for termin, _ in _raty(_plan(pierwsza=date(2027, 1, 31))))
    assert daty == (date(2027, 2, 1), date(2027, 3, 1), date(2027, 3, 31))


# 10-09: 300 zł, bez decyzji 208,27 / 40 = 5,21 zł, mieści się w progu 8,70 zł, więc zero; opłaty 0 + 1 + 1.
def test_10_09_odsetki_w_progu_nie_naliczane() -> None:
    p = _plan(kwota="300")
    assert _bez_decyzji(p) == 0
    assert _oplata(p) == Decimal(2)


# 10-10: liczba rat 0 i 121 to odmowa, 1 i 120 działają.
@pytest.mark.parametrize("liczba", [0, 121])
def test_10_10_liczba_rat_poza_zakresem_to_odmowa(liczba: int) -> None:
    with pytest.raises(Odmowa) as blad:
        plan_rat(_k(), _plan(liczba=liczba))
    assert blad.value.kod == "ordynacja.plan_rat_zakres"
    assert blad.value.pole == "liczba_rat"


@pytest.mark.parametrize("liczba", [1, 120])
def test_10_10_granice_liczby_rat_dzialaja(liczba: int) -> None:
    assert len(koszt_rat(_k(), _plan(kwota="12000", liczba=liczba)).raty) == liczba


# 10-11: 2,99 zł na 3 raty to mniej niż 1 zł na ratę; 3 zł na 3 raty to po 1,00 zł.
def test_10_11_kwota_za_mala_na_rate_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        plan_rat(_k(), _plan(kwota="2.99"))
    assert blad.value.kod == "ordynacja.plan_rat_zakres"


def test_10_11_po_zlotym_na_rate() -> None:
    assert tuple(kwota for _, kwota in _raty(_plan(kwota="3"))) == (Decimal(1), Decimal(1), Decimal(1))


# 10-12: pierwsza rata równa dniu wniosku to odmowa, dzień później działa.
def test_10_12_pierwsza_rata_w_dniu_wniosku_to_odmowa() -> None:
    p = _plan(wniosek=date(2027, 2, 10), pierwsza=date(2027, 2, 10))
    with pytest.raises(Odmowa) as blad:
        plan_rat(_k(), p)
    assert blad.value.kod == "ordynacja.plan_rat_daty"
    assert blad.value.pole == "pierwsza_rata"


def test_10_12_pierwsza_rata_dzien_po_wniosku_dziala() -> None:
    p = _plan(wniosek=date(2027, 2, 10), pierwsza=date(2027, 2, 11))
    assert len(_raty(p)) == 3


# 10-13: 1000 zł daje 8,63 zł w 30 dniach i 8,92 zł w 31 dniach; ostatni dzień w progu to 24.02.2027.
def test_10_13_dzien_bez_odsetek_1000_zl() -> None:
    assert dzien_bez_odsetek(_k(), Decimal(1000), TERMIN_25_01) == date(2027, 2, 24)


# 10-14: 30 242 zł daje 8,69975 zł w pierwszym dniu, a 30 243 zł już 8,70004 zł.
def test_10_14_granica_progu_w_pierwszym_dniu() -> None:
    assert dzien_bez_odsetek(_k(), Decimal(30242), TERMIN_25_01) == date(2027, 1, 26)
    assert dzien_bez_odsetek(_k(), Decimal(30243), TERMIN_25_01) == TERMIN_25_01


# 10-15: 8,28 zł w 3650 dniach daje 8,694 zł, wciąż w progu, więc brak dnia.
def test_10_15_brak_dnia_odsetek() -> None:
    with pytest.raises(Odmowa) as blad:
        dzien_bez_odsetek(_k(), Decimal("8.28"), TERMIN_25_01)
    assert blad.value.kod == "ordynacja.brak_dnia_odsetek"
    assert blad.value.pole == "kwota"


# 10-16: 8,29 zł: 3648 dni w progu, 3649 dni już nie. Ostatni dzień to 3648. dzień po terminie.
def test_10_16_3648_dzien_po_terminie() -> None:
    assert dzien_bez_odsetek(_k(), Decimal("8.29"), TERMIN_25_01) == date(2037, 1, 20)


# 10-17: kwota ujemna to odmowa z reguły odsetek.
def test_10_17_kwota_ujemna_w_dniu_bez_odsetek() -> None:
    with pytest.raises(Odmowa) as blad:
        dzien_bez_odsetek(_k(), Decimal(-1), TERMIN_25_01)
    assert blad.value.kod == "ordynacja.kwota_ujemna"


# 10-18: 10 000 zł × 10,5 % / 365 = 2,8767 zł, do grosza 2,88 zł.
def test_10_18_dzienny_koszt_10000_zl() -> None:
    wynik = dzienny_koszt(_k(), Decimal(10000), date(2027, 2, 1))
    assert wynik.kwota("koszt_dnia").wartosc == Decimal("2.88")


# 10-19: najstarszy dzień, w którym obowiązuje stawka z 21.04.2026, daje 0,29 zł; dzień wcześniej to brak reguły.
def test_10_19_dzienny_koszt_najstarszy_dzien() -> None:
    wynik = dzienny_koszt(_k(), Decimal(1000), date(2026, 4, 21))
    assert wynik.kwota("koszt_dnia").wartosc == Decimal("0.29")


def test_10_19_dzienny_koszt_przed_najstarszym_dniem_to_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        dzienny_koszt(_k(), Decimal(1000), date(2026, 4, 20))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_10_17_dzienny_koszt_ujemnej_kwoty_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        dzienny_koszt(_k(), Decimal(-1), date(2027, 2, 1))
    assert blad.value.kod == "ordynacja.kwota_ujemna"


# 10-20: 8 000 zł, termin 25.11.2026, wniosek 23.12.2026: odsetki do wniosku 64 zł, opłata 68 zł,
# bez decyzji 200,99 zł po zaokrągleniu 201 zł (opis podaje 200,98, różnica nie zmienia wyniku).
def test_10_20_zaleglosc_z_wnioskiem_po_terminie() -> None:
    p = _plan(
        kwota="8000",
        termin=date(2026, 11, 25),
        wniosek=date(2026, 12, 23),
        pierwsza=date(2027, 1, 20),
        liczba=3,
    )
    koszt = koszt_rat(_k(), p)
    assert tuple(rata.termin_podany for rata in koszt.raty) == (
        date(2027, 1, 20),
        date(2027, 2, 22),
        date(2027, 3, 22),
    )
    assert tuple(rata.kwota for rata in koszt.raty) == (
        Decimal("2666.67"),
        Decimal("2666.67"),
        Decimal("2666.66"),
    )
    assert koszt.odsetki_do_wniosku.kwota("odsetki").wartosc == Decimal(64)
    assert koszt.oplata == Decimal(68)
    assert koszt.bez_decyzji.kwota("odsetki").wartosc == Decimal(201)

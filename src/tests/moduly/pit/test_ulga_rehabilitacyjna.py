"""Ulga rehabilitacyjna w PIT: limity rodzajów, próg leków w każdym miesiącu, prawo osobno do każdego wydatku i odmowy.

Oczekiwane wartości są z przykładów R01 do R16 w planie, liczone ręcznie z art. 26 ust. 7a do 7e ustawy o PIT.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_odliczenia import DaneRehabilitacji, RodzajRehabilitacji, WydatekRehabilitacyjny
from eliczydlo.moduly.pit.reguly_odliczenia import ULGA_REHABILITACYJNA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

# Rachunki liczone na koniec 2026 roku, kiedy limity obowiązują.
DZIEN = date(2026, 12, 31)

JDG_KPIR_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_KPIR_LINIOWY = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)

BRAK_ODPOWIEDZI = "Brakuje odpowiedzi o orzeczeniu albo dochodzie osoby z niepełnosprawnością."


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _wydatek(
    rodzaj: RodzajRehabilitacji,
    kwota: str,
    *,
    dofinansowanie: str = "0",
    miesiac: int | None = None,
    orzeczenie: bool | None = True,
    dochod: bool | None = True,
) -> WydatekRehabilitacyjny:
    # Domyślnie przy każdym wydatku odpowiedź „tak” na orzeczenie i na dochód osoby w limicie.
    return WydatekRehabilitacyjny(
        rodzaj=rodzaj,
        kwota=Decimal(kwota),
        dofinansowanie=Decimal(dofinansowanie),
        miesiac=miesiac,
        orzeczenie=orzeczenie,
        dochod_osoby_w_limicie=dochod,
    )


def _licz(
    przepisy: Przepisy, *wydatki: WydatekRehabilitacyjny, cechy: Cechy = JDG_KPIR_SKALA
) -> Obliczenie:
    return policz(
        ULGA_REHABILITACYJNA,
        DaneRehabilitacji(wydatki=wydatki),
        cechy=cechy,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )


# R01 do R03: samochód ma limit 2280 zł w roku. Granica 2280 zł przechodzi bez zmian, 2281 zł obcina się do limitu.
@pytest.mark.parametrize(("kwota", "oczekiwane"), [("2279", "2279"), ("2280", "2280"), ("2281", "2280")])
def test_samochod_limit_2280_na_granicy(przepisy: Przepisy, kwota: str, oczekiwane: str) -> None:
    wynik = _licz(przepisy, _wydatek(RodzajRehabilitacji.SAMOCHOD, kwota))
    assert wynik.kwota("odliczenie").wartosc == Decimal(oczekiwane)


# R04 do R06: leki odlicza się tylko nadwyżkę ponad 100 zł w miesiącu, a 100 zł dokładnie daje zero.
@pytest.mark.parametrize(("kwota", "oczekiwane"), [("99", "0"), ("100", "0"), ("101", "1")])
def test_leki_nadwyzka_ponad_100_zl_w_miesiacu(przepisy: Przepisy, kwota: str, oczekiwane: str) -> None:
    wynik = _licz(przepisy, _wydatek(RodzajRehabilitacji.LEKI, kwota, miesiac=5))
    assert wynik.kwota("odliczenie").wartosc == Decimal(oczekiwane)


# R07: próg liczy się osobno dla każdego miesiąca, więc 150 zł w maju i 130 zł w czerwcu daje 50 + 30.
def test_leki_prog_liczy_sie_osobno_w_kazdym_miesiacu(przepisy: Przepisy) -> None:
    wynik = _licz(
        przepisy,
        _wydatek(RodzajRehabilitacji.LEKI, "150", miesiac=5),
        _wydatek(RodzajRehabilitacji.LEKI, "130", miesiac=6),
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal("80")


# R08: turnus bez limitu odlicza się po odjęciu dofinansowania, 3000 minus 1200.
def test_wydatek_bez_limitu_po_odjeciu_dofinansowania(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "3000", dofinansowanie="1200"))
    assert wynik.kwota("odliczenie").wartosc == Decimal("1800")


# R09: każdy z trzech rodzajów z limitem przycina się osobno, a sumę daje 2280 + 2280 + 1000.
def test_kazdy_rodzaj_z_limitem_przycina_sie_osobno(przepisy: Przepisy) -> None:
    wynik = _licz(
        przepisy,
        _wydatek(RodzajRehabilitacji.PIELUCHOMAJTKI, "2500"),
        _wydatek(RodzajRehabilitacji.PRZEWODNIK, "2400"),
        _wydatek(RodzajRehabilitacji.PIES_ASYSTUJACY, "1000"),
    )
    assert wynik.kwota("pieluchomajtki").wartosc == Decimal("2280")
    assert wynik.kwota("przewodnik").wartosc == Decimal("2280")
    assert wynik.kwota("pies").wartosc == Decimal("1000")
    assert wynik.kwota("odliczenie").wartosc == Decimal("5560")


# R10: orzeczenie „nie” daje zero za ten wydatek.
def test_brak_orzeczenia_daje_zero_za_wydatek(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000", orzeczenie=False))
    assert wynik.kwota("odliczenie").wartosc == Decimal("0")


# R11: dochód osoby na utrzymaniu ponad limit daje zero za ten wydatek.
def test_dochod_osoby_ponad_limit_daje_zero(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000", dochod=False))
    assert wynik.kwota("odliczenie").wartosc == Decimal("0")


# R16: prawo bada się osobno dla każdego wydatku, więc wydatek bez prawa nie zeruje tego z prawem.
def test_prawo_do_kazdego_wydatku_osobno(przepisy: Przepisy) -> None:
    wynik = _licz(
        przepisy,
        _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000"),
        _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "500", dochod=False),
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal("1000")


# R12: brak odpowiedzi o orzeczeniu to odmowa ze wskazaniem pola, a nie domyślne „tak”.
def test_brak_odpowiedzi_o_orzeczeniu_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000", orzeczenie=None))
    assert blad.value.kod == "pit.rehabilitacja_brak_odpowiedzi"
    assert blad.value.pole == "wydatki.0.orzeczenie"
    assert blad.value.komunikat == BRAK_ODPOWIEDZI
    assert blad.value.co_dalej == "Uzupełnij pole."


# R13: brak odpowiedzi o dochodzie osoby na utrzymaniu to odmowa ze wskazaniem tego pola.
def test_brak_odpowiedzi_o_dochodzie_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000", dochod=None))
    assert blad.value.kod == "pit.rehabilitacja_brak_odpowiedzi"
    assert blad.value.pole == "wydatki.0.dochod_osoby_w_limicie"
    assert blad.value.komunikat == BRAK_ODPOWIEDZI
    assert blad.value.co_dalej == "Uzupełnij pole."


# R14: lek bez miesiąca nie da się sprawdzić z progiem 100 zł, więc program pyta o miesiąc.
def test_leki_bez_miesiaca_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _wydatek(RodzajRehabilitacji.LEKI, "150", miesiac=None))
    assert blad.value.kod == "pit.leki_brak_miesiaca"
    assert blad.value.pole == "wydatki.0.miesiac"
    assert blad.value.komunikat == "Wydatek na leki nie ma miesiąca."
    assert blad.value.co_dalej == "Podaj miesiąc, bo próg 100 zł liczy się co miesiąc."


# R15: dofinansowanie większe niż wydatek to błąd kwoty, nie ujemne odliczenie.
def test_dofinansowanie_wieksze_niz_wydatek_to_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _wydatek(RodzajRehabilitacji.PIELUCHOMAJTKI, "100", dofinansowanie="101"))
    assert blad.value.kod == "pit.dofinansowanie_za_duze"
    assert blad.value.pole == "wydatki.0.dofinansowanie"
    assert blad.value.komunikat == "Dofinansowanie jest większe niż wydatek."
    assert blad.value.co_dalej == "Popraw kwotę."


# Przy podatku liniowym ulgi rehabilitacyjnej nie ma, więc tabela daje odmowę braku, a nie wynik.
def test_przy_liniowym_ulgi_nie_ma(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _wydatek(RodzajRehabilitacji.BEZ_LIMITU, "1000"), cechy=JDG_KPIR_LINIOWY)
    assert blad.value.kod == "pit.odliczenie_nie_dla_liniowego"

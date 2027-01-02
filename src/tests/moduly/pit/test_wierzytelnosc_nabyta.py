"""Nabyte wierzytelności (art. 24e ustawy o PIT): pakiet i pojedyncza, spłata w częściach, spłata całości i strata."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit import operacje
from eliczydlo.moduly.pit.dane_wydatki import DaneNabytejWierzytelnosci, Nabycie
from eliczydlo.moduly.pit.reguly_wydatki import WIERZYTELNOSC_NABYTA
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

# Ostatni dzień okresu, od którego zależy stan prawny. Wierzytelności z przykładów są z okresu stycznia 2025 r.
DZIEN = date(2025, 1, 31)

JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    nabycie: Nabycie = Nabycie.PAKIET,
    liczba: int = 100,
    cena: str = "0",
    przychod: str = "0",
    oplaty: str = "0",
    potracone: str = "0",
) -> DaneNabytejWierzytelnosci:
    return DaneNabytejWierzytelnosci(
        nabycie=nabycie,
        liczba=liczba,
        cena=Decimal(cena),
        przychod_okresu=Decimal(przychod),
        oplaty_i_odsetki=Decimal(oplaty),
        potracone_wczesniej=Decimal(potracone),
    )


def _policz(
    przepisy: Przepisy,
    dane: DaneNabytejWierzytelnosci,
    *,
    cechy: Cechy = JDG_KPIR_SKALA,
) -> Obliczenie:
    return policz(WIERZYTELNOSC_NABYTA, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


# Spłata w częściach: z ceny 10 000 zł wpłynęło w okresie 4 000 zł. Koszt idzie tylko do wysokości przychodu,
# więc dochodu nie ma, a reszta ceny nie staje się kosztem w tym okresie.
def test_splata_w_czesciach_daje_koszt_do_wysokosci_przychodu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(liczba=100, cena="10000", przychod="4000"))
    assert wynik.kwota("koszt").wartosc == Decimal("4000")
    assert wynik.kwota("dochod").wartosc == Decimal("0")
    assert wynik.kwota("poza_rozliczeniem").wartosc == Decimal("0")


# Spłata całości: z poprzednich okresów potrącono 4 000 zł, więc zostaje 6 000 zł ceny, a w okresie wpłynęło 7 000 zł.
# Cała pozostała cena idzie w koszt, a nadwyżka przychodu ponad nią jest dochodem.
def test_splata_calosci_daje_koszt_pozostalej_ceny_i_dochod(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(liczba=101, cena="10000", przychod="7000", potracone="4000"))
    assert wynik.kwota("koszt").wartosc == Decimal("6000")
    assert wynik.kwota("dochod").wartosc == Decimal("1000")


# Strata: cena 1 000 zł nie została w ogóle spłacona w okresie. Koszt i dochód są zerem, a program nie liczy
# ujemnego dochodu, bo koszt nigdy nie przekracza przychodu (art. 24e ust. 4).
def test_strata_bez_splaty_daje_zero_koszt_i_zero_dochod(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(nabycie=Nabycie.POJEDYNCZA, cena="1000", przychod="0"))
    assert wynik.kwota("koszt").wartosc == Decimal("0")
    assert wynik.kwota("dochod").wartosc == Decimal("0")


# Pojedyncza wierzytelność: przychód 1 200 zł, cena 1 000 zł, odsetki po nabyciu 50 zł. Odsetki stoją poza rozliczeniem.
def test_pojedyncza_z_odsetkami_daje_koszt_dochod_i_poza_rozliczeniem(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(nabycie=Nabycie.POJEDYNCZA, cena="1000", przychod="1200", oplaty="50"))
    assert wynik.kwota("koszt").wartosc == Decimal("1000")
    assert wynik.kwota("dochod").wartosc == Decimal("200")
    assert wynik.kwota("poza_rozliczeniem").wartosc == Decimal("50")
    assert wynik.ustalenie("nabycie").przepisy[0].jednostka == "art. 24e ust. 5"


# Pakiet ma próg 100 wierzytelności, więc 99 to odmowa z polem liczba.
def test_pakiet_99_wierzytelnosci_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(liczba=99, cena="10000", przychod="4000"))
    assert blad.value.kod == "pit.pakiet_za_maly"
    assert blad.value.pole == "liczba"


# Potrącony koszt większy niż cena to błąd danych, więc program odmawia zamiast liczyć ujemną cenę pozostałą.
def test_potracono_wiecej_niz_cena_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(nabycie=Nabycie.POJEDYNCZA, cena="1000", potracone="1001"))
    assert blad.value.kod == "pit.potracono_za_duzo"
    assert blad.value.pole == "potracone_wczesniej"


# Ujemny przychód to zwrot, a zwrot zapisuje się stornem, więc program go nie przyjmuje.
def test_przychod_ujemny_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(nabycie=Nabycie.POJEDYNCZA, cena="1000", przychod="-1"))
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "przychod_okresu"


# Ryczałt nie ustala kosztów, więc wierzytelność przy nim odmawia kodem wiersza, a nie liczy.
def test_ryczalt_odmawia_bez_kosztow(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(nabycie=Nabycie.POJEDYNCZA, cena="1000", przychod="1200"), cechy=RYCZALT)
    assert blad.value.kod == "pit.ryczalt_bez_kosztow"


# Każdy dopuszczalny zestaw cech firmy ma wiersz, więc tabela buduje się i odpowiada bez wyjątku.
@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_wybor_odpowiada_dla_kazdego_zestawu_firmy(cechy: Cechy) -> None:
    assert WIERZYTELNOSC_NABYTA.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


# Operacja jest tylko odczytem i ma dzień oraz dostępność, żeby ekran pokazał ją we właściwym dniu.
def test_operacja_wierzytelnosc_nabyta_jest_odczytem_z_dniem_i_dostepnoscia() -> None:
    wybrane = [operacja for operacja in operacje.OPERACJE if operacja.klucz == "pit.wierzytelnosc_nabyta"]
    assert len(wybrane) == 1
    operacja = wybrane[0]
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.dzien is not None
    assert operacja.dostepnosc is not None

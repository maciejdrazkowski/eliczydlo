"""Korekta zapisów i uproszczenia formy: przykłady 1 do 9 z opisu kroku N08-2-15, każdy punkt ma osobny test.

Wartości są z opisu kroku i z przykładów przepisane ręcznie. Przepisy czytamy z `przepisy/`, ale reguły ich nie potrzebują.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ksiegi.dane_korekta import DaneFormy, DaneKorekty
from eliczydlo.moduly.ksiegi.podstawy import OD, UOR_25_1_2, UOR_25_2, UOR_32_7, UOR_32_8_2, UOR_39_6, UOR_39_7_2
from eliczydlo.moduly.ksiegi.reguly_korekta import WYBOR_KOREKTA_ZAPISOW
from eliczydlo.moduly.ksiegi.reguly_uproszczenia_formy import OD as OD_FORMY
from eliczydlo.moduly.ksiegi.reguly_uproszczenia_formy import WYBOR_UPROSZCZENIA_FORMY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Dzień w trakcie roku 2026, w którym obowiązują już wszystkie ustalenia z przepisów.
DZIEN = date(2026, 12, 31)

# Cechy z przykładów: spółka z o.o. z księgami, JDG z księgami na podatku liniowym i s.c. zwolnione z VAT.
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


def _korekta(najmniejsza: str, najwieksza: str, *, dzien: date = DZIEN, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    dane = DaneKorekty(najmniejsza=Decimal(najmniejsza), najwieksza=Decimal(najwieksza))
    return policz(WYBOR_KOREKTA_ZAPISOW, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _korekta_odmowa(najmniejsza: str, najwieksza: str) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _korekta(najmniejsza, najwieksza)
    return blad.value


def _formy(*, dzien: date = DZIEN, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    return policz(WYBOR_UPROSZCZENIA_FORMY, DaneFormy(), cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def test_korekta_1_kwoty_tylko_dodatnie_sa_dopuszczone() -> None:
    wynik = _korekta("0.01", "5.00")
    assert wynik.ustalenie("tylko_dodatnie").wartosc is True
    assert wynik.ustalenie("tylko_ujemne").wartosc is False
    assert wynik.ustalenie("tylko_dodatnie").przepisy == (UOR_25_1_2, UOR_25_2)


def test_korekta_2_zero_i_dodatnia_daje_odmowe_mieszanych_znakow() -> None:
    blad = _korekta_odmowa("0.00", "0.01")
    assert blad.kod == "ksiegi.korekta_mieszane_znaki"
    assert blad.pole == "najmniejsza"


def test_korekta_3_ujemna_i_zero_daje_odmowe_mieszanych_znakow() -> None:
    blad = _korekta_odmowa("-0.01", "0.00")
    assert blad.kod == "ksiegi.korekta_mieszane_znaki"
    assert blad.pole == "najmniejsza"


def test_korekta_4_kwoty_tylko_ujemne_sa_dopuszczone() -> None:
    wynik = _korekta("-5.00", "-0.01")
    assert wynik.ustalenie("tylko_dodatnie").wartosc is False
    assert wynik.ustalenie("tylko_ujemne").wartosc is True


def test_korekta_5_ujemna_i_dodatnia_daje_odmowe_mieszanych_znakow() -> None:
    blad = _korekta_odmowa("-0.01", "0.01")
    assert blad.kod == "ksiegi.korekta_mieszane_znaki"
    assert blad.pole == "najmniejsza"


def test_korekta_9_pierwszy_dzien_okna_liczy_jak_przyklad_1() -> None:
    wynik = _korekta("0.01", "5.00", dzien=OD)
    assert wynik.ustalenie("tylko_dodatnie").wartosc is True
    assert wynik.ustalenie("tylko_ujemne").wartosc is False


def test_korekta_dzien_przed_oknem_daje_brak_reguly() -> None:
    dane = DaneKorekty(najmniejsza=Decimal("0.01"), najwieksza=Decimal("5.00"))
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_KOREKTA_ZAPISOW, dane, cechy=SPOLKA_ZOO, na_dzien=date(2026, 3, 25), przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_korekta_firma_z_kpir_odmawia_braku_ksiag() -> None:
    dane = DaneKorekty(najmniejsza=Decimal("0.01"), najwieksza=Decimal("5.00"))
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_KOREKTA_ZAPISOW, dane, cechy=JDG_KPIR, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_formy_6_spolka_z_oo_wylacza_amortyzacje_i_rmk() -> None:
    wynik = _formy(cechy=SPOLKA_ZOO)
    amortyzacja = wynik.ustalenie("forma_dopuszcza_amortyzacje_podatkowa")
    rmk = wynik.ustalenie("forma_dopuszcza_pominiecie_rmk")
    assert amortyzacja.wartosc is False
    assert amortyzacja.przepisy == (UOR_32_8_2,)
    assert rmk.wartosc is False
    assert rmk.przepisy == (UOR_39_7_2,)


def test_formy_7_jdg_dopuszcza_amortyzacje_i_rmk() -> None:
    wynik = _formy(cechy=JDG)
    amortyzacja = wynik.ustalenie("forma_dopuszcza_amortyzacje_podatkowa")
    rmk = wynik.ustalenie("forma_dopuszcza_pominiecie_rmk")
    assert amortyzacja.wartosc is True
    assert amortyzacja.przepisy == (UOR_32_7,)
    assert rmk.wartosc is True
    assert rmk.przepisy == (UOR_39_6,)


def test_formy_8_spolka_cywilna_dopuszcza_amortyzacje_i_rmk() -> None:
    wynik = _formy(cechy=SPOLKA_CYWILNA)
    assert wynik.ustalenie("forma_dopuszcza_amortyzacje_podatkowa").wartosc is True
    assert wynik.ustalenie("forma_dopuszcza_pominiecie_rmk").wartosc is True


def test_formy_9_pierwszy_dzien_okna_liczy_jak_przyklad_7() -> None:
    wynik = _formy(dzien=OD_FORMY, cechy=JDG)
    assert wynik.ustalenie("forma_dopuszcza_amortyzacje_podatkowa").wartosc is True
    assert wynik.ustalenie("forma_dopuszcza_pominiecie_rmk").wartosc is True


def test_formy_dzien_przed_oknem_daje_brak_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _formy(dzien=date(2026, 3, 25), cechy=JDG)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_formy_firma_z_kpir_odmawia_braku_ksiag() -> None:
    with pytest.raises(Odmowa) as blad:
        _formy(cechy=JDG_KPIR)
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"

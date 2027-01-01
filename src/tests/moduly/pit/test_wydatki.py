"""Czy wydatek jest kosztem: każdy rodzaj z art. 23 ust. 1, odpowiedzi brakujące i kwota ujemna, wybór po cechach."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit import operacje
from eliczydlo.moduly.pit.dane_wydatki import DaneWydatku, RodzajWydatku
from eliczydlo.moduly.pit.reguly_wydatki import WYLACZENIE_KOSZTU
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

# Dzień w trakcie obowiązywania reguły, żeby test nie zależał od jej początku.
DZIEN = date(2026, 6, 30)

JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
WSPOLNIK_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _wydatek(
    rodzaj: RodzajWydatku,
    kwota: str = "1000",
    inwestycja_trwa: bool | None = None,
    ubytek_zwolniony_z_akcyzy: bool | None = None,
) -> DaneWydatku:
    return DaneWydatku(
        rodzaj=rodzaj,
        kwota=Decimal(kwota),
        inwestycja_trwa=inwestycja_trwa,
        ubytek_zwolniony_z_akcyzy=ubytek_zwolniony_z_akcyzy,
    )


def _policz(
    przepisy: Przepisy,
    wydatek: DaneWydatku,
    *,
    cechy: Cechy = JDG_KPIR_SKALA,
    dzien: date = DZIEN,
) -> Obliczenie:
    return policz(WYLACZENIE_KOSZTU, wydatek, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


# Wydatki, których koszt wyłącza art. 23 ust. 1 pkt 15, 19, 23 i 37, dają zero z podstawą tego punktu.
@pytest.mark.parametrize(
    ("rodzaj", "podstawa"),
    [
        (RodzajWydatku.REPREZENTACJA, "art. 23 ust. 1 pkt 23"),
        (RodzajWydatku.GRZYWNA, "art. 23 ust. 1 pkt 15"),
        (RodzajWydatku.KARA_ZA_WADY_LUB_ZWLOKE, "art. 23 ust. 1 pkt 19"),
        (RodzajWydatku.SKLADKI_OD_NAGROD_Z_ZYSKU, "art. 23 ust. 1 pkt 37"),
    ],
)
def test_wylaczone_rodzaje_daja_zero(przepisy: Przepisy, rodzaj: RodzajWydatku, podstawa: str) -> None:
    wynik = _policz(przepisy, _wydatek(rodzaj))
    assert wynik.kwota("koszt").wartosc == Decimal("0")
    assert wynik.ustalenie("jest_kosztem").wartosc is False
    assert wynik.ustalenie("jest_kosztem").przepisy[0].jednostka == podstawa


# Kara umowna spoza wyliczenia w pkt 19 nie jest wymieniona w przepisie, więc zostaje kosztem w pełnej kwocie.
def test_kara_umowna_inna_zostaje_kosztem(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.KARA_UMOWNA_INNA))
    assert wynik.kwota("koszt").wartosc == Decimal("1000")
    assert wynik.ustalenie("jest_kosztem").wartosc is True


# Odsetki od pożyczki na inwestycję wyłącza pkt 33 tylko w czasie trwania inwestycji.
def test_finansowanie_inwestycji_trwajacej_daje_zero(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.FINANSOWANIE_INWESTYCJI, inwestycja_trwa=True))
    assert wynik.kwota("koszt").wartosc == Decimal("0")


def test_finansowanie_inwestycji_zakonczonej_daje_kwote(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.FINANSOWANIE_INWESTYCJI, inwestycja_trwa=False))
    assert wynik.kwota("koszt").wartosc == Decimal("1000")


# Brak odpowiedzi o inwestycję to odmowa ze wskazanym polem, a nie zero ani „nie”.
def test_finansowanie_bez_odpowiedzi_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _wydatek(RodzajWydatku.FINANSOWANIE_INWESTYCJI, inwestycja_trwa=None))
    assert blad.value.kod == "pit.wydatek_brak_odpowiedzi"
    assert blad.value.pole == "inwestycja_trwa"


# Wydatek na papiery wartościowe nie jest kosztem w tym roku, a koszt pojawia się przy zbyciu.
def test_papiery_wartosciowe_daja_zero_i_koszt_przy_zbyciu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.PAPIERY_WARTOSCIOWE))
    assert wynik.kwota("koszt").wartosc == Decimal("0")
    assert wynik.ustalenie("jest_kosztem").wartosc is False
    assert wynik.ustalenie("koszt_przy_zbyciu").wartosc is True
    assert wynik.ustalenie("koszt_przy_zbyciu").przepisy[0].jednostka == "art. 23 ust. 1 pkt 38"


# Ubytek akcyzowy jest kosztem tylko wtedy, gdy zwolniono go z akcyzy, bo pkt 44 wyklucza ubytki nieobjęte zwolnieniem.
def test_ubytek_akcyzowy_zwolniony_jest_kosztem(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.UBYTEK_AKCYZOWY, ubytek_zwolniony_z_akcyzy=True))
    assert wynik.kwota("koszt").wartosc == Decimal("1000")


def test_ubytek_akcyzowy_niezwolniony_daje_zero(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.UBYTEK_AKCYZOWY, ubytek_zwolniony_z_akcyzy=False))
    assert wynik.kwota("koszt").wartosc == Decimal("0")


def test_ubytek_akcyzowy_bez_odpowiedzi_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _wydatek(RodzajWydatku.UBYTEK_AKCYZOWY, ubytek_zwolniony_z_akcyzy=None))
    assert blad.value.kod == "pit.wydatek_brak_odpowiedzi"
    assert blad.value.pole == "ubytek_zwolniony_z_akcyzy"


# Zwrot wydatku zapisuje się stornem, więc ujemna kwota to odmowa z polem kwota.
def test_kwota_ujemna_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _wydatek(RodzajWydatku.GRZYWNA, kwota="-5"))
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "kwota"


# Wspólnik spółki cywilnej z KPiR liczy tę samą regułę co firma na skali.
def test_wspolnik_z_kpir_liczy_koszt(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _wydatek(RodzajWydatku.KARA_UMOWNA_INNA, kwota="250"), cechy=WSPOLNIK_KPIR)
    assert wynik.kwota("koszt").wartosc == Decimal("250")


# Ryczałt i spółka z o.o. nie mają dochodu do liczenia kosztów, więc program odmawia z kodem wiersza.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (RYCZALT, "pit.ryczalt_bez_kosztow"),
        (SPOLKA_ZOO, "pit.podatnik_nie_osoba"),
    ],
)
def test_formy_bez_kosztow_odmawiaja_z_kodem_wiersza(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _wydatek(RodzajWydatku.KARA_UMOWNA_INNA), cechy=cechy)
    assert blad.value.kod == kod


# Przed początkiem reguły program nie zna brzmienia przepisu, więc odmawia brakiem reguły.
def test_dzien_przed_poczatkiem_reguly_odmawia(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _wydatek(RodzajWydatku.GRZYWNA), dzien=date(2024, 2, 5))
    assert blad.value.kod == "przepisy.brak_reguly"


# Każdy dopuszczalny zestaw cech firmy ma wiersz, więc tabela buduje się i odpowiada bez wyjątku.
@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_wybor_odpowiada_dla_kazdego_zestawu_firmy(cechy: Cechy) -> None:
    assert WYLACZENIE_KOSZTU.dostepnosc(cechy, DZIEN).stan in {Stan.LICZY, Stan.NIE_DOTYCZY}


# Operacja sprawdzenia jest tylko odczytem i ma dzień oraz dostępność, żeby menu pokazało ją we właściwym dniu.
def test_operacja_wydatek_koszt_jest_odczytem_z_dniem_i_dostepnoscia() -> None:
    wybrane = [operacja for operacja in operacje.OPERACJE if operacja.klucz == "pit.wydatek_koszt"]
    assert len(wybrane) == 1
    operacja = wybrane[0]
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.dzien is not None
    assert operacja.dostepnosc is not None

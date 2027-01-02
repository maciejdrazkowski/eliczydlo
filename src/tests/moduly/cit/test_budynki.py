"""Podatek od przychodów z budynków CIT: przykłady `cit/budynki` 001 do 015 kroku N09-1-5 i rejestr operacji.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-1z4.przyklady.md`), bez poprawek. Dane są fikcyjne.
Powierzchnie podaje się w procentach, czyli całkowita to 100, a oddana i społeczna są jej procentami.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_budynki import Budynek, DaneBudynki
from eliczydlo.moduly.cit.operacje_budynki import OPERACJE_BUDYNKI
from eliczydlo.moduly.cit.reguly_budynki import WYBOR_BUDYNKI
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
NA_DZIEN = date(2026, 12, 31)
KONIEC_LISTOPADA = date(2026, 11, 30)


def _budynek(
    wartosc: str,
    oddana: str = "100",
    spoleczna: str = "0",
    calkowita: str = "100",
    zwolniony: bool = False,
) -> Budynek:
    return Budynek(
        nazwa="Budynek",
        wartosc_poczatkowa=Decimal(wartosc),
        powierzchnia=Decimal(calkowita),
        powierzchnia_oddana=Decimal(oddana),
        powierzchnia_spoleczna=Decimal(spoleczna),
        zwolniony_program=zwolniony,
    )


def _licz(
    budynki: tuple[Budynek, ...],
    powiazane: str = "0",
    koniec: date = KONIEC_LISTOPADA,
) -> Obliczenie:
    dane = DaneBudynki(koniec_miesiaca=koniec, budynki=budynki, przychody_powiazanych=Decimal(powiazane))
    return policz(WYBOR_BUDYNKI, dane, cechy=SPOLKA_CIT, na_dzien=NA_DZIEN, przepisy=wczytaj_przepisy())


# Przykłady 001 do 012, 014 i 015: podatek za miesiąc, art. 24b ust. 1, 6 do 9 i 11.
@pytest.mark.parametrize(
    ("budynki", "powiazane", "podatek"),
    [
        pytest.param((_budynek("15000000"),), "0", "1750", id="001"),
        pytest.param((_budynek("200000000", oddana="4"),), "0", "0", id="002"),
        pytest.param((_budynek("200000000", oddana="5"),), "0", "0", id="003"),
        pytest.param((_budynek("200000000", oddana="6"),), "0", "700", id="004"),
        pytest.param((_budynek("9000000"),), "0", "0", id="005"),
        pytest.param((_budynek("15000000"),), "15000000", "3500", id="006"),
        pytest.param((_budynek("20000000", spoleczna="20"),), "0", "2100", id="007"),
        pytest.param((_budynek("10030000"),), "0", "11", id="008"),
        pytest.param((_budynek("10001257"),), "0", "0", id="009"),
        pytest.param((_budynek("10000002.50"),), "0", "0", id="010"),
        pytest.param((_budynek("10000002.45"),), "0", "0", id="011"),
        pytest.param((_budynek("15000000", zwolniony=True),), "0", "0", id="012"),
        pytest.param((_budynek("50000000", oddana="60", spoleczna="20"),), "0", "4900", id="014"),
    ],
)
def test_podatek_jak_w_przykladach(budynki: tuple[Budynek, ...], powiazane: str, podatek: str) -> None:
    assert _licz(budynki, powiazane).kwota("podatek").wartosc == Decimal(podatek)


# Przykład 006: kwota wolna przypada proporcjonalnie do przychodów powiązanych, 10 000 000 × 15/30 = 5 000 000.
def test_przyklad_006_kwota_wolna_proporcjonalna() -> None:
    wynik = _licz((_budynek("15000000"),), "15000000")
    assert wynik.kwota("kwota_wolna").wartosc == Decimal("5000000")
    assert wynik.kwota("podstawa").wartosc == Decimal("10000000")


# Przykład 010 i 011: podstawa zaokrąglona do pełnych złotych, 2,50 zł daje 3 zł, a 2,45 zł daje 2 zł.
def test_przyklad_010_podstawa_zaokraglona_w_gore() -> None:
    assert _licz((_budynek("10000002.50"),)).kwota("podstawa").wartosc == Decimal("3")


def test_przyklad_011_podstawa_zaokraglona_w_dol() -> None:
    assert _licz((_budynek("10000002.45"),)).kwota("podstawa").wartosc == Decimal("2")


# Przykład 013: oddana powierzchnia większa od całkowitej to odmowa, a nie podatek zero.
def test_przyklad_013_oddana_wieksza_niz_calkowita_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz((_budynek("200000000", oddana="110"),))
    assert blad.value.kod == "cit.powierzchnia_bledna"
    assert blad.value.pole == "budynki.0.powierzchnia_oddana"


# Przykład 015: termin za marzec 2026 to 20.04.2026, poniedziałek, więc bez przesunięcia.
def test_przyklad_015_termin_za_marzec() -> None:
    wynik = _licz((_budynek("15000000"),), koniec=date(2026, 3, 31))
    assert wynik.kwota("podatek").wartosc == Decimal("1750")
    termin = wynik.termin("cit.budynki_termin")
    assert termin is not None
    assert termin.dzien == date(2026, 4, 20)


def test_operacje_budynki_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_BUDYNKI}
    assert skutki == {"cit.budynki_odpowiedz": "ZAPIS", "cit.budynki_zapisz": "ZAPIS", "cit.budynki_pokaz": "ODCZYT"}

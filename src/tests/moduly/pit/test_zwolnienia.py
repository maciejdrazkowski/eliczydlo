"""Zwolnienie przychodów z pkt 152 do 154 i koszty przy zwolnieniu: wiersze Y01 do Y29 i Q01 do Q03 z opisu kroku.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie liczone tym samym kodem.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zwolnienia import (
    DaneKosztowPracowniczych,
    DaneZwolnienia,
    Plec,
    Powrot,
    PrzychodDnia,
    Rodzina,
    Senior,
)
from eliczydlo.moduly.pit.reguly_zwolnienia import KOSZTY_PRZY_ZWOLNIENIU, ZWOLNIENIE_PRZYCHODOW
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)

DZIEN_ROKU = date(2026, 6, 1)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _przychod(dzien: date, kwota: str, licznik: int = 1, mianownik: int = 1) -> PrzychodDnia:
    return PrzychodDnia(
        dzien=dzien, kwota=Decimal(kwota), udzial_licznik=licznik, udzial_mianownik=mianownik
    )


def _dane(
    *przychody: PrzychodDnia,
    u_platnikow: str = "0",
    powrot: Powrot | None = None,
    rodzina: Rodzina | None = None,
    senior: Senior | None = None,
) -> DaneZwolnienia:
    return DaneZwolnienia(
        przychody=tuple(przychody),
        zwolnione_u_platnikow=Decimal(u_platnikow),
        powrot=powrot,
        rodzina=rodzina,
        senior=senior,
    )


def _policz(
    przepisy: Przepisy, dane: DaneZwolnienia, *, rok: int = 2026, cechy: Cechy = JDG_SKALA
) -> Obliczenie:
    return policz(ZWOLNIENIE_PRZYCHODOW, dane, cechy=cechy, na_dzien=date(rok, 12, 31), przepisy=przepisy)


def _kwota(wynik: Obliczenie, klucz: str) -> Decimal:
    return wynik.kwota(klucz).wartosc


# Y01 do Y03: rodzina z czworgiem dzieci w 2026 r. Limit 85 528 zł wyczerpuje się na kwocie z Y02.
@pytest.mark.parametrize(
    ("wiersz", "przychod", "zwolnione", "limit_pozostaly"),
    [("Y01", "85527", "85527", "1"), ("Y02", "85528", "85528", "0"), ("Y03", "85529", "85528", "0")],
)
def test_rodzina_czworo_dzieci_limit_2026(
    przepisy: Przepisy, wiersz: str, przychod: str, zwolnione: str, limit_pozostaly: str
) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, przychod), rodzina=Rodzina(4)))
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal(zwolnione), wiersz
    assert _kwota(wynik, "limit_pozostaly") == Decimal(limit_pozostaly), wiersz


# Y04: w 2025 r. ten sam tytuł, a przychód 50 000 zł zostawia 35 528 zł limitu.
def test_y04_rodzina_2025_limit_pozostaly(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "50000"), rodzina=Rodzina(4)), rok=2025)
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("50000")
    assert _kwota(wynik, "limit_pozostaly") == Decimal("35528")


# Y05 do Y07: trzy dzieci to za mało, cztery i pięć daje zwolnienie.
@pytest.mark.parametrize(
    ("wiersz", "dzieci", "zwolnione"),
    [("Y05", 3, "0"), ("Y06", 4, "10000"), ("Y07", 5, "10000")],
)
def test_rodzina_liczba_dzieci_prog(przepisy: Przepisy, wiersz: str, dzieci: int, zwolnione: str) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), rodzina=Rodzina(dzieci)))
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal(zwolnione), wiersz


# Y08 do Y11: czteroletnie okno po powrocie. Numer roku liczy się od roku pierwszego (ust. 43).
@pytest.mark.parametrize(
    ("wiersz", "rok_przeniesienia", "od_nastepnego", "zwolnione"),
    [
        ("Y08", 2023, False, "10000"),
        ("Y09", 2022, False, "0"),
        ("Y10", 2022, True, "10000"),
        ("Y11", 2024, False, "10000"),
    ],
)
def test_powrot_okno_czterech_lat(
    przepisy: Przepisy, wiersz: str, rok_przeniesienia: int, od_nastepnego: bool, zwolnione: str
) -> None:
    powrot = Powrot(rok_przeniesienia=rok_przeniesienia, od_nastepnego_roku=od_nastepnego, warunki=True)
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), powrot=powrot))
    assert _kwota(wynik, "zwolnione_powrot") == Decimal(zwolnione), wiersz


# Y12: mężczyzna kończy 65 lat 15.06.2026. Liczy się dzień po urodzinach, więc 16.06 to 3 000 zł.
def test_y12_senior_mezczyzna_liczy_od_dnia_po_urodzinach(przepisy: Przepisy) -> None:
    senior = Senior(
        plec=Plec.MEZCZYZNA, data_urodzenia=date(1961, 6, 15), ubezpieczony=True, pobiera_swiadczenie=False
    )
    dane = _dane(
        _przychod(date(2026, 6, 14), "1000"),
        _przychod(date(2026, 6, 15), "2000"),
        _przychod(date(2026, 6, 16), "3000"),
        senior=senior,
    )
    wynik = _policz(przepisy, dane)
    assert wynik.ustalenie("wiek").wartosc == date(2026, 6, 15)
    assert _kwota(wynik, "zwolnione_senior") == Decimal("3000")


# Y13: kobieta kończy 60 lat 15.06.2026, a przychód z samego dnia urodzin się nie liczy.
def test_y13_senior_dzien_urodzin_zero(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.KOBIETA, data_urodzenia=date(1966, 6, 15), ubezpieczony=True, pobiera_swiadczenie=False)
    wynik = _policz(przepisy, _dane(_przychod(date(2026, 6, 15), "2000"), senior=senior))
    assert _kwota(wynik, "zwolnione_senior") == Decimal("0")


# R043 W1: korekta po dniu urodzin daje ujemną sumę po wieku. Zwolnienie seniora nie może być ujemne ani zwiększać limitu.
def test_senior_ujemna_suma_po_wieku_daje_zero(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.MEZCZYZNA, data_urodzenia=date(1961, 6, 30), ubezpieczony=True, pobiera_swiadczenie=False)
    dane = _dane(_przychod(date(2026, 3, 10), "50000"), _przychod(date(2026, 8, 5), "-10000"), senior=senior)
    wynik = _policz(przepisy, dane)
    assert _kwota(wynik, "zwolnione_senior") == Decimal("0")
    assert _kwota(wynik, "limit_pozostaly") == Decimal("85528")


# Y14: u płatników 40 000 zł zostawia 45 528 zł limitu, więc rodzina dostaje tylko tyle.
def test_y14_rodzina_z_kwota_u_platnikow(przepisy: Przepisy) -> None:
    wynik = _policz(
        przepisy, _dane(_przychod(DZIEN_ROKU, "60000"), u_platnikow="40000", rodzina=Rodzina(4))
    )
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("45528")
    assert _kwota(wynik, "limit_pozostaly") == Decimal("0")


# Y15: powrót i rodzina wspólnie. Powrót bierze cały limit, więc rodzina dostaje zero.
# Rok przeniesienia 2026 i warunki spełnione nie są w opisie: wybrano je, żeby powrót miał numer roku 1.
def test_y15_powrot_przed_rodzina_wyczerpuje_limit(przepisy: Przepisy) -> None:
    powrot = Powrot(rok_przeniesienia=2026, od_nastepnego_roku=False, warunki=True)
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "90000"), powrot=powrot, rodzina=Rodzina(4)))
    assert _kwota(wynik, "zwolnione_powrot") == Decimal("85528")
    assert _kwota(wynik, "zwolnione_rodzina") == Decimal("0")


# Y16 do Y19: brak prawa do tytułu daje zero, a bez żadnego tytułu prawo jest fałszem.
def test_y16_senior_pobiera_swiadczenie_zero(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.MEZCZYZNA, data_urodzenia=date(1950, 1, 1), ubezpieczony=True, pobiera_swiadczenie=True)
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), senior=senior))
    assert _kwota(wynik, "zwolnione_senior") == Decimal("0")


def test_y17_senior_nieubezpieczony_zero(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.MEZCZYZNA, data_urodzenia=date(1950, 1, 1), ubezpieczony=False, pobiera_swiadczenie=False)
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), senior=senior))
    assert _kwota(wynik, "zwolnione_senior") == Decimal("0")


def test_y18_powrot_warunki_niespelnione_zero(przepisy: Przepisy) -> None:
    powrot = Powrot(rok_przeniesienia=2026, od_nastepnego_roku=False, warunki=False)
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), powrot=powrot))
    assert _kwota(wynik, "zwolnione_powrot") == Decimal("0")


def test_y19_brak_tytulow_zero_i_prawo_falsz(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000")))
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("0")
    assert wynik.ustalenie("prawo").wartosc is False


# Brak całego tytułu w danych to „podatnik nie zgłosił tego tytułu”, a nie brak odpowiedzi.
@pytest.mark.parametrize("klucz", ["prawo_powrot", "prawo_rodzina", "prawo_senior"])
def test_brak_tytulu_opisuje_zgloszenie(przepisy: Przepisy, klucz: str) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000")))
    assert wynik.ustalenie(klucz).opis == "Podatnik nie zgłosił tego tytułu."


# Y20 do Y22: brak odpowiedzi na warunek tytułu to odmowa, a nie zgadywanie.
def test_y20_powrot_brak_warunkow_odmowa(przepisy: Przepisy) -> None:
    powrot = Powrot(rok_przeniesienia=2026, od_nastepnego_roku=False, warunki=None)
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), powrot=powrot))
    assert blad.value.kod == "pit.zwolnienie_brak_odpowiedzi"
    assert blad.value.pole == "powrot.warunki"


def test_y21_senior_brak_ubezpieczenia_odmowa(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.KOBIETA, data_urodzenia=date(1950, 1, 1), ubezpieczony=None, pobiera_swiadczenie=False)
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), senior=senior))
    assert blad.value.kod == "pit.zwolnienie_brak_odpowiedzi"
    assert blad.value.pole == "senior.ubezpieczony"


def test_y22_senior_brak_swiadczenia_odmowa(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.MEZCZYZNA, data_urodzenia=date(1950, 1, 1), ubezpieczony=True, pobiera_swiadczenie=None)
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), senior=senior))
    assert blad.value.kod == "pit.zwolnienie_brak_odpowiedzi"
    assert blad.value.pole == "senior.pobiera_swiadczenie"


# Y23: kwota u płatników 85 529 przekracza roczny limit 85 528 zł.
def test_y23_u_platnikow_ponad_limit_odmowa(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(
            przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), u_platnikow="85529", rodzina=Rodzina(4))
        )
    assert blad.value.kod == "pit.zwolnienie_u_platnikow_ponad_limit"
    assert blad.value.pole == "zwolnione_u_platnikow"


# Y24 i Y25: przy podatku liniowym i ryczałcie ta sama funkcja daje tę samą kwotę.
@pytest.mark.parametrize(
    ("wiersz", "cechy"),
    [("Y24", JDG_LINIOWY), ("Y25", JDG_RYCZALT)],
)
def test_liniowy_i_ryczalt_ta_sama_funkcja(przepisy: Przepisy, wiersz: str, cechy: Cechy) -> None:
    wynik = _policz(przepisy, _dane(_przychod(DZIEN_ROKU, "10000"), rodzina=Rodzina(4)), cechy=cechy)
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("10000"), wiersz


# Y26: dzień po urodzinach seniorki liczy się w całości.
def test_y26_senior_dzien_po_urodzinach(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.KOBIETA, data_urodzenia=date(1966, 6, 15), ubezpieczony=True, pobiera_swiadczenie=False)
    wynik = _policz(przepisy, _dane(_przychod(date(2026, 6, 16), "2000"), senior=senior))
    assert _kwota(wynik, "zwolnione_senior") == Decimal("2000")


# Y27 i Y28: udział dzieli się po zsumowaniu i zaokrągla do grosza (połowa w górę).
def test_y27_udzial_jedna_druga_zaokraglenie_w_gore(przepisy: Przepisy) -> None:
    dane = _dane(_przychod(DZIEN_ROKU, "10000.01", 1, 2), rodzina=Rodzina(4))
    wynik = _policz(przepisy, dane)
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("5000.01")


def test_y28_udzial_jedna_trzecia_zaokraglenie(przepisy: Przepisy) -> None:
    dane = _dane(_przychod(DZIEN_ROKU, "10000", 1, 3), rodzina=Rodzina(4))
    wynik = _policz(przepisy, dane)
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("3333.33")


# Y29: storno większe od przychodów daje przychód roku ujemny, a zwolnienie wynosi zero.
def test_y29_przychod_ujemny_zwolnienie_zero(przepisy: Przepisy) -> None:
    dane = _dane(
        _przychod(date(2026, 3, 1), "1000"),
        _przychod(date(2026, 7, 1), "-1500"),
        rodzina=Rodzina(4),
    )
    wynik = _policz(przepisy, dane)
    assert _kwota(wynik, "zwolnione_rodzina") == Decimal("0")
    assert _kwota(wynik, "zwolnione_dzialalnosc") == Decimal("0")


# Q01 do Q03: koszty z pracy dzielą się tylko na część opodatkowaną. Zwolnienie nie przekracza limitu z ust. 44
# (85 528 zł), więc przy 85 529 zł zwolnione jest 85 528 zł, opodatkowane 3 000 zł i koszty zostają w całości.
@pytest.mark.parametrize(
    ("wiersz", "zwolnione", "opodatkowane", "koszty"),
    [("Q01", "85527", "3001", "3000"), ("Q02", "85528", "3000", "3000"), ("Q03", "85529", "3000", "3000")],
)
def test_koszty_przy_zwolnieniu(
    przepisy: Przepisy, wiersz: str, zwolnione: str, opodatkowane: str, koszty: str
) -> None:
    dane = DaneKosztowPracowniczych(przychod=Decimal("88528"), zwolnione=Decimal(zwolnione), koszty=Decimal("3000"))
    wynik = policz(KOSZTY_PRZY_ZWOLNIENIU, dane, cechy=JDG_SKALA, na_dzien=date(2026, 12, 31), przepisy=przepisy)
    assert _kwota(wynik, "opodatkowane") == Decimal(opodatkowane), wiersz
    assert _kwota(wynik, "koszty_uznane") == Decimal(koszty), wiersz


# Zwolnione większe od przychodu to błąd danych: odmowa, a nie ujemna część opodatkowana.
def test_koszty_zwolnione_wieksze_od_przychodu_odmowa(przepisy: Przepisy) -> None:
    dane = DaneKosztowPracowniczych(przychod=Decimal("1000"), zwolnione=Decimal("1500"), koszty=Decimal("200"))
    with pytest.raises(Odmowa) as blad:
        policz(KOSZTY_PRZY_ZWOLNIENIU, dane, cechy=JDG_SKALA, na_dzien=date(2026, 12, 31), przepisy=przepisy)
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "zwolnione"


# Przychód z pracy i zlecenia jest na skali niezależnie od formy firmy, więc przy liniowym i ryczałcie koszty liczą się tak samo.
# Art. 22 ust. 3b ogranicza koszty do części opodatkowanej: 88 528 - 85 528 = 3000.
@pytest.mark.parametrize("cechy", [JDG_LINIOWY, JDG_RYCZALT])
def test_koszty_przy_zwolnieniu_liniowy_i_ryczalt(przepisy: Przepisy, cechy: Cechy) -> None:
    dane = DaneKosztowPracowniczych(przychod=Decimal("88528"), zwolnione=Decimal("85528"), koszty=Decimal("3000"))
    wynik = policz(KOSZTY_PRZY_ZWOLNIENIU, dane, cechy=cechy, na_dzien=date(2026, 12, 31), przepisy=przepisy)
    assert _kwota(wynik, "opodatkowane") == Decimal("3000.00")
    assert _kwota(wynik, "koszty_uznane") == Decimal("3000.00")


# Senior dostaje tylko to, co zostaje po rodzinie, a suma tytułów nie przekracza ani przychodu, ani limitu.
# Kobieta urodzona 1.01.1960 kończy 60 lat w 2020 r., więc cały przychód 2026 r. jest po wieku.
def test_suma_tytulow_nie_przekracza_przychodu_ani_limitu(przepisy: Przepisy) -> None:
    senior = Senior(plec=Plec.KOBIETA, data_urodzenia=date(1960, 1, 1), ubezpieczony=True, pobiera_swiadczenie=False)
    dane = _dane(
        _przychod(date(2026, 3, 1), "50000"),
        _przychod(date(2026, 9, 1), "50000"),
        rodzina=Rodzina(4),
        senior=senior,
    )
    wynik = _policz(przepisy, dane)
    zwolnione = _kwota(wynik, "zwolnione_dzialalnosc")
    assert _kwota(wynik, "zwolnione_rodzina") == Decimal("85528")
    assert _kwota(wynik, "zwolnione_senior") == Decimal("0")
    assert zwolnione == Decimal("85528")
    assert zwolnione <= Decimal("100000")
    assert zwolnione <= Decimal("85528")
    assert _kwota(wynik, "limit_pozostaly") == Decimal("0")

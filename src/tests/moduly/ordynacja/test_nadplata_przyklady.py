"""Przykłady korekty, zwrotu nadpłaty i urzędu okresu. Oczekiwane wartości są z tabeli przykładów, nie z kodu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_nadplata import (
    DaneKorekty,
    DaneUrzeduOkresu,
    DaneZwrotu,
    MomentZmiany,
    Sprawa,
    SposobZlozenia,
)
from eliczydlo.moduly.ordynacja.reguly_nadplata import URZAD_OKRESU, UZASADNIENIE_KOREKTY, ZWROT_NADPLATY_PIT
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()
DZIEN = date(2026, 12, 31)
TERMIN_ZLOZENIA = date(2027, 4, 30)
ELEKTRONICZNIE = SposobZlozenia.ELEKTRONICZNIE
PAPIEROWO = SposobZlozenia.PAPIEROWO

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.RYCZALT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

OKRES = Sprawa.OKRES_ROZLICZENIOWY
URZAD_A = "Urząd Skarbowy A"
URZAD_B = "Urząd Skarbowy B"


def _zwrot(zlozono: date, uznane: date, sposob: SposobZlozenia, korekta: bool = False) -> DaneZwrotu:
    return DaneZwrotu(zlozono, uznane, sposob, korekta, TERMIN_ZLOZENIA)


# Uzasadnienie: próg dotyczy nadpłaty z korekty (art. 81 § 2b, art. 72 § 1 pkt 1). Spadek zobowiązania nie wchodzi do progu.
@pytest.mark.parametrize(
    ("nadplata", "przed", "po", "wymagane"),
    [
        pytest.param("9999.99", "0", "0", False, id="12-01a"),
        pytest.param("10000", "0", "0", False, id="12-01b"),
        pytest.param("10000.01", "0", "0", True, id="12-01c"),
        pytest.param("9000", "30000", "19000", False, id="12-02"),
        pytest.param("0", "30000", "0", False, id="12-02b"),
    ],
)
def test_uzasadnienie_korekty_przyklady(nadplata: str, przed: str, po: str, wymagane: bool) -> None:
    dane = DaneKorekty(Decimal(nadplata), Decimal(przed), Decimal(po))
    o = policz(UZASADNIENIE_KOREKTY, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert o.ustalenie("wymagane").wartosc == wymagane


# Zwrot: dzień złożenia i dzień uznania, sposób i korekta. Termin liczy się od dnia uznanego za złożenie.
ZWROT_PRZYKLADY = [
    pytest.param(_zwrot(date(2027, 3, 1), date(2027, 3, 1), ELEKTRONICZNIE), date(2027, 4, 15), id="12-03"),
    pytest.param(_zwrot(date(2027, 2, 1), date(2027, 2, 15), ELEKTRONICZNIE), date(2027, 4, 1), id="12-04"),
    pytest.param(_zwrot(date(2027, 3, 1), date(2027, 3, 1), PAPIEROWO), date(2027, 6, 1), id="12-05"),
    # Dzień 15.05.2027 wypada w sobotę, więc termin przechodzi na poniedziałek.
    pytest.param(_zwrot(date(2027, 2, 15), date(2027, 2, 15), PAPIEROWO), date(2027, 5, 17), id="12-06"),
    pytest.param(_zwrot(date(2027, 4, 20), date(2027, 4, 20), ELEKTRONICZNIE, True), date(2027, 6, 4), id="12-07"),
    pytest.param(_zwrot(date(2027, 4, 20), date(2027, 4, 20), PAPIEROWO, True), date(2027, 7, 20), id="12-08"),
    # Ostatni dzień terminu zeznania nadal mieści się w terminie korekty.
    pytest.param(_zwrot(date(2027, 4, 30), date(2027, 4, 30), ELEKTRONICZNIE, True), date(2027, 6, 14), id="12-09"),
]


@pytest.mark.parametrize(("dane", "termin"), ZWROT_PRZYKLADY)
def test_zwrot_nadplaty_przyklady(dane: DaneZwrotu, termin: date) -> None:
    o = policz(ZWROT_NADPLATY_PIT, dane, cechy=JDG_SKALA, na_dzien=dane.uznane_za_zlozone, przepisy=PRZEPISY)
    wynik = o.termin("termin_zwrotu")
    assert wynik is not None
    assert wynik.dzien == termin


def test_korekta_po_terminie_odmawia_z_polem_zlozono() -> None:
    dane = _zwrot(date(2027, 5, 1), date(2027, 5, 1), ELEKTRONICZNIE, korekta=True)
    with pytest.raises(Odmowa) as blad:
        policz(ZWROT_NADPLATY_PIT, dane, cechy=JDG_SKALA, na_dzien=dane.uznane_za_zlozone, przepisy=PRZEPISY)
    assert blad.value.kod == "ordynacja.zwrot_korekty_po_terminie"
    assert blad.value.pole == "zlozono"


# Forma ryczałtu też liczy zwrot: tak samo jak skala i liniowy, bo przepis mówi o każdym podatniku PIT.
@pytest.mark.parametrize("cechy", [pytest.param(JDG_SKALA, id="skala"), pytest.param(JDG_RYCZALT, id="ryczalt")])
def test_zwrot_liczy_dla_osoby_fizycznej(cechy: Cechy) -> None:
    dane = _zwrot(date(2027, 3, 1), date(2027, 3, 1), ELEKTRONICZNIE)
    o = policz(ZWROT_NADPLATY_PIT, dane, cechy=cechy, na_dzien=dane.uznane_za_zlozone, przepisy=PRZEPISY)
    wynik = o.termin("termin_zwrotu")
    assert wynik is not None
    assert wynik.dzien == date(2027, 4, 15)


# Spółka cywilna i spółka z o.o. nie są podatnikami PIT, więc zwrotu nie liczy się dla nich.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_CYWILNA, "pit.licz_dla_wspolnika", id="F4"),
        pytest.param(SPOLKA_ZOO, "pit.podatnik_nie_osoba", id="F5"),
    ],
)
def test_zwrot_nie_liczy_dla_spolek(cechy: Cechy, kod: str) -> None:
    dane = _zwrot(date(2027, 3, 1), date(2027, 3, 1), ELEKTRONICZNIE)
    with pytest.raises(Odmowa) as blad:
        policz(ZWROT_NADPLATY_PIT, dane, cechy=cechy, na_dzien=dane.uznane_za_zlozone, przepisy=PRZEPISY)
    assert blad.value.kod == kod


# Urząd okresu: postępowanie ma pierwszeństwo, potem moment zmiany adresu.
URZAD_PRZYKLADY = [
    pytest.param(DaneUrzeduOkresu(OKRES, MomentZmiany.BEZ_ZMIANY, URZAD_A, None, None), URZAD_A, id="12-12"),
    pytest.param(DaneUrzeduOkresu(OKRES, MomentZmiany.W_OKRESIE, URZAD_A, URZAD_B, None), URZAD_A, id="12-13"),
    pytest.param(DaneUrzeduOkresu(OKRES, MomentZmiany.PO_OKRESIE, URZAD_A, URZAD_B, None), URZAD_B, id="12-14"),
    pytest.param(DaneUrzeduOkresu(OKRES, MomentZmiany.PO_OKRESIE, URZAD_A, URZAD_B, URZAD_A), URZAD_A, id="12-15"),
]


@pytest.mark.parametrize(("dane", "urzad"), URZAD_PRZYKLADY)
def test_urzad_okresu_przyklady(dane: DaneUrzeduOkresu, urzad: str) -> None:
    o = policz(URZAD_OKRESU, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert o.ustalenie("urzad").wartosc == urzad


def test_urzad_po_zmianie_bez_urzedu_odmawia() -> None:
    dane = DaneUrzeduOkresu(OKRES, MomentZmiany.PO_OKRESIE, URZAD_A, None, None)
    with pytest.raises(Odmowa) as blad:
        policz(URZAD_OKRESU, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert blad.value.kod == "ordynacja.brak_urzedu_po_zmianie"
    assert blad.value.pole == "urzad_po_zmianie"


@pytest.mark.parametrize(
    "sprawa",
    [pytest.param(Sprawa.ZALICZKA_DOCHODOWA, id="zaliczka"), pytest.param(Sprawa.PODATEK_DOCHODOWY_ROKU, id="rok")],
)
def test_urzad_podatku_dochodowego_odmawia(sprawa: Sprawa) -> None:
    dane = DaneUrzeduOkresu(sprawa, MomentZmiany.BEZ_ZMIANY, URZAD_A, None, None)
    with pytest.raises(Odmowa) as blad:
        policz(URZAD_OKRESU, dane, cechy=JDG_SKALA, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert blad.value.kod == "ordynacja.urzad_podatku_dochodowego"
    assert blad.value.pole == "sprawa"


# Przed stanem prawnym DU/2026/622 program nie zna przepisów, więc każdy wybór odmawia.
DZIEN_PRZED_STANEM = date(2026, 3, 31)


def test_uzasadnienie_przed_stanem_prawnym_odmawia() -> None:
    dane = DaneKorekty(Decimal("1"), Decimal("0"), Decimal("0"))
    with pytest.raises(Odmowa) as blad:
        policz(UZASADNIENIE_KOREKTY, dane, cechy=JDG_SKALA, na_dzien=DZIEN_PRZED_STANEM, przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_urzad_przed_stanem_prawnym_odmawia() -> None:
    dane = DaneUrzeduOkresu(OKRES, MomentZmiany.BEZ_ZMIANY, URZAD_A, None, None)
    with pytest.raises(Odmowa) as blad:
        policz(URZAD_OKRESU, dane, cechy=JDG_SKALA, na_dzien=DZIEN_PRZED_STANEM, przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_zwrot_przed_stanem_prawnym_odmawia() -> None:
    dane = _zwrot(DZIEN_PRZED_STANEM, DZIEN_PRZED_STANEM, ELEKTRONICZNIE)
    with pytest.raises(Odmowa) as blad:
        policz(ZWROT_NADPLATY_PIT, dane, cechy=JDG_SKALA, na_dzien=DZIEN_PRZED_STANEM, przepisy=PRZEPISY)
    assert blad.value.kod == "przepisy.brak_reguly"

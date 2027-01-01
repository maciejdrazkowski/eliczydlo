"""Przykłady N11-1-3: zaliczenie wpłaty (3-01 do 3-12), forma zapłaty (3-30 do 3-34 i F-02).

Każdy wiersz przykładu ma własny test. Oczekiwane kwoty są przepisane z przykładów, a nie wyliczone kodem.
Dzień wpłaty to 1.04.2026, jak w nagłówku przykładów.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_zaliczenie import (
    DaneFormyZaplaty,
    DaneZaliczenia,
    Dlug,
    KanalZaplaty,
    PodatekWplaty,
)
from eliczydlo.moduly.ordynacja.reguly_zaliczenie import FORMA_ZAPLATY, ZALICZENIE_WPLATY
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.ordynacja.przepisy_odsetki import PrzepisyOdsetek

PRZEPISY = PrzepisyOdsetek()
CECHY_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
CECHY_EWIDENCJI = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
DZIEN = date(2026, 4, 1)

# Długi z przykładów. Odsetki są tam, gdzie przykład je podaje, a zero tam, gdzie przykład mówi „bez odsetek”.
A = Dlug("A", PodatekWplaty.VAT, date(2026, 2, 25), Decimal("1000"), Decimal("50"))
A_BEZ_ODSETEK = Dlug("A", PodatekWplaty.VAT, date(2026, 2, 25), Decimal("1000"), Decimal("0"))
B_PIT = Dlug("B", PodatekWplaty.PIT, date(2026, 1, 20), Decimal("500"), Decimal("0"))
I_VAT_IMPORT = Dlug("I", PodatekWplaty.VAT_IMPORT, date(2026, 3, 10), Decimal("500"), Decimal("0"))
V_VAT_PRZED_TERMINEM = Dlug("V", PodatekWplaty.VAT, date(2026, 4, 27), Decimal("500"), Decimal("0"))
P_PIT_PRZED_TERMINEM = Dlug("P", PodatekWplaty.PIT, date(2026, 4, 20), Decimal("500"), Decimal("0"))


def _dane(
    wplata: str,
    dlugi: tuple[Dlug, ...],
    wskazany: PodatekWplaty | None = None,
    koszty: str = "0",
) -> DaneZaliczenia:
    return DaneZaliczenia(
        wplata=Decimal(wplata),
        dzien=DZIEN,
        wskazany_podatek=wskazany,
        koszty_upomnienia=Decimal(koszty),
        dlugi=dlugi,
    )


def _zalicz(d: DaneZaliczenia) -> Obliczenie:
    return policz(ZALICZENIE_WPLATY, d, cechy=CECHY_KPIR, na_dzien=d.dzien, przepisy=PRZEPISY)


def _sprawdz(
    o: Obliczenie,
    naleznosci: dict[str, tuple[str, str]],
    koszty: str,
    nadwyzka: str,
) -> None:
    for ident, (naleznosc, odsetki) in naleznosci.items():
        assert o.kwota(f"na_naleznosc@{ident}").wartosc == Decimal(naleznosc)
        assert o.kwota(f"na_odsetki@{ident}").wartosc == Decimal(odsetki)
    assert o.kwota("na_koszty").wartosc == Decimal(koszty)
    assert o.kwota("nadwyzka").wartosc == Decimal(nadwyzka)


# Wiersze 3-01 do 3-09 i 3-12: wpłata, koszty upomnienia, wskazanie, długi i oczekiwany podział.
WIERSZE_ZALICZENIA: tuple[
    tuple[str, DaneZaliczenia, dict[str, tuple[str, str]], str, str],
    ...,
] = (
    # 3-01: A, wpłata 525 przy należności 1 000 i odsetkach 50 daje 500 i 25.
    ("3-01", _dane("525", (A,)), {"A": ("500", "25")}, "0", "0"),
    # 3-02: 100 dzieli się na 95,24 i 4,76, bo 100 × 1 000 ÷ 1 050 zaokrągla się do grosza od połowy.
    ("3-02", _dane("100", (A,)), {"A": ("95.24", "4.76")}, "0", "0"),
    # 3-03: 1 049,99 nie pokrywa całości, więc 999,99 i 50,00. Przy 1 050 pełne pokrycie, przy 1 050,01 nadwyżka 0,01.
    ("3-03a", _dane("1049.99", (A,)), {"A": ("999.99", "50.00")}, "0", "0"),
    ("3-03b", _dane("1050", (A,)), {"A": ("1000", "50")}, "0", "0"),
    ("3-03c", _dane("1050.01", (A,)), {"A": ("1000", "50")}, "0", "0.01"),
    # 3-04: najpierw 16 na koszty upomnienia, potem 525 na A.
    ("3-04", _dane("541", (A,), koszty="16"), {"A": ("500", "25")}, "16", "0"),
    # 3-05: wskazany VAT bierze A w całości, reszta 200 idzie na B.
    (
        "3-05",
        _dane("1200", (A_BEZ_ODSETEK, B_PIT), wskazany=PodatekWplaty.VAT),
        {"A": ("1000", "0"), "B": ("200", "0")},
        "0",
        "0",
    ),
    # 3-06: bez wskazania najwcześniejszy termin, czyli B (20.01), potem A.
    (
        "3-06",
        _dane("1200", (A_BEZ_ODSETEK, B_PIT)),
        {"A": ("700", "0"), "B": ("500", "0")},
        "0",
        "0",
    ),
    # 3-07: wskazany CIT nie ma zaległości, więc kolejność jak przy braku wskazania.
    (
        "3-07",
        _dane("1200", (A_BEZ_ODSETEK, B_PIT), wskazany=PodatekWplaty.CIT),
        {"A": ("700", "0"), "B": ("500", "0")},
        "0",
        "0",
    ),
    # 3-08: same zobowiązania przed terminem, wskazany VAT idzie pierwszy, potem najwcześniejszy termin PIT.
    (
        "3-08",
        _dane("600", (V_VAT_PRZED_TERMINEM, P_PIT_PRZED_TERMINEM), wskazany=PodatekWplaty.VAT),
        {"V": ("500", "0"), "P": ("100", "0")},
        "0",
        "0",
    ),
    # 3-09: wskazany VAT_IMPORT idzie tylko na długi tego podatku, więc A zostaje bez zmian, a 100 to nadpłata.
    (
        "3-09",
        _dane("600", (A_BEZ_ODSETEK, I_VAT_IMPORT), wskazany=PodatekWplaty.VAT_IMPORT),
        {"A": ("0", "0"), "I": ("500", "0")},
        "0",
        "100",
    ),
    # 3-12: bez wskazania art. 62 § 6 nie działa, więc najpierw A (25.02), potem I (10.03).
    (
        "3-12",
        _dane("1200", (A_BEZ_ODSETEK, I_VAT_IMPORT)),
        {"A": ("1000", "0"), "I": ("200", "0")},
        "0",
        "0",
    ),
)


@pytest.mark.parametrize(
    ("nr", "dane", "naleznosci", "koszty", "nadwyzka"),
    WIERSZE_ZALICZENIA,
    ids=[wiersz[0] for wiersz in WIERSZE_ZALICZENIA],
)
def test_przyklad_zaliczenia(
    nr: str,
    dane: DaneZaliczenia,
    naleznosci: dict[str, tuple[str, str]],
    koszty: str,
    nadwyzka: str,
) -> None:
    _sprawdz(_zalicz(dane), naleznosci, koszty, nadwyzka)


def test_przyklad_3_10_wplata_zero_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _zalicz(_dane("0", (A,)))
    assert blad.value.kod == "ordynacja.wplata_niedodatnia"
    assert blad.value.pole == "wplata"


def test_przyklad_3_11_dlug_na_liscie_dwa_razy_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _zalicz(_dane("100", (A, A)))
    assert blad.value.kod == "ordynacja.dlug_powtorzony"
    assert blad.value.pole == "dlugi.1.id"


# Wiersze 3-30 do 3-34 i F-02: kanał, mikroprzedsiębiorca, opłata skarbowa, związek z działalnością i oczekiwana
# dozwolona forma. F-02 jest na ewidencji ryczałtu, więc nie ma ograniczenia formy.
WIERSZE_FORMY: tuple[tuple[str, KanalZaplaty, bool, bool, bool, Cechy, bool], ...] = (
    ("3-30", KanalZaplaty.PRZELEW, False, False, True, CECHY_KPIR, True),
    ("3-31a", KanalZaplaty.INSTRUMENT_E_URZAD, False, False, True, CECHY_KPIR, True),
    ("3-31b", KanalZaplaty.INSTRUMENT_POZA_E_URZEDEM, False, False, True, CECHY_KPIR, False),
    ("3-32a", KanalZaplaty.GOTOWKA, True, False, True, CECHY_KPIR, True),
    ("3-32b", KanalZaplaty.GOTOWKA, False, False, True, CECHY_KPIR, False),
    ("3-33", KanalZaplaty.GOTOWKA, False, True, True, CECHY_KPIR, True),
    ("3-34", KanalZaplaty.GOTOWKA, False, False, False, CECHY_KPIR, True),
    ("F-02", KanalZaplaty.GOTOWKA, False, False, True, CECHY_EWIDENCJI, True),
)


@pytest.mark.parametrize(
    ("nr", "kanal", "mikro", "oplata", "zwiazany", "cechy", "oczekiwana"),
    WIERSZE_FORMY,
    ids=[wiersz[0] for wiersz in WIERSZE_FORMY],
)
def test_przyklad_formy_zaplaty(
    nr: str,
    kanal: KanalZaplaty,
    mikro: bool,
    oplata: bool,
    zwiazany: bool,
    cechy: Cechy,
    oczekiwana: bool,
) -> None:
    dane = DaneFormyZaplaty(
        kanal=kanal,
        mikroprzedsiebiorca=mikro,
        oplata_skarbowa=oplata,
        zwiazany_z_dzialalnoscia=zwiazany,
    )
    o = policz(FORMA_ZAPLATY, dane, cechy=cechy, na_dzien=DZIEN, przepisy=PRZEPISY)
    assert o.ustalenie("dozwolona").wartosc is oczekiwana

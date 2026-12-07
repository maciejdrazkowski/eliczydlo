"""Testy wyliczeń podatki.obliczenia: zaliczka PIT-36L narastająco i
składka zdrowotna. Oczekiwane kwoty policzone RĘCZNIE (kalkulator/z ręki,
nie testowaną funkcją) i wpisane wprost — AGENTS.md: "Test,
który liczy oczekiwaną wartość testowanym kodem, nie testuje niczego."

Trzy scenariusze wymagane:
dochód 0, dochód niski -> trafia w minimum 432,54, dochód wysoki ->
odliczenie ograniczone rocznym limitem 14 100 zł.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.podatki import obliczenia, stawki_2026


def test_stala_minimum_spojna_z_9_procent_minimalnego_wynagrodzenia():
    """432,54 zł to 9% z 4806,00 zł (NIE 4,9% — pułapka udokumentowana w
    stawki_2026.py). Ręczne przeliczenie: 4806.00 * 0.09 = 432.54."""
    oczekiwane = Decimal("432.54")
    policzone = (
        stawki_2026.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ
        * stawki_2026._STAWKA_OGOLNA_UZYTA_DO_WYLICZENIA_MINIMUM
    )
    assert policzone == oczekiwane
    assert stawki_2026.SKLADKA_ZDROWOTNA_MINIMUM == oczekiwane


# --- Scenariusz A: dochód 0 (lipiec/sierpień 2026 — sprzedaży nie było) ---


def test_skladka_zdrowotna_dochod_zero_to_minimum():
    # Ręcznie: 4,9% * 0 = 0,00 < 432,54 -> obowiązuje minimum.
    assert obliczenia.skladka_zdrowotna_miesieczna(
        Decimal("0"),
        stawka=stawki_2026.SKLADKA_ZDROWOTNA_STAWKA,
        minimum=stawki_2026.SKLADKA_ZDROWOTNA_MINIMUM,
    ) == Decimal("432.54")


def test_zaliczka_dochod_zero_narastajaco_to_zero():
    # Ręcznie: podstawa = max(0 - min(432.54, 14100), 0) = 0 -> zaliczka 0.
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("0"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("432.54"),
        zaliczki_zaplacone_wczesniej=Decimal("0"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("0")


# --- Scenariusz B: dochód niski, jeden miesiąc -> minimum 432,54 ---


def test_skladka_zdrowotna_dochod_niski_to_minimum():
    # Ręcznie: 4,9% * 5000 = 245,00 < 432,54 -> obowiązuje minimum.
    assert obliczenia.skladka_zdrowotna_miesieczna(
        Decimal("5000"),
        stawka=stawki_2026.SKLADKA_ZDROWOTNA_STAWKA,
        minimum=stawki_2026.SKLADKA_ZDROWOTNA_MINIMUM,
    ) == Decimal("432.54")


def test_zaliczka_dochod_niski_pierwszy_miesiac():
    # Ręcznie: odliczenie = min(432.54, 14100) = 432.54
    #          podstawa = 5000 - 432.54 = 4567.46
    #          4567.46 * 0.19 = 867.8174 -> zaokrąglenie do pełnych zł
    #          (ROUND_HALF_UP) = 868
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("5000"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("432.54"),
        zaliczki_zaplacone_wczesniej=Decimal("0"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("868")


# --- Scenariusz C: dochód wysoki -> limit odliczenia 14 100 zł/rok ---


def test_skladka_zdrowotna_dochod_wysoki_powyzej_minimum():
    # Ręcznie: 4,9% * 300 000 = 14 700,00 (> 432,54, minimum nieaktywne).
    assert obliczenia.skladka_zdrowotna_miesieczna(
        Decimal("300000"),
        stawka=stawki_2026.SKLADKA_ZDROWOTNA_STAWKA,
        minimum=stawki_2026.SKLADKA_ZDROWOTNA_MINIMUM,
    ) == Decimal("14700.00")


def test_zaliczka_dochod_wysoki_odliczenie_ograniczone_limitem():
    # Suma zapłaconej składki zdrowotnej narastająco = 20 000 zł, czyli
    # WIĘCEJ niż roczny limit odliczenia 14 100 zł -> odliczenie ucięte.
    # Ręcznie: odliczenie = min(20000, 14100) = 14100
    #          podstawa = 300000 - 14100 = 285900
    #          285900 * 0.19 = 54321.00 (dokładnie, bez zaokrąglenia)
    #          zaliczka bieżąca = 54321 - 40000 (wcześniej zapłacone) = 14321
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("300000"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("20000"),
        zaliczki_zaplacone_wczesniej=Decimal("40000"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("14321")


def test_odliczenie_skladki_zdrowotnej_ucina_do_limitu():
    # Ręcznie: min(20000, 14100) = 14100.
    assert obliczenia.odliczenie_skladki_zdrowotnej(
        Decimal("20000"), limit_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    ) == Decimal("14100.00")
    # Poniżej limitu: odliczenie = kwota rzeczywista.
    assert obliczenia.odliczenie_skladki_zdrowotnej(
        Decimal("5000"), limit_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    ) == Decimal("5000")


# --- Zaokrąglenie do pełnych złotych: przypadek graniczny .50 ---


def test_zaliczka_zaokraglenie_pol_grosza_w_gore():
    # Ręcznie: podstawa = 50 - 0 = 50; 50 * 0.19 = 9.50 dokładnie ->
    # ROUND_HALF_UP zaokrągla w górę do 10 (nie w dół do 9).
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("50"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("0"),
        zaliczki_zaplacone_wczesniej=Decimal("0"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("10")


def test_zaliczka_nigdy_ujemna_gdy_nadplacone_wczesniej():
    # Ręcznie: zaliczka_narastajaco = round(4567.46 * 0.19) = 868;
    # jeśli wcześniej zapłacono już więcej (np. 2000), bieżąca zaliczka
    # nie może wyjść na minus -> 0, nie -1132.
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("5000"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("432.54"),
        zaliczki_zaplacone_wczesniej=Decimal("2000"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("0")


def test_dochod_uwzglednia_skladki_spoleczne_zero_z_dzialalnosci():
    # Ręcznie: zbieg tytułów -> składki społeczne z działalności = 0,
    # więc dochód = przychód (kol.11) - koszty (kol.12+13+16) - 0.
    d = obliczenia.dochod(
        przychod_kol11=Decimal("10000"),
        koszty_kol12=Decimal("2000"),
        koszty_kol13=Decimal("300"),
        koszty_kol16=Decimal("700"),
        skladki_spoleczne=stawki_2026.SKLADKI_SPOLECZNE_Z_DZIALALNOSCI,
    )
    assert d == Decimal("7000")


def test_zaliczka_zaokraglenie_polowy_zlotego_z_parzystej_podstawy_rozroznia_tryb():
    """`test_zaliczka_zaokraglenie_pol_grosza_w_gore` wyżej LĄDUJE na
    połówce (50 * 0,19 = 9,50), ale 9 jest NIEPARZYSTE — ROUND_HALF_UP
    (-> 10) i ROUND_HALF_EVEN (-> 10, bo 10 jest parzyste) dają TEN SAM
    wynik. Ta połówka nie odróżnia trybu zaokrąglenia, mimo że w nazwie
    testu brzmi jak dowód na ROUND_HALF_UP.

    Tu podstawa = 150 (parzysta, po zaokrągleniu do złotych — a że
    składka zdrowotna zapłacona = 0, podstawa nie jest w ogóle
    zaokrąglana osobno, tylko wprost 150). 150 * 0,19 = 28,50 —
    ROUND_HALF_UP daje 29, ROUND_HALF_EVEN dałoby 28 (bo 28 jest
    parzyste). Wynik przechodzi przez PRAWDZIWĄ arytmetykę funkcji
    (`podstawa_zaliczki` -> `odliczenie_skladki_zdrowotnej` ->
    `quantize`), nie podany jako gotowy `Decimal` na wejściu do
    zaokrąglenia."""
    zaliczka = obliczenia.zaliczka_pit_narastajaco(
        dochod_narastajaco=Decimal("150"),
        suma_skladki_zdrowotnej_zaplaconej_narastajaco=Decimal("0"),
        zaliczki_zaplacone_wczesniej=Decimal("0"),
        stawka_pit=stawki_2026.PIT_LINIOWY_STAWKA,
        limit_odliczenia_roczny=stawki_2026.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
    )
    assert zaliczka == Decimal("29")


# --- Skala: podstawa zaokrąglona do złotych PRZED progami (art. 63 § 1 OP) ---


@pytest.mark.parametrize(
    ("dochod", "oczekiwany"),
    [
        # Podstawa 30020,50 -> 30021 zł: 30021 * 0,12 = 3602,52, minus 3600 = 2,52 -> 3.
        # Bez zaokrąglenia podstawy: 30020,50 * 0,12 = 3602,46 -> 2.
        (Decimal("30020.50"), Decimal("3")),
        # Podstawa 30004,40 -> 30004 zł: 30004 * 0,12 = 3600,48, minus 3600 = 0,48 -> 0.
        # Bez zaokrąglenia podstawy: 30004,40 * 0,12 = 3600,528 -> 1.
        (Decimal("30004.40"), Decimal("0")),
    ],
)
def test_skala_podstawa_zaokraglona_do_zlotych_przed_podatkiem(dochod, oczekiwany):
    zaliczka = obliczenia.zaliczka_narastajaco_calkowita_skala(
        dochod,
        stawka_i=Decimal("0.12"),
        stawka_ii=Decimal("0.32"),
        prog=Decimal("120000"),
        kwota_zmniejszajaca_roczna=Decimal("3600"),
    )
    assert zaliczka == oczekiwany

"""Płatność poza rachunkiem: wartości z przykładów P01 do P34 kroku N01-4-3, odmowy i dostępność wyboru."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_platnosci import DanePlatnosci, PoPlatnosci
from eliczydlo.moduly.pit.podstawy import PIT_22P_1, PIT_22P_4_2, PIT_22P_4_3, PIT_22P_4_4, PIT_22P_DAWNE_BRZMIENIE
from eliczydlo.moduly.pit.reguly_platnosci import KODY_ODMOW, PLATNOSC_POZA_RACHUNKIEM
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa, Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

CECHY = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY,
)
DZIEN_GOTOWKI = date(2026, 3, 10)

# Wspólne dane z opisu: przedsiębiorca, 24 600 zł, koszt 20 000 zł, gotówka, faktura z dnia płatności bez adnotacji.
BAZA = DanePlatnosci(
    przedsiebiorca=True,
    wartosc_transakcji=Decimal("24600"),
    platnosc=Decimal("24600"),
    koszt_transakcji=Decimal("20000"),
    zaliczono_do_kosztow=True,
    koszty_okresu=Decimal("50000"),
    data_faktury=DZIEN_GOTOWKI,
    przez_rachunek=False,
    sprzedawca_vat_czynny=None,
    rachunek_w_wykazie=None,
    adnotacja_podzielonej=False,
    zaplacono_podzielona=None,
    pierwszy_przelew=None,
    zawiadomienie=None,
    rachunek_banku=False,
    rozlicza_nabywca=False,
    po_platnosci=PoPlatnosci.NIC,
    dzien_zdarzenia=None,
)

# Przelew 2.03.2026 na rachunek spoza wykazu, sprzedawca VAT czynny, zawiadomienie 9.03.2026 (P09).
PRZELEW_SPOZA_WYKAZU: dict[str, object] = {
    "przez_rachunek": True,
    "data_faktury": date(2026, 3, 2),
    "sprzedawca_vat_czynny": True,
    "rachunek_w_wykazie": False,
    "pierwszy_przelew": date(2026, 3, 2),
    "zawiadomienie": date(2026, 3, 9),
}

# Przelew na rachunek spoza wykazu bez zawiadomienia, wyniku wykazu i pierwszego przelewu.
PRZELEW_BEZ_ZAWIADOMIENIA: dict[str, object] = {
    "przez_rachunek": True,
    "sprzedawca_vat_czynny": True,
    "rachunek_w_wykazie": False,
}

# Zmiany danych względem wspólnych danych, dzień płatności, naruszenie i kwota wyłączona z opisu.
PRZYPADKI: list[tuple[str, dict[str, object], date, str, str]] = [
    (
        "P02 poniżej progu",
        {"wartosc_transakcji": Decimal("14999"), "platnosc": Decimal("14999"), "koszt_transakcji": Decimal("14999")},
        DZIEN_GOTOWKI, "BRAK", "0",
    ),
    (
        "P03 równo 15 000 nie przekracza",
        {"wartosc_transakcji": Decimal("15000"), "platnosc": Decimal("15000"), "koszt_transakcji": Decimal("15000")},
        DZIEN_GOTOWKI, "BRAK", "0",
    ),
    (
        "P04 15 001 przekracza",
        {"wartosc_transakcji": Decimal("15001"), "platnosc": Decimal("15001"), "koszt_transakcji": Decimal("15001")},
        DZIEN_GOTOWKI, "BEZ_RACHUNKU", "15001",
    ),
    ("P05 druga strona nie jest przedsiębiorcą", {"przedsiebiorca": False}, DZIEN_GOTOWKI, "BRAK", "0"),
    ("P06 płatność 12 300 z 24 600", {"platnosc": Decimal("12300")}, DZIEN_GOTOWKI, "BEZ_RACHUNKU", "10000"),
    ("P09 zawiadomienie 9.03 w terminie", PRZELEW_SPOZA_WYKAZU, date(2026, 3, 2), "BRAK", "0"),
    (
        "P10 zawiadomienie 10.03 po terminie",
        {**PRZELEW_SPOZA_WYKAZU, "zawiadomienie": date(2026, 3, 10)},
        date(2026, 3, 2), "INNY_RACHUNEK", "20000",
    ),
    (
        "P11 zawiadomienie 8.03 w terminie",
        {**PRZELEW_SPOZA_WYKAZU, "zawiadomienie": date(2026, 3, 8)},
        date(2026, 3, 2), "BRAK", "0",
    ),
    (
        "P12 stare brzmienie, bez zawiadomienia",
        {**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": date(2026, 12, 31)},
        date(2026, 12, 31), "INNY_RACHUNEK", "20000",
    ),
    (
        "P13 nowe brzmienie od 1.01.2027",
        {**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": date(2027, 1, 1)},
        date(2027, 1, 1), "BRAK", "0",
    ),
    (
        "P14 faktura przed 2027, płatność po",
        {**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": date(2026, 12, 31)},
        date(2027, 1, 5), "INNY_RACHUNEK", "20000",
    ),
    ("P15 gotówka w nowym brzmieniu", {"data_faktury": date(2027, 1, 5)}, date(2027, 1, 5), "BEZ_RACHUNKU", "20000"),
    (
        "P16 płatność przed 2027, faktura po",
        {**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": date(2027, 1, 4)},
        date(2026, 12, 30), "INNY_RACHUNEK", "20000",
    ),
    (
        "P17 adnotacja bez podzielonej",
        {
            "przez_rachunek": True, "adnotacja_podzielonej": True, "zaplacono_podzielona": False,
            "sprzedawca_vat_czynny": True, "rachunek_w_wykazie": True,
        },
        DZIEN_GOTOWKI, "BEZ_PODZIELONEJ", "20000",
    ),
    (
        "P18 zapłata podzielona, bez wyniku wykazu",
        {"przez_rachunek": True, "adnotacja_podzielonej": True, "zaplacono_podzielona": True},
        DZIEN_GOTOWKI, "BRAK", "0",
    ),
    ("P19 rachunek banku", {"przez_rachunek": True, "rachunek_banku": True}, DZIEN_GOTOWKI, "BRAK", "0"),
    ("P20 import usług, bez wyniku wykazu", {"przez_rachunek": True, "rozlicza_nabywca": True}, DZIEN_GOTOWKI, "BRAK", "0"),
    (
        "P23 część kosztu bez zaokrąglenia",
        {"wartosc_transakcji": Decimal("20000"), "platnosc": Decimal("8000"), "koszt_transakcji": Decimal("16000.01")},
        DZIEN_GOTOWKI, "BEZ_RACHUNKU", "6400.004",
    ),
    (
        "P24 część kosztu bez zaokrąglenia, połowa",
        {"wartosc_transakcji": Decimal("20000"), "platnosc": Decimal("10000"), "koszt_transakcji": Decimal("16000.01")},
        DZIEN_GOTOWKI, "BEZ_RACHUNKU", "8000.005",
    ),
    (
        "P25 sprzedawca nie jest VAT czynny",
        {"przez_rachunek": True, "sprzedawca_vat_czynny": False, "rachunek_w_wykazie": False},
        DZIEN_GOTOWKI, "BRAK", "0",
    ),
    ("P26 bez faktury", {"przez_rachunek": True, "data_faktury": None}, DZIEN_GOTOWKI, "BRAK", "0"),
    (
        "P34 poniżej progu status nie ma znaczenia",
        {
            "przedsiebiorca": None, "wartosc_transakcji": Decimal("100"), "platnosc": Decimal("100"),
            "koszt_transakcji": Decimal("100"),
        },
        DZIEN_GOTOWKI, "BRAK", "0",
    ),
]

# Brakująca dana to odmowa z kodem i polem formularza, nigdy zero (P27 do P33 z opisu).
BRAKI: list[tuple[str, dict[str, object], str, str]] = [
    ("P33 płatność większa niż wartość", {"platnosc": Decimal("24601")}, "pit.platnosc_bledna_kwota", "platnosc"),
    ("P27 brak statusu strony", {"przedsiebiorca": None}, "pit.platnosc_brak_statusu_strony", "przedsiebiorca"),
    (
        "P28 brak adnotacji przy przelewie",
        {"przez_rachunek": True, "adnotacja_podzielonej": None},
        "pit.platnosc_brak_adnotacji", "adnotacja_podzielonej",
    ),
    (
        "P29 brak sposobu przy adnotacji",
        {"przez_rachunek": True, "adnotacja_podzielonej": True, "zaplacono_podzielona": None},
        "pit.platnosc_brak_sposobu", "zaplacono_podzielona",
    ),
    (
        "P30 brak wyniku wykazu dla rachunku",
        {"przez_rachunek": True, "sprzedawca_vat_czynny": True, "rachunek_w_wykazie": None},
        "pit.platnosc_brak_wykazu", "rachunek_w_wykazie",
    ),
    (
        "P31 brak wyniku wykazu dla sprzedawcy",
        {"przez_rachunek": True, "sprzedawca_vat_czynny": None},
        "pit.platnosc_brak_wykazu", "sprzedawca_vat_czynny",
    ),
    (
        "P32 likwidacja bez dnia",
        {"po_platnosci": PoPlatnosci.LIKWIDACJA, "dzien_zdarzenia": None},
        "pit.platnosc_brak_dnia_zdarzenia", "dzien_zdarzenia",
    ),
    (
        "P32 zmiana formy bez dnia",
        {"po_platnosci": PoPlatnosci.ZMIANA_FORMY, "dzien_zdarzenia": None},
        "pit.platnosc_brak_dnia_zdarzenia", "dzien_zdarzenia",
    ),
]


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(**zmiany: object) -> DanePlatnosci:
    return replace(BAZA, **zmiany)


def _licz(przepisy: Przepisy, dane: DanePlatnosci, dzien: date = DZIEN_GOTOWKI) -> Obliczenie:
    return policz(PLATNOSC_POZA_RACHUNKIEM, dane, cechy=CECHY, na_dzien=dzien, przepisy=przepisy)


def _kwota(obliczenie: Obliczenie, klucz: str) -> Decimal:
    return obliczenie.kwota(klucz).wartosc


def _ustalenie(obliczenie: Obliczenie, klucz: str) -> object:
    for ustalenie in obliczenie.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    raise AssertionError(f"Brak ustalenia {klucz}")


@pytest.mark.parametrize(
    ("opis", "zmiany", "dzien", "naruszenie", "wylaczona"),
    [pytest.param(*przypadek, id=przypadek[0]) for przypadek in PRZYPADKI],
)
def test_naruszenie_i_kwota_wylaczona(
    przepisy: Przepisy, opis: str, zmiany: dict[str, object], dzien: date, naruszenie: str, wylaczona: str,
) -> None:
    obliczenie = _licz(przepisy, _dane(**zmiany), dzien)
    assert _ustalenie(obliczenie, "naruszenie") == naruszenie
    assert _kwota(obliczenie, "kwota_wylaczona") == Decimal(wylaczona)


@pytest.mark.parametrize(
    ("opis", "zmiany", "kod", "pole"),
    [pytest.param(*braki, id=braki[0]) for braki in BRAKI],
)
def test_brakujaca_dana_jest_odmowa(
    przepisy: Przepisy, opis: str, zmiany: dict[str, object], kod: str, pole: str,
) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, _dane(**zmiany))
    assert blad.value.kod == kod
    assert blad.value.pole == pole
    assert kod in KODY_ODMOW


# Brzmienie bierze wcześniejszą z dat: płatności i faktury (DU/2026/1371 art. 3 ust. 2), a bez faktury dzień płatności.
@pytest.mark.parametrize(
    ("dzien", "data_faktury", "nowe"),
    [
        (date(2026, 12, 30), date(2027, 1, 4), False),
        (date(2027, 1, 5), date(2026, 12, 31), False),
        (date(2027, 1, 5), date(2027, 1, 4), True),
        (date(2026, 12, 30), None, False),
        (date(2027, 1, 5), None, True),
    ],
)
def test_brzmienie_wedlug_wczesniejszej_z_dat_platnosci_i_faktury(
    przepisy: Przepisy, dzien: date, data_faktury: date | None, nowe: bool,
) -> None:
    obliczenie = _licz(przepisy, _dane(**{**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": data_faktury}), dzien)
    assert obliczenie.ustalenie("pit.platnosci_brzmienie_2027").wartosc is nowe
    assert any(ustalenie.klucz == "dawne_brzmienie" for ustalenie in obliczenie.ustalenia) is not nowe


# Przed 1.01.2027 r. podstawą jest sam art. 22p ust. 1; art. 3 ust. 2 ustawy zmieniającej dotyczy dopiero płatności z 2027 r.
@pytest.mark.parametrize(
    ("dzien", "data_faktury", "podstawa"),
    [
        (date(2026, 3, 2), None, PIT_22P_1),
        (date(2026, 12, 30), date(2027, 1, 4), PIT_22P_1),
        (date(2027, 1, 5), date(2026, 12, 31), PIT_22P_DAWNE_BRZMIENIE),
    ],
)
def test_dawne_brzmienie_cytuje_podstawe_wedlug_roku_platnosci(
    przepisy: Przepisy, dzien: date, data_faktury: date | None, podstawa: Podstawa,
) -> None:
    obliczenie = _licz(przepisy, _dane(**{**PRZELEW_BEZ_ZAWIADOMIENIA, "data_faktury": data_faktury}), dzien)
    ustalenie = next(u for u in obliczenie.ustalenia if u.klucz == "dawne_brzmienie")
    assert ustalenie.przepisy == (podstawa,)


def test_p01_zmiana_daty_na_2025_korekta_za_miesiac_platnosci(przepisy: Przepisy) -> None:
    dzien = date(2025, 1, 15)
    obliczenie = _licz(przepisy, _dane(data_faktury=dzien), dzien)
    assert _kwota(obliczenie, "kwota_wylaczona") == Decimal("20000")
    assert _kwota(obliczenie, "zmniejszenie_kosztow") == Decimal("20000")
    assert _ustalenie(obliczenie, "dzien_korekty") == date(2025, 1, 31)


def test_p07_zmniejszenie_i_zwiekszenie_przychodu(przepisy: Przepisy) -> None:
    obliczenie = _licz(przepisy, _dane(platnosc=Decimal("12300"), koszty_okresu=Decimal("6000")))
    assert _kwota(obliczenie, "zmniejszenie_kosztow") == Decimal("6000")
    assert _kwota(obliczenie, "zwiekszenie_przychodu") == Decimal("4000")


def test_p08_koszt_niezaliczony_zeruje_obie_korekty(przepisy: Przepisy) -> None:
    obliczenie = _licz(przepisy, _dane(platnosc=Decimal("12300"), zaliczono_do_kosztow=False))
    assert _kwota(obliczenie, "kwota_wylaczona") == Decimal("10000")
    assert _kwota(obliczenie, "zmniejszenie_kosztow") == Decimal("0")
    assert _kwota(obliczenie, "zwiekszenie_przychodu") == Decimal("0")


def test_p21_likwidacja_korekta_za_miesiac_likwidacji(przepisy: Przepisy) -> None:
    dzien = date(2026, 5, 10)
    dane = _dane(data_faktury=dzien, po_platnosci=PoPlatnosci.LIKWIDACJA, dzien_zdarzenia=date(2026, 4, 20))
    obliczenie = _licz(przepisy, dane, dzien)
    assert _ustalenie(obliczenie, "dzien_korekty") == date(2026, 4, 30)
    assert _kwota(obliczenie, "zmniejszenie_kosztow") == Decimal("20000")


def test_p22_zmiana_formy_korekta_za_rok_przed_zmiana(przepisy: Przepisy) -> None:
    dane = _dane(
        data_faktury=date(2026, 12, 10),
        po_platnosci=PoPlatnosci.ZMIANA_FORMY,
        dzien_zdarzenia=date(2027, 1, 1),
    )
    obliczenie = _licz(przepisy, dane, date(2027, 2, 10))
    assert _ustalenie(obliczenie, "dzien_korekty") == date(2026, 12, 31)
    assert _kwota(obliczenie, "zmniejszenie_kosztow") == Decimal("20000")


def test_brak_naruszenia_nie_ustala_dnia_korekty(przepisy: Przepisy) -> None:
    obliczenie = _licz(przepisy, _dane(wartosc_transakcji=Decimal("15000"), platnosc=Decimal("15000")))
    assert all(ustalenie.klucz != "dzien_korekty" for ustalenie in obliczenie.ustalenia)


def test_termin_zawiadomienia_sprzed_grudnia_2024_to_odmowa_silnika(przepisy: Przepisy) -> None:
    # Termin zawiadomienia zaczyna się 17.12.2024, więc płatność wcześniejsza nie ma wartości terminu.
    dane = _dane(
        przez_rachunek=True,
        data_faktury=date(2024, 6, 3),
        sprzedawca_vat_czynny=True,
        rachunek_w_wykazie=False,
        pierwszy_przelew=date(2024, 6, 3),
        zawiadomienie=date(2024, 6, 5),
    )
    with pytest.raises(Odmowa):
        _licz(przepisy, dane, date(2024, 6, 3))


def test_wybor_podaje_stan_dla_wszystkich_zestawow_firmy() -> None:
    for cechy in DOPUSZCZALNE:
        for dzien in (date(2024, 2, 6), DZIEN_GOTOWKI):
            wynik = PLATNOSC_POZA_RACHUNKIEM.dostepnosc(cechy, dzien)
            assert wynik.stan in (Stan.LICZY, Stan.NIE_DOTYCZY)


def test_wybor_przed_dniem_obowiazywania_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        PLATNOSC_POZA_RACHUNKIEM.dostepnosc(CECHY, date(2024, 2, 5))
    assert blad.value.kod == "przepisy.brak_reguly"


# Każdy wyłączenie z pkt 2 do 4 ma własne ustalenie z podstawą, więc ślad pokazuje, które z nich zwolniło płatność.
@pytest.mark.parametrize(
    ("zmiany", "klucz", "podstawa"),
    [
        ({"rachunek_banku": True}, "wylaczenie_rachunek_banku", PIT_22P_4_2),
        (
            {"adnotacja_podzielonej": True, "zaplacono_podzielona": True},
            "wylaczenie_mechanizm_podzielonej",
            PIT_22P_4_3,
        ),
        ({"rozlicza_nabywca": True}, "wylaczenie_rozlicza_nabywca", PIT_22P_4_4),
    ],
)
def test_wylaczenie_ma_wlasne_ustalenie_z_podstawa(
    przepisy: Przepisy, zmiany: dict[str, object], klucz: str, podstawa: Podstawa
) -> None:
    obliczenie = _licz(przepisy, _dane(przez_rachunek=True, **zmiany))
    assert _ustalenie(obliczenie, "naruszenie") == "BRAK"
    ustalenie = obliczenie.ustalenie(klucz)
    assert ustalenie.wartosc is True
    assert ustalenie.przepisy == (podstawa,)


# Wyjątek, który nie zachodzi, też ma ustalenie, a jego podstawa to jego własny pkt, nie cudzy.
def test_wylaczenia_sa_osobne(przepisy: Przepisy) -> None:
    obliczenie = _licz(przepisy, _dane(przez_rachunek=True, rozlicza_nabywca=True))
    assert obliczenie.ustalenie("wylaczenie_rachunek_banku").wartosc is False
    assert obliczenie.ustalenie("wylaczenie_rachunek_banku").przepisy == (PIT_22P_4_2,)
    assert obliczenie.ustalenie("wylaczenie_mechanizm_podzielonej").wartosc is False
    assert obliczenie.ustalenie("wylaczenie_mechanizm_podzielonej").przepisy == (PIT_22P_4_3,)
    assert obliczenie.ustalenie("wylaczenie_rozlicza_nabywca").wartosc is True
    assert obliczenie.ustalenie("wylaczenie_rozlicza_nabywca").przepisy == (PIT_22P_4_4,)

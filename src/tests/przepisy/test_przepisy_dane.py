"""Punkty „Przyjęcie” kroku FC-2 na prawdziwych danych z `dane/` i na małym katalogu TOML."""

import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import AKTY_PLIK, wczytaj
from eliczydlo.silnik.odmowa import Odmowa


def test_placa_minimalna_31_12_2026_daje_4806() -> None:
    wartosc = wczytaj().wartosc("rdzen.minimalne_wynagrodzenie", date(2026, 12, 31))
    assert wartosc.wartosc == Decimal("4806")


def test_placa_minimalna_1_01_2027_daje_4950() -> None:
    wartosc = wczytaj().wartosc("rdzen.minimalne_wynagrodzenie", date(2027, 1, 1))
    assert wartosc.wartosc == Decimal("4950")


def test_placa_minimalna_1_01_2028_to_brak_wartosci_z_gdzie_szukac() -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj().wartosc("rdzen.minimalne_wynagrodzenie", date(2028, 1, 1))
    assert blad.value.kod == "przepisy.brak_wartosci"
    assert blad.value.co_dalej == (
        "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu na dany rok"
    )


def test_plik_z_sama_wersja_2027_daje_brak_wartosci_31_12_2026(tmp_path: Path) -> None:
    # Kwota jest fikcyjna. ELI musi być aktem z akty.toml, bo walidacja go sprawdza.
    (tmp_path / "rdzen.toml").write_text(
        """
[[fakt]]
klucz = "rdzen.minimalne_wynagrodzenie"
nazwa = "Minimalne wynagrodzenie za pracę"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_kalendarzowy"
gdzie_szukac = "rozporządzenie testowe"

[[fakt.wersja]]
od = 2027-01-01
do = 2027-12-31
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "§ 1" }
koniec = "nastepna_wartosc"
wartosc = "5000"
podstawy = [{ eli = "DU/1991/350", jednostka = "§ 1" }]
""",
        encoding="utf-8",
    )
    with pytest.raises(Odmowa) as blad:
        wczytaj(tmp_path).wartosc("rdzen.minimalne_wynagrodzenie", date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_limit_vat_bez_wersji_200_000_daje_brak_wartosci_31_12_2025() -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj().wartosc("vat.limit_zwolnienia", date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_stawka_liniowa_dziala_1_01_2028() -> None:
    wartosc = wczytaj().wartosc("pit.liniowy_stawka", date(2028, 1, 1))
    assert wartosc.wartosc == Decimal("0.19")


def test_stan_prawny_zbioru_to_dzien_z_gory_akty_toml() -> None:
    # Oczekiwany dzień czytam osobno z pliku, żeby test nie porównywał kodu sam ze sobą.
    with AKTY_PLIK.open("rb") as plik:
        oczekiwany = tomllib.load(plik)["stan_prawny"]
    assert wczytaj().stan_prawny == oczekiwany


def test_kazdy_klucz_z_danych_ma_wersje() -> None:
    zbior = wczytaj()
    for klucz in zbior.klucze():
        assert zbior.wersje(klucz), klucz

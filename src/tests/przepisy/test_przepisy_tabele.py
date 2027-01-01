"""Punkty „Przyjęcie” kroku FC-4: skala, rekompensata i walidacja tabel.

Skala i rekompensata czytają prawdziwe tabele z `dane/`. Walidacja używa małych plików TOML
z fikcyjnymi danymi, żeby błąd zapisu był jedyną różnicą między przypadkami.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.podstawa import Wartosc

DZIEN = date(2026, 12, 31)

# Nagłówek fikcyjnej tabeli progowej; każdy test dopisuje własne wiersze.
_NAGLOWEK_PROGOWEJ = """
[[tabela]]
klucz = "faktury.progi_testowe"
nazwa = "Progi testowe"
jednostka_progu = "ZL"
kolumny = { kwota = "EUR" }
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"

[[tabela.wersja]]
od = 2000-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1997/926", jednostka = "art. 1" }
podstawy = [{ eli = "DU/1997/926", jednostka = "art. 1" }]
"""


def _katalog_z_tabela(tmp_path: Path, tresc: str) -> Path:
    (tmp_path / "faktury.toml").write_text(_NAGLOWEK_PROGOWEJ + tresc, encoding="utf-8")
    return tmp_path


def _rekompensata(kwota_zl: str) -> Wartosc:
    tabela = wczytaj().tabela("faktury.rekompensata_koszty", DZIEN)
    wiersz = tabela.dla_kwoty(Decimal(kwota_zl))
    return wiersz.wartosc(f"faktury.rekompensata_koszty/{wiersz.kod}/kwota")


def test_skala_120000_zl_daje_wiersz_1_i_podatek_14400_minus_3600_to_10800() -> None:
    wiersz = wczytaj().tabela("pit.skala", DZIEN).dla_kwoty(Decimal("120000"))
    assert wiersz.kod == "1"
    stawka = wiersz.wartosc("pit.skala/1/stawka").wartosc
    zmniejszenie = wiersz.wartosc("pit.skala/1/zmniejszenie").wartosc
    assert stawka * Decimal("120000") == Decimal("14400")
    assert stawka * Decimal("120000") - zmniejszenie == Decimal("10800")


def test_skala_150000_zl_daje_wiersz_2_i_podatek_10800_plus_9600_to_20400() -> None:
    wiersz = wczytaj().tabela("pit.skala", DZIEN).dla_kwoty(Decimal("150000"))
    assert wiersz.kod == "2"
    stala = wiersz.wartosc("pit.skala/2/stala").wartosc
    stawka = wiersz.wartosc("pit.skala/2/stawka").wartosc
    ponad = wiersz.wartosc("pit.skala/2/ponad").wartosc
    assert stawka * (Decimal("150000") - ponad) == Decimal("9600")
    assert stala + stawka * (Decimal("150000") - ponad) == Decimal("20400")


def test_skala_120000_01_zl_daje_wiersz_2() -> None:
    wiersz = wczytaj().tabela("pit.skala", DZIEN).dla_kwoty(Decimal("120000.01"))
    assert wiersz.kod == "2"


def test_skala_klucz_granicy_to_pit_skala_2_ponad_z_wartoscia_120000() -> None:
    wiersz = wczytaj().tabela("pit.skala", DZIEN).dla_kwoty(Decimal("150000"))
    granica = wiersz.wartosc("pit.skala/2/ponad")
    assert granica.klucz == "pit.skala/2/ponad"
    assert granica.wartosc == Decimal("120000")
    assert granica.jednostka == Jednostka.ZL


def test_rekompensata_5000_zl_daje_40_euro() -> None:
    wartosc = _rekompensata("5000")
    assert wartosc.wartosc == Decimal("40")
    assert wartosc.jednostka == Jednostka.EUR


def test_rekompensata_5000_01_zl_daje_70_euro() -> None:
    assert _rekompensata("5000.01").wartosc == Decimal("70")


def test_rekompensata_49999_99_zl_daje_70_euro() -> None:
    assert _rekompensata("49999.99").wartosc == Decimal("70")


def test_rekompensata_50000_zl_daje_100_euro() -> None:
    assert _rekompensata("50000").wartosc == Decimal("100")


def test_malejace_do_odrzuca_tabele(tmp_path: Path) -> None:
    katalog = _katalog_z_tabela(
        tmp_path,
        """wiersze = [
  { kod = "1", nazwa = "do 5000 zł", do = "5000", kwota = "40" },
  { kod = "2", nazwa = "do 4000 zł", do = "4000", kwota = "70" },
  { kod = "3", nazwa = "od 4000 zł", kwota = "100" },
]
""",
    )
    with pytest.raises(ValueError, match="do wiersza 2 nie jest większe od poprzedniego"):
        wczytaj(katalog).tabela("faktury.progi_testowe", DZIEN)


def test_powtorzony_kod_odrzuca_tabele(tmp_path: Path) -> None:
    katalog = _katalog_z_tabela(
        tmp_path,
        """wiersze = [
  { kod = "1", nazwa = "do 5000 zł", do = "5000", kwota = "40" },
  { kod = "1", nazwa = "od 5000 zł", kwota = "70" },
]
""",
    )
    with pytest.raises(ValueError, match="dwa wiersze z kodem 1"):
        wczytaj(katalog).tabela("faktury.progi_testowe", DZIEN)


def test_wiersz_bez_kolumny_odrzuca_tabele(tmp_path: Path) -> None:
    katalog = _katalog_z_tabela(
        tmp_path,
        """wiersze = [
  { kod = "1", nazwa = "do 5000 zł", do = "5000", kwota = "40" },
  { kod = "2", nazwa = "od 5000 zł" },
]
""",
    )
    with pytest.raises(ValueError, match="nie ma kolumny kwota"):
        wczytaj(katalog).tabela("faktury.progi_testowe", DZIEN)


def test_dwa_wiersze_z_symbolem_745_daja_stawki_0_14_i_0_18(tmp_path: Path) -> None:
    (tmp_path / "faktury.toml").write_text(
        """
[[tabela]]
klucz = "faktury.kody_testowe"
nazwa = "Kody testowe"
kolumny = { stawka = "ULAMEK" }
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"

[[tabela.wersja]]
od = 2000-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1997/926", jednostka = "art. 1" }
podstawy = [{ eli = "DU/1997/926", jednostka = "art. 1" }]
wiersze = [
  { kod = "1", nazwa = "pierwszy", symbol = "745", stawka = "0.14" },
  { kod = "2", nazwa = "drugi", symbol = "745", stawka = "0.18" },
]
""",
        encoding="utf-8",
    )
    tabela = wczytaj(tmp_path).tabela("faktury.kody_testowe", DZIEN)
    stawki = [
        wiersz.wartosc(f"faktury.kody_testowe/{wiersz.kod}/stawka").wartosc
        for wiersz in tabela.dla_symbolu("745")
    ]
    assert stawki == [Decimal("0.14"), Decimal("0.18")]

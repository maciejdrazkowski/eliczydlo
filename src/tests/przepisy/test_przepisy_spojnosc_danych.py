"""Spójność danych przepisów: każdy akt z podstaw jest w `akty.toml`, a wiersze tabel progowych nie zderzają kluczy.

Dane są prawdziwe (`dane/*.toml`), a przykłady fikcyjne tam, gdzie wczytuje się je z katalogu tymczasowego.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterator, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.przepisy import zbior
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek

JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
DZIEN_SKALI = date(2026, 12, 31)
DNI_WCZYTANIA = (date(2026, 1, 1), date(2026, 6, 30), date(2027, 1, 1))


def _eli_w_wpisach(wpisy: object) -> Iterator[str]:
    """Wszystkie wartości `eli` w zagnieżdżonych tabelach TOML: podstawy, `od_podstawa`, `zrodlo` itd."""
    if isinstance(wpisy, Mapping):
        for klucz, wartosc in wpisy.items():
            if klucz == "eli" and isinstance(wartosc, str):
                yield wartosc
            else:
                yield from _eli_w_wpisach(wartosc)
    elif isinstance(wpisy, list):
        for element in wpisy:
            yield from _eli_w_wpisach(element)


def _eli_z_danych_modulow() -> dict[str, set[str]]:
    """Dla każdego pliku `dane/<modul>.toml` zbiór ELI cytowanych w jego wpisach."""
    wynik: dict[str, set[str]] = {}
    for sciezka in sorted(zbior.KATALOG_DANYCH.glob("*.toml")):
        with sciezka.open("rb") as plik:
            dane = tomllib.load(plik)
        wynik[sciezka.name] = set(_eli_w_wpisach({rodzaj: dane[rodzaj] for rodzaj in ("fakt", "okres", "tabela", "termin") if rodzaj in dane}))
    return wynik


def _eli_z_wykazu() -> set[str]:
    with zbior.AKTY_PLIK.open("rb") as plik:
        dane = tomllib.load(plik)
    return {str(akt["eli"]) for akt in dane["akt"]}


def _zapisz(katalog: Path, nazwa: str, tresc: str) -> None:
    (katalog / nazwa).write_text(tresc, encoding="utf-8")


def test_kazdy_akt_cytowany_w_danych_jest_w_akty_toml() -> None:
    wykaz = _eli_z_wykazu()
    for plik, cytowane in _eli_z_danych_modulow().items():
        brakujace = sorted(cytowane - wykaz)
        assert brakujace == [], f"{plik} cytuje akty spoza akty.toml: {brakujace}"


def test_rdzen_wypadkowa_najwyzsza_stopa_ma_akt_z_wykazu() -> None:
    # DU/2026/1773 zmienia zał. 2b rozporządzenia o różnicowaniu stopy wypadkowej.
    assert "DU/2026/1773" in _eli_z_wykazu()


@pytest.mark.parametrize("dzien", DNI_WCZYTANIA)
def test_wszystkie_moduly_wczytuja_sie_na_dzien(dzien: date) -> None:
    zbior_przepisow = wczytaj()
    for klucz in zbior_przepisow.klucze():
        try:
            zbior_przepisow.obowiazuje(klucz, dzien)
        except Odmowa:
            continue


@pytest.mark.parametrize("dzien", DNI_WCZYTANIA)
def test_stopa_najwyzsza_grup_wypadkowej_to_3_33_procent(dzien: date) -> None:
    # Najwyższa stopa w zał. 2 i 2b (DU/2026/1773) to 3,33 %, czyli 0.0333.
    assert wczytaj().wartosc("rdzen.wypadkowa_najwyzsza_stopa_grup", dzien).wartosc == Decimal("0.0333")


def test_brak_aktu_w_wykazie_odrzuca_plik_danych(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wykaz = tmp_path / "akty.toml"
    wykaz.write_text(
        'stan_prawny = 2026-12-15\n\n[[akt]]\neli = "DU/1991/350"\ntytul = "PIT"\nsprawdzono = 2026-12-15\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(zbior, "AKTY_PLIK", wykaz)
    katalog = tmp_path / "dane"
    katalog.mkdir()
    _zapisz(
        katalog,
        "rdzen.toml",
        """
[[fakt]]
klucz = "rdzen.stopa_testowa"
nazwa = "Stopa testowa"
jednostka = "ULAMEK"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
[[fakt.wersja]]
od = 2027-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/2026/1773", jednostka = "§ 2" }
wartosc = "0.0333"
podstawy = [{ eli = "DU/2026/1773", jednostka = "§ 2" }]
""",
    )
    with pytest.raises(ValueError, match="DU/2026/1773 nie jest aktem bazowym"):
        wczytaj(katalog).wartosc("rdzen.stopa_testowa", date(2027, 1, 1))


def test_pit_skala_granice_nie_zderzaja_sie_z_kwotami_wiersza() -> None:
    r = Rachunek(JDG_KPIR, DZIEN_SKALI, wczytaj(), "test:pit_skala", policz)
    wiersz_1 = r.wiersz_tabeli("pit.skala", kod="1")
    wiersz_2 = r.wiersz_tabeli("pit.skala", kwota=r.dana("podstawa", "Podstawa", Decimal("150000"), Jednostka.ZL))
    assert wiersz_1.kod == "1"
    assert wiersz_2.kod == "2"
    klucze = [kwota.klucz for kwota in r.kwoty]
    assert klucze.count("pit.skala/1/do") == 1
    assert klucze.count("pit.skala/2/ponad") == 1
    assert len(klucze) == len(set(klucze))


def test_pit_skala_kolumny_wiersza_maja_wartosci_z_zapisu() -> None:
    r = Rachunek(JDG_KPIR, DZIEN_SKALI, wczytaj(), "test:pit_skala_kolumny", policz)
    wiersz = r.wiersz_tabeli("pit.skala", kod="1")
    assert wiersz.kwota("stawka").wartosc == Decimal("0.12")
    assert wiersz.kwota("zmniejszenie").wartosc == Decimal("3600")


_PROGI_TESTOWE = """
[[tabela]]
klucz = "faktury.progi_testowe"
nazwa = "Progi testowe"
jednostka_progu = "ZL"
kolumny = { stawka = "ULAMEK" }
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"
[[tabela.wersja]]
od = 2026-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 27 ust. 1" }
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 27 ust. 1" }]
wiersze = [
  { kod = "1", nazwa = "do 100 zł", do = "100", stawka = "0.1" },
  { kod = "2", nazwa = "ponad 100 zł", stawka = "0.2" },
]
"""


def test_tabela_progowa_inna_niz_pit_nie_zderza_kluczy(tmp_path: Path) -> None:
    _zapisz(tmp_path, "faktury.toml", _PROGI_TESTOWE)
    r = Rachunek(JDG_KPIR, date(2026, 6, 1), wczytaj(tmp_path), "test:progi", policz)
    wiersz = r.wiersz_tabeli("faktury.progi_testowe", kwota=r.dana("p", "Kwota", Decimal("150"), Jednostka.ZL))
    assert wiersz.kod == "2"
    klucze = [kwota.klucz for kwota in r.kwoty]
    assert "faktury.progi_testowe/2/ponad" in klucze
    assert len(klucze) == len(set(klucze))


@pytest.mark.parametrize("kolumna", ["ponad", "do"])
def test_kolumna_o_nazwie_granicy_odrzuca_tabele(tmp_path: Path, kolumna: str) -> None:
    tresc = _PROGI_TESTOWE.replace('kolumny = { stawka = "ULAMEK" }', f'kolumny = {{ stawka = "ULAMEK", {kolumna} = "ZL" }}')
    _zapisz(tmp_path, "faktury.toml", tresc)
    with pytest.raises(ValueError, match="złej nazwie"):
        wczytaj(tmp_path).tabela("faktury.progi_testowe", date(2026, 6, 1))

"""Nazwy encji i pól w historii: przykłady H4 i N1 do N6, pokrycie tabel z `TABELE` i pól zapisu oraz sieci."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import nazwy_historii
from eliczydlo.moduly.rdzen.nazwy_historii import (
    PLIK_ENCJI,
    PLIK_POL,
    nazwa_encji,
    nazwa_pola,
    nazwa_wejscia,
    wczytaj_encje,
    wczytaj_pola,
)
from eliczydlo.operacje.deklaracja import PoleWejscia
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.silnik.baza.klasy import TABELE, Klasa

SCIEZKA_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
sys.path.insert(0, str(SCIEZKA_SCRIPTS))

import spis_nazw_historii  # noqa: E402

# Liczby wierszy `stara` z pierwszego biegu `--stare` na starym kodzie: ETYKIETY_ENCJI i NAZWY_POL_DANYCH.
LICZBA_STARA_ENCJI = 179
LICZBA_STARA_POL = 24
# Klasy, których zmiany nie trafiają do dziennika jako tabela: dziennik nie zmienia siebie, a STAN to stan wykonania.
POMINIETE_KLASY = (Klasa.DZIENNIK, Klasa.STAN)
# Nagłówki plików nazw, żeby testy zapisywały pliki w tym samym kształcie co skrypt.
NAGLOWEK_POL = "operacja\tpole\tnazwa\tpochodzenie\n"
NAGLOWEK_ENCJI = "klucz\tnazwa\tpochodzenie\n"


@pytest.fixture
def plik_pol_testowy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    plik = tmp_path / "nazwy_pol.tsv"
    plik.write_text(
        NAGLOWEK_POL
        + "*\tblad\tbłąd\tstara\n"
        + "op_a\tcena\tCena\tnowa\n"
        + "op_a\tkwota\tKwota dowodu\tnowa\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(nazwy_historii, "PLIK_POL", plik)
    nazwy_historii._pola.cache_clear()
    yield plik
    nazwy_historii._pola.cache_clear()


def test_h4_encja_ma_nazwe_a_nieznana_zostaje_kluczem() -> None:
    assert nazwa_encji("zdarzenie_podmiotu") == "Zdarzenie spółki"
    assert nazwa_encji("xyz") == "xyz"


def test_n1_pole_z_etykieta_w_deklaracji_daje_etykiete(plik_pol_testowy: Path) -> None:
    assert nazwa_pola("op_a", "kwota") == "Kwota dowodu"


def test_n2_kwota_w_groszach_szuka_nazwy_bez_konca_gr(plik_pol_testowy: Path) -> None:
    assert nazwa_pola("op_a", "cena_gr") == "Cena"


def test_n3_stare_pole_blad_ma_nazwe_z_pliku() -> None:
    assert nazwa_pola("nieznana_operacja", "blad") == "błąd"


def test_n4_nieznane_pole_zostaje_kluczem() -> None:
    assert nazwa_pola("nieznana_operacja", "foo") == "foo"


def test_n5_pole_poufne_nie_trafia_do_pliku() -> None:
    wiersze = spis_nazw_historii.wiersze_pol(
        "op_a",
        (PoleWejscia("pin", "PIN", poufne=True), PoleWejscia("kwota", "Kwota")),
    )
    assert wiersze == [("op_a", "kwota", "Kwota")]
    assert nazwa_pola("op_a", "pin") == "pin"


def test_n6_wejscie_ma_nazwe_stare_zrodla_tez_a_nieznane_zostaje() -> None:
    assert nazwa_wejscia("CLI") == "wiersz poleceń"
    assert nazwa_wejscia("gui") == "okno"
    assert nazwa_wejscia("abc") == "abc"


def test_pole_pozycje_daje_tez_podpole_z_kropka() -> None:
    pola = (PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("stawka", "Stawka"),)),)
    assert spis_nazw_historii.wiersze_pol("op_a", pola) == [
        ("op_a", "pozycje", "Pozycje"),
        ("op_a", "pozycje.stawka", "Stawka"),
    ]


def test_kazda_tabela_zapisywana_do_dziennika_ma_nazwe() -> None:
    nazwane = {wiersz.klucz for wiersz in wczytaj_encje(PLIK_ENCJI)}
    brak = sorted(klucz for klucz, opis in TABELE.items() if opis.klasa not in POMINIETE_KLASY and klucz not in nazwane)
    assert not brak, (
        f"Bez nazwy w {PLIK_ENCJI.name}: {', '.join(brak)}. "
        "Dopisz wiersz `nowa` z nazwą tabeli do pliku."
    )


def test_kazde_pole_zapisu_i_sieci_ma_wiersz() -> None:
    wiersze = {(wiersz.operacja, wiersz.pole) for wiersz in wczytaj_pola(PLIK_POL)}
    brak = sorted(
        f"{operacja}.{pole}"
        for operacja, pole, _nazwa in spis_nazw_historii._wiersze_nowe_pol(REJESTR.wszystkie())
        if (operacja, pole) not in wiersze
    )
    assert not brak, f"Bez wiersza w {PLIK_POL.name}: {', '.join(brak)}. Uruchom {spis_nazw_historii.__name__}."


def test_liczba_wierszy_stara_encji_i_pol_z_pierwszego_biegu() -> None:
    assert sum(wiersz.pochodzenie == "stara" for wiersz in wczytaj_encje(PLIK_ENCJI)) == LICZBA_STARA_ENCJI
    assert sum(wiersz.pochodzenie == "stara" for wiersz in wczytaj_pola(PLIK_POL)) == LICZBA_STARA_POL


def test_stare_uruchamia_sie_raz_na_plik(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    katalog = tmp_path / "stary"
    (katalog / "uslugi").mkdir(parents=True)
    (katalog / "uslugi" / "historia.py").write_text(
        'OPISY_OPERACJI: dict[str, str] = {"abc": "Zrobiono abc"}\n'
        'OPISY_NIEUDANYCH: dict[str, str] = {}\n'
        'ETYKIETY_ENCJI: dict[str, str] = {"kontrahent": "Kontrahent"}\n'
        'NAZWY_POL_DANYCH: dict[str, str] = {"blad": "błąd"}\n',
        encoding="utf-8",
    )
    nazwy = tmp_path / "nazwy_operacji.tsv"
    encje = tmp_path / "nazwy_encji.tsv"
    pola = tmp_path / "nazwy_pol.tsv"
    encje.write_text(NAGLOWEK_ENCJI, encoding="utf-8")
    pola.write_text(NAGLOWEK_POL, encoding="utf-8")
    monkeypatch.setattr(spis_nazw_historii, "PLIK_NAZW", nazwy)
    monkeypatch.setattr(spis_nazw_historii, "PLIK_ENCJI", encje)
    monkeypatch.setattr(spis_nazw_historii, "PLIK_POL", pola)
    assert spis_nazw_historii.main(["--stare", str(katalog)]) == 0
    assert [w.klucz for w in wczytaj_encje(encje)] == ["kontrahent"]
    assert spis_nazw_historii.main(["--stare", str(katalog)]) == 1

"""Wybór programu przy starcie: stan BRAK z modułem nowym, zagubione księgi, odczyt configu i ostrzeżenia."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from eliczydlo import wejscie_cli
from eliczydlo.stan_firmy import (
    StanFirmy,
    StanZnacznika,
    Znacznik,
    sciezka_nowej,
    sciezka_znacznika,
    stan_firmy,
    zapisz_znacznik,
)
from eliczydlo.wejscie_cli import main

KOD_STAREGO = 3
KOD_NOWEGO = 4
SEKCJA_BAZY = '[sciezki]\nbaza_danych = "eliczydlo.db"\n'


@pytest.fixture(autouse=True)
def _bez_srodowiska_i_szukania(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wynik nie może zależeć od zmiennej w środowisku CI ani od config.toml wyżej w drzewie.
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    monkeypatch.setattr(wejscie_cli, "_szukaj_w_gore", lambda _start: None)


@pytest.fixture
def programy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str]]]:
    wywolania: list[tuple[str, list[str]]] = []

    def stary(argv: list[str]) -> int:
        wywolania.append(("stary", argv))
        return KOD_STAREGO

    def nowy(argv: list[str]) -> int:
        wywolania.append(("nowy", argv))
        return KOD_NOWEGO

    modul_stary = types.ModuleType("eliczydlo.__main__")
    setattr(modul_stary, "main", stary)
    modul_nowy = types.ModuleType("eliczydlo.operacje.cli")
    setattr(modul_nowy, "main", nowy)
    monkeypatch.setitem(sys.modules, "eliczydlo.__main__", modul_stary)
    monkeypatch.setitem(sys.modules, "eliczydlo.operacje.cli", modul_nowy)
    return wywolania


def _config(tmp_path: Path, tresc: str) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(tresc, encoding="utf-8")
    return config


def _zagubiona(tmp_path: Path, tresc: str) -> Path:
    # Znacznik przełączenia bez nowego pliku to stan ZAGUBIONA.
    config = _config(tmp_path, tresc)
    zapisz_znacznik(tmp_path / "eliczydlo.db", Znacznik(StanZnacznika.PRZELACZONO, None, None, None, None, None, None))
    return config


@pytest.mark.parametrize("polecenie", [["pcc", "czynnosc-zapisz"], ["rdzen", "kopia-wyslij"]])
def test_brak_z_modulem_nowym_odpowiada_nowy_program(
    tmp_path: Path, programy: list[tuple[str, list[str]]], polecenie: list[str]
) -> None:
    # Firmy jeszcze nie ma w starym programie, a stary nie zna pcc ani rdzen, więc jego błąd argparse nic nie mówi.
    config = _config(tmp_path, SEKCJA_BAZY)
    argv = [*polecenie, "--config", str(config)]

    assert main(argv) == KOD_NOWEGO
    assert programy == [("nowy", argv)]


@pytest.mark.parametrize("polecenie", [["rdzen", "kopia"], ["rdzen", "kopia-zrob"]])
def test_brak_pliku_ksiag_z_prawdziwym_nowym_programem_odmawia_bez_zakladania_bazy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], polecenie: list[str]
) -> None:
    # Stan BRAK, a nowy program nie dostaje atrapy: odczyt i zapis kończą się odmową, nie błędem programu.
    config = _config(tmp_path, SEKCJA_BAZY)
    stara = tmp_path / "eliczydlo.db"

    # Kopia oddaje plik, więc bez katalogu docelowego odmówiłaby wcześniej i z innego powodu.
    cel = ["--zapisz-do", str(tmp_path / "wynik")] if polecenie == ["rdzen", "kopia"] else []

    wynik = main([*polecenie, *cel, "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert "Firma nie ma jeszcze ksiąg" in capsys.readouterr().out
    assert not sciezka_nowej(stara).exists()
    assert stan_firmy(stara) is StanFirmy.BRAK


@pytest.mark.parametrize(
    "tresc",
    [
        SEKCJA_BAZY + '\n[backup]\nzrzuty_katalog_lokalny = ""\n',
        'backup = "x"\n' + SEKCJA_BAZY,
    ],
)
def test_zagubione_ksiegi_przy_zlej_sekcji_kopii_daje_odmowe_z_katalogiem(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
    tresc: str,
) -> None:
    config = _zagubiona(tmp_path, tresc)

    wynik = main(["kpir", "status", "--config", str(config)])

    assert wynik == wejscie_cli.KOD_ODMOWA
    assert programy == []
    wyjscie = capsys.readouterr().out
    # Odmowa o katalogu idzie razem z resztą komunikatu, nie jako wyjątek.
    assert "Firma przeszła do nowych ksiąg" in wyjscie
    assert "nie jest nazwą katalogu" in wyjscie
    assert "Kopię nowych ksiąg" in wyjscie


def test_config_bez_prawa_odczytu_daje_odmowe_zamiast_wyjatku(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Prawa odczytu nie da się odebrać dla roota, więc błąd odczytu wstrzykujemy do funkcji czytającej config.
    config = _config(tmp_path, SEKCJA_BAZY)

    def bez_dostepu(_config: Path) -> Path:
        raise PermissionError(13, "Odmowa dostępu", str(config))

    monkeypatch.setattr(wejscie_cli, "sciezka_starej", bez_dostepu)

    assert main(["kpir", "status", "--config", str(config)]) == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert "Nie da się odczytać plików firmy" in capsys.readouterr().out


def test_katalog_w_miejscu_znacznika_daje_odmowe_odczytu_zamiast_sladu(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(tmp_path, SEKCJA_BAZY)
    # Katalog pod nazwą znacznika: czytanie pliku rzuca IsADirectoryError, tak samo dla roota.
    sciezka_znacznika(tmp_path / "eliczydlo.db").mkdir()

    assert main(["kpir", "status", "--config", str(config)]) == wejscie_cli.KOD_ODMOWA
    assert programy == []
    wyjscie = capsys.readouterr().out
    assert "Nie da się odczytać plików firmy" in wyjscie
    assert "Sprawdź prawo odczytu" in wyjscie


def test_config_bez_prawa_odczytu_przy_poleceniu_zawsze_nowym_ostrzega_i_idzie_dalej(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = _config(tmp_path, SEKCJA_BAZY)

    def bez_dostepu(_config: Path) -> Path:
        raise PermissionError(13, "Odmowa dostępu", str(config))

    monkeypatch.setattr(wejscie_cli, "sciezka_starej", bez_dostepu)
    argv = ["okno", "--config", str(config)]

    assert main(argv) == KOD_NOWEGO
    assert programy == [("nowy", argv)]
    assert "Znacznik firmy nie został uzupełniony" in capsys.readouterr().err


@pytest.mark.parametrize("tresc", ["[sciezki\n", 'sciezki = "x"\n'])
def test_zepsuty_config_przy_poleceniu_zawsze_nowym_ostrzega_na_stderr(
    tmp_path: Path,
    programy: list[tuple[str, list[str]]],
    capsys: pytest.CaptureFixture[str],
    tresc: str,
) -> None:
    # Zepsuty config nie zatrzymuje polecenia, które wcześniej go nie czytało, ale nie wolno tego zrobić po cichu.
    config = _config(tmp_path, tresc)
    argv = ["okno", "--config", str(config)]

    assert main(argv) == KOD_NOWEGO
    assert programy == [("nowy", argv)]
    assert "Znacznik firmy nie został uzupełniony" in capsys.readouterr().err


def test_sciezki_zlego_typu_daje_odmowe_konfiguracji(
    tmp_path: Path, programy: list[tuple[str, list[str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    # Założenie: stan_firmy.sciezka_starej podnosi ValueError, gdy `sciezki` nie jest tabelą.
    config = _config(tmp_path, 'sciezki = "x"\n')

    assert main(["kpir", "status", "--config", str(config)]) == wejscie_cli.KOD_ODMOWA
    assert programy == []
    assert "baza_danych" in capsys.readouterr().out

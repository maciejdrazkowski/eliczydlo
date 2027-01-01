"""Wybór programu odrzuca literówki w okno.toml i jawny `--config` bez pliku.

Stara baza w configu wybiera stary program, więc literówka w trybie z takim configiem byłaby cicha
i zmieniłaby program, którego użytkownik nie chciał. Dane są fikcyjne, pliki w katalogu tymczasowym.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.okno.wybor import Program, WyborProgramu, wybierz

FIRMA_A = "1234563218"


@pytest.fixture
def stan(tmp_path: Path) -> Path:
    return tmp_path / "stan"


@pytest.fixture
def srodowisko(tmp_path: Path) -> dict[str, str]:
    return {"APPDATA": str(tmp_path / "appdata")}


@pytest.fixture
def katalog(tmp_path: Path) -> Path:
    katalog = tmp_path / "appdata" / "eliczydlo"
    katalog.mkdir(parents=True)
    return katalog


def _firma_ze_stara_baza(tmp_path: Path) -> Path:
    firma = tmp_path / "firma" / "config.toml"
    firma.parent.mkdir(parents=True)
    firma.write_text('[firma]\nnip = "1234563218"\n[sciezki]\nbaza_danych = "ksiegi.sqlite"\n', encoding="utf-8")
    (firma.parent / "ksiegi.sqlite").write_bytes(b"")
    return firma


def test_literowka_w_trybie_nie_wybiera_starego_programu(
    tmp_path: Path, srodowisko: dict[str, str], katalog: Path, stan: Path
) -> None:
    firma = _firma_ze_stara_baza(tmp_path)
    okno = katalog / "okno.toml"
    okno.write_text('[okno]\ntryb = "Serwer"\n', encoding="utf-8")
    # Nieznany tryb nie może wybrać starego programu po cichu, więc wybór kończy się błędem ze ścieżką pliku.
    with pytest.raises(ValueError, match="nieznany tryb") as blad:
        wybierz(("--config", str(firma)), srodowisko, stan)
    assert str(okno) in str(blad.value)


def test_literowka_w_widoku_to_blad_z_komunikatem(
    tmp_path: Path, srodowisko: dict[str, str], katalog: Path, stan: Path
) -> None:
    firma = _firma_ze_stara_baza(tmp_path)
    okno = katalog / "okno.toml"
    okno.write_text('[okno]\nwidok = "Okno"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="nieznany widok") as blad:
        wybierz(("--config", str(firma)), srodowisko, stan)
    assert str(okno) in str(blad.value)


def test_jawny_config_bez_pliku_to_odmowa_ze_sciezka(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    brak = tmp_path / "nie-ma" / "config.toml"
    # Jawnie wskazany plik, którego nie ma, to odmowa, bo użytkownik musi wiedzieć, że wskazanie się nie udało.
    with pytest.raises(ValueError, match="nie istnieje") as blad:
        wybierz(("--config", str(brak)), srodowisko, stan)
    assert str(brak) in str(blad.value)


def test_zmienna_srodowiskowa_bez_pliku_nadal_cicho_przechodzi(
    tmp_path: Path, srodowisko: dict[str, str], stan: Path
) -> None:
    # Świadoma decyzja: `ELICZYDLO_CONFIG` z instalatora może wskazywać nieistniejący plik, więc zostaje cicho.
    srodowisko["ELICZYDLO_CONFIG"] = str(tmp_path / "nie-ma" / "config.toml")
    assert wybierz((), srodowisko, stan) == WyborProgramu(Program.NOWY, None, nowe_ksiegi=False)

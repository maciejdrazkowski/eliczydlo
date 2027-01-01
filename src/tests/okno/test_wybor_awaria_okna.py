"""Awaria okna wyboru configu przy pierwszym starcie kończy program kodem błędu, a anulowanie kodem 0.

Okno ramki to atrapa `subprocess.run`, która zwraca zadany kod i wynik. Dane są fikcyjne.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from eliczydlo.okno import ramka, wybor
from eliczydlo.okno.wybor import Program, WyborProgramu


@pytest.fixture
def start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pierwszy start bez firmy w rejestrze: program pyta o config. Zwraca ścieżkę firmy do wyboru."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    firma = tmp_path / "firma" / "config.toml"
    firma.parent.mkdir()
    firma.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")

    def wybierz(argumenty: tuple[str, ...], _srodowisko: object, _stan: object) -> WyborProgramu:
        return WyborProgramu(Program.NOWY, firma if "--config" in argumenty else None, nowe_ksiegi=False)

    monkeypatch.setattr(wybor, "wybierz", wybierz)
    monkeypatch.setattr(wybor, "_trzeba_wskazac_config", lambda wyborze, _argumenty: wyborze.config is None)
    monkeypatch.setattr(wybor, "_okno_osobne", lambda: True)
    monkeypatch.setattr(wybor, "_polecenie_ramki", lambda: ("OKNO", "RAMKA.py"))
    monkeypatch.setattr(wybor, "_kopia_przy_starcie", lambda _wyborze, _katalog: wybor._Start.ZWYKLY)
    return firma


def _okno_wyboru(monkeypatch: pytest.MonkeyPatch, kod: int, wyjscie: bytes = b"") -> list[tuple[str, ...]]:
    polecenia: list[tuple[str, ...]] = []

    def uruchom(polecenie: list[str], check: bool = False, stdout: int | None = None) -> subprocess.CompletedProcess[bytes]:
        polecenia.append(tuple(polecenie))
        return subprocess.CompletedProcess(args=list(polecenie), returncode=kod, stdout=wyjscie)

    monkeypatch.setattr(wybor.subprocess, "run", uruchom)
    return polecenia


def _zapisz_ramki(monkeypatch: pytest.MonkeyPatch) -> tuple[list[Path | None], list[tuple[int, str]]]:
    uruchomione: list[Path | None] = []
    zgloszone: list[tuple[int, str]] = []

    def uruchom_ramke(wyborze: WyborProgramu, _argumenty: tuple[str, ...], *, kopia: bool) -> int:
        uruchomione.append(wyborze.config)
        return 0

    monkeypatch.setattr(wybor, "_uruchom_ramke", uruchom_ramke)
    monkeypatch.setattr(ramka, "zglos_blad_okna", lambda kod, tresc: zgloszone.append((kod, tresc)))
    return uruchomione, zgloszone


def test_awaria_okna_wyboru_konczy_bledem_a_nie_zerem(start: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uruchomione, zgloszone = _zapisz_ramki(monkeypatch)
    _okno_wyboru(monkeypatch, 7)
    # Kod błędu okna musi dać kod wyjścia inny niż 0, bo 0 oznacza anulowanie wyboru.
    assert wybor.main([]) == 1
    assert uruchomione == []
    assert [kod for kod, _tresc in zgloszone] == [7]


def test_brak_okna_przy_wyborze_konczy_bledem(start: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uruchomione, zgloszone = _zapisz_ramki(monkeypatch)
    _okno_wyboru(monkeypatch, ramka.KOD_BRAK_OKNA)
    assert wybor.main([]) == 1
    assert uruchomione == []
    # Ramka sama zgłasza brak okna na stderr i do okno.log, więc wybór nie zgłasza go drugi raz.
    assert zgloszone == []


def test_anulowanie_wyboru_nadal_konczy_zerem(start: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uruchomione, zgloszone = _zapisz_ramki(monkeypatch)
    _okno_wyboru(monkeypatch, 0, b"")
    assert wybor.main([]) == 0
    assert uruchomione == []
    assert zgloszone == []


def test_wybrany_config_startuje_ramke(start: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uruchomione, _zgloszone = _zapisz_ramki(monkeypatch)
    _okno_wyboru(monkeypatch, 0, f"{start}\n".encode("utf-8"))
    assert wybor.main([]) == 0
    assert uruchomione == [start]

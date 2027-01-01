"""Wybór istniejącego configu systemowym oknem przy pierwszym starcie.

Okno ramki jest atrapą `subprocess.run`: test sprawdza polecenie i czyta wynik ze standardowego wyjścia.
Dane są fikcyjne, pliki leżą w katalogu tymczasowym.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from eliczydlo.okno import wybor as modul_wyboru


def test_wybor_configu_systemowym_oknem_otwiera_wskazana_firme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "firma" / "config.toml"
    config.parent.mkdir()
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    monkeypatch.setattr(modul_wyboru, "_katalog_danych", lambda _srodowisko: tmp_path / "appdata")
    monkeypatch.setattr(modul_wyboru, "_okno_osobne", lambda: True)
    monkeypatch.setattr(modul_wyboru, "_polecenie_ramki", lambda: ("ramka",))
    monkeypatch.setattr(modul_wyboru, "_kopia_przy_starcie", lambda _wybor, _katalog: modul_wyboru._Start.ZWYKLY)

    # Okno wyboru to osobne polecenie ramki. Jego wynik wraca na standardowym wyjściu jako ścieżka.
    polecenia: list[tuple[str, ...]] = []

    def okno_wyboru(polecenie: list[str], check: bool = False, stdout: int | None = None) -> subprocess.CompletedProcess[bytes]:
        polecenia.append(tuple(polecenie))
        wynik = (str(config) + "\n").encode("utf-8")
        return subprocess.CompletedProcess(args=list(polecenie), returncode=0, stdout=wynik)

    monkeypatch.setattr(modul_wyboru.subprocess, "run", okno_wyboru)
    uruchomione: list[Path | None] = []

    def atrapa_ramki(wybor: modul_wyboru.WyborProgramu, _argumenty: tuple[str, ...], *, kopia: bool) -> int:
        uruchomione.append(wybor.config)
        return 0

    monkeypatch.setattr(modul_wyboru, "_uruchom_ramke", atrapa_ramki)

    assert modul_wyboru._petla(()) == 0
    assert polecenia == [("ramka", "--wybierz-config")]
    assert uruchomione == [config]

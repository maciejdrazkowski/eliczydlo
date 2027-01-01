"""Wybór istniejącego configu systemowym oknem przy pierwszym starcie (kontrakt FG, krok 8a).

Okno pywebview i wybór pliku są atrapami. Dane są fikcyjne, pliki leżą w katalogu tymczasowym.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.okno import ramka
from eliczydlo.okno import wybor as modul_wyboru


def test_wybor_configu_systemowym_oknem_otwiera_wskazana_firme(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "firma" / "config.toml"
    config.parent.mkdir()
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "dom"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "stan"))
    monkeypatch.delenv("ELICZYDLO_CONFIG", raising=False)
    monkeypatch.setattr(modul_wyboru, "_katalog_danych", lambda _srodowisko: tmp_path / "appdata")
    monkeypatch.setattr(modul_wyboru, "_polecenie_ramki", lambda: ("ramka",))
    monkeypatch.setattr(modul_wyboru, "_kopia_przy_starcie", lambda _wybor, _katalog: modul_wyboru._Start.ZWYKLY)
    # Atrapa okna: użytkownik wskazuje config, a okno pyta tylko raz, bo rejestr jest pusty
    monkeypatch.setattr(ramka, "wybierz_config_systemowo", lambda: config)
    uruchomione: list[Path | None] = []

    def atrapa_ramki(wybor: modul_wyboru.WyborProgramu, _argumenty: tuple[str, ...], *, kopia: bool) -> int:
        uruchomione.append(wybor.config)
        return 0

    monkeypatch.setattr(modul_wyboru, "_uruchom_ramke", atrapa_ramki)

    assert modul_wyboru._petla(()) == 0
    assert uruchomione == [config]

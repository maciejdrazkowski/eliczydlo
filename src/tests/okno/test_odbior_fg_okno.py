"""Odbiór FG, kroki 5a, 5b i 8a po stronie okna: flagi strony na Windows, otwarcie pliku i wybór firmy.

Dane są fikcyjne. Rejestr i `okno.toml` leżą w katalogu tymczasowym, a środowisko podaje się jawnie,
więc test nie czyta ani nie zmienia prawdziwego rejestru.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from eliczydlo.okno import ramka
from eliczydlo.okno.wybor import wybierz

FIRMA_A = "1122004005"
FIRMA_B = "1234563218"
FLAGA_BEZ_KONSOLI = 0x08000000


def _ramka_na_platformie(platforma: str, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    # Flagi strony liczy się przy imporcie, więc ramkę ładuje się ponownie jako osobny moduł z udawaną platformą.
    monkeypatch.setattr(sys, "platform", platforma)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", FLAGA_BEZ_KONSOLI, raising=False)
    spec = importlib.util.spec_from_file_location(f"ramka_{platforma}", ramka.__file__)
    assert spec is not None and spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


# Punkt 5a: na Windows strona działa bez okna konsoli.
def test_flagi_strony_na_windows_ukrywaja_konsole(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _ramka_na_platformie("win32", monkeypatch)._FLAGI_STRONY == FLAGA_BEZ_KONSOLI


def test_flagi_strony_na_linuksie_sa_zerowe(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _ramka_na_platformie("linux", monkeypatch)._FLAGI_STRONY == 0


# Punkt 5a: flaga trafia do procesu strony, a nie tylko do stałej w module.
def test_strona_idzie_z_flaga_bez_konsoli_na_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    modul = _ramka_na_platformie("win32", monkeypatch)
    wywolania: list[dict[str, object]] = []

    class _FalszywyProces:
        # Brak wyjścia przerywa uruchomienie po wywołaniu Popen, więc reszta ścieżki się nie wykonuje.
        stdout = None

        def __init__(self, _polecenie: object, **opcje: object) -> None:
            wywolania.append(opcje)

    monkeypatch.setattr(subprocess, "Popen", _FalszywyProces)
    u = modul.UstawieniaOkna(
        tryb="lokalny",
        adres="",
        widok="okno",
        stan=tmp_path,
        program=("program",),
        argumenty=("strona-lokalna",),
    )
    with pytest.raises(ValueError):
        modul.uruchom_strone(u)
    assert wywolania[0]["creationflags"] == FLAGA_BEZ_KONSOLI


# Punkt 5b: po pobraniu na Windows plik otwiera się przez skojarzenie systemowe, nie przez xdg-open.
def test_pobrany_plik_na_windows_otwiera_sie_przez_skojarzenie(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    otwarte: list[str] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", lambda sciezka: otwarte.append(str(sciezka)), raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: pytest.fail("xdg-open nie działa na Windows"))
    ramka.otworz_plik(tmp_path / "faktura.pdf")
    assert otwarte == [str(tmp_path / "faktura.pdf")]


def _srodowisko(tmp_path: Path) -> dict[str, str]:
    return {"APPDATA": str(tmp_path / "appdata")}


def _katalog_danych(tmp_path: Path) -> Path:
    katalog = tmp_path / "appdata" / "eliczydlo"
    katalog.mkdir(parents=True, exist_ok=True)
    return katalog


def _firma(tmp_path: Path, nazwa: str) -> Path:
    katalog = tmp_path / "firmy" / nazwa
    katalog.mkdir(parents=True)
    config = katalog / "config.toml"
    config.write_text(
        '[firma]\nnazwa = "Firma Przykładowa"\n\n[sciezki]\nbaza_danych = "ksiegi.sqlite"\n', encoding="utf-8"
    )
    return config.resolve()


def _rejestr(tmp_path: Path, wpisy: tuple[tuple[str, Path], ...]) -> None:
    bloki = [
        f'[[podmiot]]\nentity_id = "{nip}"\nnazwa = "Firma Przykładowa"\nconfig = {json.dumps(str(config))}\n'
        for nip, config in wpisy
    ]
    (_katalog_danych(tmp_path) / "podmioty.toml").write_text("\n".join(bloki), encoding="utf-8")


# Punkt 8a: bez ostatniej firmy otwiera się pierwsza z rejestru, a nie ekran pierwszego uruchomienia.
def test_bez_ostatniej_firmy_otwiera_pierwsza_z_rejestru(tmp_path: Path) -> None:
    pierwsza = _firma(tmp_path, "a")
    druga = _firma(tmp_path, "b")
    _rejestr(tmp_path, ((FIRMA_A, pierwsza), (FIRMA_B, druga)))
    assert wybierz((), _srodowisko(tmp_path), tmp_path / "stan").config == pierwsza


# Punkt 8a: istniejąca firma bez `okno.toml` ma config, więc nie trafia na propozycję założenia firmy.
def test_istniejaca_firma_bez_okno_toml_ma_config(tmp_path: Path) -> None:
    config = _firma(tmp_path, "a")
    _rejestr(tmp_path, ((FIRMA_A, config),))
    assert not (_katalog_danych(tmp_path) / "okno.toml").exists()
    assert wybierz((), _srodowisko(tmp_path), tmp_path / "stan").config == config

"""Katalog firmy bez prawa zapisu: blokada wykonania daje odmowę ze ścieżką, brak miejsca zostaje błędem.

Uprawnień nie da się odebrać root-owi przez chmod, więc błąd systemu podstawia się w `mkdir` katalogu blokad albo w `open` pliku blokady.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from eliczydlo.operacje import blokada
from eliczydlo.silnik.odmowa import Odmowa


def _mkdir_zwraca_blad(numer: int, monkeypatch: pytest.MonkeyPatch) -> None:
    oryginalny = Path.mkdir

    def mkdir(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == "blokady":
            raise OSError(numer, os.strerror(numer), str(self))
        oryginalny(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir)


@pytest.mark.parametrize("numer", [errno.EROFS, errno.EACCES, errno.EPERM])
def test_katalog_bez_prawa_zapisu_daje_odmowe_ze_sciezka(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, numer: int
) -> None:
    _mkdir_zwraca_blad(numer, monkeypatch)

    with pytest.raises(Odmowa) as blad:
        blokada.zajmij(tmp_path / "eliczydlo.db", "a" * 32)

    assert blad.value.kod == "operacje.tylko_do_odczytu"
    assert "prawa zapisu" in blad.value.komunikat
    assert str(tmp_path) in blad.value.komunikat
    assert "Nic nie zapisano" in blad.value.komunikat


def _open_zwraca_blad(numer: int, monkeypatch: pytest.MonkeyPatch) -> None:
    oryginalny = Path.open

    def open_(self: Path, *args: object, **kwargs: object) -> object:
        if self.parent.name == "blokady":
            raise OSError(numer, os.strerror(numer), str(self))
        return oryginalny(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)


@pytest.mark.parametrize("numer", [errno.EROFS, errno.EACCES, errno.EPERM])
def test_istniejacy_katalog_blokad_bez_prawa_zapisu_do_pliku_daje_odmowe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, numer: int
) -> None:
    # Katalog blokad jest już na dysku, więc `mkdir` przechodzi, a odmowa przychodzi dopiero z otwarcia pliku blokady.
    (tmp_path / "blokady").mkdir()
    _open_zwraca_blad(numer, monkeypatch)

    with pytest.raises(Odmowa) as blad:
        blokada.zajmij(tmp_path / "eliczydlo.db", "a" * 32)

    assert blad.value.kod == "operacje.tylko_do_odczytu"
    assert str(tmp_path) in blad.value.komunikat
    assert "Nic nie zapisano" in blad.value.komunikat


def test_brak_miejsca_zostaje_bledem_systemu_a_nie_odmowa_o_prawach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mkdir_zwraca_blad(errno.ENOSPC, monkeypatch)

    with pytest.raises(OSError) as blad:
        blokada.zajmij(tmp_path / "eliczydlo.db", "a" * 32)

    assert not isinstance(blad.value, Odmowa)
    assert blad.value.errno == errno.ENOSPC


def test_zajecie_bez_bledu_systemu_zwalnia_sie(tmp_path: Path) -> None:
    uchwyt = blokada.zajmij(tmp_path / "eliczydlo.db", "b" * 32)

    assert uchwyt is not None
    blokada.zwolnij(uchwyt)

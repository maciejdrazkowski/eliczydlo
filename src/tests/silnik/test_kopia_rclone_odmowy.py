"""Odmowy adaptera kopii zdalnej: brak pliku do wysłania, trzy odmowy rclone i błąd uruchomienia.

Program podstawia `atrapa_rclone`, tak jak w `test_kopia_rclone.py`. Nic nie leci do sieci.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from atrapa_rclone import cel, rclone, wywolania  # noqa: F401

from eliczydlo.silnik.kopia_rclone import KopiaRclone
from eliczydlo.silnik.porty import BladKopii


def test_brak_pliku_do_wyslania_to_odmowa_przed_rclone(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(cel(), tmp_path, "123/db", limit_s=30, tylko="kopia.db")
    assert blad.value.kod == "kopia.brak_pliku"
    assert "kopia.db" in str(blad.value)
    assert not dziennik.exists()


def test_lista_remotes_z_kodem_bledu_to_odmowa_przed_copy(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, dziennik = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_LISTY", "3")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.lista"
    assert "Wysyłka odmówiona" in str(blad.value)
    # Pusta lista po błędzie wyglądałaby jak brak remote, więc kod wyjścia musi dać odmowę przed copy.
    assert wywolania(dziennik) == [["listremotes", "--long"]]


def test_sciezka_bez_nazwy_remote_to_odmowa_przed_rclone(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(cel(sciezka="gdrive"), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "cel.zly"
    assert not dziennik.exists()


def test_program_bez_prawa_wykonania_to_komunikat_bledu_uruchomienia(tmp_path: Path) -> None:
    # Plik istnieje, ale nie da się go uruchomić: to PermissionError, a nie FileNotFoundError.
    program = tmp_path / "rclone-bez-uprawnien"
    program.write_text("to nie jest program\n", encoding="utf-8")
    program.chmod(0o644)
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.brak"
    assert "Nie można uruchomić programu" in str(blad.value)

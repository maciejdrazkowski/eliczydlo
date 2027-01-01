"""Adapter kopii zdalnej (`silnik/kopia_rclone.py`) na podstawionym programie rclone.

Podstawiony program to mały skrypt w katalogu tymczasowym. Zapisuje każde wywołanie do dziennika
i zwraca kody z zmiennych środowiskowych. Prawdziwy rclone nie jest uruchamiany i nic nie leci do sieci.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from eliczydlo.silnik.kopia_rclone import KopiaRclone
from eliczydlo.silnik.porty import BladKopii, CelKopii

_ZRODLO = """\
import json, os, sys
with open(os.environ["FAKE_RCLONE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "listremotes":
    sys.stdout.write(os.environ.get("FAKE_RCLONE_REMOTES", ""))
    sys.exit(int(os.environ.get("FAKE_RCLONE_KOD_LISTY", "0")))
kod = int(os.environ.get("FAKE_RCLONE_KOD_" + sys.argv[1].upper(), "0"))
if os.environ.get("FAKE_RCLONE_SLEEP") and sys.argv[1] == os.environ.get("FAKE_RCLONE_SLEEP_POLECENIE"):
    import time
    time.sleep(float(os.environ["FAKE_RCLONE_SLEEP"]))
sys.stderr.write("SEKRET-Z-CONFIGU-RCLONE\\n")
sys.exit(kod)
"""

REMOTES = "gdrive-crypt: crypt\nzwykly: drive\n"


@pytest.fixture
def rclone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Zwraca (program, dziennik). Program to skrypt Python z `sys.executable`."""
    skrypt = tmp_path / "fake_rclone.py"
    skrypt.write_text(_ZRODLO, encoding="utf-8")
    wrapper = tmp_path / "rclone"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{skrypt}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    dziennik = tmp_path / "dziennik.txt"
    monkeypatch.setenv("FAKE_RCLONE_LOG", str(dziennik))
    monkeypatch.setenv("FAKE_RCLONE_REMOTES", REMOTES)
    for klucz in list(os.environ):
        if klucz.startswith("FAKE_RCLONE_KOD_") or klucz in ("FAKE_RCLONE_SLEEP", "FAKE_RCLONE_SLEEP_POLECENIE"):
            monkeypatch.delenv(klucz, raising=False)
    return wrapper, dziennik


def _cel(nazwa: str = "gdrive", sciezka: str = "gdrive-crypt:", szyfrowanie: bool = True) -> CelKopii:
    return CelKopii(nazwa=nazwa, sciezka=sciezka, szyfrowanie_wymagane=szyfrowanie)


def _wywolania(dziennik: Path) -> list[list[str]]:
    import json

    return [json.loads(linia) for linia in dziennik.read_text(encoding="utf-8").splitlines()]


def test_kolejnosc_list_copy_cryptcheck(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30, tylko="kopia.db")
    polecenia = [w[0] for w in _wywolania(dziennik)]
    assert polecenia == ["listremotes", "copy", "cryptcheck"]


def test_copy_dostaje_filtr_include_a_sprawdzenie_tez(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30, tylko="kopia.db")
    _listy, kopia, sprawdzenie = _wywolania(dziennik)
    assert kopia[-2:] == ["--include", "kopia.db"]
    assert sprawdzenie[-2:] == ["--include", "kopia.db"]
    assert kopia[2] == "gdrive-crypt:123/db"


def test_nigdy_sync_ani_delete(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert not {w[0] for w in _wywolania(dziennik)} & {"sync", "delete", "purge"}


def test_zwykly_remote_uzywa_check(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(
        _cel(nazwa="zwykly", sciezka="zwykly:", szyfrowanie=False), tmp_path, "123/db", limit_s=30
    )
    assert [w[0] for w in _wywolania(dziennik)][-1] == "check"


def test_cel_z_szyfrowaniem_na_zwyklym_remote_to_odmowa_przed_copy(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(
            _cel(sciezka="zwykly:", szyfrowanie=True), tmp_path, "123/db", limit_s=30
        )
    assert blad.value.kod == "cel.nie_crypt"
    assert [w[0] for w in _wywolania(dziennik)] == ["listremotes"]


def test_brak_remote_w_rclone_to_odmowa_przed_copy(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(sciezka="nieznany:"), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "cel.brak_remote"
    assert [w[0] for w in _wywolania(dziennik)] == ["listremotes"]


def test_blad_copy_nie_uruchamia_sprawdzenia(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, dziennik = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_COPY", "7")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.kopiowanie"
    assert "cryptcheck" not in [w[0] for w in _wywolania(dziennik)]
    # Stderr nie trafia do komunikatu, więc użytkownik dostaje wskazówkę, co sprawdzić.
    assert "Sprawdź wolne miejsce w celu i dostęp do niego." in str(blad.value)
    assert "SEKRET-Z-CONFIGU-RCLONE" not in str(blad.value)


def test_niezgodnosc_po_sprawdzeniu_to_osobny_komunikat(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.niezgodnosc"
    assert "NIE jest zweryfikowana" in str(blad.value)


@pytest.mark.parametrize("kod", ["5", "7"])
def test_kazdy_inny_blad_sprawdzenia_to_nieudane_sprawdzenie_a_nie_niezgodnosc(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kod: str
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", kod)
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.sprawdzenie"
    assert "Nie udało się sprawdzić kopii" in str(blad.value)
    assert "NIE jest zweryfikowana" in str(blad.value)
    assert "Sprawdź wolne miejsce w celu i dostęp do niego." in str(blad.value)


def test_zwykly_remote_niezgodnosc_check_kod_1(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(
            _cel(nazwa="zwykly", sciezka="zwykly:", szyfrowanie=False), tmp_path, "123/db", limit_s=30
        )
    assert blad.value.kod == "rclone.niezgodnosc"


def test_brak_programu_to_osobny_komunikat(tmp_path: Path) -> None:
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(tmp_path / "nie-ma-takiego")).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.brak"


def test_przekroczony_czas_to_osobny_komunikat(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_SLEEP", "5")
    monkeypatch.setenv("FAKE_RCLONE_SLEEP_POLECENIE", "copy")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=1)
    assert blad.value.kod == "rclone.czas"


def test_komunikaty_nie_zawieraja_wyjscia_rclone(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert "SEKRET-Z-CONFIGU-RCLONE" not in str(blad.value)


def test_porty_z_configu_bez_celow_zostaja_zabronione(tmp_path: Path) -> None:
    from eliczydlo.operacje.srodowisko import porty_z_configu

    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1234567890"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        porty_z_configu(config).kopia_zdalna.wyslij_katalog(_cel(), tmp_path, "x", limit_s=1)


def test_porty_z_configu_z_celami_daje_adapter(tmp_path: Path) -> None:
    from eliczydlo.operacje.srodowisko import porty_z_configu

    config = tmp_path / "config.toml"
    config.write_text(
        '[[backup.cele]]\nnazwa = "g"\nsciezka = "gdrive-crypt:"\nszyfrowanie_wymagane = true\naktywny = true\n',
        encoding="utf-8",
    )
    assert isinstance(porty_z_configu(config).kopia_zdalna, KopiaRclone)

"""Przerwana zmiana nazwy grupy bazy: brak praw to brak praw, a zajęta baza to zajęcie tylko na Windows."""

from __future__ import annotations

import errno
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

import eliczydlo.silnik.baza.kopia as kopia_modul
from eliczydlo.silnik.odmowa import Odmowa

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)


def _grupa_na_dysku(katalog: Path) -> Path:
    plik = katalog / "eliczydlo-firma.sqlite"
    plik.write_bytes(b"uszkodzona baza")
    plik.with_name(plik.name + "-journal").write_bytes(b"dziennik")
    return plik


def _druga_zmiana_nazwy_rzuca(monkeypatch: pytest.MonkeyPatch, wyjatek: BaseException) -> None:
    # Pierwsza zmiana nazwy w grupie przechodzi, druga rzuca `wyjatek`, a reszta działa normalnie.
    prawdziwa = os.replace
    wywolania: list[str] = []

    def zmiana(zrodlo: str | os.PathLike[str], cel: str | os.PathLike[str]) -> None:
        wywolania.append(os.fspath(zrodlo))
        if len(wywolania) == 2:
            raise wyjatek
        prawdziwa(zrodlo, cel)

    monkeypatch.setattr(os, "replace", zmiana)


def test_brak_praw_przy_zmianie_nazwy_na_linux_to_nieczytelna(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    plik = _grupa_na_dysku(tmp_path)
    przed = {k: plik.with_name(plik.name + k).read_bytes() for k in ("", "-journal")}
    _druga_zmiana_nazwy_rzuca(monkeypatch, PermissionError(errno.EACCES, "brak praw"))

    with pytest.raises(Odmowa) as blad:
        kopia_modul._przenies_grupe(plik, TERAZ)

    # Brak praw ma własny komunikat, a nie komunikat o zajętej bazie, którego użytkownik by szukał.
    assert blad.value.kod == "baza.nieczytelna"
    assert "Zamknij program" not in blad.value.co_dalej
    assert {k: plik.with_name(plik.name + k).read_bytes() for k in ("", "-journal")} == przed
    assert not list(tmp_path.glob("eliczydlo.ksiegi-uszkodzona-*"))


def test_zajecie_przy_zmianie_nazwy_na_windows_to_zajeta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    plik = _grupa_na_dysku(tmp_path)
    przed = {k: plik.with_name(plik.name + k).read_bytes() for k in ("", "-journal")}
    _druga_zmiana_nazwy_rzuca(monkeypatch, PermissionError(errno.EACCES, "plik jest otwarty"))

    with pytest.raises(Odmowa) as blad:
        kopia_modul._przenies_grupe(plik, TERAZ)

    assert blad.value.kod == "baza.zajeta"
    assert {k: plik.with_name(plik.name + k).read_bytes() for k in ("", "-journal")} == przed


@pytest.mark.parametrize("numer", [errno.ENOSPC, errno.EIO])
def test_inne_bledy_zmiany_nazwy_nie_sa_zajeciem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, numer: int) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    plik = _grupa_na_dysku(tmp_path)
    _druga_zmiana_nazwy_rzuca(monkeypatch, OSError(numer, os.strerror(numer)))

    with pytest.raises(Odmowa) as blad:
        kopia_modul._przenies_grupe(plik, TERAZ)

    assert blad.value.kod != "baza.zajeta"

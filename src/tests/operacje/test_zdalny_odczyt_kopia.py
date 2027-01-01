"""Pobranie kopii z serwera to odczyt: komunikat podaje przyczynę, a tekst o zerwaniu tylko po przekroczeniu czasu.

Każde pobranie ma nowy identyfikator, więc komunikat nie radzi ponowienia z tym samym id. Transport to prawdziwe
`wywolaj` z atrapą procesu ssh, a dane firmy są fikcyjne.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from eliczydlo.operacje import zdalny_klient
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.kopia import UstawieniaKopii, pobierz_kopie


def _ssh(
    monkeypatch: pytest.MonkeyPatch, *, zawiesza: bool = False, kod: int = 0, bledy: bytes = b""
) -> None:
    class _Proces:
        def __init__(self, argv: tuple[str, ...] | list[str], **_: object) -> None:
            self.argv = tuple(argv)
            self.returncode = kod

        def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
            if zawiesza and timeout is not None:
                raise subprocess.TimeoutExpired(self.argv, timeout)
            return b"", bledy

        def kill(self) -> None:
            return None

    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", _Proces)


def _ustawienia(tmp_path: Path) -> UstawieniaKopii:
    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1122004005"\n', encoding="utf-8")
    return UstawieniaKopii(ssh="ssh", host="host", polecenie="eliczydlo zdalnie", katalog=tmp_path / "kopie", config=config)


def test_przekroczenie_czasu_pokazuje_stały_tekst_o_zerwaniu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssh(monkeypatch, zawiesza=True)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(_ustawienia(tmp_path))

    assert blad.value.kod == "strona.kopia_nieudana"
    assert "Serwer nie odpowiedział w ciągu" in blad.value.komunikat
    # Komunikat o niepewnym stanie dotyczy zapisów. Przy kopii nowe pobranie to poprawne ponowienie
    assert "Nie wiadomo" not in blad.value.komunikat
    assert "TYM SAMYM" not in blad.value.komunikat


def test_ssh_konczacy_sie_kodem_255_pokazuje_co_powiedzial_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zły klucz albo nieznany host: serwer nie odpowiedział, a przyczyna jest w wyjściu błędów ssh
    _ssh(monkeypatch, kod=255, bledy=b"Host key verification failed.\n")

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(_ustawienia(tmp_path))

    assert blad.value.kod == "strona.kopia_nieudana"
    assert "Host key verification failed." in blad.value.komunikat
    assert "kodem 255" in blad.value.komunikat
    # Przy błędzie ssh przed odpowiedzią nie ma stałego tekstu o zerwaniu po przekroczeniu czasu
    assert "Serwer nie odpowiedział" not in blad.value.komunikat


def test_brak_odpowiedzi_po_wyslaniu_pokazuje_wyjscie_bledow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssh(monkeypatch, kod=1, bledy=b"Connection reset by peer\n")

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(_ustawienia(tmp_path))

    assert "Connection reset by peer" in blad.value.komunikat
    assert "Serwer nie odpowiedział w ciągu" not in blad.value.komunikat

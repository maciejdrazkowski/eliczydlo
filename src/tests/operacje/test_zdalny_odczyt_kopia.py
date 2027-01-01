"""Pobranie kopii z serwera to odczyt: zerwanie po wysłaniu nie dostaje rady o tym samym identyfikatorze.

Każde pobranie ma nowy identyfikator, więc ponowienie nie zależy od tego, czy serwer wykonał pierwsze.
Transport to prawdziwe `wywolaj` z atrapą procesu ssh, który nie odpowiada.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from eliczydlo.operacje import zdalny_klient
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.kopia import UstawieniaKopii, pobierz_kopie


class _ZawieszonySsh:
    def __init__(self, argv: tuple[str, ...], **_: object) -> None:
        self.argv = argv

    def communicate(self, wejscie: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
        if timeout is not None:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return b"", b""

    def kill(self) -> None:
        return None


def test_zerwanie_po_wysylce_przy_pobieraniu_kopii_nie_radzi_powtorki_z_tym_samym_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1122004005"\n', encoding="utf-8")
    monkeypatch.setattr(zdalny_klient.subprocess, "Popen", _ZawieszonySsh)
    u = UstawieniaKopii(ssh="ssh", host="host", polecenie="eliczydlo zdalnie", katalog=tmp_path / "kopie", config=config)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert "Serwer nie odpowiedział, połączenie zerwano." in blad.value.komunikat
    # Komunikat o niepewnym stanie dotyczy zapisów. Przy kopii nowe pobranie to poprawne ponowienie
    assert "Nie wiadomo" not in blad.value.komunikat
    assert "TYM SAMYM" not in blad.value.komunikat

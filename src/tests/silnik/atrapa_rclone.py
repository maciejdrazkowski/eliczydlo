"""Podstawiony program rclone dla testów adaptera `silnik/kopia_rclone.py`.

Podstawiony program to mały skrypt w katalogu tymczasowym. Zapisuje każde wywołanie do dziennika
i zwraca kody z zmiennych środowiskowych. Prawdziwy rclone nie jest uruchamiany i nic nie leci do sieci.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from eliczydlo.silnik.porty import CelKopii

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


def cel(nazwa: str = "gdrive", sciezka: str = "gdrive-crypt:", szyfrowanie: bool = True) -> CelKopii:
    return CelKopii(nazwa=nazwa, sciezka=sciezka, szyfrowanie_wymagane=szyfrowanie)


def wywolania(dziennik: Path) -> list[list[str]]:
    return [json.loads(linia) for linia in dziennik.read_text(encoding="utf-8").splitlines()]

"""Test kryterium akceptacji `python -m eliczydlo --version` działa."""

from __future__ import annotations

import subprocess
import sys

from eliczydlo import __version__


def test_wersja_przez_main():
    from eliczydlo.__main__ import main

    assert main(["--version"]) == 0


def test_wersja_jako_subprocess():
    wynik = subprocess.run(
        [sys.executable, "-m", "eliczydlo", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert __version__ in wynik.stdout

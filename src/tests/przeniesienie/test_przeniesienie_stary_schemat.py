"""Plik `stary_schemat.tsv` jest zgodny ze świeżą bazą starego programu."""

import subprocess
import sys
from pathlib import Path

from eliczydlo.przeniesienie.zrodlo import STARY_SCHEMAT

SRC = Path(__file__).resolve().parents[2]

# Skrypt ładuje stary program, a testy nowego zakresu nie mogą go mieć w swoim procesie.
KOD_PROCESU = """
import runpy
import sys

skrypt = runpy.run_path(sys.argv[1])
sys.stdout.buffer.write(skrypt["tekst_wzorca"](skrypt["swiezy_schemat"]()).encode("utf-8"))
"""


def test_stary_schemat_tsv_jest_aktualny() -> None:
    wynik = subprocess.run(
        [sys.executable, "-c", KOD_PROCESU, str(SRC / "scripts" / "stary_schemat.py")],
        cwd=SRC,
        capture_output=True,
        check=False,
        timeout=300,
    )

    assert wynik.returncode == 0, wynik.stderr.decode("utf-8", errors="replace")
    assert STARY_SCHEMAT.read_text(encoding="utf-8") == wynik.stdout.decode("utf-8")

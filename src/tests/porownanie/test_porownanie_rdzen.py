"""Firma F02 z modułem rdzen: stary program zapisuje wpłatę, nowy silnik buduje ją z kopii i sumuje.

Stara baza powstaje tak samo jak przy prawdziwym porównaniu: `python -m porownanie zasiew` zakłada config,
bazę z profilem podatkowym i kartoteki. Stary program działa w osobnym procesie, tak jak
`python -m porownanie stary`. Proces testu zostaje przy nowym silniku i odczycie plików odpowiedzi,
więc nie ładuje pakietu starego programu.
"""

import json
import subprocess
import sys
from pathlib import Path

from porownanie import strona_nowa, strony

SRC = Path(strony.__file__).resolve().parents[1]


def _proces(argumenty: list[str]) -> None:
    wynik = subprocess.run(argumenty, cwd=SRC, capture_output=True, text=True, check=False, timeout=120)
    assert wynik.returncode == 0, wynik.stderr


def _zasiew(katalog: Path) -> None:
    _proces(
        [
            sys.executable,
            "-m",
            "porownanie",
            "zasiew",
            "--firma",
            "F02",
            "--katalog",
            str(katalog),
            "--drzewo",
            str(SRC),
        ]
    )


def _stary(katalog: Path) -> None:
    _proces(
        [
            sys.executable,
            "-m",
            "porownanie",
            "stary",
            "--firma",
            "F02",
            "--katalog",
            str(katalog),
            "--drzewo",
            str(SRC),
        ]
    )


def _odpowiedz(plik: Path) -> list[dict[str, object]]:
    return json.loads(plik.read_text(encoding="utf-8"))


def test_stary_program_sumuje_wplate_f02(tmp_path: Path) -> None:
    _zasiew(tmp_path)

    _stary(tmp_path)

    assert _odpowiedz(tmp_path / strony.PLIK_ODPOWIEDZI_STAREGO) == [
        {
            "przypadek": "firma:F02/rdzen/001",
            "pola": ["suma"],
            "obserwacje": [{"pole": "suma", "rodzaj": "KWOTA", "wartosc": "100.00"}],
        }
    ]


def test_nowy_silnik_sumuje_wplate_f02_z_kopii(tmp_path: Path) -> None:
    _zasiew(tmp_path)
    _stary(tmp_path)

    strona_nowa.nowy("F02", tmp_path)

    assert _odpowiedz(tmp_path / strony.PLIK_ODPOWIEDZI_NOWEGO) == [
        {
            "przypadek": "firma:F02/rdzen/001",
            "pola": ["suma"],
            "obserwacje": [{"pole": "suma", "rodzaj": "KWOTA", "wartosc": "100.00"}],
        }
    ]

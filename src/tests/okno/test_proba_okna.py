"""Krok 1 w automacie: prawdziwe okno pokazuje stronę próbną i kończy oba procesy.

Test wymaga ekranu i pywebview, więc biegnie tylko z `okno.yml` (zmienna
`ELICZYDLO_OKNO_AUTOMAT=1`). Okno zamyka się samo, gdy strona próbna skończy pracę,
i wtedy ramka wychodzi z kodem 0. Zamknięcie okna przez użytkownika tu nie jest
sprawdzane: to ręczne przyjęcie.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from strona_probna import PLIKI

RAMKA = Path(__file__).resolve().parents[2] / "eliczydlo" / "okno" / "ramka.py"
PROBA = Path(__file__).resolve().parent / "strona_probna.py"


@pytest.mark.skipif(
    os.environ.get("ELICZYDLO_OKNO_AUTOMAT") != "1",
    reason="okno wymaga ekranu i pywebview; biegnie w okno.yml",
)
def test_okno_pokazuje_strone_probna_i_konczy_oba_procesy(tmp_path: Path) -> None:
    wyniki = tmp_path / "wyniki.json"
    wynik = subprocess.run(
        [sys.executable, str(RAMKA), "--", sys.executable, str(PROBA), "--", "strona-lokalna", "--wyniki", str(wyniki)],
        timeout=240,
        check=False,
    )
    assert wynik.returncode == 0
    dane = json.loads(wyniki.read_text(encoding="utf-8"))

    assert dane["wczytano"] is True
    assert dane["inline_uruchomiony"] is False
    assert dane["podmieniono"] is True
    assert dane["ciasteczko_wrocilo"] is True
    assert dane["zaznaczono"] is True
    assert dane["wgrano_bajtow"] == 3
    assert dane["strona_zostaje"] is True
    assert set(dane["pobrano"]) == set(PLIKI)
    if sys.platform == "win32":
        assert "Edg/" in dane["agent"]

    pobrane = Path.home() / "Downloads"
    for ext, bajty in PLIKI.items():
        assert (pobrane / f"probka.{ext}").read_bytes() == bajty

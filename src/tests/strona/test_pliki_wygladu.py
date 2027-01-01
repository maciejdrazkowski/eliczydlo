"""Ikony i czcionki wyglądu: 14 ikon w arkuszu, kopie czcionek bajt w bajt, stare pliki bez zmian."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import eliczydlo.strona as strona

STRONA = Path(strona.__file__).parent / "statyczne"
STARE_CZCIONKI = Path(__file__).resolve().parents[2] / "eliczydlo" / "faktury" / "czcionki"
IKONY = {
    "menu",
    "zamknij",
    "w-lewo",
    "w-prawo",
    "w-dol",
    "szukaj",
    "plus",
    "usun",
    "kopiuj",
    "uwaga",
    "blad",
    "ok",
    "plik",
    "kalendarz",
}
SHA256 = {
    "IBMPlexSans-Italic.ttf": "a9c6ef9942c49e49d11e11a6dacc0b3a087978757e9b22a06b8ac22a6400fb15",
    "IBMPlexSans-Light.ttf": "2218b5f3f1fc9d3a793343f45c3be5ee7eae9584a7a52391bb8cf2d37622b3e0",
    "IBMPlexSans-Regular.ttf": "975dcda37d80f038dcd143c22e33ca2d97a0cc5a929aace1c749153b0fe1afa5",
    "IBMPlexSans-SemiBold.ttf": "a20caf8286023a6a7a85e40b1d2a4ae9fc3e3b1f9eda8f4c542dd4986af67bb1",
    "LICENSE-IBMPlexSans.txt": "7e6b2818edbd8f6a01ae80641cc8f16a51080d08fb4e532be3a0b6f74adb07da",
}


def _sha256(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


def test_arkusz_ma_czternascie_ikon() -> None:
    nazwy = re.findall(r'<symbol id="([^"]+)"', (STRONA / "ikony.svg").read_text(encoding="utf-8"))
    assert len(nazwy) == 14
    assert set(nazwy) == IKONY


def test_stare_czcionki_maja_te_same_pliki() -> None:
    pliki = {plik.name: _sha256(plik) for plik in STARE_CZCIONKI.iterdir() if plik.is_file()}
    assert pliki == SHA256


def test_kopie_czcionek_maja_bajty_starych_plikow() -> None:
    kopie = {plik.name: _sha256(plik) for plik in (STRONA / "czcionki").iterdir()}
    assert kopie == {
        "IBMPlexSans-Regular.ttf": SHA256["IBMPlexSans-Regular.ttf"],
        "IBMPlexSans-SemiBold.ttf": SHA256["IBMPlexSans-SemiBold.ttf"],
        "LICENSE-IBMPlexSans.txt": SHA256["LICENSE-IBMPlexSans.txt"],
    }

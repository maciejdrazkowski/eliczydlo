"""Kontrast par z tabeli w rozdziale Kontrast (FH) w obu motywach i próba kontrolna.

Wartości z tabeli są przepisane z opisu. Współczynnik liczy ta sama formuła WCAG z kolorów w zmienne.css.
Para w tabeli ma wartość tylko wtedy, gdy opis ją podaje, a „liczy test” to None.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import eliczydlo.strona as strona

ZMIENNE = Path(strona.__file__).parent / "statyczne" / "zmienne.css"
MARKER_CIEMNY = "@media (prefers-color-scheme: dark)"
_ZMIENNA = re.compile(r"--([a-z0-9-]+):\s*(#[0-9A-Fa-f]{6});")
BIALY = "#FFFFFF"

PARY = [
    pytest.param("tekst", "tlo", 4.5, 16.6, 14.8, id="tekst-na-tlo"),
    pytest.param("tekst-2", "tlo-2", 4.5, 6.2, 7.6, id="tekst-2-na-tlo-2"),
    pytest.param("tekst-2", "akcent-tlo", 4.5, 5.7, 6.1, id="tekst-2-na-akcent-tlo"),
    pytest.param("akcent", "tlo", 4.5, 7.8, 8.2, id="akcent-na-tlo"),
    pytest.param("akcent", "akcent-tlo", 4.5, 6.5, 6.1, id="akcent-na-akcent-tlo"),
    pytest.param(BIALY, "akcent-pelny", 4.5, 7.8, 5.8, id="bialy-na-akcent-pelny"),
    pytest.param("uwaga", "uwaga-tlo", 4.5, 6.2, 7.9, id="uwaga-na-uwaga-tlo"),
    pytest.param("uwaga", "akcent-tlo", 4.5, 5.7, None, id="uwaga-na-akcent-tlo"),
    pytest.param("blad", "blad-tlo", 4.5, 5.7, 7.2, id="blad-na-blad-tlo"),
    pytest.param("blad", "akcent-tlo", 4.5, 5.5, None, id="blad-na-akcent-tlo"),
    pytest.param("linia-pola", "tlo", 3.0, 3.9, 4.9, id="linia-pola-na-tlo"),
    pytest.param("linia-pola", "akcent-tlo", 3.0, 3.2, None, id="linia-pola-na-akcent-tlo"),
]


def _motywy() -> tuple[dict[str, str], dict[str, str]]:
    tekst = ZMIENNE.read_text(encoding="utf-8")
    jasny, _, ciemny = tekst.partition(MARKER_CIEMNY)
    return (
        {nazwa: hex_ for nazwa, hex_ in _ZMIENNA.findall(jasny)},
        {nazwa: hex_ for nazwa, hex_ in _ZMIENNA.findall(ciemny)},
    )


def _kolor(nazwa: str, motyw: dict[str, str]) -> str:
    return nazwa if nazwa.startswith("#") else motyw[nazwa]


def _jasnosc(hex_: str) -> float:
    kanaly = [int(hex_[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [k / 12.92 if k <= 0.03928 else ((k + 0.055) / 1.055) ** 2.4 for k in kanaly]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _kontrast(a: str, b: str) -> float:
    jasna, ciemna = sorted((_jasnosc(a), _jasnosc(b)), reverse=True)
    return (jasna + 0.05) / (ciemna + 0.05)


@pytest.mark.parametrize(("fg", "tlo", "prog", "tabela_jasny", "tabela_ciemny"), PARY)
def test_para_ma_prog_w_jasnym_motywie(
    fg: str, tlo: str, prog: float, tabela_jasny: float, tabela_ciemny: float | None
) -> None:
    jasny, _ = _motywy()
    wynik = _kontrast(_kolor(fg, jasny), _kolor(tlo, jasny))
    assert wynik >= prog
    assert round(wynik, 1) == tabela_jasny


@pytest.mark.parametrize(("fg", "tlo", "prog", "tabela_jasny", "tabela_ciemny"), PARY)
def test_para_ma_prog_w_ciemnym_motywie(
    fg: str, tlo: str, prog: float, tabela_jasny: float, tabela_ciemny: float | None
) -> None:
    _, ciemny = _motywy()
    wynik = _kontrast(_kolor(fg, ciemny), _kolor(tlo, ciemny))
    assert wynik >= prog
    if tabela_ciemny is not None:
        assert round(wynik, 1) == tabela_ciemny


def test_proba_kontrolna_bursztyn_na_zoltym_jest_ponizej_progu() -> None:
    assert _kontrast("#D97706", "#FFF3DC") < 4.5

"""Kontrast par w obu motywach `zmienne.css` i próba kontrolna.

Tekst ma co najmniej 4,5, ramka pola i fokus co najmniej 3,0. Wartości w tabeli liczy ta sama formuła WCAG
z palety w zmienne.css, więc zmiana koloru wymaga przepisania wiersza.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import eliczydlo.strona as strona

ZMIENNE = Path(strona.__file__).parent / "statyczne" / "zmienne.css"
SELEKTOR_SYSTEMOWY = ':root:not([data-motyw="jasny"])'
SELEKTOR_CIEMNY = ':root[data-motyw="ciemny"]'

_KOMENTARZ = re.compile(r"/\*.*?\*/", re.S)
_BLOK = re.compile(r"([^{}]+)\{([^{}]*)\}")
_DEKLARACJA = re.compile(r"(--[a-z][a-z0-9-]*|color-scheme)\s*:\s*([^;]+);")

# Tekst na papierze i żółtym ma stały kolor w obu motywach, więc jego pary są sprawdzane osobno.
PARY = [
    pytest.param("tekst", "tlo", 4.5, 13.0, 15.8, id="tekst-na-tlo"),
    pytest.param("tekst", "karta", 4.5, 16.1, 12.7, id="tekst-na-karta"),
    pytest.param("tekst", "tlo-2", 4.5, 14.9, 11.0, id="tekst-na-tlo-2"),
    pytest.param("tekst-2", "tlo-2", 4.5, 7.3, 6.2, id="tekst-2-na-tlo-2"),
    pytest.param("tekst-2", "akcent-tlo", 4.5, 6.1, 4.9, id="tekst-2-na-akcent-tlo"),
    pytest.param("tekst-2", "karta", 4.5, 7.9, 7.2, id="tekst-2-na-karta"),
    pytest.param("akcent", "tlo", 4.5, 6.2, 11.1, id="akcent-na-tlo"),
    pytest.param("akcent", "karta", 4.5, 7.6, 8.9, id="akcent-na-karta"),
    pytest.param("akcent", "akcent-tlo", 4.5, 5.9, 6.1, id="akcent-na-akcent-tlo"),
    pytest.param("na-akcencie", "akcent-pelny", 4.5, 7.9, 11.0, id="na-akcencie-na-akcent-pelny"),
    pytest.param("uwaga", "uwaga-tlo", 4.5, 14.9, 10.9, id="uwaga-na-uwaga-tlo"),
    pytest.param("uwaga", "akcent-tlo", 4.5, 12.5, 8.6, id="uwaga-na-akcent-tlo"),
    pytest.param("blad", "blad-tlo", 4.5, 6.0, 7.5, id="blad-na-blad-tlo"),
    pytest.param("blad", "akcent-tlo", 4.5, 5.3, 5.3, id="blad-na-akcent-tlo"),
    pytest.param("papier-n", "papier", 4.5, 16.6, 13.5, id="papier-n-na-papier"),
    pytest.param("zolty-n", "zolty", 4.5, 12.6, 10.8, id="zolty-n-na-zolty"),
    pytest.param("zolty-n", "zolty", 3.0, 12.6, 10.8, id="fokus-pole-brak-na-zolty"),
    pytest.param("zolty-n", "zolty", 4.5, 12.6, 10.8, id="podpowiedz-pole-brak-na-zolty"),
    pytest.param("glowa-n", "glowa", 4.5, 11.0, 13.6, id="glowa-n-na-glowa"),
    pytest.param("linia-pola", "tlo", 3.0, 3.5, 5.9, id="linia-pola-na-tlo"),
    pytest.param("linia-pola", "karta", 3.0, 4.3, 4.8, id="linia-pola-na-karta"),
    pytest.param("linia-pola", "pole-tlo", 3.0, 4.5, 5.6, id="linia-pola-na-pole-tlo"),
    pytest.param("linia-pola", "akcent-tlo", 3.0, 3.4, 3.2, id="linia-pola-na-akcent-tlo"),
    pytest.param("zolty", "glowa", 3.0, 9.5, 10.0, id="zolty-na-glowa"),
]


def _bloki(tekst: str) -> list[tuple[str, dict[str, str]]]:
    bez_komentarzy = _KOMENTARZ.sub("", tekst)
    wynik: list[tuple[str, dict[str, str]]] = []
    for selektor, cialo in _BLOK.findall(bez_komentarzy):
        deklaracje = {}
        for nazwa, wartosc in _DEKLARACJA.findall(cialo):
            deklaracje[nazwa[2:] if nazwa.startswith("--") else nazwa] = wartosc.strip()
        wynik.append((selektor.strip(), deklaracje))
    return wynik


def _blok_o(bloki: list[tuple[str, dict[str, str]]], selektor: str) -> dict[str, str]:
    # Pierwszy blok `:root` to podstawa. Późniejszy `:root` w zapytaniu o szerokość ma tylko rozmiary.
    for nazwa, deklaracje in bloki:
        if nazwa == selektor:
            return deklaracje
    raise AssertionError(f"brak bloku {selektor}")


def _motywy() -> tuple[dict[str, str], dict[str, str]]:
    bloki = _bloki(ZMIENNE.read_text(encoding="utf-8"))
    jasny = _blok_o(bloki, ":root")
    return jasny, {**jasny, **_blok_o(bloki, SELEKTOR_CIEMNY)}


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
    fg: str, tlo: str, prog: float, tabela_jasny: float, tabela_ciemny: float
) -> None:
    jasny, _ = _motywy()
    wynik = _kontrast(_kolor(fg, jasny), _kolor(tlo, jasny))
    assert wynik >= prog
    assert round(wynik, 1) == tabela_jasny


@pytest.mark.parametrize(("fg", "tlo", "prog", "tabela_jasny", "tabela_ciemny"), PARY)
def test_para_ma_prog_w_ciemnym_motywie(
    fg: str, tlo: str, prog: float, tabela_jasny: float, tabela_ciemny: float
) -> None:
    _, ciemny = _motywy()
    wynik = _kontrast(_kolor(fg, ciemny), _kolor(tlo, ciemny))
    assert wynik >= prog
    assert round(wynik, 1) == tabela_ciemny


def test_oba_ciemne_bloki_sa_identyczne() -> None:
    bloki = _bloki(ZMIENNE.read_text(encoding="utf-8"))
    systemowy = _blok_o(bloki, SELEKTOR_SYSTEMOWY)
    ciemny = _blok_o(bloki, SELEKTOR_CIEMNY)
    assert systemowy == ciemny
    assert systemowy["color-scheme"] == "dark"


def test_jasny_blok_ma_color_scheme_light() -> None:
    bloki = _bloki(ZMIENNE.read_text(encoding="utf-8"))
    assert _blok_o(bloki, ":root")["color-scheme"] == "light"


def test_ciemny_blok_systemowy_jest_w_zapytaniu_i_pomija_jasny() -> None:
    tekst = ZMIENNE.read_text(encoding="utf-8")
    assert re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-motyw=\"jasny\"\]\) \{", tekst)


def test_proba_kontrolna_bursztyn_na_zoltym_jest_ponizej_progu() -> None:
    assert _kontrast("#D97706", "#FFF3DC") < 4.5

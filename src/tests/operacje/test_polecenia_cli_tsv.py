"""Plik `tests/dane/polecenia_cli.tsv`: jeden wiersz na polecenie starego parsera.

Plik powstał z listy poleceń starego parsera. Test pilnuje jego kształtu, a nie zawartości, bo
`nowe` i `powod` wypełniają moduły w swoich krokach. Każda reguła ma próbę kontrolną.
"""

from __future__ import annotations

from pathlib import Path

import pytest

TSV = Path(__file__).resolve().parents[1] / "dane" / "polecenia_cli.tsv"
NAGLOWEK = "stare\tnowe\tpowod\tmodul"


def _naruszenia_tsv(tekst: str) -> list[str]:
    """Reguły pliku: nagłówek `stare, nowe, powod, modul`, cztery kolumny w każdym wierszu, `stare` z prefiksem i unikalne."""
    naruszenia: list[str] = []
    wiersze = tekst.splitlines()
    if not wiersze or wiersze[0] != NAGLOWEK:
        naruszenia.append("zły nagłówek, oczekiwano stare, nowe, powod, modul")
    dane = wiersze[1:]
    kolumny = [wiersz.split("\t") for wiersz in dane]
    if any(len(kolumna) != 4 for kolumna in kolumny):
        naruszenia.append("wiersz nie ma czterech kolumn")
    stare = [kolumna[0] for kolumna in kolumny if len(kolumna) == 4]
    if any(not wartosc.startswith("polecenie:") or wartosc == "polecenie:" for wartosc in stare):
        naruszenia.append("stare bez prefiksu polecenie: albo puste")
    powtorki = sorted({wartosc for wartosc in stare if stare.count(wartosc) > 1})
    if powtorki:
        naruszenia.append(f"zdublowane stare: {', '.join(powtorki)}")
    return naruszenia


def test_plik_polecen_ma_poprawny_ksztalt() -> None:
    assert _naruszenia_tsv(TSV.read_text(encoding="utf-8")) == []


def test_plik_polecen_ma_wiersze_ze_starego_parsera() -> None:
    wiersze = TSV.read_text(encoding="utf-8").splitlines()[1:]
    stare = [wiersz.split("\t")[0] for wiersz in wiersze]
    assert len(stare) == 622
    assert "polecenie:ksef pull" in stare
    assert "polecenie:mcp" in stare


@pytest.mark.parametrize(
    ("tekst", "naruszenie"),
    [
        pytest.param("stare\tnowe\n", "zły nagłówek", id="naglowek-bez-powodu"),
        pytest.param("stare\tnowe\tpowod\tmodul\npolecenie:mcp\t\t\n", "nie ma czterech kolumn", id="trzy-kolumny"),
        pytest.param("stare\tnowe\tpowod\tmodul\nmcp\t\t\t\n", "bez prefiksu", id="bez-prefiksu"),
        pytest.param("stare\tnowe\tpowod\tmodul\npolecenie:\t\t\t\n", "bez prefiksu", id="puste-stare"),
        pytest.param(
            "stare\tnowe\tpowod\tmodul\npolecenie:mcp\t\t\tpit\npolecenie:mcp\t\t\tpit\n",
            "zdublowane stare: polecenie:mcp",
            id="zdublowane",
        ),
    ],
)
def test_kontrola_zly_plik_daje_naruszenie(tekst: str, naruszenie: str) -> None:
    assert any(naruszenie in opis for opis in _naruszenia_tsv(tekst))

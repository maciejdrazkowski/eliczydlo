"""Reguły o operacjach w `AGENTS.md` i ich dokument w `docs/reguly/operacje.md`.

Każda reguła ma próbę kontrolną, która robi naruszenie na prawdziwym tekście `AGENTS.md`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
AGENTS = REPO / "AGENTS.md"
DOKUMENT = REPO / "docs" / "reguly" / "operacje.md"
MAX_LINII_AGENTS = 200
ZDANIE_REGULY_4 = "W nowym programie wspólną drogą jest `operacje/wykonanie.py`."
WIERSZ_TABELI = "| deklaracje operacji, polecenia, spis kluczy | `docs/reguly/operacje.md` |"


def _naruszenia_agents(tekst: str) -> list[str]:
    naruszenia: list[str] = []
    wiersze = tekst.splitlines()
    if len(wiersze) > MAX_LINII_AGENTS:
        naruszenia.append(f"AGENTS.md ma {len(wiersze)} linii, najwyżej {MAX_LINII_AGENTS}")
    reguly_4 = [wiersz for wiersz in wiersze if wiersz.startswith("4. **Okno i strona nie liczą niczego same.**")]
    if len(reguly_4) != 1 or ZDANIE_REGULY_4 not in reguly_4[0]:
        naruszenia.append("reguła twarda 4 nie ma zdania o operacje/wykonanie.py")
    if WIERSZ_TABELI not in wiersze:
        naruszenia.append("tabela Zmieniasz nie ma wiersza o operacjach")
    return naruszenia


def test_agents_ma_najwyzej_200_linii() -> None:
    assert len(AGENTS.read_text(encoding="utf-8").splitlines()) <= MAX_LINII_AGENTS


def test_agents_spelnia_reguly_o_operacjach() -> None:
    assert _naruszenia_agents(AGENTS.read_text(encoding="utf-8")) == []


def test_dokument_operacji_istnieje() -> None:
    assert DOKUMENT.is_file()
    assert DOKUMENT.read_text(encoding="utf-8").startswith("# Operacje\n")


def test_kontrola_agents_z_201_linia_daje_naruszenie() -> None:
    tekst = AGENTS.read_text(encoding="utf-8")
    dluzszy = tekst + "".join(f"linia {numer}\n" for numer in range(MAX_LINII_AGENTS + 1 - len(tekst.splitlines())))
    assert len(dluzszy.splitlines()) == MAX_LINII_AGENTS + 1
    assert any("linii" in opis for opis in _naruszenia_agents(dluzszy))


@pytest.mark.parametrize(
    ("usuwany", "naruszenie"),
    [
        pytest.param(" " + ZDANIE_REGULY_4, "zdania o operacje/wykonanie.py", id="bez-zdania-w-regule-4"),
        pytest.param(WIERSZ_TABELI + "\n", "wiersza o operacjach", id="bez-wiersza-w-tabeli"),
    ],
)
def test_kontrola_usuniete_zdanie_albo_wiersz_daje_naruszenie(usuwany: str, naruszenie: str) -> None:
    tekst = AGENTS.read_text(encoding="utf-8")
    assert usuwany in tekst, "kontrola musi zmieniać prawdziwy tekst"
    zepsuty = tekst.replace(usuwany, "", 1)
    assert any(naruszenie in opis for opis in _naruszenia_agents(zepsuty))

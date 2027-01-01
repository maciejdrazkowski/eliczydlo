"""Nazwa tabeli w `blokada_cofniecia` sprawdzana przy wczytaniu opisu. Dane są fikcyjne."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.przeniesienie.opis import wczytaj


def _wczytaj(tmp_path: Path, tabela: str) -> None:
    plik = tmp_path / "probny.toml"
    plik.write_text(
        f'[[blokada_cofniecia]]\ntabela = "{tabela}"\nwarunek = "zatwierdzono IS NOT NULL"\nopis = "probna"\n',
        encoding="utf-8",
    )
    wczytaj(plik)


def test_poprawna_nazwa_tabeli_blokady_przechodzi(tmp_path: Path) -> None:
    plik = tmp_path / "probny.toml"
    plik.write_text(
        '[[blokada_cofniecia]]\ntabela = "faktura_sprzedazy"\nwarunek = "zatwierdzono IS NOT NULL"\nopis = "probna"\n',
        encoding="utf-8",
    )

    opis = wczytaj(plik)

    assert opis.blokady_cofniecia[0].tabela == "faktura_sprzedazy"


@pytest.mark.parametrize(
    "tabela",
    ["faktura; DROP TABLE konto", "Faktura", "1tabela", "faktura sprzedazy", "faktura-sprzedazy", ""],
)
def test_zla_nazwa_tabeli_blokady_jest_bledem_opisu(tmp_path: Path, tabela: str) -> None:
    with pytest.raises(ValueError, match="nieprawidłowa nazwa tabeli blokady"):
        _wczytaj(tmp_path, tabela)


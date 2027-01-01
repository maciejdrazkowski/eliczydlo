"""Wskazanie bazy w configu: sekcja, która nie jest tabelą, dostaje ten sam komunikat co brak wpisu."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.stan_firmy import sciezka_starej


@pytest.mark.parametrize(
    "tresc",
    [
        "",
        '[sciezki]\nbaza_danych = ""\n',
        'sciezki = "x"\n',
        'sciezki = ["x"]\n',
        "sciezki = 7\n",
    ],
)
def test_brak_wpisu_albo_sekcja_nie_tabela_daje_valueerror(tmp_path: Path, tresc: str) -> None:
    config = tmp_path / "config.toml"
    config.write_text(tresc, encoding="utf-8")

    with pytest.raises(ValueError, match=r"brak \[sciezki\] baza_danych z niepustą ścieżką"):
        sciezka_starej(config)


def test_wpis_w_tabeli_daje_sciezke_wzgledna_do_configu(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n', encoding="utf-8")

    assert sciezka_starej(config) == tmp_path / "dane" / "eliczydlo.db"

"""Sekcja `nieodtworzone` w opisie tabeli: powód przy każdej kolumnie i błąd przy literówce albo pustym powodzie."""

from pathlib import Path

import pytest

from eliczydlo.przeniesienie.opis import wczytaj

OPIS = """
[[tabela]]
stara = "kontrahent"
nowe = ["kontrahent_nowy"]
klucz = ["id"]
odtworzenie = "SELECT id FROM kontrahent_nowy"
[tabela.kolumny]
id = "CALKOWITA"
kwota = "KWOTA"
{sekcja}
"""


def _wczytaj(tmp_path: Path, sekcja: str) -> tuple[dict[str, str], ...]:
    plik = tmp_path / "kontrahent.toml"
    plik.write_text(OPIS.replace("{sekcja}", sekcja), encoding="utf-8")
    return tuple(dict(t.nieodtworzone) for t in wczytaj(plik).tabele)


def test_powod_zostaje_w_opisie(tmp_path: Path) -> None:
    (powody,) = _wczytaj(tmp_path, '[tabela.nieodtworzone]\nkwota = "kwota nie ma miejsca w nowej tabeli"\n')

    assert powody == {"kwota": "kwota nie ma miejsca w nowej tabeli"}


def test_brak_sekcji_to_brak_powodow(tmp_path: Path) -> None:
    assert _wczytaj(tmp_path, "") == ({},)


def test_literowka_w_nazwie_kolumny_daje_blad(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kwoota"):
        _wczytaj(tmp_path, '[tabela.nieodtworzone]\nkwoota = "kwota nie ma miejsca"\n')


@pytest.mark.parametrize("powod", ['""', '"   "'])
def test_pusty_powod_daje_blad(tmp_path: Path, powod: str) -> None:
    with pytest.raises(ValueError, match="nie ma powodu"):
        _wczytaj(tmp_path, f"[tabela.nieodtworzone]\nkwota = {powod}\n")

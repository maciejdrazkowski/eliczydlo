"""Zapis `widok` do okno.toml w ramce: nagłówek z komentarzem, wcięcie i sekcje obok.

Dane są fikcyjne, pliki leżą w katalogu tymczasowym. Ramka nie może importować pakietu, więc test
używa tylko jej funkcji.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from eliczydlo.okno import ramka


def _czytaj(plik: Path) -> dict[str, object]:
    return tomllib.loads(plik.read_text(encoding="utf-8"))


def test_naglowek_okno_z_komentarzem_nie_dubluje_sekcji(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]  # ustawienia\ntryb = "lokalny"\n', encoding="utf-8")
    ramka.zapisz_widok(plik, "przegladarka")
    # Drugi `[okno]` psuje TOML, bo tabeli nie wolno zadeklarować dwa razy.
    assert _czytaj(plik) == {"okno": {"tryb": "lokalny", "widok": "przegladarka"}}


def test_wciety_naglowek_okno_nie_dubluje_sekcji(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('  [okno]\ntryb = "serwer"\n', encoding="utf-8")
    ramka.zapisz_widok(plik, "okno")
    assert _czytaj(plik) == {"okno": {"tryb": "serwer", "widok": "okno"}}


def test_widok_w_innej_sekcji_nie_jest_ruszany(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno.kopia]\nwidok = "zostaje"\n[okno]\ntryb = "lokalny"\n', encoding="utf-8")
    ramka.zapisz_widok(plik, "przegladarka")
    dane = _czytaj(plik)
    assert dane["okno"] == {"kopia": {"widok": "zostaje"}, "tryb": "lokalny", "widok": "przegladarka"}


def test_zmiana_widoku_w_sekcji_okno_zostawia_komentarze(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('# Ustawienia tego komputera.\n[okno]\ntryb = "lokalny"\nwidok = "okno"  # stare\n', encoding="utf-8")
    ramka.zapisz_widok(plik, "przegladarka")
    tekst = plik.read_text(encoding="utf-8")
    assert tekst.startswith("# Ustawienia tego komputera.\n")
    assert _czytaj(plik) == {"okno": {"tryb": "lokalny", "widok": "przegladarka"}}


def test_zapis_nie_zostawia_pliku_tymczasowego(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    ramka.zapisz_widok(plik, "okno")
    assert not plik.with_name("okno.toml.tmp").exists()


def test_blad_os_replace_zostawia_stary_okno_toml_bajt_w_bajt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plik = tmp_path / "okno.toml"
    pierwotny = (
        '# Ustawienia tego komputera.\n[okno]\ntryb = "serwer"  # adres z ręki\nwidok = "okno"\n'
        '[okno.kopia]\nkatalog = "Kopie"\n'
    ).encode("utf-8")
    plik.write_bytes(pierwotny)

    def zepsuty_replace(_zrodlo: object, _cel: object) -> None:
        raise OSError("dysk pełny")

    monkeypatch.setattr(ramka.os, "replace", zepsuty_replace)
    # Zapis ma przejść przez os.replace. Gdyby go nie było, wyjątek by nie wystąpił i test padnie.
    with pytest.raises(OSError, match="dysk pełny"):
        ramka.zapisz_widok(plik, "przegladarka")
    assert plik.read_bytes() == pierwotny


@pytest.mark.parametrize(
    "tekst",
    ['[okno]  # ustawienia\ntryb = "lokalny"\n', '  [okno]\n', "[okno]\ntryb = \"lokalny\""],
)
def test_wynik_zapisu_zawsze_jest_poprawnym_toml(tmp_path: Path, tekst: str) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(tekst, encoding="utf-8")
    ramka.zapisz_widok(plik, "przegladarka")
    assert _czytaj(plik)["okno"]["widok"] == "przegladarka"

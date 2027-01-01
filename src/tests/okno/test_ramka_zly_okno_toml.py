"""Błędny okno.toml w ramce kończy się odmową ze ścieżką pliku, a nie śladem stosu.

Na Linuksie ramka działa osobnym procesem, więc użytkownik widzi tylko to, co wypisze `main`.
Pliki i stan leżą w katalogu tymczasowym, dane są fikcyjne.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.okno import ramka


@pytest.fixture
def okno_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    plik = tmp_path / "okno.toml"
    monkeypatch.setattr(ramka, "_plik_okna", lambda: plik)
    monkeypatch.setattr(ramka, "_katalog_stanu", lambda: tmp_path / "stan")
    komunikaty: list[str] = []
    monkeypatch.setattr(ramka, "komunikat_systemowy", lambda _tytul, tresc: komunikaty.append(tresc))
    return plik, komunikaty


@pytest.mark.parametrize(
    ("tresc", "fragment"),
    [
        ('[okno]\ntryb = "Serwer"\n', "nieznany tryb"),
        ('[okno]\nwidok = "Okno"\n', "nieznany widok"),
        ('[okno]\nwidok = 3\n', "musi być tekstem"),
        ('okno = "tekst"\n', "musi być tabelą"),
        ("[okno\ntryb = ", "Nie da się użyć"),
    ],
)
def test_bledny_okno_toml_to_komunikat_ze_sciezka_i_dalszym_krokiem(
    okno_toml: tuple[Path, list[str]], tresc: str, fragment: str
) -> None:
    plik, komunikaty = okno_toml
    plik.write_text(tresc, encoding="utf-8")
    # Błąd pliku ma wyjść jako odmowa, bo wyjątek z `main` dla użytkownika to ślad stosu.
    assert ramka.main(["--", "P", "--", "A"]) == 1
    assert len(komunikaty) == 1
    assert str(plik) in komunikaty[0]
    assert fragment in komunikaty[0]
    assert "Popraw okno.toml" in komunikaty[0]


def test_bledny_okno_toml_to_odmowa_z_kodem(okno_toml: tuple[Path, list[str]]) -> None:
    plik, _komunikaty = okno_toml
    plik.write_text('[okno]\ntryb = "Serwer"\n', encoding="utf-8")
    with pytest.raises(ramka.Odmowa) as blad:
        ramka._czytaj_okno(plik, plik.parent, ("P",), ("A",), kopia=False)
    assert blad.value.kod == "okno.zly_plik"

"""Plik okna: skrót klawiszowy zapisuje się bez ruszania reszty pliku i nie nadpisuje uszkodzonego."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.okno_plik import BladOkna, wczytaj_skroty, zapisz_skroty


def test_brak_pliku_to_wlaczone_skroty(tmp_path: Path) -> None:
    assert wczytaj_skroty(tmp_path / "okno.toml") is True


def test_zapis_false_i_true_zmienia_odczyt(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    zapisz_skroty(plik, False)
    assert wczytaj_skroty(plik) is False
    zapisz_skroty(plik, True)
    assert wczytaj_skroty(plik) is True


def test_zapis_wstawia_klucz_pod_naglowek_okno_i_zachowuje_reszte(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text(
        "# Ustawienia okna tego komputera.\n"
        "[okno]\n"
        'tryb = "serwer"\n'
        'ostatnia = "1122004005"\n'
        "\n"
        "[okno.kopia]\n"
        'ssh = "/usr/bin/ssh"\n',
        encoding="utf-8",
    )
    zapisz_skroty(plik, False)
    assert plik.read_text(encoding="utf-8") == (
        "# Ustawienia okna tego komputera.\n"
        "[okno]\n"
        "skroty = false\n"
        'tryb = "serwer"\n'
        'ostatnia = "1122004005"\n'
        "\n"
        "[okno.kopia]\n"
        'ssh = "/usr/bin/ssh"\n'
    )


def test_zmiana_istniejacego_klucza_zostaje_w_miejscu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nskroty = true\ntryb = "lokalny"\n', encoding="utf-8")
    zapisz_skroty(plik, False)
    assert plik.read_text(encoding="utf-8") == '[okno]\nskroty = false\ntryb = "lokalny"\n'


def test_klucz_w_innej_sekcji_nie_jest_skrotem_okna(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno.kopia]\nskroty = false\n", encoding="utf-8")
    assert wczytaj_skroty(plik) is True
    zapisz_skroty(plik, False)
    assert plik.read_text(encoding="utf-8") == "[okno.kopia]\nskroty = false\n[okno]\nskroty = false\n"


def test_zapis_tworzy_brakujacy_katalog_i_nie_zostawia_pliku_tymczasowego(tmp_path: Path) -> None:
    plik = tmp_path / "dane" / "okno.toml"
    zapisz_skroty(plik, False)
    assert wczytaj_skroty(plik) is False
    assert not plik.with_name("okno.toml.tmp").exists()


def test_uszkodzony_plik_zgloszony_i_nietkniety(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text("[okno\ntryb = ", encoding="utf-8")
    with pytest.raises(BladOkna, match="TOML"):
        zapisz_skroty(plik, False)
    assert plik.read_text(encoding="utf-8") == "[okno\ntryb = "


def test_zly_typ_skrotow_to_blad_odczytu(tmp_path: Path) -> None:
    plik = tmp_path / "okno.toml"
    plik.write_text('[okno]\nskroty = "tak"\n', encoding="utf-8")
    with pytest.raises(BladOkna, match="skroty"):
        wczytaj_skroty(plik)

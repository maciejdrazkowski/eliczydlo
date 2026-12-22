"""Polecenie `import-historii fa3` jedzie przez `main(argv)`. Brak pliku
kończy się komunikatem i kodem 2, zanim polecenie otworzy bazę. Wcześniej
funkcja używała `Path` bez importu i padała na `NameError`, zanim doszła
do tej kontroli."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.test_import_historii_fa3 import faktura_z_ratami_xml


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_fa3_brak_pliku_daje_komunikat_i_kod_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    brak = repo / "nie-ma.xml"

    kod = main(["--config", str(repo / "config.toml"), "import-historii", "fa3", str(brak)])

    assert kod == 2
    assert f"Pliku nie ma: {brak}" in capsys.readouterr().out


def test_fa3_raty_wchodza_w_calosci_z_uwaga_w_podgladzie(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Faktura na raty nie kończy partii odmową: podgląd pisze uwagę o ratach, a `--zatwierdz` zapisuje fakture
    z pustym terminem płatności."""
    plik = repo / "raty.xml"
    plik.write_bytes(faktura_z_ratami_xml("FV/2025/9"))
    argv = ["--config", str(repo / "config.toml"), "import-historii", "fa3", str(plik)]

    assert main(argv) == 0
    podglad = capsys.readouterr().out
    assert "(uwaga: raty:" in podglad
    assert "ODMOWA" not in podglad

    assert main([*argv, "--zatwierdz"]) == 0
    zapis = capsys.readouterr().out
    assert "Zaimportowano: [" in zapis
    assert "FV/2025/9" in zapis

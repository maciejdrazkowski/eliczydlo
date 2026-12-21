"""`bank import-mt940` z wiersza poleceń idzie przez `klienci.polecenia.importuj_mt940_wyciagu`,
tę samą funkcję co okno Bank („Importuj wyciąg MT940…”). Test sprawdza skutek w CLI: pozycje
wyciągu w bazie i komunikat o liczbie pozycji."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.conftest import NIP_TESTOWY

FIXTURE_MT940 = Path(__file__).resolve().parent / "fixtures" / "wyciag_syntetyczny_20.sta"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_import_mt940_z_wiersza_polecen_zapisuje_pozycje(repo, capsys):
    kod = main(["--config", str(repo / "config.toml"), "bank", "import-mt940", str(FIXTURE_MT940)])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Wyciąg wyciag_syntetyczny_20.sta: 20 pozycji w pliku." in wyjscie
    assert re.search(r"zaimportowane:\s+20\b", wyjscie)

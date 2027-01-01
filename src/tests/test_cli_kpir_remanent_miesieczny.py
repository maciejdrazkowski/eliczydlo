"""Remanent na koniec miesiąca z wiersza poleceń: wycofanie (`kpir remanent-miesieczny-wycofaj`).

Testy jadą przez `main(argv)`. Odmowa kończy się jedynką i wypisuje powód; bez `--potwierdzam` program nie otwiera bazy.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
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


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_wycofanie_bez_potwierdzenia_odmawia(repo: Path, capsys):
    kod = _uruchom(repo, "kpir", "remanent-miesieczny-wycofaj", "--miesiac", "2026-06")

    assert kod == 1
    assert "--potwierdzam" in capsys.readouterr().out


def test_wycofanie_bez_zapisanego_remanentu_odmawia_z_potwierdzeniem(repo: Path, capsys):
    kod = _uruchom(repo, "kpir", "remanent-miesieczny-wycofaj", "--miesiac", "2026-06", "--potwierdzam")

    assert kod == 1
    assert "Nie ma zapisanego remanentu na koniec 2026-06" in capsys.readouterr().out

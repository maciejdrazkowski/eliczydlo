"""`kurs uzupelnij`: wiersz poleceń odmawia z komunikatem, a nie wyjątkiem, gdy nie wie, co zapisać.
Zapis kursu i netto sprawdza test_uslugi_kursy_uzupelnij.py (ta sama usługa)."""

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
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_brak_faktury_to_blad_z_komunikatem(repo, capsys):
    kod = _uruchom(repo, "kurs", "uzupelnij", "--faktura", "999", "--kurs", "4,31", "--tabela", "173/A/NBP/2026")

    assert kod == 1
    assert "BŁĄD: Nie ma faktury zakupu o id=999." in capsys.readouterr().out


def test_dwa_tryby_naraz_to_blad(repo, capsys):
    kod = _uruchom(repo, "kurs", "uzupelnij", "--faktura", "1", "--z-nbp", "--kurs", "4,31", "--tabela", "T")

    assert kod == 1
    assert "BŁĄD: Podaj albo --z-nbp" in capsys.readouterr().out

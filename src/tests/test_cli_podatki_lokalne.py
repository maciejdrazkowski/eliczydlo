"""Wiersz poleceń: `podatki-lokalne usun`. Usunięcie wpisu z ratami wymaga `--potwierdzam`, tak jak
wycofanie czynności cywilnoprawnej. Bez tej flagi program odmawia i nie rusza bazy.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY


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


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _liczba_decyzji(repo: Path) -> int:
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        return conn.execute("SELECT count(*) FROM podatek_lokalny_decyzja").fetchone()[0]
    finally:
        conn.close()


def test_usun_bez_potwierdzenia_odmawia_i_nie_rusza_wpisu(repo, capsys):
    _uruchom(
        repo,
        "podatki-lokalne", "zapisz",
        "--rok", "2027", "--podatek", "nieruchomosci", "--dokument", "decyzja",
        "--rata", "15.05.2027;100,00",
    )
    capsys.readouterr()

    kod = _uruchom(repo, "podatki-lokalne", "usun", "--id", "1")

    assert kod == 1
    assert "--potwierdzam" in capsys.readouterr().out
    assert _liczba_decyzji(repo) == 1


def test_usun_z_potwierdzeniem_zdejmuje_wpis(repo, capsys):
    _uruchom(
        repo,
        "podatki-lokalne", "zapisz",
        "--rok", "2027", "--podatek", "nieruchomosci", "--dokument", "decyzja",
        "--rata", "15.05.2027;100,00",
    )
    capsys.readouterr()

    kod = _uruchom(repo, "podatki-lokalne", "usun", "--id", "1", "--potwierdzam")

    assert kod == 0
    assert "Usunięto wpis podatku lokalnego nr 1." in capsys.readouterr().out
    assert _liczba_decyzji(repo) == 0

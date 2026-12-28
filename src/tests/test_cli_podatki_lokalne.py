"""Wiersz poleceń: `podatki-lokalne`. Numer wpisu bierze się z wyjścia `zapisz` i `stan`, a nie z zgadywania.
Usunięcie wymaga `--potwierdzam`: bez tej flagi program odmawia i nie rusza bazy.
"""

from __future__ import annotations

import re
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


def _numer_z_wyjscia(wyjscie: str) -> int:
    """Numer wpisu z wyjścia CLI: `nr N:` w linii zapisu albo stanu."""
    dopasowanie = re.search(r"nr (\d+):", wyjscie)
    assert dopasowanie, wyjscie
    return int(dopasowanie.group(1))


def _zapisz_decyzje(repo: Path, capsys) -> int:
    kod = _uruchom(
        repo,
        "podatki-lokalne", "zapisz",
        "--rok", "2027", "--podatek", "nieruchomosci", "--dokument", "decyzja",
        "--rata", "15.05.2027;100,00",
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    return _numer_z_wyjscia(wyjscie)


def test_zapis_podaje_numer_wpisu_i_rate(repo, capsys):
    numer = _zapisz_decyzje(repo, capsys)

    assert numer >= 1
    assert _liczba_decyzji(repo) == 1


def test_stan_podaje_numer_podatek_i_rate_z_kwota(repo, capsys):
    numer = _zapisz_decyzje(repo, capsys)

    kod = _uruchom(repo, "podatki-lokalne", "stan", "--rok", "2027")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert f"nr {numer}: podatek od nieruchomości: decyzja gminy, rok 2027" in wyjscie
    assert "rata 15.05.2027: 100,00 zł" in wyjscie


def test_usun_bez_potwierdzenia_odmawia_i_nie_rusza_wpisu(repo, capsys):
    numer = _zapisz_decyzje(repo, capsys)

    kod = _uruchom(repo, "podatki-lokalne", "usun", "--id", str(numer))

    assert kod == 1
    assert "--potwierdzam" in capsys.readouterr().out
    assert _liczba_decyzji(repo) == 1


def test_usun_z_numerem_ze_stanu_zdejmuje_wpis(repo, capsys):
    _zapisz_decyzje(repo, capsys)
    _uruchom(repo, "podatki-lokalne", "stan", "--rok", "2027")
    numer = _numer_z_wyjscia(capsys.readouterr().out)

    kod = _uruchom(repo, "podatki-lokalne", "usun", "--id", str(numer), "--potwierdzam")

    assert kod == 0
    assert f"Usunięto wpis podatku lokalnego nr {numer}." in capsys.readouterr().out
    assert _liczba_decyzji(repo) == 0


def test_usun_nieistniejacego_numeru_odmawia_bez_zmian(repo, capsys):
    numer = _zapisz_decyzje(repo, capsys)

    kod = _uruchom(repo, "podatki-lokalne", "usun", "--id", str(numer + 999), "--potwierdzam")

    assert kod == 1
    assert f"Nie ma wpisu podatku lokalnego nr {numer + 999}" in capsys.readouterr().out
    assert _liczba_decyzji(repo) == 1

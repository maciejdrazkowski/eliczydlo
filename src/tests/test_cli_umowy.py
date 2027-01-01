"""Rejestr umów i polis z wiersza poleceń.

Testy jadą przez `main(argv)`; sprawdzany jest kod wyjścia — odmowa bez
daty końca kończąca się zerem zostawiłaby umowę, o której Skrzynka nigdy
nie ostrzeże."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from tests.stare_fikstury import NIP_TESTOWY


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def test_dodaj_z_plikiem_i_lista(repo, capsys):
    plik = repo / "polisa.pdf"
    plik.write_bytes(b"%PDF polisa")

    kod = _uruchom(
        repo, "umowy", "dodaj", "--rodzaj", "polisa", "--nazwa", "OC działalności",
        "--wygasa", "2027-03-31", "--kontrahent", "PZU", "--numer", "POL/1",
        "--plik", str(plik),
    )
    assert kod == 0
    assert "Plik w rejestrze dokumentów" in capsys.readouterr().out
    assert len(list((repo / "dane" / "zalaczniki").iterdir())) == 1

    assert _uruchom(repo, "umowy", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "OC działalności" in wyjscie and "2027-03-31" in wyjscie and "PZU" in wyjscie


def test_bezterminowa_bez_daty_przechodzi(repo, capsys):
    kod = _uruchom(
        repo, "umowy", "dodaj", "--rodzaj", "umowa", "--nazwa", "Najem biura",
        "--bezterminowa",
    )
    assert kod == 0
    capsys.readouterr()
    _uruchom(repo, "umowy", "lista")
    assert "bezterminowa" in capsys.readouterr().out


def test_zla_data_to_kod_1(repo, capsys):
    kod = _uruchom(
        repo, "umowy", "dodaj", "--rodzaj", "polisa", "--nazwa", "OC",
        "--wygasa", "31.03.2027",
    )
    assert kod == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out


def test_pusta_lista(repo, capsys):
    assert _uruchom(repo, "umowy", "lista") == 0
    assert "pusty" in capsys.readouterr().out


def test_bez_daty_i_bez_bezterminowa_odmawia_parser(repo):
    with pytest.raises(SystemExit):
        _uruchom(repo, "umowy", "dodaj", "--rodzaj", "polisa", "--nazwa", "OC")


def test_zamknij_konczy_sie_zerem_i_lista_pokazuje_zamknieta(repo, capsys):
    """`umowy zamknij --id N`: kod 0, a dowodem
    jest data zamknięcia w `umowy lista`, nie napis polecenia."""
    assert _uruchom(
        repo, "umowy", "dodaj", "--rodzaj", "polisa", "--nazwa", "OC",
        "--wygasa", "2026-01-31",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "umowy", "zamknij", "--id", "1") == 0
    assert "Zamknięto polisa nr 1" in capsys.readouterr().out

    assert _uruchom(repo, "umowy", "lista") == 0
    assert "[zamknięta " in capsys.readouterr().out


def test_zamknij_nieistniejacej_to_odmowa_z_kodem_1(repo, capsys):
    assert _uruchom(repo, "umowy", "zamknij", "--id", "7") == 1
    assert "ODMOWA: Nie ma umowy nr 7" in capsys.readouterr().out


def test_kolizja_nazwy_kopii_to_blad_bez_tracebacku(repo, capsys):
    """Pkt 11: pod nazwą kopii leży inny plik — komunikat i kod 1."""
    import hashlib

    plik = repo / "polisa.pdf"
    plik.write_bytes(b"%PDF polisa")
    zalaczniki = repo / "dane" / "zalaczniki"
    zalaczniki.mkdir()
    prefiks = hashlib.sha256(b"%PDF polisa").hexdigest()[:16]
    (zalaczniki / f"{prefiks}-polisa.pdf").write_bytes(b"inny plik")

    kod = _uruchom(
        repo, "umowy", "dodaj", "--rodzaj", "polisa", "--nazwa", "OC",
        "--wygasa", "2027-03-31", "--plik", str(plik),
    )

    assert kod == 1
    assert "BŁĄD: W " in capsys.readouterr().out
    assert (zalaczniki / f"{prefiks}-polisa.pdf").read_bytes() == b"inny plik"

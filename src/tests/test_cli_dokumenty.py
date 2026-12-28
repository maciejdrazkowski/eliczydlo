"""Rejestr dokumentów z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel. Sprawdzany jest przede wszystkim KOD WYJŚCIA: `dokumenty
dodaj` kończące się zerem na duplikacie oznaczałoby, że skrypt
wciągający folder ze skanami po cichu wpisuje ten sam dowód dwa razy."""

from __future__ import annotations

from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY

_NIP_DOSTAWCY = "1111111111"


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


def _plik(repo: Path, nazwa: str, tresc: bytes = b"tresc") -> Path:
    sciezka = repo / nazwa
    sciezka.write_bytes(tresc)
    return sciezka


def test_dodanie_i_odmowa_przy_powtorce(repo, capsys):
    plik = _plik(repo, "faktura.pdf")

    assert _uruchom(repo, "dokumenty", "dodaj", str(plik), "--rodzaj", "faktura_zakupu") == 0
    assert "zarejestrowany" in capsys.readouterr().out

    kod = _uruchom(repo, "dokumenty", "dodaj", str(plik), "--rodzaj", "faktura_zakupu")
    assert kod == 1, (
        "duplikat kończący się zerem znaczyłby, że skrypt wciągający "
        "folder skanów po cichu dubluje dowody"
    )
    assert "ODMOWA" in capsys.readouterr().out


def test_mozliwy_duplikat_przechodzi_ale_jest_wypisany(repo, capsys):
    """PDF z maila obok XML-a z KSeF: inne bajty, ten sam numer i ten sam
    kontrahent. Program przyjmuje i mówi wprost, co go niepokoi."""
    _uruchom(
        repo, "dokumenty", "dodaj", str(_plik(repo, "z-ksef.xml", b"<F/>")),
        "--rodzaj", "faktura_zakupu", "--numer", "FV 9/2026", "--nip", _NIP_DOSTAWCY,
    )
    capsys.readouterr()

    kod = _uruchom(
        repo, "dokumenty", "dodaj", str(_plik(repo, "z-maila.pdf", b"%PDF")),
        "--rodzaj", "faktura_zakupu", "--numer", "FV 9/2026", "--nip", _NIP_DOSTAWCY,
    )
    wyjscie = capsys.readouterr().out

    assert kod == 0
    assert "MOŻLIWY DUPLIKAT" in wyjscie


def test_lezace_konczy_sie_jedynka_dopoki_cos_lezy(repo, capsys):
    """Kod wyjścia ma nadawać się na cotygodniowe przypomnienie —
    polecenie zawsze kończące się zerem nikogo nie obudzi."""
    assert _uruchom(repo, "dokumenty", "lezace") == 0
    assert "Wszystkie zarejestrowane dokumenty są zaksięgowane" in capsys.readouterr().out

    _uruchom(repo, "dokumenty", "dodaj", str(_plik(repo, "skan.pdf")), "--rodzaj", "inny")
    capsys.readouterr()

    assert _uruchom(repo, "dokumenty", "lezace") == 1
    assert "Dokumenty bez wpisu w księdze: 1" in capsys.readouterr().out


def test_brak_pliku_konczy_sie_jedynka(repo, capsys):
    assert _uruchom(repo, "dokumenty", "dodaj", str(repo / "nie-ma.pdf")) == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_wersje_pokazuja_caly_lancuch(repo, capsys):
    _uruchom(repo, "dokumenty", "dodaj", str(_plik(repo, "a.xml", b"<A/>")), "--numer", "FV 1")
    capsys.readouterr()

    assert _uruchom(repo, "dokumenty", "wersje", "1") == 0
    assert "wersja 1: #1" in capsys.readouterr().out

    assert _uruchom(repo, "dokumenty", "wersje", "999") == 1


def test_wersje_powiazany_bez_zapisu_w_ksiegach_jest_niezaksiegowany(repo, capsys):
    """Dokument wskazuje fakturę zakupu, której nie zaksięgowano: w łańcuchu wersji stan to niezaksięgowany."""
    _uruchom(repo, "dokumenty", "dodaj", str(_plik(repo, "b.xml", b"<B/>")), "--numer", "FV 2")
    conn = db.polacz(repo / "dane" / "k.db")
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (id, nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania)
        VALUES (1, 'NR-KSEF-CLI-WERSJE-1', 'FZ/CLI/WERSJE/1', '2026-08-01',
                '2026-08-01', '2026-08-01', '2026-08-01', 100.0, 23.0, 123.0,
                'PLN', 'zakup.xml', 'ok', 'niezaksiegowana')
        """
    )
    conn.execute("UPDATE dokument SET encja_typ = 'faktura_zakupu', encja_id = 1 WHERE id = 1")
    conn.commit()
    conn.close()
    capsys.readouterr()

    assert _uruchom(repo, "dokumenty", "wersje", "1") == 0
    wydruk = capsys.readouterr().out
    assert "niezaksięgowany" in wydruk
    assert "zaksięgowany jako" not in wydruk

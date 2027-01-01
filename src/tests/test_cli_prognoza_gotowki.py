"""`prognoza gotowki` z wiersza poleceń: wydruk bierze kwoty z gotowych
napisów usługi (`brutto_tekst`, `saldo_tekst`, `szacunek_tekst`) i woła tę
samą usługę co ekran i strona, `uslugi.prognoza_gotowki.prognoza_gotowki`.
Dzień prognozy jest jawny (`--na-dzien`), więc wydruk jest powtarzalny."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_uslugi_prognoza_gotowki import (
    _dopisz_xml_zakupu,
    _faktura_zakupu,
    _pozycja,
    _rachunek_kartoteki,
)

_DZIEN = "2026-12-07"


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


def _baza(repo: Path) -> sqlite3.Connection:
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    return db.polacz(cfg.sciezka("baza_danych"))


def test_wydruk_prognozy_bierze_napisy_uslugi(repo, capsys):
    # Pierwsze uruchomienie zakłada bazę; dane wstawiamy dopiero potem.
    assert _uruchom(repo, "prognoza", "gotowki", "--na-dzien", _DZIEN) == 0
    capsys.readouterr()

    conn = _baza(repo)
    try:
        # Po terminie, bez pozycji wyciągu: zaległe według ksiąg (PLN).
        _faktura_zakupu(conn, numer="FZ/C1", data="2026-11-20", brutto="123.00")
        _dopisz_xml_zakupu(conn, repo, "FZ/C1", "2026-12-01")
        # W oknie 30, w walucie obcej: kwota idzie z własną walutą.
        _faktura_zakupu(conn, numer="FZ/C2", data="2026-11-21", brutto="456.00")
        conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/C2'")
        conn.commit()
        _dopisz_xml_zakupu(conn, repo, "FZ/C2", "2026-12-20")
        # Rachunek w EUR: poza saldem razem, ale z własnym wierszem salda.
        _rachunek_kartoteki(conn, "PLBBBB", "EUR")
        _pozycja(conn, rachunek="PLBBBB", data="2026-12-03", kwota="-40.00", saldo="-40.00")
    finally:
        conn.close()

    assert _uruchom(repo, "prognoza", "gotowki", "--na-dzien", _DZIEN) == 0
    wydruk = capsys.readouterr().out

    assert "456,00 EUR" in wydruk
    assert "zł (EUR)" not in wydruk
    assert "123,00 zł" in wydruk
    assert "zaległe według ksiąg: 123,00 zł (liczba faktur: 1)" in wydruk
    assert "saldo z wyciągów: — (" in wydruk
    assert "    PLBBBB: -40,00 EUR" in wydruk

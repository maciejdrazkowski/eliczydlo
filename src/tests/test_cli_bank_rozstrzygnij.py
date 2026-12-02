"""`bank rozstrzygnij` z wiersza poleceń.

`bank dopasuj --help` mówi „niepewne zostają do ręcznego przejrzenia",
ale do tej zmiany nie było żadnego polecenia kończącego to przejrzenie —
program wykrywał niepewność, nazywał ją i nie dawał sposobu jej zdjęcia.
`bank.dopasowanie.zatwierdz_dopasowanie`/`oznacz_bez_dopasowania` (warstwa
domenowa) i `uslugi.bank.zatwierdz_dopasowanie`/`oznacz_bez_dopasowania`
(warstwa usług, z eksportem/bez) mają własne testy niżej w drzewie
(`test_bank_dopasowanie.py`) — ten plik sprawdza tylko drut od CLI do
tamtych funkcji, tą samą drogą co właściciel: przez `main(argv)`."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from decimal import Decimal

from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy, _dodaj_pozycje

_IBAN = "PL61109010140000071219812874"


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


def _przygotuj_pozycje_niepewna(repo: Path) -> tuple[int, int]:
    """Bootstrapuje bazę tą samą drogą co CLI (`bank rachunek dodaj` —
    dowolne polecenie `_otworz_baze` wystarczy), a potem wstawia fakturę
    sprzedaży i niepewną pozycję wyciągu przez te same helpery co
    `test_bank_dopasowanie.py` — `bank import-mt940`/`import-csv`
    testują parsowanie plików, nie to tutaj. Zwraca (faktura_id,
    pozycja_id)."""
    assert _uruchom(repo, "bank", "rachunek", "dodaj", "--nazwa", "Firma Testowa", "--iban", _IBAN) == 0

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "1000.00", "230.00"),))
        pozycja_id = _dodaj_pozycje(conn, kwota=Decimal("1230.00"), opis="wplata bez tytulu")
    finally:
        conn.close()
    return faktura_id, pozycja_id


def _wiersz_pozycji(repo: Path, pozycja_id: int) -> dict:
    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute("SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()
        return dict(wiersz)
    finally:
        conn.close()


def test_rozstrzygnij_faktura_sprzedaz_dopasowuje_pewnie(repo, capsys):
    faktura_id, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    capsys.readouterr()

    kod = _uruchom(
        repo,
        "bank",
        "rozstrzygnij",
        "--pozycja",
        str(pozycja_id),
        "--faktura-sprzedaz",
        str(faktura_id),
    )

    assert kod == 0
    assert "dopasowana ręcznie" in capsys.readouterr().out
    wiersz = _wiersz_pozycji(repo, pozycja_id)
    assert wiersz["faktura_sprzedazy_id"] == faktura_id
    assert wiersz["pewnosc_dopasowania"] == "pewne"


def test_rozstrzygnij_brak_dopasowania_zapisuje_rozstrzygniecie(repo, capsys):
    _, pozycja_id = _przygotuj_pozycje_niepewna(repo)
    capsys.readouterr()

    kod = _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", str(pozycja_id), "--brak-dopasowania")

    assert kod == 0
    assert "brak dopasowania" in capsys.readouterr().out
    wiersz = _wiersz_pozycji(repo, pozycja_id)
    assert wiersz["faktura_sprzedazy_id"] is None
    assert wiersz["faktura_zakupu_id"] is None

    cfg = core_config.wczytaj(sciezka_config=repo / "config.toml")
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wpis = conn.execute(
            "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ?", (pozycja_id,)
        ).fetchone()
        assert wpis is not None
    finally:
        conn.close()


def test_rozstrzygnij_nieznana_pozycja_konczy_sie_bledem(repo, capsys):
    _uruchom(repo, "bank", "rachunek", "dodaj", "--nazwa", "Firma Testowa", "--iban", _IBAN)
    capsys.readouterr()

    kod = _uruchom(
        repo, "bank", "rozstrzygnij", "--pozycja", "999999", "--faktura-sprzedaz", "1"
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_rozstrzygnij_wymaga_dokladnie_jednej_opcji(repo, capsys):
    """`--faktura-sprzedaz`/`--faktura-zakup`/`--brak-dopasowania` to
    grupa wzajemnie wykluczająca się (argparse) — bez żadnej z nich
    argparse ma odmówić, zanim polecenie w ogóle dotknie bazy."""
    with pytest.raises(SystemExit):
        _uruchom(repo, "bank", "rozstrzygnij", "--pozycja", "1")

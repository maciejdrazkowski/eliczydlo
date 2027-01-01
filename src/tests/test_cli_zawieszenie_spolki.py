"""`podatki zawieszenie dodaj` na spółce w wierszu poleceń: okres wpisany do KRS, odmowy przed zapisem.

Testy jadą przez `main(argv)`, czyli drogą właściciela. Sprawdzają wiersz w bazie
(rejestr `krs`), a nie tylko kod wyjścia. Okres 1.02.2027 do 31.03.2027 to 59 dni,
czyli ponad 30 dni z art. 23 ust. 2 ustawy Prawo przedsiębiorców.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY_SPOLKA, kontekst_testowy


@pytest.fixture
def spolka(tmp_path: Path) -> inicjacja.WynikZalozenia:
    return inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu spółki", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka zawieszenia CLI",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )


def _wiersze(sciezka_bazy: Path) -> list[tuple[object, ...]]:
    conn: sqlite3.Connection = db.polacz(sciezka_bazy)
    try:
        return [
            tuple(w)
            for w in conn.execute("SELECT od, do, rejestr FROM okres_zawieszenia ORDER BY od").fetchall()
        ]
    finally:
        conn.close()


def test_cli_zapisuje_zawieszenie_spolki_w_krs(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "zawieszenie", "dodaj",
        "--od", "2027-02-01", "--do", "2027-03-31", "--podstawa", "wpis KRS 1/2027",
    ])

    assert kod == 0
    assert "Zapisano zawieszenie nr 1 od 2027-02-01 do 2027-03-31." in capsys.readouterr().out
    assert _wiersze(spolka.sciezka_bazy) == [("2027-02-01", "2027-03-31", "krs")]


def test_cli_zawieszenie_spolki_bez_konca_odmawia_bez_wpisu(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    """KRS nie zna zawieszenia bezterminowego: BŁĄD z przyczyną, kod 1, zero wierszy, bez śladu stosu."""
    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "zawieszenie", "dodaj",
        "--od", "2027-02-01", "--podstawa", "wpis KRS 1/2027",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "ma koniec" in wydruk
    assert "Traceback" not in wydruk
    assert _wiersze(spolka.sciezka_bazy) == []


def test_cli_zawieszenie_spolki_ponad_24_miesiace_odmawia_bez_wpisu(
    spolka, capsys: pytest.CaptureFixture[str]
) -> None:
    """Od 1.02.2027 najdalej 31.01.2029 (24 miesiące). Koniec 1.02.2029 odmawia, zero wierszy."""
    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "zawieszenie", "dodaj",
        "--od", "2027-02-01", "--do", "2029-02-01", "--podstawa", "wpis KRS 1/2027",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "24 miesięcy" in wydruk
    assert _wiersze(spolka.sciezka_bazy) == []

    kod = main([
        "--config", str(spolka.plik_config),
        "podatki", "zawieszenie", "dodaj",
        "--od", "2027-02-01", "--do", "2029-01-31", "--podstawa", "wpis KRS 1/2027",
    ])
    assert kod == 0
    assert _wiersze(spolka.sciezka_bazy) == [("2027-02-01", "2029-01-31", "krs")]


def _dziennik(sciezka_bazy: Path, operacja: str) -> int:
    conn: sqlite3.Connection = db.polacz(sciezka_bazy)
    try:
        return conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
    finally:
        conn.close()


def test_cli_usun_zawieszenie_usuwa_wiersz_i_zostawia_wpis(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([
        "--config", str(spolka.plik_config),
        "podatki", "zawieszenie", "dodaj",
        "--od", "2027-02-01", "--do", "2027-03-31", "--podstawa", "wpis KRS 1/2027",
    ]) == 0
    capsys.readouterr()

    kod = main(["--config", str(spolka.plik_config), "podatki", "zawieszenie", "usun", "--id", "1"])

    assert kod == 0
    assert "Usunięto zawieszenie nr 1." in capsys.readouterr().out
    assert _wiersze(spolka.sciezka_bazy) == []
    assert _dziennik(spolka.sciezka_bazy, "zawieszenie_usuniete") == 1


def test_cli_usun_nieistniejacy_numer_to_kod_1(spolka, capsys: pytest.CaptureFixture[str]) -> None:
    kod = main(["--config", str(spolka.plik_config), "podatki", "zawieszenie", "usun", "--id", "99"])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wydruk
    assert "Nie ma okresu zawieszenia nr 99." in wydruk
    assert "Traceback" not in wydruk
    assert _dziennik(spolka.sciezka_bazy, "zawieszenie_usuniete") == 0

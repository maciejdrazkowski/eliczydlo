"""Zapis pliku: ta sama treść to ten sam wiersz, błąd dysku trafia do oczekujących."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.plik import pliki_oczekujace, zapisz_plik
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
POLECENIE = "a" * 32
PLIK = Plik(
    nazwa="faktura-testowa.pdf",
    typ_mime="application/pdf",
    tresc=b"%PDF-1.4 tresc testowa",
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza.otworz(tmp_path / "firma.db")
    baza.migruj(polaczenie, teraz=TERAZ)
    yield polaczenie
    polaczenie.close()


def _wpis_dziennika(conn: sqlite3.Connection, id_polecenia: str) -> None:
    conn.execute(
        "INSERT INTO dziennik_zdarzen "
        "(czas, id_polecenia, operacja, tabela, wiersz_id, wejscie, utworzono) "
        "VALUES (?, ?, 'faktury.wystaw', 'faktura_sprzedazy', 1, 'CLI', ?)",
        ("2027-01-02T10:00:00.000Z", id_polecenia, "2027-01-02T10:00:00.000Z"),
    )


def test_blad_dysku_po_zatwierdzeniu_zostawia_wpis_i_plik_oczekujacy(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    katalog = tmp_path / "pliki"
    # Zwykły plik pod nazwą katalogu sprawia, że dysk odmawia zapisu po zatwierdzeniu.
    katalog.write_text("to nie katalog", encoding="utf-8")

    with transakcja(conn):
        _wpis_dziennika(conn, POLECENIE)
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    sciezka = str(katalog / zapisany.klucz)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE id_polecenia = ?", (POLECENIE,)
    ).fetchone() == (1,)
    assert conn.execute("SELECT sciezka, bajty FROM plik_oczekujacy").fetchall() == [
        (sciezka, PLIK.tresc)
    ]
    assert pliki_oczekujace(conn, POLECENIE) == (sciezka,)


def test_ta_sama_tresc_oddaje_ten_sam_id_i_klucz(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"

    with transakcja(conn):
        pierwszy = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
    with transakcja(conn):
        drugi = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    assert drugi == pierwszy
    assert (katalog / pierwszy.klucz).read_bytes() == PLIK.tresc
    assert pliki_oczekujace(conn, POLECENIE) == ()


def test_blad_jednego_pliku_nie_przerywa_pozostalych(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    # Pierwszy plik trafia do katalogu, który jest zwykłym plikiem, więc dysk odmawia.
    zly_katalog = tmp_path / "zly"
    zly_katalog.write_text("to nie katalog", encoding="utf-8")
    dobry_katalog = tmp_path / "pliki"
    drugi = Plik(nazwa="drugi.pdf", typ_mime="application/pdf", tresc=b"%PDF-1.4 drugi")
    _wpis_dziennika(conn, POLECENIE)

    with transakcja(conn):
        pierwszy = zapisz_plik(conn, PLIK, zly_katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        dobry = zapisz_plik(conn, drugi, dobry_katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    assert (dobry_katalog / dobry.klucz).read_bytes() == drugi.tresc
    assert pliki_oczekujace(conn, POLECENIE) == (str(zly_katalog / pierwszy.klucz),)

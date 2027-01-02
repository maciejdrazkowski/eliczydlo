"""Ta sama treść przy brakującym albo czekającym pliku zapisuje się ponownie i zostawia ślad błędu w logu."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza import plik as plik_modul
from eliczydlo.silnik.baza.plik import pliki_oczekujace, zapisz_plik
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
POLECENIE_1 = "a" * 32
POLECENIE_2 = "b" * 32
POLECENIE_3 = "c" * 32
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


def _zapis_w_polaczeniu(conn: sqlite3.Connection, katalog: Path, id_polecenia: str) -> plik_modul.ZapisanyPlik:
    # Wpis dziennika powstaje po zapisie pliku, tak jak w usługach: plik idzie przed wpisem w tym samym bloku.
    with transakcja(conn):
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=id_polecenia, teraz=TERAZ)
        _wpis_dziennika(conn, id_polecenia)
    return zapisany


def test_brakujacy_plik_przy_tej_samej_tresci_zapisuje_sie_ponownie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    # Zwykły plik pod nazwą katalogu sprawia, że dysk odmawia zapisu, a wiersz czeka.
    katalog.write_text("to nie katalog", encoding="utf-8")
    pierwszy = _zapis_w_polaczeniu(conn, katalog, POLECENIE_1)
    sciezka = str(katalog / pierwszy.klucz)
    assert pliki_oczekujace(conn, POLECENIE_1) == (sciezka,)

    # Drugie polecenie z tą samą treścią oddaje ten sam wiersz, ale plik dalej nie istnieje,
    # więc uwaga ma wisieć przy drugim poleceniu, a nie zniknąć po cichu.
    drugi = _zapis_w_polaczeniu(conn, katalog, POLECENIE_2)

    assert drugi == pierwszy
    assert not (katalog / pierwszy.klucz).exists()
    assert pliki_oczekujace(conn, POLECENIE_2) == (sciezka,)

    # Gdy dysk wraca, kolejne polecenie zapisuje plik i czyści wszystkie oczekujące wiersze pod tą ścieżką.
    katalog.unlink()
    katalog.mkdir()
    trzeci = _zapis_w_polaczeniu(conn, katalog, POLECENIE_3)

    assert trzeci == pierwszy
    assert (katalog / pierwszy.klucz).read_bytes() == PLIK.tresc
    assert pliki_oczekujace(conn, POLECENIE_3) == ()
    assert pliki_oczekujace(conn, POLECENIE_1) == ()
    assert pliki_oczekujace(conn, POLECENIE_2) == ()
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)


def test_zdrowy_plik_przy_tej_samej_tresci_nie_pisze_ponownie(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    katalog = tmp_path / "pliki"
    pierwszy = _zapis_w_polaczeniu(conn, katalog, POLECENIE_1)
    assert (katalog / pierwszy.klucz).read_bytes() == PLIK.tresc

    def zakaz(_tresc: bytes, _sciezka: Path) -> None:
        raise AssertionError("zdrowy plik nie może być zapisywany drugi raz")

    monkeypatch.setattr(plik_modul, "_zapisz", zakaz)
    drugi = _zapis_w_polaczeniu(conn, katalog, POLECENIE_2)

    assert drugi == pierwszy
    assert pliki_oczekujace(conn, POLECENIE_2) == ()


def test_blad_dysku_zostawia_slad_w_logu(
    conn: sqlite3.Connection, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    katalog = tmp_path / "pliki"
    katalog.write_text("to nie katalog", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="eliczydlo.silnik.baza.plik"):
        zapisany = _zapis_w_polaczeniu(conn, katalog, POLECENIE_1)

    komunikaty = [rekord.getMessage() for rekord in caplog.records if rekord.name == "eliczydlo.silnik.baza.plik"]
    assert any(str(katalog / zapisany.klucz) in tekst and "nie powiódł się" in tekst for tekst in komunikaty)


def test_blad_usuniecia_wiersza_po_udanym_zapisie_zostaje_w_logu(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    katalog = tmp_path / "pliki"

    def zepsuta(_polaczenie: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("database is locked")

    # Tylko blok po zapisie na dysku dostaje wyjątek, więc test dotyczy wyłącznie usuwania wiersza.
    monkeypatch.setattr(plik_modul, "transakcja", zepsuta)
    with caplog.at_level(logging.WARNING, logger="eliczydlo.silnik.baza.plik"):
        with transakcja(conn):
            zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE_1, teraz=TERAZ)
            _wpis_dziennika(conn, POLECENIE_1)

    # Zapis na dysku się udał, a usunięcie wiersza nie. Wyjątek nie może przerwać zatwierdzonego polecenia.
    assert (katalog / zapisany.klucz).read_bytes() == PLIK.tresc
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (1,)
    assert any("nie został usunięty" in rekord.getMessage() for rekord in caplog.records)


def test_czekajacy_wiersz_przy_istniejacym_pliku_znika_przy_ponownym_zapisie(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    katalog = tmp_path / "pliki"

    def zepsuta(_polaczenie: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("database is locked")

    # Pierwsze polecenie zapisuje plik, ale usunięcie wiersza nie wychodzi. Plik jest, a wiersz czeka.
    monkeypatch.setattr(plik_modul, "transakcja", zepsuta)
    with transakcja(conn):
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE_1, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE_1)
    assert (katalog / zapisany.klucz).read_bytes() == PLIK.tresc
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (1,)

    # Drugi zapis tej samej treści ponawia zapis, bo wiersz czeka, i ten wiersz usuwa.
    monkeypatch.undo()
    drugi = _zapis_w_polaczeniu(conn, katalog, POLECENIE_2)

    assert drugi == zapisany
    assert pliki_oczekujace(conn, POLECENIE_2) == ()
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)


def test_wiersz_bez_sciezki_z_przeniesienia_rzuca_i_nic_nie_zmienia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    klucz = "d" * 32
    sha256 = hashlib.sha256(PLIK.tresc).hexdigest()
    with transakcja(conn):
        conn.execute(
            "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
            "VALUES (?, ?, ?, NULL, ?, ?, ?)",
            (klucz, PLIK.nazwa, PLIK.typ_mime, sha256, len(PLIK.tresc), "2027-01-02T10:00:00.000Z"),
        )
    wiersz_plik: tuple[int] | None = conn.execute("SELECT id FROM plik WHERE klucz = ?", (klucz,)).fetchone()
    assert wiersz_plik is not None
    id_wiersza = wiersz_plik[0]
    liczba_plikow: tuple[int] | None = conn.execute("SELECT COUNT(*) FROM plik").fetchone()
    assert liczba_plikow is not None

    # Bez ścieżki nie ma dokąd pisać. Program ma to powiedzieć wołającemu, a nie oddać sukces.
    with pytest.raises(RuntimeError, match=f"id {id_wiersza} z przeniesienia"):
        _zapis_w_polaczeniu(conn, katalog, POLECENIE_2)

    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == liczba_plikow
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert not katalog.exists()

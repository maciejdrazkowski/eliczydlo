"""Zapis pliku: ta sama treść to ten sam wiersz, błąd dysku trafia do oczekujących, brak wpisu wycofuje blok."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza import plik as plik_modul
from eliczydlo.silnik.baza.plik import _zapisz, pliki_oczekujace, zapisz_plik
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
POLECENIE = "a" * 32
POLECENIE_2 = "b" * 32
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
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)

    sciezka = str(katalog / zapisany.klucz)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE id_polecenia = ?", (POLECENIE,)
    ).fetchone() == (1,)
    wpis_id = conn.execute("SELECT id FROM dziennik_zdarzen WHERE id_polecenia = ?", (POLECENIE,)).fetchone()[0]
    # Wiersz czekający wiąże się z wpisem tego polecenia, a nie z czymś starszym.
    assert conn.execute("SELECT dziennik_id, sciezka, bajty FROM plik_oczekujacy").fetchall() == [
        (wpis_id, sciezka, PLIK.tresc)
    ]
    assert pliki_oczekujace(conn, POLECENIE) == (sciezka,)


def test_ta_sama_tresc_oddaje_ten_sam_id_i_klucz(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    with transakcja(conn):
        pierwszy = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)
    with transakcja(conn):
        drugi = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE_2, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE_2)

    assert drugi == pierwszy
    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == (1,)
    assert (katalog / pierwszy.klucz).read_bytes() == PLIK.tresc
    assert pliki_oczekujace(conn, POLECENIE) == ()
    assert pliki_oczekujace(conn, POLECENIE_2) == ()


def test_plik_przed_wpisem_przechodzi_i_trafia_na_dysk(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"

    with transakcja(conn):
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)

    assert (katalog / zapisany.klucz).read_bytes() == PLIK.tresc
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert pliki_oczekujace(conn, POLECENIE) == ()


def test_przerwanie_po_zatwierdzeniu_zostawia_wiersz_do_ponowienia(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Zabicie procesu między commitem a zapisem na dysk: akcja po zatwierdzeniu się nie wykonuje.
    monkeypatch.setattr(plik_modul, "po_zatwierdzeniu", lambda _conn, _akcja: None)
    katalog = tmp_path / "pliki"

    with transakcja(conn):
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)

    sciezka = str(katalog / zapisany.klucz)
    assert not (katalog / zapisany.klucz).exists()
    assert conn.execute("SELECT sciezka, bajty FROM plik_oczekujacy").fetchall() == [(sciezka, PLIK.tresc)]
    assert pliki_oczekujace(conn, POLECENIE) == (sciezka,)


def test_brak_wpisu_wycofuje_plik_i_ksiege(conn: sqlite3.Connection, tmp_path: Path) -> None:
    # Wcześniejszy wpis tego numeru polecenia nie wystarcza: liczy się tylko wpis z tego bloku.
    katalog = tmp_path / "pliki"
    with transakcja(conn):
        _wpis_dziennika(conn, POLECENIE)

    with pytest.raises(ValueError, match="Brak wpisu dziennika"):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
                ("Firma testowa", "2027-01-01", "2027-01-02T10:00:00.000Z"),
            )
            zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM ustawienie WHERE klucz = 'firma.nazwa'").fetchone() == (0,)
    assert not katalog.exists()


def test_wycofany_blok_nie_zostawia_pliku_ani_wiersza_oczekujacego(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    katalog = tmp_path / "pliki"
    _wpis_dziennika(conn, POLECENIE)

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
            raise RuntimeError("błąd po zapisie")

    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert not katalog.exists()


def test_blad_jednego_pliku_nie_przerywa_pozostalych(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    # Pierwszy plik trafia do katalogu, który jest zwykłym plikiem, więc dysk odmawia.
    zly_katalog = tmp_path / "zly"
    zly_katalog.write_text("to nie katalog", encoding="utf-8")
    dobry_katalog = tmp_path / "pliki"
    drugi = Plik(nazwa="drugi.pdf", typ_mime="application/pdf", tresc=b"%PDF-1.4 drugi")

    with transakcja(conn):
        pierwszy = zapisz_plik(conn, PLIK, zly_katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        dobry = zapisz_plik(conn, drugi, dobry_katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)

    assert (dobry_katalog / dobry.klucz).read_bytes() == drugi.tresc
    assert pliki_oczekujace(conn, POLECENIE) == (str(zly_katalog / pierwszy.klucz),)


def test_nieudana_zamiana_pliku_nie_zostawia_roboczego(tmp_path: Path) -> None:
    # Zapis roboczy się udaje, ale cel jest niepustym katalogiem, więc zamiana nie. Plik roboczy ma zniknąć.
    sciezka = tmp_path / "klucz"
    sciezka.mkdir()
    (sciezka / "w-srodku").write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        _zapisz(PLIK.tresc, sciezka)
    assert not (tmp_path / "klucz.tmp").exists()


def test_wpis_przed_zapisz_plik_w_tym_samym_bloku_przechodzi(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    # Zwykły plik pod nazwą katalogu sprawia, że zapis na dysk padnie, więc wiersz czeka i wiąże się z wpisem.
    katalog.write_text("to nie katalog", encoding="utf-8")

    with transakcja(conn):
        _wpis_dziennika(conn, POLECENIE)
        zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    wpis_id = conn.execute("SELECT id FROM dziennik_zdarzen WHERE id_polecenia = ?", (POLECENIE,)).fetchone()[0]
    assert conn.execute("SELECT dziennik_id FROM plik_oczekujacy").fetchall() == [(wpis_id,)]
    assert pliki_oczekujace(conn, POLECENIE) == (str(katalog / zapisany.klucz),)


def test_wpis_z_poprzedniego_bloku_nie_liczy_sie_gdy_plik_jest_na_dysku(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    with transakcja(conn):
        zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
        _wpis_dziennika(conn, POLECENIE)
    assert (katalog / conn.execute("SELECT klucz FROM plik").fetchone()[0]).read_bytes() == PLIK.tresc

    # Plik jest na dysku, a wpis tego polecenia jest z poprzedniego, zatwierdzonego bloku: ten blok ma się wycofać.
    with pytest.raises(ValueError, match="Brak wpisu dziennika"):
        with transakcja(conn):
            conn.execute(
                "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
                ("Firma testowa", "2027-01-01", "2027-01-02T10:00:00.000Z"),
            )
            zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == (1,)
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM ustawienie WHERE klucz = 'firma.nazwa'").fetchone() == (0,)


def test_wpis_w_bloku_zewnetrznym_liczy_sie_dla_zapisu_w_zagniezdzonym(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    with transakcja(conn):
        _wpis_dziennika(conn, POLECENIE)
        with transakcja(conn):
            zapisany = zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)

    assert (katalog / zapisany.klucz).read_bytes() == PLIK.tresc
    assert pliki_oczekujace(conn, POLECENIE) == ()


def test_wycofany_blok_z_wpisem_przed_zapisem_nie_zostawia_nic(conn: sqlite3.Connection, tmp_path: Path) -> None:
    katalog = tmp_path / "pliki"
    with pytest.raises(RuntimeError):
        with transakcja(conn):
            _wpis_dziennika(conn, POLECENIE)
            zapisz_plik(conn, PLIK, katalog, id_polecenia=POLECENIE, teraz=TERAZ)
            raise RuntimeError("błąd po zapisie")

    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM plik").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)
    assert not katalog.exists()

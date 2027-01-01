import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.silnik.dziennik import wpisy_polecenia, wpisy_wiersza, zapisz
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ID_A = "a" * 32
ID_B = "b" * 32


@dataclass(frozen=True, slots=True)
class _Stan:
    status: str
    kwota: Decimal


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "dziennik.sqlite")
    yield polaczenie
    polaczenie.close()


def test_zapis_bez_id_polecenia_to_blad_programu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn, id_polecenia=None)
    with transakcja(conn):
        with pytest.raises(ValueError):
            zapisz(k, "dodanie", "wysylka", 1, None, _Stan("nowa", Decimal("10.00")))


def test_wycofana_transakcja_nie_zostawia_wpisu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn, id_polecenia=ID_A)
    with pytest.raises(ValueError):
        with transakcja(conn):
            zapisz(k, "dodanie", "wysylka", 1, None, _Stan("nowa", Decimal("10.00")))
            raise ValueError("awaria")
    assert wpisy_polecenia(conn, ID_A) == ()


def test_dwa_wpisy_jednego_polecenia_wracaja_w_kolejnosci_zapisu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn, id_polecenia=ID_A)
    with transakcja(conn):
        zapisz(k, "dodanie", "wysylka", 17, None, _Stan("nowa", Decimal("10.00")))
        zapisz(k, "przyjecie", "wysylka", 17, _Stan("nowa", Decimal("10.00")), _Stan("przyjeta", Decimal("10.00")))
    wpisy = wpisy_polecenia(conn, ID_A)
    assert [wpis.operacja for wpis in wpisy] == ["dodanie", "przyjecie"]
    assert wpisy[0].czas.astimezone(UTC) == datetime(2026, 12, 31, 22, 30, tzinfo=UTC)
    assert wpisy[0].wejscie == "CLI"
    assert wpisy[0].osoba == "Osoba testowa"


def test_czas_w_bazie_to_utc_z_milisekundami(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn, id_polecenia=ID_A)
    with transakcja(conn):
        zapisz(k, "dodanie", "wysylka", 17, None, _Stan("nowa", Decimal("10.00")))
    czas: str = conn.execute("SELECT czas FROM dziennik_zdarzen WHERE id_polecenia = ?", (ID_A,)).fetchone()[0]
    assert czas == "2026-12-31T22:30:00.000Z"


def test_wpisy_wiersza_daja_dwa_wpisy_dla_17_w_kolejnosci_zapisu(conn: sqlite3.Connection) -> None:
    k_a = kontekst_testowy(conn, id_polecenia=ID_A)
    k_b = kontekst_testowy(conn, id_polecenia=ID_B)
    with transakcja(conn):
        zapisz(k_a, "wyslij", "wysylka", 17, None, _Stan("przyjeta", Decimal("10.00")))
        zapisz(k_a, "wyslij", "wysylka", 18, None, _Stan("przyjeta", Decimal("20.00")))
    with transakcja(conn):
        zapisz(k_b, "ponow", "wysylka", 17, None, _Stan("odrzucona", Decimal("10.00")))
    wpisy = wpisy_wiersza(conn, "wysylka", 17)
    assert [wpis.operacja for wpis in wpisy] == ["wyslij", "ponow"]
    assert [wpis.id_polecenia for wpis in wpisy] == [ID_A, ID_B]
    assert wpisy[0].po_json == '{"status": "przyjeta", "kwota": "10.00"}'
    assert wpisy[1].po_json == '{"status": "odrzucona", "kwota": "10.00"}'


def test_ten_sam_numer_w_innej_tabeli_nie_wchodzi(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn, id_polecenia=ID_A)
    with transakcja(conn):
        zapisz(k, "wyslij", "wysylka", 17, None, _Stan("przyjeta", Decimal("10.00")))
        zapisz(k, "wyslij", "faktura", 17, None, _Stan("wystawiona", Decimal("10.00")))
    wpisy = wpisy_wiersza(conn, "wysylka", 17)
    assert [wpis.tabela for wpis in wpisy] == ["wysylka"]


def test_nieznany_wiersz_daje_pusta_krotke(conn: sqlite3.Connection) -> None:
    assert wpisy_wiersza(conn, "wysylka", 999) == ()

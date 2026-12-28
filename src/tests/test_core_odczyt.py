"""Kontrakt `core.odczyt`: pamięć odczytu działa tylko w bloku i tylko dopóki baza się nie zmieniła.

Testy sprawdzają skutki: po zapisie, po wycofaniu i poza blokiem wynik ma być taki, jaki zwróciłby świeży
odczyt bazy, a licznik wywołań pokazuje, kiedy wynik wzięto z pamięci.
"""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db, odczyt
from eliczydlo.core.transakcja import transakcja


@pytest.fixture()
def conn(tmp_path) -> sqlite3.Connection:
    c = db.polacz(tmp_path / "odczyt.db")
    c.execute("CREATE TABLE t (x INTEGER)")
    return c


class _Licznik:
    """Liczy wywołania odczytu, żeby było widać, czy wynik przyszedł z pamięci."""

    def __init__(self, conn: sqlite3.Connection, sql: str = "SELECT COUNT(*) FROM t") -> None:
        self._conn = conn
        self._sql = sql
        self.wywolania = 0

    def __call__(self) -> int:
        self.wywolania += 1
        return int(self._conn.execute(self._sql).fetchone()[0])


def _ile(conn: sqlite3.Connection, licz: _Licznik) -> int:
    return odczyt.raz(("liczba_wierszy", id(conn)), licz)


def test_dwa_odczyty_w_bloku_licza_raz(conn):
    licz = _Licznik(conn)

    with odczyt.jeden_odczyt(conn):
        assert _ile(conn, licz) == 0
        assert _ile(conn, licz) == 0

    assert licz.wywolania == 1


def test_odczyt_w_transakcji_bez_zapisu_nie_bierze_wyniku_sprzed_bloku_transakcji(conn):
    licz = _Licznik(conn)

    with odczyt.jeden_odczyt(conn):
        assert _ile(conn, licz) == 0
        with transakcja(conn):
            assert _ile(conn, licz) == 0

    assert licz.wywolania == 2


def test_po_zapisie_w_transakcji_odczyt_widzi_zmiane_i_nic_nie_pamieta(conn):
    licz = _Licznik(conn)

    with odczyt.jeden_odczyt(conn):
        assert _ile(conn, licz) == 0
        with transakcja(conn):
            conn.execute("INSERT INTO t VALUES (1)")
        assert _ile(conn, licz) == 1
        assert _ile(conn, licz) == 1

    # Pierwszy odczyt z pamięci, dwa kolejne po zapisie idą do bazy.
    assert licz.wywolania == 3


def test_wycofanie_nie_zostawia_wyniku_z_wnetrza_transakcji(conn):
    licz = _Licznik(conn)

    with odczyt.jeden_odczyt(conn):
        with pytest.raises(RuntimeError):
            with transakcja(conn):
                conn.execute("INSERT INTO t VALUES (1)")
                assert _ile(conn, licz) == 1
                raise RuntimeError("awaria w połowie")
        assert _ile(conn, licz) == 0


def test_zmiana_kwoty_po_zatwierdzeniu_transakcji_jest_widoczna_w_bloku(conn):
    conn.execute("INSERT INTO t VALUES (100)")
    licz = _Licznik(conn, "SELECT x FROM t")

    with odczyt.jeden_odczyt(conn):
        assert odczyt.raz(("kwota", id(conn)), licz) == 100
        with transakcja(conn):
            conn.execute("UPDATE t SET x = 250")
        assert odczyt.raz(("kwota", id(conn)), licz) == 250


def test_wycofana_zmiana_kwoty_wraca_do_wartosci_sprzed_transakcji(conn):
    conn.execute("INSERT INTO t VALUES (100)")
    licz = _Licznik(conn, "SELECT x FROM t")

    with odczyt.jeden_odczyt(conn):
        assert odczyt.raz(("kwota", id(conn)), licz) == 100
        with pytest.raises(RuntimeError):
            with transakcja(conn):
                conn.execute("UPDATE t SET x = 250")
                assert odczyt.raz(("kwota", id(conn)), licz) == 250
                raise RuntimeError("wycofanie")
        assert odczyt.raz(("kwota", id(conn)), licz) == 100


def test_poza_blokiem_kazdy_odczyt_idzie_do_bazy(conn):
    licz = _Licznik(conn)

    assert _ile(conn, licz) == 0
    assert _ile(conn, licz) == 0

    assert licz.wywolania == 2


def test_zagniezdzony_blok_tego_samego_polaczenia_korzysta_z_zewnetrznego(conn):
    licz = _Licznik(conn)

    with odczyt.jeden_odczyt(conn):
        assert _ile(conn, licz) == 0
        with odczyt.jeden_odczyt(conn):
            assert _ile(conn, licz) == 0

    assert licz.wywolania == 1


def test_inne_polaczenie_bez_wlasnego_bloku_liczy_za_kazdym_razem(conn, tmp_path):
    drugie = db.polacz(tmp_path / "odczyt.db")
    licz = _Licznik(drugie)

    with odczyt.jeden_odczyt(conn):
        assert odczyt.raz(("x", id(drugie)), licz) == 0
        assert odczyt.raz(("x", id(drugie)), licz) == 0

    assert licz.wywolania == 2
    drugie.close()


def test_drugie_polaczenie_dostaje_wlasny_wynik(conn, tmp_path):
    drugie = db.polacz(tmp_path / "odczyt.db")
    licz_pierwsze = _Licznik(conn)
    licz_drugie = _Licznik(drugie)

    with odczyt.jeden_odczyt(conn):
        assert _ile(conn, licz_pierwsze) == 0
        with odczyt.jeden_odczyt(drugie):
            drugie.execute("INSERT INTO t VALUES (1)")
            assert _ile(drugie, licz_drugie) == 1
        # Po wyjściu z bloku drugiego połączenia blok pierwszego znowu korzysta z własnej pamięci.
        assert _ile(conn, licz_pierwsze) == 0

    assert licz_pierwsze.wywolania == 1
    drugie.close()


def test_wyjatek_z_bloku_wraca_ten_sam_obiekt_bez_drugiego_wywolania(conn):
    blad = RuntimeError("brak danych")
    wywolania = 0

    def _licz() -> int:
        nonlocal wywolania
        wywolania += 1
        raise blad

    with odczyt.jeden_odczyt(conn):
        with pytest.raises(RuntimeError) as pierwszy:
            odczyt.raz(("awaria", id(conn)), _licz)
        with pytest.raises(RuntimeError) as drugi:
            odczyt.raz(("awaria", id(conn)), _licz)

    assert pierwszy.value is blad
    assert drugi.value is blad
    assert wywolania == 1

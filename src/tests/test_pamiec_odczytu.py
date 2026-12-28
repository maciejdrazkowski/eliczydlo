"""Pamięć odczytu na jedno wywołanie: czyta raz w bloku, poza blokiem zawsze z bazy, po wyjątku czyści się."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core import pamiec_odczytu
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import oznacz_podmiot, oznacz_profil_vat


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "pamiec.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapytania_do_profili(conn, wywolanie) -> int:
    zapytania: list[str] = []
    conn.set_trace_callback(zapytania.append)
    try:
        wywolanie()
    finally:
        conn.set_trace_callback(None)
    return sum(1 for zapytanie in zapytania if "profil_podatkowy" in zapytanie)


def test_w_bloku_drugi_odczyt_nie_pyta_bazy(conn):
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1))

    with pamiec_odczytu.na_wywolanie():
        pierwszy = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))
        drugi = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))

    assert pierwszy == 1
    assert drugi == 0


def test_poza_blokiem_kazdy_odczyt_idzie_do_bazy(conn):
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1))

    pierwszy = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))
    drugi = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))

    assert pierwszy == 1
    assert drugi == 1


def test_po_wyjsciu_z_bloku_zapis_profilu_widac_od_razu(conn):
    """Zapis po bloku jest widoczny od razu: pamięć żyje tylko w bloku, więc nie zasłania nowego stanu bazy."""
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 5, 31))
    with pamiec_odczytu.na_wywolanie():
        przed = podatki_profil.lista(conn)

    oznacz_profil_vat(conn, status_vat="zwolniony", obowiazuje_od=date(2026, 6, 1))

    po = podatki_profil.lista(conn)
    assert len(przed) == 1
    assert len(po) == 2
    assert po[0].status_vat == "zwolniony"


def test_wyjatek_w_bloku_czysci_pamiec(conn):
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1))

    with pytest.raises(RuntimeError, match="przerwane"):
        with pamiec_odczytu.na_wywolanie():
            podatki_profil.lista(conn)
            raise RuntimeError("przerwane")

    poza = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))
    assert poza == 1


def test_wyjatek_nie_zostawia_pamieci_dla_nastepnego_bloku(conn):
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1))
    with pytest.raises(RuntimeError):
        with pamiec_odczytu.na_wywolanie():
            podatki_profil.lista(conn)
            raise RuntimeError("przerwane")

    with pamiec_odczytu.na_wywolanie():
        nowy = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))

    assert nowy == 1


def test_zagniezdzony_blok_uzywa_pamieci_zewnetrznej(conn):
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=date(2026, 1, 1))

    with pamiec_odczytu.na_wywolanie():
        podatki_profil.lista(conn)
        with pamiec_odczytu.na_wywolanie():
            wewnatrz = _zapytania_do_profili(conn, lambda: podatki_profil.lista(conn))

    assert wewnatrz == 0


def test_raz_liczy_wartosc_raz_na_klucz_i_polaczenie():
    wywolania: list[str] = []

    class _Polaczenie:
        pass

    a, b = _Polaczenie(), _Polaczenie()

    def czytaj(nazwa: str):
        return lambda: (wywolania.append(nazwa), nazwa)[1]

    with pamiec_odczytu.na_wywolanie():
        assert pamiec_odczytu.raz(a, "k", czytaj("a-k")) == "a-k"
        assert pamiec_odczytu.raz(a, "k", czytaj("a-k-drugi")) == "a-k"
        assert pamiec_odczytu.raz(b, "k", czytaj("b-k")) == "b-k"

    assert wywolania == ["a-k", "b-k"]

"""Migracja 0237: znacznik niepełnosprawności i wybór ZFŚS na wniosek. Sprawdzamy to, co baza pilnuje sama:
stopnie z orzeczenia, okna dat bez nakładania i jeden wiersz wyboru funduszu."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot
from tests.test_place_pfron_zfss import _cfg, _pracownik


@pytest.fixture
def baza(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def osoba(tmp_path, baza, kontekst):
    cfg = _cfg(tmp_path, forma="sp_zoo")
    _pracownik(cfg, baza, kontekst, 1)
    return int(baza.execute("SELECT id FROM ubezpieczony LIMIT 1").fetchone()[0])


def _wstaw(baza: sqlite3.Connection, osoba_id: int, *, stopien="lekki", od="2026-01-01", do=None, podstawa="orz. 1"):
    baza.execute(
        "INSERT INTO znacznik_niepelnosprawnosci (ubezpieczony_id, stopien, od, do, podstawa) VALUES (?, ?, ?, ?, ?)",
        (osoba_id, stopien, od, do, podstawa),
    )


def test_stopien_spoza_orzeczenia_odrzucony(baza, osoba):
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(baza, osoba, stopien="0")


def test_koniec_przed_poczatkiem_odrzucony(baza, osoba):
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(baza, osoba, od="2026-06-01", do="2026-05-31")


def test_bez_podstawy_odrzucony(baza, osoba):
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(baza, osoba, podstawa="   ")


def test_nakladajace_sie_okna_odrzucone(baza, osoba):
    _wstaw(baza, osoba, od="2026-01-01", do="2026-06-30")
    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(baza, osoba, od="2026-06-30", do=None)


def test_nastepne_okno_po_koncu_przyjete(baza, osoba):
    _wstaw(baza, osoba, od="2026-01-01", do="2026-06-30")
    _wstaw(baza, osoba, stopien="znaczny", od="2026-07-01", do=None)
    liczba = baza.execute("SELECT COUNT(*) FROM znacznik_niepelnosprawnosci").fetchone()[0]
    assert liczba == 2


def test_entity_id_z_podmiotu(baza, osoba):
    _wstaw(baza, osoba)
    podmiot = baza.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    wpis = baza.execute("SELECT entity_id FROM znacznik_niepelnosprawnosci").fetchone()[0]
    assert wpis == podmiot


def test_wybor_zfss_jeden_wiersz(baza):
    baza.execute("INSERT INTO zfss_fundusz (id, dobrowolny) VALUES (1, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        baza.execute("INSERT INTO zfss_fundusz (id, dobrowolny) VALUES (2, 0)")

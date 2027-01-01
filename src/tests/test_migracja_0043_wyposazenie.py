"""Migracja 0043 — ewidencja wyposażenia: bieg na świeżej bazie, bieg na
bazie z danymi sprzed migracji oraz blokady schematu, które ta migracja
zakłada.

Każda blokada ma tu test, który ją NARUSZA i sprawdza, że baza odmawia —
bo blokada bez takiego testu jest deklaracją, a nie więzem. Wszystko na
`tmp_path`, nigdy na bazie produkcyjnej.
"""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

#: Ostatnia migracja przed tą, którą ten plik bada.
POPRZEDNIA = "0041_faktura_korygujaca"
BADANA = "0043_wyposazenie"


def _katalog_do(numer: str, tmp_path):
    """Kopia katalogu migracji obcięta do `numer` włącznie."""
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem <= numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _baza_swieza(tmp_path) -> sqlite3.Connection:
    conn = db.polacz(tmp_path / "swieza.db")
    db.migruj(conn)
    return conn


_OK = {
    "lp": 1,
    "data_nabycia": "2026-09-10",
    "data_przyjecia": "2026-09-12",
    "numer_dowodu_zakupu": "FV 17/09/2026",
    "nazwa": "Monitor 27 cali",
    "cena_nabycia": "899.00",
}


def _wstaw(conn: sqlite3.Connection, **zmiany: object) -> None:
    pola = {**_OK, **zmiany}
    kolumny = ", ".join(pola)
    miejsca = ", ".join("?" for _ in pola)
    conn.execute(
        f"INSERT INTO wyposazenie ({kolumny}) VALUES ({miejsca})", tuple(pola.values())
    )


def test_migracja_na_swiezej_bazie_zaklada_tabele(tmp_path) -> None:
    conn = _baza_swieza(tmp_path)

    kolumny = {w[1] for w in conn.execute("PRAGMA table_info(wyposazenie)")}
    assert {
        "lp",
        "data_nabycia",
        "data_przyjecia",
        "numer_dowodu_zakupu",
        "nazwa",
        "cena_nabycia",
        "data_likwidacji",
        "przyczyna_likwidacji",
        "entity_id",
    } <= kolumny
    assert BADANA in db.zastosowane_migracje(conn)


def test_migracja_na_bazie_z_danymi_nie_rusza_istniejacych_wierszy(tmp_path) -> None:
    conn = db.polacz(tmp_path / "przed.db")
    zastosowane = db.migruj(conn, _katalog_do(POPRZEDNIA, tmp_path))
    assert BADANA not in zastosowane
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'ZUS DRA', '2026-09-01', 'przyjete', 'recznie')"
    )
    conn.commit()

    nowe = db.migruj(conn, _katalog_do(BADANA, tmp_path))

    assert BADANA in nowe
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM wyposazenie").fetchone()[0] == 0


def test_poprawny_wiersz_przechodzi_a_entity_id_dopisuje_wyzwalacz(tmp_path) -> None:
    conn = _baza_swieza(tmp_path)
    oznacz_podmiot(conn)

    _wstaw(conn)
    conn.commit()

    assert (
        conn.execute("SELECT entity_id, data_likwidacji FROM wyposazenie").fetchone()
        == (NIP_TESTOWY, None)
    )


@pytest.mark.parametrize(
    ("zmiany", "powod"),
    [
        ({"data_nabycia": None}, "brak daty nabycia"),
        ({"data_przyjecia": None}, "brak daty przyjęcia"),
        ({"numer_dowodu_zakupu": None}, "brak numeru dowodu"),
        ({"nazwa": None}, "brak nazwy"),
        ({"cena_nabycia": None}, "brak ceny"),
        ({"data_nabycia": "10.09.2026"}, "zły format daty nabycia"),
        ({"data_przyjecia": "2026-09-31"}, "data nieistniejąca, późniejsza niż nabycie"),
        (
            {"data_nabycia": "2026-09-12", "data_przyjecia": "2026-09-10"},
            "przyjęcie przed nabyciem",
        ),
        ({"numer_dowodu_zakupu": "  "}, "pusty dowód"),
        ({"nazwa": ""}, "pusta nazwa"),
        ({"cena_nabycia": "0.00"}, "cena zerowa"),
        ({"cena_nabycia": "-5.00"}, "cena ujemna"),
        ({"cena_nabycia": "899"}, "cena bez groszy"),
        ({"cena_nabycia": "abc.de"}, "cena nie liczba"),
        ({"cena_nabycia": "1.2.34"}, "dwie kropki"),
        ({"cena_nabycia": "1.234"}, "trzy miejsca po kropce"),
        ({"cena_nabycia": ".50"}, "bez części całkowitej"),
        ({"cena_nabycia": "."}, "sama kropka"),
        ({"cena_nabycia": ""}, "pusta cena"),
        ({"lp": 0}, "lp poniżej 1"),
        ({"data_likwidacji": "2026-10-01"}, "data likwidacji bez przyczyny"),
        ({"przyczyna_likwidacji": "zepsuty"}, "przyczyna likwidacji bez daty"),
        (
            {"data_likwidacji": "2026-09-01", "przyczyna_likwidacji": "zepsuty"},
            "likwidacja przed przyjęciem",
        ),
    ],
)
def test_baza_odmawia_wiersza_naruszajacego_blokade(tmp_path, zmiany, powod) -> None:
    conn = _baza_swieza(tmp_path)

    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(conn, **zmiany)

    assert conn.execute("SELECT COUNT(*) FROM wyposazenie").fetchone()[0] == 0, powod


def test_baza_odmawia_powtorzonej_liczby_porzadkowej(tmp_path) -> None:
    conn = _baza_swieza(tmp_path)
    _wstaw(conn)

    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(conn, nazwa="Klawiatura")


def test_likwidacja_z_data_i_przyczyna_przechodzi(tmp_path) -> None:
    conn = _baza_swieza(tmp_path)

    _wstaw(conn, data_likwidacji="2026-10-01", przyczyna_likwidacji="uszkodzony")

    assert conn.execute(
        "SELECT data_likwidacji, przyczyna_likwidacji FROM wyposazenie"
    ).fetchone() == ("2026-10-01", "uszkodzony")

"""Migracja 0284 przebudowuje `wplata`, żeby CHECK na `rodzaj` przyjął `zaliczka_pit8ar`.

Wpłaty zapisane przed migracją przechodzą z tym samym `id`, datą, okresem, kwotą (tekst), uwagami i
czasem wpisu, także te z rodzajami, które migracja dopisuje w CHECK (`zaliczka_pit4`,
`doplata_z_zeznania`, `skladki_spoleczne_wlasciciela`). Nowy rodzaj przechodzi, a nieznany jest odrzucany.
Kwoty w testie są fikcyjne."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db

BADANA = "0284_wplata_zaliczka_pit8ar"

_WIERSZE_PRZED_MIGRACJA = (
    ("zaliczka_pit4", "2026-12-20", "2026-12", "291,00", "PIT-4 grudzień"),
    ("skladki_zus_platnika", "2027-01-15", "2026-12", "4085,67", None),
    ("doplata_z_zeznania", "2027-04-30", "2026-12", "1234,56", None),
    ("skladki_spoleczne_wlasciciela", "2027-01-15", "2026-12", "300,00", None),
)

_ZAPYTANIE_WIERSZY = (
    "SELECT id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono, entity_id FROM wplata ORDER BY id"
)


def test_migracja_0284_zachowuje_wplaty_i_dopuszcza_zaliczke_pit8ar(tmp_path):
    katalog = tmp_path / "przed0284"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != BADANA:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0284.db")
    db.migruj(conn, katalog=katalog)
    for rodzaj, data_wplaty, okres, kwota, uwagi in _WIERSZE_PRZED_MIGRACJA:
        conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, uwagi) VALUES (?, ?, ?, ?, ?)",
            (rodzaj, data_wplaty, okres, kwota, uwagi),
        )
    conn.commit()
    przed = conn.execute(_ZAPYTANIE_WIERSZY).fetchall()
    assert len(przed) == len(_WIERSZE_PRZED_MIGRACJA)

    zastosowane = db.migruj(conn)

    assert zastosowane == [BADANA]
    assert conn.execute(_ZAPYTANIE_WIERSZY).fetchall() == przed

    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('zaliczka_pit8ar', '2027-01-20', '2026-12', '24,00')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('nieznany', '2027-01-20', '2026-12', '24,00')"
        )


def test_migracja_0284_odtwarza_indeksy_i_wyzwalacz_wplaty(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    db.migruj(conn)
    indeksy = {
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'wplata'")
    }
    assert {
        "idx_wplata_rodzaj_data",
        "idx_wplata_rodzaj_okres",
        "uq_wplata_wyciag_pozycja",
        "idx_wplata_dokument",
    } <= indeksy
    wyzwalacze = {
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'wplata'")
    }
    assert wyzwalacze == {"trg_wplata_entity_id"}

"""Migracje 0495 i 0496 na bazie z danymi sprzed nich.

0495: wiersz 311 z wyrównaniem dostaje `wniosek_id` wniosku własnej umowy. Wiersz bez pasującego wniosku zostaje NULL.
0496: przebudowa `nkup_dra` zachowuje wiersze, klucze obce, wyzwalacze i indeks `roznica_id`; zdejmuje UNIQUE na
`dra_okres`, więc po migracji dwa nkup mogą wskazywać tę samą DRA. Porównanie przed i po jest w tym samym teście.

Dane są stałe i tekstowe, bez liczb do liczenia ręcznego.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot


def _katalog_przed_0495(tmp_path: Path) -> Path:
    """Katalog z migracjami sprzed 0495: pozostałe pliki z `db.dostepne_migracje()` zostają poza nim."""
    katalog = tmp_path / "migracje_przed_0495"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0495":
            shutil.copy(plik, katalog / plik.name)
    return katalog


@pytest.fixture
def baza_przed_0495(tmp_path):
    conn = db.polacz(tmp_path / "przed0495.db")
    db.migruj(conn, katalog=_katalog_przed_0495(tmp_path))
    oznacz_podmiot(conn)
    yield conn
    conn.close()


def _umowa(conn, pesel: str) -> int:
    ubezpieczony = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Anna', 'Testowa', ?, 'pracownik')",
        (pesel,),
    ).lastrowid
    return conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kup, kod_tytulu) "
        "VALUES (?, 'umowa_o_prace', '2026-01-01', 'podstawowe', '011000')",
        (ubezpieczony,),
    ).lastrowid


def test_0495_wyrownanie_dostaje_wniosek_swojej_umowy(baza_przed_0495):
    """Przed 0495: wniosek za grudzień 2026 na umowie A (poród 20.11.2025) i wiersz 311 z wyrównaniem na tej samej
    umowie. Drugi wiersz ma inną datę porodu, więc nie ma dla niego wniosku i po migracji zostaje z `wniosek_id` NULL.
    Po 0495 wiersz z wyrównaniem wskazuje wniosek A, a obcy wiersz NULL."""
    conn = baza_przed_0495
    umowa_a = _umowa(conn, "85122000011")
    wniosek = conn.execute(
        "INSERT INTO wniosek_wyrownania_macierzynskiego (umowa_placowa_id, data_porodu, miesiac_naleznosci) "
        "VALUES (?, '2025-11-20', '2026-12')",
        (umowa_a,),
    ).lastrowid
    wiersz_z_wnioskiem = conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, "
        "data_porodu, wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci) "
        "VALUES (?, '2026-11', '311', '2026-11-01', '2026-11-10', '2025-11-20', '798.18', '2026-12')",
        (umowa_a,),
    ).lastrowid
    wiersz_obcy = conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, "
        "data_porodu, wyrownanie_macierzynskiego, wyrownanie_miesiac_naleznosci) "
        "VALUES (?, '2026-11', '311', '2026-11-15', '2026-11-16', '2024-01-01', '10.00', '2026-12')",
        (umowa_a,),
    ).lastrowid
    conn.commit()

    db.migruj(conn)

    wynik = dict(conn.execute("SELECT id, wniosek_id FROM nieobecnosc_zus_rsa").fetchall())
    assert wynik == {wiersz_z_wnioskiem: wniosek, wiersz_obcy: None}


def _stan_nkup(conn) -> dict:
    """Wiersze, klucze obce, indeksy i wyzwalacze `nkup_dra` oraz klucz obcy `odwrocenie_nkup` na nią."""
    return {
        "wiersze": conn.execute(
            "SELECT roznica_id, dra_okres, entity_id FROM nkup_dra ORDER BY roznica_id"
        ).fetchall(),
        "klucze_obce": [
            (wiersz[2], wiersz[3], wiersz[4], wiersz[6])
            for wiersz in conn.execute("PRAGMA foreign_key_list(nkup_dra)").fetchall()
        ],
        "klucz_odwrocenia": sorted(
            (wiersz[2], wiersz[3], wiersz[4])
            for wiersz in conn.execute("PRAGMA foreign_key_list(odwrocenie_nkup)").fetchall()
        ),
        "wyzwalacze": sorted(
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'nkup_dra'")
        ),
        "indeksy_dra": sorted(
            (wiersz[1], bool(wiersz[2]))
            for wiersz in conn.execute("PRAGMA index_list(nkup_dra)").fetchall()
            if conn.execute(f"PRAGMA index_info('{wiersz[1]}')").fetchall()[0][2] == "dra_okres"
        ),
    }


def _nkup(conn, okres_id: int, kwota: int, dra_okres: str | None) -> int:
    """Różnica rodzaju `nkup` i, gdy podano okres DRA, jej wiersz `nkup_dra`. Zwraca id różnicy."""
    roznica = conn.execute(
        "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna) "
        "VALUES (?, '2026-12-31', 'nkup', ?, 'nkup składek płatnika', 'art. 15 ust. 4h CIT')",
        (okres_id, kwota),
    ).lastrowid
    if dra_okres is not None:
        conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, ?)", (roznica, dra_okres))
    return roznica


def test_0496_przebudowa_nkup_zachowuje_wiersze_klucze_indeksy_i_wyzwalacze(baza_przed_0495):
    """Przed 0496: dwa nkup za DRA 2026-12 nie wchodzą (UNIQUE na `dra_okres`), a jeden nkup z odwróceniem jest
    w bazie. Po migracji wiersze, klucze obce, wyzwalacze i odwrocenie są takie same, UNIQUE na `dra_okres` zniknęło,
    a drugi nkup za tę samą DRA przechodzi. Wyzwalacz rodzaju nkup nadal odrzuca cudzy rodzaj."""
    conn = baza_przed_0495
    okres = conn.execute(
        "INSERT INTO okres_obrotowy (nazwa, data_od, data_do) VALUES ('2026', '2026-01-01', '2026-12-31')"
    ).lastrowid
    nkup_1 = _nkup(conn, okres, 176970, "2026-12")
    odwrocenie = conn.execute(
        "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna) "
        "VALUES (?, '2026-12-31', 'koszt_podatkowy_spoza_ksiag', 176970, 'odwrócenie nkup', 'art. 16 ust. 1 pkt 57a CIT')",
        (okres,),
    ).lastrowid
    conn.execute("INSERT INTO odwrocenie_nkup (roznica_id, nkup_roznica_id) VALUES (?, ?)", (odwrocenie, nkup_1))
    nkup_2 = _nkup(conn, okres, 52800, None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, '2026-12')", (nkup_2,))
    conn.commit()
    przed = _stan_nkup(conn)

    db.migruj(conn)

    po = _stan_nkup(conn)
    assert po["wiersze"] == przed["wiersze"]
    assert [(wiersz[0], wiersz[1]) for wiersz in po["wiersze"]] == [(nkup_1, "2026-12")]
    assert po["klucze_obce"] == przed["klucze_obce"]
    assert po["klucz_odwrocenia"] == przed["klucz_odwrocenia"] == [
        ("nkup_dra", "nkup_roznica_id", "roznica_id"),
        ("roznica_podatkowa", "roznica_id", "id"),
    ]
    assert po["wyzwalacze"] == przed["wyzwalacze"] == ["trg_nkup_dra_entity_id", "trg_nkup_dra_rodzaj_insert"]
    assert przed["indeksy_dra"] == [("sqlite_autoindex_nkup_dra_1", True)]
    assert po["indeksy_dra"] == [("idx_nkup_dra_okres", False)]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, '2026-12')", (nkup_2,))
    assert conn.execute("SELECT COUNT(*) FROM nkup_dra WHERE dra_okres = '2026-12'").fetchone()[0] == 2
    obcy = conn.execute(
        "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna) "
        "VALUES (?, '2026-12-31', 'koszt_podatkowy_spoza_ksiag', 100, 'nie nkup', 'art. 16 ust. 1 pkt 57a CIT')",
        (okres,),
    ).lastrowid
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, '2026-12')", (obcy,))

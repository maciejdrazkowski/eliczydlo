"""Migracja 0523: `ekwiwalent_urlopu_listy.dni` przechodzi w `godziny` (dni × norma dobowa, art. 154² § 2 KP).

Norma dobowa to 7 godzin przy stopniu niepełnosprawności 2 lub 3 w miesiącu listy, inaczej 8. Stopień bierze się
z historii statusu obowiązującej w miesiącu listy. Gdy historia istnieje, ale żaden wpis nie obowiązuje w tym
miesiącu, norma to 8. Bez historii stopień bierze się z karty osoby. Kwota, współczynnik i podstawa się nie zmieniają.
"""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.conftest import oznacz_podmiot
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_STUDENTKA, PESEL_ZLECENIUSZ

NOWA = "0523_ekwiwalent_urlopu_godziny"


def _baza_przed_0523(tmp_path: Path) -> sqlite3.Connection:
    """Baza z migracjami sprzed 0523: tabela `ekwiwalent_urlopu_listy` ma jeszcze kolumnę `dni`."""
    katalog = tmp_path / "przed0523"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < NOWA:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0523.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    return conn


def _osoba(conn: sqlite3.Connection, pesel: str, stopien: str) -> int:
    """Wstawia osobę z kartą o zadanym stopniu. Wyzwalacz zakłada wpis historii od 0001-01-01."""
    return conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola, stopien_niepelnosprawnosci) "
        "VALUES ('Osoba', 'Testowa', ?, 'pracownik', ?)",
        (pesel, stopien),
    ).lastrowid


def _umowa(conn: sqlite3.Connection, ubezpieczony_id: int) -> int:
    return conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, wynagradzany, kod_tytulu, kup, "
        "pit2, ppk, wymiar_etatu) "
        "VALUES (?, 'umowa_o_prace', '2026-01-01', 1, '011000', 'podstawowe', 0, 'nie_uczestniczy', '1/1')",
        (ubezpieczony_id,),
    ).lastrowid


def _lista(conn: sqlite3.Connection, miesiac: str) -> int:
    return conn.execute(
        "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, status, nieobecnosci) "
        "VALUES (?, ?, 'roboczy', 'brak')",
        (miesiac, f"{miesiac}-10"),
    ).lastrowid


def _ekwiwalent(conn: sqlite3.Connection, lista_id: int, umowa_id: int, dni: int) -> None:
    conn.execute(
        "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, dni, podstawa_miesieczna, "
        "wspolczynnik, kwota) VALUES (?, ?, ?, '6000.00', '20.9200000000', '1434.03')",
        (lista_id, umowa_id, dni),
    )


def _ekwiwalent_godziny(conn: sqlite3.Connection, lista_id: int, umowa_id: int, godziny: int) -> None:
    """Wpis w schemacie po migracji 0523, czyli z kolumną `godziny` zamiast `dni`."""
    conn.execute(
        "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, "
        "wspolczynnik, kwota) VALUES (?, ?, ?, '6000.00', '20.9200000000', '1434.03')",
        (lista_id, umowa_id, godziny),
    )


def _historia_od(conn: sqlite3.Connection, ubezpieczony_id: int, od_dnia: str, stopien: str) -> None:
    conn.execute(
        "INSERT INTO ubezpieczony_status_historia (ubezpieczony_id, od_dnia, prawo_emerytury_renty, "
        "stopien_niepelnosprawnosci) VALUES (?, ?, '0', ?)",
        (ubezpieczony_id, od_dnia, stopien),
    )


def _wiersze(conn: sqlite3.Connection, kolumna: str) -> list[tuple]:
    return conn.execute(
        f"SELECT lista_plac_id, umowa_placowa_id, {kolumna}, podstawa_miesieczna, wspolczynnik, kwota "
        "FROM ekwiwalent_urlopu_listy ORDER BY id"
    ).fetchall()


def test_dni_przechodza_na_godziny_wedlug_normy_z_historii_i_karty(tmp_path):
    conn = _baza_przed_0523(tmp_path)

    # Osoba A: historia tylko od 2026-06-01 (stopień 3), więc za marzec żaden wpis nie obowiązuje: norma 8.
    a = _osoba(conn, PESEL_PRACOWNIK, "0")
    conn.execute("DELETE FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ?", (a,))
    _historia_od(conn, a, "2026-06-01", "3")
    # Osoba B: bez historii, więc stopień z karty (2): norma 7.
    b = _osoba(conn, PESEL_ZLECENIUSZ, "2")
    conn.execute("DELETE FROM ubezpieczony_status_historia WHERE ubezpieczony_id = ?", (b,))
    # Osoba C: stopień 0 od 0001-01-01, od czerwca 2026 stopień 3: maj norma 8, lipiec norma 7.
    c = _osoba(conn, PESEL_STUDENTKA, "0")
    _historia_od(conn, c, "2026-06-01", "3")

    ua, ub, uc = _umowa(conn, a), _umowa(conn, b), _umowa(conn, c)
    marzec, maj, lipiec = _lista(conn, "2026-03"), _lista(conn, "2026-05"), _lista(conn, "2026-07")
    _ekwiwalent(conn, marzec, ua, 5)
    _ekwiwalent(conn, marzec, ub, 5)
    _ekwiwalent(conn, maj, uc, 5)
    _ekwiwalent(conn, lipiec, uc, 5)
    przed = _wiersze(conn, "dni")
    przed_meta = conn.execute("SELECT id, utworzono, entity_id FROM ekwiwalent_urlopu_listy ORDER BY id").fetchall()

    db.migruj(conn)

    # Te same wiersze o tych samych id, czasie utworzenia i podmiocie: przebudowa niczego nie gubi.
    assert conn.execute("SELECT id, utworzono, entity_id FROM ekwiwalent_urlopu_listy ORDER BY id").fetchall() == przed_meta

    assert [(w[0], w[1], w[2]) for w in _wiersze(conn, "godziny")] == [
        (marzec, ua, 40),  # 5 × 8: historia jest, ale żaden wpis nie obowiązuje w marcu
        (marzec, ub, 35),  # 5 × 7: karta z stopniem 2
        (maj, uc, 40),     # 5 × 8: stopień 0
        (lipiec, uc, 35),  # 5 × 7: od czerwca stopień 3
    ]
    # Kwota, współczynnik i podstawa zostają z wiersza (migracja nie przelicza kwot).
    assert [w[3:] for w in _wiersze(conn, "godziny")] == [w[3:] for w in przed]


def test_migracja_zachowuje_klucze_wyzwalacz_i_unikalnosc(tmp_path):
    conn = _baza_przed_0523(tmp_path)
    umowa = _umowa(conn, _osoba(conn, PESEL_PRACOWNIK, "0"))
    lista = _lista(conn, "2026-03")
    _ekwiwalent(conn, lista, umowa, 5)

    def schemat() -> tuple:
        fk = sorted((r[2], r[3], r[4]) for r in conn.execute("PRAGMA foreign_key_list(ekwiwalent_urlopu_listy)"))
        wyzwalacze = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'ekwiwalent_urlopu_listy'"
        ).fetchall()
        indeksy = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'ekwiwalent_urlopu_listy'"
        ).fetchall()
        return fk, sorted(wyzwalacze), sorted(indeksy)

    przed_schematem = schemat()
    db.migruj(conn)

    assert schemat() == przed_schematem
    fk, _, _ = przed_schematem
    assert ("lista_plac", "lista_plac_id", "id") in fk
    assert ("umowa_placowa", "umowa_placowa_id", "id") in fk

    # UNIQUE (lista_plac_id, umowa_placowa_id) zostaje: druga pozycja tej pary odmawia.
    with pytest.raises(sqlite3.IntegrityError):
        _ekwiwalent_godziny(conn, lista, umowa, 24)

    # Wyzwalacz entity_id działa na przebudowanej tabeli.
    podmiot = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    lista2 = _lista(conn, "2026-04")
    _ekwiwalent_godziny(conn, lista2, umowa, 16)
    assert conn.execute(
        "SELECT entity_id FROM ekwiwalent_urlopu_listy WHERE lista_plac_id = ?", (lista2,)
    ).fetchone() == (podmiot,)


def test_godziny_granice_i_dni_999_po_migracji(tmp_path):
    conn = _baza_przed_0523(tmp_path)
    umowa = _umowa(conn, _osoba(conn, PESEL_PRACOWNIK, "0"))
    _ekwiwalent(conn, _lista(conn, "2026-03"), umowa, 999)
    db.migruj(conn)

    # 999 dni przy normie 8 to 7992 godziny: górna granica nowego CHECK, a dni 999 z dawnego CHECK mieszczą się w niej.
    assert conn.execute("SELECT godziny FROM ekwiwalent_urlopu_listy").fetchone() == (7992,)
    kolumny = {r[1] for r in conn.execute("PRAGMA table_info(ekwiwalent_urlopu_listy)")}
    assert "godziny" in kolumny and "dni" not in kolumny

    lista = _lista(conn, "2026-04")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, "
            "wspolczynnik, kwota) VALUES (?, ?, 7993, '6000.00', '20.9200000000', '1434.03')",
            (lista, umowa),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, godziny, podstawa_miesieczna, "
            "wspolczynnik, kwota) VALUES (?, ?, 0, '6000.00', '20.9200000000', '1434.03')",
            (lista, umowa),
        )


def test_przebudowa_nie_oddaje_numeru_usunietego_wiersza(tmp_path):
    # Usunięty wiersz o najwyższym id nie może oddać swojego numeru: licznik AUTOINCREMENT przechodzi na nową
    # tabelę przed DROP, jak w migracji 0494. Bez tego nowy ekwiwalent dostałby id 3, a nie 4.
    conn = _baza_przed_0523(tmp_path)
    umowa = _umowa(conn, _osoba(conn, PESEL_PRACOWNIK, "0"))
    for miesiac in ("2026-03", "2026-04", "2026-05"):
        _ekwiwalent(conn, _lista(conn, miesiac), umowa, 5)
    assert conn.execute("SELECT MAX(id) FROM ekwiwalent_urlopu_listy").fetchone()[0] == 3
    conn.execute("DELETE FROM ekwiwalent_urlopu_listy WHERE id = 3")
    conn.commit()

    db.migruj(conn)

    _ekwiwalent_godziny(conn, _lista(conn, "2026-07"), umowa, 16)
    assert conn.execute("SELECT MAX(id) FROM ekwiwalent_urlopu_listy").fetchone()[0] == 4

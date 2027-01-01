"""Migracja 0284 przebudowuje `wplata`, żeby CHECK na `rodzaj` przyjął `zaliczka_pit8ar`.

Wpłaty zapisane przed migracją przechodzą z tym samym `id`, datą, okresem, kwotą (tekst), uwagami,
czasem wpisu i powiązaniami (dekret, wpis KPiR, dokument, pozycja wyciągu), także te z rodzajami,
które migracja dopisuje w CHECK (`zaliczka_pit4`, `doplata_z_zeznania`, `skladki_spoleczne_wlasciciela`).
CHECK zachowuje `zaliczka_ryczaltu` z migracji 0252: wpłata ryczałtu nie może wypaść przy przebudowie,
a po niej `zaliczka_pit8ar` przechodzi, a nieznany rodzaj jest odrzucany. Kwoty w testie są fikcyjne."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot

BADANA = "0284_wplata_zaliczka_pit8ar"

_WIERSZE_PRZED_MIGRACJA = (
    ("zaliczka_pit4", "2026-12-20", "2026-12", "291,00", "PIT-4 grudzień"),
    ("skladki_zus_platnika", "2027-01-15", "2026-12", "4085,67", None),
    ("doplata_z_zeznania", "2027-04-30", "2026-12", "1234,56", None),
    ("skladki_spoleczne_wlasciciela", "2027-01-15", "2026-12", "300,00", None),
)

# Kolumny podane jawnie: kolejność w tabeli przebudowanej różni się od kolejności po ALTER-ach.
_ZAPYTANIE_WIERSZY = (
    "SELECT id, rodzaj, data_wplaty, okres, kwota, uwagi, utworzono, entity_id, "
    "wyciag_pozycja_id, pewnosc_uzgodnienia, dokument_id, dekret_id, kpir_wpis_id "
    "FROM wplata ORDER BY id"
)


def _katalog_przed_badana(tmp_path):
    # Migracje o numerze mniejszym niż 0284, w kolejności nazw, jak w wydaniu. Późniejsze (np. 0287)
    # zostają poza tym katalogiem i idą po 0284, tak jak u użytkownika.
    katalog = tmp_path / "przed0284"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < BADANA:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _powiazania_przed_migracja(conn: sqlite3.Connection) -> dict[str, int]:
    """Rodzice powiązań z wpłatą: dokument, pozycja wyciągu i wpis KPiR (wszystkie istnieją).
    Dekret jest fikcyjny: jego tabela wymaga okresu obrotowego, a tu chodzi o samo przepisanie kolumny.
    Wstawiany jest przy wyłączonych kluczach obcych, jak w `test_migracja_0047_0048`."""
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo) VALUES ('inny', 'dane/zalaczniki/przelew.pdf', 'recznie')"
    ).lastrowid
    wyciag_pozycja_id = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji) VALUES ('x', '2026-12-20', '-1234.56', 'x', 'x', 'mt940', 'hash-0284')"
    ).lastrowid
    kpir_wpis_id = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ) "
        "VALUES (2026, 1, '2026-12', '2026-12-20', 'Składka', 'faktura_zakupu')"
    ).lastrowid
    return {"dokument": dokument_id, "wyciag": wyciag_pozycja_id, "kpir": kpir_wpis_id}


def test_migracja_0284_zachowuje_wplaty_i_ich_powiazania(tmp_path):
    katalog = _katalog_przed_badana(tmp_path)
    conn = db.polacz(tmp_path / "przed0284.db")
    db.migruj(conn, katalog=katalog)
    # Podmiot przed wpłatami: wyzwalacz `trg_wplata_entity_id` nadaje każdej wpłacie niepusty `entity_id`,
    # a `utworzono` dostaje jawną, starą wartość (domyślne datetime('now') nie odróżnia przebudowy od kopiowania).
    oznacz_podmiot(conn)
    for i, (rodzaj, data_wplaty, okres, kwota, uwagi) in enumerate(_WIERSZE_PRZED_MIGRACJA):
        conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, uwagi, utworzono) VALUES (?, ?, ?, ?, ?, ?)",
            (rodzaj, data_wplaty, okres, kwota, uwagi, f"2026-12-20 10:15:{i:02d}"),
        )
    powiazania = _powiazania_przed_migracja(conn)
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, uwagi, dokument_id, wyciag_pozycja_id, "
        "pewnosc_uzgodnienia) VALUES ('doplata_z_zeznania', '2027-04-30', '2026-12', '1234,56', 'przelew', ?, ?, 'pewne')",
        (powiazania["dokument"], powiazania["wyciag"]),
    )
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, kpir_wpis_id) "
        "VALUES ('skladki_spoleczne_wlasciciela', '2027-01-15', '2026-12', '300,00', ?)",
        (powiazania["kpir"],),
    )
    # Dekret fikcyjny (patrz `_powiazania_przed_migracja`): klucze obce wyłączone tylko na czas wpisu.
    # PRAGMA nie działa w otwartej transakcji, więc najpierw zatwierdzenie poprzednich wpisów.
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, dekret_id) "
        "VALUES ('zaliczka_pit4', '2026-12-20', '2026-12', '24,00', 4242)"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()
    przed = conn.execute(_ZAPYTANIE_WIERSZY).fetchall()
    assert len(przed) == len(_WIERSZE_PRZED_MIGRACJA) + 3
    assert any(w[11] == 4242 for w in przed)
    assert any(w[10] == powiazania["dokument"] and w[8] == powiazania["wyciag"] for w in przed)
    assert any(w[12] == powiazania["kpir"] for w in przed)
    entity_id_podmiotu = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    assert entity_id_podmiotu != ""
    assert all(w[7] == entity_id_podmiotu for w in przed)
    assert {f"2026-12-20 10:15:{i:02d}" for i in range(len(_WIERSZE_PRZED_MIGRACJA))} <= {w[6] for w in przed}

    zastosowane = db.migruj(conn)

    assert zastosowane == [w for w in (p.stem for p in db.dostepne_migracje()) if w >= BADANA]
    po = conn.execute(_ZAPYTANIE_WIERSZY).fetchall()
    assert po == przed
    assert all(w[7] == entity_id_podmiotu for w in po)
    conn.close()


def test_migracja_0284_dopuszcza_rodzaje_ryczaltu_i_pit8ar_z_powiazaniem(tmp_path):
    # `zaliczka_ryczaltu` (0252) i `zaliczka_pit8ar` (0284) zapisują się po przebudowie z dokumentem
    # i wpisem KPiR. Wpłata ryczałtu z kwotą 24,00 zł i powiązaniem z dokumentem to kwota z zlecenia
    # 200,00 zł × 12 %, wyliczona ręcznie.
    conn = db.polacz(tmp_path / "ryczalt.db")
    db.migruj(conn)
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo) VALUES ('inny', 'dane/zalaczniki/ryczalt.pdf', 'recznie')"
    ).lastrowid
    kpir_wpis_id = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ) "
        "VALUES (2026, 2, '2026-12', '2026-12-20', 'Zlecenie', 'faktura_zakupu')"
    ).lastrowid
    id_ryczaltu = conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, dokument_id) "
        "VALUES ('zaliczka_ryczaltu', '2027-01-20', '2026-12', '24,00', ?)",
        (dokument_id,),
    ).lastrowid
    id_pit8ar = conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota, kpir_wpis_id) "
        "VALUES ('zaliczka_pit8ar', '2027-01-20', '2026-12', '24,00', ?)",
        (kpir_wpis_id,),
    ).lastrowid
    wiersze = {
        w[0]: tuple(w[1:])
        for w in conn.execute(
            "SELECT id, rodzaj, data_wplaty, okres, kwota, dokument_id, kpir_wpis_id FROM wplata"
        ).fetchall()
    }
    assert wiersze[id_ryczaltu] == ("zaliczka_ryczaltu", "2027-01-20", "2026-12", "24,00", dokument_id, None)
    assert wiersze[id_pit8ar] == ("zaliczka_pit8ar", "2027-01-20", "2026-12", "24,00", None, kpir_wpis_id)
    conn.close()


def test_migracja_0284_odrzuca_nieznany_rodzaj(tmp_path):
    conn = db.polacz(tmp_path / "nieznany.db")
    db.migruj(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) VALUES ('nieznany', '2027-01-20', '2026-12', '24,00')"
        )
    conn.close()


def test_migracja_0284_odtwarza_indeksy_i_wyzwalacz_wplaty(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    db.migruj(conn)
    indeksy = {
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'wplata'")
    }
    # `uq_wplata_wyciag_pozycja` z 0284 zastąpiła migracja 0422 (wiele wpłat na pozycję, po jednej na rodzaj i okres).
    assert {
        "idx_wplata_rodzaj_data",
        "idx_wplata_rodzaj_okres",
        "uq_wplata_wyciag_pozycja_rodzaj_okres",
        "idx_wplata_dokument",
    } <= indeksy
    wyzwalacze = {
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'wplata'")
    }
    assert wyzwalacze == {"trg_wplata_entity_id"}

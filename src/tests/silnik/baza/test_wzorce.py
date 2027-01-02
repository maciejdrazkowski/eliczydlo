"""Wzorce wyzwalaczy: każdy przypadek przyjęcia z kontraktu ma tu osobny test."""

from __future__ import annotations

import dataclasses
import sqlite3

import pytest

from eliczydlo.silnik.baza.klasy import Klasa, OpisTabeli
from eliczydlo.silnik.baza.wzorce import wyzwalacze
from tabele_probne import DDL, OPISY

ZAPIS_NIEZMIENNY = "baza.zapis_niezmienny"
JEST_CZYNNY = "baza.jest_czynny"
OKNO_NAKLADA_SIE = "baza.okno_naklada_sie"
CZAS = "2027-01-31T10:00:00.000Z"


def _baza(zamiana: dict[str, OpisTabeli] | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(DDL)
    for tabela, opis in {**OPISY, **(zamiana or {})}.items():
        kolumny = tuple(str(wiersz[1]) for wiersz in conn.execute(f"PRAGMA table_info({tabela})"))
        sql = wyzwalacze(tabela, opis, kolumny)
        if sql:
            conn.executescript(sql)
    return conn


def _decyzja(conn: sqlite3.Connection, osoba_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO probny_decyzja (pozycja, rodzaj, okres, osoba_id, utworzono) "
        "VALUES ('ryczalt', 'zaliczka', '2027-01', ?, ?)",
        (osoba_id, CZAS),
    )


def _okno(conn: sqlite3.Connection, rodzaj: str | None, od: str, do: str) -> None:
    conn.execute(
        'INSERT INTO probny_okno (rodzaj, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        (rodzaj, od, do, CZAS),
    )


def _zatwierdzony_zapis(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO probny_zapis (rok, data_ujecia, opis, rodzaj_zapisu, utworzono) "
        "VALUES (2027, '2027-01-10', 'Sprzedaż', 'pierwotny', ?)",
        (CZAS,),
    )
    conn.execute(
        "INSERT INTO probny_zapis_kwota (zapis_id, kolumna, kwota_gr, utworzono) "
        "VALUES (1, 'przychod', 500, ?)",
        (CZAS,),
    )
    conn.execute("UPDATE probny_zapis SET lp = 1, zatwierdzono = ? WHERE id = 1", (CZAS,))


def test_pozycje_decyzji_nie_zmieniaja_sie_po_wstawieniu() -> None:
    conn = _baza()
    _decyzja(conn)
    conn.execute(
        "INSERT INTO probny_decyzja_punkt (decyzja_id, lp, opis, utworzono) "
        "VALUES (1, 1, 'Stawka 3 %', ?)",
        (CZAS,),
    )
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_NIEZMIENNY):
        conn.execute("UPDATE probny_decyzja_punkt SET opis = 'Stawka 5 %' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_NIEZMIENNY):
        conn.execute("DELETE FROM probny_decyzja_punkt WHERE id = 1")


def test_okno_odrzuca_nakladanie_na_ostatni_dzien() -> None:
    conn = _baza()
    _okno(conn, "vat", "2027-01-01", "2027-01-31")
    with pytest.raises(sqlite3.IntegrityError, match=OKNO_NAKLADA_SIE):
        _okno(conn, "vat", "2027-01-31", "2027-02-28")


def test_okno_przechodzi_od_nastepnego_dnia() -> None:
    conn = _baza()
    _okno(conn, "vat", "2027-01-01", "2027-01-31")
    _okno(conn, "vat", "2027-02-01", "2027-02-28")


def test_okno_zmiana_odrzuca_przesuniecie_na_dzien_sasiedniego_okna() -> None:
    conn = _baza()
    _okno(conn, "vat", "2027-01-01", "2027-01-31")
    _okno(conn, "vat", "2027-02-01", "2027-02-28")
    with pytest.raises(sqlite3.IntegrityError, match=OKNO_NAKLADA_SIE):
        conn.execute("UPDATE probny_okno SET od = '2027-01-31' WHERE id = 2")


def test_okna_z_kluczem_null_na_ten_sam_dzien_odrzucone() -> None:
    conn = _baza()
    _okno(conn, None, "2027-03-01", "2027-03-31")
    with pytest.raises(sqlite3.IntegrityError, match=OKNO_NAKLADA_SIE):
        _okno(conn, None, "2027-03-15", "2027-04-30")


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO probny_zapis_kwota (zapis_id, kolumna, kwota_gr, utworzono) "
        "VALUES (1, 'koszt', 100, '2027-01-31T10:00:00.000Z')",
        "UPDATE probny_zapis_kwota SET kwota_gr = 600 WHERE id = 1",
        "DELETE FROM probny_zapis_kwota WHERE id = 1",
    ],
    ids=["wstaw", "zmien", "usun"],
)
def test_skladnik_zatwierdzonej_listy_nie_zmienia_sie(sql: str) -> None:
    conn = _baza()
    _zatwierdzony_zapis(conn)
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_NIEZMIENNY):
        conn.execute(sql)


def test_dekret_z_null_na_5_przechodzi() -> None:
    conn = _baza()
    conn.execute(
        "INSERT INTO probny_dziennik (opis, dekret_id, utworzono) VALUES ('Zakup', NULL, ?)",
        (CZAS,),
    )
    conn.execute("UPDATE probny_dziennik SET dekret_id = 5 WHERE id = 1")


def test_dekret_z_5_na_6_odrzucony() -> None:
    conn = _baza()
    conn.execute(
        "INSERT INTO probny_dziennik (opis, dekret_id, utworzono) VALUES ('Zakup', 5, ?)",
        (CZAS,),
    )
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_NIEZMIENNY):
        conn.execute("UPDATE probny_dziennik SET dekret_id = 6 WHERE id = 1")


def test_drugi_czynny_wiersz_odrzucony_a_po_cofnieciu_przechodzi() -> None:
    conn = _baza()
    _decyzja(conn)
    with pytest.raises(sqlite3.IntegrityError, match=JEST_CZYNNY):
        _decyzja(conn)
    conn.execute(
        "INSERT INTO probny_decyzja (pozycja, rodzaj, okres, osoba_id, cofa_id, "
        "powod_cofniecia, utworzono) VALUES ('ryczalt', 'zaliczka', '2027-01', NULL, 1, "
        "'Pomyłka w kwocie', ?)",
        (CZAS,),
    )
    _decyzja(conn)


def test_klucz_z_osoba_id_odroznia_brak_osoby_od_osoby_7() -> None:
    conn = _baza()
    _decyzja(conn, None)
    _decyzja(conn, 7)
    with pytest.raises(sqlite3.IntegrityError, match=JEST_CZYNNY):
        _decyzja(conn, 7)


def _roboczy_zapis(conn: sqlite3.Connection) -> None:
    # Zapis bez `zatwierdzono` z jedną kwotą: tak wygląda dekret przed zatwierdzeniem.
    conn.execute(
        "INSERT INTO probny_zapis (rok, data_ujecia, opis, rodzaj_zapisu, utworzono) "
        "VALUES (2027, '2027-01-10', 'Sprzedaż', 'pierwotny', ?)",
        (CZAS,),
    )
    conn.execute(
        "INSERT INTO probny_zapis_kwota (zapis_id, kolumna, kwota_gr, utworzono) "
        "VALUES (1, 'przychod', 500, ?)",
        (CZAS,),
    )


def test_usuwa_robocze_wpuszcza_roboczy_z_pozycjami() -> None:
    conn = _baza({"probny_zapis": dataclasses.replace(OPISY["probny_zapis"], usuwa_robocze=True)})
    _roboczy_zapis(conn)
    conn.execute("DELETE FROM probny_zapis_kwota WHERE zapis_id = 1")
    conn.execute("DELETE FROM probny_zapis WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM probny_zapis").fetchone() == (0,)


def test_usuwa_robocze_blokuje_usuniecie_zatwierdzonego() -> None:
    conn = _baza({"probny_zapis": dataclasses.replace(OPISY["probny_zapis"], usuwa_robocze=True)})
    _zatwierdzony_zapis(conn)
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM probny_zapis WHERE id = 1")


def test_bez_usuwa_robocze_roboczy_zapis_sie_nie_usuwa() -> None:
    conn = _baza()
    _roboczy_zapis(conn)
    conn.execute("DELETE FROM probny_zapis_kwota WHERE zapis_id = 1")
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM probny_zapis WHERE id = 1")


def _wpis_dziennika(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO probny_dziennik (opis, dekret_id, utworzono) VALUES ('wpis', 1, ?)",
        (CZAS,),
    )


def test_dziennik_z_naglowkiem_znika_razem_z_roboczym() -> None:
    opis = dataclasses.replace(OPISY["probny_dziennik"], usuwa_gdy_roboczy=("probny_zapis", "dekret_id"))
    conn = _baza({"probny_dziennik": opis})
    _roboczy_zapis(conn)
    _wpis_dziennika(conn)
    conn.execute("DELETE FROM probny_dziennik WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM probny_dziennik").fetchone() == (0,)


def test_dziennik_z_naglowkiem_zatwierdzonym_nie_usuwa_sie() -> None:
    opis = dataclasses.replace(OPISY["probny_dziennik"], usuwa_gdy_roboczy=("probny_zapis", "dekret_id"))
    conn = _baza({"probny_dziennik": opis})
    _zatwierdzony_zapis(conn)
    _wpis_dziennika(conn)
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_nieusuwalny"):
        conn.execute("DELETE FROM probny_dziennik WHERE id = 1")


def test_usuwa_gdy_roboczy_tylko_dla_dziennika() -> None:
    opis = dataclasses.replace(OPISY["probny_zapis"], usuwa_gdy_roboczy=("probny_zapis", "id"))
    with pytest.raises(ValueError, match="usuwa_gdy_roboczy dotyczy tylko dziennika"):
        wyzwalacze("probny_zapis", opis, ("id",))


def test_usuwa_robocze_tylko_dla_zapisu() -> None:
    opis = dataclasses.replace(OPISY["probny_decyzja"], usuwa_robocze=True)
    with pytest.raises(ValueError, match="usuwa_robocze dotyczy tylko zapisu"):
        wyzwalacze("probny_decyzja", opis, ("id",))


def test_klucz_czynny_bez_kolumny_klucza_nie_powstaje() -> None:
    opis = OpisTabeli(
        klasa=Klasa.DECYZJA,
        tworzy="rdzen",
        klucz_czynny=("pozycja", "rodzaj", "okres", "osoba_id"),
    )
    bez_osoby = ("id", "pozycja", "rodzaj", "okres", "cofa_id", "powod_cofniecia", "utworzono")
    assert JEST_CZYNNY not in wyzwalacze("probny_decyzja", opis, bez_osoby)
    z_osoba = (*bez_osoby, "osoba_id")
    assert JEST_CZYNNY in wyzwalacze("probny_decyzja", opis, z_osoba)

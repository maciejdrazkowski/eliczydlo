"""Okna na bazie tymczasowej z migracjami rdzenia: granice włącznie, zamknięte okresy i klucz."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.odmowa import Odmowa

TERAZ = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
UTWORZONO = "2026-12-01T10:00:00.000Z"
NAZWA = {"klucz": "firma.nazwa"}
ADRES = {"klucz": "firma.adres"}


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza.otworz(tmp_path / "firma.db")
    baza.migruj(polaczenie, teraz=TERAZ)
    yield polaczenie
    polaczenie.close()


def _ustawienie(conn: sqlite3.Connection, klucz: str, od: str, do: str | None, wartosc: str) -> int:
    kursor = conn.execute(
        'INSERT INTO ustawienie (klucz, wartosc, od, "do", utworzono) VALUES (?, ?, ?, ?, ?)',
        (klucz, wartosc, od, do, UTWORZONO),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _okna_ustawienia(conn: sqlite3.Connection, klucz: str) -> list[tuple[str, str | None, str]]:
    wiersze: list[tuple[str, str | None, str]] = conn.execute(
        'SELECT od, "do", wartosc FROM ustawienie WHERE klucz = ? ORDER BY od', (klucz,)
    ).fetchall()
    return wiersze


def _profil_vat(conn: sqlite3.Connection, od: str, do: str | None, status: str) -> None:
    conn.execute(
        'INSERT INTO profil_vat (status, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        (status, od, do, UTWORZONO),
    )


def _zamkniecie(conn: sqlite3.Connection, ksiega: str, od: str, do: str) -> int:
    kursor = conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        (ksiega, od, do, UTWORZONO),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _okna_vat(conn: sqlite3.Connection) -> list[tuple[str, str | None, str]]:
    wiersze: list[tuple[str, str | None, str]] = conn.execute(
        'SELECT od, "do", status FROM profil_vat ORDER BY od'
    ).fetchall()
    return wiersze


def test_zmien_od_dzieli_okno_i_wstawia_nowe(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")

    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-03-31", "A"),
        ("2027-04-01", None, "B"),
    ]


def test_na_dzien_31_03_zwraca_pierwsze_okno(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    wiersz = na_dzien(conn, "ustawienie", date(2027, 3, 31), NAZWA)

    assert wiersz is not None
    assert wiersz["wartosc"] == "A"


def test_na_dzien_01_04_zwraca_drugie_okno(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    wiersz = na_dzien(conn, "ustawienie", date(2027, 4, 1), NAZWA)

    assert wiersz is not None
    assert wiersz["wartosc"] == "B"


def test_na_dzien_31_12_2026_przed_oknem_to_none(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert na_dzien(conn, "ustawienie", date(2026, 12, 31), NAZWA) is None


def test_na_dzien_pierwszy_dzien_okna_wlacznie(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")

    wiersz = na_dzien(conn, "ustawienie", date(2027, 1, 1), NAZWA)

    assert wiersz is not None
    assert wiersz["wartosc"] == "A"


def test_zmien_od_w_zamknietym_styczniu_vat_odmawia_dla_profilu_vat(
    conn: sqlite3.Connection,
) -> None:
    _profil_vat(conn, "2027-01-01", None, "czynny")
    _zamkniecie(conn, "vat", "2027-01-01", "2027-01-31")

    with pytest.raises(Odmowa) as blad:
        zmien_od(conn, "profil_vat", date(2027, 1, 15), {"status": "zwolniony"}, teraz=TERAZ)

    assert blad.value.kod == "baza.okno_w_zamknietym_okresie"
    assert _okna_vat(conn) == [("2027-01-01", None, "czynny")]


def test_zmien_od_w_zamknietym_styczniu_vat_przechodzi_dla_ustawienia(
    conn: sqlite3.Connection,
) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    _zamkniecie(conn, "vat", "2027-01-01", "2027-01-31")

    zmien_od(conn, "ustawienie", date(2027, 1, 15), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-01-14", "A"),
        ("2027-01-15", None, "B"),
    ]


def test_zamkniecie_konczy_sie_dniem_wlacznie_i_31_01_odmawia(conn: sqlite3.Connection) -> None:
    _profil_vat(conn, "2027-01-01", None, "czynny")
    _zamkniecie(conn, "vat", "2027-01-01", "2027-01-31")

    with pytest.raises(Odmowa) as blad:
        zmien_od(conn, "profil_vat", date(2027, 1, 31), {"status": "zwolniony"}, teraz=TERAZ)

    assert blad.value.kod == "baza.okno_w_zamknietym_okresie"


def test_zamkniecie_nie_blokuje_od_nastepnego_dnia(conn: sqlite3.Connection) -> None:
    _profil_vat(conn, "2027-01-01", None, "czynny")
    _zamkniecie(conn, "vat", "2027-01-01", "2027-01-31")

    zmien_od(conn, "profil_vat", date(2027, 2, 1), {"status": "zwolniony"}, teraz=TERAZ)

    assert _okna_vat(conn) == [
        ("2027-01-01", "2027-01-31", "czynny"),
        ("2027-02-01", None, "zwolniony"),
    ]


def test_cofniete_zamkniecie_nie_blokuje(conn: sqlite3.Connection) -> None:
    _profil_vat(conn, "2027-01-01", None, "czynny")
    zamkniecie_id = _zamkniecie(conn, "vat", "2027-01-01", "2027-01-31")
    conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", cofa_id, powod_cofniecia, utworzono) '
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("vat", "2027-01-01", "2027-01-31", zamkniecie_id, "pomyłka", UTWORZONO),
    )

    zmien_od(conn, "profil_vat", date(2027, 1, 15), {"status": "zwolniony"}, teraz=TERAZ)

    assert _okna_vat(conn) == [
        ("2027-01-01", "2027-01-14", "czynny"),
        ("2027-01-15", None, "zwolniony"),
    ]


def test_pozniejsze_okno_odmawia_dzien_przed_jego_poczatkiem(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-03-31", "A")
    _ustawienie(conn, "firma.nazwa", "2027-04-01", None, "B")

    with pytest.raises(Odmowa) as blad:
        zmien_od(conn, "ustawienie", date(2027, 3, 31), {"wartosc": "C"}, NAZWA, teraz=TERAZ)

    assert blad.value.kod == "baza.okno_pozniejsze"
    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-03-31", "A"),
        ("2027-04-01", None, "B"),
    ]


def test_zmien_od_w_dniu_startu_pozniejszego_okna_zmienia_je(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-03-31", "A")
    b_id = _ustawienie(conn, "firma.nazwa", "2027-04-01", None, "B")

    numer = zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "C"}, NAZWA, teraz=TERAZ)

    assert numer == b_id
    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-03-31", "A"),
        ("2027-04-01", None, "C"),
    ]


def test_zmien_od_w_dniu_startu_okna_zmienia_wartosci_bez_nowego_wiersza(
    conn: sqlite3.Connection,
) -> None:
    a_id = _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")

    numer = zmien_od(conn, "ustawienie", date(2027, 1, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert numer == a_id
    assert _okna_ustawienia(conn, "firma.nazwa") == [("2027-01-01", None, "B")]


def test_zmien_od_w_srodku_okna_z_koncem_zachowuje_koniec(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-12-31", "A")

    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-03-31", "A"),
        ("2027-04-01", "2027-12-31", "B"),
    ]


def test_zmien_od_po_przerwie_wstawia_okno_bez_konca(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-03-31", "A")

    zmien_od(conn, "ustawienie", date(2027, 6, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-03-31", "A"),
        ("2027-06-01", None, "B"),
    ]
    assert na_dzien(conn, "ustawienie", date(2027, 5, 1), NAZWA) is None


def test_klucz_oddziela_okna(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    _ustawienie(conn, "firma.adres", "2027-01-01", None, "C")

    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.adres") == [("2027-01-01", None, "C")]
    adres = na_dzien(conn, "ustawienie", date(2027, 5, 1), ADRES)
    assert adres is not None
    assert adres["wartosc"] == "C"


def test_nowe_okno_dostaje_chwile_w_utc(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")
    czas = datetime(2026, 12, 1, 11, 0, tzinfo=timezone(timedelta(hours=1)))

    zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, NAZWA, teraz=czas)

    wiersz = na_dzien(conn, "ustawienie", date(2027, 4, 1), NAZWA)
    assert wiersz is not None
    assert wiersz["utworzono"] == UTWORZONO


def test_zmien_od_bez_klucza_okna_to_blad(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")

    with pytest.raises(ValueError):
        zmien_od(conn, "ustawienie", date(2027, 4, 1), {"wartosc": "B"}, teraz=TERAZ)


def test_zmien_od_nie_przyjmuje_dat_w_wartosciach(conn: sqlite3.Connection) -> None:
    _ustawienie(conn, "firma.nazwa", "2027-01-01", None, "A")

    with pytest.raises(ValueError):
        zmien_od(
            conn,
            "ustawienie",
            date(2027, 4, 1),
            {"wartosc": "B", "do": "2027-05-01"},
            NAZWA,
            teraz=TERAZ,
        )


def test_zmien_od_tabeli_spoza_okien_to_blad(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        zmien_od(conn, "podmiot", date(2027, 4, 1), {"nip": "1234567890"}, teraz=TERAZ)


SPOLKA = {"siedziba": "Kraków", "sad": None, "wklady_niewniesione": 0, "grupa_spolek": None}


def _okna_dane_spolki(conn: sqlite3.Connection) -> list[tuple[str, str | None, str]]:
    wiersze: list[tuple[str, str | None, str]] = conn.execute(
        'SELECT od, "do", siedziba FROM dane_spolki ORDER BY od'
    ).fetchall()
    return wiersze


def test_umowa_z_wczesniejsza_data_po_cofnieciu_pozniejszej_zapisuje_sie(conn: sqlite3.Connection) -> None:
    # Umowa z 10.03 (pomyłka) zostawia okno od 10.03. Po cofnięciu umowa z 1.03 zapisuje siedzibę i kończy się dzień przed oknem.
    zmien_od(conn, "dane_spolki", date(2026, 3, 10), {**SPOLKA, "siedziba": "Gdańsk"}, teraz=TERAZ)

    numer = zmien_od(conn, "dane_spolki", date(2026, 3, 1), {**SPOLKA, "siedziba": "Kraków"}, teraz=TERAZ)

    assert _okna_dane_spolki(conn) == [
        ("2026-03-01", "2026-03-09", "Kraków"),
        ("2026-03-10", None, "Gdańsk"),
    ]
    assert numer == conn.execute("SELECT id FROM dane_spolki WHERE od = '2026-03-01'").fetchone()[0]


def test_cofnieta_zmiana_nie_blokuje_zmiany_z_wczesniejsza_data(conn: sqlite3.Connection) -> None:
    # Zmiana na Beta od 1.06 i jej wycofanie zostawiają okno od 1.06 z wartością Alfa.
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-05-31", "Alfa")
    wycofana = _ustawienie(conn, "firma.nazwa", "2027-06-01", None, "Alfa")

    numer = zmien_od(conn, "ustawienie", date(2027, 5, 1), {"wartosc": "Beta"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-04-30", "Alfa"),
        ("2027-05-01", None, "Beta"),
    ]
    assert numer == wycofana


def test_dwie_cofniete_zmiany_po_kolei_nie_blokuja_cofniecia_pierwszej(conn: sqlite3.Connection) -> None:
    # Beta od 1.03, Gamma od 1.06; Gamma wycofana zostawia okno od 1.06 z Beta. Wycofanie Bety wraca do Alfa.
    _ustawienie(conn, "firma.nazwa", "2027-01-01", "2027-02-28", "Alfa")
    _ustawienie(conn, "firma.nazwa", "2027-03-01", "2027-05-31", "Beta")
    _ustawienie(conn, "firma.nazwa", "2027-06-01", None, "Beta")

    zmien_od(conn, "ustawienie", date(2027, 3, 1), {"wartosc": "Alfa"}, NAZWA, teraz=TERAZ)

    assert _okna_ustawienia(conn, "firma.nazwa") == [
        ("2027-01-01", "2027-02-28", "Alfa"),
        ("2027-03-01", "2027-05-31", "Alfa"),
        ("2027-06-01", None, "Alfa"),
    ]

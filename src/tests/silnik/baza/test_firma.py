"""Wczytanie firmy z bazy: zestawy z DOPUSZCZALNE, wspólnicy, okresy VAT i brak podmiotu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.firma import (
    DOPUSZCZALNE,
    DOPUSZCZALNE_WSPOLNIKA,
    Cechy,
    Forma,
    Ksiega,
    OkresCech,
    Opodatkowanie,
    StatusVat,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno

TERAZ = datetime(2027, 1, 2, 10, 0, tzinfo=UTC)
OD = "2026-01-01"
UTWORZONO = "2026-01-01T00:00:00.000Z"
DZIEN = date(2027, 3, 1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza.otworz(tmp_path / "firma.db")
    baza.migruj(polaczenie, teraz=TERAZ)
    yield polaczenie
    polaczenie.close()


def _opis(cechy: Cechy) -> str:
    return f"{cechy.forma.name}-{cechy.ksiega.name}-{cechy.opodatkowanie.name}-{cechy.vat.name}"


def _podmiot(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234563218', ?, ?)",
        (OD, UTWORZONO),
    )
    conn.execute(
        "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
        ("Firma testowa", OD, UTWORZONO),
    )


def _forma_i_vat(conn: sqlite3.Connection, cechy: Cechy) -> None:
    conn.execute(
        "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES (?, ?, ?, ?)",
        (cechy.forma.name, cechy.ksiega.name, OD, UTWORZONO),
    )
    status = "czynny" if cechy.vat is StatusVat.CZYNNY else "zwolniony"
    conn.execute(
        "INSERT INTO profil_vat (status, od, utworzono) VALUES (?, ?, ?)",
        (status, OD, UTWORZONO),
    )


def _wpisz_firme(conn: sqlite3.Connection, cechy: Cechy) -> None:
    # Odwrotność odczytu: każde opodatkowanie trafia do tabeli, która je przechowuje.
    _podmiot(conn)
    _forma_i_vat(conn, cechy)
    if cechy.forma is Forma.JDG:
        conn.execute(
            "INSERT INTO profil_pit (forma, od, utworzono) VALUES (?, ?, ?)",
            (cechy.opodatkowanie.name, OD, UTWORZONO),
        )
    if cechy.forma is Forma.SPOLKA_ZOO:
        estonski = cechy.opodatkowanie is Opodatkowanie.CIT_ESTONSKI
        conn.execute(
            "INSERT INTO profil_cit (status, zaliczki, podstawa, od, utworzono) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "ryczalt" if estonski else "pozostaly",
                None if estonski else "miesieczna",
                "Uchwała testowa",
                OD,
                UTWORZONO,
            ),
        )


def _wpisz_spolke_z_wspolnikiem(conn: sqlite3.Connection, cechy: Cechy) -> str:
    # Spółka cywilna ma U_WSPOLNIKOW, a opodatkowanie bierze się od wspólnika.
    _podmiot(conn)
    _forma_i_vat(conn, Cechy(cechy.forma, cechy.ksiega, Opodatkowanie.U_WSPOLNIKOW, cechy.vat))
    kursor = conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, utworzono) '
        "VALUES ('Wspólnik testowy', 1, 2, ?, ?, ?)",
        (cechy.opodatkowanie.name, OD, UTWORZONO),
    )
    assert kursor.lastrowid is not None
    return str(kursor.lastrowid)


def test_dopuszczalnych_zestawow_jest_20_a_wspolnika_10() -> None:
    assert len(DOPUSZCZALNE) == 20
    assert len(DOPUSZCZALNE_WSPOLNIKA) == 10


@pytest.mark.parametrize("cechy", DOPUSZCZALNE, ids=_opis)
def test_kazdy_z_20_zestawow_wraca_taki_jaki_zapisano(
    conn: sqlite3.Connection, cechy: Cechy
) -> None:
    _wpisz_firme(conn, cechy)

    assert wczytaj_firme(conn).na_dzien(DZIEN) == cechy


@pytest.mark.parametrize("cechy", DOPUSZCZALNE_WSPOLNIKA, ids=_opis)
def test_kazdy_z_10_zestawow_wspolnika_wraca_taki_jaki_zapisano(
    conn: sqlite3.Connection, cechy: Cechy
) -> None:
    wspolnik_id = _wpisz_spolke_z_wspolnikiem(conn, cechy)

    assert wczytaj_firme(conn).cechy_wspolnika(wspolnik_id, DZIEN) == cechy


def test_zmiana_vat_1_07_2027_daje_dwa_okresy(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    conn.execute(
        "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES ('JDG', 'KPIR', ?, ?)",
        (OD, UTWORZONO),
    )
    conn.execute(
        "INSERT INTO profil_pit (forma, od, utworzono) VALUES ('SKALA', ?, ?)",
        (OD, UTWORZONO),
    )
    conn.execute(
        'INSERT INTO profil_vat (status, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        ("czynny", OD, "2027-06-30", UTWORZONO),
    )
    conn.execute(
        "INSERT INTO profil_vat (status, od, utworzono) VALUES (?, ?, ?)",
        ("zwolniony", "2027-07-01", UTWORZONO),
    )

    assert wczytaj_firme(conn).okresy == (
        OkresCech(
            Okno(date(2026, 1, 1), date(2027, 6, 30)),
            Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY),
        ),
        OkresCech(
            Okno(date(2027, 7, 1), None),
            Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY),
        ),
    )


def test_status_niezarejestrowany_daje_zwolniony(conn: sqlite3.Connection) -> None:
    _podmiot(conn)
    conn.execute(
        "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES ('JDG', 'KPIR', ?, ?)",
        (OD, UTWORZONO),
    )
    conn.execute(
        "INSERT INTO profil_pit (forma, od, utworzono) VALUES ('SKALA', ?, ?)",
        (OD, UTWORZONO),
    )
    conn.execute(
        "INSERT INTO profil_vat (status, od, utworzono) VALUES ('niezarejestrowany', ?, ?)",
        (OD, UTWORZONO),
    )

    assert wczytaj_firme(conn).na_dzien(DZIEN).vat is StatusVat.ZWOLNIONY


def test_brak_wiersza_podmiot_to_firma_brak(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj_firme(conn)

    assert blad.value.kod == "firma.brak"

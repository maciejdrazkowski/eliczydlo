"""Warstwa usług ewidencji wyposażenia — koperta, transakcja, dziennik,
odmowa bez wartości domyślnych.

Odmowa ma zatrzymać operację w całości: po niej nie zostaje ani wiersz
ewidencji, ani wpis dziennika opisujący zdarzenie, do którego nie doszło.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir.srodki_trwale import wykaz_skladnikow_na_dzien
from eliczydlo.uslugi import wyposazenie as uslugi_wyposazenie
from tests.conftest import kontekst_testowy, oznacz_podmiot

_POPRAWNE = {
    "data_nabycia": "2026-09-10",
    "data_przyjecia": "2026-09-12",
    "numer_dowodu_zakupu": "FV 17/09/2026",
    "nazwa": "Monitor 27 cali",
    "cena_nabycia": "899,00",
}


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _konfiguracja(forma: str) -> Konfiguracja:
    # Brama czyta tylko formę prawną, więc katalog nie musi istnieć.
    return Konfiguracja(
        katalog_glowny=Path("."),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Testowa", "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _dodaj(conn: sqlite3.Connection, *, forma: str = "jdg", **zmiany):
    return uslugi_wyposazenie.dodaj(
        _konfiguracja(forma), conn, kontekst=kontekst_testowy("test wyposażenia"), **{**_POPRAWNE, **zmiany}
    )


def _stan(conn: sqlite3.Connection) -> tuple[int, int]:
    return (
        conn.execute("SELECT COUNT(*) FROM wyposazenie").fetchone()[0],
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wyposazenie_dodane'"
        ).fetchone()[0],
    )


def test_dodanie_zapisuje_pozycje_i_wpis_dziennika(conn: sqlite3.Connection) -> None:
    pozycja = _dodaj(conn)

    assert pozycja.lp == 1
    assert pozycja.cena_nabycia == "899.00"
    assert pozycja.data_przyjecia == "2026-09-12"
    assert pozycja.data_likwidacji is None
    wpis = conn.execute(
        "SELECT operacja, encja, encja_id FROM dziennik_zdarzen "
        "WHERE operacja = 'wyposazenie_dodane'"
    ).fetchone()
    assert wpis == ("wyposazenie_dodane", "wyposazenie", pozycja.id)


def test_liczba_porzadkowa_rosnie_a_lista_idzie_wg_niej(conn: sqlite3.Connection) -> None:
    _dodaj(conn, nazwa="Monitor")
    _dodaj(conn, nazwa="Klawiatura", cena_nabycia="120.50", uwagi="  bezprzewodowa ")

    pozycje = uslugi_wyposazenie.lista(conn)

    assert [(p.lp, p.nazwa, p.cena_nabycia) for p in pozycje] == [
        (1, "Monitor", "899.00"),
        (2, "Klawiatura", "120.50"),
    ]
    assert pozycje[1].uwagi == "bezprzewodowa"
    assert pozycje[0].uwagi is None


def test_lista_pustej_ewidencji_jest_pusta(conn: sqlite3.Connection) -> None:
    assert uslugi_wyposazenie.lista(conn) == ()


@pytest.mark.parametrize(
    ("pole", "flaga"),
    [
        ("data_przyjecia", "--data-przyjecia"),
        ("data_nabycia", "--data-nabycia"),
        ("numer_dowodu_zakupu", "--dowod"),
        ("nazwa", "--nazwa"),
        ("cena_nabycia", "--cena"),
    ],
)
@pytest.mark.parametrize("brak", [None, "", "   "])
def test_brak_pola_obowiazkowego_to_odmowa_bez_sladu(
    conn: sqlite3.Connection, pole: str, flaga: str, brak: str | None
) -> None:
    """Reguła 5: żadnej wartości domyślnej. Odmowa wskazuje flagę, którą
    pole podać, i nie zostawia wiersza ani wpisu dziennika."""
    with pytest.raises(NieprawidloweDaneError, match=flaga):
        _dodaj(conn, **{pole: brak})

    assert _stan(conn) == (0, 0)


def test_odmowa_bez_daty_przyjecia_nie_podstawia_dzisiejszej(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(conn, data_przyjecia=None)

    assert "data przyjęcia" in str(blad.value)
    assert "nie wpisuje wartości domyślnej" in str(blad.value)
    assert _stan(conn) == (0, 0)


@pytest.mark.parametrize(
    ("zmiany", "fragment"),
    [
        ({"data_nabycia": "10.09.2026"}, "RRRR-MM-DD"),
        ({"data_przyjecia": "2026-02-30"}, "RRRR-MM-DD"),
        (
            {"data_nabycia": "2026-09-12", "data_przyjecia": "2026-09-10"},
            "wcześniejsza niż data nabycia",
        ),
        ({"cena_nabycia": "0"}, "nie jest dodatnia"),
        ({"cena_nabycia": "-10,00"}, "nie jest dodatnia"),
        ({"cena_nabycia": "abc"}, "nie jest poprawną kwotą"),
        ({"cena_nabycia": "10,005"}, "więcej niż dwa miejsca"),
    ],
)
def test_bledne_dane_to_odmowa_bez_sladu(
    conn: sqlite3.Connection, zmiany: dict[str, str], fragment: str
) -> None:
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        _dodaj(conn, **zmiany)

    assert _stan(conn) == (0, 0)


def test_cena_z_separatorem_tysiecy_i_przecinkiem(conn: sqlite3.Connection) -> None:
    assert _dodaj(conn, cena_nabycia="1 299,5").cena_nabycia == "1299.50"


def test_zlikwidowana_pozycja_nie_trafia_na_wykaz_po_dniu_likwidacji(conn: sqlite3.Connection) -> None:
    """Pozycja zlikwidowana 2026-06-30 znika z wykazu składników na 2026-12-31, a druga zostaje.

    Stary kod nie miał funkcji likwidacji, więc pozycja zostawała na wykazie bez końca. Oczekiwane: wykaz zawiera
    tylko drugą pozycję.
    """
    zlikwidowana = _dodaj(conn, nazwa="Drukarka", data_nabycia="2026-03-01", data_przyjecia="2026-03-01")
    _dodaj(conn, nazwa="Monitor", data_nabycia="2026-03-01", data_przyjecia="2026-03-01")

    uslugi_wyposazenie.zlikwiduj(
        _konfiguracja("jdg"),
        conn,
        kontekst=kontekst_testowy("test likwidacji wyposażenia"),
        wyposazenie_id=zlikwidowana.id,
        data_likwidacji="2026-06-30",
        przyczyna="zużycie",
    )

    wykaz = wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))
    assert [w.nazwa for w in wykaz] == ["Monitor"]


def test_spolka_na_ksiegach_handlowych_dostaje_odmowe_bez_zapisu(conn: sqlite3.Connection) -> None:
    # Wyposażenie towarzyszy KPiR: spółka z o.o. nie ma w tym torze, w którym mogłaby coś zapisać.
    with pytest.raises(KonfiguracjaError):
        _dodaj(conn, forma="sp_zoo")
    assert _stan(conn) == (0, 0)


def test_spolka_cywilna_prowadzi_kpir_wiec_ma_ewidencje_wyposazenia(conn: sqlite3.Connection) -> None:
    # Spółka cywilna prowadzi tę samą KPiR co JDG; PIT za nią płacą wspólnicy, więc brama PIT jej nie dotyczy.
    pozycja = _dodaj(conn, forma="sp_cywilna")
    assert pozycja.nazwa == "Monitor 27 cali"
    assert _stan(conn) == (1, 1)

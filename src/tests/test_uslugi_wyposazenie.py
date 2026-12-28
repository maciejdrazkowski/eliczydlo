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


def test_zlikwidowana_pozycja_ma_date_i_przyczyne(conn: sqlite3.Connection) -> None:
    """Likwidacja zapisuje datę i przyczynę na tym samym wierszu, nie usuwa go i nie zmienia `lp`.
    Ręcznie: monitor przyjęty 2026-05-10 (lp 1), likwidacja 2026-06-30, przyczyna „zużycie”.
    Oczekiwane: lp 1 zostaje, data_likwidacji 2026-06-30, przyczyna „zużycie”, wiersz nadal w liście.
    Na kodzie sprzed poprawki funkcji `zlikwiduj` nie ma, więc test pada na wywołaniu."""
    pozycja = _dodaj(conn, nazwa="Monitor", data_przyjecia="2026-05-10", data_nabycia="2026-05-08")
    uslugi_wyposazenie.zlikwiduj(
        _konfiguracja("jdg"),
        conn,
        kontekst=kontekst_testowy("likwidacja wyposażenia"),
        id_pozycji=pozycja.id,
        data_likwidacji="2026-06-30",
        przyczyna_likwidacji="zużycie",
    )
    pozycje = uslugi_wyposazenie.lista(conn)
    assert [(p.lp, p.nazwa, p.data_likwidacji, p.przyczyna_likwidacji) for p in pozycje] == [
        (1, "Monitor", "2026-06-30", "zużycie"),
    ]


def test_likwidacja_zostawia_slad_w_dzienniku(conn: sqlite3.Connection) -> None:
    """Likwidacja jest zdarzeniem w księdze zdarzeń: wpis `wyposazenie_zlikwidowane` na tę samą pozycję.
    Ręcznie: jedna pozycja, jedna likwidacja, jeden wpis.
    Na kodzie sprzed poprawki wpisu nie ma, bo funkcji nie ma, więc asercja na liczbę wpisów pada."""
    pozycja = _dodaj(conn, data_przyjecia="2026-05-10", data_nabycia="2026-05-08")
    uslugi_wyposazenie.zlikwiduj(
        _konfiguracja("jdg"),
        conn,
        kontekst=kontekst_testowy("likwidacja wyposażenia"),
        id_pozycji=pozycja.id,
        data_likwidacji="2026-06-30",
        przyczyna_likwidacji="zużycie",
    )
    wpisy = conn.execute(
        "SELECT encja, encja_id FROM dziennik_zdarzen WHERE operacja = 'wyposazenie_zlikwidowane'"
    ).fetchall()
    assert wpisy == [("wyposazenie", pozycja.id)]


@pytest.mark.parametrize(
    ("data_likwidacji", "przyczyna", "fragment"),
    [
        ("2026-04-30", "zużycie", "przed datą przyjęcia"),  # przed datą przyjęcia 2026-05-10
        ("2026-06-30", "   ", "przyczyna_likwidacji"),  # przyczyna pusta
        ("", "zużycie", "data_likwidacji"),  # brak daty
    ],
)
def test_zla_likwidacja_to_odmowa_bez_sladu(conn: sqlite3.Connection, data_likwidacji, przyczyna, fragment) -> None:
    """Odmowa likwidacji zatrzymuje operację w całości: wiersz bez zmian i zero wpisów dziennika.
    Ręcznie: przyjęcie 2026-05-10, a likwidacja z datą wcześniejszą, pustą przyczyną albo brakiem daty.
    Na kodzie sprzed poprawki funkcji nie ma (AttributeError), więc test pada."""
    pozycja = _dodaj(conn, data_przyjecia="2026-05-10", data_nabycia="2026-05-08")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_wyposazenie.zlikwiduj(
            _konfiguracja("jdg"),
            conn,
            kontekst=kontekst_testowy("likwidacja wyposażenia"),
            id_pozycji=pozycja.id,
            data_likwidacji=data_likwidacji,
            przyczyna_likwidacji=przyczyna,
        )
    assert fragment in str(blad.value)
    assert uslugi_wyposazenie.lista(conn)[0].data_likwidacji is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'wyposazenie_zlikwidowane'"
    ).fetchone()[0] == 0


def test_zlikwidowana_pozycja_nie_trafia_na_wykaz_po_dniu_likwidacji(conn: sqlite3.Connection) -> None:
    """Wykaz składników na 31.12.2026 pomija zlikwidowaną pozycję i zostawia aktywną.
    Ręcznie: monitor przyjęty 2026-05-10 i zlikwidowany 2026-06-30 (poza wykazem), klawiatura 120,50 przyjęta
    2026-09-12 bez likwidacji (w wykazie). Oczekiwane: na 31.12.2026 tylko klawiatura, wydatki 120,50,
    zaliczone do kosztów 120,50, bez odpisów.
    Na kodzie sprzed poprawki monitor nie ma likwidacji, więc wykaz zawiera dwie pozycje i asercja pada."""
    from eliczydlo.kpir import srodki_trwale

    monitor = _dodaj(conn, nazwa="Monitor", data_przyjecia="2026-05-10", data_nabycia="2026-05-08")
    _dodaj(conn, nazwa="Klawiatura", cena_nabycia="120.50", data_przyjecia="2026-09-12", data_nabycia="2026-09-10")
    uslugi_wyposazenie.zlikwiduj(
        _konfiguracja("jdg"),
        conn,
        kontekst=kontekst_testowy("likwidacja wyposażenia"),
        id_pozycji=monitor.id,
        data_likwidacji="2026-06-30",
        przyczyna_likwidacji="zużycie",
    )
    wykaz = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))
    assert [(w.nazwa, str(w.wydatki), str(w.zaliczone_do_kosztow), str(w.suma_odpisow)) for w in wykaz] == [
        ("Klawiatura", "120.50", "120.50", "0"),
    ]

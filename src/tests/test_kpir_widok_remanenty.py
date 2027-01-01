"""Warstwa odczytu ekranu-katalogu Remanentów — `kpir.widok.remanenty_
roku` i `kpir.widok.pozycje_remanentu`.

Bez Qt w ogóle: te dwie funkcje są czystym odczytem z bazy, wzorem
`wiersze_roku`/`miesiace_dostepne` w tym samym module. Ekran i adapter
mają własne pliki (`test_gui_remanenty.py`).

Wiersze wstawiane są tu SQL-em wprost, nie przez `kpir.model.zapisz_
remanent_*`: sprawdzany jest ODCZYT, więc dane wejściowe mają być
wybrane przez test (kolejność wstawiania odwrotna do dat, remanent bez
pozycji, pozycje wpisane poza kolejnością `lp`), a nie takie, jakie
akurat produkuje writer."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import widok
from tests.stare_fikstury import oznacz_podmiot

ROK = 2026


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw_wpis_kpir(conn: sqlite3.Connection, *, rok: int, lp: int) -> int:
    """Wpis Lp. `lp` księgi — potrzebny, bo `remanent.kpir_wpis_id` jest
    kluczem obcym, a `core.db.polacz` włącza `PRAGMA foreign_keys = ON`."""
    kursor = conn.execute(
        """
        INSERT INTO kpir_wpis
            (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ)
        VALUES (?, ?, ?, ?, 'Remanent początkowy', 'remanent_poczatkowy')
        """,
        (rok, lp, f"{rok}-01", f"{rok}-01-01"),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _wstaw_remanent(
    conn: sqlite3.Connection,
    *,
    rok: int = ROK,
    typ: str,
    data: str,
    wartosc: str,
    sciezka_dokumentu: str | None = None,
    kpir_wpis_id: int | None = None,
) -> int:
    kursor = conn.execute(
        """
        INSERT INTO remanent (rok, typ, data, wartosc, sciezka_dokumentu, kpir_wpis_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (rok, typ, data, wartosc, sciezka_dokumentu, kpir_wpis_id),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _wstaw_pozycje(
    conn: sqlite3.Connection,
    remanent_id: int,
    *,
    lp: int,
    nazwa: str,
    ilosc: str = "1.00",
    jm: str = "szt.",
    cena: str = "10.00",
    wartosc: str = "10.00",
    zbior: str = "remanent",
) -> None:
    conn.execute(
        """
        INSERT INTO pozycja_remanentu
            (remanent_id, lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc, zbior)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (remanent_id, lp, nazwa, ilosc, jm, cena, wartosc, zbior),
    )
    conn.commit()


# --- remanenty_roku ----------------------------------------------------


def test_remanenty_roku_sortuje_po_dacie_i_liczy_pozycje_kazdego(conn):
    """MUTACJA-DOWOD: zamiana `ORDER BY r.data` na `ORDER BY r.id`
    (albo usunięcie sortowania — SQLite zwraca wtedy kolejność wstawiania)
    przestawia remanent końcowy przed początkowy, bo ten test wstawia je
    ODWROTNIE do dat. Druga mutacja, którą łapie: policzenie pozycji raz
    dla całej tabeli zamiast podzapytaniem per `remanent_id` — oba wiersze
    dostałyby wtedy 5 zamiast 2 i 3."""
    id_koncowy = _wstaw_remanent(
        conn, typ="koncowy", data=f"{ROK}-12-31", wartosc="41250.00"
    )
    wpis_id = _wstaw_wpis_kpir(conn, rok=ROK, lp=1)
    id_poczatkowy = _wstaw_remanent(
        conn,
        typ="poczatkowy",
        data=f"{ROK}-01-01",
        wartosc="45000.00",
        sciezka_dokumentu="eksport/remanent_2026_poczatkowy.csv",
        kpir_wpis_id=wpis_id,
    )
    for lp in (1, 2):
        _wstaw_pozycje(conn, id_poczatkowy, lp=lp, nazwa=f"Towar {lp}")
    for lp in (1, 2, 3):
        _wstaw_pozycje(conn, id_koncowy, lp=lp, nazwa=f"Towar K{lp}")

    wiersze = widok.remanenty_roku(conn, ROK)

    assert [w.typ for w in wiersze] == ["poczatkowy", "koncowy"]
    assert [w.liczba_pozycji for w in wiersze] == [2, 3]
    assert wiersze[0].wartosc == Decimal("45000.00")
    assert wiersze[1].wartosc == Decimal("41250.00")
    assert wiersze[0].data == f"{ROK}-01-01"
    assert wiersze[0].sciezka_dokumentu == "eksport/remanent_2026_poczatkowy.csv"
    assert wiersze[0].kpir_wpis_id == wpis_id
    assert wiersze[0].rok == ROK


def test_remanenty_roku_zwraca_remanent_bez_pozycji_z_zerem(conn):
    """Spis jawnie pusty („nic nie było do wymienienia") i remanent
    sprzed migracji `0032` zostawiają w bazie ZERO wierszy pozycji, a
    mimo to są remanentami — ich wartość wchodzi do dochodu rocznego.

    MUTACJA-DOWOD: zamiana podzapytania skalarnego na `JOIN
    pozycja_remanentu … GROUP BY` (złączenie wewnętrzne) wycina taki
    remanent z wyniku — katalog przestaje pokazywać remanent, który
    istnieje, i ekran twierdzi „brak remanentu początkowego"."""
    _wstaw_remanent(conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="0.00")

    wiersze = widok.remanenty_roku(conn, ROK)

    assert len(wiersze) == 1
    assert wiersze[0].liczba_pozycji == 0
    assert wiersze[0].wartosc == Decimal("0.00")
    assert wiersze[0].sciezka_dokumentu is None
    assert wiersze[0].kpir_wpis_id is None


def test_remanenty_roku_nie_miesza_lat(conn):
    """MUTACJA-DOWOD: usunięcie `WHERE r.rok = ?` wpuszcza remanent
    innego roku do katalogu roku pokazywanego — a `UNIQUE (rok, typ)`
    dopuszcza po jednym remanencie każdego typu W KAŻDYM roku, więc bez
    filtra tabela rosłaby z każdym zamkniętym rokiem."""
    _wstaw_remanent(conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00")
    _wstaw_remanent(
        conn, rok=ROK - 1, typ="koncowy", data=f"{ROK - 1}-12-31", wartosc="30000.00"
    )

    wiersze = widok.remanenty_roku(conn, ROK)

    assert [w.rok for w in wiersze] == [ROK]


def test_remanenty_roku_bez_remanentow_zwraca_pusta_krotke(conn):
    assert widok.remanenty_roku(conn, ROK) == ()


# --- pozycje_remanentu -------------------------------------------------


def test_pozycje_remanentu_w_kolejnosci_lp_i_kwoty_jako_decimal(conn):
    """Kolejność `lp` to kolejność, w której właściciel wpisał spis
    (`kpir.model.zapisz_pozycje_remanentu` numeruje `enumerate(…, 1)`),
    nie kolejność wstawiania do bazy.

    MUTACJA-DOWOD: usunięcie `ORDER BY lp` (albo zamiana go na
    `ORDER BY id`/`ORDER BY nazwa`) przestawia pozycje, bo ten test
    wstawia je odwrotnie do `lp`. Druga mutacja: zwrócenie
    `cena_jednostkowa`/`wartosc` jako napisów zamiast `Decimal` —
    asercje niżej porównują z `Decimal`, a `"1200.00" == Decimal`
    jest fałszem."""
    remanent_id = _wstaw_remanent(
        conn, typ="koncowy", data=f"{ROK}-12-31", wartosc="1320.00"
    )
    _wstaw_pozycje(
        conn,
        remanent_id,
        lp=2,
        nazwa="Toner HP 305A",
        ilosc="2.00",
        jm="szt.",
        cena="600.00",
        wartosc="1200.00",
    )
    _wstaw_pozycje(
        conn,
        remanent_id,
        lp=1,
        nazwa="Papier ksero A4 80g",
        ilosc="10.00",
        jm="op.",
        cena="12.00",
        wartosc="120.00",
    )

    pozycje = widok.pozycje_remanentu(conn, remanent_id)

    assert [p.lp for p in pozycje] == [1, 2]
    assert [p.nazwa for p in pozycje] == ["Papier ksero A4 80g", "Toner HP 305A"]
    assert pozycje[0].jm == "op."
    assert pozycje[0].ilosc == "10.00"
    assert pozycje[0].cena_jednostkowa == Decimal("12.00")
    assert pozycje[0].wartosc == Decimal("120.00")
    assert pozycje[1].wartosc == Decimal("1200.00")


def test_pozycje_remanentu_niosa_zbior_skladnika(conn):
    """Towar z remanentu i wyposażenie tylko w spisie VAT mają różne zbiory. Panel ma to pokazać, bo suma
    pozycji nie jest wtedy remanentem. Przykład: towar 1 000 zł (oba) i laptop 4 000 zł (spis_vat)."""
    id_spisu = _wstaw_remanent(conn, typ="koncowy", data=f"{ROK}-09-30", wartosc="1000.00")
    _wstaw_pozycje(conn, id_spisu, lp=1, nazwa="Towar", cena="1000.00", wartosc="1000.00", zbior="oba")
    _wstaw_pozycje(conn, id_spisu, lp=2, nazwa="Laptop", cena="4000.00", wartosc="4000.00", zbior="spis_vat")

    pozycje = widok.pozycje_remanentu(conn, id_spisu)

    assert [(p.nazwa, p.zbior) for p in pozycje] == [("Towar", "oba"), ("Laptop", "spis_vat")]


def test_pozycje_remanentu_pustego_spisu_zwraca_pusta_krotke(conn):
    """MUTACJA-DOWOD: usunięcie `WHERE remanent_id = ?` zwróciłoby
    tu pozycje CUDZEGO remanentu — panel prawy pokazywałby spis, którego
    zaznaczony remanent nie zawiera."""
    id_pusty = _wstaw_remanent(
        conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="0.00"
    )
    id_z_pozycjami = _wstaw_remanent(
        conn, typ="koncowy", data=f"{ROK}-12-31", wartosc="10.00"
    )
    _wstaw_pozycje(conn, id_z_pozycjami, lp=1, nazwa="Długopis niebieski")

    assert widok.pozycje_remanentu(conn, id_pusty) == ()
    assert len(widok.pozycje_remanentu(conn, id_z_pozycjami)) == 1

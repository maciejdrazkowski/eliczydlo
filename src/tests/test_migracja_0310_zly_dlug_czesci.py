"""Migracja 0310 (ulga na złe długi po częściowej zapłacie) na bazie z wierszami sprzed niej.

0310 przebudowuje `zly_dlug_cit`. Wiersz 'dzien_90' musi dostać `podstawa_grosze` i
`granica_rozliczenia_id` już w INSERT ... SELECT: CHECK sprawdza każdy wiersz przy wstawieniu,
więc wpisany NULL odrzuciłby wiersz, zanim wykonałby się jakikolwiek UPDATE. Test podnosi bazę
do 0309, tworzy wpisy ulgi w starym kształcie i sprawdza wartości policzone ręcznie.

Dane fikcyjne, kwoty w groszach:
* faktura sprzedaży brutto 1230,00 zł = 123000 gr, termin 15.03.2027;
* wpłaty po 500,00 zł = 50000 gr (rozliczenie A) i po 730,00 zł = 73000 gr (rozliczenie B),
  razem 123000 gr;
* granica liczy się z czasu wpisu korekty (`roznica_podatkowa.utworzono`), więc każde
  rozliczenie dostaje czas `utworzono_ts` ustawiony przez test, przed albo po wpisie 90. dnia.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.ksiegi import dziennik, model, osoba, plan_kont
from eliczydlo.ksiegi import rozrachunki as rozr
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from tests.conftest import oznacz_podmiot

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_OPERACJA = date(2027, 3, 1)
_TERMIN = date(2027, 3, 15)
_NIP = "1122003017"

_DZIEN_90 = "2027-06-29"
_WPIS_90 = "2027-06-29T08:00:00.000Z"
_PRZED_WPISEM = "2027-06-10T08:00:00.000Z"
_PO_WPISIE = "2027-07-05T08:00:00.000Z"


def _migracje_przed_0310(tmp_path: Path) -> Path:
    katalog = tmp_path / "migracje_przed_0310"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0310":
            shutil.copy(plik, katalog / plik.name)
    return katalog


@pytest.fixture
def stara(tmp_path: Path):
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=_migracje_przed_0310(tmp_path))
    oznacz_podmiot(conn)
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=_START)
    model.otworz_okres(conn, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    yield conn
    conn.close()


def _konto(conn: sqlite3.Connection) -> str:
    return rozr.zapewnij_konto_rozrachunkowe(
        conn, nip=_NIP, obowiazuje_od=_START, konto_syntetyczne="200"
    )


def _sprzedaz(conn: sqlite3.Connection, opis: str) -> int:
    """Zapis na koncie rozrachunkowym, na którym otwiera się rozrachunek."""
    konto = _konto(conn)
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=_OPERACJA,
        data_zaksiegowania=_OPERACJA,
        opis=opis,
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def _wplata(conn: sqlite3.Connection, kwota: str) -> int:
    """Wpłata na rachunek: Wn 130 (bank), Ma konto rozrachunkowe. Zwraca ID zapisu."""
    konto = _konto(conn)
    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2027, 3, 20),
        data_zaksiegowania=date(2027, 3, 20),
        opis="Wpłata",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal(kwota)),
            PozycjaDekretu(konto, "Ma", Decimal(kwota)),
        ],
    )
    return _zapis_konta(conn, dekret_id, konto)


def _zapis_konta(conn: sqlite3.Connection, dekret_id: int, konto_numer: str) -> int:
    wiersz = conn.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?",
        (dekret_id, konto_numer),
    ).fetchone()
    assert wiersz is not None
    return int(wiersz[0])


def _rozliczenie(conn: sqlite3.Connection, rozrachunek_id: int, kwota: str, utworzono: str) -> int:
    """Wpłata rozliczona na rozrachunku; zwraca ID wiersza `rozliczenie_rozrachunku`."""
    zapis_id = _wplata(conn, kwota)
    rozr.rozlicz(conn, rozrachunek_id=rozrachunek_id, zapis_id=zapis_id, kwota=Decimal(kwota))
    rozliczenie_id = conn.execute(
        "SELECT MAX(id) FROM rozliczenie_rozrachunku WHERE rozrachunek_id = ? AND zapis_id = ?",
        (rozrachunek_id, zapis_id),
    ).fetchone()[0]
    conn.execute(
        "UPDATE rozliczenie_rozrachunku SET utworzono_ts = ? WHERE id = ?",
        (utworzono, rozliczenie_id),
    )
    return int(rozliczenie_id)


def _roznica(conn: sqlite3.Connection, okres_id: int, *, data: str, utworzono: str, opis: str) -> int:
    return conn.execute(
        "INSERT INTO roznica_podatkowa"
        " (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, podstawa_prawna, utworzono)"
        " VALUES (?, ?, 'przychod_podatkowy_spoza_ksiag', 123000, ?, 'art. 18f CIT', ?)",
        (okres_id, data, opis, utworzono),
    ).lastrowid


def _zly_dlug(conn: sqlite3.Connection, rozrachunek_id: int, etap: str, roznica_id: int, data: str) -> int:
    return conn.execute(
        "INSERT INTO zly_dlug_cit (rozrachunek_id, etap, roznica_id, data_ujecia)"
        " VALUES (?, ?, ?, ?)",
        (rozrachunek_id, etap, roznica_id, data),
    ).lastrowid


def test_migracja_liczy_podstawe_i_granice_w_insert_i_zachowuje_wiersze(stara: sqlite3.Connection):
    conn = stara
    okres_id = model.okres_dla_daty(conn, _START).id

    # A: dzień 90., bez wpłat. Granica 0 (nie ma rozliczeń), podstawa 123000 gr.
    rozrachunek_a = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, "FV A"), termin=_TERMIN)
    zly_a = _zly_dlug(
        conn, rozrachunek_a, "dzien_90",
        _roznica(conn, okres_id, data=_DZIEN_90, utworzono=_WPIS_90, opis="A: dzień 90."),
        _DZIEN_90,
    )

    # B: wpłata 50000 gr przed wpisem 90. dnia. Granica = id tej wpłaty, podstawa
    # 123000 - 50000 = 73000 gr.
    rozrachunek_b = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, "FV B"), termin=_TERMIN)
    rozliczenie_b = _rozliczenie(conn, rozrachunek_b, "500.00", utworzono=_PRZED_WPISEM)
    zly_b = _zly_dlug(
        conn, rozrachunek_b, "dzien_90",
        _roznica(conn, okres_id, data=_DZIEN_90, utworzono=_WPIS_90, opis="B: dzień 90."),
        _DZIEN_90,
    )

    # C: wpłata 50000 gr po wpisie 90. dnia. Nie wchodzi do granicy (granica 0), podstawa
    # nie pomniejszona: 123000 gr.
    rozrachunek_c = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, "FV C"), termin=_TERMIN)
    zly_c = _zly_dlug(
        conn, rozrachunek_c, "dzien_90",
        _roznica(conn, okres_id, data=_DZIEN_90, utworzono=_WPIS_90, opis="C: dzień 90."),
        _DZIEN_90,
    )
    _rozliczenie(conn, rozrachunek_c, "500.00", utworzono=_PO_WPISIE)

    # D: wpłata 50000 gr przed wpisem, wpłata 73000 gr po wpisie, która zrobiła odwrócenie
    # (etap 'rozliczenie'). Gdy takie odwrócenie istnieje, granicą jest najwyższe id wpłaty,
    # więc obie wpłaty są w granicy: podstawa 123000 - 123000 = 0 gr. Gałąź bez odwrócenia
    # dałaby granicę pierwszej wpłaty i podstawę 73000 gr, więc test rozróżnia obie gałęzie.
    rozrachunek_d = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, "FV D"), termin=_TERMIN)
    _rozliczenie(conn, rozrachunek_d, "500.00", utworzono=_PRZED_WPISEM)
    zly_d_dzien_90 = _zly_dlug(
        conn, rozrachunek_d, "dzien_90",
        _roznica(conn, okres_id, data=_DZIEN_90, utworzono=_WPIS_90, opis="D: dzień 90."),
        _DZIEN_90,
    )
    rozliczenie_d = _rozliczenie(conn, rozrachunek_d, "730.00", utworzono=_PO_WPISIE)
    zly_d_rozliczenie = _zly_dlug(
        conn, rozrachunek_d, "rozliczenie",
        _roznica(conn, okres_id, data="2027-07-05", utworzono=_PO_WPISIE, opis="D: odwrócenie."),
        "2027-07-05",
    )

    wiersze_przed = conn.execute("SELECT COUNT(*) FROM zly_dlug_cit").fetchone()[0]
    assert wiersze_przed == 5

    db.migruj(conn)

    assert "0310_zly_dlug_czesci_wplat" in db.zastosowane_migracje(conn)
    assert conn.execute("SELECT COUNT(*) FROM zly_dlug_cit").fetchone()[0] == wiersze_przed
    assert conn.execute(
        "SELECT id, etap, podstawa_grosze, granica_rozliczenia_id, rozliczenie_id"
        " FROM zly_dlug_cit ORDER BY id"
    ).fetchall() == [
        (zly_a, "dzien_90", 123000, 0, None),
        (zly_b, "dzien_90", 73000, rozliczenie_b, None),
        (zly_c, "dzien_90", 123000, 0, None),
        (zly_d_dzien_90, "dzien_90", 0, rozliczenie_d, None),
        (zly_d_rozliczenie, "rozliczenie", None, None, None),
    ]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_po_migracji_wiersz_dalej_jest_niezmienny(stara: sqlite3.Connection):
    """Przebudowa kasuje wyzwalacz razem ze starą tabelą; 0310 musi go odtworzyć."""
    conn = stara
    okres_id = model.okres_dla_daty(conn, _START).id
    rozrachunek = rozr.otworz_rozrachunek(conn, zapis_id=_sprzedaz(conn, "FV N"), termin=_TERMIN)
    _zly_dlug(
        conn, rozrachunek, "dzien_90",
        _roznica(conn, okres_id, data=_DZIEN_90, utworzono=_WPIS_90, opis="N: dzień 90."),
        _DZIEN_90,
    )

    db.migruj(conn)

    with pytest.raises(sqlite3.DatabaseError, match="częścią dowodu podatkowego"):
        conn.execute("UPDATE zly_dlug_cit SET podstawa_grosze = 1")

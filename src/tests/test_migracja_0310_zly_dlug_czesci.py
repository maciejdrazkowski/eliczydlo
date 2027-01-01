"""Migracja 0310 (ulga na złe długi po częściowej zapłacie) na bazie z wierszami sprzed niej.

0310 przebudowuje `zly_dlug_cit`. Wiersz 'dzien_90' musi dostać `podstawa_grosze` i
`granica_rozliczenia_id` już w INSERT ... SELECT: CHECK sprawdza każdy wiersz przy wstawieniu,
więc wpisany NULL odrzuciłby wiersz, zanim wykonałby się jakikolwiek UPDATE. Test podnosi bazę
do 0309, tworzy wpisy ulgi w starym kształcie i sprawdza wartości policzone ręcznie.

Stan 0309 buduje się wprost SQL-em, nie funkcjami programu: program czyta i zapisuje kolumny z
późniejszych migracji (okres obrotowy z 0336 i 0338, dekret z 0325, konto z 0355), więc na bazie
0309 jego funkcje padają. Migracje są kopiowane tylko do 0309, a po ręcznie zbudowanym stanie
stosuje się 0310 i nic dalej, bo późniejsze migracje same przebudowują `zly_dlug_cit` i maskowałyby
błąd 0310.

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
from pathlib import Path

import pytest

from eliczydlo.core import db
from tests.stare_fikstury import oznacz_podmiot

_KONTO_KONTRAHENTA = "200.1122003017"
_OKRES_ID = 1
_OSOBA = "Anna Testowa"

_OPERACJA = "2027-03-01"
_WPLATA = "2027-03-20"
_TERMIN = "2027-03-15"

_DZIEN_90 = "2027-06-29"
_WPIS_90 = "2027-06-29T08:00:00.000Z"
_PRZED_WPISEM = "2027-06-10T08:00:00.000Z"
_PO_WPISIE = "2027-07-05T08:00:00.000Z"


def _migracje_do(tmp_path: Path, ostatnia: str) -> Path:
    """Katalog z migracjami o numerze nie większym niż `ostatnia` (numer to pierwsze cztery znaki nazwy)."""
    katalog = tmp_path / f"migracje_do_{ostatnia}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] <= ostatnia:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _zasiej_stan_0309(conn: sqlite3.Connection) -> None:
    """Okres, plan kont na potrzeby tego testu. Konto analityczne ma kropkę i wskazuje konto nadrzędne."""
    conn.execute(
        "INSERT INTO okres_obrotowy (id, nazwa, data_od, data_do) VALUES (?, '2027', '2027-01-01', '2027-12-31')",
        (_OKRES_ID,),
    )
    conn.executemany(
        "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, numer_nadrzedny, obowiazuje_od)"
        " VALUES (?, ?, ?, ?, ?, ?, '2027-01-01')",
        [
            ("130", "Rachunek bankowy", 1, "bilansowe", "Wn", None),
            ("200", "Rozrachunki z dostawcami", 2, "bilansowe", "dwustronne", None),
            (_KONTO_KONTRAHENTA, "Dostawca testowy", 2, "bilansowe", "dwustronne", "200"),
            ("221", "Należny VAT", 2, "bilansowe", "Ma", None),
            ("700", "Przychody", 7, "wynikowe", "Ma", None),
        ],
    )


@pytest.fixture
def stara(tmp_path: Path):
    conn = db.polacz(tmp_path / "stara.db")
    db.migruj(conn, katalog=_migracje_do(tmp_path, "0309"))
    oznacz_podmiot(conn)
    _zasiej_stan_0309(conn)
    yield conn
    conn.close()


def _dekret(conn: sqlite3.Connection, *, data: str, opis: str, pozycje: list[tuple[str, str, int]]) -> list[int]:
    """Dekret zatwierdzony z zapisami (konto, strona, grosze). Zwraca ID zapisów w kolejności pozycji.

    Jak w programie: najpierw dekret roboczy, potem zapisy, dopiero potem zatwierdzenie, bo wyzwalacze
    sprawdzają bilans i niepustość przy przejściu ze stanu roboczego."""
    numer = conn.execute(
        "SELECT COALESCE(MAX(numer), 0) + 1 FROM dekret WHERE okres_id = ?", (_OKRES_ID,)
    ).fetchone()[0]
    dekret_id = conn.execute(
        "INSERT INTO dekret (okres_id, numer, data_operacji, data_zaksiegowania, opis, osoba_odpowiedzialna)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (_OKRES_ID, numer, data, data, opis, _OSOBA),
    ).lastrowid
    zapisy = [
        conn.execute(
            "INSERT INTO zapis (dekret_id, lp, konto_numer, strona, kwota_grosze) VALUES (?, ?, ?, ?, ?)",
            (dekret_id, lp, konto, strona, grosze),
        ).lastrowid
        for lp, (konto, strona, grosze) in enumerate(pozycje, start=1)
    ]
    conn.execute(
        "UPDATE dekret SET status = 'zatwierdzony', zatwierdzono_ts = ? WHERE id = ?",
        (f"{data}T08:00:00.000Z", dekret_id),
    )
    return zapisy


def _sprzedaz(conn: sqlite3.Connection, opis: str) -> int:
    """Faktura 1230,00 zł: Wn konto rozrachunkowe, Ma przychód i VAT. Zwraca ID zapisu na koncie rozrachunkowym."""
    zapisy = _dekret(
        conn,
        data=_OPERACJA,
        opis=opis,
        pozycje=[(_KONTO_KONTRAHENTA, "Wn", 123000), ("700", "Ma", 100000), ("221", "Ma", 23000)],
    )
    return zapisy[0]


def _wplata(conn: sqlite3.Connection, kwota_grosze: int) -> int:
    """Wpłata na rachunek: Wn 130 (bank), Ma konto rozrachunkowe. Zwraca ID zapisu na koncie rozrachunkowym."""
    zapisy = _dekret(
        conn,
        data=_WPLATA,
        opis="Wpłata",
        pozycje=[("130", "Wn", kwota_grosze), (_KONTO_KONTRAHENTA, "Ma", kwota_grosze)],
    )
    return zapisy[1]


def _rozrachunek(conn: sqlite3.Connection, zapis_id: int) -> int:
    return conn.execute(
        "INSERT INTO rozrachunek (zapis_id, termin) VALUES (?, ?)", (zapis_id, _TERMIN)
    ).lastrowid


def _rozliczenie(conn: sqlite3.Connection, rozrachunek_id: int, kwota_grosze: int, utworzono: str) -> int:
    """Wpłata rozliczona na rozrachunku; zwraca ID wiersza `rozliczenie_rozrachunku`."""
    zapis_id = _wplata(conn, kwota_grosze)
    return conn.execute(
        "INSERT INTO rozliczenie_rozrachunku (rozrachunek_id, zapis_id, kwota_grosze, utworzono_ts)"
        " VALUES (?, ?, ?, ?)",
        (rozrachunek_id, zapis_id, kwota_grosze, utworzono),
    ).lastrowid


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


def test_migracja_liczy_podstawe_i_granice_w_insert_i_zachowuje_wiersze(stara: sqlite3.Connection, tmp_path: Path):
    conn = stara

    # A: dzień 90., bez wpłat. Granica 0 (nie ma rozliczeń), podstawa 123000 gr.
    rozrachunek_a = _rozrachunek(conn, _sprzedaz(conn, "FV A"))
    zly_a = _zly_dlug(
        conn, rozrachunek_a, "dzien_90",
        _roznica(conn, _OKRES_ID, data=_DZIEN_90, utworzono=_WPIS_90, opis="A: dzień 90."),
        _DZIEN_90,
    )

    # B: wpłata 50000 gr przed wpisem 90. dnia. Granica = id tej wpłaty, podstawa
    # 123000 - 50000 = 73000 gr.
    rozrachunek_b = _rozrachunek(conn, _sprzedaz(conn, "FV B"))
    rozliczenie_b = _rozliczenie(conn, rozrachunek_b, 50000, utworzono=_PRZED_WPISEM)
    zly_b = _zly_dlug(
        conn, rozrachunek_b, "dzien_90",
        _roznica(conn, _OKRES_ID, data=_DZIEN_90, utworzono=_WPIS_90, opis="B: dzień 90."),
        _DZIEN_90,
    )

    # C: wpłata 50000 gr po wpisie 90. dnia. Nie wchodzi do granicy (granica 0), podstawa
    # nie pomniejszona: 123000 gr.
    rozrachunek_c = _rozrachunek(conn, _sprzedaz(conn, "FV C"))
    zly_c = _zly_dlug(
        conn, rozrachunek_c, "dzien_90",
        _roznica(conn, _OKRES_ID, data=_DZIEN_90, utworzono=_WPIS_90, opis="C: dzień 90."),
        _DZIEN_90,
    )
    _rozliczenie(conn, rozrachunek_c, 50000, utworzono=_PO_WPISIE)

    # D: wpłata 50000 gr przed wpisem, wpłata 73000 gr po wpisie, która zrobiła odwrócenie
    # (etap 'rozliczenie'). Gdy takie odwrócenie istnieje, granicą jest najwyższe id wpłaty,
    # więc obie wpłaty są w granicy: podstawa 123000 - 123000 = 0 gr. Gałąź bez odwrócenia
    # dałaby granicę pierwszej wpłaty i podstawę 73000 gr, więc test rozróżnia obie gałęzie.
    rozrachunek_d = _rozrachunek(conn, _sprzedaz(conn, "FV D"))
    _rozliczenie(conn, rozrachunek_d, 50000, utworzono=_PRZED_WPISEM)
    zly_d_dzien_90 = _zly_dlug(
        conn, rozrachunek_d, "dzien_90",
        _roznica(conn, _OKRES_ID, data=_DZIEN_90, utworzono=_WPIS_90, opis="D: dzień 90."),
        _DZIEN_90,
    )
    rozliczenie_d = _rozliczenie(conn, rozrachunek_d, 73000, utworzono=_PO_WPISIE)
    zly_d_rozliczenie = _zly_dlug(
        conn, rozrachunek_d, "rozliczenie",
        _roznica(conn, _OKRES_ID, data="2027-07-05", utworzono=_PO_WPISIE, opis="D: odwrócenie."),
        "2027-07-05",
    )

    wiersze_przed = conn.execute("SELECT COUNT(*) FROM zly_dlug_cit").fetchone()[0]
    assert wiersze_przed == 5

    db.migruj(conn, katalog=_migracje_do(tmp_path, "0310"))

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


def test_po_migracji_wiersz_dalej_jest_niezmienny(stara: sqlite3.Connection, tmp_path: Path):
    """Przebudowa kasuje wyzwalacz razem ze starą tabelą; 0310 musi go odtworzyć."""
    conn = stara
    rozrachunek = _rozrachunek(conn, _sprzedaz(conn, "FV N"))
    _zly_dlug(
        conn, rozrachunek, "dzien_90",
        _roznica(conn, _OKRES_ID, data=_DZIEN_90, utworzono=_WPIS_90, opis="N: dzień 90."),
        _DZIEN_90,
    )

    db.migruj(conn, katalog=_migracje_do(tmp_path, "0310"))

    with pytest.raises(sqlite3.DatabaseError, match="częścią dowodu podatkowego"):
        conn.execute("UPDATE zly_dlug_cit SET podstawa_grosze = 1")

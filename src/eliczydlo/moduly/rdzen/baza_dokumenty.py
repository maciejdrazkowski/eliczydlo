"""SQL dokument\u00f3w: czynne wiersze, listy cz\u0119\u015bci, przypi\u0119cia i wycofania, oraz umowy do wyszukiwania.

Funkcje nie otwieraj\u0105 transakcji i nie pisz\u0105 do dziennika, bo robi to us\u0142uga. Czynny dokument to taki,
kt\u00f3rego nie wycofano i kt\u00f3ry nie zosta\u0142 zast\u0105piony nowsz\u0105 wersj\u0105 (`poprzednia_wersja_id`).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.rdzen.dane_dokumenty import CzescDokumentow
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

# Wiersz dokumentu z plikiem, w kolejno\u015bci `_KOLUMNY`.
WierszDokumentu = tuple[
    int, str, int, str, str, str | None, str | None, str | None, str | None, int | None, str, str | None, int | None, str
]

_CZYNNE = (
    "d.wycofano IS NULL AND NOT EXISTS "
    "(SELECT 1 FROM dokument n WHERE n.poprzednia_wersja_id = d.id AND n.wycofano IS NULL)"
)
_KOLUMNY = (
    "d.id, d.rodzaj, d.plik_id, p.klucz, p.nazwa, d.numer_dokumentu, d.nr_ksef, d.kontrahent_nip, "
    "d.data_dokumentu, d.kwota_brutto_gr, d.zrodlo, d.tabela, d.wiersz_id, d.utworzono"
)
_Z_PLIKIEM = "FROM dokument d JOIN plik p ON p.id = d.plik_id"

# Warunek i kolejno\u015b\u0107 ka\u017cdej cz\u0119\u015bci. Dokument bez daty i bez wpisu jest w pierwszej, bez wpisu w drugiej.
# UPO nale\u017cy do wysy\u0142ki, wi\u0119c do dw\u00f3ch cz\u0119\u015bci do za\u0142atwienia si\u0119 nie wlicza.
_CZESCI: dict[CzescDokumentow, tuple[str, str]] = {
    CzescDokumentow.BEZ_DATY: (
        "d.data_dokumentu IS NULL AND d.wiersz_id IS NULL AND d.rodzaj <> 'upo'",
        "d.data_dokumentu, d.id",
    ),
    CzescDokumentow.BEZ_WPISU: (
        "d.data_dokumentu IS NOT NULL AND d.wiersz_id IS NULL AND d.rodzaj <> 'upo'",
        "d.data_dokumentu, d.id",
    ),
    # Przypisane s\u0105 od najnowszych, czyli od ostatnio dodanego.
    CzescDokumentow.PRZYPISANE: ("d.wiersz_id IS NOT NULL", "d.utworzono DESC, d.id DESC"),
}


def czynny(conn: sqlite3.Connection, dokument_id: int) -> WierszDokumentu | None:
    wiersz: WierszDokumentu | None = conn.execute(
        f"SELECT {_KOLUMNY} {_Z_PLIKIEM} WHERE d.id = ? AND {_CZYNNE}", (dokument_id,)
    ).fetchone()
    return wiersz


def lista(conn: sqlite3.Connection, czesc: CzescDokumentow) -> tuple[WierszDokumentu, ...]:
    warunek, porzadek = _CZESCI[czesc]
    wiersze: list[WierszDokumentu] = conn.execute(
        f"SELECT {_KOLUMNY} {_Z_PLIKIEM} WHERE {_CZYNNE} AND ({warunek}) ORDER BY {porzadek}"
    ).fetchall()
    return tuple(wiersze)


def plik_id_po_sha256(conn: sqlite3.Connection, sha256: str) -> int | None:
    wiersz: tuple[int] | None = conn.execute("SELECT id FROM plik WHERE sha256 = ?", (sha256,)).fetchone()
    return None if wiersz is None else wiersz[0]


def dokument_po_pliku(conn: sqlite3.Connection, plik_id: int) -> tuple[int, str | None, str] | None:
    """Wiersz dokumentu tego pliku jako (id, wycofano, utworzono), czynny albo wycofany. `plik_id` jest unikalne."""
    wiersz: tuple[int, str | None, str] | None = conn.execute(
        "SELECT id, wycofano, utworzono FROM dokument WHERE plik_id = ?", (plik_id,)
    ).fetchone()
    return wiersz


def wstaw(conn: sqlite3.Connection, teraz: datetime, naglowek: dict[str, SqlWartosc]) -> int:
    return dodaj_zapis(conn, "dokument", naglowek, teraz=teraz)


def odtworz(conn: sqlite3.Connection, dokument_id: int, wartosci: dict[str, SqlWartosc]) -> None:
    """Przywraca wycofany dokument z nowymi danymi. Zrodlo i numer dokumentu zostaj\u0105 bez zmian."""
    ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in wartosci)
    conn.execute(
        f"UPDATE dokument SET {ustawienia}, wycofano = NULL WHERE id = ?",
        (*wartosci.values(), dokument_id),
    )


def ustaw_powiazanie(conn: sqlite3.Connection, dokument_id: int, tabela: str | None, wiersz_id: int | None) -> None:
    conn.execute("UPDATE dokument SET tabela = ?, wiersz_id = ? WHERE id = ?", (tabela, wiersz_id, dokument_id))


def ustaw_date(conn: sqlite3.Connection, dokument_id: int, data_dokumentu: str) -> None:
    conn.execute("UPDATE dokument SET data_dokumentu = ? WHERE id = ?", (data_dokumentu, dokument_id))


def wycofaj(conn: sqlite3.Connection, dokument_id: int, wycofano: str) -> None:
    conn.execute("UPDATE dokument SET wycofano = ? WHERE id = ?", (wycofano, dokument_id))


def przypiete_inne(conn: sqlite3.Connection, tabela: str, wiersz_id: int, dokument_id: int) -> int:
    """Ile innych czynnych dokument\u00f3w jest przypi\u0119tych do tego wpisu."""
    wynik: tuple[int] = conn.execute(
        f"SELECT COUNT(*) FROM dokument d WHERE d.tabela = ? AND d.wiersz_id = ? AND d.id <> ? AND {_CZYNNE}",
        (tabela, wiersz_id, dokument_id),
    ).fetchone()
    return wynik[0]


def umowy_czynne(conn: sqlite3.Connection) -> tuple[tuple[int, str, str | None], ...]:
    """Umowy i polisy bez wycofania jako (id, nazwa, numer)."""
    wiersze: list[tuple[int, str, str | None]] = conn.execute(
        "SELECT id, nazwa, numer FROM umowa WHERE wycofano IS NULL ORDER BY id"
    ).fetchall()
    return tuple(wiersze)


def umowa_czynna(conn: sqlite3.Connection, umowa_id: int) -> tuple[int, str, str | None] | None:
    wiersz: tuple[int, str, str | None] | None = conn.execute(
        "SELECT id, nazwa, numer FROM umowa WHERE id = ? AND wycofano IS NULL", (umowa_id,)
    ).fetchone()
    return wiersz

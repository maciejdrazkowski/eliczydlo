"""SQL kartoteki osób, okien wspólników i numeru podmiotu. Reguł tu nie ma, sprawdza je usługa.

Zapisy działają w transakcji, którą otwiera wołający. Dziennik pisze usługa w tej samej transakcji.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.baza.zapis import dodaj_zapis

# Okno bez końca zapisuje się jako dzień daleki w przyszłości, żeby porównania działały bez NULL.
_KONIEC_SWIATA = "9999-12-31"


def _wiersze(conn: sqlite3.Connection, sql: str, parametry: Sequence[SqlWartosc]) -> tuple[sqlite3.Row, ...]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return tuple(kursor.execute(sql, tuple(parametry)).fetchall())


def osoba_wiersz(conn: sqlite3.Connection, osoba_id: int) -> sqlite3.Row | None:
    wiersze = _wiersze(conn, "SELECT * FROM osoba WHERE id = ?", (osoba_id,))
    return wiersze[0] if wiersze else None


def osoby_wiersze(conn: sqlite3.Connection, rola: str | None) -> tuple[sqlite3.Row, ...]:
    if rola is None:
        return _wiersze(conn, "SELECT * FROM osoba ORDER BY id", ())
    return _wiersze(conn, "SELECT * FROM osoba WHERE rola = ? ORDER BY id", (rola,))


def pesel_zajety(conn: sqlite3.Connection, pesel: str, osoba_id: int | None) -> bool:
    return bool(_wiersze(conn, "SELECT 1 FROM osoba WHERE pesel = ? AND id IS NOT ?", (pesel, osoba_id)))


def czynny_wlasciciel_inny(conn: sqlite3.Connection, osoba_id: int | None) -> bool:
    return bool(
        _wiersze(
            conn,
            "SELECT 1 FROM osoba WHERE rola = 'wlasciciel' AND wycofano IS NULL AND id IS NOT ?",
            (osoba_id,),
        )
    )


def wstaw_osobe(conn: sqlite3.Connection, teraz: datetime, wartosci: Mapping[str, SqlWartosc]) -> int:
    return dodaj_zapis(conn, "osoba", wartosci, teraz=teraz)


def zmien_osobe(conn: sqlite3.Connection, osoba_id: int, wartosci: Mapping[str, SqlWartosc]) -> None:
    _aktualizuj(conn, "osoba", osoba_id, wartosci)


def ustaw_wycofanie(conn: sqlite3.Connection, osoba_id: int, wycofano: str | None) -> None:
    _aktualizuj(conn, "osoba", osoba_id, {"wycofano": wycofano})


def regon_podmiotu(conn: sqlite3.Connection) -> str | None:
    wiersze = _wiersze(conn, "SELECT regon FROM podmiot WHERE id = 1", ())
    if not wiersze or wiersze[0]["regon"] is None:
        return None
    return str(wiersze[0]["regon"])


def wspolnik_wiersz(conn: sqlite3.Connection, wspolnik_id: int) -> sqlite3.Row | None:
    wiersze = _wiersze(conn, "SELECT * FROM wspolnik WHERE id = ?", (wspolnik_id,))
    return wiersze[0] if wiersze else None


def wspolnicy_na_dzien(conn: sqlite3.Connection, dzien: date) -> tuple[sqlite3.Row, ...]:
    return wspolnicy_zachodzacy(conn, dzien, dzien)


def wspolnicy_zachodzacy(conn: sqlite3.Connection, od: date, do: date) -> tuple[sqlite3.Row, ...]:
    # Okno zachodzi na przedział, gdy zaczęło się nie po `do` i nie skończyło się przed `od`.
    return _wiersze(
        conn,
        'SELECT * FROM wspolnik WHERE od <= ? AND COALESCE("do", ?) >= ? ORDER BY id',
        (do.isoformat(), _KONIEC_SWIATA, od.isoformat()),
    )


def okna_osoby_zachodzace(conn: sqlite3.Connection, osoba_id: int, od: date, do: date) -> tuple[sqlite3.Row, ...]:
    return _wiersze(
        conn,
        'SELECT * FROM wspolnik WHERE osoba_id = ? AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY od, id',
        (osoba_id, do.isoformat(), _KONIEC_SWIATA, od.isoformat()),
    )


def okna_osoby(conn: sqlite3.Connection, osoba_id: int) -> tuple[sqlite3.Row, ...]:
    return _wiersze(conn, "SELECT * FROM wspolnik WHERE osoba_id = ? ORDER BY od, id", (osoba_id,))


def okna_bez_osoby(conn: sqlite3.Connection, nazwa: str) -> tuple[sqlite3.Row, ...]:
    # Okna ze starej bazy nie mają numeru osoby, więc wiąże się je z osobą po imieniu i nazwisku.
    return _wiersze(conn, "SELECT * FROM wspolnik WHERE osoba_id IS NULL AND nazwa = ? ORDER BY id", (nazwa,))


def powiaz_okno_z_osoba(conn: sqlite3.Connection, wspolnik_id: int, osoba_id: int) -> None:
    conn.execute("UPDATE wspolnik SET osoba_id = ? WHERE id = ?", (osoba_id, wspolnik_id))


def okno_osoby_na_dzien(conn: sqlite3.Connection, osoba_id: int, dzien: date) -> sqlite3.Row | None:
    # Szukane po numerze osoby, bez nazwy: nazwa w oknie zostaje ze dnia jego otwarcia, a zmiana nazwiska ją zmienia.
    wiersze = _wiersze(
        conn,
        'SELECT * FROM wspolnik WHERE osoba_id = ? AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY id',
        (osoba_id, dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    )
    return wiersze[0] if wiersze else None


def okno_po_dniu(conn: sqlite3.Connection, osoba_id: int, dzien: date) -> bool:
    return bool(
        _wiersze(conn, "SELECT 1 FROM wspolnik WHERE osoba_id = ? AND od > ? LIMIT 1", (osoba_id, dzien.isoformat()))
    )


def okno_na_dzien(conn: sqlite3.Connection, klucz: Mapping[str, SqlWartosc], dzien: date) -> sqlite3.Row | None:
    return na_dzien(conn, "wspolnik", dzien, klucz)


def zmien_okno(
    conn: sqlite3.Connection,
    klucz: Mapping[str, SqlWartosc],
    od: date,
    wartosci: Mapping[str, SqlWartosc],
    teraz: datetime,
) -> int:
    return zmien_od(conn, "wspolnik", od, wartosci, klucz, teraz=teraz)


def zamknij_okno(conn: sqlite3.Connection, wspolnik_id: int, ostatni_dzien: date) -> None:
    conn.execute('UPDATE wspolnik SET "do" = ? WHERE id = ?', (ostatni_dzien.isoformat(), wspolnik_id))


def wszystkie_wspolnicy(conn: sqlite3.Connection) -> tuple[sqlite3.Row, ...]:
    return _wiersze(conn, "SELECT * FROM wspolnik ORDER BY id", ())


def zmien_nazwe_okna(
    conn: sqlite3.Connection,
    wspolnik: sqlite3.Row,
    od: date,
    nazwa: str,
    wartosci: Mapping[str, SqlWartosc],
    teraz: datetime,
) -> int:
    """Okno tej samej osoby pod nowym imieniem i nazwiskiem od dnia `od`.

    Stare okno kończy się dzień przed `od`, a nowe przejmuje jego koniec. Dzięki temu w żadnym dniu nie obowiązują
    dwa okna tej osoby i jej udział się nie podwaja. Okno zaczynające się dokładnie w `od` zmienia nazwę w miejscu,
    bo okno od dnia `od` do dnia przed nim nie byłoby poprawne.
    """
    wiersz_id = int(wspolnik["id"])
    if wspolnik["od"] == od.isoformat():
        _aktualizuj(conn, "wspolnik", wiersz_id, {"nazwa": nazwa, **wartosci})
        return wiersz_id
    conn.execute('UPDATE wspolnik SET "do" = ? WHERE id = ?', ((od - timedelta(days=1)).isoformat(), wiersz_id))
    kolumny: dict[str, SqlWartosc] = {
        "nazwa": nazwa,
        "osoba_id": wspolnik["osoba_id"],
        "od": od.isoformat(),
        "do": wspolnik["do"],
        "utworzono": chwila_utc(teraz),
        **wartosci,
    }
    nazwy = ", ".join(f'"{kolumna}"' for kolumna in kolumny)
    znaki = ", ".join("?" for _ in kolumny)
    kursor = conn.execute(f"INSERT INTO wspolnik ({nazwy}) VALUES ({znaki})", tuple(kolumny.values()))
    nowy_id = kursor.lastrowid
    if nowy_id is None:
        raise RuntimeError("Wstawienie do wspolnik nie oddało numeru wiersza.")
    return nowy_id


def otworz_okno(conn: sqlite3.Connection, wspolnik_id: int) -> None:
    conn.execute('UPDATE wspolnik SET "do" = NULL WHERE id = ?', (wspolnik_id,))


def _aktualizuj(conn: sqlite3.Connection, tabela: str, wiersz_id: int, wartosci: Mapping[str, SqlWartosc]) -> None:
    if not wartosci:
        return
    # Nazwy kolumn pochodzą z kodu tych funkcji, nigdy od użytkownika, więc składanie SQL jest bezpieczne.
    ustawienia = ", ".join(f'"{kolumna}" = ?' for kolumna in wartosci)
    conn.execute(f"UPDATE {tabela} SET {ustawienia} WHERE id = ?", (*wartosci.values(), wiersz_id))

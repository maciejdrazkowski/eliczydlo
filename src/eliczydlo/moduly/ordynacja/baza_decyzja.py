"""SQL kartoteki decyzji organu i rat: tabele `decyzja_organu` i `rata`, odczyt wpłat na raty. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_decyzja import (
    DecyzjaOrganu,
    NosicielRat,
    NowaRata,
    Rata,
    Zobowiazanie67a,
    ZapiszDecyzje,
)
from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Wiersz tak jak zwraca SELECT z `_KOLUMNY_DECYZJI`.
type _Decyzja = tuple[int, str, str, int | None, str, str, int, int | None, str | None]
# Wiersz tak jak zwraca SELECT z `_KOLUMNY_RATY`.
type _Rata = tuple[int, int | None, int | None, int, str, str, int, int | None]

_KOLUMNY_DECYZJI = (
    "id, zobowiazanie, okres, osoba_id, rodzaj, data_decyzji, kwota_gr, oplata_prolongacyjna_gr, termin_pierwotny"
)
_KOLUMNY_RATY = "id, decyzja_organu_id, podatek_lokalny_id, nr, termin_podany, termin, kwota_gr, w_tym_odsetki_gr"


def _czynna(tabela: str) -> str:
    # Rata czynna nie jest cofnięciem i nie ma cofnięcia. Cofnięcie zostawia pierwotny wiersz, więc filtr działa na obu.
    return (
        f"{tabela}.cofa_id IS NULL AND {tabela}.id NOT IN "
        "(SELECT cofa_id FROM rata WHERE cofa_id IS NOT NULL)"
    )


def _kolumna(nosiciel: NosicielRat) -> str:
    match nosiciel:
        case NosicielRat.DECYZJA_ORGANU:
            return "decyzja_organu_id"
        case NosicielRat.PODATEK_LOKALNY:
            return "podatek_lokalny_id"
        case _:
            assert_never(nosiciel)


def dodaj_decyzje(conn: sqlite3.Connection, p: ZapiszDecyzje, osoba_id: int | None, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, osoba_id, rodzaj, wniosek, data_decyzji, doreczono, "
        "kwota_gr, oplata_prolongacyjna_gr, termin_pierwotny, uwagi, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.zobowiazanie.value,
            p.okres,
            osoba_id,
            p.rodzaj.value,
            None if p.wniosek is None else p.wniosek.isoformat(),
            p.data_decyzji.isoformat(),
            None if p.doreczono is None else p.doreczono.isoformat(),
            na_grosze(p.kwota),
            None if p.oplata_prolongacyjna is None else na_grosze(p.oplata_prolongacyjna),
            p.termin_pierwotny.isoformat(),
            p.uwagi,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wczytaj_decyzje(conn: sqlite3.Connection, decyzja_id: int) -> DecyzjaOrganu | None:
    wiersz: _Decyzja | None = conn.execute(
        f"SELECT {_KOLUMNY_DECYZJI} FROM decyzja_organu WHERE id = ? AND wycofano IS NULL", (decyzja_id,)
    ).fetchone()
    return None if wiersz is None else _decyzja(wiersz)


def czynna_decyzja(
    conn: sqlite3.Connection, zobowiazanie: Zobowiazanie67a, okres: str, osoba_id: int | None
) -> DecyzjaOrganu | None:
    # Brak wspólnika to 0 w indeksie, więc firma i JDG szukają tej samej decyzji.
    wiersz: _Decyzja | None = conn.execute(
        f"SELECT {_KOLUMNY_DECYZJI} FROM decyzja_organu "
        "WHERE zobowiazanie = ? AND okres = ? AND ifnull(osoba_id, 0) = ifnull(?, 0) AND wycofano IS NULL",
        (zobowiazanie.value, okres, osoba_id),
    ).fetchone()
    return None if wiersz is None else _decyzja(wiersz)


def czynne_decyzje(conn: sqlite3.Connection) -> tuple[DecyzjaOrganu, ...]:
    wiersze: list[_Decyzja] = conn.execute(
        f"SELECT {_KOLUMNY_DECYZJI} FROM decyzja_organu WHERE wycofano IS NULL ORDER BY id"
    ).fetchall()
    return tuple(_decyzja(wiersz) for wiersz in wiersze)


def wycofaj_decyzje(conn: sqlite3.Connection, decyzja_id: int, powod: str, teraz: datetime) -> None:
    # Kartoteka zostaje w bazie, więc wycofanie to tylko ustawienie znacznika i powodu.
    conn.execute(
        "UPDATE decyzja_organu SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (chwila_utc(teraz), powod, decyzja_id),
    )


def dodaj_rate(
    conn: sqlite3.Connection,
    nosiciel: NosicielRat,
    nosiciel_id: int,
    rata: NowaRata,
    termin: date,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        f"INSERT INTO rata ({_kolumna(nosiciel)}, nr, termin_podany, termin, kwota_gr, w_tym_odsetki_gr, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            nosiciel_id,
            rata.nr,
            rata.termin_podany.isoformat(),
            termin.isoformat(),
            na_grosze(rata.kwota),
            na_grosze(rata.w_tym_odsetki),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def raty_czynne(conn: sqlite3.Connection, nosiciel: NosicielRat, nosiciel_id: int) -> tuple[Rata, ...]:
    wiersze: list[_Rata] = conn.execute(
        f"SELECT {_KOLUMNY_RATY} FROM rata WHERE {_kolumna(nosiciel)} = ? AND {_czynna('rata')} ORDER BY nr",
        (nosiciel_id,),
    ).fetchall()
    return tuple(_rata(wiersz) for wiersz in wiersze)


def wczytaj_rate(conn: sqlite3.Connection, rata_id: int) -> Rata | None:
    wiersz: _Rata | None = conn.execute(
        f"SELECT {_KOLUMNY_RATY} FROM rata WHERE id = ? AND {_czynna('rata')}", (rata_id,)
    ).fetchone()
    return None if wiersz is None else _rata(wiersz)


def raty_czynne_decyzji(conn: sqlite3.Connection) -> tuple[tuple[Rata, DecyzjaOrganu], ...]:
    # Jedno zapytanie dla wszystkich czynnych decyzji, żeby lista zobowiązań nie czytała rat po jednej.
    pary: list[tuple[_Rata, _Decyzja]] = []
    zapytanie = (
        "SELECT r.id, r.decyzja_organu_id, r.podatek_lokalny_id, r.nr, r.termin_podany, r.termin, "
        "r.kwota_gr, r.w_tym_odsetki_gr, d.id, d.zobowiazanie, d.okres, d.osoba_id, d.rodzaj, "
        "d.data_decyzji, d.kwota_gr, d.oplata_prolongacyjna_gr, d.termin_pierwotny "
        "FROM rata r JOIN decyzja_organu d ON d.id = r.decyzja_organu_id "
        f"WHERE d.wycofano IS NULL AND {_czynna('r')} ORDER BY d.id, r.nr"
    )
    for wiersz in conn.execute(zapytanie).fetchall():
        pary.append((wiersz[:8], wiersz[8:]))
    return tuple((_rata(rata), _decyzja(decyzja)) for rata, decyzja in pary)


def wplaty_raty(conn: sqlite3.Connection, rata_id: int) -> tuple[WplataRaty, ...]:
    # Dzień i kolejność zapisu decydują, która wpłata dopełniła ratę.
    wiersze: list[tuple[int, str, int]] = conn.execute(
        "SELECT id, data, kwota_gr FROM decyzja_organu_wplata WHERE rata_id = ? ORDER BY data, id",
        (rata_id,),
    ).fetchall()
    return tuple(
        WplataRaty(id=id_, rata_id=rata_id, data=date.fromisoformat(data), kwota=z_groszy(kwota)) for id_, data, kwota in wiersze
    )


def cofnij_raty(
    conn: sqlite3.Connection,
    nosiciel: NosicielRat,
    nosiciel_id: int,
    powod: str,
    teraz: datetime,
) -> None:
    # Cofnięcie to nowy wiersz z `cofa_id`, więc każda czynna rata dostaje swoje cofnięcie.
    for rata in raty_czynne(conn, nosiciel, nosiciel_id):
        conn.execute(
            f"INSERT INTO rata ({_kolumna(nosiciel)}, nr, termin_podany, termin, kwota_gr, w_tym_odsetki_gr, "
            "utworzono, cofa_id, powod_cofniecia) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                nosiciel_id,
                rata.nr,
                rata.termin_podany.isoformat(),
                rata.termin.isoformat(),
                na_grosze(rata.kwota),
                None if rata.w_tym_odsetki is None else na_grosze(rata.w_tym_odsetki),
                chwila_utc(teraz),
                rata.id,
                powod,
            ),
        )


def _decyzja(wiersz: _Decyzja) -> DecyzjaOrganu:
    (id_, zobowiazanie, okres, osoba_id, rodzaj, data_decyzji, kwota, oplata, termin_pierwotny) = wiersz
    return DecyzjaOrganu(
        id=id_,
        zobowiazanie=Zobowiazanie67a(zobowiazanie),
        okres=okres,
        osoba_id=osoba_id,
        rodzaj=RodzajUlgi(rodzaj),
        data_decyzji=date.fromisoformat(data_decyzji),
        kwota=z_groszy(kwota),
        oplata_prolongacyjna=None if oplata is None else z_groszy(oplata),
        termin_pierwotny=None if termin_pierwotny is None else date.fromisoformat(termin_pierwotny),
    )


def _rata(wiersz: _Rata) -> Rata:
    (id_, decyzja_id, podatek_id, nr, termin_podany, termin, kwota, w_tym_odsetki) = wiersz
    # Schemat wymaga dokładnie jednego nosiciela, więc brak obu to błąd bazy, a nie dane użytkownika.
    if decyzja_id is not None:
        nosiciel, nosiciel_id = NosicielRat.DECYZJA_ORGANU, decyzja_id
    elif podatek_id is not None:
        nosiciel, nosiciel_id = NosicielRat.PODATEK_LOKALNY, podatek_id
    else:
        raise ValueError(f"Rata {id_} nie ma nosiciela, a schemat tego zabrania.")
    return Rata(
        id=id_,
        nosiciel=nosiciel,
        nosiciel_id=nosiciel_id,
        nr=nr,
        termin_podany=date.fromisoformat(termin_podany),
        termin=date.fromisoformat(termin),
        kwota=z_groszy(kwota),
        w_tym_odsetki=None if w_tym_odsetki is None else z_groszy(w_tym_odsetki),
    )

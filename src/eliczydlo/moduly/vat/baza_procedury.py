"""SQL zestawienia IOSS (`vat_ioss_pozycja`). Okna OSS, IOSS i SME są w `baza_sme`. Bez reguł i bez dziennika."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from eliczydlo.silnik.baza.chwila import chwila_utc

TABELA = "vat_ioss_pozycja"
_KOLUMNY = "id, okres, kraj, stawka, waluta, podstawa_wal, podatek_wal, rodzaj_zapisu, koryguje_id"
_GROSZ = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class PozycjaIoss:
    id: int
    okres: str
    kraj: str
    stawka: str
    waluta: str
    podstawa: str
    podatek: str
    rodzaj_zapisu: str
    koryguje_id: int | None


def kwota_tekst(kwota: Decimal) -> str:
    # Kwota do kolumny TEXT, zawsze z dwoma miejscami po przecinku. Zero odejmowane od zera nie daje `-0.00`.
    return f"{kwota.quantize(_GROSZ):f}"


def _pozycja(wiersz: tuple[object, ...]) -> PozycjaIoss:
    id_, okres, kraj, stawka, waluta, podstawa, podatek, rodzaj, koryguje = wiersz
    return PozycjaIoss(
        id=_int(id_),
        okres=_tekst(okres),
        kraj=_tekst(kraj),
        stawka=_tekst(stawka),
        waluta=_tekst(waluta),
        podstawa=_tekst(podstawa),
        podatek=_tekst(podatek),
        rodzaj_zapisu=_tekst(rodzaj),
        koryguje_id=None if koryguje is None else _int(koryguje),
    )


def _tekst(wartosc: object) -> str:
    # Kolumny tekstowe NOT NULL zawsze zwracają napis, inny typ to błąd bazy, nie dane użytkownika.
    if not isinstance(wartosc, str):
        raise ValueError("Kolumna tekstowa z innym typem to błąd bazy.")
    return wartosc


def _int(wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError("Kolumna liczbowa z innym typem to błąd bazy.")
    return wartosc


def wstaw_pozycje(
    conn: sqlite3.Connection,
    teraz: datetime,
    okres: str,
    kraj: str,
    stawka: str,
    waluta: str,
    podstawa: Decimal,
    podatek: Decimal,
) -> int:
    kursor = conn.execute(
        f"INSERT INTO {TABELA} (okres, kraj, stawka, waluta, podstawa_wal, podatek_wal, rodzaj_zapisu, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, 'pierwotny', ?)",
        (okres, kraj, stawka, waluta, kwota_tekst(podstawa), kwota_tekst(podatek), chwila_utc(teraz)),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise RuntimeError(f"Wstawienie do {TABELA} nie oddało numeru wiersza.")
    return wiersz_id


def wstaw_storno(conn: sqlite3.Connection, teraz: datetime, pierwotna: PozycjaIoss, powod: str) -> int:
    # Storno ma te same identyfikatory co wpis, a kwoty z przeciwnym znakiem, więc znosi go do zera.
    kursor = conn.execute(
        f"INSERT INTO {TABELA} (okres, kraj, stawka, waluta, podstawa_wal, podatek_wal, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, ?, ?, ?, ?, ?, 'storno', ?, ?, ?)",
        (
            pierwotna.okres,
            pierwotna.kraj,
            pierwotna.stawka,
            pierwotna.waluta,
            kwota_tekst(Decimal(0) - Decimal(pierwotna.podstawa)),
            kwota_tekst(Decimal(0) - Decimal(pierwotna.podatek)),
            pierwotna.id,
            powod,
            chwila_utc(teraz),
        ),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise RuntimeError(f"Wstawienie do {TABELA} nie oddało numeru wiersza.")
    return wiersz_id


def pozycja(conn: sqlite3.Connection, wpis_id: int) -> PozycjaIoss | None:
    wiersz: tuple[object, ...] | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA} WHERE id = ?", (wpis_id,)
    ).fetchone()
    return None if wiersz is None else _pozycja(wiersz)


def czynne(conn: sqlite3.Connection) -> tuple[PozycjaIoss, ...]:
    # Czynny jest pierwotny wpis, którego nie zniosło storno.
    wiersze: list[tuple[object, ...]] = conn.execute(
        f"SELECT {_KOLUMNY} FROM {TABELA} AS p WHERE p.rodzaj_zapisu = 'pierwotny' AND NOT EXISTS "
        "(SELECT 1 FROM vat_ioss_pozycja AS s WHERE s.koryguje_id = p.id AND s.rodzaj_zapisu = 'storno') "
        "ORDER BY p.okres, p.id"
    ).fetchall()
    return tuple(_pozycja(wiersz) for wiersz in wiersze)


def ustaw_od(conn: sqlite3.Connection, procedura_id: int, od: str) -> None:
    # Poprawa daty okna nie zmienia historii: wiersz okna nie ma zapisu, który by ją chronił, a nakładanie pilnuje wyzwalacz.
    conn.execute("UPDATE vat_procedura SET od = ? WHERE id = ?", (od, procedura_id))


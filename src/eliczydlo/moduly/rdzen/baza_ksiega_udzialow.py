"""SQL księgi udziałów: wspólnicy i ruchy udziałów, także ich cofnięcia.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa. Grosze powstają tu z kwot w `Decimal`,
a mnożnik dywidendy idzie do bazy jako tekst, żeby `1` i `1,0` dawały jedną grupę w sumie.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kwoty import na_grosze

TABELA_UDZIALOWCA = "udzialowiec"
TABELA_RUCHU = "udzial_ruch"

# Czynny ruch to taki, którego nie cofnięto. Cofnięcie jest osobnym wierszem z `cofa_id`.
_CZYNNE = "u.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM udzial_ruch AS c WHERE c.cofa_id = u.id)"
_KOLUMNY_RUCHU = (
    "u.id, u.udzialowiec_id, u.rodzaj, u.dzien_skuteczny, u.liczba, u.wartosc_nominalna_gr, "
    "u.glosow_na_udzial, u.mnoznik_dywidendy, u.uprzywilejowanie_likwidacja, u.zdarzenie_id, u.zmiana_id, "
    "u.obliczenie_id"
)
_KOLUMNY_UDZIALOWCA = "id, nazwa, osoba_fizyczna, osoba_id, adres, to_spolka, wycofano"

type _WierszUdzialowca = tuple[int, str, int, int | None, str | None, int, str | None]
type _WierszRuchu = tuple[
    int, int, str, str, int, int, int, str, int, int | None, int | None, int | None
]


@dataclass(frozen=True, slots=True)
class UdzialowiecWiersz:
    id: int
    nazwa: str
    osoba_fizyczna: bool
    osoba_id: int | None
    adres: str | None
    to_spolka: bool
    wycofany: bool


@dataclass(frozen=True, slots=True)
class RuchWiersz:
    id: int
    udzialowiec_id: int
    rodzaj: str
    dzien_skuteczny: date
    liczba: int
    wartosc_nominalna_gr: int
    glosow_na_udzial: int
    mnoznik_dywidendy: str
    uprzywilejowanie_likwidacja: bool
    zdarzenie_id: int | None
    zmiana_id: int | None
    obliczenie_id: int | None


def udzialowiec(conn: sqlite3.Connection, udzialowiec_id: int) -> UdzialowiecWiersz | None:
    wiersz: _WierszUdzialowca | None = conn.execute(
        f"SELECT {_KOLUMNY_UDZIALOWCA} FROM udzialowiec WHERE id = ?", (udzialowiec_id,)
    ).fetchone()
    return None if wiersz is None else _udzialowiec(wiersz)


def spolka_wlasna(conn: sqlite3.Connection) -> int | None:
    # Najwyżej jeden czynny wiersz spółki jako wspólnika, pilnuje go indeks `uq_udzialowiec_spolka`.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM udzialowiec WHERE to_spolka = 1 AND wycofano IS NULL"
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def ma_ruchy(conn: sqlite3.Connection, udzialowiec_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM udzial_ruch WHERE udzialowiec_id = ? LIMIT 1", (udzialowiec_id,)
    ).fetchone()
    return wiersz is not None


def wstaw_udzialowca(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    nazwa: str,
    osoba_fizyczna: bool,
    osoba_id: int | None,
    adres: str | None,
    to_spolka: bool,
) -> int:
    return dodaj_zapis(
        conn,
        TABELA_UDZIALOWCA,
        {
            "nazwa": nazwa,
            "osoba_fizyczna": int(osoba_fizyczna),
            "osoba_id": osoba_id,
            "adres": adres,
            "to_spolka": int(to_spolka),
        },
        teraz=teraz,
    )


def ustaw_osobe(conn: sqlite3.Connection, udzialowiec_id: int, osoba_id: int) -> None:
    # Powiązanie nie tworzy historii, bo zmiana wspólnika to nowy wiersz, a tu poprawiamy tylko łącze do osoby.
    conn.execute("UPDATE udzialowiec SET osoba_id = ? WHERE id = ?", (osoba_id, udzialowiec_id))


def ustaw_wycofanie(conn: sqlite3.Connection, udzialowiec_id: int, teraz: datetime) -> None:
    conn.execute(
        "UPDATE udzialowiec SET wycofano = ? WHERE id = ?", (chwila_utc(teraz), udzialowiec_id)
    )


def czynne_ruchy(conn: sqlite3.Connection) -> tuple[RuchWiersz, ...]:
    wiersze: list[_WierszRuchu] = conn.execute(
        f"SELECT {_KOLUMNY_RUCHU} FROM udzial_ruch AS u WHERE {_CZYNNE} ORDER BY u.dzien_skuteczny, u.id"
    ).fetchall()
    return tuple(_ruch(wiersz) for wiersz in wiersze)


def czynny_ruch(conn: sqlite3.Connection, ruch_id: int) -> RuchWiersz | None:
    wiersz: _WierszRuchu | None = conn.execute(
        f"SELECT {_KOLUMNY_RUCHU} FROM udzial_ruch AS u WHERE u.id = ? AND {_CZYNNE}", (ruch_id,)
    ).fetchone()
    return None if wiersz is None else _ruch(wiersz)


def ruchy_obliczenia(conn: sqlite3.Connection, obliczenie_id: int) -> tuple[RuchWiersz, ...]:
    wiersze: list[_WierszRuchu] = conn.execute(
        f"SELECT {_KOLUMNY_RUCHU} FROM udzial_ruch AS u WHERE u.obliczenie_id = ? AND {_CZYNNE} ORDER BY u.id",
        (obliczenie_id,),
    ).fetchall()
    return tuple(_ruch(wiersz) for wiersz in wiersze)


def wstaw_ruch(
    conn: sqlite3.Connection,
    teraz: datetime,
    *,
    udzialowiec_id: int,
    rodzaj: str,
    dzien_czynnosci: date,
    dzien_skuteczny: date,
    liczba: int,
    wartosc_nominalna: Decimal,
    glosow_na_udzial: int,
    mnoznik_dywidendy: Decimal,
    uprzywilejowanie_likwidacja: bool,
    zdarzenie_id: int | None,
    obliczenie_id: int | None,
) -> int:
    return dodaj_zapis(
        conn,
        TABELA_RUCHU,
        {
            "udzialowiec_id": udzialowiec_id,
            "rodzaj": rodzaj,
            "dzien_czynnosci": dzien_czynnosci.isoformat(),
            "dzien_skuteczny": dzien_skuteczny.isoformat(),
            "liczba": liczba,
            "wartosc_nominalna_gr": na_grosze(wartosc_nominalna),
            "glosow_na_udzial": glosow_na_udzial,
            "mnoznik_dywidendy": _dziesietny(mnoznik_dywidendy),
            "uprzywilejowanie_likwidacja": int(uprzywilejowanie_likwidacja),
            "kapital_rezerwowy": None,
            "zdarzenie_id": zdarzenie_id,
            "zmiana_id": None,
            "obliczenie_id": obliczenie_id,
        },
        teraz=teraz,
    )


def cofnij_ruch(conn: sqlite3.Connection, teraz: datetime, ruch_id: int, powod: str) -> int:
    return cofnij(conn, TABELA_RUCHU, ruch_id, powod=powod, teraz=teraz)


def _dziesietny(wartosc: Decimal) -> str:
    # `normalize` zdejmuje zera po przecinku, więc 1 i 1,0 trafiają do tej samej grupy.
    return format(wartosc.normalize(), "f")


def _udzialowiec(wiersz: _WierszUdzialowca) -> UdzialowiecWiersz:
    id_, nazwa, osoba_fizyczna, osoba_id, adres, to_spolka, wycofano = wiersz
    return UdzialowiecWiersz(
        id=id_,
        nazwa=nazwa,
        osoba_fizyczna=bool(osoba_fizyczna),
        osoba_id=osoba_id,
        adres=adres,
        to_spolka=bool(to_spolka),
        wycofany=wycofano is not None,
    )


def _ruch(wiersz: _WierszRuchu) -> RuchWiersz:
    (
        id_,
        udzialowiec_id,
        rodzaj,
        dzien_skuteczny,
        liczba,
        wartosc_nominalna_gr,
        glosow_na_udzial,
        mnoznik_dywidendy,
        uprzywilejowanie_likwidacja,
        zdarzenie_id,
        zmiana_id,
        obliczenie_id,
    ) = wiersz
    return RuchWiersz(
        id=id_,
        udzialowiec_id=udzialowiec_id,
        rodzaj=rodzaj,
        dzien_skuteczny=date.fromisoformat(dzien_skuteczny),
        liczba=liczba,
        wartosc_nominalna_gr=wartosc_nominalna_gr,
        glosow_na_udzial=glosow_na_udzial,
        mnoznik_dywidendy=mnoznik_dywidendy,
        uprzywilejowanie_likwidacja=bool(uprzywilejowanie_likwidacja),
        zdarzenie_id=zdarzenie_id,
        zmiana_id=zmiana_id,
        obliczenie_id=obliczenie_id,
    )

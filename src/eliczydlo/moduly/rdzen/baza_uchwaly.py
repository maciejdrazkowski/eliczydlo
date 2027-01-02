"""SQL uchwał wspólników: wiersze `uchwala_wspolnikow` i szukanie zapisów, które korzystają z uchwały.

Funkcje nie otwierają transakcji i nie piszą do dziennika. Zapisy robi usługa w transakcji.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_uchwaly import FormaProtokolu, RodzajUchwaly, TrybUchwaly, ZapiszUchwale
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

TABELA = "uchwala_wspolnikow"

# Czynny wiersz to taki, którego nie cofnięto, a wiersz cofający nie jest uchwałą.
_CZYNNE = "u.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM uchwala_wspolnikow AS c WHERE c.cofa_id = u.id)"

_SELEKT = (
    "SELECT u.id, u.dzien, u.rodzaj, u.tryb, u.forma, u.tresc, u.bilans, u.kwota_gr, u.glosy_za, "
    "u.glosy_przeciw, u.glosy_wstrzymane, u.podjeta, u.wpisano_do_ksiegi, u.obliczenie_id, "
    "EXISTS (SELECT 1 FROM uchwala_wspolnikow AS c WHERE c.cofa_id = u.id) "
    "FROM uchwala_wspolnikow AS u"
)

type _Wiersz = tuple[
    int, str, str, str, str, str, str | None, int | None, int | None, int | None, int | None, int, str | None, int, int
]


@dataclass(frozen=True, slots=True)
class Rekord:
    """Wiersz uchwały tak, jak go czyta baza. `wycofano` znaczy, że ma wiersz cofający."""

    id: int
    dzien: date
    rodzaj: RodzajUchwaly
    tryb: TrybUchwaly
    forma: FormaProtokolu
    tresc: str
    bilans: date | None
    kwota: Decimal | None
    glosy_za: int | None
    glosy_przeciw: int | None
    glosy_wstrzymane: int | None
    podjeta: bool
    wpisano_do_ksiegi: date | None
    obliczenie_id: int
    wycofano: bool


def wstaw(conn: sqlite3.Connection, teraz: datetime, p: ZapiszUchwale, podjeta: bool, obliczenie_id: int) -> int:
    return dodaj_zapis(conn, TABELA, _naglowek(p, podjeta, obliczenie_id), teraz=teraz)


def cofnij_uchwale(conn: sqlite3.Connection, teraz: datetime, uchwala_id: int, powod: str) -> int:
    return cofnij(conn, TABELA, uchwala_id, powod=powod, teraz=teraz)


def czynne(conn: sqlite3.Connection) -> tuple[Rekord, ...]:
    wiersze: list[_Wiersz] = conn.execute(f"{_SELEKT} WHERE {_CZYNNE} ORDER BY u.dzien, u.id").fetchall()
    return tuple(_rekord(wiersz) for wiersz in wiersze)


def czynna(conn: sqlite3.Connection, uchwala_id: int) -> Rekord | None:
    wiersz: _Wiersz | None = conn.execute(f"{_SELEKT} WHERE {_CZYNNE} AND u.id = ?", (uchwala_id,)).fetchone()
    return None if wiersz is None else _rekord(wiersz)


def wczytaj(conn: sqlite3.Connection, uchwala_id: int) -> Rekord | None:
    """Uchwała także cofnięta. Wiersz cofający nie jest uchwałą, więc jego numer daje `None`."""
    wiersz: _Wiersz | None = conn.execute(
        f"{_SELEKT} WHERE u.id = ? AND u.cofa_id IS NULL", (uchwala_id,)
    ).fetchone()
    return None if wiersz is None else _rekord(wiersz)


def uzycia_uchwaly(conn: sqlite3.Connection, uchwala_id: int) -> tuple[str, ...]:
    """Tabele z czynnym wierszem o kolumnie `uchwala_id` z tym numerem. Nowa tabela z taką kolumną wchodzi sama."""
    zajete: list[str] = []
    for tabela in TABELE:
        kolumny = [wiersz[1] for wiersz in conn.execute(f"PRAGMA table_info({tabela})").fetchall()]
        if "uchwala_id" not in kolumny:
            continue
        liczba: tuple[int] = conn.execute(
            f"SELECT COUNT(*) FROM {_czynne(tabela)} AS w WHERE w.uchwala_id = ?", (uchwala_id,)
        ).fetchone()
        if liczba[0] > 0:
            zajete.append(tabela)
    return tuple(zajete)


def _czynne(tabela: str) -> str:
    # Odczyt czynnych wierszy obsługuje zapisy i dokumenty. Decyzja ma tylko cofnięcie, więc czytamy je tu.
    if TABELE[tabela].klasa is Klasa.DECYZJA:
        return (
            f"(SELECT * FROM {tabela} AS a WHERE a.cofa_id IS NULL "
            f"AND NOT EXISTS (SELECT 1 FROM {tabela} AS c WHERE c.cofa_id = a.id))"
        )
    return sql_czynne(tabela)


def _naglowek(p: ZapiszUchwale, podjeta: bool, obliczenie_id: int) -> dict[str, SqlWartosc]:
    pisemna = p.tryb is TrybUchwaly.PISEMNA_ZGODA
    return {
        "dzien": p.dzien.isoformat(),
        "rodzaj": p.rodzaj.name.lower(),
        "tryb": p.tryb.name.lower(),
        "forma": p.forma.name.lower(),
        "tresc": p.tresc,
        "bilans": _dzien(p.bilans),
        "kwota_gr": None if p.kwota is None else na_grosze(p.kwota),
        # Przy pisemnej zgodzie nie ma głosów, a migracja tego pilnuje, więc puste pola zapisujemy jako NULL.
        "glosy_za": None if pisemna else p.glosy_za,
        "glosy_przeciw": None if pisemna else p.glosy_przeciw,
        "glosy_wstrzymane": None if pisemna else p.glosy_wstrzymane,
        "glosy_wylaczone": p.glosy_wylaczone,
        "wszyscy_zgodzili": _bool(p.wszyscy_zgodzili),
        "wszyscy_glosowali": _bool(p.wszyscy_glosowali),
        "zmienia_umowe": _bool(p.zmienia_umowe),
        "zwieksza_swiadczenia": int(p.zwieksza_swiadczenia),
        "zgoda_dotyczonych": _bool(p.zgoda_dotyczonych),
        "strata_art_233": int(p.strata_art_233),
        "umowa_licznik": p.umowa_licznik,
        "umowa_mianownik": p.umowa_mianownik,
        "podjeta": int(podjeta),
        "obliczenie_id": obliczenie_id,
    }


def _dzien(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _bool(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _rekord(wiersz: _Wiersz) -> Rekord:
    (
        id_, dzien, rodzaj, tryb, forma, tresc, bilans, kwota_gr, glosy_za, glosy_przeciw, glosy_wstrzymane,
        podjeta, wpisano, obliczenie_id, wycofano,
    ) = wiersz
    return Rekord(
        id=id_,
        dzien=date.fromisoformat(dzien),
        rodzaj=RodzajUchwaly[rodzaj.upper()],
        tryb=TrybUchwaly[tryb.upper()],
        forma=FormaProtokolu[forma.upper()],
        tresc=tresc,
        bilans=None if bilans is None else date.fromisoformat(bilans),
        kwota=None if kwota_gr is None else z_groszy(kwota_gr),
        glosy_za=glosy_za,
        glosy_przeciw=glosy_przeciw,
        glosy_wstrzymane=glosy_wstrzymane,
        podjeta=bool(podjeta),
        wpisano_do_ksiegi=None if wpisano is None else date.fromisoformat(wpisano),
        obliczenie_id=obliczenie_id,
        wycofano=bool(wycofano),
    )

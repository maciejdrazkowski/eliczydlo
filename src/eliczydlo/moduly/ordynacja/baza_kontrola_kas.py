"""SQL kartoteki kontroli celno-skarbowych: tabela `kontrola_celno_skarbowa`. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_kontrola_kas import KoniecKontroliKas, KontrolaKas, ZapiszKontroleKas
from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.okres import Okres

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, str, str, str, str, str | None, str | None, int | None, str | None, str | None]

_KOLUMNY = (
    "k.id, k.podatek, k.od, k.\"do\", k.doreczono_upowaznienie, k.zakonczono, k.koniec, "
    "k.nieprawidlowosci, k.uwzgledniono, k.przeksztalcono"
)
# Wpis wycofany znika z odczytów, więc kolejna operacja na nim dostaje odmowę o nieznanym wpisie.
_CZYNNE = "k.wycofano IS NULL"


def dodaj(conn: sqlite3.Connection, p: ZapiszKontroleKas, okres: Okres, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO kontrola_celno_skarbowa "
        "(podatek, od, \"do\", organ, doreczono_upowaznienie, utworzono) VALUES (?, ?, ?, ?, ?, ?)",
        (
            p.podatek.value,
            okres.od.isoformat(),
            okres.do.isoformat(),
            p.organ,
            p.doreczono_upowaznienie.isoformat(),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wczytaj(conn: sqlite3.Connection, kontrola_id: int) -> KontrolaKas | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kontrola_celno_skarbowa k WHERE k.id = ? AND {_CZYNNE}",
        (kontrola_id,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def dla_podatku_okresu(
    conn: sqlite3.Connection, podatek: PodatekPostepowania, okres: Okres
) -> tuple[KontrolaKas, ...]:
    # Kontrola zachodzi na okres, gdy jej początek jest nie później niż koniec okresu i odwrotnie, oba końce włącznie.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM kontrola_celno_skarbowa k WHERE {_CZYNNE} "
        "AND k.podatek = ? AND k.od <= ? AND k.\"do\" >= ? ORDER BY k.id",
        (podatek.value, okres.do.isoformat(), okres.od.isoformat()),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def wszystkie(conn: sqlite3.Connection) -> tuple[KontrolaKas, ...]:
    # Kontrole w toku na górze, każda grupa od najnowszego doręczenia upoważnienia.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM kontrola_celno_skarbowa k WHERE {_CZYNNE} "
        "ORDER BY (k.zakonczono IS NOT NULL), k.doreczono_upowaznienie DESC, k.id DESC"
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def zakoncz(
    conn: sqlite3.Connection,
    kontrola_id: int,
    zakonczono: date,
    koniec: KoniecKontroliKas,
    nieprawidlowosci: bool | None,
) -> None:
    conn.execute(
        "UPDATE kontrola_celno_skarbowa SET zakonczono = ?, koniec = ?, nieprawidlowosci = ? WHERE id = ?",
        (
            zakonczono.isoformat(),
            koniec.value,
            None if nieprawidlowosci is None else int(nieprawidlowosci),
            kontrola_id,
        ),
    )


def uzupelnij(
    conn: sqlite3.Connection, kontrola_id: int, uwzgledniono: date | None, przeksztalcono: date | None
) -> None:
    # Puste pole zostaje bez zmian, żeby uzupełnienie jednej daty nie kasowało drugiej.
    conn.execute(
        "UPDATE kontrola_celno_skarbowa SET uwzgledniono = COALESCE(?, uwzgledniono), "
        "przeksztalcono = COALESCE(?, przeksztalcono) WHERE id = ?",
        (_iso(uwzgledniono), _iso(przeksztalcono), kontrola_id),
    )


def wycofaj(conn: sqlite3.Connection, kontrola_id: int, powod: str, teraz: datetime) -> None:
    conn.execute(
        "UPDATE kontrola_celno_skarbowa SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (chwila_utc(teraz), powod, kontrola_id),
    )


def _wpis(wiersz: _Surowy) -> KontrolaKas:
    (id_, podatek, od, do, doreczono, zakonczono, koniec, nieprawidlowosci, uwzgledniono, przeksztalcono) = wiersz
    return KontrolaKas(
        id=id_,
        podatek=PodatekPostepowania(podatek),
        okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
        doreczono_upowaznienie=date.fromisoformat(doreczono),
        zakonczono=_data(zakonczono),
        koniec=None if koniec is None else KoniecKontroliKas(koniec),
        nieprawidlowosci=None if nieprawidlowosci is None else bool(nieprawidlowosci),
        uwzgledniono=_data(uwzgledniono),
        przeksztalcono=_data(przeksztalcono),
    )


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()

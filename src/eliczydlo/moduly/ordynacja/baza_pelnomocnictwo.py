"""SQL pełnomocnictw: tabela `pelnomocnik`... kartoteka `pelnomocnictwo`. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DodajPelnomocnictwo,
    PostacPelnomocnictwa,
    RodzajPelnomocnictwa,
    ZakonczPelnomocnictwo,
    Zakonczenie,
)
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak, jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[
    int, str, str, str | None, int, str, str | None, str, str | None, str | None,
    str | None, str | None, int, str | None, str | None, str | None,
]

_KOLUMNY = (
    "id, rodzaj, pelnomocnik, identyfikator, zawodowy, zakres, postac, wplynelo, \"do\", zakonczenie, "
    "oswiadczono, koniec_wplynal, zwolniony, numer_crpo, wycofano, powod_wycofania"
)
# Wycofany wpis znika z odczytów, ale wiersz zostaje w bazie do wglądu w dzienniku.
_CZYNNE = "wycofano IS NULL"


@dataclass(frozen=True, slots=True)
class WierszPelnomocnictwa:
    id: int
    rodzaj: RodzajPelnomocnictwa
    pelnomocnik: str
    identyfikator: str | None
    zawodowy: bool
    zakres: str
    postac: PostacPelnomocnictwa | None
    wplynelo: date
    do: date | None
    zakonczenie: Zakonczenie | None
    oswiadczono: date | None
    koniec_wplynal: date | None
    zwolniony: bool
    numer_crpo: str | None
    wycofano: date | None
    powod_wycofania: str | None


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _wiersz(surowy: _Surowy) -> WierszPelnomocnictwa:
    (
        id_, rodzaj, pelnomocnik, identyfikator, zawodowy, zakres, postac, wplynelo, do, zakonczenie,
        oswiadczono, koniec_wplynal, zwolniony, numer_crpo, wycofano, powod,
    ) = surowy
    return WierszPelnomocnictwa(
        id=id_,
        rodzaj=RodzajPelnomocnictwa[rodzaj.upper()],
        pelnomocnik=pelnomocnik,
        identyfikator=identyfikator,
        zawodowy=bool(zawodowy),
        zakres=zakres,
        postac=None if postac is None else PostacPelnomocnictwa[postac.upper()],
        wplynelo=date.fromisoformat(wplynelo),
        do=_data(do),
        zakonczenie=None if zakonczenie is None else Zakonczenie[zakonczenie.upper()],
        oswiadczono=_data(oswiadczono),
        koniec_wplynal=_data(koniec_wplynal),
        zwolniony=bool(zwolniony),
        numer_crpo=numer_crpo,
        wycofano=_data(wycofano),
        powod_wycofania=powod,
    )


def wstaw(conn: sqlite3.Connection, teraz: datetime, p: DodajPelnomocnictwo) -> int:
    kursor = conn.execute(
        "INSERT INTO pelnomocnictwo (rodzaj, pelnomocnik, identyfikator, zawodowy, zakres, postac, wplynelo, "
        "\"do\", zwolniony, numer_crpo, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
        (
            p.rodzaj.name.lower(),
            p.pelnomocnik,
            p.identyfikator,
            int(p.zawodowy),
            p.zakres,
            p.postac.name.lower(),
            p.wplynelo.isoformat(),
            _iso(p.do),
            p.numer_crpo,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wiersz(conn: sqlite3.Connection, id_: int) -> WierszPelnomocnictwa | None:
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM pelnomocnictwo WHERE id = ?", (id_,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def czynne(conn: sqlite3.Connection) -> tuple[WierszPelnomocnictwa, ...]:
    # Kolejność jak w kartotece: od najstarszego wpływu, a przy tym samym dniu od pierwszego wpisu.
    surowe: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM pelnomocnictwo WHERE {_CZYNNE} ORDER BY wplynelo, id"
    ).fetchall()
    return tuple(_wiersz(s) for s in surowe)


def zakoncz(conn: sqlite3.Connection, p: ZakonczPelnomocnictwo) -> None:
    conn.execute(
        "UPDATE pelnomocnictwo SET zakonczenie = ?, oswiadczono = ?, koniec_wplynal = ?, zwolniony = ? WHERE id = ?",
        (p.zakonczenie.name.lower(), p.oswiadczono.isoformat(), p.wplynelo.isoformat(), int(p.zwolniony), p.id),
    )


def wycofaj(conn: sqlite3.Connection, id_: int, dzien: date, powod: str) -> None:
    conn.execute(
        "UPDATE pelnomocnictwo SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (dzien.isoformat(), powod, id_),
    )

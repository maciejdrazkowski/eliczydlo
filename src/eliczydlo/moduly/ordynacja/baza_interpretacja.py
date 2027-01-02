"""SQL interpretacji indywidualnej: tabela `interpretacja_indywidualna`. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_interpretacja import (
    DodajInterpretacje,
    Rozliczenie,
    UzupelnijInterpretacje,
    ZamkniecieWniosku,
    ZamknijInterpretacje,
)
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz tak, jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[
    int, str, str, str, str | None, int, int, str | None, str | None, str | None,
    str | None, str | None, str | None, str | None, str | None,
]

_KOLUMNY = (
    "id, znak, zakres, zlozono, otrzymano, stany_faktyczne, dni_wylaczone, wydano, doreczono, zmieniono, "
    "rozliczenie, zamkniecie, zamknieto, wycofano, powod_wycofania"
)
# Wycofany wniosek znika z list, ale jego wiersz zostaje w bazie do wglądu w dzienniku.
_CZYNNE = "wycofano IS NULL"


@dataclass(frozen=True, slots=True)
class WierszInterpretacji:
    id: int
    znak: str
    zakres: str
    zlozono: date
    otrzymano: date | None
    stany_faktyczne: int
    dni_wylaczone: int
    wydano: date | None
    doreczono: date | None
    zmieniono: date | None
    rozliczenie: Rozliczenie | None
    zamkniecie: ZamkniecieWniosku | None
    zamknieto: date | None
    wycofano: date | None
    powod_wycofania: str | None


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _wiersz(surowy: _Surowy) -> WierszInterpretacji:
    (
        id_, znak, zakres, zlozono, otrzymano, stany, dni, wydano, doreczono, zmieniono,
        rozliczenie, zamkniecie, zamknieto, wycofano, powod,
    ) = surowy
    return WierszInterpretacji(
        id=id_,
        znak=znak,
        zakres=zakres,
        zlozono=date.fromisoformat(zlozono),
        otrzymano=_data(otrzymano),
        stany_faktyczne=stany,
        dni_wylaczone=dni,
        wydano=_data(wydano),
        doreczono=_data(doreczono),
        zmieniono=_data(zmieniono),
        rozliczenie=None if rozliczenie is None else Rozliczenie[rozliczenie.upper()],
        zamkniecie=None if zamkniecie is None else ZamkniecieWniosku[zamkniecie.upper()],
        zamknieto=_data(zamknieto),
        wycofano=_data(wycofano),
        powod_wycofania=powod,
    )


def wstaw(conn: sqlite3.Connection, teraz: datetime, p: DodajInterpretacje) -> int:
    kursor = conn.execute(
        "INSERT INTO interpretacja_indywidualna "
        "(znak, zakres, zlozono, otrzymano, stany_faktyczne, dni_wylaczone, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            p.znak,
            p.zakres,
            p.zlozono.isoformat(),
            _iso(p.otrzymano),
            p.stany_faktyczne,
            p.dni_wylaczone,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wiersz(conn: sqlite3.Connection, id_: int) -> WierszInterpretacji | None:
    surowy: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM interpretacja_indywidualna WHERE id = ?", (id_,)
    ).fetchone()
    return None if surowy is None else _wiersz(surowy)


def czynne(conn: sqlite3.Connection) -> tuple[WierszInterpretacji, ...]:
    # Najnowsze wnioski na górze, a przy tym samym dniu późniejsze wpisy.
    surowe: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM interpretacja_indywidualna WHERE {_CZYNNE} ORDER BY zlozono DESC, id DESC"
    ).fetchall()
    return tuple(_wiersz(s) for s in surowe)


def uzupelnij(conn: sqlite3.Connection, p: UzupelnijInterpretacje) -> None:
    conn.execute(
        "UPDATE interpretacja_indywidualna SET dni_wylaczone = ?, otrzymano = ?, wydano = ?, doreczono = ?, "
        "zmieniono = ?, rozliczenie = ? WHERE id = ?",
        (
            p.dni_wylaczone,
            _iso(p.otrzymano),
            _iso(p.wydano),
            _iso(p.doreczono),
            _iso(p.zmieniono),
            None if p.rozliczenie is None else p.rozliczenie.name.lower(),
            p.id,
        ),
    )


def zamknij(conn: sqlite3.Connection, p: ZamknijInterpretacje) -> None:
    conn.execute(
        "UPDATE interpretacja_indywidualna SET zamkniecie = ?, zamknieto = ? WHERE id = ?",
        (p.zamkniecie.name.lower(), p.dzien.isoformat(), p.id),
    )


def wycofaj(conn: sqlite3.Connection, id_: int, dzien: date, powod: str) -> None:
    conn.execute(
        "UPDATE interpretacja_indywidualna SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (dzien.isoformat(), powod, id_),
    )

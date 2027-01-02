"""SQL zdarzeń PPK: odczyt czynnych zdarzeń umowy i pojedynczego zdarzenia. Zapis idzie przez `silnik.baza.zapis`."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_ppk import RodzajZdarzeniaPpk

_TABELA = "ppk_zdarzenie"
# Czynne zdarzenie nie ma cofnięcia i nie jest cofnięciem, tak jak w pozostałych decyzjach programu.
_CZYNNE = f"""
SELECT a.id, a.umowa_placowa_id, a.rodzaj, a.dzien, a.podstawowa, a.dodatkowa_uczestnika, a.dodatkowa_pracodawcy,
       a.cofa_id
FROM {_TABELA} AS a
WHERE a.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM {_TABELA} AS c WHERE c.cofa_id = a.id)
"""

type _Surowy = tuple[int, int, str, str, str | None, str | None, str | None, int | None]


@dataclass(frozen=True, slots=True)
class WierszZdarzenia:
    id: int
    umowa_id: int
    rodzaj: RodzajZdarzeniaPpk
    dzien: date
    podstawowa: Decimal | None
    dodatkowa_uczestnika: Decimal | None
    dodatkowa_pracodawcy: Decimal | None
    cofa_id: int | None


def _z_wiersza(wiersz: _Surowy) -> WierszZdarzenia:
    id_, umowa_id, rodzaj, dzien, podstawowa, dodatkowa_uczestnika, dodatkowa_pracodawcy, cofa_id = wiersz
    return WierszZdarzenia(
        id=id_,
        umowa_id=umowa_id,
        rodzaj=RodzajZdarzeniaPpk(rodzaj),
        dzien=date.fromisoformat(dzien),
        podstawowa=None if podstawowa is None else Decimal(podstawowa),
        dodatkowa_uczestnika=None if dodatkowa_uczestnika is None else Decimal(dodatkowa_uczestnika),
        dodatkowa_pracodawcy=None if dodatkowa_pracodawcy is None else Decimal(dodatkowa_pracodawcy),
        cofa_id=cofa_id,
    )


def czynne(conn: sqlite3.Connection, umowa_id: int) -> tuple[WierszZdarzenia, ...]:
    """Czynne zdarzenia umowy w kolejności dnia i numeru."""
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT * FROM ({_CZYNNE}) AS czynne WHERE umowa_placowa_id = ? ORDER BY dzien, id",
        (umowa_id,),
    ).fetchall()
    return tuple(_z_wiersza(wiersz) for wiersz in wiersze)


def wczytaj(conn: sqlite3.Connection, zdarzenie_id: int) -> WierszZdarzenia | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT id, umowa_placowa_id, rodzaj, dzien, podstawowa, dodatkowa_uczestnika, dodatkowa_pracodawcy, cofa_id "
        f"FROM {_TABELA} WHERE id = ?",
        (zdarzenie_id,),
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def ma_cofniecie(conn: sqlite3.Connection, zdarzenie_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM {_TABELA} WHERE cofa_id = ?", (zdarzenie_id,)
    ).fetchone()
    return wiersz is not None

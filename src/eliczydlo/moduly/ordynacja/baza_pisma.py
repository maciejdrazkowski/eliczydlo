"""SQL pism organu: tabela `pismo_organu`, w której pismo i jego odpowiedź są osobnymi wierszami. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_pisma import (
    JednostkaTerminu,
    Nadawca,
    SposobOdpowiedzi,
    SposobPisma,
    ZapiszOdpowiedz,
    ZapiszPismo,
)
from eliczydlo.silnik.baza.chwila import chwila_utc

# Wiersz pisma od organu, tak jak zwraca SELECT z `_KOLUMNY_PISMA`.
type _SurowyPismo = tuple[
    int, str, str, str, str, str, str | None, int, int, str | None, int | None, str | None
]
# Wiersz odpowiedzi, tak jak zwraca SELECT z `_KOLUMNY_ODPOWIEDZI`.
type _SurowyOdpowiedz = tuple[int, int, str, str, str, str | None, str | None]

_KOLUMNY_PISMA = (
    "p.id, p.nadawca, p.organ, p.znak, p.sposob, p.data_zdarzenia, p.data_odebrania, p.automatyczne, "
    "p.obowiazek_konta, p.termin_jednostka, p.termin_liczba, p.zalatwiono"
)
_KOLUMNY_ODPOWIEDZI = "o.id, o.odpowiedz_na_id, o.sposob, o.znak, o.data_zdarzenia, o.dotarlo, o.dowod_otrzymania"
# Wycofany wiersz znika z odczytów, więc kolejna operacja na nim dostaje odmowę o nieznanym wpisie.
_CZYNNE = "wycofano IS NULL"


@dataclass(frozen=True, slots=True)
class WierszPisma:
    id: int
    nadawca: Nadawca
    organ: str
    znak: str
    sposob: SposobPisma
    data_zdarzenia: date
    data_odebrania: date | None
    automatyczne: bool
    obowiazek_konta: bool
    termin_jednostka: JednostkaTerminu | None
    termin_liczba: int | None
    zalatwiono: date | None


@dataclass(frozen=True, slots=True)
class WierszOdpowiedzi:
    id: int
    pismo_id: int
    sposob: SposobOdpowiedzi
    znak: str
    data_zdarzenia: date
    dotarlo: date | None
    dowod_otrzymania: date | None


def wstaw_pismo(conn: sqlite3.Connection, teraz: datetime, p: ZapiszPismo) -> int:
    kursor = conn.execute(
        "INSERT INTO pismo_organu "
        "(kierunek, nadawca, organ, znak, sposob, data_zdarzenia, data_odebrania, automatyczne, obowiazek_konta, "
        "termin_jednostka, termin_liczba, utworzono) "
        "VALUES ('od_organu', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.nadawca.name,
            p.organ,
            p.znak,
            p.sposob.name.lower(),
            p.data_zdarzenia.isoformat(),
            None if p.data_odebrania is None else p.data_odebrania.isoformat(),
            int(p.automatyczne),
            int(p.obowiazek_konta),
            None if p.termin_jednostka is None else p.termin_jednostka.name.lower(),
            p.termin_liczba,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wstaw_odpowiedz(
    conn: sqlite3.Connection, teraz: datetime, pismo_id: int, organ: str, p: ZapiszOdpowiedz
) -> int:
    kursor = conn.execute(
        "INSERT INTO pismo_organu "
        "(kierunek, organ, znak, sposob, data_zdarzenia, dotarlo, dowod_otrzymania, odpowiedz_na_id, utworzono) "
        "VALUES ('do_organu', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            organ,
            p.znak,
            p.sposob.name.lower(),
            p.data_zdarzenia.isoformat(),
            None if p.dotarlo is None else p.dotarlo.isoformat(),
            None if p.dowod_otrzymania is None else p.dowod_otrzymania.isoformat(),
            pismo_id,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def pismo(conn: sqlite3.Connection, pismo_id: int) -> WierszPisma | None:
    wiersz: _SurowyPismo | None = conn.execute(
        f"SELECT {_KOLUMNY_PISMA} FROM pismo_organu p "
        f"WHERE p.id = ? AND p.kierunek = 'od_organu' AND p.{_CZYNNE}",
        (pismo_id,),
    ).fetchone()
    return None if wiersz is None else _pismo(wiersz)


def pisma_od_organu(conn: sqlite3.Connection) -> tuple[WierszPisma, ...]:
    # Najnowsze pisma na górze, a przy tym samym dniu późniejsze wpisy.
    wiersze: list[_SurowyPismo] = conn.execute(
        f"SELECT {_KOLUMNY_PISMA} FROM pismo_organu p "
        f"WHERE p.kierunek = 'od_organu' AND p.{_CZYNNE} ORDER BY p.data_zdarzenia DESC, p.id DESC"
    ).fetchall()
    return tuple(_pismo(wiersz) for wiersz in wiersze)


def odpowiedz_czynna(conn: sqlite3.Connection, pismo_id: int) -> WierszOdpowiedzi | None:
    wiersz: _SurowyOdpowiedz | None = conn.execute(
        f"SELECT {_KOLUMNY_ODPOWIEDZI} FROM pismo_organu o "
        f"WHERE o.odpowiedz_na_id = ? AND o.kierunek = 'do_organu' AND o.{_CZYNNE}",
        (pismo_id,),
    ).fetchone()
    return None if wiersz is None else _odpowiedz(wiersz)


def odpowiedz(conn: sqlite3.Connection, odpowiedz_id: int) -> WierszOdpowiedzi | None:
    wiersz: _SurowyOdpowiedz | None = conn.execute(
        f"SELECT {_KOLUMNY_ODPOWIEDZI} FROM pismo_organu o "
        f"WHERE o.id = ? AND o.kierunek = 'do_organu' AND o.{_CZYNNE}",
        (odpowiedz_id,),
    ).fetchone()
    return None if wiersz is None else _odpowiedz(wiersz)


def kierunek(conn: sqlite3.Connection, wiersz_id: int) -> str | None:
    wynik: tuple[str] | None = conn.execute(
        f"SELECT kierunek FROM pismo_organu WHERE id = ? AND {_CZYNNE}", (wiersz_id,)
    ).fetchone()
    return None if wynik is None else wynik[0]


def ustaw_odebrano(conn: sqlite3.Connection, pismo_id: int, dzien: date) -> None:
    conn.execute("UPDATE pismo_organu SET data_odebrania = ? WHERE id = ?", (dzien.isoformat(), pismo_id))


def ustaw_zalatwiono(conn: sqlite3.Connection, pismo_id: int, dzien: date, powod: str) -> None:
    conn.execute(
        "UPDATE pismo_organu SET zalatwiono = ?, powod_zalatwienia = ? WHERE id = ?",
        (dzien.isoformat(), powod, pismo_id),
    )


def ustaw_dowod(conn: sqlite3.Connection, odpowiedz_id: int, dowod: date | None, dotarlo: date | None) -> None:
    conn.execute(
        "UPDATE pismo_organu SET dowod_otrzymania = ?, dotarlo = ? WHERE id = ?",
        (
            None if dowod is None else dowod.isoformat(),
            None if dotarlo is None else dotarlo.isoformat(),
            odpowiedz_id,
        ),
    )


def wycofaj(conn: sqlite3.Connection, wiersz_id: int, teraz: datetime, powod: str) -> None:
    conn.execute(
        "UPDATE pismo_organu SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (chwila_utc(teraz), powod, wiersz_id),
    )


def _pismo(wiersz: _SurowyPismo) -> WierszPisma:
    (id_, nadawca, organ, znak, sposob, zdarzenie, odebrano, automatyczne, konto, jednostka, liczba, zalatwiono) = (
        wiersz
    )
    return WierszPisma(
        id=id_,
        nadawca=Nadawca[nadawca],
        organ=organ,
        znak=znak,
        sposob=SposobPisma[sposob.upper()],
        data_zdarzenia=date.fromisoformat(zdarzenie),
        data_odebrania=None if odebrano is None else date.fromisoformat(odebrano),
        automatyczne=bool(automatyczne),
        obowiazek_konta=bool(konto),
        termin_jednostka=None if jednostka is None else JednostkaTerminu[jednostka.upper()],
        termin_liczba=liczba,
        zalatwiono=None if zalatwiono is None else date.fromisoformat(zalatwiono),
    )


def _odpowiedz(wiersz: _SurowyOdpowiedz) -> WierszOdpowiedzi:
    (id_, pismo_id, sposob, znak, zdarzenie, dotarlo, dowod) = wiersz
    return WierszOdpowiedzi(
        id=id_,
        pismo_id=pismo_id,
        sposob=SposobOdpowiedzi[sposob.upper()],
        znak=znak,
        data_zdarzenia=date.fromisoformat(zdarzenie),
        dotarlo=None if dotarlo is None else date.fromisoformat(dotarlo),
        dowod_otrzymania=None if dowod is None else date.fromisoformat(dowod),
    )

"""SQL kursów walut: odczyt tabeli `kurs_waluty`. Zapisy idą przez `silnik.baza.zapis`, w usłudze."""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.moduly.rdzen.dane_kurs import CelKursu

type WierszKursu = tuple[int, str, str, str, str, str, str, str | None, str | None]

# Kolejność jak w typie `WierszKursu`.
_KOLUMNY = "id, cel, waluta, w_walucie, na, data_kursu, kurs, tabela, zrodlo"
# Czynny wiersz to ten, którego nie cofa żaden późniejszy wiersz, i który sam nie jest cofnięciem.
_CZYNNY = "cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM kurs_waluty c WHERE c.cofa_id = kurs_waluty.id)"


def czynny_nbp(conn: sqlite3.Connection, waluta: str, dzien: date) -> WierszKursu | None:
    """Czynny kurs średni NBP tej waluty z dokładnie tego dnia. Inny dzień to brak, nawet gdy starszy istnieje."""
    wiersz: WierszKursu | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kurs_waluty "
        f"WHERE cel = 'nbp' AND waluta = ? AND w_walucie = 'PLN' AND na = ? AND {_CZYNNY}",
        (waluta, dzien.isoformat()),
    ).fetchone()
    return wiersz


def czynny_po_id(conn: sqlite3.Connection, kurs_id: int) -> WierszKursu | None:
    """Czynny wiersz o tym numerze, także roczny. Cofnięty albo cofnięcie daje `None`."""
    wiersz: WierszKursu | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kurs_waluty WHERE id = ? AND {_CZYNNY}",
        (kurs_id,),
    ).fetchone()
    return wiersz


def czynny_roku(conn: sqlite3.Connection, cel: CelKursu, w_walucie: str, rok: int) -> WierszKursu | None:
    """Czynny kurs roczny euro: cel, waluta, w której podano kurs, i rok."""
    wiersz: WierszKursu | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kurs_waluty "
        f"WHERE cel = ? AND waluta = 'EUR' AND w_walucie = ? AND na = ? AND {_CZYNNY}",
        (cel.value, w_walucie, f"{rok:04d}"),
    ).fetchone()
    return wiersz


def kursy_nbp(conn: sqlite3.Connection, od: date, do: date) -> list[WierszKursu]:
    """Czynne kursy średnie NBP z dni od `od` do `do` włącznie, po dniu, potem po walucie."""
    wiersze: list[WierszKursu] = conn.execute(
        f"SELECT {_KOLUMNY} FROM kurs_waluty "
        f"WHERE cel = 'nbp' AND w_walucie = 'PLN' AND na BETWEEN ? AND ? AND {_CZYNNY} "
        "ORDER BY na, waluta, id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return wiersze


def czynny_oss(conn: sqlite3.Connection, koniec: date) -> WierszKursu | None:
    """Czynny kurs OSS euro z ostatniego dnia okresu. Kwartał OSS i jego ostatni miesiąc IOSS mają ten sam dzień."""
    wiersz: WierszKursu | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kurs_waluty "
        f"WHERE cel = 'oss' AND waluta = 'EUR' AND w_walucie = 'PLN' AND na = ? AND {_CZYNNY}",
        (koniec.isoformat(),),
    ).fetchone()
    return wiersz

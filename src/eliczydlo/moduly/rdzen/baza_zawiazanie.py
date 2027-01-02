"""SQL zawiązania spółki z o.o.: wiersze `zawiazanie_spolki`. Funkcje nie otwierają transakcji i nie piszą do dziennika."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.rdzen.dane_zawiazanie import WierszZawiazania, ZapiszZawiazanie
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import dodaj_zapis

_KOLUMNY = (
    "z.id, z.umowa_id, z.przedmiot, z.czas_oznaczony, z.czas_trwania, z.zgloszono, z.podpisali_wszyscy, "
    "z.odmowa_prawomocna, z.wklady_wniesione, z.oswiadczenie, z.oswiadczenie_dolaczono"
)

type _Wiersz = tuple[
    int, int, str, int, str | None, str | None, int | None, str | None, str | None, str | None, int | None
]


def wstaw(conn: sqlite3.Connection, teraz: datetime, umowa_id: int, p: ZapiszZawiazanie) -> int:
    return dodaj_zapis(conn, "zawiazanie_spolki", _wartosci(umowa_id, p), teraz=teraz)


def zmien(conn: sqlite3.Connection, zawiazanie_id: int, p: ZapiszZawiazanie) -> None:
    conn.execute(
        "UPDATE zawiazanie_spolki SET przedmiot = ?, czas_oznaczony = ?, czas_trwania = ?, zgloszono = ?, "
        "podpisali_wszyscy = ?, odmowa_prawomocna = ?, wklady_wniesione = ?, oswiadczenie = ?, "
        "oswiadczenie_dolaczono = ? WHERE id = ?",
        (*_zmienne(p), zawiazanie_id),
    )


def wycofaj(conn: sqlite3.Connection, teraz: datetime, zawiazanie_id: int) -> None:
    conn.execute(
        "UPDATE zawiazanie_spolki SET wycofano = ? WHERE id = ?",
        (chwila_utc(teraz), zawiazanie_id),
    )


def czynne_zawiazanie(conn: sqlite3.Connection, umowa_id: int) -> WierszZawiazania | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM zawiazanie_spolki AS z WHERE z.umowa_id = ? AND z.wycofano IS NULL",
        (umowa_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def wczytaj_czynne(conn: sqlite3.Connection, zawiazanie_id: int) -> WierszZawiazania | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM zawiazanie_spolki AS z WHERE z.id = ? AND z.wycofano IS NULL",
        (zawiazanie_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def pierwsze_okno_dane_spolki_po(conn: sqlite3.Connection, dzien: date) -> date | None:
    """Początek najbliższego okna danych spółki, które zaczyna się po `dzien`, albo None."""
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT MIN(od) FROM dane_spolki WHERE od > ?", (dzien.isoformat(),)
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return date.fromisoformat(wiersz[0])


def _wartosci(umowa_id: int, p: ZapiszZawiazanie) -> dict[str, str | int | None]:
    return {"umowa_id": umowa_id, **_nazwane(p)}


def _nazwane(p: ZapiszZawiazanie) -> dict[str, str | int | None]:
    przedmiot, czas_oznaczony, czas_trwania, zgloszono, podpisali, odmowa, wklady, oswiadczenie, dolaczono = _zmienne(p)
    return {
        "przedmiot": przedmiot,
        "czas_oznaczony": czas_oznaczony,
        "czas_trwania": czas_trwania,
        "zgloszono": zgloszono,
        "podpisali_wszyscy": podpisali,
        "odmowa_prawomocna": odmowa,
        "wklady_wniesione": wklady,
        "oswiadczenie": oswiadczenie,
        "oswiadczenie_dolaczono": dolaczono,
    }


def _zmienne(
    p: ZapiszZawiazanie,
) -> tuple[str, int, str | None, str | None, int | None, str | None, str | None, str | None, int | None]:
    return (
        p.przedmiot,
        int(p.czas_oznaczony),
        p.czas_trwania,
        _dzien(p.zgloszono),
        None if p.podpisali_wszyscy is None else int(p.podpisali_wszyscy),
        _dzien(p.odmowa_prawomocna),
        _dzien(p.wklady_wniesione),
        _dzien(p.oswiadczenie),
        None if p.oswiadczenie_dolaczono is None else int(p.oswiadczenie_dolaczono),
    )


def _dzien(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _wiersz(wiersz: _Wiersz) -> WierszZawiazania:
    (
        zawiazanie_id,
        umowa_id,
        przedmiot,
        czas_oznaczony,
        czas_trwania,
        zgloszono,
        podpisali,
        odmowa,
        wklady,
        oswiadczenie,
        dolaczono,
    ) = wiersz
    return WierszZawiazania(
        id=zawiazanie_id,
        umowa_id=umowa_id,
        przedmiot=przedmiot,
        czas_oznaczony=bool(czas_oznaczony),
        czas_trwania=czas_trwania,
        zgloszono=_data(zgloszono),
        podpisali_wszyscy=None if podpisali is None else bool(podpisali),
        odmowa_prawomocna=_data(odmowa),
        wklady_wniesione=_data(wklady),
        oswiadczenie=_data(oswiadczenie),
        oswiadczenie_dolaczono=None if dolaczono is None else bool(dolaczono),
    )

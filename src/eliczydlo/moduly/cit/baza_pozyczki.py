"""SQL tabeli `pozyczka_wspolnika`. Tylko te funkcje czytają i zapisują tabelę."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.cit.dane_pozyczki import DodajPozyczke, KierunekPozyczki, PozyczkaWspolnika
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Wiersz tak jak go zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, str, str, str, int, int | None]

_KOLUMNY = "id, kierunek, wspolnik_nazwa, data, kwota_gr, oprocentowana"


def dodaj(conn: sqlite3.Connection, p: DodajPozyczke, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO pozyczka_wspolnika (kierunek, wspolnik_nazwa, data, kwota_gr, oprocentowana, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            p.kierunek.value,
            p.wspolnik_nazwa,
            p.data.isoformat(),
            na_grosze(p.kwota),
            int(p.oprocentowana),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def wycofaj(conn: sqlite3.Connection, pozyczka_id: int, powod: str, teraz: datetime) -> None:
    # Warunek `wycofano IS NULL` nie pozwala wycofać dwa razy, nawet gdyby usługa sprawdziła stan wcześniej.
    kursor = conn.execute(
        "UPDATE pozyczka_wspolnika SET wycofano = ?, powod_wycofania = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), powod, pozyczka_id),
    )
    if kursor.rowcount != 1:
        raise RuntimeError(f"Pożyczki {pozyczka_id} nie wycofano, bo nie jest czynna.")


def wczytaj_czynna(conn: sqlite3.Connection, pozyczka_id: int) -> PozyczkaWspolnika | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM pozyczka_wspolnika WHERE id = ? AND wycofano IS NULL",
        (pozyczka_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def czynne(conn: sqlite3.Connection, dzien: date) -> tuple[PozyczkaWspolnika, ...]:
    # Dzień jest granicą włącznie, bo pożyczka zawarta tego dnia jest już w rejestrze.
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM pozyczka_wspolnika WHERE wycofano IS NULL AND data <= ? ORDER BY data, id",
        (dzien.isoformat(),),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def _wiersz(wiersz: _Surowy) -> PozyczkaWspolnika:
    id_, kierunek, wspolnik_nazwa, dzien, kwota_gr, oprocentowana = wiersz
    return PozyczkaWspolnika(
        id=id_,
        kierunek=KierunekPozyczki(kierunek),
        wspolnik_nazwa=wspolnik_nazwa,
        data=date.fromisoformat(dzien),
        kwota=z_groszy(kwota_gr),
        oprocentowana=None if oprocentowana is None else bool(oprocentowana),
    )

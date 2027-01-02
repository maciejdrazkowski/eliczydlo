"""Tabela `polityka_rachunkowosci`: odczyt wersji i zapis przez okno. Reguł i odmów tu nie ma."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.ksiegi.dane_polityka import MetodaZapasow, Polityka, UstalPolityke, WariantRzis, ZalacznikSprawozdania
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.okres import Okno

_TABELA = "polityka_rachunkowosci"
# Koniec bez końca ma w bazie NULL, a do porównań wstawiamy dzień poza zasięgiem programu.
_KONIEC_SWIATA = "9999-12-31"
_KOLUMNY = (
    'id, od, "do", uchwala_data, uchwala_oznaczenie, zalacznik_sprawozdania, wariant_rzis, odroczony_podatek, '
    "amortyzacja_podatkowa, prog_rmk_gr, leasing_podatkowy, rachunek_przeplywow, bez_sprawozdania_z_dzialalnosci, "
    "konto_emerytalne, metoda_wyceny, metoda_zapasow, rezygnacja_z_ostroznosci, eksploatacja_od, ochrona_danych"
)

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[
    int, str, str | None, str, str, str, str, int, int, int, int, int, int,
    str | None, str | None, str | None, int, str | None, str | None,
]


def na_dzien(conn: sqlite3.Connection, dzien: date) -> Polityka | None:
    wiersz: _Surowy | None = conn.execute(
        f'SELECT {_KOLUMNY} FROM {_TABELA} WHERE od <= ? AND COALESCE("do", ?) >= ?',
        (dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def wczytaj(conn: sqlite3.Connection, polityka_id: int) -> Polityka | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {_TABELA} WHERE id = ?", (polityka_id,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def zapisz(conn: sqlite3.Connection, p: UstalPolityke, teraz: datetime) -> int:
    # Okno samo domyka poprzednią wersję dniem przed `od` i odmawia zmiany w zamkniętym roku.
    return zmien_od(conn, _TABELA, p.od, _wartosci(p), teraz=teraz)


def _wartosci(p: UstalPolityke) -> dict[str, SqlWartosc]:
    return {
        "uchwala_data": p.uchwala_data.isoformat(),
        "uchwala_oznaczenie": p.uchwala_oznaczenie,
        "zalacznik_sprawozdania": p.zalacznik_sprawozdania.name,
        "wariant_rzis": p.wariant_rzis.name,
        "odroczony_podatek": _tak_nie(p.odroczony_podatek),
        "amortyzacja_podatkowa": _tak_nie(p.amortyzacja_podatkowa),
        "prog_rmk_gr": na_grosze(p.prog_rmk),
        "leasing_podatkowy": _tak_nie(p.leasing_podatkowy),
        "rachunek_przeplywow": _tak_nie(p.rachunek_przeplywow),
        "bez_sprawozdania_z_dzialalnosci": _tak_nie(p.bez_sprawozdania_z_dzialalnosci),
        "konto_emerytalne": p.konto_emerytalne,
        "metoda_wyceny": p.metoda_wyceny,
        "metoda_zapasow": None if p.metoda_zapasow is None else p.metoda_zapasow.name,
        "rezygnacja_z_ostroznosci": _tak_nie(p.rezygnacja_z_ostroznosci),
        "eksploatacja_od": p.eksploatacja_od.isoformat(),
        "ochrona_danych": p.ochrona_danych,
    }


def _tak_nie(wartosc: bool) -> int:
    return 1 if wartosc else 0


def _wiersz(wiersz: _Surowy) -> Polityka:
    (
        id_, od, do, uchwala_data, oznaczenie, zalacznik, wariant, odroczony, amortyzacja, prog_gr,
        leasing, przeplywy, bez_sprawozdania, konto, wycena, zapasy, rezygnacja, eksploatacja, ochrona,
    ) = wiersz
    return Polityka(
        id=id_,
        okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        uchwala_data=date.fromisoformat(uchwala_data),
        uchwala_oznaczenie=oznaczenie,
        zalacznik_sprawozdania=ZalacznikSprawozdania[zalacznik],
        wariant_rzis=WariantRzis[wariant],
        odroczony_podatek=odroczony == 1,
        amortyzacja_podatkowa=amortyzacja == 1,
        prog_rmk=z_groszy(prog_gr),
        leasing_podatkowy=leasing == 1,
        rachunek_przeplywow=przeplywy == 1,
        bez_sprawozdania_z_dzialalnosci=bez_sprawozdania == 1,
        konto_emerytalne=konto,
        metoda_wyceny=wycena,
        metoda_zapasow=None if zapasy is None else MetodaZapasow[zapasy],
        rezygnacja_z_ostroznosci=rezygnacja == 1,
        eksploatacja_od=None if eksploatacja is None else date.fromisoformat(eksploatacja),
        ochrona_danych=ochrona,
    )

"""SQL ewidencji przebiegu pojazdu w KPiR: okna, stany licznika, przejazdy i potwierdzenia.

Zapisy idą przez `dodaj_zapis` i `cofnij`, a wyzwalacze z `klasy.py` pilnują reguł. Odczyty biorą wiersze
z `sql_czynne`, więc przejazd cofnięty razem ze swoim cofnięciem nie wchodzi do wyniku.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.kpir.dane_pojazd import DodajPrzejazd, Przejazd
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.okres import Okno, Okres


def ewidencja_na_dzien(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> tuple[int, Okno] | None:
    """Okno ewidencji pojazdu obejmujące dzień, z numerem wiersza. Brak okna to None."""
    wiersz: tuple[int, str, str | None] | None = conn.execute(
        'SELECT id, od, "do" FROM pojazd_ewidencja WHERE pojazd_id = ? AND od <= ? AND ("do" IS NULL OR "do" >= ?)',
        (pojazd_id, dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    if wiersz is None:
        return None
    koniec = None if wiersz[2] is None else date.fromisoformat(wiersz[2])
    return wiersz[0], Okno(date.fromisoformat(wiersz[1]), koniec)


def ewidencja_otwarta_na(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> int | None:
    """Numer okna bez końca, które zaczęło się do dnia. Zamknąć można tylko takie okno."""
    wiersz: tuple[int] | None = conn.execute(
        'SELECT id FROM pojazd_ewidencja WHERE pojazd_id = ? AND "do" IS NULL AND od <= ?',
        (pojazd_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def zamknij_ewidencje(conn: sqlite3.Connection, ewidencja_id: int, dzien: date) -> None:
    kursor = conn.execute(
        'UPDATE pojazd_ewidencja SET "do" = ? WHERE id = ? AND "do" IS NULL',
        (dzien.isoformat(), ewidencja_id),
    )
    if kursor.rowcount != 1:
        raise ValueError(f"Tabela pojazd_ewidencja: brak otwartego okna {ewidencja_id}.")


def wstaw_ewidencje(conn: sqlite3.Connection, pojazd_id: int, od: date, *, teraz: datetime) -> int:
    return dodaj_zapis(conn, "pojazd_ewidencja", {"pojazd_id": pojazd_id, "od": od.isoformat(), "do": None}, teraz=teraz)


def wstaw_licznik(
    conn: sqlite3.Connection, ewidencja_id: int, dzien: date, stan_km: int, rodzaj: str, *, teraz: datetime
) -> int:
    return dodaj_zapis(
        conn,
        "pojazd_licznik",
        {"ewidencja_id": ewidencja_id, "dzien": dzien.isoformat(), "stan_km": stan_km, "rodzaj": rodzaj},
        teraz=teraz,
    )


def stan_licznika_przed(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> int | None:
    """Ostatni czynny stan licznika z dnia przed `dzien`, z dowolnego okna pojazdu. Brak stanu to None."""
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT l.stan_km FROM {sql_czynne('pojazd_licznik')} AS l "
        "JOIN pojazd_ewidencja AS e ON e.id = l.ewidencja_id "
        "WHERE e.pojazd_id = ? AND l.dzien < ? ORDER BY l.dzien DESC, l.id DESC LIMIT 1",
        (pojazd_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def stan_licznika_do(conn: sqlite3.Connection, pojazd_id: int, dzien: date) -> int | None:
    """Ostatni czynny stan licznika z dnia nie późniejszego niż `dzien`. Brak stanu to None."""
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT l.stan_km FROM {sql_czynne('pojazd_licznik')} AS l "
        "JOIN pojazd_ewidencja AS e ON e.id = l.ewidencja_id "
        "WHERE e.pojazd_id = ? AND l.dzien <= ? ORDER BY l.dzien DESC, l.id DESC LIMIT 1",
        (pojazd_id, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def przejazdy_okresu(conn: sqlite3.Connection, pojazd_id: int, okres: Okres) -> tuple[Przejazd, ...]:
    """Czynne przejazdy pojazdu z dni okresu w kolejności dnia i numeru."""
    wiersze = conn.execute(
        "SELECT p.nr, p.dzien, p.cel, p.skad, p.dokad, p.km, p.osoba, p.podatnik, p.udostepnienie, "
        "p.licznik_wydania, p.licznik_zwrotu "
        f"FROM {sql_czynne('pojazd_przejazd')} AS p JOIN pojazd_ewidencja AS e ON e.id = p.ewidencja_id "
        "WHERE e.pojazd_id = ? AND p.dzien >= ? AND p.dzien <= ? ORDER BY p.dzien, p.nr, p.id",
        (pojazd_id, okres.od.isoformat(), okres.do.isoformat()),
    ).fetchall()
    return tuple(
        Przejazd(
            nr=int(w[0]),
            dzien=date.fromisoformat(w[1]),
            cel=w[2] or "",
            skad=w[3] or "",
            dokad=w[4] or "",
            km=int(w[5]),
            osoba=w[6] or "",
            podatnik=bool(w[7]),
            udostepnienie=bool(w[8]),
            licznik_wydania=None if w[9] is None else int(w[9]),
            licznik_zwrotu=None if w[10] is None else int(w[10]),
        )
        for w in wiersze
    )


def najwyzszy_nr(conn: sqlite3.Connection, ewidencja_id: int) -> int:
    """Największy numer przejazdu w oknie, także cofniętego, bo jego numer się nie zwalnia."""
    (nr,) = conn.execute(
        "SELECT COALESCE(MAX(nr), 0) FROM pojazd_przejazd WHERE ewidencja_id = ?",
        (ewidencja_id,),
    ).fetchone()
    return int(nr)


def przejazd_czynny(conn: sqlite3.Connection, przejazd_id: int) -> bool:
    wiersz = conn.execute(
        f"SELECT 1 FROM {sql_czynne('pojazd_przejazd')} AS p WHERE p.id = ?",
        (przejazd_id,),
    ).fetchone()
    return wiersz is not None


def potwierdzenie_w_okresie(conn: sqlite3.Connection, pojazd_id: int, okres: Okres) -> date | None:
    """Dzień ostatniego czynnego potwierdzenia za miesiące okresu. Brak potwierdzenia to None."""
    (dzien,) = conn.execute(
        f"SELECT MAX(p.dzien) FROM {sql_czynne('pojazd_potwierdzenie')} AS p "
        "JOIN pojazd_ewidencja AS e ON e.id = p.ewidencja_id "
        "WHERE e.pojazd_id = ? AND p.okres >= ? AND p.okres <= ?",
        (pojazd_id, f"{okres.od:%Y-%m}", f"{okres.do:%Y-%m}"),
    ).fetchone()
    return None if dzien is None else date.fromisoformat(dzien)


def wstaw_przejazd(
    conn: sqlite3.Connection, ewidencja_id: int, nr: int, p: DodajPrzejazd, *, teraz: datetime
) -> int:
    return dodaj_zapis(
        conn,
        "pojazd_przejazd",
        {
            "ewidencja_id": ewidencja_id,
            "nr": nr,
            "dzien": p.dzien.isoformat(),
            "cel": p.cel,
            "skad": p.skad,
            "dokad": p.dokad,
            "km": p.km,
            "osoba": p.osoba,
            "podatnik": int(p.podatnik),
            "udostepnienie": int(p.udostepnienie),
            "licznik_wydania": p.licznik_wydania,
            "licznik_zwrotu": p.licznik_zwrotu,
        },
        teraz=teraz,
    )


def cofnij_przejazd(conn: sqlite3.Connection, przejazd_id: int, powod: str, *, teraz: datetime) -> int:
    return cofnij(conn, "pojazd_przejazd", przejazd_id, powod=powod, teraz=teraz)


def wstaw_potwierdzenie(
    conn: sqlite3.Connection, ewidencja_id: int, okres: str, dzien: date, *, teraz: datetime
) -> int:
    return dodaj_zapis(
        conn,
        "pojazd_potwierdzenie",
        {"ewidencja_id": ewidencja_id, "okres": okres, "dzien": dzien.isoformat()},
        teraz=teraz,
    )

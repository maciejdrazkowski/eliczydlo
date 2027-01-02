"""SQL odczytów ekwiwalentu i wyboru listy. Zapisy ekwiwalentu idą przez `baza_lista` w usługach, w transakcji."""

from __future__ import annotations

import sqlite3

from eliczydlo.silnik.baza.klasy import SqlWartosc


def wyplata_firmy(conn: sqlite3.Connection, umowa_id: int, miesiac: str) -> str | None:
    """Najwcześniejszy dzień wypłaty listy, na której umowa ma pozycję za miesiąc należności (RRRR-MM)."""
    wiersz = conn.execute(
        "SELECT MIN(l.data_wyplaty) FROM lista_plac l JOIN lista_plac_pozycja p ON p.lista_plac_id = l.id "
        "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci = ?",
        (umowa_id, miesiac),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0])


def robocze_listy_miesiaca(conn: sqlite3.Connection, miesiac: str) -> list[tuple[int, str]]:
    """Robocze listy za miesiąc bez korekty: numer i dzień wypłaty, od najstarszej."""
    return [
        (int(numer), str(wyplata))
        for numer, wyplata in conn.execute(
            "SELECT id, data_wyplaty FROM lista_plac "
            "WHERE miesiac_naleznosci = ? AND zatwierdzono IS NULL AND koryguje_id IS NULL ORDER BY id",
            (miesiac,),
        ).fetchall()
    ]


def ostatnia_zatwierdzona_osoby(conn: sqlite3.Connection, osoba_id: int) -> tuple[str, str] | None:
    """Miesiąc należności i dzień wypłaty ostatniej zatwierdzonej listy, na której jest osoba."""
    wiersz = conn.execute(
        "SELECT l.miesiac_naleznosci, l.data_wyplaty FROM lista_plac l "
        "WHERE l.zatwierdzono IS NOT NULL AND l.id IN "
        "(SELECT p.lista_plac_id FROM lista_plac_pozycja p WHERE p.osoba_id = ?) "
        "ORDER BY l.miesiac_naleznosci DESC, l.id DESC LIMIT 1",
        (osoba_id,),
    ).fetchone()
    if wiersz is None:
        return None
    return str(wiersz[0]), str(wiersz[1])


def ekwiwalenty_na_roboczych(conn: sqlite3.Connection) -> list[tuple[int, int, int]]:
    """Ekwiwalenty z podaną liczbą godzin na roboczych listach: numer wpisu, umowa i kwota w groszach."""
    return [
        (int(wpis), int(umowa), int(grosze))
        for wpis, umowa, grosze in conn.execute(
            "SELECT e.id, e.umowa_placowa_id, e.w_tym_kwota_gr FROM lista_plac_ekwiwalent e "
            "JOIN lista_plac l ON l.id = e.lista_plac_id "
            "WHERE l.zatwierdzono IS NULL AND e.godziny IS NOT NULL ORDER BY e.id",
        ).fetchall()
    ]


def liczba(wartosc: SqlWartosc) -> int:
    if not isinstance(wartosc, int):
        raise ValueError(f"Oczekiwano liczby całkowitej, jest {wartosc!r}.")
    return wartosc

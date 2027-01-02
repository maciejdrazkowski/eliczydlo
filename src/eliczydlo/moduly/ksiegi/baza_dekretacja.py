"""Odczyty powiązań dekretów z dokumentami: role, zaliczki, rozliczenia zaliczek i dekrety listy płac.

Moduł nie importuje `baza_dekret`, bo tamten czyta stąd `powiazanie`. Reguł i odmów tu nie ma.
Zapisy wiersza wpisuje usługa, a tu są tylko zapytania i jeden zapis powiązania.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime

from eliczydlo.silnik.baza.zapis import dodaj_zapis

# Kolumna faktury w tabeli powiązań. Sprzedaż i zakup mają osobne kolumny, bo CHECK wymaga dokładnie jednej.
SPRZEDAZ = "faktura_sprzedazy_id"
ZAKUP = "faktura_zakupu_id"
# Role dekretu faktury, które nie są rozliczeniem zaliczki: to dekret główny i wpłata zaliczki.
ROLE_DEKRETU: tuple[str, ...] = ("glowny", "wplata_zaliczki")


def czynny_dekret(conn: sqlite3.Connection, dekret_id: int) -> bool:
    # Dekret jest czynny, dopóki nie ma storna. Storno odwraca go do zera, więc razem dają zero.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM dekret AS d WHERE d.id = ? AND NOT EXISTS "
        "(SELECT 1 FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno')",
        (dekret_id,),
    ).fetchone()
    return wiersz is not None


def dekrety_roli(conn: sqlite3.Connection, kolumna: str, faktura_id: int, role: tuple[str, ...]) -> tuple[int, ...]:
    # `kolumna` pochodzi z tej samej stałej, nie z danych użytkownika, więc wchodzi do zapytania wprost.
    wiersze: list[tuple[int]] = conn.execute(
        f"SELECT p.dekret_id FROM dekret_pomocniczy_faktury AS p WHERE p.{kolumna} = ? "
        f"AND p.rola IN ({_znaki(role)}) ORDER BY p.id",
        (faktura_id, *role),
    ).fetchall()
    return tuple(dekret_id for (dekret_id,) in wiersze if czynny_dekret(conn, dekret_id))


def zapisy_na_koncie(conn: sqlite3.Connection, dekret_id: int, konto: str) -> tuple[int, ...]:
    # Konto syntetyczne i jego analityka. Kolejność lp pokazuje, który zapis powstał pierwszy.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT z.id FROM zapis AS z JOIN konto AS k ON k.id = z.konto_id "
        "WHERE z.dekret_id = ? AND (k.numer = ? OR k.numer LIKE ?) ORDER BY z.lp",
        (dekret_id, konto, f"{konto}.%"),
    ).fetchall()
    return tuple(zapis_id for (zapis_id,) in wiersze)


def saldo_ma(conn: sqlite3.Connection, dekret_ids: Iterable[int], konto: str) -> int:
    # Saldo Ma minus Wn w groszach, po zapisach na koncie i jego analityce. Pusta lista daje zero.
    ids = tuple(dekret_ids)
    if not ids:
        return 0
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN z.strona = 'MA' THEN z.kwota_gr ELSE -z.kwota_gr END), 0) "
        "FROM zapis AS z JOIN konto AS k ON k.id = z.konto_id "
        f"WHERE z.dekret_id IN ({_znaki(ids)}) AND (k.numer = ? OR k.numer LIKE ?)",
        (*ids, konto, f"{konto}.%"),
    ).fetchone()
    return int(wiersz[0])


def dekrety_zaliczki(conn: sqlite3.Connection, faktura_id: int) -> tuple[int, ...]:
    # Dekrety, które niosą zaliczkę: dekret główny i wpłaty, ślady z wyciągu i ruchy zwrotu albo dopłaty.
    # Zaliczka jest zaksięgowana, gdy ma choć jeden czynny. Ruch cofnięty nie liczy się.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT p.dekret_id FROM dekret_pomocniczy_faktury AS p "
        "WHERE p.faktura_sprzedazy_id = ? AND p.rola IN ('glowny', 'wplata_zaliczki') "
        "UNION "
        "SELECT w.dekret_id FROM wyciag_pozycja_dekret AS w WHERE w.faktura_sprzedazy_id = ? "
        "UNION "
        "SELECT r.dekret_id FROM zaliczka_ruch_wyciagu AS r WHERE r.faktura_sprzedazy_id = ? "
        "AND r.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM zaliczka_ruch_wyciagu AS c WHERE c.cofa_id = r.id) "
        "ORDER BY 1",
        (faktura_id, faktura_id, faktura_id),
    ).fetchall()
    return tuple(dekret_id for (dekret_id,) in wiersze if czynny_dekret(conn, dekret_id))


def czynne_rozliczenia(conn: sqlite3.Connection, dekret_id: int) -> tuple[int, ...]:
    # Pierwotne rozliczenia rozrachunków, których zapis leży w tym dekrecie, i nie cofnięte.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT r.id FROM rozliczenie_rozrachunku AS r JOIN zapis AS z ON z.id = r.zapis_id "
        "WHERE z.dekret_id = ? AND r.rodzaj_zapisu = 'pierwotny' AND NOT EXISTS "
        "(SELECT 1 FROM rozliczenie_rozrachunku AS s WHERE s.koryguje_id = r.id AND s.rodzaj_zapisu = 'storno') "
        "ORDER BY r.id",
        (dekret_id,),
    ).fetchall()
    return tuple(rozliczenie_id for (rozliczenie_id,) in wiersze)


def rozliczenia_zaliczki(conn: sqlite3.Connection, zaliczka_id: int) -> tuple[int, ...]:
    # Czynne dekrety rozliczenia zaliczki: zdejmują jej saldo z konta 201 i mają czynne rozliczenie rozrachunku.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT p.dekret_id FROM dekret_pomocniczy_faktury AS p "
        "WHERE p.faktura_sprzedazy_id = ? AND p.rola = 'rozliczenie_zaliczek' ORDER BY p.id",
        (zaliczka_id,),
    ).fetchall()
    return tuple(
        dekret_id
        for (dekret_id,) in wiersze
        if czynny_dekret(conn, dekret_id) and czynne_rozliczenia(conn, dekret_id)
    )


def rozliczenia_dekretu_glownego(conn: sqlite3.Connection, glowny_id: int) -> tuple[int, ...]:
    # Dekrety rozliczeń zaliczek, które rozliczają rozrachunek otwarty na tym dekrecie głównym.
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT DISTINCT p.dekret_id FROM dekret_pomocniczy_faktury AS p "
        "JOIN zapis AS z ON z.dekret_id = p.dekret_id "
        "JOIN rozliczenie_rozrachunku AS r ON r.zapis_id = z.id "
        "JOIN rozrachunek AS o ON o.id = r.rozrachunek_id "
        "JOIN zapis AS zo ON zo.id = o.zapis_id AND zo.dekret_id = ? "
        "WHERE p.rola = 'rozliczenie_zaliczek' ORDER BY p.dekret_id",
        (glowny_id,),
    ).fetchall()
    return tuple(dekret_id for (dekret_id,) in wiersze if czynny_dekret(conn, dekret_id))


def numer_faktury_rozliczajacej(conn: sqlite3.Connection, rozliczenie_dekret_id: int) -> str | None:
    # Numer faktury końcowej, której rozrachunek rozlicza ten dekret. NULL = brak numeru albo brak powiązania.
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT f.numer FROM zapis AS z "
        "JOIN rozliczenie_rozrachunku AS r ON r.zapis_id = z.id "
        "JOIN rozrachunek AS o ON o.id = r.rozrachunek_id "
        "JOIN zapis AS zo ON zo.id = o.zapis_id "
        "JOIN dekret_pomocniczy_faktury AS p ON p.dekret_id = zo.dekret_id AND p.rola = 'glowny' "
        "JOIN faktura_sprzedazy AS f ON f.id = p.faktura_sprzedazy_id "
        "WHERE z.dekret_id = ? LIMIT 1",
        (rozliczenie_dekret_id,),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def numer_faktury_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> str | None:
    # NULL = nie ma takiej faktury albo jest szkicem bez numeru.
    wiersz: tuple[str | None] | None = conn.execute(
        "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def kontrahent(conn: sqlite3.Connection, kontrahent_id: int) -> tuple[str, str] | None:
    # Symbol analityki to NIP, a bez NIP-u `K{id}`. Nazwa to nazwa albo identyfikator, gdy nazwy nie ma.
    wiersz: tuple[str | None, str, str | None] | None = conn.execute(
        "SELECT nip, identyfikator, nazwa FROM kontrahent WHERE id = ?", (kontrahent_id,)
    ).fetchone()
    if wiersz is None:
        return None
    nip, identyfikator, nazwa = wiersz
    return (nip or f"K{kontrahent_id}", nazwa or identyfikator)


def dekret_listy(conn: sqlite3.Connection, lista_id: int) -> tuple[bool, int | None]:
    # (czy lista istnieje, id dekretu, który lista ma; NULL = jeszcze nie zaksięgowana).
    wiersz: tuple[int | None] | None = conn.execute(
        "SELECT dekret_id FROM lista_plac WHERE id = ?", (lista_id,)
    ).fetchone()
    if wiersz is None:
        return (False, None)
    return (True, wiersz[0])


def powiazanie_dokumentu(conn: sqlite3.Connection, dekret_id: int) -> str | None:
    # Opis dokumentu, który wskazuje dekret, w kolejności tabel. Zwykły dekret ręczny nie ma żadnego.
    faktura: tuple[str | None] | None = conn.execute(
        "SELECT f.numer FROM dekret_pomocniczy_faktury AS p "
        "LEFT JOIN faktura_sprzedazy AS f ON f.id = p.faktura_sprzedazy_id "
        "WHERE p.dekret_id = ?",
        (dekret_id,),
    ).fetchone()
    if faktura is not None:
        return f"faktura {faktura[0]}" if faktura[0] is not None else "faktura"
    if _istnieje(conn, "SELECT 1 FROM wyciag_pozycja_dekret WHERE dekret_id = ? LIMIT 1", dekret_id):
        return "płatność z wyciągu"
    if _istnieje(conn, "SELECT 1 FROM zaliczka_ruch_wyciagu WHERE dekret_id = ? LIMIT 1", dekret_id):
        return "ruch zaliczki z wyciągu"
    if _istnieje(
        conn,
        "SELECT 1 FROM dekret_roznicy_zaplaty WHERE dekret_roznicy_id = ? OR dekret_zaplaty_id = ? LIMIT 1",
        dekret_id,
        dekret_id,
    ):
        return "różnica kursowa zapłaty"
    if _istnieje(conn, "SELECT 1 FROM zaliczka_zakupu WHERE dekret_id = ? LIMIT 1", dekret_id):
        return "zaliczka zakupu"
    return None


def dodaj_powiazanie(
    conn: sqlite3.Connection, naglowek: dict[str, int | str | None], teraz: datetime
) -> int:
    # Wiersz dekretu faktury: jedna rola na dekret, a dokument wskazany kolumną sprzedaży albo zakupu.
    return dodaj_zapis(conn, "dekret_pomocniczy_faktury", naglowek, teraz=teraz)


def _istnieje(conn: sqlite3.Connection, zapytanie: str, *parametry: int) -> bool:
    return conn.execute(zapytanie, parametry).fetchone() is not None


def _znaki(wartosci: Iterable[object]) -> str:
    return ", ".join("?" for _ in wartosci)

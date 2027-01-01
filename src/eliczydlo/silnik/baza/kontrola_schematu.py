"""Kontrola schematu: czy baza zgadza się z opisami `TABELE`.

`sprawdz` tylko czyta bazę. Zwraca po jednym komunikacie na każde naruszenie,
a pusta krotka znaczy zgodność. Tabele techniczne migratora i przeniesienia nie
mają opisu, więc są pomijane razem ze swoimi wyzwalaczami.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping

from eliczydlo.silnik.baza.klasy import TABELE, OpisTabeli
from eliczydlo.silnik.baza.wzorce import wyzwalacze

_TECHNICZNE = frozenset(
    {"schemat_migracja", "przeniesienie_id", "przeniesienie_ksiag", "przeniesienie_dziennik"}
)
# `now` w definicji tabeli oznacza czas z SQL. Czas podaje usługa, więc baza go nie zna.
_NOW = re.compile(r"\bnow\b", re.IGNORECASE)
# Pojedynczy wyzwalacz w tekście `wyzwalacze()`; każdy kończy się słowem END.
_WYZWALACZ = re.compile(r"CREATE TRIGGER .*?\bEND;", re.DOTALL)
# Nazwa wyzwalacza i tabela, na której stoi. Tabela jest przed WHEN albo BEGIN.
_NAGLOWEK = re.compile(r"CREATE TRIGGER (\S+) .*?\bON (\w+)\s+(?:WHEN|BEGIN)\b", re.DOTALL)


def sprawdz(conn: sqlite3.Connection, tabele: Mapping[str, OpisTabeli] = TABELE) -> tuple[str, ...]:
    """Naruszenia schematu `conn` względem `tabele`. Pusta krotka znaczy zgodność."""
    obiekty = [(str(w[1]), str(w[2]), int(w[5])) for w in conn.execute("PRAGMA main.table_list")]
    widoki = sorted(n for n, typ, _ in obiekty if typ == "view" and not _pomijana(n))
    tabele_bazy = sorted(
        (n, strict)
        for n, typ, strict in obiekty
        if typ in ("table", "virtual") and not _pomijana(n)
    )
    nazwy = {n for n, _ in tabele_bazy}
    definicje = {
        str(n): str(sql)
        for n, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
    }
    bazowe = _wyzwalacze_bazy(conn)
    wzorcowe, wlasne = _wzorcowe(conn, tabele, nazwy)

    uwagi = [f"widok {widok}: schemat ma tylko tabele" for widok in widoki]
    # Tabela opisana w TABELE, a nieobecna w bazie, to naruszenie.
    # Inaczej migracja, która jej nie założy, przeszłaby jako zgodna.
    uwagi.extend(f"brak tabeli {tabela} opisanej w TABELE" for tabela in sorted(set(tabele) - nazwy))
    for tabela, strict in tabele_bazy:
        opis = tabele.get(tabela)
        kolumny = _kolumny(conn, tabela)
        if opis is None:
            uwagi.append(f"tabela {tabela} nie ma opisu w TABELE")
        if not strict:
            uwagi.append(f"tabela {tabela} nie jest STRICT")
        for kolumna, typ in kolumny:
            if typ.upper() == "REAL":
                uwagi.append(
                    f"tabela {tabela}: kolumna {kolumna} ma typ REAL, "
                    "a kwoty są w groszach, stawki i kursy w TEXT"
                )
        if _NOW.search(definicje.get(tabela, "")):
            uwagi.append(f"tabela {tabela}: definicja używa now, czas daje usługa")
        if "utworzono" not in {k for k, _ in kolumny}:
            uwagi.append(f"tabela {tabela} nie ma kolumny utworzono")
        if opis is not None:
            klucze_bazy = sorted(_klucze(conn, tabela))
            klucze_opisu = sorted((k.kolumny, _tekst_gdy(k.gdy)) for k in opis.klucze)
            if klucze_bazy != klucze_opisu:
                uwagi.append(
                    f"tabela {tabela}: klucze w bazie {klucze_bazy} "
                    f"różne od opisu {klucze_opisu}"
                )
        uwagi.extend(
            _wyzwalacze_tabeli(
                tabela,
                wzorcowe.get(tabela, {}),
                bazowe.get(tabela, {}),
                wlasne.get(tabela, ()),
            )
        )
    return tuple(uwagi)


def _pomijana(nazwa: str) -> bool:
    return nazwa.startswith("sqlite_") or nazwa in _TECHNICZNE


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'


def _norm(sql: str) -> str:
    # SQLite zapisuje definicję tak, jak ją podano. Białe znaki i końcowy średnik
    # nie zmieniają wyzwalacza, więc porównujemy bez nich.
    return " ".join(sql.split()).rstrip(";")


def _kolumny(conn: sqlite3.Connection, tabela: str) -> list[tuple[str, str]]:
    return [
        (str(w[1]), str(w[2]))
        for w in conn.execute(f"PRAGMA table_info({_cytuj(tabela)})")
    ]


def _wyzwalacze_bazy(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    wynik: dict[str, dict[str, str]] = {}
    rows = conn.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'trigger'")
    for nazwa, tabela, sql in rows:
        wynik.setdefault(str(tabela), {})[str(nazwa)] = _norm(str(sql))
    return wynik


def _wzorcowe(
    conn: sqlite3.Connection, tabele: Mapping[str, OpisTabeli], nazwy: set[str]
) -> tuple[dict[str, dict[str, str]], dict[str, tuple[str, ...]]]:
    # Wyzwalacze tabeli pozycji generuje opis rodzica, więc własny opis pozycji
    # nie wnosi wzorców. Inaczej ten sam wyzwalacz powstałby dwa razy z różnym tekstem.
    # Wyzwalacze tabeli pochodzą też z opisu tabeli nadrzędnej, więc zbieramy je po miejscu,
    # na którym stoją, a nie po opisie, który je wygenerował.
    pozycje = {poz.tabela for opis in tabele.values() for poz in opis.pozycje}
    wzorcowe: dict[str, dict[str, str]] = {}
    wlasne: dict[str, tuple[str, ...]] = {}
    for tabela, opis in tabele.items():
        if tabela not in nazwy:
            continue
        kolumny = tuple(k for k, _ in _kolumny(conn, tabela))
        wlasne[tabela] = opis.wlasne
        if tabela in pozycje:
            continue
        for dopasowanie in _WYZWALACZ.finditer(wyzwalacze(tabela, opis, kolumny)):
            sql = dopasowanie.group(0)
            naglowek = _NAGLOWEK.search(sql)
            if naglowek is None:
                raise ValueError(f"Nieoczekiwany tekst wyzwalacza dla tabeli {tabela}.")
            wzorcowe.setdefault(naglowek.group(2), {})[naglowek.group(1)] = _norm(sql)
    return wzorcowe, wlasne


def _wyzwalacze_tabeli(
    tabela: str,
    wzorcowe: Mapping[str, str],
    bazowe: Mapping[str, str],
    wlasne: tuple[str, ...],
) -> list[str]:
    uwagi: list[str] = []
    for nazwa in sorted(wzorcowe):
        if nazwa not in bazowe:
            uwagi.append(f"brak wyzwalacza {nazwa} na tabeli {tabela}")
        elif bazowe[nazwa] != wzorcowe[nazwa]:
            uwagi.append(f"wyzwalacz {nazwa} na tabeli {tabela} różni się od wzorca")
    for nazwa in wlasne:
        if nazwa not in bazowe:
            uwagi.append(f"brak własnego wyzwalacza {nazwa} na tabeli {tabela}")
    for nazwa in sorted(bazowe):
        if nazwa not in wzorcowe and nazwa not in wlasne:
            uwagi.append(
                f"wyzwalacz {nazwa} na tabeli {tabela} nie jest ze wzorca ani z wlasne"
            )
    return uwagi


def _klucze(conn: sqlite3.Connection, tabela: str) -> list[tuple[tuple[str, ...], str]]:
    # Każdy UNIQUE, także częściowy, bo opis ma wymieniać wszystkie. Warunek WHERE
    # częściowego indeksu idzie do porównania razem z kolumnami, bo bez niego
    # wyzwalacze podmiany działałyby na innym zbiorze wierszy niż indeks.
    wynik: list[tuple[tuple[str, ...], str]] = []
    indeksy = conn.execute(f"PRAGMA index_list({_cytuj(tabela)})").fetchall()
    for indeks in indeksy:
        if not int(indeks[2]):
            continue
        nazwa = str(indeks[1])
        czesci = [
            (int(c[0]), c[2])
            for c in conn.execute(f"PRAGMA index_info({_cytuj(nazwa)})").fetchall()
        ]
        # Wyrażenie nie ma nazwy kolumny w `index_info`, więc bierzemy je z definicji indeksu.
        wyrazenia = (
            _elementy_indeksu(conn, nazwa) if any(kol is None for _, kol in czesci) else []
        )
        kolumny = tuple(
            wyrazenia[pozycja] if kol is None else str(kol) for pozycja, kol in czesci
        )
        wynik.append((kolumny, _warunek_indeksu(conn, nazwa)))
    return wynik


def _warunek_indeksu(conn: sqlite3.Connection, nazwa: str) -> str:
    # Częściowy indeks ma WHERE w swojej definicji, zwykły nie ma. Pusty tekst znaczy zwykły.
    wiersz = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (nazwa,)
    ).fetchone()
    czesci = re.split(r"\sWHERE\s", str(wiersz[0] or ""), maxsplit=1, flags=re.IGNORECASE)
    return _norm(czesci[1]) if len(czesci) == 2 else ""


def _tekst_gdy(gdy: tuple[tuple[str, str], ...]) -> str:
    return " AND ".join(f"{kolumna} {relacja}" for kolumna, relacja in gdy)


def _elementy_indeksu(conn: sqlite3.Connection, nazwa: str) -> list[str]:
    wiersz = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (nazwa,)
    ).fetchone()
    return _elementy_listy(str(wiersz[0]))


def _elementy_listy(sql: str) -> list[str]:
    """Elementy listy w nawiasie `CREATE INDEX`, w kolejności kolumn indeksu."""
    elementy: list[str] = []
    bufor: list[str] = []
    glebia = 0
    w_tekscie = False
    for znak in sql[sql.index("(") + 1 :]:
        if znak == "'":
            w_tekscie = not w_tekscie
        elif not w_tekscie:
            if znak == "(":
                glebia += 1
            elif znak == ")":
                if glebia == 0:
                    break
                glebia -= 1
            elif znak == "," and glebia == 0:
                elementy.append(" ".join("".join(bufor).split()))
                bufor = []
                continue
        bufor.append(znak)
    elementy.append(" ".join("".join(bufor).split()))
    return elementy
